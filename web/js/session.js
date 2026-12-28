"use strict";

// ---------------------------------------------------------------------------
// The Session tab. What it shows goes by its stage (session.css): "before", the start page; "during"; "after", with what came
// of it; "moved", when the session is being carried on elsewhere; "back", an earlier session to read.
// ---------------------------------------------------------------------------

const showStage = (stage) => { $("#view-session").dataset.stage = stage; };

// ---------------------------------------------------------------------------
// The start page: one button that is always right, what comes next, and a few things to start with instead
// ---------------------------------------------------------------------------

const MOST_CHOICES = 6;
// looked: the subject whose open session was asked for. answered: the question about its words, just now (answerTerms).
const startPage = { looked: "", drawn: "", wanted: null, starting: false, answered: false };
const SLOW_START_MS = 3000; // a start that takes longer says why, if it is the notes of a session that was left open

function renderStart() {
  const s = currentSubject(), d = state.detail;
  if (!s || state.sessionId) return;
  if (!resuming && startPage.looked !== s.id) lookForOpen(s.id);
  const open = state.openSession?.subject_id === s.id ? state.openSession : null;
  const elsewhere = !open && state.openSession;
  const todo = (state.plan?.today?.entries || []).filter((e) => !e.done), today = todo.filter((e) => e.where === "tutor");
  const firstTime = !kept("tutor.told.how") && !d?.progress.log.length;
  const asks = startPage.answered || (!firstTime && asksAboutTerms(d)); // (on the first visit there is enough to take in)
  const drawn = JSON.stringify([s, state.openSession, todo, d?.progress.left_off, d?.progress.log.length, d?.memory,
                                d?.progress.topics.length, asks]);
  if (startPage.drawn === drawn) return; // (this is asked for often: see showPlace)
  startPage.drawn = drawn;

  $("#openCard").classList.toggle("hidden", !open);
  $("#startNow").classList.toggle("hidden", !!open);
  if (open) {
    const minutes = Math.round(open.clock.elapsed_s / 60);
    const how = `${minutes ? `, ${fmtMin(minutes)} so far` : ""}${open.clock.paused ? ", paused" : ""}`;
    $("#openWhen").textContent = `Started ${whenStarted(open.started)}${how}${open.about ? `: ${open.about}` : "."}`;
    $("#openLast").textContent = open.last_line;
    $("#openLast").classList.toggle("hidden", !open.last_line);
  }

  const club = isDiscussion(), left = d?.progress.left_off || {}, lines = [];
  const due = d?.memory ? Math.min(d.memory.due.length, d.memory.each_time) : 0; // (a session brings back so many, and no more)
  if (elsewhere) {
    const go = async () => { if (await carryOn(elsewhere.session_id)) setSubject(state.subjectId); };
    lines.push(el("p", {}, `A session is open in ${elsewhere.subject}. `,
      el("button", { type: "button", class: "link", onclick: (e) => act(e.currentTarget, go) }, "Carry on there")));
  }
  if (today.length) {
    lines.push(el("p", {}, "On today's plan: ", el("b", {}, today[0].title), ` (${fmtMin(today[0].minutes)})`,
      today.length > 1 ? ` and ${today.length - 1} more with the tutor.` : "."));
  } else if (todo.length) {
    lines.push(el("p", {}, "On today's plan: ", el("b", {}, todo[0].title), ` (${fmtMin(todo[0].minutes)}).`));
  }
  if (left.next_start) lines.push(el("p", {}, el("span", { class: "muted" }, "Where you left off: "), left.next_start));
  if (left.takeaway) lines.push(el("p", {}, el("span", { class: "muted" }, "You said you would keep: "), `“${left.takeaway}”`));
  if (due && !club) lines.push(el("p", { class: "muted small" }, `The tutor will also check ${due === 1 ? "one thing" : `${due} things`} from earlier sessions.`));
  if (d && !lines.length) {
    lines.push(el("p", {}, club ? "Talk about what you're reading: what struck you, what puzzled you. The tutor takes it from there."
      : "The tutor asks and you answer out loud. It begins by finding out what you know already."));
  }
  $("#startNext").replaceChildren(...lines);
  $("#startChips").replaceChildren(...startChoices(d, today, club).map(([kind, text, go]) =>
    el("button", { type: "button", class: "start-chip", title: text, onclick: go }, el("span", { class: "muted small" }, kind), el("span", { class: "what" }, text))));
  const topics = d?.progress.topics || [], own = (topics.find((t) => t.status !== "Not started") || topics[0])?.topic;
  $("#focusInput").placeholder = club ? "A scene, a line, something that puzzled you" : `Quiz me on ${own || "a topic, or explain one to me"}`;
  $("#howItWorks").classList.toggle("club", club);
  $("#askTerms").classList.toggle("hidden", !asks);
  $("#howItWorks").open = firstTime;
}

