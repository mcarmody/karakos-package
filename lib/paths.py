"""The one place that decides where the install lives.

Order: ``KARAKOS_HOME``, then ``WORKSPACE_ROOT`` (what the container sets),
then the checkout this file sits in. Nothing else may hardcode a root.
"""
from __future__ import annotations

import os
from pathlib import Path

_CHECKOUT = Path(__file__).resolve().parent.parent


def workspace_root(default: str | os.PathLike | None = None) -> str:
    """``default`` replaces the checkout fallback for callers that patch their own base."""
    return (os.environ.get("KARAKOS_HOME") or os.environ.get("WORKSPACE_ROOT")
            or str(default if default is not None else _CHECKOUT))


def workspace_path(default: str | os.PathLike | None = None) -> Path:
    return Path(workspace_root(default))


def _env_path(name: str) -> Path | None:
    v = os.environ.get(name, "").strip()
    return Path(v).expanduser() if v else None


def core() -> Path:
    """The engine checkout: ``KARAKOS_CORE``, else the checkout this file sits in."""
    return _env_path("KARAKOS_CORE") or _CHECKOUT


def home() -> Path:
    """The install (workspace) root. Same as ``workspace_path()``."""
    return workspace_path()


def state() -> Path:
    return home() / "state"


def data() -> Path:
    return home() / "data"


def logs() -> Path:
    return home() / "logs"


def config() -> Path:
    return home() / "config"


def secrets() -> Path:
    return _env_path("KARAKOS_SECRETS") or Path.home() / ".karakos" / "secrets"


def engine() -> Path:
    """The pinned package checkout: ``KARAKOS_ENGINE``, else ``~/.karakos/core``."""
    return _env_path("KARAKOS_ENGINE") or Path.home() / ".karakos" / "core"
