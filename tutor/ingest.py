"""Adding study materials and importing an existing topic tracker."""

from __future__ import annotations

import csv
import hashlib
import time
from pathlib import Path

from pypdf.errors import PyPdfError

from . import store
from .materials import SUPPORTED, build_record, read_file


class ScannedPdf(ValueError):
    """A PDF that has pages but no text in any of them: pictures of pages. The app can't read those itself;
    Claude can, page by page, if the learner asks for it (see reader.py). `pages` is how many there are."""

    def __init__(self, name: str, pages: int):
        super().__init__(f"{name}: no text could be extracted. It is a scan ({pages} pages of pictures).")
        self.pages = pages


def ingest_file(subject_id: str, path: Path, display_name: str | None = None, stored_as: Path | None = None) -> dict:
    """Extract a file's pages and save them as a material of the subject. Slow for big PDFs.

    Adding the same file again (the same name, from the same place: a newer copy of a book, or a second
    click) replaces what was read from it before, instead of sitting beside it and turning up twice in
    every search. A ValueError says, in words for the learner, why a file can't be used; a ScannedPdf is the
    one of those that Claude can do something about.
    stored_as: where the original will be kept, when that isn't where it is being read from.
    """
    name = display_name or path.name
    if path.suffix.lower() not in SUPPORTED:
        raise ValueError(f"{name}: unsupported type (use PDF, TXT or MD)")
    try:
        pages, tables = read_file(path)
    except PyPdfError as e:
        raise ValueError(f"{name}: the PDF couldn't be read ({type(e).__name__}). Is it damaged, or protected "
                         "with a password?") from e
    if not any(p.strip() for p in pages):
        if path.suffix.lower() == ".pdf" and pages:
            raise ScannedPdf(name, len(pages))
        raise ValueError(f"{name}: there is no text in this file")
    return save_pages(subject_id, name, pages, stored_as or path, tables=tables)


def save_pages(subject_id: str, name: str, pages: list[str], source: Path, tables: dict[str, str] | None = None,
               read_by: dict | None = None) -> dict:
    """Save a file's pages as a material of the subject, in place of what was read from that file before.
    read_by: set when the text isn't the file's own but Claude's reading of its scanned pages."""
    record = build_record("", name, pages, tables)
    record["source"] = str(source)
    if read_by:
        record["read_by"] = read_by
    with store.materials_lock:  # the same file read in twice at once must not become two materials
        existing = store.material_from(subject_id, name, record["source"])
        record["id"] = existing or store.new_material_id(subject_id, name)
        store.save_material_record(subject_id, record)
    return {**{k: record[k] for k in ("id", "name", "page_count")}, "replaced": bool(existing)}


# ---------------------------------------------------------------------------
# A scanned file part-way through being read by Claude. Every page read has been paid for, so the pages are
# kept beside the subject's uploads as they come back, under the file's own fingerprint: if the reading
# stops (an error, a restart, the learner), adding the same file again carries on where it left off.
# ---------------------------------------------------------------------------

PARTIAL_KEPT_S = 30 * 86400  # an unfinished reading nobody came back to is cleared after this long


def file_digest(path: Path) -> str:
    """A fingerprint of a file's content."""
    h = hashlib.sha1()
    with path.open("rb") as f:
        for piece in iter(lambda: f.read(1024 * 1024), b""):
            h.update(piece)
    return h.hexdigest()[:20]


def _partial_path(subject_id: str, digest: str) -> Path:
    return store.uploads_dir(subject_id) / f".read-{digest}.json"


def load_partial(subject_id: str, digest: str) -> tuple[dict[int, str], float]:
    """(the pages of this file Claude has read so far, by page number; what reading them cost)."""
    try:
        saved = store._read(_partial_path(subject_id, digest), None) or {}
    except store.DamagedFile:
        saved = {}
    pages = {int(n): str(text) for n, text in (saved.get("pages") or {}).items() if str(n).isdigit()}
    return pages, float(saved.get("spent") or 0.0)


def save_partial(subject_id: str, digest: str, pages: dict[int, str], spent: float) -> None:
    store._write(_partial_path(subject_id, digest), {"pages": {str(n): text for n, text in sorted(pages.items())},
                                                     "spent": round(spent, 6)})


def drop_partial(subject_id: str, digest: str) -> None:
    _partial_path(subject_id, digest).unlink(missing_ok=True)


def clear_old_partials(subject_id: str) -> None:
    for path in store.uploads_dir(subject_id).glob(".read-*.json"):
        try:
            if time.time() - path.stat().st_mtime > PARTIAL_KEPT_S:
                path.unlink()
        except OSError:
            pass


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
    """Read topic rows from an .xlsx or .csv tracker with Module and Topic columns (Section/Status/Notes optional)."""
    if path.suffix.lower() == ".xlsx":
        from openpyxl import load_workbook

        wb = load_workbook(path, read_only=True, data_only=True)
        try:
            rows = [r for ws in wb.worksheets[:1] for r in ws.iter_rows(values_only=True)]
        finally:
            # A read-only workbook keeps its file open until closed. Left open, Windows can't delete the file
            # (the server reads an upload from a temporary folder it then removes).
            wb.close()
    elif path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8-sig") as f:
            rows = list(csv.reader(f))
    else:
        raise ValueError("Use an .xlsx or .csv file with Module and Topic columns.")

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
