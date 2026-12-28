"""Check a session from its start to its end, in a real (headless) browser: the page before it, what it is started with, a
reply that is cut off or reloaded, summing up, the end, and looking back at it. (How the app is run for it: page_app.py. The
session in another window or on another device: moving_page_test.py.) Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\session_page_test.py [folder for screenshots]
"""

import json
import re
import time

from page_app import IDLE, URL, bubbles, open_page, say, shot

STAGE = "$('#view-session').dataset.stage"
READY = f"{IDLE} && !!testMic.rec"


def prepare(sid):
    """Something to begin with: a long day with its first items done, so that something with the tutor is next, a topic to
    check again, and where they left off."""
    from tutor import memory, plan, store

    def left():
        return [e for e in plan.summary(plan.current(sid))["today"]["entries"] if not e["done"]]

    plan.set_days(sid, plan.study_date().isoformat(), None, 480)
    while not any(e["where"] == "tutor" for e in left()):
        plan.complete(sid, left()[0]["task"])
    store.set_topic(sid, "A1-M1 Debits and credits", "Normal balances", "Practised with support", "Knew which side assets are on.")
    store.save_left_off(sid, "Which side of an account does a liability grow on, and why?")
    memory.add_review(sid, "misconception", "Is a debit always an increase?", belief="A debit means more.", topic="Normal balances",
                      in_days=0)
    store.create_subject("Tide Tables", "")
    store.set_topic(store.create_subject("Payroll Basics", "")["id"], "P1 Paying people", "Withholding tax", "Not started")


def scripts():
    """What the stand-in for Claude does with these words, besides its own."""
    import fake_claude as fake

    summary = {"say": "You have it. Goodbye for today.", "summary": "Debits and credits.", "next_start": "Start with accruals",
               "modules": ["A1-M1"], "takeaway": "Every sale has two sides."}
    back = {"say": "", "module": "A1-M1 Debits and credits", "topic": "Normal balances", "status": "In progress",
            "evidence": "Couldn't say which side a liability grows on.", "learner_words": "it has gone again", "independent": False}
    fake.script.update({
        "it has gone again": lambda said, n: ([fake.THINKING, fake.tool("record_progress", back, f"toolu_{n}")], "tool_use", 0),
        "wants to finish and has a minute": lambda said, n: ([fake.THINKING, fake.text("What would you keep from today?")], "end_turn", 0),
        "I would keep": lambda said, n: ([fake.THINKING, fake.tool("save_session_summary", summary, f"toolu_{n}")], "tool_use", 0),
        "count to ten": lambda said, n: ([fake.THINKING, fake.text("One. Two. Three. Four. Five. Six. Seven. Eight. Nine. Ten.", chunk=6)],
                                         "end_turn", 0.12),
    })


def check_start(page):
    page.click('.tab[data-view="session"]')
    page.wait(f"{STAGE} === 'before' && ['On today\\'s plan', 'Where you left off'].every((x) => $('#startNext').textContent.includes(x))")
    text = page.js("$('#startPage').textContent")
    assert "Where you left off: Which side of an account does a liability grow on, and why?" in text, text
    assert "Is a debit always an increase" not in text and "A debit means more" not in text, "what is written for the tutor stays there"
    chips = page.js("[...document.querySelectorAll('.start-chip')].map((b) => [...b.children].map((x) => x.textContent))")
    assert ["Check again", "Normal balances"] in chips and any(kind == "Plan" for kind, _ in chips), chips
    assert page.js("$('#howItWorks').open"), "the first time it says how it works"
    assert page.js("$('#focusInput').placeholder") == "Quiz me on Normal balances", "an example out of this subject"
    assert not page.js("$('.session-grid').offsetParent || $('.session-bar').offsetParent")
    shot(page, "before")
    page.size(390, 844, True)
    time.sleep(0.2)
    assert page.js("document.documentElement.scrollWidth <= innerWidth")
    shot(page, "before-390")
    page.size(1280, 800)
    # Pressed twice, it starts one session. A press on End as it takes that button's place doesn't end what has just begun.
    before = page.js("api('/api/sessions/open').then((r) => r.length)")
    asked = page.js(f"""(async () => {{
        const b = [...document.querySelectorAll('.start-chip')].find((x) => x.textContent.includes('Normal balances'));
        b.focus(); b.click(); b.click();
        while ({STAGE} !== 'during') await new Promise((r) => setTimeout(r, 5));
        $('#endBtn').click();
        return $('#endDlg').open; }})()""")
    assert asked is False
    page.wait(READY)
    assert page.js("document.activeElement.id") == "main", "the button they pressed is gone: the keyboard isn't left on nothing"
    assert page.js("$('#sessionAbout').textContent") == "Check first whether this has stuck: Normal balances"
    assert bubbles(page, "tutor") == ["Hello. What do you remember from last time?"], bubbles(page, "tutor")
    say(page, "assets on the left")
    page.wait(READY)
    assert page.js("api('/api/sessions/open').then((r) => r.length)") == before + 1
    print("ok  the start page says what comes next, and a choice on it starts the session with that")


