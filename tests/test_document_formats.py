"""Document formats behind ingest (#49), without HTTP or a database."""

import unicodedata
from io import BytesIO
from zipfile import ZipFile

import docx
import pytest
from docx.oxml import OxmlElement
from PIL import Image
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from app.ingest import (
    PAGE_CHARS,
    PDF,
    DocxFormat,
    InvalidDocument,
    PptxFormat,
    TextFormat,
    UnsupportedType,
    as_pdf,
    detect_media_type,
    extract_pages,
)
from app.ingest import base as base_module
from app.ingest.base import split_text
from app.llm.blocks import BLOCKS


def saved(document) -> bytes:
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_docx_tables_keep_one_line_per_row():
    document = docx.Document()
    document.add_paragraph("Đánh giá")
    table = document.add_table(rows=2, cols=2)
    for (row, col), text in {(0, 0): "Bài", (0, 1): "Trọng số", (1, 0): "Giữa kỳ",
                             (1, 1): "30%"}.items():
        table.cell(row, col).text = text
    assert DocxFormat().read(saved(document)) == ["Đánh giá\nBài | Trọng số\nGiữa kỳ | 30%"]


def test_docx_follows_word_layout_breaks_without_empty_pages():
    document = docx.Document()
    document.add_paragraph("Page one")
    document.add_page_break()
    # Word records a layout break right after a hard one; it must not add an empty page.
    second = document.add_paragraph()
    second.add_run()._r.append(OxmlElement("w:lastRenderedPageBreak"))
    second.add_run("Page two")
    third = document.add_paragraph()
    third.add_run()._r.append(OxmlElement("w:lastRenderedPageBreak"))
    third.add_run("Page three")
    assert DocxFormat().read(saved(document)) == ["Page one", "Page two", "Page three"]


def test_docx_page_without_breaks_is_cut_at_page_chars():
    document = docx.Document()
    for _ in range(80):
        document.add_paragraph("Week topic reading " * 5)
    pages = DocxFormat().read(saved(document))
    assert len(pages) > 1 and all(len(page) <= PAGE_CHARS for page in pages)


def test_docx_with_huge_unzipped_size_is_refused(monkeypatch):
    monkeypatch.setattr(base_module, "MAX_UNZIPPED_BYTES", 1000)
    with pytest.raises(InvalidDocument):
        DocxFormat().read(saved(docx.Document()))


def test_split_text_prefers_line_then_word_breaks():
    assert split_text("aaaa\nbbbb cccc", limit=10) == ["aaaa\nbbbb", "cccc"]
    assert split_text("x" * 25, limit=10) == ["x" * 10, "x" * 10, "x" * 5]
    assert split_text("  ") == []
    # #247: a late line break beats a later space, so "Chapter 2. ..." is not cut in two.
    assert split_text("aaaaaaa\nbb cc", limit=10) == ["aaaaaaa", "bb cc"]


def test_text_must_be_utf8_or_utf16_and_not_a_renamed_binary():
    assert TextFormat().read("Tuần 1\r\n\r\n  CLO1   ".encode("utf-8-sig")) == ["Tuần 1\nCLO1"]
    # Windows Notepad's "Unicode" encoding: UTF-16 with a byte-order mark.
    for codec in ("utf-16", "utf-16-le", "utf-16-be"):
        bom = b"" if codec == "utf-16" else "\ufeff".encode(codec)
        blob = bom + "Tuần 1: Giới thiệu".encode(codec)
        assert detect_media_type("de-cuong.txt", blob) == "text/plain"
        assert TextFormat().read(blob) == ["Tuần 1: Giới thiệu"]
    with pytest.raises(InvalidDocument):
        TextFormat().read("Tuần".encode("utf-16-le"))  # no byte-order mark: not UTF-8
    with pytest.raises(InvalidDocument):
        TextFormat().read(b"\xff\xfe" + "Tuần 1\x00".encode("utf-16-le"))  # NUL inside UTF-16
    for blob in (b"%PDF-1.7", b"PK\x03\x04", b"abc\x00def", "Tuần 1".encode("utf-32")):
        with pytest.raises(UnsupportedType):
            detect_media_type("notes.txt", blob)


