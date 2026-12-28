"""Offline checks for reading files of every kind the app takes (no API calls). All of them are made up here.

- text in any of the usual encodings, with no blank lines in it, or as a recording's subtitles
- tables: Excel, CSV with semicolons, a sheet with one stray cell a million rows down
- Word, PowerPoint, EPUB and web pages: headings, lists, notes, formulas, tables, the order things are shown in
- traps (zip bombs, XML entities) and damaged files of every kind: turned down in words, never an error in the program
- a page of a PDF that can't be read costs that page alone, even when it ends the process that reads it

    .venv\\Scripts\\python tests\\kinds_test.py
"""

import io
import json
import os
import random
import re
import sys
import tempfile
import time
import tracemalloc
import zipfile
from datetime import date, timedelta
from pathlib import Path

import openpyxl
import pypdf
from pypdf.generic import DecodedStreamObject, NameObject

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from pdf_maker import contents, lines, make_pdf, packed  # noqa: E402
from tutor import extract, kinds, office  # noqa: E402
from tutor.text import PAGE_CHARS, Unreadable  # noqa: E402

tmp = Path(tempfile.mkdtemp())


def read(name: str, data: bytes | str) -> dict:
    path = tmp / f"file{Path(name).suffix}"
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    return kinds.gather(kinds.read(path, name))


def refused(name: str, data: bytes | str) -> Unreadable:
    try:
        got = read(name, data)
    except Unreadable as e:
        return e
    raise AssertionError(f"{name} was read: {str(got)[:300]}")


def headings(got: dict) -> list[tuple]:
    return [(e["l"], e["t"], e["p"]) for e in got.get("outline", [])]


