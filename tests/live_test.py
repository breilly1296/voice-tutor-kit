"""Check that the tutor speaks, and draws, while it is still writing a tool call (no real API calls).

Its words travel inside the call (`say`), which here arrives a few characters at a time as it does from Claude.
They must come out first and at once, the board must appear as it is written, and the reply must end with the
call: no second request just to hear that there is nothing to add. Also covered: a reply sent again after a lost
connection, results the tutor does have to deal with, lookups, a call that can't be read, sessions saved before
there was a `say`, and ending a session.

    .venv\\Scripts\\python tests\\live_test.py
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
os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="test-key",
                  ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

seen: list[dict] = []    # the requests, as sent
script: list = []        # what the stand-in answers next: a list of blocks each
mock = FastAPI()
THINKING = ({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": "sig"}])


def tool(name, args, size=7):
    raw = args if isinstance(args, str) else json.dumps(args)
    return ({"type": "tool_use", "id": f"toolu_{len(seen)}_{name}_{abs(hash(raw)) % 10**6}", "name": name, "input": {}},
            [{"type": "input_json_delta", "partial_json": raw[i:i + size]} for i in range(0, len(raw), size)])


def text(s, size=9):
    return ({"type": "text", "text": ""}, [{"type": "text_delta", "text": s[i:i + size]} for i in range(0, len(s), size)])


@mock.post("/v1/messages")
async def messages(req: Request):
    seen.append(await req.json())
    given = script.pop(0)()
    blocks = [] if given is None else [THINKING, *given]
    stop = "tool_use" if any(b[0]["type"] == "tool_use" for b in blocks) else "end_turn"

    async def stream():
        def sse(e):
            return f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"
        yield sse({"type": "message_start", "message": {
            "id": f"msg_{len(seen)}", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
            "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}})
        for i, (start, deltas) in enumerate(blocks):
            yield sse({"type": "content_block_start", "index": i, "content_block": start})
            for n, d in enumerate(deltas):
                yield sse({"type": "content_block_delta", "index": i, "delta": d})
                await asyncio.sleep(0 if n % 4 else 0.016)  # (before Python 3.13, Windows takes less than that for nothing)
            yield sse({"type": "content_block_stop", "index": i})
        yield sse({"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 9}})
        yield sse({"type": "message_stop"})

    return StreamingResponse(stream(), media_type="text/event-stream")


def serve():
    server = uvicorn.Server(uvicorn.Config(mock, host="127.0.0.1", port=PORT, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", PORT), timeout=0.2).close()
            return
        except OSError:
            time.sleep(0.1)
    raise RuntimeError("the stand-in didn't start")


BOARD = ("**Thayer Co.** sold $12,000 of goods on account.\n\n| Account | Debit | Credit |\n|---|---|---|\n| Cash | ? | |\n"
         "| Sales discounts | 240 | |\n\n" + "A line to fill the board.\n\n" * 12
         + "```trap\nThe discount is 2% of the invoice.\n```\n\n```timeline\n"
         '{"points":[["Jan 5","Sale"],["Jan 12","Paid"]]}\n```\n\nWhat goes in the gap?\n')
WORDS = 'They paid within ten days. So what goes in the "gap" for cash? 😀'


async def main():
    serve()
    from tutor import live, store, tools
    from tutor.session import TutorSession

    subject = store.create_subject("Live Subject")
    session = TutorSession(subject["id"])

    async def turn(kind, said="", *replies, on=session, **more):
        script[:] = list(replies)
        n = len(seen)
        events = [e async for e in on.turn(kind, said, **more)]
        assert not script, f"{len(script)} scripted repl(ies) not asked for"
        return events, "".join(e["text"] for e in events if e["type"] == "text"), len(seen) - n

    def kinds(events):
        out = []
        for e in events:
            if not out or out[-1] != e["type"]:
                out.append(e["type"])
        return out

    # --- a board: heard first, drawn as it comes, one request
    events, said, asked = await turn("start", "", lambda: [tool("show_on_board", {"say": WORDS, "title": "Q12", "content": BOARD})])
    order = kinds(events)
    assert said == WORDS and asked == 1, (said, asked)
    assert order[:3] == ["status", "text", "said"] and order[-2:] == ["board", "usage"], order
    drafts = [e for e in events if e["type"] == "board_draft"]
    board = next(e for e in events if e["type"] == "board")
    assert len(drafts) >= 2 and all(d["id"] == board["id"] and d["title"] == "Q12" for d in drafts), len(drafts)
    assert [len(d["html"]) for d in drafts] == sorted(len(d["html"]) for d in drafts), "a draft only grows"
    assert "Thayer" in drafts[0]["html"] and len(drafts[0]["html"]) < len(board["html"])
    print(f"ok  the words come first, then the board in {len(drafts)} steps, in one request")

    # --- the learner's next words carry the result with them
    events, said, asked = await turn("message", "11,760", lambda: [text("Right. Why that and not twelve thousand?")])
    assert kinds(events)[:2] == ["text", "said"], "its last sentence needn't wait for the session to be saved"
    last = seen[-1]["messages"][-1]
    assert [b["type"] for b in last["content"]] == ["tool_result", "text"] and last["content"][1]["text"] == "11,760"
    assert said == "Right. Why that and not twelve thousand?" and asked == 1
    assert [m["role"] for m in seen[-1]["messages"]] == ["user", "assistant", "user"]
    print("ok  the call's result goes to Claude with the learner's next words")

    # --- a count and a board in one reply: only one of them speaks
    events, said, asked = await turn("message", "B", lambda: [
        tool("log_answer", {"say": "Yes. Now this one.", "set": "Quiz", "question": "Q1", "correct": True}),
        tool("show_on_board", {"say": "", "content": "Next question"})])
    assert (said, asked) == ("Yes. Now this one.", 1) and {"tally", "board"} <= set(kinds(events)), kinds(events)
    assert session.answered
    print("ok  two calls in one reply, one of them speaking, still end it")

    # --- a lost connection: the same reply again, nothing asked of Claude
    n = len(session.messages)
    events, said, asked = await turn("retry")
    assert (said, asked) == ("Yes. Now this one.", 0) and [e["id"] for e in events if e["type"] == "board"], events
    assert len(session.messages) == n
    back = TutorSession.restore(session.id)  # ...also after a server restart
    events, said, asked = await turn("retry", on=back)
    assert (said, asked) == ("Yes. Now this one.", 0)
    shown = back.history()
    assert [h["kind"] for h in shown][:2] == ["tutor", "board"] and shown[0]["text"] == WORDS and shown[1]["id"] == board["id"]
    print("ok  a reply asked for again is sent again, words and board, also after a restart")

    # --- a drawing that can't be drawn: the tutor is told, and mends it without saying it all again
    events, said, asked = await turn("message", "why?",
        lambda: [tool("show_on_board", {"say": "Look at the dates.", "content": "```timeline\n{\"points\": 5}\n```"})],
        lambda: [tool("show_on_board", {"say": "", "content": "```timeline\n{\"points\":[[\"Jan 5\",\"Sale\"],[\"Jan 12\",\"Paid\"]]}\n```"})])
    result = seen[-1]["messages"][-1]["content"][-1]["content"]
    assert (said, asked) == ("Look at the dates.", 2) and "not drawn" in result and "already heard" in result, result
    print("ok  a drawing that fails goes back to be put right, in silence")

    # --- a board that grows: below what is there with its boxes numbered on, then with a figure filled in
    def boards(events):
        return [{k: e[k] for k in ("title", "mode", "boxes", "html")} for e in events if e["type"] == "board"]

    def numbers(board):
        return [box["n"] for box in board["boxes"]]

    a, _, _ = await turn("message", "go on", lambda: [tool("show_on_board", {"say": "What goes in each?", "title": "Q13",
                                                      "content": "| Account | Debit |\n|---|---|\n| Cash | ? |\n| Discount | ? |\n"})])
    b, said, asked = await turn("message", "11,760 and 240", lambda: [tool("show_on_board", {
        "say": "And this?", "title": "An expense?", "mode": "append", "content": "Is it an expense? ?[yes|no]\n\nSay why.\n"})])
    assert boards(b)[0]["title"] == "" and session.tools.whiteboard.title == "Q13", "an addition doesn't rename the board"
    assert (said, asked) == ("And this?", 1) and numbers(boards(b)[0]) == [3] and boards(b)[0]["mode"] == "append"
    assert all('data-box="3"' in e["html"] and e["mode"] == "append" for e in b if e["type"] == "board_draft"), "a draft's boxes"
    told = seen[-1]["messages"][-1]["content"][0]["content"]  # what the tutor is told of the first of them
    assert told == "The board now shows it. Boxes: 1 Cash, Debit; 2 Discount, Debit.", told
    c, said, asked = await turn("message", "no", lambda: [tool("show_on_board", {
        "say": "Right.", "mode": "change", "changes": [["?1", "11,760"], ["?2", "240"]]})])
    now = boards(c)[0]
    assert asked == 1 and now["mode"] == "change" and numbers(now) == [1] and now["title"] == "" and not any(
        e["type"] == "board_draft" for e in c)
    assert now["html"].count("data-new") == 2 and 'data-was="3"' in now["html"] and "<td" in now["html"], now["html"]
    print("ok  a board grows and is filled in: one request each, and its boxes keep their numbers")

    # --- ...which is the same after a restart, and when the session is looked back at
    live_ones = [boards(x)[0] for x in (a, b, c)]
    again = [{k: h[k] for k in ("title", "mode", "boxes", "html")} for h in session.history() if h["kind"] == "board"]
    assert again[-3:] == live_ones
    back = TutorSession.restore(session.id)
    assert back.history() == session.history() and back.tools.whiteboard == session.tools.whiteboard
    from tutor.session import record
    past = [h for h in record(session.id)["history"] if h["kind"] == "board"]
    assert [{k: h[k] for k in ("title", "mode", "boxes", "html")} for h in past][-3:] == live_ones
    assert "| Cash | 11,760 |" in back.tools.whiteboard.content and "Say why." in back.tools.whiteboard.content
    events, said, asked = await turn("retry")
    assert boards(events) == live_ones[-1:] and (said, asked) == ("Right.", 0)
    print("ok  the same boards after a restart, in the record, and when a reply is sent again")

    # --- a change that isn't there to make: the tutor sees what the board says, and nothing is put up
    events, said, asked = await turn("message", "hm", lambda: [tool("show_on_board", {
        "say": "Look.", "mode": "change", "changes": [["Receivables", "Payables"]]})], lambda: [text("")])
    result = seen[-1]["messages"][-1]["content"][-1]["content"]
    assert "is not on the board" in result and "| Cash | 11,760 |" in result and not boards(events), result

    # --- a reply that is taken back takes its board with it: the next change starts from the one before
    stood = session.tools.whiteboard
    await turn("message", "I", lambda: [tool("show_on_board", {"say": "New one.", "title": "Q14", "content": "Something else"})], turn_id="b1")
    assert session.tools.whiteboard.content == "Something else"
    events, _, _ = await turn("message", "I mean it", lambda: [tool("show_on_board", {
        "say": "Yes.", "mode": "change", "changes": [["Say why.", "Because it was given up for speed."]]})],
        turn_id="b2", replaces="b1", added="mean it")
    assert boards(events) and session.tools.whiteboard.content == stood.content.replace("Say why.", "Because it was given up for speed.")
    print("ok  a change that can't be made, and a board that was taken back")

    # --- two boards in one reply: while the second is written, it already goes below the first
    events, _, asked = await turn("message", "both", lambda: [
        tool("show_on_board", {"say": "Fill these in.", "title": "Q15", "content": "Cost ?\n\nSales ?\n\nTax ?\n"}),
        tool("show_on_board", {"say": "", "mode": "append", "content": "What is left? It is ?\n\nWhy?\n"})])
    second = [e["id"] for e in events if e["type"] == "board"][1]
    below = [e for e in events if e["type"] == "board_draft" and e["id"] == second]
    assert asked == 1 and below and all('data-box="4"' in e["html"] and e["mode"] == "append" for e in below), below
    print("ok  the second board of a reply is written below the first, and its boxes count on")

    # --- something not recorded: the same
    events, said, asked = await turn("message", "ok",
        lambda: [tool("record_progress", {"say": "That's solid.", "module": "M1", "topic": "Cash discounts",
                                          "status": "Demonstrated", "evidence": "With hints.", "independent": False})],
        lambda: [tool("record_progress", {"say": "", "module": "M1", "topic": "Cash discounts",
                                          "status": "Practised with support", "evidence": "With hints.", "independent": False})])
    assert (said, asked) == ("That's solid.", 2) and any(e["type"] == "progress" for e in events)
    print("ok  a record that was refused goes back too")

    # --- a call without words: asked to go on, as ever
    events, said, asked = await turn("message", "show me", lambda: [tool("show_on_board", {"content": "Just this"})],
                                     lambda: [text("What do you see?")])
    assert (said, asked) == ("What do you see?", 2) and "already heard" not in seen[-1]["messages"][-1]["content"][-1]["content"]
    print("ok  a silent board still gets its words, in a second request")

    # --- a lookup: a word before it is heard at once, and the answer still comes after it
    events, said, asked = await turn("message", "find it",
        lambda: [text("Let me find it."), tool("search_materials", {"query": "discount"})],
        lambda: [tool("show_on_board", {"say": "Here it is.", "content": "The page"})])
    assert (said, asked) == ("Let me find it.\n\nHere it is.", 2), said
    assert kinds(events)[:3] == ["text", "said", "status"], kinds(events)
    print("ok  a lookup: the word before it isn't held back, and isn't taken for the answer")

    # --- a reply with nothing in it, after what it had to say is out: it stays out of the history, as the API refuses it there
    for nothing in (lambda: None, lambda: [], lambda: [({"type": "text", "text": ""}, [])]):
        events, said, asked = await turn("message", "and leases?",
            lambda: [tool("schedule_review", {"say": "Right. What is a lessee?", "kind": "question", "ask": "What is a lessor?"}),
                     tool("search_materials", {"query": "leases"})], nothing)
        assert (said, asked, session.answered) == ("Right. What is a lessee?", 2, True), (said, asked)
        await turn("message", "who rents", lambda: [text("Yes.")])
        sent = seen[-1]["messages"]
        assert [b["type"] for b in sent[-1]["content"]] == ["tool_result", "tool_result", "text"], sent[-2:]
        assert all(m["content"] and (m["role"] != "assistant" or m["content"][-1]["type"] != "thinking") for m in sent), sent[-3:]
    events, said, asked = await turn("message", "Hm.", lambda: None)
    assert (said, asked, kinds(events)[0]) == ("", 1, "listening"), events
    await turn("message", "It is the lessee.", lambda: [text("Yes.")])
    assert [m["role"] for m in seen[-1]["messages"]][-2:] == ["user", "user"], seen[-1]["messages"][-2:]
    print("ok  a reply with nothing in it doesn't stay in the conversation")

    # --- ...but what was said inside a call beside it is out: it is told so, and goes on from there
    events, said, asked = await turn("message", "three",
        lambda: [tool("log_answer", {"say": "Yes, three.", "set": "Other", "question": "Q9", "correct": True}),
                 tool("search_materials", {"query": "allowance"})],
        lambda: [text("And here is the next one.")])
    assert (said, asked) == ("Yes, three.\n\nAnd here is the next one.", 2), said
    results = [b["content"] for b in seen[-1]["messages"][-1]["content"]]
    assert "already heard what you said in that reply" in results[-1] and "already heard" not in results[0], results
    print("ok  words beside a lookup aren't said a second time")

    # --- a doubt while they are thinking aloud isn't a call for help
    for words, notes in (("I'm not sure which it is", 0), ("hm, not sure", 0), ("I'm not sure, but I'd say 500", 0), ("no idea", 1)):
        quiet = notes == 0 and "500" not in words
        events, said, asked = await turn("message", words, lambda q=quiet: [tool("keep_listening", {})] if q else [text("Look at the date.")])
        sent = seen[-1]["messages"][-1]["content"]
        sent = sent if isinstance(sent, str) else " ".join(b.get("text", "") for b in sent if b["type"] == "text")
        assert sent.count("twice running") == notes, (words, sent)
    print("ok  only words the tutor has answered count towards being stuck")

    # --- a call that can't be read, after its words were heard
    events, said, asked = await turn("message", "go on", lambda: [tool("show_on_board", '{"say": "Try this one.", "content": nonsense')],
                                     lambda: [tool("show_on_board", {"say": "", "content": "The one"})])
    assert (said, asked) == ("Try this one.", 2) and "board" in kinds(events), (said, asked, kinds(events))
    sent = seen[-1]["messages"]
    assert sent[-2] == {"role": "assistant", "content": "Try this one."} and sent[-1]["content"].startswith("[App: your words were spoken")
    assert not any("App:" in h.get("text", "") for h in session.history())
    print("ok  a call that can't be read: what was said is kept, and the rest is asked for again")

    # --- a session from before: its own tools have no `say`, and it goes on as it always did
    old = TutorSession(subject["id"])
    old.tool_defs = json.loads(json.dumps(tools.TOOLS))
    for t in old.tool_defs:
        t["input_schema"].get("properties", {}).pop("say", None)
    assert not live.speaks(old.tool_defs)
    events, said, asked = await turn("start", "", lambda: [tool("show_on_board", {"content": "A board\n\nin two lines\n"})],
                                     lambda: [text("Take a look.")], on=old)
    assert (said, asked) == ("Take a look.", 2) and "board_draft" not in kinds(events)
    print("ok  a session saved before this carries on the old way")

    # --- they went on talking before they heard any of the reply: it is undone, and the whole of it answered
    before = json.dumps(session._state()["messages"])
    await turn("message", "I think cash goes up", lambda: [text("By how much?")], turn_id="t1")
    whole = "I think cash goes up and receivables go down"
    events, said, asked = await turn("message", whole, lambda: [
        tool("log_answer", {"say": "Yes, both.", "set": "Quiz", "question": "Q2", "correct": True})],
        turn_id="t2", replaces="t1", added="and receivables go down")
    sent = seen[-1]["messages"]
    assert (said, asked) == ("Yes, both.", 1) and whole in json.dumps(sent[-1]) and "By how much" not in json.dumps(sent)
    assert json.dumps(sent[:-1]) == json.dumps(json.loads(before)[:len(sent) - 1]) or len(sent) <= len(json.loads(before)) + 1
    # ...twice in a row, with an answer counted meanwhile: the count goes back too
    whole += ", by the same amount"
    events, said, asked = await turn("message", whole, lambda: [text("Exactly.")], turn_id="t3", replaces="t2", added="by the same amount")
    tally = [e for e in events if e["type"] == "tally"]
    assert said == "Exactly." and [e["total"] for e in tally] == [2] and len(session.tools.tally["Quiz"]) == 1, (said, tally)
    assert [h["text"] for h in session.history() if h["kind"] != "board"][-2:] == [whole, "Exactly."]
    print("ok  a reply nobody heard is taken back when they go on talking, and what it counted with it")

    # --- ...but not once it has recorded something: that reply is heard first, then what they added is answered
    await turn("message", "It's a liability", lambda: [
        tool("record_progress", {"say": "Good, that's recorded.", "module": "M1", "topic": "Unearned revenue",
                                 "status": "Practised with support", "evidence": "x", "independent": False})], turn_id="t4")
    events, said, asked = await turn("message", "It's a liability until it's earned", lambda: [text("Until when exactly?")],
                                     turn_id="t5", replaces="t4", added="until it's earned")
    assert (said, asked) == ("Good, that's recorded.\n\nUntil when exactly?", 1), said
    last = seen[-1]["messages"][-1]["content"][-1]["text"]
    assert last.startswith("[App: the learner said this while") and last.endswith("until it's earned"), last
    print("ok  a reply that has recorded something stands: it is heard, then the rest is answered")

    # --- a turn that never began (stopped while it waited): nothing to undo, and nothing lost
    events, said, asked = await turn("message", "all of it", lambda: [text("Fine.")], turn_id="t7", replaces="t6", added="of it")
    assert (said, asked) == ("Fine.", 1) and "all of it" in json.dumps(seen[-1]["messages"][-1])
    print("ok  a turn that never began leaves nothing behind")

    # --- the end of a session: the goodbye travels with the summary
    events, said, asked = await turn("end", "", lambda: [
        tool("record_progress", {"say": "", "module": "M1", "topic": "Cash discounts", "status": "Practised with support",
                                 "evidence": "Again.", "independent": False}),
        tool("save_session_summary", {"say": "Good work. Look over discounts.", "summary": "Discounts.", "next_start": "Allowances"})])
    assert (said, asked) == ("Good work. Look over discounts.", 1) and session.ended and session.tools.summary_saved
    print("ok  a session ends in one request, goodbye and summary together")
    print("All live checks passed.")


if __name__ == "__main__":
    asyncio.run(main())
