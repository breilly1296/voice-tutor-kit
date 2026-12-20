"""Study materials: text extraction, a page-level section map, and keyword search.

Each uploaded file becomes a JSON record of its pages. The tutor never sees whole
books at once: it gets a compact map of what is where, then searches and reads
pages on demand through tools.
"""

from __future__ import annotations

import io
import math
import re
import time
from array import array
from collections import Counter
from pathlib import Path

import pypdf

SUPPORTED = {".pdf", ".txt", ".md"}
MAX_READ_PAGES = 6
TEXT_PAGE_CHARS = 3500

_TOKEN_RE = re.compile(r"[a-z0-9]+")
_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{3}\b)")
_PAGE_SUFFIX_RE = re.compile(r"[\s·•|\-–—]*\bpage\s+\d+\s*$", re.IGNORECASE)
_STOP = set(
    "a an the and or of to in on for is are was were be been by with as at from that this it its "
    "into than then which what when who how why not no if but so do does did can could should would "
    "may might will there their they them you your we our i me my".split()
)


def _words(text: str) -> list[str]:
    """Every word and number in the text, stop words and single letters included."""
    return _TOKEN_RE.findall(_THOUSANDS_RE.sub("", text.lower()))


def tokenize(text: str) -> list[str]:
    return [t for t in _words(text) if t not in _STOP and len(t) > 1]


_HISSING = ("s", "x", "z", "ch", "sh")  # endings whose plural adds "es"


def word_forms(t: str) -> list[str]:
    """A search word with its plural and singular spellings, so "lease" also finds pages that say "leases",
    and "liabilities" pages that say "liability". Only the regular plurals, and only by adding or dropping
    the plural ending: "far" never turns into "fares". Some of the spellings aren't words ("taxe" for
    "taxes"); the pages decide, and a spelling no page uses matches nothing. Codes ("f2") and two-letter
    words are left alone."""
    if not t.isalpha() or len(t) < 3:
        return [t]
    forms = [t, t + ("es" if t.endswith(_HISSING) else "s")]  # tax -> taxes, lease -> leases
    if t.endswith("y"):
        forms.append(t[:-1] + "ies")                           # liability -> liabilities
    if t.endswith("ies"):
        forms.append(t[:-3] + "y")                             # liabilities -> liability
    if t.endswith("es") and t[:-2].endswith(_HISSING):
        forms.append(t[:-2])                                   # taxes -> tax, losses -> loss
    if t.endswith("s") and not t.endswith(("ss", "us", "is")):
        forms.append(t[:-1])                                   # leases -> lease; basis, status stay
    return [f for f in dict.fromkeys(forms) if len(f) >= 3]


def _clean(text: str) -> str:
    text = text.replace("\r", "")
    text = re.sub(r"[ \t ]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


_NUMBER_RE = re.compile(r"\d[\d,.]*")
_CELL_GAP_RE = re.compile(r" {3,}")
TABLE_MIN_NUMBERS = 8  # a page with fewer numbers than this isn't looked at for a table
TABLE_MIN_ROWS = 3


def _numeric(cell: str) -> bool:
    return any(c.isdigit() for c in cell) and not any(c.isalpha() for c in cell)


def table_text(page) -> str | None:
    """A PDF page with its columns kept in line (spaces stand in for the gaps), if it holds a table of
    figures; None if it doesn't, or if the page can't be laid out.

    Ordinary extraction gives a table's words in reading order with one space between them, so a number
    can't be told from the column beside it once a cell is empty. Laid out, each stays under its heading.
    """
    try:
        raw = page.extract_text(extraction_mode="layout") or ""
    except Exception:  # noqa: BLE001 - the page's ordinary text is still there
        return None
    lines = [line.rstrip() for line in raw.replace("\r", "").replace("\t", " ").replace("\xa0", " ").split("\n")]
    rows = columns = 0
    for line in lines:
        cells = _CELL_GAP_RE.split(line.strip())
        # A row of a table: several cells with a figure among them, or a label and its figure.
        if (len(cells) >= 3 and any(_numeric(c) for c in cells)) or (len(cells) == 2 and _numeric(cells[1])):
            rows += 1
        elif len(cells) >= 2:
            columns += 1  # side by side without being a row of figures: a heading row, or text set in columns
    # Text set in two columns would come out with its columns interleaved line by line, which reads worse
    # than the plain text does. So where that outweighs the table, the page is left as it was.
    if rows < TABLE_MIN_ROWS or columns > rows:
        return None
    margin = min((len(line) - len(line.lstrip()) for line in lines if line.strip()), default=0)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(line[margin:] for line in lines)).strip("\n")


