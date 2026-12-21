"""YouTube Data API v3 provider (spec 11.2)."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import replace
from typing import Any

import httpx

from app.search.base import Candidate, SearchProvider
from app.search.http import error_code, plain_text

log = logging.getLogger("app.search.youtube")

YOUTUBE_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
YOUTUBE_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"
DEFAULT_MAX_RESULTS = 5
MIN_SECONDS = 180  # shorter ones are Shorts, trailers and promos, not lessons
MAX_DESCRIPTION_CHARS = 1500
DEFAULT_TIMEOUT = 10.0
_FILETYPE_RE = re.compile(r"\bfiletype:\S+", re.IGNORECASE)


_URL_RE = re.compile(r"https?://\S+")
_DURATION_RE = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$")


def duration_seconds(value: Any) -> int | None:
    """An ISO 8601 duration (``PT48M10S``) in seconds, or None when it is missing."""
    match = _DURATION_RE.match(str(value or "").strip())
    if not match or not any(match.groups()):
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return days * 86400 + hours * 3600 + minutes * 60 + seconds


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


class YouTubeSearch(SearchProvider):
    """Find lecture videos cheaply; every failure becomes an empty result."""

    name = "youtube"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: Any | None = None,
        max_results: int = DEFAULT_MAX_RESULTS,
        timeout: float = DEFAULT_TIMEOUT,
    ):
        self.api_key = api_key
        self.client = client
        self.max_results = max(1, max_results)
        self.timeout = timeout
        self.last_error: str | None = None

    def _key(self) -> str:
        return youtube_api_key(self.api_key)

    def is_configured(self) -> bool:
        """Return True when an API key is available for YouTube Data API search."""
        return bool(self._key())

    def search(
        self,
        query: str,
        *,
        lang: str = "vi",
        kind: str | None = None,
        safe: bool = True,
    ) -> list[Candidate]:
        if kind and kind.casefold() != "video":
            return []
        cleaned = " ".join(_FILETYPE_RE.sub("", query or "").split())
        if not cleaned:
            return []
        api_key = self._key()
        if not api_key:
            self.last_error = "missing_api_key"
            log.warning("provider=youtube skipped: missing YOUTUBE_API_KEY")
            return []
        try:
            response = self._request(
                {
                    "key": api_key,
                    "part": "snippet",
                    "q": cleaned,
                    "type": "video",
                    "maxResults": self.max_results,
                    "relevanceLanguage": lang,
                    "safeSearch": "strict" if safe else "moderate",
                }
            )
            response.raise_for_status()
            payload = response.json()
            self.last_error = None
            return self._with_details(self._candidates(payload, lang=lang), api_key)
        except Exception as exc:  # noqa: BLE001 - network/key/quota/bad JSON never break search
            self.last_error = error_code(exc)
            log.warning("provider=youtube failed error=%s", self.last_error)
            return []

    def _request(self, params: dict[str, Any], url: str = YOUTUBE_SEARCH_URL) -> Any:
        if self.client is not None:
            return self.client.get(url, params=params)
        return httpx.get(url, params=params, timeout=self.timeout)

    def _with_details(self, found: list[Candidate], api_key: str) -> list[Candidate]:
        """Full descriptions instead of the ~150 characters search returns, Shorts removed.

        The judge reads only a video's title and description. One ``videos.list`` call costs
        1 quota unit against 100 for the search; when it fails, the search results stand.
        """
        if not found:
            return found
        ids = [candidate.url.rsplit("v=", 1)[-1] for candidate in found]
        try:
            response = self._request(
                {"key": api_key, "part": "snippet,contentDetails", "id": ",".join(ids)},
                YOUTUBE_VIDEOS_URL,
            )
            response.raise_for_status()
            details = {
                item["id"]: item
                for item in response.json().get("items", [])
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            }
        except Exception as exc:  # noqa: BLE001 - details only improve the results
            log.warning("provider=youtube details failed error=%s", error_code(exc))
            return found
        kept: list[Candidate] = []
        for video_id, candidate in zip(ids, found):
            item = details.get(video_id) or {}
            seconds = duration_seconds((item.get("contentDetails") or {}).get("duration"))
            if seconds is not None and seconds < MIN_SECONDS:
                continue
            description = plain_text((item.get("snippet") or {}).get("description"))
            text = _URL_RE.sub("", description)[:MAX_DESCRIPTION_CHARS].strip()
            kept.append(replace(candidate, snippet=text) if text else candidate)
        return kept

    def _candidates(self, payload: Any, *, lang: str) -> list[Candidate]:
        if not isinstance(payload, dict):
            return []
        items = payload.get("items", [])
        if not isinstance(items, list):
            return []
        candidates: list[Candidate] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            video_id = (item.get("id") or {}).get("videoId")
            snippet = item.get("snippet") or {}
            if not video_id or not isinstance(snippet, dict):
                continue
            title = plain_text(snippet.get("title"))
            if not title:
                continue
            candidates.append(
                Candidate(
                    url=f"https://www.youtube.com/watch?v={video_id}",
                    title=title,
                    provider="youtube",
                    kind="video",
                    lang=lang,
                    snippet=plain_text(snippet.get("description")),
                )
            )
            if len(candidates) >= self.max_results:
                break
        return candidates


YouTubeProvider = YouTubeSearch

__all__ = ["YOUTUBE_SEARCH_URL", "YouTubeProvider", "YouTubeSearch", "youtube_api_key"]
