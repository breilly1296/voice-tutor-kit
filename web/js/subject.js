"use strict";

// ---------------------------------------------------------------------------
// The subjects, and the one on show
// ---------------------------------------------------------------------------

const subjectList = { loaded: false, trouble: "" }; // whether the list is here yet, or why it couldn't be had
let detailTrouble = null; // why the subject on show couldn't be opened: { why, part: what can't be read, if the copies have it }
let detailAsk = 0;       // counts the requests for its detail: the answer to an earlier one is dropped (see refreshDetail)
let planAsked = false;   // its plan has been looked for: the Plan and Calendar tabs have something to show, or to say
let firstSteps = null;   // the subject just made, while what to do next is shown

const currentSubject = () => state.subjects.find((s) => s.id === state.subjectId) || null;

// A book club (a subject with the discussion style): talked about, not tutored. Its Progress tab is its
// notebook of writing ideas instead of a topic tracker.
const isDiscussion = () => currentSubject()?.style === "discussion";

// Whether a session is open in this window. (One that is being carried on in another may be over by now: the server knows.)
const inSession = () => sessionOpen() && !state.moved;

// Returns whether the list came. The subject on show is the one of last time, or else the first.
async function loadSubjects() {
  subjectList.trouble = "";
  showPlace();
  try {
    state.subjects = await api("/api/subjects");
    subjectList.loaded = true;
    if (!currentSubject()) chooseSubject(state.subjects[0]?.id || null);
  } catch (err) {
    subjectList.trouble = plain(err);
  }
  fillPicker();
  showPlace();
  return !subjectList.trouble;
}

// A subject that was on the list last time and isn't now has been deleted somewhere else, or it can't be read. In that case
// the server says what is wrong and what to do, and so does the page each time it is opened, until it is put right. (A
// browser that has never been here can't miss one: it asks too.)
async function sayDamaged() {
  const here = state.subjects.map((s) => s.id), known = kept("tutor.subjects", null);
  const gone = !known || known.some((id) => !here.includes(id));
  const damaged = gone ? await api("/api/damaged").catch(() => null) : []; // (no answer: it is asked again next time)
  if (!damaged) return;
  keep("tutor.subjects", [...here, ...damaged.map((d) => d.id)]);
  if (damaged.length) notify(damaged.map((d) => d.message).join(" "), { kind: "error", sticky: true });
}

function chooseSubject(id) {
  state.subjectId = id;
  if (id) localStorage.setItem("tutor.subject", id); else localStorage.removeItem("tutor.subject");
}

function fillPicker() {
  const sel = $("#subjectSelect");
  const names = state.subjects.map((s) => [s.id, s.name]);
  if (!names.length) names.push(["", subjectList.loaded ? "No subjects yet" : ""]);
  // (Filled again only for a change: it may be open, and this runs every few seconds while a file is read in.)
  if (sel.dataset.names !== JSON.stringify(names)) {
    sel.dataset.names = JSON.stringify(names);
    sel.replaceChildren(...names.map(([id, name]) => el("option", { value: id }, name)));
  }
  sel.value = state.subjectId || "";
  lockSubject(startPage.starting || inSession());
  for (const item of document.querySelectorAll('#subjectMenu [data-do]')) {
    item.disabled = item.dataset.do !== "add" && !currentSubject();
  }
}

// A session belongs to one subject: the picker is off until it has ended.
function lockSubject(on) {
  const sel = $("#subjectSelect");
  sel.disabled = on || !state.subjects.length;
  sel.title = on ? "End the session to change subject" : currentSubject()?.name || "";
}

// A subject as the server now has it, in the list and wherever else it is held.
function putSubject(s) {
  state.subjects = [...state.subjects.filter((x) => x.id !== s.id), s].sort((a, b) => (a.id < b.id ? -1 : 1));
  if (state.detail?.subject.id === s.id) state.detail.subject = s;
  fillPicker();
}

