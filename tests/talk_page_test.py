"""Check how the page talks and listens, in a real (headless) browser: how long a pause it waits for, stopping the tutor,
going on after a reply has begun, murmurs with headphones on, silence, holding a key to talk, and the voice failing.
(How the app is run for it: page_app.py.) Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\talk_page_test.py [folder for screenshots]
"""

import json
import time

from page_app import IDLE, bubbles, open_page, say, shot

READY = f"{IDLE} && !!testMic.rec && voiceNow() === 'listening'"


def hear(page, words, final=True):
    page.wait("!!testMic.rec")
    page.js(f"testMic.hear({json.dumps(words)}, {json.dumps(final)})")


def scripts():
    """What the stand-in for Claude does with these words, besides its own."""
    import fake_claude as fake

    def slowly(said, n):
        time.sleep(1.5)
        return [fake.THINKING, fake.text(f"I thought about it: {said[-40:]}.")], "end_turn", 0

    fake.script.update({
        "think about": slowly,
        "point at it": lambda said, n: ([fake.THINKING, fake.text("Look at {Sales discounts} on the board. Dr. Cash is a debit, e.g. "
                                                                 "here. What goes with {240}?", chunk=5)], "end_turn", 0.02),
        "say a lot": lambda said, n: ([fake.THINKING, fake.text("First this. Then that. And then the other. What do you make of it?")],
                                      "end_turn", 0),
        "seconds of silence": lambda said, n: ([fake.THINKING, fake.text("Shall I give you a first step?")], "end_turn", 0),
        "i was talking to you": lambda said, n: ([fake.THINKING, fake.text("Sorry. Go on.")], "end_turn", 0),
        "that wasn't for you": lambda said, n: ([fake.THINKING, fake.tool("pause_session", {"why": "not meant for me"}, f"toolu_{n}")],
                                                "tool_use", 0),
        "none of that was for you": lambda said, n: ([fake.THINKING, fake.tool("pause_session", {"why": "not meant for me", "messages": 3},
                                                                               f"toolu_{n}")], "tool_use", 0.05),
        "i need a break": lambda said, n: ([fake.THINKING, fake.tool("pause_session", {"why": "taking a break"}, f"toolu_{n}")],
                                           "tool_use", 0),
    })


