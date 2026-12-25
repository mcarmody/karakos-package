"""Where `message_queue` actually lives, for code that reads it directly.

HESTIA (specs/2026-09-05-hestia-pi-as-hearth.md, 2026-09-05): the switchboard
came home to the Pi. `message_queue` is authoritative there, in the Pi's own
`~/.karakos/data/agent-server.db`, and that is the only writable copy. What used to
work — opening `~/.karakos/data/agent-server.db` and selecting from
`message_queue` — now reads a frozen table on the desktop that nothing
updates. Silently. That is Herald's 2026-09-05 outage, and this module exists
so it cannot repeat by accident.

Three cases:

- **On the queue home (the Pi).** `~/.karakos/data/agent-server.db` there —
  deliberately the same filename the Pi already had, because
  `herald_supervisor.py` hardcodes that path and has no HTTP backend. Making
  the Pi's existing file the queue store is what lets Herald read the live
  queue with no code change at all. On the Pi that file is authoritative for
  `message_queue`; on the desktop the same-named file is authoritative for
  `cost_events`, `sessions` and `turn_events`, and its `message_queue` is a
  frozen rollback nothing reads.
- **Off it, reading.** A read-only replica,
  `~/.karakos/data/agent-server-mirror.db`: a whole-file VACUUM INTO snapshot
  of the Pi's agent-server.db pulled by `bin/mirror-agent-server-db.sh`
  (desktop cron), which includes `message_queue` with its indexes. Minutes
  stale is fine for looking at what happened, and it is never written back.
  Until 2026-09-23 this was a second, message_queue-only replica
  (`queue-mirror.db`, `bin/queue-mirror-pull.sh` every 2 minutes) of the
  same table; retired as a duplicate (Karakos review, runtime finding 30).
  `AGENT_SERVER_DB_MIRROR` overrides the path, same as the pull script.
- **Off it, writing.** There is no local path. Use the broker's
  `/v1/queue/insert`; see `bin/poke-hive.sh` and `bin/cc-enqueue.sh`.

`QUEUE_DB` overrides everything, for tests and for one-off surgery.

Two homes since CRICKHOLLOW P4 (PR #1513, the desktop cutover). An agent
whose shard in `data/shards.json` has `queue_home: "desktop"` (the Amos legs,
the second agent) is written by the desktop broker into the desktop's
`~/.karakos/data/agent-server.db`; every other agent (herald, the batch
workers) is written by the Pi broker into the Pi's file. Readers that want
every agent's rows use `open_queue_union()`: it reads the Pi's file and the
desktop's file (each host gets the other one as a read replica, see
`union_paths()`) and exposes them as the TEMP VIEW `message_queue_all` with a
`source` column ('pi' or 'desktop'). Callers that need only one file keep
using `queue_db_path()`.
"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import time
import sys
from pathlib import Path
from urllib.parse import quote

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[0])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import hosts as _hosts  # noqa: E402
import paths as _paths  # noqa: E402

# After HESTIA the queue home is the Pi again. Kept as an env var because it
# moved once (TARTARUS put it on the desktop for five hours) and the whole
# point of this module is that moving it must not be a silent change.
HOME_HOSTNAME = os.environ.get("KARAKOS_QUEUE_HOME_HOSTNAME", _hosts.hostname("pi"))

QUEUE_DB = Path.home() / ".karakos" / "data" / "agent-server.db"
MIRROR_DB = Path(os.environ.get("AGENT_SERVER_DB_MIRROR")
                 or Path.home() / ".karakos" / "data" / "agent-server-mirror.db")


def on_queue_home() -> bool:
    """True when this host owns the queue file."""
    return socket.gethostname().split(".")[0].lower() == HOME_HOSTNAME.lower()


def queue_db_path(*, for_write: bool = False) -> Path:
    """Path to open for `message_queue`.

    `for_write=True` off the queue home raises: there is no correct local
    file to write, and writing the mirror would be lost on the next pull.
    """
    override = os.environ.get("QUEUE_DB")
    if override:
        return Path(override)
    if on_queue_home():
        return QUEUE_DB
    if for_write:
        raise RuntimeError(
            "message_queue is not writable from this host (HESTIA: it lives on "
            f"{HOME_HOSTNAME}). Insert through the queue-broker's "
            "/v1/queue/insert instead — see bin/cc-enqueue.sh."
        )
    return MIRROR_DB


def mirror_age_seconds() -> float | None:
    """Seconds since the read replica was refreshed, or None if absent.

    Callers that report numbers to a human should say how stale they are
    rather than presenting a mirror as live.
    """
    try:
        import time
        return time.time() - MIRROR_DB.stat().st_mtime
    except OSError:
        return None


# ------------------------------------------------------------ two homes (P5a)
# Read by every reader that wants all agents' rows. CRICKHOLLOW P5a, PR
# (crickhollow p5a: per-agent queue union for the Pi readers): the desktop's
# rows reach the Pi as bin/push-agent-server-db-to-pi.sh's read-only replica.
DESKTOP_MIRROR_DB = Path(os.environ.get("AGENT_SERVER_DESKTOP_MIRROR")
                         or Path.home() / ".karakos" / "data" / "agent-server-desktop-mirror.db")
DESKTOP_HOSTNAME = os.environ.get("KARAKOS_QUEUE_DESKTOP_HOSTNAME", _hosts.hostname("desktop"))


def _shards_path() -> Path:
    return Path(os.environ.get("SHARDS_FILE") or (_paths.data() / "shards.json"))


def desktop_home_agents(shards_path: Path | None = None) -> frozenset[str]:
    """Agents whose message_queue home is the desktop: `shards[name].queue_home
    == "desktop"` in data/shards.json. Anything else is Pi-homed. An unreadable
    registry raises rather than returning an empty set: an empty set would make
    every desktop agent's rows come from the stale file without any error."""
    path = Path(shards_path) if shards_path is not None else _shards_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise RuntimeError(f"queue_db: cannot read shard registry {path}: {e}") from e
    shards = data.get("shards") if isinstance(data, dict) else None
    if not isinstance(shards, dict):
        raise RuntimeError(f"queue_db: {path} has no 'shards' map")
    return frozenset(name for name, cfg in shards.items()
                     if isinstance(cfg, dict) and cfg.get("queue_home") == "desktop")


