"""Offline checks for what the Plan, Calendar and Course tabs ask the server for and send it (no API calls).

    .venv\\Scripts\\python tests\\planning_test.py
"""

import copy
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

os.environ["TUTOR_DATA_DIR"] = tempfile.mkdtemp()
os.environ["ANTHROPIC_API_KEY"] = "test-key-not-used"
os.environ["ELEVENLABS_API_KEY"] = ""
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from tutor import plan as P  # noqa: E402
from tutor import planning, server, shared, store  # noqa: E402

c = TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"})
TODAY = P.study_date()
DAY = timedelta(days=1)
EXAM = (TODAY + 90 * DAY).isoformat()


def ok(what: str) -> None:
    print(f"ok  {what}", flush=True)


class Listener:
    """A session open in a subject, which only keeps what it is told."""

    def __init__(self, subject_id: str):
        self.id = self.subject_id = subject_id
        self.ended, self.closing, self.told = False, None, []
        shared.sessions[subject_id] = self

    def tell(self, note: str) -> None:
        self.told.append(note)

    def heard(self) -> str:
        told, self.told = self.told, []
        return " | ".join(told)


def module(code: str, title: str, **more) -> dict:
    return {"code": code, "title": title, "videos": 3, "video_min": 45, "mcqs": 20, "mcq_min": 40, "tbss": 2, "tbs_min": 30, **more}


COURSE = {"provider": "Bookkeeping Basics", "version": "V1", "teacher": "Thayer Co.", "links": {"home": "https://example.com/course"},
          "units": [{"code": "U1", "title": "The books", "room": "2B",
                     "modules": [module("U1-M1", "Ledgers", colour="green"), module("U1-M2", "Payables"), module("U1-M3", "Payroll")]},
                    {"code": "U2", "title": "The year end", "modules": [module("U2-M1", "Accruals"), module("U2-M2", "Stock counts")]}],
          "exams": [{"code": "ME1", "title": "Mini Exam 1", "covers": ["U1", "U2"], "after": "U2", "minutes": 75},
                    {"code": "SE1", "title": "Simulated Exam 1", "minutes": 240}]}


def subject(name: str, course: dict | None = COURSE) -> str:
    sid = store.create_subject(name)["id"]
    if course:
        store._write(P.course_path(sid), course)
    return sid


def call(method: str, path: str, body: dict | None = None, status: int = 200):
    r = c.request(method, f"/api/subjects/{sid}{path}", json=body)
    assert r.status_code == status, (method, path, body, r.status_code, r.text[:400])
    return r.json()


def get(path: str = "/plan", status: int = 200):
    return call("GET", path, None, status)


def post(path: str, body: dict | None = None, status: int = 200):
    return call("POST", path, body, status)


def item(plan: dict, task: str) -> dict:
    """An item as today's list shows it."""
    return next(e for e in plan["today"]["entries"] if e["task"] == task)


def task(tid: str) -> dict:
    return P._find(P.load_plan(sid), tid)


# --- Building, and the plan that was there -----------------------------------------------------------------------------------
sid = subject("Bookkeeping")
tutor = Listener(sid)
assert get() == {"exists": False, "has_course": True}
assert "No study plan has been built yet" in post("/plan/tasks/U1-M1-videos/undo", status=400)["detail"]
assert call("PATCH", "/plan", {"weekday_min": 60}, 404)["detail"] == "No plan yet"
for wrong, words in (({"weekday_min": -50}, "between 0 and 12 hours"), ({"weekend_min": 100_000}, "between 0 and 12 hours"),
                     ({"today_min": -500}, "between 0 and 16 hours"), ({"exam_date": "9999-01-01"}, "at most 5 years ahead"),
                     ({"exam_date": TODAY.isoformat()}, "must be in the future"), ({"exam_date": "June"}, "isn't a date")):
    assert words in post("/plan", {"exam_date": EXAM, **wrong}, 400)["detail"], wrong
