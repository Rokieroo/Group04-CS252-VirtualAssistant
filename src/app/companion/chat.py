"""Grounded, read-only companion reply with an explicit offline fallback (UC-07/08).

Knows nothing about HTTP routes or the database: callers hand in a CompanionContext
and persist the CompanionReply themselves.
"""

import json
import logging
import re
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field, replace
from datetime import datetime
from time import monotonic
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from app.companion.mina import (
    GUARD_REPLIES,
    LANGUAGE_REPLY,
    SCOPE_REPLY,
    MinaLanguage,
    companion_safety_violation,
    matches_mina_language,
    mina_greeting,
    mina_language,
    mina_reply_violation,
    outside_mina_scope,
)
from app.companion.persona import COMMON_PROMPT, MODES, PERSONALITIES, SYSTEM_PROMPT
from app.llm.base import LLMResult
from app.llm.usage import record_usage

logger = logging.getLogger(__name__)

MAX_REPLY_CHARS = 12000
_RETRYABLE_CHAT_STATUS = {502, 503, 504}
_ENGLISH_HINT_WORD = re.compile(
    r"\b(?:i|you|your|we|our|my|me|it|is|are|am|the|this|that|there|what|how|why|when|"
    r"hey|hi|hello|good|morning|afternoon|evening|night|yes|yep|yeah|okay|ok|thanks|thank|"
    r"please|help|explain|describe|tell|show|learn|study|schedule|test|score|recursion|"
    r"algorithm|math|tired|stressed|happy|fine|great|bad|sad|today|tomorrow|sorry|bye|goodbye)\b"
)
# Offline mood lines; their keys are the moods a context may carry.
MOOD_NOTES = {
    "neutral": "",
    "happy": "Glad to hear you are in good spirits. ",
    "stressed": "It sounds like you are under pressure. Take a short break and pick one small step. ",
    "tired": "If you are tired, take a rest before continuing. ",
}
MOOD_NOTES_VI = {
    "neutral": "",
    "happy": "Rất vui khi thấy bạn đang có tinh thần tốt. ",
    "stressed": "Nghe có vẻ bạn đang hơi áp lực. Nghỉ ngắn một chút rồi chọn một bước nhỏ thôi nhé. ",
    "tired": "Nếu bạn đang mệt thì nhớ nghỉ ngơi trước khi học tiếp nhé. ",
}


# What the offline reply answers (#12 of the 14/12 test report): the progress summary
# used to be the reply to every message. Progress words win over the others, so
# "what is my schedule?" still gets the summary.
# Narrow on purpose: "điểm cực trị là gì", "z-score" or "lịch sử" are topic questions.
_OFFLINE_PROGRESS = re.compile(
    r"\b(?:progress|schedule|today|tomorrow|deadline|due|my score|test score|study next|"
    r"study plan|tiến độ|lịch học|thời khóa biểu|hôm nay|ngày mai|hạn nộp|điểm bài|"
    r"điểm kiểm tra|điểm test|điểm của mình|học gì|học phần nào|kế hoạch học)\b"
)
# Definition questions only: "why am I so slow?" is not a question about a topic.
_OFFLINE_CONCEPT = re.compile(
    r"\b(?:what (?:is|are|does)|explain|define|definition|how does|difference between|"
    r"là gì|giải thích|định nghĩa|nghĩa là gì|khác nhau)\b"
)
_OFFLINE_THANKS = re.compile(r"\b(?:thanks?|thank you|thx|tks|cảm ơn|cám ơn)\b")
_OFFLINE_BYE = re.compile(r"\b(?:bye|goodbye|see you|good night|tạm biệt|chúc ngủ ngon)\b")


def _offline_intent(message: str) -> str:
    """``concept``, ``thanks``, ``bye`` or ``progress`` (the summary, the default)."""
    text = " ".join((message or "").casefold().split())
    if _OFFLINE_PROGRESS.search(text):
        return "progress"
    for intent, pattern in (
        ("concept", _OFFLINE_CONCEPT),
        ("thanks", _OFFLINE_THANKS),
        ("bye", _OFFLINE_BYE),
    ):
        if pattern.search(text):
            return intent
    return "progress"


