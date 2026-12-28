"""Offline checks for what the tutor uses to coach (no API calls): the live answer count, scores kept as
estimates, setting a run of days at once, the first-pass finish date, holidays, and answered choices.

    .venv\\Scripts\\python tests\\coaching_test.py
"""

import asyncio
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

os.environ["TUTOR_DATA_DIR"] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tutor import board, plan as P, store  # noqa: E402
from tutor.prompts import build_system  # noqa: E402
from tutor.tools import ToolContext  # noqa: E402


def module(code, title):
    return {"code": code, "title": title, "videos": 3, "video_min": 45, "mcqs": 20, "mcq_min": 40, "tbss": 2,
            "tbs_min": 30}


COURSE = {
    "provider": "Test", "version": "V1",
    "units": [
        {"code": "U1", "title": "Unit one", "modules": [module("U1-M1", "Accruals"), module("U1-M2", "Receivables")]},
        {"code": "U2", "title": "Unit two", "modules": [module("U2-M1", "Leases"), module("U2-M2", "Bonds")]},
    ],
    "exams": [
        {"code": "ME1", "title": "Mini Exam 1", "covers": ["U1"], "after": "U1", "minutes": 75},
        {"code": "SE1", "title": "Simulated Exam 1", "minutes": 240},
        {"code": "SE2", "title": "Simulated Exam 2", "minutes": 240},
    ],
}


