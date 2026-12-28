"""On-disk storage: subjects, their materials and the learner's progress.

data/subjects/<subject-id>/
    subject.json        name, description and style ("discussion" for a book club; otherwise a course)
    progress.json       topics with statuses, "where we left off", the review list and notes (see memory.py), session log
    ideas.json          a book club's writing ideas, drawn from its conversations
    materials/<id>.json extracted pages of each uploaded file
    uploads/            the original files, and in .jobs what is on its way to becoming a material (see intake.py)
    bin/                materials that were removed, for a month (see bin.py)
    sessions/<id>.jsonl transcript of each tutoring session
    snapshots/<day>/    the tracker, plan, course map and ideas as they were when that day began (see keep_copies)

Files are read and written by read_text and write_text (JSON by _read and _write), while holding _lock.
"""

from __future__ import annotations

import contextlib
import errno
import functools
import hashlib
import json
import os
import re
import shutil
import threading
import time
import unicodedata
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config
from .config import DATA_DIR
from .log import log
from .materials import short_name, upgrade

STATUSES = [
    "Not started",
    "In progress",
    "Practised with support",
    "Demonstrated",
    "Retention confirmed",
]

# How a subject's sessions go. A course (no style) is tutored: questions, hints and a topic tracker. A
# discussion is a book club: an open conversation about what the learner is reading, with no quizzing and no
# tracker, whose ideas for writing are kept in a notebook (ideas.json).
DISCUSSION = "discussion"
STYLES = ("", DISCUSSION)
# What a course is studied for: an exam on a date, or to understand it and keep it. "": not said.
PURPOSES = ("", "exam", "life")

LOCK_PATIENCE_S = 10.0


class _DataLock:
    """The one lock on the data files: whoever reads, changes and writes one back holds it all the way through, so that
    nobody else's change made in between is lost.

    Between the server's threads it is an ordinary lock. Between programs (the command line, used while the app runs) it
    is a lock on the file .lock in the data folder, which the system lets go of when a program ends, however it ends. A
    program that sits on it for longer than LOCK_PATIENCE_S is not waited for: the app mustn't stop answering for it."""

    def __init__(self) -> None:
        self._threads = threading.RLock()
        self._depth = 0
        self._file = None    # open from the first use on
        self._held = False   # whether the lock on the file is ours now
        # Not used until then. (The hosted app is alone with its data, on a disk that has no locks: never.)
        self._off_until = float("inf") if os.environ.get("K_SERVICE") else 0.0

    def __enter__(self) -> "_DataLock":
        self._threads.acquire()
        self._depth += 1
        if self._depth == 1 and time.monotonic() >= self._off_until:
            try:
                self._hold()
            except BaseException:
                self.__exit__()
                raise
        return self

    def __exit__(self, *_) -> None:
        self._depth -= 1
        if self._depth == 0 and self._held:
            self._held = False
            _unlock_file(self._file)
        self._threads.release()

    def _hold(self) -> None:
        if self._file is None:
            try:
                self._file = open(DATA_DIR / ".lock", "ab")  # noqa: SIM115 - kept open for as long as the program runs
            except OSError:
                return  # no data folder yet, or one that can't be written to (which the server says when it starts)
        give_up = time.monotonic() + LOCK_PATIENCE_S
        while not (held := _lock_file(self._file)):
            if held is None or time.monotonic() > give_up:
                self._off_until = float("inf") if held is None else time.monotonic() + 60
                log.warning("Going on without the lock on the data folder: "
                            + ("files can't be locked there." if held is None else "another program has held it for long."))
                return
            time.sleep(0.005)
        self._held = True


if os.name == "nt":
    import msvcrt

    def _lock_file(f) -> bool | None:
        """Lock the file if nobody else has it. False: somebody has. None: files can't be locked here."""
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            return True
        except PermissionError:
            return False
        except OSError:
            return None

    def _unlock_file(f) -> None:
        with contextlib.suppress(OSError):
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def _lock_file(f) -> bool | None:
        """Lock the file if nobody else has it. False: somebody has. None: files can't be locked here."""
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except BlockingIOError:
            return False
        except OSError:
            return None

    def _unlock_file(f) -> None:
        with contextlib.suppress(OSError):
            fcntl.flock(f, fcntl.LOCK_UN)


_lock = _DataLock()


def locked(fn):
    """Run a read-modify-write of the data files under the one data lock."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _lock:
            return fn(*args, **kwargs)
    return wrapper


def study_date(now: datetime | None = None) -> date:
    """The study day a moment belongs to. A day runs until the early morning (config.DAY_START_HOUR), so
    work done after midnight still counts for the day it was started on. Everything the app dates (the plan,
    the session log, the tracker) goes by this day."""
    return ((now or datetime.now()) - timedelta(hours=config.DAY_START_HOUR)).date()


_DEVICES = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)")  # names Windows keeps for itself, in every folder


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:48].strip("-")
    return f"{s}-1" if _DEVICES.fullmatch(s) else s or "subject"


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


class DamagedFile(ValueError):
    """A data file that can't be used as it is: not valid JSON, or not UTF-8 (a hand edit gone wrong, or a write cut
    short). It is left as it is: were it taken for an empty one, the next save would replace it, and whatever could
    have been recovered from it would be gone."""


class InUse(PermissionError):
    """A file that couldn't be written, moved or read because another program has it open. Nothing was changed."""

    def __init__(self, path: Path, why: str = "another program has it open. Close it there and try again") -> None:
        super().__init__(errno.EACCES, f"{path.name} in {path.parent} can't be used: {why}. Nothing was changed.")

    def __str__(self) -> str:
        return self.strerror


# Windows won't replace, move or remove a file while another program has it open. A virus scanner, a backup or a sync
# program lets go of it within moments, so the app tries again for about two seconds before it says so.
_WAITS = (0.01, 0.02, 0.05, 0.1, 0.2, 0.4, 0.6, 0.7) if os.name == "nt" else ()


def _patiently(action, path: Path):
    """Do something with a file, trying again for a while if another program is in the way."""
    for wait in _WAITS:
        try:
            return action()
        except PermissionError:
            time.sleep(wait)
    try:
        return action()
    except PermissionError as e:
        if not _WAITS:
            raise
        if path.is_file() and not os.access(path, os.W_OK):
            raise InUse(path, "it is marked read-only") from e
        raise InUse(path) from e


def _newest_copy(path: Path) -> Path | None:
    """The latest copy of a data file that can be read: the file may have been copied since it was damaged."""
    for copy in sorted(path.parent.glob(f"snapshots/*/{path.name}"), reverse=True):
        with contextlib.suppress(ValueError, OSError):
            json.loads(copy.read_text("utf-8-sig"))
            return copy
    return None


def _damaged(path: Path, why: str) -> DamagedFile:
    copy = _newest_copy(path) if path.name in COPIED else None
    way_out = f"put back the copy in {copy.parent}" if copy else "restore it from a backup"
    return DamagedFile(f"{path.name} in {path.parent} can't be read: {why}. Fix the file or {way_out}. "
                       "Nothing has been overwritten.")


# The small files that nearly every request needs, as they were last read: when a file changed and its size, and its text.
# (On the hosted app each reading of one is a trip over the network, and a page asks for a dozen of them as it opens.)
_last_read: dict[Path, tuple[tuple[int, int], str]] = {}


def read_text(path: Path) -> str:
    """A data file's text. It is UTF-8, with or without the mark that Notepad and Windows PowerShell put at the start."""
    kept = path.name in COPIED or path.name in ("subject.json", "learner.json")
    with _lock:  # never read a file halfway through being replaced
        if kept:
            stamp = _stamp(path)
            if (last := _last_read.get(path)) and last[0] == stamp:
                return last[1]
        text = _decoded(path, _patiently(path.read_bytes, path))
        if kept:
            _last_read[path] = stamp, text
        return text


