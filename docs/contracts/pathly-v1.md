# Pathly API & JSON Data Contract (`pathly-v1`)

- **Issue:** `#315` (`PTH-01`)
- **Status:** Draft for Team Sign-off (UI / BE / AI / QA sign off via comment on `#315`)
- **Companion Mock File:** `ui/src/demo-data/pathly-v1-mock.json`
- **Key Decisions Locked:**
  - **ADR-004 Option B:** AI-authored formative questions (`origin = "ai_formative"`) are permitted in diagnostic & stage tests **only** when every question carries verifiable `source_page` + `quote`.
  - **Anti-"Final Exam in Week 1" Rule:** Assessments with `due_week: null` MUST appear at their `resolved_week` — derived from `due_date` when set, or `max(topic_week) + 1` when no `due_date` is set; if the syllabus also has no topic weeks, `resolved_week` MUST be `null` (placed in an unscheduled/undated bucket) — consistently across the API, Timeline, and Graph. Neither backend nor frontend may default an unweeked assessment to Week `1`.
  - **Gating Threshold:** `gating_pass_threshold = 70` (percentage).
  - **Opaque IDs:** All entity IDs (`course_id`, `node_id`, `syllabus_id`, `proposal_id`) are opaque strings (UUIDs in PostgreSQL/SQLite, prefixed strings in mock JSON). Frontend MUST NOT parse prefixes like `crs_` or `nd_`.
  - **Gating & Progress Edge-Case Rules (`PTH-12`):**
    1. *Unlocking:* `self_marked` records manual study progress but does **not** unlock gated next stages; only `verified_passed` (`>= 70%`) or placement `known` unlocks the next gated stage.
    2. *Retake:* Once a stage is `verified_passed`, retaking the test with a lower score never downgrades status and always keeps the highest `best_test_score`.
    3. *Course `progress_pct`:* Computed as `round(completed_canonical_stages / total_canonical_stages * 100)` where `completed` = `verified_passed` or `self_marked` (`user_custom` topics do not inflate or dilute canonical syllabus progress).
- **Note on Examples:** Specific values in the payloads below (`CS163`, `Hash Tables`, `Week 6`, scores, etc.) are **illustrative examples only** — the **JSON field names, types, endpoints, and enums** are the binding contract for all teams.

---

## 1. Shared Enums & K-12 Label Mapping

```json
{
  "track": "it_cs | k12_vn",
  "input_type": "detailed_weekly | outcomes_or_topics | program_curriculum",
  "topic_origin": "syllabus | user_custom",
  "question_origin": "catalog | user_material | ai_formative",
  "proficiency_level": "basic | intermediate | advanced",
  "stage_status": "locked | available | in_progress | self_marked | verified_passed | needs_review",
  "companion_mode": "off | buddy | mentor | girlfriend",
  "gating_pass_threshold": 70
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
  "self_level": "beginner",
  "weekly_hours": 6,
  "target_deadline": "2027-03-01"
}
```

**Response (`200 OK`):**

```json
{
  "diagnostic_id": "diag_01",
  "track": "it_cs",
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
- `account_level` (`university | k12`) and `birth_year` already exist on `users` (`db/schema.sql`) and are collected at sign-up (`AuthScreen`), driving `track` defaults and K-12 `girlfriend` mode gating.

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

**Response (`200 OK`):**

```json
{
  "syllabus_id": "syl_cs163",
  "input_type": "detailed_weekly",
  "confidence": 0.95,
  "guidance_message": "Detected a weekly course syllabus. Canonical topics are locked to preserve the original structure.",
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
      "resolved_week": 13,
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
      "code": "CS161",
      "title": "Introduction to Programming",
      "tier": 1,
      "status": "verified_passed",
      "progress_pct": 100,
      "origin": "curriculum_seed"
    },
    {
      "id": "crs_cs163",
      "code": "CS163",
      "title": "Data Structures and Algorithms",
      "tier": 2,
      "status": "in_progress",
      "progress_pct": 45,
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

```json
{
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
    { "id": "as_fin", "title": "Final Exam", "kind": "final", "weight": 50, "due_week": null, "due_date": "2026-12-18", "resolved_week": 13, "source_page": 3 }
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
  ]
}
```

### 4.3. Custom Topics (`POST /api/v1/roadmaps/{roadmap_id}/custom-topics`)

```json
{
  "week": 6,
  "title": "Pointer & Memory Review (Personal)",
  "est_minutes": 45
}
```

---

## 5. Progress, Gating, Personalized Proposals (`PTH-24`), Library, Insight & Mina

### 5.1. Study Open & Manual Progress

- `POST /api/v1/roadmap-nodes/{node_id}/open` → logs `material_opened_at` (`204 No Content`).
- `PATCH /api/v1/roadmap-nodes/{node_id}/progress`

```json
{ "status": "self_marked" }
```

### 5.2. Stage Assessment (`GET` & `POST .../assessment:submit`)

**`GET /api/v1/roadmap-nodes/{node_id}/assessment` (`200 OK`):**
Every served question MUST include `{ id, prompt, choices, origin, source_ref, source_page, quote }`.

```json
{
  "node_id": "nd_cs163_w6",
  "title": "Hash Tables & Collision Resolution",
  "threshold_pct": 70,
  "time_limit_seconds": 600,
  "questions": [
    {
      "id": "sq_1",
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

```json
{
  "answers": [
    { "question_id": "sq_1", "selected_index": 2 }
  ]
}
```

**Submit Response (`200 OK`):**

```json
{
  "score_pct": 50,
  "passed": false,
  "threshold_pct": 70,
  "new_status": "needs_review",
  "unlocked_next_node_ids": [],
  "weak_topics": ["Collision resolution (chaining vs open addressing)"],
  "recommended_level": "basic",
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
  "current_level": "beginner"
}
```

**Response (`200 OK`):**

```json
{
  "proposal_id": "prop_01",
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

```json
{ "proposal_id": "prop_01", "accepted_change_indices": [0] }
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
  "message_vi": "Bạn đã mở học Tuần 6 cách đây gần 2 ngày và đạt 50% ở bài test gần nhất. Ôn nhanh 25 phút tài liệu cơ bản về Hash Tables rồi làm lại để đạt 70% mở khóa Tuần 7 nhé!"
}
```

### 5.6. Companion / Girlfriend Mode (`POST /api/v1/ai/chat`)

- `account_level = "k12"` or under-18: backend enforces `girlfriend_mode_allowed = false` and rejects/downgrades `companion_mode: "girlfriend"` to `"buddy"`.
- Responds in the learner's language (Vietnamese when user writes Vietnamese).

```json
{
  "course_id": "crs_cs163",
  "companion_mode": "girlfriend",
  "message": "Mình mới làm test Hash Tables được 50%, hơi nản",
  "context_snapshot": {
    "current_week": 6,
    "last_test_score_pct": 50,
    "avg_study_to_test_hours": 46.0,
    "recommended_level": "basic",
    "active_node_title": "Hash Tables"
  }
}
```