def check_next_thing(page):
    """Something else is chosen while a session is on (from the Plan tab): it is what they do next."""
    task = page.js("state.plan.today.entries.find((e) => e.where === 'tutor' && !e.done)")
    page.js(f"showView('plan'); startSession({json.dumps(task['task'])})")
    page.wait(f"state.view === 'session' && state.turn.kind === 'message' && {READY}")
    assert bubbles(page, "learner")[-1] == f"Let's do this next: {task['title']}", bubbles(page, "learner")[-1]
    page.js("showView('plan'); askTutor('Why is unearned revenue a liability?')")
    page.wait(f"state.view === 'session' && state.turn.text.startsWith('Why is unearned') && {READY}")
    print("ok  what is started from another tab during a session goes into it")


def check_keys_named(page):
    """The keys that the voice bar names do what it says, also while the cursor is in a field."""
    hint = "$('#stateHint').textContent"
    page.js("document.activeElement.blur(); listen.on = false; updateVoiceUI()")
    page.wait(f"{hint} === 'M turns it on'")
    page.click("#textInput")
    page.wait(f"{hint} === 'The button turns it on'")
    page.js("testVoice.seconds = 3")
    say(page, "count to ten")
    page.wait(f"isAloud() && {hint} === 'Space cuts in'")  # (in the empty box it does)
    page.type("#textInput", "wait")
    page.wait(f"{hint} === 'Escape cuts in'")
    page.key("Escape")
    page.wait("!isAloud() && !state.busy")
    page.js("testVoice.seconds = 0.2; audioCache.clear(); $('#textInput').value = ''; $('#textInput').blur()")
    page.key("m")
    page.wait(READY)
    print("ok  the keys named beside the mic are the ones that work where the cursor is")


def check_lost_connection(page):
    said, replies = len(bubbles(page, "learner")), len(bubbles(page, "tutor"))
    page.js("testNet.cutAfter = 3; testVoice.asked = []")
    say(page, "count to ten")
    page.wait("$('.doing .what')?.textContent === 'Reconnecting…'")
    shot(page, "reconnecting")
    page.wait("!state.busy", 20)
    page.wait(READY)
    whole = "One. Two. Three. Four. Five. Six. Seven. Eight. Nine. Ten."
    assert bubbles(page, "tutor")[replies:] == [whole], bubbles(page, "tutor")[replies:]
    assert " ".join(page.js("testVoice.asked")) == whole, "said once, all of it"
    # The server can't be reached for a good while: it says so, out loud too, and asks again when told to.
    page.js("LOST_S.fill(0.05); testNet.down = '/turn$'")
    say(page, "are you there")
    page.wait("$('.bubble.error .retry') && !state.busy")
    page.wait(IDLE)
    assert "connection to the tutor was lost" in bubbles(page, "error")[-1]
    shot(page, "lost")
    page.js("testNet.down = ''")
    page.click(".bubble.error .retry")
    page.wait(f"!$('.bubble.error') && {READY}")
    assert bubbles(page, "learner")[said:] == ["count to ten", "are you there"]
    assert bubbles(page, "tutor")[-1] == "You said: are you there. Tell me more."
    # While it tries again it says so, and Space ends the waiting.
    page.js("LOST_S.fill(20); testNet.down = '/turn$'")
    say(page, "and now")
    page.wait("voiceSays(voiceNow())[0] === 'Reconnecting…' && document.title.includes('Reconnecting')")
    page.js("document.activeElement.blur()")
    page.key(" ")
    page.wait("$('.bubble.error .retry') && !state.busy", 5)
    page.js("LOST_S.fill(0.05); testNet.down = ''")
    page.click(".bubble.error .retry")
    page.wait(f"!$('.bubble.error') && state.turn.text === 'and now' && {READY}")
    page.errors.clear()
    print("ok  a reply that breaks off goes on where it was; one that can't be fetched can be asked for again, or given up")