def _stamp(path: Path) -> tuple[int, int]:
    st = _patiently(path.stat, path)
    return st.st_mtime_ns, st.st_size


def _decoded(path: Path, data: bytes) -> str:
    try:
        return data.decode("utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        kind = "UTF-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "another encoding"
        raise _damaged(path, f"it was saved as {kind}, not UTF-8") from None


def _read(path: Path, default, data: bytes | None = None):
    """The JSON in a data file, or `default` when there is no such file. data: what is in it, for one read already."""
    try:
        text = read_text(path) if data is None else _decoded(path, data)
    except (FileNotFoundError, NotADirectoryError):
        return default
    try:
        return json.loads(text)
    except ValueError as e:
        raise _damaged(path, f"it isn't valid JSON ({e})") from None


def _read_object(path: Path, default):
    """As _read, for a file that holds one JSON object (nearly all of the app's own do)."""
    data = _read(path, default)
    if data is not None and not isinstance(data, dict):
        raise _damaged(path, "it holds something else than it should (it must be one JSON object)")
    return data


def _write(path: Path, data) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=1))


on_saved: list[Callable[[Path], None]] = []  # told of every data file that was written (see notice.py): must be quick


def write_text(path: Path, text: str) -> None:
    """Write a data file whole: beside its place first, then into it, so that it is never seen half-written."""
    with _lock:
        _last_read.pop(path, None)
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.name in COPIED and path.parent.parent == subjects_root():
            _keep_for_the_day(path.parent)
        with _beside(path) as tmp:
            write_durably(tmp, text, newline="\n")
    for tell in on_saved:
        tell(path)


def write_bytes(path: Path, data: bytes) -> None:
    """The same for a file that isn't text, in a folder that is there. (Such files are big and written only once: the
    others don't have to wait for them.)"""
    with _beside(path) as tmp, open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


@contextlib.contextmanager
def _beside(path: Path):
    """A temporary file to write what belongs in `path` to: it takes that place once it is written, or is removed."""
    tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        yield tmp
        _patiently(lambda: os.replace(tmp, path), path)
    except BaseException:
        with contextlib.suppress(OSError):
            tmp.unlink()
        raise


def write_durably(path: Path, text: str, newline: str | None = None) -> None:
    """Write a file and make sure it is on disk before it takes the place of the one it replaces. Without the
    fsync, a power cut soon after can leave the new name pointing at an empty file, which the app then refuses
    to read (see _read). On the hosted app's mounted bucket the fsync is the upload closing the file would do.
    Half a character (some PDFs' text has them) is written as a question mark: it must not stop the rest being saved."""
    with open(path, "w", encoding="utf-8", errors="replace", newline=newline) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


def clear_leftovers() -> int:
    """Remove what a program that was stopped half-way through a write left beside the data files. Returns how many."""
    n = 0
    for path in DATA_DIR.rglob("*.tmp"):
        with contextlib.suppress(OSError):
            if re.search(r"\.\d+-\d+\.tmp$", path.name) and time.time() - path.stat().st_mtime > 3600:
                path.unlink()
                n += 1
    return n


# ---------------------------------------------------------------------------
# Copies of what is written over and over, so that a bad import or a wrong turn can be taken back. They are listed and
# put back by upkeep.py.
# ---------------------------------------------------------------------------

COPIED = ("progress.json", "plan.json", "course.json", "ideas.json")
COPIES_KEPT = 14  # study days, and as many copies made in between

_copied: dict[str, date] = {}  # subject folder -> the last study day known to have its copies


def _copy_into(folder: Path, name: str) -> bool:
    """Copy the files into snapshots/<name>, those that aren't there yet. Whether there was anything to copy."""
    dest, some = folder / "snapshots" / name, False
    for file in COPIED:
        if (folder / file).exists() and not (dest / file).exists():
            dest.mkdir(parents=True, exist_ok=True)
            with _beside(dest / file) as tmp:
                shutil.copyfile(folder / file, tmp)
            some = True
    return some


def _keep_for_the_day(folder: Path) -> bool:
    """Before the first change of a study day: copy the files as the day before left them. Whether that was done now."""
    today = study_date()
    if _copied.get(str(folder)) == today:
        return False
    done = False
    try:
        done = _copy_into(folder, today.isoformat())
        if done:
            _drop_old_copies(folder / "snapshots")
    except OSError as e:  # a full disk, say: the write itself will tell whether that is one
        log.warning(f"The day's copies for {folder.name} couldn't be kept ({type(e).__name__}).")
    _copied[str(folder)] = today
    return done


COPIES_NAME = re.compile(r"\d{4}-\d\d-\d\d(-\d{6})?")


def _drop_old_copies(folder: Path) -> None:
    names = sorted((d.name for d in folder.glob("*") if COPIES_NAME.fullmatch(d.name)), reverse=True)
    for some in ([n for n in names if len(n) == 10], [n for n in names if len(n) > 10]):
        for name in some[COPIES_KEPT:]:
            shutil.rmtree(folder / name, ignore_errors=True)


def keep_copies(subject_id: str) -> str:
    """Copy the tracker, plan, course map and ideas as they are at this moment, before something replaces them whole (an
    import, a plan built again, earlier copies put back). Returns the name of the copies: the study day ("2026-12-23") if
    nothing had been changed yet that day, or else the day and the time ("2026-12-23-140512")."""
    with _lock:
        folder, now, today = subject_dir(subject_id), datetime.now(), study_date().isoformat()
        begun = (folder / "snapshots" / today).exists()  # then those copies are from earlier today, not of this moment
        if _keep_for_the_day(folder) and not begun:
            return today
        while (folder / "snapshots" / (name := now.strftime("%Y-%m-%d-%H%M%S"))).exists():
            now += timedelta(seconds=1)
        _copy_into(folder, name)
        _drop_old_copies(folder / "snapshots")
        return name


def subjects_root() -> Path:
    return DATA_DIR / "subjects"


_SUBJECT_ID = re.compile(r"[a-z0-9-]+")


def subject_dir(subject_id: str) -> Path:
    if not _SUBJECT_ID.fullmatch(subject_id or ""):
        raise KeyError(subject_id)
    d = subjects_root() / subject_id
    if not (d / "subject.json").exists():
        raise KeyError(subject_id)
    return d


# ---------------------------------------------------------------------------
# Subjects
# ---------------------------------------------------------------------------


def _subjects() -> tuple[list[dict], list[dict]]:
    """Every subject that can be opened, and the ones that can't: see list_subjects and damaged_subjects. When the disk (or
    the hosted app's bucket) gives none of them, that is its error, and not an empty list."""
    root = subjects_root()
    fine, damaged, trouble = [], [], None
    for d in sorted(root.iterdir()) if root.is_dir() else ():
        try:
            meta = _subject(d)
        except (DamagedFile, OSError) as e:  # one damaged subject mustn't hide the others
            message = str(e)
            if not isinstance(e, (DamagedFile, InUse)):
                trouble = e
                message = (f"{d.name} can't be opened just now: its subject.json couldn't be read "
                           f"({e.strerror or type(e).__name__}). Load the page again in a moment.")
            damaged.append({"id": d.name, "file": str(d / "subject.json"), "message": message})
            continue
        if meta:
            fine.append(meta)
    if trouble and not fine:
        raise trouble
    return fine, damaged


def _purpose(value: str) -> str:
    value = (value or "").strip().lower()
    if value not in PURPOSES:
        raise ValueError(f"Unknown purpose {value!r}: use 'exam', 'life', or leave it empty.")
    return value


