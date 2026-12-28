"""A course map from a table: rows copied out of a spreadsheet, a web page or a PDF, a CSV file, or a book's contents page.

The columns may stand in any order. They are known by their headings or, where there are none, by what is in them, and the
learner can say otherwise. Nothing is guessed silently: what each column was taken for, and every cell or row that couldn't
be understood, comes back with the map for them to look over before it is saved.
"""

from __future__ import annotations

import csv
import io
import re
from itertools import count

from . import coursemap

TIME = {"time", "min", "mins", "minute", "minutes", "length", "duration", "hours", "hour", "hrs", "hr", "h", "runtime"}
VIDEOS = {"video", "videos", "lecture", "lectures"}
QUESTIONS = {"mcq", "mcqs", "question", "questions", "exercises", "problems"}
SIMULATIONS = {"tbs", "tbss", "sim", "sims", "simulation", "simulations"}
UNITS = {"unit", "units", "part", "area", "section", "group", "domain"}
MODULES = {"module", "modules", "chapter", "chapters", "lesson", "lessons", "week", "topic", "topics"}
NAMES = {"title", "name", "subject", "contents", "description"}
# What a column is, by the words of its heading: the first line all of whose sets have a word in it.
HEADINGS = (
    ("first_attempt", {"score", "result", "correct", "attempt"}),
    ("state", {"status", "state", "progress", "done", "finished", "complete", "completed"}),
    ("video_min", VIDEOS, TIME), ("videos", VIDEOS),
    ("mcq_min", QUESTIONS, TIME), ("mcqs", QUESTIONS),
    ("tbs_min", SIMULATIONS, TIME), ("tbss", SIMULATIONS),
    ("scenarios", {"scenario", "scenarios", "case", "cases"}),
    ("read_min", {"read", "reading"}, TIME), ("pages", {"page", "pages", "pp", "starts"}), ("read_min", {"read", "reading"}),
    ("sections", {"sections"}),
    ("time", TIME),
    ("unit_title", UNITS, NAMES), ("unit", UNITS),
    ("code", {"code", "id", "no", "nr", "num", "number", "#"}),
    ("title", MODULES | NAMES),
)
# Words that say nothing about which column it is ("Number of videos", "Total time").
FILLERS = {"of", "the", "in", "per", "and", "a", "on", "count", "total", "how", "many", "first", "mm", "ss", "approx", "est",
           "estimated", "about", "ca", "number", "no", "#"}
KNOWN = set().union(*(s for _, *sets in HEADINGS for s in sets))
COUNTS = ("videos", "mcqs", "tbss", "scenarios", "questions")
TIMES = ("video_min", "mcq_min", "tbs_min", "read_min", "questions_min", "time")
AS_BOOK = {"mcqs": "questions", "mcq_min": "questions_min", "time": "read_min"}
ONLY_BOOK, ONLY_COURSE = {"pages", "read_min", "scenarios", "sections"}, {"videos", "video_min", "tbss", "tbs_min"}
SAID = {"videos": "number of videos", "video_min": "video time", "mcqs": "number of MCQs", "mcq_min": "MCQ time",
        "tbss": "number of TBSs", "tbs_min": "TBS time", "pages": "number of pages", "read_min": "reading time",
        "questions": "number of questions", "questions_min": "time for the questions", "scenarios": "number of scenarios",
        "sections": "list of sections", "state": "state (new, partial or done)", "first_attempt": "first score",
        "code": "code", "title": "title", "unit": "unit", "unit_title": "title of a unit"}

CODE = re.compile(r"[A-Za-z]{0,8}[-. ]?\d+(?:[-.][A-Za-z]{0,3}\d+)*[a-z]?|[IVX]+")
APART = r"[\s:.,;|•·)\-–—]"  # what can stand between a number and a title
UNIT_ROW = re.compile(rf"(unit|part|section|area|block|domain|book)\s+(\d+|[IVX]+)\b{APART}*(.*)", re.I | re.S)
MODULE_ROW = re.compile(rf"(?:module|chapter|ch\.?|lesson|week|topic|unit|section|m)\s*(\d+)\b(?!\.\d){APART}*(.*)", re.I | re.S)
NUMBER_FIRST = re.compile(r"(?:(?:chapter|ch\.?|lesson|module)\s*)?(?:\d+|[IVX]+\b)|appendix\b", re.I)
PAGE_NUMBER = re.compile(r"(?:\d+|[ivxl]+)\W*")
LED_BY_UNIT = re.compile(rf"((?:(?:unit|part|section|area|block|domain)\s+)?\d+|[A-Z]{{1,5}}\d+){APART}+(\S.*)", re.I)
CODED = re.compile(rf"([A-Z]{{1,5}}-?\d+(?:[-.][A-Z]{{0,3}}\d+)*|\d+(?:\.\d+)+){APART}+(\S.*)", re.S)
NUMBERED = re.compile(r"(\d+)([.:)]?)\s+(\S.*)", re.S)
EXAM = re.compile(r"(?:(?:mini|mock|simulated|practice|final|full|midterm|unit)[\s-]+)*exams?\b(?:\s+\S{1,3})?", re.I)
SIMULATED = re.compile(r"\b(simulated|mock|full|final)\b", re.I)
NOTHING = {"", "-", "–", "—", "n/a", "na", "none", "nil", "tbd", "?"}
# A number, a length of time or a dash, where only a space stands between it and the next.
HOURS, MINS = r"\s?(?:h|hrs?|hours?)(?![a-z])\.?", r"\s?(?:m|mins?|minutes?)\b\.?"
VALUE = rf"(?:\d+(?:[.,:]\d+)*(?:{HOURS}(?:\s?\d+{MINS})?|{MINS})?|[-–—])"
LENGTH = rf"\d+(?::\d\d)+|\d+(?:[.,]\d+)?(?:{HOURS}(?:\s?\d+{MINS})?|{MINS})"
PARTS = {"¼": 0.25, "1/4": 0.25, "½": 0.5, "1/2": 0.5, "¾": 0.75, "3/4": 0.75}  # of an hour, as in "1½ h"
CELL_MOST, ROWS_MOST = 1000, 2000  # what goes beyond isn't looked at: no course is as big as that
# What stands at the head or foot of a page, and comes along when several are copied: "Page 2 of 7", "vi Contents".
PAGE_EDGE = re.compile(r"\W*(?:page\s+\d+(?:\s*(?:of|/)\s*\d+)?|(?:\d+|[ivxl]+)\s+contents)\W*", re.I)
SUMS = {"total", "totals", "subtotal", "subtotals", "sum", "sums"}
NOT_CHAPTERS = re.compile(r"(?:preface|foreword|contents|table of contents|index|glossary|bibliography|references|"
                          r"acknowledge?ments|about the authors?|copyright|dedication|cover$|title page)\b", re.I)


