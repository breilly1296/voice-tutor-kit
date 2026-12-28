"""Check what becomes of something said, tapped or pressed at an awkward moment, in a real (headless) browser: right after
Start, before the last words are final, before the tutor's voice has begun, just as Pause or a key is pressed, over the
goodbye. (How the app is run for it: page_app.py.) Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\moments_page_test.py [folder for screenshots]
"""

import json
import time

from page_app import IDLE, bubbles, open_page, say, shot

READY = f"{IDLE} && !!testMic.rec && voiceNow() === 'listening'"
QUIET = "testVoice.asked = []; audioCache.clear();"  # from here on, what the voice is asked to say
SAVED = "[...document.querySelectorAll('.talk-card')].some((c) => c.textContent.includes('all saved'))"


def hear(page, words, final=True):
    page.wait("!!testMic.rec")
    page.js(f"testMic.hear({json.dumps(words)}, {json.dumps(final)})")


def answered(page, words, then=READY):
    page.wait(f"state.turn.text === {json.dumps(words)} && {then}")


def space(page, kind):
    page.send("Input.dispatchKeyEvent", type=kind, key=" ", code="Space", windowsVirtualKeyCode=32)


def press(page, word):
    page.js(f"[...document.querySelectorAll('.talk-card button')].find((b) => b.textContent === {json.dumps(word)}).click()")


def scripts():
    """What the stand-in for Claude does with these words, besides its own."""
    import fake_claude as fake

    summary = {"say": "You have it. Goodbye for today.", "summary": "Debits and credits. " * 6, "next_start": "Start with accruals",
               "modules": ["A1-M1"]}

    def pauses(said, n):
        time.sleep(1.2)
        return [fake.THINKING, fake.tool("pause_session", {"why": "taking a break"}, f"toolu_{n}")], "tool_use", 0

    def listens(said, n):
        time.sleep(1)
        return [fake.THINKING, fake.tool("keep_listening", {}, f"toolu_{n}")], "tool_use", 0

    fake.script.update({
        "wants to finish and has a minute": lambda said, n: ([fake.THINKING, fake.text("What would you keep from today?")], "end_turn", 0),
        "i would keep": lambda said, n: ([fake.THINKING, fake.tool("save_session_summary", summary, f"toolu_{n}")], "tool_use", 0),
        "save it slowly": lambda said, n: ([fake.THINKING, fake.tool("save_session_summary", summary, f"toolu_{n}")], "tool_use", 0.15),
        "say a lot": lambda said, n: ([fake.THINKING, fake.text("First this. Then that. And then the other. What do you make of it?")],
                                      "end_turn", 0),
        "count to ten": lambda said, n: ([fake.THINKING, fake.text("One. Two. Three. Four. Five. Six. Seven. Eight. Nine. Ten.", chunk=6)],
                                         "end_turn", 0.1),
        "a table": lambda said, n: ([fake.THINKING, fake.tool("show_on_board", {"say": "Look at this.", "title": "Rent", "content":
                                     "| Month | Rent |\n|---|---|\n" + "| Some month | 900 |\n" * 20}, f"toolu_{n}")], "tool_use", 0.15),
        "i need a break": pauses,
        "thinking aloud": listens,
    })


def told():
    import fake_claude

    return json.dumps(fake_claude.log[-1]["last"])


def check_start(page):
    """From the press on Start the subject stays what it is, and the mic is open when the page says so."""
    page.js("testNet.hold = '/api/sessions$|/turn$'")
    page.click("#startBtn")
    page.wait("startPage.starting")
    assert page.js("$('#subjectSelect').disabled"), "the subject can't be changed under a session that is being opened"
    page.js("testNet.hold = '/turn$'")
    page.wait("sessionOpen() && state.busy && listen.on")
    hear(page, "let's do leases today")
    page.js("testNet.hold = ''")
    answered(page, "let's do leases today")
    asked = page.js("testVoice.asked.join(' ')")
    assert asked == "Hello. What do you remember from last time? You said: let's do leases today. Tell me more.", asked
    assert page.js("$('#subjectSelect').disabled")
    print("ok  what is said right after Start is heard, and answered after the greeting")


