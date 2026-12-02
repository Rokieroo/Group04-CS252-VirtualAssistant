"""Exact numbered exercises and offset-only extraction (#115, #226).

No model writes a question, option, answer or rubric. Missing official answers
remain missing; these questions are self-assessed. Whitespace normalization is
the only permitted transformation when checking source evidence.

A learner's file is read as one document (#226): a question may run onto the next
page, and an answer key printed after the questions answers them by number.
"""

import hashlib
import json
import re
from bisect import bisect_right
from collections import defaultdict
from itertools import pairwise
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import bindparam, text

# A numbered question at the start of a line: "Câu 1", "Bài tập 2.3:", "Exercise 4",
# "1a)", "2.". Lettered parts ("a)", "b.") stay inside the question they belong to.
NUMBER = re.compile(
    r"(?im)^\s*((?:câu|bài(?:\s+tập)?|exercise|problem|question)\s+\d+(?:\.\d+)*[a-z]?[.:)]?"
    r"|\d+[a-z]?[.)])\s+"
)
# A bare "2." is a question only when it asks one or follows a heading like these,
# e.g. "Exercises", "Bài tập", "ĐỀ KIỂM TRA GIỮA KỲ", "Final exam".
SECTION = re.compile(
    r"(?im)^\s*(?:exercises|problems|questions|bài tập|câu hỏi|đề thi|đề kiểm tra"
    r"|bài kiểm tra|(?:mid-?term|final)?\s*exam|quiz)\b[^\n]{0,60}$"
)
ANSWER = re.compile(r"(?im)^\s*(?:answer|đáp án|solution|lời giải)\s*[:.]\s*")
# The answer key printed after the questions, under a heading of its own.
KEY = re.compile(r"(?im)^\s*(?:bảng\s+)?(?:đáp án|answer key|answers)\s*:?\s*$")
# One key entry: "1. B", "Câu 2: C", "3) 12", "1a | True"; several may share a line.
KEY_ENTRY = re.compile(
    r"(?i)(?:^|(?<=\s)|(?<=\|))(?:câu\s*)?(\d+(?:\.\d+)*[a-z]?)\s*[.:)|\-–]\s*"
)
# The same key as a table: a "Câu | 1 | 2" row above an "Đáp án | B | C" row.
KEY_NUMBERS = re.compile(r"(?i)^câu\b\s*[|:]?\s*(.+)$")
KEY_ANSWERS = re.compile(r"(?i)^đáp án\b\s*[|:]?\s*(.+)$")
NO_ANSWER = {"", "-", "–", "—"}
LABEL = re.compile(r"(?i)\d+(?:\.\d+)*[a-z]?")
# Page numbers printed at a page's edge: "Trang 2/3", "Page 2 of 3", "- 2 -", "2/3".
FURNITURE = re.compile(
    r"(?i)^\s*(?:(?:trang|page)\s+\d+(?:\s*(?:/|of|trên)\s*\d+)?|-\s*\d+\s*-|\d+\s*/\s*\d+)\s*$"
)
CHOICE = re.compile(r"(?m)^\s*[A-H][.)]\s+")
PROOF = re.compile(r"(?i)\b(?:prove|show that|chứng minh)\b")
CODE = re.compile(
    r"(?i)\b(?:write|implement|viết|cài đặt)\b.{0,30}\b(?:program|function|code|"
    r"algorithm|chương trình|hàm|thuật toán)\b"
)
NUMERIC = re.compile(r"[-+]?\d+(?:[.,]\d+)?\s*%?")
# Highest level first: "explain and compare" asks for analysis.
BLOOM_VERBS = (
    ("create", r"design|construct|devise|thiết kế|xây dựng"),
    ("evaluate", r"justify|evaluate|critique|assess|prove|đánh giá|biện luận|chứng minh"),
    ("analyze", r"compare|contrast|analy[sz]e|distinguish|so sánh|phân tích|phân biệt"),
    ("apply", r"compute|calculate|solve|apply|implement|trace|convert|write|tính|giải|áp dụng|cài đặt|viết"),
    ("understand", r"explain|describe|summari[sz]e|interpret|why|giải thích|mô tả|trình bày|tại sao"),
)
BLOOM = [(level, re.compile(rf"(?i)\b(?:{verbs})\b")) for level, verbs in BLOOM_VERBS]
BLOOM_RANK = {"remember": 1, "understand": 2, "apply": 3, "analyze": 4, "evaluate": 5, "create": 5}


