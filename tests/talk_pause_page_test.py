"""Check the voice loop where something stops or ends, in a real (headless) browser: the start, Pause and Resume, Stop and
Repeat, the sound being taken away, and what is said during or just after the tutor's goodbye. (How the app is run for it:
page_app.py.) Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\talk_pause_page_test.py [folder for screenshots]
"""

import json
import threading
import time

from page_app import IDLE, bubbles, open_page, say, shot

READY = f"{IDLE} && !!testMic.rec && voiceNow() === 'listening'"
NO_CARD = "!state.paused && !$('.talk-card')"
AFTER_ITS_WORDS = "state.busy && state.turn.heard && voiceNow() === 'listening' && !!testMic.rec && !testMic.rec.closingAt"
written = threading.Event()  # the summary that follows the goodbye goes on once this is set


def scripts():
    """What the stand-in for Claude does with these words, besides its own."""
    import fake_claude as fake

    def slowly(said, n):
        time.sleep(1.2)
        return [fake.THINKING, fake.text(f"I thought about it: {said[-40:]}.")], "end_turn", 0

    def listens(said, n):
        time.sleep(0.6)
        return [fake.THINKING, fake.tool("keep_listening", {}, f"toolu_{n}")], "tool_use", 0

    def goodbye(said, n, wait=0):
        summary = {"say": "You have it. Goodbye for today.", "summary": "Debits and credits. " * 8, "next_start": "Start with accruals",
                   "modules": ["A1-M1"]}
        return [fake.THINKING, fake.tool("save_session_summary", summary, f"toolu_{n}", chunk=60)], "tool_use", wait

    def slow_goodbye(said, n):
        written.clear()
        return goodbye(said, n, written.is_set)

    fake.script.update({
        "think about": slowly,
        "not quite it": listens,
        "say a lot": lambda said, n: ([fake.THINKING, fake.text("First this. Then that. And then the other. What do you make of it?")],
                                      "end_turn", 0),
        "wants to finish and has a minute": lambda said, n: ([fake.THINKING, fake.text("What would you keep from today?")], "end_turn", 0),
        "i would keep": goodbye,
        "what i take away": slow_goodbye,
    })


def hear(page, words, final=True):
    page.wait("!!testMic.rec && !testMic.rec.closingAt")
    page.js(f"testMic.hear({json.dumps(words)}, {json.dumps(final)})")


def told():
    """What the tutor was told last."""
    import fake_claude
    return json.dumps(fake_claude.log[-1]["last"])


def server_has(page):
    return page.js("api(`/api/sessions/${state.sessionId}/record`).then((s) => s.history.filter((h) => h.kind === 'learner').map((h) => h.text))")


def heard_aloud(page):
    """From here on: the sentences that are really played, in window.aloud."""
    page.js("window.aloud = []; if (!window.playedWas) { window.playedWas = canBeHeard; canBeHeard = (s) => { aloud.push(s.text); playedWas(s); }; }")


def check_start(page):
    page.js("testNet.hold = '/api/sessions$'; testVoice.delay = 2500")
    page.click("#startBtn")
    page.wait("$('#startBtn').textContent === 'Starting…'")
    assert page.js("$('#subjectSelect').disabled"), "the subject stays the one whose session is being opened"
    page.js("testNet.hold = ''")
    page.wait("state.turn?.kind === 'start' && listen.running")
    assert page.js("$('#micBtn').getAttribute('aria-pressed')") == "true"
    hear(page, "let us do leases", False)
    page.wait("voiceNow() === 'hearing'")
    page.js("testVoice.delay = 40")
    hear(page, "let us do leases today")
    page.wait(f"state.turn.text === 'let us do leases today' && {READY}")
    print("ok  from Start on the mic listens when it says so, and the subject can't be changed under it")


