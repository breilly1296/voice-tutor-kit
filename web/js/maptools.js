"use strict";

// ---------------------------------------------------------------------------
// The course map (course.js) without typing it: a table pasted from somewhere else, or a draft by Claude. And after a map with
// a plan has been changed, the plan that follows it.
// ---------------------------------------------------------------------------

// Puts another map in the place of the one that is being edited, and says so, with a way back.
function replaceMap(course, say, { note = "", drafted = false, sticky = false } = {}) {
  const edit = mapEdit, was = { course: edit.course, text: edit.text, note: edit.note, drafted: edit.drafted };
  const show = (map) => {
    Object.assign(edit, map, { tidied: null, problems: [] }); // (those were about the other one)
    drawMapPage();
    mapChanged();
  };
  show({ course, text: null, note, drafted });
  $("#courseTitle").focus({ preventScroll: true });
  notify(say, { sticky, undo: async () => {
    canUndo(edit);
    show(was);
  } });
}

// ---------------------------------------------------------------------------
// A pasted table
// ---------------------------------------------------------------------------

// subject: whose map it is for. kind, columns: what they say it is; null leaves that to the server. headings: of the columns
// they said it of. got: what was made of it. trouble: why nothing was. into: the unit its modules go to, when it names none
// itself. asked: counts what is asked.
let pasted = { subject: null, asked: 0 };
let pasteTimer = null;

function openPaste() {
  if (pasted.subject !== state.subjectId) {
    pasted = { subject: state.subjectId, kind: null, columns: null, got: null, trouble: "", into: "", asked: pasted.asked };
    $("#pasteText").value = "";
  }
  drawPasted();
  openDialog($("#pasteDlg"));
  $("#pasteText").focus();
}

// Until it has been read as it is now, none of it goes into the map: that would be what was read before.
const notYetRead = () => { for (const button of ["#pasteAdd", "#pasteReplace"]) $(button).disabled = true; };

async function readPasted() {
  notYetRead();
  const paste = pasted, asked = ++paste.asked, text = $("#pasteText").value;
  const late = () => paste !== pasted || asked !== paste.asked || paste.subject !== mapEdit?.subject;
  if (late()) return; // (another subject is on show)
  const what = { text, columns: paste.columns, kind: paste.kind || (mapEdit.course.units.length ? mapKind() : null) };
  let got = null, trouble = "";
  if (text.trim()) {
    try {
      got = await api(`/api/subjects/${paste.subject}/course/table`, { method: "POST", json: what });
    } catch (err) {
      trouble = plain(err);
    }
  }
  if (late()) return;
  if (got && paste.columns && paste.headings !== headingsOf(got)) { // another table than the one they said it of
    paste.columns = null;
    readPasted();
    return;
  }
  Object.assign(paste, { got, trouble });
  drawPasted();
}

const headingsOf = (got) => JSON.stringify(got.columns.map((c) => c.heading));

// What a column can't hold in a table of the one kind, because it belongs to the other.
const NOT_IN = {
  book: ["videos", "video_min", "mcqs", "mcq_min", "tbss", "tbs_min"],
  course: ["pages", "read_min", "questions", "questions_min", "scenarios", "sections"],
};

function drawPasted() {
  const { got, trouble } = pasted, { units } = mapEdit.course, course = got?.course, box = $("#pasteSeen");
  $("#pasteProblem").textContent = trouble;
  $("#pasteAdd").textContent = units.length ? "Add it to the map" : "Put it in the map";
  $("#pasteAdd").disabled = !course || (units.length > 0 && kindOf(course) !== mapKind());
  $("#pasteReplace").classList.toggle("hidden", !units.length);
  $("#pasteReplace").disabled = !course;
  if (!got) {
    const again = () => doButton("Try again", "again", (b) => act(b, readPasted), { class: "small" });
    box.replaceChildren(...(trouble ? [el("div", { class: "row" }, again())] : []));
    return;
  }
  const picked = document.activeElement.dataset.do; // (a choice that was just made keeps the keyboard)
  const lines = got.not_understood.map((p) => el("li", {}, p.line ? `Line ${p.line}, “${p.text}”: ` : "", problemText(p)));
  const found = course ? [...pasteChoices(got, course, units),
    el("p", {}, el("b", {}, `${mapHolds(course)}.`), ` ${mapWorth(got.work_min)}`), previewOf(course)] : [];
  if (lines.length) found.push(el("div", {}, el("h3", {}, "What to look at"), el("ul", { class: "seen-problems" }, ...lines)));
  box.replaceChildren(...found);
  if (picked) box.querySelector(`[data-do="${picked}"]`)?.focus();
}

