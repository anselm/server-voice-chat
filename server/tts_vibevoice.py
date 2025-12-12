"""VibeVoice backend integration."""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Any, Mapping, Optional, Tuple

import numpy as np
import torch

from config import (
    LOG_PREFIX,
    TTS_BACKEND,
    TTS_ENABLED,
    VIBEVOICE_CFG_SCALE,
    VIBEVOICE_DDPM_STEPS,
    VIBEVOICE_MODEL_ID,
    VIBEVOICE_VOICE,
    VIBEVOICE_VOICE_PRESET_DIR,
)
from tts_common import DEFAULT_SAMPLE_RATE, to_wav_bytes

logger = logging.getLogger("voice_server")

if TTS_BACKEND == "vibevoice":  # Lazy import when requested
    try:
        from vibevoice.modular.modeling_vibevoice_streaming_inference import (
            VibeVoiceStreamingForConditionalGenerationInference,
        )
        from vibevoice.processor import VibeVoiceStreamingProcessor

        _VIBEVOICE_IMPORT_ERROR: Optional[Exception] = None
    except Exception as exc:  # pragma: no cover - optional dependency
        VibeVoiceStreamingProcessor = None  # type: ignore[assignment]
        VibeVoiceStreamingForConditionalGenerationInference = None  # type: ignore[assignment]
        _VIBEVOICE_IMPORT_ERROR = exc
        logger.error("%s Failed to import VibeVoice runtime: %s", LOG_PREFIX, exc)
else:
    VibeVoiceStreamingProcessor = None  # type: ignore[assignment]
    VibeVoiceStreamingForConditionalGenerationInference = None  # type: ignore[assignment]
    _VIBEVOICE_IMPORT_ERROR = None

_SERVER_ROOT = Path(__file__).resolve().parent
_vibevoice_runtime: "_VibeVoiceRuntime" | None = None
_vibevoice_lock = Lock()
_VIBEVOICE_SPEAKER_PATTERN = re.compile(r"^\s*Speaker\s+\d+\s*:\s*.+", re.IGNORECASE)
_GENERATION_CACHE_PATCHED = False


@dataclass
class _VibeVoiceRuntime:
    processor: "VibeVoiceStreamingProcessor"
    model: "VibeVoiceStreamingForConditionalGenerationInference"
    device: torch.device


def is_available() -> bool:
    return (
        VibeVoiceStreamingProcessor is not None
        and VibeVoiceStreamingForConditionalGenerationInference is not None
        and _VIBEVOICE_IMPORT_ERROR is None
    )


def warm() -> None:
    if not is_available():
        return
    _load_vibevoice_runtime()


def synthesize(text: str) -> Tuple[bytes, int]:
    runtime = _load_vibevoice_runtime()
    voice_path = _resolve_voice_preset_path(VIBEVOICE_VOICE)
    logger.info(
        "%s Generating VibeVoice speech (len=%d chars, voice=%s, cfg=%.2f, ddpm=%d)",
        LOG_PREFIX,
        len(text),
        VIBEVOICE_VOICE,
        VIBEVOICE_CFG_SCALE,
        VIBEVOICE_DDPM_STEPS,
    )

    try:
        voice_prompt = torch.load(voice_path, map_location="cpu", weights_only=False)
    except TypeError:  # Older torch without weights_only parameter
        voice_prompt = torch.load(voice_path, map_location="cpu")

    script_text = _format_vibevoice_script(text)
    if not script_text:
        logger.warning("%s VibeVoice received empty script after formatting", LOG_PREFIX)
        return b"", 0

    processor_batch = runtime.processor.process_input_with_cached_prompt(
        text=script_text,
        cached_prompt=voice_prompt,
        return_tensors="pt",
    )
    processor_batch = _move_batch_to_device(processor_batch, runtime.device)
    prefilled_outputs = _move_prefilled_outputs_to_device(voice_prompt, runtime.device)

    input_ids = processor_batch.get("input_ids")
    tts_text_ids = processor_batch.get("tts_text_ids")
    tts_lm_input_ids = processor_batch.get("tts_lm_input_ids")
    if input_ids is None or tts_text_ids is None or tts_lm_input_ids is None:
        raise RuntimeError("VibeVoice processor returned incomplete inputs")

    start = time.perf_counter()
    with torch.inference_mode():
        generation = runtime.model.generate(
            input_ids=input_ids,
            attention_mask=processor_batch.get("attention_mask"),
            speech_input_mask=processor_batch.get("speech_input_mask"),
            speech_tensors=processor_batch.get("speech_tensors"),
            speech_masks=processor_batch.get("speech_masks"),
            tts_text_ids=tts_text_ids,
            tokenizer=getattr(runtime.processor, "tokenizer", None),
            all_prefilled_outputs=prefilled_outputs,
            tts_lm_input_ids=tts_lm_input_ids,
            tts_lm_attention_mask=processor_batch.get("tts_lm_attention_mask"),
            cfg_scale=VIBEVOICE_CFG_SCALE,
            show_progress_bar=False,
        )

    speech_outputs = getattr(generation, "speech_outputs", None)
    waveform_tensor = None
    if speech_outputs:
        waveform_tensor = next((chunk for chunk in speech_outputs if chunk is not None), None)

    if waveform_tensor is None:
        raise RuntimeError("VibeVoice model returned no speech outputs")

    sr = DEFAULT_SAMPLE_RATE

    waveform_np = waveform_tensor.detach().cpu().numpy().astype(np.float32).squeeze()
    if waveform_np.ndim == 0:
        waveform_np = np.expand_dims(waveform_np, 0)

    wav_bytes = to_wav_bytes(waveform_np, sr)
    duration_seconds = waveform_np.shape[0] / float(sr)
    elapsed = time.perf_counter() - start

    logger.info(
        "%s VibeVoice speech ready (samples=%d, sr=%d, duration=%.2fs, generation=%.2fs)",
        LOG_PREFIX,
        waveform_np.shape[0],
        sr,
        duration_seconds,
        elapsed,
    )
    return wav_bytes, sr


