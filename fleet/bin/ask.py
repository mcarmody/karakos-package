#!/usr/bin/env python3
"""Non-blocking asks: post a question with options and a recommendation, end the turn,
wake the agent when an owner answers.

`ask_user` blocks the turn until a click. This is the other kind: the ask is a JSON
file under the ask state dir (data/asks/ by default), an embed with buttons (and 1-9
reactions as a fallback) in Discord, and a wake message when the first owner answers.

    ask.py post --spec FILE      post an ask, print its id
    ask.py poll [--message-id ID]  reactions and expiry (run every minute by the scheduler);
                                 with --message-id, one ask's step for that message (a reaction event)
    ask.py watch [--fast S] [--idle S]   poll in a loop (a service, instead of the per-minute poll)
    ask.py answer ID [INDEX] [USER] [--index N] [--by USER] [--via NAME] [--device ID]
                 [--signed-file PATH] [--interaction-id ID] [--kind option|text|dismiss]
                 [--text-file PATH]
                                 record an answer (the relay calls it for a button press);
                                 prints one outcome word: answered, already, closed, ignored, missing
    ask.py list [--all]          one line per pending ask; --all: every ask, with its status
    ask.py cancel ID [--note T | --note-file PATH|-]
    ask.py resolve ID (--note T | --note-file PATH|-)   close an ask that was settled elsewhere

Exit codes: 0 done, 1 error, 2 the spec was refused, 3 no pending ask (poll --message-id, answer missing).
Stdlib only. State: one JSON file per ask. Log: logs/ask.jsonl.
"""
import argparse
import fcntl
import json
import math
import re
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(os.path.abspath(__file__)).parent.parent / "lib"))
import ask_config  # noqa: E402
import paths  # noqa: E402
from discord_embeds import clip_embed  # noqa: E402

ROOT = paths.workspace_path()
# Set only by tests and checks that point the module at a scratch tree. None means
# the install's config decides (config/asks.json `state_dir`, default data/asks).
ASK_DIR = None
LOG = paths.logs() / "ask.jsonl"
API = "https://discord.com/api/v10"

MIN_OPTIONS, MAX_OPTIONS = 2, 9
DEFAULT_EXPIRES_S = 14 * 86400
POLL_MAX_PER_RUN = 25
POLL_LOCK_TIMEOUT_S = 10.0          # poll --message-id waits this long for the ask's lock
CONNECT_RETRY_SLEEP_S = 3.0
RATE_LIMIT_TRIES = 3
RETRY_AFTER_CAP_S = 10
SAFE_FILE_NAME = re.compile(r"[A-Za-z0-9._-]+")
BLUE, GREEN, GREY = 0x5865F2, 0x57F287, 0x95A5A6
NUMBER_EMOJI = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣",
                "6️⃣", "7️⃣", "8️⃣", "9️⃣"]
UI_MODES = ("buttons", "reactions", "both")
WAKE_TYPES = ("buzz", "poke")
# The emoji an option may use instead of its number: its field name and its reaction.
OPTION_EMOJIS = ("✅", "🚫")
URL_OPTION = re.compile(r"https://\S+")
# Statuses an ask can close with. `answered` is set by cmd_answer, not by close().
CLOSE_STATUSES = ("cancelled", "resolved", "expired", "dismissed")
ID_MINT_TRIES = 5
ANSWER_KINDS = ("option", "text", "dismiss")
# Visuals: up to 4 files attached to the post. Images (the first is the embed picture) and at most one pdf.
VISUAL_MAX = 4
VISUAL_IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif")
VISUAL_PDF_EXT = ".pdf"
VISUAL_TOTAL_MAX_BYTES = 9 * 1024 * 1024    # under the 10 MiB per-message upload limit
VISUAL_CAPTION_MAX = 100
VISUAL_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
               ".gif": "image/gif", ".pdf": "application/pdf"}
VISUAL_NAME_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


class AskError(Exception):
    pass


class SpecError(AskError):
    """The spec was refused. The CLI exits 2 for this, 1 for other errors."""


class AnswerRefused(AskError):
    """A signed answer was refused. The verify_answer hook raises it; the message is the reason."""


def ask_dir():
    if ASK_DIR is not None:
        return ASK_DIR
    return ask_config.ask_dir()


# ---- identity and config ---------------------------------------------------------

def _env(name):
    """The process env first, then `config/.env`. An agent's tool process only gets
    the variables its allowlist names, so the install's own settings (the owner id)
    would otherwise be invisible to `post`."""
    if os.environ.get(name):
        return os.environ[name]
    try:
        for line in paths.config_file(".env").read_text().splitlines():
            key, sep, val = line.partition("=")
            if sep and key.strip() == name:
                return val.strip().strip("'\"")
    except OSError:
        pass
    return ""


def owner_ids():
    """Who may answer: the owner_ids() hook when the install defines one, else the owner id
    and ASK_EXTRA_OWNER_IDS from the environment or config/.env."""
    hooked = ask_config.call("owner_ids")
    if hooked is not None:
        return {str(i) for i in hooked}
    ids = {_env("OWNER_DISCORD_ID")}
    ids.update(x.strip() for x in _env("ASK_EXTRA_OWNER_IDS").split(","))
    return {i for i in ids if i.isdigit() and int(i) > 0}


def bot_tokens(path):
    """Tokens to try for a REST path, best first. The hook's list when it returns one;
    otherwise a single token: DISCORD_BOT_TOKEN_PRIMARY, then DISCORD_BOT_TOKEN from the
    process env, then the same names from config/.env."""
    hooked = ask_config.call("bot_tokens", path)
    if isinstance(hooked, list):
        return hooked
    for name in ("DISCORD_BOT_TOKEN_PRIMARY", "DISCORD_BOT_TOKEN"):
        if os.environ.get(name):
            return [os.environ[name]]
    for name in ("DISCORD_BOT_TOKEN_PRIMARY", "DISCORD_BOT_TOKEN"):
        if _env(name):
            return [_env(name)]
    return []


def server_id():
    """The Discord server id from config/channels.json, or "" when it has none."""
    try:
        cfg = json.loads(paths.config_file("channels.json").read_text())
    except (OSError, ValueError):
        return ""
    sid = str(cfg.get("server_id") or "") if isinstance(cfg, dict) else ""
    return sid if sid.isdigit() else ""


def channel_id(name_or_id):
    if str(name_or_id).isdigit():
        return str(name_or_id)
    name = str(name_or_id).lstrip("#")
    hooked = ask_config.call("resolve_channel", name)
    if hooked:
        return str(hooked)
    try:
        cfg = json.loads(paths.config_file("channels.json").read_text())
    except (OSError, ValueError):
        cfg = {}
    entry = (cfg.get("channels") or {}).get(name)
    if entry and str(entry.get("id", "")).isdigit():
        return str(entry["id"])
    raise AskError(f"unknown channel {name_or_id!r}")


def channel_name_for(cid):
    """The channels.json name of a channel id, or "" when it is not listed."""
    try:
        cfg = json.loads(paths.config_file("channels.json").read_text())
    except (OSError, ValueError):
        return ""
    for name, entry in (cfg.get("channels") or {}).items():
        if isinstance(entry, dict) and str(entry.get("id", "")) == str(cid):
            return name
    return ""


def log(event, **kw):
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(json.dumps({"ts": time.time(), "event": event, **kw}) + "\n")
    except OSError:
        pass


# ---- state: one file per ask, locked, atomically replaced -------------------------

def _path(ask_id):
    if not ask_id or not all(c.isalnum() or c == "-" for c in ask_id):
        raise AskError("bad ask id")
    return ask_dir() / f"{ask_id}.json"


