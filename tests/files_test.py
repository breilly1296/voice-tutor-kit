"""The data files: nothing is lost or damaged by a wrong encoding, another program or a program that was stopped.

    .venv\\Scripts\\python tests\\files_test.py
"""

import contextlib
import errno
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

DATA = Path(tempfile.mkdtemp())
os.environ.update(TUTOR_DATA_DIR=str(DATA), ANTHROPIC_API_KEY="", ELEVENLABS_API_KEY="")
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tutor import store  # noqa: E402
from tutor.materials import build_record  # noqa: E402

WINDOWS = os.name == "nt"  # only there does an open file stand in the way


def raises(kind, fn, *needles):
    try:
        fn()
    except kind as e:
        assert all(n in str(e) for n in needles), (needles, str(e))
        return e
    raise AssertionError(f"{kind.__name__} should have been raised")


def leftovers(folder=DATA):
    return [p.name for p in folder.rglob("*.tmp")]


@contextlib.contextmanager
def held(path, seconds=None):
    """The file open in "another program", for good or for so many seconds."""
    f = open(path, "rb")
    timer = threading.Timer(seconds, f.close) if seconds else None
    if timer:
        timer.start()
    try:
        yield
    finally:
        if timer:
            timer.join()
        f.close()


def test_encodings():
    sid = store.create_subject("Bookkeeping Basics")["id"]
    folder = store.subject_dir(sid)
    store.set_topic(sid, "Unit 1", "1.1 Debits and credits", "In progress", "")
    for name in ("subject.json", "progress.json"):  # as Notepad and Windows PowerShell write them
        text = (folder / name).read_text("utf-8").replace("\n", "\r\n")
        (folder / name).write_bytes(b"\xef\xbb\xbf" + text.encode())
    assert store.get_subject(sid)["name"] == "Bookkeeping Basics"
    assert store.load_progress(sid)["topics"][0]["topic"] == "1.1 Debits and credits"
    print("ok  a file saved with a byte-order mark reads like any other")

    # Edited by hand and saved in another encoding: that subject is reported, the others are still there.
    made = {}
    for name, encoding, says in (("Café accounts", "cp1252", "another encoding"), ("Till notes", "utf-16", "UTF-16")):
        bad = store.create_subject(name)["id"]
        path = store.subjects_root() / bad / "subject.json"
        path.write_bytes(json.dumps({"id": bad, "name": name}, ensure_ascii=False).encode(encoding))
        made[bad] = (path, path.read_bytes(), says)
    for name, text, says in (("Cut short", '{"id": "cut', "isn't valid JSON"), ("A list", "[]", "one JSON object")):
        bad = store.create_subject(name)["id"]
        path = store.subjects_root() / bad / "subject.json"
        path.write_text(text, encoding="utf-8")
        made[bad] = (path, path.read_bytes(), says)
    assert [s["id"] for s in store.list_subjects()] == [sid]
    damaged = {d["id"]: d for d in store.damaged_subjects()}
    assert set(damaged) == set(made)
    for bad, (path, was, says) in made.items():
        assert says in damaged[bad]["message"] and "subject.json" in damaged[bad]["message"], damaged[bad]
        assert damaged[bad]["file"] == str(path) and path.read_bytes() == was
        raises(store.DamagedFile, lambda: store.get_subject(bad), says)
    assert store.create_subject("Payroll")["id"] == "payroll"
    print("ok  a damaged subject is named with the reason, is left as it is, and the others stay listed")

    # The same for a tracker: nothing is saved over it.
    path = folder / "progress.json"
    good = path.read_bytes()
    for data in ("naïve".encode("cp1252"), b"[]", b""):
        path.write_bytes(data)
        raises(store.DamagedFile, lambda: store.set_topic(sid, "Unit 1", "1.2 Journals", "In progress", ""), "progress.json")
        assert path.read_bytes() == data
    path.write_bytes(good)
    store.save_progress(sid, {**store.load_progress(sid), "left_off": {"next_start": "half \ud83d a character"}})
    assert store.load_progress(sid)["left_off"]["next_start"] == "half ? a character"
    print("ok  a damaged tracker is never written over, and half a character doesn't stop a save")

    # What puts it right is named: the last copy that can be read, as the damaged file may have been copied since.
    copies, cut = folder / "snapshots", b'{"topics": ['
    store.shutil.rmtree(copies, ignore_errors=True)
    path.write_bytes(cut)
    raises(store.DamagedFile, lambda: store.load_progress(sid), "restore it from a backup")
    for name, data in (("2026-12-21", good), ("2026-12-21-101500", good), ("2026-12-22", cut)):
        (copies / name).mkdir(parents=True)
        (copies / name / "progress.json").write_bytes(data)
    raises(store.DamagedFile, lambda: store.load_progress(sid), f"put back the copy in {copies / '2026-12-21-101500'}.")
    path.write_bytes(good)
    print("ok  a damaged tracker's message names the last good copy of it")
    for bad in made:
        store.shutil.rmtree(store.subjects_root() / bad)


