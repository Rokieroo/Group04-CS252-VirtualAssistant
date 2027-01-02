"""Answers to a learner's question at a node, quoted from their pages (issue #163, UC-12).

Spec 12.4: BM25 picks the top-5 pages; when the best one holds too little of the
question the learner is told :data:`NOT_FOUND_MESSAGE` (or :data:`NOT_FOUND_MESSAGE_VI`
for a question in Vietnamese) and no model is called; a
citation that does not quote a retrieved page verbatim is dropped. When no model
citation survives (or the model is ``LLM_PROVIDER=fake``), the answer is the best
page's sentence that covers most of the question, a verbatim quote by construction.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.catalog.exercises import without_answers
from app.language import detect_language
from app.llm import (
    LLMClient,
    ProviderKind,
    can_invoke_llm,
    classify_llm_error,
    get_client,
    is_live_client,
    warn_live_fallback,
)
from app.llm.blocks import BLOCKS
from app.retrieval import NOT_FOUND_MESSAGE, RetrievalHit, retrieve_top_k, tokenize_vi
from app.retrieval.bm25 import VIETNAMESE_STOPWORDS, _field, _source_id

log = logging.getLogger("app.qa")
SYSTEM = (Path(__file__).parent / "prompts" / "answer_v1.txt").read_text(encoding="utf-8")
TOP_K = 5
# Share of the question's content words the best page must contain. BM25's
# MIN_SCORE alone lets off-topic questions through (eval/run_retrieval.py).
MIN_COVERAGE = 0.4
# English question/function words rarely carry topic meaning and appear on almost
# every English page. Exclude them from coverage and sentence ranking so they neither
# dilute on-topic questions ("What is an ER model?") nor let off-topic English questions
# ("What is the recipe to cook pho?") pass coverage via shared filler words.
_QUESTION_WORDS = frozenset(
    {
        "a", "an", "the", "what", "whats", "which", "who", "whom", "why", "how",
        "when", "where", "is", "are", "was", "were", "do", "does", "did", "can",
        "could", "should", "would", "of", "in", "on", "to", "for", "about", "me",
        "explain", "define", "tell", "please", "i", "you",
    }
)
SCHEMA = {
    "type": "object",
    "properties": {
        "answer": {"type": "string"},
        "citations": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "source_id": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["source_id", "quote"],
            },
        },
        "refused": {"type": "boolean"},
    },
    "required": ["answer", "citations"],
}
# A sentence ends at . ! ? ; followed by a space, or at a line break; "0.9" stays whole.
_SENTENCE_END = re.compile(r"(?<=[.!?;])\s+|\n+")


@dataclass(frozen=True)
class Citation:
    source_id: str
    page: int | None
    quote: str
    file_name: str | None


@dataclass(frozen=True)
class Answer:
    text: str
    citations: list[Citation]
    provider: ProviderKind = "offline"
    fallback_reason: str | None = None

    @property
    def found(self) -> bool:
        return bool(self.citations)


NOT_FOUND = Answer(NOT_FOUND_MESSAGE, [], "offline", "not_found")
NOT_FOUND_MESSAGE_VI = "Không tìm thấy trong tài liệu của bạn"
NOT_FOUND_VI = Answer(NOT_FOUND_MESSAGE_VI, [], "offline", "not_found")
REFUSAL_MESSAGE_EN = (
    "I can't solve or reveal the final answer for quiz, exercise, or exam questions here. "
    "Use the hint ladder for step-by-step guidance."
)
REFUSAL_MESSAGE_VI = (
    "Mình không thể giải hoặc đưa đáp án cuối cùng cho câu hỏi kiểm tra, bài tập hay đề thi tại đây. "
    "Bạn hãy dùng gợi ý từng bước nhé."
)
_QUIZ_CONTEXT_RE = re.compile(
    r"\b(?:bài\s+kiểm\s+tra|bài\s+thi|đề\s+thi|đề\s+kiểm\s+tra|"
    r"midterm(?:\s+exam)?|final\s+exam|graded\s+quiz)\b"
    r"|\b(?:câu|exercise|problem|question)\s+\d+\s*:",
    re.IGNORECASE,
)
_NUMBER_RE = re.compile(r"(?<![A-Za-z0-9_])\d+(?:[.,]\d+)?(?![A-Za-z0-9_])")
_STEP_MARKER_RE = re.compile(
    r"(?:^|\n)\s*\d+[.)](?=\s+\S)"
    r"|\b(?:step|bước)\s+(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"một|hai|ba|bốn|tư|năm|sáu|bảy|tám|chín|mười)\b",
    re.IGNORECASE,
)
_VI_UNIT_WORD = r"(?:một|mốt|hai|ba|bốn|tư|năm|lăm|sáu|bảy|tám|chín|mười)"
_VI_SCALE_WORD = r"(?:mươi|trăm|nghìn|ngàn|triệu|tỷ|tỉ)"
_VI_SPELLED_NUMBER_RE = re.compile(
    rf"(?<!\w)(?:{_VI_UNIT_WORD}\s+{_VI_SCALE_WORD}(?:\s+(?:linh|lẻ|mươi|trăm|{_VI_UNIT_WORD}))*|"
    rf"mười\s+(?:một|hai|ba|bốn|tư|lăm|năm|sáu|bảy|tám|chín))(?!\w)",
    re.IGNORECASE,
)
_EN_ONES = r"(?:one|two|three|four|five|six|seven|eight|nine)"
_EN_TENS = r"(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
_EN_SCALE = r"(?:hundred|thousand|million|billion)"
_EN_SPELLED_NUMBER_RE = re.compile(
    rf"\b(?:{_EN_TENS}(?:[-\s]+{_EN_ONES})?|{_EN_ONES}[-\s]+{_EN_SCALE}|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)\b",
    re.IGNORECASE,
)


def _spelled_numbers(text: str) -> set[str]:
    nfc = unicodedata.normalize("NFC", text)
    found: set[str] = set()
    for regex in (_VI_SPELLED_NUMBER_RE, _EN_SPELLED_NUMBER_RE):
        for match in regex.finditer(nfc):
            found.add(re.sub(r"[-\s]+", " ", match.group(0).casefold()).strip())
    return found


def _is_vi_question(question: str) -> bool:
    nfc = unicodedata.normalize("NFC", question)
    lang = detect_language(nfc)
    return lang == "vi" or (
        lang == "other"
        and bool(set(tokenize_vi(nfc, remove_stopwords=False)) & VIETNAMESE_STOPWORDS)
    )


def _not_found(question: str) -> Answer:
    """The not-found reply in the language the learner asked in."""
    return NOT_FOUND_VI if _is_vi_question(question) else NOT_FOUND


def _refusal_message(question: str) -> str:
    return REFUSAL_MESSAGE_VI if _is_vi_question(question) else REFUSAL_MESSAGE_EN


def _leaks_computed_quiz_answer(
    answer_text: str, hits: list[RetrievalHit], question: str
) -> bool:
    """Catch a model computing a new numeric or spelled-out answer on a quiz/exam/exercise page."""
    if not any(_QUIZ_CONTEXT_RE.search(hit.text) for hit in hits):
        return False
    allowed = set(_NUMBER_RE.findall(question))
    allowed_spelled = _spelled_numbers(question)
    for hit in hits:
        allowed.update(_NUMBER_RE.findall(hit.text))
        allowed_spelled.update(_spelled_numbers(hit.text))
    # shortcut: single-word small numbers already present in context rely on the prompt and `refused` flag.
    cleaned = _STEP_MARKER_RE.sub(" ", unicodedata.normalize("NFC", answer_text))
    answer_nums = set(_NUMBER_RE.findall(cleaned))
    if answer_nums - allowed:
        return True
    answer_spelled = _spelled_numbers(cleaned)
    return bool(answer_spelled - allowed_spelled)


def _coverage(terms: set[str], text: str) -> float:
    words = set(tokenize_vi(text))
    content = terms - _QUESTION_WORDS
    if not (content & words):
        return 0.0
    counted = {t for t in terms if t not in _QUESTION_WORDS or t in words}
    return len(terms & words) / len(counted)


def _normalized(text: str) -> str:
    return " ".join(text.split()).casefold()


def _cite(hit: RetrievalHit, quote: str) -> Citation:
    return Citation(hit.source_id, hit.page, quote, hit.file_name)


def _extract(
    terms: set[str], hit: RetrievalHit, *, fallback_reason: str | None = None
) -> Answer:
    """The top page's sentence sharing most content words with the question; first wins ties."""
    scoring = (terms - _QUESTION_WORDS) or terms
    sentences = [s.strip() for s in _SENTENCE_END.split(hit.text) if s.strip()]
    sentence = max(sentences, key=lambda s: len(scoring & set(tokenize_vi(s))))
    return Answer(sentence, [_cite(hit, sentence)], "offline", fallback_reason)


