"use strict";

const $ = (sel) => document.querySelector(sel);
const STATUSES = ["Not started", "In progress", "Practised with support", "Demonstrated", "Retention confirmed"];

// ---------------------------------------------------------------------------
// State and settings
// ---------------------------------------------------------------------------

// What this browser keeps from one visit to the next. Something that can't be read counts as nothing.
function kept(key, otherwise = null) {
  try { return JSON.parse(localStorage.getItem(key)) ?? otherwise; } catch { return otherwise; }
}
const keep = (key, value) => {
  if (value == null) localStorage.removeItem(key); else localStorage.setItem(key, JSON.stringify(value));
};

const state = {
  view: "",               // the tab on show: "plan", "calendar", "session", "progress" or "materials" (see showView)
  subjects: [],
  subjectId: localStorage.getItem("tutor.subject") || null,
  detail: null,           // what is known about the subject on show, once it is here (see refreshDetail)
  sessionId: null,        // the session on show: in progress, or ended, or an earlier one to look back at
  ended: false,
  moved: false,           // it is being carried on in another window or on another device
  openSession: null,      // one that is open in this subject, or else in another, for the start page to offer
  paused: false,          // the clock is stopped, the mic is closed, the tutor is quiet
  endShownAt: 0,          // when End took the place of a button they pressed: a tap just after that was meant for that one
  clock: { base: 0, at: 0 },  // the session clock: seconds on it when it was last set, and when that was
  micBeforePause: false,  // whether the mic was on when Pause was pressed, to put it back on Resume
  unheard: false,         // Pause cut the tutor's reply short (or came before it): it is said again on Resume
  turn: null,             // the turn being answered, or last answered (see runTurn in turns.js)
  busy: false,            // it is being answered
  waiting: null,          // what they said meanwhile: { text, files, via, learner, overlapped }, see deliver
  listening: 0,           // how many messages running the tutor has only listened to: they are thinking aloud
  interruptedAfter: "",   // the sentence the tutor was saying when cut off
  wrapped: null,          // the session has been summed up and saved, and can be ended
  unsent: null,           // what they said here after the session had moved elsewhere
  boards: [],             // [{ id, title, parts }], see board.js
  boardIdx: -1,
  lastReply: "",
  usage: null,            // what this session has used so far, as the server counts it (see showUsage)
  plan: null,
  planAll: null,
  cal: { data: null, month: null, day: null },  // the Calendar tab: the plan's days, the month shown ("2026-12"), the day picked
  course: null,   // the subject's course map as saved, with what the planner makes of it
  openScore: null,        // the form that is open under an item of the plan: {task, kind, part, why, typed}
};
const sessionOpen = () => !!state.sessionId && !state.ended;

// What each tab does with the rest of its own address: "#materials/<id>/p18" calls opens.materials("<id>/p18"), and
// "#materials" calls it with "". (A tab that has no use for one sets nothing here. See showView and setAddress.)
const opens = {};

// cloudSpeech: whether the browser may send your voice to its online speech service (Google's in Chrome,
// Microsoft's in Edge, Apple's in Safari) when it can't recognise speech on this device. Off: the mic stays off.
// reading: how big the text you read at length is. mKey: whether the M key switches the mic. click: a sound when words are sent.
const DEFAULTS = { voice: "", rate: 1.0, mode: "handsfree", silenceMs: 1800, thinkMs: 3000, bargeIn: false, lang: "en-US",
  terms: false, cloudSpeech: false, voiceTimings: false, reading: "normal", mKey: true, click: false, ahead: false, version: 2 };
const settings = { ...DEFAULTS, ...kept("tutor.settings", {}) };
for (const gone of ["engine", "elevenVoice", "voiceURI"]) delete settings[gone]; // voice engines the app no longer has
// key: the one setting that was changed. (Another window may have changed others since this one was opened.)
const saveSettings = (key) => keep("tutor.settings",
  key ? { ...settings, ...kept("tutor.settings", {}), [key]: settings[key] } : settings);
