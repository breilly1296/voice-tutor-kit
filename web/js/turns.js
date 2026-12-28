"use strict";

// ---------------------------------------------------------------------------
// The conversation on show
// ---------------------------------------------------------------------------

const WHO = { learner: "You: ", tutor: "Tutor: " }; // for a screen reader; everyone else sees whose words they are
let following = true; // the end of the conversation is in view, and stays in view as it grows

// kind: "learner", "tutor", "note" (the app says something) or "error".
function addBubble(kind, text = "", files = []) {
  const bubble = el("div", { class: `bubble ${kind}` }, WHO[kind] ? el("span", { class: "sr-only" }, WHO[kind]) : null,
    el("span", { class: "words" }, text));
  showFiles(bubble, files);
  addToTalk(bubble);
  return bubble;
}

function addToTalk(node) {
  const draft = $("#transcript .draft");
  if (draft) draft.before(node); else $("#transcript").append(node); // what is still being said stays last
  grew();
}

const wordsIn = (bubble) => bubble.querySelector(".words").textContent;
const setWords = (bubble, text) => { bubble.querySelector(".words").textContent = text; };
// A reply that was stopped while it was being written ends in the middle of a sentence, or of a word: so it is marked.
const brokenOff = (text) => (/[\p{L}\p{N},]$/u.test(text.trim()) ? `${text.trim()}…` : text);

// The conversation has grown. Someone who has gone back up in it to read isn't pulled away: a button tells of what is new.
function grew(news = false) {
  if (following) toEnd();
  else if (news) $("#newReply").classList.remove("hidden");
}

function toEnd() {
  const t = $("#transcript");
  following = true;
  t.scrollTop = t.scrollHeight;
  $("#newReply").classList.add("hidden");
}

// What they are saying, as it is heard: a faint bubble at the end.
function showDraft(text) {
  let draft = $("#transcript .draft");
  if (!text) { draft?.remove(); return; }
  if (!draft) {
    draft = el("div", { class: "bubble learner draft", "aria-hidden": "true" }, el("span", { class: "words" }));
    $("#transcript").append(draft);
  }
  setWords(draft, text);
  grew();
}

// A reply comes on show as it is said, a sentence at a time: read ahead, its words get in the way of what is being said, and of
// the board beside them. What isn't going to be said (the voice is off, it was stopped or paused) is there at once. all: the
// rest is as well, from now on.
function showWords(turn, all = settings.ahead) {
  if (!turn?.bubble) return;
  const next = speech.queue.find((item) => item.turn === turn); // (the first sentence is there even before it is said)
  turn.shown = all ? Infinity : Math.max(turn.shown || 0, next ? next.from || next.to
    : turn.reply.length - (speech.turn === turn && speech.current ? speech.buffer.length : 0));
  const soFar = unpointed(turn.reply.slice(0, turn.shown)), words = turn.broken ? brokenOff(soFar) : soFar;
  if (words === wordsIn(turn.bubble)) return;
  setWords(turn.bubble, words);
  grew(true);
}

