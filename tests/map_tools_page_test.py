"""Check what fills and saves the course map, in a real (headless) browser, on made-up subjects (planner_page.py): a pasted
table, a draft by a made-up Claude, the map as text, and the plan that follows a changed map. Skipped, saying so, where there is
no Chrome or Edge.

    .venv\\Scripts\\python tests\\map_tools_page_test.py [folder for screenshots, or -] [names of checks...]
"""

import json

from planner_page import (BASICS, BASICS_MAP, BROKEN, EMPTY, LEDGER, MAP, PAYROLL, QUESTIONS, UNPLANNED, box, checked, choose,
                          course_of, fill, focused, forgive, fresh, ids, leave, looks, notices, open_map, plan_of, press,
                          press_slowly, run, says, sent, settled, shown, table, task_of, text, texts, told, turn_to, undo,
                          value)


# ---------------------------------------------------------------------------
# Without typing it: a pasted table, a draft, and as text
# ---------------------------------------------------------------------------

ORDERS = ("Unit\tModule\tTopic\tVideos\tLength\tMCQs\nC1\tC1-M1\tOrders\t3\t45\t20\nC1\tC1-M2\tDeliveries\t4\t1h 10m\t25\n"
          "C2\tC2-M1\tComplaints\t2\tsoon\t10\n")


def paste(page, rows: str) -> None:
    """Pastes a table and waits for what is made of it."""
    page.js("$('#pasteSeen').replaceChildren()")
    fill(page, "#pasteText", rows)
    page.wait("document.querySelector('#pasteSeen .seen')")


def check_paste(page):
    """A subject that has nothing yet: the Plan tab, a pasted table, and with the saved map on to the date of the exam."""
    fresh(page, EMPTY)
    press(page, "#planBegin [data-map=paste]")
    page.wait("document.querySelector('#pasteDlg').open")
    assert focused(page) == "pasteText" and page.js("$('#pasteAdd').disabled") and page.js("location.hash") == MAP
    paste(page, ORDERS)
    assert text(page, "#pasteSeen > p").startswith("2 units and 3 modules. About "), text(page, "#pasteSeen > p")
    picked = page.js("[...document.querySelectorAll('#pasteSeen .fields select')].map((s) => s.selectedOptions[0].textContent)")
    assert picked == ["A course with a platform", "Unit", "Code", "Title", "Number of videos", "Minutes of video",
                      "Number of questions"], picked
    assert texts(page, "#pasteSeen .seen tbody tr")[:3] == ["C1", "C1-M1 Orders 3 45 20", "C1-M2 Deliveries 4 70 25"]
    missed = " ".join(texts(page, "#pasteSeen .seen-problems li"))
    assert '"soon" isn\'t a video time, so Complaints was taken without it.' in missed, missed
    looks(page, "paste")
    # What a column is can be said, and is asked anew.
    turn_to(page, "#pasteSeen [data-do='column 5']", "")
    page.wait("!pasted.got.columns[5].field")
    assert texts(page, "#pasteSeen .seen thead th") == ["Code", "Module", "Videos", "Video min"]
    # (Not of another table that has as many of them.)
    paste(page, "Unit\tModule\tTopic\tMCQs\tVideos\tLength\nC1\tC1-M1\tOrders\t20\t3\t45\n")
    assert texts(page, "#pasteSeen .seen tbody tr")[1] == "C1-M1 Orders 3 45 20", texts(page, "#pasteSeen .seen tbody tr")
    paste(page, ORDERS)
    turn_to(page, "#pasteSeen [data-do='column 5']", "")
    page.wait("!pasted.got.columns[5].field")
    turn_to(page, "#pasteSeen [data-do='column 5']", "mcqs")
    page.wait("pasted.got.columns[5].field === 'mcqs'")
    # What is put right in the box goes into the map only once it has been read: not what was read before.
    page.js("net.hold = 'course/table$'")
    fill(page, "#pasteText", ORDERS.replace("Deliveries", "Delivery"))
    page.wait("net.held.length")
    assert page.js("$('#pasteAdd').disabled && $('#pasteReplace').disabled")
    page.js("net.letGo()")
    press(page, "#pasteAdd")
    assert told(page, "In the table now") == "In the table now: 2 units and 3 modules. Look it over, then save it."
    assert value(page, "C1-M2", "title") == "Delivery"
    assert table(page) == [["C1", ["C1-M1", "C1-M2"]], ["C2", ["C2-M1"]]]
    assert not course_of(EMPTY), "nothing is saved until they save it"
    undo(page)
    assert table(page) == [] and shown(page, "#courseTable [data-do=addUnit]")
    press(page, "#coursePasteBtn")
    assert page.js("$('#pasteText').value") == "", "what was used is gone"
    paste(page, ORDERS)
    press(page, "#pasteAdd")
    checked(page)
    press(page, "#courseSaveBtn")
    assert told(page, "is saved") == "The course map is saved. Pick a date, and the plan is made from it."
    page.wait("document.activeElement.id === 'pbExam'")
    assert shown(page, "#planBuild") and [u["code"] for u in course_of(EMPTY)["units"]] == ["C1", "C2"]
    print("ok  a pasted table is shown as it was understood, column by column, before it goes into the map")