def read_table(text: str, kind: str | None = None, columns: list[str | None] | None = None) -> dict:
    """{course, columns, problems, rows} from a pasted table. kind: "course" or "book"; None works it out from the
    columns. columns: what the learner says each column is (a field of SAID, or None for one to leave out); None works
    that out too. course: None when no module was found. The answer's columns: [{heading, field, said}], field None for one
    that isn't used. problems: [{line, text, message, suggestion}] for what couldn't be understood; line is the line of
    the pasted text, None for the table as a whole."""
    rows = _cells(text)
    cut = len(rows) > ROWS_MOST
    rows = rows[:ROWS_MOST]
    # Over rows with more in them, a line by itself is the table's title ("Contents"), and names no column.
    alone = [sum(map(bool, cells)) == 1 for _, cells in rows]
    wide = sum(alone) * 2 < len(alone)
    while wide and alone[0] and (NOT_CHAPTERS.match(rows[0][1][0]) or _words("".join(rows[0][1])) <= KNOWN):
        rows, alone = rows[1:], alone[1:]
    # (In a list of titles, "Reading" or "Problems" is one of them. Several names in one cell are a heading all the same.)
    names = [" ".join(cells).strip() for _, cells in rows[:6]]
    listed = [all(alone) and _field(x) != "title" and len(_words(x)) < 3 for x in names]
    head = next((i for i, (_, cells) in enumerate(rows[:6])
                 if _is_heading(cells) and not (wide and alone[i] or listed[i])), None)
    headings = rows[head][1] if head is not None else []
    # A table copied page by page repeats its heading. So do several of them, one a unit, each under the unit's name: then
    # what is over the first one is a unit too, and not the title of it all.
    again = [i for i, (_, cells) in enumerate(rows) if head is not None and i > head and cells == headings]
    below = rows if head is None else rows[head + 1:]
    if head and alone[head - 1] and (_unit_name("".join(rows[head - 1][1]))[0] or again and all(alone[i - 1] for i in again)):
        below = [rows[head - 1], *below]
    body = [(n, c) for n, c in below if c != headings]
    width = max([len(headings)] + [len(c) for _, c in body])
    headings = headings + [""] * (width - len(headings))
    body = [(n, _in_line(c, headings)) for n, c in body]
    if columns is not None:
        unknown = next((f for f in columns if f is not None and f not in SAID), None)
        if unknown:
            raise ValueError(f'"{unknown}" isn\'t something a column can hold.')
        fields = (columns + [None] * width)[:width]
    else:
        fields = _by_heading(headings, body) if head is not None else _by_content(body, width)
    book = kind == "book" or kind != "course" and not set(fields) & ONLY_COURSE and (
        bool(set(fields) & ONLY_BOOK) or any("chapter" in h.lower() for h in headings))
    table = _Table(headings, [AS_BOOK.get(f, f) if book else "video_min" if f == "time" else f for f in fields], body, book)
    units = [u for u in table.units if u["modules"]]
    if cut:
        table.report(None, "", f"Only the first {ROWS_MOST} rows were looked at.")
    if not units:
        table.report(None, "", "No modules were found in it.", "Paste one row a module, with a heading over each column: unit, "
                     + ("title, pages, questions." if book else "title, video time, MCQs, TBSs."))
    course = {**({"kind": "book"} if book else {}), "units": units, **({"exams": table.exams} if table.exams else {})}
    return {"course": coursemap.tidy(course) if units else None, "columns": table.columns, "problems": table.problems,
            "rows": len(body)}


# ---------------------------------------------------------------------------
# Rows, and what the columns are
# ---------------------------------------------------------------------------