// Whether the mic should expect the subject's words is asked once in a browser that can do it, unless they have used the switch
// for it in Settings (see setTerms in listening.js).
const asksAboutTerms = (d) => termsSupported() && !settings.terms && !kept("tutor.told.terms")
  && !!d && d.progress.topics.length + d.materials.length > 0;

// What comes of the answer takes the question's place, until they leave the start page.
async function answerTerms(yes) {
  const said = $("#askTermsText");
  startPage.answered = true;
  said.focus({ preventScroll: true });
  for (const b of document.querySelectorAll("#askTerms button")) b.remove();
  await setTerms(yes, (text) => { said.textContent = text || (yes ? "Turning it on…" : "It stays off."); });
  said.append(` It's in Settings, as "Expect this subject's words".`);
}

// [what kind of thing it is, what it is, what starts it]
function startChoices(d, today, club) {
  const all = today.map((e) => ["Plan", e.title, () => startSession(e.task)]);
  const about = (kind, text, ask) => all.push([kind, text, () => startSession(null, ask)]);
  if (club) for (const thread of d?.progress.left_off?.open_items || []) about("Thread", thread, `Let's pick this up again: ${thread}`);
  else if (d?.memory) {
    for (const i of d.memory.due) if (i.topic) about("Check again", i.topic, `Check first whether this has stuck: ${i.topic}`);
    for (const t of d.memory.topics_due) about("Check again", t.topic, `Check first whether this has stuck: ${t.module}, ${t.topic}`);
    for (const c of d.memory.causes) if (c.count > 1) about(`${c.count} times`, c.name, `I want to stop making this mistake: ${c.name}`);
  }
  return all.filter(([, text], i) => all.findIndex((x) => x[1] === text) === i).slice(0, MOST_CHOICES);
}

function whenStarted(at) {
  const then = new Date(at * 1000), time = then.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  return then.toDateString() === new Date().toDateString() ? `at ${time}` : `${then.toLocaleDateString([], { weekday: "long" })} at ${time}`;
}

// A session left open in this subject or another, on this device or another.
async function lookForOpen(subjectId) {
  startPage.looked = subjectId;
  const found = await api("/api/sessions/open").catch(() => []);
  if (subjectId !== state.subjectId || state.sessionId) return;
  state.openSession = found.find((x) => x.subject_id === subjectId) || found[0] || null;
  renderStart();
}

// ---------------------------------------------------------------------------
// Into a session, and out of it
// ---------------------------------------------------------------------------

// taskId: an item of the plan. focus: what to work on, in words. (With neither the tutor goes by the plan, or by where they left
// off.) During a session it is what comes next. fresh: although one is open in this subject; that one is closed.
async function startSession(taskId = null, focus = "", { fresh = false } = {}) {
  if (!currentSubject() || startPage.starting) return;
  showView("session");
  if (state.moved) { notify("Your session is in another window or on another device. Bring it back here first."); return; }
  if (sessionOpen()) {
    const next = state.plan?.today?.entries.find((e) => e.task === taskId)?.title || focus;
    if (next) sendMessage(`Let's do this next: ${next}`, { via: "start" });
    return;
  }
  if (state.sessionId) clearSession(); // (an earlier one was still on show: the start page says that this one is on its way)
  const ready = (yes) => {
    startPage.starting = !yes;
    lockSubject(!yes || sessionOpen());
    for (const b of document.querySelectorAll("#startPage button, .recap button, #planStartBtn")) b.disabled = !yes;
    $("#startBtn").textContent = yes ? "Start a session" : "Starting…";
  };
  const waiting = (why) => { for (const p of document.querySelectorAll(".start-wait")) p.textContent = why; };
  const slow = setTimeout(() => { // (the new session begins from these notes: see _close_earlier in server.py)
    const leftOpen = fresh || Object.keys(state.detail?.progress.open || {}).length;
    if (leftOpen) waiting("Saving the notes of your last session first. That can take up to a minute.");
  }, SLOW_START_MS);
  ready(false);
  try {
    const { session_id, clock, about } = await api("/api/sessions", { method: "POST",
      json: { subject_id: state.subjectId, focus: taskId ? "" : focus.trim(), task_id: taskId, page: PAGE, fresh } });
    enterSession(session_id, clock, about);
    if (document.activeElement === document.body || !document.activeElement.offsetParent) $("#main").focus({ preventScroll: true });
    state.endShownAt = Date.now();
    keep("tutor.told.how", true);
    listen.on = settings.mode === "handsfree";
    $("#focusInput").value = "";
    syncRecognition();
    runTurn("start"); // (sound was unlocked by the click that led here: see unlockAudio)
  } catch (err) {
    if (err.detail?.open) {
      clearSession();
      state.openSession = err.detail.open;
      startPage.wanted = { taskId, focus };
      renderStart();
    } else notify(plain(err), { kind: "error", again: () => startSession(taskId, focus, { fresh }) });
  } finally {
    clearTimeout(slow);
    waiting("");
    ready(true);
  }
}

