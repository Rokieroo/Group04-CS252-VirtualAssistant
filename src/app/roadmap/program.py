"""Pure topological tier computation for the Tiered Program Map (#322)."""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import defaultdict, deque
from collections.abc import Iterable, Sequence

from app.concepts.normalize import comparison_key
from app.llm import (
    LLMClient,
    can_invoke_llm,
    classify_llm_error,
    is_live_client,
)
from app.roadmap.graph import would_create_cycle_adjacency

_IT_CS_TIER_LABELS: dict[int, str] = {
    1: "Foundation",
    2: "Core",
    3: "Advanced",
    4: "Specialization",
}

_K12_VN_TIER_LABELS: dict[int, str] = {
    1: "Nền tảng",
    2: "Trọng tâm",
    3: "Vận dụng cao",
    4: "Chuyên sâu",
}


def compute_course_tiers(
    course_ids: Sequence[str],
    edges: Iterable[tuple[str, str]],
) -> dict[str, int]:
    """Return 1-based longest-path prerequisite tiers for a set of courses.

    Courses with no incoming prerequisites sit in Tier 1. Each directed edge
    ``(parent_course_id, child_course_id)`` pushes ``child`` to at least
    ``tier[parent] + 1``. Any unexpected cycle falls back to bounded relaxation.
    """
    tiers: dict[str, int] = {cid: 1 for cid in course_ids}
    if not tiers:
        return tiers

    indegree: dict[str, int] = {cid: 0 for cid in course_ids}
    children: dict[str, list[str]] = defaultdict(list)
    seen_edges: set[tuple[str, str]] = set()

    for parent, child in edges:
        if parent not in tiers or child not in tiers or parent == child:
            continue
        pair = (parent, child)
        if pair in seen_edges:
            continue
        seen_edges.add(pair)
        children[parent].append(child)
        indegree[child] += 1

    queue: deque[str] = deque(cid for cid in course_ids if indegree[cid] == 0)
    visited = 0
    while queue:
        parent = queue.popleft()
        visited += 1
        next_tier = tiers[parent] + 1
        for child in children.get(parent, ()):
            tiers[child] = max(tiers[child], next_tier)
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)

    if visited < len(tiers):
        # Defensive cycle guard if legacy non-DAG rows exist.
        cap = len(tiers)
        for _ in range(cap):
            changed = False
            for parent, child in seen_edges:
                candidate = min(cap, tiers[parent] + 1)
                if candidate > tiers[child]:
                    tiers[child] = candidate
                    changed = True
            if not changed:
                break

    return tiers


def tier_labels(track: str, max_tier: int = 3) -> list[dict[str, int | str]]:
    """Build ordered tier metadata rows spanning 1..max(3, max_tier)."""
    labels = _K12_VN_TIER_LABELS if track == "k12_vn" else _IT_CS_TIER_LABELS
    top = max(3, max_tier)
    out: list[dict[str, int | str]] = []
    for tier in range(1, top + 1):
        default_label = f"Mức {tier}" if track == "k12_vn" else f"Tier {tier}"
        out.append({"tier": tier, "label": labels.get(tier, default_label)})
    return out


_COURSE_PREREQ_PROMPT = (
    "Given a list of academic courses, identify direct prerequisite edges "
    "as JSON {\"edges\": [{\"parent_code\": str, \"child_code\": str, \"reason\": str, "
    "\"confidence\": float}]}. Only link genuinely foundational prerequisites."
)

_COURSE_PREREQ_SCHEMA = {
    "type": "object",
    "properties": {
        "edges": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "parent_code": {"type": "string"},
                    "child_code": {"type": "string"},
                    "reason": {"type": "string"},
                    "confidence": {"type": "number"},
                },
                "required": ["parent_code", "child_code", "reason"],
            },
        }
    },
    "required": ["edges"],
}

