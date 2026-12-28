"""Offline checks for the way files come into the library, and what can be done with them there (no API calls):

- one file, one request, one answer; a kind the app can't read is turned down in words before anything is saved
- the same file, or another of the same name, is noticed; replacing a file keeps the old one in the bin
- what was on its way when the server stopped goes on by itself, and what would cost money waits for a press
- files can be stopped, tried again, sent in pieces, unlocked with a password that is kept nowhere
- pages can be looked at, as text and as printed; the learner can say what a file is
- a file another program holds open for a moment, or the app itself, is still moved to where it goes (on Windows)
- one damaged record doesn't take the others with it

    .venv\\Scripts\\python tests\\library_test.py
"""

import hashlib
import io
import json
import os
import queue
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pypdf

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
os.environ["TUTOR_DATA_DIR"] = str(tmp / "data")
os.environ["ANTHROPIC_API_KEY"] = "test-key-not-used"
os.environ["ELEVENLABS_API_KEY"] = " "
os.environ["TUTOR_IDLE_CLOSE_HOURS"] = "0"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from fastapi.testclient import TestClient  # noqa: E402

from made_library import epub  # noqa: E402
from pdf_maker import lines, make_pdf, table  # noqa: E402
from tutor import bin, extract, ingest, intake, kinds, library, pdf, reader, server, store  # noqa: E402
from tutor.session import subject_index  # noqa: E402

sid = store.create_subject("Bookkeeping Basics")["id"]
URL = f"/api/subjects/{sid}"
uploads = store.uploads_dir(sid)
told: list[str] = []  # what the tutor of an open session was told
server.sessions["open"] = SimpleNamespace(id="open", subject_id=sid, ended=False, closing=None, tell=told.append)


def app():
    return TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"})


def add(c, name, data, **query):
    return c.post(f"{URL}/materials", params=query, files={"file": (name, data, "application/octet-stream")})


def settled(c) -> dict:
    """The library once nothing is being read any more, and what is done with has gone from the disk too."""
    for _ in range(1500):
        d = c.get(f"{URL}/materials").json()
        if (not any(j["state"] in ("waiting", "reading", "reading_scan") for j in d["jobs"])
                and len(list((uploads / ".jobs").glob("*.json"))) == len(d["jobs"])):
            return d
        time.sleep(0.04)
    raise AssertionError(f"a file was still being read after a minute: {d['jobs']}")


def added(c, name, data, **query) -> dict:
    """Add a file, and return its material once it is there."""
    r = add(c, name, data, **query)
    assert r.status_code == 200, r.text
    d = settled(c)
    assert d["jobs"] == [], d["jobs"]
    return next(m for m in d["items"] if m["name"] == name)


def stored() -> list[str]:
    return sorted(p.name for p in uploads.iterdir() if p.name != ".jobs")


def job_files() -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted((uploads / ".jobs").glob("*.json"))]


def gone(c) -> None:
    for m in c.get(f"{URL}/materials").json()["items"]:
        assert c.delete(f"{URL}/materials/{m['id']}").status_code == 200
    for b in c.get(f"{URL}/materials").json()["bin"]:
        assert c.delete(f"{URL}/bin/{b['id']}").status_code == 200


# Reading can be held up at a page, to see what happens meanwhile.
hold, held, dying = threading.Event(), threading.Event(), threading.Event()
hold.set()
here: list[str] = []  # the files read in this process: small ones of plain text
_read = kinds.read


def held_up(path, name, first=1):
    here.append(name)
    for event in _read(path, name, first):
        yield event
        if not hold.is_set() and event.get("n") == 2:
            held.set()
            while not hold.wait(0.02):
                if dying.is_set():
                    raise SystemExit


kinds.read = held_up


def server_ends() -> None:
    """What is left of a server that was ended: the files. Whatever it was doing stops where it is."""
    dying.set()
    intake._line.put((-1, -1, sys.exit, ()))
    if intake._worker:
        intake._worker.join(30)
        assert not intake._worker.is_alive()
    intake._reader.close()
    intake._line, intake._worker = queue.PriorityQueue(), None
    for memory in (intake.jobs, intake.changes, intake._awake, intake._tidied, store._summaries, bin._entries):
        memory.clear()
    dying.clear()
    hold.set()
    held.clear()


NOTES = b"# Accruals\n\nWages earned but not yet paid are accrued.\n\n# Prepayments\n\nRent paid ahead is an asset."
LONG = "\n\n".join(f"Paragraph {i}: Northwind Repairs books invoice {i} on the day the work is done." for i in range(300)).encode()

