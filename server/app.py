"""FastAPI application wiring for the voice conversation server."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path
from typing import Any, Dict, Set

import numpy as np
from aiortc import RTCSessionDescription
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import (
    AUDIO_TRANSPORT_MODE,
    BARGE_IN_ENABLED,
    FRAME_SIZE,
    LOG_PREFIX,
    SAMPLE_RATE,
    TTS_BACKEND,
    TTS_ENABLED,
    TTS_LANG,
    TTS_SPEED,
    TTS_VOICE,
    VIBEVOICE_VOICE,
    WEBRTC_ICE_SERVERS,
    WEBRTC_OUTPUT_SAMPLE_RATE,
)
from llm import (
    generate_llm_response,
    get_llm_backend,
    get_llm_model_id,
    is_llm_ready,
    wait_until_ready,
    warm_llm,
)
from transcription import transcribe_audio
from vad import UtteranceDetector
from tts import synthesize_speech, warm_tts, is_tts_enabled
from webrtc import WebRTCManager

logger = logging.getLogger("voice_server")
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
logger.setLevel(logging.INFO)
logger.propagate = False

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = Path(__file__).resolve().parent
CLIENT_DIST_DIR = BASE_DIR.parent / "client" / "dist"
INDEX_FILE = CLIENT_DIST_DIR / "index.html"
ASSETS_DIR = CLIENT_DIST_DIR / "assets"
ROOT_STATIC_FILES = ["favicon.ico", "manifest.webmanifest", "robots.txt"]

if CLIENT_DIST_DIR.exists():
    logger.info("%s Serving compiled client from %s", LOG_PREFIX, CLIENT_DIST_DIR)
    if ASSETS_DIR.exists():
        app.mount("/assets", StaticFiles(directory=ASSETS_DIR), name="assets")
    else:
        logger.warning("%s Client assets directory missing at %s", LOG_PREFIX, ASSETS_DIR)
else:
    logger.info("%s Compiled client directory not found at %s", LOG_PREFIX, CLIENT_DIST_DIR)


@app.get("/", include_in_schema=False)
async def serve_root() -> FileResponse:
    if INDEX_FILE.exists():
        return FileResponse(INDEX_FILE)
    raise HTTPException(status_code=404, detail="Client build not found")


def _make_static_route(file_path: Path):
    async def _static() -> FileResponse:
        if file_path.exists():
            return FileResponse(file_path)
        raise HTTPException(status_code=404, detail="Asset not found")

    return _static


for static_name in ROOT_STATIC_FILES:
    static_path = CLIENT_DIST_DIR / static_name
    if static_path.exists():
        app.get(f"/{static_name}", include_in_schema=False)(_make_static_route(static_path))


@app.on_event("startup")
async def startup_event() -> None:
    asyncio.create_task(_warm_llm_background())
    if TTS_ENABLED and is_tts_enabled():
        asyncio.create_task(_warm_tts_background())

sessions: Dict[str, UtteranceDetector] = {}
session_utt_counters: Dict[str, int] = {}
session_tasks: Dict[str, Set[asyncio.Task]] = {}
session_processing_tasks: Dict[str, Dict[asyncio.Task, int]] = {}
session_generation_counters: Dict[str, int] = {}
session_active_generations: Dict[str, int] = {}
session_tts_enabled: Dict[str, bool] = {}
session_sockets: Dict[str, WebSocket] = {}
session_audio_routes: Dict[str, str] = {}
session_audio_buffers: Dict[str, np.ndarray] = {}
session_webrtc_sample_totals: Dict[str, int] = {}
session_webrtc_last_logged_samples: Dict[str, int] = {}


def _build_server_state_payload(session_id: str) -> dict[str, Any]:
    tts_info: dict[str, Any] = {
        "enabled": session_tts_enabled.get(session_id, False),
        "backend": TTS_BACKEND,
    }
    if TTS_BACKEND == "vibevoice":
        tts_info.update({
            "voice": VIBEVOICE_VOICE,
        })
    else:
        tts_info.update({
            "voice": TTS_VOICE,
            "language": TTS_LANG,
            "speed": TTS_SPEED,
        })

    llm_info = {
        "backend": get_llm_backend(),
        "model_id": get_llm_model_id(),
        "ready": is_llm_ready(),
    }

    return {
        "type": "server_state",
        "session_id": session_id,
        "tts": tts_info,
        "llm": llm_info,
        "audio": {
            "sample_rate": SAMPLE_RATE,
            "frame_size": FRAME_SIZE,
            "transport_mode": AUDIO_TRANSPORT_MODE,
            "active_transport": session_audio_routes.get(session_id, "websocket"),
            "webrtc": {
                "available": bool(WEBRTC_ICE_SERVERS),
                "ice_servers": WEBRTC_ICE_SERVERS,
                "output_sample_rate": WEBRTC_OUTPUT_SAMPLE_RATE,
            },
        },
    }


def _remove_session_task(session_id: str, task: asyncio.Task) -> None:
    tasks = session_tasks.get(session_id)
    if tasks is not None:
        tasks.discard(task)
    processing = session_processing_tasks.get(session_id)
    if processing is not None:
        processing.pop(task, None)


async def _send_audio_payload(
    session_id: str,
    audio_bytes: bytes,
    sample_rate: int,
    websocket: WebSocket,
) -> None:
    route = session_audio_routes.get(session_id, "websocket")
    if route == "webrtc":
        track = webrtc_manager.get_tts_track(session_id)
        if track:
            try:
                await webrtc_manager.enqueue_tts_audio(session_id, audio_bytes, sample_rate)
                return
            except Exception as exc:
                logger.warning(
                    "%s Session %s failed to stream audio via WebRTC, falling back to WebSocket: %s",
                    LOG_PREFIX,
                    session_id,
                    exc,
                )
        else:
            logger.warning(
                "%s Session %s requested WebRTC audio but no track is available; using WebSocket",
                LOG_PREFIX,
                session_id,
            )
        session_audio_routes[session_id] = "websocket"
    await websocket.send_bytes(audio_bytes)


async def _ingest_audio_samples(
    session_id: str,
    samples: np.ndarray,
    websocket: WebSocket,
) -> None:
    detector = sessions.get(session_id)
    if detector is None:
        logger.warning("%s Session %s missing audio detector", LOG_PREFIX, session_id)
        return

    buffer = session_audio_buffers.setdefault(session_id, np.empty(0, dtype=np.int16))
    if buffer.size:
        samples = np.concatenate((buffer, samples))

    if samples.size < FRAME_SIZE:
        session_audio_buffers[session_id] = samples.copy()
        return

    remainder = samples.shape[0] % FRAME_SIZE
    if remainder:
        session_audio_buffers[session_id] = samples[-remainder:].copy()
        samples = samples[:-remainder]
    else:
        session_audio_buffers[session_id] = np.empty(0, dtype=np.int16)

    utterances = detector.process_samples(samples)

    for utterance in utterances:
        session_utt_counters[session_id] += 1
        utt_id = session_utt_counters[session_id]

        num_samples = int(utterance.shape[0])
        duration_sec = num_samples / float(SAMPLE_RATE)

        logger.info(
            "%s Session %s detected utterance %d (%d samples, %.2fs)",
            LOG_PREFIX,
            session_id,
            utt_id,
            num_samples,
            duration_sec,
        )

        if BARGE_IN_ENABLED:
            generation_id = _register_generation(session_id)
            await _handle_barge_in(
                websocket,
                session_id,
                reason="new_utterance",
                new_utterance_id=utt_id,
            )
        else:
            generation_id = session_active_generations.get(session_id, 0)

        await websocket.send_json({
            "type": "utterance",
            "session_id": session_id,
            "utterance_id": utt_id,
            "sample_rate": SAMPLE_RATE,
            "num_samples": num_samples,
            "duration_seconds": duration_sec,
        })

        task = asyncio.create_task(
            _process_utterance(
                websocket,
                session_id,
                utt_id,
                utterance.copy(),
                generation_id,
            )
        )

        session_tasks[session_id].add(task)
        session_processing_tasks[session_id][task] = utt_id
        task.add_done_callback(
            lambda t, sid=session_id: _remove_session_task(sid, t)
        )


async def _handle_webrtc_audio_frame(session_id: str, samples: np.ndarray) -> None:
    websocket = session_sockets.get(session_id)
    if websocket is None:
        logger.warning(
            "%s Dropping WebRTC audio for session %s without control channel",
            LOG_PREFIX,
            session_id,
        )
        return

    total_samples = session_webrtc_sample_totals.get(session_id, 0) + samples.shape[0]
    session_webrtc_sample_totals[session_id] = total_samples
    last_logged = session_webrtc_last_logged_samples.get(session_id)
    if last_logged is None:
        logger.info(
            "%s Session %s received first WebRTC audio chunk (%d samples)",
            LOG_PREFIX,
            session_id,
            samples.shape[0],
        )
        session_webrtc_last_logged_samples[session_id] = total_samples
    elif total_samples - last_logged >= SAMPLE_RATE:
        duration_sec = total_samples / float(SAMPLE_RATE)
        logger.info(
            "%s Session %s ingested %.2fs of WebRTC audio so far",
            LOG_PREFIX,
            session_id,
            duration_sec,
        )
        session_webrtc_last_logged_samples[session_id] = total_samples

    await _ingest_audio_samples(session_id, samples, websocket)


webrtc_manager = WebRTCManager(
    target_sample_rate=SAMPLE_RATE,
    output_sample_rate=WEBRTC_OUTPUT_SAMPLE_RATE,
    ice_servers=WEBRTC_ICE_SERVERS,
    audio_handler=_handle_webrtc_audio_frame,
    logger=logger,
)


def _split_tts_fragments(text: str) -> list[str]:
    """Split LLM output into smaller phrases for incremental TTS."""
    stripped = text.strip()
    if not stripped:
        return []

    fragments: list[str] = []
    buffer: list[str] = []
    punctuation = {".", "?", "!", ";", ":", ","}

    def flush_buffer() -> None:
        if buffer:
            chunk = "".join(buffer).strip()
            buffer.clear()
            if chunk:
                fragments.append(chunk)

    for char in stripped:
        buffer.append(char)
        if char in punctuation or char == "\n":
            flush_buffer()

    flush_buffer()

    # If any fragment is overly long (e.g., no punctuation), split on spaces.
    MAX_CHARS = 240
    normalized: list[str] = []
    for fragment in fragments:
        if len(fragment) <= MAX_CHARS:
            normalized.append(fragment)
            continue
        words = fragment.split()
        current: list[str] = []
        for word in words:
            tentative = (" ".join(current + [word])).strip()
            if len(tentative) > MAX_CHARS and current:
                normalized.append(" ".join(current).strip())
                current = [word]
            else:
                current.append(word)
        if current:
            normalized.append(" ".join(current).strip())

    return normalized


async def _deliver_assistant_response(
    websocket: WebSocket,
    session_id: str,
    utterance_id: int,
    text: str,
    generation_id: int,
    loop: asyncio.AbstractEventLoop | None = None,
) -> None:
    await websocket.send_json({
        "type": "llm_response",
        "session_id": session_id,
        "utterance_id": utterance_id,
        "text": text,
    })

    fragments = _split_tts_fragments(text)
    total_fragments = len(fragments)
    loop = loop or asyncio.get_running_loop()

    if TTS_ENABLED and is_tts_enabled() and total_fragments:
        for index, fragment in enumerate(fragments, start=1):
            if generation_id != session_active_generations.get(session_id):
                logger.info(
                    "%s Session %s aborting TTS chunk %d/%d for utterance %d (stale generation)",
                    LOG_PREFIX,
                    session_id,
                    index,
                    total_fragments,
                    utterance_id,
                )
                return

            status_message = (
                f"Generating spoken response ({index}/{total_fragments})..."
                if total_fragments > 1
                else "Generating spoken response..."
            )
            await websocket.send_json({
                "type": "llm_status",
                "session_id": session_id,
                "utterance_id": utterance_id,
                "status": "speaking",
                "message": status_message,
            })

            truncated_fragment = fragment if len(fragment) <= 120 else fragment[:117] + "..."
            logger.info(
                "%s Session %s TTS chunk %d/%d for utterance %d (%d chars): %s",
                LOG_PREFIX,
                session_id,
                index,
                total_fragments,
                utterance_id,
                len(fragment),
                truncated_fragment,
            )

            try:
                audio_bytes, tts_sample_rate = await loop.run_in_executor(
                    None,
                    synthesize_speech,
                    fragment,
                )
            except Exception as exc:
                logger.exception(
                    "%s Session %s Kokoro TTS failed for utterance %d chunk %d/%d: %s",
                    LOG_PREFIX,
                    session_id,
                    utterance_id,
                    index,
                    total_fragments,
                    exc,
                )
                await websocket.send_json({
                    "type": "error",
                    "session_id": session_id,
                    "message": f"Text-to-speech failed: {exc}",
                })
                break

            if generation_id != session_active_generations.get(session_id):
                logger.info(
                    "%s Session %s skipping streamed audio for utterance %d chunk %d/%d (stale generation)",
                    LOG_PREFIX,
                    session_id,
                    utterance_id,
                    index,
                    total_fragments,
                )
                return

            if audio_bytes:
                await _send_audio_payload(session_id, audio_bytes, tts_sample_rate, websocket)
                logger.info(
                    "%s Session %s streamed TTS audio chunk %d/%d for utterance %d (sr=%d, bytes=%d)",
                    LOG_PREFIX,
                    session_id,
                    index,
                    total_fragments,
                    utterance_id,
                    tts_sample_rate,
                    len(audio_bytes),
                )

    await websocket.send_json({
        "type": "llm_status",
        "session_id": session_id,
        "utterance_id": utterance_id,
        "status": "complete",
    })
    logger.info(
        "%s Session %s LLM response delivered for utterance %d",
        LOG_PREFIX,
        session_id,
        utterance_id,
    )


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


class WebRTCOffer(BaseModel):
    session_id: str
    sdp: str
    type: str


@app.post("/webrtc/offer")
async def webrtc_offer(payload: WebRTCOffer) -> dict[str, str]:
    if payload.session_id not in session_sockets:
        raise HTTPException(status_code=400, detail="Session must be connected over WebSocket before negotiating WebRTC")
    if not WEBRTC_ICE_SERVERS:
        raise HTTPException(status_code=400, detail="WebRTC support is disabled on this server")

    offer = RTCSessionDescription(sdp=payload.sdp, type=payload.type)
    answer = await webrtc_manager.start_session(payload.session_id, offer)
    session_audio_routes[payload.session_id] = "webrtc"
    logger.info("%s Session %s negotiated WebRTC audio transport", LOG_PREFIX, payload.session_id)
    return {"session_id": payload.session_id, "sdp": answer.sdp, "type": answer.type}


@app.websocket("/ws/audio")
async def audio_ws(websocket: WebSocket, session_id: str = Query(None)) -> None:
    await websocket.accept()

    if not session_id:
        session_id = str(uuid.uuid4())
        logger.info("%s Assigned new session_id=%s", LOG_PREFIX, session_id)
    else:
        logger.info("%s Incoming connection with session_id=%s", LOG_PREFIX, session_id)

    detector = sessions.setdefault(session_id, UtteranceDetector())
    session_utt_counters.setdefault(session_id, 0)
    session_tasks.setdefault(session_id, set())
    session_processing_tasks.setdefault(session_id, {})
    session_generation_counters.setdefault(session_id, 0)
    session_active_generations.setdefault(session_id, 0)
    session_tts_enabled[session_id] = bool(TTS_ENABLED and is_tts_enabled())
    session_sockets[session_id] = websocket
    session_audio_routes[session_id] = "websocket"
    session_audio_buffers.setdefault(session_id, np.empty(0, dtype=np.int16))

    await websocket.send_json({"type": "session", "session_id": session_id})
    await websocket.send_json({
           "type": "tts_status",
           "session_id": session_id,
           "enabled": session_tts_enabled.get(session_id, False),
    })
    await websocket.send_json(_build_server_state_payload(session_id))
    logger.info(
        "%s Session %s handshake completed (tts_enabled=%s)",
        LOG_PREFIX,
        session_id,
        session_tts_enabled.get(session_id, False),
    )

    if is_llm_ready():
        await websocket.send_json({
            "type": "llm_status",
            "session_id": session_id,
            "utterance_id": 0,
            "status": "ready",
            "message": f"Assistant is ready (backend: {get_llm_backend()}, model: {get_llm_model_id()}).",
        })
        logger.info("%s Session %s notified assistant ready immediately", LOG_PREFIX, session_id)
    else:
        await websocket.send_json({
            "type": "llm_status",
            "session_id": session_id,
            "utterance_id": 0,
            "status": "loading",
            "message": "Loading assistant model...",
        })
        logger.info("%s Session %s awaiting assistant warm-up", LOG_PREFIX, session_id)
        readiness_task = asyncio.create_task(
            _notify_llm_ready(websocket, session_id)
        )
        session_tasks[session_id].add(readiness_task)
        readiness_task.add_done_callback(
            lambda t, sid=session_id: _remove_session_task(sid, t)
        )

    try:
        while True:
            message = await websocket.receive()

            message_type = message.get("type")
            if message_type == "websocket.disconnect":
                logger.info("%s Session %s disconnected", LOG_PREFIX, session_id)
                break
            if message_type != "websocket.receive":
                continue

            text_payload = message.get("text")
            if text_payload:
                try:
                    data = json.loads(text_payload)
                except json.JSONDecodeError:
                    logger.warning("%s Session %s received invalid JSON payload", LOG_PREFIX, session_id)
                    continue

                if data.get("type") == "text":
                    truncated_text = data.get("text", "")
                    if truncated_text and len(truncated_text) > 200:
                        truncated_text = truncated_text[:200] + "..."
                    logger.info("%s Session %s received text input: %s", LOG_PREFIX, session_id, truncated_text)

                    original_text = data.get("text", "")
                    stripped_text = original_text.strip()

                    if stripped_text.lower().startswith("/say"):
                        manual_response = stripped_text[4:].strip()
                        if not manual_response:
                            await websocket.send_json({
                                "type": "system",
                                "session_id": session_id,
                                "message": "Nothing to say. Provide text after /say.",
                            })
                            continue

                        session_utt_counters[session_id] += 1
                        utt_id = session_utt_counters[session_id]
                        generation_id = _register_generation(session_id)
                        await _handle_barge_in(
                            websocket,
                            session_id,
                            reason="manual_text",
                            new_utterance_id=utt_id,
                        )

                        task = asyncio.create_task(
                            _process_manual_text(
                                websocket,
                                session_id,
                                utt_id,
                                manual_response,
                                generation_id,
                            )
                        )
                        session_tasks[session_id].add(task)
                        session_processing_tasks[session_id][task] = utt_id
                        task.add_done_callback(
                            lambda t, sid=session_id: _remove_session_task(sid, t)
                        )
                        continue

                    if BARGE_IN_ENABLED:
                        _register_generation(session_id)
                        await _handle_barge_in(
                            websocket,
                            session_id,
                            reason="text",
                            new_utterance_id=None,
                        )
                    await websocket.send_json({
                        "type": "text",
                        "text": f"Server received: {data.get('text', '')}",
                        "session_id": session_id,
                    })
                continue

                if data.get("type") == "command":
                    command = (data.get("command") or "").lower()
                    if command == "stop":
                        generation_id = _register_generation(session_id)
                        await _handle_barge_in(
                            websocket,
                            session_id,
                            reason="manual_stop",
                            new_utterance_id=None,
                            force=True,
                        )
                        logger.info("%s Session %s received manual stop command", LOG_PREFIX, session_id)
                        await websocket.send_json({
                            "type": "system",
                            "session_id": session_id,
                            "message": "Assistant output stopped by user.",
                        })
                    else:
                        logger.warning("%s Session %s received unknown command: %s", LOG_PREFIX, session_id, command)
                        await websocket.send_json({
                            "type": "system",
                            "session_id": session_id,
                            "message": f"Unknown command: {command}",
                        })
                    continue

            audio_payload = message.get("bytes")
            if not audio_payload:
                continue

            samples = np.frombuffer(audio_payload, dtype=np.int16)
            logger.info(
                "%s Session %s received audio chunk (%d samples)",
                LOG_PREFIX,
                session_id,
                samples.shape[0],
            )
            await _ingest_audio_samples(session_id, samples, websocket)

    except WebSocketDisconnect:
        logger.info("%s Session %s disconnected (client closed)", LOG_PREFIX, session_id)
    except Exception as exc:
        logger.exception("%s WebSocket error for session %s: %s", LOG_PREFIX, session_id, exc)
        await websocket.close()
    finally:
        tasks = session_tasks.pop(session_id, set())
        for task in tasks:
            task.cancel()
        sessions.pop(session_id, None)
        session_utt_counters.pop(session_id, None)
        session_processing_tasks.pop(session_id, None)
        session_generation_counters.pop(session_id, None)
        session_active_generations.pop(session_id, None)
        session_tts_enabled.pop(session_id, None)
        session_sockets.pop(session_id, None)
        session_audio_routes.pop(session_id, None)
        session_audio_buffers.pop(session_id, None)
        session_webrtc_sample_totals.pop(session_id, None)
        session_webrtc_last_logged_samples.pop(session_id, None)
        await webrtc_manager.close_session(session_id)

async def _notify_llm_ready(websocket: WebSocket, session_id: str) -> None:
    try:
        await wait_until_ready()
        await websocket.send_json({
            "type": "llm_status",
            "session_id": session_id,
            "utterance_id": 0,
            "status": "ready",
            "message": f"Assistant is ready (backend: {get_llm_backend()}, model: {get_llm_model_id()}).",
        })
        logger.info("%s Session %s notified LLM ready", LOG_PREFIX, session_id)
    except asyncio.CancelledError:
        logger.info("%s Session %s readiness notification cancelled", LOG_PREFIX, session_id)
    except Exception as exc:
        logger.debug(
            "%s Failed to notify session %s about LLM readiness: %s",
            LOG_PREFIX,
            session_id,
            exc,
        )


async def _process_utterance(
    websocket: WebSocket,
    session_id: str,
    utterance_id: int,
    audio_samples: np.ndarray,
    generation_id: int,
) -> None:
    loop = asyncio.get_running_loop()

    try:
        logger.info(
            "%s Session %s transcribing utterance %d",
            LOG_PREFIX,
            session_id,
            utterance_id,
        )
        transcription = await loop.run_in_executor(
            None,
            transcribe_audio,
            audio_samples,
            SAMPLE_RATE,
        )

        if generation_id != session_active_generations.get(session_id):
            logger.info(
                "%s Session %s skipping transcription for utterance %d (stale generation)",
                LOG_PREFIX,
                session_id,
                utterance_id,
            )
            return

        await websocket.send_json({
            "type": "transcription",
            "session_id": session_id,
            "utterance_id": utterance_id,
            "text": transcription,
        })

        truncated_transcription = transcription
        if truncated_transcription and len(truncated_transcription) > 200:
            truncated_transcription = truncated_transcription[:200] + "..."
        logger.info(
            "%s Session %s transcription ready for utterance %d: %s",
            LOG_PREFIX,
            session_id,
            utterance_id,
            truncated_transcription,
        )

        if transcription.strip():
            logger.info(
                "%s Session %s generating LLM response for utterance %d",
                LOG_PREFIX,
                session_id,
                utterance_id,
            )
            await websocket.send_json({
                "type": "llm_status",
                "session_id": session_id,
                "utterance_id": utterance_id,
                "status": "thinking",
                "message": "Assistant is thinking...",
            })
            llm_response = await loop.run_in_executor(
                None,
                generate_llm_response,
                transcription,
            )

            if generation_id != session_active_generations.get(session_id):
                logger.info(
                    "%s Session %s skipping LLM response for utterance %d (stale generation)",
                    LOG_PREFIX,
                    session_id,
                    utterance_id,
                )
                return

            await _deliver_assistant_response(
                websocket,
                session_id,
                utterance_id,
                llm_response,
                generation_id,
                loop,
            )

    except asyncio.CancelledError:
        logger.info(
            "%s Session %s utterance %d task cancelled",
            LOG_PREFIX,
            session_id,
            utterance_id,
        )
        raise
    except Exception as exc:
        logger.exception(
            "%s Session %s processing error for utterance %d: %s",
            LOG_PREFIX,
            session_id,
            utterance_id,
            exc,
        )
        await websocket.send_json({
            "type": "error",
            "session_id": session_id,
            "message": f"Processing failed: {exc}",
        })


async def _process_manual_text(
    websocket: WebSocket,
    session_id: str,
    utterance_id: int,
    response_text: str,
    generation_id: int,
) -> None:
    loop = asyncio.get_running_loop()
    try:
        await _deliver_assistant_response(
            websocket,
            session_id,
            utterance_id,
            response_text,
            generation_id,
            loop,
        )
    except asyncio.CancelledError:
        logger.info(
            "%s Session %s manual response task cancelled for utterance %d",
            LOG_PREFIX,
            session_id,
            utterance_id,
        )
        raise
    except Exception as exc:
        logger.exception(
            "%s Session %s manual response error for utterance %d: %s",
            LOG_PREFIX,
            session_id,
            utterance_id,
            exc,
        )
        await websocket.send_json({
            "type": "error",
            "session_id": session_id,
            "message": f"Manual response failed: {exc}",
        })


async def _warm_llm_background() -> None:
    loop = asyncio.get_running_loop()
    try:
        logger.info("%s Pre-warming LLM model", LOG_PREFIX)
        await loop.run_in_executor(None, warm_llm)
        logger.info("%s LLM pre-warm complete", LOG_PREFIX)
    except Exception as exc:
        logger.exception("%s Failed to pre-warm LLM: %s", LOG_PREFIX, exc)


async def _warm_tts_background() -> None:
    loop = asyncio.get_running_loop()
    backend_label = {
        "piper": "Piper",
        "vibevoice": "VibeVoice",
    }.get(TTS_BACKEND, "Kokoro")
    try:
        logger.info("%s Pre-warming %s TTS", LOG_PREFIX, backend_label)
        await loop.run_in_executor(None, warm_tts)
        logger.info("%s %s TTS pre-warm complete", LOG_PREFIX, backend_label)
    except FileNotFoundError as exc:
        logger.warning("%s Skipping %s TTS warm-up: %s", LOG_PREFIX, backend_label, exc)
    except Exception as exc:
        logger.exception("%s Failed to pre-warm %s TTS: %s", LOG_PREFIX, backend_label, exc)


def _register_generation(session_id: str) -> int:
    counter = session_generation_counters.get(session_id, 0) + 1
    session_generation_counters[session_id] = counter
    session_active_generations[session_id] = counter
    return counter


async def _handle_barge_in(
    websocket: WebSocket,
    session_id: str,
    *,
    reason: str,
    new_utterance_id: int | None = None,
    force: bool = False,
) -> None:
    if not BARGE_IN_ENABLED and not force:
        return

    processing = session_processing_tasks.get(session_id)
    if not processing:
        return

    cancelled_ids = []
    for task, utt_id in list(processing.items()):
        if not task.done():
            task.cancel()
            cancelled_ids.append(utt_id)
        processing.pop(task, None)

    if not cancelled_ids:
        return

    message = {
        "type": "barge_in",
        "session_id": session_id,
        "cancelled_utterance_ids": cancelled_ids,
        "reason": reason,
    }
    if new_utterance_id is not None:
        message["new_utterance_id"] = new_utterance_id

    await websocket.send_json(message)

    for utt_id in cancelled_ids:
        await websocket.send_json({
            "type": "llm_status",
            "session_id": session_id,
            "utterance_id": utt_id,
            "status": "cancelled",
            "message": "Assistant response interrupted.",
        })