# Known progression pairs (parent keywords -> child keywords, reason)
_KNOWN_COURSE_PROGRESSIONS: tuple[tuple[tuple[str, ...], tuple[str, ...], str], ...] = (
    (
        (
            "intro to programming",
            "introduction to programming",
            "intro programming",
            "intro to cs",
            # Not bare "programming": "Dynamic Programming", "Web Programming" or
            # "Programming Languages" are not prerequisites of data structures.
            "programming fundamentals",
            "fundamentals of programming",
            "programming 1",
            "programming i",
            "cs160",
            "cs161",
            "cs101",
            "nmlt",
            "nhập môn lập trình",
            "nhap mon lap trinh",
            "nhập môn tin học",
            "nhap mon tin hoc",
        ),
        ("data structures", "dsa", "algorithms", "cs163", "ctdl", "cấu trúc dữ liệu"),
        "Programming fundamentals and recursion are prerequisites for data structures and algorithms.",
    ),
    (
        ("data structures", "dsa", "cs163", "ctdl", "cấu trúc dữ liệu"),
        ("database", "operating system", "os", "compiler", "machine learning", "máy học", "artificial intelligence", "trí tuệ nhân tạo", "deep learning", "học sâu", "software", "hệ điều hành", "cơ sở dữ liệu"),
        "Core data structures and algorithmic complexity underpin systems and AI engineering courses.",
    ),
    (
        ("calculus", "vi tích phân", "giải tích", "giai tich", "linear algebra", "đại số tuyến tính"),
        ("probability", "statistics", "machine learning", "deep learning", "xác suất", "thống kê", "học máy", "máy học", "học sâu"),
        "Calculus and linear algebra provide the mathematical basis for probability and machine learning.",
    ),
    (
        ("probability", "statistics", "xác suất", "thống kê"),
        ("machine learning", "deep learning", "máy học", "học máy", "học sâu", "artificial intelligence", "trí tuệ nhân tạo"),
        "Probability and statistics underpin statistical learning and AI models.",
    ),
    (
        ("discrete", "cấu trúc rời rạc", "toán rời rạc", "toan roi rac"),
        ("data structures", "algorithms", "graph", "automata", "dsa", "cấu trúc dữ liệu"),
        "Discrete mathematics and proof techniques support formal algorithm and graph analysis.",
    ),
    (
        ("toán 10", "toan 10"),
        ("toán 11", "toan 11"),
        "Kiến thức Toán 10 là nền tảng cho chương trình Toán 11.",
    ),
    (
        ("toán 11", "toan 11"),
        ("toán 12", "toan 12"),
        "Kiến thức Giải tích và Hình học lớp 11 nối tiếp trực tiếp lên Toán 12 ôn thi THPT.",
    ),
    (
        ("tin học 10", "tin hoc 10"),
        ("tin học 11", "tin hoc 11"),
        "Kỹ năng lập trình cơ bản lớp 10 là nền tảng cho thuật toán lớp 11.",
    ),
    (
        ("tin học 11", "tin hoc 11"),
        ("tin học 12", "tin hoc 12"),
        "Kiến thức cấu trúc dữ liệu và thuật toán lớp 11 hỗ trợ trực tiếp Tin học 12.",
    ),
)

_LIST_PREFIX = r"(?:[-*•]\s*|\d+[.)]\s*)"
_CURRICULUM_HEAD_RE = re.compile(
    rf"^{_LIST_PREFIX}?(?P<code>[A-Za-z]{{2,8}}\d{{2,5}}[A-Za-z]?)\s*[:\-–]\s*(?P<title>.+)$",
    re.IGNORECASE,
)
_PIPE_CODE_RE = re.compile(
    rf"^{_LIST_PREFIX}?(?P<code>[A-Za-z]{{2,8}}\d{{2,5}}[A-Za-z]?)$",
    re.IGNORECASE,
)
_NON_COURSE_CODE_RE = re.compile(r"^(?:PLO|CLO|ELO|CK|CR|LO|SO)\d{1,2}$", re.IGNORECASE)
_PAGE_MARKER_RE = re.compile(r"^---\s*page\s+(\d+)\s*---$", re.IGNORECASE)
_SEMESTER_HEADING_RE = re.compile(
    r"^(?:học\s*kỳ|hoc\s*ky|semester)\s*[:.]?\s*(\d{1,2})\s*[:\-–]?$",
    re.IGNORECASE,
)
_SECTION_HEADING_RE = re.compile(
    r"^(?:"
    r"#{1,6}\s+\S.*"
    r"|(?:\d+(?:\.\d+)*\.|[IVXLC]+\.)\s+(?![A-Za-z]{2,8}\d{2,5}[A-Za-z]?\b)\S.*"
    r"|(?i:phụ\s*lục|appendix|electives?|elective\s+courses?|trailing\s+electives?"
    r"|môn\s*tự\s*chọn|học\s*phần\s*tự\s*chọn|danh\s*sách\s*học\s*phần"
    r"|ghi\s*chú|notes?|tài\s*liệu\s*tham\s*khảo|references)\b.*"
    r"|[A-ZÀ-Ỹ][A-ZÀ-Ỹ0-9\s,&/\-–()]{2,}:"
    r")$"
)
_CREDITS_SEG_RE = re.compile(r"^(?P<credits>\d+(?:\.\d+)?)\s*(?:credits?|tc|tín chỉ)?$", re.IGNORECASE)
_SEMESTER_SEG_RE = re.compile(
    r"^(?:semester|sem|hk|học\s*kỳ)\s*[:.]?\s*(?P<semester>\d{1,2})$",
    re.IGNORECASE,
)
_PREREQ_SEG_RE = re.compile(r"^(?:prereq(?:uisites?)?|tiên quyết)\s*[:=]\s*(?P<prereqs>.+)$", re.IGNORECASE)


