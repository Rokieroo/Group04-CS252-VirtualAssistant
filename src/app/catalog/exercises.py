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
import unicodedata
from bisect import bisect_left, bisect_right
from collections import defaultdict
from itertools import pairwise
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import bindparam, text

from app.catalog.requote import match_quotes, once_per_page

# Line starts below skip spaces only, never line breaks: "^\s*" would rescan every blank
# line of a run from each of them.
# A numbered question at the start of a line: "Câu 1", "Câu 1:Tính", "Bài tập 2.3:",
# "Exercise 4", "Q1.", "Q.1", "1/", "1a)", "2.", "2.Tìm". Lettered parts ("a)", "b.") stay
# inside the question they belong to. Decimals ("1.5"), fractions ("2/3"), dates
# ("1/12/2026"), and prose ("Q1 revenue") are excluded.
NUMBER = re.compile(
    r"(?im)^[^\S\n]*("
    r"(?:câu|bài(?:[^\S\n]+tập)?|exercise|problem|question)[^\S\n]*"
    r"\d+(?:\.\d+)*[a-z]?(?:[:)/]|\.(?!\d)|(?=\s))"
    r"|q\.?\s*\d+(?:\.\d+)*[a-z]?(?:[:)/]|\.(?!\d))|q\.\s*\d+[a-z]?(?=\s)"
    r"|\d+[a-z]?(?:[.)](?=\s|[^\W\d_])|/(?=\s*[^\d\s]))"
    r")\s*"
)
# Unambiguous exercise headings vs ambiguous "Questions" / "Câu hỏi" headings (which can
# also introduce a meeting/lecture agenda).
SECTION = re.compile(
    r"(?im)^[^\S\n]*(?:exercises|problems|bài tập|đề thi|đề kiểm tra"
    r"|bài kiểm tra|(?:mid-?term|final)?[^\S\n]*exam|quiz)\b[^\n]{0,60}$"
)
_AMBIGUOUS_SECTION = re.compile(
    r"(?im)^[^\S\n]*(?:questions|câu hỏi)\b[^\n]{0,60}$"
)
# A line that is only one of these, numbered or not, ends the exercises above it: the books
# listed below "Tài liệu tham khảo" are not questions. "Topics: sorting" is no such line.
_OTHER_SECTION = re.compile(
    r"(?im)^[^\S\n]*(?:\d+(?:\.\d+)*[.)/]?[^\S\n]*)?"
    r"(?:agenda|outline|(?:table of )?contents|announcements|summary|references|bibliography"
    r"|overview|objectives|learning materials|nội dung|mục lục|tổng quan|tổng kết"
    r"|tài liệu (?:tham khảo|học tập)|thông báo)"
    r"(?:[^\S\n]*\([^()\n]{0,60}\))?[^\S\n]*(?::[^\S\n]*)?$"
)
_EXERCISE_CUE = re.compile(
    r"(?i)(?:[=∑∫^]|<=|>=|\bO\s*\(|\bf\s*\()"
    r"|\b(?:compute|calculate|solve|find|prove|show|explain|describe|compare|contrast"
    r"|analy[sz]e|define|list|identify|determine|evaluate|write|implement|design|construct"
    r"|trace|convert|state|verify|derive|sketch|give|name|choose|select|what|which|why|how"
    r"|when|where|tính(?! (?:chất|năng|toán)\b)|giải(?! (?:thuật|pháp|tích)\b)|tìm(?! hiểu\b)"
    r"|chứng minh|chứng tỏ|giải thích|mô tả|so sánh|phân tích"
    r"|trình bày|viết|cài đặt|thiết kế|xác định|đánh giá|cho|hãy|nêu|chọn|lập"
    r"|vì sao|tại sao|như thế nào|là gì|draw|distinguish|justify|summari[sz]e"
    r"|vẽ|phân biệt|liệt kê|kể tên|định nghĩa|phát biểu|biểu diễn|sắp xếp|xây dựng|áp dụng)\b"
)
# "Đáp án: B" on a line of its own, or, capitalized, after the last option of a line.
ANSWER = re.compile(
    r"(?m)^[^\S\n]*(?i:answer|đáp án|solution|lời giải)\s*[:.]\s*"
    r"|(?<=\s)(?:Answer|ANSWER|Đáp án|ĐÁP ÁN)\s*:\s*"
)
# The answer key printed after the questions, under a heading of its own.
KEY = re.compile(r"(?im)^[^\S\n]*(?:bảng\s+)?(?:đáp án|answer key|answers)[^\S\n]*(?::[^\S\n]*)?$")
# One key entry: "1. B", "Câu 2:C", "3) 12", "4/ B", "Q5: B", "1a | True"; several may share
# a line. The answer itself may be "3.14" or "1/2".
KEY_ENTRY = re.compile(
    r"(?i)(?:^|(?<=\s)|(?<=\|))(?:(?:câu|bài|exercise|question|q\.?)\s*)?"
    r"(\d+(?:\.\d+)*[a-z]?)\s*(?:[:)|\-–]|[./](?!\d))\s*"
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
_CHOICE_CANDIDATE = re.compile(r"(?m)(?:^[^\S\n]*|(?<=\s))([A-H])[.)]\s+")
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
    return re.sub(r"\s+", " ", unicodedata.normalize("NFC", value)).strip()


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
    return quoted_in(item, collapse(source_text))


def quoted_in(item, text):
    """:func:`exact` for a source already collapsed: a whole file is collapsed only once."""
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
    end = len(source_text)
    for heading in reversed(list(KEY.finditer(source_text))):
        # What follows the next heading was read already, and had no entries.
        if key := answer_key(source_text[heading.end() : end]):
            return heading.start(), key
        end = heading.start()
    return len(source_text), {}


def _find_choice_marks(block):
    """The A, B, C... marks of a block's choices: one per line, inline, or a mix of both."""
    breaks = [found.start() for found in re.finditer("\n", block)]
    marks, apart = defaultdict(list), defaultdict(list)  # letter -> its marks, in order

    def before(mark):
        return block[max(0, mark.start(1) - 2) : mark.start(1)]

    def set_apart(mark):  # at a line start, or after a tab or a wide gap
        gap = before(mark)
        return gap.isspace() or gap[-1:] in ("", "\n", "\t")

    def after(found, end):
        index = bisect_left(found, end, key=lambda mark: mark.start())
        return found[index] if index < len(found) else None

    for mark in _CHOICE_CANDIDATE.finditer(block):
        marks[mark.group(1)].append(mark)
        if set_apart(mark):
            apart[mark.group(1)].append(mark)
    best = []
    for start in marks["A"]:
        if not set_apart(start) and before(start)[0] not in "?:":
            continue
        run = [start]
        for letter in "BCDEFGH":
            end = run[-1].end()
            # The initial in "A. J. B. Smith" never wins over a "B." that is set apart.
            following = after(apart[letter], end)
            if following is None:
                following = after(marks[letter], end)
                if following is None or bisect_left(breaks, end) != bisect_left(
                    breaks, following.start(1)
                ):  # none, or only on a later line, inside a sentence
                    break
            run.append(following)
        if len(run) >= 2 and len(run) > len(best):
            best = run
            if set_apart(start):
                break
    return best


def _sections(body):
    """(where each heading starts, what the text below it is): exercises under SECTION,
    perhaps under _AMBIGUOUS_SECTION, None otherwise. An exam's own "Câu hỏi" changes nothing."""
    found = {}
    for kind in (_AMBIGUOUS_SECTION, SECTION, _OTHER_SECTION):
        found.update((heading.start(), kind) for heading in kind.finditer(body))
    starts, sections, current = sorted(found), [], None
    for start in starts:
        if found[start] is _OTHER_SECTION:
            current = None
        elif current is not SECTION:
            current = found[start]
        sections.append(current)
    return starts, sections


def extract_numbered(source_text):
    """Every numbered exercise ``source_text`` prints, with its offsets in that text."""
    source_text = unicodedata.normalize("NFC", source_text)
    body_end, key = _key_section(source_text)
    body = source_text[:body_end]
    collapsed = collapse(source_text)
    matches = list(NUMBER.finditer(body))
    # With "Câu 1" questions in the file, the key answers those: a bare "1." it also
    # matches is a chapter heading, not a question.
    labelled = any(not match.group(1)[0].isdigit() for match in matches)
    headings, sections = _sections(body)
    result = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(body)
        block = body[match.end() : end].strip()
        answer = None
        answer_mark = ANSWER.search(block)
        if answer_mark:
            answer = block[answer_mark.end() :].strip() or None
            block = block[: answer_mark.start()].rstrip()
        choice_marks = _find_choice_marks(block)
        inline_single_line = bool(
            choice_marks
            and "\n" not in block[choice_marks[0].start(1) : choice_marks[-1].end()]
        )
        choices = []
        for i, m in enumerate(choice_marks):
            if i + 1 < len(choice_marks):
                choice_end = choice_marks[i + 1].start()
            elif inline_single_line:
                nl = block.find("\n", m.end())
                choice_end = nl if nl != -1 else len(block)
            else:
                choice_end = len(block)
            choices.append(block[m.end() : choice_end].strip())
        prompt = block[: choice_marks[0].start()].strip() if choice_marks else block
        location = match.group(1).strip()
        asks = "?" in block or len(choices) >= 2 or answer is not None
        if answer is None:
            answer = key.get(LABEL.search(location).group().lower())
            asks = asks or (answer is not None and not labelled)
        if match.group(1)[0].isdigit() and not asks:
            above = bisect_right(headings, match.start())
            section = sections[above - 1] if above else None
            if section is not SECTION and not (
                section is _AMBIGUOUS_SECTION and _EXERCISE_CUE.search(prompt)
            ):
                continue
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
        if prompt and quoted_in(item, collapsed):
            item["quote_hash"] = quote_hash(prompt, choices, answer)
            result.append(item)
    return result


def without_answers(pages):
    """A file's ``pages`` without the answers :func:`extract_numbered` would read from
    them: each "Answer:" up to the next question, and the answer key (#279). The pages
    are read as one text, so an answer may run onto the next page."""
    pages = [unicodedata.normalize("NFC", page) for page in pages]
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
        lines = unicodedata.normalize("NFC", page).splitlines()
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


def store_private(db, course_id, file_name, owner_id, *, leaving=(), drop_unprinted=False):
    """Make the stored exercises of one file of the owner's material what it prints now.

    Model-free and idempotent. A question keeps its row, and with it the learner's answers,
    review cards and removal, when it moved to another page or is read better than before
    (#626); a new one gets an ID from its page and its words. ``leaving`` are the IDs of
    pages about to be deleted, whose questions move to the page that prints them now. A row
    whose question is no longer printed goes when nothing hangs on it, or in any case with
    ``drop_unprinted``: the learner agreed to lose that work.
    """
    owner = db.scalar(text("SELECT owner_id FROM courses WHERE id=:id"), {"id": course_id})
    if owner != owner_id:
        raise LookupError("Source not found")
    leaving = set(leaving)
    rows = db.execute(
        text(
            "SELECT id, page, text FROM sources WHERE course_id=:course_id "
            "AND file_name=:file_name ORDER BY page"
        ),
        {"course_id": course_id, "file_name": file_name},
    ).mappings()
    pages = [row for row in rows if row["id"] not in leaving]
    hashes = {}
    items = []
    for item in extract_document([page["text"] for page in pages]):
        page = pages[item["page"] - 1]
        if page["id"] not in hashes:
            hashes[page["id"]] = hashlib.sha256(page["text"].encode()).hexdigest()
        items.append(
            {
                **item,
                "source_id": page["id"],
                "page": page["page"],  # the stored number: a file may not start at page 1
                "source_hash": hashes[page["id"]],
            }
        )
    # The file's own exercises, and every quote the learner removed in the course.
    stored, removed = [], set()
    for row in db.execute(
        text(
            "SELECT e.id, e.source_id, e.page, e.quote_hash, e.source_hash, e.location, "
            "e.prompt, e.choices, e.quote_start, e.quote_end, e.verification_status, s.file_name "
            "FROM exercises e JOIN sources s ON s.id=e.source_id "
            "WHERE s.course_id=:course_id AND e.owner_id=:owner_id "
            "AND (s.file_name=:file_name OR e.verification_status='rejected') "
            # Its own page number: the file's rows may already have their new ones.
            "ORDER BY e.page, e.quote_start, e.id"
        ),
        {"course_id": course_id, "owner_id": owner_id, "file_name": file_name},
    ).mappings():
        if row["file_name"] == file_name:
            stored.append({**row, "choices": json.loads(row["choices"] or "[]")})
        if row["verification_status"] == "rejected":
            removed.add(row["quote_hash"])

    printed = once_per_page(items)
    matched = match_quotes(stored, printed)
    for old, new in matched.same + matched.reread:
        printed[new]["id"] = stored[old]["id"]
    moved = [
        printed[new]
        for old, new in matched.same
        if any(stored[old][key] != printed[new][key] for key in _PLACE)
    ]
    if moved:
        db.execute(text(f"UPDATE exercises SET {_assign(_PLACE)} WHERE id=:id"), moved)
    reread = [
        {**printed[new], "choices": json.dumps(printed[new]["choices"], ensure_ascii=False)}
        for _, new in matched.reread
    ]
    if reread:
        db.execute(text(f"UPDATE exercises SET {_assign(_PLACE + _WORDS)} WHERE id=:id"), reread)
    changed = [*moved, *(printed[new] for _, new in matched.reread)]
    if changed:
        _follow(db, changed)
    unprinted = [stored[old]["id"] for old in matched.gone]
    if unprinted:
        _drop(db, unprinted, owner_id, everything=drop_unprinted)

    taken = {row["id"] for row in stored}
    fresh = []
    for index in matched.new:
        item = printed[index]
        # A row that was read differently before may have kept the ID these words would get.
        name = item["source_id"] + ":" + item["quote_hash"]
        identifier = str(uuid5(NAMESPACE_URL, name))
        while identifier in taken:
            name += "+"
            identifier = str(uuid5(NAMESPACE_URL, name))
        taken.add(identifier)
        item["id"] = identifier
        fresh.append(
            {
                **item,
                "owner_id": owner_id,
                "choices": json.dumps(item["choices"], ensure_ascii=False),
                "status": "rejected" if item["quote_hash"] in removed else "verified",
            }
        )
    if fresh:
        db.execute(
            text(
                "INSERT INTO exercises (id,origin,source_id,page,owner_id,type,prompt,choices,answer,"
                "location,quote_hash,source_hash,quote_start,quote_end,license,difficulty,"
                "bloom_level,verification_status) "
                "VALUES (:id,'user_material',:source_id,:page,:owner_id,:type,:prompt,:choices,:answer,"
                ":location,:quote_hash,:source_hash,:quote_start,:quote_end,'private',:difficulty,"
                ":bloom_level,:status)"
            ),
            fresh,
        )
    ids = {(item["source_id"], item["quote_hash"]): item["id"] for item in printed}
    return [{**item, "id": ids[item["source_id"], item["quote_hash"]]} for item in items]


# Where a quote sits, and what it says: the columns a new version of its file may change.
_PLACE = ("source_id", "page", "source_hash", "quote_start", "quote_end")
_WORDS = (
    "type", "prompt", "choices", "answer", "location", "quote_hash", "difficulty", "bloom_level",
)


def _assign(columns):
    return ", ".join(f"{column}=:{column}" for column in columns)


def _follow(db, exercises):
    """Review items repeat their exercise's words and are shown only while both agree."""
    lookup = text("SELECT DISTINCT exercise_id FROM items WHERE exercise_id IN :ids").bindparams(
        bindparam("ids", expanding=True)
    )
    ids, reviewed = [exercise["id"] for exercise in exercises], set()
    for start in range(0, len(ids), 500):
        reviewed.update(db.scalars(lookup, {"ids": ids[start : start + 500]}))
    if reviewed:
        db.execute(
            text(
                "UPDATE items SET source_id=:source_id, type=:type, prompt=:prompt, "
                "choices=:choices, answer=:answer WHERE exercise_id=:id"
            ),
            [
                {
                    **exercise,
                    "choices": json.dumps(exercise["choices"], ensure_ascii=False),
                    "answer": exercise["answer"] or "",
                }
                for exercise in exercises
                if exercise["id"] in reviewed
            ],
        )


def _drop(db, exercise_ids, owner_id, *, everything):
    """Delete exercises their file no longer prints; unless ``everything``, only those the
    learner never answered, removed or put in review."""
    unused = (
        ""
        if everything
        else " AND verification_status<>'rejected'"
        " AND NOT EXISTS (SELECT 1 FROM exercise_attempts a"
        " WHERE a.user_id=:owner_id AND a.exercise_id=exercises.id)"
        " AND NOT EXISTS (SELECT 1 FROM items i WHERE i.exercise_id=exercises.id)"
    )
    statement = text(f"DELETE FROM exercises WHERE id IN :ids{unused}").bindparams(
        bindparam("ids", expanding=True)
    )
    for start in range(0, len(exercise_ids), 500):
        ids = {"ids": exercise_ids[start : start + 500]}
        db.execute(statement, ids if everything else {**ids, "owner_id": owner_id})
