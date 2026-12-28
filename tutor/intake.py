"""Files on their way to becoming study materials: received, read, and asked about where the learner has to decide.

Each is a job, kept in a small file beside the upload (uploads/.jobs/<id>.json), so that nothing is forgotten when the
server stops; on the hosted app it does so a quarter of an hour after the last request. A job's `state`:

uploading     its file is still arriving
asking        there is another file of that name: replace it, or keep both?
waiting       next in line to be read
reading       being read: `done` of `pages` pages so far
scan          it is a material now, but only pictures of pages: is Claude to read them, for about `estimate`?
reading_scan  Claude is reading pages of a material: `done` of the `pages` it was asked for
paused        that stopped part-way: the learner stopped it, the server ended (`code` "restart"), or `error` says what
              went wrong
failed        the file couldn't be read: `error` says why in words, `code` which of the reasons it was

Money is spent in reading_scan alone, and only a press on the page leads there: a restart leaves such a job paused.
What has been read by then is in the material's record, page by page, and is never paid for again.

One file is read at a time, on a thread of its own that hands anything slow to a process of its own (see extract.py).
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import itertools
import queue
import re
import threading
import time
import unicodedata
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import BinaryIO, Callable, Iterable

from . import bin, extract, ingest, kinds, reader, store
from .kinds import Unreadable
from .log import log
from .materials import READER, short_name
from .pdf import LOOKED_AT
from .shared import claude_problem, spawn, tell_tutor
from .text import plain

MAX_BYTES = 300 * 2**20
PIECE_BYTES = 16 * 2**20     # of a file that is sent in pieces: the hosted app takes 32 MB in one request
SMALL = 256 * 1024           # a text file up to this size is read here: sooner than a process would have started
IDLE_S = 30                  # with nothing to read for this long, the reading process ends
UPLOAD_KEPT_S, KEPT_S = 86400, 30 * 86400
STOPPING_S = 6               # how long a server that is stopping waits for the pages Claude is on (hosted, it has 10 in all)
TRIES = 3                    # a file whose reading ended with the server this many times is not begun again by itself
_INCOMING = ".incoming-"     # how the names of files begin that aren't materials yet

jobs: dict[str, dict] = {}         # every job of the subjects looked at so far, by id
changes: dict[str, int] = {}       # how often a subject's materials have changed since the server started
_awake: set[str] = set()           # the subjects whose job files have been read
_tidied: set[str] = set()          # and those that have been looked over since
_lock = threading.RLock()          # held while a job changes, until that is on disk
_readings: set[asyncio.Task] = set()  # what Claude is reading
_line: queue.PriorityQueue[tuple[int, int, Callable, tuple]] = queue.PriorityQueue()
_turns = itertools.count()
_reader = extract.Reader()
_worker: threading.Thread | None = None


class NotNow(ValueError):
    """Something that can't be done with a file as things are; the message says why, in words for the learner."""


# ---------------------------------------------------------------------------
# Jobs
# ---------------------------------------------------------------------------

# Never written down: a password, what is only passing, and what the file's place says already.
_NOT_ON_DISK = ("password", "stop", "dismissed", "subject_id")
_AT_WORK = ("waiting", "reading", "reading_scan")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _age(job: dict) -> float:
    return time.time() - datetime.fromisoformat(job["updated"]).timestamp()


def _new(subject_id: str, name: str) -> dict:
    return {"v": 1, "id": uuid.uuid4().hex[:8], "subject_id": subject_id, "name": name, "added": _now()}


def _job_file(job: dict) -> Path:
    return store.uploads_dir(job["subject_id"]) / ".jobs" / f"{job['id']}.json"


def _set(job: dict, state: str, **more) -> dict:
    """Change a job, in memory and on disk. None takes a field away."""
    with _lock:
        job.update(state=state, updated=_now(), **more)
        for key in [k for k, v in job.items() if v is None]:
            del job[key]
        store._write(_job_file(job), {k: v for k, v in job.items() if k not in _NOT_ON_DISK})
        jobs[job["id"]] = job
        return job


def _upload(job: dict) -> Path:
    return store.uploads_dir(job["subject_id"]) / job["file"]


