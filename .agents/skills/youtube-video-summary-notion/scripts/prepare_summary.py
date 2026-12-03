#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any


DEFAULT_STATE_FILE = (
    Path.home()
    / ".codex"
    / "state"
    / "youtube-video-summary-notion"
    / "processed_items.json"
)
DEFAULT_WORKFLOW_ROOT = Path("/Volumes/T7/youtube-video-summary-workflow")
HAN_RE = re.compile(r"[\u4e00-\u9fff]")
CHINESE_SPACE_RE = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")
MULTISPACE_RE = re.compile(r"[ \t]+")
MULTIBLANK_RE = re.compile(r"\n{3,}")
PUNCT_REPEAT_RE = re.compile(r"([。！？!?，,；;：:])\1+")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])")
SOFT_SENTENCE_SPLIT_RE = re.compile(r"(?<=[，,：:、])")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare low-token inputs for the youtube-video-summary-notion workflow."
    )
    parser.add_argument("--video-id", required=True, help="YouTube video ID.")
    parser.add_argument("--link", required=True, help="Canonical YouTube link.")
    parser.add_argument("--title", required=True, help="Video title.")
    parser.add_argument(
        "--input",
        type=Path,
        required=True,
        help="Transcript input. Supports plain text or YouTube .json3 subtitles.",
    )
    parser.add_argument(
        "--artifact-dir",
        type=Path,
        help="Directory to store cleaned transcript and segments. Defaults to the per-video workflow directory.",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=DEFAULT_STATE_FILE,
        help=f"Processed-state file. Defaults to {DEFAULT_STATE_FILE}",
    )
    parser.add_argument(
        "--section-target-chars",
        type=int,
        default=1100,
        help="Target Chinese character count per segment.",
    )
    parser.add_argument(
        "--json-out",
        type=Path,
        help="Optional JSON output path. Defaults to <artifact-dir>/summary_prep.json.",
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


def extract_text_from_json3(path: Path) -> str:
    payload = json.loads(path.read_text())
    lines: list[str] = []
    prev = ""
    for event in payload.get("events", []):
        segs = event.get("segs")
        if not segs:
            continue
        text = "".join(seg.get("utf8", "") for seg in segs).strip()
        text = text.replace("\u200b", "").strip()
        if not text:
            continue
        if text == prev:
            continue
        lines.append(text)
        prev = text
    return "\n".join(lines)


def load_raw_transcript(path: Path) -> str:
    path = expand(path)
    if path.suffix.lower() == ".json3":
        return extract_text_from_json3(path)
    return path.read_text()


def remove_adjacent_duplicate_lines(lines: list[str]) -> list[str]:
    deduped: list[str] = []
    prev = ""
    for line in lines:
        current = line.strip()
        if not current:
            continue
        if current == prev:
            continue
        deduped.append(current)
        prev = current
    return deduped


def normalize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    lines = remove_adjacent_duplicate_lines(lines)
    text = "\n".join(lines)
    text = CHINESE_SPACE_RE.sub("", text)
    text = MULTISPACE_RE.sub(" ", text)
    text = PUNCT_REPEAT_RE.sub(r"\1", text)
    text = re.sub(r"\n +", "\n", text)
    text = MULTIBLANK_RE.sub("\n\n", text).strip()
    return text


def chinese_char_count(text: str) -> int:
    return len(HAN_RE.findall(text))


def split_sentences(text: str) -> list[str]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    sentences: list[str] = []
    for line in lines:
        pieces = SENTENCE_SPLIT_RE.split(line)
        line_sentences = [piece.strip() for piece in pieces if piece.strip()]
        if line_sentences:
            for sentence in line_sentences:
                if chinese_char_count(sentence) > 1400:
                    soft_pieces = SOFT_SENTENCE_SPLIT_RE.split(sentence)
                    soft_sentences = [piece.strip() for piece in soft_pieces if piece.strip()]
                    sentences.extend(soft_sentences or [sentence])
                else:
                    sentences.append(sentence)
        else:
            sentences.append(line)
    return sentences or ([text.strip()] if text.strip() else [])


def segment_text(text: str, target_chars: int) -> list[dict[str, Any]]:
    sentences = split_sentences(text)
    segments: list[dict[str, Any]] = []
    bucket: list[str] = []
    bucket_chars = 0
    minimum_rollover = max(700, int(target_chars * 0.7))

    for sentence in sentences:
        sentence_chars = chinese_char_count(sentence)
        if bucket and bucket_chars >= minimum_rollover and bucket_chars + sentence_chars > target_chars:
            segment_text_value = "".join(bucket).strip()
            segments.append(
                {
                    "label": f"第{len(segments) + 1}段",
                    "text": segment_text_value,
                    "char_count": chinese_char_count(segment_text_value),
                }
            )
            bucket = []
            bucket_chars = 0

        bucket.append(sentence)
        bucket_chars += sentence_chars

    if bucket:
        segment_text_value = "".join(bucket).strip()
        segments.append(
            {
                "label": f"第{len(segments) + 1}段",
                "text": segment_text_value,
                "char_count": chinese_char_count(segment_text_value),
            }
        )

    return segments


def transcript_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def match_from_state(
    state: dict[str, Any],
    video_id: str,
    link: str,
    text_hash: str,
) -> dict[str, Any] | None:
    items = state.get("items", {})
    by_video_id = state.get("by_video_id", {})
    by_link = state.get("by_link", {})
    by_transcript_hash = state.get("by_transcript_hash", {})

    for kind, lookup_key, index in (
        ("video_id", video_id, by_video_id),
        ("link", link, by_link),
        ("transcript_hash", text_hash, by_transcript_hash),
    ):
        item_key = index.get(lookup_key)
        if not item_key:
            continue
        item = items.get(item_key)
        if not item:
            continue
        return {
            "matched": True,
            "matched_by": kind,
            "item_key": item_key,
            "item": item,
        }

    return {"matched": False}


def build_professional_summary_prompt(segments: list[dict[str, Any]]) -> str:
    lines = [
        "基于以下分段正文，只输出“专业简洁总结”。",
        "要求：",
        "1. 保持原顺序，按“第N段：”输出。",
        "2. 每段聚焦核心信息，不逐句复述。",
        "3. 专业、准确、简洁。",
        "",
    ]
    for segment in segments:
        lines.append(f"{segment['label']}（约{segment['char_count']}字）")
        lines.append(segment["text"])
        lines.append("")
    return "\n".join(lines).strip()


def build_plain_language_prompt_placeholder() -> str:
    return "\n".join(
        [
            "只基于已经生成好的“专业简洁总结”改写“翻译成人话”。",
            "不要重新读取原始全文。",
            "要求：",
            "1. 保持段落编号一致。",
            "2. 用更直白的说法解释专业总结。",
            "3. 不新增原文没有的信息。",
        ]
    )


def main() -> None:
    args = parse_args()
    artifact_dir = expand(
        args.artifact_dir
        if args.artifact_dir
        else DEFAULT_WORKFLOW_ROOT / args.video_id
    )
    artifact_dir.mkdir(parents=True, exist_ok=True)

    raw_text = load_raw_transcript(args.input)
    cleaned_text = normalize_text(raw_text)
    cleaned_hash = transcript_hash(cleaned_text)
    state = load_state(args.state_file)
    state_match = match_from_state(state, args.video_id, args.link, cleaned_hash)
    segments = segment_text(cleaned_text, args.section_target_chars)

    cleaned_path = artifact_dir / "cleaned_transcript.txt"
    segments_path = artifact_dir / "segments.json"
    json_out = expand(args.json_out) if args.json_out else artifact_dir / "summary_prep.json"

    cleaned_path.write_text(cleaned_text + "\n")
    segments_path.write_text(json.dumps(segments, ensure_ascii=False, indent=2) + "\n")

    payload = {
        "video_id": args.video_id,
        "link": args.link,
        "title": args.title,
        "input_path": str(expand(args.input)),
        "artifact_dir": str(artifact_dir),
        "cleaned_transcript_path": str(cleaned_path),
        "segments_path": str(segments_path),
        "cleaned_char_count": chinese_char_count(cleaned_text),
        "segment_count": len(segments),
        "transcript_hash": cleaned_hash,
        "dedupe": state_match,
        "segments": segments,
        "prompt_plan": {
            "professional_summary_input": "segments_only",
            "plain_language_input": "professional_summary_only",
            "professional_summary_prompt": build_professional_summary_prompt(segments),
            "plain_language_prompt": build_plain_language_prompt_placeholder(),
        },
    }
    json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")

    print(f"Wrote cleaned transcript: {cleaned_path}")
    print(f"Wrote segments: {segments_path}")
    print(f"Wrote summary prep payload: {json_out}")
    if state_match and state_match.get("matched"):
        matched_by = state_match.get("matched_by")
        notion_url = state_match.get("item", {}).get("notion_page_url")
        print(f"Local dedupe hit by {matched_by}: {notion_url or '(no notion url saved)'}")
    else:
        print("Local dedupe hit: no")


if __name__ == "__main__":
    main()
