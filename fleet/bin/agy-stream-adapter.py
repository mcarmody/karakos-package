#!/usr/bin/env python3
"""agy-stream-adapter.py — convert agy stream-json into Claude-shaped stream-json."""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.request
from datetime import date, datetime, timezone
from typing import Any, Iterable, Iterator, Mapping


GEMINI_RATE_TIERS: dict[str, list[tuple[str | None, dict[str, float]]]] = {
    "flash": [
        ("2026-12-31", {"input": 0.75, "cache_read": 0.075, "output": 3.75}),
        (None, {"input": 1.50, "cache_read": 0.15, "output": 7.50}),
    ],
    "neon": [
        (None, {"input": 3.00, "cache_read": 0.15, "output": 15.00}),
    ],
    "argon": [
        ("2026-11-30", {"input": 2.00, "cache_read": 0.10, "output": 10.00}),
        (None, {"input": 4.00, "cache_read": 0.20, "output": 20.00}),
    ],
    "hydrogen": [
        (None, {"input": 1.50, "cache_read": 0.075, "output": 7.50}),
    ],
    # Helium standard tier, Google's Gemini API pricing page read 2026-12-22: $1.50 in, $0.075 cache, $7.50 out.
    "helium": [
        (None, {"input": 1.50, "cache_read": 0.075, "output": 7.50}),
    ],
    # Carbon standard tier, Google's Gemini API pricing page read 2026-12-18: $4.00 in, $0.20 cache, $20.00 out.
    "carbon": [
        (None, {"input": 4.00, "cache_read": 0.20, "output": 20.00}),
    ],
}


def gemini_rates(fam: str, on: date | str | None = None) -> dict[str, float] | None:
    """Standard-tier per-1M-token rates for a Gemini family on a UTC date (inclusive last day)."""
    tiers = GEMINI_RATE_TIERS.get(fam)
    if not tiers:
        return None
    if on is None:
        day = datetime.now(timezone.utc).date().isoformat()
    elif isinstance(on, datetime):
        day = on.date().isoformat()
    elif isinstance(on, date):
        day = on.isoformat()
    else:
        day = str(on)[:10]
    for last_day, rates in tiers:
        if last_day is None or last_day >= day:
            return rates
    return None


def _gemini_cost_usd(
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    thinking_tokens: int = 0,
    on: date | str | None = None,
) -> float:
    """USD for one usage block. Priced on output_tokens only: agy's output_tokens already includes
    thinking, so thinking_tokens is accepted for callers but not added (2026-11-29)."""
    m = (model or "").lower()
    fam = next((f for f in ("hydrogen", "helium", "neon", "carbon", "argon") if f in m), "flash")
    r = gemini_rates(fam, on)
    if not r:
        return 0.0
    return (
        (input_tokens or 0) * r["input"]
        + (cache_read_tokens or 0) * r["cache_read"]
        + (output_tokens or 0) * r["output"]
    ) / 1e6


def _is_gemini_model(model: str) -> bool:
    m = (model or "").lower()
    return m.startswith("gemini") or any(f in m for f in ("flash", "argon", "neon", "hydrogen", "helium", "carbon"))


def result_cost_usd(model: str, usage: Mapping[str, Any]) -> float:
    """Rounded USD for one agy usage block; 0.0 for non-Gemini models."""
    if not _is_gemini_model(model):
        return 0.0
    cost = _gemini_cost_usd(
        model,
        input_tokens=usage.get("input_tokens", 0) or 0,
        output_tokens=usage.get("output_tokens", 0) or 0,
        cache_read_tokens=usage.get("cache_read_tokens", 0) or 0,
    )
    return round(cost, 6)


def _extract_conversation_id(obj: dict[str, Any]) -> str | None:
    if not isinstance(obj, dict):
        return None
    if obj.get("conversation_id"):
        return str(obj["conversation_id"])
    for key in ("step_update", "result", "init"):
        val = obj.get(key)
        if isinstance(val, dict) and val.get("conversation_id"):
            return str(val["conversation_id"])
    return None


