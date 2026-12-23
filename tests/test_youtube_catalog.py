"""Offline tests for the ``youtube_university`` catalog connector, provider health,
and Docker/env key wiring (ADR 004).
"""

from __future__ import annotations

import logging
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import yaml
from sqlalchemy import select
from test_catalog_verification import Pages, page

from app.catalog.connectors import (
    KEYED_CONNECTORS,
    YOUTUBE_CHANNELS_FILE,
    ConnectorError,
    YouTubeCatalogConnector,
    build_connectors,
    check_record,
)
from app.catalog.connectors.youtube import (
    YouTubeChannel,
    load_channels,
    map_license,
    video_record,
)
from app.catalog.sources import load_sources
from app.catalog.taxonomy import subjects as taxonomy_subjects
from assistant.backend import catalog_health, catalog_jobs, catalog_verification
from assistant.backend.catalog_ingest import ingest, upsert_records
from assistant.backend.config import Settings
from assistant.backend.models import Job, Resource

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 20, 12, tzinfo=UTC)
MIT_ID = "UCEBb1b_L6zDS3xTUrIALZOw"
OTHER_ID = "UC9999999999999999999999"


class FakeResponse:
    def __init__(self, payload, status: int = 200):
        self._payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("GET", "https://www.googleapis.com/youtube/v3/videos")
            raise httpx.HTTPStatusError(
                "http error",
                request=req,
                response=httpx.Response(self.status_code, request=req, json=self._payload if isinstance(self._payload, dict) else None),
            )

    def json(self):
        return self._payload


class FakeYouTubeClient:
    """Deterministic YouTube Data API v3 fake; records every endpoint, param, and header."""

    def __init__(self, *, channels=None, playlists=None, playlist_items=None, videos=None, error=None, playlist_errors=None):
        self.channels = channels or {}
        self.playlists = playlists or {}
        self.playlist_items = playlist_items or {}
        self.videos = videos or {}
        self.error = error
        self.playlist_errors = playlist_errors or {}
        self.calls: list[tuple[str, dict]] = []
        self.headers_seen: list[dict[str, str]] = []

    def get(self, url: str, *, params: dict, headers: dict | None = None):
        self.calls.append((url, dict(params)))
        self.headers_seen.append(dict(headers or {}))
        if self.error is not None:
            if isinstance(self.error, Exception):
                raise self.error
            return self.error
        if url.endswith("/channels"):
            key = params.get("id") or params.get("forHandle")
            return FakeResponse(self.channels.get(key, {"items": []}))
        if url.endswith("/playlists"):
            return FakeResponse({"items": self.playlists.get(params.get("channelId"), [])})
        if url.endswith("/playlistItems"):
            playlist_id = params.get("playlistId")
            if playlist_id in self.playlist_errors:
                return self.playlist_errors[playlist_id]
            key = (playlist_id, params.get("pageToken"))
            return FakeResponse(self.playlist_items.get(key, {"items": []}))
        if url.endswith("/videos"):
            ids = params.get("id", "").split(",")
            return FakeResponse({"items": [self.videos[i] for i in ids if i in self.videos]})
        raise AssertionError(f"Unexpected endpoint called: {url}")


def _video_item(
    video_id: str,
    title: str,
    *,
    channel_id: str = MIT_ID,
    channel_title: str = "MIT OpenCourseWare",
    license_name: str | None = "creativeCommon",
    privacy: str = "public",
    lang: str = "en-US",
    published_at: str = "2026-12-01T10:00:00Z",
    live_broadcast: str = "none",
    description: str = "University lecture on data structures and binary trees.",
    yt_rating: str | None = None,
) -> dict:
    status = {"privacyStatus": privacy}
    if license_name is not None:
        status["license"] = license_name
    item = {
        "id": video_id,
        "snippet": {
            "channelId": channel_id,
            "channelTitle": channel_title,
            "title": title,
            "description": description,
            "publishedAt": published_at,
            "defaultAudioLanguage": lang,
            "liveBroadcastContent": live_broadcast,
            "tags": ["algorithms", "binary trees"],
        },
        "status": status,
        "contentDetails": {"duration": "PT48M10S"},
    }
    if yt_rating is not None:
        item["contentDetails"]["contentRating"] = {"ytRating": yt_rating}
    return item