// What the learner can say about a pasted table: what it is, where its modules go, and what each of its columns holds.
function pasteChoices(got, course, units) {
  const pick = (words, does, picked, options, work) => el("label", {}, `${words} `,
    el("select", { "data-do": does, onchange: (e) => work(e.target.value) }, ...optionsOf(options, picked)));
  const kinds = [["course", "A course with a platform"], ["book", "A book"]], unit = MAP_WORDS[mapKind()].unit;
  const kind = pick("What it is", "kind", kindOf(course), kinds, (value) => {
    Object.assign(pasted, { kind: value, columns: null });
    readPasted();
  });
  const places = [["", `A ${unit} of their own`], ...units.map((u, i) => [String(i), mapName(u, "The new one")])];
  const into = course.units.length === 1 && units.length
    ? pick("Put them in", "into", pasted.into, places, (value) => { pasted.into = value; }) : null;
  const fields = Object.entries(got.fields).filter(([field]) => !NOT_IN[kindOf(course)].includes(field))
    .map(([field, said]) => [field, MAP_FIELDS[field] || said[0].toUpperCase() + said.slice(1)]);
  const columns = got.columns.map(({ heading, field }, i) => pick(heading || `Column ${i + 1}`, `column ${i}`, field || "",
    [["", "Not used"], ...fields], (value) => {
      pasted.columns = got.columns.map((c, n) => (n === i ? value || null : c.field === value ? null : c.field));
      pasted.headings = headingsOf(got);
      readPasted();
    }));
  return [el("div", { class: "fields" }, kind, into),
    el("fieldset", {}, el("legend", {}, "What each column holds"), el("div", { class: "fields" }, ...columns))];
}

// The units and modules that were found, with the numbers they have.
function previewOf(course) {
  const modules = course.units.flatMap((u) => u.modules), kind = kindOf(course);
  const numbers = MAP_NUMBERS[kind].filter(([field]) => modules.some((m) => m[field] != null));
  const headings = ["Code", MAP_WORDS[kind].Module, ...numbers.map(([, heading]) => heading)];
  const head = headings.map((words) => el("th", { scope: "col" }, words)), cell = (x) => el("td", {}, String(x ?? ""));
  const rows = (u) => el("tbody", {}, el("tr", {}, el("th", { colspan: head.length, scope: "rowgroup" }, mapName(u, ""))),
    ...u.modules.map((m) => el("tr", {}, cell(m.code), cell(m.title), ...numbers.map(([field]) => cell(m[field])))));
  return el("div", { class: "seen", tabindex: "0", role: "region", "aria-label": "What was found" },
    el("table", {}, el("thead", {}, el("tr", {}, ...head)), ...course.units.map(rows)));
}

const sameWords = (a, b) => !!a && !!b && a.trim().toLowerCase() === b.trim().toLowerCase();
// The one of a list that something pasted is: by its name (if several have that, the one with its code too), or by its code if
// the names don't say otherwise.
function twinOf(list, x) {
  const named = list.filter((y) => sameWords(y.title, x.title));
  return named.find((y) => y.code === x.code) || named[0] || list.find((y) => y.code === x.code && (!y.title || !x.title));
}

