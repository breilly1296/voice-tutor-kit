"""How the whiteboard's drawings come out in a real (headless) browser: the gallery of every block (board_gallery.py) and a
few hard cases, on boards from 1,000 px wide down to a phone's 320, and on paper. Skipped, saying so, where there is no
Chrome or Edge.

    .venv\\Scripts\\python tests\\board_look_test.py [folder for screenshots]
"""

import base64
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import board_gallery  # noqa: E402
from browser import Page, find_browser  # noqa: E402

SHOTS = Path(sys.argv[1]) if len(sys.argv) > 1 else None
WORD = "Kraftfahrzeughaftpflichtversicherungsbeitrag"


def block(kind, **data):
    return f"```{kind}\n{json.dumps(data)}\n```"


# Boards with too much on them, and with the longest words.
HARD = [
    ("Twelve columns", "\n".join("| " + " | ".join(row) + " |" for row in (
        ["Month", *"Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()], ["---"] * 13,
        ["Repairs to machines", *(f"{i * 1250:,}" for i in range(11)), "?"]))),
    ("Fourteen dates", block("timeline", points=[[f"Jan {day}", f"Visit number {day}, to the parish of Harlow"]
                                                 for day in (1, 2, 3, 5, 8, 9, 10, 11, 17, 18, 19, 23, 30, 31)])),
    ("Five spans", block("timeline", points=[["Day 0", "Order"], ["Day 10", "Delivery"], ["Day 20", "Work"],
                                             ["Day 40", "Bill"], ["Day 70", "Cash"]],
                         spans=[[0, 4, "The whole cycle"], [1, 3, "Parts on the shelf"], [3, 4, "Waiting for the customer"],
                                [0, 2, "Before any work is done"], [2, 4, "Work not paid for yet"]])),
    ("Hops", block("timeline", points=[[str(i), ""] for i in range(13)],
                   arrows=[["0", "7", "+7"], ["7", "12", "+5"], ["12", "3", "-9"]])),
    ("Twenty-four bars", block("chart", labels=[f"{hour}:00" for hour in range(24)], values=list(range(24)))),
    ("Six long figures", block("chart", labels=["Q1", "Q2", "Q3", "Q4", "Q5", "Q6"], prefix="$",
                               values=[1234567, 1250000, 1180400, 1300250, 999999, 1111111])),
    ("Trillions", "\n".join(block("chart", labels=names, values=[36200000000000, 29100000000000.5], prefix="$")
                            for names in (["2020", "2024"], ["Public debt of the country", "What it earns in a year"]))),
    ("Boxes in a row", block("chart", type="line", labels=["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug"],
                             values=["?", 4, 6, 9, 7, "?", "?", "?"])),
    ("Two boxes for one label", block("chart", labels=["Y1", "Y2", "Y3"], series=[
        {"name": "Income", "values": [95, "?", 120]}, {"name": "Cash", "values": [70, "?", -90]}])),
    ("Big amounts", block("entry", lines=[["Property, plant and equipment, net of depreciation", 1234567890.55, None],
                                          ["Gain on the sale of the old workshop", None, 1200000000], ["Cash", None, "?"]])),
    ("Long formula", "```formula\nPrice of the job = (Hours worked × Rate per hour + Parts at cost × (1 + Markup on parts)"
                     " + Towing) / (1 − Share kept for tax)\n= ? // in dollars\n```"),
    ("Powers", "```formula\nA = P(1 + r/n)^(nt)\nGrowth = (End / Begin)^(1/n) − 1\n```"),
    ("Powers at the end of a line", "```formula\nArea = π × (Diameter of the pipe / 2)^2\n"
                                    "= ? × (1 + ?)^? + Units_ordered^2\n```"),
    ("Hats", "```formula\np\u0302 + p = β\u0302\n```"),
    ("Blanks in a passage", "```passage\nMarie est ____ avec moi.\nHier, je ?[suis|ai] allé au marché.\n```"),
    ("Boxes everywhere", "\n".join((
        block("taccount", accounts=[{"name": "Cash", "debits": [["?", 500], ["Sales", "?"]], "credits": [["?", 300]]},
                                    {"name": "Sales", "debits": [["?", 20]], "credits": [["Cash", 500]]}]),
        block("calc", lines=[["Income from ?", 900], ["Less rent", "?"]], bars=True),
        block("flow", direction="across", steps=["Order", "?", "?"]), block("flow", steps=["Order", "?"]),
        block("tree", q="Is it ours?", yes="?", no={"q": "Is it due in ?", "yes": "Yes: ?", "no": "Nothing"}),
        block("entry", lines=[["?", "?", None], ["?", None, "?"]]), "```formula\nCurrent ratio = ? / ?\n```",
        block("timeline", points=[["Dec 1", "?[Accrued revenue|Deferred revenue]"], ["Dec 31", "?"], ["Jan 15", "Paid"]])))),
    ("Long words", "\n".join((
        f"# {WORD}\n{WORD}\n\n| {WORD} | {WORD} |\n|---|---|\n| {WORD} | 1 |\n",
        block("timeline", points=[["1900", WORD], ["1950", WORD]], spans=[[0, 1, WORD]]),
        block("flow", direction="across", steps=[WORD, WORD]), block("taccount", name=WORD, debits=[[WORD, 1234567.89]]),
        block("entry", lines=[[WORD, 5, None], [WORD, None, 5]]), block("calc", lines=[[WORD, 5], [WORD, 5]], bars=True),
        block("tree", q=WORD, yes=WORD, no={"q": WORD, "yes": WORD, "no": "?"}), block("chart", labels=[WORD], values=[3]),
        f"```choices\n{WORD}\nA. {WORD}{WORD}\nB. {WORD}\n```\n```passage\n1 {WORD}{WORD} // {WORD}\n```",
        f"```order\n{WORD}\n{WORD} {WORD}\n```\n```formula\n{WORD} = {WORD} / {WORD}\n```\n```rule\n{WORD}\n```"))),
]

# What the checks need to know about the page.
HELPERS = """
window.boards = Object.fromEntries([...document.querySelectorAll("body > h3")]
    .map(h => [h.textContent, h.nextElementSibling]));
window.on = (name, what) => [...boards[name].querySelectorAll(what)];
window.spot = e => {
    const { left, right, top, bottom, width, height } = e.getBoundingClientRect();
    return { left, right, top, bottom, width, height }; };
// Where the words of an element are, line by line, and not where its box is.
window.lines = e => {
    const r = document.createRange(); r.selectNodeContents(e);
    return [...r.getClientRects()].filter(r => r.width > 1); };
// How bright a picture is, from 0 to 255, as most of it is: words and lines in it don't count.
window.bright = async png => {
    const img = new Image(); img.src = "data:image/png;base64," + png; await img.decode();
    const pen = new OffscreenCanvas(img.width, img.height).getContext("2d"); pen.drawImage(img, 0, 0);
    const { data } = pen.getImageData(0, 0, img.width, img.height);
    return data.filter((_, i) => i % 4 === 1).sort()[data.length / 8 | 0]; };
window.meet = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1
    && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 2;
"""


def check_widths(page):
    for width in (1000, 700, 560, 480, 340, 320):
        page.size(width, 900)
        wide = page.js("""Object.entries(boards).flatMap(([name, panel]) => {
            const board = panel.querySelector(".board"), over = board.scrollWidth - board.clientWidth;
            return over > 0 ? [`${name}: ${over}px`] : []; })""")
        assert not wide, f"wider than a board of {width}px: {wide}"
        out = page.js("""[...document.querySelectorAll(".viz *, .scroll")]
            .filter(e => !e.closest(".scroll table, .entry table, .sr-only, .ch-y, svg") && spot(e).right > innerWidth + 1)
            .map(e => e.className || e.tagName)""")
        assert not out, f"hanging over the edge at {width}px: {out[:5]}"
    print("ok  nothing is wider than its board, from 1,000 px down to 320")


def check_edges(page):
    page.size(340, 900)
    page.size(340, int(page.js("document.documentElement.scrollHeight")))  # (or a scroll bar takes some of the width)
    over = page.js("""(window.tables = [...document.querySelectorAll(".scroll")]
        .filter(e => e.scrollWidth > e.clientWidth + 12)).map(e => e.scrollWidth - e.clientWidth)""")
    assert len(over) > 2, f"tables wider than a phone: {over}"
    for i, far in enumerate(over):
        shades = []
        for to in (0, far):
            x, y, high = page.js(f"""(() => {{ const e = tables[{i}]; e.scrollLeft = {to}; const s = spot(e);
                return [s.right - 3, s.top, s.height]; }})()""")
            shot = page.send("Page.captureScreenshot", clip={"x": x, "y": y, "width": 3, "height": high, "scale": 1})
            shades.append(page.js(f"bright('{shot['data']}')"))
        assert shades[0] < shades[1] * .8, f"a table {far}px too wide, before and after it is scrolled: {shades}"
    print("ok  a table that goes on has a dark edge there, until it is scrolled to its end")


def check_words(page):
    """No words over other words: those of a timeline's points and spans, the figures, labels and boxes of a chart. Nor when
    the text of the page is set to its largest."""
    for width, size in ((w, size) for size in ("larger", "normal") for w in (1000, 700, 600, 480, 340)):
        page.size(width, 900)
        page.js(f"document.documentElement.dataset.reading = '{size}'")
        meeting = page.js("""[...document.querySelectorAll(".tl-plot, .ch-plot, .ch-rows")].flatMap(plot => {
            const texts = ".tl-at, .tl-label, .tl-note, .tl-say > span:not(.sr-only), .ch-x, .ch-name, .ch-v, .ch-grid b";
            const shown = e => getComputedStyle(e).opacity !== "0" && !e.querySelector(".box");
            const words = [...plot.querySelectorAll(texts)].filter(shown).map(e => [e.textContent, lines(e)]);
            words.push(...[...plot.querySelectorAll(".box")].map(e => ["the box " + e.dataset.n, [spot(e)]]));
            return words.flatMap(([text, a], i) => words.slice(i + 1)
                .filter(([, b]) => a.some(x => b.some(y => meet(x, y)))).map(([other]) => `${text} / ${other}`)); })""")
        assert not meeting, f"one over the other at {width}px, {size} text: {meeting[:4]}"
        broken = page.js("""[...document.querySelectorAll(".ch-x")]
            .filter(e => getComputedStyle(e).opacity !== "0" && !e.textContent.includes(" ") && lines(e).length > 1)
            .map(e => e.textContent)""")
        assert not broken, f"labels broken in two at {width}px: {broken[:4]}"
    print("ok  the words and boxes of timelines and charts never stand over each other")


def check_scale(page):
    page.size(700, 900)
    xs = page.js("on('Timeline to scale', '.tl-dot').map(e => spot(e).left)")
    for x, day in zip(xs, (0, 12, 20, 56)):
        assert abs((x - xs[0]) / (xs[-1] - xs[0]) - day / 56) < .004, f"day {day} is not at its true distance: {xs}"
    spans = page.js("on('Timeline to scale', '.tl-bar').map(e => [spot(e).left, spot(e).right])")
    lengths = sorted((b - a + 4) / (xs[-1] - xs[0]) * 56 for a, b in spans)  # (4 px keep two spans in a row apart)
    assert all(abs(a - b) < .5 for a, b in zip(lengths, (20, 36, 44))), f"spans reach from point to point: {lengths}"
    ground, feet = page.js("""[spot(on("Hops", ".tl-lines")[0]).top, on("Hops", ".tl-bar").map(e => spot(e).bottom)]""")
    assert all(0 <= ground - foot < 8 for foot in feet), f"every hop comes down to the line: {feet}, which is at {ground}"
    page.size(340, 900)
    rows = page.js("on('Timeline, long', '.tl-t').map(e => spot(e).top)")
    assert rows == sorted(rows) and len(set(rows)) == 7, f"a long timeline stands upright on a phone: {rows}"
    short = "on('Timeline, long', '.tl-short').map(e => spot(e).height > 0)"
    assert page.js(short) == [True], "and says that its long gaps are drawn shorter"
    page.size(900, 900)
    assert page.js(short) == [False], "lying across it is to scale"
    page.size(700, 900)

    heights = page.js("on('Bar chart', '.ch-bar').map(e => spot(e).height)")
    assert abs(heights[0] / heights[1] - 42 / 57) < .02, f"bars are as high as their numbers: {heights}"
    feet, zero, below = page.js("""(() => {
        const bars = what => on("Bar chart, two series", what).map(spot);
        return [bars(".ch-bar:not(.below)").map(r => r.bottom), bars(".zero")[0].top, bars(".ch-bar.below")[0].top]; })()""")
    assert all(abs(foot - zero) < 1.5 for foot in feet), f"bars stand on zero: {feet} {zero}"
    assert abs(below - zero) < 1.5, "a loss hangs from zero"
    dots, path = page.js("""(() => {
        const p = on("Line chart, cut scale", ".chart-svg path")[0], m = p.getScreenCTM();
        return [on("Line chart, cut scale", ".ch-dot").map(spot).map(r => [(r.left + r.right) / 2, (r.top + r.bottom) / 2]),
                p.getAttribute("d").match(/[\\d.]+,[\\d.]+/g).map(x => x.split(",").map(Number))
                    .map(([a, b]) => [a * m.a + m.e, b * m.d + m.f])]; })()""")
    assert len(dots) == 4 and all(abs(a - b) < 1 for dot, at in zip(dots, path) for a, b in zip(dot, at)), \
        f"the line runs through its points: {dots} {path}"
    bars = page.js("on('Working, with bars', '.calc-bar i').map(e => [spot(e).left, spot(e).right])")
    assert abs(bars[0][1] - bars[1][1]) < 1 and abs(bars[2][0] - bars[3][1]) < 1, f"each bar goes on from the last: {bars}"
    print("ok  timelines, hops, bars and lines are drawn to scale")


def check_figures(page):
    """The bars say their figures wherever there is room, and there is a table to open where there isn't."""
    for width, shown in ((1000, 6), (700, 6), (560, 0), (340, 0)):
        page.size(width, 900)
        n, table = page.js("""[on("Six long figures", ".ch-v").filter(e => getComputedStyle(e).opacity === "1").length,
            on("Six long figures", ".chart-table").length]""")
        assert (n, table) == (shown, 1), f"on a board of {width}px {n} of 6 bars say their figure"
    page.size(700, 900)
    print("ok  bars say their figures where there is room for them")


def check_lists(page):
    marks, steps = page.js("""[["Coloured boxes", ".tip li"], ["Flow, down", "li"]]
        .map(x => on(...x).map(e => getComputedStyle(e).listStyleType))""")
    assert set(marks) == {"disc"} and set(steps) == {"none"}, f"bullets in a coloured box, not in a drawing: {marks} {steps}"
    print("ok  a list in a coloured box is a list")


def check_formula(page):
    top, line, bottom = page.js("""(() => {
        const [over, , under] = on("Formulas", ".frac")[0].children;
        return [spot(over).bottom, parseFloat(getComputedStyle(under).borderTopWidth), spot(under).top]; })()""")
    assert top <= bottom + .5 and line >= 1, "a fraction has its top over a line over its bottom"
    signs = page.js("[...on('Formulas', '.fm')[0].querySelectorAll('.fm-line > .fm-op')].map(e => spot(e).left)")
    assert len(signs) == 3 and max(signs) - min(signs) < 1, f"the = signs stand under each other: {signs}"
    bracket, power, over, under = page.js("""(() => {
        const [whole, small] = on("Powers", "sup"), [over, , under] = small.querySelector(".frac").children;
        const { top, height } = spot(whole.previousElementSibling);
        const [said] = lines([...whole.childNodes].find(e => e.nodeType === Node.TEXT_NODE));
        return [top + height / 3, (said.top + said.bottom) / 2, spot(over).height, spot(under).height]; })()""")
    assert power < bracket, f"a power stands at the top of a tall bracket: {power}, a third of the way down {bracket}"
    assert over > 14 and under > 14, f"the parts of a fraction in a power have a height, and don't meet: {over}, {under}"
    for width in range(230, 420, 6):
        page.size(width, 900)
        fallen = page.js("""on("Powers at the end of a line", "sup, sub").map(e => [lines(e.previousSibling).pop(), spot(e)])
            .filter(([on, power]) => power.left < on.right - 3 || power.top > on.bottom).map(([on, power]) => power)""")
        assert not fallen, f"a power stays beside what it is on, on a board {width}px wide too: {fallen}"
    hat, bare, _ = page.js("on('Hats', '.fm i').map(e => spot(e).width)")
    assert hat < 1.3 * bare, f"a hat stands on its letter, and not beside it: {hat} wide, and {bare} without it"
    print("ok  fractions are fractions, and = stands under =")


def check_boxes(page):
    said, blanks = page.js("""[on("Blanks in a passage", ".ps-t").map(e => lines(e.firstChild)[0].right),
        on("Blanks in a passage", ".ps-t .blank").map(e => spot(e).left)]""")
    assert all(b >= a - 1 for a, b in zip(said, blanks, strict=True)), f"a box lies over the word before it: {said} {blanks}"
    fields = page.js("""[...document.querySelectorAll(".board .blank")].map(e =>
        [e.tagName, e.dataset.box, e.name, e.getAttribute("aria-label")])""")
    wrong = [f for f in fields if f[0] not in ("INPUT", "SELECT") or not f[1] or not f[2] or f[3] != f"Box {f[1]}: {f[2]}"]
    assert len(fields) > 25 and not wrong, f"every box is a field with its number and name: {wrong}"
    corner = "on({}, '.box').map(e => getComputedStyle(e, '::before').content)"
    assert page.js(corner.format("'One box'")) == ["none"], "the only box has no number"
    assert page.js(corner.format("'Boxes to fill in'"))[:3] == [f'"{n}" / ""' for n in (1, 2, 3)]
    page.send("Emulation.setTouchEmulationEnabled", enabled=True)
    page.size(340, 900, touch=True)
    low = page.js("""[...document.querySelectorAll(".board :is(.blank, .choice)")].map(e => spot(e).height)
        .filter(h => h < 40)""")
    assert not low, f"high enough for a finger: {low}"
    page.send("Emulation.setTouchEmulationEnabled", enabled=False)
    print("ok  boxes are real fields with their names, numbered where there are several, and big enough for a finger")


def check_filled(page):
    """What is typed into a box, or picked, makes it wider: up to the edge of its place, and no further."""
    for width in (700, 500, 340):
        page.size(width, 900)
        for words in ("12,500", "Accounts receivable", "Accounts receivable, net of the allowance"):
            n, out, cut = page.js(f"window.words = {json.dumps(words)};" """(() => {
                const fields = on("Boxes everywhere", ".blank"), pen = new OffscreenCanvas(1, 1).getContext("2d");
                for (const e of fields) e.value = e.options ? e.options[e.options.length - 1].value : words;
                const over = e => {  // (a table may go on beyond the edge: it can be moved)
                    const places = [e.closest(".ta-side, td, .tl-t, .fl-step, .viz"), e.closest("td, .viz")].map(spot);
                    return places.some(({ left, right }) => spot(e).left < left - 1 || spot(e).right > right + 1); };
                const hidden = e => {
                    pen.font = getComputedStyle(e).font;
                    return e.options ? spot(e).width < pen.measureText(e.value).width + 40
                        : words === "12,500" && e.scrollWidth > e.clientWidth; };
                const named = e => `box ${e.dataset.box} (${e.closest(".viz").className})`;
                return [fields.length, fields.filter(over).map(named), fields.filter(hidden).map(named)]; })()""")
            assert n > 16 and not out, f"{words!r} hangs over the edge of its place on a board of {width}px: {out}"
            assert not cut, f"what is in a box can't be read on a board of {width}px: {cut}"
    print("ok  what is typed or picked stays in its place, and a number can be read")


def check_paper(page):
    page.size(700, 900)
    page.send("Emulation.setEmulatedMedia", media="print")
    look = page.js("""[...document.querySelectorAll(".board")].map(e => getComputedStyle(e))
        .map(s => `${s.color} on ${s.backgroundColor}`)""")
    assert set(look) == {"rgb(0, 0, 0) on rgb(255, 255, 255)"}, f"black on white: {set(look)}"
    assert page.js("""[...document.querySelectorAll(".board .scroll, .board .entry")]
        .every(e => getComputedStyle(e).overflowX === "visible")"""), "nothing scrolls on paper"
    if SHOTS:
        printed = page.send("Page.printToPDF", printBackground=False)["data"]
        (SHOTS / "boards.pdf").write_bytes(base64.b64decode(printed))
    page.send("Emulation.setEmulatedMedia", media="")
    print("ok  on paper it is black on white, with nothing left to scroll")


def pictures(page):
    """The whole page, 1,500 px at a time, at both widths."""
    for width in (700, 340):
        page.size(width, 900)
        height = page.js("document.documentElement.scrollHeight")
        page.size(width, int(height))
        for i, top in enumerate(range(0, int(height), 1500), 1):
            clip = {"x": 0, "y": top, "width": width, "height": min(1500, height - top), "scale": 1}
            shot = page.send("Page.captureScreenshot", format="png", clip=clip, captureBeyondViewport=True)["data"]
            (SHOTS / f"boards-{width}-{i:02}.png").write_bytes(base64.b64decode(shot))


if __name__ == "__main__":
    if not find_browser():
        print("skipped: there is no Chrome or Edge here")
        sys.exit(0)
    if SHOTS:
        SHOTS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        gallery = Path(folder) / "gallery.html"
        gallery.write_text(board_gallery.page(board_gallery.BOARDS + HARD), encoding="utf-8")
        with Page(gallery.as_uri(), 700, 900) as page:
            page.js(HELPERS)
            for check in (check_widths, check_edges, check_words, check_scale, check_figures, check_lists, check_formula,
                          check_boxes, check_filled, check_paper):
                check(page)
            if SHOTS:
                pictures(page)
            asked = page.js("performance.getEntriesByType('resource').map(r => r.name).filter(n => !n.startsWith('data:'))")
            assert not asked and not page.errors, f"nothing is fetched and nothing goes wrong: {asked} {page.errors}"
    print("All drawings look as they should.")
