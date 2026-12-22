"""PDF: one page of extracted text per PDF page (UC-01); a scanned page is OCR'd (#226)."""

import re
from io import BytesIO
from statistics import median

from pypdf import PdfReader

from app.ingest.base import DocumentFormat, InvalidDocument
from app.ingest.ocr import ocr

SCANNED_RATIO = 0.8
# Median plain/layout line ratio above which plain mode split every text run onto
# its own line: slide decks measure at most 1.6, the HUST syllabi 4 and up (#258).
FRAGMENTED = 2.5
_COLUMN_GAP = re.compile(r"(?<=\S) {3,}(?=\S)")
# Broken-font / CMap control and replacement characters (#494, #503).
GARBLED_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ufffd]")
GARBLED_MIN = 5


def garbled_char_count(text: str) -> int:
    return len(GARBLED_CHARS.findall(text))


class InvalidPdf(InvalidDocument):
    code = "invalid_pdf"


class PdfFormat(DocumentFormat):
    media_type = "application/pdf"
    extensions = (".pdf",)
    magic = b"%PDF"

    def read(self, data: bytes) -> list[str]:
        """Normalize whitespace within lines, preserving syllabus section boundaries."""
        try:
            reader = PdfReader(BytesIO(data))
            if reader.is_encrypted:
                raise InvalidPdf("encrypted")
            pages = [_page_text(page, text) for page, text in zip(reader.pages, _layers(reader.pages))]
        except InvalidPdf:
            raise
        except Exception as exc:  # pypdf raises many types for malformed files
            raise InvalidPdf(type(exc).__name__) from exc
        if not pages:
            raise InvalidPdf("no pages")
        return pages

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


# Page-number furniture ignored when checking whether a page holds real text (#634).
_PAGE_NUMBER_LINE = re.compile(
    r"(?i)^\s*(?:(?:trang|page)\s+\d+(?:\s*(?:/|of|trên)\s*\d+)?|-\s*\d+\s*-|\d+(?:\s*/\s*\d+)?)\s*$"
)
_SPARSE_TEXT_CHARS = 40
_LARGE_IMAGE_MIN_SIDE = 200
_LARGE_IMAGE_MIN_AREA = 80_000


def _meaningful_text(layer: str) -> str:
    return "\n".join(
        line for line in layer.splitlines() if line.strip() and not _PAGE_NUMBER_LINE.match(line)
    ).strip()


def _largest_picture(page):
    try:
        pictures = [picture.image for picture in page.images if picture.image is not None]
    except Exception:  # noqa: BLE001 - pypdf raises many types for odd image streams
        return None
    return max(pictures, key=lambda p: p.width * p.height) if pictures else None


def _has_large_picture(image) -> bool:
    return (
        image is not None
        and image.width >= _LARGE_IMAGE_MIN_SIDE
        and image.height >= _LARGE_IMAGE_MIN_SIDE
        and (image.width * image.height) >= _LARGE_IMAGE_MIN_AREA
    )


def _page_text(page, layer: str) -> str:
    """The page's text layer, or OCR of its biggest picture when blank, garbled, or scan-like.

    Many fonts map the hyphen they draw to U+00AD (soft hyphen); in a text layer it is a
    visible "-", so it is read as one and a quote matches what the page shows.
    """
    layer = "\n".join(
        " ".join(line.split())
        for line in layer.replace("\xad", "-").splitlines()
        if line.strip()
    )
    if not layer:
        return _picture_text(page)
    if garbled_char_count(layer) >= GARBLED_MIN:
        ocr_text = _picture_text(page)
        if len(ocr_text) >= len(layer) // 2:
            return ocr_text
        return layer
    meaningful = _meaningful_text(layer)
    if len(meaningful) < _SPARSE_TEXT_CHARS:
        picture = _largest_picture(page)
        if _has_large_picture(picture):
            ocr_text = ocr(picture)
            if len(ocr_text.strip()) > len(meaningful):
                return ocr_text
            if not ocr_text and not meaningful:
                return ""
    return layer


def _picture_text(page) -> str:
    picture = _largest_picture(page)
    return ocr(picture) if picture is not None else ""


def looks_scanned(pages: list[str]) -> bool:
    return sum(not text for text in pages) > SCANNED_RATIO * len(pages)
