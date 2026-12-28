"""What the tests of the Plan tab, the Calendar and the course map have in common: made-up subjects with a plan in every state,
the page with a network that can be slow or fail, and what the tests do and read on it over and over."""

import contextlib
import json
import re
import shutil
import sys
import time
from datetime import timedelta
from pathlib import Path

import browser
import page_app
from page_app import DATA, URL, open_page, shot

browser.KEYS.update({"ArrowUp": (38, ""), "ArrowDown": (40, ""), "Home": (36, ""), "End": (35, ""), "PageUp": (33, ""),
                     "PageDown": (34, ""), "Delete": (46, "")})

# ---------------------------------------------------------------------------
# The made-up subjects
# ---------------------------------------------------------------------------

BASICS = "Bookkeeping Basics"        # a course on a platform, on track (tests/fixtures/course.json)
QUESTIONS = "Question Bank"          # a course of questions: scores, and a mini exam
LEDGER = "The Workshop Ledger"       # a book
BEHIND = "Payroll Certificate"       # more work than time, and no amount of time a day would do
SHORT = "Sales Tax Certificate"      # more work than time, and an hour more a day would do
EXAM_DAY, PAST = "Exam Day", "Last Month"
FINISHED = "Short Course"            # nothing left to do
MIDWAY = "Evening Class"             # begun nine days ago, with some of it done since
UNPLANNED = "Tax Primer"             # a course map, and no plan yet
EMPTY = "Spreadsheets"               # neither
BROKEN = "Damaged"                   # a course map that can't be used
CLUB = "The Odyssey"
WIDTHS = ((1440, 900), (960, 800), (390, 844))


def module(code: str, title: str, **more) -> dict:
    return {"code": code, "title": title, "videos": 4, "video_min": 80, "mcqs": 20, "mcq_min": 40, **more}


def questions(code: str, title: str, n: int = 20) -> dict:
    return {"code": code, "title": title, "mcqs": n, "mcq_min": 2 * n}


PAYROLL = {"provider": "Harbor Prep", "units": [
    {"code": "P1", "title": "Wages and deductions",
     "modules": [module("P1-M1", "Gross pay"), module("P1-M2", "Deductions"), module("P1-M3", "Payday")]},
    {"code": "P2", "title": "Returns", "modules": [module("P2-M1", "Quarterly returns"), module("P2-M2", "Year-end forms")]}],
    "exams": [{"code": "ME1", "title": "Mini Exam 1", "covers": ["P1", "P2"], "after": "P2", "minutes": 75},
              {"code": "SE1", "title": "Simulated Exam 1", "minutes": 240}]}
BANK = {"provider": "Harbor Prep", "links": {"practice": "https://learn.example.com/practice"}, "units": [
    {"code": "Q1", "title": "Accounts", "modules": [questions("Q1-M1", "Cash"), questions("Q1-M2", "Receivables", 10)]},
    {"code": "Q2", "title": "Statements", "modules": [questions("Q2-M1", "Balance sheet"), questions("Q2-M2", "Cash flows")]}],
    "exams": [{"code": "ME1", "title": "Mini Exam 1", "covers": ["Q1"], "after": "Q1", "minutes": 50}]}
BOOK = {"kind": "book", "title": "The Workshop Ledger", "units": [
    {"code": "Part 1", "title": "Setting up", "modules": [
        {"code": "Ch01", "title": "What a ledger is for", "pages": 24, "questions": 12, "scenarios": 2},
        {"code": "Ch02", "title": "The first entries", "pages": 30, "questions": 15}]},
    {"code": "Part 2", "title": "A year of it", "modules": [
        {"code": "Ch03", "title": "Closing a month", "pages": 18, "questions": 10}]}]}
LESSON = {"provider": "Harbor Prep", "units": [
    {"code": "S1", "title": "All of it", "modules": [module("S1-M1", "One lesson")]}]}

ids: dict[str, str] = {}     # each subject's id, by its name
_as_made = DATA.parent / "as-made"


