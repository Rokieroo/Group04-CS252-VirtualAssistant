"""Unreadable-page detection, nearly-empty OCR, NFC normalization and per-file OCR budget."""

import struct
import time
import unicodedata
from io import BytesIO
from zipfile import ZipFile

import docx
import pytest
from docx.oxml import OxmlElement, parse_xml
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.ingest import (
    PAGE_CHARS,
    PDF,
    DocxFormat,
    Extracted,
    InvalidDocument,
    PptxFormat,
    extract_pages,
    read_document,
)
from app.ingest import ocr as ocr_mod
from app.ingest import pictures as pictures_mod
from app.ingest.pictures import READ_PIXELS, REPORT_PIXELS, nearly_empty

P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
V_NS = "urn:schemas-microsoft-com:vml"
MC_NS = "http://schemas.openxmlformats.org/markup-compatibility/2006"

LARGE = (1000, 600)
MEDIUM = (400, 300)
SMALL = (100, 100)
NORMAL_TEXT = (
    "Lecture notes on binary search trees, balanced rotations and traversal algorithms."
)


def png_bytes(size: tuple[int, int] = LARGE, color: str = "white") -> bytes:
    buf = BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def emf_bytes() -> bytes:
    """Minimal EMF header bytes that Pillow's WmfImagePlugin cannot decode."""
    return struct.pack("<II", 1, 108) + b"\x00" * 32 + b" EMF" + b"\x00" * 64


def saved_docx(document) -> bytes:
    buf = BytesIO()
    document.save(buf)
    return buf.getvalue()


def _text_pdf_page(writer: PdfWriter, lines: list[str]):
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    page = writer.add_blank_page(612, 792)
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    ops = []
    for i, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"BT /F1 12 Tf 72 {720 - 18 * i} Td ({escaped}) Tj ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(ops).encode("latin-1"))
    page.replace_contents(stream)
    return page


def _image_pdf_page(size: tuple[int, int]):
    buf = BytesIO()
    Image.new("RGB", size, "white").save(buf, "PDF")
    return PdfReader(BytesIO(buf.getvalue())).pages[0]


def make_mixed_pdf(specs: list[dict]) -> bytes:
    """Build a multi-page PDF from page specs: text lines, optional image size, or raw content."""
    writer = PdfWriter()
    for spec in specs:
        lines = spec.get("lines")
        image_size = spec.get("image")
        raw_content = spec.get("content")
        if lines is not None:
            page = _text_pdf_page(writer, lines)
            if image_size is not None:
                page.merge_page(_image_pdf_page(image_size))
        elif image_size is not None:
            writer.add_page(_image_pdf_page(image_size))
        else:
            page = writer.add_blank_page(612, 792)
            if raw_content is not None:
                stream = DecodedStreamObject()
                stream.set_data(raw_content)
                page.replace_contents(stream)
    out = BytesIO()
    writer.write(out)
    return out.getvalue()


