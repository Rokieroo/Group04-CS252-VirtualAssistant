"""Tests for #321: 5-block syllabus storage, origin split, custom-topics, and course_prereqs."""

import json
from pathlib import Path

from alembic.config import Config
from sqlalchemy import inspect, select

from alembic import command
from app.llm import FakeLLM, get_client
from assistant.backend.database import ROOT, Database
from assistant.backend.models import RoadmapNode


def _auth(client, email: str = "fiveblocks@example.com") -> dict[str, str]:
    res = client.post(
        "/api/v1/auth/register",
        json={
            "name": "Thang",
            "email": email,
            "password": "correct-horse-123",
            "birth_year": 2004,
        },
    )
    assert res.status_code == 201, res.text
    return {"Authorization": "Bearer " + res.json()["access_token"]}


def test_parse_and_read_back_five_blocks(client):
    headers = _auth(client)
    course = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Data Structures", "code": "CS163", "language": "en"},
    )
    assert course.status_code == 201, course.text
    course_id = course.json()["id"]
    assert course.json()["code"] == "CS163"

    payload = {
        "input_type": "detailed_weekly",
        "confidence": 0.94,
        "guidance_message": "Detected weekly syllabus.",
        "parsed": {
            "course": {
                "code": {"value": "CS163", "source_page": 1},
                "title": {"value": "Data Structures & Algorithms", "source_page": 1},
                "credits": {"value": 4, "source_page": 1},
                "language": "en",
                "term_start": {"value": "2026-09-07", "source_page": 1},
                "term_end": {"value": "2026-12-28", "source_page": 1},
                "description": "Core trees, heaps, and graphs.",
            },
            "outcomes": [
                {
                    "code": "CLO1",
                    "text": "Analyze asymptotic time complexity",
                    "bloom_level": "analyze",
                    "source_page": 2,
                }
            ],
            "weeks": [
                {
                    "week": 1,
                    "topics": ["Asymptotic Notation"],
                    "source_page": 2,
                },
                {
                    "week": 6,
                    "topics": ["Balanced Search Trees"],
                    "source_page": 2,
                },
            ],
            "assessments": [
                {
                    "title": "Midterm Exam",
                    "kind": "midterm",
                    "weight": 40,
                    "due_week": 4,
                    "source_page": 3,
                },
                {
                    "title": "Final Exam",
                    "kind": "final",
                    "weight": 60,
                    "due": "18/12/2026",
                    "source_page": 3,
                },
            ],
            "textbooks": [
                {
                    "title": "Introduction to Algorithms (CLRS)",
                    "authors": "Cormen et al.",
                    "required": True,
                    "url": "https://mitpress.mit.edu/clrs",
                    "source_page": 4,
                },
                {
                    "title": "Open Data Structures",
                    "authors": "Pat Morin",
                    "required": False,
                    "source_page": 4,
                },
            ],
        },
    }
    saved = client.post(f"/api/v1/courses/{course_id}/syllabus", headers=headers, json=payload)
    assert saved.status_code == 201, saved.text

    fetched = client.get(f"/api/v1/courses/{course_id}/syllabus", headers=headers)
    assert fetched.status_code == 200, fetched.text
    body = fetched.json()
    assert body["input_type"] == "detailed_weekly"
    assert body["confidence"] == 0.94
    assert body["course_info"]["code"] == "CS163"
    assert body["course_info"]["credits"] == 4.0
    assert body["course_info"]["term_start"] == "2026-09-07"
    assert body["course_info"]["source_page"] == 1
    assert body["learning_outcomes"][0]["source_page"] == 2
    assert len(body["assessments"]) == 2
    fin = next(a for a in body["assessments"] if a["name"] == "Final Exam")
    assert fin["kind"] == "final"
    assert fin["due_date"] == "2026-12-18"
    assert fin["resolved_week"] == 15
    assert fin["source_page"] == 3
    assert len(body["textbooks"]) == 2
    assert body["textbooks"][0]["title"] == "Introduction to Algorithms (CLRS)"
    assert body["textbooks"][0]["required"] is True
    assert body["textbooks"][0]["url"] == "https://mitpress.mit.edu/clrs"
    assert body["textbooks"][0]["source_page"] == 4

    # Partial PUT updating outcomes leaves course_info and textbooks intact
    updated = client.put(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={
            "outcomes": [
                {
                    "code": "CLO1",
                    "description": "Analyze asymptotic and graph bounds",
                    "bloom_level": "evaluate",
                    "source_page": 2,
                }
            ]
        },
    )
    assert updated.status_code == 200, updated.text
    ub = updated.json()
    assert ub["course_info"]["code"] == "CS163"
    assert len(ub["textbooks"]) == 2
    assert ub["learning_outcomes"][0]["description"] == "Analyze asymptotic and graph bounds"


