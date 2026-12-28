"use strict";

// ---------------------------------------------------------------------------
// Materials: the files of the subject on show, how each of them stands, and what can be done with it. How they get here is
// in adding.js, and looking inside one in reader.js.
// ---------------------------------------------------------------------------

const library = {
  subject: null,     // whose files these are
  data: null,        // what the server last said of them (GET materials)
  trouble: "",       // why it couldn't say
  asked: 0,          // counts the requests: the answer to an earlier one is dropped
  timer: null,       // the next look at the files being read, and how many there have been (see watch)
  looks: 0,
  fresh: new Set(),  // files that have just come in, to be lit up for a moment
  going: new Set(),  // files being removed: they are out of the list before the server has done it
  undos: new Map(),  // for a file in the bin: what takes away the message that offers to undo its removal
  query: "",         // what is being searched for, what the server found, and the counter and pause of those requests
  found: null,
  searches: 0,
  typing: null,
  about: null,       // the file that a dialog is about
};

const fmtDollars = (d) => (d == null ? "" : d < 0.01 ? "under 1 cent" : `about $${d.toFixed(2)}`);
const figure = (n) => n.toLocaleString();
const countOf = (n, what) => `${figure(n)} ${what}${n === 1 ? "" : "s"}`;
const pageCount = (n) => countOf(n, "page");
const priced = (words, dollars) => (dollars == null ? words : `${words} (${fmtDollars(dollars)})`);

// What a file can be: how the list says it, and what the dialog adds.
const FILE_ROLES = {
  textbook: ["Textbook", "What the course is taught from"],
  notes: ["Notes", "Yours, or from a class"],
  slides: ["Slides", ""],
  questions: ["Practice questions", ""],
  answers: ["Answers", "The tutor doesn't show one before you've given yours"],
  "questions+answers": ["Questions with answers", "The tutor doesn't show an answer before you've given yours"],
  reading: ["A book you're reading", "Say how far you've got, and the tutor gives nothing away after that"],
  other: ["Something else", ""],
};
const FILE_KINDS = { pdf: "PDF", docx: "Word", pptx: "PowerPoint", epub: "EPUB", html: "Web page", table: "Spreadsheet",
  text: "Text" };
const STUDIED = ["textbook", "notes", "slides", "questions", "answers", "questions+answers"];
// Whether it is read from front to back, so that it matters how far they've got.
const isReading = (m) => m.role === "reading" || (isDiscussion() && !STUDIED.includes(m.role));

const materialsAt = (rest = "") => `/api/subjects/${library.subject}${rest}`;
const fileById = (id) => library.data?.items.find((m) => m.id === id) || null;
const byName = (a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });

// "today", "yesterday", "2 Dec", or with its year when that is another one.
function dayOf(iso) {
  const day = new Date(`${iso.slice(0, 10)}T12:00:00`), now = new Date();
  const ago = Math.round((now.setHours(12, 0, 0, 0) - day) / 86400000);
  if (ago === 0 || ago === 1) return ago ? "yesterday" : "today";
  const year = day.getFullYear() === now.getFullYear() ? undefined : "numeric";
  return day.toLocaleDateString(undefined, { day: "numeric", month: "short", year });
}

