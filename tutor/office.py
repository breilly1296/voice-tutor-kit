"""Word and PowerPoint files, read with nothing but the standard library: both are zipped folders of XML."""

from __future__ import annotations

import posixpath
import re
import string
import zipfile
import zlib
from pathlib import Path
from typing import Iterable, Iterator
from xml.etree import ElementTree as ET

from .text import DAMAGED, HEAD, PAGE_CHARS, Unreadable, cut, plain

MAX_ENTRY, MAX_TOTAL = 40_000_000, 200_000_000  # bytes a zipped file may unpack to: one part of it, all that is read


class Zipped:
    """A zipped file, read a part at a time and never further than an honest one would go: a few kilobytes can unpack
    to more than the computer's memory."""

    def __init__(self, path: Path):
        try:
            self.zip = zipfile.ZipFile(path)
        except (zipfile.BadZipFile, NotImplementedError, ValueError) as e:
            raise Unreadable("damaged", DAMAGED) from e
        self.names = set(self.zip.namelist())
        self.taken = 0

    def __enter__(self) -> Zipped:
        return self

    def __exit__(self, *_) -> None:
        self.zip.close()

    def read(self, name: str) -> bytes:
        try:
            part = self.zip.getinfo(name)
        except KeyError:
            raise Unreadable("damaged", DAMAGED) from None
        if part.flag_bits & 1:
            raise Unreadable("locked_file", "This file needs a password. Open it and save a copy without one.")
        self.taken += part.file_size
        if part.file_size > 1_000_000 and part.file_size > 200 * part.compress_size:
            raise Unreadable("too_big", "This file unpacks to far more than a file of its size should, so the app "
                                        "doesn't open it. Save it again, or as a PDF.")
        if part.file_size > MAX_ENTRY or self.taken > MAX_TOTAL:
            raise Unreadable("too_long", "There is more in this file than the app can read. Split it into parts and add those.")
        try:
            with self.zip.open(part) as f:
                return f.read(part.file_size + 1)  # no more than that: what it says of its size needn't be true
        except (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, OSError) as e:
            raise Unreadable("damaged", DAMAGED) from e

    def source(self, name: str) -> bytes:
        """A part that is XML, as it is written. One that defines entities is refused: a few of those, each made of the
        one before, unpack to gigabytes."""
        data = self.read(name)
        if any("<!ENTITY".encode(coding) in data for coding in ("utf-8", "utf-16-le", "utf-16-be")):
            raise Unreadable("damaged", "This file holds definitions (XML entities) that no document needs, so the app "
                                        "doesn't open it.")
        return data

    def xml(self, name: str) -> ET.Element:
        """A part as XML, its names cut down to what follows the namespace (Office writes two sets of those). Only a link
        to another part keeps a mark, "r:id": the element it is on can have an `id` of its own."""
        data = self.source(name)
        try:
            root = ET.fromstring(data)
        except (ET.ParseError, ValueError, LookupError) as e:
            raise Unreadable("damaged", DAMAGED) from e
        for e in root.iter():
            e.tag = e.tag.rpartition("}")[2]
            for key in [k for k in e.attrib if k.startswith("{")]:
                space, _, short = key.rpartition("}")
                e.attrib["r:" + short if space.endswith("/relationships") else short] = e.attrib.pop(key)
        return root

    def links(self, name: str) -> dict[str, tuple[str, str]]:
        """The parts another part refers to: the id it uses -> (what the part is, its name)."""
        folder, _, last = name.rpartition("/")
        listed = posixpath.join(folder, "_rels", f"{last}.rels")
        if listed not in self.names:
            return {}
        return {e.get("Id", ""): (e.get("Type", "").rpartition("/")[2],
                                  posixpath.normpath(posixpath.join("/", folder, e.get("Target", ""))).lstrip("/"))
                for e in self.xml(listed) if e.get("TargetMode") != "External"}

    def main_part(self) -> str:
        """The part that holds the document itself (word/document.xml, usually)."""
        for kind, name in self.links("").values():
            if kind == "officeDocument" and name in self.names:
                return name
        return next((n for n in ("word/document.xml", "ppt/presentation.xml", "xl/workbook.xml") if n in self.names), "")