// 6 seconds was the pause for thinking aloud while that was the only thing that made it longer (see sendPauseMs in pauses.js). A
// browser that has it from then, and not by choice as far as can be told, gets the new one.
if (kept("tutor.settings") && !kept("tutor.settings").version) {
  if (settings.thinkMs === 6000) settings.thinkMs = DEFAULTS.thinkMs;
  settings.version = DEFAULTS.version;
  saveSettings();
}

// The size of the conversation, the whiteboard and a page of a file: base.css has the three sizes.
const showReadingSize = () => { document.documentElement.dataset.reading = settings.reading; };
showReadingSize();

// ---------------------------------------------------------------------------
// Hosted behind Google's Identity-Aware Proxy (IAP), the sign-in expires now and then. IAP then answers
// background requests with 401 (it recognises them by X-Requested-With), and a small window renews it.
// Run locally, the app never answers 401, so none of this kicks in.
// ---------------------------------------------------------------------------

const nativeFetch = window.fetch.bind(window);
const IAP_REFRESH_URL = "/?gcp-iap-mode=DO_SESSION_REFRESH";
let signInRenewal = null, askToSignIn = null;

function renewSignIn() {
  if (signInRenewal) { askToSignIn(); return signInRenewal; }
  signInRenewal = new Promise((resolve) => {
    const openWindow = () => window.open(IAP_REFRESH_URL, "iap-refresh", "width=520,height=640");
    let win = openWindow();
    // A popup that is blocked (it didn't come from a click), or was closed again: ask for the click. And ask each time that
    // something needs it: until then nothing works.
    askToSignIn = () => {
      if (!win || win.closed) banner("Your sign-in needs renewing.", "info", ["Renew sign-in", () => { win = openWindow(); }]);
    };
    askToSignIn();
    const timer = setInterval(async () => {
      try {
        const r = await nativeFetch("/api/voice/status", { headers: { "X-Requested-With": "XMLHttpRequest" } });
        if (r.status === 401) return;
      } catch { return; }
      clearInterval(timer);
      if (win && !win.closed) win.close();
      banner("");
      resolve();
    }, 1500);
  }).finally(() => { signInRenewal = null; });
  return signInRenewal;
}

window.fetch = async (input, init = {}) => {
  const headers = new Headers(init.headers || {});
  headers.set("X-Requested-With", "XMLHttpRequest");
  const send = () => nativeFetch(input, { ...init, headers });
  const res = await send();
  if (res.status !== 401) return res;
  await renewSignIn();
  return send(); // IAP stopped the request before it reached the app, so sending it again is safe
};

// ---------------------------------------------------------------------------
// Asking the server, and saying what went wrong
// ---------------------------------------------------------------------------

// A refused request as an error: the server's explanation in words, the status, and `detail` as the server sent it (some
// refusals carry more than a sentence). For a request the server couldn't read at all, the explanation is a list of
// problems, each with the field it is about.
async function refusal(res) {
  let detail, text;
  try { detail = (await res.json()).detail; } catch { /* not JSON */ }
  if (Array.isArray(detail)) {
    text = detail.map((d) => {
      const field = String(d?.loc?.at(-1) ?? "").replace(/_/g, " "), msg = d?.msg || JSON.stringify(d);
      return field ? `${field[0].toUpperCase()}${field.slice(1)}: ${msg[0].toLowerCase()}${msg.slice(1)}` : msg;
    }).join("; ");
  } else text = typeof detail === "string" ? detail : detail?.message;
  // Refused before it reached the app, by Cloud Run's limit on one request (the local server has none).
  if (res.status === 413) text ||= "That's too big to send in one go: the hosted app takes at most 32 MB at a time.";
  text ||= res.status >= 500 ? `Something went wrong in the app (error ${res.status}). Try again in a moment.`
    : `The app couldn't do that (error ${res.status}).`;
  return Object.assign(new Error(text), { status: res.status, detail });
}