def queue_home_for(agent: str) -> str:
    """'desktop' or 'pi': the file this agent's message_queue rows are written to."""
    return "desktop" if agent in desktop_home_agents() else "pi"


def union_paths() -> tuple[Path, Path]:
    """(pi_rows_file, desktop_rows_file) as readable from THIS host.
    On the Pi: its own file and the desktop replica. On the desktop: the Pi's
    replica (MIRROR_DB) and its own file. Elsewhere: both replicas.
    QUEUE_DB, when set, stands in for whichever file this host owns."""
    override = os.environ.get("QUEUE_DB")
    own = Path(override) if override else QUEUE_DB
    if on_queue_home():
        return own, DESKTOP_MIRROR_DB
    if socket.gethostname().split(".")[0].lower() == str(DESKTOP_HOSTNAME).lower():
        return MIRROR_DB, own
    return MIRROR_DB, DESKTOP_MIRROR_DB


def desktop_rows_replica_age() -> float | None:
    """Seconds since the desktop-rows file was written, when that file is a
    replica on this host (the Pi, or a third host); None on the desktop, where
    it is the live file, and +inf when the replica is missing. Measured from
    the snapshot time the push stamps in PRAGMA user_version (mtime as the
    fallback). A reader that
    alerts on row age uses this to tell a stale replica from a stuck agent
    (review of PR #1543, 2026-10-29)."""
    _, desk_file = union_paths()
    if desk_file != DESKTOP_MIRROR_DB:
        return None
    try:
        mtime = desk_file.stat().st_mtime
    except OSError:
        return float("inf")  # no replica at all: older than any threshold
    # The push stamps the snapshot time in PRAGMA user_version; the mtime is
    # only the end of the transfer, so it under-states the lag by the push time.
    try:
        c = sqlite3.connect(_ro_uri(desk_file), uri=True)
        try:
            taken = c.execute("PRAGMA user_version").fetchone()[0]
        finally:
            c.close()
    except sqlite3.Error:
        taken = 0
    # The stamp is the desktop's clock; trust it only when it sits within
    # STAMP_SKEW_S before the Pi-side mtime (a transfer takes under a minute),
    # otherwise one skewed clock would make every age read wrong.
    if taken and 0 <= mtime - taken <= STAMP_SKEW_S:
        return max(0.0, time.time() - taken)
    return max(0.0, time.time() - mtime)


