#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from typing import Any
from urllib import error, parse, request


NOTION_VERSION = "2026-03-11"
NOTION_BASE_URL = "https://api.notion.com/v1"
DEFAULT_DATABASE_ID = "4fa9021d-fa73-4f90-8969-d6478553496b"
DEFAULT_DATA_SOURCE_ID = "9a147df0-feed-48fd-837a-c2443b82c870"
DEFAULT_STATE_FILE = (
    Path.home()
    / ".codex"
    / "state"
    / "youtube-video-summary-notion"
    / "processed_items.json"
)
TEXT_CHUNK_SIZE = 2000
API_REGISTRY_LOAD_SECRET = (
    Path.home()
    / ".codex"
    / "skills"
    / "api-credentials-registry"
    / "scripts"
    / "load_secret.py"
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create or update youtube-video-summary-notion rows through the Notion API."
    )
    parser.add_argument("--title", required=True, help="Value for the 标题 property.")
    parser.add_argument("--link", required=True, help="Canonical YouTube link.")
    parser.add_argument(
        "--professional-summary",
        help="Direct value for 专业简洁总结. Prefer the file variant for long text.",
    )
    parser.add_argument(
        "--professional-summary-file",
        type=Path,
        help="Text file for 专业简洁总结.",
    )
    parser.add_argument(
        "--plain-summary",
        help="Direct value for 翻译成人话. Prefer the file variant for long text.",
    )
    parser.add_argument(
        "--plain-summary-file",
        type=Path,
        help="Text file for 翻译成人话.",
    )
    parser.add_argument(
        "--date",
        default=date.today().isoformat(),
        help="整理日期 in YYYY-MM-DD format. Defaults to today.",
    )
    parser.add_argument(
        "--video-id",
        help="Optional YouTube video ID used to resolve an existing Notion row from local state.",
    )
    parser.add_argument(
        "--page-id",
        help="Force-update an existing Notion page ID.",
    )
    parser.add_argument(
        "--page-url",
        help="Force-update an existing Notion page URL.",
    )
    parser.add_argument(
        "--database-id",
        default=DEFAULT_DATABASE_ID,
        help=f"Destination database ID. Defaults to {DEFAULT_DATABASE_ID}.",
    )
    parser.add_argument(
        "--data-source-id",
        default=DEFAULT_DATA_SOURCE_ID,
        help=f"Destination data source ID. Defaults to {DEFAULT_DATA_SOURCE_ID}.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_STATE_FILE,
        help=f"Processed-state file. Defaults to {DEFAULT_STATE_FILE}.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the resolved payload without writing to Notion.",
    )
    return parser.parse_args()


def expand(path: Path) -> Path:
    return path.expanduser().resolve()


def load_text_arg(inline_value: str | None, file_value: Path | None, label: str) -> str:
    if inline_value and file_value:
        raise SystemExit(f"Provide either --{label} or --{label}-file, not both.")
    if file_value:
        return expand(file_value).read_text().strip()
    if inline_value:
        return inline_value.strip()
    raise SystemExit(f"Missing required value: --{label} or --{label}-file")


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


def extract_notion_id(raw_value: str | None) -> str | None:
    if not raw_value:
        return None
    trimmed = raw_value.strip()
    if not trimmed:
        return None
    parsed = parse.urlparse(trimmed)
    if parsed.scheme and parsed.netloc:
        candidates = [segment for segment in parsed.path.split("/") if segment]
        for candidate in reversed(candidates):
            normalized = candidate.split("-")[-1] if "-" in candidate else candidate
            if len(normalized) == 32:
                return (
                    f"{normalized[:8]}-{normalized[8:12]}-{normalized[12:16]}-"
                    f"{normalized[16:20]}-{normalized[20:]}"
                )
        return None
    compact = trimmed.replace("-", "")
    if len(compact) == 32:
        return (
            f"{compact[:8]}-{compact[8:12]}-{compact[12:16]}-"
            f"{compact[16:20]}-{compact[20:]}"
        )
    return None


