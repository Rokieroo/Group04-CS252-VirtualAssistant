"""Behavioral course insights and Mina multilingual context tests (#325)."""

from __future__ import annotations

import json
from datetime import timedelta

from app.companion.chat import Companion


def _auth(client, email="insights325@example.com", *, account_level="university"):
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Minh",
            "email": email,
            "password": "correct-horse-123",
            "birth_year": 2010 if account_level == "k12" else 2004,
            "account_level": account_level,
        },
    )
    assert resp.status_code == 201, resp.text
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


class _RecordingProvider:
    def __init__(self, reply: str):
        self.reply = reply
        self.last_messages: list[dict] = []

    def complete(self, messages: list[dict]) -> str:
        self.last_messages = messages
        return self.reply


def test_course_insights_tracks_study_to_test_hours_and_tones(client, clock):
    headers = _auth(client, "study325@example.com")
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures", "code": "CS163", "language": "vi"},
    ).json()
    rm = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Hash Tables & Chaining", "week": 1, "duration_minutes": 60},
                {"title": "Binary Search Trees", "week": 2, "duration_minutes": 60},
            ]
        },
    ).json()
    first_node = rm["nodes"][0]["id"]

    # Before opening/testing -> encourage tone
    init_ins = client.get(f"/api/v1/courses/{course['id']}/insights", headers=headers)
    assert init_ins.status_code == 200, init_ins.text
    assert init_ins.json()["tone"] == "encourage"
    assert init_ins.json()["total_stages"] == 2
    assert init_ins.json()["avg_study_to_test_hours"] is None

    # Open material, wait 46 hours, then fail quiz -> nudge tone with 46.0h delta
    assert client.post(f"/api/v1/roadmap-nodes/{first_node}/open", headers=headers).status_code == 204
    clock[0] += timedelta(hours=46)
    test_payload = client.get(
        f"/api/v1/roadmap-nodes/{first_node}/assessment", headers=headers
    ).json()
    fail_answers = [
        {"question_id": q["id"], "selected_index": 0}
        for q in test_payload["questions"]
    ]
    sub_fail = client.post(
        f"/api/v1/roadmap-nodes/{first_node}/assessment:submit",
        headers=headers,
        json={"answers": fail_answers},
    )
    assert sub_fail.status_code == 200
    assert sub_fail.json()["passed"] is False

    nudge_ins = client.get(f"/api/v1/courses/{course['id']}/insights", headers=headers).json()
    assert nudge_ins["tone"] == "nudge"
    assert nudge_ins["avg_study_to_test_hours"] == 46.0
    assert nudge_ins["last_test_score_pct"] < 70
    assert "Tuần 1" in nudge_ins["message_vi"]

    # Pass stage via passing score after a quick 1-hour review -> verify celebrate
    clock[0] += timedelta(hours=1)
    from app.formative.bank import select_bank_passages_and_items

    _, bank_items = select_bank_passages_and_items("Hash Tables & Chaining", limit=5)
    prompt_to_ans = {b.prompt: b.correct_index for b in bank_items}
    pass_answers = [
        {"question_id": q["id"], "selected_index": prompt_to_ans.get(q["prompt"], 1)}
        for q in test_payload["questions"]
    ]
    sub_pass = client.post(
        f"/api/v1/roadmap-nodes/{first_node}/assessment:submit",
        headers=headers,
        json={"answers": pass_answers},
    )
    assert sub_pass.status_code == 200
    assert sub_pass.json()["passed"] is True

    cel_ins = client.get(f"/api/v1/courses/{course['id']}/insights", headers=headers).json()
    assert cel_ins["tone"] == "celebrate"
    assert cel_ins["verified_passed_count"] == 1
    assert cel_ins["last_test_score_pct"] >= 70.0

    # Other user isolation
    other = _auth(client, "other325@example.com")
    assert client.get(f"/api/v1/courses/{course['id']}/insights", headers=other).status_code == 404


def test_mina_replies_in_vietnamese_with_live_insights_and_k12_safety(app, client):
    headers = _auth(client, "mina325@example.com", account_level="k12")
    status = client.get("/api/v1/ai/status", headers=headers).json()
    assert status["girlfriend_access"] == "hidden"

    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Toán 12", "code": "TOAN12", "language": "vi"},
    ).json()
    client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Khảo sát hàm số", "week": 1}]},
    )

    # Offline Vietnamese turn with course_id & context_snapshot
    off_chat = client.post(
        "/api/v1/ai/chat",
        headers=headers,
        json={
            "message": "Mình mới làm test được 50%, hơi nản quá",
            "mood": "stressed",
            "course_id": course["id"],
            "context_snapshot": {
                "last_test_score_pct": 50,
                "active_node_title": "Khảo sát hàm số",
            },
        },
    )
    assert off_chat.status_code == 200, off_chat.text
    off_body = off_chat.json()
    assert off_body["provider"] == "offline"
    assert any(w in off_body["reply"] for w in ("Mina", "Tuần", "Khảo sát hàm số"))

    # Live provider sees course_insights facts and Vietnamese prompt guidance
    recorder = _RecordingProvider(
        "Mina thấy bạn đang học Tuần 1 môn Toán 12 rồi đó, cứ ôn nhẹ 25 phút rồi làm lại nhé!"
    )
    original_provider = app.state.companion.provider
    app.state.companion = Companion(recorder)
    try:
        live_chat = client.post(
            "/api/v1/ai/chat",
            headers=headers,
            json={
                "message": "Mình nên ôn gì tiếp theo cho Tuần 1?",
                "mood": "neutral",
                "course_id": course["id"],
            },
        )
    finally:
        app.state.companion = Companion(original_provider)

    assert live_chat.status_code == 200, live_chat.text
    assert live_chat.json()["provider"] == "llm"
    assert "Toán 12" in live_chat.json()["reply"]
    system_prompt = recorder.last_messages[0]["content"]
    assert "Vietnamese" in system_prompt
    facts_payload = json.loads(recorder.last_messages[1]["content"].split("\n", 1)[1])
    assert facts_payload["course_insights"]["course_id"] == course["id"]
