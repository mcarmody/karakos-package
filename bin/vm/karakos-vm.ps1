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
$script:CheckoutDir = "/home/karakos/karakos"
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

function Invoke-Wsl {
    param(
        [string[]]$Arguments = @(),
        [switch]$Interactive
    )
    $wslExe = "wsl.exe"
    if ($Interactive) {
        & $wslExe @Arguments
        $code = $LASTEXITCODE
        return [PSCustomObject]@{
            ExitCode = if ($null -eq $code) { 0 } else { [int]$code }
            Output   = ""
        }
    }

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $wslExe
    $escaped = $Arguments | ForEach-Object {
        if ($_ -match '[\s"]') {
            '"' + ($_ -replace '"', '\"') + '"'
        } else {
            $_
        }
    }
    $psi.Arguments = $escaped -join " "
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true

    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    [void]$proc.Start()

    $stdoutMs = New-Object System.IO.MemoryStream
    $stderrMs = New-Object System.IO.MemoryStream
    $proc.StandardOutput.BaseStream.CopyTo($stdoutMs)
    $proc.StandardError.BaseStream.CopyTo($stderrMs)
    $proc.WaitForExit()

    $stdoutBytes = $stdoutMs.ToArray()
    $stderrBytes = $stderrMs.ToArray()
    $stdoutText = Decode-WslBytes -Bytes $stdoutBytes
    $stderrText = Decode-WslBytes -Bytes $stderrBytes
    $combined = $stdoutText
    if ($stderrText) {
        if ($combined) { $combined = $combined + "`n" + $stderrText } else { $combined = $stderrText }
    }

    return [PSCustomObject]@{
        ExitCode = [int]$proc.ExitCode
        Output   = $combined.Trim()
        StdOut   = $stdoutText.Trim()
        StdErr   = $stderrText.Trim()
    }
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
        Write-Output $jsonLine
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
        $res = Invoke-Wsl -Arguments @("--status")
        if ($res.ExitCode -eq 0) {
            return $true
        }
        $out = ConvertFrom-WslOutput -Raw $res.Output
        if ($out -match "Default Version:\s*[12]" -or $out -match "WSL version:") {
            return $true
        }
        return $false
    } catch {
        return $false
    }
}

function Test-KarakosDistroExists {
    $res = Invoke-Wsl -Arguments @("--list", "--quiet")
    if ($res.ExitCode -ne 0) { return $false }
    $out = ConvertFrom-WslOutput -Raw $res.Output
    $lines = $out -split "`r?`n"
    foreach ($line in $lines) {
        if ($line.Trim() -eq $script:VmName) {
            return $true
        }
    }
    return $false
}

