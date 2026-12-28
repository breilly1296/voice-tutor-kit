"""Hammer the app's API: double taps, requests all at once, bad input, a Claude that fails, a whole day in one go.

    .venv\\Scripts\\python tests\\stress_test.py

It runs the app itself, on made-up data and with fake_claude.py standing in for Claude (see page_app.py). It ticks a day's
steps off far faster than a person would: that part only checks that every step it took was recorded.
"""

import json
import time
from concurrent.futures import ThreadPoolExecutor

import httpx2 as httpx
from page_app import DATA, URL, serving

QUICK_S = 0.5  # what the page asks for most may take, on a computer that is busy with other tests


class App:
    def __init__(self, subject: str) -> None:
        self.http = httpx.Client(base_url=URL, timeout=60, headers={"X-Requested-With": "XMLHttpRequest"})
        self.subject = subject

    def today(self) -> dict:
        return self.http.get("/api/today", params={"subject_id": self.subject}).json()

    def step(self, task: str) -> dict:
        return next(s for s in self.today()["view"]["steps"] if s["task"] == task)

    def post(self, path: str, **body):
        return self.http.post(path, json={"subject_id": self.subject, **body})

    def patch_plan(self, **body):
        return self.http.patch(f"/api/subjects/{self.subject}/plan", json=body)

    def turn(self, session: str, kind: str, text: str = "") -> list[dict]:
        """What came of a turn, event by event."""
        r = self.http.post(f"/api/sessions/{session}/turn", json={"kind": kind, "text": text})
        assert r.status_code == 200, (kind, text[:40], r.status_code, r.text[:200])
        events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
        assert events and events[-1]["type"] == "done", (kind, text[:40], events[-3:])
        return events

    def plan(self) -> dict:
        return json.loads((DATA / "subjects" / self.subject / "plan.json").read_text(encoding="utf-8"))

    def task(self, task: str) -> tuple[dict, int]:
        """An item of the plan as it is on disk, and how often it is in the log."""
        plan = self.plan()
        return next(t for t in plan["tasks"] if t["id"] == task), sum(e["task"] == task for e in plan["log"])


def at_once(n: int, what) -> list:
    with ThreadPoolExecutor(n) as pool:
        return list(pool.map(what, range(n)))


def kinds(events: list[dict]) -> list[str]:
    return [e["type"] for e in events]


def check_quick(app: App) -> None:
    for path in ("/api/today", f"/api/subjects/{app.subject}/plan?full=true", f"/api/subjects/{app.subject}"):
        app.http.get(path)
        began = time.perf_counter()
        for _ in range(10):
            assert app.http.get(path).status_code == 200, path
        took = (time.perf_counter() - began) / 10
        assert took < QUICK_S, (path, took)
    print("ok  what the page asks for most is quick")


def check_begin(app: App) -> str:
    """However often Start is tapped there is one session open, whichever way it is begun."""
    from tutor import memory

    def start(_: int):
        return app.post("/api/sessions", page="p1")

    assert all(r.status_code == 200 for r in at_once(8, start))  # (one in which nothing was said gives way to the next)
    still_open = memory.open_sessions(app.subject)
    assert len(still_open) == 1, still_open
    app.turn(still_open[0], "message", "hello")
    asked = [(r.status_code, r.json()["detail"]["open"]["session_id"]) for r in at_once(8, start)]
    assert asked == [(409, still_open[0])] * 8, asked
    app.turn(still_open[0], "end")
    assert not memory.open_sessions(app.subject)
    begun = {app.post("/api/today/begin").json()["session_id"] for _ in range(2)} | \
        set(at_once(10, lambda _: app.post("/api/today/begin").json()["session_id"]))
    assert len(begun) == 1 and app.today()["session_id"] in begun, begun
    session = begun.pop()
    assert "board" in kinds(app.turn(session, "start"))
    print("ok  ten taps on Start leave one session open")
    return session


def check_done(app: App) -> None:
    """Tapped again and again, a step is ticked off once; and undone and done in turn, it counts once in the end."""
    current = app.today()["view"]["current"]
    path, seen = f"/api/today/steps/{current}", app.step(current)["done_min"]
    before, _ = app.task(current)
    codes = sorted(r.status_code for r in at_once(8, lambda _: app.post(f"{path}/done", seen=seen)))
    after, logged = app.task(current)
    assert codes == [200] + [409] * 7 and logged == 1, (codes, logged)
    assert before["done_min"] < after["done_min"] <= after["minutes"], after
    for _ in range(10):
        assert app.post(f"{path}/undo").status_code == 200
        assert app.post(f"{path}/done", seen=seen).status_code == 200
    again, logged = app.task(current)
    assert logged == 1 and (again["done"], again["done_min"]) == (after["done"], after["done_min"]), (logged, again)
    app.post(f"{path}/undo")
    app.post(f"{path}/undo")
    undone, logged = app.task(current)
    assert not logged and not undone["done"] and undone["done_min"] == seen and app.today()["view"]["current"] == current, undone
    print("ok  eight taps on Done count once, and so does going back and forth")


