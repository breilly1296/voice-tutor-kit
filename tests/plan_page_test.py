"""Check the Plan tab in a real (headless) browser, on made-up subjects whose plans are in every state (planner_page.py). The
Calendar and the course map have tests of their own. Skipped, saying so, where there is no Chrome or Edge.

    .venv\\Scripts\\python tests\\plan_page_test.py [folder for screenshots, or -] [names of checks...]
"""

from datetime import datetime, timedelta

from planner_page import (BASICS, BEHIND, BROKEN, CLUB, EMPTY, EXAM_DAY, FINISHED, LEDGER, PAST, QUESTIONS, SHORT, UNPLANNED,
                          choose, fill, focused, forgive, fresh, ids, looks, notices, plan_of, press, put_back, resize, run,
                          sent, settled, shown, task_of, text, texts, told, turn_to, undo)

NOW = "#planToday .plan-item.now"


def row(task: str) -> str:
    return f'#view-plan .plan-item[data-task="{task}"]'


def do(page, task: str, what: str) -> None:
    """Presses a button of an item on today's list, unfolding the item first if that is what it takes."""
    if not shown(page, f'{row(task)} [data-do="{what}"]'):
        press(page, f'{row(task)} [data-do="unfold"]')
    press(page, f'{row(task)} [data-do="{what}"]')


def in_form(page, name: str) -> str:
    return page.js(f"""document.querySelector('.item-form [data-do="{name}"]').value""")


def log_of(name: str) -> list[dict]:
    return plan_of(name)["log"]


def study_day(n: int = 0):
    from tutor.store import study_date
    return study_date() + timedelta(days=n)


# ---------------------------------------------------------------------------
# What it says
# ---------------------------------------------------------------------------

def check_today(page):
    fresh(page)
    assert text(page, "#planTodayTitle").startswith("Today, ") and text(page, "#planTodaySub") == "1h 52m to go."
    first = text(page, NOW)
    for words in ("Watch A1-M1 Debits and credits videos", "Summit Concept videos · 1h 52m", "A part of it: 2h 12m in all.",
                  "In A1, expand M1 Debits and credits and open Concept Videos. Today: videos 1 to 5 of 6."):
        assert words in first, (words, first)
    assert texts(page, f"{NOW} .item-acts > *") == [
        "Open A1 in Summit", "Did today's part", "Finished all of it", "Did some of it", "Leave out"]
    assert page.js(f"""(({{ href, target, rel }}) => [href, target, rel])(document.querySelector('{NOW} a'))""") == [
        "https://learn.example.com/units/a1", "_blank", "noopener noreferrer"]
    # The circle is a checkbox to everybody: 28 px to look at, 40 to press.
    circle = page.js(f"""(() => {{ const t = document.querySelector('{NOW} .tick'), at = (e) => e.getBoundingClientRect();
        return [t.getAttribute("role"), t.getAttribute("aria-checked"), t.getAttribute("aria-label"), at(t).width, at(t).height,
          at(t.firstElementChild).width]; }})()""")
    assert circle == ["checkbox", "false", "Watch A1-M1 Debits and credits videos", 40, 40, 28], circle
    assert text(page, "#planDays") == "45 days to your exam"
    assert text(page, "#planPace").startswith("On track. The work is done by ")
    assert "sooner than it has to be." in text(page, "#planPace") and text(page, "#planPct") == "0% done: 0m of 35h 15m."
    assert not shown(page, "#planHelp") and not shown(page, "#planNotes") and not shown(page, "#planLeftOut")
    days = texts(page, "#planUpcoming .day h3")
    assert len(days) == 7 and texts(page, "#planUpcoming .day:first-child .day-line")[:2] == [
        "Summit Watch A1-M1 Debits and credits videos (part) 20m", "Tutor Teach back A1-M1 Debits and credits 15m"], days
    resize(page, 1440, 900)
    lefts = page.js("""[...new Set([...document.querySelectorAll('#planUpcoming .day')]
        .map((d) => Math.round(d.getBoundingClientRect().left)))]""")
    assert len(lefts) == 2, "what is coming up is in two columns on a wide screen"
    looks(page, "plan", whole=True)
    print("ok  today comes first: what to do now, where, how long and how much of it; the days ahead in two columns")


def check_states(page):
    """Every state a plan can be in, in one honest sentence, with what would help."""
    for name, title, sub, pace, helps in (
        (BEHIND, "6 days to your exam", "45m to go.", "Behind. 16h 29m of work no longer fits before your exam. "
         "No amount of time a day would fit all of it: move the date, or leave something out.", ["Move the date"]),
        (EXAM_DAY, "Today is your exam", "Exam today. Good luck.",
         "Nothing more is planned, and what wasn't done no longer matters.", []),
        (PAST, "Your exam was 3 days ago", "Nothing is planned any more.",
         "With a new date, what is still open is planned up to it.", ["Set a new date"]),
        (FINISHED, "20 days to your exam", "That's all for today: 5h 16m.",
         "All done. Nothing is left to do on the plan. What is coming up is extra practice with the tutor.", []),
        (LEDGER, "30 days to your finish date", "45m to go.", "On track. The work is done by ", []),
    ):
        fresh(page, name)
        assert text(page, "#planDays") == title, name
        assert text(page, "#planTodaySub").startswith(sub), (name, text(page, "#planTodaySub"))
        assert text(page, "#planPace").startswith(pace), (name, text(page, "#planPace"))
        assert texts(page, "#planHelp button") == helps, name
        assert text(page, "#planStartBtn") == ("Start today's session" if name in (BEHIND, LEDGER) else "Start a session")
        assert shown(page, "#planPct") == (name != EXAM_DAY), "how much was done is no news on that day"
        assert shown(page, "#planDayBtn") == (name not in (EXAM_DAY, PAST))
        assert shown(page, "#planNext") == (name not in (EXAM_DAY, PAST))
        looks(page, f"plan-{name.lower().replace(' ', '-')}", whole=True)
    assert text(page, f"{NOW} .item-meta") == "Book Read · 45m" and "24 pages" in text(page, NOW)
    assert text(page, "#planSettingsForm .goal-date") == ""
    assert page.js("$('#planSettingsForm .goal-date').textContent") == "Finish by"
    print("ok  behind, on the exam's day, after it, with nothing left, for a book: a sentence each, that says what would help")


