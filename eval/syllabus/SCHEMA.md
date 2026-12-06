# Syllabus gold data

Each `*.gold.json` file is checked against `gold.schema.json` (JSON Schema Draft 2020-12). The canonical extraction fields mirror `docs/contracts/pathly-v1.md`: `course_info`, `outcomes`, `weeks[].topics[]`, `assessments[].resolved_week`, `textbooks`, `language`, and `level`.

Legacy aliases (`course_code`, `course_name`, `learning_outcomes`, `weeks[].topic`, `assessments[].name`, and `courses`) remain for current benchmark readers. Keep aliases synchronized with their canonical fields when editing a record.

Use `source_page: null` when the source page has not been established; do not guess citations. `weeks_inferred: true` marks schedules mapped from an unordered topic/chapter list. A missing assessment date/week stays null. When `due_week` is set, it gives `resolved_week`. When `due_week` is null, `resolved_week` derives from `due_date` when both `due_date` and `term_start` are set; otherwise it is `max(topic_week) + 1`, or null when there are no topic weeks. `required: null` means the document does not say whether a textbook is required.

`eval/run_syllabus.py` evaluates single-course extraction by `input_type`. It reports `program_curriculum` as not evaluated because course-map extraction is outside its current scoring model; it does not award empty curricula perfect scores.

Source `.txt` files are UTF-8 and Unicode NFC. Remove end-of-line padding while preserving meaningful internal spacing, page markers, and source wording. Do not guess missing Vietnamese accents or repair OCR text without checking the original source; record unresolved extraction quality issues for review.
