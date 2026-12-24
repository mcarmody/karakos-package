#!/usr/bin/env python3
"""Transcribe an audio file with faster-whisper on the Pi (CPU, int8).

Usage: transcribe.py [--model small] [--json] AUDIO_FILE

Accepts anything ffmpeg/PyAV can decode (.ogg opus voice notes,
.m4a, .mp3, .wav). Prints the transcript to stdout; --json adds timing
and per-segment detail. Model files cache under ~/.cache/huggingface.

Model revisions are pinned (2026-09-04). WhisperModel(size) resolves
Systran/faster-whisper-<size> against that repo's floating main, so an
upstream re-tag would change transcription behaviour here silently, with
no diff to show for it. The SHAs below are the revisions already cached
on the Pi and exercised offline. Adding a size means adding its SHA; an
unpinned size still runs and still floats, which is a documented trade
rather than an oversight.
"""

import argparse
import json
import sys
import time
from pathlib import Path

# Revisions verified present in the Pi cache and exercised end to end
# (HF_HUB_OFFLINE=1, load + transcribe) on 2026-09-04.
MODEL_REVISIONS = {
    "base": "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66",
    "small": "536b0662742c02347bc0e980a01041f333bce120",
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("audio", help="path to audio file")
    ap.add_argument("--model", default="small", help="whisper model size (tiny/base/small)")
    ap.add_argument("--json", action="store_true", dest="as_json", help="emit JSON with timings")
    args = ap.parse_args()

    path = Path(args.audio)
    if not path.exists():
        print(f"error: no such file: {path}", file=sys.stderr)
        return 2

    from faster_whisper import WhisperModel

    t0 = time.monotonic()
    model = WhisperModel(
        args.model,
        device="cpu",
        compute_type="int8",
        revision=MODEL_REVISIONS.get(args.model),
    )
    t_load = time.monotonic() - t0

    t1 = time.monotonic()
    segments, info = model.transcribe(str(path), vad_filter=True)
    seg_list = [
        {"start": round(s.start, 2), "end": round(s.end, 2), "text": s.text.strip()}
        for s in segments
    ]
    t_transcribe = time.monotonic() - t1

    text = " ".join(s["text"] for s in seg_list).strip()
    if args.as_json:
        print(
            json.dumps(
                {
                    "text": text,
                    "language": info.language,
                    "language_probability": round(info.language_probability, 3),
                    "duration_s": round(info.duration, 2),
                    "model": args.model,
                    "load_s": round(t_load, 2),
                    "transcribe_s": round(t_transcribe, 2),
                    "segments": seg_list,
                },
                indent=2,
            )
        )
    else:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
