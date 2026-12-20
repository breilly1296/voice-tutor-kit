"""Offline checks for study materials (no API calls): search finds plurals and singulars, adding a file again
replaces it, removing a material removes the app's copy of the original, and files that couldn't be read
don't stay listed for ever.

    .venv\\Scripts\\python tests\\materials_test.py
"""

import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp())
os.environ["TUTOR_DATA_DIR"] = str(tmp / "data")
os.environ["ANTHROPIC_API_KEY"] = "test-key-not-used"
os.environ["ELEVENLABS_API_KEY"] = " "
os.environ["TUTOR_IDLE_CLOSE_HOURS"] = "0"
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402

from tutor import server, store  # noqa: E402
from tutor.ingest import ingest_file  # noqa: E402
from tutor.materials import MaterialIndex, build_record, word_forms  # noqa: E402
from tutor.session import subject_index  # noqa: E402

# --- Search: a word finds its plural and its singular, and nothing that merely looks alike ----------------
PAGES = [
    "Lessee accounting\n\nA lessee records a right-of-use asset and a lease liability at commencement.",
    "Operating leases\n\nPayments on operating leases are expensed on a straight-line basis. Taxes are left out.",
    "Deferred tax\n\nA deferred tax liability arises from taxable temporary differences. Liabilities are "
    "measured at enacted rates.",
    "Getting there\n\nThe bus fares rise with distance: far from the depot, fares are higher.",
    "Inventory\n\nInventories are measured at the lower of cost and net realizable value. Losses are "
    "recognised at once.",
    "Contingencies\n\nA loss is accrued when it is probable and can be estimated. F2 covers this.",
]
index = MaterialIndex([build_record("book", "book.pdf", PAGES)])


def pages(query):
    return sorted(hit["page"] for hit in index.search(query, limit=10))


assert pages("lease") == [1, 2] and pages("leases") == [1, 2], (pages("lease"), pages("leases"))
assert pages("liability") == [1, 3] and pages("liabilities") == [1, 3], pages("liabilities")
assert pages("tax") == [2, 3] and pages("taxes") == [2, 3], (pages("tax"), pages("taxes"))
assert pages("inventory") == [5] and pages("inventories") == [5]
assert pages("loss") == [5, 6] and pages("losses") == [5, 6]
assert pages("fare") == [4] and pages("far") == [4]
# "far" is on page 4 in its own right (once); it must not be counted as "fares" (twice there).
assert index.search("far")[0]["score"] < index.search("fares")[0]["score"]
assert pages("basis") == [2] and pages("base") == [] and pages("f2") == [6] and pages("amortisation") == []
# The snippet opens at the word as the page spells it, however far down the page that is.
deep = "Chapter 9\n\n" + "Nothing of note is said in this sentence. " * 40 + "In the end the liabilities are settled in cash."
hit = MaterialIndex([build_record("deep", "deep.pdf", [deep, "Another page about cash."])]).search("liability")
assert len(hit) == 1 and "the liabilities are settled" in hit[0]["snippet"] and hit[0]["snippet"].startswith("…"), hit
assert "chapter 9" not in hit[0]["snippet"].lower()
assert word_forms("tax") == ["tax", "taxes"] and word_forms("taxes") == ["taxes", "taxeses", "tax", "taxe"]
assert word_forms("liability") == ["liability", "liabilitys", "liabilities"]
assert "liability" in word_forms("liabilities") and "lease" in word_forms("leases")
assert "fares" not in word_forms("far") and "far" not in word_forms("fares")
assert word_forms("f2") == ["f2"] and word_forms("ar") == ["ar"] and word_forms("basis") == ["basis", "basises"]

# --- Adding the same file again replaces it; a different file of the same name is a second material -------
sid = store.create_subject("Materials", "")["id"]
folder_a, folder_b = tmp / "a", tmp / "b"
folder_a.mkdir()
folder_b.mkdir()
(folder_a / "notes.md").write_text("# One\n\nAccrued expenses come before the cash.", encoding="utf-8")
(folder_b / "notes.md").write_text("# Two\n\nDeferred revenue comes after the cash.", encoding="utf-8")
first = ingest_file(sid, folder_a / "notes.md")
assert first["id"] == "notes" and not first["replaced"], first
(folder_a / "notes.md").write_text("# One, revised\n\nAccrued expenses and prepaid rent.", encoding="utf-8")
again = ingest_file(sid, folder_a / "notes.md")
assert again["id"] == "notes" and again["replaced"], again
assert [m["id"] for m in store.list_materials(sid)] == ["notes"]
assert subject_index(sid).search("prepaid") and not subject_index(sid).search("deferred")
other = ingest_file(sid, folder_b / "notes.md")
assert other["id"] == "notes-2" and not other["replaced"], other
# Removing a material that was added from somewhere else on disk leaves the learner's own file alone.
store.delete_material(sid, "notes")
store.delete_material(sid, "notes-2")
assert (folder_a / "notes.md").is_file() and (folder_b / "notes.md").is_file()
assert store.list_materials(sid) == []

# A PDF that can't be read says so in words, rather than failing with the PDF library's own error.
(folder_a / "broken.pdf").write_bytes(b"%PDF-1.4 this is not really a PDF")
try:
    ingest_file(sid, folder_a / "broken.pdf")
    raise AssertionError("a broken PDF was accepted")
except ValueError as e:
    assert str(e).startswith("broken.pdf: the PDF couldn't be read"), str(e)

# An empty text file is told what it is; only a PDF is told about scanning.
(folder_a / "blank.md").write_text("  \n", encoding="utf-8")
try:
    ingest_file(sid, folder_a / "blank.md")
    raise AssertionError("a file with no text was accepted")
except ValueError as e:
    assert str(e) == "blank.md: there is no text in this file", str(e)

