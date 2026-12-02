"""Text of a page that is only a picture (a photo, a scan), read by Tesseract (#226).

Tesseract reads the letters as printed; unlike a vision model it cannot reword a
question, which is what lets a scanned exercise sheet be quoted. Without the
tesseract binary or its Vietnamese data a picture has no text, as before.
"""

import logging
from functools import cache

import pytesseract
from PIL import Image

# The Vietnamese model alone: it reads the Latin letters of English words and code too,
# while adding "eng" makes Tesseract read Vietnamese words as unaccented English.
LANGUAGES = "vie"
OCR_TIMEOUT_SECONDS = 20
log = logging.getLogger(__name__)


def ocr(image: Image.Image, *, timeout: float = OCR_TIMEOUT_SECONDS) -> str:
    """The picture's text, whitespace normalized within lines like a PDF text layer."""
    try:
        raw = pytesseract.image_to_string(
            image.convert("L"), lang=LANGUAGES, timeout=timeout
        )
    except TimeoutError:
        log.warning(
            "OCR timed out after %ss: picture is read as having no text", timeout
        )
        return ""
    except RuntimeError as exc:
        if "timeout" in str(exc).lower():
            log.warning(
                "OCR timed out after %ss: picture is read as having no text", timeout
            )
            return ""
        _warn(type(exc).__name__)
        return ""
    except OSError as exc:  # binary or language data missing, or it failed
        _warn(type(exc).__name__)
        return ""
    return "\n".join(" ".join(line.split()) for line in raw.splitlines() if line.strip())


@cache
def _warn(reason: str) -> None:
    log.warning("OCR unavailable (%s): pictures are read as having no text", reason)
