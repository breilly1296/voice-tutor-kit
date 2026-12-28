"""The reader of the Materials tab in a real (headless) browser: a file opened at a page by its address, turning pages, its
contents, searching in it, the text beside the page as printed, pictures, asking the tutor about a page, how far a book has
been read, and contents put right by hand. Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\reader_page_test.py [folder for screenshots]
"""

import calendar
import json
import time

from page_app import IDLE, bubbles, open_page, shot
from library_page import NAMES, NOTICES, choose, expected, looks
from made_library import BALANCE, SAID, epub, fill, put, textbook
from pdf_maker import lines, make_pdf
from tutor import reader

PLACE = "[$('#pageBox').value, $('#printedBox').value, location.hash.split('/').at(-1), $('#readerWhat').textContent]"
HEADINGS = "[...document.querySelectorAll('#contents li a span:first-child')].map((e) => e.textContent)"
CURRENT = "document.querySelector('#contents [aria-current]')?.firstChild.textContent"
NOTE = "((e) => (e && e.getClientRects().length ? [e.querySelector('p').textContent, ...[...e.querySelectorAll('button')].map((b) => b.textContent)] : []))(document.querySelector('#pageText .r-note'))"
MARKS = "[...document.querySelectorAll('#pageText mark')].map((m) => m.textContent)"
# How many characters there are in each line of the paragraphs on show, as the browser has broken them.
LINES = """(() => {
  const out = [], one = document.createRange();
  for (const p of document.querySelectorAll("#pageText .r-page > p")) {
    const walk = document.createTreeWalker(p, NodeFilter.SHOW_TEXT);
    let last = null, line = "";
    for (let t; (t = walk.nextNode());) for (let i = 0; i < t.length; i++) {
      one.setStart(t, i);
      one.setEnd(t, i + 1);
      const y = one.getBoundingClientRect().top;
      if (last !== null && y > last + 5) { out.push(line.trim().length); line = ""; }
      last = y;
      line += t.data[i];
    }
    out.push(line.trim().length);
  }
  return out;
})()"""


# What a printed page has in columns, and the rows it should come to. (None: it stays as it is, each character in its column.)
LAID_OUT = [
    ("""
Step                 When       What is done

1 Collect            Day 1–     Every invoice, receipt and bank slip of the month goes into one folder, by
                     3          the date

2 Enter and post     Day 4–     Each is written in the journal once, with both of its sides, so that a trial bal-
                     6          ance can be drawn up

3 Close              Day 7–     The accounts are ruled off
                     8""",
     [["Step", "When", "What is done"],
      ["1 Collect", "Day 1–3", "Every invoice, receipt and bank slip of the month goes into one folder, by the date"],
      ["2 Enter and post", "Day 4–6", "Each is written in the journal once, with both of its sides, so that a trial balance can be drawn up"],
      ["3 Close", "Day 7–8", "The accounts are ruled off"]]),
    ("""
                             2026        2025
Cash                 $     18,400      17,050
What others owe the business
Receivables                12,650       9,900
                           31,050      26,950
Less what is owed          (7,310)         —
Net                  $     23,740      26,950""",
     [["", "2026", "2025"], ["Cash", "$18,400", "17,050"], ["What others owe the business"], ["Receivables", "12,650", "9,900"],
      ["", "31,050", "26,950"], ["Less what is owed", "(7,310)", "—"], ["Net", "$23,740", "26,950"]]),
    ("""
                               First way        Second way
Paid in cash                     $     240        $     240
Promised for later               45                     —
Less what it cost                (170     )       (170     )""",
     [["", "First way", "Second way"], ["Paid in cash", "$240", "$240"], ["Promised for later", "45", "—"],
      ["Less what it cost", "(170)", "(170)"]]),
    ("""
Side            What it does to cash
Debit           Cash goes up, whatever the reason
Credit          Cash goes down

Month    March     April     May
Sales    4,200     3,900     5,150""",
     [["Side", "What it does to cash"], ["Debit", "Cash goes up, whatever the reason"], ["Credit", "Cash goes down"],
      ["Month", "March", "April", "May"], ["Sales", "4,200", "3,900", "5,150"]]),
    ("""
             sales                    stock
      cash              customers

bank                                          suppliers
                 loans
          wages                    machines""", None),
    ("""
7       Making a chart of what came in and what        210
        went out
8       Reading a bank statement                       264""",
     [["7", "Making a chart of what came in and what went out", "210"], ["8", "Reading a bank statement", "264"]]),
    ("""
Cash      18,400      Loans      7,000
Stock and tools       Wages owed      4,200
Machines and tools bought  30,000       Capital   19,200""", None),
    ("""
1 The books of a business          1
1.1 Debits                    1
    1.1.1 What a debit is and what it is not                     2
    1.1.2 Two sides of one thing        11
Index                                          iv
                                 iii""",
     [["1 The books of a business", "1"], ["1.1 Debits", "1"], ["1.1.1 What a debit is and what it is not", "2"],
      ["1.1.2 Two sides of one thing", "11"], ["Index", "iv"], ["iii", ""]]),
    ("""
2 The year of a business                     31
2.1 Closing the accounts               31
    2.1.1 What is carried over               33
2.2 A new book                   36""",
     [["2 The year of a business", "31"], ["2.1 Closing the accounts", "31"], ["2.1.1 What is carried over", "33"],
      ["2.2 A new book", "36"]]),
    ("""
The    clerk writes down what was sold, what was
bought and    from whom, and the owner signs each
of the pages    before going home.""", []),
]


# The lines of a printed page, which says nowhere that a paragraph ends, and its paragraphs.
PRINTED = """The clerk at Northwind Repairs writes down each sale on the day it is made, with the name
of the customer and the amount. She does this before she closes the till. The money itself
is counted in the evening by somebody else. If they differ, both count again.
Each sale then goes into the journal. An entry has two sides, both of the same amount.
The date stands in front of it, and a line below it says what has happened.
Nobody writes in it with a pencil, however small the amount, or tears a page out.
A month has some four hundred entries, and at its end the clerk takes them to
Thayer Co., where both of their sides are added up. "Do they agree?" is what the owner
asks then, and nothing else."""
VERSE = ("""The clerk sat down before the day
had found the window sill,
and counted what there was to pay
and wrote it with a quill.

The ink was thin, the page was wide,
the candle nearly gone;
a debit on the left-hand side
and on the right side none.

He looked again, he looked once more,
he turned the paper round:
the credit lay upon the floor
and there it had been found.""", """I keep the rope, I keep the lantern low,
And turn the boat against the evening tide
Before the reeds have closed upon the shore.

The river has no door, the old man said,
And laid his hat beside him on the stones
As if the night were something he could hold.""")
PARAGRAPHS = [PRINTED[:PRINTED.index("Each sale")], PRINTED[PRINTED.index("Each sale"):PRINTED.index("Nobody")],
              PRINTED[PRINTED.index("Nobody"):PRINTED.index("A month")], PRINTED[PRINTED.index("A month"):]]


