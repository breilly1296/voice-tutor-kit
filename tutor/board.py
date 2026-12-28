"""The whiteboard: markdown, plus drawings the tutor describes in small fenced blocks (drawings.py).

    draw(content)            a finished board: its HTML, what couldn't be drawn, and the boxes the learner can fill in
    draft(content)           a board still being written: every whole line so far
    append(content, more)    the source of a board with an addition below it
    change(content, pairs)   the source of a board with parts of it replaced, for draw(new, was=content) to show
    GUIDE                    how the tutor is told to write all this

A board is built here only from escaped text, so the browser never receives markup the model wrote.
"""

from __future__ import annotations

import difflib
import json
import re
import textwrap
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

import markdown as md
from markdown.extensions import Extension
from markdown.inlinepatterns import InlineProcessor, SimpleTagInlineProcessor, SubstituteTagInlineProcessor
from markdown.treeprocessors import Treeprocessor

from .drawings import (CALLOUTS, POWER, TOKEN, BoardError, Quoted, Sheet, attrs, draw_block, esc, guess, kind_of, plain,
                       read_json, undrawn)


# How the tutor is told to write all this: the description of its show_on_board tool.
GUIDE = """\
Write on the whiteboard beside the conversation what is better seen than heard: problem text, numbers, working, a \
quoted line, a picture. Few words: your voice explains. Let one board grow while the subject is the same: mode \
"change" edits it, "append" adds below, "replace" (default) starts afresh. "changes" is a list of [old, new], old \
copied from what you wrote, or "?2" for box 2: fill in an answer, add the next step, correct a figure. What is new \
lights up.

When the question is what something looks like, where it is, when it happens or how it moves, draw that; sentences \
in boxes are no picture. Never show the answer on a board that asks for it.

Content is markdown: headings, **bold**, lists, tables, > quotes, ==highlight==, ~~struck out~~, line breaks kept. \
A "?" standing alone, in text, a table or a drawing, is a box the learner fills in by voice or typing; \
?[asset|liability|equity] is one to pick from. A drawing is a fenced code block opened with its kind and, if you \
like, a title. It holds JSON, or lines where it says so:
- timeline: {"points":[["Mar 3","Sow"],["Mar 24","Thin out","a note"],{"at":"May \
12","label":"Harvest","mark":true}],"spans":[{"from":"Mar 24","to":"May 12","label":"Growing"}]}. To scale \
when the points are dates, times or numbers, so also the number line; "arrow":true on a span shows a move.
- chart: {"type":"bar","labels":["Y1","Y2"],"series":[{"name":"Income","values":[95,"?"]}],"prefix":"$"}, or "line".
- flow: {"steps":["Order",{"title":"Check","detail":"count them","mark":true}]}, only for steps in order; \
"direction":"across" for a few short ones, "numbered":false for causes.
- tree: {"q":"Paid yet?","yes":"Expense","no":{"q":"Used up?","yes":"Accrue it","no":"Wait"}}; other answers: \
"branches":[{"label":"...","then":...}].
- order, lines: steps in the right order; the learner sees them shuffled and orders them.
- formula, lines: Quick ratio = (Cash + Receivables) / Current liabilities. Real fractions; ~~x~~ cancels a term, \
// starts a remark.
- calc: {"lines":[["Cost",900],["Less: used up",-300,"","a third"],["Left",600,"total"]]}. "bars":true draws what \
each line adds or takes.
- taccount: {"accounts":[{"name":"Cash","debits":[["Sales",500]],"credits":[["Rent",200]]}]}. The balance is worked \
out; "balance":"?" asks for it.
- entry: {"date":"Jan 5","lines":[["Cash",500,null],["Sales",null,500]],"memo":"why"}; "entries":[...] for several.
- passage, lines: a text exactly as printed, its source as the title. Start with the first line's number to number \
them; // starts a note beside a line.
- choices, lines: "A. text". Tapping one answers, so only for a question they are answering now. answered: the \
same, only shown, with [picked] and [correct] after those lines.
- rule, key, tip, trap, note, example: a coloured box holding markdown or a drawing.
- svg: one <svg> with a viewBox about 400 wide and a <title>, for what something looks like or where it is. Dark ink, \
no background, words 16 or larger."""
CLUB_GUIDE = re.sub(r"(?m)^- (?:taccount|entry): .*\n", "", GUIDE)  # a book club keeps no books


@dataclass
class Drawn:
    html: str
    problems: list[str] = field(default_factory=list)  # what couldn't be drawn or was left out, in words for the tutor
    boxes: list[dict] = field(default_factory=list)    # {"n", "label", "options" (None: to type in)}, as they stand
    failed: bool = False                               # whether a drawing is missing altogether
    quoted: list[Quoted] = field(default_factory=list)  # the texts quoted on it, for checking against the materials
    beside: list[tuple[str, str]] = field(default_factory=list)  # the rules that stand beside an open question (Sheet.rules)
    words: int = 0                                     # how many it has, but for a problem's own text (see _count_words)


