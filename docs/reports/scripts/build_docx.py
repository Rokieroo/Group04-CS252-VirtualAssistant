"""Build a publication-grade Microsoft Word (.docx) report from pathly-technical-report.md.

Features:
- A4 layout (210x297 mm, 20 mm margins, 170 mm printable width)
- Vietnamese-safe typography (Segoe UI + Consolas)
- Dedicated Cover Page (different_first_page_header_footer)
- Running header/footer with dynamic PAGE / NUMPAGES XML fields
- Automatic Word Table of Contents field (TOC \\o "1-3" \\h \\z \\u) + updateFields=true
- Styled headings (H1–H4) with page breaks per chapter & keep_with_next
- Styled tables (auto-proportioned widths <= 170 mm, repeating headers, cantSplit, zebra tint)
- Callout cards for blockquotes, shaded code blocks, crisp math boxes (Unicode-formatted)
- Centered high-DPI PNG embeds scaled cleanly inside margins with attached captions
"""

from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Mm, Pt, RGBColor
from PIL import Image

REPO_ROOT = Path(__file__).resolve().parents[3]
REPORT_DIR = REPO_ROOT / "docs" / "reports"
MD_PATH = REPORT_DIR / "pathly-technical-report.md"
DOCX_PATH = REPORT_DIR / "pathly-technical-report.docx"

FONT_BODY = "Segoe UI"
FONT_MONO = "Consolas"
PRINTABLE_WIDTH_MM = 170.0
MAX_IMG_W_MM = 166.0
MAX_IMG_H_MM = 195.0

# Palette
HEX_NAVY = "0F172A"
HEX_SLATE = "1E293B"
HEX_MUTED = "475569"
HEX_INDIGO = "4F46E5"
HEX_TEAL = "0F766E"
HEX_BORDER = "CBD5E1"
HEX_ZEBRA = "F8FAFC"
HEX_CALLOUT_BG = "EEF2FF"
HEX_CODE_BG = "F1F5F9"
HEX_MATH_BG = "F8FAFC"

RGB_NAVY = RGBColor(0x0F, 0x17, 0x2A)
RGB_SLATE = RGBColor(0x1E, 0x29, 0x3B)
RGB_MUTED = RGBColor(0x47, 0x55, 0x69)
RGB_INDIGO = RGBColor(0x4F, 0x46, 0xE5)
RGB_TEAL = RGBColor(0x0F, 0x76, 0x6E)
RGB_GREEN = RGBColor(0x04, 0x78, 0x57)
RGB_AMBER = RGBColor(0xB4, 0x53, 0x09)
RGB_RED = RGBColor(0xB9, 0x1C, 0x1C)
RGB_WHITE = RGBColor(0xFF, 0xFF, 0xFF)


# ---------------------------------------------------------------------------
# XML Helpers
# ---------------------------------------------------------------------------