def check_unfinished(page):
    """Words that the recognizer hasn't marked final yet."""
    said = len(bubbles(page, "learner"))
    hear(page, "it is the cash basis", final=False)
    page.js("window.rec = testMic.rec; document.activeElement.blur()")
    page.key("Enter")
    page.js("if (testMic.rec === rec && !rec.closingAt) testMic.hear('it is the cash basis', true)")  # (now it is sure of them)
    answered(page, "it is the cash basis")
    time.sleep(0.6)  # (longer than the pause that sends)
    assert bubbles(page, "learner")[said:] == ["it is the cash basis"], bubbles(page, "learner")[said:]
    # It takes a word back: the reply that waited for them to finish is spoken after all.
    page.js(f"testVoice.delay = 1500; {QUIET}")
    hear(page, "so what is a lease")
    page.wait("state.turn.text === 'so what is a lease' && !state.busy")
    page.js("testMic.hear('the')")
    page.wait("speech.held")
    page.js("testMic.hear('', true); testVoice.delay = 40")
    page.wait("isAloud()", 8)
    page.wait(READY)
    # It ends in the middle of a sentence (another tab wants it), and is started again.
    page.js("settings.silenceMs = 1500")
    hear(page, "the discount is two percent of the invoice", final=False)
    page.js("testMic.rec.end()")
    hear(page, "not of the balance")
    page.wait("state.turn.kind === 'message' && state.turn.text.endsWith('not of the balance')")
    page.js("settings.silenceMs = 400")
    answered(page, "the discount is two percent of the invoice not of the balance")
    print("ok  words that aren't final yet are sent once, kept, or taken back")


def check_tap(page):
    """An answer is tapped on the board before the tutor's voice has begun, as they say something with it."""
    said = len(bubbles(page, "learner"))
    page.js(f"testVoice.delay = 2500; {QUIET}")
    say(page, "quiz")
    page.wait("!state.busy && $('button.choice') && !isAloud()")
    page.js("settings.silenceMs = 5000")
    hear(page, "I think", final=False)
    page.js("window.rec = testMic.rec")
    page.click('button.choice[data-choice="B"]')
    page.js("if (testMic.rec === rec && !rec.closingAt) testMic.hear('I think', true); settings.silenceMs = 400")
    page.wait("state.turn.text.includes('go with B') && !state.busy")
    # Before the reply to that is heard they tap another: a correction, answered as one.
    page.click('button.choice[data-choice="A"]')
    page.js("testVoice.delay = 40")
    page.wait(f"state.turn.text.includes('go with A') && {READY}")
    learner = bubbles(page, "learner")[said:]
    assert learner == ["quiz", "I'll go with B: Cash basis. I think I'll go with A: Accrual basis, not B."], learner
    assert "Which basis is it?" in bubbles(page, "tutor"), "the question they answered stays"
    assert page.js("""$('button.choice[data-choice="A"]').classList.contains('picked')""")
    print("ok  an answer tapped before the question is spoken doesn't take the question back")


def check_pause(page):
    # --- pressed as a reply ends: the reply's last word on it (the server hasn't heard of the pause yet) doesn't undo it
    page.js("testNet.hold = '/pause$'")
    say(page, "count to ten")
    page.wait("state.busy && state.turn.reply")
    page.click("#pauseBtn")
    page.wait("!state.busy")
    assert page.js("state.paused && $('#pauseBtn').textContent === 'Resume'")
    page.js("testNet.hold = ''")
    page.wait("!state.pausing")
    page.click("#pauseBtn")
    page.wait(f"!state.paused && !state.pausing && {READY}")
    # --- pressed while the tutor makes up its mind only to listen: there is nothing to say again
    page.js(QUIET)
    hear(page, "I am thinking aloud here")
    page.wait("state.busy")
    page.click("#pauseBtn")
    page.wait("state.paused && !state.busy")
    page.click("#pauseBtn")
    page.wait(f"!state.paused && !state.pausing && {READY}")
    assert page.js("testVoice.asked") == [], page.js("testVoice.asked")
    # --- pressed just before the tutor pauses it too: the mic is on again afterwards
    hear(page, "I need a break")
    page.wait("state.busy")
    page.click("#pauseBtn")
    page.wait("state.paused && !state.busy && $('.pause-card')")
    press(page, "Resume")
    page.wait(f"!state.paused && {READY}", 8)
    print("ok  Pause holds, whatever ends as it is pressed, and Resume brings back what was there")


def check_repeat(page):
    """Repeat, after a reply that was cut off, and after one that was taken back."""
    page.js("testVoice.seconds = 1")
    say(page, "say a lot")
    page.wait("isAloud()")
    page.js("document.activeElement.blur(); testVoice.seconds = 0.2; audioCache.clear()")
    page.key(" ")
    page.wait(READY)
    page.click("#repeatBtn")
    page.wait("isAloud()")
    page.wait(READY)
    say(page, "it is a debit")
    answered(page, "it is a debit")
    assert "cut you off" not in told(), told()
    # Heard to its end, said again and stopped then: they missed nothing.
    page.js("testVoice.seconds = 1; audioCache.clear()")
    page.click("#repeatBtn")
    page.wait("isAloud()")
    page.js("document.activeElement.blur(); testVoice.seconds = 0.2; audioCache.clear()")
    page.key(" ")
    page.wait(READY)
    say(page, "and a credit")
    answered(page, "and a credit")
    assert "cut you off" not in told(), told()
    # They go on before they hear a word of the next reply, and the tutor only listens: Repeat is of the one before.
    page.js("testVoice.delay = 1500")
    hear(page, "so what is a bond")
    page.wait("state.turn.text === 'so what is a bond' && !state.busy")
    hear(page, "no, I am thinking aloud")
    page.wait("state.listening === 1 && !state.busy")
    page.js("testVoice.delay = 40")
    assert bubbles(page, "tutor")[-1] == page.js("state.lastReply") == "You said: and a credit. Tell me more.", page.js("state.lastReply")
    page.wait(READY)
    print("ok  Repeat says what stands, and what was heard with it has been heard")


