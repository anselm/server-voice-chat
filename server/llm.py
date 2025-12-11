"""Language model response generation utilities."""

from __future__ import annotations

import textwrap
from typing import Optional

from vllm import LLM, SamplingParams

from config import (
    HF_TOKEN,
    LLM_MAX_MODEL_LEN,
    LLM_MAX_TOKENS,
    LLM_MODEL_ID,
    LLM_SYSTEM_PROMPT,
    LLM_TEMPERATURE,
    LLM_TOP_P,
    LOG_PREFIX,
)

print(f"{LOG_PREFIX} Loading LLM model '{LLM_MODEL_ID}' (this may take a minute)...")

_llm_kwargs = {
    "model": LLM_MODEL_ID,
    "trust_remote_code": True,
    "max_model_len": LLM_MAX_MODEL_LEN,
    "disable_log_stats": True,
}

if HF_TOKEN:
    _llm_kwargs["hf_token"] = HF_TOKEN

try:
    _llm = LLM(**_llm_kwargs)
except Exception as exc:
    msg = textwrap.dedent(
        f"""
        Failed to load LLM model '{LLM_MODEL_ID}'.
        Reason: {exc}

        If the model requires a Hugging Face authentication token, set the HF_TOKEN
        environment variable. You can also choose a different model by setting the
        LLM_MODEL_ID environment variable to an open model such as
        'TinyLlama/TinyLlama-1.1B-Chat-v1.0'.
        """
    ).strip()
    raise RuntimeError(msg) from exc

print(f"{LOG_PREFIX} LLM model loaded successfully")

_sampling_params = SamplingParams(
    temperature=LLM_TEMPERATURE,
    top_p=LLM_TOP_P,
    max_tokens=LLM_MAX_TOKENS,
    stop=["<|eot_id|>", "<|end_of_text|>"]
)


def _build_prompt(user_text: str) -> str:
    return (
        "<|begin_of_text|><|start_header_id|>system<|end_header_id|>\n\n"
        f"{LLM_SYSTEM_PROMPT}<|eot_id|><|start_header_id|>user<|end_header_id|>\n\n"
        f"{user_text}<|eot_id|><|start_header_id|>assistant<|end_header_id|>\n\n"
    )


def generate_llm_response(user_text: str) -> str:
    prompt = _build_prompt(user_text)
    outputs = _llm.generate([prompt], _sampling_params)
    return outputs[0].outputs[0].text.strip()
