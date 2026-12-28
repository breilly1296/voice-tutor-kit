"use strict";

// ---------------------------------------------------------------------------
// The reader: one file of the materials, a page at a time, as the tutor reads it and as it is printed. It takes the place of
// the list, and has an address of its own: #materials/<id>/p18 (see `opens` in base.js).
// ---------------------------------------------------------------------------

const reader = {
  id: null,          // the file that is open. null: the list is on show
  file: null,        // what is known of it (GET materials/<id>), once that is here
  shown: null,       // the page on show, as the server gave it
  as: "",            // and how the list described it then, to see that it has changed
  page: 0,
  asked: 0,          // counts the files opened and the pages turned to: an answer that comes too late is dropped
  pages: new Map(),  // the last few pages asked for, by number
  find: null,        // what is searched for in it: { q, exact, more, spots: [{ page, n }], at } (n: which mark on that page)
  finds: 0,
  typing: null,
  carry: "",         // the search in the list that led here
  parents: [],       // the contents: which heading each one is under (-1: none), by place in the list
  folds: new Map(),  // and which of them they opened or closed themselves
  chosen: -1,        // the heading they pressed, where several are on one page
  drafts: new Map(), // contents being put right, by file, until they are saved or given up
  opener: null,      // what was pressed to come here, and how far down the list was
  top: 0,
  fromList: false,
  marked: null,      // takes away the message about the place they marked last
  picked: "",        // the passage that was selected when Ask was pressed
  view: "",          // how the page is shown for now, whatever they chose last (see viewNow)
  prints: 0,         // counts the pages asked for as printed
};

const roomForBoth = matchMedia("(min-width: 1100px)"), roomBeside = matchMedia("(min-width: 801px)");
// Whether the contents stand beside the page from the start: where there is room, unless they have been closed.
const contentsBeside = () => roomBeside.matches && (reader.drafts.has(fileNow())
  || (kept("tutor.reader.contents", true) && reader.file.page_count > 1 && reader.file.outline.length > 1));
const readerAt = (rest = "") => materialsAt(`/materials/${reader.id}${rest}`);
const fileNow = () => `${state.subjectId}/${reader.id}`; // (a file of another subject may have the same id)

opens.materials = (rest) => {
  if (library.subject !== state.subjectId) renderMaterials(); // (the page opens with an address like that)
  const [id, place = ""] = rest.split("/"), page = Number(place.match(/^p(\d+)$/)?.[1]) || 0;
  if (!id) closeReader();
  else if (id === reader.id && reader.file) { if (page && page !== reader.page) turnTo(page); }
  else openReader(id, page);
};

async function openReader(id, page) {
  const ask = ++reader.asked, fromList = reader.fromList;
  if (!reader.id) Object.assign(reader, { opener: document.activeElement, top: scroller().scrollTop });
  Object.assign(reader, { id, file: null, shown: null, page: 0, find: null, chosen: -1, view: "", fromList: false });
  reader.pages.clear();
  reader.folds.clear();
  if (fromList) history.replaceState({ list: true }, ""); // Back leads to the list (see leaveReader)
  $("#library").classList.add("hidden");
  $("#view-materials").classList.add("reading");
  $("#reader").classList.remove("hidden");
  $("#reader").classList.add("opening");
  shown($("#readerTitle"), fileById(id)?.called || "");
  shown($("#readerWhat"), "");
  for (const box of document.querySelectorAll("#contents, #pageText")) box.replaceChildren();
  clearPrint();
  $("#findBox").value = reader.carry;
  sayFound();
  scroller().scrollTop = 0;
  if (page) pageOf(page).catch(() => {}); // on its way already while the rest is asked for
  let file;
  try {
    file = await api(readerAt());
  } catch (err) {
    const gone = err.status === 404;
    if (ask === reader.asked) sayGone(gone ? "This file isn't in this subject any more." : plain(err), !gone);
    return;
  }
  if (ask !== reader.asked) return;
  takeFile(file);
  $("#reader").classList.remove("opening");
  showContents(contentsBeside());
  $("#pageText").focus({ preventScroll: true });
  await turnTo(page || kept("tutor.reader.places", {})[fileNow()] || file.position?.page || 1, { first: true });
  if (reader.carry) findWords({ carried: true });
  reader.carry = "";
}

// What is known of the file: at first, and again when it has changed.
function takeFile(file) {
  reader.file = file;
  reader.as = asListed(file);
  shown($("#readerTitle"), file.called);
  $("#readerTitle").title = file.name;
  $("#pageOf").textContent = `of ${file.page_count.toLocaleString()}`;
  $("#printedPart").classList.toggle("hidden", !file.printed);
  $("#reader").classList.toggle("one", file.page_count === 1);
  $("#contentsBtn").classList.toggle("hidden", file.page_count === 1 && file.outline.length < 2);
  $("#readerViews").classList.toggle("hidden", !file.as_printed);
  $("#hereBtn").classList.toggle("hidden", !isReading(file));
  $("#pagePrint").classList.toggle("hidden", !file.as_printed);
  $("#readerMore button").setAttribute("aria-label", `What to do with ${file.called}`);
  drawViews();
  drawContents();
}