def _cells(text: str) -> list[tuple[int, list[str]]]:
    """The lines that hold something: each one's number and its cells."""
    lines = ["" if PAGE_EDGE.fullmatch(x) else x for x in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    full = [x for x in lines if x.strip()]
    if not full:
        return []

    def read(delimiter: str) -> list[tuple[int, list[str]]]:
        # A cell with a line break in it comes out of a spreadsheet in quotes.
        reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delimiter, skipinitialspace=delimiter != "\t")
        out = [(reader.line_num, row) for row in reader]
        if len(out) * 2 < len(full):  # a lone quote swallowed the rest
            out = [(i, x.split(delimiter)) for i, x in enumerate(lines, start=1)]
        return out

    def alike(delimiter: str) -> bool:
        """Whether the lines have this sign as a table does: the same number of times in most of them."""
        counts = [x.count(delimiter) for x in full]
        usual = max(set(counts), key=counts.count)
        return usual > 0 and counts.count(usual) >= 0.6 * len(counts)

    if any("\t" in x for x in full):
        rows = read("\t")
    elif sum("|" in x for x in full) >= 0.6 * len(full):
        rows = [(i, x.strip().strip("|").split("|")) for i, x in enumerate(lines, start=1)]
    elif alike(";") or _is_heading(full[0].split(";")) and ";" in full[0]:
        rows = read(";")
    elif alike(",") or _is_heading(full[0].split(",")) and "," in full[0]:
        rows = read(",")
    else:
        rows = [(i, re.split(r"\s{2,}", x.strip())) for i, x in enumerate(lines, start=1)]
        wide = [row for _, row in rows if len(row) > 2]
        if table := _in_columns(lines, rows):
            rows = table
        elif len(wide) * 2 < len(full) or not any(map(_is_heading, wide[:6])):  # (else a table with room between its cells)
            whole = _contents(lines)
            ends = [_to_page(x) for x in whole]
            if spaced := _spaced(lines):
                rows = spaced
            elif sum(map(bool, ends)) >= 0.5 * sum(map(bool, whole)) and _go_up([m[2] for m in ends if m]):
                rows = [(i, [m[1], m[2]] if m else [x]) for i, (x, m) in enumerate(zip(whole, ends), start=1)]
    out = [(n, [" ".join(c[:CELL_MOST].split()) for c in row]) for n, row in rows]
    return [(n, row) for n, row in out if any(row) and not all(re.fullmatch(r"[-: =_]*", c) for c in row)]


def _in_columns(lines: list[str], rows: list[tuple[int, list[str]]]) -> list[tuple[int, list[str]]] | None:
    """The rows of a table with room between its columns. An empty cell leaves no trace there but where the others stand:
    each is in the column whose heading it is under. None if the table isn't in line, for that says nothing then."""
    places = [[m.span() for m in re.finditer(r"\S+(?:\s\S+)*", x)] for x in lines]
    headings = next((at for at, (_, row) in zip(places, rows) if len(row) > 2 and _is_heading(row)), [])

    def under(start: int, end: int, room: int = 0) -> list[int]:
        return [k for k, (a, b) in enumerate(headings) if start < b + room and end > a - room]

    out, in_line = [], []
    for (n, row), at in zip(rows, places):
        found = [under(*x) or under(*x, room=2) for x in at]  # (one typed by hand may be a little off)
        cells = {x[0]: cell for x, cell in zip(found, row) if len(x) == 1}
        fits = len(cells) == len(row)
        if len(row) > 1:
            in_line.append(fits)
        out.append((n, [cells.get(k, "") for k in range(len(headings))] if fits else row))
    return out if headings and sum(in_line) >= 0.9 * len(in_line) and len(in_line) > 1 else None


def _contents(lines: list[str]) -> list[str]:
    """The lines of a contents page without the page's own number, and each title in one of them. A long one goes on in the
    next line or two, and so may "Chapter 2": then the first begins with a number, only the last has the page, and something
    new begins after it."""
    out = ["" if PAGE_NUMBER.fullmatch(x.strip()) else x.strip() for x in lines]
    there = [i for i, x in enumerate(out) if x]
    begins = [any(p.match(out[i]) for p in (NUMBER_FIRST, UNIT_ROW, NOT_CHAPTERS)) for i in there] + [True]
    paged = [_to_page(out[i]) is not None for i in there]
    for k, i in enumerate(there):
        last = next((n for n in range(k, min(k + 3, len(there))) if paged[n]), k)
        if last > k and NUMBER_FIRST.match(out[i]) and not any(begins[k + 1:last + 1]) and begins[last + 1]:
            out[there[last]] = " ".join(out[n] for n in there[k:last + 1])
            out[i], out[there[last - 1]] = "", ""
    return out


def _to_page(line: str) -> re.Match | None:
    """A title, and after dots, spaces or nothing much, the page it starts on. ("Chapter 2" is no title.)"""
    found = re.fullmatch(r"(.*[^\s.·…])[\s.·…]+(\d+|[ivxl]+)", line) if len(line) < CELL_MOST else None
    return None if NUMBER_FIRST.fullmatch(line) else found


def _spaced(lines: list[str]) -> list[tuple[int, list[str]]] | None:
    """The rows of a table with nothing but a space between its cells, which is how one comes out of a PDF: its heading says
    how many numbers a line ends in. None if it isn't one."""
    for heading in lines[:6]:
        names: list[str] = []
        for x in re.findall(r"\S+(?: \(.*?\))?", " ".join(heading.split())):
            both = _field(f"{names[-1]} {x}") if names and _field(x) == "time" else None
            if both not in (None, "time") and re.search(r"([^s]|\btbs)$", names[-1], re.I):
                names[-1] += f" {x}"  # "Video time" is one name ("Videos Time" is two)
            else:
                names.append(x)
        numbers = {_field(x) for x in names} & {*COUNTS, *TIMES, "pages"}
        n = len(numbers)
        before, titles = [_field(x) for x in names[:-n]], [x for x in names[:-n] if _field(x) == "title"]
        unit = names[0] if before and before[0] in ("unit", "unit_title") else ""
        # (A code in front of the title is told from it later: see _module_name.)
        if not titles or {*before[bool(unit):]} - {"title", "code", None} or {_field(x) for x in names[-n:]} != numbers:
            continue
        if n == 1 and (None in before or numbers == {"pages"}):
            continue  # a line of text, or a contents page
        if unit and sum(bool(re.search(r"\S\s{2,}\S", x)) for x in lines) * 2 > len(lines):
            continue  # with room between the unit and the module, which says more
        found = [re.fullmatch(r"(\S.*?)" + rf"\s+({VALUE})" * n, x.strip()) if len(x) < CELL_MOST else None for x in lines]
        if sum(map(bool, found)) * 2 < sum(1 for x in lines if x.strip() and x != heading):
            continue
        rows = []
        for i, (x, m) in enumerate(zip(lines, found), start=1):
            if x == heading:
                row = [titles[-1], *names[-n:]]
            elif m:
                row = [*m.groups()]
            else:  # a unit, or a row with an empty cell: that leaves no trace, so which of the numbers it has can't be told
                x = x.strip()
                lone = UNIT_ROW.fullmatch(x) and not (unit and LED_BY_UNIT.fullmatch(x))
                row = [x, *["?"] * n] if re.search(rf"\s{VALUE}$", x) and not lone else [x]
            if unit and len(row) > 1:
                # (In "Reporting Bonds" nothing says where the unit's name ends: it is all taken for the module's.)
                apart = LED_BY_UNIT.fullmatch(row[0])
                row = [unit, *row] if x == heading else [apart[1], apart[2], *row[1:]] if apart else ["", *row]
            rows.append((i, row))
        return rows
    return None