# --- In the app: uploads, a second upload of the same file, files that can't be read, removal -------------
uploads = store.uploads_dir(sid)


def wait(c):
    """The subject once nothing is being read in any more."""
    for _ in range(200):
        d = c.get(f"/api/subjects/{sid}").json()
        if not any(j["status"] == "processing" for j in d["jobs"]):
            return d
        time.sleep(0.05)
    raise AssertionError("a file was still being read in after ten seconds")


def upload(c, name, data):
    r = c.post(f"/api/subjects/{sid}/materials", files=[("files", (name, data, "application/octet-stream"))])
    assert r.status_code == 200, r.text
    return wait(c)


def stored():
    return sorted(p.name for p in uploads.iterdir())


with TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"}) as c:
    d = upload(c, "Chapter 1.md", b"# Leases\n\nA lessee records a lease liability.")
    assert [m["name"] for m in d["materials"]] == ["Chapter 1.md"] and d["jobs"] == [], d
    assert stored() == ["Chapter 1.md"], stored()
    assert not server.jobs, "a finished file leaves nothing behind in the job list"

    # The same file again (a corrected copy): still one material and one original, with the new text.
    d = upload(c, "Chapter 1.md", b"# Leases\n\nA lessor records a net investment in the lease.")
    assert [m["id"] for m in d["materials"]] == ["chapter-1"] and stored() == ["Chapter 1.md"], (d, stored())
    assert subject_index(sid).search("lessor") and not subject_index(sid).search("lessee")
    assert b"lessor" in (uploads / "Chapter 1.md").read_bytes()

    # A file with no text in it, and one of a kind the app can't read: listed with the reason, nothing kept.
    d = upload(c, "Scan.md", b"   \n\n  ")
    assert [m["id"] for m in d["materials"]] == ["chapter-1"]
    assert len(d["jobs"]) == 1 and d["jobs"][0]["status"] == "error" and "no text" in d["jobs"][0]["error"], d["jobs"]
    assert "since" not in d["jobs"][0]
    d = upload(c, "Slides.pptx", b"not something the app reads")
    assert len(d["jobs"]) == 2 and "unsupported type" in d["jobs"][1]["error"], d["jobs"]
    assert stored() == ["Chapter 1.md"], stored()

    # A corrected copy that can't be read leaves the material and its original as they were.
    d = upload(c, "Chapter 1.md", b"  ")
    assert len(d["jobs"]) == 3 and subject_index(sid).search("lessor")
    assert b"lessor" in (uploads / "Chapter 1.md").read_bytes() and stored() == ["Chapter 1.md"]

    # Dismiss takes a failed file off the list; the others go by themselves after a while.
    scan = d["jobs"][0]["id"]
    assert c.delete(f"/api/subjects/{sid}/jobs/{scan}").json() == {"ok": True}
    assert c.delete(f"/api/subjects/{sid}/jobs/{scan}").status_code == 200, "a second tap is harmless"
    left = c.get(f"/api/subjects/{sid}").json()["jobs"]
    assert len(left) == 2 and scan not in [j["id"] for j in left], left
    for job in server.jobs.values():
        job["since"] -= server.FAILED_JOB_SHOWN_S + 1
    assert c.get(f"/api/subjects/{sid}").json()["jobs"] == [] and not server.jobs

    # A copy left half read in by a restart is cleared away by the next upload.
    (uploads / f"{server._INCOMING}dead-Old.md").write_text("left over", encoding="utf-8")
    d = upload(c, "Chapter 2.md", b"# Bonds\n\nBonds payable are carried at amortised cost.")
    assert stored() == ["Chapter 1.md", "Chapter 2.md"], stored()

    # Removing a material removes the app's copy of the original with it.
    assert c.delete(f"/api/subjects/{sid}/materials/chapter-2").json() == {"ok": True}
    assert stored() == ["Chapter 1.md"] and [m["id"] for m in c.get(f"/api/subjects/{sid}").json()["materials"]] == ["chapter-1"]
    assert c.delete(f"/api/subjects/{sid}/materials/chapter-2").status_code == 404

    # Two materials made from one original (the same file added twice, before a second copy replaced the
    # first): the original stays until the last of them is removed.
    record = store.load_material_records(sid)[0]
    store.save_material_record(sid, {**record, "id": "chapter-1-2"})
    assert c.delete(f"/api/subjects/{sid}/materials/chapter-1").status_code == 200
    assert stored() == ["Chapter 1.md"], "still needed by the other material"
    assert c.delete(f"/api/subjects/{sid}/materials/chapter-1-2").status_code == 200
    assert stored() == [] and store.list_materials(sid) == []

    # The record remembers the original by where it was on the machine that read it in. After the data has
    # moved (to the hosted copy, say) it is still found, and still only inside the subject's own uploads.
    (uploads / "Moved.md").write_text("# Moved\n\nText.", encoding="utf-8")
    elsewhere = tmp / "elsewhere" / sid / "uploads"
    elsewhere.mkdir(parents=True)
    (elsewhere / "Moved.md").write_text("the learner's own file, in a folder that only looks the same", encoding="utf-8")
    moved = build_record("moved", "Moved.md", ["# Moved\n\nText."])
    store.save_material_record(sid, {**moved, "source": f"/data/subjects/{sid}/uploads/Moved.md"})
    store.delete_material(sid, "moved")
    assert stored() == [] and (elsewhere / "Moved.md").is_file()
    store.save_material_record(sid, {**moved, "source": f"/data/subjects/{sid}/uploads/../subject.json"})
    store.delete_material(sid, "moved")
    assert (store.subject_dir(sid) / "subject.json").is_file(), "a path that climbs out of uploads is never followed"

print("Materials tests passed.")
