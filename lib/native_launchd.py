"""Generate launchd property lists for native macOS (no-Docker) installs.

One plist per entry in lib/native_units.PROGRAMS, mode 0600, label
org.karakos.<program>, file <label>.plist. Each plist runs lib/native_launch.py
to load config/.env without baking secrets into the plist.

    python3 lib/native_launchd.py --out ~/Library/LaunchAgents [--home DIR] [--python PATH]
"""
from __future__ import annotations

import argparse
import os
import plistlib
import shutil
import sys
from pathlib import Path

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

from native_units import PROGRAMS, build_path  # noqa: E402

LABEL_PREFIX = "org.karakos."


def render(home: str, python: str = "python3", path: str | None = None,
           userhome: str | None = None) -> dict[str, bytes]:
    """Return {<label>.plist: plist XML bytes} for each program in PROGRAMS."""
    resolved = str(Path(home).resolve())
    eff_path = path if path is not None else os.environ.get("PATH", "")
    eff_home = userhome if userhome is not None else (os.environ.get("HOME") or str(Path.home()))
    launcher = str(Path(resolved) / "lib" / "native_launch.py")
    log_dir = Path(resolved) / "logs" / "native"
    # Set by an install that gives its agents a Claude folder of their own. An
    # upgrade writes these plists again, so it has to be carried along.
    claude_dir = os.environ.get("CLAUDE_CONFIG_DIR")

    plists: dict[str, bytes] = {}
    for name, (_cmd, wd, stop, _extra) in PROGRAMS.items():
        label = f"{LABEL_PREFIX}{name}"
        workdir = str(Path(resolved) / wd) if wd != "." else resolved
        log_file = str(log_dir / f"{name}.log")
        data = {
            "Label": label,
            "ProgramArguments": [python, launcher, name, "--home", resolved],
            "WorkingDirectory": workdir,
            "EnvironmentVariables": {
                "PATH": eff_path,
                "HOME": eff_home,
            },
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 10,
            "ExitTimeOut": int(stop),
            "ProcessType": "Interactive",
            "Umask": 63,  # decimal for octal 077
            "StandardOutPath": log_file,
            "StandardErrorPath": log_file,
        }
        if claude_dir:
            data["EnvironmentVariables"]["CLAUDE_CONFIG_DIR"] = claude_dir
        plists[f"{label}.plist"] = plistlib.dumps(data, fmt=plistlib.FMT_XML, sort_keys=True)
    return plists


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--home", default=os.environ.get("KARAKOS_HOME")
                    or os.path.abspath(os.path.join(__file__, "..", "..")))
    ap.add_argument("--python", default=sys.executable, help="interpreter (the venv's python)")
    ap.add_argument("--out", required=True, help="directory for the plist files")
    a = ap.parse_args(argv)
    claude = shutil.which("claude")
    if not claude:
        print("error: `claude` is not on PATH; install the Claude Code CLI first", file=sys.stderr)
        return 1
    path = build_path(a.python, claude)
    out = Path(a.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    home = str(Path(a.home).resolve())
    try:
        (Path(home) / "logs" / "native").mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    for fname, raw in render(home, a.python, path).items():
        dest = out / fname
        dest.write_bytes(raw)
        os.chmod(dest, 0o600)
        print(dest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