def _clear_all_search_env(monkeypatch):
    for name in (
        "YOUTUBE_API_KEY",
        "YOUTUBE_DATA_API_KEY",
        "GOOGLE_API_KEY",
        "WEB_SEARCH_API_KEY",
        "SERPER_API_KEY",
        "BRAVE_SEARCH_API_KEY",
        "TAVILY_API_KEY",
        "SEARCH_API_KEY",
        "WEB_SEARCH_API_URL",
        "SERPER_API_URL",
    ):
        monkeypatch.delenv(name, raising=False)


# --- Allowlist YAML ---------------------------------------------------------------


def test_allowlist_yaml_is_valid_and_marks_unpinned_handles_for_human_check():
    channels = load_channels(YOUTUBE_CHANNELS_FILE)
    assert len(channels) >= 5
    known_subjects = {row["id"] for row in taxonomy_subjects()}
    for ch in channels:
        assert ch.handle or ch.channel_id
        assert set(ch.subjects) <= known_subjects
        if ch.channel_id is None:
            # No repo-verified channel_id yet -> must be flagged for human verification.
            assert ch.verified is False


# --- Connector parsing, cheap quota, handle & id resolution -----------------------


def test_connector_resolves_handle_and_id_parses_metadata_and_uses_cheap_endpoints():
    provider = load_sources().providers["youtube_university"]
    handle_channel = YouTubeChannel(
        name="MIT OpenCourseWare",
        handle="@mitocw",
        institution="MIT",
        level="undergrad",
        language="en",
        subjects=("ds", "ct"),
        verified=True,
    )
    id_channel = YouTubeChannel(
        name="MIT Direct",
        channel_id=MIT_ID,
        institution="MIT",
        level="undergrad",
        language="en",
        subjects=("ai",),
        verified=True,
    )
    client = FakeYouTubeClient(
        channels={
            "mitocw": {
                "items": [
                    {
                        "id": MIT_ID,
                        "contentDetails": {"relatedPlaylists": {"uploads": "UUEBb1b"}},
                    }
                ]
            },
            MIT_ID: {
                "items": [
                    {
                        "id": MIT_ID,
                        "contentDetails": {"relatedPlaylists": {"uploads": "UUEBb1b_ai"}},
                    }
                ]
            },
        },
        playlist_items={
            ("UUEBb1b", None): {
                "items": [
                    {"contentDetails": {"videoId": "vidTree001", "videoPublishedAt": "2026-12-10T00:00:00Z"}},
                    {"contentDetails": {"videoId": "vidOld0001", "videoPublishedAt": "2024-01-01T00:00:00Z"}},
                ],
                "nextPageToken": "page2",
            },
            ("UUEBb1b_ai", None): {
                "items": [
                    {"contentDetails": {"videoId": "vidAI00001", "videoPublishedAt": "2026-12-12T00:00:00Z"}},
                ]
            },
        },
        videos={
            "vidTree001": _video_item(
                "vidTree001",
                "Lecture 5: Binary Trees and Heaps",
                license_name="creativeCommon",
                lang="en-US",
            ),
            "vidOld0001": _video_item(
                "vidOld0001",
                "Old Binary Trees Lecture",
                published_at="2024-01-01T00:00:00Z",
            ),
            "vidAI00001": _video_item(
                "vidAI00001",
                "Artificial Intelligence Search Algorithms",
                license_name="youtube",
                lang="en",
            ),
        },
    )

    secret = "yt-super-secret-key-999"
    connector = YouTubeCatalogConnector(
        provider,
        api_key=secret,
        client=client,
        channels=[handle_channel, id_channel],
    )
    since = datetime(2026, 1, 1, tzinfo=UTC)
    records = list(connector.fetch(["ds.trees", "ai"], since=since))

    assert [r.external_id for r in records] == ["vidTree001", "vidAI00001"]
    tree_rec, ai_rec = records
    assert (tree_rec.provider, tree_rec.format, tree_rec.license, tree_rec.language) == (
        "youtube_university",
        "video",
        "CC-BY-3.0",
        "en",
    )
    assert (ai_rec.provider, ai_rec.license, ai_rec.url) == (
        "youtube_university",
        "ALL-RIGHTS-RESERVED",
        "https://www.youtube.com/watch?v=vidAI00001",
    )
    sources = load_sources()
    assert all(check_record(rec, sources) is None for rec in records)
    # Never leaks API key in URL params, fetched_from, never uses search.list, never requests captions.
    assert all(secret not in rec.fetched_from for rec in records)
    assert all("key" not in params for _, params in client.calls)
    assert all(headers.get("X-Goog-Api-Key") == secret for headers in client.headers_seen)
    endpoints = [url for url, _ in client.calls]
    assert all("search" not in url for url in endpoints)
    assert all("captions" not in str(params) for _, params in client.calls)
    # videos.list omits redundant maxResults and must not request invalid contentRating part.
    video_calls = [params for url, params in client.calls if url.endswith("/videos")]
    assert video_calls and all("maxResults" not in params for params in video_calls)
    assert all("contentRating" not in params["part"] for params in video_calls)
    # Handle resolution used forHandle= without '@', and id lookup used id=.
    channel_calls = [params for url, params in client.calls if url.endswith("/channels")]
    assert channel_calls[0]["forHandle"] == "mitocw"
    assert channel_calls[1]["id"] == MIT_ID
    # Stopped paginating playlistItems when hitting video older than `since`.
    playlist_calls = [params for url, params in client.calls if url.endswith("/playlistItems")]
    assert all("pageToken" not in params for params in playlist_calls)


