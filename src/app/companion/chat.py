"""Grounded, read-only companion reply with an explicit offline fallback (UC-07/08).

Knows nothing about HTTP routes or the database: callers hand in a CompanionContext
and persist the CompanionReply themselves.
"""

import json
import logging
import re
import threading
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from datetime import datetime
from time import monotonic
from typing import Literal
from unicodedata import normalize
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
from app.companion.offline import (
    MOOD_NOTES,
    MOOD_NOTES_VI,
    OFFLINE_SHORT_REPLIES,
    classify_offline_intent,
    render_offline_reply,
)
from app.companion.persona import COMMON_PROMPT, MODES, PERSONALITIES, SYSTEM_PROMPT
from app.companion.pronouns import (
    VietnamesePronouns,
    has_unchosen_vietnamese_pronoun,
    replace_unchosen_vietnamese_pronouns,
    resolve_vietnamese_pronouns,
)
from app.language import detect_language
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
_offline_intent = classify_offline_intent

__all__ = [
    "MAX_REPLY_CHARS",
    "MOOD_NOTES",
    "MOOD_NOTES_VI",
    "OFFLINE_SHORT_REPLIES",
    "ChatProvider",
    "ChatProviderChain",
    "Companion",
    "CompanionContext",
    "CompanionReply",
    "NextSession",
    "PendingTask",
    "ProviderTimeout",
    "ProviderUnavailable",
    "_offline_intent",
    "resolve_reply_language",
]


def resolve_reply_language(
    message: str, account_level: str, preferred: str | None = None
) -> MinaLanguage:
    """Reply in the language the learner chose in Settings, whatever the message is written
    in. With no choice, match the message, and default to Vietnamese for K-12."""
    if preferred in ("vi", "en"):
        return preferred
    detected = mina_language(message)
    if detected == "vi":
        return "vi"
    if account_level == "k12" and not _ENGLISH_HINT_WORD.search((message or "").casefold()):
        return "vi"
    return "en"


_reply_language = resolve_reply_language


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
    # The learner's chosen language ("vi" or "en"); None follows the account level.
    language: str | None = None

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
        if self.account_level == "k12" and self.mode == "girlfriend":
            # companion_mode() already hides it; this guards callers that skip it.
            raise ValueError("girlfriend mode is not available for k12 accounts")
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
        self._pool_lock = threading.Lock()
        self._pool_users = 0
        self._usage_local = threading.local()

    @property
    def last_usage(self) -> tuple[int, int, float | None] | None:
        return getattr(self._usage_local, "value", None)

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
        """Share one client between requests; it closes when the last overlapping pool ends."""
        with self._pool_lock:
            if self._client is None:
                self._client = self._new_client()
            self._pool_users += 1
            client = self._client
        try:
            yield client
        finally:
            with self._pool_lock:
                self._pool_users -= 1
                if not self._pool_users:
                    self._client.close()
                    self._client = None

    def complete(self, messages: list[dict]) -> str:
        # Per-thread usage slot avoids cross-request races on a shared worker singleton (#503).
        self._usage_local.value = None
        headers = {"Authorization": "Bearer " + self.api_key}
        body = {"model": self.model, "messages": messages}
        try:
            # Joining the pool keeps its client open until this answer is read.
            with self.connection_pool() as client:
                deadline = monotonic() + self.timeout_seconds
                response = client.post(self.url, headers=headers, json=body)
                remaining = deadline - monotonic()
                if (
                    response.status_code in _RETRYABLE_CHAT_STATUS
                    and "Retry-After" not in response.headers
                    and remaining >= 1
                ):
                    response.close()
                    response = client.post(
                        self.url, headers=headers, json=body, timeout=self._timeout(remaining)
                    )
                response.raise_for_status()
                payload = response.json()
                usage = self._extract_usage(payload)
                self._usage_local.value = usage
                # Before the answer is read: an unusable one is billed too (#433, #641).
                in_tok, out_tok, cost = usage or (0, 0, None)
                record_usage(LLMResult("", in_tok, out_tok, cost or 0.0))
                content = payload["choices"][0]["message"]["content"]
        except httpx.TimeoutException as exc:
            raise ProviderTimeout(type(exc).__name__) from exc
        except httpx.HTTPStatusError as exc:
            raise ProviderUnavailable(f"HTTP {exc.response.status_code}") from exc
        except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
            raise ProviderUnavailable(type(exc).__name__) from exc
        if not isinstance(content, str) or not content.strip():
            raise ProviderUnavailable("EmptyResponse")
        return content.strip()


