"""Grounded formative assessment item builder, verifier, and grader (#332)."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from app.formative.filters import (
    LENGTH_GIVEAWAY_MIN_CHARS,
    LENGTH_GIVEAWAY_MIN_DIFF,
    LENGTH_GIVEAWAY_MIN_RATIO,
    are_near_duplicate_choices,
    content_first,
    has_placeholder_choice,
    is_all_or_none_choice,
    is_contents_line,
    is_length_giveaway,
    is_meta_question,
    is_overview_page,
    is_syllabus_trivia,
    is_weak_prompt,
    passes_mcq_quality_gate,
)
from app.formative.grading import grade_formative_answer
from app.formative.prompts import (
    FORMATIVE_JSON_SCHEMA,
    FORMATIVE_MIXED_JSON_SCHEMA,
    FORMATIVE_MIXED_SYSTEM_PROMPT,
    FORMATIVE_OUTLINE_SYSTEM_PROMPT,
    FORMATIVE_SYSTEM_PROMPT,
    QUESTION_KINDS,
)
from app.formative.prompts import build_llm_prompt as _build_llm_prompt
from app.formative.text import STOPWORDS as _STOPWORDS
from app.formative.text import TOKEN_RE as _TOKEN_RE
from app.formative.text import normalize_for_match
from app.formative.text import tokenize_content as _tokens
from app.formative.verifier import (
    LevelMix,
    has_duplicate_or_equivalent_choices,
    is_reasoning_grounded,
    normalize_question_level,
    select_balanced_questions,
    target_level_mix,
    verify_questions_with_llm,
)
from app.language import detect_language
from app.llm import (
    LLMClient,
    RetryableError,
    can_invoke_llm,
    classify_llm_error,
    is_live_client,
)

__all__ = [
    "CHOICE_KINDS",
    "DEFAULT_QUESTION_COUNT",
    "FORMATIVE_JSON_SCHEMA",
    "FORMATIVE_MIXED_JSON_SCHEMA",
    "FORMATIVE_MIXED_SYSTEM_PROMPT",
    "FORMATIVE_OUTLINE_SYSTEM_PROMPT",
    "FORMATIVE_SYSTEM_PROMPT",
    "MAX_QUESTION_COUNT",
    "MIN_QUESTION_COUNT",
    "QUESTION_KINDS",
    "TEXT_KINDS",
    "FormativeGenerationResult",
    "FormativeQuestion",
    "SourcePassage",
    "generate_formative_questions",
    "grade_formative_answer",
    "is_quote_grounded",
    "normalize_for_match",
    "outline_anchor",
    "verify_grounded_question",
]

MIN_QUESTION_COUNT = 3
DEFAULT_QUESTION_COUNT = 5
MAX_QUESTION_COUNT = 5

CHOICE_KINDS = frozenset({"multiple_choice", "true_false"})
TEXT_KINDS = frozenset({"fill_blank", "short_answer"})
_BLANK_RE = re.compile(r"_{3,}")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?;])\s+|\n+")


@dataclass(frozen=True)
class SourcePassage:
    source_ref: str
    source_page: int | None
    text: str
    origin: str = "ai_formative"
    is_paginated: bool = True
    source_id: str | None = None
    is_outline: bool = False  # a page of the course's syllabus, whatever it looks like


@dataclass(frozen=True)
class FormativeQuestion:
    prompt: str
    choices: list[str]
    correct_index: int | None
    origin: str
    source_ref: str
    source_page: int | None
    quote: str
    explanation: str
    source_id: str | None = None
    kind: str = "multiple_choice"
    expected_answer: str | None = None
    level: str = "recall"
    choice_explanations: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FormativeGenerationResult:
    questions: list[FormativeQuestion]
    provider: str  # "llm" | "offline"
    fallback_reason: str | None = None
    check_tier: str = "full"  # "full" | "basic"


def is_quote_grounded(quote: str, passage_text: str) -> bool:
    """Return True when ``quote`` matches a verbatim substring of ``passage_text``."""
    norm_quote = normalize_for_match(quote)
    norm_passage = normalize_for_match(passage_text)
    if len(norm_quote) < 10 or not norm_passage:
        return False
    return norm_quote in norm_passage


def _answer_grounded(choice: str, quote: str, passage_text: str = "") -> bool:
    """Verify that ``choice`` is supported by the cited ``quote`` (not unrelated text)."""
    norm_choice = normalize_for_match(choice)
    norm_quote = normalize_for_match(quote)
    if not norm_choice or not norm_quote:
        return False
    if norm_choice in norm_quote:
        return True
    choice_tokens = _tokens(choice)
    if len(choice_tokens) < 2:
        return False
    quote_tokens = _tokens(quote)
    return len(choice_tokens & quote_tokens) >= 2


def _replace_once(sentence: str, target: str, replacement: str) -> str:
    """Replace the first whole-token occurrence of ``target`` without slicing inside words."""
    if not target:
        return sentence
    prefix = r"(?<!\w)" if target[0].isalnum() or target[0] == "_" else ""
    suffix = r"(?!\w)" if target[-1].isalnum() or target[-1] == "_" else ""
    pattern = re.compile(f"{prefix}{re.escape(target)}{suffix}")
    replaced, count = pattern.subn(lambda _m: replacement, sentence, count=1)
    return replaced if count else sentence.replace(target, replacement, 1)


def _split_around_target(sentence: str, target: str) -> tuple[str, str] | None:
    if not target:
        return None
    prefix = r"(?<!\w)" if target[0].isalnum() or target[0] == "_" else ""
    suffix = r"(?!\w)" if target[-1].isalnum() or target[-1] == "_" else ""
    match = re.search(f"{prefix}{re.escape(target)}{suffix}", sentence)
    if match is not None:
        return sentence[: match.start()], sentence[match.end() :]
    before, sep, after = sentence.partition(target)
    return (before, after) if sep else None


# Syllabus header and admin lines (credits, lecturer, e-mail, grading weights) are not
# course content; offline questions built from them asked about "Credits" in every stage.
_ADMIN_LINE_RE = re.compile(
    r"\b(?:credits?|tín\s*chỉ|giảng\s*viên|lecturer|instructor|e-?mail|prerequisites?|"
    r"tiên\s*quyết|học\s*phần|course\s*code|office\s*hours?|grading|"
    r"(?:grading|assessment|exam|score|final|midterm)\s+weights?)\b"
    r"|\bweights?\s*:"
    r"|@|https?://|\d+\s*%"
    r"|·[^·\n]+·|\b(?:page|trang)\s+\d+\b"
    r"|\b(?:dr|prof|mr|ms|mrs|ts|ths|pgs|gs)\.\s+[A-ZÀ-Ỹ]"
    r"|^\W*(?:course|môn\s*học|department|faculty|school|university|trường|khoa|bộ\s*môn|"
    r"semester|học\s*kỳ|ghi\s*chú|note|nguồn|tài\s*liệu\s*gốc|kế\s*hoạch|năm\s*học)\b",
    re.IGNORECASE,
)
_TOC_OR_PACING_RE = re.compile(
    r"(?:bài\s+tập\s+cuối\s+(?:chương|chuyên\s+đề)|ôn\s+tập\s+(?:giữa|cuối|chương|chuyên\s+đề|học\s+kì|học\s+kỳ)"
    r"|kiểm\s+tra\s+(?:giữa|cuối|chuyên\s+đề)|các\s+mốc\s+kiểm\s+tra"
    r"|lịch\s+chính\s+khóa|phân\s+phối\s+chương\s+trình|\(\s*\d+\s*tiết\b"
    r"|hoạt\s+động\s+thực\s+hành|\b(?:tk-xs|ds-gt)\s*:)"
    r"|^\s*#"
    r"|^\s*[-•*]\s*(?:tuần|week)\s+\d+\s*[:\-–]"
    r"|^\s*(?:[-•*]\s*)?(?:(?:tuần|week)\s+\d+\s*[:\-–]\s*)?"
    r"(?:bài|chương|chủ\s+đề|chuyên\s+đề|phần|mục)\s+\d+[a-z]?\s*[.:)]",
    re.IGNORECASE,
)
_GENERIC_VI_TARGETS = frozenset(
    {
        "cơ bản",
        "nâng cao",
        "đại cương",
        "tổng quan",
        "giới thiệu",
        "một số",
        "cuối chương",
        "chương i",
        "chương ii",
        "chương iii",
        "chương iv",
        "chương v",
        "chương vi",
    }
)
_CLOZE_RE = re.compile(r"“([^”]*_{3,}[^”]*)”|\"([^\"]*_{3,}[^\"]*)\"")


def _cloze_grounded(prompt: str, choice: str, passage_text: str) -> bool:
    """True when the prompt's quoted sentence, its blank filled with ``choice``, is in the passage."""
    match = _CLOZE_RE.search(prompt)
    if match is None or not choice:
        return False
    quoted = match.group(1) or match.group(2) or ""
    filled = _BLANK_RE.sub(lambda _m: choice, quoted, count=1)
    return is_quote_grounded(filled, passage_text)


