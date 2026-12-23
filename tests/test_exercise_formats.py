"""Formats, Unicode NFD, agenda filtering, grading and linear-time bounds for exercises.py."""

from __future__ import annotations

import json
import sys
import time
import unicodedata
from pathlib import Path

import pytest

from app.catalog.exercises import (
    answer_key,
    document_text,
    exact,
    extract_document,
    extract_numbered,
    without_answers,
)
from app.catalog.grading import grade
from app.llm.base import LLMResult
from app.qa import answer_question
from app.qa.answer import LLMClient

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "eval" / "fixtures" / "exercises"
sys.path.insert(0, str(ROOT / "eval"))
import run_exercise_recall


def _assert_invariants(items, source_text):
    assert items, "expected at least one extracted exercise"
    for item in items:
        assert exact(item, source_text), f"exact() failed for {item}"
        start, end = item["quote_start"], item["quote_end"]
        assert 0 <= start < end <= len(source_text)
        quoted = source_text[start:end]
        assert quoted.startswith(item["location"]), (quoted, item["location"])
        assert item["prompt"].splitlines()[0] in quoted


# --- 1. Choices on one line, two per line, A), inline with question, inline answer ---


def test_one_line_and_two_per_line_choices_and_grading():
    text = (
        "Câu 1: 1+1 bằng?\n"
        "A. 1 B. 2 C. 3 D. 4\n"
        "Câu 2: Chọn số chẵn?\n"
        "A. 3 B. 4\n"
        "C. 5 D. 7\n"
        "Câu 3: Ngôn ngữ nào biên dịch sang bytecode JVM?\n"
        "A) C B) Java C) Rust D) Go\n"
        "Câu 4: 1+1 bằng? A. 1 B. 2 C. 3 D. 4\n"
        "Câu 5: Kiểu bất biến trong Python?\n"
        "A. list B. tuple C. dict D. set Đáp án: B\n"
        "ĐÁP ÁN\n"
        "1-B 2-B 3-B 4-B\n"
    )
    items = extract_numbered(text)
    _assert_invariants(items, text)
    by_loc = {item["location"]: item for item in items}

    assert by_loc["Câu 1:"]["choices"] == ["1", "2", "3", "4"]
    assert by_loc["Câu 1:"]["answer"] == "B"
    assert by_loc["Câu 2:"]["choices"] == ["3", "4", "5", "7"]
    assert by_loc["Câu 3:"]["choices"] == ["C", "Java", "Rust", "Go"]
    assert by_loc["Câu 4:"]["prompt"] == "1+1 bằng?"
    assert by_loc["Câu 4:"]["choices"] == ["1", "2", "3", "4"]
    assert by_loc["Câu 5:"]["choices"] == ["list", "tuple", "dict", "set"]
    assert by_loc["Câu 5:"]["answer"] == "B"

    # Grading marks B right and A wrong for the one-line-choice question whose key says B.
    q1 = by_loc["Câu 1:"]
    assert q1["type"] == "mcq"
    assert grade(q1["type"], q1["choices"], q1["answer"], "B") is True
    assert grade(q1["type"], q1["choices"], q1["answer"], "A") is False
    # Also holds for the inline-on-question-line MCQ and inline "Đáp án: B".
    for loc in ("Câu 4:", "Câu 5:"):
        item = by_loc[loc]
        assert grade(item["type"], item["choices"], item["answer"], "B") is True
        assert grade(item["type"], item["choices"], item["answer"], "A") is False


@pytest.mark.parametrize(
    "prompt",
    [
        "Vitamin A. B. subtilis là vi khuẩn có lợi hay có hại?",
        "Theo Nguyễn Văn A. Bài toán này giải bằng cách nào?",
        "Trong tình huống này chọn A. hoặc B. đều đúng hay sai?",
        "Should the team follow Plan A. Then do B.",
        "Cho danh sách xs.\na) Sắp xếp xs.\nb) Tìm phần tử lớn nhất.",
        "Nêu ý chính của:\n- Chủ đề A. Máy tính\n- Chủ đề B. Mạng\n- Chủ đề C. Đạo đức",
    ],
)
def test_ordinary_prose_and_lowercase_parts_are_never_split_into_choices(prompt):
    text = f"Câu 1. {prompt}\n"
    items = extract_numbered(text)
    _assert_invariants(items, text)
    assert len(items) == 1
    assert items[0]["choices"] == []
    assert items[0]["prompt"] == prompt


