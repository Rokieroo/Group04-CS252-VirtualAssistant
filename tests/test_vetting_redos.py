"""Hostile and malformed web pages: scanning stays linear and misses no link (#629)."""

import time

import httpx
import pytest

from app.vetting.document import _declared_lang, _is_adult
from app.vetting.fetch import SafeFetcher
from app.vetting.piracy import _download_hub, _links

_FIVE_MB = 5 * 1024 * 1024


def _login_form(html):
    page = httpx.Response(200, html=html)
    with SafeFetcher(
        resolver=lambda host, port: ["93.184.216.34"],
        transport=httpx.MockTransport(lambda request: page),
        respect_robots=False,
    ) as fetcher:
        result = fetcher.fetch("https://example.org/page")
    assert result.status == 200
    return result.paywall


def _seconds(scan, unit):
    payload = unit * (_FIVE_MB // len(unit))
    start = time.perf_counter()
    assert not scan(payload)
    return time.perf_counter() - start


@pytest.mark.parametrize(
    ("scan", "unit"),
    [
        (_login_form, "<input "),
        (_download_hub, "<a "),
        (_is_adult, "<meta "),
        (_declared_lang, "<html "),
    ],
)
def test_5_mb_of_unclosed_tags_scans_in_under_a_second(scan, unit):
    assert _seconds(scan, unit) < 1.0


@pytest.mark.parametrize(
    "unit",
    [
        "<a " + 'href="x" ' * 200 + ">" + "z" * 100,
        "<a href='\"",
        '<a href="',
        "<a/",
        "<!--",
        "<script",
        "</a ",
    ],
)
def test_5_mb_of_hostile_link_markup_scans_quickly(unit):
    assert _seconds(_download_hub, unit) < 2.0


@pytest.mark.parametrize(
    "link",
    [
        '<a href="b%d.pdf">Get</a>',
        "<A HREF='B%d.PDF'>Get</A>",
        "<a href=b%d.pdf>Get</a >",
        '<a title="a > b" href="b%d.pdf">Get</a>',
        "<a title=it's href=\"b%d.pdf\">Get</a>",
        '<li><a href="b%d.pdf">Get',
        '<a href="b%d.pdf">Get<a href="#"></a>',
        '<a href="#" data-href="b%d.pdf">Get</a>',
        '<a href="/get?id=%d"><img src="i.png" alt="Download"></a>',
        '<a href="/get?id=%d"><i class="icon-download"></i></a>',
        '<a href="/get?id=%d">Get <a name="x">Download</a>',
        '<script><a href="b%d.pdf">Get</a>',
        '<!-- <a href="b%d.pdf">Get</a>',
        '<a href="b%d.pdf">&#' + "9" * 5000 + "</a>",
    ],
)
def test_a_download_hub_is_found_in_any_markup(link):
    assert _download_hub("".join(link % i for i in range(8)))


def test_ordinary_links_are_not_a_download_hub():
    assert not _download_hub("".join(f'<a href="/lesson/{i}">Lesson</a>' for i in range(8)))


def test_links_keep_long_labels_and_labels_with_comments():
    image = '<img src="data:image/png;base64,' + "A" * 2500 + '">'
    long, commented = _links(
        f'<a href="/a">{image}Download</a><a href="/b"><!-- <a -->Download</a>'
    )
    assert long[0] == ["/a"] and long[1].endswith("Download")
    assert commented[0] == ["/b"] and commented[1].endswith("Download")


def test_angle_brackets_in_attributes_do_not_hide_a_tag():
    assert _login_form('<input placeholder="a < b > c" type="password">') == "login_form"
    assert _is_adult('<meta data-x="a < b > c" name="rating" content="adult">')
    assert _declared_lang('<html data-x="a < b > c" xml:lang="en" lang="vi">') == "vi"


def test_a_long_tag_is_read_to_its_end():
    assert _login_form(f'<input data-x="{"y" * 3000}" type="password">') == "login_form"