def collapse(value):
    return re.sub(r"\s+", " ", value).strip()


def classify(prompt, choices=(), answer=None):
    """Type, Bloom level and difficulty read off the source's own wording; no model.

    shortcut: difficulty follows the Bloom level; calibrate it from learners'
    review outcomes once exercises have enough FSRS history.
    """
    if choices:
        kind = "mcq"
    elif PROOF.search(prompt):
        kind = "proof"
    elif CODE.search(prompt):
        kind = "code"
    elif answer and NUMERIC.fullmatch(answer.strip()):
        kind = "numeric"
    else:
        kind = "short"
    bloom = next((level for level, verbs in BLOOM if verbs.search(prompt)), "remember")
    return {"type": kind, "bloom_level": bloom, "difficulty": BLOOM_RANK[bloom]}


def order_for(role, exercises):
    """Practice climbs from easy to hard; a checkpoint takes turns across Bloom
    levels so a short test still samples every kind of thinking the pool has."""
    ranked = sorted(exercises, key=lambda e: (e["difficulty"], e["id"]))
    if role != "checkpoint":
        return ranked
    levels = {}
    for exercise in ranked:
        levels.setdefault(exercise["bloom_level"], []).append(exercise)
    queues = [levels[level] for level in sorted(levels, key=BLOOM_RANK.get)]
    return [q[i] for i in range(max(map(len, queues), default=0)) for q in queues if i < len(q)]


def quote_hash(prompt, choices=(), answer=None):
    return hashlib.sha256(
        "\x1f".join(
            collapse(s) for s in [prompt or "", *choices, answer or ""]
        ).encode()
    ).hexdigest()


def exact(item, source_text):
    text = collapse(source_text)
    parts = [item.get("prompt"), *(item.get("choices") or []), item.get("answer")]
    return bool(item.get("prompt")) and all(
        isinstance(p, str) and collapse(p) in text for p in parts if p is not None
    )


def from_offsets(source_text, spans):
    """Untrusted extractors may return offsets only; booleans/floats are rejected."""
    result = []
    for span in spans:
        if not isinstance(span, dict) or set(span) - {"start", "end"}:
            continue
        start, end = span.get("start"), span.get("end")
        if (
            type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= len(source_text)
        ):
            continue
        text = source_text[start:end].strip()
        if not NUMBER.match(text):
            continue
        result.extend(extract_numbered(text))
    return result


def answer_key(key_text):
    """Question number -> answer as an answer key prints it, e.g. {"1": "B", "2.3": "12"}.

    Numbers are lower-cased labels ("1", "2.3", "1a"); answers keep the key's wording.
    """
    lines = [line.strip() for line in key_text.splitlines() if line.strip()]
    key, table_rows = {}, set()
    for row, (above, below) in enumerate(pairwise(lines)):
        numbers, answers = KEY_NUMBERS.match(above), KEY_ANSWERS.match(below)
        if not (numbers and answers):
            continue
        labels, values = _cells(numbers.group(1)), _cells(answers.group(1))
        if len(labels) == len(values) and all(LABEL.fullmatch(label) for label in labels):
            key.update(
                (label.lower(), value)
                for label, value in zip(labels, values, strict=True)
                if value not in NO_ANSWER
            )
            table_rows.update((row, row + 1))
    for row, line in enumerate(lines):
        if row in table_rows:
            continue
        marks = list(KEY_ENTRY.finditer(line))
        for index, mark in enumerate(marks):
            end = marks[index + 1].start() if index + 1 < len(marks) else len(line)
            value = line[mark.end() : end].strip(" |;,")
            if value not in NO_ANSWER:
                key.setdefault(mark.group(1).lower(), value)
    return key


