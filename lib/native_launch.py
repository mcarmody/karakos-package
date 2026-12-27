"""Launch a Karakos program under launchd with systemd-like env loading.

launchd has no EnvironmentFile, so each plist invokes this wrapper instead of
the program directly:

    python lib/native_launch.py <program> --home DIR

Steps:
1. Run lib/env_ids.py (failure ignored), mirroring systemd's ExecStartPre.
2. Load config/agent-ids.filtered, then config/.env (later wins; missing ok).
   Lines are parsed directly without a shell so $(...) stays literal text.
3. Force WORKSPACE_ROOT and KARAKOS_HOME to --home last.
4. For dashboard, stop an existing listener on DASHBOARD_PORT only if its cwd
   matches <home>/dashboard; leave any foreign listener alone.
5. os.execvpe the program command from lib/native_units.PROGRAMS.
"""
from __future__ import annotations

import argparse
import os
import shlex
import signal
import subprocess
import sys
import time
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from native_units import PROGRAMS  # noqa: E402


def _unescape_double_quoted(val: str) -> str:
    out: list[str] = []
    i = 0
    n = len(val)
    while i < n:
        ch = val[i]
        if ch == "\\" and i + 1 < n:
            nxt = val[i + 1]
            if nxt == "n":
                out.append("\n")
            elif nxt == "r":
                out.append("\r")
            elif nxt == "t":
                out.append("\t")
            elif nxt in ('"', "\\", "$", "`"):
                out.append(nxt)
            else:
                out.append("\\")
                out.append(nxt)
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def parse_env_text(text: str) -> dict[str, str]:
    """Parse KEY=VALUE lines as systemd EnvironmentFile does, without a shell."""
    env: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(";"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, sep, rest = line.partition("=")
        if not sep:
            continue
        key = key.strip()
        if not key or not (key[0].isalpha() or key[0] == "_"):
            continue
        if not all(c.isalnum() or c == "_" for c in key):
            continue
        val = rest.strip()
        if len(val) >= 2 and val[0] == "'" and val[-1] == "'":
            val = val[1:-1]
        elif len(val) >= 2 and val[0] == '"' and val[-1] == '"':
            val = _unescape_double_quoted(val[1:-1])
        env[key] = val
    return env


def load_env_file(path: Path) -> dict[str, str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    return parse_env_text(text)


def load_runtime_env(home: str | Path, base_env: dict[str, str] | None = None) -> dict[str, str]:
    """Build the child environment: base, agent-ids.filtered, .env, then roots."""
    resolved = str(Path(home).resolve())
    env = dict(os.environ if base_env is None else base_env)
    cfg = Path(resolved) / "config"
    env.update(load_env_file(cfg / "agent-ids.filtered"))
    env.update(load_env_file(cfg / ".env"))
    env["WORKSPACE_ROOT"] = resolved
    env["KARAKOS_HOME"] = resolved
    return env


def run_env_ids(home: str | Path, python: str | None = None) -> None:
    resolved = Path(home).resolve()
    py = python or sys.executable
    script = resolved / "lib" / "env_ids.py"
    if not script.is_file():
        return
    cfg = resolved / "config"
    try:
        subprocess.run(
            [py, str(script), "--src", str(cfg / "agent-ids.conf"),
             "--out", str(cfg / "agent-ids.filtered"), "--env", str(cfg / ".env")],
            check=False,
        )
    except OSError:
        pass


def _listener_pids(port: str, run_fn=subprocess.run) -> list[int]:
    try:
        r = run_fn(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-t"],
            capture_output=True, text=True, check=False,
        )
    except OSError:
        return []
    if r.returncode != 0 or not r.stdout.strip():
        return []
    pids: list[int] = []
    for line in r.stdout.splitlines():
        tok = line.strip()
        if tok.isdigit():
            pids.append(int(tok))
    return pids


def _pid_cwd(pid: int, run_fn=subprocess.run) -> str | None:
    try:
        r = run_fn(
            ["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"],
            capture_output=True, text=True, check=False,
        )
    except OSError:
        return None
    if r.returncode != 0:
        return None
    for line in r.stdout.splitlines():
        if line.startswith("n"):
            return line[1:].strip()
    return None


def _stop_pid(pid: int, kill_fn=os.kill, sleep_fn=time.sleep, grace: float = 3.0) -> None:
    try:
        kill_fn(pid, signal.SIGTERM)
    except OSError:
        return
    waited = 0.0
    while waited < grace:
        try:
            kill_fn(pid, 0)
        except ProcessLookupError:
            return
        except OSError:
            return
        sleep_fn(0.1)
        waited += 0.1
    try:
        kill_fn(pid, signal.SIGKILL)
    except OSError:
        pass


def sweep_dashboard_port(home: str | Path, port: str, run_fn=subprocess.run,
                         kill_fn=os.kill, sleep_fn=time.sleep) -> list[int]:
    """Stop listeners on `port` only when their cwd matches <home>/dashboard.

    Foreign listeners are left alone with one plain status line.
    Returns the list of pids that were stopped.
    """
    dash_dir = (Path(home) / "dashboard").resolve()
    stopped: list[int] = []
    for pid in _listener_pids(port, run_fn=run_fn):
        cwd = _pid_cwd(pid, run_fn=run_fn)
        if cwd is not None and Path(cwd).resolve() == dash_dir:
            _stop_pid(pid, kill_fn=kill_fn, sleep_fn=sleep_fn)
            stopped.append(pid)
        else:
            print(f"native_launch: leaving existing listener (pid {pid}) on port {port} alone",
                  file=sys.stderr, flush=True)
    return stopped


def build_command(program: str, home: str | Path, env: dict[str, str],
                  python: str | None = None) -> tuple[list[str], str]:
    """Return (argv, workdir) for `program` using PROGRAMS from lib/native_units.py."""
    if program not in PROGRAMS:
        raise KeyError(f"unknown program: {program}")
    resolved = str(Path(home).resolve())
    cmd_tpl, wd, _stop, _extra = PROGRAMS[program]
    workdir = str(Path(resolved) / wd) if wd != "." else resolved
    if program == "dashboard":
        port = env.get("DASHBOARD_PORT") or "3000"
        argv = ["npx", "next", "start", "-p", str(port)]
        bind = env.get("DASHBOARD_BIND", "")
        if bind:
            argv.extend(["-H", bind])
        return argv, workdir
    py = python or sys.executable
    argv = shlex.split(cmd_tpl.format(python=shlex.quote(py), home=shlex.quote(resolved)))
    return argv, workdir


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("program", choices=sorted(PROGRAMS))
    ap.add_argument("--home", required=True, help="checkout root (KARAKOS_HOME)")
    a = ap.parse_args(argv)
    home = str(Path(a.home).resolve())
    run_env_ids(home)
    env = load_runtime_env(home)
    if a.program == "dashboard":
        port = env.get("DASHBOARD_PORT") or "3000"
        sweep_dashboard_port(home, str(port))
    cmd, workdir = build_command(a.program, home, env)
    os.chdir(workdir)
    os.execvpe(cmd[0], cmd, env)
    return 0  # unreachable


if __name__ == "__main__":
    raise SystemExit(main())
