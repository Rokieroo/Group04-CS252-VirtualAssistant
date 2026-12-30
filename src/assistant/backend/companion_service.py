"""Companion Mina chat, crisis handling, roadmap proposals, and status endpoints."""

import logging
import re
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from inspect import signature
from typing import Any
from unicodedata import combining, normalize
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.companion import (
    DAILY_CHAT_LIMIT_MINUTES,
    AvailabilityWindow,
    Companion,
    CompanionAction,
    CompanionContext,
    CurrentSettings,
    NextSession,
    PendingTask,
    companion_mode,
    compute_daily_chat_minutes,
    compute_triggers,
    compute_unlocks,
    detect_action_language,
    format_action_confirmation_reply,
    girlfriend_access_state,
    girlfriend_mode_allowed,
    parse_companion_actions,
)
from app.companion.chat import (
    ProviderTimeout,
    ProviderUnavailable,
    resolve_reply_language,
)
from app.companion.mina import (
    SCOPE_REPLY,
    mina_greeting,
    mina_language,
    outside_mina_scope,
)
from app.llm import get_client
from app.planner import minutes
from app.safety import SAFE_REDACTION_MESSAGE, build_crisis_reply

from .companion_context import _live_context_snapshot
from .models import (
    NODE_TASK_ORDER,
    Availability,
    ChatMessage,
    Course,
    Roadmap,
    RoadmapNode,
    ScheduleEntry,
    Task,
    User,
)
from .planning_service import _to_study, progress_report
from .schemas import (
    ActionDiffOut,
    AddBusyBlockActionOut,
    AddBusyBlockActionPayload,
    AvailabilityWindowPayload,
    ChatOut,
    ChatRequest,
    CompanionActionOut,
    CompanionStatusOut,
    ReplanScheduleActionOut,
    ReplanScheduleActionPayload,
    SetAvailabilityActionOut,
    SetAvailabilityActionPayload,
    UpdatePreferencesActionOut,
    UpdatePreferencesActionPayload,
    UpdateProfileActionOut,
    UpdateProfileActionPayload,
)

logger = logging.getLogger(__name__)


def _daily_minutes_fn():
    facade = sys.modules.get("assistant.backend.services")
    return (
        getattr(facade, "companion_daily_minutes", companion_daily_minutes)
        if facade is not None
        else companion_daily_minutes
    )


def crisis_chat_reply(
    db: Session, user: User, now: datetime, mode: str, *, vietnamese: bool
) -> ChatOut:
    """Return local crisis support, persisting only within the chat history budget."""
    crisis_text = build_crisis_reply(vietnamese=vietnamese)
    # Crisis support is always delivered, but history writes must not bypass the
    # ordinary chat budget. Recent crisis turns are also treated as retries;
    # matching raw crisis text is intentionally never retained for deduplication.
    try:
        within_chat_budget = (
            _daily_minutes_fn()(db, user, now) < DAILY_CHAT_LIMIT_MINUTES
        )
        if within_chat_budget:
            recent_crisis_turn = db.scalar(
                select(ChatMessage.id)
                .where(
                    ChatMessage.user_id == user.id,
                    ChatMessage.mode == mode,
                    ChatMessage.role == "assistant",
                    ChatMessage.safety_flag == 1,
                    ChatMessage.created_at >= now - timedelta(minutes=2),
                )
                .limit(1)
            )
            if recent_crisis_turn is None:
                db.add(
                    ChatMessage(
                        user_id=user.id,
                        mode=mode,
                        role="user",
                        content=SAFE_REDACTION_MESSAGE,
                        safety_flag=1,
                        created_at=now,
                    )
                )
                db.add(
                    ChatMessage(
                        user_id=user.id,
                        mode=mode,
                        role="assistant",
                        content=crisis_text,
                        safety_flag=1,
                        created_at=now + timedelta(microseconds=1),
                    )
                )
                db.commit()
    except (SQLAlchemyError, TimeoutError, OSError, RuntimeError) as exc:
        try:
            db.rollback()
        except (SQLAlchemyError, TimeoutError, OSError, RuntimeError) as rollback_exc:
            logger.warning("Failed to roll back optional crisis history: %s", rollback_exc)
        logger.warning("Failed to persist optional crisis history: %s", exc)
    return ChatOut(
        reply=crisis_text,
        provider="offline",
        fallback_reason="crisis_intervention",
        safety_flag=True,
    )


