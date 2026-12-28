"""Offline checks for what a day planner may read (tutor/link.py): what the answer says for a plan that is on pace, behind,
under way, over or not there; that reading changes no file; and the server, asked by a real MCP client.

Runs on the made-up course in tests/fixtures/course.json, in a temporary folder; data/ is never read.

    .venv\\Scripts\\python tests\\link_test.py
"""

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
os.environ.update(TUTOR_DATA_DIR=str(tmp), TUTOR_LINK_SUBJECT="bookkeeping-basics", TUTOR_SITE="https://tutor.example",
                  TUTOR_NOTIFY_URL="", K_SERVICE="", TUTOR_DAY_START_HOUR="4")
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-used")
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import httpx2  # noqa: E402
from ports import free_port  # noqa: E402

from tutor import link, store  # noqa: E402
from tutor import plan as P  # noqa: E402

D0 = date(2026, 12, 14)  # a Monday
EXAM = date(2027, 1, 28)


def files() -> dict[str, str]:
    return {str(p.relative_to(tmp)): hashlib.sha256(p.read_bytes()).hexdigest() + str(p.stat().st_mtime_ns)
            for p in tmp.rglob("*") if p.is_file() and p.name != ".lock"}


def subject(name: str, course: bool = True) -> str:
    sid = store.create_subject(name)["id"]
    if course:
        shutil.copy(ROOT / "tests" / "fixtures" / "course.json", P.course_path(sid))
    return sid


def scheduled(sid: str, day: date) -> list[dict]:
    return P.load_plan(sid)["schedule"].get(day.isoformat(), [])


def test_answer() -> str:
    sid = subject("Bookkeeping Basics")
    assert link.study(today=D0) == {}, "nothing to say yet, and that is no error"
    P.build(sid, EXAM.isoformat(), 120, 240, today=D0)
    P.set_days(sid, "2026-12-16", None, 0, today=D0)
    said = link.study(today=D0)
    assert list(said) == ["goal", "plan", "next", "items"] and json.loads(json.dumps(said)) == said, list(said)
    assert said["goal"] == {"name": "Bookkeeping Basics", "date": "2027-01-28", "hours": 18, "onPace": True}, said["goal"]

    by_day = {x["date"]: x["minutes"] for x in said["plan"]}
    assert "2026-12-16" not in by_day and min(by_day) == "2026-12-14" and max(by_day) == "2026-12-27", by_day
    for day, minutes in by_day.items():
        assert minutes == sum(e["minutes"] for e in scheduled(sid, date.fromisoformat(day))), day

    order = list(dict.fromkeys(e["task"] for day in sorted(P.load_plan(sid)["schedule"]) for e in P.load_plan(sid)["schedule"][day]))
    tasks = {t["id"]: t for t in P.load_plan(sid)["tasks"]}
    wanted = [tasks[i]["title"] for i in order if not P.is_sitting(tasks[i])][:20]
    assert [x["title"] for x in said["next"]] == wanted and len(set(wanted)) == 20, said["next"]
    first = said["next"][0]
    assert first == {"title": tasks[order[0]]["title"], "minutes": 132, "link": "https://tutor.example"}, first
    assert scheduled(sid, D0)[0]["minutes"] < 132, "it takes more than a day, and is there once with all of it"

    sims = [t for t in tasks.values() if P.is_sitting(t)]
    exam = next(x for x in said["items"] if x["id"] == f"{sid}/exam")
    assert exam == {"id": f"{sid}/exam", "title": "Bookkeeping Basics exam", "date": "2027-01-28", "event": True, "minutes": 240}, exam
    assert [x["id"] for x in said["items"] if "event" in x] == [exam["id"]], "only the real one is something to be at"
    assert len(said["items"]) == len(sims) + 1 and len(sims) >= 2 and said["items"][-1] == exam, said["items"]
    for t in sims:
        x = next(x for x in said["items"] if x["id"] == f"{sid}/{t['id']}")
        on = date.fromisoformat(x["date"])
        assert t["id"] in [e["task"] for e in scheduled(sid, on)] and t["title"] in x["title"], x
        near = {y["date"]: y["minutes"] for y in link.study(today=on)["plan"]}
        assert near.get(x["date"], 0) <= 60, f"a simulated exam is among the dates, and not in that day's study as well: {near}"
    print("ok  the goal, how long each day is, the steps in order and the exams are as in the plan")
    return sid