def _cells(row):
    """A table row's cells: split at "|" when the row has them, else at spaces."""
    if "|" in row:
        return [cell.strip() for cell in row.strip(" |").split("|")]
    return row.split()


def _key_section(source_text):
    """(where the answer key starts, number -> answer); (len, {}) when there is none.

    The last heading followed by entries wins, so a stray "Answers" line between the
    questions is never mistaken for the key.
    """
    for heading in reversed(list(KEY.finditer(source_text))):
        key = answer_key(source_text[heading.end() :])
        if key:
            return heading.start(), key
    return len(source_text), {}


def extract_numbered(source_text):
    """Every numbered exercise ``source_text`` prints, with its offsets in that text."""
    body_end, key = _key_section(source_text)
    body = source_text[:body_end]
    matches = list(NUMBER.finditer(body))
    heading = SECTION.search(body)
    result = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        block = body[match.end() : end].strip()
        if (
            match.group(1)[0].isdigit()
            and "?" not in block
            and not (heading and heading.start() < match.start())
        ):
            continue
        answer = None
        answer_mark = ANSWER.search(block)
        if answer_mark:
            answer = block[answer_mark.end() :].strip() or None
            block = block[: answer_mark.start()].rstrip()
        choice_marks = list(CHOICE.finditer(block))
        choices = [
            block[
                m.end() : choice_marks[i + 1].start()
                if i + 1 < len(choice_marks)
                else len(block)
            ].strip()
            for i, m in enumerate(choice_marks)
        ]
        prompt = block[: choice_marks[0].start()].strip() if choice_marks else block
        location = match.group(1).strip()
        if answer is None:
            answer = key.get(LABEL.search(location).group().lower())
        item = {
            **classify(prompt, choices, answer),
            "prompt": prompt,
            "choices": choices,
            "answer": answer,
            "location": location,
            "rubric": [],
            "quote_start": match.start(1),
            "quote_end": match.end() + len(body[match.end() : end].rstrip()),
        }
        if prompt and exact(item, source_text):
            item["quote_hash"] = quote_hash(prompt, choices, answer)
            result.append(item)
    return result


def without_answers(pages):
    """A file's ``pages`` without the answers :func:`extract_numbered` would read from
    them: each "Answer:" up to the next question, and the answer key (#279). The pages
    are read as one text, so an answer may run onto the next page."""
    document = "\n".join(pages)
    body_end = _key_section(document)[0]
    starts = [match.start() for match in NUMBER.finditer(document, 0, body_end)] + [body_end]
    cuts, cursor = [], 0
    for mark in ANSWER.finditer(document, 0, body_end):
        if mark.start() >= cursor:
            cursor = starts[bisect_right(starts, mark.start())]
            cuts.append((mark.start(), cursor))
    cuts.append((body_end, len(document)))
    result, offset = [], 0
    for page in pages:
        end, kept, at = offset + len(page), [], offset
        for start, stop in cuts:
            start, stop = max(start, at), min(stop, end)
            if start < stop:
                kept.append(document[at:start])
                at = stop
        result.append("".join(kept) + document[at:end])
        offset = end + 1
    return result


def document_text(pages):
    """A file's pages as one text, without the page numbers printed at a page's edge,
    and the offset where each page starts in it."""
    parts, starts, offset = [], [], 0
    for number, page in enumerate(pages, start=1):
        lines = page.splitlines()
        while lines and _furniture(lines[0], number):
            lines.pop(0)
        while lines and _furniture(lines[-1], number):
            lines.pop()
        starts.append(offset)
        parts.append("\n".join(lines))
        offset += len(parts[-1]) + 1
    return "\n".join(parts), starts


