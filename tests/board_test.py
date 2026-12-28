"""The whiteboard renderer: every kind of drawing, input that is slightly off, boxes to fill in, changes to a board, a board
still being written, and that nothing the model writes runs as markup. (How it looks: board_look_test.py.)

    .venv\\Scripts\\python tests\\board_test.py
"""

import base64
import html as html_lib
import json
import re
import sys
import time
from html.parser import HTMLParser
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import board_gallery  # noqa: E402
from tutor import board  # noqa: E402
from tutor.board import append, change, draft, draw  # noqa: E402
from tutor.drawings import _NAMES, KINDS  # noqa: E402
from tutor.live import LiveCall  # noqa: E402
from tutor.shown import Board, put  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  [{str(detail)[:900]}]" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def block(kind, body):
    return f"```{kind}\n{body if isinstance(body, str) else json.dumps(body)}\n```"


def seen(html):
    """What the board says, as a reader sees it: no tags, and none of what is there for a screen reader only."""
    html = re.sub(r'<span class="sr-only">[^<]*</span>|<div class="ch-y".*?</div>', "", html)
    return " ".join(html_lib.unescape(re.sub(r"<[^>]*>", " ", html)).split())


def labels(d):
    return [b["label"] for b in d.boxes]


# --------------------------------------------------------------------------------------------- every block

for name, source in board_gallery.BOARDS[:-1]:  # the last one is there to fail
    d = draw(source)
    figures = re.findall(r"<figure([^>]*)>", d.html)
    keys = re.findall(r'data-key="([^"]+)"', d.html)
    check(f"gallery: {name} is drawn, nothing is reported, and every drawing has a name and a key of its own", not d.problems
          and not d.failed and "undrawn" not in d.html and all("aria-label=" in f or "drawing" in f for f in figures)
          and len(keys) == len(set(keys)) == len(figures) + d.html.count('role="note"'), f"{d.problems} {keys} {figures}")

guide = board.GUIDE
check("the guide is shorter than the 2,987 characters it was, and names every kind",
      len(guide) < 2987 and all(re.search(rf"\b{kind}\b", guide) for kind in _NAMES), len(guide))
check("the guide has no exam wording", not re.search(r"\bexam\b|\bcpa\b|\bmcq\b", guide, re.I))
for line in guide.splitlines():
    if m := re.match(r"- (\w+): (?=\{)", line):
        data = json.JSONDecoder().raw_decode(line[m.end():])[0]
        d = draw(block(m[1], data))
        check(f"the guide's {m[1]} example draws as it stands", not d.problems and not d.failed, d.problems)
check("a book club's guide is the same without the bookkeeping",
      re.findall(r"(?m)^- (?:taccount|entry): .*\n", guide) == [x for x in guide.splitlines(True) if x not in board.CLUB_GUIDE]
      and len(board.CLUB_GUIDE.splitlines()) == len(guide.splitlines()) - 2 and not re.search("taccount|entry", board.CLUB_GUIDE))

# --- T-accounts
T = {"accounts": [{"name": "Accounts receivable", "debits": [["Beginning", 5000], ["Sales", 12000]],
                   "credits": [["Collected", 11760]]}, {"name": "Cash", "debits": [["Collected", 11760]]}]}
d = draw(block("taccount", T))
check("T-account: the balance is worked out (17,000 - 11,760 = 5,240) and stands on its side",
      re.search(r'class="ta-bal debit".*?5,240', d.html) and not d.problems, d.html)
d = draw(block("taccount", {"accounts": [{"name": "Cash", "debits": [["Sales", 500]], "credits": [["Rent", 200]],
                                          "balance": "?"}]}))
check('T-account: "balance":"?" is a box that gives away neither the amount nor the side',
      labels(d) == ["Cash, balance"] and "300" not in d.html and "ta-bal debit" not in d.html, d.html)
d = draw(block("taccount", {"accounts": [{"name": "Cash", "debits": [["Sales", 500]], "credits": [["Rent", 200]],
                                          "balance": 250}]}))
check("T-account: a balance that doesn't fit its entries goes back to the tutor",
      "come to 300 on the debit side" in str(d.problems), d.problems)
d = draw(block("taccount", {"accounts": [{"name": "Cash", "debits": [["Sales", 500]], "credits": [["Rent", 200]],
                                          "balance": False}]}))
check("T-account: no balance is shown when none is wanted", "ta-bal" not in d.html)
for row, words in ((["Sales", 500, "for cash"], "Sales, for cash 500"), (["Sales", 500, None], "Sales 500"),
                   (["Jan 5", "Sales", 500], "Jan 5, Sales 500")):
    d = draw(block("taccount", {"name": "Cash", "debits": [row], "credits": [["Rent", 200]]}))
    check(f"T-account: the amount is the figure, whatever is written behind it, {row}",
          seen(d.html) == f"Dr Cash Cr {words} Rent 200 Balance 300", seen(d.html))
for given in ("300 Dr", "$300 (debit)", {"side": "debit", "amount": 300}, {"debit": 300}, ["Balance", 300]):
    d = draw(block("taccount", {"name": "Cash", "debits": [["Sales", 500]], "credits": [["Rent", 200]], "balance": given}))
    check(f"T-account: a balance that says its side is a number like any other, {given}",
          re.fullmatch(r"Dr Cash Cr Sales 500 Rent 200 Balance \$?300", seen(d.html)) and not d.problems, seen(d.html))
for debits, credits, balance in (([["Sales", 500], ["Balance", 300]], [["Rent", 200]], "300"),
                                 ([["Balance", 1000], ["Sales", 500]], [["Rent", 200]], "1,300"),
                                 ([["Paid", 300]], [["Bought", 1000], ["Ending bal.", 700]], "700")):
    d = draw(block("taccount", {"name": "X", "debits": debits, "credits": credits}))
    check(f"T-account: a balance written as the last entry isn't counted as one, {debits} {credits}",
          seen(d.html).endswith(f"Balance {balance}") and seen(d.html).lower().count("bal") == 1 + (balance == "1,300"),
          seen(d.html))
for name, accounts, empty in (("one with nothing in it", [{"name": "Cash"}], True),
                              ("two with nothing in them", [{"name": "Cash", "debits": []}, {"name": "Sales"}], True),
                              ("one of two, for what they say next", [{"name": "Cash", "debits": [["Sales", 500]]},
                                                                      {"name": "Sales"}], False),
                              ("one with only a balance to start from", [{"name": "Cash", "balance": 900}], False),
                              ("one with a box for its balance", [{"name": "Cash", "balance": "?"}], False),
                              ("one that is to be named", [{"name": "?", "debits": [["Sales", 500]]}], False)):
    d = draw(block("taccount", {"accounts": accounts}))
    check(f"T-account: {name} is {'' if empty else 'not '}reported as empty",
          d.problems == ["taccount: no entry in it and no box to fill in, so they look at an empty cross"] * empty, d.problems)
d = draw(block("taccount", {"name": "Cash", "dr": {"Sales": 500}, "cr": [["Rent", "?"]]}))
check("T-account: a single one needs no list, dr and cr do for debits and credits, and a ? leaves no balance",
      "Sales" in d.html and labels(d) == ["Cash, Rent"] and "ta-bal" not in d.html and not d.problems,
      f"{d.problems} {labels(d)}")

# --- journal entries
d = draw(block("entry", {"date": "Jan 5", "lines": [["Cash", 11760, None], ["Sales discounts", 240, None],
                                                    ["Accounts receivable", None, 12000]], "memo": "Paid within 10 days"}))
check("entry: the credit is indented, the date and the memo are there",
      '<td class="cr">Accounts receivable' in d.html and "Jan 5" in d.html and "Paid within 10 days" in d.html, d.html)
d = draw(block("entry", {"lines": [["Cash", 100, None], ["Revenue", None, 90]]}))
check("entry: debits that aren't the credits are the tutor's to know, not the learner's (it may be the question)",
      "debits come to 100 and the credits to 90" in str(d.problems) and "balance" not in d.html, f"{d.problems} {d.html}")
d = draw(block("entry", {"lines": [["Cash", "?", None], ["?", None, 100]]}))
check("entry: blanks become boxes with names, and no false alarm",
      labels(d) == ["Cash, debit", "Account on line 2"] and not d.problems, f"{labels(d)} {d.problems}")
for lines in ([["Dr", "Cash", 500], ["Cr", "Sales", 500]], [["Cash", 500, "debit"], ["Sales", 500, "credit"]],
              [["Cash", 500], ["Cr. Sales", 500]], [["Cash", 500, 0], ["Sales", "0", 500]],
              [["Cash", 500, "-"], ["Sales", "–", 500]]):
    d = draw(block("entry", {"lines": lines}))
    check(f"entry: an amount stands on its side, however the side or the empty one is written, {lines}", re.search(
        r'<tr><td>Cash</td><td class="num">500</td><td class="num"></td></tr>'
        r'<tr><td class="cr">(Cr\. )?Sales</td><td class="num"></td><td class="num">500</td></tr>', d.html)
          and not d.problems, d.html)
d = draw(block("journal entry", {"debits": {"Cash": 500}, "credits": {"Sales": 500}}))
check("entry: debits and credits as two lists do as well", re.search(r"Cash.*500.*Sales.*500", seen(d.html))
      and not d.problems, d.problems)

# --- calculations: a number is never rounded behind the tutor's back
d = draw(block("calc", {"prefix": "$", "lines": [["Factor", "0.7835"], ["Rate", 0.7835], ["Share", 1234.5], ["Loss", -4000],
                                                 ["Third", 0.333333], ["Big", 1234567]]}))
check("calc: 0.7835 stays 0.7835, money has two decimals or none, a loss stands in brackets",
      all(f">{x}<" in d.html for x in ("0.7835", "$0.7835", "$1,234.50", "($4,000)", "$0.333333", "$1,234,567")), d.html)
d = draw(block("calc", {"lines": [["a", 0.12345678], ["b", 1234567890123456789], ["c", 0.1 + 0.2], ["d", 6.022e23],
                                  ["e", -2.5e-12], ["f", 12345.678]]}))
check("calc: every digit given is shown, but no digits nobody wrote; what is huge or tiny is in powers of ten", re.findall(
    r'<td class="num">([^<]+)</td>', d.html) == ["0.12345678", "1,234,567,890,123,456,789", "0.3", "6.022 × 10²³",
                                                "(2.5 × 10⁻¹²)", "12,345.678"], seen(d.html))
check("calc: a number too long for anything to hold is still shown as it was written", "9" * 12 in draw(
    '```calc\n{"lines": [["a", ' + "9" * 400 + '], ["b", 5]]}\n```').html)
d = draw(block("calc", {"lines": [["Volume variance", -18000, "sold 200 fewer"], ["Labour", 5, "", "a note"],
                                  {"label": "Cost", "value": 9, "detail": "seen"}]}))
check("calc: words where a style belongs, and a fourth part, are kept as notes",
      all(f"<small>{x}</small>" in d.html for x in ("sold 200 fewer", "a note", "seen")) and not d.problems, d.html)
bars = {"bars": True, "lines": [["Sales", 100], ["Less: cost", 60], ["Left", 40, "total"], ["Rent", -10],
                                ["Profit", 30, "final"]]}
d = draw(block("calc", bars))
places = re.findall(r'<i class="(\w+)" style="left:([\d.]+)%;width:([\d.]+)%"></i>', d.html)
check("calc: bars start where the line above left off", places == [("from", "0.00", "100.00"), ("down", "40.00", "60.00"),
                                                                   ("from", "0.00", "40.00"), ("down", "30.00", "10.00"),
                                                                   ("from", "0.00", "30.00")], places)
bars["lines"][2][1] = 45
d = draw(block("calc", bars))
check("calc: no bars where the lines don't come to their total, and the tutor hears of it",
      "calc-bar" not in d.html and "come to 40, not 45" in str(d.problems), d.problems)
bars["lines"][2][1] = "?"
d = draw(block("calc", bars))
check("calc: the bar of a line to work out says nothing about its length", '<i class="ask"></i>' in d.html
      and not re.search(r"\b40\b", seen(d.html)), d.html)

# --- timelines: every word is kept, and distances are true
TL = {"points": [["Day 0", "Sow", "two parts", "and a third"], ["Day 30", "Thin out"], ["Day 40", "Pick"]]}
d = draw(block("timeline", TL))
check("timeline: nothing after the second word of a point is lost", "two parts" in d.html and "and a third" in d.html,
      d.html)
