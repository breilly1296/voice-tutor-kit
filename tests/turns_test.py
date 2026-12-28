"""What a turn does to the one before it, and what is left of it when something comes in between: the learner goes on talking
before they have heard the reply, twice, or with a file; they press Stop or Pause early; what was heard wasn't meant for the
tutor; Claude declines; the server is killed in the middle, or the page reloaded.

The app and the scripted stand-in for Claude are those of failures_test.py. No real API calls.

    .venv\\Scripts\\python tests\\turns_test.py [names of checks]
"""

import asyncio
import json
import os
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import failures_test as base
from failures_test import (LONG, THINKING, InBackground, begun, broken, calls, held, held_after, http, in_app, in_words, last_sent, message,
                           reached, refused, release, restarted, says, script, seen, serve, text, tool, transcript, turn, wait_until, waiting)

base.serve(base.mock, base.PORT, "stand-in")
from tutor import attachments, materials, memory, plan, server as web, session as S, store  # noqa: E402

S.AGAIN_AFTER = (0.05, 0.05)
base.web = web
serve(web.app, base.APP_PORT, "app")

NOTE = {"say": "", "kind": "question", "ask": "What is an accrual?"}


def noting(say="", tid="toolu_a"):
    """A reply that puts something on the review list: it stands, whatever comes after it."""
    return calls(tool("schedule_review", {**NOTE, "say": say}, tid))


def attach(session, name, data):
    r = http.post(f"/api/sessions/{session}/files", files={"files": (name, data, "text/plain")})
    assert r.status_code == 200, r.text
    return r.json()["files"][0]["id"]


def said(session):
    """The learner's messages as Claude gets them, without the app's notes."""
    return web.sessions[session].said()


def written(subject, session):
    """What they said, as the transcript has it."""
    return [e["text"] for e in transcript(subject, session) if e.get("role") == "learner" and e.get("text")]


def killed(subject, session, meanwhile):
    """The server is killed while `meanwhile` (the rest of a reply) is still to come, and started again: what is on disk is what
    was there at that moment."""
    path = store.session_log_path(subject, session).with_suffix(".state.json")
    wait_until(lambda: web.sessions[session]._saving is None or web.sessions[session]._saving.done(), "it is saved")
    kept = path.read_bytes()
    release.set()
    meanwhile.done()
    restarted(session)
    path.write_bytes(kept)


# What they say in three pieces: each time the page sends all of it so far.
first, second, third = "One an accrual is", "One an accrual is two money owed", "One an accrual is two money owed three by the end"

# ---------------------------------------------------------------------------


def going_on_twice(subject):
    """An answer in three pieces. The reply to the first has recorded something, so it stands: they get it with the last."""
    s = begun(subject, LONG)
    waiting(noting(), held(says("Think of the rent.")), says("Right."))
    a = InBackground(s, "message", first, id="c1", via="pause")
    assert reached.wait(10)
    b = InBackground(s, "message", second, id="c2", replaces="c1", added="two money owed")
    wait_until(lambda: web.replies[s].id == "c2", "the second waits")
    c = InBackground(s, "message", third, id="c3", replaces="c2 c1", added="three by the end")
    wait_until(lambda: web.replies[s].id == "c3", "the third waits")
    release.set()
    got = c.done()
    a.done(), b.done()
    assert got.words() == "Think of the rent.\n\nRight.", got
    assert said(s) == [LONG, first, "two money owed three by the end"], said(s)
    assert "hear that reply in full" in base.in_words(last_sent()[-1]), last_sent()[-1]

    # The same when that reply was complete, and the second message had begun to be answered.
    s = begun(subject, LONG)
    script[:] = [noting("When is the rent owed?")]
    turn(s, "message", first, id="d1", via="pause")
    waiting(held_after(says("So you owe it."), 3))
    b = InBackground(s, "message", second, id="d2", replaces="d1", added="two money owed")
    assert reached.wait(10)
    script[:] = [says("Right.")]
    c = InBackground(s, "message", third, id="d3", replaces="d2 d1", added="three by the end")
    got = c.done()
    release.set()
    b.done()
    assert got.words() == "When is the rent owed?\n\nRight.", got
    assert said(s) == [LONG, first, "two money owed three by the end"], said(s)

    # Something else came in between: what was heard long ago isn't said again.
    script[:] = [calls(tool("keep_listening", {}))]
    turn(s, "message", "Hm, let me see.")
    script[:] = [noting("Take your time with it.", "toolu_q")]
    turn(s, "quiet", silence=15, id="d5")
    script[:] = [says("Good.")]
    got = turn(s, "message", "It is a liability.", id="d6", replaces="d5", added="It is a liability.")
    assert got.words() == "Take your time with it.\n\nGood.", got

    # The tutor had nothing to say to the second message, and nothing comes of a look at the silence after it: what stood still does.
    s = begun(subject, LONG)
    script[:] = [noting("When is the rent owed?")]
    turn(s, "message", first, id="h1", via="pause")
    script[:] = [says("")]
    turn(s, "message", second, id="h2", replaces="h1", added="two money owed")
    turn(s, "quiet", silence=15, id="h3")
    assert web.sessions[s]._stands == S.TutorSession.restore(s)._stands != None, web.sessions[s]._stands  # noqa: E711
    script[:] = [says("Right.")]
    turn(s, "message", third, id="h4", replaces="h2 h1", added="three by the end")
    assert said(s) == [LONG, first, "two money owed three by the end"], said(s)