def make_pptx(slides: list[dict], media: dict[str, bytes] | None = None) -> bytes:
    """Build a minimal PPTX zip with optional text, embedded/linked images, or custom XML."""
    media = media or {}
    buf = BytesIO()
    with ZipFile(buf, "w") as package:
        ids = "".join(
            f'<p:sldId id="{255 + n}" r:id="rId{n}"/>'
            for n in range(1, len(slides) + 1)
        )
        package.writestr(
            "ppt/presentation.xml",
            f'<p:presentation xmlns:p="{P_NS}" xmlns:r="{R_NS}">'
            f"<p:sldIdLst>{ids}</p:sldIdLst></p:presentation>",
        )
        pres_rels = "".join(
            f'<Relationship Id="rId{n}" Target="slides/slide{n}.xml"/>'
            for n in range(1, len(slides) + 1)
        )
        package.writestr(
            "ppt/_rels/presentation.xml.rels",
            f'<Relationships xmlns="{REL_NS}">{pres_rels}</Relationships>',
        )
        for name, blob in media.items():
            package.writestr(f"ppt/media/{name}", blob)

        for n, slide in enumerate(slides, 1):
            shapes = []
            if text := slide.get("text"):
                paras = "".join(
                    f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>"
                    for line in text.split("\n")
                )
                shapes.append(f"<p:sp><p:txBody>{paras}</p:txBody></p:sp>")
            if extra_xml := slide.get("xml"):
                shapes.append(extra_xml)
            rels = []
            for idx, target in enumerate(slide.get("images", ()), 1):
                rel_id = f"rIdImg{idx}"
                if isinstance(target, tuple):
                    target_path, mode = target
                    mode_attr = f' TargetMode="{mode}"' if mode else ""
                else:
                    target_path, mode_attr = f"../media/{target}", ""
                rels.append(
                    f'<Relationship Id="{rel_id}" Target="{target_path}"{mode_attr}/>'
                )
                shapes.append(
                    f'<p:pic><p:blipFill><a:blip r:embed="{rel_id}"/></p:blipFill></p:pic>'
                )
            package.writestr(
                f"ppt/slides/slide{n}.xml",
                f'<p:sld xmlns:p="{P_NS}" xmlns:a="{A_NS}" xmlns:r="{R_NS}">'
                f"<p:cSld><p:spTree>{''.join(shapes)}</p:spTree></p:cSld></p:sld>",
            )
            if rels:
                package.writestr(
                    f"ppt/slides/_rels/slide{n}.xml.rels",
                    f'<Relationships xmlns="{REL_NS}">{"".join(rels)}</Relationships>',
                )
    return buf.getvalue()


def _stub_missing_tesseract(monkeypatch):
    def missing(image, lang, timeout=0):
        raise ocr_mod.pytesseract.TesseractNotFoundError()

    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_string", missing)


def test_page_numbers_and_a_scanner_stamp_are_almost_no_text():
    small, medium, large = (width * height for width, height in (SMALL, MEDIUM, LARGE))
    assert small < READ_PIXELS <= medium < REPORT_PIXELS <= large
    assert nearly_empty("Scanned with CamScanner\nPage 2 of 3")
    assert nearly_empty("\n".join(f"Trang {n}/90" for n in range(1, 91)))
    assert not nearly_empty(NORMAL_TEXT)


def test_a_page_number_line_is_matched_in_linear_time():
    started = time.perf_counter()
    assert nearly_empty("3" + " " * 200_000 + "x")
    assert time.perf_counter() - started < 1


@pytest.mark.parametrize("footer", ["3", "- 3 -", "Trang 2/3", "Page 2 of 3", "2/3"])
def test_pdf_scan_with_only_page_number_is_ocrd_and_number_dropped(monkeypatch, footer):
    pdf = make_mixed_pdf([{"lines": [footer], "image": LARGE}])
    calls = []

    def fake_ocr(image, lang, timeout=0):
        calls.append(image.size)
        return "Cau 1. Tinh tong tu 1 den n."

    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_string", fake_ocr)
    result = read_document(pdf, PDF)
    assert result == Extracted(pages=["Cau 1. Tinh tong tu 1 den n."], unreadable=())
    assert calls == [LARGE]


def test_pdf_scanner_stamp_plus_large_picture_keeps_both_texts(monkeypatch):
    pdf = make_mixed_pdf(
        [{"lines": ["Scanned with CamScanner", "Page 1 of 3"], "image": LARGE}]
    )
    monkeypatch.setattr(
        ocr_mod.pytesseract,
        "image_to_string",
        lambda image, lang, timeout=0: "Question 1: Define recursion.",
    )
    result = read_document(pdf, PDF)
    assert result == Extracted(
        pages=["Scanned with CamScanner\nQuestion 1: Define recursion."],
        unreadable=(),
    )


def test_pdf_scan_nobody_could_read_is_listed_and_its_page_number_is_not_its_text(monkeypatch):
    _stub_missing_tesseract(monkeypatch)
    pdf = make_mixed_pdf([{"lines": ["Trang 2/3"], "image": LARGE}])
    result = read_document(pdf, PDF)
    assert result == Extracted(pages=[""], unreadable=(1,))