# --- Licence mapping & visibility filters -----------------------------------------


def test_course_playlist_gives_the_subject_and_descriptions_never_do():
    provider = load_sources().providers["youtube_university"]
    noisy = "Watch more at https://example.com http tcp ip routing internet"
    short = _video_item("vidShort01", "Binary trees in 50 seconds")
    short["contentDetails"]["duration"] = "PT50S"
    client = FakeYouTubeClient(
        channels={MIT_ID: {"items": [{
            "id": MIT_ID, "contentDetails": {"relatedPlaylists": {"uploads": "UPLOADS"}},
        }]}},
        playlists={MIT_ID: [
            {"id": "PLdata", "snippet": {"title": "MIT 6.006 Data Structures, Spring 2020"}},
            {"id": "PLnet", "snippet": {"title": "Computer Networks: TCP/IP"}},
        ]},
        playlist_items={
            ("PLdata", None): {"items": [
                {"contentDetails": {"videoId": "vidLec0009"}},
                {"contentDetails": {"videoId": "vidShort01"}},
            ]},
            ("UPLOADS", None): {"items": [
                {"contentDetails": {"videoId": "vidLec0009"}},
                {"contentDetails": {"videoId": "vidEuclid1"}},
            ]},
        },
        videos={
            "vidLec0009": _video_item("vidLec0009", "Lecture 9: Review", description=noisy),
            "vidEuclid1": _video_item("vidEuclid1", "What was Euclid doing?", description=noisy),
            "vidShort01": short,
        },
    )
    connector = YouTubeCatalogConnector(
        provider, api_key="k", client=client,
        channels=[YouTubeChannel(name="MIT", channel_id=MIT_ID, subjects=("ds",), verified=True)],
    )
    records = list(connector.fetch(["ds", "net"]))
    assert [r.external_id for r in records] == ["vidLec0009"]
    # Auto-inferred keyword tags stay empty on CatalogRecord.subjects (never rule:curated).
    assert records[0].subjects == ()
    assert records[0].description == ""
    from app.catalog.connectors import labels
    assert "ds" in {s.split(".")[0] for s in labels(records[0])}
    assert not any(s.startswith("net") for s in labels(records[0]))

    list(connector.fetch(["ds"]))  # the next syllabus of the same run
    assert sum(url.endswith("/playlists") for url, _ in client.calls) == 1
    # The networking course is outside this channel's subjects, so it is never read.
    assert all(params.get("playlistId") != "PLnet" for _, params in client.calls)


