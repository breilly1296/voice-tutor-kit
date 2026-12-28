"""Check that every word that is said, typed or tapped gets to the tutor, and gets there once, in a real (headless) browser:
words sent before the recognizer is sure of them, an answer tapped before the question was heard, holding a key to talk, files
on their way, and a network that goes. (How the app is run for it: page_app.py.) Skipped, saying so, where there is no Chrome
or Edge.

    .venv\\Scripts\\python tests\\talk_sent_page_test.py [folder for screenshots]
"""

import json
import time

from page_app import IDLE, bubbles, open_page, say, shot

READY = f"{IDLE} && !!testMic.rec && voiceNow() === 'listening'"
LEDGER = "addAttachments([new File(['Account,Debit'], 'ledger.csv', { type: 'text/csv' })])"


def scripts():
    """What the stand-in for Claude does with these words, besides its own."""
    import fake_claude as fake

    def slowly(said, n):
        time.sleep(1.2)
        return [fake.THINKING, fake.text(f"I thought about it: {said[-40:]}.")], "end_turn", 0

    fake.script.update({
        "think about": slowly,
        "ask me one": lambda said, n: ([fake.THINKING, fake.text(
            "Which of the two would you pick for a company that has just borrowed to buy its equipment, and why?")], "end_turn", 0),
    })


def hear(page, words, final=True):
    page.wait("!!testMic.rec && !testMic.rec.closingAt")
    page.js(f"window.heardBy = testMic.rec; testMic.hear({json.dumps(words)}, {json.dumps(final)})")


def once_more(page, words):
    """The recognizer that heard these words gives them again, marked final, unless the page has closed it by then."""
    return page.js(f"testMic.rec === heardBy && !heardBy.closingAt && testMic.hear({json.dumps(words)}, true)")


def space(page, kind):
    page.send("Input.dispatchKeyEvent", type=kind, key=" ", code="Space", windowsVirtualKeyCode=32, **({"text": " "} if kind == "keyDown" else {}))


def told():
    """What the tutor was told last."""
    import fake_claude
    return fake_claude.log[-1]["last"]


def server_has(page, kind="learner"):
    return page.js(f"api(`/api/sessions/${{state.sessionId}}?page=${{PAGE}}`).then((s) => s.history.filter((h) => h.kind === '{kind}').map((h) => h.text))")


def check_unfinished_words(page):
    """Sent while the recognizer isn't sure of them yet: it doesn't get to say them again."""
    for send, words in ((lambda: page.key("Enter"), "it is the cash basis"),
                        (lambda: page.click("#textForm button[type=submit]"), "it is the accrual basis")):
        page.wait(READY)
        page.js("document.activeElement.blur()")
        said = len(bubbles(page, "learner"))
        hear(page, words, False)
        page.wait("listen.heard")
        send()
        page.wait(f"state.turn.text === {json.dumps(words)}")
        assert not once_more(page, words)
        page.wait(READY)
        assert bubbles(page, "learner")[said:] == [words], bubbles(page, "learner")[said:]
    # Said, and tapped on the board as well: one answer with both in it.
    say(page, "give me a quiz")
    page.wait(f"$('#board .choice:not(:disabled)') && {READY}")
    said = len(bubbles(page, "learner"))
    hear(page, "I think it is the second one", False)
    page.wait("listen.heard")
    page.js("document.querySelectorAll('#board .choice')[1].click()")
    page.wait("state.turn.text.includes('go with')")
    assert not once_more(page, "I think it is the second one")
    page.wait(READY)
    assert bubbles(page, "learner")[said:] == ["I'll go with B: Cash basis. I think it is the second one"], bubbles(page, "learner")[said:]
    print("ok  words sent before the recognizer was sure of them are sent once")