// The tutor puts braces round words that are on the board, to point at them as it says them. They are never shown. (The
// second one: a pair still open at the end, its closing one on the way.)
const unpointed = (text) => text.replace(/\{([^{}\n]{1,160})\}/g, "$1").replace(/\{(?=[^{}\n]{0,160}$)/, "");

// What the tutor is doing, in its bubble, until there are words to read and once it goes on to something else after them.
function showDoing(turn, text = "") {
  turn.bubble ||= addBubble("tutor");
  let line = turn.bubble.querySelector(".doing");
  if (!line) {
    line = el("span", { class: "doing", "aria-hidden": "true" }, el("span", { class: "dots" }, el("i"), el("i"), el("i")),
      el("span", { class: "what" }), el("span", { class: "secs" }));
    turn.bubble.append(line);
  }
  line.querySelector(".what").textContent = text;
  grew();
}
const doneDoing = (turn) => turn.bubble?.querySelector(".doing")?.remove();

// How long it has been, once that is worth knowing.
function countDoing() {
  const secs = state.busy && $("#transcript .doing .secs");
  if (!secs) return;
  const s = Math.floor((performance.now() - state.turn.at) / 1000);
  secs.textContent = s >= 8 ? `${s} s` : "";
}

// ---------------------------------------------------------------------------
// A turn: what the learner said, and the tutor's reply to it as it comes. The server keeps the reply until the next turn, and
// numbers what it sends. So a page that loses the connection asks again, under the same id, for what follows what it has.
// ---------------------------------------------------------------------------

const LOST_S = [1, 2, 4, 8, 8, 8]; // the connection was lost: seconds before each new try
const SILENT_MS = 40000;  // the server says at least every 15 s that it is still there: after this long it isn't
let tryNow = null;        // cuts the wait before the next try short

// kind: start, message, wrap, end or quiet (see server.py). more: learner (the bubble with what was said), overlapped (said
// before any of the reply before it was heard), replaces and added (see goOn), via (what sent it), spokenAt (when its last word
// was heard, if it was spoken), silence, and for a reply that was being written when the page was opened: its id, and unspoken.
// Resolves when the reply is over, or has failed.
function runTurn(kind, text = "", files = [], more = {}) {
  if (state.wrapped && kind === "message" && !files.length && onlyBye(text) && !asksSomething(state.lastReply)) return offerFinish();
  const heardBefore = heardPart(state.turn);
  state.wrapped = null; // (they went on after all)
  const cut = kind === "message" && !more.overlapped ? cutOff() : "";
  const turn = {
    id: newId(), kind, text, files, learner: null, overlapped: false, replaces: "", added: "", via: "", silence: 0, cut, heardBefore,
    spokenAt: 0, waitedBefore: state.turn?.waited, // (waited: the seconds from then to the first sound of the reply)
    bubble: null, reply: "", boards: new Set(),
    had: 0,        // the number of the event it needs next
    heard: false,  // some of the reply has been heard (or read, where nothing is spoken)
    over: false, failure: null, stopping: false, lost: false, ended: false, recap: null, ctrl: null,
    said: 0, sounded: 0,  // letters handed to the voice, and heard
    lastBefore: state.lastReply, // what Repeat says again if this turn is taken back
    ...more,
  };
  if (turn.learner) turn.learner.dataset.turn = turn.id; // (it goes by that if it wasn't meant for the tutor)
  return answer(turn);
}

async function answer(turn) {
  document.querySelectorAll("#transcript .bubble.error").forEach((b) => b.remove()); // the conversation has moved on
  if (state.busy && state.turn !== turn) setAside(state.turn);
  state.turn = turn;
  state.busy = true;
  state.unheard = false;
  Object.assign(turn, { over: false, failure: null, stopping: false, lost: false, at: performance.now(), lineAt: performance.now() });
  const current = () => state.turn === turn; // (not once it has been taken back)
  stopQuietTime();
  startVoice(turn);
  if (turn.kind !== "quiet") showDoing(turn);
  updateVoiceUI();
  let gone = false;
  for (let tries = 0; ;) {
    const had = turn.had;
    try {
      if (await readReply(turn)) break;
    } catch (err) {
      if (!current()) return;
      gone = refused(turn, err);
      if (gone || turn.failure) break;
    }
    if (!current()) return;
    if (turn.had > had) tries = 0;
    if (tries === LOST_S.length || (tries && onlyStopped(turn))) {
      turn.failure = { message: "The connection to the tutor was lost.", again: true, lost: true };
      break;
    }
    turn.lost = true;
    showDoing(turn, "Reconnecting…");
    updateVoiceUI();
    await new Promise((go) => { tryNow = go; setTimeout(go, 1000 * LOST_S[tries++]); });
    if (!current()) return;
    if (onlyStopped(turn)) tries = LOST_S.length;
  }
  if (current()) replyOver(turn, gone);
}

// Stopped, a reply gets one more try when the connection is lost: they don't wait for it. Unless they have said something since:
// that can't be sent without the connection either.
const onlyStopped = (turn) => turn.stopping && !state.waiting;

// It was given up, with some of it here and the rest on the server. The rest comes before anything else is sent: with a board
// missing here, what the tutor does next to that board would be done to another one.
const cutShort = (turn) => !!turn?.failure?.lost && turn.kind !== "end";

// Sends the turn, or asks for the rest of its reply, and takes in what comes. True once the reply is over; false if it broke off.
async function readReply(turn) {
  const ctrl = turn.ctrl = new AbortController();
  let silent;
  const alive = () => {
    turn.lineAt = performance.now();
    clearTimeout(silent);
    silent = setTimeout(() => ctrl.abort(), SILENT_MS);
  };
  alive();
  try {
    const res = await fetch(`/api/sessions/${state.sessionId}/turn`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        kind: turn.kind, text: turn.text, files: turn.files, id: turn.id, after: turn.had, page: PAGE, interrupted_after: turn.cut,
        overlapped: turn.overlapped, replaces: turn.replaces, added: turn.added, silence: turn.silence, via: turn.via,
        heard: turn.heardBefore, waited: turn.waitedBefore,
      }),
      signal: ctrl.signal,
    });
    if (!res.ok) throw await refusal(res);
    turn.reached = true;
    const reader = res.body.getReader(), decoder = new TextDecoder();
    for (let buf = ""; ;) {
      const { value, done } = await reader.read();
      if (state.turn !== turn) return true;
      if (done) return turn.over;
      alive();
      buf += decoder.decode(value, { stream: true });
      const chunks = buf.split("\n\n");
      buf = chunks.pop();
      for (const chunk of chunks) {
        const at = /^id: (\d+)$/m.exec(chunk), data = /^data: (.*)$/m.exec(chunk);
        if (!data) continue; // (a line to say that it is still there)
        if (at) turn.had = Number(at[1]) + 1;
        if (turn.lost) { turn.lost = false; updateVoiceUI(); }
        try {
          replyEvent(turn, JSON.parse(data[1]));
        } catch (err) { // a mistake in the page: the rest of the reply still counts
          reportError(err);
        }
      }
      if (turn.over) return true;
    }
  } finally {
    clearTimeout(silent);
  }
}

