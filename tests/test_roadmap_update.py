"""#230: a re-derived roadmap is matched to the stored one by concept, not by id."""

from dataclasses import dataclass

from app.roadmap import NodeSpec
from app.roadmap.update import milestone_covers, propose


@dataclass(frozen=True)
class Stored:
    id: str
    title: str
    week: int | None
    kind: str = "topic"


def summary(changes):
    return {(c.action, c.node_id, c.title, c.week) for c in changes}


def test_renamed_added_dropped_and_moved_nodes_are_told_apart():
    current = [
        Stored("rec", "Recursion", 1),
        Stored("sort", "Sorting algorithms", 2),
        Stored("graph", "Graph search", 3),
        Stored("mid", "Midterm exam", 3, "milestone"),
    ]
    proposed = [
        NodeSpec("topic", "Recursion and backtracking", week=1),
        NodeSpec("topic", "sorting Algorithm", week=2),
        NodeSpec("topic", "Dynamic programming", week=5),
        NodeSpec("milestone", "Midterm exam", week=4),
    ]
    changes = propose(current, [], proposed)
    assert summary(changes) == {
        ("update", "rec", "Recursion and backtracking", 1),
        ("update", "sort", "sorting Algorithm", 2),  # same words: only the spelling changed
        ("drop", "graph", "Graph search", 3),
        ("update", "mid", "Midterm exam", 4),
        ("add", None, "Dynamic programming", 5),
    }
    assert [c.week for c in changes] == sorted(c.week for c in changes)
    moved = next(c for c in changes if c.node_id == "mid")
    assert (moved.before_title, moved.before_week) == ("Midterm exam", 3)


def test_an_unchanged_roadmap_proposes_nothing():
    current = [Stored("rec", "Recursion", 1), Stored("mid", "Midterm", 2, "milestone")]
    proposed = [NodeSpec("topic", "Recursion", week=1), NodeSpec("milestone", "Midterm", week=2)]
    assert propose(current, [], proposed) == []


def test_titles_sharing_too_few_words_are_a_drop_and_an_add():
    changes = propose([Stored("g", "Graph search", 3)], [], [NodeSpec("topic", "Hashing", week=3)])
    assert summary(changes) == {("drop", "g", "Graph search", 3), ("add", None, "Hashing", 3)}


def test_a_topic_never_matches_a_milestone():
    changes = propose(
        [Stored("t", "Midterm review", 2)], [], [NodeSpec("milestone", "Midterm review", week=2)]
    )
    assert {c.action for c in changes} == {"drop", "add"}


def test_vietnamese_titles_match_without_accents_or_short_word_loss():
    current = [Stored("dq", "Đệ quy", 1), Stored("sx", "Sắp xếp", 2)]
    proposed = [NodeSpec("topic", "De quy", week=1), NodeSpec("topic", "Tìm kiếm", week=2)]
    assert summary(propose(current, [], proposed)) == {
        ("update", "dq", "De quy", 1),
        ("drop", "sx", "Sắp xếp", 2),
        ("add", None, "Tìm kiếm", 2),
    }


def test_a_returning_topic_restores_its_archived_node():
    archived = [Stored("old", "Graph search", 3)]
    changes = propose([], archived, [NodeSpec("topic", "graph Search", week=4)])
    assert summary(changes) == {("add", "old", "graph Search", 4)}
    assert changes[0].key == "add:old:topic:4:graph Search"


def test_an_archived_exact_match_wins_over_an_active_rename():
    changes = propose(
        [Stored("rb", "Recursion and backtracking", 2)],
        [Stored("rec", "Recursion", 1)],
        [NodeSpec("topic", "Recursion", week=1)],
    )
    assert summary(changes) == {
        ("add", "rec", "Recursion", 1),
        ("drop", "rb", "Recursion and backtracking", 2),
    }


def test_keys_are_stable_for_the_same_proposal_and_change_with_it():
    def key(week):
        return propose([Stored("n", "Hashing", 3)], [], [NodeSpec("topic", "Hashing", week=week)])[0].key

    proposed = [NodeSpec("topic", "Hashing", week=3)]
    assert propose([], [], proposed)[0].key == propose([], [], proposed)[0].key == "add:new:topic:3:Hashing"
    assert key(4) == key(4) != key(5)  # a newer syllabus moving it again is a new change


def test_each_stored_node_matches_at_most_one_proposed_node():
    changes = propose(
        [Stored("rec", "Recursion", 1)],
        [],
        [NodeSpec("topic", "Recursion", week=1), NodeSpec("topic", "Recursion", week=2)],
    )
    assert summary(changes) == {("add", None, "Recursion", 2)}


def test_milestones_cover_the_topics_taught_by_their_week():
    nodes = [
        Stored("a", "A", 1),
        Stored("b", "B", 3),
        Stored("c", "C", None),
        Stored("mid", "Midterm", 2, "milestone"),
        Stored("final", "Final", None, "milestone"),
    ]
    assert milestone_covers(nodes) == {"mid": ["a"], "final": ["a", "b", "c"]}