// Show another subject (null: none is left). What belonged to the last one goes first, so nothing of it is seen, or saved,
// under the new one's name. Resolves when the new one's is in.
function setSubject(id) {
  chooseSubject(id);
  Object.assign(state, { detail: null, plan: null, planAll: null, course: null, openScore: null });
  Object.assign(state.cal, { data: null, month: null, day: null });
  detailTrouble = null;
  planAsked = false;
  for (const box of document.querySelectorAll("#courseSource, #courseText")) box.value = "";
  for (const view of VIEWS) {
    if (rests[view]) opens[view]?.(""); // a page of a file that was open closes with its subject
    delete scrolls[view];
    setAddress(view);
  }
  if (!inSession()) clearSession();
  renderProgress();
  renderMaterials();
  renderCalendar();
  fillPicker();
  showPlace();
  scroller().scrollTop = 0;
  return loadSubject();
}


// Everything the tabs need to know about the subject on show. Resolves when it is in.
async function loadSubject() {
  const id = state.subjectId;
  if (!id) return;
  loadedAt = Date.now();
  if (state.view === "plan") loadCourse();
  if (state.view === "calendar") loadCalendar();
  const planned = loadPlan().finally(() => {
    if (id !== state.subjectId) return;
    planAsked = true;
    // A book club has no Plan tab, and a subject without a plan no Calendar.
    if (state.view && tabOf(state.view).classList.contains("hidden")) showView("session", { push: false });
    else showPlace();
  });
  await Promise.all([refreshDetail(), planned]);
}


// Ask again for what is known about the subject on show. It says itself what goes wrong. (How far files are that are being
// read is asked in materials.js, see watch there.)
async function refreshDetail() {
  const s = currentSubject(), ask = ++detailAsk;
  if (!s) return;
  let d;
  try {
    d = await api(`/api/subjects/${s.id}`);
  } catch (err) {
    if (ask !== detailAsk) return;
    if (err.status === 404) { subjectGone(s); return; }
    if (state.detail) {
      notify(`${s.name} couldn't be refreshed. ${plain(err)}`, { kind: "error", again: () => refreshDetail() });
    } else {
      const [, part] = (err.status === 500 && /^(progress|plan|course|ideas)\.json in /.exec(err.detail)) || [];
      detailTrouble = { why: plain(err), part };
      showPlace();
    }
    return;
  }
  if (ask !== detailAsk) return; // asked for again since, for this subject or another: that answer counts
  state.detail = d;
  detailTrouble = null;
  putSubject(d.subject);
  renderProgress();
  renderMaterials();
  showPlace();
}

// Deleted on another device, or in another window.
function subjectGone(s) {
  state.subjects = state.subjects.filter((x) => x.id !== s.id);
  notify(`${s.name} isn't here any more. It was deleted somewhere else.`);
  setSubject(state.subjects[0]?.id || null);
}

// ---------------------------------------------------------------------------
// Making a subject, or bringing in a copy of one
// ---------------------------------------------------------------------------

// What each kind is to the server, and what is worth telling the tutor about it. (A book's course map makes its plan a
// book's: see plan.py. Until there is one, its description says what it is.)
const KINDS = {
  course: { style: "", purpose: "exam", ask: "The course or exam and its date, the textbook, how you like to study" },
  book: { style: "", purpose: "life", ask: "The author and edition, why you're reading it, how far you've got" },
  club: { style: "discussion", purpose: "", ask: "What you're reading, how far you've got, what you like to talk about" },
};
const chosenKind = () => $('#subjectForm input[name="kind"]:checked').value;
const onlyABook = (name) => `Studying the book "${name}", chapter by chapter.`; // for one that they say nothing about

// With no subject yet the form is on the page itself; otherwise it is in its dialog.
function showWelcome(on) {
  const home = on ? $("#welcome") : $("#subjectDlg"), form = $("#subjectForm");
  $("#welcome").classList.toggle("hidden", !on);
  if (form.parentElement !== home) home.append(form);
}

