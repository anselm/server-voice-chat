"""Kokoro TTS integration and helpers."""

from __future__ import annotations

import io
import logging
import re
import time
import wave
import warnings
from threading import Lock
from typing import Iterable, Tuple

import numpy as np
import torch
from config import LOG_PREFIX, TTS_ENABLED, TTS_LANG, TTS_SPEED, TTS_VOICE

logger = logging.getLogger("voice_server")

warnings.filterwarnings(
    "ignore",
    message=".*copying from a non-meta parameter.*",
    category=UserWarning,
)

try:
    from kokoro import KModel, KPipeline  # type: ignore
except Exception as exc:  # pragma: no cover - required dependency
    KPipeline = None  # type: ignore[assignment]
    KModel = None  # type: ignore[assignment]
    logger.error("%s Failed to import Kokoro TTS: %s", LOG_PREFIX, exc)
    if TTS_ENABLED:
        logger.critical("%s TTS is required but Kokoro failed to import; exiting", LOG_PREFIX)
        raise SystemExit(1) from exc

if KPipeline is not None:
    try:
        from torch.nn.utils.weight_norm import WeightNorm as _TorchWeightNorm

        _original_weight_norm_apply = _TorchWeightNorm.apply.__func__

        def _patched_weight_norm_apply(cls, module, name, dim):  # type: ignore[override]
            try:
                module.to("cpu")
            except Exception:
                pass
            return _original_weight_norm_apply(cls, module, name, dim)

        _TorchWeightNorm.apply = classmethod(_patched_weight_norm_apply)
    except Exception as patch_exc:  # pragma: no cover - best-effort patch
        logger.debug("%s Unable to patch torch WeightNorm: %s", LOG_PREFIX, patch_exc)

LANG_ALIASES = {
    "en": "en-us",
    "en-us": "en-us",
    "en_us": "en-us",
    "english": "en-us",
    "en-gb": "en-gb",
    "en_gb": "en-gb",
    "british-english": "en-gb",
    "es": "es",
    "es-es": "es",
    "fr": "fr-fr",
    "fr-fr": "fr-fr",
    "fr_fr": "fr-fr",
    "hi": "hi",
    "it": "it",
    "pt": "pt-br",
    "pt-br": "pt-br",
    "pt_br": "pt-br",
    "ja": "ja",
    "jp": "ja",
    "zh": "zh",
    "zh-cn": "zh",
    "zh_cn": "zh",
    "cmn": "zh",
}

DEFAULT_SAMPLE_RATE = 24000

_tts_lock = Lock()
_tts_pipeline: KPipeline | None = None  # type: ignore[valid-type]
_tts_model: KModel | None = None  # type: ignore[valid-type]


def _reset_tts_state() -> None:
    """Force Kokoro objects to be rebuilt on next access."""
    global _tts_pipeline, _tts_model
    with _tts_lock:
        _tts_pipeline = None
        _tts_model = None


def _is_meta_device_error(exc: BaseException) -> bool:
    message = str(exc).lower()
    return "device meta" in message and "expected device cpu" in message


def _normalize_lang(lang: str) -> str:
    normalized = (lang or "en-us").strip().lower().replace(" ", "").replace("_", "-")
    return LANG_ALIASES.get(normalized, normalized or "en-us")


_PIPELINE_LANG = _normalize_lang(TTS_LANG)


