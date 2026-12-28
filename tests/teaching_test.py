"""How the tutor is told to teach, and what the app itself keeps track of for it: when things come back, why questions are
missed, what each status takes, and that every instruction names a tool or field that is there. No API calls.

    .venv\\Scripts\\python tests\\teaching_test.py
"""

import asyncio
import json
import os
import re
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="test-key")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tutor import live, memory, plan, prompts, session, store, today, tools  # noqa: E402
from tutor.tools import DISCUSSION_TOOLS, PLAN_TOOLS, TOOLS, ToolContext  # noqa: E402

TODAY = store.study_date()


def on(day, f, *args, **kw):
    """Do something as if it were so many days from now."""
    kept, store.study_date = store.study_date, lambda *_: TODAY + timedelta(days=day)
    try:
        return f(*args, **kw)
    finally:
        store.study_date = kept


def context(sid, session_id="s1", said=("I'd say it is owed but not paid yet",), **kw):
    return ToolContext(subject_id=sid, session_id=session_id, get_index=lambda: None, minutes_elapsed=lambda: 5,
                       said=lambda: list(said), **kw)


def run(ctx, name, **args):
    return asyncio.run(ctx.run(name, {"say": "", **args}))


def spacing():
    """What comes back comes back after longer each time, sooner with an exam close, and a third time alone is enough."""
    assert memory.gaps() == (1, 7, 21) and memory.gaps(60) == (1, 4, 12) and memory.gaps(5) == (1, 1, 1)
    assert memory.retention_days() == 7 and memory.retention_days(20) == 4 and memory.retention_days(3) == 2
    sid = store.create_subject("Spacing")["id"]
    item, fresh = memory.add_review(sid, "question", "What makes a liability current?", session_id="s0")
    assert fresh and item["due"] == (TODAY + timedelta(days=1)).isoformat()
    again, fresh = memory.add_review(sid, "question", "What makes a liability a current one?", session_id="s0")
    assert not fresh and again["id"] == item["id"], "the same thing in nearly the same words is one item"
    # A word swapped for another makes it another question, and often the opposite one.
    pairs = (("Why does an increase in accounts receivable lower operating cash?", "Why does an increase in accounts payable lower operating cash?"),
             ("Is an increase in AR added or subtracted?", "Is an increase in AP added or subtracted?"),
             ("What is 20 percent of 150?", "What is 25 percent of 150?"))
    for a, b in pairs:
        one, two = (memory.add_review(sid, "question", ask, in_days=30, session_id="s0") for ask in (a, b))
        assert one[1] and two[1] and one[0]["id"] != two[0]["id"], (a, b)
    day = 0
    for n, wait in enumerate((7, 21)):
        day += 1 if n == 0 else 7
        got = on(day, memory.record_review, sid, item["id"], "alone", f"s{n + 1}")
        assert got["due"] == (TODAY + timedelta(days=day + wait)).isoformat() and not got.get("done"), got
    assert on(40, memory.record_review, sid, item["id"], "alone", "s3")["done"], "the third time alone, it has stuck"
    got = on(90, memory.record_review, sid, item["id"], "missed", "s9")
    assert "done" not in got and got["due"] == (TODAY + timedelta(days=91)).isoformat(), "asked again and missed, it is back"
    memory.remove_review(sid, item["id"])
    assert memory.record_review(sid, item["id"], "missed", "s10")["done"], "what they took off the list themselves stays off it"
    # Got after a miss in the same session: they were listening, no more than that.
    item, _ = memory.add_review(sid, "question", "How is a discount amortised?", session_id="s0")
    on(1, memory.record_review, sid, item["id"], "missed", "s4")
    got = on(1, memory.record_review, sid, item["id"], "alone", "s4")
    assert got["step"] == 0 and got["due"] == (TODAY + timedelta(days=2)).isoformat() and len(got["tries"]) == 1, got
    item, _ = memory.add_review(sid, "question", "What does a debenture secure?", in_days=0, session_id="s5")
    got = memory.record_review(sid, item["id"], "alone", "s5")
    assert got["due"] == (TODAY + timedelta(days=1)).isoformat(), "nor when it was put on the list a few minutes before"
    # What was promised comes first, then what they were sure of, then misconceptions; what was passed over goes last.
    order = store.create_subject("Order")["id"]
    ids = {}
    for kind, ask, sure in (("question", "Compute the gain on the sale", False), ("misconception", "Which way does cash move", False),
                            ("question", "Name the four criteria again", True), ("promise", "Return to the lease example", False)):
        ids[ask] = memory.add_review(order, kind, ask, in_days=0, session_id="s0", sure=sure)[0]["id"]
    first = [i["ask"].split()[0] for i in memory.due(store.load_progress(order))]
    assert first == ["Return", "Name", "Which", "Compute"], first
    memory.closed(order, "s1", given=[ids["Name the four criteria again"]])
    assert [i["ask"].split()[0] for i in memory.due(store.load_progress(order))] == ["Return", "Which", "Compute", "Name"]
    # A promise that has been kept is a question like any other. One about something that is on the list already goes first.
    memory.record_review(order, ids["Return to the lease example"], "helped", "s1")
    memory.add_review(order, "promise", "Compute the gain on the sale", session_id="s1")
    in_order = [i["ask"].split()[0] for i in on(1, lambda: memory.due(store.load_progress(order)))]
    assert in_order == ["Compute", "Which", "Return", "Name"], in_order
    memory.add_review(order, "promise", "Ask me about reserves", in_days=0)  # (as the app does it, for the learner)
    assert "reserves. They put it on the list themselves" in prompts._review_block(store.load_progress(order))
    # What was promised for next time is due in the next session, also when that is on the same day; not in this one.
    soon = store.create_subject("Next time")["id"]
    r = run(context(soon, "s1"), "schedule_review", kind="promise", ask="Start with bad debts")
    assert "at the start of the next session" in r.content, r.content
    memory.add_review(soon, "promise", "Look at pensions again", in_days=7, session_id="s1")
    memory.add_review(soon, "question", "Name the five steps", session_id="s1")
    progress = store.load_progress(soon)
    assert not memory.due(progress, session_id="s1") and len(memory.waiting(progress, session_id="s1")) == 3
    assert [i["ask"] for i in memory.due(progress)] == ["Start with bad debts"] and len(memory.waiting(progress)) == 2
    assert "bad debts. You said on" in prompts._review_block(progress).split("for later days")[0]