def test_license_mapping_and_visibility_filters():
    provider = load_sources().providers["youtube_university"]
    ch = YouTubeChannel(name="MIT OCW", handle="@mitocw", channel_id=MIT_ID)

    assert map_license("creativeCommon", provider) == "CC-BY-3.0"
    assert map_license("youtube", provider) == "ALL-RIGHTS-RESERVED"
    assert map_license("unknownLicense", provider) is None
    assert map_license(None, provider) is None

    cc = video_record(provider, _video_item("vidCC1234", "Binary Trees", license_name="creativeCommon"), ch, allowed_channel_id=MIT_ID)
    std = video_record(provider, _video_item("vidYT1234", "Binary Trees", license_name="youtube"), ch, allowed_channel_id=MIT_ID)
    unlicensed = video_record(provider, _video_item("vidNoLic1", "Binary Trees", license_name=None), ch, allowed_channel_id=MIT_ID)
    assert cc is not None and cc.license == "CC-BY-3.0"
    assert std is not None and std.license == "ALL-RIGHTS-RESERVED"
    assert unlicensed is not None and unlicensed.license is None
    assert check_record(unlicensed, load_sources()) is None  # waits for review (per_item)

    # Non-public, live/upcoming broadcasts, and age-restricted videos are rejected.
    assert video_record(provider, _video_item("vidPriv01", "Private", privacy="private"), ch, allowed_channel_id=MIT_ID) is None
    assert video_record(provider, _video_item("vidLive01", "Live Q&A", live_broadcast="live"), ch, allowed_channel_id=MIT_ID) is None
    assert video_record(provider, _video_item("vidUpcm01", "Upcoming", live_broadcast="upcoming"), ch, allowed_channel_id=MIT_ID) is None
    assert video_record(provider, _video_item("vidAgeR01", "Age restricted", yt_rating="ytAgeRestricted"), ch, allowed_channel_id=MIT_ID) is None


# --- Allowlist rejects other channels ---------------------------------------------


def test_allowlist_rejects_videos_from_other_channels():
    provider = load_sources().providers["youtube_university"]
    ch = YouTubeChannel(name="MIT OCW", channel_id=MIT_ID, subjects=("ds",), verified=True)

    # Direct record parsing rejects mismatched channelId.
    spoofed = _video_item("vidSpoof1", "Binary Trees Tutorial", channel_id=OTHER_ID)
    assert video_record(provider, spoofed, ch, allowed_channel_id=MIT_ID) is None

    # Full connector skips spoofed channel videos while keeping allowlisted ones.
    client = FakeYouTubeClient(
        channels={
            MIT_ID: {
                "items": [{"id": MIT_ID, "contentDetails": {"relatedPlaylists": {"uploads": "UU_mit"}}}]
            }
        },
        playlist_items={
            ("UU_mit", None): {
                "items": [
                    {"contentDetails": {"videoId": "vidGood01"}},
                    {"contentDetails": {"videoId": "vidSpoof1"}},
                ]
            }
        },
        videos={
            "vidGood01": _video_item("vidGood01", "Binary Trees Lecture", channel_id=MIT_ID),
            "vidSpoof1": spoofed,
        },
    )
    connector = YouTubeCatalogConnector(provider, api_key="k", client=client, channels=[ch])
    records = list(connector.fetch(["ds.trees"]))
    assert [r.external_id for r in records] == ["vidGood01"]


# --- Quota / 403 / HTTP errors ----------------------------------------------------


@pytest.mark.parametrize(
    ("error_reply", "expected_reason"),
    [
        (
            FakeResponse(
                {"error": {"code": 403, "errors": [{"reason": "quotaExceeded"}]}},
                status=403,
            ),
            "quota_exceeded",
        ),
        (
            FakeResponse({"error": {"code": 403, "errors": [{"reason": "forbidden"}]}}, status=403),
            "api_403",
        ),
        (FakeResponse({}, status=500), "api_500"),
        (FakeResponse(["not-a-dict"], status=200), "bad_api_response"),
    ],
)
def test_quota_and_403_errors_raise_secret_free_connector_error(error_reply, expected_reason):
    provider = load_sources().providers["youtube_university"]
    ch = YouTubeChannel(name="MIT OCW", channel_id=MIT_ID, subjects=("ds",), verified=True)
    secret = "secret-yt-key-do-not-leak"
    connector = YouTubeCatalogConnector(
        provider,
        api_key=secret,
        client=FakeYouTubeClient(error=error_reply),
        channels=[ch],
    )
    with pytest.raises(ConnectorError) as exc:
        list(connector.fetch(["ds.trees"]))
    assert exc.value.reason == expected_reason
    assert secret not in str(exc.value)