def _subject(folder: Path) -> dict | None:
    """What a subject's folder says about it. It goes by the folder's name: a folder that was copied, or put back under
    another name, is a subject of its own. None if there is no subject in it."""
    meta = _read_object(folder / "subject.json", None)
    if meta is None:
        if (folder / "progress.json").exists() and not (folder / UNFINISHED).exists():
            raise DamagedFile(f"There is no subject.json in {folder}, though the rest of a subject is there. Put it back "
                              f'from a backup, or write one that says {{"name": "..."}}.')
        return None
    if not _SUBJECT_ID.fullmatch(folder.name):
        raise DamagedFile(f"The folder {folder} can't be opened under that name: rename it, using only small letters, "
                          "digits and hyphens.")
    meta.setdefault("description", "")
    meta.update(id=folder.name, name=str(meta.get("name") or folder.name))
    return meta


UNFINISHED = ".unfinished"  # an empty file in a folder that is still being copied into place, or taken away


def _open_elsewhere(folder: Path) -> Path | None:
    """The file in a folder that another program has open, for saying which. (On Windows such a file can't be renamed,
    not even to the name it has.)"""
    for path in folder.rglob("*"):
        try:
            if path.is_file():
                os.rename(path, path)
        except PermissionError:
            return path
        except OSError:
            continue
    return None


def list_subjects() -> list[dict]:
    fine, damaged = _subjects()
    for d in damaged:
        if d["message"] not in _said:
            _said.add(d["message"])
            log.error(f"Skipping a subject: {d['message']}")
    return fine


_said: set[str] = set()  # what list_subjects has put in the log, which it needn't repeat every time a page asks


def damaged_subjects() -> list[dict]:
    """The subjects list_subjects leaves out because their description can't be read: {id, file, message}, the message
    saying what is wrong and what to do."""
    return _subjects()[1]


def create_subject(name: str, description: str = "", style: str = "", purpose: str = "") -> dict:
    name = name.strip()
    if not name:
        raise ValueError("A subject needs a name.")
    style = (style or "").strip().lower()
    if style not in STYLES:
        raise ValueError(f"Unknown style {style!r}: leave it empty for a course, or use {DISCUSSION!r} for a book club.")
    purpose = _purpose(purpose)
    with _lock:
        base = _slug(name)
        sid, n = base, 2
        while (subjects_root() / sid).exists():
            sid, n = f"{base}-{n}", n + 1
        meta = {"id": sid, "name": name, "description": description.strip(), "created": _now()}
        if style:
            meta["style"] = style
        elif purpose:
            meta["purpose"] = purpose
        _write(subjects_root() / sid / "subject.json", meta)
        _write(subjects_root() / sid / "progress.json", _empty_progress())
        return meta


def get_subject(subject_id: str) -> dict:
    return _subject(subject_dir(subject_id)) or {}


def is_discussion(subject: dict) -> bool:
    """A book club: talked about freely, with writing ideas kept instead of a topic tracker."""
    return (subject or {}).get("style") == DISCUSSION


def update_subject(subject_id: str, name: str | None = None, description: str | None = None,
                   purpose: str | None = None) -> dict:
    purpose = _purpose(purpose) if purpose is not None else None
    with _lock:
        meta = get_subject(subject_id)
        if name is not None and name.strip():
            meta["name"] = name.strip()
        if description is not None:
            meta["description"] = description.strip()
        if purpose:
            meta["purpose"] = purpose
        elif purpose == "":
            meta.pop("purpose", None)
        _write(subject_dir(subject_id) / "subject.json", meta)
        return meta


def deleted_root() -> Path:
    return DATA_DIR / "deleted"


def delete_subject(subject_id: str) -> Path:
    """Take a subject out of the app: its folder (tracker, plan, materials read in, session history) is moved
    to the data folder's "deleted" folder, under its name and the time, and the app no longer lists it. Moved
    rather than erased, so that a subject deleted by mistake can be put back by moving the folder back; erasing
    it for good is deleting that folder. Returns where it went. If one of its files is open in another program,
    nothing is changed (InUse)."""
    with _lock:
        if not _SUBJECT_ID.fullmatch(subject_id or ""):
            raise KeyError(subject_id)
        d = subjects_root() / subject_id
        if not d.is_dir():  # (its description may be damaged, or gone: it can be deleted all the same)
            raise KeyError(subject_id)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest, n = deleted_root() / f"{subject_id}-{stamp}", 2
        while dest.exists():
            dest, n = deleted_root() / f"{subject_id}-{stamp}-{n}", n + 1
        move_folder(d, dest)
        return dest


def move_folder(folder: Path, dest: Path) -> None:
    """Move a subject's folder, whole or not at all (InUse if one of its files is open in another program; an OSError if
    there is something at `dest` already). A disk that can't move a folder (the hosted app's bucket) has it copied
    instead, and the original goes only once every file has arrived. Until then the copy has no subject.json, and from
    then on the original has none: a folder is a subject only if it has one, so half a subject is never taken for a
    whole one."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    for f in (folder, dest):  # another subject may take its place today
        _copied.pop(str(f), None)
    _whole.clear()
    try:
        return _patiently(lambda: os.rename(folder, dest), folder)
    except InUse:
        raise InUse(_open_elsewhere(folder) or folder) from None
    except OSError as e:
        log.info(f"Copying the folder {folder.name}, as this disk can't move it ({type(e).__name__}).")
    about = folder / "subject.json"
    dest.mkdir()  # not in the clearing up below: what is there already isn't ours to remove
    try:
        (dest / UNFINISHED).touch()
        shutil.copytree(folder, dest, dirs_exist_ok=True,
                        ignore=lambda where, _: [about.name] if Path(where) == folder else [])
        if about.exists():
            shutil.copy2(about, dest / about.name)
        (dest / UNFINISHED).unlink()
        (folder / UNFINISHED).touch()
        about.unlink(missing_ok=True)
    except BaseException:
        shutil.rmtree(dest, ignore_errors=True)
        (folder / UNFINISHED).unlink(missing_ok=True)
        raise
    shutil.rmtree(folder, ignore_errors=True)


# ---------------------------------------------------------------------------
# Materials: a record of what was read of each file (materials.py says what is in one), and the files themselves. How a
# file gets here is in intake.py and ingest.py; what became of removed ones, in bin.py.
# ---------------------------------------------------------------------------

materials_lock = threading.RLock()  # held while a material is added, changed, moved or given a name


def materials_dir(subject_id: str) -> Path:
    return subject_dir(subject_id) / "materials"


def uploads_dir(subject_id: str) -> Path:
    d = subject_dir(subject_id) / "uploads"
    d.mkdir(exist_ok=True)
    return d


def material_path(subject_id: str, material_id: str) -> Path:
    """Where a material's record is. The id may come from outside: KeyError if there is no such material."""
    if not re.fullmatch(r"[a-z0-9-]+", material_id or ""):
        raise KeyError(material_id)
    path = materials_dir(subject_id) / f"{material_id}.json"
    if not path.exists():
        raise KeyError(material_id)
    return path


# A material's record holds every page of the file (megabytes for a textbook, and on the hosted app every read of it is
# a download), so each record is read once for what the app needs to know without its pages, and again only when its
# file changes.
_summaries: dict[str, tuple[tuple[int, int], dict | None]] = {}  # record file -> (its size and time, summary)


