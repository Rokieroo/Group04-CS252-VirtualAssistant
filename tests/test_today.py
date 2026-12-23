"""What to study today (#158): the pure plan and GET /today for three learner profiles."""

import random
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import text

from app.planner.today import (
    MIN_STUDY_MINUTES,
    REVIEW_MINUTES,
    DueReview,
    LearnerDay,
    StudyNode,
    today,
)
from app.roadmap import Edge
from assistant.backend.models import ReviewCard, RoadmapNode, ScheduleEntry, Task

DAY = datetime(2030, 1, 7, tzinfo=UTC)
END = DAY + timedelta(days=1)


def day(nodes, edges=(), reviews=(), free=((DAY, END),), limit=None):
    return LearnerDay(DAY, END, list(nodes), list(edges), list(reviews), list(free), limit)


def _random_day(rng: random.Random) -> LearnerDay:
    """A DAG of topics and milestones with random edge kinds, progress and free time."""
    count = rng.randint(1, 20)
    ids = [f"n{i}" for i in range(count)]
    nodes = [
        StudyNode(
            key,
            key,
            rng.choice(["topic", "topic", "milestone"]),
            rng.choice([0, 15, 30, 60, 90]),
            done=rng.random() < 0.3,
            due_at=rng.choice([None, DAY + timedelta(days=rng.randint(-3, 20))]),
            release_at=rng.choice([None, DAY + timedelta(days=rng.randint(-7, 7))]),
            planned_today=rng.random() < 0.2,
        )
        for key in ids
    ]
    edges = [
        Edge(ids[a], ids[b], rng.choice(["strict", "covers", "soft"]))
        for a in range(count)
        for b in range(a + 1, count)
        if rng.random() < 0.15
    ]
    reviews = [
        DueReview(f"card{i}", DAY + timedelta(hours=rng.randint(-72, 23)), rng.choice(ids + [None]))
        for i in range(rng.randint(0, 12))
    ]
    start = DAY + timedelta(minutes=rng.randint(0, 1200))
    free = [(start, start + timedelta(minutes=rng.randint(0, 300)))]
    return LearnerDay(DAY, END, nodes, edges, reviews, free)


def _ancestors(learner: LearnerDay, key: str) -> set[str]:
    parents: dict[str, list[str]] = {}
    for edge in learner.edges:
        if edge.kind in {"strict", "covers"}:
            parents.setdefault(edge.child, []).append(edge.parent)
    seen, stack = set(), [key]
    while stack:
        for parent in parents.get(stack.pop(), []):
            if parent not in seen:
                seen.add(parent)
                stack.append(parent)
    return seen


def test_never_suggests_a_node_with_an_unfinished_strict_prerequisite():
    rng = random.Random(158)
    for _ in range(500):
        learner = _random_day(rng)
        done = {node.id for node in learner.nodes if node.done}
        plan = today(learner, DAY + timedelta(minutes=rng.randint(0, 1440)))
        studied = [item.node_id for item in plan.items + plan.deferred if item.kind == "study"]
        for node_id in studied:
            assert node_id not in done
            assert _ancestors(learner, node_id) <= done, node_id
        assert len(studied) == len(set(studied))


