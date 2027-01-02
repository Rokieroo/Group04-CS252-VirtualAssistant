"""Regression tests for Issue #706 AI pipeline fixes."""

from __future__ import annotations

import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import httpx

from app import safety
from app.catalog.grading import grade
from app.companion.chat import ChatProvider
from app.formative.grading import grade_formative_answer
from app.onboarding.diagnostic import (
    grade_diagnostic_session,
    start_diagnostic_session,
)
from app.qa.answer import _without_answers
from app.roadmap.graph import find_cycles, strongly_connected_components
from app.roadmap.program import extract_program_curriculum, propose_course_prerequisites
from app.search.base import Candidate
from app.search.pii_filter import filter_pii
from app.search.service import SearchService, canonical_url
from app.search.web import WebSearch
from app.syllabus.anchors import point_rows, point_scale
from app.syllabus.extract import _drop_unwritten
from app.syllabus.grounding import written


def test_numeric_grader_handles_zero_division_and_decimal_fractions():
    assert grade("numeric", [], "2", "1/0") is False
    assert grade("numeric", [], "0", "0/0") is False
    assert grade("numeric", [], "1.5/2", "0.75") is True
    assert grade("numeric", [], "1/2", "1.5/3") is True
    assert grade("numeric", [], "1/2.5", "0.4") is True


def test_canonical_url_and_search_service_tolerate_malformed_url():
    assert canonical_url("http://[bad") == ""

    class _StubProvider:
        def __init__(self, name: str, items: list[Candidate]):
            self.name = name
            self._items = items
            self.last_error = None
            self.cost_per_call = 0.0

        def search(self, query: str, **kwargs):
            return list(self._items)

    good = Candidate(
        url="https://ocw.mit.edu/courses/6-006",
        title="Introduction to Algorithms",
        provider="catalog",
        kind="article",
        lang="en",
    )
    bad = Candidate(
        url="http://[bad",
        title="Broken URL",
        provider="web",
        kind="article",
        lang="en",
    )
    svc = SearchService(
        providers=[
            _StubProvider("catalog", [good]),
            _StubProvider("web", [bad]),
        ]
    )
    results = svc.search("algorithms")
    assert [c.url for c in results] == [good.url]