async def main():
    # The tools use the real study day, so the plan starts today.
    today = P.study_date()
    exam = today + timedelta(days=80)
    sid = store.create_subject("Coaching", "")["id"]
    store._write(P.course_path(sid), COURSE)
    pl = P.build(sid, exam.isoformat(), 60, 120, today=today)

    # --- When every module's first pass finishes, apart from the whole plan -------------------------------
    s = P.summary(pl, today, days=1)
    assert s["content_left"] and s["content_finish"] and s["main_finish"], s
    assert s["content_finish"] <= s["main_finish"], (s["content_finish"], s["main_finish"])
    last_first_pass = max(d for d, es in pl["schedule"].items() for e in es
                          if P.is_first_pass(next(t for t in pl["tasks"] if t["id"] == e["task"])))
    assert s["content_finish"] == last_first_pass
    assert "first pass" in P.content_text(s) and s["content_finish"] in P.content_text(s)
    assert "first pass" in P.prompt_block(pl, today)
    # A plan packed before this was worked out gets it the next time it is read.
    del pl["content_finish"]
    P.save_plan(sid, pl)
    assert P.current(sid, today)["content_finish"] == s["content_finish"]
    # All modules done: said so, rather than a date.
    done = {**pl, "tasks": [{**t, "done": t["done"] or P.is_first_pass(t)} for t in pl["tasks"]]}
    assert P.content_text(P.summary(done, today)) .startswith("Every module has had its first pass")

    ctx = ToolContext(sid, "sess-1", lambda: None, lambda: 5)
    r = await ctx.run("get_plan", {"days": 2})
    assert not r.is_error and "first pass" in r.content, r.content

    # --- A run of days in one call, with its own weekend time -----------------------------------------------
    end = today + timedelta(days=17)
    r = await ctx.run("set_day_time", {"date": today.isoformat(), "end_date": end.isoformat(), "minutes": 180,
                                       "weekend_minutes": 300})
    assert not r.is_error, r.content
    over = P.load_plan(sid)["overrides"]
    for i in range(18):
        d = today + timedelta(days=i)
        assert over[d.isoformat()] == (300 if d.weekday() >= 5 else 180), (d, over.get(d.isoformat()))
    assert (today + timedelta(days=18)).isoformat() not in over
    assert "(18 days)" in r.content and "3h 00m on weekdays and 5h 00m on weekends" in r.content, r.content
    assert "first pass (lessons, questions and misses) now finishes" in r.content, r.content
    assert "The whole plan" in r.content and "(was " in r.content, r.content
    assert r.events == [{"type": "plan"}]
    after = P.summary(P.load_plan(sid), today)
    assert after["content_finish"] < s["content_finish"], "more time a day brings the first pass forward"
    # Holidays in the run are named, so the tutor asks about them.
    names = [n for _, n in P.holidays(today, end)]
    assert all(n in r.content for n in names), (names, r.content)
    # The same run back to normal.
    r = await ctx.run("set_day_time", {"date": today.isoformat(), "end_date": end.isoformat(), "minutes": None})
    assert not r.is_error and "back to the normal time" in r.content, r.content
    assert not P.load_plan(sid)["overrides"]
    # One day, as before (the call sessions saved before this change still make).
    tomorrow = (today + timedelta(days=1)).isoformat()
    r = await ctx.run("set_day_time", {"date": tomorrow, "minutes": 0})
    assert not r.is_error and "a day off" in r.content and P.load_plan(sid)["overrides"][tomorrow] == 0, r.content
    # Days it can't set.
    for bad in ({"date": tomorrow, "end_date": today.isoformat(), "minutes": 60},
                {"date": today.isoformat(), "end_date": exam.isoformat(), "minutes": 60},
                {"date": (today - timedelta(days=1)).isoformat(), "minutes": 60},
                {"date": tomorrow, "minutes": 2000},
                {"date": "next tuesday", "minutes": 60}):
        r = await ctx.run("set_day_time", bad)
        assert r.is_error, (bad, r.content)
    await ctx.run("set_day_time", {"date": tomorrow, "minutes": None})

    # Holidays, worked out for any year.
    assert P.holidays(date(2026, 11, 1), date(2027, 1, 2)) == [
        (date(2026, 11, 26), "Thanksgiving"), (date(2026, 12, 24), "Christmas Eve"),
        (date(2026, 12, 25), "Christmas Day"), (date(2026, 12, 31), "New Year's Eve"),
        (date(2027, 1, 1), "New Year's Day")]
    assert P.holidays(date(2027, 11, 1), date(2027, 11, 30)) == [(date(2027, 11, 25), "Thanksgiving")]
    assert P.holidays(date(2027, 2, 1), date(2027, 2, 28)) == []

    # --- The live answer count -------------------------------------------------------------------------------
    for q, ok in (("MCQ-1", True), ("MCQ-2", False), ("MCQ-3", True)):
        r = await ctx.run("log_answer", {"set": "U1-M1-mcq", "question": q, "correct": ok})
        assert not r.is_error, r.content
    assert "2 of 3 right" in r.content and "missed: MCQ-2" in r.content, r.content
    assert r.events == [{"type": "tally", "correct": 2, "total": 3}], r.events
    r = await ctx.run("log_answer", {"set": "Rent for March", "question": "The entry", "correct": False})
    assert "0 of 1 right" in r.content, r.content
    assert r.events == [{"type": "tally", "correct": 2, "total": 4}], "one problem with a set of its own, and what they see starts again"
    r = await ctx.run("log_answer", {"set": "U1-M1-mcq", "question": "mcq-1", "correct": False})
    assert r.is_error and "Already logged" in r.content, "a first attempt counts once"
    r = await ctx.run("log_answer", {"set": "U1-M1-mcq", "question": "MCQ-2", "correct": True, "replace": True})
    assert not r.is_error and "3 of 3 right" in r.content, r.content
    await ctx.run("log_answer", {"set": "U1-M1-mcq", "question": "MCQ-4", "correct": False})
    r = await ctx.run("log_answer", {"set": " ", "question": "MCQ-5", "correct": True})
    assert r.is_error

    # Recording the set without a score uses the count. Four of its twenty questions are a part of it.
    r = await ctx.run("complete_plan_task", {"task_id": "U1-M1-mcq", "note": "Weak on payables."})
    assert not r.is_error and "3 of 4 right" in r.content and "4 of its 20 questions logged" in r.content, r.content
    assert "A part of U1-M1 Accruals MCQs, first attempt is ticked off; the rest (32m)" in r.content, r.content
    t = P._find(P.load_plan(sid), "U1-M1-mcq")
    assert t["result"] == {"correct": 3, "total": 4} and not t["done"] and t["done_min"] == 8, t
    assert t["note"] == "Weak on payables." and t["scores"][0]["missed"] == ["MCQ-4"], t
    # The others they did on their own, and don't know the score: called again, that closes it.
    r = await ctx.run("complete_plan_task", {"task_id": "U1-M1-mcq"})
    t = P._find(P.load_plan(sid), "U1-M1-mcq")
    assert not r.is_error and t["done"] and t["result"] == {"correct": 3, "total": 4}, (r.content, t)
    # A score given outright is used as given; an estimate is kept marked as one, and the tutor is told so.
    r = await ctx.run("complete_plan_task", {"task_id": "U1-M2-mcq", "correct": 15, "total": 20, "estimated": True})
    assert not r.is_error, r.content
    t = P._find(P.load_plan(sid), "U1-M2-mcq")
    assert t["result"] == {"correct": 15, "total": 20, "estimated": True}, t["result"]
    block = P.prompt_block(P.load_plan(sid), today)
    assert "15/20 (75%, an estimate)" in block and "3/4 (75%)" in block, block

    # keep_listening only reaches a tool context alongside other tools: it is refused there.
    r = await ctx.run("keep_listening", {})
    assert r.is_error and "on its own" in r.content

    # --- Answer choices: tappable for a question being answered, shown only for one already answered --------
    html, problems = board.render("```choices\nA. Cash basis\nB. Accrual basis\n```")
    assert not problems and html.count('<button type="button" class="choice"') == 2, html
    html, problems = board.render("```answered\nA. Exclude nontaxable revenue [picked]\nB. Detailed tax info\n"
                                  "C. No lease disclosures\nD. Different periods [correct]\n```")
    assert not problems, problems
    assert "<button" not in html and 'class="viz choices answered"' in html, html
    assert '<div class="choice picked"><span class="ch-l">A</span><span class="ch-t">Exclude nontaxable revenue</span>' \
           '<span class="ch-tag picked">your answer</span></div>' in html, html
    assert '<div class="choice correct">' in html and "[correct]" not in html and "[picked]" not in html
    html, _ = board.render("```answered\nA. Right first time [picked] [correct]\nB. Other\n```")
    assert '<div class="choice correct picked">' in html and html.count("ch-tag") == 2, html
    _, problems = board.render("```answered\nA. Only one\n```")
    assert problems, "an answered list needs two to eight choices like any other"

    # --- The tutor is told how to use all this ------------------------------------------------------------------
    text = build_system(store.get_subject(sid), store.load_progress(sid), [], "",
                        plan_text=P.prompt_block(P.load_plan(sid), today))[0]["text"]
    for needle in ("call keep_listening and nothing else", "never by a letter", "log_answer for each question of a set",
                   'that is outcome "covered"', "ask about holidays", "check that you heard it right",
                   "Two dates answer different questions"):
        assert needle in text, needle
    print("Coaching tests passed.")


asyncio.run(main())
