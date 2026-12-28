"""When Claude, or the way to it, lets the app down in the middle of a session: replies that break off, stall, are refused or
are stopped by the learner; a page that loses the connection; a server that is restarted; and sessions that can't be closed.

The app runs as it does for real (its own server, spoken to over HTTP), against a scripted stand-in for the Messages API.
No real API calls.

    .venv\\Scripts\\python tests\\failures_test.py
"""

import asyncio
import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

from ports import free_port

PORT, APP_PORT = free_port(), free_port()
os.environ.update(
    TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="test-key", ANTHROPIC_BASE_URL=f"http://127.0.0.1:{PORT}",
    TUTOR_HOST="127.0.0.1", TUTOR_PORT=str(APP_PORT), TUTOR_IDLE_CLOSE_HOURS="6",
)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx2  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse, StreamingResponse  # noqa: E402

# ---------------------------------------------------------------------------
# The stand-in for Claude. Each request takes the next step of `script`:
#   says("...")                 a whole reply
#   calls(tool(...), ...)       a reply that ends in tool calls
#   refused(status, message, type, code)
#   broken(blocks, how)         the reply starts and breaks off; how: "cut" (the connection closes), "quiet" (nothing more
#                               comes), or an error's type, sent inside the reply as the API does
#   held(step)                  the step, but only once `release` is set; `reached` says that it is waiting there
# ---------------------------------------------------------------------------

seen: list[dict] = []
script: list = []
release, reached = threading.Event(), threading.Event()
mock = FastAPI()
THINKING = ({"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": "sig"}])


def text(*parts):
    return {"type": "text", "text": ""}, [{"type": "text_delta", "text": p} for p in parts]


def tool(name, args, tid="toolu_1", pieces=1):
    whole = json.dumps(args)
    size = -(-len(whole) // pieces)
    return ({"type": "tool_use", "id": tid, "name": name, "input": {}},
            [{"type": "input_json_delta", "partial_json": whole[i:i + size]} for i in range(0, len(whole), size)])


def message(blocks, stop_reason="end_turn"):
    events = [{"type": "message_start", "message": {
        "id": f"msg_{len(seen)}", "type": "message", "role": "assistant", "model": "claude-opus-5-5", "content": [],
        "stop_reason": None, "stop_sequence": None,
        "usage": {"input_tokens": 100, "output_tokens": 1, "cache_read_input_tokens": 50, "cache_creation_input_tokens": 10}}}]
    for i, (start, deltas) in enumerate(blocks):
        events.append({"type": "content_block_start", "index": i, "content_block": start})
        events += [{"type": "content_block_delta", "index": i, "delta": d} for d in deltas]
        events.append({"type": "content_block_stop", "index": i})
    return events + [{"type": "message_delta", "delta": {"stop_reason": stop_reason, "stop_sequence": None},
                      "usage": {"output_tokens": 42}}, {"type": "message_stop"}]


def says(*words, **how):
    return {"events": message([THINKING, text(*words)]), **how}


def calls(*tools, first=(), stop="tool_use", **how):
    return {"events": message([THINKING, *first, *tools], stop), **how}


def refused(status, words="scripted", kind="invalid_request_error", code=None):
    details = {"details": {"error_code": code}} if code else {}
    return {"fail": status, "error": {"type": kind, "message": words, **details}}


def broken(blocks, how="cut", less=0):
    """less: how many of the last events of the last block are missing as well (its end, then its last pieces)."""
    events = message([THINKING, *blocks])[:-2]
    return {"events": events[:len(events) - less], "how": how}


def held(step):
    return {**step, "held": True}


def held_after(step, n):
    """Hold the reply after its first n events."""
    return {**step, "held_after": n}


async def _wait_for_release():
    reached.set()
    while not release.is_set():
        await asyncio.sleep(0.01)


@mock.post("/v1/messages")
async def messages(req: Request):
    seen.append(await req.json())
    if not script:
        return JSONResponse({"type": "error", "error": {"type": "invalid_request_error", "message": "unscripted"}}, 400)
    step = script.pop(0)
    if "fail" in step:
        return JSONResponse({"type": "error", "error": step["error"]}, step["fail"], headers={"x-should-retry": "false"})

    async def stream():
        if step.get("held"):
            await _wait_for_release()
        for i, e in enumerate(step["events"]):
            if i == step.get("held_after"):
                await _wait_for_release()
            yield f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"
        how = step.get("how")
        if how == "quiet":
            await asyncio.sleep(30)
        elif how == "cut":
            await asyncio.sleep(0.05)  # what was sent has arrived by the time the connection closes
        elif how:
            error = {"type": "error", "error": {"type": how, "message": how}}
            yield f"event: error\ndata: {json.dumps(error)}\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream")


