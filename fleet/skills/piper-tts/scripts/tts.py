#!/usr/bin/env python3
"""
Piper TTS — local, offline text-to-speech (CPU, no GPU/network dependency).

Standalone entry point:
    python3 tts.py "Hello, this is Amos." [--voice amos|herald] [--output path.mp3] [--json]

Also imported directly by skills/elevenlabs-voice/scripts/tts.py as the
automatic fallback when ElevenLabs errors, times out, or is rate limited.
Piper is never a preference: nothing here
does a health-check-before-choosing dance like chatterbox-tts's --backend
auto; callers decide whether to use Piper, this module just runs it.

Config: ~/.karakos/piper-tts.json
{
  "piper": {
    "enabled": true,
    "binary": "~/.karakos/venvs/piper/bin/piper",
    "voices_dir": "~/.karakos/piper-voices",
    "timeout_s": 45
  },
  "voice_mapping": {
    "amos": "en_US-lessac-medium",
    "herald": "en_US-lessac-medium"
  },
  "default_voice": "en_US-lessac-medium"
}

Pinned voice model: en_US-lessac-medium (Piper's standard general-purpose
English voice — mid-size, runs in single-digit seconds on the Pi's CPU).
Downloaded to ~/.karakos/piper-voices/en_US-lessac-medium.onnx{,.json} via:
    <venv>/bin/python3 -m piper.download_voices \
        --download-dir ~/.karakos/piper-voices en_US-lessac-medium

Both agent voices are mapped to the same model for now — Piper doesn't ship
distinct pretrained Amos/Herald voices, and this is a fallback path (heard
rarely, when ElevenLabs is down), not a primary voice worth per-agent
cloning effort. Revisit if Piper stops being rare.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CONFIG_PATH = Path.home() / ".karakos" / "piper-tts.json"

DEFAULT_CONFIG = {
    "piper": {
        "enabled": True,
        "binary": str(Path.home() / ".karakos" / "venvs" / "piper" / "bin" / "piper"),
        "voices_dir": str(Path.home() / ".karakos" / "piper-voices"),
        "timeout_s": 45,
    },
    "voice_mapping": {
        "amos": "en_US-lessac-medium",
        "herald": "en_US-lessac-medium",
    },
    "default_voice": "en_US-lessac-medium",
}


class PiperError(RuntimeError):
    """Piper generation failed — caller (elevenlabs tts.py) may or may not care."""


def load_config():
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH) as f:
                cfg = json.load(f)
            merged = {**DEFAULT_CONFIG, **cfg}
            merged["piper"] = {**DEFAULT_CONFIG["piper"], **cfg.get("piper", {})}
            merged["voice_mapping"] = {**DEFAULT_CONFIG["voice_mapping"], **cfg.get("voice_mapping", {})}
            return merged
        except (json.JSONDecodeError, OSError):
            pass
    return json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy


def resolve_voice_model(voice_name, config):
    """Map an agent name (or a raw Piper voice name) to a model basename."""
    mapping = config.get("voice_mapping", {})
    if voice_name in mapping:
        return mapping[voice_name]
    # Already a model name (e.g. "en_US-lessac-medium") or unknown agent —
    # fall through to the configured default rather than guessing further.
    return config.get("default_voice", "en_US-lessac-medium")


def is_available(config=None):
    """True if the Piper binary and the pinned voice model are both present."""
    config = config or load_config()
    piper_cfg = config.get("piper", {})
    if not piper_cfg.get("enabled", True):
        return False
    binary = os.path.expanduser(piper_cfg.get("binary", ""))
    if not (binary and os.path.exists(binary)):
        return False
    voices_dir = Path(os.path.expanduser(piper_cfg.get("voices_dir", "")))
    model = resolve_voice_model(config.get("default_voice", "en_US-lessac-medium"), config)
    return (voices_dir / f"{model}.onnx").exists()


def generate_speech(text, voice_name, config=None, output_path=None):
    """Generate speech via local Piper. Returns (mp3_path, size_bytes, meta).

    Raises PiperError on any failure — binary missing, model missing, the
    piper subprocess failing, timing out, or producing an empty/unreadable
    file. Never sys.exit()s: this is called as a library from the ElevenLabs
    fallback path as well as run standalone.
    """
    config = config or load_config()
    piper_cfg = config.get("piper", {})
    if not piper_cfg.get("enabled", True):
        raise PiperError("piper disabled in config")

    binary = os.path.expanduser(piper_cfg.get("binary", ""))
    if not binary or not os.path.exists(binary):
        raise PiperError(f"piper binary not found at {binary!r} — see skills/elevenlabs-voice/SKILL.md (Offline fallback: Piper)")

    voices_dir = Path(os.path.expanduser(piper_cfg.get("voices_dir", "")))
    model_name = resolve_voice_model(voice_name, config)
    model_path = voices_dir / f"{model_name}.onnx"
    config_json_path = voices_dir / f"{model_name}.onnx.json"
    if not model_path.exists():
        raise PiperError(f"piper voice model not found: {model_path}")

    timeout_s = piper_cfg.get("timeout_s", 45)

    tmp_wav_fd, tmp_wav = tempfile.mkstemp(suffix=".wav", prefix="amos-piper-")
    os.close(tmp_wav_fd)

    t0 = time.monotonic()
    try:
        cmd = [binary, "-m", str(model_path), "-f", tmp_wav]
        if config_json_path.exists():
            cmd += ["-c", str(config_json_path)]
        proc = subprocess.run(
            cmd,
            input=text,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as e:
        _cleanup(tmp_wav)
        raise PiperError(f"piper timed out after {timeout_s}s") from e
    except OSError as e:
        _cleanup(tmp_wav)
        raise PiperError(f"failed to launch piper: {e}") from e

    if proc.returncode != 0:
        _cleanup(tmp_wav)
        raise PiperError(f"piper exited {proc.returncode}: {proc.stderr.strip()[:500]}")

    if not os.path.exists(tmp_wav) or os.path.getsize(tmp_wav) == 0:
        _cleanup(tmp_wav)
        raise PiperError("piper produced no audio output")

    latency_ms = int((time.monotonic() - t0) * 1000)

    # Transcode to mp3 so Piper output matches what the rest of the voice
    # pipeline expects (post_audio.py posts audio/mpeg; cost logging, the
    # voice-queue extension filter, etc. all assume .mp3 alongside .wav).
    out_path = output_path or _tempfile_mp3()
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        ff = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", tmp_wav, str(out)],
            capture_output=True, text=True, timeout=30,
        )
        if ff.returncode != 0 or not out.exists() or out.stat().st_size == 0:
            raise PiperError(f"ffmpeg transcode failed: {ff.stderr.strip()[:500]}")
    except FileNotFoundError as e:
        raise PiperError("ffmpeg not found — required to transcode piper wav to mp3") from e
    except subprocess.TimeoutExpired as e:
        raise PiperError("ffmpeg transcode timed out") from e
    finally:
        _cleanup(tmp_wav)

    size_bytes = out.stat().st_size
    meta = {
        "backend_used": "piper",
        "latency_ms": latency_ms,
        "voice_model": model_name,
    }
    return str(out), size_bytes, meta


def _tempfile_mp3():
    fd, tmp = tempfile.mkstemp(suffix=".mp3", prefix="amos-tts-")
    os.close(fd)
    os.unlink(tmp)  # ffmpeg wants to create the file itself
    return tmp


def _cleanup(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def main():
    parser = argparse.ArgumentParser(description="Generate speech via local Piper TTS")
    parser.add_argument("text", nargs="?", help="Text to speak (or use --stdin)")
    parser.add_argument("--stdin", action="store_true", help="Read text from stdin")
    parser.add_argument("--voice", default="amos", help="Agent name or Piper voice model (default: amos)")
    parser.add_argument("--output", "-o", help="Output file path (default: temp file)")
    parser.add_argument("--json", action="store_true", help="Output as JSON")
    args = parser.parse_args()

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

    try:
        file_path, size_bytes, meta = generate_speech(text, args.voice, output_path=args.output)
    except PiperError as e:
        print(f"Error: {e}", file=sys.stderr)
        if args.json:
            print(json.dumps({"success": False, "error": str(e)}))
        sys.exit(1)

    if args.json:
        print(json.dumps({
            "success": True,
            "file": file_path,
            "size_bytes": size_bytes,
            "voice_id": args.voice,
            "backend_used": "piper",
            "latency_ms": meta.get("latency_ms"),
            "text_length": len(text),
        }, indent=2))
    else:
        print(file_path)


if __name__ == "__main__":
    main()
