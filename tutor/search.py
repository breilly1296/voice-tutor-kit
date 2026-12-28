"""Searching the study materials, and what the tutor is told about them.

The tutor never sees a whole book. Its instructions say what files there are (block); it searches them (answer), reads the
pages it needs (read) and can ask for the outline of one (contents). All of this works from the material records, and
takes a record made before one of its fields existed as it is.
"""

from __future__ import annotations

import difflib
import math
import re
import threading
import time
from array import array
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cached_property
from heapq import nlargest
from itertools import accumulate
from operator import neg
from pathlib import Path
from typing import Callable

from .words import (ASIDE, ASIDES, ASKED, ASKING, HOLDING, OTHER_WAY, PAGE_WORDS, SMALL, WORD, also, close_up, codes, fold,
                    has_cuts, headed, headings, inflected, initials, is_list, is_sign, is_spaced, mend, names, number_at,
                    number_of, numbered, one_off, parts, plurals, related, split, vocabulary)

# ---------------------------------------------------------------------------
# One file
# ---------------------------------------------------------------------------

TOP = 15  # words: a heading that has no more than these above it (a running header, the page's number) begins the page


class FileIndex:
    """One material indexed for search.

    Every different word of the file has a character of its own, and the file is kept as one string with a character for
    each of its words. A phrase is then found by ordinary string searching, and lining a quotation up with a page is
    comparing characters: fast enough to look through a whole library, at two bytes a word. Besides that each word keeps
    the pages that have it, and how often, in one array (page, count, page, count...).

    A subject's index is made of one of these per material, so a change to one material indexes that one again and
    leaves the others as they are. A file's words are read in when they are first needed (build): that takes a second for a
    big book, and a search in one book doesn't have to wait for the whole library. Until then nothing is found in it.
    """

    __slots__ = ("record", "known", "postings", "text", "starts", "heads", "lists", "asides", "begins", "under", "outline",
                 "called", "labels", "ready", "_lock")

    def __init__(self, record: dict):
        count = len(record["pages"])
        self.record = record
        self.outline = outline_of(record)
        self.called = set(names(f"{Path(record['name']).stem} {record.get('title') or ''}"))
        self.known: dict[str, str] = {}          # each word, as search compares it, with its character
        self.postings = [array("I")]             # by a word's character; the first stands for a word the file doesn't have
        self.text = ""
        self.starts = array("I", [0]) * (count + 1)  # where in `text` each page begins, and where the last one ends
        self.heads: list[tuple[int, str, int]] = []  # each heading: its page (from 0), its words, how many are plain words
        self.lists: set[int] = set()             # pages that are a table of contents or an index
        self.asides: set[int] = set()            # pages that explain nothing: the questions of a chapter, their answers
        self.begins: dict[str, int] = {}         # the page (from 0) a part begins on, by its number: "chapter#4", "4.2"
        # Of several parts with one number ("canto#10"), the pages of each, and the words of the titles that it stands under.
        self.under: dict[str, list[tuple[range, set[str]]]] = {}
        self.labels = [""] * count
        self.ready = False
        self._lock = threading.Lock()

    def build(self, gently: bool = False) -> FileIndex:
        """Read in the file's words, unless that has been done: by one thread, and another that wants them waits for it.
        gently: nobody is waiting for it yet, so whatever else the server is doing goes first."""
        if not self.ready:
            with self._lock:
                if not self.ready:
                    self._read_in(gently)
        return self

    def _read_in(self, gently: bool) -> None:
        pages, printed = self.record["pages"], self.record.get("printed") or []
        known: dict[str, str] = {}
        postings, starts = [array("I")], array("I", [0])
        all_heads: list[tuple[int, str, int]] = []
        lists: set[int] = set()
        whole = vocabulary(pages) if has_cuts(pages) else set()
        titles, inside = self._by_page(len(pages))
        as_written: dict[str, str] = {}      # each word as it is written, with its character, so that it is folded once
        by_character = [""]                  # and the other way round
        aliases: dict[str, list[str]] = {}   # what else a word with digits in it counts as
        texts: list[str] = []
        tops: list[list[str]] = []           # each page's headings as they are printed
        running: tuple[set, set] = (set(), set())  # the headings of the last two pages
        held: dict[str, str] = {}            # the part of each kind that has begun and not ended, where there is no outline
        asks = self.record.get("role") in (*WITH_ANSWERS, "questions") or not ASKING.isdisjoint(self.called)
        items: list[tuple[int, list[int]]] = []  # each page's numbered questions, by their numbers alone

        def character(word: str) -> str:
            c = known.get(word)
            if c is None:
                c = known[word] = chr(min(len(postings), 0x10FFFF))
                postings.append(array("I"))
                by_character.append(word)
                if not word.isalpha():
                    aliases[c] = [character(w) for w in also(word)]
            return c

        for n, text in enumerate(pages):
            text = mend(text, whole)
            written = split(text)
            for w in set(written).difference(as_written):
                as_written[w] = character(fold(w))
            line = "".join([as_written[w] for w in written])
            texts.append(line)
            starts.append(starts[-1] + len(line))
            counts = Counter(line)
            for c in [c for c in counts if c in aliases]:
                for other in aliases[c]:
                    counts[other] += counts[c]
            for _, _, part in parts(written, [by_character[ord(c)] for c in line]):
                counts[character(part)] += 1
            for word in (word for _, _, word in initials(text) if word not in SMALL):
                counts[character(word)] += 1

            rows = [row.strip() for row in text.splitlines() if row.strip()]
            found = []
            for row in headings(rows):
                if is_spaced(row):
                    whole = whole or vocabulary(pages)
                    row = close_up(row, whole).upper() or row
                found.append(row)
            tops.append(found)
            heads = [names(row, page_number=True) for row in found] + titles[n]
            for w in {w for head in heads for w in head}:  # in the text it may be in pieces, or the page is a picture
                counts.setdefault(character(w), 1)
            here = {"".join(dict.fromkeys(character(w) for w in head if w not in SMALL)) for head in heads} - {""}
            numbers = [number for _, number in numbered(text)]
            if is_list(text, rows):
                lists.add(n)
            else:
                said = {w for head in (*heads, names(rows[0]) if rows and rows[0][0] == "|" else ()) for w in head}
                if numbers and (asks or not ASKING.isdisjoint(said) or (items and items[-1][1][-1] + 1 in numbers)):
                    items.append((n, numbers))
                for name in headed(text):
                    counts.setdefault(character(name), 1)
                    self.begins.setdefault(name, n)
                # A line at the top of page after page is a running header: it counts where it first stands.
                all_heads += [(n, head, sum(by_character[ord(c)].isalpha() for c in head))
                              for head in here if head not in running[0] and head not in running[1]]
                for w in (w for head in heads for w in head):
                    kind, _, number = w.partition("#")
                    if number and kind in HOLDING:
                        held[kind] = w
            running = (here, running[0])

            for w in (inside[n] if self.outline else held.values()):
                counts.setdefault(character(w), 1)
            counts[character(f"page#{n + 1}")] = 1
            if n < len(printed) and printed[n]:
                number = f"printed#{_plainly(printed[n])}"
                counts[character(number)] = 1
                self.begins.setdefault(number, n)
            for c, count in counts.items():
                postings[ord(c)].extend((n, count))
            # The library is usually read in on a thread while the server streams a reply and its voice. Stepping aside after
            # each page lets those carry on as if nothing were running; otherwise each of them waits its turn behind this,
            # again and again.
            if gently:
                time.sleep(0)
        # Not where the questions are called that in the file: there a number alone is a choice, or a step. (None is called so by
        # "Questions 161" in the contents or on top of page 161, nor by a heading "Questions" with "1." in the next line.)
        alone = dict(items)
        called = {w for w, c in known.items() for kind, _, number in [w.partition("#")]
                  if number.isdecimal() and kind in ASKED
                  and any(n not in lists and number != (printed[n] if n < len(printed) else "")
                          and int(number) not in alone.get(n, ()) for n in postings[ord(c)][::2])}
        for n, numbers in items if 2 * len(called) < len({number for _, some in items for number in some}) else ():
            for number in dict.fromkeys(numbers):
                for kind in ASKED:
                    postings[ord(character(f"{kind}#{number}"))].extend((n, 1))
        # (The words come last: a search in another file that looks in here meanwhile finds none, or all there is to them.)
        self.text, self.starts, self.postings = "".join(texts), starts, postings
        self.heads, self.lists, self.asides, self.labels = all_heads, lists, self._asides(), _labels(tops)
        self.known, self.ready = known, True

    def _by_page(self, count: int) -> tuple[list[list[list[str]]], list[set[str]]]:
        """For each page: the words of the outline's titles that begin there, and the numbered parts and IDs it is in,
        each from its own page to where the next title of its level begins. (And keeps where each part begins.)"""
        titles: list[list[list[str]]] = [[] for _ in range(count)]
        inside: list[set[str]] = [set() for _ in range(count)]
        called: dict[str, list[tuple[range, set[str]]]] = defaultdict(list)
        path: list[tuple[int, list[str]]] = []
        for i, (title, page, level) in enumerate(self.outline):
            said, number = names(title), number_of(title)
            titles[page - 1].append(said)
            path = [e for e in path if e[0] < level] + [(level, said)]
            numbered = {w for w in said if not w.isalpha() and len(w) > 3} | ({number} if number else set())
            end = next((p for _, p, l in self.outline[i + 1:] if l <= level), count + 1) if numbered else page
            for n in range(page - 1, max(page, end - 1)):
                inside[n] |= numbered
            if number:
                called[number].append((range(page - 1, end - 1), {w for _, above in path[:-1] for w in above}))
        for number, of in called.items():
            # The first, but for a line in a short overview: chapter 3 itself, not the answers to it at the end of the book.
            longest = max(len(on) for on, _ in of)
            self.begins[number] = next(on.start for on, _ in of if 20 * len(on) >= longest)
        self.under = {number: of for number, of in called.items() if len(of) > 1}
        return titles, inside

    def _asides(self) -> set[int]:
        """The pages of a book that only ask about what it has explained, or say it again in short, by its outline: they are
        at the end of a chapter, and of the book. None in a file that is made of such pages."""
        pages, out = self.record["pages"], set()
        before, whole = 0, False  # the page on which the last title began, if that was such a part too
        for i, (title, page, level) in enumerate(self.outline):
            aside = ASIDE.fullmatch(title)
            if aside:
                if page != before:  # the page it begins on may have the end of what is explained before it
                    whole = before > 0 or _above(title, [list(map(fold, split(line)))
                                                         for line in pages[page - 1].splitlines()]) <= TOP
                end = next((p for _, p, l in self.outline[i + 1:] if l <= level), len(pages) + 1)
                out.update(range(page - whole, end - 1))
            before = page if aside else 0
        return out if 2 * len(out) < len(pages) else set()

    def page(self, n: int) -> str:
        """A page's words, one character each."""
        return self.text[self.starts[n]:self.starts[n + 1]]

    def where(self, words: list[str]) -> list[tuple[int, int]]:
        """Where these words stand one after the other: (page, place on the page), each counted from 0."""
        phrase, out = "".join(self.known.get(w, "\0") for w in words), []
        at = self.text.find(phrase)
        while at >= 0:
            n = bisect_right(self.starts, at) - 1
            out.append((n, at - self.starts[n]))
            at = self.text.find(phrase, at + 1)
        return out

    def pages_with(self, form: str) -> dict[int, int]:
        """The pages that have a form of a word (or two words side by side, "carry forward"), and how often."""
        if " " in form:
            return Counter(n for n, _ in self.where(form.split()))
        hits = self.postings[ord(self.known[form])] if form in self.known else ()
        return dict(zip(hits[::2], hits[1::2]))

    def section(self, n: int, at: int = TOP) -> str:
        """Where in the file a place on a page is: the last two levels of the outline above it, or else the page's own first
        heading. at: how many words of the page come before the place; as a rule it is the top of the page."""
        path: list[tuple[str, int]] = []
        lines: list[list[str]] = []
        for title, page, level in self.outline:
            if page > n + 1:
                break
            if path and page == n + 1:
                text = mend(self.record["pages"][n], self.known)
                lines = lines or [list(map(fold, split(line))) for line in text.splitlines()]
                if _above(title, lines) > at:
                    break
            path = [e for e in path if e[1] < level] + [(title, level)]
        return " > ".join(title for title, _ in path[-2:])[:120] or self.labels[n]