_QUOTED_SPAN_RE = re.compile(
    r"```[\s\S]*?```|`[^`]*`|\"[^\"]*\"|“[^”]*”|(?:^|(?<!\w))['‘][^'‘’\n]*['’](?!\w)"
)
_ROADMAP_EN_PHRASE_RE = re.compile(
    r"\b(?:personalize|personalise|adjust|change|customize|customise|rebalance|update)\s+"
    r"(?:(?:my|the|this|our)\s+)?roadmap\b"
)
_ROADMAP_VI_PHRASE_RE = re.compile(
    r"\b(?:ca nhan hoa|dieu chinh|sua|thay doi|cap nhat)\s+(?:lai\s+)?lo trinh\b"
)
_ROADMAP_EN_NEGATION_RE = re.compile(
    r"\b(?:don't|dont|do not|didn't|didnt|did not|won't|wont|will not|"
    r"wouldn't|wouldnt|would not|can't|cant|cannot|can not|couldn't|couldnt|"
    r"shouldn't|shouldnt|should not|not|never|stop|avoid|cancel|without|"
    r"neither|nor|rather than|instead of)\b"
    r"|^\s*no(?:\s*,|\s+(?:need|thanks|thank you|way|longer|more)\b)"
)
_ROADMAP_VI_NEGATION_RE = re.compile(
    r"\b(?:khong|ko|dung|chua|chang|bo qua|ngung|tranh)\b"
)
_ROADMAP_META_QUESTION_RE = re.compile(
    r"\b(?:what (?:is|are|does|do|means?)|meaning of|definition of|"
    r"how (?:does|do)|why (?:does|did)|explain (?:what|how|the)|"
    r"describe (?:what|how|the)|tell me (?:what|about)|"
    r"talked about|mentioned|read about|if i|suppose i|whether (?:i|to)|"
    r"la gi|nghia la|co nghia|hoat dong (?:nhu )?the nao|the nao|lam sao|"
    r"giai thich|noi ve|nhac den|neu minh|gia su)\b"
)
_ROADMAP_REQUEST_CUE_RE = re.compile(
    r"\b(?:please|help(?:\s+me)?|can you|could you|would you|will you|"
    r"want to|need to|like to|let us|lets|let s|propose|suggest|recommend|"
    r"hay|giup(?:\s+(?:minh|em|anh|toi))?|cho\s+(?:minh|em|anh|toi)|"
    r"muon|can|nho|lam on|vui long|co the|de xuat|goi y|giup voi)\b"
)
_ROADMAP_IMPERATIVE_START_RE = re.compile(
    r"^(?:(?:hi|hey|ok|okay|mina|chao)\s*(?:mina)?\s*[,:]?\s*)?"
    r"(?:personalize|personalise|adjust|change|customize|customise|rebalance|update|"
    r"ca nhan hoa|dieu chinh|sua|thay doi|cap nhat)\b"
)
_ACTION_LABELS_VI = {
    "adjust_minutes": "Điều chỉnh thời lượng",
    "skip_known": "Đánh dấu đã biết",
    "add_foundation": "Thêm buổi nền tảng",
    "split_week": "Chia nhỏ tuần học",
    "reorder_within_week": "Sắp xếp lại trong tuần",
}


def _fold_text(text: str) -> str:
    decomposed = normalize("NFKD", (text or "").casefold().replace("đ", "d"))
    unaccented = "".join(ch for ch in decomposed if not combining(ch))
    return re.sub(r"[^a-z0-9]+", " ", unaccented).strip()


