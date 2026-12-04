"""Syllabus preview with offline parsing and stricter grounding of the shared LLM result.

No HTTP, ORM or vendor dependency: pass page strings and an optional LLMClient.
Without a client, labelled line formats are extracted without network access.
Every result remains a draft; warnings must be resolved before confirmation.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date, datetime

from pydantic import ValidationError

from app.llm import LLMClient
from app.syllabus.anchors import SYLLABUS_HEADING
from app.syllabus.extract import NotASyllabus
from app.syllabus.extract import extract_syllabus as extract_with_llm
from app.syllabus.schema import MAX_WEEK, ParsedSyllabus

PROMPT_VERSION = "syllabus_v2"
_WEEK = re.compile(r"(?:week|tuần)\s*(\d{1,2})(?!\d)", re.IGNORECASE)
_DATE = re.compile(r"\b(?:\d{4}-\d{2}-\d{2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{4})\b")
_PERCENT = re.compile(r"(\d+(?:[.,]\d+)?)\s*%")
# CK ("chuẩn kiến thức") is how VNU-HUS syllabi number their course outcomes.
_CLO = re.compile(r"\b(?:CLO|CK)\s*\d+\b", re.IGNORECASE)
_WEEK_LINE = re.compile(r"^\s*(?:week|tuần)\s*(\d{1,2})\s*[:|.\-–]\s*(.+)$", re.IGNORECASE)
# Any leading symbol is a bullet: PDF text keeps Wingdings glyphs such as U+F02D.
_CLO_LINE = re.compile(r"^[^\w]*((?:CLO|CK)\s*\d+)\s*[:|.\-–]\s*(.+)$", re.IGNORECASE)
# Real syllabi without week numbers still list their units in teaching order.
_UNIT_LINE = re.compile(
    r"^\s*(chương|chapter|chủ\s*đề|lecture|unit)\s+(\d{1,2}[a-z]?(?:-[a-z]+)?|[ivxlc]+)"
    r"\s*[.:)\-–]\s*(.+)$", re.IGNORECASE)
_CONTENT_HEADING = re.compile(
    r"^\W*(?:course\s+(?:content|outline)|nội\s+dung\s+(?:môn\s+học|học\s+phần|chi\s+tiết))\W*$",
    re.IGNORECASE)
_BULLET = re.compile(r"^[^\w\s]\s+(.+)$")
_SECTION_MARK = re.compile(r"^\s*[❖■◆]")
_TITLE_TAIL = re.compile(r"\s*(?:\.{3,}|…{2,}).*$|\s+(?:CLO|CK|CS|CR)\s*\d.*$", re.IGNORECASE)
_TABLE_WEIGHT = re.compile(r"^\d{1,2}\s+(\D{2,60}?)\s+(\d+(?:[.,]\d+)?)\s*%")
_LONE_WEIGHT = re.compile(r"^(\d+(?:[.,]\d+)?)\s*%$")
# Table-shaped syllabi (#291), as PDF text joins their cells with " | ":
# "Mã học phần (Course code) | MI1122": a label, an optional gloss, then the value.
_LABEL_END = r"(?:\s*\([^)]*\))?\s*[:：|]\s*"
# A CLO row's other columns: linked PLOs and the I/R/M contribution level.
_CLO_NOISE = re.compile(r"^(?:PLO\s*\d+(?:\s*[,;]\s*PLO\s*\d+)*[,;]?|[IRMTU])$", re.IGNORECASE)
# A grading table names "Weight (%)" in a header cell and puts bare numbers in its rows.
_WEIGHT_CELL = re.compile(r"weight|tỉ trọng|trọng số", re.IGNORECASE)
_NUMBER = re.compile(r"\d{1,3}(?:[.,]\d+)?")
_ROW_NUMBER = re.compile(r"^(?:no\.?|stt|tt|số\s*tt|#)$", re.IGNORECASE)
_NUMBERED_HEADING = re.compile(r"^\d+(?:\.\d+)*\.?\s+\D")
_BLOOM = {"remember", "understand", "apply", "analyze", "evaluate", "create"}
_KINDS = {"quiz", "midterm", "final", "project", "homework", "other"}
_MAX_CHARS = 120_000


class InvalidSyllabusResponse(ValueError):
    code = "invalid_llm_response"


@dataclass(frozen=True)
class Anchor:
    kind: str
    value: str | int | float
    source_page: int
    raw: str


@dataclass(frozen=True)
class Warning:
    code: str
    message: str
    blocking: bool = False
    path: str = ""


@dataclass(frozen=True)
class SyllabusPreview:
    parsed: dict
    warnings: list[Warning]
    pages: int
    method: str
    prompt_version: str | None = None
    status: str = "draft"
    provider: str = "offline"
    fallback_reason: str | None = None

    @property
    def can_confirm(self) -> bool:
        return not any(warning.blocking for warning in self.warnings)

    def to_dict(self) -> dict:
        return {**asdict(self), "can_confirm": self.can_confirm}


def parse_date(value: str) -> date | None:
    """Unambiguous ISO or Vietnamese day-first numeric date, without guessing a year."""
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            return datetime.strptime(value.strip(), pattern).date()
        except ValueError:
            pass
    return None


def find_anchors(pages: list[str]) -> list[Anchor]:
    anchors = []
    for page, content in enumerate(pages, 1):
        for kind, pattern in (("week", _WEEK), ("date", _DATE),
                              ("percent", _PERCENT), ("clo", _CLO)):
            for match in pattern.finditer(content):
                if kind == "week":
                    value = int(match.group(1))
                elif kind == "date":
                    parsed = parse_date(match.group())
                    if parsed is None:
                        continue
                    value = parsed.isoformat()
                elif kind == "percent":
                    value = float(match.group(1).replace(",", "."))
                else:
                    value = re.sub(r"\s+", "", match.group()).upper()
                anchors.append(Anchor(kind, value, page, match.group()))
    return anchors


def _key(value: str) -> str:
    # A table's cell boundary (" | " in extracted PDF text) is layout, not content (#291).
    return " ".join(unicodedata.normalize("NFKC", value).replace("|", " ").casefold().split())


def _contains(value: str, page: str) -> bool:
    return bool(value.strip()) and _key(value) in _key(page)


def _check_pages(pages: list[str]) -> None:
    if not isinstance(pages, list) or not pages or not all(isinstance(page, str) for page in pages):
        raise ValueError("Provide a nonempty list of page strings")
    if sum(len(page) for page in pages) > _MAX_CHARS:
        raise ValueError("Syllabus exceeds the 120000-character parsing limit")


def _kind(title: str) -> str:
    for words, kind in ((r"midterm|giữa kỳ", "midterm"), (r"final|cuối kỳ", "final"),
                        (r"project|đồ án", "project"), (r"quiz", "quiz"),
                        (r"homework|assignment|bài tập", "homework")):
        if re.search(words, title, re.IGNORECASE):
            return kind
    return "other"


def _assessment(title: str, weight: str, tail: str, page: int) -> dict:
    due_week, due_date = _WEEK.search(tail), _DATE.search(tail)
    due = f"week {int(due_week.group(1))}" if due_week else (
        due_date.group() if due_date else None)
    return {"title": title.strip(), "kind": _kind(title),
            "weight": float(weight.replace(",", ".")), "due": due, "source_page": page}


def _grading_rows(pages: list[str]) -> list[tuple[int, str, str, str]]:
    """(page, title, weight, rest) for each row of the grading tables in ``pages`` (#291).

    A table starts at a header with a weight column ("No. | Assessment | Weight (%)") and
    reads that column, and the title column the header names, in each row ("1. Midterm |
    Week 9 | 30"). It ends at a numbered heading or once its weights reach 100%, and it
    may continue onto the next page.
    """
    rows, column, title_at, total = [], None, 0, 0.0
    for page, content in enumerate(pages, 1):
        for line in content.splitlines():
            cells = [cell.strip() for cell in line.split("|")]
            header = next((i for i, cell in enumerate(cells) if _WEIGHT_CELL.search(cell)), 0)
            if len(cells) > 1 and header:
                column, total = header, 0.0
                # The first named column before the weights, past any "No." / "STT" one.
                title_at = next((i for i, cell in enumerate(cells[:header])
                                 if re.search(r"[^\W\d_]{3,}", cell) and not _ROW_NUMBER.match(cell)), 0)
            elif len(cells) == 1 and _NUMBERED_HEADING.match(line.strip()):
                column = None
            elif column is not None and len(cells) > column and _NUMBER.fullmatch(cells[column]):
                title, weight = re.sub(r"^\d+[.)]\s*", "", cells[title_at]), cells[column]
                if re.search(r"[^\W\d_]", title) and float(weight.replace(",", ".")) <= 100:
                    rest = " | ".join(c for i, c in enumerate(cells) if i not in {title_at, column})
                    rows.append((page, title, weight, rest))
                    total += float(weight.replace(",", "."))
                    if total >= 100 - 1e-6:  # a grading table adds up to 100%
                        column = None
    return rows


def _estimated_weeks(pages: list[str]) -> list[dict]:
    """One estimated week per unit heading or course-content bullet, in teaching order.

    The week numbers are not on the page, so every row is marked estimated for review.
    Units win over bullets; of several unit kinds, the one with most units is the plan.
    """
    units: dict[str, dict[str, tuple[str, int]]] = {}
    bullets: list[tuple[str, int]] = []
    in_content = False
    for page, content in enumerate(pages, 1):
        for line in content.splitlines():
            text = line.strip()
            if match := _UNIT_LINE.match(text):
                # Only the first filled table cell: the next column holds teaching notes (#291).
                cell = next((c for c in match.group(3).split("|") if c.strip()), "")
                title = _TITLE_TAIL.sub("", cell).strip()
                kind = " ".join(match.group(1).casefold().split())
                if title:  # the first mention (often the table of contents) names the unit
                    units.setdefault(kind, {}).setdefault(match.group(2).upper(), (title, page))
            if _CONTENT_HEADING.match(text):
                in_content = True
            elif _SECTION_MARK.match(text):
                in_content = False
            elif in_content and (match := _BULLET.match(text)):
                # A wrapped bullet's later lines are skipped; its first line names the topic.
                bullets.append((match.group(1).split("|")[0].strip(), page))
    plan = max(units.values(), key=len, default={})
    rows = list(plan.values()) if len(plan) >= 2 else bullets if len(bullets) >= 2 else []
    return [{"week": week, "topics": [title], "source_page": page, "estimated": True}
            for week, (title, page) in enumerate(rows[:MAX_WEEK], 1)]


def _line_extract(pages: list[str]) -> dict:
    """Conservative offline fallback for explicitly labelled lines; no invented rows."""
    data = {"course": {}, "outcomes": [], "weeks": [], "assessments": [], "textbooks": []}
    labels = {
        "code": r"(?:course code|course id|mã (?:môn|học phần))" + _LABEL_END + r"(.+)",
        "title": r"(?:course title|course|tên (?:môn|học phần))" + _LABEL_END + r"(.+)",
        "credits": r"(?:(?:(?:number of )?credits|tín chỉ|số tín chỉ)" + _LABEL_END
        + r"(\d+(?:[.,]\d+)?)|(?:khối lượng|workload)" + _LABEL_END
        + r"(\d+(?:[.,]\d+)?)\s*(?:tín chỉ|credits?))",
        "term_start": r"(?:term start|ngày bắt đầu)" + _LABEL_END + r"(.+)",
        "term_end": r"(?:term end|ngày kết thúc)" + _LABEL_END + r"(.+)",
    }
    data["assessments"] = [_assessment(title, weight, rest, page)
                           for page, title, weight, rest in _grading_rows(pages)]
    for page, content in enumerate(pages, 1):
        label = None  # a grading table's row name, when its weight sits on a later line
        for line in content.splitlines():
            line = line.strip()
            field_line = re.sub(r"^[-−–•*]\s*", "", line)  # "− Course ID : PH212"
            for field, pattern in labels.items():
                match = re.fullmatch(pattern + (r".*" if field == "credits" else ""), field_line,
                                     re.IGNORECASE)
                if match and field not in data["course"]:
                    value = next(group for group in match.groups() if group).strip()
                    data["course"][field] = {"value": value, "source_page": page}
            if match := _CLO_LINE.match(line):
                code = match.group(1).replace(" ", "").upper()
                cells = [cell.strip() for cell in match.group(2).split("|")]
                text = " ".join(cell for cell in cells if cell and not _CLO_NOISE.match(cell))
                # A CLO is defined once; later rows cite it in other tables (#291).
                if text and all(o["code"] != code for o in data["outcomes"]):
                    data["outcomes"].append({"code": code, "text": text, "source_page": page})
            elif match := _WEEK_LINE.match(line):
                data["weeks"].append({"week": int(match.group(1)),
                                      "topics": [match.group(2).strip()], "source_page": page})
            elif match := re.match(r"^[-•*]?\s*(.+?)\s*[:|]\s*(\d+(?:[.,]\d+)?)\s*%(.*)$", line):
                data["assessments"].append(_assessment(*match.groups(), page))
            elif match := _TABLE_WEIGHT.match(line):  # "2 Giữa kỳ 20 % ..."
                data["assessments"].append(
                    _assessment(match.group(1), match.group(2), line[match.end():], page))
            elif (match := _LONE_WEIGHT.match(line)) and label:  # "Midterm" ... "30%"
                data["assessments"].append(_assessment(label, match.group(1), "", page))
                label = None
                continue
            if re.search(r"\w", line):
                label = line if len(line) <= 80 and not _LONE_WEIGHT.match(line) else None
    if not data["weeks"]:
        data["weeks"] = _estimated_weeks(pages)
    code = data["course"].get("code", {}).get("value")
    if code and "title" not in data["course"]:  # "PH212 – General Physics II"
        titled = re.compile(rf"^\W*{re.escape(code)}\s*[–—-]\s*(.+?)\s*$")
        for page, content in enumerate(pages, 1):
            if match := next(filter(None, map(titled.match, content.splitlines())), None):
                data["course"]["title"] = {"value": match.group(1), "source_page": page}
                break
    return data


def _validate(data: dict, pages: list[str]) -> tuple[dict, list[Warning]]:
    try:
        parsed = ParsedSyllabus.model_validate(data).model_dump(exclude_none=True)
    except ValidationError:
        # Provider output can contain document text or secrets; never echo it.
        raise InvalidSyllabusResponse("Syllabus JSON does not match the schema") from None
    warnings: list[Warning] = []
    graded = _grading_rows(pages)

    def warn(code, message, path, blocking=True):
        warnings.append(Warning(code, message, blocking, path))

    def cited(row, path):
        page = row.get("source_page")
        if page is None or page > len(pages) or not pages[page - 1].strip():
            warn("missing_source", "Source page could not be verified; please re-enter this field.", path)
            return None
        return pages[page - 1]

    # Course metadata has a separate page for every field (it can span several pages).
    for field, row in list(parsed["course"].items()):
        path = f"course.{field}"
        page = cited(row, path)
        value = str(row["value"])
        valid = page is not None and _contains(value, page)
        if field in {"term_start", "term_end"} and page is not None:
            target = parse_date(value)
            valid = target is not None and target in [
                parse_date(match.group()) for match in _DATE.finditer(page)]
            if valid:
                row["value"] = target.isoformat()
        if not valid:
            if page is not None:
                warn("ungrounded_field", "Field was not found on the source page.", path)
            del parsed["course"][field]

    for section in ("outcomes", "weeks", "assessments", "textbooks"):
        kept = []
        for index, row in enumerate(parsed[section]):
            path = f"{section}.{index}"
            page = cited(row, path)
            if page is None:
                continue
            primary = row.get("text") if section == "outcomes" else row.get("title")
            if primary is not None and not _contains(primary, page):
                warn("ungrounded_field", "Content was not found on the source page.", path)
                continue
            if section == "outcomes":
                codes = {a.value for a in find_anchors([page]) if a.kind == "clo"}
                if re.sub(r"\s+", "", row["code"]).upper() not in codes:
                    warn("ungrounded_field", "CLO code was not found on the source page.", path)
                    continue
                if row["bloom_level"] not in _BLOOM:
                    row["bloom_level"] = "understand"
            elif section == "weeks":
                numbers = {int(m.group(1)) for m in _WEEK.finditer(page)}
                if not row["estimated"] and row["week"] not in numbers:
                    warn("ungrounded_field", "Week number was not found on the source page.", path)
                    continue
                for field in ("topics", "readings"):
                    grounded = [s for s in row[field] if _contains(s, page)]
                    if len(grounded) != len(row[field]):
                        warn("ungrounded_field", "Topic or reading was not found on the source page.", f"{path}.{field}")
                    row[field] = grounded
                if row["estimated"]:
                    warn("estimated_week", "Week number was estimated; please verify.", path, False)
            elif section == "assessments":
                # A grading table puts "%" in its header: "Thi giữa kỳ | 30 | …" (#291);
                # only a number in its weight column grounds a weight, never another table's.
                in_table = [float(weight.replace(",", ".")) for at, title, weight, _ in graded
                            if at == row["source_page"] and _key(title) == _key(row.get("title", ""))]
                if "weight" in row and not any(
                    math.isclose(row["weight"], value)
                    for value in [*(float(m.group(1).replace(",", ".")) for m in _PERCENT.finditer(page)),
                                  *in_table]
                ):
                    row.pop("weight")
                    warn("ungrounded_field", "Weight was not found on the source page.", f"{path}.weight")
                if row.get("kind") not in _KINDS:
                    row["kind"] = "other"
                if row.get("due"):
                    week, day = _WEEK.fullmatch(row["due"]), parse_date(row["due"])
                    anchors = find_anchors([page])
                    valid = (week and int(week.group(1)) in {
                        a.value for a in anchors if a.kind == "week"}) or (
                            day and day.isoformat() in {a.value for a in anchors if a.kind == "date"})
                    if not valid:
                        row.pop("due")
                        warn("ungrounded_field", "Due date or week was not found on the source page.", f"{path}.due")
            elif row.get("authors") and not _contains(row["authors"], page):
                row.pop("authors")
                warn("ungrounded_field", "Authors were not found on the source page.", f"{path}.authors")
            kept.append(row)
        parsed[section] = kept

    assessments = parsed["assessments"]
    if assessments:
        total = sum(a.get("weight", 0) for a in assessments)
        if any("weight" not in a for a in assessments) or abs(total - 100) > 1 + 1e-9:
            warn("weights_sum", f"Total weight is {total:g}%; must be 100% ± 1.", "assessments")
    else:
        warn("missing_assessments", "No assessments extracted; please check the syllabus.", "assessments", False)
    weeks = parsed["weeks"]
    numbers = [w["week"] for w in weeks]
    if numbers != sorted(set(numbers)):
        warn("week_order", "Weeks must increase without duplicates.", "weeks")
    if numbers and set(range(1, max(numbers) + 1)) - set(numbers):
        warn("missing_weeks", "There are missing weeks in the schedule.", "weeks", False)
    seen_topics: dict[str, int] = {}
    for index, week in enumerate(weeks):
        if not week["topics"]:
            warn("empty_week", "Week has no topics yet.", f"weeks.{index}", False)
        for topic in week["topics"]:
            key = _key(topic)
            if key in seen_topics and seen_topics[key] != week["week"]:
                warn("duplicate_topic", "A topic appears in multiple weeks.", f"weeks.{index}")
            seen_topics[key] = week["week"]
    course = parsed["course"]
    start = parse_date(str(course.get("term_start", {}).get("value", "")))
    end = parse_date(str(course.get("term_end", {}).get("value", "")))
    if start and end and start > end:
        warn("term_order", "Term start date is after term end date.", "course")
    for index, week in enumerate(weeks):
        if week["estimated"] and (
            not start or not end or start > end or
            week["week"] > math.ceil(((end - start).days + 1) / 7)
        ):
            warn("unverified_estimate", "Term dates are incomplete to verify estimated weeks.", f"weeks.{index}")
    for index, assessment in enumerate(assessments):
        due = assessment.get("due", "")
        path = f"assessments.{index}.due"
        if not due:
            warn("missing_due", "Assessment needs a due week or date.", path)
        elif day := parse_date(due):
            if (start and day < start) or (end and day > end):
                warn("date_outside_term", "Assessment date is outside the term.", path)
            if not start or not end:
                warn("unknown_term", "Term dates are incomplete to validate the due date.", path, False)
        elif match := _WEEK.fullmatch(due):
            week = int(match.group(1))
            if week < 1 or week > MAX_WEEK or (numbers and week > max(numbers)):
                warn("due_outside_weeks", "Assessment week is outside the course schedule.", path)
    return parsed, warnings


def validate_syllabus(data: dict, pages: list[str]) -> SyllabusPreview:
    """Revalidate an edited draft against its original pages before confirmation."""
    _check_pages(pages)
    parsed, warnings = _validate(data, pages)
    if not any(parsed[name] for name in ("weeks", "assessments", "outcomes")):
        raise NotASyllabus("No weeks, assessments, or CLOs found; attach this document to a stage instead.")
    return SyllabusPreview(parsed, warnings, len(pages), "edited")


class _CheckedClient(LLMClient):
    """Validate provider output before the shared extractor normalizes optional fields."""

    def __init__(self, client: LLMClient):
        self.client = client

    def complete(self, prompt: str, **kwargs):
        response = self.client.complete(prompt, **kwargs)
        try:
            data = json.loads(response.text)
        except (ValueError, TypeError):
            raise InvalidSyllabusResponse("Syllabus response is not valid JSON") from None
        if not isinstance(data, dict) or not {
            "course", "outcomes", "weeks", "assessments", "textbooks"
        } <= set(data):
            raise InvalidSyllabusResponse("Syllabus response must contain all five sections")
        if data.get("document_kind", "syllabus") == "syllabus" and not any(
            data[part] for part in ("outcomes", "weeks", "assessments")
        ):
            raise InvalidSyllabusResponse("No syllabus fields were extracted")
        rows = [data["course"]] + [row for name in ("outcomes", "weeks", "assessments", "textbooks")
                                 for row in (data[name] if isinstance(data[name], list) else [])]
        for row in rows:
            if not isinstance(row, dict):
                raise InvalidSyllabusResponse("Syllabus rows must be objects")
            page = row.get("source_page")
            if page is not None and (type(page) is not int or page < 1):
                raise InvalidSyllabusResponse("Source pages must be positive integers")
            weight = row.get("weight")
            if weight is not None and (
                isinstance(weight, bool) or not isinstance(weight, int | float) or
                not math.isfinite(weight)
            ):
                raise InvalidSyllabusResponse("Assessment weight must be finite and numeric")
        return response


def _preview_contract(parsed: dict) -> dict:
    """The main extractor's row citations become per-field course citations in the preview.

    Keep the established extract_syllabus(llm, pages) and its five-part contract intact.
    """
    course = parsed["course"]
    return {
        "course": {key: {"value": value, "source_page": course["source_page"]}
                   for key, value in course.items() if key != "source_page" and value is not None},
        "outcomes": [row for row in parsed["outcomes"] if row.get("code")],
        "weeks": parsed["weeks"],
        "assessments": [
            {"title": row["title"], "kind": row["kind"], "weight": row["weight"],
             "due": row.get("due_date") or (f"week {row['due_week']}" if row.get("due_week") else None),
             "source_page": row["source_page"]}
            for row in parsed["assessments"]
        ],
        "textbooks": parsed["textbooks"],
    }


def preview_syllabus(pages: list[str], client: LLMClient | None = None) -> SyllabusPreview:
    """Extract five sections; uncited fields are removed and become blocking warnings.

    A client is always explicit: offline extraction never silently invokes a provider.
    Provider errors propagate for the caller to retry; invalid JSON fails atomically.
    """
    _check_pages(pages)
    anchors = find_anchors(pages)
    fallback = _line_extract(pages)
    # A lecture mentioning a week number in prose is not a weekly syllabus table.
    header = SYLLABUS_HEADING.search("\n".join(pages))
    # A document whose title area says "syllabus" is one, even if nothing parses offline.
    title_area = [line for line in pages[0].splitlines() if line.strip()][:15]
    declared = any(SYLLABUS_HEADING.search(line) for line in title_area)
    # The model classifies the document itself, so a course-plan heading anywhere lets it read
    # one that has no row the offline parser can find (#258).
    signature = (any(a.kind == "clo" for a in anchors) or
                 len({a.value for a in anchors if a.kind == "week"}) >= 2 or
                 bool(fallback["assessments"]) or declared or
                 (bool(header) and (bool(fallback["weeks"]) or client is not None)))
    if not signature:
        raise NotASyllabus("No weeks, assessments, or CLOs found; attach this document to a stage instead.")
    if client is None:
        data = fallback
        prior_warnings = []
    else:
        try:
            model_draft = extract_with_llm(_CheckedClient(client), pages)
        except NotASyllabus:
            raise
        except ValueError:
            raise InvalidSyllabusResponse("Syllabus response is not valid JSON") from None
        data = _preview_contract(model_draft.parsed)
        prior_warnings = [Warning(w.code, w.message, w.blocking or w.code == "missing_source")
                          for w in model_draft.warnings]
    parsed, warnings = _validate(data, pages)
    warnings = prior_warnings + warnings
    if not any(parsed[section] for section in ("weeks", "assessments", "outcomes")):
        if client is None:
            # Not a model failure: this layout has no line the offline parser can cite.
            warnings.append(Warning(
                "offline_unreadable",
                "No weeks, outcomes or assessments could be read without the AI parser; "
                "parse with AI or enter them.", True, "weeks"))
        elif not any(w.blocking for w in warnings):
            raise InvalidSyllabusResponse("No syllabus fields were extracted")
        # Otherwise the model answered but grounded nothing; its warnings say why.
    from app.llm.telemetry import is_live_client

    live = is_live_client(client)
    provider = "llm" if live else "offline"
    fallback_reason = (
        None if live else ("not_configured" if client is None else "fake_provider")
    )
    return SyllabusPreview(
        parsed,
        warnings,
        len(pages),
        "llm" if client else "deterministic",
        PROMPT_VERSION if client else None,
        provider=provider,
        fallback_reason=fallback_reason,
    )
