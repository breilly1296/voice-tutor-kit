"use strict";

// ---------------------------------------------------------------------------
// Questions on the whiteboard: choices to tap, boxes to fill in, steps to put in order. What the learner puts there goes to the
// tutor as an ordinary message, which says it in words; after a reload it comes back out of the conversation (recallPick).
// ---------------------------------------------------------------------------

const asks = (call) => !call.draft && /<(?:input|select) class="blank"|<button type="button" class="choice"/.test(call.html);
const answered = (call) => Object.keys(call.sent).length + Object.keys(call.picks).length > 0;
const unsent = (call) => Object.entries(call.filled).some(([n, value]) => value.trim() !== (call.sent[n] || ""));

const boxesOf = (part) => [...part.querySelectorAll("[data-box]")];
const typedIn = (part) => boxesOf(part).filter((f) => !f.closest(".od"));
const boxInFocus = () => (document.activeElement?.matches("#board [data-box]") ? document.activeElement : null);

// The newest question: it can be answered until it has been and there is a newer board. Older ones can be looked back at.
function newestQuestion() {
  const call = state.boards.flatMap((b) => b.parts).findLast(asks);
  return call && (state.boards.at(-1).parts.includes(call) || !answered(call)) ? call : undefined;
}
const canAnswer = () => sessionOpen() && !state.moved;
const openQuestion = () => (canAnswer() ? newestQuestion() : undefined);

// Open besides it: what they have begun to fill in, until the tutor has been told; and what they are typing in as a new board comes.
const isOpen = (call, open) => call === open || (canAnswer() && (unsent(call) || !!call.node?.contains(boxInFocus())));

// What can be pressed, typed in and moved goes by which question is open. What was answered stays to be seen. And on the board with
// the open question a box that is still empty can be filled in, whatever has been added below it.
function syncBoard() {
  const open = openQuestion(), asking = [];
  for (const call of wb.parts) {
    const on = isOpen(call, open), fields = typedIn(call.node);
    call.node.classList.toggle("writing", call.draft);
    call.node.classList.toggle("fresh", call.fresh && call.mode === "append");
    for (const c of call.node.querySelectorAll("button.choice")) {
      const picked = c.dataset.choice === call.picks[c.closest(".choices").dataset.key];
      c.classList.toggle("picked", picked);
      c.setAttribute("aria-pressed", String(picked));
      c.disabled = !on;
    }
    for (const list of call.node.querySelectorAll(".od")) syncOrder(list, call, on);
    fields.forEach((f, i) => {
      const value = call.filled[f.dataset.box] || "";
      if (f.value !== value) f.value = value;
      f.disabled = !on && !(wb.parts.includes(open) && !call.sent[f.dataset.box]);
      f.enterKeyHint = i < fields.length - 1 ? "next" : "send";
      if (f.nodeName === "INPUT" && wantsNumber(f)) f.inputMode = "decimal";
    });
    if (on && call.node.querySelector("[data-box]")) asking.push(call);
  }
  syncCheck(asking);
}

// Where an amount belongs a phone opens its number pad. Anywhere else the answer may be a word.
function wantsNumber(field) {
  const box = field.parentElement;
  return !!field.closest(".num, .ta-row > .a, .ta-bal, .ch-v, .ch-h")
    || /[$£€¥]\s*$/.test(box.previousSibling?.textContent || "") || /^\s*%/.test(box.nextSibling?.textContent || "");
}

// The row with the Check button comes after all that is on the board, and says how far the answers are.
function syncCheck(calls) {
  const [button, say] = wb.check.children;
  if (!calls.length) { wb.check.remove(); return; }
  if (!wb.check.isConnected) $("#board").append(wb.check);
  const typed = calls.flatMap((c) => typedIn(c.node)), filled = typed.filter((f) => f.value.trim()).length;
  const changed = calls.some(unsent);
  const all = !changed && calls.every((c) => boxesOf(c.node).every((f) => f.dataset.box in c.sent));
  button.classList.toggle("hidden", all);
  say.textContent = all ? "Sent. You can still change an answer."
    : changed && calls.some(answered) ? "Changed since you sent it"
    : typed.length ? (typed.length > 1 ? `${filled} of ${typed.length} filled in` : "")
    : touchScreen() ? "Drag a line by its letter, or use the arrows." : "Drag the lines into order, or use the arrows.";
}