def check_rules(page):
    """How long a pause sends what was said, by what was said. (With a pause of 1.8 s set.)"""
    page.js("window.was = { ...settings }; settings.silenceMs = 1800; settings.thinkMs = 3000; state.lastReply = ''")
    waits = {
        "So I think it's because": 3600, "It would be the cash and": 3600, "a debit to cash,": 3600, "I'd say um": 3600,
        "It's the accrual basis": 1800, "Revenue is recognised when it's earned, not when the cash comes in": 1800,
        "That's my answer": 300, "I'd go with B": 300, "B": 300, "I don't know": 300, "OK, next question": 300,
        "Hold on": 15000, "Let me think about that for a second": 15000, "Give me a minute": 15000, "wait": 15000,
        "What does that mean?": 900,
        # Asked for time, and then answered. And "a second" that is no request.
        "Let me think. It's a liability.": 1800, "Hold on. Credit cash.": 1800, "Let me check. Yes, forty thousand.": 1800,
        "You need a second entry for the cost.": 1800, "He faints for a moment.": 1800, "No, that takes a second account.": 1800,
        "Let me look at the question again": 15000, "Hang on, let me check my notes": 15000, "um, one second": 15000,
        "It's a debit to cash. No, wait": 15000, "The debit goes to rent, um, just a second": 15000, "It's a debit one sec": 15000,
        "Then you add a second": 1800, "I'd wait": 1800, "So the seller has to wait": 1800,
        # Asked not to talk. And what only sounds like that.
        "Don't talk for a minute": 15000, "I'm just thinking out loud": 15000, "Just listen for a bit, please": 15000,
        "Okay, don't answer yet": 15000, "I don't talk to the bank about it": 1800, "Thinking out loud helps me a lot": 1800,
    }
    got = page.js(f"Object.fromEntries({json.dumps(list(waits))}.map((t) => [t, sendPauseMs(t)]))")
    assert got == waits, {k: (v, waits[k]) for k, v in got.items() if v != waits[k]}
    # Right after a question a few words are the answer to it; while the tutor only listens, they are given longer and longer.
    assert page.js("state.lastReply = 'Which basis is it?', sendPauseMs('the cash basis')") == 900
    assert page.js("sendPauseMs('the cash basis, because that is when the money comes in and nothing before it counts')") == 1800
    assert page.js("['I think', 'so it would', 'yes it could'].map((t) => sendPauseMs(t))") == [1800] * 3, "these may go on"
    page.js("window.styleWas = currentSubject().style; currentSubject().style = 'discussion'")
    assert page.js("sendPauseMs('my father said that once')") == 2520, "in a book club nothing is hurried"
    page.js("currentSubject().style = styleWas")
    longer = page.js("[1, 2, 3, 4, 5, 9].map((n) => (state.listening = n, sendPauseMs('so the first of these is about leases')))")
    assert longer == [3000, 3000, 6000, 6000, 6000, 6000], longer
    assert page.js("state.lastReply = 'Which basis is it?', [0, 1, 5].map((n) => (state.listening = n, sendPauseMs('the cash basis')))") == [900, 1800, 1800]
    page.js("state.listening = 0; state.lastReply = ''; Object.assign(settings, was)")
    assert page.js("['um', 'Uh, er...', 'Hmm.', ''].map(onlyFiller)") == [True] * 4
    assert page.js("['mm-hmm', 'um, cash', 'no'].map(onlyFiller)") == [False] * 3
    assert page.js("['Yeah', 'mm-hmm', 'OK. Right.', 'I see', 'uh huh yeah'].map(onlyMurmur)") == [True] * 5
    assert page.js("['yeah but why', 'right so cash', 'no', 'wait'].map(onlyMurmur)") == [False] * 4
    assert page.js("['Okay, thanks, bye!', 'Good night', 'Thank you so much, see you tomorrow'].map(onlyBye)") == [True] * 3
    assert page.js("['thanks, but what about leases', 'okay so the cash', 'no', ''].map(onlyBye)") == [False] * 4
    # Sentences for the voice: abbreviations and list numbers don't end one, and nor does a point in what it points at.
    split = """((text) => { const out = []; for (let end; (end = sentenceEnd(text)); text = text.slice(end)) out.push(text.slice(0, end).trim());
        return [...out, text]; })"""
    assert page.js(f"{split}('Dr. Cash 100. Cr. Revenue, e.g. rent. 1. First? Then \\u201cno.\\u201d So')") == \
        ["Dr. Cash 100.", "Cr. Revenue, e.g. rent.", "1. First?", "Then \u201cno.\u201d", "So"]
    assert page.js(f"{split}('Look at {{Thayer Co. sells it. All}} here. Next')") == ["Look at {Thayer Co. sells it. All} here.", "Next"]
    assert page.js(f"{split}('Under U.S. GAAP, no. Thayer Co. sells it on Dec. 31 for cash. Does Baker Inc. owe it?')") == \
        ["Under U.S. GAAP, no.", "Thayer Co. sells it on Dec. 31 for cash.", "Does Baker Inc. owe it?"]
    # What only the eye reads isn't said: an arrow is a word or a pause, and an emoji or an id of the app's own is nothing.
    said = {
        "Inventory: $4k → $2.5k, or 5% -> 6%.": "Inventory: $4k to $2.5k, or 5% to 6%.",
        "It goes from an asset → an expense.": "It goes from an asset to an expense.",
        "Sales went from 40 to 50 → up a quarter.": "Sales went from 40 to 50, up a quarter.",
        "Receivables up → cash down.": "Receivables up, cash down.", "So: sale ➡️ receivable => cash →": "So: sale, receivable, cash",
        "→ Receivables ↑, cash ↓.": "Receivables up, cash down.", "Well done 🎉! ✅ Next one 👩🏽‍🏫.": "Well done! Next one.", "🎉": "", "(idea-2).": "",
        "B♭ is x < -5, add .5 and 3 ≥ 2 or 1️⃣ :": "B♭ is x < -5, add .5 and 3 ≥ 2 or 1:",
        "**Cash** → **inventory**.": "Cash, inventory.", "You have it!🎉Now the next one.": "You have it! Now the next one.",
        "Back to the van (r14), and your piece [idea-2, r14] (as it is).": "Back to the van, and your piece (as it is).",
        "Let's add it to idea-2, not idea-7 (idea-7) or resistor R14 (R14, r15).":
            "Let's add it to idea 2, not idea-7 (idea-7) or resistor R14 (R14, r15).",
    }
    got = page.js("""((all) => { const was = state.detail;
        state.detail = { ...was, ideas: [{ id: "idea-2" }], progress: { ...was.progress, review: [{ id: "r14" }] } };
        try { return all.map(cleanForSpeech); } finally { state.detail = was; } })(%s)""" % json.dumps(list(said)))
    assert got == [*said.values()], [x for x in zip(said, got) if said[x[0]] != x[1]]
    assert page.js("cleanForSpeech('Take the second one (idea-2).')") == "Take the second one (idea-2).", "a course has none: it is its own word"
    # What goes along of the words before isn't cut in the middle of a letter (𝑃 is two characters here): half of one can't be sent.
    assert page.js("""(() => { const { queue, spoken } = speech; Object.assign(speech, { queue: [], spoken: "" });
        enqueue("𝑃".repeat(300) + "a", null); enqueue("Next.", null);
        const { previous } = speech.queue[1]; Object.assign(speech, { queue, spoken }); return previous; })()""") == "𝑃" * 300 + "a"
    print("ok  a pause is as long as what was said asks for, and sentences are told apart")