def test_done(sid: str) -> None:
    # A session of 50 minutes in which a step was ticked off, and more ticked off than that: the rest was done elsewhere.
    first = scheduled(sid, D0)[0]["task"]
    whole = {x["date"]: x["minutes"] for x in link.study(today=D0)["plan"]}["2026-12-14"]
    P.complete(sid, first, today=D0, finished=False, minutes=112, spent=70)
    said = link.study(today=D0)
    assert said["days"] == [{"date": "2026-12-14", "minutes": 70}], said["days"]
    today = {x["date"]: x["minutes"] for x in said["plan"]}["2026-12-14"]
    left = sum(e["minutes"] for e in scheduled(sid, D0))
    assert today == 70 + left and 0 < left < whole, "all of the day's study, also once a part is done"
    store.add_log(sid, "20261214-180500-aaaa", ["A1"], "Debits.", minutes=50)
    assert link.study(today=D0)["days"] == [{"date": "2026-12-14", "minutes": 20},
                                            {"date": "2026-12-14", "start": "18:05", "minutes": 50}]
    # Corrected, so is its line; one that was left open, or whose time isn't known yet, has none.
    store.amend_log(sid, {"20261214-180500-aaaa": {"minutes": 68}})
    store.add_log(sid, "20261213-090000-bbbb", [], "Left open.", minutes=1010)
    store.add_log(sid, "20261214-200000-cccc", [], "Under way.")
    assert link.study(today=D0)["days"] == [{"date": "2026-12-14", "start": "18:05", "minutes": 68}]
    # Past midnight, it has the date of the clock, and counts for the study day it belongs to.
    store.add_log(sid, "20261215-011500-dddd", [], "Late.", minutes=30)
    assert link.study(today=D0 + timedelta(days=1))["days"][-1] == {"date": "2026-12-15", "start": "01:15", "minutes": 30}
    assert "days" not in link.study(today=D0 + timedelta(days=15)), "only the last 14 days"
    print("ok  what was done: a line for each session, the rest of what was ticked off, and nothing twice")


def test_reads_only(sid: str) -> None:
    before = files()
    at_three = D0 + timedelta(days=1)  # by the calendar: the study day of the 14th still runs, and the plan was laid out for it
    assert P.load_plan(sid)["packed_on"] == D0.isoformat()
    said = link.study(today=at_three)
    assert said["plan"][0]["date"] == at_three.isoformat() and said["plan"][0]["minutes"] >= 90, said["plan"][0]
    link.study(today=D0 + timedelta(days=20))
    assert files() == before, "reading wrote something"
    # What it says of the next day is what the app itself lays out when that day has come.
    P.current(sid, at_three)
    assert link.study(today=at_three) == said
    print("ok  it is laid out for the day ahead without a file being changed, as the app does it when the day has come")


def test_usual_week() -> None:
    sid = subject("Sundays Off")
    P.build(sid, EXAM.isoformat(), 75, 165, today=D0)
    assert link.study(sid, D0)["goal"]["hours"] == 11.8
    for n in range(6, (EXAM - D0).days, 7):
        P.set_days(sid, (D0 + timedelta(days=n)).isoformat(), None, 0, today=D0)
    P.set_days(sid, "2026-12-21", "2026-12-25", 180, today=D0)  # one other week doesn't make it the usual one
    said = link.study(sid, D0)
    assert said["goal"]["hours"] == 9 and all(date.fromisoformat(x["date"]).weekday() < 6 for x in said["plan"]), said["goal"]
    assert link.study(sid, EXAM)["goal"]["hours"] == 11.8, "on the day itself there are no days left to go by"
    print("ok  the hours of a usual week leave out a day that is always free")