# ---------------------------------------------------------------------------
# The app, and a page that talks to it
# ---------------------------------------------------------------------------

loops: dict[str, asyncio.AbstractEventLoop] = {}


def serve(app, port, name):
    """Run a server on a thread of its own, with its own event loop."""
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    loops[name] = asyncio.new_event_loop()
    threading.Thread(target=lambda: loops[name].run_until_complete(server.serve()), daemon=True).start()
    wait_until(lambda: server.started, f"the {name} is listening")


def wait_until(true, what, seconds=30):
    end = time.monotonic() + seconds
    while not true():
        assert time.monotonic() < end, f"waited {seconds} s in vain until {what}"
        time.sleep(0.01)


def in_app(coro):
    """Run something on the app's own event loop, as one of its requests would."""
    return asyncio.run_coroutine_threadsafe(coro, loops["app"]).result(60)


http = httpx2.Client(base_url=f"http://127.0.0.1:{APP_PORT}", headers={"X-Requested-With": "test"}, timeout=20)
_turns = iter(range(1, 10_000))


class Heard(list):
    """The events of a reply. `last`: the number of the last one."""

    last = -1
    id = ""

    def kinds(self):
        return [e["type"] for e in self]

    def words(self):
        return "".join(e["text"] for e in self if e["type"] == "text")

    def error(self):
        return next((e for e in self if e["type"] == "error"), None)


def turn(session, kind="message", words="", until=None, **more) -> Heard:
    """Send a turn and follow its reply, to its end or (as a page that loses the connection does) until an event."""
    got = Heard()
    got.id = more.pop("id", f"t{next(_turns)}")
    with http.stream("POST", f"/api/sessions/{session}/turn", json={"kind": kind, "text": words, "id": got.id, **more}) as r:
        if r.status_code != 200:
            r.read()
            raise Refused(r.status_code, r.json()["detail"])
        number = -1
        for line in r.iter_lines():
            if line.startswith("id: "):
                number = int(line[4:])
            elif line.startswith("data: "):
                got.append(json.loads(line[6:]))
                got.last = number
                if until and until(got[-1]):
                    break
    return got


class Refused(Exception):
    def __init__(self, status, detail):
        super().__init__(f"{status}: {detail}")
        self.status, self.detail = status, detail


def refusal(*args, **kw):
    try:
        got = turn(*args, **kw)
    except Refused as e:
        return e
    raise AssertionError(f"this turn should have been refused; it got {got}")


class InBackground(threading.Thread):
    """A turn sent while the test goes on."""

    def __init__(self, *args, **kw):
        super().__init__(daemon=True)
        self.got, self.args, self.kw = None, args, kw
        self.start()

    def run(self):
        try:
            self.got = turn(*self.args, **self.kw)
        except Refused as e:
            self.got = e

    def done(self) -> Heard:
        self.join(60)
        assert self.got is not None, "the reply never ended"
        return self.got


def waiting(*steps):
    """Script the steps, one of which is held, and get ready to wait for it."""
    release.clear()
    reached.clear()
    script[:] = steps


def last_sent():
    return seen[-1]["messages"]


def in_words(sent) -> str:
    """The words of a message as Claude got it. (They can come after the results of tools.)"""
    return sent["content"] if isinstance(sent["content"], str) else sent["content"][-1]["text"]


def new(subject, **more) -> str:
    """A new session. (One still open in the subject is closed first, which asks Claude for its summary.)"""
    r = http.post("/api/sessions", json={"subject_id": subject, "fresh": True, **more})
    assert r.status_code == 200, r.text
    return r.json()["session_id"]


def begun(subject, *said) -> str:
    """A session in which these things have been said."""
    script[:] = [says("(closing the one before)")]
    s = new(subject)
    script[:] = [says("Hello."), *(says("Go on.") for _ in said)]
    assert turn(s, "start").words() == "Hello."
    for words in said:
        assert turn(s, "message", words).words() == "Go on."
    assert not script
    return s


def transcript(subject, session, on_disk=False) -> list[dict]:
    """The session's transcript: what is on disk already, and what of the last turn still waits to be written."""
    path = Path(os.environ["TUTOR_DATA_DIR"]) / "subjects" / subject / "sessions" / f"{session}.jsonl"
    waiting_there = [] if on_disk or session not in web.sessions else web.sessions[session]._entries
    return [*(json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()), *waiting_there]


def restarted(session):
    """The server was restarted: nothing of the session is left in its memory."""
    web.sessions.pop(session, None)
    web.session_locks.pop(session, None)
    web.replies.pop(session, None)
    web._held.pop(session, None)


