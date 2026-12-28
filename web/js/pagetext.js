// The text of a page, laid out to be read. It is what the tutor reads; only the line ends of a printed page are taken out, so
// that it can be read at any width, and what was set in columns gets cells. Everything is put on the page as pieces of that
// text, by their places in it ([from, to]): so the marks of a search get in.

const ITEM = /^\s*(?:[•▪◦‣·*–-]|\(?(?:\d{1,3}|[a-zA-Z]|[ivx]{1,4})[.)])\s+/;
const LISTED = /(?:[.·…]\s?){3,}\s*[\divxl]+\s*$/i; // a line of a contents page: "Leases ....... 33"
const GAP = /\S {3,}\S/; // there is one between two columns
const FIGURE = /^[\s$€£¥(+−–-]*\d[\d\s.,]*[)%\s]*$/;
const BEFORE = /^[$€£¥(]+$/, BEHIND = /^[)%]+$/; // the signs of a figure, by themselves
const OVER = /[.!?:…]["'”’)\]]*\s*$/, BEGINS = /^\s*(["'“‘(\[]*[\p{Lu}\p{N}]\S*)/u; // a sentence's end; the first word of one
const bare = (words) => words.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");

// A page as a node. p: the page, as the server gives it; file: the one it is in; marks: what a search has found on it.
function textPage(p, file, marks) {
  const text = p.table ?? p.text, printed = file.kind === "pdf" && !p.by_claude, lines = [];
  for (const line of text.split("\n")) {
    const from = lines.length ? lines.at(-1)[1] + 1 : 0;
    lines.push([from, from + line.length]);
  }
  const page = { box: el("div", { class: "r-page" }), text, marks, printed, joins: printed || file.kind === "text",
    number: p.printed || null, bold: /\.(md|markdown)$/i.test(file.name),
    titles: new Set(file.outline.filter((e) => e.p === p.page).map((e) => bare(e.t))) };
  for (const part of partsOf(page, lines)) part.draw(page, part.lines);
  // Each paragraph runs the way that its first word is written. (A printed table keeps its columns where they are printed.)
  for (const node of page.box.querySelectorAll(`p, h3, h4, ${printed ? "th, td" : "table"}`)) node.dir = "auto";
  return page.box;
}

// The page cut up into tables and what is between them.
function partsOf(page, lines) {
  const { text } = page, line = (i) => (lines[i] ? text.slice(...lines[i]) : ""), parts = [];
  const rule = (i) => /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/.test(line(i)); // |---|---|, under a table's head
  const gap = (i) => GAP.test(line(i)), fence = (i) => page.bold && /^\s*(```|~~~)(?!.*\1)/.test(line(i)); // (around code)
  const add = (draw, from, to) => { if (to > from) parts.push({ draw, lines: lines.slice(from, to) }); };
  let from = 0, i = 0;
  while (i < lines.length) {
    let to = i;
    const end = fence(i) ? lines.findIndex((_, k) => k > i && fence(k)) : -1;
    if (end > 0) {
      add(putProse, from, i);
      add(putCode, i + 1, end);
      to = end + 1;
    } else if (!page.printed && line(i).includes("|") && line(i + 1).includes("|") && rule(i + 1)) {
      for (to = i + 2; line(to).includes("|");) to++;
      add(putProse, from, i);
      add(putTable, i, to);
    } else if (page.printed && gap(i)) {
      // Rows of figures, with a line or two between them that has no columns: a heading, an empty one.
      for (let k = i; k < lines.length && k <= to + 2; k++) if (gap(k)) to = k;
      to++;
      if (to - i > 1) {
        while (/^ {3,}\S/.test(line(to))) to++; // the end of the last row, where only one of its cells goes on
        add(putProse, from, i);
        add(putColumns, i, to);
      } else to = i;
    }
    if (to > i) from = i = to; else i++;
  }
  add(putProse, from, lines.length);
  return parts;
}

const put = (page, node, from, to) => markInto(node, page.text, from, to, page.marks);

function putProse(page, lines) {
  const { box, text } = page, long = (l) => l[1] - l[0], blank = (l) => !text.slice(...l).trim();
  const lengths = lines.map(long).filter((n) => n > 25).sort((a, b) => a - b);
  const usual = (share) => lengths[Math.floor(share * lengths.length)];
  const joins = page.joins && (page.printed || !(usual(0.9) > 120)); // (nobody breaks lines that late: each is a paragraph)
  // Whether the first word of the next line had still had room in this one. (By the number of letters, so roughly.)
  const room = (line, next) => long(line) + 1 + text.slice(...next).trim().split(/\s/)[0].length < 0.95 * usual(0.9);
  // In verse the lines are ended on purpose: in the middle of a sentence too the next word had room, or has a capital, again
  // and again. (Of made-up pages of prose in seven fonts, one in twenty had room in one line out of nine.)
  const within = lines.slice(1).map((next, i) => [lines[i], next]).filter(([line, next]) => !blank(line) && !blank(next)
    && !OVER.test(text.slice(...line)) && !ITEM.test(text.slice(...next)));
  const free = within.filter((both) => room(...both)).length;
  const capitals = within.filter(([, next]) => BEGINS.test(text.slice(...next))).length;
  const verse = (free > 2 && free >= within.length / 4) || (capitals > 3 && capitals >= 0.8 * within.length);
  // How long a line has to be for the next one to go on with it. (Elsewhere each line is a paragraph, or short and broken.)
  const full = !joins ? 80 : verse ? Infinity : 0.75 * usual(0.75) || Infinity;
  // A PDF doesn't say where a paragraph ends. It has where a sentence does and the next word had room in the line: with this,
  // 87 ends in 100 were found on made-up pages in five fonts, 71 without it.
  const ended = (line, next) => page.printed && OVER.test(text.slice(...line)) && BEGINS.test(text.slice(...next))
    && room(line, next);
  const heading = (l) => (page.printed ? page.titles.has(bare(text.slice(...l))) : /^#{1,6}\s/.test(text.slice(...l)));
  const folio = (l) => page.printed && text.slice(...l).trim() === page.number; // the page's number, at its head or foot
  const alone = (l) => heading(l) || folio(l);
  let run = [], gap = true;
  lines.forEach((line, i) => {
    if (blank(line)) { gap = true; return; }
    run.push(line);
    const next = lines[i + 1], apart = long(line) < full || LISTED.test(text.slice(...line));
    const ends = !joins || !next || blank(next) || apart || ended(line, next) || ITEM.test(text.slice(...next))
      || alone(line) || alone(next);
    if (!ends) return;
    const [from, to] = run[0], words = text.slice(from, to), item = words.match(ITEM), last = box.lastElementChild;
    if (heading(line) && run.length === 1) {
      const level = words.match(/^#+/)?.[0].length ?? 2;
      box.append(putBold(page, el(level < 3 ? "h3" : "h4"), from + (page.printed ? 0 : words.match(/^#+\s+/)[0].length), to));
    } else if (folio(line)) box.append(put(page, el("p", { class: "r-folio" }), from, to));
    else if (item) {
      const node = el("p", { class: "item", style: `--in: ${Math.min(4, Math.floor(words.search(/\S/) / 2))}` });
      const dash = !page.printed && /^\s*[-*]\s/.test(words);
      if (dash) node.append("• ");
      putRun(page, node, dash ? [[from + item[0].length, to], ...run.slice(1)] : run);
      box.append(node);
    } else if (run.length === 1 && apart) { // short lines keep their ends: an address, a calculation
      if (!gap && last?.className === "lines") last.append(el("br")); else box.append(el("p", { class: "lines" }));
      putBold(page, box.lastElementChild, from, to);
    } else box.append(putRun(page, el("p"), run));
    run = [];
    gap = false;
  });
}

// A paragraph out of its lines. A word cut in two at the end of one is put together again.
const HYPHENED = /(?:^|[^\p{L}])(?:non|self|off|on|up|long|short|well|high|low|cross|half|co|ex|re|pre|post)-$/iu;
function putRun(page, node, run) {
  const { text } = page;
  run.forEach(([from, to], i) => {
    while (/\s/.test(text[from] || "")) from++;
    while (to > from && /\s/.test(text[to - 1])) to--;
    const next = run[i + 1] ? text.slice(...run[i + 1]).trimStart() : "", line = text.slice(from, to);
    const cut = /\p{L}[-\u2010]$/u.test(line) && /^\p{Ll}/u.test(next);
    const oneWord = cut && !/-[\p{L}]+-$/u.test(line) && !HYPHENED.test(line); // (and not "cost-to-" or "non-")
    putBold(page, node, from, oneWord ? to - 1 : to);
    const one = (/\d[–-]$/.test(line) && /^\d/.test(next)) || BEFORE.test(line) || BEHIND.test(next); // "Day 1–" and "3"
    if (next && !cut && !one) node.append(" ");
  });
  return node;
}

// (Only a file in Markdown means anything by **two stars**.)
function putBold(page, node, start, to) {
  let from = start;
  for (const m of page.bold ? page.text.slice(start, to).matchAll(/\*\*(?=\S)(.+?)\*\*/g) : []) {
    const at = start + m.index;
    put(page, node, from, at);
    node.append(put(page, el("b"), at + 2, at + 2 + m[1].length));
    from = at + m[0].length;
  }
  return put(page, node, from, to);
}

// What is shown as it was typed, each letter in its place.
function putCode(page, lines) {
  const pre = el("pre");
  lines.forEach(([from, to], i) => { if (i) pre.append("\n"); put(page, pre, from, to); });
  page.box.append(sideways(pre));
}

// What stands in columns on a printed page. It gets cells, so that the words in them can be broken where there is room for
// them; or it stays as it is, where the columns aren't clear.
function putColumns(page, lines) {
  const { box, text } = page, tables = tablesIn(text, lines);
  if (tables) box.append(...tables.map((rows) => sideways(tableOf(page, rows))));
  else if (columnsOf(text, lines).length > 1) box.append(sideways(inLines(page, lines)));
  else putProse(page, lines); // words with wide spaces between them
}

// The tables in these lines, each as its rows: one, or several with an empty line between one and the next. Null if there is a
// part of them that isn't one.
function tablesIn(text, lines) {
  const tables = [], blank = (l) => !text.slice(...l).trim();
  for (let rest = lines; rest.length;) {
    let to = rest.length, rows = rowsIn(text, rest);
    while (!rows && to > 0) { // the longest that they begin with
      do to--; while (to > 0 && !blank(rest[to]));
      rows = to > 0 && rowsIn(text, rest.slice(0, to));
    }
    if (!rows) return null;
    tables.push(rows);
    rest = rest.slice(to + 1);
  }
  return tables;
}

// The rows of one table. Null if there is a gap in it that isn't one between two columns, or if most of the cells would be empty:
// that is a drawing, where each place means something. (Of the two ways to cut the lines, the one that leaves fewer cells empty
// is right.)
function rowsIn(text, lines) {
  if (lines.filter((l) => GAP.test(text.slice(...l))).length < 2) return null;
  const filled = (rows) => {
    const cells = rows.filter((r) => !r.across).flatMap((r) => r.cells);
    return cells.filter((c) => c.length).length / Math.max(1, cells.length);
  };
  const cuts = [inColumns(text, lines), inPairs(text, lines)].filter(Boolean).map((cut) => rowsOf(text, cut));
  const best = cuts.sort((a, b) => filled(b) - filled(a))[0];
  return best && filled(best) >= 0.5 ? best : null;
}

// Where the columns start and end, in characters: there are two empty ones or more between them, all the way down. (Not in a
// line without a gap: it may run across.)
function columnsOf(text, lines) {
  const used = [], columns = [];
  for (const [a, b] of lines) {
    if (GAP.test(text.slice(a, b))) for (let i = a; i < b; i++) if (text[i] !== " ") used[i - a] = true;
  }
  used.forEach((_, i) => {
    if (columns.length && i - columns.at(-1)[1] < 2) columns.at(-1)[1] = i + 1; else columns.push([i, i + 1]);
  });
  return columns;
}

// The pieces of text in a cell, each as [from, to]: one, or a figure with its sign apart from it ("$     240", "(170     )").
// Null if there is more in it: then it isn't one cell.
function piecesOf(text, from, to) {
  const all = [...text.slice(from, to).matchAll(/\S(?: {0,2}\S)*/g)].map((m) => [from + m.index, from + m.index + m[0].length]);
  return all.every((c, i) => !i || BEFORE.test(text.slice(...all[i - 1])) || BEHIND.test(text.slice(...c))) ? all : null;
}

// The lines cut into cells: { indent, cells: the pieces in each column, across: the words of a line that runs over several }, and
// null for an empty line. Null instead of them all if the columns aren't what they seem.
function inColumns(text, lines) {
  const columns = columnsOf(text, lines);
  if (columns.length < 2) return null;
  const cut = lines.map(([a, b]) => {
    const words = text.slice(a, b).trimEnd(), indent = words.search(/\S/);
    if (indent < 0) return null;
    if (GAP.test(words)) {
      return { indent, cells: columns.map(([from, to]) => piecesOf(text, Math.min(b, a + from), Math.min(b, a + to))) };
    }
    const at = Math.max(0, columns.findLastIndex(([from]) => from <= indent + 1)), all = [a + indent, a + words.length];
    return { indent, across: words.length > (columns[at + 1]?.[0] ?? Infinity) ? all : null,
      cells: columns.map((_, i) => (i === at ? [all] : [])) };
  });
  return cut.some((l) => l?.cells.includes(null)) ? null : cut;
}

// The same for a list with a number at the end of each line, wherever that stands: the contents of a book.
function inPairs(text, lines) {
  const cut = lines.map(([a, b]) => {
    const words = text.slice(a, b).trimEnd(), indent = words.search(/\S/), end = a + words.length;
    if (indent < 0) return null;
    const both = words.match(/^(.*\S) {3,}([\d.,]+|[ivxl]+)$/), name = piecesOf(text, a, both ? a + both[1].length : end);
    return { indent, cells: [name?.length === 1 ? name : null, both ? [[end - both[2].length, end]] : []] };
  });
  return cut.some((l) => l?.cells.includes(null)) ? null : cut;
}

// The rows of a table that was cut into cells. Words that were too long for their column go on in the line below. That line is a
// row of its own if it has a figure under a figure, or something where the row has nothing; and as a rule if it has something
// in the first column.
function rowsOf(text, cut) {
  const lots = cut.filter((l, i) => l && !cut[i - 1]).length, filled = cut.filter(Boolean);
  const spaced = lots > 2 && filled.length <= 3 * lots; // there is an empty line between one row and the next
  const isFigure = (cell) => FIGURE.test(saidIn(text, cell)), long = (c) => (c ? c[1] - c[0] : 0);
  const widths = filled[0].cells.map((_, i) => Math.max(...filled.map((l) => (l.across ? 0 : long(l.cells[i][0])))));
  const goesOn = (row, l) => {
    const at = l.cells.map((_, i) => i).filter((i) => l.cells[i].length), first = l.cells[0].length > 0;
    if (row.across || l.across) return false;
    if (at.some((i) => !row.cells[i].length || (isFigure(l.cells[i]) && isFigure(row.cells[i])))) return false;
    if (spaced && (!first || at.length === 1)) return true;
    return (spaced || !first) && at.some((i) => widths[i] >= 24 && long(row.cells[i].at(-1)) >= 0.8 * widths[i]);
  };
  const rows = [];
  cut.forEach((l, n) => {
    if (!l) return;
    if (cut[n - 1] && goesOn(rows.at(-1), l)) l.cells.forEach((cell, i) => rows.at(-1).cells[i].push(...cell));
    else rows.push({ ...l, spaced });
  });
  // A sign that has a column of its own belongs in the one beside it.
  const is = (cell, sign) => cell.every((c) => sign.test(text.slice(...c)));
  for (let i = widths.length - 2; i >= 0; i--) {
    const both = rows.filter((r) => r.cells[i].length && r.cells[i + 1].length);
    if (!both.length || !both.every((r) => is(r.cells[i], BEFORE) || is(r.cells[i + 1], BEHIND))) continue;
    for (const r of rows) r.cells.splice(i, 2, [...r.cells[i], ...r.cells[i + 1]]);
  }
  return rows;
}

const saidIn = (text, cell) => cell.map((c) => text.slice(...c)).join(" ");

function tableOf(page, rows) {
  const said = (cell) => saidIn(page.text, cell);
  const num = rows[0].cells.map((_, i) => {
    const filled = rows.filter((r) => !r.across).map((r) => said(r.cells[i])).filter((w) => /[^\s–—-]/.test(w)).slice(1);
    return filled.length > 0 && 2 * filled.filter((w) => FIGURE.test(w)).length >= filled.length;
  });
  // The columns are named by what is above the first figure (a year is no figure), or in a table of words by its first row.
  const first = rows.findIndex((r) => !r.across && r.cells.some((c) => FIGURE.test(said(c)) && !/^(?:19|20)\d\d$/.test(said(c))));
  const words = Number(rows[0].spaced && rows[0].cells.every((c) => c.length));
  const head = !num.includes(true) ? words : first <= 3 ? Math.max(0, first) : 0;
  // How far the first cells are moved in, as steps.
  const steps = [];
  for (const indent of rows.filter((r) => r.cells[0].length).map((r) => r.indent).sort((a, b) => a - b)) {
    if (!steps.length || indent > steps.at(-1) + 1) steps.push(indent);
  }
  const made = rows.map((r, n) => {
    const tag = n < head ? "th" : "td", scope = n < head ? "col" : null;
    const step = num[0] || !r.cells[0].length ? 0 : Math.min(4, steps.findLastIndex((s) => s <= r.indent));
    if (r.across) return el("tr", {}, put(page, el(tag, { colspan: num.length }), ...r.across));
    return el("tr", {}, ...r.cells.map((cell, i) => putRun(page, el(tag, { class: num[i] ? "num" : "", scope,
      style: !i && step > 0 ? `--in: ${step}` : null }), cell)));
  });
  return el("table", {}, head ? el("thead", {}, ...made.slice(0, head)) : null, el("tbody", {}, ...made.slice(head)));
}

// A table of figures as the page has it, each character in its column. What is empty from top to bottom is made narrow, so
// that more of it fits.
function inLines(page, lines) {
  const { text } = page, wide = Math.max(...lines.map(([a, b]) => b - a)), empty = Array(wide).fill(true);
  for (const [a, b] of lines) for (let i = a; i < b; i++) if (text[i] !== " ") empty[i - a] = false;
  const spans = []; // the columns of characters that stay: [from, to]
  let run = 3; // (3 of a gap do, and none before the first column)
  empty.forEach((is, i) => {
    run = is ? run + 1 : 0;
    if (run > 3) return;
    if (spans.at(-1)?.[1] === i) spans.at(-1)[1] = i + 1; else spans.push([i, i + 1]);
  });
  const pre = el("pre");
  lines.forEach(([a, b], n) => {
    if (n) pre.append("\n");
    for (const [from, to] of spans) if (a + from < b) put(page, pre, a + from, Math.min(b, a + to));
  });
  return pre;
}

// A table in Markdown: | a | b |
function putTable(page, lines) {
  const rows = lines.filter((_, i) => i !== 1).map(([from, to]) => {
    const cells = [], { text } = page;
    while (to > from && /\s/.test(text[to - 1])) to--;
    for (let at = from, i = from; i <= to; i++) {
      if (text[i] === "\\" && i < to) i++;
      else if (i === to || text[i] === "|") { cells.push([at, i]); at = i + 1; }
    }
    if (!text.slice(...cells[0]).trim()) cells.shift();
    if (text[to - 1] === "|") cells.pop();
    return cells;
  });
  const words = (c) => (c ? page.text.slice(...c).trim() : "");
  const right = (rows[0] || []).map((_, i) => {
    const filled = rows.slice(1).map((r) => words(r[i])).filter(Boolean);
    return filled.length > 0 && 2 * filled.filter((w) => FIGURE.test(w)).length >= filled.length;
  });
  const row = (cells, tag) => el("tr", {}, ...right.map((is, i) => {
    const node = el(tag, { class: is ? "num" : "", scope: tag === "th" ? "col" : null });
    if (cells[i]) {
      let [from, to] = cells[i];
      while (/\s/.test(page.text[from] || "") && from < to) from++;
      while (to > from && /\s/.test(page.text[to - 1])) to--;
      for (let i = from; i < to; i++) {
        if (page.text[i] === "\\" && page.text[i + 1] === "|") { put(page, node, from, i); from = i + 1; }
      }
      putBold(page, node, from, to);
    }
    return node;
  }));
  const head = rows[0]?.some((c) => words(c)) ? el("thead", {}, row(rows[0], "th")) : null;
  page.box.append(sideways(el("table", {}, head, el("tbody", {}, ...rows.slice(1).map((r) => row(r, "td"))))));
}

// What is wider than the page moves sideways by itself, with the arrow keys too.
function sideways(node) {
  for (const cell of node.querySelectorAll("td")) cell.classList.toggle("long", cell.textContent.length > 60);
  return el("div", { class: "r-wide", tabindex: "0", role: "region", "aria-label": "Table" }, node);
}