xs = [float(x) for x in re.findall(r"--x:([\d.]+)%", d.html)]
check("timeline: points stand at their true distances (30 days are three times 10)",
      abs((xs[1] - xs[0]) / (xs[2] - xs[1]) - 3) < .02, xs)
for shape in ({"date": "Jan 5", "event": "Sale", "detail": "on credit"},
              {"when": "Jan 5", "title": "Sale", "description": "on credit"},
              {"at": "Jan 5", "text": "Sale", "note": "on credit"}):
    d = draw(block("timeline", {"events": [shape, ["Jan 12", "Paid"]]}))
    check(f"timeline: understands {', '.join(shape)}", all(x in d.html for x in ("Jan 5", "Sale", "on credit"))
          and not d.problems, d.problems)
d = draw(block("timeline", {"points": [[0, "start"], [2, "end"]]}))
check("timeline: a point at 0 keeps its 0", re.search(r'class="tl-at">0<', d.html), d.html)
d = draw(block("timeline", {"points": [["Dec 5", "a"], ["Dec 31", "b"], ["Jan 13", "c"], ["Feb 1", "d"]]}))
xs = [float(x) for x in re.findall(r"--x:([\d.]+)%", d.html)]
check("timeline: January after December is the next year", xs == sorted(xs)
      and abs((xs[1] - xs[0]) / (xs[2] - xs[1]) - 2) < .02, xs)
for points, middle in ((["500 BC", "300 BC", "AD 100"], 1 / 3), (["c. 1200", "1300", "about 1500"], 1 / 3),
                       (["9 million years ago", "3 million years ago", "1 million years ago"], .75),
                       (["9 mya", "3 mya", "1,000,000 ya"], .75), (["1.2 Ga", "600 Ma", "0 Ma"], .5),
                       (["12,000 BP", "9,000 BP", "8,000 BP"], .75), (["5 mA", "10 mA", "25 mA"], .25),
                       (["Day 0", "30 days", "Day 40"], .75), (["3 weeks before", "1 week before", "1 week after"], .5),
                       (["12/31/X1", "1/1/X2", "12/31/X2"], 1 / 365), (["Dec 31, X1", "Jan 1, X2", "Dec 31, X2"], 1 / 365),
                       (["20X1", "20X2", "20X5"], 1 / 4), (["1/1/24", "3/31/24", "12/31/24"], 90 / 365),
                       (["1/1", "3/31", "12/31"], 89 / 364), (["Nov 1", "Dec 31 (year end)", "Jan 30"], 2 / 3),
                       (["9 h", "9 h 30", "14 h"], .1), (["1/8", "1/4", "1/2"], 1 / 3), (["1/4", "2/4", "3/4"], .5),
                       (["4/1", "6/1", "12/1"], 61 / 244), (["3/1", "3/15", "9/1"], 14 / 184),
                       (["10/1", "1/1", "10/1"], .25), (["1/1/X1", "3/1", "10/1"], 59 / 273),
                       (["31/12/2024", "30/1/2025", "30/6/2025"], 30 / 181), (["03/2024", "04/2024", "12/2024"], 31 / 275),
                       (["4th century BC", "1st century", "2nd century"], 5 / 6)):
    d = draw(block("timeline", {"points": points}))
    xs = [float(x) for x in re.findall(r"--x:([\d.]+)%", d.html)]
    check(f"timeline: {', '.join(points)} stand in this order and to scale", all(x in seen(d.html) for x in points)
          and abs((xs[1] - xs[0]) / (xs[2] - xs[0]) - middle) < .01 and "scale" not in d.html, xs)
d = draw(block("timeline", {"points": ["Before 1900", "1900", "1950"], "spans": [[1900, 1950, "a"]]}))
check("timeline: before a year is not that year", "loose" in d.html and d.html.count("tl-bar") == 1, d.html)
d = draw(block("timeline", {"points": ["500 BC", "300 BC", "AD 100"], "spans": [[500, 300, "a"], ["300 BC", 100, "b"]]}))
check("timeline: a span may name a year BC by its number", d.html.count("tl-bar") == 2 and not d.problems, d.problems)
d = draw(block("timeline", {"points": [["Before", "a"], ["During", "b"], ["After", "c"]]}))
check("timeline: points that aren't dates stand evenly, and nothing is claimed or complained about",
      "scale" not in d.html and not d.problems, f"{d.html} {d.problems}")
d = draw(block("timeline", {"points": [["1900", "a"], ["1950", "b"], ["1910", "c"], ["1960", "d"]]}))
check("timeline: dates out of order are drawn evenly, and that is said on the board and to the tutor",
      "Not to scale" in d.html and "evenly spaced" in str(d.problems), d.problems)
d = draw(block("timeline", {"points": [["2/3", "a"], ["3/4", "b"], ["5/6", "c"]]}))
check("timeline: where days can't be told from fractions, that is said on the board and to the tutor",
      "Not to scale" in d.html and "days or fractions" in str(d.problems), d.problems)
check("timeline: that a long gap is cut short where it stands upright is said, and only then",
      [("tl-short" in draw(block("timeline", {"points": points})).html) for points in
       (["4/1", "6/1", "12/1"], ["4/1", "8/1", "12/1"], ["1900", "2000"], ["Before", "During", "After"])] == [True, False, False, False])
d = draw(block("timeline", {"points": [["6:30", "a"], ["9:00", "b"], ["Later", "c"], ["12:00", "d"]]}))
check("timeline: a point without a time breaks the scale only beside it", "Dashed: not to scale" in d.html
      and d.html.count("loose") >= 2, d.html)
d = draw(block("timeline", {"points": [["2", ""], ["-1", ""], ["0", ""]], "arrows": [[2, -1, "3 to the left"]]}))
check("number line: points are put in order, a move is an arrow back, minus signs are minus signs",
      re.search(r">−1<.*>0<.*>2<", d.html) and "arrow back" in d.html and "3 to the left" in d.html
      and 'aria-label="Number line"' in d.html, d.html)
d = draw(block("timeline", {"points": [["Day 0", "a"], ["Day 30", "b"], ["Day 40", "c"]],
                            "spans": [{"from": "Day 0", "to": "Day 30", "label": "waiting"},
                                      {"from": 1, "to": 9, "label": "nowhere"}]}))
check("timeline: a span may name its points, and one to nowhere is reported and left out",
      "waiting" in d.html and "nowhere" not in d.html and "span 2 left out" in str(d.problems), d.problems)
d = draw(block("timeline", {"points": [["Day 0", "Sow"], ["Day 12", "Water"], ["Day 20", "Pick"]],
                            "spans": [[12, 20, "by its day"], [0, 1, "by its place"], ["day 0", "pick", "by its words"]]}))
check("timeline: a span may give the points' numbers, or else their places in the list", not d.problems and re.findall(
    r'<span class="sr-only">([^<]+): </span>', d.html) == ["Day 12 to Day 20", "Day 0 to Day 12", "Day 0 to Day 20"],
    f"{d.problems} {seen(d.html)}")
d = draw(block("timeline", {"points": [["−1", ""], ["1/2", ""], ["2", ""]],
                            "arrows": [["-1", 0.5, "a"], ["0.5", "2", "b"]]}))
check("number line: a minus is a minus however it is written, and a half is 0.5", d.html.count("tl-bar") == 2
      and not d.problems, d.problems)
check("timeline: a number too large for any scale is no reason not to draw", not draw(block("timeline", {
    "points": [["9" * 400, "a"], ["5", "b"]]})).failed)
for at in ("(500)", "$(500)", "1e3"):
    d = draw(block("timeline", {"points": [[at, "a"], ["0", "b"], ["1000", "c"]]}))
    check(f"number line: {at} is drawn", not d.failed and at in seen(d.html), d.problems)
check("number line: (500) is −500, and stands before 0", re.search(r">\(500\)<.*>0<.*>1,000<", draw(block("timeline", {
    "points": [["0", "b"], ["(500)", "a"], ["1,000", "c"]]})).html))
d = draw(block("timeline", {"points": [["Day 0", "Sow"], ["?", "Water"], ["Day 40", "?"]]}))
check("timeline: a date and an event can be asked for", labels(d) == ["when: Water", "Day 40"], labels(d))
d = draw(block("timeline", {"points": [["Day 0", "Order"], ["Day 12", "Work"], ["Day 20", "Bill"], ["Day 56", "Cash"]],
                            "spans": [["Day 0", "Day 20", "On the shelf"], ["Day 20", "Day 56", "Waiting"],
                                      ["Day 12", "Day 56", "Unpaid"]]}))
check("timeline: spans that follow each other share a level, one that overlaps them has its own",
      re.findall(r";--level:(\d)", d.html) == ["0", "0", "1"], d.html)
d = draw(block("timeline", {"points": [[str(i), ""] for i in range(13)],
                            "arrows": [["0", "7", "+7"], ["7", "12", "+5"], ["12", "3", "−9"]]}))
places = [[float(x) for x in m] for m in re.findall(r"--a:([\d.]+)%;--b:([\d.]+)%.*?;--l:([\d.]+)%;--w:([\d.]+)%", d.html)]
middles = [(left + width / 2, a + b / 2) for a, b, left, width in places]
check("number line: the words of a hop stand over its middle, but not in the way of another hop that comes down there",
      [abs(word - hop) < .1 for word, hop in middles] == [False, True, True] and middles[0][0] < places[2][0], middles)

# --- flows, orders and trees
d = draw(block("flow", {"steps": ["1. Order", "2) Check", {"title": "Step 3: Pay"}]}))
check("flow: steps the tutor numbered aren't numbered twice", seen(d.html) == "1 Order 2 Check 3 Pay", seen(d.html))
check("flow: a single step is drawn", "Order" in draw(block("flow", {"steps": ["Order"]})).html)
check("flow: across only when asked and when it fits", "across" not in draw(block("flow", {"steps": ["a", "b"]})).html
      and "flow across" in draw(block("flow", {"steps": ["a", "b"], "direction": "across"})).html
      and "flow across" not in draw(block("flow", {"steps": ["a long step"] * 9, "direction": "across"})).html)
STEPS = ["Record the sale", "Post it to the ledger", "List the balances", "Write the statement"]
d = draw(block("order", "\n".join(STEPS)))
shown = re.findall(r"</i> <span>([^<]+)</span>", d.html)
check("order: every line is there, shuffled, with a place to pick for each, and the same way every time",
      sorted(shown) == sorted(STEPS) and shown != STEPS and [b["options"] for b in d.boxes] == [["1", "2", "3", "4"]] * 4
      and draw(block("order", "\n".join(STEPS))).html == d.html, shown)
check("order: is never shown in the right order", all(re.findall(r"</i> <span>([^<]+)</span>",
                                                                 draw(block("order", "\n".join(x))).html) != x
                                                      for x in ([f"{k}a", f"{k}b", f"{k}c"] for k in range(40))))
d = draw(block("tree", {"q": "Paid yet?", "yes": "Expense", "no": {"q": "Used up?", "yes": "?",
                                                                   "branches": [["Partly", "Split it"]]}}))
check("tree: questions, answers of every sort, and an outcome to fill in",
      seen(d.html).startswith("Paid yet? Yes Expense No Used up? Yes") and "Split it" in d.html
      and labels(d) == ["Used up? Yes"], f"{seen(d.html)} {labels(d)}")

# --- charts: honest scales
d = draw(block("chart", {"labels": ["Y1", "Y2"], "prefix": "$", "values": [95000, 96500]}))
heights = [float(h) for h in re.findall(r"height:([\d.]+)%", d.html)]
check("chart: bars start at zero, so that 95,000 and 96,500 look nearly alike",
      abs(heights[0] / heights[1] - 95 / 96.5) < .001 and "$96,500" in d.html, heights)
d = draw(block("chart", {"type": "line", "labels": ["a", "b"], "values": [95000, 96500]}))
check("chart: a line whose scale is cut says so", "The scale starts at 95,000, not at zero" in seen(d.html), seen(d.html))
d = draw(block("chart", {"type": "line", "labels": ["a", "b"], "values": [95000, 96500], "zero": True}))
check("chart: a line starts at zero when asked", "scale starts" not in d.html)
asked = [draw(block("chart", {"labels": ["a", "b", "c"], "values": [10, 20, v]})) for v in ("?", "$?")]
check("chart: a value to work out is a box, on a bar that says nothing",
      all(labels(x) == ["c"] and "ch-slot ask" in x.html for x in asked), asked[0].html)
