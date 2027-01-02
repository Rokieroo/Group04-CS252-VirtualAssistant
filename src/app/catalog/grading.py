"""Mark a learner's answer against the answer the source itself prints (#115).

Nothing here writes an answer. An exercise is marked only when its source gives
a short key: an option, a number or a phrase of a few words. A longer key is a
worked solution, and proofs and programs have no single right wording, so those
are shown to the learner to compare with their own (self-check).
"""

import re
import unicodedata
from fractions import Fraction

from app.catalog.exercises import ANSWER, collapse

SHORT_KEY_WORDS = 4  # a longer key is a worked solution, not a phrase to match
NEVER_MARKED = {"proof", "code"}
MAX_NUMBER_LEN = 64
MAX_FRACTION_PART_LEN = 32
_VULGAR_FRACTIONS = {
    "½": "1/2",
    "⅓": "1/3",
    "⅔": "2/3",
    "¼": "1/4",
    "¾": "3/4",
    "⅕": "1/5",
    "⅖": "2/5",
    "⅗": "3/5",
    "⅘": "4/5",
    "⅙": "1/6",
    "⅚": "5/6",
    "⅛": "1/8",
    "⅜": "3/8",
    "⅝": "5/8",
    "⅞": "7/8",
}
_VULGAR_RE = re.compile("|".join(map(re.escape, _VULGAR_FRACTIONS)))
NUMBER = re.compile(
    r"[-+]?\d+(?:[.,]\d+)?(?:\s+\d+(?:[.,]\d+)?\s*/\s*\d+(?:[.,]\d+)?|\s*/\s*\d+(?:[.,]\d+)?)?"
)
MIXED_NUMBER = re.compile(r"([-+]?\d+)\s+(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)")
OPTION = re.compile(r"\(?([a-h])\)?[.):]?(?:\s+(.+))?")


def gradable(kind, answer):
    """True when the source's key is short enough to mark an answer against."""
    if not answer or not answer.strip() or kind in NEVER_MARKED:
        return False
    return kind in {"mcq", "numeric"} or len(answer.split()) <= SHORT_KEY_WORDS


def grade(kind, choices, answer, response):
    """True or False against the source's key; None when only self-check is possible."""
    if not gradable(kind, answer):
        return None
    if kind == "mcq":
        key = _option(choices, answer)
        if key is None:  # "B", then the reason or the next heading on the lines below
            key = _option(choices, answer.strip().splitlines()[0])
        if key is None:  # a worked solution, or an option the exam does not have
            return None
        return _option(choices, response) == key
    elif kind == "numeric":
        key = _number(answer)
        if key is not None:
            return _number(response) == key
    return _text(response) == _text(answer)


def _text(value):
    # NFC: Vietnamese keyboards may send decomposed accents.
    value = unicodedata.normalize("NFC", collapse(ANSWER.sub("", value, count=1)))
    return value.casefold().strip(" .,;:!?\"'()")


def _option(choices, value):
    """Index of the option ``value`` names, by its letter or its wording."""
    texts = [_text(c) for c in choices]
    value = _text(value)
    if value in texts:
        return texts.index(value)
    match = OPTION.fullmatch(value)
    if not match:
        return None
    index = ord(match.group(1)) - ord("a")
    wording = match.group(2)
    if index >= len(choices) or (wording and _text(wording) != texts[index]):
        return None  # "B. Manual" when B is not Manual names no single option
    return index


def _number(value):
    """The one number an answer gives, read after its last "=" ("4 x 5 = 20").

    shortcut: a comma is read as a decimal point (Vietnamese "1,2"), so "1,500"
    is 1.5; ask for a thousands separator rule if keys ever reach four digits.
    """
    cleaned = ANSWER.sub("", value, count=1).rsplit("=", 1)[-1].replace("\u2212", "-").strip()
    cleaned = _VULGAR_RE.sub(
        lambda m: f" {_VULGAR_FRACTIONS[m[0]]}" if m.start() > 0 and cleaned[m.start() - 1].isdigit() else _VULGAR_FRACTIONS[m[0]],
        cleaned,
    )
    cleaned = re.sub(r"^([-+])\s+(?=\d)", r"\1", cleaned)
    tokens = NUMBER.findall(cleaned)
    if len(tokens) != 1:
        return None  # none, or a hedge such as "20 or 30"
    raw = re.sub(r"\s+", " ", tokens[0]).strip().replace(",", ".")
    if len(raw) > MAX_NUMBER_LEN:
        return None
    try:
        mixed = MIXED_NUMBER.fullmatch(raw)
        if mixed:  # "1 1/2"; a spaced fraction such as "1 / 2" is not one
            whole_raw, num, den = mixed.groups()
            if (
                len(whole_raw) > MAX_FRACTION_PART_LEN
                or len(num) > MAX_FRACTION_PART_LEN
                or len(den) > MAX_FRACTION_PART_LEN
            ):
                return None
            whole = Fraction(whole_raw)
            frac = Fraction(num) / Fraction(den)
            return whole - frac if whole_raw.startswith("-") else whole + frac
        if re.search(r"\d\s+\d", raw):
            return None  # two numbers side by side, such as "1.5 1/2"
        compact = raw.replace(" ", "")
        if "/" in compact:
            num, den = compact.split("/", 1)
            if len(num) > MAX_FRACTION_PART_LEN or len(den) > MAX_FRACTION_PART_LEN:
                return None
            return Fraction(num) / Fraction(den)
        return Fraction(compact)
    except (ValueError, ZeroDivisionError):
        return None