function openNewSubject() {
  if (!state.subjects.length) { $("#newSubjectName").focus(); return; }
  openDialog($("#subjectDlg")); // (what was typed before it was last closed is still there)
}

function clearNewSubject() {
  $("#subjectForm").reset();
  fieldProblem($("#newSubjectName"), "");
  $("#importClash").classList.add("hidden");
  sayKind();
}

const sayKind = () => { $("#newSubjectDesc").placeholder = KINDS[chosenKind()].ask; };

// Says beside a field what is wrong with it, and puts the cursor there. "": nothing is. Returns whether something was.
function fieldProblem(input, problem) {
  document.getElementById(input.getAttribute("aria-describedby")).textContent = problem;
  input.setAttribute("aria-invalid", String(!!problem));
  if (problem) input.focus();
  return !!problem;
}

function nameTrouble(name, self = null) {
  if (!name) return "It needs a name.";
  const same = state.subjects.some((s) => s.id !== self && s.name.toLowerCase() === name.toLowerCase());
  return same ? `You already have a subject called ${name}. Choose another name.` : "";
}

async function createSubject() {
  const name = $("#newSubjectName").value.trim(), kind = chosenKind(), { style, purpose } = KINDS[kind];
  if (fieldProblem($("#newSubjectName"), nameTrouble(name))) return;
  const description = $("#newSubjectDesc").value.trim() || (kind === "book" ? onlyABook(name) : "");
  await act($("#createSubjectBtn"), async () => {
    showNewSubject(await api("/api/subjects", { method: "POST", json: { name, description, style, purpose } }));
  });
}

function showNewSubject(s) {
  clearNewSubject();
  $("#subjectDlg").close();
  putSubject(s);
  if (inSession()) { notify(`${s.name} is ready. Choose it once this session is over.`, { sticky: true }); return; }
  firstSteps = s.id;
  setSubject(s.id);
  showView("materials", { push: false });
  $("#firstStepsTitle").focus();
}

// A .zip made with "Download a copy". The server refuses one that is here already until it is told what to do with it.
async function importCopy(file, mode = "ask") {
  const button = $("#importBtn"), clash = $("#importClash"), form = new FormData();
  form.append("file", file);
  button.focus(); // (the buttons in there, one of which may have been pressed, go away)
  clash.classList.add("hidden");
  button.textContent = "Bringing it in…";
  await act(button, async () => {
    try {
      const { subject, kept_in } = await api(`/api/subjects/import?mode=${mode}`, { method: "POST", body: form });
      showNewSubject(subject);
      if (kept_in) {
        notify(`The copy has replaced ${subject.name}. What was here is in the folder ${kept_in}`, { sticky: true });
      }
    } catch (err) {
      if (err.status === 413) { // (Cloud Run's limit)
        throw new Error("That copy is too big for the hosted app, which takes at most 32 MB at a time. Make it again "
          + "without the original files.");
      }
      const here = err.detail?.exists;
      if (err.status !== 409 || !here) throw err;
      const used = here.last_used ? `, last used on ${fmtDate(here.last_used.slice(0, 10))}` : "";
      clash.replaceChildren(el("p", {}, `${here.name} is here already${used}. What should happen to the copy?`),
        el("div", { class: "row" },
          el("button", { type: "button", onclick: () => importCopy(file, "both") }, "Keep both"),
          el("button", { type: "button", onclick: () => importCopy(file, "replace") }, "Replace the one here")));
      clash.classList.remove("hidden");
      clash.querySelector("button").focus();
      clash.scrollIntoView({ block: "nearest" });
    }
  });
  button.textContent = "Bring in a copy";
}

