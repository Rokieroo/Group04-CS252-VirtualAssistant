"""Tests for Mina roadmap personalization intent, course resolution, and formatting (#331)."""

import pytest
from fastapi.testclient import TestClient

from assistant.backend import personalize_repository, services
from assistant.backend.models import ChatMessage, Course, Roadmap, RoadmapNode


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(client: TestClient, email: str, account_level: str = "university") -> tuple[str, str]:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "Password123",
            "name": "Learner",
            "account_level": account_level,
            "birth_year": 2002 if account_level == "university" else 2010,
        },
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    return body["access_token"], body["user"]["id"]


def _seed_course(
    app,
    user_id: str,
    course_id: str,
    title: str,
    *,
    language: str = "en",
    created_at: str = "2030-01-01 00:00:00",
) -> tuple[str, str, str]:
    with app.state.database.sessions() as db:
        course = Course(
            id=course_id,
            owner_id=user_id,
            title=title,
            language=language,
            created_at=created_at,
        )
        db.add(course)
        db.flush()
        roadmap = Roadmap(
            id=f"rm-{course_id}",
            course_id=course.id,
            user_id=user_id,
            title=f"{title} Roadmap",
        )
        db.add(roadmap)
        db.flush()
        node = RoadmapNode(
            id=f"nd-{course_id}-1",
            roadmap_id=roadmap.id,
            type="topic",
            title=f"{title} Week 1",
            week=1,
            duration_minutes=150,
        )
        db.add(node)
        db.commit()
        return course.id, roadmap.id, node.id


@pytest.mark.parametrize(
    "message",
    [
        'What does "personalize roadmap" mean?',
        "My friend said 'adjust roadmap' earlier",
        "Check `change roadmap` in the UI",
        "Cụm từ “cá nhân hóa lộ trình” nghĩa là gì?",
        "Don't adjust roadmap right now",
        "Please do not personalize my roadmap",
        "Never change roadmap automatically",
        "Stop trying to adjust roadmap",
        "Avoid changing roadmap without asking",
        "Đừng sửa lộ trình của mình",
        "Mình chưa muốn điều chỉnh lộ trình",
        "Mình không muốn cá nhân hóa lộ trình đâu",
        "What is personalize roadmap?",
        "How does adjust roadmap work?",
        "Tính năng điều chỉnh lộ trình hoạt động như thế nào?",
        "The article mentioned personalize roadmap as a concept",
        "If I personalize roadmap, will anything break?",
    ],
)
def test_incidental_quotes_negations_and_mentions_do_not_trigger_proposal(
    app, monkeypatch, message
):
    called = []
    monkeypatch.setattr(
        personalize_repository,
        "propose_roadmap_change_tool",
        lambda *args, **kwargs: called.append(args) or None,
    )
    with TestClient(app) as client:
        tok, uid = _register(client, "neg_quote@example.com")
        _seed_course(app, uid, "crs-neg-1", "Algorithms")

        resp = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={"message": message, "mood": "neutral"},
        )
        assert resp.status_code == 200, resp.text
        assert called == []
        assert "roadmap:accept" not in resp.json()["reply"]


@pytest.mark.parametrize(
    "message",
    [
        "Please adjust roadmap to prepare for my Midterm exam",
        "Can you personalize my roadmap?",
        "Adjust roadmap for 5h/week",
        "I want to change my roadmap for finals",
        "Hãy điều chỉnh lộ trình giúp mình",
        "Bạn sửa lộ trình giúp mình được không?",
        "Mình muốn cá nhân hóa lộ trình ôn thi",
        "Cá nhân hoá lộ trình cho mình nhé",
    ],
)
def test_direct_affirmative_requests_trigger_intent(message):
    assert services._has_direct_roadmap_personalize_intent(message) is True


