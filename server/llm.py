"""Language model response generation utilities."""

from __future__ import annotations

import asyncio
import logging
import re
import textwrap
import time
from threading import Lock
from typing import Optional

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer
from vllm import LLM, SamplingParams

from config import (
    HF_TOKEN,
    LLM_BACKEND,
    LLM_CPU_MODEL_ID,
    LLM_MAX_MODEL_LEN,
    LLM_MAX_TOKENS,
    LLM_MODEL_ID,
    LLM_SYSTEM_PROMPT,
    LLM_TEMPERATURE,
    LLM_TOP_P,
    LOG_PREFIX,
)

logger = logging.getLogger("voice_server")

_sampling_params = SamplingParams(
    temperature=LLM_TEMPERATURE,
    top_p=LLM_TOP_P,
    max_tokens=LLM_MAX_TOKENS,
    stop=["<|eot_id|>", "<|end_of_text|>"],
)

_llm_lock = Lock()
_llm_ready_event: asyncio.Event = asyncio.Event()
_llm_backend: str = "auto"
_llm_model_id: str = LLM_MODEL_ID
_llm_instance: Optional[LLM] = None
_hf_model = None
_hf_tokenizer = None
_hf_device = torch.device("cpu")


def _select_backend() -> None:
    global _llm_backend, _llm_model_id, _hf_device

    requested_backend = LLM_BACKEND
    cuda_available = torch.cuda.is_available()

    if requested_backend == "vllm":
        backend = "vllm"
    elif requested_backend in {"hf", "transformers"}:
        backend = "transformers"
    else:
        backend = "vllm" if cuda_available else "transformers"

    if backend == "vllm" and not cuda_available:
        logger.warning(
            "%s CUDA GPUs not detected; falling back to transformers backend on CPU",
            LOG_PREFIX,
        )
        backend = "transformers"

    if backend == "transformers":
        _hf_device = torch.device("cuda" if cuda_available else "cpu")
        if not cuda_available and LLM_MODEL_ID != LLM_CPU_MODEL_ID:
            logger.info(
                "%s Switching to CPU-friendly model '%s'",
                LOG_PREFIX,
                LLM_CPU_MODEL_ID,
            )
            _llm_model_id = LLM_CPU_MODEL_ID
        else:
            _llm_model_id = LLM_MODEL_ID
    else:
        _llm_model_id = LLM_MODEL_ID

    _llm_backend = backend


def _load_llm() -> None:
    global _llm_instance, _hf_model, _hf_tokenizer

    if _llm_instance is not None or _hf_model is not None:
        return

    with _llm_lock:
        if _llm_instance is not None or _hf_model is not None:
            return

        _select_backend()
        logger.info(
            "%s Loading LLM model '%s' with backend '%s'",
            LOG_PREFIX,
            _llm_model_id,
            _llm_backend,
        )

        if _llm_backend == "vllm":
            llm_kwargs = {
                "model": _llm_model_id,
                "trust_remote_code": True,
                "max_model_len": LLM_MAX_MODEL_LEN,
                "disable_log_stats": True,
            }

            if HF_TOKEN:
                llm_kwargs["hf_token"] = HF_TOKEN

            try:
                _llm_instance = LLM(**llm_kwargs)
            except Exception as exc:
                msg = textwrap.dedent(
                    f"""
                    Failed to load LLM model '{_llm_model_id}' with vLLM backend.
                    Reason: {exc}

                    Ensure your system has a supported NVIDIA GPU or switch to the
                    transformers backend by setting LLM_BACKEND=transformers.
                    """
                ).strip()
                raise RuntimeError(msg) from exc
        else:
            try:
                _hf_tokenizer = AutoTokenizer.from_pretrained(
                    _llm_model_id,
                    use_auth_token=HF_TOKEN,
                )
                _hf_model = AutoModelForCausalLM.from_pretrained(
                    _llm_model_id,
                    device_map="auto" if _hf_device.type == "cuda" else None,
                    torch_dtype=torch.float16 if _hf_device.type == "cuda" else torch.float32,
                    low_cpu_mem_usage=True,
                    use_auth_token=HF_TOKEN,
                )
                if _hf_device.type != "cuda":
                    _hf_model.to(_hf_device)
                _hf_model.eval()
                if _hf_tokenizer.pad_token_id is None:
                    _hf_tokenizer.pad_token = _hf_tokenizer.eos_token
            except Exception as exc:
                msg = textwrap.dedent(
                    f"""
                    Failed to load LLM model '{_llm_model_id}' with transformers backend.
                    Reason: {exc}

                    Consider choosing a smaller model via LLM_CPU_MODEL_ID or ensure the
                    model weights are accessible locally or via Hugging Face token.
                    """
                ).strip()
                raise RuntimeError(msg) from exc

        logger.info(
            "%s LLM model '%s' loaded using backend '%s'",
            LOG_PREFIX,
            _llm_model_id,
            _llm_backend,
        )
        _llm_ready_event.set()