d = draw(block("chart", {"title": "T", "labels": ["Y1", "Y2"], "suffix": " h",
                         "series": [{"name": "Income", "values": [5, -2.5]}, {"name": "Cash", "values": [3, None]}]}))
check("chart: two series have a legend, figures on pointing at them, and a table of the numbers",
      d.html.count('class="key') == 2 and 'data-tip="Y2\nIncome: −2.5 h"' in d.html and "Show the numbers" in d.html
      and "−2.5 h</td>" in d.html, d.html)
for shape in ({"data": {"Q1": 5, "Q2": 7}}, {"data": [["Q1", 5], ["Q2", 7]]}, {"labels": ["Q1", "Q2"], "values": [5, 7]},
              {"x": ["Q1", "Q2"], "y": [5, 7]}, {"labels": ["Q1", "Q2"], "series": {"Sales": [5, 7]}},
              {"labels": ["Q1", "Q2"], "datasets": [{"label": "Sales", "data": [5, 7]}]}):
    d = draw(block("bar chart", shape))
    check(f"chart: understands {json.dumps(shape)[:60]}", re.search("Q1.*Q2", d.html, re.S) and 'height:' in d.html
          and not d.problems, d.problems)
d = draw(block("chart", {"type": "pie", "labels": ["a"], "values": [1]}))
check("chart: a kind there isn't is drawn as bars, and the tutor hears of it", "ch-bar" in d.html
      and "no “pie” chart" in str(d.problems), d.problems)
d = draw(block("chart", {"labels": ["a", "b", "c"], "values": [1, "many", 3]}))
check("chart: a value that is no number is a gap, and reported", "ch-bar" in d.html
      and "“many” is not a number" in str(d.problems), d.problems)
html = draw(block("chart", {"type": "line", "labels": [str(y) for y in range(1990, 2012)], "values": list(range(22))})).html
check("chart: of many labels every second is shown, on a narrower board every fourth", "--wide:2;--half:4;--phone:4" in html
      and html.count('"ch-x off"') == 11 and html.count('"ch-x half-off"') == 5, html[:300])
d = draw(block("chart", {"labels": ["Y1", "Y2"], "series": [{"name": "Income", "values": [95, "?"]},
                                                            {"name": "Cash", "values": [70, "?"]}]}))
check("chart: two boxes for one label stand above each other, the first on top, each with the colour of its series",
      re.findall(r'style="--i:1;--row:(\d)"><i class="ch-bar s(\d)"></i><span class="ch-v"><i class="key s(\d)">', d.html)
      == [("1", "1", "1"), ("0", "2", "2")] and "--rows:2" in d.html and labels(d) == ["Y2, Income", "Y2, Cash"], d.html)
for names in (["a", "b", "c"], ["Winter tyres and wheels", "Oil", "Lights"]):
    d = draw(block("chart", {"labels": names, "values": [-4, "?", 7]}))
    check(f"chart: beside values below zero, a box doesn't tell on which side the answer is ({names[0]})",
          ('ch-slot ask above' in d.html or '<div class="ch-h ask"><i class="ch-bar s1"></i>' in d.html)
          and len(d.boxes) == 1, d.html)
shown = [seen(draw(block("chart", x)).html) for x in (
    {"labels": ["Mon", "Tue"], "values": [1200, 990], "suffix": " litres an hour"},
    {"labels": ["Mon", "Tue"], "values": [12, 9], "suffix": " h"})]
check("chart: a long unit is said once, a short one with every figure", shown[0].startswith("In litres an hour")
      and shown[0].count("litres") == 1 and "12 h" in shown[1], shown)
many, few = (draw(block("chart", {"labels": list("abcdef")[:n], "values": [1234567] * n, "prefix": "$"})).html
             for n in (6, 2))
check("chart: figures that would meet on a narrow board are not shown there, and a table has them",
      many.count("ch-v half-off") == 6 and "chart-table" in many and "-off" not in few and "chart-table" not in few, many)
marks = re.findall(r"<b>([^<]*)</b></i>", draw(block("chart", {"labels": ["a", "b"], "values": [-400000, 1.4e6],
                                                               "prefix": "$"})).html)
check("chart: the marks of an axis are written alike, but zero is only 0",
      marks == ["−$0.5M", "$0", "$0.5M", "$1.0M", "$1.5M"], marks)
check("chart: trillions", ">$40T<" in draw(block("chart", {"labels": ["a", "b"], "values": [36.2e12, 27e12],
                                                           "prefix": "$"})).html)
d = draw(block("chart", {"labels": ["a", "b"], "values": [0, 5]}))
check("chart: nothing is drawn for 0 but its figure", d.html.count("ch-bar") == 1 and ">0</span>" in d.html, d.html)
check("chart: percent signs on the values are the unit", ">61%<" in draw(block("chart",
                                                                               {"labels": ["Paid repairs, all of them"],
                                                                                "values": ["61%"]})).html)

# --- formulas
d = draw(block("formula", "Quick ratio = (Cash + Receivables) / Current liabilities  // per quarter\n= ? / 7,000"))
check("formula: a real fraction, without the brackets it doesn't need, that reads aloud as one, with its remark",
      re.search(r'class="frac"><span>.*Cash.*</span><span class="sr-only"> over </span><span>Current liabilities</span>',
                d.html) and "(" not in seen(d.html) and 'class="fm-note">per quarter' in d.html, d.html)
check("formula: a box in it is named by what is being worked out, and says where it stands",
      labels(d) == ["Quick ratio, top of the fraction"], labels(d))
for source, said in (("PV = FV / (1 + r)^n", "PV = FV (1 + r ) n"), ("A = 3 x 4", "A = 3 × 4"),
                     ("∫ 2 x dx = 9", "∫ 2 x dx = 9"), ("Days = 365 / Turnover", "Days = 365 Turnover"),
                     ("Cost-plus price = Cost + Markup", "Cost-plus price = Cost + Markup"),
                     ("Cost of goods sold (COGS) = a", "Cost of goods sold (COGS) = a"),
                     ("$$\\frac{\\text{Net income}}{Equity}$$", "Net income Equity"), ("a != b", "a ≠ b"),
                     ("Change = End - Start", "Change = End − Start")):
    d = draw(block("formula", source))
    check(f"formula: {source}", seen(d.html) == said and not d.problems, seen(d.html))
d = draw(block("formula", "x = (−b ± Cost per unit × (1 + r)) / −2"))
check("formula: the minus of a negative number has no space behind it, names and brackets are not split between lines",
      '−<i>b</i> <span class="fm-op">±</span>&nbsp;<span class="nb">Cost per unit</span>' in d.html
      and "<span>−2</span>" in d.html and re.search(r'<span class="fm-in">\(1 .*?<i>r</i>\)</span>', d.html), d.html)
check("formula: a space between two parts stays one, with marks round one of them too", "120 km" in seen(draw(block(
    "formula", "time = 120 ~~km~~ × 1 h")).html) and "Cash paid" in seen(draw(block("formula", "**Cash** paid = 5")).html))
check("formula: a line of LaTeX on its own is drawn as one",
      'class="frac"' in draw("So:\n\n$$\\frac{a}{b} = c$$\n\nDone.").html)
check("formula: LaTeX among words is reported", all("formula block" in str(draw(text).problems) for text in (
    "Here $\\frac{a}{b}$ is small.", "$\\mu$ is the mean and $\\sigma$", "The size $n$ is 5", "So \\(x^2\\) grows"))
      and not draw("It costs $5 and $6, C:\\temp\\new, `$name$`").problems)


def read(source):
    """A formula on one line, as it is drawn: [top | bottom] is a fraction, ^{} raised, _{} lowered, √{} under a root."""
    marks = {'span class="frac"': "[]", 'span class="tall"': "()", 'span class="root"': ("√{", "}"), "sup": ("^{", "}"),
             "sub": ("_{", "}")}
    drawn = draw(block("formula", source)).html.replace('<span class="sr-only"> over </span>', " | ")
    out, ends = "", []
    for end, tag, text in re.findall(r"<(/?)([^>]*)>|([^<]+)", re.sub(r'<span class="sr-only">[^<]*</span>', "", drawn)):
        if end:
            out += ends.pop()
        elif tag.startswith("input"):
            out += "?"
        elif tag:
            opens, closes = marks.get(tag, ("", ""))
            out, ends = out + opens, [*ends, closes]
        out += html_lib.unescape(text)
    return " ".join(out.split())


for source, drawn in (("n = ln(2) / ln(1.05)", "n = [ln(2) | ln(1.05)]"), ("1 / g(x + 1)", "[1 | g(x + 1)]"),
                      ("s² = Σ(x − m)² / (n − 1)", "s² = [Σ(x − m)^{2} | n − 1]"),
                      ("x² = Σ((O − E)² / E)", "x² = Σ([(O − E)^{2} | E])"),
                      ("nPr = n! / (n − r)!", "nPr = [n! | (n − r)!]"), ("A = (a + b)h / 2", "A = [(a + b)h | 2]"),
                      ("p(1 − p) / n", "[p(1 − p) | n]"), ("A = 1/2(a + b)h", "A = [1 | 2](a + b)h"),
                      ("z = √n(x − m) / s", "z = [√{n}(x − m) | s]"), ("Tax (5 + 3) / 2", "Tax [5 + 3 | 2]")):
    check(f"formula: what stands right behind a name or a bracket goes with it to its side of the line, {source}",
          read(source) == drawn, read(source))
for source, drawn in (("KE = 1/2 mv²", "KE = [1 | 2] mv²"), ("V = 4/3 πr^3", "V = [4 | 3] πr^{3}"),
                      ("3 1/2 × 8 1/4%", "3 [1 | 2] × 8 [1 | 4]%"), ("1/3 of $900", "[1 | 3] of $900"),
                      ("F = 9/5C + 32", "F = 9/5C + 32"), ("r^2/4 + 120 km / 2 h", "[r^{2} | 4] + [120 km | 2 h]"),
                      ("Balance 12/31 = Balance 1/1/20X1 × 3/12", "Balance 12/31 = Balance 1/1/20X1 × [3 | 12]")):
    check(f"formula: a simple fraction is a number of its own, and doesn't take in the words round it, {source}",
          read(source) == drawn, read(source))
for source, drawn in (("120 ~~km~~ × 1,000 m / 1 ~~km~~", "120 km × [1,000 m | 1 km]"),
                      ("120 ~~km~~ / 2 h", "[120 km | 2 h]"),
                      ("= 1,200 / ~~600~~ 800", "= [1,200 | 600 800]"), ("= 1,200 / ~~600~~ ?", "= [1,200 | 600 ?]"),
                      ("ROA = **Net income** / Average **total assets**", "ROA = [Net income | Average total assets]"),
                      ("1/2 ~~m~~ v²", "[1 | 2] m v²")):
    check(f"formula: a word struck out or marked stays with the one beside it, {source}",
          read(source) == drawn, read(source))
for source, drawn in (("x̄ ± z* × σ / √n", "x̄ ± z* × [σ | √{n}]"), ("x̄ ± t*·s / √n", "x̄ ± t* · [s | √{n}]"),
                      ("f(x*) = z*", "f(x*) = z*"), ("z^{*} = 1.96", "z^{*} = 1.96"),
                      ("a * b*c = 2* 3", "a × b × c = 2 × 3")):
    check(f"formula: the star of a critical value isn't a times sign, {source}", read(source) == drawn, read(source))
for source, drawn in (("log_2 n / 2", "[log_{2} n | 2]"), ("n / log_2 n", "[n | log_{2} n]"),
                      ("1 / sin^2 (x + 1)", "[1 | sin^{2} (x + 1)]"), ("F = G m_1 m_2 / r^2", "F = [G m_{1} m_{2} | r^{2}]"),
                      ("10^3 kg / 5 m^3", "[10^{3} kg | 5 m^{3}]"), ("S = n/2 (a_1 + a_n)", "S = [n | 2] (a_{1} + a_{n})"),
                      ("x^2 / r^2 y", "[x^{2} | r^{2}] y"), ("lim_(x→0) sin x / x", "lim_{x → 0} [sin x | x]"),
                      ("PV = FV / (1 + r)^(n", "PV = [FV | (1 + r)^{n}]"), ("a (b + √(c", "a (b + √{c})")):
    check(f"formula: what a power or an index is on isn't torn from what comes after it, {source}",
          read(source) == drawn, read(source))