def going_on_with_a_file(subject):
    """What they add to a message whose reply stands can be a file, with words or without."""
    for words in ("Here is my working.", ""):
        s = begun(subject, LONG)
        f = attach(s, "work.txt", b"my own working: 5 + 5 = 11")
        waiting(noting(), held(says("Now the next one.")), says("Look at your last line."))
        a = InBackground(s, "message", "An accrual is money owed.", id="b1", via="pause")
        assert reached.wait(10)
        b = InBackground(s, "message", f"An accrual is money owed. {words}".strip(), id="b2", replaces="b1", added=words, files=[f])
        wait_until(lambda: web.replies[s].id == "b2", "the second waits")
        release.set()
        got = b.done()
        a.done()
        assert got.words() == "Now the next one.\n\nLook at your last line.", got
        assert "5 + 5 = 11" in json.dumps(last_sent()), last_sent()[-1]
        shown = [h for h in http.get(f"/api/sessions/{s}").json()["history"] if h["kind"] == "learner"][-1]
        assert (shown["text"], [x["name"] for x in shown["files"]]) == (words, ["work.txt"]), shown


def dropped_while_taken_in(subject):
    """They go on while the file they sent with it is still being read: what the tutor was to be told goes with what is answered
    then, and being stuck counts once."""
    s = begun(subject, LONG)
    bill = attach(s, "bill.txt", b"Rent for December: 900")
    web.sessions[s].tell("they have added Chapter 4 to the materials")
    real, reading = attachments.load, threading.Event()

    def slow(*a):  # (on the hosted app each attached file is a trip to the bucket)
        reading.set()
        time.sleep(.5)
        return real(*a)
    attachments.load = slow
    try:
        script[:] = [says("Look at the date.")]
        a = InBackground(s, "message", "I'm not sure", id="f1", files=[bill])
        assert reading.wait(10)
        got = turn(s, "message", "I'm not sure about this", id="f2", files=[bill], replaces="f1")
        a.done()
    finally:
        attachments.load = real
    assert got.words() == "Look at the date." and said(s)[-1] == "I'm not sure about this", (got, said(s))
    assert "Chapter 4" in base.in_words(last_sent()[-1]) and web.sessions[s].stuck == 1, last_sent()[-1]


def misquoted_twice(subject):
    """A reply that quotes a line wrongly is dropped because they go on talking, and the next one quotes it the same way: the
    tutor is told of it again, since the first time went with the reply."""
    store.save_material_record(subject, materials.build_record("book", "The Keeper.txt", ["The buyer came by boat and gave no name."]))
    s = begun(subject, LONG)
    quote = calls(tool("show_on_board", {"say": "Look.", "content": "```passage The Keeper\nThe buyer came by train and gave no name.\n```"}))
    waiting(quote, held(says("Now it is right.")))
    a = InBackground(s, "message", first, id="q1", via="pause")
    assert reached.wait(10) and "You wrote" in json.dumps(last_sent()[-1]), last_sent()[-1]
    script[:] = [quote, says("Now it is right.")]
    turn(s, "message", second, id="q2", replaces="q1", added="two money owed")
    release.set()
    a.done()
    assert said(s) == [LONG, second] and "You wrote" in json.dumps(last_sent()[-1]), last_sent()[-1]


def quoted_from_their_file(subject):
    """Nobody can look up here what stands in a file they sent: a line of it on the board isn't called wrong."""
    store.save_material_record(subject, materials.build_record("book", "The Keeper.txt", ["The buyer came by boat and gave no name."]))
    s = begun(subject, LONG)
    line = "The ferry was late again, and nobody on the quay had noticed."
    script[:] = [calls(tool("show_on_board", {"say": "This one stays with me.", "content": f"```passage Your draft\n{line}\n```"}))]
    turn(s, "message", "Here is my draft.", files=[attach(s, "draft.txt", line.encode())])
    told = web.sessions[s].messages[-1]["content"][0]["content"]
    assert told == "The board now shows it.", told


def ticked_off_first(subject):
    """A reply ticks an item off and records what they showed, in that order: it isn't told that nothing was recorded. What it
    looks up of the plan in the same reply comes after the tick."""
    module = {"code": "M1", "title": "Basics", "videos": 1, "video_min": 10, "mcqs": 5, "mcq_min": 10}
    store._write(plan.course_path(subject), {"provider": "Bookkeeping Basics", "units": [{"code": "P1", "title": "The books", "modules": [module]}]})
    plan.build(subject, (plan.study_date() + timedelta(days=30)).isoformat(), 60, 60)
    s = begun(subject, LONG)
    showed = {"say": "", "module": "M1 Basics", "topic": "Accrued expenses", "status": "Practised with support", "evidence": "Said when.",
              "learner_words": LONG, "independent": False}
    script[:] = [calls(tool("complete_plan_task", {"task_id": "M1-teachback"}, "toolu_a"), tool("record_progress", showed, "toolu_b")),
                 says("On we go.")]
    turn(s, "message", "That is all of it")
    assert "is ticked off" in json.dumps(last_sent()[-1]) and "Not ticked off" not in json.dumps(last_sent()[-1]), last_sent()[-1]
    script[:] = [calls(tool("complete_plan_task", {"task_id": "M1-videos"}, "toolu_c"), tool("get_plan", {}, "toolu_d")), says("On we go.")]
    turn(s, "message", "I have watched them too, what is left?")
    plan_then = next(r["content"] for r in last_sent()[-1]["content"] if r["tool_use_id"] == "toolu_d")
    assert "[M1-videos] DONE" in plan_then, plan_then


def declined(subject):
    """A message that every model declines doesn't stay in the conversation: with it, all the later ones would be declined."""
    s = begun(subject, LONG)
    script[:] = [{"events": message([THINKING, text("Well, the first thing is")], "refusal")}]
    got = turn(s, "message", "DECLINED WORDS")
    assert got.words().endswith("I can't help with that one. Let's get back to the material.") and got[-1]["type"] == "done", got
    script[:] = [says("Go on.")]
    assert turn(s, "message", "What is an accrual?").words() == "Go on."
    assert "DECLINED" not in json.dumps(last_sent()) and said(s) == [LONG, "What is an accrual?"], last_sent()
    assert any(e.get("text") == "DECLINED WORDS" for e in transcript(subject, s)), "it was said all the same"

    # They go on talking before they hear that: then all of it comes again, and it is in the transcript once.
    s = begun(subject, LONG)
    script[:] = [{"events": message([THINKING], "refusal")}]
    turn(s, "message", first, id="n1")
    script[:] = [says("Go on.")]
    assert turn(s, "message", second, id="n2", replaces="n1", added="two money owed").words() == "Go on."
    assert written(subject, s) == [LONG, second], transcript(subject, s)