# --- Missing key skips cleanly ----------------------------------------------------


def test_missing_key_skips_cleanly_without_http_calls_even_when_google_api_key_set(
    app, client, monkeypatch, caplog
):
    _clear_all_search_env(monkeypatch)
    monkeypatch.setenv("GOOGLE_API_KEY", "gemini-key-not-youtube")

    fake_http = FakeYouTubeClient()
    provider = load_sources().providers["youtube_university"]
    connector = YouTubeCatalogConnector(
        provider,
        client=fake_http,
        channels=[YouTubeChannel(name="MIT OCW", channel_id=MIT_ID, subjects=("ds",), verified=True)],
    )
    with (
        caplog.at_level(logging.INFO, logger="app.catalog.connectors.youtube"),
        app.state.database.sessions() as db,
    ):
        report = ingest(db, connector, ["ds.trees"], now=NOW)

    assert fake_http.calls == []
    assert report.error is None
    assert report.records == 0
    assert report.skipped == {"missing_api_key": 1}
    assert any("youtube_university skipped" in rec.message for rec in caplog.records)
    assert all("gemini-key-not-youtube" not in rec.message for rec in caplog.records)


# --- Registration, DB upsert, verification, jobs ----------------------------------


def test_connector_registration_upsert_verification_and_jobs(app, client, clock, monkeypatch):
    _clear_all_search_env(monkeypatch)
    sources = load_sources()
    assert "youtube_university" in KEYED_CONNECTORS

    # Respects ADR 004 automated=False guard.
    locked = replace(sources.providers["youtube_university"], automated=False)
    blocked = replace(sources, providers={**sources.providers, "youtube_university": locked})
    with pytest.raises(ConnectorError, match="not_automatable_youtube_university"):
        build_connectors(Pages(), ["youtube_university"], blocked)

    [built] = build_connectors(Pages(), ["youtube_university"], sources)
    assert isinstance(built, YouTubeCatalogConnector)

    # Upsert idempotently, refresh ingested_at on later re-ingest, and verify via verify_resource.
    ch = YouTubeChannel(name="MIT OCW", channel_id=MIT_ID, subjects=("ds",), verified=True)
    fake_http = FakeYouTubeClient(
        channels={
            MIT_ID: {"items": [{"id": MIT_ID, "contentDetails": {"relatedPlaylists": {"uploads": "UU1"}}}]}
        },
        playlist_items={("UU1", None): {"items": [{"contentDetails": {"videoId": "vidTree99"}}]}},
        videos={"vidTree99": _video_item("vidTree99", "Binary Search Trees Lecture")},
    )
    connector = YouTubeCatalogConnector(
        sources.providers["youtube_university"],
        api_key="yt-test-key",
        client=fake_http,
        channels=[ch],
    )
    with app.state.database.sessions() as db:
        records = list(connector.fetch(["ds.trees"]))
        first = upsert_records(db, records, connector="youtube_university", now=clock[0])
        later = clock[0] + timedelta(days=15)
        second = upsert_records(db, records, connector="youtube_university", now=later)
        db.commit()
        row = db.scalar(select(Resource).where(Resource.source_connector == "youtube_university"))
        assert row is not None
        assert first.created == {"courses": 1, "resources": 1}
        assert not second.created and second.updated == 0
        # Refreshed within 30 days (YouTube Developer Policies III.E.4).
        ingested = row.ingested_at if row.ingested_at.tzinfo else row.ingested_at.replace(tzinfo=UTC)
        assert ingested == later

        # Verify through the real verification pipeline (fetch + domain + license + metadata).
        verdict = catalog_verification.verify_resource(
            db, row.id, later, fetcher=Pages(page(row.url)), sources=sources
        )
        db.commit()
        db.refresh(row)
        assert verdict == "verified"
        assert row.verification_status == "verified"

    # catalog_jobs schedules youtube_university only when YOUTUBE_API_KEY is set.
    assert "youtube_university" not in catalog_jobs.active_connectors()
    monkeypatch.setenv("YOUTUBE_API_KEY", "yt-test-key")
    assert "youtube_university" in catalog_jobs.active_connectors()
    with app.state.database.sessions() as db:
        catalog_jobs.schedule_nightly(db, clock[0])
        db.commit()
        keys = set(db.scalars(select(Job.dedupe_key).where(Job.kind == catalog_jobs.INGEST)))
    assert any(k.startswith("ingest_catalog:youtube_university:") for k in keys)