def test_others() -> None:
    late = subject("Behind")
    P.build(late, (D0 + timedelta(days=21)).isoformat(), 30, 30, today=D0)
    said = link.study(late, D0)
    assert said["goal"]["onPace"] is False and said["goal"]["hours"] == 3.5, said["goal"]
    exam = D0 + timedelta(days=21)
    said = link.study(late, exam)
    assert "onPace" not in said["goal"] and [x["id"] for x in said["items"]] == ["behind/exam"] and "plan" not in said, said
    assert link.study(late, exam + timedelta(days=1)) == {}, "it is over"

    bare = subject("No plan", course=False)
    store.add_log(bare, "20261214-101500-aaaa", [], "Talked.", minutes=25)
    assert link.study(bare, D0) == {"days": [{"date": "2026-12-14", "start": "10:15", "minutes": 25}]}

    book = store.create_subject("A Book")["id"]
    P.save_course_text(book, json.dumps({"title": "A Book", "kind": "book", "units": [{"code": "P1", "title": "Part 1", "modules": [
        {"code": "C1", "title": "One", "pages": 20}, {"code": "C2", "title": "Two", "pages": 30}]}]}))
    P.build(book, (D0 + timedelta(days=30)).isoformat(), 30, 30, today=D0)
    said = link.study(book, D0)
    assert P.is_book(P.load_plan(book)) and "items" not in said and said["next"] and said["goal"]["date"], said
    try:
        link.study("not-there", D0)
        raise AssertionError("a subject that isn't there")
    except LookupError:
        pass
    print("ok  a plan that is behind, over or missing, and a book, which has no exam to be at")


async def ask(url: str) -> None:
    from mcp import Client

    for mode in ("auto", "legacy"):  # the protocol of today, and the one before it
        async with Client(url, mode=mode) as client:
            tools = (await client.list_tools()).tools
            assert [t.name for t in tools] == ["read_study"] and tools[0].annotations.read_only_hint is True, tools
            assert not tools[0].input_schema.get("required") and not tools[0].input_schema.get("properties"), tools[0].input_schema
            got = await client.call_tool("read_study", {})
            assert not got.is_error and got.structured_content == link.study(), got
            assert json.loads(got.content[0].text) == got.structured_content


def test_server(sid: str) -> None:
    P.build(sid, (date.today() + timedelta(days=45)).isoformat(), 120, 240)
    before, port = files(), free_port()
    env = {**os.environ, "TUTOR_PORT": str(port - 1)}
    start = [sys.executable, "-m", "tutor.link"]
    no = subprocess.run(start, cwd=ROOT, env={**env, "TUTOR_LINK_SUBJECT": " "}, capture_output=True, text=True, timeout=60)
    assert no.returncode and "TUTOR_LINK_SUBJECT isn't set" in no.stderr, no.stderr
    url = f"http://127.0.0.1:{port}/mcp"
    server = subprocess.Popen(start, cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(240):
            try:
                httpx2.get(url, timeout=2)
                break
            except httpx2.TransportError:
                assert server.poll() is None, server.stderr.read()
                time.sleep(0.25)
        asyncio.run(ask(url))
        call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "read_study", "arguments": {}}}
        headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
        got = httpx2.post(url, json=call, headers=headers, timeout=20)
        assert got.status_code == 200 and got.headers["content-type"].startswith("application/json"), (got.status_code, got.text[:300])
        assert got.json()["result"]["structuredContent"]["goal"]["name"] == "Bookkeeping Basics", got.text[:300]
        # Another site's name pointed at this computer, from a browser on it.
        assert httpx2.post(url, json=call, headers={**headers, "Host": "elsewhere.example"}, timeout=20).status_code >= 400
        assert httpx2.get(f"http://127.0.0.1:{port}/api/subjects", timeout=20).status_code == 404, "there is nothing else there"
        assert files() == before
    finally:
        server.terminate()
        server.wait(20)
    print("ok  a real MCP client finds one tool, that only reads, and gets the answer in one piece")


def test_unreadable(sid: str) -> None:
    from mcp import Client

    # A file that can't be read is said to be so, without where it is or what is in it.
    path = P.plan_path(sid)
    path.write_text("{ not json", encoding="utf-8")

    async def call():
        async with Client(url) as client:
            return await client.call_tool("read_study", {})

    import threading

    import uvicorn
    port = free_port()
    url = f"http://127.0.0.1:{port}/mcp"
    server = uvicorn.Server(uvicorn.Config(link.app(), host="127.0.0.1", port=port, log_level="critical"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    got = asyncio.run(call())
    server.should_exit = True
    thread.join(20)
    said = got.content[0].text
    assert got.is_error and "can't be read just now" in said and "plan.json" not in said and str(tmp) not in said, said
    print("ok  a plan that can't be read is an error that says so, and no more")


if __name__ == "__main__":
    basics = test_answer()
    test_done(basics)
    test_reads_only(basics)
    test_usual_week()
    test_others()
    test_server(basics)
    test_unreadable(basics)
    print("Link tests passed.")