def check_reload_in_reply(page):
    say(page, "count to ten")
    page.wait("state.turn.reply.includes('Two')")
    before = bubbles(page, "learner")
    page.type("#textInput", "Half an answer,\nnot sent yet")
    page.goto(URL)
    page.wait(f"state.sessionId && {STAGE} === 'during' && state.busy")
    page.wait("!state.busy", 20)
    assert bubbles(page, "learner") == before, bubbles(page, "learner")
    assert bubbles(page, "tutor")[-1].endswith("Eight. Nine. Ten.") and bubbles(page, "tutor")[-1].startswith("One. Two.")
    assert page.js("testVoice.asked.length") == 0 and page.js("!listen.on && voiceNow() === 'muted'"), "a page that was only opened is quiet"
    page.key("m")
    page.wait(READY)
    # What was typed and not sent is there again, and forgotten once it is sent.
    assert page.js("$('#textInput').value") == "Half an answer,\nnot sent yet"
    page.js("sendTyped()")
    page.wait(f"state.turn.text.startsWith('Half an answer') && {READY}")
    assert page.js("$('#textInput').value + (sessionStorage.getItem('tutor.typed') || '')") == ""
    print("ok  reloaded in the middle of a reply, the page has all of it, and what was typed but not sent")


def check_wrap(page):
    from tutor import shared

    shared.sessions[page.js("state.sessionId")].running_since -= 42 * 60  # they were away, without Pause
    say(page, "it has gone again")
    page.wait(f"state.turn.text === 'it has gone again' && {READY}")
    page.click("#endBtn")
    page.wait("$('#endDlg').open")
    shot(page, "end-asked")
    page.click('#endDlg button[value="wrap"]')
    page.wait(f"state.turn.kind === 'wrap' && {READY}")
    assert bubbles(page, "tutor")[-1] == "What would you keep from today?"
    say(page, "I would keep that every sale has two sides")
    page.wait("state.paused && $('.talk-card') && $('.talk-card').textContent.includes('all saved')")
    assert bubbles(page, "tutor")[-1] == "You have it. Goodbye for today."
    shot(page, "wrapped")
    page.js("[...document.querySelectorAll('.talk-card button')].find((b) => b.textContent === 'Finish').click()")
    page.wait(f"state.ended && {STAGE} === 'after' && $('.recap')")
    recap = page.js("$('.recap').innerText")
    assert "Next time" in recap and "Start with accruals" in recap, recap
    assert "Went back" in recap and "Normal balances: In progress" in recap and "Moved on" not in recap, recap
    assert "Not counted\n42m in which nobody said anything" in recap and "Session ended after" not in recap, recap
    assert not page.js("$('.text-form').offsetParent || $('.voice-bar').offsetParent || $('.session-bar').offsetParent")
    shot(page, "recap")
    page.size(390, 844, True)
    time.sleep(0.2)
    shot(page, "recap-390")
    page.size(1280, 800)
    print("ok  summed up with the tutor, then finished, with what came of it on show")