const asListed = (m) => JSON.stringify([m.called, m.role, m.digest, m.read_at, m.page_count, m.headings, m.position,
  m.read_by?.pages?.length, m.text]);

// The list has been asked for again (see loadLibrary): the file that is open may have changed, or be gone.
async function readerFile() {
  if (!reader.file || !library.data) return;
  const now = fileById(reader.id), ask = reader.asked;
  if (!now || library.going.has(reader.id)) { sayGone(`${reader.file.called} isn't here any more.`); return; }
  if (asListed(now) === reader.as) {
    if (reader.shown) drawNote(reader.shown); // (Claude may be reading this very page)
    return;
  }
  const file = await api(readerAt()).catch(() => null); // (no answer: the next look asks again)
  if (!file || ask !== reader.asked) return;
  reader.pages.clear();
  takeFile(file);
  await turnTo(Math.min(reader.page, file.page_count), { stay: true });
  if (reader.find) findWords({ jump: false });
}

function sayGone(words, again = false) {
  reader.asked++;
  reader.file = null;
  $("#reader").classList.remove("opening");
  $("#reader").classList.add("gone");
  $("#contents").replaceChildren();
  clearPrint();
  shown($("#readerWhat"), "");
  const { id, page } = reader, retry = () => { $("#reader").classList.remove("gone"); openReader(id, page); };
  $("#pageText").replaceChildren(el("div", { class: "r-note" }, el("p", {}, words), el("div", { class: "acts" },
    again ? el("button", { onclick: retry }, "Try again") : null, el("button", { onclick: leaveReader }, "All files"))));
}

// Back to the list, as it was left. A step back where they came from there, so that Back doesn't lead here again.
function leaveReader() {
  if (!history.state?.list) { showView("materials", { rest: "" }); return; }
  history.back();
  closeReader();
}

function closeReader() {
  if (!reader.id) return;
  const id = reader.id;
  Object.assign(reader, { id: null, file: null, shown: null, find: null, carry: "" });
  reader.asked++;
  clearTimeout(reader.typing);
  $("#reader").classList.add("hidden");
  $("#reader").classList.remove("gone", "opening", "finding");
  clearPrint(); // (the browser's own viewer of PDFs takes a lot of memory)
  $("#view-materials").classList.remove("reading");
  $("#library").classList.remove("hidden");
  if (state.view !== "materials") return;
  scroller().scrollTop = reader.top;
  const row = [...$("#fileList").children].find((r) => r.dataset.key === id);
  const there = (node) => node?.isConnected && node !== document.body && node.getClientRects().length > 0;
  ([reader.opener, row?.at.name].find(there) || $("#libTitle")).focus({ preventScroll: true });
}

// ---------------------------------------------------------------------------
// Turning pages
// ---------------------------------------------------------------------------

function pageOf(n) {
  let page = reader.pages.get(n);
  if (!page) {
    page = api(readerAt(`/pages/${n}`));
    reader.pages.set(n, page);
    page.catch(() => reader.pages.delete(n));
    if (reader.pages.size > 12) reader.pages.delete(reader.pages.keys().next().value);
  }
  return page;
}

// spot: the mark on the page to go to. stay: the page has changed, not the place in it. first: the file was just opened.
async function turnTo(n, { spot = null, stay = false, first = false } = {}) {
  const f = reader.file, ask = ++reader.asked;
  n = Math.max(1, Math.min(n, f.page_count));
  const turned = n !== reader.page;
  reader.page = n;
  if (f.outline[reader.chosen]?.p !== n) reader.chosen = -1;
  const list = history.state?.list, places = kept("tutor.reader.places", {});
  setAddress("materials", `${reader.id}/p${n}`);
  if (list && state.view === "materials") history.replaceState({ list }, "");
  delete places[fileNow()]; // the last ones read are kept, at the end
  keep("tutor.reader.places", Object.fromEntries([...Object.entries(places), [fileNow(), n]].slice(-100)));
  drawPager();
  markChapter();
  let p;
  try {
    p = await pageOf(n);
  } catch (err) {
    if (ask !== reader.asked) return;
    reader.shown = null;
    $("#pageText").replaceChildren(el("div", { class: "r-note" }, el("p", {}, `Page ${n} couldn't be opened. ${plain(err)}`),
      el("div", { class: "acts" }, el("button", { onclick: () => turnTo(n) }, "Try again"))));
    return;
  }
  if (ask !== reader.asked) return;
  reader.shown = p;
  drawPage(p);
  if (!stay && (turned || spot == null)) for (const box of [$("#pageText"), $(".r-body")]) box.scrollTop = 0;
  if (spot != null) showSpot(spot);
  if (turned && !first) $("#readerSaid").textContent = `Page ${n} of ${f.page_count}`;
  $("#pageText").setAttribute("aria-label", `${f.called}, page ${n}`);
  drawPrint();
  if (n < f.page_count) pageOf(n + 1).catch(() => {}); // the next one is there when it is wanted
}

const turn = (by) => {
  const f = reader.file, n = reader.page + by;
  if (f && n >= 1 && n <= f.page_count) turnTo(n);
};