def test_total_never_exceeds_the_free_time_left_today():
    rng = random.Random(1158)
    for _ in range(500):
        learner = _random_day(rng)
        now = DAY + timedelta(minutes=rng.randint(0, 1440))
        plan = today(learner, now)
        free = sum(
            max(0, int((min(end, END) - max(start, now)).total_seconds() // 60))
            for start, end in learner.free
        )
        assert plan.free_minutes == free
        assert plan.total_minutes <= plan.free_minutes
        assert all(item.minutes > 0 for item in plan.items)


def test_a_checkpoint_pulls_its_path_forward_with_a_real_reason():
    next_week = DAY + timedelta(days=7)
    learner = day(
        [
            StudyNode("a", "Mảng", "topic", 60, done=True),
            StudyNode("b", "Danh sách liên kết", "topic", 60, release_at=next_week),
            StudyNode("c", "Cây", "topic", 60, release_at=next_week),
            StudyNode("m", "Giữa kỳ", "milestone", 30, due_at=DAY + timedelta(days=6, hours=9)),
        ],
        [Edge("a", "b"), Edge("b", "c"), *(Edge(t, "m", "covers") for t in "abc")],
    )
    plan = today(learner, DAY)
    # "b" opens next week but the midterm needs it; "c" still waits for "b".
    assert [(item.node_id, item.reason) for item in plan.items] == [
        ("b", "Giữa kỳ in 6 days, 2 prerequisite stages left")
    ]
    assert plan.deferred == []


def test_a_milestone_is_reviewed_once_everything_it_covers_is_done():
    learner = day(
        [
            StudyNode("a", "Mảng", "topic", 60, done=True),
            StudyNode("m", "Giữa kỳ", "milestone", 30, due_at=DAY + timedelta(hours=20)),
        ],
        [Edge("a", "m", "covers")],
    )
    (item,) = today(learner, DAY).items
    assert item.node_id == "m"
    assert item.reason.startswith("Giữa kỳ today: prerequisites done, review before the assessment")


def test_reviews_come_first_and_the_rest_is_packed_or_deferred():
    learner = day(
        [
            StudyNode("a", "Mảng", "topic", 120, due_at=DAY + timedelta(days=2)),
            StudyNode("b", "Đồ thị", "topic", 60, due_at=DAY + timedelta(days=5)),
        ],
        reviews=[DueReview(f"c{i}", DAY - timedelta(days=2), "a") for i in range(5)],
        free=[(DAY + timedelta(hours=19), DAY + timedelta(hours=20))],
    )
    plan = today(learner, DAY)
    review, study = plan.items
    assert (review.kind, review.title, review.minutes) == ("review", "Review: Mảng", 5 * REVIEW_MINUTES)
    assert review.reason == "5 FSRS review cards due, oldest overdue by 2 days"
    assert (study.node_id, study.minutes) == ("a", 50)
    assert study.reason == "Due in 2 days · study 50/120 min today"
    assert [item.node_id for item in plan.deferred] == ["b"]
    assert plan.total_minutes == plan.free_minutes == 60


def test_only_the_reviews_that_fit_are_kept():
    learner = day(
        [],
        reviews=[DueReview(f"c{i}", DAY, None) for i in range(10)],
        free=[(DAY, DAY + timedelta(minutes=7))],
    )
    (item,) = today(learner, DAY).items
    assert (item.title, item.minutes, item.item_ids) == ("Review due cards", 6, ("c0", "c1", "c2"))
    assert item.reason.endswith("enough time today for 3/10 cards")


def test_a_sliver_of_time_is_not_worth_starting_a_node():
    learner = day(
        [StudyNode("a", "Mảng", "topic", 60)],
        free=[(DAY, DAY + timedelta(minutes=MIN_STUDY_MINUTES - 1))],
    )
    plan = today(learner, DAY)
    assert plan.items == [] and [item.node_id for item in plan.deferred] == ["a"]


def test_planned_sessions_lead_and_a_week_not_started_waits():
    learner = day(
        [
            StudyNode("later", "Tuần sau", "topic", 30, release_at=END + timedelta(days=1)),
            StudyNode("open", "Đang mở", "topic", 30, due_at=DAY + timedelta(days=1)),
            StudyNode("planned", "Đã xếp", "topic", 30, planned_today=True),
        ]
    )
    plan = today(learner, DAY)
    assert [item.node_id for item in plan.items] == ["planned", "open"]
    assert plan.items[0].reason == "Scheduled on your study plan for today"
    assert plan.items[1].reason == "Due in 1 day"


def test_nodes_on_a_prerequisite_cycle_are_never_suggested():
    learner = day(
        [StudyNode("a", "A", "topic", 30), StudyNode("b", "B", "topic", 30)],
        [Edge("a", "b"), Edge("b", "a")],
    )
    assert today(learner, DAY).items == []


def test_time_already_past_today_does_not_count():
    learner = day([StudyNode("a", "A", "topic", 60)], free=[(DAY, DAY + timedelta(hours=2))])
    plan = today(learner, DAY + timedelta(minutes=90))
    assert plan.free_minutes == 30 and plan.items[0].minutes == 30


def test_the_study_limit_caps_the_day_and_defers_the_rest():
    """#679: free time says when, the Settings limits say how much."""
    nodes = [
        StudyNode("a", "A", "topic", 80, due_at=DAY + timedelta(days=1)),
        StudyNode("b", "B", "topic", 60, due_at=DAY + timedelta(days=2)),
        StudyNode("c", "C", "topic", 60, due_at=DAY + timedelta(days=3)),
    ]
    free = [(DAY + timedelta(hours=18), DAY + timedelta(hours=21))]
    plan = today(day(nodes, free=free, limit=120), DAY)
    assert [(item.node_id, item.minutes) for item in plan.items] == [("a", 80), ("b", 40)]
    assert [item.node_id for item in plan.deferred] == ["c"]
    assert plan.free_minutes == 180  # still the free time, not the limit

    used_up = today(day(nodes, free=free, limit=-30), DAY)
    assert used_up.items == [] and len(used_up.deferred) == 3
    assert today(day(nodes, free=free, limit=500), DAY) == today(day(nodes, free=free), DAY)


def test_sessions_already_planned_today_keep_their_minutes_under_the_limit():
    reviews = [DueReview(f"c{i}", DAY, None) for i in range(20)]
    first = StudyNode("a", "A", "topic", 120, planned_today=True, planned_minutes=60)
    second = StudyNode("b", "B", "topic", 60, planned_today=True, planned_minutes=60)
    plan = today(day([first, second], reviews=reviews, limit=130), DAY)
    assert [(item.node_id, item.minutes) for item in plan.items] == [(None, 10), ("a", 60), ("b", 60)]
    assert plan.deferred == []

    # A short planned session counts too; without one, so little time is not worth starting.
    short = StudyNode("a", "A", "topic", 120, planned_today=True, planned_minutes=15)
    assert [item.minutes for item in today(day([short], limit=15), DAY).items] == [15]
    assert today(day([first], limit=15), DAY).items == []


def test_a_session_whose_stage_is_still_locked_uses_up_the_limit():
    learner = day(
        [
            StudyNode("a", "A", "topic", 60, planned_today=True, planned_minutes=60),
            StudyNode("b", "B", "topic", 60, planned_today=True, planned_minutes=60),
            StudyNode("c", "C", "topic", 60),
        ],
        [Edge("a", "b")],
        limit=120,
    )
    plan = today(learner, DAY)
    assert [(item.node_id, item.minutes) for item in plan.items] == [("a", 60)]
    assert [item.node_id for item in plan.deferred] == ["c"]


def test_no_day_goes_over_its_study_limit():
    rng = random.Random(679)
    for _ in range(500):
        learner = _random_day(rng)
        limit = rng.randint(-30, 240)
        plan = today(replace(learner, limit=limit), DAY)
        assert plan.total_minutes <= max(0, min(limit, plan.free_minutes))
        assert plan.free_minutes == today(learner, DAY).free_minutes


# --- GET /today, one learner per profile ----------------------------------------------

LOCAL = timedelta(hours=7)  # every learner below keeps the default Asia/Ho_Chi_Minh


def _learner(client, name, email, **extra):
    response = client.post(
        "/api/v1/auth/register",
        json={"name": name, "email": email, "password": "correct-horse-123",
              "birth_year": 2004, **extra},
    )
    assert response.status_code == 201, response.text
    return {"Authorization": "Bearer " + response.json()["access_token"]}


def _roadmap(client, headers, nodes, level="university"):
    course = client.post(
        "/api/v1/courses", headers=headers, json={"title": "Course", "level": level}
    ).json()["id"]
    response = client.post(
        f"/api/v1/courses/{course}/roadmap:generate", headers=headers, json={"nodes": nodes}
    )
    assert response.status_code == 201, response.text
    roadmap = response.json()
    return roadmap["id"], {node["title"]: node["id"] for node in roadmap["nodes"]}


def _strict(client, headers, roadmap_id, parent, child):
    response = client.post(
        f"/api/v1/roadmaps/{roadmap_id}/graph/edges",
        headers=headers,
        json={"parent": parent, "child": child, "kind": "strict"},
    )
    assert response.status_code == 201, response.text


def _local(now, hours):
    """``hours`` after local midnight of ``now``'s local day, as a UTC instant."""
    return (now + LOCAL).replace(hour=0, minute=0) - LOCAL + timedelta(hours=hours)


def _free(client, headers, now, *windows):
    body = [
        {"starts_at": _local(now, a).isoformat(), "ends_at": _local(now, b).isoformat()}
        for a, b in windows
    ]
    response = client.put("/api/v1/availability", headers=headers, json={"windows": body})
    assert response.status_code == 200, response.text


def _today(client, headers):
    response = client.get("/api/v1/today", headers=headers)
    assert response.status_code == 200, response.text
    plan = response.json()
    assert plan["total_minutes"] == sum(item["minutes"] for item in plan["items"])
    assert plan["total_minutes"] <= plan["free_minutes"]
    return plan


def _studied(plan, key="items"):
    return [item["node_id"] for item in plan[key] if item["kind"] == "study"]


def _mark_known(app, node_id):
    with app.state.database.sessions() as db:
        db.get(RoadmapNode, node_id).known = "learner"
        db.commit()


def test_university_student_prepares_for_the_midterm(app, client, clock):
    headers = _learner(client, "Minh", "minh@example.com")
    now = clock[0]
    roadmap_id, ids = _roadmap(client, headers, [
        {"title": "Mảng", "week": 1},
        {"title": "Danh sách liên kết", "week": 1},
        {"title": "Cây", "week": 2},
        {"title": "Giữa kỳ", "type": "milestone", "due_at": (now + timedelta(days=6)).isoformat()},
    ])
    _strict(client, headers, roadmap_id, ids["Mảng"], ids["Danh sách liên kết"])
    _free(client, headers, now, (19, 21))

    plan = _today(client, headers)
    assert plan["day"] == "2030-01-07" and plan["free_minutes"] == 120
    assert _studied(plan) == [ids["Mảng"], ids["Cây"]]
    assert {item["reason"] for item in plan["items"]} == {
        "Giữa kỳ in 6 days, 3 prerequisite stages left"
    }
    locked = ids["Danh sách liên kết"]
    assert locked not in _studied(plan) + _studied(plan, "deferred")

    _mark_known(app, ids["Mảng"])
    assert locked in _studied(_today(client, headers))


def test_k12_learner_gets_due_reviews_and_part_of_a_lesson(app, client, clock):
    headers = _learner(client, "An", "an@example.com", birth_year=2014,
                       account_level="k12", parental_consent=True)
    now = clock[0]
    _, ids = _roadmap(client, headers, [
        {"title": "Phân số", "week": 1},
        {"title": "Số thập phân", "week": 2},
        {"title": "Kiểm tra 15 phút", "type": "milestone",
         "due_at": (now + timedelta(days=14)).isoformat()},
    ], level="k12")
    _due_card(app, client, headers, ids["Phân số"], now - timedelta(days=1))
    _free(client, headers, now, (18, 18.75))

    plan = _today(client, headers)
    review, study = plan["items"]
    assert review["kind"] == "review" and review["minutes"] == REVIEW_MINUTES
    assert review["reason"] == "1 FSRS review card due, oldest overdue by 1 day"
    assert study["node_id"] == ids["Phân số"] and study["minutes"] == 45 - REVIEW_MINUTES
    assert study["reason"] == (
        f"Kiểm tra 15 phút in 14 days, 2 prerequisite stages left"
        f" · study {45 - REVIEW_MINUTES}/60 min today"
    )
    assert _studied(plan, "deferred") == [ids["Số thập phân"]]
    assert plan["total_minutes"] == plan["free_minutes"] == 45


def test_self_learner_follows_the_goal_path_around_busy_time(client, clock):
    headers = _learner(client, "Lan", "lan@example.com")
    roadmap_id, ids = _roadmap(client, headers, [
        {"title": "Python cơ bản"}, {"title": "Hàm"}, {"title": "Lớp"},
    ])
    _strict(client, headers, roadmap_id, ids["Python cơ bản"], ids["Hàm"])
    _strict(client, headers, roadmap_id, ids["Hàm"], ids["Lớp"])
    now = clock[0]
    _free(client, headers, now, (8, 10))
    busy = client.post("/api/v1/busy-blocks", headers=headers, json={
        "starts_at": _local(now, 9).isoformat(), "ends_at": _local(now, 9.5).isoformat(),
    })
    assert busy.status_code == 201, busy.text

    plan = _today(client, headers)
    assert plan["free_minutes"] == 90
    assert _studied(plan) == [ids["Python cơ bản"]]
    assert plan["items"][0]["reason"] == "Next stage on the roadmap"
    assert plan["deferred"] == []  # "Hàm" and "Lớp" are locked, not merely out of time


def test_today_only_reads_the_learners_own_roadmaps(client, clock, headers_a, headers_b):
    _roadmap(client, headers_a, [{"title": "Riêng của Lan"}])
    _free(client, headers_b, clock[0], (19, 20))
    plan = _today(client, headers_b)
    assert plan["items"] == [] and plan["deferred"] == []
    assert plan["free_minutes"] == 60


def _limits(client, headers, **limits):
    response = client.patch("/api/v1/me/learning-preferences", headers=headers, json=limits)
    assert response.status_code == 200, response.text


def _session(app, client, headers, now, day_offset, hour, status="planned", minutes=60,
             actual=0, node_id=None):
    """A calendar session ``day_offset`` days from today, of its own task or of ``node_id``."""
    user_id = client.get("/api/v1/me", headers=headers).json()["id"]
    starts = _local(now, 24 * day_offset + hour)
    with app.state.database.sessions() as db:
        task = Task(owner_id=user_id, assignee_id=user_id, title="Lab", duration_minutes=minutes,
                    due_at=now + timedelta(days=6), roadmap_node_id=node_id)
        db.add(task)
        db.flush()
        db.add(ScheduleEntry(user_id=user_id, task_id=task.id, starts_at=starts,
                             ends_at=starts + timedelta(minutes=minutes), status=status,
                             actual_minutes=actual))
        db.commit()


def _three_stages(client, email, now, windows=((17, 22),)):
    headers = _learner(client, "Minh", email)
    _, ids = _roadmap(client, headers, [
        {"title": title, "week": 1, "duration_minutes": 60} for title in ("A", "B", "C")
    ])
    _free(client, headers, now, *windows)
    return headers, ids


def test_today_stays_inside_the_daily_limit(app, client, clock):
    now = clock[0]
    headers, _ = _three_stages(client, "daily@example.com", now)
    assert _today(client, headers)["total_minutes"] == 180  # no limit set: as before
    _limits(client, headers, max_daily_minutes=120)
    plan = _today(client, headers)
    assert (plan["total_minutes"], plan["free_minutes"], len(plan["deferred"])) == (120, 300, 1)

    # Work done today counts by its real minutes, another planned session by its length.
    _session(app, client, headers, now, 0, 7, status="completed", actual=30)
    assert _today(client, headers)["total_minutes"] == 90
    _session(app, client, headers, now, 0, 20, minutes=30)
    plan = _today(client, headers)
    assert (plan["total_minutes"], plan["free_minutes"]) == (60, 270)
    # A missed session is no study, and other days do not count against today.
    _session(app, client, headers, now, 0, 8, status="missed")
    _session(app, client, headers, now, 1, 8)
    assert _today(client, headers)["total_minutes"] == 60


def test_today_stays_inside_what_is_left_of_the_week(app, client, clock):
    now = clock[0] = clock[0] + timedelta(days=2)  # Wednesday
    headers, _ = _three_stages(client, "weekly@example.com", now)
    _limits(client, headers, weekly_hours=6)
    assert _today(client, headers)["total_minutes"] == 180
    # Monday 00:30 local is still Sunday in UTC, and belongs to this week.
    _session(app, client, headers, now, -2, 0.5, status="completed", minutes=120, actual=120)
    _session(app, client, headers, now, 4, 22)  # Sunday evening
    # Neither the week before, the week after, nor an old session nobody checked in.
    _session(app, client, headers, now, -3, 22, status="completed", actual=60)
    _session(app, client, headers, now, 5, 0.5)
    _session(app, client, headers, now, -1, 9)
    assert _today(client, headers)["total_minutes"] == 180
    _session(app, client, headers, now, 3, 9)
    assert _today(client, headers)["total_minutes"] == 120
    _session(app, client, headers, now, 1, 9, minutes=120)
    plan = _today(client, headers)
    assert plan["items"] == [] and len(plan["deferred"]) == 3


def test_a_stage_the_planner_put_on_today_is_not_deferred_by_the_limit(app, client, clock):
    now = clock[0]
    headers, ids = _three_stages(client, "planned@example.com", now)
    _limits(client, headers, weekly_hours=2, max_daily_minutes=60)
    _session(app, client, headers, now, 0, 18, node_id=ids["C"])
    _session(app, client, headers, now, 1, 18, node_id=ids["B"])
    plan = _today(client, headers)
    assert _studied(plan) == [ids["C"]] and plan["total_minutes"] == 60
    assert set(_studied(plan, "deferred")) == {ids["A"], ids["B"]}


def _due_card(app, client, headers, node_id, due_at):
    """A review card on ``node_id`` that fell due at ``due_at``."""
    user_id = client.get("/api/v1/me", headers=headers).json()["id"]
    concept_id, source_id, item_id = str(uuid4()), str(uuid4()), str(uuid4())
    with app.state.database.sessions() as db:
        course_id = db.scalar(text(
            "SELECT r.course_id FROM roadmaps r JOIN roadmap_nodes n ON n.roadmap_id = r.id "
            "WHERE n.id = :n"), {"n": node_id})
        db.execute(text("INSERT INTO concepts (id, course_id, slug, title, source_pages) "
                        "VALUES (:id, :c, 'phan-so', 'Phân số', '[1]')"),
                   {"id": concept_id, "c": course_id})
        db.execute(text("INSERT INTO sources (id, course_id, file_name, page, text) "
                        "VALUES (:id, :c, 'toan.pdf', 1, 'Bài 1')"),
                   {"id": source_id, "c": course_id})
        db.execute(text("INSERT INTO items (id, concept_id, source_id, type, prompt, answer, status) "
                        "VALUES (:id, :c, :s, 'short', 'Bài 1', '1/2', 'ready')"),
                   {"id": item_id, "c": concept_id, "s": source_id})
        db.add(ReviewCard(user_id=user_id, item_id=item_id, node_id=node_id, due_at=due_at))
        db.commit()


def test_today_plan_batches_recommendation_queries_in_constant_sql(
    app, client, clock, monkeypatch
):
    """#276: GET /today SQL count stays O(1) across both study items and roadmaps."""
    from pathlib import Path

    from sqlalchemy import event

    from app.catalog.taxonomy import tag_records

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "eval"))
    from run_node_sources import add_verified

    now = clock[0]
    with app.state.database.sessions() as db:
        rows = [
            add_verified(db, now, f"https://bst{i}.mit.edu/notes", title)
            for i, title in enumerate(
                [
                    "Binary Search Trees lecture notes",
                    "Binary Search Trees worked examples",
                    "Binary Search Trees balanced rotations",
                    "Binary Search Trees complexity analysis",
                ]
            )
        ]
        tag_records(db, "resource", [{"id": r.id, "title": r.title} for r in rows])
        db.commit()

    def _measure(email: str, num_roadmaps: int, nodes_per_roadmap: int) -> tuple[int, int]:
        headers = _learner(client, f"Learner {email}", email)
        for r_idx in range(num_roadmaps):
            course = client.post(
                "/api/v1/courses",
                headers=headers,
                json={"title": f"Data Structures {r_idx}", "language": "en"},
            ).json()["id"]
            resp = client.post(
                f"/api/v1/courses/{course}/roadmap:generate",
                headers=headers,
                json={
                    "nodes": [
                        {
                            "title": f"Binary Search Trees {r_idx}-{i}",
                            "week": 1,
                            "duration_minutes": 30,
                        }
                        for i in range(nodes_per_roadmap)
                    ]
                },
            )
            assert resp.status_code == 201, resp.text
        _free(client, headers, now, (8, 20))  # 12h free so every study item fits

        engine = app.state.database.engine
        queries: list[str] = []

        def _count_sql(conn, cursor, statement, parameters, context, executemany):
            del conn, cursor, parameters, context, executemany
            queries.append(statement)

        event.listen(engine, "before_cursor_execute", _count_sql)
        try:
            cold_plan = _today(client, headers)
            cold_count = len(queries)
            queries.clear()
            warm_plan = _today(client, headers)
            warm_count = len(queries)
        finally:
            event.remove(engine, "before_cursor_execute", _count_sql)

        total_expected = num_roadmaps * nodes_per_roadmap
        assert len(_studied(cold_plan)) == total_expected
        assert len(_studied(warm_plan)) == total_expected
        assert all(len(item["sources"]) >= 1 for item in cold_plan["items"])
        assert all(len(item["sources"]) >= 1 for item in warm_plan["items"])
        return cold_count, warm_count

    cold_single, warm_single = _measure("batch-small@example.com", 1, 2)
    cold_many_nodes, warm_many_nodes = _measure("batch-nodes@example.com", 1, 10)
    cold_many_roadmaps, warm_many_roadmaps = _measure("batch-roadmaps@example.com", 5, 2)

    # Query count stays flat across both study items and multiple roadmaps/courses.
    assert cold_many_nodes <= cold_single + 2, (cold_single, cold_many_nodes)
    assert cold_many_roadmaps <= cold_single + 2, (cold_single, cold_many_roadmaps)
    assert warm_many_nodes == warm_single, (warm_single, warm_many_nodes)
    assert warm_many_roadmaps == warm_single, (warm_single, warm_many_roadmaps)
    assert warm_many_roadmaps <= 18, warm_many_roadmaps


