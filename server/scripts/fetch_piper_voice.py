#!/usr/bin/env python3
"""Download Piper voice assets into the configured cache directory."""

from __future__ import annotations

import argparse
import ssl
import sys
import urllib.request
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:  # pragma: no cover - path setup
    sys.path.insert(0, str(ROOT_DIR))

_UNVERIFIED_SSL_CONTEXT = ssl._create_unverified_context()

# Reuse the server's configuration defaults so the files land where the backend expects.
try:
    from config import PIPER_CONFIG_PATH, PIPER_MODEL_PATH
except Exception as exc:  # pragma: no cover - script invocation only
    print(f"Failed to import server config: {exc}", file=sys.stderr)
    sys.exit(1)

DEFAULT_REMOTE_PREFIX = "en/en_US/amy/medium/en_US-amy-medium"
DEFAULT_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"


def _download(url: str, destination: Path, overwrite: bool) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not overwrite:
        print(f"Skipping {destination} (already exists)")
        return

    print(f"Downloading {url} -> {destination}")
    try:
        with urllib.request.urlopen(url, context=_UNVERIFIED_SSL_CONTEXT) as response, destination.open("wb") as handle:
            handle.write(response.read())
    except Exception as exc:
        destination.unlink(missing_ok=True)
        raise RuntimeError(f"Failed to download {url}: {exc}") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch Piper voice model/config files")
    parser.add_argument(
        "--remote-prefix",
        default=DEFAULT_REMOTE_PREFIX,
        help="Remote path prefix under rhasspy/piper-voices (e.g., 'en/en_US/amy/medium/en_US-amy-medium')",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help="Base URL for Piper voices repository",
    )
    parser.add_argument(
        "--model-path",
        default=PIPER_MODEL_PATH,
        help="Destination path for the .onnx model",
    )
    parser.add_argument(
        "--config-path",
        default=PIPER_CONFIG_PATH,
        help="Destination path for the .onnx.json config",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Overwrite files if they already exist",
    )
    args = parser.parse_args(argv)

    remote_model = f"{args.base_url.rstrip('/')}/{args.remote_prefix}.onnx"
    remote_config = f"{args.base_url.rstrip('/')}/{args.remote_prefix}.onnx.json"

    try:
        _download(remote_model, Path(args.model_path).expanduser(), args.overwrite)
        _download(remote_config, Path(args.config_path).expanduser(), args.overwrite)
    except Exception as exc:
        print(exc, file=sys.stderr)
        return 1

    print("Piper voice assets ready.")
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    raise SystemExit(main())
