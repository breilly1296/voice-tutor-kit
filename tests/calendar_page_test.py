"""Check the Calendar in a real (headless) browser, on made-up subjects (planner_page.py). Skipped, saying so, where there is no
Chrome or Edge.

    .venv\\Scripts\\python tests\\calendar_page_test.py [folder for screenshots, or -] [names of checks...]
"""

from datetime import date, timedelta

from planner_page import (BASICS, EMPTY, EXAM_DAY, LEDGER, MIDWAY, PAST, QUESTIONS, choose, fill, focused, fresh, ids, looks,
                          plan_of, press, resize, run, settled, shown, text, texts, told, turn_to, undo)

DAYS = "#calGrid [data-day]"


def study_day(n: int = 0) -> str:
    from tutor.store import study_date
    return (study_date() + timedelta(days=n)).isoformat()


def square(iso: str) -> str:
    return f'#calGrid [data-day="{iso}"]'


def spoken(page, iso: str) -> str:
    return page.js(f"document.querySelector('{square(iso)}').getAttribute('aria-label')")


def long_date(page, iso: str) -> str:
    return page.js(f"longDate('{iso}')")


def month_of(page, iso: str) -> None:
    """Turns to the month that a day is in."""
    page.js(f"state.cal.month = '{iso[:7]}'; renderCalendar()")


def picked(page) -> list[str]:
    return page.js(f"[...document.querySelectorAll('{DAYS}[aria-pressed=true]')].map((d) => d.dataset.day)")


# ---------------------------------------------------------------------------

def check_month(page):
    """The month, and what each of its days says to the eye and to a screen reader."""
    fresh(page, MIDWAY, "#calendar")
    today = study_day()
    assert text(page, "#calTitle") == page.js(f"fmtDate('{today}', {{ month: 'long', year: 'numeric' }})")
    assert texts(page, ".cal-dow") == ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    assert page.js("(document.querySelectorAll('#calGrid > .cal-cell').length % 7)") == 0, "whole weeks"
    assert picked(page) == [today] and spoken(page, today).startswith(f"Today, {long_date(page, today)}: ")
    assert spoken(page, today).endswith(" to go") and text(page, "#calDay h2") == f"Today, {long_date(page, today)}"
    # Days gone by: what was ticked off on them.
    first, second, idle = study_day(-9), study_day(-8), study_day(-5)
    for iso, said, body in ((first, "1 item, 40m done", "40m of study ticked off."),
                            (second, "3 items, 1h 26m done", "1h 26m of study ticked off."),
                            (idle, "nothing ticked off", "Nothing was ticked off on this day.")):
        month_of(page, iso)
        assert spoken(page, iso) == f"{long_date(page, iso)}: {said}", spoken(page, iso)
        press(page, square(iso))
        assert picked(page) == [iso] and text(page, "#calDay h2") == long_date(page, iso) and text(page, "#calDay p") == body
        assert not shown(page, "#calDay [data-do=time]"), "a day gone by has no time to change"
    month_of(page, second)
    press(page, square(second))
    assert texts(page, "#calDay .day-line .what") == [
        "Watch P1-M1 Gross pay videos (done)", "Teach back P1-M1 Gross pay (talked through)",
        "P1-M1 Gross pay MCQs, first attempt (done)"]
    signs = page.js(f"""[...document.querySelectorAll('{square(second)} .cal-item')].map((e) =>
        [e.title, getComputedStyle(e, '::before').content])""")
    assert [title for title, sign in signs if "✓" not in sign] == ["Teach back P1-M1 Gross pay (talked through)"], signs
    looks(page, "calendar-day-gone-by")
    press(page, "#calTodayBtn")
    assert picked(page) == [today]
    looks(page, "calendar")
    resize(page, 320, 640)
    assert page.js("""[...document.querySelectorAll("#calGrid .cal-time")].filter((time) => {
        const words = document.createRange(), right = (box) => box.getBoundingClientRect().right;
        words.selectNodeContents(time);
        return right(words) > right(time.closest(".cal-cell"));
    }).map((time) => time.textContent)""") == [], "on a small phone a day's time runs into the next day"
    resize(page)
    # The exam, and what is outside the plan: only its date.
    exam = study_day(45)
    month_of(page, exam)
    assert spoken(page, exam) == f"{long_date(page, exam)}: exam day" and "Exam day" in text(page, square(exam))
    press(page, square(exam))
    assert text(page, "#calDay p") == "Exam day, 45 days from today. Nothing else is planned for it."
    assert page.js("[$('#calNext').disabled, $('#calPrev').disabled]") == [True, False]
    looks(page, "calendar-exam")
    fresh(page, LEDGER, "#calendar")
    month_of(page, study_day(30))
    assert spoken(page, study_day(30)).endswith(": finish date") and texts(page, "#calKey > span")[-2:] == [
        "Finish your finish date", "Done ticked off"]
    for name, said in ((EXAM_DAY, "Exam day. Nothing else is planned for it."), (PAST, "Exam day.")):
        fresh(page, name, "#calendar")
        assert text(page, "#calDay p") == said, (name, text(page, "#calDay p"))
    print("ok  each day says in words what is planned, or what was ticked off; the day that is picked spells it out")


