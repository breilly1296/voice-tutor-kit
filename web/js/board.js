"use strict";

// ---------------------------------------------------------------------------
// The whiteboard: what is on it, and keeping what is new in view. (Answering on it is in boardwork.js; pointing at it, looking
// back at it and making room for it in boardview.js.)
//
// What the tutor writes is kept call by call, in order, and the boards are made from the calls: one starts a board, one adds a
// part below the last, a change takes the place of all that is on the last. So a call that failed, that was taken back with its
// reply, or that came again after a lost connection leaves nothing to mend: the boards are made anew.
// ---------------------------------------------------------------------------

const BOARD_EMPTY = "The tutor writes and draws here as you talk.";
const BOARD_LEFT = "tutor.board"; // how this browser left the boards of the session (see keepBoards)

const wb = {
  // What was written: { id, mode, title, html, draft, turn, fresh }, and what the learner has put on it: filled (what stands in
  // each box, by its number), sent (what the tutor was last told of it, "" for left empty) and picks (the letter chosen, by
  // question). Once it has been on the page also { node, pieces, drawn }, and for a change { moved }.
  calls: [],
  boards: null,     // the list made from them; when state.boards is another one, a session has begun or been opened
  shown: "",        // the board on the page, by the id of its first call
  parts: [],        // the calls on it
  sheet: el("div"), // what their writing lies in, above the row with the Check button
  tops: new Map(),  // how far down each board was left, by the same id
  follow: "",       // the call that the view keeps up with as it grows, until the learner scrolls or turns to another board
  unseen: "",       // the call whose writing they haven't had in view yet
  byHand: false,    // they have scrolled away from what was written last on the board on show
  scrolledAt: -Infinity, // when they last did
  waiting: false,   // a session's history is being read, and its boards go up when it is all there
  check: null,      // the row with the Check button (boardwork.js)
  lit: null,        // what the tutor points at (boardview.js)
  big: false, typing: false, // the board has the window to itself: enlarged, or while a phone's keyboard is open (see showPanes)
};

// [{ id, title, parts }], the parts being calls.
function boardsFrom(calls) {
  const boards = [];
  for (const call of calls) {
    const last = boards.at(-1);
    if (!last || call.mode === "replace") boards.push({ id: call.id, title: call.title, parts: [call] });
    else if (call.mode === "change") Object.assign(last, { title: call.title || last.title, parts: [call] });
    else Object.assign(last, { title: last.title || call.title, parts: [...last.parts, call] }); // (it keeps the name they know it by)
  }
  return boards;
}

function makeBoards() {
  state.boards = wb.boards = boardsFrom(wb.calls);
  const at = state.boards.findIndex((b) => b.id === wb.shown);
  state.boardIdx = at >= 0 ? at : state.boards.length - 1;
}

// session.js sets an empty list for a new session, and for one that is opened again.
function startBoards() {
  if (state.boards === wb.boards) return;
  Object.assign(wb, { calls: [], boards: state.boards, shown: "", parts: [], follow: "", unseen: "", byHand: false, lit: null });
  wb.tops.clear();
  $("#board").replaceChildren();
}

// ev: { id, title, html, mode }, from the reply on its way or out of a session's history. draft: it is still being written,
// and this is it so far.
function addBoard(ev, draft = false) {
  startBoards();
  let call = ev.id && wb.calls.find((c) => c.id === ev.id);
  if (call && !call.draft) return; // sent again after a lost connection
  const first = !call, arriving = state.busy, away = lookingElsewhere(); // (a session's history comes when nothing is asked)
  if (first) call = { id: ev.id || newId(), turn: state.turn, filled: {}, sent: {}, picks: {} };
  Object.assign(call, { mode: ev.mode || "replace", title: (ev.title || "").trim(), html: ev.html, draft, fresh: arriving });
  if (!draft) finishCall(call);
  else if (first) wb.calls.push(call);
  makeBoards();
  if (!arriving) { putBoardsBack(); return; }
  if (first && state.boards.at(-1).parts.includes(call)) { // (else it is for the board before one that is being written already)
    unmarkBoard((c) => c.turn !== state.turn);
    wb.unseen = call.id;
    wb.follow = away ? "" : call.id;
  }
  if (wb.follow === call.id) state.boardIdx = state.boards.length - 1;
  renderBoard();
  if (wb.follow === call.id) keepInView(call);
  showUnseen();
  if (!draft) tellBoard(boardNews(call));
}