def table_blocks(rows: list[list[str]], size: int = PAGE_CHARS, most: int = 10**9) -> list[str]:
    """A table's rows as Markdown, in blocks that each fit a page and each start with the heading row."""
    rows = [[" ".join(cell.split()).replace("|", "\\|") for cell in row] for row in rows]
    rows = [row for row in rows if any(row)]
    if not rows:
        return []
    width = max(len(row) - next((i for i, cell in enumerate(reversed(row)) if cell), len(row)) for row in rows)
    lines = ["| " + " | ".join((row + [""] * width)[:width]) + " |" for row in rows]
    top = f"{lines[0]}\n|{'---|' * width}"
    if len(lines) == 1:
        return [top]
    blocks, block = [], []
    for line in lines[1:]:
        if block and (len(block) >= most or len(top) + sum(map(len, block)) + len(block) + len(line) > size):
            blocks.append("\n".join([top, *block]))
            block = []
        block.append(line)
    return [*blocks, "\n".join([top, *block])]


# What stands around letters set above the line, or below it, until the line is whole: one power may come in several pieces.
SET_OFF = {"superscript": ("\x0e", "\x0f"), "subscript": ("\x10", "\x11")}
_SET_OFF_RE = re.compile("([\x0e\x10])([^\x0e-\x11]*)[\x0f\x11]")
_FRACTION_RE = re.compile("(\\d?)\x0e(\\d{1,3})\x0f[/⁄]\x10(\\d{1,3})\x11")  # five and a half
_FOR_LOOKS_RE = re.compile(r"st|nd|rd|th|er|re|ème|TM|SM|\[.*|[^\w*+−–-]*")
_SHORTENED_RE = re.compile(r"(?:M(?:rs?|me|lle)|Dr|[Nn]os?)\.?")  # the letters of "Mr." and "No. 5", as old books set them


def in_a_line(text: str) -> str:
    """A text with the letters above and below the line (see SET_OFF) as people type them: "10^8", "CO_2", "(1 + i)^(n-1)".
    What is only raised for its looks stays as it is: the end of "1st", a trade mark, a whole remark."""
    def typed(m: re.Match) -> str:
        said, before = m[2].strip(), text[m.start() - 1:m.start()]
        if (len(said) > 12 and not re.fullmatch(r"[\d, –-]+", said)  # (the numbers of many notes are one, though)
                or _FOR_LOOKS_RE.fullmatch(said) or _SHORTENED_RE.fullmatch(before + said)
                or (said in ("e", "o", "a") and re.match(r"[\dIVXLC]", before))
                or (before in tuple("/⁄") and said.isdigit())):  # (the lower half of a fraction)
            return m[2]
        sign = "^" if m[1] == SET_OFF["superscript"][0] else "_"
        return m[2].replace(said, sign + (said if re.fullmatch(r"[-+−–]?[\w.,*]*[-+−–]?|\([^()]*\)", said) else f"({said})"))

    for begins, ends in SET_OFF.values():
        text = text.replace(ends + begins, "")
    text = _FRACTION_RE.sub(lambda m: f"{m[1]}{' ' * bool(m[1])}{m[2]}/{m[3]}", text)
    for _ in range(3):  # a power of a power
        text = _SET_OFF_RE.sub(typed, text)
    return re.sub("[\x0e-\x11]", "", text)


def _within(e: ET.Element, tag: str) -> Iterator[ET.Element]:
    """The nearest elements of a kind below another, without those inside them (a table's own rows, not the rows of a
    table in one of its cells)."""
    for child in e:
        if child.tag == tag:
            yield child
        else:
            yield from _within(child, tag)