def check_pause(page):
    # A finished answer that hasn't gone yet stays, and goes after Resume.
    page.js("settings.silenceMs = 1500")
    hear(page, "The debit goes to retained earnings, as it is last year's.")
    page.click("#pauseBtn")
    page.wait("state.paused && !testMic.rec")
    assert "retained earnings" in page.js("$('.draft').textContent")
    shot(page, "paused-with-words")
    page.click("#pauseBtn")
    page.wait(f"state.turn.text.includes('retained earnings') && {READY}")
    # Pressed as a reply ends, while it takes a moment to get to the server, it holds.
    page.js("settings.silenceMs = 400; testNet.hold = '/pause$'")
    say(page, "think about leases")
    page.wait("state.busy")
    page.click("#pauseBtn")
    page.wait("!state.busy")
    assert page.js("state.paused && $('#pauseBtn').textContent === 'Resume' && !listen.on")
    page.js("testNet.hold = ''")
    page.wait("!state.pausing")
    assert page.js("state.paused && voiceNow() === 'paused'")
    heard_aloud(page)
    page.click("#pauseBtn")
    page.wait(f"aloud.length === 1 && {READY}")
    assert page.js("aloud")[0].startswith("I thought about it"), "what the pause kept them from hearing is said on Resume"
    # What they had heard to its end isn't said again, and nor is a reply that was taken back.
    say(page, "say a lot")
    page.wait(f"state.turn.text === 'say a lot' && {READY}")
    for first in ("", "is it the cash basis"):
        if first:
            page.js("audioCache.clear(); testVoice.delay = 5000")
            hear(page, first)
            page.wait(f"state.turn.text === {json.dumps(first)} && state.turn.reply && !state.busy")
        hear(page, "or no, not quite it")
        page.wait("state.turn.text.endsWith('not quite it') && state.busy")
        page.click("#pauseBtn")
        page.wait("state.paused && !state.busy")
        page.js("testVoice.delay = 40")
        heard_aloud(page)
        page.click("#pauseBtn")
        page.wait(f"!state.paused && !state.pausing && {READY}")
        time.sleep(0.3)
        assert page.js("aloud") == [], page.js("aloud")
    # Repeat says the last reply that stands.
    page.click("#repeatBtn")
    page.wait("aloud.length === 4")
    page.wait(READY)
    assert page.js("aloud")[0] == "First this.", page.js("aloud")
    say(page, "carry on")
    page.wait(f"state.turn.text === 'carry on' && {READY}")
    print("ok  Pause keeps what was said, holds, and Resume says only what hasn't been heard")


def check_stop_and_repeat(page):
    page.js("testVoice.seconds = 1.5; audioCache.clear()")
    say(page, "say a lot")
    page.wait("isAloud() && !state.busy")
    page.js("document.activeElement.blur()")
    page.key(" ")
    page.wait(READY)
    assert page.js("state.interruptedAfter") == "First this.", page.js("state.interruptedAfter")
    assert "What do you make" not in page.js("$('#spoken').textContent"), "a screen reader isn't given the rest"
    page.js("testVoice.seconds = 0.2; audioCache.clear()")
    heard_aloud(page)
    page.click("#repeatBtn")
    page.wait(f"aloud.length === 4 && {READY}")
    say(page, "it is a debit")
    page.wait(f"state.turn.text === 'it is a debit' && {READY}")
    assert "cut you off" not in told(), told()
    print("ok  after Stop and a full Repeat the tutor isn't told that they missed the rest")


def check_sound_taken(page):
    """A phone call, or the screen being locked, takes the sound away in the middle of a sentence."""
    page.js("testVoice.seconds = 1; audioCache.clear()")
    say(page, "say a lot")
    page.wait("isAloud() && !state.busy")
    page.js("audioCtx.suspend()")
    page.wait("$('#notices').textContent.includes('Click anywhere to hear the tutor') && voiceNow() !== 'speaking'", 6)
    page.js("testVoice.seconds = 0.2; $('#notices').replaceChildren()")
    page.click("#transcript")
    page.wait(f"audioCtx.state === 'running' && {READY}")
    say(page, "carry on")
    page.wait(f"state.turn.text === 'carry on' && {READY}")
    print("ok  when the sound is taken away in the middle of a sentence, the page says so")


def check_quiet_fails(page):
    """The tutor only listened, and what the page asks of it after some silence fails: they said nothing, so nor does it."""
    import fake_claude

    real = fake_claude.plan
    fake_claude.plan = lambda messages, n: ("overload", None, 0) if "seconds of silence" in str(messages[-1]["content"]) else real(messages, n)
    page.js("""window.realTimeout = setTimeout; window.setTimeout = (f, ms, ...a) => realTimeout(f, ms === 15000 ? 300 : ms, ...a);""")
    hear(page, "that is not quite it")
    page.wait("state.listening === 1")
    page.js("testVoice.asked = []")
    page.wait("state.turn.kind === 'quiet' && !state.busy", 60)
    page.wait(READY)
    assert not bubbles(page, "error") and page.js("testVoice.asked") == [], (bubbles(page, "error"), page.js("testVoice.asked"))
    page.js("window.setTimeout = realTimeout")
    fake_claude.plan = real
    print("ok  a look at a silence that fails doesn't apologise to someone who said nothing")


