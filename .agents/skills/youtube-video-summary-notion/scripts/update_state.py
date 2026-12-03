#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DEFAULT_STATE_FILE = (
    Path.home()
    / ".codex"
    / "state"
    / "youtube-video-summary-notion"
    / "processed_items.json"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Update local processed-state for youtube-video-summary-notion."
    )
    parser.add_argument("--video-id", required=True, help="YouTube video ID.")
    parser.add_argument("--link", required=True, help="Canonical YouTube link.")
    parser.add_argument("--title", required=True, help="Video title.")
    parser.add_argument(
        "--transcript-hash",
        required=True,
        help="Hash of the cleaned transcript used for summarization.",
    )
    parser.add_argument(
        "--notion-page-url",
        required=True,
        help="Final Notion page URL.",
    )
    parser.add_argument(
        "--notion-page-id",
        help="Optional Notion page ID.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_STATE_FILE,
        help=f"Processed-state file. Defaults to {DEFAULT_STATE_FILE}",
    )
    return parser.parse_args()


def expand(path: Path) -> Path:
    return path.expanduser().resolve()


def load_state(path: Path) -> dict[str, Any]:
    path = expand(path)
    if not path.exists():
        return {
            "version": 1,
            "updated_at": None,
            "items": {},
            "by_video_id": {},
            "by_link": {},
            "by_transcript_hash": {},
        }
    payload = json.loads(path.read_text())
    payload.setdefault("items", {})
    payload.setdefault("by_video_id", {})
    payload.setdefault("by_link", {})
    payload.setdefault("by_transcript_hash", {})
    return payload


def main() -> None:
    args = parse_args()
    state_path = expand(args.state_file)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state = load_state(state_path)
    now = datetime.now(timezone.utc).isoformat()

    item_key = f"video:{args.video_id}"
    state["items"][item_key] = {
        "video_id": args.video_id,
        "link": args.link,
        "title": args.title,
        "transcript_hash": args.transcript_hash,
        "notion_page_url": args.notion_page_url,
        "notion_page_id": args.notion_page_id,
        "processed_at": now,
    }
    state["by_video_id"][args.video_id] = item_key
    state["by_link"][args.link] = item_key
    state["by_transcript_hash"][args.transcript_hash] = item_key
    state["updated_at"] = now

    state_path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n")
    print(f"Updated state file: {state_path}")
    print(f"Stored video: {args.video_id}")


if __name__ == "__main__":
    main()