def check_behind(page):
    """What doesn't fit is named, and can be made to fit from there."""
    fresh(page, BEHIND)
    assert texts(page, "#planNotes section:first-child li:first-child p") == [
        "Work through P1-M1 Gross pay misses 25m", "no time left before the exam"]
    assert len(texts(page, "#planNotes li")) == 4 and texts(page, "#planNotes section:first-child > button") == ["Show all 30"]
    press(page, '#planNotes [data-do="all"]')
    assert len(texts(page, "#planNotes li")) == 30 and focused(page) == "all"
    press(page, '#planNotes [data-do="all"]')
    # A day that an item longer than it has to itself: its time can be raised from here.
    assert "Simulated Exam 1 takes 4h in one go." in texts(page, "#planNotes section p")[8]
    press(page, '#planNotes [data-do="long SE1"]')
    said = told(page, "has 4h now.")
    assert len(texts(page, "#planNotes section")) == 2 and plan_of(BEHIND)["overrides"], said
    undo(page)
    assert len(texts(page, "#planNotes section")) == 3 and not plan_of(BEHIND)["overrides"], "Undo: the usual time again"
    # Leaving something out, from the list of what doesn't fit.
    press(page, '#planNotes [data-do="skip P1-M2-videos"]')
    told(page, "Left out: Watch P1-M2 Deductions videos.")
    assert "Watch P1-M2 Deductions videos" not in " ".join(texts(page, "#planNotes li"))
    assert text(page, "#planLeftOut summary") == "Left out: 1 item"
    press(page, "#planLeftOut summary")
    press(page, '#planLeftOut [data-do="back"]')
    told(page, "Back on the plan: Watch P1-M2 Deductions videos.")
    assert not shown(page, "#planLeftOut")
    press(page, '#planHelp [data-do="date"]')
    assert focused(page) == "psExam" and page.js("$('#planSettings').open")
    # Of an item that is planned in part, it is the rest that doesn't fit.
    page.js("changePlan('', { weekday_min: 70, weekend_min: 70 }, state.subjectId, 'PATCH')")
    settled(page)
    line = "#planNotes section:first-child li:first-child"
    assert texts(page, f"{line} p") == ["Watch P1-M2 Deductions videos (part) 20m", "no time left before the exam"]
    press(page, f"{line} [data-open]")
    page.wait("document.querySelector('#itemBody .item-alone')")
    planned = next(e["minutes"] for es in plan_of(BEHIND)["schedule"].values() for e in es if e["task"] == "P1-M2-videos")
    said = texts(page, "#itemBody .item-alone > p")[1]
    assert said.startswith("Planned for "), said
    assert said.endswith(f" ({planned}m). The rest doesn't fit: no time left before the exam."), said
    press(page, "#itemClose")
    # Where some more time a day is enough, that is offered, and can be taken back.
    fresh(page, SHORT)
    words, = texts(page, "#planHelp button")
    more = plan_of(SHORT)["short_per_day"]
    assert words == f"Study {'1h' if more == 60 else f'{more}m'} more a day", words
    assert "more a day would fit it in." in text(page, "#planPace")
    press(page, '#planHelp [data-do="more"]')
    told(page, "on a weekday and", "on a weekend day now.")
    assert plan_of(SHORT)["weekday_min"] == plan_of(SHORT)["weekend_min"] == 60 + more
    assert not text(page, "#planPace").startswith("Behind.") and not shown(page, "#planHelp")
    undo(page)
    assert plan_of(SHORT)["weekday_min"] == 60 and text(page, "#planPace").startswith("Behind.")
    # A weekend that is off stays off.
    page.js("changePlan('', { weekend_min: 0 }, state.subjectId, 'PATCH')")
    settled(page)
    press(page, '#planHelp [data-do="more"]')
    told(page, "on a weekday now.")
    assert plan_of(SHORT)["weekend_min"] == 0 and not text(page, "#planPace").startswith("Behind.")
    undo(page)
    # With a time of its own on every day, more on the usual ones would be no help, so that isn't offered.
    page.js(f"changePlan('', {{ day: '{study_day()}', day_to: '{study_day(13)}', day_min: 60 }}, state.subjectId, 'PATCH')")
    settled(page)
    assert " more a day, also on the days with a time of their own, would fit it in." in text(page, "#planPace")
    assert not shown(page, "#planHelp")
    print("ok  what doesn't fit is named with the reason; more time, another date or leaving it out is a press away")


def check_no_plan(page):
    """Without a plan the tab says in two sentences what one does, and starts with the course map."""
    fresh(page, EMPTY)
    said = text(page, "#planEmptyText")
    assert said.count(". ") + 1 == 2 and "course map" in said and "over the days up to your exam" in said, said
    assert texts(page, "#planBegin button") == ["Paste a table", "Draft it with Claude", "Fill it in"]
    assert "You don't need any of this to study." in text(page, "#planBegin") and not shown(page, "#planBuild")
    assert texts(page, ".tab") == ["Plan", "Session", "Progress", "Materials"], "no calendar without a plan"
    looks(page, "plan-none")
    # Studied at its own pace it is left alone: it opens on Session, with nothing said about plans.
    fresh(page, EMPTY, "")
    assert page.js("state.view") == "session" and notices(page) == []
    fresh(page, CLUB, "")
    assert texts(page, ".tab") == ["Session", "Ideas", "Materials"], texts(page, ".tab")

    fresh(page, BROKEN)
    assert "First the course map has to be put right" in text(page, "#planEmptyText")
    assert text(page, "#courseSummary") == "It can't be used as it is: 1 thing to put right."
    assert not shown(page, "#planBuild") and not shown(page, "#planBegin")
    looks(page, "plan-map-broken")
    print("ok  without a plan the tab says what one does and how it starts, without nagging; a book club has no such tab")


def check_build(page):
    fresh(page, UNPLANNED)
    assert shown(page, "#planBuild") and not shown(page, "#planBegin")
    looks(page, "plan-to-build")
    press(page, "#planBuildBtn")
    assert text(page, "#pbProblem") == "Pick the date of your exam." and focused(page) == "pbExam"
    turn_to(page, "#pbExam", study_day().isoformat())
    assert text(page, "#pbProblem") == "", "what was wrong is gone as soon as it is changed"
    press(page, "#planBuildBtn")
    assert text(page, "#pbProblem") == "That day is today or has passed. Pick a later one."
    turn_to(page, "#pbExam", study_day(4000).isoformat())
    press(page, "#planBuildBtn")
    assert text(page, "#pbProblem") == "That is more than five years ahead."
    turn_to(page, "#pbExam", study_day(60).isoformat())
    for box, typed, problem in (("#pbWeekday", "soon", "Minutes, please: 90, or 1h 30m."),
                                ("#pbWeekday", "13h", "12 hours is the most"),
                                ("#pbToday", "17h", "16 hours is the most a day can have.")):
        fill(page, box, typed)
        press(page, "#planBuildBtn")
        assert text(page, "#pbProblem").startswith(problem) and focused(page) == box[1:], (typed, text(page, "#pbProblem"))
        fill(page, box, "")
    fill(page, "#pbWeekend", "0")
    press(page, "#planBuildBtn")
    assert "needs some time" in text(page, "#pbProblem") and not sent(page, "POST subjects/{}/plan")
    fill(page, "#pbWeekday", "1h 30m")
    fill(page, "#pbToday", "45")
    page.key("Enter")
    page.wait("state.plan.exists")
    page.wait("document.activeElement.id === 'planTodayTitle'")
    assert sent(page, "POST subjects/{}/plan") == [
        {"exam_date": study_day(60).isoformat(), "weekday_min": 90, "weekend_min": 0, "today_min": 45}]
    assert shown(page, '.tab[data-view="calendar"]') and text(page, "#planTodaySub").endswith("to go.")
    assert not shown(page, "#planEmpty")
    print("ok  a plan is built from a date and some minutes a day, typed as people type them; what can't be is said at its box")


