"use strict";

// ---------------------------------------------------------------------------
// The course map: what a study plan is made from. A panel at the foot of the Plan tab says what it holds; it is edited in a
// page of its own (#plan/map), as a table or as text. (Pasting a table, drafting with Claude, and a plan that follows the
// changed map: maptools.js.)
//
// The table changes only the fields it shows. What else is in a map (notes, fields the planner doesn't know) stays in it.
// ---------------------------------------------------------------------------

// The numbers a module can have: [field, heading, what it is in full, seldom]. A seldom one has a column only in a map that
// uses it.
const MAP_NUMBERS = {
  course: [["videos", "Videos", "Number of videos"], ["video_min", "Video min", "Minutes of video"],
    ["mcqs", "Questions", "Number of questions"], ["tbss", "Simu\u00ADlations", "Number of simulations"],
    ["mcq_min", "Question min", "Minutes for the questions", true],
    ["tbs_min", "Simulation min", "Minutes for the simulations", true]],
  book: [["pages", "Pages", "Number of pages"], ["read_min", "Reading min", "Minutes of reading"],
    ["questions", "Questions", "Number of questions"], ["scenarios", "Scenarios", "Number of scenarios"],
    ["questions_min", "Question min", "Minutes for the questions", true]],
};
const MAP_FIELDS = Object.fromEntries([...MAP_NUMBERS.course, ...MAP_NUMBERS.book].map(([field, , full]) => [field, full]));
// What of a module can be done already.
const MAP_DONE = { course: [["videos", "Videos"], ["mcqs", "Questions"], ["tbss", "Simulations"]],
  book: [["read", "Reading"], ["questions", "Questions"]] };
// What a course calls its own, and a book.
const MAP_TWINS = [["mcqs", "questions"], ["mcq_min", "questions_min"]];
const DONE_TWINS = [["mcqs", "questions"], ["videos", "read"]];
const MAP_WORDS = {
  course: { unit: "unit", module: "module", Unit: "Unit", Module: "Module",
    newUnit: "the new unit", newModule: "the new module" },
  book: { unit: "part", module: "chapter", Unit: "Part", Module: "Chapter",
    newUnit: "the new part", newModule: "the new chapter" },
};

// from: how far down the plan was when the map was opened. pressed: a press on the map is going on. late: the table is drawn
// anew once that is over (a button that goes while it is held down isn't pressed).
const mapPage = { open: false, asked: 0, trouble: "", from: 0, pressed: false, late: false, timer: null };
// The map being edited, or null.
//   subject; version: of the saved one it started from; was: that one, as JSON; course: how it is now
//   text: what is typed instead, when it is edited as text; note, drafted: from Claude's draft
//   old: it was kept from an earlier visit; auto: the things that were given their code here
//   problems (each with the thing it is about), work (minutes), tidied (the map with all its codes): what the server made of it
//   last; checks: counts what it is asked; said: the problems on show, by the thing they are about
let mapEdit = null;

// ---------------------------------------------------------------------------
// The saved map, and the panel that says what it holds
// ---------------------------------------------------------------------------

async function loadCourse() {
  const id = state.subjectId, asked = ++mapPage.asked;
  if (!id || isDiscussion()) return; // a book club has none
  let c = null, trouble = "";
  try {
    c = await api(`/api/subjects/${id}/course`);
  } catch (err) {
    trouble = plain(err);
  }
  if (asked !== mapPage.asked || id !== state.subjectId) return; // it was asked for again, or saved; or this is another subject
  mapPage.trouble = trouble;
  if (c) state.course = { ...c, subject: id };
  renderCoursePanel();
  if (mapPage.open) beginMapEdit();
}

function mapHolds(course) {
  const { unit, module } = MAP_WORDS[kindOf(course)], modules = course.units.flatMap((u) => u.modules);
  const holds = [plural(course.units.length, unit), plural(modules.length, module)];
  if (course.exams?.length) holds.push(plural(course.exams.length, "exam"));
  return holds.join(", ").replace(/, ([^,]*)$/, " and $1");
}
const mapWorth = (minutes) => (minutes ? `About ${fmtMin(minutes)} of work.` : "");

function renderCoursePanel() {
  const p = state.plan, c = state.course, begun = !!keptMaps()[state.subjectId];
  const name = c?.course?.provider || c?.course?.title;
  const said = mapPage.trouble && !c ? `It couldn't be loaded. ${mapPage.trouble}` : !c ? ""
    : !c.exists ? (p?.exists ? "There isn't one any more. The plan goes on without it." : "")
      : c.errors.length ? `It can't be used as it is: ${plural(c.errors.length, "thing")} to put right.`
        : `${name ? `${name}: ` : ""}${mapHolds(c.course)}. ${mapWorth(c.work_min)}`;
  $("#coursePanel").classList.toggle("hidden", !p || !(p.exists || p.has_course || p.map_broken || begun));
  $("#courseSummary").textContent = `${said}${begun ? " You have changes there that aren't saved yet." : ""}`.trim();
  $("#courseFollow").classList.toggle("hidden", !p?.map_changes);
}

// ---------------------------------------------------------------------------
// Its own page
// ---------------------------------------------------------------------------

opens.plan = (rest) => showMapPage(rest === "map");
const openMap = () => showView("plan", { rest: "map" });
const leaveMap = () => showView("plan", { rest: "" });

function showMapPage(on) {
  if (mapPage.open === on) return;
  if (on) mapPage.from = scroller().scrollTop;
  mapPage.open = on;
  $("#planPage").classList.toggle("hidden", on);
  $("#coursePage").classList.toggle("hidden", !on);
  scroller().scrollTop = on ? 0 : mapPage.from;
  if (on) {
    beginMapEdit(true);
    loadCourse();
  } else renderCoursePanel();
  if (state.view === "plan") $(on ? "#courseTitle" : "#planTodayTitle").focus({ preventScroll: true });
}

