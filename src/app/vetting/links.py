"""Is a resource link still alive? (spec 11.7)

Only public http(s) addresses are contacted and redirects are not followed.
For HTML ``200`` GET responses, a bounded prefix is inspected to reject empty
directory listings (``Index of /``) and Wikipedia disambiguation pages.
Callers passing ``methods=("HEAD",)`` never issue a GET or read a body.
"""

import re

import httpx

from app.vetting.fetch import FetchError, pinned_client, public_address, send_pinned

USER_AGENT = (
    "PathlyLinkCheck/1.0 "
    "(+https://github.com/Rokieroo/Group04-CS252-VirtualAssistant)"
)
MAX_SNIFF_BYTES = 128 * 1024
# Sites that block bots or rate-limit say nothing about the link itself.
_INCONCLUSIVE = {401, 403, 429}
_BAD_PAGE_STATUS = 422

_DIRECTORY_LISTING = re.compile(r"<title>\s*Index of /", re.IGNORECASE)
_WIKI_DISAMBIG_CATEGORY = re.compile(
    r'"wgCategories"\s*:\s*\[[^\]]*"(?:Trang định hướng|Tất cả các trang định hướng|'
    r'Disambiguation pages|All disambiguation pages)"'
)
_WIKI_DISAMBIG_BOX = re.compile(
    r'id\s*=\s*["\']disambigbox["\']|\bdmbox-disambig\b', re.IGNORECASE
)
# Normal Wikipedia articles frequently link to disambiguation pages with
# <a class="mw-disambig">; only match non-anchor elements carrying that class.
_WIKI_DISAMBIG_ELEMENT = re.compile(
    r"<(?!a\b)[a-zA-Z0-9]+\b[^>]*\bclass\s*=\s*[\"'][^\"']*\bmw-disambig\b",
    re.IGNORECASE,
)


def _is_html_or_unknown(content_type: str) -> bool:
    ct = (content_type or "").casefold()
    return not ct or "html" in ct


def bad_page_reason(body: str | bytes, content_type: str = "") -> str | None:
    """Return a short reason when a 200 HTML page is empty/non-content, else None."""
    if not _is_html_or_unknown(content_type):
        return None
    text = body.decode("utf-8", errors="replace") if isinstance(body, (bytes, bytearray)) else body
    if _DIRECTORY_LISTING.search(text):
        return "directory_listing"
    if (
        "Thể loại:Trang định hướng" in text
        or "Category:Disambiguation pages" in text
        or _WIKI_DISAMBIG_CATEGORY.search(text)
        or _WIKI_DISAMBIG_BOX.search(text)
        or _WIKI_DISAMBIG_ELEMENT.search(text)
    ):
        return "disambiguation"
    return None


def _read_prefix(response: httpx.Response, limit: int = MAX_SNIFF_BYTES) -> bytes:
    buf = bytearray()
    for chunk in response.iter_bytes():
        remaining = limit - len(buf)
        if remaining <= 0:
            break
        buf.extend(chunk[:remaining])
        if len(buf) >= limit:
            break
    return bytes(buf)


def is_public_url(url: str) -> bool:
    """True when ``url`` is http(s) and every address its host resolves to is public."""
    try:
        public_address(httpx.URL(url))
    except (FetchError, httpx.InvalidURL):
        return False
    return True


def check_url(
    url: str, *, timeout: float = 5.0, transport=None, methods=("HEAD", "GET")
) -> int | None:
    """The link's HTTP status, or None when it is unsafe or does not answer.

    Returns ``422`` when a ``200`` HTML GET body is an empty directory listing or
    a Wikipedia disambiguation page. ``methods=("HEAD",)`` never requests the
    page itself, for sources whose content must not be downloaded
    (``no_ai_ingest``, #227).
    """
    try:
        target = httpx.URL(url)
        with pinned_client(transport) as client:
            for method in methods:
                response = send_pinned(
                    client, method, target, timeout=timeout, user_agent=USER_AGENT
                )
                try:
                    status = response.status_code
                    content_type = response.headers.get("content-type", "")
                    if status in (405, 501):  # HEAD not supported: ask for GET
                        continue
                    if (
                        status == 200
                        and method == "HEAD"
                        and "GET" in methods
                        and _is_html_or_unknown(content_type)
                    ):
                        continue
                    if (
                        status == 200
                        and method != "HEAD"
                        and _is_html_or_unknown(content_type)
                        and bad_page_reason(_read_prefix(response), content_type) is not None
                    ):
                        return _BAD_PAGE_STATUS
                    return status
                finally:
                    response.close()
            return status
    except (FetchError, httpx.HTTPError, httpx.InvalidURL):
        return None


def link_verdict(status: int | None) -> bool | None:
    """True alive, False dead, None inconclusive (try again on the next check)."""
    if status in _INCONCLUSIVE:
        return None
    return status is not None and status < 400
