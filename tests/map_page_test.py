"""Check the course map's page (#plan/map) in a real (headless) browser, on made-up subjects (planner_page.py): the table, by
unit and module, and what is typed, moved and kept there. Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\map_page_test.py [folder for screenshots, or -] [names of checks...]
"""

import json

from planner_page import (BASICS, BASICS_MAP, EMPTY, LEDGER, MAP, QUESTIONS, box, checked, choose, course_of, fill, focused,
                          fresh, leave, looks, open_map, press, press_slowly, problems, resize, run, says, settled, shown,
                          still, table, text, texts, told, turn_to, undo, value)


# ---------------------------------------------------------------------------
# The table
# ---------------------------------------------------------------------------

def check_look(page):
    fresh(page)
    open_map(page)
    assert page.js("location.hash") == MAP and not shown(page, "#planPage") and table(page) == BASICS_MAP
    assert says(page, "Saved") == "Saved. 3 units, 6 modules and 3 exams. About 35h 15m of work."
    assert not shown(page, "#courseSaveBtn") and not shown(page, "#courseDiscard"), "there is nothing to save yet"
    assert value(page, "A1-M1", "video_min") == "150" and value(page, "A2", "url") == "https://learn.example.com/units/a2"
    names = page.js("""[...document.querySelectorAll('#courseTable :is(input, select, button)')]
        .map((x) => x.ariaLabel || x.labels?.[0]?.textContent || x.textContent)""")
    assert all(n.strip() for n in names)
    assert {"Number of videos, A1-M1", "Move up A1-M1 Debits and credits", "Already done?, A1-M3"} <= set(names)
    assert value(page, "A1-M2", "done") == "partial" and value(page, "A1-M3", "correct") == "8"
    assert value(page, "ME1", "after") == "A2"
    looks(page, "map", whole=True)
    page.js("history.back()")
    page.wait("!document.querySelector('#planPage').classList.contains('hidden')")
    page.js("history.forward()")
    page.wait("document.querySelector('#planPage').classList.contains('hidden')")
    press(page, "#courseBack")
    assert shown(page, "#planMain") and page.js("location.hash") == "#plan"
    print("ok  the map opens as a table by unit and module, with a name for every box, at an address of its own")


