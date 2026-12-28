"""Book clubs (a subject with the discussion style): talked about, not tutored. Against a scripted stand-in for
the Messages API; no real API calls.

Checks that a book club gets the discussion partner's prompt and tools (no tracker, answer counts or plan),
that its writing ideas are saved, developed by id, listed in the next session's prompt and exported, that a
session starts and ends with the book club's notes, survives a restart as a book club, and that courses are
unchanged.

    .venv\\Scripts\\python tests\\discussion_test.py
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


@mock.post("/v1/messages")
async def messages(req: Request):
    requests_seen.append(await req.json())
    if not script:
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "unscripted"}}, 400)
    events = message(*script.pop(0))
    return StreamingResponse((f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events),
                             media_type="text/event-stream")


def run(session, kind, said=""):
    from tutor.session import close_client

    async def collect():
        try:
            return [e async for e in session.turn(kind, said)]
        finally:
            await close_client()  # (each asyncio.run has a loop of its own, and the connections to Claude go with it)
    return asyncio.run(collect())


def system_text(request: dict) -> str:
    return "".join(b["text"] for b in request["system"])


def main():
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)

    from fastapi.testclient import TestClient

    from tutor import prompts, server as app_server, store
    from tutor.session import TutorSession

    # --- 1. A book club is made with its style; a course has none, and an unknown style is refused -----------
    club = store.create_subject("Inferno Club", "A book club on the Inferno.", "discussion")
    course = store.create_subject("Course Subject")
    assert club["style"] == "discussion" and store.is_discussion(club), club
    assert "style" not in course and not store.is_discussion(course), course
    try:
        store.create_subject("Odd", style="seminar")
        raise AssertionError("an unknown style is refused")
    except ValueError:
        pass
    cid = club["id"]
    notes = Path(tempfile.mkdtemp()) / "Canto 05 V Francesca.txt"
    notes.write_text("Love, that exempts no one beloved from loving, seized me so strongly with delight in him.",
                     encoding="utf-8")
    from tutor.ingest import ingest_file
    ingest_file(cid, notes)

    # --- 2. Its session is a conversation: the partner's prompt and tools, no tracker, answer counts or plan --
    s = TutorSession(cid, focus="Francesca")
    names = [t["name"] for t in s.tool_defs]
    assert names == ["search_materials", "read_pages", "view_page", "material_contents", "set_reading_position", "show_on_board",
                     "keep_listening", "remember", "pause_session", "save_idea", "read_idea", "save_session_summary"], names
    text_ = s.system[0]["text"]
    assert text_.startswith(prompts.DISCUSSION_ROLE) and "two-person book club" in text_
    for absent in ("Demonstrated", "record_progress", "log_answer", "topic tracker", "# How you teach"):
        assert absent not in text_, absent
    assert '"Canto 05 V Francesca": 1 page.' in text_ and "The reader's materials" in text_
    assert "What the reader wants to talk about today: Francesca" in text_
    assert "This is your first conversation." in text_ and "The notebook is empty so far." in text_

    script[:] = [says("Hello. Shall we start with Francesca?")]
    run(s, "start")
    first = requests_seen[-1]
    assert first["messages"][0]["content"].startswith(prompts.DISCUSSION_START_NOTE), first["messages"][0]
    assert "retrieval question" not in json.dumps(first["messages"])
    assert [t["name"] for t in first["tools"]] == names

    # --- 3. An idea is saved quietly, then developed by its id rather than copied ----------------------------
    idea = {"title": "The sympathy trap", "idea": "An essay on why readers side with Francesca.", "form": "essay",
            "sources": ["Canto V, lines 100-108"], "say": "",
            "quotes": ["She's the only one who gets to tell her own story.", "Hell is other people's opinions of you."]}
    script[:] = [([tool("save_idea", idea, "toolu_1")], "tool_use"), says("That's a real question.")]
    out = run(s, "message", "She's the only one who gets to tell her own story")
    ev = next(e for e in out if e.get("type") == "idea")
    assert ev == {"type": "idea", "id": "idea-1", "title": "The sympathy trap", "created": True}, ev
    result = requests_seen[-1]["messages"][-1]["content"][0]
    assert result["type"] == "tool_result" and "idea-1" in json.dumps(result), result
    # Quotes are the reader's words: one they never said is left out, and the tutor hears so.
    assert "Left out" in json.dumps(result) and "other people's opinions" in json.dumps(result), result

    better = {"id": "idea-1", "title": "The sympathy trap", "idea": "An essay: Dante builds Francesca to be pitied, "
              "and the pity is the sin.", "sources": ["Canto V, line 142"], "say": "",
              "quotes": ["maybe the pity is the point"], "draft": "Maybe the pity is the point."}
    script[:] = [([tool("save_idea", better, "toolu_2")], "tool_use"), says("Sharper.")]
    run(s, "message", "Maybe the pity is the point")
    ideas = store.load_ideas(cid)
    assert len(ideas) == 1, ideas
    i = ideas[0]
    assert i["idea"].endswith("the pity is the sin.") and i["form"] == "essay", i  # form kept when none is given
    assert i["sources"] == ["Canto V, lines 100-108", "Canto V, line 142"], i["sources"]
    # A second quote joins the first; the text it replaced isn't lost.
    assert [q["text"] for q in i["quotes"]] == ["She's the only one who gets to tell her own story.",
                                                "maybe the pity is the point"], i["quotes"]
    assert i["draft"] == "Maybe the pity is the point." and i["sessions"] == [s.id], i
    assert "why readers side with Francesca" in json.dumps(i["earlier"]), i
    script[:] = [([tool("read_idea", {"id": "idea-1"}, "toolu_r")], "tool_use"), says("Here it is.")]
    run(s, "message", "Read me what we have on that one")
    whole = json.dumps(requests_seen[-1]["messages"][-1]["content"][0])
    assert "only one who gets to tell" in whole and "The draft so far" in whole, whole

    # An unknown id isn't guessed at: the tutor is told which ideas exist.
    script[:] = [([tool("save_idea", {**better, "id": "idea-9"}, "toolu_3")], "tool_use"), says("Noted.")]
    run(s, "message", "another thought")
    bad = requests_seen[-1]["messages"][-1]["content"][0]
    assert bad.get("is_error") and "idea-1 (The sympathy trap)" in json.dumps(bad), bad
    assert len(store.load_ideas(cid)) == 1

    # --- 4. It survives a restart as a book club, and ends with the book club's note ------------------------
    s.save()
    r = TutorSession.restore(s.id)
    assert r.discussion and [t["name"] for t in r.tool_defs] == names
    summary = {"summary": "Talked about Francesca and pity.", "next_start": "Whether Dante pities Ciacco too",
               "modules": ["Canto V"], "open_items": ["Is the pilgrim's faint a judgement?"]}
    script[:] = [([tool("save_session_summary", summary, "toolu_4")], "tool_use"), says("Good talk. Write the pity essay.")]
    run(r, "end")
    end_req = requests_seen[-2]
    assert prompts.DISCUSSION_END_NOTE in json.dumps(end_req["messages"]), "the end note is the book club's"
    assert "record_progress" not in json.dumps(end_req["messages"])
    prog = store.load_progress(cid)
    assert prog["log"][0]["summary"] == "Talked about Francesca and pity." and prog["topics"] == []
    assert prog["left_off"]["next_start"].startswith("Whether Dante") and prog["left_off"]["weak_spots"] == []

    # --- 5. The next conversation starts from where this one left off, with the notebook --------------------
    nxt = TutorSession(cid)
    t2 = nxt.system[0]["text"]
    assert "Pick up: Whether Dante pities Ciacco too" in t2 and "Open thread: Is the pilgrim's faint" in t2
    assert "[Canto V]: Talked about Francesca and pity." in t2
    assert "idea-1 · The sympathy trap (essay; Canto V, lines 100-108, Canto V, line 142)" in t2, t2[-800:]
    assert "The reader didn't say what they want to talk about today." in t2
    # The threads are the last list given, an empty one too; and how far they have read keeps the day they said it.
    async def close(session, day, **given):
        kept, store.session_date = store.session_date, lambda *_: day
        try:
            r = await session.tools.run("save_session_summary", {"summary": "x", "next_start": "y", **given})
            assert not r.is_error, r.content
        finally:
            store.session_date = kept
    asyncio.run(close(nxt, "2026-11-02", read_up_to="Canto VII"))
    assert store.load_progress(cid)["left_off"]["open_items"] == ["Is the pilgrim's faint a judgement?"], "not mentioned: still open"
    asyncio.run(close(nxt, "2026-11-20", open_items=[]))
    left = store.load_progress(cid)["left_off"]
    assert left["open_items"] == [] and (left["read_up_to"], left["read_on"], left["updated"]) == ("Canto VII", "2026-11-02", "2026-11-20"), left
    assert "They have read up to: Canto VII (as of Nov 2)." in TutorSession(cid).system[0]["text"]

    # --- 6. The app: the notebook comes with the subject, exports as Markdown, and an idea can be removed -----
    c = TestClient(app_server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"})
    made = c.post("/api/subjects", json={"name": "Second Club", "style": "discussion"}).json()
    assert made["style"] == "discussion", made
    assert c.post("/api/subjects", json={"name": "Bad", "style": "lecture"}).status_code == 400
    d = c.get(f"/api/subjects/{cid}").json()
    assert [x["id"] for x in d["ideas"]] == ["idea-1"], d["ideas"]
    assert c.get(f"/api/subjects/{course['id']}").json()["ideas"] == []
    md = c.get(f"/api/subjects/{cid}/ideas.md")
    assert md.status_code == 200 and md.headers["content-type"].startswith("text/markdown"), md.headers
    assert "attachment" in md.headers["content-disposition"]
    body = md.text
    assert body.startswith("# Writing ideas: Inferno Club") and "## The sympathy trap" in body, body
    assert "> She's the only one who gets to tell her own story." in body
    assert c.delete(f"/api/subjects/{cid}/ideas/idea-9").status_code == 404
    assert c.delete(f"/api/subjects/{cid}/ideas/idea-1").json()["ok"]
    assert store.load_ideas(cid) == [] and "No ideas yet." in store.ideas_markdown(cid)
    # Numbering carries on after the highest id still there, so a removed id isn't handed out twice in a row.
    a, _ = store.save_idea(cid, "One", "First.")
    b, _ = store.save_idea(cid, "Two", "Second.")
    assert (a["id"], b["id"]) == ("idea-1", "idea-2"), (a, b)

    # --- 7. A course is untouched: the tutor's prompt and tools, and the tutor's start note ------------------
    cs = TutorSession(course["id"])
    assert not cs.discussion and "record_progress" in [t["name"] for t in cs.tool_defs]
    assert "save_idea" not in [t["name"] for t in cs.tool_defs]
    assert cs.system[0]["text"].startswith(prompts.TUTOR_ROLE) and "# Study materials" in cs.system[0]["text"]
    script[:] = [says("Hello."), says("Go on."), says("Welcome back.")]
    run(cs, "start")
    assert requests_seen[-1]["messages"][0]["content"].startswith(prompts.FIRST_START_NOTE), "how it works, the first time"
    store.add_log(course["id"], cs.id, [], "Went over accruals.")
    run(cs, "message", "Goodbye then")
    run(TutorSession(course["id"]), "start")
    assert requests_seen[-1]["messages"][0]["content"].startswith(prompts.SESSION_START_NOTE)

    print("discussion_test: all checks passed")


if __name__ == "__main__":
    main()
