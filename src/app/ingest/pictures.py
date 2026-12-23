"""What a page's picture says when its text says almost nothing (#226, #634).

Scans, and slides or Word files made of pictures, have no text of their own, or only a page
number or a scanner app's stamp. OCR reads the page's largest picture instead. A page whose
picture nobody could read is reported by number, so the learner hears about it.
"""

import re
import time
from collections.abc import Callable
from io import BytesIO

from PIL import Image

from app.ingest.ocr import OCR_TIMEOUT_SECONDS, ocr

# "Scanned with CamScanner" and a page number are still almost no text; most slides with a
# title and a line under it say more.
NEARLY_EMPTY_CHARS = 40
# Next to a short title: from about 300 x 300 a picture may hold a question, so it is read;
# from about 700 x 700 it is a page or a figure rather than a logo, so not being able to
# read it is worth a warning.
READ_PIXELS = 80_000
REPORT_PIXELS = 500_000
# OCR takes seconds per picture; past this one upload stops reading and lists the rest.
OCR_FILE_SECONDS = 120
# "3", "- 3 -", "Trang 2/3", "Page 2 of 3"; matched on a line with single spaces.
_PAGE_NUMBER = re.compile(
    r"(?i)(?:(?:trang|page) )?(?:[-–—] ?)?\d+(?: ?(?:/|of|trên) ?\d+)?(?: ?[-–—])?"
)


class PictureReader:
    """OCR for the pictures of one uploaded file, OCR_FILE_SECONDS in all."""

    def __init__(self):
        self._deadline = time.monotonic() + OCR_FILE_SECONDS

    def __call__(self, picture: Image.Image) -> str:
        left = self._deadline - time.monotonic()
        if left <= 0:
            return ""
        try:
            picture.load()
        except Exception:  # noqa: BLE001 - Pillow raises many types for damaged pictures
            return ""
        return ocr(picture, timeout=min(OCR_TIMEOUT_SECONDS, left))


def decode(data: bytes) -> Image.Image | None:
    """An embedded picture, its pixels not read yet; None for one Pillow does not know or
    that would unpack to more than it considers safe (a decompression bomb)."""
    try:
        picture = Image.open(BytesIO(data))
    except Exception:  # noqa: BLE001 - Pillow raises many types for odd files
        return None
    return picture if _pixels(picture) <= Image.MAX_IMAGE_PIXELS else None


def nearly_empty(text: str) -> bool:
    """Whether a page's text is no more than a page number, a stamp or a short title."""
    return sum(ch.isalnum() for ch in _words(text)) < NEARLY_EMPTY_CHARS


def page_text(
    layer: str, pictures: Callable[[], list], read: Callable[[Image.Image], str]
) -> tuple[str, bool]:
    """(the page's text, whether it has none or a big picture that nobody could read).

    ``pictures`` gives the page's pictures, None for one that cannot be opened; it is
    called only for a page that needs it, since opening them is slow.
    """
    if not nearly_empty(layer):
        return layer, False
    shown = pictures()
    if not shown:
        return layer, not layer
    # A page number above a scanned question would end up inside the question before it.
    words = _words(layer)
    largest = max((p for p in shown if p is not None), key=_pixels, default=None)
    pixels = _pixels(largest) if largest is not None else 0
    found = read(largest) if pixels >= (READ_PIXELS if words else 1) else ""
    if found:
        return "\n".join(part for part in (words, found) if part), False
    return words, not words or pixels >= REPORT_PIXELS


def _pixels(picture) -> int:
    return picture.width * picture.height


def _words(text: str) -> str:
    """The text without the page numbers printed on lines of their own."""
    return "\n".join(
        line for line in text.splitlines() if not _PAGE_NUMBER.fullmatch(" ".join(line.split()))
    )
