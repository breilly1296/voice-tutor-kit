"""Materials and the rest of the app: a file from the conversation can be kept for later sessions, and one that wasn't is known
by its name; the page may show a page of a PDF inside itself (and nobody else's page may); and a subject isn't deleted while a
file is being read into it. (No API calls.)

    .venv\\Scripts\\python tests\\kept_test.py
"""

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="test-key-not-used", ELEVENLABS_API_KEY=" ")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from pdf_maker import make_pdf  # noqa: E402
from tutor import attachments, library, store  # noqa: E402
from tutor import server as web  # noqa: E402
from tutor.materials import build_record  # noqa: E402
from tutor.session import TutorSession  # noqa: E402

headers = {"X-Requested-With": "XMLHttpRequest"}
with TestClient(web.app, base_url="http://127.0.0.1:8765", headers=headers) as c:
    subject = c.post("/api/subjects", json={"name": "Bookkeeping Basics"}).json()["id"]
    session = c.post("/api/sessions", json={"subject_id": subject}).json()["session_id"]

    def materials(count):
        for _ in range(600):
            found = c.get(f"/api/subjects/{subject}").json()
            if len(found["materials"]) == count and not found["jobs"]:
                return found["materials"]
            time.sleep(0.05)
        raise AssertionError(found)

    def attach(name, data):
        r = c.post(f"/api/sessions/{session}/files", files={"files": (name, data)}).json()
        assert not r["errors"], r
        return r["files"][0]["id"]

    # 1. Kept: a file from the conversation becomes a material; again, it is said to be there already.
    page = make_pdf([[(72, 720, "A trial balance lists every account with its balance."),
                      (72, 700, "Debits and credits must come to the same total.")]])
    fid = attach("Trial balance.pdf", page)
    r = c.post(f"/api/sessions/{session}/files/{fid}/keep")
    assert r.status_code == 200 and r.json()["name"] == "Trial balance.pdf", r.text
    (kept,) = materials(1)
    assert kept["name"] == "Trial balance.pdf" and kept["page_count"] == 1, kept
    assert c.post(f"/api/sessions/{session}/files/{fid}/keep").json()["code"] == "same_content"
    assert c.post(f"/api/sessions/{session}/files/0123456789/keep").status_code == 404
    photo = bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c020000000b4944415478da6364f80f"
                          "00010501012718e3660000000049454e44ae426082")
    r = c.post(f"/api/sessions/{session}/files/{attach('whiteboard.png', photo)}/keep")
    assert r.status_code == 400 and ".png" in r.json()["detail"], r.text
    print("ok  a file from the conversation can be kept in the materials")

    # 2. A page of a PDF may be framed by the app's own page: one policy, not two. Everything else may be framed by nobody.
    r = c.get(f"/api/subjects/{subject}/materials/{kept['id']}/pages/1.pdf")
    assert r.status_code == 200 and r.headers.get_list("content-security-policy") == ["frame-ancestors 'self'"], r.headers
    assert r.headers["x-content-type-options"] == "nosniff"
    (policy,) = c.get("/").headers.get_list("content-security-policy")
    assert "frame-ancestors 'none'" in policy
    print("ok  the page can show a page of a PDF inside itself")

    # 3. No deleting while a file is being read into it.
    library.jobs["j1"] = {"id": "j1", "subject_id": subject, "name": "book.pdf", "state": "waiting"}
    web.sessions.clear()
    r = c.delete(f"/api/subjects/{subject}")
    assert r.status_code == 409 and "still being read" in r.json()["detail"], r.text
    library.jobs.pop("j1")
    print("ok  a subject stays while a file is being read into it")

    # 4. The tutor of the next session has nothing of what was sent in this one. What wasn't kept is known by its name.
    def session_with(*sent, looked_at=None, subject=subject):
        """A session these files, (name, data) each, were sent in; over now. looked_at: a page the tutor had a look at."""
        s = TutorSession(subject)
        blocks = [attachments.reference(attachments.save(subject, s.id, *f)) for f in sent]
        s.messages.append({"role": "user", "content": [*blocks, {"type": "text", "text": "Here are my notes."}]})
        if looked_at:
            page = attachments.reference(attachments.save(subject, s.id, *looked_at))
            s.messages += [{"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "view_page", "input": {}}]},
                           {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": [page]}]}]
        attachments.save(subject, s.id, "Never sent.txt", b"Taken out of the message again.")
        s.unsaved = 3
        asyncio.run(s.give_up())
        return s

    def asked(name="search_materials", subject=subject, **args):
        return asyncio.run(TutorSession(subject).tools.run(name, args)).content

    lease = make_pdf([[(72, 720, "Northwind Repairs leases its van for $400 a month.")]])
    ledger = b"Account,Debit\r\nPetty cash,1200\r\n"
    first = session_with(("Lease notes.pdf", lease), ("whiteboard.png", photo), looked_at=("Trial balance page 1.pdf", page))
    second = session_with(("ledger.csv", ledger), ("Trial balance (1).pdf", page))
    assert [f["name"] for f in first.recap()["files"]] == ["Lease notes.pdf"], first.recap()
    assert [f["name"] for f in second.recap()["files"]] == ["ledger.csv"], "the other one is in the materials, under another name"
    day = f"{store.study_date():%a %b} {store.study_date().day}"
    nothing = asked(query="van lease")
    assert nothing.startswith("Nothing found.") and "whiteboard" not in nothing and "Trial" not in nothing, nothing
    assert f'"Lease notes.pdf" ({day}) and "ledger.csv" ({day}). If they mean one of these' in nothing, nothing
    assert '"Keep in materials" stands beside it on the Progress tab, under Past sessions.' in nothing, nothing
    weak = asked(query="total petty cash paid weekly").split("\n\n")
    assert weak[0].startswith("No good match") and '"ledger.csv"' in weak[1] and "Lease notes" in weak[1] and weak[2].startswith("1. "), weak
    assert "ledger.csv" not in asked(query="debits and credits"), "found: there is nothing to add"
    assert "Lease notes.pdf" in asked("read_pages", file="Lease notes", start_page=1)
    print("ok  a search that finds nothing names what was sent in earlier sessions and not kept")

    # The page offers each of them under its session, until it is there, whatever it is called there.
    def offered():
        return {e["session"]: [f["name"] for f in e.get("files", [])] for e in c.get(f"/api/subjects/{subject}").json()["progress"]["log"]}
    assert offered() == {first.id: ["Lease notes.pdf"], second.id: ["ledger.csv"]}, offered()
    library.jobs["j2"] = {"id": "j2", "subject_id": subject, "name": "Cash.csv", "file": "2.csv", "state": "reading", "digest": store.digest(ledger)}
    assert second.recap()["files"] == offered()[second.id] == [] and "ledger" not in asked(query="van lease"), "it is on its way there"
    library.jobs.pop("j2")
    (fid,) = [f["id"] for e in store.load_progress(subject)["log"] for f in e["files"] if f["name"] == "Lease notes.pdf"]
    assert c.post(f"/api/sessions/{first.id}/files/{fid}/keep").json()["name"] == "Lease notes.pdf"
    materials(2)
    store.save_material_record(subject, {**build_record("cash", "Cash.csv", ["Petty cash"]), "digest": store.digest(ledger)})
    assert offered() == {first.id: [], second.id: []}, offered()
    assert "earlier sessions" not in asked(query="volcano") and "month" in asked(query="van lease")
    newer = make_pdf([[(72, 720, "The van costs $450 a month from June.")]])
    c.post(f"/api/subjects/{subject}/materials?replace=lease-notes", files={"file": ("Lease notes.pdf", newer)})
    assert store.digest(newer) in [m["digest"] for m in materials(3)]
    assert offered() == {first.id: [], second.id: []}, "it was kept: a newer version has taken its place since"
    assert "earlier sessions" not in asked(query="volcano")
    print("ok  one that is kept, from there or in another way, isn't offered any more")

    # Sessions from before the app took note of this: looked up once, by the descriptions of that time.
    club = store.create_subject("Tide Tables", style=store.DISCUSSION)["id"]
    old = session_with(("Canto notes.md", b"The wood was dark."), ("Map.pdf", lease), subject=club)
    erased = session_with(("Secret.txt", b"Mine alone."), subject=club)
    store.erase_session(club, erased.id)
    now_open = TutorSession(club)
    store.add_log(club, now_open.id, [], "So far.")
    log = store.load_progress(club)
    for e in log["log"]:
        e.pop("files", None)
    store.save_progress(club, log)
    for path in attachments.files_dir(club, old.id).glob("*.json"):
        store._write(path, {k: v for k, v in store._read(path, {}).items() if k != "digests"})
    attachments.forget(old.id)
    assert "earlier sessions" not in asked(query="canto", subject=club)

    def unreadable(path):
        raise OSError("Input/output error")
    fingerprint, store.file_digest = store.file_digest, unreadable
    assert [f["name"] for f in attachments.sent(club, old.id, old.messages)] == ["Canto notes.md", "Map.pdf"], "a session ends with it"
    store.file_digest = fingerprint
    assert attachments.fill() == 1 and attachments.fill() == 0
    entries = {e["session"]: e.get("files") for e in store.load_progress(club)["log"]}
    assert [f["name"] for f in entries[old.id]] == ["Canto notes.md", "Map.pdf"], entries
    assert (entries[now_open.id], entries[erased.id]) == (None, None), entries
    assert asked(query="canto", subject=club).endswith("on the Ideas tab, under Past conversations.")
    # (One that was open while the app was updated, and has an entry already, counts as over then.)
    store.amend_log(club, {now_open.id: {"files": [{"id": "h", "name": "Harbour.pdf", "digests": [store.digest(lease)]}]}})
    said = asyncio.run(now_open.tools.run("search_materials", {"query": "harbour"})).content
    assert "Canto notes.md" in said and "Harbour.pdf" not in said, "what was sent in this very session isn't from an earlier one"
    store.save_material_record(club, build_record("map", "The way down.pdf", ["A map"]) | {"digest": store.digest(lease)})
    store.save_material_record(club, build_record("canto", "Canto notes.txt", ["Dark"]))
    assert "earlier sessions" not in asked(query="volcano", subject=club), "one told by its content, one by its name"
    print("ok  the files of sessions from before are looked up once, and an erased one's aren't")

    # A material from before then: its record has no fingerprint of its file. That is seen to once the subject is opened.
    shelf = store.create_subject("Leases")["id"]
    where, record = store.uploads_dir(shelf) / "Chapter_4.pdf", store.materials_dir(shelf) / "chapter-4.json"
    where.write_bytes(lease)
    store._write(record, {
        "id": "chapter-4", "name": "Chapter 4.pdf", "page_count": 1, "pages": ["Northwind Repairs leases its van."],
        "labels": ["Northwind"], "sections": [], "contents": "", "source": str(where)})
    session_with(("ch4 (1).pdf", lease), subject=shelf)
    for written in ("by the version that read it", "anew, by the one after that"):
        c.get(f"/api/subjects/{shelf}")
        until = time.time() + 20
        while not store.material_summary(shelf, "chapter-4")["digest"] and time.time() < until:
            time.sleep(0.05)
        (entry,) = c.get(f"/api/subjects/{shelf}").json()["progress"]["log"]
        assert entry["files"] == [] and "earlier sessions" not in asked(query="volcano", subject=shelf), (written, entry)
        store._write(record, {**store._read(record, {}), "digest": None, "bytes": None})
        library.forget(shelf)
    print("ok  a file that has long been in the materials under another name isn't said to be missing there")
print("Kept file tests passed.")
