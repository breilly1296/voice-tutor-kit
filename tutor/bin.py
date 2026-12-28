"""The bin: materials that were removed, or that a newer version took the place of, kept for a month.

<subject>/bin/<time>-<material id>/
    bin.json     what it was called, when and why it came here, its size, what Claude's reading of it had cost
    record.json  its record, as it was
    original.pdf the app's copy of its file (with its own ending), if the app had one
"""

from __future__ import annotations

import os
import re
import shutil
from datetime import date, datetime, timedelta
from pathlib import Path

from . import pdf, store
from .log import log
from .materials import short_name

KEPT_DAYS = 30
_BIN_ID = re.compile(r"\d{8}-\d{6}-[a-z0-9-]+")
_entries: dict[str, dict] = {}  # folder -> what its bin.json says, which never changes


def _root(subject_id: str) -> Path:
    return store.subject_dir(subject_id) / "bin"


def _folder(subject_id: str, bin_id: str) -> Path:
    """An entry's folder. The id comes from outside: KeyError if there is no such entry."""
    folder = _root(subject_id) / bin_id
    if not _BIN_ID.fullmatch(bin_id or "") or not (folder / "record.json").exists():
        raise KeyError(bin_id)
    return folder


def put(subject_id: str, material_id: str, why: str = "removed") -> str:
    """Move a material to the bin: its record and the app's copy of its file. why: "removed", or "replaced" by a newer
    version. Returns the entry's id; KeyError if there is no such material.

    Nothing is taken away before its copy is there: on the hosted app moving a file is copying it, and either half of
    that can fail."""
    with store.materials_lock:
        path = store.material_path(subject_id, material_id)
        record = store.load_material_record(path) or {}  # (of a damaged one nothing is known, not even its original)
        now, n = datetime.now(), 1
        folder = _root(subject_id) / f"{now:%Y%m%d-%H%M%S}-{material_id}"
        while folder.exists():
            n += 1
            folder = _root(subject_id) / f"{now:%Y%m%d-%H%M%S}-{material_id}-{n}"
        original = store.own_original(subject_id, record)
        folder.mkdir(parents=True)
        store._write(folder / "bin.json", {
            "id": folder.name, "material": material_id, "name": record.get("name") or f"{material_id}.json",
            "title": record.get("title"), "why": why, "removed": now.isoformat(timespec="microseconds"),
            "pages": record.get("page_count") or 0, "digest": record.get("digest"),
            "bytes": record.get("bytes") or (original.stat().st_size if original else 0),
            "cost": (record.get("read_by") or {}).get("cost"),
        })
        shutil.copyfile(path, folder / "record.json")
        if original is not None:
            pdf.let_go()  # Windows doesn't move a file that is open
            # Two materials can share one original (the same file added twice, before adding it again replaced the
            # first): the other one keeps it.
            shared = any(store.own_original(subject_id, s) == original
                         for s in store.material_summaries(subject_id) if s["id"] != material_id)
            try:
                move, dest = shutil.copyfile if shared else os.replace, folder / f"original{original.suffix}"
                store._patiently(lambda: move(original, dest), original)
            except OSError as e:
                log.warning(f"The original of {material_id} stays in uploads: it couldn't be moved ({type(e).__name__}).")
        store._patiently(path.unlink, path)
        return folder.name


def entries(subject_id: str) -> list[dict]:
    """What is in a subject's bin, the last to come first, each with the day it is erased (`until`)."""
    root, out = _root(subject_id), []
    for folder in root.iterdir() if root.exists() else ():
        if (known := _entries.get(str(folder))) is None:
            try:
                _folder(subject_id, folder.name)
                known = store._read(folder / "bin.json", None)
                until = datetime.fromisoformat(known["removed"]) + timedelta(days=KEPT_DAYS)
            except (store.DamagedFile, KeyError, TypeError, ValueError):  # half made when the server stopped, or damaged
                continue
            known = _entries[str(folder)] = {**known, "id": folder.name, "until": until.date().isoformat()}
        out.append(dict(known))
    return sorted(out, key=lambda e: e["removed"], reverse=True)  # (a folder's name has only the second)


def _original(folder: Path) -> Path | None:
    return next(folder.glob("original.*"), None)


def restore(subject_id: str, bin_id: str) -> dict:
    """Put a material back as it was, and return its summary. One that a newer version had replaced changes places with
    it. KeyError if it is no longer in the bin."""
    with store.materials_lock:
        folder = _folder(subject_id, bin_id)
        record = store._read(folder / "record.json", None) or {}
        entry = store._read(folder / "bin.json", None) or {}
        material_id = record.get("id") or entry.get("material") or ""
        if not re.fullmatch(r"[a-z0-9-]+", material_id):  # (an imported subject can say anything here: it becomes a file's name)
            raise KeyError(bin_id)
        if (store.materials_dir(subject_id) / f"{material_id}.json").exists():
            if entry.get("why") == "replaced":
                put(subject_id, material_id, "replaced")
            else:  # its id has gone to another file since
                material_id = store.new_material_id(subject_id, record.get("name") or material_id)
        original = _original(folder)
        if original is not None:
            name = store.new_original(subject_id, material_id, original.suffix)
            shutil.copyfile(original, store.uploads_dir(subject_id) / name)
            record.update(original=name, source=str(store.uploads_dir(subject_id) / name))
        record["id"] = material_id
        record["title"] = store.free_title(subject_id, record)
        store.save_material_record(subject_id, record)
        erase(subject_id, bin_id)
        return store.material_summary(subject_id, material_id)


def erase(subject_id: str, bin_id: str) -> None:
    """Erase something in the bin for good. KeyError if it isn't there."""
    folder = _folder(subject_id, bin_id)
    shutil.rmtree(folder)
    _entries.pop(str(folder), None)


def holding(subject_id: str, digest: str, size: int) -> str | None:
    """The entry that has this very file, if one was removed (and not replaced): adding it again puts it back."""
    for entry in entries(subject_id):
        if entry["why"] == "removed" and entry["bytes"] == size:
            original = _original(_root(subject_id) / entry["id"])
            if digest == (entry["digest"] or (original and store.file_digest(original))):
                return entry["id"]
    return None


def clear_old(subject_id: str) -> None:
    """Erase what has been in the bin for its month."""
    for entry in entries(subject_id):
        if entry["until"] < date.today().isoformat():
            erase(subject_id, entry["id"])


def forget(subject_id: str) -> None:
    """Drop what is remembered of a subject's bin. (It was deleted, its folder with it: a new one may take its name.)"""
    root = str(store.subjects_root() / subject_id / "bin")
    for folder in [f for f in _entries if f.startswith(root)]:
        del _entries[folder]
