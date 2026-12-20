r"""Hammer the tutor app's API: double taps, simultaneous requests, bad input, API failures, a whole day.

Runs against a test server on throwaway data (a made-up course, never your own), with tests/fake_claude.py
standing in for Claude (no API cost). From the project folder:

    .venv\Scripts\python tests\make_test_data.py <new empty folder>
    (start the two programs it then names, each in its own terminal)
    .venv\Scripts\python tests\stress_api.py http://127.0.0.1:8766 <that folder>

Prints PASS/FAIL lines, and exits with an error if any check failed. The whole-day run ticks steps off far
faster than a person would, so the day never fills up and the plan keeps offering weak-area sessions: that
part only checks that every step it took was recorded.
"""

import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import httpx2 as httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8766"
DATA = sys.argv[2] if len(sys.argv) > 2 else None
c = httpx.Client(base_url=BASE, timeout=60, headers={"X-Requested-With": "XMLHttpRequest"})
fails = []


def check(name, ok, detail=""):
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        fails.append(name)


def today():
    return c.get("/api/today").json()


SUBJECT = today()["subject_id"]


def plan_file():
    with open(f"{DATA}/subjects/{SUBJECT}/plan.json", encoding="utf-8") as f:
        return json.load(f)


def turn(sid, kind, text=""):
    r = c.post(f"/api/sessions/{sid}/turn", json={"kind": kind, "text": text})
    events = []
    for line in r.text.split("\n\n"):
        if line.startswith("data: "):
            events.append(json.loads(line[6:]))
    return r.status_code, events


# --- Timing -----------------------------------------------------------------------------------------------
t0 = time.time()
for _ in range(20):
    c.get("/api/today")
per = (time.time() - t0) / 20
check(f"/api/today is quick ({per * 1000:.0f} ms each)", per < 0.5, f"{per:.2f}s")
t0 = time.time()
r = c.get(f"/api/subjects/{SUBJECT}/plan?full=true")
check(f"whole plan loads ({(time.time() - t0) * 1000:.0f} ms)", r.status_code == 200 and r.json().get("weeks"))

# --- Begin: ten taps at once must give one session --------------------------------------------------------
with ThreadPoolExecutor(10) as ex:
    ids = list(ex.map(lambda _: c.post("/api/today/begin", json={}).json()["session_id"], range(10)))
check("10 simultaneous Begins -> one session", len(set(ids)) == 1, f"{len(set(ids))} sessions: {set(ids)}")
sid = today()["session_id"]
check("today's session is the one handed out", sid in ids, f"{sid} vs {set(ids)}")

code, ev = turn(sid, "start")
check("start turn streams", code == 200 and any(e["type"] == "board" for e in ev), str(ev)[:200])

# --- Done: a double tap must tick off once ----------------------------------------------------------------
v = today()["view"]
cur = v["current"]
done_before = next(t for t in plan_file()["tasks"] if t["id"] == cur)["done_min"]
with ThreadPoolExecutor(8) as ex:
    res = list(ex.map(lambda _: c.post(f"/api/today/steps/{cur}/done", json={}), range(8)))
codes = sorted({r.status_code for r in res})
after = plan_file()
entries = [e for e in after["log"] if e["task"] == cur]
check("8 simultaneous Done taps -> no errors", codes == [200], str(codes))
check("8 simultaneous Done taps -> one log entry", len(entries) == 1, f"{len(entries)} entries")
task = next(t for t in after["tasks"] if t["id"] == cur)
check("...and progress counted once", task["done_min"] <= task["minutes"], f"{task['done_min']} of {task['minutes']}")

# Undo/Done rapid alternation stays consistent.
for i in range(10):
    c.post(f"/api/today/steps/{cur}/undo", json={})
    c.post(f"/api/today/steps/{cur}/done", json={})
p = plan_file()
t = next(t for t in p["tasks"] if t["id"] == cur)
n = len([e for e in p["log"] if e["task"] == cur])
# (Today's step may be one part of a longer item: then Done records the part without finishing the item.)
check("10x undo/done -> one entry, counted", n == 1 and (t["done"] or t["done_min"] > done_before),
      f"entries {n}, done {t['done']}, {t['done_min']} min")
c.post(f"/api/today/steps/{cur}/undo", json={})
c.post(f"/api/today/steps/{cur}/undo", json={})
p = plan_file()
t = next(t for t in p["tasks"] if t["id"] == cur)
check("double undo -> back to not done, progress as before", not t["done"] and t["done_min"] == done_before,
      f"{t['done_min']} vs {done_before}")
check("undone step is current again", today()["view"]["current"] == cur)

# --- Bad input ----------------------------------------------------------------------------------------------
check("unknown step -> 404", c.post("/api/today/steps/NOPE/done", json={}).status_code == 404)
check("unknown step open -> 404", c.post("/api/today/steps/NOPE/open", json={}).status_code == 404)
check("unknown subject -> 404", c.post("/api/today/begin", json={"subject_id": "nope"}).status_code == 404)
check("unknown session turn -> 404", c.post("/api/sessions/nope-123/turn", json={"kind": "message", "text": "hi"}).status_code == 404)
check("bad turn kind -> 400", c.post(f"/api/sessions/{sid}/turn", json={"kind": "hack", "text": "x"}).status_code == 400)
check("path-traversal session id -> 404", c.post("/api/sessions/..%2F..%2Fx/turn", json={"kind": "message", "text": "x"}).status_code in (404, 400))
for body, name in [({"day": v["date"], "day_min": -30}, "negative minutes"), ({"exam_date": "not-a-date"}, "garbage exam date"),
                   ({"exam_date": "2020-01-01"}, "exam date in the past"), ({"weekday_min": 100000}, "absurd minutes"),
                   ({"day": "nope", "day_min": 60}, "garbage day"), ({"day": "2020-01-01", "day_min": 60}, "day in the past"),
                   ({"weekend_min": -5}, "negative weekend")]:
    r = c.patch(f"/api/subjects/{SUBJECT}/plan", json=body)
    check(f"plan PATCH {name} -> 4xx, not 500", 400 <= r.status_code < 500, f"{r.status_code} {r.text[:120]}")
