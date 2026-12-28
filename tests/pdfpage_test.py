"""Offline checks for reading a page of a PDF as it is printed (tutor/pdfpage.py). All of the pages are made up here.

- what is drawn twice, to look bold, is there once, and nothing goes that isn't
- notes, powers and small print outside the page don't change a figure
- a table's figures stand under their headings, whichever way a program draws them
- text in columns, lists and scans aren't taken for tables
- pages drawn in every way that comes to mind, by chance: not one figure is another one
- pages that no program should make are read in a moment too

    .venv\\Scripts\\python tests\\pdfpage_test.py
"""

import io
import math
import random
import re
import sys
import time
from functools import partial
from pathlib import Path

import pypdf
from pypdf.generic import ArrayObject, DecodedStreamObject, DictionaryObject, NameObject, NullObject, NumberObject

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from pdf_maker import contents, lines, make_pdf, table  # noqa: E402
from tutor import pdf, pdfpage  # noqa: E402

LABELS = ["Cash", "Rent", "Loans payable", "Net income", "Fees", "Total", "Year 2", "Less: returns", "Unit 11", "Bonds, 10 years"]
FIGURES = ["0", "1", "5", "10", "100", "900", "1,000", "2,005", "12,000", "600,000", "(500)", "$75", "$1,200", "8%", "12.5%", "3.50"]
letter_wide = pdfpage._widths({"/Subtype": "/Type1", "/BaseFont": "/Helvetica"})[1]


def wide(said: str, size: float = 11) -> float:
    return sum(letter_wide(ord(c)) for c in said) * size


def at(x: float, y: float, said: str, size: float = 11) -> str:
    return contents([(round(x, 2), round(y, 2), said, size)]).decode("latin-1")


def made(*drawn: str | list) -> pypdf.PdfReader:
    """A PDF with one page, on which these operations stand."""
    stream = DecodedStreamObject()
    stream.set_data("\n".join(d if isinstance(d, str) else contents(d).decode("latin-1") for d in drawn).encode("latin-1"))
    return pypdf.PdfReader(io.BytesIO(make_pdf([(stream,)])))


def read(*drawn: str | list) -> dict:
    return pdf._page(made(*drawn), 1)


def placed(forms: list[str], *drawn: str) -> dict:
    """A page like that, on which /S0, /S1... are whole drawings of their own."""
    w = pypdf.PdfWriter(clone_from=made(*drawn))
    page = w.pages[0]
    page["/Resources"][NameObject("/XObject")] = objects = DictionaryObject()
    for n, form in enumerate(forms):
        stream = DecodedStreamObject()
        stream.set_data(form.encode("latin-1"))
        stream.update({NameObject("/Type"): NameObject("/XObject"), NameObject("/Subtype"): NameObject("/Form"),
                       NameObject("/BBox"): page.mediabox, NameObject("/Resources"): DictionaryObject({
                           NameObject("/Font"): page["/Resources"]["/Font"],
                           NameObject("/XObject"): DictionaryObject({NameObject("/Gone"): NullObject()})})})
        objects[NameObject(f"/S{n}")] = w._add_object(stream)
    out = io.BytesIO()
    w.write(out)
    return pdf._page(pypdf.PdfReader(out), 1)


def altered(change, *drawn: str) -> dict:
    """A page like those of `made`, once `change` has been at it."""
    w = pypdf.PdfWriter(clone_from=made(*drawn))
    change(w, w.pages[0]["/Resources"])
    out = io.BytesIO()
    w.write(out)
    return pdf._page(pypdf.PdfReader(out), 1)


def as_pdf(thing):
    """A Python value as an object of a PDF. (Names are given with their slash.)"""
    if isinstance(thing, dict):
        return DictionaryObject({NameObject(key): as_pdf(value) for key, value in thing.items()})
    if isinstance(thing, list):
        return ArrayObject(map(as_pdf, thing))
    return NameObject(thing) if isinstance(thing, str) else NumberObject(thing) if isinstance(thing, int) else thing


def words(text: str) -> list[list[str]]:
    return [line.split() for line in text.split("\n") if line.strip()]


def pieces(*placed_words: tuple, tail: str = "") -> str:
    """Words at their places, all from one operation to the next, as programs write a line: (x, y, said, size)."""
    return "BT " + " ".join(f"/F1 {size} Tf 1 0 0 1 {x:.2f} {y:.2f} Tm {quoted(said)} Tj" for x, y, said, size in placed_words) + f" {tail}ET"


def quoted(said: str) -> str:
    return "(" + said.replace("(", "\\(").replace(")", "\\)") + ")"


def ends(shown: str, *said: str) -> set[int]:
    """Where these end in the lines of a table. (Each of them is there once.)"""
    return {line.index(one) + len(one) for one in said for line in shown.split("\n") if re.search(rf"(?<![\d,.]){re.escape(one)}(?![\d,.])", line)}


