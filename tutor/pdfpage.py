"""The words of a page of a PDF as it is printed: without what is drawn twice, with what stands above its line or below it
marked as that, and a table with its columns in line.

pypdf says what each letter is. Where it stands is worked out here, and from that what is a word, a line and a column."""

from __future__ import annotations

import contextlib
import math
import re
import statistics
import unicodedata
from collections import Counter
from functools import partial
from typing import Callable, Collection, Iterator, NamedTuple

import pypdf
from pypdf.generic import (ArrayObject, ByteStringObject, ContentStream, DictionaryObject, FloatObject, NameObject, NumberObject,
                           RectangleObject)

from .office import SET_OFF, in_a_line
from .text import clean, plain

TABLE_MIN_ROWS = 3

_MARK_RE = re.compile("[\x0e-\x11]")  # one of those around what stands above its line or below it (see office.SET_OFF)
_HANGS_RE = re.compile("(?:[\x0e\x10][^\x0e-\x11]*[\x0f\x11])+$")  # such a one at the end
_LEFTWARD_RE = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]")  # Hebrew, Arabic
_TIED_RE = re.compile("/((?:f_)+[fijlt]|[cst]_[ti])")  # letters printed as one, by a name that pypdf doesn't know: "/f_i"
_DOTS_RE = re.compile(r"([.·])(?: ?\1){5,}")  # those that lead to a figure: "Rent . . . . . . 12"
_SAYS_RE = re.compile(rb"T[jJ]|Do|['\"]")  # what is drawn has words in it, or has something placed on it that may have some
_SHOWS = {b"Tj": 0, b"TJ": 0, b"'": 0, b'"': 2}  # the operations that draw letters, and where each of them has the letters
_LOOKS = {b"Tf", b"Tc", b"Tw", b"Tz", b"TL", b"Ts", b"Tr"}  # those that say how letters are drawn from then on
_PLACES = {b"BT", b"Td", b"TD", b"Tm", b"T*"}
_PAINTS = {b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*", b"sh", b"Do", b"INLINE IMAGE"}


def read(page) -> tuple[str, Callable[[], str | None]]:
    """A page's text; and what gives the page with its columns kept in line, if it holds a table of figures (None if it doesn't).

    Smaller letters right behind others, somewhat higher than those or lower, come as "9,000^1" and "CO_2". As figures like the
    others, the number of a note would make another amount of the one it stands at: "9,0001"."""
    reading = _Reading(page)
    try:
        words = _joined(_closed_up(_without_doubles(_words(page, reading))))
        text = clean(_DOTS_RE.sub(r"\1" * 5, in_a_line(_in_lines(words))))
    except Exception:  # noqa: BLE001 - where its letters stand is beyond the app; what they are isn't yet
        return clean(_MARK_RE.sub("\x15", reading.text)), lambda: None
    return text, partial(_table, words, text)


# ---------------------------------------------------------------------------
# What is drawn, and where
# ---------------------------------------------------------------------------

class _Show(NamedTuple):
    """An operation that draws letters."""

    looks: dict[bytes, list]  # the font and so on, by the operation that sets it
    resources: DictionaryObject  # where the font is
    shown: object  # the letters as the file has them, or a list of those and of how far they are pushed together
    place: list[float] | None  # None: they follow on the ones before
    on: int  # 0 for the page itself, or which of the drawings placed on it in another size: a slide on a sheet
    painted: int  # how often something was painted before them, which may cover what stood there

    @property
    def seen(self) -> bool:
        """Words behind a scan aren't: they are what a program made of the picture."""
        return self.looks[b"Tr"][-1] != 3


class _Reading:
    """A page as pypdf goes through it: the operations that draw letters, and the text that pypdf makes of them."""

    def __init__(self, page):
        self.text, self.shows = "", []
        self.whole = True  # False once an operation wasn't as it should be, so that letters may be missing in `shows`
        self._painted = 0
        self._placed: list[tuple[int, float, float]] = []  # each drawing on the page: which it is on, the size of that, its own
        self._sizes: dict[int, Counter] = {}  # in which sizes the letters of each are drawn, of the page (0) too
        self._looks = {how: [NumberObject(100 * (how == b"Tz"))] for how in _LOOKS - {b"Tf"}}
        self._saved: list[dict] = []
        self._inside = [(page.get("/Resources", DictionaryObject()).get_object(), 0, self._looks, [1, 0, 0, 1, 0, 0])]
        self._moved = True
        contents = page.get_contents()
        if contents is not None and _SAYS_RE.search(contents.get_data()):  # (to go through a drawing's lines takes long)
            self.text = page.extract_text(visitor_operand_before=self._before, visitor_operand_after=self._after) or ""
        # A drawing in the same size as what it is on is part of that: a form's labels, what is filled in, a pale line.
        part_of = [0]
        for n, (on, its_size, size) in enumerate(self._placed, 1):
            sizes = [its_size, *(at for at, _ in self._sizes.get(on, Counter()).most_common(1))]
            part_of.append(part_of[on] if any(abs(size - at) < 0.02 * at for at in sizes) else n)
        self.shows = [show._replace(on=part_of[show.on]) for show in self.shows]

    def _before(self, operator: bytes, operands: list, cm: list, tm: list) -> None:
        try:  # (pypdf would leave out the rest of a drawing, and say nothing)
            self._note(operator, operands, cm, tm)
        except Exception:  # noqa: BLE001
            self.whole = False

    def _note(self, operator: bytes, operands: list, cm: list, tm: list) -> None:
        if operator in _SHOWS and len(operands) > _SHOWS[operator]:
            self._show(operator, operands, cm, tm)
        elif operator in _LOOKS:
            self._looks = {**self._looks, operator: list(operands)}
        elif operator in _PLACES:
            self._moved = True
            if operator == b"TD":
                self._looks = {**self._looks, b"TL": [FloatObject(-operands[1])]}
        elif operator == b"q":
            self._saved.append(self._looks)
        elif operator == b"Q" and self._saved:
            self._looks = self._saved.pop()
        if operator in _PAINTS:
            self._painted += 1
        if operator == b"Do":
            form, self._moved, (resources, on, _, whole) = {}, True, self._inside[-1]
            self._inside.append((resources, on, self._looks, whole))  # (_after takes one away, whatever becomes of this)
            with contextlib.suppress(Exception):  # (it isn't there, or can't be opened)
                if (thing := resources["/XObject"][operands[0]])["/Subtype"] == "/Form":
                    form = thing
                    if not _SAYS_RE.search(form.get_data()):
                        operands[0] = NameObject("/Nothing")  # which pypdf doesn't find, and goes on
            placed = _times([float(n) for n in form.get("/Matrix", (1, 0, 0, 1, 0, 0))], _times(cm, whole))
            self._placed.append((on, math.hypot(*whole[:2]), math.hypot(*placed[:2])))
            self._inside[-1] = form.get("/Resources", resources).get_object(), len(self._placed), self._looks, placed

    def _show(self, operator: bytes, operands: list, cm: list, tm: list) -> None:
        line, moved = tm, self._moved
        if operator in (b"'", b'"'):
            down, moved = float(self._looks[b"TL"][-1]), True
            line = [*tm[:4], tm[4] - down * tm[2], tm[5] - down * tm[3]]
            if operator == b'"':
                self._looks = {**self._looks, b"Tw": [operands[0]], b"Tc": [operands[1]]}
        resources, on, _, whole = self._inside[-1]
        self._sizes.setdefault(on, Counter())[round(math.hypot(*cm[:2]) * math.hypot(*whole[:2]), 3)] += 1
        self.shows.append(_Show(self._looks, resources, operands[_SHOWS[operator]],
                                _times(line, _times(cm, whole)) if moved else None, on, self._painted))
        self._moved = False

    def _after(self, operator: bytes, *_) -> None:
        if operator == b"Do":
            self._looks, self._moved = self._inside.pop()[2], True


def _times(m: list, n: list) -> list[float]:
    return [m[0] * n[0] + m[1] * n[2], m[0] * n[1] + m[1] * n[3], m[2] * n[0] + m[3] * n[2], m[2] * n[1] + m[3] * n[3],
            m[4] * n[0] + m[5] * n[2] + n[4], m[4] * n[1] + m[5] * n[3] + n[5]]


class _Letters(NamedTuple):
    """The letters that an operation draws, one by one. Where they stand is counted along their line and up from it, as if the
    page were turned so that they are upright."""

    kinds: list[tuple[int, int]]  # for each its font, and the number that the file has for it there
    places: list[tuple[float, float]]
    ends: list[float]
    each: int  # how many bytes of the file a letter takes
    size: float
    em: float  # the size by which they are as wide as they are: less than the other for letters that are made narrow
    turned: int  # by how many degrees


def _letters(shows: list[_Show]) -> Iterator[_Letters]:
    fonts, place, at = {}, [1, 0, 0, 1, 0, 0], 0.0
    for show in shows:
        size, between, word, wider, rise = (float(show.looks[how][-1]) for how in (b"Tf", b"Tc", b"Tw", b"Tz", b"Ts"))
        key = id(show.resources), show.looks[b"Tf"][0]
        if key not in fonts:
            font = show.resources["/Font"][key[1]]
            fonts[key] = id(font), *_widths(font)
        font, each, wide, height = fonts[key]
        if show.place:
            place, at = show.place, 0.0
        a, b, c, d, x, y = place
        way = -1 if size * wider < 0 else 1
        turned = round(math.degrees(math.atan2(b * way, a * way)))
        if abs(turned - 90 * round(turned / 90)) < 3:
            turned = 90 * round(turned / 90)
        cos, sin = math.cos(math.radians(turned)), math.sin(math.radians(turned))
        x, y = x + rise * c, y + rise * d
        x, y, along, up = x * cos + y * sin, y * cos - x * sin, a * cos + b * sin, b * cos - a * sin
        out = _Letters([], [], [], each, abs(size) * height * math.hypot(c, d),
                       abs(size * wider / 100) * height * math.hypot(a, b), turned % 360)
        # (Letters that stand far apart are words of their own: "789" can be the headings of three columns.)
        apart = between * wider / 100 if abs(between) > 0.5 * height * abs(size) else 0.0
        for part in show.shown if isinstance(show.shown, list) else [show.shown]:
            if isinstance(part, (bytes, str)):
                codes = part.original_bytes
                for code in codes if each == 1 else (high * 256 + low for high, low in zip(codes[::2], codes[1::2])):
                    out.kinds.append((font, code))
                    out.places.append((x + at * along, y + at * up))
                    at += (wide(code) * size + between) * wider / 100
                    out.ends.append(x + (at - apart) * along)
                    at += word * (code == 32 and each == 1) * wider / 100
            elif isinstance(part, (int, float)):
                at -= float(part) / 1000 * size * wider / 100
        yield out


def _widths(font) -> tuple[int, Callable[[int], float], float]:
    """How many bytes of the file a letter of this font takes; how wide each is, by the number it has there; and how high they are:
    1, unless the font is drawn in a measure of its own."""
    if font["/Subtype"] == "/Type0":
        if font["/Encoding"] != "/Identity-H":
            raise ValueError  # /W goes by other numbers than those in the file, or its letters stand one below the other
        inner = font["/DescendantFonts"][0]
        given, wide, n = inner.get("/W", ArrayObject()).get_object(), {}, 0  # first [w w w ...], or first last w
        while n + 1 < len(given):
            first, then = int(given[n]), given[n + 1].get_object()
            if isinstance(then, list):
                wide.update(enumerate(map(float, then), first))
            else:
                wide.update(dict.fromkeys(range(first, min(int(then), 0xFFFF) + 1), float(given[n + 2])))
            n += 2 if isinstance(then, list) else 3
        return 2, lambda code, other=float(inner.get("/DW", 1000)): wide.get(code, other) / 1000, 1.0
    if "/Widths" in font:
        unit = abs(float(font["/FontMatrix"][0])) if "/FontMatrix" in font else 0.001
        widths, first = [float(w) * unit for w in font["/Widths"]], int(font.get("/FirstChar", 0))
        high = 2 * statistics.median([w for w in widths if w] or [0.5]) if "/FontMatrix" in font else 1.0
        return 1, lambda code: widths[code - first] if 0 <= code - first < len(widths) else 0.5 * high, high
    # One of the fonts that every program has: pypdf knows how wide their letters are.
    from pypdf._codecs.core_font_metrics import CORE_FONT_METRICS
    usual = CORE_FONT_METRICS[font["/BaseFont"][1:]].character_widths
    return 1, lambda code: usual.get(bytes([code]).decode("cp1252", "replace"), 500) / 1000, 1.0


def _alphabet(page, shows: list[_Show], letters: list[_Letters]) -> dict[tuple[int, int], str]:
    """What each kind of letter says: pypdf reads them from a page that has each of them once, one below the other."""
    kinds, names, fonts, operations = {}, {}, DictionaryObject(), []
    for show, some in zip(shows, letters):
        for kind in some.kinds:
            if kind not in kinds:
                if kind[0] not in names:
                    names[kind[0]] = NameObject(f"/F{len(names)}")
                    fonts[names[kind[0]]] = show.resources["/Font"].raw_get(show.looks[b"Tf"][0])
                place = [NumberObject(n) for n in (1, 0, 0, 1, 0, -20 * len(kinds))]
                operations += [([], b"BT"), ([names[kind[0]], NumberObject(10)], b"Tf"), (place, b"Tm"),
                               ([ByteStringObject(kind[1].to_bytes(some.each))], b"Tj"), ([], b"ET")]
                kinds[kind] = len(kinds)
    said: dict[int, str] = {}

    def heard(text: str, _cm, tm: list, *_) -> None:
        if text := text.strip("\n"):
            said[round(tm[5] / -20)] = _MARK_RE.sub("\x15", text)  # (some fonts have a letter there)

    contents = ContentStream(None, page.pdf)
    contents.operations = operations
    alone = pypdf.PageObject(page.pdf)
    alone.update({NameObject("/Type"): NameObject("/Page"), NameObject("/MediaBox"): RectangleObject((0, 0, 612, 792)),
                  NameObject("/Resources"): DictionaryObject({NameObject("/Font"): fonts}), NameObject("/Contents"): contents})
    alone.extract_text(visitor_text=heard)
    return {kind: said.get(n, "") for kind, n in kinds.items()}


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

class _Word(NamedTuple):
    """Letters that stand together on a page; and in a table, words that do. Where it stands is counted as in `_Letters`."""

    said: str
    x: float
    end: float  # without the number of a note at its end, which hangs out of a column of amounts
    till: float  # with it
    y: float
    size: float
    em: float
    near: float  # how far apart letters may stand that are of one word
    turned: int
    on: int  # as in _Show
    first: int  # the numbers of the first and the last operation that draws it
    last: int
    spaced: bool  # whether the file has a space before it
    seen: bool
    painted: int
    letters: tuple[tuple[tuple[int, int], float], ...]  # each by its kind, and where it begins

    def past(self, other: _Word) -> tuple[float, float]:
        """How far it begins behind the end of another, and above the line of that."""
        x, y = self.x, self.y
        if self.turned != other.turned:  # (letters on a curve)
            by = math.radians(self.turned - other.turned)
            x, y = x * math.cos(by) - y * math.sin(by), x * math.sin(by) + y * math.cos(by)
        return x - other.till, y - other.y

    def and_then(self, more: _Word, between: str = "") -> _Word:
        """The two of them as one."""
        return self._replace(said=self.said + between + more.said, end=max(self.end, more.end), till=max(self.till, more.till),
                             last=more.last, letters=self.letters + more.letters)


def _words(page, reading: _Reading) -> list[_Word]:
    """The words of a page in the order of the file, each as far as one operation draws it. ValueError: they can't be told."""
    letters = list(_letters(reading.shows))
    alphabet = _alphabet(page, reading.shows, letters) if any(some.kinds for some in letters) else {}
    said = "".join(alphabet[kind] for some in letters for kind in some.kinds)
    if not reading.whole or _count(said) != _count(_MARK_RE.sub("\x15", reading.text)):
        raise ValueError  # some of its letters aren't here, or aren't what they are for pypdf
    if _LEFTWARD_RE.search(said):
        raise ValueError  # print has the letters of such words the other way round
    if sum(len(some.kinds) * (1 if show.seen else -1) for show, some in zip(reading.shows, letters)) < 0:
        raise ValueError  # a scan: the words behind it aren't quite where they are in the picture
    alphabet = {kind: _TIED_RE.sub(lambda m: m[1].replace("_", ""), said) for kind, said in alphabet.items()}
    blanks = {kind[0]: (end - x) / (some.em or 1) for some in letters for kind, (x, _), end in zip(some.kinds, some.places, some.ends)
              if alphabet[kind] == " "}  # how wide the space of a font is
    out, (lowest, highest, last), spaced = [], _edges(page), False
    for number, (show, some) in enumerate(zip(reading.shows, letters)):
        if not some.kinds:
            continue
        x, y = some.places[0]
        if some.turned == 0 and (y > highest or y + some.size < lowest or x > last):
            continue  # not on the page one sees: a printer's line above it, with the file's name and the hour
        near = 0.475 * min(max(blanks.get(some.kinds[0][0], 0.25), 0.2), 0.6) * some.em  # (as pypdf has it)
        # The space at the end of what was drawn before this counts if this goes on in the same line.
        spaced = (spaced and out[-1].turned == some.turned and out[-1].x < x and abs(out[-1].y - y) < 0.1 * some.size)
        runs = []
        for n, kind in enumerate(some.kinds):
            x, y = some.places[n]
            if not alphabet[kind].strip():
                spaced = spaced or alphabet[kind] != ""
            elif runs and not spaced and some.places[runs[-1][1][-1]][0] < x < some.ends[runs[-1][1][-1]] + near:
                runs[-1][1].append(n)
            else:
                runs.append((spaced, [n]))
                spaced = False
        for before, run in runs:
            (x, y), end, said = some.places[run[0]], some.ends[run[-1]], "".join(alphabet[some.kinds[n]] for n in run)
            out.append(_Word(said, x, end, end, y, some.size, some.em, near, some.turned, show.on, number, number, before,
                             show.seen and some.size > 0, show.painted, tuple((some.kinds[n], some.places[n][0]) for n in run)))
        spaced = spaced and bool(out)
    return out


def _count(text: str) -> Counter:
    return Counter(re.sub(r"\s", "", text))


def _edges(page) -> tuple[float, float, float]:
    """How far down, up and to the right one sees the page."""
    with contextlib.suppress(Exception):  # (it doesn't say, or nothing that is a page)
        left, foot, right, top = (float(edge) for edge in page.cropbox)
        if abs(right - left) > 10 and abs(top - foot) > 10:
            return min(foot, top), max(foot, top), max(left, right)
    return -math.inf, math.inf, math.inf


def _without_doubles(words: list[_Word]) -> list[_Word]:
    """These without those that draw only what others draw as well, letter upon letter: so that a line looks bold or, a little
    beside it, has a shadow; or as some printer drivers do, a few of its letters first and then all of them. No letter goes."""
    letters, there = [], {}
    for n, w in enumerate(words):
        letters.append([])
        step = 2 ** round(math.log2(w.size or 1)) / 8
        for kind, x in w.letters:
            key = w.turned, kind, step, round(x / step), round(w.y / step)
            if w.seen and len(there.setdefault(key, [])) < 30:  # (no page needs more of one letter in one place)
                there[key].append((x, w.y, n, len(letters[n])))
            letters[n].append((key, x))
    out: set[int] = set()
    close: set[int] = set()  # those with no space before them where they are drawn again

    def again(some: Collection[int], painted: int | None = None) -> list[list[tuple[int, int]]]:
        """Where else each letter of these words is drawn, in the same place or a hair beside it: which word, and which letter
        there. [] if one of them isn't anywhere (or, with `painted`, nowhere else before something was painted again)."""
        found = []
        for n in some:
            y, near = words[n].y, 0.1 * words[n].size
            for (turned, kind, step, across, up), x in letters[n]:
                found.append([(m, k) for i in (-1, 0, 1) for j in (-1, 0, 1)
                              for a, b, m, k in there.get((turned, kind, step, across + i, up + j), ())
                              if m not in out and m not in some and abs(a - x) + abs(b - y) < near
                              and painted in (None, words[m].painted)])
                if not found[-1]:
                    return []
        return found

    # (Of two that are the same, the first stays, or the one that is seen.)
    for n in sorted(range(len(words)), key=lambda n: (words[n].seen, -len(letters[n]), -n)):
        if found := again((n,), words[n].painted if words[n].seen else None):
            out.add(n)
            if not words[n].spaced:
                close.update(m for m, k in found[0] if k == 0)
    # The same letters once more, a little to the side of the others.
    alike: dict[tuple, list[int]] = {}
    for n, w in enumerate(words):
        if w.seen and n not in out:
            before = alike.setdefault((w.turned, w.painted, *(kind for kind, _ in w.letters)), [])
            shifts = ((abs(w.x - words[m].x) / w.size, abs(w.y - words[m].y) / w.size) for m in before[-20:])
            if any(max(across, up) < 0.25 and (len(w.said) > 2 or up > 0.02 and (w.said.isalnum() or w.said in tuple("$€£¥")))
                   for across, up in shifts):
                out.add(n)
            else:
                before.append(n)
    # Once something has been painted in between, it may cover what stood there: "Due May 1" can be a correction of
    # "Due May 15". So then all of a line has to be there, and with nothing more to it.
    lines: list[list[int]] = []
    drawn: dict[int, list[int]] = {}  # the words that one operation draws, by its number
    for n, w in enumerate(words):
        if w.seen and n not in out:
            last = words[lines[-1][-1]] if lines else None
            if (not last or (w.on, w.turned) != (last.on, last.turned) or w.x < last.x + 0.1 * last.em
                    or abs(w.y - last.y) > 0.1 * last.size):
                lines.append([])
            lines[-1].append(n)
            drawn.setdefault(w.first, []).append(n)
    for line in reversed(lines[1:]):
        if found := again(dict.fromkeys(line)):
            there_too = Counter(m for m, _ in {one for some in found for one in some})
            if all(there_too[m] == len(letters[m]) for number in {words[m].first for m in there_too} for m in drawn[number]):
                out.update(line)
    return [w._replace(spaced=w.spaced and n not in close) for n, w in enumerate(words) if n not in out]


def _closed_up(words: list[_Word]) -> list[_Word]:
    """These, with those letters as words that stand apart from each other, but evenly, as some headings are set: "K E Y". Only
    on a page that has its spaces written out, so that one can see that there is none."""
    if sum(w.spaced for w in words) < len(words) / 10:
        return words
    lines: list[list[_Word]] = []
    for w in words:
        last = lines[-1][-1] if lines else None
        if (last and (w.on, w.turned, w.seen) == (last.on, last.turned, last.seen) and w.x > last.x
                and abs(w.y - last.y) < 0.1 * w.size and abs(w.em - last.em) < 0.02 * w.em):
            lines[-1].append(w)
        else:
            lines.append([w])
    out = []
    for line in lines:
        gaps = [(b.x - a.till) / b.em for a, b in zip(line, line[1:]) if not b.spaced]
        usual = statistics.median(gaps or [0])
        even = sum(abs(gap - usual) < (0.08 if len(gaps) > 3 else 0.03) for gap in gaps) > 0.8 * len(gaps)
        letters = [w.said for w in line if len(w.letters) == 1]
        wide = 0.1 < usual < (0.6 if any(w.spaced for w in line[1:]) else 0.35) and even and (
            len(letters) > 0.6 * len(line) and (sum(map(str.isalpha, letters)) > 3 or len(gaps) > 1 and (
                all(map(str.isupper, letters)) or usual < 0.25 and _numeric("".join(letters))))
            # (Some of the letters are near enough to each other as it is. But whole words can be, too.)
            or len(gaps) > 3 and usual < 0.2 and statistics.median(len(w.letters) for w in line) < 3)
        for n, w in enumerate(line):
            if wide and n and not w.spaced and w.x - out[-1].till < (usual + 0.1) * w.em:
                out[-1] = out[-1].and_then(w)
            else:
                out.append(w)
    return out


def _joined(words: list[_Word]) -> list[_Word]:
    """These, with those as one that touch; and what stands right behind a word, smaller and above its line or below it, as part
    of that word between the marks for it."""
    out: list[_Word] = []
    hangs: _Word | None = None  # what stands above the line or below it at the end of the last of them
    for w in words:
        if not out or w.on != (last := out[-1]).on or not (w.seen and last.seen):
            out.append(w)
            hangs = None
            continue
        gap, above = w.past(last)
        above, size, near = above / last.size, w.size / last.size, min(w.near, last.near)
        how = "" if last.said[-1] in "∑∏∫" else _set_off(above) or (
            "subscript" if abs(above) <= 0.08 and w.said.isdigit() and last.said[-1] in "/⁄" else "")  # (the 2 of "5 1/2")
        if hangs and (within := _set_off_within(hangs, w)):  # the 2 of "e^(-x^2)", or of "e^(-t/2)"
            out[-1] = last._replace(said=last.said[:-1] + within + last.said[-1], till=max(last.till, w.till), last=w.last,
                                    letters=last.letters + w.letters)
            hangs = hangs._replace(till=max(hangs.till, w.till))
        elif how and 0.45 < size < 0.86 and gap > last.end - last.till - 0.5 * last.em and (
                gap < near and not w.spaced or hangs and gap < 0.6 * w.em):
            begins, ends = SET_OFF[how]
            blank = " " * (w.spaced or gap > near)
            out[-1] = last._replace(said=f"{last.said}{begins}{blank}{w.said}{ends}", till=max(last.till, w.till), last=w.last,
                                    letters=last.letters + w.letters)
            hangs = w
        elif abs(above) <= 0.08 and abs(gap) < near and not w.spaced and w.turned == last.turned and not _led_to(last, w):
            both = last.said[-1] in "\x0f\x11" and last.said[-2].isdigit() and w.said[0].isdigit()  # log_2 8
            out[-1] = last.and_then(w, " " * both)
            hangs = None
        else:
            out.append(w)
            hangs = None
    return out


def _led_to(dots: _Word, w: _Word) -> bool:
    """Whether it is a figure that dots lead up to. (It isn't one word with them, however near it is.)"""
    return bool(re.search(r"[.·]{4,}$", dots.said) and re.match(r"[(−–-]?[$€£¥]?[(−–-]?\d|[$€£¥]", w.said))


def _set_off(above: float) -> str:
    return "superscript" if 0.15 < above < 0.75 else "subscript" if -0.45 < above < -0.08 else ""


def _set_off_within(hangs: _Word, w: _Word) -> str:
    """A word as it goes on what hangs above or below its line already, or "" if it doesn't belong there."""
    gap, above = w.past(hangs)
    above, size = above / hangs.size, w.size / hangs.size
    if 0.45 < size < 0.86 and abs(gap) < w.near and not w.spaced and (how := _set_off(above)):
        return w.said.join(SET_OFF[how])
    # Under the line of a fraction, which was drawn between the two.
    if (0.9 < size < 1.1 and -1.6 < above < -0.6 and hangs.x < w.till and w.x < hangs.till and hangs.painted < w.painted
            and hangs.said.isalnum()):
        return "/" + w.said
    return ""


def _in_lines(words: list[_Word]) -> str:
    """The words in the order of the file, each line of print on a line of its own."""
    rows: list[list[_Word]] = []
    for w in words:
        if rows and (w.on, w.turned) == (rows[-1][-1].on, rows[-1][-1].turned) and (
                abs(w.y - rows[-1][-1].y) < 0.1 * rows[-1][-1].size):
            rows[-1].append(w)
        else:
            rows.append([w])
    for n, row in enumerate(rows):  # (some programs draw a line from its end, or its bold words last)
        if any(b.x < a.x - 0.3 * b.em for a, b in zip(row, row[1:])):
            by_place = sorted(row, key=lambda w: w.x)
            if all(b.x > a.till - 0.3 * b.em for a, b in zip(by_place, by_place[1:])):  # (unless one line lies on another)
                rows[n] = by_place
    text, line = [], []
    low = high = 0.0  # how far the words of this line stand below the first of them, and above
    for w in (w for row in rows for w in row):
        if line:
            last, (_, up), (gap, above), size = line[-1], w.past(line[0]), w.past(line[-1]), min(w.size, line[-1].size)
            if (w.on != last.on or max(low - up, up - high) > 0.8 * size or math.cos(math.radians(w.turned - last.turned)) < 0.7
                    or w.x < line[0].x - w.em and abs(above) > 0.3 * size):  # (another column, a little higher or lower)
                text.append("\n")
                line, low, high = [], 0.0, 0.0
            else:
                low, high = min(low, up), max(high, up)
                back = last.till + gap < last.letters[-1][1] + 0.05 * w.em  # it lies across the other, or over it
                note = abs(above) > 0.08 * size and last.size < 0.86 * w.size and last.said[-1].isdigit() and w.said[0].isdigit()
                if w.spaced or note or gap > min(w.near, last.near) or abs(above) > 0.8 * size or back and (
                        _letter(last.said[-1]) and _letter(w.said[0]) or len(last.said) > 1 and last.till + gap < last.x):
                    text.append(" ")
                if re.match(r"[.·]\d", w.said) and w.first != last.last:
                    text.append("\x12")  # (the dot of ".05" isn't one of those that lead to it; `clean` takes this away)
        text.append(w.said)
        line.append(w)
    return "".join(text)


def _letter(c: str) -> bool:
    """Whether this is a letter or a figure, and no accent that may stand over one."""
    return c.isalnum() and unicodedata.category(c) != "Lm"


# ---------------------------------------------------------------------------
# A table
# ---------------------------------------------------------------------------

def _table(words: list[_Word], text: str) -> str | None:
    """A page with its columns kept in line, if it holds a table of figures; None if it doesn't.

    Ordinary extraction gives a table's words in reading order with one space between them, so a number
    can't be told from the column beside it once a cell is empty. Laid out, each stays under its heading.
    """
    try:
        parts = [part for sheet in _sheets(words) for part in _columns(sheet)]
        if not any(map(_of_figures, parts)):
            return None
        table = re.sub(r"\n{3,}", "\n\n", plain("\n\n".join(map(_in_columns, parts)))).strip("\n")
    except Exception:  # noqa: BLE001 - the page's ordinary text is still there
        return None
    if len(table) > 10 * len(text) + 2000:  # a layout gone wrong
        return None
    letters = [Counter(re.sub(r"\s|(?<!\d)\.|\.(?!\d)", "", said)) for said in (table, text)]  # (dots may be fewer in one)
    return table if letters[0] == letters[1] else None


def _sheets(words: list[_Word]) -> list[list[_Word]]:
    """The words of the page itself, or those of the slides on it one after another; and last, what stands sideways."""
    sheets: dict[tuple[int, int], list[_Word]] = {}
    many: Counter = Counter()
    for w in words:
        sheets.setdefault((w.turned, w.on), []).append(w)
        many[w.turned] += len(w.said)
    if max(sum(len(w.said) for w in sheet) for sheet in sheets.values()) > 0.8 * sum(many.values()):  # nearly all is on one
        together: dict[tuple[int, int], list[_Word]] = {}
        for (turned, _), sheet in sheets.items():
            together.setdefault((turned, 0), []).extend(sheet)
        sheets = together
    upright = max(many, key=many.get)
    return [sheet for (turned, _), sheet in sorted(sheets.items(), key=lambda one: one[0][0] != upright)]


def _columns(words: list[_Word]) -> list[list[list[_Word]]]:
    """The lines of a sheet; or, where its text is set in columns, those of each column by itself, as the file has them."""
    whole = _rows(words)
    ends = Counter(round(line[-1].end) for line in whole if len(line) > 1 and _numeric(line[-1].said))
    if not _side_by_side(whole) or max((_near(ends, at) for at in ends), default=0) > 0.6 * len(list(filter(None, whole))):
        return [whole]  # (the second: a table that the file has column by column)
    runs = [[words[0]]]
    for a, b in zip(words, words[1:]):
        if b.y > a.y + 1.5 * max(a.size, b.size):  # from the foot of one column to the head of the next
            runs.append([])
        runs[-1].append(b)
    if len(runs) > 40:  # the words of a drawing
        return [whole]
    out = [(runs[0], _rows(runs[0]))]
    for run in runs[1:]:
        both = _rows(out[-1][0] + run)
        if _side_by_side(both, run[0].first):
            out.append((run, _rows(run)))
        else:
            out[-1] = out[-1][0] + run, both
    return [rows for _, rows in out]


def _wordy(cell: _Word, few: int = 3) -> bool:
    return len(re.findall(r"[^\W\d_]{2,}", cell.said)) >= few


def _side_by_side(lines: list[list[_Word]], since: int | None = None) -> bool:
    """Whether these lines run across text that is set in columns: words stand beside others that the file has somewhere else
    (with `since`: words from that operation on beside those before it)."""
    def far(a: _Word, b: _Word, few: int) -> bool:
        return ((b.first > a.last + 1 or b.last < a.first) and (a.end < b.x or b.end < a.x) and _wordy(a, few) and _wordy(b, few)
                and (since is None or (a.first < since) != (b.first < since)))

    def many(few: int) -> int:
        return (sum(any(far(a, b, few) for a, b in zip(line, line[1:])) for line in lines)
                + sum(far(a[-1], b[0], few) for a, b in zip(lines, lines[1:])))
    lines = [line for line in lines if line]
    # (A table may have a few lines of words in each of its cells. The entries of an index have few words, but are many.)
    return many(3) > max(5, len(lines) / 6) or many(1) > max(10, len(lines) / 4)


def _rows(words: list[_Word]) -> list[list[_Word]]:
    """These words line by line from the top, each line cut into cells where there is a gap in it; [] for an empty line."""
    rows: list[list[_Word]] = []
    for word in sorted(words, key=lambda w: (-w.y, w.x)):
        if rows and rows[-1][0].y - word.y < 0.4 * min(rows[-1][0].size, word.size):
            rows[-1].append(word)
        else:
            rows.append([word])
    for n, row in enumerate(rows):
        rows[n] = whole = []
        for w in sorted(row, key=lambda w: (w.x, w.last)):  # what touches is one: "2.273" and its "%"
            if whole and not w.spaced and abs(w.x - whole[-1].till) < min(w.near, whole[-1].near) and not _led_to(whole[-1], w):
                whole[-1] = whole[-1].and_then(w)
            else:
                whole.append(w)

    def places(word: _Word) -> tuple[float, float, float]:
        return word.x, word.end, (word.x + word.end) / 2

    # The gaps that may be there because something new begins: they are wider than others in their line. (A line that is
    # stretched to the margin has wide ones too.)
    wide, edges, amounts, middles = [], (Counter(), Counter(), Counter()), Counter(), Counter()
    for row in rows:
        gaps = {k: ((b.x - a.till) / (b.em or 1), _amount(a.said) and _amount(b.said) and a.said[-1] not in ",;")
                for k, (a, b) in enumerate(zip(row, row[1:]), 1)}
        others = [gap for gap, of_amounts in gaps.values() if 0.15 < gap < 1.2 and not of_amounts]
        usual = statistics.median(others) if len(others) > 5 else 0.28
        # (Between two amounts anything that is more than a blank, and than the gaps between the words of this line: "12 000" is
        # one of them, and "August 11, 2025" is no table.)
        words_apart = 1.15 * min(others) if len(others) > 1 else 0
        wide.append({k for k, (gap, of_amounts) in gaps.items() if gap > (
            min(0.5, max(2.5 * row[k].near / (row[k].em or 1), words_apart)) if of_amounts else max(0.5, 1.5 * usual))})
        for k in wide[-1]:
            amounts[round(row[k].end)] += _numeric(row[k].said)
            middles[round(places(row[k])[2])] += _numeric(row[k].said)
            for edge, at in zip(edges, places(row[k])):
                edge[round(at)] += 1

    def in_line(word: _Word) -> bool:
        """Whether it is a figure that ends where a column of them does."""
        return _numeric(word.said) and _near(amounts, word.end) > 2

    columns = [at for figures in (amounts, middles) for at in figures if _near(figures, at) > 2]
    firsts = [min((k for k in ks if in_line(row[k])), default=0) for row, ks in zip(rows, wide)]
    labels = max((row[k - 1].till for row, k in zip(rows, firsts) if k and not _numeric(row[k - 1].said)), default=-math.inf)

    def headings(row: list[_Word]) -> set[int]:
        """Where the headings of a table begin that are near to each other: under each of them is a column. (Words that are
        stretched to the margin have gaps like that too, but only here and there a column under them.)"""
        begin = [k for k, (a, b) in enumerate(zip(row, row[1:]), 1) if b.x - a.till > 0.8 * b.em]
        found, start = set(), row[0].x
        for k in begin:
            if any(start < at < row[k].x for at in (labels, *columns)):
                found.add(k)
                start = row[k].x
        return found if len(found) > 0.6 * len(begin) and max(columns, default=0) > start else set()

    lines: list[list[_Word]] = []
    for n, row in enumerate(rows):
        if n and rows[n - 1][0].y - row[0].y > 2 * max(rows[n - 1][0].size, row[0].size):
            lines.append([])
        line, of_table, heads = [row[0]], bool(firsts[n]), headings(row)
        for k, (a, word, then) in enumerate(zip(row, row[1:], [*row[2:], None]), 1):
            gap = word.x - a.till
            # ("12 000" and "- 500" are one figure. But one that has a note behind it is at its end.)
            blank = 2.5 * word.near if _numeric(a.said) and a.said[-1] != "\x0f" or a.said in tuple("+−–-") else 0.15 * word.em
            # The dots that lead to a figure are part of what stands before them. (Not the one of ".05", drawn by itself.)
            more = (re.fullmatch(r"[.·]|[.·]{4,}", word.said) and gap < 3 * word.em
                    and not (then and then.said[0].isdigit() and then.x - word.till < 0.15 * word.em))
            if not more and (gap > 1.2 * word.em or re.search(r"(?:[.·] ?){5}$", line[-1].said[-10:])
                             or gap < -0.3 * word.em and _numeric(word.said)  # (under words that lie across it)
                             or of_table and gap > blank and in_line(word)  # (behind a long label, or another figure)
                             or k in heads
                             or k in wide[n] and (_numeric(a.said) and _amount(word.said)
                                                  or any(_near(edge, at) > 2 for edge, at in zip(edges, places(word))))):
                line.append(word)
            else:
                line[-1] = line[-1].and_then(word, " " * (word.spaced or gap > min(a.near, word.near)))
        lines.append([cell._replace(said=_DOTS_RE.sub(r"\1" * 5, cell.said)) for cell in line])
    return lines


def _numeric(cell: str) -> bool:
    return any(c.isdigit() for c in cell) and not any(c.isalpha() for c in cell)


def _amount(cell: str) -> bool:
    return _numeric(cell) or cell in tuple("$€£¥")  # (the sign often stands apart from its figure)


def _near(places: Counter, at: float) -> int:
    return sum(places[round(at) + n] for n in (-1, 0, 1))


def _of_figures(lines: list[list[_Word]]) -> bool:
    """Whether there is a table of figures among these lines."""
    rows = columns = 0
    numbers, lines = [], [line for line in lines if line]
    for n, line in enumerate(lines):
        # The halves of a fraction: next to nothing in them, and nearer to each other than two lines of a table.
        half = max(len(_MARK_RE.sub("", c.said)) for c in line) <= 5 and any(
            abs(line[0].y - other[0].y) < 0.9 * max(line[0].size, other[0].size) and line[-1].till >= other[0].x
            and other[-1].till >= line[0].x for other in lines[max(n - 1, 0):n] + lines[n + 1:n + 2])
        if re.fullmatch(r"\W|(?:[A-Z]{1,3} )?\(?\w{1,3} ?[.)]", line[0].said):
            line = line[1:]  # the sign or the number of an entry in a list
        # A row of a table: several cells with a figure among them, or a label and its figure.
        # (A figure and then a sentence are an entry in a list.)
        figures = sum(_numeric(c.said) for c in line)
        if len(line) >= 2 and _numeric(line[-1].said) or len(line) >= 3 and figures > sum(map(_wordy, line)):
            rows += not half
            if figures == 1 and (number := re.fullmatch(r"\((\d+(?:\.\d+)*)\)", line[-1].said)):
                numbers.append([int(part) for part in number[1].split(".")])
        elif sum(map(_wordy, line)) > 1:
            columns += 1
    rows -= sum(b == [*a[:-1], a[-1] + 1] for a, b in zip(numbers, numbers[1:]))  # formulas: (7.1) and then (7.2)
    # Text set in columns that the file has line by line, right across the page, can't be taken apart. Where there is
    # more of that than of the table, the page stays as it is.
    return rows >= TABLE_MIN_ROWS and columns <= rows


def _in_columns(lines: list[list[_Word]]) -> str:
    """These lines as text: spaces stand in for the gaps, and what is in line in print is in line."""
    cells = [c for line in lines for c in line]
    figures = [c for c in cells if _numeric(c.said)]
    usual = sum(c.end - c.x for c in cells) / sum(len(c.said) for c in cells)
    starts = sorted(line[0].x for line in lines if line)
    left = next(x for x in (starts[len(starts) // 20], starts[0]) if x == starts[0] or x > starts[0] + 30 * usual)
    begins, ends = Counter(round(c.x) for c in figures), Counter(round(c.end) for c in figures)

    def held(c: _Word) -> tuple[float, int]:
        """The place that a cell is in line with others at, and how many of its letters are to the left of that."""
        places = [(_near(begins, c.x), c.x, 0)]
        if _numeric(c.said):
            long = len(in_a_line(_HANGS_RE.sub("", c.said)))
            places.insert(0, (_near(ends, c.end), c.end, long))
            if c.said[-1] in "%)" and c.letters:  # which may hang out of the column
                places.append((_near(ends, c.letters[-1][1]), c.letters[-1][1], long - 1))
        _, at, before = max(places, key=lambda place: place[0])
        return at - left, before

    narrowest = 0.8 * usual  # so that there are three spaces or more between two cells of a table
    for line in lines:
        if any(_numeric(c.said) for c in line):
            for a, b in zip(line, line[1:]):
                (at, before), (then, ahead) = held(a), held(b)
                narrowest = min(narrowest, (then - at) / max(1, ahead - before + len(in_a_line(a.said)) + 3))
    unit = max(narrowest, 0.4 * usual, max(c.end - left for c in cells) / 500)  # (so that something far off stretches no line)
    placed, used = [], set()
    for line in lines:
        words, free = [], 0
        for c in line:
            at, before = held(c)
            said, begin = in_a_line(c.said), max(round(at / unit) - before, free)
            free = begin + len(said) + 3
            words.append((begin, said))
            if len(line) > 1 or _numeric(said):
                used.update(range(begin, free - 3))
        placed.append(words)
    # Between the columns, what is empty all the way down is no wider than it has to be.
    kept, empty = [0], 0
    for at in range(max((words[-1][0] for words in placed if words), default=0)):
        empty = 0 if at in used else empty + 1
        kept.append(kept[-1] + (empty <= 3))
    out = []
    for words in placed:
        text = ""
        for begin, said in words:
            text = text.ljust(kept[begin]) + said
        out.append(text)
    return "\n".join(out)