def zipped(parts: dict[str, str | bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in parts.items():
            z.writestr(name, data)
    return out.getvalue()


# --- Text ---------------------------------------------------------------------------------------------------------
SAID = "Café accounts – the crème of 5 € “ledgers”"
for coding in ("utf-8", "utf-8-sig", "utf-16", "utf-16-le", "cp1252"):
    data = SAID.encode(coding) if coding != "utf-16-le" else b"\xff\xfe" + SAID.encode(coding)
    assert read("Notes.txt", data)["pages"] == [SAID], (coding, read("Notes.txt", data))
assert read("Notes.txt", SAID.encode("cp1252")).get("guessed") and not read("Notes.txt", SAID.encode()).get("guessed")

words = [f"word{i}" for i in range(12_000)]
got = read("Recording.txt", " ".join(words))["pages"]
assert len(got) > 20 and max(map(len, got)) <= PAGE_CHARS and " ".join(got).split() == words, "no blank line, nothing lost"
got = read("Lines.txt", "\n".join(f"Line {i} of the minutes" for i in range(2_000)))["pages"]
assert max(map(len, got)) <= PAGE_CHARS and all(p.startswith("Line ") for p in got), "cut between lines, not inside them"

got = read("Lecture.md", "# Leases\n\nText.\n\n```\n# only code\n```\n\nBonds\n=====\n\n## At a discount ##\n\nMore." + "\n\nFiller text." * 400)
assert headings(got) == [(1, "Leases", 1), (1, "Bonds", 1), (2, "At a discount", 1)] and len(got["pages"]) == 2, headings(got)
assert "# only code" in got["pages"][0] and "## At a discount" in got["pages"][0], got["pages"][0][:300]
assert headings(read("Notes.md", "# **Key terms**\n\nText.\n\n# C#\n\n# Closed #")) == [(1, "Key terms", 1), (1, "C#", 1), (1, "Closed", 1)]
assert headings(read("Notes.md", "```total = 1```\n\n# After it")) == [(1, "After it", 1)], "that is code in one line, and closed"
# A table that is longer than a page has its head on each of them.
rows = [f"| {n} | Northwind Repairs pays the rent of shop {n} | {n * 100} |" for n in range(1, 201)]
got = read("Rents.md", "\n".join(["# Rents", "", "| No | What | Sum |", "|----|:-----|----:|", *rows, "", "After it."]))["pages"]
assert len(got) > 2 and all("| No | What | Sum |\n|----|:-----|----:|\n| " in page for page in got), [page[:80] for page in got]
assert [line for page in got for line in page.split("\n") if "Northwind" in line] == rows and max(map(len, got)) <= PAGE_CHARS + 20
# So is what stands between ``` closed and opened again where a page ends in it. (A mark that nothing closes opens nothing.)
code = "\n\n".join(f"# step {n}\ntotal = total + {n}" for n in range(1, 200))
got = read("Steps.md", f"# Steps\n\nBefore it.\n\n```python\n{code}\n```\n\nAfter it.\n\n~~~\nnot closed")["pages"]
assert len(got) > 2 and all(page.startswith("```python\n") for page in got[1:]) and all(p.endswith("\n```") for p in got[:-1]), got
assert "\n```\n\nAfter it.\n\n~~~\nnot closed" in got[-1] and got[0].startswith("# Steps\n\nBefore it.\n\n```python\n"), got[-1]
assert "".join("".join(got).replace("```python", "").replace("```", "").split()).count("total+") == 199
assert read("Data.json", '{"cash": 120, "bank": {"open": 5}}')["pages"][0].count("\n") >= 4, "one long line is laid out"
assert read("Data.json", '{"cash": 120, ')["pages"] == ['{"cash": 120,'], "it needn't be right to be read"
vtt = "WEBVTT\n\n1\n00:00:01.000 --> 00:00:03.000\n<v Ana>Accruals come first.\n\n2\n00:00:03.000 --> 00:00:05.000\n" \
      "<v Ana>Then the cash.\n\n3\n01:02:03.000 --> 01:02:05.000\n<v Ben>Why?\n\n4\n01:02:05.000 --> 01:02:06.000\n<v Ben>Why?\n"
assert read("Class.vtt", vtt)["pages"] == ["[00:01] Ana: Accruals come first. Then the cash.\n\n[1:02:03] Ben: Why?"], read("Class.vtt", vtt)
srt = "1\n00:00:01,000 --> 00:00:03,000\nOne thing\n\n2\n00:00:03,000 --> 00:00:05,000\nand another.\n"
assert read("Class.srt", srt)["pages"] == ["[00:01] One thing and another."], read("Class.srt", srt)
srt += "\n3\n00:00:05,000 --> 00:00:07,000\nThe balance is\n\n4\n00:00:07,000 --> 00:00:08,000\n1200\n\n5\n00:00:08,000 --> 00:00:09,000\nat the end.\n"
assert read("Class.srt", srt)["pages"] == ["[00:01] One thing and another. The balance is 1200 at the end."], "a number that is said"
assert read("Notes.txt", "Приход и расход".encode("utf-16-le"))["pages"] == ["Приход и расход"], "without its mark"
t = time.monotonic()
for name, line in (("Rows.md", "# " + "#" * 60_000 + "x"), ("Tags.srt", "00:00:01,000 --> 00:00:03,000\n" + "<" * 60_000 + "x"),
                   ("Voices.vtt", "00:00:01.000 --> 00:00:03.000\n" + "<v." * 20_000), ("Data.html", "<p>" + "QmFz" * 15_000)):
    assert "".join(read(name, line)["pages"]).count(line[-2:]) >= 1, name
assert sum(map(len, read("Nested.json", "[" * 900 + "]" * 900)["pages"])) < 6_000, "it doesn't grow with every list inside another"
assert time.monotonic() - t < 20, "one endless line doesn't hold the server up"
for data in (bytes(range(256)) * 20, b"\x89PNG\r\n\x1a\n" + bytes(range(1, 30)) * 20, b"MZ\0\0" * 300):
    assert "isn't a text file" in str(refused("Notes.txt", data))
print("ok  text: encodings, no blank lines, Markdown, JSON, subtitles")

# --- Tables -------------------------------------------------------------------------------------------------------
rows = [["Date", "Account", "Amount"], *([f"2025-03-{i % 28 + 1:02}", f"Account {i}", f"{i},50"] for i in range(100))]
semicolons = "\r\n".join(";".join(r) for r in rows)
got = read("Ledger.csv", "\ufeff" + semicolons)
assert got["kind"] == "table" and len(got["pages"]) == 3 and "| 2025-03-08 | Account 7 | 7,50 |" in got["pages"][0], got["pages"][0][:300]
assert all(p.startswith("| Date | Account | Amount |\n|---|---|---|\n") for p in got["pages"]), "every page has the heading row"
assert read("Ledger.csv", semicolons.replace(";", ","))["pages"][0].count("| 7 | 50 |") == 1
assert read("Ledger.tsv", "Name\tNote\nCash\tsays \"yes\", he\n")["pages"][0].endswith('| Cash | says "yes", he |')
assert read("Comma.csv", 'Account,Note\nCash,"one, two; three"\nBank,four\n')["pages"][0].endswith("| Cash | one, two; three |\n| Bank | four |")

book = openpyxl.Workbook()
sheet = book.active
sheet.title = "Trial balance"
sheet.append(["Thayer Co., March"])
sheet.append(["Account", "Debit", "Credit", "On"])
sheet.append(["Cash", 1200.0, None, date(2025, 3, 31)])
sheet.append(["Rent | paid", 0.1 + 0.2, None, None])
other = book.create_sheet("Aged")
other.append(["Customer", "Days"])
other.append(["Northwind Repairs", 45])
book.create_sheet("Secret").append(["not", "shown"])
book["Secret"].sheet_state = "hidden"
out = io.BytesIO()
book.save(out)
SMALL_BOOK = out.getvalue()
other.cell(row=1_048_576, column=16_384, value="stray")
out = io.BytesIO()
book.save(out)
WORKBOOK = out.getvalue()
t = time.monotonic()
got = read("Books.xlsx", WORKBOOK)
assert len(WORKBOOK) < 12_000 and time.monotonic() - t < 20, "one stray cell makes a sheet a million rows long"
assert got["kind"] == "table" and headings(got) == [(1, "Trial balance", 1), (1, "Aged", 2)], (got["kind"], headings(got))
assert got["pages"][0] == ("# Trial balance\n\nThayer Co., March\n\n| Account | Debit | Credit | On |\n|---|---|---|---|\n"
                           "| Cash | 1200 |  | 2025-03-31 |\n| Rent \\| paid | 0.3 |  |  |"), got["pages"][0]
assert got["pages"][1].endswith("| Customer | Days |\n|---|---|\n| Northwind Repairs | 45 |") and "shown" not in "".join(got["pages"])
# A long cell is all there: the explanations of a bank of questions, say. In a table with no heading row the first one is
# repeated on every page, but not at length.
long = "Rent paid in advance is an asset until its month has come. " * 30 + "That is why it is C."
got = read("Bank.csv", "No,Question,Why\n" + "".join(f'{n},What is prepaid rent?,"{n}: {long}"\n' for n in range(1, 8)))["pages"]
assert [n for n in range(1, 8) if f"| {n}: {long} |" in "\n".join(got)] == [*range(1, 8)] and len(got) > 3, [p[-200:] for p in got]
got = read("Bank.csv", "".join(f'{n},"{n}: {long}"\n' for n in range(1, 8)))["pages"]
assert [n for n in range(1, 8) if f"| {n}: {long} |" in "\n".join(got)] == [*range(1, 8)], [p[-200:] for p in got]
assert "\n".join(got).count("| 1: Rent paid") == len(got) + 1 and len("".join(got)) < 9 * len(long) + 600 * len(got), len("".join(got))
# A schedule that has a column for each of 70 months: what is left out of it is said.
wide = [["Lease", *(f"Month {n}" for n in range(1, 71))], ["Harbour Street", *range(1001, 1071)]]
sheet = (book := openpyxl.Workbook()).active
for row in wide:
    sheet.append(row)
book.save(out := io.BytesIO())
for name, data in (("Wide.csv", "\n".join(",".join(map(str, row)) for row in wide)), ("Wide.xlsx", out.getvalue())):
    got = read(name, data)
    assert "Month 59 |" in got["pages"][0] and "Month 60" not in got["pages"][0], got["pages"][0]
    assert got["note"] == "Only the first 60 columns of a sheet are kept.", (name, got["note"])
for name, data in (("Books.xlsx", WORKBOOK), ("Even.csv", ",".join("a" * 60) + "\n" + ",".join("b" * 60) + ",,\n")):
    assert not read(name, data).get("note"), name
# An amount keeps its cents, however large it is. A share that was worked out needn't come with all its figures.
for value, shown in ((123456789.12, "123456789.12"), (12345678901.55, "12345678901.55"), (-98765432.1, "-98765432.1"),
                     (1 / 3, "0.3333333333"), (2.5e-7, "2.5e-07"), (1e20, "1e+20")):
    assert kinds._cell(value) == shown, (value, kinds._cell(value))
# What is in a workbook is read the way it shows it, for so it is asked for: "5.25%", "$1,932.80", and a column for January.
sheet = (book := openpyxl.Workbook()).active
FORMS = '_("$"* #,##0.00_);[Red]\\("$"#,##0.00\\);_("$"* "-"??_)', "0.00%", "[h]:mm:ss", "mmm\\-yy"
for row in ((1932.80146, 0.0525, timedelta(hours=30, minutes=5), date(2026, 1, 1)), (-99.9, 1, timedelta(seconds=450)), (1.005,)):
    sheet.append(row)
    for one, form in zip(sheet[sheet.max_row], FORMS):
        one.number_format = form
book.save(out := io.BytesIO())
got = read("Loan.xlsx", out.getvalue())["pages"]
assert got == ["# Sheet\n\n| 1,932.80 | 5.25% | 30:05:00 | Jan 2026 |\n|---|---|---|---|\n"
               "| -99.90 | 100.00% | 0:07:30 |  |\n| 1.01 |  |  |  |"], got
with zipfile.ZipFile(out) as z:  # where the part that has the formats is gone, they are read the way they are kept
    got = read("Loan.xlsx", zipped({name: z.read(name) for name in z.namelist() if name != "xl/styles.xml"}))["pages"]
assert "| 1932.80146 | 0.0525 |" in got[0], got
print("ok  tables: semicolons, Excel, a heading row on every page, a stray far cell")

# --- Word ---------------------------------------------------------------------------------------------------------
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RELS = '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{}</Relationships>'


def link(rid: str, kind: str, target: str, more: str = "") -> str:
    return f'<Relationship Id="{rid}" Type="{REL}/{kind}" Target="{target}" {more}/>'


def p(text: str = "", style: str = "", props: str = "", raw: str = "") -> str:
    style = f'<w:pStyle w:val="{style}"/>' if style else ""
    return f'<w:p><w:pPr>{style}{props}</w:pPr>{f"<w:r><w:t>{text}</w:t></w:r>" if text else ""}{raw}</w:p>'


def cell(text: str, props: str = "") -> str:
    return f"<w:tc><w:tcPr>{props}</w:tcPr>{p(text)}</w:tc>"


LIST = '<w:numPr><w:ilvl w:val="{}"/><w:numId w:val="1"/></w:numPr>'
M = 'xmlns:m="http://schemas.openxmlformats.org/officeDocument/2006/math"'
BODY = "".join([
    p("Closing the books", "Titel"), p("The month end", "berschrift1"), p("Reconcile the bank.", props=LIST.format(0)),
    p("Match each line.", props=LIST.format(1)), p("Chase what is left.", props=LIST.format(1)), p("Post accruals.", props=LIST.format(0)),
    p("Rates", "berschrift2"),
    p("Interest is", raw=f'<m:oMath {M}><m:f><m:num><m:r><m:t>r</m:t></m:r></m:num><m:den><m:r><m:t>12</m:t></m:r></m:den></m:f>'
                         f'<m:sSup><m:e><m:r><m:t>x</m:t></m:r></m:e><m:sup><m:r><m:t>2</m:t></m:r></m:sup></m:sSup></m:oMath>'),
    p("Depreciate it", raw='<w:r><w:footnoteReference w:id="2"/></w:r><w:del><w:r><w:delText>never</w:delText></w:r></w:del>'
                           '<w:r><w:rPr><w:vanish/></w:rPr><w:t>, says the key, and never</w:t></w:r>'),
    f'<w:tbl><w:tr>{cell("Account")}{cell("Debit")}</w:tr><w:tr>{cell("Cash")}{cell("120")}</w:tr></w:tbl>',
    p("The next month", "berschrift1", props="<w:pageBreakBefore/>"), p("It starts again."),
])
AGAIN = '<w:r><w:footnoteReference w:id="2"/></w:r>'  # a note that refers to itself
DOCX = {
    "[Content_Types].xml": "<Types/>", "_rels/.rels": RELS.format(link("r1", "officeDocument", "word/document.xml")),
    "word/_rels/document.xml.rels": RELS.format(link("r2", "styles", "styles.xml") + link("r3", "numbering", "numbering.xml")
                                                + link("r4", "footnotes", "footnotes.xml")),
    "word/document.xml": f"<w:document {W}><w:body>{BODY}</w:body></w:document>",
    "word/styles.xml": f'<w:styles {W}>' + "".join(
        f'<w:style w:styleId="{i}"><w:name w:val="{n}"/></w:style>'
        for i, n in (("Titel", "Title"), ("berschrift1", "heading 1"), ("berschrift2", "heading 2"))) + "</w:styles>",
    "word/numbering.xml": f'<w:numbering {W}><w:abstractNum w:abstractNumId="7">'
                          '<w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="decimal"/><w:lvlText w:val="%1."/></w:lvl>'
                          '<w:lvl w:ilvl="1"><w:start w:val="1"/><w:numFmt w:val="lowerLetter"/><w:lvlText w:val="%2)"/></w:lvl>'
                          '</w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="7"/></w:num></w:numbering>',
    "word/footnotes.xml": f'<w:footnotes {W}><w:footnote w:id="2">{p("Unless it is land.", raw=AGAIN)}</w:footnote></w:footnotes>',
}
got = read("Closing.docx", zipped(DOCX))
assert headings(got) == [(1, "Closing the books", 1), (1, "The month end", 1), (2, "Rates", 1), (1, "The next month", 2)], headings(got)
first = got["pages"][0]
assert "1. Reconcile the bank.\n\na) Match each line.\n\nb) Chase what is left.\n\n2. Post accruals." in first, first
assert "Interest is(r/12)x^2" in first, first
assert "Depreciate it [note 1]\n\n[note 1] Unless it is land." in first and "never" not in first, first
assert first.endswith("| Account | Debit |\n|---|---|\n| Cash | 120 |") and got["pages"][1] == "# The next month\n\nIt starts again.", got["pages"]
# A formula on one line can't be read as another: not 51/2 for five and a half, nor x for the mean of x.
def part(tag: str, settings: str = "", **inside: str) -> str:
    return f"<m:{tag}><m:{tag}Pr>{settings}</m:{tag}Pr>" + "".join(f"<m:{k}>{v}</m:{k}>" for k, v in inside.items()) + f"</m:{tag}>"


def run(text: str) -> str:
    return f"<m:r><m:t>{text}</m:t></m:r>"


x_n, half = part("sSub", e=run("x"), sub=run("n")), part("f", num=run("1"), den=run("2"))
formulas = {
    "x=(-b±sqrt(D))/(2a)": run("x=") + part("f", num=run("-b±") + part("rad", deg="", e=run("D")), den=run("2a")),
    "5 1/2=(1/2)a": run("5") + half + run("=") + half + run("a"),
    "x_n x_n^2": x_n + part("sSubSup", e=run("x"), sub=run("n"), sup=run("2")),
    "x̄=(∑ x)/n": part("acc", '<m:chr m:val="\u0305"/>', e=run("x")) + run("=")
    + part("f", num=part("nary", '<m:chr m:val="∑"/>', e=run("x")), den=run("n")),
    "2 sin x": run("2") + part("func", fName=run("sin"), e=run("x")),
    "P(A|B)": run("P") + part("d", e=run("A") + "</m:e><m:e>" + run("B")),
    "(n choose k)": part("d", e=part("f", '<m:type m:val="noBar"/>', num=run("n"), den=run("k"))),
    "{x=1; y=2": part("d", '<m:begChr m:val="{"/><m:endChr m:val=""/>', e="<m:eqArr>" + "".join(
        f"<m:e>{run(line)}</m:e>" for line in ("x&amp;=1", "y&amp;=2")) + "</m:eqArr>"),
}
body = "".join(p(raw=f"<m:oMath {M}>{formula}</m:oMath>") for formula in formulas.values())
got = read("Formulas.docx", zipped({**DOCX, "word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>"}))["pages"]
assert got[0].split("\n\n") == list(formulas), got
# Notes are counted on through the document, and one in a box around a paragraph is there once.
noted = '<w:r><w:footnoteReference w:id="{}"/></w:r>'
body = "".join([p("Count it.", raw=noted.format(2)), f"<w:tbl><w:tr><w:tc>{p('Check it.', raw=noted.format(3))}</w:tc></w:tr></w:tbl>",
                p("Rest.", raw='<w:r><w:endnoteReference w:id="2"/></w:r>')])
notes = f'<w:footnotes {W}>' + "".join(f'<w:footnote w:id="{n}">{p(t)}</w:footnote>' for n, t in ((2, "Twice."), (3, "By year."))) + "</w:footnotes>"
ends = f'<w:endnotes {W}><w:endnote w:id="2">{p("Well earned.")}</w:endnote></w:endnotes>'
rels = DOCX["word/_rels/document.xml.rels"].replace("</Relationships>", link("r5", "endnotes", "endnotes.xml") + "</Relationships>")
got = read("Notes.docx", zipped({**DOCX, "word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>",
                                 "word/footnotes.xml": notes, "word/endnotes.xml": ends, "word/_rels/document.xml.rels": rels}))
assert got["pages"] == ["Count it. [note 1]\n\n[note 1] Twice.\n\nCheck it. [note 2]\n\n[note 2] By year.\n\n"
                        "Rest. [endnote 1]\n\n[endnote 1] Well earned."], got["pages"]
# The numbers of a list go on through a table, also where a cell has nothing else in it, and through an empty line.
one = LIST.format(0)
steps = "".join(f"<w:tr><w:tc>{p(props=one)}</w:tc>{cell(says)}</w:tr>" for says in ("Rule off.", "Post it."))
steps = "".join([
    p("Count the cash.", props=one), f"<w:tbl><w:tr>{cell('No')}{cell('Step')}</w:tr>{steps}</w:tbl>",
    f"<w:tbl><w:tr><w:tc>{p('Check it.', props=one)}</w:tc></w:tr></w:tbl>", p(props=one), p("File it.", props=one)])
got = read("Steps.docx", zipped({**DOCX, "word/document.xml": f"<w:document {W}><w:body>{steps}</w:body></w:document>"}))
assert got["pages"] == ["1. Count the cash.\n\n| No | Step |\n|---|---|\n| 2. | Rule off. |\n| 3. | Post it. |\n\n4. Check it.\n\n"
                        "6. File it."], got["pages"]
# Accounts side by side are tables in another one, which only holds them in their places: each keeps its two sides.
sides = "".join("<w:tc><w:tbl><w:tr>{}{}</w:tr><w:tr>{}{}</w:tr></w:tbl><w:p/></w:tc>".format(*map(cell, says))
                for says in (("Cash", "Credit", "900", "250"), ("Rent", "Credit", "250", "")))
sides = f"<w:document {W}><w:body><w:tbl><w:tr>{sides}</w:tr></w:tbl></w:body></w:document>"
got = read("Accounts.docx", zipped({**DOCX, "word/document.xml": sides}))
assert got["pages"] == ["| Cash | Credit |\n|---|---|\n| 900 | 250 |\n\n| Rent | Credit |\n|---|---|\n| 250 |  |"], got["pages"]

# --- PowerPoint ---------------------------------------------------------------------------------------------------
P = ('xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
     f'xmlns:r="{REL}"')


def shape(kind: str, *said: str) -> str:
    paragraphs = "".join(f'<a:p><a:pPr lvl="{len(s) - len(s.lstrip("-"))}"/><a:r><a:t>{s.lstrip("-")}</a:t></a:r></a:p>' for s in said)
    return f'<p:sp><p:nvSpPr><p:nvPr><p:ph type="{kind}"/></p:nvPr></p:nvSpPr><p:txBody>{paragraphs}</p:txBody></p:sp>'


def slide(*shapes: str) -> str:
    return f"<p:sld {P}><p:cSld><p:spTree>{''.join(shapes)}</p:spTree></p:cSld></p:sld>"


FRAME = ('<p:graphicFrame><a:graphic><a:graphicData><a:tbl>' + "".join(
    f"<a:tr>{''.join(f'<a:tc><a:txBody><a:p><a:r><a:t>{c}</a:t></a:r></a:p></a:txBody></a:tc>' for c in r)}</a:tr>"
    for r in (("Asset", "Life"), ("Van", "5 years"))) + "</a:tbl></a:graphicData></a:graphic></p:graphicFrame>")
PPTX = {
    "[Content_Types].xml": "<Types/>", "_rels/.rels": RELS.format(link("r1", "officeDocument", "ppt/presentation.xml")),
    "ppt/presentation.xml": f'<p:presentation {P}><p:sldIdLst><p:sldId id="256" r:id="rB"/><p:sldId id="257" r:id="rA"/>'
                            '<p:sldId id="258" r:id="rC"/><p:sldId id="259" r:id="rD"/></p:sldIdLst></p:presentation>',
    "ppt/_rels/presentation.xml.rels": RELS.format(link("rA", "slide", "slides/slide1.xml") + link("rB", "slide", "slides/slide2.xml")
                                                   + link("rC", "slide", "slides/slide3.xml") + link("rD", "slide", "slides/slide4.xml")),
    "ppt/slides/slide1.xml": slide(shape("title", "Lives of assets"), FRAME, shape("sldNum", "2")),
    "ppt/slides/slide2.xml": slide(shape("ctrTitle", "Depreciation"), shape("body", "Spread the cost", "-over its life")),
    "ppt/slides/slide3.xml": slide(),
    "ppt/slides/slide4.xml": slide('<p:pic><p:nvPicPr><p:cNvPr id="4" name="Picture 3"/></p:nvPicPr><p:blipFill><a:blip r:embed="rI"/>'
                                   '</p:blipFill></p:pic>', shape("sldNum", "4")),
    "ppt/slides/_rels/slide2.xml.rels": RELS.format(link("n1", "notesSlide", "../notesSlides/notesSlide1.xml")),
    "ppt/notesSlides/notesSlide1.xml": f'<p:notes {P}><p:cSld><p:spTree>{shape("body", "Ask who owns a van.")}</p:spTree></p:cSld></p:notes>',
}
got = read("Week 5.pptx", zipped(PPTX))
assert got["pages"] == ["# Depreciation\n\nSpread the cost\n- over its life\n\nSpeaker notes: Ask who owns a van.",
                        "# Lives of assets\n\n| Asset | Life |\n|---|---|\n| Van | 5 years |", "", ""], got["pages"]
assert headings(got) == [(1, "Depreciation", 1), (1, "Lives of assets", 2)]
assert got["pictures"] == [4], (got["pictures"], "a slide that is only a picture isn't a blank one")
# A presentation that is parted in sections names its slides twice.
parted = ('<p:extLst><p:ext uri="{521415D9-36F7-43E2-AB2F-B90AF26B5E84}"><s:sectionLst '
          'xmlns:s="http://schemas.microsoft.com/office/powerpoint/2010/main"><s:section name="Assets"><s:sldIdLst><s:sldId id="256"/>'
          '<s:sldId id="257"/></s:sldIdLst></s:section></s:sectionLst></p:ext></p:extLst></p:presentation>')
in_sections = PPTX["ppt/presentation.xml"].replace("</p:presentation>", parted)
assert read("Week 6.pptx", zipped({**PPTX, "ppt/presentation.xml": in_sections}))["pages"] == got["pages"]
# What a diagram says is read, on a slide as in a Word file.
said = "".join(f'<d:pt><d:t><a:p><a:r><a:t>{step}</a:t></a:r></a:p></d:t></d:pt>' for step in ("Journal", "Ledger"))
model = f'<d:dataModel xmlns:d="http://schemas.openxmlformats.org/drawingml/2006/diagram" {P}><d:ptLst>{said}</d:ptLst></d:dataModel>'
frame = (f'<a:graphic {P}><a:graphicData><d:relIds xmlns:d="http://schemas.openxmlformats.org/drawingml/2006/diagram" r:dm="r9"/>'
         '</a:graphicData></a:graphic>')
got = read("Cycle.pptx", zipped({**PPTX, "ppt/slides/slide3.xml": slide(f"<p:graphicFrame>{frame}</p:graphicFrame>"), "ppt/diagrams/data1.xml": model,
                                 "ppt/slides/_rels/slide3.xml.rels": RELS.format(link("r9", "diagramData", "../diagrams/data1.xml"))}))
assert got["pages"][2] == "- Journal\n- Ledger", got["pages"]
body = p("The cycle", "Heading1", raw=f"<w:r><w:drawing>{frame}</w:drawing></w:r>") + p("And again.")
rels = DOCX["word/_rels/document.xml.rels"].replace("</Relationships>", link("r9", "diagramData", "diagrams/data1.xml") + "</Relationships>")
got = read("Cycle.docx", zipped({**DOCX, "word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>",
                                 "word/diagrams/data1.xml": model, "word/_rels/document.xml.rels": rels}))
assert got["pages"] == ["# The cycle\n\n- Journal\n- Ledger\n\nAnd again."], got["pages"]
# A power and an index are typed in the line, and aren't run into the number before them: not "3 × 108 m/s", nor "(1 + i)n".
said = (("Light goes 3 × 10", 0), ("8", 1), (" m/s, an atom is 10", 0), ("-", 1), ("10", 1), (" m wide. FV = PV (1 + i)", 0), ("n-1", 1), (", or (1 + i)", 0),
        ("n", 1), (". CO", 0), ("2", -1), (" is a gas. On the 1", 0), ("st", 1), (" of May,", 0), (" says a remark above the line.", 1))
wanted = ("Light goes 3 × 10^8 m/s, an atom is 10^-10 m wide. FV = PV (1 + i)^(n-1), or (1 + i)^n. CO_2 is a gas. On the 1st of May, "
          "says a remark above the line.")
runs = "".join(f'<w:r><w:rPr><w:vertAlign w:val="{("baseline", "superscript", "subscript")[up]}"/></w:rPr><w:t>{t}</w:t></w:r>' for t, up in said)
got = read("Light.docx", zipped({**DOCX, "word/document.xml": f"<w:document {W}><w:body>{p(raw=runs)}</w:body></w:document>"}))["pages"]
assert got == [wanted], got
runs = "".join(f'<a:r><a:rPr baseline="{(0, 30000, -25000)[up]}"/><a:t>{t}</a:t></a:r>' for t, up in said)
drawn = slide(shape("title", "Light"), shape("body", "x").replace("<a:r><a:t>x</a:t></a:r>", runs))
got = read("Light.pptx", zipped({**PPTX, "ppt/slides/slide1.xml": drawn}))["pages"][1]
assert got == f"# Light\n\n{wanted}", got
marked = "".join((t, f"<sup>{t}</sup>", f"<sub>{t}</sub>")[up] for t, up in said)
they = ("<p>So M<sup>r.</sup> and M<sup>rs</sup> Lane say in N<sup>o</sup> 5.<sup><a href='#n'>[1]</a></sup> It is "
        "5<sup>1</sup>&frasl;<sub>2</sub>%, or <sup>2</sup>/<sub>3</sub> of x<sup>(i)</sup>.</p>")
got = read("Light.html", f"<html><body><p>{marked}</p>{they}</body></html>")["pages"]
assert got == [f"{wanted}\n\nSo Mr. and Mrs Lane say in No 5.[1] It is 5 1/2%, or 2/3 of x^(i)."], got
# The arrow that Word and PowerPoint make of "-->", and the tick in a key to the answers, are numbers in a font of signs.
def sign(number: str, font: str = "Wingdings") -> str:
    return f'<w:r><w:sym w:font="{font}" w:char="{number}"/></w:r>'


runs = sign("F062", "Symbol") + sign("F0A3", "Symbol") + sign("F031", "Symbol") + sign("F028") + sign("")
body = "".join([p("Fees", raw=sign("F0E0") + "<w:r><w:t>equity</w:t></w:r>"), p("If ", raw=runs), "<w:tbl>", *(
    f"<w:tr>{cell(side)}<w:tc>{p(raw=sign(tick))}</w:tc></w:tr>" for side, tick in (("Debit", "F0FC"), ("Credit", "f0fb"))), "</w:tbl>"])
got = read("Signs.docx", zipped({**DOCX, "word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>"}))["pages"]
assert got == ["Fees→equity\n\nIf β≤1\n\n| Debit | ✓ |\n|---|---|\n| Credit | ✗ |"], got
in_signs = '<a:r><a:rPr><a:sym typeface="Wingdings"/></a:rPr>'
drawn = slide(shape("body", "Fees \uf0e0 equity", "à", "\uf0fc", "Le prix à payer", "\uf028").replace("<a:r>", in_signs))
got = read("Signs.pptx", zipped({**PPTX, "ppt/slides/slide1.xml": drawn}))["pages"][1]
assert got == "Fees → equity\n→\n✓\nLe prix à payer\n\uf028", ascii(got)
print("ok  Word and PowerPoint: headings, lists, notes, a formula, tables, slides in the order they are shown")

# --- Web pages and books ------------------------------------------------------------------------------------------
HTML = """<!doctype html><html><head><title>Reversing entries</title><style>p {color: red}</style><script>var x = "no";</script></head>
<body><nav><a href="/">Home</a></nav><h1>Reversing <i>entries</i></h1><p>An accrual is reversed&nbsp;on the
first day&hellip;</p><ul><li>Wages<li>Interest</ul><table><tr><th>Day</th><th>Entry</th></tr><tr><td>1</td><td>Reverse</td></tr></table>
<h2>Why</h2><p>It saves work.<p hidden>secret</p></body></html>"""
got = read("Page.html", HTML)
assert got["pages"] == ["# Reversing entries\n\nAn accrual is reversed on the first day…\n\n- Wages\n- Interest\n\n"
                        "| Day | Entry |\n|---|---|\n| 1 | Reverse |\n\n## Why\n\nIt saves work."], got["pages"]
assert headings(got) == [(1, "Reversing entries", 1), (2, "Why", 1)]
assert read("Alt.htm", "<meta charset=windows-1252><p>Café".encode("cp1252"))["pages"] == ["Café"]
# A numbered list keeps its numbers, and the lists in it their place.
listed = ('<ol start="3"><li>What is rent?<ol type="A"><li>An asset<li>An expense</ol><li>What is cash?<ol style="list-style-type: '
          'lower-roman"><li>Money</ol></li><li value="9">Why?</ol><ul><li>One<ul><li>Two</li></ul></li><li>Three</ul><p>After it.')
assert read("Listed.html", listed)["pages"] == [
    "3. What is rent?\n  A. An asset\n  B. An expense\n4. What is cash?\n  i. Money\n9. Why?\n\n- One\n  - Two\n- Three\n\n"
    "After it."], read("Listed.html", listed)["pages"]
listed = ("<ol><li><p>Count the cash.</p><p>Twice.</p></li><li id=x>\n<p>Rule off.</ol><ol class=plain><li>4.1 Stock<li>(5) Rent</ol>"
          "<ol reversed><li>Ten<li>Nine</ol>")
assert read("Beside.html", listed)["pages"] == ["1. Count the cash.\n\nTwice.\n\n2. Rule off.\n\n4.1 Stock\n(5) Rent\n\n- Ten\n- Nine"], (
    read("Beside.html", listed)["pages"])
# Where cells are joined, across or down, what stands beside and below them stays in its column.
joined = ("<table><tr><th rowspan=2>Day<th colspan=2>March<th>April</tr><tr><th>Entry<th>Amount<th>Amount</tr><tr><td rowspan='3'>31"
          "<td>Wages<td>4,200<td></tr><tr><td>Rent<td>300<td>100</tr><tr><td>Cash</tr><tr><td>30<td>Fees<td>50<td>60</table>")
assert read("Joined.html", joined)["pages"][0].splitlines() == [
    "| Day | March | | April |", "|---|---|---|---|", "| | Entry | Amount | Amount |", "| 31 | Wages | 4,200 | |",
    "| | Rent | 300 | 100 |", "| | Cash | | |", "| 30 | Fees | 50 | 60 |"], read("Joined.html", joined)["pages"][0]
# A table that holds one is there to lay out the page, as on many an old one.
laid = "<table><tr><td>Lesson 3<td>After closing:<table><tr><th>Account<th>Debit<tr><td>Cash<td>50</table>No more.</table>"
assert read("Laid out.html", laid)["pages"] == [
    "Lesson 3\n\nAfter closing:\n\n| Account | Debit |\n|---|---|\n| Cash | 50 |\n\nNo more."], read("Laid out.html", laid)
# A formula keeps its fractions, powers and roots, is there once although it is given twice, and ends where its page goes on.
said = {
    "It is PV = FV/(1 + i)^n today.": "<p>It is <math><semantics><mrow><mi>PV</mi><mo>=</mo><mfrac><mi>FV</mi><msup><mrow><mo>(</mo><mn>1</mn>"
    "<mo>+</mo><mi>i</mi><mo>)</mo></mrow><mi>n</mi></msup></mfrac></mrow><annotation-xml><mi>PV</mi></annotation-xml></semantics></math> today.",
    "The root is\n\nsqrt(a ⋅ b)": "<p>The root is <m:math display=block><m:msqrt><m:mi>a</m:mi><m:mo>⋅</m:mo><m:mi>b</m:mi></m:msqrt></m:math>",
    "x = -5\ny = ∑_(t = 1)^n C_t": "<math display=block><mtable><mtr><mtd><mi>x</mi></mtd><mtd><mo>=</mo><mo>-</mo><mn>5</mn></mtd></mtr>"
    "<mtr><mtd><mi>y</mi></mtd><mtd><mo>=</mo><munderover><mo>∑</mo><mrow><mi>t</mi><mo>=</mo><mn>1</mn></mrow><mi>n</mi></munderover>"
    "<msub><mi>C</mi><mi>t</mi></msub></mtd></mtr></mtable></math>",
    "The mean x̄ is x + 1.": "<p>The mean <math><mover><mi>x</mi><mo>¯</mo></mover></math> is <math alttext='x + 1'></math>"
    "<img alt='x + 1' aria-hidden=true>.",
    "It is 5 1/2 of it.": "<p>It is <math><mn>5</mn><mfrac><mn>1</mn><mn>2</mn></mfrac> of it.", "After it.": "<p>After it."}
got = read("Formulas.html", "".join(said.values()))["pages"]
assert got == ["\n\n".join(said)], got


def epub(more: dict | None = None, contents: bool = True) -> bytes:
    chapter = "<html><body><h1>{}</h1>{}</body></html>".format
    long = "<p>" + "The clerk counts the coins again. " * 60 + "</p>"
    return zipped({
        "mimetype": "application/epub+zip",
        "META-INF/container.xml": '<container><rootfiles><rootfile full-path="OEBPS/book.opf"/></rootfiles></container>',
        "OEBPS/book.opf": '<package xmlns:dc="http://purl.org/dc/elements/1.1/"><metadata><dc:title>The Clerk</dc:title></metadata><manifest>'
                          '<item id="b" href="two.xhtml"/><item id="a" href="one%20first.xhtml"/>'
                          + '<item id="n" href="nav.xhtml" properties="nav"/>' * contents
                          + '</manifest><spine><itemref idref="a"/><itemref idref="b"/></spine></package>',
        "OEBPS/one first.xhtml": chapter("One", long + '<p id="mid">In the middle of it.</p>'), "OEBPS/two.xhtml": chapter("Two", long),
        "OEBPS/nav.xhtml": '<html><body><nav epub:type="toc"><ol><li><a href="one%20first.xhtml">I. The counting house</a><ol><li>'
                           '<a href="one%20first.xhtml#mid">The middle</a></li></ol></li><li><a href="two.xhtml">II. The coins</a></li></ol></nav>'
                           '<nav epub:type="landmarks"><ol><li><a href="two.xhtml">Start</a></li></ol></nav></body></html>',
        **(more or {})})


got = read("Clerk.epub", epub())
assert got["kind"] == "epub" and got["title"] == "The Clerk" and got["outline_from"] == "bookmarks" and len(got["pages"]) == 2, got
assert headings(got) == [(1, "I. The counting house", 1), (2, "The middle", 1), (1, "II. The coins", 2)], headings(got)
assert got["pages"][0].startswith("# One\n\nThe clerk") and "\x03" not in "".join(got["pages"])
assert headings(read("Clerk.epub", epub(contents=False))) == [(1, "One", 1), (1, "Two", 2)], "no contents page: its headings"
assert "copy-protected" in str(refused("Locked.epub", epub({"META-INF/rights.xml": "<rights/>"})))
print("ok  web pages and EPUB books")

# --- Kinds the app can't read, and files that aren't what they are called -----------------------------------------
for name, words_ in (("Essay.doc", "save it as .docx or PDF"), ("Deck.key", "In Keynote, export it"), ("Sheet.xls", "save it as .xlsx"),
                     ("Files.zip", "Unpack it first"), ("Lecture.mp3", "Add a transcript"), ("Photo.HEIC", "Save the picture as a PDF")):
    e = refused(name, b"anything")
    assert e.code == "kind" and words_ in str(e) and str(e).startswith("The app can't read ."), str(e)
assert read("Really a PDF.docx", make_pdf([lines(["A lease is a promise."])]))["kind"] == "pdf"
assert read("Really a PDF.txt", make_pdf([lines(["A lease is a promise."])]))["kind"] == "pdf"
assert read("File formats.md", "# File formats\n\nA PDF begins with %PDF-1.7.")["pages"] == ["# File formats\n\nA PDF begins with %PDF-1.7."]
assert read("Really Word.pptx", zipped(DOCX))["kind"] == "docx"
assert "needs a password, or an old version of Office" in str(refused("Locked.docx", b"\xd0\xcf\x11\xe0" + b"\0" * 600))
assert "you to sign in" in str(refused("Paper.pdf", "<!DOCTYPE html><html>Please sign in</html>"))
assert "sign in" in str(refused("Paper.docx", "<html>Please sign in</html>")) and refused("Paper.pdf", b"nothing like one").code == "damaged"

# --- Traps --------------------------------------------------------------------------------------------------------
bomb = zipped({**DOCX, "word/document.xml": b"<w:document>" + b" " * 60_000_000})
assert len(bomb) < 100_000
e = refused("Bomb.docx", bomb)
assert e.code == "too_big" and "unpacks to far more" in str(e), str(e)
most, office.MAX_ENTRY = office.MAX_ENTRY, 100  # an honest file, only longer than the app takes
e = refused("Long.docx", zipped(DOCX))
assert e.code == "too_long" and "more in this file than the app can read" in str(e), str(e)
office.MAX_ENTRY = most
liar = bytearray(bomb)  # says it is small
for where in (m.start() for m in re.finditer(re.escape((60_000_012).to_bytes(4, "little")), bytes(liar))):
    liar[where:where + 4] = (5_000).to_bytes(4, "little")
tracemalloc.start()
assert refused("Liar.docx", bytes(liar)).code == "damaged"
assert tracemalloc.get_traced_memory()[1] < 10_000_000, "no more of it is unpacked than it says there is"
tracemalloc.stop()


def document(body: str) -> bytes:
    return zipped({**DOCX, "word/document.xml": f"<w:document {W}><w:body>{body}</w:body></w:document>"})


wide = "<w:tbl><w:tr>" + cell("Cash", "<w:gridSpan w:val='2000000000'/>") + cell("120") + "</w:tr></w:tbl>"
assert "| Cash |" in read("Wide.docx", document(wide))["pages"][0]
laughs = '<!DOCTYPE d [<!ENTITY a "ha"><!ENTITY b "' + "&a;" * 10 + '">]>'
e = refused("Laughs.docx", zipped({**DOCX, "word/document.xml": f"{laughs}<w:document {W}><w:body>&b;</w:body></w:document>"}))
assert "definitions (XML entities)" in str(e), str(e)
assert "XML entities" in str(refused("Laughs.docx", zipped({**DOCX, "word/styles.xml": f"{laughs}<x/>".encode("utf-16")})))
parts = {n: zipfile.ZipFile(io.BytesIO(WORKBOOK)).read(n) for n in zipfile.ZipFile(io.BytesIO(WORKBOOK)).namelist()}
assert "XML entities" in str(refused("Laughs.xlsx", zipped({**parts, "xl/workbook.xml": laughs.encode() + parts["xl/workbook.xml"]})))
assert refused("Many.docx", zipped({n: d for n, d in DOCX.items() if n != "word/document.xml"})).code == "damaged"
assert refused("Deep.docx", document("<w:sdt>" * 20_000 + "</w:sdt>" * 20_000)).code
print("ok  traps are recognised: files that unpack to gigabytes, or say that they don't")

# --- Damaged files of every kind: words, never an error of the program --------------------------------------------
PDF = make_pdf([lines([f"Page {n}", "", f"Northwind Repairs books invoice {n}."]) for n in range(1, 6)])
SAMPLES = {"a.pdf": PDF, "a.docx": zipped(DOCX), "a.pptx": zipped(PPTX), "a.xlsx": SMALL_BOOK, "a.epub": epub(), "a.html": HTML.encode(),
           "a.csv": semicolons.encode(), "a.vtt": vtt.encode(), "a.json": b'{"a": [1, 2]}', "a.md": b"# One\n\nTwo."}
for name, whole in SAMPLES.items():
    if whole.startswith(b"PK"):  # a part that says it needs a newer kind of zip, which Python has an error of its own for
        at = whole.index(b"PK\x01\x02") + 6
        assert refused(name, whole[:at] + b"\x51" + whole[at + 1:]).code == "damaged"
dice, turned_down = random.Random(5), 0
for name, whole in SAMPLES.items():
    broken = [whole[:len(whole) * k // 7] for k in range(7)]
    for _ in range(25):
        piece = bytearray(whole)
        for _ in range(dice.choice((1, 4, 30))):
            piece[dice.randrange(len(piece))] = dice.randrange(256)
        broken.append(bytes(piece))
    if name[2:] in ("docx", "pptx", "xlsx", "epub"):  # and with one of its parts broken, or gone
        inside = zipfile.ZipFile(io.BytesIO(whole))
        parts = {n: inside.read(n) for n in inside.namelist()}
        for n, data in parts.items():
            broken += [zipped({**parts, n: data[:len(data) // 2]}), zipped({k: v for k, v in parts.items() if k != n}),
                       zipped({**parts, n: b"<a/>"}), zipped({**parts, n: re.sub(rb'"[^"]*"', b'"x"', data)})]
    for data in broken:
        try:
            read(name, data)
        except Unreadable as e:
            turned_down += 1
            assert re.match(r"(This|There|The app)\b.*\.$", str(e)) and e.code, str(e)
assert turned_down > 60
print(f"ok  {turned_down} damaged files were turned down in words, the rest read as far as they went")

# --- A PDF is read page by page -----------------------------------------------------------------------------------
w = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(PDF)))
odd = DecodedStreamObject()
odd.set_data(b"no such thing")
odd[NameObject("/Filter")] = NameObject("/NoSuchFilter")
w.pages[2][NameObject("/Contents")] = w._add_object(odd)
out = io.BytesIO()
w.write(out)
got = read("One bad page.pdf", out.getvalue())
assert got["damaged"] == [3] and len(got["pages"]) == 5 and "invoice 4" in got["pages"][3] and got["pages"][2] == "", got

# A page that comes out blank because it is damaged is marked too, and one that is blank on purpose isn't.
WORDS = contents(lines(["Northwind Repairs pays its rent on the first of the month."] * 20))
blank = [[], (packed(b""),), (packed(b"", lambda data: b""),), (packed(b"q Q"),), (packed(b"q 1 w 72 700 m 540 700 l S Q"),),
         (packed(b"0.9 0.9 1 rg 0 0 612 792 re f"),), (packed(b"q 1 g 0 0 612 792 re f Q " * 9), packed(b""))]
damaged = [(packed(WORDS, lambda data: data[:2] + bytes(60) + data[62:]),),  # a stretch of its contents is gone
           (packed(WORDS, lambda data: bytes(len(data))),),                  # all of them
           (packed(WORDS, lambda data: data[:40]),),                         # the end of them
           (packed(bytes(range(128, 256)), lambda data: data[:-1] + b"\0"),),  # they unpack, but not to what was packed
           (packed(b"q"), packed(WORDS, lambda data: data[9:])),             # a part of them is damaged
           (None,), (packed(b"q"), None)]                                    # they aren't in the file, or a part of them isn't
got = read("Torn.pdf", make_pdf([lines(["Page 1"]), *blank, *damaged, (packed(WORDS),)]))
first = 2 + len(blank)
assert got["damaged"] == [*range(first, first + len(damaged))] and not got["pictures"], (first, got)
assert not any(got["pages"][1:-1]) and "pays its rent" in got["pages"][-1], got["pages"]

# In a process of its own; one that a page brings down starts again after that page.
reader = extract.Reader()
(tmp / "five.pdf").write_bytes(PDF)
assert kinds.gather(reader.read(tmp / "five.pdf", "five.pdf")) == kinds.gather(kinds.read(tmp / "five.pdf", "five.pdf"))
os.chdir(tmp)
assert len(kinds.gather(reader.read(Path("five.pdf"), "five.pdf"))["pages"]) == 5, "wherever the server was started"
(tmp / "locked.docx").write_bytes(b"\xd0\xcf\x11\xe0" + b"\0" * 600)
try:
    list(reader.read(tmp / "locked.docx", "locked.docx"))
    raise AssertionError("a locked file was read")
except Unreadable as e:
    assert e.code == "locked_file", e.code
# What an attached file is asked: how many pages a PDF has, and a workbook as CSV.
assert reader.count(tmp / "five.pdf", 20) == 5
(tmp / "cut.pdf").write_bytes(PDF[:len(PDF) // 2])
(tmp / "books.xlsx").write_bytes(WORKBOOK)
got = reader.as_csv(tmp / "books.xlsx", 60_000)
assert got.startswith("Sheet: Trial balance\n\"Thayer Co., March\"\nAccount,Debit,Credit,On\nCash,1200,,2025-03-31\nRent | paid,0.3\n\n"
                      "Sheet: Aged\nCustomer,Days\nNorthwind Repairs,45\n") and "shown" not in got, got[:400]
for ask, code in ((lambda: reader.as_csv(tmp / "books.xlsx", 60), "too_long"), (lambda: reader.count(tmp / "cut.pdf", 20), "damaged"),
                  (lambda: reader.as_csv(tmp / "five.pdf", 1000), "damaged")):
    try:
        ask()
        raise AssertionError(f"not {code}")
    except Unreadable as e:
        assert e.code == code, (e.code, code)
reader.close()
(tmp / "falls.py").write_text("""import json, os, sys
asked = json.loads(sys.stdin.readline())
print(json.dumps({"kind": "pdf", "pages": 4}), flush=True)
for n in range(asked["first"], 5):
    if n == 2 or (n == 3 and asked["name"] == "worse.pdf"):
        os._exit(1)
    print(json.dumps({"n": n, "text": f"page {n}"}), flush=True)
print(json.dumps({"end": True}), flush=True)
sys.stdin.readline()
""", encoding="utf-8")
reader.program = [sys.executable, str(tmp / "falls.py")]
got = kinds.gather(reader.read(tmp / "five.pdf", "bad.pdf"))
assert got["pages"] == ["page 1", "", "page 3", "page 4"] and got["damaged"] == [2], got
reader.close()
extract.MAX_LOST = 1
try:
    list(reader.read(tmp / "five.pdf", "worse.pdf"))
    raise AssertionError("it went on for ever")
except Unreadable as e:
    assert e.code == "damaged"
reader.close()
(tmp / "falls.py").write_text("import sys\nsys.stdin.readline()\nsys.stdin.readline()\n", encoding="utf-8")
extract.PAGE_S = 0.5
try:
    list(reader.read(tmp / "five.pdf", "slow.pdf"))
    raise AssertionError("it was waited for")
except Unreadable as e:
    assert "takes too long" in str(e), str(e)
extract.PAGE_S, reader.patience = 60, 0.5  # (some are waited for less long)
try:
    reader.count(tmp / "five.pdf", 20)
    raise AssertionError("it was waited for")
except Unreadable as e:
    assert "takes too long" in str(e), str(e)
print("ok  one page that can't be read costs that page alone, and is told from one that is blank")

assert office.table_blocks([]) == [] and json.dumps(kinds.SAVE_AS)
print("Kinds tests passed.")
