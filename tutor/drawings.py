"""The drawings on the whiteboard: what the tutor describes in a fenced block (```timeline, ```taccount, ...), as HTML.

The tutor writes these from a short description, in the middle of a conversation, so each is read forgivingly: a field may
have any of its usual names, one item may stand where a list belongs, an amount may be text. What still can't be read is
left out and reported (Sheet.problems goes back to the tutor), and never shown to the learner as raw data.

All text reaches the page through Sheet.words or esc, so nothing the tutor writes becomes markup. The one exception, a
free-hand svg drawing, is shown as an <img>, where a browser runs no scripts and loads nothing.
"""

from __future__ import annotations

import base64
import datetime as dt
import html
import json
import math
import random
import re
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal
from html.entities import html5
from unicodedata import normalize

CALLOUTS = {"rule": "Rule", "key": "Key point", "tip": "Tip", "trap": "Watch out", "note": "Note", "example": "Example"}

# Every kind of block, with the other names it answers to (spaces and hyphens left out).
_NAMES = {
    "taccount": "taccounts ledger ledgers",
    "entry": "entries journal journalentry journalentries",
    "calc": "calculation computation working workings schedule",
    "timeline": "timelines numberline scale dates",
    "flow": "steps process flowchart procedure",
    "tree": "decisiontree decision decisions",
    "chart": "graph plot bar bars barchart column columns columnchart line linechart",
    "formula": "formulas equation equations math fraction ratio latex tex",
    "passage": "quote quotation poem verse excerpt",
    "order": "ordering sequence reorder putinorder",
    "choices": "choice options mcq answerchoices multiplechoice",
    "answered": "answeredchoices",
    "svg": "picture image drawing diagram sketch freehand",
    "rule": "principle", "key": "keypoint keypoints summary takeaway takeaways remember", "tip": "hint",
    "trap": "warning caution danger pitfall watchout examtrap mistake",
    "note": "info definition question problem facts background", "example": "examples",
}
KINDS = {name: kind for kind, names in _NAMES.items() for name in (kind, *names.split())}

# What a field may be called. The first name of each is the one the tool's description teaches.
AT = ("at", "date", "when", "time", "year", "day", "position", "x")
TITLE = ("title", "label", "name", "text", "event", "heading", "step", "what")
DETAIL = ("detail", "details", "note", "notes", "description", "desc", "explanation", "subtitle", "because")
MARK = ("mark", "marked", "highlight", "highlighted", "important", "current")
AMOUNT = ("amount", "value", "figure", "number", "y")
DEBIT = ("debits", "debit", "dr", "left")
CREDIT = ("credits", "credit", "cr", "right")

esc = html.escape


class BoardError(ValueError):
    """Why a drawing can't be drawn, in words for the tutor."""


def attrs(**values) -> str:
    """Attributes for a tag, without the empty ones: attrs(class_="num", title="") is ' class="num"'."""
    given = [(name.strip("_").replace("_", "-"), v) for name, v in values.items() if v not in (None, "")]
    return "".join(f' {name}="{esc(str(v))}"' for name, v in given)


# ---------------------------------------------------------------------------------------------- text and boxes

# A box to fill in travels through the text as a number between two private-use characters. It becomes an input at the very
# end, when it is known where on the board it stands. Another such pair marks a "?" that change() has to find again.
TOKEN = re.compile("\ue000(\\d+)\ue001")
TAG = re.compile("\ue002(\\d+)\ue003")
_ASK = re.compile(r"(?P<skip>\\.|`[^`\n]+`|\]\([^)\n]*\)|<[^<>\n]+>|https?://\S+)"
                  "|(?:\\?{1,3}|(?P<line>(?<!\\w)_{3,}(?!\\w)))(?:\ue002(?P<tag>\\d+)\ue003)?"
                  r"(?P<pick>\[[^\[\]\n]*\|[^\[\]\n]*\])?")
_BEFORE = set("([{=:×÷+−–—-±/*$£€¥<>≤≥≈≠~|→←,·^√")
_AFTER = set(")]}=:×÷+−–—-/*%<>≤≥≈~|→←,.;·^°")
_SIGN_AFTER = re.compile(r"[=×÷+−/*→←<>≤≥≈^·]|[-–—x]\s")
# Words and letters that a sentence is French by: there, and only there, a question has a space before its mark.
_FRENCH = re.compile(r"\b(?:est|qu[ei]|quoi|quel(?:le)?s?|comment|pourquoi|combien|quand|je|tu|ils?|elles?|nous|vous|et|ou"
                     r"|une?|les?|la|des?|du|oui|non(?!-)|alors|encore|vraiment|compris)\b"
                     r"|[àâçéèêëîïôœùû]|\w['’][aehiouy]|-on\b", re.I)
_FRENCH_GOES_ON = re.compile(r"\b(?:est|sont|de|à|et|par)$", re.I)
_FRENCH_ASKS = re.compile(r"(?:^|[.!?;:]\s)\W*(?:qu['’aeio]|où|comment|combien|pourquoi)[^.!?;:]*$", re.I)
_TRIM = " =:×÷+−–—-/*([{)]},;.→←<>≤≥≈$£€¥·^|"
# Two letters or more, or one by itself: something to call a box by. ("and" and "or" only stand between two of them.)
_WORD = re.compile(r"(?<![^\W\d_])(?!(?:and|or)(?![^\W\d_]))[^\W\d_]{2}|^[^\W\d_]$")