def check_typing(page):
    """What is typed is looked over as they go, and what is wrong is said on the box that it is about."""
    fresh(page, address=MAP)
    fill(page, box(page, "A1-M1", "video_min"), "1h 20m")
    page.key("Tab")
    assert value(page, "A1-M1", "video_min") == "80"
    checked(page)
    says(page, "Not saved yet. 3 units, 6 modules and 3 exams. About 34h")
    assert shown(page, "#courseSaveBtn")
    # Not while they are still typing it; as soon as they have left it.
    fill(page, box(page, "A2-M1", "mcqs"), "twenty")
    checked(page)
    assert says(page, "put right") == "1 thing has to be put right before this can be saved." and problems(page) == []
    page.key("Tab")
    page.wait("document.querySelector('#courseTable .map-problems li')")
    assert problems(page) == ["Number of questions: a number, please, 0 or more."]
    assert page.js(f"""(() => {{ const b = document.querySelector({json.dumps(box(page, "A2-M1", "mcqs"))});
        return [b.ariaInvalid, document.getElementById(b.getAttribute("aria-describedby")).textContent]; }})()""") == [
        "true", "Number of questions: a number, please, 0 or more."]
    looks(page, "map-problem")
    # A link that is none; one without its https:// is.
    fill(page, box(page, "A1", "url"), "the second tab")
    leave(page)
    page.wait("document.querySelectorAll('#courseTable .map-problems li').length === 2")
    assert problems(page)[0] == "That isn't a web address, so the plan doesn't use it.", problems(page)
    fill(page, box(page, "A1", "url"), "www.summit.example/a1")
    leave(page)
    page.wait("document.querySelectorAll('#courseTable .map-problems li').length === 1")
    # Two with one code; and a title that is missing, which can be saved all the same.
    fill(page, box(page, "A2-M2", "code"), "A1-M1")
    fill(page, box(page, "A1-M2", "title"), "")
    leave(page)
    page.wait("document.querySelectorAll('#courseTable .map-problems li').length >= 3")
    assert "Another one has this code already. Use A2-M2" in problems(page)
    assert "It has no name yet." in problems(page), problems(page)
    press(page, "#courseSaveBtn")
    page.wait("document.activeElement.dataset.do === 'mcqs'")
    assert course_of(BASICS)["units"][1]["modules"][0]["mcqs"] == 22, "nothing has been saved"
    leave(page)
    press(page, "#courseFirstBtn")
    assert focused(page) == "mcqs", "Show me goes to the first of them"
    fill(page, box(page, "A2-M1", "mcqs"), "20")
    leave(page)
    checked(page)
    page.key("Tab")  # (so that the keyboard is what they use)
    page.js("$('#courseTable .map-problems [data-do=fix]').focus()")
    page.key("Enter")
    assert focused(page) == "code" and page.js("document.activeElement.value") == "A2-M2", "to the box that it was about"
    checked(page)
    assert table(page) == BASICS_MAP
    page.wait("document.querySelectorAll('#courseTable .map-problems li').length === 1")
    assert problems(page) == ["It has no name yet."] and says(page, "Not saved yet.")
    # Enter goes down a column, and at its end to a new row, which isn't complained about while they fill it in.
    page.js(f"document.querySelector({json.dumps(box(page, 'A3-M1', 'title'))}).focus()")
    page.key("Enter")
    assert focused(page) == "title" and page.js("document.activeElement.value") == "" and len(table(page)[2][1]) == 2
    page.send("Input.insertText", text="Leases")
    checked(page)
    page.wait("document.querySelectorAll('#courseTable .map-unit')[2].querySelectorAll('.map-row .code input')[1].value")
    assert table(page)[2] == ["A3", ["A3-M1", "A3-M2"]] and problems(page) == ["It has no name yet."], "its code is filled in"
    leave(page)
    page.wait("document.querySelectorAll('#courseTable .map-problems li').length === 2")
    assert "It has no videos, questions or simulations, so only its tutor sessions are planned." in problems(page)
    # Begun by hand, it has a unit and a module to fill in, and nothing is wrong with them before that is done.
    fresh(page, EMPTY)
    press(page, "#planBegin [data-map=fill]")
    page.wait("mapEdit?.course.units.length && document.activeElement.dataset.do === 'title'")
    checked(page)
    assert table(page) == [["U1", ["U1-M1"]]] and problems(page) == [], problems(page)
    page.send("Input.insertText", text="The books")
    checked(page)
    assert problems(page) == []
    leave(page)
    page.wait("document.querySelectorAll('#courseTable .map-problems li').length === 2")
    print("ok  typing is looked over as it goes: 1h 20m is 80, problems are said at their box, codes are filled in")


def check_kept(page):
    """What isn't saved yet is kept, for each subject, and offered again."""
    fresh(page, address=MAP)
    fill(page, box(page, "A1-M1", "title"), "Debits, credits and why")
    page.wait("localStorage.getItem('tutor.maps')")
    choose(page, QUESTIONS)
    page.wait("state.course?.subject === state.subjectId")
    assert not shown(page, "#coursePage"), "another subject starts on its plan"
    open_map(page)
    assert table(page)[0][0] == "Q1" and says(page, "Saved.") and not shown(page, "#courseUnsaved")
    fresh(page, again=True)
    assert text(page, "#courseSummary").endswith("You have changes there that aren't saved yet.")
    open_map(page)
    assert value(page, "A1-M1", "title") == "Debits, credits and why" and shown(page, "#courseUnsaved")
    looks(page, "map-unsaved")
    press(page, "#courseDiscardOld")
    assert value(page, "A1-M1", "title") == "Debits and credits" and page.js("localStorage.getItem('tutor.maps')") is None
    undo(page)
    assert value(page, "A1-M1", "title") == "Debits, credits and why" and page.js("!!localStorage.getItem('tutor.maps')")
    press(page, "#courseDiscard")
    assert value(page, "A1-M1", "title") == "Debits and credits" and says(page, "Saved.")
    # Typed back to what it was, there is nothing to keep or save either.
    fill(page, box(page, "A1-M1", "videos"), "7")
    page.wait("document.querySelector('#courseSaveBtn').checkVisibility()")
    fill(page, box(page, "A1-M1", "videos"), "6")
    page.wait("!localStorage.getItem('tutor.maps')")
    assert not shown(page, "#courseSaveBtn")
    # It goes with its subject: one that is made anew by the name of one that was deleted begins with nothing.
    for begun in (True, False):
        page.js("openNewSubject()")
        fill(page, "#newSubjectName", "Stock Taking")
        press(page, "#createSubjectBtn")
        page.wait("state.detail?.subject.name === 'Stock Taking' && planAsked")
        page.js("showView('plan')")
        settled(page)
        assert not shown(page, "#coursePanel"), text(page, "#courseSummary")
        if begun:
            press(page, "#planBegin [data-map=fill]")
            page.wait("mapEdit?.course.units.length")
            fill(page, "#courseTable [data-do=title]", "Counting what is there")
            page.wait("localStorage.getItem('tutor.maps')")
        page.js("askDelete()")
        press(page, "#deleteBtn")
        page.wait("!$('#deleteDlg').open && state.detail")
    print("ok  what isn't saved is kept for each subject, offered again, and can be thrown away, with Undo")