def _clean_choice_explanations(raw: object, choice_count: int) -> list[str]:
    if not isinstance(raw, list) or len(raw) != choice_count:
        return []
    cleaned = [" ".join(str(item).split())[:280] for item in raw]
    if any(not item for item in cleaned):
        return []
    return cleaned


def _matching_passage(
    raw_page: int | None,
    raw_ref: str,
    raw_quote: str,
    passages: Sequence[SourcePassage],
) -> SourcePassage | None:
    """Locate a passage whose page/reference and verbatim text back the citation."""
    candidates: list[SourcePassage] = []
    for p in passages:
        if raw_ref and normalize_for_match(raw_ref) != normalize_for_match(p.source_ref):
            continue
        if p.is_paginated:
            if not isinstance(raw_page, int) or raw_page < 1 or p.source_page != raw_page:
                continue
        else:
            if raw_page is not None and p.source_page is not None and p.source_page != raw_page:
                continue
        candidates.append(p)

    for candidate in candidates:
        if is_quote_grounded(raw_quote, candidate.text):
            return candidate
    return None


def _normalize_true_false_choices(raw_choices: object) -> list[str] | None:
    if raw_choices is None:
        return ["True", "False"]
    if not isinstance(raw_choices, list):
        return None
    choices = [str(c).strip() for c in raw_choices if str(c).strip()]
    if len(choices) != 2 or len({c.casefold() for c in choices}) != 2:
        return None
    first, second = choices[0].casefold(), choices[1].casefold()
    if (first in {"true", "đúng"} and second in {"false", "sai"}):
        return ["True", "False"]
    return None


_content_first = content_first


def outline_anchor(
    topic_title: str, passages: Sequence[SourcePassage]
) -> tuple[SourcePassage, str] | None:
    """The outline line that names the stage's topic, when every passage is an outline.

    None when some passage teaches content, or no line names at least half of the topic."""
    wanted = _tokens(topic_title)
    if not wanted or any(
        not (p.is_outline or is_overview_page(p.text, p.source_ref)) for p in passages
    ):
        return None
    best: tuple[float, SourcePassage, str] | None = None
    for p in passages:
        for line in p.text.splitlines():
            line = line.strip()
            if not line or len(line) > 400:
                continue
            found = _tokens(line)
            share = len(wanted & found) / len(wanted)
            # The shortest line among equals is the topic's own row, not a summary of it.
            if share >= 0.5 and (
                best is None or (share, -len(line)) > (best[0], -len(best[2]))
            ):
                best = (share, p, line)
    return (best[1], best[2]) if best else None


def verify_grounded_question(
    candidate: dict,
    passages: Sequence[SourcePassage],
    *,
    default_origin: str = "ai_formative",
    answer_in_source: bool = True,
) -> FormativeQuestion | None:
    """Validate structure, pagination citation, verbatim quote, and answer grounding.

    ``answer_in_source=False`` is for a stage that only has its course outline (#579): the
    quote still has to be on the page, but an outline cannot contain the answer."""
    if not isinstance(candidate, dict):
        return None
    kind = str(candidate.get("kind") or "multiple_choice").strip().lower()
    if kind not in QUESTION_KINDS:
        return None

    prompt = str(candidate.get("prompt") or "").strip()
    min_words = 3 if kind == "true_false" else 4
    if len(prompt) < 10 or (kind in CHOICE_KINDS and is_weak_prompt(prompt, min_words=min_words)):
        return None

    quote = str(candidate.get("quote") or "").strip()
    raw_ref = str(candidate.get("source_ref") or "").strip()
    raw_page = candidate.get("source_page")
    if isinstance(raw_page, bool) or (raw_page is not None and not isinstance(raw_page, int)):
        return None

    passage = _matching_passage(raw_page, raw_ref, quote, passages)
    if passage is None:
        return None

    source_page = passage.source_page if passage.is_paginated else raw_page
    if passage.is_paginated and (not isinstance(source_page, int) or source_page < 1):
        return None

    level = normalize_question_level(candidate.get("level"))
    explanation = str(candidate.get("explanation") or "").strip()
    choices: list[str] = []
    choice_explanations: list[str] = []
    correct_index: int | None = None
    expected_answer: str | None = None

    if kind == "multiple_choice":
        raw_choices = candidate.get("choices")
        if not isinstance(raw_choices, list):
            return None
        choices = [str(c).strip() for c in raw_choices if str(c).strip()]
        raw_idx = candidate.get("correct_index")
        if not isinstance(raw_idx, int) or isinstance(raw_idx, bool):
            return None
        if (
            len(choices) < 3
            or len(choices) > 4
            or has_duplicate_or_equivalent_choices(choices)
            or not passes_mcq_quality_gate(choices, raw_idx, check_length=False)
        ):
            return None
        if answer_in_source:
            direct_ok = _answer_grounded(choices[raw_idx], quote, passage.text) or _cloze_grounded(
                prompt, choices[raw_idx], passage.text
            )
            reasoning_ok = level in ("apply", "analyze") and is_reasoning_grounded(
                prompt,
                choices[raw_idx],
                explanation,
                quote,
                passage.text,
                direct_grounded_fn=_answer_grounded,
            )
            if not (direct_ok or reasoning_ok):
                return None
        correct_index = raw_idx
        choice_explanations = _clean_choice_explanations(
            candidate.get("choice_explanations"), len(choices)
        )
    elif kind == "true_false":
        tf_choices = _normalize_true_false_choices(candidate.get("choices"))
        if tf_choices is None:
            return None
        raw_idx = candidate.get("correct_index")
        if not isinstance(raw_idx, int) or isinstance(raw_idx, bool) or raw_idx not in (0, 1):
            return None
        if answer_in_source and len(_tokens(prompt) & _tokens(quote)) < 2:
            return None
        choices = tf_choices
        correct_index = raw_idx
        choice_explanations = _clean_choice_explanations(
            candidate.get("choice_explanations"), len(choices)
        )
    elif kind == "fill_blank":
        raw_choices = candidate.get("choices")
        if raw_choices not in (None, []):
            return None
        if not _BLANK_RE.search(prompt):
            return None
        exp = str(candidate.get("expected_answer") or "").strip()
        if not exp or len(exp) > 120:
            return None
        if normalize_for_match(exp) not in normalize_for_match(passage.text):
            return None
        expected_answer = exp
    elif kind == "short_answer":
        raw_choices = candidate.get("choices")
        if raw_choices not in (None, []):
            return None
        exp = str(candidate.get("expected_answer") or "").strip()
        if len(exp) < 8:
            return None
        direct_ok = _answer_grounded(exp, quote, passage.text)
        reasoning_ok = level in ("apply", "analyze") and is_reasoning_grounded(
            prompt,
            exp,
            explanation,
            quote,
            passage.text,
            direct_grounded_fn=_answer_grounded,
        )
        if not (direct_ok or reasoning_ok):
            return None
        expected_answer = exp

    origin = str(candidate.get("origin") or passage.origin or default_origin).strip()
    if origin not in {"catalog", "user_material", "ai_formative"}:
        origin = default_origin

    source_ref = passage.source_ref
    if not explanation:
        page_note = f" (p.{source_page})" if source_page else ""
        explanation = f"Cited from {source_ref}{page_note}: \"{quote}\""

    return FormativeQuestion(
        prompt=prompt,
        choices=choices,
        correct_index=correct_index,
        origin=origin,
        source_ref=source_ref,
        source_page=source_page,
        quote=quote,
        explanation=explanation,
        source_id=passage.source_id,
        kind=kind,
        expected_answer=expected_answer,
        level=level,
        choice_explanations=choice_explanations,
    )