def check_keyboard(page):
    """One stop for Tab, and the arrows from there."""
    fresh(page, BASICS, "#calendar")
    today = study_day()
    stops = f"[...document.querySelectorAll('{DAYS}')].filter((d) => d.tabIndex === 0).map((d) => d.dataset.day)"
    assert page.js(stops) == [today]
    page.js(f"document.querySelector('{square(today)}').focus()")
    for key, days in (("ArrowRight", 1), ("ArrowDown", 8), ("ArrowLeft", 7), ("ArrowUp", 0), ("ArrowUp", 0)):
        page.key(key)
        assert focused(page) == study_day(days) and page.js(stops) == [study_day(days)], (key, focused(page))
    assert picked(page) in ([today], []), "going there picks nothing"
    page.key("End")
    sunday = date.fromisoformat(focused(page))
    assert sunday.weekday() == 6
    page.key("Home")
    assert date.fromisoformat(focused(page)) == max(sunday - timedelta(days=6), date.fromisoformat(today))
    page.js(f"calTab.at = '{today}'; renderCalendar()")
    page.key("PageDown")
    then = date.fromisoformat(focused(page))
    assert (then.year * 12 + then.month) - (int(today[:4]) * 12 + int(today[5:7])) == 1 and text(page, "#calTitle") == page.js(
        f"fmtDate('{then}', {{ month: 'long', year: 'numeric' }})")
    page.key(" ")
    assert picked(page) == [then.isoformat()] and focused(page) == then.isoformat()
    for _ in range(4):
        page.key("PageDown")
    assert focused(page) == study_day(45), "and no further than the exam"
    print("ok  the arrows, Home, End, Page Up and Page Down go from day to day; Space picks one; Tab stops there once")


def check_item(page):
    """An item opens from its day, and is ticked off there."""
    fresh(page, QUESTIONS, "#calendar")
    today = study_day()
    names = texts(page, "#calDay .day-line .what")
    assert names[:2] == ["Teach back Q1-M1 Cash", "Q1-M1 Cash MCQs, first attempt"], names
    short = texts(page, f"{square(today)} .cal-item")
    assert short[:2] == ["Q1-M1 teach-back", "Q1-M1 MCQs"], short
    line = '#calDay [data-open="Q1-M1-teachback"]'
    press(page, line)
    page.wait("document.querySelector('#itemBody .item-alone')")
    press(page, "#itemBody [data-do=all]")
    told(page, "Done: Teach back Q1-M1 Cash.")
    page.wait("!$('#itemDlg').open && document.querySelector('#calDay').textContent.includes('Teach back Q1-M1 Cash (done)')")
    assert texts(page, f"{square(today)} .cal-item")[0] == "Q1-M1 MCQs", "today's square begins with what is still to do"
    page.wait(f"document.activeElement === document.querySelector('{line}')")
    undo(page)
    page.wait("!document.querySelector('#calDay').textContent.includes('(done)')")
    assert plan_of(QUESTIONS)["log"] == []
    press(page, "#calDay [data-do=go]")
    assert page.js("state.view") == "plan"
    print("ok  an item opens from its day in the calendar and is ticked off there, with the same Undo")