def check_heard_after_speaking(page):
    """What was sent while the tutor was speaking used to be answered on the screen only."""
    page.js("testVoice.seconds = 1.5; testVoice.asked = []")
    say(page, "say a lot")
    page.wait("isAloud()")
    say(page, "one more thing")
    page.wait("state.turn.text === 'one more thing' && !state.busy")
    page.js("testVoice.seconds = 0.2")
    page.wait(READY)
    asked = page.js("testVoice.asked")
    assert "You said: one more thing." in asked and "Tell me more." in asked, asked
    print("ok  the answer to something said over the tutor is spoken")


def check_stop(page):
    # --- while it thinks: nothing is said, and what they say next goes on from there
    said = len(bubbles(page, "learner"))
    say(page, "think about leases")
    page.wait("voiceNow() === 'thinking'")
    shot(page, "thinking")
    page.key("Escape")
    page.wait("!state.busy")
    assert page.js("state.turn.stopping && !state.turn.reply") and not page.js("$('.doing')")
    page.wait(READY)
    say(page, "and about bonds")
    page.wait("state.turn.text === 'think about leases and about bonds' && !state.busy")
    page.wait(IDLE)
    assert bubbles(page, "learner")[said:] == ["think about leases and about bonds"], bubbles(page, "learner")[said:]
    assert bubbles(page, "tutor")[-1] == "I thought about it: think about leases and about bonds.", bubbles(page, "tutor")[-1]
    # --- while it speaks, with the key: the rest isn't said, and the next message tells the tutor where it was cut off
    page.js("testVoice.seconds = 2; testVoice.asked = []")
    page.js("document.activeElement.blur()")
    say(page, "say a lot")
    page.wait("isAloud()")
    shot(page, "speaking")
    page.js("document.activeElement.blur()")
    page.key(" ")
    page.wait(READY)
    assert page.js("state.interruptedAfter") == "First this.", page.js("state.interruptedAfter")
    page.js("testVoice.seconds = 0.2")
    say(page, "carry on")
    page.wait(IDLE)
    import fake_claude

    sent = fake_claude.log[-1]["last"]
    assert 'cut you off while you were saying: \\"First this.\\"' in json.dumps(sent), sent
    # --- a space typed into a message is a space
    page.type("#textInput", "a")
    page.key(" ")
    page.type("#textInput", "b")
    assert page.js("$('#textInput').value") == "a b"
    page.js("$('#textInput').value = ''; document.activeElement.blur()")
    print("ok  Stop works while the tutor thinks and while it speaks")