def reasons_for_misses():
    """The same gap behind different questions: counted over the sessions, told to the tutor, and brought back by itself."""
    sid = store.create_subject("Causes")["id"]
    first = context(sid, "s1")
    r = run(first, "log_answer", set="MCQ", question="Q1", correct=False, reason="wrong", cause="mixes up cost and carrying value")
    assert not r.is_error and "same thing" not in r.content, r.content
    memory.closed(sid, "s1", missed=[(e["cause"], e["question"]) for e in first.tally["MCQ"]])
    progress = store.load_progress(sid)
    assert not memory.causes(progress), "once is no pattern"
    assert "- mixes up cost and carrying value (once, on " in prompts._review_block(progress), "but the tutor can name the next one like it"
    memory.closed(sid, "s1")
    assert len(store.load_progress(sid)["causes"]) == 1, "closing it again without knowing its misses forgets none"
    second = context(sid, "s2")
    r = run(second, "log_answer", set="MCQ", question="Q9", correct=False, reason="wrong", was_sure=True,
            cause="Mixing up cost and the carrying value")
    assert "behind 1 earlier miss (mixes up cost and carrying value)" in r.content and "simplest case" in r.content, r.content
    assert "sure of it" in r.content and "schedule_review" in r.content
    assert second.tally["MCQ"][0] == {"question": "Q9", "correct": False, "reason": "wrong", "sure": True,
                                      "cause": "mixes up cost and carrying value"}, second.tally
    r = run(second, "log_answer", set="MCQ", question="Q10", correct=False, reason="wrong", cause="mixes up cost and carrying value")
    assert "behind 2 earlier misses" in r.content, r.content
    # Put right on reflection: the entry is corrected, and its cause goes.
    r = run(second, "log_answer", set="MCQ", question="Q10", correct=True, reason="sound", replace=True)
    assert "cause" not in second.tally["MCQ"][1] and "same thing" not in r.content
    memory.closed(sid, "s2", missed=[(e["cause"], e["question"]) for e in second.tally["MCQ"] if e.get("cause")])
    progress = store.load_progress(sid)
    assert [(c["name"], c["count"]) for c in memory.causes(progress)] == [("mixes up cost and carrying value", 2)]
    back = [i for i in progress["review"] if i.get("cause")]
    assert len(back) == 1 and back[0]["due"] == (TODAY + timedelta(days=1)).isoformat(), back
    assert "mixes up cost and carrying value (2 times" in prompts._review_block(progress)
    memory.closed(sid, "s2", missed=[("mixes up cost and carrying value", "Q9")])
    assert memory.causes(store.load_progress(sid))[0]["count"] == 2, "a session counted again isn't counted twice"
    r = run(second, "log_answer", set="MCQ", question="Q11", correct=True, reason="guessed")
    assert "guess" in r.content, r.content
    assert "What was behind it" in run(second, "log_answer", set="MCQ", question="Q12", correct=False, reason="not given").content
    assert run(second, "log_answer", set="MCQ", question="Q13", correct=True, reason="not given").content.endswith("missed: Q9, Q12.")
    # A row of a simulation counts like a question. Its cause is asked for, whatever reason they gave, and can come later.
    assert "or row of a simulation" in next(t for t in tools.TOOLS if t["name"] == "log_answer")["description"]
    r = run(second, "log_answer", set="Depreciation simulation", question="Row 3", correct=False, reason="wrong")
    assert "log it again with replace and the cause" in r.content, r.content
    r = run(second, "log_answer", set="Depreciation simulation", question="Row 3", correct=False, reason="wrong", replace=True,
            cause="mixes up cost and carrying value")
    assert "What was behind it" not in r.content and "behind 2 earlier misses" in r.content and "0 of 1 right" in r.content, r.content
    # Its fresh cases got alone until they had stuck, it no longer keeps coming back. Unless it is made again.
    for day in (1, 8, 29):
        on(day, memory.record_review, sid, back[0]["id"], "alone", f"day {day}")
    assert not memory.causes(store.load_progress(sid)), store.load_progress(sid)["causes"]
    on(60, memory.closed, sid, "s9", missed=[("mixes up cost and carrying value", "Q40")])
    assert memory.causes(store.load_progress(sid))[0]["count"] == 3
    # A session that is closed days later has its misses on the day it was held.
    memory.closed(sid, "20261201-190000-aaaa", missed=[("adds what is to be taken off", "Q1")])
    assert store.load_progress(sid)["causes"][-1]["times"][0]["date"] == "2026-12-01"
    # Two kinds of mistake that share most of their words are two.
    kept = [{"name": "forgets the interest for part of a year"}]
    assert memory.find_cause(kept, "Forgetting interest for a part of the year") and not memory.find_cause(
        kept, "forgets the depreciation for part of a year")


