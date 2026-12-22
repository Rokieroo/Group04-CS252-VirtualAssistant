"""YouTube Data API v3 provider (spec 11.2)."""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from typing import Any

from app.search.base import Candidate, SearchProvider
from app.search.http import error_code, plain_text
from app.search.pii_filter import filter_pii
from app.search.youtube_client import (
    DEFAULT_TIMEOUT,
    MIN_SECONDS,
    VIDEO_ID_RE,
    YOUTUBE_API_BASE,
    YouTubeAPIError,
    duration_seconds,
    is_age_restricted,
    youtube_api_key,
    youtube_get,
)

log = logging.getLogger("app.search.youtube")

YOUTUBE_SEARCH_URL = f"{YOUTUBE_API_BASE}/search"
YOUTUBE_VIDEOS_URL = f"{YOUTUBE_API_BASE}/videos"
DEFAULT_MAX_RESULTS = 5
MAX_DESCRIPTION_CHARS = 1500
_FILETYPE_RE = re.compile(r"\bfiletype:\S+", re.IGNORECASE)
_URL_RE = re.compile(r"https?://\S+")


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
        cleaned = " ".join(filter_pii(_FILETYPE_RE.sub("", query or "")).split())
        if not cleaned:
            return []
        api_key = self._key()
        if not api_key:
            self.last_error = "missing_api_key"
            log.warning("provider=youtube skipped: missing YOUTUBE_API_KEY")
            return []
        try:
            payload = self._request(
                {
                    "part": "snippet",
                    "q": cleaned,
                    "type": "video",
                    "maxResults": self.max_results,
                    "relevanceLanguage": lang,
                    "safeSearch": "strict" if safe else "moderate",
                },
                api_key=api_key,
            )
            self.last_error = None
            return self._with_details(self._candidates(payload, lang=lang), api_key, safe=safe)
        except YouTubeAPIError as exc:
            self.last_error = exc.reason
            log.warning("provider=youtube failed error=%s", self.last_error)
            return []
        except Exception as exc:  # noqa: BLE001 - network/key/quota/bad JSON never break search
            self.last_error = error_code(exc)
            log.warning("provider=youtube failed error=%s", self.last_error)
            return []

    def _request(
        self,
        params: dict[str, Any],
        url: str = YOUTUBE_SEARCH_URL,
        *,
        api_key: str,
    ) -> dict[str, Any]:
        return youtube_get(
            url,
            api_key=api_key,
            params=params,
            client=self.client,
            timeout=self.timeout,
        )

    def _with_details(
        self, found: list[Candidate], api_key: str, *, safe: bool = False
    ) -> list[Candidate]:
        """Full descriptions instead of the ~150 characters search returns, Shorts removed.

        The judge reads only a video's title and description. One ``videos.list`` call costs
        1 quota unit against 100 for the search; when it fails on a safe/K-12 search, return
        no videos rather than unchecked ones (#624).
        """
        if not found:
            return found
        ids = [candidate.url.rsplit("v=", 1)[-1] for candidate in found]
        try:
            payload = self._request(
                {"part": "snippet,contentDetails", "id": ",".join(ids)},
                YOUTUBE_VIDEOS_URL,
                api_key=api_key,
            )
            details = {
                item["id"]: item
                for item in payload.get("items", [])
                if isinstance(item, dict) and isinstance(item.get("id"), str)
            }
        except Exception as exc:  # noqa: BLE001 - details only improve the results unless safe=True
            code = exc.reason if isinstance(exc, YouTubeAPIError) else error_code(exc)
            log.warning("provider=youtube details failed error=%s", code)
            return [] if safe else found
        kept: list[Candidate] = []
        for video_id, candidate in zip(ids, found):
            item = details.get(video_id)
            if item is None:
                continue
            if is_age_restricted(item):
                continue
            seconds = duration_seconds((item.get("contentDetails") or {}).get("duration"))
            if seconds is not None and seconds < MIN_SECONDS:
                continue
            raw_description = str((item.get("snippet") or {}).get("description") or "")
            text = plain_text(_URL_RE.sub(" ", raw_description))[:MAX_DESCRIPTION_CHARS].strip()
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
            if (
                not isinstance(video_id, str)
                or not VIDEO_ID_RE.match(video_id)
                or not isinstance(snippet, dict)
            ):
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

__all__ = [
    "MIN_SECONDS",
    "YOUTUBE_SEARCH_URL",
    "YOUTUBE_VIDEOS_URL",
    "YouTubeProvider",
    "YouTubeSearch",
    "duration_seconds",
    "youtube_api_key",
]