# ---------------------------------------------------------------------------
# Ticking off
# ---------------------------------------------------------------------------

def check_tick(page):
    fresh(page)
    before = plan_of(BASICS)
    press(page, f"{NOW} .tick")  # a part of it is planned for today: the circle does what "Did today's part" does
    tomorrow = page.js(f"fmtDate('{study_day(1)}')")
    assert told(page, "Part done") == f"Part done: Watch A1-M1 Debits and credits videos. The rest comes on {tomorrow}."
    assert sent(page, "POST subjects/{}/plan/tasks/A1-M1-videos/done") == [{"seen": 0, "part": True}]
    assert text(page, "#planTodaySub").startswith("That's all for today: 1h 52m.") and "part done" in text(page, "#planDone")
    assert page.js("document.querySelector('#planDone .tick').getAttribute('aria-checked')") == "mixed"
    looks(page, "plan-ticked")
    undo(page)
    assert plan_of(BASICS)["log"] == [] and task_of(BASICS, "A1-M1-videos")["done_min"] == 0 and not shown(page, "#planDone")
    assert plan_of(BASICS)["schedule"] == before["schedule"]

    do(page, "A1-M1-videos", "all")
    assert told(page, "Done: ") == "Done: Watch A1-M1 Debits and credits videos."
    assert task_of(BASICS, "A1-M1-videos")["done"]
    assert page.js("document.querySelector('#planDone .tick').getAttribute('aria-checked')") == "true"
    # A tick is taken back with the circle too, or from the item.
    press(page, "#planDone .tick")
    told(page, "Taken back")
    assert log_of(BASICS) == [] and "Watch A1-M1" in text(page, "#planToday")
    do(page, "A1-M1-videos", "all")
    told(page, "Done: ")
    page.js("$('#notices').replaceChildren()")  # (the one of the undo before says the same)
    do(page, "A1-M1-videos", "undo")
    told(page, "Taken back")
    assert log_of(BASICS) == []
    # Videos that the map gives only a time for: some of them are so many minutes.
    from tutor import plan as P
    pl = plan_of(BASICS)
    del P._find(pl, "A1-M1-videos")["items"]
    P.save_plan(ids[BASICS], pl)
    page.js("loadPlan()")
    page.wait("state.plan.today.entries[0].holds.what === 'minutes'")
    do(page, "A1-M1-videos", "some")
    assert texts(page, ".item-form label") == ["How many of its 132 minutes"]
    fill(page, '.item-form [data-do="count"]', "40")
    press(page, '.item-form [data-do="save"]')
    assert told(page, "Part done").endswith("The rest is still for today.")
    assert (task_of(BASICS, "A1-M1-videos")["done_min"], log_of(BASICS)[0]["minutes"]) == (40, 40)
    print("ok  the circle ticks off today's part, Did today's part and Finished all of it say which; Undo takes any of it back")


def check_once(page):
    """Nothing is logged twice, however often it is pressed or sent, and whatever comes to stand under the pointer."""
    fresh(page, QUESTIONS)
    assert page.js("state.plan.today.entries.map((e) => e.task)")[:3] == ["Q1-M1-teachback", "Q1-M1-mcq", "Q1-M1-review"]
    page.js(f"const b = document.querySelector('{NOW} .tick'); b.click(); b.click(); b.click()")
    told(page, "Done: Teach back Q1-M1 Cash")
    page.js(f"document.querySelector('{NOW} .tick').click()")  # what has just come up in its place
    assert not shown(page, ".item-form") and len(log_of(QUESTIONS)) == 1
    assert len(sent(page, "POST subjects/{}/plan/tasks/Q1-M1-teachback/done")) == 1

    # The answer to a tick is lost: pressed again it is found to be done, and isn't done twice.
    fresh(page)
    page.js("net.lose = 'videos/done'")
    press(page, f"{NOW} .tick")
    told(page, "Can't reach the app")
    assert len(log_of(BASICS)) == 1 and shown(page, f"{NOW} [data-do=part]")
    page.js("net.lose = ''")
    press(page, f"{NOW} .tick")
    page.wait("!document.querySelector('#planDone').classList.contains('hidden')")
    assert len(log_of(BASICS)) == 1 and task_of(BASICS, "A1-M1-videos")["done_min"] == 112
    forgive(page, "409")
    print("ok  a double press, a press on what has just moved up, and a tick whose answer was lost: each counts once")


