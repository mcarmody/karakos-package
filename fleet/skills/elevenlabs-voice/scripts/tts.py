#!/usr/bin/env python3
"""
ElevenLabs Text-to-Speech
Generate speech audio from text via the ElevenLabs API.

Usage:
    python3 tts.py "Hello, this is Amos." [--voice VOICE_ID] [--output path.mp3] [--model MODEL_ID]

Reads ELEVENLABS_API_KEY from environment or ~/.karakos/karakos.json

Fallback: when the ElevenLabs call errors,
times out, or is rate-limited, this script falls through to local Piper TTS
(skills/piper-tts) rather than failing the whole request. ElevenLabs is
always tried first — Piper is never a preference, only engages on an actual
failure, and every call reaches for ElevenLabs again next time (no sticky
fallback state). Disable with `"fallback": {"enabled": false}` in
~/.karakos/piper-tts.json. Every fallback is logged to stderr and appended
to ~/.local/share/amos/tts-fallback.jsonl so a voice-quality downgrade is
discoverable, not silent.
"""

import argparse
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError


API_BASE = "https://api.elevenlabs.io/v1"

# Default model — multilingual v2 is the most capable
DEFAULT_MODEL = "eleven_multilingual_v2"

FALLBACK_LOG_PATH = Path.home() / ".local" / "share" / "amos" / "tts-fallback.jsonl"

# skills/piper-tts/scripts/tts.py — imported directly (not subprocessed) so
# the fallback decision and the generation call share one process and one
# clear error path. Loaded via importlib (not `sys.path` + `import tts`)
# because this file is ALSO named tts.py — a plain `import tts` would be one
# sys.path-ordering accident away from importing itself.
_PIPER_TTS_PATH = Path(os.path.abspath(__file__)).parents[2] / "piper-tts" / "scripts" / "tts.py"


