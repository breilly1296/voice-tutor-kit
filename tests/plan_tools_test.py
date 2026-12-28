"""Offline checks for what the tutor's tools, the day's own endpoints and a session's instructions do with the study plan:
done, covered, skipped and taken back; answers counted live; the words on the day of the exam. (No API calls.)

    .venv\\Scripts\\python tests\\plan_tools_test.py
"""

import asyncio
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="test-key", ELEVENLABS_API_KEY="")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from tutor import plan as P  # noqa: E402
from tutor import memory, server, store, today  # noqa: E402
from tutor.session import TutorSession  # noqa: E402
from tutor.tools import ToolContext  # noqa: E402

c = TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"})
TODAY = P.study_date()
DAY = timedelta(days=1)


def ok(what: str) -> None:
    print(f"ok  {what}", flush=True)


def module(code: str, title: str) -> dict:
    return {"code": code, "title": title, "videos": 3, "video_min": 45, "mcqs": 20, "mcq_min": 40, "tbss": 2, "tbs_min": 30}


COURSE = {"provider": "Bookkeeping Basics", "units": [
    {"code": "U1", "title": "The books", "modules": [module("U1/M1", "Ledgers"), module("U1/M2", "Payables")]},
    {"code": "U2", "title": "The year end", "modules": [module("U2/M1", "Accruals")]}],
    "exams": [{"code": "ME1", "title": "Mini Exam 1", "covers": ["U1"], "after": "U1", "minutes": 60}]}


def learner(name: str, days: int = 60, minutes: int = 240, course: dict = COURSE) -> str:
    sid = store.create_subject(name)["id"]
    store._write(P.course_path(sid), course)
    P.build(sid, (TODAY + days * DAY).isoformat(), minutes, minutes, today=TODAY)
    return sid


def item(sid: str, tid: str) -> dict:
    return P._find(P.load_plan(sid), tid)


