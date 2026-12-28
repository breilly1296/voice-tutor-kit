"""Check that a session is in one place at a time, in a real (headless) browser: carried on in another window, on another device,
and brought back; and Pause, which stops all of it. (How the app is run for it: page_app.py.) Skipped, saying so, where there
is no Chrome or Edge.

    .venv\\Scripts\\python tests\\moving_page_test.py [folder for screenshots]
"""

import time

from browser import Page
from page_app import IDLE, STAND_INS, URL, bubbles, open_page, say, shot

STAGE = "$('#view-session').dataset.stage"
READY = f"{IDLE} && !!testMic.rec"


def scripts():
    import fake_claude as fake

    fake.script["count to ten"] = lambda said, n: (
        [fake.THINKING, fake.text("One. Two. Three. Four. Five. Six. Seven. Eight. Nine. Ten.", chunk=6)], "end_turn", 0.12)
    asks = {"say": "Which one?", "title": "Prepaid rent", "content": "Prepaid rent is\n\n```choices\nA. an asset\nB. a liability\n```"}
    fake.script["a question, please"] = lambda said, n: ([fake.THINKING, fake.tool("show_on_board", asks, f"toolu_{n}")], "tool_use", 0)
    fake.script["seconds of silence"] = lambda said, n: ([fake.THINKING, fake.tool("keep_listening", {}, f"toolu_{n}")], "tool_use", 0)


def gone_wrong(page, *statuses):
    """The page was refused something, as it should have been: those are the only requests that failed."""
    assert [f.split()[0] for f in page.failed] == [str(s) for s in statuses], page.failed
    page.failed.clear()
    page.errors.clear()  # (the browser notes each of them too)


def check_other_window(page):
    """Another window of this browser has the session: here, a voice on the same channel."""
    page.js("nothingForIt(); window.otherWindow = new BroadcastChannel('tutor-session'); otherWindow.postMessage({ took: state.sessionId })")
    page.wait(f"{STAGE} === 'moved' && !testMic.rec && !clockRunning()")
    assert page.js("!$('.pause-card')"), "what there is to decide is decided where the session is now"
    shot(page, "moved")
    assert not page.js("$('#subjectSelect').disabled"), "another subject can be looked at meanwhile"
    page.js("$('#notices').replaceChildren(); startSession(null, 'leases')")
    page.wait("$('#notices').textContent.includes('in another window or on another device')")
    assert page.js("localStorage.getItem('tutor.session')") in (None, "null"), "a reload leaves the session where it is"
    page.click("#bringBack")
    page.wait(f"{STAGE} === 'during' && !state.moved")
    # A reload while another window has it: it stays there, and the start page offers it.
    page.js("""rememberSession(); sessionStorage.setItem("elsewhere", state.sessionId)""")
    page.send("Page.addScriptToEvaluateOnNewDocument", source="""if (sessionStorage.getItem("elsewhere")) {
        const w = window.otherWindow = new BroadcastChannel("tutor-session"), id = sessionStorage.getItem("elsewhere");
        w.onmessage = ({ data }) => { if (data.asks === id) w.postMessage({ has: id }); }; }""")
    page.reload()
    page.wait(f"{STAGE} === 'before' && $('#openCard').offsetParent && $('#openLast').textContent")
    shot(page, "open-elsewhere")
    page.js("sessionStorage.removeItem('elsewhere'); otherWindow.close()")
    page.click("#openHere")
    page.wait(f"{STAGE} === 'during' && document.querySelectorAll('.bubble').length > 4")
    print("ok  the session is in one window at a time, and can be brought to this one")