def _load_piper_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location("piper_tts_engine", _PIPER_TTS_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ElevenLabsError(RuntimeError):
    """ElevenLabs generation failed. `.reason` is a short machine-readable tag
    (rate_limited, timeout, network_error, http_error:NNN, empty_response) —
    logged alongside the fallback so it's clear *why* Piper spoke instead."""

    def __init__(self, message, reason="error"):
        super().__init__(message)
        self.reason = reason


def get_api_key():
    """Load ElevenLabs API key from env or karakos.json. Exits if missing —
    used by callers (e.g. --list-voices) that have no fallback path."""
    key = get_api_key_or_none()
    if key:
        return key
    print("Error: ELEVENLABS_API_KEY not found in env, karakos.json, or .env", file=sys.stderr)
    sys.exit(1)


def get_api_key_or_none():
    """Same lookup as get_api_key(), but returns None instead of exiting — a
    missing/blocked key is itself a reason to fall back to Piper (build
    764cb7e5), not a hard failure of the whole speech-generation path."""
    key = os.environ.get("ELEVENLABS_API_KEY")
    if key:
        return key

    config_path = Path.home() / ".karakos" / "elevenlabs.json"
    if config_path.exists():
        try:
            with open(config_path) as f:
                config = json.load(f)
            return config["elevenlabs"]["api_key"]
        except (KeyError, json.JSONDecodeError):
            pass

    # Also check .env in workspace root
    env_path = Path(os.path.abspath(__file__)).parents[2] / ".env"
    if env_path.exists():
        for line in env_path.read_text().splitlines():
            line = line.strip()
            if line.startswith("ELEVENLABS_API_KEY="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")

    return None


def get_default_voice():
    """Load default voice ID from karakos.json, if configured."""
    config_path = Path.home() / ".karakos" / "elevenlabs.json"
    if config_path.exists():
        try:
            with open(config_path) as f:
                config = json.load(f)
            return config["elevenlabs"]["default_voice"]
        except (KeyError, json.JSONDecodeError):
            pass
    return None


def list_voices(api_key):
    """List available ElevenLabs voices."""
    req = Request(
        f"{API_BASE}/voices",
        headers={"xi-api-key": api_key},
    )
    try:
        with urlopen(req) as resp:
            data = json.loads(resp.read())
        return data.get("voices", [])
    except (HTTPError, URLError) as e:
        print(f"Error listing voices: {e}", file=sys.stderr)
        sys.exit(1)


def generate_speech(text, voice_id, api_key, model_id=DEFAULT_MODEL,
                    stability=0.5, similarity_boost=0.75, output_path=None):
    """Generate speech from text, return path to MP3 file."""
    url = f"{API_BASE}/text-to-speech/{voice_id}"

    payload = json.dumps({
        "text": text,
        "model_id": model_id,
        "voice_settings": {
            "stability": stability,
            "similarity_boost": similarity_boost,
        },
    }).encode("utf-8")

    req = Request(
        url,
        data=payload,
        headers={
            "xi-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "audio/mpeg",
        },
        method="POST",
    )

    try:
        # Short timeout, deliberately: this is now the primary half of a
        # fallback pair. A slow/hung ElevenLabs shouldn't eat the budget
        # voice-relay.py gives the whole call (generate_tts's subprocess
        # timeout) before Piper even gets a turn.
        with urlopen(req, timeout=10) as resp:
            headers = dict(resp.headers)
            audio_data = resp.read()
    except HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        reason = "rate_limited" if e.code == 429 else f"http_error:{e.code}"
        raise ElevenLabsError(f"ElevenLabs API error ({e.code}): {body}", reason=reason) from e
    except URLError as e:
        reason = "timeout" if "timed out" in str(e.reason).lower() else "network_error"
        raise ElevenLabsError(f"Network error: {e}", reason=reason) from e
    except TimeoutError as e:
        raise ElevenLabsError(f"Request timed out: {e}", reason="timeout") from e

    if not audio_data:
        raise ElevenLabsError("empty audio response from ElevenLabs", reason="empty_response")

    # Write to output path or temp file
    if output_path:
        out = Path(output_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(audio_data)
    else:
        fd, tmp = tempfile.mkstemp(suffix=".mp3", prefix="amos-tts-")
        os.write(fd, audio_data)
        os.close(fd)
        out = Path(tmp)

    # Extract cost metadata from response headers
    meta = {
        "character_cost": headers.get("character-cost"),
        "latency_ms": headers.get("tts-latency-ms"),
        "history_item_id": headers.get("history-item-id"),
    }

    return str(out), len(audio_data), meta


def resolve_agent_from_voice_id(voice_id):
    """Reverse-lookup ~/.karakos/elevenlabs.json's agent_voices map: a raw
    ElevenLabs voice_id -> the agent name it belongs to. This script only
    ever receives a voice_id (never an agent name), but the Piper fallback
    needs an agent name to pick a Piper voice — see skills/piper-tts."""
    config_path = Path.home() / ".karakos" / "elevenlabs.json"
    if not config_path.exists():
        return None
    try:
        with open(config_path) as f:
            config = json.load(f)
        voices = config.get("elevenlabs", {}).get("agent_voices", {})
        for agent, vid in voices.items():
            if vid == voice_id:
                return agent
    except (KeyError, json.JSONDecodeError, OSError):
        pass
    return None


def _log_fallback(event):
    try:
        FALLBACK_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(FALLBACK_LOG_PATH, "a") as f:
            f.write(json.dumps(event) + "\n")
    except OSError:
        pass


def _piper_fallback_enabled():
    piper_config_path = Path.home() / ".karakos" / "piper-tts.json"
    if not piper_config_path.exists():
        return True  # default-on: a fallback that requires config to exist isn't a fallback
    try:
        with open(piper_config_path) as f:
            cfg = json.load(f)
        return cfg.get("fallback", {}).get("enabled", True) and cfg.get("piper", {}).get("enabled", True)
    except (json.JSONDecodeError, OSError):
        return True


def generate_speech_with_fallback(text, voice_id, api_key, model_id=DEFAULT_MODEL,
                                   stability=0.5, similarity_boost=0.75, output_path=None):
    """Try ElevenLabs; on failure, fall back to local Piper TTS.

    ElevenLabs is always attempted first — every call, independent of any
    prior failure — so recovery is automatic and there is no sticky
    "we're in fallback mode" state to get stuck in. Piper only engages when
    this specific call fails. Returns (path, size_bytes, meta) same as
    generate_speech(), with meta additionally carrying backend_used,
    fallback_triggered, and (on fallback) fallback_reason.
    """
    try:
        if not api_key:
            # Blocked/rotated/missing key — same failure class as a bad
            # response, and one of the two ways the acceptance test forces
            # ElevenLabs to fail ("blocked key or injected error").
            raise ElevenLabsError("no ElevenLabs API key available", reason="no_api_key")
        path, size, meta = generate_speech(
            text, voice_id, api_key, model_id=model_id,
            stability=stability, similarity_boost=similarity_boost,
            output_path=output_path,
        )
        meta["backend_used"] = "elevenlabs"
        meta["fallback_triggered"] = False
        return path, size, meta
    except ElevenLabsError as e:
        el_error = e

    if not _piper_fallback_enabled():
        raise el_error

    agent_name = resolve_agent_from_voice_id(voice_id) or "amos"
    ts = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    print(f"[tts] ElevenLabs failed ({el_error.reason}) — falling back to Piper for {agent_name}: {el_error}",
          file=sys.stderr)

    try:
        piper_tts = _load_piper_module()
    except Exception as e:
        _log_fallback({"ts": ts, "agent": agent_name, "elevenlabs_reason": el_error.reason,
                        "piper_ok": False, "piper_error": f"piper module import failed: {e}"})
        raise el_error from e

    try:
        path, size, meta = piper_tts.generate_speech(text, agent_name, output_path=output_path)
    except piper_tts.PiperError as piper_error:
        _log_fallback({"ts": ts, "agent": agent_name, "elevenlabs_reason": el_error.reason,
                        "piper_ok": False, "piper_error": str(piper_error)})
        print(f"[tts] Piper fallback ALSO failed: {piper_error}. No audio produced.", file=sys.stderr)
        raise el_error from piper_error

    meta["fallback_triggered"] = True
    meta["fallback_reason"] = el_error.reason
    _log_fallback({"ts": ts, "agent": agent_name, "elevenlabs_reason": el_error.reason,
                    "piper_ok": True, "piper_latency_ms": meta.get("latency_ms")})
    print(f"[tts] Piper fallback spoke for {agent_name} ({el_error.reason}); "
          f"will retry ElevenLabs next call.", file=sys.stderr)
    return path, size, meta


def main():
    parser = argparse.ArgumentParser(description="Generate speech via ElevenLabs TTS")
    parser.add_argument("text", nargs="?", help="Text to speak (or use --stdin)")
    parser.add_argument("--stdin", action="store_true", help="Read text from stdin")
    parser.add_argument("--voice", help="ElevenLabs voice ID (uses default from config if omitted)")
    parser.add_argument("--model", default=DEFAULT_MODEL, help=f"Model ID (default: {DEFAULT_MODEL})")
    parser.add_argument("--output", "-o", help="Output file path (default: temp file)")
    parser.add_argument("--stability", type=float, default=0.5, help="Voice stability 0-1 (default: 0.5)")
    parser.add_argument("--similarity", type=float, default=0.75, help="Similarity boost 0-1 (default: 0.75)")
    parser.add_argument("--list-voices", action="store_true", help="List available voices and exit")
    parser.add_argument("--json", action="store_true", help="Output as JSON")

    args = parser.parse_args()

    # List voices mode — no Piper fallback for this (nothing to speak), so a
    # missing key is a hard failure here same as always.
    if args.list_voices:
        api_key = get_api_key()
        voices = list_voices(api_key)
        if args.json:
            print(json.dumps([{"id": v["voice_id"], "name": v["name"],
                               "category": v.get("category", "")}
                              for v in voices], indent=2))
        else:
            for v in voices:
                print(f"  {v['voice_id']}  {v['name']}  ({v.get('category', '')})")
        return

    # Get text
    if args.stdin:
        text = sys.stdin.read().strip()
    elif args.text:
        text = args.text
    else:
        parser.error("Provide text as argument or use --stdin")
        return

    if not text:
        parser.error("Text cannot be empty")
        return

    # Resolve voice
    voice_id = args.voice or get_default_voice()
    if not voice_id:
        print("Error: no voice ID provided and no default configured.\n"
              "Use --voice VOICE_ID or set elevenlabs.default_voice in ~/.karakos/elevenlabs.json.\n"
              "Run with --list-voices to see available voices.", file=sys.stderr)
        sys.exit(1)

    # Generate — ElevenLabs first, Piper on failure (see generate_speech_with_fallback).
    # A missing/blocked key doesn't exit here — it's routed into the fallback
    # just like a network error or a 429 would be.
    api_key = get_api_key_or_none()
    try:
        file_path, size_bytes, meta = generate_speech_with_fallback(
            text=text,
            voice_id=voice_id,
            api_key=api_key,
            model_id=args.model,
            stability=args.stability,
            similarity_boost=args.similarity,
            output_path=args.output,
        )
    except ElevenLabsError as e:
        print(f"Error: {e}", file=sys.stderr)
        if args.json:
            print(json.dumps({"success": False, "error": str(e), "reason": e.reason}))
        sys.exit(1)

    if args.json:
        print(json.dumps({
            "success": True,
            "file": file_path,
            "size_bytes": size_bytes,
            "voice_id": voice_id,
            "model_id": args.model,
            "text_length": len(text),
            "character_cost": meta.get("character_cost"),
            "latency_ms": meta.get("latency_ms"),
            "backend_used": meta.get("backend_used", "elevenlabs"),
            "fallback_triggered": meta.get("fallback_triggered", False),
            "fallback_reason": meta.get("fallback_reason"),
        }, indent=2))
    else:
        print(file_path)


if __name__ == "__main__":
    main()