def _drop(job: dict) -> None:
    """Forget a job, and delete the file that came with it if that hasn't become a material."""
    with _lock:
        jobs.pop(job["id"], None)
        with contextlib.suppress(KeyError, OSError):  # KeyError: the subject has gone, and all of this with it
            for path in store.uploads_dir(job["subject_id"]).glob(f"{_INCOMING}*") if "file" in job else ():
                if path.name.startswith(job["file"]):  # with its pieces, and the unlocked copy
                    store._patiently(path.unlink, path)  # (one that was being read is let go of a moment later)
            _job_file(job).unlink(missing_ok=True)


_NOT_SHOWN = ("v", "file", "digest", "sha256", "tries", "password", "stop", "dismissed")


def shown(job: dict) -> dict:
    """A job as the page sees it. stopping: it ends as soon as the page it is on is done."""
    job = dict(job)
    return {**{k: v for k, v in job.items() if k not in _NOT_SHOWN}, **({"stopping": True} if job.get("stop") else {})}


def open_jobs(subject_id: str) -> list[dict]:
    """The files of a subject that are on their way, or that the learner has to decide something about."""
    wake(subject_id)
    if subject_id not in _tidied:
        _tidied.add(subject_id)
        _queue(_tidy, subject_id, urgent=False)
    here = [j for j in list(jobs.values()) if j["subject_id"] == subject_id]
    for job in [j for j in here if _given_up(j)]:
        _drop(job)
        here.remove(job)
    return sorted(map(shown, here), key=lambda j: j.get("added", ""))


def busy(subject_id: str) -> bool:
    """Whether a file of the subject is being read or waits for it, so that its folder can't be moved."""
    return any(j["subject_id"] == subject_id and j.get("state") in _AT_WORK for j in list(jobs.values()))


def coming(subject_id: str) -> list[dict]:
    """The files that will be materials in a moment: read just now, or next in line."""
    return [j for j in list(jobs.values()) if j["subject_id"] == subject_id and "file" in j and j["state"] in ("waiting", "reading")]


def forget(subject_id: str) -> None:
    """The subject was deleted, its jobs with it: a new one may take its name."""
    for job_id in [k for k, j in list(jobs.items()) if j["subject_id"] == subject_id]:
        jobs.pop(job_id, None)
    _awake.discard(subject_id)
    _tidied.discard(subject_id)
    bin.forget(subject_id)


def announce(subject_id: str, *notes: str) -> bool:
    """Something about a subject's materials has changed: the pages that show them get to know, and with notes the tutor
    of an open session does. Says whether there is one."""
    changes[subject_id] = changes.get(subject_id, 0) + 1
    return any([tell_tutor(subject_id, note) for note in notes])


# ---------------------------------------------------------------------------
# After a restart
# ---------------------------------------------------------------------------


def wake_all() -> None:
    """Carry on where the server stopped, in every subject."""
    for subject in store.list_subjects():
        try:
            wake(subject["id"])
        except Exception as e:  # noqa: BLE001 - one subject's trouble mustn't keep the others waiting
            log.exception(f"The files on their way in {subject['id']} couldn't be looked at ({type(e).__name__}).")


def wake(subject_id: str) -> None:
    """Take up what was on its way in a subject when the server last stopped. Done once, the first time it is asked
    about."""
    if subject_id in _awake:
        return
    with _lock:
        if subject_id in _awake:
            return
        uploads = store.subject_dir(subject_id) / "uploads"
        there = {p.name for p in uploads.iterdir()} if uploads.exists() else set()
        for path in sorted((uploads / ".jobs").glob("*.json")) if ".jobs" in there else ():
            try:
                _take_up({**store._read(path, None), "id": path.stem, "subject_id": subject_id}, there)
            except (store.DamagedFile, KeyError, TypeError, ValueError):  # damaged: its file, if any, is taken up below
                jobs.pop(path.stem, None)
                path.unlink(missing_ok=True)
        # Files no job knows of: the version of the app before this one kept them in its memory alone.
        known = tuple(j["file"] for j in jobs.values() if j["subject_id"] == subject_id and "file" in j)
        for path in sorted(uploads.glob(f"{_INCOMING}*")):
            if not (known and path.name.startswith(known)):
                name = re.sub(r"^[0-9a-f]{8}-", "", path.name.removeprefix(_INCOMING))
                _queue(_adopt, subject_id, _set(_new(subject_id, name), "waiting", file=path.name)["id"])
        _awake.add(subject_id)