# --- What is drawn twice -------------------------------------------------------------------------------------------
BOX = "1 g 70 695 200 14 re f 0 g"  # something white, painted over what stood there
split = 72 + wide("Closing ")
for why, drawn, text in [
    ("a hair beside itself, to look bold", [at(72, 700, "Total 12,000"), at(72.3, 700, "Total 12,000")], "Total 12,000"),
    ("in pieces the second time", [at(72, 700, "Closing entries"), at(72, 700, "Closing "), at(split, 700, "entries")], "Closing entries"),
    ("in pieces the first time", [at(72, 700, "Closing "), at(split, 700, "entries"), at(72, 700, "Closing entries")], "Closing entries"),
    ("a letter of it first", [at(72, 700, "1"), at(72, 700, "12,000")], "12,000"),
    ("a line of a table", [at(72, 700, "Cash"), at(300, 700, "56.10"), at(72, 700, "Cash"), at(300.3, 700, "56.10")], "Cash 56.10"),
    ("in two drawings", [at(72, 700, "Rent"), BOX, at(72, 700, "Rent")], "Rent"),
    ("with its shadow, a little to the side", [at(74, 698, "Rent 12,400", 24), at(72, 700, "Rent 12,400", 24)], "Rent 12,400"),
    ("some of its letters first", [at(72, 700, "12"), at(72 + wide("12,0"), 700, "0"), at(72, 700, "12,000")], "12,000"),
    ("unseen behind itself", [f"BT 3 Tr /F1 11 Tf {72 + wide('Bin'):.2f} 700 Td (a) Tj 0 Tr ET", BOX, at(72, 700, "Binary data")], "Binary data"),
    ("no: beside each other", [at(72, 700, "100"), at(100, 700, "="), at(120, 700, "100")], "100 = 100"),
    ("no: one under the other", [at(72, 700, "3,000"), at(72, 688, "3,000")], "3,000\n3,000"),
    ("no: larger", [at(72, 700, "7"), at(72, 700, "7", 30)], "7 7"),
]:
    got = read(*drawn)["text"]
    assert got.replace("\n", " ").split() == text.replace("\n", " ").split(), (why, got)
got = read(at(72, 700, "Due May 15"), BOX, at(72, 700, "Due May 1"))["text"]
assert "Due May 15" in got and got.count("Due May 1") == 2, f"a date put right: which one shows can't be told, so both stay: {got}"
slide = "\n".join([at(72, 720, "Journal entries"), at(72, 700, "Rent 3,000")])
got = placed([slide, slide.replace("Rent", "Fees"), "0 0 m 9 9 l S"],
             "/S2 Do q .5 0 0 .5 0 400 cm /S0 Do Q /S2 Do q .5 0 0 .5 0 0 cm /S1 Do Q /S2 Do")["text"]
assert got.split("\n") == ["Journal entries", "Rent 3,000", "Journal entries", "Fees 3,000"], f"two slides on a sheet: {got}"
print("ok  what is drawn twice is there once, and nothing goes that only looks like it")

# --- Off the line, and off the page --------------------------------------------------------------------------------
noted = [(x if x == 72 else round(333.6 - wide(said), 2), y, said) for x, y, said in table(
    [["Account", "Year 1"], ["Cash", "12,000"], ["Bank", "4,100"], ["Rent", "3,000"], ["Fees", "9,000"]], [72, 300])]
noted.insert(4, (333.7, 708, "12", 7))
powers = [(72, 600, "10"), (84.3, 604, "8", 7), (72, 580, "CO"), (88.5, 577, "2", 7), (72, 560, "5"), (78.2, 564, "1", 7),
          (82.1, 560, "/"), (85.2, 560, "2", 7), (72, 540, "Note 3 says that 5 of the 12 accounts were closed in 2019.")]
beside = [(40, 830, "notes.indd 1"), (300, 830, "9:23"), (72, -20, "Not on the page")]  # a printer's lines, cut off
got = read(beside + noted + powers)
assert got["text"].startswith("Account Year 1\nCash 12,000^12\nBank 4,100\n"), got["text"]
assert got["text"].endswith("\nFees 9,000\n10^8\nCO_2\n5 1/2\n" + powers[-1][2]), got["text"]
assert words(got["table"])[:3] == [["Account", "Year", "1"], ["Cash", "12,000^12"], ["Bank", "4,100"]], got["table"]
figures = {line.split()[0]: line for line in got["table"].split("\n") if line.strip()}
assert figures["Cash"].index("12,000") + 1 == figures["Bank"].index("4,100"), f"the note hangs out: {got['table']}"
# The words behind a scan, which nobody sees, go up and down with what the program saw in it: that is no formula.
assert read("BT 3 Tr /F1 11 Tf 72 30 Td (Exam) Tj /F1 8 Tf 28.1 -2 Td (ple 1) Tj ET")["text"] == "Example 1"
print("ok  the number of a note, a power and a printer's lines leave every figure what it is")

# --- Words and blanks, as programs place them ----------------------------------------------------------------------
apart, wide_set = 72.0, []  # one letter after the other, with a little room between them, and the spaces written out
for c in "KEY TERMS of 2":
    wide_set.append(f"BT /F1 11 Tf {apart:.2f} 700 Td ({c}) Tj ET")
    apart += wide(c) + 2.2