# What a part of a formula looks like that needs no brackets on one line, with a \0 in place of its own (_looks): above the
# line of a fraction, below it ("12", "FV", "(1 + i)^n", but not "2a"), what has a power, the power, an index, a fraction.
_ABOVE = r"[$€£]?[\w^.,%!′\0\u0300-\u036f]*"
_BELOW = (r"(?:[$€£]?[\d.,]+%?|(?:[^\W\d_]|[dΔ∂][^\W\d_]|[A-Z]{2,}|[^\W\d_]{4,})[′\u0300-\u036f]*|(?:sqrt)?\0)"
          r"(?:_(?:\d+|[^\W\d_]+|\0))?(?:\^(?:\d+|[^\W\d_]|\0))?")
_RAISED, _POWER, _INDEX, _FRACTION = r"[^\s/+−=-]*", r"[\d.,]+|\w|[^\w\s]", r"\w+|\0", r"[^\s/]+/[^\s/]+"
# What stands right over a letter, or behind it without a "^".
_MARKS = {"¯": "\u0304", "‾": "\u0304", "\u0305": "\u0304", "^": "\u0302", "ˆ": "\u0302", "~": "\u0303", "˜": "\u0303",
          "→": "\u20d7", "˙": "\u0307", "¨": "\u0308", "'": "′", "∘": "°"}


def _looks(text: str, like: str) -> bool:
    """Whether a part of a formula looks like that, whatever is between its brackets."""
    while (less := re.sub(r"[(\[{][^()\[\]{}]*[)\]}]", "\0", text)) != text:
        text = less
    return bool(re.fullmatch(like, text))


def _held(text: str, bare: str) -> str:
    """A part of a formula, in brackets unless it looks like `bare`."""
    return text.strip() if _looks(text.strip(), bare) else f"({text.strip()})"


def over(above: str, below: str) -> str:
    """A fraction on one line: "(a + b)/c", "C/(1 + i)^n", "1/(2a)"."""
    return f"{_held(above, _ABOVE)}/{_held(below, _BELOW)}"


def scripted(what: str, low: str, high: str) -> str:
    """Something with what stands below it and above it: "C_t", "(1 + i)^n", "e^(rt)"."""
    low, high = low.strip(), _MARKS.get(high.strip(), high.strip())
    return (_held(what, _RAISED) + (f"_{_held(low, _INDEX)}" if low else "")
            + (high if re.fullmatch("[*°′″\u0300-\u036f\u20d7]?", high) else f"^{_held(high, _POWER)}"))


def root(what: str, which: str) -> str:
    return f"root{_held(which, _POWER)}({what})" if which.strip() else f"sqrt({what})"


def in_a_row(pieces: Iterable[tuple[str, bool]]) -> str:
    """The pieces of a formula one behind the other, each with whether it is more than letters and signs (a fraction, a
    power, a function). What would be read as something else there is kept apart: "(r/12)x^2", "5 1/2", "x_n y_n"."""
    out, pieces = "", [piece for piece in pieces if piece[0]]
    for (piece, built), (after, _) in zip(pieces, [*pieces[1:], ("", False)]):
        if built and _looks(piece, _FRACTION):
            if re.fullmatch(r"\d+/\d+", piece) and re.search(r"\d$", out):  # five and a half
                piece = f" {piece}"
            elif re.search(r"[\w)\]]$", out) or re.match(r"[\w(\[√∑∏∫]", after):
                piece = f"({piece})"
        elif (re.search(r"\^\w+$|_\w*[^\W\d]$", out) and re.match(r"\w", piece)
              or built and re.search(r"[\w)\]]$", out) and re.match(r"[a-z]{2}", piece)):  # (a power's end, or "2 sin x")
            piece = f" {piece}"
        out += piece
    return out


