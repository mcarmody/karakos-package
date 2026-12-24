"""Tests and static checks for the Windows WSL2 installer and VM control scripts.

Runs static checks everywhere (ASCII only, no --shutdown, no iex of downloaded
text without a checksum, PowerShell 5.1 compatibility, required contract items).
When `pwsh` is installed, also executes the PowerShell parser and behavioral
tests with a fake `Invoke-Wsl`.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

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


# A fake `wsl.exe` with a small state, and no real task, shortcut, RunOnce entry
# or download. `$calls` keeps every command line.
FAKES = r"""
$ErrorActionPreference = 'Stop'
$env:LOCALAPPDATA = $env:FAKE_HOME; $env:USERPROFILE = $env:FAKE_HOME
. $env:VM_PS1 -NoRun
$global:calls = New-Object System.Collections.Generic.List[string]
$global:distros = @(); $global:running = $false; $global:marker = $true
$global:conf = $false; $global:importOutput = ''; $global:bootExit = 0; $global:guestStatus = ''
$global:gotAnswers = ''; $global:gotExit = 0
function Reply($code, $out = '') { [PSCustomObject]@{ ExitCode = $code; Output = $out; StdOut = $out; StdErr = '' } }
function Invoke-Wsl {
    param([string[]]$Arguments = @(), [string]$InputText = '', [scriptblock]$OnLine = $null, [switch]$Interactive)
    $j = $Arguments -join ' '
    $global:calls.Add($j)
    if ($j -eq '--status') { return (Reply 0) }
    if ($j -eq '--list --quiet') { return (Reply 0 ($global:distros -join "`r`n")) }
    if ($j -eq '--list --running --quiet') { if ($global:running) { return (Reply 0 'karakos') } else { return (Reply 1 'none') } }
    if ($j -like '--import *') {
        if ($global:importOutput) { return (Reply 1 $global:importOutput) }
        $global:distros += 'karakos'; return (Reply 0)
    }
    if ($j -like '--terminate *') { $global:running = $false; return (Reply 0) }
    if ($j -like '--unregister *') { $global:distros = @($global:distros | Where-Object { $_ -ne 'karakos' }); return (Reply 0) }
    if ($j -like '*--exec test -f /etc/karakos-vm') { if ($global:marker) { return (Reply 0) } else { return (Reply 1) } }
    if ($j -like '*--exec touch /etc/karakos-vm') { return (Reply 0) }
    if ($j -like '*--exec bash -s') {
        if ($InputText -match 'guest-status.sh') { return (Reply 0 $global:guestStatus) }
        if ($InputText -match 'grep -q') { if ($global:conf) { return (Reply 0) } else { return (Reply 1) } }
        if ($InputText -match 'guest-bootstrap.sh') {
            & $OnLine '{"step":"node","status":"done","text":"Installed Node.js 22.","percent":50}'
            return (Reply $global:bootExit)
        }
        if ($InputText -match 'guest-answers\.sh ?(\S*)') {
            $global:calls.Add("answers $($Matches[1])")
            $b64 = ($InputText -split "`n" | Where-Object { $_ -match '^[A-Za-z0-9+/=]{12,}$' })
            $global:gotAnswers = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b64))
            return (Reply $global:gotExit)
        }
        return (Reply 0)
    }
    throw "Unexpected wsl call: $j"
}
function Get-HostInfo { [PSCustomObject]@{ Memory = 16; DiskFree = 100; Cpus = 8; Build = 26100; Arch = 'amd64' } }
function Test-VirtualizationOff { $false }
function Get-DownloadedRootfs { param($Info) [PSCustomObject]@{ Ok = $true; Path = 'C:\u.tar.gz' } }
function Register-KeepAliveTask { $true }
function Unregister-KeepAliveTask { $global:calls.Add('task removed') }
function Stop-KeepAliveTask { }
function New-StartMenuShortcut { }
function Remove-StartMenuShortcut { $global:calls.Add('shortcut removed') }
function Register-ResumeRunOnce { $global:calls.Add('resume entry') }
function Unregister-ResumeRunOnce { }
function Assert($ok, $what) { if (-not $ok) { throw "FAILED: $what`n$($global:calls -join "`n")" } }
"""


def run_ps(body: str, tmp_path: Path) -> str:
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "FAKE_HOME": str(tmp_path), "VM_PS1": str(VM_PS1),
           "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1"}
    script = tmp_path / "case.ps1"
    script.write_text(FAKES + body, encoding="ascii")
    r = subprocess.run([PWSH, "-NoProfile", "-File", str(script)], capture_output=True, text=True, timeout=60, env=env)
    assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    return r.stdout


CASES = {
    "checksum": r"""
$sums = "2a790896740b14d637dbdc583cce1ba081ac53b9e9cdb46dc09a2f73abbd9934 *u.tar.gz`n"
Assert ((Get-ExpectedSha256 -Sha256SumsText $sums -FileName 'u.tar.gz') -like '2a79*') 'hash found'
Assert ($null -eq (Get-ExpectedSha256 -Sha256SumsText $sums -FileName 'other.tar.gz')) 'missing file'
""",
    "wslconfig": r"""
$old = "[wsl2]`nlocalhostForwarding=true`nmemory=20GB`n[experimental]`nx=1`n"
$m = Merge-WslConfigContent -ExistingText $old -MemoryGiB 6 -ProcessorCount 2 -EnableLan $true
Assert $m.Changed 'changed'
Assert ($m.Content -match "(?s)localhostForwarding=true.*memory=6GB.*processors=2.*networkingMode=mirrored.*\[experimental\].*x=1") $m.Content
Assert ($m.Content -notmatch 'memory=20GB') 'old value replaced'
Assert (-not (Merge-WslConfigContent -ExistingText $m.Content -MemoryGiB 6 -ProcessorCount 2 -EnableLan $true).Changed) 'second run changes nothing'
$ProgressJson = $true
$file = Join-Path $env:FAKE_HOME '.wslconfig'
Set-Content -Path $file -Value $old
Assert (-not (Update-WslConfig -MemoryGiB 6 -ConfigPath $file)) 'the app has to pass -Yes'
Assert ((Get-Content -Raw $file) -match 'memory=20GB') 'file untouched without a yes'
Assert (Update-WslConfig -MemoryGiB 6 -ConfigPath $file -AssumeYes) 'changed with a yes'
Assert (@(Get-ChildItem -Force $env:FAKE_HOME -Filter '.wslconfig.bak.*').Count -eq 1) 'backup kept'
""",
    "quoting": r"""
Assert ((ConvertTo-NativeArgument 'plain') -eq 'plain') 'plain'
Assert ((ConvertTo-NativeArgument '') -eq '""') 'empty'
Assert ((ConvertTo-NativeArgument 'C:\My Files\') -eq '"C:\My Files\\"') 'backslash at the end'
Assert ((ConvertTo-NativeArgument 'say "hi"') -eq '"say \"hi\""') 'quotes'
Assert ((ConvertTo-ShellQuoted "it's") -eq "'it'\''s'") 'shell'
""",
    "utf16": r"""
Assert ((Decode-WslBytes ([Text.Encoding]::Unicode.GetBytes("Ubuntu`r`nkarakos"))) -eq "Ubuntu`r`nkarakos") 'utf-16'
Assert ((Decode-WslBytes ([Text.Encoding]::UTF8.GetBytes('plain text'))) -eq 'plain text') 'utf-8'
""",
    "resume": r"""
$Memory = 6; $Gui = $true; $Answers = "C:\it's here\a.json"
$t = Build-ResumeScript -ScriptPath 'C:\K\karakos-vm.ps1'
Assert ($t -match "& 'C:\\K\\karakos-vm.ps1' create -Resumed -Memory 6 -Gui -Answers 'C:\\it''s here\\a.json'") $t
$e = $null; [void][Management.Automation.Language.Parser]::ParseInput($t, [ref]$null, [ref]$e)
Assert ($e.Count -eq 0) 'the resume script parses'
""",
    "create": r"""
Assert ((Invoke-Create) -eq 0) 'exit 0'
$all = $global:calls -join "`n"
Assert ($all -match '(?s)--import karakos .*--exec touch /etc/karakos-vm.*--terminate karakos') 'import, mark, restart'
Assert ($all -notmatch '--shutdown') 'other distributions keep running'
""",
    "create_answers": r"""
$Answers = Join-Path $env:FAKE_HOME 'a.json'; Set-Content -Path $Answers -Value '{"system_name":"Hearth"}' -NoNewline
Assert ((Invoke-Create) -eq 0) 'exit 0'
Assert ($global:calls -contains 'answers --install') 'without -Cli or -Gui the file is installed'
Assert ($global:gotAnswers -eq '{"system_name":"Hearth"}') $global:gotAnswers
$global:gotExit = 1
Assert ((Invoke-Create) -eq 1) 'a failed install is exit 1'
""",
    "create_lan": r"""
function Update-WslConfig { $true }
$Lan = $true
Assert ((Invoke-Create) -eq 0) 'exit 0'
Assert ($global:calls -contains 'answers --only-if-none') 'a saved choice is kept'
Assert ($global:gotAnswers -eq '{"dashboard_lan": "true"}') $global:gotAnswers
""",
    "create_taken": r"""
$global:distros = @('Ubuntu', 'karakos'); $global:marker = $false
Assert ((Invoke-Create) -eq 4) 'exit 4'
Assert (-not ($global:calls -match 'terminate|unregister|import|bash')) 'nothing touched'
Assert ((Invoke-Uninstall) -eq 4) 'uninstall refuses'
Assert (-not ($global:calls -match 'unregister|removed')) 'nothing removed'
""",
    "create_bootstrap_fails": r"""
$global:bootExit = 5
Assert ((Invoke-Create) -eq 5) 'a failed download in the guest is exit 5'
$global:bootExit = 7
Assert ((Invoke-Create) -eq 1) 'anything else is 1'
Assert (@($global:calls -like '--import*').Count -eq 1) 'the second run uses the machine that is there'
""",
    "create_needs_restart": r"""
$global:importOutput = 'Error code: Wsl/Service/RegisterDistro/CreateVm/HCS/0x80370102'
Assert ((Invoke-Create) -eq 4) 'platform is off'
$script:WslJustInstalled = $true
Assert ((Invoke-Create) -eq 3) 'restart after a fresh WSL'
Assert ($global:calls -contains 'resume entry') 'resumes'
""",
    "create_usage": r"""
$Cli = $true; $Gui = $true
Assert ((Invoke-Create) -eq 2) 'both modes'
$Gui = $false; $Answers = '/no/such/file'
Assert ((Invoke-Create) -eq 2) 'answers file'
$Answers = ''; $Branch = "main'; reboot"
Assert ((Invoke-Create) -eq 2) 'branch name'
Assert ($global:calls.Count -eq 0) 'nothing ran'
""",
    "status": r"""
Assert ((Get-GuestStatusObject).state -eq 'absent') 'absent'
$global:distros = @('karakos')
Assert ((Get-GuestStatusObject).state -eq 'stopped') 'stopped'
Assert (-not ($global:calls -match 'exec')) 'asking does not start the machine'
$global:running = $true
$global:guestStatus = '{"state":"stopped","setup_done":false,"dashboard_url":"","version":"v2"}'
Assert ((Get-GuestStatusObject).state -eq 'running') 'before setup, a machine that runs is running'
$global:guestStatus = '{"state":"stopped","setup_done":true,"dashboard_url":"http://127.0.0.1:3000","version":"v2"}'
Assert ((Get-GuestStatusObject).state -eq 'stopped') 'after setup, the services count'
""",
    "uninstall": r"""
$global:distros = @('Ubuntu', 'karakos'); $Yes = $true
Assert ((Invoke-Uninstall) -eq 0) 'exit 0'
Assert (@($global:calls -like '--unregister*').Count -eq 1) 'only one distribution'
Assert ($global:distros -join ',' -eq 'Ubuntu') 'the other one stays'
""",
}


@pytest.mark.skipif(not PWSH, reason="pwsh not installed on this host")
@pytest.mark.parametrize("name", CASES)
def test_behaviour(name, tmp_path):
    run_ps(CASES[name], tmp_path)


@pytest.mark.skipif(not PWSH, reason="pwsh not installed on this host")
def test_progress_json_is_the_only_stdout(tmp_path):
    out = run_ps('$ProgressJson = $true\n$code = Invoke-Create\nAssert ($code -eq 0) "exit code $code"\n', tmp_path)
    events = [json.loads(line) for line in out.splitlines()]
    assert events[-1] == {"step": "create", "status": "done", "text": "The Karakos Linux machine is ready.", "percent": 100}
    percents = [e["percent"] for e in events if e["percent"] is not None]
    assert percents == sorted(percents), "the bar must not move back"
    assert {"step": "node", "status": "done", "text": "Installed Node.js 22.", "percent": 67} in events


def test_the_machine_leaves_the_shared_program_formats_alone():
    """systemd in one distribution empties the table of all of them, at start and at
    every stop. The guard must be there before the machine first starts with systemd."""
    text = VM_PS1.read_text(encoding="ascii")
    start = text.index("function Write-GuestWslConf")
    body = text[start:text.index('@("--terminate", $script:VmName)', start)]
    assert "ExecStart=/bin/umount -l /proc/sys/fs/binfmt_misc" in body
    assert "sysinit.target.wants/karakos-binfmt.service" in body
    for unit in ("systemd-binfmt.service", "proc-sys-fs-binfmt_misc.automount",
                 "proc-sys-fs-binfmt_misc.mount"):
        assert unit in body
    # `$ keeps PowerShell from filling in the shell's own variables.
    assert not re.search(r"(?<!`)\$(units|unit)\b", body)


def test_install_script_starts_the_control_script_in_its_own_process():
    text = INSTALL_PS1.read_text(encoding="ascii")
    # Windows refuses script files by default, and `exit` under `irm | iex` closes the window.
    assert '"-ExecutionPolicy", "Bypass", "-File", $vmScript' in text
    assert "if (-not $PSCommandPath)" in text