// The calls of a reply are carried out one after the other, once it is all written. So those whose drafts came before this one's
// have failed; and one without drafts (a change has none) goes before those that are still drafts.
function finishCall(call) {
  const at = wb.calls.indexOf(call), rest = wb.calls.filter((c, i) => c !== call && (!c.draft || i > at));
  const waiting = rest.findIndex((c) => c.draft), before = waiting < 0 ? rest : rest.slice(0, waiting);
  if (call.mode === "change") carryOver(boardsFrom(before).at(-1)?.parts || [], call);
  wb.calls = [...before, call, ...rest.slice(before.length)];
}

// The reply is over: whatever was still only a draft never got finished.
function dropDrafts() {
  removeParts((p) => p.draft);
  unmarkBoard((c) => c.turn !== state.turn); // a whole reply has come since
}

function removeParts(gone) {
  startBoards();
  if (!wb.calls.some(gone)) return;
  wb.calls = wb.calls.filter((c) => !gone(c));
  makeBoards();
  renderBoard();
}

// The server's HTML, to look things up in or to put on the page. It is built from escaped text only: any HTML in what the tutor
// wrote arrives as plain characters, links lead only to ordinary web pages, and pictures from elsewhere are left out.
function boardSheet(html) {
  const t = document.createElement("template");
  t.innerHTML = html;
  return t.content;
}

// A change draws the board anew and numbers its boxes anew, so what the learner has put on it goes along. (data-was is the number
// a box had.) Where the change is about the box itself and its answer has been given, it is asked again, and starts empty.
function carryOver(parts, call) {
  const filled = {}, sent = {}, named = {}, picked = {};
  for (const part of parts) {
    Object.assign(filled, part.filled);
    Object.assign(sent, part.sent);
    const sheet = boardSheet(part.html);
    for (const f of sheet.querySelectorAll("[data-box]")) named[f.name] = f.dataset.box;
    for (const q of sheet.querySelectorAll(".choices")) picked[q.textContent] = part.picks[q.dataset.key];
  }
  const sheet = boardSheet(call.html);
  call.moved = {}; // the number each box has now, by the one it had
  for (const f of sheet.querySelectorAll("[data-box]")) {
    const n = f.dataset.box, was = f.dataset.was || named[f.name];
    if (!was) continue;
    call.moved[was] = n;
    if (sent[was] && sent[was] === filled[was] && (!f.dataset.was || f.closest("[data-new]"))) continue;
    if (was in filled) call.filled[n] = filled[was];
    if (was in sent) call.sent[n] = sent[was];
  }
  for (const q of sheet.querySelectorAll(".choices")) {
    if (picked[q.textContent]) call.picks[q.dataset.key] = picked[q.textContent];
  }
}

// How the boards were left, for when the page is opened again: the one on show, how far down it, and what was typed but not sent.
function keepBoards() {
  if (!sessionOpen() || state.moved || !wb.shown) return;
  const typed = Object.fromEntries(state.boards.flatMap((b) => b.parts).filter(unsent).map((c) => [c.id, c.filled]));
  keep(BOARD_LEFT, { session: state.sessionId, last: wb.calls.at(-1).id, shown: wb.shown, top: wb.tops.get(wb.shown) || 0, typed });
}

// The boards of a session's history go up once they are all there: as this browser left them, or, if more has been written since,
// with that in view. An earlier session is read from its first board.
function putBoardsBack() {
  if (wb.waiting) return;
  wb.waiting = true;
  queueMicrotask(() => {
    wb.waiting = false;
    const live = sessionOpen(), last = wb.calls.at(-1), left = kept(BOARD_LEFT), mine = live && left?.session === state.sessionId;
    if (mine) for (const call of wb.calls) Object.assign(call.filled, left.typed?.[call.id]);
    const at = mine && left.last === last.id ? state.boards.findIndex((b) => b.id === left.shown) : -1;
    if (at >= 0) wb.tops.set(left.shown, left.top);
    else if (live) wb.follow = last.id;
    state.boardIdx = at >= 0 ? at : live ? state.boards.length - 1 : 0;
    renderBoard();
    keepUp();
  });
}

// ---------------------------------------------------------------------------
// Drawing the board on show
// ---------------------------------------------------------------------------

const calm = matchMedia("(prefers-reduced-motion: reduce)");
const ARRIVE = [{ opacity: 0, transform: "translateY(4px)" }, { opacity: 1, transform: "none" }];