def _norm_token(value: str) -> str:
    return " ".join((value or "").casefold().split())


def _course_matches_keywords(course: dict, keywords: tuple[str, ...]) -> bool:
    hay = f"{course.get('code') or ''} {course.get('title') or ''}".casefold()
    # Whole words (plural allowed): "os" must not match "philosophy".
    return any(re.search(rf"(?<!\w){re.escape(kw)}s?(?!\w)", hay) for kw in keywords)


def _filter_cycle_free_edges(
    course_ids: Sequence[str],
    existing_edges: Iterable[tuple[str, str]],
    candidates: Iterable[dict],
) -> list[dict]:
    """Filter duplicate, self-loop, or cycle-forming cross-course prerequisites."""
    adjacency: dict[str, list[str]] = {cid: [] for cid in course_ids}
    seen: set[tuple[str, str]] = set()
    for p, c in existing_edges:
        if p in adjacency and c in adjacency and p != c and (p, c) not in seen:
            adjacency[p].append(c)
            seen.add((p, c))

    accepted: list[dict] = []
    for cand in candidates:
        parent_id = cand["parent_course_id"]
        child_id = cand["child_course_id"]
        pair = (parent_id, child_id)
        if (
            parent_id not in adjacency
            or child_id not in adjacency
            or parent_id == child_id
            or pair in seen
        ):
            continue
        if would_create_cycle_adjacency(adjacency, parent_id, child_id):
            continue
        adjacency[parent_id].append(child_id)
        seen.add(pair)
        accepted.append(cand)
    return accepted


