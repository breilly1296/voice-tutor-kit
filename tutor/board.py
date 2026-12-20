"""The whiteboard: markdown, plus drawings the tutor describes in small fenced blocks.

A fenced block whose language names a drawing (```timeline, ```taccount, ...) holds JSON, or for a few kinds
plain lines or markdown. The server turns each into HTML or SVG here, built only from escaped text, so the
browser never receives markup the model wrote; the one exception, a free-hand ```svg drawing, is shown as an
<img>, where a browser runs no scripts and loads nothing. A drawing that can't be read shows as its raw text
with a note, and render() also returns what went wrong so the tutor can fix it.
"""

from __future__ import annotations

import base64
import html
import json
import math
import re
import xml.etree.ElementTree as ET

import markdown as md
from markdown.extensions import Extension
from markdown.treeprocessors import Treeprocessor

CALLOUTS ={"rule": "Rule", "key": "Key point", "tip": "Tip", "trap": "Exam trap", "note": "Note", "example": "Example"}
DRAWINGS = {"taccount", "entry", "calc", "timeline", "flow", "tree", "chart", "choices", "answered", "svg"}
KINDS = DRAWINGS | set(CALLOUTS)

_FENCE = re.compile(r"^(?P<fence>`{3,}|~{3,})[ \t]*(?P<kind>[A-Za-z]+)[ \t]*\n(?P<body>.*?)\n?^(?P=fence)[ \t]*$",
                    re.M | re.S)
_MARK = "BOARDDRAWING{}XQ"


class BoardError(ValueError):
    pass


def render(text: str) -> tuple[str, list[str]]:
    """Markdown with drawings -> (HTML, problems). Problems name each drawing that couldn't be drawn."""
    drawings: list[str] = []
    problems: list[str] = []

    def take(m: re.Match) -> str:
        kind = m.group("kind").lower()
        if kind not in KINDS:
            return m.group(0)  # an ordinary code block (```python and so on)
        body = m.group("body")
        try:
            out = _render_one(kind, body)
        except Exception as e:  # noqa: BLE001 - whatever is wrong with one drawing, the rest of the board still shows
            # Data of the wrong shape (a number where a list belongs, say) surfaces as a TypeError or similar
            # from deep inside a drawing; the tutor gets the same kind of note either way and can fix it.
            why = str(e) if isinstance(e, BoardError) else f"its data isn't in the expected form ({type(e).__name__}: {e})"
            problems.append(f"{kind}: {why}")
            out = (f'<div class="viz-error">Couldn\'t draw this {html.escape(kind)}: {html.escape(why)}</div>'
                   f"<pre><code>{html.escape(body)}</code></pre>")
        drawings.append(out)
        return f"\n\n{_MARK.format(len(drawings) - 1)}\n\n"

    text = _FENCE.sub(take, text or "")
    out = _markdown(text)
    for i, d in enumerate(drawings):
        token = _MARK.format(i)
        out = out.replace(f"<p>{token}</p>", d).replace(token, d)
    return out, problems


def render_html(text: str) -> str:
    return render(text)[0]


_LINK_SCHEMES = {"http", "https", "mailto"}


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


_NUMBER = re.compile(r"[(\-−–+]?\s*[$£€¥]?\s*\d[\d,.\s]*%?\s*\)?")
_BLANK = {"", "-", "–", "—", "nil"}


class _NumberColumns(Treeprocessor):
    """A table's column of amounts is marked "num" (right-aligned, digits lined up); words stay left-aligned.

    A column counts as amounts when every filled cell under its heading is a number, so an account-name
    column beside a column of figures still reads from the left, on a phone as anywhere else.
    """

    def run(self, root):
        for table in root.iter("table"):
            rows = [list(tr) for tr in table.iter("tr")]
            body = [r for r in rows if r and r[0].tag == "td"]
            for col in range(max((len(r) for r in rows), default=0)):
                cells = ["".join(r[col].itertext()).strip() for r in body if col < len(r)]
                filled = [c for c in cells if c.lower() not in _BLANK]
                if filled and all(_NUMBER.fullmatch(c) for c in filled):
                    for r in rows:
                        if col < len(r):
                            r[col].set("class", "num")