function drawPager() {
  const f = reader.file, n = reader.page;
  $("#pageBox").value = n;
  $("#printedBox").value = f.printed?.[n - 1] || "";
  for (const b of document.querySelectorAll("#reader [data-turn]")) {
    const to = n + Number(b.dataset.turn), there = to >= 1 && to <= f.page_count;
    // (Switched off, a button would drop the keyboard's focus at the last page.)
    b.setAttribute("aria-disabled", String(!there));
    const words = b.querySelector("span");
    if (words) { words.textContent = there ? `Page ${to}` : b.dataset.turn > 0 ? "Last page" : "First page"; }
  }
  const here = $("#hereBtn"), at = f.position?.page === n;
  here.textContent = at ? "You're here" : "I'm here";
  here.setAttribute("aria-disabled", String(at));
}

// To the page whose number was typed into one of the two boxes. Says whether there is one.
function goToPage(box) {
  const f = reader.file, printed = box.id === "printedBox", typed = box.value.trim();
  const plain = (number) => number.toLowerCase().replace(/[\u2010-\u2013]/g, "-"); // (no key has the dash of a book's "3–12")
  const n = printed ? f.printed.findIndex((p) => plain(p) === plain(typed)) + 1 : Math.round(Number(typed));
  if (n >= 1 && n <= f.page_count) { turnTo(n); return true; }
  notify(printed ? `No page has “${typed}” printed on it.` : `This file has ${pageCount(f.page_count)}.`,
    { kind: "error" });
  drawPager();
  return false;
}

function drawPage(p) {
  const text = textPage(p, reader.file, marksOn(p.page, p.table ?? p.text));
  $("#pageText").replaceChildren(el("div", { class: "r-note hidden" }), text);
  drawNote(p);
}

// What there is to know of this page, above its text.
function drawNote(p) {
  const f = reader.file, box = $("#pageText .r-note"), words = (p.table ?? p.text).trim(), acts = [];
  if (!box) return;
  const busy = ["reading_scan", "reading", "waiting"];
  const job = library.data?.jobs.find((j) => j.material === reader.id && busy.includes(j.state));
  let said = "";
  if (p.damaged) said = "This page is damaged and couldn't be read.";
  else if (p.picture && f.kind !== "pdf") {
    said = "This page is a picture, which the tutor can't see. Save the file as a PDF and add that: it can look at it there.";
  } else if (p.picture && !f.as_printed) {
    said = `${words ? "Most of this" : "This"} page is a picture, which the tutor can't see: the PDF itself isn't here. Add the `
      + "file again, and it can look at it.";
  } else if (p.picture) {
    said = !words ? "This page is a picture. The tutor can look at it, but can't search it."
      : "Most of this page is a picture. The tutor can look at it, but can only search the words below.";
  } else if (!words) said = f.kind === "pdf" ? "This page is blank." : "There is nothing on this page.";
  else if (p.odd) said = "Some characters on this page may be wrong.";
  else if (p.by_claude) said = "Claude wrote this page out from the picture.";
  if ((p.picture || (p.odd && words)) && f.as_printed && !job) {
    acts.push({ word: priced("Read it with Claude", library.data?.page_dollars), work: () => readPages(f, [p.page]) });
  }
  if (job?.state === "reading_scan" && job.wanted?.includes(p.page)) said = `${said} Claude is reading it now.`;
  if ((p.damaged || p.picture || p.odd) && f.as_printed && !shows("print")) {
    acts.push({ word: "See it as printed", work: async () => showAs("print", true) });
  }
  const now = JSON.stringify([said, acts.map((a) => a.word)]);
  if (box.dataset.now === now) return;
  box.dataset.now = now;
  box.classList.toggle("hidden", !said);
  box.classList.toggle("quiet", !acts.length && !p.damaged);
  box.replaceChildren(el("p", {}, said), ...(acts.length ? [el("div", { class: "acts" },
    ...acts.map((a) => el("button", { class: "small", onclick: (e) => act(e.currentTarget, a.work) }, a.word)))] : []));
}

// ---------------------------------------------------------------------------
// The page as printed, and how the two are shown
// ---------------------------------------------------------------------------

// "text", "print" or "both": as they last chose, as far as the window has room for it.
function viewNow() {
  if (!reader.file?.as_printed) return "text";
  const chosen = reader.view || kept("tutor.reader.view", "both");
  return chosen === "both" && !roomForBoth.matches ? "text" : chosen;
}
const shows = (what) => [what, "both"].includes(viewNow());

function showAs(view, once = false) {
  reader.view = once ? view : "";
  if (!once) keep("tutor.reader.view", view);
  drawViews();
  if (reader.shown) drawNote(reader.shown);
  drawPrint();
}

function drawViews() {
  const now = viewNow();
  $("#reader").dataset.view = now;
  for (const b of document.querySelectorAll("#readerViews button")) b.setAttribute("aria-pressed", String(b.dataset.view === now));
}

