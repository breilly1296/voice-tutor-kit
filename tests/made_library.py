"""Made-up study materials for the tests of the Materials page and the reader: a textbook with chapters, printed page numbers
and tables, a scan, a file whose letters come out wrong, and a dozen files of other kinds to fill a list.

    from made_library import fill, textbook
    fill(subject_id)                     # twelve files in the subject's library, as if added over the last weeks
"""

import io
import random
import textwrap
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pypdf
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject, NumberObject

from pdf_maker import lines, make_pdf, table


CHAPTERS = [
    ("The bookkeeping cycle", ["What a transaction is", "Debits and credits", "The journal and the ledger"]),
    ("Adjusting entries", ["Accrued expenses", "Prepaid expenses", "Unearned revenue"]),
    ("Receivables", ["Bad debts", "The allowance method", "Aging the receivables"]),
    ("Inventory", ["What belongs in it", "First in, first out", "Lower of cost and market"]),
    ("Long-lived assets", ["What they cost", "Depreciation", "Selling an asset before the end of its useful life"]),
    ("Leases", ["A right to use", "The lease liability", "Short leases"]),
]
SAID = [
    "An accrued expense is one that has been used up but not yet paid for. Wages earned in the last days of the month are the "
    "usual example: the work is done, the cost belongs to this month, and the cash leaves the bank in the next one.",
    "The entry has two sides, as every entry has. An expense goes up with a debit, and a liability goes up with a credit. "
    "Nothing happens to cash until the day it is paid.",
    "Harbour Supplies closes its books every month. At the end of March its clerks have earned $4,200 that will be paid on "
    "the 5th of April. Without an entry the income of March would be too high, and that of April too low by the same amount.",
    "A reader who is unsure can ask one question of any adjustment: which month had the benefit? The cost belongs to that "
    "month, whenever the bill arrives and whenever it is paid.",
    "Depreciation spreads the cost of an asset over the years in which it is used. It is not a way of saving money to buy the "
    "next one, and it doesn't say what the asset would sell for today.",
    "The allowance for doubtful accounts is an estimate, so it will be wrong. What matters is that it is wrong by little, and "
    "in both directions, year after year.",
]
BALANCE = [["Account", "Debit", "Credit"],
           ["Cash", "18,400", ""], ["Accounts receivable", "12,650", ""], ["Allowance for doubtful accounts", "", "1,265"],
           ["Equipment", "48,000", ""], ["Accumulated depreciation", "", "9,600"], ["Accounts payable", "", "7,310"],
           ["Wages payable", "", "4,200"], ["Common stock", "", "40,000"], ["Retained earnings", "", "16,675"],
           ["Total", "79,050", "79,050"]]


def textbook() -> bytes:
    """Harbour Accounting: two pages before page 1, six chapters of six pages, each with bookmarks for its sections; the third
    page of each chapter has a table."""
    pages, marks = [lines(["Harbour Accounting", "Second edition"], top=500), []], []
    say = random.Random(7)
    for c, (chapter, sections) in enumerate(CHAPTERS, start=1):
        for n in range(6):
            rows, section = [f"Chapter {c}  {chapter}"], n // 2
            if n % 2 == 0:
                title = f"{c}.{section + 1} {sections[section]}"
                marks.append((title, len(pages), f"Chapter {c}  {chapter}" if n == 0 else None))
                rows += ["", title]
            for said in say.sample(SAID, 2 if n == 2 else 4):
                rows += ["", *textwrap.wrap(said, 92)]
            page = lines(rows, top=740, step=15)
            if n == 2:
                page += table([["Harbour Supplies, trial balance at 31 March"]], [72], top=440)
                page += table(BALANCE, [72, 330, 430], top=416)
            pages.append(page + [(300, 40, str(len(pages) - 1))])
    pages[1] = lines(["Contents", "", *[f"{title} {'.' * 40} {place - 1}" for title, place, _ in marks]])
    book = pypdf.PdfWriter(clone_from=io.BytesIO(make_pdf(pages)))
    above = None
    for title, place, chapter in marks:
        if chapter:
            above = book.add_outline_item(chapter, place)
        book.add_outline_item(title, place, parent=above)
    book.set_page_label(0, 1, style="/r", start=1)
    book.set_page_label(2, len(pages) - 1, style="/D", start=1)
    return _bytes(book)