def check_tapped_before_heard(page):
    """The question is on the board, its sound isn't there yet, and they tap an answer: the question stands."""
    page.js("audioCache.clear(); testVoice.delay = 20000")
    replies = len(bubbles(page, "tutor"))
    say(page, "give me a quiz")
    page.wait("!state.busy && state.turn.boards.size && $('#board .choice:not(:disabled)')")
    assert page.js("!state.turn.heard && isSpeaking() && !isAloud()")
    page.js("testVoice.delay = 40; document.querySelectorAll('#board .choice')[1].click()")
    page.wait(f"state.turn.text.includes('go with') && {IDLE}")
    assert bubbles(page, "tutor")[replies] == "Which basis is it?", bubbles(page, "tutor")[replies:]
    assert server_has(page)[-2:] == ["give me a quiz", "I'll go with B: Cash basis."], server_has(page)[-2:]
    assert page.js("$('#board .choice[data-choice=B]').getAttribute('aria-pressed')") == "true"
    page.wait(READY)
    print("ok  an answer tapped before the question could be heard is an answer to it")


def check_taken_back_by_the_recognizer(page):
    page.js("audioCache.clear(); testVoice.delay = 600; testVoice.asked = []")
    said = len(bubbles(page, "learner"))
    say(page, "what is a lease")
    page.wait("!state.busy && isSpeaking() && !!testMic.rec")
    hear(page, "the", False)
    page.wait("speech.held")
    hear(page, "", True)
    page.wait("isAloud()", 5)
    page.wait(READY)
    # Ended in the middle of a sentence, as when another tab takes the recognizer: what it had heard is kept.
    page.js("testVoice.delay = 40; settings.silenceMs = 1500")
    hear(page, "the discount is two percent of the invoice", False)
    page.js("(() => { const r = testMic.rec; r.onerror({ error: 'aborted' }); r.end(); })()")
    page.wait("!testMic.rec")
    hear(page, "not of the balance")
    page.wait("state.turn.text.endsWith('not of the balance')")
    page.js("settings.silenceMs = 400")
    page.wait(READY)
    assert bubbles(page, "learner")[said:] == ["what is a lease", "the discount is two percent of the invoice not of the balance"], \
        bubbles(page, "learner")[said:]
    print("ok  a word the recognizer takes back holds nothing up, and none is lost when it stops by itself")


def check_hold_to_talk(page):
    page.js("""settings.mode = 'ptt'; listen.on = false; syncRecognition(); document.activeElement.blur(); window.stopWas = SR.prototype.stop;
        SR.prototype.stop = function () { setTimeout(() => { if (this.last) testMic.hear(this.last, true); this.end(); }, 500); };""")
    page.wait("voiceNow() === 'ready' && !testMic.rec")
    # Let go, and pressed again before the recognizer has handed over its last words: it is one message.
    space(page, "keyDown")
    hear(page, "Discounts go on the debit side.")
    page.js("testMic.hear('because they', false); testMic.rec.last = 'because they reduce revenue'")
    page.wait("listen.interim")
    space(page, "keyUp")
    space(page, "keyDown")
    page.wait("listen.finalText.includes('reduce revenue') && !!testMic.rec && !testMic.rec.closingAt && !testMic.rec.last")
    hear(page, "and the cash goes up")
    space(page, "keyUp")
    page.wait("state.turn.text === 'Discounts go on the debit side. because they reduce revenue and the cash goes up'")
    page.wait(IDLE)
    page.js("SR.prototype.stop = stopWas")
    # With the keyboard on the mic button: Space begins, and Space sends.
    page.js("$('#transcript').focus()")
    page.key("Tab")
    assert page.js("document.activeElement.id") == "micBtn"
    page.key(" ")
    page.wait("listen.pttHeld")
    hear(page, "it is held with the keyboard")
    page.key(" ")
    page.wait(f"!listen.pttHeld && state.turn.text === 'it is held with the keyboard' && {IDLE}")
    # A reply that comes while they hold the key waits until they let go.
    page.js("document.activeElement.blur()")
    space(page, "keyDown")
    page.wait("!!testMic.rec")
    page.js("audioCache.clear(); testVoice.asked = []; runTurn('message', 'and this', [], { via: 'typed' })")
    page.wait("!state.busy && testVoice.asked.length")
    time.sleep(0.3)
    assert page.js("speech.held && !isAloud()")
    space(page, "keyUp")
    page.wait("isAloud()", 5)
    page.wait(IDLE)
    page.js("settings.mode = 'handsfree'; listen.on = true; syncRecognition()")
    page.wait(READY)
    print("ok  holding to talk: pressed again it goes on, it works with the keyboard on the button, and replies wait")