def check_waited(page):
    """How long it took from their last word to the tutor's first sound is kept with their next message, in the transcript."""
    from tutor import shared

    def waited(words):
        entries = shared.sessions[page.js("state.sessionId")]._entries
        return next(e for e in reversed(entries) if e.get("role") == "learner" and e["text"] == words).get("waited")

    def heard(words, delay=40):
        page.js(f"testVoice.delay = {delay}; audioCache.clear()")
        hear(page, words)
        page.wait(f"state.turn.text === {json.dumps(words)} && state.turn.reply && {READY}")

    heard("that is what I meant", delay=1200)  # (0.4 s until it is sent, and 1.2 s for the voice)
    heard("so it is a debit")
    first = waited("so it is a debit")
    assert first and 1.6 <= first < 6, first
    # They go on before the reply is heard: the reply to the whole of it follows the same one as before.
    page.js("testVoice.delay = 3000; audioCache.clear()")
    hear(page, "and the other side")
    page.wait("state.turn.text === 'and the other side' && state.turn.reply && !state.busy")
    second = page.js("state.turn.waitedBefore")
    page.js("testVoice.delay = 40; audioCache.clear()")
    hear(page, "is a credit")
    page.wait(f"state.turn.text === 'and the other side is a credit' && state.turn.reply && {READY}")
    assert second and waited("and the other side is a credit") == second, (second, waited("and the other side is a credit"))
    # A message that was typed has no last word, and a wait with a pause in it says nothing about the tutor.
    say(page, "this is typed")
    page.wait(f"state.turn.text === 'this is typed' && state.turn.reply && {READY}")
    assert waited("this is typed")
    page.js("testVoice.delay = 3000; audioCache.clear()")
    hear(page, "one more")
    page.wait("state.turn.text === 'one more' && state.turn.reply && !state.busy")
    assert waited("one more") is None, waited("one more")
    page.click("#pauseBtn")
    page.wait("state.paused && !state.pausing")
    page.js("testVoice.delay = 40; audioCache.clear()")
    page.click("#pauseBtn")
    page.wait("isAloud()")
    page.wait(READY)
    heard("and that is all")
    assert waited("and that is all") is None, waited("and that is all")
    print("ok  how long they waited for the tutor's first sound goes with their next message")


