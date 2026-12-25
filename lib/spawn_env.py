"""Environment for `claude` subprocesses: an allowlist, not a copy of ours.

The agent-server's own environment holds every Discord token and API key.
Handing all of it to each claude subprocess (and to every hook, MCP server and
shell command those run) is needless blast radius. Build the child env from
nothing: inert names from the server env, then the agent's registry `env:`
(with `${NAME}` references resolved from the server env and `${secret:<name>}`
from the secrets folder, see docs/SECRETS.md), then the server's own identity
vars. A secret's value is never logged.
"""

import logging
import os
import re
import stat
from typing import Mapping

import paths
import redact

log = logging.getLogger("spawn_env")

# Exact names copied through from the server environment.
INERT_ENV_ALLOWLIST = frozenset({
    "PATH", "HOME", "USER", "LANG", "TZ", "TERM", "TMPDIR", "SHELL", "PWD",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY",
    "http_proxy", "https_proxy", "no_proxy",
    "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE",
    # What the claude CLI needs to authenticate and find its config.
    "ANTHROPIC_API_KEY", "CLAUDE_CODE_OAUTH_TOKEN", "CLAUDE_CONFIG_DIR",
    # A folder path, not a secret: the Bash rails need it to guard an override.
    "SECRETS_DIR",
})
# Prefix families copied through.
INERT_ENV_PREFIXES = ("LC_", "XDG_")

_REF = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
_SECRET_REF = re.compile(r"\$\{secret:(.*)\}", re.DOTALL)
# Same pattern as the dashboard's drop box (dashboard/lib/secretsDropbox.ts).
SECRET_NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,63}")
# Far above anything the page saves (16 KiB), well under what exec accepts.
MAX_SECRET_BYTES = 64 * 1024
# The website login store's key and release token share the folder but never
# reach an environment (docs/SECRETS.md, "Website logins").
RESERVED_SECRET_NAMES = frozenset({"logins-key", "logins-release-token"})


def _allowed(name: str) -> bool:
    return name in INERT_ENV_ALLOWLIST or name.startswith(INERT_ENV_PREFIXES)


def secrets_dir(base: Mapping) -> str:
    """SECRETS_DIR, else <workspace>/config/secrets."""
    root = base.get("KARAKOS_HOME") or base.get("WORKSPACE_ROOT") or paths.workspace_root()
    return base.get("SECRETS_DIR") or os.path.join(root, "config", "secrets")


def read_secret(name: str, folder: str) -> tuple[str | None, str]:
    """-> (value, "") or (None, why not). One trailing newline is stripped.
    The reason never holds any of the file's contents."""
    real = os.path.realpath(os.path.join(folder, name))
    if not real.startswith(os.path.join(os.path.realpath(folder), "")):
        return None, "is a link that leaves the secrets folder"
    if name in RESERVED_SECRET_NAMES or os.path.basename(real) in RESERVED_SECRET_NAMES:
        return None, "belongs to the website login store"
    try:
        # O_NONBLOCK: a FIFO with that name must not hang the spawn.
        fd = os.open(real, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return None, "is not a regular file"
            data = fh.read(MAX_SECRET_BYTES + 1)
    except FileNotFoundError:
        return None, "is not in the secrets folder"
    except OSError:
        return None, "cannot be read"
    if len(data) > MAX_SECRET_BYTES:
        return None, "is too large for an environment variable"
    if b"\0" in data:
        return None, "is not text"
    try:
        value = data.decode("utf-8")
    except UnicodeDecodeError:
        return None, "is not text"
    if value.endswith("\n"):
        value = value[:-2] if value.endswith("\r\n") else value[:-1]
    return value, ""


def resolve_agent_env(agent_env: Mapping, base: Mapping, label: str = "") -> dict:
    """Resolve `${NAME}` values from `base` and `${secret:<name>}` values from the
    secrets folder. Unresolved: warn, omit the key."""
    out = {}
    for key, value in (agent_env or {}).items():
        value = "" if value is None else str(value)
        secret = _SECRET_REF.fullmatch(value)
        m = _REF.match(value)
        if secret:
            ref = secret.group(1)
            if not SECRET_NAME_RE.fullmatch(ref):
                # The text is not echoed: it may be a value pasted in by mistake.
                log.warning("%s env %s: ${secret:...} does not hold a valid secret name; "
                            "omitting", label or "agent", key)
                continue
            value, why = read_secret(ref, secrets_dir(base))
            if value is None:
                log.warning("%s env %s references ${secret:%s}, which %s; omitting",
                            label or "agent", key, ref, why)
                continue
            # Mask it in turn logs whatever the variable is called.
            redact.register_literals({f"SECRET_{key}": value})
        elif m:
            ref = m.group(1)
            if ref not in base:
                log.warning("%s env %s references ${%s}, which is not set in the "
                            "server environment; omitting", label or "agent", key, ref)
                continue
            value = base[ref]
        out[str(key)] = value
    return out


def build_subprocess_env(base: Mapping, agent_env: Mapping, extra: Mapping) -> dict:
    """Allowlisted base, then agent_env (references resolved), then extra."""
    env = {k: v for k, v in base.items() if _allowed(k)}
    env.update(resolve_agent_env(agent_env, base))
    env.update(extra)
    return env


def passthrough_requested(base: Mapping) -> bool:
    """KARAKOS_ENV_PASSTHROUGH=1 restores the old inherit-everything behaviour,
    except in production, where it is refused (with a warning)."""
    if base.get("KARAKOS_ENV_PASSTHROUGH", "") not in ("1", "true", "True", "yes"):
        return False
    if base.get("KARAKOS_ENV", "") == "production":
        log.warning("KARAKOS_ENV_PASSTHROUGH is refused when KARAKOS_ENV=production; "
                    "using the allowlist")
        return False
    log.warning("KARAKOS_ENV_PASSTHROUGH=1: subprocesses inherit the server's full "
                "environment, including every token. Debugging only.")
    return True