def prepare(basics: str) -> None:
    from tutor import plan as P
    from tutor import store
    today, day = P.study_date(), timedelta(days=1)
    ids[BASICS] = basics

    def subject(name: str, course: dict | None = None, exam=None, week: tuple[int, int] = (60, 60), start=today,
                style: str = "") -> str:
        sid = ids[name] = store.create_subject(name, "", style)["id"]
        if course:
            store._write(P.course_path(sid), course)
        if exam:
            P.build(sid, exam.isoformat(), *week, today=start)
        return sid

    subject(QUESTIONS, BANK, today + 40 * day, (200, 200))
    subject(LEDGER, BOOK, today + 30 * day, (45, 0))
    subject(BEHIND, PAYROLL, today + 6 * day, (45, 45))
    subject(SHORT, PAYROLL | {"exams": []}, today + 14 * day, (60, 60))
    subject(EXAM_DAY, LESSON, today, start=today - 9 * day)
    subject(PAST, LESSON, today - 3 * day, start=today - 12 * day)
    sid = subject(FINISHED, LESSON, today + 20 * day)
    for t in P.load_plan(sid)["tasks"]:
        if not t.get("flex"):
            P.complete(sid, t["id"], **({"correct": 18, "total": 20} if t["kind"] == "mcq" else {}))
    # Nine days ago the first module's videos in two parts, the day after the rest of it; and nothing since.
    sid = subject(MIDWAY, PAYROLL, today + 45 * day, (90, 120), start=today - 9 * day)
    P.complete(sid, "P1-M1-videos", today - 9 * day, finished=False, minutes=40)
    P.complete(sid, "P1-M1-videos", today - 8 * day)
    P.complete(sid, "P1-M1-teachback", today - 8 * day, outcome="covered")
    P.complete(sid, "P1-M1-mcq", today - 8 * day, correct=15, total=20)
    subject(UNPLANNED, PAYROLL)
    subject(EMPTY)
    P.course_path(subject(BROKEN)).write_text('{"units": [', encoding="utf-8")
    subject(CLUB, style="discussion")
    shutil.copytree(DATA, _as_made)


def put_back(name: str) -> None:
    """The subject's own files as they were made."""
    folder = DATA / "subjects" / ids[name]
    shutil.rmtree(folder)
    shutil.copytree(_as_made / "subjects" / ids[name], folder)


def plan_of(name: str) -> dict:
    from tutor import plan as P
    return P.load_plan(ids[name])


def task_of(name: str, task: str) -> dict:
    return next(t for t in plan_of(name)["tasks"] if t["id"] == task)


def course_of(name: str) -> dict | None:
    from tutor import plan as P
    path = P.course_path(ids[name])
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


# ---------------------------------------------------------------------------
# The page
# ---------------------------------------------------------------------------

# Every request, by name ("GET subjects/x/plan") and with what it sent. Those that match net.hold wait until they are let go;
# those that match net.fail never arrive; and those that match net.lose do, but the answer to them is lost.
NET = r"""
(() => {
  const net = window.net = { log: [], held: [], hold: "", fail: "", lose: "" };
  Object.assign(net, JSON.parse(sessionStorage.getItem("net") || "{}"));
  net.sent = (call) => net.log.filter((r) => r.call === call);
  net.letGo = () => { net.hold = ""; net.held.splice(0).forEach((go) => go()); };
  const real = window.fetch, is = (pattern, call) => pattern && new RegExp(pattern).test(call);
  window.fetch = async (url, options = {}) => {
    const call = `${options.method || "GET"} ${String(url).replace("/api/", "")}`;
    net.log.push({ call, body: typeof options.body === "string" ? JSON.parse(options.body) : null });
    if (is(net.hold, call)) await new Promise((go) => net.held.push(go));
    if (is(net.fail, call)) throw new TypeError("Failed to fetch");
    const lose = is(net.lose, call), answer = await real(url, options);
    if (lose) throw new TypeError("Failed to fetch");
    return answer;
  };
  // Another site's page is never really opened from here. window.went: where it would have gone.
  window.went = [];
  window.addEventListener("click", (e) => {
    const link = e.target.closest?.('a[target="_blank"]');
    if (link) { e.preventDefault(); window.went.push(link.href); }
  }, true);
})();
"""


# The page's clock, so many days ahead.
CLOCK = """
(() => {
  const ahead = DAYS * 86400000, Real = Date;
  window.Date = class extends Real {
    constructor(...of) { if (of.length) super(...of); else super(Real.now() + ahead); }
    static now() { return Real.now() + ahead; }
  };
})();
"""