def draw(content: str, *, first_box: int = 1, was: str = "") -> Drawn:
    """A board as HTML. first_box: the number of its first box, for an addition to a board that has some already. was: the
    board before a change. What is new carries a mark then (data-new), and a box that was there before says which number it
    had (data-was), so that the page can keep what the learner typed into it."""
    s, content, was = Sheet(), _source(content), _source(was)
    before = _numbers_before(was, content, first_box) if was else None
    out, boxes = _boxes_in_place(_blocks(content, s), s, first_box, before)
    if was:
        out = _mark_new(out, draw(was).html)
    return Drawn(out, s.problems, boxes, s.failed, s.quoted, s.rules if boxes or s.choosing else [], _count_words(out))


def _count_words(drawn: str) -> int:
    """How many words a board has, without those that can be a problem's own text and have to stand there whole: passages,
    quotations, tables, and answer choices with the question above them (as far up as the last line across)."""
    drawn = re.sub(r'<(table|blockquote)\b.*?</\1>|<span class="sr-only">.*?</span>', " ", drawn, flags=re.S)
    *asked, rest = re.split(r'<figure class="viz choices.*?</figure>', drawn, flags=re.S)
    text = re.sub(r"<[^>]*>", " ", " ".join([*(part.rpartition("<hr")[0] for part in asked), rest]))
    return sum(any(map(str.isalpha, word)) for word in text.split())


def render(text: str) -> tuple[str, list[str]]:
    board = draw(text)
    return board.html, board.problems


def render_html(text: str) -> str:
    return draw(text).html


# ---------------------------------------------------------------------------------------------- a board being written

_SAID = {"taccount": "T-accounts", "entry": "a journal entry", "calc": "the working", "timeline": "a timeline",
         "flow": "the steps", "tree": "a decision tree", "chart": "a chart", "choices": "the choices",
         "answered": "the choices", "order": "steps to put in order", "svg": "a picture"}
_PENDING = "drafting\ue005"  # the kind of a block that stands for a drawing still on its way: no tutor can write it


def draft(content: str, *, first_box: int = 1) -> str:
    """A board part-way through being written, as HTML: every whole line so far, and a placeholder where a drawing is still
    on its way (half of its data can't be drawn). What is finished comes out the same in every draft."""
    lines = _source(content).split("\n")
    opened: list[tuple[int, str, str]] = []
    for i, line in enumerate(lines):
        _follow(opened, line, i)
    start, _, kind = opened[-1] if opened else (0, "", "")
    if kind in _SAID:
        lines[start:] = [f"```{_PENDING}{kind}", "```"]
    elif kind in ("formula", "passage") and not any(line.strip() for line in lines[start + 1:]):
        del lines[start:]  # these are shown line by line, and there is none yet
    elif not opened or kind in CALLOUTS:
        # A table is only a table once the line under its headings is there: until then it would show as bars.
        while lines and not lines[-1].strip():
            lines.pop()
        if lines and lines[-1].lstrip().startswith("|") and not (len(lines) > 1 and lines[-2].lstrip().startswith("|")):
            lines.pop()
    s = Sheet()
    return _boxes_in_place(_blocks("\n".join(lines), s), s, first_box)[0]


# ---------------------------------------------------------------------------------------------- changing a board

def append(content: str, more: str) -> str:
    """The board's source with more below it, and the rule between them that the page draws between two parts. A block that
    was never closed ends there, or it would take in what follows."""
    more = _source(more)
    if not content.strip():
        return more
    lines = _source(content).rstrip().split("\n")
    opened: list[tuple[int, str, str]] = []
    for i, line in enumerate(lines):
        _follow(opened, line, i)
    rule = [] if more.lstrip().startswith("---") else ["---", ""]
    return "\n".join([*lines, *(marks for _, marks, _ in reversed(opened)), "", *rule, more])


def change(content: str, changes: list) -> tuple[str, list[str]]:
    """The board's source with [old, new] pairs replaced, and what couldn't be, in words for the tutor.

    An old text is copied from the board, or is "?2" for the box numbered 2. All are looked up on the board as it was
    before any was replaced, so the numbers are the ones the learner sees. Those that are found are replaced even if others
    aren't."""
    content, problems, spots = _source(content), [], []
    boxes = None
    for pair in _as_list(changes) or [None]:
        if isinstance(pair, dict):
            pair = [pair.get("old"), pair.get("new")]
        if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not str(pair[0] or "").strip():
            problems.append("changes is a list of pairs, [[old text, new text], ...]")
            continue
        old, new = (_unmarked(str("" if x is None else x)) for x in pair)
        if m := re.fullmatch(r"\s*\?\s*(\d*)\s*", old):
            boxes = _box_places(content) if boxes is None else boxes
            n = int(m[1] or 1)
            if not m[1] and len(boxes) > 1:
                problems.append(f"the board has {len(boxes)} boxes: say which, as in ?2")
            elif not 1 <= n <= len(boxes):
                problems.append(f"there is no box {n}: the board has {len(boxes) or 'none'}")
            elif isinstance(boxes[n - 1], str):
                problems.append(f"box {n} ({boxes[n - 1]}) isn't a ? in what you wrote: change the words of its block")
            else:
                spots.append((*_fill(content, *boxes[n - 1], new), old))
            continue
        at = [(m.start(), m.end()) for m in re.finditer(re.escape(old), content)]
        if not at:  # the same words, with other spaces or stars between them
            loose = r"[*\s]+".join(map(re.escape, re.split(r"[*\s]+", old.strip(" *\n"))))
            at = [(m.start(), m.end()) for m in re.finditer(rf"\**{loose}\**", content) if m[0].count("**") % 2 == 0]
        if len(at) == 1:
            spots.append((*at[0], new, old))
        elif at:
            problems.append(f"“{_short(old)}” is on the board {len(at)} times: copy more of what stands round it")
        else:
            near = _nearest(old, content)
            problems.append(f"“{_short(old)}” is not on the board" + (f"; the nearest line is: {near}" if near else ""))
    end = len(content) + 1
    for start, stop, new, old in sorted(spots, reverse=True):
        if stop > end:
            problems.append(f"“{_short(old)}” was not replaced, because another change takes in the same place")
            continue
        content, end = content[:start] + new + content[stop:], start
    return content, problems


