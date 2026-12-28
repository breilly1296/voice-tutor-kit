"""Offline checks for study materials (no API calls): search finds plurals and singulars; a record says what is where
in a file and what couldn't be read; adding a file again replaces it, and the old one goes to the bin; everything added
with an earlier version of the app keeps working, and that version could still read what this one writes.

    .venv\\Scripts\\python tests\\materials_test.py
"""

import io
import json
import os
import sys
import tempfile
from pathlib import Path

import openpyxl
import pypdf

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
os.environ["TUTOR_DATA_DIR"] = str(tmp / "data")
os.environ["ANTHROPIC_API_KEY"] = "test-key-not-used"
os.environ["ELEVENLABS_API_KEY"] = " "
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from made_library import docx  # noqa: E402
from pdf_maker import lines, make_pdf  # noqa: E402
from tutor import bin, ingest, kinds, pdf, store  # noqa: E402
from tutor.ingest import ingest_file, read_tracker  # noqa: E402
from tutor.materials import (MAX_MARKS, build_record, find_words, looks_garbled, page_label, printed_numbers, rebuild,  # noqa: E402
                             short_name, upgrade)
from tutor.search import MaterialIndex  # noqa: E402
from tutor.session import subject_index  # noqa: E402
from tutor.text import plain  # noqa: E402

# --- Search: a word finds its plural and its singular, and nothing that merely looks alike ----------------
PAGES = [
    "Lessee accounting\n\nA lessee records a right-of-use asset and a lease liability at commencement.",
    "Operating leases\n\nPayments on operating leases are expensed on a straight-line basis. Taxes are left out.",
    "Deferred tax\n\nA deferred tax liability arises from taxable temporary differences. Liabilities are "
    "measured at enacted rates.",
    "Getting there\n\nThe bus fares rise with distance: far from the depot, fares are higher.",
    "Inventory\n\nInventories are measured at the lower of cost and net realizable value. Losses are "
    "recognised at once.",
    "Contingencies\n\nA loss is accrued when it is probable and can be estimated. F2 covers this.",
]
index = MaterialIndex([build_record("book", "book.pdf", PAGES)])


def pages(query):
    return sorted(hit["page"] for hit in index.search(query, limit=10))


assert pages("lease") == [1, 2] and pages("leases") == [1, 2], (pages("lease"), pages("leases"))
assert pages("liability") == [1, 3] and pages("liabilities") == [1, 3], pages("liabilities")
assert pages("tax") == [2, 3] and pages("taxes") == [2, 3], (pages("tax"), pages("taxes"))
assert pages("inventory") == [5] and pages("inventories") == [5]
assert pages("loss") == [5, 6] and pages("losses") == [5, 6]
assert pages("fare") == [4] and pages("far") == [4]
assert pages("basis") == [2] and pages("base") == [] and pages("f2") == [6] and pages("amortisation") == []
print("ok  a search finds the plural and the singular, and nothing that merely looks alike")

# --- What is where in a file -----------------------------------------------------------------------------------------
FILL = "The bookkeeper copies the day's entries into the ledger and rules off the page. " * 6


def outline(record):
    return [(e["l"], e["t"], e["p"]) for e in record["outline"]]


def book(pages: list[list[str]]) -> bytes:
    return make_pdf([lines(page) for page in pages])


# Bookmarks and page labels, where the PDF has them.
w = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(book(
    [[f"Page {n} of the guide", "", "It says that debits come first."] for n in range(8)]))))
part = w.add_outline_item(title="Accruals", page_number=2)
w.add_outline_item(title="Wages", page_number=3, parent=part)
w.add_outline_item(title="Prepayments", page_number=5)
w.set_page_label(0, 1, style="/r")
w.set_page_label(2, 7, style="/D")
guide = tmp / "Guide.pdf"
w.write(guide)
got = kinds.gather(kinds.read(guide, "Guide.pdf"))
record = build_record("guide", "Guide.pdf", got["pages"], **{k: v for k, v in got.items() if k != "pages"})
assert outline(record) == [(1, "Accruals", 3), (2, "Wages", 4), (1, "Prepayments", 6)] and record["outline_from"] == "bookmarks", record["outline"]
assert record["printed"] == ["i", "ii", "1", "2", "3", "4", "5", "6"], record["printed"]
assert record["sections"] == [{"label": "Accruals", "start": 3, "end": 5}, {"label": "Wages", "start": 4, "end": 5},
                              {"label": "Prepayments", "start": 6, "end": 8}], record["sections"]
for n in range(100):  # one for each paragraph, as some programs make them, is no list of what is where
    w.add_outline_item(title=f"The clerk signs slip {n} and files it.", page_number=n % 8)
w.write(tmp / "Tagged.pdf")
assert not (got := kinds.gather(kinds.read(tmp / "Tagged.pdf", "Tagged.pdf"))).get("outline"), got["outline"]
# Its contents page, whose numbers are the printed ones: two pages behind the file's own.
chapters = {1: "The ledger", 3: "Accruals", 5: "Prepayments", 7: "Stock", 9: "Closing"}
listed = "Contents\n" + "\n".join(f"{t} ........ {n}" for n, t in chapters.items())
body, at = [], ""
for n in range(1, 11):
    at = chapters.get(n, at)
    body.append(f"{at if n not in chapters else ''}\n{chapters.get(n, '')}\n{FILL}\n{n}")