def silence_answered(subject):
    """A reply to their silence breaks off after some words, and then Claude chooses to go on listening: the words were said."""
    s = begun(subject, LONG)
    script[:] = [calls(tool("keep_listening", {}))]
    turn(s, "message", "Hm, let me see.")
    script[:] = [broken([text("Take your time.")]), calls(tool("keep_listening", {}, "toolu_l"))]
    got = turn(s, "quiet", silence=15)
    assert got.words() == "Take your time." and "listening" in got.kinds(), got
    assert http.get(f"/api/sessions/{s}").json()["history"][-1] == {"kind": "tutor", "text": "Take your time."}
    assert transcript(subject, s)[-1]["text"] == "Take your time.", transcript(subject, s)


def overheard(subject):
    """Other people's talk goes neither into the conversation nor into the transcript, however it came."""
    away = calls(tool("pause_session", {"why": "not meant for me"}, "toolu_p"))
    s = begun(subject, LONG)
    waiting(held(says("I see.")), away)  # in two pieces: the second takes back the first
    a = InBackground(s, "message", "SECRET mum the doctor called", id="f1", via="pause")
    assert reached.wait(10)
    got = turn(s, "message", "SECRET mum the doctor called about the results", id="f2", replaces="f1", added="about the results")
    release.set()
    a.done()
    assert "paused" in got.kinds(), got
    path = store.session_log_path(subject, s)
    assert "SECRET" not in path.read_text("utf-8") + path.with_suffix(".state.json").read_text("utf-8")

    s = begun(subject, LONG)
    waiting(held(away))  # and they press Pause while it is being found out
    a = InBackground(s, "message", "SECRET mum the doctor called")
    assert reached.wait(10)
    assert http.post(f"/api/sessions/{s}/pause", json={"paused": True}).json()["clock"]["paused"]
    release.set()
    a.done()
    script[:] = [says("Welcome back.")]
    turn(s, "message", "Back to accruals.")
    script[:] = [says("Good night.")]
    turn(s, "end")
    path = store.session_log_path(subject, s)
    assert "SECRET" not in path.read_text("utf-8") + path.with_suffix(".state.json").read_text("utf-8")
    assert [e["event"] for e in transcript(subject, s) if "event" in e][-4:] == ["pause", "overheard", "resume", "end"], transcript(subject, s)


def listened_to(session, *messages, first=1, **more):
    """They say these things, as the turns x1, x2..., and the tutor chooses only to listen."""
    for i, words in enumerate(messages, first):
        script[:] = [calls(tool("keep_listening", {}, f"toolu_l{i}"))]
        assert "listening" in turn(session, "message", words, id=f"x{i}", via="pause", **more).kinds()


def pauses(session, kind="message", words="SECRET shall I drive", id="x9", why="not meant for me", **given) -> list[str]:
    """What is said now makes the tutor pause the session. Returns the turns that the page is told are gone."""
    script[:] = [calls(tool("pause_session", {"why": why, **given}, "toolu_p"))]
    got = turn(session, kind, words, id=id)
    assert got[-1]["clock"]["paused"], got
    return next(e for e in got if e["type"] == "paused")["gone"]


def on_disk(subject, session):
    path = store.session_log_path(subject, session)
    return path.read_text("utf-8") + path.with_suffix(".state.json").read_text("utf-8")


def overheard_for_a_while(subject):
    """It took the tutor a few messages to see that they weren't meant for it, and it says how many: all of those go, as if they
    had never been said, and none before them."""
    s = begun(subject, LONG)
    listened_to(s, "Hm, let me see.", first=0)
    log, counts, was = transcript(subject, s), web.sessions[s]._counts(), json.dumps(web.sessions[s]._state()["messages"])
    web.sessions[s].tell("they have added Chapter 4 to the materials")
    listened_to(s, "SECRET mum the doctor called", "SECRET about the results")
    half = '{"t": "2026-12-24T09:00:00", "role": "tut'
    with store.session_log_path(subject, s).open("a") as f:  # (the power went as something was being written, and came back)
        f.write(half)
    store._whole.clear()
    restarted(s)
    listened_to(s, "SECRET no on Tuesday", first=3)
    got = http.get(f"/api/sessions/{s}").json()  # a page that is opened now can tell which of them have to go, too
    assert got["listened"] == 4 and [h.get("turn") for h in got["history"] if h["kind"] == "learner"] == [None, "x0", "x1", "x2", "x3"], got
    assert pauses(s, messages=4) == ["x1", "x2", "x3", "x9"]
    assert "SECRET" not in on_disk(subject, s), on_disk(subject, s)
    now = web.sessions[s]
    assert json.dumps(now._state()["messages"]) == was, "the conversation ends where it did before them"
    assert now._counts() == {**counts, "notes": ["[App: they have added Chapter 4 to the materials]"]}, now._counts()
    lines = store.session_log_path(subject, s).read_text("utf-8").splitlines()
    assert lines.pop(-3) == half and [json.loads(x) for x in lines[:-2]] == log, lines
    assert [{**json.loads(x), "t": ""} for x in lines[-2:]] == [{"t": "", "event": "overheard", "messages": 4}, {"t": "", "event": "pause"}]
    # The page never got the answer, as the server was restarted: it gets the same one, and Claude isn't given those words again.
    restarted(s)
    asked = len(seen)
    again = turn(s, "message", "SECRET shall I drive", id="x9", after=1)
    assert next(e for e in again if e["type"] == "paused")["gone"] == ["x1", "x2", "x3", "x9"] and again[-1]["clock"]["paused"], again
    assert len(seen) == asked and "SECRET" not in on_disk(subject, s)
    script[:] = [says("Go on.")]
    turn(s, "message", "It is a liability.")
    assert "SECRET" not in json.dumps(last_sent()) and "Chapter 4" in base.in_words(last_sent()[-1]), last_sent()
    assert said(s) == [LONG, "Hm, let me see.", "It is a liability."], said(s)