// What to do with a subject that has just been made, above every tab but Session.
function showFirstSteps() {
  const s = currentSubject(), on = !!s && firstSteps === s.id && state.view !== "session";
  $("#firstSteps").classList.toggle("hidden", !on);
  if (!on) return;
  const club = isDiscussion(); // (where there is no exam, and no answer to be checked)
  $("#firstStepsTitle").textContent = `${s.name} is ready. What next?`;
  $("#stepTell span").textContent = club ? "Tell the tutor what you're reading, how far you've got, and what you like to talk about."
    : "Tell the tutor about the course or book, any exam date, and how you like to study.";
  $("#stepFiles span").textContent = club ? "The book, a chapter or an article. The tutor has it open while you talk."
    : "The textbook, slides or question sets. The tutor works from them, and checks answers against them.";
  $("#stepStart button").textContent = club ? "Start a conversation" : "Start a session";
  $("#stepStart span").textContent = club ? "You talk about it out loud, and your ideas for writing are kept."
    : "The tutor asks, you answer out loud.";
  $("#stepTell").classList.toggle("done", !!s.description && s.description !== onlyABook(s.name));
  $("#stepFiles").classList.toggle("done", !!state.detail?.materials.length);
}

// ---------------------------------------------------------------------------
// About a subject: its name, what the tutor is told, what it is for, its copies
// ---------------------------------------------------------------------------

// The subject that this dialog, or the one that asks about deleting, was opened for: what is typed or pressed there is done to
// that one, whatever has come on show behind it.
let about = null;

// What the dialog holds that isn't saved, part by part.
function aboutChanges() {
  const now = { name: $("#subjectName").value.trim(), description: $("#subjectDesc").value.trim(),
    purpose: $('#purposeBox input:checked')?.value || "" };
  return Object.fromEntries(Object.entries(now).filter(([part, value]) => value !== (about[part] || "")));
}

// It is kept in this browser as it is typed, for each subject, until it is saved or discarded.
function keepUnsaved(changes) {
  const all = kept("tutor.unsaved", {});
  if (Object.keys(changes).length) all[about.id] = changes; else delete all[about.id];
  keep("tutor.unsaved", all);
}

function fillAbout(s) {
  $("#subjectName").value = s.name;
  $("#subjectDesc").value = s.description || "";
  for (const box of document.querySelectorAll("#purposeBox input")) box.checked = box.value === s.purpose;
}

function openAbout({ rename = false, copies = false } = {}) {
  about = currentSubject();
  const unsaved = kept("tutor.unsaved", {})[about.id], p = state.plan;
  fillAbout({ ...about, ...unsaved });
  $("#aboutUnsaved").classList.toggle("hidden", !unsaved);
  $("#purposeBox").classList.toggle("hidden", isDiscussion());
  $("#descHint").textContent = `It reads this at the start of every session: ${isDiscussion()
    ? "what you're reading, how far you've got, what you like to talk about" : "the course or book, any exam date, how you like to study"}.`;
  const day = p?.exists && !p.book ? fmtDate(p.exam_date, { weekday: "long", month: "long", day: "numeric" }) : "";
  $("#purposeExam").textContent = day ? `Your plan runs up to ${day}. The Plan tab is where you change the date.`
    : "Write its date above, so the tutor knows how long you have.";
  fieldProblem($("#subjectName"), "");
  $("#aboutSaid").textContent = "";
  $("#copiesBox").open = false;
  $("#exportOriginals").checked = false;
  sayExport();
  openDialog($("#aboutDlg"));
  if (rename) $("#subjectName").select();
  if (copies) {
    $("#copiesBox").open = true;
    $("#copiesBox summary").focus();
  }
}

async function saveAbout() {
  const changes = aboutChanges(), id = about.id;
  if (fieldProblem($("#subjectName"), nameTrouble($("#subjectName").value.trim(), id))) return;
  if (Object.keys(changes).length) {
    const saved = await act($("#aboutSave"), async () => {
      about = await api(`/api/subjects/${id}`, { method: "PATCH", json: changes });
      fillAbout(about);
      keepUnsaved({});
      putSubject(about);
      showPlace();
    }, { say: (text) => { $("#aboutSaid").textContent = text; } });
    if (!saved) return;
  }
  $("#aboutDlg").close();
  if ("description" in changes || "purpose" in changes) notify("Saved. The tutor reads it at the start of the next session.");
  else if ("name" in changes) notify("Saved.");
}