async def tools() -> None:
    sid = learner("Tools")
    ctx = ToolContext(sid, "sess-1", lambda: None, lambda: 5)

    async def record(tid: str, **more) -> str:
        r = await ctx.run("complete_plan_task", {"task_id": tid, **more})
        assert not r.is_error and r.events == [{"type": "plan"}], r.content
        return r.content

    # Talked through, and done: the tutor says which.
    said = await record("U1/M1-teachback", outcome="covered")
    assert "is marked as covered: talked through, not done alone yet" in said and "comes round again on" in said, said
    assert not item(sid, "U1/M1-teachback")["done"] and ctx.ticked == [], "the recap doesn't call it done"
    r = await ctx.run("complete_plan_task", {"task_id": "U1/M1-teachback"})  # (with nothing on record of it: see on_record)
    assert r.is_error and not item(sid, "U1/M1-teachback")["done"], r.content
    said = await record("U1/M1-teachback")
    assert "U1/M1 Ledgers" in said and "is ticked off" in said and len(ctx.ticked) == 1, said
    # Taken back, by whoever ticked it off, and once only.
    said = await record("U1/M1-teachback", outcome="undo")
    assert "is on the plan again, with 15m to do" in said and not item(sid, "U1/M1-teachback")["done"] and ctx.ticked == [], said
    await record("U1/M1-teachback", outcome="undo")
    r = await ctx.run("complete_plan_task", {"task_id": "U1/M1-teachback", "outcome": "undo"})
    assert not r.is_error and "nothing to take back" in r.content and r.events == [], r.content
    # Left out with what goes with it, and put back.
    said = await record("ME1", outcome="skipped")
    assert "Mini Exam 1 (U1) is left out of the plan, and with it Review Mini Exam 1" in said, said
    await record("ME1", outcome="undo")
    assert not P.summary(P.load_plan(sid), TODAY)["left_out"]
    # When only a part of an item is planned for today, its id alone is all of it: that is said, with what to do if it wasn't.
    short = learner("Short days", minutes=25)
    ctx_short = ToolContext(short, "sess-2", lambda: None, lambda: 5)
    said = (await ctx_short.run("complete_plan_task", {"task_id": "U1/M1-videos"})).content
    assert item(short, "U1/M1-videos")["done"] and "all of it, with the 20m that weren't for today" in said, said
    assert "only today's part (videos 1 to 2 of 3), take it back (undo)" in said, said
    await ctx_short.run("complete_plan_task", {"task_id": "U1/M1-videos", "outcome": "undo"})
    said = (await ctx_short.run("complete_plan_task", {"task_id": "U1/M1-videos", "count": 2})).content
    assert "all of it, with" not in said and 24 <= item(short, "U1/M1-videos")["done_min"] <= 28, said
    # (Simulations with their score too: how many right doesn't say how many of the simulations it is for.)
    half = learner("Half the simulations", minutes=45, course={"provider": "Bookkeeping Basics", "units": [
        {"code": "U1", "title": "The books", "modules": [{"code": "U1/M1", "title": "Ledgers", "tbss": 4, "tbs_min": 60}]}]})
    assert P.minutes_today(P.load_plan(half), "U1/M1-tbs") == 30, P.load_plan(half)["schedule"][TODAY.isoformat()]
    r = await ToolContext(half, "sess-3", lambda: None, lambda: 5).run("complete_plan_task", {
        "task_id": "U1/M1-tbs", "correct": 7, "total": 10})
    assert item(half, "U1/M1-tbs")["done"] and "all of it, with the 30m that weren't for today" in r.content, r.content
    assert "only today's part (simulations 1 to 2 of 4)" in r.content, r.content
    ok("the tutor records an item as done, covered or left out, and can take it back")

    # Answers counted live: the count grows, and is never added to itself.
    for n in range(1, 21):
        await ctx.run("log_answer", {"set": "U1/M1-mcq", "question": f"Q{n}", "correct": n > 6, "reason": "sound"})
        if n == 8:
            said = await record("U1/M1-mcq")
            assert "A part of" in said and "2 of 8 right" in said and "call this again with its id alone" in said, said
            assert item(sid, "U1/M1-mcq")["done_min"] == 16
    said = await record("U1/M1-mcq")
    t = item(sid, "U1/M1-mcq")
    assert t["done"] and t["result"] == {"correct": 14, "total": 20} and "14 of 20 right" in said and "parts before" not in said, said
    assert t["scores"][0]["missed"] == [f"Q{n}" for n in range(1, 7)] and "Counted live" not in t["note"]
    # A score of a part, given by the learner, and the rest without one.
    said = await record("U1/M2-mcq", correct=7, total=10, missed=["MCQ-2", "MCQ-5", "MCQ-9"])
    assert "A part of" in said and item(sid, "U1/M2-mcq")["done_min"] == 20, said
    said = await record("U1/M2-mcq", correct=4, total=10, spent=35)
    assert "With the parts before: 11 of 20." in said and "Added to the plan because the first attempt was low" in said, said
    assert P.load_plan(sid)["log"][-1]["minutes"] == 35
    assert "missed: MCQ-2, MCQ-5, MCQ-9)" in (await ctx.run("get_plan", {"days": 14})).content, "named with the session on misses"
    r = await ctx.run("complete_plan_task", {"task_id": "U1/M1-quiz"})
    assert r.is_error and "covered" in r.content and not item(sid, "U1/M1-quiz")["done"], "a quiz nobody asked isn't done"
    assert "outcome skipped" in r.content and "call this again" not in r.content, "calling again would bring a poor one back"
    # One with too few right isn't either: what it found missing is asked again, and the tutor tells them.
    for n in range(4):
        await ctx.run("log_answer", {"set": "U1/M1-quiz", "question": f"Recall {n}", "correct": n > 1, "reason": "sound"})
    r = await ctx.run("complete_plan_task", {"task_id": "U1/M1-quiz"})
    assert "marked as covered: too few of its questions were right" in r.content and "Tell them so." in r.content, r.content
    assert "2 of 4 right" in r.content and r.log[0]["outcome"] == "covered" and not item(sid, "U1/M1-quiz")["done"], r.log
    assert item(sid, "U1/M1-quiz")["title"] not in ctx.ticked, "the recap doesn't call it done"
    await record("U1/M1-quiz", outcome="undo")
    assert not item(sid, "U1/M1-quiz").get("result") and not item(sid, "U1/M1-quiz").get("covered_on")
    said = (await ctx.run("get_plan", {"days": 2})).content
    assert "DONE: Bookkeeping Basics: MCQs: U1/M1 Ledgers MCQs" in said and "59 days" not in said and "60 days from today" in said, said
    ok("a set's score is the answers logged, however often it is recorded, or the sum of the parts they give")