LONG = "This is an answer with enough words in it to be worth a summary at the very end of the session, I would say."
SUMMARY = {"summary": "Worked on accruals.", "next_start": "Deferred revenue", "modules": ["M1"], "weak_spots": [],
           "open_items": []}


def main():
    global web
    serve(mock, PORT, "stand-in")
    from tutor import claude, memory, prompts, server as web, session as S, store
    S.AGAIN_AFTER = (0.05, 0.05)  # (they are seconds, and this test would only sit and wait)
    serve(web.app, APP_PORT, "app")
    subject = store.create_subject("Failures")["id"]
    store.import_topics(subject, [{"section": "P1", "module": "M1 Basics", "topic": "Accrued expenses"}])
    checks = [refusals, broken_off, never_whole, half_a_call, stopping, following, restarting, coming_back, listening_on, notes,
              only_promised, summing_up, closing, written_down]
    only = sys.argv[1:]
    for check in checks:
        if only and check.__name__ not in only:
            continue
        t = time.monotonic()
        check(subject, S=S, store=store, memory=memory, claude=claude, prompts=prompts)
        print(f"  {check.__name__:<14}{time.monotonic() - t:5.1f}s", flush=True)
    print("failures ok")


# ---------------------------------------------------------------------------


def refusals(subject, claude, S, **_):
    """What the learner is told when Claude refuses, and whether trying again is offered."""
    s = begun(subject, LONG)
    before = len(web.sessions[s].messages)
    for step, words, again, theirs in (
            (refused(400, "Your credit balance is too low to access the Anthropic API."), "credits have run out", True, True),
            (refused(402, "There's an issue with your billing.", "billing_error"), "credits have run out", True, True),
            (refused(429, "This request would exceed your spend limit.", "rate_limit_error", "enforced_spend_limit_reached"),
             "spending limit", True, True),
            (refused(400, "You have reached your specified API usage limits. You will regain access on 2027-01-01."),
             "spending limit", True, True),
            (refused(401, "invalid x-api-key", "authentication_error"), "didn't accept the API credentials", True, True),
            (refused(403, "no", "permission_error"), "aren't allowed", True, True),
            (refused(404, "model: claude-opus-5-55", "not_found_error"), "TUTOR_MODEL", True, True),
            (refused(413, "Request exceeds the maximum size", "request_too_large"), "too long", False, False),
            (refused(400, "prompt is too long: 1043210 tokens > 1000000 maximum"), "too long", False, False),
            (refused(429, "slow down", "rate_limit_error"), "too many requests", True, False),
            (refused(529, "Overloaded", "overloaded_error"), "hiccup", True, False),
            (refused(400, "something new"), "couldn't take that request (error 400)", True, False)):
        script[:] = [step]
        why = []
        kept, web.problem = web.problem, lambda e, where="": why.append(claude.problem(e, where)) or why[0]
        try:
            got = turn(s, "message", "What is an accrual?", id="same")
        finally:
            web.problem = kept
        assert got.kinds() == ["error", "done"], got
        assert words in got.error()["message"] and got.error()["retry"] is again and why[0].theirs is theirs, (words, got, why)
        assert not re.search(r"scripted|x-api-key|1043210", got.error()["message"]), "not the API's own words"
    assert len(web.sessions[s].messages) == before + 1, "the same question, sent twelve times, is in the conversation once"
    script[:] = [says("An accrual is one you owe.")]
    assert turn(s, "message", "What is an accrual?", id="same").words() == "An accrual is one you owe."
    assert [m["content"] for m in last_sent() if m["content"] == "What is an accrual?"] == ["What is an accrual?"]
    kinds = [e.get("role") or e.get("event") for e in transcript(subject, s)]
    assert kinds.count("learner") == 3 and kinds.count("tutor") == 3, kinds  # start, LONG and the question; and their answers


