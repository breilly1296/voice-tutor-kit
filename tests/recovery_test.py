"""What happens when something goes wrong mid-session, against a scripted stand-in for the Messages API.

Each case checks that the session can still be used afterwards: the conversation sent to the API stays one
the API accepts, and nothing the learner did is lost. No real API calls.

    .venv\\Scripts\\python tests\\recovery_test.py
"""

import asyncio
import json
import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from ports import free_port

PORT = free_port()
os.environ.update(
    TUTOR_DATA_DIR=tempfile.mkdtemp(),
    ANTHROPIC_API_KEY="test-key",
    ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}",
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

requests_seen: list[dict] = []
script: list = []  # what the stand-in answers next: ("fail", status) or (blocks, stop_reason)
mock = FastAPI()


def sse(events):
    for e in events:
        yield f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"


def message(blocks, stop_reason, final_usage=None):
    events = [{"type": "message_start", "message": {
        "id": f"msg_{len(requests_seen)}", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 1, "cache_read_input_tokens": 50,
                  "cache_creation_input_tokens": 10}}}]
    for i, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": i, "content_block": start})
        events += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": i})
    events += [{"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": final_usage or {"output_tokens": 42}}, {"type": "message_stop"}]
    return events


THINKING = ({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": "sig"}])
FALLBACK = ({"type": "fallback", "from": {"model": "claude-opus-5-5"}, "to": {"model": "claude-opus-5"},
             "trigger": {"type": "refusal", "category": "cyber"}}, [])
SUMMARY = {"summary": "Worked on accruals.", "next_start": "Deferred revenue", "modules": ["M1"], "weak_spots": [],
           "open_items": []}


def tool(name, args, tid):
    return ({"type": "tool_use", "id": tid, "name": name, "input": {}},
            [{"type": "input_json_delta", "partial_json": json.dumps(args)}])


def text(*parts):
    return ({"type": "text", "text": ""}, [{"type": "text_delta", "text": p} for p in parts])


def says(words):
    return ([THINKING, text(words)], "end_turn")


FAIL = ("fail", 400)  # a status the SDK doesn't retry, so the test doesn't wait through its back-off


@mock.post("/v1/messages")
async def messages(req: Request):
    body = await req.json()
    requests_seen.append(body)
    if not script:
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "unscripted"}}, 400)
    step = script.pop(0)
    if step[0] == "fail":
        said = step[2] if len(step) > 2 else "scripted"
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": said}}, step[1])
    return StreamingResponse(sse(message(*step)), media_type="text/event-stream")


def acceptable(msgs):
    """The Messages API's rules for where an operator note and tool results may sit in a conversation."""
    for i, m in enumerate(msgs):
        if m["role"] == "system":
            assert i > 0 and msgs[i - 1]["role"] == "user", f"operator note at {i} must follow a learner turn"
            assert i == len(msgs) - 1 or msgs[i + 1]["role"] == "assistant", \
                f"operator note at {i} must be last or be followed by the tutor's turn"
        if m["role"] == "assistant" and isinstance(m["content"], list):
            asked = [b["id"] for b in m["content"] if b.get("type") == "tool_use"]
            if asked:
                assert i + 1 < len(msgs) and msgs[i + 1]["role"] == "user", f"tool calls at {i} have no results"
                got = [b.get("tool_use_id") for b in msgs[i + 1]["content"] if b.get("type") == "tool_result"]
                assert got == asked, (asked, got)
    return True


async def collect(session, kind, text_=""):
    from tutor.session import close_client

    try:
        return [e async for e in session.turn(kind, text_)]
    finally:
        await close_client()  # (each asyncio.run has a loop of its own, and the connections to Claude go with it)


def run(session, kind, text_=""):
    return asyncio.run(collect(session, kind, text_))


def fails(session, kind, text_=""):
    import anthropic
    try:
        run(session, kind, text_)
    except anthropic.BadRequestError:
        return True
    raise AssertionError("expected the scripted API failure")


def last_request():
    return requests_seen[-1]["messages"]


