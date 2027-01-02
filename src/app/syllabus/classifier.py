"""3-type syllabus classification and multi-course curriculum extraction (#328).

Pure domain logic (ADR 003): no FastAPI or Starlette dependencies.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal

from app.concepts.normalize import comparison_key
from app.language import detect_language
from app.syllabus.headings import UNIT_LINE, WEEK_SEPARATOR
from app.syllabus.synthetic_codes import COURSE_CODE_MAX_LEN, course_title_slug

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
    rf"^\s*(?:[-•*]\s*)?(?:week|tuần)\s*(\d{{1,2}})(?:\s*\([^)]*\))?{WEEK_SEPARATOR}(.+)$",
    re.IGNORECASE,
)
_EXAM_ONLY_WEEK = re.compile(
    r"^\s*(?:midterm|final|giữa\s+kỳ|cuối\s+kỳ|thi\s+(?:giữa|cuối)\s+kỳ|kiểm\s+tra|exam\b)",
    re.IGNORECASE,
)

# University curriculum course-list patterns:
# - "- CSC10012: Cơ sở lập trình (4 TC, BB)"
# - "CS163" followed by "Cấu trúc dữ liệu" / "COMP1010" followed by "Intro..."
_INLINE_COURSE = re.compile(
    r"^\s*(?:[-•*]\s*|\d+[.)]\s*)?([A-Z]{2,6}\d{3,5}[A-Z]?)\s*[:|\-–]\s*(.+?)\s*$"
)
_BARE_CODE = re.compile(r"^\s*(?:[-•*]\s*|\d+[.)]\s*)?([A-Z]{2,6}\d{3,5}[A-Z]?)\s*$")
_WS_COURSE = re.compile(
    r"^\s*(?:(?P<num>\d+[.)])\s+|[-•*]\s*)?(?P<code>[A-Z]{2,6}\d{3,5}[A-Z]?)\s+(?P<tail>.+?)\s*$"
)
_PREREQ_TAIL_RE = re.compile(
    r"(?:[\s,;]*[-–—]\s*|\s*[,;]\s*|\s*\(\s*|\s+)"
    r"(?:prerequisites?|prereqs?|prior[-\s]*courses?|tiên\s*quyết|học\s*trước|học\s*phần\s*trước)"
    r"\s*[:=]\s*([^|)]+)\)?\s*$",
    re.IGNORECASE,
)
_PAREN_CREDITS_TAIL = re.compile(
    r"\s*\([^)]*?(\d+(?:[.,]\d+)?)\s*(?:TC|tín\s*chỉ|credits?|cr)\b[^)]*\)\s*$",
    re.IGNORECASE,
)
_PAREN_TYPE_TAIL = re.compile(
    r"\s*\(\s*(?:BB|TC|bắt\s*buộc|tự\s*chọn)\s*\)\s*$",
    re.IGNORECASE,
)
_EXPLICIT_CREDITS_TAIL = re.compile(
    r"(?:[\s,;]*[-–—]\s*|\s*[,;]\s*|\s+)"
    r"(\d+(?:[.,]\d+)?)\s*(?:TC|tín\s*chỉ|credits?|cr)\b"
    r"(?:\s*[,/]\s*(?:BB|TC|bắt\s*buộc|tự\s*chọn))?\s*$",
    re.IGNORECASE,
)
_BARE_TRAILING_CREDITS = re.compile(r"\s+(\d{1,2}(?:[.,]\d+)?)\s*$")
_TITLE_TRIM = " -–—:;,"
# Labelled credits ("4 TC") above 20 are a typo; an unlabelled column above 12 is not credits.
_MAX_CREDITS = 20
_MAX_BARE_CREDITS = 12
_SERIES_TITLE_TAIL = re.compile(
    r"(?:giải\s*tích|vi\s*tích\s*phân|vật\s*l[ýí]|h[óo]a\s*học|thể\s*dục|"
    r"tiếng\s*anh|anh\s*văn|toán|tin\s*học|lớp|grade|part|phần|module|level|tập|"
    r"calculus|physics|english|math|programming)\s*$",
    re.IGNORECASE,
)
_CELL_CREDITS_RE = re.compile(
    r"^\(?\s*(\d+(?:[.,]\d+)?)\s*(?:TC|tín\s*chỉ|credits?|cr)?\s*"
    r"(?:,\s*(?:BB|TC|bắt\s*buộc|tự\s*chọn))?\s*\)?$",
    re.IGNORECASE,
)
_PROSE_SENTENCE_RE = re.compile(
    r"\b(?:students?\s+(?:must|should|will|are|need|have|can)|"
    r"must\s+(?:complete|pass|take|submit|attend)|"
    r"is\s+(?:a|an|the|required|recommended|designed)|"
    r"are\s+(?:required|expected|encouraged)|"
    r"prerequisite\s+for|tiên\s+quyết\s+của|"
    r"sinh\s+viên\s+(?:phải|cần|sẽ|được)|học\s+viên\s+(?:phải|cần))\b",
    re.IGNORECASE,
)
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
_SEMESTER_CELL_RE = re.compile(
    r"^(?:semester|sem|hk|học\s*kỳ)\s*[:.]?\s*(\d{1,2})$",
    re.IGNORECASE,
)
_PAGE_MARKER_RE = re.compile(r"^---\s*page\s+(\d+)\s*---$", re.IGNORECASE)
_NOT_COURSE_CODES = frozenset({
    "CLO", "PLO", "ELO", "GDPT", "ISSN", "ISBN", "HTTP", "HTTPS", "PAGE", "PART", "WEEK",
    "UNIT", "YEAR", "TERM", "EXAM", "QUIZ", "LAB", "THPT", "THCS", "GDTX",
})
_NON_COURSE_CODE_RE = re.compile(r"^(?:PLO|CLO|ELO|CK|CS|CR|LO|SO)\d{1,2}$")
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
    r"(?:prerequisites?|prereqs?|prior[-\s]*courses?|tiên\s*quyết|học\s*trước|học\s*phần\s*trước)\s*[:=|]\s*(.+)",
    re.IGNORECASE,
)
_CODE_TOKEN = re.compile(r"\b([A-Z]{2,6}\d{3,5}[A-Z]?)\b")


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

_GUIDANCE_MESSAGES_EN: dict[InputType, str] = {
    "detailed_weekly": (
        "Detected a weekly course syllabus. "
        "Original topics are preserved in the document's weekly structure."
    ),
    "outcomes_or_topics": (
        "Detected an outcomes or topics syllabus without a fixed weekly schedule. "
        "Pathly proposed estimated study weeks (estimated: true) for you to review and confirm."
    ),
    "program_curriculum": (
        "Detected a multi-course program curriculum. "
        "Pathly extracted the course list and prerequisite links to build your program map."
    ),
}


@dataclass(frozen=True)
class ClassificationResult:
    """Result of classifying a syllabus or curriculum into Pathly's 3 input types."""

    input_type: InputType
    confidence: float
    guidance_message: str
    reason: str


