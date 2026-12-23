"""Plain text pasted from a course page, cut into PAGE_CHARS pieces."""

import re
import unicodedata

from app.ingest.base import DocumentFormat, Extracted, InvalidDocument, split_text
from app.ingest.pdf import PdfFormat
from app.ingest.word import DocxFormat

_INVISIBLE_WORD_CHARS = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff\u00ad]")
_NUMBERED_PREFIX = re.compile(r"\d+(?:\.\d+)*[.)]")
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")
_UTF32_LE_BOM = b"\xff\xfe\x00\x00"


def _vietnamese_letters() -> frozenset[str]:
    vowels = "aăâeêioôơuưy"
    tones = ("", "\u0300", "\u0301", "\u0303", "\u0309", "\u0323")
    letters = {
        unicodedata.normalize("NFC", vowel + tone) for vowel in vowels for tone in tones
    }
    letters |= {"đ"}
    return frozenset(letters | {letter.upper() for letter in letters})


_VIETNAMESE_LETTERS = _vietnamese_letters()
_CP1258_IGNORED_PUNCTUATION = frozenset("•–—‘’“”…₫\xa0")


def _decode_windows_vietnamese(data: bytes) -> str | None:
    """Read Windows-1258, the old Windows Vietnamese code page, only when it clearly is one.

    Notepad on an older Vietnamese Windows saves "ANSI" text this way. Any single-byte
    file decodes as cp1258, so it is accepted only when at least 90% of non-ASCII
    characters (ignoring common cp1258 punctuation and NBSP) are Vietnamese letters and
    at least one is outside Latin-1 (ă, ơ, ư, đ, ạ, ...).
    """
    try:
        text = unicodedata.normalize("NFC", data.decode("cp1258"))
    except UnicodeDecodeError:
        return None
    non_ascii = [
        char for char in text if ord(char) > 127 and char not in _CP1258_IGNORED_PUNCTUATION
    ]
    vietnamese = [char for char in non_ascii if char in _VIETNAMESE_LETTERS]
    if not any(ord(char) > 0xFF for char in vietnamese):
        return None
    return text if len(vietnamese) >= 0.9 * len(non_ascii) else None


def _has_utf16_bom(data: bytes) -> bool:
    return data.startswith(_UTF16_BOMS) and not data.startswith(_UTF32_LE_BOM)


def _normalize_line(raw: str) -> str:
    """Collapse whitespace while preserving Word/Docs tab-separated table structure."""
    if "\t" not in raw:
        return " ".join(raw.split())
    stripped = raw.strip()
    if not stripped:
        return ""
    cells = [" ".join(part.split()) for part in re.split(r"\t+", stripped)]
    cells = [cell for cell in cells if cell]
    if not cells:
        return ""
    if len(cells) == 1:
        return cells[0]
    # Word copies bulleted lists as "<bullet>\t<item>" (e.g. "\uf0b7\tWeek 1: ...").
    if len(cells[0]) == 1 and not cells[0].isalnum():
        cells = [f"{cells[0]} {cells[1]}", *cells[2:]]
        if len(cells) == 1:
            return cells[0]
    # Numbered Word headings/lists ("1.\tCOURSE DESCRIPTION") or "Course:\tValue".
    if len(cells) == 2 and (
        _NUMBERED_PREFIX.fullmatch(cells[0]) or cells[0].endswith((":", "："))
    ):
        return f"{cells[0]} {cells[1]}"
    return " | ".join(cells)


class TextFormat(DocumentFormat):
    media_type = "text/plain"
    extensions = (".txt",)
    magic = b""

    def sniff(self, data: bytes) -> bool:
        # A PDF, DOCX or other binary renamed to .txt is refused, not read as garbage.
        # Windows Notepad's "Unicode" is UTF-16 with a byte-order mark, full of NUL bytes.
        return not data.startswith((PdfFormat.magic, DocxFormat.magic)) and (
            _has_utf16_bom(data) or b"\x00" not in data[:1024]
        )

    def extract(self, data: bytes) -> Extracted:
        try:
            text = data.decode("utf-16" if _has_utf16_bom(data) else "utf-8-sig")
        except UnicodeDecodeError as exc:
            legacy = None if _has_utf16_bom(data) else _decode_windows_vietnamese(data)
            if legacy is None:
                raise InvalidDocument("not UTF-8 or UTF-16") from exc
            text = legacy
        if "\x00" in text:
            raise InvalidDocument("binary content")
        cleaned = _INVISIBLE_WORD_CHARS.sub("", text)
        lines = (_normalize_line(line) for line in cleaned.splitlines())
        pages = split_text("\n".join(line for line in lines if line))
        if not pages:
            raise InvalidDocument("no text")
        return Extracted(pages)