// The server wouldn't have the turn. A connection that was lost isn't that, nor a host that is full for a moment (429: the
// app itself never says that to a turn): then there is nothing to say yet.
// Returns whether the page has left the session.
function refused(turn, err) {
  if (!err.status || [429, 502, 503, 504].includes(err.status)) return false;
  if (err.status === 409 && err.detail?.moved) { movedAway(turn); return true; }
  if (err.status === 404 || err.status === 409) { sessionClosed(err.message); return true; }
  turn.failure = { message: err.message, again: err.status >= 500 };
  return false;
}

// Back online, or in sight again: a reply that was lost meanwhile is asked for now.
function lookAfterReply() {
  const turn = state.turn;
  if (!turn || !sessionOpen()) return;
  tryNow?.();
  if (state.busy && performance.now() - turn.lineAt > SILENT_MS / 2) turn.ctrl?.abort();
  turn.unspoken ||= turn.stopping;
  if (!state.busy && turn.failure?.lost) answer(turn);
}

function replyEvent(turn, ev) {
  switch (ev.type) {
    case "text": addWords(turn, ev.text); break;
    case "said": flushSpeech(); break; // all of its words so far are here: the last sentence needn't wait for what follows
    case "status": if (turn.kind !== "quiet" || turn.reply) showDoing(turn, ev.text); break; // ("Looking that up…")
    case "board_draft": turn.boards.add(ev.id); addBoard(ev, true); break;
    case "board": turn.boards.add(ev.id); addBoard(ev); break;
    case "undraft": dropDrafts(); break;
    case "restart": startOver(turn); break;
    case "listening": // it said nothing on purpose: they are thinking aloud, or reading a question out
      if (turn.kind !== "quiet") state.listening++; // (it let a silence pass: they said nothing more)
      break;
    case "paused": tutorPaused(turn, ev); break;
    case "gone": // thrown away with a turn that this one went on from, or came after, before the page could hear of it
      if (dropTurns(ev.gone, ev.kept)) addBubble("note", "Some of what the tutor heard before this wasn't kept: it didn't sound meant for it.");
      break;
    case "wrapped": state.wrapped = ev.recap; break;
    case "note": addBubble("note", ev.text); break; // (a file that Claude couldn't read)
    case "progress":
      if (ev.topic) addBubble("note", `${ev.topic}: ${ev.status}`);
      refreshDetail();
      break;
    case "idea":
      addBubble("note", `${ev.created ? "Writing idea saved" : "Writing idea updated"}: ${ev.title}`);
      refreshDetail();
      break;
    case "plan": loadPlan(); break;
    case "tally": showTally(ev); break;
    case "usage": showUsage(ev); break;
    case "stopped": turn.stopping = true; break;
    case "error": turn.failure = { message: ev.message, again: ev.retry !== false }; break;
    case "done":
      setClock({ ...ev.clock, paused: state.pausing ? state.paused : ev.clock.paused });
      Object.assign(turn, { over: true, ended: ev.ended, recap: ev.recap });
      break;
  }
}