class _BoardMarkdown(Extension):
    def extendMarkdown(self, m):
        # Outside drawings the board shows markdown only: with these two off, any HTML tag in the text is
        # shown as the characters it was written with, wherever it appears (code blocks included).
        m.preprocessors.deregister("html_block")
        m.inlinePatterns.deregister("html")
        m.inlinePatterns.deregister("automail")
        m.treeprocessors.register(_SafeLinks(m), "safe_links", 5)  # after "inline" has made the links
        m.treeprocessors.register(_NumberColumns(m), "number_columns", 4)


def _markdown(text: str) -> str:
    return md.markdown(text, extensions=["tables", "fenced_code", "sane_lists", _BoardMarkdown()])


def _render_one(kind: str, body: str) -> str:
    if kind in CALLOUTS:
        return f'<div class="viz callout {kind}"><div class="co-h">{CALLOUTS[kind]}</div>{_markdown(body)}</div>'
    if kind == "svg":
        return _svg_drawing(body)
    if kind == "choices" and not body.lstrip().startswith(("{", "[")):
        return _choices(_choice_lines(body))
    if kind == "answered":
        return _choices(_choice_lines(body), answered=True)
    data = _json(body)
    return {"taccount": _taccounts, "entry": _entries, "calc": _calc, "timeline": _timeline, "flow": _flow,
            "tree": _tree, "chart": _chart, "choices": _choices}[kind](data)


def _json(body: str):
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        relaxed = re.sub(r",\s*([}\]])", r"\1", body)  # trailing commas
        try:
            return json.loads(relaxed)
        except json.JSONDecodeError as e:
            raise BoardError(f"not valid JSON ({e.msg} at line {e.lineno}, column {e.colno})") from None


# ---------------------------------------------------------------------------------------------- text helpers

esc = html.escape


def inline(s) -> str:
    """Plain text with **bold** and *italics*."""
    s = esc("" if s is None else str(s))
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)
    return re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", s)


BLANKS = {"?", "??", "???", "_", "__", "___", "____", "...", "…"}


def number(v) -> float | None:
    """A figure as a number, if it is one: 12000, "12,000", "$12,000", "(500)"."""
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    s = str(v).strip().replace(",", "").replace("$", "").replace("€", "").replace("£", "").replace(" ", "")
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()").replace("−", "-").replace("–", "-")
    try:
        f = float(s)
    except ValueError:
        return None
    if not math.isfinite(f):  # "inf" and "nan" are not figures anyone can chart or add up
        return None
    return -f if neg else f


