"""PDFs: their text a page at a time, the bookmarks and page numbers they carry, and single pages taken out of them."""

from __future__ import annotations

import contextlib
import io
import logging
import re
import threading
import zlib
from pathlib import Path
from typing import Iterator

import pypdf
from pypdf.errors import EmptyFileError
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, NullObject

from . import pdfpage
from .text import DAMAGED, TYPED, Unreadable, clean, has_text

logging.getLogger("pypdf").setLevel(logging.CRITICAL)  # what it has to say of a damaged file quotes the file

IN_MEMORY = 100 * 2**20  # a PDF up to this size is read whole: on the hosted app each separate read is a network trip
LOOKED_AT = 200          # on a page with fewer letters and digits than this, see whether it shows a picture
NO_WORDS = 32            # the contents of a page that take up no more bytes than this have no words in them to lose
MAX_BOOKMARKS = 1000


def opened(path: Path, password: str | None = None) -> pypdf.PdfReader:
    """The PDF, ready to read. Raises Unreadable if it is damaged, or needs a password (or another one)."""
    file = path.open("rb")
    try:
        if path.stat().st_size <= IN_MEMORY:
            with file:
                file = io.BytesIO(file.read())
        reader = pypdf.PdfReader(file)
        # Many PDFs are locked only against changes: those open with an empty password.
        if reader.is_encrypted and not reader.decrypt(password or ""):
            if password:
                raise Unreadable("wrong_password", "That password doesn't open this PDF. Try it again.")
            raise Unreadable("locked", "This PDF needs a password.")
        if not len(reader.pages):
            raise Unreadable("damaged", DAMAGED)
        return reader
    except Exception as e:  # noqa: BLE001 - a broken PDF makes pypdf fail in many ways, not all of them its own errors
        file.close()
        if isinstance(e, (Unreadable, OSError, MemoryError)):
            raise
        if isinstance(e, EmptyFileError):
            raise Unreadable("empty", "This file is empty.") from None
        if isinstance(e, NotImplementedError):
            raise Unreadable("protected", "This PDF is copy-protected in a way the app can't open.", e) from e
        raise Unreadable("damaged", DAMAGED, e) from e


def unlock(path: Path, password: str, copy: Path) -> None:
    """Save a copy of a locked PDF that opens without its password. The password itself is kept nowhere."""
    reader = opened(path, password)
    with contextlib.closing(reader.stream), copy.open("wb") as out:
        pypdf.PdfWriter(clone_from=reader).write(out)


# ---------------------------------------------------------------------------
# Reading one in
# ---------------------------------------------------------------------------

_NUMBER_RE = re.compile(r"\d[\d,.]*")
TABLE_MIN_NUMBERS = 8  # a page with fewer numbers than this isn't looked at for a table


_PATH_RE = re.compile(rb"[\d.]\s+(?:[lc]|re)\s")  # a line, a curve or a box being drawn


def _has_image(resources) -> bool:
    """Whether an image of some size is among the things a page can draw, directly or inside a form."""
    inside, seen = [resources], {}
    for _ in range(4):  # a form in a form in a form
        forms = []
        for found in filter(None, inside):
            drawn = found.get_object().get("/XObject")
            for item in (drawn.get_object() if drawn else {}).values():
                item = item.get_object()
                if not isinstance(item, DictionaryObject) or id(item) in seen:  # (it is missing; or in many of the others too)
                    continue
                seen[id(item)] = item
                if item.get("/Subtype") == "/Image" and int(item.get("/Width") or 0) * int(item.get("/Height") or 0) >= 10_000:
                    return True
                if item.get("/Subtype") == "/Form":
                    forms.append(item.get("/Resources"))
        inside = forms
    return False