for why, drawn, text in [
    ("a note that is small by its matrix alone", ["BT /F1 1 Tf 9 0 0 9 72 700 Tm (Cash) Tj 9 0 0 9 270 700 Tm (12,000) Tj "
                                                  "5.25 0 0 5.25 297.6 703 Tm (1) Tj ET"], "Cash 12,000^1"),
    ("a power of a power", [pieces((72, 700, "e", 11), (78.2, 704, "-x", 7), (84.1, 707, "2", 5), (87, 704, "/k", 7), (95, 700, "+ 1", 11))],
     "e^(-x^2/k) + 1"),
    ("a fraction as a power", [pieces((72, 700, "e", 11), (78.2, 706, "n", 5)), "78 705 3 0.3 re f", pieces((78.2, 700.6, "2", 5), (84, 700, "- 1", 11))],
     "e^(n/2) - 1"),
    ("the place before the font", ["BT 11 0 0 11 72 700 Tm /F1 1 Tf (41,100) Tj 11 0 0 11 112 700 Tm /F1 1 Tf (36,000) Tj ET"], "41,100 36,000"),
    ("from the end of the line", [at(200, 700, "9,500"), at(150, 700, "12,000"), at(72, 700, "Cash")], "Cash 12,000 9,500"),
    ("three headings in one go", ["BT /F1 9 Tf 1 0 0 1 200 700 Tm 45 Tc (789) Tj ET"], "7 8 9"),
    ("a heading set wide", wide_set, "KEY TERMS of 2"),
    ("a row of letters", [at(72 + 15 * n, 700, c) for n, c in enumerate("SMTWTFS")], "S M T W T F S"),
    ("dots before a decimal point", [at(72, 700, "Discount rate " + ". " * 24), at(330 - wide(".05"), 700, ".05")], "Discount rate ..... .05"),
    ("a line over another", [at(72, 700, "Total 12,000"), BOX, at(72, 700, "Net loss 9,500")], "Total 12,000 Net loss 9,500"),
    ("typed like a font's names", [at(72, 700, "z = (x - m)/s_i, see tests/t_test.py")], "z = (x - m)/s_i, see tests/t_test.py"),
]:
    assert read(*drawn)["text"].replace("\n", " ") == text, (why, read(*drawn)["text"])
print("ok  blanks and lines are where print has them, whatever a program does to get there")

# --- A table, in every way of drawing it ---------------------------------------------------------------------------
ACCOUNTS = [["Cash at bank", "12,000", "9,500", ""], ["Receivables", "8,250", "", "$4,100"], ["Loans", "", "(500)", "8%"],
            ["Payables", "3,000", "2,750", "11"], ["Accrued interest payable", "7", "16,350", "1,204"]]
ENDS = [72, 262, 316, 380]  # where the columns of figures end, as print has them


def row_at_once(row: list[str], y: float) -> str:
    """A line drawn in one go, with nothing but a push to the right between its cells."""
    parts, x = [f"({row[0]})"], ENDS[0] + wide(row[0])
    for end, cell in zip(ENDS[1:], row[1:]):
        if cell:
            cell_x = end - wide(cell)
            parts += [f"{-(cell_x - x) / 11 * 1000:.1f}", "(" + cell.replace("(", "\\(").replace(")", "\\)") + ")"]
            x = end
    return f"BT /F1 11 Tf 72 {y} Td [{' '.join(parts)}] TJ ET"


def in_line(shown: str, name: str) -> None:
    rows = [line for line in shown.split("\n") if line.strip()]
    assert [line.split() for line in rows] == [" ".join(row).split() for row in ACCOUNTS], (name, shown)
    ends: dict[int, set[int]] = {}
    for line, row in zip(rows, ACCOUNTS):
        place = line.index(row[0]) + len(row[0])
        for column, cell in enumerate(row[1:]):
            if cell:
                begins = line.index(cell, place)
                assert begins - place >= 3, (name, "cells too close to be told apart", line)
                place = begins + len(cell)
                ends.setdefault(column, set()).add(place)
    assert all(len(places) == 1 for places in ends.values()), (name, "figures out of line", ends, shown)
    empty = "".join(" " if set(column) == {" "} else "x" for column in zip(*(row.ljust(200) for row in rows))).rstrip()
    assert " " * 4 not in empty, (name, "columns further apart than they have to be", shown)


cells = "\n".join(at(x if column == 0 else x - wide(cell), 700 - 15 * i, cell)
                  for i, row in enumerate(ACCOUNTS) for column, (x, cell) in enumerate(zip(ENDS, row)) if cell)
at_once = "\n".join(row_at_once(row, 700 - 15 * i) for i, row in enumerate(ACCOUNTS))
by_cm = "\n".join(re.sub(r"BT (.*) (\S+) (\S+) Td (.*) ET", r"q 1 0 0 1 \2 \3 cm BT \1 \4 ET Q", op) for op in cells.split("\n"))
turned = "\n".join(re.sub(r"11 Tf (\S+) (\S+) Td", r"-11 Tf -1 0 0 -1 \1 \2 Tm", op) for op in cells.split("\n"))
for name, drawn in [("cell by cell", cells), ("a line in one go", at_once), ("sideways", f"q 0 1 -1 0 612 0 cm\n{cells}\nQ"),
                    ("clockwise", f"q 0 -1 1 0 -100 792 cm\n{cells}\nQ"), ("placed by cm alone", by_cm),
                    ("in type of a size below nothing, turned round once more", turned),
                    ("in other units", f"q .24 0 0 .24 0 0 cm 4.16667 0 0 4.16667 0 0 cm\n{at_once}\nQ"),
                    ("figures first", "\n".join(sorted(cells.split("\n"), key=lambda op: "Tf 72 " in op)))]:
    got = read(drawn)
    in_line(got["table"], name)
    assert name == "figures first" or words(got["text"]) == [" ".join(row).split() for row in ACCOUNTS], (name, got["text"])
