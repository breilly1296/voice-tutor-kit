"use strict";

// ---------------------------------------------------------------------------
// The tabs. Each has an address, so Back, Forward and a reload work: #plan, #session, #materials/<id>/p18. What follows the
// tab's name is the tab's own affair: it sets it with setAddress, and is handed it back through `opens` (base.js).
// ---------------------------------------------------------------------------

const VIEWS = ["plan", "calendar", "session", "progress", "materials"];
const rests = {};      // the rest of each tab's address, as the tab was last left
const scrolls = {};    // and how far down it was
let resuming = false;  // a session left open is being picked back up (see openPage)

const tabOf = (view) => $(`.tab[data-view="${view}"]`);
// What scrolls: the part under the header, or in a window too short for that the whole page (see base.css).
const scroller = () => (getComputedStyle($("#main")).overflowY === "visible" ? document.body : $("#main"));

function addressed() {
  const [view, ...rest] = location.hash.slice(1).split("/");
  return VIEWS.includes(view) ? { view, rest: rest.join("/") } : null;
}

// push: a step that Back undoes. Without it the address changes in place.
function setAddress(view, rest = "", { push = false } = {}) {
  rests[view] = rest;
  if (view !== state.view) return; // a tab that is no longer on show: this is where it will be when they come back
  const to = `#${view}${rest ? `/${rest}` : ""}`;
  if (to !== location.hash) history[push ? "pushState" : "replaceState"](null, "", to);
}

// Show a tab, as it was left unless `rest` says otherwise. push: false when the page itself moves the learner, or Back would
// only bring them here again.
function showView(view, { push = true, rest = rests[view] || "" } = {}) {
  const from = state.view;
  // A page that was only reloaded stays where it was: the header leads to the session it has picked back up.
  if (resuming && from && view === "session" && sessionOpen()) return;
  if (tabOf(view).classList.contains("hidden")) { view = "session"; rest = ""; push = false; } // this subject has no such tab
  if (!from || tabOf(from).classList.contains("hidden")) push = false; // nowhere to go back to
  const moved = view !== from, changed = rest !== (rests[view] || "");
  if (moved && from) scrolls[from] = scroller().scrollTop;
  const left = document.activeElement?.closest?.(".view"); // the keyboard was in what now goes away
  state.view = view;
  setAddress(view, rest, { push });
  showPlace();
  if (moved) scroller().scrollTop = scrolls[view] || 0;
  if (left && left.id !== `view-${view}`) $("#main").focus({ preventScroll: true });
  if (!state.subjects.length) return; // the rest waits for a subject
  if (changed) opens[view]?.(rest);
  if (moved) refreshView();
}

// Ask again for what the tab on show shows: the tutor, another device or another tab may have moved it on.
function refreshView() {
  if (!state.subjectId) return;
  if (state.view === "plan") { loadPlan(); loadCourse(); }
  if (state.view === "calendar") loadCalendar();
  if (state.view === "progress" || state.view === "materials") refreshDetail();
}

// ---------------------------------------------------------------------------
// What is on show: the tab, or in its place what the page is waiting for, or what went wrong and a way to try again
// ---------------------------------------------------------------------------

// { say, again, copies } to stand in for the tab, or null when it has what it needs. (The Plan and Calendar tabs say
// themselves whether the plan came.)
function standIn() {
  if (subjectList.trouble) return { say: `Your subjects couldn't be loaded. ${subjectList.trouble}`, again: openPage };
  if (!subjectList.loaded) return { say: "Getting your subjects…" };
  const s = currentSubject(), opening = { say: `Opening ${s.name}…` };
  if (!state.view || (resuming && state.view === "session")) {
    return resuming && kept("tutor.session") ? { say: "Picking up your session…" } : opening;
  }
  if (state.view === "plan" || state.view === "calendar") return planAsked ? null : opening;
  if (state.view === "session" || state.detail) return null;
  if (!detailTrouble) return opening;
  return { say: `${s.name} couldn't be opened. ${detailTrouble.why}`, again: loadSubject, copies: detailTrouble.part };
}