// The browser's own viewer shows it, in a frame that takes the old one's place when it is ready. (A new frame each time:
// another address in the same one would be a step for Back.) The address says which file it is: the browser keeps a page
// for a while, and another file may take this one's place.
async function drawPrint() {
  const box = $("#pagePrint"), n = reader.page, src = readerAt(`/pages/${n}.pdf?v=${reader.file?.digest || ""}`);
  drawViews();
  if (!shows("print")) { clearPrint(); return; }
  if (box.dataset.src === src) return;
  box.dataset.src = src;
  const ask = ++reader.prints, here = () => ask === reader.prints;
  if (!navigator.pdfViewerEnabled) { // most phones
    const open = el("a", { class: "button", href: src, target: "_blank", rel: "noopener" }, "Open this page");
    box.replaceChildren(el("div", { class: "r-note" }, el("p", {}, "This browser can't show the page here."), open));
    return;
  }
  box.classList.toggle("turning", !!box.firstChild); // what it shows is another page for now
  if (box.firstChild) await new Promise((done) => setTimeout(done, 120)); // not each of the pages that are leafed through
  if (!here()) return;
  try { // asked for here first: what is wrong comes in words, and the frame has it from the browser's own store
    const res = await fetch(src);
    if (!res.ok) throw await refusal(res);
    await res.blob();
  } catch (err) {
    if (!here()) return;
    box.classList.remove("turning");
    box.replaceChildren(el("div", { class: "r-note" }, el("p", {}, plain(err))));
    return;
  }
  if (!here()) return;
  const frame = el("iframe", { src: `${src}#toolbar=0&navpanes=0&view=FitH`, title: `Page ${n} as printed`, class: "loading" });
  frame.addEventListener("load", async () => {
    // The viewer is there, and paints the page now.
    await new Promise((done) => setTimeout(done, 300));
    if (!here()) { frame.remove(); return; }
    for (const old of [...box.children]) if (old !== frame) old.remove();
    frame.classList.remove("loading");
    box.classList.remove("turning");
  });
  box.append(frame);
}

function clearPrint() {
  const box = $("#pagePrint");
  reader.prints++; // what is on its way isn't wanted any more
  box.replaceChildren();
  box.classList.remove("turning");
  delete box.dataset.src;
}

// ---------------------------------------------------------------------------
// The contents
// ---------------------------------------------------------------------------

function showContents(on) {
  $("#reader").classList.toggle("with-contents", on);
  $("#contentsBtn").setAttribute("aria-expanded", String(on));
  if (on) markChapter();
}

// The heading a page belongs to: the one they pressed, the first one on it, or the last one before it. -1: it is before the first.
function chapterAt(n) {
  const { outline } = reader.file, first = outline.findIndex((e) => e.p === n);
  return reader.chosen >= 0 ? reader.chosen : first >= 0 ? first : outline.findLastIndex((e) => e.p < n);
}

function drawContents() {
  const box = $("#contents"), { outline } = reader.file, head = el("h3", {}, "Contents");
  if (reader.drafts.has(fileNow())) { drawDraft(); return; }
  reader.parents = outline.map((e, i) => outline.findLastIndex((x, k) => k < i && x.l < e.l));
  const inside = new Set(reader.parents), depth = [];
  const rows = outline.map((e, i) => {
    const up = reader.parents[i];
    depth.push(up < 0 ? 0 : depth[up] + 1); // (a section with no chapter above it stands at the edge)
    const flip = () => { reader.folds.set(i, fold.getAttribute("aria-expanded") !== "true"); foldContents(); };
    const fold = inside.has(i) ? el("button", { class: "ghost r-fold", "aria-label": `What is in ${e.t}`, onclick: flip }) : null;
    if (fold) fold.innerHTML = '<svg viewBox="0 0 16 16" width="12" height="12" aria-hidden="true"><path fill="none" '
      + 'stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" d="m6 3.5 5 4.5-5 4.5"/></svg>';
    return el("li", { style: `--level: ${depth[i]}` }, fold, el("a", { href: `#materials/${reader.id}/p${e.p}`, "data-i": i },
      el("span", { dir: "auto" }, e.t), el("span", { class: "r-num" }, String(e.p))));
  });
  box.replaceChildren(head, rows.length ? el("ul", {}, ...rows)
    : el("p", { class: "muted small" }, "This file has no list of what is in it."),
  el("button", { class: "small r-fix", onclick: editContents }, rows.length ? "Fix the contents" : "Make one"));
  markChapter();
}

// A long list shows its chapters, and what is in the one they are in.
function foldContents() {
  const { outline } = reader.file, up = reader.parents, chain = new Set();
  for (let i = chapterAt(reader.page); i >= 0; i = up[i]) chain.add(i);
  const open = (i) => reader.folds.get(i) ?? (outline.length <= 40 || chain.has(i));
  [...document.querySelectorAll("#contents li")].forEach((row, i) => {
    let above = up[i];
    while (above >= 0 && open(above)) above = up[above];
    row.classList.toggle("hidden", above >= 0);
    row.querySelector(".r-fold")?.setAttribute("aria-expanded", String(open(i)));
  });
}