def check_time(page):
    """A day's own time, or that of some days in a row."""
    from tutor import plan as P
    fresh(page, BASICS, "#calendar")
    day, last = study_day(3), study_day(6)
    month_of(page, day)
    press(page, square(day))
    press(page, "#calDay [data-do=time]")
    assert focused(page) == "cdMin" and page.js("$('#cdMin').value === String(usualTime(state.cal.day))")
    looks(page, "calendar-time")
    for typed, problem in (("", "How many minutes?"), ("soon", "Minutes, please: 90, or 1h 30m."),
                           ("17h", "16 hours is the most a day can have.")):
        fill(page, "#cdMin", typed)
        page.key("Enter")
        assert text(page, "#cdProblem") == problem and focused(page) == "cdMin"
    fill(page, "#cdMin", "1h 10m")
    page.key("Enter")
    said = told(page, "has 1h 10m now.")
    assert said == f"{long_date(page, day)} has 1h 10m now." and plan_of(BASICS)["overrides"] == {day: 70}
    page.wait("document.querySelector('#calDay').textContent.includes('1h 10m of study time, for this day alone.')")
    assert focused(page) == "time"
    # A few days off, from the day that is picked. Undo puts back what each of them had.
    press(page, "#calDay [data-do=time]")
    turn_to(page, "#cdTo", study_day(2))
    press(page, "#calDay form button")
    assert text(page, "#cdProblem").startswith("A day from ")
    assert text(page, "#cdProblem").endswith(" before your exam."), text(page, "#cdProblem")
    turn_to(page, "#cdTo", last)
    assert text(page, "#cdProblem") == ""
    # Half a date is no date, and isn't passed over in silence.
    page.js("$('#cdTo').value = ''; $('#cdTo').focus()")
    page.key("1")
    press(page, "#calDay form button")
    assert text(page, "#cdProblem").startswith("A day from ") and plan_of(BASICS)["overrides"] == {day: 70}
    turn_to(page, "#cdTo", last)
    page.js("[...document.querySelectorAll('#calDay form button')].find((b) => b.textContent === 'No time').click()")
    first, then = page.js(f"[fmtDate('{day}'), fmtDate('{last}')]")
    assert told(page, "days off now.") == f"{first} to {then}: days off now."
    assert plan_of(BASICS)["overrides"] == {study_day(n): 0 for n in range(3, 7)}
    page.wait(f"document.querySelector('{square(day)}').getAttribute('aria-label').endsWith(': a day off')")
    undo(page)
    assert plan_of(BASICS)["overrides"] == {day: 70}
    page.wait("document.querySelector('#calDay').textContent.includes('1h 10m of study time')")
    press(page, "#calDay [data-do=time]")
    page.js("[...document.querySelectorAll('#calDay form button')].find((b) => b.textContent === 'The usual time').click()")
    page.wait(f"document.activeElement.dataset.do === 'time' && !state.cal.data.days.find((d) => d.date === '{day}').custom")
    assert plan_of(BASICS)["overrides"] == {}
    # Escape leaves it, and so does another day.
    press(page, "#calDay [data-do=time]")
    page.key("Escape")
    assert focused(page) == "time" and not shown(page, "#cdMin")
    press(page, "#calDay [data-do=time]")
    fill(page, "#cdMin", "33")
    P.update_settings(ids[BASICS], day=day, day_min=45)  # (on another device)
    page.js("loadCalendar()")
    page.wait(f"state.cal.data.days.find((d) => d.date === '{day}').budget === 45")
    assert page.js("$('#cdMin').value") == "33" and focused(page) == "cdMin", "what is typed there survives a refresh"
    press(page, square(study_day(4)))
    assert not shown(page, "#cdMin")
    # The answer to one day's Save leaves the form that has been opened for another one meanwhile.
    press(page, "#calDay [data-do=time]")
    fill(page, "#cdMin", "50")
    page.js("net.hold = 'PATCH'")
    page.key("Enter")
    page.wait("net.held.length")
    page.click(square(study_day(5)))
    page.click("#calDay [data-do=time]")
    fill(page, "#cdMin", "75")
    page.js("net.letGo()")
    told(page, "has 50m now.")
    settled(page)
    assert page.js("$('#cdMin').value") == "75" and focused(page) == "cdMin"
    page.key("Enter")
    told(page, "has 1h 15m now.")
    assert plan_of(BASICS)["overrides"] == {day: 45, study_day(4): 50, study_day(5): 75}
    print("ok  a day, or some days in a row, can have more time, less or none, and Undo puts back what each of them had")