def drag(page, start: str, end: str, below: bool = False, finger: bool = False, escape: bool = False) -> None:
    """Drags one thing by its grip to over (or below) the middle of another."""
    where = """(() => { const r = document.querySelector(%s).closest('.map-part').getBoundingClientRect();
        const g = document.querySelector(%s).closest('.map-part').querySelector('.map-grip').getBoundingClientRect();
        return { x: g.x + g.width / 2, y: g.y + g.height / 2, to: r.y + r.height %s }; })()""" % (
        json.dumps(end), json.dumps(start), "* .8" if below else "* .2")
    page.js(f"document.querySelector({json.dumps(start)}).scrollIntoView({{ block: 'center' }})")
    at = page.js(where)

    def send(kind: str, y: float) -> None:
        if finger:
            touch = {"mousePressed": "touchStart", "mouseMoved": "touchMove", "mouseReleased": "touchEnd"}[kind]
            page.send("Input.dispatchTouchEvent", type=touch,
                      touchPoints=[] if touch == "touchEnd" else [{"x": at["x"], "y": y}])
        else:
            page.send("Input.dispatchMouseEvent", type=kind, x=at["x"], y=y, button="left", buttons=1, clickCount=1)

    send("mousePressed", at["y"])
    for part in (.3, .7, 1):
        send("mouseMoved", at["y"] + part * (at["to"] - at["y"]))
    assert page.js("document.querySelectorAll('.map-line').length") == 1, "a line shows where it would go"
    if escape:
        page.key("Escape")
    send("mouseReleased", at["to"])
    assert page.js("document.querySelectorAll('.map-line, .dragged').length") == 0