@contextmanager
def locked(ask_id):
    ask_dir().mkdir(parents=True, exist_ok=True)
    with open(ask_dir() / f"{ask_id}.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        yield


def _normalize(a):
    """An ask file from any package version, in the current vocabulary: `open` is
    `pending`; the older `created` and `expires` are `created_at` and `expires_at`."""
    if a.get("status") == "open":
        a["status"] = "pending"
    if "created_at" not in a and "created" in a:
        a["created_at"] = a["created"]
    if "expires_at" not in a and "expires" in a:
        a["expires_at"] = a["expires"]
    # HELCARAXE-E2 (household): the household ask.py before the swap stored no expires_at and expired an ask
    # 14 days after created_at. Its pending files still read that way, so derive the date the same way.
    if "expires_at" not in a and isinstance(a.get("created_at"), (int, float)):
        a["expires_at"] = a["created_at"] + DEFAULT_EXPIRES_S
    # The same files carry `channel` (the spec's name or id) and no `channel_name`; `list` printed `channel`.
    if "channel_name" not in a and a.get("channel") is not None:
        a["channel_name"] = str(a["channel"]).lstrip("#")
    return a


def load(ask_id):
    try:
        return _normalize(json.loads(_path(ask_id).read_text()))
    except (OSError, ValueError):
        raise AskError(f"no such ask {ask_id}")


def _stored_status(ask_id):
    """The status on disk, or None when the file is missing or unreadable."""
    try:
        return _normalize(json.loads(_path(ask_id).read_text())).get("status")
    except (AskError, OSError, ValueError, AttributeError):
        return None


def save(ask):
    prev = _stored_status(ask["id"])
    p = _path(ask["id"])
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(ask, indent=1))
    os.replace(tmp, p)
    if prev == "pending" and ask["status"] != "pending":
        try:
            ask_config.call("on_close", ask)
        except Exception as e:  # a hook never stops the save
            log("on_close-error", id=ask["id"], error=f"{type(e).__name__}: {e}")


def all_asks():
    out = []
    d = ask_dir()
    for p in sorted(d.glob("*.json")) if d.exists() else []:
        try:
            out.append(_normalize(json.loads(p.read_text())))
        except (OSError, ValueError):
            continue
    return out


# ---- spec ------------------------------------------------------------------------

def _as_option(o):
    """An option as a dict. A bare string is a label and nothing else."""
    return {"label": o} if isinstance(o, str) else o


def _every_option_acts(spec):
    opts = spec.get("options")
    return isinstance(opts, list) and bool(opts) and \
        all(isinstance(o, dict) and o.get("action") for o in opts)


def _answer_optional(spec):
    """True when the spec needs no on_answer: it is poll_only, or every option carries an action."""
    return spec.get("poll_only") is True or _every_option_acts(spec)


def require_answer_route(spec):
    """The CLI gate: an ask must say where its answer goes. Refused when it has no on_answer,
    is not poll_only, and does not give an action on every option. The post() API does not run this gate, so an ask posted
    through it may have no route at all."""
    if not isinstance(spec, dict):
        return                       # validate() refuses a non-object with its own message
    if spec.get("on_answer") or spec.get("poll_only") or _every_option_acts(spec):
        return
    raise SpecError("ask has no answer route: give on_answer, poll_only, or an action on every option")


def _argv_of(action):
    """The argv of a command: a bare list, or {"type": "command", "argv": [...]}. None for neither."""
    if isinstance(action, dict) and action.get("type") == "command":
        action = action.get("argv")
    return action if isinstance(action, list) else None


def _allowed_command(argv0, allowed):
    """True when argv0 is a relative path that, normalised, equals an allowed entry (both relative to the workspace root)."""
    if not argv0 or os.path.isabs(argv0):
        return False
    want = os.path.normpath(argv0)
    if want.split(os.sep)[0] == "..":
        return False
    return any(isinstance(a, str) and a and not os.path.isabs(a) and os.path.normpath(a) == want
               for a in allowed)


def _command_gap(action, where):
    """Why a command may not run, as one gap for the spec error, or None when it is allowed."""
    argv = _argv_of(action)
    if argv is None:
        return f"{where} must be a command"
    if not argv or not all(isinstance(x, str) and x for x in argv):
        return f"{where} must be a non-empty argv of strings"
    allowed = ask_config.load()["allowed_commands"]
    if _allowed_command(argv[0], allowed):
        return None
    return (f"{where}: argv[0] {argv[0]!r} is not in allowed_commands "
            f"{allowed or '(none configured: no command is accepted)'}")


def _option_gaps(n, o, emojis):
    """The gaps in option number n (1-based). `emojis` collects the emoji already used by this ask."""
    if not isinstance(o, dict):
        return [f"option {n} label"]
    gaps = []
    if not isinstance(o.get("label"), str) or not o["label"].strip():
        gaps.append(f"option {n} label")
    emoji = o.get("emoji")
    if emoji is not None:
        if emoji not in OPTION_EMOJIS:
            gaps.append(f"option {n} emoji must be one of {' '.join(OPTION_EMOJIS)}")
        elif emoji in emojis:
            gaps.append(f"option {n} emoji {emoji} is already used by another option")
        else:
            emojis.add(emoji)
    if o.get("url") is not None:
        if not isinstance(o["url"], str) or not URL_OPTION.fullmatch(o["url"]):
            gaps.append(f"option {n} url must start https:// with no spaces")
        if o.get("action") is not None:
            gaps.append(f"option {n} url takes no action")
    elif o.get("action") is not None:
        g = _command_gap(o["action"], f"option {n} action")
        if g:
            gaps.append(g)
    return gaps


def _kind_min_options(spec, gaps):
    """The fewest options the spec's kind allows. A kind is `edit-grant` or a name under
    config `kinds`; a config kind's `min_options` (1-9) replaces the default 2. Any other
    kind is a gap."""
    kind = spec.get("kind")
    if kind is None or kind == "edit-grant":
        return MIN_OPTIONS
    entry = ask_config.load()["kinds"].get(kind) if isinstance(kind, str) else None
    if not isinstance(entry, dict):
        gaps.append("kind must be edit-grant or a kind named in config/asks.json")
        return MIN_OPTIONS
    m = entry.get("min_options", MIN_OPTIONS)
    return m if isinstance(m, int) and not isinstance(m, bool) and 1 <= m <= MAX_OPTIONS else MIN_OPTIONS


def _names_ok(names):
    return isinstance(names, list) and all(isinstance(n, str) and n.strip() for n in names)


def validate(spec):
    """Refuse a spec that is not an ask. channel and title are immediate errors; every other
    gap is collected, so one SpecError names them all."""
    if not isinstance(spec, dict):
        raise SpecError("spec must be an object")
    for k in ("channel", "title"):
        if not isinstance(spec.get(k), str) or not spec[k].strip():
            raise SpecError(f"missing {k}")
    gaps = []
    if not isinstance(spec.get("problem"), str) or not spec["problem"].strip():
        gaps.append("problem")
    lo = _kind_min_options(spec, gaps)
    opts = spec.get("options")
    if not isinstance(opts, list) or not (lo <= len(opts) <= MAX_OPTIONS):
        gaps.append(f"options ({lo}-{MAX_OPTIONS} entries)")
        opts = opts if isinstance(opts, list) else []
    emojis = set()
    for n, o in enumerate(opts, 1):
        gaps += _option_gaps(n, _as_option(o), emojis)
    rec = spec.get("recommendation")
    if rec is None:
        if not str(spec.get("no_recommendation") or "").strip():
            gaps.append("no_recommendation (the reason, when recommendation is null)")
    elif isinstance(rec, bool) or not isinstance(rec, int) or not (0 <= rec < len(opts)):
        gaps.append("recommendation (an index into options)")
    if spec.get("footer") is not None and not isinstance(spec["footer"], str):
        gaps.append("footer must be text")
    if spec.get("ui") is not None and spec["ui"] not in UI_MODES:
        gaps.append("ui must be buttons, reactions or both")
    if spec.get("mention") is not None and not _names_ok(spec["mention"]):
        gaps.append("mention must be a list of principal names")
    route = spec.get("on_answer")
    if route is None:
        pass                    # a missing route is the CLI gate's refusal (require_answer_route)
    elif not isinstance(route, dict):
        gaps.append("on_answer")
    elif route.get("type") == "buzz" and route.get("shard"):
        pass
    elif route.get("type") == "poke" and route.get("agent"):
        pass
    elif route.get("type") == "command":
        g = _command_gap(route, "on_answer")
        if g:
            gaps.append(g)
    else:
        gaps.append('on_answer must be {"type":"buzz","shard":S}, {"type":"poke","agent":A} '
                    'or {"type":"command","argv":[...]}')
    exp = spec.get("expires_s", DEFAULT_EXPIRES_S)
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or exp <= 0:
        gaps.append("expires_s must be a positive number")
    if gaps:
        raise SpecError("ask spec rejected, missing/invalid: " + "; ".join(gaps))
    visuals_from_spec(spec)
    if spec.get("kind") == "edit-grant":
        _validate_grant(spec)


