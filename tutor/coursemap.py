"""The course map: the units, modules and exams of a course that leads to an exam, or the parts and
chapters of a book. A study plan is built from it (plan.py).

One JSON file a subject, data/subjects/<id>/course.json. It is the learner's: typed, pasted as a table (maptable.py),
drafted by Claude (reader.py) or edited field by field, so a field the planner doesn't know is kept as it is, and what
is wrong is said with the place it is in and, where that can be told, what was probably meant.
"""

from __future__ import annotations

import copy
import difflib
import hashlib
import json
import re

from . import store

LONG_MIN = 1200  # more minutes than this in one module (20 hours) were probably meant as seconds
MOST = 1_000_000  # no course has more of anything than this


# ---------------------------------------------------------------------------
# What a map says about its course
# ---------------------------------------------------------------------------


def is_book(source: dict | None) -> bool:
    """A book course: a textbook worked through chapter by chapter, with no course platform and no exam. Said by
    a course map ("kind": "book"), by a plan built from one, and by that plan's summary ("book": true)."""
    s = source or {}
    return s.get("kind") == "book" or s.get("book") is True


def provider(source: dict | None) -> str:
    """The course platform's own name ("Becker"), or a book course's title, from a course map or a plan built
    from one; "" if unnamed."""
    s = source or {}
    return str(s.get("provider") or (s.get("title") if is_book(s) else "") or "").strip()


def platform(source: dict | None) -> str:
    """What to call the course platform in a sentence: its name, or plain words when it has none."""
    return provider(source) or ("the book" if is_book(source) else "the course platform")


def goal(source: dict | None) -> str:
    """What a plan runs up to, in words: "the exam", or for a book "the finish date"."""
    return "the finish date" if is_book(source) else "the exam"


def short_code(code: str) -> str:
    """A module's code without its unit ("F1-M2" -> "M2"); a code with no unit in it is used whole."""
    return code.split("-", 1)[1] if "-" in code else code


def called(thing: dict) -> str:
    """What a unit, a module or an exam of the map is called: its code and its title, or its code alone while it has no title
    of its own."""
    return " ".join(dict.fromkeys(x for x in (thing["code"], thing["title"].strip()) if x))


def web_address(typed) -> str | None:
    """A link of the map as a web address: one that was typed without https:// gets it. None for anything else."""
    text = str(typed or "").strip()
    if re.match(r"https?://.", text, re.IGNORECASE):
        return text
    return f"https://{text}" if re.fullmatch(r"([\w-]+\.)+[a-z]{2,}([/?#:].*)?", text, re.IGNORECASE) else None


def is_simulated(exam: dict) -> bool:
    """A full simulated exam, sat near the end on a long day: marked "simulated", or (the usual course
    naming) coded SE1, SE2..."""
    if "simulated" in exam:
        return bool(exam["simulated"])
    return str(exam.get("code", "")).upper().startswith("SE")


def first_attempt_rate(m: dict) -> float | None:
    fa = m.get("first_attempt") or {}
    return fa["correct"] / fa["total"] if fa.get("total") else None


def course_summary(course: dict) -> str:
    """A usable course map in a line: "6 units, 31 modules, 3 exams, for Becker"."""
    units = course["units"]
    if is_book(course):
        return (f"a book{': ' + provider(course) if provider(course) else ''}, {len(units)} units, "
                f"{sum(len(u['modules']) for u in units)} chapters")
    return (f"{len(units)} units, {sum(len(u['modules']) for u in units)} modules, {len(course.get('exams', []))} exams"
            f"{', for ' + provider(course) if provider(course) else ''}")


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------


class Stale(Exception):
    """The map was changed (in another window, by hand) after the version somebody is working from."""


def course_path(subject_id: str):
    return store.subject_dir(subject_id) / "course.json"


