# Karakos WSL2 VM control script for Windows.
# Windows PowerShell 5.1 compatible. ASCII only.
#
# Verbs:
#   create | start | stop | status | open | url | password | setup-url | logs | upgrade | uninstall
#
# Exit codes:
#   0  done
#   1  general failure
#   2  usage error
#   3  restart required
#   4  not supported on this computer (or distribution name already taken)
#   5  download or checksum failure
#
# Option notes:
#   WSL installation uses `wsl.exe --install --no-distribution`, documented at
#   https://learn.microsoft.com/windows/wsl/basic-commands

param(
    [Parameter(Position = 0)]
    [string]$Command = "",
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$ExtraArgs = @(),
    [int]$Memory = 0,
    [int]$Disk = 0,
    [int]$Cpus = 0,
    [switch]$Lan,
    [switch]$Cli,
    [switch]$Gui,
    [string]$Answers = "",
    [string]$Branch = "",
    [switch]$Json,
    [switch]$ProgressJson,
    [switch]$Yes,
    [switch]$Resumed,
    [switch]$NoRun
)

$ErrorActionPreference = "Stop"

# --- Constants ---
$script:VmName = "karakos"
$script:GuestUser = "karakos"
$script:CheckoutDir = "/home/$($script:GuestUser)/karakos"
$script:MarkerFile = "/etc/karakos-vm"
$script:DefaultDiskGiB = 30
$script:DefaultCpus = 2
$script:DefaultMemoryGiB = 4
$script:MinMemoryGiB = 3
$script:MinWindowsBuild = 19041
$script:DashboardPort = 3000
$script:SetupPort = 8790
$script:TaskName = "Karakos VM"
$script:RunOnceKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce"
$script:RunOnceName = "KarakosSetupResume"
$script:UbuntuBaseUrl = "https://cloud-images.ubuntu.com/wsl/releases/24.04/current"
$script:KarakosRepo = if ($env:KARAKOS_REPO) { $env:KARAKOS_REPO } else { "mcarmody/karakos-package" }
$script:KarakosRepoUrl = if ($env:KARAKOS_REPO_URL) { $env:KARAKOS_REPO_URL } else { "https://github.com/$($script:KarakosRepo).git" }
$script:DefaultBranch = if ($env:KARAKOS_BRANCH) { $env:KARAKOS_BRANCH } else { "main" }
$script:InstallRoot = if ($env:LOCALAPPDATA) { Join-Path $env:LOCALAPPDATA "Karakos" } else { Join-Path $env:USERPROFILE "AppData\Local\Karakos" }
$script:VmDir = Join-Path $script:InstallRoot "vm"
$script:CacheDir = Join-Path $script:InstallRoot "cache"
$script:BinDir = Join-Path $script:InstallRoot "bin"
$script:WslConfigPath = Join-Path $env:USERPROFILE ".wslconfig"
$script:UpgradeRef = ""
$script:WslJustInstalled = $false

# Text from the guest is UTF-8, and a program that reads our progress lines expects that too.
$script:Utf8 = New-Object System.Text.UTF8Encoding($false)
try {
    [Console]::OutputEncoding = $script:Utf8
    [Console]::InputEncoding = $script:Utf8
} catch {
    # No console: the defaults are used.
}

function Enable-Tls12 {
    try {
        [System.Net.ServicePointManager]::SecurityProtocol = `
            [System.Net.ServicePointManager]::SecurityProtocol -bor `
            [System.Net.SecurityProtocolType]::Tls12
    } catch {
        # Ignore on runtimes where TLS 1.2+ is already forced.
    }
}

function ConvertFrom-WslOutput {
    param([object]$Raw)
    if ($null -eq $Raw) { return "" }
    if ($Raw -is [byte[]]) {
        return ([System.Text.Encoding]::Unicode.GetString($Raw)) -replace "`0", ""
    }
    if ($Raw -is [System.Array]) {
        $joined = ($Raw | ForEach-Object { [string]$_ }) -join "`n"
        return ($joined -replace "`0", "")
    }
    return (([string]$Raw) -replace "`0", "")
}