def key(page, name: str, code: int, **more) -> None:
    """A key that page.key doesn't know."""
    for kind in ("keyDown", "keyUp"):
        page.send("Input.dispatchKeyEvent", type=kind, key=name, code=name, windowsVirtualKeyCode=code, **more)


def id_of(page, name: str) -> str:
    return page.js(f"library.data.items.find((m) => m.name.startsWith({json.dumps(name)})).id")


def go(page, name: str, n: int) -> None:
    """Open a file at a page by its address."""
    page.js(f"location.hash = '#materials/{id_of(page, name)}/p{n}'")
    page.wait(f"reader.shown?.page === {n} && reader.file?.name.startsWith({json.dumps(name)}) && $('#pageText .r-page')")


def say_again(page, box: str, words: str) -> None:
    """Write something else in a box."""
    page.js(f"$({json.dumps(box)}).select()")
    page.type(box, words)


def undo(page, said: str) -> None:
    """Press Undo in the message that says so."""
    page.wait(f"{NOTICES}.some((t) => t.startsWith({json.dumps(said)}))")
    page.js(f"""[...document.querySelectorAll('#notices .notice')].find((n) => n.textContent.startsWith({json.dumps(said)}))
        .querySelector('button').click()""")


def opening(page):
    # Straight from an address, as from a link the tutor gave.
    book = page.js("api(`/api/subjects/${state.subjectId}/materials`).then((d) => d.items.find((m) => m.role === 'textbook').id)")
    page.js(f"location.hash = '#materials/{book}/p18'")
    page.reload()
    page.wait("reader.shown?.page === 18 && $('#pageText').getClientRects().length")
    assert page.js(PLACE) == ["18", "16", "p18", "3.2 The allowance method"], page.js(PLACE)
    assert page.js("[$('#readerTitle').textContent, $('#pageOf').textContent]") == ["Harbour Accounting", "of 38"]
    key(page, "ArrowDown", 40)
    assert page.js("document.activeElement.id") == "pageText", "the keys that scroll are for the page"
    assert page.js("$('#library').classList.contains('hidden') && state.view") == "materials"
    assert len(page.js(HEADINGS)) == 24 and page.js(CURRENT) == "3.2 The allowance method", page.js(HEADINGS)
    assert page.js("[...document.querySelectorAll('#contents .r-num')].every((n) => n.offsetWidth >= 6 * n.textContent.length)"), "cut in two"
    # A comfortable measure, on a page of nothing but words.
    assert page.js("getComputedStyle($('#pageText .r-page > p')).fontSize") == "17px"
    lines = page.js(LINES)
    assert 58 <= max(lines) <= 68, lines
    begins = page.js("[...document.querySelectorAll('#pageText .r-page > p')].map((p) => p.textContent.slice(0, 12))")
    assert begins == ["Chapter 3 Re", "Depreciation", "An accrued e", "The entry ha", "A reader who", "16"], begins
    looks(page, "page")

    # A table keeps its columns, with the figures of each one under the other.
    go(page, "Harbour", 5)
    assert page.js("[...$('#pageText table').rows].map((r) => [...r.cells].map((c) => c.textContent))") == BALANCE
    assert page.js("[...document.querySelectorAll('#pageText :is(th, .num)')].map((c) => c.tagName + c.className).slice(0, 5)") == [
        "TH", "THnum", "THnum", "TDnum", "TDnum"]
    looks(page, "table")

    # Notes in Markdown, with everything that has.
    go(page, "Week 1", 1)
    assert page.js("[...document.querySelectorAll('#pageText :is(h3, h4)')].map((h) => h.textContent)") == ["Accruals", "Reversing entries"]
    assert page.js("$('#pageText b').textContent") == "before it is paid"
    assert [page.js("$('#readerWhat').textContent"), page.js(CURRENT)] == ["Accruals", "Accruals"], "the last heading on a page isn't where it begins"
    assert page.js("[...document.querySelectorAll('#pageText .item')].map((p) => p.textContent.slice(0, 9))") == [
        "• debit t", "• credit ", "1. On the", "2. The pa"]
    assert page.js("[...document.querySelectorAll('#pageText th')].map((h) => [h.textContent, h.className])") == [
        ["Day", ""], ["Entry", ""], ["Amount", "num"]], page.js("$('#pageText table').outerHTML")
    assert page.js("[...document.querySelectorAll('#pageText td.num')].map((c) => c.textContent)") == ["4,200", "4,200", "6,900"]
    assert page.js("$('#readerViews').getClientRects().length + $('#printedPart').getClientRects().length") == 0, "it was never printed"
    looks(page, "notes")
    print("ok  a page is opened by its address, easy to read, with its tables in their columns")