def check_nothing_for_it(page):
    """The page pauses by itself, as nothing said lately seemed to be for the tutor. A page that is opened then offers the same: to
    throw away what was heard. It goes from that page, from the conversation, and from here."""
    said = bubbles(page, "learner")
    card = "$('.pause-card')?.textContent"
    for n in range(8):
        say(page, f"reading line {n}")
        page.wait(f"state.turn.text === 'reading line {n}' && !state.busy")
        if n == 3:  # (a silence that it lets pass is no message)
            page.js("runTurn('quiet', '', [], { silence: 15 })")
            page.wait("state.turn.kind === 'quiet' && !state.busy")
    page.wait("state.paused && !state.pausing")
    assert "is still kept" in page.js(card) and len(bubbles(page, "learner")) == len(said) + 8, page.js(card)
    shot(page, "nothing-for-it")
    with Page(URL + "#session", 390, 844, True, before=STAND_INS, patience=60) as phone:
        phone.wait(f"{STAGE} === 'before' && $('#openCard').offsetParent")
        phone.click("#openHere")
        phone.wait("state.paused && $('.pause-card')")
        assert phone.js(card) == page.js(card) and len(bubbles(phone, "learner")) == len(said) + 8, phone.js(card)
        shot(phone, "nothing-for-it-390")
        phone.js("[...document.querySelectorAll('.pause-card button')].find((b) => b.textContent === 'Throw it away').focus()")
        phone.key("Enter")
        phone.wait(f"{card}.includes(\"The last 8 things it heard weren't kept.\")")
        assert phone.js("document.activeElement.textContent") == "Resume", "the keyboard goes on in the card that is there now"
        assert bubbles(phone, "learner") == said, bubbles(phone, "learner")
        shot(phone, "thrown-away-390")
    page.click("#pauseBtn")
    page.wait(f"{STAGE} === 'moved'")
    gone_wrong(page, 409)
    # (Another window of this browser would have told this one at once.)
    first = page.js("$('[data-turn]').dataset.turn")
    page.js(f"new BroadcastChannel('tutor-session').postMessage({{ gone: ['{first}'], from: state.sessionId }})")
    page.wait(f"document.querySelectorAll('.bubble.learner').length === {len(said) + 7}")
    page.click("#bringBack")
    page.wait(f"{STAGE} === 'during' && state.paused")
    assert bubbles(page, "learner") == said and page.js("!$('.pause-card')"), bubbles(page, "learner")
    page.click("#pauseBtn")
    page.wait(f"!state.paused && !state.pausing && {IDLE}")
    # The answer takes a while, and they go on before it comes: then nothing says any more that it is paused.
    say(page, "reading one more")
    page.wait("state.turn.text === 'reading one more' && !state.busy")
    page.js("setPaused(true); nothingForIt(); testNet.hold = '/overheard$'; $('.pause-card button:last-child').click(); setPaused(false)")
    page.wait("!state.paused && !state.pausing")
    page.js("testNet.hold = ''")
    page.wait(f"document.querySelectorAll('.bubble.learner').length === {len(said)}")
    assert page.js("!$('.pause-card') && !state.paused"), page.js(card)
    # The pause doesn't get through: they aren't paused, and nothing says that they are.
    page.js("testNet.down = '/pause$'; pausedItself()")
    page.wait("$('.notice.error') && !state.pausing")
    assert page.js("!$('.pause-card') && !state.paused"), page.js(card)
    page.js("testNet.down = ''; $('.notice.error').remove()")
    page.errors.clear()
    page.failed.clear()
    print("ok  when the page pauses by itself, what was heard can be thrown away, and is gone wherever the session is on show")


def check_other_device(page):
    with Page(URL + "#session", 390, 844, True, before=STAND_INS, patience=60) as phone:
        phone.wait(f"{STAGE} === 'before' && $('#openCard').offsetParent")
        assert phone.js("$('#openLast').textContent").startswith("One. Two."), phone.js("$('#openLast').textContent")
        shot(phone, "open-390")
        phone.click("#openHere")
        phone.wait(f"{STAGE} === 'during' && document.querySelectorAll('.bubble').length > 4")
        assert phone.js("$('.bubble.note').textContent").endswith("The mic is off: tap the mic to talk, or type."), phone.js("$('.bubble.note').textContent")
        shot(phone, "during-390")
        # The computer learns of it as soon as it has something to say, and what was said there isn't lost.
        say(page, "still here")
        page.wait(f"{STAGE} === 'moved'")
        gone_wrong(page, 409)
        page.click("#bringBack")
        page.wait(f"{STAGE} === 'during' && state.turn?.text === 'still here' && {IDLE}")
        assert bubbles(page, "learner")[-1] == "still here" and bubbles(page, "tutor")[-1] == "You said: still here. Tell me more."
        # A page that is only opened leaves a session alone that another device has just been in.
        phone.reload()
        phone.wait(f"!resuming && {STAGE} === 'before' && $('#openCard').offsetParent")
        assert not phone.errors, phone.errors
    page.wait("sessionOpen() && !state.moved")
    print("ok  carried on on a phone and brought back, with what was said in between")


def check_asleep(page):
    """The computer goes to sleep while a reply is coming, and they carry on on the phone."""
    say(page, "a question, please")
    page.wait(f"document.querySelector('#board .choice:not(:disabled)') && {IDLE}")
    say(page, "count to ten")
    page.wait("state.turn.text === 'count to ten' && state.turn.reply.includes('Two')")
    page.js("testNet.down = '/turn$'; state.turn.ctrl.abort()")
    page.wait("$('#transcript .doing .what')?.textContent.startsWith('Reconnecting')")
    with Page(URL + "#session", 390, 844, True, before=STAND_INS, patience=60) as phone:
        phone.wait(f"{STAGE} === 'before' && $('#openCard').offsetParent")
        phone.click("#openHere")
        phone.wait(f"{STAGE} === 'during' && !state.busy")
        say(phone, "and what about rent")
        phone.wait("state.turn.text === 'and what about rent' && !state.busy")
    page.js("testNet.down = ''; document.dispatchEvent(new Event('visibilitychange'))")
    page.wait(f"{STAGE} === 'moved'")
    assert page.js("[...document.querySelectorAll('#board .choice')].every((c) => c.disabled)"), "nothing is answered in this window"
    page.failed.clear()
    page.errors.clear()
    page.click("#bringBack")
    page.wait(f"{STAGE} === 'during' && !state.moved && {IDLE}")
    said = bubbles(page, "learner")
    assert said[-2:] == ["count to ten", "and what about rent"] and said.count("count to ten") == 2, said  # (once at the very start)
    print("ok  what the tutor has had isn't sent again, and a window the session has left takes no answers")