def test_origin_split_custom_topics_and_concepts_propose_immutability(app, client, headers):
    course_id = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS201", "language": "en"},
    ).json()["id"]

    client.post(
        f"/api/v1/courses/{course_id}/syllabus",
        headers=headers,
        json={
            "parsed": {
                "weeks": [
                    {"week": 1, "topics": ["Asymptotic Notation"], "source_page": 2},
                    {"week": 2, "topics": ["Dynamic Programming"], "source_page": 3},
                ],
                "assessments": [
                    {"title": "Final Exam", "kind": "final", "weight": 100, "source_page": 4}
                ],
            }
        },
    )

    gen = client.post(f"/api/v1/courses/{course_id}/roadmap:generate", headers=headers)
    assert gen.status_code == 201, gen.text
    rm = gen.json()
    assert all(n["origin"] == "syllabus" for n in rm["nodes"])
    pages_by_title = {n["title"]: n["source_page"] for n in rm["nodes"]}
    assert pages_by_title["Asymptotic Notation"] == 2
    assert pages_by_title["Final Exam"] == 4

    custom = client.post(
        f"/api/v1/roadmaps/{rm['id']}/custom-topics",
        headers=headers,
        json={"week": 2, "title": "Personal Bitmask DP Practice", "est_minutes": 45},
    )
    assert custom.status_code == 201, custom.text
    cnode = custom.json()
    assert cnode["origin"] == "user_custom"
    assert cnode["source_page"] is None
    assert cnode["gate_locked"] is False
    assert cnode["status"] == "available"
    assert cnode["est_minutes"] == 45

    graph = client.get(f"/api/v1/roadmaps/{rm['id']}/graph", headers=headers).json()
    origins = {n["title"]: n["origin"] for n in graph["nodes"]}
    assert origins["Asymptotic Notation"] == "syllabus"
    assert origins["Personal Bitmask DP Practice"] == "user_custom"
    ids = {n["title"]: n["id"] for n in rm["nodes"]}
    week_edges = {(e["parent"], e["child"]) for e in graph["edges"] if e["origin"] == "week_order"}
    assert (ids["Asymptotic Notation"], cnode["node_id"]) in week_edges

    # Upload external slide material and invoke concepts:propose; syllabus nodes must not change
    up = client.post(
        f"/api/v1/courses/{course_id}/sources",
        headers=headers,
        files={
            "file": (
                "slides.txt",
                b"Asymptotic Notation renamed by slide\nBonus Heuristic Search slide notes",
                "text/plain",
            )
        },
    )
    assert up.status_code == 201
    fake = FakeLLM(
        {
            "[Page 1]": json.dumps(
                {
                    "concepts": [
                        {
                            "slug": "asymptotic-notation",
                            "title": "Asymptotic Notation renamed by slide",
                            "summary": "Slide summary",
                            "bloom_level": "understand",
                            "source_pages": [1],
                        },
                        {
                            "slug": "bonus-heuristic-search",
                            "title": "Bonus Heuristic Search",
                            "summary": "Extra slide topic",
                            "bloom_level": "apply",
                            "source_pages": [1],
                        },
                    ]
                }
            )
        }
    )
    app.dependency_overrides[get_client] = lambda: fake
    try:
        propose = client.post(f"/api/v1/courses/{course_id}/concepts:propose", headers=headers)
    finally:
        app.dependency_overrides.clear()
    assert propose.status_code == 200, propose.text

    with app.state.database.sessions() as db:
        syllabus_nodes = list(
            db.scalars(
                select(RoadmapNode)
                .where(RoadmapNode.roadmap_id == rm["id"], RoadmapNode.origin == "syllabus")
                .order_by(RoadmapNode.id)
            )
        )
        assert {n.title for n in syllabus_nodes} == {
            "Asymptotic Notation",
            "Dynamic Programming",
            "Final Exam",
        }