def check_scores(page):
    fresh(page, QUESTIONS)
    do(page, "Q1-M1-mcq", "tick")
    assert focused(page) == "right" and in_form(page, "of") == "20"
    assert texts(page, ".item-form label")[:2] == ["Right", "out of"]
    looks(page, "plan-score")
    for right, of, problem in (("", "20", "How many did you get right?"), ("x", "20", "How many did you get right?"),
                               ("21", "20", "can't be more"), ("9", "", "Out of how many?")):
        fill(page, '.item-form [data-do="right"]', right)
        fill(page, '.item-form [data-do="of"]', of)
        press(page, '.item-form [data-do="save"]')
        assert problem in text(page, ".item-form .problem"), (right, of, text(page, ".item-form .problem"))
    fill(page, '.item-form [data-do="right"]', "9")
    fill(page, '.item-form [data-do="of"]', "20")
    fill(page, '.item-form [data-do="missed"]', "3, 7;12")
    fill(page, '.item-form [data-do="spent"]', "1h 5m")
    page.key("Enter")
    said = told(page, "9 of 20 right")
    assert said == ("Done: Q1-M1 Cash MCQs, first attempt, 9 of 20 right. That is under 60%, so this is on your plan now: "
                    "Rework Q1-M1 (first attempt 45%)."), said
    t = task_of(QUESTIONS, "Q1-M1-mcq")
    assert (t["result"]["correct"], t["result"]["total"], log_of(QUESTIONS)[0]["minutes"]) == (9, 20, 65), t
    assert page.js("state.plan.today.entries.find((e) => e.task === 'Q1-M1-mcq').missed") == ["3", "7", "12"]
    assert "9 of 20 right" in text(page, row("Q1-M1-mcq")) and "1h 05m on the clock" in text(page, row("Q1-M1-mcq"))
    # Put right afterwards: it wasn't that low, and the rework goes again.
    do(page, "Q1-M1-mcq", "fix")
    assert (in_form(page, "right"), in_form(page, "of"), in_form(page, "missed")) == ("9", "20", "3, 7, 12")
    fill(page, '.item-form [data-do="right"]', "19")
    press(page, '.item-form [data-do="save"]')
    assert told(page, "Saved: 19 of 20 right").endswith("Rework Q1-M1 (first attempt 45%) is off your plan again.")
    assert "Q1-M1-rework" not in [t["id"] for t in plan_of(QUESTIONS)["tasks"]]
    # No score, and some of it with its own.
    do(page, "Q1-M2-mcq", "some")
    assert texts(page, ".item-form label")[:2] == ["How many of its 10 questions", "How many right"]
    fill(page, '.item-form [data-do="count"]', "11")
    press(page, '.item-form [data-do="save"]')
    assert text(page, ".item-form .problem") == "There are only 10."
    fill(page, '.item-form [data-do="count"]', "4")
    fill(page, '.item-form [data-do="right"]', "3")
    press(page, '.item-form [data-do="save"]')
    said = told(page, "Part done: Q1-M2 Receivables MCQs, first attempt, 3 of 4 right.")
    assert said.endswith("The rest is still for today."), said
    assert len(texts(page, row("Q1-M2-mcq"))) == 2, "what was done, and what is left of it"
    do(page, "Q1-M2-mcq", "tick")
    page.wait("document.querySelectorAll('.item-form').length === 1")
    press(page, '.item-form [data-do="noscore"]')
    told(page, "Done: Q1-M2 Receivables MCQs, first attempt.")
    t = task_of(QUESTIONS, "Q1-M2-mcq")
    assert t["done"] and (t["result"]["correct"], t["result"]["total"]) == (3, 4), t
    assert page.js("[{ kind: 'mcq' }, { kind: 'exam' }].map((e) => scoreWords(e, { correct: 72, total: 100, estimated: true }))") == [
        "about 72 of 100 right", "score about 72"]
    print("ok  a set asks for its score and what was missed; under 60% a rework goes on the plan, and off it when put right")
    # So do simulations. One holds many answers, so out of how many is asked too; and without a score they are done as well.
    fresh(page)
    for button, title in (("some", "Part done: "), ("all", "Done: ")):
        page.js("openItem({ task: 'A1-M1-tbs', title: 'A1-M1 TBSs' })")
        press(page, f"#itemBody [data-do={button}]")
        asked = texts(page, "#itemBody .item-form label")
        assert asked[-2:] == ["Which ones you missed", "Minutes it took"] and in_form(page, "of") == "", asked
        looks(page, f"item-simulations-{button}")
        if button == "some":
            assert asked[:3] == ["How many of its 2 simulations", "How many right", "out of"], asked
            for name, typed in (("count", "1"), ("right", "7"), ("of", "10")):
                fill(page, f"#itemBody [data-do={name}]", typed)
        press(page, f"#itemBody [data-do={'save' if button == 'some' else 'noscore'}]")
        assert (", 7 of 10 right." in told(page, title)) == (button == "some")
        page.wait("!$('#itemDlg').open")
    t = task_of(BASICS, "A1-M1-tbs")
    assert t["done"] and (t["result"]["correct"], t["result"]["total"]) == (7, 10), t
    print("ok  simulations ask for theirs, and are done without it where it isn't known")


def check_tutor(page):
    """What is done with the tutor starts from its item, and can have been talked through without being done alone."""
    fresh(page, QUESTIONS)
    page.js("window.started = []; startSession = (...what) => started.push(what)")
    assert texts(page, f"{NOW} .item-acts > *") == [
        "Start with the tutor", "Done", "Talked through, not done alone", "Leave out"]
    press(page, f"{NOW} [data-do=start]")
    press(page, "#planStartBtn")
    assert page.js("started") == [["Q1-M1-teachback", "Teach back Q1-M1 Cash"], []]
    press(page, f"{NOW} [data-do=covered]")
    said = told(page, "Talked through")
    again = page.js(f"fmtDate('{study_day(2)}')")
    assert said == f"Talked through: Teach back Q1-M1 Cash. It comes round again on {again}, to do alone.", said
    assert log_of(QUESTIONS)[0]["outcome"] == "covered" and not task_of(QUESTIONS, "Q1-M1-teachback")["done"]
    done = "#planDone .plan-item"
    assert text(page, f"{done} .item-meta") == "Tutor Teach-back · 15m · talked through, not done alone yet"
    assert page.js(f"document.querySelector('{done} .tick').getAttribute('aria-checked')") == "mixed"
    undo(page)
    assert log_of(QUESTIONS) == [] and not shown(page, "#planDone") and "Teach back Q1-M1 Cash" in text(page, NOW)
    # A recall quiz that went badly comes round again as well, but nobody has talked it through with them.
    from tutor import plan as P
    P.complete(ids[QUESTIONS], "Q1-M1-quiz", correct=1, total=5)
    fresh(page, QUESTIONS, again=True)
    assert text(page, f"{done} .item-meta") == "Tutor Quick recall quiz · 10m · too few right, so it comes again · 1 of 5 right"
    looks(page, "quiz-again", whole=True)
    # Asked again the same day, and known.
    P.complete(ids[QUESTIONS], "Q1-M1-quiz", correct=4, total=5)
    fresh(page, QUESTIONS, again=True)
    assert texts(page, f"{done} .item-meta") == ["Tutor Quick recall quiz · 10m · too few right",
                                                 "Tutor Quick recall quiz · 10m · 4 of 5 right"], texts(page, f"{done} .item-meta")
    # The start page says what today's plan begins with, also when nothing of it is done with the tutor.
    fresh(page, BASICS, "#session")
    page.wait("state.plan?.exists && document.querySelector('#startNext').textContent")
    assert text(page, "#startNext") == "On today's plan: Watch A1-M1 Debits and credits videos (1h 52m).", text(page, "#startNext")
    print("ok  a tutor item starts its session, and one that was only talked through comes round again to be done alone")


def check_leave_out(page):
    fresh(page, QUESTIONS)
    do(page, "Q1-M1-mcq", "skip")
    said = told(page, "Left out")
    assert said == ("Left out: Q1-M1 Cash MCQs, first attempt. "
                    "With it: Work through Q1-M1 Cash misses; Recall quiz: Q1-M1 Cash."), said
    undo(page)
    assert "Q1-M1 Cash MCQs" in text(page, "#planToday") and not shown(page, "#planLeftOut")
    do(page, "Q1-M1-mcq", "skip")
    page.wait("document.querySelector('#planLeftOut').checkVisibility()")
    assert text(page, "#planLeftOut summary") == "Left out: 3 items"
    press(page, "#planLeftOut summary")
    assert texts(page, "#planLeftOut li") == ["Q1-M1 Cash MCQs, first attempt 40m Put back",
                                              "Work through Q1-M1 Cash misses 25m along with Q1-M1 Cash MCQs, first attempt",
                                              "Recall quiz: Q1-M1 Cash 10m along with Q1-M1 Cash MCQs, first attempt"]
    looks(page, "plan-left-out")
    press(page, '#planLeftOut [data-do="back"]')
    assert told(page, "Back on the plan") == (
        "Back on the plan: Q1-M1 Cash MCQs, first attempt; Work through Q1-M1 Cash misses; Recall quiz: Q1-M1 Cash.")
    assert not shown(page, "#planLeftOut") and "Q1-M1 Cash MCQs" in text(page, "#planToday")
    print("ok  what is left out says what goes with it, waits in a list, and can be put back")


