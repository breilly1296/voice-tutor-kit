"""On-disk storage: subjects, their materials and the learner's progress.

data/subjects/<subject-id>/
    subject.json        name, description and style ("discussion" for a book club; otherwise a course)
    progress.json       topics with statuses, "where we left off", session log
    ideas.json          a book club's writing ideas, drawn from its conversations
    materials/<id>.json extracted pages of each uploaded file
    uploads/            the original files
    sessions/<id>.jsonl transcript of each tutoring session
"""

from __future__ import annotations

import json
import os
import re
import shutil
import threading
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config
from .config import DATA_DIR
from .log import log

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
# The other kinds (tutor/kinds.py) are each run by instructions of their own, and keep the tracker: practice
# in a language, practice for an interview, the learner teaching a topic back, and rehearsing a talk.
PRACTICE = ("language", "interview", "teach-back", "rehearsal")
STYLES = ("", DISCUSSION, *PRACTICE)
# The language a subject is spoken in when that isn't the one in Settings (language practice): a code such as
# "es-ES" or "ja-JP", which the page sets the microphone and the voice to.
_LANGUAGE = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8}){0,2}")


def _language(code: str | None) -> str:
    code = (code or "").strip()
    if code and not _LANGUAGE.fullmatch(code):
        raise ValueError(f"{code!r} isn't a language code. It looks like es-ES, fr-FR or ja-JP.")
    return code

_lock = threading.RLock()


def locked(fn):
    """Run a read-modify-write of the data files under the one data lock (requests arrive on several threads)."""
    import functools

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