def math_text(e: ET.Element) -> str:
    """A formula written in Word or PowerPoint, on one line: a fraction as (a + b)/c, a power as x^2."""
    def row(e: ET.Element) -> str:
        return in_a_row((math_text(child), child.tag != "r") for child in e)

    def part(name: str) -> str:
        return "".join(map(row, e.findall(name)))

    def sign(name: str, otherwise: str) -> str:
        return next((c.get("val", "") for c in e.iterfind(f"{e.tag}Pr/{name}")), otherwise)

    if e.tag == "t":
        return e.text or ""
    if e.tag == "f":
        return over(part("num"), part("den")) if sign("type", "") != "noBar" else f"{part('num')} choose {part('den')}"
    if e.tag in ("sSup", "sSub", "sSubSup", "sPre", "limLow", "limUpp"):
        low, high = part("sub") or part("lim") * (e.tag == "limLow"), part("sup") or part("lim") * (e.tag == "limUpp")
        return scripted("", low, high) + part("e") if e.tag == "sPre" else scripted(part("e"), low, high)
    if e.tag == "nary":
        return f"{scripted(sign('chr', '∫'), part('sub'), part('sup'))} {part('e')}"
    if e.tag == "func":
        return f"{part('fName')} {part('e')}"
    if e.tag in ("acc", "bar"):  # (the bar of a mean, and one drawn over it or under it)
        over_it = sign("chr", "^") if e.tag == "acc" else "¯" if sign("pos", "") == "top" else ""
        return part("e") + _MARKS.get(over_it, over_it)
    if e.tag == "rad":
        return root(part("e"), part("deg"))
    if e.tag == "d":
        return sign("begChr", "(") + sign("sepChr", "|").join(map(row, e.findall("e"))) + sign("endChr", ")")
    if e.tag == "eqArr":  # lines below each other, set at their "&"
        return "; ".join(map(row, e.findall("e"))).replace("&", "")
    if e.tag == "m":
        rows = (", ".join(map(row, line.findall("e"))) for line in e.findall("mr"))
        return f"[{'; '.join(rows)}]"
    return "" if e.tag.endswith("Pr") else row(e)


def described(e: ET.Element) -> str:
    """What a picture's own description says of it, unless a program made that up from the file's name."""
    text = re.sub(r"\s*(Description automatically generated|AI-generated content may be incorrect\.?).*", "",
                  plain(e.get("descr", "")), flags=re.DOTALL).strip()
    return f"[Picture: {' '.join(text.split())}]" if len(text.split()) > 2 else ""


# ---------------------------------------------------------------------------
# Word
# ---------------------------------------------------------------------------


def _value(e: ET.Element | None, path: str) -> str | None:
    """The `val` of something below an element: how Word's files write most settings."""
    found = e.find(path) if e is not None else None
    return found.get("val") if found is not None else None


_ROMAN = ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"), (10, "x"),
          (9, "ix"), (5, "v"), (4, "iv"), (1, "i"))