function sizeOf(bytes) {
  const mb = bytes / 2 ** 20;
  return mb >= 10 ? `${Math.round(mb)} MB` : mb >= 1 ? `${mb.toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

// ---------------------------------------------------------------------------
// Asking the server
// ---------------------------------------------------------------------------

// Called whenever the subject on show changes, or what is known about it (see setSubject and refreshDetail in subject.js).
function renderMaterials() {
  fillCourseMaterials();
  if (library.subject !== state.subjectId) {
    clearTimeout(library.timer);
    clearTimeout(library.typing);
    Object.assign(library, { subject: state.subjectId, data: null, trouble: "", query: "", found: null, about: null });
    library.asked++;
    library.searches++;
    library.fresh.clear();
    library.going.clear();
    $("#libSearch").value = "";
    $("#binBox").open = false;
    drawLibrary();
  } else if (library.data && (state.view !== "materials" || moving())) return; // (asked for when it is looked at, or by watch)
  if (library.subject) loadLibrary();
}

async function loadLibrary() {
  const ask = ++library.asked, was = library.data;
  clearTimeout(library.timer);
  try {
    const d = await api(materialsAt("/materials"));
    if (ask !== library.asked) return;
    Object.assign(library, { data: d, trouble: "" });
    if (was) sayNews(was, d);
    $("#materialInput").accept = $("#replaceInput").accept = [...d.accepts, ...Object.keys(d.save_as)].join(",");
    if (state.detail?.subject.id === library.subject) { // the course map and the first steps go by these
      state.detail.materials = d.items;
      fillCourseMaterials();
      showFirstSteps();
    }
  } catch (err) {
    if (ask !== library.asked) return;
    if (!was) library.trouble = plain(err); // (otherwise what is on show stays, and watch asks again)
  }
  drawLibrary();
  readerFile();
  watch();
}

const moving = () => !!library.data?.jobs.some((j) => ["waiting", "reading", "reading_scan"].includes(j.state));

// While files are being read, asks how far they are: soon at first, since a short one takes no time, then every second, and
// less often from another tab.
function watch(anew = false) {
  clearTimeout(library.timer);
  if (anew) library.looks = 0;
  if (!moving()) return;
  library.timer = setTimeout(look, state.view === "materials" ? [150, 300, 600][library.looks++] || 1000 : 3000);
}

async function look() {
  const subject = library.subject;
  try {
    const { jobs, changed } = await api(materialsAt("/jobs"));
    if (subject !== library.subject || !library.data) return;
    if (changed !== library.data.changed) return loadLibrary();
    const was = library.data;
    library.data = { ...was, jobs };
    sayNews(was, library.data);
    drawLibrary();
    readerFile();
  } catch { /* the connection dropped: it is asked again */ }
  watch();
}

// A job as the server has just answered with it: in the list at once, and looked after from here on.
function putJob(job) {
  const others = library.data.jobs.filter((j) => j.id !== job.id && !(job.material && j.material === job.material));
  library.data = { ...library.data, jobs: [...others, job] };
  drawLibrary();
  readerFile();
  watch(true);
}

// Says what has come of the files that were on their way. The list shows it, so there the words are only for a screen
// reader; on another tab, or with a file open, they are a notice.
function sayNews(was, now) {
  const had = new Set(was.items.map((m) => m.id)), told = sessionOpen() ? " The tutor has been told." : "";
  const fresh = now.items.filter((m) => !had.has(m.id));
  const ready = fresh.filter((m) => was.jobs.some((j) => j.name === m.name));
  for (const m of fresh) library.fresh.add(m.id);
  if (ready.length === 1) tell(`${ready[0].called} is ready: ${pageCount(ready[0].page_count)}.${told}`);
  if (ready.length > 1) tell(`${ready.length} files are ready.${told}`);
  for (const j of was.jobs) {
    const after = now.jobs.find((k) => k.id === j.id), m = now.items.find((x) => x.id === (j.material || j.replace));
    if (after?.state === "failed" && j.state !== "failed") tell(`${j.name}: ${after.error}`, "error");
    if (after?.state === "paused" && j.state !== "paused" && after.error) tell(`${j.name}: ${after.error}`, "error");
    if (!after && m && j.state === "reading_scan") tell(`Claude has read ${pageCount(j.pages)} of ${m.called}.${told}`);
    // (Called off, it has not been; and a short one is done before it has been seen to be read.)
    const old = was.items.find((x) => x.id === m?.id), again = m && (m.read_at !== old?.read_at || m.digest !== old?.digest);
    if (!after && again && ["waiting", "reading"].includes(j.state)) {
      tell(`${m.called} has been ${j.material ? "read again" : "replaced"}.${told}`);
    }
  }
}

function tell(text, kind = "") {
  const here = state.view === "materials" && !reader.id && !document.hidden;
  if (here) $("#libSaid").textContent = text;
  if (!here || text.endsWith("The tutor has been told.")) notify(text, { kind });
}

// ---------------------------------------------------------------------------
// What a row says
// ---------------------------------------------------------------------------

// Pages of a file as a list of ranges, "2-7, 12", and back: { pages, problem }.
function rangesOf(pages) {
  const runs = [];
  for (const n of pages) if (runs.length && n === runs.at(-1)[1] + 1) runs.at(-1)[1] = n; else runs.push([n, n]);
  return runs.map(([a, b]) => (a === b ? a : `${a}-${b}`)).join(", ");
}

function pagesIn(text, last) {
  const pages = new Set();
  for (const part of text.split(/[,;]/).map((p) => p.trim()).filter(Boolean)) {
    const m = part.match(/^(\d+)(?:\s*(?:-|–|to)\s*(\d+))?$/i), from = Number(m?.[1]), to = Number(m?.[2] || m?.[1]);
    if (!m || !from || from > to) return { pages: [], problem: "Write page numbers and ranges, such as 2-7, 12." };
    if (to > last) return { pages: [], problem: `This file has ${pageCount(last)}: there is no page ${to}.` };
    for (let n = from; n <= to; n++) pages.add(n);
  }
  return { pages: [...pages].sort((a, b) => a - b), problem: pages.size ? "" : "Which pages should Claude read?" };
}

// The pages that hold a picture and no text to search. (null: a file from before the app told those from blank ones.)
const picturesOf = (m) => m.pictures ?? m.empty;

function searchable(m) {
  const n = m.page_count, lost = new Set([...picturesOf(m), ...m.damaged]).size;
  if (m.text === "garbled") return "Hard to search";
  return !lost ? "All searchable" : lost === n ? "Not searchable yet" : `${figure(n - lost)} of ${figure(n)} searchable`;
}

// What there is to know of a file, and to do about it: { said, acts }. An act is { word, work } or { word, href }.
function healthSays(m) {
  const n = m.page_count, pictures = picturesOf(m), said = [], acts = [], one = pictures.length === 1;
  const read = (words) => {
    if (m.offer) acts.push({ word: priced(words, m.offer.dollars), work: () => openPages(m, m.offer.pages) });
  };
  if (m.text === "garbled") {
    said.push("The letters came out wrong, so the tutor finds little in it.");
    read("Read it with Claude");
  } else if (pictures.length && m.kind !== "pdf") { // (the tutor is shown pages of a PDF, and of nothing else)
    said.push(`${one ? `Page ${pictures[0]} is a picture` : `${figure(pictures.length)} pages are pictures`}, which the tutor `
      + `can't see. Save the file as a PDF and add that: it can look at ${one ? "it" : "those"}.`);
  } else if (pictures.length && !m.offer) { // (what was read came to this computer without the PDF itself)
    said.push(`${one ? `Page ${pictures[0]} is a picture` : `${figure(pictures.length)} pages are pictures`}, which the tutor `
      + `can't see: the PDF itself isn't here. Add the file again, and it can look at ${one ? "it" : "them"}.`);
  } else if (pictures.length === n) {
    said.push(n === 1 ? "It is a picture, with no text yet." : `Its ${figure(n)} pages are pictures, with no text yet.`);
    read(n === 1 ? "Read it" : "Read them");
  } else if (pictures.length > n / 2) {
    said.push(`Only ${figure(n - pictures.length)} of ${figure(n)} pages ${n - pictures.length === 1 ? "has" : "have"} text.`);
    read(`Read the other ${one ? "one" : figure(pictures.length)}`);
  } else if (pictures.length) {
    said.push(one ? `Page ${pictures[0]} is a picture: the tutor can look at it, but can't search it.`
      : `${figure(pictures.length)} pages are pictures: the tutor can look at them, but can't search them.`);
    read(one ? "Read it" : "Read them");
  }
  if (m.damaged.length) {
    said.push(m.damaged.length === 1 ? `Page ${m.damaged[0]} is damaged and couldn't be read.`
      : `${figure(m.damaged.length)} pages are damaged and couldn't be read: ${rangesOf(m.damaged)}.`);
  }
  if (m.text === "check") said.push("Some characters may be wrong.");
  if (m.text !== "ok" && m.odd.length) {
    acts.push({ word: `Check page ${m.odd[0]}`, href: `#materials/${m.id}/p${m.odd[0]}` });
  }
  if (m.note) said.push(m.note);
  if (m.read_to === n) said.push("You've read it.");
  else if (m.read_to === 0) said.push("You haven't got to this one, so the tutor gives nothing of it away.");
  else if (m.read_to) said.push(`You're on page ${m.read_to}. The tutor gives nothing away after it.`);
  return { said: said.join(" "), acts };
}

