"""Regressions from the lecturer test run of 2026-12-20 (#578, #579, #580, #583)."""

import json
from pathlib import Path

import pytest
from alembic.config import Config
from conftest import availability, plan, task
from sqlalchemy import create_engine, select, text
from test_companion import context

from alembic import command
from app.companion import Companion, compute_unlocks
from app.companion.engagement import SCENES, compute_triggers
from app.formative import SourcePassage, generate_formative_questions
from app.formative.filters import is_syllabus_trivia
from app.formative.generator import outline_anchor
from app.llm import LLMResult
from app.onboarding import map_goal_to_courses
from app.onboarding.frameworks import (
    COURSE_CODE_MAP,
    load_domain_framework,
    node_topics,
)
from app.onboarding.goal_mapper import GoalNotCoveredError
from assistant.backend.formative_repository import ensure_course_outline
from assistant.backend.models import Course, FormativeAssessment, RoadmapNode, Source

ROOT = Path(__file__).resolve().parents[1]
VI_FIRST = [("user", "Chào Mina, mình hơi nản."), ("assistant", "Cố lên nhé, mình ở đây!")]


class _Replies:
    """A chat model that answers with each text in turn and keeps every request."""

    def __init__(self, *texts):
        self.texts, self.calls = list(texts), []

    def complete(self, messages):
        self.calls.append(messages)
        return self.texts[min(len(self.calls), len(self.texts)) - 1]


def test_a_reply_pulled_into_the_other_language_is_asked_for_again():
    provider = _Replies("Deadlock là khi hai tiến trình chờ nhau.", "A deadlock is when two processes wait for each other.")
    reply = Companion(provider).reply(context(history=VI_FIRST), "What is a deadlock?")
    assert reply.text == "A deadlock is when two processes wait for each other."
    assert reply.provider == "llm"
    assert "entirely in English" in provider.calls[1][-1]["content"]


def test_a_reply_in_the_right_language_is_not_asked_for_twice():
    provider = _Replies("A deadlock is when two processes wait for each other.")
    Companion(provider).reply(context(history=VI_FIRST), "What is a deadlock?")
    assert len(provider.calls) == 1


def test_when_the_rewrite_fails_too_the_first_reply_is_kept():
    provider = _Replies("Deadlock là khi hai tiến trình chờ nhau.")
    reply = Companion(provider).reply(context(history=VI_FIRST), "What is a deadlock?")
    assert reply.text == "Deadlock là khi hai tiến trình chờ nhau." and len(provider.calls) == 2


def test_scenes_and_triggers_speak_the_app_language():
    vi = compute_unlocks(5, 0, "buddy", "vi")
    assert vi["unlocked_count"] == 2 and vi["scenes"][0]["title"] == "Bàn học"
    assert compute_unlocks(0, 0, "girlfriend")["scenes"][0]["title"] == "Cozy Desk"
    assert all(value for scene in SCENES for value in vars(scene).values())
    trigger, = compute_triggers(
        done_nodes_recent=2, recent_milestone_title=None, streak_days=0, missed_sessions_7d=0,
        daily_goal_met=False, language="vi",
    )
    assert "2 chủ đề" in trigger["message"] and trigger["cta_page"] == "Roadmap"


OUTLINE = SourcePassage(
    source_ref="CS333.txt · p.1", source_page=1, origin="ai_formative", is_paginated=True, source_id="s1",
    text="""COURSE SYLLABUS
LEARNING OUTCOMES
CLO1: Explain process management, threads and CPU scheduling.
WEEKLY SCHEDULE
Week 4: CPU scheduling algorithms
Week 6: Deadlocks
TEXTBOOKS
Operating System Concepts, 10th Edition, Wiley (required).""",
)


def _item(prompt, kind="multiple_choice", index=2, **extra):
    choices = ["True", "False"] if kind == "true_false" else ["FIFO", "LRU", "Round robin", "Banker"]
    return {"kind": kind, "prompt": prompt, "choices": choices, "correct_index": index,
            "quote": "invented", "source_ref": "invented", "source_page": 99,
            "explanation": "Round robin gives each process a time slice in turn.", **extra}


class _QuizModel:
    """A live-looking model that returns the given question sets in turn."""

    def __init__(self, *sets):
        self.sets, self.prompts = list(sets), []

    def complete(self, prompt, **kwargs):
        self.prompts.append((kwargs.get("system"), prompt))
        items = self.sets[min(len(self.prompts), len(self.sets)) - 1]
        return LLMResult(json.dumps({"questions": items}), 1, 1, 0.0)


