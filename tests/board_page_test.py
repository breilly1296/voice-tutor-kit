"""The whiteboard on the page, in a real (headless) browser: what the tutor writes is always seen, questions are answered on the
board itself, the tutor can point at things on it, earlier boards are a key away, a phone has room for it, and nothing on it is
lost. (How the drawings themselves come out: board_look_test.py.) Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\board_page_test.py [folder for screenshots]
"""

import json
import time

from page_app import IDLE, bubbles, open_page, say, shot

import fake_claude  # noqa: E402 - (page_app has put this folder where it is found)


# ---------------------------------------------------------------- what the tutor puts on the board, by what the learner says


def block(kind: str, data) -> str:
    return f"```{kind}\n{data if isinstance(data, str) else json.dumps(data)}\n```"


def on_board(words: str, *calls: dict, stop: str = "tool_use", pace: float = 0) -> None:
    """From now on the tutor answers these words with these calls of show_on_board."""
    calls = [{"say": "Look at the board.", **c} for c in calls]
    fake_claude.script[words] = lambda said, n: (
        [fake_claude.THINKING, *(fake_claude.tool("show_on_board", c, f"toolu_{n}_{i}") for i, c in enumerate(calls))], stop, pace)


def tutor_says(words: str, reply: str) -> None:
    fake_claude.script[words] = lambda said, n: ([fake_claude.THINKING, fake_claude.text(reply)], "end_turn", 0)


DAYS = "\n\n".join(f"**Day {d}.** Northwind Repairs counts the parts on shelf {d} and writes down what is there."
                   for d in range(1, 31))
RULE = block("rule", "Pay within **10 days** and take 2% off the bill.")
TRAP = block("trap", "The 2% is of the bill, not of what is still owed.")
ENTRY = {"date": "Jan 14", "lines": [["Cash", "?", None], ["Sales discounts", "?", None], ["Accounts receivable", None, 12000]]}
PAYMENT = ("Thayer Co. owes **$12,000** on terms 2/10, n/30 and pays on day 9.\n\n" + block("entry", ENTRY)
           + "\n\nThe discount is ?[taken off the bill|added to the bill].")
STEPS = ["Count the parts", "Post what is owed", "Draw up the trial balance", "Close the books"]
ORDER = "Now the end of the month.\n\n" + block("order", {"title": "Closing the month", "items": STEPS})
BASIS = ("Which basis records revenue when the cash comes in?\n\n"
         + block("choices", "A. Accrual basis\nB. Cash basis\nC. Modified accrual"))

tutor_says("On the board: ", "You wrote that down. Why?")  # (what comes when they answer on it)
tutor_says("On the earlier board", "Back to that one, then. Why?")
on_board("the thirty days", {"title": "Thirty days", "content": DAYS})
on_board("the rule", {"mode": "append", "content": RULE})
on_board("the trap", {"mode": "append", "content": TRAP})
on_board("the payment", {"title": "The payment on day 9", "content": PAYMENT})
on_board("the month", {"title": "The end of the month", "content": ORDER})
on_board("which basis", {"title": "Cash or accrual", "content": BASIS})
on_board("which and how much", {"title": "Which and how much", "content": BASIS + "\n\nThe bill was $?."})
on_board("a note below", {"mode": "append", "content": "A note about the terms, below the entry."})
on_board("read this", {"title": "To read", "content": "Nothing to answer here."})
on_board("two sums", {"title": "Two sums", "content": "Rent = ?\n\nWages = ?"})


# ---------------------------------------------------------------- what the learner does


def ask(page, words: str, writes: bool = True, alone: bool = False) -> None:
    """The learner says something, and the reply to it has come and been heard. writes: with something on the board. alone: what
    they have put on the board and not sent isn't told along with it."""
    before = page.js("wb.calls.length")
    if alone:
        page.js(f"sendMessage({json.dumps(words)}, {{ via: 'board' }})")
    else:
        say(page, words)
    page.wait(f"state.turn.text.includes({json.dumps(words)}) && {IDLE} && wb.calls.length >= {before + writes}")
    settled(page)


def settled(page) -> None:
    """Until the board has stopped scrolling."""
    page.wait("""(async () => {
        const b = $("#board");
        for (let at = -1, still = 0; still < 6; still = at === b.scrollTop ? still + 1 : 0) {
          at = b.scrollTop;
          await new Promise((r) => setTimeout(r, 25));
        }
        return true; })()""")


def middle(page, selector: str) -> list:
    return page.js(f"""(() => {{ const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
        return [r.x + r.width / 2, r.y + r.height / 2]; }})()""")


def wheel(page, down: int) -> None:
    x, y = middle(page, "#board")
    page.send("Input.dispatchMouseEvent", type="mouseWheel", x=x, y=y, deltaX=0, deltaY=down)
    time.sleep(0.1)
    settled(page)


def press(page, key: str) -> None:
    """A key pressed while no text box has the focus."""
    page.js("document.activeElement.blur()")
    page.key(key)


def check(page, words: str = "On the board") -> None:
    """Check is pressed, and the answer to that has come."""
    page.click(".board-check button")
    page.wait(f"state.turn.text.startsWith({json.dumps(words)}) && {IDLE}")