def main():
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)

    from tutor import session as S
    from tutor import store
    from tutor.session import TutorSession

    sid = store.create_subject("Recovery Subject")["id"]
    store.import_topics(sid, [{"section": "P1", "module": "M1 Basics", "topic": "Accrued expenses"}])

    # --- 1. End session fails, then the learner just carries on -------------------------------------------
    s = TutorSession(sid)
    script[:] = [says("Hello."), says("What do you remember about accruals?")]
    run(s, "start")
    run(s, "message", "Can we go over accrued expenses today")
    script[:] = [FAIL]
    assert fails(s, "end")
    assert not s.ended and s.ending and s.messages[-1]["role"] == "system"
    assert TutorSession.restore(s.id).messages[-1]["role"] == "system", "the failed End is what was saved"
    script[:] = [says("Sure, one more.")]
    run(s, "message", "Actually, one more question")
    assert acceptable(last_request()) and not any(m["role"] == "system" for m in last_request())
    assert last_request()[-1] == {"role": "user", "content": "Actually, one more question"}
    assert not s.ending and not s.ended

    # --- 2. End fails, End is pressed again: one operator note, at the end ---------------------------------
    script[:] = [FAIL]
    assert fails(s, "end")
    script[:] = [FAIL]
    assert fails(s, "end")
    assert acceptable(last_request()) and [m["role"] for m in last_request()].count("system") == 1

    # --- 3. End fails, then "Try again": the session ends and its summary is saved -------------------------
    script[:] = [([THINKING, tool("save_session_summary", SUMMARY, "toolu_sum")], "tool_use"), says("Good work today.")]
    events = run(s, "retry")
    assert acceptable(last_request())
    assert s.ended and not s.ending and s.tools.summary_saved
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Good work today."
    assert TutorSession.restore(s.id).ended
    assert store.load_progress(sid)["left_off"]["next_start"] == "Deferred revenue"

    # --- 4. The same after a restart in between: the saved session still knows End was pressed --------------
    s = TutorSession(sid)
    script[:] = [says("Hello again."), says("Go on.")]
    run(s, "start")
    run(s, "message", "An accrued expense is one you owe and haven't paid")
    script[:] = [FAIL]
    assert fails(s, "end")
    r = TutorSession.restore(s.id)
    assert r.ending and not r.ended
    script[:] = [says("Goodbye.")]
    run(r, "retry")
    assert r.ended and TutorSession.restore(s.id).ended

    # --- 5. A fallback model took over part-way through a reply --------------------------------------------
    # What the first model thought and the tool it had called before the handoff are not sent back, and that
    # tool does not run; its words, the handoff marker and everything after stay in place.
    s = TutorSession(sid)
    before = json.dumps(store.load_progress(sid)["topics"])
    script[:] = [([THINKING, text("Let me note that."),
                   tool("record_progress", {"module": "M1", "topic": "Accrued expenses", "status": "In progress",
                                            "evidence": "started", "independent": False}, "toolu_pre"),
                   FALLBACK, text("Let's look at this another way.")], "end_turn")]
    events = run(s, "start")
    kept = S._plain(s.messages[-1]["content"])
    assert [b["type"] for b in kept] == ["text", "fallback", "text"], [b["type"] for b in kept]
    assert not any(e["type"] == "progress" for e in events)
    assert json.dumps(store.load_progress(sid)["topics"]) == before, "a tool call from before the handoff must not run"
    script[:] = [says("Go on.")]
    run(s, "message", "ok")
    sent = last_request()[1]["content"]
    assert [b["type"] for b in sent] == ["text", "fallback", "text"], sent
    assert sent[1]["from"] == {"model": "claude-opus-5-5"} and sent[1]["to"] == {"model": "claude-opus-5"}, sent[1]
    # ...and identically once the session has been saved and picked back up.
    r = TutorSession.restore(s.id)
    script[:] = [says("Still here.")]
    run(r, "message", "and now?")
    assert last_request()[1]["content"] == sent, last_request()[1]["content"]
    # A tool called after the handoff runs as usual.
    s = TutorSession(sid)
    script[:] = [([THINKING, FALLBACK,
                   tool("record_progress", {"module": "M1", "topic": "Accrued expenses", "status": "In progress",
                                            "evidence": "started", "independent": False}, "toolu_post")], "tool_use"),
                 says("Noted.")]
    events = run(s, "start")
    assert any(e["type"] == "progress" for e in events) and acceptable(last_request())
    assert [b["type"] for b in last_request()[1]["content"]] == ["fallback", "tool_use"]

    # --- 6. The server stopped while a tool was running ---------------------------------------------------
    s = TutorSession(sid)
    script[:] = [says("Hello.")]
    run(s, "start")
    s.messages.append({"role": "assistant", "content": [
        {"type": "tool_use", "id": "toolu_lost", "name": "show_on_board", "input": {"title": "Q", "content": "x"}}]})
    s.save()
    r = TutorSession.restore(s.id)
    script[:] = [says("Where were we?")]
    run(r, "message", "I'm back")
    assert acceptable(last_request())
    # The lost call's result and the learner's words go in one message, the result first.
    lost, words = last_request()[-1]["content"]
    assert lost["type"] == "tool_result" and lost["tool_use_id"] == "toolu_lost" and lost["is_error"], lost
    assert words == {"type": "text", "text": "I'm back"}, words
    # "Try again" right after a restart answers the lost call too, instead of repeating the last words.
    s.save()
    r = TutorSession.restore(s.id)
    script[:] = [says("Picking that back up.")]
    events = run(r, "retry")
    assert acceptable(last_request()) and any(e["type"] == "text" for e in events)

    # --- 7. Words before a tool call and after it don't run together ---------------------------------------
    s = TutorSession(sid)
    script[:] = [([THINKING, text("Let me pull one up."), tool("search_materials", {"query": "accrued"}, "toolu_q")],
                  "tool_use"), says("Here it is.")]
    events = run(s, "start")
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Let me pull one up.\n\nHere it is."

    # --- 8. A session keeps the tool definitions it started with -------------------------------------------
    state = store.find_session_state(s.id)
    assert state["tools"] == s.tool_defs
    original = S.TOOLS
    S.TOOLS = [{**original[0], "description": "Reworded in a later version."}, *original[1:]]
    try:
        assert TutorSession.restore(s.id).tool_defs == state["tools"] != S.TOOLS
    finally:
        S.TOOLS = original

    # --- 9. The tracker isn't changed by a near miss on a topic name ---------------------------------------
    from tutor.tools import ToolContext
    ctx = ToolContext(sid, "sess-x", lambda: S.subject_index(sid), lambda: 5)
    args = {"module": "M1", "topic": "Accrued", "status": "Practised with support", "evidence": "with hints",
            "independent": False}
    first = asyncio.run(ctx.run("record_progress", args))
    assert first.is_error and "'Accrued expenses'" in first.content, first.content
    topics = {t["topic"]: t["status"] for t in store.load_progress(sid)["topics"]}
    assert "Accrued" not in topics, "asked which topic was meant; nothing written yet"
    again = asyncio.run(ctx.run("record_progress", args))
    assert not again.is_error and "new topic" in again.content, again.content
    exact = asyncio.run(ctx.run("record_progress", {**args, "topic": "accrued expenses"}))
    assert not exact.is_error and "new topic" not in exact.content, exact.content

    # --- 10. A data file that isn't valid JSON is reported and left alone -----------------------------------
    path = store.subject_dir(sid) / "progress.json"
    good = path.read_text(encoding="utf-8")
    path.write_text(good[: len(good) // 2], encoding="utf-8")
    try:
        store.load_progress(sid)
        raise AssertionError("expected DamagedFile")
    except store.DamagedFile as e:
        assert "progress.json" in str(e)
    assert path.read_text(encoding="utf-8") == good[: len(good) // 2], "the damaged file is not overwritten"
    path.write_text(good, encoding="utf-8")
    other = store.create_subject("Second Subject")["id"]
    (store.subject_dir(other) / "subject.json").write_text("{not json", encoding="utf-8")
    assert [x["id"] for x in store.list_subjects()] == [sid], "one damaged subject doesn't hide the others"

    # --- 10b. A reply that took more than one model run is counted, and priced, in full ---------------------
    # The API lists the runs at the end of the stream. A pass that summarised older context is billed but
    # isn't in the counts at the top; a model that declined before writing anything usually isn't billed.
    def one_run(kind, i, o, read=0, write=0, model=None):
        return {"type": kind, "input_tokens": i, "output_tokens": o, "cache_read_input_tokens": read,
                "cache_creation_input_tokens": write,
                "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": write},
                **({"model": model} if model else {})}

    s = TutorSession(sid)
    script[:] = [([THINKING, text("Hello.")], "end_turn", {"output_tokens": 42, "iterations": [
        one_run("compaction", 180_000, 3500), one_run("message", 100, 42, read=50, write=10)]})]
    used = run(s, "start")[-1]
    assert (used["input"], used["output"], used["cache_read"], used["cache_write"], used["cache_write_1h"]) == \
        (180_100, 3542, 50, 10, 10), used
    assert abs(used["cost"] - (180_100 * 4 + 3542 * 20 + 50 * 0.2 + 10 * 8) / 1e6) < 1e-9, used["cost"]
    script[:] = [([FALLBACK, text("Let's look at this another way.")], "end_turn", {"output_tokens": 264, "iterations": [
        one_run("message", 535, 0, model="claude-opus-5-5"),
        one_run("fallback_message", 412, 264, model="claude-opus-5")]})]
    after = run(s, "message", "go on")[-1]
    assert (after["input"] - used["input"], after["output"] - used["output"]) == (412, 264), after
    assert abs(after["cost"] - used["cost"] - (412 * 5 + 264 * 25) / 1e6) < 1e-9, "the fallback model's own prices"
    assert TutorSession.restore(s.id).usage == s.usage

    # --- 10c. The API refuses the tutor's earlier thinking ---------------------------------------------------
    # It does that when something the thinking was written after has changed. Sending the same request again
    # can't work, so without handling it every later turn would fail, End included. The session asks the API
    # to leave that thinking out instead, and keeps asking for as long as the session lasts.
    stale = ("fail", 400, "messages.1.content.0: Invalid `signature` in `thinking` block. The block is bound to a "
             "different conversation. Remove the block, or set `thinking.block_binding.prefix_mismatch_behavior` "
             'to "drop_block".')
    drop = {"type": "adaptive", "block_binding": {"prefix_mismatch_behavior": "drop_block"}}
    s = TutorSession(sid)
    script[:] = [([THINKING, text("Hello.")], "end_turn")]
    run(s, "start")
    script[:] = [stale, ([THINKING, text("Carrying on.")], "end_turn")]
    n = len(requests_seen)
    assert "Carrying on." in "".join(e.get("text", "") for e in run(s, "message", "go on") if e["type"] == "text")
    assert len(requests_seen) == n + 2
    assert requests_seen[n]["thinking"] == {"type": "adaptive"} and requests_seen[n + 1]["thinking"] == drop
    assert requests_seen[n + 1]["messages"] == requests_seen[n]["messages"], "the conversation itself is untouched"
    assert TutorSession.restore(s.id)._request_params()["thinking"] == drop, "stored with the session"
    assert "thinking-binding-controls-2026-08-01" in s._request_params()["betas"]
    # Refused even so: the turn fails once and says so, instead of going round in circles.
    script[:] = [stale]
    n = len(requests_seen)
    assert fails(s, "message", "and again") and len(requests_seen) == n + 1

    # --- 11. The page reloads mid-session: the conversation comes back --------------------------------------
    from fastapi.testclient import TestClient

    from tutor import config, server as web

    sid = store.create_subject("Reloaded Subject")["id"]  # (the one above has sessions left open, which a new one closes)
    store.import_topics(sid, [{"section": "P1", "module": "M1 Basics", "topic": "Accrued expenses"}])
    with TestClient(web.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"}) as c:
        new = c.post("/api/sessions", json={"subject_id": sid}).json()["session_id"]
        script[:] = [([THINKING, tool("show_on_board", {"title": "Q1", "content": "**2 + 2**"}, "toolu_b")], "tool_use"),
                     says("Take a look at the board.")]
        stream = c.post(f"/api/sessions/{new}/turn", json={"kind": "start"})
        assert stream.status_code == 200 and "Take a look at the board." in stream.text
        web.sessions.clear()  # as after a server restart
        back = c.get(f"/api/sessions/{new}").json()
        assert not back["ended"] and [h["kind"] for h in back["history"]] == ["board", "tutor"], back
        assert "<strong>2 + 2</strong>" in back["history"][0]["html"]
        assert c.get("/api/sessions/20200101-000000-nope").status_code == 404
        assert c.post(f"/api/sessions/{new}/turn", json={"kind": "nonsense"}).status_code == 400

        # Left open for hours: it is closed (summary saved) instead of carried on with a stale plan and date.
        script[:] = [says("Right.")]
        c.post(f"/api/sessions/{new}/turn", json={"kind": "message", "text": "It is four, I think"})
        live = web.sessions[new]
        live.last_active -= (config.IDLE_CLOSE_HOURS + 1) * 3600
        script[:] = [([THINKING, tool("save_session_summary", {**SUMMARY, "next_start": "After the break"}, "toolu_s2")],
                      "tool_use"), says("Closed.")]
        refused = c.post(f"/api/sessions/{new}/turn", json={"kind": "message", "text": "hello?"})
        assert refused.status_code == 409 and "left open" in refused.json()["detail"], refused.text
        for _ in range(100):
            if live.ended and new not in web.sessions:
                break
            time.sleep(0.1)
        assert live.ended and live.tools.summary_saved
        # Once closed, it no longer takes a place in the server's memory (it is all on disk).
        assert new not in web.sessions and new not in web.session_locks
        assert acceptable(last_request())
        # Nobody is there: one request, with a note that says so, and no goodbye asked for after it.
        closing = last_request()
        assert "hasn't been back for hours" in closing[-2]["content"] and closing[-1]["role"] == "system", closing[-2:]
        assert "nobody is there" in closing[-1]["content"] and script == [says("Closed.")], (closing[-1], script)
        script.clear()
        assert store.load_progress(sid)["left_off"]["next_start"] == "After the break"
        gone = c.get(f"/api/sessions/{new}").json()
        assert gone["ended"] and gone["history"] == []

        # A damaged data file is named in the answer the page shows, not hidden behind a bare server error.
        tracker = store.subject_dir(sid) / "progress.json"
        whole = tracker.read_text(encoding="utf-8")
        tracker.write_text("{broken", encoding="utf-8")
        try:
            broken = c.get(f"/api/subjects/{sid}")
            assert broken.status_code == 500 and "progress.json" in broken.json()["detail"], broken.text
        finally:
            tracker.write_text(whole, encoding="utf-8")
        assert c.get(f"/api/subjects/{sid}").status_code == 200

        # An upload whose name is only dots is turned down before anything is written, in or outside the uploads folder.
        up = c.post(f"/api/subjects/{sid}/materials", files={"file": ("..", b"Accruals come first.", "text/plain")})
        assert up.status_code == 400 and "Rename it" in up.json()["detail"]["message"], up.text
        assert c.get(f"/api/subjects/{sid}").json()["jobs"] == []
        assert list(store.uploads_dir(sid).iterdir()) == [], list(store.uploads_dir(sid).iterdir())
        assert (store.subject_dir(sid) / "subject.json").is_file()

    assert not script, f"unused scripted replies: {len(script)}"
    print(f"Recovery tests passed ({len(requests_seen)} requests).")
    server.should_exit = True


main()
