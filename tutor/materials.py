"""A study material as the app keeps it.

Each file becomes a JSON record: the text of its pages, a map of what is where, and what couldn't be read. The tutor
never sees whole books at once: it gets a compact map, then searches and reads pages through its tools (see search.py).

build_record makes a record from what was read of a file (see kinds.py). Records made by earlier versions of the app
hold less; `upgrade` fills them in as they are loaded, so nothing ever has to be added again.
"""

from __future__ import annotations

import itertools
import re
import unicodedata
from collections import Counter
from functools import cache
from pathlib import Path
from textwrap import shorten
from typing import Iterable

from .kinds import KINDS
from .pdf import pdf_pages  # noqa: F401 - the tutor's tools take it from here
from .text import TYPED, cut, has_text, plain
from .words import MARKS, SMALL, fold, in_line, is_spaced, number_of, split

VERSION = 2            # of a record. Version 1, which carries no number, has the text of the pages and little else.
READER = 2             # of the code that reads files: a record read by an older one is looked over again (see ingest.py)
LONG_PAGE = 6000       # a page of a text file longer than this dates from before long paragraphs were cut up
ROLES = ("textbook", "questions", "answers", "questions+answers", "notes", "slides", "reading", "other")
MAX_OUTLINE = 1000     # of the headings that are found in a text; what a file itself lists may be more
DEEPEST = 6            # level of a heading: what is deeper is put there with the others


# ---------------------------------------------------------------------------
# What is where: the number printed on each page, its heading, the file's outline
# ---------------------------------------------------------------------------

_COUNTED_RE = re.compile(r"(?:question|problem|exercise|example|item|slide|chapter|section|canto|unit|module|part|week|figure|"
                         r"table|no\.?|#|of|/)\s*$", re.IGNORECASE)


def _at_edges(text: str) -> set[int]:
    """The numbers a page starts or ends with, near its top and its foot: one of them may be its page number."""
    lines = [line.strip() for line in text.partition(f"\n{TYPED}\n")[0].split("\n") if line.strip()]
    found = set()
    for line in lines[:2] + lines[-2:]:
        if len(line) > 200:
            continue
        # (Behind it may come the number of the chapter, or section: "14 1 • Role of accounting".)
        if m := re.match(r"(\d{1,4})(?=$|\s+(?:\d{1,2}(?:\.\d{1,2})*\s*)?[^\d\s]|\s*[|·•–—-])", line):
            found.add(int(m[1]))
        if (m := re.search(r"(?:^|\s)(\d{1,4})$", line)) and not _COUNTED_RE.search(line[:m.start(1)]):
            found.add(int(m[1]))
    return found


def printed_numbers(pages: list[str]) -> list[str] | None:
    """The number printed on each page of a PDF that doesn't say it in its own page labels, "" for a page before the
    first; None where the pages have no numbers."""
    seen = [_at_edges(text) for text in pages]
    shifts = Counter(number - place for place, numbers in enumerate(seen, start=1) for number in numbers)
    shift, votes = max(shifts.items(), key=lambda s: s[1], default=(0, 0))
    numbered = sum(place + shift > 0 for place in range(1, len(pages) + 1))
    # (Begun in the second half, they are the last one's of several files bound into one.)
    if votes < 5 or 2 * votes < numbered or 2 * numbered < len(pages):
        return _numbers_by_chapter(pages)
    return [str(place + shift) if place + shift > 0 else "" for place in range(1, len(pages) + 1)]


# "3-12" or "F3-12", but not "E4-13", which is an exercise.
_IN_CHAPTER = r"(?!(?:B?E|EX|PR?|QS?)\d)([A-Z]{0,3}\d{1,2}|[A-Z]{1,3})([-\u2010-\u2013])(\d{1,3})"
_CHAPTER_FIRST_RE, _CHAPTER_LAST_RE = re.compile(rf"{_IN_CHAPTER}(?=$|\s)"), re.compile(rf"(?:^|\s){_IN_CHAPTER}$")


def _numbers_by_chapter(pages: list[str]) -> list[str] | None:
    """The same for a book that counts the pages of each chapter anew: "3-12" is page 12 of chapter 3."""
    seen: list[dict[tuple[str, int], str]] = []  # what may be a page's number, each with the dash it has
    for text in pages:
        lines, found = [line.strip() for line in text.split("\n") if line.strip()], {}
        for line in (line for line in lines[:2] + lines[-2:] if len(line) <= 200):
            for m in filter(None, (_CHAPTER_FIRST_RE.match(line), _CHAPTER_LAST_RE.search(line))):
                if not _COUNTED_RE.search(line[:m.start(1)]):
                    found[m[1], int(m[3])] = m[2]
        seen.append(found)
    # It is one if the pages around it go on from it.
    known = {i: number for i, found in enumerate(seen) for number in found
             if any(0 <= i + d < len(seen) and (number[0], number[1] + d) in seen[i + d] for d in (-2, -1, 1, 2))}
    if len(known) < 5 or 2 * len(known) < len(pages) - min(known):
        return None
    printed, before = [""] * len(pages), -1
    for i, (chapter, n) in known.items():
        # The pages that lead up to it have theirs, too: the first one of a chapter often doesn't show it.
        fits = before < 0 or known[before][0] != chapter or n - known[before][1] == i - before
        for back in range(min(n, i - before) if fits else 1):
            printed[i - back] = f"{chapter}{seen[i][chapter, n]}{n - back}"
        before = i
    return printed


_PAGE_SUFFIX_RE = re.compile(r"[\s·•|\-–—]*\bpage\s+\d+\s*$", re.IGNORECASE)


