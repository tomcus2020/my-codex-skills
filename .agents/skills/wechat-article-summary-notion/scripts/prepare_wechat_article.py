#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import subprocess
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib import error, request


DEFAULT_STATE_FILE = (
    Path.home()
    / ".codex"
    / "state"
    / "wechat-article-summary-notion"
    / "processed_items.json"
)
DEFAULT_WORKFLOW_ROOT = (
    Path.home()
    / ".codex"
    / "state"
    / "wechat-article-summary-notion"
    / "artifacts"
)
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/134.0.0.0 Safari/537.36"
)
HAN_RE = re.compile(r"[\u4e00-\u9fff]")
CHINESE_SPACE_RE = re.compile(r"(?<=[\u4e00-\u9fff])\s+(?=[\u4e00-\u9fff])")
MULTISPACE_RE = re.compile(r"[ \t]+")
MULTIBLANK_RE = re.compile(r"\n{3,}")
PUNCT_REPEAT_RE = re.compile(r"([。！？!?，,；;：:])\1+")
SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?；;])")
SOFT_SENTENCE_SPLIT_RE = re.compile(r"(?<=[，,：:、])")
WECHAT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{5,}$")
CTA_TRIGGER_RE = re.compile(
    r"(欢迎添加微信|微信搜索|扫描下方二维码|加入 AI 情报群|加入AI情报群|阅读原文|写留言|更多精彩|互通有无|沟通交流|交流认知)"
)
BLOCK_TAGS = {
    "article",
    "blockquote",
    "br",
    "div",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "li",
    "p",
    "section",
    "tr",
}
VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare low-token inputs for the wechat-article-summary-notion workflow."
    )
    parser.add_argument("--link", required=True, help="WeChat public article link.")
    parser.add_argument(
        "--input-json",
        type=Path,
        help="Optional JSON file with already-extracted title/body/canonical_url.",
    )
    parser.add_argument(
        "--artifact-dir",
        type=Path,
        help="Directory to store cleaned body and segments. Defaults to a per-link workflow directory.",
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
            "by_link": {},
            "by_text_hash": {},
        }
    payload = json.loads(path.read_text())
    payload.setdefault("items", {})
    payload.setdefault("by_link", {})
    payload.setdefault("by_text_hash", {})
    return payload


def link_key(link: str) -> str:
    return hashlib.sha256(link.encode("utf-8")).hexdigest()[:16]


class WeChatArticleParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.title_depth = 0
        self.body_depth = 0
        self.skip_depth = 0
        self.title_parts: list[str] = []
        self.body_parts: list[str] = []
        self.canonical_url: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = dict(attrs)

        if tag == "meta":
            if attr_map.get("property") == "og:url" and attr_map.get("content"):
                self.canonical_url = attr_map["content"].strip()
            return

        if tag == "link":
            rel = (attr_map.get("rel") or "").lower()
            if rel == "canonical" and attr_map.get("href"):
                self.canonical_url = attr_map["href"].strip()
            return

        if tag in {"script", "style"} and self.body_depth > 0:
            self.skip_depth += 1
            return

        if self.title_depth == 0 and attr_map.get("id") == "activity-name":
            self.title_depth = 1
        elif self.title_depth > 0 and tag not in VOID_TAGS:
            self.title_depth += 1

        if self.body_depth == 0 and attr_map.get("id") == "js_content":
            self.body_depth = 1
        elif self.body_depth > 0 and tag not in VOID_TAGS:
            self.body_depth += 1

        if self.body_depth > 0 and tag in BLOCK_TAGS:
            self.body_parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag in BLOCK_TAGS and self.body_depth > 0:
            self.body_parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.skip_depth > 0 and tag in {"script", "style"}:
            self.skip_depth -= 1
            return

        if self.body_depth > 0 and tag in BLOCK_TAGS:
            self.body_parts.append("\n")
        if self.title_depth > 0 and tag not in VOID_TAGS:
            self.title_depth -= 1
        if self.body_depth > 0 and tag not in VOID_TAGS:
            self.body_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.skip_depth > 0:
            return
        text = html.unescape(data)
        if self.title_depth > 0:
            self.title_parts.append(text)
        if self.body_depth > 0:
            self.body_parts.append(text)

    def article_title(self) -> str:
        return normalize_inline_text("".join(self.title_parts))

    def article_body(self) -> str:
        return "".join(self.body_parts)


