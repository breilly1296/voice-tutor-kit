"""Looking after the data: the copies kept of each study day, a subject as one zip file (out, and in again), what was
spent, the subjects that can't be opened, and what is tidied up when the server starts.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import os
import re
import shutil
import stat
import struct
import threading
import time
import uuid
import zipfile
import zlib
from datetime import date
from functools import partial
from pathlib import Path, PurePosixPath
from typing import Iterator, Literal

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import Field

from . import attachments, config, cost, library, memory, pdf, store
from .log import log
from .session import forget_index
from .shared import Sent, in_session, sessions, spawn, subject_or_404, tell_tutor


@contextlib.asynccontextmanager
async def _start(_):
    spawn(asyncio.to_thread(tidy))
    yield


router = APIRouter(lifespan=_start)


def tidy() -> None:
    """What is done once each time the server starts, beside its other work. Nothing that goes wrong here stops it."""
    for job in (store.restore_all_quotes, store.clear_leftovers, _clear_imports, close_damaged, cost.fill, attachments.fill):
        try:
            job()
        except Exception as e:  # noqa: BLE001 - see above
            log.exception(f"Tidying up at the start ({job.__name__}) failed ({type(e).__name__})")


_SESSION = re.compile(r"[A-Za-z0-9-]+")
LOST = ("The app couldn't read this session's file any more, so there is no summary of it. What was said is still in its "
        "record.")


@store.locked  # (so that two requests for the same one don't both make its entry)
def close_damaged() -> int:
    """Close the sessions whose saved state can't be read any more, so that they aren't waited for: with an entry in the
    subject's log, as every word of them is still in the transcript. Returns how many."""
    n = 0
    for subject in store.list_subjects():
        sid = subject["id"]
        try:
            for session in memory.open_sessions(sid):
                path = store.subject_dir(sid) / "sessions" / f"{session}.state.json"
                if not _SESSION.fullmatch(session) or not path.exists() or store.find_session_state(session) is not None:
                    continue
                said = store.read_lines(path.with_name(f"{session}.jsonl"))
                modules = {str(e["progress"].get("module")) for e in said if isinstance(e.get("progress"), dict)}
                if not any(e.get("session") == session for e in store.load_progress(sid)["log"]):
                    store.add_log(sid, session, sorted(modules), LOST)
                memory.closed(sid, session)
                n += 1
        except store.DamagedFile as e:
            log.warning(f"Skipping {sid}: {e}")
    return n


@router.get("/api/costs")
def costs(months: int = Query(3, ge=1, le=60)):
    """What was spent today and in the last months: see cost.spent."""
    return cost.spent(months)


class MonthLimit(Sent):
    dollars: float | None = Field(gt=0, le=100_000)


@router.put("/api/costs/limit")
def put_limit(body: MonthLimit):
    """How much a month may cost before the learner is told: see cost.set_limit."""
    cost.set_limit(body.dollars)
    return {"limit": body.dollars}


@router.get("/api/damaged")
def damaged():
    """The subjects that can't be opened, which the list of subjects leaves out: [{id, file, message}]."""
    return store.damaged_subjects()


# ---------------------------------------------------------------------------
# The copies of each study day (made by the store before the first change of the day: see store.keep_copies)
# ---------------------------------------------------------------------------


def _when(name: str) -> tuple[str, str]:
    """The date and time of copies, by their name: a study day's are from when it began."""
    return name[:10], name[11:] or f"{config.DAY_START_HOUR:02d}0000"


def snapshots(subject_id: str) -> list[dict]:
    """The copies there are, newest first: {id, date, time, topics, demonstrated, plan_done, ideas, files}. With no time,
    they show the subject as that study day began; with one ("14:05"), as it was just before something replaced it."""
    folder, out = store.subject_dir(subject_id) / "snapshots", []
    there = [d for d in folder.glob("*") if store.COPIES_NAME.fullmatch(d.name)]
    for d in sorted(there, key=lambda d: _when(d.name), reverse=True):
        copies = {}
        for file in store.COPIED:
            with contextlib.suppress(store.DamagedFile):  # copied as it was then: it is of no use to anybody
                if (data := store._read_object(d / file, None)) is not None:
                    copies[file.removesuffix(".json")] = data
        if copies:
            topics = _dicts(copies.get("progress"), "topics")
            out.append({"id": d.name, "date": d.name[:10], "time": f"{d.name[11:13]}:{d.name[13:15]}" if d.name[11:] else "",
                        "topics": len(topics), "demonstrated": sum(t.get("status") in store.STATUSES[3:] for t in topics),
                        "plan_done": sum(bool(t.get("done")) for t in _dicts(copies.get("plan"), "tasks")),
                        "ideas": len(_dicts(copies.get("ideas"), "ideas")), "files": list(copies)})
    return out