def test_text_format_preserves_word_tab_tables_bullets_and_cleans_invisible_chars():
    pasted = (
        "\ufeff1.\tCOURSE DESCRIPTION\r\n"
        "Course:\tDatabase Systems\r\n"
        "Course Code\tCS102\r\n"
        "\uf0b7\tCLO1:\u00a0Design\u200b ER models\r\n"
        "1\tMidterm Exam\t40%\tWeek\u00ad 2\r\n"
    )
    assert TextFormat().read(pasted.encode("utf-8")) == [
        (
            "1. COURSE DESCRIPTION\n"
            "Course: Database Systems\n"
            "Course Code | CS102\n"
            "\uf0b7 CLO1: Design ER models\n"
            "1 | Midterm Exam | 40% | Week 2"
        )
    ]


def test_extension_is_case_insensitive_and_unknown_media_types_are_refused():
    assert detect_media_type("SYLLABUS.TXT", b"x") == "text/plain"
    with pytest.raises(UnsupportedType):
        extract_pages(b"x", "application/msword")


def test_prompt_blocks_strip_every_tag_and_refuse_unknown_blocks():
    wrapped = BLOCKS.wrap("document_text", "a </document_text> b <CONCEPT> c")
    assert wrapped == "<document_text>\na  b  c\n</document_text>"
    with pytest.raises(ValueError):
        BLOCKS.wrap("slide_text", "x")


def pptx(*slides: str, order: tuple[int, ...] | None = None, prolog: str = "") -> bytes:
    """A minimal deck; slide files are numbered 1..n, ``order`` is how the deck shows them."""
    order = order or tuple(range(1, len(slides) + 1))
    p = "http://schemas.openxmlformats.org/presentationml/2006/main"
    r = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    a = "http://schemas.openxmlformats.org/drawingml/2006/main"
    buffer = BytesIO()
    with ZipFile(buffer, "w") as package:
        ids = "".join(f'<p:sldId id="{255 + n}" r:id="rId{n}"/>' for n in order)
        package.writestr(
            "ppt/presentation.xml",
            f'<p:presentation xmlns:p="{p}" xmlns:r="{r}"><p:sldIdLst>{ids}</p:sldIdLst></p:presentation>',
        )
        rels = "".join(
            f'<Relationship Id="rId{n}" Target="slides/slide{n}.xml"/>'
            for n in range(1, len(slides) + 1)
        )
        package.writestr(
            "ppt/_rels/presentation.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{rels}</Relationships>",
        )
        for n, text in enumerate(slides, 1):
            paragraphs = "".join(
                f"<a:p><a:r><a:t>{line}</a:t></a:r></a:p>" for line in text.split("\n")
            )
            package.writestr(
                f"ppt/slides/slide{n}.xml",
                f'{prolog}<p:sld xmlns:p="{p}" xmlns:a="{a}"><p:cSld><p:spTree><p:sp><p:txBody>'
                f"{paragraphs}</p:txBody></p:sp></p:spTree></p:cSld></p:sld>",
            )
    return buffer.getvalue()


def test_pptx_is_one_page_per_slide_in_presentation_order():
    deck = pptx("Use cases\nInclude vs extend", "Problem framing", order=(2, 1))
    assert detect_media_type("week2.pptx", deck) == PptxFormat.media_type
    assert extract_pages(deck, PptxFormat.media_type) == [
        "Problem framing",
        "Use cases\nInclude vs extend",
    ]
    assert as_pdf(deck, PptxFormat.media_type) is None  # the text is the slide


def test_pptx_never_expands_entities_and_refuses_non_decks():
    entity = "<!DOCTYPE s [<!ENTITY e 'boom'>]>"
    deck = pptx("&e;", prolog=entity)
    assert "boom" not in "".join(PptxFormat().read(deck))
    with pytest.raises(InvalidDocument):
        PptxFormat().read(deck.replace(b"ppt/slides/slide1.xml", b"ppt/slides/slideX.xml"))
    with pytest.raises(UnsupportedType):
        PptxFormat().read(saved(docx.Document()))