// Everything that turns the page into "in a session", for a new session and for one picked back up.
function enterSession(id, clock, about = "") {
  if (state.busy) setAside(state.turn);
  dropSpeech();
  Object.assign(state, { sessionId: id, ended: false, moved: false, busy: false, turn: null, waiting: null, wrapped: null, unsent: null,
                         listening: 0, unheard: false, interruptedAfter: "", lastReply: "", micBeforePause: false, usage: null,
                         boards: [], boardIdx: -1, openSession: null, endShownAt: 0 });
  firstSteps = null; // (they lead to a first session: here it is)
  rememberSession();
  clearAttachments();
  $("#transcript").replaceChildren();
  toEnd();
  $("#sessionAbout").textContent = about;
  $("#sessionAbout").title = about;
  showStage("during");
  lockSubject(true);
  renderBoard();
  showTally(null);
  renderUsage();
  setClock(clock);
}

// It is over, however that came about. The conversation stays on show, with a card at its end.
function leaveSession(card) {
  Object.assign(state, { ended: true, paused: false, moved: false, waiting: null, wrapped: null, unheard: false, listening: 0, interruptedAfter: "" });
  stopQuietTime();
  forgetSession();
  clearAttachments();
  listen.on = listen.pttHeld = false;
  clearHeard();
  syncRecognition();
  if ($("#endDlg").open) $("#endDlg").close(); // it ended some other way while End was being asked about
  dropCards();
  lockSubject(false);
  showStage("after");
  renderClock();
  updateVoiceUI();
  renderBoard();
  addToTalk(card);
  toEnd();
  if (card.offsetHeight > $("#transcript").clientHeight) { following = false; card.scrollIntoView(); } // (its beginning first)
  // (The keyboard was on a button that has gone, End for one.)
  if (document.activeElement === document.body || !document.activeElement.offsetParent) card.querySelector("h3").focus({ preventScroll: true });
  refreshDetail();
  loadPlan();
  sayMonth(card);
}

// The month has cost more than they wanted to be told of (in Settings): that is said once. (Under the card's buttons, as it
// comes a moment later than they do.)
async function sayMonth(card) {
  const over = await monthOver();
  if (!over || !card.isConnected || kept("tutor.told.month") === over.about) return;
  keep("tutor.told.month", over.about);
  card.append(el("p", { class: "muted small" }, over.say));
  grew();
}

const sessionOver = (recap) => leaveSession(recapCard(recap || {}));

// The server says that it has ended (left for hours, or ended elsewhere), or that it knows nothing of it.
function sessionClosed(message) {
  leaveSession(talkCard("recap", "Session closed", [el("p", {}, message)], [["New session", clearSession, "primary"]]));
}

// The tab as it is before any session: the last one's conversation, boards, cost and count of answers go.
function clearSession() {
  if (state.sessionId !== null) {
    if (state.busy) setAside(state.turn);
    dropSpeech();
    stopQuietTime();
    Object.assign(state, { sessionId: null, ended: false, moved: false, busy: false, turn: null, waiting: null, boards: [], boardIdx: -1,
                           lastReply: "", usage: null });
    $("#transcript").replaceChildren();
    renderBoard();
    showTally(null);
    renderUsage();
    renderClock();
  }
  Object.assign(startPage, { looked: "", drawn: "", wanted: null, answered: false });
  state.openSession = null;
  showStage("before");
  updateVoiceUI();
  renderStart();
}

// ---------------------------------------------------------------------------
// The same session, on another page: after a reload, in another window, on another device. It is with one page at a time (two
// would both listen, and both speak): the server refuses the others, and windows of one browser tell each other at once.
// ---------------------------------------------------------------------------

const windows = typeof BroadcastChannel === "function" ? new BroadcastChannel("tutor-session") : null;
const holdsIt = (id) => id === state.sessionId && sessionOpen() && !state.moved;
windows?.addEventListener("message", ({ data }) => {
  if (data.asks && holdsIt(data.asks)) windows.postMessage({ has: data.asks });
  if (data.took && holdsIt(data.took)) movedAway();
  if (data.gone && data.from === state.sessionId) dropTurns(data.gone, data.kept); // (it is still on show here)
});

const inOtherWindow = (id) => new Promise((resolve) => {
  if (!windows) { resolve(false); return; }
  const hear = ({ data }) => { if (data.has === id) done(true); };
  const done = (found) => { windows.removeEventListener("message", hear); clearTimeout(timer); resolve(found); };
  const timer = setTimeout(done, 200, false);
  windows.addEventListener("message", hear);
  windows.postMessage({ asks: id });
});

