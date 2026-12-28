"""Check the page itself, in a real (headless) browser: talking, listening, the whiteboard and the tabs. (How the app is
run for it: page_app.py.) Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\page_test.py [folder for screenshots]
"""

import time

from page_app import BUBBLES, IDLE, URL, bubbles, open_page, say, shot


def check_session(page):
    page.click('.tab[data-view="session"]')
    page.click("#startBtn")
    # (looked at in the same moment; a mic that has been shut takes a few milliseconds to close)
    page.wait("state.sessionId && speech.begun && (window.micThen = !!testMic.rec && !testMic.rec.closingAt, true)")
    assert not page.js("micThen"), "the mic is shut while the tutor talks"
    page.wait(f"{IDLE} && testMic.rec")
    print("ok  a session starts: the tutor speaks, then the mic opens")

    # --- a board: heard while it is still being written, and it grows on the page
    page.js("testVoice.asked = []")
    say(page, "draw slowly")
    page.wait("speech.begun")
    assert page.js("state.busy"), "the tutor speaks before the board is finished"
    page.wait("$('.board-part.writing') && $('.board-part.writing').children.length > 1")
    first = page.js("$('.board-part').firstElementChild.outerHTML")
    page.js("window.firstBlock = $('.board-part').firstElementChild")
    page.wait("state.busy && !isSpeaking() && testMic.rec")  # the words are over: the mic needn't wait for the board
    shot(page, "board-being-written")
    page.wait("!state.busy")
    assert page.js("$('.board-part').firstElementChild === firstBlock"), f"what was already there was drawn again: {first[:80]}"
    assert page.js("!$('.writing') && !$('.drafting') && state.boards.length === 1 && state.boards[0].parts.length === 1")
    assert page.js("$('#boardTitle').textContent") == "Every drawing" and page.js("!!$('.tacct') && !!$('.tl') && !!$('.chart-svg')")
    assert page.js("testVoice.asked.join(' ')") == "This is every drawing there is. What is missing from the entry?"
    shot(page, "every-drawing")
    print("ok  the tutor speaks while it draws, the board grows in place, and the mic opens when the words are over")

    # --- a second part below the first
    say(page, "add to it")
    page.wait(f"{IDLE} && state.boards[0].parts.length === 2")
    top = page.js("(() => { const b = $('#board').getBoundingClientRect(), p = $('.board-part:last-child').getBoundingClientRect(); return p.top - b.top; })()")
    assert 0 <= top < page.js("$('#board').clientHeight"), f"what was added is in view ({top})"
    print("ok  what the tutor adds below comes into view")


def check_talking(page):
    # --- they hadn't finished: the reply to the first half is never heard, and the whole is answered
    page.wait(f"{IDLE} && testMic.rec")
    said, replies = len(bubbles(page, "learner")), len(bubbles(page, "tutor"))
    page.js("testVoice.delay = 1500; testVoice.asked = []; testMic.hear('I think it is', true)")
    page.wait("state.busy || state.turn.text === 'I think it is'")
    page.js("testMic.hear('the cash')")
    page.wait("speech.held")
    page.js("testMic.hear('the cash basis', true)")
    page.wait("state.turn.text === 'I think it is the cash basis'")
    page.js("testVoice.delay = 40")
    page.wait(f"{IDLE} && !speech.held")
    learner, tutor = bubbles(page, "learner"), bubbles(page, "tutor")
    assert learner[said:] == ["I think it is the cash basis"], learner[said:]
    assert tutor[replies:] == ["You said: I think it is the cash basis. Tell me more."], tutor[replies:]
    print("ok  going on talking before the reply is heard: one message, one answer to all of it")

    # --- "um" is somebody thinking
    page.wait("testMic.rec")
    page.js("testMic.hear('Um', true)")
    time.sleep(1.2)
    assert len(bubbles(page, "learner")) == said + 1 and page.js(f"{IDLE} && !!testMic.rec")
    print('ok  "um" on its own isn\'t sent')

    # --- typed while the reply is being heard: that cuts the tutor off, as before
    page.js("testVoice.seconds = 3")
    say(page, "tell me something")
    page.wait("speech.begun")
    say(page, "stop there")
    page.wait("state.turn.text === 'stop there' && !state.busy")
    page.js("stopSpeaking(); testVoice.seconds = 0.3")
    assert bubbles(page, "learner")[-2:] == ["tell me something", "stop there"]
    print("ok  a message over a reply being heard still cuts it off")


def check_choices(page):
    page.wait(IDLE)
    say(page, "quiz")
    page.wait(f"{IDLE} && $('button.choice')")
    page.js("testVoice.delay = 800; testMic.hear('it must be')")
    page.js("""(() => { const b = $('button.choice[data-choice="B"]'); b.click(); b.click(); })()""")
    page.wait(IDLE)
    page.js("testVoice.delay = 40")
    last = bubbles(page, "learner")[-1]
    assert last == "I'll go with B: Cash basis. it must be", last
    assert page.js("""$('button.choice[data-choice="B"]').classList.contains('picked')""")
    say(page, "journal")
    page.wait(f"{IDLE} && $('#boardTitle').textContent === 'Question 12'")
    page.click("#boardPrev")
    assert page.js("""$('button.choice[data-choice="B"]').classList.contains('picked') && $('button.choice[data-choice="A"]').disabled""")
    page.click("#boardNext")
    print("ok  a tapped answer goes once, with what was being said; earlier questions are kept, but closed")


def check_reload(page):
    before = page.js(BUBBLES)
    boards = page.js("state.boards.map(b => [b.title, b.parts.length])")
    page.goto(URL)
    page.wait("state.sessionId && document.querySelectorAll('.bubble').length > 4")
    after = page.js(BUBBLES)
    assert [b for b in after if b[0] != "note"] == [b for b in before if b[0] != "note"], after
    assert page.js("state.boards.map(b => [b.title, b.parts.length])") == boards
    print("ok  a reload brings the conversation and the boards back")


def check_views(page):
    for width, height, touch in ((1280, 800, False), (390, 844, True)):
        page.size(width, height, touch)
        for view in ("plan", "calendar", "progress", "materials", "session"):
            page.js(f"showView('{view}')")
            time.sleep(0.25)
            wide = page.js("document.documentElement.scrollWidth - innerWidth")
            assert wide <= 0, f"the {view} view is {wide}px too wide at {width}px"
            shot(page, f"{view}-{width}")
    page.size(1280, 800)
    print("ok  every tab opens, on a wide screen and on a phone's, with nothing hanging over the edge")


def check_end(page):
    page.js("showView('session')")
    page.click("#endBtn")
    page.click("#endDlg button[value=end]")
    page.wait("state.ended && !state.busy && $('.recap')")
    assert page.js("$('.recap h3').textContent").startswith("Session ended"), page.js("$('.recap').textContent")
    print("ok  the session ends")


if __name__ == "__main__":
    with open_page() as page:
        for check in (check_session, check_talking, check_choices, check_reload, check_views, check_end):
            check(page)
    print("All page checks passed.")
