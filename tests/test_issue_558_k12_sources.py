"""Issue #558 (step 3): the K-12 framework courses have verified sources offline.

On 2026-12-22 14 of the 21 courses in ``data/domains/k12_vn.json`` matched no source of the
sample snapshot: Toán 12, Vật lí 10 and 12, and all of Hóa học, Tin học and Tiếng Anh.
Coverage is measured the way roadmap generation does it (``refresh_node_sources``).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy.orm import object_session

from app.catalog.taxonomy import tag_node
from assistant.backend.catalog_repository import refresh_node_sources
from assistant.backend.catalog_snapshot import SAMPLE, load_snapshot, read_snapshot
from assistant.backend.models import (
    CatalogCourse,
    Course,
    Resource,
    Roadmap,
    RoadmapNode,
    User,
)

FRAMEWORK = Path(__file__).resolve().parents[1] / "data" / "domains" / "k12_vn.json"
FILLED = {
    "TOAN12-TP", "TOAN12-OXYZ", "LY10-CH", "LY11-DD", "LY12-NT",
    "HOA10-CB", "HOA11-HC", "HOA12-NC", "TIN10-PY", "TIN11-CSDL", "TIN12-AI",
    "ENG10-GS", "ENG11-GS", "ENG12-GS",
}
# shortcut: Vietnamese Wikipedia has no page on asymptotes, so this course stops at 8/9; move it
# to FILLED when a source is added.
PARTLY_FILLED = {"TOAN12-KS": 8 / 9}


@pytest.fixture
def shown(app, client, clock):  # client: its startup creates the tables
    """Course code -> topic -> the ``Resource`` rows its stage shows."""
    now = clock[0]
    result: dict[str, dict[str, list[Resource]]] = {}
    with app.state.database.sessions() as db:
        load_snapshot(db, read_snapshot(SAMPLE), now, restamp_by="seed:sample")
        owner = User(email="k12-558@example.com", password_hash="x", name="K12")
        db.add(owner)
        db.flush()
        for entry in json.loads(FRAMEWORK.read_text(encoding="utf-8"))["nodes"]:
            course = Course(title=entry["name"], owner_id=owner.id, language="vi", level="k12")
            db.add(course)
            db.flush()
            roadmap = Roadmap(course_id=course.id, user_id=owner.id, title=entry["code"])
            db.add(roadmap)
            db.flush()
            nodes = [
                RoadmapNode(roadmap_id=roadmap.id, type="topic", title=topic, week=week)
                for week, topic in enumerate(entry["topics"], start=1)
            ]
            db.add_all(nodes)
            db.flush()
            selected = refresh_node_sources(db, nodes, roadmap, course, now)
            result[entry["code"]] = {
                node.title: [db.get(Resource, s["id"]) for s in selected[node.id]["sources"]]
                for node in nodes
            }
        yield result


def _share(topics: dict[str, list[Resource]], at_least: int = 1) -> float:
    return sum(len(rows) >= at_least for rows in topics.values()) / len(topics)


def test_every_k12_framework_course_has_sources(shown):
    assert len(shown) == 21
    assert not [code for code, topics in shown.items() if not any(topics.values())]
    short = {code: _share(shown[code]) for code in FILLED if _share(shown[code]) < 1}
    assert not short, f"courses that lost a topic's source: {short}"
    for code, floor in PARTLY_FILLED.items():
        assert _share(shown[code]) >= floor, code
    # Most topics also offer a second source to choose from.
    assert all(_share(shown[code], 2) >= 0.6 for code in FILLED)


def test_k12_stages_show_only_verified_k12_sources_vietnamese_first(shown):
    for code, topics in shown.items():
        for rows in topics.values():
            assert all(row.verification_status == "verified" for row in rows)
            # Same session as the fixture: PostgreSQL hides its uncommitted rows from any other.
            levels = {object_session(row).get(CatalogCourse, row.catalog_course_id).level for row in rows}
            assert levels <= {"k12"}, code
            languages = [row.lang for row in rows]
            if not code.startswith("ENG"):  # English courses are taught from English pages
                assert set(languages) <= {"vi"}, (code, languages)


ON_TOPIC = [  # course, topic, a source that must be among those shown
    ("TOAN12-TP", "Nguyên hàm", "Nguyên hàm"),
    ("LY10-CH", "Sự rơi tự do và chuyển động ném ngang", "Rơi tự do"),
    ("LY12-NT", "Phản ứng hạt nhân, phân hạch và nhiệt hạch", "Phản ứng hạt nhân"),
    ("HOA10-CB", "Quy tắc octet và liên kết ion", "Liên kết ion"),
    ("HOA11-HC", "Dẫn xuất halogen, alcohol và phenol", "Phenol"),
    ("HOA12-NC", "Amine: cấu tạo, danh pháp và tính base", "Amin (amine)"),
    ("TIN10-PY", "Cấu trúc rẽ nhánh if-elif-else trong Python",
     "Tin học 10: Python/Bài 6: Lệnh if"),
    ("TIN11-CSDL", "Đệ quy và tổ chức dự án phần mềm nhỏ", "Đệ quy"),
    ("ENG10-GS", "Unit 6: Gender Equality — Passive Voice with Modal Verbs",
     "English passive voice"),
    ("TOAN12-KS", "Ứng dụng đạo hàm giải bài toán tối ưu thực tiễn", "Tối ưu hóa (toán học)"),
    ("LY11-DD", "Lực tương tác tĩnh điện (Định luật Coulomb)", "Lực tĩnh điện"),
    ("LY12-NT", "Cấu trúc hạt nhân, độ hụt khối và năng lượng liên kết",
     "Năng lượng liên kết hạt nhân"),
    ("HOA10-CB", "Số oxi hóa và cân bằng phản ứng oxi hóa - khử", "Phản ứng oxy hóa khử"),
    ("ENG12-GS", "Unit 5: The World of Work — Simple, Compound, and Complex Sentences",
     "Sentence clause structure (compound sentence)"),
]
# Pages that share a word with the topic but teach something else. All were shown at some point
# while these sources were added; subject labels in subjects.yaml and manual.yaml keep them apart.
OFF_TOPIC = [  # course, start of the topic, a title that must not be shown
    ("TOAN12-KS", "Khảo sát hàm phân thức", "Nguyên hàm và tích phân"),
    ("TOAN12-KS", "Ứng dụng đạo hàm", "Toán 11 KNTT Bài 29: Công thức cộng xác suất"),
    ("TOAN12-KS", "Ứng dụng đạo hàm", "Hàm phân thức"),
    ("TOAN12-OXYZ", "Công thức tính góc", "Cấp số cộng"),
    ("LY10-CH", "Đối tượng vật lí", "Vật rắn"),
    ("LY12-NT", "Cấu trúc hạt nhân", "Động lượng"),
    ("LY12-NT", "Cấu trúc của chất", "Định luật Charles"),
    ("HOA10-CB", "Số oxi hóa", "Cân bằng hóa học"),
    ("TIN10-PY", "Thông tin, dữ liệu", "Tin học 10: Python/Bài 9: Lệnh lặp while"),
    ("TIN10-PY", "Kiểu danh sách", "Thư điện tử"),
    ("TIN11-CSDL", "Đánh giá độ phức tạp", "Danh sách liên kết"),
    ("TIN12-AI", "Làm quen CSS", "Học HTML/Mẫu đơn (Form)"),
    ("ENG10-GS", "Unit 3:", "English compound"),
    ("ENG10-GS", "Unit 3:", "Cleft sentence"),
    ("ENG11-GS", "Unit 9–10:", "Linking verb"),
    ("ENG12-GS", "Unit 5:", "Simple past"),
    ("ENG12-GS", "Unit 5:", "Cleft sentence"),
]


def test_the_sources_are_about_the_topic(shown):
    """A count alone would also pass with off-topic pages."""
    missing = [
        (topic, title)
        for code, topic, title in ON_TOPIC
        if title not in [row.title for row in shown[code][topic]]
    ]
    assert not missing


def test_pages_that_only_share_a_word_are_not_shown(shown):
    wrong = []
    for code, start, title in OFF_TOPIC:
        [topic] = [name for name in shown[code] if name.startswith(start)]
        if title in [row.title for row in shown[code][topic]]:
            wrong.append((code, topic, title))
    assert not wrong


def test_look_alike_words_get_the_right_subject():
    def subjects(title, course):
        return {t.subject_id for t in tag_node({"title": title}, course=course)}

    assert subjects("Amino acid, peptide, protein và enzyme", "Hóa học 12") == {"k12.organic"}
    assert subjects("ACID properties", "Database Systems") == {"db.transactions"}
    # An operational amplifier ("khuếch đại thuật toán") is a circuit, not an algorithm.
    assert subjects("Khuếch đại thuật toán", "Vật lí 11") == {"physics.circuits"}