def _as_list(changes) -> list:
    """The changes, also where a single one has no list round it, or where they come as text or as {old: new}."""
    if isinstance(changes, str):
        try:
            changes = read_json(changes)[0]
        except BoardError:
            return []
    if isinstance(changes, dict):
        return [changes] if "old" in changes else list(changes.items())
    if not isinstance(changes, list):
        return []
    return [changes] if len(changes) == 2 and all(isinstance(x, str) for x in changes) else changes


def _short(text: str) -> str:
    return text if len(text) <= 80 else text[:77] + "..."


def _nearest(old: str, content: str) -> str:
    """The line that has most of this text in it, for the tutor to copy from."""
    def shared(line: str) -> int:
        same = difflib.SequenceMatcher(None, old, line, autojunk=False).get_matching_blocks()
        return sum(m.size for m in same if m.size > 2)

    line = max((line.strip() for line in content.splitlines()), key=shared, default="")
    return line if shared(line) > len(old) / 2 else ""


def _box_places(content: str) -> list[tuple[int, int, bool] | str]:
    """Where each box of a board stands in its source, in the order of their numbers, and whether that is inside JSON; or its
    name, if it isn't written as a "?" there (those of steps to put in order)."""
    marks = list(re.finditer(r"\?+|_{3,}", content))
    tagged, last = [], 0
    for i, m in enumerate(marks):
        tagged += [content[last:m.end()], f"\ue002{i}\ue003"]
        last = m.end()
    s = Sheet()
    out = _blocks("".join(tagged) + content[last:], s)
    places = []
    for m in TOKEN.finditer(re.sub(r"<[^>]*>", "", out)):
        box = s.boxes[int(m[1])]
        if box.tag is None:
            places.append(box.label)
            continue
        start, end = marks[box.tag].span()
        if pick := re.compile(r"\[[^\[\]\n]*\|[^\[\]\n]*\]").match(content, end):
            end = pick.end()
        # In JSON: the last fence above it is followed by { or [ (which a closing one never is).
        _, fence, body = ("\n" + content[:start]).rpartition("\n```")
        places.append((start, end, bool(fence) and re.match(r"[^\n]*\n\s*[{\[]", body) is not None))
    return places


def _numbers_before(was: str, content: str, first: int) -> dict[int, int]:
    """For each box of a changed board that was on it before the change: the number it has now, and the one it had."""
    def key(place):
        return place if isinstance(place, str) else place[0]

    words = [[(m.start(), m[0]) for m in re.finditer(r"\?+|_{3,}|[^\s?_]+|_", text)] for text in (was, content)]
    same = difflib.SequenceMatcher(None, *([word for _, word in side] for side in words), autojunk=False)
    moved = {words[1][j + k][0]: words[0][i + k][0] for i, j, size in same.get_matching_blocks() for k in range(size)}
    old = {key(place): n for n, place in enumerate(_box_places(was), first)}
    now = [(n, key(place)) for n, place in enumerate(_box_places(content), first)]
    return {n: old[at] for n, k in now if (at := moved.get(k, k if isinstance(k, str) else None)) in old}


def _fill(content: str, start: int, end: int, in_json: bool, new: str) -> tuple[int, int, str]:
    """The place of a box and what goes there, without a second $ or % beside the one the board has already."""
    new = new.strip()
    if new[:1] in tuple("$£€¥") and content[:start].rstrip()[-1:] == new[:1]:
        new = new[1:].lstrip()
    if new.endswith("%") and content[end:].lstrip()[:1] == "%":
        new = new[:-1].rstrip()
    if not in_json:
        return start, end, new
    if content[start - 1] == content[end:end + 1] == '"' and re.fullmatch(r"-?[1-9]\d*(?:\.\d+)?", new):
        return start - 1, end + 1, new  # "?" becomes 600 and not "600", so that it is written like the figures beside it
    return start, end, json.dumps(new, ensure_ascii=False)[1:-1]


