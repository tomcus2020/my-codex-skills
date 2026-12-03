---
name: youtube-video-summary-notion
description: Use when the user provides one or more YouTube video links and wants the video audio downloaded, transcribed with Deepgram, the transcript language detected and translated to concise Chinese when needed, the Chinese transcript split into roughly 1100-character sections, each section summarized into 专业简洁总结 plus 翻译成人话, then written to the default Notion database and synced to the Obsidian Bases YouTube视频文稿总结库.
---

# YouTube Video Summary Notion

## Overview

This skill standardizes the full YouTube-to-Notion workflow:
- check whether the video already provides usable Chinese or English subtitles
- if usable subtitles exist, extract subtitles first and skip API transcription
- download the YouTube audio with the currently validated `yt-dlp` path
- transcribe the audio with Deepgram using automatic language detection
- if the main language is not Chinese, translate the transcript into natural, concise Chinese first
- run local dedupe before any Notion browse step
- split the Chinese transcript into sections of about 1100 Chinese characters
- summarize in two stages:
  - cleaned正文 -> section-level professional summaries
  - `专业简洁总结` -> `翻译成人话`
- upsert the result into the default Notion database
- after Notion succeeds, upsert the same summaries into the Obsidian Bases `YouTube视频文稿总结库`

Default Notion destination:
- Database URL: `https://www.notion.so/4fa9021dfa734f908969d6478553496b?v=0c16910fdac0416ca22e13b9bc7b44ec`
- Data source ID: `collection://9a147df0-feed-48fd-837a-c2443b82c870`

Notion API write path:
- preferred credential source: `api-credentials-registry` entry `notion`
- fallback source: `NOTION_ACCESS_TOKEN`
- write through the helper script instead of Notion MCP or browser automation:
  - `python3 ~/.codex/skills/youtube-video-summary-notion/scripts/upsert_notion_api.py ...`

Default Obsidian Bases destination:
- Vault: `/Volumes/T7/Obsidian笔记/Obsidian笔记`
- Base: `YouTube视频文稿总结库/YouTube视频文稿总结库.base`
- Notes folder: `YouTube视频文稿总结库/视频笔记`
- write through:
  - `python3 ~/.codex/skills/youtube-video-summary-notion/scripts/upsert_obsidian_note.py ...`

Default local storage root for downloaded artifacts:
- `/Volumes/T7/youtube-video-summary-workflow/<video_id>/`

Default local dedupe state:
- `~/.codex/state/youtube-video-summary-notion/processed_items.json`

Compatibility path:
- `/tmp/youtube_video_summary_workflow` is expected to point to `/Volumes/T7/youtube-video-summary-workflow`
- when using legacy commands that still write to `/tmp/youtube_video_summary_workflow`, treat them as writing to the T7 drive through that symlink

Deepgram credential source:
- preferred source: `api-credentials-registry` entry `deepgram`
- fallback local secret file: `/Users/zhilongchen/.codex/skills/youtube-video-summary-notion/.env`
- expected format: `DEEPGRAM_API_KEY=...`
- only use the fallback file when registry and shell env both miss
- do not paste the live API key into summaries, terminal explanations, or Notion content

## Trigger Conditions

Use this skill when any of these are true:
- the user provides one or more `youtube.com/watch` or `youtu.be` links
- the user asks to summarize a YouTube video into Chinese notes
- the user asks to transcribe a YouTube video and write the summary into `youtube视频文稿总结库`
- the user references this skill by name

If the user only provides a YouTube link, assume they want the full workflow above.

Do not use this skill for:
- web articles that are not YouTube videos
- WeChat article links
- X/Twitter posts or threads
- cases where the user only wants a quick one-line explanation and does not want transcript extraction, segmentation, or Notion import

If the user gives multiple YouTube links, process them sequentially and create or update one Notion row per video.

## Workflow

### 0. Run Local Dedupe And Transcript Prep First

Before any Notion interaction, build the local prep payload first.

