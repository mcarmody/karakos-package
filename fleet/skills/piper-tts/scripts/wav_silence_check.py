#!/usr/bin/env python3
"""
Silent-audio detector — a TTS clip that is a valid, well-formed, entirely
silent WAV must NOT be reported as a success.

A dead TTS backend that still returns HTTP 200 with a correctly-shaped
zero-amplitude WAV passes every check that only looks at exit code, file
existence, or file size. This checks the actual samples.

Works on WAV directly (stdlib `wave`, no deps). Anything else (ElevenLabs's
mp3 output, Piper's transcoded mp3) is decoded to a temp WAV via ffmpeg
first — both TTS engines run through the same amplitude check here.

CLI:
    python3 wav_silence_check.py path/to/clip.mp3 [--threshold-dbfs -50] [--json]
Exit codes: 0 = has real audio, 2 = silent/near-silent, 1 = couldn't read it.
"""

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

# Peak amplitude below this, in dBFS, is treated as silence. Real speech —
# even a quiet clip — has transients well above this; true silence (all-zero
# or dither-noise-floor samples) sits far below it. See tests/ for the
# generated-silent-WAV fixture this threshold is validated against.
DEFAULT_THRESHOLD_DBFS = -50.0

FULL_SCALE_16BIT = 32768.0


class SilenceCheckError(RuntimeError):
    """Couldn't read/decode the audio at all — distinct from "read it, it's silent"."""


def _dbfs(amplitude):
    if amplitude <= 0:
        return -120.0  # sentinel floor for true digital silence (log(0) undefined)
    return 20 * math.log10(amplitude / FULL_SCALE_16BIT)


def _is_wav(path):
    try:
        with open(path, "rb") as f:
            header = f.read(12)
        return len(header) >= 12 and header[0:4] == b"RIFF" and header[8:12] == b"WAVE"
    except OSError:
        return False


