#!/usr/bin/env python3
"""Download the official VibeVoice streaming voice presets into the local cache."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import requests

SERVER_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = SERVER_ROOT / ".cache" / "vibevoice" / "voices"

VOICE_PRESET_SLUGS = {
    "Carter": "en-Carter_man",
    "Davis": "en-Davis_man",
    "Emma": "en-Emma_woman",
    "Frank": "en-Frank_man",
    "Grace": "en-Grace_woman",
    "Mike": "en-Mike_man",
    "Samuel": "in-Samuel_man",
}

def _build_download_url(slug: str) -> str:
    return (
        "https://raw.githubusercontent.com/vibevoice-community/VibeVoice/main/"
        f"demo/voices/streaming_model/{slug}.pt"
    )


def download_file(url: str, destination: Path, *, force: bool) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not force:
        print(f"[fetch_vibevoice] Skipping existing {destination.name}")
        return

    print(f"[fetch_vibevoice] Downloading {destination.name} from {url}")
    try:
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        destination.write_bytes(response.content)
    except requests.RequestException as exc:
        raise RuntimeError(f"Failed to download {url}: {exc}") from exc


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--dest",
        type=Path,
        default=DEFAULT_DEST,
        help="Directory where .pt presets will be stored (default: %(default)s)",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Redownload files even if they already exist",
    )
    args = parser.parse_args(argv)

    try:
        for voice, slug in VOICE_PRESET_SLUGS.items():
            download_file(_build_download_url(slug), args.dest / f"{voice}.pt", force=args.force)
    except RuntimeError as exc:
        print(f"[fetch_vibevoice] Error: {exc}", file=sys.stderr)
        return 1

    print(f"[fetch_vibevoice] Voice presets available under {args.dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
