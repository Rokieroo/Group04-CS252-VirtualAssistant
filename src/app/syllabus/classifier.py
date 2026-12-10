"""3-type syllabus classification and multi-course curriculum extraction (#328).

Pure domain logic (ADR 003): no FastAPI or Starlette dependencies.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal

InputType = Literal["detailed_weekly", "outcomes_or_topics", "program_curriculum"]
INPUT_TYPES: tuple[InputType, ...] = (
    "detailed_weekly",
    "outcomes_or_topics",
    "program_curriculum",
)

# Multi-course university frameworks and national K-12 (GDPT 2018) curriculum documents.
CURRICULUM_HEADING = re.compile(
    r"curriculum\s+framework|program\s+curriculum|program\s+code"
    r"|chương\s+trình\s+đào\s+tạo|chuong\s+trinh\s+dao\s+tao"
    r"|churong\s+trinh\s+dao\s+tao"
    r"|chương\s+trình\s+giáo\s+dục\s+phổ\s+thông|chuong\s+trinh\s+giao\s+duc\s+pho\s+thong"
    r"|khung\s+chương\s+trình|khung\s+chuong\s+trinh",
    re.IGNORECASE,
)
# High-school GDPT 2018 / Vietnamese pacing plans (usually single-course chapter + lesson count).
GDPT_HEADING = re.compile(
    r"phân\s+phối\s+chương\s+trình|phan\s+phoi\s+chuong\s+trinh"
    r"|tài\s+liệu\s+hướng\s+dẫn\s+dạy\s+học|gdpt\s*2018",
    re.IGNORECASE,
)
_PACING_HEADING = re.compile(
    r"phân\s+phối\s+chương\s+trình|phan\s+phoi\s+chuong\s+trinh"
    r"|tài\s+liệu\s+hướng\s+dẫn\s+dạy\s+học",
    re.IGNORECASE,
)

# Explicit weekly schedule rows ("Week 1: ...", "Tuần 2 | ...").
_WEEK_SCHEDULE_LINE = re.compile(
    r"^\s*(?:[-•*]\s*)?(?:week|tuần)\s*(\d{1,2})\s*[:|.\-–]\s*(.+)$",
    re.IGNORECASE,
)
_EXAM_ONLY_WEEK = re.compile(
    r"^\s*(?:midterm|final|giữa\s+kỳ|cuối\s+kỳ|thi\s+(?:giữa|cuối)\s+kỳ|kiểm\s+tra|exam\b)",
    re.IGNORECASE,
)
_UNIT_LINE = re.compile(
    r"^\s*(?:[-•*]\s*)?(?:chương|chapter|chủ\s*đề|lecture|session|unit|bài|phần)"
    r"\s+(\d{1,2}[a-z]?|[ivxlc]+)\s*[.:)\-–]\s*(.+)$",
    re.IGNORECASE,
)

# University curriculum course-list patterns:
# - "- CSC10012: Cơ sở lập trình (4 TC, BB)"
# - "CS163" followed by "Cấu trúc dữ liệu" / "COMP1010" followed by "Intro..."
_INLINE_COURSE = re.compile(
    r"^\s*(?:[-•*]\s*|\d+[.)]\s*)?([A-Z]{2,5}\d{3,5}[A-Z]?)\s*[:|\-–]\s*(.+?)\s*$"
)
_BARE_CODE = re.compile(r"^\s*([A-Z]{2,5}\d{3,5}[A-Z]?)\s*$")
_COURSE_CREDITS = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:TC|tín\s*chỉ|credits?|cr)\b",
    re.IGNORECASE,
)
_PAREN_META = re.compile(r"\s*\([^)]*(?:TC|tín\s*chỉ|credits?|BB|TC\b)[^)]*\)\s*$", re.IGNORECASE)
_NOT_COURSE_CODES = frozenset({
    "CLO", "PLO", "GDPT", "ISSN", "ISBN", "HTTP", "HTTPS", "PAGE", "PART", "WEEK",
    "UNIT", "YEAR", "TERM", "EXAM", "QUIZ", "LAB", "THPT", "THCS", "GDTX",
})
_NON_COURSE_CODE_RE = re.compile(r"^(?:PLO|CLO|CK|CS|CR|LO|SO)\d{1,2}$")
_GRADE_COURSE = re.compile(
    r"\b(?:toán|vật\s*l[ýí]|(?:hóa|hoá)\s*học|sinh\s*học|tin\s*học|tiếng\s*anh|ngữ\s*văn|môn\s+\w+)?\s*"
    r"(?:lớp|grade)\s*(10|11|12)\b",
    re.IGNORECASE,
)
_MULTI_GRADE_CURRICULUM = re.compile(
    r"từ\s+lớp\s+1\s+đến\s+lớp\s+12|ba\s+cấp\s+học|cấp\s+trung\s+học\s+phổ\s+thông|"
    r"giai\s+đoạn\s+giáo\s+dục\s+định\s+hướng\s+nghề\s+nghiệp",
    re.IGNORECASE,
)
_TIER_HINTS: tuple[tuple[re.Pattern[str], int], ...] = (
    (re.compile(r"đại\s*cương|foundation|general\s+education|college\s+core|lớp\s*10", re.IGNORECASE), 1),
    (re.compile(r"cơ\s*sở\s*ngành|core|major\s*\(|lớp\s*11", re.IGNORECASE), 2),
    (re.compile(r"chuyên\s*ngành|tự\s*chọn|elective|advanced|capstone|lớp\s*12", re.IGNORECASE), 3),
)
_PREREQ_LINE = re.compile(
    r"(?:prerequisite|prior[-\s]*course|tiên\s*quyết|học\s*trước|học\s*phần\s*trước)\s*[:|]\s*(.+)",
    re.IGNORECASE,
)
_CODE_TOKEN = re.compile(r"\b([A-Z]{2,5}\d{3,5}[A-Z]?)\b")


_GUIDANCE_MESSAGES: dict[InputType, str] = {
    "detailed_weekly": (
        "Đã nhận diện đề cương có lịch học chi tiết theo từng tuần. "
        "Các chủ đề gốc được giữ nguyên theo cấu trúc tuần của tài liệu."
    ),
    "outcomes_or_topics": (
        "Đã nhận diện tài liệu theo chuẩn đầu ra / chương mục (chưa chia lịch tuần cố định). "
        "Hệ thống đề xuất phân bổ tuần dự kiến (estimated: true) để bạn xem lại và xác nhận."
    ),
    "program_curriculum": (
        "Đã nhận diện khung chương trình đào tạo nhiều môn học. "
        "Hệ thống tách danh sách các môn và gợi ý quan hệ tiên quyết để dựng sơ đồ chương trình."
    ),
}


@dataclass(frozen=True)
class ClassificationResult:
    """Result of classifying a syllabus or curriculum into Pathly's 3 input types."""

    input_type: InputType
    confidence: float
    guidance_message: str
    reason: str


