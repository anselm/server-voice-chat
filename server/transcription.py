"""Whisper transcription utilities."""

from __future__ import annotations

import numpy as np
import whisper

from config import SAMPLE_RATE, WHISPER_MODEL_ID, LOG_PREFIX

print(f"{LOG_PREFIX} Loading Whisper model '{WHISPER_MODEL_ID}'...")
_whisper_model = whisper.load_model(WHISPER_MODEL_ID)
print(f"{LOG_PREFIX} Whisper model loaded successfully")


def transcribe_audio(audio_int16: np.ndarray, sample_rate: int = SAMPLE_RATE) -> str:
    if sample_rate != SAMPLE_RATE:
        raise ValueError("Whisper requires audio sampled at 16 kHz")

    audio_float32 = audio_int16.astype(np.float32) / 32768.0
    result = _whisper_model.transcribe(audio_float32, language="en", fp16=False)
    return result["text"].strip()
