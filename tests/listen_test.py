"""The tutor staying quiet while the learner thinks aloud, and words said before a reply was heard.

Runs the session loop against a local stand-in for the Messages API (no real API calls) and checks:
- keep_listening on its own ends the turn after one request, with nothing said, and the learner's next words
  join the waiting tool result in one message (history stays append-only);
- keep_listening together with other tools is refused, and the reply goes on as usual;
- words marked as said before the last reply was heard carry the app's note, which the app's history hides;
- an End pressed after a quiet turn that never got an answer is taken back cleanly;
- each request asks the API to leave out earlier replies' thinking (unless TUTOR_EARLIER_THINKING=keep);
- the live answer count survives a server restart.

    .venv\\Scripts\\python tests\\listen_test.py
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
from fastapi.responses import StreamingResponse

from ports import free_port

PORT = free_port()
os.environ.update(
    TUTOR_DATA_DIR=tempfile.mkdtemp(),
    ANTHROPIC_API_KEY="test-key",
    ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}",
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

requests_seen: list[dict] = []
mock = FastAPI()


def sse(events):
    for e in events:
        yield f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"


def message(blocks, stop_reason):
    events = [{"type": "message_start", "message": {
        "id": f"msg_{len(requests_seen)}", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": [], "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 10, "output_tokens": 1, "cache_read_input_tokens": 100,
                  "cache_creation_input_tokens": 5}}}]
    for i, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": i, "content_block": start})
        events += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": i})
    events += [{"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 7}}, {"type": "message_stop"}]
    return events


THINKING = ({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": "sig"}])


def tool(name, args, tid):
    return ({"type": "tool_use", "id": tid, "name": name, "input": {}},
            [{"type": "input_json_delta", "partial_json": json.dumps(args)}])


def text(*parts):
    return ({"type": "text", "text": ""}, [{"type": "text_delta", "text": p} for p in parts])


def said(msg) -> str:
    """The words in a message (its text blocks), however its content is written."""
    c = msg["content"]
    return c if isinstance(c, str) else " ".join(b.get("text", "") for b in c if b.get("type") == "text")


@mock.post("/v1/messages")
async def messages(req: Request):
    body = await req.json()
    requests_seen.append({"body": body, "beta": req.headers.get("anthropic-beta", "")})
    last = body["messages"][-1]
    n = len(requests_seen)
    words = said(last)
    if last["role"] == "system":
        blocks, stop = [THINKING, tool("save_session_summary", {"summary": "s", "next_start": "n"}, f"t{n}")], "tool_use"
    elif "reading" in words:
        blocks, stop = [THINKING, tool("keep_listening", {}, f"t{n}")], "tool_use"
    elif "both" in words:
        blocks, stop = [THINKING, tool("keep_listening", {}, f"t{n}a"),
                        tool("show_on_board", {"title": "Q", "content": "Question"}, f"t{n}b")], "tool_use"
    else:
        blocks, stop = [THINKING, text("Right. ", "What's next?")], "end_turn"
    return StreamingResponse(sse(message(blocks, stop)), media_type="text/event-stream")


async def collect(session, kind, text_="", **kw):
    from tutor.session import close_client

    try:
        return [e async for e in session.turn(kind, text_, **kw)]
    finally:
        await close_client()  # (each asyncio.run has a loop of its own, and the connections to Claude go with it)


def main():
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)

    from tutor import config, store
    from tutor.prompts import OVERLAP_NOTE
    from tutor.session import TutorSession

    s = store.create_subject("Listening")
    session = TutorSession(s["id"])
    asyncio.run(collect(session, "start"))

    # Every request leaves out earlier replies' thinking, the edit listed before compaction.
    first = requests_seen[0]
    edits = first["body"]["context_management"]["edits"]
    assert edits[0] == {"type": "clear_thinking_20251015", "keep": {"type": "thinking_turns", "value": 1}}, edits
    assert edits[1] == {"type": "compact_20260112"}, edits
    assert "context-management-2025-06-27" in first["beta"] and "compact-2026-01-12" in first["beta"], first["beta"]
    assert first["body"]["thinking"] == {"type": "adaptive"}
    assert any(t["name"] == "keep_listening" for t in first["body"]["tools"])
    assert any(t["name"] == "log_answer" for t in first["body"]["tools"])
    config.EARLIER_THINKING = "keep"
    assert [e["type"] for e in session._request_params()["context_management"]["edits"]] == ["compact_20260112"]
    config.COMPACTION = False
    params = session._request_params()
    assert "context_management" not in params and "context-management-2025-06-27" not in params.get("betas", [])
    config.EARLIER_THINKING, config.COMPACTION = "drop", True

    # The learner starts reading a question out: the tutor stays quiet, after one request.
    n = len(requests_seen)
    events = asyncio.run(collect(session, "message", "okay I'm reading the question Savor company had"))
    assert len(requests_seen) == n + 1, "a quiet turn must not ask Claude again"
    assert not [e for e in events if e["type"] == "text"], events
    assert {"type": "listening"} in events and events[-1]["type"] == "usage", events
    assert [e for e in events if e["type"] == "status"] == [{"type": "status", "text": ""}], events
    waiting = session.messages[-1]
    assert waiting["role"] == "user" and [b["type"] for b in waiting["content"]] == ["tool_result"], waiting
    assert waiting["content"][0]["content"] == "Listening."

    # Their next words join that message, and what was sent before is unchanged (append-only).
    before = requests_seen[-1]["body"]["messages"]
    events = asyncio.run(collect(session, "message", "so my answer is B"))
    sent = requests_seen[-1]["body"]["messages"]
    assert sent[:len(before)] == before, "history must be append-only"
    assert [m["role"] for m in sent[len(before):]] == ["assistant", "user"], [m["role"] for m in sent]
    assert [b["type"] for b in sent[-2]["content"]] == ["thinking", "tool_use"]
    assert [b["type"] for b in sent[-1]["content"]] == ["tool_result", "text"], sent[-1]
    assert sent[-1]["content"][1]["text"] == "so my answer is B"
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Right. What's next?"

    # Words said before the last reply was heard carry the app's note; the app's own history hides it.
    asyncio.run(collect(session, "message", "sales", overlapped=True))
    assert said(requests_seen[-1]["body"]["messages"][-1]) == OVERLAP_NOTE + "\nsales"
    assert session.history()[-2] == {"kind": "learner", "text": "sales"}, session.history()[-2:]
    # A cut-off note takes the place of the overlap note (the learner did hear part of the reply).
    asyncio.run(collect(session, "message", "wait", interrupted_after="Right.", overlapped=True))
    last = said(requests_seen[-1]["body"]["messages"][-1])
    assert last.startswith("[The learner cut you off") and OVERLAP_NOTE not in last, last
    # A quiet turn leaves no empty tutor bubble behind.
    assert all(h.get("text") for h in session.history() if h["kind"] == "tutor")

    # keep_listening alongside another tool: refused, and the reply goes on (and is heard).
    n = len(requests_seen)
    events = asyncio.run(collect(session, "message", "both"))
    assert len(requests_seen) == n + 2, len(requests_seen) - n
    results = requests_seen[-1]["body"]["messages"][-1]["content"]
    assert [r["is_error"] for r in results] == [True, False], results
    assert "on its own" in results[0]["content"]
    assert "".join(e["text"] for e in events if e["type"] == "text") == "Right. What's next?"
    assert {"type": "listening"} not in events

    # The live count of first attempts goes with the session's saved state.
    r = asyncio.run(session.tools.run("log_answer", {"set": "U1-M1-mcq", "question": "MCQ-1", "correct": True}))
    assert not r.is_error and r.events == [{"type": "tally", "correct": 1, "total": 1}], r
    session.save()
    restored = TutorSession.restore(session.id)
    assert restored.tools.tally == {"U1-M1-mcq": [{"question": "MCQ-1", "correct": True}]}, restored.tools.tally

    # An End pressed right after a quiet turn: the End note joins the waiting result. If that End never got an
    # answer, taking it back leaves the waiting result as it was, ready for the learner's next words.
    asyncio.run(collect(restored, "message", "I'm reading it again"))
    restored._add_user("[The learner pressed End session.]")
    restored.messages.append({"role": "system", "content": "end"})
    restored._drop_unanswered_end()
    assert [b["type"] for b in restored.messages[-1]["content"]] == ["tool_result"], restored.messages[-1]
    events = asyncio.run(collect(restored, "end"))
    end_req = requests_seen[-2]["body"]["messages"]
    assert end_req[-1]["role"] == "system" and [b["type"] for b in end_req[-2]["content"]] == ["tool_result", "text"]
    assert restored.ended and restored.tools.summary_saved

    log = (store.subject_dir(s["id"]) / "sessions" / f"{restored.id}.jsonl").read_text(encoding="utf-8")
    assert '"event": "listening"' in log
    print(f"Listening tests passed ({len(requests_seen)} requests).")
    server.should_exit = True


main()
