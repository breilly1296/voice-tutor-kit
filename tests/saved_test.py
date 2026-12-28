"""Data saved by an earlier version of the app (tests/fixtures/saved, made up) opens unchanged: nothing in it is lost or
rewritten by being looked at, a session goes on with exactly what it had, and what is added leaves the rest as it was.

    .venv\\Scripts\\python tests\\saved_test.py
"""

import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

DATA = Path(tempfile.mkdtemp())
os.environ.update(TUTOR_DATA_DIR=str(DATA), ANTHROPIC_API_KEY="", ELEVENLABS_API_KEY="")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tutor import attachments, cost, store  # noqa: E402

shutil.copytree(Path(__file__).parent / "fixtures" / "saved" / "subjects", DATA / "subjects")
COURSE, CLUB, SESSION = "bookkeeping-basics", "letters", "20261202-190000-aa02"


def files():
    return {p.relative_to(DATA).as_posix(): p.read_bytes() for p in (DATA / "subjects").rglob("*") if p.is_file()}


def test_reading():
    before = files()
    assert [s["name"] for s in store.list_subjects()] == ["Bookkeeping Basics", "Letters"] and not store.damaged_subjects()
    prog = store.load_progress(COURSE)
    assert [(t["module"], t["status"]) for t in prog["topics"]] == [("F1-M1 Cash", "Demonstrated"),
                                                                    ("Ch. 4 Coûts", "Not started")]
    assert prog["left_off"]["next_start"] == "Start with accruals" and len(prog["log"]) == 1 and len(prog["review"]) == 2
    (idea,) = store.load_ideas(CLUB)
    assert [q["text"] for q in idea["quotes"]] == ["The silence is the answer."], idea
    (material,) = store.load_material_records(COURSE)
    assert material["pages"] == ["Revenue is earned."] and store.own_original(COURSE, material).name == "Notes.txt", material

    where, said = store.find_transcript(SESSION)
    state = store.find_session_state(SESSION)
    assert where == COURSE and len(said) == 2 and not state["ended"]
    sent = attachments.expand(COURSE, SESSION, state["messages"])
    # To the byte: Claude ties its earlier reasoning to the conversation it was part of, and keeps that in its cache.
    assert hashlib.sha256(json.dumps(sent, sort_keys=True).encode()).hexdigest()[:16] == "457375300199b839"
    assert len(attachments.drop_remote(COURSE, SESSION)) == 0
    assert files() == before, "looking at it changed a file"
    print("ok  data saved by an earlier version opens, and a session goes on with exactly what it had")


def test_writing():
    before = files()
    topic, was, created = store.set_topic(COURSE, "F1-M1", "petty cash", "Retention confirmed", "Cold.",
                                          "20261209-190000-aa03")
    assert not created and was["note"] == "Alone.", (topic, was)
    # That version didn't write down when "where you left off" is from. A session from before it that is closed only now, by this
    # version, doesn't put its older one in its place; one that began later does.
    kept = store.load_progress(COURSE)["left_off"]["next_start"]
    assert store.save_left_off(COURSE, "Start with cash", [], [], "20261124-190000-aa01", as_of=9e9) is False
    assert kept and store.load_progress(COURSE)["left_off"]["next_start"] == kept
    store.save_left_off(COURSE, "Start with deferrals", [], ["read chapter 3"], "20261209-190000-aa03", as_of=1.0)
    store.add_log(COURSE, "20261209-190000-aa03", ["F1-M1 Cash"], "Deferrals.", 20)
    prog = store.load_progress(COURSE)
    assert prog["topics"][0]["history"] == [{"updated": "2026-12-01", "status": "Demonstrated", "note": "Alone."}]
    assert [e["summary"] for e in prog["log"]] == ["Deferrals.", "Petty cash."] and len(prog["review"]) == 2
    assert prog["left_off"]["next_start"] == "Start with deferrals"
    # That version kept only the last of the reader's words with an idea. The others are in the sessions: they are put back
    # once, when the app starts.
    assert store.restore_all_quotes() == 1 and store.restore_all_quotes() == 0
    said = ["She never says why.", "The silence is the answer."]
    assert [q["text"] for q in store.load_ideas(CLUB)[0]["quotes"]] == said
    kept = [p.read_bytes() for p in (DATA / "subjects" / CLUB / "snapshots").rglob("ideas.json")]
    assert kept == [before[f"subjects/{CLUB}/ideas.json"]], "the notebook as it was is kept"
    store.save_idea(CLUB, idea_id="idea-1", quotes=["He kept the envelope."])
    assert store.restore_all_quotes() == 0
    assert [q["text"] for q in store.load_ideas(CLUB)[0]["quotes"]] == [*said, "He kept the envelope."]
    assert "purpose" not in store.get_subject(COURSE)
    assert store.update_subject(COURSE, purpose="exam")["purpose"] == "exam" == store.get_subject(COURSE)["purpose"]
    assert store.update_subject(COURSE, name="Bookkeeping")["purpose"] == "exam" and store.get_subject(COURSE)["description"]
    for attempt in (lambda: store.update_subject(COURSE, purpose="fun"), lambda: store.create_subject("X", purpose="fun")):
        try:
            attempt()
            raise AssertionError("this should have been refused")
        except ValueError as e:
            assert "Unknown purpose 'fun'" in str(e)
    new = attachments.save(COURSE, SESSION, "more.txt", b"Prepaid rent")
    assert len(list(attachments.files_dir(COURSE, SESSION).glob("*.json"))) == 8 and new["name"] == "more.txt"
    cost.fill()
    assert [m["by"]["session"] for m in cost.spent(1)["months"]] == [0.25], cost.spent(1)
    changed = {n for n, data in files().items() if before.get(n) != data and "/snapshots/" not in n and new["id"] not in n}
    assert changed == {f"subjects/{COURSE}/subject.json", f"subjects/{COURSE}/progress.json",
                       f"subjects/{CLUB}/ideas.json"}, changed
    kept = [p.read_bytes() for p in (DATA / "subjects" / COURSE / "snapshots").rglob("progress.json")]
    assert kept == [before[f"subjects/{COURSE}/progress.json"]], "as it was before the first change of the day"
    print("ok  what is added to it leaves the rest as it was")


if __name__ == "__main__":
    test_reading()
    test_writing()
    print("Saved data tests passed.")