asyncio.run(tools())


async def left_unfinished() -> None:
    """A session that ends in the middle of a set: what was answered counts, and so does the first half's score."""
    sid = learner("Half a set")

    async def session_of(first: int, last: int, right_from: int, before_the_end=None) -> TutorSession:
        s = TutorSession(sid)
        for n in range(first, last + 1):
            await s.tools.run("log_answer", {"set": "U1/M1-mcq", "question": f"Q{n}", "correct": n >= right_from, "reason": "sound"})
        await s.tools.run("log_answer", {"set": "warm-up", "question": "W1", "correct": True, "reason": "sound"})
        if before_the_end:
            await before_the_end(s)
        s.tools.summary_saved = True
        await s._finish_ending()
        return s

    s = await session_of(1, 10, right_from=10)
    t = item(sid, "U1/M1-mcq")
    assert not t["done"] and t["result"] == {"correct": 1, "total": 10} and t["done_min"] == 20 and s.recap()["plan_done"] == [], t
    entry = P.load_plan(sid)["log"][-1]
    assert entry["task"] == "U1/M1-mcq" and entry["date"] == TODAY.isoformat(), entry
    assert "1/10 (10%), 10 of its 20 questions so far" in TutorSession(sid).system[0]["text"]
    s = await session_of(11, 20, right_from=12)
    t = item(sid, "U1/M1-mcq")
    assert t["done"] and t["result"] == {"correct": 10, "total": 20} and s.recap()["plan_done"] == [t["title"]], t
    assert any(x["id"] == "U1/M1-rework" for x in P.load_plan(sid)["tasks"]), "ten of twenty calls for a rework; nine of ten alone wouldn't"

    # What the tutor has recorded, or they have themselves, isn't counted a second time.
    async def recorded(s) -> None:
        r = await s.tools.run("complete_plan_task", {"task_id": "U1/M2-mcq", "correct": 3, "total": 6})
        assert not r.is_error, r.content
    s = TutorSession(sid)
    for n in range(6):
        await s.tools.run("log_answer", {"set": "U1/M2-mcq", "question": f"P{n}", "correct": n < 3, "reason": "sound"})
    await recorded(s)
    await s._finish_ending()
    assert item(sid, "U1/M2-mcq")["result"] == {"correct": 3, "total": 6}, item(sid, "U1/M2-mcq")
    # By the count, and three more after that: nine in all, however often it is looked at.
    s = TutorSession(sid)
    for n in range(9):
        await s.tools.run("log_answer", {"set": "U2/M1-mcq", "question": f"R{n}", "correct": True, "reason": "sound"})
        if n == 5:
            await s.tools.run("complete_plan_task", {"task_id": "U2/M1-mcq"})
    await s._finish_ending()
    await asyncio.to_thread(s._answers_to_plan)
    t = item(sid, "U2/M1-mcq")
    assert t["result"] == {"correct": 9, "total": 9} and not t["done"] and t["done_min"] == 18, t
    # A recall quiz is done with three answers; two are only a beginning, and leave it as it was. With one of three right it
    # comes round again.
    s = TutorSession(sid)
    for tid, count, right in (("U1/M1-quiz", 2, 2), ("U1/M2-quiz", 3, 3), ("U2/M1-quiz", 3, 1)):
        for n in range(count):
            await s.tools.run("log_answer", {"set": tid, "question": f"{tid}{n}", "correct": n < right, "reason": "sound"})
    # The work was done on the day of the session, also when that is closed on a later one.
    s.last_active -= 24 * 3600
    await s._finish_ending()
    assert not item(sid, "U1/M1-quiz")["done"] and not item(sid, "U1/M1-quiz").get("result")
    assert item(sid, "U1/M2-quiz")["done_on"] == (TODAY - DAY).isoformat(), item(sid, "U1/M2-quiz")
    t = item(sid, "U2/M1-quiz")
    assert not t["done"] and t["covered_on"] == (TODAY - DAY).isoformat() and t["title"] not in s.recap()["plan_done"], t
    assert s.recap()["tally"] == {"correct": 6, "total": 8}, "all they answered in it, not only the last set"
    # One they ticked off themselves on the page stays ticked off, however it went: nobody would tell them that it isn't any more.
    s = TutorSession(sid)
    for n in range(3):
        await s.tools.run("log_answer", {"set": "U1/M1-quiz", "question": f"Again {n}", "correct": n < 1, "reason": "sound"})
    today.finish(sid, "U1/M1-quiz")
    await s._finish_ending()
    t = item(sid, "U1/M1-quiz")
    assert t["done"] and not t.get("covered_on") and t["result"] == {"correct": 1, "total": 3}, t
    # A row or two of a simulation don't say how much of the simulations was done: they aren't taken for a part of them.
    s = TutorSession(sid)
    for n in range(2):
        await s.tools.run("log_answer", {"set": "U2/M1-tbs", "question": f"Row {n}", "correct": n > 0, "reason": "sound"})
    await s._finish_ending()
    t = item(sid, "U2/M1-tbs")
    assert not t["done_min"] and not t.get("result"), t
    ok("answers logged for a set nobody ticked off are put on the plan when the session ends, once")

    # The end of a session offers to tick off the item it began with: not when it is to come round again, or is left out.
    for tid, became in (("U2/M1-quiz", {"correct": 1, "total": 5}), ("U2/M1-teachback", {"outcome": "covered"}),
                        ("U2/M1-tbs", {"outcome": "skipped"})):
        s = TutorSession(sid, task_id=tid)
        assert s.recap()["plan_left"] == item(sid, tid)["title"], "nothing has been done about it today"
        r = await s.tools.run("complete_plan_task", {"task_id": tid, **became})
        assert not r.is_error and not item(sid, tid)["done"] and s.recap()["plan_left"] == "", (tid, r.content, s.recap())
    ok("the end of a session doesn't offer to tick off what has just been put down as covered or left out")