def broken_off(subject, S, prompts, **_):
    """The connection to Claude breaks in the middle of a reply: the tutor goes on by itself."""
    s = begun(subject)
    for how in ("cut", "overloaded_error", "quiet"):
        S.STALL_S = 0.4 if how == "quiet" else 120
        # Nothing heard yet: asked again, and the page hears only the reply that came whole.
        script[:] = [broken([], how), says("What does ", "matching mean?")]
        n, cost = len(seen), web.sessions[s].usage["output"]
        got = turn(s, "message", f"Ask me something ({how})")
        assert got.words() == "What does matching mean?" and not got.error(), (how, got)
        assert len(seen) == n + 2 and seen[-1]["messages"] == seen[-2]["messages"], "the same request again"
        # A few words out: they stand, and only the rest is asked for.
        script[:] = [broken([text("Think of rent. ", "You use the room in")], how), says("December, and pay in January.")]
        got = turn(s, "message", f"Give me an example ({how})")
        assert got.words() == "Think of rent. You use the room in December, and pay in January.", (how, got)
        sent = last_sent()
        assert sent[-2] == {"role": "assistant", "content": "Think of rent. You use the room in"}, sent[-2]
        assert sent[-1]["role"] == "user" and sent[-1]["content"] == prompts.BROKEN_OFF_NOTE
        assert web.sessions[s].usage["output"] >= cost + 42 * 2 + 8, "what the broken replies used is counted"
    S.STALL_S = 120
    history = http.get(f"/api/sessions/{s}").json()["history"]
    assert not any(h["text"].startswith("[") for h in history if "text" in h), history
    assert not web.sessions[s].broken_off


def never_whole(subject, S, prompts, **_):
    """It keeps breaking off. The page offers Try again, which asks for what is missing and no more, after a restart too."""
    s = begun(subject)
    script[:] = [broken([])] * 3
    got = turn(s, "message", "What is a liability?")
    assert "keeps breaking off" in got.error()["message"] and got.error()["retry"] and not script, got
    script[:] = [broken([text("Something ")]), broken([text("you ")]), broken([text("owe")])]
    got = turn(s, "message", "What is a liability?", id=got.id, after=got.last + 1)
    assert got.words() == " Something you owe" or got.words() == "Something you owe", got
    assert got.error() and web.sessions[s].broken_off
    for after_restart in (False, True):
        if after_restart:
            script[:] = [broken([text("But")]), broken([text("not")]), broken([text("yet")])]
            got = turn(s, "message", "What about a provision?")
            assert got.words() == "But not yet" and got.error()
            restarted(s)
        script[:] = [says("to someone else.")]
        again = turn(s, "message", "What is a liability?", id=got.id, after=got.last + 1)
        assert last_sent()[-1]["content"] == prompts.BROKEN_OFF_NOTE and not again.error()
        if after_restart:  # the page is told to begin the reply afresh, and gets all of it
            assert again[0] == {"type": "restart"} and again.words() == "But not yet to someone else.", again
        else:
            assert again.words() == " to someone else.", again
        whole = "But not yet to someone else." if after_restart else "Something you owe to someone else."
        assert web.sessions[s].history()[-1]["text"] == whole, "one sentence on the page, however many pieces it came in"


def half_a_call(subject, store, S, **_):
    """What a reply was about to do when it broke off is never done, however whole it looks."""
    s = begun(subject)
    done = {"module": "M1", "topic": "Accrued expenses", "status": "Demonstrated", "evidence": "Explained it unaided",
            "independent": True}
    call = tool("record_progress", done, "toolu_half")
    script[:] = [broken([call], less=1), says("Tell me more.")]  # every word of the call came, but not the end of the reply
    assert turn(s, "message", "It is owed but not paid").words() == "Tell me more."
    topic = store.load_progress(subject)["topics"][0]
    assert topic["status"] == "Not started", topic
    # Cut short by the limit on a reply's length: the tutor is told, and makes the call again.
    script[:] = [calls(call, stop="max_tokens"), calls(tool("record_progress", done, "toolu_whole")), says("Noted.")]
    assert turn(s, "message", "It is owed but not paid yet").words() == "Noted."
    results = [b for m in seen[-2]["messages"] if isinstance(m["content"], list) for b in m["content"]
               if b.get("tool_use_id") == "toolu_half"]
    assert len(results) == 1 and results[0]["is_error"] and "cut off" in results[0]["content"], results
    assert store.load_progress(subject)["topics"][0]["status"] != "Not started"
    # A board that was being drawn when it broke off is taken off the page again.
    board = tool("show_on_board", {"say": "", "title": "Accruals", "content": "# Accruals\n\nOwed, not paid.\n\nMore."}, "toolu_b",
                 pieces=9)
    keep, S.live.DRAFT_EVERY = getattr(S.live, "DRAFT_EVERY", None), 0
    script[:] = [broken([board], less=2), calls(board), says("There.")]
    got = turn(s, "message", "Show me")
    S.live.DRAFT_EVERY = keep
    if "board_draft" in got.kinds():
        assert got.kinds().index("undraft") < got.kinds().index("board"), got.kinds()
    assert got.kinds().count("board") == 1