function renderBoard() {
  startBoards();
  const box = $("#board"), board = state.boards[state.boardIdx], turned = (board?.id || "") !== wb.shown;
  if (turned && box.clientHeight) wb.tops.set(wb.shown, box.scrollTop);
  wb.shown = board?.id || "";
  if (board) {
    const hold = turned ? null : holdPlace();
    const leaving = turned ? [] : wb.parts.filter((c) => !board.parts.includes(c)), spare = leaving.flatMap((c) => c.pieces);
    for (const call of board.parts) drawPart(call, leaving, spare);
    for (const call of leaving) call.node = null;
    for (const p of spare) p.node.remove();
    const nodes = board.parts.map((c) => c.node), sheet = wb.sheet;
    if (!sheet.isConnected) box.replaceChildren(sheet);
    for (const n of [...sheet.children]) if (!nodes.includes(n)) n.remove();
    nodes.forEach((n, i) => { if (sheet.children[i] !== n) sheet.insertBefore(n, sheet.children[i] || null); });
    wb.parts = board.parts;
    syncBoard();
    hold?.();
    if (turned) {
      Object.assign(wb, { byHand: false, scrolledAt: -Infinity });
      box.scrollTop = wb.tops.get(board.id) || 0;
    }
  } else {
    box.replaceChildren(el("p", { class: "muted" }, state.ended ? "Nothing was written on it." : BOARD_EMPTY));
    wb.parts = [];
    enlargeBoard(false);
  }
  wb.typing &&= !!boxInFocus(); // (a box that is gone doesn't say that it was left)
  renderBoardNav();
  showPanes();
  showUnseen();
}

// Puts a call's HTML on the page piece by piece: a paragraph, a table, a drawing. Pieces are compared as the server wrote them,
// and one that is the same stays where it is, with what was typed, opened or put in order in it. So a board being written doesn't
// blink. A change goes on from the parts it replaces: their node (leaving) and their pieces (spare).
function drawPart(call, leaving, spare) {
  let had = call.pieces, at = 0;
  if (!call.node) {
    const from = leaving.find((c) => c.node);
    call.node = from?.node || el("div", { class: "board-part" });
    if (from) from.node = null;
    call.node.dataset.part = call.id;
    had = spare;
  } else if (call.drawn === call.html) return;
  call.drawn = call.html;
  const held = had.length, arrived = [];
  call.pieces = [...boardSheet(call.html).children].map((node, i) => {
    const marked = [node, ...node.querySelectorAll("*")].filter((n) => n.hasAttribute("data-new"));
    for (const n of marked) n.removeAttribute("data-new");
    for (const n of node.querySelectorAll("[data-was]")) n.removeAttribute("data-was");
    // (a board written out again was on the page as a draft before it was known what is new in it)
    const again = call.fresh && call.mode === "replace" && marked.length > 0;
    const source = node.outerHTML, same = again ? -1 : had.findIndex((p, j) => j >= at && p.source === source);
    if (same >= 0) {
      at = same;
      return had.splice(same, 1)[0];
    }
    if (call.fresh) for (const n of marked) n.setAttribute("data-new", "");
    if (call.fresh && call.mode !== "change" && i >= held) arrived.push(node);
    return { node, source };
  });
  if (had !== spare) for (const p of had) p.node.remove();
  let next = null;
  for (const { node } of [...call.pieces].reverse()) {
    if (node.parentNode !== call.node || node.nextSibling !== next) call.node.insertBefore(node, next);
    next = node;
  }
  if (!calm.matches) for (const node of arrived) node.animate(ARRIVE, 180);
}

// Keeps what the learner is reading where it is, and them in the box they are typing in, while the board is drawn again or gets
// another size. Returns what to do afterwards.
function holdPlace() {
  const box = $("#board"), parts = wb.parts, pieces = () => wb.parts.flatMap((c) => c.pieces.map((p) => p.node));
  const top = (n) => n.getBoundingClientRect().top - box.getBoundingClientRect().top;
  const before = pieces(), at = before.findIndex((n) => top(n) + n.offsetHeight > 0), was = at < 0 ? 0 : top(before[at]);
  const field = boxInFocus(), caret = field && [field.selectionStart, field.selectionEnd];
  return () => {
    const now = before[at]?.isConnected ? before[at] : pieces()[at];
    if (now && box.scrollTop && Math.abs(top(now) - was) > 1) box.scrollTop += top(now) - was;
    if (!field || field === document.activeElement) return;
    const moved = !parts.includes(wb.parts[0]) && wb.parts[0]?.moved, n = moved ? moved[field.dataset.box] : field.dataset.box;
    const again = field.isConnected ? field : n && box.querySelector(`[data-box="${n}"]`);
    again?.focus({ preventScroll: true });
    again?.setSelectionRange?.(...caret);
  };
}