def test_course_prereqs_crud_cycle_detection_and_isolation(client, headers_a, headers_b):
    cs1 = client.post(
        "/api/v1/courses", headers=headers_a, json={"title": "NMLT", "code": "CS101"}
    ).json()["id"]
    cs2 = client.post(
        "/api/v1/courses", headers=headers_a, json={"title": "DSA", "code": "CS201"}
    ).json()["id"]
    cs3 = client.post(
        "/api/v1/courses", headers=headers_a, json={"title": "AI", "code": "CS301"}
    ).json()["id"]

    # Self-loop -> 409
    self_loop = client.post(
        f"/api/v1/courses/{cs1}/prereqs",
        headers=headers_a,
        json={"parent_course_id": cs1, "reason": "self"},
    )
    assert self_loop.status_code == 409

    # Valid chain CS101 -> CS201 -> CS301
    r1 = client.post(
        f"/api/v1/courses/{cs2}/prereqs",
        headers=headers_a,
        json={"parent_course_id": cs1, "reason": "Recursion required"},
    )
    assert r1.status_code == 201, r1.text
    assert (r1.json()["origin"], r1.json()["confidence"]) == ("user", 1.0)
    # A caller cannot claim curriculum or model provenance for an edge it drew.
    claimed = client.post(
        f"/api/v1/courses/{cs2}/prereqs",
        headers=headers_a,
        json={"parent_course_id": cs1, "origin": "llm_inferred", "confidence": 0.9},
    )
    assert claimed.status_code == 422
    assert client.post(
        f"/api/v1/courses/{cs3}/prereqs",
        headers=headers_a,
        json={"parent_course_id": cs2, "reason": "Graphs required"},
    ).status_code == 201

    # Closing cycle CS301 -> CS101 -> 409 dependency_cycle
    cyc = client.post(
        f"/api/v1/courses/{cs1}/prereqs",
        headers=headers_a,
        json={"parent_course_id": cs3, "reason": "cycle"},
    )
    assert cyc.status_code == 409
    assert cyc.json()["detail"]["error"] == "dependency_cycle"

    # Idempotent upsert on duplicate edge
    dup = client.post(
        f"/api/v1/courses/{cs2}/prereqs",
        headers=headers_a,
        json={"parent_course_id": cs1, "reason": "Updated reason"},
    )
    assert dup.status_code == 201
    listed = client.get(f"/api/v1/courses/{cs2}/prereqs", headers=headers_a).json()
    assert len([e for e in listed if e["child_course_id"] == cs2]) == 1

    # Account isolation
    assert client.get(f"/api/v1/courses/{cs2}/prereqs", headers=headers_b).status_code == 404
    assert (
        client.delete(f"/api/v1/courses/{cs2}/prereqs/{cs1}", headers=headers_b).status_code
        == 404
    )

    # Delete edge then verify reverse direction is now allowed
    assert (
        client.delete(f"/api/v1/courses/{cs3}/prereqs/{cs2}", headers=headers_a).status_code
        == 204
    )
    assert (
        client.post(
            f"/api/v1/courses/{cs1}/prereqs",
            headers=headers_a,
            json={"parent_course_id": cs3, "reason": "Acyclic now"},
        ).status_code
        == 201
    )


def test_migration_0027_downgrade_and_upgrade_roundtrip(tmp_path: Path):
    db_file = tmp_path / "m0027.db"
    db = Database(f"sqlite:///{db_file.as_posix()}")
    db.create_schema()

    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "alembic"))
    with db.engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.downgrade(cfg, "0026_today_and_query_indexes")
        tables_after_down = set(inspect(conn).get_table_names())
        assert "course_info" not in tables_after_down
        assert "course_textbooks" not in tables_after_down
        assert "course_prereqs" not in tables_after_down
        command.upgrade(cfg, "head")
        tables_after_up = set(inspect(conn).get_table_names())
        assert {"course_info", "course_textbooks", "course_prereqs"} <= tables_after_up
    db.engine.dispose()