_MARKS = [  # on escaped text
    (re.compile(r"`([^`]+)`"), r"<code>\1</code>"),
    (re.compile(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", re.S), r"<b>\1</b>"),
    (re.compile(r"(?<![\w*])\*(?=[^\s*])(.+?)(?<=[^\s*])\*(?![\w*])", re.S), r"<i>\1</i>"),
    (re.compile(r"(?<![\w_])_(?=[^\s_])(.+?)(?<=[^\s_])_(?![\w_])", re.S), r"<i>\1</i>"),
    (re.compile(r"~~(?=\S)(.+?)(?<=\S)~~", re.S), r"<del>\1</del>"),
    (re.compile(r"==(?=\S)(.+?)(?<=\S)==", re.S), r"<mark>\1</mark>"),
    (re.compile(r"&lt;(sub|sup)&gt;(.+?)&lt;/\1&gt;", re.S), r"<\1>\2</\1>"),
    (re.compile(r"&lt;br\s*/?&gt;|\n"), "<br>"),
]
_LONG_WORD = re.compile("<[^>]*>|[^\\s<>&\ue000\ue001]{25,}")  # (or a tag, to step over)
# x^2, (1 + r)^(n - 1), 10^-3, and x^2^ as some write it
POWER = r"(?<=[\w)\]])\^(?:\{([^{}\n]{1,20})\}|\(([^()\n]{1,20})\)|([−+-]?\w{1,8})\^?)"


def _width(text: str) -> float:
    """About how wide a text is on the page, in pixels at 15 px (--t-body): what a layout made here has to go by."""
    return sum(4.4 if c in "fijlrt .,:;'’!|()[]-" else 13 if c in "mwMW%@" else 9.6 if c.isupper() else
               8.1 if c < "\u2e80" else 15 for c in text)


def _boxes(text: str) -> list[float]:
    """How wide the boxes in a text are, in pixels. One to pick from has room for the longest that may be picked."""
    return [min(180, max(map(_width, ["Pick one", *m["pick"][1:-1].split("|")])) * 1.13 + 45) if m["pick"] else 80
            for m in _asked(text)]


def _unseen(text: str) -> str:
    """What a drawing says without words, for a screen reader: "over" in a fraction, which side a balance is on."""
    return f'<span class="sr-only">{esc(text)}</span>' if text else ""


def _in_words(v) -> str:
    """What stands where words belong, as words: also if it is a list of them, or an object that holds them."""
    if isinstance(v, dict):
        v = list(v.values())
    return ", ".join(x for x in map(_in_words, v) if x) if isinstance(v, list) else "" if v is None else str(v)


def _clean(s) -> str:
    """Text as the tutor meant it, without the characters that mark boxes here."""
    return re.sub("[\x00-\x08\x0b-\x1f\ue000\ue001\ue004]", "", html.unescape(_in_words(s)))


_BLANK = re.compile(r"\?\[[^\[\]\n]*\|[^\[\]\n]*\]|(?<!\w)_{3,}(?!\w)")


def plain(s) -> str:
    """A text without its marks, for names and descriptions. A box in it is a ?, however it was written."""
    s = _BLANK.sub("?", TOKEN.sub("?", TAG.sub("", html.unescape(_in_words(s)))))
    s = re.sub(r"\*\*|__|~~|==|`|(?<!\w)[*_](?=\S)|(?<=\S)[*_](?!\w)|</?\w{1,6}>|\\(?=[^\w\s])", "", s)
    return " ".join(s.split())


def _alone(before: str, after: str) -> bool:
    """Whether a "?" stands for something to fill in, and doesn't just end a question.

    It never touches a letter, a digit or a quote mark. At the end of a sentence in French it needs a sign beside it (= ?,
    ?%), or words before it that no question ends with ("le total est de ?", but not "qu'est-ce que c'est ?")."""
    before = re.sub(r"~~[^~]+~~", "", before)  # a wrong answer struck out, with a box to try again
    before, after = (re.sub(r"\*\*|~~|==|(?<!\s)\*|\*(?!\s)", "", TAG.sub("", t)) for t in (before, after))
    if before and not before[-1].isspace() and before[-1] not in _BEFORE:
        return False
    if after and not after[0].isspace() and after[0] not in _AFTER:
        return False
    if after[:1] in ("%", "°"):
        return True
    before, after = before.rstrip(), after.lstrip()
    if not before:
        return not after[:1].isupper()
    if before[-1] in _BEFORE or after[:1].isdecimal() or after[:1].islower() or _SIGN_AFTER.match(after):
        return True
    return not _FRENCH.search(before) or bool(_FRENCH_GOES_ON.search(before) and not _FRENCH_ASKS.search(before))


def _asked(text: str) -> list[re.Match]:
    """The places in a text that are boxes: each ? that stands on its own, each ?[this|that] and each ____."""
    return [m for m in _ASK.finditer(text) if not m["skip"] and
            (m["pick"] or m["line"] or _alone(text[max(0, m.start() - 120):m.start()], text[m.end():m.end() + 40]))]


def _names(between: list[str]) -> list[str]:
    """What to call the boxes of a sentence, from the words between them: each by those before it. If the first has none,
    each goes by those behind it ("? is the cost, and ? is the price"). One with only signs beside it goes by the name of
    the one before, and one with only figures before it by what they are the sum of (Cost = 1 + 2 + 3 + 4 = ?)."""
    def words(t: str) -> str:
        return " ".join(t.strip(_TRIM).split()[-8:])

    before = [re.split(r"[.;!?]\s", t)[-1] for t in between[:-1]]
    before = [words(t) if _WORD.search(words(t)) else words(t.split("=")[0]) for t in before]
    behind = [t.strip(_TRIM)[:60] for t in between[1:]]
    names: list[str] = []
    for name in before if _WORD.search(before[0]) else behind:
        name += ")" * (name.count("(") - name.count(")"))
        names.append(name if _WORD.search(name) else names[-1] if names else "")
    return names


@dataclass
class Box:
    label: str
    options: list[str] | None = None
    wide: bool = False
    tag: int | None = None  # which "?" of the source it is, when that was asked


@dataclass
class Quoted:
    """Lines of a text as they are quoted on a board: in a passage, or after a ">"."""
    lines: list[str]
    source: str = ""  # where they are from, as far as the board says
    passage: bool = True


class Sheet:
    """What one board collects while it is being drawn: the boxes to fill in and what couldn't be drawn."""

    def __init__(self) -> None:
        self.boxes: list[Box] = []
        self.choosing = 0            # how many sets of answer choices are still to be picked from
        self.problems: list[str] = []
        self.failed = False
        self.quoted: list[Quoted] = []  # the texts quoted on it, for checking against the materials
        self.rules: list[tuple[str, str]] = []  # the coloured boxes that tell a rule and ask nothing: (kind, what they hold)
        self.kinds: Counter[str] = Counter()
        self.what = ""  # the drawing at hand, to name in what is reported

    def report(self, problem: str) -> None:
        self.problems.append(f"{self.what}: {problem}" if self.what else problem)

    def box(self, label: str = "", options: list[str] | None = None, wide: bool = False, tag: str | None = None) -> str:
        self.boxes.append(Box(plain(label)[:80], options, wide, int(tag) if tag else None))
        return f"\ue000{len(self.boxes) - 1}\ue001"

    def ask(self, text: str, label: str = "", otherwise: str = "", wide: bool = False) -> str:
        """The text with a box for each "?" that stands on its own, each ?[this|that] and each ____.

        A box is named by `label` where its place says what it is (a table's row and column); or else by the words round it
        (see _names), or by `otherwise`. wide: if there is nothing but the box, there is room for a long one."""
        found = _asked(text)
        if not found:
            return text
        between = [text[a:b] for a, b in zip([0, *(m.end() for m in found)], [*(m.start() for m in found), len(text)])]
        names = [label[:80]] * len(found) if label else [
            name or otherwise[:80] for name in _names([plain(t) for t in between])]
        wide = wide and len(found) == 1 and not plain("".join(between))
        out = between[:1]
        for i, (m, name, after) in enumerate(zip(found, names, between[1:]), 1):
            if name and names.count(name) > 1:
                name = f"{name} ({names[:i].count(name)} of {names.count(name)})"
            options = [plain(o) for o in m["pick"][1:-1].split("|") if o.strip()] if m["pick"] else None
            out += [self.box(name, options, wide, m["tag"]), after]
        return "".join(out)

    def words(self, s, label: str = "", otherwise: str = "", wide: bool = False) -> str:
        """Text inside a drawing as HTML: bold, italics and the few other marks, line breaks, and boxes."""
        s = esc(TAG.sub("", self.ask(_clean(s).strip(), label, otherwise, wide)))
        s = re.sub(r"\\([!#$%()*+,./:=?@\[\\\]^_`{|}~-])", lambda m: f"&#{ord(m[1])};", s)
        for pattern, to in _MARKS:
            s = pattern.sub(to, s)
        s = re.sub(POWER, lambda m: f"<sup>{m[1] or m[2] or m[3]}</sup>", s)
        # A word too long for a phone may go on in the next line.
        return _LONG_WORD.sub(lambda m: m[0] if m[0][0] == "<" else "<wbr>".join(re.findall(".{1,12}", m[0])), s)

    def figure(self, v, label: str = "", prefix: str = "") -> str:
        """An entry in a column of amounts: thousands separators, negatives in brackets, ? as a box to fill."""
        if isinstance(v, bool) or not isinstance(v, (int, float)) or number(v) is None:
            return self.words(v, label)
        return esc(f"({prefix}{digits(-v, bool(prefix))})" if v < 0 else prefix + digits(v, bool(prefix)))

    def fields(self, data, where: str = "") -> Fields:
        if not isinstance(data, dict):
            raise BoardError(f"{where or 'it'} should be an object, " + "{...}")
        return Fields(data, where, self)

    def parts(self, data, *names: str, alone: bool = False) -> tuple[Fields, list]:
        """A drawing's own fields and the list of its parts, whichever way they came: {"steps": [...], "title": ...}, or just
        the list. alone: the object may itself be the only part (one T-account, one entry)."""
        if isinstance(data, list):
            return self.fields({}), data
        f = self.fields(data)
        found = f.take(*names)
        if found is None and alone:
            return self.fields({}), [data]
        if isinstance(found, dict):  # {"Cash": {...}, "Sales": {...}}
            found = [{"title": k, **v} if isinstance(v, dict) else [k, v] for k, v in found.items()]
        if not isinstance(found, list):
            raise BoardError(f'it needs "{names[0]}", a list')
        return f, found

    def frame(self, kind: str, look: str, inner: str, title="", about: str = "", fit: str = "") -> str:
        """A finished drawing. data-key names it for the page: the second timeline on a board is timeline-2. fit: how wide
        the board must be for the drawing to lie across (see "To fit" in board.css)."""
        self.kinds[kind] += 1
        head = f'<figcaption class="viz-h">{self.words(title)}</figcaption>' if title else ""
        name = ": ".join(x for x in (about, plain(title)) if x)
        key = f"{kind}-{self.kinds[kind]}"
        at = attrs(class_=f"viz {look}", data_key=key, aria_label=name, style=fit and f"--fit:{fit}")
        return f"<figure{at}>{head}{inner}</figure>"


class Fields:
    """One object of a drawing's data, whose fields go by any of their usual names. Whatever is still there when the drawing
    is done with it gets reported, so a field it doesn't know is never dropped in silence."""

    def __init__(self, data: dict, where: str, sheet: Sheet) -> None:
        self._left = {re.sub(r"[\W_]", "", str(k)).lower(): (str(k), v) for k, v in data.items()}
        self._where, self._sheet = where, sheet

    def take(self, *names: str, default=None):
        for name in names:
            if name in self._left:
                v = self._left.pop(name)[1]
                if v is not None:
                    return _in_words(v) if name in TITLE + DETAIL and isinstance(v, (list, dict)) else v
        return default

    def all(self, *names: str) -> list:
        """The values under every one of these names."""
        return [v for v in (self.take(n) for n in names) if v is not None and v != ""]

    def yes(self, *names: str, default: bool = False) -> bool:
        return str(self.take(*names, default=default)).strip().lower() not in ("", "false", "no", "none", "0")

    def done(self) -> None:
        left = [f"“{name}”" for key, (name, v) in self._left.items()
                if v not in (None, "", False, [], {}) and key not in ("type", "kind", "id")]
        if left:
            self._sheet.report((f"{self._where}: " if self._where else "") + " and ".join(left)
                               + (" isn't drawn" if len(left) == 1 else " aren't drawn"))


def number(v) -> float | None:
    """A figure as a number, if it is one: 12000, "12,000", "$12,000", "(500)", "12%"."""
    if isinstance(v, bool) or v is None:
        return None
    s = re.sub(r"[,$£€¥\s]", "", str(v)).replace("−", "-").replace("–", "-").removesuffix("%")
    minus = s.startswith("(") and s.endswith(")")
    try:
        f = float(s.strip("()").removesuffix("%"))
    except ValueError:
        return None
    if not math.isfinite(f):  # "inf" and "nan" are not figures anyone can chart or add up
        return None
    return -f if minus else f


_RAISED = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")


def digits(v: float, money: bool = False) -> str:
    """A number with thousands separators and every decimal it was given (0.7835 is not 0.78). Money, and any other amount
    from 100 up, has two decimals if it has one. What is very large or small, and no whole number, is in powers of ten."""
    if isinstance(v, int):
        return f"{v:,}"
    exact = Decimal(f"{v:.15g}").normalize()  # (a float has no more digits than these that anybody wrote)
    if exact and not 1e-9 <= abs(exact) < 1e15:
        base, power = f"{exact:e}".split("e")
        return f"{base} × 10{str(int(power)).translate(_RAISED)}"
    places = max(0, -exact.as_tuple().exponent)
    return f"{exact:,.{2 if places == 1 and (money or abs(v) >= 100) else places}f}"


def _one_amount(parts: list, where: str) -> None:
    """Refuses ["Sales", 9,500]. JSON has no commas in its numbers, so this came as 9 and 500, and both are wrong."""
    if all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in parts):
        raise BoardError(f"{where} has two numbers, {parts[0]} and {parts[1]}: write an amount without a comma (9500)")


def _pairs(v, what: str, s: Sheet) -> list[tuple[str, object]]:
    """Labels with their amounts: [["Sale", 500]], {"Sale": 500}, [{"label": "Sale", "amount": 500}], or only the amounts."""
    if v is None:
        return []
    if isinstance(v, dict):
        v = [v] if any(k in v for k in AMOUNT) else [[k, x] for k, x in v.items()]
    if not isinstance(v, list):
        v = [v]
    if (len(v) == 2 and isinstance(v[0], str) and number(v[0]) is None and "?" not in v[0]
            and not isinstance(v[1], (list, dict))):
        v = [v]  # ["Sale", 500]: one row, with the list round it left out
    out = []
    for i, item in enumerate(v, 1):
        if isinstance(item, dict):
            f = s.fields(item, f"{what} {i}")
            item = [*f.all(*AT, "account", *TITLE, *DETAIL), f.take(*AMOUNT)]
            f.done()
        if not isinstance(item, list):
            item = ["", item]
        if not item:
            raise BoardError(f"{what} {i} is empty")
        if len(item) > 2:
            _one_amount(item[-2:], f"{what} {i}")
            if number(item[-1]) is None and "?" not in plain(item[-1]) and (
                    number(item[-2]) is not None or plain(item[-2]) == "?"):
                item = [*item[:-2], item[-1], item[-2]]  # ["Sale", 500, "a note"], or null as in an entry
        if len(item) == 2 and number(item[0]) is not None and number(item[1]) is None and _WORD.search(str(item[1] or "")):
            item = item[::-1]  # [500, "Sale"]
        out.append((_in_words(item[:-1]), item[-1]))
    return out


# ---------------------------------------------------------------------------------------------- T-accounts

def _taccounts(d, s: Sheet, title: str) -> str:
    f, accounts = s.parts(d, "accounts", "taccounts", "account", alone=True)
    if not 1 <= len(accounts) <= 8:
        raise BoardError("give 1 to 8 accounts")
    prefix, title, boxes = str(f.take("prefix", default="")), f.take(*TITLE, default=title), len(s.boxes)
    f.done()
    drawn = "".join(_taccount(a, prefix, s, i) for i, a in enumerate(accounts, 1))
    if len(s.boxes) == boxes and not re.search(r'class="ta-(?:row|bal)', drawn):  # (one empty beside another can be a question)
        s.report("no entry in it and no box to fill in, so they look at an empty cross")
    return s.frame("taccount", "taccts", drawn, title, "T-account" if len(accounts) == 1 else "T-accounts")


_ENDING = re.compile(r"\W*(?:(?:end|ending|close|closing|new|net)\W+)?bal(?:ance)?\W*", re.I)


def _taccount(a, prefix: str, s: Sheet, i: int) -> str:
    f = s.fields(a, f"account {i}")
    name, prefix = f.take(*TITLE, "account", default=""), str(f.take("prefix", default=prefix))
    known = plain(name).strip("? ")
    sides = [_pairs(f.take(*names), what, s) for names, what in ((DEBIT, "debit"), (CREDIT, "credit"))]
    given = f.take("balance", "bal", "endingbalance", default=True)
    if isinstance(given, dict):  # {"side": "debit", "amount": 300}, {"debit": 300}
        given = next((v for k, v in given.items() if k.lower() in AMOUNT + DEBIT + CREDIT), True)
    elif isinstance(given, list):  # ["Balance", 300]
        given = next((v for v in given if number(v) is not None or "?" in plain(v)), True)
    elif m := re.fullmatch(r"(.*\d)\W*(?:dr|cr|debit|credit)\W*", str(given), re.I):  # "300 (debit)"
        given = m[1]
    f.done()
    if not known and not any(sides):
        raise BoardError(f'account {i} has no "name", "debits" or "credits"')
    for side, other in (sides, sides[::-1]) if given is not False else ():
        amounts = [number(v) for _, v in side + other]
        if side and _ENDING.fullmatch(plain(side[-1][0])) and None not in amounts:
            ending = amounts.pop(len(side) - 1)
            if ending and abs(sum(amounts[:len(side) - 1]) - sum(amounts[len(side) - 1:]) - ending) < 0.005:
                side.pop()  # the balance as the last of the entries: it isn't one, and has a line of its own

    def row(label: str, amount, side: str) -> str:
        said = s.figure(amount, ", ".join(x for x in (known, plain(label) or side) if x), prefix)
        what = s.words(label, otherwise=f"{known}, what the {side} is".lstrip(", "))
        return f'<li class="ta-row"><span class="l">{what}</span> <span class="a">{said}</span></li>'

    head = s.words(name, otherwise=f"name of account {i}")
    debit, credit = ("".join(row(*pair, side) for pair in pairs) for side, pairs in zip(("debit", "credit"), sides))
    return (f'<div class="tacct" role="group"{attrs(aria_label=f"T-account {known}".strip())}>'
            f'<div class="ta-name"><i aria-hidden="true">Dr</i> <b>{head}</b> <i aria-hidden="true">Cr</i></div>'
            f'<div class="ta-body"><ul class="ta-side" aria-label="Debits">{debit}</ul>'
            f'<ul class="ta-side" aria-label="Credits">{credit}</ul></div>{_balance(given, sides, known, prefix, s)}</div>')


def _balance(given, sides: list, known: str, prefix: str, s: Sheet) -> str:
    """The balance under a T-account: worked out, unless the tutor gave one, asks for it or wants none."""
    if given is False:
        return ""
    amounts = [[number(v) for _, v in side] for side in sides]
    open_ = None in amounts[0] + amounts[1] or not any(amounts)
    worked = None if open_ else round(sum(amounts[0]) - sum(amounts[1]), 6)
    label, amount = "Balance", worked
    if number(given) is not None:
        amount = given
        if worked is not None and abs(abs(number(given)) - abs(worked)) > 0.005:
            s.report(f"{known or 'the account'}: the balance you gave is {given}, but its entries come to "
                     f"{digits(abs(worked))} on the {'debit' if worked >= 0 else 'credit'} side")
    elif given is not True:
        asked = s.ask(str(given), f"{known}, balance" if known else "Balance")
        if box := TOKEN.search(asked):  # Asked for, so not on a side: which side it falls on is part of the answer.
            said = plain(asked.replace(box[0], "")).strip(_TRIM) or label
            return f'<div class="ta-bal asked"><span class="l">{esc(said)}</span> {box[0]}</div>'
        label = str(given)
    if amount is None:
        return ""
    said = s.figure(abs(amount) if isinstance(amount, (int, float)) else amount, prefix=prefix)
    cell = f'<span class="l">{s.words(label)}</span> <span class="a">{said}</span>'
    if worked is None:
        return f'<div class="ta-bal asked">{cell}</div>'
    side = "debit" if worked >= 0 else "credit"
    return f'<div class="ta-bal {side}"><div class="ta-row">{cell}<span class="sr-only"> ({side})</span></div></div>'


# ---------------------------------------------------------------------------------------------- journal entries

def _entries(d, s: Sheet, title: str) -> str:
    if isinstance(d, list) and d and not isinstance(d[0], dict):
        d = {"lines": d}
    f, entries = s.parts(d, "entries", alone=True)
    if not 1 <= len(entries) <= 12:
        raise BoardError("give 1 to 12 entries")
    prefix, title = str(f.take("prefix", default="")), f.take(*TITLE, default=title)
    f.done()
    drawn = "".join(_entry(e, prefix, s, f"entry {i}: " if len(entries) > 1 else "") for i, e in enumerate(entries, 1))
    head = '<thead><tr><th>Account</th><th class="num">Debit</th><th class="num">Credit</th></tr></thead>'
    return s.frame("entry", "entry", f'<table class="je">{head}{drawn}</table>', title, "Journal entry")


def _entry(e, prefix: str, s: Sheet, which: str) -> str:
    f = s.fields(e, which.rstrip(": "))
    prefix = str(f.take("prefix", default=prefix))
    date = _in_words(f.all(*AT, *TITLE))
    memo = f.take("memo", *DETAIL, "why")
    lines = f.take("lines", "accounts", "rows")
    if lines is None:  # {"debits": [["Cash", 500]], "credits": ...}, or {"dr": "Cash", "cr": "Sales", "amount": 500}
        amount, lines = f.take(*AMOUNT), []
        for names, on_debit in ((DEBIT, True), (CREDIT, False)):
            side = f.take(*names)
            for account, v in [(side, amount)] if isinstance(side, str) else _pairs(side, "line", s):
                lines.append([account, v, None] if on_debit else [account, None, v])
    f.done()
    if not isinstance(lines, list) or not lines:
        raise BoardError(which + 'it needs "lines": [["Account", debit, credit], ...]')
    rows, sums = [], [0.0, 0.0]
    for i, line in enumerate(lines, 1):
        account, debit, credit = _entry_line(line, s, f"{which}line {i}")
        known = f"line {i}" if "?" in plain(account) else plain(account)
        cells = ""
        for k, (v, side) in enumerate(((debit, "debit"), (credit, "credit"))):
            if v is not None:
                sums[k] += math.nan if number(v) is None else number(v)  # nan: a box, or words, so there is no sum to check
            cells += f'<td class="num">{s.figure(v, f"{known}, {side}", prefix)}</td>'
        look = attrs(class_="cr" if credit is not None and debit is None else "")
        rows.append(f"<tr><td{look}>{s.words(account, otherwise=f'Account on line {i}', wide=True)}</td>{cells}</tr>")
    if abs(sums[0] - sums[1]) > 0.005:
        s.report(f"{which}the debits come to {digits(sums[0])} and the credits to {digits(sums[1])} (the board doesn't "
                 "say so, in case that is your question)")
    if date:
        rows.insert(0, f'<tr class="je-date"><th colspan="3" scope="rowgroup">{s.words(date)}</th></tr>')
    if memo:
        rows.append(f'<tr class="je-memo"><td colspan="3">{s.words(memo)}</td></tr>')
    return f"<tbody>{''.join(rows)}</tbody>"


_SIDE = re.compile(r"\W*(?:dr|cr|debit|credit)\W*", re.I)
_ON_CREDIT = re.compile(r"\W*cr(?:edit\W*$|\b)", re.I)  # Cr, Credit:, Cr. Sales, but not Credit card payable


def _entry_line(line, s: Sheet, where: str) -> tuple:
    """(account, debit, credit), with None for a side that was left empty."""
    if isinstance(line, dict):
        f = s.fields(line, where)
        account, debit, credit = f.take("account", *TITLE, default=""), f.take(*DEBIT), f.take(*CREDIT)
        amount, side = f.take(*AMOUNT), str(f.take("side", default="debit")).lower()
        f.done()
        if amount is not None:
            debit, credit = (debit, amount) if side.startswith("c") else (amount, credit)
    elif isinstance(line, list) and 1 <= len(line) <= 3:
        account, debit, credit = (line + [None, None])[:3]
        said = [x for x in line if isinstance(x, str) and _SIDE.fullmatch(x)]
        if said:  # ["Dr", "Cash", 500]
            account, debit, credit = ([x for x in line if x not in said] + [None] * 3)[:3]
        if _ON_CREDIT.match(said[0] if said else str(account) if len(line) == 2 else ""):  # or ["Cr Sales", 500]
            debit, credit = None, debit
    else:
        raise BoardError(f'{where} should be ["Account", debit, credit], with null for the empty side')
    sides = [None if v is None or not str(v).strip(" -–—") else v for v in (debit, credit)]
    if any(v is not None and number(v) != 0 for v in sides):  # ["Sales", 0, 500]
        sides = [None if number(v) == 0 else v for v in sides]
    return account, *sides


# ---------------------------------------------------------------------------------------------- calculations

_STYLES = {"total": "total", "subtotal": "total", "sum": "total", "final": "final", "result": "final", "answer": "final",
           "grandtotal": "final", "sub": "sub", "muted": "sub", "note": "note", "head": "head", "heading": "head"}
_TAKES_AWAY = re.compile(r"\s*(?:(?:less|minus|deduct)\b|[-−–]\s)", re.I)


def _calc(d, s: Sheet, title: str) -> str:
    f, lines = s.parts(d, "lines", "rows", "steps", "items")
    if not 1 <= len(lines) <= 40:
        raise BoardError("give 1 to 40 lines")
    prefix, title, wants_bars = str(f.take("prefix", default="")), f.take(*TITLE, default=title), f.yes("bars", "bar")
    f.done()
    rows = [_calc_line(line, s, i) for i, line in enumerate(lines, 1)]
    bars = _running(rows, s) if wants_bars else None
    out = []
    for i, (label, amount, style, note) in enumerate(rows):
        said = s.words(label) + (f"<small>{s.words(note)}</small>" if note else "")
        if amount is None:
            out.append(f'<tr{attrs(class_=style)}><td colspan="{3 if bars else 2}">{said}</td></tr>')
            continue
        bar = f'<td class="calc-bar" aria-hidden="true">{bars[i]}</td>' if bars else ""
        # "$90 a day, for 3 days" wraps and reads from the left.
        look = "num" if number(amount) is not None or len(plain(amount)) <= 14 else "say"
        out.append(f'<tr{attrs(class_=style)}><td>{said}</td>{bar}'
                   f'<td class="{look}">{s.figure(amount, plain(label) or f"line {i + 1}", prefix)}</td></tr>')
    # Said to be a table, or a browser takes one without headings for mere layout and doesn't tell a screen reader of it.
    table = f'<table class="calc" role="table"><tbody>{"".join(out)}</tbody></table>'
    return s.frame("calc", "working bars" if bars else "working", table, title, "Calculation")


def _calc_line(line, s: Sheet, i: int) -> tuple:
    """(label, amount, style, note) of one line."""
    label, amount, style, note = "", None, "", ""
    if isinstance(line, dict):
        f = s.fields(line, f"line {i}")
        label, amount, style = f.take(*TITLE, default=""), f.take(*AMOUNT), f.take("style", default="")
        style = "final" if f.yes("final") else "total" if f.yes("total") else style
        note = f.take(*DETAIL, default="")
        f.done()
    elif isinstance(line, list) and line:
        label, amount, style, *rest = (line + [None, "", ""])[:max(4, len(line))]
        _one_amount([amount, style], f"line {i}")
        note = " ".join(_in_words(x) for x in rest if x)
    elif isinstance(line, str):
        label = line
    else:
        raise BoardError(f'line {i} should be ["Label", amount] or ["Label", amount, "total"]')
    look = _STYLES.get(re.sub(r"[\W_]", "", str(style or "")).lower(), "")
    if style and not look:  # ["Volume variance", -18000, "sold 200 fewer"]
        note = f"{style} {note}".strip()
    return label, None if amount == "" else amount, look, note


def _running(rows: list[tuple], s: Sheet) -> list[str] | None:
    """The bar for each line of a calculation: the first figure and the totals from zero, every other line from where the one
    before it left off. A line to be worked out has a dashed bar over the whole width, which gives nothing away. None, with a
    word to the tutor, where the lines don't add up to their totals: the bars would tell another story than the figures."""
    spans: list = []
    at, opened = None, False
    for label, amount, style, _ in rows:
        v = number(amount)
        if v is None:
            asked = amount is not None and TOKEN.search(Sheet().ask(str(amount))) is not None
            spans.append("asked" if asked else None)
            at = at if amount is None else None
        elif style in ("total", "final") or not opened:
            if at is not None and abs(at - v) > 0.01 + abs(v) * 1e-6:
                s.report(f"no bars: the lines above “{plain(label)}” come to {digits(round(at, 6))}, not {digits(v)}")
                return None
            spans.append((0.0, v, "from"))
            at, opened = v, True
        else:
            v = -abs(v) if _TAKES_AWAY.match(str(label)) else v
            spans.append(None if at is None else (at, at + v, "up" if v >= 0 else "down"))
            at = None if at is None else at + v
    drawn = [span for span in spans if isinstance(span, tuple)]
    ends = [0.0, *(x for span in drawn for x in span[:2])]
    low, width = min(ends), max(ends) - min(ends)
    if len(drawn) < 2 or not width:
        s.report("no bars: there are too few figures to draw them from")
        return None
    out = []
    for span in spans:
        if isinstance(span, tuple):
            a, b, look = span
            place = f"left:{(min(a, b) - low) / width * 100:.2f}%;width:{abs(b - a) / width * 100:.2f}%"
            out.append(f'<i class="{look}" style="{place}"></i>')
        else:
            out.append('<i class="ask"></i>' if span else "")
    return out


# ---------------------------------------------------------------------------------------------- timelines

_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_MONTH = r"(?P<month>jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_YEAR = r"(?:,?\s*(?P<year>(?:y|yr|year|fy)\.?\s*\d{1,2}|(?:20)?x\d|\d{4}))?"  # 2025, Y1, Year 1, 20X1, X1
_WEEKDAY = r"(?:(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*\.?,?\s+)?"
_DATES = [re.compile(p) for p in (
    r"(?P<year>\d{4})-(?P<monthno>\d\d?)-(?P<day>\d\d?)",
    r"(?P<monthno>\d\d?)/(?P<day>\d\d?)(?:/(?P<year>\d{4}|\d\d|(?:20)?x\d|y\d))?",
    r"(?P<monthno>\d\d?)/(?P<year>\d{4})",
    rf"{_WEEKDAY}{_MONTH}\s*(?P<day>\d\d?)(?:st|nd|rd|th)?{_YEAR}",
    rf"{_WEEKDAY}(?P<day>\d\d?)(?:st|nd|rd|th)?\s+(?:of\s+)?{_MONTH}{_YEAR}",
    rf"{_MONTH}{_YEAR}", rf"q(?P<quarter>[1-4]){_YEAR}", r"(?P<year>\d{4}|20x\d)")]


def _days(texts: list[str]) -> bool | None:
    """Whether 3/1, 3/15, 12/1 are days, or (False) fractions, as 1/8, 1/4, 1/2 are. None: there is no telling. Points go on
    from one to the next, so what would go back as the one is the other."""
    if any(re.search(r"/\w+/|/(?:28|29|30|31)$", t) for t in texts):
        return True
    pairs = [(int(m[1]), int(m[2])) for t in texts if (m := re.fullmatch(r"(\d\d?)/(\d\d?)", t))]
    if len(pairs) < len(texts) or not all(b for _, b in pairs):
        return False  # with 0 or 1 among them
    days = [(b, a) for a, b in pairs] if any(a > 12 for a, _ in pairs) else pairs  # 15/1: the day comes first
    if any(month > 12 or day > 31 for month, day in days):
        return False
    back, back_as_days = (sum(x >= y for x, y in zip(v, v[1:])) for v in ([a / b for a, b in pairs], days))
    if back_as_days and not back:
        return False
    if back and not back_as_days or any(day == 1 or day > 12 for _, day in days):  # (nobody writes a fraction 3/1)
        return True
    if back:
        return True if back_as_days == 1 else None  # Nov 5, Dec 9, Jan 6
    return False if len({b for _, b in pairs}) == 1 else None


def _dates(texts: list[str]) -> list[float | None]:
    """Dates as day numbers. One without a year is the next such date after the one before it: Dec 5, Dec 31, Jan 13."""
    found = []
    days = _days(texts)
    for t in texts:
        t = t.lower()
        start = re.split(r"\s*(?:[–—-]|\bto\b)\s*", t)[0]  # of a period, where it starts: 1854-1865
        m = next((m.groupdict() for m in (p.fullmatch(x) for x in (t, start) for p in _DATES) if m), None)
        found.append(m if m and (days or m["year"] or "monthno" not in m) else None)
    if any(m and int(m.get("monthno") or 0) > 12 for m in found):  # 31/12/2024: the day comes first
        found = [m | {"monthno": m["day"], "day": m["monthno"]} if m and m.get("monthno") and m.get("day") else m
                 for m in found]
    years = [int(re.search(r"\d+$", m["year"])[0]) if m and m["year"] else None for m in found]
    year, last, out = next((y for y in years if y is not None), 1), 0, []
    for m, given in zip(found, years):
        if not m:
            out.append(None)
            continue
        month = (int(m["monthno"]) if m.get("monthno") else 3 * int(m["quarter"]) - 2 if m.get("quarter")
                 else _MONTHS.index(m["month"]) + 1 if m.get("month") else 1)
        year = given if given is not None else year
        try:
            day = dt.date(year + 2000 if year < 100 else year, month, int(m.get("day") or 1)).toordinal()
            if given is None and day < last:
                year += 1
                day = dt.date(year + 2000 if year < 100 else year, month, int(m.get("day") or 1)).toordinal()
        except ValueError:  # Feb 30
            out.append(None)
            continue
        last = day
        out.append(float(day))
    return out


def _clocks(texts: list[str]) -> list[float | None]:
    """Clock times in hours, running on past midnight."""
    out, last = [], 0.0
    for t in texts:
        t = re.sub(r"[.\s]", "", t.lower()).replace("noon", "12pm").replace("midnight", "12am")
        t = re.sub(r"^(\d\d?)h(\d\d)?$", lambda m: f"{m[1]}:{m[2] or '00'}", t)  # 20 h 15
        m = re.fullmatch(r"(\d\d?)(?::(\d\d))?(am|pm)?", t)
        if not m or not (m[2] or m[3]) or int(m[1]) > 24:
            out.append(None)
            continue
        at = (int(m[1]) % 12 + 12 * (m[3] == "pm") if m[3] else int(m[1])) + int(m[2] or 0) / 60
        while at < last:
            at += 24
        out.append(at)
        last = at
    return out


_FIGURE = re.compile(r"(?:ad\s)?(\D*?)\s*([−–+-]?)\s*([$£€¥]?)\s*(\d[\d,]*(?:\.\d+)?|\.\d+)(?:\s*/\s*(\d+))?"
                     r"(?:(?:st|nd|rd|th)\b)?\s*(\D*)")
_AGO = re.compile(r"(?<=\d)\s*(?:([kmb]?)ya|([kMG])a)\b")  # 300,000 ya, 66 mya, 4.5 Ga
_AGES = {"": "", "k": "thousand", "m": "million", "b": "billion", "g": "billion"}
_BACK = re.compile(r"\b(?:bce?|bp|ago|[kmb]?ya|before|earlier|left|to go)\b")  # what goes down as time goes on
_FORTH = re.compile(r"\b(?:ad|ce|after|later)\b")
_BIG = {"thousand": 1e3, "million": 1e6, "billion": 1e9}


def _numbers(texts: list[str]) -> list[float | None]:
    """The number in each text, where it stands in the same words as the others: Day 0, Day 30; 5%, 10%; 0, 1/4, 1/2. Years
    BC count backwards, and so does whatever is so long ago."""
    found = []
    for t in texts:
        t = re.sub(r"^([$£€¥]?)\(([$£€¥]?[\d.,]+)\)$", r"−\1\2", t)  # (500) is −500
        t = _AGO.sub(lambda m: f" {_AGES[(m[1] or m[2] or '').lower()]} years ago", t)
        m = _FIGURE.fullmatch(t.lower())
        v = number(m[4]) if m and float(m[5] or 1) else None
        if v is None:
            found.append(None)
            continue
        v, what = v / float(m[5] or 1), _FORTH.sub("", _BACK.sub("", m[6]))
        for word, size in _BIG.items():
            if word in what:
                v, what = v * size, what.replace(word, "")
        unit = re.sub(r"s\b", "", f"{m[1]} {what}").split()  # Day 0 and 30 days
        found.append(((m[3], *unit), -v if m[2] in ("-", "−", "–") or _BACK.search(m[6]) else v))
    if all("/" in t for t in texts) and _days(texts) is not False:
        return [None] * len(texts)
    usual = Counter(f[0] for f in found if f).most_common(1)
    return [f[1] if f and f[0] == usual[0][0] else None for f in found]


def _under(xs: list[float], widths: list[float]) -> list[tuple[float, float]]:
    """Where words this wide go so that none overlap or hang over an end (0 or 1), each as near under its point as can be:
    their middle, and how far they may reach to either side. (Those too close together are pooled, and stand side by side
    round where they were.)"""
    # Side by side, this far from the first one's middle.
    starts = [sum(widths[:i]) + widths[i] / 2 - widths[0] / 2 for i in range(len(xs))]
    pools: list[list[float]] = []
    for x, start in zip(xs, starts):
        pools.append([x - start, 1])
        while len(pools) > 1 and pools[-2][0] / pools[-2][1] > pools[-1][0] / pools[-1][1]:
            total, count = pools.pop()
            pools[-1][0] += total
            pools[-1][1] += count
    level = [total / count for total, count in pools for _ in range(int(count))]
    middles = [min(max(v, widths[0] / 2), 1 + widths[0] / 2 - sum(widths)) + start for v, start in zip(level, starts)]
    between = [(a + v / 2 + b - w / 2) / 2 for a, b, v, w in zip(middles, middles[1:], widths, widths[1:])]
    return [(m, min(m - left, right - m)) for m, left, right in zip(middles, [0.0, *between], [*between, 1.0])]


# The boards a drawing may count on to lie across, by the names board.css has for them; on a narrower one it stands upright.
_BOARDS = {320: "phone", 480: "half", 640: "wide"}


def _fit(width: float) -> str:
    return next((name for board, name in _BOARDS.items() if width <= board), "never")


@dataclass
class _Point:
    at: str
    label: str = ""
    note: str = ""
    mark: bool = False

    def room(self, lines: float) -> float:
        """The width its words need, in pixels, to take up about this many lines: the date on one, and no word broken."""
        label, note = plain(self.label), plain(self.note)
        longest = max((_width(w) for w in f"{label} {note}".split()), default=0)
        words = (_width(label) + _width(note) * .87) / lines
        boxes = [width for text in (self.at, self.label, self.note) for width in _boxes(text)]
        return max(_width(plain(self.at)) * 1.15, longest, words, *boxes) + 10


def _point(p, s: Sheet, i: int) -> _Point:
    mark = False
    if isinstance(p, dict):
        f = s.fields(p, f"point {i}")
        texts, mark = [*f.all(*AT), *f.all(*TITLE), *f.all(*DETAIL)], f.yes(*MARK)
        f.done()
    elif isinstance(p, list) and p and isinstance(p[0], dict):  # [{"label": "Jan 5", "mark": true}, "Sale"]
        first = _point(p[0], s, i)
        texts, mark = [x for x in (first.at, first.label, first.note, *p[1:]) if x not in (None, "")], first.mark
    else:
        texts = p if isinstance(p, list) else [p]
    texts = [_in_words(x) for x in texts] or [""]
    return _Point(texts[0], texts[1] if len(texts) > 1 else "", "\n".join(x for x in texts[2:] if x), mark)


def _timeline(d, s: Sheet, title: str) -> str:
    """Points along a line, at their true distances wherever those can be read, so it is a number line as well.

    What a point says stands below the line, as near under the point as there is room, and joined to it by a thin line."""
    f, raw = s.parts(d, "points", "events", "dates")
    if not 2 <= len(raw) <= 14:
        raise BoardError(f"give 2 to 14 points (this has {len(raw)})")
    n, points = len(raw), [_point(p, s, i) for i, p in enumerate(raw, 1)]
    title, to_scale, note = f.take(*TITLE, default=title), f.take("scale", "toscale"), f.take(*DETAIL)
    spans = _spans("span", f.take("spans", "periods", "ranges"), points, s)
    spans += _spans("arrow", f.take("arrows", "moves", "jumps"), points, s)
    f.done()

    around = r"(?i)^(?:(?:ca?|circa|about|around)\b\.?|[~≈])\s*(?=\S)|(?<=\S)\s+\([^()]*\)$"  # Dec 31 (year end)
    texts = [re.sub(around, "", plain(p.at)) for p in points]
    readings = [(read, read(texts)) for read in (_clocks, _dates, _numbers)]
    read, places = max(readings, key=lambda x: sum(v is not None for v in x[1]))  # the one that makes sense of most
    if read is _numbers and None not in places and places != sorted(places):
        order = sorted(range(n), key=places.__getitem__)
        points, places = [points[i] for i in order], [places[i] for i in order]
        spans = [(order.index(a), order.index(b), *rest) for a, b, *rest in spans]
    along = _along(places) if to_scale is not False else None
    unsure = n > 2 and _days(texts) is None
    if along is None and (to_scale is True or unsure or sum(v is not None for v in places) > 2):
        s.report("evenly spaced, not to scale" + (
            "" if to_scale is False else ": its points may be days or fractions, so write Feb 3, or 0.67" if unsure
            else ": its points aren't all numbers, dates or times in order"))
    xs, loose = along or ([i / (n - 1) for i in range(n)], set())
    if along is None and (unsure or any(v is not None for v in places)) or loose:
        note = "\n".join(str(x) for x in (note, "Not to scale" if along is None else "Dashed: not to scale") if x)

    numbers = read is _numbers and None not in places and all(number(p.at) is not None for p in points)
    fit, xs, (near, levels), (far, far_levels) = _lay(points, xs, spans)
    # Standing upright, the words of a span have a row of their own under the point it starts from.
    rows = [i + 1 + sum(min(a, b) < i for a, b, *_ in spans) for i in range(n + 1)]
    items = []
    # Upright, a point keeps its distance to the next: 58 px on average, and 150 at most.
    gaps = [round((b - a) * n / (n - 1) * 58 * n) for a, b in zip(xs, xs[1:])] + [0]
    for i, p in enumerate(points):
        below = min(150, gaps[i])
        known = plain(p.at).strip("? ") or f"point {i + 1}"
        look = " ".join(x for x in ("tl-pt", "mark" if p.mark else "", "loose" if i in loose else "") if x)
        place = f"--x:{xs[i] * 100:.2f}%;--from:{rows[i]};--to:{rows[i + 1]};--h:{below}px"
        for board, (middle, half) in (("", near[i]), ("far-", far[i])):
            place += f";--{board}l:{(middle - half) * 100:.2f}%;--{board}w:{half * 200:.2f}%"
        at = re.sub(r"^-(?=[\d.])", "−", p.at) if numbers else p.at
        called = plain(p.label).strip("? ") or known
        said = f'<b class="tl-at">{s.words(at, otherwise=f"when: {called}")}</b>'
        said += f'<span class="tl-label">{s.words(p.label, otherwise=known)}</span>' if p.label else ""
        said += f'<span class="tl-note">{s.words(p.note, otherwise=known)}</span>' if p.note else ""
        items.append(f'<li class="{look}" style="{place}"><i class="tl-dot"></i><div class="tl-t">{said}</div></li>')

    line = "".join(f'<path{attrs(class_="loose" if i in loose else "")} d="M{a * 1000:.1f},0H{b * 1000:.1f}"/>'
                   for i, (a, b) in enumerate(zip([0.0, *xs], [*xs, 1.0]), -1))
    if numbers and along:
        line += _ticks(places, xs)
    moved = any(abs(x - middle) > .01 for x, (middle, _) in zip(xs, near))
    if moved:
        for look, to in (("near", near), ("far", far)):
            leads = "".join(f"M{x * 1000:.1f},0V8L{middle * 1000:.1f},22V30" for x, (middle, _) in zip(xs, to))
            line += f'<path class="tl-leads {look}" d="{leads}"/>'
    frame = attrs(viewBox=f"0 0 1000 {30 if moved else 14}", preserveAspectRatio="none", aria_hidden="true")
    plot = (f'<div class="tl-plot{" moved" if moved else ""}">{_span_list(spans, levels, far_levels, points, xs, rows, s)}'
            f'<svg class="tl-lines"{frame}>{line}</svg><ol class="tl-pts">{"".join(items)}</ol></div>')
    foot = f'<p class="viz-n">{s.words(note)}</p>' if note else ""
    if along and n > 2 and max(gaps) > 150:
        foot += '<div class="viz-n tl-short">Long gaps are drawn shorter here.</div>'  # (the app's words: never lit up as new)
    look, about = ("tl numbers", "Number line") if numbers else ("tl", "Timeline")
    return s.frame("timeline", look, plot + foot, title, about, fit)


def _along(places: list[float | None]) -> tuple[list[float], set[int]] | None:
    """Each point's place from 0 to 1, and the stretches (by the point they start from) whose length is a guess, because a
    point beside them says no more than "Later". None where no distances are known."""
    n = len(places)
    known = [(i, v) for i, v in enumerate(places) if v is not None]
    values = [v for _, v in known]
    if len(known) < 2 or values != sorted(values) or values[0] == values[-1]:
        return None
    at, step = dict(known), (values[-1] - values[0]) / max(2, len(known) - 1)
    for i in range(known[0][0] - 1, -1, -1):
        at[i] = at[i + 1] - step
    for i in range(known[-1][0] + 1, n):
        at[i] = at[i - 1] + step
    for (a, start), (b, end) in zip(known, known[1:]):
        for i in range(a + 1, b):
            at[i] = start + (end - start) * (i - a) / (b - a)
    return ([(at[i] - at[0]) / (at[n - 1] - at[0]) for i in range(n)],
            {i for i in range(n - 1) if places[i] is None or places[i + 1] is None})


def _spans(what: str, raw, points: list[_Point], s: Sheet) -> list[tuple[int, int, str, bool]]:
    """Periods and moves between two points: (from, to, label, whether it is an arrow)."""
    def own(v) -> str:
        return plain(v).lower().replace("−", "-")

    said, places = [(own(p.at), own(p.label)) for p in points], list(range(len(points)))
    values = _numbers([_BACK.sub("", at) for at, _ in said])  # (300 is the point at 300 BC)

    def find(v, numbers: list) -> int | None:
        named = [i for i, words in enumerate(said) if own(v) and own(v) in words]
        n = number(v)
        return named[0] if named else numbers.index(n) if n is not None and n in numbers else None

    out = []
    for i, x in enumerate(raw if isinstance(raw, list) else [] if raw is None else [raw], 1):
        f = s.fields(dict(zip(("from", "to", "label"), x)) if isinstance(x, list) else x, f"{what} {i}")
        a, b = f.take("from", "start", "begin"), f.take("to", "end", "until")
        label, arrow = ". ".join(str(t) for t in f.all(*TITLE, *DETAIL)), f.yes("arrow", "move") or what == "arrow"
        f.done()
        start, end = find(a, values), find(b, values)  # 30 is the point at Day 30, if there is one,
        if start is None or end is None:               # or else the one at that place in the list
            start, end = find(a, places), find(b, places)
        if start is None or end is None:
            s.report(f"{what} {i} left out: “{plain(a if start is None else b)}” is not one of the points (use a point's "
                     f"own words, or its number from 0 to {len(points) - 1})")
        elif start == end:
            s.report(f"{what} {i} left out: it needs two different points")
        else:
            out.append((start, end, label, arrow))
    return out


def _levels(spans: list, xs: list[float], board: float) -> list[tuple[int, float]]:
    """For each span the level above the line it lies on, the shortest on the lowest, and the middle of its words. Two share
    a level where neither they nor their words meet, as when one begins where the other ends."""
    ends = [sorted((xs[a], xs[b])) for a, b, *_ in spans]
    halves = [min(.5, (_width(plain(label)) + sum(_boxes(label)) + 8) / 2 / board) for _, _, label, _ in spans]
    middles = [min(max(sum(e) / 2, half), 1 - half) for e, half in zip(ends, halves)]
    heights, taken = [0] * len(spans), []
    for k in sorted(range(len(spans)), key=lambda k: ends[k][1] - ends[k][0]):
        a, b = min(ends[k][0], middles[k] - halves[k]), max(ends[k][1], middles[k] + halves[k])
        heights[k] = next((i for i, on in enumerate(taken) if all(b <= x + 1e-6 or a >= y - 1e-6 for x, y in on)),
                          len(taken))
        if heights[k] == len(taken):
            taken.append([])
        taken[heights[k]].append((a, b))

    # An arrow is an arc that comes down to the line through the levels below its own, each a bar of 16 px and words of 22.
    # Words in its way move along their own span to the nearest place beside it, if there is one.
    for k, (left, right) in enumerate(ends):
        half, middle, crossed = halves[k], middles[k], []
        for (start, end), over, (*_, arrow) in zip(ends, heights, spans):
            if arrow and over > heights[k]:
                # How far in from its foot the arc is at the bottom of these words, and at their top.
                low, high = ((end - start) / 2 * (1 - math.sqrt(1 - (y / (over * 38 + 16)) ** 2))
                             for y in (heights[k] * 38 + 16, heights[k] * 38 + 38))
                crossed += [(start + low, start + high), (end - high, end - low)]
        beside = [m for m in (*(x - half for x, _ in crossed), *(y + half for _, y in crossed))
                  if left <= m - half and m + half <= right]
        free = [m for m in (middle, *beside) if all(m + half <= x + 1e-6 or m - half >= y - 1e-6 for x, y in crossed)]
        middles[k] = min(free, key=lambda m: abs(m - middle), default=middle)
    return list(zip(heights, middles))


def _lay(points: list[_Point], places: list[float], spans: list) -> tuple:
    """How a timeline lies across: the least board it fits on, each point's place on the line, and then twice the room for
    the points' words and the levels of the spans: for that board, and for a wide one, where words can stand closer to what
    they belong to."""
    rooms = [p.room(2.8) for p in points]
    board = next((b for b in _BOARDS if sum(rooms) <= b), sum(rooms))
    # The words of the first and the last point have the edge of the board beside them, so these two move in as far as is
    # comfortable. Between the others there is as much room as the points leave.
    for i in (0, -1):
        rooms[i] += max(0, min(points[i].room(1.7) - rooms[i], (board - sum(rooms)) / 2))
    first, last = (max(rooms[i] / board, .1) / 2 for i in (0, -1))
    xs = [first + x * (1 - first - last) for x in places]
    near, far = ((_under(xs, [room / b for room in rooms]), _levels(spans, xs, b)) for b in (board, max(board, 640)))
    return _fit(board), xs, near, far


def _ticks(places: list[float], xs: list[float]) -> str:
    """The marks on a number line between the points that were given."""
    first, last = places[0], places[-1]
    whole = all(v == int(v) for v in places) and last - first <= 20
    marks = "".join(f"M{(xs[0] + (v - first) / (last - first) * (xs[-1] - xs[0])) * 1000:.1f},-4V4"
                    for v in (range(int(first), int(last) + 1) if whole else _nice_ticks(first, last))
                    if first < v < last and v not in places)
    return f'<path class="tl-ticks" d="{marks}"/>' if marks else ""


def _span_list(spans: list, near: list, far: list, points: list[_Point], xs: list[float], rows: list[int], s: Sheet) -> str:
    """The spans of a timeline, with where each goes on a board it lies across (near, far: see _lay) and on one it stands
    upright on."""
    if not spans:
        return ""
    drawn, started = [], Counter()
    for i, (a, b, label, arrow) in enumerate(spans):
        first, last = min(a, b), max(a, b)
        started[first] += 1
        ends = f"{plain(points[a].at)} to {plain(points[b].at)}"
        look = " ".join(x for x in ("tl-span", "arrow" if arrow else "", "back" if a > b else "") if x)
        place = (f"--a:{xs[first] * 100:.2f}%;--b:{(xs[last] - xs[first]) * 100:.2f}%;"
                 f"--from:{rows[first]};--to:{rows[last]};--row:{rows[first] + started[first]}")
        for board, (level, middle) in (("", near[i]), ("far-", far[i])):
            room = min(middle, 1 - middle)
            place += f";--{board}level:{level};--{board}l:{(middle - room) * 100:.2f}%;--{board}w:{room * 200:.2f}%"
        drawn.append(f'<li class="{look}" style="{place}"><span class="tl-say"><span class="sr-only">{esc(ends)}: </span>'
                     f'<span>{s.words(label, otherwise=ends)}</span></span><i class="tl-bar"></i></li>')
    high, far_high = (max(level for level, _ in board) + 1 for board in (near, far))
    levels = attrs(style=f"--levels:{high};--far-levels:{far_high}")
    return f'<ul class="tl-spans"{levels} aria-label="Between the points">{"".join(drawn)}</ul>'


# ---------------------------------------------------------------------------------------------- flows and orders

def _steps(steps: list, s: Sheet) -> list[tuple]:
    """(number, title, detail, mark) for each step. A number the tutor wrote into the title takes the place of ours."""
    out = []
    for i, step in enumerate(steps, 1):
        detail, mark = "", False
        if isinstance(step, dict):
            f = s.fields(step, f"step {i}")
            step, *more = [str(x) for x in f.all(*TITLE, *DETAIL)] or [""]
            detail, mark = "\n".join(more), f.yes(*MARK)
            f.done()
        elif isinstance(step, list) and step:
            step, detail = step[0], "\n".join(_in_words(x) for x in step[1:] if x)
        step = _in_words(step)
        m = re.match(r"\s*(?:step\s+)?(\d{1,2})[.):]\s+(?=\S)", step, re.I)
        out.append((int(m[1]) if m else i, step[m.end():] if m else step, detail, mark))
        if not out[-1][1].strip():
            raise BoardError(f"step {i} has no words")
    return out


def _flow(d, s: Sheet, title: str) -> str:
    f, raw = s.parts(d, "steps", "stages", "items")
    if not 1 <= len(raw) <= 14:
        raise BoardError(f"give 1 to 14 steps (this has {len(raw)})")
    across = str(f.take("direction", "layout", default="")).lower() in ("across", "right", "horizontal", "row")
    numbered, title = f.yes("numbered", default=True), f.take(*TITLE, default=title)
    f.done()
    steps = _steps(raw, s)
    items = ""
    for n, name, detail, mark in steps:
        said = f'<b>{s.words(name, otherwise=f"step {n}")}</b>'
        said += f'<span class="fl-d">{s.words(detail, otherwise=f"step {n}, {plain(name)}")}</span>' if detail else ""
        items += (f'<li class="fl-step{" mark" if mark else ""}">'
                  f'<i class="fl-n" aria-hidden="true">{n if numbered else ""}</i><div class="fl-t">{said}</div></li>')
    # Across only where all the steps fit in one row: a row that breaks ends in an arrow to nowhere.
    longest = max(_width(w) for _, name, detail, _ in steps for w in f"{plain(name)} {plain(detail)}".split() or [""])
    fit = _fit(len(steps) * max(longest * 1.15 + 20, 104) + (len(steps) - 1) * 28)
    look = " ".join(x for x in ("flow", "across" if across and fit != "never" else "", "" if numbered else "plain") if x)
    return s.frame("flow", look, f'<ol class="fl-steps" style="--n:{len(steps)}">{items}</ol>', title, "Steps", fit)


def _order(d, s: Sheet, title: str) -> str:
    """Lines for the learner to put in order: written in the right order, shown shuffled (the same way every time)."""
    f, raw = s.parts(d, "steps", "lines", "items")
    title = f.take(*TITLE, default=title) or "Put these in order"
    f.done()
    lines = [name for _, name, _, _ in _steps(raw, s)]
    if not 3 <= len(lines) <= 9:
        raise BoardError(f"give 3 to 9 lines, in the right order (this has {len(lines)})")
    shown = lines[:]
    random.Random("\n".join(lines)).shuffle(shown)
    if shown == lines:
        shown = shown[1:] + shown[:1]
    places, items = [str(i) for i in range(1, len(lines) + 1)], ""
    for letter, line in zip("ABCDEFGHI", shown):
        place = s.box(f"{letter}. {plain(line)}", places)
        items += f'<li class="od-l"><i class="ch-l">{letter}</i> <span>{s.words(line)}</span> {place}</li>'
    return s.frame("order", "order", f'<ul class="od">{items}</ul>', title)


# ---------------------------------------------------------------------------------------------- decision trees

_QUESTION = ("q", "question", "ask", *TITLE)
_LEADS_TO = ("then", "result", "outcome", "answer", "next")


def _tree(d, s: Sheet, title: str) -> str:
    """Questions down a line, their outcomes beside them. Where only one answer leads to a further question the line runs
    straight on, as down a checklist; where several do, each gets a branch of its own."""
    boxes = 0

    def read(n, depth: int):
        """An outcome in words, or (question, [(answer, what it leads to), ...])."""
        nonlocal boxes
        boxes += 1
        if boxes > 40 or depth > 8:
            raise BoardError("the tree is too big: at most 40 boxes, 8 levels deep")
        if n is None or isinstance(n, list):
            raise BoardError("each part of the tree is a question object, or an outcome in words")
        if not isinstance(n, dict):
            return str(n)
        f = s.fields(n)
        question, outcome = f.take(*_QUESTION), f.take(*_LEADS_TO)
        branches = [(k.capitalize(), to) for k in ("yes", "no", "true", "false") if (to := f.take(k)) is not None]
        more = f.take("branches", "answers", "options", "children", "cases", default=[])
        if isinstance(more, dict):
            more = [[k, v] for k, v in more.items()]
        if not isinstance(more, list):
            raise BoardError('"branches" should be a list of {"label": "...", "then": ...}')
        for b in more:
            if isinstance(b, dict):
                g = s.fields(b, "a branch")
                label, to = g.take("label", "if", "when", *TITLE, default=""), g.take(*_LEADS_TO)
                if to is None:  # {"label": "Yes", "q": "...", ...}: the next question itself
                    to = {k: v for k, v in b.items() if v is not label}
                else:
                    g.done()
            elif isinstance(b, list) and len(b) == 2:
                label, to = b
            else:
                raise BoardError('each branch is {"label": "...", "then": ...}')
            branches.append((_in_words(label), to))
        question = "\n".join(_in_words(x) for x in (question, *f.all(*DETAIL)) if x is not None)
        f.done()
        if branches and question:
            return question, [(label, read(to, depth + 1)) for label, to in branches]
        if branches or not (question or outcome):
            raise BoardError('a question needs "q"; an outcome is words')
        if outcome is None and ("q" in n or "question" in n):
            raise BoardError(f'the question “{plain(question)}” needs "yes" and "no", or "branches"')
        return _in_words(outcome or question)

    def draw(question: str, branches: list) -> str:
        ends, on = "", []
        for label, to in branches:
            answer = f'<span class="tr-lab">{s.words(label)}</span> ' if label else ""
            if isinstance(to, str):
                leaf = s.words(to, otherwise=f"{plain(question)} {plain(label)}")
                ends += f'<li class="tr-out">{answer}<span class="tr-leaf">{leaf}</span></li>'
            else:
                on.append(f'<li class="tr-sub">{answer}{draw(*to)}</li>')
        outs = f'<ul class="tr-outs">{ends}</ul>' if ends else ""
        subs = f'<ul class="tr-subs{" fork" if len(on) > 1 else ""}">{"".join(on)}</ul>' if on else ""
        return f'<div class="tr-row"><div class="tr-q">{s.words(question)}</div>{outs}</div>{subs}'

    if isinstance(d, dict) and ("q" in d or "question" in d):  # then a title beside it is the drawing's
        title, d = d.get("title") or title, {k: v for k, v in d.items() if k != "title"}
    root = read(d, 0)
    if isinstance(root, str):
        raise BoardError('a tree starts with a question: {"q": "...", "yes": ..., "no": ...}')
    return s.frame("tree", "tree", draw(*root), title, "Decision tree")


# ---------------------------------------------------------------------------------------------- charts

@dataclass
class _Scale:
    """How far up (or along) a chart a value lies, in percent, and how its figures are written."""
    low: float
    high: float
    prefix: str
    suffix: str

    def at(self, v: float) -> float:
        return round((min(max(v, self.low), self.high) - self.low) / (self.high - self.low) * 100, 2)

    def say(self, v: float) -> str:
        return ("−" if v < 0 else "") + self.prefix + digits(abs(v), bool(self.prefix)) + self.suffix


def _chart(d, s: Sheet, title: str, name: str = "") -> str:
    """Bars or lines, in HTML: the words keep their size on a phone, and a value to work out is a box like any other."""
    f = s.fields(d if isinstance(d, dict) else {"data": d})
    wanted = str(f.take("type", "kind", default=name)).lower()
    is_line = re.search("line|area", wanted) is not None
    if not re.search("line|area|bar|column|chart|graph|plot", wanted):
        s.report(f"there is no “{plain(wanted)}” chart, so it is drawn as bars")
    labels, series = _series(f, s)
    prefix, suffix = str(f.take("prefix", default="")), str(f.take("suffix", "unit", default=""))
    title, note, zero = f.take(*TITLE, default=title), f.take(*DETAIL, default=""), f.take("zero", "fromzero")
    f.done()
    unit = suffix.strip() if len(suffix.strip()) > 4 else ""  # said once, and not behind every figure
    suffix = "" if unit else suffix
    texts = [v.strip() for _, values in series for v in values if isinstance(v, str) and number(v) is not None]
    if texts and all(v.endswith("%") for v in texts):
        suffix = suffix or "%"
    if texts and all(v[0] in "$£€¥" for v in texts):
        prefix = prefix or texts[0][0]
    data = [(name, [_value(v, s, ", ".join(x for x in (plain(label), name) if x)) for label, v in zip(labels, values)])
            for name, values in ((plain(name), values) for name, values in series)]
    known = [v for _, values in data for v in values if isinstance(v, float)]
    if not any(v is not None for _, values in data for v in values):
        raise BoardError("it has no numbers to plot")

    # Bars start at zero. A line does as well, unless that would press it flat into half of the chart: then the scale is cut,
    # and the chart says so.
    low, high = min(known, default=0.0), max(known, default=1.0)
    flat = low * high > 0 and min(abs(low), abs(high)) > max(abs(low), abs(high)) / 2
    if not is_line or zero is True or not (flat or zero is False):
        low, high = min(low, 0.0), max(high, 0.0)
    ticks = _nice_ticks(low, high)
    scale = _Scale(ticks[0], ticks[-1], prefix, suffix)
    if not scale.low <= 0 <= scale.high:
        note = f"{note}\nThe scale starts at {scale.say(scale.low)}, not at zero".strip()

    lying = not is_line and max(len(plain(x)) for x in labels) > 12  # words that long don't fit under a column
    # Each bar says its figure, where there is this much room for one. Where there isn't, there is a table to open.
    room = max((_width(scale.say(v)) for v in known), default=0) * .93 + 6
    hidden = _hidden(room * len(labels))
    if room > 160 if lying else is_line or len(data) > 1 or len(labels) > 6 or hidden == " off":
        room = 0
    plot = (_rows(labels, data, scale, room, s) if lying else
            _columns(labels, data, scale, _axis(ticks, prefix, suffix) if known else [], is_line, room, s))
    legend = "".join(f'<span><i class="key s{i}"></i>{esc(name or f"Series {i}")}</span>'
                     for i, (name, _) in enumerate(data, 1))
    legend = f'<div class="chart-legend{" lines" if is_line else ""}">{legend}</div>' if len(data) > 1 else ""
    legend += f'<p class="viz-n">In {s.words(unit)}</p>' if unit else ""
    foot = f'<p class="viz-n">{s.words(note)}</p>' if note else ""
    table = _numbers_table(labels, data, scale) if known and (not room or hidden and not lying) else ""
    return s.frame("chart", "chart", legend + plot + foot + table, title, "Line chart" if is_line else "Bar chart")


def _series(f: Fields, s: Sheet) -> tuple[list[str], list[tuple[str, list]]]:
    """The labels of a chart and each series' name and values, from any of the usual shapes: "series", "values" for only one,
    {"Income": [95, 110]}, or labels with their values, [["Y1", 95], ["Y2", 110]]."""
    labels, raw = f.take("labels", "categories", "x"), f.take("series", "values", "data", "datasets", "points", "bars", "y")
    if isinstance(raw, dict):
        raw = [{"name": k, "values": v} if isinstance(v, list) else [k, v] for k, v in raw.items()]
    if not isinstance(raw, list) or not raw or not (labels is None or isinstance(labels, list)):
        raise BoardError('it needs "labels": ["Y1", "Y2"] and "series": [{"name": "Income", "values": [95, 110]}]')
    if labels is None and all(isinstance(x, (list, dict)) and not (isinstance(x, dict) and "values" in x) for x in raw):
        pairs = _pairs(raw, "value", s)
        labels, series = [label for label, _ in pairs], [("", [v for _, v in pairs])]
    elif all(isinstance(x, dict) for x in raw):
        series = []
        for i, x in enumerate(raw, 1):
            g = s.fields(x, f"series {i}")
            values = g.take("values", "data", "y", "points")
            if not isinstance(values, list):
                raise BoardError(f'series {i} needs "values", a list')
            series.append((str(g.take(*TITLE, default="")), values))
            g.done()
    else:
        series = [("", x) for x in raw] if all(isinstance(x, list) for x in raw) else [("", raw)]
    labels = [_in_words(x) for x in labels] if labels else [str(i) for i in range(1, max(len(v) for _, v in series) + 1)]
    if not 1 <= len(labels) <= 24:
        raise BoardError(f"give 1 to 24 labels (this has {len(labels)})")
    if len(series) > 4:
        raise BoardError("at most 4 series on one chart: split it into two charts")
    for i, (name, values) in enumerate(series):
        if len(values) != len(labels):
            s.report(f"{f'“{plain(name)}”' if name else 'it'} has {len(values)} values for {len(labels)} labels, so "
                     + ("the last ones are left out" if len(values) > len(labels) else "there is a gap at the end"))
            series[i] = (name, (values + [None] * len(labels))[:len(labels)])
    return labels, series


def _value(v, s: Sheet, where: str) -> float | str | None:
    """A value to plot: a number, None for a gap, or the "?" for one the learner works out."""
    if v is None or str(v).strip() in ("", "-", "–", "—"):
        return None
    if re.fullmatch(r"[$£€¥]?\s*(?:\?+|_{2,})\s*%?", TAG.sub("", str(v)).strip()):
        return re.search(r"[?_].*", str(v))[0].rstrip("% ")
    n = number(v)
    if n is None:
        s.report(f"{where}: “{plain(v)}” is not a number, so there is a gap")
    return n


def _nice_ticks(low: float, high: float) -> list[float]:
    """Round marks for an axis that takes in both ends: three to six of them."""
    if low == high:
        high = low + (abs(low) or 1)
    raw = (high - low) / 4
    size = 10 ** math.floor(math.log10(raw))
    step = next(m * size for m in (1, 2, 2.5, 5, 10) if m * size >= raw * .999)
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    return [round(i * step, 12) for i in range(first, last + 1)]


def _axis(ticks: list[float], prefix: str, suffix: str) -> list[tuple[float, str]]:
    """The marks of an axis, all written alike but for a plain 0: in full up to 10,000 and in K, M, B or T above, with the
    decimals their steps need."""
    top = max(abs(t) for t in ticks)
    size, unit = next((x for x in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")) if top >= max(x[0], 1e4)), (1, ""))
    places = next((p for p in range(8) if all(abs(round(t / size, p) - t / size) < 1e-9 for t in ticks)), 8)
    return [(t, f"{'−' if t < 0 else ''}{prefix}{abs(t) / size:,.{places}f}{unit}{suffix}" if t else f"{prefix}0{suffix}")
            for t in ticks]


def _said(name: str, v, scale: _Scale) -> str:
    said = "to fill in" if isinstance(v, str) else scale.say(v)
    return f"{name}: {said}" if name else said


# The room for a chart's columns on each kind of board, in pixels, and the class for words that aren't shown there.
_ROOM = (("wide", 570, " off"), ("half", 350, " half-off"), ("phone", 250, " phone-off"))


def _hidden(width: float) -> str:
    """The class for words over the columns that need this much room together."""
    return next((look for _, room, look in _ROOM if width > room), "")


def _asked_rows(n: int, data: list) -> dict[tuple[int, int], int]:
    """The row above the chart that the box for each value to work out stands in, so that no two meet even on a phone."""
    rows, ends = {}, []
    for i in range(n):
        for k, (_, values) in reversed([*enumerate(data, 1)]):  # the first series on top
            if isinstance(values[i], str):
                middle = (i + .5) / n * 250
                row = next((r for r, last in enumerate(ends) if middle - last >= 84), len(ends))
                ends[row:row + 1] = [middle]
                rows[i, k] = row
    return rows


def _columns(labels: list[str], data: list, scale: _Scale, axis: list, is_line: bool, room: float, s: Sheet) -> str:
    """A column for each label, holding its bars or its points on the lines, with the scale at the left. room: what the
    figure over a bar needs, in pixels (0: none is shown)."""
    n, zero = len(labels), scale.at(0)
    columns, lines = "", ["" for _ in data]
    # Many labels, such as twenty years, don't all fit: then every second or third is shown, on a narrower board fewer still.
    longest = max(_width(w) for label in labels for w in plain(label).split() or [""]) * .87 + 8
    every, shown, steps = 1, [""] * n, ""
    for board, width, name in _ROOM:
        every *= math.ceil(longest * n / (width * every))
        steps += f";--{board}:{every}"
        shown = [off or (name if i % every else "") for i, off in enumerate(shown)]
    # The box for a value to work out stands on a dashed bar, always as high, so that it says nothing about the answer. If
    # that would still tell whether the answer is below zero, on a line, and where it's crowded, it stands above the chart.
    rows = _asked_rows(n, data)
    above = is_line or scale.low < 0 or n > 4 or any(rows.values())
    for i, label in enumerate(labels):
        marks, pen = "", []
        for k, (name, values) in enumerate(data, 1):
            v = values[i]
            if v is None:
                marks += "" if is_line else '<span class="ch-slot"></span>'
                continue
            pen.append(_said(name, v, scale))
            if isinstance(v, str):
                box = _series_box(v, label, data, k, s)
                place = attrs(style=f"--i:{i};--row:{rows[i, k]}")
                marks += (f'<span class="ch-slot ask{" above" if above else ""}"{place}><i class="ch-bar s{k}"></i>'
                          f'<span class="ch-v">{box}</span></span>')
                continue
            y = scale.at(v)
            said = f'<span class="sr-only">{esc(pen[-1])} </span>'
            if is_line:
                follows = i and isinstance(values[i - 1], float)
                lines[k - 1] += f"{'L' if follows else 'M'}{(i + .5) / n * 100:.2f},{100 - y:.2f}"
                marks += f'<i class="ch-dot s{k}" style="bottom:{y}%"></i>{said}'
            else:
                below = " below" if v < 0 else ""
                if room:
                    said = f'<span class="ch-v{below}{_hidden(room * n)}" style="bottom:{y}%">{esc(scale.say(v))}</span>'
                bar = attrs(class_=f"ch-bar s{k}{below}", style=f"bottom:{min(y, zero)}%;height:{abs(y - zero):.2f}%")
                marks += f'<span class="ch-slot">{f"<i{bar}></i>" if v else ""}{said}</span>'
        tip = "\n".join([plain(label), *pen])
        columns += (f'<div class="ch-col"{attrs(data_tip=tip)}><span class="ch-x{shown[i]}">{s.words(label)}</span>'
                    f'<div class="ch-in">{marks}</div></div>')
    if is_line:
        paths = "".join(f'<path class="s{k}" d="{path}"/>' for k, path in enumerate(lines, 1) if path)
        columns += ('<svg class="chart-svg" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">'
                    f"{paths}</svg>")
    marks = "".join(f'<i style="bottom:{scale.at(t)}%"{attrs(class_="zero" if t == 0 else "")}><b>{esc(text)}</b></i>'
                    for t, text in axis)
    widest = max((text for _, text in axis), key=len, default="")
    look = "ch-plot" + (" lines" if is_line else "") + (" asked" if rows and above else "")
    steps += f";--rows:{max(rows.values()) + 1}" if rows and above else ""
    steps += f";--say:{room:.0f}px" if room else ""
    return (f'<div class="{look}" style="--n:{n}{steps}">'
            f'<div class="ch-y" aria-hidden="true"><span>{esc(widest)}</span></div>'
            f'<div class="ch-cols"><div class="ch-grid" aria-hidden="true">{marks}</div>{columns}</div></div>')


def _series_box(v: str, label: str, data: list, k: int, s: Sheet) -> str:
    """The box for a value to work out, with the colour of its series beside it where there are several."""
    name = data[k - 1][0]
    key = f'<i class="key s{k}"></i>' if len(data) > 1 else ""
    return key + s.words(v, ", ".join(x for x in (plain(label), name) if x))


def _rows(labels: list[str], data: list, scale: _Scale, room: float, s: Sheet) -> str:
    """The same bars lying down, each behind its words and with its figure at the end."""
    zero, rows = scale.at(0), ""
    for i, label in enumerate(labels):
        bars = ""
        for k, (name, values) in enumerate(data, 1):
            v = values[i]
            if v is None:
                continue
            if isinstance(v, str):
                bars += f'<div class="ch-h ask"><i class="ch-bar s{k}"></i>{_series_box(v, label, data, k, s)}</div>'
                continue
            x = scale.at(v)
            bar = attrs(class_=f"ch-bar s{k}{' below' if v < 0 else ''}",
                        style=f"left:{min(x, zero)}%;width:{abs(x - zero):.2f}%")
            said = _unseen(f"{name}: " if name else "") + esc(scale.say(v))
            look = attrs(class_="ch-v", style=f"left:{max(x, zero)}%") if room else ' class="sr-only"'
            bars += f'<div class="ch-h">{f"<i{bar}></i>" if v else ""}<span{look}>{said}</span></div>'
        rows += f'<div class="ch-row"><div class="ch-name">{s.words(label)}</div><div class="ch-track">{bars}</div></div>'
    return f'<div class="ch-rows" style="--zero:{zero}%;--say:{room:.0f}px">{rows}</div>'


def _numbers_table(labels: list[str], data: list, scale: _Scale) -> str:
    def cell(v) -> str:
        return "" if v is None else "?" if isinstance(v, str) else esc(scale.say(v))

    head = "".join(f'<th class="num">{esc(name or "Value")}</th>' for name, _ in data)
    rows = ""
    for i, label in enumerate(labels):
        cells = "".join(f'<td class="num">{cell(values[i])}</td>' for _, values in data)
        rows += f"<tr><td>{esc(plain(label))}</td>{cells}</tr>"
    return ('<details class="chart-table"><summary>Show the numbers</summary><div class="scroll">'
            f"<table><thead><tr><th></th>{head}</tr></thead><tbody>{rows}</tbody></table></div></details>")


# ---------------------------------------------------------------------------------------------- formulas

_COMPARES = {"=": "=", "≈": "≈", "≠": "≠", "!=": "≠", "<": "<", ">": ">", "≤": "≤", "<=": "≤", "≥": "≥", ">=": "≥",
             "→": "→", "->": "→", "=>": "→"}
_SIGNS = _COMPARES | {"+": "+", "±": "±", "×": "×", "*": "×", "·": "·", "-": "−", "−": "−", "–": "−"}
_BRACKETS = {"(": ")", "[": "]", "{": "}"}
_MARKED = {"~~": "del", "==": "mark", "**": "b"}
_PARTS = re.compile("\ue000\\d+\ue001"
                    r"|~~.+?~~|==(?=\S).+?(?<=\S)==|\*\*.+?\*\*"
                    r"|(?:1[0-2]|0?[1-9])/\d{1,2}/(?:20\w\d|\d\d)(?!\w)"  # a date
                    r"|(?:A/R|A/P|N/A|and/or|km/h|m/s|12/31|1/1)(?!\w)"  # a slash that is part of the word
                    r"|(?<![\w/^_])\d{1,3}/\d{1,3}(?![\d/^_]|[.,]\d)"  # 3/12: a number like any other
                    r"|<=|>=|!=|->|=>|[=≈≠<>≤≥→+±×·−–*/÷()\[\]{}^_√]|-(?![^\W\d_]{2})"
                    r"|[$£€¥]?\d[\d,]*(?:\.\d+)?%?|(?:[^\W\d_][\u0300-\u036f]*)+(?:['’.&-][^\W\d_]{2,}|['’][^\W\d_])*|\S")
# Cost of goods sold (COGS), P(A|B)
_REMARK = re.compile(r"\s*\((?=[^()]*[^\W\d_])(?![^()]*\s-\s)[^()=×÷·+−*/^\ue000]*\)")
_NUMBER = re.compile("[$£€¥]?[\\d.,/]+|\ue000\\d+\ue001")
_SHARE = re.compile(r"(?!12/31$|1/1$)(\d{1,3})/(\d{1,3})")
_LETTER = "[^\\W\\d_][\u0300-\u036f]*"  # with what stands on it: x̄, p̂
_RAISED_BEHIND = re.compile("(?<=[)\\]}\ue001])[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ]+")  # (x + 1)²
_LEVEL = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻ⁿ", "0123456789+-n")
# A sign that belongs to what is before it: Na+, P(D|+), [Cl−], z* × σ, and in 2019–2023. And one that is a power, Ca^2+.
_CHARGE = re.compile(r"(?<=[^\s(\[{=])[+−–-](?=[\s)\]},;/]|$)|(?<=[^\W\d_])\*(?=[\s)\]},;/·×]|$)|(?<=\w)–(?=\w)")
_CHARGED = re.compile(r"\d*[+−–-](?=[\s)\]},;/]|$)")
# Names that say nothing without what comes after them, and signs that are for a whole fraction after them.
_FUNCTIONS = set("log lg ln exp sin cos tan cot sec csc sinh cosh tanh arcsin arccos arctan".split())
_BEFORE_ALL = set("Σ ∑ Π ∏ ∫ ∬ ∮ ⋃ ⋂ lim max min sup inf argmax argmin".split())
_TEX_NAMES = {"cdot": "·", "neq": "≠", "to": "→", "Rightarrow": "→", "implies": "→", "mid": "|", "infty": "∞",
              "partial": "∂", "dots": "…", "ldots": "…", "cdots": "…", "quad": " ", "qquad": " ",
              **{name: name for name in "ln log exp sin cos tan lim max min sup inf det Pr".split()}}
_TEX = [(re.compile(p), to) for p, to in (  # the LaTeX a tutor falls back into, as plain words and signs
    (r"^\s*(?:\$\$?|\\\[)(.+?)(?:\$\$?|\\\])\s*$", r"\1"),
    (r"\\(?:text|math|operatorname)[a-z]*\s*\{([^{}]*)\}", r"\1"), (r"\{,\}", ","),
    (r"\\(?:bar|overline)\s*\{(\w)\}", "\\1\u0304"), (r"\\hat\s*\{(\w)\}", "\\1\u0302"), (r"\^\s*\{?\\circ\}?", "°"),
    (r"\^\s*\{\s*(?:\*|\\ast|\\star)\s*\}", "^*"),
    (r"\\(?:left|right|displaystyle|limits)(?![A-Za-z])", ""), (r"\\[,;:! ]", " "), (r"\\([$%&#_{}])", r"\1"),
    (r"\\sqrt(?!\s*\[)", "√"), (r"([\^_√])\s*\{([^{}]*)\}", r"\1(\2)"),
    # (most signs go by the same name in HTML: mu, le, sum)
    (r"\\([A-Za-z]+)(?![A-Za-z]|\s*\{)", lambda m: _TEX_NAMES.get(m[1]) or html5.get(m[1] + ";") or m[0]),
    (r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r" [\1]/[\2] "))]
# The x in 3 x 4, but not in 2 x + 3 or 2 x dx.
_TIMES = re.compile("(?<=[\\w)\\]%\ue001])\\s+x\\s+(?=[\\d($?\ue000]|(?!d[a-z]\\b)[^\\W\\d_]{2})")


class _Formula:
    """A formula in plain words, read into HTML: names of several words, + − × ^ and brackets, and a real fraction for / or
    ÷. Anything it can't make sense of is printed as it stands."""

    def __init__(self, text: str, s: Sheet) -> None:
        self.text = _RAISED_BEHIND.sub(lambda m: "^(" + m[0].translate(_LEVEL) + ")", _TIMES.sub(" × ", text))
        self.tokens, self.i, self.s = list(_PARTS.finditer(self.text)), 0, s
        self.marked = ""  # what the power or the index just read belongs to

    def next(self) -> str:
        return self.tokens[self.i][0] if self.i < len(self.tokens) else ""

    def side(self, until: set[str] = frozenset()) -> str:
        """Terms and the signs between them, up to one of these tokens or the end. A new line starts with a sign."""
        out, after_sign = "", True
        while (t := self.next()) and t not in until:
            if t not in _SIGNS:
                apart = not after_sign and self.text[self.tokens[self.i].start() - 1].isspace()  # 120 ~~km~~
                out += "&nbsp;" * apart + self.term()
            elif after_sign and _SIGNS[t] in "+−±":  # of a negative number
                out += _SIGNS[t]
            else:
                out += f' <span class="fm-op">{esc(_SIGNS[t])}</span>&nbsp;'
            after_sign = t in _SIGNS
            self.i += after_sign
        return out

    def term(self) -> str:
        """One part, or a fraction with it on top."""
        top, bare = self.part()
        while self.next() in ("/", "÷") and self.i + 1 < len(self.tokens):
            self.i += 1
            bottom, bare_bottom = self.part(below=True)
            for said, place in ((top, "top"), (bottom, "bottom")):
                if m := re.fullmatch(rf"[(\[$£€¥]*{TOKEN.pattern}[%)\]]*", re.sub("<[^>]*>", "", said)):
                    box = self.s.boxes[int(m[1])]
                    name = re.sub(r" \(\d of \d\)$", "", box.label)
                    box.label = ", ".join(x for x in (name, f"{place} of the fraction") if x)
            top, bare = self.over(bare or top, bare_bottom or bottom), ""
        return top

    def over(self, top: str, bottom: str) -> str:
        return f'<span class="frac"><span>{top}</span>{_unseen(" over ")}<span>{bottom}</span></span>'

    def part(self, below: bool = False) -> tuple[str, str]:
        """A piece and whatever stands right behind it, which goes to the same side of a fraction's line: ln(2), n(n + 1),
        (a + b)h, (n − r)!, Na+. Only a number is by itself: 1/2(a + b) is half of it. After a power or an index a space
        doesn't part them either in log_2 n and, above the line, in m_1 m_2 and 10^3 kg."""
        start = self.tokens[self.i].start()
        out, bare = self.piece()
        while t := self.next():
            at = self.tokens[self.i].start()
            if _CHARGE.match(self.text, at):
                out, bare = out + t.replace("-", "−"), ""
                self.i += 1
                continue
            behind = self.text[start:at]
            if self.for_all(behind, t):
                break
            # (Marks round a word don't take it away from the one beside it: 2 ~~km~~, ~~600~~ 800, Total **cost**.)
            joined = (any(len(x) > 4 and x[:2] in _MARKED for x in (t, self.tokens[self.i - 1][0]))
                      or self.marked.lower() in _FUNCTIONS
                      or not below and self.marked and self.marked not in _BEFORE_ALL and t[0].isalpha())
            if t in _SIGNS or t in "/÷)]}" or _SHARE.fullmatch(behind.strip()) or not joined and (
                    behind[-1].isspace() or t != "%" and _NUMBER.fullmatch(behind)):
                break
            out, bare = out + "&nbsp;" * behind[-1].isspace() + self.piece()[0], ""
        return out, bare

    def for_all(self, said: str, t: str) -> bool:
        """Whether t begins something of its own: ∫ and Σ are for the whole fraction in ∫ 1/x dx and Σ 1/n^2, and dx isn't
        under its line."""
        return (said.strip() in _BEFORE_ALL and (t[0].isdigit() or said[0] == "∫")
                or "∫" in self.text and re.fullmatch(r"d[^\W\d_]", t) is not None)

    def past(self, end: int) -> None:
        """Steps over everything up to this place in the text."""
        while self.i < len(self.tokens) and self.tokens[self.i].start() < end:
            self.i += 1

    def bracket(self) -> tuple[str, str]:
        """A bracket with what is in it, and the same without it: the line of a fraction or a root, or a power's being
        raised, does its work."""
        t = self.next()
        self.i += 1
        inside = self.side({_BRACKETS[t]})
        self.i += 1  # past the closing bracket, if there is one
        bare = _unseen(t) + inside + _unseen(_BRACKETS[t])
        return f'<span class="tall">{bare}</span>' if "frac" in inside else t + inside + _BRACKETS[t], bare

    def piece(self) -> tuple[str, str]:
        """A name, a number, a box or a bracket, with its power; and a bracket without a power also as it is without it."""
        t, bare = self.next(), ""
        before = self.text[:self.tokens[self.i].start()][-1:]
        self.i += t not in _BRACKETS
        if t in _BRACKETS:
            out, bare = self.bracket()
        elif TOKEN.fullmatch(t):
            out = t
        elif len(t) > 4 and t[:2] in _MARKED:
            tag = _MARKED[t[:2]]
            out = f"<{tag}>{_Formula(t[2:-2], self.s).side()}</{tag}>"
        elif t == "√" or t.lower() == "sqrt":
            of, bare_of = self.piece() if self.next() else ("", "")
            out = f'<span class="root">{_unseen("the square root of ")}<span>{bare_of or of}</span></span>'
        elif t in "/÷)]}^_":
            out = esc(t)
        elif (m := _SHARE.fullmatch(t)) and not self.text[self.tokens[self.i - 1].end():][:1].isalpha():
            out = self.over(m[1], m[2])  # 1/2 mv², 3 1/2. (1/2mv² can be read either way, so it stays as it was typed.)
        else:
            out = self.name()
        of, self.marked = self.tokens[min(self.i, len(self.tokens)) - 1][0], ""  # (a bracket may never be closed)
        on, powers = out, ""
        while self.next() in ("^", "_") and self.i + 1 < len(self.tokens):
            tag = "sup" if self.next() == "^" else "sub"
            self.i += 1
            charge = _CHARGED.match(self.text, self.tokens[self.i].start())
            sign = "−" if _SIGNS.get(self.next()) == "−" and not charge else ""
            self.i += len(sign)
            if charge:
                power = charge[0].replace("-", "−")
                self.past(charge.end())
            elif self.next() in _BRACKETS:
                power = self.bracket()[1]
            else:
                power = self.next()
                power = power if TOKEN.fullmatch(power) else esc(power)
                self.i += 1
            powers += f"<{tag}>{_unseen(' to the power ') if tag == 'sup' else ''}{sign}{power}</{tag}>"
            bare, self.marked = "", of
        if on.startswith('<span class="tall">') and powers:
            out = f'<span class="raised">{on}{powers}</span>'
        elif powers:  # it stays on the line of the word or the bracket that it is on, if it isn't a long one itself
            cut = 0 if on[-1] in ">\ue001" else len(on) - 1 if t in _BRACKETS else on.rfind(" ") + 1
            short = len(re.sub("<.*?>", "", on[cut:] + powers)) < 40
            out = f'{on[:cut]}<span class="nb">{on[cut:]}{powers}</span>' if short else on + powers
        # A bracket goes to the next line as a whole, if there is room for it on one. (Not after a letter: f(x) is one.)
        if t in ("(", "[") and (not before or before in " =×÷+−-*·"):
            out = f'<span class="fm-in">{out}</span>'
        return out, bare

    def name(self) -> str:
        """Words in a row are one name, along with a remark in brackets behind them. A single letter is a variable."""
        start = self.tokens[self.i - 1].start()
        while True:
            end = self.tokens[self.i - 1].end()
            if m := _REMARK.match(self.text, end):
                end = m.end()
                self.past(end)
                continue
            t = self.next()
            if (not t or t in _SIGNS or t in "/÷()[]{}^_√" or TOKEN.fullmatch(t) or _SHARE.fullmatch(t)
                    or len(t) > 4 and t[:2] in _MARKED or self.for_all(self.text[start:end], t)):
                break
            self.i += 1
        said = esc(self.text[start:end])
        if " " in said and len(said) <= 16:  # short enough for one line on a phone
            return f'<span class="nb">{said}</span>'
        if not re.fullmatch(rf"[\d.,]*{_LETTER}", said):
            return said
        # (x̄ and p̂ are two characters each, ŷ is one that every font has.)
        return re.sub(_LETTER, lambda m: f"<i{attrs(class_='fm-hat' if len(m[0]) > 1 else '')}>{m[0]}</i>",
                      normalize("NFC", said))


def _formula(body: str, s: Sheet, title: str) -> str:
    """A formula on each line, or a step of one: a line that starts with = goes on from the line above, under its =."""
    lines, known = [], ""  # known: what is being worked out, to name a box by in the lines that go on with it
    for line in body.splitlines():
        text, *remark = re.split(r"\s*(?<!:)//\s*", _clean(line).strip(), maxsplit=1)
        for _ in range(5):  # (a root in a fraction in a fraction)
            for pattern, to in _TEX:
                text = pattern.sub(to, text)
        if unread := dict.fromkeys(re.findall(r"\\[A-Za-z]+", text)):
            s.report(f"{', '.join(unread)} can't be read here, so it's on the board as it is: use plain words and signs")
        text = re.sub(r"^[-•]\s+", "", text)
        left = plain(re.split("[=≈<>≤≥→]", text)[0])
        known = left if left and "?" not in left else known
        f = _Formula(s.ask(text, otherwise=known), s)
        note = f'<span class="fm-note">{s.words(remark[0])}</span>' if remark else ""
        left, sign = f.side(_COMPARES), esc(_SIGNS.get(f.next(), ""))
        f.i += 1
        if sign:
            lines.append(f'<div class="fm-line"><span class="fm-l">{left}</span> <span class="fm-op">{sign}</span> '
                         f'<span class="fm-r">{f.side()}</span>{note}</div>')
        elif left or note:
            lines.append(f'<div class="fm-line whole"><span class="fm-r">{left}</span>{note}</div>')
        elif lines:
            lines.append('<div class="fm-gap"></div>')
    if not lines:
        raise BoardError("it has no formula in it")
    look = "formula noted" if any('class="fm-note"' in line for line in lines) else "formula"
    return s.frame("formula", look, f'<div class="fm">{"".join(lines)}</div>', title, "Formula")


# ---------------------------------------------------------------------------------------------- quoted passages

# A number a text itself begins with, and not the line's: 28 June 1914. ..., 1914 was ..., 100 years ago
_ITS_OWN = re.compile(
    r"\s*(?:\d\d?\s+(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?"
    r"|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\b(?:\.|\s+\d{4}|\s*[:;–—]|\s*$)"
    r"|(?:1\d|20)\d\d\s+(?:was|is|saw|began|brought|marked|ended)\b|\d+\s+(?:year|month|week|day|hour|minute|mile)s?\b)")


def _passage(body: str, s: Sheet, title: str) -> str:
    """Lines of a text as they are printed, with their numbers, indents and gaps, and a note beside a line. Only the first
    line needs its number: the others count on from it. A line of ... is a cut, and isn't counted."""
    rows, count, lines = [], None, []
    for line in body.expandtabs(4).splitlines():
        text, *note = re.split(r"\s*(?<!:)//\s*", _clean(line).rstrip(), maxsplit=1)
        said = text.strip()
        beside = s.words(note[0], otherwise=f"note beside {plain(said) or 'the text'}") if note and note[0].strip() else ""
        beside = beside and f'<span class="ps-note">{beside}</span>'
        if not said and not beside:
            if rows:
                rows.append('<div class="ps-gap"></div>')
            continue
        if re.fullmatch(r"\[?(?:\.{3,}|…)\]?", said):
            rows.append('<div class="ps-cut" role="img" aria-label="lines left out">⋯</div>')
            continue
        m = re.match(r"\s*(\d{1,5})(?:[.)]|\b)\s(\s*)(?=\S)", text)
        if m and (count is None and not rows or count is not None) and not _ITS_OWN.match(text):
            count, indent, said = int(m[1]), len(m[2]), text[m.end():]
        else:
            count = None if count is None else count + 1
            indent = len(text) - len(text.lstrip())
        shown = f'<span class="ps-n">{count}</span> ' if count is not None else ""
        boxes, words = len(s.boxes), s.words(said)
        if len(s.boxes) == boxes:  # (with a gap in it to fill, a line isn't as it is printed)
            lines.append(plain(said))
        rows.append(f'<p class="ps-l"{attrs(style=f"--in:{min(indent, 24)}" if indent else "")}>{shown}'
                    f'<span class="ps-t">{words}</span>{beside}</p>')
    if not rows:
        raise BoardError("it has no lines in it")
    s.quoted.append(Quoted(lines, plain(title)))
    prose = max(map(len, body.splitlines())) > 90
    look = "passage numbered" if count is not None else "passage prose" if prose else "passage"
    look += " noted" if any("ps-note" in row for row in rows) else ""
    return s.frame("passage", look, f'<blockquote class="ps">{"".join(rows)}</blockquote>', title, "Quoted text")


# ---------------------------------------------------------------------------------------------- answer choices

# A. x, - B) x, **C.** x, (d) x, 1. x; or A - x (but not A - B, a difference)
_OPTION = re.compile(r"(?:[-*•]\s+)?(\*\*)?\(?([A-Ha-h]|[1-8])[.):](?:\*\*)?\s+(?=\S)")
_DASHED = re.compile(r"(?:[-*•]\s+)?(\*\*)?([A-H])(?:\*\*)?\s+[-–—]\s+(?=\S{2})")
_PICKED = re.compile(r"\s*(?:[\[(](?:picked|chosen|your (?:answer|pick|choice))[\])]|[✗✘❌])", re.I)
_CORRECT = re.compile(r"\s*(?:[\[(](?:correct|right|correct answer|right answer)[\])]|[✓✔✅])", re.I)
_MARKED_AS = {"picked": "your answer", "correct": "correct"}


def _choice_lines(body: str) -> dict:
    """The options, one per line. What comes before the first letter is the question, and a line without a letter goes on
    with the option above it. Where none has a letter, the first line is the question if it alone asks."""
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    lettered = next((x for x in (_OPTION, _DASHED) if any(x.match(line) for line in lines)), None)
    if not lettered:
        options = [re.sub(r"^[-*•]\s+", "", line) for line in lines]
        ends = [line.rstrip("*_ ")[-1:] for line in lines]
        asks = len(lines) > 2 and ends[0] in ("?", ":") and "?" not in ends[1:]
        return {"question": options.pop(0) if asks else "", "options": options}
    question, options = [], []
    for line in lines:
        if m := lettered.match(line):
            text = line[m.end():]
            options.append([m[2], "**" + text if m[1] and text.count("**") % 2 else text])  # **A. all of it bold**
        elif options:
            options[-1][1] += " " + line
        else:
            question.append(line)
    return {"question": "\n".join(question), "options": options}


def _choices(d, s: Sheet, title: str, answered: bool = False) -> str:
    """Answer choices. Tappable buttons for a question being answered now; for one already answered (answered), the same list
    shown but not tappable, with the learner's answer and the right one marked."""
    if isinstance(d, dict) and not any(k in d for k in ("options", "choices", "answers")):
        d = {"options": d}  # {"A": "...", "B": "..."}
    f, options = s.parts(d, "options", "choices", "answers")
    question = "\n".join(str(x) for x in f.all("question", "q", *TITLE)) or title
    f.done()
    if not 2 <= len(options) <= 8:
        raise BoardError(f"give 2 to 8 options (this has {len(options)})")
    items, letters, told = "", [], False
    for i, o in enumerate(options):
        letter, text = "", o
        if isinstance(o, dict):
            g = s.fields(o, f"option {i + 1}")
            letter = g.take("letter", "key", "id", default="")
            text = " ".join(str(x) for x in g.all("text", *TITLE, *DETAIL))
            text += "".join(f" [{mark}]" for mark in ("picked", "correct") if g.yes(mark))
            g.done()
        elif isinstance(o, list) and len(o) == 2:
            letter, text = o
        letter = str(letter).strip().upper()
        if not re.fullmatch("[A-H]", letter) or letter in letters:
            letter = "ABCDEFGH"[i]
        letters.append(letter)
        marks = [mark for mark, sign in (("picked", _PICKED), ("correct", _CORRECT)) if sign.search(str(text))]
        text = _CORRECT.sub("", _PICKED.sub("", str(text)))
        said = f'<span class="ch-l">{letter}</span><span class="ch-t">{s.words(text)}</span>'
        if not answered:
            told = told or bool(marks)
            items += f'<button type="button" class="choice" data-choice="{letter}">{said}</button>'
            continue
        tags = "".join(f'<span class="ch-tag {mark}">{_MARKED_AS[mark]}</span>' for mark in marks)
        items += f'<div class="{" ".join(["choice", *sorted(marks)])}">{said}{tags}</div>'
    if told:
        s.report("the marks on its options are left out, because it is still to be answered (use answered to show them)")
    ask = f'<p class="ch-q">{s.words(question)}</p>' if question else ""
    s.choosing += not answered
    return s.frame("choices", "choices answered" if answered else "choices", ask + items, "", "Answer choices")


# ---------------------------------------------------------------------------------------------- free-hand SVG

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", "http://www.w3.org/1999/xlink")
_PAPER = "#e0e2e5"  # the board's colour once the page has inverted the picture (see .drawing in board.css)


def _svg(body: str, s: Sheet, title: str) -> str:
    """A free-hand drawing, as an image. What usually goes wrong in one is mended first: a bare &, words that run out of the
    frame or over a line, white ink."""
    if len(body) > 150_000:
        raise BoardError("the drawing is too large (keep it under 150,000 characters)")
    if re.search(r"<!(DOCTYPE|ENTITY)", body, re.I):
        raise BoardError("no DOCTYPE or entities in a drawing")
    m = re.search(r"<svg\b.*(?:</svg\s*>|/>)", body, re.S)
    if not m:
        raise BoardError("an svg block holds one <svg>…</svg>" + (", and this one is cut off" if "<svg" in body else ""))
    src = re.sub(r"&(?!(?:amp|lt|gt|quot|apos);)([a-zA-Z]\w*;)", lambda e: html5.get(e[1], e[0]), m[0])
    src = re.sub(r"&(?!#\d+;|#x[0-9a-fA-F]+;|(?:amp|lt|gt|quot|apos);)", "&amp;", src)
    src = re.sub(r"<(?![a-zA-Z/!?])", "&lt;", src)
    head = src[:src.find(">") + 1]
    if "xmlns=" not in head:
        src = src.replace("<svg", f'<svg xmlns="{SVG_NS}"', 1)
    if "xlink:" in src and "xmlns:xlink" not in head:
        src = src.replace("<svg", '<svg xmlns:xlink="http://www.w3.org/1999/xlink"', 1)
    try:
        root = ET.fromstring(src)
    except ET.ParseError as e:
        raise BoardError(f"the SVG isn't well-formed ({e})") from None
    size = f"0 0 {root.get('width', '')} {root.get('height', '')}"
    box = [None if "%" in x else number(x.removesuffix("px"))
           for x in re.split(r"[\s,]+", (root.get("viewBox") or size).strip())]
    if len(box) != 4 or None in box or min(box[2:]) <= 0:
        raise BoardError('give the <svg> a viewBox, such as viewBox="0 0 400 240"')
    box, said, placed = _mend(root, box, s)
    if any(TOKEN.search(Sheet().ask(text)) for text in said):
        s.report("a ? in a picture is only drawn, not a box to fill in: ask for it in a line under the picture")
    root.set("viewBox", " ".join(f"{x:g}" for x in box))
    root.set("width", f"{box[2]:g}")  # without a size of its own, an image takes the browser's 300 by 150
    root.set("height", f"{box[3]:g}")
    root.attrib.setdefault("font-family", "Segoe UI, system-ui, -apple-system, sans-serif")  # (the page's doesn't reach it)
    named = [plain(" ".join(e.itertext())) for tag in ("title", "desc") for e in root.iter(f"{{{SVG_NS}}}{tag}")]
    about = ". ".join(x for x in named if x) or title or "Drawing" + (f". In it: {'; '.join(said)}" if said else "")
    data = base64.b64encode(ET.tostring(root, encoding="unicode").encode("utf-8")).decode("ascii")
    # Shown as an image: the browser runs no scripts in it and fetches nothing it links to. So that the page can point at its
    # words all the same, it gets them with their places, in percent of the picture: left, top, width and height.
    spots = [[text, *(round(100 * v, 1) for v in ((x - box[0]) / box[2], (y - box[1]) / box[3], (to_x - x) / box[2],
                                                  (to_y - y) / box[3]))] for (x, y, to_x, to_y), text in placed]
    about = attrs(alt=about[:400], width=f"{box[2]:.0f}", height=f"{box[3]:.0f}",
                  data_words=json.dumps(spots, ensure_ascii=False) if spots else "")
    return s.frame("svg", "drawing", f'<img{about} src="data:image/svg+xml;base64,{data}">', title)


def _light(colour: str | None) -> bool:
    """Whether a colour is white or nearly."""
    colour = (colour or "").strip().lower()
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", colour)
    if not m:
        return colour in ("white", "snow", "ivory", "whitesmoke", "ghostwhite", "floralwhite")
    size = len(m[1]) // 3
    return min(int(m[1][i * size:(i + 1) * size] * (3 - size), 16) for i in range(3)) >= 0xe0


def _length(v: str | None, size: float = 16, of: float = 0) -> float | None:
    """A length as SVG writes it: 12, 12px, 1.2em of a font's size, 50% of the frame. The first one of several."""
    m = re.match(r"\s*([-+]?(?:\d{1,9}(?:\.\d*)?|\.\d+))\s*(r?em|pt|%)?", v or "")
    return float(m[1]) * {"em": size, "rem": 16, "pt": 4 / 3, "%": of / 100}.get(m[2], 1) if m else None


def _paint(e: ET.Element, what: str, colour: str) -> None:
    """Gives a part of a picture this fill or stroke, whatever its style or the picture's own rules say."""
    e.set(what, colour)
    rest = re.sub(rf"(?<![\w-]){what}\s*:[^;]*;?", "", e.get("style", "")).strip("; ")
    e.set("style", f"{rest}{rest and '; '}{what}: {colour}")


def _mend(root: ET.Element, box: list[float], s: Sheet) -> tuple[list[float], list[str], list[tuple]]:
    """Words made to stay readable: inside the frame, over a line, and dark where they were white on nothing. So are lines
    where the whole picture is drawn in white, and a white page behind it is taken away. Returns the frame, the words, and
    where they stand as far as that is known; and tells the tutor of words that lie over others."""
    rules = [(name.strip(), look) for e in root.iter(f"{{{SVG_NS}}}style")
             for names, look in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", e.text or "", flags=re.S))
             for name in names.split(",")]
    shapes, lines, white, inks = [], [], [], []

    def kind(e: ET.Element) -> str:
        return e.tag.rpartition("}")[2] if isinstance(e.tag, str) else ""

    def look(e: ET.Element, near: dict) -> dict:
        """How a part looks: by its own style, by a rule of the picture's <style>, or else as what it stands in does."""
        its = {kind(e), f"#{e.get('id')}", *(x for c in e.get("class", "").split() for x in (f".{c}", f"{kind(e)}.{c}"))}
        style = ";".join([*(rule for name, rule in rules if name in its), e.get("style", "")])
        own = e.attrib | {k: v.strip() for k, v in re.findall(r"([\w-]+)\s*:\s*([^;]+)", style)}
        size = own.get("font-size") or (re.findall(r"[\d.]+(?:px|r?em|pt)", own.get("font", "")) or [""])[0]
        if kind(e) not in ("text", "tspan"):  # (white round words is a rim, on purpose)
            head = near["marker"] or kind(e) in ("path", "polygon") or (_length(e.get("r")) or 99) < 10  # or a dot
            white.extend((e, k) for k in ("stroke", "fill")[:1 + head] if _light(own.get(k)))
            inks.append(None if near["marker"] else own.get("stroke"))
        return near | {k: own[k] for k in ("fill", "text-anchor", "dominant-baseline") if own.get(k)} | {
            "size": _length(size, near["size"]) or near["size"], "marker": near["marker"] or kind(e) == "marker"}

    def moved(e: ET.Element, by: tuple | None) -> tuple | None:
        """How far a part stands from where it says, or None where that isn't known, because it is turned or resized."""
        m = re.fullmatch(r"\s*(?:translate\(\s*([-+\d.]+)(?:[\s,]+([-+\d.]+))?\s*\))?\s*", e.get("transform", ""))
        return by and m and (by[0] + (number(m[1]) or 0), by[1] + (number(m[2]) or 0))

    def walk(e: ET.Element, near: dict, by: tuple | None) -> None:
        tag, near, by = kind(e), look(e, near), moved(e, by)
        fill = near.get("fill", "black")
        if tag in ("rect", "circle", "ellipse") and fill not in ("none", "transparent") and by:
            x, y, wide, high, cx, cy, r, rx, ry = (
                _length(e.get(k), of=box[3 if k in ("y", "height", "cy") else 2]) or 0
                for k in ("x", "y", "width", "height", "cx", "cy", "r", "rx", "ry"))
            if tag != "rect":
                x, y, wide, high = cx - (r or rx), cy - (r or ry), 2 * (r or rx), 2 * (r or ry)
            x, y = x + by[0], y + by[1]
            if tag == "rect" and _light(fill) and x < box[0] + 1 and y < box[1] + 1 and (
                    x + wide > box[0] + box[2] - 1 and y + high > box[1] + box[3] - 1):
                _paint(e, "fill", "none")
            else:
                shapes.append((x, y, x + wide, y + high, fill))
        if tag in ("rect", "circle", "ellipse", "path", "polygon", "polyline") and not near["marker"]:
            inks.append(fill if near.get("fill") or "z" in e.get("d", "z").lower() else None)  # (black, if closed)
        if tag == "text":
            set_out(e, near, by, [0.0, 0.0])
        else:
            for child in e:
                walk(child, near, by)

    def set_out(e: ET.Element, near: dict, by: tuple | None, at: list[float]) -> None:
        """The words of a <text>, line by line. A <tspan> goes on behind the words before it unless it says where it is."""
        x, y = _length(e.get("x"), near["size"], box[2]), _length(e.get("y"), near["size"], box[3])
        if kind(e) == "text" or x is not None or y is not None:
            at[:] = [at[0] if x is None else x, at[1] if y is None else y]
            lines.append((by, at[0], []))
        at[1] += _length(e.get("dy"), near["size"]) or 0

        def put(on: ET.Element, words: str | None, gap: float) -> None:
            line, words = lines[-1][2], re.sub(r"\s+", " ", words or "")
            if words.strip() or words and line:
                line.append((on, near, words if line else words.lstrip(), gap, at[1]))

        put(e, e.text, _length(e.get("dx"), near["size"]) or 0)
        for child in e:
            if kind(child) not in ("title", "desc", ""):
                set_out(child, look(child, near), None if kind(child) == "textPath" else by, at)
            put(e, child.tail, 0)

    if "style" in root.attrib:
        root.set("style", re.sub(r"background(?:-color)?\s*:[^;]*;?", "", root.get("style")))
    walk(root, {"size": 16.0, "marker": False}, (0, 0))
    if all(ink in (None, "none", "transparent") or _light(ink) for ink in inks):  # it was drawn for a dark page
        for e, what in white:
            _paint(e, what, "#222222")
    left, top, right, bottom = box[0], box[1], box[0] + box[2], box[1] + box[3]
    said, placed = [], []
    for by, x, line in lines:
        text = " ".join("".join(" " * (gap > 0) + words for _, _, words, gap, _ in line).split())
        said.extend([text] if text else [])
        if not text or by is None:
            continue
        runs = []
        for i, (e, near, words, gap, y) in enumerate(line):
            size, words = near["size"], words if i + 1 < len(line) else words.rstrip()
            width = size * sum(.32 if c in " .,:;'il|!()[]tfrj" else .82 if c in "mwMW%@" else .64 if c.isupper() else .53
                               for c in words)
            y += by[1] + (.3 * size if near.get("dominant-baseline") in ("middle", "central") else 0)
            runs.append((x + gap, y - .78 * size, x + gap + width, y + .24 * size, e, near))
            x += gap + width
        back = by[0] - (x - runs[0][0]) * {"middle": .5, "end": 1}.get(line[0][1].get("text-anchor", ""), 0)
        spot = [f(run[k] for run in runs) + (0 if k % 2 else back) for k, f in enumerate((min, min, max, max))]
        for start, over, end, under, e, near in runs:
            middle, up = (start + end) / 2 + back, (over + under) / 2
            on = next((a for a in reversed(shapes) if a[0] <= middle <= a[2] and a[1] <= up <= a[3]), None)
            if on is None or _light(on[4]):
                if _light(near.get("fill")):
                    _paint(e, "fill", "#222222")
                if on is None and not e.get("stroke"):  # a rim in the board's colour: readable where a line runs through
                    e.attrib |= {"paint-order": "stroke", "stroke": _PAPER, "stroke-width": "3", "stroke-linejoin": "round"}
        for other, words_there in placed:
            wide, high = min(spot[2], other[2]) - max(spot[0], other[0]), min(spot[3], other[3]) - max(spot[1], other[1])
            if wide > 4 and high > .3 * line[0][1]["size"] and text != words_there:  # (the same twice is a rim, by hand)
                s.report(f"the words “{text}” lie over “{words_there}”: move one of them")
        placed.append((spot, text))
        left, top = min(left, spot[0] - 4), min(top, spot[1] - 4)
        right, bottom = max(right, spot[2] + 4), max(bottom, spot[3] + 4)
    return [left, top, right - left, bottom - top], said, placed


# ---------------------------------------------------------------------------------------------- reading a block

_DRAWERS = {"taccount": _taccounts, "entry": _entries, "calc": _calc, "timeline": _timeline, "flow": _flow, "order": _order,
            "tree": _tree, "chart": _chart, "choices": _choices}


def kind_of(info: str) -> tuple[str, str, str]:
    """What a fence asks for: (kind, the name used for it, a title), from "calc Depreciation" or "T-account". Kind "" is
    code, or something not known here."""
    words = info.split()
    for n in (2, 1):  # "journal entry" before "journal"
        name = re.sub(r"[\W_]", "", "".join(words[:n])).lower()
        if len(words) >= n and name in KINDS:
            title = re.sub(r"^(?:title\s*[=:]\s*|[-–—:]\s*)", "", " ".join(words[n:])).strip("\"'“”{} ")
            return KINDS[name], " ".join(words[:n]).strip(":"), title
    return "", info, ""


_BY_FIELD = {"points": "timeline", "accounts": "taccount", "debits": "taccount", "entries": "entry", "steps": "flow",
             "q": "tree", "series": "chart", "labels": "chart", "options": "choices"}


def guess(data) -> str:
    """The kind a piece of data is for, where the fence only says json: by its "type", or by the fields it has."""
    if not isinstance(data, dict):
        return ""
    named = kind_of(str(data.get("type") or data.get("kind") or data.get("drawing") or ""))[0]
    if named:
        return named
    lines = data.get("lines")
    if isinstance(lines, list) and lines:
        return "entry" if all(isinstance(x, list) and len(x) == 3 and None in x for x in lines) else "calc"
    return next((kind for field, kind in _BY_FIELD.items() if field in data), "")


_SLIPS = ((r"[“”]", '"'), (r",(?=\s*[}\]])", ""),
          ("(?<=[\\[,:])(\\s*)(\\?+(?:\ue002\\d+\ue003)?)(?=\\s*[,}\\]])", r'\1"\2"'))


_TOO_DEEP = "it is nested too deeply"


def read_json(body: str) -> tuple[object, str]:
    """The data of a drawing and whatever is written after it. Slips a person reads past are read past here too: a comma too
    many, a bare ?, curly quotes, a line break inside a text, brackets never closed."""
    body = re.sub(r"\\u[eE]00[0-5]", "", body.strip())  # (written out like this, the marks of boxes would come back to life)

    def read(text: str) -> tuple[object, str]:
        try:
            data, end = json.JSONDecoder(strict=False).raw_decode(text)
        except json.JSONDecodeError:
            raise
        except (RecursionError, ValueError):
            raise BoardError(f"{_TOO_DEEP}, or has a number of thousands of digits") from None
        return data, text[end:].strip().removeprefix(";")

    try:
        return read(body)
    except json.JSONDecodeError as e:
        first = e
    mended = body
    for pattern, to in _SLIPS:
        mended = re.sub(pattern, to, mended)
        try:
            return read(mended)
        except json.JSONDecodeError:
            pass
    opened = []
    for m in re.finditer(r'"(?:[^"\\]|\\.)*"|[{}\[\]]', mended, re.S):
        if m[0] in "{[":
            opened.append("}" if m[0] == "{" else "]")
        elif m[0] in "}]" and opened:
            opened.pop()
    try:
        return read(mended.rstrip(", \n") + "".join(reversed(opened)))[0], ""
    except json.JSONDecodeError:
        raise BoardError(f"not valid JSON ({first.msg} at line {first.lineno}, column {first.colno})") from None


def _plain_lines(kind: str, body: str) -> list | None:
    """A drawing meant to be JSON but written as lines: steps, or "Dec 31: Year end" for the kinds made of pairs."""
    lines = [re.sub(r"^(?:[-*•]|\d{1,2}[.)])\s+", "", line.strip()) for line in body.splitlines() if line.strip()]
    if kind in ("flow", "order"):
        if len(lines) == 1:
            lines = [part.strip() for part in re.split(r"→|->|=>", lines[0]) if part.strip()]
        return lines
    if kind not in ("timeline", "calc", "chart") or len(lines) < 2:
        return None
    pairs = [[part.strip() for part in re.split(r"\s*\|\s*|\t+|:\s+", line.strip("| "), maxsplit=1)] for line in lines]
    return pairs if all(len(pair) == 2 for pair in pairs) else None


def draw_block(kind: str, name: str, title: str, body: str, s: Sheet) -> tuple[str, str]:
    """One drawing as HTML, and any words that stood after its data. A drawing that can't be drawn is reported to the tutor,
    and the learner sees its words, plainly."""
    number_of = s.kinds[kind] + 1
    s.what = kind if number_of == 1 else f"{kind} {number_of}"
    data, rest = None, ""
    try:
        if kind == "svg":
            return _svg(body, s, title), ""
        if kind == "formula" and not re.match(r"\s*\{\s*(?:[\"“']|\w+\s*:)", body):  # ({1, 2, 3} is a set)
            return _formula(body, s, title), ""
        if kind == "passage" and not body.lstrip().startswith("{"):
            return _passage(body, s, title), ""
        if body.lstrip().startswith(("{", "[")):
            data, rest = read_json(body)
        elif kind in ("choices", "answered"):
            data = _choice_lines(body)
        else:
            data = _plain_lines(kind, body)
            if data is None:
                raise BoardError("it should be JSON, as in the tool's description")
        if not _sayings(data):
            s.report("it is empty, so nothing is shown")
            return "", rest
        if kind in ("formula", "passage"):
            return _from_data(kind, data, s, title), rest
        if kind == "answered":
            return _choices(data, s, title, answered=True), rest
        if kind == "chart":
            return _chart(data, s, title, name), rest
        return _DRAWERS[kind](data, s, title), rest
    except Exception as e:  # noqa: BLE001 - whatever is wrong with one drawing, the rest of the board still shows
        # Data of the wrong shape (a number where a list belongs, say) surfaces as a TypeError or similar from deep inside a
        # drawing; the tutor gets the same kind of note either way and can fix it.
        why = str(e) if isinstance(e, BoardError) else _TOO_DEEP if isinstance(e, RecursionError) else (
            f"its data isn't in the expected form ({type(e).__name__}: {e})")
        s.report("not drawn: " + why)
        s.failed = True
        return undrawn(body if data is None and kind in ("choices", "answered", "formula", "passage") else data, s), rest
    finally:
        s.what = ""


def _from_data(kind: str, data: dict, s: Sheet, title: str) -> str:
    """A formula or a passage that came as JSON instead of as lines."""
    f = s.fields(data)
    lines = f.take("lines", "formula", "formulas", "text", "passage", default=[])
    lines = [str(x) for x in lines] if isinstance(lines, list) else str(lines).splitlines()
    title = f.take("source", *TITLE, default=title)
    start = f.take("start", "firstline", "from")
    f.done()
    if start is not None and lines:
        lines[0] = f"{start} {lines[0]}"
    return (_formula if kind == "formula" else _passage)("\n".join(lines), s, title)


# Fields that say how to draw, and hold no words to read.
_SETTINGS = {"type", "kind", "style", "prefix", "suffix", "direction", "mark", "bars", "scale", "numbered"}


def _sayings(data) -> list[str]:
    """The words and figures in a drawing's data, a line for each of its innermost lists."""
    if isinstance(data, dict):
        data = [v for k, v in data.items() if k not in _SETTINGS]
    if not isinstance(data, list):
        return [] if data is None or isinstance(data, bool) else [str(data)]
    alone = [x for x in data if not isinstance(x, (list, dict, bool)) and x is not None and str(x).strip()]
    lines = [" – ".join(str(x) for x in alone)] if alone else []
    return lines + [line for x in data if isinstance(x, (list, dict)) for line in _sayings(x)]


def undrawn(data, s: Sheet) -> str:
    """What the learner sees where a drawing couldn't be drawn: what it says, without the drawing."""
    try:
        lines = data.splitlines() if isinstance(data, str) else _sayings(data)
    except RecursionError:
        lines = []
    said = "".join(f"<li>{s.words(line)}</li>" for line in lines[:30] if line.strip())
    return f'<div class="viz undrawn"><p>This drawing didn\'t come out.</p>{f"<ul>{said}</ul>" if said else ""}</div>'
