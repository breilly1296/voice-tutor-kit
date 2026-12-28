"""Small PDFs for the tests, made with pypdf alone: pages of text placed at exact positions (so a table can
be laid out in columns), and pages with nothing on them, which is what a scanned page looks like to a text
extractor.

    make_pdf([[(72, 720, "Cash"), (300, 720, "12,000")], []])   # a page with two words, then a blank one

A page can also be given as a tuple of its contents, each made by `packed`: so a test can damage them.
"""

import io

import pypdf
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, EncodedStreamObject, IndirectObject, NameObject

Page = list[tuple]  # (x, y, text), and its size if it has one of its own: points from the bottom-left corner of a 612 x 792 page


def _escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def contents(items: Page, size: int = 11) -> bytes:
    """What stands in a page for these words."""
    return "\n".join(f"BT /F1 {(*own, size)[0]} Tf {x} {y} Td ({_escape(t)}) Tj ET" for x, y, t, *own in items).encode("latin-1")


def packed(data: bytes, spoil=lambda data: data) -> EncodedStreamObject:
    """The contents of a page, packed as most programs do. spoil: what has happened to the packed bytes since."""
    stream = DecodedStreamObject()
    stream.set_data(data)
    stream = stream.flate_encode()
    stream._data = spoil(stream._data)
    return stream


def make_pdf(pages: list[Page | tuple], size: int = 11) -> bytes:
    w = pypdf.PdfWriter()
    font = w._add_object(DictionaryObject({
        NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"), NameObject("/Encoding"): NameObject("/WinAnsiEncoding")}))
    for items in pages:
        page = w.add_blank_page(width=612, height=792)
        if not items:
            continue
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        if isinstance(items, list):
            stream = DecodedStreamObject()
            stream.set_data(contents(items, size))
            items = (stream,)
        parts = [IndirectObject(9999, 0, w) if part is None else w._add_object(part) for part in items]  # None: not in the file
        page[NameObject("/Contents")] = parts[0] if len(parts) == 1 else ArrayObject(parts)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def lines(rows: list[str], x: float = 72, top: float = 720, step: float = 16) -> Page:
    """Ordinary text: one string a line, down the page."""
    return [(x, top - i * step, row) for i, row in enumerate(rows)]


def table(rows: list[list[str]], columns: list[float], top: float = 720, step: float = 16) -> Page:
    """A table: every row's cells at the same x positions."""
    return [(columns[j], top - i * step, cell) for i, row in enumerate(rows) for j, cell in enumerate(row) if cell]