in_line(placed([cells], "q .5 0 0 .5 100 200 cm /S0 Do Q")["table"], "in a drawing of its own")
heads, figures_only = ([op for op in cells.split("\n") if ("Tf 72 " in op) == first] for first in (True, False))
in_line(placed(["\n".join(heads)], "/S0 Do", *figures_only)["table"], "figures on the page, their labels in a drawing below them")
half = placed([cells, at_once], "q .5 0 0 .5 0 400 cm /S0 Do Q q .5 0 0 .5 0 0 cm /S1 Do Q")["table"].split("\n\n")
assert len(half) == 2, half
for n, shown in enumerate(half):
    in_line(shown, f"the slide {n + 1} of two on a sheet")
twice = placed([cells + "\n" + cells.split("\n")[0], cells], "q .5 0 0 .5 0 400 cm /S0 Do Q q .5 0 0 .5 306 390 cm /S1 Do Q")["table"]
assert len(twice.split("\n\n")) == 2, f"two slides side by side, with a word drawn twice, stay two: {twice}"


def widths_of_its_own(w, resources) -> None:
    resources["/Font"]["/F1"].update(as_pdf({
        "/BaseFont": "/Own", "/FirstChar": 32, "/LastChar": 126, "/Widths": [round(letter_wide(c) * 1000) for c in range(32, 127)],
        "/Encoding": {"/BaseEncoding": "/WinAnsiEncoding", "/Differences": [1, "/f_i"]}}))


def two_bytes_a_letter(w, resources) -> None:
    given = [32, [round(letter_wide(c) * 1000) for c in range(32, 48)], 48, 57, 556, 58, [round(letter_wide(c) * 1000) for c in range(58, 127)]]
    inner = w._add_object(as_pdf({"/Type": "/Font", "/Subtype": "/CIDFontType2", "/BaseFont": "/Own", "/DW": 900, "/W": given}))
    resources["/Font"][NameObject("/F1")] = w._add_object(as_pdf({"/Type": "/Font", "/Subtype": "/Type0", "/BaseFont": "/Own",
                                                                  "/Encoding": "/Identity-H", "/DescendantFonts": [inner]}))


in_line(altered(widths_of_its_own, at_once)["table"], "a font with widths of its own")
wide_letters = re.sub(r"\(((?:\\.|[^\\()])*)\)", lambda m: "<" + re.sub(r"\\(.)", r"\1", m[1]).encode("utf-16-be").hex() + ">", at_once)
in_line(altered(two_bytes_a_letter, wide_letters)["table"], "a font with two bytes a letter")
got = altered(widths_of_its_own, at(72, 700, "classi\x01ed"), at(72, 680, "z = x/s_i, see t/t_test.py"))["text"]
assert got == "classified\nz = x/s_i, see t/t_test.py", f"a font's name for letters printed as one isn't what somebody typed: {got}"
for ops in ("/Gone Do " + at(72, 700, "Cash 12,000"), "/G0 gs " + at(72, 700, "Cash 12,000").replace("/F1 11 Tf ", "")):
    assert placed([ops], "/S0 Do")["text"] == "Cash 12,000", f"nothing goes because a drawing isn't as it should be: {ops}"

# Figures among other things: where each of them ends, and what is left as it is.
def sheet(rows: list[list[str]], at_x: list[float], ends_at: list[float], *more: tuple) -> str:
    """The table made of these rows: their first cells begin at these places, and the others end at those."""
    places = [*at_x, *ends_at]
    return read([(places[n] - (wide(cell, 10) if n >= len(at_x) else 0), 700 - 15 * i, cell, 10)
                 for i, row in enumerate(rows) for n, cell in enumerate(row) if cell] + list(more))["table"]


def in_columns(shown: str, rows: list[list[str]], of: range, why: str) -> None:
    for n in of:
        assert len(ends(shown, *(row[n] for row in rows if row[n]))) == 1, (why, n, shown)


assets = [["Assets", "2024", "2023", "2022"], ["Cash", "915,022", "288,040", "110,310"], ["Rent paid", "85,900", "", "13,000"],
          ["Stock", "924,300", "417,700", "505,050"], ["Fees", "9,500", "3,100", "2,750"], ["Total assets", "2,157,067", "1,161,502", "2,650,250"]]
shown = sheet(assets, [72], [250, 322, 394], *((x - 64, 700 - 15 * i, "$", 10) for x in (250, 322, 394) for i in (1, 5)))
in_columns(shown, assets, range(1, 4), "signs that stand apart, and only in two of the rows")
rates = [["Class", *(f"Y{n}" for n in range(1, 9))], ["Three", "33.33", "44.45", "14.81", "7.41", "0.01", "-12.42", "-19.81", "11.13"],
         *([name, *(f"{n * k / 7 + 0.03:.2f}" for k in range(1, 9))] for name, n in (("Five", 11), ("Seven", 13), ("Ten", 17), ("Fifteen", 19)))]
