"""Tests for empty directory listing and Wikipedia disambiguation detection (#577)."""

from app.vetting.links import is_empty_or_disambig


def test_detects_directory_listing():
    html = "<html><head><title>Index of /class/cs145</title></head><body></body></html>"
    assert is_empty_or_disambig(html) == "directory_listing"


def test_detects_wikipedia_disambiguation_en():
    html = '<div class="mw-disambig"><a href="/wiki/Category:Disambiguation_pages">x</a></div>'
    assert is_empty_or_disambig(html) == "disambiguation_page"


def test_detects_wikipedia_disambiguation_vi():
    html = "<html><body><a>Thể loại:Trang định hướng</a></body></html>"
    assert is_empty_or_disambig(html) == "disambiguation_page"


def test_normal_article_returns_none():
    html = "<html><head><title>Linked list - Wikipedia</title></head><body>A data structure.</body></html>"
    assert is_empty_or_disambig(html) is None