def shows_picture(page) -> bool:
    """Whether there is something to see on a page without text: an image, or a drawing (a chart, or lettering turned
    into outlines). A blank page has neither."""
    try:
        contents = page.get_contents()
        drawing = contents.get_data() if contents is not None else b""
        return (len(_PATH_RE.findall(drawing)) >= 30 or b"\nBI" in drawing or b" BI" in drawing
                or (b"Do" in drawing and _has_image(page.get("/Resources"))))
    except Exception:  # noqa: BLE001 - nothing to be seen on a page that can't be opened
        return False


def _typed_on(page) -> list[str]:
    """What was typed onto a page once it was made, from the top down: into the fields of a form, each behind what it is
    said to be for, and beside the text."""
    found = []
    try:
        for item in page.get("/Annots", ArrayObject()).get_object():
            around = [item.get_object()]  # a field, and the ones it is part of: they can say for it what it is and holds
            while "/Parent" in around[-1] and len(around) < 5:
                around.append(around[-1]["/Parent"])

            def says(key: str):
                return next((e[key] for e in around if key in e), None)

            what, label, value = says("/Subtype"), "", says("/Contents")
            if what == "/Widget":
                what, label, value = says("/FT"), str(says("/TU") or ""), says("/V")
            if what == "/Btn":  # a box that is ticked, or one of several to choose from
                state = str(says("/AS") or "/Off")
                value = "" if state == "/Off" or not label else state[1:] if int(says("/Ff") or 0) & 0x8000 else "✓"
            value = " ".join(clean(", ".join(map(str, value)) if isinstance(value, list) else str(value or "")).split())
            seen = not int(says("/F") or 0) & 2 and not (what == "/Tx" and int(says("/Ff") or 0) & 0x2000)  # nor a password
            if value and seen and what in ("/FreeText", "/Tx", "/Ch", "/Btn"):
                left, top = float(says("/Rect")[0]), float(says("/Rect")[3])
                found.append((-round(top / 10), left, f"{' '.join(clean(label).split())}: {value}" if label else value))
    except Exception:  # noqa: BLE001 - the page's own text is still there
        pass
    return [text for *_, text in sorted(found)]


def _spoiled(page) -> bool:
    """Whether a page that came out blank is so because it is damaged: its contents aren't in the file, or don't unpack as they
    were packed. (pypdf makes what it can of those, often nothing at all, and lets it pass.) Books have pages that are blank
    on purpose too: with no contents, or with whole ones that hold no words."""
    try:
        contents = page.get("/Contents", ArrayObject()).get_object()
        for part in contents if isinstance(contents, ArrayObject) else [contents]:
            part = part.get_object()
            if isinstance(part, NullObject):
                continue
            part.get_data()  # (this comes first: it stops at what unpacks to gigabytes)
            if part.get("/Filter") in ("/FlateDecode", ["/FlateDecode"]) and len(part._data) > NO_WORDS:
                zlib.decompress(part._data)  # which goes by the checksum
    except Exception:  # noqa: BLE001 - whatever it is that isn't there, or can't be unpacked
        return True
    return False


def _page(reader: pypdf.PdfReader, number: int) -> dict:
    """One page as `read` gives it."""
    try:
        page = reader.pages[number - 1]
        text, table = pdfpage.read(page)
    except Exception:  # noqa: BLE001 - whatever is wrong with it, it is this page's trouble and not the book's
        return {"n": number, "text": "", "damaged": True}
    out = {"n": number, "text": text}
    if len(_NUMBER_RE.findall(text)) >= TABLE_MIN_NUMBERS and (laid_out := table()):
        out["table"] = laid_out
    if len(text) < 5 * LOOKED_AT and sum(c.isalnum() for c in text) < LOOKED_AT and shows_picture(page):
        out["picture"] = True
    elif not text and _spoiled(page):
        out["damaged"] = True
    if (has_text(text) or not out.get("picture")) and (typed := _typed_on(page)):  # (on a scan, Claude reads it with the rest)
        for key in out.keys() & {"text", "table"}:
            out[key] = "\n".join([out[key], "", TYPED, *(f"- {line}" for line in typed)]).strip()
    return out