const sayExport = () => {
  $("#exportLink").href = `/api/subjects/${about.id}/export${$("#exportOriginals").checked ? "?originals=1" : ""}`;
};

// The copies the app keeps of a subject's progress, plan, course map and ideas: each day's, as it began, and one from just
// before any of them was replaced, which has a time.
const PARTS = { progress: "progress", plan: "study plan", course: "course map", ideas: "notebook" };

async function showCopies() {
  const s = about, box = $("#copies"), few = 5, what = s.style === "discussion" ? "ideas" : "progress and plan";
  const part = s.id === state.subjectId && detailTrouble?.part; // it can't be read: that is what they are here to put right
  const say = (text, ...more) => box.replaceChildren(el("p", { class: "muted small" }, text), ...more);
  const button = (words, onclick, more = {}) => el("button", { type: "button", class: "small", onclick, ...more }, words);
  if (inSession()) { say("End the session first. Until then it writes to the same files."); return; }
  say("Looking for copies…");
  let copies;
  try {
    copies = await api(`/api/subjects/${s.id}/snapshots`);
  } catch (err) {
    if (s === about) say(`The copies couldn't be listed. ${plain(err)}`, button("Try again", showCopies));
    return;
  }
  if (s !== about) return;
  if (part) copies = copies.filter((c) => c.files.includes(part));
  if (!copies.length) {
    say(part ? `There is no copy of the ${PARTS[part]}.`
      : `There are none yet. For each day you study, the app keeps a copy of your ${what}.`);
    return;
  }
  const rows = copies.map((c) => el("li", {},
    el("div", {}, el("b", {}, copyFrom(c)), el("p", { class: "muted small" }, copyHolds(c))),
    button("Go back to this", (e) => act(e.currentTarget, () => goBackTo(s, c, part)),
      { "aria-label": `Go back to ${copyFrom(c)}` })));
  const list = el("ul", { class: "copies" }, ...rows.slice(0, few));
  say(part ? `Only the ${PARTS[part]}, which can't be read now, is put back. Everything else stays as it is.`
    : `Your ${what} as they were when each day began${copies.some((c) => c.time) ? ", or just before the time shown" : ""}. `
      + "Going back changes nothing else, and what you have now is kept as a copy too, so you can change your mind.", list);
  if (rows.length <= few) return;
  const older = button(`Show ${rows.length - few} older`, () => {
    list.append(...rows.slice(few));
    older.remove();
    rows[few].querySelector("button").focus();
  });
  box.append(older);
}

const copyFrom = (c) => fmtDate(c.date)
  + (c.time ? `, ${new Date(`${c.date}T${c.time}`).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}` : "");

const copyHolds = (c) => [c.topics ? `${c.demonstrated} of ${c.topics} topics demonstrated` : "",
  c.plan_done ? `${c.plan_done} plan item${c.plan_done === 1 ? "" : "s"} done` : "",
  c.ideas ? `${c.ideas} idea${c.ideas === 1 ? "" : "s"}` : ""].filter(Boolean).join(", ") || "Nothing done yet";

// part: only this one (then there is nothing to change one's mind about: what was there can't be read).
async function goBackTo(s, copy, part) {
  // (No files named: all of them. The answer says which copy is the one of what was here until now.)
  const restore = (id, files = []) => api(`/api/subjects/${s.id}/snapshots/restore`, { method: "POST", json: { date: id, files } });
  const show = () => { if (state.subjectId === s.id) loadSubject(); };
  const before = (await restore(copy.id, part ? [part] : copy.files)).kept;
  $("#aboutDlg").close();
  show();
  const how = `is back to how it was ${copy.time ? `on ${copyFrom(copy)}` : `when ${copyFrom(copy)} began`}.`;
  if (part) notify(`The ${PARTS[part]} of ${s.name} ${how} Nothing else was changed.`, { sticky: true });
  else notify(`${s.name} ${how}`, { undo: async () => { await restore(before); show(); } });
}