def overheard_as_far_as_it_goes(subject):
    """Only what the tutor merely listened to can be thrown away, back to the first thing that was more than that."""
    s = begun(subject, LONG)
    listened_to(s, "One.")
    listened_to(s, "Here is my working.", first=2, files=[attach(s, "work.txt", b"5 + 5 = 11")])
    listened_to(s, "SECRET", "SECRET", first=3)
    assert pauses(s, messages=9) == ["x3", "x4", "x9"] and said(s) == [LONG, "One.", "Here is my working."], said(s)
    # The tutor had said something meanwhile, or put something on record.
    for step in (says("Take your time."), calls(tool("schedule_review", {**NOTE, "say": ""}), first=[text("Later, then.")])):
        s = begun(subject, LONG)
        listened_to(s, "One.")
        script[:] = [step]
        turn(s, "message", "Two.", id="x2")
        listened_to(s, "SECRET", first=3)
        assert pauses(s, messages=9) == ["x3", "x9"] and said(s) == [LONG, "One.", "Two."], said(s)
    # They go on talking while it is finding out: the message that takes the place of the last one counts as that one.
    s = begun(subject, LONG)
    listened_to(s, "One.", "SECRET", "SECRET")
    waiting(held(says("I see.")), calls(tool("pause_session", {"why": "not meant for me", "messages": 3}, "toolu_p")))
    a = InBackground(s, "message", "SECRET mum", id="x4")
    assert reached.wait(10)
    got = turn(s, "message", "SECRET mum the doctor called", id="x5", replaces="x4", added="the doctor called")
    release.set()
    a.done()
    assert next(e for e in got if e["type"] == "paused")["gone"] == ["x2", "x3", "x5"] and said(s) == [LONG, "One."], (got, said(s))
    assert "SECRET" not in on_disk(subject, s)
    # A number that isn't one counts as one; a break throws nothing away.
    for given in ({}, {"messages": 0}, {"messages": -2}, {"messages": "all"}, {"messages": None}, {"messages": True}, {"messages": 2.5}):
        s = begun(subject)
        listened_to(s, "One.")
        assert pauses(s, **given) == ["x9"] and said(s) == ["One."], (given, said(s))
    s = begun(subject)
    listened_to(s, "One.")
    assert pauses(s, words="I need a break.", why="taking a break", messages=2) == [] and said(s) == ["One.", "I need a break."], said(s)
    # A file that was waiting to be sent went along with the talk: that was theirs, and goes with what they say next.
    s = begun(subject, LONG)
    f = attach(s, "work.txt", b"5 + 5 = 11")
    script[:] = [calls(tool("pause_session", {"why": "not meant for me"}, "toolu_p"))]
    got = next(e for e in turn(s, "message", "SECRET dinner", id="x9", files=[f]) if e["type"] == "paused")
    assert [(x["id"], x["name"]) for x in got.get("files", [])] == [(f, "work.txt")], got
    script[:] = [says("Look at your last line.")]
    turn(s, "message", "Here is my working.", files=[f])
    assert "5 + 5 = 11" in json.dumps(last_sent()) and said(s) == [LONG, "Here is my working."], last_sent()[-1]
    # It sees it only when nothing more comes: that isn't a message of theirs.
    s = begun(subject, LONG)
    listened_to(s, "One.", "SECRET", "SECRET")
    assert pauses(s, "quiet", "", silence=15, messages=2) == ["x2", "x3"] and said(s) == [LONG, "One."], said(s)
    assert "SECRET" not in on_disk(subject, s) and transcript(subject, s)[-2]["messages"] == 2, transcript(subject, s)


def overheard_and_going_on(subject):
    """The page may have gone on before it could hear that something was thrown away: it learns of it with the next reply."""
    for after, gone in (("x9", ["x1", "x2"]), ("", ["x1", "x2", "x9"])):  # going on from the last words, or with something new
        s = begun(subject, LONG)
        listened_to(s, "SECRET one", "SECRET two")
        assert pauses(s, words="SECRET three", messages=3) == ["x1", "x2", "x9"]
        restarted(s)
        script[:] = [says("Go on.")]
        got = turn(s, "message", "SECRET three, and it is a liability.", id="y1", replaces=after, added="and it is a liability.")
        assert got[0] == {"type": "gone", "gone": gone, "kept": None}, got
        assert said(s) == [LONG, "SECRET three, and it is a liability."], said(s)
        script[:] = [says("Go on.")]
        assert "gone" not in turn(s, "message", "Shall we?").kinds(), "once is enough"
    # That turn fails: the next one doesn't say that what it went on from is gone, as it is in the conversation again.
    s = begun(subject, LONG)
    assert pauses(s, words="One.") == ["x9"]
    script[:] = [refused(529, "Overloaded", "overloaded_error")] * 5
    assert "error" in turn(s, "message", "One. Two.", id="y1", replaces="x9", added="Two.").kinds()
    script[:] = [says("Go on.")]
    assert "gone" not in turn(s, "message", "Three.").kinds() and said(s) == [LONG, "One. Two.", "Three."], said(s)
    # The beginning of what the page shows as one message has a reply that stands: that part of it stays. Of what they say next
    # the first piece never gets here, as they go on: what comes goes on from that message, or it is a new one, and all of it counts.
    for words, before, then in (("Accruals and rent.", "y1", "Accruals and rent."), ("Two. SECRET dinner and rent.", "y1 x3 x2", "SECRET dinner and rent.")):
        s = begun(subject, LONG)
        listened_to(s, "One.")
        script[:] = [calls(tool("schedule_review", {**NOTE, "say": "Later, then.", "ask": f"What is owed, {before}?"}, "toolu_a"))]
        turn(s, "message", "Two.", id="x2")
        script[:] = [calls(tool("pause_session", {"why": "not meant for me", "messages": 3}, "toolu_p"))]
        got = turn(s, "message", "Two. SECRET dinner", id="x3", replaces="x2", added="SECRET dinner")
        assert next(e for e in got if e["type"] == "paused") == {"type": "paused", "why": "not meant for me", "gone": ["x3"], "kept": "Two."}, got
        assert got.words().strip() == "Later, then." and said(s) == [LONG, "One.", "Two."] and "SECRET" not in on_disk(subject, s), said(s)
        script[:] = [says("Go on.")]
        got = turn(s, "message", words, id="y2", replaces=before, added="and rent.")
        assert said(s) == [LONG, "One.", "Two.", then] and ("Later, then." in got.words()) == ("x2" in before), (said(s), got)