// How a file on its way stands: { said, part (of it that is done, 0 to 1), acts, bad, password }.
function jobSays(j) {
  const at = (path, method = "POST", json) => async () => {
    try { await api(`/api/subjects/${j.subject_id}/jobs/${j.id}${path}`, { method, json }); } finally { await look(); }
  };
  const off = (word) => ({ word, work: at("", "DELETE") }), part = j.pages ? j.done / j.pages : null;
  const soFar = () => `${j.done} of ${pageCount(j.pages)}`;
  switch (j.state) {
    case "uploading":
      return { said: "Only part of it has arrived. Add the same file again and it goes on from there.", acts: [off("Dismiss")] };
    case "waiting": return { said: "Next in line", acts: [off("Cancel")] };
    case "reading": {
      if (j.stopping) return { said: "Stopping", acts: [] };
      const said = `${j.material ? "Reading it again" : "Reading it"}${j.pages ? `, page ${j.done} of ${j.pages}` : ""}`;
      return { said, part, acts: [off("Cancel")] };
    }
    case "asking": return { said: j.error, acts: [{ word: "Replace it", work: at("/answer", "POST", { choice: "replace" }) },
      { word: "Keep both", work: at("/answer", "POST", { choice: "keep_both" }) }, off("Don't add it")] };
    case "scan": {
      const n = fileById(j.material)?.page_count, them = j.pages === 1 ? "it" : "them", cost = j.estimate?.dollars;
      const what = j.pages === n ? `${pageCount(n)} of pictures` : `${j.pages} of ${pageCount(n || j.pages)} are pictures`;
      const choose = { word: "Choose pages", work: async () => openPages(fileById(j.material), j.wanted) };
      return { said: `${what}, no text yet. Claude can read ${them}${cost == null ? "" : ` for ${fmtDollars(cost)}`}.`,
        acts: [{ word: "Read with Claude", work: at("/read") }, ...(j.pages > 1 ? [choose] : []), off("Not now")] };
    }
    case "reading_scan": return j.stopping ? { said: "Stopping after the pages now being read", part, acts: [] }
      : { said: `Claude is reading it, ${soFar()}`, part, acts: [{ word: "Stop", work: at("/pause") }] };
    case "paused": return { bad: !!j.error, part,
      said: `Claude stopped at ${soFar()}${j.code === "restart" ? ", when the app was restarted" : ""}. ${j.error || ""}`.trim(),
      acts: [{ word: priced("Carry on", j.estimate?.dollars), work: at("/read") }, off("Not now")] };
  }
  if (j.code === "locked" || j.code === "wrong_password") {
    return { said: `${j.error} The password isn't kept.`, acts: [off("Dismiss")],
      password: (password) => at("/password", "POST", { password })() };
  }
  // A file that is damaged, or of the wrong kind, is no better the second time.
  const helps = ["error", "not_now"].includes(j.code);
  return { said: j.error, bad: true, acts: [...(helps ? [{ word: "Try again", work: at("/retry") }] : []), off("Dismiss")] };
}

// ---------------------------------------------------------------------------
// Rows. They are brought up to date in place: what hasn't changed isn't touched, so nothing flickers or jumps, a button
// keeps the keyboard's focus, and what is being typed stays.
// ---------------------------------------------------------------------------

// Brings a list in line with what should be in it. wanted: [{ key, … }], each filled into its row with fill(row, it).
function syncRows(list, wanted, make, fill) {
  const here = document.activeElement, all = [...list.children], keys = new Set(wanted.map((w) => w.key));
  const rows = new Map(all.map((row) => [row.dataset.key, row])), stays = (row) => keys.has(row.dataset.key);
  // The row the keyboard is in, or whose button was pressed, goes: its neighbour is where to carry on.
  const lost = all.findIndex((row) => !stays(row) && (row.contains(here) || row.querySelector('[aria-busy="true"]')));
  const near = lost < 0 ? null : [...all.slice(lost), ...all.slice(0, lost).reverse()].find(stays);
  for (const row of all) if (!stays(row)) row.remove();
  let at = list.firstElementChild;
  for (const it of wanted) {
    const row = rows.get(it.key) || make(it);
    row.dataset.key = it.key;
    fill(row, it);
    if (row === at) at = at.nextElementSibling; else list.insertBefore(row, at);
  }
  if (list.contains(here) && here !== document.activeElement) here.focus({ preventScroll: true }); // (its row was moved)
  if (lost >= 0 && (document.activeElement === document.body || !document.activeElement)) {
    (near?.querySelector("a, button, input") || $("#libTitle")).focus({ preventScroll: true });
  }
}