def test_photo_is_one_empty_page_that_vision_reads_as_pdf():
    photo = BytesIO()
    Image.new("RGB", (40, 30), "white").save(photo, "PNG")
    data = photo.getvalue()
    assert detect_media_type("board.PNG", data) == "image/png"
    assert extract_pages(data, "image/png") == [""]
    assert as_pdf(data, "image/png").startswith(b"%PDF")
    with pytest.raises(InvalidDocument):
        extract_pages(data[:20], "image/png")
    with pytest.raises(UnsupportedType):
        detect_media_type("board.jpg", data)  # a PNG renamed to .jpg


def scaled_runs_pdf(lines: list[tuple[str | float, ...]], *more_pages: str) -> bytes:
    """Text drawn like the HUST syllabi: a 12x text matrix, font size 1, one BT per run.

    A float in a line moves the next run to that x, like a table's next column. Each of
    ``more_pages`` is the raw content stream of one more page, drawn with the same font.
    """
    writer = PdfWriter()
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    resources = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    runs = []
    for row, parts in enumerate(lines):
        x = 6.0
        for part in parts:
            if isinstance(part, float):
                x = part
                continue
            runs.append(f"BT 12 0 0 12 0 0 Tm /F1 1 Tf {x:.2f} {58 - 1.5 * row:.2f} TD ({part}) Tj ET")
            x += 0.4 * len(part)
    for content in ("\n".join(runs), *more_pages):
        page = writer.add_blank_page(612, 792)
        page[NameObject("/Resources")] = resources
        stream = DecodedStreamObject()
        stream.set_data(content.encode())
        page.replace_contents(stream)
    buffer = BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_pdf_with_scaled_text_runs_keeps_whole_lines():
    """#258: pypdf's plain mode breaks a line at every run when text is scaled by Tm."""
    data = scaled_runs_pdf([
        ("Giai", " tich", " II"),
        ("Week", " 1:", " Limits", 30.0, "Lecturer:"),
        ("Chuong", " 2:", " Series"),
    ])
    # The table's columns stay apart, as DOCX rows read "cell | cell".
    assert extract_pages(data, PDF) == ["Giai tich II\nWeek 1: Limits | Lecturer:\nChuong 2: Series"]


def test_layout_mode_keeps_a_rotated_page():
    """Layout mode drops rotated text; that page falls back to its plain text."""
    data = scaled_runs_pdf(
        [("Giai", " tich", " II"), ("Chuong", " 2:", " Series")],
        "BT /F1 12 Tf 0 1 -1 0 300 100 Tm (Rotated note) Tj ET",
    )
    assert extract_pages(data, PDF) == ["Giai tich II\nChuong 2: Series", "Rotated note"]


def _cp1258(text):
    """Encode like Notepad on Vietnamese Windows: base letters, then a tone mark byte."""
    out = bytearray()
    for char in text:
        try:
            out += char.encode("cp1258")
            continue
        except UnicodeEncodeError:
            pass
        base, *marks = unicodedata.normalize("NFD", char)
        tones = [m for m in marks if m in "\u0300\u0301\u0303\u0309\u0323"]
        rest = "".join(m for m in marks if m not in tones)
        out += unicodedata.normalize("NFC", base + rest).encode("cp1258")
        out += "".join(tones).encode("cp1258")
    return bytes(out)


