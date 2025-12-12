from pathlib import Path
import sys

import numpy as np
import torch
from transformers.modeling_outputs import BaseModelOutputWithPast

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from tts_piper import _chunk_to_audio, _resolve_existing_path
from tts_vibevoice import _format_vibevoice_script, _move_prefilled_outputs_to_device


def test_format_vibevoice_script_adds_speaker_headers():
    text = "Hello world. Another sentence!"
    formatted = _format_vibevoice_script(text)

    assert formatted == "Speaker 1: Hello world.\nSpeaker 1: Another sentence!"


def test_move_prefilled_outputs_to_device_upgrades_dynamic_cache():
    LegacyDynamicCache = type("DynamicCache", (), {})
    legacy_cache = LegacyDynamicCache()
    legacy_cache.key_cache = [torch.randn(1, 2, 1, 4)]
    legacy_cache.value_cache = [torch.randn(1, 2, 1, 4)]
    legacy_cache._seen_tokens = 3

    outputs = {
        "lm": BaseModelOutputWithPast(
            last_hidden_state=torch.randn(1, 1, 4),
            past_key_values=legacy_cache,
        )
    }
    target_device = torch.device("cuda" if torch.cuda.is_available() else "cpu")

    moved = _move_prefilled_outputs_to_device(outputs, target_device)
    upgraded_cache = moved["lm"].past_key_values

    assert hasattr(upgraded_cache, "layers"), "Legacy cache should upgrade to DynamicCache"
    assert upgraded_cache._seen_tokens == 3
    assert upgraded_cache.layers[0].keys.device == target_device
    assert upgraded_cache.layers[0].values.device == target_device


def test_resolve_existing_path_falls_back(tmp_path):
    fallback_file = tmp_path / "voice.onnx"
    fallback_file.write_text("stub")

    resolved = _resolve_existing_path("test", None, [fallback_file])
    assert resolved == fallback_file


def test_chunk_to_audio_prefers_float_array():
    class Chunk:
        audio_float_array = np.array([0.1, -0.2], dtype=np.float32)

    result = _chunk_to_audio(Chunk())
    assert np.allclose(result, np.array([0.1, -0.2], dtype=np.float32))


def test_chunk_to_audio_converts_int16_bytes():
    class Chunk:
        audio_float_array = None
        _audio_int16_array = None
        _audio_int16_bytes = (np.array([32767, -32768], dtype=np.int16)).tobytes()

    result = _chunk_to_audio(Chunk())
    assert np.allclose(result, np.array([1.0, -1.0], dtype=np.float32), atol=1e-4)
