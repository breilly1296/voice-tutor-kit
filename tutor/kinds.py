"""What kinds of file the app takes as study material, and reading each of them into pages of text.

Nothing here knows about subjects or records: a file goes in, its pages come out (see `read`). It runs in the server for
small files, in a process of its own for the rest (see extract.py), and in the command line's own process.
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import posixpath
import re
from collections import Counter
from datetime import datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable, Iterable, Iterator
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from . import office, pdf
from .text import DAMAGED, HEAD, PAGE_CHARS, Unreadable, clean, cut, decode, plain

# What a file's name says it is.
KINDS = {
    ".pdf": "pdf", ".docx": "docx", ".docm": "docx", ".pptx": "pptx", ".pptm": "pptx", ".ppsx": "pptx", ".epub": "epub",
    ".html": "html", ".htm": "html", ".xhtml": "html", ".xlsx": "table", ".xlsm": "table", ".csv": "table", ".tsv": "table",
    ".txt": "text", ".text": "text", ".md": "text", ".markdown": "text", ".json": "text", ".vtt": "text", ".srt": "text",
}
PLAIN = {ending for ending, kind in KINDS.items() if kind in ("text", "html")} | {".csv", ".tsv"}  # nothing but text
TAKEN = "PDF, Word, PowerPoint, Excel, EPUB, web pages (.html), CSV, text and Markdown"

# What to do with the files people have that the app can't read.
SAVE_AS = {
    ".doc": "In Word, save it as .docx or PDF.",
    ".rtf": "Open it in Word and save it as .docx or PDF.",
    ".odt": "In LibreOffice, save it as .docx or PDF.",
    ".pages": "In Pages, export it to Word or PDF.",
    ".ppt": "In PowerPoint, save it as .pptx or PDF.",
    ".pps": "In PowerPoint, save it as .pptx or PDF.",
    ".odp": "In LibreOffice, save it as .pptx or PDF.",
    ".key": "In Keynote, export it to PowerPoint or PDF.",
    ".xls": "In Excel, save it as .xlsx.",
    ".xlsb": "In Excel, save it as .xlsx.",
    ".ods": "In LibreOffice, save it as .xlsx.",
    ".numbers": "In Numbers, export it to Excel or CSV.",
    ".gdoc": "It is only a link to Google Docs. There, choose File, Download, and Word or PDF.",
    ".gslides": "It is only a link to Google Slides. There, choose File, Download, and PowerPoint or PDF.",
    ".gsheet": "It is only a link to Google Sheets. There, choose File, Download, and Excel.",
    ".mht": "In the browser, save the page as a PDF (Print, Save as PDF).",
    ".mhtml": "In the browser, save the page as a PDF (Print, Save as PDF).",
    ".zip": "Unpack it first, then add the files that were in it.",
    ".rar": "Unpack it first, then add the files that were in it.",
    ".7z": "Unpack it first, then add the files that were in it.",
    **dict.fromkeys((".mobi", ".azw", ".azw3", ".kfx"), "If the book isn't copy-protected, save it as .epub or PDF with a "
                    "program such as Calibre."),
    **dict.fromkeys((".jpg", ".jpeg", ".png", ".gif", ".webp", ".heic", ".tif", ".tiff", ".bmp"),
                    "Save the picture as a PDF and add that: Claude can then write out what is on it. Or attach it in the "
                    "conversation."),
    **dict.fromkeys((".mp3", ".m4a", ".wav", ".mp4", ".mov", ".webm", ".ogg"),
                    "Add a transcript of the recording instead (.txt, .vtt or .srt)."),
}


def ending(name: str) -> str:
    """The end of a file's name that says what kind it is (".pdf"), or Unreadable with what to do instead for a kind the
    app can't read. Costs nothing, so a file can be turned down before it has been sent or saved."""
    suffix = Path(name).suffix.lower()
    if suffix in KINDS:
        return suffix
    if suffix in SAVE_AS:
        raise Unreadable("kind", f"The app can't read {suffix} files. {SAVE_AS[suffix]}")
    if not suffix:
        raise Unreadable("kind", "This file's name doesn't end in what kind of file it is (.pdf, say). Rename it, then add "
                                 "it again.")
    raise Unreadable("kind", f"The app can't read {suffix[:12]} files. It takes {TAKEN}.")


OLD_OFFICE = b"\xd0\xcf\x11\xe0"  # how .doc, .xls and .ppt files begin, and new ones that are locked with a password