record = build_record("b", "Book.pdf", ["Bookkeeping Basics\nThayer Co.", listed, *body], kind="pdf")
assert outline(record) == [(1, t, n + 2) for n, t in chapters.items()] and record["outline_from"] == "contents", record["outline"]
assert record["printed"][:4] == ["", "", "1", "2"] and "Accruals ........ 3" in record["contents"], record["printed"]
# At the foot of a left page the chapter's own number may come behind the page's, and on a right one a long title before it.
long = "2.1 • Say who asks for the books to be kept, what each of them wants to know, and which of the four statements tells it to them"
feet = [f"{FILL}\n{n} 2 • The people who ask\nFree at the library" if n % 2 == 0 else f"{FILL}\n{long} {n}" for n in range(1, 13)]
assert printed_numbers(["Thayer Co.", "Preface", *feet]) == ["", "", *map(str, range(1, 13))]
typed = [f"{page}\n\nTyped on this page:\n- 5,200 in all" for page in feet]  # (by somebody who filled the pages in)
assert printed_numbers(["Thayer Co.", "Preface", *typed]) == ["", "", *map(str, range(1, 13))], printed_numbers(["Thayer Co.", "Preface", *typed])
bound = [f"{FILL}\n{n} / 40 Thayer Co., the reference" for n in range(1, 41)]
assert printed_numbers([FILL] * 41 + bound) is None, "only the last of the files bound into this one numbers its pages"
assert printed_numbers([FILL] * 39 + bound)[38:41] == ["", "1", "2"]
# Or a book counts the pages of each chapter anew. The first one of a chapter doesn't show its number, nor does a picture.
numbers = [f"F{chapter}–{n}" for chapter in (1, 2, 3) for n in range(1, 8)]
feet = [FILL if number[-1] in "14" else f"{FILL}\nCash and leases {number}" for number in numbers]
assert printed_numbers(["Thayer Co.", *feet]) == ["", *numbers], printed_numbers(["Thayer Co.", *feet])
for line in ("E2-{} Rent paid early", "What it costs is in Table 3-{}", "Written in 2019-20"):
    assert printed_numbers([f"{line.format(n)}\n{FILL}" for n in range(1, 13)]) is None, line
# A chapter in a file of its own: its contents say "p. 2", under lines that end in numbers and are no entries.
parts = {2: "What you will learn", 3: "4.1 Gross and net pay", 5: "4.2 What is held back", 7: "4.3 The employer's share",
         9: "4.4 Holidays", 10: "4.5 Paying it out", 11: "Key points", 12: "Check yourself", 13: "Answers"}
front = ["Chapter 4 · Wages · Contents", "Page 1 of 14", "Part II · People", "Chapter 4", "Wages",
         "Why a payslip says less than the contract,", "and what the owner pays on top.", "In this chapter",
         *(f"{t} p. {n}" for n, t in parts.items())]
body = [f"Chapter 4 · Wages\nPage {n} of 14\n{parts.get(n, '')}\n{FILL}" for n in range(2, 15)]
record = build_record("w", "Ch04 - Wages.pdf", ["\n".join(front), *body], kind="pdf")
assert outline(record) == [(1, t, n) for n, t in parts.items()] and record["outline_from"] == "contents", record["outline"]
# A long book's, in two columns of which the second comes out first: titles that go on on the next line, digits printed
# apart ("Dividends 11 4" is page 114), chapters inside their units.
named = {61: (2, "7 Loans"), 74: (2, "8 Leases and what a business owes on them"), 88: (1, "Unit 3 THE OWNERS OF A BUSINESS"),
         89: (2, "9 Shares"), 114: (2, "10 Dividends"), 120: (1, "Index"), 2: (1, "Unit 1 THE BOOKS"),
         3: (2, "1 The ledger, the journal and the slips"), 14: (2, "2 Cash"), 27: (1, "Unit 2 BUYING AND SELLING"),
         28: (2, "3 Stock"), 39: (2, "4 Sales, returns and the tax on them"), 52: (2, "5 Customers"), 57: (2, "6 Suppliers")}
broken = {"7 Loans 61": "7 Loans 61", "8 Leases and what a business owes on them 74": "8 Leases and what a business owes on \nthem 74",
          "Unit 3 THE OWNERS OF A BUSINESS 88": "Unit 3 THE OWNERS OF A\nBUSINESS 88", "10 Dividends 114": "10 Dividends 11 4",
          "1 The ledger, the journal and the slips 3": "1 The ledger, the journal and the \nslips 3"}
listed = "Brief Contents\n" + "\n".join(broken.get(line, line) for line in (f"{t} {n}" for n, (_, t) in named.items()))
body = [f"{named[n][1] if n in named else ''}\n{FILL}" for n in range(2, 122)]
record = build_record("l", "Long book.pdf", ["Bookkeeping Basics\nThayer Co.", listed, *body], kind="pdf")
assert outline(record) == [(level, t, n + 1) for n, (level, t) in sorted(named.items())], record["outline"]
assert record["labels"][30] == "3 Stock" and record["labels"][116] == "10 Dividends", (record["labels"][30], record["labels"][116])
# A long contents page, most of whose sections begin somewhere down a page, not at its head.
long = [(f"Chapter {c} — Year {c} of the business", 1, 10 * c - 9) for c in range(1, 41)]
long = [e for c, first in enumerate(long, start=1) for e in (first, *((f"{c}.{s} Question {s} of year {c}", 2, 10 * c - 9 + s) for s in range(1, 9)))]
body = [f"Bookkeeping Basics\n{FILL}\n" + "\n".join(t for t, _, at in long if at == n and t[0] != "C") + f"\n{FILL}" for n in range(1, 401)]
for t, _, at in long[::9]:
    body[at - 1] = f"{t}\n{FILL}"