def overheard_while_in_use(subject):
    """The transcript can't be written just then (another program has it open): what has to go still goes, later."""
    s = begun(subject, LONG)
    listened_to(s, "SECRET one", "SECRET two")
    real = store.append_transcript

    def in_use(*_a, **_k):
        raise store.InUse(Path(f"{s}.jsonl"))
    store.append_transcript = in_use
    try:
        assert pauses(s, messages=3) == ["x1", "x2", "x9"]
    finally:
        store.append_transcript = real
    restarted(s)
    assert "SECRET" in on_disk(subject, s)
    script[:] = [says("Go on.")]
    turn(s, "message", "It is a liability.")
    assert "SECRET" not in on_disk(subject, s) and written(subject, s) == [LONG, "It is a liability."], transcript(subject, s)


def overheard_half_written(subject):
    """The power went as their words were being written down: half of them is there, and they wait to be written again."""
    s = begun(subject, LONG)
    listened_to(s, "One.")
    log = transcript(subject, s)
    listened_to(s, "SECRET two", first=2)
    waits = next(e for e in web.sessions[s]._entries if e.get("text") == "SECRET two")
    with store.session_log_path(subject, s).open("ab") as f:
        f.write(store._line(waits)[:-5])
    store._whole.clear()
    restarted(s)
    assert pauses(s, messages=2) == ["x2", "x9"] and "SECRET" not in on_disk(subject, s), on_disk(subject, s)
    assert transcript(subject, s)[:-2] == log and written(subject, s) == [LONG, "One."], transcript(subject, s)


def overheard_and_killed(subject):
    """The server is killed as soon as it has told the page: what the page has said to be gone is gone."""
    s = begun(subject, LONG)
    listened_to(s, "SECRET one", "SECRET two")
    real = store.append_transcript

    def slow(*a, **k):
        release.wait(10)
        return real(*a, **k)
    waiting(calls(tool("pause_session", {"why": "not meant for me", "messages": 3}, "toolu_p")))
    store.append_transcript = slow
    try:
        a = InBackground(s, "message", "SECRET shall I drive", id="x9")
        wait_until(lambda: any(e and e["type"] == "paused" for e in web.replies[s].events), "the page is told")
        killed(subject, s, a)
    finally:
        store.append_transcript = real
    assert [h["text"] for h in http.get(f"/api/sessions/{s}").json()["history"] if h["kind"] == "learner"] == [LONG], said(s)
    script[:] = [says("Go on.")]
    turn(s, "message", "It is a liability.")
    assert said(s) == [LONG, "It is a liability."] and "SECRET" not in on_disk(subject, s), on_disk(subject, s)


def overheard_says_the_learner(subject):
    """The page has paused by itself, and they say that what was heard since the tutor last spoke wasn't meant for it."""
    s = begun(subject, LONG)
    listened_to(s, "SECRET one", "SECRET two", "SECRET three")
    http.post(f"/api/sessions/{s}/pause", json={"paused": True})
    restarted(s)
    for _ in range(2):  # (the first answer got lost: asked again, it is the same)
        assert http.post(f"/api/sessions/{s}/overheard", json={}).json() == {"gone": ["x1", "x2", "x3"]}
    assert "SECRET" not in on_disk(subject, s) and said(s) == [LONG], on_disk(subject, s)
    assert [e.get("messages") for e in transcript(subject, s) if "event" in e][-2:] == [None, 3], transcript(subject, s)
    assert http.get(f"/api/sessions/{s}").json()["listened"] == 0
    # Nothing of the kind: nothing goes.
    s = begun(subject, LONG)
    assert http.post(f"/api/sessions/{s}/overheard", json={}).json() == {"gone": []} and said(s) == [LONG]


def short_answers(subject):
    """After summing up, answers of one letter are worth a new summary: they are what the session was for."""
    s = begun(subject, LONG)
    summed = lambda words, then: calls(tool("save_session_summary", {"say": "That is it.", "summary": words, "next_start": then, "modules": []}))
    script[:] = [summed("The first summary.", "Accruals")]
    turn(s, "wrap")
    for i, letter in enumerate("BDA"):
        script[:] = [calls(tool("log_answer", {"say": "Right.", "set": "MCQ", "question": f"Q{i}", "correct": True, "reason": "sound"}))]
        turn(s, "message", letter)
    script[:] = [summed("The second summary.", "Prepaid rent")]
    turn(s, "end")
    p = store.load_progress(subject)
    assert not script and p["left_off"]["next_start"] == "Prepaid rent", p["left_off"]


