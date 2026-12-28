"""What is kept between sessions, as the page reaches it: notes on how they like to be taught, what is to come back, a book
club's ideas, and past sessions to look back at; and what the tutor is told of the time and of its promises. No API calls.

    .venv\\Scripts\\python tests\\remember_test.py
"""

import json
import os
import sys
import tempfile
from pathlib import Path

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="test-key-not-used", ELEVENLABS_API_KEY=" ")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from tutor import log as logs  # noqa: E402
from tutor import memory, plan, server, store  # noqa: E402
from tutor.session import TutorSession  # noqa: E402

web = TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"})


def kept(sid):
    return web.get(f"/api/subjects/{sid}").json()["memory"]


def notes(sid):
    at = f"/api/subjects/{sid}/notes"
    here = web.post(at, json={"text": "  Show me a picture  before the formula. "}).json()
    all_over = web.post(at, json={"text": "Use miles, not kilometers.", "everywhere": True}).json()
    assert {n["text"] for n in kept(sid)["notes"]} == {"Use miles, not kilometers.", "Show me a picture before the formula."}
    other = store.create_subject("Payroll")["id"]
    assert [n["id"] for n in kept(other)["notes"]] == [all_over["id"]], "one of the two holds in every subject"
    for n, words in ((here, "Draw it first."), (all_over, "Use feet and miles.")):
        assert web.patch(f"{at}/{n['id']}", json={"text": words}).json()["text"] == words
    assert {n["text"] for n in kept(sid)["notes"]} == {"Draw it first.", "Use feet and miles."}
    assert web.post(at, json={"text": "  "}).status_code == 400 and web.patch(f"{at}/n99", json={"text": "x"}).status_code == 404
    for n in (here, all_over):
        assert web.delete(f"{at}/{n['id']}").status_code == 200 and web.delete(f"{at}/{n['id']}").status_code == 404
    assert kept(sid)["notes"] == [] == kept(other)["notes"]
    print("ok  notes on how they like to be taught can be added, changed and taken away, for one subject or for all")


def review(sid):
    at = f"/api/subjects/{sid}/review"
    item = web.post(at, json={"ask": "Why is an accrual not a deferral?"}).json()
    assert [i["id"] for i in kept(sid)["due"]] == [item["id"]] and kept(sid)["waiting"] == []
    later, _ = memory.add_review(sid, "question", "What does the matching rule match?", in_days=3)
    assert [i["id"] for i in kept(sid)["waiting"]] == [later["id"]]
    assert web.post(at, json={"ask": ""}).status_code == 400
    assert web.delete(f"{at}/{item['id']}").status_code == 200 and web.delete(f"{at}/{item['id']}").status_code == 404
    assert kept(sid)["due"] == []
    print("ok  they can put a question on the list for next time, and take one off it")


def ideas():
    club = store.create_subject("The Odyssey", style="discussion")["id"]
    idea = store.save_idea(club, title="Coming home changed", idea="Home isn't where you left it.", form="essay")[0]["id"]
    at = f"/api/subjects/{club}/ideas/{idea}"
    changed = web.patch(at, json={"title": "Coming home a stranger", "draft": "He walks in as a beggar.\n\nNobody knows him."}).json()
    assert changed["title"] == "Coming home a stranger" and changed["draft"].startswith("He walks in"), changed
    r = web.get(f"/api/subjects/{club}/ideas.md")
    assert "Coming home a stranger" in r.text and "Nobody knows him." in r.text and "attachment" in r.headers["content-disposition"]
    assert web.patch(f"/api/subjects/{club}/ideas/none", json={"title": "x"}).status_code == 404
    assert web.delete(at).status_code == 200 and web.delete(at).status_code == 404
    print("ok  a writing idea can be renamed and drafted, taken along as a file, and removed")


def looking_back(sid):
    s = TutorSession(sid, focus="Accruals")
    s.messages += [{"role": "user", "content": [{"type": "text", "text": "[The learner has just opened the session.]\nIt's a debit"}]},
                   {"role": "assistant", "content": [{"type": "text", "text": "Which account?"}]}]
    s.save()
    seen = web.get(f"/api/sessions/{s.id}/record").json()
    assert [(h["kind"], h["text"]) for h in seen["history"]] == [("learner", "It's a debit"), ("tutor", "Which account?")], seen

    # Without its saved state (a session from before there was one, or a damaged file) the transcript is read instead.
    old = "20261201-190000-0a1b"
    store.append_transcript(
        sid, old, {"event": "start"}, {"role": "tutor", "text": "What is an accrual?"},
        {"role": "learner", "text": "Something you", "files": []}, {"role": "tutor", "text": "Go on."},
        {"role": "learner", "text": "Something you owe already", "replaces_last": True, "files": ["Bill.png"]},
        {"tool": "show_on_board", "input": {"content": "**Accrual**: owed, not paid yet", "mode": "replace"}},
        {"role": "tutor", "text": "That's it."}, {"event": "end", "minutes": 12})
    seen = web.get(f"/api/sessions/{old}/record").json()
    said = [(h["kind"], h.get("text") or "") for h in seen["history"] if h["kind"] != "board"]
    assert said == [("tutor", "What is an accrual?"), ("learner", "Something you owe already"), ("tutor", "That's it.")], said
    assert seen["minutes"] == 12 and seen["ended"] and seen["history"][1]["files"] == [{"name": "Bill.png"}], seen
    board = next(h for h in seen["history"] if h["kind"] == "board")
    assert "owed, not paid yet" in board["html"], board
    assert web.get("/api/sessions/20200101-000000-aaaa/record").status_code == 404
    print("ok  a past session can be read again, with its saved state or without")


def time_and_promises(sid):
    warned = []
    logs.log.addFilter(lambda r: warned.append(r.getMessage()) or True)
    course = {"title": "Bookkeeping", "provider": "Shop", "units": [{"code": "U1", "title": "Basics", "modules": [
        {"code": "U1-M1", "title": "Accounts", "videos": 3, "video_min": 200, "mcqs": 20}]}]}
    plan.save_course_text(sid, json.dumps(course))
    plan.build(sid, (plan.study_date() + plan.timedelta(days=60)).isoformat(), 60, 60)  # (the same at a weekend: an hour is left)
    s = TutorSession(sid)
    memory.add_review(sid, "promise", "Come back to [why] rent is accrued.", in_days=0, session_id=s.id)
    memory.add_review(sid, "question", "Not a promise", in_days=0)
    note = s._time_note(20)
    assert "About 1 hour of today's planned study is left" in note or "60 minutes of today's planned study is left" in note, note
    assert "come back to this, and haven't yet:" in note and "(why) rent is accrued" in note and "Not a promise" not in note, note
    assert note.count("[") == 1 and note.count("]") == 1 and not [w for w in warned if "time note" in w], (note, warned)
    # Not what it has put to them already, nor what it has only just promised for next time.
    owed = memory.due(store.load_progress(sid))[0]
    memory.add_review(sid, "promise", "Start with prepaid rent", session_id=s.id)
    memory.record_review(sid, owed["id"], "helped", s.id)
    assert "haven't yet" not in s._time_note(20), s._time_note(20)
    print("ok  now and then the tutor is told how the day's plan stands, and what it said it would come back to")


if __name__ == "__main__":
    subject = store.create_subject("Bookkeeping Basics")["id"]
    notes(subject)
    review(subject)
    ideas()
    looking_back(subject)
    time_and_promises(subject)
    print("remember_test: all checks passed")