def test_partial_saves_keep_metadata_and_dated_assessments_reach_the_roadmap(client, headers):
    course_id = client.post("/api/v1/courses", headers=headers, json={"title": "Compilers"}).json()["id"]
    url = f"/api/v1/courses/{course_id}/syllabus"
    created = client.post(url, headers=headers, json={
        "raw_text": "Week 1: Lexing\nWeek 2: Parsing",
        "course_info": {"language": "en", "term_start": "2030-01-07"},
        # Top-level rows, as the confirmation screen sends them, keep their citations.
        "learning_outcomes": [{"code": "CLO1", "description": "Build a lexer", "source_page": 3}],
        "assessments": [{"name": "Project", "weight": 100, "due_date": "2030-02-04", "source_page": 5}],
        "textbooks": [{"title": "Dragon Book"}],
    })
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["learning_outcomes"][0]["source_page"] == 3
    assert (body["assessments"][0]["due_date"], body["assessments"][0]["source_page"]) == ("2030-02-04", 5)
    assert body["assessments"][0]["resolved_week"] == 5

    # A partial update keeps the stored language, and an empty list clears the textbooks.
    put = client.put(url, headers=headers, json={"course_info": {"credits": 4}, "textbooks": []})
    assert put.status_code == 200, put.text
    assert put.json()["course_info"]["language"] == "en"
    assert put.json()["textbooks"] == []

    # The roadmap places the dated project in the week its date gives, as the syllabus does.
    nodes = client.post(f"/api/v1/courses/{course_id}/roadmap:generate", headers=headers).json()["nodes"]
    assert next(n for n in nodes if n["title"] == "Project")["week"] == 5
    # Moving only the term start moves the dated project with it (week 4, not the cached 5).
    client.put(url, headers=headers, json={"course_info": {"term_start": "2030-01-14"}})
    nodes = client.post(f"/api/v1/courses/{course_id}/roadmap:generate", headers=headers).json()["nodes"]
    assert next(n for n in nodes if n["title"] == "Project")["week"] == 4

    # A newer version without textbooks never shows an older version's rows.
    client.put(url, headers=headers, json={"textbooks": [{"title": "Dragon Book"}]})
    newer = client.post(url, headers=headers, json={"raw_text": "Week 1: Lexing", "textbooks": []})
    assert newer.status_code == 201, newer.text
    assert newer.json()["id"] != body["id"] and newer.json()["textbooks"] == []


def test_a_cleared_assessment_date_stays_cleared_after_reopen(client, headers):
    course_id = client.post("/api/v1/courses", headers=headers, json={"title": "Signals"}).json()["id"]
    url = f"/api/v1/courses/{course_id}/syllabus"
    parsed = {
        "weeks": [{"week": 1, "topics": ["Sampling"]}],
        "assessments": [{"name": "Lab", "weight": 100, "due_date": "2030-02-04", "source_page": 2}],
    }
    assert client.post(url, headers=headers, json={"parsed": parsed}).status_code == 201

    # An API client replaces the assessments without `parsed`, dropping the date and page.
    put = client.put(url, headers=headers, json={"assessments": [{"name": "Lab", "weight": 100}]})
    assert put.status_code == 200, put.text
    assert (put.json()["assessments"][0]["due_date"], put.json()["assessments"][0]["source_page"]) == (None, None)
    # The stored parsed copy the client restores from no longer brings them back.
    stored = json.loads(client.get(url, headers=headers).json()["raw_text"])
    assert (stored["assessments"][0]["due_date"], stored["assessments"][0]["source_page"]) == (None, None)


def test_credits_can_be_set_to_zero_and_saved_blocks_reach_the_parsed_copy(client, headers):
    course_id = client.post("/api/v1/courses", headers=headers, json={"title": "Seminar"}).json()["id"]
    url = f"/api/v1/courses/{course_id}/syllabus"
    parsed = {
        "course": {"term_start": {"value": "2030-01-07", "source_page": 1}},
        "weeks": [{"week": 1, "topics": ["Reading"]}],
        "textbooks": [{"title": "Old Book", "authors": "A"}],
    }
    assert client.post(url, headers=headers, json={"parsed": parsed, "course_info": {"credits": 4}}).status_code == 201

    put = client.put(url, headers=headers, json={
        "course_info": {"credits": 0, "term_start": "2030-01-14"}, "textbooks": [],
    })
    assert put.status_code == 200, put.text
    assert put.json()["course_info"]["credits"] == 0
    # The client restores the review from the parsed copy, so it must carry the saved edit.
    stored = json.loads(client.get(url, headers=headers).json()["raw_text"])
    assert stored["course"]["term_start"] == {"value": "2030-01-14", "source_page": 1}
    assert stored["textbooks"] == []


