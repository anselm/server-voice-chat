# Voice Conversation Server

FastAPI WebSocket backend for streaming voice conversations with Silero VAD, Whisper transcription, and vLLM-powered assistant replies.
- Configurable vLLM completions with TinyLlama as the default open model
- Typed message echoing so text input receives immediate acknowledgements
- Per-session state with automatic session identifiers and lightweight memory usage

## Requirements

- Python 3.12 (earlier 3.9-3.11 work but Kokoro TTS requires ≤3.12; use 3.12 for full feature set)
- Virtual environment (recommended)
- PyTorch + Torchaudio (installed via `requirements.txt`)
- Network access to download Whisper and Silero weights on first run
- Optional Hugging Face token for gated LLM models

## Setup

# ensure python3.12 is installed (e.g. via pyenv, Homebrew, or system packages)

```bash
cd server
python3.12 -m venv venv
source venv/bin/activate  # macOS/Linux
pip install -r requirements.txt
```

From the project root you can run the helper script instead:
```bash
npm run install:server
```

The first startup will download the Silero VAD weights (~2 MB) and the selected Whisper checkpoint.

## Running

```bash
cd server
source venv/bin/activate
python server.py
# or
uvicorn app:app --host 0.0.0.0 --port 8080
```

From the repository root you can also run:
```bash
npm run server
```

The service listens on `ws://0.0.0.0:8080/ws/audio` and exposes `http://0.0.0.0:8080/health` for readiness checks.

To serve the compiled client from the same process, build the frontend first:

```bash
npm run build:client
```

Once built, visiting `http://0.0.0.0:8080/` loads the static SPA bundled in `client/dist`. Asset requests (e.g., `/assets/*.js`) are handled automatically by FastAPI.

## Message Flow

```json
{
  "type": "session",
  "session_id": "abc123"
}
{
  "type": "utterance",
  "session_id": "abc123",
  "utterance_id": 4,
  "num_samples": 29440,
  "duration_seconds": 1.84,
  "sample_rate": 16000
}
{
  "type": "transcription",
  "session_id": "abc123",
  "utterance_id": 4,
  "text": "hello there"
}
{
  "type": "llm_response",
  "session_id": "abc123",
  "utterance_id": 4,
  "text": "Hi! How can I help you today?"
}
{
  "type": "text",
  "session_id": "abc123",
  "text": "Server received: thanks!"
}
```

- Audio frames must be mono PCM16 at 16 kHz.
- Typed messages are JSON text frames with `{ "type": "text", "text": "..." }`.

## Module Overview

- `app.py` – FastAPI wiring, WebSocket loop, transcription + LLM orchestration
- `config.py` – Central configuration with environment-variable overrides
- `vad.py` – Silero VAD loader and `UtteranceDetector`
- `transcription.py` – Whisper model loading and transcription helper
- `llm.py` – LLM loader (vLLM on GPU, transformers fallback on CPU)
- `server.py` – Minimal Uvicorn entry point

## Configuration

All runtime settings are defined in `config.py` and can be overridden with environment variables:

```bash
# Whisper model variant (tiny, base, small, medium, large-v2, etc.)
export WHISPER_MODEL=base

# vLLM model ID (defaults to TinyLlama to avoid auth requirements)
export LLM_MODEL_ID="TinyLlama/TinyLlama-1.1B-Chat-v1.0"

# Optional CPU-friendly model when GPUs are unavailable
export LLM_CPU_MODEL_ID="TinyLlama/TinyLlama-1.1B-Chat-v1.0"

# Backend selection: auto | vllm | transformers
export LLM_BACKEND=auto

# Optional Hugging Face token for gated models like Meta-Llama-3.2
export HF_TOKEN="hf_xxx"

# Sampling controls
export LLM_TEMPERATURE=0.7
export LLM_TOP_P=0.9
export LLM_MAX_TOKENS=256
# Disable Kokoro speech synthesis if needed (enabled by default)
# export TTS_ENABLED=false
```

Audio/VAD parameters such as `FRAME_SIZE`, `VAD_PROB_THRESHOLD`, `MIN_UTT_FRAMES`, and `SILENCE_FRAMES_END` are also declared in `config.py` for easy tuning.

## Choosing an LLM

- The default `TinyLlama/TinyLlama-1.1B-Chat-v1.0` model runs without authentication.
- To use a gated model (e.g., `meta-llama/Meta-Llama-3.2-3B-Instruct`), export `HF_TOKEN` with a valid Hugging Face access token before launching the server.
- Adjust `LLM_MAX_MODEL_LEN` if you pick a model with a larger context window.
- Without an NVIDIA GPU, the server automatically switches to the transformers backend on CPU and can optionally use `LLM_CPU_MODEL_ID` for a lighter-weight model. Force GPU usage (when supported) with `LLM_BACKEND=vllm`.

## Troubleshooting

- **Model download fails**: Clear the cache (`rm -rf ~/.cache/torch/hub/snakers4_silero-vad_master`) and restart.
- **HF authentication error**: Ensure `HF_TOKEN` is exported and grants read access to the desired model.
- **Torchaudio not found**: Activate your virtual environment and reinstall `requirements.txt`.
- **High latency**: Reduce `LLM_MAX_TOKENS` or switch to a smaller Whisper model.

## Development Tips

- Set `LOG_PREFIX` or adjust FastAPI logging to surface diagnostic information.
- Unit-test `UtteranceDetector.process_samples` by replaying recorded audio frames to validate VAD tuning.

MIT License