def what_a_status_takes():
    """Demonstrated: alone. Retention confirmed: alone again, days later; and the exam's date says how many."""
    sid = store.create_subject("Statuses")["id"]
    store.import_topics(sid, [{"section": "P1", "module": "M1", "topic": "Accruals"}])
    record = dict(module="M1", topic="Accruals", evidence="Solved a fresh one", learner_words="it is owed but not paid yet")
    r = run(context(sid), "record_progress", status="Demonstrated", independent=False, **record)
    assert r.is_error and "needs a fresh problem or situation solved with no help" in r.content, r.content
    # Only somebody who is preparing for an exam is asked for a problem like the exam's: the plan or what they said tells.
    for name, plan_for, purpose, exam in (("Exam", "exam", "", True), ("For life", "exam", "life", False),
                                          ("Said", "", "exam", True), ("A book", "book", "", False)):
        other = store.create_subject(name, purpose=purpose)["id"]
        if plan_for:
            store._write(plan.course_path(other), {**({"kind": "book"} if plan_for == "book" else {}), "units": [
                {"code": "P1", "title": "One", "modules": [{"code": "M1", "title": "Accruals", "pages": 20, "mcqs": 10}]}]})
            plan.build(other, (TODAY + timedelta(days=40)).isoformat(), 60, 60)
        r = run(context(other), "record_progress", status="Demonstrated", independent=False, **record)
        assert r.is_error and ("needs an exam-style problem solved" in r.content) == exam, (name, r.content)
    r = run(context(sid), "record_progress", status="Demonstrated", independent=True, **{**record, "learner_words": "I love apples"})
    assert r.is_error and "learner_words" in r.content, "only what they said counts"
    assert not run(context(sid), "record_progress", status="Demonstrated", independent=True, **record).is_error, "the day it is taught"
    for day, ok in ((0, False), (1, False), (6, False), (7, True)):
        r = on(day, run, context(sid, f"s{day}"), "record_progress", status="Retention confirmed", independent=True, **record)
        assert r.is_error is not ok, (day, r.content)
    assert on(7, lambda: store.load_progress(sid)["topics"][0]["demonstrated"]) == TODAY.isoformat()
    # Practised with help is worth a problem alone the next day; what was shown alone waits until it could have faded.
    topics = [{"topic": t, "module": "M", "status": s, "updated": (TODAY - timedelta(days=d)).isoformat()} for t, s, d in (
        ("helped", "Practised with support", 1), ("new", "Demonstrated", 3), ("old", "Demonstrated", 30), ("lasting", "Retention confirmed", 90))]
    assert [t["topic"] for t in memory.topics_due({"topics": topics})] == ["old", "lasting", "helped"]
    assert [t["topic"] for t in memory.topics_due({"topics": topics}, left=10)] == ["old", "lasting", "new", "helped"], "sooner before an exam"
    # From a list that was brought in, nobody knows the day: it has one from now on, and one without counts as long ago.
    listed = store.create_subject("Listed")["id"]
    store.import_topics(listed, [{"module": "M1", "topic": "Leases", "status": "Demonstrated"}, {"module": "M1", "topic": "Bonds"}])
    leases, bonds = store.load_progress(listed)["topics"]
    assert leases["updated"] == TODAY.isoformat() and "updated" not in bonds
    assert memory.topics_due({"topics": [{**leases, "updated": None}, topics[0]]})[0]["topic"] == "Leases"
    store.save_progress(listed, {**store.load_progress(listed), "topics": [{k: v for k, v in leases.items() if k != "updated"}]})
    r = run(context(listed), "record_progress", status="Retention confirmed", independent=True, **{**record, "topic": "Leases"})
    assert not r.is_error, r.content