shown = sheet(rates, [72], [150 + 43 * n for n in range(8)], *((150.2 + 43 * n, 685, "%", 10) for n in range(8)))
in_columns(shown.replace("%", ""), rates[2:], range(1, 9), "signs behind the figures of one row")
assert words(shown)[1] == [rates[1][0], *(f"{figure}%" for figure in rates[1][1:])], shown
named = [["Method", "Net", "Data", "mean", "areo", "bike", "boat"], *([f"base{'+' * n}", "ResNet", "07", *(f"{7 + n}{k}.{k}" for k in range(4))]
         for n in range(4)), ["baseline+++", "ResNet-101", "COCO+07++12", "83.8", "92.1", "88.4", "84.8"]]
shown = sheet(named, [72, 72 + wide("baseline+++  ", 10), 72 + wide("baseline+++  ResNet-101  ", 10)], [282, 310, 338, 366])
in_columns(shown, named[1:], range(3, 7), "labels as near to each other as words")
got = read(cells, "BT /F1 100 Tf 120 657 Td (COPY) Tj ET")
assert "COPY" in got["text"] and "COPY" in got["table"], got
apart = {cell.strip() for line in got["table"].split("\n") for cell in line.split("   ")}
assert {cell for row in ACCOUNTS for cell in row[1:] if cell} <= apart, f"a word across the figures: {got['table']}"
sent = "The goods were left out of|the stock, though they were|sent before the end of May."
why = "They belong to the one who|sent them until they arrive,|and not to the seller yet."
reasons = [(x, 700 - 14 * k, line) for x, cell in ((180, sent), (340, why)) for k, line in enumerate(cell.split("|"))]
middle = [(72, 686, "On their way"), (540 - wide("12,000"), 686, "12,000")]
others = [(x, 640 - 14 * i, cell) for i, (label, amount) in enumerate(zip(["Stock", "Rent", "Fees", "Tax", "Wages", "Coal", "Gas"], FIGURES[-9:]))
          for x, cell in ((72, label), (540 - wide(amount), amount))]
shown = read(middle[:1] + reasons + middle[1:] + others)["table"]
assert re.search(r"^On their way {3,}the stock, though they were {3,}sent them until they arrive, {3,}12,000$", shown, re.M), f"cells of sentences: {shown}"

leaders = [(72, 700 - 15 * i, f"{label} {dots}") for i, (label, dots) in enumerate(
    [("Opening stock", "." * 40), ("Purchases", ". " * 20), ("Closing stock", "." * 38), ("Cost of sales", "." * 40)])]
amounts = [(x - wide(a), 700 - 15 * i, a) for i, (x, a) in enumerate([(330, "37,845"), (330, "285,900"), (330, "22,845"), (400, "300,900")])]
got = read(leaders + amounts + lines(["Of these figures, 2 were checked in 2024 and 3 in 2025."], top=600))["table"].split("\n")
for (_, _, label), (_, _, amount), line in zip(leaders, amounts, got):
    want = [f"{label.rstrip('. ')} .....", amount]  # (more dots than that say nothing more)
    assert [cell.strip() for cell in line.split("   ") if cell.strip()] == want, f"the dots are the label's: {got}"
assert got[3].index("300,900") > got[1].index("285,900") + 7, got
form = [["Name", "First name", "Last name"], ["Address", "Street", "Town"], ["Status", "Single", "Married"], ["Dependents", "Name", "Relation"],
        ["Employer", "Name", "Address"], ["Occupation", "Yours", "Spouse's"],
        ["7 Wages", "W-2", "41,200"], ["8a Interest", "taxed", "310"], ["9a Dividends", "ordinary", "95"], ["22 Total", "of 7 to 9", "41,605"]]
assert "table" in read(table(form, [72, 250, 400])), "a form has more labels than figures"
print("ok  a table's figures stand in their columns, whichever way they are drawn")

# --- Text in columns, lists, scans ---------------------------------------------------------------------------------
left = ["In 2019 the board met 4 times.", "It approved 12 leases in all,", "worth 3,400 in total, and", "deferred 2 others to 2020."]
right = ["The 2020 rate was 5 percent.", "By 2021 it had risen to 7,", "and 9 of the 12 leases", "were renewed for 36 months."]
foot = [["Cash", "12,000"], ["Stock", "4,100"], ["Total", "16,100"]]
columns = [lines(left + left, x=72), lines(right + right, x=330)]
got = read(columns[0] + columns[1])
assert "table" not in got and got["text"].split("\n") == left + left + right + right, got
got = read(columns[0] + columns[1] + table(foot, [72, 200], top=720 - 16 * 9))["table"]
assert words(got) == words("\n".join(left + left + right + right)) + foot, f"one column after the other, then the table: {got}"
across = [line for both in zip(*columns) for line in both]  # line by line right across the page: that can't be told from a table
assert "table" not in read(across + table(foot, [72, 200], top=720 - 16 * 9))
exercises = [f"{n}. Record the sale of {n + 3} chairs at {n * 120} each on May {n + 1}." for n in range(1, 9)]
assert "table" not in read(lines(exercises)) and "table" not in read([(x, y, s) for (x, y, _), e in zip(lines(exercises), exercises)
                                                                      for x, s in ((x, e[:2]), (x + 20, e[3:]))])