const NO_UNIT = ["All modules", "All chapters"]; // what a table that names no unit is given for one (maptable.py)

// A map with what was pasted in it. What is there already takes the pasted numbers; what is new comes at the end of its list,
// and gets another code if its own is taken. A module is looked for in the unit that the table says it is in, as each of them
// may have an "Introduction": anywhere only if it names no unit. into: the unit that they all go to, by its place, or "".
function withPasted(from, into) {
  const course = structuredClone(mapEdit.course), { units } = course, all = () => units.flatMap((u) => u.modules);
  const chosen = from.units.length === 1 ? units[into] : null; // (a table with several units says where each goes)
  const anywhere = NO_UNIT.includes(from.units[0].title), used = new Set(); // used: what a pasted row was for already
  const use = (thing) => { if (thing) used.add(thing); return thing; };
  const find = (list, x) => use(twinOf(list.filter((y) => !used.has(y)), x));
  const put = (list, x, every) => {
    const { code, ...rest } = x;
    return use(list[list.push(every.some((y) => y.code === code) ? rest : x) - 1]);
  };
  // (The exams call a unit by its code, so that can't wait until the server gives it one.)
  const putUnit = ({ code, ...u }) => {
    while (units.some((y) => y.code === code)) code = code.replace(/\d*$/, (n) => (n ? +n + 1 : "-2"));
    return use(units[units.push({ code, ...u, modules: [] }) - 1]);
  };
  let added = 0, changed = 0;
  const codes = {}; // the units' codes in this map, by those in the table
  for (const { modules, ...u } of from.units) {
    let unit = chosen || find(units, u);
    for (const { code, ...m } of modules) {
      const x = { code, ...m }, there = (unit && find(unit.modules, x)) || (anywhere && find(all(), x));
      if (there) { Object.assign(there, m); changed++; continue; }
      unit ||= putUnit(u);
      // (A code that was made from its unit's is of no use in another unit.)
      put(unit.modules, unit.code !== u.code && code?.startsWith(`${u.code}-`) ? m : x, all());
      added++;
    }
    if (unit?.code) codes[u.code] = unit.code;
  }
  for (const { after, covers = [], ...x } of from.exams || []) {
    const exams = course.exams ??= [], these = covers.map((code) => codes[code]).filter(Boolean);
    if (codes[after]) x.after = codes[after];
    if (these.length) x.covers = these;
    // (Each unit may have a "Mini exam": one after a unit that isn't in the table is another one.)
    const likely = exams.filter((y) => anywhere || !y.after || Object.values(codes).includes(y.after));
    const there = find(likely.filter((y) => y.after === x.after), x) || find(likely, x);
    if (there) Object.assign(there, { ...x, code: there.code }); else put(exams, x, exams);
  }
  return { course, added, changed };
}

function usePasted(replace) {
  const from = pasted.got.course, word = MAP_WORDS[kindOf(from)].module;
  let course, say;
  if (replace || !mapEdit.course.units.length) {
    course = { ...mapEdit.course, units: from.units, exams: from.exams, kind: from.kind };
    for (const none of ["exams", "kind"]) if (!from[none]) delete course[none];
    say = `In the table now: ${mapHolds(from)}.`;
  } else {
    const { added, changed, ...now } = withPasted(from, pasted.into);
    course = now.course;
    say = [added && `Added: ${plural(added, word)}.`,
      changed && `${plural(changed, word)} that ${changed === 1 ? "was" : "were"} there took the pasted numbers.`]
      .filter(Boolean).join(" ");
  }
  pasted.subject = null; // it has been used: the next one starts empty
  $("#pasteDlg").close();
  replaceMap(course, `${say} Look it over, then save it.`);
}

// ---------------------------------------------------------------------------
// A draft by Claude
// ---------------------------------------------------------------------------

