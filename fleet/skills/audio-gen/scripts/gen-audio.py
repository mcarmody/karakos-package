#!/usr/bin/env python3
"""Generate music or sound effects from a text prompt, on the desktop GPU, locally.

    gen-audio.py --kind music|sfx --prompt TEXT [--seconds N] [--seed N] OUT.wav

Models (no API key; weights cached in the Hugging Face cache on first use):
    music  facebook/musicgen-small (MusicGen, CC-BY-NC 4.0)
    sfx    cvssp/audioldm2 (AudioLDM 2, CC-BY-NC-SA 4.0)
Non-commercial household use only.

Runs only inside ~/.venvs/audio-gen (see setup-audio-gen.sh); re-execs into it.
Refuses to run when the GPU has too little free VRAM. Never falls back to CPU.

Exit codes: 0 ok, 2 bad arguments, 3 venv missing, 4 not enough free VRAM.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

DEFAULT_SECONDS = {"music": 8.0, "sfx": 5.0}
MIN_SECONDS = 1.0
MAX_SECONDS = 30.0
REQUIRED_VRAM_MIB = {"music": 4096, "sfx": 6144}
MUSIC_MODEL = "facebook/musicgen-small"
SFX_MODEL = "cvssp/audioldm2"
SFX_SAMPLE_RATE = 16000
SMI_WSL = "/usr/lib/wsl/lib/nvidia-smi"


def ensure_venv():
    """Re-exec into ~/.venvs/audio-gen if we are not already running inside it."""
    venv = Path.home() / ".venvs" / "audio-gen"
    if os.path.realpath(sys.prefix) == os.path.realpath(venv):
        return
    venv_py = venv / "bin" / "python"
    if not venv_py.exists():
        print("run skills/audio-gen/scripts/setup-audio-gen.sh first", file=sys.stderr)
        sys.exit(3)
    os.execv(str(venv_py), [str(venv_py), os.path.abspath(sys.argv[0]), *sys.argv[1:]])


def free_vram_mib():
    """Free GPU memory in MiB, or None if it cannot be read."""
    exe = SMI_WSL if os.path.exists(SMI_WSL) else "nvidia-smi"
    try:
        out = subprocess.run(
            [exe, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, check=True,
        ).stdout
        return int(out.splitlines()[0].strip())
    except (subprocess.CalledProcessError, FileNotFoundError, ValueError, IndexError, OSError):
        return None


def generate_music(prompt, seconds, seed, out):
    import torch
    import scipy.io.wavfile
    from transformers import AutoProcessor, MusicgenForConditionalGeneration

    if seed is not None:
        torch.manual_seed(seed)
    processor = AutoProcessor.from_pretrained(MUSIC_MODEL)
    model = MusicgenForConditionalGeneration.from_pretrained(MUSIC_MODEL).to("cuda")
    inputs = processor(text=[prompt], padding=True, return_tensors="pt").to("cuda")
    audio = model.generate(**inputs, do_sample=True, max_new_tokens=int(seconds * 50))
    rate = model.config.audio_encoder.sampling_rate
    scipy.io.wavfile.write(out, rate=rate, data=audio[0, 0].cpu().numpy())
    del model
    torch.cuda.empty_cache()
    print(f"wrote {out} ({seconds:g}s, music)")


def generate_sfx(prompt, seconds, seed, out):
    import torch
    import scipy.io.wavfile
    from diffusers import AudioLDM2Pipeline

    pipe = AudioLDM2Pipeline.from_pretrained(SFX_MODEL, torch_dtype=torch.float16).to("cuda")
    kwargs = {}
    if seed is not None:
        kwargs["generator"] = torch.Generator("cuda").manual_seed(seed)
    audios = pipe(
        prompt, num_inference_steps=100, audio_length_in_s=seconds, **kwargs
    ).audios
    scipy.io.wavfile.write(out, rate=SFX_SAMPLE_RATE, data=audios[0])
    del pipe
    torch.cuda.empty_cache()
    print(f"wrote {out} ({seconds:g}s, sfx)")


def build_parser():
    p = argparse.ArgumentParser(description="Generate music or a sound effect to a WAV file.")
    p.add_argument("--kind", choices=["music", "sfx"], required=True)
    p.add_argument("--prompt", required=True)
    p.add_argument("--seconds", type=float, default=None,
                   help="length in seconds, 1-30 (default 8 music, 5 sfx)")
    p.add_argument("--seed", type=int, default=None)
    p.add_argument("out", metavar="OUT.wav")
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)

    seconds = args.seconds if args.seconds is not None else DEFAULT_SECONDS[args.kind]
    if not MIN_SECONDS <= seconds <= MAX_SECONDS:
        parser.error(f"--seconds must be between {MIN_SECONDS:g} and {MAX_SECONDS:g} (got {seconds:g})")
    if not args.out.endswith(".wav"):
        parser.error("OUT must end in .wav")

    ensure_venv()

    need = REQUIRED_VRAM_MIB[args.kind]
    free = free_vram_mib()
    if free is None or free < need:
        print(f"not enough free VRAM: need {need} MiB, have {free}", file=sys.stderr)
        sys.exit(4)

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    if args.kind == "music":
        generate_music(args.prompt, seconds, args.seed, args.out)
    else:
        generate_sfx(args.prompt, seconds, args.seed, args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