def test_a_topic_added_during_review_stays_personal(client, headers):
    course_id = client.post("/api/v1/courses", headers=headers, json={"title": "Networks"}).json()["id"]
    url = f"/api/v1/courses/{course_id}/syllabus"
    parsed = {"weeks": [{
        "week": 1, "topics": ["Routing", "My notes"],
        "topic_details": [{"source_page": 2}, {"origin": "user_custom", "source_page": 3}],
        "source_page": 1,
    }]}
    assert client.post(url, headers=headers, json={"parsed": parsed}).status_code == 201
    generated = client.post(f"/api/v1/courses/{course_id}/roadmap:generate", headers=headers)
    assert generated.status_code == 201, generated.text
    nodes = {n["title"]: n for n in generated.json()["nodes"]}
    assert (nodes["My notes"]["origin"], nodes["Routing"]["origin"]) == ("user_custom", "syllabus")
    # A plain-string topic takes its citation from topic_details[i], not the week's.
    assert nodes["Routing"]["source_page"] == 2

    # A newer syllabus without the personal topic neither drops nor re-adds it.
    roadmap_id = generated.json()["id"]
    client.post(url, headers=headers, json={"parsed": {"weeks": [{"week": 1, "topics": ["Routing"]}]}})
    changes = client.get(f"/api/v1/roadmaps/{roadmap_id}/syllabus-changes", headers=headers)
    assert changes.status_code == 200, changes.text
    assert "My notes" not in json.dumps(changes.json())

    # Canonical progress counts only the syllabus topic.
    insights = client.get(f"/api/v1/courses/{course_id}/insights", headers=headers)
    assert insights.status_code == 200, insights.text
    assert insights.json()["total_stages"] == 1


def test_topic_pages_skip_malformed_stored_json():
    from app.syllabus.parse import extract_topic_pages

    assert extract_topic_pages('{"weeks": 1, "outcomes": "x"}') == {}
    assert extract_topic_pages('{"weeks": [{"topics": 5}]}') == {}
    # A title repeated in two weeks keeps each week's citation; outcomes are read under
    # the same keys the saved rows come from.
    pages = extract_topic_pages(json.dumps({
        "weeks": [{"week": 1, "topics": ["Review"], "source_page": 2},
                  {"week": 2, "topics": ["Review"], "source_page": 9}],
        "learning_outcomes": [{"description": "Analyze trees", "source_page": 4}],
    }))
    assert pages == {(1, "review"): 2, (2, "review"): 9, (None, "analyze trees"): 4}


def test_a_non_list_block_counts_as_omitted(client, headers):
    course_id = client.post("/api/v1/courses", headers=headers, json={"title": "Optics"}).json()["id"]
    saved = client.post(f"/api/v1/courses/{course_id}/syllabus", headers=headers,
                        json={"parsed": {"weeks": [], "textbooks": 7, "assessments": "x"}})
    assert saved.status_code == 201, saved.text
    assert (saved.json()["textbooks"], saved.json()["assessments"]) == ([], [])
    # Nor is the malformed block kept in the parsed copy the client restores from.
    stored = json.loads(saved.json()["raw_text"])
    assert "textbooks" not in stored and "assessments" not in stored