listed = ["\n".join(["Contents", *(f"{t} {at}" for t, _, at in long[i:i + 40])]) for i in range(0, len(long), 40)]
record = build_record("y", "Forty years.pdf", ["Forty years", *listed, *body], kind="pdf")
assert outline(record) == [(level, t, at + 1 + len(listed)) for t, level, at in long] and record["outline_from"] == "contents", record["outline"][:5]
# What has no number of its own: chapters over sections that have one, or what the parts are made of.
for shape in ({2: (1, "Cash"), 3: (2, "1.1 The till"), 5: (2, "1.2 The bank"), 7: (1, "Credit"), 8: (2, "2.1 Cards"), 9: (2, "2.2 Loans")},
              {2: (1, "To the reader"), 3: (1, "Section 1"), 4: (2, "The till"), 6: (2, "The bank"), 8: (1, "Section 2"), 9: (2, "Cards")}):
    record = build_record("p", "Primer.pdf", ["Contents\n" + "\n".join(f"{t} {n}" for n, (_, t) in shape.items()),
                                              *(f"{shape.get(n, ('', ''))[1]}\n{FILL}" for n in range(2, 11))], kind="pdf")
    assert outline(record) == [(level, t, n) for n, (level, t) in shape.items()], record["outline"]
# A file put together from several: each part's name on a line of its own, and under it where the things in it begin. Its
# "Questions" and "Guide" aren't printed on their pages, and "P&L" there is "PandL" here.
modules = {2: ("U4-M1 Cash", {2: "Guide", 5: "Summary sheet", 7: "Questions with answers (20)"}),
           13: ("U4-M2 PandL and what is left of it once the owner of the shop has been paid",
                {13: "Guide", 16: "Summary sheet", 18: "Questions with answers (31)", 25: "Exercises (2)"}),
           28: ("U4-M3 Stock", {28: "Guide", 31: "Questions with answers (8)"})}
names = {2: "Shop U4 / M1 — Cash", 13: "Shop U4 / M2 — P&L and What Is Left of It Once the Owner of the Shop", 28: "Shop U4 / M3 — Stock"}
listed = ["Bookkeeping, unit 4", "Everything for each module, in one file.", "CONTENTS"]
for title, things in modules.values():
    listed += [title, " · ".join(f"{t} {'pp.' if t == 'Exercises (2)' else 'p.'}{n}" for n, t in things.items())]
body = [f"{names.get(n, f'Q-{n:05} · A question about the shop')}\n{FILL}{FILL}" for n in range(2, 36)]
for wrapped in (False, True):
    front = "\n".join(listed).replace(" once the owner", "\nonce the owner" if wrapped else " once the owner")
    record = build_record("u", "U4 all.pdf", [front, *body], kind="pdf")
    assert record["outline_from"] == "contents" and outline(record) == [
        e for n, (title, things) in modules.items() for e in ((1, title, n), *((2, t, at) for at, t in things.items()))], record["outline"]
# Text that points to pages isn't a page of contents.
said = "\n".join(["Contents of the box", *(f"See the ledger, p. {n}, and the journal, p. {n + 3}, for\nwhat was paid in May" for n in range(3, 24, 4))])
record = build_record("u", "Notes.pdf", [said, *(f"it went on, day {n}\n{FILL}{FILL}" for n in range(30))], kind="pdf")
assert record["outline"] == [], record["outline"]
# Sections with numbers, and no page of contents: each goes on from the one before. A list of three such lines, a sum, a
# paragraph that begins with a number, and what a later page says of an earlier section aren't headings.
sections = {1: ["4 Wages", "4.1 What Is Paid"], 2: ["4.1.1 By the Hour", "4.1.2 By the Piece"], 4: ["4.2 What Is Held Back"],
            6: ["4.2.1 Tax"], 8: ["4.2.2 The Employee’s Share of What the Insurance of the Shop Costs"], 11: ["4.3 Holidays"]}
between = {3: "4.1.1 By the Hour is paid by most shops, and by all the mills.", 5: "2.5 Litres\n3.5 Metres\n7.25 Dollars an hour",
           7: "4.1.2 By the Piece", 9: "12.50 Paid to the boy who sweeps", 10: "4.2.2 and 4.2.1 are for the owner,"}
def chapter(broken: str, end: str) -> list[str]:
    """Its pages. broken: how a line that is too long for the page ends; end: how one does that ends there."""
    text = f"{FILL[:79]}{broken}\n{FILL[:79]}{broken}\n{FILL[:40].strip()}{end}\n"
    said = {t: t.replace("What the Insurance", f"What the{broken}\nInsurance") + f"{end}\n{text}" for ts in sections.values() for t in ts}
    return [f"Wages · Page {n}{end}\n{text}" + "".join(map(said.get, sections.get(n, ())))
            + (f"{between[n]}{end}\n{text}" if n in between else "") + text for n in range(1, 13)]
wanted = [(t.count(".", 0, t.index(" ")) or 1, t, n) for n, ts in sections.items() for t in ts if "." in t[:4]]
for broken in ("", " "):
    record = build_record("w", "Wages.pdf", chapter(broken, ""), kind="pdf")
    assert outline(record) == wanted and record["outline_from"] == "headings", (broken, record["outline"])
