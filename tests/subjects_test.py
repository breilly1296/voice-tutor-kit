"""Deleting a subject: it leaves the app, its folder is moved to the data folder's "deleted" folder rather than
erased, the other subjects are untouched, and it is refused while a session is open in it or a file is still
being read into it.

No API calls: runs in a temporary data folder.

    .venv\\Scripts\\python tests\\subjects_test.py
"""

import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

FOLDER = Path(tempfile.mkdtemp())
os.environ.update(TUTOR_DATA_DIR=str(FOLDER / "data"), TUTOR_ENV_FILE=str(FOLDER / "settings.env"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from tutor import server as web  # noqa: E402
from tutor import library, memory, session, store  # noqa: E402

headers = {"X-Requested-With": "XMLHttpRequest"}
with TestClient(web.app, base_url="http://127.0.0.1:8765", headers=headers) as c:
    bio = c.post("/api/subjects", json={"name": "Biology", "description": "Cells"}).json()
    chem = c.post("/api/subjects", json={"name": "Chemistry"}).json()
    r = c.post(f"/api/subjects/{bio['id']}/materials",
               files={"file": ("notes.txt", b"The mitochondrion is the powerhouse of the cell.", "text/plain")})
    assert r.status_code == 200, r.text
    for _ in range(100):  # reading a file in happens in the background
        if c.get(f"/api/subjects/{bio['id']}").json()["materials"]:
            break
        import time
        time.sleep(0.05)
    assert [m["name"] for m in c.get(f"/api/subjects/{bio['id']}").json()["materials"]] == ["notes.txt"]
    assert session.subject_index(bio["id"]).search("mitochondrion"), "the material is searchable"
    assert bio["id"] in session._indexes

    # 1. Not from somewhere other than the app's own page, and not a subject that isn't there.
    assert TestClient(web.app, base_url="http://127.0.0.1:8765").delete(f"/api/subjects/{bio['id']}").status_code == 403
    assert c.delete("/api/subjects/no-such-subject").status_code == 404
    assert c.delete("/api/subjects/..").status_code in (404, 405)

    # 2. Not while a session is open in it, or a file is still being read into it.
    web.sessions["s1"] = SimpleNamespace(id="s1", subject_id=bio["id"], ended=False, closing=None)
    r = c.delete(f"/api/subjects/{bio['id']}")
    assert r.status_code == 409 and "End it first" in r.json()["detail"], r.text
    web.sessions["s1"].ended = True  # a session that has ended doesn't hold it
    library.jobs["j1"] = {"id": "j1", "subject_id": bio["id"], "name": "book.pdf", "state": "reading"}
    r = c.delete(f"/api/subjects/{bio['id']}")
    assert r.status_code == 409 and "still being read" in r.json()["detail"], r.text
    library.jobs["j1"]["state"] = "scan"  # one that is only waiting to be asked about doesn't
    assert [s["id"] for s in c.get("/api/subjects").json()] == [bio["id"], chem["id"]], "nothing was deleted so far"

    # 3. Deleted: gone from the app, kept in the "deleted" folder with everything in it.
    r = c.delete(f"/api/subjects/{bio['id']}")
    assert r.status_code == 200, r.text
    kept = Path(r.json()["kept_in"])
    assert r.json()["deleted"] == "Biology" and kept.parent == store.deleted_root() and kept.name.startswith("biology-")
    assert [s["id"] for s in c.get("/api/subjects").json()] == [chem["id"]]
    assert c.get(f"/api/subjects/{bio['id']}").status_code == 404
    assert c.delete(f"/api/subjects/{bio['id']}").status_code == 404
    assert not (store.subjects_root() / bio["id"]).exists()
    assert (kept / "subject.json").exists() and any((kept / "materials").iterdir()), "its files were moved, not erased"
    assert "j1" not in library.jobs and bio["id"] not in session._indexes
    web.sessions.pop("s1", None)

    # 4. The other subject is as it was, and the name can be used again for a new, empty subject.
    assert c.get(f"/api/subjects/{chem['id']}").json()["subject"]["name"] == "Chemistry"
    again = c.post("/api/subjects", json={"name": "Biology"}).json()
    assert again["id"] == bio["id"]
    d = c.get(f"/api/subjects/{again['id']}").json()
    assert d["materials"] == [] and d["subject"]["description"] == "", d
    assert not session.subject_index(again["id"]).search("mitochondrion"), "the old subject's materials aren't found in it"
    # ...and deleting that one too keeps both copies, side by side.
    kept_2 = Path(c.delete(f"/api/subjects/{again['id']}").json()["kept_in"])
    assert kept_2 != kept and kept.exists() and kept_2.exists()

    # 5. With one of its files open in another program, nothing is changed and the learner is told which file it is.
    folder = store.subject_dir(chem["id"])
    if os.name == "nt":
        store._WAITS = (0.01,)
        with (folder / "progress.json").open("rb"):
            r = c.delete(f"/api/subjects/{chem['id']}")
        said = r.json()["detail"]
        assert r.status_code == 409 and "progress.json" in said and "Nothing was changed" in said, r.text
        assert [s["id"] for s in c.get("/api/subjects").json()] == [chem["id"]]

    # 6. A session whose saved state is damaged isn't "not found": what was said is still there, and the learner is told so.
    memory.opened(chem["id"], "20261224-100000-ab12")
    store.append_transcript(chem["id"], "20261224-100000-ab12", {"role": "learner", "text": "What is a mole?"})
    (folder / "sessions" / "20261224-100000-ab12.state.json").write_text("{ cut sh", encoding="utf-8")
    r = c.post("/api/sessions/20261224-100000-ab12/pause", json={"paused": True})
    assert r.status_code == 404 and "its file is damaged" in r.json()["detail"], r.text
    assert [e["session"] for e in store.load_progress(chem["id"])["log"]] == ["20261224-100000-ab12"], "it is among the past sessions"
    r = c.post("/api/sessions/20261224-100000-ab13/pause", json={"paused": True})
    assert r.status_code == 404 and "not found" in r.json()["detail"], r.text

    # 7. A subject that can't be opened any more is named as such, and can be deleted like any other.
    (folder / "subject.json").write_text("{ damaged", encoding="utf-8")
    assert [(d["id"], "subject.json" in d["message"]) for d in c.get("/api/damaged").json()] == [(chem["id"], True)]
    r = c.delete(f"/api/subjects/{chem['id']}")
    assert r.status_code == 200 and r.json()["deleted"] == chem["id"] and not folder.exists(), r.text
    assert c.get("/api/damaged").json() == [] and c.get("/api/costs").json()["months"]

print("subjects_test: all checks passed")