Use:

```bash
python3 ~/.codex/skills/youtube-video-summary-notion/scripts/prepare_summary.py \
  --video-id <video_id> \
  --link <youtube_link> \
  --title "<video_title>" \
  --input <subtitle_or_transcript_file>
```

What this prep step does:
- check the local processed-state by `video_id`
- check the local processed-state by exact `链接`
- check the local processed-state by `transcript_hash`
- clean the transcript locally before summarization
- split the cleaned Chinese正文 into roughly 1100-character sections
- write reusable artifacts to the per-video workflow directory

Generated artifacts:
- `cleaned_transcript.txt`
- `segments.json`
- `summary_prep.json`

Low-token rule:
- if the local state already matches the same video, verify its Obsidian note exists before stopping
- if the Obsidian note is missing and the saved summary files exist, restore the Obsidian note without regenerating summaries
- do not open the Notion database list page just to search historical records
- do not pull existing long summaries from Notion into model context unless the user explicitly asks to audit old entries

### 1. Download Audio With The Stable Path

Before calling any transcription API, first check whether the YouTube video already provides usable subtitles.

Subtitle preference order:
- official Chinese subtitles
- automatic Chinese subtitles
- official English subtitles
- automatic English subtitles

If usable Chinese or English subtitles exist:
- extract the subtitle text first
- use subtitle text as the primary正文
- skip audio download
- skip Deepgram transcription entirely
- continue directly to transcript cleaning, language decision, segmentation, summarization, and Notion upsert

Only fall back to audio transcription when:
- no usable Chinese or English subtitles are available
- subtitle extraction fails
- the subtitles are clearly too incomplete or corrupted to trust

Use the currently validated `yt-dlp` path and parameters:
- `yt-dlp 2026.3.17` or the newest available local equivalent
- `--js-runtimes node:/opt/homebrew/bin/node`
- `--remote-components ejs:github`
- `--cookies-from-browser chrome`
- audio format `140`

Goals:
- fetch the video title
- determine whether usable subtitles already exist
- download the audio file only when subtitle-first fallback requires transcription

Notes:
- prefer subtitles over transcription when Chinese or English subtitles are available, because they are usually cheaper, faster, and more reliable than re-transcribing the full audio
- if subtitles are usable, skip both audio download and API transcription
- if subtitles are not usable, fall back to the downloaded audio path
- if both subtitle extraction and audio download fail, report the failure clearly and do not hallucinate downstream results
- keep all downloaded artifacts, transcripts, subtitle files, and intermediate outputs under `/Volumes/T7/youtube-video-summary-workflow/<video_id>/` to avoid filling the local disk

### 2. Transcribe With Deepgram

Skip this entire step when usable Chinese or English subtitles were successfully extracted.

Before choosing the final Deepgram request shape, read the shared cross-skill reference:
- `/Users/zhilongchen/.codex/skills/api-credentials-registry/references/deepgram_prerecorded_batch.md`

Use Deepgram `/v1/listen` with the currently validated route:
- `model=nova-3-general`
- `detect_language=true`
- `smart_format=true`
- `punctuate=true`
- `paragraphs=true`
- `utterances=true`

Credential loading rule:
- first use `api-credentials-registry` entry `deepgram` when available
- otherwise use an already exported shell variable if `DEEPGRAM_API_KEY` exists
- otherwise load `DEEPGRAM_API_KEY` from `/Users/zhilongchen/.codex/skills/youtube-video-summary-notion/.env`
- if neither source is available, stop and report the missing credential clearly

Why:
- this route keeps one stable entry point
- Deepgram can automatically detect the main language
- for Chinese content, it may fall back to the best supported model automatically

Capture:
- transcript text
- detected language
- language confidence if available
- actual model used if returned

If transcription fails:
- stop and report the failure
- do not fabricate a transcript or summary

### 3. Clean The Transcript

