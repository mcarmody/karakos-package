---
name: voice-transcribe
description: "Local faster-whisper speech-to-text for ogg, m4a, mp3 or wav files. Use when asked to transcribe audio."
---

# voice-transcribe — local speech-to-text on the Pi

Standalone STT leg for the voice stack (TTS exists via amos-voice-relay;
this is the missing inbound ear — see capability-exploration.md 2026-07-07).
faster-whisper (CTranslate2, int8) on CPU. No cloud, no shared infra.

## Use

```bash
skills/voice-transcribe/.venv/bin/python \
  skills/voice-transcribe/scripts/transcribe.py [--model small] [--json] AUDIO_FILE
```

- Accepts .ogg/opus voice notes, .m4a, .mp3, .wav: anything PyAV decodes.
- `--json` adds language, duration, load/transcribe timings, per-segment text.
- First run per model size downloads the model to `~/.cache/huggingface`
  (small-int8 ≈ 460 MB); subsequent runs load from cache.
- `vad_filter=True` is on: leading/trailing silence and non-speech get dropped.

## Model choice

**Default to `base`** on this Pi. Measured 2026-07-08, idle box, 20s opus
clip (24k, Signal-note-like), spoken English (Iliad passage, ElevenLabs
Amos voice):

| model | load | transcribe | ×real-time | accuracy on the clip |
|---|---|---|---|---|
| base  | 19.0s | 38.2s | ~1.9× | good — "Godess", "greater Achilles" slips |
| small | 18.8s | 77.7s | ~3.9× | near-perfect |

A full 108s clip through `small` while the box was busy building next took
526s — CPU contention roughly doubles it; don't transcribe during builds.

**Correction to the 7/07 survey:** the "1–2s on CPU" claim from the local-
voice-assistant writeups does not hold on this hardware — real numbers are
~2× real-time (`base`) to ~4× (`small`). That kills any conversational use
but is fine for the actual target: async Signal voice-note transcription,
where a 30s note yielding a transcript ~1–2 min later is acceptable. A
persistent worker holding the model in memory would drop the ~19s load from
every run and is the obvious integration shape.

## The eventual integration (NOT wired — needs Herald gate + the principal's nod)

Teach cc-signal-relay (or a sidecar watcher on its attachment dir) to detect
audio attachments, run this script, and inject `[voice-note] <transcript>`
into the message queue. The relay is shared infra — do not hook it without
the gate. This skill is deliberately standalone so the transcriber can be
proven before the integration is proposed.
