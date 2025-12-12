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
# Optional: include VibeVoice backend support
WITH_VIBEVOICE=1 ./ensure_venv.sh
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

Both `npm run server` and `npm run start:single` automatically source `.env.local` from the repository root before launching so values such as `TTS_BACKEND=vibevoice` are picked up. When starting the server manually (e.g., `python server.py` or `uvicorn ...`), export any required variables yourself or `set -a; source .env.local; set +a` first.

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

# TTS backend (piper | kokoro | vibevoice). piper is the default.
export TTS_BACKEND=piper
export TTS_VOICE=af_bella
export TTS_LANG=en-us

# Audio transport (websocket | webrtc | dual)
export AUDIO_TRANSPORT_MODE=websocket
# Comma-separated ICE server URLs (empty disables WebRTC)
export WEBRTC_ICE_SERVERS="stun:stun.l.google.com:19302"
# Sample rate for TTS audio sent over WebRTC (typically 48000)
export WEBRTC_OUTPUT_SAMPLE_RATE=48000

# VibeVoice controls (when TTS_BACKEND=vibevoice)
export VIBEVOICE_MODEL_ID="microsoft/VibeVoice-Realtime-0.5B"
export VIBEVOICE_VOICE=Emma
export VIBEVOICE_VOICE_PRESET_DIR=".cache/vibevoice/voices"
export VIBEVOICE_CFG_SCALE=1.5
export VIBEVOICE_DDPM_STEPS=5
```

### Switching TTS Backends

Kokoro remains the default backend. To experiment with the VibeVoice streaming model:

1. Install the optional dependency and voices (one-time):

  ```bash
  cd server
  WITH_VIBEVOICE=1 ./ensure_venv.sh
  # or manually
  source venv/bin/activate
  bash scripts/install_vibevoice.sh
  python scripts/fetch_vibevoice_streaming_voices.py
  ```

  > VibeVoice upstream pins `transformers==4.51.3`, which conflicts with `vllm` (needs `>=4.56`). Our helper installs the repo with `pip --no-deps` and then reapplies the server's `transformers>=4.56,<5` pin. If you install manually, follow the same approach: `pip install --no-deps git+https://github.com/vibevoice-community/VibeVoice.git` and immediately `pip install "transformers>=4.56,<5"`.

2. Point the server to the new backend before launch:

  ```bash
  export TTS_BACKEND=vibevoice
  export VIBEVOICE_VOICE_PRESET_DIR=".cache/vibevoice/voices"  # matches the fetch script default
  python server.py
  ```

`scripts/fetch_vibevoice_streaming_voices.py` downloads the latest streaming presets (`en-Emma_woman.pt`, etc.) and saves them with friendly filenames (e.g., `Emma.pt`) under `.cache/vibevoice/voices` (git-ignored). Provide a different `--dest` or set `VIBEVOICE_VOICE_PRESET_DIR` if you store them elsewhere.

Audio/VAD parameters such as `FRAME_SIZE`, `VAD_PROB_THRESHOLD`, `MIN_UTT_FRAMES`, and `SILENCE_FRAMES_END` are also declared in `config.py` for easy tuning.

### Optional WebRTC audio path

The server now exposes a WebRTC transport for microphone input/output alongside the existing WebSocket PCM stream. By default, sessions continue to stream raw PCM16 audio over `/ws/audio`, but clients can enable WebRTC to gain browser-native echo cancellation and Opus compression:

1. Establish the standard WebSocket connection (`/ws/audio`) to receive a `session_id` and control messages. The server advertises the configured transport mode plus ICE server list in the initial `server_state` payload.
2. Create a WebRTC peer connection in the browser, attach the microphone track, and send the SDP offer to `POST /webrtc/offer` with `{ "session_id": "...", "sdp": "...", "type": "offer" }`.
3. Apply the returned SDP answer to finalize the peer connection. From that point, microphone audio is routed over WebRTC, while JSON events continue flowing over the WebSocket.

Spoken responses stream back over the same transport in use: WebSocket clients continue receiving binary WAV chunks, while WebRTC sessions get audio frames through a dedicated outbound track (resampled to `WEBRTC_OUTPUT_SAMPLE_RATE`). If the WebRTC track fails, the server automatically falls back to WebSocket delivery for that session.

### Installing Piper voices

Piper is the default speech backend and requires a voice model + config pair (`.onnx` + `.onnx.json`). A helper script downloads the default `en_US-amy-medium` voice into the cache directory that the server already expects:

```bash
cd server
source venv/bin/activate
python scripts/fetch_piper_voice.py
```

Use `--remote-prefix` to match the nested Hugging Face path (e.g., `--remote-prefix de/de_DE/kerstin/low/de_DE-kerstin-low`) or `--model-path/--config-path` to pull different voices or save them elsewhere. Once the files exist, the server skips downloads and Piper warm-up succeeds without extra configuration.

### Running tests

The TTS tests invoke the real Piper and Kokoro pipelines (and VibeVoice when its optional assets are available). Piper voices are fetched automatically during `pytest` if the default cache files are missing, so the suite now fails if those downloads cannot complete. VibeVoice coverage is skipped unless `scripts/fetch_vibevoice_streaming_voices.py` has been executed beforehand. Execute the tests from the `server` directory:

```bash
cd server
source venv/bin/activate
pytest
```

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