def _slug(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s[:48] or "subject"


class DamagedFile(ValueError):
    """A data file that isn't valid JSON (a hand edit gone wrong, or a write cut short)."""


def _read(path: Path, default):
    try:
        with _lock:  # never read a file halfway through being replaced
            text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default
    try:
        return json.loads(text)
    except ValueError as e:
        # Never fall back to the default here: the next save would replace the damaged file with an empty
        # one, and whatever could have been recovered from it would be gone.
        raise DamagedFile(f"{path.name} in {path.parent} can't be read: it isn't valid JSON ({e}). Fix the file or "
                          "restore it from a backup. Nothing has been overwritten.") from None


def _write(path: Path, data) -> None:
    with _lock:
        _write_unlocked(path, data)


def _write_unlocked(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}-{threading.get_ident()}.tmp")
    write_durably(tmp, json.dumps(data, ensure_ascii=False, indent=1))
    os.replace(tmp, path)


def write_durably(path: Path, text: str, newline: str | None = None) -> None:
    """Write a file and make sure it is on disk before it takes the place of the one it replaces. Without the
    fsync, a power cut soon after can leave the new name pointing at an empty file, which the app then refuses
    to read (see _read). On the hosted app's mounted bucket the fsync is the upload closing the file would do."""
    with open(path, "w", encoding="utf-8", newline=newline) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


def subjects_root() -> Path:
    return DATA_DIR / "subjects"


def subject_dir(subject_id: str) -> Path:
    if not re.fullmatch(r"[a-z0-9-]+", subject_id or ""):
        raise KeyError(subject_id)
    d = subjects_root() / subject_id
    if not (d / "subject.json").exists():
        raise KeyError(subject_id)
    return d


# ---------------------------------------------------------------------------
# Subjects
# ---------------------------------------------------------------------------


def list_subjects() -> list[dict]:
    root = subjects_root()
    if not root.exists():
        return []
    out = []
    for d in sorted(root.iterdir()):
        try:
            meta = _read(d / "subject.json", None)
        except DamagedFile as e:
            log.error(f"Skipping a subject: {e}")  # one damaged subject mustn't hide the others
            continue
        if meta:
            out.append(meta)
    return out


def create_subject(name: str, description: str = "", style: str = "", language: str = "") -> dict:
    name = name.strip()
    if not name:
        raise ValueError("A subject needs a name.")
    style = (style or "").strip().lower()
    if style not in STYLES:
        raise ValueError(f"Unknown style {style!r}: leave it empty for a course, or use one of "
                         f"{', '.join(s for s in STYLES if s)}.")
    language = _language(language)
    with _lock:
        base = _slug(name)
        sid, n = base, 2
        while (subjects_root() / sid).exists():
            sid, n = f"{base}-{n}", n + 1
        meta = {"id": sid, "name": name, "description": description.strip(), "created": _now()}
        if style:
            meta["style"] = style
        if language:
            meta["language"] = language
        _write(subjects_root() / sid / "subject.json", meta)
        _write(subjects_root() / sid / "progress.json", _empty_progress())
        return meta


def get_subject(subject_id: str) -> dict:
    return _read(subject_dir(subject_id) / "subject.json", {})


def is_discussion(subject: dict) -> bool:
    """A book club: talked about freely, with writing ideas kept instead of a topic tracker."""
    return (subject or {}).get("style") == DISCUSSION


def update_subject(subject_id: str, name: str | None = None, description: str | None = None,
                   language: str | None = None) -> dict:
    """language: "" goes back to the language in Settings."""
    if language is not None:
        language = _language(language)
    with _lock:
        meta = get_subject(subject_id)
        if name is not None and name.strip():
            meta["name"] = name.strip()
        if description is not None:
            meta["description"] = description.strip()
        if language is not None:
            meta.pop("language", None)
            if language:
                meta["language"] = language
        _write(subject_dir(subject_id) / "subject.json", meta)
        return meta


def deleted_root() -> Path:
    return DATA_DIR / "deleted"


def delete_subject(subject_id: str) -> Path:
    """Take a subject out of the app: its folder (tracker, plan, materials read in, session history) is moved
    to the data folder's "deleted" folder, under its name and the time, and the app no longer lists it. Moved
    rather than erased, so that a subject deleted by mistake can be put back by moving the folder back; erasing
    it for good is deleting that folder. Returns where it went."""
    with _lock:
        d = subject_dir(subject_id)
        deleted_root().mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dest, n = deleted_root() / f"{subject_id}-{stamp}", 2
        while dest.exists():
            dest, n = deleted_root() / f"{subject_id}-{stamp}-{n}", n + 1
        shutil.move(str(d), str(dest))
        return dest


# ---------------------------------------------------------------------------
# Materials
# ---------------------------------------------------------------------------


def materials_dir(subject_id: str) -> Path:
    return subject_dir(subject_id) / "materials"


def uploads_dir(subject_id: str) -> Path:
    d = subject_dir(subject_id) / "uploads"
    d.mkdir(exist_ok=True)
    return d


# What the app needs to know about a material without its pages. A material's record holds every page of the
# file (megabytes for a textbook, and on the hosted app every read of it is a download), so each record is
# read once for this and again only when its file changes.
_SUMMARY_KEYS = ("id", "name", "page_count", "read_by", "source", "sections", "contents")
_summaries: dict[str, tuple[tuple[int, int], dict | None]] = {}  # record file -> (its size and time, summary)


def _summary(path: Path) -> dict | None:
    """The summary of one material record (None for an empty record). Raises DamagedFile as _read does."""
    with _lock:
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        hit = _summaries.get(str(path))
        if hit is None or hit[0] != stamp:
            rec = _read(path, None)
            summary = None
            if rec:
                summary = {k: rec[k] for k in _SUMMARY_KEYS if k in rec}
                if rec.get("tables"):
                    summary["table_pages"] = len(rec["tables"])
            hit = _summaries[str(path)] = (stamp, summary)
        return dict(hit[1]) if hit[1] else None


def material_summaries(subject_id: str) -> list[dict]:
    """Every material of the subject without its pages, in the same order as load_material_records: its id,
    name, page count, where it was read from (source), who read it (read_by, for a scan Claude read), its
    sections and contents page, and how many of its pages hold a table (table_pages)."""
    d = materials_dir(subject_id)
    if not d.exists():
        return []
    out = []
    for f in sorted(d.glob("*.json")):
        try:
            summary = _summary(f)
        except FileNotFoundError:  # removed while this was looking
            continue
        if summary:
            out.append(summary)
    return out


def list_materials(subject_id: str) -> list[dict]:
    """Material summaries (without page text), as the Materials tab shows them."""
    out = []
    for s in material_summaries(subject_id):
        item = {k: s[k] for k in ("id", "name", "page_count", "read_by") if k in s}
        if s.get("table_pages"):
            item["table_pages"] = s["table_pages"]
        out.append(item)
    return out


def load_material_records(subject_id: str) -> list[dict]:
    """Every material with all its pages."""
    d = materials_dir(subject_id)
    if not d.exists():
        return []
    return [r for r in (_read(f, None) for f in sorted(d.glob("*.json"))) if r]


def load_material_record(path: Path) -> dict | None:
    """One material record file with all its pages (for the search index); None if it is gone or empty."""
    return _read(path, None) or None


def save_material_record(subject_id: str, record: dict) -> None:
    path = materials_dir(subject_id) / f"{record['id']}.json"
    with _lock:
        _write(path, record)
        _summaries.pop(str(path), None)


materials_lock = _lock  # held while deciding whether a new file replaces a material or is a new one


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


def _own_upload(subject_id: str, record: dict) -> Path | None:
    """The original of a material, if it is a file the app itself stored in the subject's uploads folder.
    Never a file somewhere else on disk: one added with the command line stays where the learner keeps it."""
    name = _upload_name(subject_id, record.get("source"))
    if name is None:
        return None
    path = subject_dir(subject_id) / "uploads" / name
    return path if path.is_file() else None


def original_pdf(subject_id: str, record: dict) -> Path | None:
    """The PDF a material was read from, if it can still be opened: the app's own copy, or, for a file added
    with the command line, the file where it was read. None for a text file or an original that has gone."""
    path = _own_upload(subject_id, record)
    source = record.get("source")
    if path is None and source and _upload_name(subject_id, source) is None:
        path = Path(source)
    if path is None or path.suffix.lower() != ".pdf" or not path.is_file():
        return None
    return path


def delete_material(subject_id: str, material_id: str) -> None:
    """Remove a material: its extracted pages and, if the app stored the original, that too."""
    if not re.fullmatch(r"[a-z0-9-]+", material_id):
        raise KeyError(material_id)
    with _lock:
        rec = materials_dir(subject_id) / f"{material_id}.json"
        if not rec.exists():
            raise KeyError(material_id)
        try:
            original = _own_upload(subject_id, _summary(rec) or {})
        except DamagedFile:
            original = None  # an unreadable record can still be removed; its original then stays
        rec.unlink()
        _summaries.pop(str(rec), None)
        if original is None:
            return
        try:
            # Two materials can share one original (the same file added twice, before adding it again
            # replaced the first): keep the file until the last of them goes.
            shared = any(_own_upload(subject_id, r) == original for r in material_summaries(subject_id))
            if not shared:
                original.unlink()
        except (OSError, DamagedFile) as e:
            log.warning(f"Removed material {material_id}, but left its original in place ({type(e).__name__}).")


def new_material_id(subject_id: str, filename: str) -> str:
    base = _slug(Path(filename).stem)
    mid, n = base, 2
    while (materials_dir(subject_id) / f"{mid}.json").exists():
        mid, n = f"{base}-{n}", n + 1
    return mid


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
    prog = _read(subject_dir(subject_id) / "progress.json", None) or _empty_progress()
    for k, v in _empty_progress().items():
        prog.setdefault(k, v)
    return prog


def save_progress(subject_id: str, progress: dict) -> None:
    _write(subject_dir(subject_id) / "progress.json", progress)


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _module_code(module: str) -> str:
    """'F2-M3 Adjusting Journal Entries' -> 'f2 m3'; 'Ch. 4 Thermo' -> 'ch 4'."""
    m = re.match(r"\s*([A-Za-z]*\d+(?:[-–. ]+[A-Za-z]*\d+)*)", module or "")
    return _norm(m.group(1)) if m else ""


def find_module(progress: dict, module: str) -> str | None:
    """Match a module by its full name or by its leading code (e.g. 'F2-M3')."""
    names = list(dict.fromkeys(t["module"] for t in progress["topics"]))
    target = _norm(module)
    for n in names:
        if _norm(n) == target:
            return n
    code = _module_code(module)
    if code:
        hits = [n for n in names if _module_code(n) == code]
        if len(hits) == 1:
            return hits[0]
    hits = [n for n in names if target and target in _norm(n)]
    return hits[0] if len(hits) == 1 else None


def find_topic(progress: dict, module: str | None, topic: str) -> dict | None:
    """The topic with this name (ignoring case and punctuation). Never a merely similar one: updating
    "Inventory: LIFO" because someone recorded "Inventory" would quietly change the wrong topic."""
    target = _norm(topic)
    for t in progress["topics"]:
        if (module is None or t["module"] == module) and _norm(t["topic"]) == target:
            return t
    return None


def similar_topics(progress: dict, module: str | None, topic: str) -> list[dict]:
    """Topics whose name contains this one or is contained in it: candidates to offer, not to act on."""
    target = _norm(topic)
    return [t for t in progress["topics"] if (module is None or t["module"] == module) and target
            and _norm(t["topic"]) != target and (target in _norm(t["topic"]) or _norm(t["topic"]) in target)]


def set_topic(
    subject_id: str,
    module: str,
    topic: str,
    status: str,
    note: str = "",
    session_id: str | None = None,
    section: str = "",
) -> tuple[dict, dict | None, bool]:
    """Set one topic's status. Returns (topic, previous_copy_or_None, created)."""
    if status not in STATUSES:
        raise ValueError(f"Status must be one of: {', '.join(STATUSES)}")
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
        t["status"] = status
        if note:
            t["note"] = note.strip()
        t["updated"] = study_date().isoformat()
        if session_id:
            t["session"] = session_id
        save_progress(subject_id, prog)
        return t, previous, created


def save_left_off(subject_id: str, next_start: str, weak_spots: list[str], open_items: list[str]) -> None:
    with _lock:
        prog = load_progress(subject_id)
        prog["left_off"] = {
            "next_start": next_start.strip(),
            "weak_spots": [s.strip() for s in weak_spots if s.strip()],
            "open_items": [s.strip() for s in open_items if s.strip()],
            "updated": study_date().isoformat(),
        }
        save_progress(subject_id, prog)


def add_log(subject_id: str, session_id: str, modules: list[str], summary: str, minutes: int | None = None) -> None:
    with _lock:
        prog = load_progress(subject_id)
        prog["log"] = [e for e in prog["log"] if e.get("session") != session_id]
        prog["log"].insert(
            0,
            {
                "date": study_date().isoformat(),
                "session": session_id,
                "modules": modules,
                "summary": summary.strip(),
                "minutes": minutes,
            },
        )
        save_progress(subject_id, prog)


def set_log_minutes(subject_id: str, session_id: str, minutes: int) -> None:
    """Say how long a session lasted on its entry in the log, if it has one. (The entry is written when the
    summary is saved, which is often before the session's last minutes.)"""
    with _lock:
        prog = load_progress(subject_id)
        for e in prog["log"]:
            if e.get("session") == session_id:
                if e.get("minutes") != minutes:
                    e["minutes"] = minutes
                    save_progress(subject_id, prog)
                return


def import_topics(subject_id: str, rows: list[dict], keep_existing_status: bool = True) -> int:
    """Add topics (dicts with section, module, topic and optional status/note). Returns count added."""
    with _lock:
        prog = load_progress(subject_id)
        added = 0
        for r in rows:
            topic = (r.get("topic") or "").strip()
            module = (r.get("module") or "").strip()
            if not topic or not module:
                continue
            status = r.get("status") if r.get("status") in STATUSES else "Not started"
            existing = find_topic(prog, module, topic)
            if existing and _norm(existing["topic"]) == _norm(topic):
                if not keep_existing_status:
                    existing["status"] = status
                continue
            prog["topics"].append(
                {
                    "section": (r.get("section") or "").strip(),
                    "module": module,
                    "topic": topic,
                    "status": status,
                    "note": (r.get("note") or "").strip(),
                }
            )
            added += 1
        save_progress(subject_id, prog)
        return added


# ---------------------------------------------------------------------------
# Writing ideas (a book club's notebook)
# ---------------------------------------------------------------------------


def _ideas_path(subject_id: str) -> Path:
    return subject_dir(subject_id) / "ideas.json"


def load_ideas(subject_id: str) -> list[dict]:
    """The subject's writing ideas, oldest first."""
    return (_read(_ideas_path(subject_id), None) or {}).get("ideas", [])


def save_idea(subject_id: str, title: str, idea: str, form: str = "", sources: list[str] | None = None,
              spark: str = "", session_id: str | None = None, idea_id: str | None = None) -> tuple[dict, bool]:
    """Add a writing idea, or, given idea_id, develop one already in the notebook: its title and text are
    replaced, a new form or spark replaces the old one, and its sources gain any new ones. Returns (idea, created)."""
    title, idea = title.strip(), idea.strip()
    if not title or not idea:
        raise ValueError("An idea needs a title and a few sentences saying what it is.")
    sources = [x.strip() for x in (sources or []) if x and x.strip()]
    with _lock:
        ideas = load_ideas(subject_id)
        if idea_id:
            found = next((i for i in ideas if i["id"] == idea_id.strip()), None)
            if found is None:
                known = ", ".join(f"{i['id']} ({i['title']})" for i in ideas) or "none yet"
                raise ValueError(f"No idea {idea_id!r} in the notebook. The ideas there: {known}. Leave id out to "
                                 "add this as a new one.")
            found.update({"title": title, "idea": idea, "updated": _now()})
            if form.strip():
                found["form"] = form.strip()
            if spark.strip():
                found["spark"] = spark.strip()
            found["sources"] = list(dict.fromkeys([*found.get("sources", []), *sources]))
            if session_id and session_id not in found.setdefault("sessions", []):
                found["sessions"].append(session_id)
            rec, created = found, False
        else:
            n = 1 + max((int(i["id"].split("-")[-1]) for i in ideas if re.fullmatch(r"idea-\d+", i["id"])), default=0)
            rec = {"id": f"idea-{n}", "title": title, "idea": idea, "form": form.strip(), "sources": sources,
                   "spark": spark.strip(), "created": _now(), "updated": _now(),
                   "sessions": [session_id] if session_id else []}
            ideas.append(rec)
            created = True
        _write(_ideas_path(subject_id), {"ideas": ideas})
        return dict(rec), created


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
        if i.get("spark"):
            lines += [f"> {i['spark']}", ""]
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


def find_session_state(session_id: str) -> dict | None:
    if not re.fullmatch(r"[A-Za-z0-9-]+", session_id or ""):
        return None
    root = subjects_root()
    if not root.exists():
        return None
    for d in root.iterdir():
        path = d / "sessions" / f"{session_id}.state.json"
        if path.is_file():
            try:
                return _read(path, None)
            except DamagedFile as e:
                log.error(f"Can't pick session {session_id} back up: {e}")
                return None
    return None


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


def append_transcript(subject_id: str, session_id: str, *entries: dict) -> None:
    """Add entries to a session's transcript, in one write. (On the hosted app's mounted bucket every append
    rewrites the whole file, so the entries that belong together go in together.)"""
    if not entries:
        return
    t = _now()
    text = "".join(json.dumps({"t": t, **e}, ensure_ascii=False, default=str) + "\n" for e in entries)
    with _lock, session_log_path(subject_id, session_id).open("a", encoding="utf-8") as f:
        f.write(text)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")
