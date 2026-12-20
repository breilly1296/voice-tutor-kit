"""The session clock and Pause, against a scripted stand-in for the Messages API. No real API calls.

The clock is the time spent in a session, not counting the time it was paused. It is kept with the session,
so these check that it reads the same after the session is saved and picked back up, that pausing says
nothing to the tutor, that the session log gets the session's real length, and that time spent paused
doesn't come out of the day's study time. Time is moved by changing the clock's own marks, not by waiting.

    .venv\\Scripts\\python tests\\clock_test.py
"""

import asyncio
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

PORT = 8797
ROOT = Path(__file__).resolve().parent.parent
os.environ.update(
    TUTOR_DATA_DIR=tempfile.mkdtemp(),
    ANTHROPIC_API_KEY="test-key",
    ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}",
)
sys.path.insert(0, str(ROOT))

requests_seen: list[dict] = []
script: list = []  # what the stand-in answers next: (blocks, stop_reason)
mock = FastAPI()


def message(blocks, stop_reason):
    events = [{"type": "message_start", "message": {
        "id": f"msg_{len(requests_seen)}", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 1}}}]
    for i, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": i, "content_block": start})
        events += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": i})
    events += [{"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 42}}, {"type": "message_stop"}]
    return events


def text(words):
    return ({"type": "text", "text": ""}, [{"type": "text_delta", "text": words}])


def tool(name, args, tid):
    return ({"type": "tool_use", "id": tid, "name": name, "input": {}},
            [{"type": "input_json_delta", "partial_json": json.dumps(args)}])


def says(words):
    return ([text(words)], "end_turn")


SUMMARY = {"summary": "Worked on accruals.", "next_start": "Deferred revenue", "modules": ["M1"], "weak_spots": [],
           "open_items": []}


@mock.post("/v1/messages")
async def messages(req: Request):
    requests_seen.append(await req.json())
    if not script:
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "unscripted"}}, 400)
    events = message(*script.pop(0))
    return StreamingResponse((f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events),
                             media_type="text/event-stream")


def run(session, kind, said=""):
    async def collect():
        return [e async for e in session.turn(kind, said)]
    return asyncio.run(collect())


def near(a, b, slack=20):
    """Equal, give or take the seconds the test itself takes (the times being told apart are minutes apart)."""
    return abs(a - b) <= slack


