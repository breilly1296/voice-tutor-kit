"""Check what every tab shares, in a real (headless) browser: the header, the tabs' addresses, choosing, making and deleting a
subject, Settings, and what the page says when something is slow or goes wrong. (How the app is run for it: page_app.py.)
Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\shell_page_test.py [folder for screenshots]
"""

import contextlib
import json
import re
import time
from datetime import date, timedelta

import browser
from page_app import IDLE, open_page, shot

browser.KEYS.update({"ArrowDown": (40, ""), "ArrowUp": (38, ""), "Home": (36, ""), "End": (35, "")})

BASICS, CLUB = "Bookkeeping Basics", "The Odyssey"
LONG = "Intermediate Bookkeeping for Small Repair Workshops, Second Year"
WIDTHS = (390, 700, 760, 960, 1440)
TABS = ("plan", "calendar", "session", "progress", "materials")
TODAY = date.today()

# Every request the page makes, by name ("PATCH subjects/x") and with what it sent. Those that match net.hold wait until they
# are let go, and those that match net.fail never arrive. net.out: how many are waiting for their answer. net.expired: the
# sign-in has run out, and what stands before the hosted app answers. (Put in ahead of the page's own scripts: see `reload`.)
NET = r"""
(() => {
  const net = window.net = { log: [], held: [], hold: "", fail: "", out: 0,
    ...JSON.parse(sessionStorage.getItem("net") || "{}") };
  net.sent = (call) => net.log.filter((r) => r.call === call);
  net.letGo = () => { net.hold = ""; net.held.splice(0).forEach((go) => go()); };
  const real = window.fetch;
  window.fetch = async (url, options = {}) => {
    const call = `${options.method || "GET"} ${String(url).replace("/api/", "")}`;
    net.log.push({ call, body: typeof options.body === "string" ? JSON.parse(options.body) : null });
    net.out++;
    try {
      if (net.hold && new RegExp(net.hold).test(call)) await new Promise((go) => net.held.push(go));
      if (net.fail && new RegExp(net.fail).test(call)) throw new TypeError("Failed to fetch");
      if (net.expired) return new Response("", { status: 401 });
      return await real(url, options);
    } finally { net.out--; }
  };
})();
"""

copies = []     # the earlier copies of a subject, newest first
restored = []   # which of them were gone back to
costs = {}      # what GET /api/costs answers
damaged = []    # the subjects whose own description can't be read, as GET /api/damaged lists them


def prepare(sid):
    """Two more subjects, and stand-ins for the endpoints that keep copies and add up what was spent. A subject's purpose is
    saved here too."""
    from fastapi import APIRouter, File, HTTPException, UploadFile
    from pydantic import BaseModel

    from tutor import server, store

    store.create_subject(LONG, "Another made-up course.")
    store.create_subject(CLUB, "A book at a time.", "discussion")
    copies[:] = [{"id": day, "date": day, "time": "", "topics": 40, "demonstrated": 12 - n, "plan_done": 30 - n, "ideas": 1,
                  "files": ["progress", "plan", "course", "ideas"]}
                 for n in range(8) for day in [(TODAY - timedelta(days=n)).isoformat()]]
    costs.update(today=0.42, unpriced=[], months=[
        {"month": TODAY.strftime("%Y-%m"), "cost": 12.31, "by": {"session": 11.0, "scan": 1.31, "draft": 0}},
        {"month": (TODAY.replace(day=1) - timedelta(days=1)).strftime("%Y-%m"), "cost": 30.2, "by": {"session": 30.2}}])
    r = APIRouter()

    class Patch(BaseModel):
        name: str | None = None
        description: str | None = None
        purpose: str | None = None

    class Restore(BaseModel):
        date: str
        files: list[str]

    class Limit(BaseModel):
        dollars: float | None

    @r.patch("/api/subjects/{s}")
    def patch(s: str, body: Patch):
        meta = store.update_subject(s, body.name, body.description)
        if body.purpose:
            meta["purpose"] = body.purpose
            store._write(store.subject_dir(s) / "subject.json", meta)
        return meta

    @r.get("/api/costs")
    def get_costs(months: int = 3):
        return costs

    @r.put("/api/costs/limit")
    def keep_limit(body: Limit):
        costs["limit"] = body.dollars

    @r.get("/api/subjects/{s}/snapshots")
    def snapshots(s: str):
        return [] if store.is_discussion(store.get_subject(s)) else copies

    @r.post("/api/subjects/{s}/snapshots/restore")
    def restore(s: str, body: Restore):
        restored.append(body.date)
        kept = f"{TODAY}-1405{len(restored):02}"
        copies.insert(0, {**copies[0], "id": kept, "date": TODAY.isoformat(), "time": "14:05"})
        return {"restored": copies[0]["files"], "kept": kept}

    @r.post("/api/subjects/import")
    def bring_in(file: UploadFile = File(...), mode: str = "ask"):
        if file.filename == "big.zip":
            raise HTTPException(413)
        if mode == "ask":
            raise HTTPException(409, {"exists": {"id": sid, "name": BASICS, "last_used": "2026-12-20T18:00:00"},
                                      "file": {"name": BASICS, "last_used": "2026-12-22T09:00:00"},
                                      "message": f"There is a subject called {BASICS} here already."})
        if mode == "replace":
            return {"subject": store.get_subject(sid), "kept_in": "replaced/bookkeeping-basics"}
        return {"subject": store.create_subject(f"{BASICS} (copy)", "Brought in."), "kept_in": ""}

    @r.get("/api/damaged")
    def get_damaged():
        return damaged

    server.app.router.routes[:0] = r.routes


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@contextlib.contextmanager
def opened():
    with open_page(prepare=prepare, patience=60) as page:
        page.send("Page.addScriptToEvaluateOnNewDocument", source=NET)
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)  # as in the window somebody is working in
        reload(page)
        settled(page)
        yield page


def reload(page, address=None, **net):
    """The page afresh, at another address if one is given. hold, fail: requests to hold back or lose from the start."""
    page.js(f"sessionStorage.setItem('net', JSON.stringify({json.dumps(net)}))")
    if address is not None:
        page.js(f"history.replaceState(null, '', '/{address}')")
    page.js("window.before = true")
    page.send("Page.reload")
    page.wait("!window.before && document.readyState === 'complete' && typeof showPlace === 'function'")
    page.js("sessionStorage.removeItem('net')")


def settled(page):
    page.wait("subjectList.loaded && state.view && state.detail && planAsked && !resuming")


def fresh(page, name=BASICS, view="progress"):
    """What a check starts from: nothing open, nothing said, nothing held back or failing, and this subject on this tab."""
    page.js("""net.fail = ""; net.letGo(); net.log = []; document.activeElement.blur();
        document.querySelectorAll("dialog[open]").forEach((d) => d.close());""")
    if page.js("currentSubject().name") != name:
        choose(page, name)
    settled(page)
    page.js(f"showView('{view}')")
    clear_notices(page)


def choose(page, name):
    """Picks a subject in the header, as the learner does."""
    page.js(f"""(() => {{ const sel = $('#subjectSelect');
        sel.value = [...sel.options].find((o) => o.textContent === {json.dumps(name)}).value;
        sel.dispatchEvent(new Event("change", {{ bubbles: true }})); }})()""")


def menu(page, what):
    page.click("#subjectMenuBtn")
    page.click(f'#subjectMenu [data-do="{what}"]')


def close_about(page, how):
    """Closes the dialog and waits for what that sets off (its "close" comes a moment after it is gone)."""
    page.js("""window.shut = false;
        $('#aboutDlg').addEventListener("close", () => setTimeout(() => { window.shut = true; }), { once: true })""")
    how()
    page.wait("shut")


def fill(page, css, text):
    """Types over what is in a box."""
    page.js(f"$({json.dumps(css)}).focus(); $({json.dumps(css)}).select()")
    page.send("Input.insertText", text=text)


def pick(page, css):
    """Ticks a box or chooses a radio button, wherever in its dialog it is."""
    page.js(f"$({json.dumps(css)}).click()")


def turn_to(page, css, value):
    """Sets a slider or a list."""
    page.js(f"""(() => {{ const e = $({json.dumps(css)}); e.value = {json.dumps(value)};
        for (const type of ["input", "change"]) e.dispatchEvent(new Event(type, {{ bubbles: true }})); }})()""")