def check_goodbye(page):
    # They know what is coming, and begin before the tutor's question can be heard: both it and the answer are said.
    page.js("settings.silenceMs = 1200; testVoice.delay = 700; audioCache.clear(); testVoice.asked = []; endSession('wrap')")
    hear(page, "today I learned", False)
    page.wait("!state.busy && speech.held")
    hear(page, "today I learned which side is which")
    page.wait("state.turn.text === 'today I learned which side is which'", 10)
    page.js("testVoice.delay = 40")
    page.wait(READY, 10)
    asked = page.js("testVoice.asked")
    assert "What would you keep from today?" in asked and "You said: today I learned which side is which." in asked, asked
    # One more thing, typed while it says goodbye: it is answered, aloud, and nothing is over.
    page.js("settings.silenceMs = 400; testVoice.seconds = 1.5; testVoice.asked = []")
    say(page, "I would keep the two sides")
    page.wait("isAloud() && state.wrapped")
    page.js("testVoice.seconds = 0.2")
    say(page, "one more question about leases")
    page.wait(f"state.turn.text === 'one more question about leases' && {READY}")
    assert page.js(NO_CARD) and "You said: one more question about leases." in page.js("testVoice.asked"), page.js("testVoice.asked")
    # Said after the goodbye, while the summary is still being written: it waits its turn, and is answered.
    say(page, "what I take away is the two sides")
    page.wait(AFTER_ITS_WORDS)
    hear(page, "wait what about bonds though")
    page.wait("state.waiting")
    written.set()
    page.wait(f"state.turn.text === 'wait what about bonds though' && {READY}")
    assert page.js(NO_CARD) and bubbles(page, "tutor")[-1] == "You said: wait what about bonds though. Tell me more."
    # In the middle of a sentence when the summary is there: they can finish it.
    say(page, "what I take away is the balance")
    page.wait(AFTER_ITS_WORDS)
    page.js("settings.silenceMs = 5000")
    hear(page, "before we stop tell me", False)
    written.set()
    page.wait("state.wrapped && !state.busy")
    assert page.js(NO_CARD) and page.js("listen.running")
    page.js("settings.silenceMs = 400")
    hear(page, "before we stop tell me how a lease is recorded")
    page.wait(f"state.turn.text === 'before we stop tell me how a lease is recorded' && {READY}", 10)
    assert page.js(NO_CARD)
    # Nothing more is said: now it offers to finish.
    say(page, "I would keep all of it")
    page.wait("state.paused && $('.talk-card')?.textContent.includes('all saved')")
    page.js("[...document.querySelectorAll('.talk-card button')].find((b) => b.textContent === 'Keep going').click()")
    page.wait(f"{NO_CARD} && {READY}")
    print("ok  what they say during or after the goodbye is answered; without it the session offers to finish")


def check_end(page):
    """They have answered while the board was still being written, and press End: what they said is with the tutor."""
    say(page, "board slowly")
    page.wait("state.busy && state.turn.heard && !isSpeaking() && !!testMic.rec")
    hear(page, "it is the third line that is wrong")
    page.wait("state.waiting")
    page.js("testVoice.seconds = 5; endSession('end')")
    page.wait("state.ended && isAloud()", 40)
    assert bubbles(page, "learner")[-1] == server_has(page)[-1] == "it is the third line that is wrong", server_has(page)[-3:]
    # The goodbye can be stopped with the key that the page names.
    assert "Space" in page.js("$('#stateHint').textContent")
    page.js("document.activeElement.blur()")
    page.key(" ")
    page.wait("!isAloud()", 3)
    print("ok  End takes along what was still waiting, and Space cuts the goodbye short")


if __name__ == "__main__":
    with open_page() as page:
        scripts()
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)
        page.js("settings.silenceMs = settings.thinkMs = 400; testVoice.seconds = 0.2; showView('session')")
        for check in (check_start, check_pause, check_stop_and_repeat, check_sound_taken, check_quiet_fails, check_goodbye, check_end):
            check(page)
    print("All checks of pausing and ending passed.")
