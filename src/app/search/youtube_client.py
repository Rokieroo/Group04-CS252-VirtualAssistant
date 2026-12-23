"""Shared YouTube Data API v3 HTTP client and helpers.

Keeps API keys strictly in the ``X-Goog-Api-Key`` header (never in URL query
parameters), uses a pooled ``httpx.Client`` with ``trust_env=False`` and the OS
trust store when ``truststore`` is installed, and strips raw ``httpx`` causes
from raised errors so secrets, URLs, and headers never leak into logs or
tracebacks.
"""

from __future__ import annotations

import os
import re
import ssl
import threading
import time
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.search.http import error_code

try:
    import truststore
except ImportError:  # pragma: no cover - optional runtime dependency fallback
    truststore = None  # type: ignore[assignment]

YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
YOUTUBE_API_HOST = "www.googleapis.com"
DEFAULT_TIMEOUT = 10.0
MIN_SECONDS = 180  # shorter ones are Shorts, trailers and promos, not lessons
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
RETRY_DELAYS = (0.2, 0.5)
MAX_RETRY_AFTER = 2.0

QUOTA_REASONS = frozenset({
    "quotaExceeded",
    "dailyLimitExceeded",
    "dailyLimitExceededUnreg",
    "rateLimitExceeded",
})

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,32}$")
_DURATION_RE = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")

_CLIENT_LOCK = threading.Lock()
_POOLED_CLIENT: httpx.Client | None = None


class YouTubeAPIError(Exception):
    """Secret-free error raised by :func:`youtube_get`."""

    def __init__(self, reason: str, *, status_code: int | None = None):
        super().__init__(reason)
        self.reason = reason
        self.status_code = status_code


def duration_seconds(value: Any) -> int | None:
    """An ISO 8601 duration (``PT48M10S``) in seconds, or None when it is missing."""
    match = _DURATION_RE.match(str(value or "").strip())
    if not match or not any(match.groups()):
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


def is_age_restricted(item: dict[str, Any]) -> bool:
    """True when YouTube flags a video as ``ytAgeRestricted``, or sent no ``contentDetails``.

    An unrated video still has ``contentDetails`` (its ``contentRating`` is absent or empty),
    so without that part the rating is unknown and the video is not shown (#624).
    """
    content_details = item.get("contentDetails")
    if not isinstance(content_details, dict):
        return True
    content_rating = content_details.get("contentRating")
    if not isinstance(content_rating, dict):
        return False
    return content_rating.get("ytRating") == "ytAgeRestricted"


def youtube_api_key(explicit: str | None = None) -> str:
    """Resolve a dedicated YouTube Data API v3 key.

    Deliberately ignores ``GOOGLE_API_KEY`` so a Gemini / ``google-genai`` key
    is never misread as a configured YouTube Data API key.
    """
    if explicit and explicit.strip():
        return explicit.strip()
    for name in ("YOUTUBE_API_KEY", "YOUTUBE_DATA_API_KEY"):
        value = os.getenv(name, "").strip()
        if value:
            return value
    return ""


def validate_youtube_api_url(url: str) -> str:
    """Ensure ``url`` uses HTTPS and targets ``www.googleapis.com``."""
    parts = urlsplit(str(url or "").strip())
    host = (parts.hostname or "").casefold()
    if parts.scheme.casefold() != "https" or host != YOUTUBE_API_HOST or parts.username or parts.password:
        raise YouTubeAPIError("invalid_endpoint")
    return url


def validate_youtube_api_base(endpoint: str | None = None) -> str:
    """Validate and normalize a YouTube Data API v3 base URL."""
    base = (endpoint or YOUTUBE_API_BASE).rstrip("/")
    validate_youtube_api_url(base)
    return base


def quota_error_reason(response: Any) -> str | None:
    """Inspect a YouTube JSON error payload for quota exhaustion, never leaking secrets."""
    try:
        payload = response.json()
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(payload, dict):
        return None
    err = payload.get("error")
    if not isinstance(err, dict):
        return None
    errors = err.get("errors")
    if isinstance(errors, list):
        for entry in errors:
            if isinstance(entry, dict) and entry.get("reason") in QUOTA_REASONS:
                return "quota_exceeded"
    return None