def check_end_fails(page):
    session = page.js("state.sessionId")
    page.js("[...document.querySelectorAll('.recap button')].find((b) => b.textContent === 'New session').click()")
    page.wait(f"{STAGE} === 'before' && !$('.bubble') && $('#startBtn').offsetParent")
    next_time = page.js("$('#startNext').textContent")
    assert "Start with accruals" in next_time and "You said you would keep: “Every sale has two sides.”" in next_time, next_time
    shot(page, "before-again")
    page.size(390, 844, True)
    time.sleep(0.2)
    shot(page, "before-again-390")
    page.size(1280, 800)
    assert not page.js("$('#howItWorks').open")
    page.js("$('#startOther').open = true")
    page.type("#focusInput", "leases")
    page.key("Enter")
    page.wait(f"{STAGE} === 'during' && {READY}")
    assert page.js("$('#sessionAbout').textContent") == "leases"
    say(page, "right")
    page.wait(f"!$('#tallyChip').classList.contains('hidden') && {READY}")
    import fake_claude

    real = fake_claude.plan
    fake_claude.plan = lambda messages, n: ("overload", None, 0) if messages[-1]["role"] == "system" else real(messages, n)
    time.sleep(1.1)  # (End does nothing in its first second)
    page.click("#endBtn")
    page.click('#endDlg button[value="end"]')
    page.wait("$('.bubble.error') && !state.busy", 60)
    shot(page, "end-failed")
    page.js("[...document.querySelectorAll('.bubble.error button')].find((b) => b.textContent === 'Finish without a summary').click()")
    page.wait(f"{STAGE} === 'after' && $('.recap')")
    assert "1 of 1" in page.js("$('.recap').innerText"), page.js("$('.recap').innerText")
    fake_claude.plan = real
    print("ok  when the tutor can't be reached the session can be finished without its summary")
    return session


def check_look_back(page, session):
    page.js(f"lookBack({json.dumps(session)})")
    page.wait(f"{STAGE} === 'back' && document.querySelectorAll('.bubble').length > 10")
    assert "count to ten" in bubbles(page, "learner") and "are you there" in bubbles(page, "learner")
    assert not page.js("$('.text-form').offsetParent || $('.voice-bar').offsetParent") and page.js("$('#backTitle').textContent")
    shot(page, "look-back")
    page.click("#backClose")
    page.wait("state.view === 'progress' && state.sessionId === null")
    print("ok  an earlier session can be read again")


def check_unticked(page):
    """A session begun from an item of the plan and stopped before that is done: the card at its end says so."""
    task = page.js("state.plan.today.entries.find((e) => e.where === 'tutor' && !e.done)")
    page.js(f"startSession({json.dumps(task['task'])})")
    page.wait(f"{STAGE} === 'during' && {READY}")
    say(page, "right")
    page.wait(READY)
    time.sleep(1.1)  # (End does nothing in its first second)
    page.click("#endBtn")
    page.click('#endDlg button[value="end"]')
    page.wait(f"{STAGE} === 'after' && $('.recap')")
    recap = page.js("$('.recap').innerText")
    assert "Not ticked off yet" in recap and task["title"] in recap, recap
    page.js("[...document.querySelectorAll('.recap button')].find((b) => b.textContent === 'Tick it off').click()")
    page.wait("state.view === 'plan'")
    print("ok  an item of the plan that isn't done yet is named at the end")


