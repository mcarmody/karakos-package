#!/usr/bin/env bash
# One-time setup for skills/audio-gen: a venv with CUDA torch, musicgen and audioldm2 deps.
# Run on the desktop (WSL2, CUDA GPU). Downloads nothing beyond pip packages; models
# are fetched by gen-audio.py on first use.
set -euo pipefail

VENV="$HOME/.venvs/audio-gen"

if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv "$VENV"
fi

"$VENV/bin/pip" install --upgrade pip
"$VENV/bin/pip" install torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cu121
"$VENV/bin/pip" install "transformers>=4.45,<5" "diffusers>=0.31,<1" "accelerate>=1.0" scipy soundfile
"$VENV/bin/python" -c "import torch; assert torch.cuda.is_available(), 'CUDA not visible'; print(torch.cuda.get_device_name(0))"

echo "audio-gen venv ready: $VENV"