def stopping(subject, S, store, **_):
    """The learner stops the tutor: at once, wherever it is; what it had said stays said."""
    s = begun(subject)
    stop = lambda t="": http.post(f"/api/sessions/{s}/stop", json={"turn": t}).json()["stopped"]
    assert stop() is False, "nothing is being said"
    # While it thinks.
    waiting(held(says("Never heard.")), says("Yes?"))
    t = InBackground(s, "message", "Explain accruals")
    assert reached.wait(30)
    began = time.monotonic()
    assert stop() and stop() is False, "once is enough"
    got = t.done()
    assert got.kinds()[-3:] == ["stopped", "usage", "done"] and not got.words() and time.monotonic() - began < 5, got
    release.set()
    n = len(seen)
    turn(s, "message", "Explain accruals", id=got.id, after=got.last + 1)
    assert len(seen) == n, "a reply they stopped isn't asked for again"
    assert turn(s, "message", "Sorry, go on").words() == "Yes?"
    assert [m["content"] for m in last_sent()[-2:]] == ["Explain accruals", "Sorry, go on"]
    # In the middle of its words, with a tool call to come.
    waiting(held_after(calls(tool("save_session_summary", SUMMARY), first=[text("An accrual ", "is owed.")]), 7), says("Right."))
    t = InBackground(s, "message", "Tell me")
    assert reached.wait(30)
    wait_until(lambda: web.replies[s].events and any(e and e["type"] == "text" for e in web.replies[s].events), "words are out")
    assert stop(web.replies[s].id)
    got = t.done()
    release.set()
    assert got.words() == "An accrual is owed." and "stopped" in got.kinds() and "wrapped" not in got.kinds(), got
    assert not web.sessions[s].tools.summary_saved
    turn(s, "message", "Thanks", interrupted_after="An accrual is owed.")
    sent = last_sent()
    assert sent[-2] == {"role": "assistant", "content": "An accrual is owed."} and "cut you off" in sent[-1]["content"], sent[-2:]
    assert [e["event"] for e in transcript(subject, s) if "event" in e].count("stopped") == 2
    # Once all it had to say is out and only its board is still being drawn, the board is let finish.
    board = tool("show_on_board", {"say": "Look at the board.", "title": "One", "content": "Owed, not paid."}, "toolu_bb", pieces=40)
    waiting(held_after(calls(board), 36))
    t = InBackground(s, "message", "Show me")
    assert reached.wait(30)
    wait_until(lambda: any(e and e["type"] == "said" for e in web.replies[s].events), "its words are all out")
    assert stop() is False
    release.set()
    got = t.done()
    assert "board" in got.kinds() and "stopped" not in got.kinds(), got.kinds()


def following(subject, S, **_):
    """A page that loses the connection in the middle of a reply goes on where it was; one that is reloaded has it again."""
    s = begun(subject, "First answer")
    waiting(held_after(says("One. ", "Two. ", "Three."), 7))
    n = len(seen)
    first = turn(s, "message", "Count for me", until=lambda e: e["type"] == "text" and "Two" in e["text"])
    assert first.words() == "One. Two. "
    # Reloaded: the state is there at once, although the reply is still being written, with the turn to ask for.
    began = time.monotonic()
    state = http.get(f"/api/sessions/{s}").json()
    assert time.monotonic() - began < 5 and state["busy"]
    assert state["turn"] == {"id": first.id, "kind": "message", "text": "Count for me", "files": [], "replaces": ""}, state["turn"]
    assert [h["text"] for h in state["history"]] == ["Hello.", "First answer", "Go on."], state["history"]
    joined = InBackground(s, "message", "Count for me", id=first.id)
    rest = InBackground(s, "message", "Count for me", id=first.id, after=first.last + 1)
    time.sleep(0.2)
    release.set()
    assert rest.done().words() == "Three." and joined.done().words() == "One. Two. Three."
    assert rest.got.kinds()[-1] == joined.got.kinds()[-1] == "done" and len(seen) == n + 1, "asked once"
    # After it is over it can still be fetched, whole or in part. (Claude is asked once, whatever happens.)
    assert turn(s, "message", "Count for me", id=first.id).words() == "One. Two. Three."
    assert turn(s, "message", "Count for me", id=first.id, after=first.last + 1).words() == "Three."
    assert len(seen) == n + 1
    assert http.get(f"/api/sessions/{s}").json()["turn"] is None
    # A reply nobody will hear is dropped while it waits its turn, and whoever follows it is let go.
    waiting(held(says("A")), says("B"))
    a = InBackground(s, "message", "The first half", id="half")
    assert reached.wait(30)
    b = InBackground(s, "message", "The first half and the second", id="both", replaces="half", added="and the second")
    assert a.done().kinds()[-1] == "done" and b.done().words() == "B"
    release.set()
    assert last_sent()[-1]["content"] == "The first half and the second"