def _get_pooled_client() -> httpx.Client:
    """Return the process-wide pooled client configured without env proxies."""
    global _POOLED_CLIENT
    if _POOLED_CLIENT is None:
        with _CLIENT_LOCK:
            if _POOLED_CLIENT is None:
                verify: ssl.SSLContext | bool = (
                    truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    if truststore is not None
                    else True
                )
                _POOLED_CLIENT = httpx.Client(
                    trust_env=False,
                    follow_redirects=False,
                    timeout=DEFAULT_TIMEOUT,
                    verify=verify,
                )
    return _POOLED_CLIENT


def _retry_delay(response: Any, attempt: int, backoff_delays: tuple[float, ...]) -> float | None:
    headers = getattr(response, "headers", None)
    if headers is not None:
        raw = headers.get("retry-after") or headers.get("Retry-After")
        if raw is not None:
            try:
                delay = float(str(raw).strip())
                if delay <= MAX_RETRY_AFTER:
                    return max(0.0, delay)
                return None
            except ValueError:
                pass
    return backoff_delays[attempt] if attempt < len(backoff_delays) else None


def _send_get(
    client: Any,
    url: str,
    *,
    params: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
) -> Any:
    if isinstance(client, httpx.Client):
        return client.get(url, params=params, headers=headers, timeout=timeout)
    return client.get(url, params=params, headers=headers)


def youtube_get(
    url: str,
    *,
    api_key: str,
    params: dict[str, Any] | None = None,
    client: Any | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    retry_delays: tuple[float, ...] = RETRY_DELAYS,
) -> dict[str, Any]:
    """Perform a GET request to YouTube Data API v3 with key strictly in headers.

    Retries transient 429/5xx (excluding explicit quota exhaustion) and transport
    failures with bounded backoff. Raises :class:`YouTubeAPIError` with ``from None``
    so raw httpx requests/URLs/headers never leak in exception chains.
    """
    validate_youtube_api_url(url)
    clean_params = {k: v for k, v in (params or {}).items() if k != "key"}
    headers = {"X-Goog-Api-Key": api_key}
    target_client = client if client is not None else _get_pooled_client()

    attempts = len(retry_delays) + 1
    for attempt in range(attempts):
        last_attempt = attempt >= attempts - 1
        try:
            response = _send_get(
                target_client,
                url,
                params=clean_params,
                headers=headers,
                timeout=timeout,
            )
            status = int(getattr(response, "status_code", 200))
            if status >= 400:
                quota_reason = quota_error_reason(response)
                if quota_reason:
                    raise YouTubeAPIError(quota_reason, status_code=status) from None
                if status in RETRY_STATUSES and not last_attempt:
                    delay = _retry_delay(response, attempt, retry_delays)
                    if delay is not None:
                        time.sleep(delay)
                        continue
                raise YouTubeAPIError(f"http_{status}", status_code=status) from None
            response.raise_for_status()
            payload = response.json()
        except YouTubeAPIError:
            raise
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            quota_reason = quota_error_reason(exc.response)
            if quota_reason:
                raise YouTubeAPIError(quota_reason, status_code=status) from None
            if status in RETRY_STATUSES and not last_attempt:
                delay = _retry_delay(exc.response, attempt, retry_delays)
                if delay is not None:
                    time.sleep(delay)
                    continue
            raise YouTubeAPIError(f"http_{status}", status_code=status) from None
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            if not last_attempt:
                time.sleep(retry_delays[attempt])
                continue
            raise YouTubeAPIError(error_code(exc)) from None
        except Exception as exc:  # noqa: BLE001
            raise YouTubeAPIError(error_code(exc)) from None

        if not isinstance(payload, dict):
            raise YouTubeAPIError("bad_api_response") from None
        return payload

    raise YouTubeAPIError("request_failed")  # pragma: no cover - defensive


__all__ = [
    "DEFAULT_TIMEOUT",
    "MIN_SECONDS",
    "QUOTA_REASONS",
    "RETRY_DELAYS",
    "RETRY_STATUSES",
    "VIDEO_ID_RE",
    "YOUTUBE_API_BASE",
    "YOUTUBE_API_HOST",
    "YouTubeAPIError",
    "duration_seconds",
    "is_age_restricted",
    "quota_error_reason",
    "validate_youtube_api_base",
    "validate_youtube_api_url",
    "youtube_api_key",
    "youtube_get",
]