def default_guidance_message(input_type: InputType) -> str:
    """Return the standard Vietnamese UI guidance string for ``input_type``."""
    return _GUIDANCE_MESSAGES[input_type]


def _normalize(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _is_valid_course_code(code: str) -> bool:
    prefix = re.match(r"^[A-Z]+", code)
    if prefix and prefix.group(0) in _NOT_COURSE_CODES:
        return False
    return not _NON_COURSE_CODE_RE.match(code)


def _infer_tier(code: str, active_tier: int | None) -> int:
    if active_tier in (1, 2, 3):
        return active_tier
    digits = re.search(r"(\d)", code)
    if digits:
        lead = int(digits.group(1))
        if lead <= 1:
            return 1
        if lead == 2:
            return 2
        if lead >= 3:
            return 3
    return 2


_SUBJECTS = (
    ("toán", "TOAN"),
    ("tin học", "TIN"),
    ("vật lý", "LY"),
    ("vật lí", "LY"),
    ("hóa học", "HOA"),
    ("hoá học", "HOA"),
    ("tiếng anh", "ANH"),
    ("ngữ văn", "VAN"),
)


def _subject_prefix_from_text(text: str) -> str | None:
    norm = _normalize(text)
    return next((prefix for keyword, prefix in _SUBJECTS if keyword in norm), None)


def _subject_prefix(pages: list[str], title: str = "") -> str:
    if title and (prefix := _subject_prefix_from_text(title)):
        return prefix
    return _subject_prefix_from_text("\n".join(pages[:2])) or "K12"


def grade_course_code(title: str, pages: list[str]) -> str | None:
    """The id a grade unit without a printed code gets ("Toán lớp 10" -> "TOAN-10"), the same
    one the offline extractor gives it; None when the title names no grade 10-12."""
    match = _GRADE_COURSE.search(title)
    return f"{_subject_prefix(pages, title)}-{match.group(1)}" if match else None


def is_grade_title_grounded(title: str, page: str, pages: list[str]) -> bool:
    """Verify a K-12 grade unit title (e.g. 'Toán lớp 10' or 'Lớp 11') is grounded on ``page``."""
    stripped = re.sub(r"[\s\-–—:,()]+", " ", title).strip()
    match = _GRADE_COURSE.search(stripped)
    if not match or len(stripped.split()) > 6:
        return False
    grade = match.group(1)
    compact_page = re.sub(r"\s+", "", page).casefold()
    if f"lớp{grade}" not in compact_page and f"grade{grade}" not in compact_page:
        return False
    title_subject = _subject_prefix_from_text(stripped)
    if title_subject is None:
        return bool(re.fullmatch(r"(?:lớp|grade)\s*(?:10|11|12)", stripped, re.IGNORECASE))
    doc_subject = _subject_prefix_from_text(page) or _subject_prefix_from_text("\n".join(pages[:2]))
    if doc_subject != title_subject:
        return False
    remainder = _GRADE_COURSE.sub("", stripped)
    remainder = re.sub(r"\b(?:môn|chương\s+trình|thpt|gdpt|2018)\b", "", remainder, flags=re.IGNORECASE)
    return not remainder.strip()


def fallback_course_code(title: str, pages: list[str]) -> str | None:
    """Deterministic course identifier when the source prints no course code."""
    if code := grade_course_code(title, pages):
        return code
    folded = unicodedata.normalize("NFKD", title.replace("đ", "d").replace("Đ", "D"))
    ascii_text = "".join(ch for ch in folded if unicodedata.category(ch) != "Mn")
    slug = re.sub(r"[^A-Z0-9]+", "-", ascii_text.upper()).strip("-")
    return slug[:32].rstrip("-") or None


def extract_program_courses(pages: list[str]) -> tuple[list[dict], list[dict]]:
    """Deterministically extract ``(program_courses, program_edges)`` from curriculum pages.

    Every extracted course cites a real ``source_page`` in ``1..len(pages)``.
    """
    courses_by_code: dict[str, dict] = {}
    grade_hits: dict[tuple[str, int], tuple[str, int]] = {}
    prereq_mentions: list[tuple[str, str]] = []  # (parent_code, raw_context_or_child)
    active_tier: int | None = None
    last_code: str | None = None
    doc_prefix = _subject_prefix(pages)

    for page_no, content in enumerate(pages, start=1):
        lines = content.splitlines()
        i = 0
        while i < len(lines):
            raw = lines[i].strip()
            if not raw:
                i += 1
                continue
            for pat, tier in _TIER_HINTS:
                if pat.search(raw) and len(raw) <= 100:
                    active_tier = tier

            # Inline course entry: "- CSC10012: Cơ sở lập trình (4 TC, BB)"
            if m := _INLINE_COURSE.match(raw):
                code = m.group(1).upper()
                if _is_valid_course_code(code):
                    tail = m.group(2)
                    cr_match = _COURSE_CREDITS.search(tail)
                    credits = float(cr_match.group(1).replace(",", ".")) if cr_match else None
                    title = _PAREN_META.sub("", tail).split("|")[0].strip(" -–:;,")
                    if title and re.search(r"[^\W\d_]", title):
                        courses_by_code.setdefault(code, {
                            "code": code,
                            "title": title,
                            "credits": credits,
                            "tier": _infer_tier(code, active_tier),
                            "source_page": page_no,
                        })
                        # A repeated entry is still the course the next prerequisite line is about.
                        last_code = code
                    i += 1
                    continue

            # Split-line PDF table row: "COMP1010" followed by "Introduction to Programming"
            if m := _BARE_CODE.match(raw):
                code = m.group(1).upper()
                if _is_valid_course_code(code):
                    title = None
                    credits = None
                    j = i + 1
                    while j < min(len(lines), i + 5):
                        nxt = lines[j].strip()
                        if not nxt:
                            j += 1
                            continue
                        if _BARE_CODE.match(nxt):
                            break
                        if re.fullmatch(r"\d+(?:[.,]\d+)?", nxt):
                            val = float(nxt.replace(",", "."))
                            if credits is None and 0 < val <= 12:
                                credits = val
                            j += 1
                            continue
                        if len(nxt) <= 4 and re.fullmatch(r"(?:BB|TC|Tự\s*chọn)", nxt, re.IGNORECASE):
                            j += 1
                            continue
                        if title is None and re.search(r"[^\W\d_]{3,}", nxt) and not re.match(
                            r"^(?:Trang|Page|---)\b", nxt, re.IGNORECASE
                        ):
                            title = nxt.strip(" -–:;,")
                        j += 1
                    if title:
                        courses_by_code.setdefault(code, {
                            "code": code,
                            "title": title,
                            "credits": credits,
                            "tier": _infer_tier(code, active_tier),
                            "source_page": page_no,
                        })
                        last_code = code
                    i += 1
                    continue

            # GDPT high-school multi-grade curriculum mentions (Lớp 10 / 11 / 12)
            for gm in _GRADE_COURSE.finditer(raw):
                grade = int(gm.group(1))
                prefix = (
                    _subject_prefix_from_text(gm.group(0))
                    or _subject_prefix_from_text(raw)
                    or doc_prefix
                )
                grade_hits.setdefault((prefix, grade), (raw[:120], page_no))

            if last_code and (pm := _PREREQ_LINE.search(raw)):
                for token in _CODE_TOKEN.findall(pm.group(1)):
                    parent = token.upper()
                    if parent != last_code:
                        prereq_mentions.append((parent, last_code))
            i += 1

    courses = list(courses_by_code.values())
    has_curriculum = bool(CURRICULUM_HEADING.search("\n".join(pages[:2])))
    if not courses and has_curriculum and len(grade_hits) >= 2:
        # Build grade-level courses when extracting K-12 multi-grade curricula without codes.
        tier_map = {10: 1, 11: 2, 12: 3}
        for prefix, grade in sorted(grade_hits):
            title, pg = grade_hits[(prefix, grade)]
            courses.append({
                "code": f"{prefix}-{grade}",
                "title": title,
                "credits": None,
                "tier": tier_map[grade],
                "source_page": pg,
            })

    known_codes = {c["code"] for c in courses}
    edges: list[dict] = []
    seen_edges: set[tuple[str, str]] = set()
    for parent, child in prereq_mentions:
        if parent in known_codes and child in known_codes and (parent, child) not in seen_edges:
            seen_edges.add((parent, child))
            edges.append({
                "parent_course_code": parent,
                "child_course_code": child,
                "origin": "curriculum_seed",
                "reason": f"Curriculum specifies {parent} before {child}.",
            })
    if not courses_by_code and len(courses) >= 2:
        # Sequential grade progression for K-12 Grade 10 -> 11 -> 12 within each subject.
        for left, right in pairwise(courses):
            if left["code"].rsplit("-", 1)[0] != right["code"].rsplit("-", 1)[0]:
                continue
            key = (left["code"], right["code"])
            if key not in seen_edges:
                seen_edges.add(key)
                edges.append({
                    "parent_course_code": left["code"],
                    "child_course_code": right["code"],
                    "origin": "curriculum_seed",
                    "reason": "Sequential grade progression in the curriculum.",
                })
    return courses, edges


def count_weekly_schedule_lines(pages: list[str]) -> int:
    """Count distinct explicit weekly schedule rows (excluding assessment-only dates)."""
    weeks: set[int] = set()
    for content in pages:
        for line in content.splitlines():
            m = _WEEK_SCHEDULE_LINE.match(line)
            if not m:
                continue
            tail = m.group(2).strip()
            if _EXAM_ONLY_WEEK.match(tail):
                continue
            week_num = int(m.group(1))
            if 1 <= week_num <= 52:
                weeks.add(week_num)
    return len(weeks)


def classify_syllabus_pages(
    pages: list[str],
    parsed_weeks: list[dict] | None = None,
    program_courses: list[dict] | None = None,
) -> ClassificationResult:
    """Classify document pages into ``detailed_weekly``, ``outcomes_or_topics``, or ``program_curriculum``."""
    joined = "\n".join(pages[:4]) + ("\n" + "\n".join(pages[4:]) if len(pages) > 4 else "")
    courses = (
        program_courses
        if program_courses is not None
        else extract_program_courses(pages)[0]
    )
    has_curriculum_heading = bool(CURRICULUM_HEADING.search(joined))
    has_gdpt_pacing = bool(GDPT_HEADING.search("\n".join(pages[:2])))
    is_single_course_pacing = bool(_PACING_HEADING.search("\n".join(pages[:2])))
    multi_grade = bool(_MULTI_GRADE_CURRICULUM.search(joined))

    weekly_lines = count_weekly_schedule_lines(pages)
    unit_hits = sum(1 for page in pages for line in page.splitlines() if _UNIT_LINE.match(line))
    explicit_parsed_weeks = sum(
        1 for w in (parsed_weeks or ()) if isinstance(w, dict) and w.get("estimated") is not True
    )
    all_estimated = bool(parsed_weeks) and all(
        isinstance(w, dict) and w.get("estimated") is True for w in (parsed_weeks or ())
    )

    # 1. Program curriculum: curriculum heading + multi-course structure (or >=5 distinct courses),
    # and NOT a single-course pacing table or a dense unit-by-unit single-subject guide (e.g. GDTX Lớp 11).
    # Chapter headings veto only a document without multi-course evidence.
    single_course_units = (unit_hits >= 4 and len(courses) < 3) or (
        len(parsed_weeks or ()) >= 4 and len(courses) < 5)
    if not is_single_course_pacing and not single_course_units and (
        (has_curriculum_heading and (len(courses) >= 2 or multi_grade))
        or (len(courses) >= 5 and weekly_lines < 2 and explicit_parsed_weeks < 2)
    ):
        conf = 0.94 if (has_curriculum_heading and len(courses) >= 3) else 0.88
        return ClassificationResult(
            input_type="program_curriculum",
            confidence=conf,
            guidance_message=default_guidance_message("program_curriculum"),
            reason=f"Detected curriculum framework structure with {len(courses)} course entries.",
        )

    # 2. Detailed weekly: explicit weekly schedule rows or non-estimated parsed weeks.
    if (weekly_lines >= 2 or explicit_parsed_weeks >= 2) and not all_estimated:
        conf = 0.95 if weekly_lines >= 4 or explicit_parsed_weeks >= 4 else 0.88
        return ClassificationResult(
            input_type="detailed_weekly",
            confidence=conf,
            guidance_message=default_guidance_message("detailed_weekly"),
            reason=f"Detected {max(weekly_lines, explicit_parsed_weeks)} explicit weekly schedule entries.",
        )

    # 3. Outcomes or topics: CLOs, chapters, lectures, bullets, or GDPT unit distribution.
    conf = 0.91 if (unit_hits >= 2 or has_gdpt_pacing) else 0.82
    return ClassificationResult(
        input_type="outcomes_or_topics",
        confidence=conf,
        guidance_message=default_guidance_message("outcomes_or_topics"),
        reason=(
            "Detected GDPT unit pacing without fixed weekly rows."
            if has_gdpt_pacing
            else "Detected outcomes, chapters, or topic units without fixed per-week schedule."
        ),
    )