Before summarizing, clean obvious ASR noise:
- normalize whitespace
- remove Chinese-internal spaces that break reading
- collapse repeated punctuation
- remove adjacent duplicate subtitle lines
- keep the transcript readable without inventing missing content
- preserve the original meaning even if some ASR errors remain

Do not over-edit:
- do not silently rewrite uncertain factual details
- do not "correct" names or terms unless the surrounding context makes the correction very clear

### 4. Decide Whether Translation Is Needed

Use Deepgram's detected language and the transcript itself together.

Rules:
- if the transcript is mainly Chinese, skip translation
- if the transcript is mainly English, translate it into natural, accurate, concise Chinese first
- if it is mixed, convert the final reading text into coherent Chinese while preserving important English product names or technical terms when needed

Do not dump the full translated body by default unless the user explicitly asks for it.

### 5. Segment The Chinese Transcript

Split the Chinese reading text into sections of about 1100 Chinese characters.

Rules:
- avoid cutting complete sentences when a nearby boundary is available
- keep section order identical to the source video
- label sections as `第1段`, `第2段`, `第3段` ...
- ignore obvious boilerplate only when it is clearly not substantive, such as repetitive subscribe prompts or accidental ASR garbage
- keep meaningful product names, feature names, and key examples when they carry the video's logic

Use the locally generated `segments.json` whenever available instead of re-segmenting inside the model.

### 6. Summarize Each Section

Do not summarize the full cleaned transcript twice.

Use this order:
1. read `segments.json`
2. generate section-level professional summaries from the segments only
3. combine them into the final `专业简洁总结`
4. generate `翻译成人话` from the final `专业简洁总结` only

This is mandatory for token control:
- never regenerate `翻译成人话` directly from the raw full transcript
- never feed the full transcript back into the model a second time after the professional summary is complete

Requirements for `专业简洁总结`:
- professional, accurate, concise
- focus on the section's real core point
- keep the main claims, examples, process details, or conclusions
- do not paraphrase line by line
- do not pad with generic commentary

Requirements for `翻译成人话`:
- say it simply
- keep it direct
- avoid jargon when possible
- if a technical term must appear, explain it naturally in the same sentence
- optimize for immediate understanding
- use the professional summary as the only source unless a factual ambiguity forces a spot-check against the original segment

### 7. Upsert Into Notion

Write the final result into `youtube视频文稿总结库`.

Expected properties:
- `标题`
- `链接`
- `专业简洁总结`
- `翻译成人话`
- `整理日期`

Date mapping:
- pass `--date <YYYY-MM-DD>` to the helper script
- the helper writes `整理日期.date.start`

Upsert rule:
- use the local state file as the primary uniqueness index
- use `video_id`, exact `链接`, and `transcript_hash` from local state before any Notion lookup
- if the local state already records a Notion page for this `video_id` or exact `链接`, update that page through the Notion API
- otherwise create a new row through the Notion API
- after a successful write, stamp the local state immediately

Notion read minimization rule:
- do not scan the database list page as a normal dedupe step
- do not load historical rows with long summaries into the browser snapshot unless you are explicitly debugging a mismatch
- if the local state misses but you still need to write, prefer creating the new row directly over querying or browsing the full table

Use the Notion API helper:

```bash
python3 ~/.codex/skills/youtube-video-summary-notion/scripts/upsert_notion_api.py \
  --video-id <video_id> \
  --title "<video_title>" \
  --link <youtube_link> \
  --professional-summary-file <professional_summary_file> \
  --plain-summary-file <plain_summary_file> \
  --date <YYYY-MM-DD>
```

Helper behavior:
- use `api-credentials-registry` entry `notion` first
- fall back to `NOTION_ACCESS_TOKEN` in the shell only when needed
- chunk long `标题`, `专业简洁总结`, and `翻译成人话` payloads so they stay within Notion rich-text limits
- update an existing row when the local state already stores a page URL or page ID
- create a new row under data source `9a147df0-feed-48fd-837a-c2443b82c870` when no saved row exists
- print JSON that includes the final `page_id` and `page_url`

