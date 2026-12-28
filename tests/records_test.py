"""What the learner changes by hand on the Progress tab, as the page asks for it: what was there comes back on Undo exactly as
it was, the tutor of an open session is told, a list of topics says what came in, and nobody's words are lost when a draft
has been added to from two sides. No API calls.

    .venv\\Scripts\\python tests\\records_test.py
"""

import io
import json
import os
import sys
import tempfile
from datetime import timedelta
from pathlib import Path

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="test-key-not-used", ELEVENLABS_API_KEY=" ")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from tutor import memory, plan, prompts, records, server, shared, store  # noqa: E402

web = TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"})
MODULE = "A1-M1 Debits and credits"


class Tutor:
    """An open session, as far as shared.tell_tutor knows one."""

    def __init__(self, subject_id):
        self.id, self.subject_id, self.ended, self.closing, self.told = "s1", subject_id, False, False, []

    def tell(self, note):
        self.told.append(note)


def told(tutor):
    """What it was told since the last time this was asked."""
    said, tutor.told = tutor.told, []
    return " ".join(said)


def on_disk(subject_id, name="progress.json"):
    return json.loads((store.subject_dir(subject_id) / name).read_text("utf-8"))


def undo(subject_id, answer, status=200):
    r = web.post(f"/api/subjects/{subject_id}/undo/{answer.json()['undo']}")
    assert r.status_code == status, r.text
    return r


def topics(sid, tutor):
    at = f"/api/subjects/{sid}/topic"
    store.import_topics(sid, [{"section": "A1", "module": MODULE, "topic": t} for t in ("Normal balances", "Trial balance")])
    store.set_topic(sid, MODULE, "Normal balances", "Practised with support", "Needed a hint on contra accounts.", "s0")
    store.set_topic(sid, MODULE, "Normal balances", "Demonstrated", "Solved the Northwind Repairs entry alone.", "s1",
                    words="cash goes down so it's a credit")
    before = on_disk(sid)
    r = web.put(at, json={"module": MODULE, "topic": "Normal balances", "status": "In progress"})
    now = on_disk(sid)["topics"][0]
    assert r.json()["status"] == now["status"] == "In progress" and "demonstrated" not in now and "words" not in now, now
    assert '"Normal balances" (A1-M1 Debits and credits) to "In progress" themselves; it was "Demonstrated"' in told(tutor)
    undo(sid, r)
    assert on_disk(sid) == before, "status, note, words, dates and history are what they were"
    assert "They took that back" in told(tutor)
    undo(sid, r, 409)

    # The tutor has recorded something on the same topic since: that isn't undone along with it.
    r = web.put(at, json={"module": MODULE, "topic": "Normal balances", "status": "In progress"})
    store.set_topic(sid, MODULE, "Normal balances", "Practised with support", "Got it with the rule on the board.", "s2")
    assert "changed again since" in undo(sid, r, 409).json()["detail"]
    assert on_disk(sid)["topics"][0]["note"] == "Got it with the rule on the board."
    r = web.put(at, json={"module": MODULE, "topic": "Contra accounts", "status": "In progress"})
    assert [t["topic"] for t in on_disk(sid)["topics"]] == ["Normal balances", "Trial balance", "Contra accounts"]
    undo(sid, r)
    assert [t["topic"] for t in on_disk(sid)["topics"]] == ["Normal balances", "Trial balance"], "a topic it made goes again"
    assert web.put(at, json={"module": MODULE, "topic": "Trial balance", "status": "Mastered"}).status_code == 400
    other = store.create_subject("Payroll")["id"]
    r = web.put(at, json={"module": MODULE, "topic": "Trial balance", "status": "Demonstrated"})
    assert web.post(f"/api/subjects/{other}/undo/{r.json()['undo']}").status_code == 409, "only in the subject it was made in"
    undo(sid, r)
    print("ok  a status changed by hand is told to the tutor, and Undo puts the topic back exactly, unless it has moved on since")


