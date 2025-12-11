"""FastAPI application wiring for the voice conversation server."""

from __future__ import annotations

import json
import uuid
from typing import Dict

import numpy as np
from fastapi import FastAPI, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from config import FRAME_SIZE, SAMPLE_RATE
from llm import generate_llm_response
from transcription import transcribe_audio
from vad import UtteranceDetector

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

sessions: Dict[str, UtteranceDetector] = {}
session_utt_counters: Dict[str, int] = {}


@app.get("/health")
async def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


@app.websocket("/ws/audio")
async def audio_ws(websocket: WebSocket, session_id: str = Query(None)) -> None:
    await websocket.accept()

    if not session_id:
        session_id = str(uuid.uuid4())

    detector = sessions.get(session_id)
    if detector is None:
        detector = UtteranceDetector()
        sessions[session_id] = detector

    if session_id not in session_utt_counters:
        session_utt_counters[session_id] = 0

    await websocket.send_json({"type": "session", "session_id": session_id})

    try:
        while True:
            message = await websocket.receive()

            message_type = message.get("type")
            if message_type == "websocket.disconnect":
                break
            if message_type != "websocket.receive":
                continue

            text_payload = message.get("text")
            if text_payload:
                try:
                    data = json.loads(text_payload)
                except json.JSONDecodeError:
                    continue

                if data.get("type") == "text":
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

                await websocket.send_json({
                    "type": "utterance",
                    "session_id": session_id,
                    "utterance_id": utt_id,
                    "sample_rate": SAMPLE_RATE,
                    "num_samples": num_samples,
                    "duration_seconds": duration_sec,
                })

                try:
                    transcription = transcribe_audio(utterance, SAMPLE_RATE)

                    await websocket.send_json({
                        "type": "transcription",
                        "session_id": session_id,
                        "utterance_id": utt_id,
                        "text": transcription,
                    })

                    if transcription.strip():
                        llm_response = generate_llm_response(transcription)

                        await websocket.send_json({
                            "type": "llm_response",
                            "session_id": session_id,
                            "utterance_id": utt_id,
                            "text": llm_response,
                        })

                except Exception as exc:
                    await websocket.send_json({
                        "type": "error",
                        "session_id": session_id,
                        "message": f"Processing failed: {exc}",
                    })

    except WebSocketDisconnect:
        pass
    except Exception as exc:
        print(f"WebSocket error for session {session_id}: {exc}")
        await websocket.close()