with app() as c:
    # --- One file, one request --------------------------------------------------------------------------------
    r = add(c, "Week 5 notes.md", NOTES)
    assert r.status_code == 200, r.text
    job = r.json()
    assert job["name"] == "Week 5 notes.md" and job["state"] == "waiting" and job["bytes"] == len(NOTES), job
    d = settled(c)
    assert [m["name"] for m in d["items"]] == ["Week 5 notes.md"] and d["jobs"] == [], d
    m = d["items"][0]
    assert (m["id"], m["kind"], m["bytes"], m["called"], m["headings"], m["offer"]) == \
        ("week-5-notes", "text", len(NOTES), "Week 5 notes", 2, None), m
    assert m["added"][:10] == datetime.now().isoformat()[:10]
    assert stored() == ["week-5-notes.md"] and job_files() == [], (stored(), job_files())
    assert told == ['Added to the materials: "Week 5 notes", 1 page. You can search it now.'], told
    assert subject_index(sid).search("prepayments")
    assert d["totals"] == {"files": 1, "pages": 1, "empty": 0, "pictures": 0}, d["totals"]
    some = {"pictures": [3, 4], "page_count": 5, "damaged": []}
    assert [intake._searchable({**some, "kind": kind}) for kind in ("pdf", "pptx")] == [
        "You can search it now, but for 2 pages of pictures: view_page shows those.",
        "You can search it now, but for 2 pages of pictures: you can't see those."]
    assert ".docx" in d["accepts"] and "save it as" in d["save_as"][".doc"].lower(), d["save_as"]
    # The page works out what so many pages cost, and gets the same as the server does.
    assert [round(n * d["page_dollars"], 2) for n in (1, 6, 250)] == [reader.estimate(n)["dollars"] for n in (1, 6, 250)], d["page_dollars"]
    assert [x["name"] for x in c.get(URL).json()["materials"]] == ["Week 5 notes.md"], "the other tabs' list"
    print("ok  a file is added: a job, then a material the tutor can search and has been told of")

    # --- Turned down in words, with nothing left behind -------------------------------------------------------
    for name, data, code, words in (("Essay.doc", b"x", "kind", "save it as .docx or PDF"),
                                    ("Photo.jpg", b"x", "kind", "conversation"), ("README", b"x", "kind", "Rename it"),
                                    ("Lecture.xyz", b"x", "kind", "It takes PDF"), ("Nothing.txt", b"", "empty", "This file is empty."),
                                    ("../../subject.json/..", b"x", "kind", "Rename it")):
        r = add(c, name, data)
        assert r.status_code == 400 and r.json()["detail"]["code"] == code and words in r.json()["detail"]["message"], (name, r.text)
    limit, intake.MAX_BYTES = intake.MAX_BYTES, 2 * 2**20
    r = add(c, "Big.txt", b"word " * 2**19)
    assert r.status_code == 400 and "takes files of up to 2 MB" in r.json()["detail"]["message"], r.text
    intake.MAX_BYTES = limit
    assert stored() == ["week-5-notes.md"] and job_files() == [] and settled(c)["jobs"] == []
    assert add(c, "a/b\\c.md", b"# Paths\n\nA name is only a name.").json()["name"] == "c.md"
    assert settled(c)["items"][0]["name"] == "c.md" and stored() == ["c.md", "week-5-notes.md"]
    quoted = add(c, 'On "paths".md', b"# Marks\n\nThe quotation marks are part of the name.").json()
    assert quoted["name"] == 'On "paths".md', quoted
    settled(c)
    c.delete(f"{URL}/bin/{c.delete(f'{URL}/materials/on-paths').json()['bin_id']}")
    c.delete(f"{URL}/materials/c")
    print("ok  what can't be read is turned down in words, and nothing of it is kept")

    # --- The same file, and another of the same name ----------------------------------------------------------
    r = add(c, "Copy of week 5.md", NOTES)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "same_content", r.text
    assert r.json()["detail"]["message"] == "You already have this file." and r.json()["detail"]["existing"]["id"] == "week-5-notes"
    assert stored() == ["week-5-notes.md"] and settled(c)["jobs"] == []

    assert c.patch(f"{URL}/materials/week-5-notes", json={"title": "Week 5", "role": "notes"}).status_code == 200
    newer = NOTES.replace(b"asset", b"current asset")
    r = add(c, "Week 5 Notes.md", newer)
    detail = r.json()["detail"]
    assert r.status_code == 409 and detail["code"] == "same_name" and detail["choices"] == ["replace", "keep_both"], r.text
    assert detail["message"].startswith("You already have a file called Week 5 Notes.md from ") and detail["existing"]["title"] == "Week 5"
    asked = settled(c)["jobs"]
    assert [j["state"] for j in asked] == ["asking"] and asked[0]["id"] == detail["job"]["id"], asked
    told.clear()
    r = c.post(f"{URL}/jobs/{asked[0]['id']}/answer", json={"choice": "replace"})
    assert r.status_code == 200 and r.json()["state"] in ("waiting", "reading"), r.text
    d = settled(c)
    assert [(m["id"], m["title"], m["role"]) for m in d["items"]] == [("week-5-notes", "Week 5", "notes")], d["items"]
    assert [(b["material"], b["why"], b["bytes"]) for b in d["bin"]] == [("week-5-notes", "replaced", len(NOTES)), ("c", "removed", 31)]
    assert told == ['A newer version of "Week 5" is in the materials, 1 page. You can search it now.'], told
    assert "current asset" in subject_index(sid).search("rent")[0]["snippet"] and stored() == ["week-5-notes.md"]
    assert (uploads / "week-5-notes.md").read_bytes() == newer

    r = add(c, "Week 5 notes.md", NOTES + b"\n\nMore.", keep_both=1)
    assert r.status_code == 200 and sorted(m["called"] for m in settled(c)["items"]) == ["Week 5", "Week 5 notes"], r.text
    r = add(c, "Week 5 notes.md", NOTES + b"\n\nStill more.", keep_both=1)
    d = settled(c)
    assert sorted(m["called"] for m in d["items"]) == ["Week 5", "Week 5 notes", "Week 5 notes (2)"], "each has a name of its own"
    for m in d["items"]:
        assert subject_index(sid).file(m["called"]).record["id"] == m["id"], f"the tutor opens {m['called']} by that name"
    r = add(c, "Another name.md", NOTES + b"\n\nThe last word.", replace="week-5-notes-2")
    d = settled(c)
    assert r.status_code == 200 and sorted(m["name"] for m in d["items"]) == ["Another name.md", "Week 5 Notes.md", "Week 5 notes.md"]
    assert add(c, "Another name.md", b"x", replace="no-such").status_code == 404
    for n in range(1, 3):
        add(c, f"Harbour Street, part {n}.epub", epub("Harbour Street", [(f"Evening {n}", ["The lamps are lit."])]))
    called = sorted(m["called"] for m in settled(c)["items"] if m["kind"] == "epub")
    assert called == ["Harbour Street", "Harbour Street, part 2"], (called, "not Harbour Street (2)")
    print("ok  the same file isn't added twice; one of the same name replaces the first, or both are kept")

    # --- The bin ----------------------------------------------------------------------------------------------
    gone(c)
    assert settled(c)["bin"] == [] and stored() == []
    added(c, "Ledger.md", b"# Ledger\n\nEvery entry has two sides.")
    told.clear()
    r = c.delete(f"{URL}/materials/ledger")
    assert r.status_code == 200 and told == ['Removed from the materials: "Ledger".'], (r.text, told)
    bin_id, d = r.json()["bin_id"], settled(c)
    assert d["items"] == [] and stored() == [] and d["bin"][0]["name"] == "Ledger.md" and d["bin"][0]["pages"] == 1, d
    assert d["bin"][0]["until"] == (datetime.now() + timedelta(days=30)).date().isoformat(), d["bin"]
    assert not subject_index(sid).search("entry")
    r = c.post(f"{URL}/bin/{bin_id}/restore")
    assert r.status_code == 200 and r.json()["id"] == "ledger" and stored() == ["ledger.md"] and settled(c)["bin"] == []
    assert subject_index(sid).search("entry") and told[-1].startswith('Put back in the materials: "Ledger", 1 page.')
    assert c.post(f"{URL}/bin/{bin_id}/restore").status_code == 404
    # The very file again, after it was removed: it comes back as it was, with what had been said of it.
    c.patch(f"{URL}/materials/ledger", json={"role": "textbook"})
    c.delete(f"{URL}/materials/ledger")
    r = add(c, "Ledger.md", b"# Ledger\n\nEvery entry has two sides.")
    assert r.json()["state"] == "done" and r.json()["code"] == "restored" and r.json()["material"] == "ledger", r.text
    assert settled(c)["items"][0]["role"] == "textbook" and settled(c)["bin"] == []
    # Its place has been taken by another file meanwhile: both are there, each with a name of its own.
    old = c.delete(f"{URL}/materials/ledger").json()["bin_id"]
    added(c, "Ledger.md", b"# Ledger\n\nThis is another one.")
    back = c.post(f"{URL}/bin/{old}/restore").json()
    assert back["id"] == "ledger-2" and back["called"] == "Ledger (2)" and stored() == ["ledger-2.md", "ledger.md"], back
    # One that a newer version replaced changes places with it.
    add(c, "Ledger.md", b"# Ledger\n\nThis is the newest one.", replace="ledger")
    settled(c)
    older = next(b for b in settled(c)["bin"] if b["why"] == "replaced")
    assert c.post(f"{URL}/bin/{older['id']}/restore").json()["id"] == "ledger"
    assert "another one" in c.get(f"{URL}/materials/ledger/pages/1").json()["text"]
    newest = settled(c)["bin"]
    assert len(newest) == 1 and newest[0]["why"] == "replaced", newest
    # For good, or after its month.
    assert c.delete(f"{URL}/bin/{newest[0]['id']}").json() == {"ok": True} and settled(c)["bin"] == []
    assert c.delete(f"{URL}/bin/{newest[0]['id']}").status_code == 404 and c.delete(f"{URL}/bin/%2e%2e").status_code in (404, 405)
    old = c.delete(f"{URL}/materials/ledger-2").json()["bin_id"]
    entry = store.subject_dir(sid) / "bin" / old / "bin.json"
    entry.write_text(json.dumps({**json.loads(entry.read_text(encoding="utf-8")), "removed": "2020-01-01T10:00:00"}), encoding="utf-8")
    bin._entries.clear()
    bin.clear_old(sid)
    assert settled(c)["bin"] == [] and not entry.exists()
    print("ok  a removed file can be put back for a month, or erased for good")

    # --- Stopping, failing, trying again ----------------------------------------------------------------------
    gone(c)
    hold.clear()
    first = add(c, "Invoices.txt", LONG).json()
    assert held.wait(20)
    second = add(c, "Receipts.txt", LONG + b"\n\nReceipts.").json()
    now = {j["name"]: j for j in c.get(f"{URL}/jobs").json()["jobs"]}
    assert now["Invoices.txt"]["state"] == "reading" and now["Receipts.txt"]["state"] == "waiting", now
    assert now["Invoices.txt"]["done"] == 2 and now["Invoices.txt"]["pages"] == 7, now
    again = add(c, "Invoices.txt", LONG).json()
    assert again["id"] == first["id"] and "twin" not in again, "pressed twice, it is read once"
    again = add(c, "The same invoices.txt", LONG).json()
    assert (again["id"], again["name"], again["twin"]) == (first["id"], "Invoices.txt", "The same invoices.txt"), again
    again = add(c, "Invoices.txt\n", LONG).json()
    assert "twin" not in again, "a name that was only tidied is no other name"
    r = c.delete(URL)
    assert r.status_code == 409, "not while a file is being read into it"
    assert c.delete(f"{URL}/jobs/{second['id']}").json() == {"ok": True}
    assert c.delete(f"{URL}/jobs/{first['id']}").json() == {"ok": True}
    hold.set()
    d = settled(c)
    assert d["items"] == [] and d["jobs"] == [] and stored() == [] and job_files() == [], (d, stored())
    assert c.delete(f"{URL}/jobs/{first['id']}").status_code == 404

    def ended(*_):  # called off just as it begins: the process that reads it has been ended, and not by the file
        intake.call_off(next(iter(intake.jobs.values())))
        raise intake.Unreadable("damaged", "This file is damaged.", "the reading process ended")
    intake._reader.read = ended
    add(c, "Broken off.pdf", make_pdf([lines(["Rent paid ahead is an asset."])]))
    d = settled(c)
    del intake._reader.read
    assert d["items"] == [] and d["jobs"] == [] and stored() == [], d

    def disk_full(*_, **__):
        raise OSError(28, "No space left on device")
    save, store.save_material_record = store.save_material_record, disk_full
    add(c, "Invoices.txt", LONG)
    failed = settled(c)["jobs"][0]
    assert failed["state"] == "failed" and "couldn't take this file in (OSError)" in failed["error"], failed
    assert len(stored()) == 1, "the file is kept to try again"
    store.save_material_record = save
    r = c.post(f"{URL}/jobs/{failed['id']}/retry")
    assert r.status_code == 200, r.text
    d = settled(c)
    assert d["jobs"] == [] and [m["id"] for m in d["items"]] == ["invoices"] and stored() == ["invoices.txt"], d
    r = add(c, "Broken.pdf", b"%PDF-1.7\nand nothing more")
    broken = settled(c)["jobs"][0]
    assert broken["state"] == "failed" and broken["error"] == "This file is damaged. Try downloading it again.", broken
    assert c.post(f"{URL}/jobs/{broken['id']}/pause").status_code == 409
    c.delete(f"{URL}/jobs/{broken['id']}")
    assert stored() == ["invoices.txt"] and job_files() == []
    print("ok  reading can be stopped; what failed says why, and can be tried again or put away")

    # --- Reading a file again; one job at a time for each -----------------------------------------------------
    added(c, "Invoices.txt", LONG + b"\n\nA line more.", replace="invoices")
    older = settled(c)["bin"][0]["id"]
    hold.clear()
    held.clear()
    r = c.post(f"{URL}/materials/invoices/read-again")
    assert r.status_code == 200 and r.json()["material"] == "invoices" and held.wait(20), r.text
    for r in (c.delete(f"{URL}/materials/invoices"), c.post(f"{URL}/materials/invoices/read-again"),
              add(c, "Invoices.txt", NOTES, replace="invoices"), c.post(f"{URL}/bin/{older}/restore")):
        assert r.status_code == 409 and "is reading Invoices.txt now" in r.json()["detail"]["message"], r.text
    hold.set()
    d = settled(c)
    assert [m["id"] for m in d["items"]] == ["invoices"] and stored() == ["invoices.txt"] and len(d["bin"]) == 1, d
    # What was offered for a version goes with it, when the one before it is put back.
    intake._set({**intake._new(sid, "Invoices.txt"), "material": "invoices"}, "scan", **intake._offer([1, 2]))
    assert c.post(f"{URL}/bin/{older}/restore").status_code == 200
    d = settled(c)
    assert d["jobs"] == [] and [m["bytes"] for m in d["items"]] == [len(LONG)] and len(d["bin"]) == 1, d
    c.delete(f"{URL}/bin/{d['bin'][0]['id']}")
    # Nor is anything begun with one that is being removed at that moment: it would come back, without its file.
    put, answers = bin.put, []
    again = threading.Thread(target=lambda: answers.append(c.post(f"{URL}/materials/invoices/read-again")))
    bin.put = lambda *given: (again.start(), again.join(0.5), put(*given))[-1]
    back = c.delete(f"{URL}/materials/invoices").json()["bin_id"]
    again.join(20)
    bin.put = put
    assert answers[0].status_code == 404 and settled(c)["items"] == [], answers[0].text
    assert c.post(f"{URL}/bin/{back}/restore").json()["id"] == "invoices"
    print("ok  a material is read again from its own file, and is left alone meanwhile")

    # --- The server ends while files are on their way ---------------------------------------------------------
    hold.clear()
    held.clear()
    add(c, "Payroll.txt", LONG + b"\n\nPayroll.")
    assert held.wait(20)
    add(c, "Taxes.md", b"# Taxes\n\nSales tax is a liability.")
    add(c, "Invoices.txt", b"# Invoices\n\nA shorter one.")
    states = {j["name"]: j["state"] for j in job_files()}
    assert states == {"Payroll.txt": "reading", "Taxes.md": "waiting", "Invoices.txt": "asking"}, states