def check_failures(page):
    """No answer, a late one, and one for another subject."""
    waits = "document.querySelector('#calEmpty').checkVisibility()"
    fresh(page, BASICS, "#calendar", until=waits, hold="/plan/calendar")
    assert text(page, "#calEmptyText") == "Opening the calendar…" and not shown(page, "#calEmptyBtn")
    page.js("net.letGo()")
    settled(page)
    assert shown(page, "#calMain") and not shown(page, "#calEmpty")
    # The plan itself comes later than the calendar: until then the name of the course's platform isn't known.
    fresh(page, BASICS, "#calendar", until="state.cal.data", hold="/plan$")
    page.js("net.letGo()")
    settled(page)
    names = ["#calKey .cal-item.course", "#calDay .tag.course"]
    assert [texts(page, css)[0] for css in names] == [page.js("state.plan.provider")] * 2 != ["Course"] * 2, "as elsewhere"
    fresh(page, BASICS, "#calendar", until="calTab.trouble", fail="/plan/calendar")
    assert text(page, "#calEmptyTitle") == "The calendar couldn't be loaded" and text(page, "#calEmptyBtn") == "Try again"
    looks(page, "calendar-trouble")
    page.js("net.fail = ''")
    press(page, "#calEmptyBtn")
    page.wait("document.querySelector('#calMain').checkVisibility()")
    page.js("net.fail = '/plan/calendar'; loadCalendar()")
    assert told(page, "couldn't be refreshed").startswith("The calendar couldn't be refreshed, so this is how it was.")
    assert shown(page, "#calMain") and texts(page, "#calDay .day-line")

    # The last subject's calendar arrives when another one is on show, on a tab that asks for no calendar.
    fresh(page, BASICS, "#calendar")
    page.js("net.hold = 'bookkeeping-basics/plan/calendar'; void loadCalendar(); showView('materials')")
    choose(page, QUESTIONS)
    settled(page)
    page.js("net.letGo()")
    page.js("new Promise((done) => setTimeout(done, 200))")
    assert page.js("state.cal.data") is None, "and isn't taken for this one's"
    choose(page, EMPTY)
    settled(page)
    assert not shown(page, '.tab[data-view="calendar"]')
    fresh(page, BASICS, "#calendar")
    page.js("net.hold = 'bookkeeping-basics/plan'; void loadCalendar()")
    choose(page, QUESTIONS)
    page.wait("state.cal.data")
    page.js("net.letGo()")
    page.js("new Promise((done) => setTimeout(done, 200))")
    assert texts(page, "#calDay .day-line .what")[0] == "Teach back Q1-M1 Cash" and page.js("state.view") == "calendar"
    print("ok  the calendar says when it is slow or can't be had, and never shows another subject's")


CHECKS = [check_month, check_keyboard, check_item, check_time, check_failures]

if __name__ == "__main__":
    run(CHECKS, "Calendar")