GOOD = [
    _item("Which algorithm gives every ready process a fixed time slice?"),
    _item("Shortest-job-first can starve long processes.", "true_false", 0),
    _item("What does a larger time quantum make round robin behave like?", index=0),
]


def test_outline_only_stage_is_asked_about_its_topic_and_cites_the_outline_line():
    assert outline_anchor("CPU scheduling algorithms", [OUTLINE])[1] == "Week 4: CPU scheduling algorithms"
    model = _QuizModel(GOOD)
    result = generate_formative_questions("CPU scheduling algorithms", [OUTLINE], llm=model, language="en", mode="mixed")
    assert [q.prompt for q in result.questions] == [item["prompt"] for item in GOOD]
    for q in result.questions:  # ADR 004 option B: page and verbatim quote, never the model's own
        assert (q.source_ref, q.source_page) == ("CS333.txt · p.1", 1)
        assert q.quote == "Week 4: CPU scheduling algorithms"
    assert "only uploaded the course outline" in model.prompts[0][0]


def test_outline_only_stage_drops_questions_about_the_syllabus_and_asks_again():
    trivia = [_item("In which week is CPU scheduling covered?"), _item("CLO1 requires learners to explain what?"),
              _item("Which algorithm suits batch jobs?", explanation="")]
    model = _QuizModel(trivia, GOOD)
    result = generate_formative_questions("CPU scheduling algorithms", [OUTLINE], llm=model, language="en", mode="mixed")
    assert len(model.prompts) == 2
    assert not any(is_syllabus_trivia(q.prompt) for q in result.questions)
    assert {q.prompt for q in result.questions} == {item["prompt"] for item in GOOD}


def test_a_content_page_still_needs_the_answer_on_the_page():
    page = SourcePassage(source_ref="l.pdf · p.1", source_page=1, origin="ai_formative", is_paginated=True, source_id="s",
                         text="A process is a program in execution. A context switch saves the state of the old process.")
    assert outline_anchor("Processes", [OUTLINE, page]) is None
    result = generate_formative_questions("Processes", [page], llm=_QuizModel(GOOD), language="en")
    assert all(q.prompt not in {item["prompt"] for item in GOOD} for q in result.questions)


def _auth(client, email):
    body = client.post("/api/v1/auth/register", json={
        "email": email, "password": "Thu-nghiem-252", "name": "QA", "birth_year": 2000}).json()
    return {"Authorization": "Bearer " + body["access_token"]}


_LESSON = (
    b"Processes are programs in execution and each one owns an address space. "
    b"A context switch saves the registers of the old process and loads the new ones. "
    b"The process control block stores the state, the program counter and the registers. "
    b"Shared memory lets cooperating processes exchange data through one region. "
    b"Message passing lets processes communicate without sharing an address space. "
    b"A zombie process has finished but its parent has not read its exit status. "
    b"The scheduler picks the next ready process from the ready queue. "
    b"Threads of one process share its code, its data and its open files."
)


def _course(client, headers, topics=6):
    course = client.post("/api/v1/courses", headers=headers, json={"title": "OS", "code": "CS333", "language": "en"}).json()
    nodes = [{"title": f"Processes {i}", "week": i, "type": "topic"} for i in range(1, topics + 1)]
    nodes.append({"title": "Midterm exam", "week": topics + 1, "type": "milestone"})
    roadmap = client.post(f"/api/v1/courses/{course['id']}/roadmap:generate", headers=headers, json={"nodes": nodes}).json()
    up = client.post(f"/api/v1/courses/{course['id']}/sources", headers=headers,
                     files={"file": ("lesson.txt", _LESSON, "text/plain")}, data={"kind": "material"})
    assert up.status_code == 201, up.text
    return course, [n for n in roadmap["nodes"] if n["type"] == "topic"]


def _take(app, client, headers, node_id, *, correct=True):
    served = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment", headers=headers).json()
    with app.state.database.sessions() as db:
        rows = {r.id: r for r in db.scalars(select(FormativeAssessment).where(FormativeAssessment.node_id == node_id))}
    answers = [{"question_id": q["id"], "selected_index": (rows[q["id"]].correct_index + (0 if correct else 1)) % len(q["choices"])}
               for q in served["questions"]]
    graded = client.post(f"/api/v1/roadmap-nodes/{node_id}/assessment:submit", headers=headers, json={"answers": answers})
    assert graded.status_code == 200, graded.text
    return served["questions"], graded.json()