# Syllabus outcome/section labels (e.g. "CLO2", "LO1") should never be blanked as answers.
_LABEL_CODE_RE = re.compile(r"^(?:CLO|LO|CK|CO|PO|PLO|SO)\d+$", re.IGNORECASE)
# A technical term kept in English inside Vietnamese prose: "BFS", "A*", "alpha-beta".
_LATIN_TERM = re.compile(r"(?<![\w*])[A-Za-z][A-Za-z0-9*+#-]{1,30}(?![\w*])")
_VI_JOINERS = re.compile(
    r"\s*(?:[,;:()]|\s(?:và|hoặc|với|của|cho|trong|bằng|như|để)\s)\s*",
    re.IGNORECASE,
)


def _vietnamese_target_phrase(sentence: str) -> str | None:
    """Vietnamese words are syllables ("trí tuệ nhân tạo"), so the longest token is half a
    word. Prefer an English technical term, then a short phrase between joiners, then the
    sentence's last two syllables, which usually close a compound noun."""
    words = sentence.split()
    terms: list[str] = []
    for m in _LATIN_TERM.finditer(sentence):
        if m.end() < len(sentence) and unicodedata.combining(sentence[m.end()]):
            continue
        term = m.group(0).rstrip("-")
        if (
            len(term) < 2
            or m.start() == 0  # the sentence's first word is its verb or label, not a term
            or term.casefold() in _STOPWORDS
            or _LABEL_CODE_RE.match(term)
            # Plain syllables such as "minh" or "quy" also lack accents: a term has a capital,
            # a digit or a symbol, or is longer than a Vietnamese syllable.
            or (term.isalpha() and term.islower() and len(term) < 6)
        ):
            continue
        terms.append(term)
    if terms:
        return max(terms, key=len)
    chunks = [c.strip(" .!?\"'") for c in _VI_JOINERS.split(sentence)]
    phrases = [c for c in chunks[1:] if 2 <= len(c.split()) <= 4 and not c[:1].isdigit()]
    if phrases:
        return min(phrases, key=lambda c: (len(c.split()), -len(c)))
    if len(words) >= 4:
        tail = " ".join(words[-2:]).strip(" .,;:!?()\"'")
        low_tail = tail.casefold()
        if (
            tail
            and not any(ch in tail for ch in ",;:()")
            and low_tail not in _GENERIC_VI_TARGETS
            and not re.match(r"^(?:chương|bài|phần|tập|tiết)\s+", low_tail)
        ):
            return tail
    return None


# Filler words and adverbs that offline cloze must never blank out (#632).
_FILLER_WORDS = frozenset(
    {
        "repeatedly", "usually", "always", "often", "sometimes", "rarely", "simply",
        "merely", "generally", "typically", "quickly", "slowly", "directly", "carefully",
        "easily", "actually", "basically", "effectively", "efficiently", "automatically",
        "specifically", "especially", "primarily", "mainly", "mostly", "nearly", "almost",
        "roughly", "approximately", "completely", "entirely", "properly", "correctly",
        "clearly", "strongly", "widely", "commonly", "frequently", "eventually",
        "continuously", "gradually", "immediately", "separately", "evenly",
        "uniformly", "beforehand", "instead", "however", "therefore", "moreover",
        "furthermore", "otherwise", "already", "never", "either", "neither",
        "between", "without", "through", "during", "across", "within", "around", "about",
        "thường", "luôn", "nhanh", "chậm", "chỉ", "rất", "khá", "nhiều", "mỗi",
        "liên tục", "lặp lại", "trực tiếp", "đơn giản",
    }
)
_TECH_LY_ALLOWLIST = frozenset({"assembly", "anomaly", "monopoly", "butterfly", "reply", "supply"})
_GENERIC_EN_VERBS = frozenset(
    {
        "stores", "store", "handles", "handle", "picks", "pick", "divides", "divide",
        "merges", "merge", "requires", "require", "halves", "halve", "checks", "check",
        "uses", "use", "makes", "make", "takes", "take", "keeps", "keep", "gives", "give",
        "allows", "allow", "prevents", "prevent", "means", "mean", "needs", "need",
        "starts", "start", "stops", "stop", "finds", "find", "runs", "run",
    }
)


def _is_filler_word(word: str) -> bool:
    low = word.strip().casefold()
    if not low or low in _FILLER_WORDS or low in _STOPWORDS or low in _GENERIC_EN_VERBS:
        return True
    return bool(low.isascii() and len(low) >= 6 and low.endswith("ly") and low not in _TECH_LY_ALLOWLIST)


