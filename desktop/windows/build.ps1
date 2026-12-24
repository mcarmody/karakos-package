param(
    [switch]$Test,
    [string]$OutDir = ""
)

$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$repoRoot = (Resolve-Path (Join-Path $scriptDir "..\..")).Path
if (-not $OutDir) {
    $OutDir = Join-Path $scriptDir "out"
}
if (-not (Test-Path $OutDir)) {
    New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
}

# Find the .NET Framework 4.x C# compiler (C# 5 syntax).
$cscCandidates = @(
    (Join-Path $env:WINDIR "Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    (Join-Path $env:WINDIR "Microsoft.NET\Framework\v4.0.30319\csc.exe")
)
$csc = $null
foreach ($candidate in $cscCandidates) {
    if (Test-Path $candidate) {
        $csc = $candidate
        break
    }
}
if (-not $csc) {
    throw "Could not find .NET Framework 4.x csc.exe."
}
Write-Output "Using compiler: $csc"

$iconPath = Join-Path $OutDir "karakos.ico"
& powershell.exe -NoProfile -ExecutionPolicy Bypass -File (Join-Path $scriptDir "make-icon.ps1") -OutFile $iconPath
if ($LASTEXITCODE -ne 0) {
    throw "make-icon.ps1 failed with exit code $LASTEXITCODE"
}

$vmScript = Join-Path $repoRoot "bin\vm\karakos-vm.ps1"
if (-not (Test-Path $vmScript)) {
    throw "Missing VM control script: $vmScript"
}

$exePath = Join-Path $OutDir "KarakosSetup.exe"
$manifestPath = Join-Path $scriptDir "app.manifest"

$compileArgs = @(
    "/nologo",
    "/target:winexe",
    "/optimize+",
    "/platform:anycpu",
    "/out:$exePath",
    "/win32manifest:$manifestPath",
    "/win32icon:$iconPath",
    "/resource:$vmScript,KarakosSetup.karakos-vm.ps1",
    "/r:System.dll",
    "/r:System.Drawing.dll",
    "/r:System.Windows.Forms.dll",
    "/r:System.Web.Extensions.dll",
    (Join-Path $scriptDir "Logic.cs"),
    (Join-Path $scriptDir "Brand.cs"),
    (Join-Path $scriptDir "ScriptRunner.cs"),
    (Join-Path $scriptDir "MainForm.cs"),
    (Join-Path $scriptDir "Program.cs")
)

& $csc @compileArgs
if ($LASTEXITCODE -ne 0) {
    throw "csc.exe failed building KarakosSetup.exe with exit code $LASTEXITCODE"
}

$hash = (Get-FileHash -Path $exePath -Algorithm SHA256).Hash.ToLowerInvariant()
$shaFile = "$exePath.sha256"
[System.IO.File]::WriteAllText($shaFile, "$hash  KarakosSetup.exe`n")
Write-Output "Built: $exePath"
Write-Output "SHA-256: $hash"

if ($Test) {
    $testExe = Join-Path $OutDir "KarakosSetup.Tests.exe"
    $testArgs = @(
        "/nologo",
        "/target:exe",
        "/optimize+",
        "/out:$testExe",
        "/r:System.dll",
        "/r:System.Web.Extensions.dll",
        (Join-Path $scriptDir "Logic.cs"),
        (Join-Path $scriptDir "Tests.cs")
    )
    & $csc @testArgs
    if ($LASTEXITCODE -ne 0) {
        throw "csc.exe failed building KarakosSetup.Tests.exe with exit code $LASTEXITCODE"
    }
    & $testExe
    if ($LASTEXITCODE -ne 0) {
        throw "KarakosSetup.Tests.exe failed with exit code $LASTEXITCODE"
    }
}