STAMP_SKEW_S = 420  # a snapshot stamp further than this before the file's mtime is not trusted (snapshot 180 s + transfer 240 s)
DESKTOP_ID_FLOOR = 1000000  # desktop sqlite_sequence set here 2026-10-29; Pi ids stay far below


_overlap_warned = False  # print the overlap warning once per process


def _warn_if_desktop_ids_overlap(conn: sqlite3.Connection) -> None:
    """Readers such as erech-flag key their seen-sets on id alone, which is safe
    only while desktop ids (>= DESKTOP_ID_FLOOR + 1) and Pi ids stay disjoint.
    A rebuilt or restored desktop file restarts at 1; say so loudly (once per
    process)."""
    global _overlap_warned
    if _overlap_warned:
        return
    try:
        # MAX(): sqlite_sequence has no unique key, so a replica built by an
        # older push can carry two rows for the table.
        row = conn.execute(
            "SELECT MAX(seq) FROM d.sqlite_sequence WHERE name = 'message_queue'").fetchone()
    except sqlite3.Error:
        return
    if row is not None and row[0] is not None and row[0] < DESKTOP_ID_FLOOR:
        _overlap_warned = True
        print(f"queue_db: WARNING desktop message_queue sqlite_sequence is {row[0]} "
              f"(< {DESKTOP_ID_FLOOR}); new desktop ids can collide with Pi ids and "
              f"readers keyed on id alone (erech seen-set) will mis-attribute rows",
              file=sys.stderr)


def _ro_uri(path: Path) -> str:
    return "file:" + quote(str(path)) + "?mode=ro"


def _quote(column: str) -> str:
    return '"' + column.replace('"', '""') + '"'


def _table_columns(conn: sqlite3.Connection, schema: str) -> list[str]:
    # schema is one of the literals "main", "p", "d" -- never caller input.
    return [row[1] for row in conn.execute(f"PRAGMA {schema}.table_info(message_queue)")]


def _shared_columns(conn: sqlite3.Connection, have_pi: bool, have_desk: bool) -> list[str]:
    """Columns both files have, in the Pi file's order. The view selects these
    explicitly, so a column present on only one host cannot shift positions in
    the UNION ALL."""
    if have_pi and have_desk:
        desk = set(_table_columns(conn, "d"))
        cols = [c for c in _table_columns(conn, "p") if c in desk]
    elif have_pi:
        cols = _table_columns(conn, "p")
    else:
        cols = _table_columns(conn, "d")
    if not cols:
        raise sqlite3.OperationalError("message_queue not found in the readable queue files")
    return cols


def _union_view_sql(have_pi: bool, have_desk: bool, cols: list[str]) -> str:
    # The agent list lives in TEMP TABLE desk_agents (filled with ? binds):
    # SQLite refuses bound parameters inside CREATE VIEW.
    sel = ", ".join(_quote(c) for c in cols)
    if not (have_pi and have_desk):
        only = "p" if have_pi else "d"
        label = "pi" if have_pi else "desktop"
        # Pi file alone: desktop-homed agents are excluded (their copies there
        # are frozen pre-cutover). Desktop file alone is the live file: keep all.
        where = " WHERE agent NOT IN (SELECT agent FROM temp.desk_agents)" if have_pi else ""
        return (f"CREATE TEMP VIEW message_queue_all AS "
                f"SELECT '{label}' AS source, {sel} FROM {only}.message_queue{where}")
    in_desk = "IN (SELECT agent FROM temp.desk_agents)"
    not_in_desk = "NOT IN (SELECT agent FROM temp.desk_agents)"
    return (
        "CREATE TEMP VIEW message_queue_all AS "
        # desktop-homed agents: the desktop file is authoritative
        f"SELECT 'desktop' AS source, {sel} FROM d.message_queue WHERE agent {in_desk} "
        "UNION ALL "
        # Pi-homed agents: the Pi file
        f"SELECT 'pi' AS source, {sel} FROM p.message_queue WHERE agent {not_in_desk} "
        "UNION ALL "
        # desktop-homed agents present only in the Pi file (never reached the desktop)
        f"SELECT 'pi' AS source, {sel} FROM p.message_queue p1 WHERE p1.agent {in_desk} "
        "AND NOT EXISTS (SELECT 1 FROM d.message_queue d1 WHERE d1.message_id = p1.message_id) "
        "UNION ALL "
        # Pi-homed agents present only in the desktop file
        f"SELECT 'desktop' AS source, {sel} FROM d.message_queue d1 WHERE d1.agent {not_in_desk} "
        "AND NOT EXISTS (SELECT 1 FROM p.message_queue p1 WHERE p1.message_id = d1.message_id)"
    )