def _above(title: str, lines: list[list[str]]) -> int:
    """How many words of a page come before one of its headings: before the line that begins with it, or else before the
    first place that has its words. 0 if there is none."""
    said, words = list(map(fold, split(title))), [w for line in lines for w in line]
    places = (*accumulate(map(len, lines), initial=0), *range(len(words)))
    return next((i for i in places if words[i:i + len(said)] == said), 0)


def outline_of(record: dict) -> list[tuple[str, int, int]]:
    """A file's outline as (title, page, level), in the order of its pages."""
    count = len(record["pages"]) if "pages" in record else record.get("page_count") or 0
    out = [(str(e["t"]).strip(), int(e["p"]), int(e.get("l") or 1)) for e in record.get("outline") or []]
    return sorted((e for e in out if e[0] and 1 <= e[1] <= count), key=lambda e: e[1])


_NOT_A_NAME = re.compile(r"\S*://\S*|^\s*\d+\b(?!\.\d)|\b(?<!\.)\d+\s*$")


def _labels(tops: list[list[str]]) -> list[str]:
    """What each page is headed, for a file without an outline: its first heading, but for one that is on most pages, and
    without a web address or the page's number."""
    cleaned = [[_NOT_A_NAME.sub("", line).strip(" ·•|-–—#") for line in lines] for lines in tops]
    often = Counter(line for lines in cleaned for line in set(lines))
    most = max(3, len(tops) / 2)
    return [next((line for line in lines if len(line) > 3 and often[line] <= most), "") for lines in cleaned]


# ---------------------------------------------------------------------------
# All of a subject's files
# ---------------------------------------------------------------------------

LONGEST_QUERY = 60  # words; a pasted question is told apart from the others long before that
LINED_UP = 60       # how many of the best pages a query is lined up with word by word
WEAK = 0.5          # a page with less of the query than this is no match
SNIPPET_CHARS = 420
# A letter that is part of a name, and not a small word or what is left of "don't": "T-account", "Schedule D", "Class A".
_LETTER = re.compile(r"(?<![\w.'’])(?:[DSTdst]\b(?![.'’])|[AIai](?=[-‐‑]\w)|[AI](?=\W*$))")


class UnclearFile(KeyError):
    """A file's name that fits none of the materials, or several of them. As text it says which it could be."""

    def __init__(self, ref: str, fits: list[FileIndex], names: list[str], every: list[str]):
        """fits: the files it fits, and their names. every: the names of all the files."""
        super().__init__(ref)
        self.ref, self.fits, self.names, self.every = ref, fits, names, every

    def __str__(self) -> str:
        if self.fits:
            return f'"{self.ref}" could be {listed(self.names, "or")}. Say which.'
        if not self.every:
            return "There are no study materials yet."
        there_is = "The files are" if len(self.every) > 1 else "There is only"
        return f'No file is called "{self.ref}". {there_is} {listed(self.every)}.'


def listed(things: list[str], word: str = "and", most: int = 12, quote: str = '"') -> str:
    """Names as a sentence lists them: "a", "b" and "c"."""
    said = [f"{quote}{t}{quote}" for t in things[:most]] + ([f"{len(things) - most} more"] if len(things) > most else [])
    return f"{', '.join(said[:-1])} {word} {said[-1]}" if len(said) > 1 else "".join(said)


@dataclass
class Hit:
    """A page that answers a search, or the pages an item takes up."""
    file: str            # what the tutor calls the file
    file_id: str
    page: int
    to: int              # the last page of what was found, where it runs on; otherwise the same as page
    printed: str | None  # the number printed on the page, where the file knows it
    section: str
    share: float         # how much of the query the page has, from 0 to 1
    quote: str | None    # "exact" where the query's words stand there just so, "near" where they nearly do
    snippet: str
    marks: list[tuple[int, int]]  # where the query's words stand in the snippet: (start, end)
    score: float
    ahead: bool          # past the page the reader has got to


@dataclass
class Found:
    hits: list[Hit]
    missing: list[str]          # what the query asks for that is in none of the files searched
    near: dict[str, list[str]]  # words that are only there in another spelling, with that spelling
    weak: bool                  # no page has half of what was asked for
    elsewhere: list[dict]       # a better page in a file that wasn't searched: {"file", "page"}