def stopped_early(subject):
    """Stop before Claude has been asked anything: nothing is asked any more, and nothing recorded."""
    s = begun(subject, LONG)
    real = attachments.expand

    def slow(*a, **k):  # (on the hosted app each attached file is a trip to the bucket)
        time.sleep(.5)
        return real(*a, **k)
    attachments.expand = slow
    try:
        n = len(seen)
        script[:] = [noting("A long answer.")]
        a = InBackground(s, "message", "What is an accrual?", id="s1")
        wait_until(lambda: web.replies[s].id == "s1" and web.sessions[s].writing, "it is being answered")
        assert http.post(f"/api/sessions/{s}/stop", json={"turn": "s1"}).json() == {"stopped": True}
        assert a.done().words() == "" and len(seen) == n, a.got
    finally:
        attachments.expand = real

    # A message that still waits, because the reply before it stands and isn't finished.
    waiting(noting(), held(says("Think of the rent.")), says("In full."))
    a = InBackground(s, "message", "One an accrual is", id="s2", via="pause")
    assert reached.wait(10)
    n = len(seen)
    b = InBackground(s, "message", "One an accrual is two money owed", id="s3", replaces="s2", added="two money owed")
    wait_until(lambda: web.replies[s].id == "s3", "the second waits")
    assert http.post(f"/api/sessions/{s}/stop", json={"turn": "s3"}).json() == {"stopped": True}
    release.set()
    got = b.done()
    a.done()
    assert len(seen) == n and "In full" not in got.words(), got
    script[:] = [says("Right.")]
    assert turn(s, "message", "So it is a liability.").words() == "Right."
    assert said(s)[-2:] == ["two money owed", "So it is a liability."], said(s)

    # Between its last word and a lookup: what is on its way comes in, and nothing is asked after that.
    look = calls(tool("log_answer", {"say": "Let me look.", "set": "MCQ", "question": "Q1", "correct": True, "reason": "sound"}),
                 tool("search_materials", {"query": "accrual"}, "toolu_2", pieces=20))
    n = len(seen)
    waiting(held_after(look, 14), says("Never wanted."))
    a = InBackground(s, "message", "I'd say B", id="s5")
    assert reached.wait(10)
    wait_until(lambda: any(e and e["type"] == "said" for e in web.replies[s].events), "its words are all out")
    http.post(f"/api/sessions/{s}/stop", json={"turn": "s5"})
    release.set()
    got = a.done()
    assert got.words() == "Let me look." and got.kinds().count("stopped") == 1 and len(seen) == n + 1, got
    assert transcript(subject, s)[-1] == {**transcript(subject, s)[-1], "event": "stopped"}, transcript(subject, s)[-1]


def reloaded_after_a_failure(subject):
    """A page that is opened again asks for the answer that never came: the reply failed, or the server was killed."""
    def asks_again(s):
        got = http.get(f"/api/sessions/{s}?page=p2").json()
        t = got["turn"]
        assert t and t["text"] == "What is an accrual?" and all(h.get("text") != t["text"] for h in got["history"]), got
        script[:] = [says("Money you owe before the bill comes.")]
        assert turn(s, t["kind"], t["text"], id=t["id"], page="p2").words() == "Money you owe before the bill comes."
        assert said(s) == [LONG, "What is an accrual?"], said(s)
        assert http.get(f"/api/sessions/{s}?page=p2").json()["turn"] is None

    s = begun(subject, LONG)
    script[:] = [refused(529, "Overloaded", "overloaded_error") for _ in range(6)]
    assert turn(s, "message", "What is an accrual?").error()
    asks_again(s)

    s = begun(subject, LONG)
    waiting(held(says("Money.")))
    a = InBackground(s, "message", "What is an accrual?")
    assert reached.wait(10)
    killed(subject, s, a)
    asks_again(s)


def killed_and_going_on(subject):
    """The server is killed in the middle of a reply, and they go on talking before they hear the new one: said once."""
    s = begun(subject, LONG)
    waiting(held(says("Think of the rent.")))
    a = InBackground(s, "message", "One an accrual is", id="l1")
    assert reached.wait(10)
    killed(subject, s, a)
    waiting(held(says("Think of the rent.")))
    a = InBackground(s, "message", "One an accrual is", id="l1")
    assert reached.wait(10)
    script[:] = [says("Right.")]
    got = turn(s, "message", "One an accrual is two money owed", id="l2", replaces="l1", added="two money owed")
    release.set()
    a.done()
    assert got.words() == "Right." and said(s) == [LONG, "One an accrual is two money owed"], (got, said(s))


    # The second piece was still waiting its turn then, and the server knows nothing of it now.
    s = begun(subject, LONG)
    waiting(held(says("Think of the rent.")))
    a = InBackground(s, "message", first, id="m1")
    assert reached.wait(10)
    killed(subject, s, a)
    script[:] = [says("Right.")]
    got = turn(s, "message", third, id="m3", replaces="m2 m1", added="three by the end")
    assert got.words() == "Right." and said(s) == [LONG, third], (got, said(s))

    # Both came while the server was starting, and the second was through first: the first has nothing to add to it.
    s = begun(subject, LONG)
    script[:] = [says("Right.")]
    turn(s, "message", second, id="o2", replaces="o1", added="two money owed")
    script[:] = [says("Once more?")]
    got = turn(s, "message", first, id="o1")
    assert got.words() == "Right." and said(s) == [LONG, second], (got, said(s))


def reloaded_and_going_on(subject):
    """The page is opened again while the second piece is being answered, and the reply to the first one stands. It gets that
    reply once, and Claude what they said once, however they go on; also when the server was killed meanwhile."""
    for kill in (False, True):
        s = begun(subject, LONG)
        script[:] = [noting("When is the rent owed?")]
        turn(s, "message", first, id="g1")
        waiting(held(says("So you owe it.")))
        b = InBackground(s, "message", second, id="g2", replaces="g1", added="two money owed")
        assert reached.wait(10)
        if kill:
            killed(subject, s, b)
        got = http.get(f"/api/sessions/{s}?page=p2").json()
        t = got["turn"]
        assert (t["id"], t["text"], got["history"][-1]["text"]) == ("g2", second, "Go on."), got
        if kill:
            script[:] = [says("So you owe it.")]
        b2 = InBackground(s, "message", t["text"], id="g2", replaces=t.get("replaces", ""), page="p2")
        release.set()
        assert b2.done().words() == "When is the rent owed?\n\nSo you owe it.", b2.got
        script[:] = [says("Right.")]
        got = turn(s, "message", third, id="g3", replaces=f"g2 {t.get('replaces', '')}".strip(), added="three by the end", page="p2")
        assert got.words() == "When is the rent owed?\n\nRight.", got
        assert said(s) == [LONG, first, "two money owed three by the end"], said(s)
        shown = [h["text"] for h in http.get(f"/api/sessions/{s}?page=p2").json()["history"]]
        assert shown[-4:] == [first, "When is the rent owed?", "two money owed three by the end", "Right."], shown