def load_course(subject_id: str, text: str | None = None) -> dict | None:
    """The subject's course map, or None if it has none. One that can't be used says what is wrong with it
    (rather than failing somewhere inside the planner with a bare KeyError). text: the file, if it has just been read."""
    path = course_path(subject_id)
    text = course_text(subject_id) if text is None else text
    if not text.strip():
        return None
    course, found = read_text(text)
    errors = [p["message"].rstrip(".") for p in found if p["level"] == "error"]
    if errors:
        more = f" (and {len(errors) - 4} more)" if len(errors) > 4 else ""
        raise store.DamagedFile(f"{path.name} in {path.parent} can't be used: {'; '.join(errors[:4])}{more}. "
                                "The README describes the file. Nothing has been changed.")
    return course


def course_text(subject_id: str) -> str:
    """The course map file as it is on disk ("" if there is none), usable or not: for editing it."""
    with store._lock:  # never while it is being replaced
        try:
            path = course_path(subject_id)
            raw = store._patiently(path.read_bytes, path)
        except FileNotFoundError:
            return ""
    try:
        text = raw.decode("utf-16" if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
    except UnicodeDecodeError:  # edited by hand and saved the way older Windows programs do
        text = raw.decode("cp1252", errors="replace")
    return text.replace("\r\n", "\n")


def version(text: str) -> str:
    """What tells one state of a map's file from another; "" when there is no map."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16] if text.strip() else ""


@store.locked
def save_course_text(subject_id: str, text: str, seen: str | None = None) -> dict:
    """Write a subject's course map as it was typed (its layout and the order of its fields are the
    learner's). One the planner couldn't use is refused (ValueError), never written. Returns the map.

    seen: the version the edit started from. If the file has changed since, nothing is written (Stale)."""
    text = text.lstrip("\ufeff")
    course, found = read_text(text)
    errors = [p["message"] for p in found if p["level"] == "error"]
    if errors:
        raise ValueError("; ".join(errors))
    if seen is not None and seen != version(course_text(subject_id)):
        raise Stale("The course map has been changed somewhere else since you opened it. Nothing was saved: open it again "
                    "and make your change there.")
    store.write_text(course_path(subject_id), text.strip() + "\n")
    return course


def to_text(course: dict) -> str:
    """A map as JSON with one module and one exam a line, so that it stays readable as text."""
    def one(x) -> str:
        return json.dumps(x, ensure_ascii=False)

    def unit(u) -> str:
        if not isinstance(u, dict) or not isinstance(u.get("modules"), list) or not u["modules"]:
            return one(u)
        rest = {k: v for k, v in u.items() if k != "modules"}
        head = one(rest)[:-1] + ", " if rest else "{"
        return head + '"modules": [\n      ' + ",\n      ".join(one(m) for m in u["modules"]) + "\n    ]}"

    parts = []
    for key, value in course.items():
        if key in ("units", "exams") and isinstance(value, list) and value:
            rows = (unit(u) for u in value) if key == "units" else (one(e) for e in value)
            parts.append(f'  {one(key)}: [\n    ' + ",\n    ".join(rows) + "\n  ]")
        else:
            parts.append(f"  {one(key)}: {one(value)}")
    return "{\n" + ",\n".join(parts) + "\n}" if parts else "{}"


# ---------------------------------------------------------------------------
# What is wrong with a map
# ---------------------------------------------------------------------------


# The fields the planner reads, by where they stand. Anything else is the learner's own and is kept.
FIELDS = {
    "course": ("kind", "title", "provider", "version", "notes", "links", "units", "exams"),
    "links": ("home", "practice", "flashcards"),
    "unit": ("code", "title", "url", "modules"),
    "module": ("code", "title", "videos", "video_min", "mcqs", "mcq_min", "tbss", "tbs_min", "pages", "read_min",
               "questions", "questions_min", "scenarios", "sections", "state", "done", "first_attempt"),
    "done": ("videos", "mcqs", "tbss", "read", "questions"),
    "first_attempt": ("correct", "total", "note"),
    "exam": ("code", "title", "minutes", "covers", "after", "simulated", "url"),
}
NUMBERS = ("videos", "video_min", "mcqs", "mcq_min", "tbss", "tbs_min", "pages", "read_min", "questions", "questions_min",
           "scenarios")
# Names people give a field that don't look like its own (difflib finds the ones that do).
OTHER_NAMES = {
    "name": "title", "id": "code", "number": "code", "simulations": "tbss", "sims": "tbss", "chapters": "modules",
    "lessons": "modules", "parts": "units", "tests": "exams", "length": "minutes", "duration": "minutes", "min": "minutes",
    "status": "state", "score": "first_attempt", "link": "url", "publisher": "provider", "platform": "provider",
    "cases": "scenarios", "right": "correct", "out_of": "total",
}
TIME_NAMES = ("minutes", "min", "mins", "time", "length", "duration")  # a module's: of its videos, or a chapter's reading
STATES = {"started": "partial", "in progress": "partial", "some": "partial", "finished": "done", "complete": "done",
          "completed": "done", "yes": "done", "not started": "new", "open": "new", "no": "new", "todo": "new"}


def _is_number(x, low: float = 0) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and low <= x <= MOST


def _as_number(x) -> int | float | None:
    """A number that was written as text ("45"), or None."""
    if not isinstance(x, str) or not re.fullmatch(r"\s*\d{1,9}(?:\.\d{1,9})?\s*", x):
        return None
    n = float(x)
    return int(n) if n.is_integer() else n


def _meant(name: str, known: tuple[str, ...]) -> str | None:
    """The field a name that isn't one was probably meant to be."""
    flat = re.sub(r"[^a-z]", "", str(name).lower())
    by_flat = {re.sub(r"[^a-z]", "", k): k for k in known}
    if flat in by_flat:
        return by_flat[flat]
    other = OTHER_NAMES.get(re.sub(r"[^a-z]+", "_", str(name).lower()).strip("_"))
    if other in known:
        return other
    near = difflib.get_close_matches(flat, by_flat, n=1, cutoff=0.78)
    return by_flat[near[0]] if near else None


class _Problems:
    """What is wrong with a map, in the order it is found: {level, path, message, suggestion}. An error is something
    the planner can't work with; a warning is something it will quietly do nothing about (an exam it has no place for,
    say)."""

    def __init__(self):
        self.items: list[dict] = []

    def title(self, thing: dict, at: str, path: list) -> None:
        if not isinstance(thing.get("title"), str):
            self.error([*path, "title"], f'{at} needs a "title"')
        elif not thing["title"].strip():
            self.warn([*path, "title"], f"{at} has no name yet", "The plan shows it by its code alone.")

    def add(self, level: str, path: list, message: str, suggestion: str = "", **fix) -> None:
        """fix: the suggestion as something to apply: rename="video_min", or value=45."""
        self.items.append({"level": level, "path": path, "message": message, "suggestion": suggestion,
                           **({"fix": fix} if fix else {})})

    def error(self, path: list, message: str, suggestion: str = "", **fix) -> None:
        self.add("error", path, message, suggestion, **fix)

    def warn(self, path: list, message: str, suggestion: str = "", **fix) -> None:
        self.add("warning", path, message, suggestion, **fix)

    def link(self, thing: dict, name: str, at: str, path: list) -> None:
        if thing.get(name) and not web_address(thing[name]):
            self.warn([*path, name], f'{at}: "{name}" isn\'t a web address, so it isn\'t used', "One starts with https://.")

    def names(self, what: str, at: str, thing: dict, path: list, time: str = "") -> None:
        """Fields that were probably meant as another: left as they are, the planner would never look at them.
        time: the field that a plain "minutes" is taken for."""
        for name in thing:
            if name in FIELDS[what] or str(name).startswith("_"):
                continue
            meant = time if time and str(name).lower() in TIME_NAMES else _meant(name, FIELDS[what])
            if what == "course" and meant == "title" and not is_book(thing):
                meant = "provider"  # only a book is called by its title
            if meant and meant not in thing:
                self.warn([*path, name], f'{at + ": " if at else ""}"{name}" isn\'t a field the planner knows, so it does '
                          "nothing", f'Did you mean "{meant}"?', rename=meant)


def problems(course) -> list[dict]:
    """Everything that is wrong with a course map, and where: [{level, path, message, suggestion, fix?}]. path is the
    way to the value (["units", 0, "modules", 2, "video_min"]); level is "error" (the planner can't use the map) or
    "warning" (it can, but this is probably not what was meant)."""
    P = _Problems()
    if not isinstance(course, dict):
        P.error([], "the file must be one JSON object")
        return P.items
    units = course.get("units")
    P.names("course", "", course, [])
    if not isinstance(units, list) or not units:
        P.error(["units"], 'it needs a "units" list with at least one unit')
        return P.items
    if "links" in course and not isinstance(course["links"], dict):
        P.error(["links"], '"links" must be an object of names and web addresses')
    elif course.get("links"):
        P.names("links", '"links"', course["links"], ["links"])
        for name in FIELDS["links"]:
            P.link(course["links"], name, '"links"', ["links"])
    if course.get("kind", "course") not in ("course", "book"):
        meant = str(course["kind"]).strip().lower()
        P.error(["kind"], '"kind" must be "course" (the default) or "book"',
                **({"suggestion": f'Did you mean "{meant}"?', "value": meant} if meant in ("course", "book") else {}))
    book = is_book(course)
    unit_codes: set[str] = set()
    module_codes: set[str] = set()
    all_unit_codes = _codes(units)
    all_module_codes = _codes(m for u in units if isinstance(u, dict) and isinstance(u.get("modules"), list)
                              for m in u["modules"])
    for i, u in enumerate(units):
        path = ["units", i]
        if not isinstance(u, dict) or not isinstance(u.get("code"), str) or not u["code"].strip():
            P.error([*path, "code"], f'unit {i + 1} needs a "code"')
            continue
        at = f'unit {u["code"]}'
        if u["code"] in unit_codes:
            free = _next_code(all_unit_codes, u["code"])
            P.warn([*path, "code"], f"{at} appears twice", f'Give this one a code of its own, such as "{free}".', value=free)
        unit_codes.add(u["code"])
        P.names("unit", at, u, path)
        P.title(u, at, path)
        P.link(u, "url", at, path)
        if not isinstance(u.get("modules"), list):
            P.error([*path, "modules"], f'{at} needs a "modules" list (it may be empty)')
            continue
        for j, m in enumerate(u["modules"]):
            _module_problems(P, m, j, at, [*path, "modules", j], module_codes, all_module_codes, _codes(u["modules"]), book)
    exams = course.get("exams", [])
    if not isinstance(exams, list):
        P.error(["exams"], '"exams" must be a list')
        exams = []
    for i, e in enumerate(exams):
        _exam_problems(P, e, i, all_unit_codes, unit_codes)
    modules = [m for u in units if isinstance(u, dict) and isinstance(u.get("modules"), list) for m in u["modules"]
               if isinstance(m, dict)]
    if not book and modules and all((m.get("pages") or m.get("read_min")) and not m.get("video_min") for m in modules):
        P.warn(["kind"], "every module has pages to read and none has videos, as in a book",
               'If this is a book worked through chapter by chapter, set "kind" to "book".', value="book")
    return P.items


def _module_problems(P: _Problems, m, j: int, unit_at: str, path: list, seen: set[str], every: list[str],
                     beside: list[str], book: bool) -> None:
    if not isinstance(m, dict) or not isinstance(m.get("code"), str) or not m["code"].strip():
        P.error([*path, "code"], f'module {j + 1} of {unit_at} needs a "code"')
        return
    at = f'module {m["code"]}'
    if m["code"] in seen:
        own = [c for c in beside if c != m["code"]]  # the next one in the row of its own unit, if that has one
        free = _next_code(every, own[-1] if own and not book else m["code"])
        P.warn([*path, "code"], f"{at} appears twice; only the first is linked to its plan items",
               f'Give this one a code of its own, such as "{free}".', value=free)
    seen.add(m["code"])
    P.names("module", at, m, path, time="read_min" if book else "video_min")
    P.title(m, at, path)
    for key in NUMBERS:
        if m.get(key) is None:
            continue
        if not _is_number(m[key]):
            n = _as_number(m[key])
            P.error([*path, key], f'{at}: "{key}" must be a number, 0 or more',
                    f"Write {n} without the quotes." if n is not None else "", **({"value": n} if n is not None else {}))
        elif key.endswith("_min") and m[key] > LONG_MIN:
            P.warn([*path, key], f'{at}: "{key}" is {m[key]:g} minutes, over {LONG_MIN // 60} hours',
                   f"If that is in seconds, it is {round(m[key] / 60)} minutes.", value=round(m[key] / 60))
    secs = m.get("sections")
    if secs is not None and not (isinstance(secs, list) and all(isinstance(s, str) for s in secs)):
        P.error([*path, "sections"], f'{at}: "sections" must be a list of section titles')
    if m.get("state", "new") not in ("new", "partial", "done"):
        said = str(m["state"]).strip().lower()
        meant = said if said in ("new", "partial", "done") else STATES.get(said)
        P.error([*path, "state"], f'{at}: "state" must be "new", "partial" or "done"',
                f'Did you mean "{meant}"?' if meant else "", **({"value": meant} if meant else {}))
    if m.get("done") is not None and not isinstance(m["done"], dict):
        P.error([*path, "done"], f'{at}: "done" must be an object such as {{"videos": true}}',
                'For a finished module, write "state": "done" instead.' if m["done"] is True else "")
    elif m.get("done"):
        P.names("done", f'{at}, "done"', m["done"], [*path, "done"])
    fa = m.get("first_attempt")
    if fa is not None and not (isinstance(fa, dict) and (not fa.get("total") or (
            _is_number(fa.get("total"), 1) and _is_number(fa.get("correct")) and fa["correct"] <= fa["total"]))):
        P.error([*path, "first_attempt"], f'{at}: "first_attempt" must be like {{"correct": 18, "total": 25}}')
    elif fa:
        P.names("first_attempt", f'{at}, "first_attempt"', fa, [*path, "first_attempt"])
    if book:
        if not (m.get("read_min") or m.get("pages")):
            P.warn([*path, "read_min"], f"{at} has no reading time (read_min or pages), so its reading isn't planned")
    elif not any(m.get(k) for k in ("video_min", "mcqs", "tbss")):
        P.warn([*path, "video_min"], f"{at} has no videos, MCQs or TBSs, so only its tutor sessions are planned")


def _exam_problems(P: _Problems, e, i: int, all_units: list[str], unit_codes: set[str]) -> None:
    path = ["exams", i]
    if not isinstance(e, dict) or not isinstance(e.get("code"), str) or not e["code"].strip():
        P.error([*path, "code"], f'exam {i + 1} needs a "code"')
        return
    at = f'exam {e["code"]}'
    P.names("exam", at, e, path)
    P.title(e, at, path)
    P.link(e, "url", at, path)
    if not _is_number(e.get("minutes"), 1):
        n = _as_number(e.get("minutes"))
        P.error([*path, "minutes"], f'{at} needs "minutes" (how long it takes)',
                f"Write {n} without the quotes." if n else "", **({"value": n} if n else {}))
    covers = e.get("covers")
    if covers is not None and not (isinstance(covers, list) and all(isinstance(c, str) for c in covers)):
        P.error([*path, "covers"], f'{at}: "covers" must be a list of unit codes')
    elif any(c not in unit_codes for c in covers or []):
        P.warn([*path, "covers"], f"{at} covers a unit that isn't in the course", _units_there(all_units))
    if e.get("after") is not None and not isinstance(e["after"], str):
        P.error([*path, "after"], f'{at}: "after" must be the code of a unit', _units_there(all_units))
    elif is_simulated(e):
        if e.get("after") is not None:
            P.warn([*path, "after"], f'{at} is a simulated exam, so its "after" is ignored: it goes near the exam date')
    elif e.get("after") is not None and e["after"] not in unit_codes:
        near = difflib.get_close_matches(e["after"].upper(), [c.upper() for c in all_units], n=1, cutoff=0.6)
        meant = next((c for c in all_units if near and c.upper() == near[0]), None)
        P.warn([*path, "after"], f'{at} comes "after" unit {e["after"]!r}, which isn\'t in the course, so it is never planned',
               f'Did you mean "{meant}"?' if meant else _units_there(all_units), **({"value": meant} if meant else {}))
    elif e.get("after") is None:
        P.warn([*path, "after"], f'{at} has no "after" unit and isn\'t a simulated exam, so it is never planned',
               'Say which unit it comes "after", or mark it "simulated": true.')


def _units_there(codes: list[str]) -> str:
    shown = ", ".join(codes[:8])
    return f"The units are {shown}{' and more' if len(codes) > 8 else ''}." if codes else ""


def check_course(course) -> tuple[list[str], list[str]]:
    """(errors, warnings) for a course map, as sentences: see problems()."""
    found = problems(course)

    def said(level: str) -> list[str]:
        return [p["message"] + (f". {p['suggestion']}" if level == "warning" and p.get("fix", {}).get("rename") else "")
                for p in found if p["level"] == level]
    return said("error"), said("warning")


def read_text(text: str) -> tuple[dict | None, list[dict]]:
    """(the map a text holds, its problems). The map is None only when the text isn't JSON at all."""
    text = text.lstrip("\ufeff")
    try:
        # (NaN and Infinity, which Python takes for numbers, are none in JSON: such a field counts as empty.)
        course = json.loads(text, parse_constant=lambda _: None)
    except json.JSONDecodeError as e:
        return None, [_not_json(text, e)]
    except (ValueError, RecursionError):  # a number of thousands of digits, or brackets nested as deep
        return None, [{"level": "error", "path": [], "message": "This isn't a course map: it is far too deeply nested, or "
                       "has a number that is far too long.", "suggestion": ""}]
    return course, problems(course)


def _not_json(text: str, e: json.JSONDecodeError) -> dict:
    """Why a text can't be read as JSON, with the line to look at: the parser names the place where it gave up, which
    for a missing comma is the line after the one to mend."""
    before = text[:e.pos].rstrip()
    line = before.count("\n") + 1 if before else 1
    at = text[e.pos:e.pos + 1]
    last = before[-1:]
    if e.msg.startswith("Expecting ',' delimiter"):
        if at == "" or e.pos >= len(text.rstrip()):
            what, fix = f"it stops at line {line} before everything that was opened is closed", "Close it with ] and }."
        elif at == ":":
            what, fix = f"line {line} has a colon where a comma belongs", ""
        else:
            what, fix = f"a comma is missing at the end of line {line}", "Put a comma after the value there."
            if line == e.lineno:
                what = f"a comma is missing in line {line}, before {_glimpse(text, e.pos)}"
    elif e.msg.startswith("Illegal trailing comma") or (last == "," and at in ("}", "]")):
        line = text.count("\n", 0, e.pos) + 1 if at == "," else line
        what, fix = f"line {line} ends with a comma, and nothing follows it", "Take that comma away."
    elif at in ("'", "\u2018", "\u2019", "\u201c", "\u201d"):
        line = e.lineno
        what, fix = f"line {line} uses {at} where a straight double quote belongs", 'Names and texts go between " and ".'
    elif e.msg.startswith("Expecting ':'"):
        what, fix = f"line {line} has a name with no colon and value after it", ""
    elif e.msg.startswith(("Invalid control character", "Unterminated string")):
        line = text.count("\n", 0, e.pos) + 1
        what, fix = f"a text in line {line} is never closed", 'Put a " at its end.'
    elif e.msg.startswith("Extra data"):
        line = e.lineno
        what, fix = f"there is more after the map's end, from line {line}", "Take it away, or move it inside."
    elif e.pos >= len(text.rstrip()):
        what, fix = (f"it stops at line {line}, before it is finished", "Close it with ] and }.") if before else \
            ("there is nothing in it", "")
    else:
        line = e.lineno
        what, fix = f"line {line} can't be read from {_glimpse(text, e.pos)} on", ""
    return {"level": "error", "path": [], "line": line, "message": f"This isn't valid JSON yet: {what}.",
            "suggestion": fix}


def _glimpse(text: str, pos: int) -> str:
    return repr(text[pos:pos + 20].split("\n")[0].strip())


# ---------------------------------------------------------------------------
# A map edited field by field
# ---------------------------------------------------------------------------


def tidy(course: dict) -> dict:
    """A map as an editor sends it, made ready to save: a number typed as text becomes one (and a code or title that is a
    number, text), a field left empty goes, and every unit, module and exam without a code gets the next free one.
    Everything else stays as it is, fields the planner doesn't know included."""
    course = copy.deepcopy(course)

    def clean(thing: dict, what: str) -> None:
        for name in [k for k in thing if k in FIELDS[what] and k not in ("units", "modules", "exams")]:
            value = thing[name]
            if isinstance(value, str):
                value = value.strip()
                n = _as_number(value)
                if n is not None and (name in NUMBERS or name in ("minutes", "correct", "total")):
                    value = n
            elif isinstance(value, float) and value.is_integer():
                value = int(value)
            if name in ("code", "title") and isinstance(value, (int, float)) and not isinstance(value, bool):
                value = str(value)
            if value in (None, "", [], {}) and name not in ("code", "title"):
                del thing[name]
            else:
                thing[name] = value

    clean(course, "course")
    for key in ("units", "exams"):
        if key in course and not isinstance(course[key], list):
            return course  # nothing to go through: problems() says what is wrong with it
    for u in course.get("units") or []:
        if not isinstance(u, dict):
            continue
        clean(u, "unit")
        u.setdefault("modules", [])
        for m in u["modules"] if isinstance(u["modules"], list) else []:
            if isinstance(m, dict):
                if isinstance(m.get("first_attempt"), dict):
                    clean(m["first_attempt"], "first_attempt")
                clean(m, "module")
    for e in course.get("exams") or []:
        if isinstance(e, dict):
            clean(e, "exam")
    _fill_codes(course)
    return course


def _codes(things) -> list[str]:
    return [str(t["code"]) for t in things if isinstance(t, dict) and str(t.get("code") or "").strip()]


ROMAN = ("I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII", "XIII", "XIV", "XV", "XVI", "XVII",
         "XVIII", "XIX", "XX")


def _next_code(taken: list[str], after: str) -> str:
    """The first code that isn't taken in the row a code belongs to: "F1-M3" after "F1-M2", "Part III" after "Part II"."""
    prefix, last = re.fullmatch(r"(.*?)(\d*)", after, re.DOTALL).groups()
    roman = re.fullmatch(r"(.*\s)([IVX]+)", after)
    if not last and roman and roman[2] in ROMAN[:-1]:
        row = [f"{roman[1]}{r}" for r in ROMAN[ROMAN.index(roman[2]) + 1:]]
        return next((c for c in row if c not in taken), f"{after}-2")
    if not last:
        prefix, last = f"{after}-", "1"
    n = int(last) + 1
    while f"{prefix}{n:0{len(last)}d}" in taken:
        n += 1
    return f"{prefix}{n:0{len(last)}d}"


def _fill_codes(course: dict) -> None:
    """Give every unit, module and exam without a code the next one in the row of those beside it."""
    def fill(things, beside: list[str], first: str, every: list[str]) -> None:
        for t in things:
            if not isinstance(t, dict) or str(t.get("code") or "").strip():
                continue
            code = _next_code(every, beside[-1]) if beside else first if first not in every else _next_code(every, first)
            beside.append(code)
            every.append(code)
            rest = {k: v for k, v in t.items() if k != "code"}
            t.clear()
            t.update({"code": code, **rest})  # the code first, as people write it

    units = [u for u in course.get("units") or [] if isinstance(u, dict)]
    fill(units, _codes(units), "U1", _codes(units))
    lists = [u["modules"] if isinstance(u.get("modules"), list) else [] for u in units]
    every = [c for modules in lists for c in _codes(modules)]
    for u, modules in zip(units, lists):
        if is_book(course):  # chapters are numbered through the whole book
            fill(modules, [every[-1]] if every else [], "Ch01", every)
        else:
            fill(modules, _codes(modules), f"{u['code']}-M1", every)
    exams = [e for e in course.get("exams") or [] if isinstance(e, dict)]
    for simulated, like in ((True, "SE"), (False, "ME")):
        same = [e for e in exams if bool(e.get("simulated")) == simulated]
        fill(same, [c for c in _codes(same) if c.startswith(like)], f"{like}1", _codes(exams))