def test_sibling_rejections_do_not_enlarge_other_nodes_candidate_pool(
    app, client, clock, monkeypatch
):
    """#276: each stale node keeps its own limit + rejected count during batch matching."""
    from datetime import timedelta

    from assistant.backend import catalog_repository, recommendations_repository
    from assistant.backend.models import Recommendation, RecommendationEvent

    now = clock[0]
    headers = _learner(client, "Isolated", "isolated-limits@example.com")
    _, ids = _roadmap(
        client,
        headers,
        [
            {"title": "Graph Traversal", "week": 1, "duration_minutes": 30},
            {"title": "Shortest Paths", "week": 1, "duration_minutes": 30},
        ],
    )
    first_id, second_id = ids["Graph Traversal"], ids["Shortest Paths"]
    user_id = client.get("/api/v1/me", headers=headers).json()["id"]

    with app.state.database.sessions() as db:
        for idx in range(3):
            rec = Recommendation(
                user_id=user_id,
                node_id=first_id,
                resource_ref=f"catalog:res-{idx}",
                kind="catalog",
                rank=idx + 1,
                score=0.8,
                reason="Prior",
                created_at=now - timedelta(days=2),
                dismissed_at=now - timedelta(hours=1),
            )
            db.add(rec)
            db.flush()
            db.add(
                RecommendationEvent(
                    recommendation_id=rec.id,
                    event="not_helpful",
                    created_at=now - timedelta(minutes=5),
                )
            )
        db.commit()

    seen_limits: dict[str, int] = {}
    real_nodes_sources = catalog_repository.nodes_sources

    def spy_nodes_sources(db, nodes, courses_by_node, at, **kwargs):
        limits_by_node = kwargs.get("limits_by_node") or {}
        default_limit = kwargs.get("limit", 5)
        for node in nodes:
            seen_limits[node.id] = limits_by_node.get(node.id, default_limit)
        return real_nodes_sources(db, nodes, courses_by_node, at, **kwargs)

    monkeypatch.setattr(recommendations_repository, "nodes_sources", spy_nodes_sources)
    _free(client, headers, now, (9, 12))
    plan = _today(client, headers)
    assert len(_studied(plan)) == 2
    assert seen_limits[first_id] == 2 + 3
    assert seen_limits[second_id] == 2