def kind_of(path: Path, form: str) -> str:
    """The kind of a file by what is in it, which isn't always what its name says (`form`, its ending). A workbook is
    "xlsx" here."""
    with path.open("rb") as f:
        head = f.read(2048)
    if not head:
        raise Unreadable("empty", "This file is empty.")
    if head.startswith(b"%PDF-") or (form not in PLAIN and b"%PDF-" in head[:1024]):  # (notes may speak of it)
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        with office.Zipped(path) as z:
            inside = {"word": "docx", "ppt": "pptx", "xl": "xlsx"}.get(z.main_part().partition("/")[0])
            if inside is None and "META-INF/container.xml" in z.names:
                inside = "epub"
        if inside is None:
            raise Unreadable("damaged", DAMAGED)
        return inside
    if head.startswith(OLD_OFFICE):
        raise Unreadable("locked_file", "This file needs a password, or an old version of Office made it. Open it and save a "
                                        "copy without a password, as .docx, .pptx, .xlsx or PDF.")
    if head.startswith(b"{\\rtf"):
        raise Unreadable("kind", f"This is an .rtf file. {SAVE_AS['.rtf']}")
    if form in PLAIN:
        return KINDS[form]
    if re.match(rb"\s*(<!doctype html|<html)", head, re.IGNORECASE):
        raise Unreadable("web_page", "This is a web page, not the file itself: the site may have asked you to sign in. "
                                     "Download the file again.")
    raise Unreadable("damaged", DAMAGED)


def read(path: Path, name: str, first: int = 1) -> Iterator[dict]:
    """Read a file a page at a time. What comes, in this order:

    {kind, pages}   what the file is, and how many pages it has;
    {n, text}       each page, with table: the same with its columns kept in line, where it has a table of figures;
                    picture: true, for a page with little or no text that shows a picture; damaged: true, for one that
                    couldn't be read;
    {end: true}     and what the file says of itself: outline [{t, p, l}] and outline_from, printed (the number each page
                    has in print), title, guessed (its characters may be wrong), note (what was left out, in words).

    first: the page of a PDF to begin at. Raises Unreadable, which says why in words for the learner, when nothing can be
    made of the file.
    """
    form = ending(name)
    kind = kind_of(path, form)
    if kind == "pdf":
        yield from pdf.read(path, first)
        return
    try:
        pages, about = {"docx": _docx, "pptx": _pptx, "epub": _epub, "xlsx": _workbook, "html": _web_page, "table": _csv,
                        "text": _text}[kind](path, form)
    except (Unreadable, OSError, MemoryError):
        raise
    except Exception as e:  # noqa: BLE001 - a part is missing, or isn't what it should be
        raise Unreadable("damaged", DAMAGED, e) from e
    if sum(map(len, pages)) > MAX_TEXT:
        raise Unreadable("too_big", "There is more text in this file than the app can search. Split it into parts and add "
                                    "those.")
    outline = []
    for n, page in enumerate(pages, start=1):
        outline += [{"t": m[2].strip()[:200], "p": n, "l": len(m[1])} for m in _HEADING_RE.finditer(page) if m[2].strip()]
        pages[n - 1] = clean(page.replace(HEAD, "#"), spacing=True)
    if not about.get("outline") and outline:
        about.update(outline=outline, outline_from="headings")
    yield {"kind": "table" if kind == "xlsx" else kind, "pages": len(pages)}
    pictures = about.pop("pictures", ())
    for n, page in enumerate(pages, start=1):
        yield {"n": n, "text": page, **({"picture": True} if n in pictures else {})}
    yield {"end": True, **about}


MAX_TEXT = 20_000_000  # characters: some 5,000 pages
_HEADING_RE = re.compile(rf"^({HEAD}+) (.*)$", re.MULTILINE)


def gather(events: Iterable[dict], on_page: Callable[[int, int], None] | None = None) -> dict:
    """What `read` gives, put together: {kind, pages: [text], tables: {"2": text}, pictures: [2, 3], damaged: [4], and
    what the file says of itself}. on_page(pages read, pages in all) is called as they come."""
    got: dict = {"kind": "", "pages": [], "tables": {}, "pictures": [], "damaged": []}
    total = 0
    for event in events:
        if "n" in event:
            got["pages"].append(event["text"])
            if event.get("table"):
                got["tables"][str(event["n"])] = event["table"]
            for mark, listed in (("picture", "pictures"), ("damaged", "damaged")):
                if event.get(mark):
                    got[listed].append(event["n"])
            if on_page:
                on_page(event["n"], total)
        elif "pages" in event:
            got["kind"], total = event["kind"], event["pages"]
        else:
            got.update({k: v for k, v in event.items() if k != "end" and v})
    return got


# ---------------------------------------------------------------------------
# Word and PowerPoint (see office.py)
# ---------------------------------------------------------------------------


def _docx(path: Path, form: str) -> tuple[list[str], dict]:
    with office.Zipped(path) as z:
        return office.docx(z, z.main_part()), {}


def _pptx(path: Path, form: str) -> tuple[list[str], dict]:
    with office.Zipped(path) as z:
        pages, pictures = office.pptx(z, z.main_part())
    return pages, {"pictures": pictures}


# ---------------------------------------------------------------------------
# Tables: 40 rows a page, the heading row on every one of them
# ---------------------------------------------------------------------------

ROWS_A_PAGE, MAX_ROWS, MAX_COLUMNS = 40, 20_000, 60


