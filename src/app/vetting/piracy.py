"""Signs that a site no list knows is serving a pirated copy (spec 11.3 step 2, #229).

The blocklist names the piracy sites we know of; a new mirror is not on it. This
reads the signs such a site gives away instead, and is asked only about domains
that are neither allowlisted nor blocked (``DomainTier.OTHER``):

strong, one is enough:
  - a host word that sells the copy: leaked, cracked, unlocked, warez, ...
  - a host that borrows a paywalled site's name (``scribd-vips.xyz``);
  - page text offering the copy: a free full-book PDF, leaked exam answers,
    a solution manual to download, a paywalled original mirrored for free;
weak, two are needed:
  - a top-level domain abused far more than others (``.xyz``, ``.top``, ...);
  - the URL is a book or archive file (``.pdf``, ``.epub``, ``.zip``, ...);
  - most of the page's links are downloads.

A licensed copy on a known host (OpenStax, a university) is never asked about.
"""

import re
from collections.abc import Iterator
from urllib.parse import urlsplit

from app.vetting.policy import DomainPolicy
from app.vetting.tags import tag_pattern

HOST_WORDS = frozenset({
    "leak", "leaks", "leaked", "pirate", "pirated", "piracy", "warez", "crack", "cracked",
    "nulled", "unlock", "unlocked", "unlocker", "downloader", "ripper", "bypass",
})
# Most abused TLDs in public abuse reports (Spamhaus, Interisle); a weak sign alone.
RISKY_TLDS = frozenset({
    "xyz", "top", "icu", "buzz", "cyou", "rest", "cfd", "sbs", "click", "lol", "monster",
    "quest", "tk", "ml", "ga", "cf", "gq", "pw", "cc",
})
FILE_EXTENSIONS = (".pdf", ".epub", ".mobi", ".djvu", ".zip", ".rar", ".7z", ".torrent")
MIN_LINKS = 5  # fewer links say nothing about a page being a download hub
DOWNLOAD_SHARE = 0.5

# Each offer is a set of signs that must all appear in one sentence.
_OFFERS = [
    tuple(re.compile(sign, re.IGNORECASE) for sign in signs)
    for signs in (
        # a free full copy: "Free PDF download of the full book", "Tải giáo trình PDF miễn phí, bản đầy đủ"
        (
            r"\b(?:free|miễn\s+phí)\b",
            r"\b(?:pdf|epub|e-?books?|textbooks?|books?|giáo\s+trình|sách)\b",
            r"\b(?:download|full|complete|tải|đầy\s+đủ)\b",
        ),
        # a copy sold as stolen: "leaked final exam answers", "cracked and re-uploaded"
        (
            r"\b(?:leaked|cracked|pirated)\b",
            r"\b(?:exams?|answers?|solutions?|textbooks?|books?|courses?|videos?|re-?uploaded)\b",
        ),
        # answers for download: "instructor solution manual, full download"
        (r"\b(?:solutions?\s+manuals?|answer\s+keys?|test\s+banks?)\b", r"\b(?:download|free)\b"),
        # a paid original given away: "mirror of the paywalled original", "paid videos for free"
        (r"\b(?:paywall(?:ed)?|paid)\b", r"\b(?:mirror(?:ed)?|unlocked|bypass(?:ed)?|for\s+free)\b"),
    )
]
_SENTENCE = re.compile(r"[^.!?\n]+")
_ANCHOR = tag_pattern("/?a")
_HREF = re.compile(r"""\bhref\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s"'>]+))""", re.IGNORECASE)


def _links(html: str) -> Iterator[tuple[list[str], str]]:
    """(link targets, raw HTML of the label) of every link on the page.

    A link ends at ``</a>`` or, as in a browser, where the next one starts. Every
    ``href`` in the tag counts, ``data-href`` too: script-driven download buttons use it.
    """
    hrefs: list[str] = []
    start = 0
    for tag in _ANCHOR.finditer(html):
        closing = tag.group().startswith("</")
        found = [] if closing else ["".join(values) for values in _HREF.findall(tag.group())]
        if hrefs and (found or closing):
            yield hrefs, html[start:tag.start()]
            hrefs = []
        if found:
            hrefs, start = found, tag.end()
    if hrefs:
        yield hrefs, html[start:]


def _host_words(url: str) -> list[str]:
    labels = (urlsplit(url).hostname or "").casefold().split(".")
    return [word for label in labels[:-1] for word in label.split("-")]


def _download_hub(html: str) -> bool:
    links = downloads = 0
    for hrefs, label in _links(html):
        links += 1
        downloads += "download" in label.casefold() or any(
            href.casefold().split("?")[0].endswith(FILE_EXTENSIONS) for href in hrefs
        )
    return links >= MIN_LINKS and downloads >= DOWNLOAD_SHARE * links


def signs(url: str, text: str, html: str, policy: DomainPolicy) -> tuple[list[str], list[str]]:
    """(strong, weak) signs of a pirated copy at ``url``."""
    strong = []
    if HOST_WORDS & set(_host_words(url)):
        strong.append("host_word")
    if policy.imitates_paywalled(url):
        strong.append("imitates_paywalled")
    if any(all(sign.search(s) for sign in offer) for s in _SENTENCE.findall(text) for offer in _OFFERS):
        strong.append("offers_copy")
    weak = []
    parts = urlsplit(url)
    if (parts.hostname or "").casefold().rsplit(".", 1)[-1] in RISKY_TLDS:
        weak.append("risky_tld")
    if parts.path.casefold().endswith(FILE_EXTENSIONS):
        weak.append("file_download")
    if _download_hub(html):
        weak.append("download_hub")
    return strong, weak


def looks_pirated(url: str, text: str, html: str, policy: DomainPolicy) -> bool:
    strong, weak = signs(url, text, html, policy)
    return bool(strong) or len(weak) >= 2