def check_shown_as_said(page):
    """A reply comes on show a sentence at a time, as it is said; what isn't going to be said is there at once."""
    page.js("testVoice.seconds = 0.6; audioCache.clear()")
    shown = "[...document.querySelectorAll('#transcript .bubble.tutor .words')].at(-1).textContent.trim()"
    say(page, "say a lot")
    page.wait("speech.current?.at && speech.current.text === 'First this.'")
    assert page.js(shown) == "First this.", page.js(shown)
    page.wait("speech.current?.at && speech.current.text === 'Then that.'")
    assert page.js(shown) == "First this. Then that.", page.js(shown)
    page.js("document.activeElement.blur()")
    page.key(" ")
    page.wait("!isSpeaking()")
    assert page.js(shown).endswith("What do you make of it?"), "once it is stopped, all of it can be read"
    page.wait(IDLE)
    # The voice keeps them waiting: what there is of the reply can be read meanwhile.
    page.js("testVoice.delay = 4000; audioCache.clear()")
    say(page, "say a lot")
    page.wait("speech.current")
    assert page.js(shown) == "First this.", page.js(shown)
    page.wait(f"{shown}.endsWith('What do you make of it?')", 5)
    assert page.js("speech.current.text") == "First this."
    page.js("testVoice.delay = 40; stopSpeaking()")
    # Somebody who would rather read ahead can have it all at once.
    page.js("$('#aheadInput').click()")
    say(page, "say a lot")
    page.wait("speech.current?.at && speech.current.text === 'First this.'")
    page.wait(f"!state.busy && {shown}.endsWith('What do you make of it?')")
    assert page.js("isSpeaking()")
    page.js("$('#aheadInput').click(); stopSpeaking(); testVoice.seconds = 0.2; audioCache.clear()")
    print("ok  a reply comes on show as it is said, and all of it once it is stopped, if the voice is late, or if they want it so")


def check_braces(page):
    page.js("""testVoice.asked = []; window.sawBrace = false;
        new MutationObserver(() => { if (/[{}]/.test($("#transcript").textContent)) sawBrace = true; })
          .observe($("#transcript"), { childList: true, subtree: true, characterData: true });""")
    say(page, "point at it")
    page.wait("state.turn.text === 'point at it' && !state.busy")
    page.wait(IDLE)
    assert bubbles(page, "tutor")[-1] == "Look at Sales discounts on the board. Dr. Cash is a debit, e.g. here. What goes with 240?"
    assert not page.js("sawBrace"), "a brace was shown for a moment"
    assert page.js("testVoice.asked") == ["Look at Sales discounts on the board.", "Dr. Cash is a debit, e.g. here.", "What goes with 240?"]
    print("ok  the braces round what the tutor points at are neither shown nor said")


def check_headphones(page):
    page.js("settings.bargeIn = true; testVoice.seconds = 3")
    say(page, "say a lot")
    page.wait("isAloud() && !!testMic.rec")
    page.js("testMic.hear('yeah', true)")
    page.wait("volume.gain.value < 0.6")
    assert page.js("isAloud()"), "a murmur doesn't stop the tutor"
    page.wait("!listen.heard && volume.gain.value > 0.9")
    assert page.js("isAloud() && !$('.draft') && !state.waiting") and bubbles(page, "learner")[-1] == "say a lot"
    page.wait("!!testMic.rec && !testMic.rec.closingAt")
    page.js("testMic.hear('yeah but why')")
    page.wait("!isSpeaking()")
    page.js("testVoice.seconds = 0.2; testMic.hear('yeah but why is that', true)")
    page.wait("state.turn.text === 'yeah but why is that' && !state.busy")
    page.wait(IDLE)
    page.js("settings.bargeIn = false; syncRecognition()")
    print('ok  with headphones on, "yeah" only lowers the tutor\'s voice for a moment, and a question stops it')