function Test-KarakosMarker {
    $res = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", "root", "--", "test", "-f", $script:MarkerFile)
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

function Build-ResumeCommand {
    param([string]$ScriptPath)
    $parts = New-Object System.Collections.Generic.List[string]
    $parts.Add("powershell.exe -NoProfile -ExecutionPolicy Bypass -File")
    $parts.Add('"' + $ScriptPath + '"')
    $parts.Add("create")
    $parts.Add("-Resumed")
    if ($Branch) { $parts.Add("-Branch"); $parts.Add('"' + $Branch + '"') }
    if ($Memory -gt 0) { $parts.Add("-Memory"); $parts.Add([string]$Memory) }
    if ($Disk -gt 0) { $parts.Add("-Disk"); $parts.Add([string]$Disk) }
    if ($Cpus -gt 0) { $parts.Add("-Cpus"); $parts.Add([string]$Cpus) }
    if ($Lan) { $parts.Add("-Lan") }
    if ($Cli) { $parts.Add("-Cli") }
    if ($Gui) { $parts.Add("-Gui") }
    if ($Answers) { $parts.Add("-Answers"); $parts.Add('"' + $Answers + '"') }
    if ($ProgressJson) { $parts.Add("-ProgressJson") }
    return ($parts -join " ")
}

function Register-ResumeRunOnce {
    param([string]$ScriptPath)
    $cmd = Build-ResumeCommand -ScriptPath $ScriptPath
    if (-not (Test-Path $script:RunOnceKey)) {
        New-Item -Path $script:RunOnceKey -Force | Out-Null
    }
    Set-ItemProperty -Path $script:RunOnceKey -Name $script:RunOnceName -Value $cmd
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
    param([string]$TargetUrl = "http://127.0.0.1:$($script:DashboardPort)")
    try {
        $shortcutPath = Get-StartMenuShortcutPath
        $dir = Split-Path -Parent $shortcutPath
        if (-not (Test-Path $dir)) {
            New-Item -ItemType Directory -Force -Path $dir | Out-Null
        }
        $shell = New-Object -ComObject WScript.Shell
        $sc = $shell.CreateShortcut($shortcutPath)
        $sc.TargetPath = $TargetUrl
        $sc.Description = "Open the Karakos dashboard"
        $sc.Save()
    } catch {
        Write-PlainNote "Could not create the Start menu shortcut. Open $TargetUrl in your browser."
    }
}

function Remove-StartMenuShortcut {
    $shortcutPath = Get-StartMenuShortcutPath
    if (Test-Path $shortcutPath) {
        Remove-Item -Path $shortcutPath -Force -ErrorAction SilentlyContinue
    }
}

function Register-KeepAliveTask {
    try {
        $argStr = "-NoProfile -WindowStyle Hidden -Command `"& wsl.exe -d $($script:VmName) --exec sh -c 'while true; do sleep 3600; done'`""
        $action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argStr
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden
        Register-ScheduledTask -TaskName $script:TaskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
        Start-ScheduledTask -TaskName $script:TaskName -ErrorAction SilentlyContinue
    } catch {
        Write-PlainNote "Could not register the logon task for Karakos. You can run 'karakos-vm.ps1 start' after sign-in."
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

function Test-ForwardedPorts {
    param([int]$DashboardPort = $script:DashboardPort, [int]$SetupPort = $script:SetupPort)
    $dashOk = Test-LocalPort -Port $DashboardPort
    $setupOk = Test-LocalPort -Port $SetupPort
    if (-not $dashOk -and -not $setupOk) {
        Write-PlainNote "Neither port $DashboardPort nor port $SetupPort answered on localhost yet, so WSL localhost forwarding may need a moment or a restart."
    }
    return [PSCustomObject]@{
        Dashboard = $dashOk
        Setup     = $setupOk
    }
}

function Get-WslConfContent {
    param([string]$User = $script:GuestUser)
    return "[boot]`nsystemd=true`n`n[user]`ndefault=$User`n`n[automount]`nenabled=false`n`n[interop]`nenabled=false`n"
}

function Write-GuestWslConf {
    $conf = Get-WslConfContent -User $script:GuestUser
    $confB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($conf))
    $setupCmd = "id -u $($script:GuestUser) >/dev/null 2>&1 || useradd -m -s /bin/bash $($script:GuestUser); echo '$confB64' | base64 -d > /etc/wsl.conf; touch $($script:MarkerFile)"
    $res = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", "root", "--", "sh", "-c", $setupCmd)
    if ($res.ExitCode -ne 0) {
        throw "Could not write /etc/wsl.conf inside $($script:VmName): $($res.Output)"
    }
    # Terminate only the karakos distribution so systemd starts cleanly on next launch.
    $termRes = Invoke-Wsl -Arguments @("--terminate", $script:VmName)
    if ($termRes.ExitCode -ne 0) {
        throw "Could not restart $($script:VmName): $($termRes.Output)"
    }
}

function Invoke-DownloadFile {
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$OutFile
    )
    Enable-Tls12
    $dir = Split-Path -Parent $OutFile
    if ($dir -and -not (Test-Path $dir)) {
        New-Item -ItemType Directory -Force -Path $dir | Out-Null
    }
    Invoke-WebRequest -Uri $Url -OutFile $OutFile -UseBasicParsing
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
            Write-ProgressEvent -Step "download" -Status "done" -Text "Ubuntu 24.04 image already downloaded and verified." -Percent 100
            return [PSCustomObject]@{ Ok = $true; Path = $rootfsPath }
        }
        Remove-Item -Path $rootfsPath -Force -ErrorAction SilentlyContinue
    }

    Write-ProgressEvent -Step "download" -Status "running" -Text "Downloading Ubuntu 24.04 for $($Info.Arch)..."
    try {
        Invoke-DownloadFile -Url $Info.RootfsUrl -OutFile $rootfsPath
    } catch {
        Write-ProgressEvent -Step "download" -Status "failed" -Text "Ubuntu 24.04 download failed."
        return [PSCustomObject]@{ Ok = $false; Path = "" }
    }

    Write-ProgressEvent -Step "verify" -Status "running" -Text "Checking the download checksum..."
    $actual = (Get-FileHash -Path $rootfsPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) {
        Remove-Item -Path $rootfsPath -Force -ErrorAction SilentlyContinue
        Write-ProgressEvent -Step "verify" -Status "failed" -Text "The downloaded Ubuntu image did not match its SHA-256 checksum."
        return [PSCustomObject]@{ Ok = $false; Path = "" }
    }

    Write-ProgressEvent -Step "verify" -Status "done" -Text "Ubuntu 24.04 image downloaded and verified." -Percent 100
    return [PSCustomObject]@{ Ok = $true; Path = $rootfsPath }
}