def reloaded_as_it_begins(subject):
    """...and in the moment when the piece before it has been taken back, and what they say now isn't in the conversation yet."""
    s = begun(subject, LONG)
    script[:] = [noting("When is the rent owed?")]
    turn(s, "message", first, id="j1")
    script[:] = [says("So you owe it.")]
    turn(s, "message", second, id="j2", replaces="j1", added="two money owed")
    session, there, on = web.sessions[s], threading.Event(), threading.Event()
    remarks = session._remarks

    async def slow(*args):
        there.set()
        while not on.is_set():
            await asyncio.sleep(0.005)
        return await remarks(*args)

    session._remarks = slow
    script[:] = [says("Right.")]
    b = InBackground(s, "message", third, id="j3", replaces="j2 j1", added="three by the end")
    assert there.wait(10)
    got = http.get(f"/api/sessions/{s}?page=p2").json()
    on.set()
    session._remarks = remarks
    assert (got["turn"]["id"], got["history"][-1]["text"]) == ("j3", "Go on."), got
    assert b.done().words() == "When is the rent owed?\n\nRight.", b.got


def half_a_letter(subject):
    """An emoji is two halves in a browser. A text cut between them reaches Claude, and the session goes on."""
    def post(path, **body):  # (as a browser writes it, which the client here would refuse to)
        return http.post(path, content=json.dumps(body), headers={"Content-Type": "application/json"})

    script[:] = [says("(closing the one before)")]
    r = post("/api/sessions", subject_id=subject, fresh=True, focus="Why \ud835 here")
    assert r.status_code == 200 and "Why \ufffd here" in web.sessions[r.json()["session_id"]].system[0]["text"], r.text
    s = r.json()["session_id"]
    script[:] = [says("Hello."), says("It is an x."), says("Good.")]
    turn(s, "start")
    assert '"It is an x."' in post(f"/api/sessions/{s}/turn", kind="message", text="Is \ud835 an \U0001d465?", id="z1").text
    assert in_words(last_sent()[-1]) == "Is \ufffd an \U0001d465?", last_sent()[-1]
    assert turn(s, "message", "Then I see.").words() == "Good."
    assert written(subject, s) == ["Is \ufffd an \U0001d465?", "Then I see."], transcript(subject, s)


def paused_and_restarted(subject):
    """They press Pause, and the server is restarted before the page has all of the reply: asking for it doesn't end the pause."""
    s = begun(subject, LONG)
    waiting(held_after(says("One. ", "Two. "), 6))
    a = InBackground(s, "message", "Count.", id="u1", until=lambda e: e.get("text") == "One. ")
    got = a.done()
    assert http.post(f"/api/sessions/{s}/pause", json={"paused": True}).json()["clock"]["paused"]
    release.set()
    wait_until(lambda: web.replies[s].over, "the reply is over")
    restarted(s)
    again = turn(s, "message", "Count.", id="u1", after=got.last + 1)
    assert again.words() == "One. Two. " and again[-1]["clock"]["paused"], again


def written_not_saved(subject):
    """The server is killed when it has written to the transcript, and hasn't saved yet that it has: nothing is in it twice."""
    s = begun(subject, LONG)
    path = store.session_log_path(subject, s).with_suffix(".state.json")
    kept = path.read_bytes()
    for _ in range(2):
        script[:] = [says("Money you owe before the bill comes.")]
        turn(s, "message", "What is an accrual?", id="w1")
        assert written(subject, s) == [LONG, "What is an accrual?"], transcript(subject, s)
        restarted(s)
        path.write_bytes(kept)


def killed_after_a_tool(_):
    """...or when a tool has done its work already: Claude is told that it was done, so it isn't done twice."""
    import make_test_data
    subject, _ = make_test_data.make(Path(os.environ["TUTOR_DATA_DIR"]))
    s = begun(subject, LONG)
    score = {"say": "", "task_id": "A1-M1-mcq", "correct": 6, "total": 10}
    waiting(calls(tool("complete_plan_task", score, "toolu_k")), held(says("Six of ten.")))
    a = InBackground(s, "message", "I did ten of them and got six.", id="i1")
    assert reached.wait(10)
    killed(subject, s, a)
    script[:] = [says("Six of ten, noted.")]
    assert turn(s, "message", "I did ten of them and got six.", id="i1", after=3).words() == "Six of ten, noted."
    assert any(b.get("tool_use_id") == "toolu_k" for m in last_sent() if isinstance(m["content"], list) for b in m["content"]), last_sent()
    task = plan._find(plan.current(subject), "A1-M1-mcq")
    assert task["result"]["correct"] == 6 and task["result"]["total"] == 10, task


def line_drops_twice(subject):
    """After a restart the page asks for the rest of a reply, and the line drops again before the first word of it."""
    s = begun(subject, LONG)
    script[:] = [says("One. ", "Two. ", "Three. ", "Four. ")]
    got = turn(s, "message", "Count.", id="r1", until=lambda e: e.get("text") == "Three. ")
    wait_until(lambda: web.replies[s].over, "the reply is over")
    restarted(s)
    with http.stream("POST", f"/api/sessions/{s}/turn", json={"kind": "message", "text": "Count.", "id": "r1", "after": got.last + 1}) as r:
        assert r.status_code == 200
    wait_until(lambda: web.replies[s].over, "it was sent again")
    again = turn(s, "message", "Count.", id="r1", after=got.last + 1)
    assert again.kinds()[0] == "restart" and again.words() == "One. Two. Three. Four. ", again


