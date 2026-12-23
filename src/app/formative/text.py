"""Shared Unicode, tokenization, negation, and normalization helpers for formative checks."""

from __future__ import annotations

import re
import unicodedata

TYPOGRAPHY_TRANS = str.maketrans(
    {"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-"}
)

TOKEN_RE = re.compile(r"[a-zA-Z0-9_À-ỹ]+")
WORD_RE = re.compile(r"[^\W_]+")

NEGATION_TOKENS = frozenset(
    {
        "not",
        "never",
        "no",
        "nothing",
        "none",
        "neither",
        "nor",
        "nowhere",
        "without",
        "unable",
        "missing",
        "lacks",
        "fail",
        "fails",
        "failed",
        "cannot",
        "cant",
        "dont",
        "doesnt",
        "didnt",
        "isnt",
        "arent",
        "wasnt",
        "werent",
        "wont",
        "không",
        "chưa",
        "chẳng",
        "đâu",
        "thiếu",
    }
)

# Vietnamese compound nouns that contain "không" ("space / sky / air") without negating a claim.
_VI_NON_NEGATION_RE = re.compile(
    r"\b(?:không\s+gian|không\s+khí|không\s+trung|không\s+phận|không\s+quân)\b",
    re.IGNORECASE,
)

STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "for",
        "with",
        "on",
        "at",
        "by",
        "is",
        "are",
        "was",
        "were",
        "that",
        "this",
        "from",
        "into",
        "which",
        "when",
        "where",
        "what",
        "each",
        "only",
        "của",
        "và",
        "các",
        "một",
        "những",
        "cho",
        "trong",
        "với",
        "trên",
        "dưới",
        "khi",
        "nào",
    }
)


def word_set(*lines: str) -> frozenset[str]:
    """A closed word class written as plain lines of words."""
    return frozenset(" ".join(lines).split())


def normalize_for_match(text: str) -> str:
    """Normalize Unicode NFKC, typography, whitespace, and case for deterministic matching."""
    # NFKC expands PDF ligatures such as "ﬁ" -> "fi" and "ﬂ" -> "fl".
    nfkc = unicodedata.normalize("NFKC", text or "").translate(TYPOGRAPHY_TRANS)
    return " ".join(nfkc.split()).casefold()


def normalize_answer(text: str) -> str:
    """Normalize a learner or expected text answer for exact comparison."""
    return normalize_for_match(text).strip(" .,;:!?\"'()")


def tokenize_content(text: str) -> set[str]:
    """Return casefolded non-stopword content tokens of length >= 2."""
    nfc = unicodedata.normalize("NFC", text or "")
    return {
        tok.casefold()
        for tok in TOKEN_RE.findall(nfc)
        if len(tok) >= 2 and tok.casefold() not in STOPWORDS
    }


def tokens_match(a: str, b: str) -> bool:
    """Return True when two tokens are equal or simple English plural variants."""
    if a == b:
        return True
    return len(a) >= 4 and len(b) >= 4 and (
        a + "s" == b or b + "s" == a or a + "es" == b or b + "es" == a
    )


def has_negation(text: str) -> bool:
    """Return True when ``text`` contains an English or Vietnamese negation token."""
    nfc = unicodedata.normalize("NFC", text or "").replace("'", "").replace("’", "")
    cleaned = _VI_NON_NEGATION_RE.sub(" ", nfc)
    return any(tok.casefold() in NEGATION_TOKENS for tok in TOKEN_RE.findall(cleaned))


__all__ = [
    "NEGATION_TOKENS",
    "STOPWORDS",
    "TOKEN_RE",
    "TYPOGRAPHY_TRANS",
    "WORD_RE",
    "has_negation",
    "normalize_answer",
    "normalize_for_match",
    "tokenize_content",
    "tokens_match",
    "word_set",
]