def test_folders():
    sid = store.create_subject("Rentals")["id"]
    root = store.subjects_root()
    store.shutil.copytree(root / sid, root / "rentals-backup")
    store.shutil.copytree(root / sid, root / "Rentals - Copy")
    store.shutil.copytree(root / sid, root / "no-name")
    (root / "no-name" / "subject.json").unlink()
    listed = {s["id"]: s["name"] for s in store.list_subjects()}
    assert listed["rentals"] == listed["rentals-backup"] == "Rentals", listed  # each opens its own folder
    store.set_topic("rentals-backup", "Unit 1", "Deposits", "In progress", "")
    assert not store.load_progress(sid)["topics"]
    damaged = {d["id"]: d["message"] for d in store.damaged_subjects()}
    assert "rename it" in damaged["Rentals - Copy"] and "no subject.json" in damaged["no-name"], damaged
    # A session belongs to the subject it lies in, whatever its own file says: what is said in it is saved there.
    lies, says = "20261220-100000-aa01", {"subject_id": sid, "id": "20261220-100000-ffff", "ended": False}
    store.save_session_state("rentals-backup", lies, says)
    found = store.find_session_state(lies)
    assert (found["subject_id"], found["id"]) == ("rentals-backup", lies), found
    for name in ("Rentals - Copy", "no-name", "rentals-backup"):
        store.shutil.rmtree(root / name)
    print("ok  a copied folder is a subject of its own; one that can't be opened is reported with what to do")


def test_far_away():
    """The hosted app's files are a network away: what hasn't changed isn't fetched again, and a book's files come together."""
    sid = store.create_subject("Far Away")["id"]
    for n in range(12):
        store.save_material_record(sid, build_record(f"chapter-{n:02}", f"Chapter {n:02}.txt", [f"Page one of {n}."], {}, kind="text"))
    store.set_topic(sid, "Unit 1", "1.1 Assets", "In progress", "")
    tracker = store.subject_dir(sid) / "progress.json"
    trips, together, now, real, count = [], [], set(), Path.read_bytes, threading.Lock()

    def status():
        return next((t["status"] for t in store.load_progress(sid)["topics"]), None)

    def far(path):
        with count:
            trips.append(path.name)
            now.add(threading.get_ident())
            together.append(len(now))
        time.sleep(0.02)
        try:
            return real(path)
        finally:
            with count:
                now.discard(threading.get_ident())

    Path.read_bytes = far
    try:
        store._last_read.clear()
        store._summaries.clear()
        for _ in range(3):
            assert store.get_subject(sid)["name"] == "Far Away" and status(), "the tracker is read"
        assert sorted(trips) == ["progress.json", "subject.json"], trips
        # What the app writes, and what another program does, is read again.
        store.set_topic(sid, "Unit 1", "1.1 Assets", "Demonstrated", "")
        assert status() == "Demonstrated"
        tracker.write_text(tracker.read_text("utf-8").replace("Demonstrated", "In progress"), "utf-8")
        assert status() == "In progress"
        tracker.unlink()
        assert status() is None, "a file that is gone isn't remembered"

        trips.clear()
        together.clear()
        names = [s["name"] for s in store.material_summaries(sid)]
        assert names == [f"Chapter {n:02}.txt" for n in range(12)] and len(trips) == 12 and max(together) > 3, (names, trips, together)
        store.material_summaries(sid)
        assert len(trips) == 12, "nothing changed: nothing is fetched"
        # One that can't be had just then is read by itself, with patience; a damaged one doesn't keep the others away.
        store._summaries.clear()
        (store.materials_dir(sid) / "chapter-03.json").write_text("{", "utf-8")
        busy = [2 if store._WAITS else 0]  # (only Windows keeps a file from others while a program has it open)

        def in_use(path):
            if path.name == "chapter-05.json" and busy[0]:
                busy[0] -= 1
                raise PermissionError(errno.EACCES, "in use")
            return real(path)
        Path.read_bytes = in_use
        names = [s["name"] for s in store.material_summaries(sid)]
        assert names == [f"Chapter {n:02}.txt" for n in range(12) if n != 3] and not busy[0], names
    finally:
        Path.read_bytes = real
    print("ok  what hasn't changed isn't fetched again, and a book's files come together")