def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float):  # ten figures are plenty, as long as the cents of a large amount are among them
        return f"{value:.{10 if abs(value) < 1e7 else 15}g}" if abs(value) < 1e15 else str(value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d" if value.time() == time() else "%Y-%m-%d %H:%M")
    if isinstance(value, timedelta):  # "30:05:00", and not "1 day, 6:05:00"
        s = round(value.total_seconds())
        return f"{'-' if s < 0 else ''}{abs(s) // 3600}:{abs(s) // 60 % 60:02}:{abs(s) % 60:02}"
    return plain(str(value))


@cache
def _format(code: str) -> str:
    """How a workbook writes what a cell holds ("#,##0.00"), without the signs, words, colour and room around it, and without
    what it does with less than nothing."""
    return re.sub(r'"[^"]*"|\\.|\[[^\]]*\]|[_*].|[^\w#?.,%;/@:]', "", code).split(";")[0].lower()


def _as_shown(cell) -> object:
    """What a cell of a workbook holds, the way the workbook shows it, for that is how the learner knows it: "5.25%" where
    0.0525 is kept, "1,932.80" for a payment that was worked out as 1932.80146, "Jan 2026" for a month."""
    value = cell.value
    if type(value) not in (int, float, datetime):
        return value
    try:
        form = _format(cell.number_format)
    except IndexError:  # the part of the file that has the formats is gone
        return value
    if isinstance(value, datetime):  # (a date that has no month's name in it stays as it is: 2026-03-31)
        named = "mmm" in form and value.time() == time()
        return f"{f'{value.day} ' if 'd' in form else ''}{value:%b %Y}" if named else value
    m = re.fullmatch(r"([#0?,]*[#0?])(?:\.(0+))?(%?)", form)
    if not m or abs(value) >= 1e15:
        return value
    number = Decimal(f"{value:.15g}") * (100 if m[3] else 1)
    number = number.quantize(Decimal(1).scaleb(-len(m[2] or "")), ROUND_HALF_UP) + 0  # (+ 0: no "-0.00")
    return f"{number:{',' if ',' in m[1] else ''}f}{m[3]}"


def _shown_rows(sheet, columns: int | None) -> Iterator[tuple]:
    """The rows of a sheet that have something in them, the numbers the way the workbook shows them."""
    empty = None
    for row in sheet.iter_rows(max_col=columns):
        if row is empty:  # it is the same one for every row that isn't there, and one stray cell can make that a million
            continue
        values = tuple(map(_as_shown, row))
        if values.count(None) == len(values):
            empty = row
        else:
            yield values


def _sheet(rows: Iterable[list | tuple], title: str = "") -> tuple[list[str], set[str]]:
    """(a sheet's pages, what to say of the rows and columns that were left out)."""
    kept, left_out = [], set()
    for row in rows:
        if row.count(None) + row.count("") == len(row):  # one stray cell can put a million of these before it
            continue
        if len(kept) == MAX_ROWS:
            left_out.add(f"Only the first {MAX_ROWS:,} rows of a sheet are kept.")
            break
        kept.append([_cell(v) for v in row[:MAX_COLUMNS]])
        if any(v not in (None, "") for v in row[MAX_COLUMNS:]):
            left_out.add(f"Only the first {MAX_COLUMNS} columns of a sheet are kept.")
    if not kept:
        return [], left_out
    # The heading row is the first about as wide as the table: a title often stands above it.
    width = max(sum(map(bool, row)) for row in kept[:20])
    top = next(i for i, row in enumerate(kept) if sum(map(bool, row)) * 2 > width)
    above = "\n".join(" ".join(filter(None, row)) for row in kept[:top])
    table = kept[top:]
    if len(table) > 1 and max(map(len, table[0])) > 500:  # a row like any other: some of it on every page, all of it once
        table = [[cell[:500] for cell in table[0]], *table]
    blocks = office.table_blocks(table, most=ROWS_A_PAGE)
    head = [f"{HEAD} {title}"] * bool(title)
    return ["\n\n".join([*(head if i == 0 else [title] * bool(title)), *([above] if above and i == 0 else []), block])
            for i, block in enumerate(blocks)], left_out


@contextlib.contextmanager
def sheets(path: Path, columns: int | None = MAX_COLUMNS + 1,
           as_shown: bool = False) -> Iterator[list[tuple[str, Iterator[tuple]]]]:
    """The sheets of a workbook, but for hidden ones: (name, its rows). Open only as long as they are being read:
    Windows doesn't delete a file that is open. columns: so many of them (one more than are kept shows that there are more).
    as_shown: with the numbers the way the workbook shows them, not the way it keeps them."""
    import openpyxl  # here, since only a workbook needs it

    with office.Zipped(path) as z:
        for name in z.names:
            if name.endswith((".xml", ".rels")):
                z.source(name)  # looked over for traps first: openpyxl opens whatever it is given
    try:
        book = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception as e:  # noqa: BLE001 - openpyxl fails on a damaged workbook in ways of every kind
        raise Unreadable("damaged", DAMAGED, e) from e
    found: list = []
    try:
        shown = [sheet for sheet in book.worksheets if sheet.sheet_state == "visible"]
        for sheet in shown:
            sheet.reset_dimensions()  # a sheet says how far it reaches, and one stray cell can make that millions
        found = [(sheet.title, _shown_rows(sheet, columns) if as_shown else sheet.iter_rows(values_only=True, max_col=columns))
                 for sheet in shown]
        yield found
    finally:
        for _, rows in found:
            rows.close()  # (a sheet not read to its end keeps the file open)
        book.close()


def _workbook(path: Path, form: str) -> tuple[list[str], dict]:
    pages, left_out = [], set()
    with sheets(path, as_shown=True) as found:
        for title, rows in found:
            some, more = _sheet(rows, title)
            pages += some
            left_out |= more
    return pages, {"note": " ".join(sorted(left_out))}


def as_csv(path: Path, most: int) -> str:
    """The sheets of a workbook as CSV, each under its name, from the first cell on. Raises Unreadable, "too_long" once it
    comes to more than `most` characters."""
    out, length = [], 0
    with sheets(path, columns=None) as found:
        for title, rows in found:
            text = io.StringIO()
            write = csv.writer(text, lineterminator="\n").writerow
            for row in rows:
                cells = [_cell(v) for v in row]
                while cells and not cells[-1].strip():
                    cells.pop()
                if cells:
                    write(cells)
                if length + text.tell() > most:
                    raise Unreadable("too_long", "There is too much in this workbook.")
            if text.tell():
                out.append(f"Sheet: {title}\n{text.getvalue()}")
                length += len(out[-1])
    return "\n".join(out)


def separator(text: str) -> str:
    """What stands between the columns of a CSV file: Excel writes semicolons in much of the world."""
    best, sign = 0.0, ","
    for one in "\t;|,":  # the comma last: the others hardly ever line up by chance, and it does, in amounts
        widths = Counter(len(row) for row in csv.reader(text[:20_000].splitlines()[:50], delimiter=one) if row)
        width, rows = max(widths.items(), key=lambda w: (w[0] > 1, w[1]), default=(1, 0))
        if width > 1 and rows / sum(widths.values()) > best:
            best, sign = rows / sum(widths.values()), one
    return sign


def _csv(path: Path, form: str) -> tuple[list[str], dict]:
    text, guessed = decode(path.read_bytes())
    text = plain(text)
    try:
        pages, left_out = _sheet(csv.reader(io.StringIO(text), delimiter=separator(text)))
    except csv.Error:  # not a table after all: its text is still worth having
        pages, left_out = cut(text), set()
    return pages, {"guessed": guessed, "note": " ".join(sorted(left_out))}


# ---------------------------------------------------------------------------
# Text, Markdown, and the transcripts that come with recordings
# ---------------------------------------------------------------------------


_FENCE_RE = re.compile(r"\s*(```|~~~)(?!.*\1)")


def _markdown(text: str) -> str:
    """Markdown with its headings marked, but for the lines of code that begin the same way."""
    out, fenced = [], False
    for line in text.split("\n"):
        if _FENCE_RE.match(line):
            fenced = not fenced
        elif not fenced and len(line) < 500 and (m := re.match(r"(#{1,6}) +(.*?)(?: +#+)? *$", line)):
            line = f"{HEAD * len(m[1])} {m[2].replace('**', '')}"
        elif (not fenced and out and re.fullmatch(r"=+|-{3,}", line) and re.match(r"\w", out[-1])
              and (len(out) < 2 or not out[-2])):
            out[-1], line = f"{HEAD * (1 if line[0] == '=' else 2)} {out[-1]}", ""
        out.append(line)
    return "\n".join(out)


def _fenced(pages: list[str]) -> list[str]:
    """Pages of Markdown on which code that goes on over the end of a page is closed there, and opened again on the next."""
    left = sum(bool(_FENCE_RE.match(line)) for page in pages for line in page.split("\n"))
    out, fence = [], ""
    for page in pages:
        before = fence
        for line in page.split("\n"):
            if _FENCE_RE.match(line):
                left -= 1
                fence = line.strip() if left and not fence else ""  # (one that is never closed isn't gone by)
        out.append("\n".join(filter(None, [before, page, fence[:3]])))
    return out


_CUE_RE = re.compile(r"(?:(\d+):)?(\d\d):(\d\d)[.,]\d+\s*-->")


def _transcript(text: str) -> str:
    """A recording's subtitles as something to read: what was said, with the time once in a while."""
    paragraphs: list[str] = []
    at, last, speaker = "", "", ""
    lines = [line.strip() for line in text.split("\n")]
    for line, after in zip(lines, [*lines[1:], ""]):
        if m := _CUE_RE.match(line):
            at = f"[{f'{int(m[1])}:' if int(m[1] or 0) else ''}{m[2]}:{m[3]}]"
            continue
        said = re.sub(r"<[^<>]*>", "", re.sub(r"<v(?:\.[^\s<>]+)? ([^<>]+)>", r"\1: ", line)).strip()
        # Not the file's own lines and numbers (over a time); and subtitles that roll up show each line twice.
        if not at or not said or (said.isdigit() and _CUE_RE.match(after)) or said == last:
            continue
        last = said
        name = m[1] if (m := re.match(r"([^:]{2,40}): ", said)) else speaker
        if paragraphs and name == speaker and len(paragraphs[-1]) < 600:
            paragraphs[-1] += " " + (said[len(name) + 2:] if m else said)
        else:
            paragraphs.append(f"{at} {said}")
        speaker = name
    return "\n\n".join(paragraphs)


def _text(path: Path, form: str) -> tuple[list[str], dict]:
    text, guessed = decode(path.read_bytes())
    sheets = [plain(sheet) for sheet in text.split("\f")]
    if form in (".md", ".markdown"):
        sheets = [_markdown(sheet) for sheet in sheets]
    elif form in (".vtt", ".srt"):
        sheets = [_transcript("\n".join(sheets))]
    elif form == ".json" and "\n" not in text.strip():
        try:  # not indented: a few kilobytes of lists inside one another would come out as many megabytes
            sheets = [json.dumps(json.loads(text), ensure_ascii=False, indent=0)]
        except (ValueError, RecursionError):
            pass  # not valid JSON: as it stands, then
    pages = cut("\f".join(sheets))
    return _fenced(pages) if form in (".md", ".markdown") else pages, {"guessed": guessed}


# ---------------------------------------------------------------------------
# Web pages and EPUB books
# ---------------------------------------------------------------------------


ITEM = "\x05"  # behind the number of a list's item, until its words are known

# A formula (MathML): what is letters, numbers and signs in it; the signs with a space on either side; those that nobody
# sees ("of", "times"); and what stands below something and above it, by its place among the parts.
_SAID = ("mi", "mn", "mo", "mtext", "ms")
_SPACED = frozenset("=≠<>≤≥≈≡∼+-−–±×÷⋅·∈→⇒⇔")
_UNSEEN = {0x2061: " ", 0x2062: "", 0x2063: "", 0x2064: " "}
_SCRIPTS = {"msub": (1, 0), "msup": (0, 1), "msubsup": (1, 2), "munder": (1, 0), "mover": (0, 1), "munderover": (1, 2)}


def _formula(e: ET.Element) -> str:
    """A formula of a web page or an e-book, on one line like those of Word (office.math_text): "PV = FV/(1 + i)^n"."""
    if e.tag in _SAID:
        said = plain("".join(e.itertext()).strip(" \t\r\n")).translate(_UNSEEN)
        return f" {said} " if said in _SPACED or re.match(r"[^\W\d_]{2}", said) else said
    inside = [x for x in e if not x.tag.startswith("annotation")]
    parts = [_formula(x) for x in inside]
    if e.tag in ("mtable", "mtr", "mlabeledtr"):  # lines of a calculation below each other, or a matrix
        between = ("; ", "\n") if e.tag == "mtable" else (", ", " ")
        return between[any(re.search("[=<>≤≥≈]", text) for text in parts)].join(filter(None, parts))
    if e.tag == "mfenced":
        return e.get("open", "(") + ", ".join(parts) + e.get("close", ")")
    if e.tag in ("mspace", "mphantom", "mmultiscripts"):
        return " " if e.tag != "mmultiscripts" else " ".join(filter(None, parts))
    flat = [" ".join(text.split()) for text in parts]
    if e.tag in _SCRIPTS and len(parts) > max(_SCRIPTS[e.tag]):
        low, high = (flat[i] if i and flat[i] not in tuple("_⏞⏟⎴⎵") else "" for i in _SCRIPTS[e.tag])
        return office.scripted(flat[0], low, high) + " " * (e.tag.startswith("mu") or flat[0] in tuple("∑∏∫"))
    if e.tag == "mfrac" and len(parts) == 2:
        return office.over(*flat) if (e.get("linethickness") or "1")[0] != "0" else " choose ".join(flat)
    if e.tag == "mroot" and len(parts) == 2:
        return office.root(*flat)
    row = [(e.text or "", False)]  # (words that stand there as they are, too: a page may be badly made)
    for x, text in zip(inside, parts):
        row += [(text, x.tag not in _SAID), (x.tail or "", False)]
    said = office.in_a_row((text, built) for text, built in row if text.strip() or built)
    return office.root(said, "") if e.tag == "msqrt" else said


def _tidy(formula: str) -> str:
    """A formula without the spaces that nobody types: inside brackets, and behind the sign of a number."""
    text = re.sub(r"(?<=[(\[{\n]) | (?=[)\]},;\n]|\.$)", "", re.sub("[ \t]+", " ", formula.strip()))
    return re.sub(r"(?:^|(?<=[(\[{,;/])|(?<=[=<>≤≥≈×÷⋅·,;] ))([-−–+±]) ", r"\1", text, flags=re.MULTILINE)


class _Web(HTMLParser):
    """The words of a web page as text: headings marked, tables in rows, lists in lines. `marks` names the places (ids)
    another page points to; each comes out as a mark of its own in the text."""

    LEFT_OUT = {"script", "style", "noscript", "template", "svg", "nav", "button", "select", "textarea", "iframe", "object"}
    LINES = {"p", "div", "section", "article", "main", "header", "footer", "aside", "blockquote", "dl", "dt", "dd", "figure",
             "figcaption", "address", "form", "fieldset", "details", "summary", "center", "caption", "hr"}
    MARKED = {"a": "lowerLetter", "A": "upperLetter", "i": "lowerRoman", "I": "upperRoman"}
    SET_OFF = {"sup": office.SET_OFF["superscript"], "sub": office.SET_OFF["subscript"]}
    EMPTY = {"br", "hr", "img", "input", "meta", "link", "source", "track", "wbr", "col", "area", "base", "embed", "param"}

    def __init__(self, marks: dict[str, str] | None = None, everything: bool = False):
        super().__init__(convert_charrefs=True)
        self.marks = marks or {}
        self.everything = everything   # menus too: for a page that turns out to be nothing else
        self.out: list[str] = []
        self.skipped: list[str] = []   # the element being left out, and those of its name inside it
        self.heading = self.pre = 0
        self.tables: list[dict] = []
        self.lists: list[tuple[str, int]] = []  # the lists it is in: how the last item of each is marked, and its number
        self.formula: list[ET.Element] = []  # the formula it is in, and what of it is open
        self.title = ""

    def text(self, html: str) -> str:
        self.feed(html)
        self.close()
        self._end_formula()
        while self.tables:
            self._end_table()
        # (An item that says its number itself has that one only: the page doesn't show the list's.)
        own = r"\(?\d{1,3}(?:\.\d{1,3})*[.)]\s|\d{1,3}(?:\.\d{1,3})+\s"
        text = re.sub(rf"[-\w]{{1,16}}\.?{ITEM}\s*(?={own})", "", "".join(self.out))
        text = re.sub(r" *\n *", "\n", re.sub(r" {2,}", " ", office.in_a_line(text.replace(ITEM, " "))))
        return re.sub(r"\n{3,}", "\n\n", text).strip("\n ").replace("\xa0", " ")

    def handle_starttag(self, tag: str, attrs: list) -> None:
        attrs = dict(attrs)
        if self.skipped:
            if tag == self.skipped[0]:
                self.skipped.append(tag)
            return
        for key in {attrs.get("id"), attrs.get("name")} & self.marks.keys() - {""}:
            self.out.append(self.marks[key])
        part = tag.rpartition(":")[2]  # ("m:math", in some books)
        if self.formula and (tag in self.LINES or re.fullmatch("h[1-6]|table|[uo]l|li|su[bp]", tag)):  # its end is missing
            self._end_formula()
        if part == "math" or self.formula:
            e = ET.Element(part, {key: value or "" for key, value in attrs.items()})
            for around in self.formula[-1:]:
                around.append(e)
            self.formula.append(e)
        elif tag not in self.EMPTY and ((tag in self.LEFT_OUT and not self.everything) or tag in ("script", "style")
                                        or "hidden" in attrs or attrs.get("aria-hidden") == "true"):
            self.skipped = [tag]
        elif re.fullmatch("h[1-6]", tag):
            self.heading = int(tag[1])
            self.out.append(f"\n\n{HEAD * self.heading} ")
        elif tag == "br":
            self.out.append(" " if self.heading else "\n")
        elif tag == "img" and (attrs.get("alt") or "").strip() and attrs.get("aria-hidden") != "true":
            self.out.append(f" [{' '.join(attrs['alt'].split())}] ")
        elif tag in ("ul", "ol"):
            start = int(attrs["start"]) if re.fullmatch(r"\d{1,4}", attrs.get("start") or "") else 1
            look = attrs.get("style") or ""
            style = re.search(r"list-style(?:-type)?:\s*(?:none|(lower|upper)-(alpha|latin|roman))", look)
            form = self.MARKED.get(attrs.get("type") or "", "decimal")
            if tag == "ul" or "reversed" in attrs or (style and not style[1]):
                form = ""  # a dash
            elif style:
                form = style[1] + ("Roman" if style[2] == "roman" else "Letter")
            self._new_line("" if self.lists else "\n\n")
            self.lists.append((form, start - 1))
        elif tag == "li":
            form, n = self.lists[-1] if self.lists else ("", 0)
            n = int(attrs["value"]) if re.fullmatch(r"\d{1,4}", attrs.get("value") or "") else n + 1
            self.lists[-1:] = [(form, n)] * bool(self.lists)
            self.out.append("" if self._last().endswith("\n") else "\n")
            self.out.append("\xa0\xa0" * (len(self.lists) - 1) + (office.counted(n, form) + "." if form else "-") + ITEM)
        elif tag == "pre":
            self.pre += 1
            self.out.append("\n\n")
        elif tag in ("sup", "sub"):
            self.out.append(self.SET_OFF[tag][0])
        elif tag == "table":
            # wide: how many columns the last cell takes; down: the last row that a cell of each column reaches to.
            self.tables.append({"rows": [], "outer": self.out, "wide": 1, "down": {}})
        elif tag == "tr" and self.tables:
            self._end_cell()
            self.tables[-1]["rows"].append([])
        elif tag in ("td", "th") and self.tables:
            self._end_cell()
            table = self.tables[-1]
            table["rows"] = table["rows"] or [[]]
            row, n = table["rows"][-1], len(table["rows"]) - 1
            while table["down"].get(len(row), -1) >= n and len(row) < MAX_COLUMNS:  # a cell of a row above goes on here
                row.append("")
            wide, high = (int(attrs[key]) if re.fullmatch(r"\d{1,4}", attrs.get(key) or "") else 1
                          for key in ("colspan", "rowspan"))
            table["wide"] = max(1, min(wide, MAX_COLUMNS - len(row)))
            table["down"].update(dict.fromkeys(range(len(row), len(row) + table["wide"]), n + high - 1))
            row.append("")
            self.out = []
        elif tag in self.LINES and not self.heading:
            self._new_line("\n\n" if tag in ("p", "blockquote", "figure", "hr", "dl") else "\n")

    def handle_endtag(self, tag: str) -> None:
        if self.skipped:
            if tag == self.skipped[0]:
                self.skipped.pop()
            return
        if self.formula:
            part = tag.rpartition(":")[2]
            at = next((i for i in range(len(self.formula) - 1, 0, -1) if self.formula[i].tag == part), 0)
            if at:
                del self.formula[at:]
            elif part == "math":
                self._end_formula()
        elif re.fullmatch("h[1-6]", tag):
            self.heading = 0
            self.out.append("\n\n")
        elif tag == "pre":
            self.pre = max(0, self.pre - 1)
            self.out.append("\n\n")
        elif tag in ("sup", "sub"):
            self.out.append(self.SET_OFF[tag][1])
        elif tag in ("ul", "ol"):
            self.lists = self.lists[:-1]
            self.out.append("\n" if self.lists else "\n\n")
        elif tag == "table" and self.tables:
            self._end_table()
        elif tag in ("td", "th", "tr") and self.tables:
            self._end_cell()
        elif tag in self.LINES and not self.heading:
            self._new_line("\n\n" if tag in ("p", "blockquote", "figure", "dl") else "\n")

    def _end_formula(self) -> None:
        for e in self.formula[:1]:
            text = _tidy(_formula(e)) or e.get("alttext", "")
            alone = e.get("display") == "block" and not self.heading
            self._new_line("\n\n" * alone)
            self.out += [text if alone else re.sub(r"\n(?!=)", "; ", text).replace("\n", " "), "\n\n" * alone]
        self.formula = []

    def _last(self) -> str:
        """The last thing it has put out, but for spaces and the marks of places."""
        return next((text for text in reversed(self.out) if text.strip(" ") and text[0] != "\x03"), "\n")

    def _new_line(self, ends: str) -> None:
        """What comes next begins on a line of its own, unless it is the beginning of a list's item: that stands beside
        the item's number."""
        if not self._last().endswith(ITEM):
            self.out.append(ends)

    def _end_cell(self) -> None:
        table = self.tables[-1]
        if self.out is not table["outer"]:
            table["rows"][-1][-1] = "".join(self.out).strip()
            table["rows"][-1] += [""] * (table["wide"] - 1)
            self.out = table["outer"]

    def _end_table(self) -> None:
        self._end_cell()
        table = self.tables.pop()
        rows = [row for row in table["rows"] if any(row)]
        if (max((sum(map(bool, row)) for row in rows), default=0) < 2
                or any(len(cell) > 600 or HEAD in cell or "\n|---|" in cell for row in rows for cell in row)):
            blocks = [cell for row in rows for cell in row if cell]  # a table used to lay out a page
        else:
            blocks = office.table_blocks(rows)
        self.out += [f"\n\n{block}" for block in blocks] + ["\n\n"]

    def handle_data(self, data: str) -> None:
        if self.lasttag == "title" and not self.title:
            self.title = " ".join(plain(data).split())
        elif self.formula:
            e = self.formula[-1]
            if len(e):
                e[-1].tail = (e[-1].tail or "") + data
            else:
                e.text = (e.text or "") + data
        elif not self.skipped:
            data = plain(data)  # (no hard spaces are left in it: they stand in for those of laid-out text, until the end)
            self.out.append(data.replace(" ", "\xa0") if self.pre else re.sub(r"\s+", " ", data))


_CHARSET_RE = re.compile(rb"(?:charset|encoding)\s*=\s*[\"']?\s*([\w-]+)", re.IGNORECASE)


def _html(data: bytes) -> tuple[str, bool]:
    """A web page's source in the encoding it names, if it names one that fits."""
    named = _CHARSET_RE.search(data[:4096])
    if named and not data.startswith((b"\xff\xfe", b"\xfe\xff", b"\xef\xbb\xbf")):
        coding = named[1].decode("ascii").lower()
        try:
            return data.decode({"iso-8859-1": "cp1252", "latin1": "cp1252", "ascii": "utf-8"}.get(coding, coding)), False
        except (LookupError, ValueError):
            pass
    return decode(data)


def _web_page(path: Path, form: str) -> tuple[list[str], dict]:
    source, guessed = _html(path.read_bytes())
    text = _Web().text(source) or _Web(everything=True).text(source)
    return cut(text), {"guessed": guessed}


_PLACE_RE = re.compile("\x03(\\d+)\x04")


def _epub(path: Path, form: str) -> tuple[list[str], dict]:
    with office.Zipped(path) as z:
        return _book(z)


def _book(z: office.Zipped) -> tuple[list[str], dict]:
    """An EPUB book in its reading order, with the outline from its own table of contents."""
    if "META-INF/rights.xml" in z.names or "META-INF/sinf.xml" in z.names or (
            "META-INF/encryption.xml" in z.names and re.search(rb"\.x?html?[\"']", z.read("META-INF/encryption.xml"))):
        raise Unreadable("protected", "This book is copy-protected, so the app can't read it.")
    opf = next(e.get("full-path") for e in z.xml("META-INF/container.xml").iter("rootfile"))
    root, base = z.xml(opf), posixpath.dirname(opf)

    def inside(folder: str, link: str) -> tuple[str, str]:
        """(the part a link leads to, the place in it)."""
        file, _, place = link.partition("#")
        return posixpath.normpath(posixpath.join(folder, unquote(file))), unquote(place)

    items = {e.get("id"): e for e in root.iter("item")}
    names = {key: inside(base, e.get("href", ""))[0] for key, e in items.items()}
    spine = [names[e.get("idref")] for e in root.iter("itemref") if names.get(e.get("idref")) in z.names]
    if not spine:
        raise Unreadable("damaged", DAMAGED)

    # Its table of contents: (title, level, part, place in it).
    listed: list[tuple[str, int, str, str]] = []
    nav = next((names[k] for k, e in items.items() if "nav" in (e.get("properties") or "").split()), None)
    ncx = next((names[k] for k, e in items.items() if (e.get("media-type") or "").endswith("dtbncx+xml")), None)
    if nav in z.names:
        listed = [(t, l, *inside(posixpath.dirname(nav), link)) for t, l, link in _nav(_html(z.read(nav))[0])]
    elif ncx in z.names:
        def points(e, level: int) -> None:
            for point in e.findall("navPoint"):
                title, link = " ".join("".join(point.find("navLabel").itertext()).split()), point.find("content")
                if title and link is not None:
                    listed.append((title, level, *inside(posixpath.dirname(ncx), link.get("src", ""))))
                points(point, level + 1)
        points(z.xml(ncx).find("navMap"), 1)

    chapters = []
    for name in dict.fromkeys(spine):
        if name == nav:
            continue
        places: dict[str, str] = {}
        for i, (_, _, part, place) in enumerate(listed):
            if part == name:
                places[place] = places.get(place, "") + f"\x03{i}\x04"
        text = _Web(places, everything=True).text(_html(z.read(name))[0])
        # An entry for the chapter as a whole, or for a place that isn't there, means where the chapter starts.
        chapters.append("".join(mark for mark in places.values() if mark not in text) + text)
    book = chapters[0] if chapters else ""
    for before, chapter in zip(chapters, chapters[1:]):
        book += ("\n\n" if len(before) < PAGE_CHARS // 6 else "\f") + chapter  # not a page each for title, dedication...
    pages, where = cut(book), {}
    for n, page in enumerate(pages, start=1):
        where.update({int(m[1]): n for m in _PLACE_RE.finditer(page)})
        pages[n - 1] = _PLACE_RE.sub("", page)
    outline = [{"t": t[:200], "p": where[i], "l": level} for i, (t, level, _, _) in enumerate(listed) if i in where]
    title = " ".join((next((e.text for e in root.iter("title") if e.text), "") or "").split())
    return pages, {"title": title[:80], **({"outline": outline, "outline_from": "bookmarks"} if len(outline) > 1 else {})}


def _nav(source: str) -> list[tuple[str, int, str]]:
    """The entries of an EPUB's contents page: (title, level, link). Of its lists, only the table of contents."""
    out: list[tuple[str, int, str]] = []

    class Nav(HTMLParser):
        inside = depth = 0
        link = words = None

        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if tag == "nav":
                self.inside = attrs.get("epub:type", "toc") == "toc"
            elif tag == "ol":
                self.depth += 1
            elif tag == "a" and self.inside:
                self.link, self.words = attrs.get("href") or "", []

        def handle_endtag(self, tag):
            if tag == "ol":
                self.depth -= 1
            elif tag == "nav":
                self.inside = False
            elif tag == "a" and self.link is not None:
                if title := " ".join("".join(self.words).split()):
                    out.append((title, max(self.depth, 1), self.link))
                self.link = None

        def handle_data(self, data):
            if self.link is not None:
                self.words.append(data)
    Nav(convert_charrefs=True).feed(source)
    return out