for source, drawn in (("∫ 1/x dx = ln x", "∫ [1 | x] dx = ln x"), ("∫_0^1 x^2 / 2 dx", "∫_{0}^{1} [x^{2} | 2] dx"),
                      ("∫ dx / x", "∫ [dx | x]"), ("Σ 1/n^2", "Σ [1 | n^{2}]"), ("Σ x / n", "[Σ x | n]"),
                      ("dy / dx = 2x", "[dy | dx] = 2x")):
    check(f"formula: ∫ and Σ stand before the whole fraction, {source}", read(source) == drawn, read(source))
for source, drawn in (("m = Σ_(i=1)^n x_i / n", "m = Σ_{i = 1}^{n} [x_{i} | n]"), ("a_(n+1)^2", "a_{n + 1}^{2}"),
                      ("e^(−x/2)(1 + y)", "e^{−[x | 2]}(1 + y)")):
    check(f"formula: an index and a power on one letter are both there, {source}", read(source) == drawn, read(source))
for source, drawn in ((r"$$PV = \frac{FV}{(1 + r)^{n}}$$", "PV = [FV | (1 + r)^{n}]"),
                      (r"$$\sigma = \sqrt{\frac{\sum (x_i - \mu)^2}{N}}$$", "σ = √{[∑ (x_{i} − μ)^{2} | N]}"),
                      (r"\[\bar{x} = \frac{\sum_{i=1}^{n} x_i}{n} \neq 1{,}000\%\]",
                       "x̄ = [∑_{i = 1}^{n} x_{i} | n] ≠ 1,000%"),
                      (r"$z = \frac{\hat{p} - p}{\sqrt{p(1 - p)/n}}$", "z = [p̂ − p | √{[p(1 − p) | n]}]"),
                      (r"x = -\tfrac{b}{2}\left(1 \pm \ln(c)\right)", "x = −[b | 2] (1 ± ln(c))")):
    d = draw(source if source[0] in "$\\" else block("formula", source))
    check(f"formula: LaTeX is read, {source}", read(source) == drawn and not d.problems, (read(source), d.problems))
check("formula: LaTeX that can't be read is reported", r"\begin, \end can't be read" in str(draw(block(
    "formula", r"A = \begin{array}{c} 1 \end{array}")).problems).replace("\\\\", "\\"))
check("formula: a box in a fraction written in LaTeX says where it stands", labels(draw(block(
    "formula", r"PV = \frac{?}{(1 + r)^{?}}"))) == ["PV, top of the fraction", "PV (2 of 2)"]
      and labels(draw(block("formula", r"\frac{?}{100} = 0.5"))) == ["top of the fraction"])
check("formula: a letter looks the same with a bar or a hat on it as without", all(re.search(f"<i[^>]*>{x}</i>", draw(block(
    "formula", f"SE = {x} / 2{x}")).html) for x in ("x", "x\u0304", "p\u0302")))
check("formula: and so it is below another", "s</i><sub>x\u0304</sub>" in draw(block("formula", "s_x\u0304 = s / √n")).html)
check("formula: a box is named by one letter too, whatever stands on it, and by a sum without a name", labels(draw(block(
    "formula", "x\u0304 = ?\nE(X) = ?\n20% × 300 = ?"))) == ["x\u0304", "E(X)", "20% × 300"])
for source, drawn in (("S = {1, 2, 3}", "S = {1, 2, 3}"), ("{x | x > 0} ∩ {2, 4}", "{x | x > 0} ∩ {2, 4}"),
                      ("x_{n + 1} = {a + b} / √{y}", "x_{n + 1} = [a + b | √{y}]")):
    check(f"formula: the braces of a set are there, and not those that only hold a term together, {source}",
          read(source) == drawn, read(source))
check("formula: one that comes as JSON is still read", read({"lines": ["a = b / c"]}) == "a = [b | c]")
for source, drawn in (("Na+ + Cl- → NaCl", "Na+ + Cl− → NaCl"),
                      ("Ca^2+ + 2 Cl^- → CaCl2", "Ca^{2+} + 2 Cl^{−} → CaCl2"),
                      ("P(D|+) = 0.9", "P(D|+) = 0.9"), ("pH = −log[H+]", "pH = −log[H+]"),
                      ("Years 1–3 = 3 × -5", "Years 1–3 = 3 × −5"), ("a - b + x^2 - 1", "a − b + x^{2} − 1"),
                      ("Na+ / K+", "[Na+ | K+]"), ("SO4^(2-)", "SO4^{2−}")):
    check(f"formula: a sign that belongs to a word stays on it, {source}", read(source) == drawn, read(source))
d = draw(block("formula", "ROE = $? / $320,000\nRate = ?% / 4"))
check("formula: a box is on its side of the line together with its $ or its %, and says so",
      read("ROE = $? / $320,000") == "ROE = [$? | $320,000]" and read("Rate = ?% / 4") == "Rate = [?% | 4]"
      and labels(d) == ["ROE, top of the fraction", "Rate, top of the fraction"], (labels(d), read("Rate = ?% / 4")))

# --- a box written in another way
for source, n in (("$√? = 9$", 1), ("√? = 9 and 100 ±?%", 2), (block("formula", "z = (x̄ − μ) / (s / √?)"), 1),
                  ("Is it √x?", 0)):
    check(f"a ? under a root or behind ± is a box, {source!r}", len(draw(source).boxes) == n, draw(source).html)
TWICE = [["Mar 3", "Cash {}", "note"], ["{}", "Goods", "{}"], ["Dec 2", "Paid {} of it"]]
drawn = [draw(block("timeline", {"points": [[x.format(blank) for x in point] for point in TWICE],
                                 "spans": [{"from": "Mar 3", "to": "Dec 2", "label": f"{blank} days"}]}))
         for blank in ("?", "____", "?[one|two]")]
check("timeline: a box has the same room and the same name, whether it is written ? or ____, and one to pick from the name",
      drawn[0].html == drawn[1].html and len({str(labels(x)) for x in drawn}) == 1, [labels(x) for x in drawn])
check("timeline: a box beside a date that is asked for goes by its place, and not by a question mark",
      labels(drawn[0]) == ["days", "Cash", "when: Goods", "point 2", "Paid"], labels(drawn[0]))
for blank in ("?", "____"):
    check(f"a box goes by its line where the account is asked for as well, {blank}", labels(draw(block(
        "entry", {"lines": [["Cash", 500, None], [blank, None, blank]]}))) == ["Account on line 2", "line 2, credit"])

# --- quoted passages
d = draw(block("passage The Ferryman", "11 He rowed because the ==river asked==,  // who decides?\n    and what it asks\n\n"
                                       "...\nit asks but once.\n16 By morning"))
check("passage: title, line numbers that count on, an indent, a cut that isn't counted, a highlight and a note",
      re.findall(r'class="ps-n">(\d+)<', d.html) == ["11", "12", "13", "16"] and "--in:4" in d.html and "ps-cut" in d.html
      and "<mark>river asked</mark>" in d.html and '<span class="ps-note">who decides?</span>' in d.html
      and ">The Ferryman<" in d.html, d.html)
for source in ("28 June 1914. The Archduke was shot.\nWe heard at noon.", "3 May 1915\nWe marched all day.",
               "1914 was a hot summer.\nNobody spoke of war.", "100 years ago\nit rained"):
    d = draw(block("passage", source))
    check(f"passage: a date a text begins with isn't the number of its line, {source!r}",
          "ps-n" not in d.html and seen(d.html) == source.replace("\n", " "), seen(d.html))
d = [draw(block("passage", source)) for source in ("3 May the road rise up", "5 Mary, Mary,", "1023 and the sea")]
check("passage: and a line that only sounds like one keeps its number",
      [re.findall(r'ps-n">(\d+)', x.html) for x in d] == [["3"], ["5"], ["1023"]], [seen(x.html) for x in d])
d = draw(block("passage", "The first line has 3 words\n1802 was a cold year"))
check("passage: a number inside unnumbered lines is part of the text", "ps-n" not in d.html and "1802 was" in d.html, d.html)

# --- answer choices
d = draw(block("choices", "Which one?\n**A.** first\n- B) second\n(c) third\n   and more"))
check("choices: letters however they are written, the question above them, a second line of one",
      re.findall(r'<button type="button" class="choice" data-choice="(\w)">', d.html) == ["A", "B", "C"]
      and '<p class="ch-q">Which one?</p>' in d.html and "third and more" in d.html, d.html)
check("choices: without letters, or as an object, they get their letters",
      all(draw(block("choices", x)).html.count("<button") == 2
          for x in ("first\nsecond", '{"A": "first", "B": "second"}', '["first", "second"]')))
for lines in ("?\nA - An asset\nB - An expense", "?\n- An asset\n- An expense", "?**\nAn asset\nAn expense"):
    d = draw(block("choices", ("**" if "**" in lines else "") + "Which is it" + lines))
    check(f"choices: the question above them isn't one, also where they have no letters or a dash behind these, {lines!r}",
          d.html.count("<button") == 2 and seen(d.html) == "Which is it? A An asset B An expense", seen(d.html))
check("choices: A − B isn't B with the letter A, and one of them may be a question", seen(draw(block(
    "choices", "A - B\nB - A\nA + B")).html) == "A A - B B B - A C A + B" and draw(block(
        "choices", "Who pays?\nWho owns it?\nWho uses it?")).html.count("<button") == 3)
d = draw(block("choices", "A. right one [correct]\nB. other"))
check("choices: the right one isn't given away while the question is open", "correct" not in d.html
      and "answered" in str(d.problems), d.html)
d = draw(block("answered", "A. taken [picked]\nB. right [correct]\nC. other"))
check("answered: what was picked and what is right are marked in words, and nothing can be tapped", "<button" not in d.html
      and re.search(r'class="choice picked">.*your answer.*class="choice correct">.*>correct<', d.html), d.html)

# --- free-hand drawings
SVG = '<svg viewBox="0 0 200 60"><title>A line</title><line x1="10" y1="30" x2="190" y2="30" stroke="#000"/>%s</svg>'


def picture(body):
    d = draw(block("svg", body))
    data = d.html.split("base64,")[1].split('"')[0] if "base64," in d.html else ""
    return d, base64.b64decode(data).decode("utf-8")


d, svg = picture(SVG % "")
check("svg: an image with a size and the title as its description", 'alt="A line"' in d.html and 'width="200"' in d.html
      and not d.problems, d.html[:300])
d, svg = picture(SVG % '<text x="20" y="20">R&D costs < 5 &nbsp;%</text>')
check("svg: a bare & or <, and HTML's names for characters, are mended", "R&amp;D costs &lt; 5" in svg and not d.problems,
      f"{d.problems} {svg[:300]}")
d, svg = picture(SVG % '<text x="150" y="20" font-size="16">Words past the edge</text>')
width = float(re.search(r'viewBox="[-\d.]+ [-\d.]+ ([\d.]+)', svg)[1])
check("svg: a frame too small for its words grows", width > 270, svg[:200])
d, svg = picture(SVG % ('<text x="20" y="20" fill="white">On nothing</text><rect x="0" y="40" width="100" height="20" '
                        'fill="#234"/><text x="10" y="55" fill="#fff" font-size="12">On dark</text>'))
check("svg: white words on nothing turn dark, those on a dark shape stay", re.search(r'fill="#222222"[^>]*>On nothing', svg)
      and re.search(r'fill="#fff"[^>]*>On dark', svg), svg)
d, svg = picture(SVG % '<text x="20" y="20">First words</text><text x="25" y="22">Second words</text>')
check("svg: words over words are reported", "“Second words” lie over “First words”" in str(d.problems), d.problems)
d, _ = picture(SVG % ('<text x="100" y="30" text-anchor="middle" font-size="16">Middle & "more"</text>'
                      '<text x="9" y="9" transform="rotate(9)">Turned</text>'))