def _extract_target_phrase(sentence: str) -> str | None:
    """Pick an informative technical phrase inside ``sentence`` for cloze grounding.

    Never blanks filler words, generic verbs, or ``-ly`` adverbs such as ``repeatedly`` (#632).
    """
    big_o = re.search(r"(?:O|Theta|Omega)\([^)]{1,20}\)", sentence)
    if big_o:
        return big_o.group(0).strip()

    if detect_language(unicodedata.normalize("NFC", sentence)) == "vi":
        return _vietnamese_target_phrase(sentence)

    words = [w.strip(",.:;()[]{}\"'") for w in sentence.split()]
    # Prefer substantive domain terms/acronyms over arbitrary long words.
    candidates: list[tuple[int, int, str]] = []
    for idx, w in enumerate(words):
        if (
            len(w) < 4
            or w.isdigit()
            or _LABEL_CODE_RE.match(w)
            or _is_filler_word(w)
        ):
            continue
        is_acronym = w.isupper() and 2 <= len(w) <= 6
        is_capitalized_term = idx > 0 and w[:1].isupper() and len(w) >= 4
        # Slightly prefer nouns/terms (no -ing/-ed/-es verb endings) and acronyms.
        low = w.casefold()
        is_verbish = low.endswith(("ing", "ed"))
        score = 3 if is_acronym else (2 if is_capitalized_term else (0 if is_verbish else 1))
        candidates.append((score, len(w), w))
    if candidates:
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return candidates[0][2]
    return None


def _quote_fragment_without_target(sentence: str, target: str) -> tuple[str, list[str]] | None:
    """Return a verbatim fragment of ``sentence`` that excludes ``target`` and has >=2 tokens."""
    parts = _split_around_target(sentence, target)
    if parts is None:
        return None
    before, after = parts
    fragments = sorted(
        (frag.strip(" ,.;:-") for frag in (before, after)),
        key=len,
        reverse=True,
    )
    for frag in fragments:
        if len(normalize_for_match(frag)) < 10:
            continue
        if target.casefold() in frag.casefold():
            continue
        frag_tokens = _tokens(frag)
        if len(frag_tokens) < 2:
            continue
        ordered_tokens: list[str] = []
        for tok in _TOKEN_RE.findall(frag):
            low = tok.casefold()
            if _LABEL_CODE_RE.match(tok):
                continue
            if low in frag_tokens and low not in {t.casefold() for t in ordered_tokens}:
                ordered_tokens.append(tok)
            if len(ordered_tokens) == 2:
                break
        if len(ordered_tokens) == 2:
            return frag, ordered_tokens
    return None


_DANGLING_END_RE = re.compile(
    r"\b(?:that|which|who|and|or|to|of|in|for|with|by|can|will|may|must|should|be|is|are|was|were|the|a|an)\s*$",
    re.IGNORECASE,
)


def _unwrap_passage_lines(text: str) -> list[str]:
    """Rejoin wrapped PDF prose lines into complete lines while dropping metadata rows."""
    merged: list[str] = []
    can_join = False
    for raw_line in (text or "").splitlines():
        line = " ".join(raw_line.split())
        if (
            not line
            or _ADMIN_LINE_RE.search(line)
            or _TOC_OR_PACING_RE.search(line)
            or is_contents_line(line)
        ):
            can_join = False
            continue
        if (
            can_join
            and merged
            and not merged[-1].endswith((".", "!", "?", ";", ":"))
            and line[0].islower()
        ):
            merged[-1] = f"{merged[-1]} {line}"
        else:
            merged.append(line)
        can_join = True
    return merged


_COMPLEXITY_TERM_RE = re.compile(r"^(?:O|Theta|Omega)\([^)]{1,24}\)$")


def _term_kind(term: str) -> str:
    stripped = term.strip()
    if _COMPLEXITY_TERM_RE.match(stripped):
        return "complexity"
    if stripped.isascii():
        if " " not in stripped:
            if len(stripped) <= 6 and any(c.isupper() for c in stripped):
                return "acronym"
            return "ascii_word"
        return "ascii_phrase"
    return "vi_word" if " " not in stripped else "vi_phrase"


def _kind_distance(target_kind: str, cand_kind: str) -> int:
    if target_kind == cand_kind:
        return 0
    if target_kind == "complexity" or cand_kind == "complexity":
        return 3
    ascii_kinds = {"acronym", "ascii_word", "ascii_phrase"}
    vi_kinds = {"vi_word", "vi_phrase"}
    if target_kind in ascii_kinds and cand_kind in ascii_kinds:
        return 1
    if target_kind in vi_kinds and cand_kind in vi_kinds:
        return 1
    return 2


def _select_distractors(
    target: str,
    norm_sent: str,
    all_distractors: Sequence[str],
    *,
    same_passage_terms: set[str],
    passage_terms_set: set[str],
    limit: int = 3,
) -> list[str]:
    """Deterministically rank distractors closest to ``target`` (same kind, same passage, similar length)."""
    target_kind = _term_kind(target)
    target_len = len(target)
    target_words = len(target.split())
    candidates: list[tuple[tuple[int, int, int, int, int, int], str]] = []
    for idx, d in enumerate(all_distractors):
        if (
            d.casefold() == target.casefold()
            or normalize_for_match(d) in norm_sent
            or has_placeholder_choice([d])
            or is_all_or_none_choice(d)
            or are_near_duplicate_choices(d, target)
        ):
            continue
        d_len = len(d)
        kind_dist = _kind_distance(target_kind, _term_kind(d))
        giveaway_risk = (
            1
            if (
                target_len >= LENGTH_GIVEAWAY_MIN_CHARS
                and (target_len - d_len) >= LENGTH_GIVEAWAY_MIN_DIFF
                and target_len >= d_len * LENGTH_GIVEAWAY_MIN_RATIO
            )
            else 0
        )
        if d in same_passage_terms:
            source_tier = 0
        elif d in passage_terms_set:
            source_tier = 1
        else:
            source_tier = 2
        word_diff = abs(len(d.split()) - target_words)
        char_diff = abs(d_len - target_len)
        candidates.append(((kind_dist, giveaway_risk, source_tier, word_diff, char_diff, idx), d))
    candidates.sort(key=lambda pair: pair[0])
    chosen: list[str] = []
    for _, d in candidates:
        if any(are_near_duplicate_choices(d, prev) for prev in chosen):
            continue
        chosen.append(d)
        if len(chosen) >= limit:
            break
    return chosen