def _words(heading: str) -> set[str]:
    return set(re.sub(r"[^a-z0-9#]+", " ", heading.lower()).split())


def _field(heading: str) -> str | None:
    words = _words(heading)
    return next((field for field, *sets in HEADINGS if all(words & s for s in sets)), None)


def _in_line(row: list[str], headings: list[str]) -> list[str]:
    """A row with a cell for each heading. When a unit's cell goes over several rows, a web page gives it to the first of them
    alone, and the next ones start with their module: they are read so if what they hold makes more sense then."""
    short = len(headings) - len(row)
    units = next((i for i, h in enumerate(headings) if _field(h) not in ("unit", "unit_title")), 0)
    after, before = row + [""] * short, [""] * short + row
    code = _unit_name(row[0])[0] if len(row) == 1 else ""  # (one for "Unit 3 Bonds" on a line of its own: that is a unit)
    begins = 0 < short <= units and (not code or "-" in code)
    return before if begins and _amiss(before, headings) < _amiss(after, headings) else after


def _amiss(row: list[str], headings: list[str]) -> int:
    """How many cells of a row hold words where a number should be, or a number or a time where the title should be."""
    n = 0
    for cell, heading in zip(row, headings):
        field = _field(heading)
        if field in (*COUNTS, *TIMES, "pages"):
            n += cell.lower() not in NOTHING and not re.search(r"\d", cell)
        elif field == "title":
            n += not re.search(r"[^\W\d]", cell) or bool(re.fullmatch(LENGTH, cell, re.I))
    return n


def _is_heading(cells: list[str]) -> bool:
    """Whether a row holds the names of columns: most of its cells are made of words that name one."""
    there = [c for c in cells if c.strip()]
    named = [c for c in there if _field(c) and len(_words(c) & KNOWN) > len(_words(c) - KNOWN - FILLERS)]
    return (len(named) >= min(2, len(there)) and len(named) * 2 >= len(there)
            and not any(re.fullmatch(r"[\d.,:%/ ]+", c) or CODED.match(c) or UNIT_ROW.fullmatch(c) for c in there))


def _is_sum(name: str) -> bool:
    """Whether a row of this name adds others up: "Total", "Sum of unit 2", "Ledgers total". ("Total cost of ownership" is
    a title.)"""
    words = _words(name)
    more = words - SUMS - KNOWN - FILLERS - {"grand", "overall", "sub", "for", "all"}
    return bool(words & SUMS) and (all(re.search(r"\d", w) for w in more) or bool(re.search(r"total\W*$", name, re.I)))


def _mostly(cells: list[str], test) -> bool:
    there = [c for c in cells if c.lower() not in NOTHING]
    return bool(there) and sum(1 for c in there if test(c)) >= 0.6 * len(there)


def _is_code(cell: str) -> bool:
    return bool(CODE.fullmatch(cell)) and len(cell) <= 12


def _by_heading(headings: list[str], body: list) -> list[str | None]:
    fields = [_field(h) if h else None for h in headings]
    for i, field in enumerate(fields):
        cells = [c[i] for _, c in body]
        if field == "title" and _mostly(cells, _is_code):
            fields[i] = "code"  # "Module" over M1, M2, M3
        elif field in COUNTS + TIMES and _mostly(cells, lambda c: not re.search(r"\d", c)):
            fields[i] = "title"  # "Video" over the videos' names
        elif field == "read_min" and _mostly(cells, lambda c: re.fullmatch(r"\D*\d+\s*[-–—]\s*\d+", c)):
            fields[i] = "pages"  # "Reading" over 12-38
    if "title" not in fields:  # the first column of texts that isn't known to be anything else
        texts = (i for i, f in enumerate(fields) if f is None and _mostly([c[i] for _, c in body], lambda c: len(c) > 5))
        i = next(texts, None)
        if i is not None:
            fields[i] = "title"
    return fields


def _by_content(body: list, width: int) -> list[str | None]:
    """What the columns of a table without headings are: codes, then the most varied texts as titles, and pages for a
    last column of numbers that go up. Other numbers could be anything: those are left for the learner to name."""
    columns = [[c[i] for _, c in body] for i in range(width)]
    fields: list[str | None] = [None] * width
    texts = [i for i in range(width) if _mostly(columns[i], lambda c: not _is_code(c) and re.search(r"[^\W\d_]{3}", c))]
    if not texts:
        return fields
    title = max(texts, key=lambda i: (len(set(columns[i])), sum(map(len, columns[i]))))
    fields[title] = "title"
    before = [i for i in range(title) if any(columns[i])]
    for i in before:
        if i in texts:
            fields[i] = "unit"
    codes = [i for i in before if fields[i] is None and _mostly(columns[i], _is_code)]
    for i, field in zip(reversed(codes), ("code", "unit")):
        fields[i] = field
    if title < width - 1 and _go_up(columns[-1]):
        fields[-1] = "pages"
    return fields