def main():
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)

    from tutor import plan as P
    from tutor import store
    from tutor import today as T
    from tutor.session import TutorSession

    sid = store.create_subject("Clock Subject")["id"]
    store.import_topics(sid, [{"section": "P1", "module": "M1 Basics", "topic": "Accrued expenses"}])

    def events_of(session):
        lines = store.session_log_path(sid, session.id).read_text(encoding="utf-8").splitlines()
        return [e for e in map(json.loads, lines) if "event" in e]

    # --- 1. The clock runs from the start, stops on Pause and starts again without the time away ----------
    s = TutorSession(sid)
    assert s.clock() == {"elapsed_s": 0, "paused": False}, s.clock()
    script[:] = [says("Hello.")]
    run(s, "start")
    s.running_since -= 600  # ten minutes in
    assert near(s.elapsed(), 600) and s.minutes() == 10
    before = len(requests_seen)
    assert asyncio.run(s.pause()) and s.clock()["paused"] and near(s.clock()["elapsed_s"], 600)
    assert not asyncio.run(s.pause()), "pausing a paused session changes nothing"
    s.stopped_at -= 1800  # away for half an hour
    assert near(s.elapsed(), 600), "the clock doesn't move while the session is paused"
    assert asyncio.run(s.carry_on()) and not s.clock()["paused"] and near(s.elapsed(), 600)
    assert not asyncio.run(s.carry_on()), "a running session has nothing to carry on from"
    assert len(requests_seen) == before, "pausing and carrying on say nothing to the tutor"
    kinds = [(e["event"], e.get("paused_s")) for e in events_of(s)]
    assert kinds[0] == ("start", None) and kinds[1] == ("pause", None) and kinds[2][0] == "resume", kinds
    assert near(kinds[2][1], 1800), kinds

    # --- 2. It is saved with the session: the same after a restart, paused or running ---------------------
    asyncio.run(s.pause())
    s.save()
    r = TutorSession.restore(s.id)
    assert r.clock()["paused"] and near(r.elapsed(), 600), r.clock()
    r.stopped_at -= 3600
    asyncio.run(r.carry_on())
    r.save()
    assert near(TutorSession.restore(s.id).elapsed(), 600) and not TutorSession.restore(s.id).clock()["paused"]
    # A session saved before there was a clock has been running since it began...
    state = store.find_session_state(s.id)
    del state["clock"]
    state["started"] -= 900
    store.save_session_state(sid, s.id, state)
    old = TutorSession.restore(s.id)
    assert near(old.elapsed(), 900) and not old.clock()["paused"], old.clock()
    # ...and one that had already ended ran until the last thing done in it.
    state.update(ended=True, last_active=state["started"] + 300)
    store.save_session_state(sid, s.id, state)
    old = TutorSession.restore(s.id)
    assert near(old.elapsed(), 300, 0.01) and old.clock() == {"elapsed_s": 300, "paused": False}, old.clock()

    # --- 3. Speaking to the tutor in a paused session carries on; ending a paused session doesn't ---------
    s = TutorSession(sid)
    script[:] = [says("Hello.")]
    run(s, "start")
    s.running_since -= 1200  # twenty minutes in
    asyncio.run(s.pause())
    s.stopped_at -= 2400     # forty minutes away
    script[:] = [says("Welcome back.")]
    run(s, "message", "I'm back")
    assert not s.clock()["paused"] and near(s.elapsed(), 1200), s.clock()
    assert not requests_seen[-1]["messages"][-1]["content"].startswith("["), "the tutor is told nothing about the pause"
    # The summary is saved at 20 minutes; the session then runs to 35 and is paused when End is pressed.
    script[:] = [([tool("save_session_summary", SUMMARY, "toolu_s")], "tool_use"), says("Saved.")]
    run(s, "message", "save where we are")
    assert store.load_progress(sid)["log"][0]["minutes"] == 20
    s.running_since -= 900
    asyncio.run(s.pause())
    s.stopped_at -= 5000
    script[:] = [says("Goodbye.")]
    run(s, "end")
    assert s.ended and s.clock() == {"elapsed_s": s.clock()["elapsed_s"], "paused": False}
    assert near(s.elapsed(), 2100) and s.minutes() == 35, s.elapsed()
    end = events_of(s)[-1]
    assert end["event"] == "end" and end["minutes"] == 35, end
    entry = store.load_progress(sid)["log"][0]
    assert entry["session"] == s.id and entry["minutes"] == 35 and entry["summary"] == "Worked on accruals.", entry
    assert not asyncio.run(s.pause()) and not asyncio.run(s.carry_on()), "an ended session's clock stays as it is"
    final = s.elapsed()
    time.sleep(1.1)
    assert s.elapsed() == final and near(TutorSession.restore(s.id).elapsed(), final, 0.01), "it doesn't run on after the end"
    # A session that ends without a summary is logged with its length too.
    s = TutorSession(sid)
    script[:] = [says("Hello."), says("Bye.")]
    run(s, "start")
    s.running_since -= 420
    run(s, "end")
    assert store.load_progress(sid)["log"][0]["minutes"] == 7

    # --- 4. Time spent paused doesn't come out of the day's study time -------------------------------------
    planned = store.create_subject("Planned Subject")["id"]
    shutil.copy(ROOT / "tests" / "fixtures" / "course.json", P.course_path(planned))
    P.build(planned, (P.study_date() + timedelta(days=45)).isoformat(), 120, 240)
    began = datetime.now().replace(microsecond=0) - timedelta(minutes=50)
    if P.study_date(began) != P.study_date():  # just after the study day turned over: the step began with the day
        began = datetime.now().replace(microsecond=0)
    step = T.begin(planned, began)["current"]
    s = TutorSession(planned)
    assert s.plan_tools
    worked = round((datetime.now() - began).total_seconds() / 60)
    assert near(P.active_minutes(P.load_plan(planned), step), worked, 1)
    asyncio.run(s.pause())
    s.stopped_at -= 30 * 60  # as if Pause had been pressed half an hour ago
    asyncio.run(s.carry_on())
    since = datetime.fromisoformat(P.load_plan(planned)["active"]["since"])
    assert near((since - began).total_seconds(), 30 * 60), (began, since)
    assert near(P.active_minutes(P.load_plan(planned), step), max(1, worked - 30), 1)
    # A step that became the current one during the pause is timed from the moment of carrying on.
    now = datetime.now().replace(microsecond=0)
    pl = P.load_plan(planned)
    P.set_active(pl, step, now - timedelta(minutes=10))
    P.save_plan(planned, pl)
    P.skip_time(planned, now - timedelta(minutes=25), now)
    assert datetime.fromisoformat(P.load_plan(planned)["active"]["since"]) == now
    P.skip_time(planned, now, now)  # no time away: nothing changes
    assert datetime.fromisoformat(P.load_plan(planned)["active"]["since"]) == now

    # --- 5. The app's side: the clock comes with the session, Pause answers at once, a reload keeps it -----
    from fastapi.testclient import TestClient

    from tutor import config, server as web

    with TestClient(web.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"}) as c:
        made = c.post("/api/sessions", json={"subject_id": sid}).json()
        new = made["session_id"]
        assert made["clock"] == {"elapsed_s": 0, "paused": False}, made
        script[:] = [says("Hello.")]
        stream = c.post(f"/api/sessions/{new}/turn", json={"kind": "start"})
        done = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")][-1]
        assert done["type"] == "done" and done["clock"]["paused"] is False and near(done["clock"]["elapsed_s"], 0, 10), done
        web.sessions[new].running_since -= 300
        paused = c.post(f"/api/sessions/{new}/pause", json={"paused": True}).json()
        assert paused["clock"]["paused"] and near(paused["clock"]["elapsed_s"], 300), paused
        again = c.post(f"/api/sessions/{new}/pause", json={"paused": True}).json()
        assert again["clock"] == paused["clock"], "pressing Pause twice is pressing it once"
        web.sessions.clear()  # as after a server restart: the pause was saved before the app was answered
        back = c.get(f"/api/sessions/{new}").json()
        assert back["clock"] == paused["clock"] and not back["ended"], back
        web.sessions[new].stopped_at -= 600
        resumed = c.post(f"/api/sessions/{new}/pause", json={"paused": False}).json()
        assert not resumed["clock"]["paused"] and near(resumed["clock"]["elapsed_s"], 300), resumed
        assert c.post(f"/api/sessions/{new}/pause", json={}).status_code == 422
        assert c.post("/api/sessions/20200101-000000-nope/pause", json={"paused": True}).status_code == 404
        # A message sent to a paused session starts its clock again, and the answer says so.
        c.post(f"/api/sessions/{new}/pause", json={"paused": True})
        script[:] = [says("Carrying on.")]
        stream = c.post(f"/api/sessions/{new}/turn", json={"kind": "message", "text": "ready"})
        done = [json.loads(line[6:]) for line in stream.text.splitlines() if line.startswith("data: ")][-1]
        assert done["clock"]["paused"] is False and near(done["clock"]["elapsed_s"], 300), done

        # Left paused for hours: closed like any session left open, and its clock shows the time actually
        # spent in it, not the hours it sat there.
        c.post(f"/api/sessions/{new}/pause", json={"paused": True})
        live = web.sessions[new]
        live.last_active -= (config.IDLE_CLOSE_HOURS + 1) * 3600
        script[:] = [([tool("save_session_summary", SUMMARY, "toolu_s2")], "tool_use"), says("Closed.")]
        refused = c.post(f"/api/sessions/{new}/pause", json={"paused": False})
        assert refused.status_code == 409 and "left open" in refused.json()["detail"], refused.text
        for _ in range(100):
            if live.ended:
                break
            time.sleep(0.1)
        assert live.ended and near(live.elapsed(), 300), live.elapsed()
        assert store.load_progress(sid)["log"][0]["minutes"] == 5
        assert c.post(f"/api/sessions/{new}/pause", json={"paused": True}).status_code == 409

        # Left open and running for hours: the clock stops at the last thing the learner did.
        other = c.post("/api/sessions", json={"subject_id": sid}).json()["session_id"]
        script[:] = [says("Hello.")]
        c.post(f"/api/sessions/{other}/turn", json={"kind": "start"})
        live = web.sessions[other]
        hours = (config.IDLE_CLOSE_HOURS + 1) * 3600
        live.running_since -= hours + 480  # eight minutes of work, then nothing for hours
        live.last_active -= hours
        script[:] = [([tool("save_session_summary", SUMMARY, "toolu_s3")], "tool_use"), says("Closed.")]
        assert c.post(f"/api/sessions/{other}/turn", json={"kind": "message", "text": "hello?"}).status_code == 409
        for _ in range(100):
            if live.ended:
                break
            time.sleep(0.1)
        assert live.ended and near(live.elapsed(), 480), live.elapsed()
        assert store.load_progress(sid)["log"][0]["minutes"] == 8

    print("Clock tests passed.")


if __name__ == "__main__":
    main()