server_ends()
(uploads / ".incoming-0a1b2c3d-Old notes.md").write_text("# Old notes\n\nLeft half read by the version before.", encoding="utf-8")
(uploads / ".incoming-0a1b2c3e-Cut off.pdf").write_bytes(b"")
(uploads / ".jobs" / "deadbeef.json").write_text(json.dumps(
    {"v": 1, "name": "Cut.pdf", "state": "uploading", "file": ".incoming-deadbeef-Cut.pdf", "updated": intake._now()}), encoding="utf-8")
(uploads / ".incoming-deadbeef-Cut.pdf").write_bytes(b"%PDF-1.7 half of it")
whole = b"# Payables\n\nWhat is owed to suppliers."  # it came in pieces, and had just been put together
(uploads / ".incoming-feedface-Payables.md").write_bytes(whole)
(uploads / ".jobs" / "feedface.json").write_text(json.dumps(
    {"v": 1, "name": "Payables.md", "state": "uploading", "file": ".incoming-feedface-Payables.md", "bytes": len(whole),
     "updated": intake._now()}), encoding="utf-8")
for name, text in (("0000aaaa", '{"v": 1, "name": "Da'), ("0000bbbb", "[]"), ("0000cccc", '{"state": "scan"}')):  # damaged
    (uploads / ".jobs" / f"{name}.json").write_text(text, encoding="utf-8")