def test_small_logo_on_nearly_empty_page_is_not_ocrd(monkeypatch):
    calls = []

    def fail_if_called(image, lang, timeout=0):
        calls.append(image.size)
        return "should not run"

    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_string", fail_if_called)

    pdf = make_mixed_pdf([{"lines": ["Cover"], "image": SMALL}])
    assert read_document(pdf, PDF) == Extracted(pages=["Cover"], unreadable=())

    deck = make_pptx(
        [{"text": "Cover", "images": ["logo.png"]}],
        {"logo.png": png_bytes(SMALL)},
    )
    assert read_document(deck, PptxFormat.media_type) == Extracted(
        pages=["Cover"], unreadable=()
    )

    doc = docx.Document()
    doc.add_paragraph("Cover")
    doc.add_picture(BytesIO(png_bytes(SMALL)))
    assert read_document(saved_docx(doc), DocxFormat.media_type) == Extracted(
        pages=["Cover"], unreadable=()
    )
    assert calls == []


def test_medium_picture_under_a_title_is_read_but_not_reported_when_it_cannot_be(monkeypatch):
    """It may be a question or a logo: worth a try, not worth a warning."""
    deck = make_pptx(
        [{"text": "Bài tập", "images": ["question.png"]}],
        {"question.png": png_bytes(MEDIUM)},
    )
    monkeypatch.setattr(
        ocr_mod.pytesseract,
        "image_to_string",
        lambda image, lang, timeout=0: "Câu 1. Tính 2 + 3?",
    )
    assert read_document(deck, PptxFormat.media_type) == Extracted(
        pages=["Bài tập\nCâu 1. Tính 2 + 3?"], unreadable=()
    )
    _stub_missing_tesseract(monkeypatch)
    assert read_document(deck, PptxFormat.media_type) == Extracted(
        pages=["Bài tập"], unreadable=()
    )


def test_normal_text_page_with_large_picture_is_never_ocrd(monkeypatch):
    calls = []

    def fail_if_called(image, lang, timeout=0):
        calls.append(image.size)
        return "unexpected"

    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_string", fail_if_called)

    pdf = make_mixed_pdf([{"lines": [NORMAL_TEXT], "image": LARGE}])
    assert read_document(pdf, PDF) == Extracted(pages=[NORMAL_TEXT], unreadable=())

    deck = make_pptx(
        [{"text": NORMAL_TEXT, "images": ["big.png"]}],
        {"big.png": png_bytes(LARGE)},
    )
    assert read_document(deck, PptxFormat.media_type) == Extracted(
        pages=[NORMAL_TEXT], unreadable=()
    )

    doc = docx.Document()
    doc.add_paragraph(NORMAL_TEXT)
    doc.add_picture(BytesIO(png_bytes(LARGE)))
    assert read_document(saved_docx(doc), DocxFormat.media_type) == Extracted(
        pages=[NORMAL_TEXT], unreadable=()
    )
    assert calls == []


def test_without_tesseract_picture_only_pages_are_listed_by_number(monkeypatch):
    _stub_missing_tesseract(monkeypatch)

    # PDF: text on 1, image on 2, text on 3, image on 4.
    pdf = make_mixed_pdf([
        {"lines": ["Page 1 text"]},
        {"image": LARGE},
        {"lines": ["Page 3 text"]},
        {"image": SMALL},
    ])
    assert read_document(pdf, PDF) == Extracted(
        pages=["Page 1 text", "", "Page 3 text", ""],
        unreadable=(2, 4),
    )

    # PPTX: text on slide 1, picture-only on slide 2, text on slide 3.
    deck = make_pptx(
        [
            {"text": "Slide 1"},
            {"images": ["scan.png"]},
            {"text": "Slide 3"},
        ],
        {"scan.png": png_bytes(LARGE)},
    )
    assert read_document(deck, PptxFormat.media_type) == Extracted(
        pages=["Slide 1", "", "Slide 3"],
        unreadable=(2,),
    )

    # DOCX: text / picture-only / text -> 3 pages with the right numbers.
    doc = docx.Document()
    doc.add_paragraph("Page one")
    doc.add_page_break()
    doc.add_picture(BytesIO(png_bytes(LARGE)))
    doc.add_page_break()
    doc.add_paragraph("Page three")
    assert read_document(saved_docx(doc), DocxFormat.media_type) == Extracted(
        pages=["Page one", "", "Page three"],
        unreadable=(2,),
    )

    # Photo: single page listed as unreadable when OCR returns nothing.
    assert read_document(png_bytes(SMALL), "image/png") == Extracted(
        pages=[""], unreadable=(1,)
    )