def tables(page):
    shows = """((text) => {
        const box = textPage({ page: 1, text }, { kind: "pdf", name: "x.pdf", outline: [] }, []);
        return box.querySelector("pre") ? null : [...box.querySelectorAll("tr")].map((r) => [...r.cells].map((c) => c.textContent));
      })"""
    for text, rows in LAID_OUT:
        found = page.js(f"{shows}({json.dumps(text.strip(chr(10)))})")
        assert found == rows, (text, found)
    # A page full of what looks like tables and isn't one is looked at once, not once for every way to part it.
    lot = next(text for text, _ in LAID_OUT if "Machines and tools bought" in text).strip()
    lots = "\n\n".join([lot] * 16)
    page.js(f"window.began = performance.now(); {shows}({json.dumps(lots)}); window.took = performance.now() - began")
    assert page.js("took") < 300, page.js("took")
    # What the table's lines leave open: a line across all of it, steps to the right, figures that are only years.
    text = "Current assets                2026       2025\\n   Cash                     18,400     17,050\\n      Petty cash               150        200"
    made = page.js(f"""((box) => [...box.querySelectorAll("tr")].map((r) => [r.cells[0].tagName, r.cells[0].style.getPropertyValue("--in")]))(
        textPage({{ page: 1, text: "{text}" }}, {{ kind: "pdf", name: "x.pdf", outline: [] }}, []))""")
    assert made == [["TH", ""], ["TD", "1"], ["TD", "2"]], made
    # A sheet with a column for each month has all of the room there is, not only that of a line of text.
    sheet = "\n".join(["| Tenant | " + " | ".join(calendar.month_name[1:]) + " | Year |", "|" + "---|" * 14, *(
        f"| Pell & Daughters {n} | " + " | ".join(f"{1200 + 10 * n + k:,}" for k in range(12)) + f" | {14466 + 120 * n:,} |" for n in range(9))])
    sheet = json.dumps("Rents of the year.\n\n" + sheet)
    page.js(f"""$("#pageText .r-page").replaceChildren(...textPage({{ page: 1, text: {sheet} }},
        {{ kind: "table", name: "Rents.xlsx", outline: [] }}, []).children)""")
    wide = "[...document.querySelectorAll('#pageText .r-wide')].map((b) => b.scrollWidth - b.clientWidth)"
    assert page.js(wide) == [0] and page.js("$('#pageText p').offsetWidth") < 600, page.js(wide)
    shot(page, "wide-sheet")
    page.size(390, 800, touch=True)
    assert page.js(wide)[0] > 300 and page.js("$('#pageText').scrollWidth - $('#pageText').clientWidth") == 0, "the sheet is moved, not the page"
    # What is long in a table can be read there too: it isn't one word a line because the other columns need the room.
    bank = "| No | Question | A | B | C | Answer | Why |\n" + "|---" * 7 + "|\n" + (
        f"| 1 | What is prepaid rent at the end of March, when that of the quarter was paid on the first? | $1,200 | $2,400 | $3,600 | B | "
        f"{SAID[0]} |")
    page.js(f"""$("#pageText .r-page").replaceChildren(...textPage({{ page: 1, text: {json.dumps(bank)} }},
        {{ kind: "table", name: "Bank.csv", outline: [] }}, []).children)""")
    widths = page.js("[...document.querySelectorAll('#pageText td')].map((c) => c.offsetWidth)")
    assert min(widths[1], widths[6]) > 180 and max(widths[2:6]) < 90, widths
    shot(page, "bank-390")
    page.size(1440, 900)
    print("ok  a table set with gaps gets cells, with its broken lines put together, and a drawing made of words stays one")


def paragraphs(page):
    shown = f"""((kind) => [...textPage({{ page: 1, text: {json.dumps(PRINTED)} }}, {{ kind, name: "x", outline: [] }}, [])
        .querySelectorAll("p")].map((p) => p.className + p.textContent))"""
    found = page.js(f"{shown}('pdf')")
    assert found == [p.replace("\n", " ").strip() for p in PARAGRAPHS], found
    assert page.js(f"{shown}('text')") == [PRINTED.replace("\n", " ")], "a text file has empty lines for that"
    # **Bold** in Markdown is bold, also where a line has nothing else.
    text = ("**Key terms**\n\nAn **accrual** is a cost that has been used up but not paid for by the end of the month.\n\n- **Wages** are one"
            "\n\n## **Sums**\n\n| What | Sum |\n|---|---|\n| **Total** | 5 |")
    found = page.js(f"""[...textPage({{ page: 1, text: {json.dumps(text)} }}, {{ kind: "text", name: "x.md", outline: [] }}, [])
        .querySelectorAll("p, h3, tr")].map((p) => [p.textContent.replaceAll("*", "!"), p.querySelector("b")?.textContent])""")
    assert [b for _, b in found if b] == ["Key terms", "accrual", "Wages", "Sums", "Total"] and "!" not in str(found), found
    # Verse keeps its lines, printed or typed.
    breaks = """((text, kind) => [...textPage({ page: 1, text }, { kind, name: "x", outline: [] }, []).querySelectorAll("p")]
        .map((p) => p.innerHTML.split("<br>")))"""
    for poem, kind in ((poem, kind) for poem in VERSE for kind in ("pdf", "text")):
        found = page.js(f"{breaks}({json.dumps(poem)}, '{kind}')")
        assert found == [s.split("\n") for s in poem.split("\n\n")], found
    # In a book or a web page a line that ends without an empty one after it is broken there: verse, an address.
    stanza = VERSE[0].split("\n\n")[0]
    for kind in ("epub", "html", "docx"):
        found = page.js(f"{breaks}({json.dumps(f'{stanza}{chr(10) * 2}{SAID[0]}{chr(10)}{SAID[1]}')}, '{kind}')")
        assert found == [stanza.split("\n"), [SAID[0]], [SAID[1]]], (kind, found)
    # Notes with a paragraph in each line, as they are typed where long lines are broken for one: each stays by itself.
    turns = [f"{SAID[n]} {SAID[n + 1]}" for n in range(4)]
    found = page.js(f"""[...textPage({{ page: 1, text: {json.dumps(chr(10).join(turns))} }}, {{ kind: "text", name: "x", outline: [] }}, [])
        .querySelectorAll("p")].map((p) => p.textContent)""")
    assert found == turns, found
    # What a Markdown file has between ``` is shown as it was typed: a drawing with letters, a program.
    drawn = "     Cash\n---------------\n 1,200 |  300\n       |  450\n# not a heading\n\n  net  |  450"
    text = f"The account:\n\n```text\n{drawn}\n```\n\nAfter it.\n\n```\nnever closed"
    found = page.js(f"""((box) => [[...box.children].map((e) => e.localName), box.querySelector("pre")?.textContent])(
        textPage({{ page: 1, text: {json.dumps(text)} }}, {{ kind: "text", name: "x.md", outline: [] }}, []))""")
    assert found[0][:3] == ["p", "div", "p"] and found[1] == drawn and "h3" not in found[0], found
    # What is written from right to left stands at the right, whatever else is on the page.
    text = "# פרק שני\n\nRent is an expense.\n\nשכר הדירה הוא הוצאה.\n\n1. לספור את הקופה\n\n| חשבון | סכום |\n|---|---|\n| קופה | 120 |"
    sides = page.js(f"""((box) => {{ $("#pageText").append(box); const all = [...box.querySelectorAll("h3, p, th")].map((e) => getComputedStyle(e))
        .map((s) => [s.direction, parseFloat(s.paddingRight) > 9]); const [a, b] = box.querySelectorAll("th"), first = a.offsetLeft > b.offsetLeft;
        box.remove(); return [...all, first]; }})(textPage({{ page: 1, text: {json.dumps(text)} }}, {{ kind: "text", name: "x.md", outline: [] }}, []))""")
    assert sides == [["rtl", False], ["ltr", False], ["rtl", False], ["rtl", True], ["rtl", False], ["rtl", False], True], sides
    print("ok  a printed page's lines are put together to its paragraphs")