function showPlace() {
  const none = subjectList.loaded && !state.subjects.length, instead = none ? null : standIn();
  for (const v of document.querySelectorAll(".view")) {
    v.classList.toggle("hidden", none || !!instead || v.id !== `view-${state.view}`);
  }
  for (const t of document.querySelectorAll(".tab")) {
    const on = !none && t.dataset.view === state.view;
    t.classList.toggle("active", on);
    if (on) t.setAttribute("aria-current", "page"); else t.removeAttribute("aria-current");
  }
  $(".tabs").classList.toggle("hidden", none);
  showWelcome(none);
  showFirstSteps();
  const box = $("#standIn"), said = instead?.say || "";
  box.classList.toggle("hidden", !instead);
  box.classList.toggle("trouble", !!instead?.again);
  if (box.dataset.say !== said) {
    const here = box.contains(document.activeElement);
    box.dataset.say = said;
    box.replaceChildren(...(said ? [el("p", {}, said)] : []),
      ...(instead?.again ? [el("button", { onclick: (e) => act(e.currentTarget, instead.again) }, "Try again")] : []),
      ...(instead?.copies
        ? [el("button", { onclick: () => openAbout({ copies: true }) }, "Go back to an earlier copy")] : []));
    if (here) (box.querySelector("button") || $("#main")).focus({ preventScroll: true });
  }
  renderStart();
  showChip();
}

// ---------------------------------------------------------------------------
// The session in progress, shown in the header on every tab but its own, and in the window's title
// ---------------------------------------------------------------------------

const chip = { label: "", time: "", kind: "" };

// label: the session's state in a word or two ("Listening", "Paused"), or "" when there is no session. seconds: the time on
// its clock. kind: which dot it gets: starting, listening, hearing, thinking, speaking, muted or paused (see base.css).
function renderSessionChip(label, seconds = 0, kind = "") {
  const time = label ? fmtClock(seconds) : "";
  if (chip.label === label && chip.time === time && chip.kind === kind) return;
  Object.assign(chip, { label, time, kind });
  showChip();
}

function showChip() {
  const box = $("#sessionChip");
  box.classList.toggle("hidden", !chip.label || state.view === "session");
  box.dataset.kind = chip.kind;
  $("#chipLabel").textContent = chip.label;
  $("#chipTime").textContent = chip.time;
  box.setAttribute("aria-label", `${chip.label} ${chip.time}, back to the session`);
  const tab = state.view && state.subjects.length ? tabOf(state.view).textContent : "";
  document.title = [chip.label ? `${chip.time} ${chip.label}` : tab, "Voice Tutor"].filter(Boolean).join(" · ");
}

// ---------------------------------------------------------------------------
// Offline, back again, and back after a while
// ---------------------------------------------------------------------------

let closeOffline = null; // takes the notice about being offline away
let loadedAt = 0;        // when all that is known about the subject on show was last asked for (see loadSubject)

function wentOffline() {
  closeOffline?.();
  const works = onThisComputer ? "The tutor can't answer until you're back online. Everything else still works."
    : "Nothing can be loaded or saved until you're back online.";
  closeOffline = notify(`You're offline. ${works}`, { sticky: true });
}

function backOnline() {
  if (!closeOffline) return;
  closeOffline();
  closeOffline = null;
  notify("Back online.");
  if (subjectList.trouble) openPage(); else loadSubject();
}

// A page left open goes out of date: the plan moves on overnight, and another device may have changed it since, or made
// another subject. (If the one on show has gone, loadSubject finds that out, and says so.)
async function backAgain() {
  if (document.hidden || !loadedAt || Date.now() - loadedAt < 3600000) return;
  loadSubject();
  if (inSession()) lookIfOver();
  const all = await api("/api/subjects").catch(() => []);
  if (!all.some((s) => s.id === state.subjectId)) return;
  state.subjects = all;
  fillPicker();
}