def default_guidance_message(input_type: InputType, language: str = "vi") -> str:
    """Return the standard UI guidance string for ``input_type``: English for ``en``, else Vietnamese."""
    if language == "en":
        return _GUIDANCE_MESSAGES_EN[input_type]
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
    return course_title_slug(title)[:COURSE_CODE_MAX_LEN].rstrip("-") or None


def strip_course_metadata(
    tail: str, *, allow_bare_credits: bool = False
) -> tuple[str, float | None, list[str]]:
    """Strip trailing credits and prerequisite clauses from a course title.

    Returns ``(clean_title, credits, prereq_codes)``.
    """
    text = tail.strip()
    credits: float | None = None
    prereqs: list[str] = []

    # Tails come in any order ("(4 TC, BB) - Tiên quyết: X" or "Tiên quyết: X - 3 TC"):
    # strip credit/type tails before prerequisite tails so "- 3 TC" is never swallowed.
    while True:
        before = text
        for pattern in (_PAREN_CREDITS_TAIL, _PAREN_TYPE_TAIL, _EXPLICIT_CREDITS_TAIL):
            if m := pattern.search(text):
                if pattern is not _PAREN_TYPE_TAIL:
                    credits = credits or _credits(m.group(1))
                text = text[: m.start()].strip(_TITLE_TRIM)
        if m := _PREREQ_TAIL_RE.search(text):
            prereqs += [code for code in _prereq_codes(m.group(1)) if code not in prereqs]
            text = text[: m.start()].strip(_TITLE_TRIM)
        if text == before:
            break

    # A bare trailing number is credits only in a numbered list, and never a series number.
    if allow_bare_credits and credits is None and (m := _BARE_TRAILING_CREDITS.search(text)):
        prefix = text[: m.start()].strip()
        value = _credits(m.group(1), _MAX_BARE_CREDITS)
        if value and re.search(r"[^\W\d_]", prefix) and not _SERIES_TITLE_TAIL.search(prefix):
            credits = value
            text = prefix

    return text.strip(_TITLE_TRIM), credits, prereqs