def fetch(paths: list[Path]) -> dict[Path, tuple[tuple[int, int], bytes]]:
    """What several material records hold, all read at once, each with when it changed and its size. (On the hosted app's
    disk they are a network away: one after another, a book of forty chapters took seconds.) They are put in their places
    whole, so nothing is locked for it. One that can't be had is left out: whoever wants it reads it by itself."""
    def one(path: Path):
        with contextlib.suppress(OSError):
            st = path.stat()
            return (st.st_mtime_ns, st.st_size), path.read_bytes()

    if len(paths) < 3:
        return {}
    with ThreadPoolExecutor(8, "read") as pool:
        return {path: got for path, got in zip(paths, pool.map(one, paths)) if got}


def _summary(path: Path, fetched: tuple[tuple[int, int], bytes] | None = None) -> dict | None:
    """The summary of one material record (None for an empty or a damaged one). fetched: see fetch."""
    stamp, data = fetched or (_stamp(path), None)
    hit = _summaries.get(str(path))
    if hit is None or hit[0] != stamp:
        record = load_material_record(path, data)
        if record:
            tables = len(record.pop("tables", None) or ())
            del record["pages"]
            if tables:
                record["table_pages"] = tables
        hit = _summaries[str(path)] = (stamp, record)
    return dict(hit[1]) if hit[1] else None


def material_summaries(subject_id: str) -> list[dict]:
    """Every material of the subject without the text of its pages, in the same order as load_material_records:
    everything else its record holds, and how many of its pages have a table (table_pages)."""
    d = materials_dir(subject_id)
    if not d.exists():
        return []
    out, files = [], sorted(d.glob("*.json"))
    fetched = fetch([f for f in files if str(f) not in _summaries])
    for f in files:
        try:
            summary = _summary(f, fetched.pop(f, None))
        except FileNotFoundError:  # removed while this was looking
            continue
        if summary:
            out.append(summary)
    return out


def material_summary(subject_id: str, material_id: str) -> dict:
    """One material without the text of its pages. KeyError if there is no such material."""
    summary = _summary(material_path(subject_id, material_id))
    if summary is None:
        raise KeyError(material_id)
    return summary


def list_materials(subject_id: str) -> list[dict]:
    """The materials as the other tabs need them: id, name and page count, and what else is known of each."""
    return [{**{k: s[k] for k in ("id", "name", "page_count")},
             **{k: s[k] for k in ("title", "role", "digest", "before", "read_by", "table_pages") if s.get(k)}}
            for s in material_summaries(subject_id)]


def load_material_records(subject_id: str) -> list[dict]:
    """Every material with all its pages."""
    d = materials_dir(subject_id)
    if not d.exists():
        return []
    return [r for r in (load_material_record(f) for f in sorted(d.glob("*.json"))) if r]