assert not P.plan_path(sid).exists() and tutor.heard() == ""
pl = post("/plan", {"exam_date": EXAM, "weekday_min": 90, "weekend_min": 90})
assert pl["exists"] and pl["status"] == "on_track" and pl["units"] and pl["timer"] is None and pl["map_changes"] is None
assert "built a new study plan" in tutor.heard()
first = pl["today"]["entries"][0]
assert first["task"] == "U1-M1-videos" and first["link"] == {"url": "https://example.com/course", "label": "Open U1 in Bookkeeping Basics"}
assert first["how"].startswith("In U1, expand M1 Ledgers and open Concept Videos.") and first["state"] == "todo"
assert "units" not in get()
groups = get("/plan?full=true")["units"]
assert [(g["code"], g["title"]) for g in groups] == [("U1", "The books"), ("U2", "The year end"), (None, "")]
assert [(r["code"], r["title"]) for r in groups[0]["rows"]] == [("U1-M1", "Ledgers"), ("U1-M2", "Payables"), ("U1-M3", "Payroll"), (None, "")]
assert [i["step"] for i in groups[0]["rows"][0]["items"]] == ["videos", "teach-back", "MCQs", "TBSs", "misses", "recall quiz"]
assert [r["title"] for r in groups[2]["rows"]] == ["Mini Exam 1 (U1–U2)", "Simulated Exam 1", "Light review and exam logistics"]
i = groups[0]["rows"][0]["items"][0]
assert (i["task"], i["state"], i["on"], i["minutes"]) == ("U1-M1-videos", "todo", TODAY.isoformat(), 40) and groups[0]["total_min"] > 400, i
day = next(d for d in get("/plan/calendar")["days"] if d["date"] == TODAY.isoformat())
assert day["entries"] == get()["today"]["entries"], "the calendar and the plan show the same day"

post("/plan/tasks/U1-M1-videos/done", {})
assert "you can put it back" in post("/plan", {"exam_date": EXAM}, 409)["detail"] and get("/plan/versions") == []
assert post("/plan", {"exam_date": EXAM, "weekday_min": 60, "weekend_min": 60, "replace": True})["progress"]["pct"] == 0
kept, = get("/plan/versions")
assert kept["done"] == 1 and kept["before"] == "building the plan again" and kept["exam_date"] == EXAM, kept
tutor.heard()
pl = post("/plan/restore", {"id": kept["id"]})
assert pl["units"][0]["rows"][0]["items"][0]["state"] == "done" and pl["units"][0]["done_min"] == 40
assert pl["weekday_min"] == 90 and item(pl, "U1-M1-videos")["state"] == "done" and "earlier study plan" in tutor.heard()
assert len(get("/plan/versions")) == 2
assert "isn't kept" in post("/plan/restore", {"id": "../../plan"}, 404)["detail"]
ok("a plan is built within the ranges, replaced only when asked to, and can be put back")

# One item, opened by itself: on whatever day it is, whether it is done, left out or has no room.
one = get("/plan/tasks/U1-M2-mcq")
assert one["state"] == "todo" and one["scored"] and one["out_of"] == 20 and one["days"] and one["days"][0]["date"] > TODAY.isoformat()
assert one["link"]["label"] == "Open U1 in Bookkeeping Basics" and one["how"].startswith("In U1, expand M2 Payables and open MCQs. All 20")
assert (one["on"], one["left_out"], one["why"]) == (None, False, None) and get("/plan/tasks/ME1")["out_of"] == 100
done = get("/plan/tasks/U1-M1-videos")
assert (done["state"], done["on"], done["days"], done["minutes"]) == ("done", TODAY.isoformat(), [], 40), done
assert "No such plan item" in get("/plan/tasks/U9-M9-mcq", 404)["detail"]
ok("one item can be asked for, whatever day it is on")

