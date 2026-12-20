"""Small PDFs for the tests, made with pypdf alone: pages of text placed at exact positions (so a table can
be laid out in columns), and pages with nothing on them, which is what a scanned page looks like to a text
extractor.

    make_pdf([[(72, 720, "Cash"), (300, 720, "12,000")], []])   # a page with two words, then a blank one
"""

import io

import pypdf
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

Page = list[tuple[float, float, str]]  # (x, y, text): points from the bottom-left corner of a 612 x 792 page


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def make_pdf(pages: list[Page], size: int = 11) -> bytes:
    w = pypdf.PdfWriter()
    font = w._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"), NameObject("/Encoding"): NameObject("/WinAnsiEncoding")}))
    for items in pages:
        page = w.add_blank_page(width=612, height=792)
        if not items:
            continue
        stream = DecodedStreamObject()
        stream.set_data("\n".join(f"BT /F1 {size} Tf {x} {y} Td ({_escape(t)}) Tj ET" for x, y, t in items).encode("latin-1"))
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        page[NameObject("/Contents")] = w._add_object(stream)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def lines(rows: list[str], x: float = 72, top: float = 720, step: float = 16) -> Page:
    """Ordinary text: one string a line, down the page."""
    return [(x, top - i * step, row) for i, row in enumerate(rows)]


def table(rows: list[list[str]], columns: list[float], top: float = 720, step: float = 16) -> Page:
    """A table: every row's cells at the same x positions."""
    return [(columns[j], top - i * step, cell) for i, row in enumerate(rows) for j, cell in enumerate(row) if cell]
