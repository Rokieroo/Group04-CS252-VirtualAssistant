"""Open search providers (#157): recorded payloads only, no network in CI.

Payloads are trimmed copies of real responses (2026-11-14). Every provider must
drop results without a URL or a license registered for it in catalog_sources.yaml.
"""

from __future__ import annotations

from dataclasses import replace

import httpx
import pytest

from app.catalog.sources import load_sources
from app.search import SearchService
from app.search.openalex import OpenAlexSearch, abstract
from app.search.openstax import OpenStaxSearch
from app.search.service import concept_query
from app.search.wikipedia import WikibooksSearch, WikipediaSearch


class Response:
    def __init__(self, payload, status=200):
        self.payload = payload
        self.status_code = status

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("GET", "https://example.org")
            raise httpx.HTTPStatusError(
                "error", request=request, response=httpx.Response(self.status_code, request=request)
            )

    def json(self):
        return self.payload


class Client:
    """Answers with the queued replies in order (the last one repeats); exceptions are raised."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls: list[tuple[str, dict, dict]] = []

    def get(self, url, *, headers=None):
        parsed = httpx.URL(url)
        endpoint = str(parsed.copy_with(query=None))
        self.calls.append((endpoint, dict(parsed.params.multi_items()), headers or {}))
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, Response) else Response(reply)


def location(license_, url="https://zenodo.org/record/6502327"):
    return {
        "landing_page_url": url,
        "pdf_url": url,
        "license": license_,
        "source": {
            "display_name": "Zenodo",
            "host_organization_name": "European Organization for Nuclear Research",
        },
    }


OPENALEX = {
    "results": [
        {
            "title": "GRAPH ALGORITHMS",
            "type": "conference-paper",
            "language": "en",
            "best_oa_location": location("cc-by"),
            "abstract_inverted_index": {"Graphs": [0], "are": [1], "everywhere": [2]},
        },
        {
            "title": "Open Data Structures",
            "type": "book",
            "language": "en",
            "best_oa_location": location("cc-by-sa", "https://opendatastructures.org/"),
        },
        # Each of these must be dropped.
        {"title": "No license", "type": "article", "best_oa_location": location(None, "https://a.org/1")},
        {"title": "NC-ND", "type": "article", "best_oa_location": location("cc-by-nc-nd", "https://a.org/2")},
        {"title": "Other OA", "type": "article", "best_oa_location": location("other-oa", "https://a.org/3")},
        {"title": "No open copy", "type": "article", "best_oa_location": None},
    ]
}

WIKI = {
    "query": {
        "search": [
            {"title": "Cây nhị phân", "snippet": 'Trong khoa học máy tính, <span class="searchmatch">cây</span> nhị phân'},
            {"title": "Cây tìm kiếm nhị phân", "snippet": "cấu trúc dữ liệu"},
        ]
    }
}

OPENSTAX = {
    "meta": {"total_count": 3},
    "items": [
        {
            "id": 74,
            "meta": {"html_url": "https://openstax.org/details/books/calculus-volume-1", "locale": "en"},
            "title": "Calculus Volume 1",
            "book_state": "live",
            "license_name": "Creative Commons Attribution-NonCommercial-ShareAlike License",
            "license_version": "4.0",
            "description": "<p>Calculus is designed for the typical two- or three-semester course.</p>",
        },
        {
            "id": 1,
            "meta": {"html_url": "https://openstax.org/details/books/old-calculus", "locale": "en"},
            "title": "Old Calculus",
            "book_state": "retired",
            "license_name": "Creative Commons Attribution License",
            "license_version": "4.0",
        },
        {
            "id": 2,
            "meta": {"html_url": "https://openstax.org/details/books/unknown", "locale": "en"},
            "title": "No License Calculus",
            "book_state": "live",
            "license_name": "",
            "license_version": "",
        },
    ],
}


def no_backoff(provider):
    provider.backoff = 0
    return provider


def test_openalex_keeps_only_registered_licenses_of_the_open_copy():
    client = Client(OPENALEX)
    results = OpenAlexSearch(client=client).search("graph algorithms", lang="en")

    assert [r.title for r in results] == ["GRAPH ALGORITHMS", "Open Data Structures"]
    paper, book = results
    assert (paper.license, paper.kind, paper.url) == ("CC-BY-4.0", "article", "https://zenodo.org/record/6502327")
    assert paper.institution == "European Organization for Nuclear Research"
    assert paper.snippet == "Graphs are everywhere"
    assert (book.license, book.kind) == ("CC-BY-SA-4.0", "book")
    url, params, headers = client.calls[0]
    assert url == "https://api.openalex.org/works"
    assert params["filter"].startswith("is_oa:true,best_oa_location.license:")
    assert "cc-by-nc-nd" not in params["filter"].split(":")[-1].split("|")
    assert "github.com" in headers["User-Agent"]


def test_openalex_abstract_is_rebuilt_in_word_order():
    assert abstract({"b": [1], "a": [0, 2]}) == "a b a"
    assert abstract(None) == ""


@pytest.mark.parametrize("provider_class, site", [(WikipediaSearch, "wikipedia"), (WikibooksSearch, "wikibooks")])
def test_mediawiki_links_the_learners_language(provider_class, site):
    client = Client(WIKI)
    results = provider_class(client=client).search("cây nhị phân", lang="vi")

    assert client.calls[0][0] == f"https://vi.{site}.org/w/api.php"
    assert results[0].url == f"https://vi.{site}.org/wiki/C%C3%A2y_nh%E1%BB%8B_ph%C3%A2n"
    assert results[0].snippet == "Trong khoa học máy tính, cây nhị phân"
    assert {(r.license, r.lang, r.institution) for r in results} == {
        ("CC-BY-SA-4.0", "vi", "Wikimedia Foundation")
    }
    provider_class(client=client).search("binary tree", lang="en")
    assert client.calls[1][0] == f"https://en.{site}.org/w/api.php"


def test_openstax_shares_the_catalog_connectors_book_rules():
    client = Client(OPENSTAX)
    results = OpenStaxSearch(client=client).search("calculus", lang="en")

    assert [(r.title, r.license) for r in results] == [("Calculus Volume 1", "CC-BY-NC-SA-4.0")]
    assert results[0].snippet.startswith("Calculus is designed")
    url, params, _ = client.calls[0]
    assert url == "https://openstax.org/apps/cms/api/v2/pages/"
    # The registry endpoint's filters survive next to the search parameters.
    registry = dict(httpx.URL(load_sources().providers["openstax"].endpoint).params.multi_items())
    assert params == {**registry, "search": "calculus", "limit": "5"}


@pytest.mark.parametrize(
    "provider_class, payload",
    [(OpenAlexSearch, OPENALEX), (WikipediaSearch, WIKI), (WikibooksSearch, WIKI), (OpenStaxSearch, OPENSTAX)],
)
def test_no_result_lacks_a_license_or_url(provider_class, payload):
    provider = provider_class(client=Client(payload))
    results = provider.search("anything", lang="en")
    licenses = provider.registry.licenses

    assert results
    assert all(r.url.startswith("https://") and r.license in licenses for r in results)
    assert all(len(r.snippet) <= 300 for r in results)


def test_unsupported_kind_and_blank_query_make_no_request():
    client = Client(WIKI)
    assert WikipediaSearch(client=client).search("tree", kind="video") == []
    assert OpenStaxSearch(client=client).search("tree", kind="article") == []
    assert WikipediaSearch(client=client).search("   ") == []
    assert client.calls == []


def test_transient_failures_are_retried_then_succeed():
    client = Client(httpx.ConnectTimeout("slow"), Response({}, status=503), WIKI)
    provider = no_backoff(WikipediaSearch(client=client))

    assert len(provider.search("tree", lang="en")) == 2
    assert provider.last_error is None
    assert len(client.calls) == 3


@pytest.mark.parametrize(
    "reply, error, calls",
    [
        (httpx.ConnectError("down"), "network", 3),
        (Response({}, status=404), "http_404", 1),  # not transient: no retry
        ({"unexpected": True}, "KeyError", 1),
    ],
)
def test_failures_end_empty_with_a_secret_free_label(reply, error, calls):
    client = Client(reply)
    provider = no_backoff(OpenAlexSearch(client=client))

    assert provider.search("tree") == []
    assert provider.last_error == error
    assert len(client.calls) == calls


def test_a_provider_whose_terms_forbid_automation_cannot_be_built():
    sources = load_sources()
    locked = replace(sources.providers["wikipedia"], automated=False)
    forbidden = replace(sources, providers={**sources.providers, "wikipedia": locked})

    with pytest.raises(ValueError, match="not_automatable_wikipedia"):
        WikipediaSearch(sources=forbidden)


def test_service_logs_one_free_run_per_query_and_provider():
    runs = []
    providers = [
        OpenAlexSearch(client=Client(OPENALEX)),
        WikipediaSearch(client=Client(WIKI)),
        no_backoff(OpenStaxSearch(client=Client(httpx.ConnectError("down")))),
    ]
    service = SearchService(providers=providers, max_results=10)

    results = service.search(queries=["graph algorithms"], lang="en", record_run=runs.append)

    assert {r.provider for r in results} == {"openalex_works", "wikipedia"}
    assert [(r.provider, r.status, r.cost_usd) for r in runs] == [
        ("openalex_works", "ok", 0.0),
        ("wikipedia", "ok", 0.0),
        ("openstax", "error", 0.0),
    ]
    assert service.last_errors == {"openstax": "network"}


@pytest.mark.parametrize("topic,concept", [
    # The #254 nodes that matched "Cơ học lượng tử", "Đạo giáo" and "Radar".
    ("Hàm số lượng giác và phương trình lượng giác.", "Hàm số lượng giác"),
    ("Đạo hàm và đạo hàm cấp hai.", "Đạo hàm"),
    ("Quan hệ vuông góc trong không gian, góc và khoảng cách.", "Quan hệ vuông góc trong không gian"),
    ("Định thức và ứng dụng.", "Định thức"),
    ("Introduction, Bits and Bytes.", "Bits and Bytes"),  # English "and" joins a name
    ("Review and Midterm Exam.", ""),  # nothing specific to look up
])
def test_concept_query_is_the_first_specific_phrase(topic, concept):
    assert concept_query(topic) == concept


def test_encyclopedias_get_one_concept_query_and_search_engines_the_templates():
    wiki, openalex = Client(WIKI), Client(OPENALEX)
    service = SearchService(
        providers=[WikipediaSearch(client=wiki), OpenAlexSearch(client=openalex)], max_results=10)

    service.search("Đạo hàm và đạo hàm cấp hai.", "TOAN11", lang="vi")

    assert [params["srsearch"] for _, params, _ in wiki.calls] == ["Đạo hàm"]
    assert len(openalex.calls) == len(service.last_queries) > 1  # templates are unchanged
    assert service.last_queries[0] == "Đạo hàm và đạo hàm cấp hai. TOAN11 bài giảng"

    wiki.calls.clear()
    service.search("Review and Midterm Exam.", "TOAN11", lang="vi")
    assert wiki.calls == []  # an exam is not an encyclopedia article

    service.search(queries=["graph algorithms"], lang="en")
    assert [params["srsearch"] for _, params, _ in wiki.calls] == ["graph algorithms"]


def test_open_api_search_strips_web_filetype_operator_and_default_search_includes_open_providers(app, client):
    client = Client(WIKI)
    results = WikipediaSearch(client=client).search("cây nhị phân FILETYPE:PDF", lang="vi")
    assert results
    assert client.calls[0][1]["srsearch"] == "cây nhị phân"

    books = OpenAlexSearch(client=Client(OPENALEX)).search("graph algorithms", lang="en", kind="book")
    assert [b.title for b in books] == ["Open Data Structures"]

    from assistant.backend.resources import default_search

    with app.state.database.sessions() as db:
        service = default_search(db, {})
        names = [getattr(p, "name", "") for p in service.providers]
    assert names == [
        "catalog",
        "ai",
        "wikipedia",
        "wikibooks",
        "openstax",
        "openalex_works",
        "youtube",
        "web",
    ]


def test_web_and_youtube_candidates_reach_learner_recommendations_with_fake_clients():
    """Trace Serper web + YouTube search through vetting, curation, and recommend()."""
    import json

    from app.finder import find_resources
    from app.llm.base import LLMClient, LLMResult
    from app.recommend import recommend
    from app.search import WebSearch, YouTubeSearch
    from app.vetting import Learner, Node
    from app.vetting.fetch import FetchResult
    from app.vetting.policy import default_policy

    web_url = "https://cs.stanford.edu/lectures/graph-algorithms"
    yt_url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    blocked_url = "https://www.chegg.com/homework-help/graph-algorithms"
    adult_yt_url = "https://www.youtube.com/watch?v=adult00001"

    web_payload = {
        "organic": [
            {
                "link": web_url,
                "title": "Graph Algorithms Lecture Notes",
                "snippet": "Breadth-first search and shortest paths in weighted graphs.",
            },
            {
                "link": blocked_url,
                "title": "Graph Algorithms Homework Answers",
                "snippet": "Copied solutions.",
            },
        ]
    }
    yt_payload = {
        "items": [
            {
                "id": {"videoId": "dQw4w9WgXcQ"},
                "snippet": {
                    "title": "MIT 6.006 Graph Search BFS and DFS Lecture",
                    "description": (
                        "This university lecture explains breadth-first search, depth-first search, "
                        "and shortest path algorithms on graphs with worked examples."
                    ),
                },
            },
            {
                "id": {"videoId": "adult00001"},
                "snippet": {
                    "title": "NSFW Adult Video 18+ Graphs",
                    "description": "Explicit adult content not fit for learners.",
                },
            },
        ]
    }

    web_client = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200, json=web_payload))
    )
    yt_details_payload = {
        "items": [
            {
                "id": item["id"]["videoId"],
                "snippet": {"description": item["snippet"]["description"]},
                "contentDetails": {"duration": "PT25M"},
            }
            for item in yt_payload["items"]
        ]
    }
    yt_client = httpx.Client(
        transport=httpx.MockTransport(
            lambda req: httpx.Response(
                200,
                json=yt_details_payload if "/videos" in str(req.url) else yt_payload,
            )
        )
    )

    web_html = (
        b"<!doctype html><html lang='en'><body><article>"
        b"<h1>Graph Algorithms Lecture Notes</h1>"
        b"<p>Breadth-first search explores vertices in layers and finds shortest paths in "
        b"unweighted graphs, while Dijkstra computes shortest paths when edge weights are "
        b"non-negative. Depth-first search classifies tree, back, forward and cross edges.</p>"
        b"</article></body></html>"
    )
    yt_html = b"<!doctype html><html lang='en'><body><title>MIT 6.006 Graph Search</title></body></html>"

    class FakeSafeFetcher:
        policy = default_policy()

        def fetch(self, url: str) -> FetchResult:
            if url == blocked_url:
                return FetchResult(url=url, error="blocked_domain")
            if url == web_url:
                return FetchResult(
                    url=url, final_url=url, status=200, content_type="text/html; charset=utf-8", body=web_html
                )
            if url in {yt_url, adult_yt_url}:
                return FetchResult(
                    url=url, final_url=url, status=200, content_type="text/html; charset=utf-8", body=yt_html
                )
            return FetchResult(url=url, status=404)

    class GroundedJudgeLLM(LLMClient):
        def complete(self, prompt: str, **kwargs) -> LLMResult:
            if "Breadth-first search explores vertices" in prompt:
                quote = "Breadth-first search explores vertices in layers and finds shortest paths"
            else:
                quote = "This university lecture explains breadth-first search, depth-first search"
            return LLMResult(
                text=json.dumps({
                    "relevance": 4,
                    "level_fit": 4,
                    "pedagogy": 4,
                    "evidence_quote": quote,
                    "reason": "Directly teaches BFS, DFS and graph shortest paths.",
                }),
                input_tokens=10,
                output_tokens=10,
                cost_usd=0.0,
            )

    try:
        service = SearchService(
            [
                WikipediaSearch(client=Client(WIKI)),
                YouTubeSearch(api_key="yt-fake", client=yt_client),
                WebSearch(api_key="serper-fake", client=web_client),
            ],
            max_results=10,
        )
        node = Node(
            title="Graph Algorithms: BFS and Shortest Paths",
            outcomes=("Apply BFS and Dijkstra on graphs",),
            est_minutes=60,
        )
        learner = Learner(langs=("en", "vi"), level="undergrad", k12=True)
        found = find_resources(
            node,
            learner,
            course="Algorithms",
            search=service,
            llm=GroundedJudgeLLM(),
            fetcher=FakeSafeFetcher(),
        )
    finally:
        web_client.close()
        yt_client.close()

    kept_urls = {r.url for r in found.curation.resources}
    assert web_url in kept_urls
    assert yt_url in kept_urls
    # Blocked piracy/chegg domain and K-12 adult video MUST remain dropped.
    assert blocked_url not in kept_urls
    assert adult_yt_url not in kept_urls

    recs = recommend(
        node,
        learner,
        database=[],
        external=lambda: found.curation.resources + found.curation.reserve,
        limit=5,
    )
    rec_urls = {rec.url for rec in recs}
    assert web_url in rec_urls
    assert yt_url in rec_urls
    assert {rec.format for rec in recs if rec.url in {web_url, yt_url}} == {"reading", "video"}
