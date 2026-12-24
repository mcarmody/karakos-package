#!/usr/bin/env python3
"""Static syntax-check for Python embedded in shell heredocs.

Catches the class of bug that crashed bin/drift-hook-audit.sh in cron on
2026-06-22 (a missing `except` block in heredoc Python — invisible until the
job ran). Cron-run scripts often pipe Python into `python3 - <<'PY' ... PY`;
a syntax error there is silent until the next fire, often unobserved.

Scope: only QUOTED heredocs (`<<'DELIM'` / `<<"DELIM"`) are checked, because
those reach the interpreter verbatim. Unquoted heredocs undergo shell
`$VAR` expansion first, so their pre-expansion text isn't valid to compile.

Usage:  bin/check-heredoc-python.py [path ...]      (default: bin/*.sh)
Exit:   0 = all clean, 1 = at least one syntax error.
"""
import sys, re, glob, os

# python3 ... <<'DELIM'   or   python ... <<-"DELIM"   (quoted delimiter only)
START = re.compile(r'\bpython3?\b.*?<<(-?)\s*([\'"])(\w+)\2')


def check_file(path):
    errors = []
    try:
        lines = open(path, encoding="utf-8").read().splitlines()
    except (OSError, UnicodeDecodeError):
        return errors
    i = 0
    n = len(lines)
    while i < n:
        # A shell comment cannot open a heredoc. Prose that quotes the pattern
        # (`# python3 - <<'PY' already takes stdin`) otherwise matches, and the
        # damage is double: the following comment lines get compiled as Python
        # and reported as an error, and the scan swallows the REAL heredoc that
        # the comment was documenting, so it is never checked at all.
        if lines[i].lstrip().startswith("#"):
            i += 1
            continue
        m = START.search(lines[i])
        if not m:
            i += 1
            continue
        dash, _q, delim = m.groups()
        # A `\`-continued marker line extends the logical command; the heredoc
        # body begins only after the continuation ends (e.g. `... <<'PY' || \`
        # then a fallback line, then the body). Skip those continuation lines.
        k = i
        while k < n and lines[k].rstrip().endswith("\\"):
            k += 1
        body_start = k + 1           # body begins after the full logical line
        body = []
        j = body_start
        closed = False
        while j < n:
            term = lines[j].lstrip("\t") if dash else lines[j]
            if term.strip() == delim and (dash or lines[j] == delim or lines[j].strip() == delim):
                closed = True
                break
            body.append(lines[j])
            j += 1
        if closed and body:
            src = "\n".join(body)
            try:
                compile(src, path, "exec")
            except SyntaxError as e:
                # report the real file line number
                fileline = body_start + (e.lineno or 1)
                errors.append((fileline, e.msg))
        i = j + 1
    return errors


def main(argv):
    targets = argv[1:] or sorted(glob.glob(os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "*.sh")))
    total = 0
    checked = 0
    for path in targets:
        errs = check_file(path)
        checked += 1
        for line, msg in errs:
            print(f"{path}:{line}: SyntaxError: {msg}")
            total += 1
    if total:
        print(f"\n{total} heredoc-Python syntax error(s) across {checked} file(s).")
        return 1
    print(f"OK: {checked} file(s), no heredoc-Python syntax errors.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