def _has_direct_roadmap_personalize_intent(message: str) -> bool:
    """Return True only for direct, non-negated, unquoted roadmap-personalization requests."""
    cleaned = _QUOTED_SPAN_RE.sub(" ", message or "").strip()
    if not cleaned:
        return False
    for sentence in re.split(r"[.!?;:\n]+", cleaned):
        sentence = sentence.strip()
        if not sentence:
            continue
        folded = _fold_text(sentence)
        if not folded:
            continue
        has_en_phrase = bool(_ROADMAP_EN_PHRASE_RE.search(folded))
        has_vi_phrase = bool(_ROADMAP_VI_PHRASE_RE.search(folded))
        if not (has_en_phrase or has_vi_phrase):
            continue
        norm_en = sentence.casefold().replace("’", "'")
        if _ROADMAP_EN_NEGATION_RE.search(norm_en):
            continue
        # Strip trailing polite Vietnamese question particles ("... được không ạ?") before negation check.
        folded_for_vi_neg = re.sub(
            r"\b(?:duoc|dc)?\s*khong(?:\s+(?:a|nhi|nhe|vay|the))?\s*$",
            "",
            folded,
        ).strip()
        if _ROADMAP_VI_NEGATION_RE.search(folded_for_vi_neg):
            continue
        if _ROADMAP_META_QUESTION_RE.search(folded):
            continue
        if _ROADMAP_REQUEST_CUE_RE.search(folded) or _ROADMAP_IMPERATIVE_START_RE.search(folded):
            return True
    return False


def _resolve_proposal_course(
    db: Session, user: User, data: ChatRequest
) -> tuple[Course | None, list[Course]]:
    """Resolve the learner's target course or return all owned courses if ambiguous."""
    owned_courses = list(
        db.scalars(
            select(Course)
            .where(Course.owner_id == user.id)
            .order_by(Course.created_at.desc(), Course.id.asc())
        ).all()
    )
    if not owned_courses:
        return None, []

    by_id = {c.id: c for c in owned_courses}
    explicit_id = data.course_id
    if not explicit_id and isinstance(data.context_snapshot, dict):
        snap_id = data.context_snapshot.get("course_id")
        if isinstance(snap_id, str) and snap_id.strip():
            explicit_id = snap_id.strip()

    if explicit_id and explicit_id in by_id:
        return by_id[explicit_id], owned_courses

    if len(owned_courses) == 1:
        return owned_courses[0], owned_courses

    msg_lower = (data.message or "").casefold()
    id_matches = [
        c
        for c in owned_courses
        if c.id and re.search(rf"(?<!\w){re.escape(c.id.casefold())}(?!\w)", msg_lower)
    ]
    if len(id_matches) == 1:
        return id_matches[0], owned_courses

    msg_folded = _fold_text(data.message or "")
    title_matches: list[tuple[Course, str]] = []
    for c in owned_courses:
        title_folded = _fold_text(c.title)
        if len(title_folded) >= 2 and re.search(
            rf"(?<!\w){re.escape(title_folded)}(?!\w)", msg_folded
        ):
            title_matches.append((c, title_folded))

    if len(title_matches) > 1:
        specific = [
            (c, title_folded)
            for c, title_folded in title_matches
            if not any(
                title_folded != other_title and title_folded in other_title
                for _, other_title in title_matches
            )
        ]
        if specific:
            title_matches = specific

    if len(title_matches) == 1:
        return title_matches[0][0], owned_courses

    return None, owned_courses


def _proposal_reply_language(
    message: str, user: User, course: Course | None = None
) -> str:
    """Choose Vietnamese or English for roadmap proposal formatting."""
    chosen = getattr(user, "language", None)
    if chosen in ("vi", "en"):
        return chosen
    if mina_language(message) == "vi":
        return "vi"
    folded = _fold_text(message)
    if _ROADMAP_VI_PHRASE_RE.search(folded) or re.search(
        r"\b(?:lo trinh|khoa hoc|mon hoc|giua ky|cuoi ky|on thi|giup minh)\b",
        folded,
    ):
        return "vi"
    msg_lower = (message or "").casefold()
    if _ROADMAP_EN_PHRASE_RE.search(folded) or re.search(
        r"\b(?:roadmap|course|midterm|final|exam|please|adjust|personalize)\b",
        msg_lower,
    ):
        return "en"
    if user.account_level == "k12" or (course is not None and course.language == "vi"):
        return "vi"
    return "en"


