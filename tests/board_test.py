"""The whiteboard renderer: every kind of drawing, bad input, and that nothing the model writes runs as markup.

    .venv\\Scripts\\python tests\\board_test.py
"""

import base64
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tutor.board import render  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def block(kind, body):
    return f"```{kind}\n{body}\n```"


# Every kind draws, with no problems reported.
SAMPLES = {
    "taccount": '{"accounts":[{"name":"Accounts receivable","debits":[["Beg. bal.",5000],["Sales",12000]],'
                '"credits":[["Collections",11760]]},{"name":"Cash","debits":[["Collections",11760]]}]}',
    "entry": '{"date":"Jan 5","lines":[["Cash",11760,null],["Sales discounts",240,null],'
             '["Accounts receivable",null,12000]],"memo":"Paid within 10 days"}',
    "calc": '{"lines":[["Face value",100000],["x PV factor","0.7835"],["Present value",78350,"total"]]}',
    "timeline": '{"points":[["Dec 31, Y1","Balance sheet date"],["Feb 20, Y2","Issued"]],'
                '"spans":[{"from":0,"to":1,"label":"Subsequent events"}]}',
    "flow": '{"steps":["Identify the contract",{"title":"Obligations","detail":"distinct goods"}],"direction":"across"}',
    "tree": '{"q":"Ownership transfers?","yes":"Finance lease","no":{"q":"Purchase option?","yes":"Finance lease",'
            '"no":"Operating lease"}}',
    "chart": '{"type":"bar","labels":["Y1","Y2","Y3"],"series":[{"name":"Carrying value","values":[95000,96500,98100]},'
             '{"name":"Face","values":[100000,100000,100000]}],"prefix":"$"}',
    "choices": "A. $11,760\nB. $12,000\nC. $240\nD. $11,520",
    "trap": "Don't **net** the discount twice.",
    "svg": '<svg viewBox="0 0 200 60"><title>Number line</title><line x1="10" y1="30" x2="190" y2="30" stroke="#000"/></svg>',
}
MARKERS = {"taccount": 'class="tacct"', "entry": 'class="viz je"', "calc": 'class="viz calc"', "timeline": 'class="viz tl"',
           "flow": 'class="viz flow across"', "tree": 'class="tr-q"', "chart": "<svg", "choices": 'data-choice="D"',
           "trap": 'callout trap', "svg": "data:image/svg+xml;base64,"}
for kind, body in SAMPLES.items():
    html, problems = render("Some text.\n\n" + block(kind, body) + "\n\nMore text.")
    check(f"{kind} draws", MARKERS[kind] in html and not problems and "Some text." in html and "More text." in html,
          f"{problems} {html[:200]}")

# Content checks.
html, _ = render(block("taccount", SAMPLES["taccount"]))
check("T-account balance worked out (17,000 - 11,760 = 5,240)", "5,240" in html, html)
html, _ = render(block("entry", SAMPLES["entry"]))
check("journal entry indents the credit", 'je-acct cr">Accounts receivable' in html, html)
html, _ = render(block("entry", '{"lines":[["Cash",100,null],["Revenue",null,90]]}'))
check("unbalanced entry is flagged", "don't balance" in html, html)
html, _ = render(block("entry", '{"lines":[["Cash","?",null],["?",null,100]]}'))
check("blanks for the learner become boxes, no false imbalance", html.count('class="blank') == 2 and "balance" not in html, html)
html, _ = render(block("chart", SAMPLES["chart"]))
check("chart has a legend, tooltips and a table of the numbers",
      "chart-legend" in html and "<title>Y2 · Carrying value: $96,500</title>" in html and "Show the numbers" in html, html[:300])
html, _ = render(block("chart", '{"type":"line","labels":["A","B"],"values":[-5,10]}'))
check("line chart with a negative value", "<circle" in html and "−" in html, html[:300])

# Bad input shows the raw text and says what's wrong.
html, problems = render(block("timeline", '{"points":[["only one"]]}'))
check("too few timeline points reported", problems and "2 to 12" in problems[0] and "viz-error" in html, str(problems))
html, problems = render(block("chart", "{not json"))
check("bad JSON reported", problems and "not valid JSON" in problems[0], str(problems))
html, problems = render(block("tree", '{"q":"x"}'))
check("question without answers reported", problems and "yes" in problems[0], str(problems))
_, problems = render(block("calc", '{"lines":[["a",1,],]}'))
check("trailing commas forgiven", not problems, str(problems))

# Safety: model text never becomes live markup.
html, _ = render("<script>alert(1)</script> **hi**")
check("raw HTML in markdown is escaped", "<script" not in html and "&lt;script" in html, html)
html, _ = render(block("flow", '{"steps":["<img src=x onerror=alert(1)>"]}'))
check("HTML inside a drawing's text is escaped", "<img" not in html and "&lt;img" in html, html)
html, _ = render(block("choices", 'A. <b onclick="x()">hi</b>\nB. ok'))
check("HTML inside choices is escaped", "<b onclick" not in html and "&lt;b onclick" in html, html)
html, problems = render(block("svg", '<svg viewBox="0 0 10 10"><script>alert(1)</script></svg>'))
data = html.split("base64,")[1].split('"')[0] if "base64," in html else ""
check("svg is only ever an <img>, never inline", "<script" not in html and "<img" in html and
      "xmlns" in base64.b64decode(data).decode(), html[:200])
