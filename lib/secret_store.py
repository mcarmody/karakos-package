#!/usr/bin/env python3
"""Write-only secret store behind the dashboard's Secrets page (docs/SECRETS.md).

    python3 lib/secret_store.py set-env|generate|put-file|list

The workspace root is ``WORKSPACE_ROOT``. A write request is one JSON object on
stdin; the reply is one JSON object on stdout. No reply, error, index entry or
audit line ever contains a value, and nothing takes a value from argv.
"""
from __future__ import annotations

import base64
import binascii
import contextlib
import datetime
import fcntl
import json
import os
import re
import secrets
import stat
import sys
import tempfile
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from setup_env import quote_env_value  # noqa: E402

ENV_NAME_RE = re.compile(r"[A-Z][A-Z0-9_]{2,63}")
FILE_NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]{1,63}")
# Names that change how processes load or where the install lives.
# dashboard/lib/secretNames.ts repeats these; a test keeps the two in step.
RESERVED_NAMES = frozenset("""
    PATH HOME USER SHELL PWD IFS TMPDIR WORKSPACE_ROOT AGENT_SERVER_URL CLAUDE_CONFIG_DIR
    SESSION_SECRET AGENT_SERVER_TOKEN DASHBOARD_USER DASHBOARD_PASSWORD DASHBOARD_USERS
    DASHBOARD_PERMISSIONS KARAKOS_HOME KARAKOS_ENV KARAKOS_ENV_PASSTHROUGH
""".split())
RESERVED_PREFIXES = ("LD_", "DYLD_", "PYTHON", "NODE_", "NPM_", "BASH_", "GIT_", "SSL_", "XDG_")
RESERVED_SUFFIX = "_PROXY"
# Names listed from config/.env even though they were not saved here.
_SECRETISH_RE = re.compile(r"TOKEN|KEY|SECRET|PASSWORD")
_ANY_ASSIGN_RE = re.compile(rb"^[ \t]*(?:export[ \t]+)?([A-Za-z_][A-Za-z0-9_]*)=")

MAX_VALUE_BYTES = 16 * 1024
MAX_FILE_BYTES = 64 * 1024
MAX_REQUEST_CHARS = 256 * 1024
NOTE_CHARS = 200
USER_CHARS = 64
ACTIONS = ("set-env", "generate", "put-file", "list")


class Refused(Exception):
    """A request the store declines. The message is shown to the user, so it
    must never carry anything from the request."""


def env_name_error(name) -> str | None:
    if not isinstance(name, str) or not ENV_NAME_RE.fullmatch(name):
        return ("Use 3 to 64 capital letters, digits or underscores, "
                "starting with a letter.")
    if (name in RESERVED_NAMES or name.startswith(RESERVED_PREFIXES)
            or name.endswith(RESERVED_SUFFIX)):
        return "That name is reserved."
    return None


def file_name_error(name) -> str | None:
    if not isinstance(name, str) or not FILE_NAME_RE.fullmatch(name) or ".." in name:
        return ("Use 2 to 64 lower-case letters, digits, dots, dashes or underscores, "
                "starting with a letter or digit.")
    return None


def _clean_text(text, limit: int) -> str:
    """One printable line of at most ``limit`` characters."""
    if not isinstance(text, str):
        return ""
    text = "".join(" " if unicodedata.category(c) in ("Cc", "Cs") else c for c in text)
    return text.strip()[:limit]


def _check_value(value) -> str:
    if not isinstance(value, str):
        raise Refused("Enter a value.")
    if value.endswith("\r\n"):
        value = value[:-2]
    elif value.endswith("\n"):
        value = value[:-1]
    if not value:
        raise Refused("Enter a value.")
    if any(unicodedata.category(c) in ("Cc", "Cs") for c in value):
        raise Refused("The value must be one line without control characters.")
    if len(value.encode("utf-8")) > MAX_VALUE_BYTES:
        raise Refused("The value is larger than 16 KB. Upload it as a file instead.")
    return value


