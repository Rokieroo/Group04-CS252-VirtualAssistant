"""Deterministic offline line and table extractors for syllabus pages."""

from __future__ import annotations

import itertools
import re
from collections.abc import Sequence

from app.syllabus.anchors import SYLLABUS_HEADING, dated_rows, point_rows, point_scale
from app.syllabus.headings import ASSESSMENT_HINT, WEEK_SEPARATOR
from app.syllabus.preview_models import (
    _DATE,
    _LEADING_BULLET,
    _UNIT_LINE,
    _WEEK,
    Warning,
    _key,
)
from app.syllabus.schema import MAX_WEEK

# "Tuần 1 (07/09/2026 – 13/09/2026): ..." puts the week's dates between number and topic.
_WEEK_DATES = r"(?:\s*\([^)]*\))?"
_WEEK_LINE = re.compile(
    rf"^\s*{_LEADING_BULLET}(?:week|tuần)\s*(\d{{1,2}}){_WEEK_DATES}{WEEK_SEPARATOR}(.+)$",
    re.IGNORECASE,
)
_LONE_WEEK_LINE = re.compile(
    rf"^\s*{_LEADING_BULLET}(?:week|tuần)\s*(\d{{1,2}}){_WEEK_DATES}\s*[:|.\-–]?\s*$",
    re.IGNORECASE,
)
# Any leading symbol is a bullet: PDF text keeps Wingdings glyphs such as U+F02D.
# "LO1" (learning outcome) is upper case only, so the Vietnamese word "lo" is not a code.
_OUTCOME_CODE = r"((?:(?i:CLO|CK)|CO|LO)\s*\d+(?:\.\d+)*|G\d+(?:\.\d+)+)"
_CLO_LINE = re.compile(rf"^[^\w]*{_OUTCOME_CODE}\s*[:|.\-–]\s*(.+)$")
_LONE_CLO_LINE = re.compile(rf"^[^\w]*{_OUTCOME_CODE}\s*[:|.\-–]?\s*$")
# Units that hold lessons, whose numbers may start again in each.
_CHAPTER_KINDS = {"chương", "chapter", "chủ đề", "chuyên đề", "phần", "module"}
_CONTENT_HEADING = re.compile(
    r"^\W*(?:course\s+(?:content|outline)|nội\s+dung\s+(?:môn\s+học|học\s+phần|chi\s+tiết))\W*$",
    re.IGNORECASE,
)
_GOALS_HEADING = re.compile(
    r"^\s*(?:[^\w\s]\s*)?(?:(?:\d+[.)]\s*)?course\s+(?:goals|objectives))\s*:?\s*$",
    re.IGNORECASE,
)
_GOALS_STOP = re.compile(
    r"^\s*(?:format|prerequisites?|meet\s+the\s+team|grading|assessment|textbooks?|"
    r"resources?|schedule|«\s*previous)\b",
    re.IGNORECASE,
)
_CHAPTER_HEADER = re.compile(r"^\s*chapters?\s*$", re.IGNORECASE)
_BULLET = re.compile(r"^[^\w\s]\s+(.+)$")
_BULLET_MARK = re.compile(r"^[^\w\s]\s+")
_SECTION_MARK = re.compile(r"^\s*[❖■◆]")
_TITLE_TAIL = re.compile(r"\s*(?:\.{3,}|…{2,}).*$|\s+(?:CLO|CK|CS|CR)\s*\d.*$", re.IGNORECASE)
_TABLE_WEIGHT = re.compile(r"^\d{1,2}\s+(\D{2,60}?)\s+(\d+(?:[.,]\d+)?)\s*%")
_LONE_WEIGHT = re.compile(r"^(\d+(?:[.,]\d+)?)\s*%$")
# "Labs 30%": a short assessment name and its weight with no colon between them.
_BARE_WEIGHT = re.compile(
    rf"^\s*{_LEADING_BULLET}([^\d%|:]{{2,40}}?)\s+(\d+(?:[.,]\d+)?)\s*%\s*$"
)
# Table-shaped syllabi (#291), as PDF text joins their cells with " | ":
# "Mã học phần (Course code) | MI1122": a label, an optional gloss, then the value.
_LABEL_END = r"(?:\s*\([^)]*\))?\s*[:：|]\s*"
# "Số tín chỉ: 3" / "Khối lượng: 3 tín chỉ": the credits label and its value.
_CREDITS_LABEL = (
    r"(?:(?:(?:number of )?credits|tín chỉ|số tín chỉ)"
    + _LABEL_END
    + r"(\d+(?:[.,]\d+)?)|(?:khối lượng|workload)"
    + _LABEL_END
    + r"(\d+(?:[.,]\d+)?)\s*(?:tín chỉ|credits?))"
)
# A CLO row's other columns: linked PLOs and the I/R/M contribution level.
_CLO_NOISE = re.compile(
    r"^(?:(?:P?LO\s*\d+(?:\.\d+)*|[IRMTU])(?:\s*[,;/]\s*(?:P?LO\s*\d+(?:\.\d+)*|[IRMTU]))*[,;]?)$",
    re.IGNORECASE,
)
# A grading table names "Weight (%)" in a header cell and puts bare numbers in its rows.
_WEIGHT_CELL = re.compile(r"weight|tỉ trọng|trọng số", re.IGNORECASE)
_WEIGHT_VALUE = re.compile(r"(\d{1,3}(?:[.,]\d+)?)\s*%?")
_ROW_NUMBER = re.compile(r"^(?:no\.?|stt|tt|số\s*tt|#)$", re.IGNORECASE)
_NUMBERED_HEADING = re.compile(r"^\d+(?:\.\d+)*\.?\s+\D")
# "ID | Topic" numbers the teaching plan's weeks 1..11 (FIT@HCMUS CSC10014, #556).
_SCHEDULE_WEEK_COL = re.compile(r"^(?:week|tuần|buổi|session|id)$", re.IGNORECASE)
_SCHEDULE_TOPIC_COL = re.compile(
    r"topic|content|subject|module|nội\s+dung|chủ\s+đề|bài\s+học",
    re.IGNORECASE,
)
_SCHEDULE_WEEK_CELL = re.compile(
    r"^(?:(?:week|tuần|buổi|session)\s*)?(\d{1,2})(?:\s*[-–—]\s*\d{1,2})?$",
    re.IGNORECASE,
)
_LONE_DUE = re.compile(
    r"^(?:due\s+)?(?:(?:week|tuần)\s*(\d{1,2})|(\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4}))\.?$",
    re.IGNORECASE,
)
_LONE_COURSE_LABELS = {
    "code": re.compile(
        r"^(?:course code|course id|mã (?:môn|học phần|ngành))(?:\s*\([^)]*\))?\s*[:：]?$",
        re.IGNORECASE,
    ),
    "title": re.compile(
        r"^(?:course title|course|tên (?:môn|học phần|ngành)|môn(?:\s+học)?)(?:\s*\([^)]*\))?\s*[:：]?$",
        re.IGNORECASE,
    ),
    "credits": re.compile(
        r"^(?:(?:number of )?credits|tín chỉ|số tín chỉ|khối lượng|workload)(?:\s*\([^)]*\))?\s*[:：]?$",
        re.IGNORECASE,
    ),
    "term_start": re.compile(
        r"^(?:term start|ngày bắt đầu)(?:\s*\([^)]*\))?\s*[:：]?$",
        re.IGNORECASE,
    ),
    "term_end": re.compile(
        r"^(?:term end|ngày kết thúc)(?:\s*\([^)]*\))?\s*[:：]?$",
        re.IGNORECASE,
    ),
}
# "1.1. Tên học phần: Tin 1": forms number their labels, and print several on one line
# ("2. Mã học phần: 8203307 3. Khối lượng: 2").
_SECTION_NUMBER = re.compile(r"^\d+(?:\.\d+)*\.?\s+(?=\D)")
_NEXT_LABEL = re.compile(
    r"\s+(?=(?:\d+\.)+\d*\s+(?:mã|tên|số tín chỉ|khối lượng|trình độ|loại)\b[^:]*:)",
    re.IGNORECASE,
)
# A value ends at the next table cell ("CS163 | Credits: 4") or at an unnumbered "Course ID:".
_VALUE_END = re.compile(r"\||\scourse id\s*:", re.IGNORECASE)
# A document titled "ĐỀ CƯƠNG HỌC PHẦN" or "Syllabus" names its course on the next line.
_BARE_SYLLABUS_HEADING = re.compile(
    r"\W*(?:(?:course\s+)?syllabus|đề\s+cương(?:\s+chi\s+tiết)?(?:\s+(?:môn\s+học|học\s+phần))?)\W*",
    re.IGNORECASE,
)
_CODED_TITLE = re.compile(r"([A-Z]{2,6}[- ]?\d{3,5}[A-Z]?)\s*[:–—-]\s*(.+)")
# Letterhead, terms, people and section headings; "Khoa học dữ liệu" is a subject, not a faculty.
_NOT_A_TITLE = re.compile(
    # A symbol, a number (not "3D Graphics"), or a numbered heading: "1.2. …", "II. …", "A) …".
    r"\W|\d(?!D\b)|(?:[IVX]+|[A-Z])[.)]\s|.*[:|@]"
    r"|.*\b(?:ph\.?d|dr|prof|department|(?:fall|spring|summer|winter)\s+\d{4})\b"
    r"|(?:cộng h[òo][àa]|độc lập|bộ giáo dục|trường|khoa(?!\s+học\b)|bộ môn"
    r"|đại học|học kỳ|năm học|thông tin chung|mô tả|mục tiêu|mục lục|gs|pgs|ts|ths"
    r"|university|college|faculty|school|fall|spring|summer|winter|semester|term"
    r"|instructor|about this|course|overview|general information|table of contents|introduction$)\b",
    re.IGNORECASE,
)


