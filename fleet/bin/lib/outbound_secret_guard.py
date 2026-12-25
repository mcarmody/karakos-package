#!/usr/bin/env python3
"""Outbound credential guard for bin/imessage-send.sh (NIENNA N-2026-10-09-108).

find_secret(text) -> short reason string, or None. The reason never contains
the matched value. CLI: message on stdin; exit 0 = clean, exit 4 = secret
found (one line on stderr); any internal error exits 0 (fail open: the guard
must never block an ordinary send by crashing). No override flag: a false
positive is fixed by rewording or by adding a stopword below.

Stdlib only.
"""
import os
import re
import sys
from pathlib import Path
sys.path.insert(0, str(Path(os.path.abspath(__file__)).parents[2] / "lib"))  # core/lib: household facade
import principals  # noqa: E402
_principal_ids = principals.principal_discord_ids()
_PRINCIPAL = (
    ((principals.principal_for(_principal_ids[0]) or {}).get("display") or "").split()[0]
    if _principal_ids and (principals.principal_for(_principal_ids[0]) or {}).get("display")
    else "the principal"
)

EXIT_SECRET = 4

# Rule (a): credential word followed by a value.
_CRED = re.compile(
    r"\b(?:password|passwd|passcode|passphrase|pin|pw)\b"
    # Markdown emphasis around the label or value ("**Password:** x") is skipped,
    # so the value itself is what gets checked.
    r"[*_]*[ \t]*(?:is|was|=|:|of)?[*_]*[ \t]*"
    r"[\"'`*_]*"
    r"(?P<val>[^\s'\"`*_:=][^\s'\"`]{2,})",
    re.IGNORECASE,
)

STOPWORDS = frozenset("""
is was in on at for the a an and or to you your it this that field manager
reset change changed changes update updated settings page prompt popover
screen form box link policy rules required protected hint again later here
there now works worked expired expires from with by via if when has have had
will be been not isn't wasn't please first once yourself one 1password
keychain vault below above too also still only saved stored kept sent
message messages true false none null set unset
""".split())

# Rule (b): token shapes. The left boundary keeps "task-management-..." from
# reading as an sk- key.
_B = r"(?<![A-Za-z0-9])"
_TOKENS = [
    re.compile(_B + r"gh[pousr]_[A-Za-z0-9]{20,}", re.IGNORECASE),
    re.compile(_B + r"github_pat_[A-Za-z0-9_]{20,}", re.IGNORECASE),
    re.compile(_B + r"sk-[A-Za-z0-9_-]{20,}", re.IGNORECASE),
    re.compile(_B + r"xox[abpr]-[A-Za-z0-9-]{10,}", re.IGNORECASE),
    re.compile(_B + r"AKIA[0-9A-Z]{16}", re.IGNORECASE),
    # Karakos voice tokens (N-2026-11-02-147).
    re.compile(_B + r"kv_[A-Za-z0-9_-]{32,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----", re.IGNORECASE),
    re.compile(r"(?:Authorization:\s*)?(?:Bearer|Basic)\s+[A-Za-z0-9._~+/=-]{16,}", re.IGNORECASE),
]

MIN_LITERAL = 8
MAX_SECRET_FILE = 256 * 1024


def _is_stop(token: str) -> bool:
    return token.lower().rstrip(".,;!?)") in STOPWORDS


def _redacted_shape(token: str) -> bool:
    return set(token) <= {"*"} or token.startswith(("<", "["))


def _credential_word(text: str):
    for m in _CRED.finditer(text):
        val = m.group("val")
        if _redacted_shape(val) or _is_stop(val):
            continue
        # The value token stops at an apostrophe, so "isn't" arrives as "isn".
        # Check the whole whitespace-delimited word too.
        end = m.end("val")
        tail = re.match(r"[^\s]*", text[end:]).group(0)
        if _is_stop(val + tail):
            continue
        return "a password/PIN/passcode followed by its value"
    return None


def _token_shape(text: str):
    for rx in _TOKENS:
        if rx.search(text):
            return "text matches an API token / key format"
    return None


# Rule (c) only treats a KEY=VALUE value as a secret when the key looks like
# one; the secrets dir also holds usernames, env names, emails, phones, URLs.
_SECRET_KEY_PARTS = (
    "PASSWORD", "PASSWD", "PASS", "SECRET", "TOKEN", "API_KEY", "APIKEY",
    "PRIVATE_KEY", "_KEY", "PAT", "AUTH", "CREDENTIAL", "COOKIE", "SESSION",
    "DATABASE_URL", "DSN",
)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
# A phone needs its leading "+": a bare run of digits may be a PIN.
_PHONE = re.compile(r"^\+[\d\s().-]{7,}$")
_PLAIN_URL = re.compile(r"^https?://(?![^/\s]*@)\S*$", re.IGNORECASE)


def _secret_key(key: str) -> bool:
    k = key.strip().upper()
    return any(part in k for part in _SECRET_KEY_PARTS)


def _non_secret_shape(val: str, keyed: bool = False) -> bool:
    # Under a secret-named key, only an email or a plain URL is exempt; a
    # digits-only value there is treated as a PIN.
    if _EMAIL.match(val) or _PLAIN_URL.match(val):
        return True
    return not keyed and bool(_PHONE.match(val))


def _secret_values(directory: Path):
    try:
        entries = sorted(directory.iterdir())
    except Exception:
        return
    for p in entries:
        try:
            if not p.is_file():
                continue
            if p.stat().st_size > MAX_SECRET_FILE:
                continue
            content = p.read_text(errors="replace").strip()
        except Exception:
            continue
        if not content:
            continue
        lines = [ln.strip() for ln in content.splitlines() if ln.strip()]
        if len(lines) == 1 and not _non_secret_shape(lines[0]):
            yield lines[0]
        for ln in lines:
            if ln.startswith("#") or "=" not in ln:
                continue
            key, val = ln.split("=", 1)
            if not _secret_key(key):
                continue
            val = val.strip().strip("\"'")
            if _non_secret_shape(val, keyed=True):
                continue
            yield val


def _literal_secret(text: str):
    d = os.environ.get("OUTBOUND_SECRET_DIR") or str(Path.home() / ".karakos" / "secrets")
    for val in _secret_values(Path(d)):
        if len(val) >= MIN_LITERAL and val in text:
            return "text contains a stored secret value"
    return None


def find_secret(text: str):
    """Return a short reason (never the matched value) or None."""
    for rule in (_credential_word, _token_shape, _literal_secret):
        try:
            reason = rule(text)
        except Exception:
            continue
        if reason:
            return reason
    return None


def main(stdin=None) -> int:
    try:
        if stdin is None:
            try:
                sys.stdin.reconfigure(errors="replace")
            except Exception:
                pass
        text = (stdin or sys.stdin).read()
        reason = find_secret(text)
        if reason:
            sys.stderr.write(
                f"imessage-send: refused, message contains a credential ({reason}). "
                f"Never text a password or token. Tell the person to ask {_PRINCIPAL}, "
                "or send a sign-in/setup link instead.\n"
            )
            return EXIT_SECRET
        return 0
    except Exception:
        return 0


if __name__ == "__main__":
    sys.exit(main())