# Where a line keeps its space when the page's width broke it, the title ends with the first line that has none.
own = "4.2 What Is Held Back Each Month, and Why It Is More Than It Was"
pages = [p.replace("4.2 What Is Held Back", f"{own}\nSome Examples of This") for p in chapter(" ", "")]
record = build_record("w", "Wages.pdf", pages, kind="pdf")
assert (1, own, 4) in outline(record), record["outline"]
# Chapter headings; the titles of slides; the lines that head the pages. Never first lines of body text.
record = build_record("n", "Novel.pdf", [f"CHAPTER {'I' * (n // 3 + 1)}\n{FILL}" if n % 3 == 0 else FILL for n in range(9)], kind="pdf")
assert outline(record) == [(1, "CHAPTER I", 1), (1, "CHAPTER II", 4), (1, "CHAPTER III", 7)], record["outline"]
assert record["outline_from"] == "headings"
record = build_record("n", "Novel.pdf", [f"Chapter {n + 1}: The town and\nIts Harbour\n{FILL}" for n in range(3)], kind="pdf")
assert outline(record)[0] == (1, "Chapter 1: The town and Its Harbour", 1), record["outline"]
slides = ["Debits", "Credits", "The trial balance", "Errors"]
record = build_record("s", "Slides.pdf", [f"{t}\nOne point\nAnother point" for t in slides], kind="pdf")
assert [t for _, t, _ in outline(record)] == slides, record["outline"]
record = build_record("h", "Reader.pdf", [f"{'Cash and bank' if n < 5 else 'Payroll'}\n{FILL}" for n in range(10)], kind="pdf")
assert outline(record) == [(1, "Cash and bank", 1), (1, "Payroll", 6)] and record["outline_from"] == "headers", record["outline"]
# Full pages of questions, each with its number on top, aren't slides; and a line about "Section 51" or the "U.S." is no heading.
record = build_record("q", "Questions.pdf", [f"Q{n:03} · Paid In\n{FILL}{FILL}" for n in range(1, 20)], kind="pdf")
assert record["outline"] == [], record["outline"]
record = build_record("q", "Law.pdf", [f"{'Topic U.S. Rules' if n % 2 else f'Section {n}.2(e) of the rules says who is paid:'}\n{FILL}"
                                       for n in range(9)], kind="pdf")
assert record["outline"] == [], record["outline"]
record = build_record("t", "Essay.pdf", [f"and so sentence {n} went on\n{FILL}" for n in range(10)], kind="pdf")
assert record["outline"] == [] and record["outline_from"] is None, record["outline"]
starts = ("If the clerk is ill, the owner", "Nobody else counts", "On Friday the till", "Unless she says so, no partner")
record = build_record("t", "Essay.pdf", [f"{line}\n{FILL * 5}" for line in starts], kind="pdf")
assert record["outline"] == [] and record["outline_from"] is None, record["outline"]
# Many e-books list their cantos and the parts that those are in side by side: "CANTO I" three times over.
def levels(*entries: tuple[str, int]) -> list[int]:
    given = [{"t": t, "p": p, "l": 1} for t, p in entries]
    return [e["l"] for e in build_record("e", "Elements.epub", ["-"] * 20, outline=given, outline_from="bookmarks")["outline"]]


assert levels(("The Elements", 1), ("List of cantos", 1), ("WATER", 2), ("CANTO I", 2), ("CANTO II", 3), ("FIRE", 5), ("CANTO I", 5),
              ("CANTO II", 6), ("Notes", 9)) == [1, 1, 1, 2, 2, 1, 2, 2, 1]
assert levels(("BOOK I. OF RENTS", 1), ("CHAPTER I", 1), ("CHAPTER II", 3), ("BOOK II.", 5), ("INTRODUCTION", 5), ("CHAPTER I", 7),
              ("INDEX", 9)) == [1, 2, 2, 1, 2, 2, 1]
assert levels(("Preface", 1), ("Chapter 1 Rents", 5), ("Chapter 2 Wages", 9), ("Answers", 12), ("Chapter 1", 12),
              ("Chapter 2", 13)) == [1, 1, 1, 1, 2, 2], "the chapters aren't in the preface, and the answers to them are answers"
assert levels(("VOLUME I", 1), ("BOOK I", 1), ("CHAPTER I", 1), ("CHAPTER II", 3), ("BOOK II", 5), ("CHAPTER I", 5),
              ("VOLUME II", 7), ("BOOK I", 7), ("CHAPTER I", 7)) == [1, 2, 3, 3, 2, 3, 1, 2, 3]
assert levels(("Chapter 1", 1), ("Chapter 1", 3), ("Chapter 2", 5)) == levels(("Unit 1", 1), ("Unit 2", 5), ("Unit 3", 9)) == [1, 1, 1]
# Contents that name no pages aren't headings. Those may be set with spaces between their letters.
listing = "Contents\n" + "\n".join(f"Canto {n}" for n in range(1, 5))
numerals = ("I", "II", "III", "IV")
for heads in ([f"Canto {n}" for n in numerals], [" ".join(f"CANTO{n}") for n in numerals]):
    for front in (listing, f"The Lower Road\nA poem\n{listing}"):
        record = build_record("r", "Road.pdf", [front, *(f"{head}\n{FILL}" for head in heads)], kind="pdf")
        assert [(t.lower(), p) for _, t, p in outline(record)] == [(f"canto {n.lower()}", i) for i, n in enumerate(numerals, 2)], record["outline"]
record = build_record("r", "Road.pdf", [listing, *([FILL] * 4)], kind="pdf")
assert record["outline"] == [], record["outline"]
print("ok  a file's outline: its bookmarks, its contents page, its headings, its slides, its running headers")