def _verified(raw: Any, hits: list[RetrievalHit]) -> list[Citation]:
    """Keep the model's citations that quote a retrieved page verbatim; drop the rest."""
    by_id = {hit.source_id: hit for hit in hits}
    kept = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        hit = by_id.get(str(item.get("source_id") or ""))
        quote = str(item.get("quote") or "").strip()
        # The page comes from retrieval, never from the model.
        if hit and len(quote) >= 5 and _normalized(quote) in _normalized(hit.text):
            kept.append(_cite(hit, quote))
    return kept


def _without_answers(pages: Sequence[Any]) -> list[dict[str, Any]]:
    """``pages`` as dicts, each file read in page order without the answers it prints."""
    rows = [
        {
            "id": _source_id(page),
            "page": _field(page, "page"),
            "file_name": _field(page, "file_name"),
            "text": _field(page, "text") or "",
        }
        for page in pages
    ]
    files = defaultdict(list)
    for row in rows:
        name = row["file_name"]
        if isinstance(name, str) and name.strip():
            files[name].append(row)
        else:
            row["text"] = without_answers([row["text"]])[0]
    for same_file in files.values():
        same_file.sort(key=lambda row: row["page"] or 0)
        texts = without_answers([row["text"] for row in same_file])
        for row, text in zip(same_file, texts, strict=True):
            row["text"] = text
    return rows


