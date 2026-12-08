"""Roadmap personalization proposal and acceptance tests (#331)."""

from __future__ import annotations

import json

from conftest import register

from app.llm import get_client
from app.llm.base import LLMClient, LLMResult


def _auth(client, email="prop331@example.com"):
    token = register(client, email=email)["access_token"]
    return {"Authorization": f"Bearer {token}"}


class _LiveProposalStub(LLMClient):
    def __init__(self, reply: str):
        self._reply = reply

    def complete(self, prompt: str, *, system: str = "", json_schema=None, max_tokens=1024, temperature=0.2, pdf=None) -> LLMResult:
        return LLMResult(text=self._reply, input_tokens=8, output_tokens=15, cost_usd=0.0)


def test_offline_propose_and_accept_preserves_syllabus_topics(client):
    headers = _auth(client, "offline331@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS163", "language": "en"},
    ).json()

    # Overloaded Week 1 (240 minutes) before a Week 4 Midterm
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Sorting Foundations", "week": 1, "duration_minutes": 120},
                {"title": "Hash Tables & Chaining", "week": 1, "duration_minutes": 120},
                {"title": "Midterm Exam", "kind": "milestone", "week": 4},
            ]
        },
    ).json()
    syllabus_topic_ids = {n["id"] for n in rm["nodes"] if n["type"] == "topic"}

    prop = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:propose",
        headers=headers,
        json={
            "weekly_hours": 2,  # 120 min/week < 240 min
            "target_goal": "Focus on Hash Tables before Midterm",
            "current_level": "basic",
        },
    )
    assert prop.status_code == 200, prop.text
    p_body = prop.json()
    assert p_body["provider"] == "offline"
    assert p_body["fallback_reason"] == "not_configured"
    assert len(p_body["changes"]) >= 2
    actions = {c["action"] for c in p_body["changes"]}
    assert actions & {"split_week", "adjust_minutes", "add_foundation"}

    # Accept all proposed changes
    acc = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:accept",
        headers=headers,
        json={"proposal_id": p_body["proposal_id"]},
    )
    assert acc.status_code == 200, acc.text
    a_body = acc.json()
    assert a_body["proposal_id"] == p_body["proposal_id"]
    assert a_body["applied_count"] >= 2
    assert len(a_body["updated_node_ids"]) >= 2

    # All canonical syllabus topics are preserved in workspace
    ws = client.get(f"/api/v1/courses/{course['id']}/workspace", headers=headers).json()
    ws_ids = {s["node_id"] for s in ws["stages"]}
    assert syllabus_topic_ids <= ws_ids
    # Any added foundation nodes carry origin='user_custom'
    new_nodes = [s for s in ws["stages"] if s["node_id"] not in syllabus_topic_ids and s["type"] == "topic"]
    assert all(n["origin"] == "user_custom" for n in new_nodes)


def test_live_llm_proposal_filters_unknown_ids_and_supports_partial_accept(app, client):
    headers = _auth(client, "live331@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Toán 12", "code": "TOAN12", "language": "vi"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Đạo hàm & Cực trị", "week": 1, "duration_minutes": 90},
                {"title": "Tích phân ứng dụng", "week": 2, "duration_minutes": 90},
            ]
        },
    ).json()
    first_id = rm["nodes"][0]["id"]
    second_id = rm["nodes"][1]["id"]

    llm_reply = json.dumps(
        {
            "summary": "Giảm tải nhẹ Tuần 1 xuống 60 phút và bỏ qua chặng không hợp lệ.",
            "changes": [
                {
                    "node_id": first_id,
                    "action": "adjust_minutes",
                    "from_value": 90,
                    "to_value": 60,
                    "reason": "Phù hợp quỹ 4 giờ/tuần.",
                },
                {
                    "node_id": second_id,
                    "action": "skip_known",
                    "from_value": "available",
                    "to_value": "self_marked",
                    "reason": "Đã nắm vững kiến thức cơ bản.",
                },
                {
                    "node_id": "nonexistent-node-id",
                    "action": "adjust_minutes",
                    "from_value": 60,
                    "to_value": 30,
                    "reason": "Must be filtered out.",
                },
            ],
        }
    )
    app.dependency_overrides[get_client] = lambda: _LiveProposalStub(llm_reply)
    try:
        prop = client.post(
            f"/api/v1/courses/{course['id']}/roadmap:propose",
            headers=headers,
            json={"weekly_hours": 4, "target_goal": "Ôn thi THPT", "current_level": "intermediate"},
        )
    finally:
        app.dependency_overrides.clear()

    assert prop.status_code == 200, prop.text
    p_body = prop.json()
    assert p_body["provider"] == "llm"
    assert p_body["fallback_reason"] is None
    assert len(p_body["changes"]) == 2
    assert all(c["node_id"] != "nonexistent-node-id" for c in p_body["changes"])

    # Accept ONLY index 0
    acc = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:accept",
        headers=headers,
        json={"proposal_id": p_body["proposal_id"], "accepted_change_indices": [0]},
    )
    assert acc.status_code == 200, acc.text
    assert acc.json()["applied_count"] == 1
    assert acc.json()["updated_node_ids"] == [first_id]