def _kind(title: str) -> str:
    for words, kind in (
        (r"midterm|giữa kỳ", "midterm"),
        (r"final|cuối kỳ", "final"),
        (r"project|đồ án", "project"),
        (r"quiz", "quiz"),
        (r"homework|assignment|bài tập", "homework"),
    ):
        if re.search(words, title, re.IGNORECASE):
            return kind
    return "other"


def _assessment(title: str, weight: str, tail: str, page: int) -> dict:
    # Prefer an explicit due week/date after the weight ("30% (week 6)" or "30%, 2026-10-15");
    # fall back to one inside the name ("Kiểm tra giữa kỳ (tuần 6): 30%").
    due_week = _WEEK.search(tail)
    due_date = _DATE.search(tail)
    if not due_week and not due_date:
        due_week = _WEEK.search(title)
        due_date = _DATE.search(title)
    due = (
        f"week {int(due_week.group(1))}"
        if due_week
        else (due_date.group() if due_date else None)
    )
    return {
        "title": title.strip(),
        "kind": _kind(title),
        "weight": float(weight.replace(",", ".")),
        "due": due,
        "source_page": page,
    }


def _grading_rows(pages: list[str]) -> list[tuple[int, str, str, str]]:
    """(page, title, weight, rest) for each row of the grading tables in ``pages`` (#291).

    A table starts at a header with a weight column ("No. | Assessment | Weight (%)") and
    reads that column, and the title column the header names, in each row ("1. Midterm |
    Week 9 | 30"). It ends at a numbered heading or once its weights reach 100%, and it
    may continue onto the next page. Without a table, rows graded in points are read.
    """
    rows, column, title_at, total = [], None, 0, 0.0
    for page, content in enumerate(pages, 1):
        for line in content.splitlines():
            cells = [cell.strip() for cell in line.split("|")]
            header = next(
                (i for i, cell in enumerate(cells) if _WEIGHT_CELL.search(cell)), None
            )
            if len(cells) > 1 and header is not None:
                column, total = header, 0.0
                # The first named column before the weights (or after if weight comes first),
                # past any "No." / "STT" column.
                candidate_indices = [*range(header), *range(header + 1, len(cells))]
                title_at = next(
                    (
                        i
                        for i in candidate_indices
                        if re.search(r"[^\W\d_]{3,}", cells[i])
                        and not _ROW_NUMBER.match(cells[i])
                    ),
                    1 if header == 0 else 0,
                )
            elif len(cells) == 1 and _NUMBERED_HEADING.match(line.strip()):
                column = None
            elif (
                column is not None
                and len(cells) > max(column, title_at)
                and (weight_match := _WEIGHT_VALUE.fullmatch(cells[column]))
            ):
                title, weight = re.sub(r"^\d+[.)]\s*", "", cells[title_at]), weight_match.group(1)
                if re.search(r"[^\W\d_]", title) and float(weight.replace(",", ".")) <= 100:
                    rest = " | ".join(
                        c for i, c in enumerate(cells) if i not in {title_at, column}
                    )
                    rows.append((page, title, weight, rest))
                    total += float(weight.replace(",", "."))
                    if total >= 100 - 1e-6:  # a grading table adds up to 100%
                        column = None
    return rows or _point_weights(pages)


