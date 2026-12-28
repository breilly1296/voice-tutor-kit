"""Learners who do anything at any moment, and a Claude that answers anything, in many sessions. They go on talking before they
have heard the reply, attach files, press Stop or Pause, open the page again, lose the connection; the server is killed and
started again; Claude looks things up, only listens, breaks off, fails, declines. All the while every request has to be one that
Claude takes, with each of the learner's words in it once; and after each reply the page, the server's memory and the disk have
to have the same conversation. (One such thing at a time, spelled out: turns_test.py and failures_test.py.) No real API calls.

    .venv\\Scripts\\python tests\\turns_random_test.py [first number] [sessions] [at once]

A session of the same number does the same things, but not at exactly the same moments: a rare slip may take several runs to
come back.
"""

import asyncio
import collections
import contextlib
import hashlib
import json
import logging
import random
import re
import sys
import threading
import time
import traceback
from pathlib import Path

import failures_test as base
from failures_test import http, in_app, message, refused, serve, text, tool

import anthropic  # noqa: E402 - (after the settings that failures_test makes)
from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse, StreamingResponse  # noqa: E402
from starlette.requests import ClientDisconnect  # noqa: E402

FIRST, SESSIONS, AT_ONCE = [int(x) for x in sys.argv[1:4]] + [1, 28, 4][len(sys.argv[1:4]):]
WORD = re.compile(r"\b[wf]\d+q\d+\b")  # what a learner says, or a file of theirs is called: there is only one of each
SAID = re.compile(r"\br\d+q\d+q\d+\b")  # what the tutor says

learners: dict[str, "Learner"] = {}
problems: list[tuple[int, str]] = []
counts = collections.Counter()
claude = FastAPI()


@claude.post("/v1/messages")
async def messages(request: Request):
    try:
        body = await request.json()
    except ClientDisconnect:  # (stopped before all of it was there)
        return JSONResponse({}, 400)
    learner = learners[re.search(r"Learner-(\d+)-", json.dumps(body["system"]))[1]]
    step = learner.claude(body)
    if "fail" in step:
        return JSONResponse({"type": "error", "error": step["error"]}, step["fail"], headers={"x-should-retry": "false"})
    rnd = random.Random(learner.rnd.random())

    async def stream():
        await asyncio.sleep(rnd.random() ** 3 * 0.12)
        for e in step["events"]:
            if rnd.random() < 0.3:
                await asyncio.sleep(rnd.random() ** 3 * 0.1)
            yield f"event: {e['type']}\ndata: {json.dumps(e)}\n\n"
        if step.get("how") == "cut":
            await asyncio.sleep(0.02)
        elif step.get("how"):
            error = {"type": "error", "error": {"type": step["how"], "message": step["how"]}}
            yield f"event: error\ndata: {json.dumps(error)}\n\n"
    return StreamingResponse(stream(), media_type="text/event-stream")


serve(claude, base.PORT, "stand-in")
from tutor import server as web, session as S, store  # noqa: E402
from tutor.log import log  # noqa: E402

S.AGAIN_AFTER = (0.05, 0.05)
serve(web.app, base.APP_PORT, "app")


class Unexpected(logging.Handler):
    """An error of the app's own is a problem. (Claude's failures are meant to be there, and logged.)"""

    def emit(self, record):
        kind = record.exc_info and record.exc_info[0]
        if kind and not issubclass(kind, (anthropic.APIError, S.BrokenOff)):
            problems.append((0, f"logged: {record.getMessage()} {''.join(traceback.format_exception(*record.exc_info))[-900:]}"))


log.addHandler(Unexpected())
log.propagate = False
writing = collections.Counter()  # by session: threads that are writing something of it (see Learner.kill)


def counted(write):
    def count(subject_id, session_id, *args, **more):
        writing[session_id] += 1
        try:
            return write(subject_id, session_id, *args, **more)
        finally:
            writing[session_id] -= 1
    return count


store.save_session_state, store.append_transcript = counted(store.save_session_state), counted(store.append_transcript)


def digest(*what) -> str:
    return hashlib.sha1(json.dumps(what).encode()).hexdigest()