// What was changed and isn't saved yet is kept in this browser as it is typed, for each subject.
const keptMaps = () => kept("tutor.maps", {});
function keepMap(edit, on = true) {
  const all = keptMaps(), { subject, version, course, text, note, drafted } = edit;
  delete all[subject];
  if (on) all[subject] = { version, text, note, drafted, course: text === null ? course : null };
  try { keep("tutor.maps", Object.keys(all).length ? all : null); } catch { /* no room for it: it is still on the page */ }
}
// The subject has been deleted: a new one by its name begins with nothing.
function forgetMap(subject) {
  keepMap({ subject }, false);
  if (mapEdit?.subject === subject) mapEdit = null;
}

// Whether a map can be shown as a table: every unit a thing with a list of modules, and so on. (One that can't be was edited as
// text.)
function fitsTable(course) {
  const thing = (x) => !!x && typeof x === "object" && !Array.isArray(x), list = (x) => Array.isArray(x) && x.every(thing);
  return thing(course) && list(course.units) && course.units.every((u) => list(u.modules))
    && (!("exams" in course) || list(course.exams)) && (!("links" in course) || thing(course.links));
}

// Starts on the saved map, or goes on with what was changed here and isn't saved yet. opened: the page has just been opened.
// (What is on show already isn't drawn anew: they may be typing in it when an answer about the map comes.)
function beginMapEdit(opened = false) {
  const id = state.subjectId, c = state.course?.subject === id ? state.course : null, before = mapEdit;
  if (mapEdit?.subject !== id) mapEdit = null;
  if (c && (!mapEdit || (!mapHasWork() && mapEdit.version !== (c.version || "")))) {
    const there = c.course && fitsTable(c.course), work = keptMaps()[id];
    const course = there ? c.course : { ...(currentSubject().purpose === "life" ? { kind: "book" } : {}), units: [] };
    mapEdit = { subject: id, version: c.version || "", was: JSON.stringify(course), course: structuredClone(course),
      text: null, note: "", drafted: false, old: !!work, auto: new WeakSet(),
      problems: [], work: c.work_min ?? null, tidied: null, checks: 0, said: new WeakMap() };
    if (work) Object.assign(mapEdit, { ...work, course: work.course || mapEdit.course });
    else if (c.exists && !there) mapEdit.text = c.text; // it can only be mended as text
    if (work) checkMap(); else mapEdit.problems = aboutThings(c.problems);
  }
  if (opened || !mapEdit || mapEdit !== before) drawMapPage();
}

// Whether an edit holds something that isn't saved. saved: its subject's map as the server has it.
const mapHasWork = (edit = mapEdit, saved = state.course) => (edit.text === null ? JSON.stringify(edit.course) !== edit.was
  : edit.text.trim() !== (saved?.text || "").trim());

// Something in the map has changed: that is kept until it is saved, and looked over. redraw: more than what was typed. at:
// where the keyboard goes then (see drawMap).
function mapChanged(redraw = false, at = null) {
  Object.assign(mapEdit, { tidied: null, checks: mapEdit.checks + 1 }); // (the answer about how it was is of no use any more)
  keepMap(mapEdit, mapHasWork());
  if (redraw) drawMap(at);
  showMapProblems();
  clearTimeout(mapPage.timer);
  mapPage.timer = setTimeout(checkMap, redraw ? 0 : 500);
}

const mapToSend = ({ text, course }) => (text === null ? { course } : { text });

// Has the server look the map over: what is wrong with it and where, the codes that are missing, how much work it holds.
// Resolves to its answer, or null when there is none.
async function checkMap() {
  const edit = mapEdit;
  clearTimeout(mapPage.timer);
  if (!edit) return null;
  const checks = ++edit.checks;
  let r = null;
  if (edit.text !== null || edit.course.units.length) {
    r = await api(`/api/subjects/${edit.subject}/course?check=1`, { method: "PUT", json: mapToSend(edit) }).catch(() => null);
    if (!r || edit !== mapEdit || checks !== edit.checks) return null; // (saving says what is wrong, too)
  }
  Object.assign(edit, { problems: aboutThings(r?.problems), work: r?.work_min ?? null, tidied: r?.course || null });
  showMapProblems();
  return r;
}

// ---------------------------------------------------------------------------
// Drawing the page
// ---------------------------------------------------------------------------

function drawMapPage() {
  const ready = !!mapEdit, asText = ready && mapEdit.text !== null;
  $("#courseWait").classList.toggle("hidden", ready);
  $("#courseWait p").textContent = mapPage.trouble ? `The course map couldn't be loaded. ${mapPage.trouble}`
    : "Getting the course map…";
  $("#courseAgainBtn").classList.toggle("hidden", !mapPage.trouble);
  for (const part of [".course-tools", ".save-bar"]) $(part).classList.toggle("hidden", !ready);
  $("#courseTable").classList.toggle("hidden", !ready || asText);
  $("#courseTextBox").classList.toggle("hidden", !asText);
  $("#courseTextBtn").textContent = asText ? "Back to the table" : "Edit as text";
  for (const fills of ["#coursePasteBtn", "#courseDraftBtn"]) $(fills).classList.toggle("hidden", asText); // (the table)
  $("#courseClash").classList.add("hidden");
  if (!ready) return;
  if (asText && $("#courseText").value !== mapEdit.text) $("#courseText").value = mapEdit.text;
  drawMap();
  showMapProblems();
}

const kindOf = (course) => (course.kind === "book" ? "book" : "course");
const mapKind = () => kindOf(mapEdit.course), isBookMap = () => mapKind() === "book";
const mapModules = () => mapEdit.course.units.flatMap((u) => u.modules);
const mapName = (thing, otherwise) => [...new Set([thing.code, thing.title])].filter(Boolean).join(" ") || otherwise;
const isSimulated = (x) => ("simulated" in x ? !!x.simulated : /^SE/i.test(x.code || "")); // (as the planner: coursemap.py)
const partFor = (thing) => [...document.querySelectorAll("#courseTable .map-part")].find((node) => node.thing === thing);

const TEXT_BOX = 'input:not([type]), [type="url"]';

