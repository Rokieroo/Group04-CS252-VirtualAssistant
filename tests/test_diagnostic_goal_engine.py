"""Goal-first diagnostic onboarding and adaptive program engine tests (#330)."""

from __future__ import annotations

import json

from app.llm import get_client
from app.llm.base import LLMClient, LLMResult


def _auth(client, email="diag330@example.com", *, account_level="university"):
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Learner",
            "email": email,
            "password": "correct-horse-123",
            "birth_year": 2010 if account_level == "k12" else 2004,
            "account_level": account_level,
        },
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


class _LiveDiagnosticStub(LLMClient):
    def __init__(self, reply: str):
        self._reply = reply

    def complete(self, prompt: str, *, system: str = "", json_schema=None, max_tokens=1024, temperature=0.2, pdf=None) -> LLMResult:
        return LLMResult(text=self._reply, input_tokens=10, output_tokens=20, cost_usd=0.0)


def test_it_cs_goal_diagnostic_offline_flow_and_program_persistence(client):
    headers = _auth(client, "itcs330@example.com")
    start = client.post(
        "/api/v1/onboarding/diagnostic:start",
        headers=headers,
        json={
            "track": "it_cs",
            "goal_text": "Build strong backend systems and algorithms",
            "self_level": "basic",
            "weekly_hours": 6,
            "target_deadline": "2027-03-01",
        },
    )
    assert start.status_code == 200, start.text
    s_body = start.json()
    assert s_body["track"] == "it_cs"
    assert s_body["provider"] == "offline"
    assert s_body["fallback_reason"] == "not_configured"
    assert len(s_body["questions"]) == 4

    for q in s_body["questions"]:
        assert "correct_index" not in q
        assert "explanation" not in q
        assert q["origin"] == "ai_formative"
        assert q["source_id"].startswith("catalog:")
        assert q["location"]
        assert q["quote"]
        assert q["source_page"] >= 1

    # Answer dq_cs_1 (correct=1) right, mark others wrong or unsure
    answers = []
    for idx, q in enumerate(s_body["questions"]):
        if idx == 0:
            answers.append({"question_id": q["id"], "selected_index": 1, "unsure": False})
        elif idx == 1:
            answers.append({"question_id": q["id"], "selected_index": None, "unsure": True})
        else:
            answers.append({"question_id": q["id"], "selected_index": 0, "unsure": False})

    submit = client.post(
        f"/api/v1/onboarding/diagnostic/{s_body['diagnostic_id']}:submit",
        headers=headers,
        json={"answers": answers},
    )
    assert submit.status_code == 200, submit.text
    sub_body = submit.json()
    summary = sub_body["diagnostic_summary"]
    assert 0.0 <= summary["score_pct"] <= 100.0
    assert summary["assessed_level"] == "basic"
    assert len(summary["skill_bands"]) >= 2
    assert len(summary["weak_topics"]) >= 2

    pm = sub_body["program_map"]
    assert pm["track"] == "it_cs"
    by_code = {c["code"]: c for c in pm["courses"]}
    assert {"CS161", "CS162", "CS163", "CS201"} <= set(by_code)
    assert by_code["CS161"]["tier"] == 1
    assert by_code["CS163"]["tier"] == 2
    assert by_code["CS201"]["tier"] == 3
    assert pm["up_next"] is not None

    # Subsequent GET /program-map and GET /courses/{id}/workspace reflect DB persistence
    pm_get = client.get("/api/v1/program-map", headers=headers)
    assert pm_get.status_code == 200
    assert len(pm_get.json()["courses"]) == 4

    ws = client.get(f"/api/v1/courses/{by_code['CS163']['id']}/workspace", headers=headers)
    assert ws.status_code == 200
    assert len(ws.json()["stages"]) >= 3

    # Idempotent repeat submit & cross-user isolation
    repeat = client.post(
        f"/api/v1/onboarding/diagnostic/{s_body['diagnostic_id']}:submit",
        headers=headers,
        json={"answers": answers},
    )
    assert repeat.status_code == 200
    assert len(repeat.json()["program_map"]["courses"]) == 4

    other_headers = _auth(client, "other330@example.com")
    forbidden = client.post(
        f"/api/v1/onboarding/diagnostic/{s_body['diagnostic_id']}:submit",
        headers=other_headers,
        json={"answers": answers},
    )
    assert forbidden.status_code == 404