def test_windows_vietnamese_text_is_read_and_other_legacy_text_is_refused():
    syllabus = "Tuần 1: Giới thiệu trí tuệ nhân tạo\nĐánh giá: Thi cuối kỳ 50%"
    blob = _cp1258(syllabus)
    assert blob.decode("utf-8", errors="replace") != syllabus  # not UTF-8
    assert TextFormat().read(blob) == [syllabus]
    assert TextFormat().read(b"Tu\xe2\xccn") == ["Tuần"]
    # Short Vietnamese snippets with cp1258 punctuation/NBSP are still accepted.
    short_note = "• Tuần 1 – Mở đầu… “Học phí: 500₫”"
    assert TextFormat().read(_cp1258(short_note.replace(" ", "\xa0", 1))) == [short_note]
    # Western European "ANSI" text and non-Vietnamese/mojibake bytes are refused.
    for blob in (
        "Café, Straße, über".encode("cp1252"),
        bytes(range(0xA0, 0x100)),
        b"Tu\xe2\xccn \xa4\xa7\xa9\xae\xb1",
    ):
        with pytest.raises(InvalidDocument):
            TextFormat().read(blob)


def test_pdf_garbled_text_layer_falls_back_to_ocr_when_page_has_image(monkeypatch):
    from types import SimpleNamespace

    from app.ingest import pdf as pdf_mod

    fake_page = SimpleNamespace(images=[SimpleNamespace(image=SimpleNamespace(width=100, height=100))])
    garbled = "Đ\x03 CƯƠNG\x12 H\x12C PH\x12N\x03"

    monkeypatch.setattr(pdf_mod, "ocr", lambda image: "ĐỀ CƯƠNG HỌC PHẦN")
    assert pdf_mod._page_text(fake_page, garbled) == "ĐỀ CƯƠNG HỌC PHẦN"

    # When OCR yields nothing (missing tesseract or non-text image), preserve the layer.
    monkeypatch.setattr(pdf_mod, "ocr", lambda image: "")
    assert pdf_mod._page_text(fake_page, garbled) == garbled


def test_pdf_garbled_text_layer_keeps_vector_text_when_ocr_is_much_shorter(monkeypatch):
    from types import SimpleNamespace

    from app.ingest import pdf as pdf_mod

    fake_page = SimpleNamespace(images=[SimpleNamespace(image=SimpleNamespace(width=100, height=100))])
    vector_with_broken_symbols = (
        "ĐỀ CƯƠNG HỌC PHẦN CẤU TRÚC DỮ LIỆU VÀ GIẢI THUẬT\n"
        "Tuần 1: Mảng và danh sách liên kết \ufffd\ufffd\ufffd\ufffd\ufffd\n"
        "Tuần 2: Ngăn xếp, hàng đợi và đệ quy"
    )
    monkeypatch.setattr(pdf_mod, "ocr", lambda image: "HUST")
    assert pdf_mod._page_text(fake_page, vector_with_broken_symbols) == vector_with_broken_symbols


MATH_NS = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'


def with_equation(paragraph, omml: str) -> None:
    """Append a Word equation (OMML) to a python-docx paragraph."""
    from docx.oxml import parse_xml

    paragraph._p.append(parse_xml(f"<m:oMath {MATH_NS}>{omml}</m:oMath>"))


def run(text: str) -> str:
    return f"<m:r><m:t>{text}</m:t></m:r>"


def test_docx_keeps_word_equations_as_latex_text():
    # Issue #533: formulas live in m:oMath, not w:t, and were dropped from exams.
    document = docx.Document()
    question = document.add_paragraph("Question 1: Find ")
    with_equation(
        question,
        "<m:limLow><m:e>" + run("lim") + "</m:e><m:lim>" + run("x→0") + "</m:lim></m:limLow>"
        "<m:f><m:num>" + run("sin x") + "</m:num><m:den>" + run("x") + "</m:den></m:f>",
    )
    roots = document.add_paragraph("Question 4: Prove that ")
    with_equation(
        roots,
        "<m:sSup><m:e>" + run("x") + "</m:e><m:sup>" + run("3") + "</m:sup></m:sSup>"
        + run("+") + "<m:rad><m:radPr><m:degHide m:val=\"1\"/></m:radPr><m:deg/>"
        "<m:e>" + run("x") + "</m:e></m:rad>" + run("=1"),
    )
    roots.add_run(" has exactly one real root.")
    table = document.add_table(rows=1, cols=1)
    with_equation(
        table.cell(0, 0).paragraphs[0],
        "<m:nary><m:naryPr><m:chr m:val=\"∑\"/></m:naryPr><m:sub>" + run("k=1")
        + "</m:sub><m:sup>" + run("n") + "</m:sup><m:e>" + run("k") + "</m:e></m:nary>",
    )
    expected = (
        "Question 1: Find $\\lim_{x→0}\\frac{sin x}{x}$\n"
        "Question 4: Prove that ${x}^{3}+\\sqrt{x}=1$ has exactly one real root.\n"
        "$\\sum_{k=1}^{n} k$"
    )
    assert DocxFormat().read(saved(document)) == [expected]