exercises = [(x, 720 - 16 * n, said) for n in range(1, 12) for x, said in (
    (72, f"{n}"), (84, "."), (92, f"{n}.{n + 2} The next {n} questions are about the {n * 25} chairs sold in 202{n % 6}."))]
assert "table" not in read(exercises), "exercises with the point of their number set apart"
index = [(x, 740 - 12 * n, f"{word} {n + p}, {n + p + 31}") for p, x in enumerate((72, 240, 400)) for n, word in enumerate(
    ["Accrued pay", "Bad debts", "Basis", "Bonds", "Capital leases", "Cash", "Costs", "Credit", "Debit", "Deposits", "Estates", "Fees"] * 4)]
got = read(index)
assert len(got.get("table", "")) < 1.6 * len(got["text"]) and [line.split() for line in got["text"].split("\n")[:3]] == [
    ["Accrued", "pay", "0,", "31"], ["Bad", "debts", "1,", "32"], ["Basis", "2,", "33"]], f"an index is read one column after the other: {got}"
formulas = [part for n in range(9) for part in (
    pieces((72, 700 - 40 * n, f"x = {n} +", 11), (140, 706 - 40 * n, f"{n + 1}", 8), (152, 706 - 40 * n, "+ 2", 8), (300, 700 - 40 * n, f"({n + 1})", 11)),
    f"139 {702.5 - 40 * n} 28 0.4 re f", pieces((148, 693 - 40 * n, f"{n + 5}", 8)))]
assert "table" not in read(*formulas), f"a page of formulas: {read(*formulas)}"
answers = [(x, 720 - 16 * n, said) for n in range(1, 12) for x, said in ((72, f"{n}."), (100, f"{n},250"))]
assert "table" not in read(answers), "a list of answers"
assert "table" not in read("3 Tr", cells), "behind a scan, the words aren't quite where they are in the picture"
print("ok  text in columns, exercises and scans aren't tables")

# --- By chance -----------------------------------------------------------------------------------------------------
def by_chance(r: random.Random) -> tuple[list[str], list[list[str]]]:
    """A table as some program or other draws it, and what it says."""
    way, ends = r.choice(["Td", "Tm", "cm", "kerned", "block", "tick"]), sorted(r.sample([250, 320, 390, 460, 530], r.randint(2, 4)))
    ops, later, rows = [], [], []

    def draw(x: float, y: float, said: str, size: float = 11) -> str:
        x, y = round(x, 2), round(y, 2)
        if way == "Tm":
            return f"BT /F1 1 Tf {size} 0 0 {size} {x} {y} Tm {quoted(said)} Tj ET"
        if way == "cm":
            return f"q 1 0 0 1 {x} {y} cm BT /F1 {size} Tf {quoted(said)} Tj ET Q"
        if way == "kerned":
            n = r.randint(0, len(said))
            return f"BT /F1 {size} Tf {x} {y} Td [{quoted(said[:n])} {r.choice([-8, 0, 12])} {quoted(said[n:])}] TJ ET"
        if way == "tick":
            return f"BT /F1 {size} Tf 14 TL {x} {y + 14} Td {quoted(said)} ' ET"
        return at(x, y, said, size)

    for i in range(r.randint(5, 10)):
        y, row = 720 - 18 * i, []
        for x, said in [(None, r.choice(LABELS))] + [(end, r.choice(FIGURES)) for end in ends if r.random() < 0.9]:
            x = 72 if x is None else x - wide(said)
            cut = r.randint(1, max(1, len(said) - 1))
            pieces = [(x, said[:cut]), (x + wide(said[:cut]), said[cut:])] if len(said) > 1 else [(x, said)]
            aside = r.choice([0, 0.2, 0.4])
            how = r.choices(["once", "twice", "again at the end", "whole, then in pieces", "in pieces", "its beginning first"], [10, 3, 2, 2, 2, 1])[0]
            if how == "its beginning first":
                ops.append(draw(x, y, said[:cut]))
            ops += [draw(x, y, said)] if how != "in pieces" else [draw(a, y, piece) for a, piece in pieces]
            if how == "twice":
                ops.append(draw(x + aside, y, said))
            elif how == "again at the end":
                later.append(draw(x + aside, y, said))
            elif how == "whole, then in pieces":
                ops += [draw(a + aside, y, piece) for a, piece in pieces]
            if len(row) and said[-1].isdigit() and r.random() < 0.15:
                note = r.choice("123456789")
                ops.append(draw(x + wide(said) + 0.2, y + 4, note, 7))
                said += f"^{note}"
            row.append(said)
        rows.append(row)
        if r.random() < 0.3:
            ops.append(f"q 0.5 w 70 {y - 5} m 540 {y - 5} l S Q" if r.random() < 0.5 else f"70 {y - 5} 470 0.5 re f")
    if way == "block":  # all in one, each piece placed from the one before
        block, x, y = ["BT"], 0.0, 0.0
        for op in [*(op for op in ops if op.startswith("BT")), *later]:
            _, font, size, _, a, b, _, rest = op.split(" ", 7)
            block.append(f"{font} {size} Tf {float(a) - x:.2f} {float(b) - y:.2f} Td {rest.removesuffix(' ET')}")
            x, y = float(a), float(b)
        return [*block, "ET"], rows
    return ops + later, rows