// The part of a row that says how a file stands: words, how far it is, a password to be typed, and what can be done.
function workBox() {
  const box = el("div", { class: "work" });
  box.words = el("p", { class: "say" });
  box.meter = el("progress", { max: "1", class: "hidden" });
  box.acts = el("div", { class: "acts" });
  box.append(box.words, box.meter, box.acts);
  return box;
}

function fillWork(box, { said = "", part = null, bad = false, acts = [], password = null }, name) {
  box.classList.toggle("hidden", !said && !acts.length);
  box.classList.toggle("bad", bad);
  shown(box.words, said);
  box.meter.classList.toggle("hidden", part == null);
  if (part != null) box.meter.value = part;
  box.meter.setAttribute("aria-label", `${name}, how much of it is done`);
  box.send = password;
  if (password && !box.form) askPassword(box, name);
  if (!password && box.form) { box.form.remove(); box.form = null; }
  box.work = acts.map((a) => a.work);
  const words = JSON.stringify(acts.map((a) => [a.word, a.href]));
  if (box.dataset.acts === words) return;
  box.dataset.acts = words;
  const inUse = (b) => b === document.activeElement || b.getAttribute("aria-busy") === "true";
  const pressed = [...box.acts.children].findIndex(inUse);
  box.acts.replaceChildren(...acts.map((a, i) => (a.href ? el("a", { class: "button small", href: a.href }, a.word)
    : el("button", { class: "small", onclick: (e) => act(e.currentTarget, () => box.work[i]()) }, a.word))));
  if (pressed >= 0 && document.activeElement === document.body) {
    box.acts.children[Math.min(pressed, acts.length - 1)]?.focus({ preventScroll: true });
  }
}

function askPassword(box, name) {
  const field = el("input", { type: "password", autocomplete: "off", placeholder: "Password",
    "aria-label": `Password for ${name}` });
  const open = el("button", { class: "small" }, "Open");
  box.form = el("form", { class: "pass", onsubmit: (e) => {
    e.preventDefault();
    if (!field.value) { field.focus(); return; }
    box.tried = true;
    act(open, async () => { await box.send(field.value); field.value = ""; }); // (if it wasn't it, the next one is typed here)
  } }, field, open);
  box.acts.before(box.form);
  if (box.tried) field.focus({ preventScroll: true }); // the one they typed wasn't it
}

const addingRow = () => {
  const row = el("li", { class: "arriving" }), work = workBox();
  row.append(el("b", { class: "c-name" }), work);
  return Object.assign(row, { work });
};

const DOTS = '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><g fill="currentColor">'
  + '<circle cx="3" cy="8" r="1.4"/><circle cx="8" cy="8" r="1.4"/><circle cx="13" cy="8" r="1.4"/></g></svg>';

// The button with what can be done with a file, and its menu. file(): the file as it is when it is pressed.
function fileMenu(file, choices) {
  const button = el("button", { class: "icon small ghost f-more", "aria-haspopup": "menu", "aria-expanded": "false" });
  button.innerHTML = DOTS;
  const box = el("div", { class: "popup menu hidden", role: "menu", "aria-label": "What to do with this file" },
    ...Object.entries(choices).map(([id, [word]]) => (
      el("button", { type: "button", role: "menuitem", tabindex: "-1", "data-do": id }, word))));
  menuUnder(button, box, Object.fromEntries(Object.entries(choices).map(([id, [, work]]) => [id, () => work(file())])));
  return [button, box];
}

const FILE_ACTS = {
  open: ["Open", (m) => { reader.fromList = true; showView("materials", { rest: m.id }); }],
  rename: ["Rename", (m) => openFile(m)],
  role: ["What it is", (m) => openFile(m, true)],
  replace: ["Replace with a new version", (m) => { library.about = m; $("#replaceInput").click(); }],
  again: ["Read again", (m) => readAgain(m)],
  download: ["Download the original", (m) => download(m)],
  remove: ["Remove", (m) => removeFile(m)],
};

function fileRow() {
  const row = el("li", { class: "file" }), [more, menu] = fileMenu(() => row.file, FILE_ACTS);
  const at = { name: el("a", { class: "f-name" }), role: el("span"), more, work: workBox(),
    ask: el("button", { class: "link", onclick: () => openFile(row.file, true) }, "What is it?") };
  for (const part of ["pages", "health", "added"]) at[part] = el("span", { class: `f-${part}` });
  const what = el("span", { class: "f-what" }, at.role, " ", at.ask);
  row.append(at.name, el("div", { class: "f-facts" }, what, at.pages, at.health, at.added), more, menu, at.work);
  return Object.assign(row, { at });
}

function fillFile(row, { file: m, job, ask }) {
  const { at } = row;
  row.file = m;
  row.classList.toggle("fresh", library.fresh.has(m.id));
  row.classList.toggle("broken", !!m.broken);
  shown(at.name, m.called);
  if (m.broken) {
    fillWork(at.work, { said: "The app's record of this file is damaged. Remove it, then add the file again.", bad: true,
      acts: [{ word: "Remove", work: () => removeFile(m) }] }, m.called);
    return;
  }
  at.name.setAttribute("href", `#materials/${m.id}`);
  at.name.title = m.name;
  at.more.setAttribute("aria-label", `What to do with ${m.called}`);
  shown(at.role, FILE_ROLES[m.role]?.[0] || FILE_KINDS[m.kind] || "");
  at.ask.classList.toggle("hidden", !ask);
  at.ask.setAttribute("aria-label", `What is ${m.called}?`);
  shown(at.pages, pageCount(m.page_count));
  shown(at.health, searchable(m));
  at.health.classList.toggle("wanting", at.health.textContent !== "All searchable");
  shown(at.added, m.added ? `Added ${dayOf(m.added)}` : "");
  fillWork(at.work, job ? jobSays(job) : healthSays(m), m.called);
}

