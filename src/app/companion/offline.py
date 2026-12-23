"""Deterministic offline intent classification and bilingual reply rendering for Mina.

Pure domain logic: routes learner messages to a focused offline template (concept Q&A pointer,
thanks, goodbye, or weekly progress summary) without requiring a live chat provider.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal
from zoneinfo import ZoneInfo

from app.companion.mina import MinaLanguage, fold_text

if TYPE_CHECKING:
    from app.companion.chat import CompanionContext, NextSession

OfflineIntent = Literal["progress", "concept", "thanks", "bye"]

# Offline mood lines; their keys are the moods a context may carry.
MOOD_NOTES: dict[str, str] = {
    "neutral": "",
    "happy": "Glad to hear you are in good spirits. ",
    "stressed": "It sounds like you are under pressure. Take a short break and pick one small step. ",
    "tired": "If you are tired, take a rest before continuing. ",
}
MOOD_NOTES_VI: dict[str, str] = {
    "neutral": "",
    "happy": "Rất vui khi thấy bạn đang có tinh thần tốt. ",
    "stressed": "Nghe có vẻ bạn đang hơi áp lực. Nghỉ ngắn một chút rồi chọn một bước nhỏ thôi nhé. ",
    "tired": "Nếu bạn đang mệt thì nhớ nghỉ ngơi trước khi học tiếp nhé. ",
}
_MOOD_BY_LANG: dict[MinaLanguage, dict[str, str]] = {
    "en": MOOD_NOTES,
    "vi": MOOD_NOTES_VI,
}

# Matched against accent-folded text so both accented ("Giải thích BFS", "Cảm ơn") and
# unaccented ("Giai thich BFS", "Cam on") Vietnamese route identically (#12 of 14/12 report).
# Ordered by priority: progress cues win over definition cues ("what is my schedule?").
# Narrow on purpose: "điểm cực trị là gì", "z-score", or "lịch sử" remain concept questions.
_OFFLINE_PROGRESS = re.compile(
    r"\b(?:progress|schedule|today|tomorrow|deadline|due|my score|test score|study next|"
    r"study plan|tien do|lich hoc|thoi khoa bieu|hom nay|ngay mai|han nop|diem bai|"
    r"diem kiem tra|diem test|diem cua minh|hoc gi|hoc phan nao|ke hoach hoc)\b"
)
# Definition questions only: "why am I so slow?" is not a topic question.
_OFFLINE_CONCEPT = re.compile(
    r"\b(?:what (?:is|are|does|s)|explain|define|definition|how does|difference between|"
    r"la gi|giai thich|dinh nghia|nghia la gi|khac nhau)\b"
)
_OFFLINE_THANKS = re.compile(r"\b(?:thanks?|thank you|thx|tks|cam on)\b")
_OFFLINE_BYE = re.compile(r"\b(?:bye|goodbye|see you|good night|tam biet|chuc ngu ngon)\b")

_INTENT_RULES: tuple[tuple[OfflineIntent, re.Pattern[str]], ...] = (
    ("progress", _OFFLINE_PROGRESS),
    ("concept", _OFFLINE_CONCEPT),
    ("thanks", _OFFLINE_THANKS),
    ("bye", _OFFLINE_BYE),
)

OFFLINE_SHORT_REPLIES: dict[Literal["concept", "thanks", "bye"], dict[MinaLanguage, str]] = {
    "concept": {
        "en": "[Offline mode] I can't explain topics without the AI model, {name}. "
        "Ask it in your course's Q&A: it answers from your own syllabus and materials, "
        "with the page it comes from.",
        "vi": "[Chế độ offline] Khi không có AI, mình chưa giải thích được kiến thức, {name} ơi. "
        "Bạn hỏi trong mục Hỏi đáp của khóa học nhé: câu trả lời lấy từ đề cương và tài "
        "liệu của bạn, kèm số trang.",
    },
    "thanks": {
        "en": "[Offline mode] You're welcome, {name}! {next_step}",
        "vi": "[Chế độ offline] Không có gì đâu {name}! {next_step}",
    },
    "bye": {
        "en": "[Offline mode] See you, {name}. {next_step}",
        "vi": "[Chế độ offline] Hẹn gặp lại {name} nhé. {next_step}",
    },
}

_OPENINGS: dict[MinaLanguage, dict[str, str]] = {
    "en": {
        "warm": "I'm here to support you, {name}.",
        "direct": "{name}, let's review your progress.",
        "playful": "One small step at a time, {name} — let's get started!",
    },
    "vi": {
        "warm": "Mình ở đây đồng hành cùng bạn, {name}.",
        "direct": "{name}, cùng xem nhanh tiến độ của bạn nhé.",
        "playful": "Từng bước nhỏ thôi {name} ơi — bắt đầu nào!",
    },
}

_NO_SESSION_FALLBACK: dict[MinaLanguage, str] = {
    "en": "Add your available hours to preview a study plan that fits your schedule.",
    "vi": "Hãy thêm giờ rảnh để xem lịch học gợi ý phù hợp với bạn.",
}

_SUMMARY_TEMPLATE: dict[MinaLanguage, str] = {
    "en": (
        "[Offline mode] {opening} {mood}This week you completed "
        "{completed_minutes} minutes and {completed_tasks}/{total_tasks} due tasks."
        "{score_note} {next_step} Any schedule changes require your confirmation to save."
    ),
    "vi": (
        "[Chế độ offline] {opening} {mood}Tuần này bạn đã học "
        "{completed_minutes} phút và hoàn thành {completed_tasks}/{total_tasks} nhiệm vụ đến hạn."
        "{score_note} {next_step} Mọi thay đổi lịch học cần bạn xác nhận trước khi lưu."
    ),
}


def classify_offline_intent(message: str) -> OfflineIntent:
    """Classify a message as ``concept``, ``thanks``, ``bye``, or ``progress`` (default)."""
    folded = fold_text(message)
    for intent, pattern in _INTENT_RULES:
        if pattern.search(folded):
            return intent
    return "progress"


def _format_next_session(
    session: NextSession | None,
    timezone: str,
    language: MinaLanguage,
    *,
    fallback_when_empty: bool = False,
) -> str:
    if session is None:
        return _NO_SESSION_FALLBACK[language] if fallback_when_empty else ""
    when = f"{session.starts_at.astimezone(ZoneInfo(timezone)):%H:%M %d/%m}"
    if language == "vi":
        return f"Buổi học tiếp theo: {session.title}, lúc {when}."
    return f"Next session: {session.title}, at {when}."


def _progress_note(snapshot: dict | None, language: MinaLanguage) -> str:
    """Live course progress and today's sessions for the offline reply (leading space)."""
    if not snapshot:
        return ""
    parts: list[str] = []
    score = snapshot.get("last_test_score_pct")
    insight_vi = snapshot.get("insight_message_vi")
    if language == "vi":
        if insight_vi:
            parts.append(str(insight_vi))
        if score is not None and (not insight_vi or f"{score}%" not in str(insight_vi)):
            parts.append(f"Điểm bài test gần nhất: {score}%.")
    else:
        total = snapshot.get("total_stages")
        if total:
            stage = str(snapshot.get("active_stage_title") or "").strip().rstrip(".")
            parts.append(
                f"Course progress: {snapshot.get('verified_passed_count', 0)}/{total} stages "
                f"passed by test, now on Week {snapshot.get('current_week', 1)}"
                + (f" ({stage})." if stage else ".")
            )
        if score is not None:
            parts.append(f"Latest test score: {score}%.")
    today = snapshot.get("today") or []
    if today:
        done = " (đã xong)" if language == "vi" else " (done)"
        word = "lúc" if language == "vi" else "at"
        items = ", ".join(
            f" {word} ".join(str(part) for part in named)
            + (done if item.get("status") == "completed" else "")
            for item in today[:3]
            if (named := [part for part in (item.get("title"), item.get("local_time")) if part])
        )
        if items:
            parts.append(f"Hôm nay: {items}." if language == "vi" else f"Today: {items}.")
    return (" " + " ".join(parts)) if parts else ""


def render_offline_reply(
    context: CompanionContext,
    language: MinaLanguage = "en",
    message: str = "",
) -> str:
    """Render an offline reply tailored to the learner's intent, language, and progress."""
    intent = classify_offline_intent(message)
    if intent != "progress":
        next_step = _format_next_session(context.next_session, context.timezone, language)
        return OFFLINE_SHORT_REPLIES[intent][language].format(
            name=context.name, next_step=next_step
        ).strip()

    progress = context.weekly_progress
    return _SUMMARY_TEMPLATE[language].format(
        opening=_OPENINGS[language][context.personality].format(name=context.name),
        mood=_MOOD_BY_LANG[language][context.mood],
        completed_minutes=progress["completed_minutes"],
        completed_tasks=progress["completed_tasks"],
        total_tasks=progress["total_tasks"],
        score_note=_progress_note(context.context_snapshot, language),
        next_step=_format_next_session(
            context.next_session, context.timezone, language, fallback_when_empty=True
        ),
    )
