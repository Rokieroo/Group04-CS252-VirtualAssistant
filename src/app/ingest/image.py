"""Photos (JPEG, PNG) of notes, whiteboards or exam papers: one page (#114, #226).

A photo has no text layer: its page text is what OCR reads off it, and the vision
pass, which reads PDFs, gets the photo wrapped as a one-page PDF.
"""

import warnings
from io import BytesIO

from PIL import Image, ImageOps

from app.ingest.base import DocumentFormat, Extracted, InvalidDocument
from app.ingest.ocr import ocr


class _ImageFormat(DocumentFormat):
    def extract(self, data: bytes) -> Extracted:
        text = ocr(self._open(data))
        return Extracted([text], () if text else (1,))

    def as_pdf(self, data: bytes) -> bytes:
        output = BytesIO()
        self._open(data).convert("RGB").save(output, "PDF")
        return output.getvalue()

    @staticmethod
    def _open(data: bytes) -> Image.Image:
        # A decompression bomb is refused, not just warned about.
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            try:
                image = Image.open(BytesIO(data))
                image.load()
            except (OSError, ValueError, Image.DecompressionBombError,
                    Image.DecompressionBombWarning) as exc:
                raise InvalidDocument(type(exc).__name__) from exc
        try:  # a phone saves a photo as the sensor saw it and notes which way is up
            return ImageOps.exif_transpose(image)
        except Exception:  # noqa: BLE001 - a damaged note is no reason to refuse the photo
            return image


class JpegFormat(_ImageFormat):
    media_type = "image/jpeg"
    extensions = (".jpg", ".jpeg")
    magic = b"\xff\xd8\xff"


class PngFormat(_ImageFormat):
    media_type = "image/png"
    extensions = (".png",)
    magic = b"\x89PNG\r\n\x1a\n"