function renderBoardNav() {
  const n = state.boards.length, i = state.boardIdx, [prev, next] = [$("#boardPrev"), $("#boardNext")], at = document.activeElement;
  $("#boardTitle").textContent = n ? boardName(state.boards[i]) : "Whiteboard";
  $("#boardListBtn").disabled = !n;
  $("#boardPos").textContent = n > 1 ? `${i + 1}/${n}` : "";
  prev.disabled = i <= 0;
  next.disabled = i >= n - 1;
  if (at === prev && prev.disabled) next.focus(); // at the first and the last board the keyboard isn't left with nothing
  if (at === next && next.disabled) prev.focus();
  for (const b of [prev, next]) b.classList.toggle("hidden", n < 2);
  $("#boardBig").classList.toggle("hidden", !n);
  $("#boardRules").classList.toggle("hidden", !hasRules());
}

// What to call a board: its title, or else its first heading or first words.
function boardName(board) {
  if (board.title) return board.title;
  const sheet = boardSheet(board.parts[0].html), first = sheet.querySelector("h1, h2, h3, h4, h5, h6, .viz-h, .ch-q, p");
  return boardText(first || sheet, 48) || `Board ${state.boards.indexOf(board) + 1}`;
}

function boardText(node, most = Infinity) {
  const copy = node.cloneNode(true);
  for (const box of copy.querySelectorAll("[data-box]")) box.replaceWith("…"); // (and not all there is to pick from)
  const words = copy.textContent.replace(/\s+/g, " ").trim();
  return words.length > most ? `${words.slice(0, most).replace(/\s\S*$/, "")}…` : words;
}

// ---------------------------------------------------------------------------
// Keeping what is new in view, without taking away what the learner is looking at
// ---------------------------------------------------------------------------

// Whether they are busy with something other than the end of the last board, and mustn't lose their place.
const lookingElsewhere = () => state.boardIdx < state.boards.length - 1 || wb.byHand || !!boxInFocus() || !!$("#board .held");

// Whether the end of the board on show is in view, or the beginning of the last thing on it.
function endInView() {
  const box = $("#board"), from = wb.parts.at(-1).pieces.at(-1)?.node.getBoundingClientRect().top - box.getBoundingClientRect().top;
  return box.scrollHeight - box.scrollTop - box.clientHeight <= 48 || (from > -24 && from < box.clientHeight - 24);
}

// Scrolls as little as it takes to have all of this in view, or as much of it as fits, from its start.
function bringIntoView(first, last = first) {
  const box = $("#board"), top = box.getBoundingClientRect().top - box.scrollTop, gap = 8;
  const under = wb.check.getBoundingClientRect().height; // (it covers the foot, or is nowhere)
  const start = first.getBoundingClientRect().top - top - gap, end = last.getBoundingClientRect().bottom - top + gap + under;
  const to = Math.max(0, Math.min(start, Math.max(box.scrollTop, end - box.clientHeight)));
  const far = Math.abs(to - box.scrollTop);
  if (far <= 1) return;
  wb.scrolledAt = -Infinity; // (this isn't them)
  box.scrollTo({ top: to, behavior: calm.matches || far > box.clientHeight ? "auto" : "smooth" }); // (a long slide is only a blur)
}

// Where the writing of a call is: the part it added, the places it changed (none, if it only took something away; also on a
// board that was written out again), or its board.
function writingOf(call) {
  const marked = [...call.node.querySelectorAll("[data-new]")].filter((n) => n.getClientRects().length);
  return call.mode === "change" || (call.mode === "replace" && marked.length) ? marked : [call.node];
}

function keepInView(call) {
  const news = writingOf(call); // (a wholly new board opens at its top; and out of sight, see wireBoard)
  if (news.length && (call.mode !== "replace" || news[0] !== call.node) && $("#board").clientHeight) bringIntoView(news[0], news.at(-1));
}