@dataclass
class _Term:
    """One thing a query asks for: a word as the files have it, or a numbered part."""
    typed: str
    forms: dict[str, float]  # each form, with how much it counts: 1 for the word itself, less for what stands in for it
    relatives: list[str]     # other forms and words of the same origin: "depreciated", "depreciation" for "depreciate"
    part: bool = False       # "chapter 4", or an ID: a page has it or not, however often it says so
    sure: float = 1.0        # half for a word that is only there in another spelling: it may be another word
    weight: float = 0.0      # what finding it says about a page: the fewer pages have it, the more
    lesser: float = 0.0      # the same for a page that has a relative and not the word itself
    worth: float = 0.0       # its part in a page's share: there even the commonest word counts, at half of the rarest
    alone: bool = False      # "figure 3.4", or "exercise 13 of chapter 4": it is on one page, however many name it

    @cached_property
    def every(self) -> set[str]:
        return {*self.forms, *self.relatives}

    def in_name_of(self, f: FileIndex) -> bool:
        """Whether a file's own name has this: "leases" in a file called "Week 4 leases" goes for all of its pages."""
        return not f.called.isdisjoint(self.every)


@dataclass
class _Query:
    terms: list[_Term]
    places: list[list[str]]     # its words in order, each in the forms it may stand in, as it was asked for first
    owners: list[_Term | None]  # the term each of them belongs to; none for a small word
    near: dict[str, list[str]]


@dataclass
class _Page:
    """A page on its way to being a hit."""
    file: FileIndex
    n: int
    score: float
    share: float
    quote: str | None = None
    at: int | None = None  # the word on the page where the query's words begin, if they stand together there