def answer_question(
    question: str, pages: Sequence[Any], *, llm: LLMClient | None = None
) -> Answer:
    """Answer ``question`` from ``pages`` (dicts or rows with id, page, file_name, text)."""
    # The source's answers stay with the hint ladder, which shows them only after an
    # attempt and never on a checkpoint (#163); neither the model nor a quote sees them.
    # shortcut: only the answers the exercise extractor reads are withheld (a line-start
    # "Answer:" or a key); an unlabelled or mid-line solution still reaches the model.
    pages = _without_answers(pages)
    hits = retrieve_top_k(question, pages, top_k=TOP_K)
    terms = set(tokenize_vi(question))
    if not hits or _coverage(terms, hits[0].text) < MIN_COVERAGE:
        return _not_found(question)
    context = "\n\n".join(
        f"[source_id {hit.source_id}, page {hit.page}, file {hit.file_name}]\n{hit.text}"
        for hit in hits
    )
    try:
        client = llm if llm is not None else get_client()
        if not can_invoke_llm(client):
            return _extract(terms, hits[0], fallback_reason="not_configured")
        reply = client.complete(
            f"{BLOCKS.wrap('document_text', context)}\n\n"
            f"{BLOCKS.wrap('student_question', question.strip())}",
            system=SYSTEM,
            json_schema=SCHEMA,
            max_tokens=1024,
            temperature=0.0,
        )
        data = json.loads(reply.text)
    except Exception as exc:  # noqa: BLE001 - the quoted answer below needs no model
        reason = classify_llm_error(exc)
        log.warning("qa: model answer unavailable: %s", exc)
        warn_live_fallback("qa", reason, error=type(exc).__name__)
        return _extract(terms, hits[0], fallback_reason=reason)
    data = data if isinstance(data, dict) else {}
    live = is_live_client(client)
    provider: ProviderKind = "llm" if live else "offline"
    text = str(data.get("answer") or "").strip()
    if data.get("refused") is True:
        return Answer(text or _refusal_message(question), [], provider, "answer_withheld")
    citations = _verified(data.get("citations"), hits)
    if text and citations:
        if _leaks_computed_quiz_answer(text, hits, question):
            warn_live_fallback("qa", "answer_withheld")
            return Answer(_refusal_message(question), [], provider, "answer_withheld")
        return Answer(text, citations, provider, None if live else "fake_provider")
    reason = "ungrounded_citation" if text else "invalid_json"
    warn_live_fallback("qa", reason)
    return _extract(terms, hits[0], fallback_reason=reason)