def check_files_sent(page):
    """What was sent in a session and isn't in the materials is out of the next one's reach. So it is offered at the end, and
    under Past sessions, also while the next one is on: that is where its tutor says it is."""
    def named(box):
        return page.js(f"[...document.querySelectorAll('{box} .file-chip')].map((a) => a.textContent).join('; ')")
    page.js("clearSession(); showView('session')")
    page.click("#startBtn")
    page.wait(f"{STAGE} === 'during' && {READY}")
    page.js("""addAttachments([
        new File(["Northwind Repairs leases its van."], "Notes on leases, from the evening class.txt", { type: "text/plain" }),
        new File(["Account,Debit"], "ledger.csv", { type: "text/csv" })])""")
    page.wait("attach.items.length === 2 && attach.items.every((i) => i.status === 'ready')")
    say(page, "here are my notes")
    page.wait(f"state.turn.text === 'here are my notes' && {READY}")
    time.sleep(1.1)  # (End does nothing in its first second)
    page.click("#endBtn")
    page.click('#endDlg button[value="end"]')
    page.wait(f"{STAGE} === 'after' && $('.recap')")
    assert named(".recap") == "Notes on leases, from the evening class.txt; ledger.csv", page.js("$('.recap').innerText")
    shot(page, "files-sent")
    page.size(390, 844, True)
    page.send("Emulation.setTouchEmulationEnabled", enabled=True)
    page.wait("matchMedia('(pointer: coarse)').matches")
    assert page.js("document.documentElement.scrollWidth <= innerWidth")
    assert page.js("$('.recap .file-sent button').getBoundingClientRect().height") >= 40, "room for a finger"
    shot(page, "files-sent-390")
    page.send("Emulation.setTouchEmulationEnabled", enabled=False)
    page.size(1280, 800)
    page.js("$('.recap .file-sent button').focus()")
    page.key("Enter")
    page.wait("$('.recap .file-sent').textContent.endsWith('In the materials')")
    page.wait("state.detail.materials.some((m) => m.name.startsWith('Notes on leases'))")
    page.key("Tab")
    page.key("Tab")
    assert page.js("document.activeElement.getAttribute('aria-label')") == "Keep ledger.csv in the materials", "the keyboard goes on from there"
    page.js("clearSession()")
    page.click("#startBtn")
    page.wait(f"{STAGE} === 'during' && {READY}")
    page.click('.tab[data-view="progress"]')
    page.wait("document.querySelectorAll('#past .file-chip').length === 1")
    assert named("#past") == "ledger.csv", "the other one is in the materials by now"
    page.js("$('#pastTitle').scrollIntoView()")
    shot(page, "files-past")
    page.click("#past .file-sent button")
    page.wait("$('#past .file-sent').textContent.endsWith('In the materials')")
    page.wait("state.detail.materials.some((m) => m.name === 'ledger.csv')")
    page.js("showView('session'); showView('progress')")
    page.wait("!$('#past .file-chip')")
    # One of a conversation that has been deleted in another window since this one listed it.
    page.js("$('#past').append(keepButton({ id: 'f1', name: 'Rent.txt' }, '20260105-100000-abcd')); $('#past').lastChild.click()")
    page.wait("[...document.querySelectorAll('#notices .notice')].some((n) => n.textContent.includes(`Rent.txt isn't here any more.`))")
    page.errors.clear()
    page.failed.clear()
    page.js("$('#past').lastChild.remove(); showView('session'); sessionClosed('Over.'); clearSession()")
    print("ok  files sent and not kept are offered at the end of the session, and under Past sessions in the next one")


# A browser that can be told which words to expect.
CAN_EXPECT = """Object.defineProperty(SR.prototype, "phrases", { value: [], writable: true, configurable: true });
    window.SpeechRecognitionPhrase = class { constructor(phrase, boost) { Object.assign(this, { phrase, boost }); } };"""