def _point_weights(pages: list[str]) -> list[tuple[int, str, str, str]]:
    """Rows graded in points, as percentages, when the points add up to 10 or 100."""
    rows = point_rows(pages)
    scale = point_scale(rows)
    if scale is None:
        return []
    return [(page, title, f"{points * scale:g}", "") for page, title, points in rows]


# A schedule table the text layer left without cell marks: "Tuần Nội dung giảng dạy …"
# heads it and each row starts with its week number, counting up from 1 (VNU INT2203, #556).
_PLAIN_SCHEDULE_HEADER = re.compile(
    r"^\s*(?:tuần|week)\s+(?:nội\s+dung|content|topics?)\b", re.IGNORECASE
)
_PLAIN_SCHEDULE_ROW = re.compile(r"^\s*(\d{1,2})(?:\s+\S.*)?$")  # "1" or "8 Thi giữa kì"


def _plain_schedule_weeks(pages: list[str]) -> dict[int, set[int]]:
    """Week numbers by page of a schedule table without cell marks."""
    weeks: dict[int, set[int]] = {}
    expected: int | None = None
    for page, content in enumerate(pages, 1):
        for line in content.splitlines():
            if _PLAIN_SCHEDULE_HEADER.match(line):
                if expected is None:
                    expected = 1
            elif expected is not None and (_GOALS_STOP.match(line) or _SECTION_MARK.match(line)):
                expected = None
            elif (
                expected is not None
                and expected <= MAX_WEEK
                and (match := _PLAIN_SCHEDULE_ROW.match(line))
                and int(match.group(1)) == expected
            ):
                weeks.setdefault(page, set()).add(expected)
                expected += 1
    return weeks


