# Pathly API & JSON Data Contract (`pathly-v1`)

- **Issue:** `#315` (`PTH-01`)
- **Status:** Ready for Team Sign-off (UI / BE / AI / QA sign off via comment on `#315`)
- **Companion Mock File:** `ui/src/demo-data/pathly-v1-mock.json`
- **Key Decisions Locked:**
  - **ADR-004 Option B:** AI-authored formative questions (`origin = "ai_formative"`) are permitted in diagnostic & stage tests **only** when every question carries verifiable `source_ref` + `quote` + `source_page` (`source_page >= 1` is mandatory for all paginated documents — `user_material` and PDF/slide/book `ai_formative`; `source_page: null` is permitted only for verified non-paginated HTML `catalog` resources that still provide `source_ref` + verbatim `quote`, matching `db/schema.sql`'s `ck_exercise_source`).
  - **Anti-Cheat Rule (No Leaked Answers):** Question-fetch endpoints (`POST /api/v1/onboarding/diagnostic:start`, `GET /api/v1/roadmap-nodes/{node_id}/assessment`) **MUST NEVER** return `correct_index`, answer keys, or solution hints. Grading, `correct_index`, and cited `explanation` are returned only in `:submit` responses.
  - **Anti-"Final Exam in Week 1" Rule:** The API, Timeline and Graph MUST use the same `resolved_week`. An explicit `due_week` takes precedence. Otherwise, when both dates are known, use `floor((due_date - term_start).days / 7) + 1` for dates on or after term start. A date before term start gives `resolved_week: null` (unscheduled), even with topic weeks. If `term_start` or `due_date` is null, use `max(topic_week) + 1`, or `null` if there are no topic weeks. Neither backend nor frontend may default an unweeked assessment to Week `1`.
  - **Gating Threshold:** `gating_pass_threshold = 80` (percentage).
  - **Opaque IDs:** All entity IDs (`course_id`, `roadmap_id`, `node_id`, `syllabus_id`, `proposal_id`) are opaque strings (UUIDs in PostgreSQL/SQLite, prefixed strings in mock JSON). Frontend MUST NOT parse prefixes like `crs_`, `rm_`, or `nd_`.
  - **Gating & Progress Edge-Case Rules (`PTH-12`):**
    1. *Unlocking:* `self_marked` records manual study progress but does **not** unlock gated next stages; only `verified_passed` (`>= 80%`) or placement `known` unlocks the next gated stage.
    2. *Retake:* Once a stage is `verified_passed`, retaking the test with a lower score never downgrades status and always keeps the highest `best_test_score`.
    3. *Course `progress_pct`:* Computed as `round(completed_canonical_stages / total_canonical_stages * 100)` where `completed` = `verified_passed` or `self_marked` (`user_custom` topics do not inflate or dilute canonical syllabus progress, and milestones such as exams are not stages, #580).
    4. *Retake questions:* Grading shows every answer, so the first `GET .../assessment` after a graded attempt returns a new question set (#579). An ungraded set stays the same between reads.
    5. *Syllabus-only courses:* When the course has no study material, questions test the stage's topic and cite the syllabus line that names it (`source_page` + `quote`); the `explanation` must say why the answer is right (#579).
    6. *Entry test:* A right answer marks its own topic as tested. A whole course counts as known only after at least 3 questions about it (#583).
    7. *AI-drafted courses (#588):* `POST /syllabus:draft` drafts an 8–12 week outline for a goal no course covers without creating a course; `POST /syllabus:draft/confirm` creates the course (`course_origin = ai_draft`, soft gating) and syllabus atomically. The outline is never stored as a source, so a stage has no check until the learner adds material; `self_marked` opens the next stage meanwhile. Saving a parsed syllabus backed by uploaded `kind="syllabus"` pages flips the course to `syllabus_import` and `strict` gating.
    8. *AI practice (#600):* `POST /roadmap-nodes/{id}/practice:generate` returns a new ungraded set in the `ai_formative` lane, cited like the stage check and never stored. It carries its answers, so it never repeats a question of the current check, and it never changes progress.
    9. *Practice cards (#633):* `POST /roadmap-nodes/{id}/exercises/{exercise_id}/reviews` with `{"rating": 1-4}` schedules an exercise quoted from the learner's own file, so it comes back in `GET /reviews/due`. It needs an attempt first (`409 attempt_first`) and refuses milestones (`409 graded`), whose attempts return only the mark. Catalog and AI practice cards last for the session: catalog exercises return `404` here, and AI questions are not stored.
  - **LLM Telemetry (`#327`):** AI-backed endpoints include additive `provider: "llm" | "offline"` and `fallback_reason: str | None` so callers and QA can distinguish live model execution from deterministic offline fallbacks.
- **Note on Examples:** Specific values in the payloads below (`CS163`, `Hash Tables`, `Week 6`, scores, etc.) are **illustrative examples only** — the **JSON field names, types, endpoints, and enums** are the binding contract for all teams.

---

## 1. Shared Enums & K-12 Label Mapping

```json
{
  "track": "it_cs | k12_vn",
  "input_type": "detailed_weekly | outcomes_or_topics | program_curriculum",
  "topic_origin": "syllabus | user_custom",
  "course_origin": "curriculum_seed | syllabus_import | ai_draft",
  "course_edge_origin": "curriculum_seed | llm_inferred | user",
  "stage_edge_kind": "strict | soft",
  "stage_edge_origin": "llm | user | week_order",
  "question_origin": "catalog | user_material | ai_formative",
  "proficiency_level": "basic | intermediate | advanced",
  "stage_status": "locked | available | in_progress | self_marked | verified_passed | needs_review",
  "proposal_action": "adjust_minutes | skip_known | add_foundation | split_week | reorder_within_week",
  "library_kind": "textbook | user_material | external",
  "insight_tone": "encourage | nudge | celebrate",
  "companion_mode": "off | buddy | mentor | girlfriend",
  "girlfriend_access": "hidden | locked | confirm | available",
  "provider": "llm | offline",
  "gating_pass_threshold": 80
}
```

### UI Label Mapping (`account_level`)

Both `university` (IT/CS) and `k12` (THPT Việt Nam) share the exact same layout and API contract; only display labels adapt:

| Block Key | `university` (IT/CS) | `k12` (THPT Việt Nam) |
| --- | --- | --- |
| `course_info` | Course info | Thông tin môn học |
| `outcomes` | Outcomes (CLO) | Mục tiêu bài học |
| `content` | Content | Nội dung theo tuần / chương |
| `assessment` | Assessment | Kiểm tra & Đánh giá |
| `textbook` | Textbook | Sách giáo khoa & Tài liệu |
| `tab_roadmap` | Roadmap | Lộ trình |
| `tab_library` | Library | Thư viện |
| `tab_schedule` | Schedule | Lịch học |

---

## 2. Entry Path 1 · Self-Study Onboarding (`Goal → Level → Diagnostic → Program Map`)

### `POST /api/v1/onboarding/diagnostic:start`

**Request:**

```json
{
  "track": "it_cs",
  "goal_text": "Build strong Computer Science fundamentals for backend and algorithms",
  "self_level": "basic",
  "weekly_hours": 6,
  "target_deadline": "2027-03-01"
}
```

- `self_level` uses `proficiency_level` (`"basic" | "intermediate" | "advanced"`).
- A goal no course of the track covers ("learn to cook") returns `422 {"detail": "goal_not_covered"}` instead of a quiz.

**Response (`200 OK`):**

- Never returns `correct_index` or answer keys.
- Every question MUST carry `{ id, course_code, topic, prompt, choices, origin, source_ref, source_page, quote }`.

```json
{
  "diagnostic_id": "diag_01",
  "track": "it_cs",
  "provider": "llm",
  "fallback_reason": null,
  "questions": [
    {
      "id": "dq_1",
      "course_code": "CS161",
      "topic": "Loops & Recursion",
      "prompt": "What is the worst-case time complexity of binary search on a sorted array of n elements?",
      "choices": ["O(1)", "O(log n)", "O(n)", "O(n log n)"],
      "origin": "ai_formative",
      "source_ref": "Cormen et al., Introduction to Algorithms (CLRS) §2.3",
      "source_page": 27,
      "quote": "Binary search halves the remaining subarray on each comparison, taking Theta(lg n) worst-case time."
    }
  ]
}
```

### `POST /api/v1/onboarding/diagnostic/{diagnostic_id}:submit`

- Backend persists diagnostic answers + generated `ProgramMap` into the learner's DB state (linking `PTH-08` AI scoring with `PTH-10-BE` persistence).
- `account_level` (`university | k12`), `birth_year`, and `adult_verified` already exist on `users` (`db/schema.sql`), driving `track` defaults and K-12 / 18+ `girlfriend` mode gating.

**Request:**

```json
{
  "answers": [
    { "question_id": "dq_1", "selected_index": 1, "unsure": false }
  ]
}
```

**Response (`200 OK`):** Returns `ProgramMapOut` (Section 4.1) plus `diagnostic_summary`:

```json
{
  "diagnostic_summary": {
    "score_pct": 62.5,
    "skill_bands": [
      { "area": "Programming Basics", "level": "intermediate", "score_pct": 80 },
      { "area": "Data Structures", "level": "basic", "score_pct": 40 }
    ]
  },
  "program_map": { "...": "see GET /api/v1/program-map" }
}
```

---

## 3. Entry Path 2 · Syllabus Import (`3-Type Classifier & Strict Extraction`)

### `POST /api/v1/syllabi/parse`

- **Additive Compatibility:** Legacy `POST /api/v1/courses/{course_id}/syllabus:parse` remains supported during S1–S3. When bridging legacy structures (`SyllabusOut` / `SyllabusDraft`), map `description` → `text`, `name` → `title`, and `author` → `authors`.
- **Request:** Accepts either `multipart/form-data` (`file`: PDF/DOCX/TXT, optional `course_id`, optional `use_llm`) OR `application/json`:

```json
{
  "course_id": "crs_cs163",
  "text": null,
  "file_name": "CS163_Syllabus.pdf",
  "use_llm": null,
  "kind": "syllabus"
}
```

- `use_llm: null` (default) auto-enables live LLM when configured; `false` forces deterministic offline parsing; `true` requires a configured LLM client.

**Response (`200 OK` — `detailed_weekly` / `outcomes_or_topics`):**

```json
{
  "syllabus_id": "syl_cs163",
  "input_type": "detailed_weekly",
  "confidence": 0.95,
  "guidance_message": "Detected a weekly course syllabus. Canonical topics are locked to preserve the original structure.",
  "provider": "llm",
  "fallback_reason": null,
  "warnings": [
    {
      "code": "unverified_estimate",
      "message": "Week durations were estimated from credits because no hours were listed.",
      "blocking": false,
      "path": "weeks"
    }
  ],
  "course_info": {
    "code": "CS163",
    "title": "Data Structures and Algorithms",
    "credits": 4,
    "language": "vi",
    "term_start": "2026-09-01",
    "term_end": "2026-12-20",
    "description": "Core data structures, trees, graphs, hashing, and algorithm analysis.",
    "source_page": 1
  },
  "outcomes": [
    {
      "code": "CLO1",
      "text": "Analyze time and space complexity of iterative and recursive algorithms",
      "bloom_level": "analyze",
      "source_page": 1
    }
  ],
  "weeks": [
    {
      "week": 1,
      "estimated": false,
      "source_page": 2,
      "topics": [
        { "title": "Algorithm Analysis & Big-O", "origin": "syllabus", "source_page": 2 },
        { "title": "Recursion & Recurrence Relations", "origin": "syllabus", "source_page": 2 }
      ]
    }
  ],
  "assessments": [
    {
      "title": "Midterm Exam",
      "kind": "midterm",
      "weight": 30,
      "due_week": 8,
      "due_date": null,
      "resolved_week": 8,
      "source_page": 3
    },
    {
      "title": "Final Exam",
      "kind": "final",
      "weight": 50,
      "due_week": null,
      "due_date": "2026-12-18",
      "resolved_week": 16,
      "source_page": 3
    }
  ],
  "textbooks": [
    {
      "title": "Introduction to Algorithms (CLRS)",
      "authors": "Cormen, Leiserson, Rivest, Stein",
      "required": true,
      "url": null,
      "source_page": 4
    }
  ],
  "program_courses": [],
  "program_edges": []
}
```

**Multi-Course Extension (`input_type = "program_curriculum"`, `#328`):**

When a learner uploads a multi-course curriculum table (e.g. university degree framework or GDPT THPT grade plan), `weeks` / `assessments` may be empty and `program_courses` + `program_edges` carry the extracted course map for review before persisting into `GET /api/v1/program-map`:

```json
{
  "input_type": "program_curriculum",
  "program_courses": [
    { "code": "CS161", "title": "Introduction to Programming", "credits": 4, "tier": 1, "source_page": 1 },
    { "code": "CS163", "title": "Data Structures and Algorithms", "credits": 4, "tier": 2, "source_page": 2 }
  ],
  "program_edges": [
    {
      "parent_course_code": "CS161",
      "child_course_code": "CS163",
      "origin": "llm_inferred",
      "reason": "Programming fundamentals and recursion are prerequisites for core data structures."
    }
  ]
}
```

---

## 4. Tab 1 · Roadmap (`Level 1 Tiered Map` & `Level 2 Course Workspace`)

### 4.1. `GET /api/v1/program-map`

```json
{
  "track": "it_cs",
  "up_next": {
    "course_id": "crs_cs163",
    "roadmap_id": "rm_cs163",
    "course_title": "Data Structures and Algorithms",
    "node_id": "nd_cs163_w6",
    "week": 6,
    "title": "Hash Tables",
    "reason": "Next unlocked stage in your active Core course."
  },
  "term_progress_pct": 36,
  "tiers": [
    { "tier": 1, "label": "Foundation" },
    { "tier": 2, "label": "Core" },
    { "tier": 3, "label": "Advanced" }
  ],
  "courses": [
    {
      "id": "crs_cs161",
      "roadmap_id": "rm_cs161",
      "code": "CS161",
      "title": "Introduction to Programming",
      "tier": 1,
      "status": "verified_passed",
      "progress_pct": 100,
      "origin": "curriculum_seed"
    },
    {
      "id": "crs_cs163",
      "roadmap_id": "rm_cs163",
      "code": "CS163",
      "title": "Data Structures and Algorithms",
      "tier": 2,
      "status": "in_progress",
      "progress_pct": 33,
      "origin": "syllabus_import"
    }
  ],
  "edges": [
    {
      "parent_course_id": "crs_cs161",
      "child_course_id": "crs_cs163",
      "origin": "llm_inferred",
      "reason": "Programming fundamentals and recursion are prerequisites for core data structures."
    }
  ]
}
```

### 4.2. `GET /api/v1/courses/{course_id}/workspace`

- Returns `roadmap_id` (opaque ID required by Section 4.3 custom topics and schedule APIs) and intra-course `edges[]` (required for Level 2 Graph view and prerequisite unlocking).

```json
{
  "roadmap_id": "rm_cs163",
  "course_info": {
    "id": "crs_cs163",
    "code": "CS163",
    "title": "Data Structures and Algorithms",
    "credits": 4,
    "term_start": "2026-09-01",
    "term_end": "2026-12-20",
    "description": "Core data structures, trees, graphs, hashing, and algorithm analysis.",
    "source_page": 1
  },
  "outcomes": [
    { "code": "CLO1", "text": "Analyze time and space complexity", "bloom_level": "analyze", "source_page": 1 }
  ],
  "textbooks": [
    { "id": "tb_clrs", "title": "Introduction to Algorithms (CLRS)", "authors": "Cormen et al.", "required": true, "source_page": 4 }
  ],
  "assessments": [
    { "id": "as_mid", "title": "Midterm Exam", "kind": "midterm", "weight": 30, "due_week": 8, "resolved_week": 8, "source_page": 3 },
    { "id": "as_fin", "title": "Final Exam", "kind": "final", "weight": 50, "due_week": null, "due_date": "2026-12-18", "resolved_week": 16, "source_page": 3 }
  ],
  "stages": [
    {
      "node_id": "nd_cs163_w1",
      "week": 1,
      "title": "Algorithm Analysis & Big-O",
      "type": "topic",
      "origin": "syllabus",
      "source_page": 2,
      "status": "verified_passed",
      "gate_locked": false,
      "mastery": 0.9,
      "best_test_score": 90,
      "est_minutes": 90,
      "outcome_codes": ["CLO1"]
    },
    {
      "node_id": "nd_cs163_w6",
      "week": 6,
      "title": "Hash Tables",
      "type": "topic",
      "origin": "syllabus",
      "source_page": 2,
      "status": "in_progress",
      "gate_locked": false,
      "mastery": 0.4,
      "best_test_score": null,
      "est_minutes": 120,
      "outcome_codes": ["CLO1"]
    },
    {
      "node_id": "nd_cs163_custom_1",
      "week": 6,
      "title": "Pointer & Memory Review (Personal)",
      "type": "topic",
      "origin": "user_custom",
      "source_page": null,
      "status": "self_marked",
      "gate_locked": false,
      "mastery": 0.0,
      "best_test_score": null,
      "est_minutes": 45,
      "outcome_codes": []
    }
  ],
  "edges": [
    {
      "parent_node_id": "nd_cs163_w1",
      "child_node_id": "nd_cs163_w6",
      "kind": "strict",
      "origin": "llm",
      "reason": "Asymptotic complexity analysis is required before analyzing hash table lookup bounds."
    }
  ]
}
```

### 4.3. Custom Topics (`POST /api/v1/roadmaps/{roadmap_id}/custom-topics`)

- `roadmap_id` is obtained from `GET /api/v1/courses/{course_id}/workspace` (or `program_map.courses[].roadmap_id`).

**Request:**

```json
{
  "week": 6,
  "title": "Pointer & Memory Review (Personal)",
  "est_minutes": 45
}
```

**Response (`201 Created`):** Returns the newly created `user_custom` stage object (same shape as `workspace.stages[]`, with `origin: "user_custom"`, `source_page: null`, `gate_locked: false`):

```json
{
  "node_id": "nd_cs163_custom_1",
  "week": 6,
  "title": "Pointer & Memory Review (Personal)",
  "type": "topic",
  "origin": "user_custom",
  "source_page": null,
  "status": "available",
  "gate_locked": false,
  "mastery": 0.0,
  "best_test_score": null,
  "est_minutes": 45,
  "outcome_codes": []
}
```

---

## 5. Progress, Gating, Personalized Proposals (`PTH-24`), Library, Insight & Mina

### 5.1. Study Open & Manual Progress

- `POST /api/v1/roadmap-nodes/{node_id}/open` → logs `material_opened_at` (`204 No Content`).
- `PATCH /api/v1/roadmap-nodes/{node_id}/progress`

**Request:**

```json
{ "status": "self_marked" }
```

- Allowed manual values: `"in_progress" | "self_marked"` (a learner cannot manually set `"verified_passed"`, and setting `"self_marked"` on a `verified_passed` node never downgrades it).

**Response (`200 OK`):**

```json
{
  "node_id": "nd_cs163_w6",
  "status": "self_marked",
  "course_progress_pct": 67
}
```

### 5.2. Stage Assessment (`GET` & `POST .../assessment:submit`)

**`GET /api/v1/roadmap-nodes/{node_id}/assessment?mode=mcq|mixed` (`200 OK`):**
- `mode` defaults to `"mcq"` (multiple-choice only, backward compatible); `"mixed"` returns a balanced set spanning `multiple_choice`, `true_false`, `fill_blank`, and `short_answer`.
- Every served question MUST include `{ id, kind, prompt, choices, origin, source_ref, source_page, quote }`.
- **MUST NOT** return `correct_index`, `expected_answer`, or answers.
- `source_page` is `int >= 1` for paginated sources (`user_material`, PDF/book/slide `ai_formative`) and `int | null` only for verified non-paginated HTML `catalog` sources.

```json
{
  "node_id": "nd_cs163_w6",
  "title": "Hash Tables & Collision Resolution",
  "threshold_pct": 80,
  "time_limit_seconds": 600,
  "provider": "llm",
  "fallback_reason": null,
  "questions": [
    {
      "id": "sq_1",
      "kind": "multiple_choice",
      "prompt": "In separate chaining, what is the expected lookup time under uniform hashing with load factor alpha = n / m?",
      "choices": ["O(1)", "Theta(1 + alpha)", "Theta(log n)", "Theta(n)"],
      "origin": "ai_formative",
      "source_ref": "CLRS §11.2 · Lecture 6 slides",
      "source_page": 259,
      "quote": "In a hash table in which collisions are resolved by chaining, an unsuccessful search takes expected time Theta(1 + alpha)."
    }
  ]
}
```

**`POST /api/v1/roadmap-nodes/{node_id}/assessment:submit` Request:**

- Submit `selected_index` for choice kinds (`multiple_choice`, `true_false`) or `answer_text` for text kinds (`fill_blank`, `short_answer`).

```json
{
  "answers": [
    { "question_id": "sq_1", "selected_index": 2 },
    { "question_id": "sq_2", "answer_text": "chaining" }
  ]
}
```

**Submit Response (`200 OK`):**

```json
{
  "score_pct": 50,
  "best_test_score": 50,
  "passed": false,
  "threshold_pct": 80,
  "new_status": "needs_review",
  "unlocked_next_node_ids": [],
  "weak_topics": ["Collision resolution (chaining vs open addressing)"],
  "recommended_level": "basic",
  "question_results": [
    {
      "question_id": "sq_1",
      "correct": false,
      "selected_index": 2,
      "correct_index": 1,
      "answer_text": null,
      "expected_answer": null,
      "explanation": "Under uniform hashing, each chain has expected length alpha = n/m, so lookup takes Theta(1 + alpha).",
      "source_ref": "CLRS §11.2 · Lecture 6 slides",
      "source_page": 259,
      "quote": "In a hash table in which collisions are resolved by chaining, an unsuccessful search takes expected time Theta(1 + alpha)."
    }
  ],
  "recommended_resources": [
    {
      "id": "res_hash_basic",
      "title": "Hash Tables Visualized (Beginner Guide)",
      "url": "https://visualgo.net/en/hashtable",
      "format": "article",
      "proficiency_level": "basic",
      "verified": true,
      "reason": "Step-by-step visual explanation matching your current review focus."
    }
  ]
}
```

### 5.3. AI Roadmap Personalization Proposal (`PTH-24` / `#331`)

- `POST /api/v1/courses/{course_id}/roadmap:propose`
**Request:**

```json
{
  "weekly_hours": 5,
  "target_goal": "Focus on Midterm prep before Week 8",
  "current_level": "basic"
}
```

- `current_level` uses `proficiency_level` (`"basic" | "intermediate" | "advanced"`).

**Response (`200 OK`):**

- `changes[].action` uses `proposal_action` (`"adjust_minutes" | "skip_known" | "add_foundation" | "split_week" | "reorder_within_week"`). Canonical `origin = "syllabus"` topics are never deleted.

```json
{
  "proposal_id": "prop_01",
  "provider": "llm",
  "fallback_reason": null,
  "summary": "Split Week 6 Hash Tables into 2 lighter sessions and added a 45-min review buffer before Week 8 Midterm.",
  "changes": [
    {
      "node_id": "nd_cs163_w6",
      "action": "adjust_minutes",
      "from_value": 120,
      "to_value": 90,
      "reason": "Fits your 5 h/week budget without pushing past the Week 8 Midterm."
    }
  ]
}
```

- `POST /api/v1/courses/{course_id}/roadmap:accept`

**Request:**

```json
{ "proposal_id": "prop_01", "accepted_change_indices": [0] }
```

**Response (`200 OK`):**

```json
{
  "proposal_id": "prop_01",
  "roadmap_id": "rm_cs163",
  "applied_count": 1,
  "updated_node_ids": ["nd_cs163_w6"]
}
```

### 5.4. Tab 2 · Library (`GET /api/v1/library?course_id=...&kind=...&level=...`)

```json
{
  "items": [
    {
      "id": "tb_clrs",
      "course_id": "crs_cs163",
      "kind": "textbook",
      "title": "Introduction to Algorithms (CLRS)",
      "proficiency_level": "intermediate",
      "verified": true,
      "url": null,
      "source_page": 4
    },
    {
      "id": "mat_w6",
      "course_id": "crs_cs163",
      "kind": "user_material",
      "title": "Week06_HashTables_Slides.pdf",
      "proficiency_level": null,
      "verified": true,
      "pages": 28
    },
    {
      "id": "res_hash_basic",
      "course_id": "crs_cs163",
      "kind": "external",
      "title": "Hash Tables Visualized (Beginner Guide)",
      "proficiency_level": "basic",
      "verified": true,
      "url": "https://visualgo.net/en/hashtable"
    }
  ]
}
```

### 5.5. Tab 3 · Behavioral Insight (`GET /api/v1/courses/{course_id}/insights`)

```json
{
  "course_id": "crs_cs163",
  "current_week": 6,
  "total_stages": 12,
  "verified_passed_count": 3,
  "self_marked_count": 2,
  "remaining_to_pass_stage": 1,
  "avg_study_to_test_hours": 46.0,
  "last_test_score_pct": 50,
  "tone": "nudge",
  "provider": "offline",
  "fallback_reason": null,
  "message_vi": "Bạn đã mở học Tuần 6 cách đây gần 2 ngày và đạt 50% ở bài test gần nhất. Ôn nhanh 25 phút tài liệu cơ bản về Hash Tables rồi làm lại để đạt 80% mở khóa Tuần 7 nhé!"
}
```

### 5.6. Companion / Mina (`GET /api/v1/ai/status` & `POST /api/v1/ai/chat`)

- **Age & K-12 Gating (aligned with live `src/app/companion/persona.py`):**
  - `GET /api/v1/ai/status` exposes `mode` (`off | buddy | mentor | girlfriend`) and `girlfriend_access` (`hidden | locked | confirm | available`).
  - `girlfriend` mode is eligible **only** when `girlfriend_enabled = true`, `account_level = "university"`, `birth_year` is non-null and verified 18+ (fail-closed when `birth_year` is `null`), and `adult_verified = true` (via `POST /api/v1/me/confirm-adult`). Otherwise `companion_mode` is automatically downgraded to `"buddy"`.
- **Language:** Mina replies in the learner's language (`mina_language()` in `src/app/companion/mina.py` — Vietnamese when the learner writes Vietnamese).
- **Schedule reminders (UI only, no new route):** while Pathly is open and `companion_mode` is not `off`, Mina reads `GET /schedule` and `GET /tasks` and shows one reminder at a time: a session from 15 minutes before it starts until it ends, a session without a check-in for 24 hours after it ended, or the learner's own task due within 24 hours. Times use `User.timezone`. Dismissals are kept in the browser.
- **Additive Request Extension on `POST /api/v1/ai/chat`:** Extends live `ChatRequest` (`{ message, mood, require_live }`) with optional `course_id` and `context_snapshot` (the active companion mode comes from the server-validated user profile).

**Request (`POST /api/v1/ai/chat`):**

```json
{
  "message": "Mình mới làm test Hash Tables được 50%, hơi nản",
  "mood": "stressed",
  "require_live": false,
  "course_id": "crs_cs163",
  "context_snapshot": {
    "current_week": 6,
    "last_test_score_pct": 50,
    "avg_study_to_test_hours": 46.0,
    "recommended_level": "basic",
    "active_node_title": "Hash Tables"
  }
}
```

**Response (`200 OK` — matches live `ChatOut`):**

```json
{
  "reply": "Đừng buồn vì 50% ở bài Hash Tables nha, mình thấy bạn mới mở học gần 2 ngày thôi. Xem lại phần xử lý đụng độ cơ bản khoảng 25 phút rồi làm lại cho qua 80% nhé!",
  "provider": "llm",
  "fallback_reason": null,
  "safety_flag": false
}
```
