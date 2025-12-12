"""Piper backend integration."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any, Tuple

import numpy as np
import torch

from config import (
    LOG_PREFIX,
    PIPER_CONFIG_PATH,
    PIPER_ESPEAK_DATA_DIR,
    PIPER_LENGTH_SCALE,
    PIPER_MODEL_PATH,
    PIPER_NOISE_SCALE,
    PIPER_NOISE_W,
    PIPER_NORMALIZE_AUDIO,
    PIPER_SPEAKER_ID,
    PIPER_USE_CUDA,
    PIPER_VOLUME,
    TTS_BACKEND,
    TTS_ENABLED,
)
from tts_common import DEFAULT_SAMPLE_RATE, to_wav_bytes

logger = logging.getLogger("voice_server")

try:
    from piper import PiperVoice  # type: ignore
    from piper.config import SynthesisConfig  # type: ignore
except Exception as exc:  # pragma: no cover - optional dependency
    PiperVoice = None  # type: ignore[assignment]
    SynthesisConfig = None  # type: ignore[assignment]
    _PIPER_IMPORT_ERROR: Exception | None = exc
    logger.error("%s Failed to import Piper TTS runtime: %s", LOG_PREFIX, exc)
    if TTS_ENABLED and TTS_BACKEND == "piper":
        logger.critical(
            "%s Piper backend requested but dependency import failed; exiting",
            LOG_PREFIX,
        )
        raise SystemExit(1) from exc
else:
    _PIPER_IMPORT_ERROR = None

_SERVER_ROOT = Path(__file__).resolve().parent


@dataclass
class _PiperRuntime:
    voice: Any
    sample_rate: int


_piper_runtime: _PiperRuntime | None = None
_piper_lock = Lock()


def is_available() -> bool:
    return PiperVoice is not None and _PIPER_IMPORT_ERROR is None


def warm() -> None:
    if not is_available():
        return
    _load_piper_runtime()


def synthesize(text: str) -> Tuple[bytes, int]:
    runtime = _load_piper_runtime()
    syn_config = _get_piper_synthesis_config()

    logger.info(
        "%s Generating Piper speech (len=%d chars, model=%s)",
        LOG_PREFIX,
        len(text),
        PIPER_MODEL_PATH,
    )

    start = time.perf_counter()
    chunks = list(runtime.voice.synthesize(text, syn_config))

    if not chunks:
        logger.warning("%s Piper returned no audio chunks", LOG_PREFIX)
        return b"", 0

    sample_rate = getattr(chunks[0], "sample_rate", None) or runtime.sample_rate or DEFAULT_SAMPLE_RATE
    audio_segments = [_chunk_to_audio(chunk) for chunk in chunks]
    audio_np = np.concatenate(audio_segments) if len(audio_segments) > 1 else audio_segments[0]

    wav_bytes = to_wav_bytes(audio_np, sample_rate)
    duration_seconds = audio_np.shape[0] / float(sample_rate)
    elapsed = time.perf_counter() - start

    logger.info(
        "%s Piper speech ready (chunks=%d, samples=%d, sr=%d, duration=%.2fs, generation=%.2fs)",
        LOG_PREFIX,
        len(chunks),
        audio_np.shape[0],
        sample_rate,
        duration_seconds,
        elapsed,
    )
    return wav_bytes, sample_rate


def _load_piper_runtime() -> _PiperRuntime:
    if not is_available():
        raise RuntimeError(
            "Piper backend requested but dependencies are missing. Run pip install piper-tts",
        )

    global _piper_runtime
    if _piper_runtime is not None:
        return _piper_runtime

    with _piper_lock:
        if _piper_runtime is not None:
            return _piper_runtime

        model_path = _resolve_existing_path("Piper model", PIPER_MODEL_PATH)
        config_fallback = [model_path.with_suffix(model_path.suffix + ".json")]
        config_path = _resolve_existing_path(
            "Piper config",
            PIPER_CONFIG_PATH,
            config_fallback,
        )

        logger.info(
            "%s Loading Piper runtime (model=%s, config=%s)",
            LOG_PREFIX,
            model_path,
            config_path,
        )

        load_kwargs: dict[str, Any] = {"use_cuda": _should_use_piper_cuda()}
        if PIPER_ESPEAK_DATA_DIR:
            load_kwargs["espeak_data_dir"] = Path(PIPER_ESPEAK_DATA_DIR).expanduser()

        voice = PiperVoice.load(
            model_path,
            config_path,
            **load_kwargs,
        )

        sample_rate = getattr(voice, "sample_rate", DEFAULT_SAMPLE_RATE)
        _piper_runtime = _PiperRuntime(voice=voice, sample_rate=int(sample_rate))
        return _piper_runtime


def _should_use_piper_cuda() -> bool:
    if not torch.cuda.is_available():
        return False
    if not PIPER_USE_CUDA:
        return True
    return PIPER_USE_CUDA.strip().lower() not in {"0", "false", "no"}


def _get_piper_synthesis_config() -> "SynthesisConfig | None":
    if SynthesisConfig is None:
        return None
    speaker_id = int(PIPER_SPEAKER_ID) if PIPER_SPEAKER_ID else None
    return SynthesisConfig(
        speaker_id=speaker_id,
        length_scale=PIPER_LENGTH_SCALE,
        noise_scale=PIPER_NOISE_SCALE,
        noise_w_scale=PIPER_NOISE_W,
        normalize_audio=PIPER_NORMALIZE_AUDIO,
        volume=PIPER_VOLUME,
    )


def _resolve_existing_path(label: str, configured_path: str | None, fallback: list[Path] | None = None) -> Path:
    candidates: list[Path] = []
    if configured_path:
        raw_path = Path(configured_path).expanduser()
        if raw_path.is_absolute():
            candidates.append(raw_path)
        else:
            candidates.extend([_SERVER_ROOT / raw_path, raw_path])
    if fallback:
        candidates.extend(fallback)

    for candidate in candidates:
        if candidate.exists():
            return candidate

    searched = ", ".join(str(path) for path in candidates) or configured_path or "<unspecified>"
    raise FileNotFoundError(f"{label} not found. Checked: {searched}")


def _chunk_to_audio(chunk: Any) -> np.ndarray:
    float_audio = getattr(chunk, "audio_float_array", None)
    if float_audio is None:
        int16_audio = getattr(chunk, "_audio_int16_array", None)
        if int16_audio is not None:
            float_audio = int16_audio.astype(np.float32) / 32767.0
        else:
            byte_audio = getattr(chunk, "_audio_int16_bytes", None)
            if byte_audio:
                int16_audio = np.frombuffer(byte_audio, dtype=np.int16)
                float_audio = int16_audio.astype(np.float32) / 32767.0
    if float_audio is None:
        raise RuntimeError("Piper chunk did not include audio samples")
    return np.asarray(float_audio, dtype=np.float32)
