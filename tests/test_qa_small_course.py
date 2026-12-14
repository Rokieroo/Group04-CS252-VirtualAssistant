"""Q&A in a one- or two-page course (e.g. one syllabus DOCX) still finds quoted answers."""

from app.qa import answer_question
from app.retrieval import NOT_FOUND_MESSAGE, retrieve_top_k
from app.retrieval.bm25 import BM25Retriever

SYLLABUS = (
    "CS102 Introduction to Databases. Week 3: The ER model describes entities, "
    "attributes and relationships between them. Week 5: Transactions and ACID. "
    "Two-phase locking acquires all locks before releasing any lock, which keeps "
    "schedules serializable. Week 6: Midterm written exam."
)
ONE_PAGE = [{"id": "s_1", "page": 1, "file_name": "cs102.docx", "text": SYLLABUS}]
TWO_PAGES = ONE_PAGE + [
    {"id": "s_2", "page": 2, "file_name": "cs102.docx", "text": "Grading: midterm 30%, final 50%."}
]


def test_one_page_course_retrieves_matching_page():
    hits = retrieve_top_k("two-phase locking", ONE_PAGE)
    assert [hit.source_id for hit in hits] == ["s_1"]


def test_small_corpus_threshold_only_applies_below_three_pages():
    assert BM25Retriever(ONE_PAGE)._small_corpus
    assert BM25Retriever(TWO_PAGES)._small_corpus
    three = TWO_PAGES + [{"id": "s_3", "page": 3, "file_name": "x", "text": "Office hours."}]
    assert not BM25Retriever(three)._small_corpus


def test_one_page_course_answers_with_verbatim_quote():
    answer = answer_question("What is two-phase locking?", ONE_PAGE)
    assert answer.found
    assert answer.text != NOT_FOUND_MESSAGE
    assert answer.citations and all(citation.quote in SYLLABUS for citation in answer.citations)


def test_english_question_words_do_not_dilute_coverage():
    answer = answer_question("What is an ER model?", TWO_PAGES)
    assert answer.found


def test_off_topic_question_in_one_page_course_is_not_found():
    vi = answer_question("Công thức nấu phở bò Nam Định là gì?", ONE_PAGE)
    assert not vi.found and vi.fallback_reason == "not_found"

    # Shared English filler words ("the", "to") must never push an off-topic question over coverage.
    en = answer_question("What is the recipe to cook pho?", ONE_PAGE)
    assert not en.found and en.text == NOT_FOUND_MESSAGE

    # A question made solely of filler words has no content terms to ground.
    empty_intent = answer_question("What is the?", ONE_PAGE)
    assert not empty_intent.found and empty_intent.text == NOT_FOUND_MESSAGE


def test_explicit_min_score_is_respected_even_for_small_corpus():
    assert retrieve_top_k("two-phase locking", ONE_PAGE, min_score=10.0) == []
