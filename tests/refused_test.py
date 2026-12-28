"""When Claude refuses a file that was attached, or all of them together: the session goes on without it, and so do all its
later replies and its end; what a session costs is written down. (No real API calls.)

    .venv\\Scripts\\python tests\\refused_test.py
"""

import asyncio
import base64
import json
import os
import re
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
os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="test-key", ELEVENLABS_API_KEY="",
                  ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import anthropic  # noqa: E402

from tutor import attachments as A  # noqa: E402
from tutor import cost, store  # noqa: E402
from tutor.session import TutorSession  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
seen: list[dict] = []
limits = {"bytes": 10 ** 9, "also": ""}
bad: set[str] = set()  # files Claude refuses, as they are sent
mock = FastAPI()


def problem(status, kind, message):
    return JSONResponse({"type": "error", "error": {"type": kind, "message": message}}, status)


@mock.post("/v1/messages")
async def messages(req: Request):
    raw = await req.body()
    seen.append(json.loads(raw))
    if limits["also"]:
        return problem(400, "invalid_request_error", limits["also"])
    if len(raw) > limits["bytes"]:
        return problem(413, "request_too_large", "Request exceeds the maximum size")
    for n, m in enumerate(seen[-1]["messages"]):
        for i, b in enumerate(m["content"] if isinstance(m["content"], list) else []):
            if (b.get("source") or {}).get("data") in bad:
                return problem(400, "invalid_request_error",
                               f"messages.{n}.content.{i}.image.source.base64.data: Could not process image")
    events = [
        {"type": "message_start", "message": {"id": f"msg_{len(seen)}", "type": "message", "role": "assistant",
                                              "model": "claude-opus-5-5", "content": [], "stop_reason": None,
                                              "stop_sequence": None, "usage": {"input_tokens": 1000, "output_tokens": 1}}},
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "What do you notice?"}},
        {"type": "content_block_stop", "index": 0},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None},
         "usage": {"output_tokens": 50}},
        {"type": "message_stop"},
    ]
    return StreamingResponse((f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events),
                             media_type="text/event-stream")


def main():
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.05)
    subject = store.create_subject("Bookkeeping Basics")["id"]
    loop = asyncio.new_event_loop()

    def turn(session, kind, text="", files=()):
        async def events():
            return [e async for e in session.turn(kind, text, "", [f["id"] for f in files])]
        before = len(seen)
        said = loop.run_until_complete(events())
        return said, seen[before:]

    def attach(session, name, data):
        return A.save(subject, session.id, name, data)

    def files_in(request):
        return re.findall(r"\[(Attached [^\]]*)\]", " ".join(b.get("text", "") for m in request["messages"]
                          for b in (m["content"] if isinstance(m["content"], list) else [])))

    # 1. One image of two is refused: the reply comes, without that one, and the next replies aren't troubled by it.
    s = TutorSession(subject)
    good, broken = attach(s, "ledger.png", PNG), attach(s, "receipt.png", PNG + b"odd")
    bad.add(base64.b64encode(PNG + b"odd").decode())
    said, asked = turn(s, "message", "Is this right?", [good, broken])
    assert [e["type"] for e in said][-1] == "usage" and any(e.get("text") == "What do you notice?" for e in said), said
    assert any("receipt.png" in e.get("text", "") for e in said if e["type"] == "note"), said
    assert len(asked) == 2 and files_in(asked[1]) == ["Attached image: ledger.png",
                                                      "Attached file receipt.png couldn't be read."], files_in(asked[1])
    said, asked = turn(s, "message", "And now?")
    assert len(asked) == 1 and any(e.get("text") == "What do you notice?" for e in said), said
    again = TutorSession.restore(s.id)  # after a restart as well
    said, asked = turn(again, "message", "Still there?")
    assert len(asked) == 1 and files_in(asked[0]) == ["Attached image: ledger.png",
                                                      "Attached file receipt.png couldn't be read."]
    print("ok  an image Claude refuses is left out, and the session goes on")

    # 2. All of them together are too much: the biggest goes.
    s = TutorSession(subject)
    small, big = attach(s, "small.png", PNG), attach(s, "big.png", PNG + b"x" * 200_000)
    limits["bytes"] = 200_000
    said, asked = turn(s, "message", "Look at these.", [small, big])
    assert any(e.get("text") == "What do you notice?" for e in said) and len(asked) == 2, said
    assert files_in(asked[1]) == ["Attached image: small.png", "Attached file big.png couldn't be read."]
    limits["bytes"] = 10 ** 9
    print("ok  when the files are too much together, the biggest is left out")

    # 3. A refusal about something else is an error, as before, and costs nobody a file.
    limits["also"] = "max_tokens: 640000 > 128000, which is the maximum allowed number of output tokens"
    try:
        turn(s, "message", "Hello?")
        raise AssertionError("this should have failed")
    except anthropic.BadRequestError:
        pass
    limits["also"] = ""
    said, asked = turn(s, "message", "Hello again?")
    assert files_in(asked[0])[0] == "Attached image: small.png"
    print("ok  a refusal about something else is passed on as before")

    # 4. What it all cost is written down, reply by reply; and a session that has ended keeps nothing in memory.
    lines = [e for e in store.read_lines(store.DATA_DIR / "costs.jsonl") if e.get("ref") == s.id]
    assert [e["what"] for e in lines] == ["session"] * 2 and lines[0]["input"] == 1000 and lines[0]["cost"] > 0, lines
    assert cost.spent(1)["months"][0]["by"]["session"] > 0
    assert A._cache.held
    for x in (s, again):
        loop.run_until_complete(x.give_up())
    assert not A._cache.held and not A._known
    print("ok  the cost of each reply is written down")
    print("Refused file tests passed.")


main()