def _localize_proposal_summary(
    raw_summary: str, course_title: str, change_count: int, lang: str
) -> str:
    summary = (raw_summary or "").strip()
    if lang != "vi":
        return summary or (
            f"Prepared {change_count} personalized adjustment(s) for {course_title}."
        )
    match = re.match(
        r"^Prepared\s+(\d+)\s+personalized adjustment\(s\)\s+for\s+(.+?)\s*(?:\(([^)]+)\))?\.?$",
        summary,
    )
    if match:
        count_str = match.group(1)
        meta = match.group(3)
        if meta:
            meta = (
                meta.replace("basic level", "trình độ cơ bản")
                .replace("intermediate level", "trình độ trung cấp")
                .replace("advanced level", "trình độ nâng cao")
                .replace("h/week", " giờ/tuần")
            )
            return (
                f"Đã chuẩn bị {count_str} điều chỉnh lộ trình cá nhân hóa cho "
                f"khóa học {course_title} ({meta})."
            )
        return (
            f"Đã chuẩn bị {count_str} điều chỉnh lộ trình cá nhân hóa cho "
            f"khóa học {course_title}."
        )
    summary_without_title = summary.replace(course_title, "").strip()
    if summary and summary_without_title and mina_language(summary_without_title) == "vi":
        return summary
    if summary:
        return (
            f"Đã chuẩn bị {change_count} điều chỉnh lộ trình cá nhân hóa cho "
            f"khóa học {course_title}: {summary}"
        )
    return (
        f"Đã chuẩn bị {change_count} điều chỉnh lộ trình cá nhân hóa cho "
        f"khóa học {course_title}."
    )


def _format_change_value(value: Any) -> str:
    if isinstance(value, dict):
        return ", ".join(f"{k}={v}" for k, v in value.items())
    return str(value)


def _format_roadmap_proposal_reply(
    db: Session, course: Course, proposal: dict[str, Any], lang: str
) -> str:
    proposal_id = str(proposal.get("proposal_id") or "")
    changes = list(proposal.get("changes") or [])
    node_ids = [str(c.get("node_id") or "") for c in changes if c.get("node_id")]
    node_titles: dict[str, str] = {}
    if node_ids:
        for node in db.scalars(
            select(RoadmapNode).where(RoadmapNode.id.in_(node_ids))
        ):
            node_titles[node.id] = node.title

    summary_text = _localize_proposal_summary(
        str(proposal.get("summary") or ""),
        course.title,
        len(changes),
        lang,
    )
    change_lines: list[str] = []
    for idx, change in enumerate(changes):
        node_id = str(change.get("node_id") or "")
        node_title = node_titles.get(node_id)
        node_label = f"{node_title} (`{node_id}`)" if node_title else f"`{node_id}`"
        action = str(change.get("action") or "")
        from_val = change.get("from_value")
        to_val = change.get("to_value")
        value_text = (
            _format_change_value(to_val)
            if from_val is None
            else f"{_format_change_value(from_val)} -> {_format_change_value(to_val)}"
        )
        reason = str(change.get("reason") or "").strip()
        if lang == "vi":
            action_label = _ACTION_LABELS_VI.get(action, action)
            change_lines.append(
                f"[{idx}] {action_label} (`{action}`) cho {node_label}: {value_text} — {reason}"
            )
        else:
            change_lines.append(
                f"[{idx}] `{action}` on {node_label}: {value_text} — {reason}"
            )

    details = "\n".join(change_lines)
    if lang == "vi":
        return (
            f"Đề xuất lộ trình `{proposal_id}` cho khóa học {course.title} (`{course.id}`) "
            f"đã sẵn sàng: {summary_text}\n"
            f"{details}\n"
            f"Hãy xem lại từng thay đổi theo chỉ số ở trên và xác nhận qua `roadmap:accept` "
            f"(khóa học `{course.id}`, mã đề xuất `{proposal_id}`) trước khi lưu."
        )
    return (
        f"Roadmap proposal `{proposal_id}` for {course.title} (`{course.id}`) "
        f"ready: {summary_text}\n"
        f"{details}\n"
        f"Review the indexed changes above and confirm via `roadmap:accept` "
        f"(course `{course.id}`, proposal `{proposal_id}`) before saving."
    )


