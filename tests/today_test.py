"""Offline checks for the day runner (no API calls): the current step, timing, parts, course-platform links,
notes, the app's endpoints, and the session history the app replays on reopening.

Runs on the made-up course in tests/fixtures/course.json, in a temporary folder; data/ is never read.

    .venv\\Scripts\\python tests\\today_test.py
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
os.environ["TUTOR_DATA_DIR"] = str(tmp)
os.environ.setdefault("ANTHROPIC_API_KEY", "test-key-not-used")
sys.path.insert(0, str(ROOT))

from tutor import plan as P  # noqa: E402
from tutor import store  # noqa: E402
from tutor import today as T  # noqa: E402

SID = store.create_subject("Bookkeeping Basics")["id"]
shutil.copy(ROOT / "tests" / "fixtures" / "course.json", P.course_path(SID))
assert P.check_course(P.load_course(SID)) == ([], []), P.check_course(P.load_course(SID))

D0 = date(2026, 12, 14)  # a Monday
NOW = datetime(2026, 12, 14, 18, 0)
P.build(SID, "2027-01-28", 120, 240, today=D0)

# --- The first view: one current step, timed, with a link for each step done in the course platform --------
v = T.view(SID, NOW)
steps = v["steps"]
assert steps, "today has steps"
cur = [s for s in steps if s["state"] == "current"]
assert len(cur) == 1 and cur[0]["task"] == v["current"] == steps[0]["task"], cur
assert v["budget"] == 120 and v["days_left"] == (date(2027, 1, 28) - D0).days
for s in steps:
    if s["where"] == "course":
        assert s["link"] and s["link"]["url"].startswith("https://learn.example.com/"), s
        # The platform is called what the course map calls it, on the button and in the list.
        assert s["link"]["label"].endswith("in Summit") and s["label"].startswith("Summit: "), s
        assert s["how"] and "Summit" not in s["how"][:6], s["how"]
    else:
        assert s["where"] == "tutor" and s["link"] is None and s["label"].startswith("Tutor: "), s
assert v["provider"] == "Summit"
print("Today:", [(s["task"], s["minutes"], s["state"]) for s in steps])
print("How:", steps[0]["how"])

# --- Opening the course platform restarts the timer; Done records the time spent and moves on --------------
first = steps[0]["task"]
assert steps[0]["where"] == "course" and steps[0]["minutes"] == 112, steps[0]  # 112 of the videos' 132 minutes
assert "Today: videos 1 to 5 of 6. Stop after video 5;" in steps[0]["how"], steps[0]["how"]  # the rest: tomorrow
# The tutor is told the same: in its instructions, and when the step comes up next.
pl = P.load_plan(SID)
assert "(1h 52m, part of 2h 12m still to do; videos 1 to 5 of 6). Summit → " in P.prompt_block(pl, D0), P.prompt_block(pl, D0)
assert T.describe(P._find(pl, first), "Summit", pl).endswith("(in Summit, about 1h 52m today, of the 2h 12m left; videos 1 to 5 of 6)")
T.go_away(SID, first, NOW + timedelta(minutes=2))
v = T.view(SID, NOW + timedelta(minutes=10))
assert v["steps"][0]["away"] and v["steps"][0]["elapsed_s"] == 8 * 60, v["steps"][0]
out = T.finish(SID, first, now=NOW + timedelta(minutes=47))
assert out["spent"] == 45, out["spent"]
pl = P.load_plan(SID)
log = [e for e in pl["log"] if e["task"] == first]
assert log and log[-1]["minutes"] == 45, log
note = T.finish_note(out)
assert note.startswith("[App:") and "45m" in note, note
assert "Becker" not in note, note
assert out["next_task"] and out["next"] == out["view"]["current"] and out["next"] in note, note
assert pl["active"]["task"] == out["next"] and not pl["active"].get("away")
print("Note:", note)

# It was today's part of a longer item: Done ticks off the part only, and the item doesn't come back today.
assert out["part"] and not out["task"]["done"] and out["task"]["done_min"] == 112, out["task"]
assert all(e["task"] != first for e in pl["schedule"].get(D0.isoformat(), [])), "rested today"
assert "today's part of" in note and "the rest (20m) is on a later day" in note, note
print("Part:", first, "->", out["task"]["done_min"], "of", out["task"]["minutes"])

# A whole step done in the course platform: the tutor hears where, by the platform's own name, and asks for
# the score. The score can follow a step that's already ticked off.
mcq = next(t for t in P.load_plan(SID)["tasks"] if t["kind"] == "mcq" and not t["done"])
o = T.finish(SID, mcq["id"], now=NOW + timedelta(minutes=90))
whole = T.finish_note(o)
assert not o["part"] and f"tapped Done on {mcq['title']} in Summit" in whole, whole
assert "ask for the first-attempt score" in whole and "Becker" not in whole, whole
o = T.finish(SID, mcq["id"], correct=5, total=mcq["counts"], now=NOW + timedelta(minutes=91))
assert o["task"]["result"] == {"correct": 5, "total": mcq["counts"]}
assert any(a["id"] == f"{mcq['module']}-rework" for a in o["added"]), "a low first attempt adds a rework"
assert len([e for e in P.load_plan(SID)["log"] if e["task"] == mcq["id"]]) == 1, "the score adds no time"

# Undo puts a step back.
P.undo(SID, mcq["id"], today=D0)
assert not P._find(P.load_plan(SID), mcq["id"])["done"]

# --- Concrete stopping points for parts --------------------------------------------------------------------
course = P.load_course(SID)
t = {"id": "A2-M1-videos", "kind": "videos", "module": "A2-M1", "unit": "A2", "minutes": 100, "done_min": 0,
     "detail": "", "title": "x"}
m = T._module(course, "A2-M1")[1]
txt = T.steps_text(course, t, 50)
assert f"of {m['videos']}" in txt and "Stop after" in txt, txt
t["done_min"] = 50
assert "Stop after" not in T.steps_text(course, t, 50), T.steps_text(course, t, 50)
# The rest of an item, opened by itself on the day before it is planned, isn't said to be for today.
rest = T.item(P.load_plan(SID), first, course)
assert rest["days"] == [{"date": "2026-12-15", "minutes": 20}] and " What is left: video 6 of 6. " in rest["how"], rest
print("Part text:", txt)

# --- Notes for the tutor -----------------------------------------------------------------------------------
assert T.start_note(SID, NOW).startswith("[App: the learner tapped Begin")
assert "reopened" in T.resume_note(SID, NOW)
exam = next(t for t in P.load_plan(SID)["tasks"] if t["kind"] == "exam")
assert "total = 100" in T.score_ask(exam) and "the score Summit gave" in T.score_ask(exam, "Summit")
assert T.link(course, exam)["url"].endswith("/view")
# An address typed without https:// is one all the same; anything else never gets behind a button.
home, unit = course["links"]["home"], course["units"][1]
for typed, opens in (("www.x.example/a2 b", "https://www.x.example/a2 b"), ("HTTP://x.example", "HTTP://x.example"),
                     ("javascript:x()", home), ("//summit.example", home), ("the second tab", home), (7, home), ("", home)):
    assert T.link({**course, "units": [course["units"][0], unit | {"url": typed}]}, t)["url"] == opens, typed

# A course map that doesn't name its platform: plain words instead, never another course's name.
unnamed = {k: v for k, v in course.items() if k != "provider"}
assert T.link(unnamed, exam)["label"].endswith("in the course platform")
assert P.label("mcq", unnamed) == "Course: MCQs" and P.label("mcq", course) == "Summit: MCQs"
assert P.label("teachback", course) == "Tutor: teach-back" and P.label("final", course) == "Final light review"
tasks = P.build_tasks(unnamed, 1.25)
assert not any("Becker" in t["title"] + t["detail"] for t in tasks)
assert next(t for t in tasks if t["kind"] == "videos")["detail"].startswith("The course platform → A1 → M1 ")
assert next(t for t in P.build_tasks(course, 1.25) if t["kind"] == "videos")["detail"].startswith("Summit → A1 → M1 ")
# A module whose code has no unit in it is still usable.
assert P.short_code("A1-M2") == "M2" and P.short_code("Chapter7") == "Chapter7"
# Simulated exams: marked as such, or coded SE...
assert [e["code"] for e in course["exams"] if P.is_simulated(e)] == ["SE1", "FINAL"]
pins = {t["id"]: t["pin"] for t in tasks if t.get("pin")}
assert pins["SE1"] == "first_sim" and pins["FINAL"] == "last_sim", pins

# --- The endpoints ------------------------------------------------------------------------------------------
from fastapi.testclient import TestClient  # noqa: E402

from tutor import server  # noqa: E402
from tutor.session import TutorSession  # noqa: E402

# Requests the way the app's own page sends them: to this computer's address, with the app's marker header.
c = TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"})

# Anything else is turned away: a page on another site can't add the header to a request it fires at the app,
# and a site that points its own name at this computer is recognised by that name.
outsider = TestClient(server.app, base_url="http://127.0.0.1:8765")
assert outsider.post("/api/today/begin", json={}).status_code == 403
assert outsider.post("/api/subjects", json={"name": "Planted"}).status_code == 403
assert outsider.get("/api/today").status_code == 200, "reading needs no marker"
rebound = TestClient(server.app, base_url="http://evil.example:8765", headers={"X-Requested-With": "XMLHttpRequest"})
assert rebound.get("/api/today").status_code == 400
assert rebound.post("/api/today/begin", json={}).status_code == 400
assert TestClient(server.app, base_url="http://localhost:8765").get("/api/today").status_code == 200
page = c.get("/")
assert "script-src 'self'" in page.headers["content-security-policy"]
assert page.headers["x-content-type-options"] == "nosniff"

r = c.get("/api/today").json()
assert r["subject_id"] == SID and r["view"]["steps"] and r["session_id"] is None, r
b = c.post("/api/today/begin", json={}).json()
assert b["session_id"] and not b["resumed"] and b["history"] == []
assert c.get("/api/today").json()["session_id"] == b["session_id"]
b2 = c.post("/api/today/begin", json={}).json()
assert b2["session_id"] == b["session_id"], "same session all day"


# The day's own session opens with today's steps and the one to do now; a session started any other way (a
# focus, a single plan item) keeps the ordinary opening. No API call: the session's turn is stood in for.
def _watch(session_id):
    seen = []

    async def turn(kind, text="", *rest, **options):
        seen.append((kind, text))
        yield {"type": "text", "text": "ok"}

    server.sessions[session_id].turn = turn
    return seen


seen = _watch(b["session_id"])
assert c.post(f"/api/sessions/{b['session_id']}/turn", json={"kind": "start"}).status_code == 200
assert len(seen) == 1 and seen[0][0] == "opening", seen
assert seen[0][1].startswith("[App: the learner tapped Begin for today's study") and b["view"]["current"] in seen[0][1], seen
del server.sessions[b["session_id"]].turn
SECOND = store.create_subject("Another Subject")["id"]  # (a subject has one session open at a time)
other = c.post("/api/sessions", json={"subject_id": SECOND}).json()["session_id"]
seen = _watch(other)
assert c.post(f"/api/sessions/{other}/turn", json={"kind": "start"}).status_code == 200
assert seen == [("start", "")], seen
server.sessions.pop(other)

cur = b["view"]["current"]
done_before = P._find(P.load_plan(SID), cur)["done_min"]  # the step may be one a part of which is already done
assert c.post(f"/api/today/steps/{cur}/open", json={}).json()["view"]["steps"]
d = c.post(f"/api/today/steps/{cur}/done", json={}).json()
assert d["note"].startswith("[App:") and d["view"]["current"] != cur
assert c.post(f"/api/today/steps/{cur}/undo", json={}).json()["view"]["current"] == cur
assert c.post("/api/today/steps/nope/done", json={}).status_code == 404

# A repeated Done (a double tap) changes nothing and tells the tutor nothing new.
n_log = len(P.load_plan(SID)["log"])
assert c.post(f"/api/today/steps/{cur}/done", json={}).json()["note"]
assert c.post(f"/api/today/steps/{cur}/done", json={}).json()["note"] is None
assert len(P.load_plan(SID)["log"]) == n_log + 1
c.post(f"/api/today/steps/{cur}/undo", json={})
assert P._find(P.load_plan(SID), cur)["done_min"] == done_before, "Undo takes back exactly what Done added"

# Time settings that make no sense are refused, not saved.
day = c.get("/api/today").json()["view"]["date"]
for body in ({"day": day, "day_min": -30}, {"weekday_min": 100000}, {"weekend_min": -5},
             {"day": "nope", "day_min": 60}, {"day": "2020-01-01", "day_min": 60}):
    r = c.patch(f"/api/subjects/{SID}/plan", json=body)
    assert r.status_code == 400, (body, r.status_code, r.text)
assert c.get("/api/today").json()["view"]["budget"] > 0

# The Calendar tab's request: the plan's days from its first to the day before the exam, today among them
# exactly as the Plan tab shows it.
cal = c.get(f"/api/subjects/{SID}/plan/calendar").json()
saved = P.load_plan(SID)
assert cal["exists"] and cal["today"] == day and cal["exam_date"] == saved["exam_date"], cal
assert cal["provider"] == P.provider(saved) and cal["first"] <= day
dates = [d["date"] for d in cal["days"]]
assert dates[0] == cal["first"] and dates == sorted(set(dates)) and dates[-1] < cal["exam_date"]
assert len(dates) == (date.fromisoformat(cal["exam_date"]) - date.fromisoformat(cal["first"])).days
on_plan_tab = c.get(f"/api/subjects/{SID}/plan").json()["today"]
assert next(d for d in cal["days"] if d["date"] == day) == {**on_plan_tab, "custom": day in saved.get("overrides", {})}
assert all("short" in e for d in cal["days"] for e in d["entries"])
assert c.get("/api/subjects/nope/plan/calendar").status_code == 404

# --- History the app replays when it reopens ------------------------------------------------------------
s = TutorSession.restore(b["session_id"])
s.messages = [
    {"role": "user", "content": "[App: the learner tapped Begin for today's study.]"},
    {"role": "assistant", "content": [
        {"type": "tool_use", "id": "t1", "name": "show_on_board", "input": {"title": "Q1", "content": "**2 + 2**"}}]},
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]},
    {"role": "assistant", "content": [{"type": "text", "text": "Take a look at the board."}]},
    {"role": "user", "content": '[The learner cut you off while you were saying: "x".]\nIt is four'},
]
h = s.history()
assert [x["kind"] for x in h] == ["board", "tutor", "learner"], h
assert "<strong>2 + 2</strong>" in h[0]["html"] and h[2]["text"] == "It is four", h

# "Try again" after the reply was produced after all sends that reply again, and adds nothing to the history.
import asyncio  # noqa: E402


async def _events(gen):
    return [e async for e in gen]

full = s.messages
s.messages = full[:4]
again = asyncio.run(_events(s.turn("retry")))
assert again[0] == {"type": "text", "text": "Take a look at the board."}, again
assert [(e["type"], e["id"]) for e in again[1:]] == [("board", "t1")], again  # (the page knows it by its id)
assert len(s.messages) == 4
s.messages = full
s.save()
b3 = c.post("/api/today/begin", json={}).json()
server.sessions.pop(b["session_id"], None)  # as after a server restart
b4 = c.post("/api/today/begin", json={}).json()
assert b4["resumed"] and b4["session_id"] == b["session_id"] and len(b4["history"]) == 3, b4

# Yesterday's session gets closed (no API call when it has nothing to summarise) and today starts fresh.
T.set_day_session(SID, b["session_id"], day=P.study_date() - timedelta(days=1))
s.messages = []
s.save()
server.sessions.pop(b["session_id"], None)
# It is closed in the background, so this client keeps its event loop between requests (as the server does;
# the one above gives each request its own, which stops whatever is still running when the answer is sent).
with TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"}) as kept:
    b5 = kept.post("/api/today/begin", json={}).json()
    assert b5["session_id"] != b["session_id"] and not b5["resumed"]
    for _ in range(100):
        if TutorSession.restore(b["session_id"]).ended:
            break
        time.sleep(0.05)
assert TutorSession.restore(b["session_id"]).ended, "yesterday's session is closed"

print("Today tests passed.")