def check_silence(page):
    """The tutor only listened; then nothing more came. (15 s of silence, here a third of one.)"""
    page.js("""window.realTimeout = setTimeout;
        window.setTimeout = (f, ms, ...a) => realTimeout(f, ms === 15000 ? 300 : ms, ...a);""")
    page.wait(READY)
    page.js("window.realQuiet = settings.thinkMs; settings.thinkMs = 400")
    said, replies = len(bubbles(page, "learner")), len(bubbles(page, "tutor"))
    hear(page, "I'm reading the question")
    page.wait("state.listening === 1")
    page.wait("state.turn.kind === 'quiet' && !state.busy")
    page.wait(IDLE)
    assert bubbles(page, "tutor")[replies:] == ["Shall I give you a first step?"], bubbles(page, "tutor")[replies:]
    assert len(bubbles(page, "learner")) == said + 1
    # They go on before they have heard that: it is taken back, and what they said before stands.
    page.wait(READY)
    hear(page, "reading the second one")
    page.wait("state.listening === 1 && !state.busy")
    page.js("testVoice.delay = 1500; audioCache.clear()")
    page.wait("state.turn.kind === 'quiet' && !state.busy")
    page.js("testMic.hear('it is the cash basis', true)")
    page.wait("state.turn.text === 'it is the cash basis'")
    page.js("testVoice.delay = 40")
    page.wait(IDLE)
    assert bubbles(page, "learner")[said:] == ["I'm reading the question", "reading the second one", "it is the cash basis"]
    assert bubbles(page, "tutor")[replies:] == ["Shall I give you a first step?", "You said: it is the cash basis. Tell me more."]
    page.js("window.setTimeout = realTimeout; settings.thinkMs = realQuiet")
    print("ok  after a while of silence the tutor is told, and what it says is taken back if they go on")


def check_unheard(page):
    """The recognizer notices a voice and makes no words of it: another takes over, and they are told that something is lost."""
    page.wait(READY)
    page.js("window.realNote = note; window.notes = 0; note = () => notes++")
    for again in (False, True):
        page.wait("voiceNow() === 'listening' && testMic.rec?.readyAt")
        starts = page.js("listen.deafAt -= 40000; testMic.rec.onspeechstart(); testMic.rec.voiceAt -= 3000; testMic.starts")
        page.wait(f"testMic.starts > {starts} && $('#stateLabel').textContent === 'A voice, but no words came'")
        lost = page.js("[...document.querySelectorAll('.notice .say')].some((n) => n.textContent.includes('may be lost'))")
        assert lost == again and page.js("notes") == (2 if again else 0), "once may be a cough; twice is said aloud"
    shot(page, "no-words-came")
    page.js("note = realNote; listen.deafAt = -Infinity; updateVoiceUI(); $('#notices').replaceChildren()")
    assert page.js("$('#stateLabel').textContent") == "Listening"
    # One that hears nothing at all and isn't ended by the browser either has gone deaf.
    starts = page.js("testMic.rec.readyAt -= 21000; testMic.starts")
    page.wait(f"testMic.starts > {starts}")
    print("ok  a voice without words is noticed: the learner is told, and another recognizer takes over")


def check_paused_by_tutor(page):
    said = len(bubbles(page, "learner"))
    page.js("addAttachments([new File(['Account,Debit'], 'ledger.csv', { type: 'text/csv' })])")
    page.wait(f"attach.items[0]?.status === 'ready' && {READY}")
    hear(page, "Dinner is ready, that wasn't for you")
    page.wait("state.paused && $('.pause-card') && !testMic.rec")
    page.wait(f"testVoice.asked.at(-1) === {json.dumps(PAUSED)} && !isSpeaking()")
    assert len(bubbles(page, "learner")) == said and page.js("voiceNow()") == "paused"
    shot(page, "paused-overheard")
    assert page.js("$('#attachTray').textContent") == "ledger.csv×", "their file went along with it, and isn't lost"
    # They meant it after all.
    press(page, "I was talking to you")
    page.wait("!state.paused && state.turn.text.startsWith('I was talking to you') && !state.busy")
    page.wait(READY)
    assert page.js("!$('.pause-card')") and bubbles(page, "tutor")[-1] == "Sorry. Go on."
    assert bubbles(page, "learner")[-1] == "I was talking to you: Dinner is ready, that wasn't for you", bubbles(page, "learner")[-1]
    assert page.js("[...document.querySelectorAll('.bubble.learner')].at(-1).querySelector('.file-chip')?.textContent") == "ledger.csv"


PAUSED = "I've paused. That didn't sound meant for me."


