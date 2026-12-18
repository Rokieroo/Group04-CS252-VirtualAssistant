"""A stage shows the course pages its stage check quotes before any are mapped (#531)."""

import pytest
from conftest import make_pdf, register
from sqlalchemy import select

from assistant.backend.models import Source

DOC = make_pdf(
    "Chapter 2. Derivatives",
    "Derivatives measure rates of change: the derivative of x^2 is 2x.",
    "Chapter 3. Integrals and the area under a curve.",
)


@pytest.fixture
def course(client, headers):
    return client.post(
        "/api/v1/courses", headers=headers, json={"title": "MTH251", "language": "en"}
    ).json()["id"]


def stages(client, headers, course):
    response = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Derivatives", "week": 1}, {"title": "Integrals", "week": 2}]},
    )
    assert response.status_code == 201, response.text
    return [node["id"] for node in response.json()["nodes"]]


def materials(client, headers, node):
    response = client.get(f"/api/v1/roadmap-nodes/{node}/materials", headers=headers)
    assert response.status_code == 200, response.text
    return [
        (f["status"], [p["page"] for p in f["pages"]], {p["method"] for p in f["pages"]})
        for f in response.json()["files"]
    ]


def page_ids(app, course):
    with app.state.database.sessions() as db:
        return {
            s.page: s.id for s in db.scalars(select(Source).where(Source.course_id == course))
        }


def test_unmapped_course_pages_are_suggested_for_the_stage_that_uses_them(
    app, client, headers, course
):
    derivatives, integrals = stages(client, headers, course)
    upload = client.post(
        f"/api/v1/courses/{course}/sources",
        headers=headers,
        files={"file": ("Chapter 2.pdf", DOC, "application/pdf")},
    )
    assert upload.status_code == 201, upload.text
    # The mapping job has not run: nothing is on any stage yet.
    assert materials(client, headers, derivatives) == [("suggested", [1, 2], {"auto"})]
    assert materials(client, headers, integrals) == [("suggested", [3], {"auto"})]


def test_a_decision_on_the_stage_replaces_the_word_matches(app, client, headers, course):
    derivatives, integrals = stages(client, headers, course)
    client.post(
        f"/api/v1/courses/{course}/sources",
        headers=headers,
        files={"file": ("Chapter 2.pdf", DOC, "application/pdf")},
    )
    pages = page_ids(app, course)
    confirmed = client.put(
        f"/api/v1/roadmap-nodes/{derivatives}/materials/{pages[2]}",
        headers=headers,
        json={"attached": True},
    )
    assert confirmed.status_code == 200, confirmed.text
    assert materials(client, headers, derivatives) == [("attached", [2], {"manual"})]

    rejected = client.put(
        f"/api/v1/roadmap-nodes/{integrals}/materials/{pages[3]}",
        headers=headers,
        json={"attached": False},
    )
    assert rejected.status_code == 200, rejected.text
    # A page the learner turned down is never offered again.
    assert materials(client, headers, integrals) == []


def test_another_learner_gets_no_suggestions_from_my_course(app, client, headers, course):
    derivatives, _ = stages(client, headers, course)
    client.post(
        f"/api/v1/courses/{course}/sources",
        headers=headers,
        files={"file": ("Chapter 2.pdf", DOC, "application/pdf")},
    )
    other = {
        "Authorization": "Bearer " + register(client, "Han", "han@example.com")["access_token"]
    }
    response = client.get(f"/api/v1/roadmap-nodes/{derivatives}/materials", headers=other)
    assert response.status_code == 404
