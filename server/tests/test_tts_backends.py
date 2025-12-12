import logging
from pathlib import Path
from types import SimpleNamespace
import sys

import numpy as np
import torch

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from tts_common import DEFAULT_SAMPLE_RATE
import tts_kokoro
import tts_piper
import tts_vibevoice


logger = logging.getLogger("tests.tts_backends")


def test_piper_synthesize_returns_audio(monkeypatch):
    class DummyChunk:
        sample_rate = DEFAULT_SAMPLE_RATE
        audio_float_array = np.sin(
            np.linspace(0, np.pi, DEFAULT_SAMPLE_RATE // 4, dtype=np.float32)
        ).astype(np.float32)

    class DummyVoice:
        def synthesize(self, text, syn_config):  # pragma: no cover - exercised in test
            return [DummyChunk()]

    runtime = SimpleNamespace(voice=DummyVoice(), sample_rate=DEFAULT_SAMPLE_RATE)
    monkeypatch.setattr(tts_piper, "_load_piper_runtime", lambda: runtime)
    monkeypatch.setattr(tts_piper, "_get_piper_synthesis_config", lambda: None)

    phrase = "hello world"
    audio_bytes, sample_rate = tts_piper.synthesize(phrase)

    assert audio_bytes.startswith(b"RIFF")
    assert sample_rate == DEFAULT_SAMPLE_RATE
    assert len(audio_bytes) > 1000
    logger.info(
        "Piper phrase %r produced %d bytes at %d Hz",
        phrase,
        len(audio_bytes),
        sample_rate,
    )


def test_kokoro_synthesize_returns_audio(monkeypatch):
    class DummySegment:
        def __init__(self):
            self.audio = np.linspace(-0.5, 0.5, DEFAULT_SAMPLE_RATE // 6, dtype=np.float32)

    monkeypatch.setattr(tts_kokoro, "_load_pipeline", lambda: object())
    monkeypatch.setattr(tts_kokoro, "_safe_pipeline_call", lambda pipeline, text: [DummySegment()])

    phrase = "this is a test"
    audio_bytes, sample_rate = tts_kokoro.synthesize(phrase)

    assert audio_bytes.startswith(b"RIFF")
    assert sample_rate == DEFAULT_SAMPLE_RATE
    assert len(audio_bytes) > 1000
    logger.info(
        "Kokoro phrase %r produced %d bytes at %d Hz",
        phrase,
        len(audio_bytes),
        sample_rate,
    )


def test_vibevoice_synthesize_returns_audio(monkeypatch, tmp_path):
    tensor = torch.ones((1, 1), dtype=torch.long)

    def fake_process_input_with_cached_prompt(**kwargs):
        return {
            "input_ids": tensor,
            "tts_text_ids": tensor,
            "tts_lm_input_ids": tensor,
            "tts_lm_attention_mask": tensor,
            "attention_mask": tensor,
            "speech_input_mask": None,
            "speech_tensors": None,
            "speech_masks": None,
        }

    import logging
    import subprocess
    import sys
    from pathlib import Path

    import pytest

    SERVER_DIR = Path(__file__).resolve().parents[1]
    if str(SERVER_DIR) not in sys.path:
        sys.path.insert(0, str(SERVER_DIR))

    from config import (
        PIPER_CONFIG_PATH,
        PIPER_MODEL_PATH,
        VIBEVOICE_VOICE,
        VIBEVOICE_VOICE_PRESET_DIR,
    )
    from tts_common import DEFAULT_SAMPLE_RATE
    import tts_kokoro
    import tts_piper
    import tts_vibevoice


    logger = logging.getLogger("tests.tts_backends")


    def _ensure_piper_voice_assets() -> None:
        model_path = Path(PIPER_MODEL_PATH).expanduser()
        config_path = Path(PIPER_CONFIG_PATH).expanduser()
        if model_path.exists() and config_path.exists():
            return

        script_path = SERVER_DIR / "scripts" / "fetch_piper_voice.py"
        if not script_path.exists():
            raise FileNotFoundError("Piper fetch script is missing; cannot download voice assets")

        result = subprocess.run(
            [sys.executable, str(script_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.stdout:
            logger.info(result.stdout.strip())
        if result.stderr:
            logger.warning(result.stderr.strip())
        if result.returncode != 0:
            raise RuntimeError(
                f"Failed to download Piper voice assets (exit {result.returncode})."
            )
        if not (model_path.exists() and config_path.exists()):
            raise RuntimeError("Piper voice assets still missing after download attempt")


    @pytest.mark.integration
    def test_piper_synthesize_returns_audio():
        _ensure_piper_voice_assets()
        if not tts_piper.is_available():
            pytest.skip("Piper backend unavailable (install piper-tts)")

        phrase = "Integration check: Piper should stream natural audio here."
        audio_bytes, sample_rate = tts_piper.synthesize(phrase)

        assert audio_bytes.startswith(b"RIFF")
        assert sample_rate == DEFAULT_SAMPLE_RATE
        assert len(audio_bytes) > 4000
        logger.info(
            "Piper phrase %r produced %d bytes at %d Hz",
            phrase,
            len(audio_bytes),
            sample_rate,
        )


    @pytest.mark.integration
    def test_kokoro_synthesize_returns_audio():
        if not tts_kokoro.is_available():
            pytest.skip("Kokoro backend unavailable (install kokoro-tts)")

        phrase = "Integration check: Kokoro should speak fluent English for this sentence."
        audio_bytes, sample_rate = tts_kokoro.synthesize(phrase)

        assert audio_bytes.startswith(b"RIFF")
        assert sample_rate == DEFAULT_SAMPLE_RATE
        assert len(audio_bytes) > 4000
        logger.info(
            "Kokoro phrase %r produced %d bytes at %d Hz",
            phrase,
            len(audio_bytes),
            sample_rate,
        )


    @pytest.mark.integration
    def test_vibevoice_synthesize_returns_audio():
        if not tts_vibevoice.is_available():
            pytest.skip("VibeVoice backend unavailable. Install optional dependencies before running.")

        voices_dir = Path(VIBEVOICE_VOICE_PRESET_DIR).expanduser()
        if not voices_dir.exists():
            pytest.skip("VibeVoice voice presets missing; run scripts/fetch_vibevoice_streaming_voices.py")

        phrase = "Integration check: VibeVoice should produce a natural streaming-style sample."
        audio_bytes, sample_rate = tts_vibevoice.synthesize(phrase)

        assert audio_bytes.startswith(b"RIFF")
        assert sample_rate == DEFAULT_SAMPLE_RATE
        assert len(audio_bytes) > 4000
        logger.info(
            "VibeVoice phrase %r produced %d bytes at %d Hz",
            phrase,
            len(audio_bytes),
            sample_rate,
        )
