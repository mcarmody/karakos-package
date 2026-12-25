#!/usr/bin/env python3
"""Render the MANDOS gap-fill phrases to 24 kHz mono PCM16 WAV files.

Reads data/voice/gap-fill-phrases.json (category -> [phrase, ...]; keys that
start with "_" are ignored), renders each phrase once through the desktop TTS
(POST to the TTS gateway's /v1/audio/speech, MANDOS voice) and writes
data/voice/gap-fill/<category>/<slug>.wav plus data/voice/gap-fill/manifest.json
(text, duration, engine per clip). Files already rendered are skipped unless
--force. Run on the desktop; commit the WAVs (the Pi receives them via the
normal repo sync).

Every rendered clip is trimmed of leading and trailing samples below 328
(about -40 dBFS), keeping 20 ms each side. Manifest entries marked "curated"
(hand-picked takes) are kept, and their categories are not re-rendered. The manifest keeps the sfx_* entries
written by bin/render-gap-fill-sfx.py. --takes N renders each phrase N times as
<slug>-take<k>.wav for auditioning; takes are not added to the manifest.

The mirrormere-voice-gateway loads these at request time (MVG_GAP_FILL).
"""
import argparse
import json
import os
import re
import sys
import wave
from array import array
from io import BytesIO
from pathlib import Path
from urllib.request import Request, urlopen

_LIB_DIR = str(Path(os.path.abspath(__file__)).parents[1] / "lib")
if _LIB_DIR not in sys.path:
    sys.path.insert(0, _LIB_DIR)
import paths as _paths  # noqa: E402
import hosts as _hosts  # noqa: E402

WORKSPACE = Path(os.environ.get("KARAKOS_WORKSPACE") or Path(os.path.abspath(__file__)).parents[1])

_gap_fill_ws = Path(os.environ["KARAKOS_WORKSPACE"]) if os.environ.get("KARAKOS_WORKSPACE") else None
PHRASES = (_gap_fill_ws / "data" if _gap_fill_ws else _paths.data()) / "voice" / "gap-fill-phrases.json"
OUT_DIR = (_gap_fill_ws / "data" if _gap_fill_ws else _paths.data()) / "voice" / "gap-fill"
TTS_URL = f"http://{_hosts.ip('pi')}:9098/v1/audio/speech"
RATE = 24000
TRIM_THRESHOLD = 328  # about -40 dBFS on PCM16
TRIM_PAD_MS = 20      # padding kept on each side after trimming


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:60] or "clip"


def load_phrases(path: Path = PHRASES) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    return {k: v for k, v in data.items() if not k.startswith("_") and isinstance(v, list)}


def _lomin_normalize_wav():
    """Return lomin's normalize_wav (audio_utils.py in the pinned lomin checkout).

    LOMIN_DIR is read at call time. Missing audio_utils.py is a RuntimeError,
    not an ImportError, so the message names the directory and the fix.
    """
    lomin_dir = Path(os.environ.get("LOMIN_DIR", str(Path.home() / ".karakos/lomin")))
    if not (lomin_dir / "audio_utils.py").is_file():
        raise RuntimeError(
            f"audio_utils.py not found in LOMIN_DIR={lomin_dir}: run bin/lomin-sync or set LOMIN_DIR"
        )
    if str(lomin_dir) not in sys.path:
        sys.path.insert(0, str(lomin_dir))
    from audio_utils import normalize_wav  # stdlib-only module
    return normalize_wav


def wav_to_pcm24(wav: bytes) -> bytes:
    """Return a 24 kHz mono PCM16 WAV, using lomin's normalizer so the
    clips are exactly the format the hub expects."""
    return _lomin_normalize_wav()(wav)


def trim_silence(wav: bytes) -> bytes:
    """Cut leading and trailing samples below TRIM_THRESHOLD, keeping
    TRIM_PAD_MS of padding on each side. A clip that is all quiet is returned
    unchanged."""
    with wave.open(BytesIO(wav), "rb") as w:
        params = (w.getnchannels(), w.getsampwidth(), w.getframerate())
        samples = array("h")
        samples.frombytes(w.readframes(w.getnframes()))
    if sys.byteorder == "big":
        samples.byteswap()
    loud = [i for i, x in enumerate(samples) if abs(x) >= TRIM_THRESHOLD]
    if not loud:
        return wav
    pad = RATE * TRIM_PAD_MS // 1000
    start = max(0, loud[0] - pad)
    end = min(len(samples), loud[-1] + 1 + pad)
    kept = samples[start:end]
    if sys.byteorder == "big":
        kept.byteswap()
    out = BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(params[0])
        w.setsampwidth(params[1])
        w.setframerate(params[2])
        w.writeframes(kept.tobytes())
    return out.getvalue()


