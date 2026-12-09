"""The term start read back from task deadlines survives legacy deadlines (#391, #360 review).

Before #360 a personal (``user_custom``) topic's week counted toward an undated milestone's
fallback week. Deadlines written then must not outvote the real term origin now that
personal weeks no longer count.
"""

from datetime import UTC, datetime, timedelta

from assistant.backend.models import RoadmapNode, Task
from assistant.backend.syllabus_repository import (
    _derived_task_weeks,
    _legacy_task,
    _term_start,
)

WEEK = timedelta(weeks=1)
T = datetime(2026, 9, 7, tzinfo=UTC)
BEFORE_360 = datetime(2026, 12, 1, tzinfo=UTC)  # scheduled under the old fallback rule
AFTER_360 = datetime(2026, 12, 9, tzinfo=UTC)


def _node(node_id, *, type_="topic", week=None, origin="syllabus"):
    return RoadmapNode(
        id=node_id, roadmap_id="r1", type=type_, title=node_id, week=week, origin=origin,
        due_at=None, archived_at=None,
    )


def _legacy_roadmap():
    """One unweeked canonical topic, one week-10 personal topic, three undated milestones,
    with the deadlines scheduling wrote before personal topics stopped counting."""
    nodes = [
        _node("topic"),
        _node("custom", week=10, origin="user_custom"),
        *(_node(f"m{i}", type_="milestone") for i in range(3)),
    ]
    due = {"topic": T + WEEK, "custom": T + 10 * WEEK} | {f"m{i}": T + 11 * WEEK for i in range(3)}
    tasks = {
        n.id: Task(id=f"t-{n.id}", roadmap_node_id=n.id, due_at=due[n.id], created_at=BEFORE_360)
        for n in nodes
    }
    return nodes, tasks


def test_legacy_milestone_deadlines_do_not_shift_the_term_start():
    nodes, tasks = _legacy_roadmap()
    assert _term_start(nodes, tasks) == T


def test_undated_milestone_accepts_the_legacy_derivation():
    nodes, _ = _legacy_roadmap()
    milestone = nodes[2]
    # Current rule first (no weeked canonical topic: fallback week 2), then the legacy one.
    assert _derived_task_weeks(milestone, nodes) == [2, 11]


def test_without_personal_topics_there_is_one_reading():
    nodes = [_node("topic", week=3), _node("m", type_="milestone")]
    tasks = {
        "topic": Task(id="t1", roadmap_node_id="topic", due_at=T + 3 * WEEK),
        "m": Task(id="t2", roadmap_node_id="m", due_at=T + 4 * WEEK),
    }
    assert _derived_task_weeks(nodes[1], nodes) == [4]
    assert _term_start(nodes, tasks) == T


def test_current_rule_deadlines_still_recover_the_term_start():
    """Milestones scheduled under the current rule (personal weeks excluded) agree too."""
    nodes, tasks = _legacy_roadmap()
    for i in range(3):
        tasks[f"m{i}"].due_at = T + 2 * WEEK
    assert _term_start(nodes, tasks) == T


def _current_roadmap(moved_topic_to=None):
    """A week-10 topic, a week-11 personal topic and three undated milestones scheduled
    under the current rule (fallback week 11)."""
    nodes = [
        _node("topic", week=10),
        _node("custom", week=11, origin="user_custom"),
        *(_node(f"m{i}", type_="milestone") for i in range(3)),
    ]
    due = {"topic": T + 10 * WEEK, "custom": T + 11 * WEEK} | {
        f"m{i}": T + 11 * WEEK for i in range(3)
    }
    if moved_topic_to is not None:
        due["topic"] = moved_topic_to
    tasks = {
        n.id: Task(id=f"t-{n.id}", roadmap_node_id=n.id, due_at=due[n.id], created_at=AFTER_360)
        for n in nodes
    }
    return nodes, tasks


def test_one_moved_deadline_cannot_outvote_the_unedited_ones():
    """Even if the milestones were legacy, a moved topic deadline must not tie them over."""
    nodes, tasks = _current_roadmap(moved_topic_to=T + 9 * WEEK)
    assert _term_start(nodes, tasks) == T
    for task in tasks.values():
        task.created_at = BEFORE_360
    assert _term_start(nodes, tasks) == T


def test_a_current_task_has_only_the_current_reading():
    """A deadline the learner set to the old rule's week is theirs, not a derived one."""
    nodes, tasks = _current_roadmap()
    milestone = nodes[2]
    assert _derived_task_weeks(milestone, nodes, legacy=_legacy_task(tasks["m0"])) == [11]
    tasks["m0"].created_at = BEFORE_360
    assert _derived_task_weeks(milestone, nodes, legacy=_legacy_task(tasks["m0"])) == [11, 12]


def test_one_edited_deadline_does_not_recruit_the_old_reading():
    """A personal topic added after scheduling gives milestones a second reading; the one
    topic deadline, edited to match it, must not pull them over (#404 review)."""
    nodes = [
        _node("topic", week=10),
        _node("custom", week=11, origin="user_custom"),  # added later: no task of its own
        *(_node(f"m{i}", type_="milestone") for i in range(3)),
    ]
    due = {"topic": T + 9 * WEEK} | {f"m{i}": T + 11 * WEEK for i in range(3)}
    tasks = {
        n.id: Task(id=f"t-{n.id}", roadmap_node_id=n.id, due_at=due[n.id], created_at=BEFORE_360)
        for n in nodes if n.id in due
    }
    assert _term_start(nodes, tasks) == T


def test_old_scheduler_tasks_after_the_cutoff_still_recover_the_term():
    """Milestones the old scheduler wrote during a deploy window still read both ways."""
    nodes, tasks = _legacy_roadmap()
    for task in tasks.values():
        task.created_at = AFTER_360
    assert _term_start(nodes, tasks) == T


def test_corroboration_is_independent_of_milestone_order():
    """Milestone votes must not accumulate into corroboration evidence for later milestones."""
    nodes = [
        _node("topic", week=10),
        _node("custom", week=11, origin="user_custom"),
        *(_node(f"m{i}", type_="milestone") for i in range(5)),
    ]
    due = (
        {"topic": T + 9 * WEEK, "m0": T + 10 * WEEK}
        | {f"m{i}": T + 11 * WEEK for i in range(1, 5)}
    )
    tasks = {
        n.id: Task(id=f"t-{n.id}", roadmap_node_id=n.id, due_at=due[n.id], created_at=BEFORE_360)
        for n in nodes if n.id in due
    }
    assert _term_start(nodes, tasks) == T