// The whole table, from the map as it is. at: where the keyboard goes, as [thing, control]; thing null is the table as a whole.
// Without it the keyboard stays where it is, at the same letter.
function drawMap(at = null) {
  mapPage.late = false;
  if (mapEdit.text !== null) return;
  const table = $("#courseTable"), { units, exams = [] } = mapEdit.course, here = document.activeElement;
  const [thing, control] = at || (table.contains(here) ? [here.closest(".map-part")?.thing || null, here.dataset.do] : []);
  const letters = !at && here.matches(TEXT_BOX) ? [here.selectionStart, here.selectionEnd] : null;
  const numbers = MAP_NUMBERS[mapKind()].filter(([field, , , seldom]) => !seldom || mapModules().some((m) => m[field] != null));
  table.replaceChildren(mapTop(), ...units.map((u, i) => unitPart(u, i, numbers)),
    el("div", { class: "row" }, doButton(`Add a ${MAP_WORDS[mapKind()].unit}`, "addUnit", addUnit)),
    ...(isBookMap() && !exams.length ? [] : [examsPart(exams)]));
  if (!control) return;
  const box = thing ? partFor(thing) : table, named = box?.querySelector(`[data-do="${control}"]`);
  // (A button to move something further is off at the end of its list: the one that moves it back isn't.)
  const next = named?.disabled ? box.querySelector('[data-do="up"]:enabled, [data-do="down"]:enabled') : named;
  next?.focus({ preventScroll: true });
  if (letters) next?.setSelectionRange(...letters);
}

// A part of the map, with what is wrong with it under it. It can be found again by the thing that it shows.
function mapPart(tag, thing, attrs, ...children) {
  const node = el(tag, { ...attrs, class: `map-part ${attrs.class}` }, ...children, el("ul", { class: "map-problems" }));
  node.thing = thing;
  return node;
}

// A box to type in, with its heading, which a wide table shows once at its top instead. of: whose it is. number: whether it is
// for one: "min" for a time, "count" for any other.
function mapCell(thing, of, field, heading, { full = heading, number = "", ...attrs } = {}) {
  const input = el("input", { autocomplete: "off", "data-do": field, value: thing[field] ?? "", "aria-label": `${full}, ${of}`,
    ...(number ? { inputmode: "numeric" } : {}), ...attrs, oninput: () => {
      const n = number === "min" ? minutesIn(input.value) : number ? wholeIn(input.value) : NaN;
      if (!input.value.trim() && field !== "title") delete thing[field]; else thing[field] = isNaN(n) ? input.value : n;
      if (field === "code") mapEdit.auto.delete(thing);
      mapChanged();
    } });
  if (number) input.addEventListener("change", () => { input.value = thing[field] ?? ""; }); // (1h 20m is 80 from here on)
  return el("label", { class: `map-cell ${field}` }, el("span", { "aria-hidden": "true" }, heading), input);
}

const linkCell = (thing, of) => mapCell(thing, of, "url", "Its page on the platform",
  { type: "url", inputmode: "url", placeholder: "https:// (optional)" });

const tickBox = (does, words, on, work) => el("label", { class: "map-tick" }, el("input", { type: "checkbox", "data-do": does,
  checked: on ? "" : null, onchange: (e) => work(e.target.checked) }), ` ${words}`);

function mapTop() {
  const course = mapEdit.course, book = isBookMap();
  const kind = (value, words) => el("label", { class: "map-tick" }, el("input", { type: "radio", name: "mapKind", value,
    "data-do": value, checked: value === mapKind() ? "" : null, onchange: () => turnMapInto(value) }), ` ${words}`);
  const link = (name, words) => {
    const input = el("input", { type: "url", inputmode: "url", autocomplete: "off", placeholder: "https://", "data-do": name,
      value: course.links?.[name] ?? "", oninput: () => {
        course.links = { ...course.links, [name]: input.value.trim() };
        if (!course.links[name]) delete course.links[name];
        if (!Object.keys(course.links).length) delete course.links;
        mapChanged();
      } });
    return el("label", {}, `${words} `, input);
  };
  return mapPart("div", course, { class: "panel map-top" },
    el("div", { class: "map-kinds", role: "radiogroup", "aria-label": "What it is a map of" },
      kind("course", "A course with a platform"), kind("book", "A book")),
    book ? mapCell(course, "the book", "title", "The book's title")
      : mapCell(course, "the course", "provider", "The platform's name", { placeholder: "e.g. Summit Review" }),
    book ? null : el("details", { open: course.links ? "" : null }, el("summary", {}, "Links to the platform"),
      el("p", { class: "muted small" }, "With these, an item on the plan has a button that opens the right place."),
      el("div", { class: "fields" }, link("home", "The course's own page"), link("practice", "Practice tests"),
        link("flashcards", "Flashcards"))));
}

// The grip to drag a thing by, and the buttons that move it or take it away. move: takes it one step up (-1) or down (1).
const mapGrip = (thing, what) => el("span", { class: "map-grip", "aria-hidden": "true", title: "Drag to move",
  onpointerdown: (e) => dragMap(e, thing, what) });
const MOVE_PATHS = { up: "M8 13V3.4M4 7.2l4-4 4 4", down: "M8 3v9.6m-4-3.8 4 4 4-4", remove: "m4 4 8 8m0-8-8 8" };
function mapMoves(name, up, down, move, remove) {
  const button = (does, words, work, on = true) => {
    const node = quietButton("", does, work, { "aria-label": `${words} ${name}`, title: words, disabled: !on });
    node.classList.add("icon");
    node.innerHTML = strokes(MOVE_PATHS[does]);
    return node;
  };
  return el("div", { class: "map-moves" }, button("up", "Move up", () => move(-1), up),
    button("down", "Move down", () => move(1), down), button("remove", "Remove", remove));
}