def test_k12_vn_diagnostic_defaults_track_from_account_level(client):
    headers = _auth(client, "k12_330@example.com", account_level="k12")
    start = client.post(
        "/api/v1/onboarding/diagnostic:start",
        headers=headers,
        json={
            "goal_text": "Ôn thi THPT môn Toán và Tin học thuật toán",
            "self_level": "intermediate",
            "weekly_hours": 8,
        },
    )
    assert start.status_code == 200, start.text
    s_body = start.json()
    assert s_body["track"] == "k12_vn"
    assert any("Toán" in q["source_ref"] or "Tin học" in q["source_ref"] for q in s_body["questions"])

    # Answer all questions accurately (index 1 for most VN items)
    submit = client.post(
        f"/api/v1/onboarding/diagnostic/{s_body['diagnostic_id']}:submit",
        headers=headers,
        json={
            "answers": [
                {"question_id": q["id"], "selected_index": 2 if q["course_code"] == "TOAN11" else 1}
                for q in s_body["questions"]
            ]
        },
    )
    assert submit.status_code == 200, submit.text
    pm = submit.json()["program_map"]
    assert pm["track"] == "k12_vn"
    assert pm["tiers"][0]["label"] == "Nền tảng"
    codes = {c["code"] for c in pm["courses"]}
    assert {"TOAN10", "TOAN11", "TOAN12", "TIN11"} <= codes


def test_live_llm_diagnostic_filters_ungrounded_and_accepts_verified_quotes(app, client):
    headers = _auth(client, "live330@example.com")
    payload = json.dumps(
        {
            "questions": [
                {
                    "course_code": "CS161",
                    "topic": "Loops & Recursion",
                    "area": "Programming Basics",
                    "prompt": "Which property of binary search gives logarithmic worst-case comparisons?",
                    "choices": ["Doubling size", "Halving remaining sorted subarray", "Random pivot", "Linear scan"],
                    "correct_index": 1,
                    "source_ref": "CLRS §2.3 · Introduction to Algorithms",
                    "source_page": 27,
                    "quote": "Binary search halves the remaining sorted subarray on each comparison, taking Theta(log n) worst-case comparisons",
                    "explanation": "Grounded verbatim.",
                },
                {
                    "course_code": "CS163",
                    "topic": "Hallucinated Topic",
                    "area": "Data Structures",
                    "prompt": "Fake prompt not grounded?",
                    "choices": ["A", "B", "C", "D"],
                    "correct_index": 0,
                    "source_ref": "Fake Book",
                    "source_page": 259,
                    "quote": "This text never exists in CLRS hash table passage",
                    "explanation": "Must be rejected!",
                },
            ]
        }
    )
    app.dependency_overrides[get_client] = lambda: _LiveDiagnosticStub(payload)
    try:
        start = client.post(
            "/api/v1/onboarding/diagnostic:start",
            headers=headers,
            json={
                "track": "it_cs",
                "goal_text": "Master AI and algorithms",
                "self_level": "intermediate",
                "weekly_hours": 10,
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert start.status_code == 200, start.text
    body = start.json()
    assert body["provider"] == "llm"
    assert body["fallback_reason"] is None
    prompts = [q["prompt"] for q in body["questions"]]
    assert any("logarithmic worst-case comparisons" in p for p in prompts)
    assert all("Fake prompt" not in p for p in prompts)
    assert len(body["questions"]) == 4
