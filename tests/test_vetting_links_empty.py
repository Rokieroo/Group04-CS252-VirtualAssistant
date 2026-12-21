"""A link that answers 200 but teaches nothing counts as dead (#577)."""

import httpx

from app.vetting import check_url, link_verdict
from app.vetting.links import EMPTY_PAGE, SNIFF_BYTES, empty_page

# Shaped like the real pages: Apache's listing for web.stanford.edu/class/cs145/,
# and Wikipedia's category list in the page head (the in-body disambiguation box
# of en "Mercury" starts past 100 KB, so only the head marker is inside the sniff).
EMPTY_PAGES = {
    "/class/cs145/": b"<html>\n <head>\n  <title>Index of /class/cs145</title>",
    "/wiki/vi": '<script>RLCONF={"wgCategories":["Trang định hướng"]}</script>'.encode(),
    "/wiki/en": b'<script>RLCONF={"wgCategories":["All disambiguation pages",'
    b'"Disambiguation pages"]}</script>',
}
ARTICLE = b'<title>Linked list - Wikipedia</title><script>RLCONF={"wgCategories":["Linked lists"]}'


def test_listings_and_disambiguation_pages_are_empty_but_articles_are_not():
    assert all(empty_page(body) for body in EMPTY_PAGES.values())
    assert not empty_page(ARTICLE)
    assert not empty_page(b"")


def test_check_url_reads_a_200_page_and_reports_an_empty_one_as_dead():
    def reply(request):
        return httpx.Response(200, content=EMPTY_PAGES.get(request.url.path, ARTICLE))

    transport = httpx.MockTransport(reply)
    for path in EMPTY_PAGES:
        status = check_url(f"https://93.184.216.34{path}", transport=transport)
        assert status == EMPTY_PAGE and link_verdict(status) is False
    assert check_url("https://93.184.216.34/wiki/Linked_list", transport=transport) == 200
    # A page that must not be downloaded is only asked for its status.
    assert check_url("https://93.184.216.34/class/cs145/", transport=transport, head_only=True) == 200


def test_check_url_reads_no_more_than_the_sniff_limit():
    sent = []

    def chunks():
        for _ in range(1000):  # 8 MB of page; the marker after the limit is never seen
            sent.append(8192)
            yield b"x" * 8192
        yield b"<title>Index of /</title>"

    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=chunks()))
    assert check_url("https://93.184.216.34/big", transport=transport) == 200
    assert sum(sent) <= SNIFF_BYTES + 8192