def test_photo_with_short_ocr_text_is_not_listed_unreadable(monkeypatch):
    monkeypatch.setattr(
        ocr_mod.pytesseract,
        "image_to_string",
        lambda image, lang, timeout=0: "A",
    )
    assert read_document(png_bytes(SMALL), "image/png") == Extracted(
        pages=["A"], unreadable=()
    )


def _seen_by_ocr(monkeypatch):
    """Which corner of each picture sent to OCR is black; the sheets below have it top left."""
    seen = []

    def read(image, *, timeout):
        corners = {
            "top left": (5, 5),
            "top right": (image.width - 6, 5),
            "bottom left": (5, image.height - 6),
            "bottom right": (image.width - 6, image.height - 6),
        }
        seen.append([name for name, at in corners.items() if image.convert("L").getpixel(at) < 99])
        return "Câu 1. Tính tổng 2 + 3?"

    monkeypatch.setattr("app.ingest.image.ocr", lambda image: read(image, timeout=0))
    monkeypatch.setattr("app.ingest.pictures.ocr", read)
    return seen


def _sheet() -> Image.Image:
    sheet = Image.new("RGB", (900, 600), "white")
    sheet.paste("black", (0, 0, 60, 60))
    return sheet


def test_a_photo_taken_sideways_is_turned_before_it_is_read(monkeypatch):
    seen = _seen_by_ocr(monkeypatch)
    exif, out = Image.Exif(), BytesIO()
    exif[0x0112] = 6  # shown turned 90 degrees clockwise
    _sheet().rotate(90, expand=True).save(out, "JPEG", exif=exif)
    assert read_document(out.getvalue(), "image/jpeg").pages == ["Câu 1. Tính tổng 2 + 3?"]
    assert seen == [["top left"]]


@pytest.mark.parametrize("turn", [90, 180, 270])
def test_a_scan_on_a_turned_pdf_page_is_read_upright(monkeypatch, turn):
    seen = _seen_by_ocr(monkeypatch)
    scan, out = BytesIO(), BytesIO()
    _sheet().rotate(turn, expand=True).save(scan, "PDF")
    writer = PdfWriter()
    writer.add_page(PdfReader(scan).pages[0]).rotate(turn)
    writer.write(out)
    assert read_document(out.getvalue(), PDF).pages == ["Câu 1. Tính tổng 2 + 3?"]
    assert seen == [["top left"]]


def test_docx_picture_only_page_is_ocrd_and_short_ocr_is_readable(monkeypatch):
    monkeypatch.setattr(
        ocr_mod.pytesseract,
        "image_to_string",
        lambda image, lang, timeout=0: "OK",
    )
    doc = docx.Document()
    doc.add_paragraph("Page one")
    doc.add_page_break()
    doc.add_picture(BytesIO(png_bytes(LARGE)))
    doc.add_page_break()
    doc.add_paragraph("Page three")
    # Short OCR text is still considered read, never listed as unreadable.
    assert read_document(saved_docx(doc), DocxFormat.media_type) == Extracted(
        pages=["Page one", "OK", "Page three"],
        unreadable=(),
    )


def _drawing(content: str):
    """A run with a drawing, as Word writes text boxes and charts."""
    return parse_xml(
        f'<w:r xmlns:w="{W_NS}" xmlns:mc="{MC_NS}" xmlns:a="{A_NS}" '
        'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape" '
        'xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart">'
        f'<mc:AlternateContent><mc:Choice Requires="wps"><w:drawing>{content}</w:drawing>'
        "</mc:Choice></mc:AlternateContent></w:r>"
    )