def turning(page):
    go(page, "Harbour", 18)
    steps = page.js("history.length")
    page.js("$('#pageText').focus()")
    page.key("ArrowRight")
    page.wait("reader.shown?.page === 19")
    assert page.js(PLACE) == ["19", "17", "p19", "3.3 Aging the receivables"], page.js(PLACE)
    assert page.js("$('#readerSaid').textContent") == "Page 19 of 38"
    page.key("ArrowLeft")
    page.wait("reader.shown?.page === 18")
    key(page, "PageDown", 34)
    page.wait("reader.shown?.page === 19")
    page.click(".r-pager [data-turn='1']")
    page.wait("reader.shown?.page === 20")
    page.click(".r-foot [data-turn='-1']")
    page.wait("reader.shown?.page === 19")
    assert page.js("[...document.querySelectorAll('.r-foot [data-turn]')].map((b) => b.textContent)") == ["Page 18", "Page 20"]
    assert page.js("history.length") == steps, "Back leads out of the file, not through its pages"

    page.type("#pageBox", "5")
    page.key("Enter")
    page.wait("reader.shown?.page === 5")
    assert page.js("$('#printedBox').value") == "3" and page.js("document.activeElement.id") == "pageText"
    page.type("#printedBox", "36")
    page.key("Enter")
    page.wait("reader.shown?.page === 38")
    assert page.js("[...document.querySelectorAll('.r-foot [data-turn]')].map((b) => [b.textContent, b.getAttribute('aria-disabled')])") == [
        ["Page 37", "false"], ["Last page", "true"]]
    page.click(".r-foot [data-turn='1']")
    page.type("#pageBox", "39")
    page.key("Enter")
    page.wait(f"{NOTICES}.includes('This file has 38 pages.')")
    assert page.js("[$('#pageBox').value, document.activeElement.id, reader.page]") == ["38", "pageBox", 38]
    page.type("#printedBox", "xx")
    page.key("Enter")
    page.wait(f"{NOTICES}.includes('No page has “xx” printed on it.')")
    assert page.js("$('#printedBox').value") == "36"
    page.js("reader.file.printed[6] = 'F2–5'")  # a book that counts the pages of each chapter anew
    page.type("#printedBox", "f2-5")
    page.key("Enter")
    page.wait("reader.shown?.page === 7")
    # An iPhone's number pad has no Enter: its "Done" only leaves the box.
    page.type("#pageBox", "12")
    page.js("document.activeElement.blur()")
    page.wait("reader.shown?.page === 12")
    page.type("#printedBox", "36")
    page.js("((b) => { b.focus(); b.click(); })($('#pageForm .sr-only'))")
    page.wait("reader.shown?.page === 38")
    page.type("#pageBox", "")
    page.js("document.activeElement.blur()")
    assert page.js("[$('#pageBox').value, reader.page]") == ["38", 38], "nothing typed is nothing asked for"

    # The page doesn't come: it can be asked for again. (And the next one had been asked for ahead.)
    go(page, "Harbour", 25)
    page.wait("reader.pages.has(26)")
    page.js("testNet.down = 'pages/27$'; $('#pageText').focus()")
    page.key("ArrowRight")
    page.wait("reader.shown?.page === 26")
    page.key("ArrowRight")
    page.wait(f"{NOTE}.length === 2")
    assert page.js(NOTE)[0].startswith("Page 27 couldn't be opened. Can't reach the app.") and page.js(NOTE)[1] == "Try again", page.js(NOTE)
    page.js("testNet.down = ''")
    page.click("#pageText .r-note button")
    page.wait("reader.shown?.page === 27")

    # Back to the list, to the file they came from; and to the page they were on.
    page.key("Escape")
    page.wait("!reader.id && !$('#library').classList.contains('hidden')")
    assert page.js("location.hash") == "#materials"
    page.wait(f"{NAMES}.length === 12")
    page.js("[...document.querySelectorAll('#fileList .f-name')].find((a) => a.textContent === 'Harbour Accounting').focus()")
    page.key("Enter")
    page.wait("reader.shown?.page === 27")
    page.click("#readerBack")
    page.wait("!reader.id")
    assert page.js("document.activeElement.textContent") == "Harbour Accounting"
    print("ok  pages are turned by key, button, page number and the number printed on them; Back leads to the list")