# --- What couldn't be read ---------------------------------------------------------------------------------------------
caesar = str.maketrans("abcdefghijklmnopqrstuvwxyz ", "defghijklmnopqrstuvwxyzabc#")
wrong = FILL.lower().translate(caesar)
assert looks_garbled(wrong) and looks_garbled(" ".join(FILL)) and looks_garbled("\ue001\ue002 " * 100) and looks_garbled("(cid:31)" * 60)
assert not looks_garbled(FILL) and not looks_garbled("12,000 450 (31) " * 40) and not looks_garbled("Дебет и кредит. " * 30)
assert not looks_garbled(" ".join(f"{n}. {'ABCD'[n % 4]}" for n in range(150))), "an answer key is letters on their own"
record = build_record("g", "Old scan.pdf", [FILL, "", wrong, FILL], kind="pdf")
assert record["empty"] == [2] and record["odd"] == [3] and record["text"] == "garbled" and record["pictures"] == [], record
assert build_record("g", "Notes.txt", [FILL], guessed=True)["text"] == "check" and build_record("g", "Notes.txt", [FILL])["text"] == "ok"
assert page_label("Ledger " + "-" * 60_000 + " x").startswith("Ledger"), "at once, however long the line"
# Some fonts have a character of no meaning for a space, and one of their own for a bullet.
assert plain("Identify\x08the\x08lease\x08(Step\x081)\x08") == "Identify the lease (Step 1)"
assert plain("\x00A\x00t co\xadst\x01\x02\x03, or\u2003less\xa0") == "At cost, or less " and plain("1\u2009250") == "1\u2009250"
assert plain("\uf0b7 Cash\n  \uf06e\tStock \uf0b7\nof \uf0b7") == "• Cash\n  •\tStock \uf0b7\nof \uf0b7"
# And in some PDFs the hyphen of a word cut at the end of a line is one that shows only there: without it the word was in two.
cut_soft = build_record("h", "Tax guide.pdf", [plain("Whoever pays wages does the with\xad\nholding, and the re\xad \nporting too.")], kind="pdf")
assert cut_soft["pages"] == ["Whoever pays wages does the with-\nholding, and the re-\nporting too."], cut_soft["pages"]
assert MaterialIndex([cut_soft]).search("withholding") and find_words(cut_soft["pages"], "reporting")["pages"], "found as one word"
# A line that a scanner or a library stamps on every page of pictures isn't their text.
stamped = [f"Property of the library, copy {n}, 12 March" for n in range(5)]
record = build_record("l", "Copy.pdf", [FILL, *stamped], kind="pdf", pictures=[2, 3, 4, 5, 6])
assert record["empty"] == record["pictures"] == [2, 3, 4, 5, 6], record["empty"]
print("ok  pages without text, or with the wrong letters, are known as such")

# --- Adding the same file again replaces it; a different file of the same name is a second material --------------------
sid = store.create_subject("Bookkeeping Basics", "")["id"]
folder_a, folder_b = tmp / "a", tmp / "b"
folder_a.mkdir()
folder_b.mkdir()
(folder_a / "notes.md").write_text("# One\n\nAccrued expenses come before the cash.", encoding="utf-8")
(folder_b / "notes.md").write_text("# Two\n\nDeferred revenue comes after the cash.", encoding="utf-8")
first = ingest_file(sid, folder_a / "notes.md")
assert first["id"] == "notes" and not first["replaced"], first
ingest.describe(sid, "notes", {"role": "notes", "position": {"page": 1, "on": "2025-03-01"}})
(folder_a / "notes.md").write_text("# One, revised\n\nAccrued expenses and prepaid rent.", encoding="utf-8")
again = ingest_file(sid, folder_a / "notes.md")
assert again["id"] == "notes" and again["replaced"], again
assert again["role"] == "notes" and again["position"]["page"] == 1, "what the learner has said of it stays"
assert [m["id"] for m in store.list_materials(sid)] == ["notes"] and [b["why"] for b in bin.entries(sid)] == ["replaced"]
assert subject_index(sid).search("prepaid") and not subject_index(sid).search("deferred")
other = ingest_file(sid, folder_b / "notes.md")
assert other["id"] == "notes-2" and not other["replaced"], other
assert sorted(map(short_name, store.material_summaries(sid))) == ["notes", "notes (2)"]
assert "Deferred revenue" in subject_index(sid).read("notes (2)", 1, 1), "the tutor can tell the two apart"
# A downloaded book says everything about itself in its file's name; it goes by the first of that, also if it was added before.
whole_name = "Harbour Accounting, 2nd ed -- A. Thayer; B. Moss -- Northwind Press, 2024.pdf"
assert short_name(build_record("h", whole_name, [FILL])) == "Harbour Accounting, 2nd ed"
assert short_name(upgrade({"id": "h", "name": whole_name, "pages": [FILL]})) == "Harbour Accounting, 2nd ed"
assert short_name(upgrade({"id": "h", "name": whole_name, "title": "The harbour book", "pages": [FILL]})) == "The harbour book"
assert short_name(build_record("h", "Cash -- a play.txt", [FILL])) == "Cash -- a play"
long_name = build_record("h", f"{'Bookkeeping for small shops and ' * 4}inns -- A. Thayer -- Northwind Press.pdf", [FILL])
assert short_name(long_name) == "Bookkeeping for small shops and Bookkeeping for small shops and Bookkeeping for…", short_name(long_name)
# Removing a material that was added from somewhere else on disk leaves the learner's own file alone.
store.delete_material(sid, "notes")
store.delete_material(sid, "notes-2")
assert (folder_a / "notes.md").is_file() and (folder_b / "notes.md").is_file() and store.list_materials(sid) == []
back = bin.restore(sid, bin.entries(sid)[0]["id"])
assert back["id"] == "notes-2" and store.original_file(sid, back) == folder_b / "notes.md", back
for nasty in ("../subject", "Notes", "", "a/b", "no-such"):
    try:
        store.delete_material(sid, nasty)
        raise AssertionError(f"{nasty!r} was taken for a material")
    except KeyError:
        pass
for name in ("Search.pdf", "con.txt"):  # an address of the app, and a name Windows keeps for itself
    assert store.new_material_id(sid, name) != name[:-4].lower(), name

# What can't be used says so in words.
for name, data, words in (("broken.pdf", b"%PDF-1.4 this is not really a PDF", "This file is damaged"),
                          ("blank.md", b"  \n", "There is no text in this file."), ("old.doc", b"x", "save it as .docx or PDF"),
                          ("photographs.docx", docx(("", "")), "If it is made of pictures, save it as a PDF and add that.")):
    (folder_a / name).write_bytes(data)
    try:
        ingest_file(sid, folder_a / name)
        raise AssertionError(f"{name} was accepted")
    except ValueError as e:
        assert words in str(e), str(e)
print("ok  adding a file again replaces it, and what can't be used says why")

