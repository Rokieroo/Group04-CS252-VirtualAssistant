"""DOCX: split at Word's page breaks, then into PAGE_CHARS pieces; tables keep their rows.

Named word.py so it never shadows the python-docx package (`import docx`).
"""

from io import BytesIO

import docx
from docx.oxml.ns import qn

from app.ingest.base import (
    DocumentFormat,
    Extracted,
    InvalidDocument,
    check_package,
    split_text,
)
from app.ingest.omml import MATH, MATH_PARA, math_text
from app.ingest.pictures import PictureReader, decode, page_text

_P, _TABLE, _ROW, _CELL = qn("w:p"), qn("w:tbl"), qn("w:tr"), qn("w:tc")
_TEXT, _TAB, _BREAK, _RETURN = qn("w:t"), qn("w:tab"), qn("w:br"), qn("w:cr")
_RENDERED_BREAK, _BREAK_BEFORE = qn("w:lastRenderedPageBreak"), qn("w:pageBreakBefore")
_TYPE = qn("w:type")
_DRAWINGS = (qn("w:drawing"), qn("w:pict"), qn("w:object"))
# Their picture is an a:blip or, in files from older versions, VML image data. A chart has none.
_PICTURES = {
    qn("a:blip"): qn("r:embed"),
    "{urn:schemas-microsoft-com:vml}imagedata": qn("r:id"),
}
_MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"
_ALT_CONTENT, _MC_CHOICE = _MC + "AlternateContent", _MC + "Choice"


class DocxFormat(DocumentFormat):
    media_type = (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    extensions = (".docx",)
    magic = b"PK\x03\x04"

    def extract(self, data: bytes) -> Extracted:
        check_package(data, "word/document.xml")
        try:
            document = docx.Document(BytesIO(data))
            written = _PageWriter().write(document.element.body)
            parts = document.part.related_parts
        except Exception as exc:  # python-docx raises many types for malformed parts
            raise InvalidDocument(type(exc).__name__) from exc
        if not written:
            raise InvalidDocument("no text")
        read, pages, unreadable = PictureReader(), [], []
        for layer, links in written:
            text, missed = page_text(
                layer,
                lambda links=links: [
                    decode(parts[link].blob) if link in parts else None for link in links
                ],
                read,
            )
            if missed:
                unreadable.append(len(pages) + 1)
            # A page that is only a drawing stays, or every page after it gets a wrong number.
            pages.extend(split_text(text) or [""])
        return Extracted(pages, tuple(unreadable))


class _PageWriter:
    """Walks a document body in order and starts a new page at every page break.

    Hard breaks, "page break before" and the breaks Word recorded when it last laid
    the file out all count, so page numbers match what the student sees in Word.
    """

    def __init__(self):
        self.pages: list[list[str]] = [[]]
        # Page by page, the relationship IDs of pictures and "" for a drawing of any kind.
        self.pictures: list[list[str]] = [[]]
        self.line: list[str] = []

    def write(self, body) -> list[tuple[str, list[str]]]:
        """(text, pictures) of every page that has either."""
        for block in body.iterchildren():
            if block.tag == _P:
                self._paragraph(block)
            elif block.tag == _TABLE:
                self._table(block)
        self._end_line()
        return [
            ("\n".join(lines), links)
            for lines, links in zip(self.pages, self.pictures, strict=True)
            if lines or links
        ]

    def _paragraph(self, paragraph) -> None:
        if paragraph.find(f"./{qn('w:pPr')}/{_BREAK_BEFORE}") is not None:
            self._new_page()
        self._walk(paragraph)
        self._end_line()

    def _walk(self, node) -> None:
        for child in _iter_children(node):
            if child.tag in (MATH, MATH_PARA):
                # Equations keep their text in m:t, which the w:t branch below never sees.
                if eq := math_text(child):
                    self.line.append(f" {eq} ")
            elif child.tag == _TEXT:
                self.line.append(child.text or "")
            elif child.tag == _TAB:
                self.line.append(" ")
            elif child.tag == _RENDERED_BREAK or (
                child.tag == _BREAK and child.get(_TYPE) == "page"
            ):
                self._new_page()
            elif child.tag in (_BREAK, _RETURN):
                self._end_line()
            else:
                self._picture(child)
                self._walk(child)

    def _picture(self, node) -> None:
        if node.tag in _DRAWINGS:
            link = ""
        elif node.tag in _PICTURES:
            link = node.get(_PICTURES[node.tag], "")
        else:
            return
        if link not in self.pictures[-1]:
            self.pictures[-1].append(link)

    def _table(self, table) -> None:
        # One line per row, "cell | cell", so the row/column structure survives (spec 9.2).
        for row in table.iterchildren(_ROW):
            if row.find(f".//{_RENDERED_BREAK}") is not None:
                self._new_page()
            cells = [
                " ".join(_inline_text(p) for p in cell.iter(_P))
                for cell in row.iterchildren(_CELL)
            ]
            for node in _descendants(row):
                self._picture(node)
            self.line.append(" | ".join(cells))
            self._end_line()

    def _end_line(self) -> None:
        text = " ".join("".join(self.line).split())
        if text:
            self.pages[-1].append(text)
        self.line = []

    def _new_page(self) -> None:
        self._end_line()
        # Word often records a rendered break right after a hard one; skip empty pages.
        if self.pages[-1] or self.pictures[-1]:
            self.pages.append([])
            self.pictures.append([])


def _iter_children(node):
    """Yield logical children, picking only mc:Choice inside mc:AlternateContent."""
    for child in node:
        if child.tag == _ALT_CONTENT:
            choice = child.find(_MC_CHOICE)
            yield choice if choice is not None else child
        else:
            yield child


def _descendants(node):
    for child in _iter_children(node):
        yield child
        yield from _descendants(child)


def _collect_inline(node, parts: list[str]) -> None:
    for child in _iter_children(node):
        if child.tag in (MATH, MATH_PARA):
            if eq := math_text(child):
                parts.append(f" {eq} ")
        elif child.tag == _TEXT:
            parts.append(child.text or "")
        elif child.tag in (_TAB, _BREAK, _RETURN):
            parts.append(" ")
        elif child.tag != _RENDERED_BREAK:
            _collect_inline(child, parts)


def _inline_text(node) -> str:
    """A table cell paragraph's text, equations included, on one line."""
    parts: list[str] = []
    _collect_inline(node, parts)
    return " ".join("".join(parts).split())