def clock_back(name: str, minutes: int) -> None:
    """The clock on an item has been running this much longer."""
    from tutor import plan as P
    pl = P.load_plan(ids[name])
    since = datetime.fromisoformat(pl["active"]["since"]) - timedelta(minutes=minutes)
    P.save_plan(ids[name], pl | {"active": pl["active"] | {"since": since.isoformat(timespec="seconds")}})


def check_clock(page):
    """How long something took, by the clock or as they say it."""
    fresh(page, LEDGER)
    do(page, "Ch01-read", "clock")
    page.wait("document.querySelector('.clock-line')")
    assert text(page, f"{NOW} .clock-line p") == "On the clock: less than a minute"
    assert not shown(page, f"{NOW} [data-do=clock]")
    clock_back(LEDGER, 50)
    page.js("loadPlan()")
    page.wait("document.querySelector('.clock-time').textContent === '50m'")
    press(page, f"{NOW} [data-do=stop]")
    page.wait("document.querySelector('[data-do=goon]')")
    assert text(page, f"{NOW} .clock-line p") == "The clock is stopped at 50m"
    looks(page, "plan-clock")
    press(page, f"{NOW} [data-do=goon]")
    page.wait("document.querySelector('[data-do=stop]')")
    press(page, f"{NOW} [data-do=part]")
    assert told(page, "Part done").endswith(" It took 50m.")
    assert [(e["minutes"], e["timed"]) for e in log_of(LEDGER)] == [(50, True)]
    assert "50m on the clock" in text(page, "#planDone .item-meta")
    # A clock that can't be right isn't believed: the planned time counts, and they are asked.
    fresh(page, LEDGER)
    do(page, "Ch01-read", "clock")
    page.wait("document.querySelector('.clock-line')")
    clock_back(LEDGER, 3)
    page.js("loadPlan()")
    page.wait("document.querySelector('.clock-time').textContent === '3m'")
    press(page, f"{NOW} [data-do=part]")
    page.wait("document.querySelector('#planDone .item-form')")
    assert text(page, ".item-form p") == "The clock said 3m, which can't be right, so 45m were counted. How long was it really?"
    assert log_of(LEDGER)[0]["minutes"] == 45 and focused(page) == "spent"
    fill(page, '.item-form [data-do="spent"]', "17:00")
    press(page, '.item-form [data-do="save"]')
    assert text(page, ".item-form .problem") == "That is more than 16 hours."
    fill(page, '.item-form [data-do="spent"]', "0:40")
    press(page, '.item-form [data-do="save"]')
    told(page, "Saved: 40m for Read Ch01 What a ledger is for.")
    assert [(e["minutes"], e["timed"]) for e in log_of(LEDGER)] == [(40, True)] and not shown(page, ".item-form")

    # The course platform opens in a tab of its own, with the clock running until they come back.
    fresh(page)
    press(page, f"{NOW} a")
    page.wait("document.querySelector('.clock-line')")
    assert page.js("went") == ["https://learn.example.com/units/a1"]
    assert sent(page, "POST subjects/{}/plan/timer") == [{"task": "A1-M1-videos", "on": True}]
    page.js("window.dispatchEvent(new Event('focus'))")
    assert not shown(page, ".clock-line.back"), "they haven't been away yet"
    page.js("itemState.away -= 60000; window.dispatchEvent(new Event('focus'))")
    assert text(page, ".clock-line.back p") == "Back from Summit? less than a minute on the clock."
    looks(page, "plan-back")
    press(page, ".clock-line [data-do=yet]")
    assert not shown(page, ".clock-line.back") and text(page, ".clock-line p").startswith("On the clock")
    press(page, ".clock-line [data-do=nocount]")
    page.wait("!document.querySelector('.clock-line')")
    assert page.js("state.plan.timer") is None and log_of(BASICS) == []
    print("ok  the clock runs while they are in the course and says what an item took; one that can't be right is asked about")


def check_today_time(page):
    fresh(page)
    press(page, "#planDayBtn")
    assert focused(page) == "planDayMin" and page.js("$('#planDayMin').value") == "120" and not shown(page, "#planDayUsual")
    looks(page, "plan-today-time")
    fill(page, "#planDayMin", "")
    page.key("Enter")
    assert text(page, "#planDayProblem") == "How many minutes do you have today?"
    fill(page, "#planDayMin", "30")
    page.key("Enter")
    told(page, "Today has 30m now.")
    assert focused(page) == "planDayBtn" and not shown(page, "#planDayForm") and "30m to go" in text(page, "#planTodaySub")
    assert page.js("state.plan.today.entries[0].minutes") == 30
    press(page, "#planDayBtn")
    press(page, "#planDayOff")
    told(page, "Today is a day off now.")
    assert text(page, "#planTodaySub").startswith("A day off. Next is ") and not shown(page, "#planToday")
    undo(page)
    assert plan_of(BASICS)["overrides"] == {study_day().isoformat(): 30}, "Undo puts back the time it had, not the usual one"
    press(page, "#planDayBtn")
    usual = page.js(f"fmtMin(usualTime('{study_day()}'))")
    assert text(page, "#planDayUsual") == f"The usual {usual}"
    press(page, "#planDayUsual")
    told(page, f"Today has {usual} now.")
    assert plan_of(BASICS)["overrides"] == {}
    press(page, "#planDayBtn")
    page.key("Escape")
    assert focused(page) == "planDayBtn" and not shown(page, "#planDayForm")
    print("ok  today's time is changed where it is said, and Undo puts back what it was")