function markChapter() {
  if (!reader.file) return;
  const at = chapterAt(reader.page), entry = reader.file.outline[at];
  shown($("#readerWhat"), entry?.t || FILE_ROLES[reader.file.role]?.[0] || "");
  if (reader.drafts.has(fileNow())) return;
  foldContents();
  for (const a of document.querySelectorAll("#contents a")) {
    const here = Number(a.dataset.i) === at;
    if (here) a.setAttribute("aria-current", "true"); else a.removeAttribute("aria-current");
    if (here && a.getClientRects().length) a.scrollIntoView({ block: "nearest" });
  }
}

function editContents() {
  reader.drafts.set(fileNow(), reader.file.outline.map((e) => ({ ...e })));
  drawDraft();
  $("#contents").scrollTop = 0;
  $("#contents input")?.focus({ preventScroll: true });
}

const LEVELS = ["Chapter", "Section", "Part of a section", "Below that", "Level 5", "Level 6"];
const plainButton = (words, onclick, more = {}) => el("button", { type: "button", class: "small", onclick, ...more }, words);

// The contents being put right: a heading's words, its page and how deep it is, one more, one less.
function drawDraft() {
  const f = reader.file, id = fileNow(), draft = reader.drafts.get(id), mine = f.outline_from === "learner";
  const said = el("p", { class: "problem", role: "alert" }), at = readerAt();
  const giveUp = () => { reader.drafts.delete(id); drawContents(); $("#contents .r-fix").focus({ preventScroll: true }); };
  const put = async (outline) => {
    await api(at, { method: "PATCH", json: { outline } });
    const file = await api(at);
    if (id === fileNow()) takeFile(file);
    loadLibrary();
  };
  const save = async (outline) => {
    await put(outline);
    if (id === fileNow()) giveUp(); else reader.drafts.delete(id);
    notify(outline.length ? "The contents are saved." : "The contents have been worked out again.",
      { undo: () => put(mine ? f.outline : []) });
  };

  const row = (e) => {
    const heading = el("input", { value: e.t, maxlength: "200", "aria-label": "Heading" });
    const number = el("input", { value: e.p, inputmode: "numeric", maxlength: "6" });
    heading.addEventListener("input", () => { e.t = heading.value; });
    number.addEventListener("input", () => { e.p = Number(number.value); });
    const deep = () => { e.l = Number(level.value); node.style.setProperty("--level", e.l - 1); };
    const level = el("select", { "aria-label": `How deep ${e.t || "this heading"} is`, onchange: deep },
      ...LEVELS.map((word, i) => el("option", { value: i + 1 }, word)));
    level.value = e.l;
    const out = () => {
      const near = node.nextElementSibling || node.previousElementSibling;
      draft.splice(draft.indexOf(e), 1);
      node.remove();
      (near?.querySelector("input") || add).focus({ preventScroll: true });
    };
    const node = el("li", { style: `--level: ${e.l - 1}` }, heading, el("div", { class: "row" }, el("label", {}, "Page ", number),
      level, plainButton("Remove", out, { "aria-label": `Take ${e.t || "this heading"} out` })));
    return Object.assign(node, { entry: e, heading, number });
  };
  const list = el("ul", { class: "r-draft" }, ...draft.map(row));
  const addOne = () => {
    const e = { t: reader.shown?.label || "", p: reader.page, l: 1 }, after = draft.findIndex((x) => x.p > e.p), node = row(e);
    draft.splice(after < 0 ? draft.length : after, 0, e);
    list.insertBefore(node, after < 0 ? null : list.children[after]);
    node.scrollIntoView({ block: "nearest" });
    node.heading.select();
  };
  const check = (ev) => {
    ev.preventDefault();
    const onPage = (n) => Number.isInteger(n) && n >= 1 && n <= f.page_count;
    const bad = [...list.children].find(({ entry: e }) => !e.t.trim() || !onPage(e.p)), nameless = bad && !bad.entry.t.trim();
    said.textContent = !bad ? "" : nameless ? "A heading needs words." : `Its page is a number from 1 to ${f.page_count}.`;
    if (bad) { (nameless ? bad.heading : bad.number).select(); return; }
    act(done, () => save(draft.map(({ t, p, l }) => ({ t: t.trim(), p, l }))), { say: (words) => { said.textContent = words; } });
  };
  const add = plainButton("Add a heading for this page", addOne), done = el("button", { class: "small" }, "Save");
  const again = plainButton("Work them out from the file again", () => act(again, () => save([])));
  $("#contents").replaceChildren(el("h3", {}, "Fix the contents"), el("form", { novalidate: "", onsubmit: check },
    el("div", { class: "r-draft-acts" }, add, done, plainButton("Cancel", giveUp, { class: "small ghost" })), said, list,
    mine ? again : null));
}

// ---------------------------------------------------------------------------
// Searching in the file
// ---------------------------------------------------------------------------