def test_multiple_courses_require_choice_and_skip_proposal_generation(app, monkeypatch):
    called = []
    monkeypatch.setattr(
        personalize_repository,
        "propose_roadmap_change_tool",
        lambda *args, **kwargs: called.append(args) or None,
    )
    with TestClient(app) as client:
        tok, uid = _register(client, "multi_choose@example.com")
        _seed_course(app, uid, "crs-dsa", "Data Structures", created_at="2030-01-01 00:00:00")
        _seed_course(app, uid, "crs-os", "Operating Systems", created_at="2030-01-02 00:00:00")

        en_resp = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={"message": "Please personalize my roadmap", "mood": "neutral"},
        )
        assert en_resp.status_code == 200, en_resp.text
        en_reply = en_resp.json()["reply"]
        assert called == []
        assert "Data Structures" in en_reply
        assert "Operating Systems" in en_reply
        assert "repeat your full roadmap request" in en_reply.casefold()
        assert "course name" in en_reply.casefold()
        assert "roadmap:accept" not in en_reply

        vi_resp = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={"message": "Hãy điều chỉnh lộ trình giúp mình", "mood": "neutral"},
        )
        assert vi_resp.status_code == 200, vi_resp.text
        vi_reply = vi_resp.json()["reply"]
        assert called == []
        assert "Data Structures" in vi_reply
        assert "Operating Systems" in vi_reply
        assert "tên khóa học" in vi_reply.casefold()
        assert "đầy đủ" in vi_reply.casefold()


def test_explicit_course_id_snapshot_and_title_resolution(app):
    with TestClient(app) as client:
        tok, uid = _register(client, "multi_resolve@example.com")
        other_tok, other_uid = _register(client, "other_resolve@example.com")
        _seed_course(app, other_uid, "crs-foreign", "Foreign Course")
        c_old, _, _ = _seed_course(
            app, uid, "crs-old", "Linear Algebra", created_at="2030-01-01 00:00:00"
        )
        _seed_course(
            app, uid, "crs-new", "Database Systems", created_at="2030-01-02 00:00:00"
        )

        # 1. Explicit course_id selects older owned course instead of newest
        r1 = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={
                "message": "Please adjust roadmap for my midterm",
                "course_id": c_old,
            },
        )
        assert r1.status_code == 200, r1.text
        reply1 = r1.json()["reply"]
        assert "Linear Algebra" in reply1
        assert f"`{c_old}`" in reply1
        assert "Database Systems" not in reply1

        # 2. context_snapshot.course_id selects older owned course
        r2 = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={
                "message": "Please personalize my roadmap",
                "context_snapshot": {"course_id": c_old},
            },
        )
        assert r2.status_code == 200, r2.text
        reply2 = r2.json()["reply"]
        assert "Linear Algebra" in reply2
        assert f"`{c_old}`" in reply2

        # 3. Unambiguous course title in message selects that course
        r3 = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={
                "message": "Please adjust my roadmap for Database Systems",
            },
        )
        assert r3.status_code == 200, r3.text
        reply3 = r3.json()["reply"]
        assert "Database Systems" in reply3
        assert "`crs-new`" in reply3

        # 4. Foreign course_id never targets another user's course
        r4 = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={
                "message": "Please adjust roadmap",
                "course_id": "crs-foreign",
            },
        )
        assert r4.status_code == 200, r4.text
        reply4 = r4.json()["reply"]
        assert "Foreign Course" not in reply4
        assert "which course" in reply4.casefold()
        assert "roadmap:accept" not in reply4
        assert other_tok  # silence unused lint


