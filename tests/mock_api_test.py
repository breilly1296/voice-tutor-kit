"""Run the session loop against a local stand-in for the Messages API (no real API calls).

Checks the request the tutor sends (system prompt, tools, betas, end-of-session system
message, append-only history) and that tool calls reach the browser as events.

    .venv\\Scripts\\python tests\\mock_api_test.py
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
        "usage": {"input_tokens": 100, "output_tokens": 1, "cache_read_input_tokens": 50,
                  "cache_creation_input_tokens": 10}}}]
    for i, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": i, "content_block": start})
        events += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": i})
    events += [{"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                "usage": {"output_tokens": 42}}, {"type": "message_stop"}]
    return events


THINKING = ({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": "sig"}])


def tool(name, args, tid):
    return ({"type": "tool_use", "id": tid, "name": name, "input": {}},
            [{"type": "input_json_delta", "partial_json": json.dumps(args)}])


def text(*parts):
    return ({"type": "text", "text": ""}, [{"type": "text_delta", "text": p} for p in parts])


@mock.post("/v1/messages")
async def messages(req: Request):
    body = await req.json()
    requests_seen.append({"body": body, "beta": req.headers.get("anthropic-beta", "")})
    last = body["messages"][-1]
    n = len(requests_seen)
    if isinstance(last["content"], list) and last["content"] and last["content"][0].get("type") == "tool_result":
        blocks = [THINKING, text("Take a look at the board. ", "Which account gets the debit?")]
        stop = "end_turn"
    elif last["role"] == "system":
        blocks = [THINKING, tool("save_session_summary", {"summary": "Worked on accruals.", "next_start": "Deferred revenue",
                                                           "modules": ["M1"], "weak_spots": [], "open_items": []}, f"toolu_{n}")]
        stop = "tool_use"
    else:
        blocks = [THINKING, tool("show_on_board", {"title": "Q1", "content": "| Account | Dr | Cr |\n|---|---|---|\n| Cash | 100 | |"}, f"toolu_{n}"),
                  tool("search_materials", {"query": "accrued"}, f"toolu_{n}b")]
        stop = "tool_use"
    return StreamingResponse(sse(message(blocks, stop)), media_type="text/event-stream")


async def collect(session, kind, text_=""):
    return [e async for e in session.turn(kind, text_)]


def main():
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)

    from tutor import store
    from tutor.session import TutorSession

    s = store.create_subject("Mock Subject")
    session = TutorSession(s["id"], focus="accruals")

    events = asyncio.run(collect(session, "start"))
    types = [e["type"] for e in events]
    assert "board" in types and "text" in types and types[-1] == "usage", types
    spoken = "".join(e["text"] for e in events if e["type"] == "text")
    assert spoken == "Take a look at the board. Which account gets the debit?", spoken

    first = requests_seen[0]
    b = first["body"]
    assert b["model"] == "claude-opus-5-5" and b["fallbacks"] == "default", b.keys()
    assert "server-side-fallback-2026-07-01" in first["beta"] and "compact-2026-01-12" in first["beta"], first["beta"]
    assert b["output_config"] == {"effort": "medium"} and b["thinking"] == {"type": "adaptive"}
    assert b["cache_control"] == {"type": "ephemeral", "ttl": "1h"}  # kept an hour, to outlast a study break
    # Two requests so far (the tool call, then the reply). Each: 100 in, 50 read from cache, 10 written to it
    # (for an hour), 42 out, at Claude Opus 5.5's prices.
    usage = events[-1]
    assert (usage["input"], usage["cache_read"], usage["cache_write"], usage["cache_write_1h"], usage["output"]) == \
        (200, 100, 20, 20, 84), usage
    assert abs(usage["cost"] - 2 * (100 * 4 + 50 * 4 * 0.05 + 10 * 8 + 42 * 20) / 1e6) < 1e-9, usage["cost"]
    assert all(t.get("eager_input_streaming") for t in b["tools"])
    assert "# How you teach" in b["system"][0]["text"]

    # Second request: assistant turn passed back unchanged (thinking + both tool_use blocks), then both results together.
    second = requests_seen[1]["body"]["messages"]
    assert [m["role"] for m in second] == ["user", "assistant", "user"], [m["role"] for m in second]
    assert [c["type"] for c in second[1]["content"]] == ["thinking", "tool_use", "tool_use"]
    assert second[1]["content"][0]["signature"] == "sig"
    assert [c["type"] for c in second[2]["content"]] == ["tool_result", "tool_result"]
    # The system prompt is byte-identical across requests (prompt cache).
    assert requests_seen[1]["body"]["system"] == b["system"]

    events = asyncio.run(collect(session, "message", "Debit cash?"))
    third = requests_seen[2]["body"]["messages"]
    assert third[:len(second)] == second, "history must be append-only"

    # A restarted server picks the session back up from its saved state, with the history unchanged.
    restored = TutorSession.restore(session.id)
    assert restored is not None and restored is not session
    assert restored.system == session.system and len(restored.messages) == len(session.messages)
    n = len(requests_seen)
    asyncio.run(collect(restored, "message", "Credit revenue?"))
    resumed, before = requests_seen[n]["body"], requests_seen[n - 1]["body"]
    assert resumed["messages"][:len(before["messages"])] == before["messages"], "restored history must match"
    assert resumed["system"] == b["system"] and resumed["tools"] == b["tools"]
    assert TutorSession.restore("no-such-session") is None and TutorSession.restore("../x") is None
    session = restored

    n = len(requests_seen)
    events = asyncio.run(collect(session, "end"))
    end_req = requests_seen[n]["body"]["messages"]
    assert end_req[-1]["role"] == "system" and end_req[-2]["role"] == "user", [m["role"] for m in end_req[-3:]]
    assert session.ended and session.tools.summary_saved
    assert TutorSession.restore(session.id).ended
    prog = store.load_progress(s["id"])
    assert prog["left_off"]["next_start"] == "Deferred revenue" and prog["log"][0]["summary"] == "Worked on accruals."
    print(f"Mock API test passed ({len(requests_seen)} requests).")
    server.should_exit = True


main()