def check_terms(page):
    """Whether the mic should expect the subject's words is asked once in a browser that can do it, under all that starts a
    session, and not on the first visit."""
    asked, words = "!!$('#askTerms').offsetParent", "$('#askTerms').innerText.replace(/\\s+/g, ' ').trim()"
    where = """It's in Settings, as "Expect this subject's words"."""

    def visit(name):
        page.js(f"setSubject(state.subjects.find((s) => s.name === {json.dumps(name)}).id); showView('session')")
        page.wait(f"state.detail?.subject.name === {json.dumps(name)} && planAsked && $('#startBtn').offsetParent")

    def anew(name="Payroll Basics"):
        """As in a browser where nobody has been asked yet."""
        page.js("keep('tutor.told.terms', null); settings.terms = false; saveSettings('terms')")
        page.goto(URL)
        page.wait("state.detail && $('#subjectSelect').value")
        page.js(CAN_EXPECT)
        visit(name)

    visit("Payroll Basics")
    assert not page.js(asked), "this browser can't do it"
    page.js(CAN_EXPECT + "keep('tutor.told.how', null)")
    visit("Payroll Basics")
    assert page.js("$('#howItWorks').open") and not page.js(asked), "the first visit has enough to take in"
    page.js("keep('tutor.told.how', true)")
    visit("Tide Tables")
    assert not page.js(asked), "a subject without topics and materials has no words to expect yet"
    assert page.js("asksAboutTerms({ ...state.detail, materials: [{ name: 'tides.pdf' }] })"), "with a file it has"
    visit("Payroll Basics")
    assert page.js(words) == "Should the mic expect this subject's words? Names and terms are then heard right more often. Yes No"
    assert page.js("$('#askTerms').getBoundingClientRect().top > $('#startOther').getBoundingClientRect().bottom")
    shot(page, "terms")
    page.size(390, 844, True)
    page.send("Emulation.setTouchEmulationEnabled", enabled=True)
    page.wait("matchMedia('(pointer: coarse)').matches && innerWidth === 390")
    assert page.js("""document.documentElement.scrollWidth <= innerWidth
        && [...document.querySelectorAll('#askTerms button')].every((b) => b.offsetHeight >= 40 && b.offsetWidth >= 40)""")
    shot(page, "terms-390")
    page.send("Emulation.setTouchEmulationEnabled", enabled=False)
    page.size(1280, 800)

    # No: that is all, here and in every other subject, today and after a reload.
    page.click('#askTerms button[value="no"]')
    page.wait(f"{words} === {json.dumps('It stays off. ' + where)}")
    assert page.js("document.activeElement.id") == "askTermsText", "the button they pressed has gone, the keyboard hasn't"
    page.js("loadPlan().then(() => { startPage.drawn = ''; renderStart(); })")
    page.wait("startPage.drawn")
    assert page.js(asked) and not page.js("settings.terms"), "what came of it stays there to be read"
    visit("Bookkeeping Basics")
    assert not page.js(asked)
    page.goto(URL)
    page.wait("state.detail && $('#subjectSelect').value")
    page.js(CAN_EXPECT)
    visit("Payroll Basics")
    assert not page.js(asked), "No is no"

    # Yes, with a language pack to be had first.
    anew()
    page.js("SR.available = async () => 'downloadable'; SR.install = () => new Promise((done) => { window.packIsIn = done; })")
    page.js("$('#askTerms button').focus()")
    page.key("Enter")
    page.wait(f"{words} === 'Getting the language pack…'")
    page.js("startPage.drawn = ''; renderStart()")
    assert page.js(asked) and page.js("document.activeElement.id") == "askTermsText"
    page.js("packIsIn(true)")
    page.wait(f"{words}.includes({json.dumps(where)})")
    said = page.js(words)
    assert said.startswith("On. Among others: Payroll Basics, ") and said.endswith(where), said
    shot(page, "terms-on")
    assert page.js("kept('tutor.settings').terms")
    page.js("SR.available = async () => 'available'")
    page.click("#startBtn")
    page.wait(f"{STAGE} === 'during' && {READY}")
    given = page.js("testMic.rec.processLocally && testMic.rec.phrases.map((p) => p.phrase.toLowerCase())")
    assert "withholding" in " ".join(given), given
    page.js("sessionClosed('Over.'); clearSession()")
    assert not page.js(asked)

    # Yes, where it doesn't work out: that is said, and where it can be tried again.
    anew()
    page.js("SR.available = async () => 'unavailable'")
    page.click('#askTerms button[value="yes"]')
    page.wait(f"{words}.startsWith(\"This couldn't be turned on: this device can't recognise \")")
    page.wait(f"{words}.endsWith({json.dumps(where)})")
    shot(page, "terms-failed")
    assert not page.js("kept('tutor.settings').terms") and page.js("kept('tutor.told.terms')")

    # Who uses the switch in Settings has answered.
    anew()
    assert page.js(asked)
    page.click("#settingsBtn")
    page.click("#termsInput")
    page.wait("$('#termsHint').textContent.startsWith('On. Among others: ')")
    page.click("#termsInput")
    page.wait("!settings.terms && !$('#termsHint').textContent")
    page.key("Escape")
    assert not page.js(asked)

    # Nor is it offered where the browser, at the first words, has turned out not to take any.
    anew()
    page.js("settings.terms = true; saveSettings('terms')")
    page.click("#startBtn")
    page.wait(f"{STAGE} === 'during' && {READY}")
    page.js("testMic.rec.onerror({ error: 'phrases-not-supported' }); testMic.rec.end()")
    page.wait("[...document.querySelectorAll('.notice')].some((n) => n.textContent.includes('so that is off again'))")
    page.wait(READY)
    page.js("sessionClosed('Over.'); clearSession()")
    assert not page.js("settings.terms") and not page.js(asked)
    print("ok  the start page asks once whether the mic should expect the subject's words, and says what came of it")