@contextlib.contextmanager
def opened():
    """The page, on what is always a Thursday: the made-up plans have more time at weekends, and what is planned for today
    would otherwise depend on the day the tests are run on."""
    from tutor import config, store
    days = (3 - store.study_date().weekday()) % 7
    config.DAY_START_HOUR -= 24 * days
    with open_page(prepare=prepare, patience=60) as page:
        for source in (CLOCK.replace("DAYS", str(days)), NET):
            page.send("Page.addScriptToEvaluateOnNewDocument", source=source)
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)  # as in the window somebody is working in
        still_page = {"name": "prefers-reduced-motion", "value": "reduce"}  # nothing slides
        page.send("Emulation.setEmulatedMedia", features=[still_page])
        yield page


def fresh(page, name: str = BASICS, address: str = "#plan", again: bool = False, until: str = "", **net) -> None:
    """What a check starts from: this subject as it was made, at this address, on a page that has just been opened.
    again: with what this browser has kept of it, and the subject as it is by now. net: requests to hold back or to lose
    from the start. until: what to wait for, when it isn't everything (because some of it won't come)."""
    page.js(f"""(() => {{ {"" if again else 'localStorage.removeItem("tutor.maps"); localStorage.removeItem("tutor.session");'}
        localStorage.setItem("tutor.subject", {json.dumps(ids[name])});
        sessionStorage.setItem("net", {json.dumps(json.dumps(net))}); }})()""")
    page.goto(f"{URL}static/css/plan.css")  # (away from the page: nothing of the last check goes on meanwhile)
    if not again:
        put_back(name)
    page.goto(URL + address)
    page.wait("typeof showPlace === 'function'")
    page.js("sessionStorage.removeItem('net')")
    if until:
        page.wait(until)
    else:
        settled(page)


def settled(page) -> None:
    page.wait("state.view && state.detail && planAsked && !resuming"
              " && (state.view !== 'plan' || isDiscussion() || state.course)")
    if page.js("state.view === 'calendar'"):
        page.wait("state.cal.data")


def choose(page, name: str) -> None:
    """Picks a subject in the header, as the learner does."""
    page.js(f"""(() => {{ const sel = $("#subjectSelect"); sel.value = {json.dumps(ids[name])};
        sel.dispatchEvent(new Event("change", {{ bubbles: true }})); }})()""")


def still(page) -> None:
    """Two frames on: what has just changed is where it goes. (With reduced motion a style takes effect a frame later.)"""
    page.js("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")


def press(page, css: str) -> None:
    """A real click, once the list it is in has stood still for a moment (see tooSoon in items.js)."""
    page.wait("!tooSoon() && !document.querySelector('[aria-busy=true]')")
    still(page)
    page.js("for (const said of document.querySelectorAll('#notices .say')) said.old = true")
    page.click(css)


def press_slowly(page, css: str) -> None:
    """A click at the pace of a hand: what comes of leaving the box they were in is done before the button is let go."""
    still(page)
    at = page.js(f"""(() => {{ const e = document.querySelector({json.dumps(css)});
        e.scrollIntoView({{ block: "center" }});
        const r = e.getBoundingClientRect(); return {{ x: r.x + r.width / 2, y: r.y + r.height / 2 }}; }})()""")
    for kind in ("mousePressed", "mouseReleased"):
        page.send("Input.dispatchMouseEvent", type=kind, button="left", clickCount=1, **at)
        page.js("new Promise((done) => setTimeout(done, 100))")


def fill(page, css: str, text: str) -> None:
    """Types over what is in a box."""
    page.wait(f"document.querySelector({json.dumps(css)})")
    page.js(f"document.querySelector({json.dumps(css)}).focus(); document.querySelector({json.dumps(css)}).select?.()")
    if text:
        page.send("Input.insertText", text=text)
    else:
        page.key("Delete")


def turn_to(page, css: str, value: str) -> None:
    """Sets a list or a date."""
    page.js(f"""(() => {{ const e = document.querySelector({json.dumps(css)}); e.value = {json.dumps(value)};
        for (const type of ["input", "change"]) e.dispatchEvent(new Event(type, {{ bubbles: true }})); }})()""")


def shown(page, css: str) -> bool:
    return page.js(f"!!document.querySelector({json.dumps(css)})?.checkVisibility()")