async def on_record() -> None:
    """A teach-back or a review that leaves nothing on record is asked about once: did they do it, or was it only talked
    through? Whatever has been recorded on its module in the session will do."""
    sid = learner("Nothing to show")
    store.save_progress(sid, {**store.load_progress(sid), "topics": [
        {"section": "", "module": "U1/M1 Ledgers", "topic": "Which side a debit goes on", "status": "In progress", "note": ""},
        {"section": "", "module": "U1/M2 Payables", "topic": "Accruals", "status": "In progress", "note": ""}]})
    item_id = memory.add_review(sid, "question", "Which side does a debit go on?", topic="Which side a debit goes on")[0]["id"]
    n = 0

    async def ticks(*before, task="U1/M1-teachback", **more) -> str:
        """What a new session is told when it ticks the item off, after these calls."""
        nonlocal n
        n += 1
        ctx = ToolContext(sid, f"sess-{n}", lambda: None, lambda: 5, said=lambda: ["I debit cash when it comes in"])
        for name, args in before:
            r = await ctx.run(name, args)
            assert not r.is_error, r.content
        r = await ctx.run("complete_plan_task", {"task_id": task, **more})
        assert r.is_error == ("Not ticked off" in r.content), r.content
        if r.is_error:
            assert not item(sid, task)["done"] and "outcome covered" in r.content, r.content
            again = await ctx.run("complete_plan_task", {"task_id": task, **more})
            assert not again.is_error and item(sid, task)["done"], "asked once: the tutor has the last word"
        await ctx.run("complete_plan_task", {"task_id": task, "outcome": "undo"})
        return r.content

    def topic(module: str, name: str) -> tuple:
        return "record_progress", {"module": module, "topic": name, "status": "Practised with support", "evidence": "Said it",
                                   "learner_words": "I debit cash when it comes in", "independent": False}

    def answer(name: str) -> tuple:
        return "log_answer", {"set": name, "question": "Q1", "correct": True, "reason": "sound"}

    here, there = topic("U1/M1", "Which side a debit goes on"), topic("U1/M2", "Accruals")
    brought_back = "record_review", {"id": item_id, "result": "helped"}
    assert "this session has recorded nothing on U1/M1. " in await ticks()
    for before in (there, answer("U1/M2-mcq")):
        assert "nothing on U1/M1" in await ticks(before), before
    for before in (here, answer("U1/M1-mcq"), answer("Depreciation simulation"), brought_back):
        assert "is ticked off" in await ticks(before), before
    assert "nothing on U1/M2" in await ticks(brought_back, task="U1/M2-review"), "a review of misses is asked about too"
    assert "is ticked off" in await ticks(there, task="U1/M2-review")
    # What went wrong in a test can be on any module; and what is only a part, or was only talked through, isn't asked about.
    for task in ("U1-practice-review", "ME1-review"):
        assert "recorded nothing. " in await ticks(task=task) and "is ticked off" in await ticks(there, task=task), task
    assert "A part of" in await ticks(minutes=5) and "marked as covered" in await ticks(outcome="covered")
    ok("a teach-back or a review that left nothing on record is asked about, once")


