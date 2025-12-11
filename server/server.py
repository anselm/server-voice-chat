"""Application entry point for the voice conversation server."""

from __future__ import annotations

from app import app


if __name__ == "__main__":
    import uvicorn

    print("Starting Voice Conversation Server...")
    print("WebSocket endpoint: ws://0.0.0.0:8080/ws/audio")
    print("Health check: http://0.0.0.0:8080/health")

    uvicorn.run(app, host="0.0.0.0", port=8080)