def test_out_of_reach():
    """The disk (the hosted app's bucket) answers with an error for a moment."""
    read, gone = store.read_text, ["/subject.json"]

    def read_text(path):
        if any(path.as_posix().endswith(g) for g in gone):
            raise OSError(errno.EIO, "Input/output error", str(path))
        return read(path)

    here = {s["id"] for s in store.list_subjects()}
    store.read_text = read_text
    try:
        raises(OSError, store.list_subjects, "Input/output error")  # (an empty list would say that there are no subjects)
        gone[:] = ["/payroll/subject.json"]
        assert {s["id"] for s in store.list_subjects()} == here - {"payroll"}
        (damaged,) = store.damaged_subjects()
        assert damaged["message"].startswith("payroll can't be opened just now: its subject.json couldn't be read (Input/output"), damaged
    finally:
        store.read_text = read
    assert {s["id"] for s in store.list_subjects()} == here
    print("ok  a disk that can't be read for a moment isn't taken for one without subjects")

    assert store.create_subject("Con")["id"] == "con-1" and store.create_subject("COM1")["id"] == "com1-1"
    long = store.create_subject("Accounts payable and receivable for the smaller shop")["id"]
    assert not long.endswith("-") and store.get_subject(long)
    print("ok  names that Windows keeps for itself make folders that can be opened")