def check_item(page):
    """Any item of the plan opens by itself, and what can be done about it is done there."""
    from tutor import plan as P
    fresh(page)
    P.complete(ids[BASICS], "A1-M2-teachback", study_day(-1))
    page.js("loadPlan()")
    line = '#planUpcoming [data-open="A1-M1-mcq"]'
    page.wait(f"document.querySelector('{line}')")
    press(page, line)
    page.wait("document.querySelector('#itemBody .item-alone')")
    assert text(page, "#itemTitle") == "A1-M1 Debits and credits MCQs, first attempt"
    said = text(page, "#itemBody")
    assert "Planned for" in said and "All 24" in said and texts(page, "#itemBody .item-acts > *") == [
        "Open A1 in Summit", "Done", "Did some of it", "Leave out"], said
    looks(page, "item")
    page.key("Escape")
    page.wait("!$('#itemDlg').open")
    assert focused(page) == "open A1-M1-mcq"
    press(page, line)
    page.wait("document.querySelector('#itemBody .item-alone')")
    press(page, "#itemBody [data-do=all]")
    assert focused(page) == "right"
    fill(page, "#itemBody [data-do=right]", "20")
    looks(page, "item-score")
    page.key("Enter")
    told(page, "Done: A1-M1 Debits and credits MCQs, first attempt, 20 of 24 right.")
    page.wait("!$('#itemDlg').open && document.activeElement !== document.body")
    assert "20 of 24 right" in text(page, "#planDone") and not shown(page, line)
    # The whole plan, unit by unit; and there something done on another day, which can be taken back.
    press(page, "#planAllBox summary")
    page.wait("document.querySelector('#planAll .unit')")
    assert texts(page, "#planAll summary h3") == [
        "A1 The accounting cycle", "A2 Receivables and inventory", "A3 Long-lived assets", "Exams and the last days"]
    step = '#planAll [data-open="A1-M2-teachback"]'
    spoken = page.js(f"document.querySelector('{step}').getAttribute('aria-label')")
    assert text(page, step).startswith("teach-back ✓"), text(page, step)
    assert spoken.startswith("Teach back A1-M2 Adjusting entries, done "), spoken
    looks(page, "plan-whole", whole=True)
    press(page, step)
    page.wait("document.querySelector('#itemBody [data-do=undo]')")
    yesterday = page.js(f"longDate('{study_day(-1)}')")
    assert text(page, "#itemBody .item-alone > p:nth-child(2)") == f"Done on {yesterday}."
    press(page, "#itemBody [data-do=undo]")
    told(page, "Taken back: Teach back A1-M2 Adjusting entries.")
    assert not task_of(BASICS, "A1-M2-teachback")["done"]
    page.wait(f"!document.querySelector('{step}').textContent.includes('✓')")
    page.wait("!$('#itemDlg').open")
    assert focused(page) == "open A1-M2-teachback", "the keyboard is where the item was opened from"
    # So can a part of one, or that it was talked through, from a day gone by.
    P.complete(ids[BASICS], "A2-M1-videos", study_day(-1), minutes=30, finished=False)
    P.complete(ids[BASICS], "A2-M1-teachback", study_day(-1), outcome="covered")
    page.js("loadPlan()")
    for task, words in (("A2-M1-videos", "Undo the last part"), ("A2-M1-teachback", "Undo “talked through”")):
        page.wait(f"""state.planAll.some((u) => u.rows.some((r) => r.items.some((i) => i.task === '{task}'
                      && ['part', 'covered'].includes(i.state))))""")
        page.js(f"openItem({{ task: '{task}', title: '{task}' }})")
        page.wait("document.querySelector('#itemBody .item-alone')")
        assert text(page, "#itemBody [data-do=undo]") == words
        press(page, "#itemBody [data-do=undo]")
        told(page, "Taken back")
        page.wait("!$('#itemDlg').open")
        t = task_of(BASICS, task)
        assert t["done_min"] == 0 and not t.get("covered_on") and all(e["task"] != task for e in log_of(BASICS)), t
        page.js("$('#notices').replaceChildren()")
    # One that can't be had says so, and can be asked for again.
    page.js("net.fail = 'GET .*/tasks/'")
    press(page, step)
    page.wait("document.querySelector('#itemBody button')")
    assert "Can't reach the app" in text(page, "#itemBody")
    page.js("net.fail = ''")
    press(page, "#itemBody button")
    page.wait("document.querySelector('#itemBody .item-alone')")
    press(page, "#itemClose")
    page.wait("!itemAlone")
    # It follows the plan while it is open. What was done of it elsewhere meanwhile isn't ticked off once more, but shown.
    page.js("openItem({ task: 'A2-M2-mcq', title: 'Inventory' })")
    page.wait("itemAlone.item")
    P.complete(ids[BASICS], "A2-M2-mcq", minutes=20)
    press(page, "#itemBody [data-do=all]")
    fill(page, "#itemBody [data-do=right]", "9")
    page.key("Enter")
    told(page, "has changed since: 20m of it are done now. Look again before you tick it off.")
    page.wait("document.querySelector('#itemBody').textContent.includes('20m of ')")
    assert page.js("document.querySelector('#itemBody [data-do=right]').value") == "9", "what was typed is still there"
    page.key("Enter")
    page.wait("!$('#itemDlg').open")
    assert task_of(BASICS, "A2-M2-mcq")["done"]
    forgive(page, "409")
    print("ok  an item opens by itself from anywhere, on whatever day it is, and closes to where it was opened from")


def check_whole(page):
    """The whole plan is asked for once it is opened, and stays as it was left while things are ticked off."""
    fresh(page)
    assert sent(page, "GET subjects/{}/plan") and not sent(page, "GET subjects/{}/plan?full=true")
    press(page, "#planAllBox summary")
    page.wait("document.querySelector('#planAll .unit')")
    assert len(sent(page, "GET subjects/{}/plan?full=true")) == 1
    unfolded = page.js("[...document.querySelectorAll('#planAll .unit')].map((u) => u.open)")
    assert unfolded == [True, False, False, False], "the unit they are in"
    page.js("$('#planAll .unit li p').textContent = 'A1-M1 03_Consolidated_Financial_Statements_and_Eliminations'")
    looks(page, "whole-long")
    # A unit that was left out isn't done.
    from tutor import plan as P
    for t in [t["id"] for t in plan_of(BASICS)["tasks"] if t.get("unit") == "A3"]:
        P.skip(ids[BASICS], t)
    page.js("loadPlan()")
    page.wait("document.querySelector('#planAll .unit:nth-child(3) summary').textContent === 'A3 Long-lived assets left out'")
    press(page, "#planAll .unit:nth-child(2) summary")
    press(page, "#planAll .unit:nth-child(1) summary")
    page.js("scroller().scrollTop = 0")
    press(page, f"{NOW} .tick")
    page.wait("document.querySelector('#planAll [data-open=\"A1-M1-videos\"]').dataset.state === 'part'")
    assert page.js("[...document.querySelectorAll('#planAll .unit')].map((u) => u.open)") == [False, True, False, False]
    press(page, "#planAllBox summary")
    page.wait("!planTab.whole")
    page.js("net.log = []; loadPlan()")
    assert page.js("net.log.map((r) => r.call)") == [f"GET subjects/{ids[BASICS]}/plan"]
    print("ok  the whole plan is asked for when it is opened, and its units stay open or shut while the plan changes")