# --- Provider health & secret safety ----------------------------------------------


def test_catalog_health_reports_provider_status_without_leaking_keys(
    app, client, clock, monkeypatch, caplog
):
    _clear_all_search_env(monkeypatch)
    status_off = catalog_health.provider_status()
    assert status_off["catalog"]["configured"] is True
    assert status_off["wikipedia"]["configured"] is True
    assert status_off["mit_ocw"]["configured"] is True
    assert status_off["web"]["configured"] is False
    assert status_off["youtube"]["configured"] is False
    assert status_off["youtube_university"]["configured"] is False

    # GOOGLE_API_KEY alone must NOT flip youtube/youtube_university to configured.
    monkeypatch.setenv("GOOGLE_API_KEY", "gemini-secret-xyz")
    status_google = catalog_health.provider_status()
    assert status_google["youtube"]["configured"] is False
    assert status_google["youtube_university"]["configured"] is False

    # SEARCH_API_KEY activates web; YOUTUBE_API_KEY activates youtube + youtube_university.
    web_secret = "serper-secret-value-123"
    yt_secret = "yt-secret-value-456"
    monkeypatch.setenv("SEARCH_API_KEY", web_secret)
    monkeypatch.setenv("YOUTUBE_API_KEY", yt_secret)

    with (
        caplog.at_level(logging.INFO, logger="assistant.backend.catalog_health"),
        app.state.database.sessions() as db,
    ):
        health = catalog_health.catalog_health(db, now=clock[0], days=7)

    assert health["providers"]["web"]["configured"] is True
    assert health["providers"]["youtube"]["configured"] is True
    assert health["providers"]["youtube_university"]["configured"] is True
    # GET /catalog/health is pure (no INFO log side-effect).
    assert not any("catalog_providers" in rec.message for rec in caplog.records)
    # Secrets never appear anywhere in the health payload or log output.
    payload_text = str(health)
    with caplog.at_level(logging.INFO, logger="assistant.backend.catalog_health"):
        catalog_health.log_provider_status()
    log_text = "\n".join(rec.message for rec in caplog.records)
    assert "catalog_providers" in log_text
    assert "web=yes" in log_text and "youtube=yes" in log_text and "youtube_university=yes" in log_text
    for secret in (web_secret, yt_secret, "gemini-secret-xyz"):
        assert secret not in payload_text
        assert secret not in log_text

    # Settings.from_env picks up canonical & alias variables consistently.
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "canonical-web-key")
    monkeypatch.setenv("WEB_SEARCH_API_URL", "https://custom.serper.test/search")
    settings = Settings.from_env()
    assert settings.youtube_api_key == yt_secret
    assert settings.web_search_api_key == "canonical-web-key"
    assert settings.web_search_api_url == "https://custom.serper.test/search"
    assert settings.search_api_key == web_secret


# --- Compose & env file consistency -----------------------------------------------


def test_compose_and_env_files_wire_search_keys_consistently_without_duplicates():
    required = {"YOUTUBE_API_KEY", "WEB_SEARCH_API_KEY", "WEB_SEARCH_API_URL"}

    for env_path in (ROOT / ".env.example", ROOT / "deploy/env.production.example"):
        names = re.findall(r"^([A-Z0-9_]+)=", env_path.read_text(encoding="utf-8"), flags=re.MULTILINE)
        assert len(names) == len(set(names)), f"Duplicate env keys in {env_path.name}"
        assert required <= set(names), f"Missing keys in {env_path.name}"

    for compose_path in (ROOT / "docker-compose.yml", ROOT / "deploy/docker-compose.prod.yml"):
        data = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
        for service in ("api", "worker"):
            env_map = data["services"][service]["environment"]
            assert required <= set(env_map), (compose_path.name, service)