def test_today_plan_batches_external_search_jobs_for_multiple_courses(app, client, clock):
    """#276: cold GET /today across multiple courses without catalog hits stays O(1) SQL."""
    import json

    from sqlalchemy import event, select

    from assistant.backend.models import Job
    from assistant.backend.resources import SEARCHES_PER_HOUR, recent_searches

    now = clock[0]
    headers = _learner(client, "Multi", "multi-course@example.com")
    user_id = client.get("/api/v1/me", headers=headers).json()["id"]
    for idx in range(3):
        _roadmap(
            client,
            headers,
            [
                {"title": f"Unmatched Topic {idx}-{j}", "week": 1, "duration_minutes": 30}
                for j in range(3)
            ],
        )
    _free(client, headers, now, (8, 20))

    with app.state.database.sessions() as db:
        initial_jobs = set(
            db.scalars(
                select(Job.id).where(Job.user_id == user_id, Job.kind == "search_resources")
            )
        )
        capacity = max(0, SEARCHES_PER_HOUR - recent_searches(db, user_id, now))

    engine = app.state.database.engine
    queries: list[str] = []

    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        del conn, cursor, parameters, context, executemany
        queries.append(statement)

    event.listen(engine, "before_cursor_execute", _count_sql)
    try:
        plan = _today(client, headers)
    finally:
        event.remove(engine, "before_cursor_execute", _count_sql)

    studied_ids = _studied(plan)
    assert len(studied_ids) == 9
    job_queries = [q for q in queries if "jobs" in q.lower()]
    # 1 recent_searches COUNT + 1 existing dedupe_key IN + 1 batched INSERT (not 9 * 3)
    assert len(job_queries) <= 4, job_queries

    with app.state.database.sessions() as db:
        created = list(
            db.scalars(
                select(Job).where(
                    Job.user_id == user_id,
                    Job.kind == "search_resources",
                    Job.id.notin_(initial_jobs),
                )
            )
        )
    queued_node_ids = [json.loads(job.payload)["node_id"] for job in created]
    assert len(created) == min(len(studied_ids), capacity) == 9
    assert set(queued_node_ids) == set(studied_ids)


