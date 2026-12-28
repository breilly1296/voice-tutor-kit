"""Every drawing the whiteboard has, with made-up content, on one page: for looking at after a change to the renderer
(tutor/board.py, tutor/drawings.py) or to its styles (web/css/board.css). board_look_test.py opens it at two widths.

    .venv\\Scripts\\python tests\\board_gallery.py gallery.html
"""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tutor import board  # noqa: E402

BOARDS = [
    ("Text", """## Closing the month at Northwind Repairs
Three things to do **before** the books close:
1. Count the parts on the shelf
   - spark plugs and belts
   - the box under the stairs
2. Record what is owed but not billed
3. ~~Order more parts~~ (next month)

| Account | Before | After | Change |
|---|---|---|---|
| Cash | 12,000 | 9,500 | (2,500) |
| Parts on hand | 3,200 | 4,150 | 950 |
| **Total** | **15,200** | **13,650** | **(1,550)** |

> A cost belongs to the month it helped to earn,
>   not to the month it was paid in.

Water is H<sub>2</sub>O, and 3^2 + 4^2 = 5^2. The word to notice is ==earned==.
- [x] Parts counted
- [ ] Bills sent

---
Income went up ✓ and cash went down ✗. Both are true."""),
    ("Boxes to fill in", """Parts used = 3,200 + 1,900 − ? = ?

The balance sheet shows a ?[moment|period], the income statement a ?[moment|period].

| Item | Budget | Actual | Difference |
|---|---|---|---|
| Labour | 4,000 | 4,350 | ? |
| Parts | 1,500 | ? | (120) |
| Rent | 900 | 900 | ?[none|unfavourable] |

In your own words, why did labour cost more?
____"""),
    ("One box", "A repair costs 80 and is billed at 120. The markup on cost is ?%"),
    ("Timeline to scale", """```timeline
{"title": "Thayer Co.: one repair, from the call to the cheque", "points": [["Day 0", "A van breaks down"],
 ["Day 12", "The parts arrive"], ["Day 20", "The van is back"], ["Day 56", "The customer pays"]],
 "spans": [{"from": 0, "to": 2, "label": "In the shop"}, {"from": 2, "to": 3, "label": "The bill is open"},
           {"from": 1, "to": 3, "label": "Parts paid for, no money yet"}]}
```"""),
    ("Timeline, long", """```timeline
{"title": "The Harlow canal", "points": [["1791", "First survey", "Paid for by three mill owners"], ["1793", "Act passed"],
 ["1794", "Digging starts at both ends"], {"date": "1801", "label": "Opens to boats", "mark": true},
 ["1838", "The railway arrives"], ["1840", "Tolls halved"], ["1889", "Last cargo"]],
 "spans": [{"from": "1794", "to": "1801", "label": "Seven years of digging"}, {"from": 3, "to": 6, "label": "In use"}]}
```"""),
    ("Timeline, not all of it known", """```timeline
{"points": [["6:30", "Leave the hut"], ["9:00", "At the pass"], ["Later", "Weather turns"], ["?", "Back by"]]}
```"""),
    ("Number line", """```timeline
{"title": "5 + 3 − 9", "points": [["-2", ""], ["-1", ""], ["0", ""], ["1", ""], ["2", ""], ["3", ""], ["4", ""],
 {"at": "5", "mark": true}, ["6", ""], ["7", ""], ["8", ""]],
 "arrows": [["5", "8", "+3"], ["8", "-1", "−9"]]}
```"""),
    ("T-accounts", """```taccount
{"accounts": [
 {"name": "Accounts receivable", "debits": [["Beginning balance", 5000], ["Repairs billed", 12000]],
  "credits": [["Collected", 11760], ["Written off", 240]]},
 {"name": "Unearned revenue", "debits": [["Work done", 700]],
  "credits": [["Beginning balance", 1900], ["Deposits taken", "?"]], "balance": "?"}]}
```"""),
    ("Journal entries", """```entry
{"entries": [
 {"date": "March 3", "lines": [["Cash", 11760, null], ["Sales discounts", 240, null], ["Accounts receivable", null, 12000]],
  "memo": "Collected within the discount period"},
 {"date": "March 31", "lines": [["Depreciation expense", "?", null], ["?", null, 400]]}]}
```"""),
    ("Working", """```calc
{"title": "What the van is worth on the books", "prefix": "$", "lines": [["Cost", 24000], ["Less: worth at the end", 4000],
 ["To be spread over 5 years", 20000, "total"], ["Per year", 4000, "", "20,000 ÷ 5"], ["After 2 years", "?", "final"]]}
```"""),
    ("Working, with bars", """```calc
{"title": "From sales to profit", "bars": true, "lines": [["Sales", 18200], ["Parts", -6100], ["Labour", -7400],
 ["Gross profit", 4700, "total"], ["Rent and power", -1900], ["Sale of an old lift", 650], ["Profit", 3450, "final"]]}
```"""),
    ("Flow, down", """```flow
{"title": "Taking in a repair", "steps": ["Write down what the customer says",
 {"title": "Look for yourself", "detail": "Their words are a clue, not a finding", "mark": true},
 "Give a price in writing", "Order the parts"]}
```"""),
    ("Flow, across", """```flow
{"direction": "across", "steps": [["Evaporation", "sea to air"], ["Condensation", "air to cloud"], ["Rain", "cloud to land"],
 ["Rivers", "land to sea"]]}
```
```flow
{"direction": "across", "numbered": false, "steps": ["Cash", "Parts", "Bills sent", "Cash"]}
```"""),
    ("Steps to put in order", """```order
Record each sale in the journal
Post the journal to the ledger
List the balances to see that they agree
Write the income statement
```"""),
    ("Decision tree", """```tree
{"title": "Is it a cost of this month?", "q": "Has the work been done?", "no": "Not yet a cost",
 "yes": {"q": "Was it done this month?", "yes": "This month's cost",
         "no": {"q": "Is last month closed?", "yes": "Correct last month", "no": "?"}}}
```"""),
    ("Decision tree with branches", """```tree
{"q": "Which rock is it?", "branches": [
 {"label": "Crystals you can see", "then": {"q": "Light or dark?", "branches": [["Light", "Granite"], ["Dark", "Gabbro"]]}},
 {"label": "Layers", "then": {"q": "Does it fizz in acid?", "yes": "Limestone", "no": "Shale"}},
 {"label": "Glassy", "then": "Obsidian"}]}
```"""),
    ("Bar chart", """```chart
{"title": "Repairs per quarter", "labels": ["Q1", "Q2", "Q3", "Q4"], "values": [42, 57, 61, "?"]}
```"""),
    ("Bar chart, two series", """```chart
{"title": "Northwind Repairs", "type": "bar", "labels": ["Year 1", "Year 2", "Year 3"], "prefix": "$",
 "series": [{"name": "Income", "values": [95000, 110000, 142000]},
            {"name": "Cash from work", "values": [70000, 118000, -12500]}]}
```"""),
    ("Bar chart, long names", """```chart
{"title": "Where the hours went", "values": ["12%", "18%", "61%", "9%"],
 "labels": ["Waiting for parts", "Repairs under warranty", "Paid repairs", "Cleaning and tidying"]}
```"""),
    ("Line chart", """```chart
{"title": "Hours of daylight", "type": "line", "labels": ["Jan", "Mar", "May", "Jul", "Sep", "Nov"], "suffix": " h",
 "series": [{"name": "Harlow", "values": [8.1, 11.9, 15.8, 16.2, 12.6, 8.9]},
            {"name": "Port Ellis", "values": [10.7, 11.8, 13.1, 13.2, 12.2, 10.9]}]}
```"""),
    ("Line chart, cut scale", """```chart
{"title": "Price of a tonne of copper", "type": "line", "labels": ["2019", "2020", "2021", "2022"], "prefix": "$",
 "values": [6000, 6180, 9310, 8820]}
```"""),
    ("Formulas", """```formula
Quick ratio = (Cash + Receivables) / Current liabilities
= (4,000 + 6,500) / 7,000
= ?
```
```formula Present value
PV = FV / (1 + r)^n  // r: the rate for one period
time = 120 ~~km~~ × 1 h / (80 ~~km~~)
c = √(a^2 + b^2)
Payout per share = Dividends / (Shares issued − Treasury shares) × (1 − Tax / 100)
```"""),
    ("Passage", """```passage The Ferryman, lines 11 to 17
11 He rowed because the ==river asked him to==,  // who decides here?
and what the river asks it asks but once.
    The lamp went out. He did not light it.

...
16 By morning there were two men in the boat
and neither one could say which one had come.  // compare line 12
```"""),
    ("Passage, prose", """```passage From a letter to the parish, 1802
The bridge is not safe, nor has it been these four winters. I say so in every letter, and for every letter I am thanked.
```"""),
    ("Choices", """```choices
Which of these is a cost of the month of March?
A. Rent for March, paid in February
B. A lift bought in March that will last ten years
C. Parts ordered in March and delivered in April
```"""),
    ("Choices, answered", """```answered
A. Rent for March, paid in February [correct]
B. A lift bought in March that will last ten years [picked]
C. Parts ordered in March and delivered in April
```"""),
    ("Coloured boxes", """```rule
Record a cost in the month it helped to earn.
```
```trap
"Paid" and "used up" are ==not== the same thing.
```
```tip
Ask first: what did the money buy?
- something used up is a cost
- something that lasts is kept on the books
```
```example
A year's insurance paid in July: **half** of it belongs to this year.

| Year | Cost |
|---|---|
| This one | 600 |
| Next | 600 |
```"""),
    ("Free-hand drawing", """```svg
<svg viewBox="0 0 420 210"><title>A lever lifting a crate</title>
<line x1="40" y1="110" x2="380" y2="110" stroke="#222" stroke-width="6" stroke-linecap="round"/>
<polygon points="140,113 115,160 165,160" fill="none" stroke="#222" stroke-width="3"/>
<rect x="45" y="62" width="56" height="45" fill="#e8d5b0" stroke="#222" stroke-width="2"/>
<path d="M350 40V98M340 86L350 100L360 86" fill="none" stroke="#c0392b" stroke-width="3"/>
<text x="73" y="50" text-anchor="middle" font-size="16">Load</text>
<text x="350" y="30" text-anchor="middle" font-size="16" fill="#c0392b">Push</text>
<text x="140" y="184" text-anchor="middle" font-size="16">Pivot</text>
<path d="M140 128H345M333 122L346 128L333 134" fill="none" stroke="#2563eb" stroke-width="2"/>
<text x="245" y="148" text-anchor="middle" font-size="16" fill="#2563eb">long arm, small push</text>
</svg>
```"""),
    ("A drawing that can't be drawn", """```timeline
{"points": [["Day 0", "Only one point"]]}
```"""),
]


def page(show: list[tuple[str, str]] = BOARDS) -> str:
    """These boards, each under its name, as one HTML page with all the app's own styles in it."""
    web = ROOT / "web"
    sheets = re.findall(r"/(css/[\w-]+\.css)", (web / "index.html").read_text(encoding="utf-8"))
    styles = "\n".join((web / sheet).read_text(encoding="utf-8") for sheet in sheets)
    boards = [(name, board.draw(source).html) for name, source in show]
    boards.append(("Still being written", board.draft('Cash comes in last.\n\n```timeline\n{"points": [["Day 0"')))
    shown = "\n".join(f'<h3>{name}</h3><div class="panel"><div class="board"><div class="board-part">{html}</div></div>'
                      "</div>" for name, html in boards)
    return f"""<!doctype html><html lang="en"><meta charset="utf-8"><title>Whiteboard gallery</title>
<style>{styles}
body {{ display: block; height: auto; overflow: auto; }}
body > h3 {{ margin: 28px 6px 8px; color: var(--muted); }}
body > .panel {{ padding: 0; border-radius: 0; }}</style>
{shown}</html>"""


if __name__ == "__main__":
    Path(sys.argv[1]).write_text(page(), encoding="utf-8")