def test_live_search_reads_full_descriptions_and_drops_shorts():
    from app.search.youtube import YouTubeSearch

    class Client:
        def __init__(self, details):
            self.details = details

        def get(self, url, *, params, headers=None):
            if url.endswith("/videos"):
                if isinstance(self.details, Exception):
                    raise self.details
                return FakeResponse({"items": self.details})
            return FakeResponse({"items": [
                {"id": {"videoId": i}, "snippet": {"title": f"Heaps {i}", "description": "Cut ..."}}
                for i in ("vidLong001", "vidShort01")
            ]})

    def detail(video_id, duration):
        return {
            "id": video_id,
            "snippet": {"description": "Insert and extract-min step by step. https://a.example/x"},
            "contentDetails": {"duration": duration},
        }

    details = [detail("vidLong001", "PT12M"), detail("vidShort01", "PT45S")]
    found = YouTubeSearch("k", client=Client(details)).search("heaps")
    assert [(c.title, c.snippet) for c in found] == [
        ("Heaps vidLong001", "Insert and extract-min step by step.")
    ]
    # Safe/K-12 searches fail closed when videos.list fails; non-safe keeps search results.
    assert YouTubeSearch("k", client=Client(RuntimeError("down"))).search("heaps", safe=True) == []
    found = YouTubeSearch("k", client=Client(RuntimeError("down"))).search("heaps", safe=False)
    assert [c.snippet for c in found] == ["Cut ...", "Cut ..."]


def test_youtube_client_never_leaks_key_in_httpx_logs_urls_or_error_cause(caplog):
    from app.search.youtube_client import YouTubeAPIError, youtube_get

    secret = "yt-secret-header-only-987654"
    seen: list[httpx.Request] = []

    def ok_handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"items": []})

    with (
        caplog.at_level(logging.INFO, logger="httpx"),
        httpx.Client(transport=httpx.MockTransport(ok_handler)) as client,
    ):
        payload = youtube_get(
            "https://www.googleapis.com/youtube/v3/videos",
            api_key=secret,
            params={"part": "snippet", "id": "vid12345"},
            client=client,
            retry_delays=(),
        )
    assert payload == {"items": []}
    assert len(seen) == 1
    assert "key" not in seen[0].url.params
    assert seen[0].headers["x-goog-api-key"] == secret
    assert secret not in str(seen[0].url)
    assert all(secret not in rec.getMessage() for rec in caplog.records)

    def err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": {"message": "boom"}})

    caplog.clear()
    with (
        caplog.at_level(logging.INFO, logger="httpx"),
        httpx.Client(transport=httpx.MockTransport(err_handler)) as client,
        pytest.raises(YouTubeAPIError) as exc_info,
    ):
        youtube_get(
            "https://www.googleapis.com/youtube/v3/videos",
            api_key=secret,
            params={"part": "snippet", "id": "vid12345"},
            client=client,
            retry_delays=(),
        )
    assert exc_info.value.reason == "http_500"
    assert exc_info.value.__cause__ is None
    assert secret not in str(exc_info.value)
    assert all(secret not in rec.getMessage() for rec in caplog.records)