def a_name_for_a_topic():
    """A name nobody has used yet is asked about once if it may be another's: in other words, or in another module."""
    sid = store.create_subject("Names")["id"]
    store.import_topics(sid, [{"module": "M1 Bonds", "topic": "Amortisation of bond discounts"}, {"module": "M2 Stock", "topic": "LIFO"},
                              {"module": "M2 Stock", "topic": "Inventory errors"}])
    record = dict(status="In progress", evidence="Began on it", learner_words="", independent=False)
    ctx = context(sid)
    for module, topic, offered in (("M1", "Bond discount amortisation", "'Amortisation of bond discounts'"), ("M1", "LIFO", "'LIFO' in M2 Stock")):
        r = run(ctx, "record_progress", module=module, topic=topic, **record)
        assert r.is_error and offered in r.content, r.content
    assert "new topic" in run(ctx, "record_progress", module="M1", topic="LIFO", **record).content, "asked once, then taken at its word"
    assert "new topic" in run(ctx, "record_progress", module="M2", topic="Inventory systems", **record).content, "one word in common is nothing"


def missed_again():
    """What was missed when it came back is put right at once and asked once more the same day: that is said once."""
    sid = store.create_subject("Missed")["id"]
    ids = [memory.add_review(sid, "question", ask, session_id="s0")[0]["id"] for ask in ("What is an accrual?", "Who is a creditor?")]
    ctx, again = context(sid), "Put it right now, if you haven't, and ask it once more before this session ends."
    assert run(ctx, "record_review", id=ids[0], result="missed").content.endswith(again)
    assert again not in run(ctx, "record_review", id=ids[0], result="missed").content, "it was asked once more"
    assert again not in run(ctx, "record_review", id=ids[1], result="helped").content
    assert run(ctx, "record_review", id=ids[1], result="missed").content.endswith(again)
    assert run(context(sid), "record_review", id=ids[0], result="drop").content == f"{ids[0]}: off the list."