def corrected(sid, tutor):
    at, wrong = f"/api/subjects/{sid}/topic/note", "Knows: take the same off both and a ratio moves toward 1."
    right = "Taking the same off both moves a ratio away from 1."
    store.set_topic(sid, MODULE, "Ratios", "Practised with support", wrong, "s0", words="it gets closer to one")
    store.set_topic(sid, MODULE, "Ratios", "In progress")  # (set by the learner: the tutor's note is in the history now, too)
    before, asked = on_disk(sid), {"module": MODULE, "topic": "Ratios"}

    def topic(progress=None):
        return next(t for t in (progress or on_disk(sid))["topics"] if t["topic"] == "Ratios")
    r = web.put(at, json={**asked, "note": f" {right}\n"})
    was, now = topic(before), topic()
    assert wrong not in json.dumps(on_disk(sid)) and now["note"] == now["history"][-1]["note"] == right, now
    today = store.study_date().isoformat()
    assert {k: v for k, v in now.items() if k not in ("note", "history")} == {
        **{k: v for k, v in was.items() if k not in ("note", "history")}, "corrected": today}, "its status and dates stay"
    assert f'put right what you had noted of "Ratios" (A1-M1 Debits and credits). The note says now: {right}' in told(tutor)
    undo(sid, r)
    assert on_disk(sid) == before and "has the note it had before" in told(tutor)
    r = web.put(at, json={**asked, "note": "  "})
    assert topic()["note"] == "" and "took away what you had noted" in told(tutor)
    store.set_topic(sid, MODULE, "Ratios", "Demonstrated", "Said alone which way it moves.", "s3")
    assert "corrected" not in topic(), "a new note is the tutor's own again"
    undo(sid, r, 409)
    assert web.put(at, json={**asked, "topic": "Rates", "note": "x"}).status_code == 404
    print("ok  a wrong note on a topic can be put right, wherever it stands, and the tutor is told")


def past_sessions(sid):
    other, old = "20261214-190000-aa04", "20261215-190000-aa05"
    for session in (other, old):
        store.append_transcript(sid, session, {"role": "learner", "text": "Hello."})
        store.add_log(sid, session, [], "Ratios.", 20)
    folder = store.session_log_path(sid, old).parent
    (folder / f"{old}.state.json").write_text(json.dumps({"id": old, "subject_id": sid, "ended": True}), "utf-8")
    (folder / f"{old}-files").mkdir()
    (folder / f"{old}-files" / "photo.png").write_bytes(b"x")
    gone, stays = f"/api/sessions/{old}/record", sorted(p.name for p in folder.iterdir() if old not in p.name)
    memory.opened(sid, old)
    assert "isn't closed yet" in web.delete(gone).json()["detail"] and (folder / f"{old}-files" / "photo.png").exists()
    memory.closed(sid, old)
    assert web.delete(gone).json() == {"ok": True}
    assert sorted(p.name for p in folder.iterdir()) == stays, "every file of it is gone, and nothing else"
    assert web.get(gone).status_code == web.delete(gone).status_code == 404
    log = {e["session"]: e for e in web.get(f"/api/subjects/{sid}").json()["progress"]["log"] if e.get("session")}
    assert log[old]["erased"] and log[old]["summary"] == "Ratios." and "erased" not in log[other]
    print("ok  a past conversation is deleted with its files, and what came of the session stays")


