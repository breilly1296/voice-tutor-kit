"""Looking after the data: the copies of each study day and putting them back, a subject out as a zip file and in again
(whatever is in that file), sessions that can't be read any more, and what is done when the server starts.

    .venv\\Scripts\\python tests\\upkeep_test.py
"""

import io
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

os.environ.update(TUTOR_DATA_DIR=tempfile.mkdtemp(), ANTHROPIC_API_KEY="", ELEVENLABS_API_KEY="")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from tutor import cost, library, memory, server, store, upkeep  # noqa: E402
from tutor.shared import sessions  # noqa: E402

if not any(getattr(r, "path", "") == "/api/costs" for r in server.app.routes):
    server.app.include_router(upkeep.router)
web = TestClient(server.app, base_url="http://127.0.0.1:8765", headers={"X-Requested-With": "XMLHttpRequest"})


def at(when):
    """The app's clock at another time."""
    store.datetime = type("Clock", (datetime,), {"now": classmethod(lambda cls, tz=None: datetime.fromisoformat(when))})


def everything(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def topics(sid):
    return {t["topic"]: t["status"] for t in store.load_progress(sid)["topics"]}


def test_copies():
    at("2026-12-01T20:00:00")
    sid = store.create_subject("Bookkeeping Basics")["id"]
    folder = store.subject_dir(sid)
    store.set_topic(sid, "Unit 1", "Accruals", "In progress", "")
    course = '{"title": "Bookkeeping Basics",   "units": []}\n'  # laid out by hand
    store.write_text(folder / "course.json", course)
    assert web.get(f"/api/subjects/{sid}/snapshots").json() == []

    at("2026-12-02T03:00:00")  # after midnight: still the first study day
    store.set_topic(sid, "Unit 1", "Accruals", "Demonstrated", "")
    assert not (folder / "snapshots").exists()
    at("2026-12-02T09:00:00")
    store._write(folder / "plan.json", {"exam_date": "2027-03-01", "tasks": [{"id": "a", "done": True}, {"id": "b"}]})
    store.set_topic(sid, "Unit 1", "Accruals", "Not started", "a wrong turn")
    store.set_topic(sid, "Unit 1", "Deferrals", "In progress", "")
    at("2026-12-03T09:00:00")
    store.set_topic(sid, "Unit 1", "Deferrals", "Demonstrated", "")
    at("2026-12-03T14:05:09")
    store.import_topics(sid, [{"module": "Unit 2", "topic": f"Topic {n}"} for n in range(5)])
    listed = web.get(f"/api/subjects/{sid}/snapshots").json()
    assert [(c["id"], c["date"], c["time"], c["topics"], c["demonstrated"], c["plan_done"], c["files"]) for c in listed] == [
        ("2026-12-03-140509", "2026-12-03", "14:05", 2, 1, 1, ["progress", "plan", "course"]),
        ("2026-12-03", "2026-12-03", "", 2, 0, 1, ["progress", "plan", "course"]),
        ("2026-12-02", "2026-12-02", "", 1, 1, 0, ["progress", "course"])], listed
    print("ok  the files are copied before the first change of a study day, and before topics are imported")

    # Back to how the second day began: the tracker only. The sessions since then did take place.
    now = topics(sid)
    store.add_log(sid, "20261130-100000-0001", ["Unit 1"], "Before.")
    store._write(folder / "snapshots" / "2026-12-02" / "progress.json", {
        **store._read(folder / "snapshots" / "2026-12-02" / "progress.json", {}), "open": {"20261130-100000-0001": "x"},
        "log": store.load_progress(sid)["log"]})
    store.add_log(sid, "20261203-100000-0002", ["Unit 1"], "Since.")
    memory.opened(sid, "20261203-140000-0003")
    told = []
    sessions["x"] = SimpleNamespace(id="x", subject_id=sid, ended=False, closing=None, tell=told.append)
    done = web.post(f"/api/subjects/{sid}/snapshots/restore", json={"date": "2026-12-02", "files": ["progress"]}).json()
    del sessions["x"]
    prog = store.load_progress(sid)
    assert done == {"restored": ["progress"], "kept": "2026-12-03-140510"}, done
    assert topics(sid) == {"Accruals": "Demonstrated"}
    assert [e["session"][-4:] for e in prog["log"]] == ["0002", "0001"] and list(prog["open"]) == ["20261203-140000-0003"]
    assert store._read(folder / "plan.json", {})["tasks"][0]["done"], "the plan wasn't asked for"
    assert len(told) == 1 and "topic tracker" in told[0] and "December 2, 2026" in told[0], told
    done = web.post(f"/api/subjects/{sid}/snapshots/restore", json={"date": done["kept"]}).json()
    assert done["restored"] == ["progress", "plan", "course"] and topics(sid) == now, done
    assert (folder / "course.json").read_text("utf-8") == course, "word for word"
    print("ok  copies are put back, one file or all, without losing the sessions since; and that can be taken back")

    # With the tracker damaged there is all the more reason to.
    (folder / "progress.json").write_text("{ cut sh", encoding="utf-8")
    listed = web.get(f"/api/subjects/{sid}/snapshots").json()
    r = web.post(f"/api/subjects/{sid}/snapshots/restore", json={"date": listed[0]["id"], "files": ["progress"]})
    assert r.status_code == 200 and topics(sid), r.text
    assert (folder / "snapshots" / r.json()["kept"] / "progress.json").read_text("utf-8") == "{ cut sh"
    assert r.json()["kept"] in {c["id"] for c in web.get(f"/api/subjects/{sid}/snapshots").json()}

    def answer(status, needle, **body):
        r = web.post(f"/api/subjects/{sid}/snapshots/restore", json=body)
        assert r.status_code == status and needle in str(r.json()["detail"]), (body, r.status_code, r.text)

    was = everything(folder)
    answer(400, "No copy was kept then of the study plan.", date="2026-12-02", files=["plan"])
    answer(404, "aren't there", date="2026-11-01")
    answer(404, "aren't there", date="../../x")
    answer(422, "", date="2026-12-02", files=["subject"])
    answer(409, "progress.json", date=r.json()["kept"], files=["progress"])  # that copy is the damaged one
    assert everything(folder) == was and web.get("/api/subjects/none/snapshots").status_code == 404
    print("ok  a damaged tracker can be replaced by a copy; one that isn't there or is damaged itself changes nothing")

    if os.name == "nt":
        waits, store._WAITS = store._WAITS, (0.01,)
        with (folder / "plan.json").open("rb"):  # the tracker, which comes first, is put back as it was as well
            r = web.post(f"/api/subjects/{sid}/snapshots/restore", json={"date": "2026-12-03"})
        store._WAITS = waits
        said = r.json()["detail"]
        assert r.status_code == 409 and "plan.json" in said and "Nothing was changed" in said, r.text
        assert {n: d for n, d in everything(folder).items() if n in was} == was
        print("ok  with one of the files open in another program, none is replaced")

    for day in range(4, 24):
        at(f"2026-12-{day:02d}T09:00:00")
        store.set_topic(sid, "Unit 1", "Accruals", "In progress", f"day {day}")
    ids = [c["id"] for c in web.get(f"/api/subjects/{sid}/snapshots").json()]
    days = [i for i in ids if len(i) == 10]
    assert days == [f"2026-12-{d:02d}" for d in range(23, 9, -1)] and len(ids) > 14, ids
    at("2026-12-24T09:00:00")  # today's copies push the oldest out: the very ones asked for
    done = web.post(f"/api/subjects/{sid}/snapshots/restore", json={"date": "2026-12-10", "files": ["progress"]}).json()
    assert done["kept"] == "2026-12-24" and store.load_progress(sid)["topics"][0]["note"] == "day 9", done
    print("ok  fourteen study days are kept")

    # The app is started again in the middle of a day, on which a file was made that the day's copies don't have. What
    # was done since the morning is still kept before something takes its place.
    at("2026-12-24T18:30:00")
    store._write(folder / "ideas.json", {"ideas": []})
    store.set_topic(sid, "Unit 1", "Accruals", "Demonstrated", "this afternoon")
    store._copied.clear()
    done = web.post(f"/api/subjects/{sid}/snapshots/restore", json={"date": "2026-12-20", "files": ["progress"]}).json()
    assert done["kept"] == "2026-12-24-183000" and store.load_progress(sid)["topics"][0]["note"] == "day 19", done
    assert web.get(f"/api/subjects/{sid}/snapshots").json()[0]["id"] == done["kept"], "the newest is what was there before"
    web.post(f"/api/subjects/{sid}/snapshots/restore", json={"date": done["kept"], "files": ["progress"]})
    assert store.load_progress(sid)["topics"][0]["note"] == "this afternoon"
    print("ok  what was there just before is always the newest copy, after a restart too")
    store.datetime = datetime
    store.delete_subject(sid)


OLD_ID, OPEN_ID = "20261220-100000-aa01", "20261221-100000-aa02"


def furnished(name="Bookkeeping Basics"):
    """A subject with one of everything in it."""
    sid = store.create_subject(name)["id"]
    folder = store.subject_dir(sid)
    store.set_topic(sid, "Unit 1", "Accruals", "Demonstrated", "", session_id=OLD_ID)
    store.add_log(sid, OLD_ID, ["Unit 1"], "Accruals, with Northwind Repairs.")
    memory.opened(sid, OPEN_ID)
    store._write(folder / "plan.json", {"exam_date": "2027-03-01", "tasks": [{"id": "a", "done": True, "session": OLD_ID}]})
    uploads = store.uploads_dir(sid)
    (uploads / "Chapter 1.pdf").write_bytes(b"%PDF-1.4 " + os.urandom(400_000))
    for working in (".incoming-1a-Chapter 2.pdf", ".read-99.json"):
        (uploads / working).write_bytes(b"half")
    (folder / "progress.json.1-2.tmp").write_text("half", encoding="utf-8")
    pages = {"page_count": 1, "pages": ["Débit à gauche"]}
    for name, source in (("Chapter 1.pdf", str(uploads / "Chapter 1.pdf")), ("ledger.pdf", r"\\server\share\ledger.pdf"),
                         ("plain.txt", "D:/school/uploads/plain.txt")):
        store.save_material_record(sid, {"id": store._slug(name[:-4]), "name": name, "source": source, **pages})
    for i in (OLD_ID, OPEN_ID):
        store.append_transcript(sid, i, {"role": "learner", "text": f"Hello from {i}"})
        store.save_session_state(sid, i, {"subject_id": sid, "id": i, "ended": i == OLD_ID, "usage": {"cost": 0.5}})
        os.utime(folder / "sessions" / f"{i}.state.json", (1_766_000_000,) * 2)
    files = folder / "sessions" / f"{OPEN_ID}-files"
    files.mkdir()
    (files / "0123456789.png").write_bytes(b"\x89PNG made up")
    store._write(files / "0123456789.json", {"id": "0123456789", "name": "a.png", "kind": "image", "file": "0123456789.png",
                                             "remote": {"file_id": "file_made_up"}})
    store.keep_copies(sid)
    return sid


def exported(sid, originals=True):
    r = web.get(f"/api/subjects/{sid}/export", params={"originals": int(originals)})
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip", r.text
    assert f'filename="{sid}-' in r.headers["content-disposition"]
    return r.content


def sent(data, mode="ask"):
    return web.post("/api/subjects/import", params={"mode": mode}, files={"file": ("x.zip", data, "application/zip")})


def subjects_here():
    return {s["id"] for s in store.list_subjects()}


def test_out_and_in():
    sid = furnished()
    folder = store.subject_dir(sid)
    was = {n: d for n, d in everything(folder).items() if not n.endswith(".tmp") and "/." not in n}
    data = exported(sid)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.testzip() is None
        assert {n: z.read(n) for n in z.namelist()} == {f"{sid}/{n}": d for n, d in was.items()} | {
            upkeep.ABOUT: z.read(upkeep.ABOUT)}
    with zipfile.ZipFile(io.BytesIO(exported(sid, originals=False))) as z:
        assert set(z.namelist()) == {f"{sid}/{n}" for n in was if not n.startswith("uploads/")} | {upkeep.ABOUT}
    assert web.get("/api/subjects/none/export").status_code == 404
    print("ok  a subject comes out as one zip file, whole, without the working files")

    gone = store.delete_subject(sid)
    r = sent(data)
    assert r.status_code == 200 and (r.json()["subject"]["id"], r.json()["subject"]["name"]) == (sid, "Bookkeeping Basics")
    back = everything(folder)
    for n in ("materials/ledger.json", "materials/plain.json"):  # these came from elsewhere on that computer
        assert json.loads(back.pop(n))["source"] in ("ledger.pdf", "plain.txt") and was.pop(n)
    n = f"sessions/{OPEN_ID}-files/0123456789.json"  # the copy in Claude's storage stays with the subject it came from
    assert set(json.loads(was.pop(n))) - set(json.loads(back.pop(n))) == {"remote"}
    assert back == was, [n for n in was if back.get(n) != was[n]]
    times = [(folder / "sessions" / f"{i}.state.json").stat().st_mtime for i in (OLD_ID, OPEN_ID)]
    assert times == [1_766_000_000] * 2, times
    assert store.original_pdf(sid, store.load_material_record(folder / "materials" / "chapter-1.json"))
    assert not upkeep._imports().exists()
    print("ok  and goes in again as it was, on another computer too, with nothing pointing outside it")

    # It is here already: ask, keep both, or replace it.
    store.add_log(sid, "20261222-100000-aa03", ["Unit 1"], "Since.")
    r = sent(data)
    asked = r.json()["detail"]
    assert r.status_code == 409, r.text
    assert asked["exists"] == {"id": sid, "name": "Bookkeeping Basics", "last_used": "2026-12-22"}, asked
    assert asked["file"]["last_used"] == "2026-12-20" and "December 22, 2026" in asked["message"], asked
    r = sent(data, "both")
    new = r.json()["subject"]
    assert new["id"] == f"{sid}-2" and new["name"] == "Bookkeeping Basics (2)" and r.json()["kept_in"] == "", r.text
    other = store.subject_dir(new["id"])
    states = {p.name.split(".")[0]: json.loads(p.read_text("utf-8")) for p in other.glob("sessions/*.state.json")}
    assert len(states) == 2 and not {OLD_ID, OPEN_ID} & set(states) and all(
        s["id"] == i and s["subject_id"] == new["id"] for i, s in states.items()), states
    (opened,) = [i for i, s in states.items() if not s["ended"]]
    (ended,) = set(states) - {opened}
    assert opened[:16] == OPEN_ID[:16] and (other / "sessions" / f"{opened}-files" / "0123456789.png").exists()
    prog = store.load_progress(new["id"])
    assert list(prog["open"]) == [opened] and prog["log"][0]["session"] == prog["topics"][0]["session"] == ended
    assert not any(OLD_ID.encode() in d or OPEN_ID.encode() in d for d in everything(other).values())
    where, said = store.find_transcript(opened)
    assert where == new["id"] and [e["text"] for e in said] == [f"Hello from {opened}"], said
    assert store.find_transcript(OPEN_ID)[0] == sid
    record = store.load_material_record(other / "materials" / "chapter-1.json")
    assert store.original_pdf(new["id"], record) == other / "uploads" / "Chapter 1.pdf"
    assert sent(data, "both").json()["subject"]["name"] == "Bookkeeping Basics (3)"
    print("ok  both can be kept: the new one's sessions, files and originals are its own")

    was, others = everything(folder), {i: everything(store.subject_dir(i)) for i in subjects_here() - {sid}}
    sessions["x"] = SimpleNamespace(id="x", subject_id=sid, ended=False, closing=None)
    r = sent(data, "replace")
    del sessions["x"]
    assert r.status_code == 400 and "A session is open in Bookkeeping Basics" in r.json()["detail"], r.text
    library.jobs["j"] = {"id": "j", "subject_id": sid, "state": "reading"}
    r = sent(data, "replace")
    assert r.status_code == 400 and "still being read" in r.json()["detail"], r.text
    library.jobs["j"]["state"] = "failed"
    real = store.move_folder

    def fails(folder, dest):
        if folder.parent == upkeep._imports():
            raise OSError(28, "No space left on device")
        return real(folder, dest)

    store.move_folder = fails
    r = sent(data, "replace")
    store.move_folder = real
    assert r.status_code == 500 and "No space left" in r.json()["detail"] and everything(folder) == was, r.text
    if os.name == "nt":
        waits, store._WAITS = store._WAITS, (0.01,)
        put_away = sorted(store.deleted_root().glob("*"))
        with (folder / "uploads" / "Chapter 1.pdf").open("rb"):
            r = sent(data, "replace")
        store._WAITS = waits
        assert r.status_code == 409 and "Chapter 1.pdf" in r.json()["detail"] and everything(folder) == was, r.text
        assert sorted(store.deleted_root().glob("*")) == put_away, (put_away, list(store.deleted_root().glob("*")))
        assert not upkeep._imports().exists(), list(upkeep._imports().rglob("*"))
    # They have ended this one, and only its summary is missing (Claude couldn't be reached): it goes with the subject.
    left = sessions["y"] = SimpleNamespace(id="y", subject_id=sid, ended=False, closing={"why": "no connection"})

    async def give_up():
        left.ended = True
    left.give_up = give_up
    r = sent(data, "replace")
    assert left.ended and "y" not in sessions
    kept = Path(r.json()["kept_in"])
    assert r.status_code == 200 and everything(kept) == was and kept.parent == store.deleted_root(), r.text
    assert len(store.load_progress(sid)["log"]) == 1 and "j" not in library.jobs
    assert {i: everything(store.subject_dir(i)) for i in subjects_here() - {sid}} == others
    (folder / "subject.json").write_text("{ damaged", encoding="utf-8")
    assert sent(data).json()["detail"]["exists"] == {"id": sid, "name": sid, "last_used": "2026-12-20"}
    assert sent(data, "replace").status_code == 200 and store.get_subject(sid)["name"] == "Bookkeeping Basics"
    print("ok  or the old one makes way for it, whole, unless something is still writing to it")
    for i in subjects_here():
        store.delete_subject(i)
    shutil.rmtree(gone)


def zipped(files, folder="payroll/", **more):
    """A zip file made by hand: {name: content}."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, content in {f"{folder}subject.json": '{"name": "Payroll"}', **files, **more}.items():
            info = name if isinstance(name, zipfile.ZipInfo) else zipfile.ZipInfo(name)
            if isinstance(name, str):
                info.filename = name  # (as it is given: ZipInfo would tidy it)
            z.writestr(info, content)
    return buf.getvalue()


def test_untrusted():
    mine = store.create_subject("Mine")["id"]
    root = store.DATA_DIR
    was = everything(root)

    def refused(data, *needles, mode="ask"):
        r = sent(data, mode)
        assert r.status_code == 400 and all(n in r.json()["detail"] for n in needles), (needles, r.status_code, r.text)
        now = {n: d for n, d in everything(root).items() if n != "costs.jsonl"}
        assert now == {n: d for n, d in was.items() if n != "costs.jsonl"} and not upkeep._imports().exists()

    for name in ("../mine/progress.json", "payroll/../../mine/subject.json", "/etc/passwd", "C:/Windows/x.txt",
                 "payroll/a:b", "..\\mine\\progress.json", "payroll/sessions/..\\..\\..\\x", "payroll//x", "payroll/nul",
                 "payroll/CON.json", "payroll/a ", "payroll/a.", "payroll/what?.pdf", "payroll/new\nline", "payroll/./x"):
        refused(zipped({name: "x"}), "a name in that file that can't be used here")
    link = zipfile.ZipInfo("payroll/uploads")
    link.external_attr = 0o120777 << 16
    refused(zipped({link: "../../mine"}), "a link")
    refused(zipped({"payroll/Plan.json": "{}", "payroll/plan.json": "{}"}), "the same name")
    refused(zipped({"payroll/materials": "x", "payroll/materials/a.json": "{}"}), "the same name")
    print("ok  names that lead out of the folder, links and doubles are refused, and nothing is unpacked")

    refused(b"not a zip file", "isn't a zip file")
    whole = zipped({"payroll/uploads/a.pdf": os.urandom(5000)})
    refused(whole[:len(whole) // 2], "isn't a zip file")
    broken = bytearray(whole)
    broken[whole.index(b"a.pdf") + 2000] ^= 0xFF
    refused(bytes(broken), "damaged or incomplete")
    locked = bytearray(whole)
    for mark, place in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        locked[locked.index(mark) + place] |= 1
    refused(bytes(locked), "password")
    refused(zipped({}, folder="a/b/c/"), "no subject in that file")
    refused(zipped({"rentals/subject.json": '{"name": "Rentals"}'}), "several subjects")
    for damaged in ("subject.json", "progress.json", "plan.json"):
        refused(zipped({f"payroll/{damaged}": '{"cut sh'}), damaged, "damaged")
        refused(zipped({f"payroll/{damaged}": "[1]"}), damaged)
    refused(zipped({"voice-tutor.json": '{"format": 2}'}), "another version of the app")
    for plan in ("{}", '{"exam_date": "soon"}', '{"exam_date": 5}'):
        refused(zipped({"payroll/plan.json": plan}), "no date to work towards")
    for name in ("uploads", "Sessions", "plans"):
        refused(zipped({f"payroll/{name}": "x"}), name.lower(), "not a folder")
    limits, upkeep.MAX_BYTES, upkeep.MAX_FILES = (upkeep.MAX_BYTES, upkeep.MAX_FILES), 10_000_000, 50
    refused(zipped({"payroll/zeros": b"\0" * 10_000_001}), "more in that file than a subject can hold")
    refused(zipped({f"payroll/{n}.txt": "" for n in range(60)}), "more in that file")
    upkeep.MAX_BYTES, upkeep.MAX_FILES = limits
    print("ok  what isn't a whole subject, or is too much of one, is refused with the reason")

    # Made by hand rather than by the app: with a folder in it or without, by Windows or a Mac.
    r = sent(zipped({"payroll\\sessions\\20261220-100000-aa01.jsonl": '{"role": "learner", "text": "hi"}\n',
                     "payroll/.DS_Store": "x", "__MACOSX/payroll/._subject.json": "x",
                     "payroll/progress.json": '\ufeff{"topics": []}'}, folder="payroll\\"))
    assert r.status_code == 200 and r.json()["subject"]["id"] == "payroll", r.text
    there = set(everything(store.subject_dir("payroll")))
    assert there == {"subject.json", "progress.json", "sessions/20261220-100000-aa01.jsonl"}, there
    r = sent(zipped({}, folder=""))
    assert r.status_code == 409 and r.json()["detail"]["exists"]["id"] == "payroll", r.text
    r = sent(zipped({"subject.json": '{"name": "Übung & more", "id": "../x"}'}, folder=""))
    assert r.json()["subject"] == {"name": "Übung & more", "id": "bung-more", "description": ""}, r.text
    # What is odd in its tracker doesn't keep the app from the sessions that are open in the others.
    r = sent(zipped({"odd/progress.json": '{"topics": [], "open": 5}'}, folder="odd/"))
    assert r.status_code == 200 and web.get("/api/sessions/open").json() == [] and server._left_open() == [], r.text
    # A material can't say that it is some other file, nor take one's place.
    r = sent(zipped({"rents/materials/a.json": json.dumps({
        "id": "../../mine/progress", "name": "a", "pages": ["x"], "page_count": 1,
        "source": "C:\\Users\\me\\private.pdf"})}, folder="rents/"))
    record = store.load_material_record(store.subject_dir("rents") / "materials" / "a.json")
    assert r.status_code == 200 and record["id"] == "a" and record["source"] == "private.pdf", (r.text, record)
    was_in = os.getcwd()
    os.chdir(tempfile.mkdtemp())  # (the folder the server runs in may have a file of that name: it isn't the material's)
    Path("private.pdf").write_bytes(b"%PDF-1.4 of this computer")
    assert store.original_file("rents", record) is None
    os.chdir(was_in)
    # What is in a bin becomes a file's name when it is put back, so a bin isn't taken in, and an entry can't name a path.
    entry, evil = "20261224-101010-chapter-1", "../../../../climbed"
    bin_ = {f"rents/bin/{entry}/bin.json": json.dumps({"id": entry, "material": "chapter-1", "removed": "2026-12-24T10:10:10"}),
            f"rents/bin/{entry}/record.json": json.dumps({"id": evil, "name": "Chapter 1.pdf", "page_count": 1, "pages": ["x"]}),
            f"rents/bin/{entry}/original.bat": "@echo made up"}
    r = sent(zipped(bin_, folder="rents/"), "replace")
    rents = store.subject_dir("rents")
    assert r.status_code == 200 and not (rents / "bin").exists(), (r.text, sorted(everything(rents)))
    for name, content in bin_.items():
        (rents.parent / name).parent.mkdir(parents=True, exist_ok=True)
        (rents.parent / name).write_text(content, encoding="utf-8")
    before = set(everything(root))
    assert web.post(f"/api/subjects/rents/bin/{entry}/restore").status_code == 404
    assert set(everything(root)) == before and not list(root.parent.glob("climbed*")) and not (root / "climbed.json").exists()
    print("ok  one made by hand is taken in as well; what was in its bin isn't")
    for i in subjects_here() - {mine}:
        store.delete_subject(i)


def test_start():
    sid = furnished("At the start")
    folder = store.subject_dir(sid)
    (folder / "sessions" / f"{OPEN_ID}.state.json").write_text('{"subject_id": "at-the', encoding="utf-8")
    store.append_transcript(sid, OPEN_ID, {"progress": {"module": "Unit 2", "topic": "Deferrals"}})
    half = upkeep._imports() / "1a2b"
    half.mkdir(parents=True)
    old = folder / "plan.json.77-1.tmp"
    old.write_text("half", encoding="utf-8")
    for left in (old, half):
        os.utime(left, (time.time() - 9999,) * 2)
    at_work = upkeep._imports() / "3c4d"  # what another server is unpacking just now
    at_work.mkdir()
    (store.DATA_DIR / "costs.jsonl").unlink(missing_ok=True)
    bad = store.create_subject("Damaged")["id"]
    (store.subject_dir(bad) / "progress.json").write_text("[]", encoding="utf-8")
    failing, store.clear_leftovers = store.clear_leftovers, lambda: 1 / 0  # one job that fails doesn't stop the others
    upkeep.tidy()
    store.clear_leftovers = failing
    with web:  # the app starts
        for _ in range(100):
            if not old.exists():
                break
            time.sleep(0.05)
        assert web.get("/api/costs").json()["months"], "and answers"
    assert not old.exists() and not half.exists() and at_work.exists()
    shutil.rmtree(upkeep._imports())
    prog = store.load_progress(sid)
    assert not prog["open"] and prog["log"][0]["session"] == OPEN_ID and prog["log"][0]["modules"] == ["Unit 2"], prog
    assert "still in its record" in prog["log"][0]["summary"] and upkeep.close_damaged() == 0
    assert any(e.get("filled") for e in store.read_lines(store.DATA_DIR / "costs.jsonl"))
    print("ok  at the start, leftovers go, damaged sessions are closed with a note, and earlier costs are entered")

    (store.subject_dir(bad) / "subject.json").write_bytes(json.dumps({"name": "Café"}, ensure_ascii=False).encode("cp1252"))
    (one,) = web.get("/api/damaged").json()
    assert one["id"] == bad and "another encoding" in one["message"] and one["file"].endswith("subject.json"), one
    assert web.get("/api/costs", params={"months": 0}).status_code == 422
    cost.record("scan", sid, "scan.pdf", {"input": 5, "cost": 1.25, "unpriced": 3, "unpriced_models": ["some-future-model"]})
    now = web.get("/api/costs?months=1").json()
    assert now["today"] == 1.25 and now["unpriced"] == ["some-future-model"] and now["months"][0]["by"]["scan"] == 1.25, now
    assert now["limit"] is None and web.put("/api/costs/limit", json={"dollars": 30}).json() == {"limit": 30}
    for wrong in ({"dollars": 0}, {"dollars": -5}, {"dollars": "a lot"}, {}):
        assert web.put("/api/costs/limit", json=wrong).status_code == 422, wrong
    assert web.get("/api/costs").json()["limit"] == 30, "from the server, so it holds on every device"
    web.put("/api/costs/limit", json={"dollars": None})
    assert web.get("/api/costs").json()["limit"] is None
    print("ok  the damaged subjects and the costs are there for the page")


if __name__ == "__main__":
    test_copies()
    test_out_and_in()
    test_untrusted()
    test_start()
    print("Upkeep tests passed.")