def reply_not_saved(subject):
    """The whole reply is there, and then the session can't be written: Try again doesn't show and say it a second time."""
    s = begun(subject, LONG)
    real, failed = store.save_session_state, []

    def fails(subject_id, session_id, state):
        if state["messages"][-1]["role"] == "assistant" and not failed:
            failed.append(1)
            raise store.InUse(Path(f"{session_id}.state.json"))
        return real(subject_id, session_id, state)
    store.save_session_state = fails
    try:
        script[:] = [says("Think of the rent.")]
        got = turn(s, "message", "What is an accrual?", id="e1")
        assert got.words() == "Think of the rent." and got.error()["retry"], got
        assert "another program has it open" in got.error()["message"], got.error()
        again = turn(s, "message", "What is an accrual?", id="e1", after=got.last + 1)
        assert again.words() == "" and again[-1]["type"] == "done" and not again.error(), again
        assert store.find_session_state(s)["messages"][-1]["role"] == "assistant", "and now it is saved"
    finally:
        store.save_session_state = real


def closing_fails_again(subject):
    """A file stays in use as a session is closed: it is tried less and less often, and in the end the app writes the entry itself."""
    s, delays = begun(subject, LONG), []
    real, later = store.add_log, web._close_again_in

    def in_use(*_a, **_k):
        raise store.InUse(Path("progress.json"))
    store.add_log, web._close_again_in = in_use, lambda _id, seconds: delays.append(seconds)
    try:
        for _ in range(web.CLOSE_TRIES - 1):
            script[:] = [says("They have gone.")]
            in_app(web._close_session(s, web.IDLE_NOTE))
        assert delays == [*S.CLOSE_AGAIN, S.CLOSE_AGAIN[-1]], delays
        restarted(s)
        assert not store.find_session_state(s)["ended"] and s in memory.open_sessions(subject)
        store.add_log = real
        script[:] = [says("They have gone.")]
        in_app(web._close_session(s, web.IDLE_NOTE))
    finally:
        store.add_log, web._close_again_in = real, later
    assert store.find_session_state(s)["ended"] and [e for e in store.load_progress(subject)["log"] if e["session"] == s]


def closing_fails_once(subject):
    """A session is closed while nobody is there, and the tracker can't be written just then: the next try does all of it."""
    s = begun(subject, LONG)
    real, failed = store.add_log, []

    def in_use(*a, **k):
        if not failed:
            failed.append(1)
            raise store.InUse(Path("progress.json"))
        return real(*a, **k)
    store.add_log = in_use
    try:
        script[:] = [says("They have gone.")]
        in_app(web._close_session(s, web.IDLE_NOTE))
        state = store.find_session_state(s)
        assert failed and not state["ended"] and state["closing"], state["closing"]
        script[:] = [says("They have gone.")]
        in_app(web._close_session(s, web.IDLE_NOTE))
    finally:
        store.add_log = real
        for t in list(web._again_later.values()):
            base.loops["app"].call_soon_threadsafe(t.cancel)
    p = store.load_progress(subject)
    assert store.find_session_state(s)["ended"] and not p["open"], p["open"]
    assert [e for e in p["log"] if e["session"] == s] and p["left_off"]["session"] == s, p["log"]
    assert transcript(subject, s)[-1]["event"] == "end", transcript(subject, s)[-1]


def causes_stay(subject):
    """The clean-up of idle sessions looks at the ones that have ended too. Why something was missed is still known after it."""
    s = begun(subject, LONG)
    script[:] = [calls(tool("log_answer", {"say": "Not yet.", "set": "MCQ", "question": "Q9", "correct": False, "reason": "wrong",
                                           "cause": "direction of a payable change"}))]
    turn(s, "message", "It goes down.")
    script[:] = [says("Good night.")]
    turn(s, "end")
    causes = store.load_progress(subject)["causes"]
    assert causes, "none was kept"
    memory.closed(subject, s)
    assert store.load_progress(subject)["causes"] == causes


def a_last_word(subject):
    """Something they had said was still waiting when they pressed End: it goes with it, also right after a summary, when
    there would be nothing else to save."""
    s = begun(subject, LONG)
    summary = tool("save_session_summary", {"say": "Goodbye.", "summary": "Accruals.", "next_start": "Deferred revenue"})
    script[:] = [calls(summary)]
    turn(s, "message", "That will do.")
    assert web.sessions[s].nothing_to_save()
    script[:] = [calls(summary)]
    assert turn(s, "end", "It is the third line.").words() == "Goodbye."
    assert "It is the third line." in json.dumps(last_sent()[-2:]) and written(subject, s)[-1] == "It is the third line.", written(subject, s)
    assert store.find_session_state(s)["ended"]


CHECKS = [going_on_twice, going_on_with_a_file, dropped_while_taken_in, misquoted_twice, quoted_from_their_file,
          ticked_off_first, declined, silence_answered, overheard, overheard_for_a_while, overheard_as_far_as_it_goes,
          overheard_and_going_on, overheard_while_in_use, overheard_half_written, overheard_and_killed,
          overheard_says_the_learner, short_answers, stopped_early, reloaded_after_a_failure, killed_and_going_on,
          reloaded_and_going_on, reloaded_as_it_begins, half_a_letter, paused_and_restarted, written_not_saved,
          killed_after_a_tool, line_drops_twice, reply_not_saved, closing_fails_again, closing_fails_once, causes_stay,
          a_last_word]


def main():
    for check in CHECKS:
        if sys.argv[1:] and check.__name__ not in sys.argv[1:]:
            continue
        t = time.monotonic()
        subject = store.create_subject(check.__name__.replace("_", " "))["id"]
        store.import_topics(subject, [{"section": "P1", "module": "M1 Basics", "topic": "Accrued expenses"}])
        check(subject)
        print(f"  {check.__name__:<26}{time.monotonic() - t:5.1f}s", flush=True)
    print("turns ok")


if __name__ == "__main__":
    main()