def tutor_said(history) -> collections.Counter:
    return collections.Counter(x for h in history if h["kind"] == "tutor" for x in SAID.findall(h["text"]))


def learner_said(history) -> collections.Counter:
    return collections.Counter(x for h in history if h["kind"] == "learner"
                               for x in [*WORD.findall(h["text"]), *(Path(f["name"]).stem for f in h.get("files", []))])


# How often Claude does what. words, say, say2, silent: an answer in plain text, in a tool's `say`, in the first of two tools, in
# none. lookup, mixed: with a result it has to read. listen, overheard, a_break: keep_listening, pause_session. cut, cut_call,
# fails, too_long, declines, unreadable, nothing, empty: what goes wrong.
KINDS = {"words": 30, "say": 24, "say2": 8, "silent": 8, "lookup": 10, "mixed": 5, "listen": 15, "overheard": 3, "a_break": 1, "cut": 6,
         "cut_call": 4, "fails": 5, "too_long": 3, "declines": 2, "unreadable": 3, "nothing": 2, "empty": 2}
FAILURES = {500: "api_error", 529: "overloaded_error", 429: "rate_limit_error", 400: "invalid_request_error"}


class Learner:
    """One session: the Claude it has, the page it is on, and what has to be true of it."""

    def __init__(self, number: int):
        self.number, self.rnd, self.n = number, random.Random(number), 0
        learners[str(number)] = self
        self.subject = store.create_subject(f"Learner {number}")["id"]
        store.import_topics(self.subject, [{"section": "P1", "module": "M1 Basics", "topic": "Accrued expenses"}])
        opened = {"subject_id": self.subject, "focus": f"Learner-{number}-", "page": "p"}
        self.session = http.post("/api/sessions", json=opened).json()["session_id"]
        self.log = store.session_log_path(self.subject, self.session)
        self.state = self.log.with_suffix(".state.json")
        self.lock = threading.RLock()
        self.trail: list[str] = []  # what happened, for when something goes wrong
        self.thinking: dict[str, str] = {}  # each thinking block's signature: the conversation it was written in
        # Words that have to be in the conversation, that must not be, and that Claude declined to answer.
        self.must, self.gone, self.declined = set(), set(), set()
        self.said: dict[str, tuple[str, list]] = {}  # the words of each turn that wasn't thrown away, and what its files are called
        self.shown = collections.Counter()  # what the page shows of the tutor's words
        self.turn: Turn | None = None
        self.waiting: dict | None = None  # said while the tutor was still answering
        self.paused = self.ended = self.killing = self.calm = self.look_again = False
        self.lacking: list[tuple[set, list[str]]] = []  # what of their words a request didn't have, and the trail up to it
        self.starts = 0  # of the server

    def note(self, *what) -> None:
        self.trail.append(" ".join(str(x) for x in what))

    def fail(self, what: str) -> None:
        s = web.sessions.get(self.session)
        now = [f"    {i} {m['role']:<9} {json.dumps(S._plain(m['content']))[:150]}" for i, m in enumerate(s.messages)][-9:] if s else []
        problems.append((self.number, "\n      ".join([what, *self.trail[-16:], "in memory now:", *now])))

    # ---------------------------------------------------------------- Claude

    def claude(self, body: dict) -> dict:
        counts["requests"] += 1
        self.check_request(body)
        turn, rnd = self.turn, self.rnd
        if turn and turn.stopped_at and not turn.over and time.monotonic() - turn.stopped_at > 1:
            self.fail(f"{turn.id} was stopped {time.monotonic() - turn.stopped_at:.1f} s ago, and Claude is asked")
        self.n += 1
        n, signature = self.n, f"sig{self.n}"
        self.thinking[signature] = digest(body["system"], body["tools"], body["messages"])
        thinking = {"type": "thinking", "thinking": "", "signature": ""}, [{"type": "signature_delta", "signature": signature}]

        def words(most=4) -> list[str]:
            return [f"r{self.number}q{n}q{i} " for i in range(rnd.randint(1, most))]

        def call(i: int, say: str):
            name = rnd.choice(["log_answer", "log_answer", "schedule_review", "record_progress", "show_on_board", "show_on_board", "remember",
                               "save_session_summary"])
            given = {
                "log_answer": {"set": "MCQ", "question": f"Q{n}{i}", "correct": rnd.random() < 0.5, "reason": "sound"},
                "schedule_review": {"kind": "question", "ask": f"Thing number {n * 7919 % 1000} about {n}?"},
                "record_progress": {"module": "M1 Basics", "topic": "Accrued expenses", "status": "In progress", "evidence": "x",
                                    "learner_words": "", "independent": False},
                "show_on_board": {"mode": rnd.choice(["replace", "replace", "append"]), "title": f"Board {n}{i}", "content": f"Line {n}.{i}"},
                "remember": {"note": f"Note {n}"}, "save_session_summary": {"summary": f"S{n}", "next_start": f"N{n}"}}[name]
            return tool(name, {"say": say, **given}, f"toolu_{self.number}_{n}_{i}", pieces=rnd.randint(1, 5))

        def look_up(i=0):
            return tool("search_materials", {"query": "accrual"}, f"toolu_{self.number}_{n}_{i}")

        def whole(*blocks, stop="tool_use"):
            return {"events": message([thinking, *blocks], stop)}

        # Once it has only listened, it often does so again, and then finds that none of it was meant for it.
        odds = {**KINDS, "listen": 80, "overheard": 60} if S.LISTENING in json.dumps(body["messages"][-1]) else KINDS
        kind = "words" if self.calm else rnd.choices([*odds], [*odds.values()])[0]
        self.note(f"   Claude #{n}: {kind}")
        lost = {"how": rnd.choice(["cut", "overloaded_error"])}
        match kind:
            case "words":
                return whole(text(*words()), stop="end_turn")
            case "say":
                return whole(call(0, "".join(words())))
            case "say2":
                return whole(call(0, "".join(words())), call(1, ""))
            case "silent":
                return whole(call(0, ""))
            case "lookup":
                return whole(*([text(*words(1))] if rnd.random() < 0.5 else []), look_up())
            case "mixed":
                return whole(call(0, "".join(words())), look_up(1))
            case "listen":
                return whole(tool("keep_listening", {}, f"toolu_{self.number}_{n}_0"))
            case "overheard" | "a_break":
                given = {"why": "not meant for me" if kind == "overheard" else "taking a break"}
                if rnd.random() < 0.8:
                    given["messages"] = rnd.randint(1, 5)
                return whole(tool("pause_session", given, f"toolu_{self.number}_{n}_0"))
            case "cut":
                return {"events": message([thinking, *([text(*words())] if rnd.random() < 0.7 else [])])[:-2], **lost}
            case "cut_call":
                return {"events": message([thinking, call(0, "".join(words()))])[:-2 - rnd.randint(1, 3)], **lost}
            case "fails":
                status = rnd.choice([*FAILURES])
                return refused(status, "scripted", FAILURES[status])
            case "too_long":
                return whole(call(0, "".join(words())), stop="max_tokens")
            case "declines":
                self.declined |= set(WORD.findall(json.dumps(body["messages"][-1])))  # (a page opened just then doesn't hear of it)
                return whole(*([text(*words(1))] if rnd.random() < 0.5 else []), stop="refusal")
            case "unreadable":
                start, pieces = call(0, "".join(words()))
                given = "".join(p["partial_json"] for p in pieces)
                return whole((start, [{"type": "input_json_delta", "partial_json": given[:-1] + ", nope]"}]))
            case "nothing":
                return whole(stop="end_turn")
        return whole(text(""), stop="end_turn")

    def check_request(self, body: dict) -> None:
        """Whether Claude would take it, and whether it has what they said."""
        sent, heard, calls = body["messages"], collections.Counter(), []

        def wrong(what: str, i: int | None = None) -> None:
            self.fail(f"A request {what}" + ("" if i is None else f", at {i}: {json.dumps(sent[max(0, i - 1):i + 2])[:900]}"))

        if sent[0]["role"] != "user":
            wrong(f"begins with {sent[0]['role']}", 0)
        if sent[-1]["role"] == "assistant":
            wrong("ends with the tutor's words", len(sent) - 1)
        for i, m in enumerate(sent):
            blocks = [{"type": "text", "text": m["content"]}] if isinstance(m["content"], str) else m["content"]
            kinds = [b.get("type") for b in blocks]
            if not set(kinds) - {"thinking", "redacted_thinking"}:
                wrong("has a message with nothing in it", i)
            if any(b.get("type") == "text" and not b["text"].strip() for b in blocks):
                wrong("has an empty text", i)
            results = [b["tool_use_id"] for b in blocks if b.get("type") == "tool_result"]
            if calls and (m["role"] != "user" or sorted(results) != sorted(calls)):
                wrong(f"has the calls {calls} without their results", i)
            if results and (not calls or kinds[:len(results)] != ["tool_result"] * len(results)):
                wrong("has results without calls, or after something else", i)
            calls = [b["id"] for b in blocks if b.get("type") == "tool_use"] if m["role"] == "assistant" else []
            before, after = (sent[j]["role"] if 0 <= j < len(sent) else "" for j in (i - 1, i + 1))
            if m["role"] == "system" and (before != "user" or after not in ("assistant", "")):
                wrong("has a system message out of place", i)
            if m["role"] == "assistant":
                if before == "assistant":
                    wrong("has two replies in a row", i)
                for b in blocks:
                    if b.get("type") == "thinking" and self.thinking.get(b["signature"]) != digest(body["system"], body["tools"], sent[:i]):
                        wrong("has thinking after another conversation than it was written in", i)
            if m["role"] == "user":
                heard.update(w for b in blocks if b.get("type") == "text" for w in WORD.findall(b["text"]))
        if calls:
            wrong(f"ends with the calls {calls}, without their results", len(sent) - 1)
        twice, overheard = [w for w, k in heard.items() if k > 1], sorted(self.gone & set(heard))
        if twice or overheard:
            wrong(f"has these of the learner's words twice: {twice}, and these weren't meant for it: {overheard}")
        if missing := self.must - set(heard):  # (thrown away, maybe: the page only hears of that with this very reply)
            self.lacking.append((missing, self.trail[-16:]))

    def check_lacking(self) -> None:
        """Whether what a request didn't have was thrown away, now that the page has the reply."""
        for missing, trail in self.lacking:
            if missing & self.must:
                self.fail("\n      ".join([f"A request lacked {sorted(missing & self.must)} of the learner's words, after", *trail, "and since then:"]))
        self.lacking = []

    # ---------------------------------------------------------------- the page (web/js/turns.js)

    def run(self, kind: str, words: str = "", files=(), **more) -> None:
        if self.turn:
            self.turn.sent.wait(30)  # messages arrive in the order they are sent
        t = self.turn = Turn(self, kind, words, list(files), **more)
        self.said[t.id] = words, t.named
        self.note(f"page: {kind} {t.id} {words!r}", f"replaces {t.replaces}" if t.replaces else "", f"{len(t.files)} files" if t.files else "")
        t.follow()

    def new_word(self, kind: str) -> str:
        self.n += 1
        return f"{kind}{self.number}q{self.n}"

    def say(self) -> None:
        words, files, named = f"{self.new_word('w')} hm", [], []
        if self.rnd.random() < 0.12:
            named = [self.new_word("f")]
            r = http.post(f"/api/sessions/{self.session}/files", files={"files": (f"{named[0]}.txt", b"in a file", "text/plain")})
            files = [r.json()["files"][0]["id"]]
            if self.rnd.random() < 0.3:
                words = ""
        if self.paused:
            self.pause(False)
        t = self.turn
        unheard = t is not None and not t.heard
        if unheard and t.kind in ("message", "quiet"):
            self.go_on(t, words, files, named)
        elif t is None or t.over:
            self.run("message", words, files, overlapped=unheard, named=named, cut="…" if self.rnd.random() < 0.1 else "")
        else:
            if not unheard:
                self.stop()
            w = self.waiting = self.waiting or {"words": "", "files": [], "named": [], "overlapped": unheard}
            w.update(words=f"{w['words']} {words}".strip(), files=w["files"] + files, named=w["named"] + named,
                     overlapped=w["overlapped"] and unheard)

    def go_on(self, t: "Turn", words: str, files: list, named: list) -> None:
        """They hadn't heard the reply yet: it is taken back, and all they have said is sent again."""
        with self.lock:
            t.aside = True
            self.shown.subtract(t.shown)
        more = {"replaces": f"{t.id} {t.replaces}".strip(), "added": words, "overlapped": t.overlapped}
        if t.kind == "message":
            self.run("message", f"{t.words} {words}".strip(), [*t.files, *files], named=[*t.named, *named], **more)
        else:
            self.run("message", words, files, named=named, **more)

    def send_waiting(self) -> None:
        w, self.waiting = self.waiting, None
        self.run("message", w["words"], w["files"], overlapped=w["overlapped"], named=w["named"])

    def stop(self) -> None:
        t = self.turn
        if t.over or t.kind == "end" or t.stopping:
            return
        t.stopping = True
        done = http.post(f"/api/sessions/{self.session}/stop", json={"turn": t.id, "page": "p"}).json()
        if done["stopped"]:
            t.stopped_at = time.monotonic()
        self.note("page: stop", t.id, done)

    def pause(self, on: bool) -> None:
        self.paused = on
        http.post(f"/api/sessions/{self.session}/pause", json={"paused": on, "page": "p"}).raise_for_status()
        self.note("page: pause" if on else "page: resume")

    def reply_over(self, t: "Turn") -> None:
        t.dealt_with = True
        self.paused = self.paused or "paused" in t.events
        if not t.reply.strip():
            t.heard = not t.stopping or "paused" in t.events
        elif self.paused:
            t.heard = True
        t.heard = t.heard or bool(t.failure)
        self.note(f"page: {t.id} is over", f"and failed: {t.failure}" if t.failure else "",
                  [e for e in t.events if e in ("listening", "paused", "restart", "wrapped")])
        mine = set(WORD.findall(t.words)) | set(t.named)
        if t.why == "not meant for me":
            self.look_again = True
            self.thrown_away(t.gone, t.kept)
        elif t.declined:
            self.look_again = True
            self.must -= mine
            self.declined |= mine
        elif not t.failure:
            self.must |= mine
        self.check_lacking()
        if t.ended:
            self.ended = True
            return
        if not t.failure:
            self.compare(t)
        if self.waiting and not self.paused:
            self.send_waiting()

    def thrown_away(self, turns: list[str], kept: str | None) -> None:
        """What was said in these turns wasn't meant for Claude, all but what it had answered before the rest came."""
        theirs = [self.said.pop(turn) for turn in turns if turn in self.said]
        counts["thrown away"] += len(theirs)
        gone = {w for words, named in theirs for w in (*WORD.findall(words), *named)}
        if kept is not None:
            gone -= {*WORD.findall(kept), *(name for words, named in self.said.values() if words == kept for name in named)}
        self.must -= gone
        self.gone |= gone

    def reload(self) -> None:
        """The page is opened again: it shows the conversation, and follows the reply that is being written."""
        old, self.waiting = self.turn, None
        old.sent.wait(30)
        with old.sending, self.lock:
            old.aside = True
        now = http.get(f"/api/sessions/{self.session}?page=p").json()
        self.note("page: opened again", now["turn"]["id"] if now["turn"] else "")
        self.paused, self.shown = now["clock"]["paused"], tutor_said(now["history"])
        if now["ended"]:
            self.ended = True
        elif t := now["turn"]:
            named = [Path(f["name"]).stem for f in t["files"]]  # (what the page before sent last may not have got away)
            self.run(t["kind"], t["text"], [f["id"] for f in t["files"]], id=t["id"], named=named, replaces=t.get("replaces") or "")
        else:
            self.turn = None

    # ---------------------------------------------------------------- the server is killed

    def kill(self) -> None:
        """What is on disk is what was there at that moment, and the session is read from there again."""
        if self.turn:
            self.turn.sent.wait(30)
            self.turn.stopped_at = None
        self.killing, self.starts = True, self.starts + 1
        time.sleep(0.01)

        async def end():
            with store._lock:
                kept = self.state.read_bytes(), self.log.read_bytes()
            s = web.sessions.get(self.session)
            if s is not None:
                async def nothing(*_, **__):
                    pass
                s._save = s._log = nothing
                s._save_meanwhile = lambda: None
            while s is not None:
                frames = {t: getattr(t.get_coro(), "cr_frame", None) for t in asyncio.all_tasks() - {asyncio.current_task()}}
                own = [t for t, frame in frames.items() if t is s._saving or (frame and frame.f_locals.get("s") is s)]
                for t in own:
                    t.cancel()
                if own:
                    await asyncio.wait(own)
                elif not writing[self.session]:
                    break
                await asyncio.sleep(0.001)
            with store._lock:
                self.state.write_bytes(kept[0])
                self.log.write_bytes(kept[1])
            for of_sessions in (web.sessions, web.session_locks, web.replies, web._held):
                of_sessions.pop(self.session, None)
        in_app(end())
        self.note("the server was killed, and started again")
        self.killing = False

    # ---------------------------------------------------------------- what has to be true

    def compare(self, t: "Turn") -> None:
        """Nothing is on its way: do the page, the server's memory and the disk agree?"""
        s, lock = web.sessions.get(self.session), web.session_locks.get(self.session)
        if s is None or (lock and lock.locked()):
            return
        now = http.get(f"/api/sessions/{self.session}?page=p").json()
        if self.look_again:  # what was taken away after it was shown
            self.look_again, self.shown = False, tutor_said(now["history"])
            return
        counts["compared"] += 1
        if self.turn is t and tutor_said(now["history"]) != +self.shown:
            here, there = +self.shown, tutor_said(now["history"])
            self.fail(f"After {t.id} only the page has {[*(here - there)]} of the tutor's, and only the conversation {[*(there - here)]}")
            self.shown = there
        said = collections.Counter(
            w for m in s.messages if m["role"] == "user" for b in S._blocks(m)
            for w in (WORD.findall(b["text"]) if b.get("type") == "text" else [Path(b["name"]).stem] if b.get("type") == "attachment" else []))
        if said != learner_said(now["history"]):
            self.fail(f"After {t.id} the conversation has {[*said]} of the learner's, and the page would show {[*learner_said(now['history'])]}")
        plain = [b for m in s.messages if isinstance(m["content"], list) for b in S._plain(m["content"])]
        name = {b["id"]: b["name"] for b in plain if b.get("type") == "tool_use"}
        logged = sum(b.get("type") == "tool_result" and not b.get("is_error") and name[b["tool_use_id"]] == "log_answer" for b in plain)
        if logged != now["tally"]["total"]:
            self.fail(f"After {t.id} {logged} answers were logged in the conversation, and {now['tally']['total']} are counted")
        if S._on_show(s.messages) != s.tools.whiteboard:
            self.fail(f"After {t.id} the whiteboard isn't the conversation's: {s.tools.whiteboard} / {S._on_show(s.messages)}")
        for _ in range(500):
            with contextlib.suppress(OSError, ValueError):  # (just being written)
                disk, memory = json.loads(self.state.read_text("utf-8")), json.loads(json.dumps(s._state(), ensure_ascii=False))
                differ = [k for k in memory if memory[k] != disk.get(k) and k not in ("last_active", "notes")]
                if not differ or self.turn is not t:
                    return
            time.sleep(0.02)
        self.fail(f"After {t.id} the disk has another {', '.join(differ)} than the memory")

    def check_end(self) -> None:
        s, progress, lines = S.TutorSession.restore(self.session), store.load_progress(self.subject), store.read_lines(self.log)
        if not s.ended or s._entries:
            self.fail(f"On disk it hasn't ended ({s.ended}), or something is still to be written: {s._entries}")
        if progress.get("open"):
            self.fail(f"The subject has it as open: {progress['open']}")
        if len(s.said()) > 1 and not any(e["session"] == self.session for e in progress["log"]):
            self.fail(f"It isn't among the sessions of the subject: {s.said()}")
        said, kept = learner_said(s.history()), learner_said(S._from_transcript(lines))
        for word in self.declined - set(said):  # out of the conversation, but it was said
            kept.pop(word, None)
        if said != kept:
            self.fail(f"The transcript lacks {[*(said - kept)]}, and has {[*(kept - said)]} that the conversation hasn't")
        if overheard := self.gone & set(WORD.findall(json.dumps(lines))):
            self.fail(f"The transcript has what wasn't meant for the tutor: {overheard}")

    # ---------------------------------------------------------------- a session

    def live(self) -> None:
        self.run("start")
        rnd = self.rnd
        for _ in range(rnd.randint(20, 120)):
            t = self.turn
            if t and t.over and not t.dealt_with:
                self.reply_over(t)
                continue
            if self.ended:
                return
            if not t or t.over:
                does = {"say": 50, "wait": 10, "hear": 15, "pause": 0 if self.paused else 4, "resume": 20 if self.paused else 0, "wrap": 2,
                        "kill": 2, "reload": 3 if t else 0, "try again": 60 if t and t.failure and t.retry else 0,
                        "say nothing": 40 if t and "listening" in t.events and not self.paused else 0, "end": 1}
            else:
                does = {"say": 9, "wait": 60, "hear": 10, "stop": 6, "pause": 0 if self.paused else 3, "kill": 2, "reload": 2, "lose": 4}
            match rnd.choices([*does], [*does.values()])[0]:
                case "say":
                    self.say()
                case "wait":
                    time.sleep(rnd.random() ** 2 * 0.15)
                case "hear" if t and t.reply:
                    t.heard = True
                case "stop":
                    self.stop()
                case "pause":
                    self.pause(True)
                case "resume":
                    self.pause(False)
                    if self.waiting and self.turn.over:
                        self.send_waiting()
                case "try again":
                    self.note("page: try again", t.id)
                    t.follow()
                case "say nothing":
                    self.run("quiet", silence=10)
                case "wrap":
                    self.run("wrap")
                case "kill":
                    self.kill()
                case "reload":
                    self.reload()
                case "lose":
                    t.lose = True
                case "end":
                    break
        until = time.monotonic() + 60
        while (t := self.turn) and not t.dealt_with:  # it comes to rest
            if t.over:
                self.reply_over(t)
            elif time.monotonic() > until:
                self.fail(f"{t.id} never ends")
                return
            time.sleep(0.01)
        if self.ended:
            return
        self.calm = rnd.random() < 0.7
        self.run("end")
        for _ in range(5):
            self.turn.thread.join(60)
            if self.turn.ended or not self.turn.failure:
                break
            self.calm = True
            self.turn.follow()
        if self.turn.ended:
            self.check_end()
        else:
            self.fail(f"End didn't end it: {self.turn.events} {self.turn.failure}")