def load_material_record(path: Path, data: bytes | None = None) -> dict | None:
    """One material with all its pages, as this version of the app knows it (see materials.upgrade); None if its file is
    gone, empty or damaged. (A damaged one is left as it is, and listed on the page as such: see library.list_materials.
    It mustn't keep the tutor from the others.) data: what the file holds, if it has been read already (see fetch)."""
    try:
        if record := _read(path, None, data):
            return upgrade(record, datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"))
    except FileNotFoundError:
        pass
    except DamagedFile as e:
        log.error(str(e))
    except (AttributeError, LookupError, TypeError, ValueError) as e:  # JSON, but not what a record holds
        log.error(f"{path.name} in {path.parent} isn't a material's record ({type(e).__name__}).")
    return None


def save_material_record(subject_id: str, record: dict) -> None:
    path = materials_dir(subject_id) / f"{record['id']}.json"
    _write(path, {k: v for k, v in record.items() if k != "unsaved"})
    _summaries.pop(str(path), None)


def _upload_name(subject_id: str, source) -> str | None:
    """The file's name, if `source` is a path into the subject's own uploads folder (where the app keeps the
    originals of files added in the browser); None for a file anywhere else.

    A record holds the path as it was on the machine that read the file in, so once the data has moved (to
    the hosted copy, say) the folder is recognised by its last two names rather than by the whole path.
    """
    parts = re.split(r"[\\/]+", str(source or ""))
    if len(parts) < 3 or parts[-2] != "uploads" or parts[-3] != subject_id or parts[-1] in ("", ".", ".."):
        return None
    return parts[-1]


def material_from(subject_id: str, name: str, source: str) -> str | None:
    """The id of the material already made from this same file (the same name, read from the same place), if
    there is one. Adding a file again then replaces what was read from it before. Two different files that
    merely share a name (notes.pdf in two folders) stay two materials."""
    upload = _upload_name(subject_id, source)
    for r in material_summaries(subject_id):
        was = r.get("source")
        if r.get("name") == name and (was == source or (upload is not None and _upload_name(subject_id, was) == upload)):
            return r["id"]
    return None


def _own_name(subject_id: str, record: dict) -> str | None:
    """The name of the app's own copy of the file a material was read from; None if it has no copy of it."""
    name = str(record.get("original") or "")
    return name if name and Path(name).name == name else _upload_name(subject_id, record.get("source"))


def own_original(subject_id: str, record: dict) -> Path | None:
    """The original of a material, if it is a file the app itself stored in the subject's uploads folder.
    Never a file somewhere else on disk: one added with the command line stays where the learner keeps it."""
    name = _own_name(subject_id, record)
    path = subject_dir(subject_id) / "uploads" / name if name else None
    return path if path is not None and path.is_file() else None


def original_file(subject_id: str, record: dict) -> Path | None:
    """The file a material was read from, if it can still be opened: the app's own copy, or, for a file added with the
    command line, the file where it was read. None if it has gone."""
    source = record.get("source")
    if _own_name(subject_id, record) or not source:
        return own_original(subject_id, record)
    # (A bare name is left of one that came with an imported subject: it isn't a file of this computer's.)
    return Path(source) if Path(source).is_absolute() and Path(source).is_file() else None


def original_pdf(subject_id: str, record: dict) -> Path | None:
    """The PDF a material was read from, if it was one and it can still be opened."""
    path = original_file(subject_id, record)
    return path if path is not None and path.suffix.lower() == ".pdf" else None


def digest(data: bytes) -> str:
    """A fingerprint of a file's content."""
    return hashlib.sha1(data).hexdigest()[:20]


def file_digest(path: Path) -> str:
    """The same of a file on disk, however big it is."""
    h = hashlib.sha1()
    with path.open("rb") as f:
        for piece in iter(lambda: f.read(1024 * 1024), b""):
            h.update(piece)
    return h.hexdigest()[:20]


def delete_material(subject_id: str, material_id: str) -> str:
    """Take a material away, with the app's copy of its file. Both go to the subject's bin, from where they can be put
    back for a month (see bin.py). Returns the id of what is there now; KeyError if there is no such material."""
    from . import bin  # here, as the bin is built on this module

    return bin.put(subject_id, material_id)


# Not to be taken for a material's id: words of the addresses its pages are asked for at, and names Windows keeps for itself.
_RESERVED_ID = re.compile(r"search|uploads|con|prn|aux|nul|(?:com|lpt)\d")


def new_material_id(subject_id: str, filename: str) -> str:
    base = _slug(Path(filename).stem)
    mid, n = base, 2
    while _RESERVED_ID.fullmatch(mid) or (materials_dir(subject_id) / f"{mid}.json").exists():
        mid, n = f"{base}-{n}", n + 1
    return mid


def new_original(subject_id: str, material_id: str, ending: str) -> str:
    """What to call the app's copy of a material's file: by the material's id, which no other one has. (Named after the
    files they were, "C# notes.pdf" and "C++ notes.pdf" became one.)"""
    name, n = f"{material_id}{ending.lower()}", 2
    while (uploads_dir(subject_id) / name).exists():
        name, n = f"{material_id}-{n}{ending.lower()}", n + 1
    return name


def free_title(subject_id: str, record: dict) -> str | None:
    """What to call a material so that the tutor can tell it from every other one: its title as it is, or with a number
    after it if another goes by the same name. None if its file's name will do."""
    taken = {short_name(s).lower() for s in material_summaries(subject_id) if s["id"] != record["id"]}
    wanted, n = short_name(record), 2
    if wanted.lower() not in taken:
        return record.get("title")
    while f"{wanted} ({n})".lower() in taken:
        n += 1
    return f"{wanted} ({n})"


# ---------------------------------------------------------------------------
# Progress
# ---------------------------------------------------------------------------


def _empty_progress() -> dict:
    return {
        "topics": [],
        "left_off": {"next_start": "", "weak_spots": [], "open_items": [], "updated": None},
        "log": [],
    }


def load_progress(subject_id: str) -> dict:
    prog = _read_object(subject_dir(subject_id) / "progress.json", None) or _empty_progress()
    for k, v in _empty_progress().items():
        prog.setdefault(k, v)
    return prog


def save_progress(subject_id: str, progress: dict) -> None:
    _write(subject_dir(subject_id) / "progress.json", progress)


@functools.lru_cache(maxsize=8192)
def _norm(text: str) -> str:
    """A name as names are compared: small letters and digits, of any alphabet, with one space for whatever is between
    them. (Marks count as letters: in Hindi, say, they are the vowels.) A name of nothing but signs stays as it is."""
    text = unicodedata.normalize("NFKC", text or "").casefold()
    kept = "".join(c if unicodedata.category(c)[0] in "LNM" else " " for c in text)
    return " ".join(kept.split()) or text.strip()


@functools.lru_cache(maxsize=8192)
def _plain(text: str) -> tuple[str, bool]:
    """(What is left of a name with only the letters a to z and digits in it, whether other letters were left out.)"""
    text = (text or "").lower()
    return " ".join(re.split(r"[^a-z0-9]+", text)).strip(), any(c.isalnum() and not c.isascii() for c in text)


def _index_of(names: list[str], name: str) -> int | None:
    """Which of these names is this one, whatever the case and punctuation. One in which an accented letter came to
    grief ("Caf? costs", from a list in another encoding) will do if there is no other."""
    wanted, (plain, lost) = _norm(name), _plain(name)
    for i, n in enumerate(names):
        if _norm(n) == wanted:
            return i
    for i, n in enumerate(names):
        if plain and _plain(n)[0] == plain and not (lost and _plain(n)[1]):
            return i
    return None


_LETTERS = r"[^\W\d_]*"
_CODE = re.compile(rf"\s*({_LETTERS}\d+(?:[-–. ]+{_LETTERS}\d+)*)")
_LOOSE_CODE = re.compile(rf"\s*{_LETTERS}[-–. ]*\d+(?:[-–. ]+{_LETTERS}\d+)*")


def _module_code(module: str) -> str:
    """'F2-M3 Adjusting Journal Entries' -> 'f2 m3'."""
    m = _CODE.match(module or "")
    return _norm(m[1]) if m else ""


def _loose_code(module: str) -> str:
    """The same for a number written apart from its letters or with a nought before it: 'Ch. 4 Thermo', 'Ch04' -> 'ch4'."""
    m = _LOOSE_CODE.match(module or "")
    parts = re.findall(rf"({_LETTERS})[-–. ]*0*(\d+)", m[0]) if m else []
    return " ".join(_norm(letters + number) for letters, number in parts)


def find_module(progress: dict, module: str) -> str | None:
    """Match a module by its full name, by its leading code ("F2-M3", "Ch. 4") or by a part of its name. The code or the
    part has to fit one module only."""
    names = list(dict.fromkeys(t["module"] for t in progress["topics"]))
    if (i := _index_of(names, module)) is not None:
        return names[i]
    target, code, loose, (plain, lost) = _norm(module), _module_code(module), _loose_code(module), _plain(module)
    rules = [lambda n: code and _module_code(n) == code,
             lambda n: target and target in _norm(n),
             lambda n: loose and _loose_code(n) == loose,
             lambda n: target and f" {target} " in f" {_norm(n)} ",  # "Ch. 1" is a part of "Ch. 10", but not a word of it
             lambda n: plain and plain in _plain(n)[0] and not (lost and _plain(n)[1])]
    for fits in rules:
        hits = [n for n in names if fits(n)]
        if len(hits) == 1:
            return hits[0]
    return None


def find_topic(progress: dict, module: str | None, topic: str) -> dict | None:
    """The topic with this name (ignoring case and punctuation). Never a merely similar one: updating
    "Inventory: LIFO" because someone recorded "Inventory" would quietly change the wrong topic."""
    there = [t for t in progress["topics"] if module is None or t["module"] == module]
    i = _index_of([t["topic"] for t in there], topic)
    return None if i is None else there[i]


def similar_topics(progress: dict, module: str | None, topic: str) -> list[dict]:
    """Topics that may be meant by this name: candidates to offer, not to act on. In its module, one whose name contains
    this one or is contained in it, or is made of nearly the same words; in another module, one of just this name."""
    target, words = _norm(topic), key_words(topic)

    def fits(t: dict) -> bool:
        name, elsewhere = _norm(t["topic"]), module not in (None, t["module"])
        if not target or not name:
            return False
        if name == target:
            return elsewhere
        its = key_words(t["topic"])
        return not elsewhere and (target in name or name in target
                                  or len(words & its) >= 0.75 * max(len(words), len(its), 1))
    return [t for t in progress["topics"] if fits(t)]


_SMALL_WORDS = frozenset("a an and are as at be been by did do does for if in is it its of on or so that the these this those "
                         "to was were with".split())


def key_words(text: str) -> set[str]:
    """The words that make a short text what it is, without their endings, and its numbers: for telling whether two of
    them say the same."""
    found = re.findall(r"\d+(?:[.,]\d+)*|[^\W\d_]{2,}", (text or "").casefold())
    stems = (re.sub(r"(?<=\w\w\w)(ing|ed|es|s|e)$", "", w) for w in found if w not in _SMALL_WORDS)
    return {re.sub(r"([^\W\d_])\1$", r"\1", w) for w in stems}  # ("forgetting" and "forgets")


SHOWN = {"Demonstrated", "Retention confirmed"}
HISTORY_KEPT = 10  # what is remembered of a topic's earlier states


def _give_status(topic: dict, status: str) -> None:
    """Give a topic a status as of today. What was recorded about it before is kept in its "history", the latest last."""
    if topic.get("note") or topic["status"] != "Not started":
        was = {k: topic[k] for k in ("updated", "status", "note", "words", "session", "by") if topic.get(k)}
        topic["history"] = [*topic.get("history", []), was][-HISTORY_KEPT:]
    today = study_date().isoformat()
    # When it was first shown, for telling later whether it has lasted. (Falling back below it starts that again.)
    if status == "Demonstrated":
        had = topic if topic["status"] == status else {}
        topic["demonstrated"] = had.get("demonstrated") or had.get("updated") or today
    elif status != "Retention confirmed":
        topic.pop("demonstrated", None)
    topic.update(status=status, updated=today)
    topic.pop("words", None)  # the words belong to the note that was there before
    topic.pop("by", None)


def set_topic(
    subject_id: str,
    module: str,
    topic: str,
    status: str,
    note: str = "",
    session_id: str | None = None,
    section: str = "",
    words: str = "",
) -> tuple[dict, dict | None, bool]:
    """Set one topic's status. words: the learner's own, that show it. Returns (topic, previous_copy_or_None, created)."""
    if status not in STATUSES:
        raise ValueError(f"Status must be one of: {', '.join(STATUSES)}")
    if not topic.strip():
        raise ValueError("A topic needs a name.")
    with _lock:
        prog = load_progress(subject_id)
        mod = find_module(prog, module) or module.strip()
        t = find_topic(prog, mod, topic)
        previous = dict(t) if t else None
        created = t is None
        if created:
            sec = section.strip() or next(
                (x["section"] for x in prog["topics"] if x["module"] == mod and x.get("section")), ""
            )
            t = {"section": sec, "module": mod, "topic": topic.strip(), "status": "Not started", "note": ""}
            # Keep a new topic next to the rest of its module.
            idx = max((i for i, x in enumerate(prog["topics"]) if x["module"] == mod), default=None)
            if idx is None:
                prog["topics"].append(t)
            else:
                prog["topics"].insert(idx + 1, t)
        _give_status(t, status)
        if note:
            t["note"] = note.strip()
            t.pop("corrected", None)
        if words:
            t["words"] = words[:300]
        # Shown once and shown again: the session it was first shown in stays, because it is from that one on that a later
        # session can confirm it has lasted.
        if session_id and not (previous and {status, previous["status"]} <= SHOWN and previous.get("session")):
            t["session"] = session_id
        save_progress(subject_id, prog)
        return {k: v for k, v in t.items() if k != "history"}, previous, created


def correct_note(subject_id: str, module: str, topic: str, note: str) -> tuple[dict, dict]:
    """Put what was noted of a topic right, in the learner's own words ("" takes the note away): there and in the topic's
    history, where the same note may stand. Its status and its dates stay. Returns (topic, as it was)."""
    with _lock:
        prog = load_progress(subject_id)
        t = find_topic(prog, module, topic)
        if t is None:
            raise KeyError(topic)
        was = json.loads(json.dumps(t))
        for noted in (t, *t.get("history", [])):
            if noted.get("note") == was.get("note"):
                noted["note"] = note.strip()
        t["corrected"] = study_date().isoformat()
        save_progress(subject_id, prog)
        return {k: v for k, v in t.items() if k != "history"}, was


def save_left_off(subject_id: str, next_start: str, weak_spots: list[str] | None = None, open_items: list[str] | None = None,
                  session_id: str = "", read_up_to: str = "", as_of: float | None = None, takeaway: str = "") -> bool:
    """Where the next session starts, as things stood at `as_of` (when the learner last did something in the session
    that says so). A session closed late, hours after it was left, doesn't replace what a later one has saved.
    weak_spots, open_items: None leaves the ones there; an empty list clears them. read_up_to is kept with the day it was
    said, which can be long before the last session. takeaway, what they said they would keep from the session, is of this
    session only: it stays when the same one is saved again without it.
    Returns whether this one's was kept."""
    with _lock:
        prog = load_progress(subject_id)
        was = prog["left_off"]
        # (One saved by an earlier version doesn't say when: then it is newer if a session that began later is in the log.)
        newer = (float(was["as_of"]) > (as_of or 0) if was.get("as_of") else bool(was.get("next_start")) and any(
            session_date(e.get("session")) and str(e["session"]) > session_id for e in prog["log"]))
        if as_of is not None and was.get("session") != session_id and newer:
            return False
        prog["left_off"] = {
            "next_start": next_start.strip(),
            "weak_spots": list(was.get("weak_spots") or []) if weak_spots is None else [x.strip() for x in weak_spots if x.strip()],
            "open_items": list(was.get("open_items") or []) if open_items is None else [x.strip() for x in open_items if x.strip()],
            "updated": session_date(session_id) or study_date().isoformat(),
        }
        if session_id:
            prog["left_off"].update(session=session_id, as_of=time.time() if as_of is None else as_of)
        if read_up_to.strip():
            prog["left_off"].update(read_up_to=read_up_to.strip(), read_on=prog["left_off"]["updated"])
        elif was.get("read_up_to"):
            prog["left_off"].update(read_up_to=was["read_up_to"], read_on=was.get("read_on") or was.get("updated"))
        takeaway = takeaway.strip() or (was.get("takeaway") if session_id and was.get("session") == session_id else "")
        if takeaway:
            prog["left_off"]["takeaway"] = takeaway
        save_progress(subject_id, prog)
        return True


def session_start(session_id: str | None) -> datetime | None:
    """When a session began, from its id ("20261218-054007-2961"); None for an id that doesn't say."""
    try:
        return datetime.strptime((session_id or "")[:15], "%Y%m%d-%H%M%S")
    except ValueError:
        return None


def session_date(session_id: str | None) -> str:
    """The study day a session began on; empty for an id that doesn't say."""
    start = session_start(session_id)
    return study_date(start).isoformat() if start else ""


def add_log(subject_id: str, session_id: str, modules: list[str], summary: str, minutes: int | None = None,
            files: list[dict] | None = None) -> None:
    """Enter a session in the log, newest first. It is dated by when it took place, not by when this was saved.
    files: what was sent in it (see attachments.sent), which is known once it has ended."""
    with _lock:
        prog = load_progress(subject_id)
        prog["log"] = [e for e in prog["log"] if e.get("session") != session_id]
        entry = {"date": session_date(session_id) or study_date().isoformat(), "session": session_id,
                 "modules": modules, "summary": summary.strip(), "minutes": minutes,
                 **({} if files is None else {"files": files})}
        later = sum(1 for e in prog["log"] if session_date(e.get("session")) and str(e["session"]) > session_id)
        prog["log"].insert(later if entry["date"] and session_date(session_id) else 0, entry)
        save_progress(subject_id, prog)


def amend_log(subject_id: str, known: dict[str, dict]) -> None:
    """Put what is known of sessions by now, {session id: {minutes, files}}, on their entries in the log, where they have
    one. (The entry is written when the summary is saved, which is often before the session's last minutes.)"""
    with _lock:
        prog, changed = load_progress(subject_id), False
        for e in prog["log"]:
            new = {} if e.get("erased") else known.get(e.get("session"), {})
            if any(k not in e or e[k] != v for k, v in new.items()):
                e.update(new)
                changed = True
        if changed:
            save_progress(subject_id, prog)


def import_topics(subject_id: str, rows: list[dict]) -> int:
    """Add the topics of a list the learner brings in (dicts with section, module, topic and optional status/note). Those
    that are there already stay as they are: see other_statuses. Returns count added."""
    with _lock:
        prog = load_progress(subject_id)
        if prog["topics"]:
            keep_copies(subject_id)
        added, modules = 0, list(dict.fromkeys(t["module"] for t in prog["topics"]))
        for r in rows:
            topic = (r.get("topic") or "").strip()
            module = (r.get("module") or "").strip()
            if not topic or not module:
                continue
            known = _index_of(modules, module)  # "UNIT 1:" is the "Unit 1" that is there already
            if known is None:
                modules.append(module)
            else:
                module = modules[known]
            if find_topic(prog, module, topic):
                continue
            status = r.get("status") if r.get("status") in STATUSES else "Not started"
            # (The day is needed to know when to come back to it. The list doesn't say when they learned it.)
            when = {} if status == "Not started" else {"updated": study_date().isoformat(), "by": "list"}
            prog["topics"].append(
                {
                    "section": (r.get("section") or "").strip(),
                    "module": module,
                    "topic": topic,
                    "status": status,
                    "note": (r.get("note") or "").strip(),
                    **when,
                }
            )
            added += 1
        save_progress(subject_id, prog)
        return added


def other_statuses(progress: dict, rows: list[dict]) -> list[dict]:
    """The topics of the tracker that have another status in a list (rows as import_topics takes them): {module, topic, here,
    listed}. A row without a status, or with one the app doesn't know, says nothing about its topic."""
    modules, found = list(dict.fromkeys(t["module"] for t in progress["topics"])), {}
    for r in rows:
        at = _index_of(modules, r["module"]) if r.get("status") in STATUSES else None
        t = None if at is None else find_topic(progress, modules[at], r["topic"])
        if t:  # (of a topic that is in the list twice, the first row counts, as it does for a new one)
            found.setdefault((t["module"], t["topic"]), {"module": t["module"], "topic": t["topic"], "here": t["status"],
                                                         "listed": r["status"]})
    return [c for c in found.values() if c["here"] != c["listed"]]


def take_over(subject_id: str, changes: list[dict]) -> list[tuple[dict, dict]]:
    """Give topics the status they have in the learner's list (changes: what other_statuses gave), but for those that have
    got another one since. Their notes stay. Returns each of them as it is now, and as it was."""
    with _lock:
        prog, taken = load_progress(subject_id), []
        for c in changes:
            t = find_topic(prog, c["module"], c["topic"])
            if t and t["status"] == c["here"] and c["listed"] in STATUSES:
                was = dict(t)
                _give_status(t, c["listed"])
                t["by"] = "list"
                taken.append((t, was))
        if taken:
            save_progress(subject_id, prog)
        return taken


# ---------------------------------------------------------------------------
# Writing ideas (a book club's notebook)
# ---------------------------------------------------------------------------


def _ideas_path(subject_id: str) -> Path:
    return subject_dir(subject_id) / "ideas.json"


IDEA_SHOWN = 600  # how much of an idea's text the tutor's instructions show


def load_ideas(subject_id: str) -> list[dict]:
    """The subject's writing ideas, oldest first."""
    ideas = (_read_object(_ideas_path(subject_id), None) or {}).get("ideas", [])
    for i in ideas:
        if "quotes" not in i:  # kept before an idea had more than one
            i["quotes"] = [{"text": i["spark"], "when": i.get("updated", "")}] if i.get("spark") else []
    return ideas


def _add_quotes(idea: dict, quotes: list[str], session_id: str | None, when: str = "") -> int:
    """Add the reader's words to an idea: those it doesn't have yet. Nothing here is ever replaced."""
    have, added = {_norm(q["text"]) for q in idea["quotes"]}, 0
    for text in quotes:
        text = text.strip().strip('"\u201c\u201d').strip()
        if text and _norm(text) not in have:
            have.add(_norm(text))
            idea["quotes"].append({"text": text, "when": when or _now(), **({"session": session_id} if session_id else {})})
            added += 1
    return added


def save_idea(subject_id: str, title: str = "", idea: str = "", form: str = "", sources: list[str] | None = None,
              quotes: list[str] | None = None, draft: str = "", session_id: str | None = None,
              idea_id: str | None = None) -> tuple[dict, bool]:
    """Add a writing idea, or, given idea_id, add to one already in the notebook: quotes, sources and draft lines are
    added to what it has; a title, text or form given replaces the old one (the text it had is kept under "earlier").
    Returns (idea, created)."""
    title, idea, draft = title.strip(), idea.strip(), draft.strip()
    if not idea_id and (not title or not idea):
        raise ValueError("A new idea needs a title and a few sentences saying what it is. (To add to one that is there, "
                         "pass its id.)")
    sources = [x.strip() for x in (sources or []) if x and x.strip()]
    with _lock:
        ideas = load_ideas(subject_id)
        if idea_id:
            rec = next((i for i in ideas if i["id"] == idea_id.strip()), None)
            if rec is None:
                known = ", ".join(f"{i['id']} ({i['title']})" for i in ideas) or "none yet"
                raise ValueError(f"No idea {idea_id!r} in the notebook. The ideas there: {known}. Leave id out to "
                                 "add this as a new one.")
            if idea and idea != rec["idea"]:
                rec["earlier"] = [*rec.get("earlier", []), {"idea": rec["idea"], "when": rec["updated"]}][-10:]
                rec["idea"] = idea
            rec.update({"title": title or rec["title"], "form": form.strip() or rec.get("form", ""), "updated": _now()})
            rec["sources"] = list(dict.fromkeys([*rec.get("sources", []), *sources]))
            if session_id and session_id not in rec.setdefault("sessions", []):
                rec["sessions"].append(session_id)
            created = False
        else:
            n = 1 + max((int(i["id"].split("-")[-1]) for i in ideas if re.fullmatch(r"idea-\d+", i["id"])), default=0)
            rec = {"id": f"idea-{n}", "title": title, "idea": idea, "form": form.strip(), "sources": sources, "quotes": [],
                   "created": _now(), "updated": _now(), "sessions": [session_id] if session_id else []}
            ideas.append(rec)
            created = True
        _add_quotes(rec, quotes or [], session_id)
        if draft:
            rec["draft"] = f"{rec['draft'].rstrip()}\n{draft}" if rec.get("draft", "").strip() else draft
        _write(_ideas_path(subject_id), {"ideas": ideas})
        return dict(rec), created


def edit_idea(subject_id: str, idea_id: str, title: str | None = None, draft: str | None = None) -> dict:
    """The reader's own changes to an idea, made in the app."""
    with _lock:
        ideas = load_ideas(subject_id)
        rec = next((i for i in ideas if i["id"] == idea_id), None)
        if rec is None:
            raise KeyError(idea_id)
        if title is not None and title.strip():
            rec["title"] = title.strip()
        if draft is not None:
            rec["draft"] = draft
        rec["updated"] = _now()
        _write(_ideas_path(subject_id), {"ideas": ideas})
        return dict(rec)


def lost_quotes(subject_id: str) -> dict[str, list[tuple[str, str, str]]]:
    """The reader's words that were saved with an idea and later overwritten, out of the session transcripts:
    idea id -> [(the words, the session, when)]. (An idea used to keep only the last quote saved with it.)"""
    ideas = {i["id"]: i for i in load_ideas(subject_id)}
    out: dict[str, list[tuple[str, str, str]]] = {}
    folder = subject_dir(subject_id) / "sessions"
    for path in sorted(folder.glob("*.jsonl")) if folder.is_dir() else ():
        for rec in read_lines(path):
            idea = rec.get("idea")
            spark = str(idea.get("spark") or "").strip() if isinstance(idea, dict) else ""
            if not spark or idea.get("id") not in ideas:
                continue
            have = {_norm(q["text"]) for q in ideas[idea["id"]]["quotes"]} | {_norm(x[0]) for x in out.get(idea["id"], [])}
            if _norm(spark) not in have:
                out.setdefault(idea["id"], []).append((spark, path.stem, str(rec.get("t") or "")))
    return out


def restore_quotes(subject_id: str) -> int:
    """Put those words back into a notebook that an earlier version kept, in the order they were said (the notebook as it
    was is kept with the day's copies). Returns how many. Done once: in a notebook this version has written in, every idea
    has a list of quotes, and what is in it is what the reader wants there."""
    with _lock:
        if all("quotes" in i for i in (_read_object(_ideas_path(subject_id), None) or {}).get("ideas", [])):
            return 0
        ideas, lost = load_ideas(subject_id), lost_quotes(subject_id)
        n = 0
        for i in ideas:
            for text, session, when in lost.get(i["id"], []):
                n += _add_quotes(i, [text], session, when)
            i["quotes"].sort(key=lambda q: q.get("when") or "")
        keep_copies(subject_id)
        _write(_ideas_path(subject_id), {"ideas": ideas})
        return n


def restore_all_quotes() -> int:
    """restore_quotes in every subject. For the start of the app."""
    n = 0
    for subject in list_subjects():
        try:
            n += restore_quotes(subject["id"])
        except (DamagedFile, OSError) as e:
            log.warning(f"The notebook of {subject['id']} was left as it is ({type(e).__name__})")
    return n


def delete_idea(subject_id: str, idea_id: str) -> None:
    with _lock:
        ideas = load_ideas(subject_id)
        kept = [i for i in ideas if i["id"] != idea_id]
        if len(kept) == len(ideas):
            raise KeyError(idea_id)
        _write(_ideas_path(subject_id), {"ideas": kept})


def ideas_markdown(subject_id: str) -> str:
    """The notebook as a Markdown file, newest idea first, to take into a writing app."""
    subject = get_subject(subject_id)
    lines = [f"# Writing ideas: {subject.get('name', subject_id)}", ""]
    ideas = list(reversed(load_ideas(subject_id)))
    if not ideas:
        lines.append("No ideas yet.")
    for i in ideas:
        lines += [f"## {i['title']}", ""]
        meta = [x for x in (i.get("form"), ", ".join(i.get("sources") or []), (i.get("updated") or "")[:10]) if x]
        if meta:
            lines += [f"*{' · '.join(meta)}*", ""]
        lines += [i["idea"], ""]
        for q in i["quotes"]:
            lines += [f"> {q['text']}", ""]
        if (i.get("draft") or "").strip():
            lines += ["### Draft", "", i["draft"].strip(), ""]
    return "\n".join(lines).rstrip() + "\n"


# ---------------------------------------------------------------------------
# Session transcripts
# ---------------------------------------------------------------------------


def session_log_path(subject_id: str, session_id: str) -> Path:
    d = subject_dir(subject_id) / "sessions"
    d.mkdir(exist_ok=True)
    return d / f"{session_id}.jsonl"


def save_session_state(subject_id: str, session_id: str, state: dict) -> None:
    with _lock:
        _write(session_log_path(subject_id, session_id).with_suffix(".state.json"), state)


def _find_session(session_id: str, ending: str) -> Path | None:
    """One of a session's files, whichever subject it is in."""
    root = subjects_root()
    if re.fullmatch(r"[A-Za-z0-9-]+", session_id or "") and root.is_dir():
        for d in root.iterdir():
            path = d / "sessions" / f"{session_id}{ending}"
            if path.is_file():
                return path
    return None


def find_session_state(session_id: str) -> dict | None:
    """What a session needs to be carried on. None if there is none, or it can't be read: what was said in the session
    is in its transcript then (find_transcript)."""
    path = _find_session(session_id, ".state.json")
    try:
        state = _read_object(path, None) if path else None
        # It goes by where it lies, as a subject goes by its folder: what the file says of that decides where it is saved.
        return state and {**state, "id": session_id, "subject_id": path.parent.parent.name}
    except DamagedFile as e:
        log.error(f"Can't pick session {session_id} back up: {e}")
        return None


def find_transcript(session_id: str) -> tuple[str, list[dict]]:
    """A session's transcript, whichever subject it is in: (the subject's id, its entries). ("", []) if there is none."""
    path = _find_session(session_id, ".jsonl")
    return (path.parent.parent.name, read_lines(path)) if path else ("", [])


def session_subject(session_id: str) -> str:
    """The id of the subject a session is in; "" if nothing is kept of it."""
    path = _find_session(session_id, ".jsonl") or _find_session(session_id, ".state.json")
    return path.parent.parent.name if path else ""


def erase_session(subject_id: str, session_id: str) -> None:
    """Erase what was said in a session, for good: its transcript, what it would be carried on from, and the files attached
    to it. What came of it stays. Its entry in the log says that there is nothing to look back at any more."""
    with _lock:
        folder = session_log_path(subject_id, session_id).parent
        files = folder / f"{session_id}-files"
        if files.is_dir():
            _patiently(lambda: shutil.rmtree(files), files)
        for path in (folder / f"{session_id}.state.json", folder / f"{session_id}.jsonl"):
            if path.exists():
                _patiently(path.unlink, path)
        prog = load_progress(subject_id)
        for e in prog["log"]:
            if e.get("session") == session_id:
                e["erased"] = study_date().isoformat()
                e.pop("files", None)
        save_progress(subject_id, prog)


def read_lines(path: Path) -> list[dict]:
    """The entries of a file of one JSON object a line (see append_lines), as far as they can be read: a line may have
    been cut short by a crash. No entries if there is no such file."""
    out = []
    try:
        with _lock:
            data = _patiently(path.read_bytes, path)
    except FileNotFoundError:
        return out
    for line in data.decode("utf-8-sig", errors="replace").split("\n"):
        with contextlib.suppress(ValueError):
            entry = json.loads(line)
            if isinstance(entry, dict):
                out.append(entry)
    return out


def idle_session_ids(min_idle_s: float, max_idle_s: float) -> list[str]:
    """Sessions whose saved state was last written between the two ages ago, longest idle first.
    (Whether one has already ended is in the file itself; this only looks at the folder listing.)"""
    root = subjects_root()
    if not root.exists():
        return []
    now, found = datetime.now().timestamp(), []
    for d in root.iterdir():
        folder = d / "sessions"
        if not folder.is_dir():
            continue
        for path in folder.glob("*.state.json"):
            try:
                age = now - path.stat().st_mtime
            except OSError:
                continue
            if min_idle_s <= age <= max_idle_s:
                found.append((age, path.name[: -len(".state.json")]))
    return [sid for _, sid in sorted(found, reverse=True)]


def append_transcript(subject_id: str, session_id: str, *entries: dict, without: list[dict] = ()) -> None:
    """Add entries to a session's transcript, in one write. (On the hosted app's mounted bucket every append
    rewrites the whole file, so the entries that belong together go in together.)
    without: entries that go out of it in the same write (talk that wasn't meant for the tutor)."""
    if not entries and not without:
        return
    t, path = _now(), session_log_path(subject_id, session_id)
    append_lines(path, [{"t": t, **e} for e in entries], without)


def _line(entry: dict) -> bytes:
    return json.dumps(entry, ensure_ascii=False, default=str).encode("utf-8", "replace")


def append_lines(path: Path, entries: list[dict], without: list[dict] = ()) -> None:
    """Add entries to a file of one JSON object a line. without: entries that go out of it. The file is then replaced whole."""
    data = b"".join(_line(e) + b"\n" for e in entries)

    def add() -> None:
        whole = str(path) in _whole
        _whole.discard(str(path))  # until this has gone well, too
        with path.open("a+b") as f:
            if not whole and f.tell():
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":  # the last entry was cut short: it mustn't take the next one with it
                    f.write(b"\n")
            f.write(data)
        _whole.add(str(path))

    with _lock:
        if without:
            write_bytes(path, _all_but(path, without) + data)
            _whole.add(str(path))
        else:
            _patiently(add, path)


def _all_but(path: Path, entries: list[dict]) -> bytes:
    """What such a file holds besides these entries, to the byte. A line that a crash cut short goes too if it is the beginning
    of one of them (which was then written again): it says the same."""
    try:
        lines = _patiently(path.read_bytes, path).split(b"\n")
    except FileNotFoundError:
        return b""
    gone = [_line(e) for e in entries]
    left = list(gone)
    for i in range(len(lines) - 1, -1, -1):
        line = lines[i]
        if line in left:  # (once each: another that reads the same stays)
            left.remove(line)
            del lines[i]
        elif line and any(g.startswith(line) and g != line for g in gone):
            del lines[i]
    data = b"\n".join(lines)
    return data if not data or data.endswith(b"\n") else data + b"\n"


_whole: set[str] = set()  # files known to end in a whole line, as this program wrote it


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