async def last_of_the_day() -> None:
    """With the day's last item done, a session isn't hurried to its end when there is something left to do in it."""
    sid = learner("The last one", minutes=20)
    minutes = 2
    ctx = ToolContext(sid, "sess-3", lambda: None, lambda: minutes)

    async def tick_all() -> str:
        said = ""
        while entries := [e for e in P.summary(P.current(sid), days=0)["today"]["entries"] if not e["done"]]:
            said = (await ctx.run("complete_plan_task", {"task_id": entries[0]["task"], "minutes": entries[0]["minutes"]})).content
        assert "last item planned for today" in said, said
        return said

    said = await tick_all()
    assert "ask whether they want to leave it there" in said and "goodbye" not in said, said
    P.set_days(sid, TODAY.isoformat(), None, 60, None)
    memory.add_review(sid, "question", "Which side does a debit go on?", in_days=0)
    minutes = 40
    said = await tick_all()
    assert "Still to bring back today: r1." in said and "goodbye" not in said, said
    P.set_days(sid, TODAY.isoformat(), None, 120, None)
    await ctx.run("record_review", {"id": "r1", "result": "alone"})
    said = await tick_all()
    assert "Close the day with them, unless they want to go on" in said and "say goodbye" in said, said
    r = await ctx.run("complete_plan_task", {"task_id": "U2/M1-mcq", "correct": 5})
    assert r.is_error and "out of how many" in r.content, r.content
    ok("after the day's last item the tutor goes on with what is due, asks, or closes the day, as the session stands")


asyncio.run(left_unfinished())
asyncio.run(on_record())
asyncio.run(last_of_the_day())