def bringing_in(sid, tutor):
    at = f"/api/subjects/{sid}/import-topics"

    def send(name, data):
        return web.post(at, files={"file": (name, data if isinstance(data, bytes) else data.encode(), "text/csv")})
    before = on_disk(sid)["topics"]
    r = send("My topics.csv", "Section,Module,Topic,Status\nA1,A1-M1 Debits and credits,Trial balance,Demonstrated\n"
             "A2,A2-M1 Bad debts,Allowance method,practised WITH support\nA2,A2-M1 Bad debts,Write-offs,Done\n"
             ",B1-M1 Leases,Lease term,\n")
    got = r.json()
    assert (got["rows"], got["added"], got["unknown"]) == (4, 3, ["Done"]), got
    assert got["where"] == [["A2", 2], ["B1-M1 Leases", 1]], "a module stands for itself where there is no section"
    assert got["changed"] == [{"module": MODULE, "topic": "Trial balance", "here": "Not started", "listed": "Demonstrated"}], got
    kept = {t["topic"]: t["status"] for t in on_disk(sid)["topics"]}
    assert kept["Trial balance"] == "Not started" and kept["Allowance method"] == "Practised with support", kept
    assert kept["Write-offs"] == "Not started" and "3 new in the tracker, in A2, B1-M1 Leases" in told(tutor)
    store.set_topic(sid, "A2-M1 Bad debts", "Write-offs", "In progress", "Begun.")
    undo(sid, r)
    left = on_disk(sid)["topics"]
    assert left[:-1] == before and left[-1]["topic"] == "Write-offs", "what has been worked on since stays"
    again = send("My topics.csv", "Module,Topic\nA2-M1 Bad debts,Write-offs\n").json()
    assert (again["added"], again["where"], again["undo"]) == (0, [], None), again

    from openpyxl import Workbook
    book, buf = Workbook(), io.BytesIO()
    book.active.append(["Module", "Topic"])
    book.active.append(["B1-M1 Leases", "Lease term"])
    book.save(buf)
    assert send("topics.XLSX", buf.getvalue()).json()["added"] == 1
    book, long = Workbook(write_only=True), io.BytesIO()
    sheet = book.create_sheet()
    for n in range(20_001):  # (more than is looked through: the file is let go of before its end)
        sheet.append([n, "x"])
    book.save(long)
    for name, data, why in (("notes.csv", "Date,Amount\n1,2\n", "Module and Topic"), ("topics.pdf", "x", ".xlsx or .csv"),
                            ("long.xlsx", long.getvalue(), "Module and Topic"),
                            ("odd.a?b", "x", ".xlsx or .csv"), ("broken.xlsx", b"PK\x03\x04 not a workbook", "")):
        r = send(name, data)
        assert r.status_code == 400 and why in r.json()["detail"] and "tracker.xlsx" not in r.json()["detail"], (name, r.text)
    print("ok  a list of topics says what came in and where, what it didn't understand, and can be taken back")


