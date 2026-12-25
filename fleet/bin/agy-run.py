#!/usr/bin/env python3
"""agy-run.py — Claude-to-Gemini model map and runner for agy CLI.

Runs headless build and batch jobs through the agy CLI when the Claude CLI
is not available to take them.
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402


def resolve_agy_bin() -> str:
    """Resolve the agy binary: env AGY_BIN if set, else ~/.local/bin/agy."""
    return os.environ.get("AGY_BIN") or os.path.expanduser("~/.local/bin/agy")


def resolve_model_id(model_name: str) -> str:
    """Resolve model alias or name to agy model ID using lib/agy_models.py or config/agy-model-map.json."""
    if model_name.lower() in ("agy-sonnet", "agy-opus"):
        lib_dir = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
        if lib_dir not in sys.path:
            sys.path.insert(0, lib_dir)
        import agy_models

        resolved = agy_models.switch_target(model_name.lower(), None)
        if not resolved:
            raise ValueError(f"cannot resolve agy alias: {model_name}")
        return resolved

    map_env = os.environ.get("AGY_MODEL_MAP")
    if map_env:
        map_path = Path(map_env)
    else:
        map_path = _paths.config_file("agy-model-map.json")

    model_map: dict[str, str] = {}
    if map_path.exists():
        try:
            with open(map_path, "r", encoding="utf-8") as f:
                data = json.load(f)
                model_map = data.get("map", {})
        except Exception:
            pass

    if model_name in model_map:
        return model_map[model_name]
    elif model_name.startswith("gemini-") or model_name.startswith("claude-"):
        return model_name
    raise ValueError(f"unknown model: {model_name}")


def check_preflight_usage(
    agy_bin: str, agy_id: str, timeout: int = 60
) -> tuple[bool, str, str, str]:
    """Check preflight /usage for pool exhaustion.

    Returns (is_exhausted, pool, limit_name, reset).
    If exhausted, is_exhausted is True and pool/limit_name/reset are populated.
    If unreadable or not exhausted, returns (False, "", "", "").
    """
    temp_dir = tempfile.mkdtemp()
    try:
        proc = subprocess.run(
            [agy_bin, "-p", "/usage"],
            cwd=temp_dir,
            timeout=timeout,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            print("agy usage unreadable, continuing", file=sys.stderr)
            return (False, "", "", "")

        parsable_lines: list[tuple[str, str, str, str]] = []
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = line.split("\t")
            if len(parts) == 4:
                parsable_lines.append(
                    (parts[0].strip(), parts[1].strip(), parts[2].strip(), parts[3].strip())
                )

        if not parsable_lines:
            print("agy usage unreadable, continuing", file=sys.stderr)
            return (False, "", "", "")

        for pool, limit_name, percent_str, reset in parsable_lines:
            matches = False
            if agy_id.startswith("gemini-"):
                if pool == "Gemini Models":
                    matches = True
                elif agy_id.startswith("gemini-4-argon") and pool == "Gemini 4 Argon":
                    matches = True
            else:
                if pool == "Claude and GPT models":
                    matches = True

            if matches:
                pct_val = percent_str.rstrip("%").strip()
                is_zero = False
                try:
                    is_zero = float(pct_val) == 0.0
                except ValueError:
                    is_zero = pct_val == "0"

                if is_zero:
                    return (True, pool, limit_name, reset)
        return (False, "", "", "")
    except subprocess.TimeoutExpired:
        print("agy usage unreadable, continuing", file=sys.stderr)
        return (False, "", "", "")
    except Exception:
        print("agy usage unreadable, continuing", file=sys.stderr)
        return (False, "", "", "")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def _export_after(conversation_id: str | None, prompt_text: str, started_at: float,
                  agent: str, cwd: str) -> None:
    """Write the Claude-shaped transcript for this run. Never raises, never changes the exit code."""
    if os.environ.get("AGY_EXPORT") == "off":
        return
    try:
        lib_dir = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
        if lib_dir not in sys.path:
            sys.path.insert(0, lib_dir)
        import agy_transcript_export as ate

        cid = conversation_id or ate.find_conversation(prompt_text, started_at)
        if cid:
            ate.export_conversation(cid, agent or ate.agent_for_cwd(cwd), cwd)
    except Exception as e:
        print(f"agy-run: transcript export failed: {e}", file=sys.stderr)



# The adapter's result text when agy's stdout ends with no result event (bin/agy-stream-adapter.py).
NO_RESULT_TEXT = "agy stream ended without a result"
STDERR_TAIL_LINES = 3
STDERR_WAIT_SECONDS = 2.0
# extract-stream-metadata.sh keeps result[0:300] for the Build Result post; the reason is cut from
# the front so the whole text fits and agy's last (usually decisive) line survives.
RESULT_TEXT_MAX = 300


# The adapter's result text for an agy error result with no response (bin/agy-stream-adapter.py).
EMPTY_ERROR_PREFIX = "agy result status "


def _needs_stderr_reason(event: dict) -> bool:
    """True for the adapter's own failure texts, which carry no cause unless agy's stderr is added."""
    text = str(event.get("result") or "")
    return text == NO_RESULT_TEXT or (event.get("is_error") is True and text.startswith(EMPTY_ERROR_PREFIX))


def with_stderr_reason(text: str, tail: list[str]) -> str:
    """The result text with agy's last stderr lines appended, so a failure post names the cause."""
    if not tail:
        return text
    prefix = f"{text}; agy stderr: "
    reason = " | ".join(tail)
    room = max(RESULT_TEXT_MAX - len(prefix), 0)
    if len(reason) > room:
        reason = reason[-room:]
    return prefix + reason

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Claude-to-Gemini model map and runner for agy."
    )
    parser.add_argument("--model", required=True, help="Model name or alias")
    parser.add_argument("--prompt-file", required=True, help="Path to prompt file")
    parser.add_argument("--cwd", default=os.getcwd(), help="Working directory")
    parser.add_argument(
        "--output-format",
        choices=["text", "json", "stream-json"],
        default="text",
        help="Output format",
    )
    parser.add_argument(
        "--max-seconds",
        type=int,
        default=0,
        help="Maximum runtime in seconds (0 for no limit)",
    )
    parser.add_argument(
        "--auto-approve",
        action="store_true",
        help="Ignored: every run now skips permission prompts (--dangerously-skip-permissions).",
    )
    parser.add_argument(
        "--no-sandbox",
        action="store_true",
        help="Ignored: agy-run never passes --sandbox (it broke local servers and test suites).",
    )
    parser.add_argument(
        "--no-preflight",
        action="store_true",
        help="Skip preflight /usage check",
    )
    parser.add_argument(
        "--claude-stream",
        action="store_true",
        help="Convert stream-json output to Claude schema",
    )
    parser.add_argument(
        "--agent",
        default="",
        help="Agent label for the exported transcript (default: derived from --cwd)",
    )
    parser.add_argument(
        "--stop-hooks",
        action="store_true",
        help="Let Stop guards bounce the turn (stdout then holds every draft)",
    )
    parser.add_argument(
        "--print-cmd",
        action="store_true",
        help="Print command list with prompt length and exit 0",
    )

    args = parser.parse_args()

    if args.claude_stream and args.output_format != "stream-json":
        print("--claude-stream needs --output-format stream-json", file=sys.stderr)
        sys.exit(2)

    # 2. Resolve the agy binary: env AGY_BIN if set, else ~/.local/bin/agy.
    agy_bin = resolve_agy_bin()

    # 3. Resolve the model: load config/agy-model-map.json
    try:
        agy_id = resolve_model_id(args.model)
    except ValueError as e:
        print(str(e), file=sys.stderr)
        sys.exit(2)

    # 4. Read the prompt file as UTF-8. A missing or empty file prints
    # "prompt file missing or empty" to stderr and exits 2.
    prompt_path = Path(args.prompt_file)
    if not prompt_path.is_file():
        print("prompt file missing or empty", file=sys.stderr)
        sys.exit(2)

    try:
        with open(prompt_path, "r", encoding="utf-8") as f:
            prompt_text = f.read()
    except OSError:
        print("prompt file missing or empty", file=sys.stderr)
        sys.exit(2)

    if not prompt_text:
        print("prompt file missing or empty", file=sys.stderr)
        sys.exit(2)

    # 5. Preflight, skipped with --no-preflight
    if not args.no_preflight:
        exhausted, pool, limit_name, reset = check_preflight_usage(agy_bin, agy_id, timeout=60)
        if exhausted:
            print(
                f"agy pool exhausted: {pool} {limit_name} resets {reset}",
                file=sys.stderr,
            )
            sys.exit(75)

    # 6. Build the command as a list, never a shell string:
    # [AGY_BIN, "-p", <prompt text>, "--model", <agy id>, "--output-format", <fmt>,
    #  "--dangerously-skip-permissions"].
    # No --sandbox and no permission prompts, on every path (builds and capped replies):
    # Gemini is meant to have the same capability here as Claude Code.
    # --print-cmd prints the list with the prompt text replaced by <prompt:N chars>
    # and exits 0 without running anything.
    cmd = [
        agy_bin,
        "-p",
        prompt_text,
        "--model",
        agy_id,
        "--output-format",
        args.output_format,
        "--dangerously-skip-permissions",
    ]

    if args.print_cmd:
        display_cmd = list(cmd)
        display_cmd[2] = f"<prompt:{len(prompt_text)} chars>"
        print(display_cmd)
        sys.exit(0)

    # 7. Run it with subprocess.run(cmd, cwd=<--cwd>, timeout=<max-seconds or None>),
    # letting stdout and stderr pass through. On timeout print
    # "agy-run timed out after N seconds" to stderr and exit 124.
    # Otherwise exit with agy's exit code.
    # When --claude-stream is set, pipe stdout through agy-stream-adapter.py.
    timeout = args.max_seconds if args.max_seconds > 0 else None
    started_at = time.time()
    # Callers read all of stdout, which would hold every draft a Stop guard bounced.
    env = dict(os.environ)
    if not args.stop_hooks:
        env["AGY_HOOKS_STOP"] = "off"
    if not args.claude_stream:
        try:
            res = subprocess.run(cmd, cwd=args.cwd, timeout=timeout, env=env)
            code = res.returncode
        except subprocess.TimeoutExpired:
            print(f"agy-run timed out after {args.max_seconds} seconds", file=sys.stderr)
            code = 124
        _export_after(None, prompt_text, started_at, args.agent, args.cwd)
        sys.exit(code)
    else:
        adapter_path = Path(os.path.abspath(__file__)).parent / "agy-stream-adapter.py"
        spec = importlib.util.spec_from_file_location("agy_stream_adapter", adapter_path)
        if spec is None or spec.loader is None:
            print(f"cannot load adapter from {adapter_path}", file=sys.stderr)
            sys.exit(1)
        adapter_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(adapter_mod)
        convert = adapter_mod.convert

        # Cost telemetry: the adapter posts each result to the cost ledger with the
        # OTLP endpoint and attribution from this env (same contract as claude children).
        lib_dir = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
        if lib_dir not in sys.path:
            sys.path.insert(0, lib_dir)
        import cost_telemetry

        if not env.get("OTEL_RESOURCE_ATTRIBUTES"):
            agent = os.environ.get("KARAKOS_SHARD") or os.environ.get("AMOS_AGENT") or "agy-unattributed"
            env.update(cost_telemetry.env(agent, effort=cost_telemetry.model_effort(agy_id)))

        proc = subprocess.Popen(
            cmd,
            cwd=args.cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
        )

        # agy's stderr still passes through to ours (the desktop runner greps it for a 429),
        # and its last lines are kept so a run that dies with no result event can say why.
        # A retired model id once exited within seconds and the Build Result read
        # only "no result text"; agy had written "model ... is not recognized" to stderr.
        stderr_tail: collections.deque[str] = collections.deque(maxlen=STDERR_TAIL_LINES)

        def _pump_stderr() -> None:
            assert proc.stderr is not None
            for line in proc.stderr:
                sys.stderr.write(line)
                sys.stderr.flush()
                if line.strip():
                    stderr_tail.append(line.strip())

        stderr_thread = threading.Thread(target=_pump_stderr, daemon=True)
        stderr_thread.start()

        timed_out = False

        def _on_timeout() -> None:
            nonlocal timed_out
            timed_out = True
            try:
                proc.kill()
            except OSError:
                pass

        timer: threading.Timer | None = None
        if timeout is not None:
            timer = threading.Timer(timeout, _on_timeout)
            timer.start()

        last_result: dict | None = None
        stream_model = ""
        stream_conversation_id: str | None = None
        try:
            assert proc.stdout is not None
            for event in convert(proc.stdout):
                if event.get("type") == "result" and _needs_stderr_reason(event):
                    # stdout is closed; give agy a moment to finish writing its error.
                    try:
                        proc.wait(timeout=STDERR_WAIT_SECONDS)
                    except subprocess.TimeoutExpired:
                        pass
                    stderr_thread.join(timeout=STDERR_WAIT_SECONDS)
                    event["result"] = with_stderr_reason(str(event.get("result") or ""), list(stderr_tail))
                print(json.dumps(event), flush=True)
                if event.get("type") == "system":
                    stream_model = str(event.get("model") or "")
                    if stream_conversation_id is None and event.get("subtype", "init") == "init":
                        stream_conversation_id = str(event.get("session_id") or "") or None
                if event.get("type") == "result":
                    last_result = event
                    # convert() yields at most one result per run, so seq is always 1.
                    adapter_mod.post_cost_event(
                        event, stream_model, str(event.get("session_id") or ""), 1, environ=env
                    )
                    break
        finally:
            if timer is not None:
                timer.cancel()
            if proc.stdout is not None and not proc.stdout.closed:
                try:
                    proc.stdout.close()
                except OSError:
                    pass

        # Give agy a bounded grace period to exit cleanly after emitting its
        # final result event. If it remains alive with open descriptors, terminate
        # it rather than blocking until --max-seconds or orphaning the process.
        grace = float(os.environ.get("AGY_STREAM_GRACE_SECONDS", "5.0"))
        if timeout is not None and timeout > 0:
            grace = min(grace, timeout)
        terminated_by_us = False
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            terminated_by_us = True
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except (subprocess.TimeoutExpired, OSError):
                try:
                    proc.kill()
                    proc.wait(timeout=2.0)
                except OSError:
                    pass

        if timed_out:
            print(f"agy-run timed out after {args.max_seconds} seconds", file=sys.stderr)
            code = 124
        elif last_result is not None:
            result_exit = 1 if last_result.get("is_error") else 0
            if not terminated_by_us and proc.returncode and proc.returncode > 0:
                code = proc.returncode
            else:
                code = result_exit
        else:
            code = proc.returncode

        stderr_thread.join(timeout=STDERR_WAIT_SECONDS)
        _export_after(stream_conversation_id, prompt_text, started_at, args.agent, args.cwd)
        sys.exit(code)


if __name__ == "__main__":
    main()