def _credits(raw: str, limit: float = _MAX_CREDITS) -> float | None:
    """``raw`` as a plausible credit count ("4", "3,5"), else None."""
    value = float(raw.replace(",", "."))
    return value if 0 < value <= limit else None


def _prereq_codes(text: str) -> list[str]:
    """Course codes named in a prerequisite clause, in order, without CLO/PLO-style codes."""
    return [code for code in dict.fromkeys(_CODE_TOKEN.findall(text)) if _is_valid_course_code(code)]


_NUMBERED_WORD = re.compile(r"\d+[^\W\d_]")


def _looks_like_prose(value: str) -> bool:
    """True when a whitespace-separated candidate tail reads like prose rather than a course title."""
    s = value.strip()
    first = s.split()[0] if s else ""
    # A title opens with a capital, a mixed-case word ("iOS") or a number fused to letters ("3D").
    mixed_case = first[:1].islower() and first != first.lower()
    if not (first[:1].isupper() or mixed_case or _NUMBERED_WORD.match(first)):
        return True
    if _PREREQ_LINE.match(s) or _PROSE_SENTENCE_RE.search(s):
        return True
    if s.endswith(".") and len(s.split()) > 5:
        return True
    return len(s) > 120


def _scan_table_cells(
    cells: list[str],
) -> tuple[str, str, float | None, int | None, list[str]] | None:
    """Parse a pipe- or tab-delimited course table row into (code, title, credits, semester, prereqs)."""
    if len(cells) < 2:
        return None
    idx = 0
    if re.fullmatch(r"\d+[.)]?", cells[0]):
        idx = 1
        if len(cells) - idx < 2:
            return None
    head = cells[idx]
    rest = cells[idx + 1 :]
    if m := _BARE_CODE.match(head):
        code = m.group(1).upper()
        title_raw = rest[0]
        extra = rest[1:]
    elif m := _INLINE_COURSE.match(head):
        code = m.group(1).upper()
        title_raw = m.group(2)
        extra = rest
    elif m := _WS_COURSE.match(head):
        code = m.group("code").upper()
        if _looks_like_prose(m.group("tail")):
            return None
        title_raw = m.group("tail")
        extra = rest
    else:
        return None
    if not _is_valid_course_code(code):
        return None

    title, credits, prereqs = strip_course_metadata(title_raw)
    semester: int | None = None
    for cell in extra:
        if pm := _PREREQ_LINE.search(cell):
            prereqs += [p for p in _prereq_codes(pm.group(1)) if p not in prereqs]
        elif sm := _SEMESTER_CELL_RE.match(cell):
            sem = int(sm.group(1))
            if 1 <= sem <= 20:
                semester = sem
        elif cm := _CELL_CREDITS_RE.match(cell):
            credits = credits or _credits(cm.group(1))
    if not title or not re.search(r"[^\W\d_]", title):
        return None
    return code, title, credits, semester, prereqs


