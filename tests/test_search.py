"""Search providers, PII filtering, fallback, and ``search_runs`` tests (#61)."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from app.db import get_engine, get_session, init_db
from app.search.base import Candidate, SearchProvider
from app.search.catalog import CatalogSearch
from app.search.fake import FakeSearch
from app.search.pii_filter import contains_pii, filter_pii
from app.search.service import SearchService, canonical_url, generate_queries
from app.search.web import WebSearch
from app.search.youtube import YouTubeSearch

VIETNAMESE = re.compile(
    r"[ăâđêôơưàáảãạằắẳẵặầấẩẫậèéẻẽẹềếểễệìíỉĩịòóỏõọồốổỗộờớởỡợùúủũụừứửữựỳýỷỹỵ]",
    re.IGNORECASE,
)
ENGLISH = re.compile(
    r"\b(?:lecture|notes|tutorial|video|worked|examples|filetype)\b",
    re.IGNORECASE,
)
FORMAT = re.compile(r"filetype|pdf|video", re.IGNORECASE)


def _catalog_yaml() -> str:
    return """\
resources:
  - title: "Problem framing and the solution ladder"
    url: "https://example.test/problem-framing"
    kind: article
    lang: en
    snippet: "Lecture notes for CSC10014."
    tags: [problem framing, solution ladder, CSC10014, lecture notes]
  - title: "Problem framing video"
    url: "https://example.test/problem-framing-video"
    kind: video
    lang: en
    snippet: "A short lecture video."
    tags: [problem framing, CSC10014, lecture video]