def text(page, css: str) -> str:
    return re.sub(r"\s+", " ", page.js(f"document.querySelector({json.dumps(css)})?.innerText") or "").strip()


def texts(page, css: str) -> list[str]:
    """What each of these says, as far as it can be seen."""
    found = page.js(f"""[...document.querySelectorAll({json.dumps(css)})]
        .filter((e) => e.checkVisibility()).map((e) => e.innerText)""")
    return [re.sub(r"\s+", " ", t).strip() for t in found]


def focused(page) -> str:
    """What has the keyboard, by its id or by what it does."""
    return page.js("""(({ id, dataset, tagName }) =>
        id || dataset.do || dataset.open || dataset.day || tagName)(document.activeElement)""")


def sent(page, call: str) -> list:
    """What was sent with each request of this name. {} in the name: the id of the subject on show."""
    return page.js(f"net.sent({json.dumps(call)}.replace('{{}}', state.subjectId)).map((r) => r.body)")


def notices(page) -> list[str]:
    return page.js("[...document.querySelectorAll('#notices .say')].map((n) => n.textContent)")


def told(page, *words: str) -> str:
    """The newest notice, once there is one that says all of this and wasn't there before the last press."""
    want = " && ".join(["!n.old", *(f"n.textContent.includes({json.dumps(w)})" for w in words)])
    return page.wait(f"[...document.querySelectorAll('#notices .say')].findLast((n) => {want})?.textContent")


def undo(page) -> None:
    """Presses Undo in the newest notice, and waits until that is done."""
    still(page)
    page.js("window.undone = [...document.querySelectorAll('#notices .notice')].at(-1)")
    page.click("#notices .notice:last-child button")
    page.wait("!window.undone.isConnected")


def forgive(page, *words: str) -> None:
    """Takes what was caused on purpose out of what the page logged."""
    for log in (page.errors, page.failed):
        log[:] = [line for line in log if not any(w in line for w in words)]


# ---------------------------------------------------------------------------
# The course map's table
# ---------------------------------------------------------------------------

MAP = "#plan/map"
BASICS_MAP = [["A1", ["A1-M1", "A1-M2", "A1-M3"]], ["A2", ["A2-M1", "A2-M2"]], ["A3", ["A3-M1"]]]


def open_map(page) -> None:
    """From the Plan tab to the map's own page."""
    press(page, "#courseOpenBtn")
    page.wait("document.activeElement.id === 'courseTitle' && mapEdit?.subject === state.subjectId")


def box(page, code: str, control: str) -> str:
    """Finds a control of the unit, module or exam with this code, or else with this title, as the table stands now."""
    name = f"{code} {control}"
    page.wait(f"""(() => {{ const at = {node_of(code, control)};
        if (at) at.dataset.at = {json.dumps(name)};
        return !!at; }})()""")
    return f'[data-at="{name}"]'


def node_of(name: str, control: str) -> str:
    return f"""((all) => ["code", "title"]
          .map((by) => all.find((x) => x.closest(".map-part").thing[by] === {json.dumps(name)})).find(Boolean))(
        [...document.querySelectorAll('#courseTable .map-part [data-do="{control}"]')])"""


def value(page, code: str, control: str):
    return page.wait(f"(({{ value }}) => ({{ value }}))({node_of(code, control)})")["value"]


def says(page, *words: str) -> str:
    """What stands beside Save, once it says this."""
    want = " && ".join(f"t.includes({json.dumps(w)})" for w in words)
    return page.wait(f"((t) => {want} && t)($('#courseSays').textContent)")


def table(page) -> list:
    """The units on the page, each with the codes of its modules, as the boxes have them."""
    return page.js("""[...document.querySelectorAll('#courseTable .map-unit')].map((u) => [
        u.querySelector('.map-head .code input').value,
        [...u.querySelectorAll('.map-row > .code input')].map((c) => c.value)])""")


def problems(page) -> list[str]:
    return texts(page, "#courseTable .map-problems li")


def checked(page) -> None:
    """The server has looked over what is in the table now."""
    page.wait("mapEdit.tidied || (mapEdit.text === null && !mapEdit.course.units.length)")


def leave(page) -> None:
    """The keyboard leaves the table."""
    page.js("$('#courseTitle').focus()")


# ---------------------------------------------------------------------------
# How it looks
# ---------------------------------------------------------------------------