def check_settings(page):
    fresh(page)
    press(page, "#planSettings summary")
    page.wait("$('#planCopies').textContent.includes('There are none yet.')")
    was = plan_of(BASICS)
    assert page.js("[$('#psExam').value, $('#psWeekday').value, $('#psWeekend').value]") == [was["exam_date"], "120", "240"]
    looks(page, "plan-settings", whole=True)
    fill(page, "#psWeekday", "0")
    fill(page, "#psWeekend", "0")
    press(page, "#planSaveBtn")
    assert "needs some time" in text(page, "#psProblem") and focused(page) == "psWeekday"
    # What is typed there and not saved stays, whatever comes in meanwhile.
    fill(page, "#psWeekday", "1h 15m")
    elsewhere(page, {"weekday_min": 100})
    assert page.js("$('#psWeekday').value") == "1h 15m" and page.js("state.plan.weekday_min") == 100
    fill(page, "#psWeekend", "200")
    turn_to(page, "#psExam", study_day(70).isoformat())
    press(page, "#planSaveBtn")
    told(page, "Saved. What is still to do is laid out again.")
    assert sent(page, "PATCH subjects/{}/plan") == [
        {"exam_date": study_day(70).isoformat(), "weekday_min": 75, "weekend_min": 200}]
    assert text(page, "#planDays") == "70 days to your exam" and page.js("$('#psWeekday').value") == "75"
    undo(page)
    now = plan_of(BASICS)
    assert (now["exam_date"], now["weekday_min"], now["weekend_min"]) == (was["exam_date"], 100, 240)
    assert page.js("['2027-01-01', '2027-01-02', '2027-01-03', '2027-01-04'].map(usualTime)") == [100, 240, 240, 100]
    assert page.js("$('#psWeekday').value") == "100"
    # Nor does the answer to a save take away what was typed since.
    page.js("net.hold = 'PATCH'")
    fill(page, "#psWeekday", "70")
    press(page, "#planSaveBtn")
    fill(page, "#psWeekend", "95")
    page.js("net.letGo()")
    told(page, "Saved. What is still to do is laid out again.")
    page.wait("!$('#planSaveBtn').disabled")
    assert page.js("[$('#psWeekday').value, $('#psWeekend').value]") == ["70", "95"]
    press(page, "#planSaveBtn")
    page.wait("state.plan.weekend_min === 95 && !$('#planSaveBtn').disabled")
    assert plan_of(BASICS)["weekday_min"] == 70
    print("ok  the date and the everyday times are changed in the settings, one at a time or together, and Undo puts them back")


def check_order(page):
    """Whether a module's questions come before it is talked through, or after that."""
    def steps() -> list[str]:
        return texts(page, "#planToday .item-title")[:3]

    def save(order: str) -> None:
        turn_to(page, "#psOrder", order)
        page.js("for (const b of document.querySelectorAll('#notices .notice button:last-child')) b.click()")  # (it lies over Save)
        press(page, "#planSaveBtn")

    fresh(page, QUESTIONS)
    was = plan_of(QUESTIONS)
    assert steps() == ["Teach back Q1-M1 Cash", "Q1-M1 Cash MCQs, first attempt", "Work through Q1-M1 Cash misses"]
    press(page, "#planSettings summary")
    page.wait("document.querySelector('#planCopies button')")
    assert page.js("$('#psOrder').selectedOptions[0].text") == "Talk it through first"
    assert "For each module" in text(page, "#planSettingsForm")
    save("questions")
    told(page, "Saved. In each module the questions come first now, then the teach-back.")
    assert steps() == ["Q1-M1 Cash MCQs, first attempt", "Teach back Q1-M1 Cash", "Work through Q1-M1 Cash misses"]
    looks(page, "plan-order")
    undo(page)
    assert plan_of(QUESTIONS)["tasks"] == was["tasks"] and page.js("$('#psOrder').value") == "talk"
    fill(page, "#psWeekday", "190")
    save("questions")
    told(page, "Saved. What is still to do is laid out again.")
    save("talk")
    told(page, "Saved. In each module the teach-back comes first now, then the questions.")
    save("questions")
    told(page, "Saved. In each module the questions come first now")
    assert sent(page, "PATCH subjects/{}/plan") == [{"questions_first": True}, {"questions_first": False}, {
        "weekday_min": 190, "questions_first": True}, {"questions_first": False}, {"questions_first": True}]
    # What is chosen and not saved stays, whatever comes in meanwhile; and a plan that starts over keeps what was saved.
    turn_to(page, "#psOrder", "talk")
    elsewhere(page, {"weekday_min": 200})
    assert page.js("[$('#psOrder').value, state.plan.weekday_min]") == ["talk", 200]
    # What was chosen on another device isn't taken back by saving something that was being typed here.
    turn_to(page, "#psOrder", "questions")
    fill(page, "#psWeekday", "150")
    elsewhere(page, {"questions_first": False})
    assert page.js("[$('#psWeekday').value, $('#psOrder').value]") == ["150", "talk"]
    save("talk")
    told(page, "Saved. What is still to do is laid out again.")
    assert sent(page, "PATCH subjects/{}/plan")[-1] == {"weekday_min": 150} and not plan_of(QUESTIONS)["questions_first"]
    save("questions")
    told(page, "Saved. In each module the questions come first now")
    press(page, "#planCopies > .row button")
    told(page, "The plan starts over")
    assert plan_of(QUESTIONS)["questions_first"] and steps()[1] == "Teach back Q1-M1 Cash"
    # A book has chapters; and where there are no questions there is nothing to choose.
    fresh(page, LEDGER)
    put_back(QUESTIONS)
    press(page, "#planSettings summary")
    page.wait("document.querySelector('#planCopies button')")
    assert "For each chapter" in text(page, "#planSettingsForm")
    save("questions")
    told(page, "Saved. In each chapter the questions come first now, then the teach-back.")
    page.js("showPlan({ ...state.plan, questions_first: null })")
    assert not shown(page, "#psOrder")
    print("ok  a module's questions can come before its teach-back, with Undo, and a plan that starts over keeps that")


def elsewhere(page, changes: dict) -> None:
    """The plan is changed somewhere else, and this page asks for it again."""
    from tutor import plan as P
    P.update_settings(ids[page.js("currentSubject().name")], **changes)
    page.js("loadPlan()")


def check_copies(page):
    fresh(page)
    do(page, "A1-M1-videos", "all")
    told(page, "Done: ")
    press(page, "#planSettings summary")
    page.wait("document.querySelector('#planCopies button')")
    press(page, "#planCopies > .row button")
    assert told(page, "The plan starts over") == "The plan starts over, with nothing ticked off."
    assert log_of(BASICS) == [] and text(page, "#planPct").startswith("0% done")
    page.wait("document.querySelectorAll('#planCopies li').length === 1")
    assert "Before building the plan again. 1 of" in text(page, "#planCopies li")
    undo(page)
    assert len(log_of(BASICS)) == 1 and page.wait("document.querySelectorAll('#planCopies li').length === 2")
    press(page, "#planCopies li:first-child button")
    told(page, "That plan is back.")
    assert log_of(BASICS) == []
    print("ok  a plan can start over, and each one that was replaced can be put back")


# ---------------------------------------------------------------------------
# Slow and failing requests, and another subject
# ---------------------------------------------------------------------------