function keepUp() {
  const call = wb.parts.find((c) => c.id === wb.follow);
  if (call) keepInView(call);
}

// Tells of what the learner hasn't had in view, until they have.
function showUnseen() {
  const box = $("#board"), call = wb.calls.find((c) => c.id === wb.unseen), visible = box.clientHeight > 0;
  if (!call) wb.unseen = "";
  else if (visible && wb.parts.includes(call)) {
    const first = writingOf(call)[0], from = first && first.getBoundingClientRect().top - box.getBoundingClientRect().top;
    if (!first || (from > -24 && from < box.clientHeight - 24)) wb.unseen = "";
  }
  $("#boardNew").classList.toggle("hidden", !wb.unseen || !visible);
  $("#boardPanes .news").classList.toggle("hidden", !wb.unseen || visible);
}

function turnToBoard(i) {
  if (!state.boards[i]) return;
  showBoardList(false);
  state.boardIdx = i;
  wb.byHand = false;
  wb.follow = state.boards[i].parts.some((c) => c.id === wb.unseen) ? wb.unseen : ""; // (it may still be being written)
  renderBoard();
  keepUp();
  keepBoards();
  tellBoard(`${boardName(state.boards[i])}, board ${i + 1} of ${state.boards.length}`);
}

// What is new stays marked until the next thing happens: more from the tutor, or an answer on the board.
function unmarkBoard(which = () => true) {
  for (const call of wb.calls) {
    if (!call.fresh || !which(call)) continue;
    call.fresh = false;
    call.node?.classList.remove("fresh");
    for (const n of call.node?.querySelectorAll("[data-new]") || []) n.removeAttribute("data-new");
  }
}

// One short sentence for a screen reader.
const tellBoard = (text) => { $("#boardNews").textContent = text; };

function boardNews(call) {
  const sheet = boardSheet(call.html);
  if (call.mode === "replace" && !sheet.querySelector("[data-new]")) {
    return `New board: ${boardName(state.boards.find((b) => b.parts.includes(call)))}`;
  }
  if (call.mode === "append") return `Added to the board: ${boardText(sheet, 100)}`;
  const changed = [...sheet.querySelectorAll("[data-new]")].map((n) => boardText(n, 60)).filter(Boolean).slice(0, 3);
  return `The board has changed${changed.length ? `: ${changed.join("; ")}` : ""}`;
}

function wireBoard() {
  const box = $("#board");
  wireBoardWork();
  wireBoardView();
  renderBoard();
  $("#boardPrev").addEventListener("click", () => turnToBoard(state.boardIdx - 1));
  $("#boardNext").addEventListener("click", () => turnToBoard(state.boardIdx + 1));
  $("#boardNew").addEventListener("click",
    () => turnToBoard(state.boards.findIndex((b) => b.parts.some((c) => c.id === wb.unseen))));

  // The view keeps up with what is written until the learner scrolls: with the wheel, a finger, a key or the scroll bar. The
  // scrolling that follows within a second is theirs too, and so on, for as long as a flick rolls out.
  const byThem = () => { wb.scrolledAt = performance.now(); };
  for (const type of ["wheel", "touchmove"]) box.addEventListener(type, byThem, { passive: true });
  box.addEventListener("keydown", (e) => { if (/^(Page|Arrow|Home|End| )/.test(e.key) && !isTyping(e)) byThem(); });
  box.addEventListener("pointerdown", (e) => { if (e.target === box) byThem(); });
  let resting = 0;
  box.addEventListener("scroll", () => {
    if (box.clientHeight) wb.tops.set(wb.shown, box.scrollTop);
    if (performance.now() - wb.scrolledAt < 1000) {
      byThem();
      wb.follow = "";
      wb.byHand = wb.parts.length > 0 && !endInView();
    }
    showUnseen();
    clearTimeout(resting);
    resting = setTimeout(keepBoards, 300);
  });
  window.addEventListener("pagehide", keepBoards);

  // Back in sight (another tab was open, or a phone showed only the talk): where it was, or at what has been written since.
  let visible = false;
  new ResizeObserver(() => {
    const now = box.clientHeight > 0;
    if (now && !visible) box.scrollTop = wb.tops.get(wb.shown) || 0;
    visible = now;
    if (boxInFocus()) boxInFocus().scrollIntoView({ block: "nearest" }); // a phone's keyboard has opened
    else keepUp();
    showUnseen();
  }).observe(box);
}