def check_moves(page):
    """Adding, removing and moving: with the buttons, the mouse, a finger or the keyboard."""
    fresh(page, address=MAP)
    press(page, box(page, "A2", "add"))
    assert focused(page) == "title"
    page.send("Input.insertText", text="Stock counts")
    leave(page)
    page.wait("[...document.querySelectorAll('.map-row > .code input')].some((c) => c.value === 'A2-M3')")
    assert table(page)[1] == ["A2", ["A2-M1", "A2-M2", "A2-M3"]]
    press(page, box(page, "A2-M3", "up"))
    assert table(page)[1][1] == ["A2-M1", "A2-M3", "A2-M2"] and focused(page) == "up"
    assert page.js("$('#courseMoved').textContent") == "A2-M3 Stock counts is now 2 of 3 in A2 Receivables and inventory."
    press(page, box(page, "A2-M3", "up"))
    assert focused(page) == "up", "on into the unit before, so it can still go up"
    press(page, box(page, "A2-M3", "up"))
    checked(page)
    # A code that was made here goes with the unit the module is in; one that was there before stays.
    page.wait("[...document.querySelectorAll('.map-row > .code input')].some((c) => c.value === 'A1-M4')")
    assert sorted(table(page)[0][1]) == ["A1-M1", "A1-M2", "A1-M3", "A1-M4"], table(page)
    press(page, box(page, "A1-M4", "remove"))
    said = told(page, "Removed")
    assert said == "Removed: A1-M4 Stock counts." and table(page)[0][1] == ["A1-M1", "A1-M2", "A1-M3"], (said, table(page))
    assert focused(page) == "remove", "the keyboard goes to the next one"
    undo(page)
    assert "A1-M4" in table(page)[0][1] and value(page, "A1-M4", "title") == "Stock counts"

    fresh(page, address=MAP)
    drag(page, box(page, "A1-M1", "title"), box(page, "A1-M3", "title"), below=True)
    assert table(page)[0][1] == ["A1-M2", "A1-M3", "A1-M1"], table(page)
    drag(page, box(page, "A1-M1", "title"), box(page, "A2-M1", "title"), below=True)
    assert table(page)[:2] == [["A1", ["A1-M2", "A1-M3"]], ["A2", ["A2-M1", "A1-M1", "A2-M2"]]], "into another unit"
    drag(page, box(page, "A1-M1", "title"), box(page, "A1-M2", "title"), escape=True)
    assert table(page)[1][1] == ["A2-M1", "A1-M1", "A2-M2"], "Escape leaves it where it was"
    drag(page, box(page, "A2", "title"), box(page, "A1", "title"))
    assert [u[0] for u in table(page)] == ["A2", "A1", "A3"], "a unit goes with all that is in it"
    press(page, box(page, "A2", "down"))
    assert [u[0] for u in table(page)] == ["A1", "A2", "A3"]
    resize(page, 390, 844)
    drag(page, box(page, "A1-M3", "title"), box(page, "A1-M2", "title"), finger=True)
    assert table(page)[0][1] == ["A1-M3", "A1-M2"] and page.js("scrollX") == 0
    resize(page)
    # The last one goes, too; and an empty unit takes one in again.
    press(page, box(page, "A3-M1", "remove"))
    assert table(page)[2] == ["A3", []] and focused(page) == "add"
    press(page, box(page, "A2-M2", "down"))
    assert table(page)[2] == ["A3", ["A2-M2"]]
    press(page, box(page, "A3", "remove"))
    assert [u[0] for u in table(page)] == ["A1", "A2"] and told(page, "Removed: A3") == "Removed: A3 Long-lived assets."
    undo(page)
    assert table(page)[2] == ["A3", ["A2-M2"]]
    # Undone in the order that it was done in: a module goes back into its unit, though that has been removed too.
    press(page, box(page, "A1-M2", "remove"))
    press(page, box(page, "A1", "remove"))
    assert [u[0] for u in table(page)] == ["A2", "A3"]
    still(page)
    page.click("#notices .notice:first-child button")
    told(page, "A1-M2 Adjusting entries is put back, but what it was in has left the map too.")
    page.click("#notices .notice:first-child button")
    page.wait("mapEdit.course.units.length === 3")
    assert table(page)[0] == ["A1", ["A1-M3", "A1-M2"]], table(page)
    print("ok  modules, units and exams are added, removed and moved: by buttons, mouse, finger and keyboard, with Undo")


def check_codes(page):
    """A unit's code can change, and all that goes by it goes along."""
    fresh(page, address=MAP)
    press(page, "#courseTable > .row [data-do=addUnit]")
    page.send("Input.insertText", text="Lea")
    page.js("window.typed = document.activeElement")
    page.wait("document.querySelectorAll('#courseTable .map-unit')[3]?.querySelector('.map-row .code input').value")
    page.send("Input.insertText", text="ses")
    assert page.js("[typed.value, typed === document.activeElement]") == ["Leases", True], "they were still typing its name"
    assert table(page)[3] == ["A4", ["A4-M1"]]
    assert page.js("[...$('#courseTable [data-do=after]').options].map((o) => o.value)") == ["", "A1", "A2", "A3", "A4"]
    fill(page, box(page, "A4", "code"), "L")
    leave(page)
    page.wait("document.querySelectorAll('#courseTable .map-unit')[3].querySelector('.map-row .code input').value === 'L-M1'")
    fill(page, box(page, "A2", "code"), "B1")
    leave(page)
    page.wait("mapEdit.course.exams[0].after === 'B1'")
    checked(page)
    assert table(page)[1] == ["B1", ["A2-M1", "A2-M2"]], "codes that were in the map already stay"
    assert value(page, "ME1", "after") == "B1" and page.js("mapEdit.course.exams[0].covers") == ["A1", "B1"]
    # On from the box of a code to a button, at the pace of a hand: the press counts, and it is of the unit as it is now.
    for typed, there in (("C1", ".map-exams [data-do='covers A3']"), ("D1", ".map-unit [data-do=add]")):
        fill(page, "#courseTable .map-unit .map-head .code input", typed)
        press_slowly(page, there)
    assert page.js("mapEdit.course.exams[0].covers") == ["D1", "B1", "A3"]
    checked(page)
    # The exams call a unit by its new title too.
    fill(page, box(page, "B1", "title"), "What is owed")
    leave(page)
    page.wait("[...$('#courseTable [data-do=after]').options].some((o) => o.textContent === 'B1 What is owed')")
    assert table(page)[0] == ["D1", ["A1-M1", "A1-M2", "A1-M3", "A1-M4"]], table(page)[0]
    # Emptied, a code is offered again, and filled in once they have gone on.
    fill(page, box(page, "A3", "code"), "")
    checked(page)
    page.wait("document.activeElement.placeholder")
    page.js(f"document.querySelector({json.dumps(box(page, 'ME1', 'title'))}).focus()")
    page.key("Home")
    page.send("Input.insertText", text="The ")
    page.wait("document.querySelectorAll('#courseTable .map-unit')[2].querySelector('.map-head .code input').value")
    page.send("Input.insertText", text="first ")
    assert page.js("document.activeElement.value") == "The first Mini Exam 1", "on where they were, in what was drawn anew"
    print("ok  codes are filled in, and a unit's new code is taken over by its exams and by the codes that were made from it")