def set_cell_shading(cell, fill_hex: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for existing in tc_pr.findall(qn("w:shd")):
        tc_pr.remove(existing)
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{fill_hex}"/>')
    tc_pr.append(shd)


def set_cell_margins(cell, top=80, bottom=80, left=110, right=110) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    for existing in tc_pr.findall(qn("w:tcMar")):
        tc_pr.remove(existing)
    tc_mar = parse_xml(
        f'<w:tcMar {nsdecls("w")}>'
        f'<w:top w:w="{top}" w:type="dxa"/>'
        f'<w:left w:w="{left}" w:type="dxa"/>'
        f'<w:bottom w:w="{bottom}" w:type="dxa"/>'
        f'<w:right w:w="{right}" w:type="dxa"/>'
        f"</w:tcMar>"
    )
    tc_pr.append(tc_mar)


def set_cell_borders(cell, **sides) -> None:
    """sides: dict of top/bottom/left/right -> (val, sz, color)."""
    tc_pr = cell._tc.get_or_add_tcPr()
    for existing in tc_pr.findall(qn("w:tcBorders")):
        tc_pr.remove(existing)
    parts = [f'<w:tcBorders {nsdecls("w")}>']
    for side in ("top", "left", "bottom", "right"):
        if side in sides:
            val, sz, color = sides[side]
            parts.append(f'<w:{side} w:val="{val}" w:sz="{sz}" w:space="0" w:color="{color}"/>')
    parts.append("</w:tcBorders>")
    tc_pr.append(parse_xml("".join(parts)))


def set_table_borders(table, border_hex: str = HEX_BORDER) -> None:
    tbl_pr = table._tbl.tblPr
    for existing in tbl_pr.findall(qn("w:tblBorders")):
        tbl_pr.remove(existing)
    xml = (
        f'<w:tblBorders {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="6" w:space="0" w:color="{HEX_SLATE}"/>'
        f'<w:bottom w:val="single" w:sz="8" w:space="0" w:color="{HEX_SLATE}"/>'
        f'<w:left w:val="none"/>'
        f'<w:right w:val="none"/>'
        f'<w:insideH w:val="single" w:sz="4" w:space="0" w:color="{border_hex}"/>'
        f'<w:insideV w:val="single" w:sz="4" w:space="0" w:color="E2E8F0"/>'
        f"</w:tblBorders>"
    )
    tbl_pr.append(parse_xml(xml))


def set_table_col_widths(table, widths_mm: list[float]) -> None:
    table.autofit = False
    tbl_pr = table._tbl.tblPr
    for existing in tbl_pr.findall(qn("w:tblLayout")):
        tbl_pr.remove(existing)
    tbl_pr.append(parse_xml(f'<w:tblLayout {nsdecls("w")} w:type="fixed"/>'))

    total_dxa = sum(round(w * 56.6929) for w in widths_mm)
    for existing in tbl_pr.findall(qn("w:tblW")):
        tbl_pr.remove(existing)
    tbl_pr.append(parse_xml(f'<w:tblW {nsdecls("w")} w:w="{total_dxa}" w:type="dxa"/>'))

    tbl_grid = table._tbl.tblGrid
    if tbl_grid is not None:
        for child in list(tbl_grid):
            tbl_grid.remove(child)
        for w in widths_mm:
            dxa = round(w * 56.6929)
            grid_col = OxmlElement("w:gridCol")
            grid_col.set(qn("w:w"), str(dxa))
            tbl_grid.append(grid_col)

    for row in table.rows:
        for idx, w in enumerate(widths_mm):
            if idx < len(row.cells):
                tc_pr = row.cells[idx]._tc.get_or_add_tcPr()
                for existing in tc_pr.findall(qn("w:tcW")):
                    tc_pr.remove(existing)
                dxa = round(w * 56.6929)
                tc_pr.append(parse_xml(f'<w:tcW {nsdecls("w")} w:w="{dxa}" w:type="dxa"/>'))


def set_row_cant_split(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:cantSplit"))


def set_row_header(row) -> None:
    tr_pr = row._tr.get_or_add_trPr()
    tr_pr.append(OxmlElement("w:tblHeader"))


def set_para_bottom_border(para, color_hex: str = HEX_INDIGO, sz: int = 12) -> None:
    p_pr = para._p.get_or_add_pPr()
    p_bdr = parse_xml(
        f'<w:pBdr {nsdecls("w")}>'
        f'<w:bottom w:val="single" w:sz="{sz}" w:space="4" w:color="{color_hex}"/>'
        f"</w:pBdr>"
    )
    p_pr.append(p_bdr)


def set_para_top_border(para, color_hex: str = HEX_BORDER, sz: int = 6) -> None:
    p_pr = para._p.get_or_add_pPr()
    p_bdr = parse_xml(
        f'<w:pBdr {nsdecls("w")}>'
        f'<w:top w:val="single" w:sz="{sz}" w:space="4" w:color="{color_hex}"/>'
        f"</w:pBdr>"
    )
    p_pr.append(p_bdr)


def set_run_shading(run, fill_hex: str) -> None:
    r_pr = run._r.get_or_add_rPr()
    r_pr.append(parse_xml(f'<w:shd {nsdecls("w")} w:val="clear" w:color="auto" w:fill="{fill_hex}"/>'))


def set_run_font(run, font_name: str) -> None:
    run.font.name = font_name
    r_pr = run._r.get_or_add_rPr()
    r_fonts = r_pr.find(qn("w:rFonts"))
    if r_fonts is None:
        r_fonts = OxmlElement("w:rFonts")
        r_pr.insert(0, r_fonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        r_fonts.set(qn(attr), font_name)


def add_xml_field(para, field_text: str, font_size_pt: float = 8.5, color: RGBColor = RGB_MUTED) -> None:
    r_begin = para.add_run()
    set_run_font(r_begin, FONT_BODY)
    r_begin.font.size = Pt(font_size_pt)
    r_begin.font.color.rgb = color
    fc_begin = OxmlElement("w:fldChar")
    fc_begin.set(qn("w:fldCharType"), "begin")
    r_begin._r.append(fc_begin)

    r_instr = para.add_run()
    set_run_font(r_instr, FONT_BODY)
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = f" {field_text} "
    r_instr._r.append(instr)

    r_sep = para.add_run()
    fc_sep = OxmlElement("w:fldChar")
    fc_sep.set(qn("w:fldCharType"), "separate")
    r_sep._r.append(fc_sep)

    r_val = para.add_run("1")
    set_run_font(r_val, FONT_BODY)
    r_val.font.size = Pt(font_size_pt)
    r_val.font.color.rgb = color

    r_end = para.add_run()
    fc_end = OxmlElement("w:fldChar")
    fc_end.set(qn("w:fldCharType"), "end")
    r_end._r.append(fc_end)


def enable_update_fields(doc: Document) -> None:
    settings = doc.settings.element
    for existing in settings.findall(qn("w:updateFields")):
        settings.remove(existing)
    uf = OxmlElement("w:updateFields")
    uf.set(qn("w:val"), "true")
    settings.append(uf)


def add_toc_field(doc: Document) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(8)
    r_begin = p.add_run()
    fc_begin = OxmlElement("w:fldChar")
    fc_begin.set(qn("w:fldCharType"), "begin")
    fc_begin.set(qn("w:dirty"), "true")
    r_begin._r.append(fc_begin)

    r_instr = p.add_run()
    instr = OxmlElement("w:instrText")
    instr.set(qn("xml:space"), "preserve")
    instr.text = ' TOC \\o "1-3" \\h \\z \\u '
    r_instr._r.append(instr)

    r_sep = p.add_run()
    fc_sep = OxmlElement("w:fldChar")
    fc_sep.set(qn("w:fldCharType"), "separate")
    r_sep._r.append(fc_sep)

    r_hint = p.add_run(
        "Automatic Table of Contents (right-click -> Update Field -> Update entire table in Microsoft Word / Google Docs)."
    )
    set_run_font(r_hint, FONT_BODY)
    r_hint.font.size = Pt(9)
    r_hint.font.italic = True
    r_hint.font.color.rgb = RGB_MUTED

    r_end = p.add_run()
    fc_end = OxmlElement("w:fldChar")
    fc_end.set(qn("w:fldCharType"), "end")
    r_end._r.append(fc_end)


# ---------------------------------------------------------------------------
# LaTeX → readable Unicode math for Word prose & equation boxes
# ---------------------------------------------------------------------------

def latex_to_unicode(expr: str) -> str:
    s = expr.strip()
    replacements = [
        (r"\text{desired}", "desired"),
        (r"\text{content}", "content"),
        (r"\text{hard}", "hard"),
        (r"\text{easy}", "easy"),
        (r"\text{api\_workers}", "api_workers"),
        (r"\text{pool\_size}", "pool_size"),
        (r"\text{max\_overflow}", "max_overflow"),
        (r"\text{max\_connections}", "max_connections"),
        (r"\text{worker}", "worker"),
        (r"\text{api}", "api"),
        (r"\text{avgdl}", "avgdl"),
        (r"\text{BM25}", "BM25"),
        (r"\text{IDF}", "IDF"),
        (r"\text{FACTOR}", "FACTOR"),
        (r"\text{DECAY}", "DECAY"),
        (r"\text{clamp}", "clamp"),
        (r"\text{round}", "round"),
        (r"\text{coverage}", "coverage"),
        (r"\text{due\_date}", "due_date"),
        (r"\text{term\_start}", "term_start"),
        (r"\text{topic\_week}", "topic_week"),
        (r"\text{w}", "w"),
        (r"\text{max}", "max"),
        (r"\lfloor", "⌊"),
        (r"\rfloor", "⌋"),
        (r"\lceil", "⌈"),
        (r"\rceil", "⌉"),
        (r"\left(", "("),
        (r"\right)", ")"),
        (r"\left", ""),
        (r"\right", ""),
        (r"\cdot", "·"),
        (r"\times", "×"),
        (r"\sum_{q \in Q}", "∑(q∈Q)"),
        (r"\sum", "∑"),
        (r"\in", "∈"),
        (r"\cap", "∩"),
        (r"\ge", "≥"),
        (r"\le", "≤"),
        (r"\approx", "≈"),
        (r"\max", "max"),
        (r"\ln", "ln"),
        (r"\cos", "cos"),
        (r"\mathbf{u}", "u"),
        (r"\mathbf{v}", "v"),
        (r"\!", ""),
        (r"\;", " "),
        (r"\,", " "),
        (r"\_", "_"),
    ]
    for old, new in replacements:
        s = s.replace(old, new)
    # Clean \text{...}, \frac{a}{b}, \|...\|
    s = re.sub(r"\\text\{([^}]*)\}", r"\1", s)
    s = re.sub(r"\\\|([^\\]*)\\\|", r"‖\1‖", s)
    # Iteratively flatten simple \frac{a}{b}
    for _ in range(4):
        s_new = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"(\1 / \2)", s)
        if s_new == s:
            break
        s = s_new
    s = s.replace("{", "").replace("}", "").replace("\\", "")
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------------------
# Inline Markdown renderer (bold, italic, code, inline math, status badges)
# ---------------------------------------------------------------------------

INLINE_TOKEN_RE = re.compile(
    r"(\*\*[^*]+\*\*|\*[^*]+\*|`[^`]+`|\$[^$]+\$)"
)


def _strip_md_len(text: str) -> int:
    return len(re.sub(r"[`*$]", "", text))


def add_inline_runs(para, text: str, base_size: float = 9.5, base_color: RGBColor = RGB_SLATE, base_bold: bool = False, base_italic: bool = False) -> None:
    parts = INLINE_TOKEN_RE.split(text)
    for part in parts:
        if not part:
            continue
        if part.startswith("**") and part.endswith("**") and len(part) > 4:
            inner = part[2:-2]
            if inner.startswith("`") and inner.endswith("`"):
                r = para.add_run(inner[1:-1])
                set_run_font(r, FONT_MONO)
                r.font.size = Pt(max(base_size - 0.8, 7.2))
                r.font.bold = True
                r.font.color.rgb = base_color
                set_run_shading(r, HEX_CODE_BG)
            else:
                add_inline_runs(para, inner, base_size=base_size, base_color=base_color, base_bold=True, base_italic=base_italic)
        elif part.startswith("*") and part.endswith("*") and len(part) > 2:
            inner = part[1:-1]
            add_inline_runs(para, inner, base_size=base_size, base_color=base_color, base_bold=base_bold, base_italic=True)
        elif part.startswith("`") and part.endswith("`") and len(part) >= 2:
            code_txt = part[1:-1]
            r = para.add_run(code_txt)
            # Status badge styling
            if code_txt.startswith("[Implemented"):
                set_run_font(r, FONT_BODY)
                r.font.size = Pt(max(base_size - 0.8, 7.2))
                r.font.bold = True
                r.font.color.rgb = RGB_GREEN
                set_run_shading(r, "ECFDF5")
            elif code_txt.startswith(("[Partially Implemented", "[Mock/Offline")):
                set_run_font(r, FONT_BODY)
                r.font.size = Pt(max(base_size - 0.8, 7.2))
                r.font.bold = True
                r.font.color.rgb = RGB_AMBER
                set_run_shading(r, "FFFBEB")
            elif code_txt.startswith(("[TO BE FILLED", "[DATA NOT IN REPO")):
                set_run_font(r, FONT_BODY)
                r.font.size = Pt(max(base_size - 0.8, 7.2))
                r.font.bold = True
                r.font.color.rgb = RGB_RED
                set_run_shading(r, "FEF2F2")
            else:
                set_run_font(r, FONT_MONO)
                r.font.size = Pt(max(base_size - 0.9, 7.0))
                r.font.bold = base_bold
                r.font.italic = base_italic
                r.font.color.rgb = RGB_NAVY if base_color == RGB_SLATE else base_color
                if base_color != RGB_WHITE:
                    set_run_shading(r, HEX_CODE_BG)
        elif part.startswith("$") and part.endswith("$") and len(part) > 2:
            r = para.add_run(latex_to_unicode(part[1:-1]))
            set_run_font(r, "Cambria")
            r.font.size = Pt(base_size)
            r.font.italic = True
            r.font.bold = base_bold
            r.font.color.rgb = base_color
        else:
            r = para.add_run(part)
            set_run_font(r, FONT_BODY)
            r.font.size = Pt(base_size)
            r.font.bold = base_bold
            r.font.italic = base_italic
            r.font.color.rgb = base_color


# ---------------------------------------------------------------------------
# Styled Document Elements
# ---------------------------------------------------------------------------

def configure_document(doc: Document) -> None:
    normal = doc.styles["Normal"]
    normal.font.name = FONT_BODY
    normal.font.size = Pt(9.5)
    normal.font.color.rgb = RGB_SLATE

    # Configure Heading 1–4 styles so Word TOC picks them up cleanly!
    heading_specs = {
        "Heading 1": (16, HEX_NAVY, True, 12, 6),
        "Heading 2": (12.5, "1E1B4B", True, 12, 4),
        "Heading 3": (10.5, HEX_TEAL, True, 8, 3),
        "Heading 4": (9.5, HEX_SLATE, True, 6, 2),
    }
    for name, (sz, col_hex, bold, sb, sa) in heading_specs.items():
        st = doc.styles[name]
        st.font.name = FONT_BODY
        r_pr = st.element.get_or_add_rPr()
        r_fonts = r_pr.find(qn("w:rFonts"))
        if r_fonts is None:
            r_fonts = OxmlElement("w:rFonts")
            r_pr.insert(0, r_fonts)
        for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            r_fonts.set(qn(attr), FONT_BODY)
        st.font.size = Pt(sz)
        st.font.bold = bold
        st.font.color.rgb = RGBColor.from_string(col_hex)
        st.paragraph_format.space_before = Pt(sb)
        st.paragraph_format.space_after = Pt(sa)
        st.paragraph_format.keep_with_next = True

    sec = doc.sections[0]
    sec.page_width = Mm(210)
    sec.page_height = Mm(297)
    sec.top_margin = Mm(19)
    sec.bottom_margin = Mm(18)
    sec.left_margin = Mm(20)
    sec.right_margin = Mm(20)
    sec.header_distance = Mm(9)
    sec.footer_distance = Mm(9)
    sec.different_first_page_header_footer = True

    # Running Header (page 2+)
    hdr = sec.header
    hp = hdr.paragraphs[0]
    hp.paragraph_format.space_after = Pt(2)
    set_para_bottom_border(hp, HEX_BORDER, sz=6)
    r1 = hp.add_run("Pathly — Technical Project Report")
    set_run_font(r1, FONT_BODY)
    r1.font.size = Pt(8)
    r1.font.bold = True
    r1.font.color.rgb = RGB_SLATE
    r2 = hp.add_run("\tSnapshot 2a5e093 · December 23, 2026")
    set_run_font(r2, FONT_BODY)
    r2.font.size = Pt(8)
    r2.font.color.rgb = RGB_MUTED
    # Right tab stop at 170 mm
    hp.paragraph_format.tab_stops.add_tab_stop(Mm(170), alignment=WD_ALIGN_PARAGRAPH.RIGHT)

    # Running Footer (page 2+)
    ftr = sec.footer
    fp = ftr.paragraphs[0]
    fp.paragraph_format.space_before = Pt(2)
    set_para_top_border(fp, HEX_BORDER, sz=6)
    rf1 = fp.add_run("CSC10014 · Group 04 — Technical Project Report\tPage ")
    set_run_font(rf1, FONT_BODY)
    rf1.font.size = Pt(8)
    rf1.font.color.rgb = RGB_MUTED
    add_xml_field(fp, "PAGE", 8, RGB_SLATE)
    rf2 = fp.add_run(" / ")
    set_run_font(rf2, FONT_BODY)
    rf2.font.size = Pt(8)
    rf2.font.color.rgb = RGB_MUTED
    add_xml_field(fp, "NUMPAGES", 8, RGB_SLATE)
    fp.paragraph_format.tab_stops.add_tab_stop(Mm(170), alignment=WD_ALIGN_PARAGRAPH.RIGHT)

    enable_update_fields(doc)


def build_cover_page(doc: Document, meta_rows: list[tuple[str, str]]) -> None:
    # Top accent bar table
    bar = doc.add_table(rows=1, cols=1)
    bar.alignment = WD_TABLE_ALIGNMENT.CENTER
    c = bar.cell(0, 0)
    set_cell_shading(c, HEX_INDIGO)
    set_cell_margins(c, top=100, bottom=100, left=180, right=180)
    set_cell_borders(c, top=("none", 0, "FFFFFF"), bottom=("none", 0, "FFFFFF"), left=("none", 0, "FFFFFF"), right=("none", 0, "FFFFFF"))
    set_table_col_widths(bar, [PRINTABLE_WIDTH_MM])
    p_bar = c.paragraphs[0]
    r_bar = p_bar.add_run("CSC10014 · COMPUTATIONAL THINKING  ·  TECHNICAL PROJECT REPORT  ·  GROUP 04")
    set_run_font(r_bar, FONT_BODY)
    r_bar.font.size = Pt(9.5)
    r_bar.font.bold = True
    r_bar.font.color.rgb = RGB_WHITE
    p_bar.alignment = WD_ALIGN_PARAGRAPH.CENTER

    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(34)
    spacer.paragraph_format.space_after = Pt(6)

    p_kicker = doc.add_paragraph()
    p_kicker.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rk = p_kicker.add_run("TECHNICAL PROJECT REPORT")
    set_run_font(rk, FONT_BODY)
    rk.font.size = Pt(12)
    rk.font.bold = True
    rk.font.color.rgb = RGB_INDIGO

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(12)
    p_title.paragraph_format.space_after = Pt(10)
    rt = p_title.add_run("PATHLY")
    set_run_font(rt, FONT_BODY)
    rt.font.size = Pt(40)
    rt.font.bold = True
    rt.font.color.rgb = RGB_NAVY

    p_sub = doc.add_paragraph()
    p_sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_sub.paragraph_format.space_after = Pt(14)
    rs = p_sub.add_run("VERIFIABLE ADAPTIVE STUDY COMPANION")
    set_run_font(rs, FONT_BODY)
    rs.font.size = Pt(16.5)
    rs.font.bold = True
    rs.font.color.rgb = RGB_TEAL

    p_desc = doc.add_paragraph()
    p_desc.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_desc.paragraph_format.space_before = Pt(4)
    p_desc.paragraph_format.space_after = Pt(28)
    p_desc.paragraph_format.left_indent = Mm(8)
    p_desc.paragraph_format.right_indent = Mm(8)
    rd = p_desc.add_run(
        "A multi-format syllabus analysis, Knowledge Graph construction, verified resource curation, "
        "FSRS-6 spaced repetition, and age-safe companion platform for university IT/CS students "
        "and Vietnam High School (K-12) learners."
    )
    set_run_font(rd, FONT_BODY)
    rd.font.size = Pt(10.5)
    rd.font.italic = True
    rd.font.color.rgb = RGB_MUTED

    # Metadata Table
    tbl = doc.add_table(rows=len(meta_rows), cols=2)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(tbl)
    for i, (k, v) in enumerate(meta_rows):
        row = tbl.rows[i]
        set_row_cant_split(row)
        ck, cv = row.cells[0], row.cells[1]
        set_cell_shading(ck, "F1F5F9")
        set_cell_shading(cv, "FFFFFF" if i % 2 == 0 else HEX_ZEBRA)
        set_cell_margins(ck, top=85, bottom=85, left=130, right=100)
        set_cell_margins(cv, top=85, bottom=85, left=130, right=130)
        pk = ck.paragraphs[0]
        pk.paragraph_format.space_after = Pt(0)
        add_inline_runs(pk, k, base_size=9.2, base_color=RGB_NAVY, base_bold=True)
        pv = cv.paragraphs[0]
        pv.paragraph_format.space_after = Pt(0)
        add_inline_runs(pv, v, base_size=9.2, base_color=RGB_SLATE)
    set_table_col_widths(tbl, [58.0, 112.0])

    # Bottom cover note
    p_note = doc.add_paragraph()
    p_note.paragraph_format.space_before = Pt(32)
    p_note.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rn = p_note.add_run("December 23, 2026  ·  Markdown Source: docs/reports/pathly-technical-report.md  ·  Snapshot 2a5e093")
    set_run_font(rn, FONT_BODY)
    rn.font.size = Pt(9)
    rn.font.color.rgb = RGB_MUTED

    # Subtle bottom bar
    bar2 = doc.add_table(rows=1, cols=1)
    bar2.alignment = WD_TABLE_ALIGNMENT.CENTER
    cb = bar2.cell(0, 0)
    set_cell_shading(cb, HEX_NAVY)
    set_cell_margins(cb, top=75, bottom=75, left=150, right=150)
    set_cell_borders(cb, top=("none", 0, "FFFFFF"), bottom=("none", 0, "FFFFFF"), left=("none", 0, "FFFFFF"), right=("none", 0, "FFFFFF"))
    set_table_col_widths(bar2, [PRINTABLE_WIDTH_MM])
    pb = cb.paragraphs[0]
    pb.alignment = WD_ALIGN_PARAGRAPH.CENTER
    rb = pb.add_run("Verification Standard: Zero Fabrication · Evidence-Locked Snapshot · Data Privacy & K-12 Safety")
    set_run_font(rb, FONT_BODY)
    rb.font.size = Pt(8.5)
    rb.font.color.rgb = RGBColor(0xCB, 0xD5, 0xE1)

    doc.add_page_break()


def add_callout_box(doc: Document, lines: list[str]) -> None:
    joined = " ".join(l.strip() for l in lines)
    is_warn = any(k in joined.lower()[:45] for k in ("note:", "warning", "caution", "scope & post-snapshot"))
    accent = "D97706" if is_warn else HEX_INDIGO
    bg = "FFFBEB" if is_warn else HEX_CALLOUT_BG

    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = tbl.cell(0, 0)
    set_cell_shading(cell, bg)
    set_cell_margins(cell, top=100, bottom=100, left=160, right=140)
    set_cell_borders(
        cell,
        top=("single", 4, "E2E8F0"),
        bottom=("single", 4, "E2E8F0"),
        right=("single", 4, "E2E8F0"),
        left=("single", 24, accent),
    )
    set_row_cant_split(tbl.rows[0])
    set_table_col_widths(tbl, [PRINTABLE_WIDTH_MM])

    for i, raw in enumerate(lines):
        p = cell.paragraphs[0] if i == 0 else cell.add_paragraph()
        p.paragraph_format.space_before = Pt(0 if i == 0 else 2)
        p.paragraph_format.space_after = Pt(0 if i == len(lines) - 1 else 2)
        p.paragraph_format.line_spacing = 1.15
        txt = raw.strip()
        if txt.startswith("- "):
            p.paragraph_format.left_indent = Mm(4)
            add_inline_runs(p, "• " + txt[2:], base_size=8.9, base_color=RGB_SLATE)
        else:
            add_inline_runs(p, txt, base_size=9.0, base_color=RGB_SLATE)

    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(4)


def add_code_block(doc: Document, lines: list[str]) -> None:
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = tbl.cell(0, 0)
    set_cell_shading(cell, HEX_CODE_BG)
    set_cell_margins(cell, top=90, bottom=90, left=130, right=130)
    set_cell_borders(
        cell,
        top=("single", 4, HEX_BORDER),
        bottom=("single", 4, HEX_BORDER),
        right=("single", 4, HEX_BORDER),
        left=("single", 16, HEX_SLATE),
    )
    set_row_cant_split(tbl.rows[0])
    set_table_col_widths(tbl, [PRINTABLE_WIDTH_MM])

    for i, line in enumerate(lines):
        p = cell.paragraphs[0] if i == 0 else cell.add_paragraph()
        p.paragraph_format.space_before = Pt(0)
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.line_spacing = 1.08
        r = p.add_run(line if line else " ")
        set_run_font(r, FONT_MONO)
        r.font.size = Pt(7.9)
        r.font.color.rgb = RGB_NAVY

    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(4)


def add_math_box(doc: Document, latex_lines: list[str]) -> None:
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    cell = tbl.cell(0, 0)
    set_cell_shading(cell, HEX_MATH_BG)
    set_cell_margins(cell, top=80, bottom=80, left=140, right=140)
    set_cell_borders(
        cell,
        top=("single", 4, "E2E8F0"),
        bottom=("single", 4, "E2E8F0"),
        left=("single", 12, HEX_TEAL),
        right=("single", 4, "E2E8F0"),
    )
    set_row_cant_split(tbl.rows[0])
    set_table_col_widths(tbl, [PRINTABLE_WIDTH_MM])

    p = cell.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_after = Pt(0)
    r = p.add_run(latex_to_unicode(" ".join(latex_lines)))
    set_run_font(r, "Cambria")
    r.font.size = Pt(10.0)
    r.font.italic = True
    r.font.color.rgb = RGB_NAVY

    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(4)


def _compute_col_widths(rows: list[list[str]], ncols: int) -> list[float]:
    if ncols == 1:
        return [PRINTABLE_WIDTH_MM]
    # Use capped average/max text length heuristic to distribute printable width cleanly
    scores = []
    for c in range(ncols):
        col_lens = [_strip_md_len(r[c]) for r in rows if c < len(r)]
        if not col_lens:
            scores.append(10.0)
            continue
        p80 = sorted(col_lens)[min(len(col_lens) - 1, int(len(col_lens) * 0.8))]
        hdr_len = col_lens[0]
        score = max(min(max(p80, hdr_len * 0.9), 85), 6)
        scores.append(float(score) ** 0.72)

    total = sum(scores)
    raw = [PRINTABLE_WIDTH_MM * (s / total) for s in scores]
    # Clamp minimum column width so short numbers/tags never wrap letter-by-letter
    min_w = 12.0 if ncols >= 7 else 16.0
    if ncols * min_w > PRINTABLE_WIDTH_MM:
        min_w = PRINTABLE_WIDTH_MM / ncols * 0.7
    clamped = [max(w, min_w) for w in raw]
    factor = PRINTABLE_WIDTH_MM / sum(clamped)
    return [w * factor for w in clamped]


def add_markdown_table(doc: Document, table_lines: list[str]) -> None:
    parsed_rows = []
    aligns = []
    for idx, line in enumerate(table_lines):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if idx == 1 and all(re.match(r"^:?-+:?$", c) for c in cells if c):
            for c in cells:
                if c.startswith(":") and c.endswith(":"):
                    aligns.append(WD_ALIGN_PARAGRAPH.CENTER)
                elif c.endswith(":"):
                    aligns.append(WD_ALIGN_PARAGRAPH.RIGHT)
                else:
                    aligns.append(WD_ALIGN_PARAGRAPH.LEFT)
            continue
        parsed_rows.append(cells)

    if not parsed_rows:
        return
    ncols = max(len(r) for r in parsed_rows)
    for r in parsed_rows:
        while len(r) < ncols:
            r.append("")

    # Compact font for wide tables
    font_sz = 7.4 if ncols >= 8 else (8.0 if ncols >= 6 else 8.6)
    pad_lr = 60 if ncols >= 8 else (80 if ncols >= 5 else 105)
    pad_tb = 55 if ncols >= 8 else 70

    tbl = doc.add_table(rows=len(parsed_rows), cols=ncols)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    set_table_borders(tbl)

    widths = _compute_col_widths(parsed_rows, ncols)
    for r_idx, row_data in enumerate(parsed_rows):
        row = tbl.rows[r_idx]
        set_row_cant_split(row)
        if r_idx == 0:
            set_row_header(row)
        for c_idx, txt in enumerate(row_data):
            cell = row.cells[c_idx]
            cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER if r_idx == 0 else WD_ALIGN_VERTICAL.TOP
            set_cell_margins(cell, top=pad_tb, bottom=pad_tb, left=pad_lr, right=pad_lr)
            if r_idx == 0:
                set_cell_shading(cell, HEX_SLATE)
            elif r_idx % 2 == 0:
                set_cell_shading(cell, HEX_ZEBRA)
            else:
                set_cell_shading(cell, "FFFFFF")
            p = cell.paragraphs[0]
            p.paragraph_format.space_before = Pt(0)
            p.paragraph_format.space_after = Pt(0)
            p.paragraph_format.line_spacing = 1.12
            if c_idx < len(aligns):
                p.alignment = aligns[c_idx]
            if r_idx == 0:
                add_inline_runs(p, txt, base_size=font_sz, base_color=RGB_WHITE, base_bold=True)
            else:
                add_inline_runs(p, txt, base_size=font_sz, base_color=RGB_SLATE)

    set_table_col_widths(tbl, widths)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(2)


def add_figure(doc: Document, rel_path: str, alt: str) -> None:
    full_path = REPORT_DIR / rel_path
    if not full_path.exists():
        print(f"WARNING MISSING IMAGE: {full_path}")
        p = doc.add_paragraph(f"[MISSING IMAGE: {rel_path}]")
        return
    with Image.open(full_path) as im:
        w_px, h_px = im.size
    aspect = h_px / w_px
    w_mm = MAX_IMG_W_MM
    h_mm = w_mm * aspect
    if h_mm > MAX_IMG_H_MM:
        h_mm = MAX_IMG_H_MM
        w_mm = h_mm / aspect

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.keep_with_next = True
    run = p.add_run()
    run.add_picture(str(full_path), width=Mm(w_mm))


# ---------------------------------------------------------------------------
# Main Markdown → DOCX conversion
# ---------------------------------------------------------------------------

def convert() -> None:
    text = MD_PATH.read_text(encoding="utf-8")
    lines = text.splitlines()

    # Extract cover metadata table from the very top (before first `---`)
    meta_rows: list[tuple[str, str]] = []
    start_idx = 0
    for i, ln in enumerate(lines):
        if ln.strip() == "---":
            start_idx = i + 1
            break
        if ln.strip().startswith("|") and not ln.strip().startswith("| Field") and ":---" not in ln:
            parts = [c.strip() for c in ln.strip().strip("|").split("|")]
            if len(parts) == 2:
                meta_rows.append((parts[0], parts[1]))

    doc = Document()
    configure_document(doc)
    build_cover_page(doc, meta_rows)

    i = start_idx
    n = len(lines)
    inserted_toc = False

    while i < n:
        ln = lines[i]
        stripped = ln.strip()

        # Skip horizontal rules (chapter breaks handle separation cleanly)
        if not stripped or stripped == "---":
            i += 1
            continue

        # Code block
        if stripped.startswith("```"):
            i += 1
            buf = []
            while i < n and not lines[i].strip().startswith("```"):
                buf.append(lines[i])
                i += 1
            i += 1  # consume closing ```
            add_code_block(doc, buf)
            continue

        # Display math $$...$$
        if stripped.startswith("$$"):
            if stripped.endswith("$$") and len(stripped) > 4:
                add_math_box(doc, [stripped[2:-2]])
                i += 1
                continue
            i += 1
            buf = []
            while i < n and not lines[i].strip().endswith("$$"):
                buf.append(lines[i])
                i += 1
            i += 1
            add_math_box(doc, buf)
            continue

        # Image ![alt](path)
        m_img = re.match(r"^!\[([^\]]*)\]\(([^)]+)\)$", stripped)
        if m_img:
            add_figure(doc, m_img.group(2), m_img.group(1))
            i += 1
            continue

        # Blockquote callout
        if stripped.startswith(">"):
            buf = []
            while i < n and lines[i].strip().startswith(">"):
                buf.append(lines[i].strip()[1:].lstrip())
                i += 1
            add_callout_box(doc, buf)
            continue

        # Table
        if stripped.startswith("|"):
            buf = []
            while i < n and lines[i].strip().startswith("|"):
                buf.append(lines[i])
                i += 1
            add_markdown_table(doc, buf)
            continue

        # Headings
        m_h = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if m_h:
            level = len(m_h.group(1))
            title = m_h.group(2).strip()

            # Start major chapters & References on a fresh page!
            need_break = (
                (level == 1 and title.startswith(("Chapter ", "References")))
                or (level == 2 and title.startswith(("Report Coverage Matrix", "List of Figures")))
            )
            if need_break:
                doc.add_page_break()

            p = doc.add_heading(level=level)
            p.paragraph_format.keep_with_next = True
            clean_title = re.sub(r"`([^`]+)`", r"\1", title)
            clean_title = clean_title.replace("**", "").replace("*", "")
            r = p.add_run(clean_title)
            set_run_font(r, FONT_BODY)
            if level == 1:
                set_para_bottom_border(p, HEX_INDIGO, sz=14)
            elif level == 2:
                set_para_bottom_border(p, "E2E8F0", sz=6)

            # Insert real Word TOC field immediately under "## Table of Contents"
            if level == 2 and "Table of Contents" in clean_title and not inserted_toc:
                add_toc_field(doc)
                inserted_toc = True

            i += 1
            continue

        # Figure / Table captions (*Figure ...* or *Table ...*)
        if re.match(r"^\*(Figure|Table)\s+\d+\.\d+\..*\*$", stripped):
            p = doc.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER if stripped.startswith("*Figure") else WD_ALIGN_PARAGRAPH.LEFT
            p.paragraph_format.space_before = Pt(1)
            p.paragraph_format.space_after = Pt(8)
            add_inline_runs(p, stripped, base_size=8.4, base_color=RGB_MUTED, base_italic=True)
            i += 1
            continue

        # Unordered bullet list
        m_ul = re.match(r"^(\s*)[-*]\s+(.*)$", ln)
        if m_ul:
            indent_lvl = min(len(m_ul.group(1)) // 2, 2)
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Mm(6 + indent_lvl * 5)
            p.paragraph_format.first_line_indent = Mm(-3.5)
            p.paragraph_format.space_before = Pt(1)
            p.paragraph_format.space_after = Pt(2.5)
            p.paragraph_format.line_spacing = 1.18
            bullet = "▪  " if indent_lvl == 0 else "◦  "
            rb = p.add_run(bullet)
            set_run_font(rb, FONT_BODY)
            rb.font.size = Pt(8.8)
            rb.font.color.rgb = RGB_INDIGO if indent_lvl == 0 else RGB_TEAL
            add_inline_runs(p, m_ul.group(2), base_size=9.3, base_color=RGB_SLATE)
            i += 1
            continue

        # Ordered list
        m_ol = re.match(r"^(\s*)(\d+\.)\s+(.*)$", ln)
        if m_ol:
            indent_lvl = min(len(m_ol.group(1)) // 2, 2)
            p = doc.add_paragraph()
            p.paragraph_format.left_indent = Mm(7 + indent_lvl * 5)
            p.paragraph_format.first_line_indent = Mm(-4.5)
            p.paragraph_format.space_before = Pt(1)
            p.paragraph_format.space_after = Pt(2.5)
            p.paragraph_format.line_spacing = 1.18
            rn = p.add_run(m_ol.group(2) + " ")
            set_run_font(rn, FONT_BODY)
            rn.font.size = Pt(9.3)
            rn.font.bold = True
            rn.font.color.rgb = RGB_NAVY
            add_inline_runs(p, m_ol.group(3), base_size=9.3, base_color=RGB_SLATE)
            i += 1
            continue

        # Normal paragraph (join consecutive wrapped lines)
        para_lines = [stripped]
        i += 1
        while (
            i < n
            and lines[i].strip()
            and not lines[i].strip().startswith(("#", "|", ">", "```", "$$", "![", "---"))
            and not re.match(r"^\s*[-*]\s+", lines[i])
            and not re.match(r"^\s*\d+\.\s+", lines[i])
        ):
            para_lines.append(lines[i].strip())
            i += 1

        joined = " ".join(para_lines)
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.paragraph_format.space_before = Pt(1.5)
        p.paragraph_format.space_after = Pt(4.5)
        p.paragraph_format.line_spacing = 1.22
        add_inline_runs(p, joined, base_size=9.4, base_color=RGB_SLATE)

    doc.save(str(DOCX_PATH))
    print(f"SAVED {DOCX_PATH} ({DOCX_PATH.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    convert()
