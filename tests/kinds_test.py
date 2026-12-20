"""The other kinds of subject (tutor/kinds.py): language practice, interview practice, teach-back and rehearsal.
Against a scripted stand-in for the Messages API; no real API calls.

Checks that each kind is made with its style (and a language subject with its language), gets its own
instructions and the tracker's tools with no plan and no answer count, starts and ends with its own notes,
records to the tracker under the tracker's usual rules, and survives a restart as that kind; that a rehearsal's
turns carry the session clock and no other kind's do; that the page's API takes and refuses what it should; and
that a course and a book club are as they were.

    .venv\\Scripts\\python tests\\kinds_test.py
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

PORT = 8792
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
    async def collect():
        return [e async for e in session.turn(kind, said)]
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

    from tutor import kinds, plan, prompts, server as app_server, store, tools
    from tutor.session import TutorSession

    assert set(kinds.KINDS) == set(store.PRACTICE) == {"language", "interview", "teach-back", "rehearsal"}
    assert store.STYLES == ("", "discussion", *store.PRACTICE)
    course_tools = [t["name"] for t in tools.TOOLS]
    kind_tools = [n for n in course_tools if n != "log_answer"]

    # --- 1. Made with a style, and a language subject with its language --------------------------------------
    for bad in ("seminar", "Language practice"):
        try:
            store.create_subject("Odd", style=bad)
            raise AssertionError(f"the style {bad!r} should be refused")
        except ValueError:
            pass
    for bad in ("Spanish", "es_ES", "es-ES\nTUTOR", "e"):
        try:
            store.create_subject("Odd", style="language", language=bad)
            raise AssertionError(f"the language {bad!r} should be refused")
        except ValueError as e:
            assert "language code" in str(e)
    assert not [s for s in store.list_subjects() if s["name"] == "Odd"], "nothing refused was made"
    spanish = store.create_subject("Spanish", "A2, for a trip to Mexico.", "language", " es-MX ")
    assert spanish["style"] == "language" and spanish["language"] == "es-MX", spanish
    made = {"language": spanish,
            "interview": store.create_subject("Analyst interview", "Graduate analyst role, 14 March.", "interview"),
            "teach-back": store.create_subject("Biology, taught back", "A-level biology.", "teach-back"),
            "rehearsal": store.create_subject("Conference talk", "Ten minutes, to engineers.", "rehearsal")}
    assert all("language" not in made[k] for k in ("interview", "teach-back", "rehearsal"))

    # --- 2. Each has its own instructions, the tracker's tools, no plan, and its own opening and closing notes -
    told = {"language": "conversation partner for someone learning a language", "interview": "You are an interviewer",
            "teach-back": "You are the one being taught", "rehearsal": "You are the audience for a talk"}
    for style, subject in made.items():
        sid = subject["id"]
        # (A course map and a plan, if one were ever made for it, are a course's business.)
        s = TutorSession(sid, focus="the opening")
        assert s.style == style and not s.discussion and not s.plan_tools, style
        assert [t["name"] for t in s.tool_defs] == kind_tools, (style, [t["name"] for t in s.tool_defs])
        text_ = s.system[0]["text"]
        assert text_.startswith(kinds.KINDS[style]["role"]) and told[style] in text_, style
        for present in ("# The tracker", "# How you speak", "# Your tools", "keep_listening", "record_progress",
                        "Retention confirmed", "# The learner's topic tracker", "No files have been added yet.",
                        "What the learner wants from today: the opening", f"# Subject\n\n{subject['name']}"):
            assert present in text_, (style, present)
        for absent in ("# How you teach", "two-person book club", "log_answer", "save_idea", "today's plan"):
            assert absent not in text_, (style, absent)
        assert text_.count("# How you speak") == 1 and text_.count("# Your tools") == 1, style
        assert ("The language of these sessions: es-MX" in text_) == (style == "language"), style

        script[:] = [says("Hello.")]
        run(s, "start")
        opening = requests_seen[-1]
        assert opening["messages"][0]["content"] == kinds.KINDS[style]["start"], (style, opening["messages"][0])
        assert [t["name"] for t in opening["tools"]] == kind_tools and system_text(opening) == text_

        # What they say: a rehearsal's turns carry the clock, the others' don't.
        script[:] = [([tool("keep_listening", {}, "t0")], "tool_use")]
        evs = run(s, "message", "Good morning everyone, and thank you for coming.")
        assert [e["type"] for e in evs if e["type"] in ("text", "listening")] == ["listening"], (style, evs)
        said = requests_seen[-1]["messages"][-1]["content"]
        said = said if isinstance(said, str) else "".join(b.get("text", "") for b in said)
        if style == "rehearsal":
            assert said.startswith("[App: the session clock reads 0:0") and said.endswith("thank you for coming."), said
        else:
            assert said == "Good morning everyone, and thank you for coming.", (style, said)

        # The tracker, under its usual rules: not Demonstrated without independence, and recorded when it is.
        script[:] = [([tool("record_progress", {"module": "Opening", "topic": "The first line", "status": "Demonstrated",
                                                "evidence": "Needed a prompt.", "independent": False}, "t1")], "tool_use"),
                     ([tool("record_progress", {"module": "Opening", "topic": "The first line", "status": "Demonstrated",
                                                "evidence": "Clean, first time.", "independent": True}, "t2")], "tool_use"),
                     says("That's recorded.")]
        run(s, "message", "That's the end.")
        results = [b for m in requests_seen[-1]["messages"] if m["role"] == "user" and isinstance(m["content"], list)
                   for b in m["content"] if b.get("type") == "tool_result"]
        by_id = {b["tool_use_id"]: b for b in results}
        assert by_id["t1"].get("is_error") and not by_id["t2"].get("is_error"), (style, by_id)
        topic = store.load_progress(sid)["topics"][0]
        assert (topic["module"], topic["topic"], topic["status"]) == ("Opening", "The first line", "Demonstrated"), topic

        # A restart: the same kind, with the same instructions and tools.
        s.save()
        r = TutorSession.restore(s.id)
        assert r.style == style and not r.discussion and r.system == s.system and r.tool_defs == s.tool_defs, style

        # Ending: this kind's closing note, as the app's instruction for that turn.
        script[:] = [([tool("save_session_summary", {"summary": "A first run.", "next_start": "The ending.",
                                                     "modules": ["Opening"], "weak_spots": [], "open_items": []}, "t3")],
                      "tool_use"), says("Goodbye.")]
        run(r, "end")
        closing = [m for m in requests_seen[-2]["messages"] if m["role"] == "system"]
        assert closing and closing[-1]["content"] == kinds.KINDS[style]["end"], (style, closing)
        assert r.ended and store.load_progress(sid)["left_off"]["next_start"] == "The ending.", style

        # The next session is told where the last one left off and what the tracker holds.
        again = TutorSession(sid).system[0]["text"]
        assert "Start here: The ending." in again and "The first line: Demonstrated" in again, style
        assert "The learner didn't say what they want from today" in again

    # The four sets of instructions are four different ones, and the notes differ too.
    assert len({k["role"] for k in kinds.KINDS.values()}) == 4 and len({k["start"] for k in kinds.KINDS.values()}) == 4
    assert len({k["end"] for k in kinds.KINDS.values()}) == 4
    assert prompts.clock_note(0) == "[App: the session clock reads 0:00.]" and prompts.clock_note(754.9) == "[App: the session clock reads 12:34.]"

    # --- 3. A course map or plan in one of these subjects is left alone: its sessions don't use them ----------
    fixture_text = (ROOT / "tests" / "fixtures" / "course.json").read_text(encoding="utf-8")
    fixture = json.loads(fixture_text)
    plan.save_course_text(made["interview"]["id"], fixture_text)
    assert plan.load_course(made["interview"]["id"])
    s = TutorSession(made["interview"]["id"])
    assert not s.plan_tools and [t["name"] for t in s.tool_defs] == kind_tools
    assert fixture["units"][0]["title"] not in s.system[0]["text"]

    # --- 4. A course and a book club are as they were ------------------------------------------------------
    course = store.create_subject("Course Subject")
    cs = TutorSession(course["id"])
    assert cs.style == "" and [t["name"] for t in cs.tool_defs] == course_tools
    assert cs.system[0]["text"].startswith(prompts.TUTOR_ROLE)
    script[:] = [says("Hello.")]
    run(cs, "start")
    assert requests_seen[-1]["messages"][0]["content"] == prompts.SESSION_START_NOTE
    club = store.create_subject("Inferno Club", style="discussion")
    ds = TutorSession(club["id"])
    assert ds.style == "discussion" and ds.discussion and ds.system[0]["text"].startswith(prompts.DISCUSSION_ROLE)
    script[:] = [says("Hello.")]
    run(ds, "start")
    assert requests_seen[-1]["messages"][0]["content"].startswith(prompts.DISCUSSION_START_NOTE)
    # A session saved before there were other kinds reads back as what it was.
    state = ds._state()
    del state["style"]
    store.save_session_state(ds.subject_id, ds.id, state)
    assert TutorSession.restore(ds.id).style == "discussion"
    state = cs._state()
    del state["style"]
    store.save_session_state(cs.subject_id, cs.id, state)
    assert TutorSession.restore(cs.id).style == ""

    # --- 5. The page's API ------------------------------------------------------------------------------------
    headers = {"X-Requested-With": "XMLHttpRequest"}
    with TestClient(app_server.app, base_url="http://127.0.0.1:8765", headers=headers) as c:
        r = c.post("/api/subjects", json={"name": "French", "style": "language", "language": "fr-FR"})
        assert r.status_code == 200 and r.json()["style"] == "language" and r.json()["language"] == "fr-FR", r.text
        fid = r.json()["id"]
        assert c.post("/api/subjects", json={"name": "X", "style": "seminar"}).status_code == 400
        r = c.post("/api/subjects", json={"name": "X", "style": "language", "language": "French!"})
        assert r.status_code == 400 and "language code" in r.json()["detail"], r.text
        assert c.get(f"/api/subjects/{fid}").json()["subject"]["language"] == "fr-FR"
        # Its language can be changed, and the description saved without touching it.
        assert c.patch(f"/api/subjects/{fid}", json={"description": "B1"}).json()["language"] == "fr-FR"
        assert c.patch(f"/api/subjects/{fid}", json={"language": "fr-CA"}).json()["language"] == "fr-CA"
        r = c.patch(f"/api/subjects/{fid}", json={"language": "not a code"})
        assert r.status_code == 400 and c.get(f"/api/subjects/{fid}").json()["subject"]["language"] == "fr-CA"
        assert "language" not in c.patch(f"/api/subjects/{fid}", json={"language": ""}).json()
        for style in store.PRACTICE:
            sid = c.post("/api/subjects", json={"name": f"Kind {style}", "style": style}).json()["id"]
            d = c.get(f"/api/subjects/{sid}").json()
            assert d["subject"]["style"] == style and d["ideas"] == [] and d["progress"]["topics"] == [], d

    print("kinds_test: all checks passed")


if __name__ == "__main__":
    main()