def counted(n: int, form: str) -> str:
    """The n-th mark of a numbered list, in the list's own form."""
    if not 0 < n < 4000 or form not in ("lowerLetter", "upperLetter", "lowerRoman", "upperRoman"):
        return str(n)
    if form.endswith("Letter"):
        mark = chr(97 + (n - 1) % 26) * ((n - 1) // 26 + 1)
    else:
        mark = ""
        for value, sign in _ROMAN:
            mark, n = mark + sign * (n // value), n % value
    return mark.upper() if form.startswith("upper") else mark


# Signs that only the font they are set in knows, by their numbers in it: arrows (Word and PowerPoint make one of "-->"
# themselves), the ticks and crosses of a list, and the letters of older formulas.
_AS_THEY_ARE = string.digits + "!#%&()+,./:;<=>?[]{|}"
_SIGNS = {
    "Wingdings": {"4A": "☺", "4C": "☹", "6F": "☐", "A8": "☐", "DF": "←", "E0": "→", "E1": "↑", "E2": "↓", "E7": "⇐", "E8": "⇒",
                  "F3": "⇔", "FB": "✗", "FC": "✓", "FD": "☒", "FE": "☑"},
    "Symbol": {f"{ord(key):02X}": sign for key, sign in zip(
        string.ascii_letters + _AS_THEY_ARE, "αβχδεφγηιϕκλμνοπθρστυϖωξψζΑΒΧΔΕΦΓΗΙϑΚΛΜΝΟΠΘΡΣΤΥςΩΞΨΖ" + _AS_THEY_ARE)}
    | {"2D": "−", "A3": "≤", "A5": "∞", "AB": "↔", "AC": "←", "AE": "→", "B0": "°", "B1": "±", "B3": "≥", "B4": "×", "B6": "∂",
       "B7": "•", "B8": "÷", "B9": "≠", "BB": "≈", "D6": "√", "DB": "⇔", "DE": "⇒", "E5": "∑", "F2": "∫"},
}


def _drawn(z: Zipped, links: dict, e: ET.Element) -> str:
    """The chart or the diagram that an element of a file stands for: its figures, or its words."""
    kind, name = links.get(e.get("r:id") if e.tag == "chart" else e.get("r:dm"), ("", ""))
    if name in z.names and kind == "chart":
        return _chart(z.xml(name))
    if name in z.names and kind == "diagramData":
        return "\n".join(f"- {text}" for pt in z.xml(name).iter("pt") if (text := " ".join(_lines(pt).split())))
    return ""


class _Word:
    """A Word document's text, with what Word works out for itself put back in: the numbers of numbered lists and
    headings, and the pages as it last laid them out."""

    # Deleted text, codes behind a field, older doubles of a drawing, settings.
    LEFT_OUT = {"del", "moveFrom", "instrText", "Fallback", "pPr", "rPr", "tblPr", "sectPr", "sdtPr"}

    def __init__(self, z: Zipped, main: str):
        self.z, self.links = z, z.links(main)
        self.folder, self.parts = posixpath.dirname(main), dict(self.links.values())
        self.out: list[str] = []
        self.notes: list[str] = []   # what comes behind the paragraph being read: its footnotes, a chart or diagram
        self.noted = {"footnote": 0, "endnote": 0}  # and how many there were so far
        self.in_note = False
        self.boxes: list[ET.Element] = []  # text boxes anchored in it
        self.counts: dict[str, dict[int, int]] = {}
        self.restarted: set[str] = set()
        self.styles = {s.get("styleId"): s for s in self._part("styles").iter("style")}
        numbering = self._part("numbering")
        kinds = {a.get("abstractNumId"): {lvl.get("ilvl"): lvl for lvl in a.iter("lvl")}
                 for a in numbering.iter("abstractNum")}
        self.lists = {n.get("numId"): (n, _value(n, "abstractNumId"), kinds.get(_value(n, "abstractNumId"), {}))
                      for n in numbering.iter("num")}
        self.footnotes = {(kind[:-1], n.get("id")): n for kind in ("footnotes", "endnotes")
                          for n in self._part(kind) if n.get("type") is None}
        body = z.xml(main).find("body")
        if body is None:
            raise Unreadable("damaged", DAMAGED)
        self.laid_out = next(body.iter("lastRenderedPageBreak"), None) is not None
        self.blocks(body)

    def _part(self, kind: str) -> ET.Element:
        name = self.parts.get(kind) or posixpath.join(self.folder, f"{kind}.xml")
        return self.z.xml(name) if name in self.z.names else ET.Element("none")

    def _from_style(self, style: str | None, path: str) -> tuple[str | None, str | None]:
        """(a paragraph setting that comes from its style or a style that one is based on, the style that has it)."""
        for _ in range(12):  # styles build on one another; a damaged file can make that a circle
            s = self.styles.get(style)
            if s is None:
                break
            if (value := _value(s, f"pPr/{path}")) is not None:
                return value, style
            style = _value(s, "basedOn")
        return None, None

    def _level(self, p: ET.Element, style: str | None) -> int:
        """How deep a heading a paragraph is: 1 to 6, 0 for ordinary text. Word translates a style's id into the
        language it is used in ("berschrift1"), but not its name."""
        name = (_value(self.styles.get(style), "name") or style or "").lower()
        if m := re.fullmatch(r"heading ?([1-9])", name):
            return min(int(m[1]), 6)
        if name == "title":
            return 1
        level = _value(p, "pPr/outlineLvl") or self._from_style(style, "outlineLvl")[0]
        return min(int(level) + 1, 6) if (level or "").isdigit() and int(level) < 9 else 0

    def _number(self, p: ET.Element, style: str | None) -> str:
        """The mark Word would print before a paragraph of a list ("3.", "b)", "2.1")."""
        num, holder = _value(p, "pPr/numPr/numId"), None
        if num is None:
            num, holder = self._from_style(style, "numPr/numId")
        entry, kind, levels = self.lists.get(num, (None, None, {}))
        at = _value(p, "pPr/numPr/ilvl") or (holder and self._from_style(style, "numPr/ilvl")[0])
        if at is None:
            at = next((k for k, lvl in levels.items() if holder and _value(lvl, "pStyle") == holder), "0")
        level = levels.get(at)
        if level is None or not at.isdigit():
            return ""
        depth, counts = int(at), self.counts.setdefault(kind, {})
        if num not in self.restarted:
            self.restarted.add(num)
            for again in entry.iter("lvlOverride"):
                if (first := _value(again, "startOverride") or "").isdigit() and (again.get("ilvl") or "").isdigit():
                    counts[int(again.get("ilvl"))] = int(first) - 1
        for deeper in [d for d in counts if d > depth]:
            del counts[deeper]

        def start(d: int) -> int:
            first = _value(levels.get(str(d)), "start") or "1"
            return int(first) if first.isdigit() else 1
        counts[depth] = counts.get(depth, start(depth) - 1) + 1
        form = _value(level, "numFmt") or "decimal"
        if form in ("bullet", "none"):
            return "- " if form == "bullet" else ""
        mark = re.sub(r"%(\d)", lambda m: counted(counts.setdefault(int(m[1]) - 1, start(int(m[1]) - 1)),
                                                   _value(levels.get(str(int(m[1]) - 1)), "numFmt") or "decimal"),
                      _value(level, "lvlText") or "")
        return f"{mark} " if mark.strip() else ""

    def line(self, e: ET.Element) -> str:
        """The words of a paragraph, or of a part of one. A page break comes out as a form feed."""
        out = []
        for x in e:
            if x.tag == "t":
                out.append(plain(x.text or ""))
            elif x.tag in self.LEFT_OUT or ((hidden := x.find("rPr/vanish")) is not None
                                            and hidden.get("val") not in ("0", "false")):  # (Word doesn't show it either)
                continue
            elif x.tag == "tab":
                out.append("\t")
            elif x.tag in ("br", "cr"):
                out.append("\f" if x.get("type") == "page" else "\n")
            elif x.tag == "lastRenderedPageBreak":
                out.append("\f")
            elif x.tag == "noBreakHyphen":
                out.append("-")
            elif x.tag == "sym":  # (nothing for the others: they are small drawings, of a telephone or a hand)
                out.append(_SIGNS.get(x.get("font"), {}).get(x.get("char", "")[-2:].upper(), ""))
            elif x.tag == "oMath":
                out.append(math_text(x))
            elif x.tag == "r" and x.find("t") is not None and (off := SET_OFF.get(_value(x, "rPr/vertAlign"))):
                out.append(off[0] + self.line(x) + off[1])
            elif x.tag == "docPr":
                out.append(described(x))
            elif x.tag in ("chart", "relIds") and (drawn := _drawn(self.z, self.links, x)):
                self.notes.append(drawn)
            elif x.tag == "txbxContent":
                self.boxes.append(x)
            elif x.tag in ("footnoteReference", "endnoteReference"):
                kind = x.tag.removesuffix("Reference")
                note = self.footnotes.get((kind, x.get("id")))
                if note is not None and not self.in_note:  # (a note with notes of its own could go round and round)
                    self.in_note = True
                    self.noted[kind] += 1
                    mark = f"[{kind.removeprefix('foot')} {self.noted[kind]}]"
                    out.append(f" {mark}")
                    self.notes.append(f"{mark} " + " ".join(" ".join(self.line(p) for p in note.iter("p")).split()))
                    self.in_note = False
            else:
                out.append(self.line(x))
        return "".join(out)

    def paragraph(self, p: ET.Element) -> None:
        style = _value(p, "pPr/pStyle")
        if p.find("pPr/pageBreakBefore") is not None and _value(p, "pPr/pageBreakBefore") not in ("0", "false"):
            self.out.append("\f")
        text = self.line(p)
        # The breaks are put outside the paragraph's own text, so that a heading stays a line of its own.
        broken, text = text[:len(text) - len(text.lstrip("\f"))], text.lstrip("\f")
        self.out.append(broken)
        number = self._number(p, style)  # (an empty line of a list has one too, and the next line the one after it)
        if text.strip():
            level = self._level(p, style)
            text = number + (" ".join(text.split()) if level and "\f" not in text else text.strip(" "))
            self.out.append(f"{HEAD * level} {text}\n\n" if level else f"{text}\n\n")
        self.out += [f"{note}\n\n" for note in self.notes]
        self.notes.clear()
        boxes, self.boxes = self.boxes, []
        for box in boxes:
            self.blocks(box)

    def _in_cell(self, p: ET.Element) -> str:
        """A paragraph in a cell, with its number: that is all there is in the first column of many a table."""
        number, text = self._number(p, _value(p, "pPr/pStyle")), self.line(p).strip()
        return (number + text).strip() if text or number != "- " else ""

    def table(self, tbl: ET.Element) -> None:
        cells = [[(tc, min(int(_value(tc, "tcPr/gridSpan") or 1), 60)) for tc in _within(tr, "tc")]
                 for tr in _within(tbl, "tr")]
        if (max((sum(wide for _, wide in row) for row in cells), default=0) == 1  # a box drawn around ordinary text
                or any(tc.find(".//tbl") is not None for row in cells for tc, _ in row)):  # or tables put side by side
            for tc in _within(tbl, "tc"):
                self.blocks(tc)
            return
        rows = []
        for line in cells:
            row = []
            for tc, wide in line:
                row += [" / ".join(filter(None, map(self._in_cell, tc.iter("p"))))] + [""] * (wide - 1)
            rows.append(row)
        turned = any("\f" in cell for row in rows for cell in row)
        self.out += [f"{block}\n\n" for block in table_blocks(rows)] + (["\f"] if turned else [])
        self.out += [f"{note}\n\n" for note in self.notes]
        self.notes.clear()
        self.boxes.clear()

    def blocks(self, parent: ET.Element) -> None:
        for e in parent:
            if e.tag == "p":
                self.paragraph(e)
            elif e.tag == "tbl":
                self.table(e)
            elif e.tag not in self.LEFT_OUT:
                self.blocks(e)


def docx(z: Zipped, main: str) -> list[str]:
    """The pages of a Word document, their headings marked: as Word last laid them out, or, for a file that another
    program wrote, cut to size."""
    word = _Word(z, main)
    pages = []
    for sheet in in_a_line("".join(word.out)).split("\f"):
        pages += [sheet.strip()] if word.laid_out and len(sheet) <= 2 * PAGE_CHARS else cut(sheet)
    return [p for p in pages if p]


# ---------------------------------------------------------------------------
# PowerPoint
# ---------------------------------------------------------------------------


def _line(p: ET.Element) -> str:
    """The words of one paragraph on a slide."""
    out = []
    for e in p:
        if e.tag in ("r", "fld"):
            text, how, font = "".join(t.text or "" for t in e.iter("t")), e.find("rPr"), e.find("rPr/sym")
            if font is not None and (known := _SIGNS.get(font.get("typeface"))):  # (an arrow may also be a lone "à")
                text = re.sub("[\uf000-\uf0ff]|^[\xa1-\xff]$", lambda m: known.get(f"{ord(m[0]) & 0xff:02X}", m[0]), text)
            high = (how.get("baseline") if how is not None else "") or "0"  # how far above the line, "-25000" is below it
            off = SET_OFF["subscript" if high[0] == "-" else "superscript"] if high.strip("0%") else ("", "")
            out.append(off[0] + plain(text) + off[1])
        elif e.tag == "br":
            out.append("\n")
        elif e.tag == "m":
            out += map(math_text, e)
    return in_a_line("".join(out)).strip()


def _lines(e: ET.Element) -> str:
    out = []
    for p in e.iter("p"):
        if text := _line(p):
            level = _p.get("lvl", "0") if (_p := p.find("pPr")) is not None else "0"
            out.append(f"- {text}" if level not in ("", "0") else text)
    return "\n".join(out)


def _chart(root: ET.Element) -> str:
    """A chart as the figures it is drawn from."""
    title = " ".join(t.text or "" for t in root.iterfind(".//chart/title//t")).strip()
    rows: list[list[str]] = []
    for series in root.iter("ser"):
        name = " ".join(v.text or "" for v in series.iterfind("tx//v"))
        across = [pt for where in ("cat", "xVal") for pt in series.iterfind(f"{where}//pt")]
        up = [pt for where in ("val", "yVal") for pt in series.iterfind(f"{where}//pt")]
        labels = {pt.get("idx"): pt.findtext("v") or "" for pt in across}
        if not rows:
            rows.append(["", *(labels.get(pt.get("idx"), "") for pt in up)])
        rows.append([name, *(pt.findtext("v") or "" for pt in up)])
    figures = table_blocks([[plain(cell) for cell in row] for row in rows])[:1]
    return "\n".join([f"[Chart{': ' + plain(title) if title else ''}]", *figures])


class _Slide:
    def __init__(self, z: Zipped, name: str):
        self.z, self.links = z, z.links(name)
        self.title, self.body, slide = "", [], z.xml(name)
        self.shapes(slide)
        self.pictured = next(slide.iter("blip"), None) is not None
        for kind, notes in self.links.values():
            if kind == "notesSlide" and notes in z.names:
                said = [_lines(sp) for sp in z.xml(notes).iter("sp") if (ph := sp.find(".//nvPr/ph")) is not None
                        and ph.get("type") == "body"]
                self.body += [f"Speaker notes: {text}" for text in said if text]

    def _framed(self, frame: ET.Element) -> str:
        """What a frame on a slide holds: a table, a chart or a diagram."""
        for tbl in _within(frame, "tbl"):
            return "\n\n".join(table_blocks([[_lines(tc) for tc in _within(tr, "tc")] for tr in _within(tbl, "tr")]))
        return next((drawn for e in frame.iter() if (drawn := _drawn(self.z, self.links, e))), "")

    def shapes(self, parent: ET.Element) -> None:
        for e in parent:
            if e.tag == "sp":
                ph = e.find("nvSpPr/nvPr/ph")
                kind, text = ph.get("type", "") if ph is not None else "", _lines(e)
                if kind in ("title", "ctrTitle") and not self.title:
                    self.title = " ".join(text.split())
                elif text and kind not in ("sldNum", "dt", "ftr", "hdr"):
                    self.body.append(text)
            elif e.tag == "graphicFrame":
                self.body.append(self._framed(e))
            elif e.tag == "pic":
                self.body += [described(c) for c in e.iterfind("nvPicPr/cNvPr")]
            elif e.tag == "AlternateContent":
                self.shapes(next(iter(e), e))
            else:
                self.shapes(e)


def pptx(z: Zipped, main: str) -> tuple[list[str], list[int]]:
    """(one page a slide, the slides that are only a picture). The slides come in the order they are shown, which needn't
    be the order of the files: each with its title, its text, then what the speaker's notes say."""
    links = z.links(main)
    # (Not all the slides that are named in it: a presentation in sections has them again, by their numbers only.)
    names = [links.get(s.get("r:id"), ("", ""))[1] for s in z.xml(main).iterfind("sldIdLst/sldId")]
    if not names:
        raise Unreadable("empty", "There are no slides in this file.")
    pages, pictures = [], []
    for n, name in enumerate(names, start=1):
        slide = _Slide(z, name)
        pages.append("\n\n".join([f"{HEAD} {slide.title}"] * bool(slide.title) + [b for b in slide.body if b]))
        if slide.pictured and not pages[-1]:
            pictures.append(n)
    return pages, pictures