def restarting(subject, S, store, **_):
    """The server is restarted in the middle of a reply. What was said is on disk; the page sends it again and is answered."""
    s = begun(subject)
    waiting(held_after(says("Half an answer, ", "never finished."), 6))
    first = turn(s, "message", "What is deferred revenue?", until=lambda e: e["type"] == "text")
    live = web.sessions[s]
    wait_until(lambda: (store.find_session_state(s) or {}).get("turn") == first.id, "the question is saved")
    in_app(cancelled(s))
    saved = store.find_session_state(s)
    # As the disk was the moment the server died: the question, and nothing of the answer.
    state = {**saved, "messages": saved["messages"][:live.turn_at + 1], "broken_off": False, "answered": False}
    store.save_session_state(subject, s, state)
    restarted(s)
    release.set()
    script[:] = [says("Money received before it is earned.")]
    again = turn(s, "message", "What is deferred revenue?", id=first.id, after=first.last + 1)
    assert again[0] == {"type": "restart"} and again.words() == "Money received before it is earned.", again
    assert [m["content"] for m in last_sent()].count("What is deferred revenue?") == 1, "heard once"
    # ...and when it had been answered in full just before: it is sent again, not asked again.
    n = len(seen)
    restarted(s)
    gone = http.delete(f"/api/subjects/{subject}")
    assert gone.status_code == 409 and "A session is open" in gone.json()["detail"], "it is only on disk now, and open all the same"
    again = turn(s, "message", "What is deferred revenue?", id=first.id, after=2)
    assert again[0] == {"type": "restart"} and again.words() == "Money received before it is earned." and len(seen) == n, again


async def cancelled(session):
    task = web.replies[session].task
    task.cancel()
    await asyncio.wait([task])


def coming_back(subject, S, store, **_):
    """Sessions saved by an earlier version of the app still open, and go on."""
    s = begun(subject, LONG)
    state = store.find_session_state(s)
    for k in ("turn", "turn_at", "broken_off", "closing", "first", "on_one", "board_title", "idle_from", "entries", "viewed",
              "notes", "marks", "given", "unsaved", "stuck"):
        state.pop(k, None)
    store.save_session_state(subject, s, state)
    restarted(s)
    script[:] = [says("Yes, still here.")]
    assert turn(s, "message", "Are you still there?").words() == "Yes, still here."
    assert [h["text"] for h in http.get(f"/api/sessions/{s}").json()["history"]][-2:] == ["Are you still there?", "Yes, still here."]


def listening_on(subject, S, prompts, **_):
    """The tutor chose to keep listening, and nothing more came: it is asked once whether to speak up."""
    s = begun(subject)
    n = len(seen)
    assert "listening" not in turn(s, "quiet", silence=15).kinds() and len(seen) == n, "only after it chose to listen"
    script[:] = [calls(tool("keep_listening", {}))]
    assert "listening" in turn(s, "message", "So the first thing is").kinds()
    active = web.sessions[s].last_active
    before = json.dumps(web.sessions[s]._state()["messages"])
    lines = len(transcript(subject, s))
    script[:] = [calls(tool("keep_listening", {}, "toolu_2"))]
    got = turn(s, "quiet", silence=15)
    assert "listening" in got.kinds() and prompts.SILENCE_NOTE.format(seconds=15) in json.dumps(last_sent(), ensure_ascii=False)
    assert json.dumps(web.sessions[s]._state()["messages"]) == before, "as if it had not been asked"
    assert len(transcript(subject, s)) == lines and web.sessions[s].last_active == active
    script[:] = [says("Take your time. What comes first?")]
    assert turn(s, "quiet", silence=15).words() == "Take your time. What comes first?"
    assert web.sessions[s].last_active == active, "nobody has done anything: the session goes on ageing"
    assert transcript(subject, s)[-2]["event"] == "silence"
    history = web.sessions[s].history()
    assert [h["kind"] for h in history][-2:] == ["learner", "tutor"] and history[-2]["text"] == "So the first thing is", history