def to_wav(path, timeout_s=30):
    """Return a path to a WAV version of `path`, decoding via ffmpeg if needed.

    Returns (wav_path, is_temp) — caller must clean up if is_temp is True.
    """
    if _is_wav(path):
        return path, False

    if not shutil_which("ffmpeg"):
        raise SilenceCheckError("ffmpeg not found — required to decode non-WAV audio for the silence check")

    fd, tmp_wav = tempfile.mkstemp(suffix=".wav", prefix="silence-check-")
    os.close(fd)
    try:
        proc = subprocess.run(
            ["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), tmp_wav],
            capture_output=True, text=True, timeout=timeout_s,
        )
    except subprocess.TimeoutExpired as e:
        _unlink(tmp_wav)
        raise SilenceCheckError(f"ffmpeg decode timed out after {timeout_s}s") from e
    except OSError as e:
        _unlink(tmp_wav)
        raise SilenceCheckError(f"failed to launch ffmpeg: {e}") from e

    if proc.returncode != 0 or not os.path.exists(tmp_wav) or os.path.getsize(tmp_wav) == 0:
        _unlink(tmp_wav)
        raise SilenceCheckError(f"ffmpeg failed to decode {path}: {proc.stderr.strip()[:500]}")

    return tmp_wav, True


def shutil_which(name):
    import shutil
    return shutil.which(name)


def _unlink(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def analyze_wav(wav_path):
    """Read a WAV file's PCM samples and return amplitude stats.

    Only handles integer PCM (8/16/24/32-bit) — what every TTS engine in
    this pipeline (Piper, and ffmpeg-decoded ElevenLabs mp3) produces.
    """
    try:
        with wave.open(str(wav_path), "rb") as w:
            n_channels = w.getnchannels()
            sampwidth = w.getsampwidth()
            n_frames = w.getnframes()
            raw = w.readframes(n_frames)
    except (wave.Error, OSError, EOFError) as e:
        raise SilenceCheckError(f"couldn't read WAV: {e}") from e

    if n_frames == 0 or not raw:
        raise SilenceCheckError("WAV has zero frames")

    if sampwidth != 2:
        # Re-decode to a known-good 16-bit PCM WAV via ffmpeg rather than
        # hand-rolling 8/24/32-bit unpacking.
        if not shutil_which("ffmpeg"):
            raise SilenceCheckError(f"unsupported sample width {sampwidth * 8}-bit and no ffmpeg to renormalize")
        fd, tmp = tempfile.mkstemp(suffix=".wav", prefix="silence-check-norm-")
        os.close(fd)
        try:
            proc = subprocess.run(
                ["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav_path),
                 "-acodec", "pcm_s16le", tmp],
                capture_output=True, text=True, timeout=30,
            )
            if proc.returncode != 0:
                raise SilenceCheckError(f"ffmpeg renormalize failed: {proc.stderr.strip()[:500]}")
            return analyze_wav(tmp)
        finally:
            _unlink(tmp)

    import array
    samples = array.array("h")  # signed 16-bit
    samples.frombytes(raw)
    if n_channels > 1:
        # Mix down: max magnitude across channels per frame is enough for a
        # silence check (we don't need faithful downmix, just "is there
        # anything here").
        mixed = array.array("h", (0,)) * (len(samples) // n_channels)
        for i in range(len(mixed)):
            frame = samples[i * n_channels:(i + 1) * n_channels]
            mixed[i] = max(frame, key=abs)
        samples = mixed

    if not samples:
        raise SilenceCheckError("WAV decoded to zero samples")

    n = len(samples)
    peak = max(abs(s) for s in samples)
    sum_sq = sum(s * s for s in samples)
    rms = math.sqrt(sum_sq / n)

    return {
        "n_samples": n,
        "peak": peak,
        "rms": rms,
        "peak_dbfs": round(_dbfs(peak), 1),
        "rms_dbfs": round(_dbfs(rms), 1),
    }


def is_silent(path, threshold_dbfs=DEFAULT_THRESHOLD_DBFS):
    """Return (silent: bool, stats: dict). Raises SilenceCheckError if unreadable.

    `path` may be any format ffmpeg can decode (mp3, wav, ...) — non-WAV
    input is transcoded to WAV first. Silence is judged on peak amplitude:
    real speech, even quiet, produces transients well above the noise floor
    that a genuinely silent (or all-zero) clip cannot.
    """
    wav_path, is_temp = to_wav(path)
    try:
        stats = analyze_wav(wav_path)
    finally:
        if is_temp:
            _unlink(wav_path)

    silent = stats["peak_dbfs"] <= threshold_dbfs
    stats["threshold_dbfs"] = threshold_dbfs
    stats["silent"] = silent
    return silent, stats


def main():
    parser = argparse.ArgumentParser(description="Detect a silent/near-silent TTS audio clip")
    parser.add_argument("path", help="Path to audio file (wav, mp3, ...)")
    parser.add_argument("--threshold-dbfs", type=float, default=DEFAULT_THRESHOLD_DBFS,
                        help=f"Peak dBFS at/below which audio is 'silent' (default: {DEFAULT_THRESHOLD_DBFS})")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()

    if not os.path.exists(args.path):
        print(f"Error: file not found: {args.path}", file=sys.stderr)
        sys.exit(1)

    try:
        silent, stats = is_silent(args.path, threshold_dbfs=args.threshold_dbfs)
    except SilenceCheckError as e:
        print(f"Error: {e}", file=sys.stderr)
        if args.json:
            print(json.dumps({"error": str(e)}))
        sys.exit(1)

    if args.json:
        print(json.dumps(stats, indent=2))
    else:
        verdict = "SILENT" if silent else "ok"
        print(f"{verdict}: peak {stats['peak_dbfs']}dBFS, rms {stats['rms_dbfs']}dBFS "
              f"(threshold {stats['threshold_dbfs']}dBFS)")

    sys.exit(2 if silent else 0)


if __name__ == "__main__":
    main()