def wheel(page, by, x=300, y=10):
    """Turns the mouse wheel. (A script can also scroll what a person can't.)"""
    page.send("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=0, deltaY=by)


def shown(page, css):
    return page.js(f"!!$({json.dumps(css)})?.checkVisibility()")


def text(page, css):
    return re.sub(r"\s+", " ", page.js(f"$({json.dumps(css)}).innerText") or "").strip()


def notices(page):
    return page.js("[...document.querySelectorAll('.notice .say')].map((n) => n.textContent)")


def clear_notices(page):
    page.js("document.querySelectorAll('.notice').forEach((n) => n.remove())")


def focused(page):
    return page.js("""(({ id, dataset, tagName }) => id || dataset.do || dataset.view || tagName)(document.activeElement)""")


def sent(page, call):
    return page.js(f"net.sent({json.dumps(call)}).map((r) => r.body)")


def subject_id(page, name):
    return page.js(f"state.subjects.find((s) => s.name === {json.dumps(name)}).id")


def forgive(page, *words):
    """Takes what was caused on purpose out of what the page logged."""
    for log in (page.errors, page.failed):
        log[:] = [line for line in log if not any(w in line for w in words)]


# What would have to be scrolled sideways to be seen.
TOO_WIDE = """[document.documentElement, document.body, $("#main"), ...document.querySelectorAll(".dlg, .dlg-body")]
    .filter((e) => e.scrollWidth > e.clientWidth)
    .map((e) => `${e.id || e.className || e.tagName}: ${e.scrollWidth} in ${e.clientWidth}`)"""


def at_each(page, widths=WIDTHS, height=844):
    for width in widths:
        page.size(width, height)
        page.js("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(done)))")
        assert page.js(TOO_WIDE) == [], (width, page.js(TOO_WIDE))
        yield width
    page.size(1280, 800)


# ---------------------------------------------------------------------------
# The header
# ---------------------------------------------------------------------------

USED = "{ input: 21000, cache_read: 1280000, cache_write: 90000, cache_write_1h: 0, output: 21400, cost: 101.42, unpriced: 0 }"
HEADER = ["#subjectSelect", "#subjectMenuBtn", "#sessionChip", "#costBtn", "#settingsBtn",
          *(f'.tab[data-view="{view}"]' for view in TABS)]


def check_header(page):
    fresh(page, LONG)
    page.js(f"""showUsage({USED}); renderSessionChip('Tutor thinking', 4210, 'thinking');
        document.querySelectorAll('.tab').forEach((t) => t.classList.remove('hidden'))""")  # (as with a plan: all five)
    for width in at_each(page, (320, 360, 390, 480, 700, 701, 760, 960, 1100, 1199, 1200, 1440)):
        boxes = page.js(f"""{json.dumps(HEADER)}.map((s) => [s, $(s)]).filter(([, e]) => e.checkVisibility())
            .map(([s, e]) => {{ const r = e.getBoundingClientRect(); return [s, r.left, r.right, r.top, r.bottom]; }})""")
        assert len(boxes) == len(HEADER), boxes
        for name, left, right, top, bottom in boxes:
            assert left >= 0 and right <= width, f"{name} runs off a {width}px window ({left:.0f} to {right:.0f})"
            for other, l2, r2, t2, b2 in boxes:
                apart = right <= l2 or r2 <= left or bottom <= t2 or b2 <= top
                assert other == name or apart, f"{name} and {other} overlap at {width}px"
        assert page.js("$('#subjectSelect').offsetWidth") <= 220, width
        shot(page, f"header-{width}")
    page.js("showUsage(null); renderSessionChip('')")
    print("ok  with a long name, a long session and its cost, the whole header fits from 320px to 1440px")


def check_chip(page):
    fresh(page)
    assert not shown(page, "#sessionChip") and page.js("document.title") == "Progress · Voice Tutor"
    page.js("renderSessionChip('Tutor thinking', 4210, 'thinking')")
    assert page.js("$('#sessionChip').getAttribute('aria-label')") == "Tutor thinking 1:10:10, back to the session"
    page.js("renderSessionChip('Listening', 760, 'listening')")
    assert text(page, "#sessionChip") == "Listening 12:40" and page.js("$('#sessionChip').dataset.kind") == "listening"
    assert page.js("document.title") == "12:40 Listening · Voice Tutor"
    page.click("#sessionChip")
    assert page.js("state.view") == "session" and not shown(page, "#sessionChip")
    assert page.js("document.title") == "12:40 Listening · Voice Tutor", "the window's title has it on the Session tab too"
    page.js("renderSessionChip(''); showView('progress')")
    assert not shown(page, "#sessionChip") and page.js("document.title") == "Progress · Voice Tutor"
    print("ok  a session in progress shows in the header on every other tab, leads back to it, and is in the window's title")


def check_cost(page):
    fresh(page)
    assert not shown(page, "#costBtn"), "nothing spent, nothing shown"
    page.js(f"tts.chars = 8200; showUsage({USED})")
    assert text(page, "#costBtn").endswith("$101.42")
    page.click("#costBtn")
    said = text(page, "#costBox")
    for words in ("About $101.42 so far in this session", "Sent to Claude 1,391,000 tokens",
                  "1,280,000 of them were read back", "Written by Claude 21,400 tokens",
                  "Spoken by the voice 8,200 characters", "The Claude Console shows what was billed"):
        assert words in said, (words, said)
    assert page.js("$('#costBtn').getAttribute('aria-expanded')") == "true"
    shot(page, "cost")
    page.key("Escape")
    assert not shown(page, "#costBox") and focused(page) == "costBtn"
    assert page.js("$('#costBtn').getAttribute('aria-expanded')") == "false"
    page.click("#costBtn")
    page.click("#topicsTitle")
    assert not shown(page, "#costBox"), "a click anywhere else puts it away"
    page.js("showUsage({ input: 900, cache_read: 0, cache_write: 0, output: 20, cost: 0.004 })")
    page.click("#costBtn")
    assert text(page, "#costBox").startswith("Under 1 cent so far in this session"), text(page, "#costBox")[:60]
    page.key("Escape")
    page.js("""showUsage({ input: 4000, cache_read: 0, cache_write: 0, output: 1000, cost: 0, unpriced: 5000,
        unpriced_models: ["claude-new-model"] })""")
    assert text(page, "#costBtn").endswith("5k tokens"), "with no price for the model, it says what it knows"
    page.click("#costBtn")
    assert "5,000 tokens went to claude-new-model, which this app has no price for" in text(page, "#costBox")
    page.js("showUsage({ ...state.usage, unpriced_models: undefined })")  # (a session from before they were noted)
    assert "5,000 tokens went to a model this app has no price for" in text(page, "#costBox")
    page.click("#monthBtn")
    page.wait("$('#settingsDlg').open && $('.sums')")
    assert focused(page) == "spendingTitle"
    page.key("Escape")
    assert focused(page) == "costBtn", "closing Settings goes back to where it was opened from"
    page.click("#costBtn")
    page.js("showUsage(null); tts.chars = 0")
    assert not shown(page, "#costBtn") and not shown(page, "#costBox")
    print("ok  the cost is a button that spells itself out, in words, and leads to the month's spending")


def check_menu(page):
    fresh(page)
    expanded = "$('#subjectMenuBtn').getAttribute('aria-expanded')"
    page.js("""window.heard = []; $('#subjectSelect').focus();
        for (const type of ["keydown", "keyup"]) document.addEventListener(type, (e) => heard.push(e.key))""")
    page.key("Tab")
    assert focused(page) == "subjectMenuBtn" and page.js(expanded) == "false"
    page.key("Enter")
    assert shown(page, "#subjectMenu") and focused(page) == "add" and page.js(expanded) == "true"
    shot(page, "menu")
    for key, to in (("ArrowDown", "about"), ("End", "remove"), ("ArrowDown", "add"), ("ArrowUp", "remove"),
                    ("Home", "add"), ("r", "rename"), ("d", "remove")):
        page.key(key)
        assert focused(page) == to, (key, focused(page))
    page.key("Escape")
    assert not shown(page, "#subjectMenu") and focused(page) == "subjectMenuBtn" and page.js(expanded) == "false"
    page.key("ArrowUp")
    assert focused(page) == "remove", "Up opens it at its last choice"
    page.key("Home")
    page.key("ArrowDown")
    page.key(" ")
    page.wait("$('#aboutDlg').open")
    assert not {" ", "r", "d", "Enter"} & set(page.js("heard")), "keys pressed in the header aren't the microphone's"
    page.key("Escape")
    page.wait("!$('#aboutDlg').open")
    assert focused(page) == "subjectMenuBtn", "a dialog gives the keyboard back to the button it came from"
    page.key("Enter")
    page.key("Tab")
    assert not shown(page, "#subjectMenu"), "Tab leaves the menu"
    page.click("#subjectMenuBtn")
    page.click("#topicsTitle")
    assert not shown(page, "#subjectMenu"), "and so does a click anywhere else"
    page.key(" ")
    assert " " in page.js("heard"), "after a click, Space is for talking again"
    print("ok  the subject menu works by mouse and by keyboard, and gives the keyboard back")


# ---------------------------------------------------------------------------
# Addresses
# ---------------------------------------------------------------------------

WHERE = "[state.view, location.hash, $('.tab[aria-current=page]')?.dataset.view]"


def check_addresses(page):
    fresh(page)
    for view in ("plan", "calendar", "materials"):
        page.click(f'.tab[data-view="{view}"]')
        assert page.js(WHERE) == [view, f"#{view}", view]
    assert page.js("document.querySelectorAll('[aria-current]').length") == 1
    for step, view in (("back", "calendar"), ("back", "plan"), ("forward", "calendar")):
        page.js(f"history.{step}()")
        page.wait(f"state.view === '{view}'")
        assert page.js(WHERE) == [view, f"#{view}", view] and shown(page, f"#view-{view}")
    reload(page)
    settled(page)
    assert page.js(WHERE) == ["calendar", "#calendar", "calendar"], "a reload stays where it was"
    reload(page, "")
    settled(page)
    assert page.js(WHERE) == ["plan", "#plan", "plan"], "with no address it opens on the plan"
    print("ok  each tab has an address: Back, Forward and a reload go where they should")


def check_rest_of_address(page):
    """#materials/<id>/p18: what follows the tab's name is handed to the tab, which sets it as it goes."""
    fresh(page, view="progress")
    page.js("window.told = []; opens.materials = (rest) => told.push(rest); showView('materials')")
    page.js("setAddress('materials', 'ab12/p18', { push: true }); setAddress('materials', 'ab12/p19')")
    assert page.js("location.hash") == "#materials/ab12/p19"
    page.click('.tab[data-view="progress"]')
    page.click('.tab[data-view="materials"]')
    assert page.js("[location.hash, told.length]") == ["#materials/ab12/p19", 0], "the tab is as it was left"
    for view, address in (("progress", "#progress"), ("materials", "#materials/ab12/p19"), ("materials", "#materials")):
        page.js("history.back()")
        page.wait(f"state.view === '{view}' && location.hash === '{address}'")
    assert page.js("told") == [""], page.js("told")
    page.js("history.forward()")
    page.wait("told.length === 2")
    assert page.js("told[1]") == "ab12/p19"
    page.click('.tab[data-view="materials"]')
    assert page.js("[location.hash, told[2]]") == ["#materials", ""], "the open tab pressed again goes back to its start"
    page.js("setAddress('materials', 'ab12/p19')")
    choose(page, CLUB)
    assert page.js("[location.hash, told[3]]") == ["#materials", ""], "a file of the last subject closes with it"
    settled(page)

    reload(page, "#materials/cd34/p2", hold="^GET subjects$")
    page.js("window.told = []; opens.materials = (rest) => told.push(rest)")  # (as the tab's own script does)
    page.js("net.letGo()")
    settled(page)
    assert page.js("[location.hash, ...told]") == ["#materials/cd34/p2", "cd34/p2"]
    page.js("delete opens.materials; setAddress('materials')")
    print("ok  what follows a tab's name in the address is handed to the tab, and dropped with its subject")


def check_missing_tab(page):
    """A subject with no plan has no Plan tab. The page moves on without leaving a step that Back would run into."""
    fresh(page, CLUB)
    steps = page.js("history.length")
    page.js("location.hash = '#plan'")
    page.wait("state.view === 'session'")
    assert page.js("[location.hash, history.length]") == ["#session", steps + 1], "one step: the one that was asked for"
    page.js("history.back()")
    page.wait("state.view === 'progress'")
    reload(page, "#plan")
    settled(page)
    assert page.js(WHERE) == ["session", "#session", "session"]
    print("ok  the address of a tab the subject doesn't have leads to Session")


def check_places(page):
    fresh(page, view="plan")
    page.wait("$('#main').scrollHeight > $('#main').clientHeight + 200")
    page.js("$('#main').scrollTop = 0")
    wheel(page, 150, 300, 400)
    page.wait("$('#main').scrollTop === 150")
    page.js("showView('progress')")
    assert page.js("$('#main').scrollTop") == 0, "how far down one tab is isn't how far down the next one is"
    page.js("showView('plan')")
    assert page.js("$('#main').scrollTop") == 150
    page.click('.tab[data-view="plan"]')
    assert page.js("$('#main').scrollTop") == 0
    print("ok  a tab is as far down as it was left; pressed again it goes back to its top")


# ---------------------------------------------------------------------------
# With a session open
# ---------------------------------------------------------------------------

def in_session(page, name=BASICS):
    fresh(page, name, view="session")
    if not page.js("sessionOpen()"):
        page.click("#startBtn")
    page.wait(f"sessionOpen() && {IDLE}")


def check_session_wins(page):
    in_session(page)
    reload(page, "")
    page.wait("sessionOpen()")
    settled(page)
    assert page.js("[state.view, location.hash]") == ["session", "#session"], "without an address the open session wins"
    reload(page, "#progress")
    page.wait("sessionOpen()")
    settled(page)
    assert page.js("[state.view, location.hash]") == ["progress", "#progress"], "a page only reloaded stays where it was"
    print("ok  an open session comes back: on show without an address, behind the tab in the address with one")


def check_talking_on(page):
    """What a session has cost is looked up while the tutor talks, and the conversation scrolls by itself all the while."""
    in_session(page)
    page.js("for (let i = 0; i < 40; i++) addBubble('tutor', 'And so it goes on.')")
    page.click("#costBtn")
    was = page.js("$('#transcript').scrollTop")
    page.js("addBubble('tutor', 'And on.'); new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")
    assert page.js("$('#transcript').scrollTop") > was and shown(page, "#costBox")
    page.key("Escape")
    assert not shown(page, "#costBox")
    print("ok  what has opened under a button stays open while the tutor talks on")


def check_muted(page):
    """Whatever is changed in Settings, a microphone that was switched off stays off."""
    in_session(page)
    if page.js("listen.on"):
        page.click("#micBtn")
    page.wait("!testMic.rec && !listen.running")
    page.click("#settingsBtn")
    page.wait("$('#settingsDlg').open")
    starts, was = page.js("testMic.starts"), page.js("({ ...settings })")
    for key, css, value in (("rate", "#rateInput", 1.1), ("silenceMs", "#silenceInput", 2500),
                            ("thinkMs", "#thinkInput", 9000), ("lang", "#langInput", "de-DE")):
        turn_to(page, css, value)
        was[key] = value
        assert page.js("kept('tutor.settings')") == was, f"{key} changes, and nothing else does"
    assert page.js("$('#langInput').selectedOptions[0].textContent") == "German (Germany)"
    turn_to(page, "#langInput", "en-US")
    for key, css in (("bargeIn", "#bargeInput"), ("cloudSpeech", "#cloudSpeechInput"), ("voiceTimings", "#timingsInput")):
        for value in (True, False):
            pick(page, css)
            assert page.js(f"kept('tutor.settings').{key}") is value
    pick(page, 'input[name="mode"][value="ptt"]')
    assert not shown(page, "#silenceInput"), "the pauses are for just talking"
    pick(page, 'input[name="mode"][value="handsfree"]')
    assert page.js("!listen.on && !testMic.rec && $('#micBtn').getAttribute('aria-pressed') === 'false'")
    assert page.js("testMic.starts") == starts
    print("ok  changing a setting changes that setting only, and never switches a muted mic back on")

    page.key("Escape")
    page.click("#micBtn")
    page.wait("listen.running")
    starts = page.js("testMic.starts")
    page.click("#settingsBtn")
    turn_to(page, "#rateInput", 1)
    turn_to(page, "#silenceInput", 1800)
    pick(page, "#bargeInput")
    pick(page, "#bargeInput")
    time.sleep(0.4)
    assert page.js("listen.running") and page.js("testMic.starts") == starts, "an open mic isn't interrupted for nothing"
    pick(page, 'input[name="mode"][value="ptt"]')
    page.wait("!testMic.rec")
    page.key("Escape")
    page.js("document.activeElement.blur()")
    space = {"key": " ", "code": "Space", "windowsVirtualKeyCode": 32}
    page.send("Input.dispatchKeyEvent", type="keyDown", text=" ", **space)
    page.wait("listen.pttHeld")
    page.js("openSettings()")
    page.send("Input.dispatchKeyEvent", type="keyUp", **space)
    page.wait("!listen.pttHeld")  # letting go closes the mic, whatever has opened over the page meanwhile
    pick(page, 'input[name="mode"][value="handsfree"]')
    page.wait("testMic.rec && listen.on")
    page.key("Escape")
    print("ok  an open mic stays open, and is open again after holding a key to talk has been tried")

    page.js("document.activeElement.blur()")
    page.key("m")
    page.wait("!listen.on")
    page.click("#settingsBtn")
    page.js("$('#settingsDlg details').open = true")
    pick(page, '[data-setting="mKey"]')
    page.key("Escape")
    page.js("document.activeElement.blur()")
    page.key("m")
    assert page.js("listen.on") is False
    page.js("settings.mKey = true; saveSettings()")
    page.key("m")
    page.wait("listen.on")
    print("ok  M switches the mic, unless that is turned off")


def check_waits_for_the_end(page):
    in_session(page)
    clear_notices(page)
    menu(page, "remove")
    assert not page.js("$('#deleteDlg').open") and notices(page) == [f"End the session first, then delete {BASICS}."]
    menu(page, "about")
    page.click("#copiesBox summary")
    page.wait("$('#copies').textContent.includes('End the session first')")
    page.key("Escape")
    clear_notices(page)
    menu(page, "add")
    page.type("#newSubjectName", "Tax for Beginners")
    page.key("Enter")
    page.wait("!$('#subjectDlg').open")
    assert notices(page) == ["Tax for Beginners is ready. Choose it once this session is over."]
    assert page.js("sessionOpen() && currentSubject().name") == BASICS and not shown(page, "#firstSteps")
    assert page.js("$('#subjectSelect').disabled && $('#subjectSelect').title") == "End the session to change subject"
    print("ok  during a session a new subject waits in the list, and nothing is swapped or deleted from under it")

    page.click("#endBtn")
    page.click("#endDlg button[value=end]")
    page.wait("state.ended")
    page.js(f"showUsage({USED}); tts.chars = 0")
    assert page.js("!!document.querySelector('#transcript .bubble')")
    fresh(page, LONG, view="session")
    assert page.js("state.sessionId === null && !state.boards.length && !document.querySelector('#transcript .bubble')")
    assert not shown(page, "#costBtn") and page.js("$('#stateLabel').textContent") == "Not in a session"
    print("ok  nothing of the last session is left on show under another subject")


def check_moved(page):
    """The session is being carried on on the phone. Whether it is over there, this window can't know: it has no End."""
    in_session(page)
    session = page.js("state.sessionId")
    page.js("movedAway()")
    menu(page, "remove")
    page.wait("$('#deleteDlg').open")
    page.click("#deleteBtn")
    page.wait("$('#deleteSaid').textContent")  # the server knows
    assert text(page, "#deleteSaid") == f"A session is open in {BASICS}. End it first, then delete the subject."
    forgive(page, "409")
    page.key("Escape")
    menu(page, "about")
    page.click("#copiesBox summary")
    page.wait("document.querySelectorAll('.copies li').length")
    page.key("Escape")
    menu(page, "add")
    page.type("#newSubjectName", "Tax, Second Year")
    page.key("Enter")
    page.wait("currentSubject().name === 'Tax, Second Year'")
    settled(page)
    assert notices(page) == [] and shown(page, "#firstSteps")
    page.js(f"api('/api/sessions/{session}/finish', {{ method: 'POST', json: {{ page: PAGE }} }}).then(() => 0)")
    print("ok  a window whose session has moved elsewhere doesn't ask for an end that isn't here to be pressed")


def check_left_for_a_night(page):
    """A session left open in the window: after six hours the server closes it. The window finds out as they come back to it."""
    from tutor import shared

    in_session(page)
    session = shared.sessions[page.js("state.sessionId")]
    back = "loadedAt -= 9 * 3600000; document.dispatchEvent(new Event('visibilitychange'))"
    page.js(back)
    settled(page)
    assert page.js("sessionOpen()"), "it is still open: nothing happens to it"
    session.last_active -= 9 * 3600
    page.js(back)
    page.wait("state.ended", 10)
    assert "left open for hours, so it is being closed" in text(page, "#transcript .recap")
    assert page.js("!listen.on && !$('#subjectSelect').disabled"), "nobody is listening any more"
    print("ok  a session that was left open for a night is over when they come back to the window, and not still listening")


# ---------------------------------------------------------------------------
# A subject's own dialog
# ---------------------------------------------------------------------------

def check_rename(page):
    fresh(page)
    patch = f"PATCH subjects/{subject_id(page, BASICS)}"
    menu(page, "rename")
    page.wait("$('#aboutDlg').open")
    assert page.js("[document.activeElement.id, getSelection().toString()]") == ["subjectName", BASICS], "ready to type over"
    fill(page, "#subjectName", "  ")
    page.key("Enter")
    assert text(page, "#nameProblem") == "It needs a name." and focused(page) == "subjectName"
    fill(page, "#subjectName", "the odyssey")
    assert text(page, "#nameProblem") == "", "typing again takes the complaint away"
    page.key("Enter")
    assert text(page, "#nameProblem") == "You already have a subject called the odyssey. Choose another name."
    assert not sent(page, patch)
    for name in ("Bookkeeping, First Year", BASICS):
        fill(page, "#subjectName", name)
        page.key("Enter")
        page.wait("!$('#aboutDlg').open")
        assert sent(page, patch).pop() == {"name": name}, "only the change is sent"
        assert page.js("$('#subjectSelect').selectedOptions[0].textContent") == name and notices(page) == ["Saved."]
        menu(page, "rename")
    assert len(sent(page, patch)) == 2
    print("ok  a subject can be renamed; no name, or another subject's, is refused beside the box")


def check_unsaved(page):
    """What is typed about a subject is kept for that subject until it is saved or discarded."""
    fresh(page)
    menu(page, "about")
    page.wait("$('#aboutDlg').open")
    assert focused(page) == "aboutTitle", "it opens at its title, not in a box (which would bring up a phone's keyboard)"
    fill(page, "#subjectDesc", "The exam is on 7 February.")
    close_about(page, lambda: page.click("#aboutClose"))
    assert "isn't saved yet" in notices(page)[0]
    choose(page, CLUB)
    menu(page, "about")
    assert page.js("$('#subjectDesc').value") == "A book at a time." and not shown(page, "#aboutUnsaved")
    assert not shown(page, "#purposeBox"), "a book club isn't for an exam"
    page.key("Escape")
    choose(page, BASICS)
    settled(page)
    reload(page)
    settled(page)
    menu(page, "about")
    assert page.js("$('#subjectDesc').value") == "The exam is on 7 February." and shown(page, "#aboutUnsaved")
    shot(page, "about-unsaved")
    page.js("$('#aboutDlg .dlg-body').scrollTop = 1e6")
    page.key("Escape")
    menu(page, "about")
    assert page.js("$('#aboutDlg .dlg-body').scrollTop") == 0, "it opens at its top, where that is said"
    page.click("#aboutDiscard")
    assert page.js("$('#subjectDesc').value") == "A made-up course for trying the app." and not shown(page, "#aboutUnsaved")
    clear_notices(page)
    close_about(page, lambda: page.key("Escape"))
    assert notices(page) == []
    menu(page, "about")
    assert not shown(page, "#aboutUnsaved"), "discarded for good"
    print("ok  what is typed about a subject stays with it, even over a reload, until it is saved or discarded")


def check_saving(page):
    from tutor import store

    fresh(page)
    sid = subject_id(page, BASICS)
    patch = f"PATCH subjects/{sid}"
    menu(page, "about")
    assert "Your plan runs up to" in text(page, "#purposeBox")
    fill(page, "#subjectDesc", "The exam is on 7 February.")
    pick(page, '#purposeBox input[value="exam"]')
    page.js(f"net.fail = '^{patch}'")
    page.click("#aboutSave")
    page.wait("$('#aboutSaid').textContent")
    assert text(page, "#aboutSaid") == "Can't reach the app. Check that it's still running, then try again."
    assert page.js("$('#aboutDlg').open")
    page.js(f"net.log = []; net.fail = ''; net.hold = '^{patch}'")
    page.click("#aboutSave")
    page.wait("net.held.length")
    page.js("$('#aboutSave').click(); $('#aboutForm').requestSubmit(); net.letGo()")
    page.wait("!$('#aboutDlg').open")
    assert sent(page, patch) == [{"description": "The exam is on 7 February.", "purpose": "exam"}], "once, and what changed"
    assert notices(page) == ["Saved. The tutor reads it at the start of the next session."]
    saved = store.get_subject(sid)
    assert (saved["purpose"], saved["description"], saved["name"]) == ("exam", "The exam is on 7 February.", BASICS)
    clear_notices(page)
    menu(page, "about")
    assert page.js("$('#purposeBox input[value=exam]').checked") and not shown(page, "#aboutUnsaved")
    close_about(page, lambda: page.key("Escape"))
    assert notices(page) == [], "nothing changed, nothing to say"
    print("ok  saving sends what changed, once; a failure keeps the dialog open and says why")


def check_copies(page):
    fresh(page)
    restored.clear()
    copies[:] = [c for c in copies if not c["time"]]
    yesterday = copies[1]["id"]
    page.js("net.fail = 'snapshots$'")
    menu(page, "about")
    page.click("#copiesBox summary")
    page.wait("$('#copies').textContent.includes(\"couldn't be listed\")")
    page.js("net.fail = ''")
    page.click("#copies button")
    page.wait("document.querySelectorAll('.copies li').length === 5")
    assert "12 of 40 topics demonstrated, 30 plan items done, 1 idea" in text(page, ".copies li")
    page.key("Escape")
    menu(page, "about")
    page.click("#copiesBox summary")
    page.wait("""(() => {
        const box = $('#aboutDlg .dlg-body').getBoundingClientRect(), row = $('.copies li')?.getBoundingClientRect();
        return row && row.top >= box.top && row.bottom <= box.bottom; })()""")  # what was asked for is in view
    shot(page, "copies")
    page.click("#copies > button")
    assert page.js("""document.querySelectorAll('.copies li').length === 8
        && document.activeElement.closest('li') === document.querySelectorAll('.copies li')[5]""")
    page.click(".copies li:nth-child(2) button")
    page.wait("!$('#aboutDlg').open && document.querySelector('.notice')")
    assert restored == [yesterday] and f"{BASICS} is back to how it was when" in notices(page)[0], (restored, notices(page))
    page.click(".notice button")
    page.wait("!document.querySelector('.notice')")
    assert restored == [yesterday, f"{TODAY}-140501"], "Undo goes back to the copy made just before, not to that day's first"
    menu(page, "about")
    page.click("#copiesBox summary")
    page.wait("document.querySelectorAll('.copies li').length === 5")
    heads = page.js("[...document.querySelectorAll('.copies b')].map((b) => b.textContent)")
    assert heads[0].endswith(":05 PM") and heads[2] == heads[0].rsplit(",", 1)[0], (heads, "one day's can be told apart")
    shot(page, "copies-with-time")
    newest = copies[0]["id"]
    page.click(".copies li button")
    page.wait("!$('#aboutDlg').open && document.querySelector('.notice')")
    assert restored[-1] == newest and "is back to how it was on" in notices(page)[0], (restored, notices(page))
    menu(page, "about")
    sid = page.js("state.subjectId")
    assert page.js("$('#exportLink').getAttribute('href')") == f"/api/subjects/{sid}/export"
    pick(page, "#exportOriginals")
    assert page.js("$('#exportLink').getAttribute('href')") == f"/api/subjects/{sid}/export?originals=1"
    fresh(page, CLUB)
    menu(page, "about")
    page.click("#copiesBox summary")
    page.wait("$('#copies').textContent.includes('the app keeps a copy of your ideas')")  # (it has none yet)
    print("ok  an earlier copy can be gone back to, and that undone; the whole subject can be downloaded")


# ---------------------------------------------------------------------------
# Making and deleting a subject
# ---------------------------------------------------------------------------

def check_new(page):
    fresh(page, view="session")
    page.js("showView('progress')")
    menu(page, "add")
    page.wait("$('#subjectDlg').open")
    assert focused(page) == "newSubjectName"
    page.key("Enter")
    assert page.js("$('#subjectDlg').open") and text(page, "#newNameProblem") == "It needs a name."
    page.type("#newSubjectName", "The Repair Shop Ledger")
    page.key("Escape")
    menu(page, "add")
    assert page.js("$('#newSubjectName').value") == "The Repair Shop Ledger", "closed by mistake, it keeps what was typed"
    pick(page, '#subjectForm input[value="book"]')
    assert "author" in page.js("$('#newSubjectDesc').placeholder")
    page.js("net.hold = '^POST subjects'; $('#newSubjectName').focus()")
    page.key("Enter")
    page.wait("net.held.length")
    page.key("Enter")
    page.js("net.letGo()")
    page.wait("!$('#subjectDlg').open")
    assert sent(page, "POST subjects") == [{"name": "The Repair Shop Ledger", "style": "", "purpose": "life",
                                           "description": 'Studying the book "The Repair Shop Ledger", chapter by chapter.'}]
    settled(page)
    assert page.js("[state.view, currentSubject().name]") == ["materials", "The Repair Shop Ledger"]
    print("ok  Enter makes the subject, once; a book says it is one")

    assert focused(page) == "firstStepsTitle"
    assert text(page, "#firstStepsTitle") == "The Repair Shop Ledger is ready. What next?"
    done = "[...document.querySelectorAll('#firstSteps li')].map((li) => li.classList.contains('done'))"
    assert page.js(done) == [False, False, False], "they were told that describing it can wait, and it has"
    for width in at_each(page):
        shot(page, f"first-steps-{width}")
    page.click("#stepTell button")
    page.wait("$('#aboutDlg').open")
    page.type("#subjectDesc", " A chapter a week.")
    page.click("#aboutSave")
    page.wait("!$('#aboutDlg').open")
    assert page.js(done) == [True, False, False]
    page.js("history.back()")
    page.wait("state.view === 'session'")  # it was the page that went to Materials: that isn't a step of its own
    assert not shown(page, "#firstSteps"), "not above a session"
    page.js("showView('progress')")
    page.click("#firstStepsClose")
    assert not shown(page, "#firstSteps") and focused(page) == "main"
    page.js("showView('plan')")
    said = text(page, "#planEmpty")
    assert "chapters" in said and "exam" not in said and "videos" not in said, f"a book has neither: {said}"
    for kind, style, purpose in (("course", "", "exam"), ("club", "discussion", "")):
        page.js("net.log = []")
        menu(page, "add")
        page.type("#newSubjectName", f"A {kind}")
        pick(page, f'#subjectForm input[value="{kind}"]')
        page.js("$('#newSubjectName').focus()")
        page.key("Enter")
        page.wait("!$('#subjectDlg').open")
        assert sent(page, "POST subjects") == [{"name": f"A {kind}", "description": "", "style": style, "purpose": purpose}]
        settled(page)
    assert page.js("isDiscussion()") and text(page, '.tab[data-view="progress"]') == "Ideas"
    steps = text(page, "#firstSteps")
    page.click("#stepTell button")
    page.wait("$('#aboutDlg').open")
    for said in (steps, text(page, "#descHint")):
        assert "what you like to talk about" in said and "exam" not in said and "answer" not in said, said  # (nothing is marked)
    page.key("Escape")
    assert "Start a conversation" in steps, "as the button under Ideas has it"
    page.js("showView('session'); $('#howItWorks').open = true")  # (folded, once there has been a session)
    how = text(page, "#howItWorks")
    assert "answer out loud" in how and "in your own words" in how and "handing you answers" not in how and "What you get wrong" not in how, how
    in_session(page, "A club")  # begun with the Session tab's own button, not with the one in the steps
    page.js("showView('materials')")
    assert not shown(page, "#firstSteps"), "a session has begun: there is nothing left to be told"
    page.js("showView('session')")
    page.wait("Date.now() - state.endShownAt > 1000")  # (End doesn't take a second tap on Start for one of its own)
    page.click("#endBtn")
    page.click("#endDlg button[value=end]")
    page.wait("state.ended")
    print("ok  what to do next is on show for a new subject until a session begins, and each kind is made as what it is")


def check_import(page):
    choose_copy = """(() => { const t = new DataTransfer(); t.items.add(new File(["PK"], "copy.zip"));
        $('#importInput').files = t.files; $('#importInput').dispatchEvent(new Event("change", { bubbles: true })); })()"""
    fresh(page)
    menu(page, "add")
    page.js(choose_copy)
    page.wait("!$('#importClash').classList.contains('hidden')")
    assert f"{BASICS} is here already, last used on Sun, Dec 20." in text(page, "#importClash")
    assert page.js("document.activeElement.textContent") == "Keep both"
    shot(page, "import-clash")
    page.js("net.fail = 'mode=both'")
    page.key("Enter")
    page.wait("$('#subjectDlg .notice')")
    assert focused(page) == "importBtn", "the pressed button is gone: the keyboard goes back to the one before it"
    page.js("net.fail = ''")
    page.js(choose_copy)
    page.wait("!$('#importClash').classList.contains('hidden')")
    page.key("Enter")
    page.wait("!$('#subjectDlg').open")
    settled(page)
    assert page.js("currentSubject().name") == f"{BASICS} (copy)"
    menu(page, "add")
    assert not shown(page, "#importClash") and text(page, "#importBtn") == "Bring in a copy"
    page.js(choose_copy)
    page.wait("!$('#importClash').classList.contains('hidden')")
    page.click("#importClash button:last-child")
    page.wait("!$('#subjectDlg').open && document.querySelector('.notice')")
    settled(page)
    assert page.js("currentSubject().name") == BASICS, page.js("currentSubject().name")
    assert "in the folder replaced/bookkeeping-basics" in notices(page)[-1], notices(page)
    clear_notices(page)
    menu(page, "add")
    page.js(choose_copy.replace("copy.zip", "big.zip"))
    page.wait("$('#subjectDlg .notice')")
    assert "without the original files" in notices(page)[0], notices(page)
    forgive(page, "import?mode=ask")
    print("ok  a copy can be brought in, beside a subject of the same name or in its place")


def check_delete(page):
    from tutor import store

    sid = store.create_subject("Stock Taking", "To be deleted.")["id"]
    reload(page)
    settled(page)
    fresh(page, "Stock Taking")
    menu(page, "remove")
    assert text(page, "#deleteTitle") == "Delete Stock Taking?" and "study plan, session history" in text(page, "#deleteDlg")
    assert page.js("document.activeElement.value") == "cancel", "the keyboard is on Keep it"
    shot(page, "delete")
    page.js("net.fail = '^DELETE'")
    page.click("#deleteBtn")
    page.wait("$('#deleteSaid').textContent")
    assert text(page, "#deleteSaid").startswith("Can't reach the app.") and page.js("state.subjectId") == sid
    page.js("net.fail = ''")
    page.click("#deleteBtn")
    page.wait("!$('#deleteDlg').open")
    settled(page)
    assert page.js(f"state.subjectId !== '{sid}' && !state.subjects.some((s) => s.id === '{sid}')")
    assert notices(page)[0].startswith("Stock Taking was deleted. To undo that") and shown(page, ".notice.sticky")
    print("ok  deleting a subject says what goes with it, says when it fails, and says where the copy is")


# ---------------------------------------------------------------------------
# Slow, failing and gone
# ---------------------------------------------------------------------------

def check_switching(page):
    """However quickly subjects are changed, nothing is shown or saved under another one's name."""
    fresh(page)
    basics, workshop = subject_id(page, BASICS), subject_id(page, LONG)
    page.wait("$('#sections .part')")
    page.js("$('#courseText').value = 'Half a syllabus'")
    page.js(f"net.hold = '^GET subjects/{basics}$'")
    choose(page, CLUB)
    assert page.js("$('#courseText').value") == "", "text pasted for one subject isn't read as another's"
    choose(page, BASICS)
    page.wait("net.held.length")
    assert not page.js("$('#sections .part')") and text(page, "#standIn") == f"Opening {BASICS}…"
    page.js("net.hold = ''")
    choose(page, LONG)
    settled(page)
    page.js("net.letGo()")
    time.sleep(0.3)
    assert page.js("[state.detail.subject.id, state.subjectId, $('#subjectSelect').value]") == [workshop] * 3
    assert "No topics yet" in text(page, "#topics")
    menu(page, "about")
    assert page.js("$('#subjectDesc').value") == "Another made-up course."
    print("ok  subjects changed quickly never show, or save, one under the name of another")


def check_cant_open(page):
    fresh(page, LONG)
    basics = subject_id(page, BASICS)
    page.js(f"net.fail = '^GET subjects/{basics}$'")
    choose(page, BASICS)
    page.wait("$('#standIn button')")
    why = "Can't reach the app. Check that it's still running, then try again."
    assert text(page, "#standIn p") == f"{BASICS} couldn't be opened. {why}"
    assert not shown(page, "#view-progress") and page.js("$('#subjectSelect').value") == basics
    for width in at_each(page):
        shot(page, f"cant-open-{width}")
    page.js("net.log = []")
    page.click("#standIn button")
    page.wait(f"net.sent('GET subjects/{basics}').length && !$('#standIn button').disabled")
    page.js("net.fail = ''; $('#standIn button').focus()")
    page.key("Enter")
    page.wait("$('#sections .part') && document.activeElement.id === 'main'")  # the keyboard is in what it asked for
    assert not shown(page, "#standIn")
    print("ok  a subject that can't be opened says so, and Try again opens it")

    page.js(f"net.fail = '^GET subjects/{basics}$'; refreshDetail(new Event('click'))")  # (as the work of a button)
    page.wait("document.querySelector('.notice.error')")
    assert "couldn't be refreshed" in notices(page)[0] and page.js("!!$('#sections .part')")
    page.js("net.fail = ''")
    page.click(".notice button")
    page.wait("!document.querySelector('.notice')")
    print("ok  a refresh that fails keeps what is on show, says so, and can be tried again")


def check_gone(page):
    """Deleted on another device, while it is still on the list here."""
    from tutor import store

    sid = store.create_subject("Payroll", "To be deleted elsewhere.")["id"]
    reload(page)
    settled(page)
    fresh(page)
    store.delete_subject(sid)
    choose(page, "Payroll")
    page.wait("!state.subjects.some((s) => s.name === 'Payroll')")
    settled(page)
    assert notices(page) == ["Payroll isn't here any more. It was deleted somewhere else."]
    forgive(page, sid)

    sid = store.create_subject("Payroll", "To be deleted elsewhere, a moment before it is here.")["id"]
    reload(page)
    settled(page)
    fresh(page, "Payroll")
    menu(page, "remove")
    page.wait("!net.out")  # (not from under a request that is being answered)
    store.delete_subject(sid)
    page.js("refreshDetail()")
    page.wait("currentSubject().name !== 'Payroll'")
    others = store.list_subjects()
    page.click("#deleteBtn")
    page.wait("$('#deleteSaid').textContent")
    assert store.list_subjects() == others, "the dialog named Payroll: what is on show behind it by now stays"
    forgive(page, sid)
    print("ok  a subject deleted on another device is taken off the list, and no other is deleted in its place")


def check_damaged(page):
    """A file that can't be read, after a crash or a change by hand."""
    from tutor import store

    s = store.create_subject("Payroll", "Its files are about to break.")
    folder = store.subject_dir(s["id"])
    progress = folder / "progress.json"
    reload(page)
    settled(page)
    fresh(page)
    store.save_progress(s["id"], store.load_progress(s["id"]))
    whole = progress.read_bytes()
    progress.write_text("{", encoding="utf-8")
    menu(page, "about")  # (another subject's copies are looked at first)
    page.click("#copiesBox summary")
    page.wait("document.querySelectorAll('.copies li').length")
    page.key("Escape")
    choose(page, "Payroll")
    page.wait("$('#standIn button')")
    assert "progress.json" in text(page, "#standIn p"), text(page, "#standIn p")
    shot(page, "damaged")
    page.click("#standIn button:last-child")
    page.wait(f"$('#aboutDlg').open && net.sent('GET subjects/{s['id']}/snapshots').length && !net.out")
    page.wait("document.querySelectorAll('.copies li').length")
    assert page.js("document.activeElement.parentElement.id") == "copiesBox"
    progress.write_bytes(whole)  # (as going back to a copy would)
    page.click(".copies li button")
    page.wait("!$('#aboutDlg').open && $('#topics').checkVisibility()")
    assert not shown(page, "#standIn")
    for path, offered in ((folder / "plan.json", "Go back to an earlier copy"),
                          (store.DATA_DIR / "learner.json", "Try again")):  # (the notes for all subjects: in the copies of none)
        path.write_text("{", encoding="utf-8")
        choose(page, "Payroll")
        page.wait("$('#standIn button')")
        assert path.name in text(page, "#standIn p") and text(page, "#standIn button:last-child") == offered, path.name
        path.unlink()
        page.click("#standIn button")
        page.wait("$('#topics').checkVisibility()")
    print("ok  a subject with a damaged file says which, and offers its earlier copies if they can help")

    damaged[:] = [{"id": s["id"], "file": "subject.json", "message": "Payroll can't be shown: its subject.json is damaged."}]
    (folder / "subject.json").write_text("{", encoding="utf-8")
    for seen in (True, True, False):  # (False: in a browser that doesn't know that there was one)
        if not seen:
            page.js("localStorage.removeItem('tutor.subjects')")
        reload(page)
        settled(page)
        page.wait("document.querySelector('.notice.error')", 10)
        assert notices(page) == [damaged[0]["message"]] and page.js("currentSubject().name") != "Payroll", notices(page)
    damaged.clear()
    for asks in (1, 0):  # it is mended or gone: that is found out once, and then it isn't asked about again
        reload(page)
        settled(page)
        page.wait("!net.out")
        assert notices(page) == [] and len(sent(page, "GET damaged")) == asks, sent(page, "GET damaged")
    forgive(page, s["id"])
    print("ok  a subject that has dropped off the list, because it can't be read, is said to")


def check_starting(page):
    fresh(page)
    reload(page, "", hold="^GET subjects$")
    page.wait("net.held.length")
    assert text(page, "#standIn") == "Getting your subjects…" and not shown(page, ".view")
    for width in at_each(page):
        shot(page, f"starting-{width}")
    page.click('.tab[data-view="progress"]')
    page.js("net.letGo()")
    settled(page)
    assert page.js("state.view") == "progress" and shown(page, "#view-progress"), "a tab picked meanwhile is where it stays"

    reload(page, "", fail="^GET subjects$")
    page.wait("$('#standIn button')")
    assert text(page, "#standIn p").startswith("Your subjects couldn't be loaded. Can't reach the app.")
    shot(page, "no-list")
    page.js("net.fail = ''")
    page.click("#standIn button")
    settled(page)
    assert page.js("state.view") == "plan" and shown(page, "#planMain")
    print("ok  a slow start says so, a failed one can be tried again, and a tab picked meanwhile is kept")


def check_offline(page):
    from tutor import store

    fresh(page, view="plan")
    again = "net.sent(`GET subjects/${state.subjectId}/plan`).length && net.sent(`GET subjects/${state.subjectId}`).length"
    page.js("net.log = []; window.dispatchEvent(new Event('offline'))")
    assert notices(page) == ["You're offline. The tutor can't answer until you're back online. Everything else still works."]
    assert shown(page, ".notice.sticky") and not page.js("net.log.length")
    page.js("window.dispatchEvent(new Event('online'))")
    assert notices(page) == ["Back online."]
    page.wait(again)
    settled(page)
    page.js("net.log = []; document.dispatchEvent(new Event('visibilitychange'))")
    assert not page.js("net.log.length"), "not for every glance at another window"
    phone = store.create_subject("Made on the phone")["id"]
    page.js("loadedAt -= 2 * 3600000; document.dispatchEvent(new Event('visibilitychange'))")
    page.wait(again)
    page.wait("$('#subjectSelect').textContent.includes('Made on the phone')", 10)
    assert page.js("currentSubject().name") == BASICS and shown(page, "#planMain"), "and nothing else has changed"
    store.delete_subject(phone)
    page.js("loadedAt -= 2 * 3600000; document.dispatchEvent(new Event('visibilitychange'))")
    page.wait("!$('#subjectSelect').textContent.includes('Made on the phone')")
    print("ok  going offline and coming back are said; then, and after some hours away, what is on show is asked for again")


def check_sign_in(page):
    """On the hosted app the sign-in runs out now and then. (A window that no click asked for is blocked.)"""
    fresh(page)
    page.js("window.realOpen = open; window.open = () => null; net.expired = true; refreshDetail(); 0")
    page.wait("$('#banner').textContent.startsWith('Your sign-in needs renewing.')")
    page.click("#banner button:last-child")
    page.js("window.asked = false; refreshDetail().then(() => { window.asked = true; }); 0")
    page.wait("$('#banner').textContent.startsWith('Your sign-in needs renewing.')", 10)
    page.js("net.expired = false; window.open = realOpen; 0")
    page.wait("asked")
    assert not shown(page, "#banner") and notices(page) == [], notices(page)
    print("ok  a sign-in that has run out is asked for by whatever needs it, and that then goes on by itself")


def check_notices(page):
    fresh(page)
    page.js("Promise.reject(Object.assign(new Error('The plan is locked.'), { status: 409 })); 0")
    page.wait("document.querySelector('.notice.error')")
    assert notices(page) == ["The plan is locked."]
    forgive(page, "The plan is locked.")
    page.js("notify('One'); notify('Two', { sticky: true }); notify('Two', { sticky: true }); notify('Three')")
    assert notices(page) == ["Two", "Three"], "two at most, none twice, and the one that was to stay is still there"
    clear_notices(page)
    page.js("$('#settingsBtn').focus(); notify('Look here', { sticky: true }); $('.notice button').focus()")
    page.key("Enter")
    assert notices(page) == [] and focused(page) == "settingsBtn", "closed, it gives the keyboard back"
    page.size(1280, 720)
    page.click("#settingsBtn")
    page.js("notify('While a dialog is open', { sticky: true })")
    page.click(".notice button")
    late = "Bookkeeping Basics couldn't be refreshed. Can't reach the app."
    page.js(f"notify({json.dumps(late)}, {{ sticky: true }})")
    page.click("#settingsDlg button.primary")
    page.wait("!$('#settingsDlg').open")  # it isn't in the way of the dialog's own buttons
    page.wait("$('#notices').parentElement.tagName === 'BODY'")
    assert notices(page) == [late]
    page.size(1280, 800)
    page.js("banner('No key.', 'error', ['Check again', () => banner('')])")
    assert text(page, "#banner") == "No key. Check again"
    shot(page, "banner")
    page.click("#banner button")
    assert not shown(page, "#banner")
    page.size(390, 844)
    page.js("notify('Set to Demonstrated.', { sticky: true })")
    page.click("#subjectMenuBtn")
    on_top = """[...document.querySelectorAll(%r)].every((e) => { const r = e.getBoundingClientRect();
        return e.contains(document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)); })"""
    assert page.js(on_top % "#subjectMenu button"), "on a phone a menu opens over the message that is there already"
    page.js("notify('It couldn\\'t be saved.', { sticky: true })")
    assert page.js(on_top % ".notice:last-child"), "and one that comes later lies over the menu"
    page.key("Escape")
    clear_notices(page)
    page.size(1280, 800)
    print("ok  failures nobody dealt with are said; a notice can be read, closed and reached inside a dialog too")

    for status, body, said in (
        (409, '{"detail": {"message": "It is here already.", "exists": {}}}', "It is here already."),
        (422, '{"detail": [{"loc": ["body", "exam_date"], "msg": "Field required"}]}', "Exam date: field required"),
        (413, "<html>", "That's too big to send in one go: the hosted app takes at most 32 MB at a time."),
        (500, "Internal Server Error", "Something went wrong in the app (error 500). Try again in a moment."),
    ):
        words = page.js(f"refusal(new Response({json.dumps(body)}, {{ status: {status} }})).then((err) => err.message)")
        assert words == said, (status, words)
    print("ok  a refusal is put in words, whatever the server or what stands before it has sent")


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

def check_settings(page):
    fresh(page)
    page.size(1280, 720)
    page.js("$('#settingsBtn').focus()")
    page.key("Enter")
    page.wait("$('#settingsDlg').open && $('.sums')")
    done = page.js("$('#settingsDlg button.primary').getBoundingClientRect().bottom")
    assert 0 < done < 720 and page.js("$('#settingsDlg .dlg-body').scrollHeight > $('#settingsDlg .dlg-body').clientHeight")
    turn_to(page, "#silenceInput", 1000)
    assert text(page, '[data-words="silenceMs"]') == "1 second"
    assert page.js("$('#silenceInput').getAttribute('aria-valuetext')") == "1 second"
    turn_to(page, "#rateInput", 0.9)
    assert text(page, '[data-words="rate"]') == "0.9×, slower than normal"
    page.js("keep('tutor.settings', { ...settings, lang: 'de-DE' })")  # as another window does it
    turn_to(page, "#rateInput", 1)
    assert text(page, '[data-words="rate"]') == "normal"
    assert page.js("[kept('tutor.settings').rate, kept('tutor.settings').lang]") == [1, "de-DE"], "what was changed there stays"
    page.js("saveSettings('lang')")
    print("ok  Settings keeps Done in sight, and says in words what its sliders are set to")

    size = "getComputedStyle(document.documentElement).getPropertyValue('--t-read')"
    for name, pixels in (("large", "20px"), ("normal", "17px"), ("larger", "24px")):
        pick(page, f'input[name="reading"][value="{name}"]')
        assert page.js(size) == pixels, (name, page.js(size))
    reload(page)
    assert page.js(size) == "24px", "it is still so next time"
    settled(page)
    page.click("#settingsBtn")
    pick(page, 'input[name="reading"][value="normal"]')
    page.wait("$('.sums').textContent.includes('$')")  # (until they are in, there is a "…" for each)
    print("ok  the text that is read at length has three sizes")

    assert text(page, ".sums") == "Today $0.42 This month $12.31 Last month $30.20", text(page, ".sums")
    assert "This month: Sessions $11.00, Reading scanned pages $1.31." in text(page, "#spendingBox")
    page.key("Escape")

    def amount(typed, done="Enter"):
        """Settings are opened, and this is typed for a month and left with Enter or with a press on Done."""
        page.click("#settingsBtn")
        page.wait("!$('#monthLimit').disabled")
        was = page.js("$('#monthLimit').value")
        fill(page, "#monthLimit", typed)
        if done == "Enter":
            page.key("Enter")
        else:
            page.click("#settingsDlg button.primary")
        return was

    assert amount("$25") == "" and not page.js("$('#settingsDlg').open"), "none is set until they set one"
    assert amount(" 1,250.50 ", "Done") == "25" and not page.js("$('#settingsDlg').open")
    assert amount("a lot", "Done") == "1250.5", "it is as it was kept, not as it was typed"
    assert page.js("$('#settingsDlg').open") and focused(page) == "monthLimit", "a wrong one isn't lost without a word"
    assert text(page, "#monthLimitProblem") == "An amount in dollars, like 30."
    fill(page, "#monthLimit", "-3")
    page.key("Enter")
    assert page.js("$('#settingsDlg').open")
    shot(page, "month-limit-wrong")
    fill(page, "#monthLimit", "25 euros")
    for kind in ("mousePressed", "mouseReleased"):  # a press beside the dialog closes it, whatever it holds
        page.send("Input.dispatchMouseEvent", type=kind, x=20, y=400, button="left", clickCount=1)
    page.wait("!$('#settingsDlg').open && $('.notice')")
    assert notices(page) == ["The amount for a month wasn't saved. It has to be in dollars, like 30."], notices(page)
    clear_notices(page)
    page.click("#settingsBtn")
    page.wait("!$('#monthLimit').disabled")
    assert page.js("$('#monthLimit').value") == "1250.5" and text(page, "#monthLimitProblem") == ""
    page.js("net.fail = 'PUT costs'")
    fill(page, "#monthLimit", "12")
    page.key("Enter")
    page.wait("!$('#settingsDlg').open && $('.notice')")
    assert notices(page)[-1].startswith("The amount for a month wasn't saved."), notices(page)
    page.click("#settingsBtn")
    page.wait("!$('#monthLimit').disabled && $('#monthLimit').value === '1250.5'")
    page.js("net.fail = ''")
    page.js("[...document.querySelectorAll('.notice button')].find((b) => b.textContent === 'Try again').click()")
    page.wait("!$('.notice') && $('#monthLimit').value === '12'")
    page.key("Escape")
    assert amount("") == "12", "and with an empty box nothing is said any more"
    page.wait("net.sent('PUT costs/limit').length === 5")
    assert [body["dollars"] for body in sent(page, "PUT costs/limit")] == [25, 1250.5, 12, 12, None]
    forgive(page, "Failed to fetch", "costs/limit")
    page.click("#settingsBtn")
    page.wait("!$('#monthLimit').disabled")
    page.js("$('#monthLimit').scrollIntoView({ block: 'center' })")
    for width in at_each(page, (390, 1280)):
        shot(page, f"month-limit-{width}")
    page.key("Escape")
    # Until four in the morning on the first of a month, it is still the last day of the month before (store.study_date).
    costs.update(today=0, unpriced=["claude-new-model"],
                 months=[{**m, "month": month} for m, month in zip(costs["months"], ("2001-12", "2001-11"))])
    page.click("#settingsBtn")
    page.wait("$('#spendingBox').textContent.includes('this app has no price for claude-new-model.')")
    assert text(page, ".sums") == "Today $0 This month $12.31 Last month $30.20", text(page, ".sums")
    page.key("Escape")
    costs.update(today=0.42, unpriced=[])
    page.js("net.fail = 'costs'")
    page.click("#settingsBtn")
    page.wait("$('#spendingBox').textContent.includes(\"can't be added up just now\")")
    assert "The Claude Console shows what was billed." in text(page, "#spendingBox")
    assert page.js("$('#monthLimit').disabled"), "what isn't known can't be changed"
    page.size(1280, 800)
    print("ok  Settings says what this month and the last have cost, and says so when it can't be known")


# ---------------------------------------------------------------------------
# For everybody
# ---------------------------------------------------------------------------

NAMELESS = """[...document.querySelectorAll(":is(header, #welcome, #firstSteps, dialog:not(#endDlg)) "
      + ":is(button, input, select, textarea, a, summary)")]
    .filter((e) => e.getAttribute("aria-hidden") !== "true" && !(e.getAttribute("aria-label")
      || document.getElementById(e.getAttribute("aria-labelledby"))?.textContent.trim()
      || e.labels?.[0]?.textContent.trim() || (e.matches("button, a, summary") && e.textContent.trim())))
    .map((e) => e.outerHTML.slice(0, 120))"""


def check_names_and_order(page):
    fresh(page)
    assert page.js(NAMELESS) == [], page.js(NAMELESS)
    assert page.js("""[...document.querySelectorAll('dialog:not(#endDlg)')]
        .filter((d) => !document.getElementById(d.getAttribute('aria-labelledby'))).map((d) => d.id)""") == []
    assert page.js("document.querySelectorAll('h1').length") == 1
    reload(page, "#progress")
    settled(page)
    page.key("Tab")
    assert focused(page) == "skipLink" and page.js("$('#skipLink').getBoundingClientRect().top") >= 0
    shot(page, "skip-link")
    page.key("Enter")
    assert focused(page) == "main" and page.js("location.hash") == "#progress"
    page.key("Tab")
    assert page.js("!!document.activeElement.closest('main')")
    page.js("$('#skipLink').focus()")
    order = []
    for _ in range(8):
        page.key("Tab")
        order.append(focused(page))
    assert order == ["subjectSelect", "subjectMenuBtn", *TABS, "settingsBtn"], order
    # Space is the key to talk as well, so it has to be left to a button that the keyboard has reached.
    for make, css, done in (
        ("notify('Deleted.', { sticky: true, undo: () => { window.pressed = 1; } })", ".notice button", "pressed === 1"),
        ("banner('Broken.', 'error', ['Check again', () => { window.pressed = 2; }])", "#banner button", "pressed === 2"),
        ("banner(''); firstSteps = state.subjectId; showFirstSteps()", "#firstStepsClose", "!firstSteps"),
    ):
        page.js(f"window.pressed = 0; {make}")
        page.key("Tab")
        page.js(f"$('{css}').focus()")
        page.key(" ")
        page.wait(done)
    menu(page, "remove")
    page.key(" ")
    page.wait("!$('#deleteDlg').open")
    page.js("openSettings(); $('#settingsDlg summary').focus()")
    page.key(" ")
    page.wait("$('#settingsDlg details').open")
    print("ok  everything has a name; the keyboard goes past the header or through it in order, and Space works in dialogs")


def check_enlarged(page):
    """A page enlarged twice, and four times: it scrolls as a whole, header and all, and nothing is cut off."""
    fresh(page)
    for width, height in ((640, 360), (320, 256)):
        page.size(width, height)
        for view in ("session", "plan", "progress"):
            page.js(f"showView('{view}'); document.body.scrollTop = 0")
            wheel(page, 5000)
            page.wait("$('.topbar').getBoundingClientRect().bottom <= 1")  # the header scrolls away
            assert page.js("$('#main').clientHeight") >= height, (width, view, "and the tab gets the whole window")
            assert view == "session" or page.js(TOO_WIDE) == [], (width, view, page.js(TOO_WIDE))
        page.js("document.body.scrollTop = 0")
        shot(page, f"enlarged-{width}")
        page.js("$('#spendingBox').replaceChildren()")
        page.click("#settingsBtn")
        page.wait("$('.sums')")  # (it moves Done down as it arrives)
        wheel(page, 100, width // 2, height // 2)
        page.wait("$('#settingsDlg .dlg').scrollTop > 50")
        page.click("#settingsDlg button.primary")
        page.wait("!$('#settingsDlg').open")
        for work in ("openSettings()", "openAbout()", "openNewSubject()", "askDelete()"):
            page.js(work)
            assert not page.js("(({ scrollHeight, clientHeight }) => scrollHeight > clientHeight)($('dialog[open]'))"), \
                (width, work, "it scrolls as well as what is in it")
            page.js("$('dialog[open]').close()")
    page.size(1280, 800)
    print("ok  enlarged to 200% and 400% the page scrolls as a whole, and a dialog's buttons can be reached")


def check_still(page):
    fresh(page, view="session")
    page.send("Emulation.setEmulatedMedia", features=[{"name": "prefers-reduced-motion", "value": "reduce"}])
    page.js("$('#micBtn').classList.add('live')")
    assert float(page.js("getComputedStyle($('#micBtn')).animationDuration").rstrip("s")) < 0.001
    page.js("$('#micBtn').classList.remove('live')")
    page.send("Emulation.setEmulatedMedia", features=[])
    print("ok  with less motion asked for, nothing moves")


SMALL = """[...document.querySelectorAll(":is(header, dialog[open]) "
      + ":is(button, select, a, summary, .pick, .sizes label, input:not([type=checkbox], [type=radio]))")]
    .filter((e) => e.checkVisibility() && e.getAttribute("aria-hidden") !== "true" && !e.closest(".popup.hidden"))
    .map((e) => [e.id || e.className || e.textContent.trim(), Math.round(e.getBoundingClientRect().height)])
    .filter(([, height]) => height < 40)"""


def check_touch(page):
    fresh(page)
    page.size(390, 844, touch=True)
    page.send("Emulation.setTouchEmulationEnabled", enabled=True)
    page.wait("matchMedia('(pointer: coarse)').matches")
    page.js(f"showUsage({USED}); renderSessionChip('Listening', 760, 'listening')")
    assert page.js(SMALL) == [], page.js(SMALL)
    shot(page, "phone")
    page.click("#settingsBtn")
    page.js("$('#settingsDlg details').open = true")
    assert page.js(SMALL) == [], page.js(SMALL)
    shot(page, "phone-settings")
    page.js("$('#settingsDlg').close()")
    for what, name in (("about", "aboutDlg"), ("add", "subjectDlg"), ("remove", "deleteDlg")):
        menu(page, what)
        page.wait(f"$('#{name}').open")
        assert page.js(SMALL) == [] and page.js(TOO_WIDE) == [], (name, page.js(SMALL), page.js(TOO_WIDE))
        assert page.js(f"""(() => {{ const r = $('#{name}').getBoundingClientRect();
            return r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight; }})()"""), name
        shot(page, f"phone-{what}")
        page.js(f"$('#{name}').close()")
    page.js(f"""currentSubject().name = {json.dumps(LONG.replace(' ', '_'))}; firstSteps = state.subjectId; showPlace(); askDelete()""")
    assert page.js(TOO_WIDE) == [], ("a name without a place to break it", page.js(TOO_WIDE))
    page.js(f"$('#deleteDlg').close(); currentSubject().name = {json.dumps(BASICS)}; firstSteps = null; showPlace()")
    page.js("""showView('session'); state.openSession = { subject_id: state.subjectId, session_id: "", started: 0, clock: { elapsed_s: 0 },
        about: "Dubliners_with_an_introduction_and_the_editors_notes_scanned.pdf, page 12", last_line: "" }; renderStart()""")
    assert shown(page, "#openCard") and page.js(TOO_WIDE) == [], ("a session about a file with a long name", page.js(TOO_WIDE))
    page.js("state.openSession = null; showView('progress')")
    page.js("notify('Saved.', { sticky: true })")
    gap = page.js("$('.notice').getBoundingClientRect().top - $('.topbar').getBoundingClientRect().bottom")
    assert 0 <= gap < 16, "a notice is under the header, clear of the mic"
    shot(page, "phone-notice")
    page.js("showUsage(null); renderSessionChip('')")
    page.send("Emulation.setTouchEmulationEnabled", enabled=False)
    page.size(1280, 800)
    print("ok  on a phone every target is at least 40px, the dialogs fit, and notices keep clear of the mic")


def check_no_subjects(page):
    """Last: it deletes them all."""
    from tutor import store

    fresh(page)
    page.wait("!net.out")
    for s in store.list_subjects():
        store.delete_subject(s["id"])
    reload(page, "#progress")
    page.wait("subjectList.loaded")
    for width in at_each(page):
        assert shown(page, "#welcome") and shown(page, "#newSubjectName"), width
        assert not shown(page, ".tabs") and not shown(page, "#view-progress"), width
        assert page.js("""(() => { let box = $('#newSubjectName'); const left = box.getBoundingClientRect().left;
            do box = box.parentElement; while (getComputedStyle(box).overflowX === 'visible');
            return left - box.getBoundingClientRect().left; })()""") >= 4, "room for the ring of the field in focus"
        shot(page, f"no-subjects-{width}")
    assert page.js("$('#subjectSelect').disabled && $('#subjectSelect').selectedOptions[0].textContent") == "No subjects yet"
    assert not shown(page, "#newSubjectCancel"), "there is nothing to go back to"
    page.click("#subjectMenuBtn")
    assert page.js("[...document.querySelectorAll('#subjectMenu button')].map((b) => b.disabled)") == [False, True, True, True]
    page.key("Enter")
    assert focused(page) == "newSubjectName"
    page.type("#newSubjectName", BASICS)
    page.js("$('#createSubjectBtn').focus()")
    page.key(" ")
    page.wait("state.subjects.length === 1 && state.view === 'materials'")
    settled(page)
    assert not shown(page, "#welcome") and all(shown(page, css) for css in (".tabs", "#view-materials", "#firstSteps"))
    assert page.js("$('#subjectForm').parentElement.id") == "subjectDlg", "the form is back in its dialog"
    print("ok  with no subjects the page asks what you are studying, and carries on from there")


CHECKS = [check_header, check_chip, check_cost, check_menu,
          check_addresses, check_rest_of_address, check_missing_tab, check_places,
          check_session_wins, check_talking_on, check_muted, check_waits_for_the_end, check_moved,
          check_left_for_a_night,
          check_rename, check_unsaved, check_saving, check_copies, check_new, check_import, check_delete,
          check_switching, check_cant_open, check_gone, check_damaged, check_starting, check_offline, check_sign_in,
          check_notices,
          check_settings, check_names_and_order, check_enlarged, check_still, check_touch, check_no_subjects]

if __name__ == "__main__":
    t0 = time.time()
    with opened() as page:
        for check in CHECKS:
            check(page)
    print(f"All good, in {time.time() - t0:.0f} seconds.")