def drag(page, from_: str, to: str, touch: bool = False) -> None:
    """Takes hold of one thing, moves it to the middle of the other, and lets go."""
    (x, y), (_, end) = middle(page, from_), middle(page, to)
    ways = [y + (end - y) * k / 8 for k in range(1, 9)]
    ways.append(end + (4 if end > y else -4))
    if touch:
        page.send("Input.dispatchTouchEvent", type="touchStart", touchPoints=[{"x": x, "y": y}])
        for way in ways:
            page.send("Input.dispatchTouchEvent", type="touchMove", touchPoints=[{"x": x, "y": way}])
            time.sleep(0.03)
        page.send("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
    else:
        page.send("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", clickCount=1)
        for way in ways:
            page.send("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=way, button="left", buttons=1)
            time.sleep(0.03)
        page.send("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=ways[-1], button="left", clickCount=1)
    time.sleep(0.1)


def from_list(page, words: str) -> None:
    """Presses the button with these words in the list of boards."""
    page.click("#boardListBtn")
    page.js(f"[...document.querySelectorAll('#boardList button')].find((b) => b.textContent.includes({json.dumps(words)})).click()")


# ---------------------------------------------------------------- what the page shows


def shown(page, selector: str) -> bool:
    return page.js(f"!!document.querySelector({json.dumps(selector)})?.getClientRects().length")


def each(page, selector: str, what: str) -> list:
    """Something of each of these elements: what is a function in the page's language."""
    return page.js(f"[...document.querySelectorAll({json.dumps(selector)})].map({what})")


def place(page, selector: str) -> dict:
    """Where something is, from the top of what the board has in view."""
    return page.js(f"""(() => {{
        const r = document.querySelector({json.dumps(selector)}).getBoundingClientRect();
        const b = $("#board"), top = b.getBoundingClientRect().top;
        return {{ top: r.top - top, bottom: r.bottom - top, view: b.clientHeight, at: b.scrollTop }}; }})()""")


def scrolled(page) -> float:
    return page.js("$('#board').scrollTop")


def title(page) -> str:
    return page.js("$('#boardTitle').textContent")


def boards(page) -> list:
    return page.js("state.boards.map((b) => [b.title, b.parts.length])")


def fields(page) -> list:
    return each(page, "#board [data-box]", "(f) => [f.value, f.disabled]")


def lines(page) -> list:
    """The steps to put in order, as they stand."""
    return each(page, ".od-l", "(l) => l.children[1].textContent")


def beside_check(page) -> str:
    return page.js("$('.board-check span').textContent")


def news(page) -> str:
    """What a screen reader is told."""
    return page.js("$('#boardNews').textContent")


def said(page) -> str:
    return bubbles(page, "learner")[-1]


# ---------------------------------------------------------------- 1. what the tutor writes is always seen


def check_seen(page) -> None:
    ask(page, "the thirty days")
    first = place(page, ".board-part")
    assert first["at"] == 0 and page.js("$('#board').scrollHeight") > 1.5 * first["view"], first
    ask(page, "the rule")
    added = place(page, ".board-part:last-child")
    assert added["top"] > 0 and abs(added["view"] - added["bottom"]) <= 10, f"in view, and no further than it takes: {added}"
    assert each(page, ".board-part", "(p) => p.classList.contains('fresh')") == [False, True]
    shot(page, "added")
    tutor_says("I see", "Good. Why ten days?")
    ask(page, "I see", writes=False)
    assert page.js("!$('.fresh')"), "marked until the next thing happens"
    print("ok  a new board opens at its top; what is added comes into view, no further than it takes, and is marked for a while")

    wheel(page, -5000)
    assert scrolled(page) == 0
    ask(page, "the trap")
    assert scrolled(page) == 0 and shown(page, "#boardNew") and page.js("$('#boardNew').textContent") == "New on the board"
    shot(page, "new-on-the-board")
    page.click("#boardNew")
    settled(page)
    added = place(page, ".board-part:last-child")
    assert 0 < added["top"] and added["bottom"] <= added["view"] and not shown(page, "#boardNew"), added
    print("ok  scrolled away, they aren't pulled along: a button tells of it, and leads there")

    ask(page, "the payment")  # (they are at the end of the last one)
    assert title(page) == "The payment on day 9" and scrolled(page) == 0, "it opens at its top, not as far down as the last one"
    press(page, "[")
    settled(page)
    assert title(page) == "Thirty days" and abs(scrolled(page) - added["at"]) <= 1, "an earlier one opens where it was left"
    ask(page, "read this")
    assert title(page) == "Thirty days" and abs(scrolled(page) - added["at"]) <= 1 and shown(page, "#boardNew")
    page.click("#boardNew")
    assert title(page) == "To read" and not shown(page, "#boardNew")
    print("ok  someone looking at an earlier board stays there, and a press takes them to the new one")

    # A change to the last board: it comes into view, and nothing else on the board is drawn again.
    on_board("a longer list", {"title": "Shelves", "content": DAYS + "\n\nThe last shelf holds ?."})
    on_board("the last shelf", {"mode": "change", "changes": [["The last shelf holds ?.", "The last shelf holds **12** belts."]]})
    ask(page, "a longer list")
    page.js("window.firstPiece = $('.board-part').firstElementChild")
    ask(page, "the last shelf")
    changed = place(page, ".board [data-new]")
    assert 0 < changed["top"] and changed["bottom"] <= changed["view"], changed
    assert each(page, ".board [data-new]", "(n) => n.textContent") == ["The last shelf holds 12 belts."]
    assert page.js("$('.board-part').firstElementChild === firstPiece") and boards(page)[-1] == ["Shelves", 1]
    shot(page, "changed")
    ask(page, "I see", writes=False)
    assert page.js("!$('.board [data-new]')")
    print("ok  a change comes into view with only what is different marked, and the rest of the board stays as it is")

    # All of it written out again for one new value: that is what is marked, comes into view and is told to a screen reader.
    on_board("the list again", {"title": "Shelves", "content": DAYS + "\n\nThe last shelf holds **14** belts."})
    ask(page, "the list again")
    changed = place(page, ".board [data-new]")
    assert 0 < changed["top"] and changed["bottom"] <= changed["view"], changed
    assert each(page, ".board [data-new]", "(n) => n.textContent") == ["The last shelf holds 14 belts."]
    assert news(page) == "The board has changed: The last shelf holds 14 belts.", news(page)
    on_board("that is all", {"title": "The end of the shelves", "mode": "append", "content": "That is all of them."})
    ask(page, "that is all")
    assert title(page) == "Shelves" and boards(page)[-1] == ["Shelves", 2], "it keeps the name they know it by"
    print("ok  on a board that is written out again what is new is marked, and an addition doesn't give the board another name")

    # A board as it is written, to someone who stays with it, and to someone who scrolls while it grows.
    on_board("slowly now", {"mode": "append", "content": DAYS.replace("shelf", "rack")}, pace=0.02)
    say(page, "slowly now")
    page.wait("$('.board-part.writing')?.children.length > 3")
    settled(page)
    growing = place(page, ".board-part.writing")
    assert 0 < growing["top"] < growing["view"], growing
    wheel(page, -400)
    kept = scrolled(page)
    page.wait(IDLE)
    settled(page)
    assert abs(scrolled(page) - kept) <= 1, "it goes on growing below, and they stay where they are"
    wheel(page, 20000)  # (and at the end they are with it again)
    print("ok  the view keeps up with a board being written until they scroll")


# ---------------------------------------------------------------- 2. boxes


def check_boxes(page) -> None:
    ask(page, "the payment")
    assert each(page, "#board [data-box]", "(f) => [f.name, f.inputMode, f.enterKeyHint]") == [
        ["Cash, debit", "decimal", "next"], ["Sales discounts, debit", "decimal", "next"], ["The discount is", "", "send"]]
    # By keyboard alone: from the board to its first box, Enter and Tab to the next, Enter in the last one to send.
    page.js("$('#board').focus()")
    page.key("Tab")
    focused = "document.activeElement.dataset.box"
    assert page.js(focused) == "1", "the first box comes after the board itself"
    page.send("Input.insertText", text="11,760")
    page.key("Enter")
    assert page.js(focused) == "2"
    page.send("Input.insertText", text="240")
    page.key("Tab")
    assert page.js(focused) == "3" and beside_check(page) == "2 of 3 filled in"
    page.key("t")  # (a list box goes to what begins with it)
    page.wait("document.activeElement.value === 'taken off the bill'")
    shot(page, "boxes-filled")
    page.wait("testMic.rec")
    page.js("testMic.hear('since they paid early')")
    page.key("Enter")
    page.wait(f"state.turn.text.startsWith('On the board') && {IDLE}")
    whole = ("On the board: box 1 (Cash, debit) = 11,760; box 2 (Sales discounts, debit) = 240; "
             "box 3 (The discount is) = taken off the bill. since they paid early")
    assert said(page) == whole, said(page)
    assert bubbles(page, "tutor")[-1] == "You wrote that down. Why?", "it went to the tutor"
    assert page.js("!listen.heard && !$('#transcript .draft')"), "and what they were saying isn't sent again"
    assert fields(page) == [["11,760", False], ["240", False], ["taken off the bill", False]]
    assert not shown(page, ".board-check button")
    print("ok  boxes are filled in by keyboard, and go to the tutor together, with what was being said")

    # Changing one afterwards tells only that one.
    count = len(bubbles(page, "learner"))
    page.js("$('#board [data-box=\"2\"]').select()")
    page.type('#board [data-box="2"]', "$240")
    assert shown(page, ".board-check button") and beside_check(page) == "Changed since you sent it"
    page.click(".board-check button")
    page.wait(f"state.turn.text.includes('= $240') && {IDLE}")
    assert said(page) == "On the board: box 2 (Sales discounts, debit) = $240." and len(bubbles(page, "learner")) == count + 1

    # Nothing filled in, then one box: what is empty is told only if Check is pressed.
    on_board("another payment", {"title": "The payment on day 20", "content": PAYMENT.replace("day 9", "day 20")})
    ask(page, "another payment")
    assert shown(page, ".board-check button") and fields(page) == [["", False]] * 3, "a new question starts empty"
    page.click(".board-check button")
    assert beside_check(page) == news(page) == "Fill in a box first."
    assert page.js(focused) == "1" and len(bubbles(page, "learner")) == count + 2
    page.send("Input.insertText", text="12,000")
    page.js("$('#board [data-box=\"3\"]').focus()")
    page.key("Enter")
    page.wait(f"state.turn.text.startsWith('On the board') && {IDLE}")
    assert said(page) == "On the board: box 1 (Cash, debit) = 12,000."
    page.click(".board-check button")
    page.click("#board")
    page.wait(f"state.turn.text.includes('left empty') && {IDLE}")
    assert said(page) == "On the board: box 2 (Sales discounts, debit) = left empty; box 3 (The discount is) = left empty."
    assert beside_check(page) == "Sent. You can still change an answer." and not shown(page, ".board-check button")
    print("ok  only what is new is told, and an empty box only when Check is pressed")

    # Only the newest question is open: the ones before it can be read, with what was answered.
    press(page, "[")
    assert title(page) == "The payment on day 9"
    assert fields(page) == [["11,760", True], ["$240", True], ["taken off the bill", True]], fields(page)
    assert not shown(page, ".board-check")
    shot(page, "an-earlier-question")
    press(page, "]")
    assert fields(page)[0] == ["12,000", False]
    ask(page, "read this")  # nothing to answer on it, but it is newer, and the question has been answered
    press(page, "[")
    assert fields(page)[0] == ["12,000", True]
    print("ok  only the newest question is open; earlier ones show what was answered")

    # One that hasn't been answered stays open under a newer board, and the answer says which board it is about.
    press(page, "]")
    on_board("the terms", {"title": "Terms: 2/10", "content": "Paying late costs ?% a year."})
    ask(page, "the terms")
    ask(page, "read this")
    press(page, "[")
    page.type('#board [data-box="1"]', "37.2")
    page.key("Enter")
    page.wait(f"state.turn.text.startsWith('On the earlier') && {IDLE}")
    assert said(page) == "On the earlier board “Terms: 2/10”: box 1 (Paying late costs) = 37.2.", said(page)
    assert title(page) == "Terms: 2/10" and fields(page) == [["37.2", True]], "they stay there"
    page.js("turnToBoard(state.boards.length - 1)")
    ask(page, "which basis")
    ask(page, "read this")
    press(page, "[")
    page.click('.choice[data-choice="A"]')
    page.wait(f"state.turn.text.startsWith('For ') && {IDLE}")
    assert said(page) == "For “Cash or accrual”: I'll go with A: Accrual basis.", said(page)
    choices = each(page, ".choice", "(c) => [c.classList.contains('picked'), c.disabled]")
    assert choices == [[True, True], [False, True], [False, True]], choices
    print("ok  a question under a newer board can still be answered, and the tutor is told which one it is")

    # A new board comes while they are writing on the one before it: that stays open until the tutor has what stands there.
    page.js("turnToBoard(state.boards.length - 1)")
    ask(page, "two sums")
    page.type('#board [data-box="1"]', "700")
    ask(page, "which basis", alone=True)
    assert title(page) == "Two sums" and beside_check(page) == "1 of 2 filled in"
    check(page, "On the earlier board")
    assert said(page) == "On the earlier board “Two sums”: box 1 (Rent) = 700; box 2 (Wages) = left empty.", said(page)
    page.click("#boardNew")
    ask(page, "two sums")
    page.type('#board [data-box="1"]', "700")
    check(page)
    page.type('#board [data-box="2"]', "900")
    ask(page, "read this", alone=True)
    assert page.js(focused) == "2" and beside_check(page) == "Changed since you sent it", fields(page)
    page.click("#boardNew")
    ask(page, "I see", writes=False)
    assert said(page) == "On the earlier board “Two sums”: box 2 (Wages) = 900. I see", said(page)
    print("ok  what they were writing as a new board came can be sent, and goes along with what they say next")

    # The tutor adds a question to the board: the boxes above that are still empty can be filled in later.
    press(page, "]")
    ask(page, "the payment")
    page.type('#board [data-box="1"]', "11,760")
    page.js("sendBoxes(false)")
    page.wait(f"state.turn.text.startsWith('On the board') && {IDLE}")
    on_board("the fee", {"mode": "append", "content": "The fee is $?."})
    ask(page, "the fee")
    assert fields(page) == [["11,760", True], ["", False], ["", False], ["", False]], fields(page)
    assert beside_check(page) == ""
    page.type('#board [data-box="2"]', "240")
    assert beside_check(page) == "Changed since you sent it"
    check(page)
    assert said(page) == ("On the board: box 2 (Sales discounts, debit) = 240; box 3 (The discount is) = left empty; "
                          "box 4 (The fee is) = left empty."), said(page)
    print("ok  a box still empty can be filled in, whatever has been added below it")

    # A board without a title goes by its first words, and not by all that can be picked in them.
    on_board("untitled", {"content": "The bill went ?[up|down] by $? in May."})
    ask(page, "untitled")
    assert title(page) == "The bill went … by $… in May." and news(page) == f"New board: {title(page)}", news(page)

    # A choice is an answer at once, and what has been written on the same board goes with it.
    ask(page, "which and how much")
    page.type('#board [data-box="1"]', "900")
    page.click('.choice[data-choice="B"]')
    page.wait(f"state.turn.text.startsWith('I') && {IDLE}")
    assert said(page) == "I'll go with B: Cash basis. On the board: box 1 (The bill was) = 900.", said(page)
    assert beside_check(page) == "Sent. You can still change an answer."
    print("ok  a choice takes along what stands in the boxes of its board")

    # Someone typing isn't disturbed: neither the box, nor the place, by what the tutor adds below.
    ask(page, "the payment")
    page.type('#board [data-box="1"]', "11,7")
    page.js("document.activeElement.setSelectionRange(2, 2)")
    typing = "((f) => [f.dataset.box, f.value, f.selectionStart])(document.activeElement)"
    at = scrolled(page)
    ask(page, "a note below", alone=True)
    assert page.js(typing) == ["1", "11,7", 2] and scrolled(page) == at
    # A change to the board numbers and draws it anew: what was typed goes along, and so does the keyboard.
    on_board("one more line", {"mode": "change", "changes": [["Thayer Co. owes", "Net income is ?.\n\nThayer Co. owes"]]})
    ask(page, "one more line", alone=True)
    assert page.js(typing) == ["2", "11,7", 2]
    print("ok  someone typing in a box isn't disturbed by what the tutor writes meanwhile")

    green = "getComputedStyle($('.board-check button')).backgroundColor !== 'rgba(0, 0, 0, 0)'"
    page.click("#pauseBtn")
    page.wait("state.paused && $('#pauseBtn').textContent === 'Resume'")
    assert not page.js(green), "one main button at a time: Resume"
    page.click("#pauseBtn")
    page.wait("!state.paused")
    assert page.js(green)

    # Someone who writes and talks on needs no Check: it goes along with their words, once. And as long as they type, a pause
    # in what they say doesn't end it.
    page.js("for (const f of document.querySelectorAll('#board [data-box]')) { f.value = ''; f.dispatchEvent(new Event('input', { bubbles: true })); }")
    on_board("a third payment", {"title": "The payment on day 5", "content": PAYMENT.replace("day 9", "day 5")})
    ask(page, "a third payment")
    page.wait("testMic.rec")
    before = page.js("settings.silenceMs")
    early = page.js("""(async () => {
        settings.silenceMs = 400;
        const turn = state.turn, box = $('#board [data-box="1"]');
        box.focus();
        testMic.hear("so that makes");
        for (let i = 0; i < 12; i++) {
          await new Promise((r) => setTimeout(r, 100));
          box.value = "11,760".slice(0, i + 1);
          box.dispatchEvent(new Event("input", { bubbles: true }));
        }
        return state.turn !== turn;
    })()""")
    assert not early, "sent while they were still writing"
    page.wait(f"state.turn.text.startsWith('On the board') && {IDLE}")
    assert said(page) == "On the board: box 1 (Cash, debit) = 11,760. so that makes", said(page)
    assert page.js(focused) == "1" and beside_check(page) == "1 of 3 filled in", "they can write on"
    page.js(f"document.activeElement.blur(); settings.silenceMs = {before}; testMic.hear('and the rest is the discount')")
    page.wait(f"state.turn.text.endsWith('discount') && {IDLE}")
    assert said(page) == "and the rest is the discount", said(page)
    # So does what they wrote above the last question of its board, if they have turned to another board since.
    ask(page, "the fee")
    page.type('#board [data-box="2"]', "240")
    press(page, "[")
    ask(page, "I see", writes=False)
    assert said(page) == "On the board: box 2 (Sales discounts, debit) = 240. I see", said(page)
    press(page, "]")
    print("ok  what they have written goes along with what they say next, and a pause isn't over while they write")

    # It went along with what somebody else in the room said, and that is thrown away: the tutor has yet to be told of it.
    ask(page, "a third payment")
    page.type('#board [data-box="1"]', "11,760")
    ask(page, "so that makes", writes=False)
    call = lambda name, **given: lambda said, n: ([fake_claude.THINKING, fake_claude.tool(name, given, f"toolu_{n}")], "tool_use", 0)
    fake_claude.script = {"a letter from the bank": call("keep_listening"),
                          "not for you": call("pause_session", why="not meant for me", messages=2), **fake_claude.script}
    page.type('#board [data-box="2"]', "240")
    say(page, "a letter from the bank")
    page.wait(f"state.turn.text.endsWith('from the bank') && {IDLE}")
    assert said(page) == "On the board: box 2 (Sales discounts, debit) = 240. a letter from the bank", said(page)
    say(page, "that was not for you")
    page.wait("state.paused && $('.pause-card') && !state.busy")
    assert fields(page)[1] == ["240", False] and beside_check(page) == "Changed since you sent it", beside_check(page)
    assert '"240"' in page.js("localStorage.getItem(BOARD_LEFT)"), "a phone may close the page while it is paused, without a word"
    say(page, "and on we go")
    page.wait(f"state.turn.text.endsWith('on we go') && {IDLE}")
    assert said(page) == "On the board: box 2 (Sales discounts, debit) = 240. and on we go", said(page)
    # The same, and they were talking to the tutor: what they said is said again, with what stands on the board by now, once.
    fake_claude.script = {"i was talking to you": lambda said, n: ([fake_claude.THINKING, fake_claude.text("Go on.")], "end_turn", 0),
                          **fake_claude.script}
    for amount, since in (("250", ""), ("260", "270")):
        write = lambda value: (page.js("$('#board [data-box=\"2\"]').select()"), page.type('#board [data-box="2"]', value))
        write(amount)
        say(page, "mind the step, that was not for you")
        page.wait("state.paused && $('.pause-card') && !state.busy")
        if since:
            write(since)
        page.click(".pause-card button:last-child")
        page.wait(f"!state.paused && state.turn.text.includes('I was talking to you') && {IDLE}")
        assert said(page) == (f"On the board: box 2 (Sales discounts, debit) = {since or amount}. I was talking to you: mind the step, "
                              "that was not for you"), said(page)
        assert fields(page)[1] == [since or amount, False] and beside_check(page) == "2 of 3 filled in", fields(page)
    print("ok  what is thrown away with talk in the room is told again")


# ---------------------------------------------------------------- 3. steps to put in order


def check_order(page) -> None:
    ask(page, "the month")
    start = lines(page)
    assert sorted(start) == sorted(STEPS) and start != STEPS, start
    names = each(page, ".od-l:first-child .od-move", "(b) => [b.ariaLabel, b.ariaDisabled]")
    assert names == [[f"Move up: {start[0]}", "true"], [f"Move down: {start[0]}", "false"]], names
    page.js("$('.od-l:first-child [data-way=down]').focus()")
    page.key("Enter")
    page.key(" ")
    moved = [start[1], start[2], start[0], start[3]]
    assert lines(page) == moved, lines(page)
    assert page.js("document.activeElement.ariaLabel") == f"Move down: {start[0]}", "the keyboard stays on it"
    assert news(page) == f"{start[0]}: now 3 of 4"
    print("ok  steps are put in order with the arrows, by keyboard too")

    drag(page, ".od-l:nth-child(4)", ".od-l:nth-child(1)")
    moved = [moved[3], *moved[:3]]
    assert lines(page) == moved, lines(page)
    assert page.js("!$('.held')") and not any(each(page, ".od-l", "(l) => l.style.transform")), "and it lies where it was let go"
    shot(page, "in-order")
    letter = dict(zip(moved, each(page, ".od-l .ch-l", "(l) => l.textContent")))
    check(page)
    told = "; ".join(f"box {start.index(step) + 1} ({letter[step]}. {step}) = {n}" for n, step in enumerate(moved, 1))
    assert said(page) == f"On the board: {told}.", said(page)
    print("ok  and by dragging, and the order goes to the tutor as it stands")


# ---------------------------------------------------------------- 4. pointing


def point(page, words: str) -> list | None:
    """What lights up for these words, which is then in view: the element and the text in it."""
    found = page.js(f"pointAt({json.dumps(words)})")
    settled(page)
    lit = page.js("""wb.lit && (wb.lit instanceof Range ? ["text", wb.lit.toString()]
        : [`${wb.lit.tagName}.${wb.lit.className}`, wb.lit.textContent])""")
    assert found == bool(lit), (words, found, lit)
    if lit:
        spot = page.js("""(() => { const b = $("#board").getBoundingClientRect(), r = wb.lit.getBoundingClientRect();
            return [r.top - b.top, b.bottom - r.bottom, r.width, r.height]; })()""")
        assert min(spot[:2]) >= 0 and min(spot[2:]) > 4, (words, spot)
    return lit


def check_pointing(page) -> None:
    ledger = ("The books of Northwind Repairs, at the end of the month. The discount belongs to whoever pays within ten days, "
              "and the net amount is what the bank then sees; the gross amount is what stands on the bill.\n\n"
              "Opening stock: 40\nClosing stock: 60\n\n- Assets\n  - Bank\n  - Till\n\n"
              "| Account | Debit | Credit |\n|---|---|---|\n| Cash | 11 760 | |\n| Sales discounts | $240.00 | |\n"
              "| Receivable | | 12,000 |\n\n"
              + block("entry", {"date": "Jan 20", "lines": [["Rent", 900, None], ["Cash", None, "?"]]}) + "\n\n" + DAYS + "\n\n"
              + block("svg", '<svg viewBox="0 0 400 100"><text x="60" y="50" font-size="16">Invoice sent</text>'
                             '<text x="280" y="50" font-size="16">Cash in</text></svg>') + "\n\n"
              + block("timeline", {"points": [["Day 40", "Bill"], ["Day 70", "Reminder"]]}))
    on_board("the ledger", {"title": "Ledger", "content": ledger})
    tutor_says("which one", "Look at {240}. Why is it there?")
    ask(page, "the ledger")
    for words, thing in [
            ("240", ["TD.num lit", "$240.00"]), ("$11,760", ["TD.num lit", "11 760"]), ("900", ["TD.num lit", "900"]),
            ("sales   DISCOUNTS", ["TD.lit", "Sales discounts"]), ("**Sales discount**", ["TD.lit", "Sales discounts"]),
            ("Receivable", ["TD.lit", "Receivable"]), ("the net amount", ["text", "the net amount"]),
            ("Closing stock", ["text", "Closing stock"]), ("Assets", ["text", "Assets"]), ("Till", ["LI.lit", "Till"]),
            ("Reminder", ["DIV.tl-t lit", "Day 70Reminder"])]:
        lit = point(page, words)
        assert lit == thing, (words, lit)
        alight = page.js("document.querySelectorAll('.lit').length + (CSS.highlights.get('pointed')?.size || 0)")
        assert alight == 1, "one thing at a time"
    assert point(page, "box 1")[0] == "SPAN.box lit"
    whole = page.js("$('.drawing img').getBoundingClientRect().width")
    assert point(page, "Cash in")[0].startswith("I.lit spot")
    assert page.js("wb.lit.getBoundingClientRect().width") < whole / 3, "a word in a drawing, not the drawing"
    shot(page, "pointing-in-a-drawing")
    for words in ("depreciation", "", "**", "1,176"):
        assert point(page, words) is None, words
    print("ok  it points at the cell, the box or the word in a drawing that is meant, however an amount is written, "
          "and says when there is none")

    page.js("$('#board').scrollTop = 0")
    page.js("testVoice.seconds = 1.2")
    say(page, "which one")
    page.wait("wb.lit?.textContent === '$240.00'")
    shot(page, "pointing")
    assert "{" not in bubbles(page, "tutor")[-1]
    page.wait(IDLE)
    page.wait("!wb.lit && !$('.lit')")
    page.js("testVoice.seconds = 0.3")
    wheel(page, -5000)
    wheel(page, 900)
    at = scrolled(page)
    assert page.js("pointAt('Sales discounts')") and scrolled(page) == at, "someone who has scrolled isn't pulled there"
    page.js("pointOff()")
    assert page.js("!wb.lit && !$('.lit')")
    wheel(page, 20000)
    print("ok  the tutor's words light up what they are about while they are said, and then no more")


# ---------------------------------------------------------------- 5. a way back


def check_way_back(page) -> None:
    ask(page, "which basis")
    page.click('.choice[data-choice="B"]')
    page.wait(f"state.turn.text.startsWith(\"I'll go with B\") && {IDLE}")
    ask(page, "the payment")
    names = page.js("state.boards.map(boardName)")
    page.js("$('#boardListBtn').focus()")
    page.key("Enter")
    assert page.js("$('#boardListBtn').ariaExpanded") == "true"
    items = each(page, "#boardList li button", "(b) => [...b.children].map((s) => s.textContent)")
    assert [i[1] for i in items] == names and items[-1][2] == "to answer" and items[-2][2] == "answered B", items
    assert {i[2] for i in items if i[1] == "The end of the month"} == {"answered"}
    assert page.js("document.activeElement.ariaCurrent") == "true", "the keyboard is on the board on show"
    shot(page, "list-of-boards")
    page.key("Escape")
    assert not shown(page, "#boardList") and page.js("document.activeElement.id") == "boardListBtn"
    from_list(page, "Ledger")
    assert title(page) == "Ledger" and not shown(page, "#boardList")
    at = names.index("Ledger")
    page.click("#boardNext")
    assert title(page) == names[at + 1] and page.js("$('#boardPos').textContent") == f"{at + 2}/{len(names)}"
    press(page, "[")
    assert title(page) == names[at] and news(page) == f"Ledger, board {at + 1} of {len(names)}"
    page.type("#textInput", "[]f")
    assert title(page) == names[at] and page.js("!wb.big"), "typing is typing"
    page.js("$('#textInput').value = ''")
    print("ok  the title opens the list of boards, answered ones marked; arrows, [ and ] go from one to the next")

    # The whole window, with the voice in reach.
    wide = page.js("$('#board').clientWidth")
    press(page, "f")
    settled(page)
    big = page.js("[$('#board').clientWidth, $('.board-panel').offsetWidth, innerWidth]")
    assert big[0] > 1.4 * wide and big[1] > big[2] - 20, (wide, big)
    assert page.js("$('.board-part').currentCSSZoom ?? 1.25") == 1.25, "and its writing is larger"
    assert [s for s in ("#micBtn", "#stateLabel", "#repeatBtn", ".topbar", ".session-bar", "#textInput") if shown(page, s)] \
        == ["#micBtn", "#stateLabel", "#repeatBtn"]
    page.js("testVoice.delay = 1500")
    page.js("testMic.hear('which one', true)")
    page.wait("isAloud()")
    page.wait("$('#stopSpeakBtn').getClientRects().length")
    seen = each(page, "#transcript .bubble", "(b) => b.getClientRects().length && b.querySelector('.words').textContent")
    assert [t.strip() for t in filter(None, seen)] == ["Look at 240."], "what is being said stands beside the voice"
    shot(page, "enlarged")
    page.key("Escape")
    assert page.js("!wb.big && isAloud()"), "Escape leaves the large board first"
    page.key("Escape")
    page.wait("!isAloud()")
    page.js("testVoice.delay = 40")
    page.wait(IDLE)
    page.click("#boardBig")
    assert page.js("wb.big && $('#boardBig').ariaLabel") == "Back to the whole page"
    page.click("#boardBig")
    assert page.js("!wb.big") and shown(page, ".topbar")
    print("ok  the board takes the whole window and gives it back, with the mic, the state and Stop still there")

    # Every rule of the session in one place, and on paper.
    page.click("#boardRules")
    page.wait("$('#rulesDlg').open")
    rules = each(page, "#rulesBody section", "(s) => [...s.children].map((n) => n.classList[2] || n.textContent)")
    assert rules == [["Thirty days", "rule", "trap"]], rules
    shot(page, "rules")
    page.click("#rulesBody .link")
    assert title(page) == "Thirty days" and page.js("!$('#rulesDlg').open")
    page.js("window.print = () => { window.printed = document.querySelectorAll('#boardPaper section').length; }")
    from_list(page, "Print this board")
    page.wait("window.printed === 1")
    from_list(page, "Print all")
    page.wait(f"window.printed === {len(names)}")
    paper = page.js("$('#boardPaper').textContent")
    assert "11,760" in paper and "Closing the month" in paper
    assert page.js("!$('#boardPaper :is(input, select, button:not(.choice))')")
    page.send("Emulation.setEmulatedMedia", media="print")
    assert shown(page, "#boardPaper") and not shown(page, "#main")
    page.send("Emulation.setEmulatedMedia", media="")
    page.js("dispatchEvent(new Event('afterprint'))")
    assert page.js("!$('#boardPaper')")
    print("ok  the rules of the session are collected on one sheet, and boards can be printed with what was answered on them")


# ---------------------------------------------------------------- 7. nothing is lost, and nothing half done is kept


def check_kept(page) -> None:
    page.js("turnToBoard(state.boards.length - 1)")
    before = boards(page)

    # Cut short by the limit on a reply's length: what was written of it goes again.
    call = {"say": "Look at the board.", "title": "Half a board", "content": DAYS}
    half, pieces = fake_claude.tool("show_on_board", call, "toolu_half")
    begun = (half, pieces[: len(pieces) // 2])
    fake_claude.script["cut short"] = lambda said, n: ([fake_claude.THINKING, begun], "max_tokens", 0.02)
    say(page, "cut short")
    page.wait("$('.board-part.writing') && $('#boardTitle').textContent === 'Half a board'")
    page.wait(f"state.turn.text === 'cut short' && {IDLE}")
    assert boards(page) == before and page.js("!$('.writing')")
    on_board("change nothing", {"mode": "change", "changes": [["words that aren't there", "others"]]})
    ask(page, "change nothing", writes=False)
    assert boards(page) == before
    print("ok  a board that was cut short, or a change that found nothing, leaves the boards as they were")

    # Several in one reply, of which the first turns out to be none. All their drafts were there before any was carried out.
    on_board("three at once", {"title": "Nothing on it", "content": " \n \n"},
             {"say": "", "title": "The second", "content": DAYS[:400]},
             {"say": "", "mode": "append", "content": "And a line below it."}, pace=0.01)
    ask(page, "three at once")
    before.append(["The second", 2])
    assert boards(page) == before, boards(page)
    # And one that changes the last board before it puts up another, which is on show by then, being written.
    on_board("right, and the next", {"mode": "change", "changes": [["a line below", "another line below"]]},
             {"say": "", "title": "The third", "content": DAYS[:400]}, pace=0.01)
    ask(page, "right, and the next")
    before[-1:] = [["The second", 1], ["The third", 1]]
    assert boards(page) == before and "another line" in page.js("state.boards.at(-2).parts[0].html"), boards(page)
    assert title(page) == "The third" and not shown(page, "#boardNew") and not page.errors, page.errors

    # The connection breaks while one is being written: one board comes of it.
    on_board("over a bad line", {"title": "A bad line", "content": DAYS}, pace=0.01)
    page.js("testNet.cutAfter = 12")
    ask(page, "over a bad line")
    before.append(["A bad line", 1])
    assert boards(page) == before, boards(page)
    # So it does when they say something meanwhile: it comes before their words are answered, and a change to it is made to it.
    cut_in, away = "sendMessage('one moment', { via: 'tap' })", "testNet.down = '/(turn|stop)$'; state.turn.ctrl.abort()"
    page.js("lostWas = [...LOST_S]; LOST_S.fill(0.2)")
    for name, steps in (("Cut in, then lost", [cut_in, away]), ("Lost, then cut in", [away, cut_in]), ("Given up", [away, cut_in])):
        on_board(f"next: {name}", {"title": name, "content": f"Rent = ?\n\n{DAYS[:400]}"}, pace=0.02)
        on_board("one moment", {"mode": "change", "changes": [["Rent = ?", "Rent = 500"]]})
        page.js(f"sendMessage('next: {name}', {{ via: 'tap' }})")
        page.wait(f"state.boards.at(-1).title === '{name}'")
        for step in steps:
            page.js(step)
            time.sleep(0.05)
        page.wait("$('.bubble.error .retry') && !state.busy" if name == "Given up" else "state.turn.lost")
        page.js("testNet.down = ''; $('.bubble.error .retry')?.click()")
        page.wait(f"state.turn.text === 'one moment' && {IDLE}")
        before.append([name, 1])
        assert boards(page) == before and "Rent = 500" in page.js("state.boards.at(-1).parts[0].html"), boards(page)
    page.js("LOST_S.splice(0, 9, ...lostWas)")
    print("ok  a connection lost half way through a board costs nothing")

    # Taken back: they went on talking before any of the reply was heard, so its board goes too.
    on_board("one more board", {"say": "This one is for reading only.", "title": "One more", "content": "Nothing to answer here."})
    page.js("testVoice.delay = 4000")
    say(page, "one more board")
    page.wait(f"state.boards.length === {len(before) + 1} && testMic.hear('or rather')")
    page.wait("speech.held")
    page.js("testMic.hear('or rather tell me why', true)")
    page.wait("state.turn.text === 'one more board or rather tell me why'")
    page.js("testVoice.delay = 40")
    page.wait(f"{IDLE} && !speech.held")
    assert boards(page) == [*before, ["One more", 1]] and page.js("document.querySelectorAll('#board .board-part').length") == 1
    print("ok  a board that came with a reply they talked over goes with it")

    def tap_both(first: int, second: int, words: str) -> None:
        """Two choices, before anything of the reply to the first is heard."""
        page.js("testVoice.delay = 4000; audioCache.clear()")
        page.js(f"document.querySelectorAll('#board .choice')[{first}].click()")
        page.wait("state.turn.text.startsWith(\"I'll go with\")")
        page.js(f"document.querySelectorAll('#board .choice')[{second}].click()")
        page.wait(f"state.turn.text === {json.dumps(words)}")
        page.js("testVoice.delay = 40")
        page.wait(IDLE)

    # What was typed and not sent, the answers, and the place: all there after a reload. (A choice, too, that was changed when
    # more had been asked below it.)
    ask(page, "which and how much")
    page.click('.choice[data-choice="B"]')
    page.wait(f"state.turn.text.startsWith('I') && {IDLE}")
    ask(page, "the fee")
    page.type('#board [data-box="1"]', "900")
    page.click('.choice[data-choice="C"]')
    page.wait(f"state.turn.text.startsWith(\"I'll go with C\") && {IDLE}")
    assert said(page) == "I'll go with C: Modified accrual, not B. On the board: box 1 (The bill was) = 900.", said(page)
    # (And answers given while the tutor was still writing a line above them, that gave them other numbers.)
    on_board("a line above", {"mode": "change", "changes": [["Rent = ?", "Cash = ?\n\nRent = ?"]]}, pace=0.1)
    ask(page, "two sums")
    page.type('#board [data-box="1"]', "700")
    page.type('#board [data-box="2"]', "900")
    page.js("sendMessage('a line above', { via: 'board' })")
    page.wait("state.turn.text === 'a line above' && state.turn.heard && state.busy")
    check(page)
    assert said(page) == "On the board: box 1 (Rent) = 700; box 2 (Wages) = 900.", said(page)
    assert [value for value, _ in fields(page)] == ["", "700", "900"], fields(page)
    # (And one given as a new board was just beginning, which comes before it in the conversation.)
    on_board("and then this", {"title": "The next one", "content": BASIS + "\n\nThe bill was $?."}, pace=0.2)
    ask(page, "two sums")
    page.type('#board [data-box="1"]', "700")
    page.js("sendMessage('and then this', { via: 'board' })")
    page.wait("state.turn.text === 'and then this' && state.turn.heard && state.busy")
    check(page, "On the")
    page.js("turnToBoard(state.boards.length - 1)")
    assert title(page) == "The next one" and [value for value, _ in fields(page)] == [""], fields(page)
    # (A choice of a question that was taken away meanwhile isn't one of the question that has come since.)
    page.js("recallPick(\"I'll go with B: The second of the two.\")")
    assert page.js("newestQuestion().picks") == {}
    on_board("two questions", {"title": "Two questions", "content": BASIS + "\n\nAnd which side is cash on?\n\n"
                                                                  + block("choices", "A. Debit\nB. Credit")})
    ask(page, "two questions")
    tap_both(1, 3, "I'll go with B: Cash basis. I'll go with A: Debit.")
    ask(page, "the month")
    page.click(".od-l:nth-child(1) [data-way=down]")
    order = lines(page)
    ask(page, "which basis", alone=True)
    tap_both(1, 2, "I'll go with B: Cash basis. I'll go with C: Modified accrual, not B.")
    ask(page, "the payment", alone=True)  # (the order isn't sent)
    page.type('#board [data-box="1"]', "11,760; at once")
    rent = block("entry", {"lines": [["Rent", "?", None], ["Cash", None, "?"]]}) + (
        "\n\nNet (of the 2% (of 12,000)) = 12,000 − 240 = ?")
    on_board("a second entry", {"mode": "append", "content": rent})
    ask(page, "a second entry", alone=True)
    page.type('#board [data-box="4"]', "900")
    page.type('#board [data-box="6"]', "11,760")
    check(page)
    told = ("On the board: box 1 (Cash, debit) = “11,760; at once”; box 2 (Sales discounts, debit) = left empty; "
            "box 3 (The discount is) = left empty; box 4 (Rent, debit) = 900; box 5 (Cash, credit) = left empty; "
            "box 6 (the 2% (of 12,000)) = 12,000 − 240) = 11,760.")
    assert said(page) == told, said(page)
    page.type('#board [data-box="5"]', "90")
    page.js("document.activeElement.blur()")
    from_list(page, "Ledger")
    wheel(page, -5000)
    wheel(page, 500)
    time.sleep(0.4)
    left = page.js("[state.boardIdx, Math.round($('#board').scrollTop), state.boards.map((b) => b.title)]")
    assert left[1] > 300, left
    # (A box that was emptied again is the same as one nobody wrote in.)
    answers = """state.boards.flatMap((b) => b.parts).map((c) =>
        [Object.fromEntries(Object.entries(c.filled).filter(([, value]) => value)), c.sent, c.picks])"""
    page.js("window.dispatchEvent(new Event('pagehide'))")
    known = page.js(answers)
    page.reload()
    page.wait("state.boards.length && $('#board').clientHeight && wb.parts.length")
    settled(page)
    assert page.js("[state.boardIdx, Math.round($('#board').scrollTop), state.boards.map((b) => b.title)]") == left
    lost = [(was, now) for was, now in zip(known, page.js(answers), strict=True) if was != now]
    assert not lost, lost
    page.js("turnToBoard(state.boards.length - 1)")
    assert [value for value, _ in fields(page)] == ["11,760; at once", "", "", "900", "90", "11,760"], fields(page)
    assert beside_check(page) == "Changed since you sent it"
    press(page, "[")
    assert each(page, ".choice.picked", "(c) => [c.dataset.choice, c.ariaPressed, c.disabled]") == [["C", "true", True]]
    press(page, "[")
    assert lines(page) == order
    print("ok  after a reload there are the same boards, answers, half-typed boxes and place")


# ---------------------------------------------------------------- 6. a phone


def check_phone(page) -> None:
    page.send("Emulation.setTouchEmulationEnabled", enabled=True)
    page.size(390, 844, touch=True)
    page.js("turnToBoard(state.boards.length - 1)")
    page.wait("$('#boardPanes').getClientRects().length")

    def heights() -> list:
        return each(page, ".session-grid > .panel", "(p) => p.offsetHeight")

    both, row = heights(), place(page, ".board-check")
    assert both[0] > both[1] >= 240, both
    assert 0 < row["top"] and row["bottom"] <= row["view"] + 1, f"Check is at hand from any part of the question: {row}"
    assert each(page, "#boardPanes button", "(b) => b.ariaPressed") == ["false", "true", "false"]
    shot(page, "phone-both")
    page.click('#boardPanes [value="board"]')
    assert heights()[0] > both[0] + 100 and shown(page, "#micBtn") and not shown(page, "#textInput"), heights()
    shot(page, "phone-board")
    page.click('#boardPanes [value="talk"]')
    assert not shown(page, "#board") and shown(page, "#textInput")
    assert not shown(page, "#boardPanes .news")
    ask(page, "the thirty days", alone=True)
    assert shown(page, "#boardPanes .news"), "the switch tells of a board they can't see"
    assert shown(page, "#boardNews") and news(page) == "New board: Thirty days"
    shot(page, "phone-talk")
    page.reload()
    page.wait("state.boards.length && $('#boardPanes').getClientRects().length")
    assert page.js("$('#view-session').dataset.panes") == "talk" and not shown(page, "#board"), "the choice is remembered"
    page.click('#boardPanes [value="both"]')
    settled(page)
    assert title(page) == "Thirty days" and scrolled(page) == 0 and not shown(page, "#boardPanes .news")
    print("ok  a phone shows the board, the conversation or both, as chosen, and remembers it")

    sizes = each(page, "#boardPanes button, .board-panel :is(button, input, select)",
                 "(b) => [b.id || b.name || b.textContent, b.offsetWidth, b.offsetHeight]")
    small = [name for name, width, height in sizes if width and min(width, height) < 40]
    assert len(sizes) > 5 and not small, f"big enough for a finger: {small}"
    if shown(page, "#carryOn"):
        page.click("#carryOn")
    page.wait("sessionOpen() && !state.moved")
    ask(page, "the month")
    start = lines(page)
    drag(page, ".od-l:nth-child(1) .ch-l", ".od-l:nth-child(2) .ch-l", touch=True)
    assert lines(page)[:2] == [start[1], start[0]], lines(page)
    drag(page, ".od-l:nth-child(3) span", ".od-l:nth-child(1) span", touch=True)
    assert lines(page)[:2] == [start[1], start[0]], "a finger on the words scrolls"
    ask(page, "the payment", alone=True)
    page.click('#board [data-box="1"]')
    page.wait("$('#view-session').dataset.panes === 'typing'")
    page.size(390, 480, touch=True)  # (its keyboard)
    settled(page)
    spot = place(page, '#board [data-box="1"]')
    assert spot["top"] >= 0 and spot["bottom"] < spot["view"] and spot["view"] > 380, spot
    shot(page, "phone-typing")
    page.send("Input.insertText", text="11,760")
    page.click(".board-check button")
    page.size(390, 844, touch=True)
    page.wait(f"state.turn.text.startsWith('On the board') && {IDLE}")
    page.wait("$('#view-session').dataset.panes === 'both'")
    assert said(page).startswith("On the board: box 1 (Cash, debit) = 11,760; box 2 (Sales discounts, debit) = left empty;")
    on_board("fill them in", {"mode": "change", "changes": [
        ["?[taken off the bill|added to the bill]", "taken off the bill"],
        ['["Cash", "?", null]', '["Cash", 11760, null]'], ['["Sales discounts", "?", null]', '["Sales discounts", 240, null]']]})
    page.click('#board [data-box="2"]')
    page.wait("$('#view-session').dataset.panes === 'typing'")
    page.js("sendMessage('fill them in', { via: 'board' })")  # (without the steps that were moved)
    page.wait("!$('#board [data-box]')")
    assert page.js("$('#view-session').dataset.panes") == "both", "the box is gone, and with it the phone's keyboard"
    page.wait(IDLE)
    page.click("#boardBig")
    assert heights()[0] > 600 and not shown(page, "#boardPanes") and shown(page, "#micBtn")
    shot(page, "phone-enlarged")
    page.click("#boardBig")
    print("ok  with a finger: big enough, dragged by the letter, and the board has the room while the phone's keyboard is open")


def check_ended(page) -> None:
    page.size(1280, 800)
    page.send("Emulation.setTouchEmulationEnabled", enabled=False)
    ask(page, "the payment", alone=True)
    page.type('#board [data-box="1"]', "11,760")
    check(page)
    session = page.js("state.sessionId")
    page.click("#endBtn")
    page.click("#endDlg button[value=end]")
    page.wait("state.ended && !state.busy && $('.recap')")
    assert all(shut for _, shut in fields(page)) and not shown(page, ".board-check"), fields(page)
    assert shown(page, "#boardPrev") and shown(page, "#boardBig")
    print("ok  once the session is over nothing on its boards can be answered, and they can still be looked through")

    page.click(".recap button.primary")
    page.wait("!state.sessionId")
    assert page.js("$('#board').textContent") == "The tutor writes and draws here as you talk."
    page.js(f"lookBack({json.dumps(session)})")
    page.wait("state.boards.length > 3 && wb.parts.length")
    assert title(page) == boards(page)[0][0] and scrolled(page) == 0
    page.js("turnToBoard(state.boards.findLastIndex((b) => b.title === 'The payment on day 9'))")
    assert fields(page)[0] == ["11,760", True] and not shown(page, ".board-check"), fields(page)
    print("ok  an earlier session opens at its first board, with what was answered, to be read")


if __name__ == "__main__":
    with open_page() as page:
        page.click('.tab[data-view="session"]')
        page.click("#startBtn")
        page.wait("state.sessionId && speech.begun")
        page.wait(IDLE)
        assert page.js("$('#board').textContent") == "The tutor writes and draws here as you talk."
        assert not any(shown(page, button) for button in ("#boardPrev", "#boardNext", "#boardBig", "#boardRules"))
        check_seen(page)
        check_boxes(page)
        check_order(page)
        check_pointing(page)
        check_way_back(page)
        check_kept(page)
        check_phone(page)
        check_ended(page)
    print("All whiteboard checks passed.")