def _collect_sentences(
    passages: Sequence[SourcePassage], language: str, topic_title: str = ""
) -> tuple[list[tuple[SourcePassage, str]], list[str], list[str], dict[int, set[str]]]:
    """Content sentences, those sharing most words with ``topic_title`` first, and distractors.

    Returns ``(sentences, all_distractors, passage_terms, passage_terms_by_id)``. The ranking
    keeps a one-page syllabus from giving every stage the same opening lines.
    """
    distractor_pool: list[str] = (
        [
            "tìm kiếm tuyến tính",
            "hàng đợi ưu tiên",
            "cây tìm kiếm nhị phân",
            "duyệt tuần tự tuyến tính",
            "mảng chưa sắp xếp",
            "quay lui hàm mũ",
            "hàng đợi tìm kiếm theo chiều rộng",
            "cây nhị phân cân bằng",
            "bảng băm địa chỉ mở",
            "tìm kiếm nhị phân lặp",
            "danh sách liên kết đơn",
            "O(1)",
            "O(log n)",
            "O(n)",
            "O(n log n)",
            "O(n^2)",
            "BFS",
            "DFS",
            "SQL",
            "LRU",
            "FIFO",
            "minimax",
            "quicksort",
            "mergesort",
            "heapsort",
        ]
        if language == "vi"
        else [
            "O(1)",
            "O(log n)",
            "O(n)",
            "O(n log n)",
            "O(n^2)",
            "O(V * E)",
            "hashing",
            "caching",
            "indexing",
            "backtracking",
            "memoization",
            "partitioning",
            "serialization",
            "normalization",
            "concatenation",
            "interpolation",
            "linear traversal",
            "binary heap",
            "hash bucket",
            "linked list",
            "priority queue",
            "unordered array scan",
            "exponential backtracking",
            "breadth-first queue",
            "balanced binary heap",
            "BFS",
            "DFS",
            "SQL",
            "LRU",
            "FIFO",
        ]
    )
    extracted_terms: list[str] = []
    passage_terms_by_id: dict[int, set[str]] = {}
    sentences: list[tuple[SourcePassage, str]] = []
    for p in passages:
        p_terms = passage_terms_by_id.setdefault(id(p), set())
        for line in _unwrap_passage_lines(p.text or ""):
            for raw_sent in _SENTENCE_SPLIT_RE.split(line):
                sent = " ".join(raw_sent.split())
                if (
                    24 <= len(sent) <= 280
                    and len(sent.split()) >= 5
                    and not _ADMIN_LINE_RE.search(sent)
                    and not _TOC_OR_PACING_RE.search(sent)
                    and not (
                        not sent.endswith((".", "!", "?"))
                        and _DANGLING_END_RE.search(sent)
                    )
                ):
                    sentences.append((p, sent))
                    term = _extract_target_phrase(sent)
                    # Long all-caps words are headings ("LEARNING"), giveaway distractors;
                    # short uppercase acronyms ("BFS", "SQL", "ACID") stay valid distractors.
                    if term and not (len(term) >= 6 and term.isupper()):
                        p_terms.add(term)
                        if term not in extracted_terms:
                            extracted_terms.append(term)
    topic = _tokens(topic_title)
    overview_by_passage = {id(p): is_overview_page(p.text, p.source_ref) for p in passages}
    sentences.sort(
        key=lambda item: (overview_by_passage[id(item[0])], -len(topic & _tokens(item[1])))
    )  # stable
    # Interleave sentences round-robin by file within each overview tier so one file
    # cannot claim every synthesized slot.
    interleaved: list[tuple[SourcePassage, str]] = []
    for is_overview in (False, True):
        by_file: dict[str, list[tuple[SourcePassage, str]]] = {}
        for item in sentences:
            if overview_by_passage[id(item[0])] is is_overview:
                file_key = item[0].source_ref.split(" · ", 1)[0]
                by_file.setdefault(file_key, []).append(item)
        buckets = list(by_file.values())
        depth = 0
        while True:
            added = False
            for bucket in buckets:
                if depth < len(bucket):
                    interleaved.append(bucket[depth])
                    added = True
            if not added:
                break
            depth += 1
    return (
        interleaved,
        list(dict.fromkeys(extracted_terms + distractor_pool)),
        extracted_terms,
        passage_terms_by_id,
    )


def _explanation_for(p: SourcePassage, sent: str, language: str) -> str:
    if p.source_page is None:
        page_note = ""
    elif language == "vi":
        page_note = f" (tr.{p.source_page})"
    else:
        page_note = f" (p.{p.source_page})"
    if language == "vi":
        return f'Trích dẫn từ {p.source_ref}{page_note}: "{sent}"'
    return f'From {p.source_ref}{page_note}: "{sent}"'


def _build_mcq_item(
    topic_title: str,
    p: SourcePassage,
    sent: str,
    all_distractors: list[str],
    *,
    existing_prompts: set[str],
    slot_index: int,
    language: str,
    same_passage_terms: set[str] | None = None,
    passage_terms_set: set[str] | None = None,
    enforce_length_gate: bool = True,
) -> FormativeQuestion | None:
    target = _extract_target_phrase(sent)
    if not target:
        return None
    split_res = _quote_fragment_without_target(sent, target)
    if split_res is None:
        return None
    quote_fragment, _ = split_res
    norm_sent = normalize_for_match(sent)
    raw_distractors = _select_distractors(
        target,
        norm_sent,
        all_distractors,
        same_passage_terms=same_passage_terms or set(),
        passage_terms_set=passage_terms_set or set(),
        limit=3,
    )
    if len(raw_distractors) < 3:
        return None
    # The learner sees only the prompt and choices until they submit, so the prompt
    # carries the sentence with the answer blanked out (the quote stays answer-free).
    correct_idx = slot_index % 4
    choices = raw_distractors[:correct_idx] + [target] + raw_distractors[correct_idx:]
    cloze = _replace_once(sent, target, "____")
    if cloze == sent:
        return None
    prompt = (
        f"Theo {p.source_ref}, cụm từ nào điền vào chỗ trống? “{cloze}”"
        if language == "vi"
        else f"According to {p.source_ref}, which term fills the blank? “{cloze}”"
    )
    if prompt in existing_prompts:
        return None
    choice_explanations = [
        (
            (
                "Đúng theo trích dẫn của tài liệu nguồn."
                if language == "vi"
                else "Matches the cited statement in the source passage."
            )
            if idx == correct_idx
            else (
                f"Không khớp với ý được nêu trong trích dẫn (“{choice}” thuộc khái niệm hoặc ngữ cảnh khác)."
                if language == "vi"
                else f"Does not fit the cited statement (“{choice}” refers to a different concept or context)."
            )
        )
        for idx, choice in enumerate(choices)
    ]
    question = verify_grounded_question(
        {
            "kind": "multiple_choice",
            "level": "recall",
            "prompt": prompt,
            "choices": choices,
            "choice_explanations": choice_explanations,
            "correct_index": correct_idx,
            "origin": "ai_formative",
            "source_ref": p.source_ref,
            "source_page": p.source_page,
            "quote": quote_fragment,
            "explanation": _explanation_for(p, sent, language),
        },
        [p],
    )
    if question is None:
        return None
    if not passes_mcq_quality_gate(
        question.choices, question.correct_index, check_length=enforce_length_gate
    ):
        return None
    return question


_TF_LABEL_PREFIX_RE = re.compile(
    r"\b(?:week|phase|part|section|chapter|tier|level|grade|step|"
    r"tuần|chương|bài|phần|mục|lớp|toán|hình|trang|page|fig|table|bảng)\s+$",
    re.IGNORECASE,
)
_TF_SMALL_INT_RE = re.compile(r"(?<![.\w(\/-])([2-9]|1[0-9])(?=\s+[A-Za-zÀ-ỹ]{3,})")
_TF_POLARITY_EN: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b(is|are|must|will|does|do)\s+not\b", re.IGNORECASE), r"\1"),
    (re.compile(r"\b(?:cannot|can\s+not)\b", re.IGNORECASE), "can"),
    (re.compile(r"\bnever\b", re.IGNORECASE), "always"),
    (re.compile(r"\bwithout\b", re.IGNORECASE), "with"),
    (re.compile(r"\b(is|are|must|will)\b(?!\s+not\b)", re.IGNORECASE), r"\1 not"),
    (re.compile(r"\bcan\b(?!\s+not\b)", re.IGNORECASE), "cannot"),
    (re.compile(r"\balways\b", re.IGNORECASE), "never"),
    (re.compile(r"\bwith\b", re.IGNORECASE), "without"),
    (re.compile(r"\brequires\b", re.IGNORECASE), "does not require"),
    (re.compile(r"\brequire\b", re.IGNORECASE), "do not require"),
    (re.compile(r"\ball\b", re.IGNORECASE), "no"),
    (re.compile(r"\bevery\b", re.IGNORECASE), "no"),
)
_TF_POLARITY_VI: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?<!\w)không\s+phải\s+là(?!\w)", re.IGNORECASE), "là"),
    (re.compile(r"(?<!\w)không\s+thể(?!\w)", re.IGNORECASE), "có thể"),
    (re.compile(r"(?<!\w)không\s+cần(?!\w)", re.IGNORECASE), "cần"),
    (re.compile(r"(?<!\w)không\s+bao\s+giờ(?!\w)", re.IGNORECASE), "luôn"),
    (re.compile(r"(?<!\w)có\s+thể(?!\w)", re.IGNORECASE), "không thể"),
    (re.compile(r"(?<!\w)luôn(?!\w)", re.IGNORECASE), "không bao giờ"),
    (re.compile(r"(?<!\w)là(?!\w)", re.IGNORECASE), "không phải là"),
    (re.compile(r"(?<!\w)phải(?!\w)", re.IGNORECASE), "không cần"),
    (re.compile(r"(?<!\w)tất\s+cả(?!\w)", re.IGNORECASE), "không có"),
)