def test_web_search_tightens_brave_host_and_disables_trust_env():
    seen_headers: list[tuple[str, dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append((request.url.host, dict(request.headers)))
        return httpx.Response(200, json={"results": []})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        for endpoint in (
            "https://api.search.brave.com/res/v1/web/search",
            "https://evil.brave.attacker.com/search",
            "https://brave.attacker.com/search",
        ):
            ws = WebSearch(api_key="secret-key", endpoint=endpoint, client=client)
            ws.search("binary search")

    assert seen_headers[0][0] == "api.search.brave.com"
    assert seen_headers[0][1].get("x-subscription-token") == "secret-key"
    assert "x-api-key" not in seen_headers[0][1]

    for host, headers in seen_headers[1:]:
        assert "x-subscription-token" not in headers, f"leaked token to {host}"
        assert headers.get("x-api-key") == "secret-key"

    ws_default = WebSearch(api_key="secret-key", endpoint="https://google.serper.dev/search")
    fake_resp = MagicMock()
    fake_resp.json.return_value = {"organic": []}
    with patch("app.search.web.httpx.post", return_value=fake_resp) as mock_post:
        ws_default.search("binary search")
        assert mock_post.call_count == 1
        assert mock_post.call_args.kwargs.get("trust_env") is False


def test_qa_without_answers_does_not_merge_unnamed_documents():
    rows = _without_answers(
        [
            {"id": "s1", "page": 1, "file_name": None, "text": "Question 1\nAnswer: 42"},
            {"id": "s2", "page": 1, "file_name": None, "text": "Important theorem about graphs."},
        ]
    )
    assert rows[1]["text"] == "Important theorem about graphs."
    assert "42" not in rows[0]["text"]


def test_ten_point_grading_matches_bilingual_renamed_row_with_bonus_percent():
    page = (
        "Đánh giá môn học:\n"
        "Chuyên cần: 2 điểm\n"
        "Giữa kỳ: 3 điểm\n"
        "Cuối kỳ: 5 điểm\n"
        "Điểm thưởng: 2%\n"
    )
    parsed = {
        "outcomes": [],
        "assessments": [
            {"title": "Chuyên cần (Attendance)", "weight": 2.0, "source_page": 1},
            {"title": "Giữa kỳ (Midterm)", "weight": 3.0, "source_page": 1},
            {"title": "Cuối kỳ (Final)", "weight": 5.0, "source_page": 1},
            {"title": "Điểm thưởng", "weight": 2.0, "source_page": 1},
        ],
    }
    _drop_unwritten(parsed, [page])
    weights = {a["title"]: a["weight"] for a in parsed["assessments"]}
    assert weights["Chuyên cần (Attendance)"] == 20.0
    assert weights["Giữa kỳ (Midterm)"] == 30.0
    assert weights["Cuối kỳ (Final)"] == 50.0
    assert weights["Điểm thưởng"] == 2.0


def test_participation_recognized_in_point_rows_and_scale():
    pages = ["Participation: 2 points\nMidterm: 3 points\nFinal: 5 points\n"]
    rows = point_rows(pages)
    assert len(rows) == 3
    assert point_scale(rows) == 10


def test_grounding_fast_fails_missing_digit_token():
    page = " ".join(f"word{i % 17} alpha beta gamma delta" for i in range(100))
    outcome = " ".join(f"word{i % 17} alpha" for i in range(32)) + " 999"
    started = time.perf_counter()
    assert written(outcome, page) is False
    elapsed = time.perf_counter() - started
    assert elapsed < 0.2


def test_program_progression_does_not_match_bare_intro():
    courses = [
        {"id": "db", "code": "CS201", "title": "Intro to Databases"},
        {"id": "algo", "code": "CS202", "title": "Algorithms"},
    ]
    edges, _, _ = propose_course_prerequisites(courses)
    assert not any(e["parent_course_id"] == "db" and e["child_course_id"] == "algo" for e in edges)

    prog_courses = [
        {"id": "intro", "code": "CS100", "title": "Intro to Programming"},
        {"id": "algo", "code": "CS202", "title": "Algorithms"},
    ]
    prog_edges, _, _ = propose_course_prerequisites(prog_courses)
    assert any(
        e["parent_course_id"] == "intro" and e["child_course_id"] == "algo"
        for e in prog_edges
    )


def test_extract_program_curriculum_rejects_page_zero():
    courses, _ = extract_program_curriculum("--- page 0 ---\nCS101: Intro to CS | 3 credits")
    assert len(courses) == 1
    assert courses[0]["source_page"] == 1


def test_iterative_tarjan_handles_1100_node_chain_and_cycle():
    nodes = [f"n{i}" for i in range(1100)]
    chain_edges = [(f"n{i}", f"n{i + 1}") for i in range(1099)]
    sccs = strongly_connected_components(nodes, chain_edges)
    assert len(sccs) == 1100
    assert find_cycles(nodes, chain_edges) == []

    cycle_edges = [*chain_edges, ("n1099", "n0")]
    cycle_sccs = strongly_connected_components(nodes, cycle_edges)
    assert len(cycle_sccs) == 1
    assert len(cycle_sccs[0]) == 1100
    assert len(find_cycles(nodes, cycle_edges)) == 1100


def test_pii_filter_preserves_cs_queries_and_masks_phones_and_multiword_secrets():
    assert filter_pii("Do Not Forget Base Case") == "Do Not Forget Base Case"
    assert filter_pii("Go Programming Language") == "Go Programming Language"
    assert filter_pii("To Do List") == "To Do List"
    assert filter_pii("He Is Studying") == "He Is Studying"
    assert filter_pii("student Binary Search Tree") == "student Binary Search Tree"
    assert filter_pii("name Binary Search Tree") == "name Binary Search Tree"
    assert filter_pii("student: Nguyen Van A") == "student: [NAME]"
    assert filter_pii("name: Alice Smith") == "name: [NAME]"
    assert filter_pii("(028) 3835 4266") == "[PHONE]"
    assert filter_pii("password: my secret passphrase") == "password: [SECRET]"
    assert (
        filter_pii("token=my secret token, query=binary search")
        == "token=[SECRET], query=binary search"
    )


def test_dead_safety_helper_removed():
    assert not hasattr(safety, "_strip_invisible_and_accents")


def test_formative_and_diagnostic_reject_bool_selected_index():
    assert grade_formative_answer("multiple_choice", selected_index=True, correct_index=1) is False
    assert (
        grade_formative_answer("multiple_choice", selected_index=False, correct_index=0) is False
    )
    assert grade_formative_answer("multiple_choice", selected_index=1, correct_index=1) is True

    session = start_diagnostic_session(
        track="it_cs",
        goal_text="Learn algorithms and data structures",
        self_level="beginner",
    )
    answers = [
        {"question_id": q.id, "selected_index": bool(q.correct_index)}
        for q in session.questions
    ]
    result = grade_diagnostic_session(session, answers)
    assert result["diagnostic_summary"]["score_pct"] == 0.0


def test_chat_provider_closes_first_response_before_retry():
    first = MagicMock()
    first.status_code = 503
    first.headers = {}

    second = MagicMock()
    second.status_code = 200
    second.headers = {}
    second.json.return_value = {
        "choices": [{"message": {"content": "Hello!"}}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 3},
    }

    fake_client = SimpleNamespace(
        post=MagicMock(side_effect=[first, second]),
        close=MagicMock(),
    )
    provider = ChatProvider(
        base_url="https://example.invalid/v1",
        api_key="test-key",
        model="test-model",
        timeout_seconds=10.0,
    )
    with patch.object(provider, "_new_client", return_value=fake_client):
        reply = provider.complete([{"role": "user", "content": "hi"}])

    assert reply == "Hello!"
    first.close.assert_called_once()


def test_numeric_grader_hardening_mixed_and_oversized_inputs():
    from app.catalog.grading import grade

    assert grade("numeric", [], "1.5", "1 1/2") is True
    assert grade("numeric", [], "-1.5", "-1 1/2") is True
    assert grade("numeric", [], "1.5", "1 / 2") is False
    assert grade("numeric", [], "2", "1.5 1/2") is False
    huge = "9" * 80
    assert grade("numeric", [], "1", huge) is False
    assert grade("numeric", [], "1", f"{'9' * 40}/{'9' * 40}") is False
    assert grade("numeric", [], "1", "1e500") is False


def test_canonical_url_rejects_unsafe_schemes_and_control_chars():
    assert canonical_url("javascript:alert(1)") == ""
    assert canonical_url("data:text/html,<script>") == ""
    assert canonical_url("file:///etc/passwd") == ""
    assert canonical_url("https://example.edu/ok\n") == "https://example.edu/ok"
    assert canonical_url("https://example.edu/bad\x00path") == ""
    assert canonical_url("http:///no-host") == ""


def test_heuristic_prereq_reason_discloses_provenance():
    courses = [
        {"id": "c1", "code": "CS161", "title": "Introduction to Programming"},
        {"id": "c2", "code": "CS163", "title": "Data Structures"},
    ]
    edges, _, _ = propose_course_prerequisites(courses)
    assert len(edges) == 1
    assert edges[0]["reason"].startswith("[Heuristic] ")


def test_vietnamese_extended_assessment_hints_scale_points():
    from app.syllabus.anchors import point_rows, point_scale

    pages = ["Thường kỳ: 2 điểm\nQuá trình: 1 điểm\nBài tập lớn: 2 điểm\nCuối kỳ: 5 điểm"]
    rows = point_rows(pages)
    assert len(rows) == 4
    assert point_scale(rows) == 10



def test_numeric_grader_reads_a_spaced_fraction():
    assert grade("numeric", [], "1/2", "1 / 2") is True
    assert grade("numeric", [], "0.5", "x = 1 / 2") is True
    assert grade("numeric", [], "1.5", "1 1/2") is True
    assert grade("numeric", [], "2", "1.5 1/2") is False


def test_pii_filter_masks_a_whole_secret_that_holds_separators():
    assert filter_pii("password: abc,def;ghi") == "password: [SECRET]"
    assert filter_pii("token=sk-live|abc123") == "token=[SECRET]"
    # A separator that opens another "label: value" pair still ends the secret.
    assert filter_pii("password: abc; topic: binary search") == "password: [SECRET]; topic: binary search"


def test_program_progression_does_not_match_bare_programming():
    for title in ("Dynamic Programming", "Web Programming", "Programming Languages"):
        courses = [
            {"id": "p", "code": "CS300", "title": title},
            {"id": "ds", "code": "CS163", "title": "Data Structures"},
        ]
        edges, _, _ = propose_course_prerequisites(courses)
        assert not any(e["parent_course_id"] == "p" for e in edges), title

    fundamentals = [
        {"id": "pf", "code": "IT001", "title": "Programming Fundamentals"},
        {"id": "ds", "code": "CS163", "title": "Data Structures"},
    ]
    edges, _, _ = propose_course_prerequisites(fundamentals)
    assert any(e["parent_course_id"] == "pf" and e["child_course_id"] == "ds" for e in edges)


def test_program_and_classifier_curriculum_parsers_match_identically():
    from app.syllabus.classifier import extract_program_curriculum_fallback

    sample = (
        "--- page 0 ---\n"
        "CS101: Intro to CS | 3 credits\n"
        "--- page 2 ---\n"
        "CS201: Data Structures | 4 credits"
    )
    prog = extract_program_curriculum(sample)
    cls = extract_program_curriculum_fallback(sample)
    assert prog == cls
    assert len(prog[0]) == 2
    assert all(c["source_page"] >= 1 for c in prog[0])
    assert [c["source_page"] for c in prog[0]] == [1, 2]


def test_numeric_grader_spaced_negative_and_unicode_edge_cases():
    assert grade("numeric", [], "1.5", "1  1/2") is True
    assert grade("numeric", [], "-0.5", "-1 / 2") is True
    assert grade("numeric", [], "-0.5", "- 1 / 2") is True
    assert grade("numeric", [], "-0.5", "x = -1/2") is True
    assert grade("numeric", [], "0.5", "½") is True
    assert grade("numeric", [], "1.5", "1½") is True
    assert grade("numeric", [], "0.25", "¼") is True
    assert grade("numeric", [], "0.75", "¾") is True
    assert grade("numeric", [], "2", "1.5 1/2") is False
    assert grade("numeric", [], "2", "1/0") is False
    assert grade("numeric", [], "0", "0/0") is False
    assert grade("numeric", [], "4.5", "5 - 1/2") is False
