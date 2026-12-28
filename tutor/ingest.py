"""Making materials of files that have been read, and importing an existing topic tracker."""

from __future__ import annotations

import contextlib
import csv
import io
import itertools
import os
import time
from datetime import datetime
from pathlib import Path

from . import bin, kinds, pdf, search, store
from .kinds import Unreadable
from .materials import READER, build_record, rebuild, with_outline
from .text import DAMAGED, decode, has_text, plain


class ScannedPdf(ValueError):
    """A PDF that is pictures of pages, with no text to speak of. The app can't read those itself; Claude can, page by
    page, if the learner asks for it (see reader.py). `pages` is how many are left to read."""

    def __init__(self, name: str, pages: int):
        super().__init__(f"{name} is a scan: {pages} page{'s' if pages != 1 else ''} of pictures, with no text to search.")
        self.pages = pages


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _is_scan(record: dict) -> bool:
    """Whether a PDF is pictures of pages: at least four in five of them, and no more on the others than a cover sheet
    would say."""
    others = (text for n, text in enumerate(record["pages"], start=1) if n not in record["pictures"])
    return len(record["pictures"]) >= 0.8 * record["page_count"] and sum(len(text.split()) for text in others) < 200


def read_record(subject_id: str, name: str, got: dict, digest: str, size: int) -> tuple[dict, bool]:
    """(the record of a file that has just been read, whether it is a scan). got is what kinds.gather gives.

    The record isn't saved yet, and has no id. Pages of the very same file that Claude has read before are in it as
    Claude read them, since they were paid for. Raises Unreadable if there is nothing in the file to use."""
    got = dict(got)
    pages = got.pop("pages")
    if got["kind"] != "pdf" and not any(map(str.strip, pages)):
        may_help = "" if got["kind"] in ("text", "table") else " If it is made of pictures, save it as a PDF and add that."
        raise Unreadable("empty", f"There is no text in this file.{may_help}")
    if got["kind"] == "pdf" and not any(map(has_text, pages)):
        if len(got["damaged"]) == len(pages):
            raise Unreadable("damaged", DAMAGED)
        # Pages with no text, and nothing to see on them that the app knows of: Claude may still make something of them.
        got["pictures"] = got["pictures"] or [n for n in range(1, len(pages) + 1) if n not in got["damaged"]]
    record = build_record("", name, pages, **got)
    now = _now()
    record.update(bytes=size, digest=digest, added=now, read_at=now)
    scan = record["kind"] == "pdf" and _is_scan(record)
    texts, read_by = _read_before(subject_id, digest)
    if texts:
        record = {**_with_texts(record, texts), "read_by": read_by}
    return record, scan


def add(subject_id: str, record: dict, file: Path, own: bool = True, instead_of: str | None = None) -> dict:
    """Make a material of a file that has been read (`record`, from read_record), and return its summary, with
    replaced: whether it took the place of another.

    own: the file is the app's own copy, and becomes the material's original; if not, it stays where the learner keeps
    it. instead_of: the material whose place it takes: that one goes to the bin. The same file read again takes its own
    old place, and what the learner had said of it stays.
    """
    with store.materials_lock:
        known = {s["id"]: s for s in store.material_summaries(subject_id)}
        old = known.get(instead_of or "") or next((s for s in known.values() if s["digest"] == record["digest"]), None)
        same = old is not None and old["digest"] == record["digest"]
        original = store.own_original(subject_id, old) if same and own else None
        record["id"] = old["id"] if old else store.new_material_id(subject_id, record["name"])
        if old:
            record.update(title=old["title"] or record["title"], role=old["role"])
            if (old["position"] or {"page": 10**9})["page"] <= record["page_count"]:
                record["position"] = old["position"]
        if same:
            record.update({k: old[k] for k in ("added", "unlocked", "before") if old.get(k)})
            if old["outline_from"] == "learner":
                record = with_outline(record, old["outline"])
        elif old:
            bin.put(subject_id, old["id"], "replaced")
            record["before"] = [*old.get("before", ()), old["digest"]]  # the versions there were: see attachments.not_kept
        if own and original is None:
            # A PDF is known by its ending wherever its pages are shown, whatever the file itself was called.
            ending = ".pdf" if record["kind"] == "pdf" else file.suffix
            original = store.uploads_dir(subject_id) / store.new_original(subject_id, record["id"], ending)
        record.update(original=original.name if own else None, source=str(original if own else file))
        if not old and record["title"] != store.free_title(subject_id, record):
            record["title"] = None  # the parts of a book can all say the same of themselves: their files' names tell more
        record["title"] = store.free_title(subject_id, record)
        store.save_material_record(subject_id, record)
        # The file comes last: until it has moved, whatever stops this leaves it to be read in again.
        if own and file != original:
            pdf.let_go()  # Windows doesn't write over a file that is open
            store._patiently(lambda: os.replace(file, original), original)
        _partial_path(subject_id, record["digest"]).unlink(missing_ok=True)
        return {**store.material_summary(subject_id, record["id"]), "replaced": old is not None}