def _flip_polarity_or_quantifier(sent: str, language: str) -> str | None:
    """Flip a clear polarity or small-count quantifier cue to make a false statement."""
    rules = _TF_POLARITY_VI if language == "vi" else _TF_POLARITY_EN
    for pattern, repl in rules:
        match = pattern.search(sent)
        if match is None:
            continue
        replacement = match.expand(repl) if "\\" in repl else repl
        if match.group(0)[:1].isupper():
            replacement = replacement[:1].upper() + replacement[1:]
        return f"{sent[:match.start()]}{replacement}{sent[match.end():]}"

    for match in _TF_SMALL_INT_RE.finditer(sent):
        if _TF_LABEL_PREFIX_RE.search(sent[: match.start()]):
            continue
        flipped = str(int(match.group(1)) + 1)
        return f"{sent[:match.start()]}{flipped}{sent[match.end():]}"
    return None


def _build_true_false_item(
    p: SourcePassage,
    sent: str,
    all_distractors: list[str],
    *,
    make_false: bool,
    language: str,
    same_passage_terms: set[str] | None = None,
    passage_terms_set: set[str] | None = None,
) -> FormativeQuestion | None:
    target = _extract_target_phrase(sent)
    norm_text = normalize_for_match(p.text)
    if make_false:
        prompt: str | None = None
        if target:
            ranked = _select_distractors(
                target,
                norm_text,
                all_distractors,
                same_passage_terms=same_passage_terms or set(),
                passage_terms_set=passage_terms_set or set(),
                limit=1,
            )
            distractor = ranked[0] if ranked else None
            if (
                distractor is not None
                and _kind_distance(_term_kind(target), _term_kind(distractor)) <= 1
                and abs(len(distractor.split()) - len(target.split())) <= 2
            ):
                candidate_prompt = _replace_once(sent, target, distractor)
                if len(_tokens(candidate_prompt) & _tokens(sent)) >= 2:
                    prompt = candidate_prompt
        if prompt is None:
            prompt = _flip_polarity_or_quantifier(sent, language)
        if prompt is None:
            return None
        correct_idx = 1
    else:
        prompt = sent
        correct_idx = 0
    tf_choice_explanations = (
        [
            "Đúng: phát biểu khớp với trích dẫn nguồn." if language == "vi" else "True: matches the cited source statement.",
            "Sai: phát biểu này không mâu thuẫn với trích dẫn." if language == "vi" else "False: the cited statement supports this claim.",
        ]
        if correct_idx == 0
        else [
            "Sai: chi tiết trong phát biểu bị đổi khác so với nguồn." if language == "vi" else "False: a key detail was altered from the source statement.",
            "Đúng: phát biểu mâu thuẫn với trích dẫn nguồn." if language == "vi" else "True: contradicts the cited source statement.",
        ]
    )
    return verify_grounded_question(
        {
            "kind": "true_false",
            "level": "apply" if make_false else "recall",
            "prompt": prompt,
            "choices": ["True", "False"],
            "choice_explanations": tf_choice_explanations,
            "correct_index": correct_idx,
            "origin": "ai_formative",
            "source_ref": p.source_ref,
            "source_page": p.source_page,
            "quote": sent,
            "explanation": _explanation_for(p, sent, language),
        },
        [p],
    )


def _build_fill_blank_item(
    p: SourcePassage,
    sent: str,
    *,
    language: str,
) -> FormativeQuestion | None:
    target = _extract_target_phrase(sent)
    if not target:
        return None
    split_res = _quote_fragment_without_target(sent, target)
    if split_res is None:
        return None
    quote_fragment, _ = split_res
    prompt = _replace_once(sent, target, "____")
    return verify_grounded_question(
        {
            "kind": "fill_blank",
            "prompt": prompt,
            "choices": [],
            "correct_index": None,
            "expected_answer": target,
            "origin": "ai_formative",
            "source_ref": p.source_ref,
            "source_page": p.source_page,
            "quote": quote_fragment,
            "explanation": _explanation_for(p, sent, language),
        },
        [p],
    )


def _build_short_answer_item(
    topic_title: str,
    p: SourcePassage,
    sent: str,
    *,
    language: str,
) -> FormativeQuestion | None:
    target = _extract_target_phrase(sent)
    ctx_tokens: list[str] = []
    if target:
        split_res = _quote_fragment_without_target(sent, target)
        if split_res is not None:
            _, ctx_tokens = split_res
    if not ctx_tokens:
        ctx_tokens = [
            tok
            for tok in _TOKEN_RE.findall(sent)
            if len(tok) >= 4 and not _LABEL_CODE_RE.match(tok) and tok.casefold() not in _STOPWORDS
        ][:2]
    focus = ", ".join(ctx_tokens) if ctx_tokens else topic_title
    prompt = (
        f"Bằng lời của bạn, hãy giải thích vai trò của {focus} trong {topic_title} theo {p.source_ref}."
        if language == "vi"
        else f"In your own words, explain the role of {focus} in {topic_title} according to {p.source_ref}."
    )
    return verify_grounded_question(
        {
            "kind": "short_answer",
            "level": "apply",
            "prompt": prompt,
            "choices": [],
            "correct_index": None,
            "expected_answer": sent,
            "origin": "ai_formative",
            "source_ref": p.source_ref,
            "source_page": p.source_page,
            "quote": sent,
            "explanation": _explanation_for(p, sent, language),
        },
        [p],
    )


def _target_kind_plan(count: int, mode: str) -> list[str]:
    if mode != "mixed":
        return ["multiple_choice"] * count
    base = ["multiple_choice", "true_false", "fill_blank", "short_answer", "multiple_choice"]
    return base[:count]