def check_exams(page):
    fresh(page, address=MAP)
    fill(page, box(page, "A2", "title"), "Consolidated statements, investments and income taxes")
    press(page, "#courseTable [data-do=addExam]")
    page.send("Input.insertText", text="Mini Exam 2")
    leave(page)
    page.wait("document.querySelectorAll('#courseTable .map-exam')[3].querySelector('.code input').value === 'ME2'")
    page.wait("document.querySelectorAll('#courseTable .map-problems li').length === 2")
    assert problems(page) == [
        "How long does it take? In minutes.",
        "Say which unit it comes after, or that it is a full simulated exam. Until then it isn't planned."]
    looks(page, "map-exam", whole=True)
    turn_to(page, box(page, "ME2", "after"), "A3")
    press(page, box(page, "ME2", "covers A3"))
    fill(page, box(page, "ME2", "minutes"), "1h")
    leave(page)
    checked(page)
    assert problems(page) == []
    assert page.js("mapEdit.course.exams[3]") == {
        "title": "Mini Exam 2", "code": "ME2", "after": "A3", "covers": ["A3"], "minutes": 60}
    press(page, box(page, "ME2", "simulated"))
    assert page.js("[mapEdit.course.exams[3].simulated, mapEdit.course.exams[3].after]") == [True, None]
    page.wait("document.querySelector('#courseTable .map-exam')")
    assert not page.js("!!partFor(mapEdit.course.exams[3]).querySelector('[data-do=after]')")
    print("ok  an exam says how long it takes, which units it covers and which it comes after, or that it is a simulated one")


def check_book(page):
    """A book has chapters with pages; and a course can be turned into one and back without losing anything."""
    fresh(page, LEDGER, MAP)
    assert says(page, "Saved.") == "Saved. 2 parts and 3 chapters. About 8h 10m of work." and not shown(page, ".map-exams")
    assert texts(page, "#courseTable .map-unit:nth-of-type(2) .map-heads > span")[1:] == [
        "Code", "Chapter", "Pages", "Reading min", "Questions", "Scenarios", "Already done?"]
    looks(page, "map-book", whole=True)
    turn_to(page, box(page, "Ch01", "done"), "partial")
    press(page, box(page, "Ch01", "done read"))
    turn_to(page, box(page, "Ch02", "done"), "done")
    fill(page, box(page, "Ch02", "correct"), "12")
    fill(page, box(page, "Ch02", "total"), "15")
    leave(page)
    checked(page)
    modules = page.js("mapModules()")
    assert modules[0]["done"] == {"read": True} and modules[0]["state"] == "partial"
    assert modules[1]["state"] == "done" and modules[1]["first_attempt"] == {"correct": 12, "total": 15}
    assert problems(page) == []
    looks(page, "map-done")
    was = page.js("JSON.stringify(mapEdit.course)")
    press(page, "#courseTable [data-do=course]")
    assert page.js("[mapKind(), mapEdit.course.provider, mapModules()[1].mcqs, mapModules()[0].done]") == [
        "course", "The Workshop Ledger", 15, {"videos": True}]
    press(page, "#courseTable [data-do=book]")
    assert json.loads(page.js("JSON.stringify(mapEdit.course)")) == json.loads(was)
    turn_to(page, box(page, "Ch02", "done"), "new")
    assert page.js("[mapModules()[1].state, 'first_attempt' in mapModules()[1]]") == ["new", False]
    assert not shown(page, "#courseTable .map-score"), "nothing of it is done, so it has no score either"
    print("ok  a book's map has chapters with pages, and what is read of them; a map can change its kind and back")


CHECKS = [check_look, check_typing, check_kept, check_moves, check_codes, check_exams, check_book]

if __name__ == "__main__":
    run(CHECKS, "course map")
