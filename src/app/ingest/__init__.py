"""Ingest: reads uploaded PDF, DOCX, PPTX, photos or plain text into per-page text (spec 6.1, 9.2)."""

import unicodedata

from app.ingest.base import (
    MAX_FILE_NAME_CHARS,
    MAX_UPLOAD_BYTES,
    PAGE_CHARS,
    DocumentFormat,
    Extracted,
    InvalidDocument,
    InvalidFileName,
    UnsupportedType,
    sanitize_file_name,
)
from app.ingest.image import JpegFormat, PngFormat
from app.ingest.pdf import InvalidPdf, PdfFormat, looks_scanned
from app.ingest.slides import PptxFormat
from app.ingest.text import TextFormat
from app.ingest.word import DocxFormat

FORMATS: tuple[DocumentFormat, ...] = (
    PdfFormat(), DocxFormat(), PptxFormat(), JpegFormat(), PngFormat(), TextFormat()
)
_BY_MEDIA_TYPE = {document.media_type: document for document in FORMATS}
PDF = PdfFormat.media_type

__all__ = [
    "FORMATS",
    "MAX_FILE_NAME_CHARS",
    "MAX_UPLOAD_BYTES",
    "PAGE_CHARS",
    "PDF",
    "DocumentFormat",
    "DocxFormat",
    "Extracted",
    "InvalidDocument",
    "InvalidFileName",
    "InvalidPdf",
    "PdfFormat",
    "PptxFormat",
    "TextFormat",
    "UnsupportedType",
    "as_pdf",
    "detect_media_type",
    "extract_pages",
    "looks_scanned",
    "read_document",
    "sanitize_file_name",
]


def detect_media_type(file_name: str, data: bytes) -> str:
    """The media type whose extension and leading bytes both match; never trusts the client."""
    for document in FORMATS:
        if document.matches(file_name, data):
            return document.media_type
    raise UnsupportedType(file_name)


def read_document(data: bytes, media_type: str = PDF) -> Extracted:
    """The file's pages and which of them could not be read.

    Some files split accents off their letters; joined here, "Câu 1" is found as written.
    """
    document = _format(media_type).extract(data)
    return Extracted(
        [unicodedata.normalize("NFC", page) for page in document.pages], document.unreadable
    )


def extract_pages(data: bytes, media_type: str = PDF) -> list[str]:
    """One string per page. PDF is the default so Phase 1 callers keep working."""
    return read_document(data, media_type).pages


def as_pdf(data: bytes, media_type: str) -> bytes | None:
    """The upload as a PDF for the vision pass, or None when it has nothing to look at."""
    return _format(media_type).as_pdf(data)


def _format(media_type: str) -> DocumentFormat:
    document = _BY_MEDIA_TYPE.get(media_type)
    if document is None:
        raise UnsupportedType(media_type)
    return document