// from: what the draft would be made from, as JSON. price: about what that would cost, in dollars: undefined while that isn't
// known, null if it can't be. asked: counts how often it was asked for. going: the name of the subject for which one is being
// written. sources: what was typed about where to look, by subject.
const draft = { from: "", price: undefined, asked: 0, going: "", sources: {} };
let draftTimer = null;

// The files a map can be drafted from. (Called whenever the list of files has been drawn: materials.js.)
function fillCourseMaterials() {
  const sel = $("#courseMaterial"), files = (state.detail?.materials || []).map((m) => [m.id, m.name]);
  if (sel.dataset.files === JSON.stringify(files)) return;
  const chosen = files.some(([id]) => id === sel.value) ? sel.value : "";
  sel.dataset.files = JSON.stringify(files);
  sel.replaceChildren(...optionsOf([["", files.length ? "None" : "You have no files here yet"], ...files], chosen));
}

const draftFrom = () => ({ source: $("#courseSource").value.trim(), material_id: $("#courseMaterial").value || null });
const canDraft = () => { const { source, material_id } = draftFrom(); return !!(source || material_id); };

// Whether it would be made from something else than before: then the price that is known, or on its way, is no use any more.
function draftChanged() {
  const from = JSON.stringify([state.subjectId, draftFrom()]);
  if (from === draft.from) return false;
  Object.assign(draft, { from, price: undefined, asked: draft.asked + 1 });
  return true;
}

function openDraft() {
  $("#draftProblem").textContent = "";
  $("#courseSource").value = draft.sources[state.subjectId] || "";
  draftChanged();
  sayDraft();
  openDialog($("#draftDlg"));
  $("#courseSource").focus();
  if (canDraft() && draft.price === undefined) priceDraft();
}

function sayDraft() {
  const { price, going } = draft, replaces = mapEdit?.course.units.length > 0;
  $("#draftBtn").textContent = going ? "Drafting…" : price ? `Draft it (${fmtDollars(price)})` : "Draft it";
  $("#draftBtn").disabled = going || !canDraft();
  $("#draftClose").textContent = going ? "Close" : "Cancel";
  shown($("#draftSays"), going
    ? `Claude is writing the course map for ${going}. That takes a minute or two. You can close this and do something else.`
    : mapEdit && isBookMap() ? "This makes the map of a course, with videos and questions. For a book, paste its contents page under "
      + "“Paste a table” instead: that costs nothing, and gives each chapter its pages."
    : price === null ? "What this costs isn't known for the model you use."
      : `It fills the table for you to check. ${replaces ? "What is in the table now makes way for it. " : ""}`
        + "Nothing is saved until you save it.");
}

// What a draft from this would cost. (Asking that costs nothing.)
async function priceDraft() {
  const asked = ++draft.asked;
  draft.price = undefined;
  sayDraft();
  if (!canDraft()) return;
  let price, trouble = "";
  try {
    const at = `/api/subjects/${state.subjectId}/course/draft?estimate=1`;
    price = (await api(at, { method: "POST", json: draftFrom() })).dollars;
  } catch (err) {
    trouble = plain(err);
  }
  if (asked !== draft.asked) return;
  draft.price = price;
  $("#draftProblem").textContent = trouble;
  sayDraft();
}