def check_paste_into(page):
    """Rows for a map that has some already: what is there takes the pasted numbers, what is new comes after it."""
    fresh(page, address=MAP)
    press(page, "#coursePasteBtn")
    paste(page, "Module\tVideos\tMinutes\tQuestions\nBad debts\t6\t95\t30\nLeases\t3\t45\t20\n")
    assert text(page, "#pasteAdd") == "Add it to the map" and shown(page, "#pasteReplace")
    turn_to(page, "#pasteSeen [data-do=into]", "2")
    looks(page, "paste-into")
    press(page, "#pasteAdd")
    assert told(page, "Added") == (
        "Added: 1 module. 1 module that was there took the pasted numbers. Look it over, then save it.")
    page.wait("document.querySelectorAll('#courseTable .map-unit')[2].querySelectorAll('.map-row .code input')[1].value")
    assert table(page)[2] == ["A3", ["A3-M1", "A3-M2"]] and value(page, "A3-M2", "title") == "Leases"
    assert [value(page, "A2-M1", c) for c in ("videos", "video_min", "mcqs", "tbss", "done")] == ["6", "95", "30", "2", "new"]
    # A table with units of its own goes into those, whatever was picked for the one before it.
    press(page, "#coursePasteBtn")
    paste(page, "Module\tVideos\nBonds\t3\n")
    turn_to(page, "#pasteSeen [data-do=into]", "0")
    paste(page, ORDERS)
    press(page, "#pasteAdd")
    told(page, "Added: 3 modules.")
    assert table(page)[0] == BASICS_MAP[0] and table(page)[3:] == [["C1", ["C1-M1", "C1-M2"]], ["C2", ["C2-M1"]]]
    undo(page)
    # Modules and mini exams with the names of other units' are not those: each unit has its own. Pasted once more, the same
    # table brings its units up to date. And rows that name no unit add none for modules that are there already.
    rows = ("Unit\tModule\tVideos\tMinutes\nStock\tDebits and credits\t{}\t30\nStock\tMini exam\t\t40\n"
            "Wages\tDebits and credits\t{}\t30\nWages\tBad debts\t2\t20\nWages\tMini exam\t\t45\n")
    for said, numbers in (("Added: 3 modules.", (7, 8)), ("3 modules that were there took the pasted numbers.", (4, 5))):
        press(page, "#coursePasteBtn")
        paste(page, rows.format(*numbers))
        press(page, "#pasteAdd")
        told(page, said)
        checked(page)
        took = page.js("mapEdit.course.units.map((u) => u.modules.map((m) => [m.title, m.videos]))")
        assert took[0][0] == ["Debits and credits", 6] and took[1][0] == ["Bad debts", 6], took
        assert took[3:] == [[["Debits and credits", numbers[0]]], [["Debits and credits", numbers[1]], ["Bad debts", 2]]], took
        assert page.js("mapEdit.course.exams.slice(-2).map((x) => [x.title, x.minutes, x.after, x.covers])") == [
            ["Mini exam", 40, "U1", ["U1"]], ["Mini exam", 45, "U2", ["U2"]]]
    press(page, "#coursePasteBtn")
    paste(page, "Module\tVideos\tMinutes\nBad debts\t9\t95\nMini exam 1\t\t55\n")
    press(page, "#pasteAdd")
    told(page, "1 module that was there took the pasted numbers.")
    assert len(table(page)) == 5 and value(page, "A2-M1", "videos") == "9"
    first = page.js("mapEdit.course.exams[0]")
    assert (first["minutes"], first["after"], first["covers"]) == (55, "A2", ["A1", "A2"]), first
    fresh(page, address=MAP)
    # Instead of what is there; and a book isn't mixed into a course.
    press(page, "#coursePasteBtn")
    paste(page, ORDERS)
    press(page, "#pasteReplace")
    told(page, "In the table now: 2 units and 3 modules.")
    assert [u[0] for u in table(page)] == ["C1", "C2"] and page.js("mapEdit.course.provider") == "Summit"
    undo(page)
    assert [u[0] for u in table(page)] == ["A1", "A2", "A3"]
    press(page, "#coursePasteBtn")
    paste(page, "Chapter\tTitle\tPages\n1\tLedgers\t20\n2\tTotals\t25\n")
    turn_to(page, "#pasteSeen [data-do=kind]", "book")
    page.wait("pasted.got.course.kind === 'book'")
    assert page.js("[$('#pasteAdd').disabled, $('#pasteReplace').disabled]") == [True, False]
    # No answer: that is said, and what was pasted stays.
    page.js("net.fail = 'course/table'")
    page.send("Input.insertText", text="x")
    fill(page, "#pasteText", "Leases\t3")
    page.wait("document.querySelector('#pasteProblem').textContent")
    assert "Can't reach the app" in text(page, "#pasteProblem") and page.js("$('#pasteText').value") == "Leases\t3"
    page.js("net.fail = ''")
    press(page, "#pasteSeen [data-do=again]")
    page.wait("document.querySelector('#pasteSeen .seen') && !$('#pasteProblem').textContent")
    press(page, "#pasteClose")
    print("ok  pasted rows are added to a map, bring it up to date, or take its place, with Undo")