def visuals_from_spec(spec):
    """The spec's visuals, checked and resolved to [{src, kind, caption}], or None when it has none.
    A relative path is read from the workspace root. Raises SpecError for a refused visual."""
    raw = spec.get("visuals")
    if raw is None:
        return None
    if not isinstance(raw, list) or not (1 <= len(raw) <= VISUAL_MAX):
        raise SpecError("visuals must be a list of 1-4 entries")
    root = Path(os.path.realpath(ROOT))
    out, pdfs, total = [], 0, 0
    for i, v in enumerate(raw):
        if not (isinstance(v, dict) and isinstance(v.get("path"), str)):
            raise SpecError(f"visuals[{i}] needs a path")
        cap = v.get("caption")
        if cap is not None and (not isinstance(cap, str) or len(cap) > VISUAL_CAPTION_MAX):
            raise SpecError(f"visuals[{i}].caption must be text of at most {VISUAL_CAPTION_MAX} characters")
        ext = Path(v["path"]).suffix.lower()
        if ext == VISUAL_PDF_EXT:
            pdfs += 1
            if pdfs > 1:
                raise SpecError("visuals: at most one pdf")
            kind = "pdf"
        elif ext in VISUAL_IMAGE_EXT:
            kind = "image"
        else:
            raise SpecError(f"visuals[{i}]: png, jpg, jpeg, webp, gif or pdf only")
        path = Path(v["path"])
        if not path.is_absolute():
            path = ROOT / path
        real = Path(os.path.realpath(path))
        if not real.is_file():
            raise SpecError(f"visuals[{i}]: file not found")
        try:
            inside = real.relative_to(root)
        except ValueError:
            raise SpecError(f"visuals[{i}]: the file must be inside the workspace") from None
        if any(part in (".git", "secrets") for part in inside.parts) or real.name.startswith(".env"):
            raise SpecError(f"visuals[{i}]: that path is not allowed")
        total += real.stat().st_size
        if total > VISUAL_TOTAL_MAX_BYTES:
            raise SpecError("visuals: over 9 MiB in total")
        out.append({"src": str(real), "kind": kind, "caption": cap or ""})
    return out


def _validate_grant(spec):
    """An edit-grant ask is applied by the relay from its `grant` block, so the block
    must be well formed, name the asking agent, and match the text an owner reads: the
    question lists exactly the granted globs and ttl (bin/edit-grant.py builds it)."""
    g = spec.get("grant")
    if not isinstance(g, dict):
        raise SpecError("edit-grant ask needs a grant object")
    agent = os.environ.get("KARAKOS_AGENT", "")   # the id the gate matches
    if not isinstance(g.get("agent"), str) or not g["agent"] or g["agent"] != agent:
        raise SpecError("grant.agent must be the asking agent")
    globs = g.get("paths")
    if not isinstance(globs, list) or not globs or \
            not all(isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_.*?/\[\]-]+", x) for x in globs):
        raise SpecError("grant.paths must be a non-empty list of globs "
                        "(letters, digits, _ . * ? / [ ] - only)")
    ttl = g.get("ttl_min")
    if isinstance(ttl, bool) or not isinstance(ttl, int) or not (1 <= ttl <= 1440):
        raise SpecError("grant.ttl_min must be an integer from 1 to 1440")
    if f"protected paths: {', '.join(globs)}. " not in spec["problem"] \
            or not spec["problem"].endswith(f". Valid for {ttl} min after approval."):
        raise SpecError("the question must list exactly the granted globs and the ttl")


# ---- mentions, UI mode, hook-driven fields ---------------------------------------

def _mention_ids(spec):
    """Discord ids for the spec's `mention` names, in order. The resolve_principal hook maps a
    name to {"id", "display"}; with no hook, or for a name it does not know, the spec is refused."""
    ids = []
    for name in spec.get("mention") or []:
        hit = ask_config.call("resolve_principal", name)
        if not isinstance(hit, dict) or not str(hit.get("id") or "").isdigit():
            raise SpecError(f"unknown principal: {name}")
        ids.append(str(hit["id"]))
    return ids


def _mention_users(ask, principal_ids):
    """The user ids to ping: the owners when mention_owner is set (the owner_ids hook when it
    defines one), then the mentioned principals. Each id once."""
    owners = []
    if ask["mention_owner"]:
        hooked = ask_config.call("owner_ids")
        owners = sorted(str(i) for i in hooked) if hooked is not None else sorted(owner_ids())
    return list(dict.fromkeys(owners + principal_ids))


def _ui_for(spec):
    """The UI mode: the ui_for hook's answer, else the spec's `ui`, else config `default_ui`."""
    hooked = ask_config.call("ui_for", spec)
    if hooked in UI_MODES:
        return hooked
    if spec.get("ui") in UI_MODES:
        return spec["ui"]
    default = ask_config.load()["default_ui"]
    return default if default in UI_MODES else "both"


def _passthrough(spec, ask):
    """Copy each spec key the config lists in passthrough_keys onto the ask, unchanged. A key the
    ask already has is never overwritten, and a key not listed is dropped."""
    for key in ask_config.load()["passthrough_keys"]:
        if isinstance(key, str) and key in spec and key not in ask:
            ask[key] = spec[key]


# ---- rendering -------------------------------------------------------------------

def _has_buttons(ask):
    return (ask.get("ui") or "both") in ("buttons", "both")


def _has_reactions(ask):
    return (ask.get("ui") or "both") in ("reactions", "both")


def _emoji(ask, i):
    """Option i's emoji: the one the option gave, else its number."""
    chosen = ask["options"][i].get("emoji")
    if chosen:
        return chosen
    return NUMBER_EMOJI[i] if i < len(NUMBER_EMOJI) else f"{i + 1}."


def _reactable(ask):
    """The indexes of the options that get a reaction: every option but the link buttons."""
    return [i for i, o in enumerate(ask["options"]) if not o.get("url")]


def _store_visuals(ask_id, visuals):
    """Copy each visual to <ask dir>/<ask id>/visual-<n><ext> (mode 0o640). Returns the stored metadata:
    no source path, so the ask file survives its source moving. Two sources with one basename get a
    numeric prefix on the second."""
    d = ask_dir() / ask_id
    d.mkdir(parents=True, exist_ok=True)
    stored, used = [], set()
    for n, v in enumerate(visuals):
        src = Path(v["src"])
        ext = src.suffix.lower()
        base = VISUAL_NAME_UNSAFE.sub("_", src.name)
        name, k = base, 1
        while name in used:
            name, k = f"{k}-{base}", k + 1
        used.add(name)
        dst = d / f"visual-{n}{ext}"
        shutil.copyfile(src, dst)
        os.chmod(dst, 0o640)
        stored.append({"n": n, "kind": v["kind"], "name": name, "mime": VISUAL_MIME[ext],
                       "bytes": dst.stat().st_size, "caption": v["caption"],
                       "stored": f"{ask_id}/{dst.name}"})
    return stored


