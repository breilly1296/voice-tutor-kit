"""Text from files: read in the encoding it was written in, cleaned, and cut into pages where a file has none."""

from __future__ import annotations

import codecs
import re
import traceback
from pathlib import Path
from typing import Iterator

PAGE_CHARS = 3500  # a page of a file that has no pages of its own: about a printed one
FEW = 20           # a page with fewer letters and digits than this has no text to speak of
TYPED = "Typed on this page:"  # above what somebody typed onto a page of a PDF, below the page's own text
HEAD = "\x02"      # stands before a heading, once for each level, until its text has been cut into pages


class Unreadable(ValueError):
    """Why a file can't be used, in words for the learner. `code` says the same to the page, and `fault` names the
    program error behind it, if there was one, to the log."""

    def __init__(self, code: str, message: str, fault: Exception | str = ""):
        super().__init__(message)
        self.code = code
        if isinstance(fault, Exception):  # which and where, without a word of what is in the file
            at = traceback.extract_tb(fault.__traceback__)[-1]
            fault = f"{type(fault).__name__} at {Path(at.filename).name}:{at.lineno}"
        self.fault = fault


DAMAGED = "This file is damaged. Try downloading it again."
NOT_TEXT = "This isn't a text file, whatever its name says. Open it in the program it was made with and save it as a PDF."

_MARKS = ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF32_LE, "utf-32"), (codecs.BOM_UTF32_BE, "utf-32"),
          (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16"))


def decode(data: bytes) -> tuple[str, bool]:
    """(the text of a text file, whether its encoding had to be guessed).

    By the mark some programs put in front, then as UTF-8 if it is valid UTF-8, then as the encoding of older Windows
    programs. Raises Unreadable for something that isn't text at all."""
    for mark, encoding in _MARKS:
        if data.startswith(mark):
            text = data.decode(encoding, "replace")
            return text, "\ufffd" in text
    head = data[:4096]
    if 0 in head:
        # UTF-16 without its mark: a zero byte beside every plain letter and space, always on the same side of it.
        even, odd = head[::2].count(0), head[1::2].count(0)
        if min(even, odd) > max(even, odd) // 20 or max(even, odd) * 40 < len(head):
            raise Unreadable("not_text", NOT_TEXT)
        return data.decode("utf-16-le" if odd > even else "utf-16-be", "replace"), True
    if sum(b < 32 and b not in b"\t\n\r\f\x1b" for b in head) > len(head) // 100:
        raise Unreadable("not_text", NOT_TEXT)
    try:
        return data.decode("utf-8"), False
    except UnicodeDecodeError:
        text = data.decode("utf-8", "replace")
    bad = text.count("\ufffd")
    if sum(c > "\x7f" for c in text) >= 2 * bad:
        return text, True  # UTF-8 with a few bytes gone wrong: the other accents are right as they are
    return data.decode("cp1252", "replace"), True


# Spaces of other widths (but not the thin ones, which part the thousands of a number); and the one character of no meaning
# between two others that some fonts have for a space.
_SPACE_RE = re.compile("[\xa0\u2000-\u2008\u200a\u205f\u3000]|(?<=[^\\s\x00-\x1f])[\x01-\x08\x0b-\x1f](?=[^\\s\x00-\x1f])")
_JUNK_RE = re.compile("[\x00-\x08\x0b-\x1f\x7f\xad\u200b\u2060\ufeff]")
_SOFT_CUT_RE = re.compile("\xad[ \t]*\n")  # the hyphen of a word cut at the end of a line, in PDFs that keep it apart from others
_BULLET_RE = re.compile("^([ \t]*)[\uf000-\uf0ff](?=[ \t])", re.MULTILINE)  # a bullet known only to the font it is set in
_HALF_RE = re.compile("[\ud800-\udfff]")


def plain(text: str) -> str:
    """Text without what can't be shown, saved or searched."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if _HALF_RE.search(text):  # half a character, as some PDFs give: it can't be written to a file
        text = text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")
    return _BULLET_RE.sub(r"\1•", _JUNK_RE.sub("", _SPACE_RE.sub(" ", _SOFT_CUT_RE.sub("-\n", text))))


def clean(text: str, spacing: bool = False) -> str:
    """A page's text, tidied. spacing: keep the gaps between words, for a file that lines things up with them."""
    text = plain(text)
    if spacing:
        text = re.sub(r" {9,}", " " * 8, text.expandtabs(4))
        text = re.sub(r" +\n", "\n", text)
    else:
        text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip("\n").rstrip() if spacing else text.strip()


def has_text(text: str) -> bool:
    return len(text) > 40 * FEW or sum(c.isalnum() for c in text) >= FEW


_BLANK_LINES_RE = re.compile(r"\n(?:[^\S\n]*\n)+")
_TABLE_RE = re.compile(r" *\|[^\n]*\n *\|(?: *:?-+:? *\|)+ *\n")
_SENTENCE_RE = re.compile(r"[.!?…。！？][\"'”’)\]]*\s")


def _pieces(paragraph: str, size: int) -> Iterator[str]:
    """A paragraph in pieces of at most `size`, each ending with a line, a sentence or at least a word. A table in Markdown
    has its first row on each of them."""
    head = m[0] if len(paragraph) > size and (m := _TABLE_RE.match(paragraph)) and len(m[0]) < size // 4 else ""
    start = 0
    while len(paragraph) - start > size - len(head):
        half, end = start + (size - len(head)) // 2, start + size - len(head)
        at = paragraph.rfind("\n", half, end)
        if at < 0:
            at = max((m.end() for m in _SENTENCE_RE.finditer(paragraph, half, end)), default=-1)
        if at < 0:
            at = paragraph.rfind(" ", half, end)
        if at < 0:
            at = end
        yield (head if start else "") + paragraph[start:at]
        start = at + (paragraph[at] in " \n")
    yield (head if start else "") + paragraph[start:]


def cut(text: str, size: int = PAGE_CHARS) -> list[str]:
    """Text cut into pages: where the file breaks a page itself, else between paragraphs (before a heading, if one comes
    in the second half of a page), else inside a paragraph too long for a page. A class recording's transcript often has
    no blank line from beginning to end; cut only at those, it would be one page as long as a book."""
    pages = []
    for sheet in text.split("\f"):
        page = ""
        for paragraph in _BLANK_LINES_RE.split(sheet):
            for piece in _pieces(paragraph, size):
                if page and (len(page) + len(piece) > size or (piece.startswith(("#", HEAD)) and len(page) > size // 2)):
                    pages.append(page)
                    page = ""
                page += piece + "\n\n"
        pages.append(page)
    return [p.strip("\n").rstrip() for p in pages if p.strip()]