// The page was opened, or reloaded: the session it was in is picked up again. Not one that another window or device is in: the
// start page offers to bring that here.
async function resumeSession() {
  const last = kept("tutor.session");
  return !!last?.id && !await inOtherWindow(last.id) && carryOn(last.id, { was: last.page || "" });
}

// Back after hours at a page with a session on it: the server has closed that meanwhile, or does so now. It is said at once, or the
// mic would seem to be listening, and what they say first would go nowhere.
async function lookIfOver() {
  const id = state.sessionId, s = await api(`/api/sessions/${id}?was=${PAGE}`).catch(() => null);
  if (!s?.ended || !holdsIt(id)) return;
  if (s.stale) sessionClosed(s.message); else sessionOver(s.recap);
}

// The conversation and the boards as they stand, and a reply that is still being written. The mic stays off until they choose: a
// page that was only opened shouldn't start listening by itself. Returns whether the session is on this page now.
// was: the page that had it, in this browser, when nobody has asked for it here (see session_state in server.py).
async function carryOn(id, { was = null } = {}) {
  let s;
  try {
    s = await api(`/api/sessions/${encodeURIComponent(id)}?page=${PAGE}${was === null ? "" : `&was=${was}`}`);
  } catch (err) {
    if (err.status !== 404) throw err;
    s = { ended: true, damaged: /file is damaged/.test(err.message), message: plain(err) };
  }
  if (s.elsewhere) return false;
  if (s.ended) {
    const message = s.message || "That session has ended.";
    if (state.sessionId === id) sessionClosed(message);
    else {
      forgetSession();
      if (s.stale || s.damaged || was === null) notify(message);
      if (was === null) clearSession();
    }
    return false;
  }
  if (s.subject_id !== state.subjectId && state.subjects.some((x) => x.id === s.subject_id)) chooseSubject(s.subject_id); // (see openPage)
  enterSession(id, s.clock, s.about);
  if (was === null) state.endShownAt = Date.now();
  windows?.postMessage({ took: id });
  showHistory(s.history);
  if (s.usage) showUsage(s.usage);
  showTally(s.tally);
  const t = s.turn, learner = t?.text || t?.files.length ? addBubble("learner", t.text, t.files) : null;
  const how = touchScreen() ? "tap the mic" : "press M or the mic button";
  addBubble("note", state.paused ? "Picked up where you left off. The session is paused: press Resume to carry on."
    : `Picked up where you left off. ${!SR ? "Type to carry on." : settings.mode === "ptt" ? `Hold ${touchScreen() ? "the mic" : "Space or the mic"} to talk, or type.`
      : `The mic is off: ${how} to talk, or type.`}`);
  if (state.paused && s.listened >= NOT_FOR_IT) nothingForIt(); // (a page has paused it by itself: see nowQuiet)
  updateVoiceUI();
  if (t) runTurn(t.kind, t.text, t.files.map((f) => f.id), { id: t.id, learner, unspoken: true, replaces: t.replaces || "" });
  return true;
}

function showHistory(history) {
  following = false; // (once, when it is all there)
  for (const item of history) {
    if (item.kind === "board") { addBoard(item); continue; }
    const bubble = addBubble(item.kind, item.kind === "tutor" ? brokenOff(item.text || "") : item.text || "", item.files);
    if (item.turn) bubble.dataset.turn = item.turn;
    if (item.kind === "tutor") state.lastReply = item.text; else recallPick(item.text || "");
  }
  syncBoard();
  toEnd();
}

// What they said here and the tutor hasn't had, once the session has moved elsewhere: it goes when they bring that back.
function keepUnsent({ text, added, files, via }) {
  const u = state.unsent ||= { text: "", files: [], via };
  u.text = `${u.text} ${added || text}`.trim();
  u.files.push(...files);
}

// Another page has the session now: this one is quiet from here on.
function movedAway(turn = state.busy ? state.turn : null) {
  if (turn?.kind === "message" && !turn.reached) keepUnsent(turn);
  if (state.waiting) keepUnsent(state.waiting);
  if (state.busy) setAside(state.turn);
  dropSpeech();
  Object.assign(state, { moved: true, busy: false, turn: null, waiting: null, listening: 0 });
  stopQuietTime();
  dropCards(); // (what there is to decide is decided where the session is now)
  forgetSession(); // a reload of this page leaves the session where it is
  listen.on = listen.pttHeld = false;
  clearHeard();
  syncRecognition();
  showStage("moved");
  lockSubject(false);
  renderBoard();
  updateVoiceUI();
}