def page_label(text: str, number: str = "") -> str:
    """The page's running header or heading (its first line with words in it), without the page number. number: the one
    printed on the page, where it is known: a header can have it at either end."""
    for line in text.split("\n"):
        line = line.strip().lstrip("#").strip()
        if number and (line.startswith(number) or line.endswith(number)):
            line = re.sub(rf"^{re.escape(number)}(?!\w)|(?<!\w){re.escape(number)}$", "", line).strip()
        if len(line) < 4 or sum(c.isalpha() for c in line) < 3:
            continue
        line = _PAGE_SUFFIX_RE.sub("", line[:300])  # (it would look at a long row of dashes from every one of them)
        line = re.sub(r"\s+", " ", line).strip(" ·•|-–—")
        return line[:100]
    return ""


_NUMBER = (r"\d{1,3}|(?=[ivxlc])c{0,3}(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})"
           r"|one|two|three|four|five|six|seven|eight|nine|ten")
_RANKS = {"part": 1, "volume": 1, "book": 1, "unit": 2, "module": 2, "week": 2, "act": 2, "chapter": 3, "canto": 3,
          "lecture": 3, "lesson": 3, "session": 3, "topic": 3, "appendix": 3, "section": 4, "scene": 4}
_WORDS = "|".join(_RANKS)
# How the title of a numbered part begins: "Unit 2", "3", "3.1".
_NUMBERED_RE = re.compile(rf"(?:(?P<word>(?i:{_WORDS}))\s+(?:(?i:{_NUMBER})|[A-Z])"
                          r"|(?P<digits>\d{1,3}(?:\.\d{1,3})*)\.?)(?!\w)")

_ENDS_IN_NUMBER_RE = re.compile(r"(?<=[\s.·•…_])(?:(?:pp?|pg|[Pp]age)\.?\s*)?(\d{1,4}|[ivxl]{1,6})$")
# "Chapter 4" and "Page 1 of 20" end in a number too.
_NO_ENTRY_RE = re.compile(rf"(?i:{_WORDS}|page|(?:page\s+)?\d+\s*(?:of|/))")
_PAGE_REF_RE = re.compile(r"\b(?:p\.|pp\.|page)\s*\d+", re.IGNORECASE)
CONTENTS_CHARS = 4000


def _contents_lines(text: str) -> list[tuple[str, str]]:
    """The entries of a contents page: (title, the page it names). Empty for any other page: only a contents page is
    mostly lines that end in numbers, and in numbers that rise."""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    widest, found, begun, joined = max(map(len, lines), default=0), [], "", 0
    for line in lines:
        m = _ENDS_IN_NUMBER_RE.search(line) if len(line) < 200 else None
        title = line[:m.start()].strip(" .·•…_") if m else ""
        if not any(map(str.isalpha, title)) or _NO_ENTRY_RE.fullmatch(title):
            begun = line
            continue
        # The line before may be the beginning of this title: a number and as many words as there was room for.
        first = _NUMBERED_RE.match(begun)
        bare = first is not None and first.end() == len(begun)
        if begun and (line[0].islower() or first and not _NUMBERED_RE.match(line) and (bare or 2 * len(begun) >= widest)):
            title, joined = f"{begun}{':' if bare else ''} {title}", joined + 1
        found.append((title, m[1]))
        begun = ""
    numbers = [int(n) for _, n in found if n.isdigit()]
    rising = sum(a <= b for a, b in zip(numbers, numbers[1:]))
    return found if len(found) >= 5 and 2 * len(found) >= len(lines) - joined and rising >= 0.8 * (len(numbers) - 1) else []


# "p. 8", with what stands between it and the title before: "Guide .... p. 8", "Quiz (pp. 12-14)".
_ROW_REF_RE = re.compile(r"[\s.·•…_,:(–—-]*\b(?:pp?|pg|pages?)\.?\s*(\d{1,4})(?:\s*[–—-]\s*\d{1,4})?\)?(?!\w)", re.IGNORECASE)


def _contents_rows(text: str) -> list[tuple[str, int, int]]:
    """The entries of a contents page that names each part on a line of its own, and on the next where the things in it
    begin ("Guide p. 8 · Quick reference p. 19 · Questions p. 31"): (title, page, level). Empty for any other page."""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    found: list[tuple[str, int, int]] = []
    used, widest, above = 0, 0, ""
    for line in lines:
        *cells, rest = _ROW_REF_RE.split(line)
        titles = [cell.strip(" ·•|,;–—-") for cell in cells[::2]]
        if not titles or any(map(str.isalpha, rest)) or not all(len(t) <= 80 and any(map(str.isalpha, t)) for t in titles):
            above = f"{above} {line}" if above and line[0].islower() else line  # a title may go on on the next line
            continue
        numbers = [int(n) for n in cells[1::2]]
        if above:
            found.append((above, numbers[0], 1))
        found += [(title, n, 2) for title, n in zip(titles, numbers)]
        used, widest, above = used + 1 + bool(above), max(widest, len(titles)), ""
    parts, numbers = sum(level == 1 for _, _, level in found), [n for _, n, _ in found]
    rising = sum(a <= b for a, b in zip(numbers, numbers[1:]))
    listed = parts > 1 and widest > 1 and 2 * used >= len(lines) and rising >= 0.8 * (len(numbers) - 1)
    return found if listed and len(found) - parts >= 5 else []


def _contents_pages(pages: list[str]) -> list[int]:
    """Where the table of contents is: the first run of such pages near the front."""
    out: list[int] = []
    for n, text in enumerate(pages[:25], start=1):
        if _contents_lines(text) or len(_PAGE_REF_RE.findall(text)) >= 5:
            out.append(n)
        elif out:
            break
    return out


def find_contents(pages: list[str], listed: list[int]) -> str:
    """The text of the contents pages, as much of it as is of use at a glance."""
    text = "\n".join(pages[n - 1] for n in listed)
    if len(text) <= CONTENTS_CHARS:
        return text
    return text[:text.rfind("\n", 0, CONTENTS_CHARS) + 1 or CONTENTS_CHARS] + "(The contents page goes on.)"


def _squeezed(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.lower().replace("&", "and"))