def other_statuses(sid, tutor):
    """A list in which topics that are here already have other statuses."""
    at, module, began = f"/api/subjects/{sid}/import-topics", "A3-M1 Cash", "20261201-180000-0001"
    today = store.study_date().isoformat()

    def now(name):
        return next(t for t in on_disk(sid)["topics"] if t["topic"] == name)
    store.import_topics(sid, [{"module": module, "topic": t} for t in ("Petty cash", "Cheques", "Bank charges")])
    store.set_topic(sid, module, "Cheques", "In progress", "Begun.", session_id=began)
    store.set_topic(sid, module, "Overdrafts", "In progress", "Begun.", session_id=began)
    store.set_topic(sid, module, "Reconciling", "Demonstrated", "Two alone.", session_id=began, words="that cheque is still out")
    noted, before = now("Reconciling"), on_disk(sid)["topics"]
    listed = ("Module,Topic,Status\na3-m1 CASH:,petty cash,demonstrated\nA3-M1 Cash,Petty cash,In progress\nA3-M1 Cash,Cheques,\n"
              "A3-M1 Cash,Overdrafts,Done\nA3-M1 Cash,Reconciling,Not started\nA3-M1 Cash,Bank charges,Practised with support\n")
    got = web.post(at, files={"file": ("cash.csv", listed.encode(), "text/csv")}).json()
    assert [(c["topic"], c["here"], c["listed"]) for c in got["changed"]] == [
        ("Petty cash", "Not started", "Demonstrated"), ("Reconciling", "Demonstrated", "Not started"),
        ("Bank charges", "Not started", "Practised with support")], got["changed"]
    assert (got["added"], got["unknown"]) == (0, ["Done"]) and on_disk(sid)["topics"] == before, "only said so far"

    store.set_topic(sid, module, "Bank charges", "In progress", "Begun.")  # while they were looking at it
    before, saves, save = on_disk(sid)["topics"], [], store.save_progress
    told(tutor)
    store.save_progress = lambda *of: (saves.append(1), save(*of))
    r = web.post(f"{at}/statuses", json=got["changed"])
    store.save_progress = save
    assert r.json()["taken"] == 2 and len(saves) == 1 and now("Bank charges")["status"] == "In progress", r.text
    assert now("Petty cash") == {"section": "", "module": module, "topic": "Petty cash", "status": "Demonstrated", "note": "",
                                 "updated": today, "demonstrated": today, "by": "list"}, now("Petty cash")
    kept = {k: v for k, v in noted.items() if k in ("updated", "status", "note", "words", "session")}
    assert now("Reconciling") == {"section": "", "module": module, "topic": "Reconciling", "status": "Not started",
        "note": "Two alone.", "session": began, "updated": today, "by": "list", "history": [kept]}, now("Reconciling")
    said = told(tutor)
    assert '"Petty cash" (A3-M1 Cash) is now "Demonstrated" and "Reconciling" (A3-M1 Cash) is now "Not started".' in said, said
    assert "  - Petty cash: Demonstrated [from their own list, " in prompts._progress_block(on_disk(sid))
    undo(sid, r)
    assert on_disk(sid)["topics"] == before and "have the status they had before" in told(tutor)

    r = web.post(f"{at}/statuses", json=got["changed"])
    store.set_topic(sid, module, "Petty cash", "Retention confirmed", "Still there.")
    assert "by" not in now("Petty cash") and now("Petty cash")["history"][-1]["by"] == "list", "where it came from stays known"
    undo(sid, r)
    assert now("Petty cash")["note"] == "Still there." and now("Reconciling") == noted, "what has been worked on since stays"
    one = {"module": module, "topic": "Cheques", "here": "In progress"}
    assert web.post(f"{at}/statuses", json=[one | {"listed": "Done"}]).json() == {"taken": 0, "undo": None}
    r = web.post(f"{at}/statuses", json=[one | {"listed": "Demonstrated"}])
    store.set_topic(sid, module, "Cheques", "In progress", "Needed a hint.")
    assert "changed again since" in undo(sid, r, 409).json()["detail"]
    print("ok  statuses that differ in a list are said, taken over in one go if they want, and can be taken back")


def notes(sid, tutor):
    at = f"/api/subjects/{sid}/notes"
    memory.save_note(sid, "Show me a picture before the formula.")
    memory.save_note(None, "Use miles, not kilometers.")
    mine = web.post(at, json={"text": "Don't tell me the answer too soon."}).json()
    assert mine["by"] == "learner" and f"{mine['id']}. Go by it from now on: Don't tell me" in told(tutor)
    changed = web.patch(f"{at}/{mine['id']}", json={"text": "Never tell me the answer."}).json()
    assert changed["id"] == mine["id"] and "It says now: Never tell me the answer." in told(tutor)

    moved = web.patch(f"{at}/{mine['id']}", json={"text": "Never tell me the answer.", "everywhere": True}).json()
    assert moved["id"].startswith("a") and [n["text"] for n in memory.everywhere()][-1] == "Never tell me the answer."
    assert [n["id"] for n in on_disk(sid)["notes"]] == ["n1"], "it is on one of the two lists, not on both"
    back = web.patch(f"{at}/{moved['id']}", json={"text": "Never tell me the answer.", "everywhere": False}).json()
    assert back["id"].startswith("n") and len(memory.everywhere()) == 1
    told(tutor)

    for note_id, read in (("n1", lambda: on_disk(sid)["notes"]), ("a1", memory.everywhere)):
        before = read()
        r = web.delete(f"{at}/{note_id}")
        assert len(read()) == len(before) - 1 and "no longer holds" in told(tutor)
        undo(sid, r)
        assert read() == before and before[0]["by"] == "tutor", "its place, its day and whose it was"
        assert "holds again" in told(tutor)
    r = web.delete(f"{at}/{back['id']}")
    taken = web.post(at, json={"text": "One question at a time."}).json()
    assert taken["id"] == back["id"], "(a new note gets the number of the one just deleted)"
    undo(sid, r)
    kept = {n["text"]: n["id"] for n in on_disk(sid)["notes"]}
    assert len(set(kept.values())) == 3 and "Never tell me the answer." in kept, kept
    assert web.delete(f"{at}/n99").status_code == web.patch(f"{at}/n99", json={"text": "x"}).status_code == 404

    everywhere = store.DATA_DIR / "learner.json"  # after a change by hand it holds something else: which file that is, is said
    whole = everywhere.read_bytes()
    everywhere.write_text('["Use miles, not kilometers."]', encoding="utf-8")
    r = web.get(f"/api/subjects/{sid}")
    assert r.status_code == 500 and r.json()["detail"].startswith("learner.json in"), r.text
    everywhere.write_bytes(whole)
    print("ok  notes: what the learner writes reaches the tutor, can hold for one subject or all, and a deleted one comes back")