function unitPart(u, i, numbers) {
  const { units } = mapEdit.course, words = MAP_WORDS[mapKind()], name = mapName(u, words.newUnit), of = u.code || name;
  const headings = ["", "Code", words.Module, ...numbers.map(([, heading]) => heading), "Already done?"];
  const table = el("div", { class: "map-table" },
    el("div", { class: "map-heads", "aria-hidden": "true" }, ...headings.map((heading) => el("span", {}, heading))),
    el("ul", { class: "map-rows" }, ...u.modules.map((m, j) => modulePart(m, i, j, numbers))));
  table.style.setProperty("--numbers", numbers.length);
  return mapPart("div", u, { class: "panel map-unit", role: "group", "aria-label": name },
    el("div", { class: "map-head" }, mapGrip(u, "unit"), mapCell(u, of, "code", "Code"), mapCell(u, of, "title", words.Unit),
      isBookMap() ? null : linkCell(u, of),
      mapMoves(name, i > 0, i < units.length - 1, (by) => moveInMap(u, units, i + by, by < 0 ? "up" : "down"),
        () => removeFromMap(units, u, words.newUnit, [null, "addUnit"]))), table,
    doButton(`Add a ${words.module}`, "add", () => addModule(u), { class: "small" }));
}

function modulePart(m, i, j, numbers) {
  const { units } = mapEdit.course, u = units[i], words = MAP_WORDS[mapKind()];
  const name = mapName(m, words.newModule), of = m.code || name, done = howDone(m);
  // A step past the end of a unit goes on into the next one.
  const move = (by) => {
    const to = u.modules[j + by] ? u.modules : units[i + by].modules;
    moveInMap(m, to, to === u.modules ? j + by : by < 0 ? to.length : 0, by < 0 ? "up" : "down");
  };
  const pick = el("select", { "data-do": "done", "aria-label": `Already done?, ${of}`,
    onchange: () => { setDone(m, pick.value); mapChanged(true); } }, ...optionsOf(Object.entries(DONE_WORDS), done));
  return mapPart("li", m, { class: "map-row" }, mapGrip(m, "module"), mapCell(m, of, "code", "Code"),
    mapCell(m, of, "title", words.Module), ...numbers.map(([field, heading, full]) => mapCell(m, of, field, heading,
      { full, number: field.endsWith("_min") ? "min" : "count", placeholder: isOpenNumber(m, field) ? "?" : null })),
    el("label", { class: "map-cell done" }, el("span", { "aria-hidden": "true" }, "Already done?"), pick),
    mapMoves(name, i + j > 0, j < u.modules.length - 1 || i < units.length - 1, move,
      () => removeFromMap(u.modules, m, words.newModule, [u, "add"])),
    done === "new" ? null : donePart(m, done, of));
}

const optionsOf = (options, picked) => options.map(([value, words]) =>
  el("option", { value, selected: value === picked ? "" : null }, words));

// A number that a draft left open because its source didn't give it.
const isOpenNumber = (m, field) => mapEdit.drafted && m[field] == null
  && (["video_min", "mcqs", "pages"].includes(field) || mapModules().some((other) => other[field] != null));

// ---------------------------------------------------------------------------
// What of a module is done already
// ---------------------------------------------------------------------------

const DONE_WORDS = { new: "No", partial: "Partly", done: "Yes" };
const howDone = (m) => (m.state === "done" ? "done"
  : m.state === "partial" || Object.values(m.done || {}).some(Boolean) ? "partial" : "new");

function setDone(m, how) {
  if (how !== "new" || "state" in m) m.state = how;
  if (how === "new") { delete m.done; delete m.first_attempt; }
}

function donePart(m, how, of) {
  const score = (field, full) => {
    const input = el("input", { inputmode: "numeric", autocomplete: "off", "data-do": field, "aria-label": `${full}, ${of}`,
      value: m.first_attempt?.[field] ?? "", oninput: () => {
        const n = wholeIn(input.value);
        m.first_attempt = { ...m.first_attempt, [field]: isNaN(n) ? input.value : n };
        if (n === null) delete m.first_attempt[field];
        if (!Object.keys(m.first_attempt).length) delete m.first_attempt;
        mapChanged();
      } });
    return input;
  };
  const ticks = MAP_DONE[mapKind()].map(([field, words]) => tickBox(`done ${field}`, words, m.done?.[field], (on) => {
    m.done = { ...m.done, [field]: on };
    if (!on) delete m.done[field];
    mapChanged(true);
  }));
  const scored = how === "done" || m.done?.[isBookMap() ? "questions" : "mcqs"];
  const first = scored ? el("span", { class: "map-score" }, "First score, if you know it: ",
    score("correct", "Questions right"), " of ", score("total", "Questions answered")) : null;
  return el("div", { class: "map-done", role: "group", "aria-label": `What is done of ${of}` },
    ...(how === "partial" ? ticks : []), first);
}

// ---------------------------------------------------------------------------
// Exams
// ---------------------------------------------------------------------------

const examsPart = (exams) => el("section", { class: "panel map-exams", "aria-labelledby": "mapExamsTitle" },
  el("h3", { id: "mapExamsTitle" }, "Exams along the way"),
  exams.length ? null : el("p", { class: "muted" },
    "Practice exams that the course has: mini exams after some of its units, full simulated ones near the end."),
  ...exams.map((x, i) => examPart(x, i, exams)), doButton("Add an exam", "addExam", addExam, { class: "small" }));