def _synthesize_from_passages(
    topic_title: str,
    passages: Sequence[SourcePassage],
    *,
    count: int,
    language: str,
    mode: str = "mcq",
    existing_prompts: set[str] | None = None,
    existing_kinds: Sequence[str] = (),
    enforce_length_gate: bool = True,
) -> list[FormativeQuestion]:
    """Build verifiable formative items directly from source passages."""
    sentences, all_distractors, passage_terms, passage_terms_by_id = _collect_sentences(
        passages, language, topic_title
    )
    passage_terms_set = set(passage_terms)
    out: list[FormativeQuestion] = []
    seen_prompts = set(existing_prompts or ())

    if mode != "mixed":
        used_quotes: set[str] = set()
        for p, sent in sentences:
            if len(out) >= count:
                break
            norm_sent = normalize_for_match(sent)
            if norm_sent in used_quotes:
                continue
            item = _build_mcq_item(
                topic_title,
                p,
                sent,
                all_distractors,
                existing_prompts=seen_prompts,
                slot_index=len(out),
                language=language,
                same_passage_terms=passage_terms_by_id.get(id(p), set()),
                passage_terms_set=passage_terms_set,
                enforce_length_gate=enforce_length_gate,
            )
            if item is not None:
                out.append(item)
                seen_prompts.add(item.prompt)
                used_quotes.add(norm_sent)
        return out

    # Mixed mode: prioritize missing kinds from the 4-kind plan using distinct sentences first.
    plan = list(_target_kind_plan(count + len(existing_kinds), "mixed"))
    for k in existing_kinds:
        if k in plan:
            plan.remove(k)
    while len(plan) < count:
        plan.append("multiple_choice")
    plan = plan[:count]

    used_sentences: set[str] = set()
    used_kind_sent: set[tuple[str, str]] = set()

    def _build_for_kind(
        kind: str, p: SourcePassage, sent: str, *, tf_make_false: bool | None = None
    ) -> FormativeQuestion | None:
        same_terms = passage_terms_by_id.get(id(p), set())
        if kind == "multiple_choice":
            return _build_mcq_item(
                topic_title,
                p,
                sent,
                all_distractors,
                existing_prompts=seen_prompts,
                slot_index=len(out),
                language=language,
                same_passage_terms=same_terms,
                passage_terms_set=passage_terms_set,
                enforce_length_gate=enforce_length_gate,
            )
        if kind == "true_false":
            make_false = (len(out) % 2 == 1) if tf_make_false is None else tf_make_false
            return _build_true_false_item(
                p,
                sent,
                passage_terms,
                make_false=make_false,
                language=language,
                same_passage_terms=same_terms,
                passage_terms_set=passage_terms_set,
            )
        if kind == "fill_blank":
            return _build_fill_blank_item(p, sent, language=language)
        if kind == "short_answer":
            return _build_short_answer_item(topic_title, p, sent, language=language)
        return None

    def _pick_for_kind(desired_kind: str) -> FormativeQuestion | None:
        tf_modes: tuple[bool | None, ...] = (
            (True, False)
            if desired_kind == "true_false" and (len(out) % 2 == 1)
            else (None,)
        )
        for tf_mode in tf_modes:
            for allow_reuse in (False, True):
                for p, sent in sentences:
                    norm_sent = normalize_for_match(sent)
                    if not allow_reuse and norm_sent in used_sentences:
                        continue
                    if (desired_kind, norm_sent) in used_kind_sent:
                        continue
                    candidate = _build_for_kind(desired_kind, p, sent, tf_make_false=tf_mode)
                    if candidate is not None and candidate.prompt not in seen_prompts:
                        used_sentences.add(norm_sent)
                        used_kind_sent.add((desired_kind, norm_sent))
                        return candidate
        return None

    for desired_kind in plan:
        if len(out) >= count:
            break
        built = _pick_for_kind(desired_kind)
        if built is not None:
            out.append(built)
            seen_prompts.add(built.prompt)
    return out


def _effective_language(passages: Sequence[SourcePassage], requested: str) -> str:
    sample = "\n".join(p.text for p in passages[:6] if p.text)
    if sample.strip():
        detected = detect_language(unicodedata.normalize("NFC", sample))
        if detected in {"en", "vi"}:
            return detected
    return "vi" if requested == "vi" else "en"


def _call_llm_grounded(
    topic_title: str,
    passages: Sequence[SourcePassage],
    llm: LLMClient,
    *,
    count: int,
    language: str,
    mode: str = "mcq",
    avoid_prompts: Sequence[str] = (),
    anchor: tuple[SourcePassage, str] | None = None,
    length_fallback: list[FormativeQuestion] | None = None,
    difficulty_profile: str = "standard",
    target_mix: LevelMix | None = None,
    higher_order_only: bool = False,
    max_candidates: int = MAX_QUESTION_COUNT,
) -> tuple[list[FormativeQuestion], str | None]:
    system_prompt, json_schema, user_prompt = _build_llm_prompt(
        topic_title,
        passages,
        count=count,
        language=language,
        mode=mode,
        anchor=anchor,
        avoid_prompts=avoid_prompts,
        difficulty_profile=difficulty_profile,
        target_mix=target_mix,
        higher_order_only=higher_order_only,
    )
    try:
        result = llm.complete(
            user_prompt,
            system=system_prompt,
            json_schema=json_schema,
            max_tokens=3072,
            temperature=0.2,
        )
    except RetryableError as exc:
        return [], classify_llm_error(exc)
    except Exception as exc:  # noqa: BLE001
        return [], classify_llm_error(exc)

    try:
        payload = json.loads(result.text)
    except (json.JSONDecodeError, TypeError):
        return [], "invalid_json"

    raw_items = payload.get("questions") if isinstance(payload, dict) else None
    if not isinstance(raw_items, list):
        return [], "invalid_schema"

    verified: list[FormativeQuestion] = []
    seen_prompts: set[str] = set(avoid_prompts)
    for item in raw_items:
        if anchor is not None:
            # The citation is ours, never the model's: the line of the outline naming the topic.
            if not isinstance(item, dict) or not str(item.get("explanation") or "").strip():
                continue  # the quote cannot show why the answer is right, so this must
            if str(item.get("kind") or "multiple_choice").strip().lower() not in CHOICE_KINDS:
                continue
            if is_syllabus_trivia(str(item.get("prompt") or "")):
                continue
            item = {
                **item,
                "quote": anchor[1],
                "source_ref": anchor[0].source_ref,
                "source_page": anchor[0].source_page,
            }
        q = verify_grounded_question(item, passages, answer_in_source=anchor is None)
        if q is None:
            continue
        if mode != "mixed" and q.kind != "multiple_choice":
            continue
        if is_meta_question(q.prompt):
            continue
        if q.origin != "ai_formative":
            # ADR 004 Option B: a question the model wrote is AI formative whatever origin
            # it claims; only verbatim catalog or learner exercises keep their own lanes.
            q = replace(q, origin="ai_formative")
        if q.prompt in seen_prompts:
            continue
        if (
            q.kind == "multiple_choice"
            and q.correct_index is not None
            and is_length_giveaway(q.choices, q.correct_index)
        ):
            if anchor is not None and length_fallback is not None:
                length_fallback.append(q)
            continue
        verified.append(q)
        seen_prompts.add(q.prompt)
        if len(verified) >= max_candidates:
            break

    if verified and anchor is None:
        passages_by_ref = {(p.source_ref, p.source_page): p.text for p in passages}
        verified, _ = verify_questions_with_llm(
            verified,
            passages_by_ref,
            llm,
            direct_grounded_fn=_answer_grounded,
        )

    if len(verified) < MIN_QUESTION_COUNT:
        return verified, "ungrounded_llm_output"
    return verified, None