def test_prose_with_marker_before_real_choices_and_line_start_preservation():
    text = (
        "Câu 1. Theo Nguyễn Văn A. kết quả 2 + 2 bằng? A. 3 B. 4 C. 5 D. 6\n"
        "Câu 2. Chọn câu đúng về vi khuẩn:\n"
        "A. Vi khuẩn B. subtilis sống trong đất\n"
        "B. Vi khuẩn E. coli sống trong ruột\n"
        "C. Cả hai đều đúng\n"
        "D. Cả hai đều sai\n"
    )
    items = extract_numbered(text)
    _assert_invariants(items, text)
    assert items[0]["prompt"] == "Theo Nguyễn Văn A. kết quả 2 + 2 bằng?"
    assert items[0]["choices"] == ["3", "4", "5", "6"]
    assert items[1]["choices"] == [
        "Vi khuẩn B. subtilis sống trong đất",
        "Vi khuẩn E. coli sống trong ruột",
        "Cả hai đều đúng",
        "Cả hai đều sai",
    ]


def test_without_answers_strips_inline_answer_on_last_choice_line():
    pages = ["Câu 1: 1+1 bằng?\nA. 1 B. 2 C. 3 D. 4 Đáp án: B\nCâu 2: 2+2 bằng?"]
    stripped = without_answers(pages)
    assert "Đáp án" not in stripped[0]
    assert "A. 1 B. 2 C. 3 D. 4" in stripped[0]
    assert "Câu 2: 2+2 bằng?" in stripped[0]


@pytest.mark.parametrize("below", ["Giải thích: vì 1 cộng 1 bằng 2.", "PHẦN II. TỰ LUẬN"])
def test_a_right_choice_is_right_whatever_is_printed_below_the_answer(below):
    [item] = extract_numbered(f"Câu 1. 1 + 1 = ?\nA. 1\nB. 2\nC. 3\nĐáp án: B\n{below}")
    marked = [grade(item["type"], item["choices"], item["answer"], letter) for letter in "ABC"]
    assert marked == [False, True, False]


# --- 2. Numbering with no space or another mark, and KEY_ENTRY ---


def test_tight_labelled_slash_and_q_numbering():
    text = (
        "Bài tập\n"
        "Câu 1:Tính 2 + 3.\n"
        "Bài 2.Tìm x biết 2x = 6.\n"
        "1/ Tính 4 * 5.\n"
        "2/Tính 6 * 7.\n"
        "3.Tìm x biết x + 1 = 4.\n"
        "4)Tính 9 - 2.\n"
        "Q1. What is a stack?\n"
        "Q2:Define recursion.\n"
        "Q.3 Explain Big-O notation.\n"
        "Q 4) Compare BFS and DFS.\n"
    )
    items = extract_numbered(text)
    _assert_invariants(items, text)
    assert [item["location"] for item in items] == [
        "Câu 1:",
        "Bài 2.",
        "1/",
        "2/",
        "3.",
        "4)",
        "Q1.",
        "Q2:",
        "Q.3",
        "Q 4)",
    ]
    assert items[0]["prompt"] == "Tính 2 + 3."
    assert items[1]["prompt"] == "Tìm x biết 2x = 6."
    assert items[2]["prompt"] == "Tính 4 * 5."
    assert items[3]["prompt"] == "Tính 6 * 7."
    assert items[4]["prompt"] == "Tìm x biết x + 1 = 4."
    assert items[5]["prompt"] == "Tính 9 - 2."
    assert items[6]["prompt"] == "What is a stack?"
    assert items[7]["prompt"] == "Define recursion."
    assert items[8]["prompt"] == "Explain Big-O notation."
    assert items[9]["prompt"] == "Compare BFS and DFS."


def test_decimals_subsections_fractions_dates_and_non_q_words_do_not_match():
    text = (
        "Exercises\n"
        "3.14 is pi?\n"
        "2.5 kg of rice?\n"
        "1.2. Mở đầu?\n"
        "1/2 cốc nước?\n"
        "1/9/2026?\n"
        "2/3?\n"
        "Quiz 1: What is this?\n"
        "Q&A session?\n"
    )
    assert extract_numbered(text) == []


def test_answer_key_accepts_new_marks_and_preserves_fractions():
    key_text = (
        "1/ B\n"
        "Q1a: C\n"
        "Câu 2:D\n"
        "Q.3: 1/2\n"
        "4-A 5-C 6-D\n"
        "Câu | 7 | 8\n"
        "Đáp án | True | 42\n"
    )
    assert answer_key(key_text) == {
        "1": "B",
        "1a": "C",
        "2": "D",
        "3": "1/2",
        "4": "A",
        "5": "C",
        "6": "D",
        "7": "True",
        "8": "42",
    }