def _build_prompt(user_text: str) -> str:
    return (
        "<|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\n"
        f"{LLM_SYSTEM_PROMPT}<|eot_id|><|start_header_id|>user<|end_header_id|>\n\n"
        f"{user_text}<|eot_id|><|start_header_id|>assistant<|end_header_id|>\n\n"
    )


def generate_llm_response(user_text: str) -> str:
    _load_llm()
    prompt = _build_prompt(user_text)
    start = time.perf_counter()
    logger.info(
        "%s Starting LLM generation (backend=%s, model=%s, chars=%d)",
        LOG_PREFIX,
        _llm_backend,
        _llm_model_id,
        len(user_text),
    )

    if _llm_backend == "vllm":
        outputs = _llm_instance.generate([prompt], _sampling_params)  # type: ignore[arg-type]
        text = outputs[0].outputs[0].text.strip()
    else:
        assert _hf_model is not None and _hf_tokenizer is not None
        inputs = _hf_tokenizer(prompt, return_tensors="pt")
        inputs = {k: v.to(_hf_device) for k, v in inputs.items()}
        generation_kwargs = {
            "max_new_tokens": LLM_MAX_TOKENS,
            "temperature": max(LLM_TEMPERATURE, 1e-5),
            "top_p": LLM_TOP_P,
            "do_sample": LLM_TEMPERATURE > 0,
            "pad_token_id": _hf_tokenizer.pad_token_id,
            "eos_token_id": _hf_tokenizer.eos_token_id,
        }
        with torch.no_grad():
            output_tokens = _hf_model.generate(**inputs, **generation_kwargs)
        generated = output_tokens[0][inputs["input_ids"].shape[1]:]
        text = _hf_tokenizer.decode(generated, skip_special_tokens=True).strip()

    duration = time.perf_counter() - start
    cleaned = _clean_response(text)
    logger.info(
        "%s LLM generation completed in %.2fs (cleaned length=%d)",
        LOG_PREFIX,
        duration,
        len(cleaned),
    )
    return cleaned


def warm_llm() -> None:
    """Eagerly load the LLM so first request is not cold."""
    _load_llm()


def is_llm_ready() -> bool:
    return (_llm_backend == "vllm" and _llm_instance is not None) or (
        _llm_backend == "transformers" and _hf_model is not None
    )


async def wait_until_ready() -> None:
    await _llm_ready_event.wait()


def get_llm_backend() -> str:
    if _llm_backend in {"vllm", "transformers"}:
        return _llm_backend
    # If load never triggered yet, decide now without loading model
    _select_backend()
    return _llm_backend


def get_llm_model_id() -> str:
    if _llm_instance is not None or _hf_model is not None:
        return _llm_model_id
    # Determine lazily
    _select_backend()
    return _llm_model_id


def _clean_response(text: str) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"<\|[^>]+>", " ", text)
    cleaned = re.sub(r"\s+", " ", cleaned)
    return cleaned.strip()