def generate_formative_questions(
    topic_title: str,
    passages: Sequence[SourcePassage],
    *,
    llm: LLMClient | None = None,
    language: str = "vi",
    count: int = DEFAULT_QUESTION_COUNT,
    mode: str = "mcq",
    avoid_prompts: Sequence[str] = (),
    difficulty_profile: str = "standard",
) -> FormativeGenerationResult:
    """Return 3-5 citation-verified formative questions for a learning stage, or none.

    Every question is grounded in ``passages`` (the learner's own material, ADR 004
    Option B); with fewer than ``MIN_QUESTION_COUNT`` verified questions the stage gets
    none rather than a test it cannot cite. A stage that only has its course outline is
    asked about its topic, citing the outline line that names it (#579). ``avoid_prompts``
    are questions whose answers the learner has seen; they come back only when the sources
    hold nothing else to ask.
    """
    target = max(MIN_QUESTION_COUNT, min(MAX_QUESTION_COUNT, count))
    passages = _content_first(passages)
    anchor = outline_anchor(topic_title, passages)
    if can_invoke_llm(llm) and anchor:
        # Choice questions only, so always use a full set: at an 80% pass mark, 4/5
        # passes (random guessing on five 4-choice MCQs passes 1 time in 64).
        target = MAX_QUESTION_COUNT
    effective_mode = "mixed" if mode == "mixed" else "mcq"
    effective_language = _effective_language(passages, language)
    mix = target_level_mix(target, difficulty_profile)
    request_count = min(target + 2, 7) if anchor is None else target
    rich_source = anchor is None and sum(len(p.text or "") for p in passages) >= 180
    verified: list[FormativeQuestion] = []
    err: str | None = None
    fallback_reason: str | None = "not_configured"

    if passages and can_invoke_llm(llm):
        outline_length_backup: list[FormativeQuestion] = []
        llm_items, err = _call_llm_grounded(
            topic_title,
            passages,
            llm,
            count=request_count,
            language=effective_language,
            mode=effective_mode,
            avoid_prompts=avoid_prompts,
            anchor=anchor,
            length_fallback=outline_length_backup if anchor is not None else None,
            difficulty_profile=difficulty_profile,
            target_mix=mix,
            max_candidates=request_count,
        )
        verified.extend(llm_items)
        if err == "ungrounded_llm_output" and anchor:
            # An outline has nothing to build a template question from but itself (#579),
            # so ask the model once more for the missing items.
            more, retry_err = _call_llm_grounded(
                topic_title,
                passages,
                llm,
                count=target,
                language=effective_language,
                mode=effective_mode,
                avoid_prompts=[*avoid_prompts, *(q.prompt for q in verified)],
                anchor=anchor,
                length_fallback=outline_length_backup,
                difficulty_profile=difficulty_profile,
                target_mix=mix,
                max_candidates=target,
            )
            verified.extend(more[: target - len(verified)])
            if len(verified) >= MIN_QUESTION_COUNT and retry_err in (None, "ungrounded_llm_output"):
                err = None
        elif rich_source and verified:
            recall_n = sum(1 for q in verified if q.level == "recall")
            higher_n = sum(1 for q in verified if q.level in ("apply", "analyze"))
            needs_harder = recall_n > mix.max_recall or higher_n < mix.min_higher
            # Avoid futile retries on single-response FakeLLM stubs when all items are legacy unlabeled recall.
            has_explicit_levels = any(q.level != "recall" for q in verified) or is_live_client(llm)
            if needs_harder and has_explicit_levels:
                more, _ = _call_llm_grounded(
                    topic_title,
                    passages,
                    llm,
                    count=min(target, 5),
                    language=effective_language,
                    mode=effective_mode,
                    avoid_prompts=[*avoid_prompts, *(q.prompt for q in verified)],
                    anchor=None,
                    difficulty_profile=difficulty_profile,
                    target_mix=mix,
                    higher_order_only=True,
                    max_candidates=5,
                )
                seen_prompts = {q.prompt for q in verified}
                for item in more:
                    if item.prompt not in seen_prompts:
                        verified.append(item)
                        seen_prompts.add(item.prompt)
                if len(verified) >= MIN_QUESTION_COUNT:
                    err = None
        if anchor is not None and len(verified) < MIN_QUESTION_COUNT and outline_length_backup:
            # Last-resort outline top-up: retain length-flagged (but grounded & clean) LLM items
            # rather than leaving an outline-only stage with no check at all.
            seen_prompts = {q.prompt for q in verified}
            for q in outline_length_backup:
                if len(verified) >= target:
                    break
                if q.prompt not in seen_prompts:
                    verified.append(q)
                    seen_prompts.add(q.prompt)
            if len(verified) >= MIN_QUESTION_COUNT and err in (None, "ungrounded_llm_output"):
                err = None
        selected = select_balanced_questions(verified, target, mix, mode=effective_mode)
        diverse_enough = (
            effective_mode != "mixed"
            or anchor is not None
            or len({q.kind for q in selected}) >= 2
        )
        if len(selected) >= MIN_QUESTION_COUNT and err is None and diverse_enough:
            live = is_live_client(llm)
            return FormativeGenerationResult(
                questions=selected,
                provider="llm" if live else "offline",
                fallback_reason=None if live else "not_configured",
                check_tier="full" if live else "basic",
            )
        if effective_mode == "mixed" and selected and not diverse_enough:
            # Keep the first verified LLM item and top up remaining slots with other grounded kinds.
            verified = selected[:1]
        fallback_reason = err or ("mixed_diversity_fill" if not diverse_enough else "offline")

    if anchor is not None and can_invoke_llm(llm) and len(verified) < MIN_QUESTION_COUNT:
        # An outline cannot ground template-synthesized answers (ADR 004 Option B): fail empty
        # rather than asking trivia built from syllabus lines when the LLM call failed.
        return FormativeGenerationResult(
            questions=[],
            provider="offline",
            fallback_reason=err or "insufficient_sources",
            check_tier="basic",
        )

    # Templates top up a short set; exhaust unseen sentences (relaxing only the length-giveaway
    # check when sparse) before recycling already-graded prompts.
    avoid_rounds = (set(avoid_prompts), set()) if avoid_prompts else (set(),)
    for avoided in avoid_rounds:
        if len(verified) >= MIN_QUESTION_COUNT:
            break
        for check_length in (True, False):
            if len(verified) >= MIN_QUESTION_COUNT:
                break
            seen_prompts = {q.prompt for q in verified} | avoided
            for q in _synthesize_from_passages(
                topic_title,
                passages,
                count=target - len(verified),
                language=effective_language,
                mode=effective_mode,
                existing_prompts=seen_prompts,
                existing_kinds=[q.kind for q in verified],
                enforce_length_gate=check_length,
            ):
                if len(verified) >= target:
                    break
                if q.prompt not in seen_prompts:
                    verified.append(q)
                    seen_prompts.add(q.prompt)

    if len(verified) < MIN_QUESTION_COUNT:
        return FormativeGenerationResult(
            questions=[],
            provider="offline",
            fallback_reason="insufficient_sources",
            check_tier="basic",
        )
    return FormativeGenerationResult(
        questions=verified[:target],
        provider="offline",
        fallback_reason=fallback_reason,
        check_tier="basic",
    )