check("plan still loads after bad PATCHes", c.get("/api/today").status_code == 200)

code, ev = turn(sid, "message", "")
check("empty message -> no crash", code == 200, str(code))
code, ev = turn(sid, "message", "x" * 20000)
check("20,000-character message -> answered", code == 200 and any(e["type"] == "text" for e in ev), str(ev)[:150])

# --- Concurrent turns on one session are serialised, and history stays valid -------------------------------
with ThreadPoolExecutor(5) as ex:
    out = list(ex.map(lambda i: turn(sid, "message", f"parallel message {i}"), range(5)))
check("5 simultaneous turns -> all 200", all(o[0] == 200 for o in out), str([o[0] for o in out]))
state = None
import glob, os  # noqa: E401
f = glob.glob(f"{DATA}/subjects/{SUBJECT}/sessions/{sid}.state.json")
if f:
    state = json.load(open(f[0], encoding="utf-8"))
    roles = [m["role"] for m in state["messages"] if m["role"] != "system"]
    bad = [i for i in range(1, len(roles)) if roles[i] == roles[i - 1] == "assistant"]
    first_user = roles[0] == "user"
    check("history alternates properly", not bad and first_user, f"{roles}")
else:
    check("session state saved", False, "no state file")

# --- API failures reach the learner as messages, not crashes ---------------------------------------------
code, ev = turn(sid, "message", "please error now")
check("API 500 -> error event", any(e["type"] == "error" for e in ev), str(ev)[:200])
code, ev = turn(sid, "message", "overload please")
check("API 529 -> error event", any(e["type"] == "error" for e in ev), str(ev)[:200])
code, ev = turn(sid, "message", "refuse this")
check("refusal -> spoken fallback line", any(e["type"] == "text" for e in ev), str(ev)[:200])
code, ev = turn(sid, "message", "hello again")
check("session still works after errors", code == 200 and any(e["type"] == "text" for e in ev), str(ev)[:200])

# --- A whole day straight through ---------------------------------------------------------------------------
steps_done = 0
for _ in range(40):
    v = today()["view"]
    cur = v["current"]
    if not cur:
        break
    step = next(s for s in v["steps"] if s["task"] == cur)
    if step["where"] == "course":
        c.post(f"/api/today/steps/{cur}/open", json={})
        r = c.post(f"/api/today/steps/{cur}/done", json={}).json()
        code, ev = turn(sid, "app", r["note"])
        if step["scored"]:
            code, ev = turn(sid, "message", "I got 8 out of 13")
    else:
        code, ev = turn(sid, "message", "ok I'm done with this one")
    steps_done += 1
    if code != 200:
        break
v = today()["view"]
done_steps = [s for s in v["steps"] if s["state"] == "done"]
check(f"ran a whole day ({steps_done} steps) -> every one answered", code == 200 and steps_done > 0, f"last answer {code}")
check("...and each shows as done", len(done_steps) >= steps_done, f"{len(done_steps)} done of {steps_done} taken")
check("...with one step current or none, the rest still to do",
      [s["state"] for s in v["steps"]].count("current") == (1 if v["current"] else 0), str(v["current"]))
p = plan_file()
scored = [t for t in p["tasks"] if t.get("result")]
check("scores recorded", len(scored) >= 1, str(len(scored)))

# More time pulls more work into today; a day off leaves nothing to do but keeps what was done.
r = c.patch(f"/api/subjects/{SUBJECT}/plan", json={"day": v["date"], "day_min": v["budget"] + 60})
v2 = today()["view"]
check("+1 hour -> there is a step to do today", v2["current"] is not None, str(v2["current"]))
r = c.patch(f"/api/subjects/{SUBJECT}/plan", json={"day": v["date"], "day_min": 0})
v3 = today()["view"]
check("day off -> nothing current, done steps kept", v3["current"] is None and any(s["state"] == "done" for s in v3["steps"]))
c.patch(f"/api/subjects/{SUBJECT}/plan", json={"day": v["date"], "day_min": None})

# --- Voice proxy edge cases (no audio is generated for these) -----------------------------------------------
r = c.post("/api/voice/speak", json={"text": "", "voice": "voice-id"})
check("voice: empty text -> 4xx", 400 <= r.status_code < 500, f"{r.status_code}")
r = c.post("/api/voice/speak", json={"text": "hi", "voice": "definitely-not-a-voice"})
if c.get("/api/voice/status").json().get("available"):
    check("voice: unknown voice -> 502 with a reason (the app skips the sentence)",
          r.status_code == 502 and r.json().get("detail"), f"{r.status_code} {r.text[:100]}")
else:  # the usual case for a test server: no ElevenLabs key, so nothing is ever sent there
    check("voice: no key -> 400 with a reason (the app shows replies without sound)",
          r.status_code == 400 and r.json().get("detail"), f"{r.status_code} {r.text[:100]}")

print(f"\n{len(fails)} failed: {fails}" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
