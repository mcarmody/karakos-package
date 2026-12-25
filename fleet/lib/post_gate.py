"""post_gate.py -- the outbound Discord post filter (one deterministic gate).

Every Discord send site asks this module before it sends. No model is
involved: the decision is a table lookup over config/post-policy.yaml.

    from lib.post_gate import allow
    if not allow("bin.pr-announcer.post_pr_embed", channel_id, text,
                 kind="build", origin="script"):
        return            # suppressed (enforce mode only)

Layers
  1. kind    declared by the sender (alert|report|reply|notice|build|
             heartbeat|outage). Unknown/missing -> notice.
  2. origin  reply (answering a principal) | supervisor | script | agent.
             Missing -> script. A reply always passes.
  3. rules   config/post-policy.yaml never / snooze / cap / dedupe / content.
             The always_through class (outages, replies, anything a principal
             asked for) is checked first and cannot be suppressed.

Safety
  * mode: shadow (the shipped default) logs what WOULD be suppressed to
    logs/post-policy.jsonl and sends everything. Only mode: enforce drops.
  * allow() FAILS OPEN: any exception returns True and logs the error.
  * Suppressed (and shadow-suppressed) posts are written to the audit log
    with the rule and reason. Posts that pass are not logged here (the
    discord-audit log already records those).

CLI: bin/post-gate.py wraps allow() for bash callers.

Env overrides (tests): POST_POLICY_PATH, POST_POLICY_LOG, POST_POLICY_STATE.
Env defaults a sender may export: POST_KIND, POST_ORIGIN.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sys
_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[0])
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402

WORKSPACE = Path(os.environ.get("AMOS_WORKSPACE") or Path(os.path.abspath(__file__)).parent.parent)

KINDS = ("alert", "report", "reply", "notice", "build", "heartbeat", "outage")
ORIGINS = ("reply", "supervisor", "script", "agent")
DEFAULT_KIND = "notice"
DEFAULT_ORIGIN = "script"
PREVIEW_CHARS = 200

_policy_cache: dict = {}   # path -> (mtime_ns, parsed)


@dataclass
class Decision:
    send: bool            # True = the caller should post
    action: str           # pass | always | suppress | shadow-suppress
    reason: str = ""
    rule: str = ""
    mode: str = "shadow"


def _policy_path() -> Path:
    return Path(os.environ.get("POST_POLICY_PATH") or _paths.config_file("post-policy.yaml"))


def _log_path() -> Path:
    return Path(os.environ.get("POST_POLICY_LOG") or _paths.logs() / "post-policy.jsonl")


def _state_path() -> Path:
    return Path(os.environ.get("POST_POLICY_STATE") or _paths.state() / "post-policy-counts.json")


def normalize_kind(kind) -> str:
    k = str(kind or os.environ.get("POST_KIND") or "").strip().lower()
    return k if k in KINDS else DEFAULT_KIND


def normalize_origin(origin) -> str:
    o = str(origin or os.environ.get("POST_ORIGIN") or "").strip().lower()
    return o if o in ORIGINS else DEFAULT_ORIGIN


def load_policy(path: Path | None = None) -> dict:
    """Parse the policy file (cached by mtime). Raises on unreadable/invalid
    YAML; allow() turns that into a fail-open pass."""
    import yaml
    p = path or _policy_path()
    mtime = p.stat().st_mtime_ns
    cached = _policy_cache.get(str(p))
    if cached and cached[0] == mtime:
        return cached[1]
    data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise ValueError("post-policy.yaml must be a mapping")
    _policy_cache[str(p)] = (mtime, data)
    return data


def _as_list(v) -> list:
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _lower(v) -> list:
    return [str(x).lower() for x in _as_list(v)]


def _matches(rule: dict, *, kind, origin, site, channel, text) -> bool:
    if rule.get("kinds") and kind not in _lower(rule["kinds"]):
        return False
    if rule.get("origins") and origin not in _lower(rule["origins"]):
        return False
    if rule.get("sites") and not any(fnmatch.fnmatch(site, str(g)) for g in _as_list(rule["sites"])):
        return False
    if rule.get("channels") and str(channel) not in [str(x) for x in _as_list(rule["channels"])]:
        return False
    if rule.get("pattern") and not re.search(str(rule["pattern"]), text, re.IGNORECASE):
        return False
    return True


def _parse_until(v) -> float:
    dt = v if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def _cap_hit(rule: dict, text: str, now: float, topic: str | None = None) -> bool:
    """Record this attempt against the rule's topic; True if over the cap.
    `topic` overrides the derived topic key (used by the dedupe layer)."""
    import fcntl
    tp = None if topic else rule.get("topic_pattern")
    topic = topic or str(rule.get("id") or "cap")
    if tp:
        m = re.search(str(tp), text, re.IGNORECASE)
        if m:
            topic = f"{topic}:{(m.group(1) if m.groups() else m.group(0)).strip().lower()[:120]}"
    window = float(rule.get("window_seconds") or 3600)
    cap = int(rule.get("max") or 1)
    sp = _state_path()
    sp.parent.mkdir(parents=True, exist_ok=True)
    with open(sp, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.seek(0)
        try:
            state = json.loads(fh.read() or "{}")
        except ValueError:
            state = {}
        stamps = [t for t in state.get(topic, []) if now - t < window]
        over = len(stamps) >= cap
        if not over:
            stamps.append(now)
        state[topic] = stamps
        # prune topics with nothing recent so the file cannot grow forever
        state = {k: v for k, v in state.items() if any(now - t < 86400 for t in v)}
        fh.seek(0)
        fh.truncate()
        fh.write(json.dumps(state))
    return over


_FENCE_RE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_INLINE_RE = re.compile(r"`[^`\n]+`")


def _prose(text: str) -> str:
    """Text with fenced code blocks and inline code removed."""
    return _INLINE_RE.sub("", _FENCE_RE.sub("", text))


def _normalize_body(text: str) -> str:
    return " ".join(text.split())


def _dedupe_hit(rule: dict, channel, text: str, now: float) -> bool:
    """True if a byte-identical (whitespace-normalized) body was already sent
    to this channel inside the rule's window. cap/topic_pattern cannot express
    this (a topic is a regex capture, not a hash of the whole body), so it is
    its own layer sharing the cap state file."""
    digest = hashlib.sha256(f"{channel}\0{_normalize_body(text)}".encode("utf-8")).hexdigest()
    r = dict(rule)
    r["max"] = 1
    r["window_seconds"] = rule.get("window_seconds") or 600
    return _cap_hit(r, text, now, topic=f"dedupe:{rule.get('id') or 'dedupe'}:{digest}")


def _content_hit(rule: dict, text: str) -> bool:
    pat = rule.get("pattern")
    if not pat:
        return False
    scope = str(rule.get("scope") or "prose").lower()
    body = text.lstrip().split("\n", 1)[0] if scope == "title" else _prose(text)
    flags = re.IGNORECASE | (re.MULTILINE if rule.get("multiline") else 0)
    return bool(re.search(str(pat), body, flags))


def _audit(entry: dict) -> None:
    try:
        lp = _log_path()
        lp.parent.mkdir(parents=True, exist_ok=True)
        with open(lp, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except Exception:  # pragma: no cover - the audit log must not break a post
        pass


def check(site: str, channel_id, text, *, kind=None, origin=None,
          principal_asked: bool = False, now: float | None = None) -> Decision:
    """Judge one post. May raise; allow() is the fail-open wrapper."""
    now = time.time() if now is None else now
    body = text if isinstance(text, str) else str(text or "")
    kind = normalize_kind(kind)
    origin = normalize_origin(origin)
    site = str(site or "unknown")
    policy = load_policy()
    mode = "enforce" if str(policy.get("mode", "shadow")).strip().lower() == "enforce" else "shadow"

    through = policy.get("always_through") or {}
    if principal_asked or origin == "reply" or kind in ("reply", "outage"):
        return Decision(True, "always", "reply/outage/principal-asked", "", mode)
    if kind in _lower(through.get("kinds")) or origin in _lower(through.get("origins")):
        return Decision(True, "always", "always-through class", "", mode)
    for pat in _as_list(through.get("patterns")):
        if re.search(str(pat), body, re.IGNORECASE):
            return Decision(True, "always", f"always-through pattern {pat!r}", "", mode)

    ctx = dict(kind=kind, origin=origin, site=site, channel=channel_id, text=body)
    verdict = None
    for rule in _as_list(policy.get("never")):
        if isinstance(rule, dict) and _matches(rule, **ctx):
            verdict = ("never", rule)
            break
    if verdict is None:
        for rule in _as_list(policy.get("snooze")):
            if isinstance(rule, dict) and _matches(rule, **ctx) and now < _parse_until(rule.get("until")):
                verdict = ("snooze", rule)
                break
    if verdict is None:
        for rule in _as_list(policy.get("cap")):
            if isinstance(rule, dict) and _matches(rule, **ctx) and _cap_hit(rule, body, now):
                verdict = ("cap", rule)
                break
    if verdict is None:
        for rule in _as_list(policy.get("dedupe")):
            if isinstance(rule, dict) and _matches({k: v for k, v in rule.items() if k != "pattern"}, **ctx) \
                    and _dedupe_hit(rule, channel_id, body, now):
                verdict = ("dedupe", rule)
                break
    if verdict is None:
        for rule in _as_list(policy.get("content")):
            if isinstance(rule, dict) and _matches({k: v for k, v in rule.items() if k != "pattern"}, **ctx) \
                    and _content_hit(rule, body):
                verdict = ("content", rule)
                break
    if verdict is None:
        return Decision(True, "pass", "", "", mode)

    layer, rule = verdict
    rid = str(rule.get("id") or layer)
    reason = f"{layer}: {rule.get('reason') or rid}"
    # A rule may pin itself to shadow or enforce (`mode: shadow` / `mode: enforce`)
    # whatever the global mode is. A rule with no `mode` key keeps the global mode.
    rule_mode = str(rule.get("mode", "")).strip().lower()
    if rule_mode == "shadow":
        mode = "shadow"
    elif rule_mode == "enforce":
        mode = "enforce"
    action = "suppress" if mode == "enforce" else "shadow-suppress"
    _audit({
        "ts": datetime.fromtimestamp(now, timezone.utc).isoformat(),
        "action": action, "mode": mode, "rule": rid, "reason": reason,
        "site": site, "channel": str(channel_id), "kind": kind, "origin": origin,
        "chars": len(body), "text": body[:PREVIEW_CHARS],
    })
    return Decision(mode != "enforce", action, reason, rid, mode)


def allow(site: str, channel_id, text, *, kind=None, origin=None,
          principal_asked: bool = False) -> bool:
    """True = send the post. Fails open: any exception returns True."""
    try:
        return check(site, channel_id, text, kind=kind, origin=origin,
                     principal_asked=principal_asked).send
    except Exception as exc:
        _audit({
            "ts": datetime.now(timezone.utc).isoformat(), "action": "error",
            "error": f"{type(exc).__name__}: {exc}", "site": str(site),
            "channel": str(channel_id),
        })
        return True