def _current_user_settings(db: Session, user: User) -> CurrentSettings:
    availability_rows = db.scalars(
        select(Availability)
        .where(Availability.user_id == user.id)
        .order_by(Availability.starts_at)
    ).all()
    return CurrentSettings(
        language=user.language,
        personality=user.personality,
        weekly_reminder=bool(user.weekly_reminder),
        guide_enabled=bool(user.guide_enabled),
        weekly_hours=user.weekly_hours,
        max_daily_minutes=user.max_daily_minutes,
        account_level=user.account_level,
        availability=tuple(
            AvailabilityWindow(starts_at=row.starts_at, ends_at=row.ends_at)
            for row in availability_rows
        ),
    )


def _user_zone(timezone_name: str | None) -> ZoneInfo | type[UTC]:
    if not timezone_name:
        return UTC
    try:
        return ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        return UTC


def learner_today(user: User, now: datetime) -> date:
    """The learner's own calendar date, which every 18+ check must share (#642)."""
    return now.astimezone(_user_zone(user.timezone)).date()


def _serialize_companion_actions(
    actions: tuple[CompanionAction, ...],
) -> list[CompanionActionOut]:
    serialized: list[CompanionActionOut] = []
    for action in actions:
        changes = [
            ActionDiffOut(label=diff.label, before=diff.before, after=diff.after)
            for diff in action.changes
        ]
        if action.kind == "update_preferences":
            serialized.append(
                UpdatePreferencesActionOut(
                    title=action.title,
                    changes=changes,
                    payload=UpdatePreferencesActionPayload(**action.payload),
                )
            )
        elif action.kind == "update_profile":
            serialized.append(
                UpdateProfileActionOut(
                    title=action.title,
                    changes=changes,
                    payload=UpdateProfileActionPayload(**action.payload),
                )
            )
        elif action.kind == "add_busy_block":
            serialized.append(
                AddBusyBlockActionOut(
                    title=action.title,
                    changes=changes,
                    payload=AddBusyBlockActionPayload(**action.payload),
                )
            )
        elif action.kind == "set_availability":
            serialized.append(
                SetAvailabilityActionOut(
                    title=action.title,
                    changes=changes,
                    payload=SetAvailabilityActionPayload(
                        windows=[
                            AvailabilityWindowPayload(**w)
                            for w in action.payload["windows"]
                        ],
                        keep_sessions=bool(action.payload.get("keep_sessions", False)),
                    ),
                )
            )
        elif action.kind == "replan_schedule":
            serialized.append(
                ReplanScheduleActionOut(
                    title=action.title,
                    changes=changes,
                    payload=ReplanScheduleActionPayload(**action.payload),
                )
            )
        else:
            raise ValueError(f"Unknown companion action kind: {action.kind}")
    return serialized