spots = json.loads(html_lib.unescape(re.search(r' data-words="([^"]*)"', d.html)[1]))
check("svg: the page gets the words with their places in the picture, where they are known", len(spots) == 1
      and spots[0][0] == 'Middle & "more"' and abs(spots[0][1] + spots[0][3] / 2 - 50) < .2 and 20 < spots[0][2] < 50, spots)
for page in ('<rect width="100%" height="100%" fill="white"/>', '<rect class="bg" x="0" y="0" width="200" height="60"/>'):
    d, svg = picture((SVG % ('<style>.bg { fill: #fafafa }</style>' + page + '<rect width="90" height="60" fill="white"/>'))
                     .replace("<svg ", '<svg style="background: #fff; opacity: 1" '))
    check("svg: a white page behind it is taken away, so that it isn't a black one on the board; a white box stays",
          svg.count("fill: none") == 1 and "background" not in svg and "opacity: 1" in svg
          and '<rect width="90" height="60" fill="white"' in svg, svg)
PALE = ('<style>.axis { stroke: #fff }</style><path class="axis" d="M9 9V50"/><g stroke="white" fill="none"><path d="M9 9h9"'
        '/></g><marker id="m"><rect width="9" height="9" fill="white"/></marker><circle r="4" fill="white"/>'
        '<polygon points="9,9 18,9 9,18" fill="white"/>%s')
d, svg = picture((SVG % PALE).replace("#000", "white"))
check("svg: a picture drawn in white lines turns dark, with its dots and the heads of its arrows",
      "white" not in svg and svg.count("stroke: #222222") == 3 == svg.count("fill: #222222"), svg)
for dark in ('<path d="M9 9h99" stroke="#a32"/>', '<path d="M9 9h99v9z" fill="#a32"/>'):
    d, svg = picture((SVG % PALE % dark).replace("#000", "white"))
    check("svg: but white lines stay where there is something dark, to set it off or to cross it", "#222222" not in svg, svg)


def places(body):
    """What the tutor is told of a picture with these words in it, and where the page finds them, in percent."""
    d, _ = picture(SVG % body)
    return d.problems, {words: place for words, *place in json.loads(html_lib.unescape(
        re.search(r' data-words="([^"]*)"', d.html)[1]))}


told, at = places('<text x="20" y="20">Accrual<tspan x="20" dy="18">only</tspan></text><text x="90" y="20">Area = <tspan '
                  'font-weight="bold">12</tspan> m<tspan dy="-5" font-size="10">2</tspan></text>')
check("svg: a label of two lines, and one with a bold word or a small figure in it, stands where it is set, and the tutor "
      "isn't told that its words lie over each other", not told and list(at) == ["Accrual", "only", "Area = 12 m2"]
      and at["only"][1] == at["Accrual"][1] + 30 and at["only"][0] == at["Accrual"][0] == 10
      and at["Area = 12 m2"][2] > 40, f"{told} {at}")
told, at = places('<style>/* small */ .mid, .low { font: 10px serif; text-anchor: middle }</style>'
                  '<g transform="translate(100, 10)"><text class="mid" x="0" y="10">Centre</text></g>'
                  '<text x="50%" y="50" font-size="1em" text-anchor="middle">Below</text>')
check("svg: and so does one in a group that is moved, one whose look comes from the picture's <style>, and one at 50%",
      not told and {words: round(place[0] + place[2] / 2) for words, place in at.items()} == {"Centre": 50, "Below": 50}
      and 13 < at["Centre"][3] < 20 and 20 < at["Centre"][1] < 25, f"{told} {at}")
check("svg: a number of hundreds of digits doesn't give the page a place that isn't one",
      "NaN" not in str(places(f'<text x="{"9" * 400}" y="20" text-anchor="end">Far</text>')).replace("nan", "NaN"))
check("svg: the same words twice in one place, for a rim round them, aren't reported",
      not places('<text x="9" y="20" stroke="white">Cash</text><text x="9" y="20">Cash</text>')[0])
check("svg: a ? in it is no box, and the tutor hears so", [
    "not a box" in str(picture(SVG % f"<text>{words}</text>")[0].problems) for words in ("?", "Mass = ?", "Which way?")]
      == [True, True, False])
check("svg: without a size it is refused, with what to give, and 100% is none", all(
    "viewBox" in str(draw(block("svg", f"<svg {size}><circle r='4'/></svg>")).problems)
    for size in ("", "width='100%' height='90'")))
check("svg: one cut off half-way is refused", "cut off" in str(draw(block("svg",
                                                                          '<svg viewBox="0 0 9 9"><circle')).problems))

html = draw(block("svg", '<svg width="400px" height="240px"><circle cx="50" cy="50" r="40"/></svg>')).html
check("svg: one without a viewBox gets one from its size, also in px", 'viewBox="0 0 400 240"' in base64.b64decode(
    re.search(r"base64,([^\"]+)", html)[1]).decode(), html[:300])

# --- coloured boxes
d = draw(block("trap", "Don't **net** it twice.\n\n| a | b |\n|---|---|\n| 1 | 2 |"))
check("coloured box: a trap says “Watch out”, whatever the course, and holds markdown and tables",
      '<div class="co-h">Watch out</div>' in d.html and "<b" not in seen(d.html) and "<table>" in d.html, d.html)
check("coloured box: a heading of its own, or the word it was called by",
      '<div class="co-h">The rule of 72</div>' in draw(block("rule The rule of 72", "x")).html
      and '<div class="co-h">Definition</div>' in draw(block("definition", "x")).html)
d = draw("```rule\nBefore.\n```flow\n[\"a\",\"b\"]\n```\nAfter.\n```\nOutside.")
check("coloured box: a drawing in it ends the drawing, not the box",
      re.search(r"callout rule.*Before.*fl-steps.*After\.</p></div>\s*<p>Outside", d.html, re.S), d.html)

# --------------------------------------------------------------------------------------------- input that is slightly off

FLOW = '{"steps":["one","two"]}'
for fence, body, want in (("T-account", T, "tacct"), ("T Account", T, "tacct"),
                          ("journal entry", '{"lines":[["Cash",1,null],["Sales",null,1]]}', "je"),
                          ("Timeline:", TL, "tl-plot"), ("decision tree", '{"q":"a?","yes":"b","no":"c"}', "tr-q"),
                          ("json", FLOW, "fl-steps"), ("", FLOW, "fl-steps"), ("steps", FLOW, "fl-steps"),
                          ("number line", TL, "tl-plot"), ("quote", "a line", "ps-l"), ("key point", "x", "callout key"),
                          ("warning", "x", "callout trap"), ("equation", "a = b", "fm-line"),
                          ("bar chart", '{"labels":["a"],"values":[1]}', "ch-bar")):
    d = draw(block(fence, body))
    check(f"fence “{fence}” is understood", f'class="{want}' in d.html.replace("viz ", "") and not d.problems,
          f"{d.problems} {d.html[:200]}")
check("a fence may be made of ~ and carry a title", ">My steps<" in draw(f"~~~flow My steps\n{FLOW}\n~~~").html)
check("a fence may be indented, as under a list", "fl-steps" in draw(f"- a point\n  ```flow\n  {FLOW}\n  ```").html)
check("a block that was never closed ends where the next begins",
      draw(f"```flow\n{FLOW}\n```flow\n{FLOW}\n```").html.count("fl-steps") == 2)
for name, body in (("a comma too many", '{"steps":["one","two",],}'), ("a bare ?", '{"steps":["one",?]}'),
                   ("curly quotes", "{“steps”:[“one”,“two”]}"), ("a line break in a text", '{"steps":["one\nmore","two"]}'),
                   ("brackets never closed", '{"steps":["one","two"'), ("lines instead of JSON", "1. one\n2. two"),
                   ("arrows instead of JSON", "one → two"), ("only the list", '["one","two"]')):
    d = draw(block("flow", body))
    check(f"JSON with {name} still draws", "fl-steps" in d.html and not d.problems, f"{d.problems} {d.html[:200]}")
d = draw(block("flow", FLOW + "\nAnd **that** is all."))
check("words after the data are shown as words", "fl-steps" in d.html and "<strong>that</strong>" in d.html, d.html)
d = draw(block("flow", {"steps": ["one", {"title": "two", "colour": "red"}], "speed": 3}))
check("a field that means nothing here is reported by name, never dropped in silence", "“colour”" in str(d.problems)
      and "“speed”" in str(d.problems) and "fl-steps" in d.html, d.problems)

for kind, data in (("flow", {"steps": [{"title": "Check", "detail": ["count them", "sign"]}, ["Pay", ["by card"]]]}),
                   ("timeline", {"points": [["1914", "War", ["one", "two"]], ["1918", {"text": "Peace"}]]}),
                   ("tree", {"q": ["Paid", "yet?"], "yes": "Expense", "no": "Wait"}),
                   ("calc", {"title": {"text": "Cost"}, "lines": [["Cost", 900, "", ["a third", "of it"]]]}),
                   ("entry", {"memo": ["Paid", "in cash"], "lines": [["Cash", 5, None], [["Sales", "net"], None, 5]]}),
                   ("chart", {"labels": [["Y1", "2024"], "Y2"], "values": [1, 2], "note": {"text": "in all"}})):
    d = draw(block(kind, data))
    check(f"{kind}: a list or an object where words belong is read as words, and not shown as data",
          not d.failed and not re.search(r"[][{}']", seen(d.html)), f"{d.problems} {seen(d.html)}")

# What can't be drawn is reported, and the learner sees its words: never raw data, and never nothing.
for name, source, why in (("one point", block("timeline", {"points": [["Day 0", "only one"]]}), "2 to 14 points"),
                          ("bad JSON", block("chart", "{not json"), "not valid JSON"),
                          ("a question without answers", block("tree", {"q": "x?"}), "yes"),
                          ("a list that isn't one", block("chart", {"type": "bar", "labels": ["a"], "series": 7}), "series"),
                          ("a number for a drawing", block("taccount", "42"), "JSON"),
                          ("a line that is a number", block("calc", {"lines": [5]}), "line 1"),
                          ("a T-account's 9,500 in JSON", block("taccount", '{"name":"Cash","debits":[["Sales",9,500]]}'),
                           "two numbers, 9 and 500"),
                          ("a sum's 9,500 in JSON", block("calc", '{"lines":[["Cost",9,500],["Left",8,300,"total"]]}'),
                           "two numbers, 9 and 500"),
                          ("brackets without end", block("flow", "[" * 5000), "nested too deeply"),
                          ("another program's language", block("mermaid", "graph LR\nA[Contract] --> B[Price]"),
                           "can't be drawn here")):
    d = draw("Before.\n\n" + source + "\n\nAfter.")
    check(f"{name}: reported, and the rest of the board still shows", d.failed and why in str(d.problems)
          and "Before." in d.html and "After." in d.html and "This drawing didn't come out" in d.html
          and not re.search(r"[{}]|&quot;|Traceback", d.html), f"{d.problems} {d.html}")
check("the words of a drawing that failed are still there to read",
      "only one" in draw(block("timeline", {"points": [["Day 0", "only one"]]})).html
      and "Contract" in draw(block("mermaid", "graph LR\nA[Contract] --> B[Price]")).html)
DEEP, HUGE = "[" * 3000 + "]" * 3000, "1" * 5000
for name, source in (("lists too deep for anyone", '{“steps”: ' + DEEP + "}"),
                     ("a number of 5,000 digits", f'{{"steps": [{HUGE}]}}')):
    for kind in ("flow", "json"):
        content = f"Before.\n\n```{kind}\n{source}\n```\n\nAfter."
        shown = [draw(content).html, draft(content), change(content, [["After", "Afterwards"]])[0]]
        check(f"{name} in a {kind} block: the rest of the board still shows", all("After" in x for x in shown))
check("changes that can't be read are only that", "list of pairs" in str(change("a ?", f"[[1, {HUGE}]]")[1]))
d = draw(block("taccount", {"accounts": []}))
check("an empty drawing is reported and leaves no trace", d.html == "" and "empty" in str(d.problems) and not d.failed, d)

# --------------------------------------------------------------------------------------------- markdown as a person reads it

