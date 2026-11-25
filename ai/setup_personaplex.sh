#!/usr/bin/env bash
# Installs NVIDIA PersonaPlex 7B (4-bit NF4) dependencies into the OnMyChat Python venv.
# Designed for RTX 5070 12GB (Blackwell) / 12-16GB VRAM GPUs.
set -euo pipefail

VENV_DIR="${VENV_DIR:-/home/alexey/projects/omd/onmychat/venv}"
PIP="${VENV_DIR}/bin/pip"
PYTHON="${VENV_DIR}/bin/python"
SRC_DIR="${PERSONAPLEX_SRC_DIR:-$HOME/.cache/personaplex-bnb-4bit}"
HF_REPO="${VOICE_HF_REPO:-brianmatzelle/personaplex-7b-v1-bnb-4bit}"

if [ ! -x "$PIP" ]; then
  echo "ERROR: venv pip not found at $PIP (override with VENV_DIR=/path/to/venv)" >&2
  exit 1
fi

echo "=== [1/4] Checking GPU & PyTorch in $VENV_DIR ==="
"$PYTHON" -c "import torch; print('PyTorch:', torch.__version__, 'CUDA:', torch.version.cuda, 'GPU:', torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none')"

echo "=== [2/4] Installing bitsandbytes & sentencepiece ==="
"$PIP" install --upgrade bitsandbytes sentencepiece sphn

echo "=== [3/4] Installing PersonaPlex 4-bit moshi runtime ==="
if [ ! -d "$SRC_DIR/.git" ]; then
  GIT_LFS_SKIP_SMUDGE=1 git clone "https://huggingface.co/${HF_REPO}" "$SRC_DIR"
else
  GIT_LFS_SKIP_SMUDGE=1 git -C "$SRC_DIR" pull --ff-only || true
fi

if [ -d "$SRC_DIR/moshi" ]; then
  "$PIP" install --no-deps -e "$SRC_DIR/moshi"
  # Ensure lightweight moshi runtime deps are present without downgrading PyTorch/CUDA
  "$PIP" install einops safetensors sounddevice || true
else
  echo "WARNING: $SRC_DIR/moshi not found; falling back to NVIDIA/personaplex moshi..."
  "$PIP" install "git+https://github.com/NVIDIA/personaplex.git#subdirectory=moshi"
fi

echo "=== [4/4] Verifying imports ==="
"$PYTHON" -c "import moshi, bitsandbytes, sentencepiece, aiortc; print('All PersonaPlex + WebRTC dependencies OK!')"

echo ""
echo "Setup complete!"
echo "Next steps:"
echo "  1. Accept the model license at: https://huggingface.co/nvidia/personaplex-7b-v1"
echo "  2. Export HF_TOKEN=hf_... (or add HF_TOKEN=... to ai/config.ini, or run: ${VENV_DIR}/bin/huggingface-cli login)"
echo "  3. Restart your OnMyChat AI backend (uvicorn) so /ai/voice is active."
echo "  4. Open 'Voice Call' right in your node root next to Autopilot & Admin!"