async function bringBack() {
  const { unsent, subjectId } = state;
  if (!await carryOn(state.sessionId)) return;
  if (state.subjectId !== subjectId) setSubject(state.subjectId);
  if (!unsent) return;
  const learner = addBubble("learner", unsent.text);
  if (state.busy) state.waiting = { ...unsent, learner, overlapped: false }; // (a reply is still being written there)
  else runTurn("message", unsent.text, unsent.files, { via: unsent.via, learner });
}

// ---------------------------------------------------------------------------
// The session clock and Pause. The server keeps the time (so it is the same after a reload, and is what
// goes in the session log); the page counts on from what the server last said. Paused time isn't counted.
// ---------------------------------------------------------------------------

function fmtClock(seconds) {
  const s = Math.max(0, Math.floor(seconds));
  const two = (n) => String(n).padStart(2, "0");
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}:${two(m)}:${two(s % 60)}` : `${m}:${two(s % 60)}`;
}

const clockRunning = () => sessionOpen() && !state.paused && !state.moved;
const clockSeconds = () => state.clock.base + (clockRunning() ? (Date.now() - state.clock.at) / 1000 : 0);

function setClock(c) {
  if (!c) return;
  state.clock = { base: c.elapsed_s, at: Date.now() };
  state.paused = !!c.paused;
  renderClock();
}

function renderClock() {
  const button = $("#pauseBtn");
  shown($("#sessionClock"), fmtClock(clockSeconds()));
  $("#sessionClock").classList.toggle("paused", state.paused);
  shown(button, state.paused ? "Resume" : "Pause");
  button.classList.toggle("primary", state.paused);
  renderChip();
}

// Pause: the clock stops, the tutor goes quiet and the mic closes, until Resume (or until they type to the
// tutor). The tutor isn't told; a reply it was part-way through still arrives, on screen, unspoken.
// say: on Resume the tutor says the reply that the pause cut short again. (Not when they come back with something to say.)
async function setPaused(paused, { say = true } = {}) {
  if (!sessionOpen() || state.moved || state.paused === paused) return;
  const id = state.sessionId, before = { clock: state.clock, mic: listen.on, micBeforePause: state.micBeforePause };
  const here = () => state.sessionId === id && sessionOpen() && !state.moved;
  state.clock = { base: clockSeconds(), at: Date.now() }; // shown at once; the server's answer then sets it exactly
  if (paused) {
    state.unheard = state.busy || isSpeaking() || !!speech.buffer;
    const said = heardSoFar(), box = $("#textInput");
    closeForPause();
    if (said && !onlyFiller(said)) { // what they said and hasn't gone yet is still theirs
      if (settings.mode === "handsfree") { listen.finalText = `${said} `; showDraft(said); } // it goes on after Resume
      else box.value = `${box.value} ${said} `.trimStart(); // (nothing listens again until they press: Send sends it)
    }
    stopSpeaking();
    if (state.busy) speech.muteTurn = true; // a reply still on its way isn't spoken into the pause
  } else {
    state.paused = false;
    listen.on = state.micBeforePause;
    dropCards();
    dropSpeech((item) => item.text === PAUSED_SAYS); // (they know by now)
    if (listen.finalText) {
      Object.assign(listen, { heard: wordsOf(listen.finalText), changedAt: performance.now() });
      armSilenceTimer();
    }
  }
  renderClock();
  syncRecognition();
  state.pausing = (state.pausing || 0) + 1;
  try {
    const r = await api(`/api/sessions/${id}/pause`, { method: "POST", json: { paused, page: PAGE } }).finally(() => { state.pausing--; });
    if (!here()) return;
    if (state.paused === paused) setClock(r.clock); // (or they have changed their mind since)
    if (!state.paused && say && !state.waiting) hearLast();
  } catch (err) {
    if (!here()) return;
    if (err.detail?.moved) { movedAway(); return; }
    if (err.status === 404 || err.status === 409) { sessionClosed(err.message); return; }
    // It didn't reach the server: put things back as they were, clock included.
    Object.assign(state, { paused: !paused, clock: paused ? before.clock : { base: before.clock.base, at: Date.now() }, micBeforePause: before.micBeforePause });
    listen.on = before.mic;
    if (paused) $(".pause-card")?.remove(); // (it says that the mic is off)
    notify(`The session couldn't be ${paused ? "paused" : "resumed"}. ${plain(err)}`, { kind: "error", again: () => setPaused(paused, { say }) });
  }
  renderClock();
  syncRecognition();
  sendWaiting();
}

// The page's side of a pause.
function closeForPause() {
  if (!state.paused) state.micBeforePause = listen.on; // (they and the tutor may both pause it, one just after the other)
  state.paused = true;
  listen.on = listen.pttHeld = false;
  stopQuietTime();
  clearHeard(); // (what was said as Pause was pressed isn't sent: see setPaused)
}

