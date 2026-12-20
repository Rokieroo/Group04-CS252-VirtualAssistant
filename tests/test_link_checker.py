"""Issue #577 part 4: link checker and fetch_check reject empty directory
listings and Wikipedia disambiguation pages while leaving normal articles alone."""

from __future__ import annotations

import httpx

from app.catalog.verification import FAIL, PASS, fetch_check
from app.vetting import FetchResult, bad_page_reason, check_url, link_verdict
from app.vetting.links import MAX_SNIFF_BYTES


def _mock_transport(handler):
    return httpx.MockTransport(handler)


def test_check_url_rejects_directory_listing_after_head_200_and_head_405():
    html = (
        "<!DOCTYPE HTML><html><head><title>Index of /class/cs145</title></head>"
        "<body><h1>Index of /class/cs145</h1></body></html>"
    )
    for head_status in (200, 405):
        seen = []

        def reply(request, _head=head_status, _seen=seen):
            _seen.append(request.method)
            if request.method == "HEAD":
                return httpx.Response(_head, headers={"content-type": "text/html; charset=UTF-8"})
            return httpx.Response(200, headers={"content-type": "text/html; charset=UTF-8"}, text=html)

        status = check_url("https://93.184.216.34/class/cs145/", transport=_mock_transport(reply))
        assert status == 422
        assert link_verdict(status) is False
        assert seen == ["HEAD", "GET"]


def test_check_url_rejects_vi_and_en_wikipedia_disambiguation_pages():
    vi_disambig = (
        '<html><script>RLCONF={"wgCategories":["Tất cả các trang bài viết định hướng",'
        '"Tất cả các trang định hướng","Trang định hướng"]};</script>'
        '<div class="dmbox dmbox-disambig">...</div>'
        '<a href="/wiki/Th%E1%BB%83_lo%E1%BA%A1i:Trang_%C4%91%E1%BB%8Bnh_h%C6%B0%E1%BB%9Bng">'
        "Thể loại:Trang định hướng</a></html>"
    )
    en_disambig_box = (
        '<html><script>RLCONF={"wgCategories":["Disambiguation pages"]};</script>'
        '<div id="disambigbox">May refer to...</div></html>'
    )
    en_disambig_cat = (
        '<html><body><a href="/wiki/Category:Disambiguation_pages">'
        "Category:Disambiguation pages</a></body></html>"
    )
    non_anchor_mw_disambig = '<html><body><div class="hatnote mw-disambig">Disambiguation</div></body></html>'

    for html in (vi_disambig, en_disambig_box, en_disambig_cat, non_anchor_mw_disambig):
        def reply(request, _html=html):
            return httpx.Response(200, headers={"content-type": "text/html; charset=UTF-8"}, text=_html)

        status = check_url("https://93.184.216.34/wiki/Test", transport=_mock_transport(reply))
        assert status == 422
        assert link_verdict(status) is False


def test_check_url_allows_normal_wikipedia_article_linking_to_disambig():
    article = (
        '<html><head><title>Giới hạn (toán học)</title></head><body>'
        '<script>RLCONF={"wgCategories":["Giải tích thực","Limits"]};</script>'
        '<p>Trong <a href="/wiki/Gi%E1%BA%A3i_t%C3%ADch" class="mw-disambig">Giải tích</a> '
        'khái niệm giới hạn rất cơ bản.</p></body></html>'
    )

    def reply(request):
        return httpx.Response(200, headers={"content-type": "text/html; charset=UTF-8"}, text=article)

    status = check_url("https://93.184.216.34/wiki/Gioi_han", transport=_mock_transport(reply))
    assert status == 200
    assert link_verdict(status) is True


def test_check_url_head_only_never_sends_get_even_on_html_200():
    seen = []

    def reply(request):
        seen.append(request.method)
        return httpx.Response(200, headers={"content-type": "text/html; charset=UTF-8"})

    status = check_url(
        "https://93.184.216.34/pointer",
        transport=_mock_transport(reply),
        methods=("HEAD",),
    )
    assert status == 200
    assert seen == ["HEAD"]


def test_check_url_skips_get_for_non_html_head_200():
    seen = []

    def reply(request):
        seen.append(request.method)
        return httpx.Response(200, headers={"content-type": "application/pdf"})

    status = check_url("https://93.184.216.34/notes.pdf", transport=_mock_transport(reply))
    assert status == 200
    assert seen == ["HEAD"]


def test_check_url_bounded_prefix_read_stops_early():
    chunks_read = 0

    class HugeHtmlStream(httpx.SyncByteStream):
        def __iter__(self):
            nonlocal chunks_read
            for _ in range(100):
                chunks_read += 1
                yield b"<p>" + (b"a" * 8192) + b"</p>"

    def reply(request):
        if request.method == "HEAD":
            return httpx.Response(405)
        return httpx.Response(
            200,
            headers={"content-type": "text/html; charset=utf-8"},
            stream=HugeHtmlStream(),
        )

    status = check_url("https://93.184.216.34/huge", transport=_mock_transport(reply))
    assert status == 200
    # 128 KiB / ~8 KiB ≈ 16 chunks; must stop far before 100 chunks.
    assert 1 <= chunks_read <= (MAX_SNIFF_BYTES // 8192) + 2


def test_fetch_check_rejects_directory_listing_and_disambiguation():
    dir_fetch = FetchResult(
        url="https://web.stanford.edu/class/cs145/",
        status=200,
        content_type="text/html; charset=UTF-8",
        body=b"<title>Index of /class/cs145</title>",
    )
    disambig_fetch = FetchResult(
        url="https://vi.wikipedia.org/wiki/C%C3%B4ng_c%E1%BB%A5_t%C3%ACm_ki%E1%BA%BFm",
        status=200,
        content_type="text/html; charset=UTF-8",
        body='{"wgCategories":["Trang định hướng"]}'.encode(),
    )
    normal_fetch = FetchResult(
        url="https://en.wikipedia.org/wiki/Linked_list",
        status=200,
        content_type="text/html; charset=UTF-8",
        body=b'<html><body><a class="mw-disambig" href="/wiki/List">list</a></body></html>',
    )
    pdf_fetch = FetchResult(
        url="https://example.org/doc.pdf",
        status=200,
        content_type="application/pdf",
        body=b"<title>Index of /</title>",
    )

    assert fetch_check(dir_fetch).result == FAIL
    assert fetch_check(dir_fetch).reason == "directory_listing"
    assert fetch_check(disambig_fetch).result == FAIL
    assert fetch_check(disambig_fetch).reason == "disambiguation"
    assert fetch_check(normal_fetch).result == PASS
    assert bad_page_reason(pdf_fetch.body, pdf_fetch.content_type) is None
    assert fetch_check(pdf_fetch).result == PASS