class ChatProviderChain:
    """Asks the main provider, and each backup in turn only when those before it fail."""

    def __init__(self, main: ChatProvider, *backups: ChatProvider):
        self.providers = (main, *backups)
        self._last_asked = threading.local()

    @property
    def last_usage(self) -> tuple[int, int, float | None] | None:
        return getattr(self._last_asked, "provider", self.providers[0]).last_usage

    @contextmanager
    def connection_pool(self):
        with ExitStack() as pools:
            for provider in self.providers:
                pools.enter_context(provider.connection_pool())
            yield

    def complete(self, messages: list[dict]) -> str:
        *earlier, last = self.providers
        for provider in earlier:
            self._last_asked.provider = provider
            try:
                return provider.complete(messages)
            except ProviderUnavailable as exc:
                logger.warning("Companion model %s failed (%s); asking the next", provider.model, exc)
        self._last_asked.provider = last
        return last.complete(messages)


class Companion:
    """Answers through the provider when one is configured, otherwise offline."""

    def __init__(self, provider: ChatProvider | ChatProviderChain | None = None):
        self.provider = provider

    def reply(self, context: CompanionContext, message: str, *, require_live: bool = False) -> CompanionReply:
        is_girlfriend = context.mode == "girlfriend"
        language = resolve_reply_language(message, context.account_level, context.language)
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
        # Names and titles from the learner's data may contain "Anh" without addressing anyone.
        names = [context.name, *_snapshot_titles(context.facts())] if language == "vi" else []
        pronouns = (
            resolve_vietnamese_pronouns(message, context.history, names)
            if language == "vi"
            else None
        )
        try:
            text = self.provider.complete(self._messages(context, message, language, pronouns))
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
        correction: str | None = None
        if (
            not is_girlfriend
            and context.language is None
            # A very short message ("Báo cáo") can be too little to tell its language by.
            and not _clearly_other_language(message, language, context)
            and _clearly_other_language(text, language, context)
        ):
            # An earlier message in the other language can pull the whole reply along (#578):
            # ask once for the same reply in the language of this message.
            name = "Vietnamese" if language == "vi" else "English"
            correction = f"Write that same reply entirely in {name}."
        elif (
            language == "vi"
            and pronouns is not None
            and has_unchosen_vietnamese_pronoun(text, pronouns, names)
        ):
            correction = (
                "Viết lại đúng câu trả lời đó, giữ nguyên nội dung, nhưng tự xưng "
                f'"{pronouns.self_term}" và gọi người học là "{pronouns.user_term}".'
            )
        if correction is not None:
            # At most one retry a turn, whichever rule asked for it.
            rewritten = self._rewrite(context, message, language, text, correction, pronouns)
            rewrite_usage = getattr(self.provider, "last_usage", None)
            if isinstance(rewrite_usage, tuple) and len(rewrite_usage) == 3:
                r_in, r_out, r_cost = rewrite_usage
                if r_in is not None:
                    in_tok = (in_tok or 0) + r_in
                if r_out is not None:
                    out_tok = (out_tok or 0) + r_out
                cost = None if cost is None or r_cost is None else cost + r_cost
            if rewritten is not None:
                text = rewritten
        def _safety_violation(candidate: str) -> str | None:
            if is_girlfriend:
                return mina_reply_violation(candidate)
            return companion_safety_violation(candidate, allow_protective_warning=True)

        # Check safety guards BEFORE pronoun rewriting so rewriting can never mask a violation.
        pre_violation = _safety_violation(text)
        if pre_violation is not None:
            return CompanionReply(
                GUARD_REPLIES[pre_violation][language],
                "offline",
                pre_violation,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cost_usd=cost,
            )
        if language == "vi" and pronouns is not None:
            text = replace_unchosen_vietnamese_pronouns(text, pronouns, names)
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
            if context.language in ("vi", "en") and not _matches_reply_language(
                text, language, context
            ):
                # The learner chose this language in Settings: never answer in the other one.
                offline = self._offline(
                    context, "mina_language", language=language, message=message
                )
                return replace(
                    offline, input_tokens=in_tok, output_tokens=out_tok, cost_usd=cost
                )
        return CompanionReply(
            text,
            "llm",
            input_tokens=in_tok,
            output_tokens=out_tok,
            cost_usd=cost,
        )

    def _rewrite(
        self,
        context: CompanionContext,
        message: str,
        language: MinaLanguage,
        text: str,
        correction: str,
        pronouns: VietnamesePronouns | None = None,
    ) -> str | None:
        """The reply written again after ``correction``, or None when it is not usable."""
        try:
            rewritten = self.provider.complete(
                [
                    *self._messages(context, message, language, pronouns),
                    {"role": "assistant", "content": text},
                    {"role": "user", "content": correction},
                ]
            )[:MAX_REPLY_CHARS]
        except ProviderUnavailable:
            return None
        return None if _clearly_other_language(rewritten, language, context) else rewritten

    @staticmethod
    def _messages(
        context: CompanionContext,
        message: str,
        language: MinaLanguage | None,
        pronouns: VietnamesePronouns | None = None,
    ) -> list[dict]:
        system = [MODES[context.mode], PERSONALITIES[context.personality]]
        if context.mode != "girlfriend":
            system.insert(0, SYSTEM_PROMPT)
            turn_lang = "Vietnamese" if language == "vi" else "natural English"
            if context.language in ("vi", "en"):
                system.append(
                    f"The learner set the app to {turn_lang}. Reply entirely in {turn_lang} "
                    "for this turn, even if the learner, the history or the context uses "
                    "another language, and reference supplied progress facts accurately."
                )
            else:
                system.append(
                    f"Reply in {turn_lang} for this turn, the language of the learner's last "
                    "message, even if earlier messages or the context use another language, "
                    "and reference supplied progress facts accurately."
                )
        else:
            reply_language = "Vietnamese" if language == "vi" else "English"
            language_prompt = (
                f"Reply entirely in {reply_language} for this turn. Use that language even "
                "if the conversation history or context uses another language. "
                "Use Vietnamese pronouns only in Vietnamese replies."
            )
            system.extend((COMMON_PROMPT, language_prompt))
        if language == "vi":
            pair = pronouns or resolve_vietnamese_pronouns(message, context.history)
            system.append(
                f'In Vietnamese, call yourself "{pair.self_term}" and the learner '
                f'"{pair.user_term}" for this whole turn, even if earlier assistant replies '
                "used another pair. Never guess the learner's gender."
            )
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
        return CompanionReply(render_offline_reply(context, language, message), "offline", reason)