# --- Ticking off --------------------------------------------------------------------------------------------------------------------
# A second tap, or a page that shows how things stood before: nothing is counted twice.
again = post("/plan/tasks/U1-M1-videos/done", {"seen": 0})
assert again["today"]["minutes_done"] == pl["today"]["minutes_done"] and tutor.heard() == ""
out = post("/plan/tasks/U1-M1-mcq/done", {"count": 5, "correct": 4, "total": 5, "missed": ["Q3"], "note": "The fifth was long.", "seen": 0})
mcq = task("U1-M1-mcq")
assert (mcq["done"], mcq["done_min"], mcq["result"]) == (False, 10, {"correct": 4, "total": 5}) and mcq["scores"][0]["missed"] == ["Q3"]
heard = tutor.heard()
assert "a part of U1-M1 Ledgers MCQs, first attempt is ticked off" in heard and "4 out of 5" in heard and heard.count("|") == 0, heard
assert "10m of it are done now" in post("/plan/tasks/U1-M1-mcq/done", {"count": 5, "seen": 0}, 409)["detail"]
assert task("U1-M1-mcq")["done_min"] == 10
out = post("/plan/tasks/U1-M1-mcq/done", {"correct": 5, "total": 15, "seen": 10})
assert task("U1-M1-mcq")["done"] and task("U1-M1-mcq")["result"] == {"correct": 9, "total": 20}
assert out["added"] == ["Rework U1-M1 (first attempt 45%)"] and out["again"] is None
out = post("/plan/tasks/U1-M1-mcq/score", {"correct": 14, "total": 20})
assert out["removed"] and not out["added"] and "is now 14 out of 20" in tutor.heard()
for wrong, words in (({"correct": 6, "total": 5}, "between 0 and"), ({"total": 5}, "between 0 and"), ({"total": -1, "correct": 0}, "between 0 and")):
    assert words in post("/plan/tasks/U1-M1-tbs/done", wrong, 400)["detail"], wrong
for wrong in ({"minutes": 0}, {"minutes": 5000}, {"outcome": "forgotten"}, {"spent": -5}):
    post("/plan/tasks/U1-M1-tbs/done", wrong, 422)
assert "No such plan item" in post("/plan/tasks/U9-M9-tbs/done", {}, status=404)["detail"] and tutor.heard() == ""
# What the page before this one sends: minutes alone are a part, nothing is all of it, and part false always is.
post("/plan/tasks/U1-M1-tbs/done", {"minutes": 10})
assert task("U1-M1-tbs")["done_min"] == 10 and not task("U1-M1-tbs")["done"]
post("/plan/tasks/U1-M1-tbs/done", {"part": False, "correct": 1, "total": 1})
assert task("U1-M1-tbs")["done"]
ok("a tick can be a part, a count, a score or all of it, and is never counted twice")

# Talked through, left out, and taken back.
tutor.heard()
out = post("/plan/tasks/U1-M1-teachback/done", {"outcome": "covered", "note": "Debits were shaky."})
assert out["again"] == (TODAY + 2 * DAY).isoformat() and [t["task"] for t in out["covered"]] == ["U1-M1-teachback"]
assert item(out, "U1-M1-teachback")["state"] == "covered" and not task("U1-M1-teachback")["done"]
assert "covered" in tutor.heard()
out = post("/plan/tasks/U1-M1-teachback/undo")
assert out["covered"] == [] and task("U1-M1-teachback")["note"] == "" and "took back" in tutor.heard()
out = post("/plan/tasks/ME1/skip")
assert out["along"] == ["Review Mini Exam 1"] and [t["task"] for t in out["left_out"]] == ["ME1", "ME1-review"]
assert "Mini Exam 1 (U1–U2) is left out of the plan, and with it Review Mini Exam 1" in tutor.heard()
assert "nothing to leave out" in post("/plan/tasks/U1-M1-videos/skip", status=400)["detail"]
assert post("/plan/tasks/ME1/unskip")["along"] == ["Review Mini Exam 1"] and get()["left_out"] == []
assert "put back on the plan: Mini Exam 1 (U1–U2), Review Mini Exam 1" in tutor.heard()
post("/plan/tasks/ME1/done", {"outcome": "skipped"})
assert post("/plan/tasks/ME1/undo")["left_out"] == [], "Undo puts it back too"
assert item(post("/plan/tasks/U1-M1-tbs/undo"), "U1-M1-tbs") and task("U1-M1-tbs")["done_min"] == 10
P.complete(sid, "U1-M2-videos", TODAY - DAY)
assert "not today" in post("/plan/tasks/U1-M2-videos/undo", status=409)["detail"] and task("U1-M2-videos")["done"]
post("/plan/tasks/U1-M2-videos/undo", {"any_day": True})
assert not task("U1-M2-videos")["done"]
ok("an item can be covered or left out, and what was said about it taken back")