def figure(v, prefix: str = "") -> str:
    """A figure for a column of amounts: thousands separators, negatives in brackets, ? as a box to fill."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return ""
    if isinstance(v, str) and v.strip() in BLANKS:
        return '<span class="blank" title="For you to work out">?</span>'
    if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
        a = abs(v)
        s = f"{a:,.0f}" if float(a).is_integer() else f"{a:,.2f}"
        s = prefix + s
        return esc(f"({s})" if v < 0 else s)
    return inline(v)


def fmt_total(v: float, prefix: str = "") -> str:
    return figure(int(v) if float(v).is_integer() else round(v, 2), prefix)


def _list(d, *keys, required=True) -> list:
    for k in keys:
        if isinstance(d, dict) and k in d:
            v = d[k]
            if not isinstance(v, list):
                raise BoardError(f'"{k}" should be a list')
            return v
    if required:
        raise BoardError("needs " + " or ".join(f'"{k}"' for k in keys))
    return []


def _pair(item, what: str) -> tuple[str, object]:
    """[label, amount], {"label":, "amount":}, or a bare amount."""
    if isinstance(item, dict):
        return str(item.get("label") or item.get("name") or ""), item.get("amount", item.get("value"))
    if isinstance(item, (list, tuple)):
        if len(item) == 1:
            return "", item[0]
        if len(item) >= 2:
            return str(item[0] if item[0] is not None else ""), item[1]
        raise BoardError(f"empty {what}")
    return "", item


# ---------------------------------------------------------------------------------------------- T-accounts

def _taccounts(d) -> str:
    accounts = d if isinstance(d, list) else _list(d, "accounts", required=False) or [d]
    if not accounts or len(accounts) > 8:
        raise BoardError("give 1 to 8 accounts")
    prefix = str(d.get("prefix", "")) if isinstance(d, dict) else ""
    return '<div class="viz taccts">' + "".join(_taccount(a, prefix) for a in accounts) + "</div>"


def _taccount(a, prefix: str) -> str:
    if not isinstance(a, dict):
        raise BoardError('each account is an object with "name", "debits" and "credits"')
    name = a.get("name") or a.get("title") or ""
    dr = [_pair(x, "debit") for x in _list(a, "debits", "debit", "dr", required=False)]
    cr = [_pair(x, "credit") for x in _list(a, "credits", "credit", "cr", required=False)]
    prefix = str(a.get("prefix", prefix))

    def side(rows):
        return "".join(f'<div class="ta-row"><span class="l">{inline(l)}</span><span class="a">{figure(v, prefix)}</span></div>'
                       for l, v in rows)

    bal = ""
    show = a.get("balance", True)
    nums = [number(v) for _, v in dr + cr]
    if show is not False and (dr or cr) and all(n is not None for n in nums):
        diff = sum(number(v) for _, v in dr) - sum(number(v) for _, v in cr)
        label = esc(show if isinstance(show, str) else "Bal.")
        cell = f'<div class="ta-row"><span class="l">{label}</span><span class="a">{fmt_total(abs(diff), prefix)}</span></div>'
        bal = (f'<div class="ta-bal"><div>{cell if diff >= 0 else ""}</div><div>{cell if diff < 0 else ""}</div></div>')
    return (f'<div class="tacct"><div class="ta-name">{inline(name)}</div>'
            f'<div class="ta-body"><div class="ta-side">{side(dr)}</div><div class="ta-side">{side(cr)}</div></div>{bal}</div>')


# ---------------------------------------------------------------------------------------------- journal entries

def _entries(d) -> str:
    entries = d if isinstance(d, list) and d and isinstance(d[0], dict) else _list(d, "entries", required=False) or [d]
    if len(entries) > 12:
        raise BoardError("at most 12 entries on one board")
    prefix = str(d.get("prefix", "")) if isinstance(d, dict) else ""
    rows = []
    has_date = any(isinstance(e, dict) and e.get("date") for e in entries)
    cols = 4 if has_date else 3
    for e in entries:
        if not isinstance(e, dict):
            raise BoardError('each entry is an object with "lines"')
        lines = _list(e, "lines")
        if not lines:
            raise BoardError("an entry has no lines")
        dsum = csum = 0.0
        exact = True
        for i, line in enumerate(lines):
            if isinstance(line, dict):
                acct, debit, credit = line.get("account", ""), line.get("debit"), line.get("credit")
            elif isinstance(line, (list, tuple)) and 1 <= len(line) <= 3:
                acct, debit, credit = (list(line) + [None, None])[:3]
            else:
                raise BoardError('each line is ["Account", debit, credit]; leave the other side null')
            is_credit = _filled(credit) and not _filled(debit)
            for v, which in ((debit, "d"), (credit, "c")):
                if _filled(v):
                    n = number(v)
                    if n is None:
                        exact = False
                    elif which == "d":
                        dsum += n
                    else:
                        csum += n
            date = f'<td class="je-date">{inline(e.get("date", "")) if i == 0 else ""}</td>' if has_date else ""
            acct_html = '<span class="blank wide">?</span>' if str(acct).strip() in BLANKS else inline(acct)
            rows.append(f'<tr>{date}<td class="je-acct{" cr" if is_credit else ""}">{acct_html}</td>'
                        f'<td class="num">{figure(debit, prefix)}</td><td class="num">{figure(credit, prefix)}</td></tr>')
        if e.get("memo"):
            rows.append(f'<tr class="je-memo">{"<td></td>" if has_date else ""}<td colspan="3">{inline(e["memo"])}</td></tr>')
        if exact and abs(dsum - csum) > 0.005:
            rows.append(f'<tr class="je-off"><td colspan="{cols}">Debits {fmt_total(dsum, prefix)} and credits '
                        f'{fmt_total(csum, prefix)} don\'t balance.</td></tr>')
        rows.append(f'<tr class="je-gap"><td colspan="{cols}"></td></tr>')
    head = (("<th>Date</th>" if has_date else "") + '<th>Account</th><th class="num">Debit</th><th class="num">Credit</th>')
    return f'<table class="viz je"><thead><tr>{head}</tr></thead><tbody>{"".join(rows[:-1])}</tbody></table>'


def _filled(v) -> bool:
    return v is not None and not (isinstance(v, str) and not v.strip())


# ---------------------------------------------------------------------------------------------- calculations

STYLES = {"total", "final", "sub", "note"}


def _calc(d) -> str:
    lines = d if isinstance(d, list) else _list(d, "lines", "steps")
    if not lines or len(lines) > 40:
        raise BoardError("give 1 to 40 lines")
    prefix = str(d.get("prefix", "")) if isinstance(d, dict) else ""
    rows = []
    for line in lines:
        style = ""
        if isinstance(line, dict):
            label, amount, style = line.get("label", ""), line.get("amount", line.get("value")), line.get("style", "")
        elif isinstance(line, (list, tuple)) and line:
            label, amount = (list(line) + [None])[:2]
            style = line[2] if len(line) > 2 else ""
        elif isinstance(line, str):
            label, amount = line, None
        else:
            raise BoardError('each line is ["Label", amount] or ["Label", amount, "total"]')
        style = str(style or "").lower()
        if style and style not in STYLES:
            raise BoardError(f'unknown line style "{style}" (use total or final)')
        rows.append(f'<tr class="{style}"><td>{inline(label)}</td><td class="num">{figure(amount, prefix)}</td></tr>')
    return f'<table class="viz calc"><tbody>{"".join(rows)}</tbody></table>'


# ---------------------------------------------------------------------------------------------- timelines

def _timeline(d) -> str:
    raw = d if isinstance(d, list) else _list(d, "points", "events")
    if not 2 <= len(raw) <= 12:
        raise BoardError("give 2 to 12 points")
    pts = []
    for p in raw:
        if isinstance(p, dict):
            pts.append((str(p.get("at") or p.get("date") or ""), str(p.get("label") or ""), str(p.get("note") or ""),
                        bool(p.get("mark") or p.get("highlight"))))
        elif isinstance(p, (list, tuple)) and p:
            pts.append((str(p[0]), str(p[1]) if len(p) > 1 else "", str(p[2]) if len(p) > 2 else "", False))
        else:
            pts.append((str(p), "", "", False))
    n = len(pts)

    def where(v, what):
        if isinstance(v, bool):
            raise BoardError(f'span "{what}" should be a point number from 0')
        if isinstance(v, (int, float)) and 0 <= int(v) < n:
            return int(v)
        for i, p in enumerate(pts):
            if isinstance(v, str) and v.strip().lower() in (p[0].lower(), p[1].lower()):
                return i
        raise BoardError(f'span "{what}" is {v!r}: use a point number from 0 to {n - 1}')

    spans = []
    for s in (_list(d, "spans", "periods", required=False) if isinstance(d, dict) else []):
        if not isinstance(s, dict):
            raise BoardError('each span is {"from": 0, "to": 1, "label": "..."}')
        a, b = sorted((where(s.get("from"), "from"), where(s.get("to"), "to")))
        if a == b:
            raise BoardError("a span needs two different points")
        spans.append((a, b, str(s.get("label") or "")))
    cells = "".join(
        f'<div class="tl-pt{" mark" if mark else ""}"><div class="tl-at">{inline(at)}</div><div class="tl-dot"></div>'
        f'<div class="tl-label">{inline(label)}</div>{f"<div class=tl-note>{inline(note)}</div>" if note else ""}</div>'
        for at, label, note, mark in pts)
    bars = "".join(
        f'<div class="tl-span" style="margin-left:{(a + .5) / n * 100:.3f}%;width:{(b - a) / n * 100:.3f}%">'
        f"<span>{inline(label)}</span></div>" for a, b, label in spans)
    return (f'<div class="viz tl" style="--n:{n};min-width:{n * 92}px">'
            f'<div class="tl-pts" style="grid-template-columns:repeat({n},minmax(0,1fr))">{cells}</div>'
            f'{f"<div class=tl-spans>{bars}</div>" if bars else ""}</div>')


# ---------------------------------------------------------------------------------------------- flows

def _flow(d) -> str:
    steps = d if isinstance(d, list) else _list(d, "steps")
    if not 1 <= len(steps) <= 12:
        raise BoardError("give 1 to 12 steps")
    across = isinstance(d, dict) and str(d.get("direction", "down")).lower() in ("across", "right", "horizontal")
    numbered = not isinstance(d, dict) or d.get("numbered", True) is not False
    items = []
    for i, s in enumerate(steps, 1):
        if isinstance(s, dict):
            title, detail, mark = s.get("title") or s.get("label") or "", s.get("detail") or "", bool(s.get("mark"))
        else:
            title, detail, mark = s, "", False
        n = f'<span class="fl-n">{i}</span>' if numbered else ""
        det = f'<div class="fl-d">{inline(detail)}</div>' if detail else ""
        items.append(f'<li class="fl-step{" mark" if mark else ""}">{n}<div class="fl-t"><b>{inline(title)}</b>{det}</div></li>')
    return f'<ol class="viz flow{" across" if across else ""}">{"".join(items)}</ol>'


# ---------------------------------------------------------------------------------------------- decision trees

def _tree(d) -> str:
    count = [0]

    def node(n, depth):
        count[0] += 1
        if count[0] > 40 or depth > 8:
            raise BoardError("the tree is too big: at most 40 boxes, 8 levels deep")
        if isinstance(n, str):
            return ("leaf", n)
        if not isinstance(n, dict):
            raise BoardError("each part of the tree is a question object or an outcome string")
        if "q" not in n and "question" not in n:
            outcome = n.get("result") or n.get("outcome") or n.get("answer")
            if outcome is None:
                raise BoardError('a question needs "q"; an outcome is a string')
            return ("leaf", str(outcome))
        branches = []
        for key, label in (("yes", "Yes"), ("no", "No")):
            if key in n:
                branches.append((label, node(n[key], depth + 1)))
        for b in n.get("branches") or []:
            if not isinstance(b, dict) or "then" not in b:
                raise BoardError('each branch is {"label": "...", "then": ...}')
            branches.append((str(b.get("label") or ""), node(b["then"], depth + 1)))
        if not branches:
            raise BoardError('a question needs "yes"/"no" or "branches"')
        return ("q", str(n.get("q") or n.get("question")), branches)

    def draw(t) -> str:
        if t[0] == "leaf":
            return f'<div class="tr-leaf">{inline(t[1])}</div>'
        _, q, branches = t
        outs = "".join(f'<div class="tr-out"><span class="tr-lab">{inline(lab)}</span><span class="tr-arrow">→</span>'
                       f'<span class="tr-leaf">{inline(sub[1])}</span></div>'
                       for lab, sub in branches if sub[0] == "leaf")
        subs = "".join(f'<div class="tr-sub"><div class="tr-edge"><span class="tr-lab">{inline(lab)}</span></div>{draw(sub)}</div>'
                       for lab, sub in branches if sub[0] == "q")
        return (f'<div class="tr-node"><div class="tr-row"><div class="tr-q">{inline(q)}</div>'
                f'{f"<div class=tr-outs>{outs}</div>" if outs else ""}</div>{f"<div class=tr-subs>{subs}</div>" if subs else ""}</div>')

    return f'<div class="viz tree">{draw(node(d, 0))}</div>'


# ---------------------------------------------------------------------------------------------- answer choices

def _choice_lines(body: str) -> list:
    out = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^\(?([A-Ha-h])[.):]\s+(.*)$", line)
        out.append([m.group(1).upper(), m.group(2)] if m else line)
    return out


_ANSWER_MARK = re.compile(r"\s*\[(picked|correct)\]", re.I)


def _choices(d, answered: bool = False) -> str:
    """Answer choices. Tappable buttons for a question being answered now; for one already answered (answered),
    the same list shown but not tappable, with the learner's answer and the right one marked."""
    opts = d if isinstance(d, list) else _list(d, "options", "choices")
    if not 2 <= len(opts) <= 8:
        raise BoardError("give 2 to 8 options")
    items = []
    for i, o in enumerate(opts):
        letter = "ABCDEFGH"[i]
        if isinstance(o, dict):
            letter, text = str(o.get("letter") or letter), o.get("text", "")
        elif isinstance(o, (list, tuple)) and len(o) == 2:
            letter, text = str(o[0]), o[1]
        else:
            text = o
        letter = esc(letter.strip()[:2] or "ABCDEFGH"[i])
        if not answered:
            items.append(f'<button type="button" class="choice" data-choice="{letter}"><span class="ch-l">{letter}</span>'
                         f'<span class="ch-t">{inline(text)}</span></button>')
            continue
        marks = {m.lower() for m in _ANSWER_MARK.findall(str(text))}
        text = _ANSWER_MARK.sub("", str(text)).strip()
        tags = "".join(f'<span class="ch-tag {m}">{"your answer" if m == "picked" else "correct"}</span>'
                       for m in ("picked", "correct") if m in marks)
        cls = " ".join(["choice"] + sorted(marks))
        items.append(f'<div class="{cls}"><span class="ch-l">{letter}</span><span class="ch-t">{inline(text)}</span>'
                     f'{tags}</div>')
    return f'<div class="viz choices{" answered" if answered else ""}">{"".join(items)}</div>'