def _open_embed(ask):
    """The embed of a pending ask: one field per option, the recommendation marked."""
    fields = []
    for i, o in enumerate(ask["options"]):
        name = f"{_emoji(ask, i)} {o['label']}" + (" (recommended)" if ask.get("recommendation") == i else "")
        fields.append({"name": name, "value": o.get("rationale") or "​"})
    if ask.get("recommendation") is None and ask.get("no_recommendation"):
        fields.append({"name": "No recommendation", "value": ask["no_recommendation"]})
    if ask.get("footer"):
        footer = ask["footer"]
    elif ask.get("ui") == "reactions":
        footer = f"React to answer · ask {ask['id']}"
    else:
        footer = f"Press a button to answer · ask {ask['id']}"
    embed = {"title": ask["title"], "description": ask["problem"],
             "color": BLUE, "fields": fields, "footer": {"text": footer}}
    image = next((v for v in ask.get("visuals") or [] if v["kind"] == "image"), None)
    if image:   # the first image is the embed picture; the file rides on the same message
        embed["image"] = {"url": "attachment://" + image["name"]}
    return clip_embed(embed)


def _closed(ask):
    """(colour, field name, field value, footer text) for an ask that is no longer pending."""
    s, i = ask["status"], ask["id"]
    if s == "answered":
        ans = ask["answer"]
        if ans.get("kind") == "text":          # a text answer has no option: its first 200 characters
            return GREEN, "Answered", f"Answered in the app: {ans['text'][:200]}", f"Answered · ask {i}"
        at = ask.get("answered_at")
        when = f" <t:{int(at)}:R>" if at else ""
        who = ans["by"] if "by_id" in ans else f"<@{ans['by']}>"   # records from before `by_id`
        return (GREEN, "Answered", f"{ans['label']} by {who}{when}",
                f"Answered · ask {i}")
    if s == "resolved":
        return GREEN, "Resolved", ask.get("note") or "Resolved.", f"Resolved · ask {i}"
    if s == "cancelled":
        return GREY, "Cancelled", ask.get("note") or "Withdrawn; no answer needed.", f"Cancelled · ask {i}"
    if s == "expired":
        # rounded up; the 6 places keep float noise in expires_at from adding a day
        days = math.ceil(round((ask.get("expires_at", 0) - ask.get("created_at", 0)) / 86400, 6))
        return GREY, "Expired", f"No answer in {max(0, days)} days.", f"Expired · ask {i}"
    return GREY, "Dismissed", "Dismissed in the app", f"Dismissed · ask {i}"


def _state_embed(ask, colour, field, value, footer):
    """The stored open-state embed, recoloured, with the closing field and footer."""
    base = ask.get("embed") or _open_embed(ask)
    fields = [f for f in base.get("fields", []) if f.get("name") != "Answered"]
    fields.append({"name": field, "value": value})
    return clip_embed({**base, "color": colour, "fields": fields, "footer": {"text": footer}})


def build_embed(ask):
    """The embed for the ask's current state: the open form while pending, else the closed form."""
    if ask["status"] == "pending":
        return _open_embed(ask)
    return _state_embed(ask, *_closed(ask))


def _button(ask, prefix, i, o):
    """A link button for a url option (style 5, never an answer), else an answer button:
    primary for the recommended option, secondary for the rest, numbered."""
    if o.get("url"):
        return {"type": 2, "style": 5, "label": o["label"][:80], "url": o["url"]}
    style = 1 if ask.get("recommendation") == i else 2
    return {"type": 2, "style": style, "label": f"{i + 1}. {o['label']}"[:80],
            "custom_id": f"{prefix}:{ask['id']}:{i}"}


def components(ask):
    if ask["status"] != "pending" or not _has_buttons(ask):
        return []
    prefix = ask_config.load()["custom_id_prefix"]
    btns = [_button(ask, prefix, i, o) for i, o in enumerate(ask["options"])]
    return [{"type": 1, "components": btns[i:i + 5]} for i in range(0, len(btns), 5)]


# ---- Discord REST ----------------------------------------------------------------

def _retry_after(body):
    """Seconds to wait after a 429: its retry_after, from 0 to RETRY_AFTER_CAP_S (1 when absent)."""
    try:
        wait = float((body or {}).get("retry_after", 1))
    except (TypeError, ValueError, AttributeError):
        wait = 1.0
    return min(max(wait, 0.0), RETRY_AFTER_CAP_S)


def _send_once(method, path, data, ctype, token):
    """One request with one token -> (status, json). A connection-phase failure (URLError)
    is retried once: the request never reached Discord, so the retry cannot double-post.
    A read-phase failure (a timeout, a reset) is not retried: the request may have landed."""
    for attempt in (0, 1):
        req = urllib.request.Request(API + path, method=method, data=data)
        req.add_header("Authorization", f"Bot {token}")
        req.add_header("User-Agent", "karakos-ask (local, 1)")
        if ctype:
            req.add_header("Content-Type", ctype)
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status, json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            try:
                parsed = json.loads(e.read().decode() or "{}")
            except (ValueError, OSError):
                parsed = {}
            return e.code, parsed
        except urllib.error.URLError as e:
            if attempt == 0:
                time.sleep(CONNECT_RETRY_SLEEP_S)
                continue
            return 0, {"error": str(e)}
        except OSError as e:
            # A read-phase failure (TimeoutError, reset): no retry. Callers treat status 0 as a failed call.
            return 0, {"error": str(e)}
    return 0, {}


def _send(method, path, data, ctype):
    """The shared REST path: -> (status, json). Up to RATE_LIMIT_TRIES tries on a 429, sleeping
    retry_after (capped). A PATCH that 403s moves to the next token from bot_tokens(path)."""
    tokens = bot_tokens(path)
    if not tokens:
        raise AskError("no Discord bot token in the environment")
    for attempt in range(RATE_LIMIT_TRIES):
        for n, token in enumerate(tokens):
            status, parsed = _send_once(method, path, data, ctype, token)
            # Only the author of a message can PATCH it, so a 403 may just mean the wrong bot.
            if status == 403 and method == "PATCH" and n + 1 < len(tokens):
                continue
            break
        if status != 429 or attempt == RATE_LIMIT_TRIES - 1:
            return status, parsed
        time.sleep(_retry_after(parsed))
    return status, parsed


def discord(method, path, body=None):
    """One REST call, JSON body when given. Returns (status, json). A 429 is retried (see _send).
    Any other network failure returns (0, {"error": ...}) without a retry, as callers expect."""
    data = json.dumps(body).encode() if body is not None else None
    return _send(method, path, data, "application/json" if body is not None else None)


def _multipart_body(payload, files):
    """multipart/form-data: part payload_json, then files[i] per file ({name, mime, data}).
    The boundary is a fresh uuid4 hex. File names are limited to [A-Za-z0-9._-]."""
    boundary = uuid.uuid4().hex
    parts = [(f'--{boundary}\r\nContent-Disposition: form-data; name="payload_json"\r\n'
              f'Content-Type: application/json\r\n\r\n').encode() + json.dumps(payload).encode() + b"\r\n"]
    for i, f in enumerate(files):
        if not SAFE_FILE_NAME.fullmatch(f["name"]):
            raise AskError(f"file name not allowed: {f['name']!r}")
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="files[{i}]"; '
                      f'filename="{f["name"]}"\r\nContent-Type: {f["mime"]}\r\n\r\n').encode()
                     + f["data"] + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def discord_multipart(method, path, payload, files):
    """A REST call with attachments (multipart/form-data). Same retries as discord(). -> (status, json)."""
    data, ctype = _multipart_body(payload, files)
    return _send(method, path, data, ctype)


def discord_url(ask):
    """The message link for a posted ask, or "" when config/channels.json has no server_id."""
    sid = server_id()
    if not sid:
        return ""
    return f"https://discord.com/channels/{sid}/{ask['channel_id']}/{ask['message_id']}"


def render(ask):
    """Edit the posted message to match the ask's state (the closed form once it is closed)."""
    if not ask.get("message_id"):
        return
    discord("PATCH", f"/channels/{ask['channel_id']}/messages/{ask['message_id']}",
            {"embeds": [build_embed(ask)], "components": components(ask)})


def edit_open(ask):
    """PATCH the stored open-state embed, and the buttons when the ask has them.
    Returns True when Discord accepted the edit."""
    if not ask.get("message_id"):
        return False
    body = {"embeds": [ask.get("embed") or _open_embed(ask)]}
    if _has_buttons(ask):
        body["components"] = components(ask)
    status, _ = discord("PATCH", f"/channels/{ask['channel_id']}/messages/{ask['message_id']}", body)
    return status == 200


