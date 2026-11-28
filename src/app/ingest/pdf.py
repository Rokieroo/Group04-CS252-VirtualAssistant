"""PDF: one page of extracted text per PDF page (UC-01); a scanned page is OCR'd (#226)."""

from io import BytesIO

from pypdf import PdfReader

from app.ingest.base import DocumentFormat, InvalidDocument
from app.ingest.ocr import ocr

SCANNED_RATIO = 0.8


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
            pages = [_page_text(page) for page in reader.pages]
        except InvalidPdf:
            raise
        except Exception as exc:  # pypdf raises many types for malformed files
            raise InvalidPdf(type(exc).__name__) from exc
        if not pages:
            raise InvalidPdf("no pages")
        return pages

    def as_pdf(self, data: bytes) -> bytes:
        return data


def _page_text(page) -> str:
    """The page's text layer, or OCR of its biggest picture when it has none (a scan).

    Many fonts map the hyphen they draw to U+00AD (soft hyphen); in a text layer it is a
    visible "-", so it is read as one and a quote matches what the page shows.
    """
    layer = "\n".join(
        " ".join(line.split())
        for line in (page.extract_text() or "").replace("\xad", "-").splitlines()
        if line.strip()
    )
    return layer or _picture_text(page)


def _picture_text(page) -> str:
    try:
        pictures = [picture.image for picture in page.images if picture.image is not None]
    except Exception:  # noqa: BLE001 - pypdf raises many types for odd image streams
        # A picture it cannot decode leaves the page without text, as before OCR.
        return ""
    return ocr(max(pictures, key=lambda p: p.width * p.height)) if pictures else ""


def looks_scanned(pages: list[str]) -> bool:
    return sum(not text for text in pages) > SCANNED_RATIO * len(pages)