def check_pause_is_said(page):
    """Somebody who isn't looking would talk on to nobody. So a pause that isn't theirs is said, as long as they need to hear it."""
    page.js("audioCache.clear(); testVoice.seconds = 5; pausedItself()")
    page.wait("state.paused && !state.pausing && isAloud()")
    assert page.js("speech.current.text") == PAUSED and not page.js("!!testMic.rec")
    assert page.js("setPaused(false); isSpeaking()") is False, "going on cuts it short"
    page.js("testVoice.seconds = 0.3; audioCache.clear()")
    page.wait(f"!state.paused && !state.pausing && {READY}")
    page.js("tts.available = false; pausedItself()")
    page.wait("$('#spoken').textContent.startsWith('Paused, with the mic off')")
    page.js("tts.available = true; $('#spoken').textContent = ''; setPaused(false)")
    page.wait(f"!state.paused && !state.pausing && {READY}")
    print("ok  a pause that the learner didn't make is said aloud, or is there for a screen reader")


def press(page, words):
    page.js(f"[...document.querySelectorAll('.pause-card button')].find((b) => b.textContent === {json.dumps(words)}).click()")


def server_has(page):
    return page.js("api(`/api/sessions/${state.sessionId}?page=${PAGE}`).then((s) => s.history.filter((h) => h.kind === 'learner').map((h) => h.text))")


def check_overheard_for_a_while(page):
    """People in the room talk on, and it is a few messages before the tutor sees that they aren't for it: they all go."""
    said = bubbles(page, "learner")
    page.js("""window.told = []; window.otherWindow = new BroadcastChannel("tutor-session"); otherWindow.onmessage = ({ data }) => told.push(data)""")
    first = ["are you reading the paper", "I was reading a letter from the bank"]
    for words in first:
        say(page, words)
        page.wait(f"state.turn.text === {json.dumps(words)} && {READY}")
    say(page, "dinner is ready, none of that was for you")
    page.wait("state.paused && $('.pause-card') && !state.busy")
    assert bubbles(page, "learner") == server_has(page) == said, (bubbles(page, "learner"), server_has(page))
    assert "The last 3 things it heard weren't kept." in page.js("$('.pause-card').textContent"), page.js("$('.pause-card').textContent")
    assert page.js("told.length === 1 && told[0].gone.length === 3 && told[0].from === state.sessionId"), page.js("told")
    shot(page, "paused-overheard-3")
    # It was somebody thinking aloud after all: as long as the card is there, all of it can be said again.
    press(page, "I was talking to you")
    again = f"I was talking to you: {' '.join(first)} dinner is ready, none of that was for you"
    page.wait(f"!state.paused && state.turn.text === {json.dumps(again)} && {READY}")
    assert bubbles(page, "learner") == server_has(page) == [*said, again], bubbles(page, "learner")
    # The connection breaks, and they go on: before the page could hear that it was all thrown away, or right after it has.
    for told in (False, True):
        said = bubbles(page, "learner")
        for words in first:
            say(page, words)
            page.wait(f"state.turn.text === {json.dumps(words)} && {READY}")
        page.js(f"testNet.cutAfter = {json.dumps('paused' if told else 1)}; "
                "window.goes = setInterval(() => { if (state.turn?.lost) testNet.down = '/turn$'; }, 5)")
        say(page, "mind the dog, none of that was for you")
        page.wait("state.turn.lost && testNet.down")
        assert page.js("!!$('.pause-card')") == told
        page.wait("api(`/api/sessions/${state.sessionId}?page=${PAGE}`).then((s) => !s.busy && s.clock.paused)")
        page.js("clearInterval(goes); testNet.down = ''")
        say(page, "I think about leases")
        page.wait(f"state.turn.text.endsWith('think about leases') && !state.paused && {IDLE}")
        now = page.js("state.turn.text")
        assert bubbles(page, "learner") == server_has(page) == [*said, now], (bubbles(page, "learner"), server_has(page), now)
        assert told == (now == "I think about leases"), "what the page has said to be gone doesn't come back"
        if not told:
            assert page.js("[...document.querySelectorAll('.bubble.note')].at(-1).textContent").startswith(
                "Some of what the tutor heard before this wasn't kept")
            shot(page, "gone-on")
    print("ok  what wasn't meant for the tutor goes, all of it, from the page and the conversation, and can be said again")