def propose_course_prerequisites(
    courses: Sequence[dict],
    *,
    existing_edges: Iterable[tuple[str, str]] = (),
    scoped_course_ids: Iterable[str] | None = None,
    llm: LLMClient | None = None,
) -> tuple[list[dict], str, str | None]:
    """Infer cycle-free prerequisite edges across courses via LLM or deterministic heuristics."""
    if len(courses) < 2:
        return [], "offline", "not_configured" if llm is None else None

    course_ids = [c["id"] for c in courses]
    lookup: dict[str, str] = {}
    for c in courses:
        lookup[_norm_token(c["id"])] = c["id"]
        if c.get("code"):
            lookup[_norm_token(c["code"])] = c["id"]
        if c.get("title"):
            lookup[_norm_token(c["title"])] = c["id"]

    candidates: list[dict] = []
    provider = "offline"
    fallback_reason: str | None = "not_configured"

    if can_invoke_llm(llm):
        listing = "\n".join(
            f"- code={c.get('code') or c['id']} | title={c.get('title')}"
            for c in courses
        )
        try:
            res = llm.complete(
                listing,
                system=_COURSE_PREREQ_PROMPT,
                json_schema=_COURSE_PREREQ_SCHEMA,
                max_tokens=1024,
                temperature=0.0,
            )
            data = json.loads(res.text)
            raw_edges = data.get("edges") if isinstance(data, dict) else []
            if isinstance(raw_edges, list):
                for item in raw_edges:
                    if not isinstance(item, dict):
                        continue
                    p_key = _norm_token(str(item.get("parent_code") or item.get("parent_course_id") or ""))
                    c_key = _norm_token(str(item.get("child_code") or item.get("child_course_id") or ""))
                    p_id = lookup.get(p_key)
                    c_id = lookup.get(c_key)
                    if p_id and c_id and p_id != c_id:
                        raw_conf = item.get("confidence")
                        try:
                            conf = 0.85 if raw_conf is None else float(raw_conf)
                        except (TypeError, ValueError):
                            continue  # a malformed score is no evidence for the edge
                        if math.isnan(conf):
                            continue
                        candidates.append(
                            {
                                "parent_course_id": p_id,
                                "child_course_id": c_id,
                                "origin": "llm_inferred",
                                "confidence": max(0.0, min(1.0, conf)),
                                "reason": str(item.get("reason") or "Prerequisite relationship.")[:300],
                            }
                        )
            live = is_live_client(llm)
            provider = "llm" if live else "offline"
            fallback_reason = None if live else "not_configured"
        except Exception as exc:  # noqa: BLE001
            fallback_reason = classify_llm_error(exc)

    # Supplement with deterministic academic progressions cleanly when offline or sparse.
    # Keep origin="llm_inferred" to stay within db/schema.sql's ck_course_prereqs_origin
    # (adding a dedicated "heuristic" enum requires a coordinated migration + pathly-v1.md update).
    # Disclose heuristic provenance in the reason text instead.
    for parent_kws, child_kws, reason in _KNOWN_COURSE_PROGRESSIONS:
        parents = [c for c in courses if _course_matches_keywords(c, parent_kws)]
        children = [c for c in courses if _course_matches_keywords(c, child_kws)]
        for p in parents:
            for ch in children:
                if p["id"] == ch["id"]:
                    continue
                candidates.append(
                    {
                        "parent_course_id": p["id"],
                        "child_course_id": ch["id"],
                        "origin": "llm_inferred",
                        "confidence": 0.9,
                        "reason": f"[Heuristic] {reason}"[:300],
                    }
                )

    if scoped_course_ids is not None:
        scope = set(scoped_course_ids)
        candidates = [
            cand
            for cand in candidates
            if cand["parent_course_id"] in scope or cand["child_course_id"] in scope
        ]

    accepted = _filter_cycle_free_edges(course_ids, existing_edges, candidates)
    return accepted, provider, fallback_reason


def _parse_curriculum_row(
    line: str, *, active_semester: int | None
) -> tuple[str, str, float | None, int | None, str] | None:
    """Parse one pipe- or colon-separated curriculum course line into structured fields."""
    segments = [seg.strip() for seg in line.split("|") if seg.strip()]
    if not segments:
        return None
    if match := _CURRICULUM_HEAD_RE.match(segments[0]):
        code = match.group("code").upper()
        title = match.group("title").strip(" -–:|")
        extra_segments = segments[1:]
    elif len(segments) >= 2 and (pipe_match := _PIPE_CODE_RE.match(segments[0])):
        code = pipe_match.group("code").upper()
        title = segments[1].strip(" -–:|")
        extra_segments = segments[2:]
    else:
        return None
    if not title or _NON_COURSE_CODE_RE.match(code):
        return None

    credits: float | None = None
    semester: int | None = active_semester
    prereq_raw = ""
    for seg in extra_segments:
        if c_match := _CREDITS_SEG_RE.match(seg):
            credits = float(c_match.group("credits"))
        elif s_match := _SEMESTER_SEG_RE.match(seg):
            sem = int(s_match.group("semester"))
            if 1 <= sem <= 20:
                semester = sem
        elif p_match := _PREREQ_SEG_RE.match(seg):
            prereq_raw = p_match.group("prereqs").strip()
    return code, title, credits, semester, prereq_raw