def open_queue_union(timeout: float = 30) -> sqlite3.Connection:
    """Read-only connection with TEMP VIEW `message_queue_all`: every
    message_queue column plus `source` ('pi' or 'desktop'). A desktop-homed
    agent's rows come from the desktop file, a Pi-homed agent's from the Pi
    file; a row that exists only in the other file (matched by message_id) is
    included too. The two files are attached as `p` (Pi rows) and `d` (desktop
    rows) on an in-memory connection, so neither is ever written. A missing
    file is reported on stderr and the view is built from the other one; both
    missing raises sqlite3.OperationalError. In that one-file fallback every
    row carries that file's source label; with only the Pi file, desktop-homed
    agents are absent (not relabelled `pi`), since their copies there are frozen
    pre-cutover, so a missing replica never serves them as live rows. With only
    the desktop file every row is kept. Readers that must not
    double-count check for the stderr line, or skip the run."""
    pi_file, desk_file = union_paths()
    have_pi, have_desk = pi_file.exists(), desk_file.exists()
    if not (have_pi or have_desk):
        raise sqlite3.OperationalError(
            f"no message_queue file: neither {pi_file} nor {desk_file} exists")
    if not have_pi:
        print(f"queue_db: pi rows file missing ({pi_file}); reading desktop rows only",
              file=sys.stderr)
    if not have_desk:
        print(f"queue_db: desktop rows file missing ({desk_file}); reading pi rows only",
              file=sys.stderr)
    conn = sqlite3.connect(":memory:", timeout=timeout, uri=True)
    conn.row_factory = sqlite3.Row
    try:
        if have_pi:
            conn.execute("ATTACH DATABASE ? AS p", (_ro_uri(pi_file),))
        if have_desk:
            conn.execute("ATTACH DATABASE ? AS d", (_ro_uri(desk_file),))
        cols = _shared_columns(conn, have_pi, have_desk)
        if have_desk:
            _warn_if_desktop_ids_overlap(conn)
        conn.execute("CREATE TEMP TABLE desk_agents (agent TEXT PRIMARY KEY)")
        conn.executemany("INSERT INTO temp.desk_agents (agent) VALUES (?)",
                         [(a,) for a in sorted(desktop_home_agents())])
        conn.execute(_union_view_sql(have_pi, have_desk, cols))
    except Exception:
        conn.close()
        raise
    return conn


def add_single_source_view(conn: sqlite3.Connection, source: str = "pi") -> None:
    """Give a connection whose `main` is ONE queue file the TEMP VIEW
    `message_queue_all` (with a constant `source`), so a query written against
    the union also runs against an explicit single file (`--db`, tests)."""
    if source not in ("pi", "desktop"):
        raise ValueError(f"unknown queue source {source!r}")
    cols = _table_columns(conn, "main")
    sel = ", ".join(_quote(c) for c in cols)
    conn.execute("DROP VIEW IF EXISTS temp.message_queue_all")
    conn.execute(f"CREATE TEMP VIEW message_queue_all AS "
                 f"SELECT '{source}' AS source, {sel} FROM main.message_queue")