If Notion write fails:
- still return the summaries
- clearly state that Notion import did not complete

After Notion write succeeds, update the local state:

```bash
python3 ~/.codex/skills/youtube-video-summary-notion/scripts/update_state.py \
  --video-id <video_id> \
  --link <youtube_link> \
  --title "<video_title>" \
  --transcript-hash <transcript_hash> \
  --notion-page-id <page_id> \
  --notion-page-url <page_url>
```

### 8. Upsert The Same Result Into Obsidian Bases

Only after the Notion write succeeds, write the same result into the Obsidian Bases notes folder:

```bash
python3 ~/.codex/skills/youtube-video-summary-notion/scripts/upsert_obsidian_note.py \
  --video-id <video_id> \
  --title "<video_title>" \
  --link <youtube_link> \
  --professional-summary-file <professional_summary_file> \
  --plain-summary-file <plain_summary_file> \
  --date <YYYY-MM-DD> \
  --notion-page-url <page_url> \
  --tag "<content_domain>" \
  --tag "<core_topic>" \
  --tag "<content_type>"
```

Obsidian rules:
- do not change the earlier transcript, summarization, Notion write, or state-update workflow
- write the exact same complete `专业简洁总结` and `翻译成人话`; neither section may be omitted, shortened, or regenerated
- using only the already-generated `专业简洁总结`, generate exactly 3 concise tags: one content domain, one core topic, and one content type
- do not re-read the transcript or run another long analysis to generate tags
- pass the 3 unique tags through three `--tag` arguments; the Obsidian writer rejects missing, duplicate, or extra tags
- order the Obsidian note body as: title, `翻译成人话`, `专业简洁总结`, then source and other information
- create one Markdown note per video under `YouTube视频文稿总结库/视频笔记`
- use `video_id` as the unique key; repeated processing updates the existing note instead of creating duplicates
- include stable frontmatter fields so the existing `.base` file can display and filter the note
- if Notion fails, do not write Obsidian
- if Obsidian fails after Notion succeeds, clearly report the partial failure and keep the successful Notion result

## Response Template

Use this structure in the final reply unless the user asked for another format:

Before replying, produce natural Chinese and English versions of the video title:
- keep the exact YouTube title as `原始标题`
- if the original title is Chinese, translate it into natural English
- if the original title is English, translate it into natural Chinese
- if the title is mixed, provide complete, readable versions in both languages
- preserve names, product names, episode numbers, and important numbers
- do not translate mechanically word by word

Put all title information first so the user can immediately identify the video:

`原始标题：<YouTube 原始标题>`

`中文标题：<自然的中文标题>`

`英文标题：<natural English title>`

`专业简洁总结`
`第1段：...`
`第2段：...`

`翻译成人话`
`第1段：...`
`第2段：...`

`已导入到 Notion：<page-url>`

`已同步到 Obsidian：<note-path>`

## Quality Bar

Before finishing, verify:
- if Chinese or English subtitles were available, they were used instead of unnecessary API transcription
- if Chinese or English subtitles were available, audio download was also skipped
- the audio really came from the target YouTube link
- local dedupe was checked before any Notion browse step
- the transcript language decision is reasonable
- non-Chinese videos were translated into clear Chinese before segmentation
- sectioning is around 1100 Chinese characters without awkward sentence cuts
- `专业简洁总结` is concise and not a shallow paraphrase
- `翻译成人话` is materially simpler than the professional summary
- `翻译成人话` was generated from `专业简洁总结`, not from the full transcript again
- the final response shows the original, Chinese, and English video titles at the top
- the Notion entry uses the correct database and exact field names
- successful Notion writes were mirrored into the local processed-state file
- after Notion succeeds, the same complete `专业简洁总结` and `翻译成人话` were written into the Obsidian Bases notes folder
- the Obsidian note contains exactly 3 useful tags derived from `专业简洁总结`