function examPart(x, i, exams) {
  const units = mapEdit.course.units.filter((u) => u.code), codes = units.map((u) => u.code);
  const name = mapName(x, "the new exam"), of = x.code || name, full = isSimulated(x);
  const options = [["", "Choose a unit"], ...units.map((u) => [u.code, mapName(u)])];
  if (x.after && !codes.includes(x.after)) options.push([x.after, `${x.after}, which isn't here`]);
  const now = () => units.map((u, n) => u.code || codes[n]); // (one may have been changed since this was drawn)
  const after = el("select", { "data-do": "after", "aria-label": `Comes after, ${of}`, onchange: () => {
    if (after.value) x.after = now()[after.selectedIndex - 1] || after.value; else delete x.after;
    mapChanged();
  } }, ...optionsOf(options, x.after || ""));
  const covers = (code, n) => tickBox(`covers ${code}`, code, x.covers?.includes(code), (on) => {
    x.covers = now().filter((c, k) => (k === n ? on : x.covers?.includes(c)));
    if (!x.covers.length) delete x.covers;
    mapChanged();
  });
  return mapPart("div", x, { class: "map-exam", role: "group", "aria-label": name },
    el("div", { class: "map-head" }, mapGrip(x, "exam"), mapCell(x, of, "code", "Code"), mapCell(x, of, "title", "Exam"),
      mapCell(x, of, "minutes", "Minutes", { number: "min" }), linkCell(x, of),
      mapMoves(name, i > 0, i < exams.length - 1, (by) => moveInMap(x, exams, i + by, by < 0 ? "up" : "down"),
        () => removeFromMap(exams, x, "the new exam", [null, "addExam"]))),
    el("div", { class: "map-when" },
      tickBox("simulated", "A full simulated exam, for the last weeks", full, (on) => {
        x.simulated = on;
        if (on) delete x.after; // it goes by the date of the exam
        mapChanged(true);
      }),
      full ? null : el("label", { class: "map-after" }, "Comes after ", after),
      full || codes.length < 2 ? null
        : el("div", { class: "map-covers", role: "group", "aria-label": `Units that ${of} covers` },
          "Covers ", ...codes.map(covers))));
}

// ---------------------------------------------------------------------------
// Changing what is in it
// ---------------------------------------------------------------------------

function turnMapInto(kind) {
  const course = mapEdit.course, book = kind === "book";
  const swap = (thing, pairs) => {
    for (const [own, books] of thing ? pairs : []) {
      const [from, to] = book ? [own, books] : [books, own];
      if (thing[from] == null || thing[to] != null) continue;
      thing[to] = thing[from];
      delete thing[from];
    }
  };
  if (book) course.kind = "book"; else delete course.kind;
  swap(course, [["provider", "title"]]);
  for (const m of mapModules()) { swap(m, MAP_TWINS); swap(m.done, DONE_TWINS); }
  mapChanged(true);
}

const addModule = (u) => addToMap(u.modules, { title: "" });
const addUnit = () => addToMap(mapEdit.course.units, { title: "", modules: [{ title: "" }] });
const addExam = () => addToMap(mapEdit.course.exams ??= [], { title: "" });

function addToMap(list, thing, index = list.length) {
  list.splice(index, 0, thing);
  mapChanged(true, [thing, "title"]);
  partFor(thing).scrollIntoView({ block: "nearest" });
}

// Every list of the map: its units, its exams, and the modules of each unit.
const mapLists = ({ units, exams = [] }) => [units, exams, ...units.map((u) => u.modules)];

// Stops an Undo when this isn't the map they are at any more: what was done to it can be taken back only there.
function canUndo(edit) {
  if (edit === mapEdit && edit.text === null) return;
  throw new Error("The map has been opened anew since then, so that can't be undone.");
}

// nameless: what to call it if it has neither code nor title. otherwise: where the keyboard goes when the list is empty then.
function removeFromMap(list, thing, nameless, otherwise) {
  const edit = mapEdit, name = mapName(thing, nameless), at = list.indexOf(thing), next = list[at + 1] || list[at - 1];
  list.splice(at, 1);
  mapChanged(true, next ? [next, "remove"] : otherwise);
  notify(`Removed: ${name}.`, { undo: async () => {
    canUndo(edit);
    const place = Math.min(at, list.length);
    if (mapLists(edit.course).includes(list)) { addToMap(list, thing, place); return; }
    list.splice(place, 0, thing); // (its unit has been removed since then, say)
    notify(`${name} is put back, but what it was in has left the map too. Undo that as well to see it.`);
  } });
}

// Takes a thing out of its list and puts it into this one (the same, or another unit's) so that it stands at `index` there.
// control: the button that did it, which keeps the keyboard.
function moveInMap(thing, to, index, control = null) {
  const { units } = mapEdit.course, from = mapLists(mapEdit.course).find((list) => list.includes(thing));
  from.splice(from.indexOf(thing), 1);
  to.splice(index, 0, thing);
  if (from !== to && mapEdit.auto.has(thing)) delete thing.code; // it gets one that goes with its new unit
  mapChanged(true, control && [thing, control]);
  partFor(thing).scrollIntoView({ block: "nearest" });
  const unit = units.find((u) => u.modules === to), where = unit ? ` in ${mapName(unit, "its unit")}` : "";
  $("#courseMoved").textContent = `${mapName(thing, "It")} is now ${index + 1} of ${to.length}${where}.`;
}

// The codes that the server gave to what has none yet. (A box they are in is left alone until they have left it.)
function takeCodes() {
  const { tidied, course: { units, exams = [] } } = mapEdit;
  if (!tidied) return;
  const pairs = [...exams.map((x, i) => [x, tidied.exams[i]]), ...units.map((u, i) => [u, tidied.units[i]]),
    ...units.flatMap((u, i) => u.modules.map((m, j) => [m, tidied.units[i].modules[j]]))];
  let given = false, named = false; // named: a unit has got one, by which the exams call it
  for (const [thing, { code }] of pairs) {
    if (String(thing.code ?? "").trim()) continue;
    const input = partFor(thing)?.querySelector('[data-do="code"]');
    if (input && input === document.activeElement) { input.placeholder = code; continue; }
    thing.code = code;
    mapEdit.auto.add(thing);
    if (input) input.value = code;
    given = true;
    named ||= units.includes(thing);
  }
  if (named) drawExams();
  if (given) keepMap(mapEdit, mapHasWork());
}

// A unit has another code or title, by which the exams call it. (They are drawn anew alone: on a phone the keyboard goes when
// the box it types into is taken away.)
function drawExams() {
  const part = $("#courseTable .map-exams");
  if (mapPage.pressed) mapPage.late = true;
  else if (part?.contains(document.activeElement)) drawMap(); else part?.replaceWith(examsPart(mapEdit.course.exams || []));
}