def _load_vibevoice_runtime() -> _VibeVoiceRuntime:
    if not is_available():
        raise RuntimeError(
            "VibeVoice backend requested but dependencies are missing. Run scripts/install_vibevoice.sh"
        )

    global _vibevoice_runtime
    if _vibevoice_runtime is not None:
        return _vibevoice_runtime

    with _vibevoice_lock:
        if _vibevoice_runtime is not None:
            return _vibevoice_runtime

        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        dtype = torch.bfloat16 if device.type == "cuda" else torch.float32

        logger.info(
            "%s Loading VibeVoice runtime (model=%s, device=%s)",
            LOG_PREFIX,
            VIBEVOICE_MODEL_ID,
            device,
        )
        processor = VibeVoiceStreamingProcessor.from_pretrained(VIBEVOICE_MODEL_ID)
        model = (
            VibeVoiceStreamingForConditionalGenerationInference.from_pretrained(
                VIBEVOICE_MODEL_ID,
                torch_dtype=dtype,
            ).to(device).eval()
        )
        _ensure_generation_cache_patch()
        _ensure_vibevoice_config_defaults(model)
        try:
            model.set_ddpm_inference_steps(VIBEVOICE_DDPM_STEPS)
        except Exception as exc:  # pragma: no cover - best-effort tweak
            logger.debug(
                "%s Unable to override VibeVoice DDPM steps to %d: %s",
                LOG_PREFIX,
                VIBEVOICE_DDPM_STEPS,
                exc,
            )
        _vibevoice_runtime = _VibeVoiceRuntime(processor=processor, model=model, device=device)
        return _vibevoice_runtime


def _ensure_generation_cache_patch() -> None:
    global _GENERATION_CACHE_PATCHED
    if _GENERATION_CACHE_PATCHED:
        return

    try:
        from transformers.generation.utils import GenerationMixin as _HFGenerationMixin  # type: ignore
    except Exception as exc:  # pragma: no cover - optional dependency guard
        logger.debug("%s Unable to patch GenerationMixin cache helper: %s", LOG_PREFIX, exc)
        return

    original_method = _HFGenerationMixin._prepare_cache_for_generation
    if getattr(original_method, "__vibevoice_shim__", False):
        _GENERATION_CACHE_PATCHED = True
        return

    def _patched_prepare_cache_for_generation(
        self,
        generation_config,
        model_kwargs,
        generation_mode,
        batch_size,
        max_cache_length,
        device=None,
    ):
        return original_method(self, generation_config, model_kwargs, generation_mode, batch_size, max_cache_length)

    setattr(_patched_prepare_cache_for_generation, "__vibevoice_shim__", True)
    _HFGenerationMixin._prepare_cache_for_generation = _patched_prepare_cache_for_generation
    _GENERATION_CACHE_PATCHED = True