# --- What the version of the app before this one wrote ------------------------------------------------------------------
OLD = {"id": "book", "name": "Book.pdf", "page_count": 3, "labels": ["Leases", "", "Bonds"],
       "pages": ["Leases\nA lease is a promise to pay for the use of a thing.", "", "Bonds\nA bond is a debt cut into pieces and sold."],
       "sections": [{"label": "Leases", "start": 1, "end": 2}, {"label": "Bonds", "start": 3, "end": 3}],
       "contents": "", "source": "C:/elsewhere/Book.pdf", "read_by": {"model": "claude-haiku-5-5", "pages": 3, "cost": 0.02}}
LONG_NOTES = {"id": "recording", "name": "Recording.txt", "page_count": 1, "pages": [" ".join(f"word{i}" for i in range(4000))],
              "labels": ["word0"], "sections": [], "contents": "", "source": "C:/elsewhere/Recording.txt"}
materials = store.materials_dir(sid)
for record in (OLD, LONG_NOTES):
    store._write(materials / f"{record['id']}.json", record)
before = (materials / "book.json").read_bytes()
new = store.load_material_record(materials / "book.json")
assert new["v"] == 2 and new["kind"] == "pdf" and new["pages"] == OLD["pages"] and new["empty"] == [2] and new["pictures"] is None, new
assert new["read_by"] == {"model": "claude-haiku-5-5", "pages": [1, 2, 3], "cost": 0.02} and new["added"][:2] == "20", new
assert (materials / "book.json").read_bytes() == before, "looking at it changes nothing on disk"
assert new["unsaved"] and store.material_summary(sid, "book")["unsaved"], "but it is known that it could be written down"
ingest.renew(sid, "book")
renewed = json.loads((materials / "book.json").read_text(encoding="utf-8"))
assert renewed == {k: v for k, v in new.items() if k != "unsaved"} and renewed.items() >= {
    k: v for k, v in OLD.items() if k not in ("read_by", "labels", "sections", "contents")}.items(), renewed
assert store.load_material_record(materials / "book.json") == renewed and "unsaved" not in store.material_summary(sid, "book")
long = store.load_material_record(materials / "recording.json")
assert long["page_count"] == len(long["pages"]) > 5 and " ".join(long["pages"]).split() == LONG_NOTES["pages"][0].split(), "cut into pages"
assert long["labels"][0] and len(long["labels"]) == long["page_count"] and subject_index(sid).search("word3999")[0]["page"] == long["page_count"]
old = upgrade({"id": "x", "name": "Guide.pdf", "pages": ["The\x08lease\x08term\nis a mat\xadter of fact."], "tables": {"1": "Term\x08in   years"}})
assert old["pages"] == ["The lease term\nis a matter of fact."] and old["tables"] == {"1": "Term in   years"}, "tidied as a new one is"
assert upgrade(new) is new, "a record of this version is left as it is"
edited = upgrade({**new, "pages": [*new["pages"], "Wages\nA page that somebody has put in by hand."]})
assert edited["page_count"] == 4 and edited["labels"][3] and edited["read_by"] == new["read_by"], edited

# And that version finds everything it reads in what this one writes, in the shapes it knows.
ingest_file(sid, guide)
written = json.loads((materials / "guide.json").read_text(encoding="utf-8"))
shapes = {"id": str, "name": str, "page_count": int, "pages": list, "labels": list, "sections": list, "contents": str, "source": str}
assert all(isinstance(written[key], shape) for key, shape in shapes.items()), {k: type(written.get(k)) for k in shapes}
assert len(written["labels"]) == len(written["pages"]) == written["page_count"] == 8
assert all(set(s) == {"label", "start", "end"} for s in written["sections"]) and "tables" not in written

# An old PDF is looked over once for what that version never looked for.
new = store.load_material_record(materials / "guide.json")
store._write(materials / "guide.json", {k: written[k] for k in shapes} | {"sections": []})
assert store.material_summary(sid, "guide")["outline_from"] != "bookmarks" and store.material_summary(sid, "guide")["reader"] == 1
made = ingest.look_over(sid, "guide", pdf.look(guide, [2]))
assert made["reader"] == 2 and made["outline"] == new["outline"] and made["printed"] == new["printed"], made
# The learner's own list of what is in it takes the place of the file's, also when the file is read or looked over again; the
# file's own comes back when theirs is taken away.
mine = [{"t": "The part I need", "p": 2, "l": 1}]
store._write(materials / "guide.json", new)
assert ingest.describe(sid, "guide", {"outline": mine})["outline"] == mine
ingest_file(sid, guide)
again = store.material_summary(sid, "guide")
assert again["outline"] == mine and again["outline_from"] == "learner", again["outline"]
made = ingest.describe(sid, "guide", {"outline": []})
assert made["outline"] == new["outline"] and made["outline_from"] == "bookmarks", made["outline"]
store._write(materials / "guide.json", {**new, "outline": mine, "outline_from": "learner", "reader": 1})
assert ingest.look_over(sid, "guide", pdf.look(guide, [2]))["outline"] == mine
assert ingest.describe(sid, "guide", {"outline": []})["outline"] == new["outline"]
# So it is with a file of any other kind: what marks its headings isn't in the text of its pages any more.
(tmp / "Case.md").write_text("# What is given\n\nRent was paid.\n\n## What is asked\n\nMake the entries.\n", encoding="utf-8")
own = store.material_summary(sid, ingest_file(sid, tmp / "Case.md")["id"])["outline"]
assert [(e["t"], e["l"]) for e in own] == [("What is given", 1), ("What is asked", 2)], own
for theirs in ([{"t": "Rent", "p": 1, "l": 1}], [{"t": "The entries", "p": 1, "l": 1}]):
    assert ingest.describe(sid, "case", {"outline": theirs})["outline"] == theirs