def _in_words(day: str) -> str:
    d = date.fromisoformat(day)
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def _dicts(data: dict | None, key: str) -> list[dict]:
    found = (data or {}).get(key)
    return [x for x in found if isinstance(x, dict)] if isinstance(found, list) else []


_NAMES = {"progress": "topic tracker and notes", "plan": "study plan", "course": "course map", "ideas": "writing ideas"}


def put_back(subject_id: str, name: str, files: list[str]) -> dict:
    """Put copies back in place of the files as they are now, of which copies are kept first. Returns {restored, kept}:
    what was put back, and the name of the new copies, with which this can be taken back in turn."""
    folder = store.subject_dir(subject_id)
    source = folder / "snapshots" / name
    if not store.COPIES_NAME.fullmatch(name) or not source.is_dir():
        raise KeyError(name)
    with store._lock:
        # Read first: keeping today's copies may let go of the oldest ones, which can be these.
        texts = {}
        for file in store.COPIED:
            if (source / file).exists() and (not files or file.removesuffix(".json") in files):
                store._read_object(source / file, None)  # (raises if the copy itself is damaged)
                texts[file] = store.read_text(source / file)
        missing = [_NAMES[f] for f in files if f"{f}.json" not in texts]
        if missing or not texts:
            raise ValueError(f"No copy was kept then of the {' or the '.join(missing) or 'files of this subject'}.")
        if "progress.json" in texts:
            tracker = _with_sessions_since(folder / "progress.json", json.loads(texts["progress.json"]))
            texts["progress.json"] = json.dumps(tracker, ensure_ascii=False, indent=1)
        kept = store.keep_copies(subject_id)
        done: list[tuple[Path, bytes | None]] = []  # what was replaced, and what was there
        try:
            for path, text in ((folder / f, t) for f, t in texts.items()):
                was = store._patiently(path.read_bytes, path) if path.exists() else None
                store.write_text(path, text)
                done.append((path, was))
        except OSError:  # one of them is open in another program, say: then none of them is replaced
            for path, was in done:
                with contextlib.suppress(OSError):
                    path.unlink() if was is None else store.write_bytes(path, was)
            raise
    return {"restored": [f.removesuffix(".json") for f in texts], "kept": kept}


def _with_sessions_since(path: Path, old: dict) -> dict:
    """An earlier tracker, with the sessions there have been since: they took place, and one may be open now."""
    try:
        now = store._read_object(path, None) or {}
    except store.DamagedFile:
        return old
    entries = {e.get("session") or json.dumps(e): e for e in [*_dicts(old, "log"), *_dicts(now, "log")]}
    latest_first = sorted(entries.values(), reverse=True,
                          key=lambda e: re.sub(r"\D", "", str(e.get("session") or e.get("date") or ""))[:14])
    return {**old, "log": latest_first, "open": now.get("open") or {}}


@router.get("/api/subjects/{subject_id}/snapshots")
def list_snapshots(subject_id: str):
    subject_or_404(subject_id)
    return snapshots(subject_id)


class Restore(Sent):
    date: str = Field(max_length=20)  # the id of the copies: a day, or a day and a time
    files: list[Literal["progress", "plan", "course", "ideas"]] = []  # all there are, if none is named


@router.post("/api/subjects/{subject_id}/snapshots/restore")
async def restore(subject_id: str, body: Restore):
    await asyncio.to_thread(subject_or_404, subject_id)
    try:
        done = await asyncio.to_thread(put_back, subject_id, body.date, body.files)
    except KeyError:
        raise HTTPException(404, "Those copies aren't there any more.")
    except (store.DamagedFile, store.InUse) as e:
        raise HTTPException(409, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))
    tell_tutor(subject_id, f"The learner put back the {' and the '.join(_NAMES[f] for f in done['restored'])} of "
                           f"{_in_words(body.date[:10])}. What you were told of it before may no longer hold.")
    log.info(f"Subject {subject_id}: {', '.join(done['restored'])} put back from the copies of {body.date}.")
    return done