# ---------------------------------------------------------------------------------------------- charts

def _nice_ticks(lo: float, hi: float, count: int = 5) -> list[float]:
    if hi == lo:
        hi = lo + 1
    raw = (hi - lo) / count
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if m * mag >= raw)
    start = math.floor(lo / step) * step
    ticks, v = [], start
    while v < hi - 1e-9 * step:
        ticks.append(v)
        v += step
    ticks.append(v)
    return [round(t, 10) for t in ticks]


def _short(v: float, prefix: str, suffix: str) -> str:
    a = abs(v)
    for div, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if a >= div:
            s = f"{a / div:,.1f}".rstrip("0").rstrip(".") + unit
            break
    else:
        s = f"{a:,.0f}" if float(a).is_integer() else f"{a:,.2f}"
    return ("−" if v < 0 else "") + prefix + s + suffix


def _full(v: float, prefix: str, suffix: str) -> str:
    a = abs(v)
    s = f"{a:,.0f}" if float(a).is_integer() else f"{a:,.2f}"
    return ("−" if v < 0 else "") + prefix + s + suffix


def _bar_path(x: float, y0: float, w: float, y1: float, r: float = 4) -> str:
    """A bar from the baseline y0 to y1, with its data end (away from the baseline) rounded."""
    h = abs(y1 - y0)
    r = min(r, w / 2, h)
    if y1 <= y0:  # grows up
        return (f"M{x:.2f},{y0:.2f}V{y1 + r:.2f}Q{x:.2f},{y1:.2f} {x + r:.2f},{y1:.2f}H{x + w - r:.2f}"
                f"Q{x + w:.2f},{y1:.2f} {x + w:.2f},{y1 + r:.2f}V{y0:.2f}Z")
    return (f"M{x:.2f},{y0:.2f}V{y1 - r:.2f}Q{x:.2f},{y1:.2f} {x + r:.2f},{y1:.2f}H{x + w - r:.2f}"
            f"Q{x + w:.2f},{y1:.2f} {x + w:.2f},{y1 - r:.2f}V{y0:.2f}Z")


