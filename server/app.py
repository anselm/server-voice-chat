"""FastAPI application wiring for the voice conversation server."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from pathlib import Path
from typing import Dict, Set

import numpy as np
from fastapi import FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from config import BARGE_IN_ENABLED, FRAME_SIZE, LOG_PREFIX, SAMPLE_RATE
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

sessions: Dict[str, UtteranceDetector] = {}
session_utt_counters: Dict[str, int] = {}
session_tasks: Dict[str, Set[asyncio.Task]] = {}
session_processing_tasks: Dict[str, Dict[asyncio.Task, int]] = {}
session_generation_counters: Dict[str, int] = {}
session_active_generations: Dict[str, int] = {}


def _remove_session_task(session_id: str, task: asyncio.Task) -> None:
    tasks = session_tasks.get(session_id)
    if tasks is not None:
        tasks.discard(task)
    processing = session_processing_tasks.get(session_id)
    if processing is not None:
        processing.pop(task, None)


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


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

    await websocket.send_json({"type": "session", "session_id": session_id})
    logger.info("%s Session %s handshake completed", LOG_PREFIX, session_id)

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

            remainder = samples.shape[0] % FRAME_SIZE
            if remainder:
                samples = samples[:-remainder]
            if samples.size == 0:
                continue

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

            await websocket.send_json({
                "type": "llm_response",
                "session_id": session_id,
                "utterance_id": utterance_id,
                "text": llm_response,
            })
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


async def _warm_llm_background() -> None:
    loop = asyncio.get_running_loop()
    try:
        logger.info("%s Pre-warming LLM model", LOG_PREFIX)
        await loop.run_in_executor(None, warm_llm)
        logger.info("%s LLM pre-warm complete", LOG_PREFIX)
    except Exception as exc:
        logger.exception("%s Failed to pre-warm LLM: %s", LOG_PREFIX, exc)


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
) -> None:
    if not BARGE_IN_ENABLED:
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