def _schedule_table_weeks(pages: list[str]) -> list[dict]:
    """Extract numbered weekly schedule rows from pipe-delimited tables."""
    weeks: list[dict] = []
    week_col: int | None = None
    topic_col: int | None = None
    for page, content in enumerate(pages, 1):
        for line in content.splitlines():
            cells = [cell.strip() for cell in line.split("|")]
            if len(cells) > 1 and not any(_WEIGHT_CELL.search(cell) for cell in cells):
                w_idx = next(
                    (i for i, cell in enumerate(cells) if _SCHEDULE_WEEK_COL.match(cell)), None
                )
                t_idx = next(
                    (
                        i
                        for i, cell in enumerate(cells)
                        if i != w_idx and _SCHEDULE_TOPIC_COL.search(cell)
                    ),
                    None,
                )
                if w_idx is not None and t_idx is not None:
                    week_col, topic_col = w_idx, t_idx
                    continue
            if week_col is not None and any(_WEIGHT_CELL.search(cell) for cell in cells):
                week_col = topic_col = None
                continue
            if len(cells) == 1 and _NUMBERED_HEADING.match(line.strip()):
                week_col = topic_col = None
                continue
            if (
                week_col is not None
                and topic_col is not None
                and len(cells) > max(week_col, topic_col)
            ):
                w_match = _SCHEDULE_WEEK_CELL.fullmatch(cells[week_col])
                topic = cells[topic_col].strip()
                if w_match and re.search(r"[^\W\d_]{3,}", topic):
                    week_num = int(w_match.group(1))
                    if 1 <= week_num <= MAX_WEEK:
                        weeks.append({"week": week_num, "topics": [topic], "source_page": page})
    return weeks


def _chapter_table_topics(pages: list[str]) -> list[tuple[str, int]]:
    """Extract chapter titles from vertical pipe-separated tables (e.g., MIT 15.075J)."""
    rows: list[tuple[str, int]] = []
    in_table = False
    for page, content in enumerate(pages, 1):
        lines = [ln.strip() for ln in content.splitlines()]
        i = 0
        while i < len(lines):
            cur = lines[i]
            if _CHAPTER_HEADER.match(cur):
                in_table = True
                i += 1
                continue
            # The table ends at the next section ("Resources", "Grading"), so that section's
            # numbered rows are not read as chapters; it may still continue across pages.
            if in_table and (_GOALS_STOP.match(cur) or _SECTION_MARK.match(cur)):
                in_table = False
            if in_table and re.fullmatch(r"\d{1,2}", cur):
                j = i + 1
                while j < len(lines) and (not lines[j] or lines[j] == "|"):
                    j += 1
                if j < len(lines):
                    cand = lines[j]
                    if re.search(r"[^\W\d_]{3,}", cand) and not re.match(
                        r"^(?:Exam\s+\d|TITLES?|TOPICS?)\b", cand, re.IGNORECASE
                    ):
                        rows.append((cand, page))
                        i = j + 1
                        continue
            i += 1
    return rows


def _goals_topics(pages: list[str]) -> list[tuple[str, int]]:
    """Fallback for MIT OCW-style syllabi listing concise topics under Course Goals.

    The list is either plain lines (one topic each) or bullets, as in cleaned exports that nest
    "+ topic" under "- Course Goals:". In a bulleted list only bullets start topics: plain lines
    before the first bullet are introduction, and plain lines after one continue that bullet.
    """
    rows: list[tuple[str, int]] = []
    section: list[list] = []  # [text, page] per topic in the current goals section
    bulleted = False
    in_goals = False

    def close() -> None:
        nonlocal section, bulleted
        rows.extend((" ".join(t.split()), pg) for t, pg in section)
        section, bulleted = [], False

    for page, content in enumerate(pages, 1):
        for raw in content.splitlines():
            text = raw.strip()
            if not text:
                continue
            if _GOALS_HEADING.match(text):
                close()
                in_goals = True
                continue
            if not in_goals:
                continue
            mark = _BULLET_MARK.match(text)
            body = text[mark.end() :] if mark else text
            # A peer heading ends the list; a bulleted one ("- Format:") must read as a heading,
            # so a goal bullet such as "+ Assessment methods" is still a topic.
            peer = _GOALS_STOP.match(text) or (
                mark and body.endswith(":") and _GOALS_STOP.match(body)
            )
            if peer or _NUMBERED_HEADING.match(text) or _SECTION_MARK.match(text):
                close()
                in_goals = False
                continue
            if (
                text.endswith((":", "."))
                or len(text) > 90
                or not re.search(r"[^\W\d_]{3,}", text)
            ):
                continue
            topic = body.split("|")[0].strip()
            if mark:
                if not bulleted:
                    section, bulleted = [], True  # plain lines so far were the introduction
                section.append([topic, page])
            elif bulleted:
                section[-1][0] += " " + topic  # a wrapped bullet's continuation
            else:
                section.append([topic, page])
    close()
    return rows


