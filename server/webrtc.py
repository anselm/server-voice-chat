from __future__ import annotations

import asyncio
import contextlib
import logging
from fractions import Fraction
from typing import Awaitable, Callable, Dict, Optional

import av
import numpy as np
from aiortc import RTCPeerConnection, RTCSessionDescription
from aiortc.rtcconfiguration import RTCConfiguration, RTCIceServer
from aiortc.mediastreams import MediaStreamTrack


def _resample_pcm16(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if samples.size == 0 or src_rate == dst_rate:
        return samples

    duration = samples.shape[0] / float(src_rate)
    target_len = max(1, int(round(duration * dst_rate)))
    src_positions = np.linspace(0.0, duration, num=samples.shape[0], endpoint=False)
    dst_positions = np.linspace(0.0, duration, num=target_len, endpoint=False)
    resampled = np.interp(dst_positions, src_positions, samples.astype(np.float32))
    return resampled.astype(np.int16)


class _TTSAudioTrack(MediaStreamTrack):
    kind = "audio"

    def __init__(self, sample_rate: int) -> None:
        super().__init__()
        self._sample_rate = sample_rate
        self._queue: asyncio.Queue[bytes] = asyncio.Queue()
        self._pts = 0

    async def enqueue(self, pcm_bytes: bytes, pcm_rate: int) -> None:
        if pcm_rate != self._sample_rate:
            samples = np.frombuffer(pcm_bytes, dtype=np.int16)
            samples = _resample_pcm16(samples, pcm_rate, self._sample_rate)
            pcm_bytes = samples.tobytes()
        await self._queue.put(pcm_bytes)

    async def recv(self) -> av.AudioFrame:
        pcm_bytes = await self._queue.get()
        num_samples = len(pcm_bytes) // 2
        frame = av.AudioFrame(format="s16", layout="mono", samples=num_samples)
        frame.planes[0].update(pcm_bytes)
        frame.sample_rate = self._sample_rate
        frame.time_base = Fraction(1, self._sample_rate)
        frame.pts = self._pts
        self._pts += num_samples
        return frame


class WebRTCManager:
    def __init__(
        self,
        *,
        target_sample_rate: int,
        output_sample_rate: int,
        ice_servers: list[str],
        audio_handler: Callable[[str, np.ndarray], Awaitable[None]],
        logger: logging.Logger,
    ) -> None:
        self._target_sample_rate = target_sample_rate
        self._audio_handler = audio_handler
        self._logger = logger
        self._pcs: Dict[str, RTCPeerConnection] = {}
        self._audio_tasks: Dict[str, asyncio.Task] = {}
        self._tts_tracks: Dict[str, _TTSAudioTrack] = {}
        self._configuration: Optional[RTCConfiguration] = None
        if ice_servers:
            rtc_servers = [RTCIceServer(urls=server) for server in ice_servers]
            self._configuration = RTCConfiguration(iceServers=rtc_servers)
        self._output_sample_rate = output_sample_rate

    async def start_session(self, session_id: str, offer: RTCSessionDescription) -> RTCSessionDescription:
        await self.close_session(session_id)
        pc = RTCPeerConnection(self._configuration)
        self._pcs[session_id] = pc

        tts_track = _TTSAudioTrack(self._output_sample_rate)
        self._tts_tracks[session_id] = tts_track
        pc.addTrack(tts_track)

        @pc.on("track")
        async def on_track(track: MediaStreamTrack) -> None:
            if track.kind != "audio":
                return
            self._logger.info("WebRTC session %s received remote audio track", session_id)
            consume_task = asyncio.create_task(self._consume_audio(session_id, track))
            self._audio_tasks[session_id] = consume_task

        await pc.setRemoteDescription(offer)
        answer = await pc.createAnswer()
        await pc.setLocalDescription(answer)
        return pc.localDescription  # type: ignore[return-value]

    async def _consume_audio(self, session_id: str, track: MediaStreamTrack) -> None:
        try:
            while True:
                frame = await track.recv()
                pcm = frame.to_ndarray()
                if np.issubdtype(pcm.dtype, np.floating):
                    pcm = np.clip(pcm, -1.0, 1.0)
                    pcm = (pcm * np.iinfo(np.int16).max).astype(np.int16)
                else:
                    pcm = pcm.astype(np.int16, copy=False)

                channels = getattr(frame, "channels", 1) or 1
                if channels > 1:
                    if frame.format.is_planar:
                        pcm = pcm.reshape(channels, -1)
                        mono = pcm.mean(axis=0)
                    else:
                        pcm = pcm.reshape(-1, channels)
                        mono = pcm.mean(axis=1)
                else:
                    mono = pcm

                mono = mono.astype(np.int16, copy=False)
                resampled = _resample_pcm16(mono, frame.sample_rate, self._target_sample_rate)
                await self._audio_handler(session_id, resampled)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._logger.warning("WebRTC session %s audio track ended: %s", session_id, exc)

    def get_tts_track(self, session_id: str) -> Optional[_TTSAudioTrack]:
        return self._tts_tracks.get(session_id)

    async def enqueue_tts_audio(self, session_id: str, pcm_bytes: bytes, sample_rate: int) -> None:
        track = self._tts_tracks.get(session_id)
        if not track:
            raise RuntimeError(f"No WebRTC audio track for session {session_id}")
        await track.enqueue(pcm_bytes, sample_rate)

    async def close_session(self, session_id: str) -> None:
        task = self._audio_tasks.pop(session_id, None)
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        track = self._tts_tracks.pop(session_id, None)
        if track:
            track.stop()
        pc = self._pcs.pop(session_id, None)
        if pc:
            await pc.close()

    def active_sessions(self) -> Dict[str, RTCPeerConnection]:
        return dict(self._pcs)