def wishes():
    """What they ask of the tutor can be changed and taken away again, for this subject or for all."""
    sid = store.create_subject("Wishes")["id"]
    ctx = context(sid)
    texts = lambda: [(n["id"], n["text"]) for n in memory.notes(store.load_progress(sid))]
    run(ctx, "remember", note="Call them Captain.")
    run(ctx, "remember", note="Use miles.", everywhere=True)
    assert texts() == [("a1", "Use miles."), ("n1", "Call them Captain.")]
    run(ctx, "remember", note="Use miles and feet.", replaces="a1")
    assert texts()[0] == ("a1", "Use miles and feet."), "it holds everywhere, as the one before it did"
    assert "gone" in run(ctx, "remember", note="", replaces="n1").content and texts() == [("a1", "Use miles and feet.")]
    assert not run(ctx, "remember", replaces="n1").is_error, "taken away twice is no harm"
    run(ctx, "remember", note="Use miles here.", replaces="a1", everywhere=False)
    assert texts() == [("n1", "Use miles here.")], "moved to this subject"
    assert run(ctx, "remember", note=" ").is_error


def promises():
    """The tutor says that it will come back to something: told from what it does in a minute, and from what is in a problem."""
    for said in ("Good. We'll come back to the lease question tomorrow.",
                 "Let's leave deferred taxes there for now. I'll bring them back next time.",
                 "That's enough for tonight. Next time we'll start with the entry you had trouble with, and I won't help.",
                 "I'll ask you about this again in a few days, to see whether it has stuck.",
                 "Interesting question, but it would take us an hour. We'll come back to it. What was the second adjustment?",
                 "Tomorrow I'll put one more of these to you, without the board.",
                 "Fair point about the wording. I’ll come back to that. For now, which account is it?",
                 "I'm going to check this one with you again next session.",
                 "You got there with my help, so it isn't yours yet. I'll give you a fresh one on it in a couple of days.",
                 "Let's pick this up next time, starting with the contra accounts.",
                 "We'll come back to the lease question later in the week."):
        assert session.promises(said), said
    for said in ("We'll come back to that in a minute.",
                 "Hold that thought: we'll come back to it once you have the total.",
                 "We'll come back to the interest later in this problem. What is the principal?",
                 "We'll return to Northwind Repairs, then. What was the first thing they bought?",
                 "Let's come back to the entry. What gets debited?",
                 "Next time you see a credit balance in an asset account, what will you suspect?",
                 "If the customer comes back tomorrow to pay, which account goes down?",
                 "The supplier says: we will return the deposit next week. What do you record today?",
                 "Take a break, and we'll pick it up when you're back.",
                 "Do you want to come back to this tomorrow, or finish it now?",
                 "In two weeks we'll bring that balance back to zero with a closing entry.",
                 "That's a good place to stop. Tomorrow is a long day on your plan. See you tomorrow."):
        assert not session.promises(said), said


