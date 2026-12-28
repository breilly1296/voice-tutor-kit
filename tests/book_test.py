"""Offline checks for book courses (a course map with "kind": "book"; no API calls): the map's checks, the steps a
chapter and a part become, packing, scores, and what the tutor and the Plan and Calendar tabs are told.

    .venv\\Scripts\\python tests\\book_test.py
"""

import asyncio
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

tmp = tempfile.mkdtemp()
os.environ["TUTOR_DATA_DIR"] = tmp
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tutor import plan as P  # noqa: E402
from tutor import store  # noqa: E402
from tutor import today as T  # noqa: E402
from tutor.prompts import build_system  # noqa: E402
from tutor.tools import ToolContext  # noqa: E402

BOOK = {
    "kind": "book",
    "title": "Test Book",
    "notes": "A made-up book.",
    "units": [
        {"code": "Part I", "title": "First things", "modules": [
            {"code": "Ch01", "title": "Start", "pages": 20, "read_min": 45,
             "sections": ["1.1 One", "1.2 Two", "1.3 Three"], "questions": 15, "scenarios": 4},
            {"code": "Ch02", "title": "Next", "pages": 10, "questions": 10},  # reading from its pages; no scenarios
        ]},
        {"code": "Part II", "title": "Later", "modules": [
            {"code": "Ch03", "title": "Done already", "read_min": 40, "questions": 15, "scenarios": 4, "state": "done",
             "first_attempt": {"correct": 12, "total": 15}},
            {"code": "Ch04", "title": "Last", "read_min": 50, "questions": 12, "scenarios": 1},
        ]},
    ],
}


def first_days(pl):
    first = {}
    for iso in sorted(pl["schedule"]):
        for e in pl["schedule"][iso]:
            first.setdefault(e["task"], iso)
    return first