// Nothing is drafted before the button has said what it costs: until then a press asks for that.
async function draftMap() {
  if (draft.price === undefined) { await priceDraft(); return; }
  const edit = mapEdit, { name } = currentSubject();
  draft.going = name;
  $("#draftProblem").textContent = "";
  sayDraft();
  try {
    const r = await api(`/api/subjects/${edit.subject}/course/draft`, { method: "POST", json: draftFrom() });
    const cost = r.cost ? ` The draft cost ${inDollars(r.cost)}.` : "", holds = mapHolds(r.course);
    const open = mapEdit?.subject === edit.subject, seen = mapPage.open && state.view === "plan";
    if (open && state.subjectId === edit.subject) {
      $("#draftDlg").close();
      replaceMap(r.course, `${seen ? `Claude's draft is in the table: ${holds}.`
        : `The course map is drafted: ${holds}. It is on the Plan tab, for you to look over and save.`}${cost}`,
      { note: r.note, drafted: true, sticky: !seen });
    } else { // they have gone on to another subject: it is kept for when they come back
      const typed = keptMaps()[edit.subject]; // (what wasn't saved there makes way for it)
      const lay = (map) => {
        if (mapEdit?.subject === edit.subject) mapEdit = null;
        keepMap({ subject: edit.subject, ...map });
        if (mapPage.open && state.subjectId === edit.subject) beginMapEdit(true); else renderCoursePanel();
      };
      lay({ version: edit.version, course: r.course, text: null, note: r.note, drafted: true });
      notify(`The course map for ${name} is drafted: ${holds}. It waits on that subject's Plan tab for you to save it.${cost}`,
        { sticky: true, undo: typed && (async () => lay(typed)) });
    }
    draft.price = undefined;
  } catch (err) {
    if ($("#draftDlg").open && edit === mapEdit) $("#draftProblem").textContent = plain(err);
    else notify(`The course map for ${name} couldn't be drafted. ${plain(err)}`, { kind: "error", sticky: true });
  } finally {
    draft.going = "";
    sayDraft();
  }
}

// ---------------------------------------------------------------------------
// The plan that follows a changed map
// ---------------------------------------------------------------------------

// What taking the map over would change. subject; report: as the server has it, with these answers; questions: which module is
// which; answers: { old code: its new one, or null for a module that is gone }, at first as the server takes it; taken: it has
// been done.
let follow = null;

const askFollow = (subject, renamed) => api(`/api/subjects/${subject}/plan/from-map`, { method: "POST", json: { renamed } });

async function openFollow() {
  const subject = state.subjectId, report = await askFollow(subject, {}), { questions } = report;
  if (subject !== state.subjectId) return;
  follow = { subject, report, questions, answers: Object.fromEntries(questions.map((q) => [q.old, q.new])), taken: false };
  $("#followProblem").textContent = "";
  drawFollow();
  openDialog($("#followDlg"));
}

function drawFollow() {
  const { report: r, questions, answers } = follow, most = 5;
  const list = (title, items, words = (x) => x.title) => (items.length ? el("section", {}, el("h3", {}, title), el("ul", {},
    ...items.slice(0, items.length > most + 1 ? most : items.length).map((x) => el("li", {}, words(x))),
    items.length > most + 1 ? el("li", { class: "muted" }, `and ${items.length - most} more`) : null)) : null);
  const name = (code, title) => mapName({ code, title }, "");
  const ask = (q) => {
    const choice = (value, words) => el("label", { class: "pick" }, el("input", { type: "radio", name: `follow ${q.old}`,
      checked: answers[q.old] === value ? "" : null, onchange: () => answerFollow(q.old, value) }), " ", el("span", {}, words));
    return el("fieldset", {}, el("legend", {}, `Is “${name(q.old, q.old_title)}” now “${name(q.new, q.new_title)}”?`),
      el("p", { class: "muted small" }, `You have done something of it: ${q.items.join(", ")}.`),
      choice(q.new, "Yes, it's the same one"),
      choice(null, `No. Keep what I did, and plan the ${q.what} there is now from its start`));
  };
  $("#followBody").replaceChildren(...[
    el("p", {}, "The course map has changed since the plan was made. This is what taking that over does. "
      + "What you have done stays, with its scores."),
    ...questions.map(ask),
    list(`On the plan from now on: ${plural(r.added.length, "item")}`, r.added),
    list(`Off the plan: ${plural(r.removed.length, "item")}`, r.removed),
    list(`With another time: ${plural(r.retimed.length, "item")}`, r.retimed,
      (x) => `${x.title}: ${fmtMin(x.after)}, it was ${fmtMin(x.before)}`),
    list("Under another name", r.renamed, (x) => `${x.old} is ${name(x.new, x.title)} now`),
    list("In this order from now on", r.moved),
    list("Done already, and no longer in the map: they stay in what you have done", r.done_but_gone),
    el("p", {}, el("b", {}, standsWords(r)))].filter(Boolean));
}