# ---- wake ------------------------------------------------------------------------

def wake(ask, route=None, text=None):
    """Deliver an answer to a buzz or poke route: hive buzz first, poke.sh when the buzz is refused.
    `route` defaults to on_answer. `text` is a text answer's words; it replaces the option label.
    Returns True when the wake was delivered."""
    route = route if route is not None else ask.get("on_answer")
    if not route:
        return True
    label = ask["answer"]["label"] if text is None else text
    msg = f"ask {ask['id']} answered: {label}"
    if route["type"] == "buzz":
        sender = ask.get("asked_by") or ""
        url = os.environ.get("AGENT_SERVER_URL") or \
            f"http://localhost:{os.environ.get('AGENT_SERVER_PORT', '18791')}"
        req = urllib.request.Request(url + "/hive/buzz", method="POST", data=json.dumps(
            {"from": sender, "to": route["shard"], "message": msg}).encode())
        req.add_header("Authorization", f"Bearer {os.environ.get('AGENT_SERVER_TOKEN', '')}")
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                if r.status == 202:
                    return True
        except (urllib.error.URLError, OSError):
            pass
        agent = route["shard"]          # buzz refused (self-call, unknown caller): poke instead
    else:
        agent = route["agent"]
    r = subprocess.run([str(ROOT / "bin" / "poke.sh"), "--agent", agent, "--source", "ask",
                        "--reply-channel", str(ask.get("channel_name") or "general"), msg],
                       capture_output=True, text=True, timeout=60)
    return r.returncode == 0


# ---- actions ---------------------------------------------------------------------

def _option_at(ask, index):
    opts = ask.get("options") or []
    return opts[index] if index is not None and 0 <= index < len(opts) else None


def _text_route():
    """config text_answer_route when it is a usable buzz or poke route, else None."""
    r = ask_config.load()["text_answer_route"]
    if not isinstance(r, dict):
        return None
    if r.get("type") == "buzz" and isinstance(r.get("shard"), str) and r["shard"]:
        return r
    if r.get("type") == "poke" and isinstance(r.get("agent"), str) and r["agent"]:
        return r
    return None


def _run_command(ask, index, action):
    """Run a command action. {label} and {index} are substituted (a text answer: "" and -1).
    The allowlist is checked again now: the state file may have been edited since the post."""
    opt = _option_at(ask, index)
    label = opt["label"] if opt is not None else ""
    idx = -1 if index is None else index
    argv = [a.replace("{label}", label).replace("{index}", str(idx)) for a in (_argv_of(action) or [])]
    allowed = ask_config.load()["allowed_commands"]
    if not argv or not _allowed_command(argv[0], allowed):
        return {"type": "command", "exit": None,
                "error": f"{argv[0] if argv else '(empty argv)'!r} is not allowlisted; nothing ran"}
    try:
        r = subprocess.run([str(ROOT / argv[0]), *argv[1:]], capture_output=True, text=True,
                           timeout=120, cwd=str(ROOT))
    except (OSError, subprocess.SubprocessError) as e:     # never retried
        return {"type": "command", "exit": None, "error": f"{type(e).__name__}: {e}"}
    return {"type": "command", "exit": r.returncode, "out": r.stdout, "err": r.stderr}


def _card_hook(ask, name, text=None):
    """Run the argv that the ask's kind configures as `name` (on_dismiss or on_text), or None when
    the kind has none. {ask_id} and {text_file} are substituted; the text goes to a private temp
    file, deleted afterwards. argv[0] is checked against allowed_commands again, as for an option
    action. A failure is logged and returned, never raised: it cannot undo the recorded answer."""
    kind = ask.get("kind")
    entry = ask_config.load()["kinds"].get(kind) if isinstance(kind, str) else None
    argv = entry.get(name) if isinstance(entry, dict) else None
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
        return None
    tmp = None
    try:
        if text is not None:
            fd, tmp = tempfile.mkstemp(suffix=".txt")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
        argv = [a.replace("{ask_id}", ask["id"]).replace("{text_file}", tmp or "") for a in argv]
        if not _allowed_command(argv[0], ask_config.load()["allowed_commands"]):
            res = {"type": "command", "exit": None,
                   "error": f"{argv[0]!r} is not allowlisted; nothing ran"}
        else:
            try:
                r = subprocess.run([str(ROOT / argv[0]), *argv[1:]], capture_output=True, text=True,
                                   timeout=120, cwd=str(ROOT))
                res = {"type": "command", "exit": r.returncode, "out": r.stdout, "err": r.stderr}
            except (OSError, subprocess.SubprocessError) as e:     # never retried
                res = {"type": "command", "exit": None, "error": f"{type(e).__name__}: {e}"}
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    if res.get("exit") != 0:
        log("card-hook-failed", id=ask["id"], hook=name, exit=res.get("exit"), error=res.get("error", ""))
    return res


def _wake_route(ask, route, index, text, text_route):
    """Deliver through a buzz or poke route: the deliver hook when it returns a dict, else wake()."""
    rtype = route.get("type")
    if rtype not in ("buzz", "poke"):
        return {"type": None, "exit": None, "error": f"{rtype!r} is not a wake route"}
    try:
        hooked = ask_config.call("deliver", ask, route, index, text)
    except Exception as e:  # the hook is install code: a raise is a failed wake, retried by poll
        log("deliver-error", id=ask["id"], error=f"{type(e).__name__}: {e}")
        return {"type": rtype, "exit": None, "error": f"deliver hook raised: {type(e).__name__}"}
    if isinstance(hooked, dict):
        return hooked
    try:
        ok = wake(ask, route, text) if (text_route or text is not None) else wake(ask)
    except (OSError, subprocess.SubprocessError) as e:
        return {"type": rtype, "exit": None, "error": f"{type(e).__name__}: {e}"}
    if ok:
        return {"type": rtype, "exit": 0, "out": "", "err": ""}
    return {"type": rtype, "exit": None, "error": "wake not delivered"}


def run_action(ask, index, text):
    """Run what an answer triggers and return its result, stored as ask["action_result"].

    The action is the chosen option's command, else on_answer. A text answer (index None) uses
    on_answer only. A command on_answer never runs for a text answer: it goes to config
    text_answer_route, or nothing runs when none is configured."""
    opt = _option_at(ask, index)
    route = opt.get("action") if opt is not None else None
    if route is None:
        route = ask.get("on_answer")
    if not route:
        return {"type": None, "exit": None}
    text_route = False
    if route.get("type") == "command":
        if index is not None:
            return _run_command(ask, index, route)
        route, text_route = _text_route(), True
        if route is None:
            return {"type": None, "exit": None}
    return _wake_route(ask, route, index, text, text_route)


# ---- commands --------------------------------------------------------------------

def _stored_option(o, ask_id):
    """An option as stored: label and rationale, plus each optional field that was given.
    A url's `{ask_id}` is filled in now the id exists; an action is kept as a command."""
    out = {"label": o["label"], "rationale": o.get("rationale", "")}
    if o.get("emoji") is not None:
        out["emoji"] = o["emoji"]
    if o.get("url") is not None:
        out["url"] = o["url"].replace("{ask_id}", ask_id)
    if o.get("action") is not None:
        out["action"] = {"type": "command", "argv": _argv_of(o["action"])}
    return out


def _mint_id():
    """A new ask id: "ask-" and `id_hex_len` random hex digits. A clash with an existing ask
    file mints again, at most ID_MINT_TRIES times."""
    try:
        hex_len = ask_config.id_hex_len()
    except ValueError as e:
        raise AskError(str(e))
    for _ in range(ID_MINT_TRIES):
        ask_id = "ask-" + uuid.uuid4().hex[:hex_len]
        if not _path(ask_id).exists():
            return ask_id
    raise AskError("could not mint a unique id")