for name, source, want in (("a table straight under a line of words", "The figures:\n| a | b |\n|---|---|\n| 1 | 2 |",
                            r"figures:</p>.*<table>"), ("a table without the line under its headings",
                                                        "| a | b |\n| 1 | 2 |", r"<table>.*<th.*a</th>"),
                           ("a list straight under a line of words", "To do:\n- one\n- two",
                            r"To do:</p>\s*<ul>\s*<li>one</li>"),
                           ("a list numbered 1)", "1) one\n2) two", r"<ol>\s*<li>one</li>"),
                           ("a list under a list, two spaces in", "- one\n  - inner\n- two",
                            r"<li>one\s*<ul>\s*<li>inner</li>\s*</ul>\s*</li>\s*<li>two"),
                           ("bullets under a number", "1. one\n- inner\n2. two",
                            r"<ol>\s*<li>one\s*<ul>\s*<li>inner</li>\s*</ul>\s*</li>\s*<li>two"),
                           ("an item after the second paragraph of the one before it", "1. one\n2. two\n\n   more\n3. three",
                            r"more</p>\s*</li>\s*<li>\s*(<p>)?three"),
                           ("line breaks", "one\ntwo", r"one<br\s*/?>\s*two"),
                           ("the indents of verse", "The sea\n    the sea", r"The sea<br\s*/?>\s*(&emsp;)+the sea"),
                           ("--- under a line of words, which is a rule and no heading", "Total\n---\nNext",
                            r"<p>Total</p>\s*<hr\s*/?>\s*<p>Next"),
                           ("a heading without its space", "##Leases", r"<h2>Leases</h2>"),
                           ("a race's #1, which is no heading", "#1 in the race", r"<p>#1 in the race</p>"),
                           ("the number of something, which is no heading", "# of units: 5\n# of days: 3\n- # of weeks: 4",
                            r"<p># of units: 5<br ?/?>\s*# of days: 3</p>\s*<ul>\s*<li># of weeks: 4</li>"),
                           ("~~struck~~ and ==marked==", "~~old~~ and ==new==", r"<del>old</del> and <mark>new</mark>"),
                           ("<br>, <sub> and <sup> in a cell",
                            "| a | b |\n|---|---|\n| x<br>y | H<sub>2</sub>O m<sup>2</sup> |",
                            r"x<br\s*/?>\s*y.*H<sub>2</sub>O m<sup>2</sup>"),
                           ("powers", "3^2 and 10^-3 and x^2^", r"3<sup>2</sup> and 10<sup>-3</sup> and x<sup>2</sup></p>"),
                           ("a bar inside a cell's brackets", "| a | b |\n|---|---|\n| P(A|B) | 1 |", r"<td>P\(A\|B\)</td>"),
                           ("a bar in code in a cell, with a backslash or without", "| a | b |\n|---|---|\n"
                            "| `x|y` | 1 |\n| `x \\|\\| y` | 2 |", r"<code>x\|y</code></td>.*<code>x \|\| y</code></td>"),
                           ("more cells than headings", "| a |\n|---|\n| 1 | 2 | 3 |", r"1.*2.*3"),
                           ("a sum in stars", "3 * 4 * 5 and 3*4*5", r"3 \* 4 \* 5 and 3\*4\*5"),
                           ("a line that looks like a link's address", "[1]: see the note", r"\[1\]: see the note"),
                           ("a task list", "- [x] done\n- [ ] open", r"☑ done.*☐ open"),
                           ("money", "It costs $5 and $6", r"costs \$5 and \$6"),
                           ("+ and - as signs in a sum", "  500\n+ 200\n- 100", r"\+ 200.*- 100")):
    out = draw(source).html
    check(f"markdown: {name}", re.search(want, out, re.S), out)
check("markdown: indented words are words, not code", "<code" not in draw("Text\n\n    indented words").html)
check("markdown: an ordinary code block stays one", re.search(r"<pre><code>print\(&#x27;x&#x27;\)",
                                                              draw("```python\nprint('x')\n```").html),
      draw("```python\nprint('x')\n```").html)
html = draw("If cost < market, `a < b` and:\n\n```python\nif a < b:\n    pass\n```").html
check("markdown: a < in text and code is escaped exactly once", html.count("&lt;") == 3 and "&amp;lt;" not in html, html)

html = draw("| Date | Account | Debit | Credit |\n|---|---|---|---|\n"
            "| Jan 5 | Cash | $11,760 | |\n| | Accounts receivable | — | (12,000) |\n| | Rate | 2% | 0.5 |").html
check("table: amount columns are marked as numbers, headings too",
      html.split("<tbody>")[0].count('class="num"') == 2 and html.count('<td class="num">') == 6, html)
check("table: the account and date columns are not", "<td>Cash</td>" in html and "<td>Jan 5</td>" in html, html)
check("table: a column with any words in it stays as words",
      'class="num"' not in draw("| Item | Note |\n|---|---|\n| A | 12 apples |\n| B | 3 |").html)
html = draw("| | Budget | Actual ✓ | Year |\n|---|---|---|---|\n| Sales | ? | 58,000 ✓ | 2019 |\n"
            "| Cost | 31,000 | ? | 2020 |").html
check("table: boxes and ticks don't stop a column from being amounts, and years aren't amounts",
      html.count('<td class="num">') == 4 and "<td>2019</td>" in html, html)
check("table: it scrolls in a box of its own", '<div class="scroll"><table>' in html)
d = draw("| x | 2 | ? | ?[four|five] |\n|---|---|---|---|\n| Debit? | ? | 9 | ? |")
check("table: a ? that is a heading is a box, too", [b["label"] for b in d.boxes] == [
    "heading of column 3", "heading of column 4", "Debit?, 2", "Debit?"] and "?[" not in seen(d.html), d.boxes)

# --------------------------------------------------------------------------------------------- boxes to fill in

for source, count in (("The total is ?", 1), ("3 + ? = 7", 1), ("? = 3 + 4", 1), ("Cost: ?", 1), ("$?", 1),
                      ("up ?% this year", 1), ("(?)", 1), ("**?**", 1), ("- ?", 1), ("____", 1), ("It went ?[up|down].", 1),
                      ("**____** is \\_\\_\\_\\_, not \\_\\_init\\_\\_", 2),
                      ("The ? pays first", 1), ("~~4,000~~ ?", 1), ("5 x ? is 10", 1), ("What is it?", 0),
                      ("Est-ce vrai ?", 0), ("Really? Yes.", 0), ("“?” is a sign", 0), ("https://example.com/a?b=1", 0),
                      ("`?`", 0), ("a?b", 0), ("Why ?!", 0), ("What is 2+2? Think.", 0), ("snake__case__name", 0),
                      ("Is it A? Or B?", 0), ("Debit ? and credit ?.", 2), ("Non-cash cost ?", 1), ("It is ? on ?", 2),
                      ("Vrai ou faux ?", 0), ("Que fait-on ?", 0), ("Le total est de ? et le reste ?", 1), ("Reste = ?", 1),
                      ("Qu'est-ce que c'est ?", 0), ("Et maintenant : où ils sont ?", 0), ("Qui sait ? Le total est ?", 1)):
    d = draw(source)
    check(f"boxes in “{source}”: {count}", len(d.boxes) == count == d.html.count("data-box="), d.html)
d = draw("Before.\n\n| | Budget | Actual |\n|---|---|---|\n| **Sales** | ? | ?[up|down|the same] |\n\n"
         "Net income is ?, taxes are ?.", first_box=4)
check("boxes: numbered as they stand from the first number given, and named by row and column or by the words before them",
      [(b["n"], b["label"], b["options"]) for b in d.boxes] == [(4, "Sales, Budget", None),
                                                                (5, "Sales, Actual", ["up", "down", "the same"]),
                                                                (6, "Net income is", None), (7, "taxes are", None)], d.boxes)
for source, names in (("Parts = 5 − ? = ?", ["Parts = 5 (1 of 2)", "Parts = 5 (2 of 2)"]), ("x = ?, y = ?", ["x", "y"]),
                      ("? is the cost, and ? the price.", ["is the cost, and", "the price"]),
                      ("```formula\nRate = (Cash + ?) / (Current ?)\n```", ["Rate = (Cash)", "Current"]),
                      ("## Costs\nTotal cost = $40,000 + $1,200 + $500 + $300 = **$?**", ["Total cost"]),
                      ("Interest expense\n= $96,529 × 10%\n= $?", ["Interest expense"]),
                      ("Interest expense = Rate × Carrying value\n= ?", ["Interest expense"]),
                      ("x = ? or ?", ["x (1 of 2)", "x (2 of 2)"]), ("Rent\n?", ["Rent"]),
                      ("## Sums\n3 × 4 = ?\n5 × 6 = ?\n- 2 + ? = 7", ["3 × 4 = ?", "5 × 6 = ?", "2 + ? = 7"]),
                      ("ln(2) = ?\n\nf(x) = 2x + 1 = ?", ["ln(2)", "f(x) = 2x + 1 = ?"]),
                      ("```passage\nHe rowed on. // ?\n```", ["note beside He rowed on."])):
    check(f"boxes in “{source}” are called by the words next to them", labels(draw(source)) == names, labels(draw(source)))
check("boxes: each is a real field with its number and name",
      '<input class="blank" data-box="4" name="Sales, Budget" aria-label="Box 4: Sales, Budget"' in d.html
      and '<select class="blank" data-box="5" name="Sales, Actual" aria-label="Box 5: Sales, Actual"><option value="">'
      'Pick one</option><option>up</option>' in d.html, d.html)
everywhere = [("entry", {"lines": [["Cash", "?", None]]}), ("calc", {"lines": [["Cost", "?"]]}),
              ("taccount", {"accounts": [{"name": "?", "debits": [["?", "?"]]}]}),
              ("timeline", {"points": [["?", "?", "?"], ["b", "c"]]}),
              ("flow", {"steps": ["?", {"title": "a", "detail": "?"}]}), ("tree", {"q": "a?", "yes": "?", "no": "b"}),
              ("chart", {"labels": ["a", "b"], "values": ["?", 2]}), ("formula", "a = ? / ?"), ("passage", "The ? rowed on"),
              ("rule", "It is ?")]
for (kind, data), count in zip(everywhere, (1, 1, 3, 3, 2, 1, 1, 2, 1, 1)):
    d = draw(block(kind, data))
    check(f"boxes: “?” is a box anywhere in a {kind}", len(d.boxes) == count and all(b["label"] for b in d.boxes)
          and not d.failed, d.boxes)

# --------------------------------------------------------------------------------------------- changing a board

BOARD = f"""# Thayer Co.
| | Budget | Actual |
|---|---|---|
| Revenue | ? | $58,000 |
| **Cost** | $? | 31,000 |

Net income is ? this year.

{block("calc", '{"lines":[["Sales",58000],["Left","?","total"]]}')}

{block("order", "first" + chr(10) + "second" + chr(10) + "third")}

The end. The end."""


def changed(*pairs):
    new, problems = change(BOARD, [list(p) for p in pairs])
    return new, problems


new, problems = changed(("Net income is ?", "Net income is $27,000"))
check("change: one piece is replaced and the rest stays", new == BOARD.replace("Net income is ?", "Net income is $27,000")
      and not problems, problems)
new, problems = changed(("?2", "$31,000"), ("?1", "$60,000"), ("?4", "27000"))
check("change: ?2 is the box numbered 2, all numbers as they were before; no $ is doubled; a figure in JSON goes in as one",
      "| Revenue | $60,000 |" in new and "| **Cost** | $31,000 |" in new and '["Left",27000,"total"]' in new
      and "is ? this" in new and not problems, new)
new, problems = changed(("?4", 'say "so"'))
check("change: words that go into JSON are written as JSON", draw(new).html.count("say &quot;so&quot;") == 1
      and not problems, new)
new, problems = changed(("?5", "2"))
check("change: a box that isn't a ? in the source (a step to put in order) is not mistaken for another", new == BOARD
      and "isn't a ?" in str(problems), problems)
for name, pair, why in (("not there", ("Net incme is", "x"), "the nearest line is: Net income is ? this year."),
                        ("there twice", ("The end.", "x"), "2 times"),
                        ("a box there isn't", ("?9", "x"), "there is no box 9: the board has 7"),
                        ("no box named", ("?", "x"), "say which"), ("nothing to look for", ("", "x"), "list of pairs")):
    new, problems = changed(pair, ("# Thayer Co.", "# Northwind"))
    check(f"change: {name} is reported, and the other change is still made", why in str(problems)
          and new == BOARD.replace("# Thayer Co.", "# Northwind"), problems)