def read_file(path: Path) -> tuple[list[str], dict[str, str]]:
    """(the text of each page, the pages that hold a table laid out in columns, by page number).

    Text files are split into page-sized chunks and have no tables.
    """
    if path.suffix.lower() != ".pdf":
        return extract_pages(path), {}
    reader = pypdf.PdfReader(str(path))
    pages, tables = [], {}
    for number, page in enumerate(reader.pages, start=1):
        text = _clean(page.extract_text() or "")
        pages.append(text)
        if len(_NUMBER_RE.findall(text)) >= TABLE_MIN_NUMBERS:
            laid_out = table_text(page)
            if laid_out and len(laid_out) <= 6 * len(text) + 2000:  # not a layout gone wrong
                tables[str(number)] = laid_out
    return pages, tables


def pdf_pages(path: Path, numbers: list[int]) -> bytes:
    """A PDF holding just these pages (counted from 1) of another, in the order given."""
    reader = pypdf.PdfReader(str(path))
    writer = pypdf.PdfWriter()
    for n in numbers:
        writer.add_page(reader.pages[n - 1])
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def extract_pages(path: Path) -> list[str]:
    """Return the text of each page. Text files are split into page-sized chunks."""
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        return read_file(path)[0]
    if suffix in (".txt", ".md"):
        text = path.read_text(encoding="utf-8", errors="replace")
        pages, current = [], ""
        for para in re.split(r"\n\s*\n", text):
            if current and len(current) + len(para) > TEXT_PAGE_CHARS:
                pages.append(_clean(current))
                current = ""
            current += para + "\n\n"
        if current.strip():
            pages.append(_clean(current))
        return pages or [""]
    raise ValueError(f"Unsupported file type: {suffix} (use PDF, TXT or MD)")


def page_label(text: str) -> str:
    """The page's running header (its first line), without the page number."""
    for line in text.splitlines():
        line = line.strip()
        if len(line) < 4 or sum(c.isalpha() for c in line) < 3:
            continue
        line = _PAGE_SUFFIX_RE.sub("", line)
        line = re.sub(r"\s+", " ", line).strip(" ·•|-–—")
        return line[:100]
    return ""