def scan(count: int, text_pages: int = 0) -> bytes:
    """Pages that are pictures, as a scanner makes them, after a few of ordinary text."""
    said = lines([row for part in SAID for row in [*textwrap.wrap(part, 92), ""]])
    book = pypdf.PdfWriter(clone_from=io.BytesIO(make_pdf([said] * text_pages + [[]] * count)))
    for i, page in enumerate(book.pages[text_pages:]):
        picture = DecodedStreamObject()
        picture.set_data(_writing(i))
        for key, name in {"/Type": "/XObject", "/Subtype": "/Image", "/ColorSpace": "/DeviceGray"}.items():
            picture[NameObject(key)] = NameObject(name)
        for key, number in {"/Width": 306, "/Height": 396, "/BitsPerComponent": 8}.items():
            picture[NameObject(key)] = NumberObject(number)
        shown = DecodedStreamObject()
        shown.set_data(b"q 612 0 0 792 0 0 cm /Im1 Do Q")
        pictures = DictionaryObject({NameObject("/Im1"): book._add_object(picture)})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/XObject"): pictures})
        page[NameObject("/Contents")] = book._add_object(shown)
    return _bytes(book)


def _writing(seed: int) -> bytes:
    """A grey picture of 306 by 396 that looks like a page of print from afar: words of ink on paper."""
    say, rows = random.Random(seed), []
    for y in range(396):
        row = bytearray([238]) * 306
        if 40 < y < 350 and y % 9 < 4 and (y // 9) % 6:
            line = random.Random(1000 * seed + y // 9)
            x = 40
            while x < (266 if (y // 9) % 6 != 5 else 150):
                word = line.randint(6, 24)
                for i in range(x, min(x + word, 266)):
                    row[i] = 70 + say.randint(0, 40)
                x += word + 5
        rows.append(bytes(row))
    return b"".join(rows)


def wrong_letters() -> bytes:
    """A PDF whose font says nothing of what its letters are: they come out three places on in the alphabet."""
    rows = [row for part in SAID for row in textwrap.wrap(part, 80)]
    return make_pdf([lines(["".join(chr((ord(c) - 29) % 95 + 32) if c.isalpha() else " " for c in row) for row in rows])] * 3)


def locked(password: str) -> bytes:
    """A PDF that needs a password to be read."""
    book = pypdf.PdfWriter(clone_from=io.BytesIO(make_pdf([lines(["The petty cash book is kept by one person.", SAID[1]])])))
    book.encrypt(password, algorithm="RC4-128")
    return _bytes(book)


def docx(*paragraphs: tuple[str, str]) -> bytes:
    """A Word file of (style, words): "" for ordinary text, "heading 1" and so on for the rest."""
    names = "http://schemas.openxmlformats.org"
    w = f'xmlns:w="{names}/wordprocessingml/2006/main"'

    def refers(to: str, kind: str) -> str:
        return (f'<Relationships xmlns="{names}/package/2006/relationships">'
                f'<Relationship Id="r1" Type="{names}/officeDocument/2006/relationships/{kind}" Target="{to}"/></Relationships>')
    said = "".join(f'<w:p><w:pPr><w:pStyle w:val="{style.replace(" ", "")}"/></w:pPr><w:r><w:t>{words}</w:t></w:r></w:p>'
                   for style, words in paragraphs)
    styles = "".join(f'<w:style w:styleId="heading{n}"><w:name w:val="heading {n}"/></w:style>' for n in (1, 2))
    return _zipped({
        "[Content_Types].xml": "<Types/>",
        "_rels/.rels": refers("word/document.xml", "officeDocument"),
        "word/_rels/document.xml.rels": refers("styles.xml", "styles"),
        "word/document.xml": f"<w:document {w}><w:body>{said}</w:body></w:document>",
        "word/styles.xml": f"<w:styles {w}>{styles}</w:styles>"})


def epub(title: str, chapters: list[tuple[str, list[str]]]) -> bytes:
    page = "<html><body><h1>{}</h1>{}</body></html>".format
    items = "".join(f'<item id="c{i}" href="c{i}.xhtml"/>' for i in range(len(chapters)))
    spine = "".join(f'<itemref idref="c{i}"/>' for i in range(len(chapters)))
    return _zipped({
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": '<container><rootfiles><rootfile full-path="book.opf"/></rootfiles></container>',
        "book.opf": f'<package xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>{title}</dc:title></metadata>'
                    f"<manifest>{items}</manifest><spine>{spine}</spine></package>",
        **{f"c{i}.xhtml": page(name, "".join(f"<p>{part}</p>" for part in said)) for i, (name, said) in enumerate(chapters)}})


def _zipped(parts: dict[str, str]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return out.getvalue()


def _bytes(book: pypdf.PdfWriter) -> bytes:
    out = io.BytesIO()
    book.write(out)
    return out.getvalue()


NOTES = """# Accruals

An accrual records a cost **before it is paid**. The entry is the same each month:

- debit the expense
- credit the liability

## Reversing entries

1. On the first day of the next month the entry is turned round.
2. The payment is then booked as if nothing had been accrued.

| Day | Entry | Amount |
|---|---|---|
| 31 March | Wages expense to wages payable | 4,200 |
| 1 April | Wages payable to wages expense | 4,200 |
| 5 April | Wages expense to cash | 6,900 |
"""
WEEK_1 = (NOTES + "\n" + "\n\n".join(SAID)).encode()


def fill(subject_id: str) -> None:
    """Twelve files, with the one that every made-up subject has: added over the last weeks, some with their part known."""
    drills = "\n\n".join(f"{n}. Northwind Repairs bills a customer ${100 * n} for work done on account. Make the entry."
                         for n in range(1, 90))
    marks = "\n".join(",".join(cell.replace(",", "") for cell in row) for row in BALANCE)
    case = [("heading 1", "Northwind Repairs"), ("", SAID[2]), ("heading 2", "What is asked"), ("", SAID[3])]
    two = "Why the books have two sides"
    page = f"<html><head><title>{two}</title></head><body><h1>{two}</h1><p>{SAID[1]}</p></body></html>"
    choices = ["", "A. Debit wages expense, credit wages payable", "B. Debit wages payable, credit cash", "C. Debit cash",
               "D. No entry"]
    questions = make_pdf([lines(textwrap.wrap(f"Question {n}. {SAID[n % 6]} What is the entry?", 90) + choices)
                          for n in range(1, 25)])
    shelf = [
        (31, "Harbour Accounting, second edition.pdf", textbook(), {"role": "textbook", "title": "Harbour Accounting"}),
        (29, "Practice questions.pdf", questions, {"role": "questions+answers"}),
        (24, "Library copy.pdf", scan(6, 1), {}),
        (21, "Week 1 notes.md", WEEK_1, {"role": "notes"}),
        (14, "Week 2 notes.md", NOTES.replace("Accruals", "Prepaid costs").encode(), {"role": "notes"}),
        (12, "Northwind Repairs, a case.docx", docx(*case), {"role": "other"}),
        (9, "Handout from an old computer.pdf", wrong_letters(), {}),
        (7, "Trial balance.csv", marks.encode(), {}),
        (3, "Ledger drills.txt", drills.encode(), {"role": "questions"}),
        (1, f"{two}.html", page.encode(), {}),
        (0, "Exam guide.pdf", make_pdf([lines(textwrap.wrap(" ".join(SAID), 90)), []] * 4), {}),
    ]
    for days, name, data, said in shelf:
        put(subject_id, name, data, days, **said)


def put(subject_id: str, name: str, data: bytes, days: int = 0, **said) -> dict:
    """A file in a subject's library, added so many days ago. said: what the learner has said of it (title, role, position)."""
    from tutor import ingest, store

    path = store.uploads_dir(subject_id) / f".made-{len(name)}{Path(name).suffix}"
    path.write_bytes(data)
    record, _ = ingest._read_here(subject_id, path, name)
    record["added"] = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
    made = ingest.add(subject_id, record, path)
    return ingest.describe(subject_id, made["id"], said) if said else made