def check_draft(page):
    """Claude drafts a map: what that costs comes first, and what the source didn't say is marked."""
    fresh(page, EMPTY)
    press(page, "#planBegin [data-map=draft]")
    page.wait("document.querySelector('#draftDlg').open")
    assert page.js("$('#draftBtn').disabled") and focused(page) == "courseSource"
    fill(page, "#courseSource", "Unit 1 Leases\nLessee accounting\nLessor accounting\nUnit 2 Bonds\nBonds payable")
    page.wait("draft.price")
    assert text(page, "#draftBtn").startswith("Draft it (about $0.") and not sent(page, "POST subjects/{}/course/draft")
    looks(page, "draft")
    press(page, "#draftBtn")
    page.wait("draft.going")
    assert "That takes a minute or two." in text(page, "#draftSays") and text(page, "#draftClose") == "Close"
    said = told(page, "Claude's draft is in the table")
    assert said.startswith("Claude's draft is in the table: 2 units, 3 modules and 1 exam. The draft cost "), said
    assert not page.js("$('#draftDlg').open") and table(page) == [["U1", ["U1-M1", "U1-M2"]], ["U2", ["U2-M1"]]]
    assert "U1-M2" in text(page, "#courseNote") and not course_of(EMPTY)
    assert page.js(f"document.querySelector({json.dumps(box(page, 'U1-M2', 'video_min'))}).placeholder") == "?"
    looks(page, "map-drafted", whole=True)
    # What costs nothing to know is asked again for something else; a press before that is in only asks.
    press(page, "#courseDraftBtn")
    assert "What is in the table now makes way for it." in text(page, "#draftSays")
    page.js("net.hold = 'estimate'")
    fill(page, "#courseSource", "Unit 1 Leases")
    assert text(page, "#draftBtn") == "Draft it"
    page.js("net.log = []; $('#draftForm').requestSubmit()")
    page.wait("net.log.some((r) => r.call.includes('course/draft'))")
    # (It is asked once more by itself, a moment after the typing: perhaps that is in already.)
    asked = page.js("net.log.filter((r) => r.call.includes('course/draft')).map((r) => r.call.split('/').at(-1))")
    assert set(asked) == {"draft?estimate=1"}, asked
    page.js("net.letGo()")
    page.wait("draft.price")

    # It fails: that is said where they asked for it. Or they have gone on to another subject: the draft waits for them.
    page.js("net.fail = 'draft$'")
    press(page, "#draftBtn")
    page.wait("document.querySelector('#draftProblem').textContent")
    assert "Can't reach the app" in text(page, "#draftProblem") and page.js("$('#draftDlg').open")
    page.js("net.fail = ''; net.hold = 'draft$'")
    press(page, "#draftBtn")
    page.wait("draft.going")
    page.click("#draftClose")
    choose(page, BASICS)
    settled(page)
    page.js("openMap()")
    page.wait("mapEdit?.subject === state.subjectId")
    page.click("#courseDraftBtn")
    page.wait("document.querySelector('#draftDlg').open")
    assert page.js("$('#courseSource').value") == "", "what was typed for the other subject isn't for this one"
    assert text(page, "#draftSays").startswith("Claude is writing the course map for Spreadsheets.")
    page.click("#draftClose")
    page.js("net.letGo()")
    said = told(page, "is drafted")
    assert said.startswith("The course map for Spreadsheets is drafted: 2 units, 3 modules and 1 exam. "
                           "It waits on that subject's Plan tab"), said
    assert page.js("state.course.course.provider") == "Summit"
    assert [u["code"] for u in course_of(BASICS)["units"]] == ["A1", "A2", "A3"]
    choose(page, EMPTY)
    settled(page)
    page.wait("document.querySelector('#coursePanel').checkVisibility()")
    assert text(page, "#courseSummary") == "You have changes there that aren't saved yet."
    open_map(page)
    assert table(page)[0] == ["U1", ["U1-M1", "U1-M2"]]
    # Or only to another page, and there is nothing in the way of the draft there: it is put in the table, and that is said.
    fill(page, box(page, "U1-M1", "title"), "What a lessee does")
    press(page, "#courseDraftBtn")
    assert page.js("$('#courseSource').value") == "Unit 1 Leases"
    page.wait("draft.price")
    page.js("net.hold = 'draft$'")
    press(page, "#draftBtn")
    page.wait("draft.going")
    page.click("#draftClose")
    page.click("#courseBack")
    page.js("net.letGo()")
    told(page, "The course map is drafted: 2 units, 3 modules and 1 exam.",
         "It is on the Plan tab, for you to look over and save.")
    open_map(page)
    assert value(page, "U1-M1", "title") == "Lessee accounting"
    undo(page)
    assert value(page, "U1-M1", "title") == "What a lessee does"
    # What was typed and not saved can be had back also when it has made way for a draft while they were at another subject.
    for back_first in (False, True):
        fill(page, box(page, "U1-M1", "title"), "What a lessee does")
        page.js("net.hold = 'draft$'; draft.price = null")
        press(page, "#courseDraftBtn")
        press(page, "#draftBtn")
        page.wait("draft.going")
        page.click("#draftClose")
        choose(page, BASICS)
        settled(page)
        page.js("net.letGo()")
        told(page, "The course map for Spreadsheets is drafted")
        if not back_first:
            undo(page)
        choose(page, EMPTY)
        settled(page)
        open_map(page)
        if back_first:
            assert value(page, "U1-M1", "title") == "Lessee accounting"
            undo(page)
        assert value(page, "U1-M1", "title") == "What a lessee does"
    # What it makes is a course's map. Whoever has a book is told what does that for nothing.
    choose(page, LEDGER)
    settled(page)
    open_map(page)
    press(page, "#courseDraftBtn")
    assert "For a book, paste its contents page under “Paste a table” instead" in text(page, "#draftSays")
    looks(page, "draft-book")
    page.click("#draftClose")
    print("ok  a draft says what it costs before it is made, marks what it lacks, and waits for them if they have gone on")