def the_instructions():
    """What the prompts promise is there: every tool and field they name, and nothing the voice would trip over."""
    names = {t["name"] for t in [*TOOLS, *PLAN_TOOLS]}
    tutor = "\n".join((prompts.TUTOR_ROLE, prompts.PLAN_COACHING, prompts.BOOK_PLAN_COACHING))
    club = prompts.DISCUSSION_ROLE
    notes = "\n".join(v for k, v in vars(prompts).items() if k.endswith("_NOTE") and isinstance(v, str))
    tool_like = re.compile(r"\b(?:[a-z]+_[a-z_]+)\b")
    fields = {f for t in [*TOOLS, *PLAN_TOOLS, *DISCUSSION_TOOLS] for f in t["input_schema"]["properties"]}
    for text, known in ((tutor, names), (club, {t["name"] for t in DISCUSSION_TOOLS}), (notes, names | {t["name"] for t in DISCUSSION_TOOLS})):
        unknown = set(tool_like.findall(text)) - known - fields
        assert not unknown, f"the instructions name what isn't there: {unknown}"
    for t in [*TOOLS, *PLAN_TOOLS, *DISCUSSION_TOOLS]:
        assert t["eager_input_streaming"] and set(tools._INPUTS[t["name"]].model_fields) >= set(t["input_schema"]["properties"]), t["name"]
        if "say" in t["input_schema"]["properties"]:
            assert next(iter(t["input_schema"]["properties"])) == "say", "it is spoken while the rest is written"
    # Every note that goes before the learner's words is recognised as the app's own, also when it has been filled in.
    for name, note in vars(prompts).items():
        if name.endswith("_NOTE") and isinstance(note, str) and note.startswith("["):
            filled = note.format(n=7, seconds=15, minutes=20, clock="7:40 PM", more=" x", away="25 minutes")
            assert filled.startswith(session._NOTES) and filled.endswith("]") and "]" not in filled[:-1], name
            assert session._learner_text([{"type": "text", "text": f"{filled}\nMy words"}]) == "My words", name
    assert "{Beginning balance}" in prompts.TUTOR_ROLE and live.unpointed("Look at {Beginning balance}.") == "Look at Beginning balance."
    assert live.unpointed('{"a": [1, 2]}') == '"a": [1, 2]' and live.unpointed("a { b") == "a { b"


def what_it_knows():
    """The system prompt: first the learner's own wishes, then why they are learning, what to bring back and what is on."""
    sid = store.create_subject("Purposes")["id"]
    build = lambda **kw: prompts.build_system({**store.get_subject(sid), **kw.pop("subject", {})}, store.load_progress(sid), [], "", **kw)[0]["text"]
    assert prompts._FOR_UNKNOWN in build() and prompts._FOR_AN_EXAM in build(subject={"purpose": "exam"})
    assert prompts._FOR_LIFE in build(subject={"purpose": "life"}) and prompts._FOR_AN_EXAM in build(plan_text="# Plan")
    assert prompts._FOR_LIFE in build(plan_text="# Plan", book=True)
    assert store.update_subject(sid, purpose="life")["purpose"] == "life" and prompts._FOR_LIFE in build()
    assert "purpose" not in store.update_subject(sid, purpose="") and store.create_subject("For life", purpose="life")["purpose"] == "life"
    try:
        store.update_subject(sid, purpose="fame")
        raise SystemExit("an unknown purpose was taken")
    except ValueError:
        pass
    assert "Nothing yet." in build() and prompts.first_session(store.load_progress(sid))
    memory.save_note(sid, "Fahrenheit first.")
    memory.add_review(sid, "misconception", "What is July like in Australia?", belief="summer is when we are nearer the sun", in_days=0, sure=True)
    memory.add_review(sid, "promise", "Go back to the second lease test", in_days=0, session_id="s0")
    memory.add_review(sid, "question", "Something for next week", in_days=6)
    text = build()
    assert text.index("Fahrenheit first.") < text.index("# Subject"), "their wishes come before anything about the subject"
    due = text[text.index("# What to bring back"):]
    assert "in Australia? They believed: " in due, due
    assert due.index("second lease test") < due.index("July like in Australia") < due.index("Something for next week")
    assert "and were sure of it" in due and "You said on" in due and "for later days" in due
    store.add_log(sid, "s1", ["M1"], "Went over leases.")
    assert not prompts.first_session(store.load_progress(sid))
    # A long list is given a few at a time.
    for word in ("leases", "bonds", "stock", "taxes", "pensions", "goodwill", "inventory", "payroll", "partners"):
        memory.add_review(sid, "question", f"Explain {word} from memory", in_days=0)
    due = build().split("# What to bring back")[1]
    more = due.split("Due as well, but they can wait")[1].split("\n")[0]  # (by name: they can ask for one on the Progress tab)
    assert more.count(" from memory") == 11 - memory.SHOWN and due.count("\n- r") == memory.SHOWN, due[:900]
    assert "earlier version" not in due
    # An earlier version kept two lists of its own, with notes among the questions: the tutor is told which come from there.
    old = store.create_subject("From before")["id"]
    memory.add_review(old, "question", "Name the five steps", in_days=0, session_id="s1")
    progress = store.load_progress(old)
    asked = progress.pop("review")
    progress["left_off"] = {"weak_spots": ["Which way does cash move?"], "open_items": ["Finds the small print dull"]}
    store.save_progress(old, progress)
    progress = memory.at_start(old)
    due = prompts._review_block(progress)
    assert "(r1, r2: from an earlier version's list" in due and "Finds the small print dull" in due, due
    progress["review"] += [{**i, "id": "r3"} for i in asked]
    assert "(r1, r2: from an earlier" in prompts._review_block(progress), "only those"


