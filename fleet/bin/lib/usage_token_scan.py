"""usage_token_scan.py — incremental token scanner for Claude Code transcripts.

Shared by bin/usage-token-sample.py on both the desktop (imported directly)
and the Pi (invoked over ssh as a subprocess of the same bin/usage-token-
sample.py file, per the ssh-runs-the-same-script pattern in bin/mazarbul.py
— nothing is copied onto the Pi, only stdin/stdout cross the wire).

Scans every `*.jsonl` transcript under a `~/.claude/projects` tree
(this glob already excludes the `*.jsonl.batch` marker files that sit
alongside real transcripts — confirmed empirically 2026-09-28, they are
always 0 bytes and are lock/marker files, not duplicate content) and sums
per-model token usage from `type: "assistant"` lines.

Dedup and correctness notes (probed against ~1500 real transcript files
2026-09-28 before writing this):

- A given assistant message id can appear more than once in a transcript
  (observed: exact duplicate usage on both lines) and, because a resumed/
  compacted session can replay old history into a new session file whose
  per-file byte cursor starts at 0, an id already counted can reappear in a
  file this scanner has never seen before. The single defense that covers
  both cases is a persisted, capped set of already-counted message ids
  (`seen_ids`) — every id is counted exactly once, ever, regardless of
  which file or byte offset it shows up at.
- `message.usage` top-level fields (input_tokens, output_tokens,
  cache_creation_input_tokens, cache_read_input_tokens) are already the sum
  of `usage.iterations[]` entries whose `type == "message"` — confirmed by
  comparing a real record with a nested "message" x2 + "advisor_message" x1
  iterations list: top-level input/output/cache-read/cache-write each
  equalled the sum of the two "message" iterations only. So top-level
  usage is taken as-is (not re-summed from iterations) to avoid double
  counting the "message" iterations.
- Non-"message" iterations (seen so far: "advisor_message", the advisor()
  tool's own model call, billed separately and NOT folded into the parent's
  top-level usage) are real token spend this account incurs and are counted
  separately, keyed by that iteration's own `model` field (falling back to
  "<parent-model>:advisor" if absent), deduped by
  f"{message_id}:{iteration_index}" so a replayed parent message can't
  double-count its advisor iterations either.
- `message.model == "<synthetic>"` lines carry no real usage and are
  skipped.
- Cross-file replay is real, not hypothetical: probed against the live
  fleet 2026-09-28, 126 of ~76,000 message ids showed up in two distinct
  files — every one a parent-transcript / subagents/agent-*.jsonl pair (the
  final message of a forked subagent is written to both). The persisted,
  cross-run `seen_ids` set already prevents double counting these once an
  id has been counted through a non-baseline scan. The gap it does NOT
  cover: a message whose only occurrence predates this scanner's baseline
  (so it was never added to `seen_ids`) later getting copied into a
  brand-new file by a resumed/compacted session. `floor_ts` exists for
  exactly that case — see `scan()`.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

# Token classes tracked per (host, model). "cw5"/"cw1h" are the 5-minute and
# 1-hour cache-write TTLs, priced differently (see bin/push-cost-attribution.py's
# W table: in=1, cw5=1.25, cw1h=2, cr=0.1, out=5), so they're kept separate
# rather than folded into one "cache_write" bucket.
CLASSES = ("in", "out", "cw5", "cw1h", "cr")

MAX_SEEN_IDS = 50_000  # bounded; oldest are dropped in insertion order


def empty_deltas() -> dict:
    return {}


def _bump(deltas: dict, model: str, cls: str, amount: int) -> None:
    if not amount:
        return
    bucket = deltas.setdefault(model, {c: 0 for c in CLASSES})
    bucket[cls] += amount


def _extract_top_level(usage: dict) -> dict:
    cc = usage.get("cache_creation") or {}
    cw5 = cc.get("ephemeral_5m_input_tokens")
    cw1h = cc.get("ephemeral_1h_input_tokens")
    if not cc:
        # Older/degenerate records without the nested split: assume the
        # (much more common) 5-minute default TTL rather than drop the count.
        cw5 = usage.get("cache_creation_input_tokens") or 0
        cw1h = 0
    return {
        "in": usage.get("input_tokens") or 0,
        "out": usage.get("output_tokens") or 0,
        "cw5": cw5 or 0,
        "cw1h": cw1h or 0,
        "cr": usage.get("cache_read_input_tokens") or 0,
    }


def _process_line(line: str, deltas: dict, seen_ids: set, new_ids_order: list,
                   floor_ts: str | None = None) -> None:
    try:
        d = json.loads(line)
    except json.JSONDecodeError:
        return
    if d.get("type") != "assistant":
        return
    m = d.get("message") or {}
    model = m.get("model")
    mid = m.get("id")
    usage = m.get("usage")
    if not usage or not mid or model == "<synthetic>":
        return
    if floor_ts is not None:
        ts = d.get("timestamp")
        # A brand-new file (this is only called with floor_ts set for files
        # new to the cursor) whose line predates our last successful scan is
        # presumed pre-existing history a resumed/compacted session copied
        # in, not new usage -- skip counting it (and don't mark it seen: if
        # it's genuinely new and just clock-skewed, a later run will still
        # catch it once its own file's cursor is no longer "new").
        if ts is not None and ts < floor_ts:
            return
    if mid not in seen_ids:
        seen_ids.add(mid)
        new_ids_order.append(mid)
        vals = _extract_top_level(usage)
        for cls, amount in vals.items():
            _bump(deltas, model, cls, amount)
    # Non-"message" iterations (advisor calls, etc.) are separate spend, not
    # part of the top-level usage above, and keyed by their own message-id +
    # index so a replay of the parent can't double count them either.
    for idx, it in enumerate(usage.get("iterations") or []):
        if it.get("type") in (None, "message"):
            continue
        it_key = f"{mid}:{idx}"
        if it_key in seen_ids:
            continue
        seen_ids.add(it_key)
        new_ids_order.append(it_key)
        it_model = it.get("model") or f"{model}:advisor"
        cc = it.get("cache_creation") or {}
        vals = {
            "in": it.get("input_tokens") or 0,
            "out": it.get("output_tokens") or 0,
            "cw5": cc.get("ephemeral_5m_input_tokens") or 0,
            "cw1h": cc.get("ephemeral_1h_input_tokens") or 0,
            "cr": it.get("cache_read_input_tokens") or 0,
        }
        for cls, amount in vals.items():
            _bump(deltas, it_model, cls, amount)


def _iter_transcripts(root: Path) -> Iterable[Path]:
    if not root.exists():
        return
    for p in root.rglob("*.jsonl"):
        # agy-<agent>/ exports carry Gemini and agy-served claude-* usage, not Claude Code's
        # weekly-limit spend: keep them out of the Claude token fit.
        try:
            top = p.relative_to(root).parts[0]
        except (ValueError, IndexError):
            top = ""
        if top.startswith("agy-"):
            continue
        yield p


def scan(root: Path, cursors: dict, seen_ids_list: list, baseline: bool = False,
         floor_ts: str | None = None):
    """Scan `root` for new transcript bytes since `cursors`.

    cursors: {relpath: {"offset": int, "size": int}}
    seen_ids_list: previously-persisted seen ids (list, insertion order)
    floor_ts: only applied to files that are NEW to `cursors` (never scanned
        before) -- lines whose own timestamp predates this are skipped, not
        counted. Guards against a resumed/compacted session copying
        pre-baseline (or otherwise already-accounted-for) history into a
        brand-new transcript file, whose fresh cursor would otherwise make
        that old content look like new usage. A KNOWN file's new bytes need
        no such guard: they are, by construction, everything written since
        the last successful scan of that exact file.

    Returns (deltas, new_cursors, new_seen_ids_list, stats). In baseline
    mode, every file's cursor is set to its current end with no parsing —
    used on the very first run so a cold start doesn't attribute a
    fleet's entire transcript history to one 30-minute interval.
    """
    seen_ids = set(seen_ids_list)
    new_ids_order = list(seen_ids_list)
    deltas: dict = {}
    new_cursors = dict(cursors)
    files_seen = 0
    files_advanced = 0
    files_new = 0
    bytes_read = 0

    for f in _iter_transcripts(root):
        files_seen += 1
        try:
            rel = str(f.relative_to(root))
        except ValueError:
            rel = str(f)
        try:
            size = f.stat().st_size
        except OSError:
            continue
        cur = cursors.get(rel)
        is_new = cur is None
        if is_new:
            files_new += 1
        offset = 0 if is_new else cur.get("offset", 0)
        if offset > size:
            # File shrank/rotated under us -- restart from 0. Treat this
            # exactly like a brand-new file for floor_ts purposes: whatever
            # is now at the front of this file is, from this scanner's
            # perspective, unverified content it has never actually counted
            # before (the earlier bytes it HAD counted are gone), so the
            # same guard against replayed/pre-existing history applies.
            offset = 0
            is_new = True

        if baseline:
            new_cursors[rel] = {"offset": size, "size": size}
            continue

        if offset >= size:
            new_cursors[rel] = {"offset": offset, "size": size}
            continue

        try:
            with f.open("rb") as fh:
                fh.seek(offset)
                chunk = fh.read(size - offset)
        except OSError:
            continue
        # Only advance past complete lines.
        last_nl = chunk.rfind(b"\n")
        if last_nl == -1:
            new_cursors[rel] = {"offset": offset, "size": size}
            continue
        usable = chunk[: last_nl + 1]
        bytes_read += len(usable)
        files_advanced += 1
        line_floor = floor_ts if is_new else None
        for line in usable.decode("utf-8", errors="replace").splitlines():
            if line.strip():
                _process_line(line, deltas, seen_ids, new_ids_order, floor_ts=line_floor)
        new_cursors[rel] = {"offset": offset + len(usable), "size": size}

    if len(new_ids_order) > MAX_SEEN_IDS:
        new_ids_order = new_ids_order[-MAX_SEEN_IDS:]

    stats = {
        "files_seen": files_seen,
        "files_new": files_new,
        "files_advanced": files_advanced,
        "bytes_read": bytes_read,
    }
    return deltas, new_cursors, new_ids_order, stats