def resolve_existing_page_id(args: argparse.Namespace) -> tuple[str | None, str]:
    explicit_page_id = extract_notion_id(args.page_id) or extract_notion_id(args.page_url)
    if explicit_page_id:
        return explicit_page_id, "explicit"

    state = load_state(args.state_file)
    items = state.get("items", {})
    by_video_id = state.get("by_video_id", {})
    by_link = state.get("by_link", {})

    if args.video_id:
        item_key = by_video_id.get(args.video_id)
        if item_key and items.get(item_key):
            item = items[item_key]
            page_id = extract_notion_id(item.get("notion_page_id")) or extract_notion_id(
                item.get("notion_page_url")
            )
            if page_id:
                return page_id, "state:video_id"

    item_key = by_link.get(args.link)
    if item_key and items.get(item_key):
        item = items[item_key]
        page_id = extract_notion_id(item.get("notion_page_id")) or extract_notion_id(
            item.get("notion_page_url")
        )
        if page_id:
            return page_id, "state:link"

    return None, "create"


def load_notion_token() -> tuple[str, str]:
    token = os.environ.get("NOTION_ACCESS_TOKEN", "").strip()
    if token:
        return token, "env"

    if API_REGISTRY_LOAD_SECRET.exists():
        result = subprocess.run(
            [sys.executable, str(API_REGISTRY_LOAD_SECRET), "notion"],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            token = result.stdout.strip()
            if token:
                return token, "registry"

    username = os.environ.get("USER", "")
    if username:
        result = subprocess.run(
            [
                "security",
                "find-generic-password",
                "-a",
                username,
                "-s",
                "NOTION_ACCESS_TOKEN",
                "-w",
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            token = result.stdout.strip()
            if token:
                return token, "keychain"

    raise SystemExit(
        "NOTION_ACCESS_TOKEN is missing. Export it in the shell or register it in "
        "api-credentials-registry."
    )


def chunk_text(text: str, size: int = TEXT_CHUNK_SIZE) -> list[str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return [""]
    return [normalized[index : index + size] for index in range(0, len(normalized), size)]


def to_rich_text_array(text: str) -> list[dict[str, Any]]:
    chunks = chunk_text(text)
    rich_text: list[dict[str, Any]] = []
    for chunk in chunks:
        if not chunk:
            continue
        rich_text.append(
            {
                "type": "text",
                "text": {
                    "content": chunk,
                },
            }
        )
    return rich_text


def build_properties(
    title: str,
    link: str,
    professional_summary: str,
    plain_summary: str,
    summary_date: str,
) -> dict[str, Any]:
    return {
        "标题": {
            "title": to_rich_text_array(title),
        },
        "链接": {
            "url": link,
        },
        "专业简洁总结": {
            "rich_text": to_rich_text_array(professional_summary),
        },
        "翻译成人话": {
            "rich_text": to_rich_text_array(plain_summary),
        },
        "整理日期": {
            "date": {
                "start": summary_date,
            }
        },
    }


def notion_request(
    method: str,
    path: str,
    token: str,
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = request.Request(
        url=f"{NOTION_BASE_URL}{path}",
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Notion-Version": NOTION_VERSION,
            "Content-Type": "application/json",
        },
    )
    try:
        with request.urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(f"Notion API {method} {path} failed: HTTP {exc.code}: {details}") from exc


def main() -> None:
    args = parse_args()
    professional_summary = load_text_arg(
        args.professional_summary,
        args.professional_summary_file,
        "professional-summary",
    )
    plain_summary = load_text_arg(
        args.plain_summary,
        args.plain_summary_file,
        "plain-summary",
    )

    token, token_source = load_notion_token()
    existing_page_id, resolution = resolve_existing_page_id(args)
    properties = build_properties(
        title=args.title,
        link=args.link,
        professional_summary=professional_summary,
        plain_summary=plain_summary,
        summary_date=args.date,
    )

    if existing_page_id:
        method = "PATCH"
        path = f"/pages/{existing_page_id}"
        payload: dict[str, Any] = {
            "properties": properties,
        }
        action = "update"
    else:
        method = "POST"
        path = "/pages"
        payload = {
            "parent": {
                "data_source_id": args.data_source_id,
            },
            "properties": properties,
        }
        action = "create"

    result = {
        "action": action,
        "resolved_by": resolution,
        "token_source": token_source,
        "database_id": args.database_id,
        "data_source_id": args.data_source_id,
        "page_id": existing_page_id,
        "request": payload,
    }

    if args.dry_run:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    response = notion_request(method=method, path=path, token=token, payload=payload)
    print(
        json.dumps(
            {
                "action": action,
                "resolved_by": resolution,
                "page_id": response.get("id"),
                "page_url": response.get("url"),
                "request_id": response.get("request_id"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