# ---------------------------------------------------------------------------
# A subject as one zip file: a backup, or the way from the laptop to the hosted app and back
# ---------------------------------------------------------------------------

ABOUT = "voice-tutor.json"  # in the zip file beside the subject's folder: what made it
FORMAT = 1
_PACKED = {".pdf", ".png", ".jpg", ".gif", ".webp", ".docx", ".pptx", ".xlsx", ".epub"}  # packing them again gains nothing
_UTC_TIME = 0x5455  # the extra field zip programs keep a file's time in (their own field has no time zone)


class _Pipe(io.RawIOBase):
    """What a zip file is written to: it hands it on piece by piece, so that a big subject is never in memory whole."""

    def __init__(self) -> None:
        self._parts: list[bytes] = []

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:
        self._parts.append(bytes(data))
        return len(data)

    def take(self) -> bytes:
        out, self._parts = b"".join(self._parts), []
        return out


def _own_files(folder: Path, originals: bool) -> list[Path]:
    """The files that make up a subject: no working files, no materials that were removed, and the originals of the others
    only if they are wanted."""
    out = []
    for path in sorted(folder.rglob("*")):
        inside = path.relative_to(folder).parts
        if (path.is_file() and not path.is_symlink() and path.suffix != ".tmp" and not any(p.startswith(".") for p in inside)
                and inside[0] != "bin" and (originals or inside[0] != "uploads")):
            out.append(path)
    return out