def post(spec):
    """Validate, post and store an ask. Returns the stored ask; its `id` is the handle."""
    # prepare_spec runs first: a dict it returns replaces the spec (channel and keys may change).
    prepared = ask_config.call("prepare_spec", dict(spec)) if isinstance(spec, dict) else None
    spec = dict(prepared) if isinstance(prepared, dict) else dict(spec)
    validate(spec)
    visuals = visuals_from_spec(spec)
    cid = channel_id(spec["channel"])
    mention_ids = _mention_ids(spec)
    ask_id = _mint_id()
    now = time.time()
    rec = spec.get("recommendation")
    ask = {"id": ask_id, "status": "pending", "created_at": now,
           "expires_at": now + float(spec.get("expires_s", DEFAULT_EXPIRES_S)),
           "answered_at": None, "ui": _ui_for(spec),
           "channel_id": cid, "channel_name": (str(spec["channel"]).lstrip("#") if not str(spec["channel"]).isdigit()
                            else channel_name_for(cid)),
           "title": spec["title"], "problem": spec["problem"],
           "options": [_stored_option(_as_option(o), ask_id) for o in spec["options"]],
           "recommendation": rec,
           "no_recommendation": "" if rec is not None else spec.get("no_recommendation", ""),
           "footer": spec.get("footer") or "",
           "poll_only": bool(spec.get("poll_only")),
           "mention_owner": bool(spec.get("mention_owner")),
           "on_answer": spec.get("on_answer"),
           "asked_by": os.environ.get("KARAKOS_SHARD") or os.environ.get("KARAKOS_AGENT", ""),
           "message_id": None, "answer": None, "wake": "pending",
           "note": None, "action_result": None}
    if spec.get("kind") is not None:
        ask["kind"] = spec["kind"]
        if spec["kind"] == "edit-grant":
            ask["grant"] = spec["grant"]
    if visuals:
        ask["visuals"] = _store_visuals(ask_id, visuals)   # before the embed: it names the image
    ask_config.call("validate_spec", spec, ask)
    _passthrough(spec, ask)
    ask_config.call("on_posting", ask)          # the id exists; may raise, and may add fields
    ask["embed"] = _open_embed(ask)
    decorated = ask_config.call("decorate_embed", ask, ask["embed"])
    if decorated is not None:
        ask["embed"] = decorated
    users = _mention_users(ask, mention_ids)
    body = {"embeds": [ask["embed"]], "components": components(ask),
            "content": " ".join(f"<@{u}>" for u in users), "allowed_mentions": {"users": users}}
    if ask.get("visuals"):   # the stored copies go up with the post
        body["attachments"] = [{"id": i, "filename": v["name"]} for i, v in enumerate(ask["visuals"])]
        files = [{"name": v["name"], "mime": v["mime"], "data": (ask_dir() / v["stored"]).read_bytes()}
                 for v in ask["visuals"]]
        status, data = discord_multipart("POST", f"/channels/{cid}/messages", body, files)
    else:
        status, data = discord("POST", f"/channels/{cid}/messages", body)
    if status != 200 or "id" not in data:
        detail = (data.get("error") or data.get("message") or "") if isinstance(data, dict) else ""
        raise AskError(f"Discord refused the post ({status})" + (f": {str(detail)[:200]}" if detail else ""))
    ask["message_id"] = data["id"]
    if _has_reactions(ask):
        for i in _reactable(ask):
            discord("PUT", f"/channels/{cid}/messages/{data['id']}/reactions/"
                           f"{urllib.parse.quote(_emoji(ask, i))}/@me")
            time.sleep(0.3)
    with locked(ask_id):
        save(ask)
    log("post", id=ask_id)
    return ask


def read_spec(spec_file):
    try:
        return json.loads(Path(spec_file).read_text())
    except ValueError as e:
        raise SpecError(f"spec is not JSON: {e}")
    except OSError as e:
        raise AskError(f"cannot read spec {spec_file}: {e}")


def _post_file(spec_file):
    """The CLI post: read the spec, pass the answer-route gate, then post it."""
    spec = read_spec(spec_file)
    require_answer_route(spec)
    return post(spec)


def cmd_post(spec_file):
    return _post_file(spec_file)["id"]


def _by_name(user_id):
    """The name an answer is credited to: the display_name hook's, else a mention."""
    try:
        name = ask_config.call("display_name", str(user_id))
    except Exception as e:  # the hook is install code: a raise falls back to the mention
        log("display-name-error", error=f"{type(e).__name__}: {e}")
        name = None
    return str(name) if name else f"<@{user_id}>"


def _ignored(msg):
    print(f"ask: {msg}", file=sys.stderr)
    return "ignored"


def _signed_refused(reason):
    print(f"ask: signed answer refused: {reason}", file=sys.stderr)
    return "ignored"


def cmd_answer(ask_id, index, user_id, via="button", interaction_id=None, device=None,
               signed=None, now=None, kind="option", text=None):
    """Record an answer. Returns the outcome word: answered, already, closed, ignored or missing.

    `via` "button" and "reaction" are the built-in answers. Any other via is a signed answer:
    it needs `device` and `signed`, and the verify_answer hook must accept it. An "option"
    answer takes an index. A "text" answer and a "dismiss" answer are signed only and take no
    index; the words of a text answer are in the signed payload, and `text` (a --text-file's
    content), when given, must equal them. The may_answer hook is asked for every kind first.
    A dismissed or text-answered ask is recorded here and its actions run after the lock.
    """
    now = time.time() if now is None else now
    user_id = str(user_id or "")
    if user_id not in owner_ids():
        log("answer-refused", id=ask_id, by_id=user_id)
        return "ignored"
    try:
        exists = _path(ask_id).exists()
    except AskError:
        return "missing"
    if not exists:
        return "missing"
    with locked(ask_id):
        try:
            ask = load(ask_id)
        except AskError:                # removed since the check above
            return "missing"
        if not _may_answer(ask, user_id):
            log("answer-refused", id=ask_id, by_id=user_id, reason="not a target")
            return _ignored("not a target")
        if ask["status"] == "answered":
            return "already"
        if ask["status"] != "pending" or time.time() > ask["expires_at"]:
            return "closed"
        if kind not in ("option", "text", "dismiss"):
            return _ignored(f"unknown answer kind {kind}")
        signed_via = via not in ("button", "reaction")
        if not signed_via and (device is not None or signed is not None):
            return _ignored(f"--device and --signed-file are only for a signed answer, not {via}")
        if kind == "option":
            if via == "button" and not _has_buttons(ask):
                return _ignored("this ask has no buttons")
            if via == "reaction" and not _has_reactions(ask):
                return _ignored("this ask has no reactions")
            if index is None or not (0 <= index < len(ask["options"])):
                return "ignored"
            if ask["options"][index].get("url"):
                return "ignored"            # a link button is not an answer
        elif not signed_via or index is not None:
            return _ignored(f"a {kind} answer must be signed and take no index")
        if text is not None and kind != "text":
            return _ignored(f"--text-file is only for a text answer, not {kind}")
        if signed_via:
            if device is None or not isinstance(signed, dict):
                return _signed_refused("needs --device and a signed payload")
            if str(signed.get("device_id")) != str(device):
                return _signed_refused("device does not match the signed payload")
            if kind != "option" and signed.get("kind") != kind:
                return _signed_refused(f"signed payload is not a {kind} answer")
            verify = ask_config.hook("verify_answer")
            if verify is None:
                return _signed_refused(f"no verify_answer hook for via {via}")
            try:
                verify(via, ask, index, user_id, signed, now)
            except Exception as e:      # the hook is install code: any failure refuses, fail closed
                # A hooks file loads this module under its own name, so its AnswerRefused is not
                # the class above: a refusal is matched by name too, and keeps its reason.
                if isinstance(e, AnswerRefused) or type(e).__name__ == "AnswerRefused":
                    return _signed_refused(str(e))
                log("verify-error", id=ask_id, error=f"{type(e).__name__}: {e}")
                return _signed_refused(f"verify_answer raised {type(e).__name__}")
        if kind == "text":
            words = signed.get("text")
            if not isinstance(words, str) or not words.strip():
                return _signed_refused("text answer has no words")
            if text is not None and text != words:
                return _signed_refused("text file does not match the signed text")
            ask["status"], ask["answered_at"] = "answered", now
            ask["answer"] = {"index": None, "label": None, "text": words, "kind": "text",
                             "by": _by_name(user_id), "by_id": user_id, "via": via,
                             "device": str(device), "device_id": str(device), "signed": signed}
        elif kind == "dismiss":
            by = _by_name(user_id)
            ask.pop("answer", None)            # a dismissal has no answer key: no gate reads it as one
            ask.update(status="dismissed", dismissed_at=now, note=f"dismissed from the app by {by}",
                       dismissal={"by": by, "by_id": user_id, "via": via,
                                  "device_id": str(device), "signed": signed})
        else:
            answer = {"index": index, "label": ask["options"][index]["label"],
                      "by": _by_name(user_id), "by_id": user_id, "via": via}
            if interaction_id is not None:
                answer["interaction_id"] = str(interaction_id)
            if signed_via:
                answer["device_id"], answer["signed"] = str(device), signed
            ask["status"], ask["answer"] = "answered", answer
            ask["answered_at"] = time.time()
        save(ask)                      # state first: a failed wake must not allow a second answer
    log("dismissed" if kind == "dismiss" else "answered", id=ask_id, index=index, via=via, kind=kind)
    if kind == "dismiss":
        finish_dismissal(ask_id)
    else:
        finish_answer(ask_id)
    return "answered"