// ---------------------------------------------------------------------------
// Deleting a subject
// ---------------------------------------------------------------------------

// Not with a session open in it: that is ended first.
function askDelete(s = currentSubject()) {
  if (inSession()) { notify(`End the session first, then delete ${s.name}.`); return; }
  about = s;
  $("#deleteTitle").textContent = `Delete ${s.name}?`;
  $("#deleteSaid").textContent = "";
  openDialog($("#deleteDlg"));
}

async function deleteSubject() {
  const s = about;
  let r;
  const done = await act($("#deleteBtn"), async () => { r = await api(`/api/subjects/${s.id}`, { method: "DELETE" }); },
    { say: (text) => { $("#deleteSaid").textContent = text; } });
  if (!done) return;
  $("#deleteDlg").close();
  keepUnsaved({});
  forgetMap(s.id);
  state.subjects = state.subjects.filter((x) => x.id !== s.id);
  setSubject(state.subjects[0]?.id || null);
  notify(`${r.deleted} was deleted. To undo that, or to erase it for good, see the folder ${r.kept_in}`, { sticky: true });
}

function wireSubject() {
  $("#subjectSelect").addEventListener("change", (e) => setSubject(e.target.value));
  menuUnder($("#subjectMenuBtn"), $("#subjectMenu"),
    { add: openNewSubject, about: openAbout, rename: () => openAbout({ rename: true }), remove: askDelete });

  $("#subjectForm").addEventListener("submit", (e) => { e.preventDefault(); createSubject(); });
  $("#newSubjectCancel").addEventListener("click", () => { clearNewSubject(); $("#subjectDlg").close(); });
  $("#newSubjectName").addEventListener("input", () => fieldProblem($("#newSubjectName"), ""));
  for (const box of document.querySelectorAll('#subjectForm input[name="kind"]')) box.addEventListener("change", sayKind);
  sayKind();
  $("#importBtn").addEventListener("click", () => $("#importInput").click());
  $("#importInput").addEventListener("change", (e) => {
    const [file] = e.target.files;
    e.target.value = "";
    if (file) importCopy(file);
  });

  $("#firstStepsClose").addEventListener("click", () => {
    firstSteps = null;
    showPlace();
    $("#main").focus({ preventScroll: true });
  });
  $("#stepTell button").addEventListener("click", () => openAbout());
  $("#stepFiles button").addEventListener("click", () => {
    showView("materials");
    $('#view-materials input[type="file"]')?.click();
  });
  $("#stepStart button").addEventListener("click", () => startSession());

  $("#aboutForm").addEventListener("submit", (e) => { e.preventDefault(); saveAbout(); });
  $("#aboutClose").addEventListener("click", () => $("#aboutDlg").close());
  $("#aboutDlg").addEventListener("input", (e) => {
    if (e.target.matches("#subjectName, #subjectDesc, #purposeBox input")) keepUnsaved(aboutChanges());
    if (e.target.matches("#subjectName")) fieldProblem(e.target, "");
  });
  $("#aboutDlg").addEventListener("close", () => {
    if (!Object.keys(aboutChanges()).length) return;
    notify("That isn't saved yet. It is kept under About this subject until you save it.");
  });
  $("#aboutDiscard").addEventListener("click", () => {
    keepUnsaved({});
    fillAbout(about);
    $("#aboutUnsaved").classList.add("hidden");
    $("#subjectName").focus();
  });
  $("#copiesBox").addEventListener("toggle", async () => {
    if (!$("#copiesBox").open) return;
    await showCopies();
    $("#copiesBox").scrollIntoView({ block: "nearest" }); // (they open below the edge of the dialog)
  });
  $("#exportOriginals").addEventListener("change", sayExport);
  $("#deleteSubjectBtn").addEventListener("click", () => { $("#aboutDlg").close(); askDelete(about); });
  $("#deleteBtn").addEventListener("click", deleteSubject);
}