def what_they_would_keep():
    """What they said they would keep from a session is there next time, in their own words, and only if they said it."""
    sid = store.create_subject("Kept")["id"]
    first, later = "20261201-190000-aa01", "20261203-190000-aa02"
    save = dict(summary="Accruals.", next_start="Start with prepaid rent.")
    told = lambda: prompts._progress_block(store.load_progress(sid))
    ctx = context(sid, first, said=("so um I'd keep that a cost belongs to the month it is used in", "bye"))
    r = run(ctx, "save_session_summary", **save, takeaway="Always read the chapter twice.")
    assert "takeaway was left out" in r.content and not r.is_error and "would keep" not in told(), (r.content, told())
    assert run(ctx, "save_session_summary", **save, takeaway="A cost belongs to the month it is used in.").content == "Session summary saved."
    assert ('Start with prepaid rent.\nWhat they said they would keep from it: "A cost belongs to the month it is used in."' in told()), told()
    run(ctx, "save_session_summary", **{**save, "next_start": "Start with wages."})
    assert "Start with wages.\nWhat they said" in told(), "they went on for a while, and it was saved again"
    run(context(sid, later), "save_session_summary", **save)
    assert "would keep" not in told(), "it belongs to the session before"
    for said, kept in (("the debit side is where assets go up", "Assets go up on the debit side."), ("um cash is not income", "Cash isn't income."),
                       ("just that I should slow down on the word except", "Slow down when the question says 'except'.")):
        r = run(context(sid, later, said=(said, "bye")), "save_session_summary", **save, takeaway=kept)
        assert r.content == "Session summary saved." and f'keep from it: "{kept}"' in told(), (kept, r.content)


def what_a_board_gives_away():
    """What there is to see to on a board is told with the answer to the call, for the next turn: nothing is mended at once."""
    ctx = context(store.create_subject("Boards")["id"])
    r = run(ctx, "show_on_board", title="Rent", content="```rule\nA cost belongs to its month.\n```\nRent for March: ?")
    assert "Boxes: 1 Rent for March. A rule box stands beside an open question" in r.content and not r.unfinished, r.content
    assert run(ctx, "show_on_board", mode="change", changes=[["?", "900"]]).content == "The board now shows it."
    guides = [next(t["description"] for t in some if t["name"] == "show_on_board") for some in (TOOLS, DISCUSSION_TOOLS)]
    assert "- taccount: " in guides[0] and "- taccount: " not in guides[1] and "- timeline: " in guides[1], "a club keeps no books"


def what_was_said():
    """Quotations are held against what the learner said, give or take what a tidy one leaves out."""
    said = ["so um I think the the gain is, it's recognised when you sell it", "not when the price goes up", "yes"]
    assert tools.was_said("The gain is recognised when you sell it", said)
    assert tools.was_said("recognised when you sell it, not when the price goes up", said), "over two messages"
    assert not tools.was_said("Losses are carried back two years", said) and not tools.was_said("", said)


if __name__ == "__main__":
    for check in (spacing, reasons_for_misses, what_a_status_takes, a_name_for_a_topic, missed_again, wishes, promises,
                  the_instructions, what_it_knows, what_they_would_keep, what_a_board_gives_away, what_was_said):
        check()
        print(f"  {check.__name__}")
    assert json.dumps(TOOLS) and plan and today
    print("teaching ok")