def _whole_numbers(entries: list[tuple[str, str]]) -> list[tuple[str, int]]:
    """The entries of a contents page with the pages they name. Digits printed a little apart ("Wages 11 4") leave the
    first of them in the title, and a number that falls back; they are put together again where that fits."""
    out, before = [], 0
    for i, (title, digits) in enumerate(entries):
        n, m = int(digits), re.search(r"\s(\d{1,3})$", title)
        if n < before and m and not _NUMBERED_RE.fullmatch(title):
            whole = int(m[1] + digits)
            if before <= whole <= next((int(d) for _, d in entries[i + 1:] if int(d) > before), 9999):
                title, n = title[:m.start()], whole
        out.append((title, n))
        before = n
    return out


def _levels(titles: list[str]) -> list[int]:
    """How deep each entry of a contents page stands (1 is the top), as far as the numbers in front of the titles tell."""
    found = [_NUMBERED_RE.match(title) for title in titles]
    ranks = [0 if m is None else _RANKS[m["word"].lower()] if m["word"] else 3 + min(m["digits"].count("."), 3) for m in found]
    top = min(filter(None, ranks), default=1)
    parts = [i for i, rank in enumerate(ranks) if rank == top]
    # An entry without a number is what a part holds, if such a one follows most of the parts. Or it is a chapter, over
    # sections of several ("1.1", "2.1"). Or else it stands beside the highest: a preface, an index, a chapter's summary.
    held = 2 * sum(i + 1 < len(ranks) and not ranks[i + 1] for i in parts) > len(parts)
    chapters = top > 3 and len({m["digits"].split(".")[0] for m in found if m and m["digits"]}) > 1
    ranks = [rank or (9 if held and i > parts[0] else 3 if chapters and not held else top) for i, rank in enumerate(ranks)]
    order = sorted(set(ranks))
    return [order.index(rank) + 1 for rank in ranks]