def duration_s(wav: bytes) -> float:
    with wave.open(BytesIO(wav), "rb") as w:
        return round(w.getnframes() / w.getframerate(), 3)


def synth(text: str, url: str, timeout: float) -> tuple[bytes, str]:
    req = Request(url, data=json.dumps({"input": text, "stream": False}).encode(),
                  headers={"Content-Type": "application/json"}, method="POST")
    with urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        engine = resp.headers.get("X-TTS-Engine") or "unknown"
    if not data.startswith(b"RIFF"):
        raise RuntimeError("TTS returned a non-WAV body")
    if engine != "chatterbox":
        raise RuntimeError(f"gateway used engine {engine!r}, not chatterbox")
    return data, engine


def render_takes(phrases: dict, args) -> int:
    """Audition: N takes per phrase, written beside the clips. Nothing goes
    into manifest.json."""
    failed = 0
    for category, lines in phrases.items():
        for text in lines:
            for k in range(1, args.takes + 1):
                rel = f"{category}/{slugify(text)}-take{k}.wav"
                path = args.out / rel
                try:
                    wav, engine = synth(text, args.url, args.timeout)
                    wav = trim_silence(wav_to_pcm24(wav))
                except Exception as exc:
                    print(f"FAIL {rel}: {exc}", file=sys.stderr)
                    failed += 1
                    continue
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(wav)
                print(f"take {path} {duration_s(wav)}s ({engine})")
    return 1 if failed else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--force", action="store_true", help="re-render existing clips")
    ap.add_argument("--url", default=TTS_URL)
    ap.add_argument("--timeout", type=float, default=60)
    ap.add_argument("--phrases", type=Path, default=PHRASES)
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    ap.add_argument("--takes", type=int, default=1,
                    help="audition: render each phrase N times as <slug>-take<k>.wav; "
                         "takes are not added to the manifest (manifest untouched)")
    args = ap.parse_args(argv)
    if args.takes < 1:
        ap.error("--takes must be 1 or more")

    phrases = load_phrases(args.phrases)
    manifest_path = args.out / "manifest.json"
    manifest = {}
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if args.takes > 1:
        return render_takes(phrases, args)
    clips = {}
    for rel, meta in manifest.get("clips", {}).items():
        if meta.get("category", "").startswith("sfx_"):
            clips[rel] = meta  # machine effects belong to render-gap-fill-sfx.py
        elif meta.get("curated"):
            clips[rel] = meta  # hand-picked takes; never re-rendered or dropped
    curated = {meta["category"] for meta in clips.values() if meta.get("curated")}
    rendered = skipped = failed = 0
    for category, lines in phrases.items():
        if category in curated:
            continue  # this category is served by its curated takes
        for text in lines:
            rel = f"{category}/{slugify(text)}.wav"
            path = args.out / rel
            if path.exists() and not args.force:
                prev = manifest.get("clips", {}).get(rel)
                if prev and prev.get("text") == text:
                    clips[rel] = prev
                else:
                    clips[rel] = {"category": category, "text": text,
                                  "duration_s": duration_s(path.read_bytes())}
                skipped += 1
                continue
            try:
                wav, engine = synth(text, args.url, args.timeout)
                wav = trim_silence(wav_to_pcm24(wav))
            except Exception as exc:
                print(f"FAIL {rel}: {exc}", file=sys.stderr)
                failed += 1
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(wav)
            clips[rel] = {"category": category, "text": text,
                          "duration_s": duration_s(wav), "engine": engine}
            rendered += 1
            print(f"ok   {rel} {clips[rel]['duration_s']}s ({engine})")
    manifest = {"sample_rate": RATE, "channels": 1, "sample_width": 2,
                "clips": dict(sorted(clips.items()))}
    args.out.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"rendered={rendered} skipped={skipped} failed={failed} total={len(clips)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