new, problems = changed(("Cost | $?", "Cost | $31,000"))
check("change: the same words with other stars and spaces are found, and no star is left over",
      "| Cost | $31,000 | 31,000 |" in new and not problems, new)
new, problems = changed(("Revenue | ? |", "Revenue | 1 |"), ("| ? | $58,000 |", "| 2 | 3 |"))
check("change: two that overlap don't spoil each other", len(problems) == 1 and "another change" in problems[0], problems)
check("change: one pair without its list, pairs as an object, and a list that came as text will do",
      all(change(BOARD, x)[0] == BOARD.replace("# Thayer Co.", "# N")
          for x in (["# Thayer Co.", "# N"], {"# Thayer Co.": "# N"}, [{"old": "# Thayer Co.", "new": "# N"}],
                    '[["# Thayer Co.", "# N"]]')))
check("change: nothing to change is said so", all(change(BOARD, x)[1] and change(BOARD, x)[0] == BOARD
                                                  for x in (None, [], 5, "words")))

new = change(BOARD, [["?1", "$60,000"], ["The end. The end.", "The end."]])[0]
d = draw(new, was=BOARD)
check("change: what is new is marked, and nothing else", d.html.count(" data-new") == 2
      and '<td class="num" data-new>$60,000</td>' in d.html and "<p data-new>The end.</p>" in d.html, d.html)
check("change: each box still says which number it had, by its place and not by its name",
      re.findall(r'data-box="(\d)" data-was="(\d)"', d.html) == [(str(n), str(n + 1)) for n in range(1, 7)], d.html)
new = change(BOARD, [["| **Cost**", "| Rent | ? | 100 |\n| **Cost**"]])[0]
check("change: a new box has no number from before", re.findall(r'data-box="(\d)" (data-was="\d")?',
                                                                draw(new, was=BOARD).html)[:3] == [("1", 'data-was="1"'),
                                                                                                   ("2", ""),
                                                                                                   ("3", 'data-was="2"')])
check("change: a board that is nearly all new isn't marked all over",
      "data-new" not in draw("Other words\n\nand more", was=BOARD).html)
check("change: on a board of a single paragraph, what is new is marked as well",
      "<p data-new>" in draw("Cash = $500\nRent = ?\nTotal = ?", was="Cash = ?\nRent = ?\nTotal = ?").html)
for kind, before, after in (("timeline", {"points": [["Day 0", "a"], ["Day 9", "b"]]},
                             {"points": [["Day 0", "a"], ["Day 9", "b"], ["Day 12", "c"]]}),
                            ("flow", {"steps": ["a", "b"]}, {"steps": ["a", "b", "c"]}),
                            ("chart", {"labels": ["a", "b"], "values": [1, 2]}, {"labels": ["a", "b"], "values": [1, 3]}),
                            ("formula", "a = b", "a = b\n= c"), ("passage", "one\ntwo", "one\ntwo // here"),
                            ("tree", {"q": "a?", "yes": "b", "no": "c"}, {"q": "a?", "yes": "b", "no": "d"})):
    check(f"change: the new part of a {kind} is marked", draw(block(kind, after),
                                                              was=block(kind, before)).html.count(" data-new") == 1)


def apart(first, more):
    """A board and an addition to it, drawn one below the other as they came, with a rule between: (HTML, boxes)."""
    above = draw(first)
    below = draw(more, first_box=len(above.boxes) + 1)
    return re.sub(' data-key="[^"]*"', "", f"{above.html}\n<hr />\n{below.html}").strip(), above.boxes + below.boxes


MORE = "And **that** is ?.\n\n- one\n- two"
odd = []
for name, source in board_gallery.BOARDS:
    for first in (source.strip(), source.strip().removesuffix("```").rstrip()):  # (its last block closed, and left open)
        whole = draw(append(first, MORE))
        if (re.sub(' data-key="[^"]*"', "", whole.html).strip(), whole.boxes) != apart(first, MORE):
            odd.append(name)
check("append: a board drawn as one, for a change, is what its parts were, even if a block was left open", not odd, odd)
check("append: nothing goes above the first part, and the tutor's own rule is the only one", append(" \n", MORE) == MORE
      and draw(append("One.", "---\nTwo.")).html.count("<hr") == 1)

# --------------------------------------------------------------------------------------------- a board still being written

for kind in ("formula", "passage"):
    check(f"draft: a {kind} of which only the first ``` is there isn't called one that didn't come out",
          seen(draft(f"Look:\n\n```{kind} Its title\n")).strip() == "Look:", draft(f"Look:\n\n```{kind} Its title\n"))
check("draft: the heading of a table in a coloured box waits for the line under it, too",
      "|" not in seen(draft("```rule\nTwo kinds.\n\n| A | B |\n")), draft("```rule\nTwo kinds.\n\n| A | B |\n"))
half = draft("The dates:\n\n```timeline\n{\"points\": [[\"Jan 5\",")
check("draft: a drawing on its way is announced, not shown as data", "Drawing a timeline…" in half and "Jan 5" not in half
      and "points" not in half, half)
check("draft: a coloured box fills as it is written", "So far" in draft("```rule\nSo far"))
bare = 'Look:\n\n<svg viewBox="0 0 90 40">\n<text x="9" y="20">Cash</text>\n</svg>\n\nWhat is it?'
d = draw(bare)
check("a picture written without its fence is drawn, and isn't shown as text",
      "<img" in d.html and "What is it?" in seen(d.html) and "svg" not in seen(d.html) and not d.problems, d.html)
check("and so is one in a coloured box", "<img" in draw(f"```rule\n{bare}\n```").html, draw(f"```rule\n{bare}\n```").html)
check("draft: and it is announced while it is written, like any other",
      seen(draft(bare[:50])).split() == ["Look:", "Drawing", "a", "picture…"], draft(bare[:50]))
for part in (bare[7:-13], '<svg viewBox="0 0 90 40">'):
    for source in (bare, f"```svg Its title\n{bare[7:-13]}\n```"):
        changed, told = change(source, [[part, part.replace("40", "50").replace("Cash", "Debt")]])
        check("change: a picture can be replaced as a whole, or its first line, with a fence round it or without",
              not told and 'viewBox="0 0 90 50"' in changed and "<img" in draw(changed).html, f"{told} {changed}")
check("but in a code block, or as a word, it stays what it is", "<img" not in draw(f"```html\n{bare}\n```").html
      and "rest of it" in seen(draw("<svg> is a tag.\n\nThe rest of it").html))
html = draft('```flow\n{"steps": ["a", "b"]}\n```chart\n{"labels": ["x"')
check("draft: a drawing that was never closed is there while the next one is being written",
      "fl-step" in html and "Drawing a chart" in html and "\ue005" not in html, html)
check("draft: a table waits for the line under its headings", "|" not in draft("Text\n\n| a | b |\n")
      and "<table>" in draft("| a | b |\n|---|---|\n"))


def outermost(html):
    """The elements side by side at the top of a piece of HTML."""
    out, depth, start = [], 0, 0
    for m in re.finditer(r"<(/?)(\w+)[^>]*?(/?)>", html):
        if m[3] or m[2] in ("br", "hr", "img", "input", "wbr"):
            out += [m[0]] if not depth else []
            continue
        if not m[1] and not depth:
            start = m.start()
        depth += -1 if m[1] else 1
        if m[1] and not depth:
            out.append(html[start:m.end()])
    return out


moved, slowest = [], 0.0
for name, source in board_gallery.BOARDS:
    lines, before = source.split("\n"), []
    for i in range(1, len(lines) + 1):
        started = time.perf_counter()
        now = outermost(draft("\n".join(lines[:i])))
        slowest = max(slowest, time.perf_counter() - started)
        if before[:-1] != now[:len(before[:-1])]:
            moved.append((name, i))
        before = now
    if draft(source) != draw(source).html:
        moved.append((name, "the last draft isn't the board"))
check("draft: what is finished stays exactly as it is while the rest is written, and the last draft is the board", not moved,
      moved)
check("draft: takes no more than a moment", slowest < .25, slowest)
check("draft: boxes of an addition go on from the numbers there are", 'data-box="3"' in draft("a = ?\n", first_box=3))

# --------------------------------------------------------------------------------------------- what the tutor is told of it

RULE, CHOICES = block("rule", "A cost belongs to the month it helps to earn."), block("choices", "A. March\nB. April")


def told(content, now="", mode="replace", **call):
    """What is said about a board once it is up, beside what couldn't be drawn. now: what stood there before."""
    return " ".join(put(Board("Rent", now), {"content": content, "mode": mode, **call}).remarks)


for name, content in (("a box to fill in", f"{RULE}\nRent for March: ?"), ("choices", f"Which month?\n\n{CHOICES}\n{RULE}"),
                      ("a box, both added below", f"Rent for April: ?\n\n{RULE.replace('rule', 'tip')}")):
    said = told(content, *(("Repairs", "append") if "below" in name else ()))
    check(f"remarks: a rule put up together with {name} is said to give it away", said.startswith(
        f"A {'tip' if 'below' in name else 'rule'} box stands beside an open question: take it off"), said)
for name, args in (("the question is in the rule itself", (block("rule", "A cost belongs to the month it ?"),)),
                   ("the box asks the question", (block("key", "Rent for March is paid in April. **Which month is it?**") + f"\n{CHOICES}",)),
                   ("nothing is asked", (f"Rent for March: 900\n{RULE}\n{CHOICES.replace('choices', 'answered')}",)),
                   ("it is a hint", (f"Rent for March: ?\n{RULE.replace('rule', 'Hint')}",)),
                   ("it is the problem that is in the box", (f"{RULE.replace('rule', 'note')}\nRent for March: ?",)),
                   ("the rule was there before the question", ("Rent for April: ?", RULE, "append")),
                   ("the rule was there, and the board is written out again", (f"{RULE}\nRent for April: ?", RULE)),
                   ("the rule comes after the answer, with another box still open",
                    ("", "March: ?\n\nApril: ?", "change", [["?1", f"900\n{RULE}"]]))):
    said = told(*args[:3], **({"changes": args[3]} if len(args) > 3 else {}))
    check(f"remarks: none about a rule when {name}", not said, said)

SENTENCE = "The rent for March belongs to March, whenever the money leaves the bank, since that is the month it was used in.\n\n"
TOO_MANY = "The board has about 110 words, too many beside your voice."  # five of these, with 22 each
check("remarks: a crowded board is said to be one, with how many words it has", told(SENTENCE * 5).startswith(TOO_MANY)
      and "split it" in told(SENTENCE * 5) and "problem's own text" in told(SENTENCE * 5), told(SENTENCE * 5))
for name, args in (("it has fewer than ninety words", (SENTENCE * 4,)),
                   ("most of them are a passage", (SENTENCE + block("passage", SENTENCE * 5),)),
                   ("most of them are a quotation or a table", (SENTENCE + "> " + SENTENCE + f"| When |\n|---|\n| {SENTENCE.strip()} |\n" * 4,)),
                   ("they are a question with its answer choices", (SENTENCE * 5 + CHOICES,)),
                   ("it was that crowded before", (SENTENCE, SENTENCE * 5, "append")),
                   ("it was that crowded before, and one thing on it changes",
                    ("", SENTENCE * 5 + "Rent: ?", "change", [["Rent: ?", "Rent: nine hundred dollars"]])),
                   ("it was that crowded before, and is written out again", (SENTENCE * 5 + "So: 900", SENTENCE * 5 + "So: ?"))):
    said = told(*args[:3], **({"changes": args[3]} if len(args) > 3 else {}))
    check(f"remarks: none about a crowded board when {name}", not said, said)
for name, args in (("the part added to it makes it crowded", (SENTENCE, SENTENCE * 4, "append")),
                   ("another crowded one comes after it", (SENTENCE.replace("rent", "wage") * 5, SENTENCE * 5)),
                   ("it stands above the choices, but over a line", (SENTENCE * 5 + "---\n\nWhich month?\n\n" + CHOICES,))):
    said = told(*args)
    check(f"remarks: a board is crowded when {name}", said.startswith(TOO_MANY), said)

# --------------------------------------------------------------------------------------------- the notebook's own ids

NAMED = "The cold door (idea-4)\n\nIt goes with the bread [idea-2, idea-13].\n\n" + block("flow", {"steps": ["The stool (idea-2)", "The bow"]})
for name, html in (("a board", draw(NAMED).html), ("a draft", draft(NAMED))):
    check(f"ids: {name} is without those the notebook has for its ideas", "idea-" not in html and "The cold door" in seen(html)
          and "with the bread." in seen(html) and "The stool" in seen(html), seen(html))