def normalize_inline_text(text: str) -> str:
    text = html.unescape(text or "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def fetch_url(url: str, headers: dict[str, str] | None = None) -> tuple[str, str]:
    final_headers = {"User-Agent": USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    if headers:
        final_headers.update(headers)

    req = request.Request(url=url, headers=final_headers)
    try:
        with request.urlopen(req) as resp:
            return resp.read().decode("utf-8", errors="replace"), resp.geturl()
    except Exception:
        curl_cmd = ["curl", "-sSL", "--compressed", url]
        for key, value in final_headers.items():
            curl_cmd.extend(["-H", f"{key}: {value}"])
        curl_cmd.extend(["-w", "\n__FINAL_URL__:%{url_effective}"])
        result = subprocess.run(curl_cmd, check=False, capture_output=True, text=True)
        if result.returncode != 0:
            raise SystemExit(f"Failed to fetch article URL: {url}")
        marker = "\n__FINAL_URL__:"
        if marker not in result.stdout:
            return result.stdout, url
        body, final_url = result.stdout.rsplit(marker, 1)
        return body, final_url.strip() or url


def extract_article_from_html(html_text: str, fallback_url: str) -> dict[str, str]:
    parser = WeChatArticleParser()
    parser.feed(html_text)
    title = parser.article_title()
    body = parser.article_body()
    canonical_url = parser.canonical_url or fallback_url
    if not title or not body.strip():
        raise SystemExit("Failed to extract article title/body from fetched HTML.")
    return {
        "title": title,
        "body": body,
        "canonical_url": canonical_url,
    }


def load_article_input(link: str, input_json: Path | None) -> tuple[dict[str, str], str]:
    if input_json:
        payload = json.loads(expand(input_json).read_text())
        title = normalize_inline_text(payload.get("title", ""))
        body = payload.get("body", "")
        canonical_url = payload.get("canonical_url") or link
        if not title or not body.strip():
            raise SystemExit("--input-json must include non-empty title and body.")
        return {
            "title": title,
            "body": body,
            "canonical_url": canonical_url,
        }, "input_json"

    html_text, final_url = fetch_url(link)
    return extract_article_from_html(html_text, final_url), "direct_fetch"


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


def is_boilerplate_line(line: str, previous: str | None, following: str | None) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    if stripped in {"//", "原创", "赞", "分享", "在看", "阅读原文", "写留言"}:
        return True
    if stripped.startswith("修改于"):
        return True
    if "近期热门文章" in stripped:
        return True
    if "欢迎添加微信" in stripped or "微信搜索" in stripped or "扫描下方二维码" in stripped:
        return True
    if "加入 AI 情报群" in stripped or "加入AI情报群" in stripped:
        return True
    if "更多精彩欢迎" in stripped:
        return True
    if WECHAT_ID_RE.fullmatch(stripped):
        if previous and CTA_TRIGGER_RE.search(previous):
            return True
        if following and CTA_TRIGGER_RE.search(following):
            return True
    if len(stripped) <= 18 and CTA_TRIGGER_RE.search(stripped):
        return True
    return False


def normalize_text(text: str) -> str:
    text = html.unescape(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.strip() for line in text.split("\n")]
    cleaned: list[str] = []
    for idx, line in enumerate(lines):
        previous = lines[idx - 1].strip() if idx > 0 else None
        following = lines[idx + 1].strip() if idx + 1 < len(lines) else None
        if is_boilerplate_line(line, previous, following):
            continue
        cleaned.append(line)

    cleaned = remove_adjacent_duplicate_lines(cleaned)
    text = "\n".join(cleaned)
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


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def match_from_state(state: dict[str, Any], canonical_url: str, cleaned_hash: str) -> dict[str, Any]:
    items = state.get("items", {})
    by_link = state.get("by_link", {})
    by_text_hash = state.get("by_text_hash", {})

    for kind, lookup_key, index in (
        ("link", canonical_url, by_link),
        ("text_hash", cleaned_hash, by_text_hash),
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


def compact_dedupe(state_match: dict[str, Any]) -> dict[str, Any]:
    if not state_match.get("matched"):
        return {"matched": False}
    item = state_match.get("item") or {}
    return {
        "matched": True,
        "matched_by": state_match.get("matched_by"),
        "notion_page_url": item.get("notion_page_url"),
        "notion_page_id": item.get("notion_page_id"),
    }


def main() -> None:
    args = parse_args()
    artifact_dir = expand(
        args.artifact_dir if args.artifact_dir else DEFAULT_WORKFLOW_ROOT / link_key(args.link)
    )
    artifact_dir.mkdir(parents=True, exist_ok=True)

    article, extraction_source = load_article_input(args.link, args.input_json)
    cleaned_body = normalize_text(article["body"])
    if not cleaned_body:
        raise SystemExit("Cleaned article body is empty after normalization.")

    cleaned_hash = text_hash(cleaned_body)
    state = load_state(args.state_file)
    state_match = match_from_state(state, article["canonical_url"], cleaned_hash)
    segments = segment_text(cleaned_body, args.section_target_chars)

    cleaned_path = artifact_dir / "cleaned_body.txt"
    segments_path = artifact_dir / "segments.json"
    json_out = expand(args.json_out) if args.json_out else artifact_dir / "summary_prep.json"

    cleaned_path.write_text(cleaned_body + "\n")
    segments_path.write_text(json.dumps(segments, ensure_ascii=False, indent=2) + "\n")

    payload = {
        "link": args.link,
        "canonical_url": article["canonical_url"],
        "title": article["title"],
        "artifact_dir": str(artifact_dir),
        "cleaned_body_path": str(cleaned_path),
        "segments_path": str(segments_path),
        "cleaned_char_count": chinese_char_count(cleaned_body),
        "segment_count": len(segments),
        "segment_char_counts": [seg["char_count"] for seg in segments],
        "text_hash": cleaned_hash,
        "dedupe": compact_dedupe(state_match),
        "extraction_source": extraction_source,
    }
    json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(payload, ensure_ascii=False))


if __name__ == "__main__":
    main()