function addWords(turn, text) {
  const before = turn.reply;
  turn.reply += text;
  turn.bubble ||= addBubble("tutor");
  doneDoing(turn);
  state.listening = 0;
  let fresh = text;
  if (turn.sentBefore) { // it is being sent again from the beginning: what has been said already isn't said twice
    const all = turn.sentBefore;
    if (all.startsWith(turn.reply)) fresh = "";
    else if (turn.reply.startsWith(all)) fresh = turn.reply.slice(Math.max(all.length, before.length));
    else dropSpeech((item) => item.turn === turn && item !== speech.current); // it has turned out differently
    if (fresh) turn.sentBefore = "";
  }
  if (!speech.muteTurn) speakDelta(fresh);
  showWords(turn);
  if (!turn.stopping && (speech.muteTurn || !useVoice())) turn.heard = true; // read, not heard
}

// The server was restarted in the middle, and has the reply sent again from its beginning.
function startOver(turn) {
  removeParts((p) => turn.boards.has(p.id));
  turn.boards.clear();
  turn.sentBefore = turn.reply;
  turn.reply = "";
}

function replyOver(turn, gone) {
  state.busy = false;
  doneDoing(turn);
  dropDrafts();
  if (!turn.reply.trim()) { // Nothing was said: nothing to hear. (Stopped before it said anything: they hadn't finished, see goOn.)
    turn.bubble?.remove();
    turn.bubble = null;
    turn.heard = !turn.stopping;
    state.unheard = false;
  } else {
    state.lastReply = turn.reply;
    turn.broken = turn.stopping;
    showWords(turn);
    if (state.paused) turn.heard = true; // they can read it, and it is said when they are back
    if (!turn.stopping && (!useVoice() || speech.muteTurn)) $("#spoken").textContent = unpointed(turn.reply); // for a screen reader
  }
  flushSpeech();
  if (gone) return updateVoiceUI();
  if (turn.ended) sessionOver(turn.recap);
  else if (turn.failure) turnFailed(turn);
  updateVoiceUI();
  if (!state.waiting) hearLast(); // paused and resumed while it was still arriving: now it can be said in full
  else if (!cutShort(turn)) sendWaiting(); // (else it goes with Try again, with what they say next, or once they are back online)
  nowQuiet();
}