def _furniture(line, number):
    return not line.strip() or bool(FURNITURE.match(line)) or line.strip() == str(number)


def extract_document(pages):
    """Every numbered exercise of a whole file; ``page`` is the 1-based page it starts on."""
    document, starts = document_text(pages)
    return [
        {**item, "page": bisect_right(starts, item["quote_start"])}
        for item in extract_numbered(document)
    ]


def file_documents(db, course_id, file_names):
    """File name -> its ``document_text``: what a private exercise must still quote."""
    if not file_names:
        return {}
    pages = defaultdict(list)
    rows = db.execute(
        text(
            "SELECT file_name, text FROM sources WHERE course_id=:course_id "
            "AND file_name IN :names ORDER BY file_name, page"
        ).bindparams(bindparam("names", expanding=True)),
        {"course_id": course_id, "names": sorted(file_names)},
    )
    for row in rows:
        pages[row.file_name].append(row.text)
    return {name: document_text(texts)[0] for name, texts in pages.items()}


def store_private(db, course_id, file_name, owner_id):
    """Quote every numbered exercise of one file of the owner's material.

    Model-free and idempotent: an exercise's ID comes from its page and its words, so
    a rerun inserts only what is new and keeps what the learner removed on review.
    """
    owner = db.scalar(text("SELECT owner_id FROM courses WHERE id=:id"), {"id": course_id})
    if owner != owner_id:
        raise LookupError("Source not found")
    pages = db.execute(
        text(
            "SELECT id, page, text FROM sources WHERE course_id=:course_id "
            "AND file_name=:file_name ORDER BY page"
        ),
        {"course_id": course_id, "file_name": file_name},
    ).mappings().all()
    items = extract_document([page["text"] for page in pages])
    if not items:
        return []

    candidates = []
    for item in items:
        page = pages[item["page"] - 1]
        identifier = str(uuid5(NAMESPACE_URL, page["id"] + ":" + item["quote_hash"]))
        candidates.append((identifier, page, item))
    candidate_ids = list({identifier for identifier, _, _ in candidates})

    lookup_stmt = text("SELECT id FROM exercises WHERE id IN :ids").bindparams(
        bindparam("ids", expanding=True)
    )
    existing: set[str] = set()
    for start in range(0, len(candidate_ids), 500):
        existing.update(
            db.scalars(lookup_stmt, {"ids": candidate_ids[start : start + 500]})
        )

    page_hashes = {}
    insert_rows = []
    for identifier, page, item in candidates:
        if identifier in existing:
            continue
        existing.add(identifier)
        if page["id"] not in page_hashes:
            page_hashes[page["id"]] = hashlib.sha256(page["text"].encode()).hexdigest()
        insert_rows.append(
            {
                **item,
                "id": identifier,
                "source_id": page["id"],
                "page": page["page"],
                "owner_id": owner_id,
                "source_hash": page_hashes[page["id"]],
                "choices": json.dumps(item["choices"], ensure_ascii=False),
            }
        )

    if insert_rows:
        db.execute(
            text(
                "INSERT INTO exercises (id,origin,source_id,page,owner_id,type,prompt,choices,answer,"
                "location,quote_hash,source_hash,quote_start,quote_end,license,difficulty,"
                "bloom_level,verification_status) "
                "VALUES (:id,'user_material',:source_id,:page,:owner_id,:type,:prompt,:choices,:answer,"
                ":location,:quote_hash,:source_hash,:quote_start,:quote_end,'private',:difficulty,"
                ":bloom_level,'verified')"
            ),
            insert_rows,
        )

    return [
        {**item, "id": identifier, "source_id": page["id"], "page": page["page"]}
        for identifier, page, item in candidates
    ]
