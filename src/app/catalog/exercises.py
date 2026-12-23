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
from collections import Counter, defaultdict, deque
from itertools import pairwise
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import bindparam, text

from app.catalog.requote import match_quotes, once_per_page

# Line starts below skip spaces only, never line breaks: "^\s*" would rescan every blank
# line of a run from each of them.
# A numbered question at the start of a line: "Câu 1", "Câu 1:Tính", "Câu hỏi 2 :",
# "Bài tập 2.3:", "Exercise 4", "Q1.", "Q.1", "1/", "1a)", "2.", "2.Tìm". Lettered parts
# ("a)", "b.") stay inside the question they belong to. Decimals ("1.5"), fractions ("2/3"),
# dates ("1/12/2026"), and prose ("Q1 revenue") are excluded.
NUMBER = re.compile(
    r"(?im)^[^\S\n]*("
    r"(?:câu(?:[^\S\n]+hỏi)?|bài(?:[^\S\n]+tập)?|exercise|problem|question)[^\S\n]*"
    r"\d+(?:\.\d+)*[a-z]?(?:[^\S\n]?[:)/]|\.(?!\d)|(?=\s))"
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
# What an unlabelled item asks for, when it has no "?". A verb counts where a clause starts:
# "Linked list" and "Software design" are topics. Words that also begin the name of a topic
# need more: "List the steps" but not "List comprehension", "Tìm x" but not "Tìm kiếm".
_TASK = re.compile(
    r"(?i)[=∑∫^]|<=|>=|\bO\s*\(|\bf\s*\("
    r"|(?:^|[.:;,!\n]\s*|\b(?:hãy|em|và|rồi|please|and|then|[a-z]+ly)\s+)(?:"
    r"(?:compute|calculate|solve|find|prove|explain|describe|compare|contrast|analy[sz]e"
    r"|define|identify|determine|evaluate|write|implement|construct|convert|verify|derive"
    r"|choose|draw|distinguish|justify|summari[sz]e"
    r"|(?:show|state|list|design|trace|sketch|give|name|select)(?=\s+(?:the|an?|all|any|each"
    r"|every|some|one|two|three|four|five|\d+|your|that|how|why|what|whether)\b)"
    r"|tính(?! (?:chất|năng|toán)\b)|giải(?! (?:thuật|pháp|tích)\b)|tìm(?! (?:hiểu|kiếm)\b)"
    r"|lập(?! (?:trình|lịch)\b)|sắp xếp(?! (?:nổi bọt|chèn|nhanh|trộn|chọn|vun đống)\b)"
    r"|chứng minh|chứng tỏ|mô tả|so sánh|phân tích|trình bày|viết|cài đặt|thiết kế|xác định"
    r"|đánh giá|cho|nêu|chọn|vẽ|phân biệt|liệt kê|kể tên|định nghĩa|phát biểu|biểu diễn"
    r"|xây dựng|áp dụng)\b)"
    r"|\b(?:(?:what|which|why|how|when|where)\s+(?:is|are|was|were|does|do|did|can|could|would"
    r"|will|should|has|have|many|much)|vì sao|tại sao|như thế nào|thế nào là|là gì|bao nhiêu)\b"
)
# A line of a table of contents: "Mảng ........ 7". "5 ..... 7" is a blank to fill in.
_CONTENTS_LINE = re.compile(
    r"[^\W\d]\)?[^\S\n]*(?:\.{4,}|…{2,}|(?:\.[^\S\n]){4,})[^\S\n]*\d{1,4}[^\S\n]*$"
)
# The next part of an exam or book, or its end: printed below a question, but no part of it.
# An English question may have a "Part II" of its own, so there it must be the last line.
_PART = re.compile(
    r"(?m)^[^\S\n]*(?:"
    r"(?:(?:PHẦN|Phần)[^\S\n]+[IVX]+|(?:MÃ ĐỀ|Mã đề|CHƯƠNG|Chương)[^\S\n]+\d+)\b(?![^\S\n]+[a-zđ])"
    r"|(?:PART|Part|SECTION|Section)[^\S\n]+[IVX]+\b(?=[^\n]*\Z)"
    r"|(?:PHẦN[^\S\n]+)?(?:(?:[IVX]+|[A-D]|\d)[.):]?[^\S\n]*)?(?:TRẮC NGHIỆM|TỰ LUẬN)\b"
    r"|(?:[-–—*=_.]+[^\S\n]*)?(?i:hết|the end|end of (?:exam|test|paper))"
    r"[^\S\n]*(?:[-–—*=_.]+[^\S\n]*)?$)"
)
# "Đáp án: B" or "Lời giải" on a line of its own, or, capitalized, after the last option of
# a line.
ANSWER = re.compile(
    r"(?m)^[^\S\n]*(?i:answer|đáp án|solution|lời giải)(?:\s*[:.]|[^\S\n]*$)\s*"
    r"|(?<=\s)(?:Answer|ANSWER|Đáp án|ĐÁP ÁN)\s*:\s*"
)
# The answer key printed after the questions: under a heading of its own ("ĐÁP ÁN PHẦN I"),
# or beginning on its line ("Đáp án: 1A 2B").
KEY = re.compile(
    r"(?im)^[^\S\n]*(?:bảng\s+)?(?:đáp án|answer key|answers)(?:"
    r"(?:[^\S\n]+(?:đề|mã đề|phần|chương|môn|chi tiết|tham khảo|trắc nghiệm|for|to)\b[^\n:]{0,60})?"
    r"[^\S\n]*(?::[^\S\n]*)?$"
    r"|(?:[^\S\n]*:)?[^\S\n]*(?=(?:\d+[^\S\n]*[.:)\-–]?[^\S\n]*[A-H]\b[\s,;|]*){2}))"
)
# A line of a key that prints only numbers and letters: "1A 2B 3C".
_COMPACT_KEY = re.compile(r"(?:\d+[^\S\n]?[A-Ha-h](?:[\s,;|]+|$)){2,}")
# One key entry: "1. B", "Câu 2:C", "3) 12", "4/ B", "Q5: B", "1a | True"; several may share
# a line. The answer itself may be "3.14" or "1/2".
KEY_ENTRY = re.compile(
    r"(?i)(?:^|(?<=\s)|(?<=\|))(?:(?:câu(?:\s+hỏi)?|bài|exercise|question|q\.?)\s*)?"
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
# "A. x", "A) x", "(A) x" or "A.x"; the "A." of "A.B. Smith" is an initial.
_CHOICE_CANDIDATE = re.compile(
    r"(?m)(?:^[^\S\n]*|(?<=\s))\(?([A-Ha-h])[.)](?:\s+|(?=[^\s.)])(?![^\W\d_]\.))"
)
# "a) x  b) y" is a list of tasks, or of options: options when the answer is one of the
# letters, or when the question says to pick one.
_LETTER = re.compile(r"(?i)\(?[a-h][.)]?")
_PICK_ONE = re.compile(
    r"(?i)\b(?:(?:choose|select|pick|circle) (?:the|one)|khoanh"
    r"|chọn (?:câu|đáp án|phương án|phát biểu|khẳng định|kết quả|ý|một))\b"
    r"|\b(?:which|nào (?:sau đây|dưới đây|đúng|sai|là))\b[^\n]*\?\s*$"
)
_TRUE_FALSE = re.compile(r"(?i)\bđúng\b.{0,30}\bsai\b|\btrue\b.{0,30}\bfalse\b")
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
        if _COMPACT_KEY.fullmatch(line):
            for number, letter in re.findall(r"(\d+)\s?([A-Ha-h])", line):
                key.setdefault(number, letter)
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


def _answer_keys(source_text):
    """(start, end, number -> answer) of each answer key the file prints.

    A file may print one per chapter or exam. A key's first entry answers a question above
    it (the last key's: any entry), so a stray "Answers" line between questions is no key.
    A key goes on until a question with options of its own whose number is new, or that the
    key has answered: the next chapter.
    """
    headings = list(KEY.finditer(source_text))
    if not headings:
        return []
    ends = [heading.start() for heading in headings[1:]] + [len(source_text)]
    entries = [
        answer_key(source_text[heading.end() : end])
        for heading, end in zip(headings, ends, strict=True)
    ]
    last = max((index for index, key in enumerate(entries) if key), default=None)
    questions = list(NUMBER.finditer(source_text))
    stops = [question.start() for question in questions[1:]] + [len(source_text)]
    keys, asked, at, end = [], set(), 0, 0
    for index, heading in enumerate(headings):
        if heading.start() < end or not entries[index]:
            continue
        while at < len(questions) and questions[at].start() < heading.start():
            asked.add(_whole(_label(questions[at])))
            at += 1
        numbers = [_whole(label) for label in entries[index]]
        if index == last:
            if asked and asked.isdisjoint(numbers):
                continue
        elif numbers[0] not in asked:
            continue
        answered = set()
        while at < len(questions):
            label = _label(questions[at])
            if (label in answered or _whole(label) not in asked) and _find_choice_marks(
                source_text[questions[at].end() : stops[at]]
            ):
                break
            answered.add(label)
            at += 1
        end = questions[at].start() if at < len(questions) else len(source_text)
        keys.append((heading.start(), end, answer_key(source_text[heading.end() : end])))
        asked = set()
    return keys


def _label(question):
    return LABEL.search(question.group(1)).group().lower()


def _whole(label):
    """The question a lettered one is part of: "1a" -> "1"."""
    return label.rstrip("abcdefghijklmnopqrstuvwxyz")


def _find_choice_marks(block, letters="ABCDEFGH"):
    """The A, B, C... marks of a block's choices: one per line, inline, or a mix of both."""
    breaks = [found.start() for found in re.finditer("\n", block)]
    marks, apart = defaultdict(list), defaultdict(list)  # letter -> its marks, in order

    def before(mark):
        return block[max(0, mark.start() - 2) : mark.start()]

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
    for start in marks[letters[0]]:
        if not set_apart(start) and before(start)[0] not in "?:":
            continue
        run, wrapped = [start], 0
        for letter in letters[1:]:
            end = run[-1].end()
            # The initial in "A. J. B. Smith" never wins over a "B." that is set apart.
            following = after(apart[letter], end)
            if following is None:
                following = after(marks[letter], end)
                if following is None:
                    break
                if bisect_left(breaks, end) != bisect_left(breaks, following.start(1)):
                    # On a later line, inside a sentence: only long options that run on
                    # one after the other do that, and then all of A to D are there.
                    if len(run) >= 4 or (len(run) > 1 and set_apart(run[1])):
                        break
                    wrapped = wrapped or len(run)
            run.append(following)
        if wrapped and len(run) < 4:
            run = run[:wrapped]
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


def _split_choices(block, answer):
    """(the question, its options) as ``block`` prints them; no options when it has none."""
    marks = _find_choice_marks(block)
    if not marks and (marks := _find_choice_marks(block, "abcdefgh")):
        question = block[: marks[0].start()][-300:]  # what is asked stands next to the options
        parts = [block[mark.end() : mark.end() + 80] for mark in marks]
        if not (answer and _LETTER.fullmatch(answer.strip().splitlines()[0])) and (
            not _PICK_ONE.search(question)
            or _TRUE_FALSE.search(question)
            or any(_TASK.match(part) for part in parts)
        ):
            return block, []
    if not marks:
        return block, []
    last = marks[-1].end()
    line_end = block.find("\n", last)
    if (
        line_end == -1
        or "\n" in block[marks[0].start(1) : last]
        or block[line_end:].lstrip()[:1].islower()  # the last option goes on
    ):
        line_end = len(block)
    ends = [mark.start() for mark in marks[1:]] + [line_end]
    choices = []
    for mark, end in zip(marks, ends, strict=True):
        choice = block[mark.end() : end].strip()
        # Table cells and tabs are read as "A. x | B. y"; "|x|" keeps its bars.
        if choice.endswith(" |") and choice.count("|") % 2:
            choice = choice[:-2].rstrip()
        choices.append(choice)
    return block[: marks[0].start()].strip(), choices


def extract_numbered(source_text):
    """Every numbered exercise ``source_text`` prints, with its offsets in that text."""
    source_text = unicodedata.normalize("NFC", source_text)
    collapsed = collapse(source_text)
    sections = _sections(source_text)
    result, start = [], 0
    for key_start, key_end, key in [*_answer_keys(source_text), (len(source_text), None, {})]:
        for item in _questions(source_text, start, key_start, key, sections):
            if item["prompt"] and quoted_in(item, collapsed):
                item["quote_hash"] = quote_hash(item["prompt"], item["choices"], item["answer"])
                result.append(item)
        start = key_end
    return result


def _questions(source_text, start, stop, key, sections):
    """The exercises between two offsets, answered by the key printed below them."""
    matches = list(NUMBER.finditer(source_text, start, stop))
    if not matches:
        return []
    ends = [match.start() for match in matches[1:]] + [stop]
    headings, kinds = sections
    # With "Câu 1" questions in the file, the key answers those: a bare "1." it also
    # matches is a chapter heading, not a question.
    labelled = any(not match.group(1)[0].isdigit() for match in matches)
    items = []
    for match, end in zip(matches, ends, strict=True):
        block = source_text[match.end() : end]
        if part := _PART.search(block):
            block = block[: part.start()]
        quote_end = match.end() + len(block.rstrip())
        block, answer = block.strip(), None
        if answer_mark := ANSWER.search(block):
            answer = block[answer_mark.end() :].strip() or None
            block = block[: answer_mark.start()].rstrip()
        printed = key.get(_label(match))
        prompt, choices = _split_choices(block, answer or printed)
        above = bisect_right(headings, match.start())
        items.append(
            {
                "prompt": prompt,
                "choices": choices,
                "answer": answer,
                "location": match.group(1).strip(),
                "rubric": [],
                "quote_start": match.start(1),
                "quote_end": quote_end,
                "label": _label(match),
                "bare": match.group(1)[0].isdigit(),
                "section": kinds[above - 1] if above else None,
                "sure": len(choices) >= 2
                or answer is not None
                or (printed is not None and not labelled),
            }
        )
    kept = [
        item
        for item in _asking(items)
        if not _CONTENTS_LINE.search(item["prompt"].split("\n", 1)[0])
    ]
    _attach(key, kept)
    return [
        {
            **classify(item["prompt"], item["choices"], item["answer"]),
            **{name: item[name] for name in _ITEM},
        }
        for item in kept
    ]


_ITEM = ("prompt", "choices", "answer", "location", "rubric", "quote_start", "quote_end")


def _asking(items):
    """``items`` without the numbered lists that ask nothing: an agenda, rules, references.

    "Câu 1" is always a question, and so is an item with options or an answer, or one under
    a heading such as "Exercises". Any other list counts when at least half of it asks.
    """
    kept, run = [], []

    def close():
        asking = [_asks(item, last=item is run[-1] is not run[0]) for item in run]
        if 2 * sum(asking) >= len(run):
            kept.extend(item for item, asks in zip(run, asking, strict=True) if asks)
        else:
            kept.extend(item for item in run if item["sure"])
        run.clear()

    for item in items:
        if not item["bare"] or item["section"] is SECTION:
            if run:
                close()
            kept.append(item)
            continue
        if run and (
            _first_number(item) - _first_number(run[-1]) not in (0, 1)
            or item["section"] is not run[-1]["section"]
        ):
            close()
        run.append(item)
    if run:
        close()
    return kept


def _first_number(item):
    return int(re.match(r"\d{1,9}", item["label"]).group())


def _asks(item, *, last):
    prompt = item["prompt"]
    if last:  # the last item of a list may run on into the text below the list
        prompt = "\n".join(prompt.split("\n", 2)[:2])
    if item["sure"] or "?" in prompt:
        return True
    return item["section"] is _AMBIGUOUS_SECTION and bool(_TASK.search(prompt))


def _attach(key, items):
    """Give each entry of the key to the one question it can belong to.

    Two parts or two versions of an exam both have a "Câu 1": a letter then answers the
    only one with options, and anything else is left unanswered rather than marked wrong.
    """
    asked = defaultdict(list)
    for item in items:
        asked[item["label"]].append(item)
    for label, answer in key.items():
        found = asked[label]
        found = [item for item in found if not item["bare"]] or found
        if len(found) > 1 and _LETTER.fullmatch(answer):
            found = [item for item in found if item["choices"]]
        if len(found) == 1 and found[0]["answer"] is None:
            found[0]["answer"] = answer


def without_answers(pages):
    """A file's ``pages`` without the answers :func:`extract_numbered` would read from
    them: each "Answer:" up to the next question, and the answer key (#279). The pages
    are read as one text, so an answer may run onto the next page."""
    pages = [unicodedata.normalize("NFC", page) for page in pages]
    document = "\n".join(pages)
    cuts, cursor = [], 0
    for key_start, key_end, _ in [*_answer_keys(document), (len(document), len(document), {})]:
        starts = [match.start() for match in NUMBER.finditer(document, cursor, key_start)]
        starts.append(key_start)
        for mark in ANSWER.finditer(document, cursor, key_start):
            if mark.start() >= cursor:
                cursor = starts[bisect_right(starts, mark.start())]
                cuts.append((mark.start(), cursor))
        cuts.append((key_start, key_end))
        cursor = key_end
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
    """A file's pages as one text, without the page numbers and the running title printed
    at a page's edge, and the offset where each page starts in it."""
    pages = [deque(unicodedata.normalize("NFC", page).splitlines()) for page in pages]
    for _ in range(3):  # a running title may have a few lines, above or below the number
        for number, lines in enumerate(pages, start=1):
            while lines and _furniture(lines[0], number):
                lines.popleft()
            while lines and _furniture(lines[-1], number):
                lines.pop()
        repeated = _drop_repeated(pages, 0, deque.popleft)
        if not _drop_repeated(pages, -1, deque.pop) and not repeated:
            break
    parts, starts, offset = [], [], 0
    for lines in pages:
        starts.append(offset)
        parts.append("\n".join(lines))
        offset += len(parts[-1]) + 1
    return "\n".join(parts), starts


def _drop_repeated(pages, edge, drop):
    """Drop the line that more than half of the pages print at this edge. The top of the
    first page keeps it: "Đề thi giữa kỳ" also says what follows."""
    lines = [
        " ".join(re.sub(rf"(?<!\d)0*{number}(?!\d)", "#", page[edge]).split()) if page else ""
        for number, page in enumerate(pages, start=1)
    ]
    line, count = Counter(lines).most_common(1)[0] if lines else ("", 0)
    if count < 2 or 2 * count <= len(pages) or sum(ch.isalpha() for ch in line) < 10:
        return False
    printed = pages[lines.index(line)][edge]
    if NUMBER.match(printed) or _CHOICE_CANDIDATE.match(printed) or re.search("[;{}<>=]", printed):
        return False  # part of a question, or of its code
    for index, page in enumerate(pages):
        if lines[index] == line and (index or edge):
            drop(page)
    return True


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