def check_headphones(page):
    """"Right" at the beginning of a question that is one long sentence is a murmur; at its end it is the answer."""
    page.js("settings.bargeIn = true; testVoice.seconds = 4; audioCache.clear()")
    say(page, "ask me one")
    page.wait("isAloud() && !state.busy && !!testMic.rec")
    page.js("window.sentence = speech.current; testMic.hear('right', true)")
    page.wait("volume.gain.value < 0.6")
    page.wait("!listen.heard && volume.gain.value > 0.9")
    assert page.js("speech.current === sentence && isAloud()"), "it goes on"
    page.wait("nearlyDone(speech.current) && !!testMic.rec && !testMic.rec.closingAt")
    page.js("testVoice.seconds = 0.2; testMic.hear('right', true)")
    page.wait(f"state.turn.text === 'right' && {IDLE}")
    page.js("settings.bargeIn = false; syncRecognition()")
    page.wait(READY)
    print("ok  a murmur early in a question doesn't cut it off")


def check_network_gone(page):
    """What the tutor never got goes with what they say next, whether the network was gone or the host was full."""
    page.js("LOST_S.fill(0.05); testNet.down = '/turn$'")
    say(page, "assets on the left")
    page.wait("!state.busy && $('.bubble.error .retry')")
    page.js("testNet.down = ''")
    say(page, "and equity on the right")
    page.wait(f"state.turn.text === 'assets on the left and equity on the right' && {READY}")
    assert not bubbles(page, "error") and server_has(page)[-1] == "assets on the left and equity on the right", server_has(page)[-1]
    page.js("""window.fetchWas = window.fetch; window.fetch = (u, o) => String(u).endsWith('/turn')
        ? Promise.resolve(new Response('Rate exceeded.', { status: 429 })) : fetchWas(u, o);""")
    say(page, "revenue is a credit")
    page.wait("!state.busy && $('.bubble.error .retry')")
    page.js("window.fetch = fetchWas")
    say(page, "and rent is a debit")
    page.wait(f"state.turn.text === 'revenue is a credit and rent is a debit' && {READY}")
    assert server_has(page)[-1] == "revenue is a credit and rent is a debit", server_has(page)[-1]
    # Full for a moment only: it is sent again by itself.
    page.js("""window.fetch = (u, o) => { if (!String(u).endsWith('/turn')) return fetchWas(u, o);
        window.fetch = fetchWas; return Promise.resolve(new Response('Rate exceeded.', { status: 429 })); }""")
    say(page, "and a loan")
    page.wait(f"state.turn.text === 'and a loan' && state.turn.reply && {READY}")
    assert not bubbles(page, "error") and server_has(page)[-1] == "and a loan", server_has(page)[-1]
    # Stopped while it was looking for the network, a reply isn't said once that is back.
    page.js("LOST_S.fill(20); testNet.down = '/turn$'; testVoice.asked = []; audioCache.clear()")
    say(page, "what is a bond")
    page.wait("state.turn.lost")
    page.js("document.activeElement.blur()")
    page.key(" ")
    page.wait("!state.busy", 5)
    page.js("LOST_S.fill(0.05); testNet.down = ''; window.dispatchEvent(new Event('online'))")
    page.wait("state.turn.reply.startsWith('You said: what is a bond') && !state.busy")
    page.wait(READY)
    assert not [s for s in page.js("testVoice.asked") if "bond" in s], page.js("testVoice.asked")
    page.errors.clear()  # (the browser notes every request that fails)
    print("ok  a message that was lost on the way goes with the next one")