class MaterialIndex:
    """Every page of a subject's materials, searched together."""

    def __init__(self, sources: list, reader: bool = False):
        """sources: the subject's material records, in order, or for any of them its FileIndex already built.
        reader: they are a book club's (see reading_positions)."""
        self.files = [s if isinstance(s, FileIndex) else FileIndex(s) for s in sources]
        self.reader = reader
        # All by a file's id: its record, what the tutor calls it, and the page the reader has got to in it.
        self.records = {f.record["id"]: f.record for f in self.files}
        self.names = dict(zip(self.records, short_names(list(self.records.values()))))
        self.read_to = dict(zip(self.records, reading_positions(list(self.records.values()), reader)))
        self.page_count = sum(len(f.record["pages"]) for f in self.files)
        self._spelled: tuple[int, list[str]] = (-1, [])  # see _spellings

    # -- which file ----------------------------------------------------------

    def _fitting(self, ref: str) -> list[FileIndex]:
        """The files a name could mean: its id, all of its name, some of its words in any order ("week 4" is in
        "Notes, week 4" but not in "Week 42"), or a piece of its name."""
        said = [fold(w) for w in split(ref)]
        by_id = [f for f in self.files if f.record["id"] == ref]
        by_name = [f for f in self.files if self.names[f.record["id"]].lower() == ref.strip().lower()]
        if by_id or len(by_name) == 1:  # what the tutor is told it is called, whatever else goes by nearly the same name
            return by_id or by_name
        if not said:
            return []
        def called(f: FileIndex) -> list[str]:
            r = f.record
            every = (self.names[r["id"]], r.get("title") or "", r["name"], Path(r["name"]).stem)
            return [" ".join(map(fold, split(name))) for name in every]
        found = parts(said, said, query=True)
        wanted = {part for _, _, part in found} | {
            w for i, w in enumerate(said) if w not in SMALL and not any(first <= i < after for first, after, _ in found)}
        asked = " ".join(said)
        return ([f for f in self.files if asked in called(f)] or [f for f in self.files if wanted and wanted <= f.called]
                or [f for f in self.files if any(asked in name for name in called(f))])

    def file(self, ref: str) -> FileIndex:
        """The file a name means (UnclearFile if it could be several, or none)."""
        fits = self._fitting(ref)
        if len(fits) != 1:
            raise UnclearFile(ref, fits, [self.names[f.record["id"]] for f in fits], list(self.names.values()))
        return fits[0]

    def resolve_file(self, ref: str) -> dict | None:
        """A file's record by its id, its name, or enough of its name to tell it from the others."""
        fits = self._fitting(ref) if ref else []
        return fits[0].record if len(fits) == 1 else None

    # -- searching -----------------------------------------------------------

    def find(self, query: str, file: str | None = None, limit: int = 6) -> Found:
        """The pages that answer a query, best first. file: search this one only (UnclearFile if the name isn't clear)."""
        return self.find_in([self.file(file)] if file else self.files, query, limit)

    def find_in(self, files: list[FileIndex], query: str, limit: int = 6) -> Found:
        """The pages of these files that answer a query, best first. (Of the subject's other files, those that have been read in
        by now tell how common a word is, and whether there is a better match in one of them.)"""
        for f in files:
            f.build()
        asked = self._read_query(query, files)
        if not asked.terms:
            return Found([], [], {}, True, [])
        ranked = self._rank(asked, files)
        searched = {id(f) for f in files}
        pages = [p for p in ranked if id(p.file) in searched]
        missing = [t.typed for t in asked.terms if not any(f.pages_with(form) for f in files for form in t.every)
                   and not any(map(t.in_name_of, files))]
        hits: list[Hit] = []
        taken: set[tuple[int, int]] = set()
        for p in pages:
            if len(hits) >= limit or p.score < 0.3 * pages[0].score:
                break  # what is far below the best only gets in the way
            if (id(p.file), p.n) in taken:
                continue
            first, last = self._run(p, asked, pages)
            run = {(id(p.file), n) for n in range(first, last + 1)}
            if run & taken:
                first = last = p.n
            taken |= run
            hits.append(self._hit(p, first, last, asked))
        weak = not pages or (pages[0].share < WEAK and not pages[0].quote)
        enough = max(WEAK, pages[0].share + 0.2 if pages else 0)
        better = next((p for p in ranked if id(p.file) not in searched and p.share >= enough), None)
        elsewhere = [{"file": self.names[better.file.record["id"]], "page": better.n + 1}] if better else []
        return Found(hits, missing, asked.near, weak, elsewhere)

    def search(self, query: str, file_ref: str | None = None, limit: int = 6) -> list[dict]:
        """The pages that answer a query, as plain rows with the file's own name (KeyError if file_ref isn't one file)."""
        return [{"file": self.records[h.file_id]["name"], "page": h.page, "section": h.section, "score": h.score,
                 "snippet": h.snippet} for h in self.find(query, file_ref, limit).hits]

    def read(self, file_ref: str, start: int | str, end: int | str | None = None) -> str:
        """The text of a run of pages: see read, below."""
        return read(self, file_ref, start, end)

    # -- what a query asks for -----------------------------------------------

    @property
    def _spellings(self) -> list[str]:
        """Every word of every file and of their names, sorted, so that the words that begin alike stand together."""
        ready = sum(f.ready for f in self.files)
        if self._spelled[0] != ready:
            self._spelled = ready, sorted(set().union(*(f.known for f in self.files), *(f.called for f in self.files)))
        return self._spelled[1]

    def _has(self, word: str) -> bool:
        i = bisect_left(self._spellings, word)
        return i < len(self._spellings) and self._spellings[i] == word

    def _beginning(self, start: str) -> list[str]:
        return self._spellings[bisect_left(self._spellings, start):bisect_left(self._spellings, start + "\U0010ffff")]

    def _forms(self, word: str) -> tuple[dict[str, float], list[str]]:
        """A word as the files have it, where its plural counts as much as the word itself; and its relatives there."""
        same = [word, *plurals(word), *OTHER_WAY.get(word, []), *([] if word.isalpha() else also(word))]
        forms = {w: 1.0 for w in same if self._has(w)}
        kin = {w for w in inflected(word) if self._has(w)}.union(related(word, self._beginning))
        return forms, sorted(kin - forms.keys() - SMALL)

    def _near(self, word: str, files: list[FileIndex]) -> list[str]:
        """What the files may have for a word that isn't there: the word a letter off, as two words, or longer, another word
        that may be of the same origin, or one spelled much alike."""
        if len(word) < 4 or not word.isalpha():
            return []
        def there(spellings) -> list[str]:
            return [w for w in spellings
                    if len(w) > 3 and w.isalpha() and w not in SMALL and any(w in f.known for f in files)]
        found = there(filter(self._has, one_off(word)))
        if len(word) == 4:  # so short a word is a letter away from too many others: only its vowels may differ
            found = [w for w in found if re.sub("[aeiouy]", "", w) == re.sub("[aeiouy]", "", word)]
        for cut in range(2, len(word) - 2) if not found else ():
            two = [word[:cut], word[cut:]]  # "writedown": "write-down"
            if all(map(self._has, two)) and any(f.where(two) for f in files):
                return [" ".join(two)]
        found = found or there(self._beginning(word)) or there(related(word, self._beginning, syllables=1))
        if not found and len(word) > 4:
            alike = [w for w in self._beginning(word[:2]) if abs(len(w) - len(word)) <= 2]
            found = there(difflib.get_close_matches(word, alike, n=6, cutoff=0.8))
        used = {w: sum(len(f.pages_with(w)) for f in files) for w in found}
        return sorted(used, key=lambda w: (w[0] != word[0], -used[w]))[:3]

    def _read_query(self, query: str, files: list[FileIndex]) -> _Query:
        """What a query asks for, in the forms that the files have it in."""
        written: list[str] = []
        for w in split(query)[:LONGEST_QUERY]:
            # "u3l5" and "mcq0412" are looked for in their halves, unless the files write them like that too.
            halves = []
            if not w.isalpha() and not self._has(fold(w)):
                halves = [re.split(cut, w) for cut in (r"(?<=\d)(?=[^\W\d_])", r"(?<=[^\W\d_])(?=\d)")]
            written += next((h for h in halves if len(h) > 1 and all(self._has(fold(x)) for x in h)), [w])
        said = [fold(w) for w in written]
        asked = _Query([], [[w] for w in said], [None] * len(said), {})

        def add(first: int, after: int, forms: dict[str, float], relatives: list[str], part: bool = False,
                sure: float = 1.0) -> _Term:
            term = _Term(" ".join(written[first:after]), forms, relatives, part, sure)
            asked.terms.append(term)
            asked.owners[first:after] = [term] * (after - first)
            return term

        # "PP&E" and "F.O.B." may be "PPE" and "FOB" in a file. (But "us" is on every page: only where no file has "U.S.".)
        loud = query.upper()
        for begins, ends, closed in initials(loud):
            first, spelled = len(split(loud[:begins])), [fold(w) for w in split(loud[begins:ends])]
            there = [form for form in (" ".join(spelled), closed) if any(f.pages_with(form) for f in files)]
            if there and said[first:first + len(spelled)] == spelled and not SMALL.issuperset(spelled):
                add(first, first + len(spelled), dict.fromkeys(there[:1] if closed in SMALL else there, 1.0), [])
        # "Page 3-12", or "F3-12": page 12 of chapter 3, in a book that counts the pages of each one anew.
        for i in range(1, len(said) - 1):
            number = f"printed#{said[i]}-{said[i + 1]}"
            if said[i - 1] in PAGE_WORDS and any(f.pages_with(number) for f in files):
                add(i - 2 if i > 1 and said[i - 2] == "printed" else i - 1, i + 2, {number: 1.0}, [], part=True)
        counted = parts(written, said, query=True)
        for first, after, short in codes(said):
            forms = [form for form in short if any(f.pages_with(form) for f in files)]
            if forms and not any(asked.owners[first:after]):
                forms += [" ".join(said[first:after]), *(name for a, b, name in counted if (a, b) == (first, after))]
                add(first, after, dict.fromkeys(forms, 1.0), [], part=True).alone = True
        for first, after, name in counted:
            if any(asked.owners[first:after]):
                continue
            kind, _, number = name.partition("#")
            # A page number is the one printed on the page before it is the file's own.
            add(first, after, {f"printed#{number}": 1.0, name: 0.5} if kind == "page" else {name: 1.0}, [], part=True)
        for m in _LETTER.finditer(query):  # by itself it says nothing: it goes with the word after it, or before it
            at = len(split(query[:m.start()]))
            for i, other in ((at, at + 1), (at - 1, at - 1)):
                if 0 <= i < len(said) - 1 and said[other] not in SMALL and not any(asked.owners[i:i + 2]):
                    pairs = [f"{w} {said[at]}" if other < at else f"{said[at]} {w}" for w in self._forms(said[other])[0]]
                    if pairs := [pair for pair in pairs if any(f.where(pair.split()) for f in files)]:
                        add(i, i + 2, dict.fromkeys(pairs, 1.0), [])
        for i, word in enumerate(said[:-1]):
            if asked.owners[i] or asked.owners[i + 1]:
                continue
            number, after = number_at(said, i)
            joined = word + said[i + 1]
            if after - i > 1 and self._has(str(number)):  # "two hundred and eight thousand"
                add(i, after, {str(number): 1.0}, [])
            elif len(joined) > 4 and joined.isalpha() and joined not in SMALL and self._has(joined):
                forms, kin = self._forms(joined)
                add(i, i + 2, forms | {f"{word} {said[i + 1]}": 1.0}, kin)  # "carry forward", "log in"
                asked.places[i].append(joined)
        telling = [i for i, w in enumerate(said) if not asked.owners[i] and w not in SMALL and not is_sign(said, i)]
        if not telling and not asked.terms:
            telling = list(range(len(said)))  # "to be or not to be"
        by_word: dict[str, _Term] = {}
        for i in telling:
            word = said[i]
            if word not in by_word:
                (forms, kin), sure = self._forms(word), 1.0
                if not any(w in f.known or w in f.called for f in files for w in forms):
                    if any(w in f.known for f in files for w in kin):  # its relatives stand in for it
                        forms, kin = forms | dict.fromkeys(kin, 0.7), []
                    elif close := self._near(word, files):
                        forms, sure = dict.fromkeys(close, 0.6), 0.5
                        asked.near[written[i]] = close
                is_id = not word.isalpha() and "." not in word and (len(word) > 4 or not word.isdecimal())
                by_word[word] = add(i, i + 1, forms, kin, is_id, sure)
            asked.owners[i] = by_word[word]
            asked.places[i] += by_word[word].every
        return asked

    # -- ranking -------------------------------------------------------------

    def _rank(self, asked: _Query, files: list[FileIndex]) -> list[_Page]:
        """Every page that has something of what is asked for, in all the files, best first. Those of `files` are looked
        at more closely."""
        terms, total = asked.terms, max(sum(len(f.starts) - 1 for f in self.files if f.ready), 1)
        in_name = [{t for t, term in enumerate(terms) if term.in_name_of(f)} for f in self.files]
        # (file, page) -> how often it has each term, by its forms: 0 where it has only a relative.
        rows: dict[tuple[int, int], dict[int, float]] = {}
        def tells(having: int) -> float:
            return math.log(1 + (total - having + 0.5) / (having + 0.5))
        for t, term in enumerate(terms):
            having = 0
            for m, f in enumerate(self.files):
                for form, credit in term.forms.items():
                    for n, often in f.pages_with(form).items():
                        row = rows.setdefault((m, n), {})
                        having += t not in row
                        row[t] = max(row.get(t, 0), credit) if term.part else row.get(t, 0) + credit * often
            if not having:
                having = sum(len(f.starts) - 1 for m, f in enumerate(self.files) if t in in_name[m])
            term.weight = tells(having)
            term.worth = 1 + min(term.weight / math.log(2 * total + 2), 1)
            for m, f in enumerate(self.files) if term.relatives else ():
                for form in term.relatives:
                    for n in f.pages_with(form):
                        row = rows.setdefault((m, n), {})
                        having += t not in row
                        row.setdefault(t, 0)
            term.lesser = 0.7 * tells(having)
        # "Canto 10 of Purgatory": no page of it says so, but the contents of the book do.
        for m, f in enumerate(self.files):
            for on, above in (e for term in terms if term.part for form in term.forms for e in f.under.get(form, ())):
                for t in [t for t, term in enumerate(terms) if not above.isdisjoint(term.every)]:
                    for n in on:
                        row = rows.setdefault((m, n), {})
                        row[t] = max(row.get(t, 0), 1)
        for m, f in enumerate(self.files):
            if len(in_name[m]) == len(terms) and len(f.starts) > 1:  # it is the file that is asked for: from the start
                rows.setdefault((m, 0), {})
        worth = sum(t.worth for t in terms)
        heads = self._heads(terms)
        average = sum(len(f.text) for f in self.files) / total or 1.0  # words on a page
        wants_list = any(w in ("contents", "index", "toc") for place in asked.places for w in place)
        wants_aside = any(w.partition("#")[0] in ASIDES for place in asked.places for w in place)
        # Chapter 2 is found in any language, but asked for as "глава 2" it is wanted from a file that calls it that.
        foreign = [fold(t.typed.split()[0]) for t in terms if t.part and t.typed[0] > "z"]
        others = {m for m, f in enumerate(self.files) if any(word not in f.known for word in foreign)}

        pages = []
        for (m, n), row in rows.items():
            f = self.files[m]
            # As BM25 has it: how often a page has a word matters less and less, and less on a long page. A page of a few
            # words isn't the better for it, though.
            length = 1.4 * (0.35 + 0.65 * max((f.starts[n + 1] - f.starts[n]) / average, 0.6))
            by_name = in_name[m] - row.keys()  # the file's name counts as if each of its pages said it once
            score = sum(terms[t].weight * (c if terms[t].part else c / (c + length)) if c else
                        terms[t].lesser / (1 + length) for t, c in row.items())
            score += sum(terms[t].weight for t in by_name) / (1 + length)
            share = sum(terms[t].worth * terms[t].sure for t in row.keys() | by_name) / worth
            # All of the words once are better than one of them many times.
            score = 2.4 * score * (0.4 + 0.6 * share) + heads.get((m, n), 0)
            score *= (0.45 if n in f.lists and not wants_list else 1) * (0.6 if m in others else 1)
            score *= 0.8 if n in f.asides and not wants_aside else 1
            pages.append(_Page(f, n, score, share))
        pages.sort(key=lambda p: -p.score)  # on a tie, in the materials' order
        if len(asked.places) > 1:
            pages = self._lined_up(asked, files, pages)
        if len(terms) == 1:
            # "Chapter 3" is wanted from where it begins: that comes before all else that a file has under this number.
            best = {id(p.file): p.score for p in reversed(pages)}
            for p in pages:
                if p.n in [p.file.begins.get(form) for form in terms[0].forms]:
                    p.score = best[id(p.file)] + 0.01
            pages.sort(key=lambda p: -p.score)
        return pages

    def _heads(self, terms: list[_Term]) -> dict[tuple[int, int], float]:
        """How well the best heading of each page fits, by (file, page): with all that is asked for, and little besides."""
        out: dict[tuple[int, int], float] = {}
        for m, f in enumerate(self.files):
            of = {f.known[form]: (t, term.weight if form in term.forms else term.lesser)
                  for t, term in enumerate(terms) for form in term.every if form in f.known}
            for n, head, size in f.heads if of else ():
                got = dict(sorted(of[c] for c in head if c in of))  # the terms it has, each with what that says
                if got:
                    # A heading that says just what was asked is worth twice one that has it among other words.
                    fits = 0.5 + 0.7 * min(len(got) / max(size, 1), 1) + (len(got) >= max(size, len(terms)))
                    fits *= sum(got.values())
                    out[m, n] = max(fits, out.get((m, n), 0))
        return out

    def _lined_up(self, asked: _Query, files: list[FileIndex], pages: list[_Page]) -> list[_Page]:
        """The pages in a new order, once the best of them are lined up with the query word by word: words together and in
        the order asked for say more than the same words strewn about."""
        weight, count = sum(t.weight for t in asked.terms), len(asked.places)
        whole = sum(term.worth if term else 0.3 for term in asked.owners)
        said = [place[0] for place in asked.places]
        at: dict[int, dict[str, list[int]]] = {}  # for each file, by a word's character: its places in the query
        worth: dict[int, list[float]] = {}        # for each file: what each place in the query counts
        exact: dict[tuple[int, int], int] = {}    # the pages that have the query's words just so, and where on the page
        there = {(id(p.file), p.n) for p in pages}
        for f in files:
            # The file's own name says no more about a page than small words do.
            worth[id(f)] = [term.worth if term and not term.in_name_of(f) else 0.3 for term in asked.owners]
            at[id(f)] = defaultdict(list)
            for i, place in enumerate(asked.places):
                for form in dict.fromkeys(place):
                    if form in f.known:
                        at[id(f)][f.known[form]].append(i)
            for n, place in f.where(said):
                if (id(f), n) not in exact and (id(f), n) not in there:  # "ninety dollars" in words, looked for as $90
                    pages.append(_Page(f, n, 0.0, 1.0))
                exact.setdefault((id(f), n), place)
        looked = 0
        for p in pages:
            more = 0.0
            if (id(p.file), p.n) in exact:
                p.at = exact[id(p.file), p.n]
                p.quote = "exact" if count >= 3 else None
                more = 3 if count >= 3 else 1
            elif id(p.file) in at and looked < LINED_UP:
                looked += 1
                got, place = _line_up(at[id(p.file)], worth[id(p.file)], p.file.page(p.n))
                more = 2.2 * max(got / sum(worth[id(p.file)]) - 0.35, 0)
                if got >= 0.7 * whole and count >= 4:
                    p.quote, p.at = "near", place
                    more += 6 * (got / whole - 0.7)
            p.score += weight * more * (0.45 if p.n in p.file.lists else 1)
        return sorted(pages, key=lambda p: -p.score)

    def _run(self, page: _Page, asked: _Query, pages: list[_Page]) -> tuple[int, int]:
        """The pages of the numbered part or the ID that a page belongs to, if the search is for the whole of it: a
        simulation is wanted from its first page, whichever of them fits best."""
        f, n = page.file, page.n
        begins = [f.begins.get(form) for t in asked.terms if t.part for form in t.forms]
        having = [set().union(*map(f.pages_with, t.forms)) for t in asked.terms if t.part]
        having = [on for on in having if n in on]
        # (After a page of contents comes the first chapter, not the one that is asked for.)
        if not having or n in f.lists or any(t.alone for t in asked.terms):
            return n, n
        on = set.intersection(*having)  # (chapter 3 of book 2 is the pages that are in both)
        first = last = n
        while first not in begins and first - 1 in on and first - 1 not in f.lists:
            first -= 1
        while last + 1 in on:
            last += 1
        start = next((p for p in pages if p.file is f and p.n == first), page)
        whole = all(t.part for t in asked.terms) or last - first < 12
        as_good = start.share >= page.share - 0.05 and (start.quote == "exact" or page.quote != "exact")
        return (first, last) if whole and as_good else (n, n)

    def _hit(self, page: _Page, first: int, last: int, asked: _Query) -> Hit:
        f, record = page.file, page.file.record
        position = self.read_to[record["id"]]
        telling = {word: t.lesser for t in asked.terms for word in t.relatives}
        telling |= {word: t.weight for t in asked.terms for form in t.forms for word in form.split()}
        snippet, marks, middle = _snippet(f, first, telling, page.at if first == page.n else None, len(asked.places) + 2)
        return Hit(file=self.names[record["id"]], file_id=record["id"], page=first + 1, to=last + 1,
                   printed=printed_number(record, first + 1), section=f.section(first, middle),
                   share=round(page.share, 2), quote=page.quote, snippet=snippet, marks=marks, score=round(page.score, 2),
                   ahead=position is not None and first + 1 > position)