assert ingest.describe(sid, "case", {"outline": []})["outline"] == own, "the file's own headings are lost"
store.delete_material(sid, "case")
print("ok  what an earlier version wrote is read as it is, and it could read what this one writes")

# --- The originals of old materials -------------------------------------------------------------------------------------
uploads = store.uploads_dir(sid)


def stored():
    return sorted(p.name for p in uploads.iterdir())


# Two materials made from one original (the same file added twice): it stays until the last of them is removed.
(uploads / "Chapter 1.md").write_text("# One\n\nText.", encoding="utf-8")
chapter = {**LONG_NOTES, "name": "Chapter 1.md", "pages": ["# One\n\nText."], "source": str(uploads / "Chapter 1.md")}
for mid in ("chapter-1", "chapter-1-2"):
    store.save_material_record(sid, {**chapter, "id": mid})
one = store.delete_material(sid, "chapter-1")
assert stored() == ["Chapter 1.md"], "still needed by the other material"
two = store.delete_material(sid, "chapter-1-2")
assert stored() == []
assert store.original_file(sid, bin.restore(sid, one)).read_text(encoding="utf-8") == "# One\n\nText." and bin.restore(sid, two)
assert stored() == ["chapter-1-2.md", "chapter-1.md"], stored()
for mid in ("chapter-1", "chapter-1-2"):
    store.delete_material(sid, mid)

# The record remembers the original by where it was on the machine that read it in. After the data has moved (to the
# hosted copy, say) it is still found, and still only inside the subject's own uploads.
(uploads / "Moved.md").write_text("# Moved\n\nText.", encoding="utf-8")
elsewhere = tmp / "elsewhere" / sid / "uploads"
elsewhere.mkdir(parents=True)
(elsewhere / "Moved.md").write_text("the learner's own file, in a folder that only looks the same", encoding="utf-8")
moved = {**chapter, "id": "moved", "name": "Moved.md"}
store.save_material_record(sid, {**moved, "source": f"/data/subjects/{sid}/uploads/Moved.md"})
store.delete_material(sid, "moved")
assert stored() == [] and (elsewhere / "Moved.md").is_file()
for climbing in ({"source": f"/data/subjects/{sid}/uploads/../subject.json"}, {"original": "../subject.json"}, {"original": ".."}):
    store.save_material_record(sid, {**moved, "source": None, **climbing})
    assert store.original_file(sid, store.material_summary(sid, "moved")) is None
    store.delete_material(sid, "moved")
    assert (store.subject_dir(sid) / "subject.json").is_file(), "a path that climbs out of uploads is never followed"
print("ok  originals are found after the data has moved, and nowhere but in the subject's own uploads")

# --- Words in one file, for the reader to mark ----------------------------------------------------------------------------
SHELF = ["Wages are accrued at the end\nof December. Rent of 1,250.00 was depre-\nciated by mistake.",
         "ACCRUED at the end; Þórshöfn\u2019s \ufb01nal \xdcbersicht. The end of the subaccount: 1,250.75 and 12,500.", "",
         "The \U0001d465-axis and the 東京都 office. Finals, end."]


def found(query: str) -> list[tuple[int, str]]:
    return [(p["page"], SHELF[p["page"] - 1][a:b]) for p in find_words(SHELF, query)["pages"] for a, b in p["marks"]]


assert found("accrued at the end") == [(1, "accrued at the end"), (2, "ACCRUED at the end")], "in a row, whatever their capitals"
assert found("end of december") == [(1, "end\nof December")], "over the end of a line"
assert found("the en") == [(1, "the end"), (2, "the end"), (2, "The end")], "as it is being typed"
assert found("depreciated") == [(1, "depre-\nciated")] and found("account") == [], "a word cut in two; none inside another"
assert found("1250") == [(1, "1,250.00")] and found("1,250") == found("1250") and found("250") == [] and found("12500") == [(2, "12,500")]
assert found("Thorshofn") == [(2, "Þórshöfn")] and found("ubersicht") == [(2, "\xdcbersicht")]
assert found("fina") == [(2, "\ufb01nal"), (4, "Finals")], "joined letters"
apart = ["Le cafe\u0301 de Zoe\u0308 a paye\u0301 l'e\u0301te\u0301."]  # accents that are characters of their own, as in some PDFs
marked = {q: [apart[0][a:b] for p in find_words(apart, q)["pages"] for a, b in p["marks"]] for q in ("café", "zoe", "PAYÉ", "été", "caf", "te")}
assert marked == {"café": ["cafe\u0301"], "zoe": ["Zoe\u0308"], "PAYÉ": ["paye\u0301"], "été": ["e\u0301te\u0301"], "caf": ["cafe\u0301"], "te": []}, marked
assert found("x axis") == [(4, "\U0001d465-axis")] and found("京都") == [(4, "京都")], "other alphabets"
signs = ["\u05e9\u05c1\u05b8\u05dc\u05d5\u05b9\u05dd \u05e8\u05b7\u05d1", "किराया क्रेडिट", "임차료는 자산이다"]
marked = {q: [signs[p["page"] - 1][a:b] for p in find_words(signs, q)["pages"] for a, b in p["marks"]] for q in ("\u05e9\u05dc\u05d5\u05dd", "क्रेडिट", "임차료")}
assert list(marked.values()) == [["\u05e9\u05c1\u05b8\u05dc\u05d5\u05b9\u05dd"], ["क्रेडिट"], ["임차료는"]], marked
figures = ["Burning methane gives CO_2 and H₂O. Light goes 3 × 10⁸ m/s, not 10^9. The rent¹ of $1,250² is a cost. It pays 5½%, or 6 1/4%."]
for q, place in (("co2", "CO_2"), ("CO₂ and H2O", "CO_2 and H₂O"), ("H_2O", "H₂O"), ("10^8", "10⁸"), ("10⁹", "10^9"), ("1250", "1,250"),
                 ("rent of 1,250 is", "rent¹ of $1,250² is"), ("5½%", "5½"), ("pays 5 1/2%", "pays 5½"), ("6¼", "6 1/4")):
    marked = [figures[0][a:b] for p in find_words(figures, q)["pages"] for a, b in p["marks"]]
    assert marked == [place], (q, marked)