function wirePage() {
  history.scrollRestoration = "manual"; // each tab keeps its own place (see scrolls)
  window.addEventListener("popstate", () => {
    const to = addressed() || { view: "session", rest: "" };
    showView(to.view, { push: false, rest: to.rest });
  });
  // The tabs and the chip are links: a click with Ctrl, or the middle button, opens another window as usual.
  $(".topbar").addEventListener("click", (e) => {
    const link = e.target.closest("a[data-view]");
    if (!link || e.ctrlKey || e.metaKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    const again = link.dataset.view === state.view; // the tab on show, pressed again: back to its top
    showView(link.dataset.view, again ? { rest: "" } : {});
    if (again) scroller().scrollTop = 0;
  });
  // Space is for talking, and Enter sends what has been heard (listening.js). In the page's own parts they press the button
  // that the keyboard has reached.
  for (const part of document.querySelectorAll("#skipLink, .topbar, #banner, #notices, #welcome, #firstSteps")) {
    for (const type of ["keydown", "keyup"]) {
      part.addEventListener(type, (e) => {
        if (focusedByKeyboard() && (e.key === "Enter" || (e.key === " " && !e.target.closest("a")))) e.stopPropagation();
      });
    }
  }
  // In a dialog too, where only letting go of Space counts. (Unless it was held down to talk when the dialog opened.)
  for (const dialog of document.querySelectorAll("dialog")) {
    dialog.addEventListener("keyup", (e) => { if (!listen.pttHeld) e.stopPropagation(); });
  }
  $("#skipLink").addEventListener("click", (e) => { e.preventDefault(); $("#main").focus(); }); // (not a step in the history)
  window.addEventListener("offline", wentOffline);
  window.addEventListener("online", backOnline);
  document.addEventListener("visibilitychange", backAgain);
  window.addEventListener("focus", backAgain); // (a computer that wakes up doesn't say that the page is in view again)
}

// ---------------------------------------------------------------------------
// Starting the page
// ---------------------------------------------------------------------------

// Opens on the tab in the address. Without one: on the session left open, or else on the plan, if there is one. A tab picked
// while the page is still finding out is where it stays.
async function openPage() {
  if (!await loadSubjects()) return;
  sayDamaged();
  if (!state.subjects.length) return;
  if (rests[state.view]) opens[state.view]?.(rests[state.view]);
  const subject = state.subjectId, loaded = loadSubject();
  resuming = true;
  showPlace();
  const resumed = await resumeSession().catch((err) => { notify(plain(err), { kind: "error" }); });
  resuming = false;
  if (state.subjectId !== subject) setSubject(state.subjectId); // the session was in another one
  if (!state.view && !resumed) await loaded;
  if (!state.view) showView(!resumed && state.plan?.exists ? "plan" : "session", { push: false });
  showPlace();
}

async function checkClaude(again = false) {
  const check = await api("/api/check").catch(() => null); // the app itself can't be reached: that is said elsewhere
  if (check && !check.ok) {
    banner(`The tutor can't answer yet. ${check.error}`, "error",
      ["Check again", (e) => act(e.currentTarget, () => checkClaude(true))]);
  } else if (again) banner("");
}

function init() {
  for (const wire of [wirePage, wireSession, wireMic, wireBoard, wireSubject, wireProgress, wireMaterials, wireCourse,
    wirePlan, wireCalendar, wireSettings]) wire();
  const to = addressed();
  if (to) showView(to.view, { push: false, rest: to.rest }); else showPlace();
  if (!navigator.onLine) wentOffline();
  if (!SR && !kept("tutor.told.typing")) {
    keep("tutor.told.typing", true); // once is enough: Settings says it too
    const how = onIOS ? "On an iPhone or iPad, open the app in Safari to talk." : "Open the app in Chrome to talk.";
    notify(`This browser can't hear you. ${how} Until then you can type to the tutor.`, { sticky: true });
  }
  loadVoices();
  updateVoiceUI();
  syncVoiceTimings();
  openPage();
  checkClaude();
}

init();
