"""Tests and static checks for the Windows WSL2 installer and VM control scripts.

Runs static checks everywhere (ASCII only, no --shutdown, no iex of downloaded
text without a checksum, PowerShell 5.1 compatibility, required contract items).
When `pwsh` is installed, also executes the PowerShell parser and behavioral
tests with a fake `Invoke-Wsl`.
"""
from pathlib import Path
import re
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parent.parent
INSTALL_PS1 = ROOT / "install.ps1"
VM_PS1 = ROOT / "bin" / "vm" / "karakos-vm.ps1"
PWSH = shutil.which("pwsh")


def _code_lines(text: str) -> list[str]:
    lines = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        lines.append(raw)
    return lines


@pytest.mark.parametrize("path", [INSTALL_PS1, VM_PS1], ids=["install.ps1", "karakos-vm.ps1"])
def test_ascii_only(path: Path):
    data = path.read_bytes()
    bad = [(i, b) for i, b in enumerate(data) if b >= 128]
    assert not bad, f"{path.name} contains non-ASCII bytes (first: {bad[:5]})"


@pytest.mark.parametrize("path", [INSTALL_PS1, VM_PS1], ids=["install.ps1", "karakos-vm.ps1"])
def test_no_wsl_shutdown(path: Path):
    text = path.read_text(encoding="ascii")
    assert "--shutdown" not in text, f"{path.name} must never use --shutdown"


@pytest.mark.parametrize("path", [INSTALL_PS1, VM_PS1], ids=["install.ps1", "karakos-vm.ps1"])
def test_no_iex_in_code(path: Path):
    code = "\n".join(_code_lines(path.read_text(encoding="ascii")))
    assert not re.search(r"\b(iex|Invoke-Expression)\b", code, re.IGNORECASE), (
        f"{path.name} must not run Invoke-Expression / iex on downloaded text"
    )


@pytest.mark.parametrize("path", [INSTALL_PS1, VM_PS1], ids=["install.ps1", "karakos-vm.ps1"])
def test_no_pwsh7_only_syntax(path: Path):
    code = "\n".join(_code_lines(path.read_text(encoding="ascii")))
    assert "??" not in code, f"{path.name} uses ?? (not valid in Windows PowerShell 5.1)"
    assert "-Parallel" not in code, f"{path.name} uses -Parallel (not valid in PS 5.1)"


@pytest.mark.parametrize("path", [INSTALL_PS1, VM_PS1], ids=["install.ps1", "karakos-vm.ps1"])
def test_balanced_braces(path: Path):
    text = path.read_text(encoding="ascii")
    depth = 0
    for ch in text:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            assert depth >= 0, f"{path.name} has an unmatched closing brace"
    assert depth == 0, f"{path.name} has unclosed braces (depth={depth})"


def test_install_ps1_parameters_and_defaults():
    text = INSTALL_PS1.read_text(encoding="ascii")
    for param in ("-Docker", "$Memory", "$Disk", "$Cpus", "$Lan", "$Cli", "$Gui", "$Answers", "$Branch"):
        assert param in text, f"install.ps1 missing parameter {param}"
    # Downloads karakos-vm.ps1 from the same branch to a file and invokes it with &
    assert "bin/vm/karakos-vm.ps1" in text
    assert "& $vmScript" in text
    # Neither -Cli nor -Gui prompts once
    assert "Browser setup (recommended)" in text
    assert "Terminal setup" in text
    # -Docker preserves the existing path
    assert "if (-not $Docker)" in text
    assert "docker compose up -d" in text


def test_vm_ps1_contract_items():
    text = VM_PS1.read_text(encoding="ascii")
    assert "function Invoke-Wsl" in text
    assert "--no-distribution" in text
    assert "https://learn.microsoft.com/windows/wsl/basic-commands" in text
    assert "https://cloud-images.ubuntu.com/wsl/releases/24.04/current" in text
    assert "SHA256SUMS" in text
    assert "Get-FileHash" in text
    assert "/etc/karakos-vm" in text
    assert "systemd=true" in text
    assert "default=$User" in text or "default=karakos" in text
    assert "automount" in text and "interop" in text and "enabled=false" in text
    assert "--terminate" in text
    assert "RunOnce" in text
    assert ".wslconfig" in text
    assert "Register-ScheduledTask" in text
    assert "Karakos.lnk" in text
    assert "bin/setup-cli.py" in text
    assert "IsOutputRedirected" in text

    for verb in (
        "create", "start", "stop", "status", "open", "url",
        "password", "setup-url", "logs", "upgrade", "uninstall",
    ):
        assert re.search(rf'^\s*"{verb}"\s*\{{', text, re.MULTILINE), (
            f"karakos-vm.ps1 missing verb {verb}"
        )