def check_month(page):
    """A month that has cost more than they wanted to be told of: said once, under the card at a session's end."""
    from tutor import cost

    said = r"This month has cost about \$12\.\d\d so far, more than the \$10\.00 you set in Settings\."
    end = "clearSession(); state.sessionId = 'made-up'; sessionOver({ minutes: 12 });"  # of one that is only made believe
    known = "monthOver().then(() => new Promise((done) => setTimeout(done, 100)))"

    def under_the_card():
        page.js(end)
        page.js(known)
        return page.js("$('.recap .row + p')?.textContent || ''")

    def set_to(typed):
        page.click("#settingsBtn")
        page.wait("!$('#monthLimit').disabled")
        page.js("$('#monthLimit').focus(); $('#monthLimit').select()")
        page.send("Input.insertText", text=typed)
        page.key("Enter")
        page.wait(f"!$('#settingsDlg').open && api('/api/costs').then((c) => c.limit === {typed})")

    cost.record("scan", page.js("state.subjectId"), "scan.pdf", {"cost": 12})
    assert under_the_card() == "", "they haven't asked to be told"
    set_to("100")
    assert under_the_card() == "", "it hasn't come to that"
    set_to("10")
    page.js(f"testNet.hold = 'api/costs'; {end} clearSession(); testNet.hold = ''")
    page.js(known)
    assert page.js("kept('tutor.told.month')") is None, "on a card that had gone by then nobody has read it"
    page.js("showView('session')")
    page.click("#startBtn")
    page.wait(f"{STAGE} === 'during' && {READY}")
    page.js("for (let i = 0; i < 30; i++) addBubble('tutor', 'And another line.')")
    page.click("#costBtn")
    page.wait("$('#costOver').textContent")
    assert re.fullmatch(said, page.js("$('#costOver').textContent")), "during a session it stands where the cost does"
    shot(page, "month-over")
    page.key("Escape")
    time.sleep(1.1)  # (End does nothing in its first second)
    page.click("#endBtn")
    page.click('#endDlg button[value="end"]')
    page.wait("$('.recap .row + p')")
    assert re.fullmatch(said, page.js("$('.recap .row + p').textContent"))
    top, below = page.js("""(({ scrollHeight, scrollTop, clientHeight }) =>
        [scrollTop, scrollHeight - scrollTop - clientHeight])($('#transcript'))""")
    assert top > 100 and below <= 1, "at the end of a long talk it is in view"
    shot(page, "recap-month")
    page.size(390, 844, True)
    time.sleep(0.2)
    shot(page, "recap-month-390")
    page.size(1280, 800)
    assert under_the_card() == "", "once is enough"
    page.js("clearSession()")
    print("ok  a month that has cost more than they wanted to be told of is named at a session's end, once")