"""


@pytest.fixture
def catalog_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "catalog"
    directory.mkdir()
    (directory / "resources.yaml").write_text(_catalog_yaml(), encoding="utf-8")
    return directory


class RecordingSearch(SearchProvider):
    """Capture exactly what the service would send to an external provider."""

    name = "recording"

    def __init__(
        self,
        *,
        results: list[Candidate] | None = None,
        error: Exception | None = None,
        name: str = "recording",
    ):
        self.name = name
        self.results = results or []
        self.error = error
        self.queries: list[str] = []

    def search(
        self,
        query: str,
        *,
        lang: str = "vi",
        kind: str | None = None,
        safe: bool = True,
    ) -> list[Candidate]:
        self.queries.append(query)
        if self.error is not None:
            raise self.error
        return list(self.results)


def test_catalog_reads_yaml_and_matches_both_languages(catalog_dir: Path):
    catalog = CatalogSearch(catalog_dir)
    results = catalog.search("Problem framing CSC10014 lecture notes filetype:pdf")
    assert results[0].title == "Problem framing and the solution ladder"
    assert {candidate.provider for candidate in results} == {"catalog"}

    videos = catalog.search("Problem framing", kind="video")
    assert [candidate.kind for candidate in videos] == ["video"]

    vietnamese = catalog.search("Problem framing bài giảng")
    assert vietnamese, "accent-insensitive Vietnamese matching should still work"


def test_generate_queries_has_vietnamese_english_and_format():
    queries = generate_queries("Problem framing", "CSC10014")
    assert 3 <= len(queries) <= 5
    assert any(VIETNAMESE.search(query) for query in queries)
    assert any(ENGLISH.search(query) for query in queries)
    assert any(FORMAT.search(query) for query in queries)


@pytest.mark.parametrize(
    ("raw", "secret"),
    [
        ("Liên hệ a.student+test@hcmut.edu.vn để biết thêm", "a.student+test@hcmut.edu.vn"),
        ("Hotline: 090 123 4567", "090 123 4567"),
        ("Hotline: +84 90 123 4567", "+84 90 123 4567"),
        ("MSSV: 20521234", "20521234"),
        ("Student ID: 2112345", "2112345"),
        ("Giảng viên: ThS. Nguyễn Văn An", "Nguyễn Văn An"),
        ("GVHD: PGS.TS. Trần Thị Bích Ngọc", "Trần Thị Bích Ngọc"),
        ("Sinh viên thực hiện: Lê Hoàng Dũng", "Lê Hoàng Dũng"),
        ("Họ và tên: Phạm Minh Châu", "Phạm Minh Châu"),
        ("Tên SV: Nguyễn Văn An", "Nguyễn Văn An"),
        ("Tên GV: Nguyễn Văn An", "Nguyễn Văn An"),
        ("Họ tên sinh viên: Trần Thị Bích Ngọc", "Trần Thị Bích Ngọc"),
        ("Thầy Đỗ Quang Huy hướng dẫn", "Đỗ Quang Huy"),
        ("Nguyễn Văn An là giảng viên phụ trách", "Nguyễn Văn An"),
        ("| Giảng viên | Nguyễn Văn An |", "Nguyễn Văn An"),
        ("Do Van An is the instructor", "Do Van An"),
        ("NGUYEN VAN AN teaches the course", "NGUYEN VAN AN"),
    ],
)
def test_filter_pii_masks_each_kind(raw: str, secret: str):
    filtered = filter_pii(raw)
    assert secret not in filtered
    assert contains_pii(raw)
    assert not contains_pii(filtered)


def test_youtube_500_and_quota_return_empty_lists():
    for status in (500, 429):
        transport = httpx.MockTransport(
            lambda request, code=status: httpx.Response(code)
        )
        with httpx.Client(transport=transport) as client:
            provider = YouTubeSearch(api_key="test-key", client=client)
            assert provider.search("problem framing") == []
            assert provider.last_error == f"http_{status}"


def test_web_500_and_quota_return_empty_lists():
    for status in (500, 429):
        transport = httpx.MockTransport(
            lambda request, code=status: httpx.Response(code)
        )
        with httpx.Client(transport=transport) as client:
            provider = WebSearch(api_key="test-key", client=client)
            assert provider.search("problem framing") == []
            assert provider.last_error == f"http_{status}"


def test_youtube_parses_a_video_search_response():
    payload = {
        "items": [
            {
                "id": {"videoId": "abc123"},
                "snippet": {
                    "title": "Problem framing lecture",
                    "description": "A lecture about <b>framing</b> problems.",
                },
            }
        ]
    }
    def handler(request: httpx.Request) -> httpx.Response:
        if "/videos" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "abc123",
                            "snippet": {"description": "A lecture about framing problems."},
                            "contentDetails": {"duration": "PT20M"},
                        }
                    ]
                },
            )
        return httpx.Response(200, json=payload)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        results = YouTubeSearch(api_key="test-key", client=client).search(
            "problem framing", lang="en"
        )
    assert results == [
        Candidate(
            url="https://www.youtube.com/watch?v=abc123",
            title="Problem framing lecture",
            provider="youtube",
            kind="video",
            lang="en",
            snippet="A lecture about framing problems.",
        )
    ]


def test_web_parses_serper_response():
    payload = {
        "organic": [
            {
                "link": "https://example.test/notes",
                "title": "Problem framing notes",
                "snippet": "Worked examples.",
            }
        ]
    }
    def handler(request: httpx.Request) -> httpx.Response:
        if "/videos" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "abc123",
                            "snippet": {"description": "A lecture about framing problems."},
                            "contentDetails": {"duration": "PT20M"},
                        }
                    ]
                },
            )
        return httpx.Response(200, json=payload)

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        results = WebSearch(api_key="test-key", client=client).search(
            "problem framing", lang="en"
        )
    assert results[0].url == "https://example.test/notes"
    assert results[0].provider == "web"
    assert results[0].kind == "article"


def test_external_failure_still_returns_catalog_results(catalog_dir: Path):
    catalog = CatalogSearch(catalog_dir)
    youtube = RecordingSearch(error=RuntimeError("HTTP 500"), name="youtube")
    web = RecordingSearch(error=RuntimeError("quota exceeded"), name="web")
    service = SearchService([youtube, catalog, web], max_results=10)

    results = service.search("Problem framing", "CSC10014")

    assert results
    assert {candidate.provider for candidate in results} == {"catalog"}
    assert service.last_errors == {
        "youtube": "RuntimeError",
        "web": "RuntimeError",
    }
    assert service.last_runs
    assert any(run.status == "error" for run in service.last_runs)


def test_media_query_uses_only_pii_filtered_queries():
    syllabus = (
        "Giảng viên: ThS. Nguyễn Văn An (an.nguyen@hcmut.edu.vn, 090 123 4567)\n"
        "Sinh viên: Lê Hoàng Dũng - MSSV: 20521234 - dung.le@hcmut.edu.vn"
    )
    recorder = RecordingSearch(name="youtube")
    service = SearchService([recorder], max_results=100)

    service.search(syllabus, "CSC10014")

    assert recorder.queries
    for query in recorder.queries:
        assert "Nguyễn Văn An" not in query
        assert "Lê Hoàng Dũng" not in query
        assert "an.nguyen@hcmut.edu.vn" not in query
        assert "dung.le@hcmut.edu.vn" not in query
        assert "20521234" not in query
        assert "090 123 4567" not in query
        assert filter_pii(query) == query


def test_ten_pii_syllabi_produce_zero_pii_queries():
    syllabi = [
        (
            f"Giảng viên: ThS. Nguyễn Văn An\n"
            f"Email: an.nguyen{i}@hcmut.edu.vn\n"
            f"MSSV: 2052123{i}\n"
            f"Hotline: 090 123 45{60 + i:02d}"
        )
        for i in range(10)
    ]
    names = ["Nguyễn Văn An"]
    emails = [f"an.nguyen{i}@hcmut.edu.vn" for i in range(10)]
    ids = [f"2052123{i}" for i in range(10)]
    phones = [f"090 123 45{60 + i:02d}" for i in range(10)]

    recorder = RecordingSearch(name="external")
    service = SearchService([recorder], max_results=100)
    for syllabus in syllabi:
        service.search(syllabus, "CSC10014")

    external_queries = recorder.queries
    assert len(external_queries) == 50
    for query in external_queries:
        for secret in (*names, *emails, *ids, *phones):
            assert secret not in query
        assert filter_pii(query) == query


def test_search_runs_records_only_filtered_query(tmp_path: Path):
    url = f"sqlite:///{(tmp_path / 'search.db').as_posix()}"
    init_db(database_url=url, reset=True)
    session = get_session(url)
    try:
        session.execute(
            text(
                "INSERT INTO users (id, email, password_hash) "
                "VALUES (:id, :email, :password_hash)"
            ),
            {"id": "u_1", "email": "u1@example.com", "password_hash": "x"},
        )
        catalog = CatalogSearch(tmp_path / "catalog")
        catalog.directory.mkdir()
        (catalog.directory / "resources.yaml").write_text(
            _catalog_yaml(), encoding="utf-8"
        )
        external = RecordingSearch(error=RuntimeError("quota"), name="youtube")
        service = SearchService([catalog, external], max_results=10)

        service.search(
            "Problem framing - GV: Nguyễn Văn An - MSSV: 20521234",
            "CSC10014",
            session=session,
            user_id="u_1",
        )
        session.commit()

        rows = session.execute(
            text("SELECT query, provider, status, results_count FROM search_runs")
        ).all()
        assert rows
        assert any(row[1] == "catalog" and row[2] == "ok" for row in rows)
        assert any(row[1] == "youtube" and row[2] == "error" for row in rows)
        for row in rows:
            assert "Nguyễn Văn An" not in row[0]
            assert "20521234" not in row[0]
            assert filter_pii(row[0]) == row[0]
    finally:
        session.close()
        get_engine(url).dispose()


def test_fake_search_is_offline_and_deterministic():
    provider = FakeSearch()
    first = provider.search("anything", lang="vi")
    second = provider.search("anything", lang="vi")
    assert first == second
    assert first
    assert provider.calls == 2


def _resource(title: str, url: str, *, kind: str = "article", snippet: str = "",
              tags: str = "[]") -> str:
    return (f'  - {{title: "{title}", url: "{url}", kind: {kind}, lang: en, '
            f'snippet: "{snippet}", tags: {tags}}}\n')


def test_catalog_tag_match_outranks_snippet_match(tmp_path: Path):
    # Before #236 both scored +1 and "Alpha" won on the title tiebreak.
    (tmp_path / "resources.yaml").write_text(
        "resources:\n"
        + _resource("Alpha notes", "https://a.test/1", snippet="Covers recursion.")
        + _resource("Beta notes", "https://b.test/1", tags="[recursion basics]"),
        encoding="utf-8",
    )
    results = CatalogSearch(tmp_path).search("recursion", lang="en")
    assert [r.title for r in results] == ["Beta notes", "Alpha notes"]


def test_broken_yaml_file_is_skipped_and_reported(tmp_path: Path):
    (tmp_path / "a_broken.yaml").write_text("resources: [unclosed\n", encoding="utf-8")
    (tmp_path / "b_good.yaml").write_text(
        "resources:\n" + _resource("Recursion", "https://good.test/r"), encoding="utf-8"
    )
    catalog = CatalogSearch(tmp_path)
    assert [r.url for r in catalog.search("recursion", lang="en")] == ["https://good.test/r"]
    assert catalog.last_error is not None
    assert catalog.last_error.startswith("a_broken.yaml: ")


def test_catalog_empty_query_filters_kind_dedupes_urls_and_caps_results(tmp_path: Path):
    (tmp_path / "a.yaml").write_text(
        "resources:\n"
        + _resource("Video one", "https://v.test/1", kind="video")
        + _resource("Video two", "https://v.test/2", kind="video")
        + _resource("Reading", "https://r.test/1"),
        encoding="utf-8",
    )
    (tmp_path / "b.yaml").write_text(
        "resources:\n" + _resource("Video one again", "https://v.test/1", kind="video"),
        encoding="utf-8",
    )
    every = CatalogSearch(tmp_path, max_results=10).search("", kind="video", lang="en")
    assert sorted(r.url for r in every) == ["https://v.test/1", "https://v.test/2"]
    assert len(CatalogSearch(tmp_path, max_results=1).search("", kind="video")) == 1


def test_youtube_short_link_dedupes_with_its_watch_url():
    assert canonical_url("https://youtu.be/abc123/") == "https://www.youtube.com/watch?v=abc123"
    same = [
        Candidate("https://youtu.be/abc123", "Short", "youtube", "video", "en"),
        Candidate("https://www.youtube.com/watch?v=abc123", "Watch", "youtube", "video", "en"),
    ]
    service = SearchService([RecordingSearch(results=same, name="youtube")], max_results=10)
    assert [c.title for c in service.search(queries=["recursion"])] == ["Short"]


def test_provider_returning_non_list_is_an_error_not_a_crash(catalog_dir: Path):
    class TupleSearch(RecordingSearch):
        def search(self, query, **kwargs):  # type: ignore[override]
            return tuple(super().search(query, **kwargs))

    service = SearchService([CatalogSearch(catalog_dir), TupleSearch(name="odd")],
                            max_results=10)
    results = service.search(queries=["problem framing"])
    assert results and {c.provider for c in results} == {"catalog"}
    assert service.last_errors == {"odd": "TypeError"}


def test_search_run_recording_failure_keeps_results(catalog_dir: Path):
    def broken_recorder(run):
        raise RuntimeError("database is down")

    service = SearchService([CatalogSearch(catalog_dir)], max_results=10)
    results = service.search(queries=["problem framing"], record_run=broken_recorder)
    assert results
    assert service.last_record_error == "RuntimeError"


def test_web_search_error_fallback_headers_and_payload_shapes(monkeypatch):
    import httpx

    from app.search.web import WebSearch

    for name in (
        "WEB_SEARCH_API_KEY",
        "SERPER_API_KEY",
        "BRAVE_SEARCH_API_KEY",
        "TAVILY_API_KEY",
        "SEARCH_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    # Skips unsupported kind, blank query, and missing key
    no_key = WebSearch(max_results=2)
    assert no_key.search("graphs", kind="video") == []
    assert no_key.search("   ") == []
    assert no_key.search("graphs") == []
    assert no_key.last_error == "missing_api_key"

    # Env var fallback + endpoint-specific auth headers + nested web.results + cap
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "env-brave-key")
    seen_headers = []

    class FakeResp:
        def __init__(self, payload, status=200):
            self._payload = payload
            self._status = status

        def raise_for_status(self):
            if self._status >= 400:
                req = httpx.Request("POST", "https://api.search.brave.com/res/v1/web/search")
                raise httpx.HTTPStatusError("err", request=req, response=httpx.Response(self._status, request=req))

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, resp):
            self.resp = resp

        def post(self, url, json, headers):
            seen_headers.append((url, headers))
            if isinstance(self.resp, Exception):
                raise self.resp
            return self.resp

    brave = WebSearch(
        endpoint="https://api.search.brave.com/res/v1/web/search",
        client=FakeClient(
            FakeResp(
                {
                    "web": {
                        "results": [
                            "ignore-non-dict",
                            {"url": "https://a.edu/1", "title": "First"},
                            {"url": "https://a.edu/1", "title": "Dup"},
                            {"url": "", "title": "Missing URL"},
                            {"url": "https://a.edu/2", "title": "Second"},
                            {"url": "https://a.edu/3", "title": "Third"},
                        ]
                    }
                }
            )
        ),
        max_results=2,
    )
    res = brave.search("graphs", lang="en")
    assert [c.url for c in res] == ["https://a.edu/1", "https://a.edu/2"]
    assert seen_headers[-1][1]["X-Subscription-Token"] == "env-brave-key"

    tavily = WebSearch(
        api_key="tav-key",
        endpoint="https://api.tavily.com/search",
        client=FakeClient(FakeResp([{"href": "https://t.edu/1", "name": "Tavily Hit"}])),
    )
    assert [c.title for c in tavily.search("graphs")] == ["Tavily Hit"]
    assert seen_headers[-1][1]["Authorization"] == "Bearer tav-key"

    # Non-dict / non-list payload returns [] cleanly; network error sets last_error
    odd = WebSearch(api_key="k", client=FakeClient(FakeResp("unexpected")))
    assert odd.search("graphs") == []
    broken = WebSearch(api_key="k", client=FakeClient(httpx.ReadTimeout("timeout")))
    assert broken.search("graphs") == []
    assert broken.last_error == "timeout"


def test_youtube_search_error_fallback_and_payload_shapes(monkeypatch):
    import httpx

    from app.search.youtube import YouTubeSearch

    for name in ("YOUTUBE_API_KEY", "YOUTUBE_DATA_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    no_key = YouTubeSearch(max_results=2)
    assert no_key.search("graphs", kind="article") == []
    assert no_key.search("   ") == []
    assert no_key.search("graphs") == []
    assert no_key.last_error == "missing_api_key"

    monkeypatch.setenv("YOUTUBE_DATA_API_KEY", "yt-env-key")

    class FakeResp:
        def __init__(self, payload):
            self._payload = payload

        def raise_for_status(self):
            return None

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, resp):
            self.resp = resp

        def get(self, url, params, headers=None):
            if isinstance(self.resp, Exception):
                raise self.resp
            if "/videos" in url:
                return FakeResp(
                    {
                        "items": [
                            {
                                "id": "vid002",
                                "snippet": {"description": "MIT"},
                                "contentDetails": {"duration": "PT20M"},
                            }
                        ]
                    }
                )
            return self.resp

    yt = YouTubeSearch(
        client=FakeClient(
            FakeResp(
                {
                    "items": [
                        "bad",
                        {"id": {"videoId": "vid001"}, "snippet": {"title": "  ", "description": "no title"}},
                        {"id": {"videoId": "vid002"}, "snippet": {"title": "BFS Lecture", "description": "MIT"}},
                        {"id": {"videoId": "vid003"}, "snippet": {"title": "DFS Lecture", "description": "MIT"}},
                    ]
                }
            )
        ),
        max_results=1,
    )
    res = yt.search("bfs", kind="video", lang="en")
    assert [(c.url, c.title) for c in res] == [("https://www.youtube.com/watch?v=vid002", "BFS Lecture")]

    assert YouTubeSearch(api_key="k", client=FakeClient(FakeResp(["not-a-dict"]))).search("bfs") == []
    assert YouTubeSearch(api_key="k", client=FakeClient(FakeResp({"items": "not-a-list"}))).search("bfs") == []
    broken = YouTubeSearch(api_key="k", client=FakeClient(httpx.ConnectError("down")))
    assert broken.search("bfs") == []
    assert broken.last_error == "network"


def test_web_search_key_alias_priority_includes_search_api_key_last(monkeypatch):
    for name in (
        "WEB_SEARCH_API_KEY",
        "SERPER_API_KEY",
        "BRAVE_SEARCH_API_KEY",
        "TAVILY_API_KEY",
        "SEARCH_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)

    assert WebSearch().is_configured() is False

    # SEARCH_API_KEY works as lowest-priority alias (e.g. legacy Docker / .env).
    monkeypatch.setenv("SEARCH_API_KEY", "legacy-search-key")
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
        return httpx.Response(
            200,
            json={"organic": [{"link": "https://mit.edu/graphs", "title": "Graphs", "snippet": "BFS"}]},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        web = WebSearch(client=client)
        assert web.is_configured() is True
        results = web.search("graphs", lang="en")
    assert [r.url for r in results] == ["https://mit.edu/graphs"]
    assert seen_headers[-1]["x-api-key"] == "legacy-search-key"

    # Higher-priority aliases override SEARCH_API_KEY in order.
    monkeypatch.setenv("TAVILY_API_KEY", "tavily-key")
    assert WebSearch()._key() == "tavily-key"
    monkeypatch.setenv("BRAVE_SEARCH_API_KEY", "brave-key")
    assert WebSearch()._key() == "brave-key"
    monkeypatch.setenv("SERPER_API_KEY", "serper-key")
    assert WebSearch()._key() == "serper-key"
    monkeypatch.setenv("WEB_SEARCH_API_KEY", "web-key")
    assert WebSearch()._key() == "web-key"
    assert WebSearch(api_key="explicit-key")._key() == "explicit-key"


def test_youtube_search_ignores_google_api_key_and_strips_filetype(monkeypatch):
    for name in ("YOUTUBE_API_KEY", "YOUTUBE_DATA_API_KEY", "GOOGLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)

    # A Gemini/google-genai GOOGLE_API_KEY must NOT activate YouTubeSearch.
    monkeypatch.setenv("GOOGLE_API_KEY", "gemini-only-key")
    yt_unconfigured = YouTubeSearch()
    assert yt_unconfigured.is_configured() is False
    assert yt_unconfigured.search("binary trees") == []
    assert yt_unconfigured.last_error == "missing_api_key"

    # YOUTUBE_API_KEY wins over YOUTUBE_DATA_API_KEY, and filetype:pdf is stripped.
    monkeypatch.setenv("YOUTUBE_DATA_API_KEY", "yt-alias-key")
    assert YouTubeSearch()._key() == "yt-alias-key"
    monkeypatch.setenv("YOUTUBE_API_KEY", "yt-primary-key")
    assert YouTubeSearch()._key() == "yt-primary-key"

    captured_params: list[dict[str, str]] = []
    captured_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_params.append(dict(request.url.params))
        captured_headers.append(dict(request.headers))
        if "/videos" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "vid12345",
                            "snippet": {"description": "Binary Trees"},
                            "contentDetails": {"duration": "PT20M"},
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"items": [{"id": {"videoId": "vid12345"}, "snippet": {"title": "Binary Trees"}}]},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        res = YouTubeSearch(client=client).search("binary trees lecture notes filetype:pdf", lang="en")
    assert [r.url for r in res] == ["https://www.youtube.com/watch?v=vid12345"]
    assert "key" not in captured_params[0]
    assert captured_headers[0]["x-goog-api-key"] == "yt-primary-key"
    assert "filetype:" not in captured_params[0]["q"].casefold()


def test_search_service_interleaves_external_providers_so_youtube_and_web_are_not_starved(
    catalog_dir: Path,
):
    catalog = CatalogSearch(catalog_dir)
    wiki = RecordingSearch(
        name="wikipedia",
        results=[
            Candidate(f"https://en.wikipedia.org/wiki/Topic_{i}", f"Wiki {i}", "wikipedia", "article", "en")
            for i in range(6)
        ],
    )
    openalex = RecordingSearch(
        name="openalex_works",
        results=[
            Candidate(f"https://zenodo.org/record/{i}", f"Paper {i}", "openalex_works", "article", "en")
            for i in range(6)
        ],
    )
    youtube = RecordingSearch(
        name="youtube",
        results=[
            Candidate("https://www.youtube.com/watch?v=yt001", "Graph Video", "youtube", "video", "en"),
        ],
    )
    web = RecordingSearch(
        name="web",
        results=[
            Candidate("https://ocw.mit.edu/graphs-notes", "Graph Notes", "web", "article", "en"),
        ],
    )
    service = SearchService([catalog, wiki, openalex, youtube, web], max_results=6)
    results = service.search(queries=["problem framing"])
    # Catalog stays first, and every external provider including youtube & web gets a slot.
    assert results[0].provider == "catalog"
    providers_kept = {c.provider for c in results}
    assert {"catalog", "wikipedia", "openalex_works", "youtube", "web"} <= providers_kept


def test_youtube_search_validates_video_id_filters_age_restricted_and_never_leaks_key(caplog):
    import logging

    secret = "yt-search-secret-xyz123"
    seen_urls: list[str] = []
    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        seen_headers.append(dict(request.headers))
        if request.url.path.endswith("/search"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": {"videoId": "bad"}, "snippet": {"title": "Too short id"}},
                        {"id": {"videoId": "vid/../../x"}, "snippet": {"title": "Invalid chars"}},
                        {"id": {"videoId": "vidSafe01"}, "snippet": {"title": "Graph BFS"}},
                        {"id": {"videoId": "vidAge001"}, "snippet": {"title": "Restricted BFS"}},
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "vidSafe01",
                        "snippet": {"description": "Clean lecture https://example.com   extra"},
                        "contentDetails": {"duration": "PT15M"},
                    },
                    {
                        "id": "vidAge001",
                        "snippet": {"description": "Age gated"},
                        "contentDetails": {
                            "duration": "PT15M",
                            "contentRating": {"ytRating": "ytAgeRestricted"},
                        },
                    },
                ]
            },
        )

    with (
        caplog.at_level(logging.INFO, logger="httpx"),
        httpx.Client(transport=httpx.MockTransport(handler)) as client,
    ):
        results = YouTubeSearch(api_key=secret, client=client).search(
            "graphs GV: Nguyễn Văn An student@hcmut.edu.vn", lang="en"
        )
    assert [(r.url, r.snippet) for r in results] == [
        ("https://www.youtube.com/watch?v=vidSafe01", "Clean lecture extra")
    ]
    assert seen_urls
    assert all(secret not in url for url in seen_urls)
    assert all(headers.get("x-goog-api-key") == secret for headers in seen_headers)
    assert "hcmut.edu.vn" not in seen_urls[0]
    assert all(secret not in rec.getMessage() for rec in caplog.records)


def test_web_search_validates_https_filters_pii_and_checks_hostname(monkeypatch):
    with pytest.raises(ValueError, match="https://"):
        WebSearch(api_key="k", endpoint="http://insecure.example/search")
    with pytest.raises(ValueError, match="https://"):
        WebSearch(api_key="k", endpoint="https://tavily.com@serper.example/search")

    captured: list[tuple[str, dict[str, str], dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        captured.append((str(request.url), dict(request.headers), json.loads(request.content)))
        return httpx.Response(
            200, json={"organic": [{"link": "https://mit.edu/bfs", "title": "BFS"}]}
        )

    # Subdomain spoofing ("tavily.com.serper.example") must NOT get Authorization: Bearer.
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        web = WebSearch(api_key="k", endpoint="https://tavily.com.serper.example/search", client=client)
        web.search("bfs contact a@b.edu", lang="en")
    _, headers, body = captured[0]
    assert "authorization" not in headers
    assert headers["x-api-key"] == "k"
    assert "a@b.edu" not in body["q"]


def test_youtube_drops_missing_videos_and_fails_closed_when_safe():
    def missing_handler(request: httpx.Request) -> httpx.Response:
        if "/search" in str(request.url):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {"id": {"videoId": "vidKeep01"}, "snippet": {"title": "Keep"}},
                        {"id": {"videoId": "vidGone01"}, "snippet": {"title": "Deleted"}},
                    ]
                },
            )
        assert "contentRating" not in str(request.url)
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "vidKeep01",
                        "snippet": {"description": "Full lecture"},
                        "contentDetails": {"duration": "PT20M"},
                    }
                ]
            },
        )

    with httpx.Client(transport=httpx.MockTransport(missing_handler)) as client:
        results = YouTubeSearch(api_key="test-key", client=client).search("graphs", safe=True)
    assert [r.url for r in results] == ["https://www.youtube.com/watch?v=vidKeep01"]

    def error_handler(request: httpx.Request) -> httpx.Response:
        if "/search" in str(request.url):
            return httpx.Response(
                200,
                json={"items": [{"id": {"videoId": "vidKeep01"}, "snippet": {"title": "Unchecked"}}]},
            )
        return httpx.Response(500, json={"error": {"message": "boom"}})

    with httpx.Client(transport=httpx.MockTransport(error_handler)) as client:
        safe_results = YouTubeSearch(api_key="test-key", client=client).search("graphs", safe=True)
        unsafe_results = YouTubeSearch(api_key="test-key", client=client).search("graphs", safe=False)
    assert safe_results == []
    assert len(unsafe_results) == 1