def check_stop(page):
    """Stop is quiet: the rest isn't handed to a screen reader instead, with the mic open."""
    page.js("testVoice.seconds = 1; $('#spoken').textContent = ''")
    say(page, "count to ten")
    page.wait("isAloud() && state.busy")
    page.js("document.activeElement.blur()")
    page.key("Escape")
    page.wait(f"!state.busy && {READY}")
    assert page.js("$('#spoken').textContent") == "", page.js("$('#spoken').textContent")
    page.js("testVoice.seconds = 0.2")
    print("ok  after Stop the page is quiet, for a screen reader too")


def check_silence_unanswered(page):
    """The look at a silence doesn't get through: they said nothing, so there is nothing to apologise for."""
    page.js("""window.realTimeout = setTimeout; window.setTimeout = (f, ms, ...a) => realTimeout(f, ms === 15000 ? 300 : ms, ...a);
        window.lostWas = [...LOST_S]; LOST_S.fill(0.05); settings.thinkMs = 400""")
    hear(page, "I'm reading the question")
    page.wait("state.listening && !state.busy")
    page.js(f"testNet.down = '/turn$'; {QUIET}")
    page.wait("state.turn.kind === 'quiet' && !state.busy")
    assert not bubbles(page, "error") and page.js("testVoice.asked") == [], (bubbles(page, "error"), page.js("testVoice.asked"))
    page.js("testNet.down = ''; window.setTimeout = realTimeout; LOST_S.splice(0, 9, ...lostWas); state.listening = 0; stopQuietTime()")
    page.errors.clear()
    print("ok  a look at a silence that fails says nothing")


def check_sound_goes(page):
    """The sound is taken away in the middle of a sentence, by a call for instance."""
    page.js("testVoice.seconds = 2")
    say(page, "say a lot")
    page.wait("isAloud() && !state.busy")
    page.js("""window.realResume = AudioContext.prototype.resume; AudioContext.prototype.resume = () => new Promise(() => {});
        audioCtx.suspend()""")
    page.wait("$('#notices').textContent.includes('sound off') && voiceNow() === 'listening'", 10)
    page.js(f"AudioContext.prototype.resume = realResume; testVoice.seconds = 0.2; {QUIET}")
    page.click("#transcript")
    page.wait("testVoice.asked[0] === 'First this.'")
    page.wait(READY)
    print("ok  when the sound is taken away the page says so, and says it all again when it is back")


def check_hold_to_talk(page):
    page.js("settings.mode = 'ptt'; listen.on = false; syncRecognition(); document.activeElement.blur()")
    page.wait("voiceNow() === 'ready' && !testMic.rec")
    # --- pressed again while the recognizer still has the last words: it goes on from them
    page.js("window.realStop = SR.prototype.stop; SR.prototype.stop = function () { setTimeout(() => this.end(), 400); }")
    space(page, "keyDown")
    hear(page, "Sales discounts go on the debit side")
    space(page, "keyUp")
    space(page, "keyDown")
    page.wait("listen.pttHeld")
    time.sleep(0.5)
    hear(page, "because they reduce revenue")
    space(page, "keyUp")
    page.js("SR.prototype.stop = realStop")
    answered(page, "Sales discounts go on the debit side because they reduce revenue", IDLE)
    # --- with the keyboard on the mic button: Space starts it, and sends it
    page.js("$('#transcript').focus()")
    page.key("Tab")
    assert page.js("document.activeElement.id") == "micBtn"
    page.key(" ")
    page.wait("listen.pttHeld")
    hear(page, "it is the accrual basis")
    page.key(" ")
    page.wait("state.turn.text === 'it is the accrual basis'", 8)
    page.wait(IDLE)
    # --- Sum up first, and they are talking already as the tutor asks: its question is heard once they let go
    page.js(f"document.activeElement.blur(); testVoice.delay = 700; {QUIET}")
    page.click("#endBtn")
    page.click('#endDlg button[value="wrap"]')
    page.wait("state.turn.kind === 'wrap'")
    space(page, "keyDown")
    hear(page, "which side is which")
    page.wait("!state.busy && speech.held && speech.current?.audio.done")
    page.js("testVoice.delay = 40")
    space(page, "keyUp")
    page.wait(f"state.turn.text === 'which side is which' && {IDLE}", 10)
    asked = page.js("testVoice.asked")
    assert "What would you keep from today?" in asked and "You said: which side is which." in asked, asked
    page.js("settings.mode = 'handsfree'; listen.on = true; syncRecognition()")
    page.wait(READY)
    print("ok  holding to talk: nothing said is dropped, and nothing the tutor says is held for good")