# --- 3. Unicode NFD normalization ---


def test_nfd_vietnamese_document_extraction_and_without_answers():
    nfc_pages = [
        "ĐỀ KIỂM TRA\nCâu 1. Tính tổng 2 + 3?\nA. 4 B. 5 C. 6 D. 7\nĐáp án: B\nTrang 1/2",
        "Bài 2. Giải thích đệ quy.\nĐÁP ÁN\nCâu 1: B\nBài 2: Hàm tự gọi chính nó\nTrang 2/2",
    ]
    nfd_pages = [unicodedata.normalize("NFD", p) for p in nfc_pages]
    assert any(not unicodedata.is_normalized("NFC", p) for p in nfd_pages)

    doc, _ = document_text(nfd_pages)
    assert unicodedata.is_normalized("NFC", doc)

    items = extract_document(nfd_pages)
    assert [item["location"] for item in items] == ["Câu 1.", "Bài 2."]
    assert items[0]["choices"] == ["4", "5", "6", "7"]
    assert items[0]["answer"] == "B"
    assert items[1]["answer"] == "Hàm tự gọi chính nó"
    assert all(exact(item, doc) for item in items)
    # exact() also holds against the raw NFD text via canonical Unicode normalization.
    assert all(exact(item, "\n".join(nfd_pages)) for item in items)

    stripped = without_answers(nfd_pages)
    assert all(unicodedata.is_normalized("NFC", page) for page in stripped)
    joined = "\n".join(stripped)
    assert "Đáp án:" not in joined
    assert "Hàm tự gọi chính nó" not in joined
    assert "Tính tổng 2 + 3?" in joined
    assert "Giải thích đệ quy." in joined


def test_qa_answer_question_withholds_answers_on_nfd_pages():
    class Echo(LLMClient):
        def complete(self, prompt, **kwargs):
            quote = "Câu 1. Tính tổng 2 + 3?"
            return LLMResult(
                text=json.dumps({"answer": prompt, "citations": [{"source_id": "p1", "quote": quote}]}),
                input_tokens=0,
                output_tokens=0,
                cost_usd=0.0,
            )

    nfd_text = unicodedata.normalize(
        "NFD",
        "Câu 1. Tính tổng 2 + 3?\nLời giải: Cộng hai số được 5.\nĐáp án: 5\nCâu 2. Nêu khái niệm đệ quy.",
    )
    ans = answer_question("Tính tổng 2 + 3?", [{"id": "p1", "page": 1, "file_name": "nfd.txt", "text": nfd_text}], llm=Echo())
    assert ans.found
    assert "Cộng hai số" not in ans.text
    assert "Đáp án" not in ans.text


def test_nfd_fixture_file_is_stored_in_nfd_on_disk():
    raw = (FIXTURES / "vietnamese_nfd.txt").read_text(encoding="utf-8")
    assert unicodedata.is_normalized("NFD", raw)
    assert not unicodedata.is_normalized("NFC", raw)


# --- 4. Agenda vs. exercises ---


@pytest.mark.parametrize(
    "agenda",
    [
        "Questions\n1. Introduction\n2. Binary search\n3. Summary",
        "Câu hỏi\n1. Giới thiệu\n2. Tính chất của cây\n3. Tổng kết",
        "Questions\n1. Giới thiệu\n2. Giải thuật\n3. Tổng kết",
    ],
)
def test_agendas_under_section_headings_give_nothing(agenda):
    assert extract_numbered(agenda) == []


