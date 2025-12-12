#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SERVER_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
VENV_DIR="${VENV_DIR:-$SERVER_ROOT/venv}"

if [ ! -d "$VENV_DIR/bin" ]; then
  echo "[install_vibevoice] Virtual environment not found at $VENV_DIR" >&2
  exit 1
fi

source "$VENV_DIR/bin/activate"

VIBEVOICE_REPO="${VIBEVOICE_REPO:-https://github.com/vibevoice-community/VibeVoice.git}"
VIBEVOICE_REF="${VIBEVOICE_REF:-main}"

echo "[install_vibevoice] Installing VibeVoice ($VIBEVOICE_REPO@$VIBEVOICE_REF)"
pip install --upgrade pip >/dev/null
# Install the VibeVoice package without pulling its pinned deps (they conflict with vLLM requirements)
pip install --no-deps "git+$VIBEVOICE_REPO@$VIBEVOICE_REF#egg=vibevoice" >/dev/null
# Reinstall transformers to satisfy vLLM constraints
pip install "transformers>=4.56.0,<5" >/dev/null

deactivate
