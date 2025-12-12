"""Shared helpers for text-to-speech backends."""

from __future__ import annotations

import io
import wave
import numpy as np

DEFAULT_SAMPLE_RATE = 24000


def contains_pronounceable_text(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    return any(ch.isalnum() for ch in stripped)


def to_wav_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    if audio.ndim > 1:
        audio = audio.squeeze()
    audio = np.clip(audio, -1.0, 1.0)
    pcm16 = (audio * 32767).astype(np.int16)

    with io.BytesIO() as buffer:
        with wave.open(buffer, "wb") as wav_file:
            wav_file.setnchannels(1)
            wav_file.setsampwidth(2)
            wav_file.setframerate(sample_rate)
            wav_file.writeframes(pcm16.tobytes())
        return buffer.getvalue()