def _wake_status(result):
    """Only a buzz or poke wake can fail and be retried; a command runs once, whatever it returned."""
    return "wake_failed" if result.get("type") in WAKE_TYPES and result.get("exit") != 0 else "sent"


def _wake_retry_due(a):
    """A failed buzz or poke wake is retried. An ask failed before action_result existed has none,
    so its on_answer route decides."""
    if a["status"] != "answered" or a.get("wake") != "wake_failed":
        return False
    result = a.get("action_result")
    rtype = result.get("type") if result else (a.get("on_answer") or {}).get("type")
    return rtype in WAKE_TYPES


def finish_answer(ask_id):
    with locked(ask_id):
        ask = load(ask_id)
        if ask["status"] != "answered" or ask.get("wake") == "sent":
            return
        answer = ask["answer"]
        # A text answer runs its kind's on_text when config gives one, instead of on_answer.
        result = _card_hook(ask, "on_text", answer["text"]) if answer.get("kind") == "text" else None
        if result is None:
            result = run_action(ask, answer["index"], answer.get("text"))
        ask["action_result"] = result
        ask["wake"] = _wake_status(result)
        save(ask)                      # the result is stored before the embed edit
    render(ask)
    log("wake", id=ask_id, ok=ask["wake"] == "sent")


def finish_dismissal(ask_id):
    """A dismissed ask runs its kind's on_dismiss, when config gives one, then its embed is closed."""
    with locked(ask_id):
        ask = load(ask_id)
        if ask["status"] != "dismissed":
            return
        result = _card_hook(ask, "on_dismiss")
        if result is not None:
            ask["action_result"] = result
            save(ask)
    render(ask)


def close(ask_id, status, note, edit=True):
    """Close a pending ask. `edit` False skips the embed edit: a message that is gone takes none."""
    if status not in CLOSE_STATUSES:
        raise AskError(f"cannot close an ask as {status}")
    note = (note or "").strip()
    if status == "resolved" and not note:
        raise AskError("--note-file is empty; resolve needs a note")
    with locked(ask_id):
        try:
            ask = load(ask_id)
        except AskError:
            raise AskError(f"no such ask: {ask_id}")
        if ask["status"] != "pending":
            raise AskError(f"{ask_id} is {ask['status']}, not pending")
        ask["status"], ask["note"] = status, note
        if status in ("cancelled", "resolved"):
            ask[f"{status}_at"] = time.time()
        if status == "resolved":
            ask.pop("answer", None)          # a resolve is never an answer: no key, as a dismissal
        save(ask)
    if edit:
        render(ask)
    log(status, id=ask_id)
    if status == "resolved":
        try:
            ask_config.call("on_resolved", ask, note)
        except Exception as e:  # a hook never undoes the resolve
            log("on_resolved-error", id=ask_id, error=f"{type(e).__name__}: {e}")


def cmd_watch(fast: float = 3.0, idle: float = 15.0, max_loops: int | None = None) -> None:
    """Poll in a loop: fast while an ask is pending or a wake needs a retry, idle otherwise.
    `max_loops` (None = forever) exists so tests can stop the loop."""
    loops = 0
    while max_loops is None or loops < max_loops:
        loops += 1
        try:
            busy = any(a["status"] == "pending" or _wake_retry_due(a) for a in all_asks())
            if busy:
                cmd_poll()
                time.sleep(fast)
            else:
                time.sleep(idle)
        except Exception as e:
            log("watch-error", error=f"{type(e).__name__}: {e}")
            time.sleep(idle)


class MessageGone(Exception):
    """Discord answered 404 for the ask's message: the ask closes as expired."""


def _may_answer(ask, user_id):
    """The may_answer hook: False keeps this owner's reaction from answering the ask. No hook,
    or a hook that returns None, leaves every owner able to answer."""
    return ask_config.call("may_answer", ask, str(user_id), default=True) is not False


def _reads_reactions(ask):
    """Only a pending ask with a posted message is read, and never a buttons ask."""
    return bool(ask.get("message_id")) and _has_reactions(ask)


def _owner_reaction(ask):
    """(option index, user id) of the lowest option an owner reacted to, or None.

    One message GET. Reaction users are fetched only for an option that someone besides the
    bot's own seed reacted to, so a bot-only option makes no users call. Bots, non-owners,
    reactors that may_answer refuses and link options are skipped. A 404 raises MessageGone; any
    other failed read raises AskError, which poll() counts as an error with the ask still pending."""
    base = f"/channels/{ask['channel_id']}/messages/{ask['message_id']}"
    status, msg = discord("GET", base)
    if status == 404:
        raise MessageGone()
    if status != 200 or not isinstance(msg, dict):
        raise AskError(f"discord message read failed: {status}")
    touched = set()
    for r in msg.get("reactions") or []:
        count = r.get("count", 0)
        if count > 1 or (count >= 1 and not r.get("me")):
            touched.add((r.get("emoji") or {}).get("name"))
    owners = owner_ids()
    for i, o in enumerate(ask["options"]):
        if o.get("url") or _emoji(ask, i) not in touched:
            continue
        status, users = discord("GET", f"{base}/reactions/{urllib.parse.quote(_emoji(ask, i))}?limit=100")
        if status == 404:
            raise MessageGone()
        if status != 200 or not isinstance(users, list):
            raise AskError(f"discord reaction read failed: {status} (option {i + 1})")
        for u in users:
            uid = str(u.get("id"))
            if u.get("bot") or uid not in owners or not _may_answer(ask, uid):
                continue
            return i, uid
    return None


def _poll_one(ask, now):
    """One poll step for a pending ask: expire it when overdue, else read its owner reactions and
    answer through cmd_answer. Returns "expired", "answered" or "pending"."""
    if now > ask["expires_at"]:
        close(ask["id"], "expired", "No answer before the ask expired.")
        return "expired"
    if not _reads_reactions(ask):
        return "pending"
    try:
        hit = _owner_reaction(ask)
    except MessageGone:
        close(ask["id"], "expired", "message deleted", edit=False)   # the message is gone: no PATCH
        return "expired"
    if hit is None:
        return "pending"
    index, user_id = hit
    return "answered" if cmd_answer(ask["id"], index, user_id, via="reaction") == "answered" else "pending"