def review(sid, tutor):
    at, today = f"/api/subjects/{sid}/review", store.study_date()
    item, _ = memory.add_review(sid, "misconception", "Northwind Repairs pays rent ahead. What is it? An asset.", "a debt",
                                "Prepaid rent", 0, "s0")
    before = on_disk(sid)
    r = web.delete(f"{at}/{item['id']}")
    assert item["id"] not in [i["id"] for i in web.get(f"/api/subjects/{sid}").json()["memory"]["due"]]
    assert f"took {item['id']} off the review list" in told(tutor)
    undo(sid, r)
    assert on_disk(sid) == before and f"put {item['id']} back" in told(tutor)
    mine = web.post(at, json={"ask": "Why is rent paid ahead an asset?"}).json()
    assert mine["from"] == "" and mine["due"] == today.isoformat() and "Why is rent paid ahead" in told(tutor)

    has = web.get(f"/api/subjects/{sid}").json()["memory"]
    assert has["today"] == today.isoformat() and has["each_time"] == memory.SHOWN and has["gaps"] == [1, 7, 21], has
    course = {"title": "Bookkeeping", "provider": "Shop", "units": [{"code": "A1", "title": "Basics", "modules": [
        {"code": "A1-M1", "title": "Accounts", "videos": 3, "video_min": 60, "mcqs": 20}]}]}
    plan.save_course_text(sid, json.dumps(course))
    plan.build(sid, (today + timedelta(days=20)).isoformat(), 60, 90)
    assert web.get(f"/api/subjects/{sid}").json()["memory"]["gaps"] == [1, 1, 4], "with the exam near they are shorter"

    # A subject last studied before there was a review list: its weak spots are shown as the next session will take them in.
    old = store.create_subject("Payroll, first year")["id"]
    store.save_left_off(old, "Start with gross pay.", ["Overtime past midnight"], ["Which state's tax applies"])
    due = web.get(f"/api/subjects/{old}").json()["memory"]["due"]
    assert [i["ask"] for i in due] == ["Overtime past midnight", "Which state's tax applies"] and "review" not in on_disk(old)
    r = web.delete(f"/api/subjects/{old}/review/{due[0]['id']}")
    assert r.status_code == 200 and [i["ask"] for i in memory.due(store.load_progress(old))] == ["Which state's tax applies"]
    undo(old, r)
    assert web.get(f"/api/subjects/{old}").json()["memory"]["due"] == due
    print("ok  what comes back: taken off the list and put back, with the day it is and the gaps; also from before there was a list")