function Install-WslFeature {
    Write-Host ""
    Write-Host "WSL (Windows Subsystem for Linux) is not installed yet."
    Write-Host "Karakos needs WSL to run its private Linux machine."
    Write-Host "Windows will ask for administrator permission to install WSL."
    Write-Host ""

    $reply = "y"
    if (-not $Yes) {
        $reply = Read-Host "Install WSL now? (Y/n)"
    }
    if ($reply -eq "n" -or $reply -eq "N") {
        Write-ProgressEvent -Step "wsl" -Status "failed" -Text "WSL installation was cancelled."
        return 4
    }

    Write-ProgressEvent -Step "wsl" -Status "running" -Text "Installing WSL (you may see an administrator prompt)..."
    try {
        # Confirmed option at https://learn.microsoft.com/windows/wsl/basic-commands
        $proc = Start-Process -FilePath "wsl.exe" -ArgumentList @("--install", "--no-distribution") -Verb RunAs -Wait -PassThru
        $code = [int]$proc.ExitCode
    } catch {
        Write-ProgressEvent -Step "wsl" -Status "failed" -Text "Could not start the WSL installer with administrator permission."
        return 1
    }

    # Exit 3010 is ERROR_SUCCESS_REBOOT_REQUIRED.
    if ($code -eq 3010 -or -not (Test-WslInstalled)) {
        $selfPath = $PSCommandPath
        if (-not $selfPath) { $selfPath = Join-Path $script:BinDir "karakos-vm.ps1" }
        Register-ResumeRunOnce -ScriptPath $selfPath
        Write-ProgressEvent -Step "wsl" -Status "done" -Text "WSL is installed. Restart this PC to continue setup."
        Write-Host ""
        Write-Host "A restart is required. After you sign back in, Karakos setup will resume automatically."
        return 3
    }

    if ($code -ne 0) {
        Write-ProgressEvent -Step "wsl" -Status "failed" -Text "WSL installation failed (exit code $code)."
        return 1
    }

    Write-ProgressEvent -Step "wsl" -Status "done" -Text "WSL is ready."
    return 0
}