// jump: go to the first place from here on. (Not when the same words are only looked for again.) carried: they come from the
// search in the list, which has led to this page and finds more than the very words. So it stays on the page, and says nothing
// if they aren't there.
async function findWords({ jump = true, carried = false } = {}) {
  const q = $("#findBox").value.trim(), ask = ++reader.finds, id = reader.id;
  clearTimeout(reader.typing);
  if (!q) { stopFinding(); return; }
  let d;
  try { d = await api(readerAt(`/find?q=${encodeURIComponent(q)}`)); } catch (err) {
    if (ask === reader.finds) { reader.find = { q, spots: [], trouble: plain(err) }; sayFound(); }
    return;
  }
  if (ask !== reader.finds || id !== reader.id || !reader.file) return;
  // Word for word, each place is a stop. Where only pages were found that have all the words, each page is one.
  const spots = d.pages.flatMap((p) => (d.exact ? p.marks : p.marks.slice(0, 1)).map((mark, n) => ({ page: p.page, n, mark })))
    .filter(({ mark }) => mark.length < 3);
  if (carried && !spots.length) { $("#findBox").value = ""; stopFinding(); return; }
  const from = spots.findIndex((s) => s.page >= reader.page), was = reader.find?.at ?? 0;
  reader.find = { ...d, spots, quiet: carried, at: jump ? Math.max(0, from) : Math.min(was, spots.length - 1),
    marks: new Map(d.pages.map((p) => [p.page, p.marks])) };
  sayFound();
  const goes = jump && spots.length && (!carried || spots[reader.find.at].page === reader.page);
  if (goes) showFind(); else if (reader.shown) drawPage(reader.shown);
  if (!spots.length) adviseOn(q, ask);
}

function stopFinding() {
  reader.finds++;
  const was = reader.find;
  reader.find = null;
  sayFound();
  if (was && reader.shown) drawPage(reader.shown);
}

function showFind() {
  const { page, n } = reader.find.spots[reader.find.at];
  sayFound();
  if (page !== reader.shown?.page || page !== reader.page) { turnTo(page, { spot: n }); return; }
  drawPage(reader.shown);
  showSpot(n);
}

function stepFind(by) {
  const f = reader.find;
  if ($("#findBox").value.trim() !== (f?.q ?? "")) { findWords(); return; } // typed and sent before the pause was over
  if (!f?.spots.length) return;
  // From where they are now: they may have turned the page since.
  const n = reader.page, last = f.spots.length - 1;
  if (f.spots[f.at].page !== n) {
    const next = by > 0 ? f.spots.findIndex((s) => s.page >= n) : f.spots.findLastIndex((s) => s.page <= n);
    f.at = next >= 0 ? next : by > 0 ? 0 : last;
  } else f.at = (f.at + by + last + 1) % (last + 1);
  showFind();
}

function marksOn(n, text) {
  const marks = reader.find?.marks?.get(n);
  return marks ? places(text, marks) : [];
}

function showSpot(n) {
  const nodes = [...document.querySelectorAll(`#pageText mark[data-n="${n}"]`)];
  for (const node of nodes) node.classList.add("on");
  if (!nodes.length) return;
  if (viewNow() === "print") showAs("text", true); // the printed page can't be marked
  nodes[0].scrollIntoView({ block: "center", inline: "nearest" });
}

function sayFound() {
  const f = reader.find, said = $("#findSaid"), none = $("#findNone"), typed = !!$("#findBox").value.trim();
  $("#reader").classList.toggle("finding", typed);
  const many = f?.spots.length, words = [];
  said.textContent = !f || f.trouble ? "" : !many ? "Not found" : `${f.at + 1} of ${many}${f.more ? "+" : ""}`;
  for (const b of document.querySelectorAll("#findForm [data-find]")) b.classList.toggle("hidden", !many);
  if (f?.trouble) words.push(el("p", { class: "problem" }, `The search didn't work. ${f.trouble}`));
  else if (f && !many) words.push(el("p", {}, `“${f.q}” isn't in this file.`));
  else if (f && !f.exact && !f.quiet) {
    const has = f.pages.length === 1 ? "One page has" : `${f.pages.length} pages have`;
    words.push(el("p", {}, `Nowhere do these words stand together. ${has} them all.`));
  }
  none.classList.toggle("hidden", !words.length);
  none.replaceChildren(...words);
}

// Nothing has the words as they were typed: the tutor's own search may know another spelling, or the pages they are after.
async function adviseOn(q, ask) {
  const d = await api(materialsAt(`/materials/search?limit=3&file=${reader.id}&q=${encodeURIComponent(q)}`)).catch(() => null);
  if (!d || ask !== reader.finds) return;
  const near = Object.values(d.near || {}).flat(), more = [], instead = (w) => { $("#findBox").value = w; findWords(); };
  const press = (words, work) => el("button", { class: "link", onclick: work }, words);
  if (near.length) more.push(" Did you mean ", ...near.flatMap((w, i) => [i ? " or " : "", press(w, () => instead(w))]), "?");
  else if (d.hits.length && !d.weak) {
    const pages = d.hits.flatMap((h, i) => [i ? ", " : "", press(`page ${h.page}`, () => turnTo(h.page))]);
    more.push(" The tutor would look on ", ...pages, ".");
  }
  $("#findNone p")?.append(...more);
}

// ---------------------------------------------------------------------------
// What can be done with a page
// ---------------------------------------------------------------------------