def test_connector_skips_unverified_channels_and_isolates_playlist_404(caplog):
    provider = load_sources().providers["youtube_university"]
    unverified = YouTubeChannel(
        name="Unverified Uni", channel_id=MIT_ID, subjects=("ds",), verified=False
    )
    verified = YouTubeChannel(
        name="Verified Uni", channel_id=MIT_ID, subjects=("ds",), verified=True
    )
    fake_http = FakeYouTubeClient(
        channels={
            MIT_ID: {"items": [{"id": MIT_ID, "contentDetails": {"relatedPlaylists": {"uploads": "UU_ok"}}}]}
        },
        playlists={
            MIT_ID: [
                {"id": "PLmissing", "snippet": {"title": "Data Structures Missing"}},
                {"id": "PLgood", "snippet": {"title": "Data Structures Good"}},
            ]
        },
        playlist_errors={"PLmissing": FakeResponse({"error": {"code": 404}}, status=404)},
        playlist_items={
            ("PLgood", None): {"items": [{"contentDetails": {"videoId": "vidGood01"}}]},
            ("UU_ok", None): {"items": [{"contentDetails": {"videoId": "vidUp0001"}}]},
        },
        videos={
            "vidGood01": _video_item("vidGood01", "Binary Trees Lecture"),
            "vidUp0001": _video_item("vidUp0001", "Heaps Lecture"),
        },
    )
    with caplog.at_level(logging.WARNING, logger="app.catalog.connectors.youtube"):
        connector = YouTubeCatalogConnector(
            provider, api_key="k", client=fake_http, channels=[unverified, verified]
        )
        records = list(connector.fetch(["ds"]))
    assert [r.external_id for r in records] == ["vidGood01", "vidUp0001"]
    assert any("skipping unverified channel" in rec.message for rec in caplog.records)
    assert any("playlist returned 404" in rec.message for rec in caplog.records)


def test_load_channels_warns_on_malformed_entries_and_rejects_bool_max_videos(tmp_path, caplog):
    yaml_file = tmp_path / "channels.yaml"
    yaml_file.write_text(
        yaml.safe_dump({
            "channels": [
                "not-a-dict",
                {"name": "Missing both"},
                {"name": "Bad id", "channel_id": "BAD"},
                {
                    "name": "ValidBool",
                    "channel_id": MIT_ID,
                    "subjects": ["ds"],
                    "verified": True,
                    "max_videos": True,
                },
            ]
        }),
        encoding="utf-8",
    )
    with caplog.at_level(logging.WARNING, logger="app.catalog.connectors.youtube"):
        loaded = load_channels(yaml_file)
    assert len(loaded) == 1
    assert loaded[0].name == "ValidBool"
    assert loaded[0].max_videos == 50  # bool rejected, default used
    assert sum("allowlist skipped" in rec.message for rec in caplog.records) == 3


def test_youtube_pagination_stops_on_repeated_page_token_and_page_cap():
    from app.catalog.connectors.youtube import MAX_LIST_PAGES

    class LoopingClient:
        def __init__(self):
            self.playlist_calls = 0
            self.item_calls = 0

        def get(self, url, *, params, headers=None):
            if url.endswith("/channels"):
                return FakeResponse({
                    "items": [{"id": MIT_ID, "contentDetails": {"relatedPlaylists": {"uploads": "UU_loop"}}}]
                })
            if url.endswith("/playlists"):
                self.playlist_calls += 1
                return FakeResponse({
                    "items": [{"id": f"PL{self.playlist_calls}", "snippet": {"title": "Unrelated"}}],
                    "nextPageToken": "tok_repeat",
                })
            if url.endswith("/playlistItems"):
                self.item_calls += 1
                return FakeResponse({
                    "items": [{"contentDetails": {"videoId": f"vidLoop{self.item_calls:03d}"}}],
                    "nextPageToken": "same_token",
                })
            if url.endswith("/videos"):
                return FakeResponse({"items": []})
            raise AssertionError(url)

    provider = load_sources().providers["youtube_university"]
    ch = YouTubeChannel(name="Loop Uni", channel_id=MIT_ID, subjects=("ds",), verified=True)
    loop_client = LoopingClient()
    connector = YouTubeCatalogConnector(provider, api_key="k", client=loop_client, channels=[ch])
    list(connector.fetch(["ds"]))
    assert loop_client.playlist_calls == 2
    assert loop_client.item_calls == 2

    class EndlessPlaylistsClient(LoopingClient):
        def get(self, url, *, params, headers=None):
            if url.endswith("/playlists"):
                self.playlist_calls += 1
                return FakeResponse({
                    "items": [{"id": f"PL{self.playlist_calls}", "snippet": {"title": "Other"}}],
                    "nextPageToken": f"tok_{self.playlist_calls}",
                })
            return super().get(url, params=params, headers=headers)

    endless_client = EndlessPlaylistsClient()
    connector2 = YouTubeCatalogConnector(provider, api_key="k", client=endless_client, channels=[ch])
    list(connector2.fetch(["ds"]))
    assert endless_client.playlist_calls == MAX_LIST_PAGES
