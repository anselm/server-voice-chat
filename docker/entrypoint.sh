#!/usr/bin/env bash
set -Eeuo pipefail

ENV_FILE_PATH="${ENV_FILE:-./.env.local}"
CLIENT_ENV_PATH="./client/.env.local"

if [ -f "$ENV_FILE_PATH" ]; then
  echo "Loading environment from $ENV_FILE_PATH"
  set -a
  . "$ENV_FILE_PATH"
  set +a
  if [ ! -f "$CLIENT_ENV_PATH" ]; then
    cp "$ENV_FILE_PATH" "$CLIENT_ENV_PATH"
  fi
elif [ -f "$CLIENT_ENV_PATH" ]; then
  echo "Loading environment from $CLIENT_ENV_PATH"
  set -a
  . "$CLIENT_ENV_PATH"
  set +a
else
  echo "Environment file $ENV_FILE_PATH not found; proceeding without it"
fi

export TTS_ENABLED="${TTS_ENABLED:-true}"

echo "Starting Voice Conversation Server on port ${PORT:-8080}"
exec uvicorn server.app:app --host 0.0.0.0 --port "${PORT:-8080}"
