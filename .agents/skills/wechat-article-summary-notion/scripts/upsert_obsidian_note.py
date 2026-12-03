#!/usr/bin/env python3
from __future__ import annotations

import argparse
import re
from pathlib import Path


DEFAULT_VAULT = Path("/Volumes/T7/Obsidian笔记/Obsidian笔记")
DEFAULT_NOTES_DIR = Path("微信公众号文章总结库/文章笔记")
INVALID_FILENAME_RE = re.compile(r'[\\/:*?"<>|]')


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Create or update a WeChat article note used by Obsidian Bases."
    )
    parser.add_argument("--title", required=True)
    parser.add_argument("--link", required=True)
    parser.add_argument("--text-hash", required=True)
    parser.add_argument("--professional-summary-file", type=Path, required=True)
    parser.add_argument("--plain-summary-file", type=Path, required=True)
    parser.add_argument("--date", required=True, help="整理日期，格式 YYYY-MM-DD")
    parser.add_argument("--notion-page-url", required=True)
    parser.add_argument(
        "--tag",
        action="append",
        required=True,
        help="基于专业简洁总结生成的标签。必须正好传入 3 次。",
    )
    parser.add_argument("--vault", type=Path, default=DEFAULT_VAULT)
    parser.add_argument("--notes-dir", type=Path, default=DEFAULT_NOTES_DIR)
    return parser.parse_args()


def yaml_quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def safe_filename(title: str, text_hash: str) -> str:
    cleaned = INVALID_FILENAME_RE.sub(" ", title)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().rstrip(".")
    cleaned = cleaned[:140].strip() or "微信公众号文章总结"
    return f"{cleaned} [{text_hash[:16]}].md"


def extract_text_hash(note: Path) -> str | None:
    try:
        head = note.read_text()[:4000]
    except (OSError, UnicodeDecodeError):
        return None
    match = re.search(r'^text_hash:\s*["\']?([^"\'\n]+)', head, re.MULTILINE)
    return match.group(1).strip() if match else None


def first_summary_line(text: str) -> str:
    for line in text.splitlines():
        cleaned = re.sub(r"^第\d+段[：:]\s*", "", line.strip())
        if cleaned:
            return cleaned[:180]
    return ""


def validate_tags(tags: list[str]) -> list[str]:
    cleaned = [re.sub(r"^#+", "", tag.strip()) for tag in tags]
    if len(cleaned) != 3 or any(not tag for tag in cleaned):
        raise SystemExit("必须提供正好 3 个非空标签。")
    if len(set(cleaned)) != 3:
        raise SystemExit("3 个标签不能重复。")
    return cleaned


def main() -> None:
    args = parse_args()
    vault = args.vault.expanduser().resolve()
    if not (vault / ".obsidian").exists():
        raise SystemExit(f"Obsidian vault not found: {vault}")

    notes_dir = vault / args.notes_dir
    notes_dir.mkdir(parents=True, exist_ok=True)

    professional = args.professional_summary_file.expanduser().read_text().strip()
    plain = args.plain_summary_file.expanduser().read_text().strip()
    if not professional:
        raise SystemExit("专业简洁总结为空，停止写入 Obsidian。")
    if not plain:
        raise SystemExit("翻译成人话为空，停止写入 Obsidian。")
    tags = validate_tags(args.tag)

    target = notes_dir / safe_filename(args.title, args.text_hash)
    for note in notes_dir.glob("*.md"):
        if note != target and extract_text_hash(note) == args.text_hash:
            note.unlink()

    content = (
        "---\n"
        "类型: 微信公众号文章总结\n"
        f"标题: {yaml_quote(args.title)}\n"
        f"text_hash: {yaml_quote(args.text_hash)}\n"
        f"整理日期: {args.date}\n"
        "分类: 未分类\n"
        "tags:\n"
        f"  - {yaml_quote(tags[0])}\n"
        f"  - {yaml_quote(tags[1])}\n"
        f"  - {yaml_quote(tags[2])}\n"
        f"核心结论: {yaml_quote(first_summary_line(plain))}\n"
        f"来源链接: {yaml_quote(args.link)}\n"
        f"Notion链接: {yaml_quote(args.notion_page_url)}\n"
        "---\n\n"
        f"# {args.title}\n\n"
        "## 翻译成人话\n\n"
        f"{plain}\n\n"
        "## 专业简洁总结\n\n"
        f"{professional}\n\n"
        "## 来源\n\n"
        f"- 微信文章：[{args.link}]({args.link})\n"
        f"- Notion：[{args.notion_page_url}]({args.notion_page_url})\n"
        f"- 整理日期：{args.date}\n"
    )
    target.write_text(content)
    print(f"Wrote Obsidian note: {target}")


if __name__ == "__main__":
    main()