// How the plan would stand with the change, next to how it does now.
function standsWords({ before, after }) {
  const goal = toDate(state.plan), behind = before.status === "behind", now = fmtMin(before.overflow_min);
  if (after.status !== "behind") return `Everything fits before ${goal} then${behind ? `, where ${now} doesn't now` : ""}.`;
  return `${fmtMin(after.overflow_min)} of work won't fit before ${goal} then${behind ? `, where it is ${now} now` : ""}.`;
}

async function answerFollow(old, value) {
  const mine = follow;
  mine.answers[old] = value;
  await act($("#followBtn"), async () => {
    let asked;
    do { // (they may give another answer while this one is on its way)
      asked = JSON.stringify(mine.answers);
      mine.report = await askFollow(mine.subject, mine.answers);
      if (mine !== follow) return;
    } while (asked !== JSON.stringify(mine.answers));
    const at = document.activeElement, spot = at.name && [...document.getElementsByName(at.name)].indexOf(at);
    drawFollow();
    if (spot >= 0) document.getElementsByName(at.name)[spot].focus({ preventScroll: true });
  }, { say: (text) => { $("#followProblem").textContent = text; } });
}

const updatePlan = () => act($("#followBtn"), async () => {
  const { subject, answers, report: { version } } = follow;
  await changePlan("/from-map", { renamed: answers, version, apply: true }, subject);
  follow.taken = true;
  $("#followDlg").close();
  if (subject === state.subjectId) leaveMap();
  await sayReplaced("The plan follows the course map now.", subject);
}, { say: (text) => { $("#followProblem").textContent = text; } });

function wireMapTools() {
  for (const button of document.querySelectorAll("#planBegin [data-map]")) {
    button.addEventListener("click", async () => {
      openMap();
      await loadCourse();
      if (!mapEdit) return; // (the page says why)
      const fillIn = () => { if (!mapEdit.course.units.length) addUnit(); };
      ({ paste: openPaste, draft: openDraft, fill: fillIn })[button.dataset.map]();
    });
  }
  $("#coursePasteBtn").addEventListener("click", openPaste);
  $("#pasteText").addEventListener("input", () => {
    notYetRead();
    clearTimeout(pasteTimer);
    pasteTimer = setTimeout(readPasted, 300);
  });
  $("#pasteClose").addEventListener("click", () => $("#pasteDlg").close());
  $("#pasteReplace").addEventListener("click", () => usePasted(true));
  $("#pasteForm").addEventListener("submit", (e) => { e.preventDefault(); if (pasted.got?.course) usePasted(false); });

  $("#courseDraftBtn").addEventListener("click", openDraft);
  for (const type of ["input", "change"]) {
    $("#draftForm").addEventListener(type, () => {
      draft.sources[state.subjectId] = $("#courseSource").value;
      if (!draftChanged()) return; // (a box says so once more when they leave it, for the button say)
      $("#draftProblem").textContent = "";
      sayDraft();
      clearTimeout(draftTimer);
      draftTimer = setTimeout(priceDraft, 500);
    });
  }
  $("#draftClose").addEventListener("click", () => $("#draftDlg").close());
  $("#draftForm").addEventListener("submit", (e) => { e.preventDefault(); act($("#draftBtn"), draftMap); });

  $("#followNot").addEventListener("click", () => $("#followDlg").close());
  $("#followDlg").addEventListener("close", () => {
    if (follow.taken || !mapPage.open || follow.subject !== state.subjectId) return;
    notify("The map is saved, and the plan stays as it is. The Plan tab can still update it: see the course map there.");
  });
  $("#followForm").addEventListener("submit", (e) => { e.preventDefault(); updatePlan(); });
}