def _is_page(cell: str) -> bool:
    return bool(re.fullmatch(r"\d{1,5}", cell))


def _go_up(cells: list[str], each: bool = False) -> bool:
    """Whether the pages go up from line to line. each: with every line; else some may stay on the page of the one before (a
    part and its first chapter, a chapter and its first section)."""
    pages = [int(c) for c in cells if _is_page(c)]
    others = len(set(pages))
    return others >= 3 and pages == sorted(pages) and others * 2 >= len(pages) and (not each or others == len(pages))


def _starts_only(cells: list[str], heading: str) -> bool:
    """Whether a column of pages says where each chapter starts, rather than how long it is."""
    if not _mostly(cells, _is_page):
        return False
    return _go_up(cells) if "pages" not in _words(heading) else _go_up(cells, each=True) and sum(map(_is_page, cells)) >= 5


# ---------------------------------------------------------------------------
# Cells
# ---------------------------------------------------------------------------


def _count(cell: str) -> int | None:
    """How many: 25, 25 MCQs (1h 20m), 1,200, or 1-10. None for what says which ones instead: 11-25, or 1, 3, 5."""
    cell = re.sub(LENGTH, " ", re.sub(r"(?<=\d)(?:,(?=\d{3}\b)|\.0+\b)", "", cell.lower()))
    numbers = re.findall(r"\d+", re.sub(r"\(.*?\)", " ", cell)) or re.findall(r"\d+", cell)
    if len(numbers) == 2 and re.search(r"(?<!\d)1\s*(?:-|–|—|to)\s*[a-z]?\d", cell):
        del numbers[0]
    return int(numbers[0]) if len(numbers) == 1 else None


def _minutes(cell: str, heading: str, seconds: bool) -> int | None:
    """A length of time in minutes: 45, 45 min, 1.5 h, 1½ h, 1h 20m, 1h20, 2 x 45 min, 90 sec, or 1:20 (hours and minutes, or
    minutes and seconds)."""
    cell = re.sub(r"(?<=\d),(?=\d{3}\b)", "", cell.lower()).replace(",", ".")
    cell = re.sub(rf"(\d*)\s*({'|'.join(PARTS)})(?!\d)", lambda m: f" {int(m[1] or 0) + PARTS[m[2]]}", cell)
    several = re.search(r"(?<![\d.])(\d+)\s*[x×]\s*(?=\d)", cell)
    if several:
        return int(several[1]) * (_minutes(cell[several.end():], heading, seconds) or 0)
    clock = re.search(r"(\d+):(\d\d)(?::(\d\d))?\s*([hm])?", cell)
    if clock:
        a, b, short = int(clock[1]), int(clock[2]), clock[4] == "m" or seconds and clock[4] != "h"
        value = a * 60 + b + int(clock[3]) / 60 if clock[3] else a + b / 60 if short else a * 60 + b
    else:
        hours = re.search(r"(\d+(?:\.\d+)?)\s*h(?:rs?|ours?)?(?![a-z])", cell)
        mins = (re.search(r"(\d+(?:\.\d+)?)\s*m(?:ins?|inutes?)?(?![a-z])", cell)
                or hours and re.fullmatch(r"\s*(\d+)\W*", cell[hours.end():]))
        secs = re.search(r"(\d+(?:\.\d+)?)\s*s(?:ecs?|econds?)?(?![a-z])", cell)
        plain = re.search(r"\d+(?:\.\d+)?", cell)
        # "Ch. 1, pp. 3-20" isn't one, nor is a mere "3-20" if the column may be of pages ("Reading").
        other = set(re.findall(r"[a-z]+", cell)) - TIME - FILLERS or (
            re.search(r"\d\s*[-–—]\s*\d", cell) and not _words(heading) & TIME)
        if hours or mins or secs:
            value = sum(float(found[1]) * unit for found, unit in ((hours, 60), (mins, 1), (secs, 1 / 60)) if found)
        elif plain and not other:
            value = float(plain[0]) * (60 if _words(heading) & {"h", "hr", "hrs", "hour", "hours"} else 1)
        else:
            return None
    return max(1, round(value)) if value else 0


