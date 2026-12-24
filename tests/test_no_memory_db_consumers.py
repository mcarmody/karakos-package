"""After 4.2b only the migrator (lib/migrate) opens a 1.x memory.db.

Walks every tracked .py/.sh/.ts file outside EXCLUDED_PREFIXES and fails
on a memory.db reference or a 1.x table statement.
"""
import subprocess

from conftest import PACKAGE_ROOT

NEEDLES = ("memory.db", "memory/memory.db", "FROM episodes", "FROM facts", "FROM patterns",
           "INTO episodes", "INTO facts")
SUFFIXES = (".py", ".sh", ".ts")
# fleet/ is a snapshot that no install runs, and its "patterns" table is in another database.
EXCLUDED_PREFIXES = ("tests/", "lib/migrate/", "docs/", "fleet/")
# Nothing is allowlisted: the migrator (lib/migrate) is the only 1.x memory.db reader.
ALLOWLIST = set()
# Dev tooling that BUILDS 1.x installs as migrator test fixtures (step 7.1). It
# writes a 1.x memory.db on purpose and never runs inside an install.
FIXTURE_TOOLS = {"tools/seed_fixture.py"}
MUST_BE_SCANNED = ("bin/relay.py", "bin/oneshot.py", "bin/purge-data.py")


def tracked():
    out = subprocess.run(["git", "ls-files"], cwd=PACKAGE_ROOT, capture_output=True,
                         text=True, check=True).stdout.split("\n")
    return [f for f in out if f.endswith(SUFFIXES)]


def scanned():
    return [f for f in tracked() if not f.startswith(EXCLUDED_PREFIXES)]


def test_audited_files_are_scanned():
    files = set(scanned())
    for f in MUST_BE_SCANNED:
        assert f in files, f"{f} is not covered by the guard"
        assert f not in ALLOWLIST and f not in FIXTURE_TOOLS


def test_no_memory_db_consumers():
    hits = []
    for f in scanned():
        if f in ALLOWLIST or f in FIXTURE_TOOLS:
            continue
        text = (PACKAGE_ROOT / f).read_text(errors="replace")
        for n in NEEDLES:
            if n in text:
                hits.append(f"{f}: {n}")
    assert not hits, "memory.db consumers outside the migrator:\n" + "\n".join(hits)