// A unit's code has been changed: what speaks of the unit goes along, and the codes that were made from it here are made again.
function unitRenamed(u, was) {
  const { units, exams = [] } = mapEdit.course;
  if (!was || !u.code || was === u.code || units.some((other) => other !== u && other.code === was)) return;
  for (const x of exams) {
    if (x.after === was) x.after = u.code;
    if (Array.isArray(x.covers)) x.covers = x.covers.map((code) => (code === was ? u.code : code));
  }
  for (const m of u.modules) if (mapEdit.auto.has(m)) delete m.code;
  mapChanged();
  if (mapPage.pressed) mapPage.late = true; else drawMap();
  checkMap();
}

// ---------------------------------------------------------------------------
// Dragging, with a mouse or a finger
// ---------------------------------------------------------------------------

// what: "module" (which can go into another unit), "unit" or "exam". Escape leaves it where it was.
function dragMap(e, thing, what) {
  if (e.button) return;
  e.preventDefault();
  const { units, exams } = mapEdit.course, box = partFor(thing), grip = e.currentTarget;
  const line = el("div", { class: "map-line" }); // where it would go
  const lists = what === "module" ? units.map((u) => u.modules) : [what === "unit" ? units : exams];
  let y = e.clientY, to = null, going = true;
  const middle = (node) => { const { top, bottom } = node.getBoundingClientRect(); return (top + bottom) / 2; };
  const place = () => {
    // The unit it is over, and the place among what is in there. (Without itself: that is what the list will be.)
    const over = what === "module" ? Math.max(0, units.findLastIndex((u) => partFor(u).getBoundingClientRect().top <= y)) : 0;
    const rows = lists[over].filter((x) => x !== thing).map(partFor), index = rows.filter((node) => middle(node) < y).length;
    to = { list: lists[over], index };
    if (rows[index]) rows[index].before(line);
    else if (rows.length) rows.at(-1).after(line);
    else if (what === "module") partFor(units[over]).querySelector(".map-rows").append(line);
  };
  // Near the top or the bottom of what can be seen the page goes along.
  const goAlong = () => {
    if (!going) return;
    const { top, bottom } = $("#main").getBoundingClientRect(), edge = 60;
    const by = y < Math.max(0, top) + edge ? -10 : y > Math.min(innerHeight, bottom) - edge ? 10 : 0;
    if (by) { scroller().scrollTop += by; place(); }
    requestAnimationFrame(goAlong);
  };
  const stop = (put) => {
    if (!going) return;
    going = false;
    line.remove();
    box.classList.remove("dragged");
    document.removeEventListener("keydown", escape, true);
    if (put && to && to.list[to.index] !== thing) moveInMap(thing, to.list, to.index);
  };
  const escape = (key) => { if (key.key === "Escape") { key.stopPropagation(); key.preventDefault(); stop(false); } };
  grip.setPointerCapture(e.pointerId);
  box.classList.add("dragged");
  document.addEventListener("keydown", escape, true);
  grip.addEventListener("pointermove", (move) => { if (going) { y = move.clientY; place(); } });
  grip.addEventListener("pointerup", () => stop(true), { once: true });
  grip.addEventListener("pointercancel", () => stop(false), { once: true });
  requestAnimationFrame(goAlong);
}

// ---------------------------------------------------------------------------
// What is wrong with it, said on the box it is about
// ---------------------------------------------------------------------------

// The server's problems, each with the part of the map it is about: a module, a unit, an exam, or the map itself. (It says
// where by the way there, which is right only until something is moved.) field: which of that part's.
const aboutThings = (problems = []) => problems.map((p) => {
  const to = p.path[2] === "modules" && p.path.length > 4 ? 4 : typeof p.path[1] === "number" ? 2 : 0;
  const thing = p.path.slice(0, to).reduce((at, key) => at?.[key], mapEdit.course);
  return { ...p, thing, field: p.path[to], rest: p.path.slice(to) };
});

// A problem in the table's words. (The server speaks of the file's fields.) "" for what needn't be said.
function mapWords({ thing, rest, level, fix, message, suggestion }) {
  const field = String(rest.at(-1) ?? ""), number = MAP_FIELDS[field];
  if (fix?.rename) return `The plan doesn't know what "${field}" is.`;
  if (field === "code") return level === "error" ? "It needs a code." : "Another one has this code already.";
  if (field === "title") return "It has no name yet.";
  if (field === "minutes") return "How long does it take? In minutes.";
  if (field === "state") return `It says "${thing.state}" here, which the plan doesn't know.`;
  if (field === "first_attempt") return "First score: the right answers and all of them, in whole numbers.";
  if (field === "covers" && level === "warning") return "It covers a unit that isn't here.";
  if (field === "after" && level === "warning") {
    return isSimulated(thing) ? "" : thing.after ? "It comes after a unit that isn't here, so it is never planned."
      : "Say which unit it comes after, or that it is a full simulated exam. Until then it isn't planned.";
  }
  if (field === "url" || rest[1] && rest[0] === "links") return "That isn't a web address, so the plan doesn't use it.";
  if (field === "kind" && fix?.value === "book") return "Every module has pages to read and none has videos. Is it a book?";
  if (number && level === "error") return `${number}: a number, please, 0 or more.`;
  if (number && fix) return `${number}: that is over 20 hours. In seconds it would be ${fix.value} minutes.`;
  if (field === "read_min") return "It has no pages and no reading time, so its reading isn't planned.";
  if (field === "video_min") return "It has no videos, questions or simulations, so only its tutor sessions are planned.";
  return problemText({ message, suggestion });
}
const problemText = ({ message, suggestion }) => [`${message.replace(/\.$/, "")}.`, suggestion].filter(Boolean).join(" ");

const fixWords = ({ fix, field }) => (fix.rename ? `Use it as "${MAP_FIELDS[fix.rename] || fix.rename}"`
  : field === "kind" ? `It's a ${fix.value}` : field === "state" ? `Set it to "${DONE_WORDS[fix.value]}"` : `Use ${fix.value}`);