call = {"say": "", "title": "The cold door (idea-4)", "content": NAMED}
titles = [put(Board(), call).event["title"], put(Board(), call).now.title, LiveCall("t1", "show_on_board", True).feed(json.dumps(call)).draft["title"]]
check("ids: nor are they in a title, while the board is written either", titles == ["The cold door"] * 3, titles)
for old in ("The cold door", "The cold door (idea-4)"):
    content, problems = change(NAMED, [[old, "The warm door"]])
    check(f"ids: a change finds “{old}”", content.startswith("The warm door\n") and not problems, (content, problems))
kept = "The R14 (r14) is idea-2 of three, (idea-wise) and (an idea-2 of mine)."
check("ids: any other words stay", seen(draw(kept).html).strip() == kept, seen(draw(kept).html))

# --------------------------------------------------------------------------------------------- safety: model text stays text

ALLOWED = set("div span p b i strong em del mark br wbr sub sup small h1 h2 h3 h4 h5 h6 ul ol li table thead tbody tr th td "
              "blockquote figure figcaption hr pre code a img svg path input select option button details summary".split())
ATTRIBUTES = set("class style data-key data-n data-box data-was data-choice data-tip data-new aria-label aria-hidden role "
                 "name type value href target rel src alt width height viewbox preserveaspectratio d colspan scope start "
                 "autocomplete spellcheck data-words".split())


class Markup(HTMLParser):
    """Collects whatever the renderer shouldn't have written, and tags that don't close."""

    def __init__(self, html):
        super().__init__()
        self.wrong, self.open = re.findall("[\ue000-\ue005]", html), []
        self.feed(html)
        self.wrong += self.open

    def handle_starttag(self, tag, attrs, closed=False):
        if tag not in ("br", "hr", "img", "input", "wbr") and not closed:
            self.open.append(tag)
        self.wrong += [tag] if tag not in ALLOWED else []
        for name, value in attrs:
            if (name not in ATTRIBUTES or name == "href" and not re.match("https?:|mailto:", value) or name == "src"
                and not re.fullmatch(r"data:image/svg\+xml;base64,[\w+/=]+", value) or name == "style"
                and not re.fullmatch(r"(?:(?:--[a-z-]+|left|bottom|width|height):[\w.%-]+;?)+", value)):
                self.wrong.append(f"{tag} {name}={value}")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs, closed=True)

    def handle_endtag(self, tag):
        if not self.open or self.open.pop() != tag:
            self.wrong.append(f"/{tag}")

    def handle_comment(self, data):
        self.wrong.append("a comment")


HOSTILE = ['"><img src=x onerror=alert(1)>', "'><script>alert(1)</script>",
           '?[<img src=x onerror=alert(1)>|"onfocus="alert(1)]', "==<svg onload=alert(1)>==",
           '~~<a href="javascript:alert(1)">x</a>~~', "<sub><img src=x></sub>", "[x](javascript:alert(1))",
           "![x](https://evil.example/x.png)", '" onmouseover="alert(1)', "</div></div><iframe src=//x>", "\ue0000\ue001",
           "\ue0020\ue003?", "&lt;img src=x onerror=alert(1)&gt;", "`<img src=x>`", "x^{<img src=x>}", "<br onclick=x()>",
           "\x00<\x00script>", "red;background:url(//x)", "$$\\frac{<img src=x>}{?}$$"]
SHAPES = [("taccount", {"accounts": [{"name": "X", "debits": [["X", "X"]], "credits": [["X", 1]], "balance": "X",
                                      "prefix": "X"}], "title": "X"}),
          ("entry", {"entries": [{"date": "X", "lines": [["X", "X", None], ["X", None, "X"]], "memo": "X"}], "prefix": "X"}),
          ("calc", {"title": "X", "prefix": "X", "bars": True,
                    "lines": [["X", 5, "", "X"], {"label": "X", "amount": "X", "note": "X", "X": 1}, ["X", 5, "X"]]}),
          ("timeline", {"points": [["X", "X", "X"], {"at": "X", "label": "X", "note": "X", "X": 2}, ["Z", "X"]],
                        "spans": [{"from": 0, "to": 2, "label": "X"}], "note": "X"}),
          ("flow", {"steps": ["X", {"title": "X", "detail": "X", "X": 1}], "direction": "across"}),
          ("order", {"steps": ["X", "b X", "c"]}), ("tree", {"q": "X",
                                                             "branches": [{"label": "X", "then": "X"},
                                                                          {"label": "X",
                                                                           "then": {"q": "X", "yes": "X", "no": "X"}}]}),
          ("chart", {"type": "bar", "title": "X", "labels": ["X", "X"],
                     "series": [{"name": "X", "values": [1, "?"]}, {"name": "X", "values": [2, 3]}], "prefix": "X",
                     "suffix": "X"}), ("line", {"title": "X", "labels": ["X", "X"], "values": [1, "X"], "suffix": "X"}),
          ("choices", {"options": [{"letter": "X", "text": "X"}, "X"]}), ("nonsense", {"a": "X", "b": ["X"]})]


def filled(data, text):
    if isinstance(data, dict):
        return {(text if k == "X" else k): filled(v, text) for k, v in data.items()}
    if isinstance(data, list):
        return [filled(v, text) for v in data]
    return text if data == "X" else data


for text in HOSTILE:
    sources = [block(kind, filled(data, text)) for kind, data in SHAPES]
    fence = text.replace("`", "")
    sources += [block(f"{kind} {fence}", f"{text} = ({text} + 1) / {text} // {text}\n{text}\n{text}")
                for kind in ("formula", "passage", "rule", "choices", "answered", "calc", "svg", "order", "flow", "nonsense",
                             "mermaid")]
    sources += [f"# {text}\n{text}\n\n| {text} | b |\n|---|---|\n| {text} | ? |\n\n- {text}\n1) {text}: ?\n\n> {text}",
                block("svg", '<svg viewBox="0 0 10 10"><title>%s</title><text x="1" y="5">%s</text></svg>'
                      % ((html_lib.escape(text),) * 2))]
    wrong = [(source[:60], w) for source in sources for html in (draw(source).html, draft(source[:-4]))
             for w in Markup(html).wrong]
    whole = "\n\n".join(sources)
    wrong += Markup(draw(whole, was=whole.replace("alert", "x")).html).wrong
    check(f"safety: {text[:44]!r} in every place of every block is only text", not wrong, wrong[:4])

html = draw("<script>alert(1)</script> **hi**").html
check("safety: raw HTML in markdown is shown as it was written", "<script" not in html and "&lt;script" in html, html)
d = draw(block("svg", '<svg viewBox="0 0 10 10"><script>alert(1)</script></svg>'))
check("safety: an svg is only ever an image, never part of the page", "<script" not in d.html and "<svg" not in d.html
      and 'src="data:image/svg+xml;base64,' in d.html, d.html[:200])
d = draw(block("svg", '<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg viewBox="0 0 1 1">&a;</svg>'))
check("safety: an svg with entities is refused", d.failed and "<img" not in d.html, d.problems)

# Links and pictures. Board text can echo an uploaded file, so a link must not run script when clicked and
# a picture address must not be fetched (fetching it tells another server whatever is in the address).
for name, src in [("javascript link", "[x](javascript:alert(1))"),
                  ("javascript link, scheme split by a tab", "[x](java\tscript:alert(1))"),
                  ("javascript link, odd case and spaces", "[x]( JaVaScRiPt:alert(1) )"),
                  ("data link", "[x](data:text/html;base64,PHNjcmlwdD4=)"),
                  ("javascript link by reference", "[a][1]\n\n[1]: javascript:alert(1)"),
                  ("javascript autolink", "<javascript:alert(1)>"),
                  ("link into the app itself", "[x](/api/subjects)")]:
    html = draw(src).html
    check(f"safety: {name} is only text", "href" not in html and "<a" not in html, html)
html = draw("[Northwind](https://www.example.com/repairs?a=1&b=2) and <https://example.com/a>").html
check("web links work and open separately", 'href="https://www.example.com/repairs?a=1&amp;b=2"' in html
      and 'href="https://example.com/a"' in html and html.count('rel="noopener noreferrer"') == 2, html)
html = draw("![chart](https://example.com/t.png?d=secret) and [![alt](https://e.com/i.png)](https://e.com)").html
check("safety: pictures from elsewhere are not loaded", "<img" not in html and "t.png" not in html and "i.png" not in html
      and "[picture: chart]" in html, html)
html = draw("<div onclick=\"x()\">\nblock\n</div>\n\ntext <svg/onload=x()> <!-- c --> <?php x ?>").html
check("safety: HTML blocks, comments and odd tags are escaped", not any(t in html for t in ("<div", "<svg", "<!--", "<?"))
      and "&lt;div" in html, html)

slow = []
for bit in ("? ", "> ", "```rule\n", "[", "|", "**", "(a", "x^", "$$", "- ", "a|", "{"):
    text = bit * (4000 // len(bit))
    for source in (text, block("formula", text), block("mermaid", text), block("flow", text), f"| {text} | ? |\n|---|---|"):
        started = time.process_time()  # its own, however busy the computer is
        draw(source)
        if time.process_time() - started > 2:
            slow.append((bit, source[:20]))
check("safety: thousands of the same sign in a row neither raise nor take long", not slow, slow)

unknown = [name for name in KINDS if draw(block(name, "{}")).html.startswith("<pre>")]
check("every name a block goes by leads to one", not unknown, unknown)

# --- the names of its classes are its own: no style of another part of the page reaches into a board, and none of the
# board's reaches out (.box and .chart would be good names for anything)
WEB = Path(__file__).resolve().parents[1] / "web"


def selectors(sheet):
    """The selectors of a stylesheet, one by one, without those of @ rules."""
    text = re.sub(r"/\*.*?\*/", "", sheet.read_text(encoding="utf-8"), flags=re.S)
    out = []
    for some in re.findall(r"([^{}@]+)\{", text):
        inside = [some[:i].count("(") - some[:i].count(")") for i in range(len(some))]  # (a comma in :is(a, b) parts nothing)
        ends = [-1, *(i for i, c in enumerate(some) if c == "," and not inside[i]), len(some)]
        out += [some[a + 1:b].strip() for a, b in zip(ends, ends[1:])]
    return out


def named(text):
    return set(re.findall(r"\.([a-zA-Z][\w-]*)", text))


used = {name for _, source in board_gallery.BOARDS for out in (draw(source).html, draft(source[:-5]))
        for names in re.findall(r'class="([^"]+)"', out) for name in names.split()} - {"sr-only"}
inward = [f"{sheet.name}: {one}" for sheet in (WEB / "css").glob("*.css") if sheet.name != "board.css"
          for one in selectors(sheet) if named(one) and named(one) <= used and "#" not in one]
check("styles: nothing in the app's other stylesheets reaches into a board", not inward, inward)
outer = {name for one in selectors(WEB / "css" / "board.css") if ".board" not in one for name in named(one.split()[0])}
elsewhere = [(page.name, name) for page in [WEB / "index.html", *(WEB / "js").glob("*.js")] if not page.name.startswith("board")
             for names in re.findall(r"""class(?:Name)?=\\?["'`]([^"'`]+)""", page.read_text(encoding="utf-8"))
             for name in names.split() if name in outer]
check("styles: nothing else on the page goes by a name that the board's styles are for", not elsewhere, elsewhere)
sheets = {sheet.name: sheet.read_text(encoding="utf-8").split("@media print")[0] for sheet in (WEB / "css").glob("*.css")}
# (What the drawings themselves say: how far along a point is, how wide its words.)
given = "".join(draw(source).html for _, source in [*board_gallery.BOARDS, ("", block("chart", {
    "type": "line", "labels": ["a", "b"], "values": [1, "?"]}))])
missing = {name for name in re.findall(r"var\((--[\w-]+)", sheets["board.css"])
           if not re.search(rf"(?<![\w-]){name}\s*:", "".join(sheets.values()) + given)}
check("styles: every colour, size and space the board's styles ask for is there", not missing, missing)

print("\nAll board tests passed." if not fails else f"\n{len(fails)} failed: {fails}")
sys.exit(1 if fails else 0)