def _extract_unit_entries(
    pages: list[str],
) -> tuple[dict[str, dict[str, tuple[str, int, str]]], list[tuple[str, int]]]:
    """Scan unit headings and bulleted topics, tagging lessons with their active chapter."""
    units: dict[str, dict[str, tuple[str, int, str]]] = {}
    bullets: list[tuple[str, int]] = []
    in_content = False
    chapter = ""
    for page, content in enumerate(pages, 1):
        for line in content.splitlines():
            text = line.strip()
            if match := _UNIT_LINE.match(text):
                # Only the first filled table cell: the next column holds teaching notes (#291).
                cell = next((c for c in match.group(3).split("|") if c.strip()), "")
                title = _TITLE_TAIL.sub("", cell).strip()
                kind = " ".join(match.group(1).casefold().split())
                number = match.group(2).upper()
                if kind in _CHAPTER_KINDS:
                    chapter = number
                # Lessons restart in each chapter ("Bài 1" again in Chương 2): key them by chapter.
                key = f"{chapter}.{number}" if kind == "bài" else number
                if title:  # the first mention (often the table of contents) names the unit
                    units.setdefault(kind, {}).setdefault(key, (title, page, chapter))
            if _CONTENT_HEADING.match(text):
                in_content = True
            elif _SECTION_MARK.match(text):
                in_content = False
            elif in_content and (match := _BULLET.match(text)):
                # A wrapped bullet's later lines are skipped; its first line names the topic.
                bullets.append((match.group(1).split("|")[0].strip(), page))
    return units, bullets


def _chapter_lesson_scopes(pages: list[str]) -> dict[tuple[int, str], list[str]]:
    """Map ``(source_page, normalized_title)`` to distinct chapter IDs containing that lesson."""
    units, _ = _extract_unit_entries(pages)
    scopes: dict[tuple[int, str], list[str]] = {}
    for title, page, chapter in units.get("bài", {}).values():
        if not chapter:
            continue
        chapters = scopes.setdefault((page, _key(title)), [])
        if chapter not in chapters:
            chapters.append(chapter)
    return scopes


def _estimated_weeks(pages: list[str]) -> list[dict]:
    """One estimated week per unit heading, chapter table row, or bullet, in teaching order.

    The week numbers are not on the page, so every row is marked estimated for review.
    Units win over bullets; of several unit kinds, the one with most units is the plan.
    """
    units, bullets = _extract_unit_entries(pages)
    plan = max(units.values(), key=len, default={})
    if len(plan) >= 2:
        rows = [(title, page) for title, page, _ in plan.values()]
    elif len(bullets) >= 2:
        rows = bullets
    else:
        chapter_rows = _chapter_table_topics(pages)
        rows = chapter_rows if len(chapter_rows) >= 2 else _goals_topics(pages)
    if len(rows) < 2:
        return _dated_weeks(pages)
    return [
        {"week": week, "topics": [title], "source_page": page, "estimated": True}
        for week, (title, page) in enumerate(rows[:MAX_WEEK], 1)
    ]


def _dated_weeks(pages: list[str]) -> list[dict]:
    """The rows of a schedule that writes class dates, grouped by weeks since the first one."""
    rows = dated_rows(pages)
    weeks: dict[int, dict] = {}
    for day, title, page in rows:
        number = (day - rows[0][0]).days // 7 + 1
        if 1 <= number <= MAX_WEEK:
            week = {"week": number, "topics": [], "source_page": page, "estimated": True}
            weeks.setdefault(number, week)["topics"].append(title)
    return [weeks[number] for number in sorted(weeks)]


def _is_structural_line(line: str) -> bool:
    return bool(
        _NUMBERED_HEADING.match(line)
        or _SECTION_MARK.match(line)
        or _CLO_LINE.match(line)
        or _LONE_CLO_LINE.match(line)
        or _WEEK_LINE.match(line)
        or _LONE_WEEK_LINE.match(line)
        or _LONE_WEIGHT.match(line)
        or any(pattern.fullmatch(line) for pattern in _LONE_COURSE_LABELS.values())
    )


def _weight_value(raw: str) -> float | None:
    """A printed weight ("30", "-10", "− 5", "12,5") as a number, else None."""
    try:
        return float(raw.replace("−", "-").replace(" ", "").replace(",", "."))
    except ValueError:
        return None


def _valid_weight(raw: str) -> bool:
    value = _weight_value(raw)
    return value is not None and 0 <= value <= 100


# source_drop_warnings re-reads the rows the parser drops: any week number, signed weights.
_SIGNED_NUMBER = r"[−-]?\s*\d+(?:[.,]\d+)?"
_ANY_WEEK_LINE = re.compile(
    rf"^\s*{_LEADING_BULLET}(?:week|tuần)\s*(-?\d+){_WEEK_DATES}{WEEK_SEPARATOR}(.+)$",
    re.IGNORECASE,
)
_ANY_LONE_WEEK_LINE = re.compile(
    rf"^\s*{_LEADING_BULLET}(?:week|tuần)\s*(-?\d+){_WEEK_DATES}\s*[:|.\-–]?\s*$",
    re.IGNORECASE,
)
_SIGNED_LABELLED_WEIGHT = re.compile(
    rf"^\s*{_LEADING_BULLET}(.+?)\s*[:|]\s*({_SIGNED_NUMBER})\s*%(.*)$"
)
_SIGNED_BARE_WEIGHT = re.compile(
    rf"^\s*{_LEADING_BULLET}([^\d%|:−-]{{2,40}}?)\s+({_SIGNED_NUMBER})\s*%\s*$"
)
_SIGNED_CELL_WEIGHT = re.compile(rf"^({_SIGNED_NUMBER})\s*%?$")