def test_passing_stage_checks_unlocks_scenes_and_ticking_known_does_not(app, client):
    studied, ticked = _auth(client, "studied@example.com"), _auth(client, "ticked@example.com")
    _, nodes = _course(client, studied)
    for node in nodes[:5]:
        assert _take(app, client, studied, node["id"])[1]["passed"]
    unlocks = client.get("/api/v1/ai/status", headers=studied).json()["unlocks"]
    assert (unlocks["done_nodes"], unlocks["unlocked_count"]) == (5, 2)

    _, nodes = _course(client, ticked)
    for node in nodes:
        assert client.put(f"/api/v1/roadmap-nodes/{node['id']}/known", headers=ticked, json={"known": True}).status_code == 200
    unlocks = client.get("/api/v1/ai/status", headers=ticked).json()
    assert unlocks["unlocks"]["unlocked_count"] == 1 and unlocks["triggers"] == []


def test_a_passed_stage_leaves_today_and_progress_counts_topics_only(app, client):
    headers = _auth(client, "today@example.com")
    _, nodes = _course(client, headers, topics=2)
    assert _take(app, client, headers, nodes[0]["id"])[1]["passed"]
    today = client.get("/api/v1/today", headers=headers).json()
    listed = {(i["kind"], i["node_id"]) for i in [*today["items"], *today["deferred"]]}
    assert ("study", nodes[0]["id"]) not in listed
    assert not any(kind == "review" for kind, _ in listed)  # the Review page hides these cards
    (course,) = client.get("/api/v1/program-map", headers=headers).json()["courses"]
    assert course["progress_pct"] == 50.0  # 1 of 2 topics; the exam is not a stage


def test_a_retake_serves_other_questions_and_an_untouched_set_stays(app, client):
    headers = _auth(client, "retake@example.com")
    _, nodes = _course(client, headers, topics=1)
    url = f"/api/v1/roadmap-nodes/{nodes[0]['id']}/assessment"
    first = client.get(url, headers=headers).json()["questions"]
    assert client.get(url, headers=headers).json()["questions"] == first
    taken, graded = _take(app, client, headers, nodes[0]["id"], correct=False)
    assert taken == first and not graded["passed"]
    again = client.get(url, headers=headers).json()["questions"]
    assert {q["id"] for q in again}.isdisjoint(q["id"] for q in first)
    assert {q["prompt"] for q in again} != {q["prompt"] for q in first}


def test_a_course_takes_the_title_its_syllabus_states(client):
    headers = _auth(client, "title@example.com")
    course = client.post("/api/v1/courses", headers=headers, json={"title": "A03 CS333 operating systems"}).json()
    url = f"/api/v1/courses/{course['id']}"
    renamed = client.patch(url, headers=headers, json={"title": "Operating Systems", "code": "CS333"})
    assert renamed.status_code == 200
    assert (renamed.json()["title"], renamed.json()["code"], renamed.json()["hidden"]) == ("Operating Systems", "CS333", False)
    kept = client.patch(url, headers=headers, json={"hidden": True, "title": None}).json()
    assert (kept["title"], kept["hidden"]) == ("Operating Systems", True)
    assert client.patch(url, headers=headers, json={"title": "  "}).status_code == 422
    assert client.patch(url, headers=_auth(client, "other@example.com"), json={"title": "x"}).status_code == 404


def test_extending_free_time_keeps_planned_sessions_that_still_fit(client, headers):
    availability(client, headers)
    task(client, headers)
    planned = plan(client, headers)["entries"]
    assert len(planned) == 2
    windows = [
        {k: w[k] for k in ("starts_at", "ends_at")}
        for w in client.get("/api/v1/availability", headers=headers).json()
    ]

    def put(windows, **extra):
        res = client.put(
            "/api/v1/availability", headers=headers, json={"windows": windows, **extra}
        )
        assert res.status_code == 200, res.text
        return client.get("/api/v1/schedule", headers=headers).json()

    later = {"starts_at": "2030-03-04T09:00:00+07:00", "ends_at": "2030-03-04T10:00:00+07:00"}
    assert len(put([*windows, later], keep_sessions=True)) == 2
    # A session outside the new windows goes; without the flag every future one does.
    first = {k: planned[0][k] for k in ("starts_at", "ends_at")}
    assert len(put([first], keep_sessions=True)) == 1
    assert put([first]) == []