// ---------------------------------------------------------------------------
// Telling the tutor
// ---------------------------------------------------------------------------

// Answers for the learner, along with whatever they were saying as they pressed (it would follow as a message of its own, and be
// answered separately). taken: notes the answer, once it is on its way.
function answerFromBoard(words, calls, taken) {
  // They have seen the reply that asks this, so it isn't taken back as one to half a sentence (see goOn).
  if (calls.some((c) => state.turn?.boards.has(c.id))) state.turn.heard = true;
  const said = onlyFiller(heardSoFar()) ? "" : heardSoFar();
  if (!sendMessage(`${words} ${said}`.trim(), { via: "board" })) return;
  if (said) { clearHeard(); closeRecognition("abort", true); }
  taken();
  unmarkBoard();
  wb.byHand = false; // what comes back should be seen
  boxInFocus()?.blur(); // Space and M talk again, and a phone puts its keyboard away
  syncBoard();
  keepBoards();
  tellBoard("Sent to the tutor.");
}

const inQuotes = (text) => `“${text.replace(/[“”]/g, '"')}”`;

// Which board a question is on, if there is a newer one by now.
function olderBoard(call) {
  const board = state.boards.find((b) => b.parts.includes(call));
  return board === state.boards.at(-1) ? "" : inQuotes(boardName(board));
}

// The wording goes too: the letters on the board may not be the ones on the learner's own platform.
const choiceWords = (button) => (button.querySelector(".ch-t")?.textContent || "").trim().replace(/[.\s]+$/, "");

function pickChoice(button) {
  const call = wb.parts.find((c) => c.node.contains(button));
  const key = button.closest(".choices").dataset.key, letter = button.dataset.choice, open = openQuestion();
  if (button.disabled || !isOpen(call, open) || call.picks[key] === letter) return; // (a double tap is one answer)
  const words = choiceWords(button), older = olderBoard(call), was = call.picks[key];
  const picked = `${older ? `For ${older}: ` : ""}I'll go with ${letter}${words ? `: ${words}` : ""}${was ? `, not ${was}` : ""}.`;
  const tell = untold(wb.parts.filter((c) => isOpen(c, open)), false); // what they have written on this board goes along
  answerFromBoard(tell.length ? `${picked} ${boxesInWords(tell)}` : picked, [call], () => {
    call.picks[key] = letter;
    markTold(tell);
  });
}

// What stands in a box now: for a step to put in order its place, counted from 1.
const placeOf = (line) => String([...line.parentElement.children].indexOf(line) + 1);
const standsIn = (field) => (field.closest(".od-l") ? placeOf(field.closest(".od-l")) : field.value.trim());

// What stands in the boxes of these calls and the tutor hasn't been told yet. all: Check was pressed, so what is empty is told
// too, and steps nobody has moved count as they stand.
function untold(calls, all) {
  const tell = [];
  for (const call of calls) {
    for (const f of boxesOf(call.node)) {
      const list = f.closest(".od"), n = f.dataset.box, value = standsIn(f);
      if (!all && (list ? !(n in call.filled) : !value)) continue;
      // (An order is told as a whole: half of one says little.)
      if ((list ? boxesOf(list) : [f]).every((g) => standsIn(g) === call.sent[g.dataset.box])) continue;
      tell.push({ call, n, label: f.name, value });
    }
  }
  return tell;
}