def _given_up(job: dict) -> bool:
    """Whether a job has waited for the learner for so long that they won't come back to it."""
    kept = {"uploading": UPLOAD_KEPT_S, "asking": KEPT_S, "scan": KEPT_S, "paused": KEPT_S}.get(job.get("state", ""))
    return kept is not None and _age(job) > kept


def _take_up(job: dict, there: set[str]) -> None:
    """One job the last run of the server left behind. there: the names of what is in the uploads folder."""
    state, subject_id = job["state"], job["subject_id"]
    jobs[job["id"]] = job
    try:
        if "material" in job:
            store.material_path(subject_id, job["material"])
        gone = "file" in job and "pieces" not in job and job["file"] not in there
    except KeyError:
        gone = True
    # (A reading by Claude with nothing left to read: only its last word was missing.)
    if gone or _given_up(job) or (state == "reading_scan" and not _unread(job)):
        _drop(job)
    elif state == "uploading" and "pieces" not in job:
        if job.get("bytes") == _upload(job).stat().st_size:  # it came in pieces, and had just been put together
            _queue(_adopt, subject_id, job["id"])
        else:  # the browser's request ended with the server
            _drop(job)
    elif state == "reading" and job.get("tries", 0) >= TRIES:
        _set(job, "failed", code="error", tries=None,
             error="The app stopped each time it was reading this file. Split it into parts, and add those.")
    elif state in ("waiting", "reading"):
        _line_up(job)
    elif state == "reading_scan":
        _pause({**job, "code": "restart"}, "")


def _adopt(subject_id: str, job_id: str) -> None:
    """Take up a file that was received, but that nothing is known of except its name."""
    if job := jobs.get(job_id):
        with contextlib.suppress(Unreadable):  # it is empty, and has been dropped
            _arrived(job, store.file_digest(_upload(job)), _upload(job).stat().st_size)


def _tidy(subject_id: str) -> None:
    """What is done for each subject once, when there is nothing else to do."""
    bin.clear_old(subject_id)
    ingest.clear_old_partials(subject_id)
    library = store.material_summaries(subject_id)
    names = Counter(short_name(s).lower() for s in library)
    for s in library:
        if s.get("unsaved") or not s["digest"] and store.original_file(subject_id, s):
            ingest.renew(subject_id, s["id"])
        if names[short_name(s).lower()] > 1:  # from before each had a name of its own; the last of them keeps it
            ingest.describe(subject_id, s["id"], {"title": store.free_title(subject_id, s)})
        if s["reader"] < READER and s["kind"] == "pdf" and store.original_pdf(subject_id, s):
            _queue(_look_over, subject_id, s["id"], urgent=False)


def _look_over(subject_id: str, material_id: str) -> None:
    """Look in a PDF that an earlier version of the app read for what that one didn't: its bookmarks, the numbers printed
    on its pages, and which of them are pictures."""
    record = store.load_material_record(store.material_path(subject_id, material_id)) or {}
    path = store.original_pdf(subject_id, record)
    if path is None or record["reader"] >= READER:
        return
    read = (record.get("read_by") or {}).get("pages", ())
    thin = [n for n, text in enumerate(record["pages"], start=1)
            if n not in read and sum(map(str.isalnum, text)) < LOOKED_AT]
    try:
        seen = _reader.look(path, thin)
    except Unreadable as e:
        if e.code == "gone":
            return
        seen = {"pictures": []}  # it can't be opened now, and won't be the next time
    ingest.look_over(subject_id, material_id, seen)
    announce(subject_id)


# ---------------------------------------------------------------------------
# Receiving files
# ---------------------------------------------------------------------------


def _tidy_name(name: str) -> str:
    """A file's name without folders, line breaks and the like, and no longer than a folder can hold."""
    name = " ".join(plain(unicodedata.normalize("NFC", name)).replace("\\", "/").rsplit("/", 1)[-1].split())
    ending = kinds.ending(name)  # raises Unreadable for a kind the app can't read, before anything is written
    return name[:-len(ending)][:150].rstrip() + name[-len(ending):]


def _file_name(job_id: str, name: str) -> str:
    """Where a file is kept until it has become a material. (Its name has characters that a disk may not take.)"""
    ending = Path(name).suffix
    return f"{_INCOMING}{job_id}-{re.sub(r'[^A-Za-z0-9_-]+', '_', name[:-len(ending)])[:60]}{ending.lower()}"