def companion_reply(
    db: Session,
    user: User,
    data: ChatRequest,
    companion: Companion,
    now: datetime,
    mode: str,
    now_fn: Callable[[], datetime] | None = None,
) -> ChatOut:
    """One chat turn: gather read-only facts, handle deterministic turns, else ask the companion."""
    user_zone = _user_zone(user.timezone)
    local_now = now.astimezone(user_zone)
    local_date = local_now.date()
    report = progress_report(
        db, user, local_date - timedelta(days=local_date.weekday())
    )
    tasks = db.scalars(
        _to_study(user.id).order_by(Task.priority, Task.due_at, Task.id).limit(5)
    ).all()
    next_entry = db.scalar(
        select(ScheduleEntry)
        .where(
            ScheduleEntry.user_id == user.id,
            ScheduleEntry.status == "planned",
            ScheduleEntry.ends_at > now,
        )
        .order_by(ScheduleEntry.starts_at)
        .limit(1)
    )
    history = db.scalars(
        select(ChatMessage)
        .where(ChatMessage.user_id == user.id, ChatMessage.mode == mode)
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(10)
    ).all()
    history_pairs = [(row.role, row.content) for row in reversed(history)]

    reply_text: str | None = None
    reply_provider = "offline"
    reply_fallback_reason: str | None = None
    proposed_actions: list[CompanionActionOut] = []
    handled_by_action = False
    blocked_by_girlfriend_guard = False

    if mode == "girlfriend":
        lang = resolve_reply_language(data.message or "", user.account_level, user.language)
        if outside_mina_scope(data.message or "", history_pairs):
            reply_text = SCOPE_REPLY[lang]
            reply_fallback_reason = "mina_scope"
            blocked_by_girlfriend_guard = True
        else:
            greeting = mina_greeting(data.message or "", lang)
            if greeting is not None:
                reply_text = greeting
                reply_fallback_reason = "mina_greeting"
                blocked_by_girlfriend_guard = True

    if not blocked_by_girlfriend_guard:
        current_settings = _current_user_settings(db, user)
        parsed = parse_companion_actions(
            data.message or "",
            current_settings,
            local_now,
            user.timezone,
        )
        if parsed.actions:
            action_lang = detect_action_language(data.message or "", current_settings)
            reply_text = format_action_confirmation_reply(parsed.actions, action_lang)
            extra_notes = [n for n in (parsed.settings_redirect, parsed.clarification) if n]
            if extra_notes:
                reply_text = "\n\n".join([reply_text, *extra_notes])
            proposed_actions = _serialize_companion_actions(parsed.actions)
            handled_by_action = True
        elif parsed.settings_redirect:
            reply_text = parsed.settings_redirect
            handled_by_action = True
        elif parsed.clarification:
            reply_text = parsed.clarification
            handled_by_action = True

    if reply_text is None:
        snapshot = _live_context_snapshot(
            db, user, data.course_id, data.context_snapshot, now
        )
        context = CompanionContext(
            name=user.name,
            timezone=user.timezone,
            mood=data.mood,
            mode=mode,
            personality=user.personality,
            weekly_progress=report.model_dump(mode="json"),
            pending_tasks=[
                PendingTask(
                    task.title, task.due_at, task.duration_minutes - task.completed_minutes
                )
                for task in tasks
            ],
            next_session=NextSession(
                db.get(Task, next_entry.task_id).title, next_entry.starts_at
            )
            if next_entry
            else None,
            history=history_pairs,
            account_level=user.account_level,
            context_snapshot=snapshot,
            language=user.language,
        )
        # Release the read transaction before live LLM calls (#704).
        db.rollback()
        try:
            reply = companion.reply(context, data.message, require_live=data.require_live)
        except ProviderTimeout as exc:
            raise HTTPException(
                504, "The chat model took too long. Please try sending your message again."
            ) from exc
        except ProviderUnavailable as exc:
            raise HTTPException(
                503,
                "Pathly could not reach the chat model. Your message was not sent. Please try again.",
            ) from exc
        reply_text = reply.text
        reply_provider = reply.provider
        reply_fallback_reason = reply.fallback_reason
    if (
        not handled_by_action
        and mode != "girlfriend"
        and _has_direct_roadmap_personalize_intent(data.message or "")
    ):
        target_course, owned_courses = _resolve_proposal_course(db, user, data)
        if target_course is None:
            if len(owned_courses) > 1:
                lang = _proposal_reply_language(data.message, user, None)
                course_list = ", ".join(f"{c.title} (`{c.id}`)" for c in owned_courses)
                choose_note = (
                    f"B\u1ea1n c\u00f3 nhi\u1ec1u kh\u00f3a h\u1ecdc ({course_list}). "
                    "Vui l\u00f2ng nh\u1eafc l\u1ea1i y\u00eau c\u1ea7u ch\u1ec9nh s\u1eeda l\u1ed9 tr\u00ecnh \u0111\u1ea7y \u0111\u1ee7 v\u00e0 ghi r\u00f5 t\u00ean kh\u00f3a h\u1ecdc; "
                    "m\u00ecnh s\u1ebd t\u1ea1o \u0111\u1ec1 xu\u1ea5t \u0111\u1ec3 b\u1ea1n xem x\u00e9t."
                    if lang == "vi"
                    else f"You have multiple courses ({course_list}). "
                    "Which course would you like to update? "
                    "Please repeat your full roadmap request and include the course name, "
                    "so I can prepare a proposal for you to review."
                )
                reply_text = f"{reply_text}\n\n{choose_note}"
        else:
            tool = globals().get("propose_roadmap_change_tool")
            if tool is None:
                from .personalize_repository import propose_roadmap_change_tool as tool

            params = signature(tool).parameters
            # The clock lets the proposal quota be judged at admission, after its lock.
            kwargs = {
                key: value for key, value in (("now", now), ("now_fn", now_fn)) if key in params
            }
            proposal = tool(
                db, user, target_course.id, data.message, get_client(), **kwargs
            )
            if proposal and proposal.get("rate_limited"):
                lang = _proposal_reply_language(data.message, user, target_course)
                wait_seconds = int(proposal.get("retry_after") or 60)
                limit_note = (
                    f"Mình tạm thời chưa thể tạo đề xuất điều chỉnh lộ trình mới vì bạn đã chạm giới hạn tần suất. Vui lòng thử lại sau khoảng {wait_seconds} giây."
                    if lang == "vi"
                    else f"I couldn't generate a new roadmap proposal right now because your proposal rate limit was reached. Please try again in about {wait_seconds} seconds."
                )
                reply_text = f"{reply_text}\n\n{limit_note}"
            elif proposal and proposal.get("changes"):
                lang = _proposal_reply_language(data.message, user, target_course)
                proposal_note = _format_roadmap_proposal_reply(
                    db, target_course, proposal, lang
                )
                reply_text = f"{reply_text}\n\n{proposal_note}"
    db.add(
        ChatMessage(user_id=user.id, mode=mode, role="user", content=data.message, created_at=now)
    )
    db.add(
        ChatMessage(
            user_id=user.id,
            mode=mode,
            role="assistant",
            content=reply_text,
            created_at=now + timedelta(microseconds=1),
        )
    )
    db.commit()
    return ChatOut(
        reply=reply_text,
        provider=reply_provider,
        fallback_reason=reply_fallback_reason,
        actions=proposed_actions,
    )