def poll():
    """One pass: retry failed wakes, expire overdue asks, read owner reactions for at most
    POLL_MAX_PER_RUN asks. Returns {"answered", "expired", "errors": this pass, "pending": after it}.
    One bad ask counts as an error and the pass goes on."""
    now, checked = time.time(), 0
    res = {"answered": 0, "expired": 0, "pending": 0, "errors": 0}
    for ask in all_asks():
        try:
            if _wake_retry_due(ask):
                finish_answer(ask["id"])        # retry a buzz or poke wake that failed earlier
                continue
            if ask["status"] != "pending":
                continue
            if now <= ask["expires_at"]:
                if checked >= POLL_MAX_PER_RUN or not _reads_reactions(ask):
                    continue
                checked += 1
            outcome = _poll_one(ask, now)
        except Exception as e:  # never crash the loop on one bad ask
            res["errors"] += 1
            log("error", id=ask.get("id"), error=f"{type(e).__name__}: {e}")
            continue
        if outcome != "pending":
            res[outcome] += 1
    res["pending"] = sum(1 for a in all_asks() if a["status"] == "pending")
    return res


def _lock_wait(ask_id, timeout, interval=0.2):
    """The ask's lock, retried for up to `timeout` s. None when it stays held."""
    ask_dir().mkdir(parents=True, exist_ok=True)
    f = open(ask_dir() / f"{ask_id}.lock", "w")
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except OSError:
            if time.monotonic() >= deadline:
                f.close()
                return None
            time.sleep(interval)


def poll_message(message_id, timeout=None):
    """`poll --message-id`: one poll step for the pending ask posted as `message_id`, for a
    reaction event. Waits up to `timeout` s (default POLL_LOCK_TIMEOUT_S) for the ask's lock, so a
    running poll or answer on it finishes first. The step runs without the lock held: its answer
    takes the lock itself. Returns 0 handled, or the lock stayed held (the running work covers it);
    3 no pending ask with that message id on this host; 1 error."""
    message_id = str(message_id)
    try:
        target = next((a for a in all_asks()
                       if a["status"] == "pending" and str(a.get("message_id")) == message_id), None)
        if target is None:
            return 3
        lock = _lock_wait(target["id"], POLL_LOCK_TIMEOUT_S if timeout is None else timeout)
        if lock is None:
            log("poll-message-locked", id=target["id"], message_id=message_id)
            return 0
        lock.close()
        ask = load(target["id"])
        if ask["status"] == "pending":
            _poll_one(ask, time.time())
        return 0
    except Exception as e:  # a failed step is an error for the caller, never a crash
        log("error", message_id=message_id, error=f"{type(e).__name__}: {e}")
        return 1


def cmd_poll():
    poll()


def _list_line(a, every):
    hours = max(0.0, time.time() - a["created_at"]) / 3600
    labels = " | ".join(o["label"] for o in a["options"])
    status = f"{a['status']:9}  " if every else ""
    return f"{a['id']}  {status}#{a.get('channel_name') or ''}  {hours:.1f}h  {a['title']}  [{labels}]"


# A note is prose, and prose never goes in argv: it comes from a file, or stdin for `-`.
def read_note_file(path):
    """Read a cancel or resolve note from PATH (UTF-8), or stdin for `-`. Stripped."""
    if path == "-":
        return sys.stdin.read().strip()
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        raise AskError(f"note file not found: {path}")
    except (OSError, UnicodeDecodeError) as e:
        raise AskError(f"cannot read note file {path}: {e}")


def read_text_file(path):
    """A text answer's words from PATH (UTF-8), kept as written: they must match the signed text."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        raise AskError(f"cannot read text file {path}: {e}")


def read_signed_file(path):
    """A signed answer's payload: a JSON object read from PATH."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as e:
        raise AskError(f"cannot read signed payload {path}: {e}")
    if not isinstance(data, dict):
        raise AskError(f"signed payload {path} is not a JSON object")
    return data


def _answer_kind(signed, flag):
    """The answer's kind. With a signed payload the payload decides: no `v` key is a v1 option
    answer, otherwise its `kind`. A --kind that differs is refused. With no payload, --kind, else option."""
    if signed is None:
        return flag if flag is not None else "option"
    kind = "option" if "v" not in signed else signed.get("kind")
    if kind not in ANSWER_KINDS:
        raise AskError("signed answer has no valid kind")
    if flag is not None and flag != kind:
        raise AskError(f"--kind {flag} does not match the signed answer")
    return kind


def _one_of(flag, positional, name):
    """A value given as the flag or the positional form, never both with different values."""
    if flag is not None and positional is not None and str(flag) != str(positional):
        raise AskError(f"conflicting {name}: {flag} and {positional}")
    return flag if flag is not None else positional


_ANSWER_EXIT = {"answered": 0, "missing": 3}


def main(argv=None):
    # HELCARAXE-E2 (household): the package hook table lists pre_dispatch but no code calls it. The
    # household hook is the KARAKOS_SELF_TEST kill switch (bin/self-test must post nothing), so call it first.
    early = ask_config.call("pre_dispatch", list(sys.argv[1:] if argv is None else argv))
    if early is not None:
        return early
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("post").add_argument("--spec", required=True)
    p = sub.add_parser("poll")
    p.add_argument("--message-id", metavar="ID", help="one ask's poll step for this message id")
    w = sub.add_parser("watch")
    w.add_argument("--fast", type=float, default=3.0)
    w.add_argument("--idle", type=float, default=15.0)
    p = sub.add_parser("answer")
    p.add_argument("id")
    p.add_argument("index_pos", nargs="?", type=int, metavar="INDEX")
    p.add_argument("user_pos", nargs="?", metavar="USER")
    p.add_argument("--index", type=int)
    p.add_argument("--by")
    p.add_argument("--via", default="button", help="button, reaction, or a signed answer's name")
    p.add_argument("--interaction-id")
    p.add_argument("--device")
    p.add_argument("--signed-file", metavar="PATH")
    p.add_argument("--kind", default=None, choices=ANSWER_KINDS,
                   help="option, text or dismiss; with --signed-file the payload decides it")
    p.add_argument("--text-file", metavar="PATH", help="a text answer's words; must match the signed text")
    p = sub.add_parser("list")
    p.add_argument("--all", action="store_true")
    for name in ("cancel", "resolve"):
        p = sub.add_parser(name)
        p.add_argument("id")
        g = p.add_mutually_exclusive_group(required=(name == "resolve"))
        g.add_argument("--note", default=None)
        g.add_argument("--note-file", default=None, metavar="PATH")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "post":
            ask = _post_file(a.spec)
            print(ask["id"])
            url = discord_url(ask)
            if url:
                print(f"url: {url}", file=sys.stderr)
            if ask.get("visuals"):   # the count only: stored paths are never printed
                print(f"visuals: {len(ask['visuals'])}", file=sys.stderr)
        elif a.cmd == "poll":
            if a.message_id is not None:
                return poll_message(a.message_id)
            print(json.dumps(poll()))     # this run's summary; `watch` calls poll() and stays quiet
        elif a.cmd == "watch":
            cmd_watch(a.fast, a.idle)
        elif a.cmd == "answer":
            index = _one_of(a.index, a.index_pos, "index")
            user = _one_of(a.by, a.user_pos, "user") or ""
            signed = read_signed_file(a.signed_file) if a.signed_file else None
            kind = _answer_kind(signed, a.kind)
            text = read_text_file(a.text_file) if a.text_file else None
            outcome = cmd_answer(a.id, index, user, via=a.via, interaction_id=a.interaction_id,
                                 device=a.device, signed=signed, kind=kind, text=text)
            print(outcome)
            return _ANSWER_EXIT.get(outcome, 1)
        elif a.cmd == "list":
            for k in all_asks():
                if a.all or k["status"] == "pending":
                    print(_list_line(k, a.all))
        elif a.cmd == "cancel":
            note = read_note_file(a.note_file) if a.note_file is not None else (a.note or "").strip()
            close(a.id, "cancelled", note)
            print(f"{a.id} cancelled")
        elif a.cmd == "resolve":
            note = read_note_file(a.note_file) if a.note_file is not None else (a.note or "").strip()
            close(a.id, "resolved", note)
            print(f"{a.id} resolved")
    except SpecError as e:
        print(f"ask: {e}", file=sys.stderr)
        return 2
    except AskError as e:
        print(f"ask: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