def check_text(page):
    """As text, for those who want that; and nothing the table doesn't show is lost by using it."""
    fresh(page, address=MAP)
    fill(page, box(page, "A1-M1", "videos"), "7")
    press(page, "#courseTextBtn")
    page.wait("document.activeElement.id === 'courseText'")
    typed = page.js("$('#courseText').value")
    assert '"videos": 7' in typed and '"notes": "A made-up course' in typed and '"note": "rushed"' in typed
    assert not shown(page, "#courseTable") and not shown(page, "#coursePasteBtn")
    looks(page, "map-text")
    fill(page, "#courseText", typed.replace('"videos": 7', '"videos": '))
    page.wait("document.querySelector('#courseTextProblems li')")
    said = text(page, "#courseTextProblems li")
    assert "isn't valid JSON" in said and "line" in said, said
    press(page, "#courseTextBtn")
    told(page, "The table can't show this yet.")
    assert shown(page, "#courseText")
    fill(page, "#courseText", typed.replace('"videos": 7', '"videos": 8, "teacher": "Kim"'))
    checked(page)
    press(page, "#courseTextBtn")
    page.wait("document.querySelector('#courseTable').checkVisibility()")
    assert value(page, "A1-M1", "videos") == "8"
    fill(page, box(page, "A1-M1", "videos"), "9")
    leave(page)
    checked(page)
    press(page, "#courseSaveBtn")
    page.wait("document.querySelector('#followDlg').open || !mapHasWork()")
    first = course_of(BASICS)["units"][0]["modules"][0]
    assert (first["videos"], first["teacher"]) == (9, "Kim") and course_of(BASICS)["notes"].startswith("A made-up course")
    # A file that can't be shown as a table opens as text, and can be put right there.
    fresh(page, BROKEN, MAP)
    assert shown(page, "#courseText") and page.js("$('#courseText').value") == '{"units": ['
    fill(page, "#courseText", json.dumps(PAYROLL))
    page.wait("mapEdit.tidied")
    press(page, "#courseTextBtn")
    page.wait("document.querySelector('#courseTable').checkVisibility()")
    assert [u[0] for u in table(page)] == ["P1", "P2"]
    print("ok  the map can be edited as text, which says where it is wrong; nothing is lost by going to the table and back")