// Back from a pause that cut the tutor off, or sound is allowed at last: it says its last reply again, from the start.
function hearLast() {
  if (!state.unheard || state.busy || state.paused || !sessionOpen()) return;
  state.unheard = false;
  state.interruptedAfter = "";
  if (state.turn) state.turn.said = state.turn.sounded = 0;
  if (state.lastReply) speakWhole(state.lastReply, state.turn);
}

// The tutor has paused the session itself: what came through wasn't meant for it, or they said that they need a break.
function tutorPaused(turn, { why, gone, kept, files = [] }) {
  closeForPause();
  turn.stopping = false; // (what they say next doesn't go on from this: see replyOver)
  if (why === "taking a break") {
    pauseCard("Take your time. The clock has stopped and the mic is off.");
    if (!turn.reply.trim()) sayPaused("Take your time.");
    return;
  }
  turn.left = { text: kept || "", files: [] }; // what they can go on from, if they do so before this reply is over (see goOn)
  attach.items.push(...files.map((f) => ({ ...f, status: "ready" }))); // (theirs: they go with what is said next)
  renderTray();
  thrownAway(gone, "Paused, with the mic off: that didn't sound meant for the tutor.", kept);
  sayPaused(PAUSED_SAYS);
}

// A pause that they didn't make is said as well: somebody who isn't looking at the page would talk on, to nobody.
const PAUSED_SAYS = "I've paused. That didn't sound meant for me.";
function sayPaused(words) {
  if (speech.muteTurn) return; // (they have just stopped the tutor, or paused it themselves)
  speech.held = false; // (it waited for what was being said, and the mic is off now)
  if (useVoice()) sayAside(words); else $("#spoken").textContent = $(".pause-card p").textContent; // for a screen reader
}

// The server has thrown away what was said in these turns, and here it goes too. Some of it may have been for the tutor after
// all, from somebody thinking aloud: it can be said again as long as the card is there, and is kept nowhere else.
function thrownAway(turns, paused, kept = null) {
  const said = dropTurns(turns, kept), n = turns.length;
  if (!said && $(".pause-card")) return; // (told of it twice)
  state.listening = 0;
  pauseCard(paused + (n > 1 ? ` The last ${n} things it heard weren't kept.` : n ? " The last thing it heard wasn't kept." : ""),
    said && ["I was talking to you", async () => {
      await setPaused(false, { say: false });
      sendMessage(`I was talking to you: ${said.replace(TOLD_ALONG, "")}`, { via: "tap" }); // (what stands on the board goes along by itself)
    }]);
}

// What they said in these turns goes from the conversation, here and in the other windows it is still on show in. kept: what one
// of them begins with, and the tutor had answered before the rest came: that stays. Returns the words that are gone.
function dropTurns(turns, kept) {
  const theirs = [...document.querySelectorAll("#transcript [data-turn]")].filter((bubble) => turns.includes(bubble.dataset.turn));
  if (theirs.length) windows?.postMessage({ gone: turns, kept, from: state.sessionId });
  const said = theirs.map((bubble) => {
    const words = wordsIn(bubble), stays = kept !== null && words.startsWith(kept);
    if (stays) setWords(bubble, kept); else bubble.remove();
    delete bubble.dataset.turn;
    return stays ? words.slice(kept.length).trim() : words;
  }).join(" ").trim();
  recallPick(said, true); // (what they had put on the board went along with it, and is still to be told)
  syncBoard();
  keepBoards();
  return said;
}

// It has only listened for many turns running, more than anybody studying takes to think.
function pausedItself() {
  clearHeard(); // (what is being said now isn't for it either)
  setPaused(true).then(() => { if (state.paused) sayPaused(PAUSED_SAYS); }); // (it isn't if the app couldn't be reached)
  nothingForIt();
}

// Nobody has judged what it was that it heard, so that doesn't go by itself.
function nothingForIt() {
  state.listening = 0;
  pauseCard("Paused, with the mic off: nothing said lately seemed to be for the tutor. What it heard since it last spoke is still kept.",
    ["Throw it away", async () => {
      const card = $(".pause-card");
      const { gone } = await api(`/api/sessions/${state.sessionId}/overheard`, { method: "POST", json: { page: PAGE } });
      if (!gone.length) { notify("That can't be thrown away any more."); return; }
      if (!card.isConnected) { dropTurns(gone, null); return; } // (they have gone on meanwhile, or ended it)
      dropCards();
      thrownAway(gone, "Paused, with the mic off.");
      $(".pause-card button").focus({ preventScroll: true }); // (the one they pressed has gone)
    }]);
}

const pauseCard = (text, other = null) => addToTalk(talkCard("pause-card", "", [el("p", {}, text)],
  [["Resume", () => setPaused(false), "primary"], ...(other ? [other] : [])]));

// ---------------------------------------------------------------------------
// Cards in the conversation: something to decide, or how it ended
// ---------------------------------------------------------------------------