# ---------------------------------------------------------------------------------------------- what is new

_HTML = re.compile(r"<(?P<end>/?)(?P<tag>\w+)(?P<attrs>[^>]*)>|[^<]+")
_PIECE = re.compile(r"^(?:td|th|li|p|h[1-6]|img|figcaption|button)\b"
                    r'|class="(?:fm-line|ch-col|ch-row|tr-q|ta-bal|ta-name|choice|co-h)\b')
_VOID = {"br", "hr", "img", "input", "path", "wbr"}


def _pieces(out: str) -> list[list]:
    """The smallest parts of a board that a change shows in (a cell, a point, a line of a formula), each as [where its tag
    ends, what it says]. What stands in a part of a part (a list in a list) belongs to the inner one."""
    pieces, opened = [], []  # opened: the tags we are inside of, each with its piece, or that of the tag round it
    for m in _HTML.finditer(out):
        inside = opened[-1][1] if opened else None
        if not m["tag"]:
            said = m[0]
        elif m["end"]:
            opened.pop()
            continue
        else:
            named = re.search(r' (?:name|data-tip|src)="([^"]*)"', m["attrs"])  # a box, a chart's column, a picture
            said = re.sub(r" \(\d of \d\)$", "", named[1]) if named else ""
            if _PIECE.search(m["tag"] + m["attrs"]):
                inside = [m.end() - 1, ""]
                pieces.append(inside)
            if m["tag"] not in _VOID:
                opened.append((m["tag"], inside))
        if inside:
            inside[1] += said
    return pieces


def _mark_new(out: str, was: str) -> str:
    """The board with data-new on every part that wasn't there before; or as it is, if most of the old board is gone: most
    of its parts and, as a short board may be a single one, most of its words."""
    def compared(a: list[str], b: list[str]) -> tuple[difflib.SequenceMatcher, bool]:
        same = difflib.SequenceMatcher(None, a, b, autojunk=False)
        return same, sum(block.size for block in same.get_matching_blocks()) < len(a) / 2

    old, new = [said for _, said in _pieces(was)], _pieces(out)
    same, gone = compared(old, [said for _, said in new])
    if gone and compared(" ".join(old).split(), " ".join(said for _, said in new).split())[1]:
        return out
    fresh = [new[j] for op, _, _, start, end in same.get_opcodes() if op != "equal" for j in range(start, end)]
    for at, said in reversed(fresh):
        if said.strip():
            out = f"{out[:at]} data-new{out[at:]}"
    return out


# ---------------------------------------------------------------------------------------------- blocks

_FENCE = re.compile(r"[ \t]*(?P<marks>`{3,}|~{3,})[ \t]*(?P<info>[^`\n]*)")
# $$a = b$$ on a line of its own: a formula; and what is LaTeX among words
_TEX_LINE = re.compile(r"\s*(?:\$\$.+\$\$|\\\[.+\\\]|\$(?:\\\$|[^$])*\\[a-z](?:\\\$|[^$])*\$)\s*")
_TEX_WORDS = re.compile(r"\\(?:frac|sqrt|times|text|cdot)\b|(?<![\w$`])\$[A-Za-z\\][^$\n]*\$(?!\w)|\\\(.+?\\\)")
_FOREIGN = {"mermaid", "dot", "graphviz", "plantuml", "vega", "tikz"}  # languages for drawings this board doesn't speak
_CODE = {"", "json", "js", "javascript", "python", "py", "yaml"}       # a list or an object under one of these is code


def _unmarked(content: str) -> str:
    """The tutor's text without the private-use characters that mark boxes and indents here, with a blank that was written
    \\_\\_\\_ as one, and without the ids by which it knows the ideas in the notebook, "(idea-2)". (Those on the review list
    stay: an (r1) can as well be the first of two interest rates.)"""
    text = re.sub("[\x00-\x08\x0b-\x1f\ue000-\ue005]", "", (content or "").replace("\r\n", "\n"))
    text = re.sub(r"(?<![ \t])[ \t]*[(\[]idea-\d+(?:(?:, ?|,? and )idea-\d+)*[)\]]", "", text)
    return re.sub(r"(?<![\w\\])(?:\\_){3,}(?![\w\\])", lambda m: m[0].replace("\\", ""), text)


def _source(content: str) -> str:
    """A whole board as the tutor wrote it, unmarked, and with a fence round a picture that was written without one."""
    text = _unmarked(content)
    if "<svg" not in text:
        return text
    opened: list[tuple[int, str, str]] = []
    out, bare = [], False
    for i, line in enumerate(text.split("\n")):
        _follow(opened, line, i)
        if not bare and re.match(r"\s*<svg(?:\s+[\w:-]+\s*=|\s*$)", line) and (not opened or opened[-1][2] in CALLOUTS):
            out.append("```svg")
            bare = True
        out.append(line)
        if bare and "</svg>" in line:
            out.append("```")
            bare = False
    return "\n".join(out)


def title(text) -> str:
    """A board's title as it is shown; "" for what isn't one."""
    return _unmarked(text).strip() if isinstance(text, str) else ""


