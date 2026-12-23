"""Capture public sample-course responses against a disposable, provider-free backend."""

import argparse
import hashlib
import json
import os
import random
import sys
from datetime import UTC, datetime
from itertools import count
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from assistant.backend.catalog_models import Concept, Exercise, Item
from assistant.backend.catalog_snapshot import SAMPLE, load_snapshot, read_snapshot
from assistant.backend.config import Settings
from assistant.backend.jobs import run_once
from assistant.backend.main import create_app
from assistant.backend.models import ReviewCard, ReviewLog, Roadmap, Syllabus

NOW = datetime(2026, 11, 23, 9, tzinfo=UTC)
OUTPUT = ROOT / "ui/src/demo-data/course.json"


def capture():
    global sequence
    random.seed(0)
    records = {}
    with TemporaryDirectory() as folder:
        app = create_app(
            Settings(
                database_url="sqlite:///" + (Path(folder) / "sample.db").as_posix()
            ),
            now=lambda: NOW,
        )
        with TestClient(app) as client:

            def call(method, path, **kwargs):
                response = client.request(method, "/api/v1" + path, **kwargs)
                response.raise_for_status()
                return response.json() if response.content else None

            def record(path, method="GET", **kwargs):
                value = call(method, path, **kwargs)
                records[method + " " + path] = value
                return value

            token = call(
                "POST",
                "/auth/register",
                json={
                    "email": "sample@example.com",
                    "password": "sample-course-123",
                    "name": "Sample learner",
                    "birth_year": 2001,
                },
            )["access_token"]
            client.headers["Authorization"] = "Bearer " + token
            with app.state.database.sessions() as db:
                load_snapshot(db, read_snapshot(SAMPLE), NOW, restamp_by="seed:sample")
                db.commit()
            # Catalog rows take ids too; restart past them so a catalog edit leaves the course alone.
            sequence = count(1 << 32)
            course = call(
                "POST", "/courses", json={"title": "CSC10014 · Problem framing"}
            )["id"]
            base = "/courses/" + course
            text = (ROOT / "eval/syllabus/01_csc10014_problem_framing.txt").read_text(
                encoding="utf-8"
            )
            draft = call("POST", base + "/syllabus:parse", json={"text": text})[
                "parsed"
            ]
            saved = call("POST", base + "/syllabus", json={"parsed": draft})
            roadmap = call(
                "POST", base + "/roadmap:generate", json={"syllabus_id": saved["id"]}
            )
            with app.state.database.sessions() as db:
                db.get(Roadmap, roadmap["id"]).created_at = NOW
                db.get(Syllabus, saved["id"]).created_at = NOW
                db.commit()
            road = "/roadmaps/" + roadmap["id"]
            topics = [node for node in roadmap["nodes"] if node["type"] == "topic"]
            call(
                "POST",
                road + "/graph/edges",
                json={
                    "parent_id": topics[0]["id"],
                    "child_id": topics[2]["id"],
                    "kind": "strict",
                },
            )
            practice_text = (
                "Problem framing\n"
                "To identify the stakeholders in a problem statement, list the "
                "end users, operational staff, project sponsors, and regulators "
                "affected by the system.\n"
                "Exercise 1: Identify the stakeholders in a problem statement.\n"
                "Answer: End users, operational staff, project sponsors, and regulators."
            )
            call(
                "POST",
                base + "/sources",
                files={"file": ("Practice.txt", practice_text, "text/plain")},
            )
            source = next(
                p for p in call("GET", base + "/sources") if p["kind"] == "material"
            )
            topic = next(n for n in roadmap["nodes"] if n["type"] == "topic")
            call(
                "PUT",
                "/roadmap-nodes/" + topic["id"] + "/materials/" + source["id"],
                json={"attached": True},
            )
            while run_once(app.state.database.sessions, app.state.now()) is not None:
                pass
            user = call("GET", "/me")
            with app.state.database.sessions() as db:
                exercise = db.scalar(
                    select(Exercise).where(Exercise.source_id == source["id"])
                )
                concept = Concept(
                    course_id=course, slug="problem-framing", title=topic["title"]
                )
                db.add(concept)
                db.flush()
                item = Item(
                    exercise_id=exercise.id,
                    concept_id=concept.id,
                    source_id=source["id"],
                    type=exercise.type,
                    prompt=exercise.prompt,
                    answer=exercise.answer or "",
                )
                db.add(item)
                db.flush()
                item_id = item.id
                db.add(
                    ReviewCard(
                        user_id=user["id"],
                        item_id=item_id,
                        node_id=topic["id"],
                        due_at=NOW,
                    )
                )
                db.commit()
            exercise_id = call("GET", "/roadmap-nodes/" + topic["id"] + "/exercises")[
                "exercises"
            ][0]["id"]
            record(
                "/roadmap-nodes/"
                + topic["id"]
                + "/exercises/"
                + exercise_id
                + "/hints",
                "POST",
                json={"level": 1},
            )
            question = "Identify the stakeholders in a problem statement."
            record(
                "/roadmap-nodes/" + topic["id"] + "/ask",
                "POST",
                json={"question": question},
            )
            call("POST", "/courses", json={"title": "Independent study"})
            for course_row in call("GET", "/courses"):
                if course_row["id"] != course:
                    other = "/courses/" + course_row["id"]
                    for suffix in ["/sources", "/roadmaps"]:
                        record(other + suffix)
            for path in [
                "/me",
                "/courses",
                base + "/sources",
                base + "/materials",
                base + "/syllabus",
                base + "/roadmaps",
                road,
                road + "/edges",
                road + "/graph",
                road + "/graph/layout",
                road + "/sources:summary",
                "/me/learning-preferences",
                "/me/weekly-reminder",
                "/me/library",
                "/today",
                "/reviews/due",
                "/reports/weekly",
                "/tasks",
                "/goals",
                "/availability",
                "/busy-blocks",
                "/schedule",
                "/notifications",
                "/ai/messages",
            ]:
                record(path)
            for node in roadmap["nodes"]:
                key = node["id"]
                record("/concepts/" + key + "/sources")
                for suffix in [
                    "materials",
                    "exercises",
                    "exercises:review",
                    "exercise-pointers",
                    "recommendations",
                    "resources",
                ]:
                    record("/roadmap-nodes/" + key + "/" + suffix)
            record(road + "/placement", "POST")
            card_fields = (
                "due_at",
                "stability",
                "difficulty",
                "state",
                "step",
                "last_review",
                "node_id",
            )
            with app.state.database.sessions() as db:
                card = db.get(ReviewCard, (user["id"], item_id))
                baseline = {field: getattr(card, field) for field in card_fields}
            for rating in range(1, 5):
                with app.state.database.sessions() as db:
                    card = db.get(ReviewCard, (user["id"], item_id))
                    for field, val in baseline.items():
                        setattr(card, field, val)
                    db.execute(
                        delete(ReviewLog).where(
                            ReviewLog.user_id == user["id"],
                            ReviewLog.item_id == item_id,
                        )
                    )
                    db.commit()
                path = "/reviews/" + item_id
                records["POST " + path + "?rating=" + str(rating)] = call(
                    "POST", path, json={"rating": rating, "node_id": topic["id"]}
                )
    return {
        "schema": hashlib.sha256(
            (ROOT / "docs/openapi.json").read_text(encoding="utf-8").encode()
        ).hexdigest(),
        "responses": records,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    sequence = count(1)
    with (
        patch.dict(
            os.environ,
            {"LLM_PROVIDER": "fake", "GEMINI_API_KEY": "", "GOOGLE_API_KEY": ""},
        ),
        patch(
            "assistant.backend.models.uuid4",
            side_effect=lambda: UUID(int=next(sequence)),
        ),
        patch("app.roadmap.nodes.uuid4", side_effect=lambda: UUID(int=next(sequence))),
    ):
        data = capture()
    if args.check:
        existing = json.loads(OUTPUT.read_text(encoding="utf-8"))
        if existing != data:
            raise SystemExit("Demo contract changed. Regenerate the sample.")
    else:
        OUTPUT.parent.mkdir(exist_ok=True, parents=True)
        OUTPUT.write_text(
            json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