def test_docx_reads_text_boxes_and_keeps_the_place_of_a_chart():
    doc = docx.Document()
    doc.add_paragraph("Đề số 1")
    doc.add_paragraph()._p.append(_drawing(
        "<wps:wsp><wps:txbx><w:txbxContent><w:p><w:r><w:t>Câu 1. Ngăn xếp là gì?</w:t></w:r></w:p>"
        "</w:txbxContent></wps:txbx></wps:wsp>"
    ))
    doc.add_page_break()
    doc.add_paragraph()._p.append(
        _drawing("<a:graphic><a:graphicData><c:chart/></a:graphicData></a:graphic>")
    )
    doc.add_page_break()
    doc.add_paragraph("Trang cuối")
    assert read_document(saved_docx(doc), DocxFormat.media_type) == Extracted(
        pages=["Đề số 1\nCâu 1. Ngăn xếp là gì?", "", "Trang cuối"], unreadable=(2,)
    )


def test_docx_unreadable_page_numbers_reflect_split_text_and_table_vml_alt_content(monkeypatch):
    _stub_missing_tesseract(monkeypatch)
    doc = docx.Document()
    # Long page 1 that split_text cuts into 2 pieces.
    doc.add_paragraph(("Word " * 120 + "\n") * 6)
    doc.add_page_break()
    # Duplicate rendered break after hard break still adds no empty page.
    p_dup = doc.add_paragraph()
    p_dup.add_run()._r.append(OxmlElement("w:lastRenderedPageBreak"))
    # Picture inside a table cell on the next page.
    table = doc.add_table(rows=1, cols=1)
    table.cell(0, 0).paragraphs[0].add_run().add_picture(BytesIO(png_bytes(LARGE)))
    doc.add_page_break()
    doc.add_paragraph("Final page")

    result = read_document(saved_docx(doc), DocxFormat.media_type)
    assert len(result.pages) == 4
    assert len(result.pages[0]) <= PAGE_CHARS
    assert result.pages[2] == ""
    assert result.pages[3] == "Final page"
    assert result.unreadable == (3,)

    # Empty DOCX with neither text nor pictures still raises InvalidDocument("no text").
    with pytest.raises(InvalidDocument, match="no text"):
        read_document(saved_docx(docx.Document()), DocxFormat.media_type)


def test_docx_vml_pict_and_alternate_content_deduplication(monkeypatch):
    calls = []

    def stub_ocr(image, lang, timeout=0):
        calls.append(image.size)
        return "Formula image text"

    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_string", stub_ocr)

    # Start with a real picture so the package has a valid related ImagePart rId.
    doc = docx.Document()
    p = doc.add_paragraph()
    p.add_run().add_picture(BytesIO(png_bytes(LARGE)))
    drawing_el = p._p.xpath(".//*[local-name()='drawing']")[0]
    blip_el = drawing_el.xpath(".//*[local-name()='blip']")[0]
    rel_id = blip_el.get(f"{{{R_NS}}}embed")

    # Replace the run with mc:AlternateContent (drawing in Choice, VML pict in Fallback).
    doc2 = docx.Document()
    p2 = doc2.add_paragraph()
    p2.add_run().add_picture(BytesIO(png_bytes(LARGE)))
    p2._p.clear()
    alt = parse_xml(
        f'<mc:AlternateContent xmlns:mc="{MC_NS}" xmlns:w="{W_NS}" '
        f'xmlns:a="{A_NS}" xmlns:r="{R_NS}" xmlns:v="{V_NS}">'
        '<mc:Choice Requires="wps">'
        f'<w:r><w:drawing><a:blip r:embed="{rel_id}"/></w:drawing></w:r>'
        "</mc:Choice>"
        "<mc:Fallback>"
        f'<w:r><w:pict><v:shape><v:imagedata r:id="{rel_id}"/></v:shape></w:pict></w:r>'
        "</mc:Fallback>"
        "</mc:AlternateContent>"
    )
    p2._p.append(alt)
    doc2.add_page_break()
    # Second page uses only legacy VML w:pict / v:imagedata.
    p3 = doc2.add_paragraph()
    p3._p.append(
        parse_xml(
            f'<w:r xmlns:w="{W_NS}" xmlns:v="{V_NS}" xmlns:r="{R_NS}">'
            f'<w:pict><v:shape><v:imagedata r:id="{rel_id}"/></v:shape></w:pict>'
            "</w:r>"
        )
    )

    result = read_document(saved_docx(doc2), DocxFormat.media_type)
    assert result == Extracted(
        pages=["Formula image text", "Formula image text"],
        unreadable=(),
    )
    # Exactly one OCR call per page (mc:Fallback was not counted a second time).
    assert len(calls) == 2