def test_clearing_course_info_fields_clears_stored_metadata_and_milestone_weeks(client, headers):
    course_id = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS163", "language": "en"},
    ).json()["id"]
    url = f"/api/v1/courses/{course_id}/syllabus"
    created = client.post(
        url,
        headers=headers,
        json={
            "parsed": {
                "course": {
                    "code": {"value": "CS163", "source_page": 1},
                    "title": {"value": "Algorithms", "source_page": 1},
                    "credits": {"value": 4, "source_page": 1},
                    "term_start": {"value": "2030-01-07", "source_page": 1},
                    "term_end": {"value": "2030-04-20", "source_page": 1},
                },
                "weeks": [{"week": 1, "topics": ["Asymptotics"]}],
                "assessments": [{"title": "Midterm", "weight": 100, "due": "2030-02-04"}],
            }
        },
    )
    assert created.status_code == 201, created.text
    syl_id = created.json()["id"]
    assert created.json()["course_info"]["code"] == "CS163"
    assert created.json()["course_info"]["credits"] == 4.0
    assert created.json()["assessments"][0]["resolved_week"] == 5

    cleared = client.put(
        f"{url}/{syl_id}",
        headers=headers,
        json={
            "parsed": {
                "course": {
                    "code": {"value": ""},
                    "title": {"value": "Algorithms", "source_page": 1},
                    "credits": {"value": ""},
                    "term_start": {"value": ""},
                    "term_end": {"value": ""},
                },
                "weeks": [{"week": 1, "topics": ["Asymptotics"]}],
                "assessments": [{"title": "Midterm", "weight": 100, "due": "2030-02-04"}],
            }
        },
    )
    assert cleared.status_code == 200, cleared.text
    ci = cleared.json()["course_info"]
    assert (ci["code"], ci["credits"], ci["term_start"], ci["term_end"]) == ("", None, None, None)
    assert cleared.json()["assessments"][0]["resolved_week"] == 2

    reloaded = client.get(url, headers=headers).json()
    rci = reloaded["course_info"]
    assert (rci["code"], rci["credits"], rci["term_start"], rci["term_end"]) == ("", None, None, None)


def test_partial_course_info_put_clears_only_explicit_none_fields(client, headers):
    course_id = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Databases", "code": "CS101", "language": "en"},
    ).json()["id"]
    url = f"/api/v1/courses/{course_id}/syllabus"
    created = client.post(
        url,
        headers=headers,
        json={
            "parsed": {
                "course": {
                    "code": {"value": "CS101"},
                    "credits": {"value": 4},
                    "term_start": {"value": "2030-01-07"},
                    "term_end": {"value": "2030-04-20"},
                },
                "weeks": [{"week": 1, "topics": ["Relational Model"]}],
            }
        },
    )
    assert created.status_code == 201, created.text
    syl_id = created.json()["id"]

    partial = client.put(f"{url}/{syl_id}", headers=headers, json={"course_info": {"code": "CS200"}})
    assert partial.status_code == 200, partial.text
    pci = partial.json()["course_info"]
    assert (pci["code"], pci["credits"], pci["term_start"], pci["term_end"]) == (
        "CS200",
        4.0,
        "2030-01-07",
        "2030-04-20",
    )

    cleared_some = client.put(
        f"{url}/{syl_id}",
        headers=headers,
        json={"course_info": {"credits": None, "term_start": None}},
    )
    assert cleared_some.status_code == 200, cleared_some.text
    csi = cleared_some.json()["course_info"]
    assert (csi["code"], csi["credits"], csi["term_start"], csi["term_end"]) == (
        "CS200",
        None,
        None,
        "2030-04-20",
    )


def test_clearing_course_info_title_and_language_resets_to_course_defaults(app, client, headers):
    from assistant.backend.models import Course

    course_id = client.post(
        "/api/v1/courses",
        headers=headers,
        json={"title": "Algorithms", "code": "CS163", "language": "en"},
    ).json()["id"]
    url = f"/api/v1/courses/{course_id}/syllabus"
    created = client.post(
        url,
        headers=headers,
        json={
            "course_info": {
                "code": "CS163",
                "title": "Algorithms (Honors)",
                "language": "vi",
            }
        },
    )
    assert created.status_code == 201, created.text
    syl_id = created.json()["id"]
    assert created.json()["course_info"]["title"] == "Algorithms (Honors)"
    assert created.json()["course_info"]["language"] == "vi"

    # When CourseInfo.language diverges from Course.language, clearing language resets to Course.language.
    with app.state.database.sessions() as db:
        db.get(Course, course_id).language = "en"
        db.commit()

    cleared = client.put(
        f"{url}/{syl_id}",
        headers=headers,
        json={"course_info": {"title": "", "language": None}},
    )
    assert cleared.status_code == 200, cleared.text
    ci = cleared.json()["course_info"]
    assert ci["title"] == "Algorithms"
    assert ci["language"] == "en"