def _follow(opened: list[tuple[int, str, str]], line: str, i: int) -> None:
    """Keeps the list of blocks that are open, innermost last, as (line, marks, kind), up to date with line `i`. A coloured
    box may hold other blocks. Any other drawing that was never closed ends where the next block begins."""
    m = _FENCE.fullmatch(line)
    if not m:
        return
    kind = _PENDING if m["info"].startswith(_PENDING) else kind_of(m["info"])[0]
    if opened and not m["info"].strip() and m["marks"].startswith(opened[-1][1]):
        opened.pop()
        return
    if opened and opened[-1][2] not in CALLOUTS:
        if not kind or not opened[-1][2]:
            return  # a line of code that happens to look like a fence
        opened.pop()
    opened.append((i, m["marks"], kind))


def _blocks(text: str, s: Sheet, depth: int = 0) -> str:
    """Markdown with drawings between, as HTML in which the boxes are still tokens. depth: the coloured boxes round it."""
    lines, words, out, i = text.split("\n"), [], [], 0

    def say() -> None:
        if any(line.strip() for line in words):
            out.append(_markdown("\n".join(words), s))
        words.clear()

    while i < len(lines):
        fence = _FENCE.fullmatch(lines[i])
        if not fence and not _TEX_LINE.fullmatch(lines[i]):
            words.append(lines[i])
            i += 1
            continue
        say()
        if not fence:
            out.append(draw_block("formula", "", "", lines[i], s)[0])
            i += 1
            continue
        opened: list[tuple[int, str, str]] = []
        start, end = i, len(lines)
        for i in range(start, len(lines)):
            _follow(opened, lines[i], i)
            if not opened or opened[0][0] != start:
                end = i
                break
        i = end if opened else end + 1
        drawn, rest = _block(fence["info"].strip(), textwrap.dedent("\n".join(lines[start + 1:end])), s, depth)
        out.append(drawn)
        if rest:
            words += [rest, ""]
    say()
    return "\n".join(out)


def _block(info: str, body: str, s: Sheet, depth: int) -> tuple[str, str]:
    """One fenced block as HTML, and any words that stood after its data."""
    if info.startswith(_PENDING):
        return f'<div class="viz drafting">Drawing {_SAID[info.removeprefix(_PENDING)]}…</div>', ""
    kind, name, title = kind_of(info)
    if kind in CALLOUTS:
        s.kinds[kind] += 1
        if not title:  # ```definition and ```hint keep their own word for a heading
            word = re.sub(r"[\W_]+", " ", name).strip()
            usual = word.replace(" ", "").lower() in (kind, "keypoint", "watchout", "examtrap")
            title = CALLOUTS[kind] if usual else word.capitalize()
        asked = len(s.boxes) + s.choosing
        inside = _blocks(body, s, depth + 1) if depth < 3 else _markdown(body, s)
        asks = len(s.boxes) + s.choosing > asked or re.search(r"\?\W*$", body)
        if kind in ("rule", "key", "tip", "trap") and name.lower() != "hint" and not asks:
            s.rules.append((kind, body))
        head = f'<div class="co-h">{s.words(title)}</div>'
        return f'<div class="viz callout {kind}" data-key="{kind}-{s.kinds[kind]}" role="note">{head}{inside}</div>', ""
    word = info.split()[0].lower() if info else ""
    if not kind and body.lstrip().startswith(("{", "[")):
        try:
            data = read_json(body)[0]
        except BoardError:
            data = None
        kind = guess(data)
        if not kind and data is not None and word not in _CODE:
            s.report(f"“{word}” is not a kind of drawing here, so only its words are shown")
            s.failed = True
            return undrawn(data, s), ""
    if kind:
        return draw_block(kind, name, title, body, s)
    if word in _FOREIGN:
        s.report(f"{word} can't be drawn here: use one of the board's own drawings")
        s.failed = True
        in_boxes = re.findall(r"[\[({|\"]([^\[\](){}|\"\n]+)[\])}|\"]", body)
        return undrawn("\n".join(in_boxes), s), ""
    return f"<pre><code>{esc(body)}</code></pre>", ""


def _boxes_in_place(out: str, s: Sheet, first: int, before: dict[int, int] | None = None) -> tuple[str, list[dict]]:
    """Every box as an input with its number and name, numbered as they stand on the board; and the list of them. before: the
    numbers they had on the board this one was changed from."""
    boxes: list[dict] = []

    def put(m: re.Match) -> str:
        if m[0][0] == "<":
            return TOKEN.sub("?", m[0])  # inside a tag (the name of something) it is only a question mark
        if m[1] is None:
            return f'<span class="{"yes" if m[0] in "✓✔" else "no"}">{m[0]}</span>'
        b, n = s.boxes[int(m[1])], first + len(boxes)
        boxes.append({"n": n, "label": b.label, "options": b.options})
        named = attrs(data_box=n, data_was=(before or {}).get(n), name=b.label,
                      aria_label=f"Box {n}: {b.label}" if b.label else f"Box {n}")
        if b.options:
            options = "".join(f"<option>{esc(option)}</option>" for option in b.options)
            look, entry = "box choose", f'<select class="blank"{named}><option value="">Pick one</option>{options}</select>'
        else:
            look = "box wide" if b.wide else "box"
            entry = f'<input class="blank"{named} autocomplete="off" spellcheck="false">'
        return f'<span class="{look}" data-n="{n}">{entry}</span>'

    return re.sub("<[^>]*>|\ue000(\\d+)\ue001|[✓✔✗✘]", put, out), boxes