# ---------------------------------------------------------------------------
# Saving it
# ---------------------------------------------------------------------------

def first_day(task: str) -> str:
    return next(day for day, entries in sorted(plan_of(BASICS)["schedule"].items()) if task in [e["task"] for e in entries])


def check_follow(page):
    """With a plan, saving shows what would change in it, and asks once."""
    from tutor import plan as P
    fresh(page, address=MAP)
    P.complete(ids[BASICS], "A2-M1-mcq", correct=18, total=22)
    was = plan_of(BASICS)["tasks"]
    press(page, box(page, "A3", "add"))
    page.send("Input.insertText", text="Leases")
    fill(page, box(page, "Leases", "video_min"), "50")
    fill(page, box(page, "A2-M2", "mcqs"), "50")
    leave(page)
    checked(page)
    press(page, "#courseSaveBtn")
    page.wait("document.querySelector('#followDlg').open")
    said = text(page, "#followBody")
    for words in ("On the plan from now on: ", "Watch A3-M2 Leases videos", "With another time: ",
                  "Everything fits before your exam then."):
        assert words in said, (words, said)
    assert course_of(BASICS)["units"][1]["modules"][1]["mcqs"] == 50
    assert plan_of(BASICS)["tasks"] == was, "the map is saved, the plan as it was"
    looks(page, "follow")
    press(page, "#followNot")
    assert told(page, "The map is saved") and says(page, "Saved.")
    press(page, "#courseBack")
    page.js("scroller().scrollTop = scroller().scrollHeight")  # (where it is clear of that notice)
    press(page, "#courseFollow")
    page.wait("document.querySelector('#followDlg').open")
    press(page, "#followBtn")
    assert told(page, "The plan follows") == "The plan follows the course map now."
    assert "A3-M2-videos" in [t["id"] for t in plan_of(BASICS)["tasks"]] and shown(page, "#planMain")
    assert task_of(BASICS, "A2-M1-mcq")["result"]["correct"] == 18, "what was done stays done"
    assert not shown(page, "#courseFollow")
    undo(page)
    assert "A3-M2-videos" not in [t["id"] for t in plan_of(BASICS)["tasks"]]
    page.wait("document.querySelector('#courseFollow').checkVisibility()")

    # A module with another code: is it the same one? They have done something of it.
    fresh(page, address=MAP)
    P.complete(ids[BASICS], "A2-M1-mcq", correct=18, total=22)
    fill(page, box(page, "A2-M1", "title"), "Bad debts, estimated")
    fill(page, box(page, "A2-M1", "code"), "A2-M7")
    leave(page)
    checked(page)
    press(page, "#courseSaveBtn")
    page.wait("document.querySelector('#followDlg').open")
    asked = texts(page, "#followBody legend")
    assert asked == ["Is “A2-M1 Bad debts” now “A2-M7 Bad debts, estimated”?"], asked
    looks(page, "follow-question")
    press(page, "#followBody label:last-of-type")
    page.wait("document.querySelector('#followBody').innerText.includes('they stay in what you have done')")
    press(page, "#followBody label:first-of-type")
    page.wait("!document.querySelector('#followBody').innerText.includes('they stay in what you have done')")
    # They change their mind before the server has said what the first answer does: it goes by the last one.
    page.js("net.hold = 'from-map$'")
    page.click("#followBody label:last-of-type")
    page.click("#followBody label:first-of-type")
    page.js("net.letGo()")
    page.wait("!$('#followBtn').disabled")
    assert "they stay in what you have done" not in text(page, "#followBody")
    press(page, "#followBtn")
    told(page, "The plan follows the course map now.")
    assert task_of(BASICS, "A2-M7-mcq")["result"]["correct"] == 18

    # The plan is a course's, and the map a book's by now: it says so, and what to do.
    open_map(page)
    press(page, "#courseTable [data-do=book]")
    leave(page)
    checked(page)
    press(page, "#courseSaveBtn")
    assert told(page, "The course map is saved.").endswith("so it stays as it is until you start it over in Plan settings.")
    # Only names have changed: there is nothing to ask. But something was done of a module that may be another one now.
    fresh(page, address=MAP)
    fill(page, box(page, "A2-M1", "title"), "Bad debts and write-offs")
    leave(page)
    checked(page)
    press(page, "#courseSaveBtn")
    assert told(page, "The course map is saved") == "The course map is saved, and the plan has taken it over."
    assert not page.js("$('#followDlg').open") and page.js("state.view") == "plan"
    assert task_of(BASICS, "A2-M1-videos")["title"] == "Watch A2-M1 Bad debts and write-offs videos"
    assert "Watch A2-M1 Bad debts and write-offs videos" in page.js("document.querySelector('#planUpcoming').textContent")
    P.complete(ids[BASICS], "A2-M1-videos")
    fill(page, box(page, "A2-M1", "title"), "Counting stock")
    leave(page)
    checked(page)
    press(page, "#courseSaveBtn")
    page.wait("document.querySelector('#followDlg').open")
    asked = texts(page, "#followBody legend")
    assert asked == ["Is “A2-M1 Bad debts and write-offs” now “A2-M1 Counting stock”?"], asked
    press(page, "#followNot")
    # The same modules in another order: the plan comes in that order too, once they have said so.
    fresh(page, address=MAP)
    assert first_day("A1-M1-mcq") < first_day("A1-M2-mcq")
    press(page, box(page, "A1-M2", "up"))
    checked(page)
    press(page, "#courseSaveBtn")
    page.wait("document.querySelector('#followDlg').open")
    said = page.js("[...document.querySelectorAll('#followBody section')].map((s) => s.innerText.split(/\\n+/))")
    assert said == [["In this order from now on", "A1-M2 Adjusting entries", "A1-M1 Debits and credits"]], said
    looks(page, "follow-order")
    press(page, "#followBtn")
    told(page, "The plan follows the course map now.")
    assert first_day("A1-M2-mcq") < first_day("A1-M1-mcq")
    print("ok  a changed map says what it would change in the plan, asks once, and Update the plan can be undone")