def companion_daily_minutes(db: Session, user: User, now: datetime) -> float:
    """Compute active companion chat minutes for the user's current local day."""
    zone = _user_zone(user.timezone)
    local_date = now.astimezone(zone).date()
    day_start_utc = datetime.combine(local_date, time.min, zone).astimezone(UTC)
    day_end_utc = datetime.combine(local_date + timedelta(days=1), time.min, zone).astimezone(UTC)
    timestamps = list(
        db.scalars(
            select(ChatMessage.created_at)
            .where(
                ChatMessage.user_id == user.id,
                ChatMessage.role == "user",
                ChatMessage.safety_flag == 0,
                ChatMessage.created_at >= day_start_utc,
                ChatMessage.created_at < day_end_utc,
            )
            .order_by(ChatMessage.created_at.asc())
        ).all()
    )
    return compute_daily_chat_minutes(timestamps)


def companion_status(
    db: Session, user: User, now: datetime, girlfriend_enabled: bool
) -> CompanionStatusOut:
    """Return Mina's current mode, daily wellbeing cap, study triggers, and scene unlocks."""
    zone = _user_zone(user.timezone)
    local_date = now.astimezone(zone).date()
    day_start_utc = datetime.combine(local_date, time.min, zone).astimezone(UTC)
    day_end_utc = datetime.combine(local_date + timedelta(days=1), time.min, zone).astimezone(UTC)

    mode = companion_mode(user, local_date, girlfriend_enabled)
    access = girlfriend_access_state(user, local_date, girlfriend_enabled)
    daily_minutes_used = companion_daily_minutes(db, user, now)

    today_entries = list(
        db.scalars(
            select(ScheduleEntry).where(
                ScheduleEntry.user_id == user.id,
                ScheduleEntry.starts_at >= day_start_utc,
                ScheduleEntry.starts_at < day_end_utc,
            )
        ).all()
    )
    planned_today = sum(
        minutes(entry.starts_at, entry.ends_at)
        for entry in today_entries
        if entry.status != "missed"
    )
    completed_today = sum(
        entry.actual_minutes
        for entry in today_entries
        if entry.status == "completed"
    )
    daily_goal_met = (
        planned_today > 0 and completed_today >= planned_today
    ) or completed_today >= 60

    lookback_start = day_start_utc - timedelta(days=60)
    completed_starts = list(
        db.scalars(
            select(ScheduleEntry.starts_at).where(
                ScheduleEntry.user_id == user.id,
                ScheduleEntry.status == "completed",
                ScheduleEntry.starts_at >= lookback_start,
                ScheduleEntry.starts_at < day_end_utc,
            )
        ).all()
    )
    completed_dates = {ts.astimezone(zone).date() for ts in completed_starts}
    streak_days = 0
    cursor = (
        local_date
        if local_date in completed_dates
        else (local_date - timedelta(days=1))
        if (local_date - timedelta(days=1)) in completed_dates
        else None
    )
    while cursor is not None and cursor in completed_dates:
        streak_days += 1
        cursor -= timedelta(days=1)

    missed_sessions_7d = (
        db.scalar(
            select(func.count(ScheduleEntry.id)).where(
                ScheduleEntry.user_id == user.id,
                ScheduleEntry.status == "missed",
                ScheduleEntry.starts_at >= day_start_utc - timedelta(days=7),
                ScheduleEntry.starts_at < day_end_utc,
            )
        )
        or 0
    )

    latest_roadmaps: dict[str, str] = {}
    for roadmap in db.scalars(
        select(Roadmap)
        .where(Roadmap.user_id == user.id)
        .order_by(Roadmap.created_at.desc())
    ):
        latest_roadmaps.setdefault(roadmap.course_id, roadmap.id)
    roadmap_ids = list(latest_roadmaps.values())

    done_nodes = 0
    done_milestones = 0
    recent_milestone_title: str | None = None
    if roadmap_ids:
        nodes = list(
            db.scalars(
                select(RoadmapNode)
                .where(RoadmapNode.roadmap_id.in_(roadmap_ids))
                .order_by(RoadmapNode.week.asc().nulls_last(), RoadmapNode.id.asc())
            ).all()
        )
        node_ids = [node.id for node in nodes]
        tasks_by_node = (
            {
                task.roadmap_node_id: task
                for task in db.scalars(
                    select(Task)
                    .where(
                        Task.assignee_id == user.id,
                        Task.roadmap_node_id.in_(node_ids),
                    )
                    .order_by(*NODE_TASK_ORDER)
                )
                if task.roadmap_node_id
            }
            if node_ids
            else {}
        )
        for node in nodes:
            task = tasks_by_node.get(node.id)
            # Scenes are earned by study: a passed stage check, a placement question answered
            # right or a finished session. Ticking "Known" yourself earns none (#578).
            if not (
                node.status == "verified_passed"
                or node.known == "tested"
                or (task is not None and task.status == "completed")
            ):
                continue
            if node.type == "milestone":
                done_milestones += 1
                recent_milestone_title = node.title
            else:
                done_nodes += 1

    # The app's language: the learner's choice in Settings, else Vietnamese for K-12.
    language = user.language or ("vi" if user.account_level == "k12" else "en")
    triggers = compute_triggers(
        done_nodes_recent=done_nodes,
        recent_milestone_title=recent_milestone_title,
        streak_days=streak_days,
        missed_sessions_7d=missed_sessions_7d,
        daily_goal_met=daily_goal_met,
        language=language,
    )
    unlocks = compute_unlocks(done_nodes, done_milestones, mode, language)
    return CompanionStatusOut(
        mode=mode,
        personality=user.personality,
        girlfriend_access=access,
        girlfriend_mode_allowed=bool(
            girlfriend_enabled and girlfriend_mode_allowed(user, local_date)
        ),
        daily_minutes_used=daily_minutes_used,
        daily_limit_minutes=DAILY_CHAT_LIMIT_MINUTES,
        daily_limit_reached=daily_minutes_used >= DAILY_CHAT_LIMIT_MINUTES,
        daily_goal_met=daily_goal_met,
        streak_days=streak_days,
        triggers=triggers,
        unlocks=unlocks,
    )
