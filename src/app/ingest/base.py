"""What every document format shares: errors, the upload limit and page splitting.

Document text is data only, never a prompt (spec 12.3).
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from io import BytesIO
from zipfile import BadZipFile, ZipFile, ZipInfo

MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_UNZIPPED_BYTES = 100 * 1024 * 1024
MAX_FILE_NAME_CHARS = 255
PAGE_CHARS = 3000  # a "page" for formats without real pages (spec 9.2)


@dataclass(frozen=True)
class Extracted:
    """A file's pages in order, and the numbers (from 1) of those with no text, or with a
    big picture that could not be read."""

    pages: list[str]
    unreadable: tuple[int, ...] = ()


class InvalidFileName(ValueError):
    """The upload file name is empty, oversized, or contains traversal/control characters."""

    code = "invalid_file_name"


class InvalidDocument(ValueError):
    """The file is of a supported type but cannot be read. `code` is the API error."""

    code = "invalid_file"


class UnsupportedType(ValueError):
    """The file name and leading bytes do not match any format we read."""


def sanitize_file_name(raw: str | None) -> str:
    """Keep a safe base name for an uploaded source; reject traversal, control chars, or oversized names."""
    text_name = raw or ""
    if any(ord(ch) < 32 or 0x7F <= ord(ch) <= 0x9F for ch in text_name):
        raise InvalidFileName("control character in file name")
    parts = text_name.replace("\\", "/").split("/")
    if any(part.strip() == ".." for part in parts):
        raise InvalidFileName("path traversal segment in file name")
    # Browsers may send a Windows path; keep only the base name.
    name = parts[-1].strip()
    if not 1 <= len(name) <= MAX_FILE_NAME_CHARS or name in {".", ".."}:
        raise InvalidFileName("empty, dot, or oversized file name")
    return name


class DocumentFormat(ABC):
    """One readable file type: how to recognise it and how to split it into pages."""

    media_type: str
    extensions: tuple[str, ...]
    magic: bytes

    def matches(self, file_name: str, data: bytes) -> bool:
        """Name and content must agree; an empty file is left for read() to reject."""
        return file_name.lower().endswith(self.extensions) and (
            not data or self.sniff(data)
        )

    def sniff(self, data: bytes) -> bool:
        return data.startswith(self.magic)

    @abstractmethod
    def extract(self, data: bytes) -> Extracted:
        """One string per page, in order. Raises InvalidDocument or UnsupportedType."""

    def read(self, data: bytes) -> list[str]:
        return self.extract(data).pages

    def as_pdf(self, data: bytes) -> bytes | None:
        """The pages as a PDF the vision model can look at, or None when there is nothing
        to see beyond the text (spec 9.2: diagrams, scans and photos)."""
        return None


def check_package(data: bytes, required: str) -> list[ZipInfo]:
    """Entries of an Office (zip) package that contains ``required``.

    Zip bomb guard: zipfile never inflates an entry past its declared size, so the
    declared sizes bound what reading the package can cost.
    """
    try:
        with ZipFile(BytesIO(data)) as package:
            entries = package.infolist()
    except (BadZipFile, ValueError, OSError) as exc:
        raise InvalidDocument(type(exc).__name__) from exc
    if required not in {entry.filename for entry in entries}:
        raise UnsupportedType(f"zip archive has no {required}")
    if sum(entry.file_size for entry in entries) > MAX_UNZIPPED_BYTES:
        raise InvalidDocument("unzipped size over limit")
    return entries


def split_text(text: str, limit: int = PAGE_CHARS) -> list[str]:
    """Cut text into pieces of at most `limit` characters, at a line or word break if any.

    A line break in the window's second half wins over a later space, so a heading such as
    "Chapter 2. Sorting" stays on one page for the line-based syllabus parser.
    """
    pieces = []
    text = text.strip()
    while len(text) > limit:
        line_break = text.rfind("\n", 0, limit + 1)
        cut = line_break if line_break >= limit // 2 else max(
            line_break, text.rfind(" ", 0, limit + 1))
        if cut <= 0:
            cut = limit
        pieces.append(text[:cut].strip())
        text = text[cut:].strip()
    if text:
        pieces.append(text)
    return pieces