async function api(path, opts = {}) {
  // An id in a subject that was brought in can be anything. With one like "../../another-subject" the browser would go there.
  if (new URL(path, location.href).pathname !== path.split("?")[0]) {
    throw new Error("That can't be done with this one: its id isn't one that this app gives.");
  }
  const init = { ...opts };
  if (opts.json !== undefined) {
    init.body = JSON.stringify(opts.json);
    init.headers = { "Content-Type": "application/json" };
  }
  let res;
  try {
    res = await fetch(path, init);
  } catch (err) {
    err.unreached = true;
    throw err;
  }
  if (!res.ok) throw await refusal(res);
  return res.json();
}

const onThisComputer = ["localhost", "127.0.0.1", "[::1]"].includes(location.hostname);
// A request that never got to the server (told by the words Chrome, Firefox and Safari have for it, when it wasn't api's)...
const unreached = (err) => !!err?.unreached
  || (err instanceof TypeError && /failed to fetch|networkerror|load failed/i.test(err.message));
// ...and a mistake in the page itself.
const pageMistake = (err) => !unreached(err) && [TypeError, ReferenceError, RangeError].some((kind) => err instanceof kind);

// What went wrong, for the learner: the server's own explanation, or, when the request never got there, that.
function plain(err) {
  if (err?.name === "AbortError") return "Stopped.";
  if (unreached(err)) {
    return !navigator.onLine && !onThisComputer ? "Can't reach the app: you're offline. Try again once you're back online."
      : `Can't reach the app. ${onThisComputer ? "Check that it's still running" : "Check your connection"}, then try again.`;
  }
  if (pageMistake(err)) return "Something went wrong on this page. Reload it, then try again.";
  return err?.message || "Something went wrong. Try again.";
}

// The session in progress is remembered, so a reloaded page (or a phone that dropped it) can pick it back up.
const newId = () => Math.random().toString(36).slice(2, 12);
const PAGE = newId(); // this page, among the windows and devices the session may be open in
const rememberSession = () => keep("tutor.session", { id: state.sessionId, page: PAGE });
const forgetSession = () => keep("tutor.session", null);

// ---------------------------------------------------------------------------
// Building the page
// ---------------------------------------------------------------------------

// An attribute that is null or false is left out, so `disabled: !ready` does what it says. (aria-pressed: false is said.)
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (v != null && (v !== false || k.startsWith("aria-"))) node.setAttribute(k, v);
  }
  for (const c of children) if (c != null) node.append(c);
  return node;
}

const statusClass = (s) => "st-" + s.replace(/\s+/g, "-");

// An amount of money as the page says it.
function inDollars(d) {
  return d >= 0.01 ? `$${d.toFixed(2)}` : d > 0 ? "under 1 cent" : "$0";
}

// ---------------------------------------------------------------------------
// Saying what happened
// ---------------------------------------------------------------------------

// For when the app can't work at all: what is wrong, across the top, until it is put right. (For anything else: notify.)
// action: [what a button says, what it does].
function banner(msg, kind = "error", action = null) {
  const b = $("#banner");
  b.className = `banner ${kind === "info" ? "info" : ""} ${msg ? "" : "hidden"}`;
  b.replaceChildren();
  if (!msg) return;
  b.append(el("span", { class: "say" }, msg));
  if (action) b.append(el("button", { class: "small", onclick: action[1] }, action[0]));
  b.append(closeButton(() => banner("")));
}

function closeButton(onclick) {
  const button = el("button", { class: "ghost small icon", "aria-label": "Close this message", onclick });
  button.innerHTML = '<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><path fill="none" '
    + 'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" d="m3.5 3.5 9 9m0-9-9 9"/></svg>';
  return button;
}