def test_vm_ps1_exits_4_without_marker():
    text = VM_PS1.read_text(encoding="ascii")
    m = re.search(r"if \(\$distroExists -and -not \(Test-KarakosMarker\)\)\s*\{[^}]*return 4", text, re.DOTALL)
    assert m, "create must return exit code 4 when karakos distro exists without /etc/karakos-vm"


@pytest.mark.skipif(not PWSH, reason="pwsh not installed on this host")
@pytest.mark.parametrize("path", [INSTALL_PS1, VM_PS1], ids=["install.ps1", "karakos-vm.ps1"])
def test_pwsh_syntax_parse(path: Path):
    cmd = (
        "$errors = $null; "
        f"[void][System.Management.Automation.Language.Parser]::ParseFile('{path}', [ref]$null, [ref]$errors); "
        "if ($errors -and $errors.Count -gt 0) { $errors | ForEach-Object { Write-Error $_.ToString() }; exit 1 }"
    )
    r = subprocess.run([PWSH, "-NoProfile", "-Command", cmd], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, f"pwsh parse failed:\n{r.stdout}\n{r.stderr}"


@pytest.mark.skipif(not PWSH, reason="pwsh not installed on this host")
def test_pwsh_behavior_with_fake_wsl():
    ps_script = f"""
$ErrorActionPreference = 'Stop'
. '{VM_PS1}' -NoRun

# 1. Get-ExpectedSha256
$sums = "2a790896740b14d637dbdc583cce1ba081ac53b9e9cdb46dc09a2f73abbd9934  ubuntu-noble-wsl-amd64-24.04lts.rootfs.tar.gz`n"
$h = Get-ExpectedSha256 -Sha256SumsText $sums -FileName "ubuntu-noble-wsl-amd64-24.04lts.rootfs.tar.gz"
if ($h -ne "2a790896740b14d637dbdc583cce1ba081ac53b9e9cdb46dc09a2f73abbd9934") {{ throw "hash mismatch: $h" }}
if ($null -ne (Get-ExpectedSha256 -Sha256SumsText $sums -FileName "missing.tar.gz")) {{ throw "expected null" }}

# 2. Merge-WslConfigContent preserves existing keys and reports no-op
$existing = "[wsl2]`nlocalhostForwarding=true`nswap=0`n"
$m1 = Merge-WslConfigContent -ExistingText $existing -MemoryGiB 6 -ProcessorCount 2 -EnableLan $true
if (-not $m1.Changed) {{ throw "expected Changed=true" }}
if ($m1.Content -notmatch "localhostForwarding=true") {{ throw "lost existing key" }}
if ($m1.Content -notmatch "memory=6GB") {{ throw "missing memory" }}
if ($m1.Content -notmatch "processors=2") {{ throw "missing processors" }}
if ($m1.Content -notmatch "networkingMode=mirrored") {{ throw "missing networkingMode" }}
$m2 = Merge-WslConfigContent -ExistingText $m1.Content -MemoryGiB 6 -ProcessorCount 2 -EnableLan $true
if ($m2.Changed) {{ throw "expected Changed=false when already set" }}

# 3. UTF-16 decoding and marker guard (exit 4)
function Invoke-Wsl {{
    param([string[]]$Arguments = @(), [switch]$Interactive)
    $joined = $Arguments -join ' '
    if ($joined -eq '--status') {{
        return [PSCustomObject]@{{ ExitCode = 0; Output = "Default Version: 2"; StdOut = "Default Version: 2"; StdErr = "" }}
    }}
    if ($joined -eq '--list --quiet') {{
        $raw = [System.Text.Encoding]::Unicode.GetBytes("Ubuntu`nkarakos`n")
        return [PSCustomObject]@{{ ExitCode = 0; Output = (ConvertFrom-WslOutput -Raw $raw); StdOut = ""; StdErr = "" }}
    }}
    if ($joined -match 'test -f /etc/karakos-vm') {{
        return [PSCustomObject]@{{ ExitCode = 1; Output = ""; StdOut = ""; StdErr = "" }}
    }}
    throw "Unexpected wsl call: $joined"
}}

if (-not (Test-KarakosDistroExists)) {{ throw "should find karakos in UTF-16 list" }}
$code = Invoke-Create
if ($code -ne 4) {{ throw "expected exit 4 without marker, got $code" }}
"""
    r = subprocess.run([PWSH, "-NoProfile", "-Command", ps_script], capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, f"pwsh behavior test failed:\n{r.stdout}\n{r.stderr}"