def _otlp_kv(key: str, value: Any) -> dict[str, Any]:
    return {"key": key, "value": {"stringValue": str(value)}}


def post_cost_event(
    result: dict[str, Any],
    model: str,
    conversation_id: str,
    seq: int,
    environ: Mapping[str, str] | None = None,
) -> None:
    """POST one agy result to the cost ledger as a Claude Code api_request OTLP log record.

    Never raises: any failure is one stderr line and the stream carries on.
    Skipped when no endpoint is set, when CLAUDE_CODE_ENABLE_TELEMETRY=0, when the
    result has no usage block (the synthetic "stream ended" result), or when there
    is no conversation id to key the row on.
    """
    env = os.environ if environ is None else environ
    endpoint = str(env.get("OTEL_EXPORTER_OTLP_ENDPOINT") or "").strip()
    if not endpoint or env.get("CLAUDE_CODE_ENABLE_TELEMETRY") == "0":
        return
    usage = result.get("usage") if isinstance(result, dict) else None
    if not isinstance(usage, dict) or not conversation_id:
        return
    try:
        resource_attrs = []
        for part in (env.get("OTEL_RESOURCE_ATTRIBUTES") or "").split(","):
            key, sep, value = part.partition("=")
            if sep and key.strip():
                resource_attrs.append(_otlp_kv(key.strip(), value.strip()))
        # agy's output_tokens already includes thinking; thinking_tokens is not added again.
        output_tokens = usage.get("output_tokens", 0) or 0
        # Effort (2026-11-29): an agy model id carries it as a suffix (gemini-4-hydrogen-high).
        effort_match = re.search(r"-(low|medium|high|xhigh)$", model or "")
        attrs = [
            _otlp_kv("event.name", "api_request"),
            _otlp_kv("model", model),
            # A resumed conversation keeps its id across runs and seq restarts at 1 per run, so the
            # run's own clock makes the id unique (the ledger drops a repeated request_id).
            # The _d suffix marks a per-turn row; older agy rows hold running totals until
            # bin/agy-ledger-turns.py has converted them.
            _otlp_kv("request_id", f"agy_{conversation_id}_{seq}_{time.time_ns()}_d"),
            _otlp_kv("session.id", conversation_id),
            _otlp_kv("input_tokens", int(usage.get("input_tokens", 0) or 0)),
            _otlp_kv("output_tokens", int(output_tokens)),
            _otlp_kv("cache_read_tokens", int(usage.get("cache_read_tokens", 0) or 0)),
            _otlp_kv("cache_creation_tokens", 0),
            _otlp_kv("cost_usd", result.get("total_cost_usd", 0) or 0),
        ]
        if effort_match:
            attrs.append(_otlp_kv("effort", effort_match.group(1)))
        payload = {
            "resourceLogs": [{
                "resource": {"attributes": resource_attrs},
                "scopeLogs": [{
                    "logRecords": [{
                        "timeUnixNano": str(time.time_ns()),
                        "body": {"stringValue": "claude_code.api_request"},
                        "attributes": attrs,
                    }],
                }],
            }],
        }
        req = urllib.request.Request(
            endpoint.rstrip("/") + "/v1/logs",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            resp.read()
    except Exception as exc:  # noqa: BLE001 — telemetry must never break the stream
        print(f"agy-stream-adapter: cost event not sent: {type(exc).__name__}", file=sys.stderr)


def convert(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    session_id: str = ""
    init_model: str = ""
    pending_init: dict[str, Any] | None = None
    text_buffers: dict[Any, str] = {}
    result_emitted: bool = False

    for line in lines:
        if isinstance(line, bytes):
            line = line.decode("utf-8", errors="replace")
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except Exception:
            continue
        if not isinstance(obj, dict):
            continue

        cid = _extract_conversation_id(obj)
        if cid and not session_id:
            session_id = cid

        event = obj.get("event")
        if event == "init":
            init_data = obj.get("init")
            if not isinstance(init_data, dict):
                init_data = {}
            init_model = str(init_data.get("model", "") or "")
            pending_init = {
                "model": init_model,
                "cwd": init_data.get("cwd", ""),
            }

        if pending_init is not None and session_id:
            yield {
                "type": "system",
                "subtype": "init",
                "session_id": session_id,
                "model": pending_init["model"],
                "cwd": pending_init["cwd"],
            }
            pending_init = None

        if event == "step_update":
            step_update = obj.get("step_update")
            if not isinstance(step_update, dict):
                continue
            step_type = step_update.get("step_type")
            step_index = step_update.get("step_index", 0)
            state = step_update.get("state")

            if step_type == "agent_response":
                delta = step_update.get("text_delta")
                if delta:
                    text_buffers[step_index] = text_buffers.get(step_index, "") + delta
                if state == "DONE":
                    text = text_buffers.pop(step_index, "")
                    if text:
                        msg: dict[str, Any] = {
                            "role": "assistant",
                            "content": [{"type": "text", "text": text}],
                        }
                        usage_dict = step_update.get("usage")
                        if isinstance(usage_dict, dict):
                            in_tok = usage_dict.get("input_tokens", 0) or 0
                            # agy's output_tokens already includes thinking (2026-11-29);
                            # thinking_tokens is kept as its own key, for information only.
                            out_tok = usage_dict.get("output_tokens", 0) or 0
                            cr_tok = usage_dict.get("cache_read_tokens", 0) or 0
                            think_tok = usage_dict.get("thinking_tokens", 0) or 0
                            msg["usage"] = {
                                "input_tokens": in_tok,
                                "output_tokens": out_tok,
                                "cache_read_input_tokens": cr_tok,
                                "cache_creation_input_tokens": 0,
                            }
                            if think_tok:
                                msg["usage"]["thinking_tokens"] = think_tok
                        yield {
                            "type": "assistant",
                            "message": msg,
                            "session_id": session_id or "",
                        }
            elif step_type == "tool":
                tool_info = step_update.get("tool_info")
                if not isinstance(tool_info, dict):
                    tool_info = {}
                tool_name = step_update.get("tool_name") or tool_info.get("name", "")
                parameters = tool_info.get("parameters")
                if parameters is None:
                    parameters = {}

                if state == "ACTIVE":
                    yield {
                        "type": "assistant",
                        "message": {
                            "role": "assistant",
                            "content": [
                                {
                                    "type": "tool_use",
                                    "id": f"agy-{step_index}",
                                    "name": tool_name,
                                    "input": parameters,
                                }
                            ],
                        },
                        "session_id": session_id or "",
                    }
                elif state == "DONE":
                    yield {
                        "type": "user",
                        "message": {
                            "role": "user",
                            "content": [
                                {
                                    "type": "tool_result",
                                    "tool_use_id": f"agy-{step_index}",
                                    "content": "",
                                }
                            ],
                        },
                        "session_id": session_id or "",
                    }

        elif event == "result":
            if pending_init is not None:
                yield {
                    "type": "system",
                    "subtype": "init",
                    "session_id": session_id or "",
                    "model": pending_init["model"],
                    "cwd": pending_init["cwd"],
                }
                pending_init = None

            result_data = obj.get("result")
            if not isinstance(result_data, dict):
                result_data = {}
            status = result_data.get("status")
            is_error = status != "SUCCESS"
            subtype = "error_during_execution" if is_error else "success"
            response = result_data.get("response") or ""
            if is_error and not response:
                # An error result with no response read "no result text" in the Build Result
                # (ATTERCOP issue 2382); name agy's own error field or the status instead.
                response = _error_text(result_data, status)
            num_turns = result_data.get("num_turns", 0)
            duration_seconds = result_data.get("duration_seconds", 0)
            try:
                duration_ms = int(float(duration_seconds) * 1000)
            except (ValueError, TypeError):
                duration_ms = 0

            usage_in = result_data.get("usage")
            if not isinstance(usage_in, dict):
                usage_in = {}
            input_tokens = usage_in.get("input_tokens", 0) or 0
            output_tokens = usage_in.get("output_tokens", 0) or 0
            cache_read_tokens = usage_in.get("cache_read_tokens", 0) or 0
            thinking_tokens = usage_in.get("thinking_tokens", 0) or 0

            usage: dict[str, Any] = {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
            }
            if cache_read_tokens != 0 or thinking_tokens != 0:
                usage["cache_read_tokens"] = cache_read_tokens
                usage["thinking_tokens"] = thinking_tokens

            total_cost_usd: float | int = 0
            rounded = result_cost_usd(init_model, usage)
            if rounded > 0.0:
                total_cost_usd = rounded

            yield {
                "type": "result",
                "subtype": subtype,
                "is_error": is_error,
                "result": response,
                "num_turns": num_turns,
                "total_cost_usd": total_cost_usd,
                "duration_ms": duration_ms,
                "session_id": session_id or "",
                "usage": usage,
            }
            result_emitted = True
            break

    if pending_init is not None:
        yield {
            "type": "system",
            "subtype": "init",
            "session_id": session_id or "",
            "model": pending_init["model"],
            "cwd": pending_init["cwd"],
        }
        pending_init = None

    if not result_emitted:
        yield {
            "type": "result",
            "subtype": "error_during_execution",
            "is_error": True,
            "result": "agy stream ended without a result",
            "num_turns": 0,
            "total_cost_usd": 0,
            "duration_ms": 0,
            "session_id": session_id or "",
        }



# Prefix of the result text for an agy error result that carried no response (agy-run.py appends stderr to it).
EMPTY_ERROR_PREFIX = "agy result status "


def _error_text(result_data: dict, status: Any) -> str:
    """Text for an error result with no response: agy's own error message, else the status it reported."""
    for key in ("error", "error_message", "message"):
        val = result_data.get(key)
        if isinstance(val, dict):
            val = val.get("message")
        if isinstance(val, str) and val.strip():
            return val.strip()
    return f"{EMPTY_ERROR_PREFIX}{status or 'missing'} with no response"


_USAGE_KEYS = ("input_tokens", "output_tokens", "cache_read_tokens")


def turn_usage(usage: Mapping[str, Any], prev: Mapping[str, Any] | None) -> dict[str, int]:
    """This turn's own tokens. agy reports usage as a running total for the conversation, so a later turn
    in one run is billed on the difference (the totals only ever grow within a conversation, so
    summing them overcounts several times over). A counter that went down means the total
    restarted, so the block is taken as it stands."""
    now = {k: int(usage.get(k, 0) or 0) for k in _USAGE_KEYS}
    if prev is None or any(now[k] < prev.get(k, 0) for k in _USAGE_KEYS):
        return now
    return {k: now[k] - prev.get(k, 0) for k in _USAGE_KEYS}


def post_turn_cost(event: dict[str, Any], model: str, seq: int, totals: dict[str, dict[str, int]]) -> None:
    """Post one result's own cost. `totals` holds the last running total per conversation in this run.
    The event written to stdout keeps agy's running total; only the ledger row is per turn."""
    usage = event.get("usage")
    sid = str(event.get("session_id") or "")
    if not isinstance(usage, dict) or not sid:
        return
    own = turn_usage(usage, totals.get(sid))
    totals[sid] = {k: int(usage.get(k, 0) or 0) for k in _USAGE_KEYS}
    if not any(own.values()):
        return
    post_cost_event({**event, "usage": own, "total_cost_usd": result_cost_usd(model, own)}, model, sid, seq)


def main() -> None:
    model = ""
    seq = 0
    totals: dict[str, dict[str, int]] = {}
    try:
        for event in convert(sys.stdin):
            sys.stdout.write(json.dumps(event) + "\n")
            sys.stdout.flush()
            if event.get("type") == "system":
                model = str(event.get("model") or "")
            elif event.get("type") == "result":
                seq += 1
                post_turn_cost(event, model, seq, totals)
    except BrokenPipeError:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        sys.exit(0)


if __name__ == "__main__":
    main()