def test_migration_0052_names_old_courses_after_their_syllabus(tmp_path):
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    engine = create_engine(f"sqlite:///{(tmp_path / 'titles.db').as_posix()}")
    try:
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "0051_course_language_backfill")
        with engine.begin() as conn:
            conn.execute(text(
                "INSERT INTO users (id, email, password_hash) VALUES ('u1', 'a@example.com', 'h')"))
            for cid, title, parsed in (
                ("from-file", "A03 CS333 operating systems", "Operating Systems"),
                ("renamed", "My OS course", "Operating Systems"),
                ("no-title", "A03 CS333 operating systems", ""),
                ("ws-title", "A03 CS333 operating systems", "\t\n  "),
            ):
                conn.execute(text("INSERT INTO courses (id, owner_id, title) VALUES (:i, 'u1', :t)"),
                             {"i": cid, "t": title})
                conn.execute(text("INSERT INTO course_info (course_id, title) VALUES (:i, :t)"),
                             {"i": cid, "t": parsed})
                conn.execute(text(
                    "INSERT INTO sources (id, course_id, file_name, page, text) "
                    "VALUES (:i, :i, 'A03_CS333_operating_systems.txt', 1, 'x')"), {"i": cid})
        with engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
        with engine.connect() as conn:
            titles = dict(conn.execute(text("SELECT id, title FROM courses")).all())
        assert titles == {
            "from-file": "Operating Systems",
            "renamed": "My OS course",
            "no-title": "A03 CS333 operating systems",
            "ws-title": "A03 CS333 operating systems",
        }
    finally:
        engine.dispose()


class _GoalModel:
    def __init__(self, answer):
        self.answer = answer

    def complete(self, prompt, **kwargs):
        return LLMResult(json.dumps(self.answer), 1, 1, 0.0)


@pytest.mark.parametrize("goal", ["grandmaster chess", "asdf qwer zxcv", "learn to cook pho", "học nấu ăn", "how to be happy"])
def test_a_goal_outside_the_track_gets_no_computer_science_quiz(client, headers, goal):
    body = {"track": "it_cs", "goal_text": goal, "self_level": "basic"}
    res = client.post("/api/v1/onboarding/diagnostic:start", headers=headers, json=body)
    assert (res.status_code, res.json()["detail"]) == (422, "goal_not_covered")
    # The model's refusal counts even when it names a course anyway.
    with pytest.raises(GoalNotCoveredError):
        map_goal_to_courses(
            "it_cs", goal, "basic", llm=_GoalModel({"in_scope": False, "course_ids": ["nmlt"]}))


@pytest.mark.parametrize(("track", "goal"), [
    ("it_cs", "I want to learn coding"), ("it_cs", "Tôi muốn học công nghệ thông tin"),
    ("k12_vn", "Ôn thi học kỳ lớp 11")])
def test_a_broad_goal_in_the_field_still_starts_from_the_core_courses(track, goal):
    assert map_goal_to_courses(track, goal, "basic")[0]


def _goal_first_stage(client, headers, **changes):
    body = {"track": "it_cs", "goal_text": "Learn algorithms and data structures",
            "self_level": "basic", **changes}
    start = client.post("/api/v1/onboarding/diagnostic:start", headers=headers, json=body).json()
    done = client.post(
        f"/api/v1/onboarding/diagnostic/{start['diagnostic_id']}:submit", headers=headers,
        json={"answers": [{"question_id": q["id"], "selected_index": None, "unsure": True}
                          for q in start["questions"]]})
    assert done.status_code == 200, done.text
    return done.json()["program_map"]


def test_a_goal_first_stage_can_be_tested_without_uploading_anything(client, app, headers):
    program = _goal_first_stage(client, headers)
    node = program["up_next"]["node_id"]
    url = f"/api/v1/roadmap-nodes/{node}/assessment"
    with app.state.database.sessions() as db:
        assert db.scalars(select(Source.id)).all() == []
    client.get(url, headers=headers)
    client.get(url, headers=headers)
    with app.state.database.sessions() as db:
        stage = db.get(RoadmapNode, node)
        (outline,) = db.scalars(select(Source)).all()  # stored once
        assert outline.kind == "syllabus" and stage.title in outline.text
        assert "Pathly" in outline.file_name