// How far they have read: the tutor gives nothing away after it.
async function markHere() {
  const f = reader.file, page = reader.page, was = f.position, base = materialsAt("/materials/");
  if (was?.page === page) return;
  const put = (id, to) => api(base + id, { method: "PATCH", json: { position: to ? { page: to } : null } });
  const others = library.data?.items.filter((m) => m.position && m.id !== f.id) || [];
  await put(f.id, page);
  await loadLibrary();
  // In a book of several files, a place in a later one no longer holds. (See ingest.describe.)
  const lost = others.filter((m) => !fileById(m.id)?.position);
  reader.marked?.(); // what it offered to undo is past
  reader.marked = notify(`You've read up to page ${page}. The tutor gives nothing away after it.`, { undo: async () => {
    await put(f.id, was?.page);
    for (const m of lost) await put(m.id, m.position.page);
    await loadLibrary();
  } });
}

// A passage selected in the page's text, to ask about.
function selected() {
  const chosen = getSelection(), page = $("#pageText .r-page");
  const [from, to] = [chosen.anchorNode, chosen.focusNode].map((node) => !!node && !!page?.contains(node));
  if (!from && !to) return "";
  if (!from || !to) { // it goes on behind the page's last word, as with three clicks on that: only what is on the page counts
    const { anchorNode, anchorOffset, focusNode, focusOffset } = chosen;
    const [node, offset] = from ? [anchorNode, anchorOffset] : [focusNode, focusOffset];
    const after = page.compareDocumentPosition(from ? focusNode : anchorNode) & Node.DOCUMENT_POSITION_FOLLOWING;
    chosen.setBaseAndExtent(node, offset, page, after ? page.childNodes.length : 0);
  }
  const words = [...chosen.toString().replace(/\s+/g, " ").trim()]; // (whole letters: half of one can't be sent)
  return words.length > 600 ? `${words.slice(0, 600).join("")}…` : words.join("");
}

function openAsk() {
  const f = reader.file, n = reader.page;
  if (!f) return;
  reader.picked ||= selected();
  $("#askTitle").textContent = `Ask about page ${n} of ${f.called}`;
  $("#askQuote").textContent = reader.picked;
  $("#askQuote").classList.toggle("hidden", !reader.picked);
  const where = sessionOpen() ? "This goes into the session you have open." : "This starts a session with the tutor.";
  $("#askHint").textContent = `${where} Leave the box empty to talk about the ${reader.picked ? "passage" : "page"} as a whole.`;
  $("#askBox").value = "";
  openDialog($("#askDlg"));
  $("#askBox").focus();
}

function askAboutPage() {
  const f = reader.file, n = reader.page, printed = f.printed?.[n - 1], asked = $("#askBox").value.trim();
  const picked = reader.picked, passage = picked && `"${picked}"`;
  const where = `p. ${n}${printed && printed !== String(n) ? ` (printed ${printed})` : ""} of "${f.called}"`;
  $("#askDlg").close();
  askTutor(asked ? `About ${where}${picked ? `, where it says ${passage}` : ""}: ${asked}`
    : picked ? `I'd like to talk about this passage on ${where}: ${passage}` : `I'd like to talk about ${where}.`);
}

// ---------------------------------------------------------------------------

function onReaderKey(e) {
  if (e.defaultPrevented || !reader.id || state.view !== "materials" || document.querySelector("dialog[open]")) return;
  if (e.ctrlKey || e.metaKey || e.altKey || isTyping(e)) return;
  const wide = e.target.closest?.(".r-wide"), moves = wide && wide.scrollWidth > wide.clientWidth; // (a table that does too)
  const text = $("#pageText"), atEnd = text.scrollTop + text.clientHeight >= text.scrollHeight - 2;
  // With the keyboard nowhere (a page just opened, a press beside everything), the keys that scroll are for the page's text.
  if (document.activeElement === document.body) text.focus({ preventScroll: true });
  const over = !roomBeside.matches && $("#reader").classList.contains("with-contents");
  if (e.key === "ArrowLeft" && !moves) turn(-1);
  else if (e.key === "ArrowRight" && !moves) turn(1);
  else if (e.key === "PageDown" && text.contains(document.activeElement) && atEnd) turn(1);
  else if (e.key === "/") openFind();
  else if (e.key === "Escape" && over) { showContents(false); $("#contentsBtn").focus(); }
  else if (e.key === "Escape") leaveReader();
  else return;
  e.preventDefault();
}

function openFind() {
  $("#reader").classList.add("find-open");
  $("#findOpen").setAttribute("aria-expanded", "true");
  $("#findBox").focus();
  $("#findBox").select();
}

function closeFind() {
  $("#findBox").value = "";
  stopFinding();
  $("#reader").classList.remove("find-open");
  $("#findOpen").setAttribute("aria-expanded", "false");
  $("#pageText").focus({ preventScroll: true });
}