def section_map(labels: list[str]) -> list[dict]:
    """Group consecutive pages that share a running header into sections."""
    sections: list[dict] = []
    for i, label in enumerate(labels, start=1):
        if sections and sections[-1]["label"] == label:
            sections[-1]["end"] = i
        else:
            sections.append({"label": label, "start": i, "end": i})
    # Running headers that change on every page (question numbers and the like)
    # make a useless map; keep only the sections that span several pages.
    if len(sections) > max(40, len(labels) // 3):
        sections = [s for s in sections if s["end"] - s["start"] >= 2 and s["label"]]
    return sections


_PAGE_REF_RE = re.compile(r"\b(?:p\.|pp\.|page)\s*\d+", re.IGNORECASE)


def find_contents(pages: list[str]) -> str:
    """Text of a table-of-contents page near the front, if there is one."""
    for text in pages[:4]:
        if len(_PAGE_REF_RE.findall(text)) >= 5 or re.search(r"\b(table of )?contents\b", text[:300], re.I):
            return text[:4000]
    return ""


def build_record(file_id: str, name: str, pages: list[str], tables: dict[str, str] | None = None) -> dict:
    labels = [page_label(p) for p in pages]
    record = {
        "id": file_id,
        "name": name,
        "page_count": len(pages),
        "pages": pages,
        "labels": labels,
        "sections": section_map(labels),
        "contents": find_contents(pages),
    }
    if tables:
        record["tables"] = tables  # search still uses `pages`; reading a page shows this instead
    return record


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


class FileIndex:
    """One material's pages indexed for search: each word, with the pages that have it and how often.

    A subject's index is made of one of these per material, so a change to one material indexes that one
    again and leaves the others as they are. Each word keeps its pages in one array of numbers (page, count,
    page, count...), a fraction of the memory a table of words per page takes.
    """

    __slots__ = ("record", "lengths", "postings")

    def __init__(self, record: dict):
        self.record = record
        self.lengths = array("I")  # the number of words on each page, counted as search counts them
        self.postings: dict[str, array] = {}
        for n, text in enumerate(record["pages"]):
            length = 0
            # The words tokenize keeps, counted before the rest are left out: fewer to look at that way.
            for term, count in Counter(_words(text)).items():
                if term in _STOP or len(term) < 2:
                    continue
                length += count
                hits = self.postings.get(term)
                if hits is None:
                    hits = self.postings[term] = array("I")
                hits.append(n)
                hits.append(count)
            self.lengths.append(length)
            # Building takes about a second for a few big books, usually on a thread while the server streams
            # a reply and its voice. Stepping aside after each page lets those carry on as if nothing were
            # running; otherwise each of them waits its turn behind the build, again and again.
            time.sleep(0)


class MaterialIndex:
    """BM25 over every page of a subject's materials."""

    k1 = 1.4
    b = 0.75

    def __init__(self, sources: list):
        """sources: the subject's material records, in order, or for any of them its FileIndex already built."""
        self.files = [s if isinstance(s, FileIndex) else FileIndex(s) for s in sources]
        self.records = {f.record["id"]: f.record for f in self.files}
        self.page_count = sum(len(f.lengths) for f in self.files)
        self.avg_len = sum(sum(f.lengths) for f in self.files) / max(self.page_count, 1) or 1.0

    def resolve_file(self, ref: str) -> dict | None:
        """Find a file by id, exact name, or a unique partial name ("F2" -> FAR-F2-...)."""
        if not ref:
            return None
        ref_l = ref.lower().strip()
        if ref in self.records:
            return self.records[ref]
        for r in self.records.values():
            if r["name"].lower() == ref_l or Path(r["name"]).stem.lower() == ref_l:
                return r
        hits = [r for r in self.records.values() if ref_l in r["name"].lower()]
        if len(hits) == 1:
            return hits[0]
        # A short token such as "F2" should match "-F2-" but not "F20".
        pat = re.compile(rf"(?<![a-z0-9]){re.escape(ref_l)}(?![a-z0-9])")
        hits = [r for r in self.records.values() if pat.search(r["name"].lower())]
        return hits[0] if len(hits) == 1 else None

    def search(self, query: str, file_ref: str | None = None, limit: int = 6) -> list[dict]:
        # Each search word counts in whichever of its spellings the pages use (singular or plural).
        words = [[f for f in word_forms(t) if any(f in fi.postings for fi in self.files)]
                 for t in dict.fromkeys(tokenize(query))]
        words = [forms for forms in words if forms]
        if not words:
            return []
        only = None
        if file_ref:
            rec = self.resolve_file(file_ref)
            if rec is None:
                raise KeyError(file_ref)
            only = rec["id"]
        # Every page that has a search word, with how often it has each (its spellings together), and for each
        # word how many pages have it: what makes a word telling is how few pages of all the materials have it.
        found: dict[tuple[int, int], list[int]] = {}  # (material, page) -> the count of each search word
        weights = []
        total = max(self.page_count, 1)
        for i, forms in enumerate(words):
            d = 0
            for m, fi in enumerate(self.files):
                for f in forms:
                    hits = fi.postings.get(f)
                    if hits is None:
                        continue
                    for j in range(0, len(hits), 2):
                        row = found.get((m, hits[j]))
                        if row is None:
                            row = found[(m, hits[j])] = [0] * len(words)
                        if not row[i]:
                            d += 1
                        row[i] += hits[j + 1]
            weights.append(math.log(1 + (total - d + 0.5) / (d + 0.5)))
        scored = []
        for (m, n), row in found.items():
            fi = self.files[m]
            if only and fi.record["id"] != only:
                continue
            length = fi.lengths[n]
            score = 0.0
            for f, w in zip(row, weights):
                if f:
                    norm = f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * length / self.avg_len))
                    score += w * norm
            if score > 0:
                scored.append((score, m, n))
        scored.sort(key=lambda x: (-x[0], x[1], x[2]))  # best first; on a tie, in the materials' order
        # The snippet opens at the rarest search word the page has.
        rarest_first = [f for _, forms in sorted(zip(weights, words), key=lambda x: x[0], reverse=True) for f in forms]
        out = []
        for s, m, n in scored[:limit]:
            rec = self.files[m].record
            out.append({
                "file": rec["name"],
                "page": n + 1,
                "section": rec["labels"][n],
                "score": round(s, 2),
                "snippet": _snippet(rec["pages"][n], rarest_first),
            })
        return out

    def read(self, file_ref: str, start: int, end: int) -> str:
        rec = self.resolve_file(file_ref)
        if rec is None:
            raise KeyError(file_ref)
        n = rec["page_count"]
        start = max(1, min(start, n))
        end = max(start, min(end, n, start + MAX_READ_PAGES - 1))
        parts = []
        for i in range(start, end + 1):
            label = rec["labels"][i - 1]
            parts.append(f"=== {rec['name']} · page {i}/{n}" + (f" · {label}" if label else "") + " ===")
            table = (rec.get("tables") or {}).get(str(i))
            if table:
                parts.append("[This page has a table; its columns are spaced as printed.]")
                parts.append(table)
            else:
                parts.append(rec["pages"][i - 1] or "(no extractable text on this page: it may be a picture or a scan)")
        if end < n:
            parts.append(f"[Next page: {end + 1}]")
        return "\n".join(parts)


def _snippet(text: str, terms: list[str], width: int = 420) -> str:
    """A stretch of the page around the first of the terms (the most telling first) that it contains."""
    low = _THOUSANDS_RE.sub("", text.lower())
    best = None
    for t in terms:
        m = re.search(rf"\b{re.escape(t)}", low)
        if m:
            best = m.start()
            break
    if best is None:
        return re.sub(r"\s+", " ", text[:width])
    start = max(0, best - width // 3)
    chunk = re.sub(r"\s+", " ", text[start : start + width])
    return ("…" if start else "") + chunk + "…"