@pytest.mark.parametrize("track", ["it_cs", "k12_vn"])
@pytest.mark.parametrize("language", ["en", "vi"])
def test_every_built_in_stage_is_named_by_its_course_outline(app, account, track, language):
    with app.state.database.sessions() as db:
        for entry in load_domain_framework(track)["nodes"]:
            code = entry.get("code") or COURSE_CODE_MAP.get(entry["id"], entry["id"].upper())
            course = Course(owner_id=account["user"]["id"], title=entry["name"], code=code,
                            origin="curriculum_seed", language=language,
                            level="k12" if track == "k12_vn" else "university")
            db.add(course)
            db.flush()
            ensure_course_outline(db, course, None)
            source = db.scalar(select(Source).where(Source.course_id == course.id))
            passage = SourcePassage(
                source_ref="o · p.1", source_page=1, text=source.text, is_outline=True)
            for topic in node_topics(entry, language):
                assert outline_anchor(topic, [passage]), (entry["id"], topic)


def test_only_built_in_courses_get_an_outline(app, account):
    with app.state.database.sessions() as db:
        for origin, code in (("ai_draft", "MTH251"), ("curriculum_seed", "XYZ999"),
                             ("syllabus_import", "MTH251")):
            course = Course(owner_id=account["user"]["id"], title="C", code=code, origin=origin)
            db.add(course)
            db.flush()
            ensure_course_outline(db, course, None)
        assert db.scalars(select(Source.id)).all() == []


def test_a_pronoun_does_not_make_an_unrelated_goal_broad():
    with pytest.raises(GoalNotCoveredError):
        map_goal_to_courses("k12_vn", "Anh muốn học nấu ăn", "basic")


@pytest.mark.parametrize(("track", "goal"), [
    ("k12_vn", "học chụp ảnh"),
    ("k12_vn", "cắm hoa"),
    ("k12_vn", "tâm lý"),
    ("k12_vn", "đọc tin tức"),
    ("it_cs", "workout program"),
    ("it_cs", "play cs"),
])
def test_ambiguous_single_word_cues_do_not_match_broad_goals(track, goal):
    with pytest.raises(GoalNotCoveredError):
        map_goal_to_courses(track, goal, "basic")


@pytest.mark.parametrize(("track", "goal"), [
    ("k12_vn", "ôn thi môn toán"),
    ("it_cs", "learn software engineering"),
])
def test_unambiguous_domain_goals_still_map_to_courses(track, goal):
    assert map_goal_to_courses(track, goal, "basic")[0]


def test_outline_anchor_llm_failure_returns_empty_instead_of_synthesizing():
    from app.llm import RetryableError

    class FailingModel:
        def complete(self, prompt, **kwargs):
            raise RetryableError("rate limit")

    result = generate_formative_questions(
        "CPU scheduling algorithms", [OUTLINE], llm=FailingModel(), language="en", mode="mixed"
    )
    assert result.questions == []
    assert result.provider == "offline"
    assert result.fallback_reason is not None


def test_outline_anchor_normalizes_kind_whitespace_and_case():
    mixed_case = [
        _item("Which algorithm gives every ready process a fixed time slice?", kind=" Multiple_Choice "),
        {**_item("Shortest-job-first can starve long processes.", kind="true_false", index=0), "kind": " TRUE_FALSE "},
        _item("What does a larger time quantum make round robin behave like?", kind="multiple_choice", index=0),
    ]
    result = generate_formative_questions(
        "CPU scheduling algorithms", [OUTLINE], llm=_QuizModel(mixed_case), language="en", mode="mixed"
    )
    assert len(result.questions) == 3


def test_outline_mixed_mode_accepts_three_mcq_only_llm_items():
    mcq_only = [
        _item("Which algorithm gives every ready process a fixed time slice?"),
        _item("Which scheduling policy minimizes average waiting time for known burst lengths?", index=1),
        _item("What does a larger time quantum make round robin behave like?", index=0),
    ]
    result = generate_formative_questions(
        "CPU scheduling algorithms", [OUTLINE], llm=_QuizModel(mcq_only), language="en", mode="mixed"
    )
    assert result.provider == "llm"
    assert [q.prompt for q in result.questions] == [item["prompt"] for item in mcq_only]
    assert all(q.kind == "multiple_choice" for q in result.questions)