def read(path: Path, first: int = 1) -> Iterator[dict]:
    """Read a PDF a page at a time, from page `first`: how many pages there are, then each of them, then what the file
    says of itself (see kinds.read, which describes what comes). A page that can't be read is marked and passed over;
    it used to cost the whole book."""
    reader = opened(path)
    with contextlib.closing(reader.stream):  # closed before the last word is given: Windows doesn't move an open file
        yield {"kind": "pdf", "pages": len(reader.pages)}
        for number in range(first, len(reader.pages) + 1):
            yield _page(reader, number)
        last = about(reader)
    yield {"end": True, **last}


_NOT_A_TITLE_RE = re.compile(r"(?:page|slide|seite|p\.?)?\s*\d*", re.IGNORECASE)


def _bookmarks(reader: pypdf.PdfReader) -> list[dict]:
    """The PDF's bookmarks as an outline: {t: title, p: page, l: level}, in the order of the pages."""
    out = []

    def walk(items: list, level: int) -> None:
        for item in items:
            if isinstance(item, list):
                walk(item, level + 1)
                continue
            title, index = " ".join(clean(str(item.title or "")).split())[:200], reader.get_destination_page_number(item)
            if title and index is not None and index >= 0:
                out.append({"t": title, "p": index + 1, "l": level})
    try:
        walk(reader.outline, 1)
    except Exception:  # noqa: BLE001 - damaged bookmarks: what was read of them is still worth having
        pass
    # Bookmarks a program made by itself ("Slide 1", "Slide 2") say nothing, nor does one for the file as a whole. And one for
    # each paragraph and figure, made from the tags that a screen reader goes by, is the text once more.
    if (len({e["p"] for e in out}) < 2 or len(out) > max(100, 10 * len(reader.pages))
            or sum(not _NOT_A_TITLE_RE.fullmatch(e["t"]) for e in out) < len(out) / 2):
        return []
    while len(out) > MAX_BOOKMARKS and (deepest := max(e["l"] for e in out)) > 1:
        out = [e for e in out if e["l"] < deepest]
    return sorted(out[:MAX_BOOKMARKS], key=lambda e: e["p"])


def _page_labels(reader: pypdf.PdfReader) -> list[str] | None:
    """The number each page has in print ("iv", "12"), where the PDF gives them and they aren't simply its place."""
    try:
        if "/PageLabels" not in reader.root_object:
            return None
        labels = [clean(label)[:12] for label in reader.page_labels]
    except Exception:  # noqa: BLE001 - a nicety the book does without
        return None
    return labels if any(labels) and labels != [str(n) for n in range(1, len(labels) + 1)] else None


def about(reader: pypdf.PdfReader) -> dict:
    """What a PDF says of itself, apart from its pages."""
    outline = _bookmarks(reader)
    return {"outline": outline, "outline_from": "bookmarks" if outline else None, "printed": _page_labels(reader)}


def count(path: Path, most: int) -> int:
    """How many pages a PDF has that is to go to Claude as it is: once each of them has been found in it, unless there are
    more than `most`. Raises Unreadable, "locked" for one with any lock on it: Claude takes none of those, not even one
    that opens without a password."""
    data = path.read_bytes()
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if not reader.is_encrypted:
            pages = len(reader.pages)
            return pages if pages > most else sum(1 for page in reader.pages if page.mediabox)
    except Exception as e:  # noqa: BLE001 - see opened
        if isinstance(e, MemoryError):
            raise
        if b"/Encrypt" not in data:  # some locks (AES) make the reader fail outright rather than say so
            raise Unreadable("damaged", DAMAGED, e) from e
    raise Unreadable("locked", "This PDF is locked.")