def test_held_files():
    sid = store.create_subject("Held")["id"]
    path = store.subject_dir(sid) / "progress.json"
    store.set_topic(sid, "Unit 1", "Accruals", "In progress", "")
    with held(path, 0.3):
        store.set_topic(sid, "Unit 1", "Accruals", "Demonstrated", "")
    assert store.load_progress(sid)["topics"][0]["status"] == "Demonstrated"
    print("ok  a file another program has open for a moment is written all the same")

    if WINDOWS:
        was, waits = path.read_bytes(), store._WAITS
        store._WAITS = (0.01, 0.01)
        try:
            with held(path):
                e = raises(store.InUse, lambda: store.set_topic(sid, "Unit 1", "Accruals", "Not started", ""),
                           "progress.json", "another program has it open")
                assert isinstance(e, PermissionError) and e.strerror == str(e)
            assert path.read_bytes() == was and not leftovers(), leftovers()
            path.chmod(0o444)
            raises(store.InUse, lambda: store.set_topic(sid, "Unit 1", "Accruals", "Not started", ""), "read-only")
            path.chmod(0o666)
            assert path.read_bytes() == was and not leftovers(), leftovers()
        finally:
            store._WAITS = waits
        print("ok  one that stays open is reported by name, with the old file whole and nothing left behind")

        import msvcrt

        with open(path, "r+b") as f:  # a program that lets nobody else read it either
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)

            def let_go():
                time.sleep(0.3)
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

            other = threading.Thread(target=let_go)
            other.start()
            assert store.load_progress(sid)["topics"][0]["topic"] == "Accruals"
            other.join()
        print("ok  a file that is locked against reading is waited for")

    def full(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")

    real, was = os.fsync, path.read_bytes()
    os.fsync = full
    try:
        raises(OSError, lambda: store.set_topic(sid, "Unit 1", "Accruals", "Not started", ""), "No space")
        raises(OSError, lambda: store.write_bytes(path.with_name("page.pdf"), b"%PDF"), "No space")
    finally:
        os.fsync = real
    assert path.read_bytes() == was and not leftovers() and not path.with_name("page.pdf").exists()
    print("ok  a full disk leaves the old file whole and nothing half-written")

    # What a program that was stopped half-way left behind goes at the next start; nobody else's files do.
    stale = [path.with_name(n) for n in ("progress.json.4242-17.tmp", "plan.json.1-2.tmp")]
    kept = [path.with_name(n) for n in ("mine.tmp", "progress.json.99-1.tmp")]
    for p in stale + kept:
        p.write_text("x", encoding="utf-8")
    for p in stale + kept[:1]:
        os.utime(p, (time.time() - 7200,) * 2)
    assert store.clear_leftovers() == 2 and [p.exists() for p in stale + kept] == [False, False, True, True]
    for p in kept:
        p.unlink()
    print("ok  what a stopped program left behind is cleared, but nothing else")


def everything(folder):
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def test_deleting():
    sid = store.create_subject("Going away")["id"]
    folder = store.subject_dir(sid)
    (folder / "uploads").mkdir()
    (folder / "uploads" / "chapter one.pdf").write_bytes(b"%PDF-1.4 made up")
    store.set_topic(sid, "Unit 1", "Accruals", "Demonstrated", "")
    was = everything(folder)
    if WINDOWS:
        waits, store._WAITS = store._WAITS, (0.01, 0.01)
        with held(folder / "uploads" / "chapter one.pdf"):
            raises(store.InUse, lambda: store.delete_subject(sid), "chapter one.pdf", "Nothing was changed")
        store._WAITS = waits
        assert everything(folder) == was and store.get_subject(sid)["name"] == "Going away"
        assert not list(store.deleted_root().glob("*")) if store.deleted_root().exists() else True
        print("ok  deleting a subject that has a file open changes nothing and says which file")

    # A disk that can't move a folder (the hosted app's bucket): copied whole, and only then taken away.
    real_rename, real_tree = os.rename, store.shutil.copytree

    def cannot(*_a):
        raise OSError(errno.ENOSYS, "Function not implemented")

    def breaks(*args, **kwargs):
        real_tree(*args, **kwargs)
        raise OSError(errno.EIO, "I/O error")

    os.rename, store.shutil.copytree = cannot, breaks
    try:
        raises(OSError, lambda: store.delete_subject(sid), "I/O error")
        assert everything(folder) == was and not list(store.deleted_root().iterdir())
        assert sid in {s["id"] for s in store.list_subjects()}
        store.shutil.copytree = real_tree
        gone = store.delete_subject(sid)
    finally:
        os.rename, store.shutil.copytree = real_rename, real_tree
    assert everything(gone) == was and not folder.exists() and sid not in {s["id"] for s in store.list_subjects()}
    os.rename(gone, folder)
    assert store.get_subject(sid)["name"] == "Going away" and store.load_progress(sid)["topics"]
    print("ok  where a folder can't be moved it is copied: whole or not at all, and it can be put back")

    # A place that is taken is never written over, let alone cleared, whether the folder is moved or copied.
    other = store.subject_dir(store.create_subject("Already here")["id"])
    there = everything(other)
    for os.rename in (real_rename, cannot):
        try:
            raises(OSError, lambda: store.move_folder(folder, other))
        finally:
            os.rename = real_rename
        assert everything(other) == there and everything(folder) == was
    print("ok  moving a folder to a place that is taken changes neither")
    # Were the program stopped while the old folder is being removed, what is left isn't taken for a subject.
    (folder / "subject.json").unlink()
    (folder / store.UNFINISHED).touch()
    assert not store.list_subjects() or sid not in {s["id"] for s in store.list_subjects()}
    assert sid not in {d["id"] for d in store.damaged_subjects()}
    store.shutil.rmtree(folder)


def test_transcripts():
    sid = store.create_subject("Transcripts")["id"]
    path = store.session_log_path(sid, "20261224-090000-ab12")
    path.parent.mkdir(exist_ok=True)
    store.append_lines(path, [{"role": "learner", "text": "one\u2028two"}])
    with open(path, "ab") as f:  # the power went while this was being written, and the app was started again
        f.write(b'{"role": "tutor", "te')
    store._whole.clear()

    class Full:
        def __init__(self, f):
            self.f = f

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.f.close()

        def write(self, data):
            self.f.write(data[:len(data) // 2])
            if len(data) > 1:
                raise OSError(errno.ENOSPC, "No space left on device")

        def __getattr__(self, name):
            return getattr(self.f, name)

    real = Path.open
    Path.open = lambda self, mode: Full(real(self, mode))
    try:
        raises(OSError, lambda: store.append_lines(path, [{"role": "tutor", "text": "lost to a full disk"}]), "No space")
    finally:
        Path.open = real
    store.append_lines(path, [{"role": "tutor", "text": "three"}])
    subject, entries = store.find_transcript("20261224-090000-ab12")
    assert subject == sid and [e.get("text") for e in entries] == ["one\u2028two", "three"], entries
    with held(path, 0.2):
        store.append_lines(path, [{"role": "learner", "text": "four"}])
    assert len(store.find_transcript("20261224-090000-ab12")[1]) == 3
    print("ok  a transcript cut short goes on, and an entry with an odd line break in it is still one entry")

    # What turns out not to have been meant for the tutor goes out again, in the same write as what is added; all else stays, to the byte.
    kept, theirs, event = path.read_bytes(), {"t": "1", "role": "learner", "text": "SECRET\u2028 é"}, {"t": "1", "event": "listening"}
    store.append_lines(path, [event, theirs, event])
    with open(path, "ab") as f:
        f.write(store._line(theirs)[:-4])  # (it was written a second time, but not to its end)
    store._whole.clear()
    with held(path, 0.2):
        store.append_lines(path, [{"event": "overheard"}], without=[theirs, event])
    kept += b'{"t": "1", "event": "listening"}\n{"event": "overheard"}\n'
    assert path.read_bytes() == kept, path.read_bytes()[len(kept) - 100:]
    with open(path, "ab") as f:
        f.write(b'{"t": "1", "role": "tut')
    store.append_lines(path, [], without=[theirs, {"event": "never there"}])
    assert path.read_bytes() == kept + b'{"t": "1", "role": "tut\n', path.read_bytes()[len(kept):]
    real, store.os.replace = store.os.replace, lambda *_: (_ for _ in ()).throw(OSError(errno.ENOSPC, "No space left on device"))
    try:
        raises(OSError, lambda: store.append_lines(path, [theirs], without=[{"event": "overheard"}]), "No space")
    finally:
        store.os.replace = real
    assert path.read_bytes() == kept + b'{"t": "1", "role": "tut\n' and not leftovers(), "all of it or nothing"
    print("ok  entries go out of a transcript without a trace, and nothing else does")

    # The saved state can't be read: what was said still can.
    state = path.with_suffix(".state.json")
    for data in (b"{ not json", "é".encode("utf-16"), b"[]"):
        state.write_bytes(data)
        assert store.find_session_state("20261224-090000-ab12") is None
    from tutor.session import record
    assert "four" in json.dumps(record("20261224-090000-ab12")), record("20261224-090000-ab12")
    assert state.read_bytes() == b"[]"
    print("ok  a session whose saved state is damaged still gives its transcript")


WRITER = """
import sys
from tutor import store
sid, who = sys.argv[1:]
for i in range(40):
    store.set_topic(sid, "Unit 1", f"Topic {who} {i}", "In progress", "")
"""
SITTER = """
import sys, time
from tutor import store
with store._lock:
    print("held", flush=True)
    time.sleep(float(sys.argv[1]))
"""


def program(code, *args):
    return subprocess.Popen([sys.executable, "-X", "utf8", "-c", code, *args], cwd=ROOT, stdout=subprocess.PIPE, text=True)


def test_two_programs():
    sid = store.create_subject("Together")["id"]
    others = [program(WRITER, sid, who) for who in "ab"]
    for i in range(40):
        store.set_topic(sid, "Unit 1", f"Topic here {i}", "In progress", "")
        time.sleep(0.01)
    assert [p.wait(90) for p in others] == [0, 0]
    topics = {t["topic"] for t in store.load_progress(sid)["topics"]}
    assert len(topics) == 120, len(topics)
    print("ok  the app and the command line writing at the same time lose none of each other's changes")

    other = program(SITTER, "4")
    assert other.stdout.readline().strip() == "held"
    patience, store.LOCK_PATIENCE_S = store.LOCK_PATIENCE_S, 0.3
    try:
        t0 = time.monotonic()
        store.set_topic(sid, "Unit 1", "Topic here 0", "Demonstrated", "")
        waited = time.monotonic() - t0
        store.set_topic(sid, "Unit 1", "Topic here 1", "Demonstrated", "")
        again = time.monotonic() - t0 - waited
    finally:
        store.LOCK_PATIENCE_S = patience
    assert 0.25 < waited < 2.5 and again < 0.25, (waited, again)
    other.kill()  # let go of however it ends
    other.wait(30)
    store._lock._off_until = 0
    t0 = time.monotonic()
    store.set_topic(sid, "Unit 1", "Topic here 2", "Demonstrated", "")
    assert store._lock._off_until == 0 and time.monotonic() - t0 < 2
    print("ok  a program that sits on the data doesn't stop the app, and one that is killed lets go of it")


if __name__ == "__main__":
    test_encodings()
    test_folders()
    test_far_away()
    test_out_of_reach()
    test_held_files()
    test_deleting()
    test_transcripts()
    test_two_programs()
    assert not leftovers(), leftovers()
    print("File tests passed.")