def test_pdf_pages_without_any_text_are_listed():
    pdf = make_mixed_pdf([
        {"lines": ["Intro page"]},
        {},  # blank: no /Contents
        {"content": b"0 0 100 100 re f\n"},  # a diagram drawn as shapes
        {"lines": ["4"]},  # only a page number, and nothing else to read
    ])
    assert read_document(pdf, PDF) == Extracted(
        pages=["Intro page", "", "", "4"], unreadable=(2, 3)
    )


def test_emf_broken_picture_and_decompression_bomb_never_fail_upload(monkeypatch):
    _stub_missing_tesseract(monkeypatch)

    # PPTX with EMF and truncated PNG on picture-only slides: upload succeeds, slides listed.
    deck = make_pptx(
        [
            {"text": "Intro"},
            {"images": ["diagram.emf"]},
            {"images": ["broken.png"]},
        ],
        {"diagram.emf": emf_bytes(), "broken.png": png_bytes(SMALL)[:20]},
    )
    assert read_document(deck, PptxFormat.media_type) == Extracted(
        pages=["Intro", "", ""],
        unreadable=(2, 3),
    )

    # DOCX with broken media bytes replacing the image part: upload succeeds, page listed.
    doc = docx.Document()
    doc.add_paragraph("Before")
    doc.add_page_break()
    doc.add_picture(BytesIO(png_bytes(SMALL)))
    raw_docx = saved_docx(doc)
    patched = BytesIO()
    with ZipFile(BytesIO(raw_docx), "r") as zin, ZipFile(patched, "w") as zout:
        for info in zin.infolist():
            blob = emf_bytes() if info.filename.startswith("word/media/") else zin.read(info.filename)
            zout.writestr(info, blob)
    assert read_document(patched.getvalue(), DocxFormat.media_type) == Extracted(
        pages=["Before", ""],
        unreadable=(2,),
    )

    # A decompression bomb is never unpacked (lower MAX_IMAGE_PIXELS to trigger the guard).
    monkeypatch.setattr(Image, "MAX_IMAGE_PIXELS", 500)
    bomb_deck = make_pptx(
        [{"text": "Trang 1/2", "images": ["huge.png"]}],
        {"huge.png": png_bytes((40, 40))},  # 1,600 px > 500 -> DecompressionBombError
    )
    assert read_document(bomb_deck, PptxFormat.media_type) == Extracted(
        pages=[""],
        unreadable=(1,),
    )
    # Standalone decompression bomb photo upload is still refused as InvalidDocument.
    with pytest.raises(InvalidDocument):
        read_document(png_bytes((40, 40)), "image/png")


def test_decomposed_vietnamese_comes_out_nfc_for_pdf_and_txt():
    # TXT: NFD Vietnamese text comes out NFC with same page count.
    nfd_text = unicodedata.normalize("NFD", "Câu 1: Giải phương trình bậc hai")
    assert nfd_text != unicodedata.normalize("NFC", nfd_text)
    txt_res = read_document(nfd_text.encode("utf-8"), "text/plain")
    assert txt_res == Extracted(
        pages=[unicodedata.normalize("NFC", nfd_text)],
        unreadable=(),
    )

    # PDF: ToUnicode CMap emitting 'a' + combining circumflex (NFD "Câu 1").
    writer = PdfWriter()
    page = writer.add_blank_page(612, 792)
    cmap = DecodedStreamObject()
    cmap.set_data(
        b"/CIDInit /ProcSet findresource begin 12 dict begin begincmap "
        b"1 begincodespacerange <01> <05> endcodespacerange "
        b"5 beginbfchar <01> <0043> <02> <00610302> <03> <0075> <04> <0020> <05> <0031> "
        b"endbfchar endcmap CMapName currentdict /CMap defineresource pop end end"
    )
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
        NameObject("/ToUnicode"): writer._add_object(cmap),
    })
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 12 Tf 72 720 Td <0102030405> Tj ET")
    page.replace_contents(stream)
    buf = BytesIO()
    writer.write(buf)
    pdf_bytes = buf.getvalue()

    expected_nfd = unicodedata.normalize("NFD", "Câu 1")
    assert PdfReader(BytesIO(pdf_bytes)).pages[0].extract_text().strip() == expected_nfd
    pdf_res = read_document(pdf_bytes, PDF)
    assert pdf_res == Extracted(pages=["Câu 1"], unreadable=())
    assert extract_pages(pdf_bytes, PDF) == ["Câu 1"]