def _shift(entries: list[tuple[str, int]], pages: list[str], listed: list[int]) -> int | None:
    """How far a file's own page numbers are ahead of those its contents pages name: what puts most of the titles on the
    page they name. None if that is too few of them."""
    asked = [(key, n) for title, n in entries if len(key := _squeezed(title)[:40]) > 3]
    asked = asked[::len(asked) // 200 + 1]
    # A chapter begins at the top of a page, which says what to try; its sections, anywhere on one.
    tops = [(place, _squeezed(text[:400])) for place, text in enumerate(pages, start=1) if place not in listed]
    near = Counter(place - n for key, n in asked for place, top in tops if key in top)
    whole = cache(lambda place: _squeezed(pages[place - 1]))
    votes = {shift: sum(0 < n + shift <= len(pages) and key in whole(n + shift) for key, n in asked)
             for shift in sorted(near, key=lambda shift: (-near[shift], shift))[:5]}
    best = max(votes, key=votes.__getitem__, default=0)
    return best if votes and votes[best] >= max(3, 0.4 * len(asked)) else None


def _from_contents(pages: list[str], listed: list[int]) -> list[dict]:
    """The contents pages as an outline, provided their entries are found where they say."""
    rows = [row for at in listed for row in _contents_rows(pages[at - 1])]
    entries, levels = [(title, n) for title, n, _ in rows], [level for _, _, level in rows]
    # (What is said to be in every part, "Guide" or "Questions", need not be printed on its page: the parts' titles are.)
    parts = [e for e, level in zip(entries, levels) if level == 1]
    shift = _shift(parts if len(parts) > 2 else entries, pages, listed)
    if shift is None:
        entries = _whole_numbers([(title, n) for at in listed for title, n in _contents_lines(pages[at - 1]) if n.isdigit()])
        levels = _levels([title for title, _ in entries])
        shift = _shift(entries, pages, listed)
    if shift is None:
        return []
    return [{"t": title[:200], "p": n + shift, "l": level}
            for (title, n), level in zip(entries, levels) if 0 < n + shift <= len(pages)]


_HEADING_RE = re.compile(rf"(?P<word>(?i:{_WORDS}))\s+(?P<number>(?i:{_NUMBER})|[A-Z](?!\.[A-Z]\b))"
                         r"(?:\s*[:.–—-]\s*(?P<title>.*)|\s+[^a-z\s].*)?")


# What a title doesn't end with: there is more of it on the next line.
_OPEN_RE = re.compile(r"[,;:–—-]$|\b(?:the|an?|of|and|or|to|in|for|with|by|is|are|on|from)$")


def _reads_as_title(line: str) -> bool:
    """Whether a line under a bare "Chapter 4" is the chapter's name, and not the first line of its text."""
    words = re.findall(r"[^\W\d_]{4,}", line)
    return 2 < len(line) <= 80 and line[-1] not in ".,;:" and 2 * sum(w[0].isupper() for w in words) >= max(len(words), 1)


def _keeps_spaces(pages: list[str]) -> bool:
    """Whether a line that was broken where the page ends kept the space there, and one that ends by itself has none: the
    PDFs of some programs read like that."""
    broken, lines = sum(text.count(" \n") for text in pages), sum(text.count("\n") for text in pages)
    return 0.3 * lines < broken < 0.95 * lines


def _whole_title(lines: list[str], at: int, spaces: bool) -> str:
    """The title that begins on this line, with the rest of it from the next ones. spaces: see _keeps_spaces."""
    title, after = lines[at].strip(), next(filter(None, map(str.strip, lines[at + 1:])), "")
    if spaces:
        longest = len(title) + 20  # the first line is as long as a title's gets: more is the text under it
        for line, following in itertools.pairwise(lines[at:at + 4]):
            if not line.endswith((" ", "-")) or len(following) > longest or _SECTION_RE.fullmatch(following.strip()):
                break
            title += ("" if title.endswith("-") else " ") + following.strip()
    elif (_OPEN_RE.search(title) or len(title) > 50) and _reads_as_title(after) \
            and not _HEADING_RE.fullmatch(after) and not _SECTION_RE.fullmatch(after):
        title = f"{title} {after}"
    return title


_SPACED_RE = re.compile(rf"({_WORDS})({_NUMBER})", re.IGNORECASE)


def _closed_up(line: str) -> str:
    """"C A N T O I I I", as some headings are set, as "CANTO III". Any other line as it is."""
    m = _SPACED_RE.fullmatch(line.replace(" ", "")) if is_spaced(line) else None
    return f"{m[1]} {m[2]}" if m else line


def _lists_parts(lines: list[str]) -> bool:
    """Whether a page names the parts one after the other, as contents without page numbers do: none of them begins there."""
    named = {(m["word"].lower(), m["number"].lower()) for line in lines
             if 0 < len(line) <= 100 and (m := _HEADING_RE.fullmatch(line))}
    return len(named) > 3 and 3 * len(named) >= sum(map(bool, lines))


def _numbered_headings(pages: list[str], kind: str, listed: list[int]) -> list[dict]:
    """The lines that read "Chapter 4", "CANTO VII" or "Week 3: Bonds" and stand by themselves: at the top of a PDF's
    page, or between blank lines in other files."""
    found: list[dict] = []
    last: dict[str, str] = {}
    spaces = _keeps_spaces(pages)
    for n, text in enumerate(pages, start=1):
        if n in listed:
            continue
        lines = [_closed_up(line.strip()) for line in text.split("\n")]
        filled = [i for i, line in enumerate(lines) if line]
        for i in filled[:4] if kind == "pdf" else filled:
            m = _HEADING_RE.fullmatch(lines[i]) if len(lines[i]) <= 100 else None
            if m is None or (m["title"] or "")[-1:] in tuple(",;:") or (kind != "pdf" and i and lines[i - 1]):
                continue
            if _lists_parts(lines):
                break
            word, number = m["word"].lower(), m["number"].lower()
            if last.get(word) == number:  # the same chapter's header on its next page
                continue
            last[word], title = number, _whole_title(text.split("\n"), i, spaces)
            if m.end("number") == len(lines[i]):  # its name may be on the line below
                after = next((lines[j] for j in filled if j > i), "")
                title = lines[i]
                if _reads_as_title(after) and not _HEADING_RE.fullmatch(after):
                    title = f"{title}: {after}"
            found.append({"t": title, "p": n, "l": _RANKS[word]})
    if len(found) > 300:
        found = [e for e in found if e["l"] < 4]
    ranks = sorted({e["l"] for e in found})
    return [{**e, "l": ranks.index(e["l"]) + 1} for e in found] if len(found) <= MAX_OUTLINE else []


# "4.2 Depreciation", "4.2.1. Straight line": how a book numbers its sections.
_SECTION_RE = re.compile(r"(?P<digits>\d{1,3}(?:\.\d{1,2}){1,5})\.?\s+(?P<title>[“\"'‘(¿¡]?[^\W\d_].{2,})")
MOST_SECTIONS = 300


def _numbered_sections(pages: list[str], kind: str, listed: list[int]) -> list[dict]:
    """The lines that read "4.2 Depreciation", where their numbers go on from one to the next through the file. A line of
    text or of figures can begin with such a number too, so it is the longest run of them that counts."""
    found: list[tuple[tuple[int, ...], int, int]] = []  # (4, 2), its page and its line there
    for n, text in enumerate(pages, start=1):
        here = []
        lines = [line.strip() for line in text.split("\n")] if n not in listed else []
        for i, line in enumerate(lines):
            m = _SECTION_RE.fullmatch(line) if len(line) <= 110 and line[-1:] not in tuple(".,;:") else None
            if m and not m["title"].lstrip("“\"'‘(¿¡")[:1].islower() and (kind == "pdf" or not i or not lines[i - 1]):
                here.append((tuple(map(int, m["digits"].split("."))), n, i))
        lists = {i for _, _, i in here if {i - 1, i + 1} <= {j for _, _, j in here}}  # three under each other: a list of them
        found += [e for e in here if lists.isdisjoint((e[2] - 1, e[2], e[2] + 1))]

    longest: dict[tuple[int, ...], tuple[int, int]] = {}  # by number, and by what numbers begin with: (how long, where it ends)
    ends: dict[tuple[int, ...], tuple[int, int]] = {}
    before: list[int | None] = []
    for at, (number, _, _) in enumerate(found):
        *of, last = number
        # After 4.2.1 comes 4.2.2, 4.3 or 5.1, whatever was in between; and after 4.2 also 4.2.1. (One or two may be missing.)
        runs = [longest.get((*of, last - back)) for back in (1, 2, 3)]
        if last <= 3:
            runs += [ends.get(tuple(of)), *(longest.get((*of[:-1], of[-1] - back)) for back in (1, 2))]
        length, end = max(filter(None, runs), key=lambda run: run[0], default=(0, None))
        before.append(end)
        if last <= 3 or length:
            for part in (number[:k] for k in range(1, len(number) + 1)):
                longest[part] = max(longest.get(part, (0, 0)), (length + 1, at), key=lambda run: run[0])
            ends[number] = max(ends.get(number, (0, 0)), (length + 1, at), key=lambda run: run[0])
    length, end = max(ends.values(), key=lambda run: run[0], default=(0, None))
    kept = []
    while length >= 5 and end is not None:
        kept.append(found[end])
        end = before[end]

    if kept and kept[0][1] - kept[-1][1] < 0.3 * len(pages):  # one part of the file has them, and the others don't
        kept = []
    kept.reverse()
    deepest = max((len(number) for number, _, _ in kept), default=0)
    while len(kept) > MOST_SECTIONS and deepest > 2:
        deepest -= 1
        kept = [e for e in kept if len(e[0]) <= deepest]
    depths, spaces = sorted({len(number) for number, _, _ in kept}), _keeps_spaces(pages)
    return [{"t": _whole_title(pages[n - 1].split("\n"), i, spaces)[:200], "p": n, "l": depths.index(len(number)) + 1}
            for number, n, i in kept[:MAX_OUTLINE]]


MOST_ON_A_SLIDE = 150  # words


def _slide_titles(pages: list[str], labels: list[str]) -> list[dict]:
    """The first line of each page as an outline, where they read as titles: slides saved as a PDF. In a book most
    pages start in the middle of a sentence, or with one of a few headers, and there is more on them."""
    if sorted(len(text.split()) for text in pages)[len(pages) // 2] > MOST_ON_A_SLIDE:
        return []
    named = [(n, label) for n, label in enumerate(labels, start=1) if label]
    titles = [(n, label) for n, label in named if len(label) <= 60 and not label[0].islower()
              and not label.endswith(".") and not _OPEN_RE.search(label)]
    if len(titles) < 0.7 * len(named) or 2 * len({label for _, label in titles}) < len(titles):
        return []
    return [{"t": label, "p": n, "l": 1} for i, (n, label) in enumerate(titles) if not i or titles[i - 1][1] != label]


def _headers(labels: list[str]) -> dict[str, list[int]]:
    """The lines that head more than one page, with the pages. The book's own name isn't one of them: many books print
    it on every other page, facing the chapter's."""
    where: dict[str, list[int]] = {}
    for n, label in enumerate(labels, start=1):
        if label:
            where.setdefault(label, []).append(n)
    return {label: at for label, at in where.items() if len(at) > 1 and not (
        4 * len(at) > len(labels) and 4 * at[0] <= len(labels) + 3 and 4 * at[-1] >= 3 * len(labels))}


def _running_headers(labels: list[str]) -> list[dict]:
    """The headers printed over several pages, each where it first comes."""
    found = []
    for label, at in _headers(labels).items():
        first = at[0]
        for n, after in zip(at, [*at[1:], 10**9]):
            if after - n > 6:  # it stops here; the same words further on ("Exercises") are another part's
                if n > first:
                    found.append({"t": label, "p": first, "l": 1})
                first = after
    return sorted(found, key=lambda e: e["p"])


def find_outline(pages: list[str], labels: list[str], kind: str, listed: list[int]) -> tuple[list[dict], str | None]:
    """(what is where, how that was found) for a file that brings no outline of its own: from its contents pages
    (`listed`), the headings of its chapters and numbered sections, its slides' titles, or its running headers. Nothing at
    all rather than first lines of body text."""
    chapters, sections = _numbered_headings(pages, kind, listed), _numbered_sections(pages, kind, listed)
    deepest = max((e["l"] for e in chapters), default=0) if sections else 0
    # (A chapter begins at the top of its page, before the sections on it.)
    headings = sorted([*chapters, *({**e, "l": e["l"] + deepest} for e in sections)], key=lambda e: e["p"])
    ways = [("headings", headings)]
    if kind == "pdf":
        ways = [("contents", _from_contents(pages, listed)), *ways, ("headings", _slide_titles(pages, labels)),
                ("headers", _running_headers(labels))]
    return next(((outline[:MAX_OUTLINE], way) for way, outline in ways if len(outline) > 1), ([], None))


def _nested(outline: list[dict]) -> list[dict]:
    """The contents that a file gives, but where it has them all side by side, as many e-books do, with the cantos under the
    part that they are in: what begins again at 1 ("CANTO I") belongs to the title before it ("PURGATORY", "BOOK II")."""
    top = min((e["l"] for e in outline), default=1)
    numbers = {i: w if "#" in (w := number_of(e["t"])) else "" for i, e in enumerate(outline) if e["l"] == top}
    first = next((w for w, times in Counter(numbers.values()).most_common() if times > 1 and w.endswith("#1")), None)
    holders, last = set(), -1
    for i, w in numbers.items():
        if w == first:
            between = [k for k in numbers if last < k < i]
            # (What stands before the first chapter of a book may be its preface: that has pages of its own.)
            of = [k for k in between if numbers[k]] or between[-1:]
            holders.update(k for k in of if last >= 0 or numbers[k] or outline[k]["p"] >= outline[i]["p"] - 1)
            if last >= 0 and not of:
                return outline  # nothing says where the one part ends and the other begins
        if first and w.startswith(first[:-1]):
            last = i
    end = next((i for i in numbers if i > last), len(outline))
    deeper = [{**e, "l": e["l"] + (min(holders, default=end) < i < end and i not in holders)} for i, e in enumerate(outline)]
    return outline if deeper == outline else _nested(deeper)  # (once more, for volumes of books of chapters)


def _sections(outline: list[dict], count: int) -> list[dict]:
    """The outline as runs of pages, the form the course map's drafts are made from (and all that the version of the app
    before this one knows)."""
    out = []
    for i, e in enumerate(outline):
        after = next((x["p"] for x in outline[i + 1:] if x["l"] <= e["l"]), count + 1)
        out.append({"label": e["t"], "start": e["p"], "end": max(e["p"], after - 1)})
    return out


# ---------------------------------------------------------------------------
# What couldn't be read
# ---------------------------------------------------------------------------

_MADE_UP_RE = re.compile("[\ufffd\ue000-\uf8ff]|\\(cid:\\d+\\)")  # characters that mean something only to one font


def looks_garbled(text: str) -> bool:
    """Whether a page came out as the wrong letters. Some PDFs number their letters in a way of their own, so that they
    look right in print and read as "7KH OHVVHH"; in others every letter stands alone, or no two words are apart. Such a
    page can't be searched."""
    if len(text) < 200:
        return False
    if 50 * len(_MADE_UP_RE.findall(text)) > len(text):
        return True
    text = re.sub("[\u0300-\u036f]", "", unicodedata.normalize("NFD", text)).lower()
    words = re.findall("[a-z]+", text)
    letters, vowels = sum(map(len, words)), sum(map(text.count, "aeiouy"))
    if letters < 200 or 2 * letters < len(re.sub(r"[\W_]+", "", text)):  # figures, or another alphabet
        return False
    alone = [w for w in words if len(w) == 1]
    return (vowels < 0.22 * letters or letters > 15 * len(words)
            or (len(alone) > 0.6 * len(words) and len(set(alone)) > 6))  # (not the letters of an answer key)


def _without_text(pages: list[str], pictures: Iterable[int], kind: str) -> list[int]:
    """The pages with no text: in a PDF, with no more than a few letters. A line that a scanner app or a library stamps
    on every page of pictures isn't their text."""
    if kind != "pdf":
        return [n for n, text in enumerate(pages, start=1) if not text.strip()]
    stamps = Counter(re.sub(r"\d+", "0", pages[n - 1]) for n in pictures)
    stamped = {n for n in pictures if stamps[re.sub(r"\d+", "0", pages[n - 1])] > 2}
    return [n for n, text in enumerate(pages, start=1) if n in stamped or not has_text(text)]


# ---------------------------------------------------------------------------
# The record
# ---------------------------------------------------------------------------


def build_record(file_id: str, name: str, pages: list[str], tables: dict[str, str] | None = None, *, kind: str = "",
                 pictures: Iterable[int] | None = (), damaged: Iterable[int] = (), outline: list[dict] | None = None,
                 outline_from: str | None = None, printed: list[str] | None = None, title: str | None = None,
                 guessed: bool = False, note: str = "") -> dict:
    """The record of a file read into pages; the arguments after its name are what kinds.gather gives.

    title is what the tutor calls it, where that isn't the file's name. text says whether its characters came out
    right: "ok", "check" (some may be wrong) or "garbled". Page numbers count from 1, and page n is pages[n - 1].
    """
    kind = kind or KINDS.get(Path(name).suffix.lower(), "text")
    printed = printed or (printed_numbers(pages) if kind == "pdf" else None)
    labels = [page_label(text, printed[i] if printed else "") for i, text in enumerate(pages)]
    listed = _contents_pages(pages) if kind == "pdf" else []
    if not outline:
        outline, outline_from = find_outline(pages, labels, kind, listed)
    outline = sorted(outline, key=lambda e: e["p"])  # (a contents page in columns may not come out in its own order)
    if outline_from == "bookmarks":
        outline = [{**e, "l": min(e["l"], DEEPEST)} for e in _nested(outline)]
    empty = _without_text(pages, pictures or (), kind)
    odd = [n for n, text in enumerate(pages, start=1) if looks_garbled(text)]
    record = {
        "v": VERSION,
        "id": file_id,
        "name": name,
        "title": title or _title_in(name),
        "role": None,
        "kind": kind,
        "page_count": len(pages),
        "pages": pages,
        "labels": _named_by_outline(pages, labels, outline),
        "sections": _sections(outline, len(pages)),
        "contents": find_contents(pages, listed),
        "outline": outline,
        "outline_from": outline_from,
        "printed": printed if printed != [str(n) for n in range(1, len(pages) + 1)] else None,
        "empty": empty,
        "pictures": None if pictures is None else [n for n in pictures if n in empty],  # empty pages Claude could read
        "damaged": list(damaged),
        "odd": odd,             # pages whose text looks garbled
        "text": "garbled" if len(odd) > 0.3 * (len(pages) - len(empty)) else "check" if guessed or len(odd) > 2 else "ok",
        "position": None,       # how far the learner has read: {page, on}
        # Of the file: its size, its fingerprint, when it was added, and the name of the app's own copy of it.
        "bytes": None, "digest": None, "added": None, "original": None,
        "reader": READER,
    }
    if tables:
        record["tables"] = tables  # search still uses `pages`; reading a page shows this instead
    if note:
        record["note"] = note
    return record


def _title_in(name: str) -> str | None:
    """The title of a downloaded book whose file's name tells everything about it: "Title -- Authors -- Publisher"."""
    said = Path(name).stem.split(" -- ")
    return shorten(said[0], 80, placeholder="…") or None if len(said) > 2 else None


def _named_by_outline(pages: list[str], labels: list[str], outline: list[dict]) -> list[str]:
    """Each page's label: its running header, or, where its first line is only its first line, the part of the file it
    is in."""
    if not outline:
        return labels
    headers, out, at, part = _headers(labels), [], 0, ""
    for n, label in enumerate(labels, start=1):
        starts = []
        while at < len(outline) and outline[at]["p"] <= n:
            starts.append(outline[at]["t"])
            at += 1
        # A part that begins at the top of the page names it; one that begins further down, the pages after it.
        top = next((t for t in starts if _squeezed(t)[:30] in _squeezed(pages[n - 1][:300])[:len(t) + 40]), "")
        out.append(label if label in headers else top or part or (starts[0] if starts else label))
        part = starts[-1] if starts else part
    return [label[:100] for label in out]


_GIVEN = ("title", "role", "position", "bytes", "digest", "added", "original")  # what isn't found in a file's pages


def _by_the_file(record: dict) -> bool:
    """Whether a record's outline is what the file itself says, which can't be found again in the text of its pages: the
    bookmarks of a PDF, or what any other kind of file marks as its headings."""
    return record["outline_from"] == "bookmarks" or (record["outline_from"] == "headings" and record["kind"] != "pdf")


def rebuild(record: dict, pages: list[str] | None = None, **known) -> dict:
    """A record worked out again after the text of its pages has changed, or something build_record can be told of them
    (`known`). Whatever else it holds stays as it is."""
    kept = {k: record[k] for k in ("kind", "pictures", "damaged", "printed")}
    if record["outline_from"] == "learner" or _by_the_file(record):  # said, rather than found in the text
        kept.update(outline=record["outline"], outline_from=record["outline_from"])
    made = build_record(record["id"], record["name"], pages or record["pages"], **{
        **kept, "tables": record.get("tables"), "note": record.get("note") or "",
        "guessed": record["text"] == "check" and not record["odd"], **known})
    return {**{k: v for k, v in record.items() if k != "tables"}, **made, **{k: record[k] for k in (*_GIVEN, "reader")}}


def with_outline(record: dict, outline: list[dict]) -> dict:
    """A record with the learner's own list of what is where in the file. An empty one brings back what the file itself
    says (which is kept for that, as `bookmarks`), or what is found in its text."""
    own = record["outline"] if _by_the_file(record) else record.get("bookmarks")
    if outline:
        return {**rebuild(record, outline=outline, outline_from="learner"), "bookmarks": own}
    return rebuild(record, outline=own, outline_from="bookmarks" if own else None)


def short_name(record: dict) -> str:
    """What the tutor calls a material: the title the learner gave it, or its file's name without the ending."""
    return record.get("title") or Path(record.get("name") or "").stem


def upgrade(record: dict, added: str | None = None) -> dict:
    """A record as this version of the app knows it. One made before is filled in from what it holds, and keeps every
    field that version reads. That takes seconds for a long book, so it is marked as `unsaved`, for ingest.renew to write
    down when there is time. added: when, if its record doesn't say."""
    if (record.get("v") or 1) >= VERSION:
        edited = not len(record["pages"]) == len(record["labels"]) == record["page_count"]  # a page put in by hand, say
        return {**rebuild(record), "unsaved": True} if edited else record
    name, pages = record.get("name") or "", [plain(page) for page in record.get("pages") or []]
    tables = {n: plain(table) for n, table in (record.get("tables") or {}).items()}
    kind = KINDS.get(Path(name).suffix.lower(), "text")
    if kind != "pdf":
        pages = [piece for page in pages for piece in (cut(page) if len(page) > LONG_PAGE else [page])]
    filled = build_record(record.get("id") or "", name, pages, tables, kind=kind, pictures=None)
    read_by = record.get("read_by")
    if read_by and isinstance(read_by.get("pages"), int):  # Claude read all of it
        filled["read_by"] = {**read_by, "pages": list(range(1, len(pages) + 1))}
    return {**record, **filled, "added": added, **{k: record[k] for k in _GIVEN if record.get(k)}, "reader": 1,
            "unsaved": True}


# ---------------------------------------------------------------------------
# Words in one file, for the reader to mark. (The tutor's search, which looks for the best pages, is in search.py.)
# ---------------------------------------------------------------------------

MAX_MARKS = 2000   # nobody steps through more than this
_JOINED = {"ffi": "\ufb03", "ffl": "\ufb04", "ff": "\ufb00", "fi": "\ufb01", "fl": "\ufb02", "ae": "\xe6\xc6", "oe": "\u0153\u0152",
           "ss": "\xdf", "th": "\xfe\xde"}  # letters that may be one character in print
# A word may be cut at the end of a line, have its accents apart, and in a formula ("CO_2", "x^2") its figures raised.
_CUT = f"[{MARKS}]*(?:[-\u2010]\\n[ \\t]*|[_^](?=\\d))?"
_SMALL = "⁰₀¹₁²₂³₃⁴₄⁵₅⁶₆⁷₇⁸₈⁹₉"  # figures raised or lowered in print, each found by the figure itself
_FRACTIONS = "½⅓⅔¼¾⅕⅖⅗⅘⅙⅚⅛⅜⅝⅞"  # found by their two figures: "5½" by "5 1/2"
_BETWEEN = rf"(?:[\W_{_SMALL}]{{1,80}}|(?=[{_SMALL}{_FRACTIONS}]))"  # two words; "10⁸" and "5½"; a footnote's mark on a word


@cache
def _plain_letter(c: str) -> str:
    """The plain small letter that an accented one is found by; the character itself where that is more than one."""
    small = fold(c)
    return small if len(small) == 1 and c not in _SMALL else c


def _levelled(text: str) -> str:
    """A page's text in small, plain letters, one for one: what is found in it is in the same place in the text itself."""
    small = text.lower()
    if len(small) != len(text):  # a capital whose small letter is written with two characters
        small = "".join(c if len(c.lower()) > 1 else c.lower() for c in text)
    for c in set(small) if not small.isascii() else ():
        if c > "\x7f" and (letter := _plain_letter(c)) != c:
            small = small.replace(c, letter)
    return small


def _by_itself(word: str) -> bool:
    """Whether a word is a character of a script that sets no spaces between its words."""
    return "\u3040" <= word[0] <= "\u9fff" or "\uf900" <= word[0] <= "\ufaff"


def _spelled(word: str) -> str:
    """The pattern of one word: cut over two lines, with joined letters, or with separators in its numbers."""
    out, i = [], 0
    while i < len(word):
        joined = next((letters for letters in _JOINED if word.startswith(letters, i)), "")
        letters = joined or word[i]
        spelled = _CUT.join(f"[{c}{_SMALL[2 * int(c):][:2]}]" if c in "0123456789" else re.escape(c) for c in letters)
        between = "[,'\u2019\u2009\u202f]?" if letters.isdigit() and word[i + 1:i + 2].isdigit() else _CUT
        out.append((f"(?:{spelled}|[{_JOINED[joined]}])" if joined else spelled) + between)
        i += len(letters)
    return "".join(out)[:-len(between)]


def _pattern(words: list[str]) -> re.Pattern:
    """These words one after the other, whatever stands between them. The last may be only the beginning of a word, unless
    it is a number or a single letter."""
    out = ""
    for i, word in enumerate(words):
        if i:
            out += r"[\W_]*" if _by_itself(word) or _by_itself(words[i - 1]) else _BETWEEN
        out += _spelled(word)
    for one in _FRACTIONS:
        figures = _BETWEEN.join(map(_spelled, unicodedata.normalize("NFKC", one).split("⁄")))
        out = out.replace(figures, f"(?:{figures}|{one})")
    last = words[-1]
    if last.isdigit():
        return re.compile(out + r"(?:\.00)?(?![,.'\u2019]?\d)")
    rest = rf"[{MARKS}]*(?:[^\W_][{MARKS}]*)*" if len(last) > 1 else rf"(?![^\W_{_SMALL}])"
    return re.compile(out + ("" if _by_itself(last) else rest))


def _inside(text: str, at: int) -> bool:
    """Whether a place is in the middle of a word or of a number (at "250" in "1,250")."""
    before = text[at - 1] if at else " "
    if before.isalnum() or before in MARKS:
        return True
    return before in ",.'\u2019" and text[at].isdigit() and text[max(0, at - 2)].isdigit()


def _places(pattern: re.Pattern, text: str) -> list[tuple[int, int]]:
    """Where a pattern is found at the beginning of a word. (That is asked of each place found: in the pattern itself the
    question would come before every letter of the page, and take ten times as long.)"""
    out, at = [], 0
    while m := pattern.search(text, at):
        inside = not _by_itself(text[m.start()]) and _inside(text, m.start())
        at = m.start() + 1 if inside else m.end()
        if not inside:
            out.append(m.span())
    return out


def _in_table(found: list[tuple[int, int]], text: str, table: str) -> list[list[tuple[int, int]]]:
    """Places found in a page's text as they are in its table: each in as many pieces as it has lines in the text. The table
    has the same lines; but where a cell has several, the words of the next cells stand between them."""
    words, where, at = [], {}, 0  # the table's: what each says, where it begins and in which line; and by what they say
    for row, line in enumerate(table.split("\n")):
        for m in re.finditer(r"\S+", line):
            where.setdefault(m[0], []).append(len(words))
            words.append((m[0], at + m.start(), row))
        at += len(line) + 1
    out, taken = [], set()

    def stands(line: list[str], first: int, last: int, after: int) -> int | None:
        """Which of the table's words, further down than its line `after`, are those of this line from `first` to `last`: there
        where most of the words around them are the same too."""
        best, most, many = None, -1, last - first + 1
        for i in where.get(line[first], ()):
            here = words[i:i + many]
            if (here[0][2] <= after or here[-1][2] != here[0][2] or not taken.isdisjoint(range(i, i + many))
                    or [word for word, *_ in here] != line[first:last + 1]):
                continue
            alike = 0
            for step, k, at in ((-1, first - 1, i - 1), (1, last + 1, i + many)):
                while 0 <= k < len(line) and 0 <= at < len(words) and line[k] == words[at][0]:
                    alike, k, at = alike + 1, k + step, at + step
            if alike > most:
                best, most = i, alike
            if alike + many == len(line):
                break
        return best

    for start, end in found:
        pieces, used, row, at = [], [], -1, text.rfind("\n", 0, start) + 1
        for line in text[at:end + (text[end:] + "\n").index("\n")].split("\n"):
            its = [(m[0], at + m.start()) for m in re.finditer(r"\S+", line)]
            since = start if start >= at else at + len(line) - len(re.sub(r"^\W+", "", line))  # (not the sign before an entry)
            till = min(end, at + len(re.sub(r"[^\w-]+$", "", line)))
            at += len(line) + 1
            if within := [n for n, (word, begins) in enumerate(its) if begins < till and begins + len(word) > since]:
                first, last = within[0], within[-1]
                if (here := stands([word for word, _ in its], first, last, row)) is None:
                    break
                to = here + last - first
                row = words[here][2]
                pieces.append((words[here][1] + max(0, since - its[first][1]),
                               words[to][1] + min(len(its[last][0]), till - its[last][1])))
                used += range(here, to + 1)
        else:
            out.append(pieces)
            taken.update(used)
    return list(filter(None, out))


def find_words(pages: list[str], query: str, tables: dict[str, str] | None = None) -> dict:
    """Where the words of a query stand in these pages: {exact, more, pages: [{page, marks: [[start, end], ...]}]}.

    exact: they stand there one after the other as they were typed, whatever their capitals and accents, and wherever a
    line ends between them. Where no page has them like that, it is the pages that have them all, in any order.
    more: there are more places than are given.
    tables: some of the pages with their columns in line, by number; the places are those in there. What goes on in the next
    line of a cell is a mark of its own then: a third number says which of the marks it belongs to."""
    typed = re.sub(r"(?<=[^\W\d_])[_^](?=\d)", "", in_line(query))  # "x^2" is found as "x2"
    words = [unicodedata.normalize("NFC", fold(w)) for w in split(typed)][:40]  # (Korean syllables as the text has them)
    if not words:
        return {"exact": True, "more": False, "pages": []}
    tables = tables or {}
    levelled = [_levelled(tables.get(str(n)) or text) for n, text in enumerate(pages, start=1)]

    def places(n: int, pattern: re.Pattern) -> list[tuple[int, ...]]:
        """Where a page has them, from its top down."""
        found = _places(pattern, levelled[n - 1])
        if not tables.get(str(n)):
            return found
        text = _levelled(pages[n - 1])
        whole, covered = _in_table(_places(pattern, text), text, levelled[n - 1]), bytearray(len(levelled[n - 1]))
        for start, end in (piece for pieces in whole for piece in pieces):
            covered[start:end] = b"\1" * (end - start)
        whole += [[(start, end)] for start, end in found if not any(covered[start:end])]
        order, first = sorted((piece, which) for which, pieces in enumerate(whole) for piece in pieces), {}
        return [piece if first.setdefault(which, i) == i else (*piece, first[which]) for i, (piece, which) in enumerate(order)]

    def on_each(*patterns: re.Pattern) -> dict:
        out, count = [], 0
        for n in range(1, len(levelled) + 1):
            marks: list[tuple[int, ...]] = []
            for pattern in patterns:
                # (Words in any order are looked for one by one, and hardly ever run over a line.)
                if not (found := len(patterns) > 1 and _places(pattern, levelled[n - 1]) or places(n, pattern)):
                    break
                marks += found if len(patterns) == 1 else [place[:2] for place in found]
            else:
                out.append({"page": n, "marks": sorted(set(marks))})
                count += len(marks)
                if count > MAX_MARKS:
                    break
        return {"more": count > MAX_MARKS, "pages": out}
    found = on_each(_pattern(words))
    if found["pages"] or len(words) == 1:
        return {"exact": True, **found}
    telling = dict.fromkeys([w for w in words if w not in SMALL] or words)
    return {"exact": False, **on_each(*(_pattern([w]) for w in telling))}
