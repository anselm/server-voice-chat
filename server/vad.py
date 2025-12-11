"""Voice activity detection utilities using Silero VAD."""

from __future__ import annotations

from collections import deque
from typing import Deque, List

import numpy as np
import torch

from config import (
    FRAME_SIZE,
    PRE_ROLL_FRAMES,
    SAMPLE_RATE,
    SILENCE_FRAMES_END,
    VAD_PROB_THRESHOLD,
    MIN_UTT_FRAMES,
)

# Initialise Silero VAD model once at module import
_device = torch.device("cpu")

print("Loading Silero VAD model...")
_vad_model, _ = torch.hub.load(
    repo_or_dir="snakers4/silero-vad",
    model="silero_vad",
    force_reload=False,
    trust_repo=True,
)
_vad_model.to(_device)
_vad_model.eval()
print("Silero VAD model loaded successfully")


def vad_is_speech(frame_int16: np.ndarray) -> bool:
    """Classify a frame as speech or non-speech."""
    if frame_int16.size == 0:
        return False

    audio_float32 = frame_int16.astype(np.float32) / 32768.0
    audio_tensor = torch.from_numpy(audio_float32).to(_device)

    if audio_tensor.dim() == 1:
        audio_tensor = audio_tensor.unsqueeze(0)

    with torch.no_grad():
        prob = _vad_model(audio_tensor, SAMPLE_RATE).item()

    return prob > VAD_PROB_THRESHOLD


class UtteranceDetector:
    """Streaming VAD based utterance detector."""

    def __init__(
        self,
        sample_rate: int = SAMPLE_RATE,
        frame_size: int = FRAME_SIZE,
        pre_roll_frames: int = PRE_ROLL_FRAMES,
        min_utt_frames: int = MIN_UTT_FRAMES,
        silence_frames_end: int = SILENCE_FRAMES_END,
    ) -> None:
        self.sample_rate = sample_rate
        self.frame_size = frame_size
        self.pre_roll_frames = pre_roll_frames
        self.min_utt_frames = min_utt_frames
        self.silence_frames_end = silence_frames_end

        self.ring_buffer: Deque[np.ndarray] = deque(maxlen=self.pre_roll_frames)
        self.current_utt_frames: List[np.ndarray] = []
        self.state = "IDLE"  # IDLE | IN_SPEECH | POST_SPEECH_SILENCE
        self.silence_count = 0

    def process_samples(self, pcm_samples: np.ndarray) -> List[np.ndarray]:
        if pcm_samples.dtype != np.int16:
            raise ValueError("pcm_samples must be int16")

        utterances: List[np.ndarray] = []
        num_samples = pcm_samples.shape[0]
        num_frames = num_samples // self.frame_size

        for i in range(num_frames):
            start = i * self.frame_size
            end = start + self.frame_size
            frame = pcm_samples[start:end]

            self.ring_buffer.append(frame)
            speech = vad_is_speech(frame)

            if self.state == "IDLE":
                if speech:
                    self.current_utt_frames = list(self.ring_buffer) + [frame]
                    self.state = "IN_SPEECH"
                    self.silence_count = 0

            elif self.state == "IN_SPEECH":
                self.current_utt_frames.append(frame)
                if speech:
                    self.silence_count = 0
                else:
                    self.state = "POST_SPEECH_SILENCE"
                    self.silence_count = 1

            elif self.state == "POST_SPEECH_SILENCE":
                self.current_utt_frames.append(frame)
                if speech:
                    self.state = "IN_SPEECH"
                    self.silence_count = 0
                else:
                    self.silence_count += 1
                    if self.silence_count >= self.silence_frames_end:
                        total_frames = len(self.current_utt_frames)
                        if total_frames >= self.min_utt_frames:
                            utt = np.concatenate(self.current_utt_frames)
                            utterances.append(utt)

                        self.current_utt_frames = []
                        self.silence_count = 0
                        self.state = "IDLE"

        return utterances