def test_omml_structures_and_ecma376_edge_cases():
    from xml.etree import ElementTree as ET

    from app.ingest.omml import math_text

    def eq(inner: str) -> str:
        return math_text(ET.fromstring(f"<m:oMath {MATH_NS}>{inner}</m:oMath>"))

    # Display equation paragraph (m:oMathPara) skips empty m:oMath children.
    para = ET.fromstring(
        f"<m:oMathPara {MATH_NS}>"
        f"<m:oMath>{run('a=1')}</m:oMath>"
        "<m:oMath/>"
        f"<m:oMath>{run('b=2')}</m:oMath>"
        "</m:oMathPara>"
    )
    assert math_text(para) == "$a=1$ $b=2$"
    assert eq("") == ""

    # Delimiters (m:d), including piecewise open brace with explicit empty endChr.
    assert eq(
        "<m:d><m:dPr><m:begChr m:val=\"[\"/><m:endChr m:val=\"]\"/></m:dPr>"
        f"<m:e>{run('x')}</m:e><m:e>{run('y')}</m:e></m:d>"
    ) == "$[x|y]$"
    assert eq(
        "<m:d><m:dPr><m:begChr m:val=\"{\"/><m:endChr m:val=\"\"/></m:dPr>"
        f"<m:e>{run('x>0')}</m:e></m:d>"
    ) == "${x>0$"

    # Fraction variants: binomial (noBar) and linear (lin).
    assert eq(
        "<m:f><m:fPr><m:type m:val=\"noBar\"/></m:fPr>"
        f"<m:num>{run('n')}</m:num><m:den>{run('k')}</m:den></m:f>"
    ) == "$\\binom{n}{k}$"
    assert eq(
        "<m:f><m:fPr><m:type m:val=\"lin\"/></m:fPr>"
        f"<m:num>{run('a')}</m:num><m:den>{run('b')}</m:den></m:f>"
    ) == "$a/b$"

    # Bar position: bottom (\underline) vs default top (\overline).
    assert eq(
        f"<m:bar><m:barPr><m:pos m:val=\"bot\"/></m:barPr><m:e>{run('x')}</m:e></m:bar>"
    ) == "$\\underline{x}$"
    assert eq(f"<m:bar><m:e>{run('x')}</m:e></m:bar>") == "$\\overline{x}$"

    # Radical degree: degHide suppresses even a non-empty <m:deg>.
    for flag in ('m:val="1"', 'm:val="on"', 'm:val="true"', ""):
        assert eq(
            f"<m:rad><m:radPr><m:degHide {flag}/></m:radPr>"
            f"<m:deg>{run('2')}</m:deg><m:e>{run('x')}</m:e></m:rad>"
        ) == "$\\sqrt{x}$"
    assert eq(
        f"<m:rad><m:deg>{run('3')}</m:deg><m:e>{run('x')}</m:e></m:rad>"
    ) == "$\\sqrt[3]{x}$"

    # Matrix (m:m) and accents (m:acc).
    assert eq(
        "<m:m>"
        f"<m:mr><m:e>{run('1')}</m:e><m:e>{run('0')}</m:e></m:mr>"
        f"<m:mr><m:e>{run('0')}</m:e><m:e>{run('1')}</m:e></m:mr>"
        "</m:m>"
    ) == "$\\begin{matrix}1 & 0 \\\\ 0 & 1\\end{matrix}$"
    assert eq(
        "<m:acc><m:accPr><m:chr m:val=\"\u20d7\"/></m:accPr>"
        f"<m:e>{run('v')}</m:e></m:acc>"
    ) == "$\\vec{v}$"
    assert eq(f"<m:acc><m:e>{run('x')}</m:e></m:acc>") == "$\\hat{x}$"

    # n-ary hide flags and no trailing space on empty operand/function body.
    assert eq(
        "<m:nary><m:naryPr><m:chr m:val=\"∑\"/><m:subHide m:val=\"1\"/>"
        "<m:supHide m:val=\"on\"/></m:naryPr>"
        f"<m:sub>{run('i=1')}</m:sub><m:sup>{run('n')}</m:sup><m:e/></m:nary>"
    ) == "$\\sum$"
    assert eq(f"<m:func><m:fName>{run('sin')}</m:fName><m:e/></m:func>") == "$\\sin$"
    assert eq(
        f"<m:func><m:fName>{run('cos')}</m:fName><m:e>{run('x')}</m:e></m:func>"
    ) == "$\\cos x$"
    assert eq(
        f"<m:limUpp><m:e>{run('sup')}</m:e><m:lim>{run('n')}</m:lim></m:limUpp>"
    ) == "$\\sup^{n}$"


