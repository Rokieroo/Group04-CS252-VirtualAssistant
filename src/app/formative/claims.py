"""Offline comparison of two short EN/VI statements: shared ideas and contradictions (#632).

A statement becomes an ordered list of units: stemmed content words, with synonyms folded
together and function words dropped. These are cautious surface rules, not understanding: they
say "contradicts" for a changed number, a negation on a different word, an opposite direction,
two ideas that traded places, or one word replaced inside a near copy. A correct answer that
happens to look like one of those is left to the model check when there is one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from functools import lru_cache

from app.formative.text import NEGATION_TOKENS, normalize_for_match, word_set

_TOKEN_RE = re.compile(
    r"(?P<complexity>\b(?:o|theta|omega)\((?:[^()]|\([^()]*\))*\))"
    r"|(?P<number>\d+(?:[.,]\d+)*%?)"
    r"|(?P<word>[^\W\d_]+\d*)"
    r"|(?P<stop>[.;:,!?](?=\s|$))"
)

# Closed classes only (articles, pronouns, prepositions, auxiliaries, conjunctions, light verbs).
_FUNCTION_WORDS = word_set(
    "a an the this that these those it its they their them he she we you your our own each every",
    "any some such other of in on at by for with from to into onto over under out up down off as",
    "than between among inside within during around about against per via through is are was were",
    "be been being am do does did done has have had can could will would shall should may might",
    "must and or but so if then else when whenever while where which who whom whose what why how",
    "because since therefore thus although though however also too very just only both all there",
    "here get gets got become becomes make makes made let lets give gives given put puts take",
    "takes taken use uses used using go goes going run runs happen happens thing things something way",
    "là có được bị và của cho trong với khi thì mà nên vì để bằng mỗi các những một mọi ở tại",
    "theo từ đến vào ra lên xuống thể đó này kia ấy đây nào gì sao còn cũng đều sẽ đã đang nếu",
    "hoặc hay do bởi nhờ nó chúng họ ta bạn mình cả chỉ rất rồi lại nữa càng như việc sự",
    "luôn dù bao nhiêu làm giúp phải cần roughly approximately nearly khoảng",
)
_CONNECTIVES = _FUNCTION_WORDS - word_set(
    "a an the of and or both all each every own any some các những một của và hoặc",
)
_DIRECTION_WORDS = {"to": "→", "into": "→", "thành": "→", "sang": "→"}
_CLAUSE_BREAKS = word_set("and but while so because và nhưng còn nên vì thì")
_NUMBER_WORDS = {
    word: str(value)
    for value, words in enumerate(
        ("two hai", "three ba", "four bốn", "five", "six sáu", "seven bảy", "eight tám", "nine chín", "ten mười"),
        start=2,
    )
    for word in words.split()
}
_NUMBER_WORDS["zero"] = "0"
_PASSIVE_RE = re.compile(
    r"\b(?:is|are|was|were|be|been|being)\s+(?:\w+\s+)?\w+(?:ed|en)\b|\bby\b|\b(?:được|bị|bởi)\b"
)
_FRONTED = word_set("if when whenever because since by with while given nếu khi vì do nhờ với")
_KHONG_NOUNS = frozenset({"gian", "khí", "trung"})  # "không gian" is "space", not a negation
_NEGATION_SCOPE = 2  # content words a negation reaches within its clause

# Synonyms, folded after stemming. Only words that can replace each other in a sentence:
# two ideas a question may contrast (key and value, process and thread) never share a group.
_SYNONYMS = (
    ("half", "halve", "in two", "50%", "1/2", "một nửa", "chia đôi", "phân nửa"),
    ("discard", "eliminate", "remove", "delete", "drop", "throw away", "skip", "loại bỏ", "loại", "bỏ đi", "bỏ qua", "xóa"),
    ("reduce", "decrease", "shrink", "narrow", "fall", "giảm", "thu hẹp"),
    ("increase", "grow", "rise", "tăng", "tăng lên"),
    ("divide", "split", "partition", "chia", "phân chia"),
    ("compare", "comparison", "so sánh", "đối chiếu"),
    ("step", "iteration", "round", "bước", "lần lặp", "lần so sánh", "mỗi lần"),
    ("sorted", "ordered", "ascending", "in order", "đã sắp xếp", "sắp xếp", "có thứ tự", "tăng dần"),
    ("array", "list", "sequence", "search space", "range", "mảng", "danh sách", "dãy", "không gian tìm kiếm", "khoảng tìm kiếm"),
    ("binary search", "tìm kiếm nhị phân"),
    ("o(logn)", "logarithmic", "logarit"),
    ("o(n)", "linear time", "thời gian tuyến tính"),
    ("o(1)", "constant time", "thời gian hằng số"),
    ("o(n^2)", "quadratic time"),
    ("quadratic", "bậc hai"),
    ("time", "worst-case", "worst case", "runtime", "thời gian", "độ phức tạp", "trường hợp xấu nhất"),
    ("middle", "midpoint", "center", "giữa", "trung điểm"),
    ("require", "need", "yêu cầu", "đòi hỏi", "cần"),
    ("store", "keep", "hold", "save", "lưu", "chứa", "giữ"),
    ("collision", "collide", "clash", "va chạm", "đụng độ"),
    ("bucket", "slot", "ô", "ngăn"),
    ("linked list", "chaining", "danh sách liên kết", "chuỗi liên kết"),
    ("hash table", "hash map", "bảng băm"),
    ("hash function", "hàm băm"),
    ("merge", "combine", "trộn", "gộp", "kết hợp"),
    ("recursive", "recursion", "đệ quy"),
    ("item", "element", "phần tử"),
    ("fast", "quick", "speed", "nhanh"),
    ("slow", "chậm"),
    ("stop", "prevent", "avoid", "ngăn chặn", "tránh"),
    ("last", "most recent", "latest", "gần nhất"),
    ("large", "big", "great", "lớn", "lớn hơn"),
    ("small", "little", "less", "nhỏ", "nhỏ hơn", "bé hơn"),
    ("distinct", "different", "phân biệt", "khác nhau"),
    ("reference", "point", "tham chiếu", "trỏ"),
)
# General opposites, by direction or quantity.
_OPPOSITES = (
    (("add", "insert", "thêm", "chèn"), ("discard",)),
    (("increase", "double"), ("reduce", "half")),
    (("fast",), ("slow",)),
    (("large", "more", "nhiều hơn"), ("small", "fewer", "ít hơn")),
    (("most",), ("least",)),
    (("first", "đầu tiên"), ("last", "cuối cùng")),
    (("last",), ("least recent", "earliest", "oldest", "lâu nhất")),
    (("before", "trước"), ("after", "sau")),
    (("left", "bên trái"), ("right", "bên phải")),
    (("maximum", "highest", "lớn nhất"), ("minimum", "lowest", "nhỏ nhất")),
    (("sorted",), ("unsorted", "unordered", "chưa sắp xếp", "ngẫu nhiên")),
    (("positive", "dương"), ("negative", "âm")),
    (("đồng biến",), ("nghịch biến",)),
    (("tỉ lệ thuận", "directly"), ("tỉ lệ nghịch", "inversely")),
    (("sum", "tổng"), ("difference", "hiệu")),
    (("same", "giống nhau"), ("distinct",)),
    (("even", "chẵn"), ("odd", "lẻ")),
    (("always",), ("sometimes",)),
)


@dataclass(frozen=True)
class Claim:
    units: tuple[str, ...]  # content units in order, repeats included
    negated: dict[str, set[bool]]  # whether each unit is used negated, plainly, or both
    numbers: frozenset[str]
    order: tuple[str, ...]  # the units with the direction words between them
    has_connective: bool  # a word that only a sentence needs
    shape: tuple[bool, bool]  # passive voice, subordinate clause first


def _stem(word: str) -> str:
    if not word.isascii() or word.isdigit():
        return word
    for _ in range(2):
        cut = re.sub(r"(?:iers?|ies|ied|ing|ed|es|ly|(?<!s)s|y|e)$", "", word)
        if len(cut) < 3:
            break
        word = cut
    cut = re.sub(r"ers?$", "", word)
    return cut if len(cut) >= 4 else word


def _tokens(text: str) -> list[tuple[str, str]]:
    # "don't" is one negation; other apostrophes only split words.
    clean = re.sub(r"(?<=n)'(?=t\b)", "", normalize_for_match(text))
    out = []
    for match in _TOKEN_RE.finditer(clean):
        kind, value = match.lastgroup or "", match.group()
        if kind == "complexity":
            value = re.sub(r"[\s*]+|(?<=log)2", "", value)
        elif kind == "number":
            # "1,000,000" and "1000000", "9,8" and "9.8" are the same number.
            grouped = re.fullmatch(r"[1-9]\d{0,2}(?:[.,]\d{3})+%?", value)
            value = re.sub(r"[.,]", "" if grouped else ".", value)
        out.append((kind, value))
    return out


def _phrase(text: str) -> tuple[str, ...]:
    return tuple(_stem(value) for _, value in _tokens(text)) or (text,)


@lru_cache(maxsize=1)
def _phrases() -> dict[tuple[str, ...], str]:
    return {_phrase(p): _stem(group[0]) for group in _SYNONYMS for p in group}


_LONGEST_PHRASE = 4


def parse_claim(text: str) -> Claim:
    tokens = _tokens(text)
    stems = [_stem(value) for _, value in tokens]
    phrases = _phrases()
    units: list[str] = []
    order: list[str] = []
    negated: dict[str, set[bool]] = {}
    numbers: set[str] = set()
    scope = 0
    i = 0
    while i < len(tokens):
        kind, value = tokens[i]
        following = stems[i + 1] if i + 1 < len(tokens) else ""
        if value in NEGATION_TOKENS and not (value == "không" and following in _KHONG_NOUNS):
            scope = _NEGATION_SCOPE
            i += 1
            continue
        size, unit = 1, stems[i]
        for length in range(min(_LONGEST_PHRASE, len(tokens) - i), 0, -1):
            found = phrases.get(tuple(stems[i : i + length]))
            if found is not None:
                size, unit = length, found
                break
        else:
            if kind == "stop" or value in _CLAUSE_BREAKS:
                scope = 0
            if value in _DIRECTION_WORDS:
                order.append(_DIRECTION_WORDS[value])
            if kind == "stop" or value in _FUNCTION_WORDS or (kind == "word" and len(value) < 2):
                i += 1
                continue
            unit = _NUMBER_WORDS.get(value, unit)
        if kind in {"number", "complexity"} or unit.isdigit() or unit.startswith("o("):
            numbers.add(unit)
        units.append(unit)
        order.append(unit)
        negated.setdefault(unit, set()).add(scope > 0)
        scope = max(0, scope - 1)
        i += size
    return Claim(
        units=tuple(units),
        negated=negated,
        numbers=frozenset(numbers),
        order=tuple(order),
        has_connective=any(value in _CONNECTIVES for _, value in tokens),
        shape=(
            bool(_PASSIVE_RE.search(normalize_for_match(text))),
            bool(tokens) and tokens[0][1] in _FRONTED,
        ),
    )


@lru_cache(maxsize=1)
def _opposites() -> list[list[list[str]]]:
    return [[[_joined(parse_claim(p)) for p in side] for side in sides] for sides in _OPPOSITES]


def _joined(claim: Claim) -> str:
    return f" {' '.join(claim.units)} "


def _takes_opposite_side(statement: Claim, reference: Claim) -> bool:
    texts = _joined(statement), _joined(reference)
    for sides in _opposites():
        said, meant = ([any(p in text for p in side) for side in sides] for text in texts)
        if said.count(True) == 1 and meant == said[::-1]:
            return True
    return False


def _swaps_two_ideas(statement: Claim, reference: Claim) -> bool:
    """True when the shared units read B..x..C in one text and C..x..B in the other.

    A passive sentence or a clause moved to the front does the same without changing the
    meaning, so texts of different shape are not compared."""
    if statement.shape != reference.shape:
        return False
    a = [u for u in statement.order if u in reference.order]
    b = [u for u in reference.order if u in statement.order]
    first_uses = list(dict.fromkeys(a)), list(dict.fromkeys(b))
    return _is_exchange(a, b) or _is_exchange(*first_uses)


def _is_exchange(a: list[str], b: list[str]) -> bool:
    while a and b and a[0] == b[0]:
        a, b = a[1:], b[1:]
    while a and b and a[-1] == b[-1]:
        a, b = a[:-1], b[:-1]
    n = len(a)
    return any(
        a[:p] == b[n - p :] and a[n - q :] == b[:q] and a[p : n - q] == b[q : n - p]
        for p in range(1, n)
        for q in range(1, n - p)
    )


def _replaces_one_word(statement: Claim, reference: Claim) -> bool:
    matcher = SequenceMatcher(None, reference.units, statement.units, autojunk=False)
    ops = matcher.get_opcodes()
    kept = sum(i2 - i1 for tag, i1, i2, _, _ in ops if tag == "equal")
    if kept < 0.75 * len(reference.units):
        return False
    return any(
        tag == "replace"
        and i2 - i1 == j2 - j1 == 1
        and reference.units[i1] not in statement.units
        and statement.units[j1] not in reference.units
        for tag, i1, i2, j1, j2 in ops
    )


def contradicts(statement: str, reference: str) -> bool:
    """True when ``statement`` looks like ``reference`` with its meaning changed."""
    mine, theirs = parse_claim(statement), parse_claim(reference)
    return bool(
        mine.numbers - theirs.numbers
        or any(
            not uses <= theirs.negated[unit]
            for unit, uses in mine.negated.items()
            if unit in theirs.negated
        )
        or _takes_opposite_side(mine, theirs)
        or _swaps_two_ideas(mine, theirs)
        or _replaces_one_word(mine, theirs)
    )


def shared_units(a: str, b: str) -> set[str]:
    return set(parse_claim(a).units) & set(parse_claim(b).units)


def share_known(text: str, source: str) -> float:
    """Part of ``text``'s units that ``source`` also has (1.0 when it brings nothing new)."""
    units = set(parse_claim(text).units)
    return len(units & set(parse_claim(source).units)) / len(units) if units else 1.0


__all__ = ["contradicts", "parse_claim", "share_known", "shared_units"]