def ideas():
    club = store.create_subject("The Odyssey", style="discussion")["id"]
    tutor = shared.sessions["s2"] = Tutor(club)
    for n in range(3):
        store.save_idea(club, title=f"Idea {n + 1}", idea="Home isn't where you left it.", quotes=[f"Words {n}"])
    before = on_disk(club, "ideas.json")
    r = web.delete(f"/api/subjects/{club}/ideas/idea-2")
    assert len(store.load_ideas(club)) == 2 and 'removed idea-2, "Idea 2"' in told(tutor)
    undo(club, r)
    assert on_disk(club, "ideas.json") == before
    r = web.delete(f"/api/subjects/{club}/ideas/idea-3")
    assert store.save_idea(club, title="Another", idea="Scars are proof.")[0]["id"] == "idea-3"
    undo(club, r)
    assert [(i["id"], i["title"]) for i in store.load_ideas(club)] == [
        ("idea-1", "Idea 1"), ("idea-2", "Idea 2"), ("idea-4", "Idea 3"), ("idea-3", "Another")], "neither takes the other's place"
    print("ok  a writing idea that was removed comes back with its words")

    at = f"/api/subjects/{club}/ideas/idea-1"

    def save(draft, *was):
        return web.patch(at, json={"draft": draft, "was": list(was)}).json()["draft"]
    assert save("He walks in.", "") == "He walks in."
    store.save_idea(club, idea_id="idea-1", draft="Nobody knows him.")
    assert save("He walks in as a beggar.", "He walks in.") == "He walks in as a beggar.\nNobody knows him.", "the tutor's line stays"
    assert save("He limps in.", "He walks in as a beggar.\nNobody knows him.") == "He limps in."
    # An earlier save arrived, but the page never heard so: what it wrote itself isn't taken for somebody else's.
    assert save("He limps in, late.", "He walks in.", "He limps in.") == "He limps in, late."
    store.save_idea(club, idea_id="idea-1", draft="The dog knows.")
    assert save("He limps in, too late.", "He limps in.", "He limps in, late.") == "He limps in, too late.\nThe dog knows."
    # They stopped for a moment, after a space or on a new line: that stays too, for them to type on from.
    at_end = "He limps in, too late.\nThe dog knows."
    assert save(f"{at_end} And ", at_end) == f"{at_end} And "
    store.save_idea(club, idea_id="idea-1", draft="She doesn't.")
    assert save(f"{at_end} And then\n\n", f"{at_end} And ") == f"{at_end} And then\n\n\nShe doesn't."
    assert save(f"{at_end} Then", f"{at_end} And ", f"{at_end} And then\n\n") == f"{at_end} Then\nShe doesn't.", "nor twice"
    web.patch(at, json={"draft": "Written on the phone."})
    both = save("Written on the laptop.", "He limps in, too late.\nThe dog knows.")
    assert both.startswith("Written on the laptop.") and both.endswith("Written on the phone."), both
    # What a page couldn't tell had arrived is sent again when it is next opened, and by then more has been written elsewhere.
    web.patch(at, json={"draft": "He limps in. Nobody looks up."})
    assert save("He limps in.", "", "He limps in.") == "He limps in. Nobody looks up.", "nothing twice"
    web.patch(at, json={"draft": "Written on the phone."})
    assert save("", "He limps in. Nobody looks up.") == "Written on the phone.", "cleared here, but written anew there"
    web.patch(at, json={"draft": ""})
    store.save_idea(club, idea_id="idea-1", draft="The first line.")
    assert save("Mine.", "") == "Mine.\nThe first line."
    assert web.patch(f"/api/subjects/{club}/ideas/idea-9", json={"draft": "x", "was": [""]}).status_code == 404
    print("ok  a draft added to from two sides keeps the words of both")


def kept_for_a_while(sid):
    r = web.delete(f"/api/subjects/{sid}/notes/n1")
    for _ in range(records.UNDO_KEPT):
        web.put(f"/api/subjects/{sid}/topic", json={"module": MODULE, "topic": "Trial balance", "status": "In progress"})
    assert "any more" in undo(sid, r, 409).json()["detail"] and len(records._changes) == records.UNDO_KEPT
    print("ok  only the last changes are kept for Undo")


if __name__ == "__main__":
    subject = store.create_subject("Bookkeeping Basics")["id"]
    open_one = shared.sessions["s1"] = Tutor(subject)
    topics(subject, open_one)
    bringing_in(subject, open_one)
    other_statuses(subject, open_one)
    notes(subject, open_one)
    review(subject, open_one)
    ideas()
    kept_for_a_while(subject)
    corrected(subject, open_one)
    past_sessions(subject)
    print("records_test: all checks passed")