def look(path: Path, numbers: list[int]) -> dict:
    """What `about` gives, and which of these pages (read without finding any text) show a picture: for a PDF whose text
    was read by an earlier version of the app, so that it needn't be read again."""
    reader = opened(path)
    with contextlib.closing(reader.stream):
        return {**about(reader), "pictures": [n for n in numbers if n <= len(reader.pages) and _page(reader, n).get("picture")]}


# ---------------------------------------------------------------------------
# Single pages, as they are printed
# ---------------------------------------------------------------------------

KEPT_OPEN_S = 120  # the PDF whose pages were last asked for stays open this long: the next page is often from it too
_open: dict = {}   # that PDF: key (its path, time and size), reader, timer
_open_lock = threading.Lock()  # a reader does one thing at a time

# What a learner writes or draws on a page of a PDF, and the fields that they fill in. (A link isn't.)
_WRITTEN_ON = {"/FreeText", "/Highlight", "/Underline", "/StrikeOut", "/Squiggly", "/Ink", "/Line", "/Square", "/Circle",
               "/Polygon", "/PolyLine", "/Stamp", "/Caret", "/Widget"}
_TIES = ("/P", "/Popup", "/Parent", "/IRT", "/A", "/AA", "/Dest")  # what such a mark holds on to elsewhere in the file


def let_go() -> None:
    """Close the PDF kept open, if there is one: before its file is moved or deleted, or when nobody has asked for a page
    of it for a while."""
    with _open_lock:
        _close()


def _close() -> None:
    if _open:
        _open["timer"].cancel()
        _open["reader"].stream.close()
        _open.clear()


def _kept_open(path: Path) -> pypdf.PdfReader:
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if _open.get("key") != key:
        _close()
        _open.update(key=key, reader=opened(path))
    else:
        _open["timer"].cancel()
    _open["timer"] = timer = threading.Timer(KEPT_OPEN_S, let_go)
    timer.daemon = True
    timer.start()
    return _open["reader"]


def _own_marks(page, writer: pypdf.PdfWriter) -> list:
    """What was written or drawn on a page after it was made, without what ties each mark to other things."""
    marks = []
    try:
        for item in page.get("/Annots", ArrayObject()).get_object():
            item = item.get_object()
            field = item.get("/Subtype") == "/Widget"
            if item.get("/Subtype") in _WRITTEN_ON and (not field or "/AP" in item):
                mark = DictionaryObject({k: v for k, v in item.items() if k not in _TIES})
                if field:  # it is part of a form, which stays behind: a stamp that looks the same isn't
                    mark[NameObject("/Subtype")] = NameObject("/Stamp")
                marks.append(writer._add_object(mark.clone(writer)))
    except Exception:  # noqa: BLE001 - the page itself is what was asked for
        pass
    return marks


def pdf_pages(path: Path, numbers: list[int]) -> bytes:
    """A PDF holding just these pages (counted from 1) of another, in the order given.

    Without their links: a link holds on to the page it leads to, so that a contents page taken with its links would
    bring the whole book with it. Raises Unreadable if the file, or one of the pages, is damaged."""
    writer, out = pypdf.PdfWriter(), io.BytesIO()
    try:
        with _open_lock:
            reader = _kept_open(path)
            for n in numbers:
                page = reader.pages[n - 1]
                taken = writer.add_page(page, excluded_keys=["/Annots"])
                if marks := _own_marks(page, writer):
                    taken[NameObject("/Annots")] = ArrayObject(marks)
            reader.resolved_objects.clear()  # what it has read of the file (the pictures of a scan, say) isn't kept as well
        writer.write(out)
    except (Unreadable, OSError, MemoryError):
        raise
    except Exception as e:  # noqa: BLE001 - as varied as what can be wrong with a file
        which = f"Page {numbers[0]}" if len(numbers) == 1 else "One of these pages"
        raise Unreadable("damaged", f"{which} couldn't be taken out of the PDF.", e) from e
    return out.getvalue()
