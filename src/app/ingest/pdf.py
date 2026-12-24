"""PDF: one page of extracted text per PDF page (UC-01); a scanned page is OCR'd (#226)."""

import re
from io import BytesIO
from statistics import median

from pypdf import PdfReader

from app.ingest.base import DocumentFormat, Extracted, InvalidDocument
from app.ingest.pictures import PictureReader, page_text

SCANNED_RATIO = 0.8
# Median plain/layout line ratio above which plain mode split every text run onto
# its own line: slide decks measure at most 1.6, the HUST syllabi 4 and up (#258).
FRAGMENTED = 2.5
_COLUMN_GAP = re.compile(r"(?<=\S) {3,}(?=\S)")
# Broken-font / CMap control and replacement characters (#494, #503).
GARBLED_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]")
GARBLED_MIN = 5
GARBLED_RATIO = 0.01  # a font without Vietnamese letters breaks far more than 1 in 100


def is_garbled(text: str) -> bool:
    """Whether a broken font spoiled the text; a few stray characters in a long one do not."""
    count = len(GARBLED_CHARS.findall(text))
    return count >= GARBLED_MIN and count >= GARBLED_RATIO * len(text)


class InvalidPdf(InvalidDocument):
    code = "invalid_pdf"


class PdfFormat(DocumentFormat):
    media_type = "application/pdf"
    extensions = (".pdf",)
    magic = b"%PDF"

    def extract(self, data: bytes) -> Extracted:
        """Normalize whitespace within lines, preserving syllabus section boundaries."""
        try:
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted:
                raise InvalidPdf("encrypted")
            read = PictureReader()
            pages = [
                _read_page(page, layer, read)
                for page, layer in zip(reader.pages, _layers(reader.pages))
            ]
        except InvalidPdf:
            raise
        except Exception as exc:  # pypdf raises many types for malformed files
            raise InvalidPdf(type(exc).__name__) from exc
        if not pages:
            raise InvalidPdf("no pages")
        return Extracted(
            [text for text, _ in pages],
            tuple(number for number, (_, missed) in enumerate(pages, start=1) if missed),
        )

    def as_pdf(self, data: bytes) -> bytes:
        return data


def _lines(text: str) -> int:
    return sum(1 for line in text.splitlines() if line.strip())


def _sample_indices(count: int) -> list[int]:
    """Return up to 3 representative page indices (interior quartiles for 4+ pages)."""
    if count <= 3:
        return list(range(count))
    return [count // 4, count // 2, (3 * count) // 4]


def _layers(pages) -> list[str]:
    """Each page's text layer: pypdf's plain mode, or its layout mode for the whole file
    when plain mode broke the lines apart (text scaled through the text matrix)."""
    plain = [page.extract_text() or "" for page in pages]
    non_empty = [idx for idx, text in enumerate(plain) if _lines(text)]
    if not non_empty:
        return plain
    sample_idxs = [non_empty[i] for i in _sample_indices(len(non_empty))]
    sample_layout: dict[int, str] = {}
    try:
        for idx in sample_idxs:
            sample_layout[idx] = pages[idx].extract_text(extraction_mode="layout") or ""
    except Exception:  # noqa: BLE001 - layout mode fails on fonts plain mode reads
        return plain
    sample_ratios = [
        _lines(plain[idx]) / _lines(sample_layout[idx])
        for idx in sample_idxs
        if _lines(sample_layout[idx])
    ]
    if not sample_ratios or median(sample_ratios) < FRAGMENTED:
        return plain
    try:
        layout = [
            sample_layout[idx]
            if idx in sample_layout
            else (pages[idx].extract_text(extraction_mode="layout") or "")
            for idx in range(len(pages))
        ]
    except Exception:  # noqa: BLE001 - layout mode fails on fonts plain mode reads
        return plain
    ratios = [_lines(p) / _lines(lay) for p, lay in zip(plain, layout) if _lines(lay)]
    if not ratios or median(ratios) < FRAGMENTED:
        return plain
    # Layout mode puts a table row on one line; mark its columns like DOCX cells. It drops
    # rotated text, so a page left blank keeps its plain text.
    return [_COLUMN_GAP.sub(" | ", lay) if lay.strip() else p for p, lay in zip(plain, layout)]


def _read_page(page, layer: str, read) -> tuple[str, bool]:
    """The page's text layer, with OCR of its biggest picture when it says almost nothing
    (a scan), and whether the page stays unread.

    Many fonts map the hyphen they draw to U+00AD (soft hyphen); in a text layer it is a
    visible "-", so it is read as one and a quote matches what the page shows.
    """
    layer = "\n".join(
        " ".join(line.split())
        for line in layer.replace("\xad", "-").splitlines()
        if line.strip()
    )
    if is_garbled(layer):
        ocr_text, _ = page_text("", lambda: _pictures(page), read)
        return (ocr_text if len(ocr_text) >= len(layer) // 2 else layer), False
    return page_text(layer, lambda: _pictures(page), read)


def _pictures(page) -> list:
    """The page's pictures, turned the way the page is shown; None for each that pypdf
    cannot decode."""
    try:
        images = page.images
        count = len(images)
    except Exception:  # noqa: BLE001 - pypdf raises many types for odd resources
        return []
    pictures = []
    for index in range(count):
        try:
            picture = images[index].image
            if picture is not None and page.rotation % 360:
                picture = picture.rotate(-page.rotation, expand=True)
            pictures.append(picture)
        except Exception:  # noqa: BLE001 - and for odd image streams
            pictures.append(None)
    return pictures


def looks_scanned(pages: list[str]) -> bool:
    return sum(not text for text in pages) > SCANNED_RATIO * len(pages)
