"""HELCARAXË path seam. KARAKOS_CORE is the engine checkout, KARAKOS_HOME the
household instance. Today both are this workspace."""
from __future__ import annotations
import os
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent


def _env_path(name: str) -> Path | None:
    v = os.environ.get(name, "").strip()
    return Path(v).expanduser() if v else None


def core() -> Path:
    return _env_path("KARAKOS_CORE") or _REPO_ROOT


def home() -> Path:
    """KARAKOS_HOME; else the workspace above core/; else ~/.karakos/workspace for an exported tree
    (core()/EXPORT.json, read-only, holds no household); else core(). bin/lib/paths.sh matches.
    Never set KARAKOS_HOME or KARAKOS_CORE in a crontab or unit: a child (a test in a worktree) inherits it."""
    explicit = _env_path("KARAKOS_HOME")
    if explicit:
        return explicit
    c = core()
    # core/ layout: the household instance is the workspace above core/.
    if c.name == "core" and (c.parent / ".git").exists():
        return c.parent
    if (c / "EXPORT.json").exists():
        return Path.home() / ".karakos" / "workspace"
    return c


def workspace_root(default: str | os.PathLike | None = None) -> str:
    """Engine-compatible name (the package's lib/paths.py): KARAKOS_HOME, then WORKSPACE_ROOT,
    then `default`, else home(). Lets the engine and the household `paths` stand in for each other."""
    explicit = os.environ.get("KARAKOS_HOME") or os.environ.get("WORKSPACE_ROOT")
    if explicit:
        return explicit
    return str(default) if default is not None else str(home())


def workspace_path(default: str | os.PathLike | None = None) -> Path:
    return Path(workspace_root(default))


def secrets() -> Path:
    return _env_path("KARAKOS_SECRETS") or Path.home() / ".karakos" / "secrets"


def engine() -> Path:
    """The pinned package checkout (contract 02): KARAKOS_ENGINE, else ~/.karakos/core."""
    return _env_path("KARAKOS_ENGINE") or Path.home() / ".karakos" / "core"


def state() -> Path:
    return home() / "state"


def data() -> Path:
    return home() / "data"


def logs() -> Path:
    return home() / "logs"


def config() -> Path:
    return home() / "config"


def config_file(name: str | os.PathLike) -> Path:
    """HELCARAXE-D: the household overlay first (home()/config/<name>), then the core default
    (core()/config/<name>). Returns the overlay path when neither exists, so a writer creates it there."""
    overlay = config() / name
    if overlay.exists():
        return overlay
    default = core() / "config" / name
    if default.exists():
        return default
    return overlay


NAMES = ("core", "home", "secrets", "engine", "state", "data", "logs", "config")


def main(argv: list[str]) -> int:
    if len(argv) != 1 or argv[0] not in NAMES:
        print("usage: paths.py " + "|".join(NAMES), file=sys.stderr)
        return 2
    print(globals()[argv[0]]())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