@pytest.mark.parametrize(
    ("text", "expected_count"),
    [
        ("Exercises\n1. Compute 2 + 2.\n2. Explain recursion.", 2),
        ("ĐỀ KIỂM TRA GIỮA KỲ\n1. Phần mềm là gì?\n2. Trình bày mô hình thác nước.", 2),
        ("Bài tập\n1. Tính 3x4\n2. Tìm x biết 2x = 6", 2),
        ("1. Chọn đáp án đúng:\nA. 1\nB. 2\nC. 3\nD. 4", 1),
        ("Bài tập\n1. Chọn đáp án đúng:\nA. 1 B. 2 C. 3 D. 4", 1),
        # One oddly worded item in a real exam stays because its sibling asks something.
        ("Exercises\n1. Recursion base case\n2. Explain why recursion terminates.", 2),
        # Labelled questions are always kept, even without a heading or task verb.
        ("Câu 1. Giới thiệu\nExercise 2. Summary", 2),
    ],
)
def test_real_exercises_and_labelled_questions_are_kept(text, expected_count):
    items = extract_numbered(text)
    _assert_invariants(items, text)
    assert len(items) == expected_count


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # A number on a line of its own, as exams and two-column PDFs print it.
        ("Câu 1\nTính tổng 2 + 3.\nCâu 2\nGiải thích đệ quy.", ["Câu 1", "Câu 2"]),
        ("Problem 3\nProve that n^2 is even.", ["Problem 3"]),
        ("Exercises\n1.\nCompute 2 + 2.\n2.\nExplain recursion.", ["1.", "2."]),
        # The list decides: verbs nobody listed still end like a sentence.
        ("Exercises\n1. Shade the region.\n2. Label the axes.", ["1.", "2."]),
        # "Q1" without a mark is a quarter of the year.
        ("Q1 2026 revenue grew\nQ1. Why did it grow?", ["Q1."]),
    ],
)
def test_layouts_that_were_already_read_still_are(text, expected):
    assert [item["location"] for item in extract_numbered(text)] == expected


@pytest.mark.parametrize(
    "text",
    [
        (
            "Bài tập\n1. Tính 3x4.\n2. Tìm x.\n3. Tài liệu tham khảo (References)\n[1] Giải tích.\n"
            "4. Thông tin ban hành\nQuyết định số 12, ký ngày 3 tháng 5."
        ),
        # A wrapped line that only begins like a heading ends nothing.
        "Exercises\n1. Draw the\ncontents of the stack after each call.\n2. Trace fib(4).",
    ],
)
def test_a_heading_of_another_part_ends_the_exercises_above_it(text):
    assert [item["location"] for item in extract_numbered(text)] == ["1.", "2."]


def test_an_agenda_after_real_exercises_is_a_list_of_its_own():
    text = "Bài tập\n1. Tính 3x4.\n2. Tìm x.\nNội dung\n1. Giới thiệu\n2. Cây nhị phân\n3. Tổng kết"
    assert [item["prompt"].split("\n")[0] for item in extract_numbered(text)] == ["Tính 3x4.", "Tìm x."]


def test_agenda_and_exercises_under_separate_headings_are_decided_per_list():
    text = (
        "Questions\n"
        "1. Introduction\n"
        "2. Binary search\n"
        "3. Summary\n\n"
        "Exercises\n"
        "1. Compute 2 + 2.\n"
        "2. Explain recursion.\n"
    )
    items = extract_numbered(text)
    _assert_invariants(items, text)
    assert [item["prompt"] for item in items] == ["Compute 2 + 2.", "Explain recursion."]


# --- 5. Hostile-input linear timing bound ---


@pytest.mark.parametrize(
    ("start", "repeated"),
    [
        ("", ["A. "]),
        ("Câu 1: ", ["A. "]),
        ("", ["1/"]),
        ("", ["Câu 1:"]),
        ("", ["Câu 1:\n"]),
        ("", ["Đáp án\n"]),
        ("Đáp án", [" "]),
        ("Nội dung", [" "]),
        ("Bài tập\n", ["1. Nội dung\n"]),
        ("Câu 1: A. x", ["\n foo B. y"]),
        ("Câu 1: x?", ["\nB. y", "\nA. x"]),
        ("Câu 1: x?", ["\nA. x", " foo B. y"]),
        ("Câu 1: x", ["? A. ", " B. y"]),
    ],
)
def test_hostile_input_is_read_in_linear_time(start, repeated):
    size = 300_000  # reading this much again from every mark takes minutes, once well under 1 s
    text = start + "".join(part * (size // len(part)) for part in repeated) + "x"
    began = time.monotonic()
    extract_numbered(text)
    assert time.monotonic() - began < 10


# --- 6. Recall eval passes for every text-layer fixture ---


def test_recall_eval_passes_for_every_text_layer_fixture():
    manifest = json.loads((FIXTURES / "gold.json").read_text(encoding="utf-8"))
    text_fixtures = [entry for entry in manifest if not entry["ocr"]]
    assert len(text_fixtures) >= 8
    for entry in text_fixtures:
        report = run_exercise_recall.score(
            FIXTURES / entry["file"], entry["exercises"], ocr=entry["ocr"]
        )
        assert run_exercise_recall.passes(report), report