# ---------------------------------------------------------------------------------------------- markdown

_ITEM = re.compile(r"( *)([-*•]|\d{1,2}[.)])\s+(?=\S)")
_RULE = re.compile(r"(?:-\s*){3,}|(?:\*\s*){3,}|={3,}")
_DIVIDER = re.compile(r"\|?(?:\s*:?-+:?\s*\|)*\s*:?-+:?\s*\|?")  # | --- | ---: |
_CELL = re.compile("\\\\.|`[^`]*`|\\?(?:\ue002\\d+\ue003)?\\[[^\\[\\]]*\\]|\\([^()\\s|]+\\|[^()\\s|]+\\)|.")
_LINK_SCHEMES = {"http", "https", "mailto"}


def _markdown(text: str, s: Sheet) -> str:
    if _TEX_WORDS.search(text):
        s.report("LaTeX isn't read among words: put the formula in a formula block, in plain words")
    text = re.sub(r"(?m)^((?:[ \t]*>){3})[ \t>]+", r"\1 ", text)  # a quotation in a quotation in a quotation is deep enough
    out = md.markdown(_tidy(text, s), extensions=["tables", "sane_lists", "nl2br", _BoardMarkdown()])
    # Each table scrolls in a box of its own, so that a wide one doesn't take the words round it along. (All text is
    # escaped: a <table> here is the real thing.)
    out = out.replace("<table>", '<div class="scroll"><table>').replace("</table>", "</table></div>")
    return out.replace("\ue004", "&emsp;")


def _quotation(text: str) -> Quoted:
    """What stands after a ">", read as a quotation: its lines, without those of a list or a table; and where they are from,
    if the last one says so ("— The Ferryman, line 12") or ends by saying it ("(line 12)")."""
    lines = [plain(x) for x in text.split("\n") if x.strip() and not re.match(r"\s*(?:[-*+]\s|\d+[.)]\s|#+\s|[|>])", x)]
    m = re.match(r"(|.*\s)(?:(?:[—–]|--?(?=\s))\s*([^—–]+)|\(([^()]+)\))$", lines[-1]) if lines else None
    if not m:
        return Quoted(lines, passage=False)
    said, source = m[1].strip(), m[2] or m[3]
    named = not said or re.search(r"\d", source) or source.lstrip("\"“‘'")[:1].isupper()  # (or it is a part of the line)
    return Quoted([*lines[:-1], said], source if named else "", passage=False)


