"""Deprecated TTS orchestrator. Prefer backend-specific modules."""

from __future__ import annotations

import logging
import warnings
from typing import Tuple

from config import LOG_PREFIX, TTS_BACKEND, TTS_ENABLED
from tts_common import DEFAULT_SAMPLE_RATE as _DEFAULT_SAMPLE_RATE, contains_pronounceable_text

import tts_kokoro
import tts_piper
import tts_vibevoice

logger = logging.getLogger("voice_server")

DEFAULT_SAMPLE_RATE = _DEFAULT_SAMPLE_RATE

warnings.filterwarnings(
    "ignore",
    message=".*copying from a non-meta parameter.*",
    category=UserWarning,
)
warnings.warn(
    "`tts.py` is deprecated; use tts_piper/tts_kokoro/tts_vibevoice directly",
    DeprecationWarning,
    stacklevel=2,
)


def is_tts_enabled() -> bool:
    if not TTS_ENABLED:
        return False
    if TTS_BACKEND == "piper":
        return tts_piper.is_available()
    if TTS_BACKEND == "vibevoice":
        return tts_vibevoice.is_available()
    return tts_kokoro.is_available()


def warm_tts() -> None:
    if not is_tts_enabled():
        return
    if TTS_BACKEND == "piper":
        tts_piper.warm()
        return
    if TTS_BACKEND == "vibevoice":
        tts_vibevoice.warm()
        return
    tts_kokoro.warm()


def synthesize_speech(text: str) -> Tuple[bytes, int]:
    if not contains_pronounceable_text(text):
        logger.debug(
            "%s Skipping synthesis for non-pronounceable fragment (len=%d)",
            LOG_PREFIX,
            len(text),
        )
        return b"", 0

    if not is_tts_enabled():
        raise RuntimeError("TTS requested but disabled")

    if TTS_BACKEND == "piper":
        return tts_piper.synthesize(text)
    if TTS_BACKEND == "vibevoice":
        return tts_vibevoice.synthesize(text)
    return tts_kokoro.synthesize(text)