other = find_words(SHELF, "december wages the")
assert not other["exact"] and [p["page"] for p in other["pages"]] == [1] and found("december wages the") == [(1, "Wages"), (1, "December")]
assert find_words(SHELF, "wages finals") == {"exact": False, "more": False, "pages": []} and find_words(SHELF, " ?! ")["pages"] == []
cells = "21.0 Smoking and chewing\ntobacco, snuff and other pro-\nducts 7\n22.1 Chewing gum 5\n23 Tobacco leaves 3"
laid = ("21.0   Smoking and chewing            7\n       tobacco, snuff and other pro-\n       ducts\n"
        "22.1   Chewing gum                    5\n23     Tobacco leaves                 3")
for q, places in {"chewing tobacco": [("chewing",), ("tobacco", 0)], "chewing gum 5": [("Chewing gum                    5",)],
                  "SNUFF and other products": [("snuff and other pro-",), ("ducts", 0)],
                  "smoking and chewing tobacco, snuff": [("Smoking and chewing",), ("tobacco, snuff", 0)]}.items():
    where = find_words([cells], q, {"1": laid})
    marked = [(laid[a:b], *of) for p in where["pages"] for a, b, *of in p["marks"]]
    assert marked == places and where["exact"], (q, where, marked)
for q, cells, laid, where in [  # each line goes with the one it goes on from, wherever else the first of its words stands
    ("income taxes", "Income tax payable 1,200\nDeferred income\ntaxes 340\nIncome from operations 5,000\nProvision for income\ntaxes 1,050",
     "Income tax payable       1,200\nDeferred income          340\ntaxes\nIncome from operations   5,000\nProvision for income     1,050\ntaxes",
     [(2, "income"), (3, "taxes", 0), (5, "income"), (6, "taxes", 2)]),
    ("cost of goods sold", "Units sold\nCost of goods\nsold 90 30", "Units sold   Cost of goods\n90           sold\n             30", [(1, "Cost of goods"), (2, "sold", 0)]),
    ("tax rate", "Taxable income 500\nStatutory tax\nrate 21\nA tax rate of 9", "Taxable income   500\nStatutory tax    21\nrate\nA tax rate of 9",
     [(2, "tax"), (3, "rate", 0), (4, "tax rate")]),
    ("cash cash", "cash\ncash 1\ncash\ncash 2", "cash   1\ncash\ncash   2\ncash", [(1, "cash"), (2, "cash", 0), (3, "cash"), (4, "cash", 2)]),
    ("net sales per share", "Net sales\nper share\nNet sales\nper share\n1.05 2.10", "Net sales   Net sales\nper share   per share\n1.05        2.10",
     [(1, "Net sales"), (1, "Net sales"), (2, "per share", 0), (2, "per share", 1)]),
    ("overpaid 73", "The amount you overpaid 73", f"The amount you overpaid{' ' * 90}73", [(1, f"overpaid{' ' * 90}73")]),
    ("sales 2", "Sales² 5\nrestated", "Sales²   5\nrestated", [(1, "Sales²")]), ("2 restated", "² restated\nSales 5", "Sales²   5\nrestated", None)]:
    marked = [(laid.count("\n", 0, a) + 1, laid[a:b], *of) for p in find_words([cells], q, {"1": laid})["pages"] for a, b, *of in p["marks"]]
    assert marked == where or where is None, (q, marked)
many = find_words(["cash " * 900] * 5, "cash")
assert many["more"] and MAX_MARKS < sum(len(p["marks"]) for p in many["pages"]) <= MAX_MARKS + 900
print("ok  words are found in a file wherever a line ends between them, in any capitals, accents and joined letters")

# --- A topic tracker, as Excel and others save it -----------------------------------------------------------------------
tracker = tmp / "Tracker.csv"
tracker.write_bytes("Module;Topic;Status\r\nBonds;Café leases;Demonstrated\r\n".encode("cp1252"))
assert read_tracker(tracker) == [{"section": "", "module": "Bonds", "topic": "Café leases", "status": "Demonstrated", "note": ""}]
book_ = openpyxl.Workbook()
for row in (["Bookkeeping Basics"], ["Module", "Topic"], ["Bonds", "Premiums"]):
    book_.active.append(row)
book_.active.cell(row=1_048_576, column=16_384, value="stray")
book_.save(tmp / "Stray.xlsx")
assert [(r["module"], r["topic"]) for r in read_tracker(tmp / "Stray.xlsx")] == [("Bonds", "Premiums")]
for name, data, words in (("Tracker.xlsx", b"PK\x03\x04 not a workbook", "Tracker.xlsx: This file is damaged"), ("Tracker.csv", b"a,b\n1,2\n", "No header row"),
                          ("Tracker.txt", b"x", "Use an .xlsx or .csv"), ("Quote.csv", b'Module,Topic\n"' + b"x" * 200_000, "Quote.csv: ")):
    (tmp / name).write_bytes(data)
    try:
        read_tracker(tmp / name)
        raise AssertionError(f"{name} was accepted")
    except ValueError as e:
        assert words in str(e), str(e)
print("ok  a topic tracker is read in any encoding, or turned down in words")

record = build_record("r", "Notes.md", ["# One\n\nText."])
assert rebuild({**record, "title": "Mine", "position": {"page": 1}}, ["# Two\n\nText."])["title"] == "Mine"
print("Materials tests passed.")