_, problems = render(block("svg", '<!DOCTYPE svg [<!ENTITY a "aaaa">]><svg viewBox="0 0 1 1">&a;</svg>'))
check("svg with entities refused", bool(problems), str(problems))
_, problems = render(block("svg", "<svg><circle r='4'/></svg>"))
check("svg without a size refused", problems and "viewBox" in problems[0], str(problems))

# Ordinary code blocks stay code blocks.
html, problems = render("```python\nprint('x')\n```")
check("ordinary code block untouched", "<code" in html and "print" in html and not problems, html)

# Links and pictures. Board text can echo an uploaded file, so a link must not run script when clicked and
# a picture address must not be fetched (fetching it tells another server whatever is in the address).
for name, src in [("javascript link", "[x](javascript:alert(1))"),
                  ("javascript link, scheme split by a tab", "[x](java\tscript:alert(1))"),
                  ("javascript link, odd case and spaces", "[x]( JaVaScRiPt:alert(1) )"),
                  ("data link", "[x](data:text/html;base64,PHNjcmlwdD4=)"),
                  ("javascript link by reference", "[a][1]\n\n[1]: javascript:alert(1)"),
                  ("javascript autolink", "<javascript:alert(1)>"),
                  ("link into the app itself", "[x](/api/subjects)")]:
    html, _ = render(src)
    check(f"{name} is only text", "href" not in html and "<a" not in html, html)
html, _ = render("[Becker](https://www.becker.com/cpa?a=1&b=2) and <https://example.com/a>")
check("web links work and open separately", 'href="https://www.becker.com/cpa?a=1&amp;b=2"' in html
      and 'href="https://example.com/a"' in html and html.count('rel="noopener noreferrer"') == 2, html)
html, _ = render("![chart](https://example.com/t.png?d=secret) and [![alt](https://e.com/i.png)](https://e.com)")
check("pictures from elsewhere are not loaded", "<img" not in html and "t.png" not in html and "i.png" not in html
      and "[picture: chart]" in html, html)
html, _ = render("<div onclick=\"x()\">\nblock\n</div>\n\ntext <svg/onload=x()> <!-- c --> <?php x ?>")
check("HTML blocks, comments and odd tags are escaped", not any(t in html for t in ("<div", "<svg", "<!--", "<?"))
      and "&lt;div" in html, html)

# Less-than signs show as themselves, in text and in code (they used to show as "&lt;" inside code).
html, _ = render("If cost < market, `a < b` and:\n\n```python\nif a < b:\n    pass\n```")
check("a < in text and code is escaped exactly once", html.count("&lt;") == 3 and "&amp;lt;" not in html, html)

# Drawings whose data has the wrong shape are reported like any other problem: nothing raises, and the rest
# of the board still shows.
for name, src in [("chart with a number for a title", '{"type":"bar","title":5,"labels":["a"],"series":[{"name":"s","values":[1]}]}'),
                  ("chart with an infinite value", '{"type":"bar","labels":["a"],"series":[{"name":"s","values":["inf"]}]}'),
                  ("chart with series that isn't a list", '{"type":"bar","labels":["a"],"series":7}'),
                  ("tree with branches that aren't a list", '{"q":"x","branches":5}'),
                  ("timeline with a span to nowhere", '{"points":[["a","b"],["c","d"]],"spans":[{"from":"NaN","to":9}]}'),
                  ("taccount that is a number", "42"),
                  ("flow with steps that aren't a list", '{"steps":{"a":1}}'),
                  ("calc with a line that is a number", '{"lines":[5]}')]:
    kind = name.split()[0]
    try:
        html, problems = render("Before.\n\n" + block(kind, src) + "\n\nAfter.")
        check(f"{name} is reported, not raised", bool(problems) and "Before." in html and "After." in html
              and "viz-error" in html, str(problems))
    except Exception as e:  # noqa: BLE001
        check(f"{name} is reported, not raised", False, f"{type(e).__name__}: {e}")

# A markdown table: a column of amounts is right-aligned, a column of words isn't, wherever it is.
html, _ = render("| Date | Account | Debit | Credit |\n|---|---|---|---|\n"
                 "| Jan 5 | Cash | $11,760 | |\n| | Accounts receivable | — | (12,000) |\n| | Rate | 2% | 0.5 |")
heads = html.split("<tbody>")[0]
check("table: amount columns are marked as numbers, headings too",
      heads.count('class="num"') == 2 and html.count('<td class="num">') == 6, html)
check("table: the account and date columns are not", "<td>Cash</td>" in html and "<td>Jan 5</td>" in html, html)
html, _ = render("| Item | Note |\n|---|---|\n| A | 12 apples |\n| B | 3 |")
check("table: a column with any words in it stays as words", 'class="num"' not in html, html)

print("\nAll board tests passed." if not fails else f"\n{len(fails)} failed: {fails}")
sys.exit(1 if fails else 0)