// A short message at the foot of the page (under the header on a phone). It goes by itself after a few seconds, unless it is
// being pointed at or read with the keyboard. undo: what an Undo button does; again: what a Try again button does. sticky:
// it stays until it is closed. kind: "error" for a failure. Returns what takes it away.
const NOTICE_MS = 6000;
function notify(text, { undo = null, again = null, sticky = false, kind = "" } = {}) {
  const box = $("#notices"), dialog = [...document.querySelectorAll("dialog[open]")].at(-1);
  // A dialog covers the page and takes every press: a message that comes while one is open goes inside it.
  if (dialog && !dialog.contains(box)) dialog.append(box);
  box.style.zIndex = ""; // over what is open under a button, too: what came last is on top (see popup)
  const node = el("div", { class: `notice ${kind} ${sticky ? "sticky" : ""}` }, el("span", { class: "say" }, text));
  let timer = null, here = false, from = null; // here: the keyboard is in it, and from: where it came from
  const close = () => {
    const back = here; // (asked first: taking it away is a focusout too)
    clearTimeout(timer);
    node.remove();
    if (!back || ![null, document.body].includes(document.activeElement)) return;
    (from?.isConnected ? from : $("#main")).focus({ preventScroll: true });
  };
  const stay = () => clearTimeout(timer);
  const wait = () => { stay(); if (!sticky) timer = setTimeout(() => (document.hidden ? wait() : close()), NOTICE_MS); };
  const press = (word, work) => el("button", { class: "small",
    onclick: (e) => act(e.currentTarget, async () => { await work(); close(); }) }, word);
  if (undo) node.append(press("Undo", undo));
  if (again) node.append(press("Try again", again));
  node.append(closeButton(close));
  node.addEventListener("pointerenter", stay);
  node.addEventListener("pointerleave", () => { if (!here) wait(); });
  node.addEventListener("focusin", (e) => { if (!here) from = e.relatedTarget; here = true; stay(); });
  node.addEventListener("focusout", (e) => { if (!node.contains(e.relatedTarget)) { here = false; wait(); } });
  node.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } });
  for (const same of [...box.children].filter((n) => n.firstChild.textContent === text)) same.remove();
  box.append(node);
  // Two at most: the oldest goes, one that was meant to stay last.
  while (box.children.length > 2) {
    (box.querySelector(".notice:not(.sticky):not(:last-child)") || box.firstElementChild).remove();
  }
  wait();
  return close;
}
// Opens a dialog at its top, however far down it was when it was last closed.
function openDialog(dialog) {
  dialog.showModal();
  for (const part of dialog.querySelectorAll(".dlg, .dlg-body")) part.scrollTop = 0;
}
// The dialog that a message was in has closed: the message goes back to the page.
document.addEventListener("close", (e) => { if (e.target.contains($("#notices"))) $("#banner").after($("#notices")); }, true);

// Does a button's work: the button can't be pressed again until it is done, and what goes wrong is said, in words.
// Returns whether it worked. say: where to say it, when that isn't a notice (a line beside the button, say).
async function act(button, work, { say = null } = {}) {
  if (button.getAttribute("aria-busy") === "true") return false;
  const was = button.disabled, focused = document.activeElement === button;
  button.setAttribute("aria-busy", "true");
  button.disabled = true;
  if (say) say("");
  try {
    await work();
    return true;
  } catch (err) {
    if (pageMistake(err)) reportError(err);
    if (say) say(plain(err)); else notify(plain(err), { kind: "error" });
    return false;
  } finally {
    button.removeAttribute("aria-busy");
    button.disabled = was;
    // A button that is switched off loses the keyboard's place on the page: give it back, or move on where it has gone.
    if (focused && document.activeElement === document.body) {
      (button.getClientRects().length ? button : $("#main")).focus({ preventScroll: true });
    }
  }
}

// The safety net: a failure that nobody dealt with is said too, rather than nothing seeming to happen.
window.addEventListener("unhandledrejection", (e) => {
  if (e.reason?.name !== "AbortError") notify(plain(e.reason), { kind: "error" });
});
window.addEventListener("error", (e) => { if (pageMistake(e.error)) notify(plain(e.error), { kind: "error" }); });

// ---------------------------------------------------------------------------
// The keyboard, and what opens under a button
// ---------------------------------------------------------------------------

// Whether the control in focus was reached with the keyboard. A click leaves the focus on a button too, and Space should then
// still talk to the tutor, not press the button again. (Asked as the focus arrives: after any key press the browser counts
// every control as reached with the keyboard.)
let focusByKeys = false;
document.addEventListener("focusin", (e) => { focusByKeys = e.target.matches(":focus-visible"); });
const focusedByKeyboard = () => focusByKeys && document.activeElement !== document.body;