function Invoke-GuestBootstrap {
    param([string]$RefBranch)
    Write-ProgressEvent -Step "bootstrap" -Status "running" -Text "Installing the parts Karakos needs..."
    $localBootstrap = ""
    if ($PSScriptRoot) {
        $cand = Join-Path $PSScriptRoot "guest-bootstrap.sh"
        if (Test-Path $cand) { $localBootstrap = $cand }
    }

    $progFlag = if ($ProgressJson) { "--progress-json" } else { "" }
    if ($localBootstrap) {
        $b64 = [Convert]::ToBase64String([System.IO.File]::ReadAllBytes($localBootstrap))
        $cmd = "echo '$b64' | base64 -d > /tmp/karakos-bootstrap.sh && chmod +x /tmp/karakos-bootstrap.sh && KARAKOS_BRANCH='$RefBranch' /tmp/karakos-bootstrap.sh $progFlag"
    } else {
        $url = "https://raw.githubusercontent.com/$($script:KarakosRepo)/$RefBranch/bin/vm/guest-bootstrap.sh"
        $cmd = "curl -fsSL '$url' -o /tmp/karakos-bootstrap.sh && chmod +x /tmp/karakos-bootstrap.sh && KARAKOS_BRANCH='$RefBranch' /tmp/karakos-bootstrap.sh $progFlag"
    }

    $res = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", "root", "--", "sh", "-c", $cmd)
    if ($res.ExitCode -ne 0) {
        Write-ProgressEvent -Step "bootstrap" -Status "failed" -Text "Guest bootstrap failed."
        if ($res.Output) { Write-Host $res.Output }
        return 1
    }
    Write-ProgressEvent -Step "bootstrap" -Status "done" -Text "Karakos is ready for setup."
    return 0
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
        wslconfig_note = "In WSL, memory, processors and LAN mode are shared across all Linux distributions in %UserProfile%\.wslconfig."
    }

    if (-not (Test-WslInstalled)) {
        return $base
    }
    if (-not (Test-KarakosDistroExists)) {
        return $base
    }

    $res = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", $script:GuestUser, "--", "bash", "$($script:CheckoutDir)/bin/vm/guest-status.sh")
    if ($res.ExitCode -eq 0 -and $res.StdOut) {
        try {
            $guest = $res.StdOut | ConvertFrom-Json
            if ($guest.state) { $base.state = [string]$guest.state }
            if ($null -ne $guest.setup_done) { $base.setup_done = [bool]$guest.setup_done }
            if ($null -ne $guest.dashboard_url) { $base.dashboard_url = [string]$guest.dashboard_url }
            if ($null -ne $guest.version) { $base.version = [string]$guest.version }
        } catch {
            $base.state = "stopped"
        }
    } else {
        $base.state = "stopped"
    }
    return $base
}

function Get-SetupUrlFromGuest {
    $cmd = 'uid=$(id -u); cat "/run/user/$uid/karakos-setup.url" 2>/dev/null || true'
    $res = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", $script:GuestUser, "--", "sh", "-c", $cmd)
    if ($res.ExitCode -eq 0 -and $res.StdOut) {
        return $res.StdOut.Trim()
    }
    return "http://127.0.0.1:$($script:SetupPort)/"
}

