# Issue #634 — Reliable Practice from Learners' Own Files

Date: 2026-12-23
Branch: `ai-thinh/634-reliable-file-practice`

## Changes Implemented

### Part 1: Show what was found
- **Suggested exercises banner (`Practice.tsx` + `material_repository.py`):** `GET /roadmap-nodes/{id}/materials` now returns `exercise_count` per file group (reading stored verified exercises, or falling back read-only to `extract_document` before the mapping job runs). Practice displays `"N exercises found in <file>, attach?"` with **Attach** / **Skip** buttons.
- **Reach every extracted exercise (`exercise_repository.py` + `routes_learning.py` + `Practice.tsx`):** `GET /roadmap-nodes/{id}/exercises` now returns `total` and supports `limit` up to `200` plus `offset`. Night Practice loads `limit=50` and shows `"Show more exercises"` whenever `items.length < total`.
- **Remove & restore wrong quotes in Night (`Practice.tsx`):** User-material exercises expose **Remove wrong quote** (`PUT .../exercises/{id}/review`), and removed quotes appear in a collapsible **Removed quotes** list with **Restore**.
- **Unreadable pages named across PDF, DOCX, and PPTX (`ingest/word.py`, `ingest/pdf.py`, `routes_courses.py`, `MyFiles.tsx`):** `UploadOut` now returns `warning: "scanned_pdf" | "unreadable_pages" | null` and exact 1-based `unreadable_pages`. Image-only DOCX pages are preserved as `""` instead of dropped; PPTX textless/image-only slides already produce `""`. `MyFiles` warns naming the file and exact page/slide numbers.
- **Specific AI failure reasons (`labels.ts`, `Practice.tsx`):** Both `AiPractice` and `StageCheck` map `fallback_reason` to specific EN/VI explanations and next steps instead of a single generic message.

### Part 2: Read more formats & topic-focused excerpts
- **Inline MCQ choices (`src/app/catalog/exercises.py`):** Sequential `A. x  B. y  C. z  D. w` choices on one line split into separate choices (and grade properly via `app/catalog/grading.py`).
- **Additional numbering formats & NFC (`src/app/catalog/exercises.py`):** Supports `Câu 1:Tính` (no space), `1/`, `Q1.`, and decomposed Vietnamese Unicode accents (NFD normalized to NFC while keeping `exact(...)` verification intact).
- **Agenda filter under `"Questions"` (`src/app/catalog/exercises.py`):** Ambiguous headings (`Questions` / `Câu hỏi`) require an exercise cue (`?`, choices, answer, math/code symbol, or EN/VI question verb) so agendas produce 0 false exercises, while real questions still extract.
- **Low-text + large-image PDF OCR (`src/app/ingest/pdf.py`):** Pages whose text layer is only page-number furniture or `< 40` meaningful chars alongside a large embedded image (`>= 200x200` and `>= 80,000 px^2`) are sent to OCR. If OCR yields nothing and there is no meaningful text, the page returns `""` so it is reported in `unreadable_pages`.
- **Topic-relevant excerpts (`src/app/formative/prompts.py`):** `select_topic_excerpt` selects a contiguous verbatim slice (up to `1200` chars) anchored on lines with the highest bilingual overlap with `topic_title`, replacing blind `p.text[:900]` truncation.

## Follow-up (2026-12-23, #626 and #634)
- **Exercises are quoted when a file is uploaded**, not only by the mapping job. Uploading the file again updates its rows, so answers, removed quotes and stage links stay (`src/app/catalog/requote.py`, `src/assistant/backend/source_repository.py`).
- **Answer keys written `1/ 15` or `Q1: B` are read as answers.** They used to replace the questions. `D. 4 Đáp án: B` no longer shows the answer inside option D, and a right choice is marked right when the key continues with a reason ("B", then "Giải thích: ...").
- **A numbered list under "Tài liệu tham khảo", "Mục lục" or a similar heading is not a list of exercises.**
- **Pictures are read on slides and in Word files too** (`src/app/ingest/pictures.py`), for at most 120 s per upload. A page with a short title and a big picture nobody could read is listed in `unreadable_pages`.

## Vercel Deployment Constraints (Checked 2026-12-23)
- **No `vercel.json` is present** at repository root or `ui/` on this branch (PR `#622` tracks the background worker setup).
- **OCR availability:** Serverless deployments (including Vercel Python functions) typically do **not** include the `tesseract` binary or `vie` traineddata. When Tesseract is missing, `app.ingest.ocr.ocr` logs a warning once and returns `""`, and affected pages now surface explicitly via `warning="unreadable_pages"` / `"scanned_pdf"` and `unreadable_pages` instead of silently appearing processed with no warning.
- **Payload size limit:** Vercel serverless functions enforce a much smaller request body limit (~4.5 MB) than the backend's `MAX_UPLOAD_BYTES = 20 MB`. Direct uploads over ~4.5 MB through a Vercel-hosted API route will be rejected by the platform before reaching FastAPI; larger files require either a direct-to-storage presigned upload flow or a non-serverless backend host.

## Pending Manual Check Before Closing #634
- Test against **5 real learner files** (an exam, slides, a Word file, a scan, and a phone photo with Tesseract installed) and record results directly on Issue `#634`.