def _in_seconds(cells: list[str], heading: str) -> bool:
    """Whether a column's "8:05" is minutes and seconds: nobody watches eight hours of video for one module."""
    if re.search(r"\bh+:m+\b", heading.lower()):
        return False
    first = sorted(int(m[1]) for m in (re.fullmatch(r"(\d+):\d\d", c) for c in cells) if m)
    return any(re.fullmatch(r"\d+:\d\d:\d\d", c) for c in cells) or bool(first) and (
        first[-1] >= 10 or first[len(first) // 2] >= 5)


def _pages(cell: str) -> int | None:
    spans = [int(b) - int(a) + 1 for a, b in re.findall(r"(\d+)\s*(?:-|–|—|to)\s*(\d+)", cell)]
    return sum(spans) if spans and min(spans) > 0 else _count(cell)


def _state(cell: str) -> str | None:
    said = cell.lower().strip(" .!")
    if said in ("done", "x", "y", "✓", "✔", "true", "100%"):
        return "done"
    if said in ("new", "n", "false", "0%"):
        return "new"
    if "partial" in said or "progress" in said or re.fullmatch(r"\d+\s*%", said):
        return "partial"
    return coursemap.STATES.get(said)


def _score(cell: str, questions: int | None) -> dict | None:
    pair = re.search(r"\b(\d{1,5})\s*(?:/|of|out of)\s*(\d{1,5})\b", cell)
    if pair and 0 < int(pair[2]) and int(pair[1]) <= int(pair[2]):
        return {"correct": int(pair[1]), "total": int(pair[2])}
    share = re.fullmatch(r"(\d+(?:\.\d+)?)\s*%", cell)
    if share and float(share[1]) <= 100:
        n = questions or 100
        return {"correct": round(float(share[1]) / 100 * n), "total": n}
    return None


def _short(text: str, n: int = 24) -> str:
    return text if len(text) <= n else text[:n].rstrip() + "…"


# ---------------------------------------------------------------------------
# Units and modules
# ---------------------------------------------------------------------------


def _unit_name(text: str) -> tuple[str, str]:
    """A unit's code and title from how a row or cell names it: "Unit 2: Leases", "F2 Leases", "F2", "Leases"."""
    named, coded = UNIT_ROW.fullmatch(text), CODED.fullmatch(text)
    if named:
        code = f"U{named[2]}" if named[1].lower() == "unit" and named[2].isdigit() else f"{named[1].capitalize()} {named[2]}"
        return code, named[3].strip()
    if coded:
        return coded[1], coded[2]
    if text.isdigit():
        return f"U{text}", ""
    return (text, "") if _is_code(text) else ("", text)


def _lead(got: dict[str, str], title: str) -> str:
    """The code a row has, in a column for it or before its title."""
    coded = CODED.fullmatch(title)
    return got.get("code") or (coded[1] if coded else "")


class _Table:
    """A table's rows, gone through once: the units and exams found in them, and what couldn't be understood."""

    def __init__(self, headings: list[str], fields: list[str | None], body: list[tuple[int, list[str]]], book: bool):
        self.book = book
        self.headings: dict[str, str] = {}   # of the columns in use, by field
        self.at: dict[str, int] = {}         # and where each stands
        self.columns: list[dict] = []
        self.problems: list[dict] = []
        self.units: list[dict] = []
        self.exams: list[dict] = []
        self.covered = 0                     # how many units came before the last mini exam
        self.starts: list[tuple[int, dict | None]] = []  # the page a chapter starts on, in a table that gives only that
        left_out: list[str] = []
        for i, (heading, field) in enumerate(zip(headings, fields)):
            self._column(i, heading, field, next((c[i] for _, c in body if c[i]), ""))
        self.rows: list[tuple[int, dict, str, list[str]]] = []  # each one's line, cells by field, name, and cells in use
        for line, row in body:
            got, there = {f: row[i] for f, i in self.at.items()}, [c for c in row if c]
            code, title = got.get("code", ""), got.get("title", "")
            name = f"{code} {title}".strip() if UNIT_ROW.fullmatch(code) else title or there[0]
            self.rows.append((line, got, name, there))
        sums = {line for line, _, name, there in self.rows if _is_sum(name) or _is_sum(there[0])}
        cells = {f: [got[f] for line, got, *_ in self.rows if line not in sums] for f in self.at}
        self.seconds = {f: _in_seconds(cells[f], self.headings[f]) for f in self.at if f in TIMES}
        self.by_start = "pages" in cells and _starts_only(cells["pages"], self.headings["pages"])
        titles = cells.get("title", [])
        # Most titles start with a plain number: it is their code, then.
        self.numbered = _mostly([t for t in titles if not (UNIT_ROW.match(t) or NOT_CHAPTERS.match(t) or CODED.fullmatch(t))],
                                NUMBERED.fullmatch)
        # A row that names a unit and no more, unless every row does ("Unit 1 Leases" is then what a module is called).
        self.unit_rows = not _mostly([name for _, _, name, _ in self.rows], UNIT_ROW.fullmatch)
        # Such a row may also give what those under it add up to.
        self.unit_sums = self.unit_rows and any(
            UNIT_ROW.fullmatch(name) and self._adds_up(n) for n, (_, _, name, _) in enumerate(self.rows))
        self.lone_rows = "unit" not in self.at and len(self.at) > 1 and bool(body) and sum(map(bool, body[0][1])) == 1
        named = [got.get("unit") or name for line, got, name, _ in self.rows if line not in sums and (
            got.get("unit") or self.unit_rows and UNIT_ROW.fullmatch(name))]
        self.before = "Introduction" if named else "All chapters" if book else "All modules"  # what has no unit over it
        # The codes in the table: a unit without one isn't given any of them.
        self.taken = {_unit_name(x)[0] for x in named} | {_lead(got, name).split("-", 1)[0] for _, got, name, _ in self.rows}
        self.unit: dict | None = None
        self.unnamed = False  # whether its code was made up here ("Unit 1"), so that its modules' codes can say what it is
        self.once: dict[str, dict] = {}  # the units whose modules did, by the code they had before
        for n, (line, got, name, there) in enumerate(self.rows):
            if line in sums or book and NOT_CHAPTERS.match(name):
                left_out.append(name)
                self._starts_at(got, None)
            else:
                self._row(line, got, name, there, self._heads(n))
        self._pages_from_starts()
        for f, in_seconds in self.seconds.items():
            shown = next((c for c in cells[f] if re.fullmatch(r"\d+:\d\d", c)), "")
            if shown:
                a, b = map(int, shown.split(":"))
                self.report(None, shown, f"Times such as {shown} were read as "
                            + (f"{a} minutes {b} seconds." if in_seconds else f"{a} h {b} min."))
        if left_out:
            self.report(None, "", f"Left out, as not a {'chapter' if book else 'module'}: "
                        f"{', '.join(_short(x) for x in left_out[:8])}{' and more' if len(left_out) > 8 else ''}.")
        section = next((m["sections"][0] for u in self.units for m in u["modules"] if m.get("sections")), "")
        if section and "sections" not in self.at:
            self.report(None, section, f'Lines such as "{_short(section)}" were taken for the sections of a chapter.')
        empty = [u["title"] for u in self.units if not u["modules"]]
        if empty and len(empty) < len(self.units):
            self.report(None, "", f"Left out, as nothing is under it: {', '.join(_short(x) for x in empty[:8])}"
                        f"{' and more' if len(empty) > 8 else ''}.")
        untitled = [u["code"] for u in self.units if u["modules"] and u["title"] == u["code"]]
        if untitled:
            self.report(None, "", f"No title was given for {', '.join(untitled[:8])}"
                        f"{' and more' if len(untitled) > 8 else ''}, so the code stands in for it.")

    def report(self, line: int | None, text: str, message: str, suggestion: str = "") -> None:
        self.problems.append({"line": line, "text": _short(text, 80), "message": message, "suggestion": suggestion})

    def _column(self, i: int, heading: str, field: str | None, example: str) -> None:
        if field in (ONLY_COURSE if self.book else ONLY_BOOK):
            self.report(None, heading, f'The column "{heading}" isn\'t used: a {SAID[field]} belongs to a '
                        + ("course, and this is a book." if self.book else "book, and this is a course."),
                        "If that is wrong, say which of the two it is.")
            field = None
        elif field in self.at:
            self.report(None, heading, f'Two columns look like the {SAID[field]}, so "{heading or example}" isn\'t used.')
            field = None
        elif field is None and example:
            self.report(None, heading or example, f'The column "{heading}" isn\'t used.' if heading else
                        f"Column {i + 1} ({_short(example)}) has no heading, so it isn't used.",
                        "" if heading else "Name it in the first row, " + ("such as pages or questions." if self.book else
                                                                           "such as video time, MCQs or TBSs."))
        if field:
            self.at[field], self.headings[field] = i, heading
        self.columns.append({"heading": heading, "field": field, "said": SAID.get(field or "", "")})

    def _heads(self, n: int) -> bool:
        """Whether a row is a unit's although it holds more than the unit's name."""
        name, below = self.rows[n][2], self.rows[min(n + 1, len(self.rows) - 1)]
        code = _lead(self.rows[n][1], name)
        if code and re.match(re.escape(code) + "[-.]", _lead(below[1], below[2])):
            return not self.book  # F1 over F1-M1 (but 4.1 is a section of a book's chapter 4)
        # (A unit there is already isn't begun again by its review.)
        return self.unit_sums and bool(UNIT_ROW.fullmatch(name)) and not self._is_there(name)

    def _is_there(self, name: str) -> bool:
        code = _unit_name(name)[0]
        return code in self.once or any(u["code"] == code for u in self.units)

    def _adds_up(self, n: int) -> bool:
        """Whether the numbers in a unit's row are those of the rows under it, up to the next unit, added up."""
        own, total = self._numbers(self.rows[n][1]), dict.fromkeys(COUNTS + TIMES, 0)
        unit = _unit_name(self.rows[n][2])[0]
        for k, (_, got, name, _) in enumerate(self.rows[n + 1:], start=1):
            if UNIT_ROW.fullmatch(name) and _unit_name(name)[0] != unit:
                break
            for f, x in self._numbers(got).items():
                total[f] += x
            if len(own) + k > 2 and all(abs(total[f] - x) <= (k if f in TIMES else 0) for f, x in own.items()):
                return bool(own)
        return False

    def _numbers(self, got: dict[str, str]) -> dict[str, int]:
        return {f: (_minutes(cell, self.headings[f], self.seconds[f]) if f in TIMES else _count(cell)) or 0
                for f, cell in got.items() if cell and f in COUNTS + TIMES}

    def _row(self, line: int, got: dict[str, str], name: str, there: list[str], heads: bool) -> None:
        """One row: a unit on a line of its own, an exam, or a module. heads: see _heads."""
        named_unit = got.get("unit") or got.get("unit_title")
        numbers = [f for f, cell in got.items() if cell and f in COUNTS + TIMES]
        if not named_unit and (heads or not numbers and (
                self.unit_rows and UNIT_ROW.fullmatch(name) or self.lone_rows and len(there) == 1)):
            code, title = _unit_name(name)
            code = code or _unit_name(got.get("code", ""))[0]
            self._begin(code, title, not code or bool(UNIT_ROW.fullmatch(name)))
            self._starts_at(got, None)
            return
        title, code = got.get("title", ""), got.get("code", "")
        lead = _lead(got, title)
        if named_unit:
            unit_name = got.get("unit") or ""
            unit_code, unit_title = _unit_name(unit_name)
            self._begin(unit_code, got.get("unit_title") or unit_title, not unit_code or bool(UNIT_ROW.fullmatch(unit_name)))
            if not title and not code:
                return  # its modules follow on the next lines
        if re.fullmatch(r"[A-Za-z]+\d+-\S+", lead):
            self._by_code(lead.split("-", 1)[0], bool(named_unit))
        elif self.unit is None:
            self._begin("", self.before)
        chapter = self.unit["modules"][-1] if self.book and self.unit["modules"] else None
        section = re.fullmatch(r"(\d+)\.\d+((?:\.\d+)*)", lead)
        # (A chapter without a number of its own has that of its sections.)
        under = chapter and section and (chapter["code"] == f"Ch{int(section[1]):02d}" if chapter["code"] else
                                         chapter.get("sections", [lead])[0].startswith(f"{section[1]}."))
        if under and not numbers and (self.by_start or not got.get("pages")):
            if not section[2]:  # one of the chapter's own (4.2), with nothing to say but where it starts
                chapter.setdefault("sections", []).append(title if title.startswith(lead) else f"{lead} {title}".strip())
        elif not title and not code:
            self.report(line, " | ".join(there), "This row has no title, so it was left out.")
        elif not self.book and EXAM.fullmatch(title):
            self._exam(line, got, title, code, there)
        else:
            code, title = self._module_name(code, title)
            m = {"code": code, "title": title or code}
            for f, cell in got.items():
                self._cell(m, f, cell, line, there)
            self._starts_at(got, m)
            self.unit["modules"].append(m)

    def _by_code(self, code: str, named: bool) -> None:
        """Go on with the unit that a module's own code names: F1-M2 is one of F1's. Under a unit whose code isn't in the
        table ("Unit 1 Leases", or a title), it is that one, unless it holds another's modules. named: the row says itself
        which unit it belongs to."""
        unit = self.unit
        others = {m["code"].split("-", 1)[0] for m in unit["modules"]} - {"", unit["code"], code} if unit else set()
        if unit and self.unnamed and not others:
            same_number = re.sub(r"\D", "", unit["code"]) == re.sub(r"\D", "", code)
            if same_number and not unit["modules"] and not self._is_there(code):
                self.once[unit["code"]], self.unnamed = unit, False
                unit.update(code=code, title=code if unit["title"] == unit["code"] else unit["title"])
        elif not named and (not unit or unit["code"] != code):
            self._begin(code, "")

    def _begin(self, code: str, title: str, unnamed: bool = False) -> None:
        """Go on with a unit: one there is already, or a new one. unnamed: its code isn't in the table."""
        self.unnamed = unnamed and code not in self.once
        self.unit = self.once.get(code) or next(
            (u for u in self.units if (u["code"] == code if code else u["title"] == title)), None)
        if self.unit is None:
            if not code:
                first = len(self.units) + 1 if self.units or "U1" not in self.taken else 0  # (an introduction to Unit 1)
                code = next(f"U{n}" for n in count(first) if f"U{n}" not in self.taken and not self._is_there(f"U{n}"))
            self.unit = {"code": code, "title": title or code, "modules": []}
            self.units.append(self.unit)

    def _module_name(self, code: str, title: str) -> tuple[str, str]:
        """A module's code and title, from a column of codes or from how its title starts."""
        named, coded, plain = MODULE_ROW.fullmatch(title), CODED.fullmatch(title), NUMBERED.fullmatch(title)
        if code:
            if coded and coded[1] == code:
                title = coded[2]
            named = MODULE_ROW.fullmatch(code)
            code = named[1] if named and not named[2] else code
        elif named and not (self.unit_rows and UNIT_ROW.fullmatch(title) and self._is_there(title)):  # ("Unit 1 review")
            code, title = named[1], named[2] or title
        elif coded:
            code, title = coded[1], coded[2]
        elif plain and (plain[2] or self.numbered):
            code, title = plain[1], plain[3]
        if code.isdigit():
            code = f"Ch{int(code):02d}" if self.book else f"{self.unit['code']}-M{int(code)}"
        return code, title

    def _exam(self, line: int, got: dict[str, str], title: str, code: str, there: list[str]) -> None:
        minutes = next((_minutes(got[f], self.headings[f], self.seconds[f]) for f in TIMES if got.get(f)), None)
        exam = {"code": code, "title": title, "minutes": minutes}
        if SIMULATED.search(title):
            exam["simulated"] = True
        else:
            exam.update(after=self.unit["code"], covers=[u["code"] for u in self.units[self.covered:]])
            self.covered = len(self.units)
        if minutes and minutes <= coursemap.MOST:
            self.exams.append(exam)
        else:
            self.report(line, " | ".join(there), f"{title} has no time, so it was left out.",
                        "Add it with the minutes it takes.")

    def _cell(self, m: dict, f: str, cell: str, line: int, there: list[str]) -> None:
        """One cell, put on its module as the number, time, state or score it is; reported when it isn't one."""
        if f in ("title", "code", "unit", "unit_title") or cell.lower() in NOTHING or f == "pages" and self.by_start:
            return
        if f == "sections":
            value = [s.strip() for s in re.split(r"[;\n]", cell) if s.strip()]
        elif f == "state":
            value = _state(cell)
        elif f == "first_attempt":
            value = _score(cell, m.get("mcqs") or m.get("questions"))
        elif f in TIMES:
            value = _minutes(cell, self.headings[f], self.seconds[f])
        else:
            value = _pages(cell) if f == "pages" else _count(cell)
        if value is None or isinstance(value, int) and value > coursemap.MOST:
            self.report(line, " | ".join(there), f'"{_short(cell)}" isn\'t a {SAID[f]}, so {m["title"]} was taken without it.')
        elif value:
            m[f] = value

    def _starts_at(self, got: dict[str, str], module: dict | None) -> None:
        if self.by_start and _is_page(got["pages"]):
            self.starts.append((int(got["pages"]), module))

    def _pages_from_starts(self) -> None:
        for (start, module), (end, _) in zip(self.starts, self.starts[1:]):
            if module is not None:
                module["pages"] = max(1, end - start)
        if self.starts and self.starts[-1][1] is not None:
            last = self.starts[-1][1]["title"]
            self.report(None, last, f"The table says where each chapter starts, so how long the last one ({last}) is isn't "
                        "known.", "Add its pages.")