def test_full_lecture_notes_under_syllabus_kind_are_not_marked_outline(app, client, headers):
    from assistant.backend.formative_repository import _node_passages

    course = client.post(
        "/api/v1/courses", headers=headers, json={"title": "OS", "code": "CS333", "language": "en"}
    ).json()
    roadmap = client.post(
        f"/api/v1/courses/{course['id']}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Processes", "week": 1, "type": "topic"}]},
    ).json()
    node_id = roadmap["nodes"][0]["id"]
    with app.state.database.sessions() as db:
        db.add_all([
            Source(
                course_id=course["id"],
                file_name="lecture_notes.txt",
                page=1,
                kind="syllabus",
                text=_LESSON.decode("utf-8"),
            ),
            Source(
                course_id=course["id"],
                file_name="overview_outline.txt",
                page=1,
                kind="syllabus",
                text=OUTLINE.text,
            ),
        ])
        db.commit()
        passages = _node_passages(db, node_id, "Processes", course["id"])
    by_ref = {p.source_ref.split(" · ", 1)[0]: p.is_outline for p in passages}
    assert by_ref["lecture_notes.txt"] is False
    assert by_ref["overview_outline.txt"] is True


def test_companion_rewrite_accumulates_usage_on_wrong_language_and_guards_none_tokens():
    class UsageReplies:
        def __init__(self, responses):
            self.responses = list(responses)
            self.calls = 0
            self.last_usage = None

        def complete(self, messages):
            text, usage = self.responses[self.calls]
            self.calls += 1
            self.last_usage = usage
            return text

    # Rewrite stays in wrong language: usage from BOTH calls must still be summed.
    provider = UsageReplies([
        ("Deadlock là khi hai tiến trình chờ nhau.", (10, 5, 0.001)),
        ("Deadlock vẫn là tiếng Việt ở lần viết lại.", (8, 4, 0.002)),
    ])
    reply = Companion(provider).reply(context(history=VI_FIRST), "What is a deadlock?")
    assert (reply.input_tokens, reply.output_tokens) == (18, 9)
    assert reply.cost_usd == pytest.approx(0.003)

    # Rewrite reports None token counts: must not raise TypeError.
    none_provider = UsageReplies([
        ("Deadlock là khi hai tiến trình chờ nhau.", (10, 5, 0.001)),
        ("A deadlock is when two processes wait for each other.", (None, None, None)),
    ])
    reply2 = Companion(none_provider).reply(context(history=VI_FIRST), "What is a deadlock?")
    assert (reply2.input_tokens, reply2.output_tokens) == (10, 5)
    assert reply2.cost_usd is None


def test_course_update_strips_code_and_rejects_nul_characters(client):
    headers = _auth(client, "nulcheck@example.com")
    course = client.post("/api/v1/courses", headers=headers, json={"title": "OS"}).json()
    url = f"/api/v1/courses/{course['id']}"
    assert client.patch(url, headers=headers, json={"title": "OS\x00Bad"}).status_code == 422
    assert client.patch(url, headers=headers, json={"code": "CS333\x00"}).status_code == 422
    updated = client.patch(url, headers=headers, json={"code": "  CS333  "})
    assert updated.status_code == 200
    assert updated.json()["code"] == "CS333"


def test_third_assessment_attempt_remembers_attempt_one_prompts(app, client):
    from assistant.backend.formative_repository import _graded_prompts

    headers = _auth(client, "attempt3@example.com")
    _, nodes = _course(client, headers, topics=1)
    node_id = nodes[0]["id"]
    first_qs, _ = _take(app, client, headers, node_id, correct=False)
    first_prompts = {q["prompt"] for q in first_qs}
    second_qs, _ = _take(app, client, headers, node_id, correct=False)
    second_prompts = {q["prompt"] for q in second_qs}
    with app.state.database.sessions() as db:
        current_rows = list(
            db.scalars(select(FormativeAssessment).where(FormativeAssessment.node_id == node_id))
        )
        user_id = current_rows[0].user_id
        remembered = set(_graded_prompts(db, current_rows, node_id, user_id))
    assert first_prompts <= remembered
    assert second_prompts <= remembered
    history = client.get(f"/api/v1/roadmap-nodes/{node_id}/assessment/attempts", headers=headers)
    assert history.status_code == 200
    assert all("seen_prompts" not in row for row in history.json()["attempts"])