def test_localized_vietnamese_and_english_proposal_details_and_accept_flow(app):
    with TestClient(app) as client:
        tok, uid = _register(client, "localized_prop@example.com")
        crs_id, rm_id, node_id = _seed_course(
            app, uid, "crs-loc-1", "Giải tích 1", language="vi"
        )

        # Vietnamese turn -> Vietnamese notice + localized summary + indexed details + roadmap:accept
        vi_resp = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={
                "message": "Bạn điều chỉnh lộ trình giúp mình được không?",
                "course_id": crs_id,
            },
        )
        assert vi_resp.status_code == 200, vi_resp.text
        vi_reply = vi_resp.json()["reply"]
        assert "Đề xuất lộ trình `prop_" in vi_reply
        assert "Prepared " not in vi_reply
        assert "Đã chuẩn bị " in vi_reply
        assert "Giải tích 1" in vi_reply
        assert f"`{crs_id}`" in vi_reply
        assert "[0]" in vi_reply
        assert f"`{node_id}`" in vi_reply
        assert "—" in vi_reply
        assert "roadmap:accept" in vi_reply

        # Stored assistant message in DB matches returned reply
        with app.state.database.sessions() as db:
            stored = (
                db.query(ChatMessage)
                .filter(ChatMessage.user_id == uid, ChatMessage.role == "assistant")
                .order_by(ChatMessage.created_at.desc())
                .first()
            )
            assert stored is not None
            assert stored.content == vi_reply

        # Extract proposal_id and verify explicit roadmap:accept works
        prop_start = vi_reply.index("`prop_") + 1
        prop_end = vi_reply.index("`", prop_start)
        proposal_id = vi_reply[prop_start:prop_end]

        acc = client.post(
            f"/api/v1/courses/{crs_id}/roadmap:accept",
            headers=_auth(tok),
            json={"proposal_id": proposal_id, "accepted_change_indices": [0]},
        )
        assert acc.status_code == 200, acc.text
        assert acc.json()["roadmap_id"] == rm_id
        assert acc.json()["applied_count"] == 1

        # English turn -> English notice + course + indexed details + roadmap:accept
        en_resp = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={
                "message": "Please adjust my roadmap for finals",
                "course_id": crs_id,
            },
        )
        assert en_resp.status_code == 200, en_resp.text
        en_reply = en_resp.json()["reply"]
        assert "Roadmap proposal `prop_" in en_reply
        assert "Giải tích 1" in en_reply
        assert f"`{crs_id}`" in en_reply
        assert "[0]" in en_reply
        assert "roadmap:accept" in en_reply


def test_mina_chat_explains_rate_limit_and_retry_guidance(app, clock):
    from datetime import timedelta

    from assistant.backend.models import RoadmapProposal
    from assistant.backend.personalize_repository import PROPOSALS_PER_MINUTE

    with TestClient(app) as client:
        tok, uid = _register(client, "mina_quota@example.com")
        crs_id, rm_id, _ = _seed_course(app, uid, "crs-mina-quota", "Algorithms")
        now = app.state.now()
        with app.state.database.sessions() as db:
            for i in range(PROPOSALS_PER_MINUTE):
                created = now - timedelta(seconds=10)
                db.add(
                    RoadmapProposal(
                        user_id=uid,
                        course_id=crs_id,
                        proposal_id=f"prop-mina-seed-{i}",
                        roadmap_id=rm_id,
                        proposal="{}",
                        snapshot_hash="0" * 64,
                        applied_indices="[]",
                        created_at=created,
                        expires_at=created + timedelta(days=1),
                    )
                )
            db.commit()

        vi_resp = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={
                "message": "Hãy điều chỉnh lộ trình giúp mình",
                "course_id": crs_id,
            },
        )
        assert vi_resp.status_code == 200, vi_resp.text
        vi_reply = vi_resp.json()["reply"]
        assert "giới hạn" in vi_reply.lower()
        assert "giây" in vi_reply.lower()

        en_resp = client.post(
            "/api/v1/ai/chat",
            headers=_auth(tok),
            json={
                "message": "Please adjust my roadmap",
                "course_id": crs_id,
            },
        )
        assert en_resp.status_code == 200, en_resp.text
        en_reply = en_resp.json()["reply"]
        assert "rate limit" in en_reply.lower()
        assert "seconds" in en_reply.lower()
