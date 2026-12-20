"""Follow-ups from the #551/#552 reviews (#553)."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic.config import Config
from conftest import register
from sqlalchemy import create_engine, func, inspect, select

from alembic import command
from app.llm import FakeLLM
from app.syllabus.synthetic_codes import (
    SYNTHETIC_HASH_PREFIX_LEN,
    course_title_slug,
)
from assistant.backend.models import Course, User
from assistant.backend.program_repository import (
    import_program_curriculum,
    will_invoke_program_import_llm,
)
from assistant.backend.provider_quota import QuotaConfigError, parse_limits
from assistant.backend.rate_limit import LLM_DAILY_QUOTA_ENV

REPO_ROOT = Path(__file__).resolve().parents[1]
SYLLABUS_TEXT = (
    "CS101 Intro to Algorithms\n"
    "Course outcomes:\n"
    "CLO1 Analyze asymptotic running time of recursive algorithms.\n"
    "Week 1: Asymptotic notation and recurrences\n"
    "Week 2: Sorting and divide-and-conquer\n"
    "Assessment: Midterm 40%, Final 60%\n"
)


def auth(token):
    return {"Authorization": "Bearer " + token}


# --- ProfilePatch / Register validation -------------------------------------


def test_profile_name_with_a_nul_character_is_a_422(client):
    token = register(client)["access_token"]
    before = client.get("/api/v1/me", headers=auth(token)).json()

    response = client.patch("/api/v1/me", headers=auth(token), json={"name": "a\x00b"})

    assert response.status_code == 422, response.text
    assert client.get("/api/v1/me", headers=auth(token)).json() == before


def test_register_name_with_a_nul_character_is_a_422(client):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "name": "a\x00b",
            "email": "nul@example.com",
            "password": "correct-horse-123",
            "birth_year": 2004,
        },
    )
    assert response.status_code == 422, response.text


def test_profile_timezone_is_stripped_before_it_is_checked(client):
    token = register(client)["access_token"]

    response = client.patch(
        "/api/v1/me", headers=auth(token), json={"timezone": "  Asia/Saigon "}
    )

    assert response.status_code == 200, response.text
    assert response.json()["timezone"] == "Asia/Saigon"


@pytest.mark.parametrize("value", ["", "   ", "A" * 65])
def test_profile_timezone_must_fit_the_column(client, value):
    token = register(client)["access_token"]

    response = client.patch("/api/v1/me", headers=auth(token), json={"timezone": value})

    assert response.status_code == 422, response.text


def test_register_timezone_must_fit_the_column(client):
    response = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Long",
            "email": "long-tz@example.com",
            "password": "correct-horse-123",
            "birth_year": 2004,
            "timezone": "A" * 65,
        },
    )
    assert response.status_code == 422, response.text


# --- LLM_DAILY_QUOTA config errors are not user errors ----------------------


def test_malformed_quota_is_a_config_error_and_still_a_value_error():
    with pytest.raises(QuotaConfigError):
        parse_limits(LLM_DAILY_QUOTA_ENV, "all=abc")
    assert issubclass(QuotaConfigError, ValueError)


def test_malformed_llm_daily_quota_is_not_reported_as_a_bad_syllabus(
    client, monkeypatch: pytest.MonkeyPatch
):
    llm = FakeLLM(responses={"": '{"course_info":{"title":"CS101"},"weeks":[]}'})
    monkeypatch.setattr("assistant.backend.routes_syllabus.get_client", lambda: llm)
    monkeypatch.setattr("assistant.backend.routes_core.get_client", lambda: llm)
    token = register(client)["access_token"]
    course = client.post(
        "/api/v1/courses", json={"title": "CS101"}, headers=auth(token)
    ).json()["id"]
    monkeypatch.setenv(LLM_DAILY_QUOTA_ENV, "all=abc")

    # Before #553 this came back as 422 invalid_syllabus; now the deploy error
    # propagates (a 500 in production) and names the variable.
    with pytest.raises(QuotaConfigError, match=LLM_DAILY_QUOTA_ENV):
        client.post(
            f"/api/v1/courses/{course}/syllabus:parse",
            json={"text": SYLLABUS_TEXT, "use_llm": True},
            headers=auth(token),
        )


# --- program-map:import pre-check keeps by_code in step with the import -----


def test_import_precheck_follows_a_code_taken_over_by_title(app, client):
    del client
    title = "Introduction to Programming"
    slug = course_title_slug(title)
    old_code = slug[:32].rstrip("-")
    new_code = slug[:SYNTHETIC_HASH_PREFIX_LEN].rstrip("-") + "-ABC123"
    payload = {
        "courses": [
            # Same course under a newer generated code scheme: the import keeps it
            # and from now on knows it by new_code too.
            {"code": new_code, "title": title},
            # Same code, other wording of the title: still that one course.
            {"code": new_code, "title": "Intro Programming"},
        ],
        "auto_link_prereqs": True,
    }
    scripted = FakeLLM(responses={"": '{"edges":[]}'})
    with app.state.database.sessions() as db:
        user = User(email="precheck@example.com", name="P", password_hash="x", birth_year=2004)
        db.add(user)
        db.flush()
        db.add(Course(owner_id=user.id, title=title, code=old_code))
        db.commit()

        assert will_invoke_program_import_llm(db, user, payload, scripted) is False

        import_program_curriculum(db, user, payload, app.state.now(), llm=None)
        owned = db.scalar(
            select(func.count()).select_from(Course).where(Course.owner_id == user.id)
        )
        assert owned == 1


# --- Shared-quota indexes ----------------------------------------------------


def test_rate_limit_events_has_indexes_for_shared_quota(tmp_path: Path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'idx.db').as_posix()}")
    config = Config(str(REPO_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    with engine.begin() as conn:
        config.attributes["connection"] = conn
        command.upgrade(config, "head")
    with engine.connect() as conn:
        indexes = {
            ix["name"]: ix["column_names"]
            for ix in inspect(conn).get_indexes("rate_limit_events")
        }
    engine.dispose()
    assert indexes["ix_rate_limit_events_bucket_created"] == ["bucket", "created_at"]
    assert indexes["ix_rate_limit_events_created"] == ["created_at"]