class Turn:
    """What the page sends, and the reply to it, followed on a thread of its own: over a lost connection, and a killed server."""

    def __init__(self, learner: Learner, kind: str, words: str, files: list, id="", overlapped=False, replaces="", added="", named=(),
                 silence=0, cut=""):
        learner.n += 1
        self.learner, self.kind, self.words, self.files = learner, kind, words, files
        self.id, self.replaces, self.added = id or f"t{learner.number}q{learner.n}", replaces, added
        self.named = list(named)  # what the files are called
        self.overlapped, self.silence, self.cut = overlapped, silence, cut
        self.had, self.reply, self.events, self.shown, self.why = 0, "", [], collections.Counter(), ""
        self.heard = self.aside = self.lose = self.declined = self.ended = False
        self.sending = threading.Semaphore()

    def follow(self) -> None:
        self.over = self.stopping = self.dealt_with = False
        self.failure, self.retry, self.stopped_at, self.sent = "", True, None, threading.Event()
        self.thread = threading.Thread(target=self._follow, daemon=True)
        self.thread.start()

    def _follow(self) -> None:
        learner, starts = self.learner, -1
        if learner.rnd.random() < 0.1:  # it is slow to get away, and never does if they go on talking first
            self.sent.set()
            time.sleep(0.3)
        for _ in range(1000):
            while learner.killing:
                time.sleep(0.005)
            with self.sending:
                if self.aside:
                    return
                starts = learner.starts
                asked = http.stream("POST", f"/api/sessions/{learner.session}/turn", json={
                    "kind": self.kind, "text": self.words, "files": self.files, "id": self.id, "after": self.had, "page": "p", "via": "pause",
                    "interrupted_after": self.cut, "overlapped": self.overlapped, "replaces": self.replaces, "added": self.added,
                    "silence": self.silence})
                reply = asked.__enter__()
                self.sent.set()
            try:
                if reply.status_code != 200:
                    reply.read()
                    self.failure = reply.text[:200]
                    learner.fail(f"{self.id} was refused: {reply.status_code} {self.failure}")
                    self.over = True
                    return
                number = -1
                for line in reply.iter_lines():
                    if self.aside:
                        return
                    if learner.killing or learner.starts != starts or self.lose:
                        break
                    if line.startswith("id: "):
                        number = int(line[4:])
                    elif line.startswith("data: "):
                        with learner.lock:
                            if self.aside:
                                return
                            if learner.starts != starts:
                                break
                            self._take(number, json.loads(line[6:]))
                        if self.over:
                            return
            except Exception as e:  # noqa: BLE001
                learner.fail(f"{self.id}: {type(e).__name__} {e}")
                self.failure, self.over = str(e), True
                return
            finally:
                asked.__exit__(None, None, None)
            self.lose = False
            time.sleep(0.01)
        learner.fail(f"{self.id} never ends")

    def _take(self, number: int, e: dict) -> None:
        if number < self.had and e["type"] != "restart":
            self.learner.fail(f"{self.id} gets event {number} again, and has had {self.had}: {e}")
        self.had = number + 1
        self.events.append(e["type"])
        if e["type"] == "restart":  # all of it comes anew
            self.learner.shown.subtract(self.shown)
            self.shown.clear()
            self.reply, self.events, self.declined, self.why = "", ["restart"], False, ""
        elif e["type"] == "text":
            self.reply += e["text"]
            self.learner.shown.subtract(self.shown)
            self.shown = collections.Counter(SAID.findall(self.reply))
            self.learner.shown.update(self.shown)
            self.declined = self.declined or "I can't help with that one" in e["text"]
        elif e["type"] == "error":
            self.failure, self.retry = e["message"], e.get("retry") is not False
        elif e["type"] == "paused":
            self.why, self.gone, self.kept = e["why"], e["gone"], e["kept"]
        elif e["type"] == "gone":
            self.learner.thrown_away(e["gone"], e["kept"])
        elif e["type"] == "done":
            self.ended, self.over = e["ended"], True


def one_after_another(numbers) -> None:
    for number in numbers:
        if time.monotonic() > until:
            counts["left out"] += 1
            continue
        try:
            Learner(number).live()
            counts["sessions"] += 1
        except Exception:  # noqa: BLE001
            problems.append((number, "The test itself: " + traceback.format_exc()[-1500:]))


until = time.monotonic() + 200  # (on a computer with a lot to do)
threads = [threading.Thread(target=one_after_another, args=(range(FIRST + i, FIRST + SESSIONS, AT_ONCE),), daemon=True) for i in range(AT_ONCE)]
for thread in threads:
    thread.start()
for thread in threads:
    thread.join(270)
for number, what in problems[:6]:
    print(f"\n--- session {number}: {what[:3800]}")
if problems:
    sys.exit(f"\n{len(problems)} problems")
assert counts["sessions"] > SESSIONS / 3 and counts["compared"] > 3 * counts["sessions"], counts
print(f"{counts['sessions']} sessions with {counts['requests']} requests to Claude, compared {counts['compared']} times; "
      f"{counts['thrown away']} messages were thrown away"
      + (f" ({counts['left out']} left out, for want of time)" if counts["left out"] else ""))
print("random turns ok")
