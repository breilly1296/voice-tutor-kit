"""The study materials' part of the server: the files the tutor can search, what is in them, and those on their way in."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Iterator

from fastapi import APIRouter, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import Field

from . import bin, ingest, intake, kinds, reader, search, store
from .intake import NotNow, announce, busy, forget, jobs, open_jobs, take_in  # noqa: F401 - the server takes them from here
from .kinds import Unreadable
from .log import log
from .materials import DEEPEST, ROLES, find_words, short_name
from .pdf import pdf_pages
from .session import subject_index
from .shared import Sent, subject_or_404


@contextlib.asynccontextmanager
async def _lifespan(_):
    """Files that were on their way when the server stopped go on from there; at the end, the pages Claude is on get a
    moment to come in."""
    threading.Thread(target=intake.wake_all, name="materials-wake", daemon=True).start()
    try:
        yield
    finally:
        await intake.stop_all()


router = APIRouter(prefix="/api/subjects/{subject_id}", lifespan=_lifespan)


@contextlib.contextmanager
def _in_words():
    """What can go wrong with a material, as an answer the page can show."""
    try:
        yield
    except Unreadable as e:
        raise HTTPException(400, {"code": e.code, "message": str(e)}) from None
    except NotNow as e:
        raise HTTPException(409, {"code": "not_now", "message": str(e)}) from None
    except (KeyError, FileNotFoundError):
        raise HTTPException(404, "That isn't in this subject any more.") from None
    except OSError as e:
        log.error(f"A material's file couldn't be saved, moved or opened ({type(e).__name__}: {e.strerror})")
        raise HTTPException(500, f"The file couldn't be saved or opened ({e.strerror or type(e).__name__}).") from None


# ---------------------------------------------------------------------------
# The library
# ---------------------------------------------------------------------------

_LISTED = ("id", "name", "title", "role", "kind", "bytes", "digest", "added", "read_at", "page_count", "table_pages", "empty",
           "pictures", "damaged", "odd", "text", "note", "read_by", "position", "unlocked")


def _item(subject_id: str, s: dict) -> dict:
    """A material as the list shows it. called: what the tutor calls it. offer: the pages that Claude could write out, and
    for about how much: pictures, and those of a PDF whose letters came out wrong all through."""
    pages = sorted({*(s["pictures"] or ()), *(s["odd"] if s["text"] == "garbled" else ())})
    offer = pages and store.original_pdf(subject_id, s) is not None
    return {**{k: s.get(k) for k in _LISTED}, "called": short_name(s), "headings": len(s["outline"]),
            "offer": {"pages": pages, "dollars": reader.estimate(len(pages))["dollars"]} if offer else None}


def _page_dollars() -> float | None:
    """What having Claude read one page costs, not rounded to a cent: the page multiplies it."""
    many = reader.estimate(1000)["dollars"]
    return many and many / 1000


@router.get("/materials")
def list_materials(subject_id: str):
    subject = subject_or_404(subject_id)
    with _in_words():
        waiting, summaries = open_jobs(subject_id), store.material_summaries(subject_id)
        known = {s["id"] for s in summaries}
        # read_to: the page they have got to in what is read for its own sake, as the tutor goes by it. 0: not begun.
        read_to = search.reading_positions(summaries, store.is_discussion(subject))
        return {
            "items": [{**_item(subject_id, s), "read_to": page} for s, page in zip(summaries, read_to)],
            "jobs": waiting, "bin": bin.entries(subject_id),
            # Materials whose record can't be read. They can be removed, and their files added again.
            "broken": sorted({p.stem for p in store.materials_dir(subject_id).glob("*.json")} - known),
            "totals": {"files": len(summaries), "pages": sum(s["page_count"] for s in summaries),
                       "empty": sum(len(s["empty"]) for s in summaries),
                       "pictures": sum(len(s["pictures"] or ()) for s in summaries)},
            "changed": intake.changes.get(subject_id, 0),
            # What the page needs to turn a file down, or to cut it up, before sending it.
            "accepts": list(kinds.KINDS), "save_as": kinds.SAVE_AS, "max_bytes": intake.MAX_BYTES,
            "piece_bytes": intake.PIECE_BYTES, "page_dollars": _page_dollars(),
        }


@router.get("/jobs")
async def list_jobs(subject_id: str):
    """The files on their way, from memory: cheap enough to ask for every second. `changed` goes up whenever something in
    the library has changed, and the rest is worth asking for again."""
    if subject_id not in intake.changes:
        await asyncio.to_thread(subject_or_404, subject_id)
    return {"jobs": await asyncio.to_thread(open_jobs, subject_id), "changed": intake.changes.get(subject_id, 0)}


class Described(Sent):
    class Heading(Sent):
        t: str = Field(min_length=1, max_length=200)
        p: int = Field(ge=1)
        l: int = Field(1, ge=1, le=DEEPEST)

    class Position(Sent):
        page: int = Field(ge=1)

    title: str | None = Field(None, max_length=80)
    role: str | None = None
    position: Position | None = None
    outline: list[Heading] | None = Field(None, max_length=20_000)


# These come before the addresses with an id in them, which would take "search" for one.
@router.get("/materials/search")
def search_materials(subject_id: str, q: str = "", file: str = "", limit: int = 20):
    """What the tutor would find: the pages (`marks` says where the words stand in a snippet), what isn't there, and the
    spelling that is there instead."""
    subject_or_404(subject_id)
    with _in_words():
        found = subject_index(subject_id).find(q, file or None, max(1, min(limit, 50)))
        return {"query": q, **asdict(found)}


@router.get("/materials/{material_id}")
def material(subject_id: str, material_id: str):
    subject_or_404(subject_id)
    with _in_words():
        s = store.material_summary(subject_id, material_id)
        original = store.original_file(subject_id, s)
        return {**{k: v for k, v in s.items() if k != "source"}, **_item(subject_id, s), "outline": s["outline"],
                "original": original is not None, "as_printed": store.original_pdf(subject_id, s) is not None}


@router.patch("/materials/{material_id}")
def describe_material(subject_id: str, material_id: str, body: Described):
    """What the learner says of a material. Only the fields that are sent change; null takes one away."""
    club = store.is_discussion(subject_or_404(subject_id))
    said = {k: v for k, v in body.model_dump().items() if k in body.model_fields_set}
    with _in_words():
        old = store.material_summary(subject_id, material_id)
        pages = old["page_count"]
        if said.get("role") is not None and said["role"] not in ROLES:
            raise HTTPException(400, f"What a file is can be: {', '.join(ROLES)}.")
        if "title" in said:
            said["title"] = " ".join((said["title"] or "").split()) or None
            if store.free_title(subject_id, {**old, "title": said["title"]}) != said["title"]:
                raise NotNow("Another file is called that already. The tutor couldn't tell them apart.")
        if said.get("position"):
            if said["position"]["page"] > pages:
                raise NotNow(f"This file has {pages} pages.")
            said["position"]["on"] = store.study_date().isoformat()
        if said.get("outline"):
            if any(e["p"] > pages for e in said["outline"]):
                raise NotNow(f"This file has {pages} pages.")
            said["outline"].sort(key=lambda e: e["p"])
        new = ingest.describe(subject_id, material_id, said)
        return {**_item(subject_id, new), "outline": new["outline"], "told": announce(subject_id, *_news(old, new, club))}


_IS = {"textbook": "the textbook", "questions": "practice questions", "answers": "answers to practice questions",
       "questions+answers": "practice questions with their answers", "notes": "notes", "slides": "slides",
       "reading": "the book you two are reading"}


def _news(old: dict, new: dict, club: bool) -> list[str]:
    """What the tutor should know of what the learner has said of a material. club: it belongs to a book club."""
    was, called, out = short_name(old), short_name(new), []
    if was != called:
        out.append(f'"{was}" in the materials is called "{called}" from now on.')
    if new["role"] != old["role"] and new["role"] in _IS:
        out.append(f'"{called}" in the materials is {_IS[new["role"]]}.' + (
            " Don't show an answer before the learner has given theirs." if "answers" in new["role"] else ""))
    if new["position"] and new["position"] != old["position"]:
        # (In a course, what comes next is there to be taught.)
        gives_away = search.reading_positions([new], club) != [None]
        out.append(f'The learner has read "{called}" up to page {new["position"]["page"]}.' + (
            " Don't quote or hint at anything after it unless they ask." if gives_away else ""))
    if new["outline"] != old["outline"]:
        out.append(f'The learner has put the contents of "{called}" in the materials right.')
    return out


@router.delete("/materials/{material_id}")
def remove_material(subject_id: str, material_id: str):
    """Move a material to the bin, from where it can be put back for a month."""
    subject_or_404(subject_id)
    with _in_words():
        return {"bin_id": intake.remove(subject_id, material_id)}


# ---------------------------------------------------------------------------
# Looking inside a material
# ---------------------------------------------------------------------------

_looked_at: tuple = (None, {})  # the record whose pages were last asked for: turning the pages of a book reads it once


def _record(subject_id: str, material_id: str) -> dict:
    global _looked_at
    path = store.material_path(subject_id, material_id)
    key = (str(path), path.stat().st_mtime_ns, path.stat().st_size)
    kept, record = _looked_at
    if kept != key:
        record = store.load_material_record(path)
        _looked_at = (key, record)
    return record


# A page as it is printed may be shown in a frame on the app's own pages, as nothing else of the app may be anywhere. It
# can be licensed course material, so nothing between here and the browser may keep a copy.
_PRINTED = {"Content-Security-Policy": "frame-ancestors 'self'", "Cache-Control": "private, max-age=600"}


@router.get("/materials/{material_id}/pages/{number}.pdf")
def printed_page(subject_id: str, material_id: str, number: int):
    """One page of a PDF as it is printed, alone."""
    subject_or_404(subject_id)
    with _in_words():
        s = store.material_summary(subject_id, material_id)
        path = store.original_pdf(subject_id, s)
        if path is None:
            raise HTTPException(404, "The app has no PDF to show this page from.")
        if not 1 <= number <= s["page_count"]:
            raise HTTPException(404, f"This file has {s['page_count']} pages.")
        return Response(pdf_pages(path, [number]), media_type="application/pdf", headers=_PRINTED)


@router.get("/materials/{material_id}/pages/{number}")
def page(subject_id: str, material_id: str, number: int):
    """One page as the tutor reads it: its text, and, where it has a table of figures, the same with the columns kept in
    line. picture: it shows something that Claude could write out. by_claude: Claude did."""
    subject_or_404(subject_id)
    with _in_words():
        r = _record(subject_id, material_id)
        if not 1 <= number <= r["page_count"]:
            raise HTTPException(404, f"This file has {r['page_count']} pages.")
        return {"page": number, "pages": r["page_count"], "printed": r["printed"][number - 1] if r["printed"] else None,
                "label": r["labels"][number - 1], "text": r["pages"][number - 1],
                "table": (r.get("tables") or {}).get(str(number)), "picture": number in (r["pictures"] or ()),
                "damaged": number in r["damaged"], "odd": number in r["odd"],
                "by_claude": number in (r.get("read_by") or {}).get("pages", ())}


@router.get("/materials/{material_id}/find")
def find(subject_id: str, material_id: str, q: str = Query("", max_length=300)):
    """Where in a file these words stand, page by page. marks: their places in the page's text as `page` gives it (in its
    table, where it has one), counted in characters. (The tutor's search, which looks for the best pages, is above.)"""
    subject_or_404(subject_id)
    with _in_words():
        r = _record(subject_id, material_id)
        return {"q": q, **find_words(r["pages"], q, r.get("tables"))}


WHOLE_BYTES = 30 * 2**20  # Cloud Run passes on no more than 32 MB of an answer that says how long it is


def _pieces(path: Path) -> Iterator[bytes]:
    with path.open("rb") as f:
        while piece := f.read(2**20):
            yield piece


@router.get("/materials/{material_id}/original")
def original(subject_id: str, material_id: str):
    """The file itself, to save. Never shown in place: a web page among them would run as one of the app's own."""
    subject_or_404(subject_id)
    with _in_words():
        s = store.material_summary(subject_id, material_id)
        path = store.original_file(subject_id, s)
        if path is None:
            raise HTTPException(404, "The app has no copy of this file.")
        whole = FileResponse(path, media_type="application/octet-stream", filename=Path(s["name"]).stem + path.suffix,
                             headers={"Cache-Control": "private, no-store"})
        if path.stat().st_size <= WHOLE_BYTES:
            return whole
        return StreamingResponse(_pieces(path), headers={k: v for k, v in whole.headers.items() if k != "accept-ranges"})


# ---------------------------------------------------------------------------
# Adding files (see intake.py)
# ---------------------------------------------------------------------------


def _answer(job: dict) -> dict:
    """A job, or, where the learner has to decide something first, a 409 that says what."""
    if job["state"] == "asking" or job.get("code") == "same_content":
        raise HTTPException(409, {"code": job["code"], "message": job["error"], "existing": job["existing"],
                                  "choices": job.get("choices", []), "job": job})
    return job


@router.post("/materials")
def add_material(subject_id: str, file: UploadFile = File(...), replace: str | None = None, keep_both: bool = False):
    """Add one file. Answers with the job of reading it in; or 409 if another file has its name (replace it, or keep both?
    POST jobs/{id}/answer says which, without sending the file again), or if this very file is there already."""
    subject_or_404(subject_id)
    with _in_words():
        name = (file.filename or "").replace("%22", '"')  # (how a browser writes a quotation mark in a form)
        return _answer(intake.receive(subject_id, name, file.file, replace, keep_both))


class NewUpload(Sent):
    name: str = Field(max_length=1000)
    size: int = Field(ge=0)
    sha256: str | None = Field(None, pattern=r"^[0-9a-fA-F]{64}$")
    replace: str | None = None
    keep_both: bool = False


def _job(subject_id: str, job_id: str, *states: str) -> dict:
    """A job by its id, which comes from outside, provided it is in one of these states."""
    open_jobs(subject_id)
    job = jobs.get(job_id)
    if job is None or job["subject_id"] != subject_id:
        raise HTTPException(404, "That file isn't waiting for anything any more.")
    if states and job["state"] not in states:
        raise HTTPException(409, "That can't be done with this file now. Look at the list again.")
    return job


@router.post("/materials/uploads")
def begin_upload(subject_id: str, body: NewUpload):
    """Begin sending a file in pieces of piece_bytes. `have` lists the pieces (counted from 0) that are here already, from
    an earlier try with the same file."""
    subject_or_404(subject_id)
    with _in_words():
        job = intake.begin(subject_id, body.name, body.size, body.sha256, body.replace, body.keep_both)
        return {"upload_id": job["id"], "piece_bytes": intake.PIECE_BYTES, "pieces": job["pieces"], "have": job["have"]}


@router.put("/materials/uploads/{upload_id}/{number}")
async def send_piece(subject_id: str, upload_id: str, number: int, request: Request):
    """One piece of a file: the request's body is nothing else."""
    data = bytearray()
    async for part in request.stream():
        data += part
        if len(data) > intake.PIECE_BYTES:
            raise HTTPException(413, f"A piece has {intake.PIECE_BYTES} bytes at most.")

    def keep() -> dict:
        with _in_words():
            return {"have": intake.take_piece(_job(subject_id, upload_id, "uploading"), number, data)["have"]}
    return await asyncio.to_thread(keep)


@router.post("/materials/uploads/{upload_id}/finish")
def finish_upload(subject_id: str, upload_id: str):
    """All pieces are sent. Answers as POST materials does."""
    with _in_words():
        job = _job(subject_id, upload_id)
        # (Asked a second time, because the first answer was lost on the way.)
        return _answer(intake.finish(job) if job["state"] == "uploading" else intake.shown(job))


@router.post("/materials/{material_id}/read-again")
def read_material_again(subject_id: str, material_id: str):
    """Read a material's own file again: free, and pages Claude has read stay as they are."""
    subject_or_404(subject_id)
    with _in_words():
        return intake.read_again(subject_id, material_id)


# ---------------------------------------------------------------------------
# Files on their way
# ---------------------------------------------------------------------------


class Pages(Sent):
    pages: list[int] | None = Field(None, max_length=5000)


class Password(Sent):
    password: str = Field(min_length=1, max_length=500)


class Answer(Sent):
    choice: str = Field(pattern="^(replace|keep_both)$")


@router.post("/materials/{material_id}/read-pages")
async def read_pages(subject_id: str, material_id: str, body: Pages):
    """Have Claude read these pages of a PDF. The learner has seen what that costs, and pressed the button."""
    def ask() -> dict:
        subject_or_404(subject_id)
        with _in_words():
            return intake.start(intake.ask_claude(subject_id, material_id, body.pages or []))
    job = await asyncio.to_thread(ask)
    intake.go(job)
    return intake.shown(job)


@router.post("/jobs/{job_id}/read")
async def read_with_claude(subject_id: str, job_id: str, body: Pages | None = None):
    """Have Claude read the pages a job offers, or carry on with them. The learner has seen what that costs, and pressed
    the button. pages: only these of them."""
    def ask() -> dict:
        with _in_words():
            return intake.start(_job(subject_id, job_id, "scan", "paused"), body.pages if body else None)
    job = await asyncio.to_thread(ask)
    intake.go(job)
    return intake.shown(job)


@router.post("/jobs/{job_id}/pause")
async def pause(subject_id: str, job_id: str):
    """Stop Claude's reading after the pages it is on, which are kept."""
    job = await asyncio.to_thread(_job, subject_id, job_id, "reading_scan")
    job["stop"] = True
    return intake.shown(job)


@router.post("/jobs/{job_id}/retry")
def retry(subject_id: str, job_id: str):
    """Try once more to read a file that couldn't be read."""
    with _in_words():
        return intake.retry(_job(subject_id, job_id, "failed"))


@router.post("/jobs/{job_id}/password")
def unlock(subject_id: str, job_id: str, body: Password):
    """Open a locked PDF. The password is kept nowhere; the app keeps a copy of the file that opens without it."""
    with _in_words():
        return intake.retry(_job(subject_id, job_id, "failed"), body.password)


@router.post("/jobs/{job_id}/answer")
def answer(subject_id: str, job_id: str, body: Answer):
    """Whether a file replaces the one of the same name, or both are kept."""
    with _in_words():
        return intake.answer(_job(subject_id, job_id, "asking"), body.choice)


@router.delete("/jobs/{job_id}")
def call_off(subject_id: str, job_id: str):
    """Take a file off the list: stop reading it, turn an offer down, or put a failure away."""
    with _in_words():
        intake.call_off(_job(subject_id, job_id))
    return {"ok": True}


# ---------------------------------------------------------------------------
# The bin
# ---------------------------------------------------------------------------


@router.post("/bin/{bin_id}/restore")
def restore(subject_id: str, bin_id: str):
    subject_or_404(subject_id)
    with _in_words():
        made = intake.restore(subject_id, bin_id)
        return {**_item(subject_id, made), "told": announce(subject_id, intake.put_back(made))}


@router.delete("/bin/{bin_id}")
def erase(subject_id: str, bin_id: str):
    """Erase a removed material for good."""
    subject_or_404(subject_id)
    with _in_words():
        bin.erase(subject_id, bin_id)
    return {"ok": True}
