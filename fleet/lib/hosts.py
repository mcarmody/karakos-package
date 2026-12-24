"""HELCARAXË host seam: LAN IPs and hostnames come from instance config.

Reads paths.config()/hosts.json, falling back to hosts.example.json in the same
directory, then in the engine's config directory. Per-host overrides: KARAKOS_HOST_<NAME>_IP, KARAKOS_HOST_<NAME>_HOSTNAME and
KARAKOS_HOST_<NAME>_HOME (name upper-cased, '-' -> '_') win over the file. Unknown names
raise KeyError carrying the name; a host with no hostname raises KeyError from hostname().

home(name) is the optional "home" key: the absolute home directory of the household user
on that host. A missing key or an unknown host gives this machine's own home, never an
error. workspace(name) is home + /.karakos/workspace, karakos(name) is home + /.karakos.

windows_host_ip() is the address of the Windows host from this machine: the WSL default
gateway on the desktop's Linux side, ip('desktop') elsewhere, KARAKOS_WINDOWS_HOST_IP wins.

CLI (exit 2 on unknown name or bad usage; home, workspace and karakos never exit 2 for a name):
  python3 lib/hosts.py ip <name> | hostname <name> | home <name> | workspace <name> | karakos <name> | device <name> | cidr | broadcast
"""
from __future__ import annotations

import functools
import json
import os
import subprocess
import sys
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parent)
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

FILE = "hosts.json"
EXAMPLE = "hosts.example.json"


@functools.lru_cache(maxsize=None)
def _load_from(config_dir: str) -> dict:
    d = Path(config_dir)
    p = d / FILE
    if not p.exists():
        p = d / EXAMPLE
    if not p.exists():
        p = _paths.core() / "config" / EXAMPLE
    return json.loads(p.read_text(encoding="utf-8"))


def load() -> dict:
    return _load_from(str(_paths.config()))


def _env_override_name(name: str) -> str:
    return "KARAKOS_HOST_" + name.upper().replace("-", "_") + "_IP"


def _env_hostname_override_name(name: str) -> str:
    return "KARAKOS_HOST_" + name.upper().replace("-", "_") + "_HOSTNAME"


def _env_home_override_name(name: str) -> str:
    return "KARAKOS_HOST_" + name.upper().replace("-", "_") + "_HOME"


def host(name: str) -> dict:
    hosts = load()["hosts"]
    if name not in hosts:
        raise KeyError(name)
    h = dict(hosts[name])
    override = os.environ.get(_env_override_name(name), "").strip()
    if override:
        h["ip"] = override
    hostname_override = os.environ.get(_env_hostname_override_name(name), "").strip()
    if hostname_override:
        h["hostname"] = hostname_override
    home_override = os.environ.get(_env_home_override_name(name), "").strip()
    if home_override:
        h["home"] = home_override
    return h


def ip(name: str) -> str:
    return host(name)["ip"]


def _read_proc_version() -> str:
    try:
        return Path("/proc/version").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _run_ip_route(argv: list[str]) -> str:
    return subprocess.run(argv, capture_output=True, text=True, timeout=3, check=True).stdout


def windows_host_ip(read_proc_version=_read_proc_version, run=_run_ip_route) -> str:
    """The address the Windows host answers on, as seen from this machine.

    KARAKOS_WINDOWS_HOST_IP wins when set. On WSL (/proc/version names Microsoft)
    the Windows host does not answer on its LAN address from the Linux side; it
    answers on the default gateway, read from `ip -4 route show default` (the word
    after `via`), never hardcoded. If that read fails, or this is not WSL, the
    answer is ip('desktop'). `read_proc_version` and `run` are test seams."""
    override = os.environ.get("KARAKOS_WINDOWS_HOST_IP", "").strip()
    if override:
        return override
    if "microsoft" in read_proc_version().lower():
        try:
            words = run(["ip", "-4", "route", "show", "default"]).split()
            gateway = words[words.index("via") + 1]
            if gateway:
                return gateway
        except (OSError, subprocess.SubprocessError, ValueError, IndexError):
            pass
    return ip("desktop")


def hostname(name: str) -> str:
    h = host(name)
    if "hostname" not in h:
        raise KeyError(name)
    return h["hostname"]


def home(name: str) -> str:
    try:
        h = host(name)
    except KeyError:
        h = {}
    return h.get("home") or os.path.expanduser("~")


def workspace(name: str) -> str:
    return home(name) + "/.karakos/workspace"


def karakos(name: str) -> str:
    return home(name) + "/.karakos"


def lan_cidr() -> str:
    return load()["lan"]["cidr"]


def lan_broadcast() -> str:
    return load()["lan"]["broadcast"]


def device_ip(name: str) -> str:
    devices = load()["devices"]
    if name not in devices:
        raise KeyError(name)
    return devices[name]["ip"]


USAGE = "usage: hosts.py ip <name> | hostname <name> | home <name> | workspace <name> | karakos <name> | device <name> | cidr | broadcast"


def main(argv: list[str]) -> int:
    if not argv:
        print(USAGE, file=sys.stderr)
        return 2
    cmd, args = argv[0], argv[1:]
    try:
        if cmd == "ip" and len(args) == 1:
            value = ip(args[0])
        elif cmd == "hostname" and len(args) == 1:
            value = hostname(args[0])
        elif cmd == "home" and len(args) == 1:
            value = home(args[0])
        elif cmd == "workspace" and len(args) == 1:
            value = workspace(args[0])
        elif cmd == "karakos" and len(args) == 1:
            value = karakos(args[0])
        elif cmd == "device" and len(args) == 1:
            value = device_ip(args[0])
        elif cmd == "cidr" and not args:
            value = lan_cidr()
        elif cmd == "broadcast" and not args:
            value = lan_broadcast()
        else:
            print(USAGE, file=sys.stderr)
            return 2
    except KeyError as e:
        print(f"hosts.py: unknown name: {e.args[0]}", file=sys.stderr)
        return 2
    print(value)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