def _tidy(text: str, s: Sheet) -> str:
    """The same markdown as Python-Markdown wants it, read the way a person reads it: a table or a list may stand straight
    under a line of words, two spaces nest a list, --- under words is a rule and not a heading, a line keeps its indent. And
    every "?" that stands on its own becomes a box."""
    text = re.sub(r"(?m)^(\s*(?:(?:[-*+]|\d+[.)])\s+)?)#(?=\s+of\s)", r"\1\\#", text)  # (# of units sold is no heading)
    lines, out, i = text.expandtabs(4).split("\n"), [], 0
    levels: list[tuple[int, bool]] = []  # the lists the line is in: (indent, whether it is numbered)
    above = ""                           # the words before, which name a box that has a line to itself
    sums = False                         # these lines are + and = under each other, so a - is a minus and not a bullet
    more = False                         # these lines are a second paragraph of an item, which would take in the next one

    def apart() -> None:
        if out and out[-1].strip():
            out.append("")

    def asked(said: str, by_itself: bool = True) -> str:
        """A line with its boxes. One that no word names goes by the line itself (3 × 4 = ?), or, if the line says nothing
        else, by what is above it."""
        own = by_itself and re.search(r"\w", re.sub(r"\?(?:\[[^\]]*\])?|__+", "", said))
        return s.ask(said, otherwise=plain(said) if own else above, wide=True)

    while i < len(lines):
        line, said = lines[i], lines[i].strip()
        fresh = not out or not out[-1].strip()
        if not said:
            out.append("")
            i += 1
            continue
        if fresh:
            run = lines[i:next((k for k in range(i, len(lines)) if not lines[k].strip()), len(lines))]
            sums = any(re.match(r"\s*[+=×÷]\s", x) for x in run)
        rows = _table_size(lines, i)
        if rows or said.startswith(">") or _RULE.fullmatch(said):
            apart()
            levels = []
            if rows:
                out += _table(lines[i:i + rows], s)
            elif said.startswith(">"):
                rows = next((k for k in range(i, len(lines)) if lines[k].lstrip()[:1] != ">"), len(lines)) - i
                quoted, boxes = "\n".join(re.sub(r"^\s*> ?", "", x) for x in lines[i:i + rows]), len(s.boxes)
                out += ["> " + x for x in _tidy(quoted, s).split("\n")]
                if len(s.boxes) == boxes:  # (with a gap in it to fill, it isn't as it is printed)
                    s.quoted.append(_quotation(quoted))
            else:
                rows = 1
                out.append("---")
            out.append("")
            i += rows
            continue
        i += 1
        if m := re.match(r"(#{1,6})\s+(?=\S)|(#{2,6})(?=[^\W\d_])", said):  # (#1 in a race is no heading)
            apart()
            above, levels = plain(said[m.end():]), []
            out += [f"{m[1] or m[2]} {s.ask(said[m.end():])}", ""]
            continue
        indent = len(line) - len(line.lstrip())
        if (m := _ITEM.match(line)) and not (sums and not m[2][0].isdigit()):
            if more:
                apart()
                more = False
            _nest(levels, indent, m[2][0].isdigit(), out, apart)
            words = re.sub(r"^\[([ xX])\]\s", lambda b: "☐ " if b[1] == " " else "☑ ", line[m.end():].strip())
            mark = m[2][:-1] + "." if m[2][0].isdigit() else "-"
            out.append("    " * (len(levels) - 1) + f"{mark} {asked(words)}")
            continue
        if levels and indent < 2:  # words back at the margin after a list are a new paragraph
            apart()
            levels = []
        more = bool(levels) and (fresh or more)
        start = "    " * len(levels) if levels else "\ue004" * min(indent // 2, 20)
        said = re.sub(r"^([-*+#])(?=\s|#*\S)", r"\\\1", said) if re.match(r"[-*+]\s|#", said) else said
        goes_on = re.match(r"\\?[=+×÷−-]", said)  # "= 200 × 5%" is still about what is above it
        above = above.split(" = ")[0] if goes_on else above
        out.append(start + asked(re.sub(r"(?<=\d)\*(?=\d)", r"\\*", said), not goes_on))
        above = above if goes_on else plain(said)
    return "\n".join(out)


def _nest(levels: list[tuple[int, bool]], indent: int, numbered: bool, out: list[str], apart) -> None:
    """Brings `levels` to where an item with this indent belongs. Bullets under a numbered item are its own, indented or
    not."""
    if not levels:
        apart()
    while len(levels) > 1 and indent <= levels[-1][0] - 2:
        levels.pop()
    if not levels or indent >= levels[-1][0] + 2:
        levels.append((indent, numbered))
    elif levels[-1][1] != numbered:
        same = [k for k, (at, kind) in enumerate(levels) if kind == numbered and abs(at - indent) < 2]
        if same:
            del levels[same[-1] + 1:]
        elif numbered:  # a numbered list after bullets, at the same depth
            apart()
            levels[-1] = (indent, True)
        else:
            levels.append((indent, False))


def _table_size(lines: list[str], i: int) -> int:
    """How many lines from this one on are a table: headings over a divider, or two rows or more with a bar at both ends."""
    below = lines[i + 1].strip() if i + 1 < len(lines) else ""
    if "|" in lines[i] and "|" in below + lines[i][:1] and "-" in below and _DIVIDER.fullmatch(below):
        return next((k for k in range(i + 2, len(lines)) if "|" not in lines[k]), len(lines)) - i
    barred = next((k for k in range(i, len(lines)) if not re.fullmatch(r"\|.*\|", lines[k].strip())), len(lines)) - i
    return barred if barred > 1 else 0


def _table(rows: list[str], s: Sheet) -> list[str]:
    """A table with as many headings as its longest row has cells (none is lost), and its boxes named by row and column."""
    cells = [_cells(row) for row in rows]
    divider = cells.pop(1) if _DIVIDER.fullmatch(rows[1].strip()) else []
    width = max(map(len, cells))
    head, *body = [row + [""] * (width - len(row)) for row in cells]
    head = [s.ask(h, otherwise=f"heading of column {k}") for k, h in enumerate(head, 1)]
    names = [plain(h) for h in head]
    out = [head, [d if _DIVIDER.fullmatch(d) else "---" for d in divider + ["---"] * (width - len(divider))]]
    for row in body:
        first = plain(row[0])
        known = [", ".join(x for x in (first if k else "", name) if x and x != "?") or first for k, name in enumerate(names)]
        out.append([s.ask(cell, name) for cell, name in zip(row, known)])
    # A bar that belongs to a cell is written \|, but in code just as it is.
    out = [[re.sub(r"(`[^`]*`)|(?<!\\)\|", lambda m: m[1].replace("\\|", "|") if m[1] else "\\|", cell) for cell in row]
           for row in out]
    return ["| " + " | ".join(row) + " |" for row in out]


def _cells(row: str) -> list[str]:
    """A table's row cut at its bars, but not at one in code, in ?[this|that], in P(A|B), or behind a backslash."""
    cells = [""]
    for m in _CELL.finditer(row.strip()):
        if m[0] == "|":
            cells.append("")
        else:
            cells[-1] += m[0]
    cells = [c.strip() for c in cells]
    return cells[not cells[0]:len(cells) - (len(cells) > 1 and not cells[-1])]


class _SafeLinks(Treeprocessor):
    """Links may only lead to ordinary web pages, and pictures from elsewhere are not loaded.

    Board content can echo text from an uploaded file, so it is treated as untrusted: a link that runs
    script when clicked is reduced to its text, and an image address (which the browser would fetch at once,
    telling some other server whatever was put in the address) is replaced by its description.
    """

    def run(self, root):
        for parent in list(root.iter()):
            for i, child in enumerate(list(parent)):
                if child.tag == "a":
                    # Browsers ignore spaces and control characters inside the scheme ("java\nscript:").
                    href = re.sub(r"[\x00-\x20\x7f]", "", child.get("href") or "")
                    scheme = re.match(r"([A-Za-z][A-Za-z0-9+.\-]*):", href)
                    if scheme and scheme.group(1).lower() in _LINK_SCHEMES:
                        child.set("href", href)
                        child.set("target", "_blank")
                        child.set("rel", "noopener noreferrer")
                    else:
                        child.attrib.clear()
                        child.tag = "span"
                elif child.tag == "img":
                    note = ET.Element("span")
                    note.text = f"[picture: {child.get('alt') or 'not shown'}]"
                    note.tail = child.tail
                    parent[i] = note


_AMOUNT = re.compile(r"[~≈]?\s*[(\-−–+]?\s*[$£€¥]?\s*\d[\d,.\s]*[%xKMB]?\s*\)?\s*[FU]?[*†✓✔✗✘\s]*")
# Says neither that a column holds amounts nor that it doesn't.
_NOTHING = re.compile("(?:\ue000\\d+\ue001|[-–—✓✔✗✘$£€¥%()\\s]|nil|n/a)*", re.I)
_NAMING = re.compile(r"#|(?:no|id|q|row|line|step|level|page|year|chapter|question|exhibit|week|day|month)s?\.?", re.I)


class _Tables(Treeprocessor):
    """A table's column of amounts is marked "num" (right-aligned, digits lined up); words stay left-aligned.

    A column counts as amounts when every filled cell under its heading is a number, whatever boxes and ticks stand between.
    The first column names the rows, and years and question numbers are names too. Headings that are all empty are left out.
    """

    def run(self, root):
        for table in root.iter("table"):
            rows = [list(tr) for tr in table.iter("tr")]
            head, body = ["".join(cell.itertext()).strip() for cell in rows[0]], rows[1:]
            amounts, open_ = [], []
            for col in range(1, len(head)):
                cells = ["".join(r[col].itertext()).strip() for r in body if col < len(r)]
                filled = [c for c in cells if not _NOTHING.fullmatch(c)]
                if not filled:
                    open_.append(col)
                elif (all(_AMOUNT.fullmatch(c) for c in filled) and not _NAMING.fullmatch(head[col])
                      and not all(re.fullmatch(r"1[5-9]\d\d|20\d\d", c) for c in filled)):
                    amounts.append(col)
            for col in amounts + (open_ if amounts else []):  # (a column of boxes only goes along with its neighbours)
                for r in rows:
                    if col < len(r):
                        r[col].set("class", "num")
            if not any(head):
                table.remove(table.find("thead"))


class _Power(InlineProcessor):
    def handleMatch(self, m, data):
        e = ET.Element("sup")
        e.text = m[1] or m[2] or m[3]
        return e, m.start(0), m.end(0)


class _BoardMarkdown(Extension):
    def extendMarkdown(self, m):
        # Outside drawings the board shows markdown only: with these two off, any HTML tag in the text is
        # shown as the characters it was written with, wherever it appears. A few harmless ones come back below.
        m.preprocessors.deregister("html_block")
        m.inlinePatterns.deregister("html")
        m.inlinePatterns.deregister("automail")
        # Indented lines are not code here, words over --- are not a heading, and "[1]: ..." doesn't vanish.
        for name in ("code", "setextheader", "reference"):
            m.parser.blockprocessors.deregister(name)
        m.ESCAPED_CHARS += ["$", "~", "=", "|", "?", "%", "&", "/", "^"]
        m.inlinePatterns.register(SubstituteTagInlineProcessor(r"<br\s*/?>", "br"), "br", 65)
        m.inlinePatterns.register(_Power(POWER, m), "power", 64)
        for i, (pattern, tag) in enumerate(((r"(~~)(?=\S)(.+?)(?<=\S)~~", "del"), (r"(==)(?=\S)(.+?)(?<=\S)==", "mark"),
                                            (r"(<sub>)(.+?)</sub>", "sub"), (r"(<sup>)(.+?)</sup>", "sup"))):
            m.inlinePatterns.register(SimpleTagInlineProcessor(pattern, tag), tag, 66 + i)
        m.treeprocessors.register(_SafeLinks(m), "safe_links", 5)  # after "inline" has made the links
        m.treeprocessors.register(_Tables(m), "tables", 4)