def ingest_file(subject_id: str, path: Path) -> dict:
    """Read a file and make a material of it, all in this process: slow for a big PDF. For the command line, which adds
    files where they are; what is added in the browser goes through intake.py.

    Adding the same file again (the same name, from the same place: a newer copy of a book, say) replaces what was read
    from it before, instead of sitting beside it and turning up twice in every search. A ValueError says, in words for
    the learner, why a file can't be used; a ScannedPdf is the one of those that Claude can do something about.
    """
    record, scan = _read_here(subject_id, path, path.name)
    if scan and record["pictures"]:
        raise ScannedPdf(path.name, len(record["pictures"]))
    return _add_in_place(subject_id, record, path)


def _read_here(subject_id: str, path: Path, name: str) -> tuple[dict, bool]:
    return read_record(subject_id, name, kinds.gather(kinds.read(path, name)), store.file_digest(path), path.stat().st_size)


def _add_in_place(subject_id: str, record: dict, path: Path) -> dict:
    return add(subject_id, record, path, own=False, instead_of=store.material_from(subject_id, record["name"], str(path)))


def add_scan(subject_id: str, path: Path, name: str) -> dict:
    """Make a material of a scan as it is, pictures without text, for Claude to read (reader.read_into)."""
    return _add_in_place(subject_id, _read_here(subject_id, path, name)[0], path)


def read_again(subject_id: str, material_id: str, file: Path, got: dict) -> dict:
    """Put a new reading (`got`) of a material's own file in its place. What the learner has said of the material stays,
    and so do the pages Claude has read."""
    old = store.material_summary(subject_id, material_id)
    own = store.own_original(subject_id, old) is not None
    # The app's copy of a PDF that had a password isn't the file that was added: that one's fingerprint is on record.
    digest, size = old["digest"] if own else None, old["bytes"] if own else None
    if not digest or not size:
        digest, size = store.file_digest(file), file.stat().st_size
        if not old["digest"]:  # an earlier version of the app read it, and kept none
            _change(subject_id, material_id, lambda record: {**record, "digest": digest, "bytes": size})
    record, _ = read_record(subject_id, old["name"], got, digest, size)
    return add(subject_id, record, file, own=own, instead_of=material_id)


# ---------------------------------------------------------------------------
# Changes to a material that is there already
# ---------------------------------------------------------------------------


def describe(subject_id: str, material_id: str, said: dict) -> dict:
    """Keep what the learner says of a material, and return its summary: `title` (what to call it), `role` (what it is),
    `position` ({page, on}: how far they have read), `outline` (what is where in it; an empty one is worked out again)."""
    def change(record: dict) -> dict:
        record = {**record, **{k: said[k] for k in ("title", "role", "position") if k in said}}
        return with_outline(record, said["outline"]) if "outline" in said else record
    new = _change(subject_id, material_id, change)
    if said.get("position"):  # "canto 3, not 5": in a book of several files, a place in a later one no longer holds
        for later in search.later_files(store.material_summaries(subject_id), new):
            if later.get("position"):
                _change(subject_id, later["id"], lambda record: {**record, "position": None})
    return new


def _change(subject_id: str, material_id: str, change) -> dict:
    """Rewrite a material's record as change(record) gives it, and return its summary. KeyError if it has gone."""
    with store.materials_lock:
        record = change(store.load_material_record(store.material_path(subject_id, material_id)))
        store.save_material_record(subject_id, record)
        return store.material_summary(subject_id, material_id)


def renew(subject_id: str, material_id: str) -> None:
    """Write a record down as this version of the app knows it (see materials.upgrade), so that it isn't worked out again
    after every start; with the fingerprint of its file, if the version that read it kept none."""
    summary, known = store.material_summary(subject_id, material_id), {}
    file = None if summary["digest"] else store.original_file(subject_id, summary)
    if file:
        with contextlib.suppress(OSError):  # (then it is known by its name alone)
            known = {"digest": store.file_digest(file), "bytes": file.stat().st_size}
    _change(subject_id, material_id, lambda record: {**record, **known})


def _with_texts(record: dict, texts: dict[int, str]) -> dict:
    """A record with Claude's reading of some of its pages in place of what the app could make of them."""
    pages = [texts.get(n, text) for n, text in enumerate(record["pages"], start=1)]
    return rebuild(record, pages, tables={n: t for n, t in (record.get("tables") or {}).items() if int(n) not in texts},
                   pictures=[n for n in record["pictures"] or () if n not in texts],
                   damaged=[n for n in record["damaged"] if n not in texts])