def contents(page):
    go(page, "Harbour", 18)
    page.js("[...document.querySelectorAll('#contents a')].find((a) => a.textContent.startsWith('5.2 Dep')).click()")
    page.wait("reader.shown?.page === 29")
    assert page.js(CURRENT) == "5.2 Depreciation" and page.js("$('#readerWhat').textContent") == "5.2 Depreciation"
    # Chapter and first section begin on the same page: the one that was pressed is marked.
    page.js("[...document.querySelectorAll('#contents a')].find((a) => a.textContent.startsWith('Chapter 5')).click()")
    page.wait("reader.shown?.page === 27")
    assert page.js(CURRENT).startswith("Chapter 5"), page.js(CURRENT)
    shown = "[...document.querySelectorAll('#contents li')].filter((r) => r.getClientRects().length).length"
    page.js("document.querySelector('#contents .r-fold').click()")
    assert page.js(shown) == 21 and page.js("document.querySelector('#contents .r-fold').getAttribute('aria-expanded')") == "false"
    page.js("document.querySelector('#contents .r-fold').click()")
    assert page.js(shown) == 24
    page.click("#contentsBtn")
    assert page.js("$('#contents').getClientRects().length") == 0 and page.js("$('#contentsBtn').getAttribute('aria-expanded')") == "false"
    page.reload()
    page.wait("reader.shown?.page === 27")
    assert page.js("$('#contents').getClientRects().length") == 0, "closed stays closed"
    page.click("#contentsBtn")
    assert page.js("$('#contents').getClientRects().length") == 1

    # On a phone they lie over the page, until one is chosen.
    page.size(390, 844, touch=True)
    page.wait("$('#contents').getClientRects().length === 0")
    page.click("#contentsBtn")
    page.wait("$('#contents').getClientRects().length === 1")
    assert page.js("document.activeElement.getAttribute('aria-current')") == "true"
    shot(page, "contents-390")
    page.key("Escape")
    page.wait("$('#contents').getClientRects().length === 0 && document.activeElement.id === 'contentsBtn'")
    assert page.js("reader.id"), "Escape closes the contents first, not the file"
    page.click("#contentsBtn")
    page.js("[...document.querySelectorAll('#contents a')].find((a) => a.textContent.startsWith('2.1')).click()")
    page.wait("reader.shown?.page === 9 && $('#contents').getClientRects().length === 0")

    # A page is turned with a stroke sideways, and not with one up or down.
    stroke = """(async (x, y) => {
      const at = (dx, dy) => new Touch({ identifier: 1, target: $("#pageText"), clientX: 200 + dx, clientY: 400 + dy });
      const send = (kind, t) => $("#pageText").dispatchEvent(new TouchEvent(kind, { bubbles: true,
        touches: kind === "touchend" ? [] : [t], changedTouches: [t] }));
      send("touchstart", at(0, 0));
      send("touchend", at(x, y));
      return reader.page;
    })"""
    assert page.js(f"{stroke}(-120, 10)") == 10 and page.js(f"{stroke}(120, 10)") == 9 and page.js(f"{stroke}(-90, 200)") == 9
    page.size(1440, 900)
    page.wait("$('#contents').getClientRects().length === 1")
    print("ok  the contents lead to a page, say where they are, and fold")


def finding(page):
    go(page, "Harbour", 14)
    page.js("$('#pageText').focus()")
    page.key("/")
    assert page.js("document.activeElement.id") == "findBox" and page.js("$('#findBox').value") == ""
    page.type("#findBox", "cost of an asset")
    page.wait("reader.find?.spots.length > 3")
    first = page.js("[reader.find.at, reader.find.spots.length, reader.page]")
    page.wait("document.querySelector('#pageText mark.on')")
    assert page.js("$('#findSaid').textContent") == f"{first[0] + 1} of {first[1]}" and first[2] >= 14, first
    assert {" ".join(m.lower().split()) for m in page.js(MARKS)} == {"cost of an asset"}, page.js(MARKS)
    page.key("Enter")
    page.wait(f"$('#findSaid').textContent === '{first[0] + 2} of {first[1]}' && document.querySelector('#pageText mark.on')")
    key(page, "Enter", 13, modifiers=8)
    page.wait(f"$('#findSaid').textContent === '{first[0] + 1} of {first[1]}' && reader.shown.page === {first[2]}")
    page.click("#findForm [data-find='-1']")
    page.wait(f"$('#findSaid').textContent === '{first[0] or first[1]} of {first[1]}'")
    looks(page, "find")

    # Words that stand on one page, but not together; one that is spelt otherwise; one that isn't there.
    say_again(page, "#findBox", "asset wages bill")
    page.wait("!$('#findNone').classList.contains('hidden')")
    assert page.js("$('#findNone').textContent").startswith("Nowhere do these words stand together. "), page.js("$('#findNone').textContent")
    say_again(page, "#findBox", "deprecation")
    page.wait("document.querySelector('#findNone button')")
    assert page.js("[$('#findSaid').textContent, $('#findNone').textContent]") == [
        "Not found", "“deprecation” isn't in this file. Did you mean depreciation?"]
    page.click("#findNone button")
    page.wait("$('#findBox').value === 'depreciation' && reader.find?.spots.length && $('#findNone').classList.contains('hidden')")
    say_again(page, "#findBox", "xylophone")
    page.wait("$('#findSaid').textContent === 'Not found'")
    assert page.js("$('#findNone').textContent") == "“xylophone” isn't in this file." and page.js(MARKS) == []
    page.key("Escape")
    assert page.js("[$('#findBox').value, $('#findNone').classList.contains('hidden'), document.activeElement.id, !!reader.id]") == [
        "", True, "pageText", True]
    # In a table the marks are in the columns.
    go(page, "Harbour", 5)
    page.type("#findBox", "12,650")
    page.wait("document.querySelector('#pageText td mark.on')")
    # What goes on in the next line of a cell is one place, marked in both lines.
    page.js("""(() => {
        const kept = api, at = (word) => [reader.shown.table.indexOf(word), reader.shown.table.indexOf(word) + word.length];
        api = async () => { api = kept; return { exact: true, pages: [{ page: 5, marks: [at("Cash"), [...at("Equipment"), 0]] }] }; };
    })()""")
    say_again(page, "#findBox", "cash equipment")
    page.wait("$('#findSaid').textContent === '1 of 1'")
    assert page.js("[...document.querySelectorAll('#pageText mark.on')].map((m) => m.textContent)") == ["Cash", "Equipment"]
    page.js("closeFind()")
    print("ok  words are found in a file, one place after another, and what isn't there says so")


