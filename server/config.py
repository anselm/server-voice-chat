"""Server configuration values and environment overrides."""

from __future__ import annotations

import os

def _normalize_audio_transport(value: str) -> str:
    lowered = value.strip().lower()
    return lowered if lowered in {"websocket", "webrtc", "dual"} else "websocket"

# Audio processing
SAMPLE_RATE = 16000
FRAME_SIZE = 512
PRE_ROLL_FRAMES = 4
MIN_UTT_FRAMES = 40
SILENCE_FRAMES_END = 12
VAD_PROB_THRESHOLD = 0.6

# Whisper configuration
WHISPER_MODEL_ID = os.getenv("WHISPER_MODEL", "base")

# LLM configuration
LLM_MODEL_ID = os.getenv(
    "LLM_MODEL_ID",
    "TinyLlama/TinyLlama-1.1B-Chat-v1.0",
)
LLM_CPU_MODEL_ID = os.getenv(
    "LLM_CPU_MODEL_ID",
    "TinyLlama/TinyLlama-1.1B-Chat-v1.0",
)
LLM_SYSTEM_PROMPT = os.getenv(
    "LLM_SYSTEM_PROMPT",
    "You are a helpful, friendly AI assistant. Provide clear, concise responses.",
)
LLM_TEMPERATURE = float(os.getenv("LLM_TEMPERATURE", "0.7"))
LLM_TOP_P = float(os.getenv("LLM_TOP_P", "0.9"))
LLM_MAX_TOKENS = int(os.getenv("LLM_MAX_TOKENS", "256"))
LLM_MAX_MODEL_LEN = int(os.getenv("LLM_MAX_MODEL_LEN", "2048"))
LLM_BACKEND = os.getenv("LLM_BACKEND", "auto").lower()
HF_TOKEN = os.getenv("HF_TOKEN")

# Misc
LOG_PREFIX = os.getenv("LOG_PREFIX", "[voice-server]")
BARGE_IN_ENABLED = os.getenv("BARGE_IN_ENABLED", "true").lower() not in {"0", "false", "no"}
TTS_ENABLED = os.getenv("TTS_ENABLED", "true").lower() not in {"0", "false", "no"}
TTS_BACKEND = os.getenv("TTS_BACKEND", "piper").strip().lower()
AUDIO_TRANSPORT_MODE = _normalize_audio_transport(os.getenv("AUDIO_TRANSPORT_MODE", "websocket"))
WEBRTC_ICE_SERVERS = [
    server.strip()
    for server in os.getenv("WEBRTC_ICE_SERVERS", "stun:stun.l.google.com:19302").split(",")
    if server.strip()
]
WEBRTC_OUTPUT_SAMPLE_RATE = int(os.getenv("WEBRTC_OUTPUT_SAMPLE_RATE", "48000"))

# Kokoro defaults
TTS_VOICE = os.getenv("TTS_VOICE", "af_bella")
TTS_LANG = os.getenv("TTS_LANG", "en-us")
TTS_SPEED = float(os.getenv("TTS_SPEED", "1.0"))

# Piper defaults
PIPER_MODEL_PATH = os.getenv("PIPER_MODEL_PATH", ".cache/piper/en_US-amy-medium.onnx")
PIPER_CONFIG_PATH = os.getenv("PIPER_CONFIG_PATH", ".cache/piper/en_US-amy-medium.onnx.json")
PIPER_SPEAKER_ID = os.getenv("PIPER_SPEAKER_ID")
PIPER_LENGTH_SCALE = float(os.getenv("PIPER_LENGTH_SCALE", "1.0"))
PIPER_NOISE_SCALE = float(os.getenv("PIPER_NOISE_SCALE", "0.667"))
PIPER_NOISE_W = float(os.getenv("PIPER_NOISE_W", "0.8"))
PIPER_VOLUME = float(os.getenv("PIPER_VOLUME", "1.0"))
PIPER_NORMALIZE_AUDIO = os.getenv("PIPER_NORMALIZE_AUDIO", "true").lower() not in {"0", "false", "no"}
PIPER_ESPEAK_DATA_DIR = os.getenv("PIPER_ESPEAK_DATA_DIR")
PIPER_USE_CUDA = os.getenv("PIPER_USE_CUDA")

# VibeVoice defaults
VIBEVOICE_MODEL_ID = os.getenv("VIBEVOICE_MODEL_ID", "microsoft/VibeVoice-Realtime-0.5B")
VIBEVOICE_VOICE = os.getenv("VIBEVOICE_VOICE", "Emma")
VIBEVOICE_VOICE_PRESET_DIR = os.getenv("VIBEVOICE_VOICE_PRESET_DIR", ".cache/vibevoice/voices")
VIBEVOICE_CFG_SCALE = float(os.getenv("VIBEVOICE_CFG_SCALE", "1.5"))
VIBEVOICE_DDPM_STEPS = int(os.getenv("VIBEVOICE_DDPM_STEPS", "5"))