def check_file_on_its_way(page):
    page.js(f"testNet.hold = '/files$'; {LEDGER}")
    say(page, "what do you make of this file")
    page.wait("$('#stateLabel').textContent === 'Sending your file…'")
    shot(page, "sending-a-file")
    # Pause was pressed after it: the session stays paused when the file is there, and the message goes on Resume.
    page.click("#pauseBtn")
    page.wait("state.paused")
    page.js("testNet.hold = ''")
    page.wait("state.waiting?.text === 'what do you make of this file'")
    assert page.js("state.paused && !listen.on && !testMic.rec")
    page.click("#pauseBtn")
    page.wait(f"!state.paused && state.turn.text === 'what do you make of this file' && state.turn.files.length === 1 && {READY}")
    # An upload that hangs is given up in the end: the message goes without its file and says so, and the next one follows.
    page.js("""window.fetchWas = window.fetch; window.timeoutWas = AbortSignal.timeout; AbortSignal.timeout = () => timeoutWas.call(AbortSignal, 300);
        window.fetch = (u, o) => String(u).endsWith('/files') ? new Promise((_, no) => o.signal.addEventListener('abort', () => no(o.signal.reason)))
          : fetchWas(u, o);""" + LEDGER)
    say(page, "have a look at this one")
    say(page, "never mind that file")
    page.wait(f"state.turn.text.endsWith('never mind that file') && {READY}")
    assert "went without ledger.csv" in page.js("$('#notices').textContent"), page.js("$('#notices').textContent")
    page.js("window.fetch = fetchWas; AbortSignal.timeout = timeoutWas; clearAttachments(); $('#notices').replaceChildren()")
    # One that belongs to a session they have left isn't said in the next.
    page.js(f"testNet.hold = '/files$'; {LEDGER}")
    say(page, "this is for the first session")
    page.wait("state.sending")
    page.js("endShownAt = 0; endSession('end')")
    page.wait(f"state.ended && {IDLE}")
    page.js("clearSession()")
    page.click("#startBtn")
    page.wait(f"!state.ended && {READY}")
    page.js("testNet.hold = ''")
    page.wait("!state.sending")
    page.js("sending")  # (every message has been dealt with)
    assert not bubbles(page, "learner") and page.js("state.turn.kind === 'start' && !attach.items.length"), bubbles(page, "learner")
    page.errors.clear()  # (the browser notes what the server refuses, such as a file for a session that is over)
    page.failed.clear()
    print("ok  a message that waits for its file says so, keeps to the pause and to its session, and doesn't wait for ever")


def check_paste(page):
    """Cells copied from a spreadsheet come as text and as a picture of it: the text is what is wanted."""
    paste = """(async (types, where = '#textInput') => {
      const c = document.createElement('canvas'), d = new DataTransfer();
      const png = await new Promise((r) => c.toBlob(r, 'image/png'));
      for (const t of types) d.setData(t, 'Cash\\t500');
      d.items.add(new File([png], 'image.png', { type: 'image/png' }));
      const e = new ClipboardEvent('paste', { clipboardData: d, bubbles: true, cancelable: true });
      $(where).dispatchEvent(e);
      return e.defaultPrevented; })"""
    assert page.js(f"{paste}(['text/plain', 'text/html'])") is False and page.js("attach.items.length") == 0
    assert page.js(f"{paste}([])") is True, "a picture alone is attached"
    page.wait("attach.items.length === 1 && attach.items[0].status === 'ready'")
    assert page.js(f"{paste}(['text/plain', 'text/html'], '#transcript')") is True, "where nothing is typed, a picture is what they can be"
    page.wait("attach.items.length === 2 && attach.items[1].status === 'ready'")
    page.js("clearAttachments()")
    print("ok  cells of a spreadsheet are pasted as text, a picture as a picture")


if __name__ == "__main__":
    with open_page() as page:
        scripts()
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)
        page.js("settings.silenceMs = 400; testVoice.seconds = 0.2; showView('session')")
        page.click("#startBtn")
        page.wait(READY)
        for check in (check_unfinished_words, check_tapped_before_heard, check_taken_back_by_the_recognizer, check_hold_to_talk,
                      check_headphones, check_network_gone, check_file_on_its_way, check_paste):
            check(page)
    print("All checks of what is sent passed.")