def pack(subject_id: str, originals: bool) -> Iterator[bytes]:
    """The subject's folder as a zip file, piece by piece."""
    folder, pipe = store.subject_dir(subject_id), _Pipe()
    with zipfile.ZipFile(pipe, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(ABOUT, json.dumps({"app": "Voice Tutor", "format": FORMAT, "made": store._now(), "originals": originals}))
        for path in _own_files(folder, originals):
            name = f"{subject_id}/{path.relative_to(folder).as_posix()}"
            try:
                info = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
                # The app's own files are read at once: one that is held open for long couldn't be saved meanwhile.
                data = store._patiently(path.read_bytes, path) if path.suffix in (".json", ".jsonl") else None
                info.extra = struct.pack("<HHBl", _UTC_TIME, 5, 1, int(path.stat().st_mtime))
            except FileNotFoundError:
                continue  # removed since
            info.compress_type = zipfile.ZIP_STORED if path.suffix.lower() in _PACKED else zipfile.ZIP_DEFLATED
            if data is not None:
                z.writestr(info, data)
            else:
                with path.open("rb") as src, z.open(info, "w", force_zip64=info.file_size > 2 ** 30) as dest:
                    while piece := src.read(2 ** 18):
                        dest.write(piece)
                        yield pipe.take()
            yield pipe.take()
    yield pipe.take()


@router.get("/api/subjects/{subject_id}/export")
def export(subject_id: str, originals: bool = False):
    subject_or_404(subject_id)
    name = f"{subject_id}-{store.study_date().isoformat()}.zip"
    return StreamingResponse(pack(subject_id, originals), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ---------------------------------------------------------------------------
# ...and in again. The file may come from anywhere, so nothing in it is taken on trust.
# ---------------------------------------------------------------------------

MAX_FILES, MAX_BYTES = 20_000, 2 * 2 ** 30  # how much is taken in from one zip file
MAX_JSON = 200 * 2 ** 20                    # and how big one of the app's own files in it can be
IN_SESSION = "A session is open in {name}. End it first, then replace the subject."
_taking_in = threading.Lock()


class NotTaken(ValueError):
    """A zip file that can't be taken in; the message says why, for the learner."""


def _unusable(part: str) -> bool:
    """Whether a part of a path would lead somewhere else, or can't be the name of a file or folder on every computer."""
    return (part in ("", ".", "..") or re.search(r'[<>:"|?*\x00-\x1f\x7f]|[. ]$', part) is not None
            or store._DEVICES.fullmatch(part.split(".")[0].lower()) is not None)


def _files_in(z: zipfile.ZipFile) -> tuple[str, dict[str, zipfile.ZipInfo]]:
    """The subject in a zip file: the name of its folder there ("" if it has none), and its files by their place in it.
    Refuses the whole of it if any name would lead out of the folder or can't be used on every computer, if anything in
    it is a link, or if it is more than a subject could be."""
    entries = z.infolist()
    if len(entries) > MAX_FILES or sum(i.file_size for i in entries) > MAX_BYTES:
        raise NotTaken("There is more in that file than a subject can hold, so it wasn't unpacked.")
    found: dict[str, zipfile.ZipInfo] = {}
    for info in entries:
        parts = info.filename.replace("\\", "/").removesuffix("/").split("/")
        if stat.S_IFMT(info.external_attr >> 16) not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise NotTaken(f"There is a link in that file ({info.filename!r}), which a subject never has, so it wasn't "
                           "unpacked.")
        if any(_unusable(p) for p in parts):
            raise NotTaken(f"There is a name in that file that can't be used here ({info.filename!r}), so it wasn't "
                           "unpacked.")
        if info.flag_bits & 1:
            raise NotTaken("That file is protected with a password. Make it again without one.")
        # (Hidden files are the app's working files, or something the computer that packed it added.)
        if not info.is_dir() and not info.filename.endswith("\\") and not any(p[0] == "." or p == "__MACOSX" for p in parts):
            found["/".join(parts)] = info
    folders = [n.rpartition("/")[0] for n in found if PurePosixPath(n).name == "subject.json" and n.count("/") < 2]
    if len(folders) != 1:
        raise NotTaken("There are several subjects in that file. Add them one at a time." if folders else
                       "There is no subject in that file. It has to be one that this app exported.")
    folder, about = folders[0], found.pop(ABOUT, None)
    if about and _json(z, about).get("format") not in (None, FORMAT):
        raise NotTaken("That file was made by another version of the app. Update both, and export it again.")
    inside = f"{folder}/" if folder else ""
    # (What was removed is never exported, so a bin in there isn't this app's.)
    files = {n.removeprefix(inside): i for n, i in found.items()
             if n.startswith(inside) and not n.removeprefix(inside).lower().startswith("bin/")}
    lower = [n.lower() for n in files]
    if len(set(lower)) < len(lower) or {str(p) for n in lower for p in PurePosixPath(n).parents} & set(lower):
        raise NotTaken("Two files in there have the same name, so it wasn't unpacked.")
    if wrong := {"materials", "sessions", "snapshots", "uploads", "plans"} & set(lower):
        raise NotTaken(f"{min(wrong)} in that file is a file and not a folder, so it wasn't unpacked.")
    return folder, files


def _json(z: zipfile.ZipFile, info: zipfile.ZipInfo) -> dict:
    """One of the app's own files in a zip file."""
    try:
        data = json.loads(z.read(info).decode("utf-8-sig")) if info.file_size <= MAX_JSON else None
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise NotTaken(f"{info.filename} in that file is damaged, so nothing was taken in.")
    return data


def _is_day(value) -> bool:
    try:
        return bool(date.fromisoformat(value))
    except (TypeError, ValueError):
        return False


def _last_used(progress: dict) -> str:
    """The last study day on which something was done in a subject, by its tracker; "" if there was none."""
    left_off = progress.get("left_off")
    days = [e.get("date") for e in _dicts(progress, "log")] + [left_off.get("updated") if isinstance(left_off, dict) else ""]
    return max((d for d in days if isinstance(d, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", d)), default="")


@contextlib.contextmanager
def _opened(file):
    """The zip file, with everything that can be wrong with one said in plain words."""
    try:
        with zipfile.ZipFile(file) as z:
            yield z
    except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError) as e:
        raise NotTaken("That isn't a zip file, or it is damaged or incomplete. Export the subject again.") from e


def _looked_at(z: zipfile.ZipFile) -> tuple[str, dict, dict, dict[str, zipfile.ZipInfo]]:
    """(The subject's id, its description, its tracker, its files) out of a zip file that is fit to be taken in."""
    folder, files = _files_in(z)
    about = _json(z, files["subject.json"])
    # (All of them are read: with one that is damaged, the subject couldn't be opened here.)
    own = {n: _json(z, files[n]) for n in store.COPIED if n in files}
    if "plan.json" in own and not _is_day(own["plan.json"].get("exam_date")):
        raise NotTaken("The study plan in that file has no date to work towards, so nothing was taken in.")
    ids = [str(x) for x in (folder, about.get("id")) if store._SUBJECT_ID.fullmatch(str(x)) and len(str(x)) <= 64
           and not store._DEVICES.fullmatch(str(x))]
    about["name"] = str(about.get("name") or folder or "Imported subject")
    return ids[0] if ids else store._slug(about["name"]), about, own.get("progress.json", {}), files


def standing_in_the_way(file) -> dict | None:
    """Whether the subject in a zip file is here already: {exists: {id, name, last_used}, file: {name, last_used},
    message}, for asking which of the two to keep."""
    with _opened(file) as z:
        sid, about, progress, _ = _looked_at(z)
    if not (store.subjects_root() / sid).exists():
        return None
    name, here, there = _called(sid), "", _last_used(progress)
    with contextlib.suppress(store.DamagedFile, KeyError):
        here = _last_used(store.load_progress(sid))
    message = (f"{name} is here already" + (f", last used on {_in_words(here)}" if here else "") + ". The one in the file "
               + (f"was last used on {_in_words(there)}" if there else "hasn't been used yet")
               + ". Replace the one here, or keep both?")
    return {"exists": {"id": sid, "name": name, "last_used": here}, "file": {"name": about["name"], "last_used": there},
            "message": message}


def _called(subject_id: str) -> str:
    """A subject's name, or its id if its description can't be read (which is one reason to put in another copy of it)."""
    try:
        return store.get_subject(subject_id)["name"]
    except (store.DamagedFile, KeyError):
        return subject_id


def take_in(file, both: bool) -> tuple[dict, Path | None]:
    """Unpack a subject from a zip file. One of that id that is here already stays beside it (`both`), or else goes to the
    "deleted" folder. Returns the new subject, and where the old one went. Until all of it is unpacked and looked through,
    nothing changes."""
    staged = _imports() / uuid.uuid4().hex
    with _taking_in:
        try:
            with _opened(file) as z:
                sid, about, _, files = _looked_at(z)
                replaces = (store.subjects_root() / sid).exists() and not both
                if replaces:
                    _check_free(sid)
                new, n = sid, 2
                while not replaces and (store.subjects_root() / new).exists():
                    new, n = f"{sid}-{n}", n + 1
                if new != sid:
                    about["name"] += f" ({n - 1})"
                for name, info in files.items():
                    _unpack(z, info, staged / name)
            if not all((staged / name).exists() for name in files):
                raise NotTaken("Something removed part of it while it was being unpacked. Try it again.")
            _make_own(staged, new, about, {sid, about.get("id")}, instead_of=sid if replaces else "")
            with store._lock:
                if replaces:
                    _check_free(sid)
                pdf.let_go()  # Windows doesn't move a folder with an open file in it
                old = store.delete_subject(sid) if replaces else None
                try:
                    store.move_folder(staged, store.subjects_root() / new)
                except BaseException:
                    if old:
                        store.move_folder(old, store.subjects_root() / sid)
                    raise
        finally:
            shutil.rmtree(staged, ignore_errors=True)
            with contextlib.suppress(OSError):  # another server has one there as well
                _imports().rmdir()
    return store.get_subject(new), old


def _imports() -> Path:
    return store.DATA_DIR / ".importing"


def _clear_imports() -> None:
    """Remove what an import that was stopped half-way had unpacked."""
    with _taking_in:
        for staged in _imports().glob("*"):  # (a new one belongs to another server, which is at work on it now)
            if time.time() - staged.stat().st_mtime > 3600:
                shutil.rmtree(staged, ignore_errors=True)


def _check_free(subject_id: str) -> None:
    """Refuse to take away a subject that something here is still writing to."""
    if any(s.subject_id == subject_id and not s.ended for s in list(sessions.values())):
        raise NotTaken(IN_SESSION.format(name=_called(subject_id)))
    if library.busy(subject_id):
        raise NotTaken(f"A file is still being read into {_called(subject_id)}. Wait for it, or stop it, first.")


def _unpack(z: zipfile.ZipFile, info: zipfile.ZipInfo, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with z.open(info) as src, path.open("wb") as dest:
        shutil.copyfileobj(src, dest, 2 ** 20)
    with contextlib.suppress(OverflowError, ValueError, OSError, struct.error, IndexError):  # no such time: it is new, then
        at = time.mktime((*info.date_time, 0, 0, -1))
        extra = info.extra
        while len(extra) >= 4:
            kind, size = struct.unpack_from("<HH", extra)
            if kind == _UTC_TIME and size >= 5 and extra[4] & 1:
                (at,) = struct.unpack_from("<l", extra, 5)
            extra = extra[4 + size:]
        os.utime(path, (at, at))


def _make_own(folder: Path, subject_id: str, about: dict, was: set, instead_of: str) -> None:
    """Make an unpacked subject one of this app's: under its new id (`was`: the ones it had), with session ids that no
    other subject here has, with materials that point to its own originals and at nothing else on this computer, and with
    attachments that don't share the copy Claude's storage may have of them (the subject they came from may be using it)."""
    def change(path: Path, how) -> None:
        with contextlib.suppress(ValueError, KeyError, TypeError):  # damaged where it came from: left as it was
            text = path.read_text("utf-8-sig")
            changed = how(text)
            if changed != text:
                at = path.stat().st_mtime  # (it says when a session was last used)
                path.write_bytes(changed.encode("utf-8", "replace"))
                os.utime(path, (at, at))

    def session_ids(subject: Path) -> set[str]:
        return {p.name.split(".")[0] for p in subject.glob("sessions/*.json*")}

    store.write_text(folder / "subject.json", json.dumps({**about, "id": subject_id}, ensure_ascii=False, indent=1))
    here = {i for d in store.subjects_root().glob("*") if d.name != instead_of for i in session_ids(d)}
    new = {i: f"{i[:16]}{uuid.uuid4().hex[:4]}" for i in session_ids(folder) & here}
    if new:
        for path in sorted(folder.glob("sessions/*")):
            name = path.name.removesuffix("-files").split(".")[0]
            if name in new:
                path.rename(path.with_name(new[name] + path.name[len(name):]))
        ids = re.compile("|".join(map(re.escape, new)))
        for path in (p for pattern in ("*.json", "snapshots/*/*.json", "sessions/*.json*") for p in folder.glob(pattern)):
            change(path, lambda text: ids.sub(lambda m: new[m[0]], text))

    def state(text: str) -> str:
        data = json.loads(text)
        return text if data["subject_id"] == subject_id else json.dumps({**data, "subject_id": subject_id})

    def material(path: Path, text: str) -> str:
        data = json.loads(text)
        data["id"] = path.stem
        for key in ("source", "original"):
            place = re.split(r"[\\/:]+", data[key]) if isinstance(data.get(key), str) else []
            if len(place) > 1:  # a path: to the subject's own folder of originals, or somewhere on another computer
                own = len(place) > 2 and place[-2] == "uploads" and place[-3] in was
                data[key] = str(store.subjects_root() / subject_id / "uploads" / place[-1]) if own else place[-1]
        return json.dumps(data, ensure_ascii=False, indent=1)

    def attachment(text: str) -> str:
        data = json.loads(text)
        return text if data.pop("remote", None) is None else json.dumps(data, ensure_ascii=False, indent=1)

    for path in folder.glob("sessions/*.state.json"):
        change(path, state)
    for path in folder.glob("sessions/*-files/*.json"):
        change(path, attachment)
    for path in folder.glob("materials/*.json"):
        change(path, partial(material, path))


@router.post("/api/subjects/import")
async def import_subject(file: UploadFile = File(...), mode: Literal["ask", "replace", "both"] = "ask"):
    """Take in a subject from a zip file. If it is here already, ask first: 409, with what standing_in_the_way says."""
    try:
        asked = await asyncio.to_thread(standing_in_the_way, file.file) if mode == "ask" else None
        if asked:
            raise HTTPException(409, asked)
        there = await asyncio.to_thread(standing_in_the_way, file.file) if mode == "replace" else None
        if there and await in_session(there["exists"]["id"]):
            raise NotTaken(IN_SESSION.format(name=there["exists"]["name"]))
        subject, old = await asyncio.to_thread(take_in, file.file, mode == "both")
    except NotTaken as e:
        raise HTTPException(400, str(e))
    except store.InUse as e:
        raise HTTPException(409, str(e))
    except OSError as e:
        log.error(f"Taking in a subject failed ({type(e).__name__}: {e.strerror or e})")
        raise HTTPException(500, f"The subject couldn't be unpacked ({e.strerror or type(e).__name__}). Nothing was "
                                 "changed.")
    if old:
        library.forget(subject["id"])
        forget_index(subject["id"])
    log.info(f"Subject {subject['id']} was taken in from a file" + (f" (the one before is kept in {old})." if old else "."))
    return {"subject": subject, "kept_in": str(old or "")}