def test_per_file_ocr_time_budget_stops_further_ocr_and_lists_remaining_pages(monkeypatch):
    pdf = make_mixed_pdf([{"image": LARGE} for _ in range(4)])
    clock = [1000.0]
    seen_timeouts: list[float] = []

    monkeypatch.setattr(pictures_mod.time, "monotonic", lambda: clock[0])

    def slow_ocr(image, lang, timeout=0):
        seen_timeouts.append(timeout)
        # First call takes 110s (leaving 10s), second call uses the remaining 15s -> budget gone.
        clock[0] += 110.0 if len(seen_timeouts) == 1 else 15.0
        return f"Page {len(seen_timeouts)} text"

    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_string", slow_ocr)

    result = read_document(pdf, PDF)
    assert seen_timeouts == [ocr_mod.OCR_TIMEOUT_SECONDS, 10.0]
    assert result == Extracted(
        pages=["Page 1 text", "Page 2 text", "", ""],
        unreadable=(3, 4),
    )


def test_slides_without_words_are_listed():
    empty_placeholder = (
        "<p:sp>"
        '<p:nvSpPr><p:cNvPr id="2" name="Title"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
        "<p:spPr/><p:txBody><a:p/></p:txBody>"
        "</p:sp>"
    )
    chart_frame = "<p:graphicFrame/>"
    deck = make_pptx(
        [
            {"text": "Text slide"},
            {"xml": empty_placeholder},
            {"xml": chart_frame},  # its words are in a file of its own
            {"text": "Trang 4/5", "images": [("https://example.com/x.png", "External")]},
            {"images": [("missing.png", "")]},  # missing media part: no crash
            {"text": "6", "xml": '<p:pic><p:blipFill><a:blip r:link="rId9"/></p:blipFill></p:pic>'},
        ],
    )
    result = read_document(deck, PptxFormat.media_type)
    assert result == Extracted(
        pages=["Text slide", "", "", "", "", ""],
        unreadable=(2, 3, 4, 5, 6),
    )


def test_pptx_ocrs_only_largest_picture_on_nearly_empty_slide(monkeypatch):
    seen_sizes = []

    def fake_ocr(image, lang, timeout=0):
        seen_sizes.append(image.size)
        return "Diagram caption"

    monkeypatch.setattr(ocr_mod.pytesseract, "image_to_string", fake_ocr)
    deck = make_pptx(
        [{"text": "2/3", "images": ["small.png", "big.png"]}],
        {"small.png": png_bytes(SMALL), "big.png": png_bytes(LARGE)},
    )
    assert read_document(deck, PptxFormat.media_type) == Extracted(
        pages=["Diagram caption"],
        unreadable=(),
    )
    assert seen_sizes == [LARGE]

    # When OCR returns nothing on a slide that is only a large picture, list it.
    _stub_missing_tesseract(monkeypatch)
    assert read_document(deck, PptxFormat.media_type) == Extracted(
        pages=[""],
        unreadable=(1,),
    )


def test_docx_nearly_empty_page_with_large_picture_merges_or_marks_unreadable(monkeypatch):
    doc = docx.Document()
    doc.add_paragraph("Scanned with CamScanner")
    doc.add_picture(BytesIO(png_bytes(LARGE)))
    raw = saved_docx(doc)

    monkeypatch.setattr(
        ocr_mod.pytesseract,
        "image_to_string",
        lambda image, lang, timeout=0: "Bai 1. Tinh dao ham.",
    )
    assert read_document(raw, DocxFormat.media_type) == Extracted(
        pages=["Scanned with CamScanner\nBai 1. Tinh dao ham."],
        unreadable=(),
    )

    _stub_missing_tesseract(monkeypatch)
    assert read_document(raw, DocxFormat.media_type) == Extracted(
        pages=["Scanned with CamScanner"],
        unreadable=(1,),
    )