def _extract_program_internal(
    pages: list[str], *, raw_text: bool = False
) -> tuple[list[dict], list[dict], list[dict]]:
    """Return ``(courses, all_edges, explicit_prereq_edges)`` from curriculum pages.

    ``raw_text`` marks one unsplit pasted text: its "--- page N ---" markers number the
    pages and each course keeps its semester. Real page lists cite their own page index.
    """
    courses_by_code: dict[str, dict] = {}
    grade_hits: dict[tuple[str, int], tuple[str, int]] = {}
    prereq_mentions: list[tuple[str, str]] = []
    deferred_plain: list[dict] = []
    deferred_prereqs: list[tuple[str, str]] = []
    active_tier: int | None = None
    active_semester: int | None = None
    last_code: str | None = None
    last_is_deferred = False
    doc_prefix = _subject_prefix(pages)

    def _entry(
        code: str, title: str, credits: float | None, tier: int, page_no: int, semester: int | None
    ) -> dict:
        entry = {"code": code, "title": title, "credits": credits, "tier": tier, "source_page": page_no}
        if raw_text:
            entry["semester"] = semester
        return entry

    def _record_course(
        code: str,
        title: str,
        credits: float | None,
        page_no: int,
        semester: int | None,
        row_prereqs: list[str],
    ) -> None:
        nonlocal last_code, last_is_deferred
        if existing := courses_by_code.get(code):
            if existing["credits"] is None:
                existing["credits"] = credits
            if raw_text and existing["semester"] is None:
                existing["semester"] = semester
        else:
            courses_by_code[code] = _entry(
                code, title, credits, _infer_tier(code, active_tier), page_no, semester
            )
        prereq_mentions.extend((parent, code) for parent in row_prereqs if parent != code)
        last_code = code
        last_is_deferred = False

    def _record_row(row: tuple[str, str, float | None, int | None, list[str]]) -> None:
        code, title, credits, row_sem, row_prereqs = row
        semester = row_sem if row_sem is not None else active_semester
        _record_course(code, title, credits, current_page, semester, row_prereqs)

    for page_no, content in enumerate(pages, start=1):
        lines = content.splitlines()
        i = 0
        current_page = page_no
        while i < len(lines):
            raw = lines[i].strip()
            if not raw:
                i += 1
                continue
            if raw_text and (pm_page := _PAGE_MARKER_RE.match(raw)):
                parsed_page = int(pm_page.group(1))
                # raw_text always arrives as [raw_text] (len == 1), so markers >= 1 number pasted pages
                # while refusing page 0 or negative values.
                if parsed_page >= 1:
                    current_page = parsed_page
                i += 1
                continue
            if sm_head := _SEMESTER_HEADING_RE.match(raw):
                sem_num = int(sm_head.group(1))
                if 1 <= sem_num <= 20:
                    active_semester = sem_num
                i += 1
                continue
            if (
                raw_text
                and "|" not in raw
                and _SECTION_HEADING_RE.match(raw)
                and not (_INLINE_COURSE.match(raw) or _BARE_CODE.match(raw) or _WS_COURSE.match(raw))
            ):
                active_semester = None
                i += 1
                continue
            for pat, tier in _TIER_HINTS:
                if pat.search(raw) and len(raw) <= 100:
                    active_tier = tier

            # 1. Pipe- or tab-delimited table row:
            # "| 1 | CSC10001 | Nhập môn lập trình | 4 |", "CSC10001\tTên\t4"
            if "|" in raw or "\t" in raw:
                sep_parts = (
                    [c.strip() for c in raw.split("|") if c.strip()]
                    if "|" in raw
                    else [c.strip() for c in re.split(r"\t+", raw) if c.strip()]
                )
                if parsed_table := _scan_table_cells(sep_parts):
                    _record_row(parsed_table)
                    i += 1
                    continue

            # 2. Inline course entry: "- CSC10012: Cơ sở lập trình (4 TC, BB)"
            if m := _INLINE_COURSE.match(raw):
                code = m.group(1).upper()
                if _is_valid_course_code(code):
                    title, credits, row_prereqs = strip_course_metadata(m.group(2))
                    if title and re.search(r"[^\W\d_]", title):
                        _record_course(
                            code, title, credits, current_page, active_semester, row_prereqs
                        )
                    i += 1
                    continue

            # 3. Split-line PDF table row: "COMP1010" followed by "Introduction to Programming"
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
                            credits = credits or _credits(nxt, _MAX_BARE_CREDITS)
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
                        clean_title, extra_cr, row_prereqs = strip_course_metadata(title)
                        _record_course(
                            code,
                            clean_title or title,
                            credits if credits is not None else extra_cr,
                            current_page,
                            active_semester,
                            row_prereqs,
                        )
                    i += 1
                    continue

            # 4. Multi-space columnar row: "CSC10001  Nhập môn lập trình  4"
            if parsed_cols := _scan_table_cells(re.split(r"\s{2,}", raw)):
                _record_row(parsed_cols)
                i += 1
                continue

            # 5. Whitespace-separated course row:
            # "CSC10001 Nhập môn lập trình - 4 tín chỉ", "1. CSC10001 Nhập môn lập trình 4"
            if m := _WS_COURSE.match(raw):
                code = m.group("code").upper()
                tail = m.group("tail")
                has_num = bool(m.group("num"))
                if _is_valid_course_code(code) and not _looks_like_prose(tail):
                    title, credits, row_prereqs = strip_course_metadata(
                        tail, allow_bare_credits=has_num
                    )
                    if title and re.search(r"[^\W\d_]", title) and not _looks_like_prose(title):
                        if has_num or credits is not None or row_prereqs:
                            _record_course(
                                code, title, credits, current_page, active_semester, row_prereqs
                            )
                        else:
                            deferred_plain.append(_entry(
                                code,
                                title,
                                None,
                                _infer_tier(code, active_tier),
                                current_page,
                                active_semester,
                            ))
                            last_code = code
                            last_is_deferred = True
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
                grade_hits.setdefault((prefix, grade), (raw[:120], current_page))

            if last_code and (pm := _PREREQ_LINE.search(raw)):
                pairs = [
                    (parent, last_code)
                    for parent in _prereq_codes(pm.group(1))
                    if parent != last_code
                ]
                if last_is_deferred:
                    deferred_prereqs.extend(pairs)
                else:
                    prereq_mentions.extend(pairs)
            i += 1

    # Admit plain whitespace "CODE Title" rows without credits/table/number layout only
    # when the document contains at least 3 rows of that shape.
    if len(deferred_plain) >= 3:
        for entry in deferred_plain:
            courses_by_code.setdefault(entry["code"], entry)
        prereq_mentions.extend(deferred_prereqs)

    courses = list(courses_by_code.values())
    has_curriculum = bool(CURRICULUM_HEADING.search("\n".join(pages[:2])))
    if not courses and has_curriculum and len(grade_hits) >= 2:
        # Build grade-level courses when extracting K-12 multi-grade curricula without codes.
        tier_map = {10: 1, 11: 2, 12: 3}
        for prefix, grade in sorted(grade_hits):
            title, pg = grade_hits[(prefix, grade)]
            courses.append(_entry(f"{prefix}-{grade}", title, None, tier_map[grade], pg, None))

    known_codes = {c["code"] for c in courses}
    explicit_edges: list[dict] = []
    seen_edges: set[tuple[str, str]] = set()
    for parent, child in prereq_mentions:
        if parent in known_codes and child in known_codes and (parent, child) not in seen_edges:
            seen_edges.add((parent, child))
            explicit_edges.append({
                "parent_course_code": parent,
                "child_course_code": child,
                "origin": "curriculum_seed",
                "reason": f"Curriculum specifies {parent} before {child}.",
            })

    edges = list(explicit_edges)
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
    return courses, edges, explicit_edges