def check_open_elsewhere(page):
    """A session is open in another subject, on a phone perhaps: the start page of this one says so, and leads there."""
    page.js("""(async () => {
        const there = state.subjects.find((s) => s.name === "Tide Tables").id;
        const s = await api("/api/sessions", { method: "POST", json: { subject_id: there, focus: "", page: "phone" } });
        await fetch(`/api/sessions/${s.session_id}/turn`, { method: "POST", headers: { "Content-Type": "application/json", "X-Requested-With": "x" },
          body: JSON.stringify({ kind: "message", text: "Is it high water yet?", id: "p1", page: "phone" }) }).then((r) => r.text());
        clearSession(); startPage.looked = ""; showView("session"); renderStart(); })()""")
    page.wait("$('#startNext').textContent.includes('A session is open in Tide Tables.')")
    assert page.js("$('#startBtn').offsetParent && $('#openCard').classList.contains('hidden')"), "here one can be started"
    shot(page, "open-elsewhere")
    page.js("[...document.querySelectorAll('#startNext button')].find((b) => b.textContent === 'Carry on there').click()")
    page.wait(f"{STAGE} === 'during' && currentSubject().name === 'Tide Tables' && $('#subjectSelect').value === state.subjectId")
    assert bubbles(page, "learner") == ["Is it high water yet?"], bubbles(page, "learner")
    page.wait("state.detail && !state.busy")
    print("ok  a session that is open in another subject is offered too")


def check_slow_start(page):
    """The session before is still open: its notes are saved first, which can take a while. The page says what it waits for."""
    waits = lambda: page.js("[...document.querySelectorAll('.start-wait')].filter((p) => p.offsetParent).map((p) => p.textContent)")
    page.js("clearSession(); startPage.looked = ''; renderStart()")
    page.wait("$('#openCard').offsetParent")
    page.js("testNet.hold = '/api/sessions$'")
    page.click("#openFresh")
    page.wait("startPage.starting")
    assert waits() == [""], "a usual start says nothing"
    page.wait("$('#openCard .start-wait').textContent", 6)
    assert waits() == ["Saving the notes of your last session first. That can take up to a minute."], waits()
    shot(page, "slow-start-open")
    page.size(390, 844, True)
    time.sleep(0.2)
    shot(page, "slow-start-open-390")
    page.size(1280, 800)
    page.js("testNet.hold = ''")
    page.wait(f"{STAGE} === 'during' && {READY}")
    # Left open for hours it isn't offered any more, but its notes are still to be saved. They start the next one from another tab,
    # with the end of the last still on show in this one.
    page.js("leaveSession(recapCard({})); showView('plan')")
    page.wait("Object.keys(state.detail?.progress.open || {}).length")
    page.js("testNet.hold = '/api/sessions(/open)?$'; void startSession(null, 'high water')")
    page.wait("$('#startNow .start-wait').textContent", 6)
    assert len(waits()) == 1 and page.js("$('#startBtn').textContent") == "Starting…", waits()
    shot(page, "slow-start")
    page.size(390, 844, True)
    time.sleep(0.2)
    shot(page, "slow-start-390")
    page.size(1280, 800)
    # That it couldn't be started, or that another reason holds it up, isn't taken for that.
    page.js("testNet.down = '/api/sessions$'; testNet.hold = ''")
    page.wait("!startPage.starting && $('.notice.error')")
    assert waits() == [""] and page.js("$('#startBtn').textContent") == "Start a session", waits()
    page.js("testNet.down = ''; testNet.hold = '/api/sessions$'; state.detail.progress.open = {}; $('.notice.error').remove()")
    page.click("#startBtn")
    time.sleep(3.3)
    assert waits() == [""] and page.js("startPage.starting"), waits()
    page.js("testNet.hold = ''")
    page.wait("!startPage.starting")
    page.errors.clear()
    print("ok  a start that waits for the last session's notes says so")


if __name__ == "__main__":
    with open_page(prepare) as page:
        scripts()
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)
        page.js("settings.silenceMs = 400")
        for check in (check_start, check_next_thing, check_keys_named, check_lost_connection, check_reload_in_reply, check_wrap):
            check(page)
        check_look_back(page, check_end_fails(page))
        check_unticked(page)
        check_files_sent(page)
        check_terms(page)
        check_month(page)
        check_open_elsewhere(page)
        check_slow_start(page)
    print("All session checks passed.")