def _chart(d) -> str:
    if not isinstance(d, dict):
        raise BoardError('a chart is an object with "labels" and "series"')
    kind = str(d.get("type", "bar")).lower()
    if kind not in ("bar", "line"):
        raise BoardError('"type" is "bar" or "line"')
    labels = [str(x) for x in _list(d, "labels", "categories")]
    if not 1 <= len(labels) <= 24:
        raise BoardError("give 1 to 24 labels")
    if "series" in d:
        series = d["series"]
        if not isinstance(series, list) or not series:
            raise BoardError('"series" is a list of {"name", "values"}')
    else:
        series = [{"name": d.get("name", ""), "values": _list(d, "values")}]
    if len(series) > 4:
        raise BoardError("at most 4 series on one chart; split it into two charts")
    prefix, suffix = str(d.get("prefix", "")), str(d.get("suffix", ""))
    data = []
    for s in series:
        if not isinstance(s, dict):
            raise BoardError('each series is {"name": "...", "values": [...]}')
        vals = s.get("values")
        if not isinstance(vals, list) or len(vals) != len(labels):
            raise BoardError(f"series {s.get('name', '')!r} needs one value per label ({len(labels)})")
        nums = [number(v) for v in vals]
        data.append((str(s.get("name") or ""), nums))
    present = [v for _, vs in data for v in vs if v is not None]
    if not present:
        raise BoardError("no numbers to plot")

    W, H = 560, 300
    left, right, top, bottom = 64, 16, 14, 40
    pw, ph = W - left - right, H - top - bottom
    lo, hi = min(0.0, *present), max(0.0, *present)
    if kind == "line" and d.get("zero") is not True:
        # Bars must start at zero; a line shows change, so it spans the data unless asked to start at zero.
        lo, hi = min(present), max(present)
        if lo == hi:
            lo, hi = lo - abs(lo) * .1 - 1, hi + abs(hi) * .1 + 1
    ticks = _nice_ticks(lo, hi)
    lo, hi = ticks[0], ticks[-1]

    def y(v):
        return top + ph - (v - lo) / (hi - lo) * ph

    out = [f'<svg class="chart-svg" viewBox="0 0 {W} {H}" role="img" aria-label="{esc(d.get("title") or "Chart")}">']
    for t in ticks:  # recessive grid and ticks
        out.append(f'<line class="grid" x1="{left}" x2="{W - right}" y1="{y(t):.1f}" y2="{y(t):.1f}"/>')
        out.append(f'<text class="tick" x="{left - 8}" y="{y(t) + 4:.1f}" text-anchor="end">{esc(_short(t, prefix, suffix))}</text>')
    base = y(0 if lo <= 0 <= hi else lo)
    n = len(labels)
    band = pw / n
    every = max(1, math.ceil(n / 12))  # thin the category labels when there are many
    for i, lab in enumerate(labels):
        if i % every == 0:
            out.append(f'<text class="tick" x="{left + band * (i + .5):.1f}" y="{H - bottom + 18}" text-anchor="middle">'
                       f"{esc(lab[:14])}</text>")
    if kind == "bar":
        k = len(data)
        group = band * 0.72
        gap = 2
        bw = (group - gap * (k - 1)) / k
        for si, (name, vals) in enumerate(data):
            for i, v in enumerate(vals):
                if v is None:
                    continue
                x = left + band * i + (band - group) / 2 + si * (bw + gap)
                tip = f"{labels[i]}{' · ' + name if name else ''}: {_full(v, prefix, suffix)}"
                out.append(f'<path class="mark s{si + 1}" d="{_bar_path(x, base, bw, y(v))}"><title>{esc(tip)}</title></path>')
    else:
        for si, (name, vals) in enumerate(data):
            pts = [(left + band * (i + .5), y(v), v, i) for i, v in enumerate(vals) if v is not None]
            if len(pts) > 1:
                path = "M" + "L".join(f"{px:.1f},{py:.1f}" for px, py, _, _ in pts)
                out.append(f'<path class="line s{si + 1}" d="{path}"/>')
            for px, py, v, i in pts:
                tip = f"{labels[i]}{' · ' + name if name else ''}: {_full(v, prefix, suffix)}"
                out.append(f'<circle class="dot s{si + 1}" cx="{px:.1f}" cy="{py:.1f}" r="4"><title>{esc(tip)}</title></circle>')
    out.append(f'<line class="axis" x1="{left}" x2="{W - right}" y1="{base:.1f}" y2="{base:.1f}"/>')
    out.append("</svg>")

    legend = ""
    if len(data) > 1:
        legend = '<div class="chart-legend">' + "".join(
            f'<span><i class="key s{i + 1}"></i>{esc(name or f"Series {i + 1}")}</span>' for i, (name, _) in enumerate(data)) + "</div>"
    title = f'<div class="chart-title">{inline(d["title"])}</div>' if d.get("title") else ""
    head = "".join(f"<th class=num>{esc(name or 'Value')}</th>" for name, _ in data)
    body = "".join(f"<tr><td>{esc(lab)}</td>" + "".join(
        f'<td class="num">{esc(_full(vs[i], prefix, suffix)) if vs[i] is not None else ""}</td>' for _, vs in data) + "</tr>"
                   for i, lab in enumerate(labels))
    table = f'<details class="chart-table"><summary>Show the numbers</summary><table><tr><th></th>{head}</tr>{body}</table></details>'
    return f'<figure class="viz chart">{title}{legend}<div class="chart-box">{"".join(out)}</div>{table}</figure>'