t0, tables = time.time(), 0
for seed in range(60):
    ops, rows = by_chance(random.Random(seed))
    want, got = [" ".join(row).split() for row in rows], read(*ops)
    assert words(got["text"]) == want, (seed, next(both for both in zip(want, words(got["text"])) if both[0] != both[1]), got["text"])
    if "table" in got:
        tables += 1
        assert words(got["table"]) == want, (seed, got["table"])
assert tables > 50, tables
print(f"ok  60 tables drawn by chance: not a figure is missing, doubled or another one ({time.time() - t0:.1f} s)")

# --- Columns that are near to each other, and small figures beside large ones -----------------------------------------


def columns(rows: list[str], ends: list[float], size: float = 11) -> list[tuple]:
    """Rows of a table ("Cash | 12,000 | 9,500"), its labels at 72 and its figures set right to these places."""
    return [(72 if n == 0 else ends[n - 1] - wide(said, size), 700 - 14 * i, said, size)
            for i, row in enumerate(rows) for n, said in enumerate(map(str.strip, row.split("|"))) if said]


def cells(got: dict) -> list[list[str]]:
    return [re.split(r" {3,}", line.strip()) for line in got["table"].strip("\n").split("\n")]


# As Excel leaves them once the columns are as wide as what is in them: 3.75 points apart.
sheet = ["Item | 2024 | 2023 | 2022", "Cash | 75,497 | 48,991 | 84,913", "Stock | 28,317 | | 81,103", "Land | 61,727 | 95,640 | 73,847",
         "Loans | 48,564 | 25,560 | 79,208", "Fees | | 11,250 | 14,300"]
step = wide("75,497") + 3.75
fitted = read(columns(sheet, [72 + wide("Loans") + 3.75 + step * n for n in (1, 2, 3)]))["table"].strip("\n").split("\n")
for n, year in enumerate(("2024", "2023", "2022"), 1):
    ends_at = {line.index(said) + len(said) for line, row in zip(fitted, sheet) if (said := row.split("|")[n].strip())}
    assert len(ends_at) == 1, (year, fitted)
# Headings of two words, 12 points apart, as LaTeX and Word leave them: each stands over its own figures.
heads = ["Account | Fair value | Cost basis | Net income", "Bonds | 310 | (25) | 14", "Stocks | 95 | | 12", "Swaps | | (8) | 5", "Total | 405 | (33) | 31"]
ends = [72 + wide("Account") + 12 + wide("Fair value")]
ends += [ends[0] + 12 + wide("Cost basis"), ends[0] + 24 + wide("Cost basis") + wide("Net income")]
near = read(columns(heads, ends))["table"].strip("\n").split("\n")
for n, said in enumerate(("Fair value", "Cost basis", "Net income"), 1):
    end = near[0].index(said) + len(said)
    assert all(abs(line.rindex(f) + len(f) - end) < 5 for line, row in zip(near[1:], heads[1:]) if (f := row.split("|")[n].strip())), (said, near)
# An amount with a blank in it is one cell.
blanks = ["Item | 2024 | 2023", "Cash | 12 000 | 9 500", "Stock | 850 | 4 100", "Rent | 120 | 75", "Fees | 75 | 300", "Bank | 31 400 | - 500", "Total | 44 445 | 13 475"]
assert cells(read(columns(blanks, [260, 340], 10))) == [[c.strip() for c in row.split("|")] for row in blanks]
# Dots that go right up to a figure don't pull it out of its column.
dotted = []
for i, (label, a, b) in enumerate([("Cash", "12,000", "9,500"), ("Fees", "75", "300"), ("Loans", "31,400", "20,100"), ("Rent", "1,120", "75"), ("Total", "21,295", "14,825")]):
    x, till = 72 + wide(label), 330 - wide(a)
    dotted += [at(72, 700 - 15 * i, label + "." * int((till - x) / wide("."))), at(till, 700 - 15 * i, a), at(420 - wide(b), 700 - 15 * i, b)]
assert len({line.index(a) + len(a) for line, a in zip(read(*dotted)["table"].strip("\n").split("\n"), ("12,000", "75", "31,400", "1,120", "21,295"))}) == 1
# A table that the file has column by column, with words in three of its columns.
by_column = list(zip("Cash Rent Fees Stock Loans Wages Taxes Bonds Goodwill Patents Land Sales Returns".split(),
                     "Asset Expense Revenue Asset Debt Expense Expense Debt Asset Asset Asset Revenue Contra".split(),
                     "Debit Debit Credit Debit Credit Debit Debit Credit Debit Debit Debit Credit Debit".split(),
                     [f"{n * 7 + 3},{(n * 137) % 900 + 100}" for n in range(13)]))