def check_failures(page):
    """A plan that can't be had never looks like no plan."""
    trouble = "document.querySelector('#planTrouble').checkVisibility()"
    fresh(page, until=trouble, fail="GET subjects/[^/]*/plan$")
    assert text(page, "#planTrouble p").startswith("Your plan couldn't be loaded. Can't reach the app.")
    assert not shown(page, "#planEmpty") and not shown(page, "#planMain") and shown(page, '.tab[data-view="plan"]')
    looks(page, "plan-trouble")
    page.js("net.fail = ''")
    press(page, "#planAgainBtn")
    page.wait("document.querySelector('#planMain').checkVisibility()")
    assert not shown(page, "#planTrouble")
    page.js("net.fail = 'GET .*/plan$'; loadPlan()")
    assert told(page, "couldn't be refreshed").startswith("The plan couldn't be refreshed, so this is how it was.")
    assert shown(page, "#planMain") and "Watch A1-M1" in text(page, NOW)
    page.js("net.fail = ''; net.log = []")
    press(page, "#notices .notice:last-child button")
    page.wait("net.log.length === 1 && !document.querySelector('.notice')")
    # A damaged file is no missing plan either: nobody is asked to build a new one over it.
    from tutor import plan as P
    P.plan_path(ids[BASICS]).write_text('{"tasks": [', encoding="utf-8")
    fresh(page, again=True, until=trouble)
    assert not shown(page, "#planEmpty") and "it isn't valid JSON" in text(page, "#planTrouble p"), text(page, "#view-plan")
    forgive(page, "500")
    print("ok  a plan that can't be loaded says so and can be asked for again; one that was there stays while a refresh fails")


def check_switch(page):
    """Whatever arrives late belongs to the subject it was asked for."""
    fresh(page)
    page.js("net.hold = 'GET subjects/bookkeeping-basics/plan'; void loadPlan()")
    choose(page, QUESTIONS)
    page.wait("state.plan?.today.entries[0].task === 'Q1-M1-teachback'")
    page.js("net.letGo()")
    settled(page)
    assert "Teach back Q1-M1 Cash" in text(page, NOW) and page.js("state.plan.provider") == "Harbor Prep"
    # Something ticked off just before the switch counts where it was ticked off, and so does its Undo.
    fresh(page)
    page.js("net.hold = 'POST'")
    page.click(f"{NOW} .tick")
    choose(page, QUESTIONS)
    page.wait("state.plan?.today.entries[0].task === 'Q1-M1-teachback'")
    settled(page)
    page.js("net.letGo()")
    told(page, "Part done: Watch A1-M1 Debits and credits videos.")
    assert len(log_of(BASICS)) == 1 and "Teach back Q1-M1 Cash" in text(page, NOW) and not shown(page, "#planDone")
    undo(page)
    assert log_of(BASICS) == [] and "Teach back Q1-M1 Cash" in text(page, NOW)
    # What was open or typed for one subject isn't there for the next.
    fresh(page)
    press(page, "#planAllBox summary")
    page.wait("document.querySelector('#planAll .unit')")
    press(page, "#planSettings summary")
    fill(page, "#psWeekday", "77")
    page.js("scroller().scrollTop = 0")
    press(page, "#planDayBtn")
    choose(page, QUESTIONS)
    page.wait("state.plan?.today.entries[0].task === 'Q1-M1-teachback'")
    assert not shown(page, "#planDayForm") and page.js("[$('#planAllBox').open, $('#planSettings').open]") == [False, False]
    assert page.js("$('#psWeekday').value") == "200"
    choose(page, CLUB)
    settled(page)
    assert page.js("state.view") == "session" and not shown(page, '.tab[data-view="plan"]')
    print("ok  a fast change of subject never shows the last one's plan; what was ticked off before it counts, with its Undo")


def check_stays(page):
    """A refresh changes what has changed: what is typed, unfolded and in focus, and how far down the page is, stay."""
    from tutor import plan as P
    fresh(page, QUESTIONS)
    do(page, "Q1-M2-mcq", "tick")
    page.send("Input.insertText", text="77")
    press(page, f'{row("Q1-practice")} [data-do="unfold"]')
    page.js("const right = document.querySelector('.item-form [data-do=right]'); right.focus(); right.setSelectionRange(1, 1)")
    resize(page, 1280, 500)
    page.js("$('#main').scrollTop = scroller().scrollTop = 160")
    at = page.js("scroller().scrollTop")
    P.complete(ids[QUESTIONS], "Q1-M1-review")  # on another device
    page.js("loadPlan()")
    page.wait("document.querySelector('#planDone').textContent.includes('misses')")
    assert at > 100 and page.js("scroller().scrollTop") == at, (at, page.js("scroller().scrollTop"))
    assert in_form(page, "right") == "77" and focused(page) == "right" and page.js("document.activeElement.selectionStart") == 1
    assert shown(page, f'{row("Q1-practice")} .item-acts')
    resize(page)
    # A row that only goes to another place in its list keeps the keyboard, too.
    assert page.js("""(() => {
        const list = $("#view-plan").appendChild(document.createElement("ul"));
        const rows = (keys) => [...keys].map((key) => ({ key, from: key, draw: () => el("li", {}, el("button", {}, key)) }));
        drawRows(list, rows("abc"));
        const last = list.lastChild.firstChild;
        last.focus();
        drawRows(list, rows("cab"));
        const now = [list.textContent, document.activeElement === last];
        list.remove();
        return now; })()""") == ["cab", True]
    print("ok  a refresh leaves alone what is typed, unfolded and in focus, and how far down the page is")


def check_keyboard(page):
    fresh(page, QUESTIONS)
    page.js(f"document.querySelector('{NOW} .tick').focus()")
    page.key(" ")
    told(page, "Done: Teach back Q1-M1 Cash.")
    page.wait("!document.querySelector('[aria-busy]')")
    went = page.js("document.activeElement.closest('.plan-item')?.dataset.task")
    assert went == "Q1-M1-teachback", "the keyboard went along with the item"
    page.wait("!tooSoon()")
    page.key(" ")
    told(page, "Taken back")
    page.wait("!tooSoon()")
    page.js(f"""document.querySelector('{row("Q1-M1-mcq")} [data-do="unfold"]').focus()""")
    page.key("Enter")
    assert page.js("document.activeElement.getAttribute('aria-expanded')") == "true" and focused(page) == "unfold"
    page.js(f"""document.querySelector('{row("Q1-M1-mcq")} [data-do="tick"]').focus()""")
    page.key(" ")
    assert focused(page) == "right"
    page.js("document.querySelector('.item-form [data-do=cancel]').focus()")
    page.key("Enter")
    assert focused(page) == "tick" and not shown(page, ".item-form")
    print("ok  all of it works from the keyboard, which goes along with an item that moves")


CHECKS = [check_today, check_states, check_behind, check_no_plan, check_build, check_tick, check_once, check_scores,
          check_tutor, check_leave_out, check_clock, check_today_time, check_item, check_whole, check_settings, check_order,
          check_copies, check_failures, check_switch, check_stays, check_keyboard]

if __name__ == "__main__":
    run(CHECKS, "Plan tab")