# ---------------------------------------------------------------------------------------------- free-hand SVG

SVG_NS = "http://www.w3.org/2000/svg"


def _svg_drawing(body: str) -> str:
    src = body.strip()
    if len(src) > 150_000:
        raise BoardError("the drawing is too large (keep it under 150,000 characters)")
    if not src.startswith("<svg") and "<svg" in src:
        src = src[src.index("<svg"):]
    if not src.startswith("<svg"):
        raise BoardError("an svg block holds one <svg>…</svg> document")
    if re.search(r"<!(DOCTYPE|ENTITY)", src, re.I):
        raise BoardError("no DOCTYPE or entities in a drawing")
    head = src[:src.index(">") + 1] if ">" in src else src
    if "xmlns=" not in head:
        src = src.replace("<svg", f'<svg xmlns="{SVG_NS}"', 1)
    if "font-family" not in head:  # an image doesn't inherit the page's font; without this, text comes out in Times
        src = src.replace("<svg", '<svg font-family="Segoe UI, system-ui, -apple-system, sans-serif"', 1)
    try:
        root = ET.fromstring(src)
    except ET.ParseError as e:
        raise BoardError(f"the SVG isn't well-formed ({e})") from None
    if not root.tag.endswith("svg"):
        raise BoardError("the outer element must be <svg>")
    if root.get("viewBox") is None and not (root.get("width") and root.get("height")):
        raise BoardError("give the <svg> a viewBox, e.g. viewBox=\"0 0 600 300\"")
    title = next((el.text for el in root.iter() if el.tag.endswith("title") and el.text), "Drawing")
    # Shown as an image: the browser runs no scripts in it and fetches nothing it links to.
    data = base64.b64encode(src.encode("utf-8")).decode("ascii")
    return f'<figure class="viz drawing"><img alt="{esc(title.strip()[:200])}" src="data:image/svg+xml;base64,{data}"></figure>'