drawn = [at(x if n < 3 else 480 - wide(row[n]), 700 - 15 * i, row[n]) for n, x in enumerate((72, 180, 290, 0)) for i, row in enumerate(by_column)]
assert words(read(*drawn)["table"]) == [list(row) for row in by_column], read(*drawn)["table"]


def raised(*parts: tuple[str, float, float]) -> str:
    """One line of these (said, size, how far above the line), each right behind the one before."""
    x, ops = 72.0, []
    for said, size, above in parts:
        ops.append(at(x, 700 + above, said, size))
        x += wide(said, size)
    return read(*ops)["text"].strip()


for parts, want in [
    ((("1", 6, 3), ("2023 figures were restated.", 8, 0)), "1 2023 figures were restated."),  # a footnote's number, then its text
    ((("log", 11, 0), ("2", 7, -3), ("8 = 3", 11, 0)), "log_2 8 = 3"), ((("H", 11, 0), ("2", 7, -3), ("O", 11, 0)), "H_2O"),
    ((("Losses doubled in 2019", 11, 0), ("12,14,17,22,25", 7, 4)), "Losses doubled in 2019^12,14,17,22,25")]:
    assert raised(*parts) == want, (want, raised(*parts))
tight = "The matching principle requires that an entity report expenses in the same period".split()
stamped = read(f"BT /F1 10 Tf 72 700 Td [{' -195 '.join(f'({word})' for word in tight)}] TJ ET", at(72, 40, "Downloaded on 25 December 2024", 7))
assert stamped["text"].split("\n")[0].split() == tight, stamped["text"]
# What a browser draws half-transparent is a drawing of its own; in the size of the page it is part of the page.
for turned in (".75 0 0 -.75 0 792 cm", "1 0 0 -1 0 792 cm", ""):
    up = -1 if turned else 1
    say = lambda x, y, said, up=up: f"BT /F1 11 Tf 1 0 0 {up} {x} {y} Tm ({said}) Tj ET"  # noqa: E731
    got = placed([say(72, 116, "Rent")], turned, say(72, 100, "Cash"), say(300, 100, "12,000"), "q /S0 Do Q", say(300, 116, "3,400"), say(72, 132, "Fees"), say(300, 132, "950"))
    assert "Rent 3,400" in got["text"].split("\n"), (turned, got["text"])
print("ok  columns near to each other, amounts with blanks, small figures beside large ones, and pale lines come out as printed")

# --- Pages that no program should make -----------------------------------------------------------------------------
three = lambda size: [at(x, 700 - 16 * i, said, size) for i in range(40) for x, said in ((72, "Cash"), (300, f"{i},000"), (400, f"1{i},500"))]  # noqa: E731
r = random.Random(1)
for name, ops in {
    "type as small as dust": [op.replace("0.5 Tf", "0.00001 Tf") for op in three(0.5)],
    "type as large as a house": three(5000), "type of no size": three(0),
    "one letter 3,000 times": [at(100, 100, "A")] * 3000 + three(11),
    "one word 400 times, painted over each time": [at(100, 100, "12,000 Cash") + " 0 0 1 1 re f"] * 400 + three(11),
    "words all over the place": [at(r.randint(0, 600), r.randint(0, 780), f"some words here {n}", 5) for n in range(600)],
    "each word turned another way": [f"BT /F1 9 Tf {math.cos(n):.4f} {math.sin(n):.4f} {-math.sin(n):.4f} {math.cos(n):.4f} "
                                     f"{r.randint(0, 600)} {r.randint(0, 780)} Tm ({n},000) Tj ET" for n in range(500)],
    "a place that is none": ["BT /F1 nan Tf 1 0 0 1 inf nan Tm (Cash 12,000) Tj ET", *three(11)],
    "a line that goes on and on": [at(20, 700, " ".join(f"{n},000" for n in range(8000)), 6)],
}.items():
    t0, got = time.time(), read(*ops)
    assert time.time() - t0 < 20, f"{name}: {time.time() - t0:.0f} s"
    assert len(got.get("table", "")) <= 10 * len(got["text"]) + 2000, (name, len(got["table"]), len(got["text"]))


def each_in_every_other(picture: bool, w, resources) -> None:
    """80 drawings that all have each other in them, as Scribus writes them; and a picture in one of them, maybe."""
    every, image = DictionaryObject(), DecodedStreamObject()
    image.update(as_pdf({"/Type": "/XObject", "/Subtype": "/Image", "/Width": 200, "/Height": 200 if picture else 2}))
    image = w._add_object(image)
    for n in range(80):
        stream = DecodedStreamObject()
        stream.set_data(b"q Q")
        stream.update(as_pdf({"/Type": "/XObject", "/Subtype": "/Form", "/Resources": {"/XObject": every if n else {"/Im0": image}}}))
        every[NameObject(f"/S{n}")] = w._add_object(stream)
    resources[NameObject("/XObject")] = every


for picture in (False, True):
    t0, got = time.time(), altered(partial(each_in_every_other, picture), "/S1 Do")
    assert time.time() - t0 < 10 and got.get("picture", False) == picture, (picture, got, time.time() - t0)
print("ok  pages that no program should make are read in a moment too")
print("PDF page tests passed.")