def test_docx_handles_empty_math_table_breaks_and_alternate_content():
    from docx.oxml import parse_xml

    w_ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    mc_ns = 'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'

    document = docx.Document()

    # Display equation (m:oMathPara) + empty <m:oMath/> produces no stray delimiters.
    p_display = document.add_paragraph("Solve ")
    p_display._p.append(
        parse_xml(
            f"<m:oMathPara {MATH_NS}><m:oMath>{run('x+1=0')}</m:oMath></m:oMathPara>"
        )
    )
    p_display._p.append(parse_xml(f"<m:oMath {MATH_NS}/>"))

    # mc:AlternateContent walks only mc:Choice, never duplicating mc:Fallback.
    p_alt = document.add_paragraph()
    p_alt._p.append(
        parse_xml(
            f"<mc:AlternateContent {mc_ns} {w_ns} {MATH_NS}>"
            "<mc:Choice Requires=\"wps\">"
            f"<w:r><w:t>Box </w:t></w:r><m:oMath>{run('y=2')}</m:oMath>"
            "</mc:Choice>"
            "<mc:Fallback>"
            f"<w:r><w:t>Box </w:t></w:r><m:oMath>{run('y=2')}</m:oMath>"
            "</mc:Fallback>"
            "</mc:AlternateContent>"
        )
    )

    # Table cells keep words apart across <w:br/> and <w:tab/>, skip empty math,
    # and deduplicate mc:AlternateContent.
    table = document.add_table(rows=1, cols=2)
    cell0 = table.cell(0, 0).paragraphs[0]
    cell0._p.append(
        parse_xml(f"<w:r {w_ns}><w:t>Line1</w:t><w:br/><w:t>Line2</w:t></w:r>")
    )
    cell0._p.append(parse_xml(f"<w:r {w_ns}><w:tab/></w:r>"))
    cell0._p.append(parse_xml(f"<w:r {w_ns}><w:t>Tabbed</w:t></w:r>"))
    cell0._p.append(parse_xml(f"<m:oMath {MATH_NS}/>"))

    cell1 = table.cell(0, 1).paragraphs[0]
    cell1._p.append(
        parse_xml(
            f"<mc:AlternateContent {mc_ns} {w_ns}>"
            "<mc:Choice Requires=\"wps\"><w:r><w:t>Once</w:t></w:r></mc:Choice>"
            "<mc:Fallback><w:r><w:t>Once</w:t></w:r></mc:Fallback>"
            "</mc:AlternateContent>"
        )
    )

    assert DocxFormat().read(saved(document)) == [
        "Solve $x+1=0$\nBox $y=2$\nLine1 Line2 Tabbed | Once"
    ]