function Invoke-Create {
    $refBranch = if ($Branch) { $Branch } else { $script:DefaultBranch }

    if ($Cli -and $Gui) {
        Write-Host "Error: Choose either -Cli or -Gui, not both." -ForegroundColor Red
        return 2
    }

    $hostInfo = Get-HostInfo
    if ($hostInfo.Build -gt 0 -and $hostInfo.Build -lt $script:MinWindowsBuild) {
        Write-ProgressEvent -Step "check" -Status "failed" -Text "Windows 10 version 2004 (build 19041) or later is required for WSL2."
        return 1
    }

    if ($Resumed) {
        Write-ProgressEvent -Step "wsl" -Status "done" -Text "WSL is ready."
    }

    if (-not (Test-WslInstalled)) {
        $wslCode = Install-WslFeature
        if ($wslCode -ne 0) { return $wslCode }
    }

    $distroExists = Test-KarakosDistroExists
    if ($distroExists -and -not (Test-KarakosMarker)) {
        Write-ProgressEvent -Step "check" -Status "failed" -Text "Another Linux distribution named '$($script:VmName)' already exists and was not created by this installer. Nothing was changed."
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

        Write-ProgressEvent -Step "import" -Status "running" -Text "Creating the Karakos Linux machine..."
        $imp = Invoke-Wsl -Arguments @("--import", $script:VmName, $script:VmDir, $dl.Path, "--version", "2")
        if ($imp.ExitCode -ne 0) {
            Write-ProgressEvent -Step "import" -Status "failed" -Text "Could not import the Ubuntu image into WSL2."
            if ($imp.Output) { Write-Host $imp.Output }
            return 1
        }

        Write-ProgressEvent -Step "configure" -Status "running" -Text "Configuring the Karakos Linux machine..."
        Write-GuestWslConf
        Write-ProgressEvent -Step "import" -Status "done" -Text "Private Linux machine made."
    } else {
        Write-ProgressEvent -Step "import" -Status "done" -Text "Using existing Karakos Linux machine."
    }

    $bootCode = Invoke-GuestBootstrap -RefBranch $refBranch
    if ($bootCode -ne 0) { return $bootCode }

    Register-KeepAliveTask
    New-StartMenuShortcut -TargetUrl "http://127.0.0.1:$($script:DashboardPort)"
    Unregister-ResumeRunOnce

    [void](Test-ForwardedPorts -DashboardPort $script:DashboardPort -SetupPort $script:SetupPort)

    if ($Cli) {
        $cliCmd = "cd $($script:CheckoutDir) && python3 bin/setup-cli.py"
        if ($Answers) {
            $cliCmd = "$cliCmd --answers '$Answers'"
        }
        $cliRes = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", $script:GuestUser, "--", "sh", "-c", $cliCmd) -Interactive
        return $cliRes.ExitCode
    }

    if ($Gui) {
        $setupUrl = Get-SetupUrlFromGuest
        Write-PlainNote "Opening setup in your browser: $setupUrl"
        try {
            Start-Process $setupUrl
        } catch {
            Write-PlainNote "Open this address in your browser to finish setup: $setupUrl"
        }
    }

    return 0
}

function Invoke-Start {
    if (-not (Test-KarakosDistroExists)) {
        Write-Host "Error: Karakos is not installed yet." -ForegroundColor Red
        return 1
    }
    Register-KeepAliveTask
    $null = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", $script:GuestUser, "--", "true")
    [void](Test-ForwardedPorts -DashboardPort $script:DashboardPort -SetupPort $script:SetupPort)
    return 0
}

function Invoke-Stop {
    Stop-KeepAliveTask
    if (Test-KarakosDistroExists) {
        $res = Invoke-Wsl -Arguments @("--terminate", $script:VmName)
        return $res.ExitCode
    }
    return 0
}

function Invoke-Status {
    $status = Get-GuestStatusObject
    if ($Json) {
        Write-Output ($status | ConvertTo-Json -Compress -Depth 4)
        return 0
    }
    Write-Host "Karakos state: $($status.state)"
    Write-Host "Setup complete: $($status.setup_done)"
    if ($status.dashboard_url) { Write-Host "Dashboard: $($status.dashboard_url)" }
    if ($status.version) { Write-Host "Version: $($status.version)" }
    Write-Host "Note: $($status.wslconfig_note)"
    return 0
}

function Invoke-Open {
    $status = Get-GuestStatusObject
    $url = if ($status.dashboard_url) { $status.dashboard_url } else { "http://127.0.0.1:$($script:DashboardPort)" }
    Start-Process $url
    return 0
}

function Invoke-Url {
    $status = Get-GuestStatusObject
    if ($status.dashboard_url) {
        Write-Output $status.dashboard_url
    } else {
        Write-Output "http://127.0.0.1:$($script:DashboardPort)"
    }
    return 0
}