// A small panel that opens under a button, or above it where there is more room. It goes when Escape is pressed or something
// else on the page is, and when the keyboard moves on. opened: called each time it opens. Returns { open, close, shown };
// close(true) puts the focus back on the button.
const popups = new Set(); // what leaves each of those that are open now: (event) => {}
for (const type of ["pointerdown", "scroll"]) document.addEventListener(type, (e) => popups.forEach((leave) => leave(e)), true);
window.addEventListener("resize", () => popups.forEach((leave) => leave()));

function popup(button, box, opened = () => {}) {
  const shown = () => !box.classList.contains("hidden");
  const leave = (e) => {
    // A scroll puts it away if it takes the button along: the conversation scrolls by itself all the time.
    const stays = e?.type === "scroll" ? !e.target.contains(button) : e && (box.contains(e.target) || button.contains(e.target));
    if (!stays) close();
  };
  const close = (back = false) => {
    if (!shown()) return;
    popups.delete(leave);
    box.classList.add("hidden");
    button.setAttribute("aria-expanded", "false");
    if (back) button.focus();
  };
  const open = () => {
    popups.add(leave);
    $("#notices").style.zIndex = 30; // (on a phone they are where the header's menu opens)
    box.classList.remove("hidden");
    button.setAttribute("aria-expanded", "true");
    // Lined up with the button's left edge, or with its right one where there is no room for that.
    const at = button.getBoundingClientRect(), fits = at.left + box.offsetWidth <= innerWidth - 8;
    const below = innerHeight - at.bottom - 14, above = at.top - 14, tall = box.scrollHeight + 2;
    const up = tall > below && above > below;
    box.style.maxHeight = `${Math.max(120, up ? above : below)}px`;
    box.style.top = `${up ? at.top - 6 - Math.min(tall, above) : at.bottom + 6}px`;
    box.style.left = `${Math.max(8, fits ? at.left : at.right - box.offsetWidth)}px`;
    opened();
  };
  button.addEventListener("click", () => (shown() ? close() : open()));
  for (const node of [button, box]) {
    node.addEventListener("focusout", ({ relatedTarget: to }) => { if (to && !box.contains(to) && to !== button) close(); });
    node.addEventListener("keydown", (e) => {
      if (e.key !== "Escape" || !shown()) return;
      e.preventDefault();
      e.stopPropagation();
      close(true);
    });
  }
  return { open, close, shown };
}

// A menu under a button, worked as menus are: arrows, Home and End move in it, a letter goes to the next choice that starts
// with it, Tab leaves it. work: what each choice does, by its data-do.
function menuUnder(button, box, work) {
  const items = () => [...box.querySelectorAll('[role="menuitem"]:not(:disabled)')];
  const menu = popup(button, box, () => items()[0]?.focus());
  button.addEventListener("keydown", (e) => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    menu.open();
    if (e.key === "ArrowUp") items().at(-1)?.focus();
  });
  box.addEventListener("keydown", (e) => {
    const all = items(), at = all.indexOf(document.activeElement);
    let to = { ArrowDown: at + 1, ArrowUp: at - 1 + all.length, Home: 0, End: all.length - 1 }[e.key];
    if (to === undefined && /^\S$/.test(e.key)) {
      const starts = (i) => all[i % all.length].textContent.trim().toLowerCase().startsWith(e.key.toLowerCase());
      for (let i = at + 1; to === undefined && i <= at + all.length; i++) if (starts(i)) to = i;
    }
    if (to !== undefined) { e.preventDefault(); all[to % all.length].focus(); }
    if (e.key === "Tab") menu.close();
    e.stopPropagation(); // Space and the letters are the menu's here, not the microphone's (listening.js)
  });
  box.addEventListener("keyup", (e) => e.stopPropagation());
  box.addEventListener("click", (e) => {
    const item = e.target.closest('[role="menuitem"]');
    if (!item) return;
    menu.close(true); // first: a dialog gives the focus back to whatever had it when it opened
    work[item.dataset.do]();
  });
  return menu;
}