def _too_big(size: int) -> Unreadable:
    return Unreadable("too_big", f"This file is {size // 2**20} MB. The app takes files of up to {MAX_BYTES // 2**20} MB.")


def _receive(pieces: Iterable[bytes], path: Path) -> tuple[str, str, int]:
    """Save a file as it comes, a piece at a time: (its fingerprint, its SHA-256, its size)."""
    short, long, size = hashlib.sha1(), hashlib.sha256(), 0
    with path.open("wb") as out:
        for piece in pieces:
            size += len(piece)
            if size > MAX_BYTES:
                raise _too_big(size)
            short.update(piece)
            long.update(piece)
            out.write(piece)
    return short.hexdigest()[:20], long.hexdigest(), size


def receive(subject_id: str, name: str, source: BinaryIO, replace: str | None = None, keep_both: bool = False) -> dict:
    """Take in a file and put it in line to be read. replace: the material it is a newer version of. keep_both: don't ask
    if there is another file of that name.

    Returns the job as the page sees it. Its state is "asking" if the learner has to say whether it replaces the file of
    the same name (see answer), and "done" if there is nothing to read: `code` is then "same_content" for a file that is
    in the library already, or "restored" for one that was in the bin; `material` is its id. While the same file is being
    read under another name, it is that one's job, with `twin`: the name of this one.
    Raises Unreadable for a kind of file the app can't read, and KeyError if there is no such subject or material.
    """
    wake(subject_id)
    name = _tidy_name(name)
    if replace:
        _not_at_work(subject_id, replace)
    job = _new(subject_id, name)
    try:
        _set(job, "uploading", file=_file_name(job["id"], name), replace=replace, keep_both=keep_both or None)
        digest, _, size = _receive(iter(lambda: source.read(2**20), b""), _upload(job))
    except BaseException:
        _drop(job)
        raise
    return _arrived(job, digest, size)


def take_in(subject_id: str, path: Path, name: str) -> dict:
    """Take in a file that is on this computer already, under this name: something attached to the conversation that the
    learner wants to keep. Returns and raises what `receive` does."""
    if path.suffix == ".txt" and Path(name).suffix.lower() not in kinds.PLAIN:
        name = f"{Path(name).stem}.txt"  # of a workbook, say, the conversation has kept the text and nothing else
    with path.open("rb") as source:
        return receive(subject_id, name, source)


def _still_wanted(job: dict) -> None:
    """Raises if a file was taken off the list while it was arriving. (With the lock held: `_set` would bring it back.)"""
    if job["id"] not in jobs:
        _drop(job)  # what has come of it since
        raise NotNow("This file was taken off the list while it was arriving.")


def _arrived(job: dict, digest: str, size: int) -> dict:
    """What becomes of a file now that it is here: it goes in line to be read, unless the library has it already, the bin
    has it, or there is another of the same name to ask about."""
    subject_id = job["subject_id"]
    if not size:
        _drop(job)
        raise Unreadable("empty", "This file is empty.")
    with _lock:
        _still_wanted(job)
        for other in list(jobs.values()):
            if other is not job and other["subject_id"] == subject_id and other.get("digest") == digest:
                if other["state"] in ("uploading", "waiting", "reading"):  # pressed twice
                    _drop(job)
                    return {**shown(other), **({"twin": job["name"]} if job["name"] != other["name"] else {})}
                _drop(other)  # what came of it before no longer matters
        job.update(digest=digest, bytes=size)
    library = store.material_summaries(subject_id)
    for s in library:
        if _is_that_file(subject_id, s, digest, size):
            _drop(job)
            return {**shown(job), "state": "done", "code": "same_content", "error": "You already have this file.",
                    "existing": _existing(s), "material": s["id"]}
    if not job.get("replace") and (binned := bin.holding(subject_id, digest, size)):
        _drop(job)
        back = bin.restore(subject_id, binned)
        announce(subject_id, put_back(back))
        return {**shown(job), "state": "done", "code": "restored", "material": back["id"]}
    twin = next((s for s in library if s["name"].lower() == job["name"].lower()), None)
    with _lock:
        _still_wanted(job)  # (looking through the library and the bin takes a while where each file is a trip)
        if twin and not job.get("replace") and not job.get("keep_both"):
            existing = _existing(twin)
            since = f" from {_day(twin['added'])}" if twin["added"] else ""
            return shown(_set(job, "asking", code="same_name", existing=existing, choices=["replace", "keep_both"],
                              error=f"You already have a file called {job['name']}{since}."))
        return shown(_line_up(job))


