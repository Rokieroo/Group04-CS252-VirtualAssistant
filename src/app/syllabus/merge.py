"""Pure JSON merge rules when a new syllabus revision is uploaded for an existing course.

ADR 003: pure Python domain logic (no FastAPI, SQLAlchemy, or assistant.backend imports).
"""

from __future__ import annotations

import json


def _topic_title(raw: object) -> str | None:
    title = raw.get("title") if isinstance(raw, dict) else raw
    return title if isinstance(title, str) and title.strip() else None


def _merge_course_metadata(prev_course: dict, new_course: dict) -> dict:
    merged = dict(new_course)
    for key, prev_val in prev_course.items():
        inner = prev_val.get("value") if isinstance(prev_val, dict) else prev_val
        if inner not in (None, ""):
            merged[key] = prev_val
    return merged


def _merge_reviewed_warnings(prev_warnings: object, cur_warnings: object) -> list | None:
    if not isinstance(prev_warnings, list) or not prev_warnings:
        return None
    merged = list(cur_warnings) if isinstance(cur_warnings, list) else []
    for warning in prev_warnings:
        if warning not in merged:
            merged.append(warning)
    return merged


def _merge_weeks(prev_weeks: list, new_weeks: list) -> None:
    hidden_keys: set[tuple[int | None, str]] = set()
    custom_by_week: dict[int | None, list[tuple[str, dict]]] = {}

    for row in prev_weeks:
        if not isinstance(row, dict):
            continue
        wk = row.get("week")
        topics = row.get("topics") or []
        details = row.get("topic_details") or []
        for idx, raw_topic in enumerate(topics):
            title = _topic_title(raw_topic)
            if title is None:
                continue
            detail = details[idx] if idx < len(details) and isinstance(details[idx], dict) else {}
            norm_title = title.strip().casefold()
            if detail.get("hidden"):
                hidden_keys.add((wk, norm_title))
            if detail.get("origin") == "user_custom":
                custom_by_week.setdefault(wk, []).append((title, dict(detail)))

    weeks_by_num: dict[int | None, dict] = {}
    for row in new_weeks:
        if not isinstance(row, dict):
            continue
        wk = row.get("week")
        weeks_by_num[wk] = row
        topics = list(row.get("topics") or [])
        details = list(row.get("topic_details") or [])
        while len(details) < len(topics):
            details.append({"origin": "syllabus"})
        for idx, raw_topic in enumerate(topics):
            title = _topic_title(raw_topic)
            if title is not None and (wk, title.strip().casefold()) in hidden_keys:
                existing_detail = details[idx] if isinstance(details[idx], dict) else {}
                details[idx] = {**existing_detail, "hidden": True}
        row["topics"] = topics
        row["topic_details"] = details

    for wk, extras in custom_by_week.items():
        target = weeks_by_num.get(wk)
        if target is None:
            target = {"week": wk, "topics": [], "topic_details": []}
            new_weeks.append(target)
            weeks_by_num[wk] = target
        existing_titles = {
            t.strip().casefold()
            for raw_t in target["topics"]
            if (t := _topic_title(raw_t)) is not None
        }
        for title, detail in extras:
            norm = title.strip().casefold()
            if norm not in existing_titles:
                target["topics"].append(title)
                target["topic_details"].append(detail)
                existing_titles.add(norm)

    new_weeks.sort(
        key=lambda r: (r.get("week") is None, r.get("week") or 0)
        if isinstance(r, dict)
        else (True, 0)
    )


def merge_previous_syllabus_json(prev_raw: str | None, new_raw: str | None) -> str | None:
    """Preserve confirmed course metadata, custom topics, hidden flags, and reviewed warnings
    when a new syllabus revision is uploaded for an existing course."""
    if not prev_raw or not new_raw:
        return new_raw
    try:
        prev_doc = json.loads(prev_raw)
        new_doc = json.loads(new_raw)
    except ValueError:
        return new_raw
    if not isinstance(prev_doc, dict) or not isinstance(new_doc, dict):
        return new_raw

    prev_course = prev_doc.get("course") if isinstance(prev_doc.get("course"), dict) else {}
    new_course = new_doc.get("course") if isinstance(new_doc.get("course"), dict) else {}
    if prev_course:
        new_doc["course"] = _merge_course_metadata(prev_course, new_course)

    merged_warnings = _merge_reviewed_warnings(
        prev_doc.get("reviewed_warnings"), new_doc.get("reviewed_warnings")
    )
    if merged_warnings is not None:
        new_doc["reviewed_warnings"] = merged_warnings

    prev_weeks = prev_doc.get("weeks")
    new_weeks = new_doc.get("weeks")
    if isinstance(prev_weeks, list) and isinstance(new_weeks, list):
        _merge_weeks(prev_weeks, new_weeks)

    return json.dumps(new_doc, ensure_ascii=False)