async def main():
    # The map's checks: a usable book has no errors, and warns only about what it would quietly skip.
    errors, warnings = P.check_course(BOOK)
    assert errors == [] and warnings == [], (errors, warnings)
    no_reading = {**BOOK, "units": [{"code": "U", "title": "U", "modules": [{"code": "C", "title": "C", "questions": 5}]}]}
    errors, warnings = P.check_course(no_reading)
    assert not errors and any("no reading time" in w for w in warnings), warnings
    assert not any("MCQs" in w for w in warnings), warnings  # a book isn't told it lacks videos, MCQs and TBSs
    bad = {**BOOK, "kind": "novel",
           "units": [{"code": "U", "title": "U", "modules": [{"code": "C", "title": "C", "questions": "ten", "sections": "1.1"}]}]}
    errors, _ = P.check_course(bad)
    assert any('"kind"' in e for e in errors) and any('"questions"' in e for e in errors) \
        and any('"sections"' in e for e in errors), errors
    assert P.course_summary(BOOK) == "a book: Test Book, 2 units, 4 chapters", P.course_summary(BOOK)

    s = store.create_subject("Test book", "")
    sid = s["id"]
    store._write(P.course_path(sid), BOOK)
    start = date(2027, 3, 1)  # a Monday
    finish = start + timedelta(days=20)

    # A finish date has to be ahead, and the message says so in the book's own words.
    try:
        P.build(sid, start.isoformat(), 60, 60, today=start)
        raise AssertionError("a finish date of today was accepted")
    except ValueError as e:
        assert "finish date" in str(e), e

    pl = P.build(sid, finish.isoformat(), 60, 60, today=start)
    assert pl["kind"] == "book" and pl["provider"] == "Test Book" and pl["course"] == "Test Book", pl["course"]
    by_id = {t["id"]: t for t in pl["tasks"]}
    kinds = {t["kind"] for t in pl["tasks"]}
    # No course platform and no exam: no videos, MCQs, TBSs, practice tests, flashcards or exam-day logistics.
    assert not kinds & {"videos", "mcq", "tbs", "practice", "flashcards", "exam", "final"}, kinds
    # A chapter: read, teach back, its questions, misses (and scenarios) with the tutor, a recall quiz.
    for k in ("read", "teachback", "questions", "review", "quiz"):
        assert f"Ch01-{k}" in by_id, k
    assert by_id["Ch01-read"]["kind"] == "read" and by_id["Ch01-read"]["minutes"] == 45
    assert "sections 1.1 to 1.3" in by_id["Ch01-read"]["detail"] and "(20 pages)" in by_id["Ch01-read"]["detail"]
    assert by_id["Ch01-questions"]["kind"] == "questions" and by_id["Ch01-questions"]["counts"] == 15
    assert by_id["Ch01-questions"]["minutes"] == 15 * P.QUESTION_MIN
    assert by_id["Ch01-review"]["kind"] == "scenarios" and by_id["Ch01-review"]["minutes"] == 35
    assert "4 scenarios" in by_id["Ch01-review"]["detail"] and by_id["Ch01-review"]["title"].endswith("misses and scenarios")
    assert by_id["Ch01-quiz"]["after"] == "Ch01-review"
    # Reading time from the pages when no read_min is given; no scenarios makes it a session on the misses alone.
    assert by_id["Ch02-read"]["minutes"] == 10 * P.PAGE_MIN
    assert by_id["Ch02-review"]["title"] == "Work through Ch02 Next misses" and by_id["Ch02-review"]["minutes"] == 20
    assert "1 scenario," in by_id["Ch04-review"]["detail"], by_id["Ch04-review"]["detail"]
    assert "leave the chapter's questions for later" in by_id["Ch01-read"]["detail"]

    # A book with no questions of its own (a reference guide): the tutor sets its scenarios, and there are no misses.
    guide = {"kind": "book", "title": "Guide", "units": [{"code": "Chapter 1", "title": "Revenue", "modules": [
        {"code": "1.1–1.2", "title": "Scope", "pages": 12, "read_min": 60, "scenarios": 3}]}]}
    g = {t["id"]: t for t in P.build_tasks(guide, 1.0)}
    assert sorted(i for i in g if not i.startswith("weak-")) == ["1.1–1.2-quiz", "1.1–1.2-read", "1.1–1.2-review", "1.1–1.2-teachback", "Chapter 1-review"], sorted(g)
    assert g["1.1–1.2-review"]["title"] == "Work through 1.1–1.2 Scope scenarios" and g["1.1–1.2-review"]["minutes"] == 30
    assert "set by the tutor" in g["1.1–1.2-review"]["detail"] and "missed" not in g["1.1–1.2-review"]["detail"]
    assert "questions" not in g["1.1–1.2-read"]["detail"] and "questions" not in g["1.1–1.2-teachback"]["detail"]
    assert g["1.1–1.2-quiz"]["after"] == "1.1–1.2-review"
    # A finished chapter isn't planned again; every part with new chapters ends with a tutor review of it.
    assert not any(t.get("module") == "Ch03" for t in pl["tasks"])
    assert by_id["Part I-review"]["kind"] == "unit_review" and by_id["Part II-review"]["kind"] == "unit_review"
    assert by_id["Part I-review"]["title"] == "Review Part I: First things"
    assert "Ch01 to Ch02" in by_id["Part I-review"]["detail"]
    ids = [t["id"] for t in pl["tasks"]]
    assert ids.index("Part I-review") > ids.index("Ch02-quiz") and ids.index("Part I-review") < ids.index("Ch04-read")

    # Packing: everything fits, in order, with quizzes a few days after their session.
    assert pl["overflow_min"] == 0, pl["overflow_min"]
    first = first_days(pl)
    for ch in ("Ch01", "Ch02", "Ch04"):
        seq = [first[f"{ch}-{k}"] for k in ("read", "teachback", "questions", "review")]
        assert seq == sorted(seq), (ch, seq)
        assert first[f"{ch}-quiz"] >= (date.fromisoformat(first[f"{ch}-review"]) + timedelta(days=3)).isoformat()
    # The day before the finish date is an ordinary study day (a course's is kept for its light exam review).
    last = (finish - timedelta(days=1)).isoformat()
    assert pl["schedule"].get(last) and P.day_view(pl, finish - timedelta(days=1))["minutes_left"] > 0, pl["schedule"].get(last)

    # The questions of a chapter before it is talked through, for who wants that; and back again.
    swapped = P.update_settings(sid, questions_first=True, today=start)
    ids = [t["id"] for t in swapped["tasks"]]
    assert ids[:5] == ["Ch01-read", "Ch01-questions", "Ch01-teachback", "Ch01-review", "Ch01-quiz"], ids[:5]
    said = next(t for t in swapped["tasks"] if t["id"] == "Ch01-teachback")["detail"]
    assert said.endswith("Start from anything you missed in the chapter's questions: that is where the gaps are."), said
    assert "Their choice: each chapter's questions first, then its teach-back" in P.prompt_block(swapped, start)
    assert P.update_settings(sid, questions_first=False, today=start)["tasks"] == pl["tasks"]
    assert P.build_tasks(guide, 1.0, True) == P.build_tasks(guide, 1.0), "without questions there is nothing to choose"

    # Labels: a book's own steps are shown under its title; the rest are the tutor's.
    v = P.day_view(pl, start)
    assert v["entries"][0]["label"] == "Test Book: read" and v["entries"][0]["where"] == P.COURSE, v["entries"][0]
    assert P.label("scenarios", pl) == "Tutor: misses and scenarios"
    assert P.short_title(by_id["Ch01-questions"]) == "Ch01 questions"

    # Long reading is split over short days.
    other = store.create_subject("Short days", "")["id"]
    store._write(P.course_path(other), BOOK)
    short = P.build(other, (start + timedelta(days=40)).isoformat(), 30, 30, today=start)
    days_reading = [iso for iso, es in short["schedule"].items() if any(e["task"] == "Ch01-read" for e in es)]
    assert len(days_reading) >= 2, days_reading

    # The summary, the calendar and the sentences built from them speak of a book.
    sm = P.summary(pl, start)
    assert sm["book"] is True and P.is_book(sm) and P.goal(sm) == "the finish date"
    assert P.content_text(sm).startswith("Every chapter's first pass (reading, questions, misses and scenarios)"), P.content_text(sm)
    assert "part reviews and recall quizzes" in P.content_text(sm)
    assert P.calendar(pl, start)["book"] is True

    # Scores: a weak first attempt at a chapter's questions adds a rework after that chapter's tutor session.
    for t in ("Ch01-read", "Ch01-teachback"):
        P.complete(sid, t, today=start)
    out = P.complete(sid, "Ch01-questions", correct=6, total=15, today=start)
    assert [t["id"] for t in out["added"]] == ["Ch01-rework"], out["added"]
    assert out["added"][0]["after"] == "Ch01-review"
    tasks = [t["id"] for t in out["plan"]["tasks"]]
    assert tasks.index("Ch01-rework") == tasks.index("Ch01-review") + 1

    # The daily session: a book has no platform link, its questions are scored, and the score is asked for by number.
    course = P.load_course(sid)
    assert T.link(course, by_id["Ch01-read"]) is None and T.link(course, by_id["Ch01-questions"]) is None
    assert "questions" in T.SCORED
    ask = T.score_ask(by_id["Ch02-questions"], "Test Book")
    assert "out of 10" in ask and "numbers of the ones they missed" in ask, ask
    assert "in Test Book" in T.describe(by_id["Ch02-read"], "Test Book")

    # The tutor's prompt: the book's own coaching, the plan dated by its finish date, and the chapters.
    pl = P.current(sid, today=start)
    plan_text = P.prompt_block(pl, start)
    assert "Finish the book by: " in plan_text and "Exam:" not in plan_text, plan_text[:300]
    assert "a book worked through chapter by chapter" in plan_text.splitlines()[0]
    block = P.course_block(course)
    assert "Test Book, a book worked through chapter by chapter" in block and "A made-up book." in block
    assert "Ch01 Start: 20 pages, 15 questions, 4 scenarios; not started" in block, block
    assert "Ch03 Done already: 15 questions, 4 scenarios; finished; first attempt at its questions 12/15 (80%)" in block
    text = build_system(store.get_subject(sid), store.load_progress(sid), [], "", plan_text=plan_text,
                        course_text=block, book=True)[0]["text"]
    assert "a book chapter by chapter" in text and "Part review" in text, text[:400]
    assert "MCQ-07528" not in text and "course provider's platform" not in text
    course_text = build_system(store.get_subject(sid), store.load_progress(sid), [], "", plan_text=plan_text)[0]["text"]
    assert "MCQ-07528" in course_text  # without book=True, the course coaching as before

    # The tutor's tools.
    ctx = ToolContext(sid, "sess-1", lambda: None, lambda: 5)
    r = await ctx.run("get_plan", {"days": 2})
    assert not r.is_error and r.content.startswith(f"Finish the book by: {P.long_date(finish)}, {finish.year}, "), r.content[:200]
    r = await ctx.run("set_day_time", {"date": (start + timedelta(days=2)).isoformat(), "minutes": 90})
    assert not r.is_error and "Every chapter's first pass" in r.content and "part reviews" in r.content, r.content
    r = await ctx.run("complete_plan_task", {"task_id": "Ch02-questions", "correct": 9, "total": 10})
    assert not r.is_error and "Ch02-rework" not in r.content, r.content

    # Settings keep the book's words.
    try:
        P.update_settings(sid, exam_date=start.isoformat(), today=start)
        raise AssertionError("a finish date in the past was accepted")
    except ValueError as e:
        assert str(e) == "The finish date must be in the future.", e
    try:
        P.set_days(sid, (finish + timedelta(days=3)).isoformat(), None, 30, today=start)
        raise AssertionError("a day after the finish date was accepted")
    except ValueError as e:
        assert "the day before the finish date" in str(e), e

    print("Book course tests passed.")


asyncio.run(main())