with app() as c:
    # Nobody has opened the page yet: it goes on by itself.
    for _ in range(500):
        if len(store.material_summaries(sid)) == 5:
            break
        time.sleep(0.04)
    d = settled(c)
    assert sorted(m["name"] for m in d["items"]) == ["Invoices.txt", "Old notes.md", "Payables.md", "Payroll.txt", "Taxes.md"], d["items"]
    assert [(j["name"], j["state"]) for j in d["jobs"]] == [("Invoices.txt", "asking")], d["jobs"]
    assert len(stored()) == 6 and not (uploads / ".incoming-deadbeef-Cut.pdf").exists() and len(job_files()) == 1, stored()
    r = c.post(f"{URL}/jobs/{d['jobs'][0]['id']}/answer", json={"choice": "keep_both"})
    assert r.status_code == 200 and "Invoices (2)" in [m["called"] for m in settled(c)["items"]], r.text
    # A folder that can't be listed just now is looked at again the next time.
    intake._awake.discard(sid)
    listing, Path.iterdir = Path.iterdir, disk_full
    try:
        intake.wake(sid)
        raise AssertionError("this should have failed")
    except OSError:
        assert sid not in intake._awake
    finally:
        Path.iterdir = listing
    # A file whose reading ends the server each time isn't begun again for ever.
    hold.clear()
    held.clear()
    add(c, "Poison.txt", LONG + b"\n\nPoison.")
    assert held.wait(20)
# (A record that an earlier version of the app made is written down anew the first time its subject is opened after that.)
of_old = store.materials_dir(sid) / "of-old.json"
store._write(of_old, {"id": "of-old", "name": "Of old.txt", "page_count": 1, "labels": [""], "pages": ["Coins, counted twice."],
                      "sections": [], "contents": "", "source": None})
for left in (2, 1):
    server_ends()
    hold.clear()
    with app() as c:
        assert held.wait(20), f"it is begun again, with {left} tries left"