# --- On the day of the exam -----------------------------------------------------------------------------------------------------
sid = learner("Exam day", 1)
pl = P.load_plan(sid)
pl["exam_date"] = TODAY.isoformat()
P.save_plan(sid, pl)
said = asyncio.run(ToolContext(sid, "sess-2", lambda: None, lambda: 5).run("get_plan", {})).content
assert "today. Pace: the exam is today." in said and "None" not in said and "to do" not in said, said
ok("on the day of the exam the tutor isn't told of work that is planned or late")

# --- The day's own endpoints ----------------------------------------------------------------------------------------------------
sid = learner("The day")
steps = c.get("/api/today", params={"subject_id": sid}).json()["view"]["steps"]
back = next(s for s in steps if s["kind"] == "teachback")
r = c.post(f"/api/today/steps/{back['task']}/done", json={"subject_id": sid, "outcome": "covered", "seen": back["done_min"]})
assert r.status_code == 200 and "marked as covered" in r.json()["note"], r.text
assert next(s for s in r.json()["view"]["steps"] if s["task"] == back["task"])["state"] == "covered"
mcq = next(s for s in steps if s["kind"] == "mcq")["task"]
P.complete(sid, mcq, count=5)
r = c.post(f"/api/today/steps/{mcq}/done", json={"subject_id": sid, "seen": 0})
assert r.status_code == 409 and "has changed since" in r.json()["detail"], r.text
assert c.post(f"/api/today/steps/{mcq}/undo", json={"subject_id": sid}).status_code == 200 and item(sid, mcq)["done_min"] == 0
P.complete(sid, mcq, TODAY - DAY)
r = c.post(f"/api/today/steps/{mcq}/undo", json={"subject_id": sid})
assert r.status_code == 409 and "not today" in r.json()["detail"], r.text
r = c.post(f"/api/today/steps/{mcq}/done", json={"subject_id": sid, "outcome": "forgotten"})
assert r.status_code == 400 and "done, covered or skipped" in r.json()["detail"], r.text
assert c.post("/api/today/steps/nope/open", json={"subject_id": sid}).status_code == 404
r = c.post("/api/today/steps/x/open", json={"subject_id": store.create_subject("No plan")["id"]})
assert r.status_code == 400 and "No study plan" in r.json()["detail"], r.text
ok("the day's endpoints take what became of a step, and answer in words what can't be done")

# One damaged plan leaves the other subjects as they are.
first = server._default_subject()
P.plan_path(next(s["id"] for s in store.list_subjects() if s["id"] != first and P.plan_path(s["id"]).exists())).write_text("{")
assert server._default_subject() == first and c.get("/api/today").status_code == 200
ok("a damaged plan doesn't stop the app from opening with another subject")

# --- What a session is told ---------------------------------------------------------------------------------------------------------
sid = learner("Session")
P.complete(sid, "U1/M1-mcq", correct=12, total=20)
told = TutorSession(sid).system[0]["text"]
assert 'outcome "covered"' in told and 'What "done" means' in told
assert next(line for line in told.split("\n") if line.startswith("- U1/M1 Ledgers")).count("12/20") == 1, "the map's list knows the plan"
ok("a session's instructions say what done means, and how far each module is by the plan")
told = TutorSession(sid, task_id="U1/M1-review").system[0]["text"]
assert "They opened it for one item of the plan, [U1/M1-review] " in told and "didn't set a focus" not in told, told[-400:]
assert "The learner didn't set a focus: go by the study plan and what it says for today." in TutorSession(sid).system[0]["text"]
ok("a session opened for one item of the plan starts with that")
sid = learner("Talked through", minutes=50)
P.complete(sid, "U1/M1-videos")
assert "About 15 minutes of today's planned study is left." in TutorSession(sid)._time_note(20)
P.complete(sid, "U1/M1-teachback", outcome="covered")
assert P.summary(P.load_plan(sid))["today"]["minutes_left"] == 0 and "today's" not in TutorSession(sid)._time_note(20)
ok("now and then a session is told how much of today is left: as much as the page says")