// The same in words, such as "On the board: box 2 (Cash, debit) = 11,760; box 3 = left empty."
function boxesInWords(tell) {
  const older = olderBoard(tell.at(-1).call), said = tell.map((b) =>
    `box ${b.n}${b.label ? ` (${b.label})` : ""} = ${b.value ? asTold(b.value) : "left empty"}`);
  return `On the ${older ? `earlier board ${older}` : "board"}: ${said.join("; ")}.`;
}

function markTold(tell) {
  for (const { call, n, value } of tell) call.sent[n] = call.filled[n] = value;
}

function sendBoxes(all) {
  const open = openQuestion(), calls = wb.parts.filter((c) => isOpen(c, open)), tell = untold(calls, all);
  if (calls.length && !calls.some(answered) && !tell.some((b) => b.value)) {
    const first = "Fill in a box first.";
    wb.check.lastElementChild.textContent = first;
    tellBoard(first);
    calls.flatMap((c) => typedIn(c.node)).find((f) => !f.value.trim())?.focus();
    return;
  }
  if (tell.length) answerFromBoard(boxesInWords(tell), calls, () => markTold(tell));
}

// Somebody who writes in a box and talks on may never press Check: what stands there goes along with the next thing they say,
// also from a board before the last. Returns it in words, noted as told.
function tellAlong() {
  const open = openQuestion(), written = (b) => untold(b.parts.filter((c) => c.node && isOpen(c, open)), false);
  const tell = state.boards.map(written).findLast((boxes) => boxes.length);
  if (!tell) return "";
  markTold(tell);
  syncBoard();
  keepBoards();
  return boxesInWords(tell);
}

// An answer that could be taken for more than one, or for an empty box, goes in quotation marks.
const asTold = (value) => (/;|[.!?](?:\s|$)|[“”]|^left empty$/i.test(value) ? inQuotes(value) : value);
// The answers in what was told: { n, value }. A box is found by the name it has on the board: one may be called f(g(2)) = f(4), and
// the tutor may have put more above it, still writing, while the answer was on its way. known: this board has a box of that name.
function answersIn(told, board) {
  const boxes = board.parts.flatMap((c) => boxesOf(boardSheet(c.html))), called = (n, f) => n + (f.name && ` (${f.name})`);
  const plain = (text) => text.replace(/[\\^$.*+?()[\]{}|]/g, "\\$&");
  const names = [...boxes.map((f) => plain(called(f.dataset.box, f))), ...boxes.map((f) => `\\d+${plain(called("", f))}`),
    "\\d+(?: \\(.*?\\))?"].join("|");
  const each = new RegExp(`box (${names}) = (?:“([^”]*)”|(.*?))(?=; box \\d|\\.(?:\\s|$))`, "g");
  return [...told.matchAll(each)].map(([, box, quoted, bare]) => {
    const n = String(parseInt(box)), named = boxes.filter((f) => called(n, f) === box).map((f) => f.dataset.box);
    const value = quoted ?? (bare === "left empty" ? "" : bare);
    return { n: named.includes(n) ? n : named.at(-1) || n, value, known: named.length > 0 };
  });
}

// (A box may be called P(A | B) = 45 / 50: its name ends with the bracket that closes the first.)
const TOLD = /box (\d+)(?: \((?:[^()]|\([^()]*\))*\)| \(.*?\))? = (?:“([^”]*)”|(.*?))(?=; box \d|\.(?:\s|$))/g;
// All that tellAlong has put before what they said.
const TOLD_ALONG = new RegExp(`\\bOn the (?:earlier board “[^”]*”|board): ${TOLD.source}(?:; ${TOLD.source})*\\.\\s*`, "g");