def check_clash(page):
    """Saved somewhere else meanwhile; and an answer that was lost."""
    from tutor import coursemap
    other = json.dumps(PAYROLL | {"provider": "Harbor Prep, the other one"})
    for take, provider in ((1, "Summit"), (2, "Harbor Prep, the other one")):
        fresh(page, address=MAP)
        fill(page, box(page, "A1-M1", "title"), "Debits, credits and why")
        coursemap.course_path(ids[BASICS]).write_text(other, encoding="utf-8")
        checked(page)
        press(page, "#courseSaveBtn")
        page.wait("document.querySelector('#courseClash').checkVisibility()")
        assert text(page, "#courseClash p") == (
            "The course map was saved somewhere else after you began here. Which one should it be?")
        if take == 1:
            looks(page, "map-clash")
        press(page, f"#courseClash button:nth-child({take})")
        page.wait("!mapHasWork()")
        if page.js("$('#followDlg').open"):
            press(page, "#followNot")
        assert course_of(BASICS)["provider"] == provider and not shown(page, "#courseClash")
        assert page.js("mapEdit.course.provider") == provider
    undo(page)
    assert page.js("[mapEdit.course.provider, mapHasWork()]") == ["Summit", True], "what they had typed isn't lost either"

    fresh(page, UNPLANNED, MAP)
    fill(page, box(page, "P1-M1", "title"), "Gross pay, step by step")
    leave(page)
    checked(page)
    page.js("net.lose = 'PUT .*/course$'")
    press(page, "#courseSaveBtn")
    told(page, "Can't reach the app")
    assert course_of(UNPLANNED)["units"][0]["modules"][0]["title"] == "Gross pay, step by step"
    page.js("net.lose = ''")
    press(page, "#courseSaveBtn")
    told(page, "The course map is saved.")
    assert not page.js("$('#courseClash').checkVisibility()"), "it was theirs, so there is nothing to ask"
    forgive(page, "409")
    print("ok  a map that was saved somewhere else meanwhile isn't written over unasked, and a lost answer is no such case")