def put_texts(subject_id: str, material_id: str, texts: dict[int, str], model: str, cost: float) -> dict:
    """Put Claude's reading of some pages in a material's record, with what it cost. Every page has been paid for, so
    this is done as they come in: whatever stops the rest, these stay read."""
    def change(record: dict) -> dict:
        before = record.get("read_by") or {}
        return {**_with_texts(record, texts), "read_by": {
            "model": model, "pages": sorted({*before.get("pages", ()), *texts}),
            "cost": round((before.get("cost") or 0) + cost, 4), "on": _now()[:10]}}
    return _change(subject_id, material_id, change)


def look_over(subject_id: str, material_id: str, seen: dict) -> dict:
    """Add to the record of a PDF that an earlier version of the app read what that one never looked for (`seen`: see
    pdf.look): its bookmarks, the numbers printed on its pages, and which pages are pictures."""
    def change(record: dict) -> dict:
        known = {k: seen[k] for k in ("outline", "outline_from", "printed") if seen.get(k)}
        looked = {**rebuild(record, pictures=seen["pictures"], **known), "reader": READER}
        return with_outline(looked, record["outline"]) if record["outline_from"] == "learner" else looked
    return _change(subject_id, material_id, change)


# ---------------------------------------------------------------------------
# A scan the version of the app before this one left half read by Claude: the pages were kept beside the uploads, under
# the file's fingerprint. (Now each goes straight into the material's record: see put_texts.)
# ---------------------------------------------------------------------------

PARTIAL_KEPT_S = 30 * 86400


def _partial_path(subject_id: str, digest: str) -> Path:
    return store.uploads_dir(subject_id) / f".read-{digest}.json"


def _read_before(subject_id: str, digest: str) -> tuple[dict[int, str], dict | None]:
    """(the pages of this very file that Claude has read before, what a record says of that)."""
    for s in store.material_summaries(subject_id):
        if s["digest"] == digest and s.get("read_by"):
            pages = store.load_material_record(store.material_path(subject_id, s["id"]))["pages"]
            return {n: pages[n - 1] for n in s["read_by"]["pages"]}, s["read_by"]
    try:
        saved = store._read(_partial_path(subject_id, digest), None) or {}
    except store.DamagedFile:
        saved = {}
    texts = {int(n): str(text) for n, text in (saved.get("pages") or {}).items() if str(n).isdigit()}
    return texts, {"model": None, "pages": sorted(texts), "cost": round(float(saved.get("spent") or 0), 4)} if texts else None


def clear_old_partials(subject_id: str) -> None:
    for path in store.uploads_dir(subject_id).glob(".read-*.json"):
        if time.time() - path.stat().st_mtime > PARTIAL_KEPT_S:
            path.unlink(missing_ok=True)


# ---------------------------------------------------------------------------
# A topic tracker
# ---------------------------------------------------------------------------

_COLUMNS = {
    "section": ("section", "part", "unit"),
    "module": ("module", "chapter", "lesson"),
    "topic": ("topic", "objective", "skill"),
    "status": ("status",),
    "note": ("notes", "note", "evidence"),
}


def _header_map(row) -> dict[str, int] | None:
    cells = [str(c or "").strip().lower() for c in row]
    found = {}
    for key, names in _COLUMNS.items():
        for i, c in enumerate(cells):
            if c in names:
                found[key] = i
                break
    return found if {"module", "topic"} <= found.keys() else None


def read_tracker(path: Path) -> list[dict]:
    """Read topic rows from an .xlsx or .csv tracker with Module and Topic columns (Section/Status/Notes optional).
    ValueError says in words why one can't be used."""
    if path.suffix.lower() not in (".xlsx", ".csv"):
        raise ValueError("Use an .xlsx or .csv file with Module and Topic columns.")
    try:
        if path.suffix.lower() == ".xlsx":
            with kinds.sheets(path) as sheets:
                rows = [row for _, found in sheets[:1] for row in itertools.islice(found, kinds.MAX_ROWS)]
        else:
            text = plain(decode(path.read_bytes())[0])
            rows = list(csv.reader(io.StringIO(text), delimiter=kinds.separator(text)))
    except (Unreadable, csv.Error) as e:
        why = str(e) if isinstance(e, Unreadable) else "It isn't a table with commas, semicolons or tabs between its columns."
        raise ValueError(f"{path.name}: {why}") from None

    out, cols = [], None
    for row in rows:
        if cols is None:
            cols = _header_map(row)
            continue
        get = lambda k: (str(row[cols[k]]).strip() if k in cols and cols[k] < len(row) and row[cols[k]] is not None else "")
        if get("topic") and get("module"):
            out.append({k: get(k) for k in _COLUMNS})
    if cols is None:
        raise ValueError("No header row with Module and Topic columns was found.")
    return out