def _is_table_divider_row(cells: Sequence[str]) -> bool:
    return all(re.fullmatch(r"[\s:\-=–—]*", c) for c in cells)


def source_drop_warnings(
    pages: list[str], *, is_program_curriculum: bool = False
) -> list[Warning]:
    """Emit non-blocking warnings for out-of-range weeks, bad weights, and conflicting credits."""
    invalid_weeks: list[int] = []
    bad_weights: list[float] = []
    credit_values: list[float] = []

    def note_weight(raw: str) -> None:
        value = _weight_value(raw)
        if value is not None and not 0 <= value <= 100:
            bad_weights.append(value)

    weight_col: int | None = None
    title_col = 0
    for content in pages:
        pending_credits = False
        for raw_line in content.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            field_line = re.sub(rf"^\s*{_LEADING_BULLET}", "", line)

            # 1. Conflicting credits (single-course syllabi only)
            if not is_program_curriculum:
                if pending_credits:
                    pending_credits = False
                    if not _is_structural_line(field_line) and not SYLLABUS_HEADING.search(field_line):
                        cm = re.match(r"(\d+(?:[.,]\d+)?)", field_line.split("|")[0].strip())
                        if cm:
                            credit_values.append(float(cm.group(1).replace(",", ".")))
                if cm_in := re.match(_CREDITS_LABEL + r"\b", field_line, re.IGNORECASE):
                    val_str = next(g for g in cm_in.groups() if g)
                    credit_values.append(float(val_str.replace(",", ".")))
                elif "|" not in field_line and _LONE_COURSE_LABELS["credits"].fullmatch(field_line):
                    pending_credits = True

            # 2. Out-of-range weeks (outside 1..MAX_WEEK)
            week_match = _ANY_WEEK_LINE.match(line) or _ANY_LONE_WEEK_LINE.match(line)
            if week_match:
                week_num = int(week_match.group(1))
                if not 1 <= week_num <= MAX_WEEK:
                    invalid_weeks.append(week_num)

            # 3. Ignored negative or >100% assessment weights
            cells = [cell.strip() for cell in line.split("|")]
            header = next(
                (i for i, cell in enumerate(cells) if _WEIGHT_CELL.search(cell)), None
            )
            if len(cells) > 1 and header is not None:
                weight_col = header
                candidate_indices = [*range(header), *range(header + 1, len(cells))]
                title_col = next(
                    (
                        i
                        for i in candidate_indices
                        if re.search(r"[^\W\d_]{3,}", cells[i])
                        and not _ROW_NUMBER.match(cells[i])
                    ),
                    1 if header == 0 else 0,
                )
            elif len(cells) == 1 and _NUMBERED_HEADING.match(line):
                weight_col = None
            elif (
                weight_col is not None
                and len(cells) > max(weight_col, title_col)
                and (cw := _SIGNED_CELL_WEIGHT.fullmatch(cells[weight_col]))
                and re.search(r"[^\W\d_]", cells[title_col])
            ):
                note_weight(cw.group(1))
            elif (
                weight_col is not None
                and len(cells) > 1
                and header is None
                and not _is_table_divider_row(cells)
                and (
                    len(cells) <= max(weight_col, title_col)
                    or (
                        re.search(r"[^\W\d_]", cells[weight_col])
                        and not _SIGNED_CELL_WEIGHT.fullmatch(cells[weight_col])
                    )
                )
            ):
                # A new multi-column header (no weight cell) ends the previous grading table.
                weight_col = None

            assess_line = week_match.group(2).strip() if week_match and week_match.lastindex == 2 else line
            if (
                (wm := _SIGNED_LABELLED_WEIGHT.match(assess_line))
                and ASSESSMENT_HINT.search(wm.group(1))
            ) or (
                not week_match
                and (wm := _SIGNED_BARE_WEIGHT.match(line))
                and ASSESSMENT_HINT.search(wm.group(1))
            ):
                note_weight(wm.group(2))

    warnings: list[Warning] = []
    if invalid_weeks:
        joined_weeks = ", ".join(f"Week {w}" for w in dict.fromkeys(invalid_weeks))
        warnings.append(
            Warning(
                "invalid_week_dropped",
                f"Ignored week number(s) outside 1–{MAX_WEEK}: {joined_weeks}.",
                False,
                "weeks",
            )
        )
    if bad_weights:
        joined_weights = ", ".join(f"{w:g}%" for w in dict.fromkeys(bad_weights))
        warnings.append(
            Warning(
                "invalid_weight_ignored",
                f"Ignored out-of-range assessment weight(s) (must be 0–100%): {joined_weights}.",
                False,
                "assessments",
            )
        )
    if len(set(credit_values)) > 1:
        joined_credits = ", ".join(f"{v:g}" for v in dict.fromkeys(credit_values))
        warnings.append(
            Warning(
                "conflicting_credits",
                f"Document lists conflicting credit values ({joined_credits}); please verify course credits.",
                False,
                "course.credits",
            )
        )
    return warnings