// No answer: say so, out loud too for someone who isn't looking, and offer to ask again. What there was of it stays.
function turnFailed(turn) {
  const { message, again } = turn.failure, holdsUp = !!state.waiting && cutShort(turn); // (what they have said since)
  turn.heard = true;
  turn.unspoken ||= holdsUp;
  if (turn.kind === "quiet" && !holdsUp) return;
  const box = addBubble("error", message), row = el("span", { class: "row" });
  if (again) row.append(el("button", { type: "button", class: "small retry", onclick: () => answer(turn) }, "Try again"));
  if (turn.kind === "end") row.append(el("button", { type: "button", class: "small", onclick: (e) => act(e.currentTarget, finishWithout) }, "Finish without a summary"));
  if (row.childElementCount) box.append(row);
  grew();
  if (!speech.muteTurn || holdsUp) sayAside(again ? "Sorry, that didn't come through. Press Try again, or say it again." : "Sorry, something went wrong.");
}

// ---------------------------------------------------------------------------
// Saying something to the tutor
// ---------------------------------------------------------------------------

let sending = Promise.resolve(); // messages go in the order they were said, also when one has to wait for its files

// via: what sent it (typed, tap, pause...), for the transcript. Returns whether it could be taken; if not, it is still theirs.
function sendMessage(text, { via = "typed", spokenAt = 0 } = {}) {
  if (!sessionOpen() || state.moved || (state.busy && state.turn.kind === "end")) return false;
  const files = attach.items.filter((i) => i.status !== "error");
  if (!text && !files.length) return false;
  if (via !== "board") text = `${tellAlong()} ${text}`.trim();
  const message = { text, files, via, spokenAt, learner: addBubble("learner", text, files), session: state.sessionId, inPause: state.paused };
  toEnd();
  attach.items = attach.items.filter((i) => !files.includes(i));
  renderTray();
  sending = sending.then(() => deliver(message)).catch((err) => {
    reportError(err);
    notify(plain(err), { kind: "error" });
  });
  return true;
}

async function deliver({ text, files: chosen, via, spokenAt, learner, session, inPause }) {
  state.sending = chosen.length > 0;
  updateVoiceUI();
  await Promise.all(chosen.map((i) => i.done));
  state.sending = false;
  updateVoiceUI();
  if (state.sessionId !== session) { chosen.forEach(letGo); return; }
  const files = sentWith(chosen, learner);
  if (state.paused && sessionOpen() && inPause) await setPaused(false, { say: false }); // to say something, or to tap an answer, is to carry on
  if (!text && !files.length) { learner.remove(); return; }
  if (state.moved) keepUnsent({ text, files, via });
  if (!sessionOpen() || state.moved) return; // (it turned out to be closed, or carried on elsewhere: that has been said)
  if (!learner.isConnected) $("#transcript").append(learner); // (moved and brought back while its file was on the way)
  // They haven't heard any of the last reply yet, or what they said last may never have reached the tutor: this goes on from it.
  const turn = state.turn, unsure = turn?.failure?.again && !turn.reply && (turn.failure.lost || !turn.reached);
  const overlapped = !!turn && (!turn.heard || unsure);
  if (overlapped && (turn.kind === "message" || turn.kind === "quiet")) return goOn(turn, text, files, { via, spokenAt }, learner);
  if (!state.busy && !state.paused && !cutShort(turn)) runTurn("message", text, files, { via, spokenAt, learner, overlapped });
  else {
    if (!overlapped) stopTutor(); // they have cut in, or answer while the board is still being written: that is let finish
    const w = state.waiting ||= { text: "", files: [], via, learner: null, overlapped };
    if (w.learner) joinBubbles(w.learner, text, learner); else w.learner = learner;
    w.text = `${w.text} ${text}`.trim();
    w.files.push(...files);
    w.overlapped &&= overlapped;
    w.spokenAt = spokenAt;
    sendWaiting();
  }
  releaseReply(); // what they were waiting to hear is said now, and the answer to this after it
}

