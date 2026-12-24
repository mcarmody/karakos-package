#!/usr/bin/env python3
"""Shape-only audit of ~/.karakos/secrets: one line per file, never any content.

Prints, per regular file: name, line count, a coarse class, a length bucket,
and (for KEY=VALUE files) the key NAMES. It never prints a value, a URL, or
any other substring of a file. There is deliberately no --show / --verbose.

Why it exists: NIENNA N-2026-10-12-010 -- an ad-hoc script split each line on
'=' and printed the "key"; the file was one line (a database URL ending in
?sslmode=require) so the "key" was the whole URL, password included. The
secrets_dump rail in projects/pty-supervisor/hooks/bash_safety_rails.py blocks
that shape of command and points here.

Usage: bin/secrets-audit.py [--dir PATH] [--env PATH]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

URL_USERINFO = re.compile(r"^[a-z][a-z0-9+.-]*://[^/@\s]*:[^@\s]*@")
URL = re.compile(r"^[a-z][a-z0-9+.-]*://")
KV_LINE = re.compile(r"^[A-Z][A-Z0-9_]*=")
KEY_NAME = re.compile(r"[A-Z][A-Z0-9_]*")


def _lines(text: str) -> list[str]:
    """Non-empty, non-comment lines, stripped."""
    out = []
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            out.append(line)
    return out


def _key_name(line: str) -> str:
    """The name left of '=', only if it is an uppercase identifier; else '?'.

    A line with no '=' has no key at all, so it is '?' -- never the line itself.
    Also '?' when the line may be a bare secret rather than KEY=VALUE:
      - nothing after the first '=' except more '=' (padded base32/base64 such as
        JBSWY3DPEHPK3PXP==== splits into name JBSWY3DPEHPK3PXP and value ===), or
      - the name is 16+ characters with no '_' (token-shaped, not a variable name).
    """
    if "=" not in line:
        return "?"
    name, _, value = line.partition("=")
    name = name.strip()
    if name.startswith("export "):
        name = name[len("export "):].strip()
    if not value.strip().strip("="):
        return "?"
    if len(name) >= 16 and "_" not in name:
        return "?"
    return name if KEY_NAME.fullmatch(name) else "?"


def _bucket(n: int) -> str:
    if n < 16:
        return "<16"
    if n < 32:
        return "16-31"
    if n < 64:
        return "32-63"
    return "64+"


def classify(text: str) -> tuple[int, str, str, str | None]:
    """Return (line count, class, len-bucket, keys-or-None). No content."""
    total_lines = len(text.splitlines())
    lines = _lines(text)
    nonempty = [l for l in (r.strip() for r in text.splitlines()) if l]
    if any(URL_USERINFO.match(l) for l in lines):
        cls = "url-with-userinfo"
    elif any(URL.match(l) for l in lines):
        cls = "url"
    else:
        kv = sum(1 for l in lines if KV_LINE.match(l))
        if len(lines) > 1 and kv:
            cls = f"kv:{kv}"
        elif len(nonempty) == 1:
            cls = "single-value"
        elif "-----BEGIN" in text:
            cls = "pem"
        else:
            cls = "other"
    bucket = _bucket(len(nonempty[0])) if len(nonempty) == 1 else "-"
    keys = ",".join(_key_name(l) for l in lines) if cls.startswith("kv:") else None
    return total_lines, cls, bucket, keys


def _safe_name(name: str) -> str:
    return "".join(c if c.isprintable() and c != "\t" else "?" for c in name)


def _read(path: Path) -> str | None:
    try:
        return path.read_bytes().decode("utf-8", errors="replace")
    except OSError:
        return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Shape-only audit of a secrets directory.")
    ap.add_argument("--dir", default=str(Path.home() / ".karakos" / "secrets"))
    ap.add_argument("--env", default=None)
    args = ap.parse_args(argv)

    d = Path(args.dir).expanduser()
    if not d.is_dir():
        print("secrets-audit: not a directory", file=sys.stderr)
        return 2
    for p in sorted(d.iterdir(), key=lambda q: q.name):
        if not p.is_file():
            continue
        text = _read(p)
        name = _safe_name(p.name)
        if text is None:
            print(f"{name}\tunreadable")
            continue
        n, cls, bucket, keys = classify(text)
        row = f"{name}\tlines={n}\t{cls}\t{bucket}"
        if keys is not None:
            row += f"\tkeys={keys}"
        print(row)

    if args.env:
        text = _read(Path(args.env).expanduser())
        if text is None:
            print("env\tunreadable")
        else:
            print("env\tkeys=" + ",".join(_key_name(l) for l in _lines(text)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