def check_break(page):
    hear(page, "I need a break")
    page.wait("state.paused && $('.pause-card') && testVoice.asked.at(-1) === 'Take your time.'")
    assert bubbles(page, "learner")[-1] == "I need a break"
    page.click(".pause-card button")
    page.wait(f"!state.paused && !$('.pause-card') && {READY}")
    print("ok  the tutor can pause the session, for what isn't meant for it and for a break")


def check_hold_to_talk(page):
    page.js("settings.mode = 'ptt'; listen.on = false; syncRecognition()")
    page.wait("voiceNow() === 'ready' && !testMic.rec")
    page.js("document.activeElement.blur()")
    page.send("Input.dispatchKeyEvent", type="keyDown", key=" ", code="Space", windowsVirtualKeyCode=32)
    page.wait("!!testMic.rec && voiceNow() === 'hearing'")
    page.js("testMic.hear('it is held', true)")
    page.send("Input.dispatchKeyEvent", type="keyUp", key=" ", code="Space", windowsVirtualKeyCode=32)
    page.wait("state.turn.text === 'it is held' && !state.busy")
    page.wait(IDLE)
    # Repeat while the key is held: the tutor would hear itself, so it waits.
    page.send("Input.dispatchKeyEvent", type="keyDown", key=" ", code="Space", windowsVirtualKeyCode=32)
    page.wait("!!testMic.rec && voiceNow() === 'hearing'")
    page.js("audioCache.clear(); testVoice.seconds = 1; $('#repeatBtn').click()")
    page.wait("speech.current?.audio?.done")
    assert not page.js("isAloud()")
    page.send("Input.dispatchKeyEvent", type="keyUp", key=" ", code="Space", windowsVirtualKeyCode=32)
    page.wait("isAloud() && !testMic.rec")
    page.js("testVoice.seconds = 0.3; audioCache.clear(); stopSpeaking()")
    page.wait(IDLE)
    page.js("settings.mode = 'handsfree'; listen.on = true; syncRecognition()")
    page.wait(READY)
    print("ok  holding Space to talk sends what was said on letting go")


def check_voice_fails(page):
    page.js("testVoice.refuse = { status: 429, detail: 'The voice is busy.' }")
    say(page, "say a lot")
    page.wait("state.turn.text === 'say a lot' && !state.busy")
    page.wait(IDLE)
    assert page.js("state.turn.heard")
    page.wait("[...document.querySelectorAll('.notice')].some((n) => n.textContent.includes('The voice is busy.'))")
    said = len(bubbles(page, "learner"))
    say(page, "and this")
    page.wait("state.turn.text === 'and this' && !state.busy")
    assert len(bubbles(page, "learner")) == said + 1, "a reply that was only shown has been read: the next message is one of its own"
    page.wait(IDLE)
    page.js("testVoice.refuse = null; tts.failedUntil = 0")
    page.errors.clear()  # (the browser notes every refused request)
    print("ok  without its voice the tutor's replies are shown, and the conversation goes on")


if __name__ == "__main__":
    with open_page() as page:
        scripts()
        page.send("Emulation.setFocusEmulationEnabled", enabled=True)
        page.js("settings.silenceMs = 400; showView('session')")
        page.click("#startBtn")
        page.wait(READY)
        for check in (check_rules, check_heard_after_speaking, check_stop, check_waited, check_shown_as_said, check_braces,
                      check_headphones, check_silence, check_unheard, check_paused_by_tutor, check_overheard_for_a_while,
                      check_pause_is_said, check_break, check_hold_to_talk, check_voice_fails):
            check(page)
    print("All talking checks passed.")