def check_failures(page):
    waits = "document.querySelector('#courseWait').checkVisibility()"
    fresh(page, address=MAP, until=waits, hold="/course$")
    assert text(page, "#courseWait p") == "Getting the course map…" and not shown(page, "#courseAgainBtn")
    assert not shown(page, "#courseTable") and not shown(page, ".save-bar")
    page.js("net.letGo()")
    page.wait("mapEdit")
    assert table(page) == BASICS_MAP and not shown(page, "#courseWait")
    fresh(page, address=MAP, until="mapPage.trouble", fail="/course$")
    assert text(page, "#courseWait p").startswith("The course map couldn't be loaded. Can't reach the app")
    assert not shown(page, "#courseTable")
    looks(page, "map-trouble")
    page.js("net.fail = ''")
    press(page, "#courseAgainBtn")
    page.wait("mapEdit")
    assert table(page) == BASICS_MAP
    # It is asked for again whenever the page opens: they may be typing when that answer comes.
    fresh(page)
    page.js("net.hold = '/course$'")
    open_map(page)
    fill(page, box(page, "A1-M1", "title"), "Debits")
    page.js("window.typed = document.activeElement; net.letGo()")
    page.wait("!net.held.length")
    page.js("new Promise((done) => setTimeout(done, 200))")
    page.send("Input.insertText", text=" first")
    assert page.js("[typed.value, typed === document.activeElement]") == ["Debits first", True]
    # The last subject's map arrives when another one is on show.
    page.js("net.hold = 'bookkeeping-basics/course$'; void loadCourse()")
    choose(page, QUESTIONS)
    page.wait("state.course")
    page.js("showView('session')")
    page.js("net.letGo()")
    page.js("new Promise((done) => setTimeout(done, 200))")
    assert page.js("state.course.course.units[0].code") == "Q1"
    # A failed save keeps everything, here and in the browser.
    fresh(page, address=MAP)
    fill(page, box(page, "A1-M1", "videos"), "7")
    page.js("net.fail = 'PUT'")
    press(page, "#courseSaveBtn")
    told(page, "Can't reach the app")
    assert value(page, "A1-M1", "videos") == "7" and says(page, "Not saved yet.") and page.js("!!keptMaps()[state.subjectId]")
    page.js("net.fail = ''")
    # Saved before the server has looked over what was added last: the code that this gets is no change that isn't saved.
    fresh(page, UNPLANNED, MAP)
    page.js("net.hold = 'check=1$'")
    press(page, box(page, "P1", "add"))
    page.send("Input.insertText", text="Bonuses")
    press(page, "#courseSaveBtn")
    page.js("net.letGo()")
    told(page, "The course map is saved.")
    page.js("new Promise((done) => setTimeout(done, 800))")
    assert course_of(UNPLANNED)["units"][0]["modules"][-1]["title"] == "Bonuses"
    assert not page.js("mapHasWork() || localStorage.getItem('tutor.maps')"), text(page, "#courseSummary")
    # The same when the server's answer comes while the button is held down. (A unit's new code has it look that over at once.)
    open_map(page)
    fill(page, box(page, "P1", "code"), "R1")
    press_slowly(page, "#courseSaveBtn")
    page.wait("!mapPage.open")
    page.js("new Promise((done) => setTimeout(done, 800))")
    assert course_of(UNPLANNED)["units"][0]["code"] == "R1"
    assert not page.js("mapHasWork() || localStorage.getItem('tutor.maps')"), text(page, "#courseSummary")
    print("ok  a map that is slow, can't be had or can't be saved says so and loses nothing; another subject's is never shown")