def notes(subject, S, prompts, store, memory, **_):
    """What the tutor is told besides the learner's words: the time, that they were away, that a problem drags on."""
    s = begun(subject)
    live = web.sessions[s]

    def told(words, reply="Go on."):
        script[:] = [says(reply)]
        turn(s, "message", words)
        return in_words(last_sent()[-1])

    assert told("One") == "One"
    live.active_s += 11 * 60
    note = told("Two")
    assert note.startswith("[App: 10 minutes into the session") and note.endswith("]\nTwo"), note
    assert re.search(r"\d{1,2}:\d\d [AP]M", note), "with the time of day"
    assert told("Three") == "Three", "once"
    live.idle_from -= 25 * 60
    note = told("Back")
    assert "25 minutes" in note and note.endswith("]\nBack"), note
    assert told("I don't know") == "I don't know"
    assert told("I'm lost").startswith(prompts.STUCK_NOTE)
    assert told("Seven").startswith(prompts.LONG_PROBLEM_NOTE.format(n=S.LONG_PROBLEM)), "seven replies on one problem"
    assert told("Eight") == "Eight", "that too is said once"
    # The next problem starts the count afresh; a new board does, and so does an answer that is logged.
    script[:] = [calls(tool("show_on_board", {"say": "Look.", "title": "Next one", "content": "A new problem."}))]
    turn(s, "message", "Nine")
    assert live.on_one == 0 and live.board_title == "Next one"
    # Something from outside, and brackets in it can't end the note early.
    web.tell_tutor(subject, "a file was added: [draft] notes.pdf")
    assert told("Ten") == "[App: a file was added: (draft) notes.pdf]\nTen"
    said = live.said()
    assert said[-3:] == ["Eight", "Nine", "Ten"] and not any("[" in x for x in said), said
    # None of the tutoring notes in a book club.
    club = store.create_subject("Club", style="discussion")["id"]
    s = begun(club)
    live = web.sessions[s]
    assert [told(f"I'm lost {i}") for i in range(9)] == [f"I'm lost {i}" for i in range(9)]


def only_promised(subject, prompts, store, **_):
    """The tutor says that it will come back to something, and nothing it did will see to that: it hears so, twice at most."""
    s, later = begun(subject), "Nearly. We'll come back to why that is tomorrow."
    note = f"{prompts.PROMISE_NOTE}\n"
    put = lambda tid: tool("schedule_review", {"say": "", "kind": "promise", "ask": "Why is that?"}, tid)

    def told(words, reply, **more):
        script[:] = [reply]
        turn(s, "message", words, **more)
        return in_words(last_sent()[-1])

    assert told("One", calls(put("toolu_p1"), first=[text(later)])) == "One"
    assert told("Two", says(later)) == "Two", "it is on the list"
    assert told("Three", says("Go on."), id="t-three") == note + "Three"
    # They go on talking: the reply is taken back, and the note stands before all of what they say.
    assert told("Three and four", says("Go on."), id="t-four", replaces="t-three", added="and four") == note + "Three and four"
    assert told("Five", says(later)) == "Five"
    restarted(s)
    assert told("Six", says(later)) == note + "Six"
    assert told("Seven", says("We'll come back to it in a minute.")) == "Seven", "twice is enough"
    s = begun(store.create_subject("Reading circle", style="discussion")["id"])
    assert [told(x, says(later)) for x in ("One", "Two")] == ["One", "Two"], "a book club has no review list"


def summing_up(subject, S, prompts, store, **_):
    """"Sum up first": the tutor sums up and saves, the page shows what came of it, and ending then needs nothing more."""
    s = begun(subject, LONG)
    script[:] = [calls(tool("save_session_summary", SUMMARY), first=[text("Today you worked on accruals.")])]
    got = turn(s, "wrap")
    assert prompts.WRAP_UP_NOTE in json.dumps(last_sent()[-1], ensure_ascii=False)
    wrapped = next(e for e in got if e["type"] == "wrapped")
    assert wrapped["recap"]["next"] == "Deferred revenue" and not got[-1]["ended"], wrapped
    n = len(seen)
    got = turn(s, "end")
    assert got.kinds() == ["done"] and got[-1]["ended"] and got[-1]["recap"]["next"] == "Deferred revenue" and len(seen) == n
    # The page that missed that can fetch it again.
    assert turn(s, "end", id=got.id)[-1]["recap"]["next"] == "Deferred revenue"
    assert s not in web.sessions and refusal(s, "message", "hello?").status == 409


