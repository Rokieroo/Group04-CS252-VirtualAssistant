"""Pure domain state machine for stage progress and prerequisite gating (#323)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

PASS_THRESHOLD_PCT = 80
MANUAL_STAGE_STATUSES = frozenset({"in_progress", "self_marked"})
STAGE_STATUSES = frozenset(
    {
        "locked",
        "available",
        "in_progress",
        "self_marked",
        "verified_passed",
        "needs_review",
    }
)


def is_parent_satisfied(parent_status: str, *, gating_mode: str = "strict") -> bool:
    """Return True when a prerequisite parent satisfies the gate rule."""
    if gating_mode == "soft":
        return parent_status in {"verified_passed", "self_marked"}
    return parent_status == "verified_passed"


def resolve_persisted_status(
    persisted_status: str | None,
    *,
    known: str | None = None,
    task_status: str | None = None,
    mastery: float = 0.0,
) -> str:
    """Reconcile explicit stage status with legacy known/task/mastery evidence."""
    status = persisted_status or "available"
    if (
        status == "verified_passed"
        or known == "tested"
        or mastery >= PASS_THRESHOLD_PCT / 100.0
    ):
        return "verified_passed"
    if status == "needs_review":
        return "needs_review"
    if status == "self_marked" or known is not None or task_status == "completed":
        return "self_marked"
    if status == "in_progress" or task_status == "in_progress" or mastery > 0.0:
        return "in_progress"
    return "available" if status in {"locked", "available"} else status


def compute_gate_locks(
    node_ids: Iterable[str],
    strict_edges: Iterable[tuple[str, str]],
    resolved_statuses: Mapping[str, str],
    *,
    gating_mode: str = "strict",
) -> dict[str, bool]:
    """Return node_id -> gate_locked based on direct and transitive strict ancestors."""
    known_ids = set(node_ids)
    parents_by_child: dict[str, list[str]] = {nid: [] for nid in known_ids}
    for parent_id, child_id in strict_edges:
        if parent_id in known_ids and child_id in known_ids and parent_id != child_id:
            parents_by_child[child_id].append(parent_id)

    locks: dict[str, bool] = {}
    for nid in known_ids:
        if resolved_statuses.get(nid) == "verified_passed":
            locks[nid] = False
            continue
        stack = list(parents_by_child.get(nid, ()))
        visited: set[str] = set()
        locked = False
        while stack:
            anc = stack.pop()
            if anc in visited:
                continue
            visited.add(anc)
            if not is_parent_satisfied(
                resolved_statuses.get(anc, "available"), gating_mode=gating_mode
            ):
                locked = True
                break
            stack.extend(parents_by_child.get(anc, ()))
        locks[nid] = locked
    return locks


def effective_stage_status(persisted_or_resolved: str, *, gate_locked: bool) -> str:
    """Overlay live prerequisite lock onto a stage status."""
    if persisted_or_resolved == "verified_passed":
        return "verified_passed"
    if gate_locked:
        return "locked"
    if persisted_or_resolved == "locked":
        return "available"
    return persisted_or_resolved


def next_manual_stage_status(
    current_status: str,
    requested_status: str,
    *,
    gate_locked: bool,
) -> str:
    """Validate manual progress transition without ever downgrading verified_passed."""
    if requested_status not in MANUAL_STAGE_STATUSES:
        raise ValueError("invalid_manual_status")
    if gate_locked:
        raise ValueError("stage_locked")
    if current_status == "verified_passed":
        return "verified_passed"
    return requested_status


def evaluate_assessment_outcome(
    score_pct: float,
    previous_status: str,
    *,
    threshold_pct: int = PASS_THRESHOLD_PCT,
) -> tuple[str, bool]:
    """Compute (new_status, passed) for a stage assessment submission."""
    passed = score_pct >= threshold_pct
    if passed:
        return "verified_passed", True
    if previous_status == "verified_passed":
        return "verified_passed", False
    return "needs_review", False


def recommended_level_for_score(score_pct: float) -> str:
    """Map assessment score percentage onto catalog proficiency buckets."""
    if score_pct < PASS_THRESHOLD_PCT:
        return "basic"
    if score_pct < 85.0:
        return "intermediate"
    return "advanced"
