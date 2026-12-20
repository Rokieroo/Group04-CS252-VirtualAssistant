"""3-type syllabus classification and multi-course curriculum extraction (#328).

Pure domain logic (ADR 003): no FastAPI or Starlette dependencies.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from itertools import pairwise
from typing import Literal

from app.language import detect_language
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
    r"^\s*(?:[-•*]\s*)?(?:week|tuần)\s*(\d{1,2})(?:\s*\([^)]*\))?\s*[:|.\-–]\s*(.+)$",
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
    r"^\s*(?:[-•*]\s*|\d+[.)]\s*)?([A-Z]{2,6}\d{3,5}[A-Z]?)\s*[:|\-–]\s*(.+?)\s*$"
)
_BARE_CODE = re.compile(r"^\s*(?:[-•*]\s*|\d+[.)]\s*)?([A-Z]{2,6}\d{3,5}[A-Z]?)\s*$")
_WS_COURSE = re.compile(
    r"^\s*(?:(?P<num>\d+[.)])\s+|[-•*]\s*)?(?P<code>[A-Z]{2,6}\d{3,5}[A-Z]?)\s+(?P<tail>.+?)\s*$"
)
_COURSE_CREDITS = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:TC|tín\s*chỉ|credits?|cr)\b",
    re.IGNORECASE,
)
_PAREN_META = re.compile(r"\s*\([^)]*(?:TC|tín\s*chỉ|credits?|BB|TC\b)[^)]*\)\s*$", re.IGNORECASE)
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
    r"(?:prerequisite|prior[-\s]*course|tiên\s*quyết|học\s*trước|học\s*phần\s*trước)\s*[:|]\s*(.+)",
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
    """Return the standard UI guidance string for ``input_type`` in ``language`` (vi/en)."""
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

    for _ in range(4):
        changed = False
        if m := _PREREQ_TAIL_RE.search(text):
            for tok in _CODE_TOKEN.findall(m.group(1)):
                code = tok.upper()
                if _is_valid_course_code(code) and code not in prereqs:
                    prereqs.append(code)
            text = text[: m.start()].strip(" -–—:;,")
            changed = True
        if m := _PAREN_CREDITS_TAIL.search(text):
            val = float(m.group(1).replace(",", "."))
            if credits is None and 0 < val <= 20:
                credits = val
            text = text[: m.start()].strip(" -–—:;,")
            changed = True
        if m := _PAREN_TYPE_TAIL.search(text):
            text = text[: m.start()].strip(" -–—:;,")
            changed = True
        if m := _EXPLICIT_CREDITS_TAIL.search(text):
            val = float(m.group(1).replace(",", "."))
            if credits is None and 0 < val <= 20:
                credits = val
            text = text[: m.start()].strip(" -–—:;,")
            changed = True
        if not changed:
            break

    if allow_bare_credits and credits is None and (m := _BARE_TRAILING_CREDITS.search(text)):
        val = float(m.group(1).replace(",", "."))
        prefix = text[: m.start()].strip()
        if (
            prefix
            and 0 < val <= 12
            and re.search(r"[^\W\d_]", prefix)
            and not _SERIES_TITLE_TAIL.search(prefix)
        ):
            credits = val
            text = prefix.strip(" -–—:;,")

    return text.strip(" -–—:;,"), credits, prereqs


def _looks_like_prose(value: str) -> bool:
    """True when a whitespace-separated candidate tail reads like prose rather than a course title."""
    s = value.strip()
    if not s or not s[0].isalpha() or s[0].islower():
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
            for tok in _CODE_TOKEN.findall(pm.group(1)):
                p = tok.upper()
                if _is_valid_course_code(p) and p != code and p not in prereqs:
                    prereqs.append(p)
        elif sm := _SEMESTER_CELL_RE.match(cell):
            sem = int(sm.group(1))
            if 1 <= sem <= 20:
                semester = sem
        elif cm := _CELL_CREDITS_RE.match(cell):
            val = float(cm.group(1).replace(",", "."))
            if credits is None and 0 < val <= 20:
                credits = val
    if not title or not re.search(r"[^\W\d_]", title):
        return None
    return code, title, credits, semester, prereqs


def _extract_program_internal(
    pages: list[str], *, include_semester: bool = False
) -> tuple[list[dict], list[dict], list[dict]]:
    """Return ``(courses, all_edges, explicit_prereq_edges)`` from curriculum pages."""
    courses_by_code: dict[str, dict] = {}
    grade_hits: dict[tuple[str, int], tuple[str, int]] = {}
    prereq_mentions: list[tuple[str, str]] = []
    deferred_plain: list[tuple[str, str, int, int | None, int | None]] = []
    active_tier: int | None = None
    active_semester: int | None = None
    last_code: str | None = None
    doc_prefix = _subject_prefix(pages)

    def _record_course(
        code: str,
        title: str,
        credits: float | None,
        page_no: int,
        semester: int | None,
        row_prereqs: list[str],
    ) -> None:
        nonlocal last_code
        if code in courses_by_code:
            existing = courses_by_code[code]
            if existing["credits"] is None and credits is not None:
                existing["credits"] = credits
            if include_semester and existing.get("semester") is None and semester is not None:
                existing["semester"] = semester
        else:
            entry: dict = {
                "code": code,
                "title": title,
                "credits": credits,
                "tier": _infer_tier(code, active_tier),
                "source_page": page_no,
            }
            if include_semester:
                entry["semester"] = semester
            courses_by_code[code] = entry
        for parent in row_prereqs:
            if parent != code:
                prereq_mentions.append((parent, code))
        last_code = code

    for page_no, content in enumerate(pages, start=1):
        lines = content.splitlines()
        i = 0
        current_page = page_no
        while i < len(lines):
            raw = lines[i].strip()
            if not raw:
                i += 1
                continue
            if pm_page := _PAGE_MARKER_RE.match(raw):
                current_page = int(pm_page.group(1))
                i += 1
                continue
            if sm_head := _SEMESTER_HEADING_RE.match(raw):
                sem_num = int(sm_head.group(1))
                if 1 <= sem_num <= 20:
                    active_semester = sem_num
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
                parsed_table = _scan_table_cells(sep_parts)
                if parsed_table is not None:
                    code, title, credits, row_sem, row_prereqs = parsed_table
                    _record_course(
                        code,
                        title,
                        credits,
                        current_page,
                        row_sem if row_sem is not None else active_semester,
                        row_prereqs,
                    )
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
            multi_cols = re.split(r"\s{2,}", raw)
            if len(multi_cols) >= 2:
                parsed_cols = _scan_table_cells(multi_cols)
                if parsed_cols is not None:
                    code, title, credits, row_sem, row_prereqs = parsed_cols
                    _record_course(
                        code,
                        title,
                        credits,
                        current_page,
                        row_sem if row_sem is not None else active_semester,
                        row_prereqs,
                    )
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
                            deferred_plain.append(
                                (code, title, current_page, active_tier, active_semester)
                            )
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
                for token in _CODE_TOKEN.findall(pm.group(1)):
                    parent = token.upper()
                    if parent != last_code and _is_valid_course_code(parent):
                        prereq_mentions.append((parent, last_code))
            i += 1

    # Admit plain whitespace "CODE Title" rows without credits/table/number layout only
    # when the document contains at least 3 rows of that shape.
    if len(deferred_plain) >= 3:
        for code, title, pg, tier_hint, sem in deferred_plain:
            if code not in courses_by_code:
                entry = {
                    "code": code,
                    "title": title,
                    "credits": None,
                    "tier": _infer_tier(code, tier_hint),
                    "source_page": pg,
                }
                if include_semester:
                    entry["semester"] = sem
                courses_by_code[code] = entry

    courses = list(courses_by_code.values())
    has_curriculum = bool(CURRICULUM_HEADING.search("\n".join(pages[:2])))
    if not courses and has_curriculum and len(grade_hits) >= 2:
        # Build grade-level courses when extracting K-12 multi-grade curricula without codes.
        tier_map = {10: 1, 11: 2, 12: 3}
        for prefix, grade in sorted(grade_hits):
            title, pg = grade_hits[(prefix, grade)]
            entry = {
                "code": f"{prefix}-{grade}",
                "title": title,
                "credits": None,
                "tier": tier_map[grade],
                "source_page": pg,
            }
            if include_semester:
                entry["semester"] = None
            courses.append(entry)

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
    courses, edges, _ = _extract_program_internal(pages, include_semester=False)
    return courses, edges


def extract_explicit_program_edges(pages: list[str]) -> list[dict]:
    """Return prerequisite edges explicitly stated in curriculum pages (origin ``curriculum_seed``)."""
    _, _, explicit_edges = _extract_program_internal(pages, include_semester=False)
    return explicit_edges


def extract_program_curriculum_fallback(raw_text: str) -> tuple[list[dict], list[dict]]:
    """Extract curriculum courses (with semester/credits) and explicit edges from raw text."""
    courses, edges, _ = _extract_program_internal([raw_text or ""], include_semester=True)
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

    doc_lang = "en" if detect_language(joined) == "en" else "vi"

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