def closing(subject, S, store, memory, **_):
    """A session that can't be closed now is closed later, and nothing done in it is lost on the way."""
    delays = []
    kept, web._close_again_in = web._close_again_in, lambda i, seconds: delays.append((i, seconds))
    try:
        # Ended while Claude can't be reached: the page is let go, and the summary is written later.
        s = begun(subject, LONG)
        script[:] = [refused(529, "Overloaded", "overloaded_error")]
        assert turn(s, "end").error()
        out = http.post(f"/api/sessions/{s}/finish", json={}).json()
        assert out["ended"] and out["recap"]["said"] and delays == [(s, S.CLOSE_AGAIN[0])], (out, delays)
        assert "summary is still to be written" in refusal(s, "message", "one more thing").detail
        state = http.get(f"/api/sessions/{s}").json()
        assert state["ended"] and s in memory.open_sessions(subject)
        assert "summary is still to be written" in state["message"], "nobody is told that it has been saved"
        assert not http.get(f"/api/sessions/open?subject_id={subject}").json(), "not offered to carry on"
        # The next session starts although it still can't be; its tutor hears of the notes once they are there.
        script[:] = [refused(529, "Overloaded", "overloaded_error"), says("Hello.")]
        later = new(subject)
        turn(later, "start")
        assert delays[-1] == (s, S.CLOSE_AGAIN[1]) and web.sessions[s].closing["counted"] == 1, (delays, web.sessions[s].closing)
        script[:] = [calls(tool("save_session_summary", SUMMARY))]
        in_app(web._close_session(s, web.IDLE_NOTE))
        assert "ended this session" in json.dumps(last_sent()[-2:]) and not script
        assert s not in web.sessions and s not in memory.open_sessions(subject)
        script[:] = [says("Good.")]
        turn(later, "message", LONG)
        assert "Worked on accruals." in in_words(last_sent()[-1]), last_sent()[-1]

        # No credits is theirs to put right, however long it takes; anything else counts, and after five the app writes the
        # entry itself: what was right and what comes next.
        script[:] = [refused(400, "Your credit balance is too low")] * 7
        for _ in range(7):
            in_app(web._close_session(later, web.IDLE_NOTE))
        assert web.sessions[later].closing["counted"] == 0 and delays[-1][1] == S.CLOSE_AGAIN[-1]
        restarted(later)  # it is known to be waiting after a restart, too
        assert later in web._left_open()
        script[:] = [refused(400, "something new")] * 5
        for _ in range(5):
            in_app(web._close_session(later, web.IDLE_NOTE, only_if_stale=True))
        assert later not in web.sessions and not script
        entry = lambda session: next(e for e in store.load_progress(subject)["log"] if e["session"] == session)
        assert "missing" in entry(later)["summary"], entry(later)
        left = store.load_progress(subject)["left_off"]["next_start"]
        assert "Good." in left and LONG[-50:] in left, left

        # Left for more than two weeks: the same, without a paid request.
        old = begun(subject, LONG)
        web.sessions[old].last_active -= web.OLD_S + 60
        n = len(seen)
        in_app(web._close_session(old, web.IDLE_NOTE, only_if_stale=True))
        assert len(seen) == n and "missing" in entry(old)["summary"] and old not in memory.open_sessions(subject)
    finally:
        web._close_again_in = kept


def written_down(subject, S, store, **_):
    """The transcript: written once the next turn is over, each entry with its own time, without talk that wasn't for the tutor."""
    s = begun(subject)
    waiting(held(says("An answer.")))
    t = InBackground(s, "message", "A question", via="pause", heard=0.5, waited=2.4)
    assert reached.wait(30)
    wait_until(lambda: "A question" in json.dumps((store.find_session_state(s) or {}).get("entries", [])), "it is saved, though")
    time.sleep(1.1)
    release.set()
    t.done()
    assert "A question" not in json.dumps(transcript(subject, s, on_disk=True)), "it may still be taken back"
    asked, answered = transcript(subject, s)[-2:]
    assert (asked["text"], asked["via"], asked["heard"], asked["waited"]) == ("A question", "pause", 0.5, 2.4)
    assert answered["text"] == "An answer." and "waited" not in json.dumps(transcript(subject, s)[:-2]), "not every page sends it"
    assert asked["t"] < answered["t"], "each at its own time"
    script[:] = [calls(tool("pause_session", {"why": "not meant for me"}))]
    got = turn(s, "message", "Mum, I'm on the phone, one second")
    assert "paused" in got.kinds()
    assert "Mum" not in json.dumps(transcript(subject, s)) and "Mum" not in json.dumps(web.sessions[s]._state()["messages"])
    assert "A question" in json.dumps(transcript(subject, s, on_disk=True))
    # The disk refuses for a moment: the session goes on, and the lines are written with the next ones.
    kept = store.append_transcript
    script[:] = [says("Heard."), says("And again.")]

    def full(*_):
        raise OSError(28, "No space left on device")
    store.append_transcript = full
    try:
        assert turn(s, "message", "While the disk is full").words() == "Heard."
    finally:
        store.append_transcript = kept
    turn(s, "message", "And after")
    said = [e["text"] for e in transcript(subject, s) if "text" in e]
    assert said[-4:] == ["While the disk is full", "Heard.", "And after", "And again."], said


if __name__ == "__main__":
    main()