def _refuse_symlink(path: Path) -> None:
    if os.path.islink(path):
        raise Refused("Refusing to write through a symlink.")


def _atomic_write(path: Path, data: bytes, prefix: str) -> None:
    """Temp file in the same directory, fsync, rename. Mode 0600."""
    _refuse_symlink(path)
    fd, tmp = tempfile.mkstemp(prefix=prefix, suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as fh:
            os.fchmod(fh.fileno(), 0o600)
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    dir_fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(dir_fd)
    finally:
        os.close(dir_fd)


def _read_bytes(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""


def _env_names(data: bytes) -> set[str]:
    return {m.group(1).decode("ascii")
            for m in map(_ANY_ASSIGN_RE.match, data.split(b"\n")) if m}


def _set_env_line(data: bytes, name: str, value: str) -> bytes:
    """``data`` with ``name`` set. The last assignment is replaced and earlier
    ones dropped (the last one wins when loaded); every other line is kept as is."""
    pattern = re.compile(rb"^[ \t]*(?:export[ \t]+)?" + name.encode("ascii") + rb"=")
    line = f"{name}={quote_env_value(value)}".encode("utf-8")
    lines = data.split(b"\n")
    found = [i for i, old in enumerate(lines) if pattern.match(old)]
    if not found:
        if data and not data.endswith(b"\n"):
            data += b"\n"
        return data + line + b"\n"
    lines[found[-1]] = line
    drop = set(found[:-1])
    return b"\n".join(old for i, old in enumerate(lines) if i not in drop)


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.config = root / "config"
        self.env_path = self.config / ".env"
        self.files_dir = self.config / "secrets"
        self.index_path = self.config / "secrets-index.json"
        self.lock_path = self.config / ".secrets.lock"
        self.audit_path = root / "logs" / "secrets-audit.log"

    @contextlib.contextmanager
    def _locked(self):
        """Held for the whole read-modify-write."""
        self.config.mkdir(parents=True, exist_ok=True)
        _refuse_symlink(self.lock_path)
        fd = os.open(self.lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _index(self) -> dict:
        try:
            data = json.loads(_read_bytes(self.index_path) or b"{}")
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        for kind in ("env", "files"):
            if not isinstance(data.get(kind), dict):
                data[kind] = {}
        return data

    def _record(self, kind: str, name: str, req: dict) -> None:
        index = self._index()
        now = datetime.datetime.now(datetime.timezone.utc)
        index[kind][name] = {
            "updated_at": now.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "updated_by": _clean_text(req.get("user"), USER_CHARS),
            "note": _clean_text(req.get("note"), NOTE_CHARS),
        }
        _atomic_write(self.index_path,
                      (json.dumps(index, indent=2, sort_keys=True) + "\n").encode("utf-8"),
                      ".secrets-index.")

    def audit(self, user, action: str, name: str, ok: bool) -> None:
        """One line per write attempt. Best effort: by now the write has happened
        or not, and a log problem must not change the answer."""
        line = json.dumps({
            "time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "user": _clean_text(user, USER_CHARS),
            "action": action,
            "name": name,
            "ok": ok,
        }) + "\n"
        try:
            self.audit_path.parent.mkdir(parents=True, exist_ok=True)
            fd = os.open(self.audit_path,
                         os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                os.fchmod(fd, 0o600)
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
        except OSError:
            pass

    def set_env(self, req: dict, value=None) -> dict:
        name = req.get("name")
        error = env_name_error(name)
        if error:
            raise Refused(error)
        value = _check_value(req.get("value") if value is None else value)
        # A value pasted into the note as well would be listed back.
        note = req.get("note")
        if len(value) >= 8 and isinstance(note, str) and value in note:
            raise Refused("The note must not contain the value.")
        with self._locked():
            _refuse_symlink(self.env_path)
            data = _read_bytes(self.env_path)
            if name in _env_names(data) and req.get("overwrite") is not True:
                raise Refused("exists")
            _refuse_symlink(self.index_path)
            _atomic_write(self.env_path, _set_env_line(data, name, value), ".env.")
            self._record("env", name, req)
        return {"ok": True, "name": name}

    def generate(self, req: dict) -> dict:
        return self.set_env(req, value=secrets.token_urlsafe(32))

    def put_file(self, req: dict) -> dict:
        name = req.get("name")
        error = file_name_error(name)
        if error:
            raise Refused(error)
        encoded = req.get("content_b64")
        if not isinstance(encoded, str):
            raise Refused("Choose a file.")
        try:
            content = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            raise Refused("The file did not arrive intact. Try again.") from None
        if not content:
            raise Refused("The file is empty.")
        if len(content) > MAX_FILE_BYTES:
            raise Refused("The file is larger than 64 KB.")
        if name.endswith(".json"):
            try:
                json.loads(content)
            except (ValueError, RecursionError):
                raise Refused("That file is not valid JSON.") from None
        with self._locked():
            _refuse_symlink(self.files_dir)
            self.files_dir.mkdir(mode=0o700, exist_ok=True)
            os.chmod(self.files_dir, 0o700)
            path = self.files_dir / name
            _refuse_symlink(path)
            if os.path.lexists(path):
                if not stat.S_ISREG(os.lstat(path).st_mode):
                    raise Refused("Something other than a file already has that name.")
                if req.get("overwrite") is not True:
                    raise Refused("exists")
            _refuse_symlink(self.index_path)
            _atomic_write(path, content, ".tmp-")
            self._record("files", name, req)
        return {"ok": True, "name": name}

    def list(self) -> dict:
        index = self._index()

        def entry(kind: str, name: str) -> dict:
            meta = index[kind].get(name)
            meta = meta if isinstance(meta, dict) else {}
            return {"name": name, "updated_at": meta.get("updated_at"),
                    "updated_by": meta.get("updated_by"), "note": meta.get("note") or ""}

        # An entry removed from config/.env by hand is no longer saved: leave it out.
        env = [entry("env", n) for n in sorted(_env_names(_read_bytes(self.env_path)))
               if n in index["env"] or _SECRETISH_RE.search(n)]
        files = []
        if self.files_dir.is_dir() and not self.files_dir.is_symlink():
            files = [entry("files", n) for n in sorted(os.listdir(self.files_dir))
                     if not file_name_error(n) and not os.path.islink(self.files_dir / n)
                     and os.path.isfile(self.files_dir / n)]
        return {"env": env, "files": files}


def handle(store: Store, action: str, stdin) -> dict:
    if action == "list":
        return store.list()
    req: dict = {}
    ok = False
    try:
        try:
            parsed = json.loads(stdin.read(MAX_REQUEST_CHARS))
        except (ValueError, RecursionError):
            raise Refused("Bad request.") from None
        if not isinstance(parsed, dict):
            raise Refused("Bad request.")
        req = parsed
        run = {"set-env": store.set_env, "generate": store.generate,
               "put-file": store.put_file}[action]
        reply = run(req)
        ok = True
        return reply
    finally:
        # An invalid name is not logged: it may be a value typed in the wrong box.
        check = file_name_error if action == "put-file" else env_name_error
        name = req.get("name")
        valid = check(name) in (None, "That name is reserved.")
        store.audit(req.get("user"), action, name if valid else "(invalid)", ok)


def main(argv=None, stdin=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        if len(argv) != 1 or argv[0] not in ACTIONS:
            raise Refused("Unknown action.")
        root = os.environ.get("WORKSPACE_ROOT") or Path(__file__).resolve().parent.parent
        reply = handle(Store(Path(root)), argv[0], stdin or sys.stdin)
    except Refused as exc:
        reply = {"error": str(exc)}
    except Exception:
        # No exception text: it could quote the request.
        reply = {"error": "Could not complete that. Check the install's file permissions.",
                 "internal": True}
    print(json.dumps(reply))
    return 0


if __name__ == "__main__":
    sys.exit(main())