// Files that were added in one go (a folder of chapters) stand in the order of their names; the newest lot comes first.
const TOGETHER = 5 * 60_000; // no longer than this between one and the next
function newestFirst(items) {
  const when = (m) => Date.parse(m.added) || 0, lots = [];
  for (const m of [...items].sort((a, b) => when(b) - when(a))) {
    const lot = lots.at(-1);
    if (lot && when(lot.at(-1)) - when(m) <= TOGETHER) lot.push(m); else lots.push([m]);
  }
  return lots.flatMap((lot) => lot.sort((a, b) => byName(a.called, b.called)));
}

const MOST_ASKED = 6; // of a few files the list asks what they are; the same question on every row of thirty is only noise

function drawLibrary() {
  const d = library.data, mine = uploads.all.filter((u) => u.subject === library.subject), club = isDiscussion();
  const wait = $("#libWait"), trouble = library.trouble;
  wait.classList.toggle("hidden", !!d || !library.subject);
  if (wait.dataset.said !== trouble) {
    wait.dataset.said = trouble;
    wait.replaceChildren(...(!trouble ? [el("p", { class: "late muted" }, "Getting your files…")]
      : [el("p", {}, `Your files couldn't be listed. ${trouble}`),
        el("button", { onclick: (e) => act(e.currentTarget, loadLibrary) }, "Try again")]));
  }
  // While a file is being sent, or has got no further, what the server makes of it so far is not another file.
  const sent = new Set(mine.flatMap((u) => [u.job, u.state === "sending" && u.name]));
  const jobs = (d?.jobs || []).filter((j) => (!sent.has(j.id) && !sent.has(j.name)) || j.material);
  const items = (d?.items || []).filter((m) => !library.going.has(m.id)), known = new Set(items.map((m) => m.id));
  const ofFile = new Map(jobs.filter((j) => known.has(j.material)).map((j) => [j.material, j]));

  // What is on its way stays where it is in the list, and what is new follows it.
  const list = $("#addingList"), order = [...list.children].map((row) => row.dataset.key);
  const place = (key) => (order.includes(key) ? order.indexOf(key) : order.length);
  const adding = [...jobs.filter((j) => !ofFile.has(j.material)).map((j) => ({ key: j.id, name: j.name, says: jobSays(j) })),
    ...mine.map((u) => ({ key: u.key, name: u.name, says: uploadSays(u) }))].sort((a, b) => place(a.key) - place(b.key));
  syncRows(list, adding, addingRow, (row, it) => {
    shown(row.querySelector(".c-name"), it.name);
    fillWork(row.work, it.says, it.name);
  });
  $("#addingBox").classList.toggle("hidden", !adding.length || !!library.query);

  const by = kept("tutor.files.by") === "name" ? "name" : "newest", few = items.filter((m) => !m.role).length <= MOST_ASKED;
  for (const b of document.querySelectorAll("#libSort button")) b.setAttribute("aria-pressed", String(b.dataset.sort === by));
  const files = by === "newest" ? newestFirst(items) : items.sort((a, b) => byName(a.called, b.called));
  const broken = (d?.broken || []).filter((id) => !library.going.has(id)).map((id) => ({ id, called: id, broken: true }));
  const rows = [...files, ...broken].map((file) => ({ key: file.id, file, job: ofFile.get(file.id), ask: few && !file.role }));
  syncRows($("#fileList"), rows, fileRow, fillFile);
  shown($("#filesTitle"), club ? "What you're reading" : "Your files");
  $("#hereHint").classList.toggle("hidden", !items.some((m) => isReading(m) && m.read_to == null));
  $("#filesBox").classList.toggle("hidden", !rows.length || !!library.query);
  $("#libSort").classList.toggle("hidden", rows.length < 2);
  $("#libSearch").classList.toggle("hidden", !items.length);
  shown($("#libSum"), items.length ? sumUp(items) : "");

  const empty = !!d && !rows.length;
  $("#emptyBox").classList.toggle("hidden", !empty || !!adding.length);
  $("#addFilesBtn").classList.toggle("hidden", !d || (empty && !adding.length)); // one green button at a time
  $("#libHint").classList.toggle("hidden", !d || (empty && !adding.length) || !!library.query);
  if (empty) sayEmpty(club);
  drawBin(d?.bin || []);
  $("#found").classList.toggle("hidden", !library.query || !library.found);
}

function sumUp(items) {
  const sum = (count) => items.reduce((n, m) => n + count(m), 0), them = (n) => (n === 1 ? "it" : "them");
  const pages = sum((m) => m.page_count), pictures = sum((m) => picturesOf(m).length), damaged = sum((m) => m.damaged.length);
  const said = `${countOf(items.length, "file")}, ${pageCount(pages)}.`;
  if (pictures + damaged >= pages) {
    const look = items.every((m) => m.offer || !picturesOf(m).length) ? `look at ${them(pages)}, but can't ` : "neither look at nor ";
    return `${said} The tutor can ${look}search ${them(pages)} yet.`;
  }
  const garbled = items.filter((m) => m.text === "garbled").length;
  if (garbled === items.length) return `${said} The letters came out wrong, so the tutor finds little in ${them(garbled)}.`;
  const but = [pictures && countOf(pictures, "picture page"), damaged && countOf(damaged, "damaged page"),
    garbled && countOf(garbled, "garbled file")].filter(Boolean);
  const those = [but.slice(0, -1).join(", "), but.at(-1)].filter(Boolean).join(" and ");
  return `${said} The tutor can search all of ${them(items.length)}${those && ` except ${those}`}.`;
}