def views(page):
    go(page, "Harbour", 18)
    frame = "document.querySelector('#pagePrint iframe')?.getAttribute('src')?.split('/').at(-1).split(/[?#]/)[0]"
    sides = "['#pageText', '#pagePrint'].map((s) => $(s).getClientRects().length)"
    page.click("#readerViews [data-view=text]")
    assert page.js(sides) == [1, 0] and page.js(f"{frame} ?? null") is None, "nothing is fetched that isn't shown"
    if not page.js("navigator.pdfViewerEnabled"):
        page.js("Object.defineProperty(navigator, 'pdfViewerEnabled', { value: true, configurable: true })")
    page.click("#readerViews [data-view=both]")
    page.wait(f"{frame} === '18.pdf' && !document.querySelector('#pagePrint .loading')")
    assert page.js("document.querySelectorAll('#pagePrint iframe').length") == 1
    assert page.js(sides) == [1, 1]
    # A turn: the old page stays until the browser's viewer has loaded the new one and had the time to paint it, out of sight.
    page.js("""window.turned = []; window.loadedAt = 0;
      document.addEventListener("load", (e) => { if (e.target.tagName === "IFRAME") loadedAt = performance.now(); }, true);
      new MutationObserver(() => turned.push({ at: performance.now(), frames: [...document.querySelectorAll("#pagePrint iframe")].map((f) =>
        [f.src.match(/(\\d+)\\.pdf/)[1], getComputedStyle(f).visibility, getComputedStyle(f).opacity === "0"]) }))
        .observe($("#pagePrint"), { childList: true })""")
    page.js("$('#pageText').focus()")
    page.key("ArrowRight")
    page.wait(f"{frame} === '19.pdf' && document.querySelectorAll('#pagePrint iframe').length === 1")
    assert page.js("turned.map((t) => t.frames)") == [
        [["18", "visible", False], ["19", "visible", True]], [["19", "visible", False]]], page.js("turned")
    assert page.js("turned.at(-1).at - loadedAt") > 250, "an empty page for a moment"
    # Closed in the middle of a turn, nothing of it comes any more.
    page.js("turnTo(20).then(() => closeReader())")
    page.wait("!reader.id")
    time.sleep(0.6)
    assert page.js("[$('#pagePrint').childNodes.length, $('#pagePrint').className]") == [0, "r-print"], page.js("$('#pagePrint').outerHTML")
    go(page, "Harbour", 19)
    page.click("#readerViews [data-view=print]")
    assert page.js(sides) == [0, 1]
    # Found words can't be marked on the printed page, so the text comes instead, for now.
    page.type("#findBox", "allowance")
    page.wait("document.querySelector('#pageText mark.on')")
    assert page.js(sides) == [1, 0] and page.js("kept('tutor.reader.view')") == "print"
    page.js("closeFind()")
    page.size(960, 800)
    page.click("#readerViews [data-view=text]")
    assert page.js("$('#readerViews [data-view=both]').getClientRects().length") == 0, "there is no room for both"
    page.click("#readerViews [data-view=print]")
    assert page.js(sides) == [0, 1]
    # A browser that has no viewer of its own offers the page in a tab of its own.
    page.js("Object.defineProperty(navigator, 'pdfViewerEnabled', { value: false, configurable: true })")
    page.size(390, 844, touch=True)
    page.click(".r-foot [data-turn='1']")
    page.wait("document.querySelector('#pagePrint a')")
    assert page.js("[document.querySelector('#pagePrint p').textContent, document.querySelector('#pagePrint a').target]") == [
        "This browser can't show the page here.", "_blank"]
    looks(page, "print", (390, 844))
    page.js("Object.defineProperty(navigator, 'pdfViewerEnabled', { value: true, configurable: true })")
    page.click("#readerViews [data-view=both]")
    print("ok  the text, the page as printed, or both, as far as there is room")


def pictures(page):
    price = f"about ${reader.estimate(1)['dollars']:.2f}"
    go(page, "Library copy", 3)
    assert page.js(NOTE) == ["This page is a picture. The tutor can look at it, but can't search it.",
                             f"Read it with Claude ({price})"], page.js(NOTE)  # (it stands beside it as printed)
    looks(page, "picture")
    page.wait(f"{NOTE}.length === 2")
    page.click("#pageText .r-note button")
    page.wait("$('#pageText .r-page').textContent.startsWith('Scanned page')")
    assert page.js(NOTE) == ["Claude wrote this page out from the picture."], page.js(NOTE)
    assert page.js("reader.page") == 3
    go(page, "Handout", 1)
    assert page.js(NOTE)[:2] == ["Some characters on this page may be wrong.", f"Read it with Claude ({price})"], page.js(NOTE)
    go(page, "Exam guide", 2)
    assert page.js(NOTE) == ["This page is blank."], page.js(NOTE)
    print("ok  a page that is a picture says so, and is read with Claude at the price it names")


def asking(page):
    page.js("window.asked = []; window.really = askTutor; askTutor = (words) => { asked.push(words); }")
    go(page, "Harbour", 18)
    page.click("#askPageBtn")
    assert page.js("[$('#askTitle').textContent, $('#askQuote').classList.contains('hidden'), document.activeElement.id]") == [
        "Ask about page 18 of Harbour Accounting", True, "askBox"]
    assert page.js("$('#askHint').textContent").startswith("This starts a session with the tutor.")
    shot(page, "ask")
    page.key("Escape")
    page.wait("!$('#askDlg').open")
    assert page.js("asked") == [] and page.js("reader.shown.page") == 18
    page.click("#askPageBtn")
    page.click("#askGo")
    page.click("#askPageBtn")
    page.type("#askBox", "Why is it only an estimate?")
    key(page, "Enter", 13, modifiers=2)
    page.wait("asked.length === 2 && !$('#askDlg').open")
    # With a passage selected.
    page.js("""(() => { const t = document.createTreeWalker($("#pageText .r-page > p + p"), NodeFilter.SHOW_TEXT).nextNode(), r = document.createRange();
        r.setStart(t, 0); r.setEnd(t, 30); getSelection().removeAllRanges(); getSelection().addRange(r); })()""")
    passage = " ".join(page.js("getSelection().toString()").split())
    page.click("#askPageBtn")
    assert page.js("$('#askQuote').textContent") == passage
    page.type("#askBox", "What does this mean?")
    page.click("#askGo")
    page.wait("asked.length === 3")
    assert page.js("asked") == ['I\'d like to talk about p. 18 (printed 16) of "Harbour Accounting".',
                                'About p. 18 (printed 16) of "Harbour Accounting": Why is it only an estimate?',
                                f'About p. 18 (printed 16) of "Harbour Accounting", where it says "{passage}": What does this mean?']
    # A long one is cut, but not in the middle of a letter: the 𝑃 of a formula is two characters here, and half of it can't be sent.
    assert page.js("""(() => { const p = document.createElement("p"), had = $("#pageText .r-page").appendChild(p); p.textContent = "a" + "𝑃".repeat(900);
        getSelection().selectAllChildren(p); const words = selected(); had.remove(); return words; })()""") == "a" + "𝑃" * 599 + "…"
    # Three clicks take in the beginning of what comes after a paragraph: behind a page's last one that is no part of the page.
    go(page, "Exam guide", 1)
    page.js("""(() => { const p = $("#pageText .r-page").lastElementChild;
        p.scrollIntoView({ block: "center" }); const r = p.getBoundingClientRect();
        window.at = { x: r.left + 20, y: r.top + 8, says: p.textContent.replace(/\\s+/g, " ").trim() }; })()""")
    at = page.js("at")
    for n in (1, 2, 3):
        for kind in ("mousePressed", "mouseReleased"):
            page.send("Input.dispatchMouseEvent", type=kind, x=at["x"], y=at["y"], button="left", clickCount=n)
    page.click("#askPageBtn")
    assert at["says"] and page.js("$('#askQuote').textContent")[:600] == at["says"][:600], page.js("$('#askQuote').textContent")
    page.key("Escape")
    page.wait("!$('#askDlg').open")
    assert page.js("getSelection().selectAllChildren($('#readerTitle')), selected()") == "", "nothing of the page is selected"
    go(page, "Harbour Accounting", 18)
    # And for real: a session begins with it.
    page.js("askTutor = really; getSelection().removeAllRanges()")
    page.click("#askPageBtn")
    page.type("#askBox", "Why is it only an estimate?")
    page.click("#askGo")
    page.wait("state.view === 'session' && !state.busy && document.querySelector('#transcript .bubble')")
    assert page.js("$('#sessionAbout').textContent") == 'About p. 18 (printed 16) of "Harbour Accounting": Why is it only an estimate?'
    page.wait(IDLE)
    page.js("history.back()")
    page.wait("state.view === 'materials' && reader.shown?.page === 18")
    page.click("#askPageBtn")
    assert page.js("$('#askHint').textContent").startswith("This goes into the session you have open.")
    page.click("#askGo")
    page.wait(f"state.view === 'session' && {IDLE} && document.querySelector('#transcript .bubble.learner')")
    assert bubbles(page, "learner") == ['I\'d like to talk about p. 18 (printed 16) of "Harbour Accounting".'], bubbles(page, "learner")
    print("ok  the tutor is asked about a page, or a passage of it")