// What was said while the tutor was still answering goes next. Not during a pause: then it waits for Resume.
function sendWaiting() {
  const w = state.waiting;
  if (!w || state.busy || state.paused || !sessionOpen()) return;
  if (cutShort(state.turn)) { answer(Object.assign(state.turn, { unspoken: true })); return; }
  state.waiting = null;
  runTurn("message", w.text, w.files, { via: w.via, spokenAt: w.spokenAt, learner: w.learner, overlapped: w.overlapped });
}

// They hadn't finished: what they say now goes on from their last message, and nothing of the reply to it has been heard.
// That reply is taken back, here and on the server, and the whole of what they said is answered instead. (So is the tutor's
// answer to a silence that turns out not to be one.)
function goOn(turn, text, files, how, learner) {
  turn.ctrl?.abort();
  state.wrapped = null;
  const cut = cutOff() || turn.cut; // (a reply before that one may still be being heard)
  dropSpeech();
  turn.bubble?.remove();
  removeParts((p) => turn.boards.has(p.id));
  state.lastReply = turn.lastBefore;
  const carriesOn = turn.kind === "message", before = turn.left || turn; // (left: the rest of it was thrown away)
  if (carriesOn && turn.learner?.isConnected) {
    joinBubbles(turn.learner, text, learner);
    learner = turn.learner;
  }
  runTurn("message", carriesOn ? `${before.text} ${text}`.trim() : text, carriesOn ? [...before.files, ...files] : files,
    { ...how, learner, cut, replaces: `${turn.id} ${turn.replaces}`.trim(), added: text, overlapped: turn.overlapped && !cut,
      waitedBefore: turn.waitedBefore });
}

// Another turn takes the place of this one, or the page leaves the session: its reply is followed no further.
function setAside(turn) {
  turn.ctrl?.abort();
  doneDoing(turn);
  dropDrafts();
  if (!turn.reply.trim()) turn.bubble?.remove();
}

// Two bubbles of theirs become one: the words and files of the second go into the first.
function joinBubbles(first, text, second) {
  setWords(first, `${wordsIn(first)} ${text}`.trim());
  const files = second.querySelector(".bubble-files"), box = first.querySelector(".bubble-files");
  if (files && box) box.append(...files.childNodes); else if (files) first.append(files);
  second.remove();
}

// Stop: the tutor is quiet at once, whatever it was doing. What it has said stands, and the rest isn't written.
function stopTutor() {
  const turn = state.turn;
  stopSpeaking();
  if (!state.busy || turn.kind === "end" || turn.stopping) return;
  turn.stopping = true;
  speech.muteTurn = true;
  if (turn.lost) tryNow?.(); // (nothing to stop there: it is given up here)
  const ask = async (tries) => {
    const r = await api(`/api/sessions/${state.sessionId}/stop`, { method: "POST", json: { turn: turn.id, page: PAGE } }).catch(() => null);
    // (It can get there before the turn does. Once the words are over, the board is let finish.)
    if (r?.stopped === false && tries && !turn.reply && !turn.over && state.turn === turn) setTimeout(ask, 500, tries - 1);
  };
  ask(3);
  updateVoiceUI();
}

function wireTurns() {
  const t = $("#transcript"), size = () => `${t.clientWidth} ${t.clientHeight}`;
  let was = ""; // its size when it was last put right: a scroll that comes with another one is the browser's, not theirs
  t.addEventListener("scroll", () => {
    if (size() !== was) return;
    following = t.scrollHeight - t.scrollTop - t.clientHeight <= 40;
    if (following) $("#newReply").classList.add("hidden");
  }, { passive: true });
  new ResizeObserver(() => { was = size(); if (following) toEnd(); }).observe(t); // (a phone's keyboard, or this tab shown again)
  $("#newReply").addEventListener("click", toEnd);
  window.addEventListener("online", lookAfterReply);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) lookAfterReply(); });
}