def check_gone_on(page):
    """What comes late leaves whoever has gone on to something else where they are."""
    def save_late(name: str) -> None:
        fresh(page, name, MAP)
        fill(page, "#courseTable .map-row .videos input", "9")
        fill(page, "#courseTable .map-row .video_min input", "200")
        leave(page)
        checked(page)
        page.js("net.hold = 'PUT .*/course$'")
        press(page, "#courseSaveBtn")
        page.wait("net.held.length")

    for name, then in ((BASICS, "The Plan tab can update the plan to it: see the course map there."),
                       (UNPLANNED, "The Plan tab makes a plan from it.")):
        save_late(name)
        page.js("showView('progress'); net.letGo()")
        said = told(page, "The course map is saved.")
        assert said == f"The course map is saved. {then}", (name, said)
        assert page.js("state.view") == "progress" and not page.js("$('#followDlg').open")
    save_late(BASICS)
    choose(page, QUESTIONS)
    settled(page)
    page.js("net.letGo()")
    page.wait("!keptMaps()[Object.keys(keptMaps())[0]]")
    assert page.js("state.course.course.units[0].code") == "Q1" and not page.js("$('#followDlg').open")
    # What they typed after they had pressed Save isn't saved, and is there when they are back.
    save_late(BASICS)
    fill(page, box(page, "A1-M1", "title"), "Typed while it was being saved")
    choose(page, QUESTIONS)
    settled(page)
    page.js("net.letGo()")
    page.js("new Promise((done) => setTimeout(done, 200))")
    choose(page, BASICS)
    settled(page)
    assert "You have changes there that aren't saved yet." in text(page, "#courseSummary")
    open_map(page)
    assert value(page, "A1-M1", "title") == "Typed while it was being saved"
    # What was made of a pasted table, when the map of another subject is on its way.
    fresh(page, address=MAP)
    press(page, "#coursePasteBtn")
    page.js("net.hold = 'course(/table)?$'")
    fill(page, "#pasteText", "Leases\t3")
    page.wait("net.held.length")
    choose(page, QUESTIONS)
    page.wait("state.detail && state.plan?.exists")
    page.js("openMap()")
    page.wait("!mapEdit")
    page.js("net.held.shift()()")
    page.js("new Promise((done) => setTimeout(done, 200))")
    page.js("net.letGo()")
    page.wait("mapEdit")
    assert table(page)[0][0] == "Q1" and not notices(page) and not page.js("$('#pasteDlg').open")
    print("ok  an answer that comes late leaves whoever has gone on to something else where they are")


CHECKS = [check_paste, check_paste_into, check_draft, check_text, check_follow, check_clash, check_failures, check_gone_on]

if __name__ == "__main__":
    run(CHECKS, "course map tools")