function fixMap({ fix, thing, rest }) {
  const owner = rest.slice(0, -1).reduce((at, key) => at?.[key], thing), field = rest.at(-1);
  if (!owner) return;
  if (fix.rename) { owner[fix.rename] = owner[field]; delete owner[field]; } else owner[field] = fix.value;
  const control = fix.rename || (field === "kind" ? fix.value : field);
  mapChanged(true, focusedByKeyboard() ? [thing, CONTROL_OF[control] || control] : null); // (the button goes)
}

const CONTROL_OF = { first_attempt: "correct", state: "done" }; // where a field's box has another name

// Brings the page in line with what the server said of the map last. Nothing moves while a press is going on: something else
// would be under the pointer when they let go.
function showMapProblems() {
  if (!mapEdit || mapPage.pressed) return;
  const table = $("#courseTable"), asText = mapEdit.text !== null, problems = mapEdit.problems;
  const lines = (asText ? problems : []).map((p) => el("li", { class: p.level }, problemText(p)));
  $("#courseTextProblems").replaceChildren(...lines);
  if (!asText) takeCodes();
  for (const list of table.querySelectorAll(".map-problems")) list.replaceChildren();
  for (const input of table.querySelectorAll("[aria-invalid]")) {
    for (const name of ["aria-invalid", "aria-describedby"]) input.removeAttribute(name);
  }
  const here = document.activeElement, typing = here.matches(TEXT_BOX), said = new WeakMap();
  for (const [n, p] of (asText ? [] : problems).entries()) {
    const box = p.thing && partFor(p.thing), words = box && mapWords(p);
    const control = CONTROL_OF[p.field] || (p.field === "links" ? p.rest[1] : p.field);
    if (!words) continue;
    const own = [...box.querySelectorAll("[data-do]")].filter((x) => x.closest(".map-part") === box);
    const input = own.find((x) => x.dataset.do === control);
    // Not yet about a box they are typing in, a row they are still filling in, or an empty one of the unit they are at.
    const empty = Object.keys(p.thing).every((key) => key === "code" || p.thing[key] === "");
    const busy = typing && (p.level === "error" ? input === here : (empty && box.closest(".map-unit") || box).contains(here));
    if (busy && !mapEdit.said.get(p.thing)?.has(words)) continue;
    said.set(p.thing, (said.get(p.thing) || new Set()).add(words));
    const id = `mapProblem${n}`, line = el("li", { class: p.level, id }, words);
    if (p.fix) line.append(" ", doButton(fixWords(p), "fix", () => fixMap(p), { class: "small" }));
    box.querySelector(":scope > .map-problems").append(line);
    if (input) { input.setAttribute("aria-invalid", String(p.level === "error")); input.setAttribute("aria-describedby", id); }
  }
  mapEdit.said = said;
  renderSaveBar();
}

const firstProblem = () => $("#courseTable:not(.hidden) li.error") || $("#courseTable:not(.hidden) li.warning");

// Takes the keyboard to the first thing that is wrong.
function showFirstProblem() {
  const first = firstProblem();
  if (!first) { if (mapEdit.text !== null) $("#courseText").focus(); return; }
  const place = $(`#courseTable [aria-describedby="${first.id}"]`) || first.querySelector("button");
  (place || first).scrollIntoView({ block: "center" });
  place?.focus({ preventScroll: true });
}

// The line beside Save: what is in the way, whether it is saved, and what it holds. And what else depends on that.
function renderSaveBar() {
  const { course, text, note, old, problems, work } = mapEdit, unsaved = mapHasWork();
  const errors = problems.filter((p) => p.level === "error").length;
  const holds = `${text === null && course.units.length ? `${mapHolds(course)}. ` : ""}${mapWorth(work)}`;
  shown($("#courseSays"), errors ? `${plural(errors, "thing has", "things have")} to be put right before this can be saved.`
    : [unsaved ? "Not saved yet." : state.course?.exists ? "Saved." : "", holds].filter(Boolean).join(" "));
  $("#courseFirstBtn").classList.toggle("hidden", !firstProblem());
  for (const button of ["#courseDiscard", "#courseSaveBtn"]) $(button).classList.toggle("hidden", !unsaved);
  $("#courseUnsaved").classList.toggle("hidden", !old || !unsaved);
  $("#courseNote").classList.toggle("hidden", !note || !unsaved);
  shown($("#courseNote"), note);
}

// ---------------------------------------------------------------------------
// Saving it
// ---------------------------------------------------------------------------

const saveMap = () => act($("#courseSaveBtn"), async () => {
  const edit = mapEdit, at = `/api/subjects/${edit.subject}/course`;
  // What has no code yet gets it first: saving gives it one, and then the map here would be another than the saved one.
  if (edit.text === null && (edit.tidied || await checkMap()) && edit === mapEdit) takeCodes();
  const sent = JSON.stringify(mapToSend(edit));
  let r;
  try {
    r = await api(at, { method: "PUT", json: { ...JSON.parse(sent), version: edit.version } });
  } catch (err) {
    if (err.status !== 409) throw err;
    // Saved somewhere else meanwhile. Or here, and only the answer was lost: then it is this very map.
    r = await api(at);
    if (JSON.stringify(r.course) !== JSON.stringify(edit.tidied)) { if (edit === mapEdit) askWhichMap(r); return; }
    r.saved = true;
  }
  if (!r.saved) {
    if (edit !== mapEdit) return;
    Object.assign(edit, { problems: aboutThings(r.problems), work: r.work_min });
    showMapProblems();
    showFirstProblem();
    return;
  }
  // Whatever they went on typing meanwhile isn't saved yet.
  const was = edit.text === null ? JSON.parse(sent).course : r.course;
  Object.assign(edit, { version: r.version, old: false, was: JSON.stringify(was) });
  if (state.subjectId !== edit.subject) { keepMap(edit, mapHasWork(edit, r)); return; }
  mapPage.asked++; // (an answer that is still on its way is about the map as it was)
  state.course = { ...r, exists: true, subject: edit.subject };
  keepMap(edit, mapHasWork());
  showMapProblems();
  await loadPlan();
  if (state.subjectId === edit.subject) await mapSaved(r);
});