def fixing(page):
    go(page, "Exam guide", 5)
    page.wait("$('#contents .r-fix')")
    go(page, "Harbour", 11)
    before = page.js(HEADINGS)
    page.click("#contents .r-fix")
    rows = "[...document.querySelectorAll('.r-draft > li')]"
    values = f"{rows}.map((r) => [...r.querySelectorAll('input, select')].map((e) => e.value))"
    assert page.js(f"{values}.slice(0, 2)") == [["Chapter 1 The bookkeeping cycle", "3", "1"], ["1.1 What a transaction is", "3", "2"]]
    say_again(page, ".r-draft li:nth-child(1) input", "One: the cycle")
    page.click(".r-draft li:nth-child(2) button")
    assert page.js(f"{rows}.length") == 23 and page.js(f"{rows}[1].contains(document.activeElement)")
    page.js("""(() => { const s = document.querySelector(".r-draft li:nth-child(2) select"); s.value = "1"; s.dispatchEvent(new Event("change")); })()""")
    page.click(".r-draft-acts button")  # Add a heading for this page
    assert page.js("document.activeElement.closest('li').querySelectorAll('input')[1].value") == "11"
    page.send("Input.insertText", text="Prepaid again")
    looks(page, "fix")
    # On a phone it lies over the page, as the contents do, with room for a finger.
    page.size(390, 844, touch=True)
    page.click("#contentsBtn")
    page.wait("document.querySelector('.r-draft').getClientRects().length")
    looks(page, "fix-open", (390, 844))
    page.size(390, 844, touch=True)
    page.click("#contentsBtn")
    page.wait("document.querySelector('.r-draft').getClientRects().length")
    assert page.js("document.querySelector('.r-draft input').getBoundingClientRect().left - $('#contents').getBoundingClientRect().left") < 20
    page.size(1440, 900)
    # The page is turned meanwhile, and what they have written stays.
    page.click(".r-pager [data-turn='1']")
    page.wait("reader.shown?.page === 12")
    assert page.js(f"{rows}.length") == 24
    save = "[...document.querySelectorAll('.r-draft-acts button')].find((b) => b.textContent === 'Save')"
    say_again(page, ".r-draft li:nth-child(3) .row input", "99")
    page.js(f"{save}.click()")
    page.wait("document.querySelector('#contents .problem').textContent")
    assert page.js("[document.querySelector('#contents .problem').textContent, document.activeElement.value]") == [
        "Its page is a number from 1 to 38.", "99"]
    page.send("Input.insertText", text="8")
    say_again(page, ".r-draft li:nth-child(3) input", " ")
    page.js(f"{save}.click()")
    page.wait("document.querySelector('#contents .problem').textContent === 'A heading needs words.'")
    page.send("Input.insertText", text="Debits, credits")
    page.js(f"{save}.click()")
    page.wait(f"{NOTICES}.includes('The contents are saved.') && !document.querySelector('.r-draft')")
    now = page.js(HEADINGS)
    assert now[:3] == ["One: the cycle", "1.2 Debits and credits", "Debits, credits"] and "Prepaid again" in now and len(now) == 24, now
    assert page.js("reader.file.outline_from") == "learner" and page.js("document.activeElement.className").endswith("r-fix")
    undo(page, "The contents are saved.")
    page.wait(f"JSON.stringify({HEADINGS}) === {json.dumps(json.dumps(before, separators=(',', ':'), ensure_ascii=False))}")

    # Given up, nothing changes; made by hand, they can be worked out from the file again.
    page.click("#contents .r-fix")
    page.click(".r-draft li:nth-child(1) button")
    page.js("[...document.querySelectorAll('.r-draft-acts button')].at(-1).click()")
    assert page.js(HEADINGS) == before and page.js("document.querySelector('.r-draft')") is None
    page.click("#contents .r-fix")
    page.click(".r-draft li:nth-child(1) button")
    page.js(f"{save}.click()")
    page.wait(f"{HEADINGS}.length === 23 && !document.querySelector('.r-draft')")
    steps = page.js("[...document.querySelectorAll('#contents li')].map((r) => [r.textContent.slice(0, 9), r.style.getPropertyValue('--level')])")
    assert steps[0] == ["1.1 What ", "0"] and ["Chapter 2", "0"] in steps and ["2.1 Accru", "1"] in steps, (steps, "sections without a chapter")
    page.click("#contents .r-fix")
    page.js("[...document.querySelectorAll('#contents button')].at(-1).click()")
    page.wait(f"{HEADINGS}.length === 24 && {NOTICES}.includes('The contents have been worked out again.')")
    print("ok  the contents can be put right by hand, taken back, and worked out again")