function talkCard(kind, title, parts, buttons) {
  return el("section", { class: `talk-card ${kind}`, "aria-label": title || null }, title ? el("h3", { tabindex: "-1" }, title) : null, ...parts,
    el("div", { class: "row" }, ...buttons.map(([word, work, look = ""]) =>
      el("button", { type: "button", class: look, onclick: (e) => act(e.currentTarget, async () => work()) }, word))));
}

const dropCards = () => document.querySelectorAll("#transcript .talk-card:not(.recap)").forEach((c) => c.remove());

// r: what came of it, from the server: minutes, tally, topics, plan_done, ideas, next; files: what they sent that isn't in the
// materials, and is out of the tutor's reach from now on.
function recapCard(r) {
  const rows = [], add = (what, ...said) => rows.push(el("dt", {}, what), ...said.map((x) => el("dd", {}, x)));
  if (r.not_counted) add("Not counted", `${fmtMin(r.not_counted)} in which nobody said anything`);
  if (r.tally) add("Right first time", `${r.tally.correct} of ${r.tally.total}`);
  const at = (status) => STATUSES.indexOf(status), went = (way) => (r.topics || []).filter((t) => Math.sign(at(t.to) - at(t.from)) === way);
  for (const [what, topics] of [["Moved on", went(1)], ["Went back", went(-1)]]) if (topics.length) add(what, ...topics.map((t) => `${t.topic}: ${t.to}`));
  if (r.plan_done?.length) add("Ticked off", ...r.plan_done);
  if (r.plan_left) add("Not ticked off yet", r.plan_left);
  if (r.ideas?.length) add("Ideas kept", ...r.ideas);
  if (r.next) add("Next time", r.next);
  if (r.files?.length) {
    add("Files you sent", ...r.files.map((f) => fileView(f)), el("span", { class: "muted small" }, "Next time the tutor only has what you keep."));
  }
  const minutes = r.minutes ?? Math.round(state.clock.base / 60);
  return talkCard("recap", `Session ended${minutes >= 1 ? ` after ${fmtMin(minutes)}` : ""}`, rows.length ? [el("dl", {}, ...rows)] : [],
    [["New session", clearSession, "primary"], ...(r.plan_left ? [["Tick it off", () => showView("plan")]] : []),
     [isDiscussion() ? "See your ideas" : "See your progress", () => showView("progress")]]);
}

// ---------------------------------------------------------------------------
// The end
// ---------------------------------------------------------------------------

// how: "wrap", summing up together first, or "end", now.
async function endSession(how) {
  if (!sessionOpen() || state.moved) return;
  dropCards();
  if (how === "wrap" && state.paused) await setPaused(false, { say: false });
  if (!sessionOpen() || state.moved) return;
  if (state.busy) stopTutor(); else stopSpeaking();
  state.interruptedAfter = "";
  const left = state.waiting;
  if (how === "end") state.waiting = null;
  if (how === "end") {
    listen.on = listen.pttHeld = false;
    clearHeard();
    syncRecognition();
  }
  runTurn(how, (how === "end" && left?.text) || "");
}

// It has been summed up, saved, and said so. (Finish has nothing more to ask of the tutor: the server closes it at once.)
function offerFinish() {
  state.wrapped = null;
  setPaused(true);
  addToTalk(talkCard("", "", [el("p", {}, "That's all saved.")], [["Finish", () => endSession("end"), "primary"], ["Keep going", () => setPaused(false)]]));
}

// The tutor can't be reached to sum it up. The session ends all the same, and the summary is written once it can be.
async function finishWithout() {
  const r = await api(`/api/sessions/${state.sessionId}/finish`, { method: "POST", json: { page: PAGE } });
  setClock(r.clock);
  sessionOver(r.recap);
  notify("Your progress is saved. The summary follows as soon as the tutor can be reached.");
}

function askToEnd() {
  // A tap in the first second was meant for Start, whose place End has taken (a double tap, or a second "did that work?" tap).
  if (Date.now() - state.endShownAt < 1000) return;
  $("#endDlg").returnValue = "";
  $("#endDlg [value=wrap]").classList.toggle("hidden", !$("#transcript .bubble.learner:not(.draft)")); // nothing said yet: nothing to sum up
  openDialog($("#endDlg"));
}

// ---------------------------------------------------------------------------
// For the other tabs
// ---------------------------------------------------------------------------

// An earlier session, to read: its conversation and its boards.
async function lookBack(id) {
  if (sessionOpen() && !state.moved) { notify("End the session you're in first, then look back at an earlier one."); return; }
  const r = await api(`/api/sessions/${encodeURIComponent(id)}/record`);
  clearSession();
  Object.assign(state, { sessionId: r.session_id, ended: true }); // (the files in it are found by its id)
  $("#backTitle").textContent = [r.date ? fmtDate(r.date, { weekday: "long", month: "long", day: "numeric" }) : "An earlier session",
    r.minutes ? fmtMin(r.minutes) : ""].filter(Boolean).join(", ");
  showStage("back");
  renderBoard();
  showHistory(r.history);
  if (!r.history.length) addBubble("note", "Nothing was said in it.");
  showView("session");
  updateVoiceUI();
  $("#transcript").scrollTop = 0;
}

