Scripts used by the elevenlabs-voice skill's Piper fallback; see core/skills/elevenlabs-voice/SKILL.md.

# Piper TTS — the ElevenLabs fallback

Piper is the ElevenLabs backup. This SKILL.md and the spec are the source of record.

## The rule

**ElevenLabs is always tried first. Piper only speaks when that specific
call fails** — network error, timeout, HTTP error, rate limit (429), or a
missing/blocked API key. Every call reaches for ElevenLabs again next time;
there is no persistent "we're in fallback mode" state. Piper is never
chosen because it's free or fast — only because ElevenLabs just failed.

This is a deliberate contrast with the older chatterbox-tts integration
(deprecated and removed), whose `--backend auto` mode health-checks a local server
*before* deciding which engine to prefer. That's a preference. This isn't.

## Where the logic lives

`skills/elevenlabs-voice/scripts/tts.py` — the ElevenLabs client itself —
imports this skill's `scripts/tts.py` directly (via `importlib`, not
subprocess) and calls it from `generate_speech_with_fallback()` when
`generate_speech()` raises `ElevenLabsError`. Every other caller of the
ElevenLabs script (`voice-relay.py`, and anything else that shells out to
it) gets the fallback for free — nothing else needed to change.

```
generate_speech_with_fallback()
  try generate_speech()                      # ElevenLabs, always first
  except ElevenLabsError as e:
      if not piper fallback enabled: raise e
      agent = resolve_agent_from_voice_id(voice_id)   # via ~/.karakos/elevenlabs.json
      piper_tts.generate_speech(text, agent)          # this skill
      log the switch (stderr + ~/.local/share/amos/tts-fallback.jsonl)
```

## Install

Piper needs its own venv — the system Python here is externally-managed
(PEP 668) and the voice-relay systemd unit intentionally stays stdlib-only,
so Piper doesn't get to leak pip deps into it.

```bash
python3 -m venv ~/.karakos/venvs/piper
~/.karakos/venvs/piper/bin/pip install piper-tts

mkdir -p ~/.karakos/piper-voices
~/.karakos/venvs/piper/bin/python3 -m piper.download_voices \
    --download-dir ~/.karakos/piper-voices en_US-lessac-medium
```

**Pinned voice: `en_US-lessac-medium`.** General-purpose English voice,
~63MB, runs single-digit-to-teens seconds per short phrase on the Pi's CPU
(no GPU). Lives at `~/.karakos/piper-voices/en_US-lessac-medium.onnx{,.json}`.
Both `amos` and `herald` map to this one model for now — Piper doesn't ship
distinct pretrained voices per agent, and this is a rarely-heard fallback,
not a primary voice worth per-agent cloning effort. Revisit if Piper stops
being rare.

Latency is real: expect ~10-15s per short reply on the Pi (mostly
onnxruntime session init, not synthesis). That's the cost of "fallback that
actually works offline," not a bug to chase — this only runs when
ElevenLabs is already down.

## Config: `~/.karakos/piper-tts.json`

```json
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
  "default_voice": "en_US-lessac-medium",
  "fallback": {
    "enabled": true
  }
}
```

Set `fallback.enabled: false` (or `piper.enabled: false`) to disable the
fallback entirely — a failed ElevenLabs call then fails outright, same as
before this build.

## Scripts

| Script | Purpose |
|---|---|
| `scripts/tts.py` | Piper generation — `generate_speech()` (library) / CLI. Outputs mp3 (transcoded from Piper's native WAV via ffmpeg, to match the rest of the pipeline). |
| `scripts/wav_silence_check.py` | Reads real sample amplitude (peak dBFS) from a WAV or any ffmpeg-decodable audio file. Used by `bin/voice-primary-watchdog.sh`'s `probe_silence()` and by the test suite. A valid, well-formed, all-silent clip is **not** a pass. |

Standalone use:

```bash
python3 scripts/tts.py "Hello, this is Amos." --voice amos --json

python3 scripts/wav_silence_check.py /path/to/clip.mp3 --json
# exit 0 = has real audio, 2 = silent/near-silent, 1 = couldn't read it
```

## The silent-WAV watchdog check

Separate concern from the fallback itself, and the more important half:
a TTS backend can return a valid file — right exit code, right size, right
container format — that is total silence. Nothing downstream (the Discord
post, the voice-queue player, cost logging) would notice.

`bin/voice-primary-watchdog.sh`'s `probe_silence()` generates a short canary
phrase through the real production entry point (whichever engine actually
answers — ElevenLabs or Piper) and runs `wav_silence_check.py` against the
result. Throttled to once per `VOICE_WATCHDOG_SILENCE_INTERVAL_H` hours
(default 4) so a 15-minute cron doesn't spend ElevenLabs character quota
checking itself. A silent result pages, same as chatterbox flapping does.

## Testing

`tests/test_piper_tts_fallback.py` — fallback trigger (rate limit, blocked/
missing key, network error, HTTP error), recovery (next call goes back to
ElevenLabs, no sticky state), and the silence detector against a real
generated all-zero WAV fixture plus a real synthesized tone (so the
detector can't just always say "silent"). ElevenLabs and Piper calls are
mocked/faked in these tests — no network, no real TTS latency, no
dependency on Piper actually being installed to run the suite.

```bash
python3 -m pytest tests/test_piper_tts_fallback.py -v
```

## Known limits / follow-ups

- Both agent voices share one Piper model. Fine for a rare fallback; would
  need per-agent reference-quality voices if Piper ever became more than
  that.
- ~10-15s latency per call is the CPU cost of no GPU dependency. Not tuned
  further in this build — a persistent Piper server (avoiding the
  per-invocation onnxruntime session init) is the obvious next step if
  fallback frequency ever justifies it.
- The watchdog's canary probe still spends a few ElevenLabs characters per
  check when ElevenLabs is healthy (~16 chars every `SILENCE_CHECK_INTERVAL_H`
  hours, default 4h → ~100 chars/day). Small relative to a monthly quota, but not zero.