// A subject with nothing in it yet: what is worth adding, and what for.
const WORTH_ADDING = [["Your textbook", "The tutor teaches from it, and says which page to look at."],
  ["Practice questions", "It asks you real ones. Add the answers too, and it checks yours against them."],
  ["Your notes and slides", "It uses the words and the order your course does."]];
const WORTH_READING = [
  ["The book itself, as an EPUB or PDF", "The tutor can find a passage you half remember, and look at the words with you."],
  ["How far you've got", "Open the book there and press I'm here. The tutor gives nothing away after that page."]];

function sayEmpty(club) {
  shown($("#emptyTitle"), club ? "What are you reading?" : "Nothing here yet");
  shown($("#emptySay"), club ? "Add the book, a chapter or an article, and the tutor will have it open while you talk."
    : "Add your textbook, notes or practice questions, and the tutor will use them.");
  const uses = club ? WORTH_READING : WORTH_ADDING, list = $("#emptyUses");
  if (list.firstChild?.dataset.of !== uses[0][0]) {
    list.replaceChildren(...uses.map(([what, why]) => (
      el("li", { "data-of": what }, el("b", {}, what), el("span", { class: "muted" }, why)))));
  }
}

// ---------------------------------------------------------------------------
// What can be done with a file
// ---------------------------------------------------------------------------

function openFile(m, role = false) {
  library.about = m;
  $("#fileTitle").value = m.called;
  fieldProblem($("#fileTitle"), "");
  $("#fileSaid").textContent = "";
  const read = m.read_by?.pages?.length, cost = m.read_by?.cost;
  $("#fileFacts").textContent = [m.name, m.bytes && sizeOf(m.bytes), m.added && `added ${dayOf(m.added)}`,
    m.unlocked && "opened with your password, which isn't kept",
    read && `${pageCount(read)} read by Claude${cost ? ` for ${inDollars(cost)}` : ""}`].filter(Boolean).join(" · ");
  const roles = Object.keys(FILE_ROLES);
  if (isDiscussion()) roles.unshift(...roles.splice(roles.indexOf("reading"), 1)); // a book club's first choice
  $("#fileRoles").replaceChildren($("#fileRoles legend"), ...roles.map((id) => el("label", { class: "pick" },
    el("input", { type: "radio", name: "fileRole", value: id }), el("span", {}, el("b", {}, FILE_ROLES[id][0]),
      FILE_ROLES[id][1] ? el("span", { class: "muted" }, FILE_ROLES[id][1]) : null))));
  const now = $(`#fileRoles input[value="${m.role}"]`);
  if (now) now.checked = true;
  openDialog($("#fileDlg"));
  if (role) (now || $("#fileRoles input")).focus(); else $("#fileTitle").select();
}

async function saveFile() {
  const m = library.about, title = $("#fileTitle").value.trim(), said = {};
  const role = $("#fileRoles input:checked")?.value || null;
  if (title !== m.called) said.title = title || null; // (nothing: it goes by the name of its file again)
  if (role !== m.role) said.role = role;
  if (Object.keys(said).length) {
    let told;
    try {
      ({ told } = await api(materialsAt(`/materials/${m.id}`), { method: "PATCH", json: said }));
    } catch (err) {
      if (err.status !== 409) throw err;
      fieldProblem($("#fileTitle"), err.message);
      return;
    }
    await loadLibrary();
    if (told) notify("The tutor has been told.");
  }
  $("#fileDlg").close();
}

async function readAgain(m) {
  putJob(await api(materialsAt(`/materials/${m.id}/read-again`), { method: "POST" }));
}

async function download(m) {
  const at = materialsAt(`/materials/${m.id}`);
  if (!(await api(at)).original) throw new Error(`The app has no copy of ${m.called}, only its text.`);
  el("a", { href: `${at}/original`, download: "" }).click();
}

// It is gone from the list at once, and back in it if that didn't work.
async function removeFile(m) {
  const subject = library.subject;
  const back = async (id) => {
    await api(`/api/subjects/${subject}/bin/${id}/restore`, { method: "POST" });
    if (subject === library.subject) await loadLibrary();
  };
  library.going.add(m.id);
  drawLibrary();
  try {
    const { bin_id } = await api(`/api/subjects/${subject}/materials/${m.id}`, { method: "DELETE" });
    if (subject === library.subject) await loadLibrary();
    const said = `${m.called} removed.${sessionOpen() ? " The tutor has been told." : ""}`;
    library.undos.set(bin_id, notify(said, { undo: () => back(bin_id) }));
  } finally {
    library.going.delete(m.id);
    drawLibrary();
  }
}

// Which pages Claude is to write out, with the price, before anything is spent.
function openPages(m, pages) {
  library.about = m;
  $("#pagesTitle").textContent = `Read pages of ${m.called}`;
  const why = m.text === "garbled" ? "The letters of these pages came out wrong." : "These pages are pictures.";
  $("#pagesWhy").textContent = `${why} Claude writes out what is printed on them, so that the tutor can search them.`;
  $("#pagesBox").value = rangesOf(pages);
  sayPages();
  openDialog($("#pagesDlg"));
}

function sayPages() {
  const { pages, problem } = pagesIn($("#pagesBox").value, library.about.page_count), each = library.data.page_dollars;
  const cost = each == null ? null : each * pages.length;
  const price = cost == null ? "" : `, ${fmtDollars(cost)} of your Claude credits`;
  $("#pagesSaid").textContent = problem || `${pageCount(pages.length)}${price}.`;
  $("#pagesSaid").classList.toggle("problem", !!problem);
  $("#pagesBox").setAttribute("aria-invalid", String(!!problem));
  $("#pagesGo").textContent = problem ? "Read them" : priced(`Read ${pageCount(pages.length)}`, cost);
  return problem ? null : pages;
}

