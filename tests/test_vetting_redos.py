"""Performance regression tests for malformed 5 MB web pages (#629)."""

import time

from app.vetting.document import _HTML_LANG, _META
from app.vetting.fetch import _PASSWORD_INPUT
from app.vetting.piracy import _extract_links

_FIVE_MB = 5 * 1024 * 1024


def test_password_input_regex_fast_on_5mb_unclosed_tags():
    payload = "<input " * (_FIVE_MB // 7)
    start = time.perf_counter()
    assert _PASSWORD_INPUT.search(payload) is None
    assert time.perf_counter() - start < 1.0


def test_link_scanner_fast_on_5mb_repeated_href_tags():
    chunk = "<a " + 'href="x" ' * 200 + ">" + "z" * 100
    payload = chunk * (_FIVE_MB // len(chunk))
    start = time.perf_counter()
    assert _extract_links(payload) == []
    assert time.perf_counter() - start < 2.0


def test_meta_and_html_lang_regexes_fast_on_5mb_unclosed_tags():
    meta_payload = "<meta " * (_FIVE_MB // 6)
    start = time.perf_counter()
    assert _META.findall(meta_payload) == []
    assert time.perf_counter() - start < 1.0

    html_payload = "<html " * (_FIVE_MB // 6)
    start = time.perf_counter()
    assert _HTML_LANG.findall(html_payload) == []
    assert time.perf_counter() - start < 1.0


def test_link_scanner_keeps_long_body_and_comment_links():
    long_img = '<img src="data:image/png;base64,' + ("A" * 2500) + '">'
    html = (
        f'<a href="https://example.com/a.pdf">{long_img}Download</a>'
        '<a href="https://example.com/b.pdf"><!-- <a -->Download</a>'
    )
    links = _extract_links(html)
    assert len(links) == 2
    assert links[0][0] == "https://example.com/a.pdf"
    assert "Download" in links[0][1]
    assert links[1] == ("https://example.com/b.pdf", "Download")