def _line_up(places: dict[str, list[int]], worth: list[float], page: str) -> tuple[float, int]:
    """How much of a query a page has in the query's own order, and where on the page that is.

    Each word they share says where the query would begin on the page: words that agree on it stand in the right order
    there. A word put in or left out moves the rest by one, so words one or two places off count too, a little less.
    places: where in the query each word stands, by its character; worth: what each place in the query counts."""
    begins: dict[int, int] = defaultdict(int)  # by where the query would begin: which of its places say so, a bit for each
    for c, said in places.items():
        at = page.find(c)
        while at >= 0:
            for i in said:
                begins[at - i] |= 1 << i
            at = page.find(c, at + 1)
    best, where = 0.0, 0
    for _, d in nlargest(6, zip(map(int.bit_count, begins.values()), map(neg, begins))):  # of equals, the first on the page
        d = -d
        here, near, off = (begins.get(d - far, 0) | begins.get(d + far, 0) for far in range(3))
        got = sum(w * (1 if here >> i & 1 else 0.8 if near >> i & 1 else 0.6 if off >> i & 1 else 0)
                  for i, w in enumerate(worth))
        if got > best:
            best, where = got, max(d, 0)
    return best, where


def _snippet(f: FileIndex, n: int, telling: dict[str, float], at: int | None,
             long: int) -> tuple[str, list[tuple[int, int]], int]:
    """The stretch of a page that has the most of the query (at: the word it begins with, when that is known, and long: how
    many there are), where in it the query's words stand, and which word of the page is in the middle of them. telling:
    those words in all their forms, with what each says about a page."""
    text = mend(f.record["pages"][n], f.known)
    begin = [m.start() for m in WORD.finditer(text)]  # where each word begins: f.page(n) has the same ones in the same order
    if not begin:
        return "", [], 0
    written = split(text)
    said = [fold(w) for w in written]
    spots = sorted([(i, w) for i, w in enumerate(said) if w in telling]
                   + [(i, part) for i, _, part in parts(written, said) if part in telling]
                   + [(bisect_left(begin, place), f"{kind}#{number}") for place, number in numbered(text) for kind in ASKED
                      if f"{kind}#{number}" in telling]
                   + [(bisect_left(begin, place), word) for place, _, word in initials(text) if word in telling])
    if at is None:
        long = 45
        def worth(i: int) -> tuple[float, int]:
            near = [w for j, w in spots if i <= j < i + long]
            return sum(telling[w] for w in set(near)), len(near)
        at = max((i for i, _ in spots), key=worth, default=0)
    found = [i for i, _ in spots if at <= i < at + long] or [at]
    start = max(0, min(begin[min(at, len(begin) - 1)] - SNIPPET_CHARS // 6, len(text) - SNIPPET_CHARS))
    while 0 < start < len(text) and not text[start - 1].isspace():
        start += 1
    chunk = text[start:start + SNIPPET_CHARS]
    if f.record.get("kind") != "pdf":
        chunk = re.sub(r"(?m)^#{1,6}\s", "", chunk)  # (what the app puts before a heading isn't one of its words)
    chunk = re.sub(r"\s+", " ", chunk).strip()
    if start + SNIPPET_CHARS < len(text):
        chunk = chunk.rsplit(" ", 1)[0] + " …"
    chunk = ("… " if start else "") + chunk
    marks = [m.span() for m in WORD.finditer(chunk) if fold(m[0]) in telling]
    marks += [(a, b) for a, b, word in initials(chunk) if word in telling]
    return chunk, sorted(marks), found[len(found) // 2]


def short_names(records: list[dict]) -> list[str]:
    """What the tutor calls each file: its title or its name without the ending, no two alike."""
    names = [r.get("title") or Path(r["name"]).stem for r in records]
    for longer in (lambda r: r["name"], lambda r: f"{r['name']} ({r['id'][:6]})"):
        often = Counter(names)
        names = [longer(r) if often[name] > 1 else name for r, name in zip(records, names)]
    return names


# ---------------------------------------------------------------------------
# What the tutor reads
# ---------------------------------------------------------------------------

BEST_CHARS = 12_000     # the text of the best page, when it is asked for with a search: a page with a table is longer than others
READ_CHARS = 24_000     # one reading of pages
CONTENTS_CHARS = 6_000  # one file's outline
BLOCK_CHARS = 6_000     # everything the tutor's instructions say about the files
LONGEST_TITLE = 90      # of a heading, in a list of them

# What a file is, by the role in its record, as the tutor is told.
ROLES = {"textbook": "textbook", "questions": "questions without answers", "answers": "answer key",
         "questions+answers": "questions with their answers", "notes": "notes", "slides": "slides",
         "reading": "a book being read"}
WITH_ANSWERS = ("answers", "questions+answers")
STUDIED = ("textbook", "notes", "slides", "questions", *WITH_ANSWERS)  # nobody minds hearing what comes later in these


def _pages(first: int, last: int) -> str:
    return f"p. {first}" if first == last else f"p. {first}–{last}"


def reading_positions(records: list[dict], reader: bool = False) -> list[int | None]:
    """The page the reader has got to in each file, for what is read for its own sake: what comes after it isn't to be given
    away. 0 if they haven't begun; None where it isn't known, and for what is studied. Of a book in several files, one for
    each canto, the last one with a position says where the reader is: those before it are read, those after it aren't.
    reader: in a book club that goes for every file but those whose role says otherwise; in a course, where the next chapter
    is there to be taught, only for one whose role is "reading"."""
    def for_its_own_sake(r: dict) -> bool:
        return r.get("role") == "reading" or (reader and r.get("role") not in STUDIED)
    out = [(r.get("position") or {}).get("page") if for_its_own_sake(r) else None for r in records]
    places = [_place(r) for r in records]
    reached: dict[tuple[str, ...], tuple[int, ...]] = {}  # for each book in several files, the one the reader is in
    for (book, number), page in zip(places, out):
        if number and page:
            reached[book] = max(reached.get(book, number), number)
    for i, (book, number) in enumerate(places):
        if records[i].get("role") not in STUDIED and number != reached.get(book, number):
            out[i] = 0 if number > reached[book] else _count(records[i])
    return out


def later_files(records: list[dict], record: dict) -> list[dict]:
    """The files that come after this one in the same book, where a book is in several. Once the reader's place is set in
    this one, a place in any of those no longer holds ("canto 3, not 5")."""
    book, number = _place(record)
    after = [r for r in records for other, n in [_place(r)] if number and other == book and n > number]
    return [r for r in after if r.get("role") not in STUDIED]


def _place(record: dict) -> tuple[tuple[str, ...], tuple[int, ...]]:
    """Which book a file is a piece of, and which piece: "Canto 05 Francesca" is number 5 of the files called "Canto". A
    file that is a whole has no number."""
    for name in (record.get("title") or "", Path(record["name"]).stem):
        written = split(name)
        words = [fold(w) for w in written]
        found = [(first, *part.split("#")) for first, _, part in parts(written, words)]
        found = [(first, kind, int(number)) for first, kind, number in found if kind in HOLDING]
        if found:
            return (*words[:found[0][0]], *(kind for _, kind, _ in found)), tuple(number for _, _, number in found)
    return (), ()


def _count(record: dict) -> int:
    return record.get("page_count") or len(record.get("pages") or [])


def printed_number(record: dict, page: int) -> str | None:
    """The number printed on a page, where the file knows it."""
    printed = record.get("printed") or []
    return str(printed[page - 1]) if page <= len(printed) and printed[page - 1] else None


def _plainly(number: str) -> str:
    """A number printed on a page as it is compared: "3-12", whichever dash the book has in it."""
    return "-".join(map(fold, split(str(number))))


def _printed(record: dict, page: int) -> str:
    """ (printed 104)", where that isn't the number the file has for the page anyway."""
    printed = printed_number(record, page)
    return f" (printed {printed})" if printed not in (None, str(page)) else ""


def page_number(record: dict, ref: int | str) -> int:
    """The page that a number means: 118 or "118" is counted in the file, "printed 104" or "printed xii" is the number on
    the page itself. A ValueError says what is wrong with a number that isn't there."""
    count, wanted = len(record["pages"]), str(ref).strip().lower()
    name = f'"{record.get("title") or Path(record["name"]).stem}"'
    if wanted.startswith("printed"):
        wanted = re.sub(r"^printed\W*(?:pages?|pp?\.)?\W*", "", wanted)
        if not any(record.get("printed") or []):
            raise ValueError(f"The numbers printed on the pages of {name} aren't known. Its pages are counted from 1 to "
                             f"{count}.")
        there = [n for n in range(1, count + 1) if _plainly(printed_number(record, n) or "") == _plainly(wanted)]
        if not there:
            raise ValueError(f"The printed page number {wanted} of {name} isn't there.")
        if len(there) > 1:
            on = listed([f"p. {n}" for n in there], quote="")
            raise ValueError(f"The printed page number {wanted} of {name} is on {on} as the file counts them: say which.")
        return there[0]
    number = re.fullmatch(r"(?:pages?|pp?\.?)?\s*(\d+)", wanted)
    if not number or not 1 <= int(number[1]) <= count:
        raise ValueError(f'{name} has pages 1 to {count}; "{ref}" isn\'t one of them.')
    return int(number[1])


def _page_text(record: dict, page: int) -> str:
    """A page as the tutor reads it: with its columns in line where it holds a table."""
    odd = "[Some letters on this page look wrong: view_page shows it as it is.]\n"
    odd = odd if page in (record.get("odd") or []) else ""
    table = (record.get("tables") or {}).get(str(page))
    if table:
        return f"{odd}[This page has a table; its columns are spaced as printed.]\n{table}"
    if record["pages"][page - 1].strip():
        return odd + record["pages"][page - 1]
    if page in (record.get("damaged") or []):
        return "(This page is damaged and couldn't be read. view_page may still show it.)"
    seen = ": it may be a picture or a scan. view_page shows it" if Path(record["name"]).suffix.lower() == ".pdf" else ""
    return f"(There is no text on this page{seen}.)"


def _page_head(f: FileIndex, name: str, page: int) -> str:
    section = f.section(page - 1)
    return f"=== {name} · page {page}/{len(f.record['pages'])}{_printed(f.record, page)}{section and f' · {section}'} ==="


def answer(index: MaterialIndex, query: str, file: str | None = None, limit: int = 6, read_best: bool = False,
           sent: Callable[[str], str] = lambda wanted: "") -> str:
    """What the search tool says: the pages found, and plainly what wasn't. read_best: with the text of the best page.
    sent: what there is to say of files that aren't in the materials (see tools._sent_before), asked if nothing fits well."""
    wanted = f"{query} {file or ''}"
    if not index.files:
        return "\n\n".join(filter(None, ("There are no study materials to search yet.", sent(wanted))))
    said, files, unknown = [], index.files, False
    if file:
        try:
            files = [index.file(file)]
        except UnclearFile as e:
            files, unknown = e.fits or files, not e.fits
            said.append(f'"{file}" could be {listed(e.names, "or")}: those were searched.' if e.fits
                        else f'No file is called "{file}": all of them were searched.')
    found = index.find_in(files, query, limit)
    where = "any file" if len(files) == len(index.files) else listed([index.names[f.record["id"]] for f in files], "or")
    verdict = []
    if not found.hits:
        verdict.append("Nothing found." + ("" if found.elsewhere else " Say you can't find it; don't quote from memory."))
    elif found.weak:
        verdict.append("No good match: no page has half of these words. If none of the pages below is it, say you can't "
                       "find it; don't quote from memory.")
    if found.missing:
        verdict.append(f"Not in {where}: {listed(found.missing)}.")
    verdict += [f'"{typed}" isn\'t there; the closest spelling is {listed(spelled, "or")}.'
                for typed, spelled in found.near.items()]
    verdict += [f"There is a better match in {e['file']}, p. {e['page']}." for e in found.elsewhere]
    if verdict:
        said.append(" ".join(verdict))
    if unknown or (found.weak and not found.elsewhere):
        said.append(sent(wanted))
    hits = found.hits[:3] if found.weak else found.hits
    ahead: dict[str, str] = {}  # the files with something in the list that isn't read yet, and how far the reader is
    for i, h in enumerate(hits, 1):
        record, position = index.records[h.file_id], index.read_to[h.file_id]
        unread = "" if position is None or h.to <= position else "NOT READ YET" if h.ahead else (
            f"NOT READ YET after p. {position}")
        if unread:
            ahead[h.file] = f"has got to p. {position} of {h.file}" if position else f"hasn't begun {h.file}"
        notes = (h.section, {"exact": "these exact words", "near": "nearly these words"}.get(h.quote), unread)
        said.append(" · ".join([f"{i}. {h.file} {_pages(h.page, h.to)}{_printed(record, h.page)}", *filter(None, notes)])
                    + f"\n{h.snippet or _page_text(record, h.page)}")
    if ahead:
        said.append(f"The reader {listed(list(ahead.values()), quote='')}. Don't quote or hint at what is marked NOT READ YET "
                    "unless they ask.")
    keys = list(dict.fromkeys(h.file for h in hits if index.records[h.file_id].get("role") in WITH_ANSWERS))
    if keys:
        said.append(f"{listed(keys)} {'has' if len(keys) == 1 else 'have'} the answers too: don't say or show one before "
                    "the learner has answered.")
    if read_best and hits and not found.weak and not hits[0].ahead:
        said.append(_best(index, hits[0]))
    return "\n\n".join(filter(None, said))


def _best(index: MaterialIndex, hit: Hit) -> str:
    """The text of the best page, with the pages after it while the thing found runs on over them."""
    f = next(f for f in index.files if f.record["id"] == hit.file_id)
    out, room, page, last = [], BEST_CHARS, hit.page, index.read_to[hit.file_id] or len(f.record["pages"])
    while page <= last and room > 200:
        text = f"{_page_head(f, hit.file, page)}\n{_page_text(f.record, page)}"
        if len(text) > room:
            if out:  # half a page more is no use
                break
            text = text[:room].rsplit("\n", 1)[0] + "\n[The page goes on: read_pages gives all of it.]"
        out.append(text)
        room -= len(text) + 1
        ended = re.search(r"[.!?:;)\]\"”’]\s*$", f.record["pages"][page - 1])
        # A question's answer often comes on the page after it.
        if page >= hit.to and (page > hit.page or (ended and f.record.get("role") not in ("questions+answers", "answers"))):
            break
        page += 1
    return "\n".join(out)


def read(index: MaterialIndex, file: str, start: int | str = 1, end: int | str | None = None) -> str:
    """The text of a run of pages, as much as fits in READ_CHARS, and where to go on. A page is a number as the file counts
    them or "printed 12"; "12 part 2" goes on with a page too long to show at once. (UnclearFile if the name isn't clear;
    a ValueError says what is wrong with a page number.)"""
    f = index.file(file)
    first_part = re.fullmatch(r"(.*?)\s+part\s+(\d+)", str(start).strip(), re.IGNORECASE)
    first = page_number(f.record, first_part[1] if first_part else start)
    last = max(first, page_number(f.record, end)) if end not in (None, "") else first
    name, record = index.names[f.record["id"]], f.record
    count, position = len(record["pages"]), index.read_to[record["id"]]
    size = room = READ_CHARS - 400  # what is said around the pages has room of its own
    out = []
    if position is not None and last > position:
        out.append(f"[The reader has got to p. {position}. Don't quote or hint at anything after it unless they ask.]"
                   if position else "[The reader hasn't begun this. Don't quote or hint at anything in it unless they ask.]")
    if record.get("text") == "garbled":
        out.append("[This file's text came out garbled: view_page shows a page as it is.]")
    for page in range(first, last + 1):
        text = f"{_page_head(f, name, page)}\n{_page_text(record, page)}"
        part = int(first_part[2]) if first_part and page == first else 1
        if part > 1 or len(text) > size:
            if page > first:  # it gets a reading of its own
                return "\n".join([*out, f"[Stopped before p. {page}, which is long. Go on with start_page {page}.]"])
            piece = text[(part - 1) * size:part * size]
            more = f'[This page goes on. Go on with start_page "{page} part {part + 1}".]' if part * size < len(text) else ""
            out += [t for t in (piece, more) if t]
            if more:
                return "\n".join(out)
            room -= len(piece)
            continue
        if len(text) + 1 > room:
            return "\n".join([*out, f"[Stopped here: p. {page} to {last} didn't fit. Go on with start_page {page}.]"])
        out.append(text)
        room -= len(text) + 1
    return "\n".join(out + ([f"[Next page: {last + 1}]"] if last < count else ["[That was the last page.]"]))


def contents(index: MaterialIndex, file: str) -> str:
    """A file's outline with its pages, as deep as fits in CONTENTS_CHARS (UnclearFile if the name isn't clear)."""
    record = index.file(file).record
    said = [f"{index.names[record['id']]}: {_what_it_is(record)}."]
    entries = _headings_of(record)
    # Without an outline, a page of contents that was found in the file says more than its running headers do.
    own, room = "" if outline_of(record) else (record.get("contents") or "").strip(), CONTENTS_CHARS // 2
    if len(own) > room:
        own = own[:own.rfind("\n", 0, room) + 1 or room] + "(It goes on: read_pages shows the page of contents itself.)"
    if entries:
        lines, more = _fit(entries, CONTENTS_CHARS - len(said[0]) - len(own) - 200, "\n")
        said += [lines, *([f"(+ {more} more headings. search_materials finds a heading by its words.)"] if more else [])]
    if own:
        said.append(f"Its own page of contents, with the page numbers as printed:\n{own}")
    if len(said) == 1:
        said.append("It has no headings that could be made out. Search it, or read its pages from the start.")
    return "\n".join(said)


def _headings_of(record: dict) -> list[tuple[str, int, int]]:
    """A file's headings as (title, page, level): its outline, or its running headers if it was read before there were
    outlines."""
    outline = outline_of(record)
    if outline:
        return outline
    return [(s["label"], s["start"], 1) for s in record.get("sections") or [] if s.get("label") and s["end"] > s["start"]]


def _fit(entries: list[tuple[str, int, int]], room: int, between: str) -> tuple[str, int]:
    """As many headings as fit in so many characters, and how many were left out: the deepest levels go first, and then some
    of the topmost, evenly, so that what is left still goes through the whole file."""
    levels = sorted({level for _, _, level in entries})
    def line(e: tuple[str, int, int]) -> str:
        indent = "  " * levels.index(e[2]) if between == "\n" else ""
        return f"{indent}p. {e[1]} {e[0][:LONGEST_TITLE]}"
    def text(kept: list) -> str:
        return between.join(line(e) for e in kept)
    for deepest in reversed(levels):
        kept = [e for e in entries if e[2] <= deepest]
        if len(text(kept)) <= room:
            return text(kept), len(entries) - len(kept)
    count = min(len(kept), room // 8)  # even the shortest takes that much
    while count > 0:
        some = [kept[i * len(kept) // count] for i in range(count)]
        if len(text(some)) <= room:
            return text(some), len(entries) - count
        count -= 1 + count // 20
    return "", len(entries)


def _what_it_is(record: dict) -> str:
    """A file in a few words: "questions with their answers, 28 pages"."""
    count, role = _count(record), ROLES.get(record.get("role") or "")
    return (f"{role}, " if role else "") + f"{count} page{'' if count == 1 else 's'}"


def _pages_to_see(record: dict) -> list[int]:
    """The pages that only view_page can show: those without text, of a PDF."""
    return (record.get("empty") or []) if Path(record["name"]).suffix.lower() == ".pdf" else []


def _how_far(record: dict, position: int | None) -> str:
    """How much of a file has been read, if that is known. position: as reading_positions has it."""
    if position is None:
        read_to = (record.get("position") or {}).get("page")
        return f" They have read to p. {read_to}." if read_to else ""
    if position in (0, _count(record)):
        return " The reader has read it." if position else " The reader hasn't begun it."
    return f" The reader has got to p. {position}."


def _about(record: dict, name: str, position: int | None) -> str:
    """What the tutor is told about a file besides its headings. What to do about it is said once for all files: _rules."""
    file = f" ({record['name']})" if name not in (Path(record["name"]).stem, record["name"]) else ""
    said = [f'"{name}"{file}: {_what_it_is(record)}.']
    damaged = record.get("damaged") or []
    empty = [n for n in _pages_to_see(record) if n not in damaged]
    if len(empty) > 0.8 * _count(record):
        said.append("Its pages are pictures without text: a search finds next to nothing in it.")
    elif empty:
        said.append(f"Pages {listed([str(n) for n in empty], most=8, quote='')} have no text." if len(empty) > 1 else
                    f"Page {empty[0]} has no text.")
    if damaged:
        said.append(f"Pages {listed([str(n) for n in damaged], most=8, quote='')} are damaged and couldn't be read."
                    if len(damaged) > 1 else f"Page {damaged[0]} is damaged and couldn't be read.")
    if record.get("text") in ("garbled", "check"):
        said.append("Its text came out garbled." if record["text"] == "garbled" else
                    "Some of its text may have come out wrong.")
    return " ".join(said) + _how_far(record, position)


def _rules(summaries: list[dict], names: list[str], positions: list[int | None]) -> str:
    """What to do about the files, said once however many of them it goes for."""
    rules = ["material_contents lists the headings left out here."]
    if any(_pages_to_see(r) or r.get("text") in ("garbled", "check") for r in summaries):
        rules.append("view_page shows a page that has no text or whose text looks wrong.")
    if any(r.get("role") in WITH_ANSWERS for r in summaries):
        rules.append("Don't say or show an answer from a file with answers before the learner has answered.")
    if any(position is not None and position < _count(r) for r, position in zip(summaries, positions)):
        rules.append("Don't quote or hint at anything the reader hasn't got to yet, unless they ask.")
    unknown = [n for r, n, position in zip(summaries, names, positions) if r.get("role") == "reading" and position is None]
    if unknown:
        rules.append(f"How far the reader has got in {listed(unknown, most=3)} isn't known: ask, note it with "
                     "set_reading_position, and give nothing away until then.")
    return " ".join(rules)


def block(summaries: list[dict], reader: bool = False) -> str:
    """The part of the tutor's instructions about the materials, at most BLOCK_CHARS however many there are. reader: a
    book club's materials (the book and what the reader keeps beside it), not a course's."""
    head = "# The reader's materials" if reader else "# Study materials"
    if not summaries:
        return head + ("\n\nNo files have been added yet. Talk from your own knowledge of the book. If they want the exact words "
                       "of a passage, give them what you are sure of, and say where in the book it stands. (The app itself tells "
                       "them that they can add the text; leave that out of the talk.)\n" if reader else
                       "\n\nNo materials have been uploaded yet. Teach from your own knowledge, and suggest once, not in the "
                       "middle of something, that they add their course materials, so that practice can come from them.\n")
    head += (f"\n\nThe {'reader' if reader else 'learner'} has added these files. Call a file by the name in quotes, or a "
             "clear part of it. A page number is the file's own count; the number printed on the page can differ, and "
             "search gives both.\n\n")
    names, positions = short_names(summaries), reading_positions(summaries, reader)
    rules = f"\n\n{_rules(summaries, names, positions)}\n"
    lines = [f"- {_about(*of)}" for of in zip(summaries, names, positions)]
    room = BLOCK_CHARS - len(head) - len(rules)
    if sum(len(line) + 1 for line in lines) > room:
        lines = _names_only(summaries, names, positions, room)
    else:
        lines = [*map(str.__add__, lines, _shared_out(summaries, room - sum(len(line) + 1 for line in lines)))]
    return head + "\n".join(lines) + rules


def _shared_out(summaries: list[dict], room: int) -> list[str]:
    """Each file's headings. First the top of its outline, as much of it as its fair share of the room will hold; then the
    levels under it, where there is still room for the whole of one. The files that need least come first, so that what
    they leave over goes round."""
    out = [""] * len(summaries)
    entries = [_headings_of(r) for r in summaries]
    tops = {i: _top(e) for i, e in enumerate(entries) if e}
    needs = [sum(min(len(title), LONGEST_TITLE) + 10 for title, _, _ in e) for e in entries]
    turns = sorted(tops, key=lambda i: needs[i])
    for shown in (tops, entries):
        for done, i in enumerate(turns):
            share = room // (len(turns) - done) if shown is tops else len(out[i]) + room
            text, more = _fit(shown[i], share - 30, "; ")
            more += len(entries[i]) - len(shown[i])
            if text:
                room += len(out[i])
                out[i] = f" Contents: {text}" + (f" (+ {more} more)." if more else ".")
                room -= len(out[i])
    return out


def _names_only(summaries: list[dict], names: list[str], positions: list[int | None], room: int) -> list[str]:
    """What is said about more files than can be described: their names, as many as fit."""
    kept: dict[int, str] = {}
    room -= 80  # for how many are left out
    # A book that is being read is never the one left out.
    for i, r in sorted(enumerate(summaries), key=lambda e: not positions[e[0]]):
        line = f'- "{names[i]}": {_what_it_is(r)}.{_how_far(r, positions[i])}'
        if len(line) + 1 > room:
            break
        kept[i] = line
        room -= len(line) + 1
    left = len(summaries) - len(kept)
    more = [f"- and {left} more files that don't fit here: search_materials looks in all of them."] if left else []
    return [*(kept[i] for i in sorted(kept)), *more]


def _top(entries: list[tuple[str, int, int]]) -> list[tuple[str, int, int]]:
    """The top of an outline: its first level, or as many as it takes for more than a title or two parts."""
    for level in sorted({l for _, _, l in entries}):
        kept = [e for e in entries if e[2] <= level]
        if len(kept) >= 4:
            return kept
    return entries