def extract_program_curriculum(raw_text: str) -> tuple[list[dict], list[dict]]:
    """Deterministically extract program courses and prerequisite codes from curriculum text."""
    courses: list[dict] = []
    courses_by_code: dict[str, dict] = {}
    edges: list[dict] = []
    seen_edges: set[tuple[str, str]] = set()
    lines = [line.strip() for line in (raw_text or "").splitlines() if line.strip()]
    current_page: int | None = None
    active_semester: int | None = None

    for page_idx, line in enumerate(lines, start=1):
        if page_match := _PAGE_MARKER_RE.match(line):
            parsed_page = int(page_match.group(1))
            if parsed_page >= 1:
                current_page = parsed_page
            continue
        if sem_head := _SEMESTER_HEADING_RE.match(line):
            sem_num = int(sem_head.group(1))
            if 1 <= sem_num <= 20:
                active_semester = sem_num
            continue
        if (
            "|" not in line
            and _SECTION_HEADING_RE.match(line)
            and not (_CURRICULUM_HEAD_RE.match(line) or _PIPE_CODE_RE.match(line))
        ):
            active_semester = None
            continue
        parsed_row = _parse_curriculum_row(line, active_semester=active_semester)
        if parsed_row is None:
            continue
        code, title, credits, semester, prereq_raw = parsed_row

        source_page = (
            current_page
            if current_page is not None
            else (1 if len(lines) < 30 else (page_idx // 30) + 1)
        )
        if code in courses_by_code:
            existing = courses_by_code[code]
            if existing["credits"] is None and credits is not None:
                existing["credits"] = credits
            if existing["semester"] is None and semester is not None:
                existing["semester"] = semester
        else:
            entry = {
                "code": code,
                "title": title,
                "credits": credits,
                "semester": semester,
                "tier": 1,
                "source_page": source_page,
            }
            courses_by_code[code] = entry
            courses.append(entry)
        if prereq_raw and prereq_raw.lower() not in {"-", "none", "không", "n/a"}:
            for p_code in re.split(r"[,;/&\s]+", prereq_raw):
                clean = p_code.strip().upper()
                if (
                    re.fullmatch(r"[A-Z]{2,8}\d{2,5}[A-Z]?", clean)
                    and clean != code
                    and (clean, code) not in seen_edges
                ):
                    seen_edges.add((clean, code))
                    edges.append(
                        {
                            "parent_course_code": clean,
                            "child_course_code": code,
                            "origin": "curriculum_seed",
                            "reason": f"Curriculum specifies {clean} as prerequisite for {code}.",
                        }
                    )

    # Also support simple arrow chains e.g. "Toán 10 -> Toán 11 -> Toán 12"
    if not courses:
        arrow_codes: dict[str, str] = {}
        for line in lines:
            if "->" not in line and "→" not in line:
                continue
            parts = [p.strip() for p in re.split(r"->|→", line) if p.strip()]
            codes = []
            for part in parts:
                # Accent-folded key: "toán 10" on a later line is the same course, and
                # "Toán" becomes "TOAN", not "TON".
                key = comparison_key(part) or " ".join(part.casefold().split())
                if key not in arrow_codes:
                    tokens = key.split()
                    code = "".join(tokens).upper()
                    is_single_or_numbered = len(tokens) == 1 or (
                        len(tokens) == 2 and tokens[0].isalpha() and tokens[1].isdigit()
                    )
                    if len(code) > 16 or not is_single_or_numbered:
                        # Multi-token or long titles keep a stable code across imports:
                        # a prefix plus a hash of the whole key, so distinct titles never collide.
                        digest = hashlib.sha1(key.encode()).hexdigest()[:6].upper()
                        code = code[:10] + digest
                    arrow_codes[key] = code
                    courses.append(
                        {
                            "code": code,
                            "title": part,
                            "credits": None,
                            "tier": 1,
                            "source_page": 1,
                            "synthetic": True,  # a generated code, not one the curriculum gave
                        }
                    )
                codes.append(arrow_codes[key])
            for idx in range(len(parts) - 1):
                if codes[idx] == codes[idx + 1]:
                    continue
                edges.append(
                    {
                        "parent_course_code": codes[idx],
                        "child_course_code": codes[idx + 1],
                        "origin": "curriculum_seed",
                        "reason": f"{parts[idx]} leads directly to {parts[idx + 1]} in curriculum.",
                    }
                )

    return courses, edges