def _contains_pronounceable_text(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return False
    # Treat alphanumeric characters and basic punctuation as pronounceable markers.
    return any(ch.isalnum() for ch in stripped)


def is_tts_enabled() -> bool:
    return TTS_ENABLED and KPipeline is not None


def _create_pipeline() -> KPipeline:
    if KPipeline is None:
        raise RuntimeError("Kokoro TTS is unavailable")
    global _tts_model
    if _tts_model is None:
        logger.info("%s Loading Kokoro base model weights", LOG_PREFIX)
        try:
            _tts_model = KModel(repo_id="hexgrad/Kokoro-82M").eval()
        except Exception as exc:  # pragma: no cover - vendor failure path
            logger.exception("%s Failed to initialize Kokoro base model: %s", LOG_PREFIX, exc)
            raise RuntimeError("Failed to initialize Kokoro model") from exc
    try:
        return KPipeline(
            lang_code=_PIPELINE_LANG,
            model=_tts_model,
            device="cpu",
            repo_id="hexgrad/Kokoro-82M",
        )
    except AssertionError as exc:
        raise RuntimeError(
            f"Unsupported Kokoro language '{TTS_LANG}' (normalized to '{_PIPELINE_LANG}')"
        ) from exc


def _load_pipeline() -> KPipeline:
    if not is_tts_enabled():
        raise RuntimeError("Kokoro TTS is not available or disabled")

    global _tts_pipeline
    if _tts_pipeline is not None:
        return _tts_pipeline

    with _tts_lock:
        if _tts_pipeline is not None:
            return _tts_pipeline

        original_lang = TTS_LANG.strip() if isinstance(TTS_LANG, str) else ""
        if original_lang and _normalize_lang(original_lang) != _PIPELINE_LANG:
            logger.info(
                "%s Normalized Kokoro TTS language '%s' -> '%s'",
                LOG_PREFIX,
                original_lang,
                _PIPELINE_LANG,
            )

        logger.info(
            "%s Loading Kokoro TTS pipeline (lang=%s, voice=%s)",
            LOG_PREFIX,
            _PIPELINE_LANG,
            TTS_VOICE,
        )
        _tts_pipeline = _create_pipeline()
        logger.info("%s Kokoro TTS pipeline ready", LOG_PREFIX)
        return _tts_pipeline


def warm_tts() -> None:
    """Eagerly load the TTS pipeline."""
    if not is_tts_enabled():
        return
    _load_pipeline()


def _to_wav_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    """Convert float audio (-1..1) into 16-bit PCM WAV bytes."""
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


def _collect_audio(results: Iterable) -> Tuple[np.ndarray, int]:
    segments: list[np.ndarray] = []
    count = 0
    for result in results:
        segment = getattr(result, "audio", None)
        if segment is None:
            continue
        if hasattr(segment, "detach"):
            segment = segment.detach()
        if hasattr(segment, "cpu"):
            segment = segment.cpu()
        if hasattr(segment, "numpy"):
            segment = segment.numpy()
        segments.append(np.asarray(segment, dtype=np.float32))
        count += 1
    if not segments:
        return np.empty(0, dtype=np.float32), 0
    return np.concatenate(segments), count


def _safe_pipeline_call(
    pipeline: KPipeline,
    text: str,
) -> list:
    assert KPipeline is not None
    split_pattern = None
    cleaned_text = text.strip()
    if not cleaned_text:
        return []

    def _run_fragment(
        current_pipeline: KPipeline,
        fragment: str,
    ) -> tuple[list, KPipeline]:
        meta_rebuilt = False
        while True:
            try:
                fragment_results = list(
                    current_pipeline(
                        fragment,
                        voice=TTS_VOICE,
                        speed=TTS_SPEED,
                        split_pattern=split_pattern,
                    )
                )
                return fragment_results, current_pipeline
            except RuntimeError as runtime_exc:
                if _is_meta_device_error(runtime_exc) and not meta_rebuilt:
                    logger.warning(
                        "%s Kokoro pipeline encountered meta-device weights; rebuilding on CPU",
                        LOG_PREFIX,
                    )
                    _reset_tts_state()
                    current_pipeline = _load_pipeline()
                    meta_rebuilt = True
                    continue
                raise

    try:
        primary_results, pipeline = _run_fragment(pipeline, cleaned_text)
        return primary_results
    except IndexError as primary_exc:
        error_message = str(primary_exc)
        is_index_error = True
    except RuntimeError as primary_exc:
        if _is_meta_device_error(primary_exc):
            raise
        error_message = str(primary_exc)
        is_index_error = "index out of range" in error_message
        if not is_index_error:
            raise

        logger.warning(
            "%s Kokoro pipeline hit index error for fragment (len=%d chars); compensating via forced chunking",
            LOG_PREFIX,
            len(cleaned_text),
        )

        sentences = [
            sentence.strip()
            for sentence in re.split(r"(?<=[.!?])\s+", cleaned_text)
            if sentence.strip()
        ]
        if not sentences:
            raise primary_exc

        aggregated_results = []
        for sentence in sentences:
            try:
                sentence_results, pipeline = _run_fragment(pipeline, sentence)
                aggregated_results.extend(sentence_results)
            except Exception as inner_exc:
                logger.warning(
                    "%s Kokoro sub-fragment failed after retry (len=%d chars): %s",
                    LOG_PREFIX,
                    len(sentence),
                    inner_exc,
                )
        return aggregated_results


def synthesize_speech(text: str) -> Tuple[bytes, int]:
    """Generate spoken audio for the supplied text."""
    if not _contains_pronounceable_text(text):
        logger.debug(
            "%s Skipping kokoro synthesis for non-pronounceable fragment (len=%d)",
            LOG_PREFIX,
            len(text),
        )
        return b"", 0
    if not is_tts_enabled():
        raise RuntimeError("TTS requested but disabled")

    pipeline = _load_pipeline()
    logger.info(
        "%s Generating Kokoro speech (len=%d chars, voice=%s, speed=%.2f)",
        LOG_PREFIX,
        len(text),
        TTS_VOICE,
        TTS_SPEED,
    )
    start = time.perf_counter()
    try:
        results = _safe_pipeline_call(pipeline, text)
    except RuntimeError as exc:
        if "Expected sequence length to be larger than 0" in str(exc):
            logger.warning(
                "%s Kokoro skipped non-pronounceable fragment (len=%d chars)",
                LOG_PREFIX,
                len(text),
            )
            return b"", 0
        raise
    audio_np, segment_count = _collect_audio(results)
    elapsed = time.perf_counter() - start

    if audio_np.size == 0:
        logger.warning(
            "%s Kokoro returned no audio for input (len=%d chars)",
            LOG_PREFIX,
            len(text),
        )
        return b"", 0

    wav_bytes = _to_wav_bytes(audio_np, DEFAULT_SAMPLE_RATE)
    duration_seconds = audio_np.shape[0] / float(DEFAULT_SAMPLE_RATE)
    logger.info(
        "%s Kokoro speech ready (segments=%d, samples=%d, sr=%d, duration=%.2fs, generation=%.2fs)",
        LOG_PREFIX,
        segment_count,
        audio_np.shape[0],
        DEFAULT_SAMPLE_RATE,
        duration_seconds,
        elapsed,
    )
    return wav_bytes, DEFAULT_SAMPLE_RATE