def _course_under_heading(pages: list[str]) -> dict:
    """The title, and the code before it, on the line under a bare syllabus heading."""
    for page, content in enumerate(pages[:2], 1):
        lines = [line.strip() for line in content.splitlines() if line.strip()][:15]
        for heading, line in itertools.pairwise(lines):
            if not _BARE_SYLLABUS_HEADING.fullmatch(heading):
                continue
            coded = _CODED_TITLE.fullmatch(line)
            title = coded.group(2) if coded else line
            if len(title) > 120 or _NOT_A_TITLE.match(title):
                continue
            found = {"title": {"value": title, "source_page": page}}
            if coded:
                found["code"] = {"value": coded.group(1), "source_page": page}
            return found
    return {}


def _line_extract(pages: list[str]) -> dict:
    """Conservative offline fallback for explicitly labelled lines; no invented rows."""
    data: dict = {"course": {}, "outcomes": [], "weeks": [], "assessments": [], "textbooks": []}
    labels = {
        "code": r"(?:course code|course id|mã (?:môn|học phần|ngành))" + _LABEL_END + r"(.+)",
        "title": r"(?:course title|course|tên (?:môn|học phần|ngành)|môn(?:\s+học)?)"
        + _LABEL_END
        + r"(.+)",
        "credits": _CREDITS_LABEL,
        "term_start": r"(?:term start|ngày bắt đầu)" + _LABEL_END + r"(.+)",
        "term_end": r"(?:term end|ngày kết thúc)" + _LABEL_END + r"(.+)",
    }
    data["assessments"] = [
        _assessment(title, weight, rest, page)
        for page, title, weight, rest in _grading_rows(pages)
    ]
    seen_assessments = {
        (a["source_page"], _key(a["title"]), a["weight"]) for a in data["assessments"]
    }

    def add_assessment(item: dict) -> dict:
        sig = (item["source_page"], _key(item["title"]), item["weight"])
        if sig not in seen_assessments:
            seen_assessments.add(sig)
            data["assessments"].append(item)
            return item
        return next(
            existing
            for existing in data["assessments"]
            if (existing["source_page"], _key(existing["title"]), existing["weight"]) == sig
        )

    for page, content in enumerate(pages, 1):
        label = None  # a grading table's row name, when its weight sits on a later line
        pending_course_field: str | None = None
        pending_week: int | None = None
        pending_clo: str | None = None
        last_vertical_assessment: dict | None = None
        last_outcome: dict | None = None
        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue
            field_line = re.sub(rf"^\s*{_LEADING_BULLET}", "", line)  # "− Course ID : PH212"

            if last_outcome is not None:
                outcome, last_outcome = last_outcome, None
                # A PDF wraps a long CLO: "CLO1: Mô tả được kiến trúc của" / "tác tử."
                if line[0].islower() and "|" not in line and not _is_structural_line(line):
                    outcome["text"] = f"{outcome['text']} {line}"
                    last_outcome = outcome
                    label = None
                    continue

            if last_vertical_assessment is not None:
                if due_match := _LONE_DUE.fullmatch(line):
                    if last_vertical_assessment.get("due") is None:
                        last_vertical_assessment["due"] = (
                            f"week {int(due_match.group(1))}"
                            if due_match.group(1)
                            else due_match.group(2)
                        )
                    last_vertical_assessment = None
                    label = None
                    continue
                last_vertical_assessment = None

            if pending_course_field is not None:
                field = pending_course_field
                pending_course_field = None
                if not _is_structural_line(field_line) and not SYLLABUS_HEADING.search(field_line):
                    value = field_line.split("|")[0].strip()
                    if field == "credits":
                        cm = re.match(r"(\d+(?:[.,]\d+)?)", value)
                        value = cm.group(1) if cm else ""
                    if value and field not in data["course"]:
                        data["course"][field] = {"value": value, "source_page": page}
                        label = None
                        continue

            if pending_week is not None:
                week_num = pending_week
                if not _is_structural_line(field_line) and not SYLLABUS_HEADING.search(field_line):
                    topic = field_line.split("|")[0].strip()
                    if topic:
                        data["weeks"].append(
                            {"week": week_num, "topics": [topic], "source_page": page}
                        )
                        pending_week = None
                        label = None
                        continue
                pending_week = None

            if pending_clo is not None:
                clo_code = pending_clo
                if _CLO_NOISE.match(line):
                    continue
                pending_clo = None
                if not _is_structural_line(field_line) and not SYLLABUS_HEADING.search(field_line):
                    cells = [cell.strip() for cell in line.split("|")]
                    text = " ".join(cell for cell in cells if cell and not _CLO_NOISE.match(cell))
                    if text and all(o["code"] != clo_code for o in data["outcomes"]):
                        data["outcomes"].append(
                            {"code": clo_code, "text": text, "source_page": page}
                        )
                        last_outcome = data["outcomes"][-1] if "|" not in line else None
                        label = None
                        continue

            matched_course = False
            for part in _NEXT_LABEL.split(field_line):
                labelled = _SECTION_NUMBER.sub("", part)
                for field, pattern in labels.items():
                    match = re.fullmatch(
                        pattern + (r".*" if field == "credits" else ""),
                        labelled,
                        re.IGNORECASE,
                    )
                    if match and field not in data["course"]:
                        value = next(group for group in match.groups() if group)
                        value = _VALUE_END.split(value)[0].strip()
                        if value:
                            data["course"][field] = {"value": value, "source_page": page}
                            matched_course = True
            if not matched_course and "|" not in field_line:
                for field, lone_pattern in _LONE_COURSE_LABELS.items():
                    if field not in data["course"] and lone_pattern.fullmatch(labelled):
                        pending_course_field = field
                        label = None
                        matched_course = True
                        break
            if matched_course and "|" not in field_line and pending_course_field is not None:
                continue

            if match := _CLO_LINE.match(line):
                code = match.group(1).replace(" ", "").upper()
                cells = [cell.strip() for cell in match.group(2).split("|")]
                text = " ".join(cell for cell in cells if cell and not _CLO_NOISE.match(cell))
                # A CLO is defined once; later rows cite it in other tables (#291).
                if text and all(o["code"] != code for o in data["outcomes"]):
                    data["outcomes"].append({"code": code, "text": text, "source_page": page})
                    last_outcome = data["outcomes"][-1] if "|" not in line else None
            elif match := _LONE_CLO_LINE.match(line):
                pending_clo = match.group(1).replace(" ", "").upper()
                label = None
                continue
            elif match := _LONE_WEEK_LINE.match(line):
                week_num = int(match.group(1))
                if 1 <= week_num <= MAX_WEEK:
                    pending_week = week_num
                label = None
                continue
            else:
                week_match = _WEEK_LINE.match(line)
                if week_match and not 1 <= int(week_match.group(1)) <= MAX_WEEK:
                    week_match = None  # "Week 60: ..." is not a schedule row (spec 9.1)
                if week_match:
                    remainder = week_match.group(2).strip()
                    topic_cell = next(
                        (c.strip() for c in remainder.split("|") if c.strip()), remainder
                    )
                    data["weeks"].append(
                        {
                            "week": int(week_match.group(1)),
                            "topics": [topic_cell],
                            "source_page": page,
                        }
                    )
                assess_line = week_match.group(2).strip() if week_match else line
                if match := re.match(
                    rf"^\s*{_LEADING_BULLET}(.+?)\s*[:|]\s*(\d+(?:[.,]\d+)?)\s*%(.*)$",
                    assess_line,
                ):
                    if (
                        (not week_match or ASSESSMENT_HINT.search(match.group(1)))
                        and _valid_weight(match.group(2))
                    ):
                        add_assessment(_assessment(*match.groups(), page))
                elif (
                    not week_match
                    and (match := _BARE_WEIGHT.match(line))
                    and ASSESSMENT_HINT.search(match.group(1))
                    and _valid_weight(match.group(2))
                ):  # "Labs 30%"
                    add_assessment(_assessment(match.group(1), match.group(2), "", page))
                elif (
                    not week_match
                    and (match := _TABLE_WEIGHT.match(line))
                    and _valid_weight(match.group(2))
                ):  # "2 Giữa kỳ 20 % ..."
                    add_assessment(
                        _assessment(match.group(1), match.group(2), line[match.end() :], page)
                    )
                elif (
                    not week_match
                    and (match := _LONE_WEIGHT.match(line))
                    and label
                    and _valid_weight(match.group(1))
                ):  # "Midterm" ... "30%"
                    last_vertical_assessment = add_assessment(
                        _assessment(label, match.group(1), "", page)
                    )
                    label = None
                    continue
            if re.search(r"\w", field_line):
                label = (
                    field_line if len(field_line) <= 80 and not _LONE_WEIGHT.match(line) else None
                )
    if not data["weeks"]:
        data["weeks"] = _schedule_table_weeks(pages)
    if not data["weeks"]:
        data["weeks"] = _estimated_weeks(pages)
    code = data["course"].get("code", {}).get("value")
    if code and "title" not in data["course"]:  # "PH212 – General Physics II"
        titled = re.compile(rf"^\W*{re.escape(code)}\s*[–—-]\s*(.+?)\s*$")
        for page, content in enumerate(pages, 1):
            if match := next(filter(None, map(titled.match, content.splitlines())), None):
                data["course"]["title"] = {"value": match.group(1), "source_page": page}
                break
    if "title" not in data["course"]:
        data["course"] = _course_under_heading(pages) | data["course"]
    return data