def check_bad_input(app: App, session: str) -> None:
    day = app.today()["view"]["date"]
    for path, body, answer in (
        ("/api/today/steps/NOPE/done", {}, {404}), ("/api/today/steps/NOPE/open", {}, {404}),
        ("/api/today/begin", {"subject_id": "nope"}, {404}), ("/api/sessions", {"subject_id": "nope"}, {404}),
        ("/api/sessions/nope-123/turn", {"kind": "message", "text": "hi"}, {404}),
        (f"/api/sessions/{session}/turn", {"kind": "hack", "text": "x"}, {400, 422}),
        ("/api/sessions/..%2F..%2Fx/turn", {"kind": "message", "text": "x"}, {400, 404}),
        ("/api/voice/speak", {"text": "", "voice": "v"}, {400, 422}),
        ("/api/voice/speak", {"text": "hi", "voice": "not-a-voice"}, {400}),  # (there is no key: the page goes on without sound)
    ):
        r = app.post(path, **body)
        assert r.status_code in answer and r.json()["detail"], (path, body, r.status_code, r.text[:200])
    for body in ({"day": day, "day_min": -30}, {"exam_date": "not-a-date"}, {"exam_date": "2020-01-01"}, {"weekday_min": 100000},
                 {"day": "nope", "day_min": 60}, {"day": "2020-01-01", "day_min": 60}, {"weekend_min": -5}):
        before, r = app.plan(), app.patch_plan(**body)
        assert 400 <= r.status_code < 500 and app.plan() == before, (body, r.status_code, r.text[:200])
    print("ok  what makes no sense is refused, with a reason, and changes nothing")


def check_turns(app: App, session: str) -> None:
    app.turn(session, "message", "")
    assert "text" in kinds(app.turn(session, "message", "x" * 20000))
    at_once(5, lambda i: app.turn(session, "message", f"parallel message {i}"))
    saved = DATA / "subjects" / app.subject / "sessions" / f"{session}.state.json"
    said = [m for m in json.loads(saved.read_text(encoding="utf-8"))["messages"] if m["role"] != "system"]
    roles = [m["role"] for m in said]
    assert roles[0] == "user" and "assistant assistant" not in " ".join(roles), roles
    assert all(f"parallel message {i}" in json.dumps(said) for i in range(5))
    for words in ("please error now", "overload please"):  # Claude answers 500 five times over; then 529
        failed = next(e for e in app.turn(session, "message", words) if e["type"] == "error")
        assert failed["message"] and failed["retry"], failed
    assert "text" in kinds(app.turn(session, "message", "refuse this"))
    assert "text" in kinds(app.turn(session, "message", "hello again"))
    print("ok  nothing and very much, five messages at once, and a Claude that fails: the session goes on")


def check_whole_day(app: App, session: str) -> None:
    view = app.today()["view"]
    assert app.patch_plan(day=view["date"], day_min=600).status_code == 200  # (enough for a set of questions to be on it)
    taken = []
    while (current := app.today()["view"]["current"]) and len(taken) < 30:
        step = app.step(current)
        taken.append(current)
        if step["where"] == "course":
            app.post(f"/api/today/steps/{current}/open")
            note = app.post(f"/api/today/steps/{current}/done", seen=step["done_min"]).json()["note"]
            app.turn(session, "app", note)
            if step["scored"]:
                app.turn(session, "message", "I got 8 out of 13")
        else:
            app.turn(session, "message", "ok I'm done with this one")
    states = {s["task"]: s["state"] for s in app.today()["view"]["steps"]}
    assert len(taken) > 3 and len(set(taken)) == len(taken) and all(states[t] == "done" for t in taken), (taken, states)
    assert "current" not in states.values(), states
    scores = [t["result"] for t in app.plan()["tasks"] if t.get("result")]
    assert scores and all((s["correct"], s["total"]) == (8, 13) for s in scores), scores
    # More time brings more work; a day off leaves nothing to do, and what was done stays done.
    assert app.patch_plan(day=view["date"], day_min=700).status_code == 200 and app.today()["view"]["current"]
    assert app.patch_plan(day=view["date"], day_min=0).status_code == 200
    off = app.today()["view"]
    assert not off["current"] and {s["task"] for s in off["steps"] if s["state"] == "done"} >= set(taken), off["steps"]
    print(f"ok  a whole day in one go: {len(taken)} steps, each recorded, {len(scores)} with a score")


if __name__ == "__main__":
    with serving() as subject:
        app = App(subject)
        # A weekend day has more time than others, enough for all of the first step. Here a day holds only a part of it.
        assert app.patch_plan(weekend_min=120).status_code == 200
        check_quick(app)
        session = check_begin(app)
        check_done(app)
        check_bad_input(app, session)
        check_turns(app, session)
        check_whole_day(app, session)
    print("All good under stress.")
