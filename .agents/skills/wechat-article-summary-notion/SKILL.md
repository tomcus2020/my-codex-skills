---
name: wechat-article-summary-notion
description: Use when the user provides one or more WeChat public article links (`mp.weixin.qq.com`) and wants the article opened with chrome-devtools, the title and body extracted, the body split into roughly 1100-Chinese-character sections, each section summarized in a professional concise style and then translated into plain language, written into the default Notion article-summary database, then synced to the Obsidian Bases 微信公众号文章总结库.
---

# WeChat Article Summary To Notion And Obsidian

## Defaults

- Notion database ID: `c6cdafa8-158b-4b77-b209-4585263b0561`
- State file: `~/.codex/state/wechat-article-summary-notion/processed_items.json`
- Scripts dir: `~/.codex/skills/wechat-article-summary-notion/scripts/`
- Obsidian vault: `/Volumes/T7/Obsidian笔记/Obsidian笔记`
- Obsidian Base: `微信公众号文章总结库/微信公众号文章总结库.base`
- Obsidian notes folder: `微信公众号文章总结库/文章笔记`

## Trigger

Apply when the user sends a `mp.weixin.qq.com` link, asks to summarize a WeChat article, asks to import one into the default Notion library, or names this skill. Multiple links → process sequentially, one Notion row per article.

## Workflow

### 1. Prepare

Run `scripts/prepare_wechat_article.py --link <url>`. It prints a single-line JSON metadata to stdout with: `title`, `canonical_url`, `segments_path`, `cleaned_body_path`, `segment_count`, `segment_char_counts`, `text_hash`, `dedupe`, `extraction_source`.

**Token discipline — read only what you need:**
- Parse the stdout JSON directly. Do **not** `cat` / `Read` `summary_prep.json`.
- Read `segments.json` (array of `{label, text, char_count}`) **only when you're about to generate the 专业简洁总结**. Do not read it twice. Do not read `cleaned_body.txt` unless extraction failed.
- If `dedupe.matched == true`: stop here, return the existing `notion_page_url` to the user, and do not fetch, re-read, or regenerate anything.

Fallback when direct fetch fails: open the page with `chrome-devtools`, extract `#activity-name` + `#js_content` + optional canonical URL in one DOM pass, write to a small JSON, and rerun the script with `--input-json <file>`. Full-page screenshots only if DOM extraction fails. If both fail, tell the user — never hallucinate a summary.

### 2. Segments

The script already split into ~1100-Chinese-char sections labeled `第1段`, `第2段`, …, with boilerplate stripped. Do not re-segment.

### 3. Summarize

For each segment, produce in this strict order:
1. `segments[i].text → 专业简洁总结[i]`: accurate, focused on core point, no line-by-line paraphrasing, briefly explain unavoidable jargon.
2. `专业简洁总结[i] → 翻译成人话[i]`: plain-language rewrite a middle-schooler could follow. **Only** use the 专业简洁总结 as input — do not re-read the raw segment.

Both outputs stay numbered `第N段：…` aligned with segment labels.

### 4. Notion upsert

Run `scripts/upsert_notion_api.py` with:
- `--title`, `--link`, `--text-hash` (from stdout JSON)
- `--professional-summary-file` and `--plain-summary-file` pointing at local `/tmp/*.txt` files you wrote with the full joined summaries (segments separated by blank lines).

Properties on the row: `文章标题`, `链接`, `专业简洁总结`, `翻译成人话`. Do not set `整理日期` — the database fills it as `created_time`. The script updates local state automatically.

If the script reports an existing local dedupe match, it returns the existing URL without rewriting.

### 5. Obsidian Bases sync

Only after the Notion write succeeds, run:

```bash
python3 ~/.codex/skills/wechat-article-summary-notion/scripts/upsert_obsidian_note.py \
  --title "<article_title>" \
  --link "<canonical_url>" \
  --text-hash "<text_hash>" \
  --professional-summary-file <professional_summary_file> \
  --plain-summary-file <plain_summary_file> \
  --date <YYYY-MM-DD> \
  --notion-page-url "<row-url>" \
  --tag "<content_domain>" \
  --tag "<core_topic>" \
  --tag "<content_type>"
```

Rules:
- do not change the earlier extraction, segmentation, summarization, Notion write, or local-state workflow
- write the exact same complete `专业简洁总结` and `翻译成人话`; neither may be omitted, shortened, or regenerated
- using only the already-generated `专业简洁总结`, generate exactly 3 concise tags: one content domain, one core topic, and one content type
- do not re-read the article or run another long analysis to generate tags
- pass the 3 unique tags through three `--tag` arguments; the Obsidian writer rejects missing, duplicate, or extra tags
- order the Obsidian note body as: title, `翻译成人话`, `专业简洁总结`, then source and other information
- create one Markdown note per article under `微信公众号文章总结库/文章笔记`
- use `text_hash` as the unique key; repeated processing updates the existing note instead of creating duplicates
- use the sync date as `整理日期`; do not add or change the Notion `整理日期` behavior
- if Notion fails, do not write Obsidian
- if Obsidian fails after Notion succeeds, report the partial failure and keep the successful Notion result

## Response template

```
标题：<文章标题>

专业简洁总结
第1段：…
第2段：…

翻译成人话
第1段：…
第2段：…

已导入到 Notion：<row-url>

已同步到 Obsidian：<note-path>
```

Do not echo the raw article back to the user. If Notion write fails, still return the summaries and clearly report the import did not complete.