def test_failed_enrichment_does_not_publish_search_jobs(app, client, clock, monkeypatch):
    """#276: search jobs are queued only after recommendation persistence and enrichment succeed."""
    import pytest
    from sqlalchemy import select

    from assistant.backend import recommendations_repository
    from assistant.backend.models import Job, RoadmapNode

    now = clock[0]
    headers = _learner(client, "Rollback", "rollback-jobs@example.com")
    user_id = client.get("/api/v1/me", headers=headers).json()["id"]
    _, ids = _roadmap(
        client,
        headers,
        [{"title": "Unmatched Rollback Topic", "week": 1, "duration_minutes": 30}],
    )
    node_id = ids["Unmatched Rollback Topic"]

    def fail_enrich(db, recs):
        del db, recs
        raise RuntimeError("boom during enrichment")

    monkeypatch.setattr(recommendations_repository, "enrich_recommendations", fail_enrich)
    with app.state.database.sessions() as db:
        node = db.get(RoadmapNode, node_id)
        with pytest.raises(RuntimeError, match="boom during enrichment"):
            recommendations_repository.get_or_generate_nodes_recommendations(
                db, [node], user_id, now, limit=2
            )
        db.rollback()

    with app.state.database.sessions() as db:
        jobs = list(
            db.scalars(
                select(Job).where(Job.user_id == user_id, Job.kind == "search_resources")
            )
        )
    assert jobs == []
