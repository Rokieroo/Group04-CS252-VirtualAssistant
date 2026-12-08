"""Grounded, read-only companion reply with an explicit offline fallback (UC-07/08).

Knows nothing about HTTP routes or the database: callers hand in a CompanionContext
and persist the CompanionReply themselves.
"""

import json
import logging
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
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
    matches_mina_language,
    mina_greeting,
    mina_language,
    mina_reply_violation,
    outside_mina_scope,
)
from app.companion.persona import COMMON_PROMPT, MODES, PERSONALITIES, SYSTEM_PROMPT

logger = logging.getLogger(__name__)

MAX_REPLY_CHARS = 12000
_RETRYABLE_CHAT_STATUS = {502, 503, 504}
# Offline mood lines; their keys are the moods a context may carry.
MOOD_NOTES = {
    "neutral": "",
    "happy": "Glad to hear you are in good spirits. ",
    "stressed": "It sounds like you are under pressure. Take a short break and pick one small step. ",
    "tired": "If you are tired, take a rest before continuing. ",
}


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
    course_insights: dict | None = None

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
        if self.course_insights:
            data["course_insights"] = self.course_insights
        return data


@dataclass(frozen=True)
class CompanionReply:
    text: str
    provider: Literal["llm", "offline"]
    fallback_reason: str | None = None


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
                content = response.json()["choices"][0]["message"]["content"]
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(type(exc).__name__) from exc
        except httpx.HTTPStatusError as exc:
            raise ProviderUnavailable(f"HTTP {exc.response.status_code}") from exc
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
            raise ProviderUnavailable(type(exc).__name__) from exc
        if not isinstance(content, str) or not content.strip():
            raise ProviderUnavailable("EmptyResponse")
        return content.strip()


class Companion:
    """Answers through the provider when one is configured, otherwise offline."""

    def __init__(self, provider: ChatProvider | None = None):
        self.provider = provider

    def reply(self, context: CompanionContext, message: str, *, require_live: bool = False) -> CompanionReply:
        reply_lang = mina_language(message)
        language = reply_lang if context.mode == "girlfriend" else None
        if language is not None:
            if outside_mina_scope(message, context.history):
                return CompanionReply(SCOPE_REPLY[language], "offline", "mina_scope")
            greeting = mina_greeting(message, language)
            if greeting is not None:
                return CompanionReply(greeting, "offline", "mina_greeting")
        require_live = require_live or language is not None
        if self.provider is None:
            if require_live:
                raise ProviderUnavailable("No chat model is configured.")
            return self._offline(context, "not_configured", reply_lang)
        try:
            text = self.provider.complete(self._messages(context, message, language, reply_lang))
        except ProviderUnavailable as exc:
            logger.warning("Companion provider unavailable (%s)", exc)
            if require_live:
                raise
            return self._offline(context, "provider_unavailable", reply_lang)
        if language is not None:
            violation = mina_reply_violation(text)
            if violation is not None:
                return CompanionReply(GUARD_REPLIES[violation][language], "offline", violation)
            if not matches_mina_language(text, language):
                return CompanionReply(LANGUAGE_REPLY[language], "offline", "mina_language")
        return CompanionReply(text[:MAX_REPLY_CHARS], "llm")

    @staticmethod
    def _messages(
        context: CompanionContext,
        message: str,
        language: MinaLanguage | None,
        reply_lang: MinaLanguage = "en",
    ) -> list[dict]:
        system = [MODES[context.mode], PERSONALITIES[context.personality]]
        if language is None:
            lang_name = "Vietnamese" if reply_lang == "vi" else "English"
            system.insert(0, SYSTEM_PROMPT)
            system.append(
                f"Reply in natural {lang_name} for this turn, referencing supplied course_insights when available."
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
        reply_lang: MinaLanguage = "en",
    ) -> CompanionReply:
        name = context.name
        progress = context.weekly_progress
        insights = context.course_insights or {}
        if reply_lang == "vi":
            mood_vi = {
                "neutral": "",
                "happy": "Rất vui khi thấy bạn đang có tinh thần học tốt. ",
                "stressed": "Nghe có vẻ bạn đang hơi áp lực, hãy nghỉ ngắn 5 phút rồi ôn từng bước nhỏ nhé. ",
                "tired": "Nếu đang mệt, bạn nghỉ ngơi một chút rồi hẳn học tiếp nha. ",
            }[context.mood]
            opening_vi = {
                "warm": f"Mina luôn ở đây đồng hành cùng {name}.",
                "direct": f"{name}, cùng xem nhanh tiến độ của bạn nhé.",
                "playful": f"Chậm mà chắc từng bước nhé {name}!",
            }[context.personality]
            insight_bits = []
            if insights.get("active_node_title"):
                insight_bits.append(f"Chặng hiện tại: {insights['active_node_title']}.")
            if insights.get("last_test_score_pct") is not None:
                score = round(float(insights["last_test_score_pct"]))
                insight_bits.append(
                    f"Điểm test gần nhất là {score}% — ôn nhanh 25 phút phần trọng tâm rồi thử lại để đạt >=70% nhé!"
                    if score < 70
                    else f"Chúc mừng bạn đã đạt {score}% ở bài test gần nhất!"
                )
            elif insights.get("message_vi"):
                insight_bits.append(str(insights["message_vi"]))
            session = context.next_session
            next_step_vi = (
                f"Buổi tiếp theo: {session.title} lúc "
                f"{session.starts_at.astimezone(ZoneInfo(context.timezone)):%H:%M %d/%m}."
                if session
                else f"Tuần này bạn đã học {progress['completed_minutes']} phút và hoàn thành {progress['completed_tasks']}/{progress['total_tasks']} nhiệm vụ."
            )
            detail_vi = " ".join(insight_bits) if insight_bits else next_step_vi
            return CompanionReply(
                f"[Offline mode] {opening_vi} {mood_vi}{detail_vi} Mọi thay đổi lịch học đều cần bạn xác nhận trước khi lưu.",
                "offline",
                reason,
            )

        opening = {
            "warm": f"I'm here to support you, {name}.",
            "direct": f"{name}, let's review your progress.",
            "playful": f"One small step at a time, {name} — let's get started!",
        }[context.personality]
        mood = MOOD_NOTES[context.mood]
        session = context.next_session
        next_step = (
            f"Next session: {session.title}, at "
            f"{session.starts_at.astimezone(ZoneInfo(context.timezone)):%H:%M %d/%m}."
            if session
            else "Add your available hours to preview a study plan that fits your schedule."
        )
        insight_en = ""
        if insights.get("last_test_score_pct") is not None:
            insight_en = f" Latest test score: {round(float(insights['last_test_score_pct']))}%."
        return CompanionReply(
            f"[Offline mode] {opening} {mood}This week you completed "
            f"{progress['completed_minutes']} minutes and {progress['completed_tasks']}/"
            f"{progress['total_tasks']} due tasks.{insight_en} {next_step} "
            "Any schedule changes require your confirmation to save.",
            "offline",
            reason,
        )