def changing(page):
    """What happens to a file elsewhere while it is open."""
    go(page, "Week 2", 1)
    page.js("api(readerAt(), { method: 'PATCH', json: { title: 'Prepaid things' } }).then(look)")
    page.wait("$('#readerTitle').textContent === 'Prepaid things'")
    # From the reader's own menu.
    page.click("#readerMore > button")
    page.click("#readerMore [data-do=rename]")
    page.wait("$('#fileDlg').open")
    say_again(page, "#fileTitle", "Prepaid costs")
    page.click("#fileSave")
    page.wait("$('#readerTitle').textContent === 'Prepaid costs' && !$('#fileDlg').open")
    page.js("$('#replaceInput').click = () => {}")

    def replace(name, data):
        page.click("#readerMore > button")
        page.click("#readerMore [data-do=replace]")
        choose(page, (name, data), into="#replaceInput")
        page.wait("$('#pageText .r-page')?.textContent.includes('The second edition.')", 20)

    # The page beside the text is the new file's as well, though the browser still has the old one's.
    go(page, "Exam guide", 1)
    printed = "fetch(document.querySelector('#pagePrint iframe').src).then((r) => r.text()).then((t) => t.includes('The second edition.'))"
    page.wait("document.querySelector('#pagePrint iframe:not(.loading)')")
    assert page.js(printed) is False
    replace("Exam guide.pdf", make_pdf([lines(["The second edition.", "The questions are new, and so are the answers."])] * 2))
    page.wait("document.querySelector('#pagePrint:not(.turning) iframe:not(.loading)')")
    assert page.js(printed) is True, "the old page stands beside the new text"
    go(page, "Week 2", 1)
    replace("Week 2 notes.md", b"# Prepaid costs\n\nThe second edition.\n")
    page.click("#readerMore > button")
    page.click("#readerMore [data-do=remove]")
    page.wait("!reader.id")
    undo(page, "Prepaid costs removed.")
    page.wait(f"{NAMES}.includes('Prepaid costs')")

    # Removed in another window.
    go(page, "Week 2", 1)
    page.js("api(readerAt(), { method: 'DELETE' }).then(look)")
    page.wait("$('#reader').classList.contains('gone')")
    assert page.js("$('#pageText p').textContent") == "Prepaid costs isn't here any more."
    shot(page, "gone")
    page.click("#pageText button")
    page.wait("!reader.id && !$('#library').classList.contains('hidden')")
    page.js("location.hash = '#materials/no-such-file/p3'")
    page.wait("$('#reader').classList.contains('gone')")
    assert page.js("$('#pageText p').textContent") == "This file isn't in this subject any more."
    expected(page, *["404"] * len(page.failed))
    page.key("Escape")
    page.wait("!reader.id")
    print("ok  a file that changes while it is open is shown as it is now, and one that has gone says so")


def books(page):
    """A book club, with a book in three files."""
    ids = dict(page.js("state.subjects.map((s) => [s.name, s.id])"))
    go(page, "Harbour", 18)
    page.js(f"setSubject({json.dumps(ids['Reading Circle'])})")
    page.wait(f"!reader.id && library.data && {NAMES}.length === 5")
    assert page.js("location.hash") == "#materials", "another subject's list, not a page of a file it hasn't got"
    # Where they were in a file belongs to that file, not to one in another subject that is called the same.
    page.js("location.hash = '#materials/exam-guide'")
    page.wait("reader.shown && reader.file.name === 'Exam guide.txt'")
    assert page.js("[reader.page, reader.file.page_count]") == [1, 2], page.js("[reader.page, reader.file.page_count]")
    page.js("editContents(); location.hash = '#materials/the-lamplighter/p1'")
    page.wait("reader.file?.called === 'The Lamplighter'")
    go(page, "Harbour Street, part 3", 1)
    page.click("#hereBtn")
    page.wait(f"{NOTICES}.includes(\"You've read up to page 1. The tutor gives nothing away after it.\")")
    page.wait("$('#hereBtn').textContent === \"You're here\" && $('#hereBtn').getAttribute('aria-disabled') === 'true'")
    go(page, "Harbour Street, part 2", 2)
    page.click("#hereBtn")
    page.wait("library.data.items.filter((m) => m.position).length === 1 && $('#hereBtn').textContent === \"You're here\"")
    at = "Object.fromEntries(library.data.items.filter((m) => m.position).map((m) => [m.name, m.position.page]))"
    assert page.js(at) == {"Harbour Street, part 2.epub": 2}, page.js(at)
    page.wait(f"{NOTICES}.filter((t) => t.startsWith(\"You've read up to\")).length === 1")
    looks(page, "book")
    undo(page, "You've read up to page 2.")
    page.wait("library.data.items.find((m) => m.position)?.name.endsWith('part 3.epub') && $('#hereBtn').textContent === \"I'm here\"")
    go(page, "The Lamplighter", 1)
    page.wait("$('#reader').classList.contains('one')")
    looks(page, "one-page")
    page.js(f"setSubject({json.dumps(ids['Bookkeeping Basics'])})")
    page.wait(f"!reader.id && library.data && {NAMES}.length > 9")
    go(page, "Exam guide", 1)
    assert not page.js("!!document.querySelector('#contents .r-draft')"), "the contents being put right are the other file's"
    print("ok  in a book club they say how far they have read, also in a book of several files")


def low(page):
    """A window with little height, as with a phone on its side."""
    page.size(844, 390, touch=True)
    go(page, "Harbour", 18)
    assert page.js("document.documentElement.scrollWidth") <= 844
    assert page.js("$('#pageText').getBoundingClientRect().height") > 250, "the page itself has most of the room"
    shot(page, "low")
    page.size(1440, 900)
    print("ok  in a low window the page keeps its room")


def prepare(sid):
    from tutor import store

    fill(sid)
    circle = store.create_subject("Reading Circle", "", style="discussion")["id"]
    for n in range(1, 4):
        evenings = [(f"Evening {2 * n - 1 + k}", SAID * 3) for k in range(2)]
        put(circle, f"Harbour Street, part {n}.epub", epub("Harbour Street", evenings), 4 - n)
    put(circle, "The Lamplighter.txt", "\n\n".join(SAID[:2]).encode(), 5)
    put(circle, "Exam guide.txt", "\n\n".join(SAID * 5).encode(), 6)
    assert textbook()


with open_page(prepare, width=1440, height=900) as page:
    for part in (opening, paragraphs, tables, turning, contents, finding, views, pictures, fixing, changing, books, low, asking):
        part(page)
print("Reader page tests passed.")