function Invoke-Password {
    if ([Console]::IsOutputRedirected) {
        Write-Host "Error: Refusing to print the dashboard password when output is redirected. Run this in a terminal." -ForegroundColor Red
        return 2
    }
    if (-not (Test-KarakosDistroExists)) {
        Write-Host "Error: Karakos is not installed yet." -ForegroundColor Red
        return 1
    }
    $cmd = "grep -E '^DASHBOARD_PASSWORD=' $($script:CheckoutDir)/config/.env 2>/dev/null | tail -n1 | cut -d= -f2-"
    $res = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", $script:GuestUser, "--", "sh", "-c", $cmd)
    if ($res.ExitCode -eq 0 -and $res.StdOut) {
        Write-Output $res.StdOut.Trim()
        return 0
    }
    Write-Host "Error: Could not read the dashboard password." -ForegroundColor Red
    return 1
}

function Invoke-SetupUrl {
    if (-not (Test-KarakosDistroExists)) {
        Write-Host "Error: Karakos is not installed yet." -ForegroundColor Red
        return 1
    }
    Write-Output (Get-SetupUrlFromGuest)
    return 0
}

function Invoke-Logs {
    if (-not (Test-KarakosDistroExists)) {
        Write-Host "Error: Karakos is not installed yet." -ForegroundColor Red
        return 1
    }
    $cmd = "journalctl --user -u 'karakos-*' -n 100 --no-pager"
    $res = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", $script:GuestUser, "--", "sh", "-c", $cmd) -Interactive
    return $res.ExitCode
}

function Invoke-Upgrade {
    param([string]$Ref = "")
    if (-not (Test-KarakosDistroExists)) {
        Write-Host "Error: Karakos is not installed yet." -ForegroundColor Red
        return 1
    }
    $envPart = ""
    if ($Ref) { $envPart = "KARAKOS_REF='$Ref' " }
    $cmd = "cd $($script:CheckoutDir) && ${envPart}bash bin/native-upgrade.sh"
    $res = Invoke-Wsl -Arguments @("-d", $script:VmName, "-u", $script:GuestUser, "--", "sh", "-c", $cmd) -Interactive
    return $res.ExitCode
}

function Invoke-Uninstall {
    if (-not $Yes) {
        Write-Host "This deletes the Karakos Linux machine, its settings, its memory and its conversations."
        Write-Host "WSL, your Discord messages and your other files stay."
        $confirm = Read-Host "Type karakos to confirm"
        if ($confirm.Trim().ToLowerInvariant() -ne "karakos") {
            Write-Host "Cancelled."
            return 1
        }
    }

    Unregister-KeepAliveTask
    Remove-StartMenuShortcut
    Unregister-ResumeRunOnce

    if (Test-KarakosDistroExists) {
        if (-not (Test-KarakosMarker)) {
            Write-Host "Error: Another Linux distribution named '$($script:VmName)' exists without the Karakos marker. Refusing to remove it." -ForegroundColor Red
            return 4
        }
        $res = Invoke-Wsl -Arguments @("--unregister", $script:VmName)
        if ($res.ExitCode -ne 0) {
            Write-Host "Error: Could not remove the Karakos WSL distribution." -ForegroundColor Red
            return 1
        }
    }

    if (Test-Path $script:InstallRoot) {
        Remove-Item -Path $script:InstallRoot -Recurse -Force -ErrorAction SilentlyContinue
    }

    Write-PlainNote "Karakos has been uninstalled."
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
                    Write-Host "Error: Unknown option '$a'." -ForegroundColor Red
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
            Write-Host "Usage: karakos-vm.ps1 <create|start|stop|status|open|url|password|setup-url|logs|upgrade|uninstall> [options]" -ForegroundColor Red
            return 2
        }
    }
}

if (-not $NoRun) {
    $exitCode = Main
    exit $exitCode
}