def check_goodbye(page):
    """The session has been summed up, and they aren't done."""
    # --- typed over the goodbye
    page.js("testVoice.seconds = 1.5")
    say(page, "I would keep the two sides")
    page.wait("isAloud() && !state.busy && !!state.wrapped")
    page.js(f"testVoice.seconds = 0.2; {QUIET}")
    say(page, "one more question about leases")
    answered(page, "one more question about leases")
    assert page.js("!state.paused && testVoice.asked[0]") == "You said: one more question about leases."
    # --- said once the goodbye has been heard, while the summary is still being written
    say(page, "save it slowly")
    page.wait("state.busy && state.turn.heard && !isSpeaking() && !!testMic.rec")
    hear(page, "and what about rent")
    page.wait("state.waiting")
    answered(page, "and what about rent")
    assert not page.js(SAVED)
    # --- Space cuts in, and then they say what they wanted
    page.js("testVoice.seconds = 1.5")
    say(page, "I would keep the two sides")
    page.wait("isAloud() && !state.busy && !!state.wrapped")
    page.js("document.activeElement.blur(); testVoice.seconds = 0.2; audioCache.clear()")
    page.key(" ")
    hear(page, "wait, and equity")
    answered(page, "wait, and equity")
    assert "cut you off" in told() and "You have it." in told(), told()
    # --- a goodbye back needs no answer: then, as when nothing is said, the page offers to finish
    replies = len(bubbles(page, "tutor"))
    say(page, "I would keep the two sides")
    page.wait("!!state.wrapped && !isSpeaking() && !state.busy")
    hear(page, "okay, thanks, bye!")
    page.wait(f"state.paused && {SAVED}")
    assert bubbles(page, "learner")[-1] == "okay, thanks, bye!" and len(bubbles(page, "tutor")) == replies + 1
    press(page, "Keep going")
    page.wait(f"!state.paused && !{SAVED} && {READY}")
    print("ok  someone who isn't done at the goodbye is heard, and one who is gets the offer to finish")


def check_end(page):
    """Something waits for a reply that is still being written, and they end the session."""
    more = "assets go on the left because that is where they grow, and so do expenses and drawings, as far as I can see"
    say(page, more)  # (after a summary, a word or two more isn't worth another goodbye)
    answered(page, more)

    def waits(words):
        say(page, "a table of it")
        page.wait("state.busy && state.turn.heard && !isSpeaking()")
        hear(page, words)
        page.wait("state.waiting")

    # Sum up first: the tutor asks its question, and then has theirs.
    waits("why is May empty")
    page.js(QUIET)
    page.click("#endBtn")
    page.click('#endDlg button[value="wrap"]')
    answered(page, "why is May empty")
    asked = page.js("testVoice.asked")
    assert asked[:2] == ["What would you keep from today?", "You said: why is May empty."], asked
    # End now. (Space stops the goodbye for those who hold it to talk, too.)
    waits("the third line is off")
    page.js("settings.mode = 'ptt'")
    page.js("testVoice.seconds = 3; audioCache.clear()")
    page.click("#endBtn")
    page.click('#endDlg button[value="end"]')
    page.wait("state.ended && isAloud()")
    page.js("document.activeElement.blur()")
    page.key(" ")
    page.wait("!isSpeaking()", 1.5)
    page.js("settings.mode = 'handsfree'; lookBack(state.sessionId)")
    page.wait("$('#view-session').dataset.stage === 'back' && $('.bubble.learner')")
    assert bubbles(page, "learner")[-1] == "the third line is off", bubbles(page, "learner")[-2:]
    print("ok  the end takes along what they had said, and Space stops the goodbye")


if __name__ == "__main__":
    with open_page() as page:
        scripts()
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)
        page.js("settings.silenceMs = 400; testVoice.seconds = 0.2; showView('session')")
        for check in (check_start, check_unfinished, check_tap, check_pause, check_repeat, check_stop, check_silence_unanswered,
                      check_sound_goes, check_hold_to_talk, check_goodbye, check_end):
            check(page)
    print("All checks of awkward moments passed.")
