"""Is a resource link still alive? (spec 11.7)

Only public http(s) addresses are contacted and redirects are not followed. A
page that answers 200 is read up to ``SNIFF_BYTES``, enough to tell a real page
from an empty directory listing or a disambiguation page (#577).
"""

import re

import httpx

from app.vetting.fetch import FetchError, pinned_client, public_address, send_pinned

USER_AGENT = (
    "PathlyLinkCheck/1.0 "
    "(+https://github.com/Rokieroo/Group04-CS252-VirtualAssistant)"
)
# Sites that block bots or rate-limit say nothing about the link itself.
_INCONCLUSIVE = {401, 403, 429}
# A 200 with nothing to read is recorded as 204 No Content, which counts as dead.
EMPTY_PAGE = 204
SNIFF_BYTES = 64 * 1024
# Server directory listings and Wikipedia disambiguation pages (en, vi). The
# category names sit in the page head; the body markers can come after 100 KB.
_EMPTY = re.compile(
    r'<title[^>]*>\s*index of /|"disambiguation pages"|"trang định hướng"'
)


def empty_page(body: bytes) -> bool:
    """True when the start of ``body`` is a directory listing or disambiguation page."""
    return bool(_EMPTY.search(body[:SNIFF_BYTES].decode("utf-8", "replace").lower()))


def is_public_url(url: str) -> bool:
    """True when ``url`` is http(s) and every address its host resolves to is public."""
    try:
        public_address(httpx.URL(url))
    except (FetchError, httpx.InvalidURL):
        return False
    return True


def check_url(
    url: str, *, timeout: float = 5.0, transport=None, head_only: bool = False
) -> int | None:
    """The link's HTTP status, or None when it is unsafe or does not answer.

    A 200 page that is empty returns ``EMPTY_PAGE``. ``head_only`` never
    requests the page itself, for sources whose content must not be downloaded
    (``no_ai_ingest``, #227).
    """
    method = "HEAD" if head_only else "GET"
    try:
        with pinned_client(transport) as client:
            response = send_pinned(
                client, method, httpx.URL(url), timeout=timeout, user_agent=USER_AGENT
            )
            try:
                ok_page = method == "GET" and response.status_code == 200
                if ok_page and empty_page(_start_of(response)):
                    return EMPTY_PAGE
                return response.status_code
            finally:
                response.close()
    except (FetchError, httpx.HTTPError, httpx.InvalidURL):
        return None


def _start_of(response: httpx.Response) -> bytes:
    """Up to ``SNIFF_BYTES`` of the decoded body; a read error means no evidence."""
    chunks, size = [], 0
    try:
        for chunk in response.iter_bytes():
            chunks.append(chunk)
            size += len(chunk)
            if size >= SNIFF_BYTES:
                break
    except httpx.HTTPError:
        return b""
    return b"".join(chunks)


def link_verdict(status: int | None) -> bool | None:
    """True alive, False dead, None inconclusive (try again on the next check)."""
    if status in _INCONCLUSIVE:
        return None
    return status is not None and status < 400 and status != EMPTY_PAGE