async function readPages(m, pages) {
  putJob(await api(materialsAt(`/materials/${m.id}/read-pages`), { method: "POST", json: { pages } }));
}

// ---------------------------------------------------------------------------
// The removed files
// ---------------------------------------------------------------------------

function drawBin(entries) {
  $("#binBox").classList.toggle("hidden", !entries.length || !!library.query);
  shown($("#binBox summary"), `Removed files (${entries.length})`);
  syncRows($("#binList"), entries.map((entry) => ({ key: entry.id, entry })), () => {
    const row = el("li", { class: "binned" }), work = workBox();
    row.append(work);
    return Object.assign(row, { work });
  }, (row, { entry: b }) => {
    const name = b.title || b.name.replace(/\.[^.]*$/, "");
    const went = b.why === "replaced" ? "Replaced by a newer version" : "Removed";
    const ask = (method, path = "") => async () => {
      library.undos.get(b.id)?.(); // there is nothing left to undo
      try { await api(materialsAt(`/bin/${b.id}${path}`), { method }); } finally { await loadLibrary(); }
    };
    const sure = (is) => async () => { row.sure = is; drawLibrary(); };
    fillWork(row.work, row.sure ? { said: `${name} can't be brought back after this.`,
      acts: [{ word: "Delete it", work: ask("DELETE") }, { word: "Keep it", work: sure(false) }] }
      : { said: `${name}. ${went} ${dayOf(b.removed)}, kept until ${dayOf(b.until)}.`,
        acts: [{ word: "Restore", work: ask("POST", "/restore") }, { word: "Delete for good", work: sure(true) }] }, name);
    row.work.acts.firstChild.classList.toggle("danger", !!row.sure);
  });
}

// ---------------------------------------------------------------------------
// Searching all of them, as the tutor does
// ---------------------------------------------------------------------------

function searchFiles(pause = 200) {
  const q = $("#libSearch").value.trim();
  if (q === library.query) return;
  library.query = q;
  clearTimeout(library.typing);
  const ask = ++library.searches;
  if (!q) library.found = null;
  if (!q || library.found) drawLibrary(); // (until the first answer is in, the files stay where they are)
  if (!q) return;
  library.typing = setTimeout(async () => {
    // The first search has every file read in, which takes many seconds for a shelf of long books.
    const slow = setTimeout(() => {
      if (ask !== library.searches) return;
      library.found = { hits: [] };
      $("#foundSaid").replaceChildren(el("p", {}, "Looking through your files…"));
      $("#foundList").replaceChildren();
      drawLibrary();
    }, 600);
    const found = await api(materialsAt(`/materials/search?limit=${MOST_HITS}&q=${encodeURIComponent(q)}`))
      .catch((err) => ({ trouble: plain(err), hits: [] }));
    clearTimeout(slow);
    if (ask !== library.searches) return;
    library.found = found;
    drawFound(q, found);
    drawLibrary();
    scroller().scrollTop = 0;
  }, pause);
}

function searchFor(q) {
  $("#libSearch").value = q;
  searchFiles(0);
  $("#libSearch").focus();
}

const quoted = (words) => words.map((w) => `“${w}”`).join(", ").replace(/, (?=[^,]*$)/, " or ");

// The places that the server found in a text: [{ from, to, n }]. It counts characters, and JavaScript counts some (𝑥, say) as
// two.
function places(text, marks) {
  const wide = /[\ud800-\udfff]/.test(text) ? [0] : null;
  if (wide) for (const c of text) wide.push(wide.at(-1) + c.length);
  const at = (i) => (wide ? wide[i] ?? text.length : i);
  return marks.map(([a, b, of], n) => ({ from: at(a), to: at(b), n: of ?? n })); // of: it goes on with that mark in a new line
}

// Puts a piece of a text in a node, with what is found in it marked. Returns the node.
function markInto(node, text, from, to, found) {
  for (const { from: a, to: b, n } of found) {
    const start = Math.max(from, a), end = Math.min(to, b);
    if (start >= end) continue;
    node.append(text.slice(from, start), el("mark", { "data-n": n }, text.slice(start, end)));
    from = end;
  }
  node.append(text.slice(from, to));
  return node;
}

// A passage of a table without its bars. It stays as long as it was, so that what is marked in it keeps its place.
function noBars(text) {
  if (!/\| \||\|:?---/.test(text)) return text; // a bar that means something else: P(A | B)
  return text.replace(/(?: ?\|(?::?-{3,}:?(?=\|))?)+ ?/g, (bars, at) => {
    const between = at > 1 && at + bars.length < text.length - 1;
    return (!between ? "" : bars.length > 2 ? " · " : "·").padEnd(bars.length);
  });
}

// Where a phrase stands in a text just as it was typed, whatever is between its words. As `places` has it; empty if nowhere.
function phraseIn(text, phrase) {
  const words = phrase.match(/[\p{L}\p{N}]+/gu) || [];
  const at = new RegExp(words.join("[^\\p{L}\\p{N}]+"), "iu").exec(text);
  return at ? [{ from: at.index, to: at.index + at[0].length, n: 0 }] : [];
}

const MOST_HITS = 30;
const WORD_FOR_WORD = { exact: "word for word", near: "nearly word for word" };

