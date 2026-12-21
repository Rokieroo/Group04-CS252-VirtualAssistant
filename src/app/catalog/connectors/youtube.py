"""Official university YouTube channels through YouTube Data API v3 (ADR 004).

Reads ONLY channels listed in the hand-picked allowlist
(``data/catalog/youtube_channels.yaml``) using low-quota endpoints:
``channels.list`` (1 unit), ``playlists.list`` (1 unit / 50 playlists),
``playlistItems.list`` (1 unit / 50 items) and
``videos.list`` (1 unit / 50 videos) — never ``search.list`` (100 units/call).

A channel's course playlists come first ("Introduction to Algorithms, Spring 2020"):
the playlist names the subject that a title like "Lecture 9: Verification" does not.
The latest uploads follow, for channels whose videos stand alone. Subjects are read from
titles only, never from video descriptions, whose links and channel blurbs name topics
the video does not teach, and are kept within the channel's own subjects.

Complies with ADR 004 ``youtube_university`` and YouTube API Services Developer
Policies (III.E.4):
- metadata only, link-only (no video downloads, no captions/transcripts);
- per-video license from ``status.license`` (``creativeCommon`` -> ``CC-BY-3.0``,
  ``youtube`` -> ``ALL-RIGHTS-RESERVED``; unknown/missing waits for review);
- data refreshed within 30 days (matching ``app.catalog.verification.FRESH_FOR``);
- missing ``YOUTUBE_API_KEY`` skips cleanly with a clear message and zero HTTP calls.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import yaml

from app.catalog.connectors.base import (
    LEVELS,
    CatalogRecord,
    ConnectorError,
    Fetcher,
    labels,
    wanted,
)
from app.catalog.sources import Provider
from app.search.http import error_code, plain_text
from app.search.youtube import MIN_SECONDS, duration_seconds, youtube_api_key

log = logging.getLogger(__name__)

YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
CHANNELS_URL = f"{YOUTUBE_API_BASE}/channels"
PLAYLISTS_URL = f"{YOUTUBE_API_BASE}/playlists"
PLAYLIST_ITEMS_URL = f"{YOUTUBE_API_BASE}/playlistItems"
VIDEOS_URL = f"{YOUTUBE_API_BASE}/videos"
DEFAULT_TIMEOUT = 10.0
PAGE_SIZE = 50
DEFAULT_MAX_VIDEOS_PER_CHANNEL = 50
MAX_METADATA_AGE_DAYS = 30  # YouTube API Services Developer Policies III.E.4
MAX_TITLE_CHARS = 300
MAX_PLAYLISTS_LISTED = 600  # per channel; Khan Academy has about 550
MAX_COURSES_PER_FETCH = 10  # matching playlists read per channel and subject set
MAX_VIDEOS_PER_COURSE = 50

LICENSES: dict[str, str] = {
    "creativeCommon": "CC-BY-3.0",
    "youtube": "ALL-RIGHTS-RESERVED",
}
_QUOTA_REASONS = frozenset({
    "quotaExceeded",
    "dailyLimitExceeded",
    "dailyLimitExceededUnreg",
    "rateLimitExceeded",
})
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,32}$")
_CHANNEL_ID_RE = re.compile(r"^UC[A-Za-z0-9_-]{20,}$")

DEFAULT_CHANNELS_FILE = Path(__file__).resolve().parents[4] / "data/catalog/youtube_channels.yaml"


@dataclass(frozen=True)
class YouTubeChannel:
    """One allowlisted official university / education YouTube channel."""

    name: str
    handle: str | None = None
    channel_id: str | None = None
    institution: str = ""
    level: str = "undergrad"
    language: str = "en"
    subjects: tuple[str, ...] = ()
    verified: bool = False
    max_videos: int = DEFAULT_MAX_VIDEOS_PER_CHANNEL


def load_channels(path: Path = DEFAULT_CHANNELS_FILE) -> tuple[YouTubeChannel, ...]:
    """Read the hand-picked allowlist YAML; malformed rows without id or handle are skipped."""
    if not path.is_file():
        return ()
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = raw.get("channels") if isinstance(raw, dict) else None
    if not isinstance(entries, list):
        return ()
    channels: list[YouTubeChannel] = []
    for item in entries:
        if not isinstance(item, dict):
            continue
        channel_id = (str(item.get("channel_id") or "").strip()) or None
        handle_raw = (str(item.get("handle") or "").strip()) or None
        handle = f"@{handle_raw.lstrip('@')}" if handle_raw else None
        if not channel_id and not handle:
            continue
        if channel_id and not _CHANNEL_ID_RE.match(channel_id):
            continue
        level = str(item.get("level") or "undergrad").strip()
        if level not in LEVELS:
            level = "undergrad"
        subjects = tuple(
            str(s).strip() for s in (item.get("subjects") or ()) if str(s).strip()
        )
        max_videos_raw = item.get("max_videos", DEFAULT_MAX_VIDEOS_PER_CHANNEL)
        max_videos = max(1, int(max_videos_raw)) if isinstance(max_videos_raw, int) else DEFAULT_MAX_VIDEOS_PER_CHANNEL
        channels.append(
            YouTubeChannel(
                name=str(item.get("name") or handle or channel_id).strip(),
                handle=handle,
                channel_id=channel_id,
                institution=str(item.get("institution") or "").strip(),
                level=level,
                language=_normalize_lang(item.get("language"), default="en"),
                subjects=subjects,
                verified=bool(item.get("verified", False)),
                max_videos=max_videos,
            )
        )
    return tuple(channels)


def _normalize_lang(value: Any, *, default: str = "en") -> str:
    """Normalize BCP-47 tags (e.g. ``en-US`` -> ``en``) to 2-3 ASCII letters."""
    raw = str(value or "").strip().split("-", 1)[0].split("_", 1)[0].lower()
    if raw.isascii() and raw.isalpha() and 2 <= len(raw) <= 3:
        return raw
    return default


def _parse_iso_datetime(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def map_license(raw: Any, provider: Provider) -> str | None:
    """Map YouTube ``status.license`` to an ADR 004 license id, else None (review)."""
    mapped = LICENSES.get(str(raw or "").strip())
    if mapped and mapped in provider.licenses:
        return mapped
    return None


def video_record(
    provider: Provider,
    item: dict[str, Any],
    channel: YouTubeChannel,
    *,
    allowed_channel_id: str,
    source: str = VIDEOS_URL,
    course: str = "",
) -> CatalogRecord | None:
    """Turn one ``videos.list`` item into a :class:`CatalogRecord`, or None if rejected."""
    if not isinstance(item, dict):
        return None
    video_id = str(item.get("id") or "").strip()
    if not _VIDEO_ID_RE.match(video_id):
        return None
    snippet = item.get("snippet")
    if not isinstance(snippet, dict):
        return None
    # Allowlist enforcement: never accept a video whose owning channel does not match.
    item_channel_id = str(snippet.get("channelId") or "").strip()
    if not item_channel_id or item_channel_id != allowed_channel_id:
        return None
    status = item.get("status")
    if isinstance(status, dict):
        privacy = status.get("privacyStatus")
        if privacy is not None and privacy != "public":
            return None
    if str(snippet.get("liveBroadcastContent") or "none").strip() in {"live", "upcoming"}:
        return None
    length = duration_seconds((item.get("contentDetails") or {}).get("duration"))
    if length is not None and length < MIN_SECONDS:
        return None
    title = plain_text(snippet.get("title"))[:MAX_TITLE_CHARS].strip()
    if not title:
        return None
    published = _parse_iso_datetime(snippet.get("publishedAt"))
    raw_license = status.get("license") if isinstance(status, dict) else None
    raw_lang = snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage")
    channel_title = plain_text(snippet.get("channelTitle")) or channel.name
    department = " · ".join(
        dict.fromkeys(part for part in (channel.institution, channel_title, course) if part)
    )
    return CatalogRecord(
        provider=provider.id,
        external_id=video_id,
        title=title,
        url=f"https://www.youtube.com/watch?v={video_id}",
        license=map_license(raw_license, provider),
        level=channel.level,
        language=_normalize_lang(raw_lang, default=channel.language),
        format="video",
        year=published.year if published else None,
        department=department,
        is_free=True,
        fetched_from=source,
        updated_at=published,
    )


def _error_reason_from_response(response: Any) -> str | None:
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
            if isinstance(entry, dict) and entry.get("reason") in _QUOTA_REASONS:
                return "quota_exceeded"
    return None


def _api_base(endpoint: str | None) -> str:
    if endpoint and endpoint.endswith("/videos"):
        return endpoint.removesuffix("/videos")
    return YOUTUBE_API_BASE


class YouTubeCatalogConnector:
    """Ingest metadata for allowlisted official university YouTube channels."""

    name = "youtube_university"

    def __init__(
        self,
        provider: Provider,
        fetcher: Fetcher | None = None,
        *,
        api_key: str | None = None,
        client: Any | None = None,
        channels: Iterable[YouTubeChannel] | None = None,
        channels_path: Path = DEFAULT_CHANNELS_FILE,
        timeout: float = DEFAULT_TIMEOUT,
        max_videos_per_channel: int | None = None,
    ):
        self.provider = provider
        self.fetcher = fetcher
        self.api_key = api_key
        self.client = client
        self._channels = tuple(channels) if channels is not None else None
        self.channels_path = channels_path
        self.timeout = timeout
        self.max_videos_per_channel = max_videos_per_channel
        self.last_skip_reason: str | None = None
        # One run asks for several syllabi: list each channel's playlists only once.
        self._playlists: dict[str, list[tuple[str, str]]] = {}

    def channels(self) -> tuple[YouTubeChannel, ...]:
        if self._channels is not None:
            return self._channels
        return load_channels(self.channels_path)

    def _key(self) -> str:
        return youtube_api_key(self.api_key)

    def is_configured(self) -> bool:
        return bool(self._key())

    def fetch(
        self, subjects: Collection[str], since: datetime | None = None
    ) -> Iterator[CatalogRecord]:
        self.last_skip_reason = None
        api_key = self._key()
        if not api_key:
            self.last_skip_reason = "missing_api_key"
            log.info(
                "youtube_university skipped: YOUTUBE_API_KEY is not configured "
                "(set YOUTUBE_API_KEY to ingest official university YouTube channels)"
            )
            return

        asked = wanted(subjects)
        if not asked:
            return
        since_utc = (
            since if (since is None or since.tzinfo is not None) else since.replace(tzinfo=UTC)
        )
        base = _api_base(self.provider.endpoint)
        channels_url = f"{base}/channels"
        playlist_url = f"{base}/playlistItems"
        videos_url = f"{base}/videos"

        for channel in self.channels():
            if channel.subjects and not (wanted(channel.subjects) & asked):
                continue
            resolved_id, uploads_id = self._resolve_channel(channels_url, api_key, channel)
            if not resolved_id or not uploads_id:
                continue
            scope = wanted(channel.subjects) if channel.subjects else asked
            useful = asked & scope
            seen: set[str] = set()
            courses = [
                (playlist_id, title)
                for playlist_id, title in self._channel_playlists(base, api_key, resolved_id)
                if labels(self._course_probe(title)) & useful
            ]
            cap = self.max_videos_per_channel or channel.max_videos
            reads = [
                *((pid, title, MAX_VIDEOS_PER_COURSE) for pid, title in courses[:MAX_COURSES_PER_FETCH]),
                (uploads_id, "", cap),
            ]
            for playlist_id, course, limit in reads:
                video_ids = [
                    video_id
                    for video_id in self._playlist_video_ids(
                        # Only uploads are sorted newest first, so only they can stop early.
                        playlist_url, api_key, playlist_id, limit=limit, since=since_utc,
                        newest_first=not course,
                    )
                    if video_id not in seen
                ]
                seen.update(video_ids)
                for offset in range(0, len(video_ids), PAGE_SIZE):
                    batch = video_ids[offset : offset + PAGE_SIZE]
                    for item in self._videos(videos_url, api_key, batch):
                        record = video_record(
                            self.provider,
                            item,
                            channel,
                            allowed_channel_id=resolved_id,
                            source=videos_url,
                            course=course,
                        )
                        if record is None:
                            continue
                        if since_utc is not None and record.updated_at is not None and record.updated_at < since_utc:
                            continue
                        found = labels(record) & scope
                        if found & asked:
                            yield replace(record, subjects=tuple(sorted(found)))

    def _course_probe(self, title: str) -> CatalogRecord:
        """A playlist as a record, so its title is read by the same tagger as a course's."""
        return CatalogRecord(
            provider=self.provider.id, external_id="playlist", title=title, url="", license=None
        )

    def _channel_playlists(
        self, base: str, api_key: str, channel_id: str
    ) -> list[tuple[str, str]]:
        """``(playlist id, title)`` of every public playlist of the channel."""
        if channel_id in self._playlists:
            return self._playlists[channel_id]
        found: list[tuple[str, str]] = []
        page_token: str | None = None
        while len(found) < MAX_PLAYLISTS_LISTED:
            params: dict[str, Any] = {
                "key": api_key, "part": "snippet", "channelId": channel_id, "maxResults": PAGE_SIZE,
            }
            if page_token:
                params["pageToken"] = page_token
            payload = self._get(f"{base}/playlists", params)
            items = payload.get("items")
            if not isinstance(items, list) or not items:
                break
            for item in items:
                snippet = item.get("snippet") if isinstance(item, dict) else None
                title = plain_text((snippet or {}).get("title"))
                if title and item.get("id"):
                    found.append((str(item["id"]), title[:MAX_TITLE_CHARS]))
            page_token = payload.get("nextPageToken")
            if not isinstance(page_token, str) or not page_token:
                break
        self._playlists[channel_id] = found
        return found

    def _get(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        throttle = getattr(self.fetcher, "throttle", None)
        if throttle is not None:
            host = urlsplit(url).hostname
            if host:
                throttle.wait(host)
        try:
            if self.client is not None:
                response = self.client.get(url, params=params)
            else:
                response = httpx.get(url, params=params, timeout=self.timeout)
            if getattr(response, "status_code", 200) >= 400:
                quota_reason = _error_reason_from_response(response)
                if quota_reason:
                    raise ConnectorError(quota_reason)
                raise ConnectorError(f"api_{response.status_code}")
            response.raise_for_status()
            payload = response.json()
        except ConnectorError:
            raise
        except httpx.HTTPStatusError as exc:
            quota_reason = _error_reason_from_response(exc.response)
            if quota_reason:
                raise ConnectorError(quota_reason) from exc
            raise ConnectorError(f"api_{exc.response.status_code}") from exc
        except Exception as exc:
            raise ConnectorError(f"api_{error_code(exc)}") from exc
        if not isinstance(payload, dict):
            raise ConnectorError("bad_api_response")
        return payload

    def _resolve_channel(
        self, channels_url: str, api_key: str, channel: YouTubeChannel
    ) -> tuple[str | None, str | None]:
        params: dict[str, Any] = {
            "key": api_key,
            "part": "contentDetails,snippet",
            "maxResults": 1,
        }
        if channel.channel_id:
            params["id"] = channel.channel_id
        elif channel.handle:
            params["forHandle"] = channel.handle.lstrip("@")
        else:
            return None, None
        payload = self._get(channels_url, params)
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            log.warning("youtube_university channel not found name=%s", channel.name)
            return None, None
        first = items[0]
        if not isinstance(first, dict):
            return None, None
        resolved_id = str(first.get("id") or "").strip()
        if channel.channel_id and resolved_id != channel.channel_id:
            return None, None
        uploads = (
            ((first.get("contentDetails") or {}).get("relatedPlaylists") or {}).get("uploads")
            if isinstance(first.get("contentDetails"), dict)
            else None
        )
        uploads_id = str(uploads or "").strip()
        if not resolved_id or not uploads_id:
            return None, None
        return resolved_id, uploads_id

    def _playlist_video_ids(
        self,
        playlist_url: str,
        api_key: str,
        playlist_id: str,
        *,
        limit: int,
        since: datetime | None,
        newest_first: bool = True,
    ) -> list[str]:
        found: list[str] = []
        seen: set[str] = set()
        page_token: str | None = None
        while len(found) < limit:
            params: dict[str, Any] = {
                "key": api_key,
                "part": "contentDetails,snippet",
                "playlistId": playlist_id,
                "maxResults": min(PAGE_SIZE, limit - len(found)),
            }
            if page_token:
                params["pageToken"] = page_token
            payload = self._get(playlist_url, params)
            items = payload.get("items")
            if not isinstance(items, list) or not items:
                break
            hit_old = False
            for item in items:
                if not isinstance(item, dict):
                    continue
                details = item.get("contentDetails") or {}
                snippet = item.get("snippet") or {}
                vid = str(
                    (details.get("videoId") if isinstance(details, dict) else None)
                    or ((snippet.get("resourceId") or {}).get("videoId") if isinstance(snippet, dict) else None)
                    or ""
                ).strip()
                published = _parse_iso_datetime(
                    (details.get("videoPublishedAt") if isinstance(details, dict) else None)
                    or (snippet.get("publishedAt") if isinstance(snippet, dict) else None)
                )
                if since is not None and published is not None and published < since:
                    hit_old = True
                    continue
                if vid and _VIDEO_ID_RE.match(vid) and vid not in seen:
                    seen.add(vid)
                    found.append(vid)
                    if len(found) >= limit:
                        break
            if (hit_old and newest_first) or len(found) >= limit:
                break
            page_token = payload.get("nextPageToken")
            if not isinstance(page_token, str) or not page_token:
                break
        return found

    def _videos(
        self, videos_url: str, api_key: str, video_ids: list[str]
    ) -> list[dict[str, Any]]:
        if not video_ids:
            return []
        payload = self._get(
            videos_url,
            {
                "key": api_key,
                "part": "snippet,status,contentDetails",
                "id": ",".join(video_ids),
                "maxResults": len(video_ids),
            },
        )
        items = payload.get("items")
        if not isinstance(items, list):
            raise ConnectorError("bad_api_response")
        return [item for item in items if isinstance(item, dict)]


__all__ = [
    "CHANNELS_URL",
    "DEFAULT_CHANNELS_FILE",
    "LICENSES",
    "MAX_METADATA_AGE_DAYS",
    "PLAYLISTS_URL",
    "PLAYLIST_ITEMS_URL",
    "VIDEOS_URL",
    "YouTubeCatalogConnector",
    "YouTubeChannel",
    "load_channels",
    "map_license",
    "video_record",
]