def _is_that_file(subject_id: str, s: dict, digest: str, size: int) -> bool:
    """Whether a material was made from the very file that has this fingerprint, and still has it to show."""
    if s["digest"] and s["digest"] != digest:
        return False
    path = store.original_file(subject_id, s)
    return path is not None and (bool(s["digest"]) or (path.stat().st_size == size and store.file_digest(path) == digest))


def _existing(s: dict) -> dict:
    return {**{k: s[k] for k in ("id", "name", "added", "page_count", "bytes")}, "title": short_name(s)}


def _day(when: str) -> str:
    day = datetime.fromisoformat(when)
    return f"{day.day} {day:%B}" + (f" {day.year}" if day.year != datetime.now().year else "")


def answer(job: dict, choice: str) -> dict:
    """What the learner said to a file whose name was taken: "replace" the one there is, or "keep_both"."""
    if choice == "replace":
        with contextlib.suppress(KeyError):  # it has been removed since: then this one is simply new
            _not_at_work(job["subject_id"], job["existing"]["id"])
        job["replace"] = job["existing"]["id"]
    else:
        job["keep_both"] = True
    return shown(_line_up(job))


# A file sent in pieces: too big for one request of the hosted app, or over a line that may drop. The pieces go straight
# into the subject's own folder, since what is anywhere else there counts as memory.