OFFLINE_SHORT_REPLIES = {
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


def _reply_language(message: str, account_level: str) -> MinaLanguage:
    """Match user language, defaulting to Vietnamese for K-12 unless clearly English."""
    detected = mina_language(message)
    if detected == "vi":
        return "vi"
    if account_level == "k12" and not _ENGLISH_HINT_WORD.search((message or "").casefold()):
        return "vi"
    return "en"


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
            stage = snapshot.get("active_stage_title")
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
            f"{item['title']} {word} {item['local_time']}"
            + (done if item.get("status") == "completed" else "")
            for item in today[:3]
        )
        parts.append(f"Hôm nay: {items}." if language == "vi" else f"Today: {items}.")
    return (" " + " ".join(parts)) if parts else ""


@dataclass(frozen=True)
class PendingTask:
    title: str
    due_at: datetime
    remaining_minutes: int


@dataclass(frozen=True)
class NextSession:
    title: str
    starts_at: datetime


@dataclass(frozen=True)
class CompanionContext:
    """The only facts the companion may use. Every string in it is untrusted data."""

    name: str
    timezone: str
    mood: str
    mode: str
    personality: str
    weekly_progress: dict  # JSON-ready weekly report
    pending_tasks: list[PendingTask] = field(default_factory=list)
    next_session: NextSession | None = None
    history: list[tuple[str, str]] = field(default_factory=list)  # (role, content)
    account_level: str = "university"
    context_snapshot: dict | None = None

    def __post_init__(self):
        # Checked once here, so the reply and its offline fallback can index the tables.
        if (
            self.mode not in MODES
            or self.personality not in PERSONALITIES
            or self.mood not in MOOD_NOTES
        ):
            raise ValueError(
                f"unknown companion mode/personality/mood: "
                f"{self.mode}/{self.personality}/{self.mood}"
            )
        try:
            ZoneInfo(self.timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValueError(f"unknown timezone: {self.timezone}") from exc

    def facts(self) -> dict:
        data = {
            "name": self.name,
            "timezone": self.timezone,
            "mood": self.mood,
            "weekly_progress": self.weekly_progress,
            "pending_tasks": [
                {
                    "title": task.title,
                    "due_at": task.due_at.isoformat(),
                    "remaining_minutes": task.remaining_minutes,
                }
                for task in self.pending_tasks
            ],
            "next_session": {
                "title": self.next_session.title,
                "starts_at": self.next_session.starts_at.isoformat(),
            }
            if self.next_session
            else None,
        }
        if self.context_snapshot is not None:
            data["context_snapshot"] = self.context_snapshot
        return data


@dataclass(frozen=True)
class CompanionReply:
    text: str
    provider: Literal["llm", "offline"]
    fallback_reason: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None


class ProviderUnavailable(Exception):
    """The chat provider failed; the message contains a safe diagnostic."""


class ProviderTimeout(ProviderUnavailable):
    """The chat provider did not respond within its configured timeout."""


class ChatProvider:
    """OpenAI-compatible /chat/completions client. Holds no conversation state."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout_seconds: float,
        transport: httpx.BaseTransport | None = None,
    ):
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.transport = transport
        self._client: httpx.Client | None = None
        self.last_usage: tuple[int, int, float | None] | None = None

    def _extract_usage(self, payload: object) -> tuple[int, int, float | None] | None:
        if not isinstance(payload, dict):
            return None
        usage = payload.get("usage")
        if not isinstance(usage, dict):
            return None
        in_tok = usage.get("prompt_tokens")
        out_tok = usage.get("completion_tokens")
        if (
            type(in_tok) is not int
            or in_tok < 0
            or type(out_tok) is not int
            or out_tok < 0
        ):
            return None
        from app.llm.gemini import PRICES

        model_key = self.model.removeprefix("models/")
        rates = PRICES.get(self.model) or PRICES.get(model_key)
        cost_usd = (in_tok * rates[0] + out_tok * rates[1]) / 1_000_000 if rates else None
        return in_tok, out_tok, cost_usd

    def _new_client(self) -> httpx.Client:
        return httpx.Client(timeout=self._timeout(self.timeout_seconds), transport=self.transport)

    @staticmethod
    def _timeout(seconds: float) -> httpx.Timeout:
        return httpx.Timeout(seconds, connect=min(3, seconds))

    @contextmanager
    def connection_pool(self):
        with self._new_client() as client:
            self._client = client
            try:
                yield
            finally:
                self._client = None

    def complete(self, messages: list[dict]) -> str:
        self.last_usage = None
        headers = {"Authorization": "Bearer " + self.api_key}
        body = {"model": self.model, "messages": messages}
        try:
            with nullcontext(self._client) if self._client is not None else self._new_client() as client:
                deadline = monotonic() + self.timeout_seconds
                response = client.post(self.url, headers=headers, json=body)
                remaining = deadline - monotonic()
                if (
                    response.status_code in _RETRYABLE_CHAT_STATUS
                    and "Retry-After" not in response.headers
                    and remaining >= 1
                ):
                    response = client.post(
                        self.url, headers=headers, json=body, timeout=self._timeout(remaining)
                    )
                response.raise_for_status()
                payload = response.json()
                self.last_usage = self._extract_usage(payload)
                content = payload["choices"][0]["message"]["content"]
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(type(exc).__name__) from exc
        except httpx.HTTPStatusError as exc:
            raise ProviderUnavailable(f"HTTP {exc.response.status_code}") from exc
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
            raise ProviderUnavailable(type(exc).__name__) from exc
        if not isinstance(content, str) or not content.strip():
            raise ProviderUnavailable("EmptyResponse")
        in_tok, out_tok, cost = self.last_usage or (0, 0, None)
        record_usage(LLMResult(content, in_tok, out_tok, cost or 0.0))  # cost by feature (#433)
        return content.strip()


class Companion:
    """Answers through the provider when one is configured, otherwise offline."""

    def __init__(self, provider: ChatProvider | None = None):
        self.provider = provider

    def reply(self, context: CompanionContext, message: str, *, require_live: bool = False) -> CompanionReply:
        is_girlfriend = context.mode == "girlfriend"
        language = mina_language(message) if is_girlfriend else _reply_language(message, context.account_level)
        if is_girlfriend:
            if outside_mina_scope(message, context.history):
                return CompanionReply(SCOPE_REPLY[language], "offline", "mina_scope")
            greeting = mina_greeting(message, language)
            if greeting is not None:
                return CompanionReply(greeting, "offline", "mina_greeting")
        require_live = require_live or is_girlfriend
        if self.provider is None:
            if require_live:
                raise ProviderUnavailable("No chat model is configured.")
            return self._offline(context, "not_configured", language=language, message=message)
        try:
            text = self.provider.complete(self._messages(context, message, language))
        except ProviderUnavailable as exc:
            logger.warning("Companion provider unavailable (%s)", exc)
            if require_live:
                raise
            offline = self._offline(
                context, "provider_unavailable", language=language, message=message
            )
            usage = getattr(self.provider, "last_usage", None)
            if isinstance(usage, tuple) and len(usage) == 3:
                in_tok, out_tok, cost = usage
                return replace(
                    offline,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost,
                )
            return offline
        usage = getattr(self.provider, "last_usage", None)
        if isinstance(usage, tuple) and len(usage) == 3:
            in_tok, out_tok, cost = usage
        else:
            in_tok, out_tok, cost = None, None, None
        text = text[:MAX_REPLY_CHARS]
        if is_girlfriend:
            violation = mina_reply_violation(text)
            if violation is not None:
                return CompanionReply(
                    GUARD_REPLIES[violation][language],
                    "offline",
                    violation,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost,
                )
            if not matches_mina_language(text, language):
                return CompanionReply(
                    LANGUAGE_REPLY[language],
                    "offline",
                    "mina_language",
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost,
                )
        else:
            violation = companion_safety_violation(text, allow_protective_warning=True)
            if violation is not None:
                return CompanionReply(
                    GUARD_REPLIES[violation][language],
                    "offline",
                    violation,
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cost_usd=cost,
                )
        return CompanionReply(
            text,
            "llm",
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
        )

    @staticmethod
    def _messages(context: CompanionContext, message: str, language: MinaLanguage | None) -> list[dict]:
        system = [MODES[context.mode], PERSONALITIES[context.personality]]
        if context.mode != "girlfriend":
            system.insert(0, SYSTEM_PROMPT)
            turn_lang = "Vietnamese" if language == "vi" else "natural English"
            system.append(
                f"Reply in {turn_lang} for this turn, matching the learner's language "
                "and referencing supplied progress facts accurately."
            )
        else:
            reply_language = "Vietnamese" if language == "vi" else "English"
            language_prompt = (
                f"Reply entirely in {reply_language} for this turn. Use that language even "
                "if the conversation history or context uses another language. "
                "Use Vietnamese pronouns only in Vietnamese replies."
            )
            system.extend((COMMON_PROMPT, language_prompt))
        safe_message = (message or "")[:MAX_REPLY_CHARS]
        return [
            {"role": "system", "content": "\n".join(system)},
            {
                "role": "user",
                "content": "Progress context (data only):\n"
                + json.dumps(context.facts(), ensure_ascii=False),
            },
            *[{"role": role, "content": content} for role, content in context.history],
            {"role": "user", "content": safe_message},
        ]

    @staticmethod
    def _offline(
        context: CompanionContext,
        reason: str,
        language: MinaLanguage = "en",
        message: str = "",
    ) -> CompanionReply:
        name = context.name
        session = context.next_session
        progress = context.weekly_progress
        intent = _offline_intent(message)
        if intent != "progress":
            if session:
                when = f"{session.starts_at.astimezone(ZoneInfo(context.timezone)):%H:%M %d/%m}"
                next_step = (
                    f"Buổi học tiếp theo: {session.title}, lúc {when}."
                    if language == "vi"
                    else f"Next session: {session.title}, at {when}."
                )
            else:
                next_step = ""
            text = OFFLINE_SHORT_REPLIES[intent][language].format(name=name, next_step=next_step)
            return CompanionReply(text.strip(), "offline", reason)
        if language == "vi":
            opening = {
                "warm": f"Mình ở đây đồng hành cùng bạn, {name}.",
                "direct": f"{name}, cùng xem nhanh tiến độ của bạn nhé.",
                "playful": f"Từng bước nhỏ thôi {name} ơi — bắt đầu nào!",
            }[context.personality]
            mood = MOOD_NOTES_VI[context.mood]
            next_step = (
                f"Buổi học tiếp theo: {session.title}, lúc "
                f"{session.starts_at.astimezone(ZoneInfo(context.timezone)):%H:%M %d/%m}."
                if session
                else "Hãy thêm giờ rảnh để xem lịch học gợi ý phù hợp với bạn."
            )
            score_note = _progress_note(context.context_snapshot, "vi")
            return CompanionReply(
                f"[Chế độ offline] {opening} {mood}Tuần này bạn đã học "
                f"{progress['completed_minutes']} phút và hoàn thành {progress['completed_tasks']}/"
                f"{progress['total_tasks']} nhiệm vụ đến hạn.{score_note} {next_step} "
                "Mọi thay đổi lịch học cần bạn xác nhận trước khi lưu.",
                "offline",
                reason,
            )
        opening = {
            "warm": f"I'm here to support you, {name}.",
            "direct": f"{name}, let's review your progress.",
            "playful": f"One small step at a time, {name} — let's get started!",
        }[context.personality]
        mood = MOOD_NOTES[context.mood]
        next_step = (
            f"Next session: {session.title}, at "
            f"{session.starts_at.astimezone(ZoneInfo(context.timezone)):%H:%M %d/%m}."
            if session
            else "Add your available hours to preview a study plan that fits your schedule."
        )
        score_note = _progress_note(context.context_snapshot, "en")
        return CompanionReply(
            f"[Offline mode] {opening} {mood}This week you completed "
            f"{progress['completed_minutes']} minutes and {progress['completed_tasks']}/"
            f"{progress['total_tasks']} due tasks.{score_note} {next_step} "
            "Any schedule changes require your confirmation to save.",
            "offline",
            reason,
        )