def _snapshot_titles(obj: object) -> list[str]:
    titles: list[str] = []
    if isinstance(obj, dict):
        for key, value in obj.items():
            if isinstance(value, str) and (key == "title" or key.endswith("_title")):
                titles.append(value)
            elif isinstance(value, (dict, list)):
                titles.extend(_snapshot_titles(value))
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                titles.extend(_snapshot_titles(item))
    return titles


def _strip_context_proper_nouns(text: str, context: CompanionContext) -> str:
    nouns = [context.name]
    if context.next_session is not None:
        nouns.append(context.next_session.title)
    nouns.extend(task.title for task in context.pending_tasks)
    if context.context_snapshot is not None:
        nouns.extend(_snapshot_titles(context.context_snapshot))
    cleaned = text
    for noun in sorted({n.strip() for n in nouns if n and n.strip()}, key=len, reverse=True):
        cleaned = re.sub(rf"(?<!\w){re.escape(noun)}(?!\w)", " ", cleaned, flags=re.IGNORECASE)
    return cleaned


def _clearly_other_language(text: str, language: MinaLanguage, context: CompanionContext) -> bool:
    """True only when a reply is plainly not in ``language``: short or mixed text passes,
    because asking again costs the learner a second wait."""
    words = normalize("NFC", _strip_context_proper_nouns(text, context)).split()
    # Nearly every Vietnamese sentence marks a third of its words; an English one, none.
    marked = sum(any(ch.isalpha() and not ch.isascii() for ch in word) for word in words)
    if language == "vi":
        return len(words) >= 6 and marked == 0
    return marked >= max(2, len(words) / 4)


def _matches_reply_language(text: str, language: MinaLanguage, context: CompanionContext) -> bool:
    """Verify non-girlfriend reply language after stripping known context proper nouns."""
    cleaned = _strip_context_proper_nouns(text, context)
    if language == "vi":
        return mina_language(cleaned) == "vi"
    return mina_language(cleaned) == "en" and detect_language(cleaned) == "en"
