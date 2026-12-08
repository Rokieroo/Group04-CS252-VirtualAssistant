"""Pure topological tier computation for the Tiered Program Map (#322)."""

from __future__ import annotations

from collections import defaultdict, deque
from collections.abc import Iterable, Sequence

_IT_CS_TIER_LABELS: dict[int, str] = {
    1: "Foundation",
    2: "Core",
    3: "Advanced",
    4: "Specialization",
}

_K12_VN_TIER_LABELS: dict[int, str] = {
    1: "Nền tảng",
    2: "Trọng tâm",
    3: "Vận dụng cao",
    4: "Chuyên sâu",
}


def compute_course_tiers(
    course_ids: Sequence[str],
    edges: Iterable[tuple[str, str]],
) -> dict[str, int]:
    """Return 1-based longest-path prerequisite tiers for a set of courses.

    Courses with no incoming prerequisites sit in Tier 1. Each directed edge
    ``(parent_course_id, child_course_id)`` pushes ``child`` to at least
    ``tier[parent] + 1``. Any unexpected cycle falls back to bounded relaxation.
    """
    tiers: dict[str, int] = {cid: 1 for cid in course_ids}
    if not tiers:
        return tiers

    indegree: dict[str, int] = {cid: 0 for cid in course_ids}
    children: dict[str, list[str]] = defaultdict(list)
    seen_edges: set[tuple[str, str]] = set()

    for parent, child in edges:
        if parent not in tiers or child not in tiers or parent == child:
            continue
        pair = (parent, child)
        if pair in seen_edges:
            continue
        seen_edges.add(pair)
        children[parent].append(child)
        indegree[child] += 1

    queue: deque[str] = deque(cid for cid in course_ids if indegree[cid] == 0)
    visited = 0
    while queue:
        parent = queue.popleft()
        visited += 1
        next_tier = tiers[parent] + 1
        for child in children.get(parent, ()):
            tiers[child] = max(tiers[child], next_tier)
            indegree[child] -= 1
            if indegree[child] == 0:
                queue.append(child)

    if visited < len(tiers):
        # Defensive cycle guard if legacy non-DAG rows exist.
        cap = len(tiers)
        for _ in range(cap):
            changed = False
            for parent, child in seen_edges:
                candidate = min(cap, tiers[parent] + 1)
                if candidate > tiers[child]:
                    tiers[child] = candidate
                    changed = True
            if not changed:
                break

    return tiers


def tier_labels(track: str, max_tier: int = 3) -> list[dict[str, int | str]]:
    """Build ordered tier metadata rows spanning 1..max(3, max_tier)."""
    labels = _K12_VN_TIER_LABELS if track == "k12_vn" else _IT_CS_TIER_LABELS
    top = max(3, max_tier)
    out: list[dict[str, int | str]] = []
    for tier in range(1, top + 1):
        default_label = f"Mức {tier}" if track == "k12_vn" else f"Tier {tier}"
        out.append({"tier": tier, "label": labels.get(tier, default_label)})
    return out