def begin(subject_id: str, name: str, size: int, sha256: str | None = None, replace: str | None = None,
          keep_both: bool = False) -> dict:
    """Make ready for a file that comes in pieces. The same file begun less than a day ago goes on where that stopped:
    `have` is the pieces that are here."""
    wake(subject_id)
    name = _tidy_name(name)
    if size > MAX_BYTES:
        raise _too_big(size)
    if size < 1:
        raise Unreadable("empty", "This file is empty.")
    if replace:
        _not_at_work(subject_id, replace)
    more = {"replace": replace, "keep_both": keep_both or None}
    for job in list(jobs.values()):
        if job["subject_id"] == subject_id and job["state"] == "uploading" and "pieces" in job and (
                job["name"], job["bytes"], job.get("sha256")) == (name, size, sha256):
            return _set(job, "uploading", **more)
    job = _new(subject_id, name)
    return _set(job, "uploading", file=_file_name(job["id"], name), bytes=size, sha256=sha256, have=[],
                pieces=-(-size // PIECE_BYTES), **more)


def take_piece(job: dict, number: int, data: bytes) -> dict:
    """Keep one piece of a file, counted from 0."""
    whole = PIECE_BYTES if number < job["pieces"] - 1 else job["bytes"] - PIECE_BYTES * (job["pieces"] - 1)
    if not 0 <= number < job["pieces"] or len(data) != whole:
        raise NotNow("That isn't a piece of this file.")
    path = _upload(job)
    path.with_name(f"{path.name}.{number}").write_bytes(data)
    with _lock:
        _still_wanted(job)
        return _set(job, "uploading", have=sorted({*job["have"], number}))


def finish(job: dict) -> dict:
    """Put a file together from its pieces, which are all here. Returns what `receive` does."""
    path = _upload(job)
    with _lock:
        if len(job.get("have", ())) < job.get("pieces", 0):
            raise NotNow("Some of the file hasn't arrived yet.")
        count = job.pop("pieces", None)
    if count is None:  # asked a second time, with the first still at it
        return shown(job)
    pieces = [path.with_name(f"{path.name}.{n}") for n in range(count)]
    wanted = job.pop("sha256", None)
    try:
        digest, sha256, size = _receive((piece.read_bytes() for piece in pieces), path)
        if wanted and wanted.lower() != sha256:
            raise Unreadable("changed", "The file changed while it was being sent. Add it again.")
        for piece in pieces:
            piece.unlink(missing_ok=True)
    except BaseException:
        _drop(job)
        raise
    with _lock:
        _still_wanted(job)
        _set(job, "uploading", have=None)
    return _arrived(job, digest, size)


# ---------------------------------------------------------------------------
# Reading them
# ---------------------------------------------------------------------------


def _queue(task: Callable, *given, urgent: bool = True) -> None:
    global _worker
    _line.put((0 if urgent else 1, next(_turns), task, given))
    with _lock:
        if _worker is None:
            _worker = threading.Thread(target=_work, name="materials", daemon=True)
            _worker.start()


def _work() -> None:
    """The thread that reads files in, one after another."""
    while True:
        try:
            _, _, task, given = _line.get(timeout=IDLE_S)
        except queue.Empty:
            _reader.close()  # its memory goes back
            _, _, task, given = _line.get()
        try:
            task(*given)
        except Exception as e:  # noqa: BLE001 - the files after this one still have to be read
            log.exception(f"{task.__name__.strip('_')} failed ({type(e).__name__}) in {given[0]}")


def _line_up(job: dict) -> dict:
    """Put a job in line to be read."""
    _set(job, "waiting", error=None, code=None, existing=None, choices=None, done=None, pages=None)
    _queue(_read_in, job["subject_id"], job["id"])
    return job


def _read_in(subject_id: str, job_id: str) -> None:
    """Read a file and make a material of it, or read a material's own file again."""
    with _lock:
        job = jobs.get(job_id)
        if job is None or job["state"] != "waiting":  # called off while it was waiting
            return
        password = job.pop("password", None)
        _set(job, "reading", done=0, tries=job.get("tries", 0) + 1)
    try:
        _read_file(job, password)
    except extract.Stopped:
        _drop(job)
    except Unreadable as e:
        if job.get("stop"):  # called off as it began: the reading process was ended, which says nothing of the file
            _drop(job)
            return
        if e.fault:
            log.warning(f"A file for {subject_id} couldn't be read ({e.code}: {e.fault}).")
        _set(job, "failed", error=str(e), code=e.code, tries=None)
    except NotNow as e:
        _set(job, "failed", error=str(e), code="not_now", tries=None)
    except KeyError:  # the material, or the subject, has been deleted meanwhile
        _drop(job)
    except Exception as e:  # noqa: BLE001 - whatever it was, the learner is told, and the file is kept to try again
        log.exception(f"Taking in a file for {subject_id} failed ({type(e).__name__})")
        _set(job, "failed", code="error", tries=None,
             error=f"The app couldn't take this file in ({type(e).__name__}). The details are in the server log.")
    if job["state"] == "failed" and "file" in job and not _upload(job).exists() and any(
            s["digest"] == job.get("digest") for s in store.material_summaries(subject_id)):
        _drop(job)  # it is in the library: the server before this one read it in (during a deploy there are two for a moment)


def _read_file(job: dict, password: str | None) -> None:
    subject_id, again = job["subject_id"], "file" not in job
    if again:
        path = store.original_file(subject_id, store.material_summary(subject_id, job["material"]))
        if path is None:
            raise Unreadable("gone", "The app no longer has this file. Add it again.")
    else:
        path = _upload(job)
        if password:
            unlocked = path.with_name(f"{path.name}.unlocked")
            _reader.unlock(path, password, unlocked)
            store._patiently(lambda: unlocked.replace(path), path)
            _set(job, "reading", unlocked=True)

    def on_page(done: int, pages: int) -> None:
        if job.get("stop"):
            raise extract.Stopped
        job.update(done=done, pages=pages)
    small = path.stat().st_size <= SMALL and kinds.kind_of(path, kinds.ending(job["name"])) == "text"
    got = kinds.gather((kinds.read if small else _reader.read)(path, job["name"]), on_page)
    if job.get("stop"):
        raise extract.Stopped
    # Each change is announced before its job goes: a page that asks for the jobs in between, and finds none, stops asking.
    if again:
        made = ingest.read_again(subject_id, job["material"], path, got)
        announce(subject_id, f"{_called(made)} in the materials has been read again: {_pages(made['page_count'])}.")
        _drop(job)
        return
    record, scan = ingest.read_record(subject_id, job["name"], got, job["digest"], job["bytes"])
    if job.get("unlocked"):
        record["unlocked"] = True
    if job.get("replace"):
        with contextlib.suppress(KeyError):  # it has been removed since: then this one is simply new
            _free(subject_id, job["replace"], but=job)
    made = ingest.add(subject_id, record, path, instead_of=job.get("replace"))
    announce(subject_id, (f"A newer version of {_called(made)} is in the materials, {_pages(made['page_count'])}. "
                          if job.get("replace") else
                          f"Added to the materials: {_called(made)}, {_pages(made['page_count'])}. ") + _searchable(made))
    if scan and made["pictures"]:
        _set(job, "scan", file=None, digest=None, replace=None, keep_both=None, stop=None, material=made["id"],
             **_offer(made["pictures"]))
    else:
        _drop(job)


def call_off(job: dict) -> None:
    """Take a job off the list, whatever it is doing. What Claude has read of a scan stays in its record."""
    with _lock:
        if job["state"] == "reading":
            job["stop"] = True
            _reader.stop()
        elif job["state"] == "reading_scan":
            job.update(stop=True, dismissed=True)
        else:
            _drop(job)


def retry(job: dict, password: str | None = None) -> dict:
    """Read a file once more that couldn't be read. password: opens a locked PDF; it is written down nowhere."""
    if "file" in job and not _upload(job).exists():
        raise NotNow("The app no longer has this file. Add it again.")
    if password:
        job["password"] = password
    return shown(_line_up(job))


def read_again(subject_id: str, material_id: str) -> dict:
    """Put a material in line to be read again from its own file."""
    summary = store.material_summary(subject_id, material_id)
    if store.original_file(subject_id, summary) is None:
        raise NotNow("The app no longer has this file. Add it again.")
    with _lock:
        _free(subject_id, material_id)
        return shown(_line_up({**_new(subject_id, summary["name"]), "material": material_id}))


def _not_at_work(subject_id: str, material_id: str, but: dict | None = None) -> None:
    """Make sure that nothing is being done with a material (except by one job): NotNow if something is, KeyError if there
    is no such material."""
    store.material_path(subject_id, material_id)
    for job in list(jobs.values()):
        if job is but or job["subject_id"] != subject_id or material_id not in (job.get("material"), job.get("replace")):
            continue
        if job["state"] == "reading_scan":
            raise NotNow(f"Claude is reading {job['name']} now. Stop that first, or wait for it.")
        if job["state"] in ("waiting", "reading"):
            raise NotNow(f"The app is reading {job['name']} now. Wait for it, or stop it.")


def _free(subject_id: str, material_id: str, but: dict | None = None) -> None:
    """Make sure that nothing is being done with a material, and drop the offers and failures that are about it."""
    _not_at_work(subject_id, material_id, but)
    for job in list(jobs.values()):
        if job is not but and job["subject_id"] == subject_id and job.get("material") == material_id:
            _drop(job)


def remove(subject_id: str, material_id: str) -> str:
    """Move a material to the bin, and return its id there."""
    with _lock:  # so that nothing is begun with it before it has gone
        _free(subject_id, material_id)
        try:
            called = _called(store.material_summary(subject_id, material_id))
        except KeyError:  # its record is damaged
            called = f'"{material_id}"'
        bin_id = store.delete_material(subject_id, material_id)
    announce(subject_id, f"Removed from the materials: {called}.")
    return bin_id


def restore(subject_id: str, bin_id: str) -> dict:
    """Put a material back from the bin, and return its summary. It may change places with a newer version."""
    with _lock:
        for entry in bin.entries(subject_id):
            if entry["id"] == bin_id and entry["why"] == "replaced":
                with contextlib.suppress(KeyError):  # the newer one has been removed since
                    _free(subject_id, entry["material"])
        return bin.restore(subject_id, bin_id)


# ---------------------------------------------------------------------------
# What the tutor is told
# ---------------------------------------------------------------------------


def _called(s: dict) -> str:
    return f'"{short_name(s)}"'


def _pages(count: int) -> str:
    return f"{count} page{'s' if count != 1 else ''}"


def _searchable(s: dict) -> str:
    pictures, damaged = len(s["pictures"] or ()), s["damaged"]
    if pictures == s["page_count"]:
        return "It is only pictures of pages: view_page shows them, a search doesn't find them."
    said = "You can search it now."
    if pictures:
        said = (f"You can search it now, but for {_pages(pictures)} of pictures: "
                + ("view_page shows those." if s["kind"] == "pdf" else "you can't see those."))
    if damaged:
        said += (f" What is on {'page' if len(damaged) == 1 else 'pages'} {', '.join(map(str, damaged[:10]))}"
                 f"{' and others' if len(damaged) > 10 else ''} couldn't be read.")
    return said


def put_back(s: dict) -> str:
    return f"Put back in the materials: {_called(s)}, {_pages(s['page_count'])}. {_searchable(s)}"


# ---------------------------------------------------------------------------
# Claude reading pages that are pictures
# ---------------------------------------------------------------------------


def _offer(pages: list[int]) -> dict:
    """What a job says of pages that Claude could read."""
    return {"wanted": pages, "pages": len(pages), "done": 0, "estimate": reader.estimate(len(pages))}


def _unread(job: dict) -> list[int]:
    """The pages a job is about that Claude hasn't read."""
    read = (store.material_summary(job["subject_id"], job["material"]).get("read_by") or {}).get("pages", ())
    return [n for n in job["wanted"] if n not in read]


def _pause(job: dict, error: str) -> dict:
    left = _unread(job)
    return _set(job, "paused", stop=None, error=error or None, done=len(job["wanted"]) - len(left), pages=len(job["wanted"]),
                estimate=reader.estimate(len(left)))


def ask_claude(subject_id: str, material_id: str, pages: list[int]) -> dict:
    """A job for having Claude read these pages of a material. Nothing is spent before it is given to `start`."""
    summary = store.material_summary(subject_id, material_id)
    if store.original_pdf(subject_id, summary) is None:
        raise NotNow("Claude reads the pages of a PDF, and the app has none for this file.")
    read = (summary.get("read_by") or {}).get("pages", ())
    wanted = sorted({n for n in pages if 1 <= n <= summary["page_count"] and n not in read})
    if not wanted:
        raise NotNow("Claude has read those pages already.")
    _free(subject_id, material_id)
    return {**_new(subject_id, summary["name"]), "material": material_id, **_offer(wanted)}


def start(job: dict, pages: list[int] | None = None) -> dict:
    """Note that Claude is to read the pages a job is about, before `go` sets that going: the learner has pressed the
    button that says what it costs. pages: only these of them."""
    with _lock:
        _not_at_work(job["subject_id"], job["material"])
        if pages is not None:
            wanted = [n for n in job["wanted"] if n in pages]
            if not wanted:
                raise NotNow("Say which of the pages Claude is to read.")
            job.update(_offer(wanted))
        return _set(job, "reading_scan", error=None, code=None)


def go(job: dict) -> None:
    """Set Claude's reading going, in the background."""
    task = spawn(_read_scan(job))
    _readings.add(task)
    task.add_done_callback(_readings.discard)


async def _read_scan(job: dict) -> None:
    problem = ""
    try:
        left = await asyncio.to_thread(_unread, job)
        before = len(job["wanted"]) - len(left)
        await reader.read_into(job["subject_id"], job["material"], left, should_stop=lambda: bool(job.get("stop")),
                               progress=lambda read: job.update(done=before + read))
    except Exception as e:  # noqa: BLE001 - the learner is told, and what was read is in the record
        problem = claude_problem(e)
    await asyncio.to_thread(_after_reading, job, problem)


def _after_reading(job: dict, problem: str) -> None:
    try:
        made, left = store.material_summary(job["subject_id"], job["material"]), _unread(job)
    except KeyError:  # it has gone, or its subject has
        _drop(job)
        return
    if read := set(job["wanted"]) - set(left):
        some = f"{_pages(len(read))} of pictures in {_called(made)}"
        announce(job["subject_id"], (f"Claude found nothing printed on {some}." if read <= set(made["empty"]) else
                                     f"Claude has written out {some}: a search finds them now.")
                 + (f" Still pictures: {_pages(len(left))}." if left else ""))
    if left and not job.get("dismissed"):
        _pause(job, problem)
    else:
        _drop(job)


async def stop_all() -> None:
    """The server is stopping. The pages Claude is on have been paid for: they get a moment to come in."""
    for job in list(jobs.values()):
        if job.get("state") == "reading_scan":
            job.update(stop=True, code="restart")
    if _readings:
        await asyncio.wait(_readings, timeout=STOPPING_S)