function hitRow(h, q) {
  const printed = h.printed && h.printed !== String(h.page) ? ` (printed ${h.printed})` : "";
  const text = noBars(h.snippet), phrase = h.quote === "exact" ? phraseIn(text, q) : [];
  const words = markInto(el("p", { class: "h-text", dir: "auto" }), text, 0, text.length,
    phrase.length ? phrase : places(text, h.marks));
  const pages = h.to > h.page ? `Pages ${h.page} to ${h.to}` : `Page ${h.page}`;
  const row = el("li", { class: "hit" }, el("a", { href: `#materials/${h.file_id}/p${h.page}` }, pages + printed),
    el("span", { class: "muted" }, [h.section, WORD_FOR_WORD[h.quote]].filter(Boolean).join(" · ")));
  if (!h.ahead) { row.append(words); return row; }
  const hidden = el("p", { class: "h-text muted" }, "This is past the page you've got to. ",
    el("button", { class: "small", onclick: () => { hidden.replaceWith(words); row.querySelector("a").focus(); } }, "Show it"));
  row.append(hidden);
  return row;
}

function drawFound(q, d) {
  const said = [], words = q.match(/[\p{L}\p{N}]+/gu) || [], exact = d.hits.filter((h) => h.quote === "exact").length;
  const bare = q.replace(/^["“„«](.+)["”“»]$/, "$1"); // (it is shown in quotation marks of the page's own)
  // A letter or two are in every name somewhere, and don't mean it unless a word begins with them.
  const names = words.map((w) => new RegExp((w.length < 4 ? "(^|[^\\p{L}\\p{N}])" : "") + w, "iu"));
  const named = library.data.items.filter((m) => words.length && names.every((n) => n.test(`${m.called} ${m.name}`)));
  if (d.trouble) said.push(el("p", { class: "problem" }, `The search didn't work. ${d.trouble}`));
  else {
    if (named.length) {
      said.push(el("p", {}, named.length === 1 ? "The file called that: " : "Files called that: ",
        ...named.flatMap((m, i) => [i ? ", " : "", el("a", { href: `#materials/${m.id}` }, m.called)])));
    }
    if (!d.hits.length) said.push(el("p", {}, `The tutor finds nothing about “${bare}” in these files.`));
    else if (exact) {
      const pages = exact === 1 ? "one page" : exact < MOST_HITS ? `${exact} pages` : `${exact} pages or more`;
      said.push(el("p", {}, `“${bare}” stands word for word on ${pages}.`));
    }
    else if (d.weak) said.push(el("p", {}, "No page has much of this. These come nearest."));
    const near = d.near || {}, gone = (d.missing || []).filter((w) => !near[w]);
    if (gone.length && d.hits.length) {
      said.push(el("p", {}, `${quoted(gone)} ${gone.length === 1 ? "isn't" : "aren't"} in any of these files.`));
    }
    for (const [typed, there] of Object.entries(near)) {
      const at = q.toLowerCase().indexOf(typed.toLowerCase()), instead = (w) => q.slice(0, at) + w + q.slice(at + typed.length);
      said.push(el("p", {}, `“${typed}” isn't in these files. Did you mean `, ...there.flatMap((w, i) => [i ? " or " : "",
        el("button", { class: "link", onclick: () => searchFor(at < 0 ? w : instead(w)) }, w)]), "?"));
    }
  }
  $("#foundSaid").replaceChildren(...said);
  const groups = new Map();
  for (const h of d.hits) groups.set(h.file_id, [...(groups.get(h.file_id) || []), h]);
  $("#foundList").replaceChildren(...[...groups.values()].map((hits) => foundIn(hits[0].file, hits.map((h) => hitRow(h, q)))));
}

// The best few pages of one file, so that the next file isn't out of sight; the rest on request.
function foundIn(name, rows) {
  const list = el("ul", { class: "rows" }, ...rows.slice(0, 3)), left = rows.slice(3);
  const more = left.length ? el("button", { class: "small", onclick: () => {
    list.append(...left);
    more.remove();
    left[0].querySelector("a").focus({ preventScroll: true });
  } }, `Show ${countOf(left.length, "more page")}`) : null;
  return el("section", { class: "found-file" }, el("h4", {}, name), list, more);
}

// ---------------------------------------------------------------------------

function wireMaterials() {
  for (const box of document.querySelectorAll("#view-materials .takes")) box.textContent = `It takes ${TAKEN}.`;
  $("#libSort").addEventListener("click", (e) => {
    if (!e.target.dataset.sort) return;
    keep("tutor.files.by", e.target.dataset.sort);
    drawLibrary();
  });
  $("#fileList").addEventListener("animationend", (e) => library.fresh.delete(e.target.dataset.key));
  $("#libSearch").addEventListener("input", () => searchFiles());
  $("#libSearch").addEventListener("keydown", (e) => {
    if (e.key === "Enter") searchFiles(0);
    if (e.key === "Escape" && e.target.value && !e.defaultPrevented) { e.preventDefault(); searchFor(""); }
  });
  $("#foundClose").addEventListener("click", () => searchFor(""));
  // The reader goes on with the search that led to it.
  $("#foundList").addEventListener("click", (e) => { if (e.target.closest("a")) reader.carry = library.query; });

  $("#fileForm").addEventListener("submit", (e) => {
    e.preventDefault();
    act($("#fileSave"), saveFile, { say: (words) => { $("#fileSaid").textContent = words; } });
  });
  $("#fileCancel").addEventListener("click", () => $("#fileDlg").close());
  $("#pagesBox").addEventListener("input", sayPages);
  $("#pagesForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const pages = sayPages();
    if (!pages) { $("#pagesBox").focus(); return; }
    act($("#pagesGo"), async () => { await readPages(library.about, pages); $("#pagesDlg").close(); });
  });
  $("#pagesCancel").addEventListener("click", () => $("#pagesDlg").close());
  wireAdding();
  wireReader();
}
