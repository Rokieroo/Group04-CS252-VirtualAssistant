"""A stage shows the course pages its stage check quotes before any are mapped (#531)."""

import unicodedata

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


def test_stopwords_and_substrings_do_not_match_while_singular_plural_matches(
    app, client, headers, course
):
    response = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Derivatives and Chain Rule", "week": 1}]},
    )
    assert response.status_code == 201, response.text
    stage_id = response.json()["nodes"][0]["id"]

    pdf = make_pdf(
        "The derivative of sin(x) is cos(x).",
        "Chapter 3. Integrals and the area under a curve.",
        "Standard deviation measures spread in a dataset.",
    )
    upload = client.post(
        f"/api/v1/courses/{course}/sources",
        headers=headers,
        files={"file": ("Calculus.pdf", pdf, "application/pdf")},
    )
    assert upload.status_code == 201, upload.text

    assert materials(client, headers, stage_id) == [("suggested", [1], {"auto"})]


def test_rejecting_one_of_seven_matching_pages_still_suggests_six(
    app, client, headers, course
):
    derivatives, _ = stages(client, headers, course)
    pdf = make_pdf(*(f"Derivatives example {i}" for i in range(1, 8)))
    upload = client.post(
        f"/api/v1/courses/{course}/sources",
        headers=headers,
        files={"file": ("Seven.pdf", pdf, "application/pdf")},
    )
    assert upload.status_code == 201, upload.text
    assert materials(client, headers, derivatives) == [
        ("suggested", [1, 2, 3, 4, 5, 6], {"auto"})
    ]

    pages = page_ids(app, course)
    rejected = client.put(
        f"/api/v1/roadmap-nodes/{derivatives}/materials/{pages[1]}",
        headers=headers,
        json={"attached": False},
    )
    assert rejected.status_code == 200, rejected.text
    assert materials(client, headers, derivatives) == [
        ("suggested", [2, 3, 4, 5, 6, 7], {"auto"})
    ]


def test_nfd_vietnamese_stage_title_matches_nfc_material_page(
    app, client, headers, course
):
    nfd_title = unicodedata.normalize("NFD", "Đạo hàm và quy tắc chuỗi")
    nfc_page = unicodedata.normalize("NFC", "Bài giảng: Đạo hàm của hàm hợp.")
    unrelated_page = unicodedata.normalize("NFC", "Chương 3: Tích phân và diện tích.")
    assert nfd_title != unicodedata.normalize("NFC", nfd_title)

    response = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": nfd_title, "week": 1}]},
    )
    assert response.status_code == 201, response.text
    stage_id = response.json()["nodes"][0]["id"]

    with app.state.database.sessions() as db:
        db.add_all(
            [
                Source(
                    course_id=course,
                    file_name="Giai tich.pdf",
                    page=1,
                    text=nfc_page,
                    kind="material",
                ),
                Source(
                    course_id=course,
                    file_name="Giai tich.pdf",
                    page=2,
                    text=unrelated_page,
                    kind="material",
                ),
            ]
        )
        db.commit()

    assert materials(client, headers, stage_id) == [("suggested", [1], {"auto"})]


def test_english_stage_suggests_vietnamese_course_pages_without_cross_topic_leak(
    app, client, headers, course
):
    response = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=headers,
        json={
            "nodes": [
                {"title": "Limits and continuity", "week": 1},
                {"title": "Derivatives", "week": 2},
                {"title": "Integrals", "week": 3},
            ]
        },
    )
    assert response.status_code == 201, response.text
    limits_id, derivatives_id, integrals_id = [n["id"] for n in response.json()["nodes"]]

    with app.state.database.sessions() as db:
        db.add_all(
            [
                Source(
                    course_id=course,
                    file_name="Giao trinh VTP1.pdf",
                    page=1,
                    text="Chương 1. Giới hạn của dãy số và hàm số liên tục.",
                    kind="material",
                ),
                Source(
                    course_id=course,
                    file_name="Giao trinh VTP1.pdf",
                    page=2,
                    text="Chương 2. Đạo hàm và vi phân của hàm số một biến.",
                    kind="material",
                ),
                Source(
                    course_id=course,
                    file_name="Giao trinh VTP1.pdf",
                    page=3,
                    text="Chương 3. Nguyên hàm và tích phân xác định.",
                    kind="material",
                ),
            ]
        )
        db.commit()

    assert materials(client, headers, limits_id) == [("suggested", [1], {"auto"})]
    assert materials(client, headers, derivatives_id) == [("suggested", [2], {"auto"})]
    assert materials(client, headers, integrals_id) == [("suggested", [3], {"auto"})]


def test_vietnamese_stage_suggests_english_course_pages(app, client, headers, course):
    response = client.post(
        f"/api/v1/courses/{course}/roadmap:generate",
        headers=headers,
        json={"nodes": [{"title": "Đạo hàm và quy tắc dây chuyền", "week": 1}]},
    )
    assert response.status_code == 201, response.text
    stage_id = response.json()["nodes"][0]["id"]

    with app.state.database.sessions() as db:
        db.add_all(
            [
                Source(
                    course_id=course,
                    file_name="Chapter 2.pdf",
                    page=1,
                    text="Derivatives and the Chain Rule for composite functions.",
                    kind="material",
                ),
                Source(
                    course_id=course,
                    file_name="Chapter 3.pdf",
                    page=2,
                    text="Integrals measure area under a curve.",
                    kind="material",
                ),
            ]
        )
        db.commit()

    assert materials(client, headers, stage_id) == [("suggested", [1], {"auto"})]


def test_english_stage_check_retrieves_vietnamese_course_pages(
    app, client, headers, course
):
    derivatives, _ = stages(client, headers, course)
    with app.state.database.sessions() as db:
        db.add(
            Source(
                course_id=course,
                file_name="Giao trinh VTP1.pdf",
                page=2,
                text=(
                    "Đạo hàm của hàm số biểu diễn tốc độ biến thiên tức thời tại mỗi điểm trên đồ thị. "
                    "Quy tắc vi phân giúp tính đạo hàm của hàm hợp thông qua tích các đạo hàm thành phần. "
                    "Nếu hàm số khả vi tại một điểm thì hàm số đó liên tục tại chính điểm đang xét."
                ),
                kind="material",
            )
        )
        db.commit()

    assessment = client.get(
        f"/api/v1/roadmap-nodes/{derivatives}/assessment", headers=headers
    )
    assert assessment.status_code == 200, assessment.text
    questions = assessment.json()["questions"]
    assert len(questions) >= 3
    assert all("Giao trinh VTP1.pdf" in q["source_ref"] for q in questions)
    assert all(q["source_page"] == 2 for q in questions)


def test_bilingual_hits_deduplicate_subset_taxonomy_pairs():
    from app.materials import count_bilingual_hits

    assert count_bilingual_hits("Recursion", "Đệ quy và bài toán cơ sở") == 1
    assert count_bilingual_hits("   ", "Đệ quy") == 0
    assert count_bilingual_hits("Recursion", "   ") == 0