function wireReader() {
  const { open, ...others } = { ...FILE_ACTS, remove: ["Remove", (m) => { leaveReader(); removeFile(m); }] };
  $("#readerMore").append(...fileMenu(() => fileById(reader.id) || reader.file, others));
  const elsewhere = (e) => e.ctrlKey || e.metaKey || e.shiftKey; // (a link opened in another tab or window)
  $("#library").addEventListener("click", (e) => {
    if (e.target.closest('a[href^="#materials/"]')) reader.fromList = !elsewhere(e);
  });
  $("#readerBack").addEventListener("click", leaveReader);
  for (const b of document.querySelectorAll("#reader [data-turn]")) b.addEventListener("click", () => turn(Number(b.dataset.turn)));
  $("#pageForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const box = document.activeElement;
    if (!reader.file) return;
    if (box.matches("#pageBox, #printedBox") && !goToPage(box)) box.select(); else $("#pageText").focus({ preventScroll: true });
  });
  for (const box of document.querySelectorAll("#pageBox, #printedBox")) {
    let typed = false;
    box.addEventListener("focus", () => { typed = false; box.select(); });
    box.addEventListener("input", () => { typed = true; });
    // An iPhone's number pad has no Enter: its "Done" leaves the box, and nothing more. (So does another window in front.)
    box.addEventListener("blur", () => {
      if (reader.file && typed && box.value.trim() && document.hasFocus()) goToPage(box);
      else if (reader.file) drawPager();
    });
  }
  $("#contentsBtn").addEventListener("click", () => {
    const on = !$("#reader").classList.contains("with-contents");
    if (roomBeside.matches) keep("tutor.reader.contents", on);
    showContents(on);
    if (!on || roomBeside.matches) return;
    ($("#contents [aria-current]") || $("#contents a, #contents button"))?.focus({ preventScroll: true });
  });
  // The links are for a new window, and for whoever reads where they lead. Pressed as usual they turn the page here.
  $("#contents").addEventListener("click", (e) => {
    const link = e.target.closest("a[data-i]");
    if (!link || elsewhere(e)) return;
    e.preventDefault();
    reader.chosen = Number(link.dataset.i);
    const { t, p } = reader.file.outline[reader.chosen];
    turnTo(p).then(() => { // (several may be on one page)
      const heading = [...document.querySelectorAll("#pageText :is(h3, h4)")].find((h) => bare(h.textContent) === bare(t));
      if (heading && heading !== heading.parentElement.firstElementChild) heading.scrollIntoView({ block: "start" });
    });
    if (!roomBeside.matches) { showContents(false); $("#pageText").focus({ preventScroll: true }); }
  });
  $("#readerViews").addEventListener("click", (e) => { if (e.target.dataset.view) showAs(e.target.dataset.view); });
  for (const room of [roomForBoth, roomBeside]) room.addEventListener("change", () => {
    if (!reader.file) return;
    if (room === roomBeside) showContents(contentsBeside());
    if (reader.shown) drawNote(reader.shown);
    drawPrint();
  });

  $("#findOpen").addEventListener("click", () => ($("#reader").classList.contains("find-open") ? closeFind() : openFind()));
  $("#findBox").addEventListener("input", () => {
    clearTimeout(reader.typing);
    if (!$("#findBox").value.trim()) stopFinding(); else reader.typing = setTimeout(() => findWords(), 250);
  });
  $("#findForm").addEventListener("submit", (e) => { e.preventDefault(); stepFind(1); });
  $("#findBox").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.shiftKey) { e.preventDefault(); stepFind(-1); }
    if (e.key === "Escape" && !e.defaultPrevented) { e.preventDefault(); closeFind(); }
  });
  for (const b of document.querySelectorAll("#findForm [data-find]")) b.addEventListener("click", () => stepFind(Number(b.dataset.find)));

  $("#hereBtn").addEventListener("click", (e) => { if (reader.file) act(e.currentTarget, markHere); });
  // (Pressing a button may take the selection away, so it is asked for first.)
  $("#askPageBtn").addEventListener("pointerdown", () => { reader.picked = selected(); });
  $("#askPageBtn").addEventListener("click", openAsk);
  $("#askDlg").addEventListener("close", () => { reader.picked = ""; });
  $("#askPageForm").addEventListener("submit", (e) => { e.preventDefault(); askAboutPage(); });
  $("#askBox").addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !(e.ctrlKey || e.metaKey)) return;
    e.preventDefault();
    askAboutPage();
  });
  $("#askCancel").addEventListener("click", () => $("#askDlg").close());
  document.addEventListener("keydown", onReaderKey);

  // On a touch screen a page is turned with a stroke sideways.
  let down = null;
  $("#pageText").addEventListener("touchstart", (e) => {
    const t = e.touches[0];
    down = e.touches.length === 1 && !e.target.closest(".r-wide") ? { x: t.clientX, y: t.clientY, at: e.timeStamp } : null;
  }, { passive: true });
  $("#pageText").addEventListener("touchend", (e) => {
    if (!down) return;
    const t = e.changedTouches[0], x = t.clientX - down.x, y = t.clientY - down.y, quick = e.timeStamp - down.at < 600;
    down = null;
    if (quick && Math.abs(x) > 60 && Math.abs(x) > 2 * Math.abs(y) && getSelection().isCollapsed) turn(x < 0 ? 1 : -1);
  }, { passive: true });
}