def check_moved_too_soon(page):
    """Another window takes the session before it had what was said here."""
    def taken():
        page.js("new BroadcastChannel('tutor-session').postMessage({ took: state.sessionId })")
        page.wait(f"{STAGE} === 'moved'")
        page.click("#bringBack")

    say(page, "board slowly")
    page.wait("state.busy && state.turn.heard && !isSpeaking()")
    say(page, "why is May empty")
    page.wait("state.waiting")
    taken()
    page.wait(f"state.turn?.text === 'why is May empty' && {IDLE}")
    assert bubbles(page, "learner")[-2:] == ["board slowly", "why is May empty"] and not page.js("!!$('.writing')")
    page.js("testNet.hold = '/turn$'")
    say(page, "and June")
    page.wait("state.busy")
    taken()
    page.js("testNet.hold = ''")
    page.wait(f"state.turn?.text === 'and June' && {IDLE}")
    assert bubbles(page, "learner")[-2:] == ["why is May empty", "and June"], bubbles(page, "learner")[-3:]
    print("ok  what was said here before another window took the session is there when it is brought back")


def check_pause(page):
    page.js("if (!listen.on) switchMic()")
    page.wait(READY)
    page.js("testVoice.seconds = 2; testVoice.asked = []")
    say(page, "count to ten")
    page.wait("isAloud()")
    page.click("#pauseBtn")
    page.wait("state.paused && !isSpeaking() && voiceNow() === 'paused' && !testMic.rec")
    shot(page, "paused")
    page.wait("!state.busy", 20)
    at = page.js("$('#sessionClock').textContent")
    time.sleep(1.1)
    assert page.js("$('#sessionClock').textContent") == at, "the clock stands still"
    page.js("testVoice.seconds = 0.1; testVoice.asked = []; audioCache.clear()")
    page.click("#pauseBtn")
    page.wait(f"!state.paused && testVoice.asked.length > 2 && {READY}")
    assert page.js("testVoice.asked[0]") == "One.", "what the pause cut short is said again"
    # It doesn't reach the server: nothing has changed.
    page.js("testNet.down = '/pause$'")
    page.click("#pauseBtn")
    page.wait("!state.paused && [...document.querySelectorAll('.notice')].some((n) => n.textContent.includes(\"couldn't be paused\"))")
    page.wait(READY)
    page.js("testNet.down = ''")
    page.errors.clear()
    # What they had said and not sent yet stays there through the pause, and goes once they are back and have finished.
    page.js("settings.silenceMs = 60000; testMic.hear('so the payment has two parts', true); testMic.hear('and one gets smaller')")
    page.wait("heardSoFar() === 'so the payment has two parts and one gets smaller'")
    page.click("#pauseBtn")
    page.wait("state.paused && !testMic.rec")
    assert page.js("$('#transcript .draft').textContent") == "so the payment has two parts and one gets smaller"
    shot(page, "paused-with-words")
    page.js("settings.silenceMs = 400")
    page.click("#pauseBtn")
    page.wait(f"!state.paused && state.turn.text === 'so the payment has two parts and one gets smaller' && {READY}")
    # Something typed carries on.
    page.click("#pauseBtn")
    page.wait("state.paused")
    page.js("testVoice.asked = []; audioCache.clear()")
    say(page, "I'm back")
    page.wait(f"!state.paused && state.turn.text === \"I'm back\" && {READY}")
    assert page.js("testVoice.asked") == ["You said: I'm back.", "Tell me more."], page.js("testVoice.asked")
    print("ok  Pause stops the clock and the talking, and Resume says what it cut short")


if __name__ == "__main__":
    with open_page() as page:
        scripts()
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)
        page.js("settings.silenceMs = 400; showView('session')")
        page.click("#startBtn")
        page.wait(READY)
        for words in ("one", "count to ten"):
            say(page, words)
            page.wait(f"state.turn.text === '{words}' && {READY}")
        for check in (check_other_window, check_nothing_for_it, check_other_device, check_asleep, check_moved_too_soon, check_pause):
            check(page)
    print("All moving checks passed.")