# What would have to be scrolled sideways to be seen.
TOO_WIDE = """[document.documentElement, document.body, $("#main"), ...document.querySelectorAll(".dlg, .dlg-body, .panel")]
    .filter((e) => e.scrollWidth > e.clientWidth + 1)
    .map((e) => `${e.id || e.className || e.tagName}: ${e.scrollWidth} in ${e.clientWidth}`)"""
# What is too small for a finger. (Links in a line of text are as tall as the line.)
TOO_SMALL = """[...document.querySelectorAll(":is(main, dialog[open]) :is(button, a, input, select, summary, .map-tick)")]
    .filter((e) => e.checkVisibility() && !e.closest(".sr-only") && !e.matches(".link, .map-tick input, .pick input"))
    .map((e) => [e.dataset.do || e.id || e.textContent.trim().slice(0, 30), e.getBoundingClientRect()])
    .filter(([, r]) => r.height < 39.5 || r.width < 39.5)
    .map(([name, r]) => `${name}: ${Math.round(r.width)} by ${Math.round(r.height)}`)"""
# Boxes to type in with letters so small that an iPhone enlarges the page to show them.
SMALL_TYPE = """[...document.querySelectorAll(":is(main, dialog[open]) :is(input, select, textarea)")]
    .filter((e) => !["checkbox", "radio"].includes(e.type) && e.checkVisibility())
    .filter((e) => parseFloat(getComputedStyle(e).fontSize) < 16).map((e) => e.dataset.do || e.id || e.ariaLabel)"""
# Lines of text longer than anybody likes to read: 68 characters and a little.
TOO_LONG = """[...document.querySelectorAll("main p, dialog[open] p")].filter((p) => p.checkVisibility()).filter((p) => {
    const style = getComputedStyle(p), rule = document.createElement("span");
    rule.style.cssText = `position: absolute; visibility: hidden; width: 70ch; font: ${style.font}`;
    p.append(rule);
    const most = rule.getBoundingClientRect().width;
    rule.remove();
    return p.getBoundingClientRect().width > most && p.textContent.length > 70; }).map((p) => p.textContent.slice(0, 60))"""


def resize(page, width: int = 1280, height: int = 800) -> None:
    """Another window, or a phone, once the page has settled in it."""
    phone = width < 500
    page.size(width, height, phone)
    page.send("Emulation.setTouchEmulationEnabled", enabled=phone)
    page.wait(f"innerWidth === {width} && innerHeight === {height}")
    still(page)


def looks(page, name: str, whole: bool = False, sizes=WIDTHS) -> None:
    """A picture at each size, where nothing sticks out at the side, no line is too long to read, one button at most is the
    main one, and on a phone everything is big enough for a finger. whole: all of the tab, not only what a window shows."""
    for width, height in sizes:
        resize(page, width, height)
        assert page.js(TOO_WIDE) == [], (name, width, page.js(TOO_WIDE))
        assert page.js(TOO_LONG) == [], (name, width, page.js(TOO_LONG))
        green = page.js("""[...(document.querySelector("dialog[open]") || $("main")).querySelectorAll(".primary")]
            .filter((b) => b.checkVisibility()).map((b) => b.textContent)""")
        assert len(green) <= 1, (name, width, green)
        if width < 500:
            assert page.js(TOO_SMALL) == [] == page.js(SMALL_TYPE), (name, page.js(TOO_SMALL), page.js(SMALL_TYPE))
        if whole and page_app.SHOTS:
            tall = page.js("$('#main').scrollHeight + $('#main').getBoundingClientRect().top")
            resize(page, width, max(height, min(6000, int(tall) + 2)))
        shot(page, f"{name}-{width}")
    resize(page)


def run(checks: list, title: str) -> None:
    """The checks, one after the other: those named on the command line after the folder for screenshots ("-": none), or all."""
    if page_app.SHOTS and page_app.SHOTS == Path("-"):
        page_app.SHOTS = None
    wanted = sys.argv[2:]
    start = time.time()
    with opened() as page:
        for check in checks:
            if not wanted or check.__name__.removeprefix("check_") in wanted:
                check(page)
                assert not page.errors and not page.failed, (check.__name__, page.errors, page.failed)
    print(f"All {title} checks passed, in {time.time() - start:.0f} seconds.")