def extract_program_courses(pages: list[str]) -> tuple[list[dict], list[dict]]:
    """Deterministically extract ``(program_courses, program_edges)`` from curriculum pages.

    Every extracted course cites a real ``source_page`` in ``1..len(pages)``.
    """
    courses, edges, _ = _extract_program_internal(pages)
    return courses, edges


def extract_explicit_program_edges(pages: list[str]) -> list[dict]:
    """Return prerequisite edges explicitly stated in curriculum pages (origin ``curriculum_seed``)."""
    _, _, explicit_edges = _extract_program_internal(pages)
    return explicit_edges


def extract_program_curriculum_fallback(raw_text: str) -> tuple[list[dict], list[dict]]:
    """Canonical curriculum extractor from raw text (supports markers, semesters, and arrows)."""
    import hashlib

    text = raw_text or ""
    courses, edges, _ = _extract_program_internal([text], raw_text=True)
    if courses:
        return courses, edges

    # Support arrow chains e.g. "Toán 10 -> Toán 11 -> Toán 12" when no coded rows exist.
    arrow_courses: list[dict] = []
    arrow_edges: list[dict] = []
    arrow_codes: dict[str, str] = {}
    for line in (ln.strip() for ln in text.splitlines() if ln.strip()):
        if "->" not in line and "→" not in line:
            continue
        parts = [p.strip() for p in re.split(r"->|→", line) if p.strip()]
        codes: list[str] = []
        for part in parts:
            key = comparison_key(part) or " ".join(part.casefold().split())
            if key not in arrow_codes:
                tokens = key.split()
                code = "".join(tokens).upper()
                is_single_or_numbered = len(tokens) == 1 or (
                    len(tokens) == 2 and tokens[0].isalpha() and tokens[1].isdigit()
                )
                if len(code) > 16 or not is_single_or_numbered:
                    digest = hashlib.sha1(key.encode()).hexdigest()[:6].upper()
                    code = code[:10] + digest
                arrow_codes[key] = code
                arrow_courses.append(
                    {
                        "code": code,
                        "title": part,
                        "credits": None,
                        "tier": 1,
                        "source_page": 1,
                        "synthetic": True,
                    }
                )
            codes.append(arrow_codes[key])
        for idx in range(len(parts) - 1):
            if codes[idx] == codes[idx + 1]:
                continue
            arrow_edges.append(
                {
                    "parent_course_code": codes[idx],
                    "child_course_code": codes[idx + 1],
                    "origin": "curriculum_seed",
                    "reason": f"{parts[idx]} leads directly to {parts[idx + 1]} in curriculum.",
                }
            )
    return arrow_courses, arrow_edges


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
    unit_hits = sum(1 for page in pages for line in page.splitlines() if UNIT_LINE.match(line))
    explicit_parsed_weeks = sum(
        1 for w in (parsed_weeks or ()) if isinstance(w, dict) and w.get("estimated") is not True
    )
    all_estimated = bool(parsed_weeks) and all(
        isinstance(w, dict) and w.get("estimated") is True for w in (parsed_weeks or ())
    )

    doc_lang = detect_language(joined)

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
            guidance_message=default_guidance_message("program_curriculum", language=doc_lang),
            reason=f"Detected curriculum framework structure with {len(courses)} course entries.",
        )

    # 2. Detailed weekly: explicit weekly schedule rows or non-estimated parsed weeks.
    if (weekly_lines >= 2 or explicit_parsed_weeks >= 2) and not all_estimated:
        conf = 0.95 if weekly_lines >= 4 or explicit_parsed_weeks >= 4 else 0.88
        return ClassificationResult(
            input_type="detailed_weekly",
            confidence=conf,
            guidance_message=default_guidance_message("detailed_weekly", language=doc_lang),
            reason=f"Detected {max(weekly_lines, explicit_parsed_weeks)} explicit weekly schedule entries.",
        )

    # 3. Outcomes or topics: CLOs, chapters, lectures, bullets, or GDPT unit distribution.
    conf = 0.91 if (unit_hits >= 2 or has_gdpt_pacing) else 0.82
    return ClassificationResult(
        input_type="outcomes_or_topics",
        confidence=conf,
        guidance_message=default_guidance_message("outcomes_or_topics", language=doc_lang),
        reason=(
            "Detected GDPT unit pacing without fixed weekly rows."
            if has_gdpt_pacing
            else "Detected outcomes, chapters, or topic units without fixed per-week schedule."
        ),
    )