// text: what they said to the tutor, out of a session's history. An answer on the board in it is put back there. gone: it has been
// thrown away (see dropTurns), so what they put there is still to be told.
function recallPick(text, gone = false) {
  const told = /\bOn the (?:earlier board “[^”]*”|board): (box \d.*)/s.exec(text)?.[1] || "";
  const picks = text.split(/\bI'll go with (?=[A-Z]\b)/).slice(1), open = newestQuestion();
  const older = /\b(?:On the earlier board|For) (“[^”]*”): /.exec(text)?.[1];
  const listsOn = (b) => b.parts.filter(asks).flatMap((call) =>
    [...boardSheet(call.html).querySelectorAll(".choices")].map((q) => ({ q, picks: call.picks })));
  const wordsOf = ({ q }, pick) => { const c = q.querySelector(`[data-choice="${pick[0]}"]`); return c && choiceWords(c); };
  // A newer board that was on its way as they answered comes before the answer. So it is for the last board that has all of it.
  const hasAll = (b) => answersIn(told, b).every((a) => a.known)
    && picks.every((pick) => listsOn(b).some((list) => pick.startsWith(`${pick[0]}: ${wordsOf(list, pick)}`)));
  const board = older ? state.boards.slice(0, -1).findLast((b) => b.parts.some(asks) && inQuotes(boardName(b)) === older)
    : ((told || picks.length) && state.boards.findLast(hasAll)) || state.boards.find((b) => b.parts.includes(open));
  if (!board) return;
  for (const { n, value } of answersIn(told, board)) {
    const call = board.parts.findLast((c) => c.html.includes(`data-box="${n}"`));
    if (call && gone) delete call.sent[n];
    else if (call) call.sent[n] = call.filled[n] = value;
  }
  // (One message may hold several: two questions answered in one go, or a slip and what was meant.)
  for (const pick of picks) {
    const asked = listsOn(board).filter((list) => wordsOf(list, pick) !== null);
    const said = asked.findLast((list) => pick.includes(wordsOf(list, pick)));
    const meant = said || (pick[1] !== ":" && asked.at(-1)); // (tapped, it has its words: a B of other words isn't it)
    if (meant && gone) delete meant.picks[meant.q.dataset.key];
    else if (meant) meant.picks[meant.q.dataset.key] = pick[0];
  }
}

// ---------------------------------------------------------------------------
// Steps to put in order: a line is moved with its arrows, or dragged. The list box the server gives each line stays out of sight:
// where a line stands is its number.
// ---------------------------------------------------------------------------

function syncOrder(list, call, open) {
  const lines = [...list.children], place = (line) => Number(call.filled[boxesOf(line)[0].dataset.box]) || 0;
  const sorted = [...lines].sort((a, b) => place(a) - place(b));
  if (sorted.some((line, i) => line !== lines[i])) list.append(...sorted);
  list.classList.toggle("open", open);
  sorted.forEach((line, i) => {
    if (!line.querySelector(".od-move")) {
      const step = line.children[1].textContent;
      line.append(...[["up", "↑"], ["down", "↓"]].map(([way, sign]) => el("button",
        { type: "button", class: "ghost small icon od-move", "data-way": way, "aria-label": `Move ${way}: ${step}` }, sign)));
    }
    const [up, down] = line.querySelectorAll(".od-move");
    up.setAttribute("aria-disabled", String(!i)); // (not disabled, which would take the focus off it when the line gets there)
    down.setAttribute("aria-disabled", String(i === sorted.length - 1));
  });
}

// The other line moves, not this one: a line that is moved in the page loses the focus, and the finger that holds it.
function moveLine(line, way) {
  const other = way === "up" ? line.previousElementSibling : line.nextElementSibling;
  if (!other) return;
  if (way === "up") line.after(other); else line.before(other);
  const call = wb.parts.find((c) => c.node.contains(line)), all = [...line.parentElement.children];
  for (const l of all) call.filled[boxesOf(l)[0].dataset.box] = placeOf(l);
  syncBoard();
  keepBoards();
  tellBoard(`${line.children[1].textContent}: now ${placeOf(line)} of ${all.length}`);
}

// With a mouse a line is dragged anywhere on it. With a finger by its letter: elsewhere the finger scrolls the board.
function dragLine(e) {
  const line = e.target.closest(".od.open > .od-l");
  if (!line || e.button || e.target.closest("button") || (e.pointerType !== "mouse" && !e.target.closest(".ch-l"))) return;
  e.preventDefault();
  const box = $("#board"), size = line.getBoundingClientRect().height / line.offsetHeight; // (an enlarged board has bigger pixels)
  const middle = (n) => { const r = n.getBoundingClientRect(); return r.top + r.height / 2; };
  let y = e.clientY, from = y, frame = 0;
  const follow = () => { line.style.transform = `translateY(${(y - from) / size}px)`; };
  const step = () => {
    if (!line.isConnected) { drop(); return; } // the tutor has changed the board
    const edge = box.getBoundingClientRect(), was = box.scrollTop;
    box.scrollTop += y < edge.top + 32 ? -6 : y > edge.bottom - 32 ? 6 : 0;
    from -= box.scrollTop - was;
    follow();
    const { previousElementSibling: up, nextElementSibling: down } = line, top = line.getBoundingClientRect().top;
    if (up && middle(line) < middle(up)) moveLine(line, "up");
    else if (down && middle(line) > middle(down)) moveLine(line, "down");
    from += line.getBoundingClientRect().top - top; // its place in the list is another one now, and it stays under the pointer
    follow();
    frame = requestAnimationFrame(step);
  };
  const move = (ev) => { y = ev.clientY; };
  const drop = () => {
    cancelAnimationFrame(frame);
    line.classList.remove("held");
    line.style.transform = "";
    line.removeEventListener("pointermove", move);
    line.removeEventListener("lostpointercapture", drop);
  };
  line.classList.add("held");
  line.addEventListener("pointermove", move);
  line.addEventListener("lostpointercapture", drop); // (let go of, or taken away by the browser)
  line.setPointerCapture(e.pointerId);
  step();
}

function wireBoardWork() {
  const box = $("#board");
  const button = el("button", { type: "button", class: "primary", onclick: () => sendBoxes(true) }, "Check");
  wb.check = el("div", { class: "board-check" }, button, el("span", { class: "muted small" }));

  // (Choices of a question already answered are shown, not buttons: tapping them does nothing.)
  box.addEventListener("click", (e) => {
    const choice = e.target.closest("button.choice"), arrow = e.target.closest(".od-move");
    if (choice) pickChoice(choice);
    else if (arrow) moveLine(arrow.closest(".od-l"), arrow.dataset.way);
  });
  box.addEventListener("input", (e) => {
    const n = e.target.dataset.box, call = n && wb.parts.find((c) => c.node.contains(e.target));
    if (!call) return;
    call.filled[n] = e.target.value;
    typedAt = performance.now();
    syncBoard();
    keepBoards();
  });
  // Enter goes on to the next box, as Tab does, and in the last one sends.
  box.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.isComposing || !e.target.matches("[data-box]")) return;
    e.preventDefault();
    const boxes = wb.parts.flatMap((c) => typedIn(c.node)).filter((f) => !f.disabled), next = boxes[boxes.indexOf(e.target) + 1];
    if (!next) { sendBoxes(false); return; }
    next.focus();
    next.select?.();
  });
  box.addEventListener("pointerdown", dragLine);

  // While a phone's keyboard is open the board gets what is left of the window. It keeps that for a moment longer: otherwise the
  // Check button would move away from under the finger that is on it.
  let leaving = 0;
  box.addEventListener("focusin", (e) => {
    if (!e.target.matches("input[data-box]") || !touchScreen() || innerWidth > 900) return;
    clearTimeout(leaving);
    wb.typing = true;
    showPanes();
  });
  box.addEventListener("focusout", () => {
    clearTimeout(leaving);
    leaving = setTimeout(() => {
      if (boxInFocus()) return;
      wb.typing = false;
      showPanes();
      syncBoard(); // the question they were typing in may be closed by now
    }, 400);
  });
  // The session is over, or carried on elsewhere: nothing on the board can be answered any more. (Or it is back here.)
  new MutationObserver(syncBoard).observe($("#view-session"), { attributeFilter: ["data-stage"] });
}