# --- The timer, and what things really take -----------------------------------------------------------------------------------------------


def earlier(minutes: int) -> None:
    """As if the timer had been started that much earlier."""
    pl = P.load_plan(sid)
    pl["active"]["since"] = (datetime.fromisoformat(pl["active"]["since"]) - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    P.save_plan(sid, pl)


t = post("/plan/timer", {"task": "U1-M2-videos"})["timer"]
assert t["task"] == "U1-M2-videos" and t["running"] and t["elapsed_s"] < 5 and get()["timer"]["title"] == "Watch U1-M2 Payables videos"
earlier(20)
assert 1200 <= post("/plan/timer", {"task": "U1-M2-videos", "on": False})["timer"]["elapsed_s"] < 1210
assert not get()["timer"]["running"]
post("/plan/timer", {"task": "U1-M2-videos"})
earlier(10)
out = post("/plan/tasks/U1-M2-videos/done", {})
assert out["timer"] is None and out["timer_forgotten"] is None and P.load_plan(sid)["log"][-1]["minutes"] == 30, "20 + 10"
post("/plan/tasks/U1-M2-videos/undo")
post("/plan/timer", {"task": "U1-M2-videos"})
earlier(4)
out = post("/plan/tasks/U1-M2-videos/done", {})
assert out["timer_forgotten"] == 4 and P.load_plan(sid)["log"][-1]["minutes"] == 40, "they had only had a look"
post("/plan/timer", {"task": "U1-M2-mcq"})
earlier(400)
out = post("/plan/tasks/U1-M2-mcq/done", {"correct": 18, "total": 20})
assert 400 <= out["timer_forgotten"] <= 401 and P.load_plan(sid)["log"][-1]["minutes"] == 40, "nobody took seven hours over it"
post("/plan/tasks/U1-M2-mcq/done", {"spent": 55})
assert P.load_plan(sid)["log"][-1]["minutes"] == 55, "they can still say how long it was"
post("/plan/timer", {"task": "U1-M2-tbs"})
assert post("/plan/timer", {"task": None})["timer"] is None
assert "nothing to time" in post("/plan/timer", {"task": "U1-M2-mcq"}, 400)["detail"] and post("/plan/timer", {"task": "x"}, 404)

assert "nothing to go by yet" in post("/plan/times", {"kind": "videos"}, 400)["detail"] and get()["time_hints"] == []
many = {**COURSE, "units": [{"code": "U1", "title": "The books", "modules": [module(f"U1-M{n}", f"Topic {'abcdefgh'[n]}") for n in range(1, 8)]}],
        "exams": []}
sid = subject("Timed", many)
post("/plan", {"exam_date": EXAM, "weekday_min": 400, "weekend_min": 400})
for n in range(1, 6):
    pl = post(f"/plan/tasks/U1-M{n}-videos/done", {"spent": 60})
hint, = pl["time_hints"]
assert (hint["kind"], hint["what"], hint["ratio"], hint["timed"], hint["open"], hint["minutes"]) == ("videos", "Concept videos", 1.5, 5, 2, 40)
assert task("U1-M6-videos")["minutes"] == 40 and post("/plan/times", {"kind": "videos"})["time_hints"] == []
assert task("U1-M6-videos")["minutes"] == 60 and task("U1-M1-videos")["minutes"] == 40
post("/plan/times", {"kind": "videos", "back": True})
assert task("U1-M6-videos")["minutes"] == 40
ok("a timer that was started says how long an item took, and five of a kind say how long the rest will")

# --- Dates and times ----------------------------------------------------------------------------------------------------------------------------
sid = next(s["id"] for s in store.list_subjects() if s["name"] == "Bookkeeping")
tutor.heard()
soon, later = (TODAY + 3 * DAY).isoformat(), (TODAY + 5 * DAY).isoformat()
pl = call("PATCH", "/plan", {"day": soon, "day_min": 0})
assert next(d for d in pl["upcoming"] if d["date"] == soon)["entries"] == [] and "changed the plan's dates or study time. Pace:" in tutor.heard()
pl = call("PATCH", "/plan", {"day": soon, "day_to": later, "day_min": 200})
assert [d["budget"] for d in pl["upcoming"]][2:5] == [200] * 3
assert [d["budget"] for d in call("PATCH", "/plan", {"day": soon, "day_to": later})["upcoming"]][2:5] == [90] * 3
for wrong, words in (({"weekday_min": 721}, "between 0 and 12 hours"), ({"day": EXAM, "day_min": 10}, "isn't between today and the exam"),
                     ({"day": later, "day_to": soon, "day_min": 10}, "comes before the first"), ({"exam_date": "2020-01-01"}, "in the future")):
    assert words in call("PATCH", "/plan", wrong, 400)["detail"], wrong
ok("the plan's dates and times can be changed, within the ranges")

# The order of a module's steps: the tutor is told of the choice, and a plan that starts over keeps it.
tutor.heard()


def steps(plan: dict) -> list[str]:
    return [i["step"] for i in plan["units"][1]["rows"][0]["items"]]


assert get()["questions_first"] is False
pl = call("PATCH", "/plan", {"questions_first": True})
assert pl["questions_first"] and steps(pl) == ["videos", "MCQs", "TBSs", "teach-back", "misses", "recall quiz"], steps(pl)
heard = tutor.heard()
assert "The learner changed the plan's settings. Their choice: each module's questions first, then its teach-back" in heard, heard
assert "Pace: " in heard and call("PATCH", "/plan", {"weekday_min": 95})["questions_first"], "another change leaves it alone"
assert steps(call("PATCH", "/plan", {"questions_first": False, "weekday_min": 90}))[1] == "teach-back"
assert "Their choice: each module's teach-back first, then its questions." in tutor.heard()
book_only = sid
sid = subject("Without questions", {"units": [{"code": "U1", "title": "The books", "modules": [
    {"code": "U1-M1", "title": "Ledgers", "video_min": 45}]}]})
assert post("/plan", {"exam_date": EXAM, "questions_first": True})["questions_first"] is None, "there is nothing to choose"
assert P.order_text(P.load_plan(sid)) == ""
sid = subject("Questions first")
assert steps(post("/plan", {"exam_date": EXAM, "questions_first": True}))[1:4] == ["MCQs", "TBSs", "teach-back"]
here = Listener(sid)
assert steps(post("/plan", {"exam_date": EXAM, "replace": True}))[1] == "teach-back"
here.heard()
assert post("/plan/restore", {"id": get("/plan/versions")[0]["id"]})["questions_first"]
assert "earlier study plan back. Their choice: each module's questions first" in here.told[0], "it may have the other order"
sid = book_only
ok("whether a module's questions come before its teach-back can be chosen, and the tutor hears of it")

# --- The course map as data --------------------------------------------------------------------------------------------------------------------------
m = get("/course")
assert m["exists"] and m["course"] == COURSE and m["problems"] == [] and m["version"] and m["map_changes"] is None and m["has_plan"]
edited = copy.deepcopy(COURSE)
edited["units"][1]["modules"][0]["video_mins"] = edited["units"][1]["modules"][0].pop("video_min")
edited["units"][1]["modules"].append({"title": "Closing the year", "mcqs": "30", "video_min": 25})
checked = call("PUT", "/course?check=1", {"course": edited})
assert not checked["saved"] and checked["course"]["units"][1]["modules"][2]["code"] == "U2-M3" and get("/course")["version"] == m["version"]
assert '"code": "U2-M3"' in checked["text"] and '"teacher": "Thayer Co."' in checked["text"], "the map as text, for those who want that"
assert checked["work_min"] < m["work_min"] + 200 and m["work_min"] == sum(
    t["minutes"] for t in P.build_tasks(COURSE, P.VIDEO_SPEED) if not t.get("flex"))

p, = checked["problems"]
assert (p["path"], p["suggestion"], p["fix"]) == (["units", 1, "modules", 0, "video_mins"], 'Did you mean "video_min"?', {"rename": "video_min"}), p
edited["units"][1]["modules"][0]["video_min"] = edited["units"][1]["modules"][0].pop("video_mins")
tutor.heard()
saved = call("PUT", "/course", {"course": edited, "version": m["version"]})
assert saved["saved"] and saved["version"] == get("/course")["version"] != m["version"] and saved["errors"] == []
assert saved["course"]["units"][1]["modules"][2] == {"code": "U2-M3", "title": "Closing the year", "mcqs": 30, "video_min": 25}
assert saved["course"]["teacher"] == "Thayer Co." and saved["course"]["units"][0]["modules"][0]["colour"] == "green"
assert "changed the course map" in tutor.heard()
assert "changed somewhere else" in call("PUT", "/course", {"course": COURSE, "version": m["version"]}, 409)["detail"]
assert get("/course")["version"] == saved["version"]
bad = copy.deepcopy(edited)
bad["units"][0]["modules"][1]["mcqs"] = "lots"
got = call("PUT", "/course", {"course": bad, "version": saved["version"]})
assert not got["saved"] and got["errors"] == ['module U1-M2: "mcqs" must be a number, 0 or more'] and get("/course")["version"] == saved["version"]
assert got["work_min"] is None and got["course"]["units"][0]["modules"][1]["mcqs"] == "lots", "what was typed is still there to put right"
assert call("PUT", "/course", {"text": '{"units": ['})["problems"][0]["line"] == 1
assert "no course map in the request" in call("PUT", "/course", {}, 400)["detail"]
got = post("/course/table", {"text": "Unit\tModule\tVideo time\tMCQs\tRoom\nU1\tU1-M1 Ledgers\t45\t20\t2B\n"})
assert got["course"]["units"][0]["modules"] == [{"code": "U1-M1", "title": "Ledgers", "video_min": 45, "mcqs": 20}] and got["rows"] == 1
assert any("Room" in p["message"] for p in got["not_understood"]) and got["fields"]["video_min"] == "video time" and got["errors"] == []
got = post("/course/table", {"text": "Ledgers\t20\nPayables\t30\n", "kind": "book", "columns": ["title", "pages"]})
assert got["course"]["kind"] == "book" and [x["pages"] for x in got["course"]["units"][0]["modules"]] == [20, 30]
post("/course/table", {"text": "a\tb", "columns": ["title", "colour"]}, 400)
assert get("/course")["version"] == saved["version"], "a pasted table is only shown"
ok("the course map is read and saved as data, says where it is wrong, and isn't overwritten by an older copy")

# --- The plan follows the map ----------------------------------------------------------------------------------------------------------------------------
assert get()["map_changes"] == saved["map_changes"] == {
    "added": 5, "removed": 0, "retimed": 0, "renamed": 0, "moved": 0, "done_but_gone": 0, "questions": 0}, get()["map_changes"]
assert saved["names_taken"] is False
look = post("/plan/from-map", {})
assert not look["applied"] and "plan" not in look and len(look["added"]) == 5 and look["version"] == saved["version"]
assert look["before"]["status"] == "on_track" and look["questions"] == [] and get()["map_changes"], "only looked at"
edited["units"][0]["modules"][0] = module("U1-M1", "Bank reconciliations")  # something else under the old code
edited["units"][0]["modules"].append(module("U1-M4", "Ledgers and journals"))  # and Ledgers under a new one
call("PUT", "/course", {"course": edited})
assert "has changed since you looked" in post("/plan/from-map", {"apply": True, "version": look["version"]}, 409)["detail"]
look = post("/plan/from-map", {})
q, = look["questions"]
assert (q["old"], q["old_title"], q["new"], q["new_title"], q["what"]) == ("U1-M1", "Ledgers", "U1-M4", "Ledgers and journals", "module"), q
assert "Say first which" in post("/plan/from-map", {"apply": True, "version": look["version"]}, 409)["detail"]
assert "no module U7-M7" in post("/plan/from-map", {"renamed": {"U1-M1": "U7-M7"}}, 400)["detail"]
tutor.heard()
done = post("/plan/from-map", {"apply": True, "version": look["version"], "renamed": {"U1-M1": "U1-M4"}})
assert done["applied"] and done["renamed"] == [{"old": "U1-M1", "new": "U1-M4", "title": "Ledgers and journals"}] and done["plan"]["map_changes"] is None
assert task("U1-M4-videos")["done"] and not task("U1-M1-videos")["done"] and task("U1-M4-mcq")["result"] == {"correct": 14, "total": 20}
assert "follows the changed course map" in tutor.heard()
assert get("/plan/versions")[0]["before"] == "taking over the changed course map" and get()["map_changes"] is None
copies = len(get("/plan/versions"))
edited["units"][0]["modules"][1]["title"] = "Payables and purchases"
saved = call("PUT", "/course", {"course": edited})
assert saved["names_taken"] and saved["map_changes"] is None and len(get("/plan/versions")) == copies
assert task("U1-M2-videos")["title"] == "Watch U1-M2 Payables and purchases videos"
assert "The study plan has taken that over." in tutor.heard()
assert not call("PUT", "/course", {"course": edited})["names_taken"] and "course map" not in tutor.heard(), "nothing has changed"
edited["units"][0]["modules"][1]["title"] = "Payables"
assert call("PUT", "/course", {"course": edited})["names_taken"]
ok("the plan follows a changed map when asked to, and at once where only a name has changed; it keeps what was done")

# --- One damaged file doesn't get in the way of the others ------------------------------------------------------------------------------------------------------
good = P.course_path(sid).read_bytes()
P.course_path(sid).write_text('{"units": [', encoding="utf-8")
out = post("/plan/tasks/U1-M1-videos/done", {})
assert task("U1-M1-videos")["done"] and out["exists"] and out["map_changes"] is None and item(out, "U1-M1-videos")["state"] == "done"
assert get("/course")["course"] is None and get("/course")["errors"] and get("/plan/calendar")["exists"]
assert "can't be used" in post("/plan", {"exam_date": EXAM, "replace": True}, 400)["detail"]
P.course_path(sid).write_bytes(good.replace(b"Payables", b"Cr\xe9ditors"))  # saved by an older Windows editor
assert get("/course")["course"]["units"][0]["modules"][1]["title"] == "Créditors"
P.course_path(sid).write_bytes(good)
plan_file = P.plan_path(sid).read_bytes()
for damaged in ("[1]", "[]", "{"):
    P.plan_path(sid).write_text(damaged, encoding="utf-8")
    m = get("/course")
    assert m["has_plan"] and m["map_changes"] is None
    assert call("PUT", "/course", {"course": m["course"], "version": m["version"]})["saved"]
    r = c.get(f"/api/subjects/{sid}/plan")
    assert r.status_code == 500 and "plan.json" in r.json()["detail"], (damaged, r.text)
P.plan_path(sid).write_bytes(plan_file)
assert get()["exists"]
ok("a damaged course map or plan leaves the other one usable")

# --- An item that takes days: today's part of it, and all of it ---------------------------------------------------------------------------
sid = subject("Long videos", {"units": [{"code": "U1", "title": "The books", "modules": [module("U1-M1", "Ledgers", video_min=300)]}]})
post("/plan", {"exam_date": EXAM, "weekday_min": 60, "weekend_min": 60})
out = post("/plan/tasks/U1-M1-videos/done", {"part": True, "seen": 0})
e = item(out, "U1-M1-videos")
assert (e["state"], e["done_min"], out["again"]) == ("part", 60, (TODAY + DAY).isoformat()), e
assert "no time to put right" in post("/plan/tasks/U1-M1-mcq/time", {"spent": 20}, 400)["detail"]
out = post("/plan/tasks/U1-M1-videos/time", {"spent": 75})
e = item(out, "U1-M1-videos")
assert (e["minutes"], e["done_min"], e["state"], e["timed"]) == (75, 60, "part", True), "how long a part took, and nothing more done"
out = post("/plan/tasks/U1-M1-videos/done", {"seen": 60})
assert task("U1-M1-videos")["done"] and item(out, "U1-M1-videos")["state"] == "done" and out["again"] is None
ok("today's part of an item is a part; a tick that says nothing else is all of it")

# --- A code with a slash, a book, a book club ----------------------------------------------------------------------------------------------------------------------------
sid = subject("Slashes", {"units": [{"code": "A/B", "title": "Both", "modules": [module("A/B-1", "Ledgers")]}]})
post("/plan", {"exam_date": EXAM, "weekday_min": 90, "weekend_min": 90})
assert c.post(f"/api/subjects/{sid}/plan/tasks/A%2FB-1-videos/done", json={}).status_code == 200 and task("A/B-1-videos")["done"]
sid = subject("A book", {"kind": "book", "title": "Keeping the Books", "units": [
    {"code": "P1", "title": "The basics", "modules": [{"code": "Ch1", "title": "Ledgers", "pages": 20, "questions": 10}]}]})
assert get() == {"exists": False, "has_course": True, "book": True}
pl = post("/plan", {"exam_date": EXAM, "weekday_min": 90, "weekend_min": 90})
assert pl["book"] and pl["today"]["entries"][0]["holds"] == {"number": 20, "what": "pages"} and pl["today"]["entries"][0]["link"] is None
assert post("/plan/tasks/Ch1-read/done", {"count": 5})["today"]["entries"][0]["state"] == "part" and task("Ch1-read")["done_min"] == 15
sid = store.create_subject("Novels", style=store.DISCUSSION)["id"]
assert get() == {"exists": False, "has_course": False}
for path, body in (("/plan", {"exam_date": EXAM}), ("/course/table", {"text": "x"}), ("/course/draft", {"source": "x"}),
                   ("/plan/restore", {"id": "x"})):
    assert post(path, body, 400)["detail"].startswith("A book club has no course map or study plan."), path
assert "book club" in call("PUT", "/course", {"course": COURSE}, 400)["detail"]
sid = subject("A map to mend")
P.course_path(sid).write_text('{"units": [', encoding="utf-8")
assert get() == get("/plan/calendar") == {"exists": False, "has_course": False, "map_broken": True}, "its editor can still be opened"
sid = "nobody"
for method, path in (("GET", "/plan"), ("GET", "/course"), ("GET", "/plan/versions"), ("POST", "/plan/from-map")):
    call(method, path, {} if method == "POST" else None, 404)
ok("codes with a slash and books work, and a book club has no plan")

# --- What a draft costs, said first ------------------------------------------------------------------------------------------------------------------------
sid = subject("Drafted", None)


async def never(source):
    raise AssertionError("asking what a draft costs doesn't draft one")


real, planning.reader.draft_course = planning.reader.draft_course, never
few, many = (post("/course/draft?estimate=1", {"source": "Module 1: Ledgers, 45 minutes\n" * n})["dollars"] for n in (5, 200))
assert 0.01 < few < many < 1, (few, many)
assert "Paste the course's contents page" in post("/course/draft?estimate=1", {"source": "  "}, 400)["detail"]
post("/course/draft?estimate=1", {"material_id": "nope"}, 404)
planning.reader.draft_course = real
ok("what a draft would cost is said without asking Claude")