// What a saved map leads to: a plan to update, or a plan to make. (Unless they have gone on to something else meanwhile: then
// that stays on show.)
async function mapSaved(r) {
  const here = state.view === "plan" && mapPage.open;
  if (here && r.map_changes) { await openFollow(); return; }
  if (!here || r.has_plan) {
    if (here) $("#courseTitle").focus({ preventScroll: true });
    notify(savedWords(r));
    return;
  }
  leaveMap();
  notify("The course map is saved. Pick a date, and the plan is made from it.");
  $("#pbExam").focus();
}

function savedWords(r) {
  const madeFor = state.plan?.book ? "book" : "course";
  if (!r.has_plan) return "The course map is saved. The Plan tab makes a plan from it.";
  if (r.map_changes) return "The course map is saved. The Plan tab can update the plan to it: see the course map there.";
  if (r.names_taken) return "The course map is saved, and the plan has taken it over.";
  if (state.plan?.exists && madeFor !== kindOf(r.course)) {
    return `The course map is saved. The plan was made for a ${madeFor}, so it stays as it is until you start it over in `
      + "Plan settings.";
  }
  // (When the answer to a save was lost, it isn't known whether there were names to take over.)
  return `The course map is saved.${r.names_taken === false ? " The plan stays as it is." : ""}`;
}

// The map has been saved somewhere else since this edit began. now: that one.
function askWhichMap(now) {
  const box = $("#courseClash"), choose = (words, onclick) => el("button", { type: "button", onclick }, words);
  box.replaceChildren(el("p", {}, "The course map was saved somewhere else after you began here. Which one should it be?"),
    el("div", { class: "row" }, choose("Save mine in its place", () => {
      mapEdit.version = now.version;
      box.classList.add("hidden");
      saveMap();
    }), choose("Take the other one", () => {
      state.course = { ...now, subject: mapEdit.subject };
      dropMapWork("This is the map that was saved somewhere else.");
    })));
  box.classList.remove("hidden");
  box.scrollIntoView({ block: "center" });
  box.querySelector("button").focus({ preventScroll: true });
}

// Back to the saved map, and with Undo to what it was going to be.
function dropMapWork(say) {
  const edit = mapEdit;
  keepMap(edit, false);
  mapEdit = null;
  beginMapEdit();
  $("#courseTitle").focus({ preventScroll: true });
  notify(say, { undo: async () => {
    keepMap(edit);
    if (state.subjectId !== edit.subject) return;
    mapEdit = edit;
    drawMapPage();
  } });
}

// ---------------------------------------------------------------------------
// As text
// ---------------------------------------------------------------------------

async function switchMapText() {
  const edit = mapEdit;
  if (edit.text === null) {
    // As it is in the file, or once something has changed, as it would be written there.
    const text = !mapHasWork() ? state.course?.text : edit.course.units.length ? (await checkMap())?.text : "";
    if (edit !== mapEdit) return;
    edit.text = text || JSON.stringify(edit.course, null, 1);
  } else {
    let course = edit.text.trim() ? null : { units: [] };
    try { course ??= JSON.parse(edit.text); } catch { /* the line under the text says where */ }
    if (!fitsTable(course)) {
      checkMap();
      throw new Error("The table can't show this yet. Put right first what is said under the text.");
    }
    Object.assign(edit, { text: null, course });
  }
  drawMapPage();
  mapChanged();
  $(edit.text === null ? "#courseTextBtn" : "#courseText").focus();
}

function wireCourse() {
  $("#courseOpenBtn").addEventListener("click", openMap);
  $("#courseFollow").addEventListener("click", (e) => act(e.currentTarget, openFollow));
  $("#courseBack").addEventListener("click", leaveMap);
  $("#courseAgainBtn").addEventListener("click", (e) => act(e.currentTarget, loadCourse));
  $("#courseTextBtn").addEventListener("click", (e) => act(e.currentTarget, switchMapText));
  $("#courseText").addEventListener("input", () => { if (mapEdit) { mapEdit.text = $("#courseText").value; mapChanged(); } });
  $("#courseSaveBtn").addEventListener("click", saveMap);
  $("#courseFirstBtn").addEventListener("click", showFirstProblem);
  for (const button of ["#courseDiscard", "#courseDiscardOld"]) {
    $(button).addEventListener("click", () => dropMapWork("Your changes are gone, and this is the map as it was saved."));
  }
  $("#coursePage").addEventListener("pointerdown", () => { mapPage.pressed = true; }, true);
  const letGo = () => {
    mapPage.pressed = false;
    if (mapPage.late && mapEdit) drawMap();
    showMapProblems();
  };
  for (const type of ["pointerup", "pointercancel"]) { // (letGo: once the click has been dealt with)
    window.addEventListener(type, () => { if (mapPage.pressed) setTimeout(letGo); }, true);
  }
  const table = $("#courseTable"), ofUnit = ".map-unit > .map-head", unitCode = `${ofUnit} [data-do="code"]`;
  let code = ""; // of the unit whose code they may be about to change
  table.addEventListener("focusin", (e) => { code = e.target.matches(unitCode) ? e.target.value.trim() : ""; });
  table.addEventListener("change", (e) => {
    // (setTimeout: once the keyboard has gone where it was going)
    if (e.target.matches(`${ofUnit} [data-do="title"]`)) setTimeout(drawExams);
    if (!e.target.matches(unitCode)) return;
    const { thing } = e.target.closest(".map-part"), was = code;
    setTimeout(() => unitRenamed(thing, was));
  });
  // What was held back while they were in a box or a row is said once they have left it.
  table.addEventListener("focusout", () => setTimeout(showMapProblems));
  // Enter goes down a column, and from its end on to a new row.
  table.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || !e.target.matches(".map-row input:not([type])")) return;
    e.preventDefault();
    const row = e.target.closest(".map-row"), rows = [...row.parentElement.children], next = rows[rows.indexOf(row) + 1];
    if (next) next.querySelector(`[data-do="${e.target.dataset.do}"]`)?.focus();
    else addModule(row.closest(".map-unit").thing);
  });
  wireMapTools();
}
