"""AI & deterministic roadmap personalization proposal engine (#331).

Pure domain logic (ADR 003: no FastAPI/Starlette/backend imports). Canonical
``origin='syllabus'`` topics are never deleted; proposals only adjust minutes,
mark known topics skipped, add optional ``user_custom`` foundation helpers,
split overloaded weeks (without crossing milestone caps), or reorder within a week.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Sequence

from app.llm import (
    LLMClient,
    RetryableError,
    can_invoke_llm,
    classify_llm_error,
    is_live_client,
)

PROPOSAL_ACTIONS: tuple[str, ...] = (
    "adjust_minutes",
    "skip_known",
    "add_foundation",
    "split_week",
    "reorder_within_week",
)

_PROPOSAL_PROMPT = (
    "You personalize a student's weekly study roadmap without ever deleting canonical syllabus topics. "
    "Respond strictly as JSON with 'summary' and 'changes'. Each change uses an existing node_id and an "
    "action in ('adjust_minutes', 'skip_known', 'add_foundation', 'split_week', 'reorder_within_week')."
)

_PROPOSAL_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "changes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "node_id": {"type": "string"},
                    "action": {"type": "string", "enum": list(PROPOSAL_ACTIONS)},
                    "from_value": {"type": ["integer", "string", "null"]},
                    "to_value": {"type": ["integer", "string", "null"]},
                    "reason": {"type": "string"},
                },
                "required": ["node_id", "action", "from_value", "to_value", "reason"],
            },
        },
    },
    "required": ["summary", "changes"],
}


def _offline_personalization(
    nodes: Sequence[dict],
    *,
    weekly_hours: int,
    target_goal: str,
    current_level: str,
    language: str,
) -> tuple[list[dict], str]:
    topics = [n for n in nodes if n.get("type") == "topic"]
    milestones = [n for n in nodes if n.get("type") == "milestone"]
    if not topics:
        msg = (
            "Lộ trình hiện chưa có chặng học nào để cá nhân hóa."
            if language == "vi"
            else "No study stages are available to personalize yet."
        )
        return [], msg

    weekly_budget = max(60, min(3000, weekly_hours * 60))
    milestone_weeks = [
        int(m.get("resolved_week") or m.get("week"))
        for m in milestones
        if (m.get("resolved_week") or m.get("week")) is not None
    ]
    milestone_cap = min(milestone_weeks) if milestone_weeks else max(
        int(t.get("resolved_week") or t.get("week") or 1) for t in topics
    )

    by_week: dict[int, list[dict]] = defaultdict(list)
    for t in topics:
        w = int(t.get("resolved_week") or t.get("week") or 1)
        by_week[w].append(t)

    changes: list[dict] = []
    seen_nodes: set[str] = set()
    goal_tokens = {tok for tok in (target_goal or "").casefold().split() if len(tok) >= 3}

    # 1. Mark already-mastered or learner-known topics cleanly without deleting syllabus nodes.
    for t in topics:
        if t.get("status") == "verified_passed" or t.get("known") == "tested":
            continue
        if t.get("known") in {"learner", "inferred"}:
            changes.append(
                {
                    "node_id": t["id"],
                    "action": "skip_known",
                    "from_value": t.get("status") or "available",
                    "to_value": "self_marked",
                    "reason": (
                        "Bạn đã nắm vững kiến thức này nên có thể lướt nhanh, giữ nguyên mục gốc giáo trình."
                        if language == "vi"
                        else "Marked as fast-track since you already know it while keeping the canonical syllabus stage."
                    ),
                }
            )
            seen_nodes.add(t["id"])
            if len(changes) >= 2:
                break

    # 2. Rebalance overloaded weeks cleanly (adjust minutes or split into next week <= milestone_cap).
    for week, w_topics in sorted(by_week.items()):
        total_mins = sum(int(t.get("duration_minutes") or 60) for t in w_topics)
        if total_mins <= weekly_budget:
            continue
        per_topic = max(30, min(90, int(weekly_budget / max(len(w_topics), 1))))
        if len(w_topics) >= 2 and week + 1 <= milestone_cap:
            candidate = w_topics[-1]
            if candidate["id"] not in seen_nodes:
                changes.append(
                    {
                        "node_id": candidate["id"],
                        "action": "split_week",
                        "from_value": week,
                        "to_value": week + 1,
                        "reason": (
                            f"Giãn tải Tuần {week} ({total_mins} phút > quỹ {weekly_budget} phút) sang Tuần {week + 1} trước mốc kiểm tra."
                            if language == "vi"
                            else f"Relieves Week {week} ({total_mins} min > {weekly_budget} min budget) by moving into Week {week + 1} before the assessment milestone."
                        ),
                    }
                )
                seen_nodes.add(candidate["id"])
        for t in w_topics:
            if t["id"] in seen_nodes:
                continue
            cur = int(t.get("duration_minutes") or 60)
            if cur > per_topic:
                changes.append(
                    {
                        "node_id": t["id"],
                        "action": "adjust_minutes",
                        "from_value": cur,
                        "to_value": per_topic,
                        "reason": (
                            f"Điều chỉnh thời lượng để vừa quỹ {weekly_hours} giờ/tuần."
                            if language == "vi"
                            else f"Fits your {weekly_hours} h/week study budget without delaying milestones."
                        ),
                    }
                )
                seen_nodes.add(t["id"])
                break

    # 3. Support basic/struggling learners with a foundation prep step on earliest unpassed stage.
    unpassed = [
        t
        for t in topics
        if t.get("status") not in {"verified_passed", "self_marked"}
    ]
    weak_target = next(
        (
            t
            for t in unpassed
            if (t.get("best_test_score") is not None and float(t["best_test_score"]) < 70.0)
        ),
        unpassed[0] if unpassed else None,
    )
    if weak_target is not None and (
        current_level == "basic" or weak_target.get("best_test_score") is not None
    ):
        title = weak_target.get("title") or "Topic"
        changes.append(
            {
                "node_id": weak_target["id"],
                "action": "add_foundation",
                "from_value": None,
                "to_value": (
                    f"Ôn nền tảng: {title}" if language == "vi" else f"Foundation review: {title}"
                ),
                "reason": (
                    "Bổ sung bước ôn nền tảng 45 phút giúp nắm chắc khái niệm trước khi làm bài test."
                    if language == "vi"
                    else "Adds a 45-min foundational primer before the stage mastery check."
                ),
            }
        )

    # 4. If goal keywords match a topic in a multi-topic week, prioritize it within the week.
    if goal_tokens:
        for week, w_topics in sorted(by_week.items()):
            if len(w_topics) < 2:
                continue
            for t in w_topics[1:]:
                if t["id"] in seen_nodes:
                    continue
                if any(tok in (t.get("title") or "").casefold() for tok in goal_tokens):
                    changes.append(
                        {
                            "node_id": t["id"],
                            "action": "reorder_within_week",
                            "from_value": week,
                            "to_value": week,
                            "reason": (
                                f"Đưa '{t.get('title')}' lên ưu tiên đầu Tuần {week} theo mục tiêu của bạn."
                                if language == "vi"
                                else f"Prioritizes '{t.get('title')}' first within Week {week} to match your target goal."
                            ),
                        }
                    )
                    seen_nodes.add(t["id"])
                    break

    # Guarantee at least one sensible pacing adjustment if the roadmap had topics and no rule fired.
    if not changes and unpassed:
        first = unpassed[0]
        cur = int(first.get("duration_minutes") or 60)
        target = (
            min(90, cur + 15)
            if current_level == "basic"
            else max(35, int(cur * 0.8))
        )
        if target == cur:
            target = 45 if cur != 45 else 60
        changes.append(
            {
                "node_id": first["id"],
                "action": "adjust_minutes",
                "from_value": cur,
                "to_value": target,
                "reason": (
                    f"Tinh chỉnh nhịp học phù hợp trình độ {current_level} và quỹ {weekly_hours} giờ/tuần."
                    if language == "vi"
                    else f"Tunes stage pacing for {current_level} level and {weekly_hours} h/week budget."
                ),
            }
        )

    if language == "vi":
        summary = (
            f"Mina đề xuất {len(changes)} điều chỉnh nhẹ cho mục tiêu '{target_goal or 'ôn tập'}' "
            f"({weekly_hours} giờ/tuần, trình độ {current_level}) mà vẫn giữ nguyên 100% các mục giáo trình gốc."
        )
    else:
        summary = (
            f"Mina prepared {len(changes)} roadmap adjustment(s) for '{target_goal or 'your study plan'}' "
            f"({weekly_hours} h/week, {current_level} level) while preserving all canonical syllabus topics."
        )
    return changes[:6], summary


def propose_roadmap_personalization(
    nodes: Sequence[dict],
    *,
    weekly_hours: int = 6,
    target_goal: str = "",
    current_level: str = "basic",
    language: str = "en",
    llm: LLMClient | None = None,
) -> tuple[list[dict], str, str, str | None]:
    """Propose safe roadmap personalizations using live LLM or deterministic planner."""
    offline_changes, offline_summary = _offline_personalization(
        nodes,
        weekly_hours=weekly_hours,
        target_goal=target_goal,
        current_level=current_level,
        language=language,
    )
    if not can_invoke_llm(llm):
        return offline_changes, offline_summary, "offline", "not_configured"

    live = is_live_client(llm)
    valid_ids = {n["id"] for n in nodes if n.get("type") == "topic"}
    listing = "\n".join(
        f"- node_id={n['id']} | title={n.get('title')} | week={n.get('resolved_week') or n.get('week') or 1} "
        f"| minutes={n.get('duration_minutes') or 60} | status={n.get('status') or 'available'}"
        for n in nodes
        if n.get("type") == "topic"
    )
    prompt = (
        f"Language: {language}\nWeekly budget hours: {weekly_hours}\n"
        f"Current level: {current_level}\nTarget goal: {target_goal}\n"
        f"Topics:\n{listing}"
    )
    try:
        res = llm.complete(
            prompt,
            system=_PROPOSAL_PROMPT,
            json_schema=_PROPOSAL_SCHEMA,
            max_tokens=1024,
            temperature=0.0,
        )
        data = json.loads(res.text)
        raw_changes = data.get("changes") if isinstance(data, dict) else []
        validated: list[dict] = []
        if isinstance(raw_changes, list):
            for c in raw_changes:
                if not isinstance(c, dict):
                    continue
                nid = str(c.get("node_id") or "")
                action = str(c.get("action") or "")
                if nid not in valid_ids or action not in PROPOSAL_ACTIONS:
                    continue
                to_val = c.get("to_value")
                if action == "adjust_minutes" and isinstance(to_val, (int, float)):
                    to_val = max(20, min(240, int(to_val)))
                elif action == "split_week" and isinstance(to_val, (int, float)):
                    to_val = max(1, int(to_val))
                validated.append(
                    {
                        "node_id": nid,
                        "action": action,
                        "from_value": c.get("from_value"),
                        "to_value": to_val,
                        "reason": str(c.get("reason") or "Personalized adjustment.")[:300],
                    }
                )
        summary = str((data.get("summary") if isinstance(data, dict) else "") or "").strip()
        if validated:
            provider = "llm" if live else "offline"
            reason = None if live else "not_configured"
            return validated[:6], summary or offline_summary, provider, reason
        provider = "llm" if live else "offline"
        return offline_changes, summary or offline_summary, provider, None if live else "not_configured"
    except RetryableError as exc:
        return offline_changes, offline_summary, "offline", exc.reason
    except Exception as exc:  # noqa: BLE001
        return offline_changes, offline_summary, "offline", classify_llm_error(exc)


__all__ = [
    "PROPOSAL_ACTIONS",
    "propose_roadmap_personalization",
]
