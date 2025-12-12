#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

PYTHON_BIN="${PYTHON_BIN:-}"
if [ -z "$PYTHON_BIN" ]; then
  PYTHON_BIN="$(command -v python3.12 || command -v python3 || command -v python || true)"
fi

if [ -z "$PYTHON_BIN" ]; then
  echo "[ensure_venv] Error: Python interpreter not found (looking for python3.12, python3, python)." >&2
  exit 1
fi

echo "[ensure_venv] Using Python interpreter: $PYTHON_BIN"

if [ -f venv/bin/python ]; then
  VENV_VERSION="$(venv/bin/python -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
  if [ "$VENV_VERSION" != "3.12" ]; then
    echo "[ensure_venv] Existing venv Python version $VENV_VERSION differs from 3.12; recreating."
    rm -rf venv
  fi
fi

if [ ! -f venv/bin/python ]; then
  echo "[ensure_venv] Creating virtual environment"
  "$PYTHON_BIN" -m venv venv
fi

source venv/bin/activate

python -m pip install --upgrade pip >/dev/null
python -m pip install -r requirements.txt

set +e
python - <<'PY'
import importlib.util
import sys
sys.exit(0 if importlib.util.find_spec("kokoro") else 42)
PY
status=$?
set -e

if [ "$status" -eq 42 ]; then
  echo "[ensure_venv] Installing kokoro-tts"
  python -m pip install kokoro-tts
elif [ "$status" -ne 0 ]; then
  exit "$status"
fi

deactivate

if [ "${WITH_VIBEVOICE:-0}" != "0" ]; then
  echo "[ensure_venv] WITH_VIBEVOICE enabled - installing optional dependencies"
  bash "$SCRIPT_DIR/scripts/install_vibevoice.sh"
  source venv/bin/activate
  python "$SCRIPT_DIR/scripts/fetch_vibevoice_streaming_voices.py"
  deactivate
fi