server_ends()
with app() as c:
    d = settled(c)
    assert [(j["name"], j["state"]) for j in d["jobs"]] == [("Poison.txt", "failed")] and "Split it" in d["jobs"][0]["error"], d["jobs"]
    for _ in range(500):
        if "v" in store._read(of_old, None):
            break
        time.sleep(0.04)
    assert store._read(of_old, None)["labels"] == ["Coins, counted twice."] and "Of old" in [m["called"] for m in settled(c)["items"]]
    c.delete(f"{URL}/materials/of-old")
    c.delete(f"{URL}/jobs/{d['jobs'][0]['id']}")
    # A file that has gone since: into the library, read by the server before this one (during a deploy there are two), or not.
    for digest, left in ((d["items"][0]["digest"], []), ("0" * 20, ["failed"])):
        job = intake._new(sid, "Elsewhere.txt")
        intake._read_in(sid, intake._set(job, "waiting", file=".incoming-0-Elsewhere.txt", digest=digest, bytes=9)["id"])
        assert [j["state"] for j in settled(c)["jobs"]] == left, (digest, settled(c)["jobs"])
    c.delete(f"{URL}/jobs/{job['id']}")
    # What nobody came back for goes after a while.
    add(c, "Taxes.md", b"# Taxes\n\nAnother one of that name.")
    assert settled(c)["jobs"][0]["state"] == "asking"
    intake.jobs[settled(c)["jobs"][0]["id"]]["updated"] = (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds")
    assert settled(c)["jobs"] == [] and job_files() == [] and len(stored()) == 6, stored()
    print("ok  what was on its way when the server ended goes on by itself")

    # --- A file in pieces -------------------------------------------------------------------------------------
    gone(c)
    size, intake.PIECE_BYTES = intake.PIECE_BYTES, 10_000
    pieces = [LONG[i:i + 10_000] for i in range(0, len(LONG), 10_000)]
    said = {"name": "Big book.txt", "size": len(LONG), "sha256": hashlib.sha256(LONG).hexdigest()}
    up = c.post(f"{URL}/materials/uploads", json=said).json()
    assert up["piece_bytes"] == 10_000 and up["pieces"] == len(pieces) == 3 and up["have"] == [], up
    put = lambda n, data: c.put(f"{URL}/materials/uploads/{up['upload_id']}/{n}", content=data)  # noqa: E731
    assert put(2, pieces[2]).json() == {"have": [2]} and put(0, pieces[0]).json() == {"have": [0, 2]}
    assert put(1, pieces[2]).status_code == 409 and put(9, b"x").status_code == 409 and put(1, b"x" * 10_001).status_code == 413
    assert put(1, (b"x" * 6_000 for _ in range(2))).status_code == 413, "one that doesn't say how long it is"
    assert c.post(f"{URL}/materials/uploads/{up['upload_id']}/finish").status_code == 409, "a piece is missing"
server_ends()  # and the line drops as well
with app() as c:
    again = c.post(f"{URL}/materials/uploads", json=said).json()
    assert again == {**up, "have": [0, 2]}, "it goes on where it stopped"
    assert put(1, pieces[1]).json() == {"have": [0, 1, 2]}
    r = c.post(f"{URL}/materials/uploads/{up['upload_id']}/finish")
    assert r.status_code == 200 and r.json()["state"] == "waiting", r.text
    d = settled(c)
    assert [m["name"] for m in d["items"]] == ["Big book.txt"] and (uploads / "big-book.txt").read_bytes() == LONG and stored() == ["big-book.txt"]
    wrong = c.post(f"{URL}/materials/uploads", json={**said, "name": "Other.txt", "size": 5, "sha256": "0" * 64}).json()
    c.put(f"{URL}/materials/uploads/{wrong['upload_id']}/0", content=b"other")
    r = c.post(f"{URL}/materials/uploads/{wrong['upload_id']}/finish")
    assert r.status_code == 400 and "changed while it was being sent" in r.json()["detail"]["message"] and stored() == ["big-book.txt"], r.text
    assert c.post(f"{URL}/materials/uploads", json={"name": "Film.mp4", "size": 5}).status_code == 400
    r = c.post(f"{URL}/materials/uploads", json={"name": "Huge.pdf", "size": 10**10})
    assert r.status_code == 400 and "takes files of up to" in r.json()["detail"]["message"], r.text
    given_up = c.post(f"{URL}/materials/uploads", json={**said, "name": "Given up.txt"}).json()
    c.put(f"{URL}/materials/uploads/{given_up['upload_id']}/0", content=pieces[0])
    intake.jobs[given_up["upload_id"]]["updated"] = (datetime.now() - timedelta(days=2)).isoformat(timespec="seconds")
    assert settled(c)["jobs"] == [] and stored() == ["big-book.txt"], stored()
    # Asked to finish twice, because the first answer was so long in coming: the file isn't lost over it.
    data = LONG + b"\n\nTwice."
    up = c.post(f"{URL}/materials/uploads", json={"name": "Twice.txt", "size": len(data)}).json()
    for n in range(3):
        assert put(n, data[n * 10_000:(n + 1) * 10_000]).status_code == 200
    joining, go_on, receive, answers = threading.Event(), threading.Event(), intake._receive, []

    def slowly(*given):
        joining.set()
        go_on.wait(20)
        return receive(*given)
    intake._receive = slowly
    finish = lambda: answers.append(c.post(f"{URL}/materials/uploads/{up['upload_id']}/finish"))  # noqa: E731
    first = threading.Thread(target=finish)
    first.start()
    assert joining.wait(20)
    finish()
    assert answers[0].status_code == 200 and answers[0].json()["state"] == "uploading", answers[0].text
    go_on.set()
    first.join(20)
    intake._receive = receive
    assert answers[1].json()["state"] == "waiting", answers[1].text
    assert [m["name"] for m in settled(c)["items"]] == ["Big book.txt", "Twice.txt"] and stored() == ["big-book.txt", "twice.txt"], stored()
    # Taken off the list while it was arriving: it doesn't come back.
    intake._receive = lambda pieces, path: (receive(pieces, path), intake.call_off(next(iter(intake.jobs.values()))))[0]
    r = add(c, "Unwanted.txt", b"Not this one after all.")
    intake._receive = receive
    assert r.status_code == 409 and "taken off the list" in r.json()["detail"]["message"] and len(stored()) == 2, (r.text, stored())
    assert settled(c)["jobs"] == [] and job_files() == []
    intake.PIECE_BYTES = size
    holding = bin.holding
    for at in ("a piece", "the look into the bin", "the joining"):
        job = intake.begin(sid, "Unwanted.txt", 5)
        try:
            if at == "a piece":
                intake.call_off(job)
            elif at == "the look into the bin":
                bin.holding = lambda *_: intake.call_off(job)
            else:
                intake._receive = lambda pieces, path: (receive(pieces, path), intake.call_off(job))[0]
            intake.take_piece(job, 0, b"hello")
            intake.finish(job)
            raise AssertionError(f"{at} brought it back")
        except intake.NotNow as e:
            assert "taken off the list" in str(e), e
        intake._receive, bin.holding = receive, holding
        assert job["id"] not in intake.jobs and len(stored()) == 2 and not job_files(), (at, stored(), job_files())
    print("ok  a big file comes in pieces, and goes on where it stopped")

    # --- Something from the conversation ----------------------------------------------------------------------
    (tmp / "att-1.md").write_text("# Handout\n\nKept from the conversation.", encoding="utf-8")
    made = library.take_in(sid, tmp / "att-1.md", "Handout.md")
    assert made["state"] == "waiting" and "Handout.md" in [m["name"] for m in settled(c)["items"]] and (tmp / "att-1.md").exists()
    assert library.take_in(sid, tmp / "att-1.md", "Handout.md")["code"] == "same_content"
    (tmp / "att-2.txt").write_text("Sheet: March\nAccount,Debit\nCash,120\n", encoding="utf-8")  # all that is kept of a workbook
    assert library.take_in(sid, tmp / "att-2.txt", "Ledger.xlsx")["name"] == "Ledger.txt"
    settled(c)
    assert "Cash,120" in subject_index(sid).read("Ledger", 1, 1)

    # --- PDFs: a locked one, one with pictures and tables, one with a page that can't be read ------------------
    m = added(c, "Really a PDF.txt", make_pdf([lines(["Thayer Co. pays its rent on the first day of the month."])]))
    assert m["kind"] == "pdf" and "Handout.md" in here and m["name"] not in here, "it is read in a process of its own"
    gone(c)
    plain_pdf = make_pdf([lines(["Reversing entries", "", "Thayer Co. reverses its accruals on the first day."]),
                          table([["Account", "Debit", "Credit"], ["Cash", "1,200", ""], ["Rent", "", "1,200"], ["Wages", "300", ""],
                                 ["Fees", "", "300"], ["Fuel", "80", ""], ["Bank", "", "80"], ["Total", "1,580", "1,580"]],
                                [72, 300, 420])])
    w = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(plain_pdf)))
    w.encrypt("tulip-4711", algorithm="AES-256")
    out = io.BytesIO()
    w.write(out)
    add(c, "Exam guide.pdf", out.getvalue())
    locked = settled(c)["jobs"][0]
    assert locked["state"] == "failed" and locked["code"] == "locked" and locked["error"] == "This PDF needs a password.", locked
    c.post(f"{URL}/jobs/{locked['id']}/password", json={"password": "rose-4711"})
    assert "doesn't open this PDF" in settled(c)["jobs"][0]["error"]
    r = c.post(f"{URL}/jobs/{locked['id']}/password", json={"password": "tulip-4711"})
    assert r.status_code == 200 and "tulip" not in r.text and "password" not in r.json(), r.text
    d = settled(c)
    assert d["jobs"] == [] and d["items"][0]["unlocked"] is True and stored() == ["exam-guide.pdf"], d
    assert not pypdf.PdfReader(uploads / "exam-guide.pdf").is_encrypted
    assert not any(b"tulip-4711" in p.read_bytes() for p in (tmp / "data").rglob("*") if p.is_file()), "the password is kept nowhere"
    assert add(c, "Exam guide.pdf", out.getvalue()).json()["detail"]["code"] == "same_content", "it is known by the file as it came"
    print("ok  a locked PDF is opened with its password, which is kept nowhere")

    # --- Looking inside ---------------------------------------------------------------------------------------
    p = c.get(f"{URL}/materials/exam-guide/pages/2").json()
    assert p["page"] == 2 and p["pages"] == 2 and "Cash" in p["text"] and "Cash    " in p["table"] and not p["picture"], p
    assert c.get(f"{URL}/materials/exam-guide/pages/3").status_code == 404 and c.get(f"{URL}/materials/nope/pages/1").status_code == 404
    r = c.get(f"{URL}/materials/exam-guide/pages/2.pdf")
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf", r.text
    one = pypdf.PdfReader(io.BytesIO(r.content))
    assert len(one.pages) == 1 and "Cash" in one.pages[0].extract_text() and r.headers["cache-control"].startswith("private")
    assert "frame-ancestors 'self'" in r.headers["content-security-policy"], "the app's own page may show it"
    take, pypdf.PdfWriter.add_page = pypdf.PdfWriter.add_page, lambda *_, **__: {}["/Contents"]
    r = c.get(f"{URL}/materials/exam-guide/pages/2.pdf")
    pypdf.PdfWriter.add_page = take
    assert r.status_code == 400 and r.json()["detail"]["message"] == "Page 2 couldn't be taken out of the PDF.", r.text
    r = c.get(f"{URL}/materials/exam-guide/original")
    assert r.status_code == 200 and r.content == (uploads / "exam-guide.pdf").read_bytes()
    assert "content-encoding" not in r.headers and r.headers["accept-ranges"] == "bytes", "it can be asked for in parts"
    assert r.headers["content-disposition"].startswith("attachment") and "Exam%20guide.pdf" in r.headers["content-disposition"]
    # A big one doesn't say how long it is: the hosted app can't answer with more than 32 MB otherwise.
    whole, library.WHOLE_BYTES = library.WHOLE_BYTES, 1000
    long = c.get(f"{URL}/materials/exam-guide/original")
    library.WHOLE_BYTES = whole
    assert long.content == r.content and "content-length" in r.headers and "content-length" not in long.headers, long.headers
    assert all(long.headers[k] == r.headers[k] for k in ("content-disposition", "content-type", "cache-control")), long.headers
    full = c.get(f"{URL}/materials/exam-guide").json()
    assert full["page_count"] == 2 and "outline" in full and "pages" not in full and full["as_printed"] and full["original"], full
    assert "source" not in full, "where a file is on the computer is nobody's business"
    added(c, "Page.html", b"<title>Page</title><script>alert(1)</script><p>Accruals and deferrals.</p>")
    r = c.get(f"{URL}/materials/page/original")
    assert r.headers["content-type"] == "application/octet-stream" and "attachment" in r.headers["content-disposition"]
    assert c.get(f"{URL}/materials/page/pages/1.pdf").status_code == 404 and "alert" not in c.get(f"{URL}/materials/page/pages/1").json()["text"]
    hits = c.get(f"{URL}/materials/search", params={"q": "accruals"}).json()["hits"]
    assert {h["file_id"] for h in hits} == {"exam-guide", "page"}, hits
    assert {h["file_id"] for h in c.get(f"{URL}/materials/search", params={"q": "accruals", "file": "page"}).json()["hits"]} == {"page"}
    r = c.get(f"{URL}/materials/exam-guide/find", params={"q": "CASH"}).json()
    assert r["exact"] and [x["page"] for x in r["pages"]] == [2], r
    (start, end), = r["pages"][0]["marks"]
    assert p["table"][start:end] == "Cash", "marks are places in the text that the reader shows"
    assert c.get(f"{URL}/materials/exam-guide/find", params={"q": "x" * 301}).status_code == 422
    assert c.get(f"{URL}/materials/nope/find", params={"q": "cash"}).status_code == 404
    print("ok  every page can be looked at, as text and as printed, and the file itself saved")

    # --- What Claude could write out ----------------------------------------------------------------------------
    wrong = lines(["7KH OHVVHH UHFRUGV D ULJKW RI XVH DVVHW DQG D OHDVH OLDELOLWB DW WKH VWDUW"] * 6)
    m = added(c, "Old font.pdf", make_pdf([wrong, wrong, lines(["Cash is counted at the end of the day, by two people."] * 6)]))
    assert m["text"] == "garbled" and m["pictures"] == [] and m["offer"] == {"pages": [1, 2], "dollars": reader.estimate(2)["dollars"]}, m
    assert len(m["digest"]) == 20, "the page knows a file it has already"
    (uploads / "old-font.pdf").unlink()
    assert c.get(f"{URL}/materials/old-font").json()["offer"] is None, "nothing to read them from"
    c.delete(f"{URL}/materials/old-font")
    print("ok  pages whose letters came out wrong are offered to Claude, as pictures are")

    # --- What the learner says of a file ----------------------------------------------------------------------
    told.clear()
    before = c.get(f"{URL}/jobs").json()["changed"]
    r = c.patch(f"{URL}/materials/exam-guide", json={"title": " Closing  guide ", "role": "answers", "position": {"page": 1}})
    assert r.status_code == 200 and r.json()["title"] == "Closing guide" and r.json()["told"], r.text
    assert r.json()["position"] == {"page": 1, "on": store.study_date().isoformat()}
    assert len(told) == 3 and "called" in told[0] and "given theirs" in told[1] and told[2].endswith("up to page 1."), told
    c.patch(f"{URL}/materials/exam-guide", json={"role": "reading", "position": {"page": 2}})
    assert "the book you two are reading" in told[3] and "up to page 2. Don't quote or hint at anything after it" in told[4], told
    c.patch(f"{URL}/materials/exam-guide", json={"role": "answers", "position": {"page": 1}})
    assert c.get(f"{URL}/jobs").json()["changed"] == before + 3, "a page that shows the library gets to know"
    r = c.patch(f"{URL}/materials/exam-guide", json={"outline": [{"t": "Tables", "p": 2}, {"t": "Entries", "p": 1, "l": 1}]})
    assert r.json()["outline"] == [{"t": "Entries", "p": 1, "l": 1}, {"t": "Tables", "p": 2, "l": 1}], r.text
    assert store.material_summary(sid, "exam-guide")["title"] == "Closing guide", "only what is sent changes"
    assert c.get(f"{URL}/materials/exam-guide").json()["outline_from"] == "learner"
    assert c.patch(f"{URL}/materials/exam-guide", json={"outline": []}).status_code == 200
    assert c.get(f"{URL}/materials/exam-guide").json()["outline_from"] != "learner", "an empty one is worked out again"
    # Whatever list the app made itself can be put right: of over a thousand headings, or more than six deep.
    pages = [lines(["Rules of the house", f"Rent that is paid early is an asset, says rule {n}, and an expense later."]) for n in range(8)]
    book = pypdf.PdfWriter(io.BytesIO(make_pdf(pages)))
    at = None
    for n in range(8):
        at = book.add_outline_item(title=f"Rule {'1.' * n}1", page_number=n, parent=at)
    book.write(deep := io.BytesIO())
    for name, data in (("Rules.pdf", deep.getvalue()),
                       ("Psalms.md", "".join(f"# Psalm {n}\n\nA line of it.\n\n" for n in range(1100)).encode())):
        at = f"{URL}/materials/{added(c, name, data)['id']}"
        r = c.patch(at, json={"outline": c.get(at).json()["outline"]})
        assert r.status_code == 200 and c.get(at).json()["outline_from"] == "learner", r.text[:300]
        assert c.delete(at).status_code == 200
    for bad, status in (({"title": "page"}, 409), ({"role": "novel"}, 400), ({"position": {"page": 3}}, 409),
                        ({"outline": [{"t": "x", "p": 9}]}, 409), ({"title": "x" * 81}, 422)):
        assert c.patch(f"{URL}/materials/exam-guide", json=bad).status_code == status, bad
    assert c.patch(f"{URL}/materials/exam-guide", json={"title": None, "position": None}).json()["called"] == "Exam guide"
    assert subject_index(sid).search("accruals", "Exam guide"), "the tutor finds it by the name it has now"
    print("ok  a file's name, what it is, how far it has been read and its contents can be put right")

    # --- A book in several files, read for its own sake ---------------------------------------------------------
    assert [m["read_to"] for m in c.get(f"{URL}/materials").json()["items"]] == [None, None], "what is studied has no such place"
    club = store.create_subject("Reading Circle", style="discussion")["id"]
    for n in range(1, 4):
        data = "\f".join(f"Evening {n}, page {p}. The lamps are lit." for p in (1, 2)).encode()
        assert c.post(f"/api/subjects/{club}/materials", files={"file": (f"Harbour Street, part {n}.txt", data)}).status_code == 200

    def read_to() -> list[int | None]:
        items = c.get(f"/api/subjects/{club}/materials").json()["items"]
        return [m["read_to"] for m in sorted(items, key=lambda m: m["name"])]
    for _ in range(500):
        if len(read_to()) == 3:
            break
        time.sleep(0.02)
    assert read_to() == [None] * 3, "nobody has said yet"
    ids = [m["id"] for m in sorted(c.get(f"/api/subjects/{club}/materials").json()["items"], key=lambda m: m["name"])]
    assert c.patch(f"/api/subjects/{club}/materials/{ids[1]}", json={"position": {"page": 1}}).status_code == 200
    assert read_to() == [2, 1, 0], "the first is read, and the last not begun"
    print("ok  the list says how far each file of a book has been read")

    # --- One damaged record -----------------------------------------------------------------------------------
    path = store.material_path(sid, "page")
    for text in (path.read_text(encoding="utf-8")[:200], '{"v": 2, "id": "page"}', "[1, 2]"):
        path.write_text(text, encoding="utf-8")
        d = c.get(f"{URL}/materials").json()
        assert [m["id"] for m in d["items"]] == ["exam-guide"] and d["broken"] == ["page"], (text, d)
        assert c.get(URL).status_code == 200 and subject_index(sid).search("accruals"), "the others work as before"
    # One the server was putting in the bin when it stopped: it is still in the library, and doesn't trouble the bin.
    half = store.subject_dir(sid) / "bin" / "20250101-120000-half"
    half.mkdir(parents=True)
    (half / "bin.json").write_text('{"id": "x", "material": "half", "why": "removed", "removed": "2025-01-01T12:00:00"}', encoding="utf-8")
    assert "half" not in str(c.get(f"{URL}/materials").json()["bin"])
    bin.clear_old(sid)
    assert c.delete(f"{URL}/materials/page").status_code == 200 and c.get(f"{URL}/materials").json()["broken"] == []
    print("ok  one damaged record is listed as such, and doesn't take the others with it")
    server.sessions.clear()

    # --- Windows doesn't move a file that is open ---------------------------------------------------------------
    # A PDF over 100 MB isn't read into memory whole. (A small one here, for which that limit is nothing.)
    thick = make_pdf([lines([f"Page {n}: every debit has a credit, and what accruals are for in ledger {n}."] * 6)
                      for n in range(1, 6)])
    intake._reader.close()
    was, intake._reader.program = intake._reader.program, [
        sys.executable, "-c", "from tutor import extract, pdf; pdf.IN_MEMORY = 0; extract.main()"]
    assert added(c, "Thick book.pdf", thick)["page_count"] == 5 and "thick-book.pdf" in stored(), stored()
    w = pypdf.PdfWriter(clone_from=pypdf.PdfReader(io.BytesIO(thick)))
    w.encrypt("ledger", algorithm="RC4-128")
    buf = io.BytesIO()
    w.write(buf)
    job = add(c, "Locked thick book.pdf", buf.getvalue()).json()
    assert settled(c)["jobs"][0]["code"] == "locked"
    c.post(f"{URL}/jobs/{job['id']}/password", json={"password": "ledger"})
    assert settled(c)["jobs"] == [] and "locked-thick-book.pdf" in stored(), stored()
    intake._reader.close()
    intake._reader.program = was

    def scanned(path, name, first=1):  # a virus scanner looks at it as soon as it has been read
        yield from held_up(path, name, first)
        open_there.append(path.open("rb"))
        threading.Timer(0.4, open_there[-1].close).start()
    open_there = []
    kinds.read = scanned
    assert added(c, "Scanned.txt", b"Rent paid ahead is an asset.")["id"] == "scanned" and "scanned.txt" in stored(), stored()
    kinds.read = held_up
    open_there.append((uploads / "scanned.txt").open("rb"))
    threading.Timer(0.4, open_there[-1].close).start()
    assert c.delete(f"{URL}/materials/scanned").status_code == 200 and "scanned.txt" not in stored(), stored()
    assert len(open_there) == 2
    print("ok  a file that is open somewhere for a moment gets to its place all the same")

    # --- A subject that is deleted takes its jobs and its bin with it ------------------------------------------
    limit, pdf.IN_MEMORY = pdf.IN_MEMORY, 0
    assert c.get(f"{URL}/materials/thick-book/pages/2.pdf").status_code == 200 and pdf._open, "the app keeps it open for the next page"
    pdf.IN_MEMORY = limit
    c.delete(f"{URL}/materials/exam-guide")
    assert c.get(f"{URL}/materials").json()["bin"] and add(c, "Notes.rtf", b"{\\rtf1 x}").status_code == 400
    library.jobs["j1"] = {"id": "j1", "subject_id": sid, "name": "book.pdf", "state": "waiting"}
    assert library.busy(sid) and not library.busy("another")
    assert c.delete(URL).status_code == 409, "a file is still being read into it"
    library.jobs["j1"]["state"] = "failed"
    assert c.delete(URL).status_code == 200
    assert not library.busy(sid) and not [j for j in library.jobs.values() if j["subject_id"] == sid]
    assert c.post("/api/subjects", json={"name": "Bookkeeping Basics"}).json()["id"] == sid
    d = c.get(f"{URL}/materials").json()
    assert (d["items"], d["jobs"], d["bin"]) == ([], [], []), d
    print("ok  a new subject of the same name begins with nothing in it")

print("Library tests passed.")
