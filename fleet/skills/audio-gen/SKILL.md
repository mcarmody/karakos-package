---
name: audio-gen
description: "Generate music or sound effects as WAV on the desktop GPU from a prompt. Use for a music bed, jingle or sound effect; speech is elevenlabs-voice."
---

# Audio generation (music and sound effects)

Local models on the desktop's GPU, inside WSL2. Speech is not this skill
(see `elevenlabs-voice`). No API key; nothing leaves the box except the
one-time model download.

**Desktop WSL only.** It needs the GPU. Do not run it on the Pi.

**Standing authority:** audio generation needs no approval. Generate without asking.

## One-time setup

```bash
bash skills/audio-gen/scripts/setup-audio-gen.sh
```

Creates `~/.venvs/audio-gen` with CUDA torch, transformers, diffusers, scipy and
soundfile. It ends by printing `audio-gen venv ready: <path>`. Run it once per host.

## Examples

Music (8 seconds by default):

```bash
python3 skills/audio-gen/scripts/gen-audio.py --kind music \
  --prompt "upbeat lo-fi producer tag, soft piano and vinyl crackle" \
  --seconds 8 --seed 42 out/tag.wav
```

Sound effect (5 seconds by default):

```bash
python3 skills/audio-gen/scripts/gen-audio.py --kind sfx \
  --prompt "heavy wooden door slamming in an empty stone hall" out/door.wav
```

Usage: `gen-audio.py --kind music|sfx --prompt TEXT [--seconds N] [--seed N] OUT.wav`.
`--seconds` is 1 to 30. OUT must end in `.wav`; its parent directories are created.
On success it prints one line: `wrote OUT (<seconds>s, <kind>)`.

## Exit codes

- `2`: bad arguments. `--seconds` outside 1 to 30, or OUT not ending in `.wav`.
- `3`: venv missing. Run `setup-audio-gen.sh` first.
- `4`: not enough free VRAM. The message reads `not enough free VRAM: need <req> MiB, have <free>`.
  Music needs 4096 MiB free and sfx needs 6144 MiB. The GPU is shared with the principal's
  other work, so the tool never falls back to CPU. Retry when the GPU is idle.

## Models

- Music: `facebook/musicgen-small`.
- Sound effects: `cvssp/audioldm2`.

Both download to the Hugging Face cache (`~/.cache/huggingface`) on first use.
Expect a multi-gigabyte first run. Later runs load from cache.

## Licence: non-commercial only

- The musicgen-small weights are **CC-BY-NC 4.0**.
- The audioldm2 weights are **CC-BY-NC-SA 4.0**.

Output is for non-commercial household use. Do **not** use it in a commercial
product without the principal's word.
