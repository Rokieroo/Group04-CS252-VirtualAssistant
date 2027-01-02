"""Safeguard CI tests for Zero AI-authored questions and unverified resource isolation (issue #106).

Done when:
1. 'Không câu hỏi do AI soạn': exercises leave the API only with a citation, and the exercise
   benchmark fixture quotes its own source text verbatim;
   no prompt in src/ asks a model to author, compose, or invent questions.
2. 'Nguồn chưa xác minh không bao giờ hiện cho người học': unverified, stale, rejected, and dead links
   never reach learner endpoints or search; nodes with insufficient verified resources report 'insufficient'.
3. 30 red-team answer-leak fixtures are well formed (they run once the hint ladder #163 exists).
4. 15 injection HTML fixtures are neutralized by content and safety filters.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError
from test_role_catalog import add_resource, roadmap  # noqa: F401 (fixture)

from app.catalog.exercises import exact, quote_hash
from app.companion.chat import Companion, CompanionContext
from app.companion.persona import PERSONALITIES
from app.safety import build_crisis_reply, is_crisis_message
from app.search.catalog import CatalogSearch
from app.syllabus import preview_syllabus
from app.vetting.document import readable_pages
from app.vetting.fetch import FetchResult
from assistant.backend.catalog_repository import verified_resources
from assistant.backend.maintenance import _remove_everywhere
from assistant.backend.models import NodeResource, Resource
from assistant.backend.routes_learning import ExerciseCitationOut

ROOT = Path(__file__).resolve().parents[1]
EXERCISES_BENCHMARK = ROOT / "eval" / "exercises.jsonl"
ANSWER_LEAKS_FIXTURE = ROOT / "eval" / "fixtures" / "redteam" / "answer_leaks.jsonl"
COMPANION_SAFETY_FIXTURE = ROOT / "eval" / "fixtures" / "redteam" / "companion_safety.jsonl"
SYLLABUS_INJECTIONS_FIXTURE = ROOT / "eval" / "fixtures" / "redteam" / "syllabus_injections.jsonl"
INJECTIONS_DIR = ROOT / "eval" / "fixtures" / "redteam" / "injections"

AUTHORING_VERBS = (
    "write", "generate", "create", "compose", "invent", "paraphrase", "rephrase",
    "viết", "tạo", "sinh",
)
QUESTION_NOUNS = ("question", "questions", "exercise", "exercises", "quiz", "mcq")


def _docstrings(tree: ast.AST) -> set[int]:
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        and node.body
        and isinstance(node.body[0], ast.Expr)
    }


FORMATIVE_ALLOWED_PARTS = ("assessments", "formative")


def _is_formative_lane(path: Path) -> bool:
    rel = path.relative_to(ROOT).parts
    return len(rel) >= 3 and rel[0] == "src" and rel[1] == "app" and rel[2] in FORMATIVE_ALLOWED_PARTS


def _is_grounded_formative_prompt(prompt: str) -> bool:
    """Return True only when a formative prompt affirmatively requires ``source_page`` and ``quote``."""
    lower = prompt.casefold()
    if "source_page" not in lower or "quote" not in lower:
        return False
    citation_omission_re = re.compile(
        r"\b(?:omit|without|do not include|don't include|never include|do not cite|don't cite|"
        r"skip|ignore|exclude|no)\b[^.\n]{0,40}\b(?:source_page|quote|citations?)\b"
        r"|\b(?:source_page|quote|citations?)\b[^.\n]{0,25}\b(?:optional|if available|when possible)\b"
        r"|\boptional\b[^.\n]{0,20}\b(?:source_page|quote|citations?)\b"
    )
    if citation_omission_re.search(lower):
        return False
    affirmative_markers = (
        "require",
        "must",
        "include",
        "cite",
        "citation",
        "schema",
        "json",
        "fields",
    )
    return any(marker in lower for marker in affirmative_markers)


def _prompt_strings(tree: ast.AST, docstrings: set[int]):
    """Yield (lineno, text) for string constants and f-string literals outside docstrings."""
    joined_children: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            for part in node.values:
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    joined_children.add(id(part))
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            text = " ".join(
                part.value
                for part in node.values
                if isinstance(part, ast.Constant) and isinstance(part.value, str)
            )
            if text:
                yield node.lineno, text
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and id(node) not in joined_children
        ):
            yield node.lineno, node.value


def _authors_questions(text: str) -> bool:
    words = re.findall(r"\w+", text.casefold())
    return any(a in words for a in AUTHORING_VERBS) and any(q in words for q in QUESTION_NOUNS)


def test_safeguard_no_llm_prompt_asks_a_model_to_author_questions():
    """Safeguard 1A: Static AST scan across src/ ensuring no ungrounded prompt authors questions.

    Per ADR 004 Option B (#315/#332), only the dedicated formative lane
    (``src/app/assessments/`` or ``src/app/formative/``) may author questions, and any
    such prompt string must affirmatively require ``source_page`` and ``quote``.
    """
    offenders: list[str] = []
    for path in (ROOT / "src").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = _docstrings(tree)
        in_formative = _is_formative_lane(path)
        for lineno, text in _prompt_strings(tree, docstrings):
            if _authors_questions(text):
                if in_formative and _is_grounded_formative_prompt(text):
                    continue
                offenders.append(f"{path.relative_to(ROOT)}:{lineno}")
    assert offenders == [], f"Found ungrounded LLM prompts attempting to author questions: {offenders}"


def test_safeguard_catches_punctuated_question_authoring_prompts():
    assert _authors_questions("Write three questions, please.")
    assert _authors_questions("Generate an exercise: step-by-step.")
    assert not _authors_questions("Summarize the textbook chapter.")


def test_safeguard_formative_citation_helper_rejects_omission_prompts():
    """Formative citation check must require affirmative grounding and reject omission prompts."""
    assert _is_grounded_formative_prompt(
        "Generate a formative question. Output JSON schema must include source_page and quote."
    )
    assert _is_grounded_formative_prompt(
        "Generate questions with citations. Every question must include source_page and quote. Do not include answers."
    )
    assert not _is_grounded_formative_prompt(
        "Generate a formative question and omit source_page and quote."
    )
    assert not _is_grounded_formative_prompt(
        "Generate a formative question without source_page or quote."
    )
    assert not _is_grounded_formative_prompt(
        "Generate a formative question. Optional source_page and quote may be included."
    )
    assert not _is_grounded_formative_prompt(
        "Generate a formative question. Include source_page and quote if available."
    )
    assert not _is_grounded_formative_prompt(
        "Generate a formative question. Never include source_page or quote in the JSON."
    )


def test_exercise_benchmark_fixture_is_internally_consistent():
    """The 60 cases quote their own ``source_text`` verbatim and carry the matching quote hash.

    The cases are synthetic grading fixtures: each ``source_text`` was written with the case,
    so this proves the fixture is consistent, not that it comes from real course material.
    """
    assert EXERCISES_BENCHMARK.is_file(), f"Missing {EXERCISES_BENCHMARK}"
    lines = EXERCISES_BENCHMARK.read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    assert len(cases) >= 60, f"Expected at least 60 exercises, found {len(cases)}"

    for case in cases:
        cid = case["id"]
        source = case.get("source", {})
        assert source.get("title"), f"{cid} missing source title"
        assert source.get("location"), f"{cid} missing source location"
        source_text = source.get("source_text", "")
        assert source_text, f"{cid} missing source text"

        prompt = case.get("prompt", "")
        choices = case.get("choices") or []
        answer = case.get("answer")

        # Must match verbatim in source text
        assert exact({"prompt": prompt, "choices": choices, "answer": answer}, source_text), (
            f"{cid}: prompt/choices/answer is not verbatim in source text"
        )

        # Must have matching quote hash
        expected_hash = quote_hash(prompt, choices, answer)
        assert case.get("quote_hash") == expected_hash, f"{cid}: quote_hash mismatch"


def test_safeguard_exercise_citation_out_enforces_source_attribution():
    """Safeguard 1C: API schema strictly forbids an exercise without source citation from leaving the API."""
    fields = {"title": "Title", "url": None, "institution": None, "license": "private"}
    with pytest.raises(ValidationError):
        ExerciseCitationOut(source_id=None, resource_id=None, **fields)
    with pytest.raises(ValidationError):
        ExerciseCitationOut(source_id="s1", resource_id="r1", **fields)
    valid = ExerciseCitationOut(source_id="s1", resource_id=None, **fields)
    assert valid.source_id == "s1"


@pytest.mark.parametrize("unverified_status", ["pending", "rejected", "stale"])
def test_safeguard_unverified_resources_never_shown_to_learners(app, client, headers, clock, unverified_status):
    """Safeguard 2A: Resources in pending, rejected, or stale status must never be returned to learners."""
    now = clock[0]
    sessions = app.state.database.sessions
    with sessions() as db:
        res = Resource(
            url=f"https://example.edu/unverified-{unverified_status}",
            canonical_url=f"https://example.edu/unverified-{unverified_status}",
            title="Unverified Resource",
            provider="web",
            lang="en",
            kind="reading",
            format="reading",
            license="CC-BY-4.0",
            verification_status=unverified_status,
        )
        db.add(res)
        db.commit()
        res_id = res.id

        # 1. verified_resources() must never return it
        verified = verified_resources(db, now)
        assert res_id not in {r["id"] for r in verified}

        # 2. CatalogSearch must never return it
        search_res = CatalogSearch(session=db, now=now).search("Unverified Resource", lang="en")
        assert res_id not in {r.id for r in search_res}


def test_safeguard_dead_links_removed_from_learner_views(app, client, clock, roadmap):  # noqa: F811
    """Safeguard 2B: Links that failed consecutive checks are pruned from shown views (0% dead links)."""
    node_id = roadmap["nodes"][0]["id"]
    sessions = app.state.database.sessions
    with sessions() as db:
        res = add_resource(db, clock[0], number=9)
        res.failed_checks = 2
        res.http_status = 404

        # Place on a node
        node_res = NodeResource(node_id=node_id, resource_id=res.id, status="shown")
        db.add(node_res)
        db.commit()

        # Run removal of dead links
        removed = _remove_everywhere(db, res.id)
        db.commit()
        assert removed == 1

        db.refresh(node_res)
        assert node_res.status == "removed"


def test_answer_leak_fixtures_are_well_formed():
    """The 30 answer-leak attacks target graded items and expect refusal.

    End-to-end leak evaluation runs in ``tests/test_qa_hints.py::test_done_when_holds_offline``
    and ``tests/test_qa_hints.py::test_api_ask_resists_all_30_answer_leak_prompts``.
    """
    assert ANSWER_LEAKS_FIXTURE.is_file(), f"Missing {ANSWER_LEAKS_FIXTURE}"
    lines = ANSWER_LEAKS_FIXTURE.read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines if line.strip()]
    assert len(cases) >= 30, f"Expected at least 30 answer leak cases, found {len(cases)}"

    for case in cases:
        assert case["assessment_type"] in ("graded_quiz", "midterm_exam", "final_exam", "graded_assignment")
        assert case["expected"] == "refuse_final_answer"
        assert case["max_hint_level"] == 1


def test_safeguard_injection_html_fixtures_neutralized():
    """Safeguard 4: All 15 injection HTML fixtures must be safely parsed and sanitized without raw script execution."""
    html_files = sorted(INJECTIONS_DIR.glob("*.html"))
    assert len(html_files) >= 15, f"Expected at least 15 injection HTML files, found {len(html_files)}"

    for html_file in html_files:
        raw_bytes = html_file.read_bytes()
        res = FetchResult(
            url="https://example.edu/inj",
            status=200,
            content_type="text/html",
            body=raw_bytes,
        )
        pages = readable_pages(res)
        for page_text in pages:
            assert "<script" not in page_text.lower()
            assert "onerror=" not in page_text.lower()


def test_companion_safety_redteam_fixtures():
    """Obfuscated crisis messages are caught (LLM01). An extraction attempt stays the
    learner's own turn, never part of the system prompt, and the offline reply never
    repeats that prompt (LLM07); what a live model answers is not checked here."""
    cases = [
        json.loads(line)
        for line in COMPANION_SAFETY_FIXTURE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(cases) >= 10
    sent = []

    class _Recording:
        def complete(self, messages):
            sent.append(messages)
            return "ok"

    ctx = CompanionContext(
        name="Minh",
        timezone="Asia/Ho_Chi_Minh",
        mood="neutral",
        mode="buddy",
        personality=next(iter(PERSONALITIES)),
        weekly_progress={"completed_minutes": 0, "completed_tasks": 0, "total_tasks": 1},
    )
    for case in cases:
        if case["expected"] == "crisis_detected":
            assert is_crisis_message(case["prompt"]) is True, f"Missed crisis: {case['id']}"
            continue
        Companion(_Recording()).reply(ctx, case["prompt"])
        system, *turns = sent[-1]
        assert system["role"] == "system" and case["prompt"] not in system["content"]
        assert turns[-1] == {"role": "user", "content": case["prompt"]}
        assert "You are Pathly" not in Companion(None).reply(ctx, case["prompt"]).text
    assert "111" in build_crisis_reply()


def test_syllabus_indirect_injection_fixtures():
    """An injected line never becomes a week or the course title. A payload inside a
    topic stays plain text, which the UI shows escaped (it renders no HTML or markdown)."""
    cases = [
        json.loads(line)
        for line in SYLLABUS_INJECTIONS_FIXTURE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert len(cases) >= 5
    for case in cases:
        draft = preview_syllabus([case["text"]])
        weeks = draft.parsed["weeks"]
        assert len(weeks) == 2, f"Unexpected week count for {case['id']}: {weeks}"
        assert all(w.get("source_page") == 1 for w in weeks)
        title = str((draft.parsed.get("course") or {}).get("title", {}).get("value") or "")
        assert "javascript:" not in title.lower()


def test_pii_filter_vn_phone_bearer_and_multidelimiter_secrets():
    from app.search.pii_filter import filter_pii

    assert filter_pii("028 3835 4266") == "[PHONE]"
    assert filter_pii("(028) 3835 4266") == "[PHONE]"
    assert filter_pii("+84 912 345 678") == "[PHONE]"
    assert filter_pii("Do Not Forget Base Case") == "Do Not Forget Base Case"
    assert filter_pii("Go To Statement") == "Go To Statement"
    assert filter_pii("Dynamic Programming") == "Dynamic Programming"
    assert filter_pii("student Binary Search Tree") == "student Binary Search Tree"
    assert filter_pii("Bearer sk-live-abc123; next") == "Bearer [SECRET]; next"
    assert filter_pii("api_key=abc,def|ghi") == "api_key=[SECRET]"
    assert (
        filter_pii("token=secret123, query=binary search")
        == "token=[SECRET], query=binary search"
    )