def _ensure_vibevoice_config_defaults(model: Any) -> None:
    config = getattr(model, "config", None)
    decoder_config = getattr(config, "decoder_config", None) if config is not None else None
    if decoder_config is None:
        return

    propagated: list[str] = []
    fallback_attrs = (
        "num_hidden_layers",
        "num_attention_heads",
        "num_key_value_heads",
        "hidden_size",
        "intermediate_size",
    )

    for attr in fallback_attrs:
        if not hasattr(config, attr) and hasattr(decoder_config, attr):
            setattr(config, attr, getattr(decoder_config, attr))
            propagated.append(attr)

    if propagated:
        logger.debug(
            "%s Applied decoder config fallbacks to VibeVoice config: %s",
            LOG_PREFIX,
            ", ".join(propagated),
        )


def _resolve_voice_preset_path(voice_name: str) -> Path:
    configured_path = Path(VIBEVOICE_VOICE_PRESET_DIR).expanduser()
    search_paths = []
    if configured_path.is_absolute():
        search_paths.append(configured_path)
    else:
        search_paths.extend([
            _SERVER_ROOT / configured_path,
            configured_path,
        ])

    candidate_names = [f"{voice_name}.pt", f"{voice_name.lower()}.pt"]

    for base in search_paths:
        for candidate in candidate_names:
            voice_path = base / candidate
            if voice_path.exists():
                return voice_path
        matches = sorted(base.glob(f"*{voice_name}*.pt"))
        if matches:
            return matches[0]

    raise FileNotFoundError(
        f"VibeVoice voice preset '{voice_name}.pt' not found in {search_paths}. "
        "Run scripts/fetch_vibevoice_streaming_voices.py or set VIBEVOICE_VOICE_PRESET_DIR."
    )


def _format_vibevoice_script(text: str) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return ""

    raw_lines = [line.strip() for line in normalized.split("\n") if line.strip()]
    if len(raw_lines) <= 1:
        segments = re.split(r"(?<=[.!?])\s+", normalized)
        raw_lines = [segment.strip() for segment in segments if segment.strip()]

    script_lines = []
    for line in raw_lines:
        if _VIBEVOICE_SPEAKER_PATTERN.match(line):
            script_lines.append(line)
        else:
            script_lines.append(f"Speaker 1: {line}")

    return "\n".join(script_lines)


def _move_batch_to_device(batch: Mapping[str, Any], device: torch.device) -> dict[str, Any]:
    moved: dict[str, Any] = {}
    for key, value in batch.items():
        if hasattr(value, "to"):
            moved[key] = value.to(device)
        else:
            moved[key] = value
    return moved


def _move_prefilled_outputs_to_device(
    outputs: Mapping[str, Any],
    device: torch.device,
) -> dict[str, Any]:
    return {key: _move_value_to_device(value, device) for key, value in outputs.items()}


def _move_value_to_device(value: Any, device: torch.device) -> Any:
    if torch.is_tensor(value):
        return value.to(device)
    if value.__class__.__name__ == "DynamicCache" and not hasattr(value, "layers"):
        return _upgrade_dynamic_cache(value, device)
    if isinstance(value, (list, tuple)):
        converted = [_move_value_to_device(item, device) for item in value]
        return value.__class__(converted) if isinstance(value, tuple) else converted
    if isinstance(value, Mapping):
        converted = {k: _move_value_to_device(v, device) for k, v in value.items()}
        if any(base.__name__ == "ModelOutput" for base in value.__class__.__mro__):
            return value.__class__(**converted)
        return converted
    return value


def _upgrade_dynamic_cache(cache_obj: Any, device: torch.device) -> Any:
    try:
        from transformers.cache_utils import DynamicCache
    except Exception:
        return cache_obj

    key_cache = [
        _move_value_to_device(tensor, device)
        for tensor in getattr(cache_obj, "key_cache", [])
        if tensor is not None
    ]
    value_cache = [
        _move_value_to_device(tensor, device)
        for tensor in getattr(cache_obj, "value_cache", [])
        if tensor is not None
    ]
    if not key_cache or not value_cache:
        return cache_obj

    cache_pairs = list(zip(key_cache, value_cache))
    upgraded = DynamicCache(ddp_cache_data=cache_pairs)
    if hasattr(cache_obj, "_seen_tokens"):
        upgraded._seen_tokens = getattr(cache_obj, "_seen_tokens")
    return upgraded
