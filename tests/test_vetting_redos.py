"""Performance regression tests for malformed 5 MB web pages (#629)."""

import time

from app.vetting.document import _META
from app.vetting.fetch import _PASSWORD_INPUT
from app.vetting.piracy import _LINK

_FIVE_MB = 5 * 1024 * 1024


def test_password_input_regex_fast_on_5mb_unclosed_tags():
    payload = "<input " * (_FIVE_MB // 7)
    start = time.perf_counter()
    assert _PASSWORD_INPUT.search(payload) is None
    assert time.perf_counter() - start < 1.0


def test_link_regex_fast_on_5mb_unclosed_tags():
    payload = '<a href="https://example.com">' * (_FIVE_MB // 30)
    start = time.perf_counter()
    assert _LINK.findall(payload) == []
    assert time.perf_counter() - start < 1.0


def test_meta_regex_fast_on_5mb_unclosed_tags():
    payload = "<meta " * (_FIVE_MB // 6)
    start = time.perf_counter()
    assert _META.findall(payload) == []
    assert time.perf_counter() - start < 1.0