function ConvertTo-NativeArgument {
    # Quote one argument the way Windows programs split their command line.
    param([string]$Value)
    if ($Value -ne "" -and $Value -notmatch '[\s"]') { return $Value }
    $escaped = $Value -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

function New-WslProcess {
    param([string[]]$Arguments)
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = "wsl.exe"
    $psi.Arguments = (@($Arguments | ForEach-Object { ConvertTo-NativeArgument $_ }) -join " ")
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    return $proc
}

function Send-ProcessInput {
    param([object]$Process, [string]$Text)
    try {
        if ($Text) {
            $bytes = $script:Utf8.GetBytes($Text)
            $Process.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
            $Process.StandardInput.BaseStream.Flush()
        }
        $Process.StandardInput.Close()
    } catch {
        # The program ended before it read everything; its exit code tells the rest.
    }
}

function Invoke-Wsl {
    # Every call to wsl.exe goes through here. -OnLine receives each stdout line
    # as it arrives; without it the whole output is returned.
    param(
        [string[]]$Arguments = @(),
        [string]$InputText = "",
        [scriptblock]$OnLine = $null,
        [switch]$Interactive
    )
    if ($Interactive) {
        & wsl.exe @Arguments | Out-Host
        return [PSCustomObject]@{ ExitCode = [int]$LASTEXITCODE; Output = ""; StdOut = ""; StdErr = "" }
    }

    $proc = New-WslProcess -Arguments $Arguments
    if ($OnLine) {
        $proc.StartInfo.StandardOutputEncoding = $script:Utf8
        [void]$proc.Start()
        Send-ProcessInput -Process $proc -Text $InputText
        while ($null -ne ($line = $proc.StandardOutput.ReadLine())) {
            & $OnLine $line
        }
        $proc.WaitForExit()
        return [PSCustomObject]@{ ExitCode = [int]$proc.ExitCode; Output = ""; StdOut = ""; StdErr = "" }
    }

    $proc.StartInfo.RedirectStandardError = $true
    [void]$proc.Start()
    # Read both streams at once: a full pipe on one side would stop the program.
    $stdoutMs = New-Object System.IO.MemoryStream
    $stderrMs = New-Object System.IO.MemoryStream
    $outTask = $proc.StandardOutput.BaseStream.CopyToAsync($stdoutMs)
    $errTask = $proc.StandardError.BaseStream.CopyToAsync($stderrMs)
    Send-ProcessInput -Process $proc -Text $InputText
    $outTask.Wait()
    $errTask.Wait()
    $proc.WaitForExit()

    $stdoutText = (Decode-WslBytes -Bytes $stdoutMs.ToArray()).Trim()
    $stderrText = (Decode-WslBytes -Bytes $stderrMs.ToArray()).Trim()
    return [PSCustomObject]@{
        ExitCode = [int]$proc.ExitCode
        Output   = (@($stdoutText, $stderrText) | Where-Object { $_ }) -join "`n"
        StdOut   = $stdoutText
        StdErr   = $stderrText
    }
}

function Invoke-Guest {
    # Run a shell script in the guest. It travels on stdin, so nothing needs
    # quoting and no value shows up in a process list.
    param(
        [Parameter(Mandatory = $true)][string]$Script,
        [string]$User = $script:GuestUser,
        [scriptblock]$OnLine = $null
    )
    $prefix = "`nexport XDG_RUNTIME_DIR=/run/user/`$(id -u)`nexport DBUS_SESSION_BUS_ADDRESS=unix:path=`$XDG_RUNTIME_DIR/bus`n"
    $text = ($prefix + $Script + "`n") -replace "`r", ""
    return (Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", $User, "--cd", "/", "--exec", "bash", "-s") -InputText $text -OnLine $OnLine)
}

function Invoke-GuestTerminal {
    # Run a command in the guest in this console. No double quotes in the command:
    # Windows PowerShell 5.1 does not pass them on.
    param([Parameter(Mandatory = $true)][string]$GuestCommand)
    $line = "export XDG_RUNTIME_DIR=/run/user/`$(id -u); export DBUS_SESSION_BUS_ADDRESS=unix:path=`$XDG_RUNTIME_DIR/bus; $GuestCommand"
    $code = 1
    & wsl.exe -d $script:VmName -u $script:GuestUser --cd / --exec bash -c $line | Out-Host
    $code = $LASTEXITCODE
    return [int]$code
}

function ConvertTo-ShellQuoted {
    param([string]$Value)
    return "'" + ($Value -replace "'", "'\''") + "'"
}

function Write-Line {
    # Straight to stdout: Write-Output would become part of a function's return value.
    param([string]$Text)
    [Console]::Out.WriteLine($Text)
    [Console]::Out.Flush()
}

function Write-Problem {
    param([string]$Text)
    [Console]::Error.WriteLine("Error: $Text")
}

function Decode-WslBytes {
    param([byte[]]$Bytes)
    if ($null -eq $Bytes -or $Bytes.Length -eq 0) { return "" }
    # wsl.exe outputs UTF-16LE for control commands (--status, --list) and UTF-8 for guest commands.
    $nullCount = 0
    $sampleLen = [Math]::Min($Bytes.Length, 200)
    for ($i = 0; $i -lt $sampleLen; $i++) {
        if ($Bytes[$i] -eq 0) { $nullCount++ }
    }
    if ($sampleLen -ge 4 -and $nullCount -ge ($sampleLen / 6)) {
        $text = [System.Text.Encoding]::Unicode.GetString($Bytes)
    } else {
        $text = [System.Text.Encoding]::UTF8.GetString($Bytes)
    }
    return ($text -replace "`0", "")
}

function Write-ProgressEvent {
    param(
        [Parameter(Mandatory = $true)][string]$Step,
        [Parameter(Mandatory = $true)][string]$Status,
        [Parameter(Mandatory = $true)][string]$Text,
        [object]$Percent = $null
    )
    if ($ProgressJson) {
        $pctObj = $null
        if ($null -ne $Percent) { $pctObj = [int]$Percent }
        $obj = [ordered]@{
            step    = $Step
            status  = $Status
            text    = $Text
            percent = $pctObj
        }
        $jsonLine = $obj | ConvertTo-Json -Compress
        Write-Line $jsonLine
    } else {
        if ($Status -eq "failed") {
            Write-Host "Error: $Text" -ForegroundColor Red
        } elseif ($Status -eq "done") {
            Write-Host "==> $Text" -ForegroundColor Green
        } else {
            Write-Host "... $Text" -ForegroundColor Gray
        }
    }
}

function Write-PlainNote {
    param([string]$Text)
    if ($ProgressJson) {
        Write-ProgressEvent -Step "info" -Status "running" -Text $Text
    } else {
        Write-Host $Text
    }
}

function Get-HostInfo {
    $memGiB = 8
    $cpus = 2
    $diskFreeGiB = 50
    $build = 0
    $archRaw = $env:PROCESSOR_ARCHITECTURE

    try {
        $build = [int][System.Environment]::OSVersion.Version.Build
    } catch {
        $build = 0
    }

    try {
        $cs = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop
        if ($cs.TotalPhysicalMemory) {
            $memGiB = [int][Math]::Floor($cs.TotalPhysicalMemory / 1GB)
        }
        if ($cs.NumberOfLogicalProcessors) {
            $cpus = [int]$cs.NumberOfLogicalProcessors
        }
    } catch {
        if ($env:NUMBER_OF_PROCESSORS) {
            $cpus = [int]$env:NUMBER_OF_PROCESSORS
        }
    }

    try {
        $driveLetter = "C"
        if ($env:LOCALAPPDATA -and $env:LOCALAPPDATA.Length -ge 1) {
            $driveLetter = $env:LOCALAPPDATA.Substring(0, 1)
        }
        $diskObj = Get-PSDrive -Name $driveLetter -ErrorAction Stop
        if ($null -ne $diskObj.Free) {
            $diskFreeGiB = [int][Math]::Floor($diskObj.Free / 1GB)
        }
    } catch {
        $diskFreeGiB = 0
    }

    $arch = Get-UbuntuArch -ProcessorArch $archRaw
    return [PSCustomObject]@{
        Memory   = $memGiB
        DiskFree = $diskFreeGiB
        Cpus     = $cpus
        Build    = $build
        Arch     = $arch
    }
}

function Get-UbuntuArch {
    param([string]$ProcessorArch = $env:PROCESSOR_ARCHITECTURE)
    if (-not $ProcessorArch) { return "amd64" }
    $norm = $ProcessorArch.Trim().ToUpperInvariant()
    if ($norm -eq "ARM64" -or $norm -eq "AARCH64") {
        return "arm64"
    }
    return "amd64"
}

function Get-VmDefaults {
    param([object]$HostInfo)
    $half = [int][Math]::Floor($HostInfo.Memory / 2)
    $mem = [Math]::Min($script:DefaultMemoryGiB, $half)
    if ($mem -lt $script:MinMemoryGiB) {
        $mem = $script:MinMemoryGiB
    }
    return [PSCustomObject]@{
        Memory = $mem
        Disk   = $script:DefaultDiskGiB
        Cpus   = $script:DefaultCpus
    }
}

function Get-UbuntuRootfsInfo {
    param([string]$Arch = "amd64")
    $a = if ($Arch -eq "arm64") { "arm64" } else { "amd64" }
    $fileName = "ubuntu-noble-wsl-$a-24.04lts.rootfs.tar.gz"
    return [PSCustomObject]@{
        Arch          = $a
        FileName      = $fileName
        RootfsUrl     = "$($script:UbuntuBaseUrl)/$fileName"
        Sha256SumsUrl = "$($script:UbuntuBaseUrl)/SHA256SUMS"
    }
}

function Get-ExpectedSha256 {
    param(
        [string]$Sha256SumsText,
        [string]$FileName
    )
    if (-not $Sha256SumsText -or -not $FileName) { return $null }
    $lines = $Sha256SumsText -split "`r?`n"
    foreach ($line in $lines) {
        $trimmed = $line.Trim()
        if ($trimmed -match '^([0-9a-fA-F]{64})\s+\*?(.+)$') {
            $hash = $Matches[1].ToLowerInvariant()
            $name = $Matches[2].Trim()
            if ($name -eq $FileName) {
                return $hash
            }
        }
    }
    return $null
}

function Test-WslInstalled {
    try {
        return ((Invoke-Wsl -Arguments @("--status")).ExitCode -eq 0)
    } catch {
        return $false
    }
}

function Test-VirtualizationOff {
    # True only when Windows says so for certain. With a hypervisor running,
    # Windows reports the firmware value as false, so that one is checked first.
    try {
        if ((Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction Stop).HypervisorPresent) { return $false }
        $cpu = @(Get-CimInstance -ClassName Win32_Processor -ErrorAction Stop)[0]
        return ($cpu.VirtualizationFirmwareEnabled -eq $false)
    } catch {
        return $false
    }
}

function Test-DistroInList {
    param([string[]]$ListArguments)
    $res = Invoke-Wsl -Arguments $ListArguments
    if ($res.ExitCode -ne 0) { return $false }
    foreach ($line in ((ConvertFrom-WslOutput -Raw $res.StdOut) -split "`r?`n")) {
        if ($line.Trim() -eq $script:VmName) { return $true }
    }
    return $false
}

function Test-KarakosDistroExists {
    return (Test-DistroInList -ListArguments @("--list", "--quiet"))
}

function Test-KarakosDistroRunning {
    return (Test-DistroInList -ListArguments @("--list", "--running", "--quiet"))
}

function Test-KarakosMarker {
    $res = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", "root", "--cd", "/", "--exec", "test", "-f", $script:MarkerFile)
    return ($res.ExitCode -eq 0)
}

function Merge-WslConfigContent {
    param(
        [string]$ExistingText,
        [int]$MemoryGiB = 0,
        [int]$ProcessorCount = 0,
        [bool]$EnableLan = $false
    )
    $desired = New-Object System.Collections.Specialized.OrderedDictionary
    if ($MemoryGiB -gt 0) { $desired["memory"] = "${MemoryGiB}GB" }
    if ($ProcessorCount -gt 0) { $desired["processors"] = "$ProcessorCount" }
    if ($EnableLan) { $desired["networkingMode"] = "mirrored" }

    if ($desired.Count -eq 0) {
        return [PSCustomObject]@{
            Changed = $false
            Content = $ExistingText
            Lines   = @()
        }
    }

    $lines = New-Object System.Collections.Generic.List[string]
    if ($ExistingText) {
        foreach ($l in ($ExistingText -split "`r?`n")) {
            $lines.Add($l)
        }
    }

    # Trim trailing blank lines for clean appending.
    while ($lines.Count -gt 0 -and $lines[$lines.Count - 1].Trim() -eq "") {
        $lines.RemoveAt($lines.Count - 1)
    }

    $sectionStart = -1
    $sectionEnd = $lines.Count
    for ($i = 0; $i -lt $lines.Count; $i++) {
        $t = $lines[$i].Trim()
        if ($t -match '^\[(.+)\]$') {
            $secName = $Matches[1].Trim().ToLowerInvariant()
            if ($secName -eq "wsl2") {
                $sectionStart = $i
            } elseif ($sectionStart -ge 0) {
                $sectionEnd = $i
                break
            }
        }
    }

    $changed = $false
    $previewLines = New-Object System.Collections.Generic.List[string]
    $previewLines.Add("[wsl2]")

    if ($sectionStart -lt 0) {
        if ($lines.Count -gt 0) { $lines.Add("") }
        $lines.Add("[wsl2]")
        foreach ($k in $desired.Keys) {
            $entry = "$k=$($desired[$k])"
            $lines.Add($entry)
            $previewLines.Add($entry)
            $changed = $true
        }
    } else {
        $remaining = New-Object System.Collections.Specialized.OrderedDictionary
        foreach ($k in $desired.Keys) {
            $remaining[$k] = $desired[$k]
            $previewLines.Add("$k=$($desired[$k])")
        }

        for ($i = $sectionStart + 1; $i -lt $sectionEnd; $i++) {
            $raw = $lines[$i]
            if ($raw -match '^\s*([^#;=\s]+)\s*=\s*(.*)$') {
                $keyName = $Matches[1].Trim()
                $curVal = $Matches[2].Trim()
                $matchedKey = $null
                foreach ($rk in @($remaining.Keys)) {
                    if ($rk.ToLowerInvariant() -eq $keyName.ToLowerInvariant()) {
                        $matchedKey = $rk
                        break
                    }
                }
                if ($matchedKey) {
                    $newVal = $remaining[$matchedKey]
                    if ($curVal -ne $newVal) {
                        $lines[$i] = "$matchedKey=$newVal"
                        $changed = $true
                    }
                    $remaining.Remove($matchedKey)
                }
            }
        }

        $insertAt = $sectionEnd
        foreach ($k in $remaining.Keys) {
            $lines.Insert($insertAt, "$k=$($remaining[$k])")
            $insertAt++
            $changed = $true
        }
    }

    $newContent = ($lines -join "`r`n") + "`r`n"
    return [PSCustomObject]@{
        Changed = $changed
        Content = $newContent
        Lines   = $previewLines.ToArray()
    }
}

function Update-WslConfig {
    param(
        [int]$MemoryGiB = 0,
        [int]$ProcessorCount = 0,
        [switch]$EnableLan,
        [string]$ConfigPath = $script:WslConfigPath,
        [switch]$AssumeYes
    )
    if ($MemoryGiB -le 0 -and $ProcessorCount -le 0 -and -not $EnableLan) {
        return $true
    }

    $existing = ""
    if (Test-Path $ConfigPath) {
        $existing = [System.IO.File]::ReadAllText($ConfigPath)
    }

    $merged = Merge-WslConfigContent -ExistingText $existing -MemoryGiB $MemoryGiB -ProcessorCount $ProcessorCount -EnableLan ([bool]$EnableLan)
    if (-not $merged.Changed) {
        Write-PlainNote "Your .wslconfig already has these settings. Leaving it alone."
        return $true
    }

    if ($ProgressJson -and -not $AssumeYes) {
        # The app shows the lines and asks before it passes -Yes.
        Write-PlainNote "Leaving .wslconfig as it is."
        return $false
    }
    if (-not $ProgressJson) {
        Write-Host ""
        Write-Host "Memory, processor count and LAN mode in WSL apply to every Linux distribution on this PC."
        Write-Host "To apply your choice, Karakos would update: $ConfigPath"
        Write-Host "These lines would be set:"
        foreach ($line in $merged.Lines) {
            Write-Host "  $line"
        }
        Write-Host "A backup copy of your current file will be kept next to it."
        Write-Host "Any other keys in .wslconfig will be kept."
        Write-Host "This change applies after the next restart of WSL."
        Write-Host ""
    }

    $approved = $AssumeYes
    if (-not $approved) {
        $reply = Read-Host "Update .wslconfig with these lines? (y/N)"
        if ($reply -eq "y" -or $reply -eq "Y" -or $reply -eq "yes" -or $reply -eq "YES") {
            $approved = $true
        }
    }

    if (-not $approved) {
        Write-PlainNote "Leaving .wslconfig as it is."
        return $false
    }

    if (Test-Path $ConfigPath) {
        $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
        $backupPath = "$ConfigPath.bak.$stamp"
        Copy-Item -Path $ConfigPath -Destination $backupPath -Force
        Write-PlainNote "Saved backup to $backupPath"
    }

    $parentDir = Split-Path -Parent $ConfigPath
    if ($parentDir -and -not (Test-Path $parentDir)) {
        New-Item -ItemType Directory -Force -Path $parentDir | Out-Null
    }
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($ConfigPath, $merged.Content, $utf8NoBom)
    Write-PlainNote "Updated .wslconfig. The change applies after the next restart of WSL."
    return $true
}

function ConvertTo-PsQuoted {
    param([string]$Value)
    return "'" + ($Value -replace "'", "''") + "'"
}

function Build-ResumeScript {
    # Windows cuts RunOnce values at 260 characters, so the options go in a file.
    param([string]$ScriptPath)
    $parts = @("&", (ConvertTo-PsQuoted $ScriptPath), "create", "-Resumed")
    if ($Branch) { $parts += @("-Branch", (ConvertTo-PsQuoted $Branch)) }
    if ($Memory -gt 0) { $parts += @("-Memory", $Memory) }
    if ($Disk -gt 0) { $parts += @("-Disk", $Disk) }
    if ($Cpus -gt 0) { $parts += @("-Cpus", $Cpus) }
    if ($Lan) { $parts += "-Lan" }
    if ($Cli) { $parts += "-Cli" }
    if ($Gui) { $parts += "-Gui" }
    if ($Answers) { $parts += @("-Answers", (ConvertTo-PsQuoted $Answers)) }
    $lines = @()
    foreach ($name in @("KARAKOS_REPO", "KARAKOS_REPO_URL", "KARAKOS_BRANCH")) {
        $value = [Environment]::GetEnvironmentVariable($name)
        if ($value) { $lines += "`$env:$name = " + (ConvertTo-PsQuoted $value) }
    }
    $lines += ($parts -join " ")
    $lines += '[void](Read-Host "Press Enter to close this window")'
    return ($lines -join "`r`n") + "`r`n"
}

function Register-ResumeRunOnce {
    # The app registers its own entry, which opens its window again.
    if ($ProgressJson) { return }
    $self = Join-Path $script:BinDir "karakos-vm.ps1"
    $resume = Join-Path $script:BinDir "resume.ps1"
    # The byte order mark makes Windows PowerShell 5.1 read the file as UTF-8.
    [System.IO.File]::WriteAllText($resume, (Build-ResumeScript -ScriptPath $self), (New-Object System.Text.UTF8Encoding($true)))
    if (-not (Test-Path $script:RunOnceKey)) {
        New-Item -Path $script:RunOnceKey -Force | Out-Null
    }
    $cmd = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "' + $resume + '"'
    Set-ItemProperty -Path $script:RunOnceKey -Name $script:RunOnceName -Value $cmd
}

function Install-ScriptCopy {
    # The resume entry and later commands need this script at a fixed place.
    $target = Join-Path $script:BinDir "karakos-vm.ps1"
    if (-not (Test-Path $script:BinDir)) {
        New-Item -ItemType Directory -Force -Path $script:BinDir | Out-Null
    }
    if ($PSCommandPath -and ($PSCommandPath -ne $target)) {
        Copy-Item -Path $PSCommandPath -Destination $target -Force
    }
}

function Unregister-ResumeRunOnce {
    if (Test-Path $script:RunOnceKey) {
        Remove-ItemProperty -Path $script:RunOnceKey -Name $script:RunOnceName -ErrorAction SilentlyContinue
    }
}

function Get-StartMenuShortcutPath {
    $programs = [Environment]::GetFolderPath("Programs")
    if (-not $programs) {
        $programs = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
    }
    return (Join-Path $programs "Karakos.lnk")
}

function New-StartMenuShortcut {
    try {
        $shortcutPath = Get-StartMenuShortcutPath
        $dir = Split-Path -Parent $shortcutPath
        if (-not (Test-Path $dir)) {
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
        }
        # It runs `open`, which knows the port and opens the setup page before setup is done.
        $target = Join-Path $script:BinDir "karakos-vm.ps1"
        $shell = New-Object -ComObject WScript.Shell
        $sc = $shell.CreateShortcut($shortcutPath)
        $sc.TargetPath = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
        $sc.Arguments = '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $target + '" open'
        $sc.WindowStyle = 7
        $sc.Description = "Open the Karakos dashboard"
        $sc.Save()
    } catch {
        Write-PlainNote "Could not create the Start menu shortcut."
    }
}

function Remove-StartMenuShortcut {
    $shortcutPath = Get-StartMenuShortcutPath
    if (Test-Path $shortcutPath) {
        Remove-Item -Path $shortcutPath -Force -ErrorAction SilentlyContinue
    }
}

function Register-KeepAliveTask {
    # WSL ends a distribution when no Windows program uses it, services or not.
    # conhost --headless keeps the holding program without a window. The default
    # limit of a task is three days, so it is switched off here.
    try {
        $argStr = "--headless wsl.exe -d $($script:VmName) -u $($script:GuestUser) --cd / --exec sleep infinity"
        $action = New-ScheduledTaskAction -Execute (Join-Path $env:SystemRoot "System32\conhost.exe") -Argument $argStr
        $user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $user
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden `
            -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
            -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
        Register-ScheduledTask -TaskName $script:TaskName -Action $action -Trigger $trigger -Principal $principal -Settings $settings -Force -ErrorAction Stop | Out-Null
        Start-ScheduledTask -TaskName $script:TaskName -ErrorAction Stop
        # The task runs only while the user is signed in at the screen. From a
        # remote shell it waits, so hold the machine from here until then.
        for ($i = 0; $i -lt 10; $i++) {
            if ((Get-ScheduledTask -TaskName $script:TaskName).State -eq "Running") { return $true }
            Start-Sleep -Milliseconds 500
        }
        Start-Process -FilePath (Join-Path $env:SystemRoot "System32\conhost.exe") -ArgumentList $argStr -WindowStyle Hidden
        return $true
    } catch {
        [Console]::Error.WriteLine($_.Exception.Message)
        return $false
    }
}

function Stop-KeepAliveTask {
    try {
        Stop-ScheduledTask -TaskName $script:TaskName -ErrorAction SilentlyContinue
    } catch {
        # Ignore if task does not exist.
    }
}

function Unregister-KeepAliveTask {
    Stop-KeepAliveTask
    try {
        Unregister-ScheduledTask -TaskName $script:TaskName -Confirm:$false -ErrorAction SilentlyContinue
    } catch {
        # Ignore if task does not exist.
    }
}

function Test-LocalPort {
    param(
        [int]$Port,
        [int]$TimeoutMs = 1000
    )
    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $ar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        $connected = $ar.AsyncWaitHandle.WaitOne($TimeoutMs, $false)
        if ($connected -and $client.Connected) {
            $client.EndConnect($ar)
            return $true
        }
        return $false
    } catch {
        return $false
    } finally {
        if ($client) { $client.Close() }
    }
}

function Wait-LocalPort {
    param([int]$Port, [int]$Seconds = 30)
    for ($i = 0; $i -lt $Seconds; $i++) {
        if (Test-LocalPort -Port $Port) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}

function Get-WslConfContent {
    param([string]$User = $script:GuestUser)
    return "[boot]`nsystemd=true`n`n[user]`ndefault=$User`n`n[automount]`nenabled=false`n`n[interop]`nenabled=false`nappendWindowsPath=false`n"
}

function Write-GuestWslConf {
    $conf = Get-WslConfContent -User $script:GuestUser
    $user = $script:GuestUser
    $script = @"
set -e
id -u $user >/dev/null 2>&1 || { useradd --create-home --shell /bin/bash $user; passwd -l $user >/dev/null; }
cat > /etc/wsl.conf <<'KARAKOS_EOF'
$conf
KARAKOS_EOF
# All distributions share the kernel's table of program formats, and systemd empties
# it at start and at every stop: Windows programs would no longer start from the
# owner's other distributions. WSL mounts the table here before systemd runs, so this
# machine lets go of it first; without the mount systemd has nothing to empty.
units=/etc/systemd/system
mkdir -p `$units/sysinit.target.wants
cat > `$units/karakos-binfmt.service <<'KARAKOS_EOF'
[Unit]
Description=Leave the program formats that all WSL distributions share alone
DefaultDependencies=no
Before=sysinit.target

[Service]
Type=oneshot
ExecStart=/bin/umount -l /proc/sys/fs/binfmt_misc

[Install]
WantedBy=sysinit.target
KARAKOS_EOF
ln -sfn ../karakos-binfmt.service `$units/sysinit.target.wants/karakos-binfmt.service
for unit in systemd-binfmt.service proc-sys-fs-binfmt_misc.automount proc-sys-fs-binfmt_misc.mount; do
    ln -sfn /dev/null `$units/`$unit
done
"@
    $res = Invoke-Guest -User "root" -Script $script
    if ($res.ExitCode -ne 0) {
        [Console]::Error.WriteLine($res.Output)
        return $false
    }
    # Restart only this distribution, so that systemd starts in it.
    return ((Invoke-Wsl -Arguments @("--terminate", $script:VmName)).ExitCode -eq 0)
}

function Invoke-DownloadFile {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$OutFile,
        [string]$ProgressText = ""
    )
    Enable-Tls12
    $dir = Split-Path -Parent $OutFile
    if ($dir -and -not (Test-Path $dir)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    # Invoke-WebRequest in 5.1 is slow on big files and shows no usable progress.
    $request = [System.Net.HttpWebRequest]::Create($Url)
    $request.UserAgent = "karakos-installer"
    $request.Timeout = 30000
    $request.ReadWriteTimeout = 60000
    $response = $request.GetResponse()
    try {
        $total = $response.ContentLength
        $in = $response.GetResponseStream()
        $out = [System.IO.File]::Create($OutFile)
        try {
            $buffer = New-Object byte[] 1048576
            $done = 0
            $shown = 0
            while (($n = $in.Read($buffer, 0, $buffer.Length)) -gt 0) {
                $out.Write($buffer, 0, $n)
                $done += $n
                if ($ProgressText -and $total -gt 0) {
                    $pct = [int][Math]::Floor(100 * $done / $total)
                    if ($pct -ge $shown + 10) {
                        $shown = $pct
                        Write-ProgressEvent -Step "download" -Status "running" -Text "$ProgressText ($pct%)" -Percent (10 + [int]($pct / 5))
                    }
                }
            }
        } finally {
            $out.Close()
        }
        if ($total -gt 0 -and $done -ne $total) { throw "The download stopped early." }
    } finally {
        $response.Close()
    }
}

function Get-DownloadedRootfs {
    param([object]$Info)
    $sumsPath = Join-Path $script:CacheDir "SHA256SUMS"
    $rootfsPath = Join-Path $script:CacheDir $Info.FileName

    try {
        Invoke-DownloadFile -Url $Info.Sha256SumsUrl -OutFile $sumsPath
    } catch {
        Write-ProgressEvent -Step "download" -Status "failed" -Text "Could not download Ubuntu checksums from $($Info.Sha256SumsUrl)."
        return [PSCustomObject]@{ Ok = $false; Path = "" }
    }

    $sumsText = [System.IO.File]::ReadAllText($sumsPath)
    $expected = Get-ExpectedSha256 -Sha256SumsText $sumsText -FileName $Info.FileName
    if (-not $expected) {
        Write-ProgressEvent -Step "download" -Status "failed" -Text "Could not find a checksum entry for $($Info.FileName)."
        return [PSCustomObject]@{ Ok = $false; Path = "" }
    }

    # Reuse already verified download if present.
    if (Test-Path $rootfsPath) {
        $existingHash = (Get-FileHash -Path $rootfsPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($existingHash -eq $expected) {
            Write-ProgressEvent -Step "download" -Status "done" -Text "Ubuntu 24.04 is already downloaded and checked." -Percent 32
            return [PSCustomObject]@{ Ok = $true; Path = $rootfsPath }
        }
        Remove-Item -Path $rootfsPath -Force -ErrorAction SilentlyContinue
    }

    Write-ProgressEvent -Step "download" -Status "running" -Text "Downloading Ubuntu 24.04 (about 340 MB)." -Percent 10
    try {
        Invoke-DownloadFile -Url $Info.RootfsUrl -OutFile $rootfsPath -ProgressText "Downloading Ubuntu 24.04"
    } catch {
        [Console]::Error.WriteLine($_.Exception.Message)
        Remove-Item -Path $rootfsPath -Force -ErrorAction SilentlyContinue
        Write-ProgressEvent -Step "download" -Status "failed" -Text "The Ubuntu download did not finish. Check the internet connection, then try again."
        return [PSCustomObject]@{ Ok = $false; Path = "" }
    }

    Write-ProgressEvent -Step "verify" -Status "running" -Text "Checking the download."
    $actual = (Get-FileHash -Path $rootfsPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) {
        Remove-Item -Path $rootfsPath -Force -ErrorAction SilentlyContinue
        Write-ProgressEvent -Step "verify" -Status "failed" -Text "The downloaded Ubuntu image did not match its SHA-256 checksum."
        return [PSCustomObject]@{ Ok = $false; Path = "" }
    }

    Write-ProgressEvent -Step "verify" -Status "done" -Text "Ubuntu 24.04 is downloaded and checked." -Percent 32
    return [PSCustomObject]@{ Ok = $true; Path = $rootfsPath }
}

function Install-WslFeature {
    if (-not $ProgressJson) {
        Write-Host ""
        Write-Host "Karakos runs in a private Linux machine and needs a part of Windows called WSL."
        Write-Host "It is not installed yet. Windows will ask for permission to install it."
        Write-Host ""
    }
    if (-not $Yes) {
        if ($ProgressJson) {
            Write-ProgressEvent -Step "wsl" -Status "failed" -Text "WSL is not installed."
            return 1
        }
        $reply = Read-Host "Install WSL now? (Y/n)"
        if ($reply -match '^\s*n') {
            Write-Host "Nothing was changed."
            return 1
        }
    }

    Write-ProgressEvent -Step "wsl" -Status "running" -Text "Installing WSL. Windows asks for permission first." -Percent 3
    try {
        # Confirmed option at https://learn.microsoft.com/windows/wsl/basic-commands
        $proc = Start-Process -FilePath "wsl.exe" -ArgumentList @("--install", "--no-distribution") -Verb RunAs -Wait -PassThru
        $code = [int]$proc.ExitCode
    } catch {
        Write-ProgressEvent -Step "wsl" -Status "failed" -Text "Windows did not give permission to install WSL. Nothing was changed."
        return 1
    }

    # 3010 is ERROR_SUCCESS_REBOOT_REQUIRED.
    if ($code -ne 0 -and $code -ne 3010) {
        Write-ProgressEvent -Step "wsl" -Status "failed" -Text "WSL could not be installed (code $code)."
        return 1
    }
    $script:WslJustInstalled = $true
    if ($code -eq 3010 -or -not (Test-WslInstalled)) {
        return (Request-Restart)
    }
    Write-ProgressEvent -Step "wsl" -Status "done" -Text "WSL is ready." -Percent 8
    return 0
}

function Request-Restart {
    Register-ResumeRunOnce
    Write-ProgressEvent -Step "restart" -Status "done" -Text "WSL is installed and needs one restart of this PC. After you sign in again, the installation goes on by itself."
    return 3
}

function Convert-GuestProgressLine {
    # The guest counts from 0 to 100; its part of the whole is 45 to 90.
    param([string]$Line)
    $m = [regex]::Match($Line, '"percent":\s*(\d+)')
    if (-not $m.Success) { return $Line }
    $p = 45 + [int][Math]::Floor([int]$m.Groups[1].Value * 45 / 100)
    return $Line.Substring(0, $m.Index) + '"percent":' + $p + $Line.Substring($m.Index + $m.Length)
}

function Invoke-GuestBootstrap {
    param([string]$RefBranch)
    Write-ProgressEvent -Step "bootstrap" -Status "running" -Text "Installing the parts Karakos needs." -Percent 45
    $flag = if ($ProgressJson) { "--progress-json" } else { "" }
    $url = ConvertTo-ShellQuoted "https://raw.githubusercontent.com/$($script:KarakosRepo)/$RefBranch/bin/vm/guest-bootstrap.sh"
    $repoUrl = ConvertTo-ShellQuoted $script:KarakosRepoUrl
    $ref = ConvertTo-ShellQuoted $RefBranch
    # The newest script first: the copy in the clone may hold the fault that
    # stopped an earlier run.
    $script = @"
set -euo pipefail
boot="`$(mktemp)"
for _ in 1 2 3 4 5; do
    curl -fsSL $url -o "`$boot" && break
    sleep 2
done
[ -s "`$boot" ] || cp "$($script:CheckoutDir)/bin/vm/guest-bootstrap.sh" "`$boot" || exit 5
KARAKOS_REPO_URL=$repoUrl KARAKOS_BRANCH=$ref bash "`$boot" $flag < /dev/null
rm -f "`$boot"
"@
    $res = Invoke-Guest -User "root" -Script $script -OnLine {
        param($line)
        if ($ProgressJson) { Write-Line (Convert-GuestProgressLine $line) } else { Write-Host "    $line" }
    }
    if ($res.ExitCode -ne 0) {
        Write-ProgressEvent -Step "bootstrap" -Status "failed" -Text "Karakos could not be set up inside its Linux machine. Run create again: it goes on where it stopped."
        if ($res.ExitCode -eq 5) { return 5 }
        return 1
    }
    Write-ProgressEvent -Step "bootstrap" -Status "done" -Text "Karakos is ready inside its Linux machine." -Percent 90
    return 0
}

function Copy-AnswersToGuest {
    param([string]$Text, [string]$Option = "")
    $b64 = [Convert]::ToBase64String($script:Utf8.GetBytes($Text))
    # The shell reads this from stdin, and base64 is given to a here-document,
    # so the answers never show up in a process list.
    $script = @"
set -eo pipefail
base64 -d <<'KARAKOS_EOF' | bash $($script:CheckoutDir)/bin/vm/guest-answers.sh $Option 2>&1
$b64
KARAKOS_EOF
"@
    $res = Invoke-Guest -Script $script -OnLine { param($line) [Console]::Error.WriteLine("    $line") }
    return ($res.ExitCode -eq 0)
}

function Get-GuestStatusObject {
    $hostInfo = Get-HostInfo
    $defaults = Get-VmDefaults -HostInfo $hostInfo
    $base = [ordered]@{
        state         = "absent"
        setup_done    = $false
        dashboard_url = ""
        version       = ""
        defaults      = [ordered]@{
            memory = $defaults.Memory
            disk   = $defaults.Disk
            cpus   = $defaults.Cpus
        }
        host          = [ordered]@{
            memory    = $hostInfo.Memory
            disk_free = $hostInfo.DiskFree
            cpus      = $hostInfo.Cpus
        }
        wslconfig_note = "In WSL, memory, processors and network mode belong to all Linux distributions together."
        wsl_installed  = $true
    }

    if (-not (Test-WslInstalled)) {
        $base.wsl_installed = $false
        return $base
    }
    if (-not (Test-KarakosDistroExists)) {
        return $base
    }

    # Asking the guest would start it, so look first.
    if (-not (Test-KarakosDistroRunning)) {
        $base.state = "stopped"
        return $base
    }
    $base.state = "running"
    $res = Invoke-Guest -Script "bash '$($script:CheckoutDir)/bin/vm/guest-status.sh'"
    if ($res.ExitCode -eq 0 -and $res.StdOut) {
        try {
            $guest = $res.StdOut | ConvertFrom-Json
            $base.setup_done = [bool]$guest.setup_done
            $base.dashboard_url = [string]$guest.dashboard_url
            $base.version = [string]$guest.version
            # Before setup nothing of Karakos runs yet, and that is not "stopped".
            if ($base.setup_done) { $base.state = [string]$guest.state }
        } catch {
            [Console]::Error.WriteLine("The Linux machine gave no readable status.")
        }
    }
    return $base
}

function Get-SetupUrlFromGuest {
    # An address works once; the guest script asks the setup server for a new one.
    $res = Invoke-Guest -Script "bash '$($script:CheckoutDir)/bin/vm/guest-setup-url.sh'"
    if ($res.ExitCode -eq 0) { return $res.StdOut }
    return ""
}

function Open-Address {
    param([string]$Url)
    try {
        Start-Process $Url
    } catch {
        Write-PlainNote "Open this address in your browser: $Url"
    }
}

function Test-ImportNeedsRestartOrFirmware {
    # Codes that wsl.exe prints when the virtual machine platform is not there.
    param([string]$Text)
    return ($Text -match '0x80370102|0x80370114|0x8007019e|0x800701bc|HCS_E_HYPERV_NOT_INSTALLED|HCS_E_SERVICE_NOT_AVAILABLE')
}

function Invoke-Create {
    $refBranch = if ($Branch) { $Branch } else { $script:DefaultBranch }

    if ($Cli -and $Gui) {
        Write-Problem "Choose either -Cli or -Gui, not both."
        return 2
    }
    if ($refBranch -notmatch '^[A-Za-z0-9._/-]+$') {
        Write-Problem "Not a branch name: $refBranch"
        return 2
    }
    if ($Answers -and -not (Test-Path -LiteralPath $Answers -PathType Leaf)) {
        Write-Problem "Answers file not found: $Answers"
        return 2
    }
    if ($Answers) { $script:Answers = (Resolve-Path -LiteralPath $Answers).ProviderPath }

    $hostInfo = Get-HostInfo
    if ($hostInfo.Build -gt 0 -and $hostInfo.Build -lt $script:MinWindowsBuild) {
        Write-ProgressEvent -Step "check" -Status "failed" -Text "Karakos needs Windows 10 version 2004 (build 19041) or later."
        return 4
    }
    if (Test-VirtualizationOff) {
        Write-ProgressEvent -Step "check" -Status "failed" -Text "Virtualization is turned off in this PC's firmware settings. The PC maker's support page says how to turn it on."
        return 4
    }

    Install-ScriptCopy
    if (Test-WslInstalled) {
        Write-ProgressEvent -Step "wsl" -Status "done" -Text "WSL is ready." -Percent 8
    } else {
        $wslCode = Install-WslFeature
        if ($wslCode -ne 0) { return $wslCode }
    }

    $distroExists = Test-KarakosDistroExists
    if ($distroExists -and -not (Test-KarakosMarker)) {
        Write-ProgressEvent -Step "taken" -Status "failed" -Text "Another Linux machine is called '$($script:VmName)'. This installer did not make it, so nothing was changed."
        return 4
    }

    if ($Memory -gt 0 -or $Cpus -gt 0 -or $Lan) {
        [void](Update-WslConfig -MemoryGiB $Memory -ProcessorCount $Cpus -EnableLan:$Lan -AssumeYes:$Yes)
    }

    if (-not $distroExists) {
        $info = Get-UbuntuRootfsInfo -Arch $hostInfo.Arch
        $dl = Get-DownloadedRootfs -Info $info
        if (-not $dl.Ok) { return 5 }

        if (-not (Test-Path $script:VmDir)) {
            New-Item -ItemType Directory -Force -Path $script:VmDir | Out-Null
        }

        Write-ProgressEvent -Step "import" -Status "running" -Text "Making the private Linux machine." -Percent 34
        $imp = Invoke-Wsl -Arguments @("--import", $script:VmName, $script:VmDir, $dl.Path, "--version", "2")
        if ($imp.ExitCode -ne 0) {
            [Console]::Error.WriteLine($imp.Output)
            if (Test-ImportNeedsRestartOrFirmware $imp.Output) {
                if ($script:WslJustInstalled) { return (Request-Restart) }
                Write-ProgressEvent -Step "import" -Status "failed" -Text "Windows cannot start a Linux machine. Turn on 'Virtual Machine Platform' in Windows features and virtualization in the PC's firmware settings, then try again."
                return 4
            }
            Write-ProgressEvent -Step "import" -Status "failed" -Text "The private Linux machine could not be made."
            return 1
        }
        # Marked at once: a run that stops after this point can go on later.
        $mark = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", "root", "--cd", "/", "--exec", "touch", $script:MarkerFile)
        if ($mark.ExitCode -ne 0) {
            [Console]::Error.WriteLine($mark.Output)
            [void](Invoke-Wsl -Arguments @("--unregister", $script:VmName))
            Write-ProgressEvent -Step "import" -Status "failed" -Text "The private Linux machine did not start."
            return 1
        }
        # The download is not needed again, and it is 340 MB.
        Remove-Item -Path $script:CacheDir -Recurse -Force -ErrorAction SilentlyContinue
        Write-ProgressEvent -Step "import" -Status "done" -Text "The private Linux machine is made." -Percent 40
    } else {
        Write-ProgressEvent -Step "import" -Status "done" -Text "Going on with the Linux machine that is already here." -Percent 40
    }

    $confOk = (Invoke-Guest -User "root" -Script "grep -q '^systemd=true' /etc/wsl.conf && id -u $($script:GuestUser) >/dev/null 2>&1").ExitCode -eq 0
    if (-not $confOk -and -not (Write-GuestWslConf)) {
        Write-ProgressEvent -Step "configure" -Status "failed" -Text "The private Linux machine could not be prepared."
        return 1
    }
    if ($Disk -gt 0 -and -not $distroExists) {
        $resize = Invoke-Wsl -Arguments @("--manage", $script:VmName, "--resize", "${Disk}GB")
        if ($resize.ExitCode -ne 0) {
            [Console]::Error.WriteLine($resize.Output)
            Write-PlainNote "The disk limit could not be set. The disk grows as it is used."
        }
    }

    $kept = Register-KeepAliveTask
    if (-not $kept) {
        Write-PlainNote "Karakos could not be set to start when you sign in. Run 'karakos-vm.ps1 start' after each sign-in."
    }

    $bootCode = Invoke-GuestBootstrap -RefBranch $refBranch
    if ($bootCode -ne 0) { return $bootCode }

    if ($Answers) {
        $answersText = [System.IO.File]::ReadAllText($Answers)
        if ($Cli -or $Gui) {
            if (-not (Copy-AnswersToGuest -Text $answersText)) {
                Write-ProgressEvent -Step "answers" -Status "failed" -Text "The answers file could not be copied."
                return 1
            }
            Write-ProgressEvent -Step "answers" -Status "done" -Text "The answers file is copied." -Percent 94
        } else {
            Write-ProgressEvent -Step "answers" -Status "running" -Text "Setting up Karakos from the answers file." -Percent 92
            if (-not (Copy-AnswersToGuest -Text $answersText -Option "--install")) {
                Write-ProgressEvent -Step "answers" -Status "failed" -Text "Karakos could not be set up from the answers file. The lines above say why."
                return 1
            }
            Write-ProgressEvent -Step "answers" -Status "done" -Text "Karakos is set up." -Percent 97
        }
    } elseif ($Lan) {
        # Mirrored networking shows other devices only what listens on the
        # network, so setup starts with that choice switched on.
        if (-not (Copy-AnswersToGuest -Text '{"dashboard_lan": "true"}' -Option "--only-if-none")) {
            Write-PlainNote "In setup, turn on 'Open the dashboard from other devices'."
        }
    }

    New-StartMenuShortcut
    Unregister-ResumeRunOnce

    if ($Cli) {
        $code = Invoke-GuestTerminal -GuestCommand "cd $($script:CheckoutDir) && exec .venv/bin/python3 bin/setup-cli.py"
        if ($code -ne 0) { return 1 }
    } elseif ($Gui) {
        $setupUrl = Get-SetupUrlFromGuest
        if ($setupUrl) {
            if (-not (Wait-LocalPort -Port $script:SetupPort)) {
                Write-ProgressEvent -Step "setup-url" -Status "failed" -Text "The setup page runs, but Windows cannot reach it on port $($script:SetupPort). Another program may use that port."
                return 1
            }
            Open-Address -Url $setupUrl
        } elseif (-not (Get-GuestStatusObject).setup_done) {
            Write-ProgressEvent -Step "setup-url" -Status "failed" -Text "The setup page did not start."
            return 1
        }
    }

    Write-ProgressEvent -Step "create" -Status "done" -Text "The Karakos Linux machine is ready." -Percent 100
    return 0
}

function Test-Installed {
    if ((Test-WslInstalled) -and (Test-KarakosDistroExists)) { return $true }
    Write-Problem "Karakos is not installed yet."
    return $false
}

function Invoke-Start {
    if (-not (Test-Installed)) { return 1 }
    Write-ProgressEvent -Step "start" -Status "running" -Text "Starting Karakos." -Percent 20
    $kept = Register-KeepAliveTask
    # The services start with the machine; this covers a machine that was already up.
    $res = Invoke-Guest -Script "[ ! -f '$($script:CheckoutDir)/config/.env' ] || systemctl --user start karakos.target"
    if ($res.ExitCode -ne 0) {
        [Console]::Error.WriteLine($res.Output)
        Write-ProgressEvent -Step "start" -Status "failed" -Text "The Linux machine runs, but Karakos did not start in it."
        return 1
    }
    if (-not $kept) {
        Write-ProgressEvent -Step "start" -Status "failed" -Text "Karakos started, but Windows may stop it after a few seconds, because its background task could not be made."
        return 1
    }
    Write-ProgressEvent -Step "start" -Status "done" -Text "Karakos is running." -Percent 100
    return 0
}

function Invoke-Stop {
    if (-not (Test-Installed)) { return 1 }
    Write-ProgressEvent -Step "stop" -Status "running" -Text "Stopping Karakos." -Percent 20
    Stop-KeepAliveTask
    # End the services first, so that they can save their work.
    if (Test-KarakosDistroRunning) {
        [void](Invoke-Guest -Script "timeout 30 systemctl --user stop karakos.target || true")
    }
    $res = Invoke-Wsl -Arguments @("--terminate", $script:VmName)
    if ($res.ExitCode -ne 0) {
        [Console]::Error.WriteLine($res.Output)
        Write-ProgressEvent -Step "stop" -Status "failed" -Text "Karakos could not be stopped."
        return 1
    }
    Write-ProgressEvent -Step "stop" -Status "done" -Text "Karakos is stopped. It starts again when you sign in to Windows." -Percent 100
    return 0
}

function Invoke-Status {
    $status = Get-GuestStatusObject
    if ($Json) {
        Write-Line ($status | ConvertTo-Json -Compress -Depth 4)
        return 0
    }
    Write-Line "State: $($status.state)"
    Write-Line "Setup done: $(([string]$status.setup_done).ToLowerInvariant())"
    if ($status.dashboard_url) { Write-Line "Dashboard: $($status.dashboard_url)" }
    if ($status.version) { Write-Line "Version: $($status.version)" }
    Write-Line $status.wslconfig_note
    return 0
}

function Invoke-Url {
    $status = Get-GuestStatusObject
    if (-not $status.dashboard_url) {
        Write-Problem "No dashboard address is available yet."
        return 1
    }
    Write-Line $status.dashboard_url
    return 0
}

function Invoke-Open {
    if (-not (Test-Installed)) { return 1 }
    if (-not (Test-KarakosDistroRunning)) {
        $code = Invoke-Start
        if ($code -ne 0) { return $code }
    }
    $url = (Get-GuestStatusObject).dashboard_url
    if ($url) {
        [void](Wait-LocalPort -Port ([Uri]$url).Port -Seconds 60)
    } else {
        $url = Get-SetupUrlFromGuest
    }
    if (-not $url) {
        Write-Problem "Karakos has no page to open yet."
        return 1
    }
    Open-Address -Url $url
    return 0
}

function Invoke-Password {
    if ([Console]::IsOutputRedirected) {
        Write-Problem "The dashboard password is shown in a terminal only."
        return 1
    }
    if (-not (Test-Installed)) { return 1 }
    $res = Invoke-Guest -Script "grep -E '^DASHBOARD_PASSWORD=' '$($script:CheckoutDir)/config/.env' | tail -n1 | cut -d= -f2-"
    $value = ([string]$res.StdOut).Trim().Trim('"').Trim("'")
    if (-not $value) {
        Write-Problem "There is no dashboard password yet. Finish the setup first."
        return 1
    }
    Write-Line $value
    return 0
}

function Invoke-SetupUrl {
    if (-not (Test-Installed)) { return 1 }
    $url = Get-SetupUrlFromGuest
    if (-not $url) {
        Write-Problem "The setup page is not running. Karakos may be set up already."
        return 1
    }
    Write-Line $url
    return 0
}

function Invoke-Logs {
    if (-not (Test-Installed)) { return 1 }
    $follow = if ([Console]::IsOutputRedirected) { "-n 100 --no-pager" } else { "-f" }
    return (Invoke-GuestTerminal -GuestCommand "exec journalctl --user -u 'karakos-*' $follow")
}

function Invoke-Upgrade {
    param([string]$Ref = "")
    if (-not (Test-Installed)) { return 1 }
    if (-not $Ref) { $Ref = if ($Branch) { $Branch } else { $script:DefaultBranch } }
    if ($Ref -notmatch '^[A-Za-z0-9._/-]+$') {
        Write-Problem "Not a version or branch name: $Ref"
        return 2
    }
    Write-ProgressEvent -Step "upgrade" -Status "running" -Text "Updating Karakos." -Percent 20
    $res = Invoke-Guest -Script "KARAKOS_REF='$Ref' bash '$($script:CheckoutDir)/bin/native-upgrade.sh' < /dev/null" -OnLine {
        param($line)
        [Console]::Error.WriteLine($line)
    }
    if ($res.ExitCode -ne 0) {
        Write-ProgressEvent -Step "upgrade" -Status "failed" -Text "Karakos could not be updated."
        return 1
    }
    Write-ProgressEvent -Step "upgrade" -Status "done" -Text "Karakos is up to date." -Percent 100
    return 0
}

function Invoke-Uninstall {
    # Look before anything is removed: a distribution that somebody else made stays.
    $distroExists = (Test-WslInstalled) -and (Test-KarakosDistroExists)
    if ($distroExists -and -not (Test-KarakosMarker)) {
        Write-ProgressEvent -Step "taken" -Status "failed" -Text "Another Linux machine is called '$($script:VmName)'. This installer did not make it, so nothing was removed."
        return 4
    }
    if (-not $Yes) {
        if ($ProgressJson) {
            Write-Problem "Uninstall needs -Yes when no one can answer."
            return 2
        }
        Write-Host "This deletes the Karakos Linux machine with its settings, its memory and its conversations."
        Write-Host "It cannot be undone. WSL, your Discord messages and your other files stay."
        $confirm = Read-Host "Type karakos to confirm"
        if ($confirm.Trim().ToLowerInvariant() -ne "karakos") {
            Write-Host "Nothing was removed."
            return 1
        }
    }

    Write-ProgressEvent -Step "uninstall" -Status "running" -Text "Removing Karakos." -Percent 20
    Unregister-KeepAliveTask
    if ($distroExists) {
        $res = Invoke-Wsl -Arguments @("--unregister", $script:VmName)
        if ($res.ExitCode -ne 0) {
            [Console]::Error.WriteLine($res.Output)
            Write-ProgressEvent -Step "uninstall" -Status "failed" -Text "The Karakos Linux machine could not be removed."
            return 1
        }
    }
    Remove-StartMenuShortcut
    Unregister-ResumeRunOnce
    if (Test-Path $script:InstallRoot) {
        Remove-Item -Path $script:InstallRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
    Write-ProgressEvent -Step "uninstall" -Status "done" -Text "Karakos is uninstalled." -Percent 100
    return 0
}

function Parse-ExtraArgs {
    param([string[]]$ArgList)
    for ($i = 0; $i -lt $ArgList.Count; $i++) {
        $a = $ArgList[$i]
        switch ($a) {
            "--json" { $script:Json = $true }
            "--progress-json" { $script:ProgressJson = $true }
            "--lan" { $script:Lan = $true }
            "--cli" { $script:Cli = $true }
            "--gui" { $script:Gui = $true }
            "--yes" { $script:Yes = $true }
            "--resumed" { $script:Resumed = $true }
            "--memory" {
                if ($i + 1 -ge $ArgList.Count) { return 2 }
                $i++
                $script:Memory = [int]$ArgList[$i]
            }
            "--disk" {
                if ($i + 1 -ge $ArgList.Count) { return 2 }
                $i++
                $script:Disk = [int]$ArgList[$i]
            }
            "--cpus" {
                if ($i + 1 -ge $ArgList.Count) { return 2 }
                $i++
                $script:Cpus = [int]$ArgList[$i]
            }
            "--branch" {
                if ($i + 1 -ge $ArgList.Count) { return 2 }
                $i++
                $script:Branch = $ArgList[$i]
            }
            "--answers" {
                if ($i + 1 -ge $ArgList.Count) { return 2 }
                $i++
                $script:Answers = $ArgList[$i]
            }
            default {
                if ($Command -eq "upgrade" -and -not $script:UpgradeRef -and -not $a.StartsWith("-")) {
                    $script:UpgradeRef = $a
                } else {
                    Write-Problem "Unknown option '$a'."
                    return 2
                }
            }
        }
    }
    return 0
}

function Main {
    $parseCode = Parse-ExtraArgs -ArgList $ExtraArgs
    if ($parseCode -ne 0) { return $parseCode }

    $verb = if ($Command) { $Command.Trim().ToLowerInvariant() } else { "status" }
    switch ($verb) {
        "create"    { return (Invoke-Create) }
        "start"     { return (Invoke-Start) }
        "stop"      { return (Invoke-Stop) }
        "status"    { return (Invoke-Status) }
        "open"      { return (Invoke-Open) }
        "url"       { return (Invoke-Url) }
        "password"  { return (Invoke-Password) }
        "setup-url" { return (Invoke-SetupUrl) }
        "logs"      { return (Invoke-Logs) }
        "upgrade"   { return (Invoke-Upgrade -Ref $script:UpgradeRef) }
        "uninstall" { return (Invoke-Uninstall) }
        default {
            Write-Problem "Usage: karakos-vm.ps1 <create|start|stop|status|open|url|password|setup-url|logs|upgrade|uninstall> [options]"
            return 2
        }
    }
}

if (-not $NoRun) {
    try {
        $exitCode = Main
    } catch {
        Write-ProgressEvent -Step "error" -Status "failed" -Text "Something went wrong: $($_.Exception.Message)"
        [Console]::Error.WriteLine($_.ScriptStackTrace)
        $exitCode = 1
    }
    exit [int](@($exitCode)[-1])
}