async function eraseConversation() {
  const when = $("#backTitle").textContent, id = state.sessionId;
  const done = await act($("#eraseBtn"), async () => { await api(`/api/sessions/${encodeURIComponent(id)}/record`, { method: "DELETE" }); },
    { say: (text) => { $("#eraseSaid").textContent = text; } });
  if (!done) return;
  $("#eraseDlg").close();
  clearSession();
  showView("progress");
  notify(`Deleted: the conversation of ${when}`);
  await refreshDetail();
}

// Something to talk about, from another tab: it goes into the session, or starts one.
function askTutor(text) {
  if (!sessionOpen()) { startSession(null, text); return; }
  showView("session");
  sendMessage(text, { via: "tap" });
}

// ---------------------------------------------------------------------------

// A quiet count of the session's first attempts, at questions and problems worked through with the tutor (it logs them; nobody
// has to say the score out loud). null hides it.
function showTally(t) {
  const box = $("#tallyChip");
  box.classList.toggle("hidden", !t?.total);
  if (!t?.total) return;
  box.textContent = `${t.correct} of ${t.total} right`;
  box.title = `${t.correct} of ${t.total} right on the first attempt in this session, counted by the tutor as you go.`;
}

function sendTyped() {
  const box = $("#textInput"), typed = box.value.trim(), said = onlyFiller(heardSoFar()) ? "" : heardSoFar();
  if (!typed && !attach.items.length) {
    // Send with the box empty sends what the mic has heard so far without waiting for the pause, as Enter does
    // with no box focused. On a phone, with no Enter key, this is the only way to.
    if (settings.mode === "handsfree" && said) submitSpeech("Send");
    return;
  }
  // (What they were saying as they typed goes along, and doesn't come back as a message of its own.)
  if (!sendMessage(`${said} ${typed}`.trim(), { via: "typed" })) return;
  box.value = "";
  sessionStorage.removeItem("tutor.typed");
  if (said) { clearHeard(); closeRecognition("abort", true); }
}

function wireSession() {
  $("#startBtn").addEventListener("click", () => startSession());
  $("#focusForm").addEventListener("submit", (e) => {
    e.preventDefault();
    if ($("#focusInput").value.trim()) startSession(null, $("#focusInput").value); else $("#focusInput").focus();
  });
  $("#startOther").addEventListener("toggle", () => { if ($("#startOther").open) $("#focusInput").focus(); });
  for (const b of document.querySelectorAll("#askTerms button")) b.addEventListener("click", () => answerTerms(b.value === "yes"));
  $("#openHere").addEventListener("click", (e) => act(e.currentTarget, () => carryOn(state.openSession.session_id)));
  $("#openFresh").addEventListener("click", () => startSession(startPage.wanted?.taskId, startPage.wanted?.focus, { fresh: true }));
  $("#bringBack").addEventListener("click", (e) => act(e.currentTarget, bringBack));
  $("#backClose").addEventListener("click", () => { clearSession(); showView("progress"); });
  $("#backDelete").addEventListener("click", () => { $("#eraseSaid").textContent = ""; openDialog($("#eraseDlg")); });
  $("#eraseBtn").addEventListener("click", eraseConversation);
  $("#endBtn").addEventListener("click", askToEnd);
  $("#endDlg").addEventListener("close", () => { if (["wrap", "end"].includes($("#endDlg").returnValue)) endSession($("#endDlg").returnValue); });
  $("#pauseBtn").addEventListener("click", () => setPaused(!state.paused));
  $("#tallyChip").addEventListener("click", () => notify($("#tallyChip").title)); // (a phone never shows a tooltip)
  setInterval(() => { if (clockRunning()) renderClock(); countDoing(); }, 500);
  $("#textForm").addEventListener("submit", (e) => { e.preventDefault(); sendTyped(); });
  // What is typed and not sent outlasts a reload: a phone does that by itself to a page that was out of sight for a while.
  $("#textInput").value = sessionStorage.getItem("tutor.typed") || "";
  $("#textInput").addEventListener("input", (e) => {
    typedAt = performance.now();
    sessionStorage.setItem("tutor.typed", e.target.value);
  });
  $("#textInput").addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
    e.preventDefault();
    sendTyped();
  });
  if (touchScreen()) $("#textInput").placeholder = "Or type here"; // no Enter key or Ctrl+V to mention
  wireTurns();
  wireAttachments();
}
