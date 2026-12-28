"use strict";

// ---------------------------------------------------------------------------
// Pointing at what the tutor is talking about, on the board on show
// ---------------------------------------------------------------------------

// What can be lit up: a cell, a point, a step, a line. The smallest one that holds the words is.
const BOARD_THINGS = "td, th, tr, li, p, h1, h2, h3, h4, h5, h6, b, strong, em, mark, code, .box, .choice, .ta-row, .ta-name, .ta-bal, "
  + ".tl-t, .tl-say, .fl-t, .tr-q, .tr-leaf, .tr-out, .ch-col, .ch-row, .fm-l, .frac > span, .fm-line, .ps-l, .viz-h, .co-h";
// What counts as a word. (The second one: where an amount has a plain space in it, 11 760, which could as well be two numbers.)
const BOARD_WORD = /\d+(?:[,\u00a0\u2009\u202f]\d{3})*(?:\.\d+)?|[\p{L}\p{M}]+(?:['’][\p{L}\p{M}]+)*/gu;
const BOARD_WORD_SPACED = new RegExp(`\\d{1,3}(?: \\d{3})+(?!\\d)(?:\\.\\d+)?|${BOARD_WORD.source}`, "gu");
// A word as it is compared: in small letters, and an amount the same however it is written ($11,760.00 or 11760).
const sameWord = (w) => (/^\d/.test(w) ? String(Number(w.replace(/[^\d.]/g, "")))
  : w.normalize("NFKC").toLowerCase().replaceAll("’", "'"));

// The words on the board, in order, each with where it stands: in a text, or else as part of a thing. A box goes by its name, a
// column of a chart by the figures it shows when pointed at, and a free-hand drawing, which is an image, by its words and their
// places in it.
function boardWords(pattern) {
  const words = [], unsaid = '.sr-only, [aria-hidden="true"], details:not([open]), .od .box';
  const add = (text, where) => {
    for (const { 0: word, index: from } of text.matchAll(pattern)) {
      words.push({ word: sameWord(word), ...where, from, to: from + word.length });
    }
  };
  const walk = (node) => {
    if (node.nodeType === 3) add(node.data, { text: node });
    else if (node.nodeType !== 1 || node === wb.check || node.matches(unsaid)) return;
    else if (node.dataset.box) add(node.name, { thing: node.parentElement });
    else if (node.dataset.tip) add(node.dataset.tip, { thing: node });
    else if (node.dataset.words) for (const [text, ...spot] of JSON.parse(node.dataset.words)) add(text, { thing: node, spot });
    else if (node.querySelector(":scope > wbr")) add(node.textContent, { thing: node }); // a word that may be broken in two
    else node.childNodes.forEach(walk);
  };
  walk($("#board"));
  return words;
}

// The smallest thing that holds the words from a to b: { thing, size, range or spot }.
function thingOf(a, b) {
  if (a.spot || b.spot) {
    if (a.thing !== b.thing) return null;
    const [left, top] = [0, 1].map((k) => Math.min(a.spot[k], b.spot[k]));
    const [right, bottom] = [0, 1].map((k) => Math.max(a.spot[k] + a.spot[k + 2], b.spot[k] + b.spot[k + 2]));
    return { thing: a.thing, size: 0, spot: [left, top, right - left, bottom - top] };
  }
  const range = new Range();
  range.setStart(a.text || a.thing, a.text ? a.from : 0);
  range.setEnd(b.text || b.thing, b.text ? b.to : b.thing.childNodes.length);
  const at = range.commonAncestorContainer;
  const thing = (at.nodeType === 1 ? at : at.parentElement).closest(`#board :is(${BOARD_THINGS})`);
  if (!thing?.getClientRects().length) return null;
  return { thing, size: thing.textContent.length, range: a.text && b.text ? range : null };
}

// Lights up the smallest thing on the board on show that holds these words, and says whether there is one. "box 2" is the box with
// that number. In a long text, and in one with more lines or a list under it, only the words themselves light up.
function pointAt(words) {
  pointOff();
  const n = /^\s*(?:box\s+|\?\s*)(\d+)\s*$/i.exec(words)?.[1], box = n && $(`#board .box[data-n="${n}"]`);
  // The very words first, and then also with another ending (discount, discounts).
  const same = (a, b) => a === b, longer = (a, b) => b.length > 3 && a.startsWith(b) && !/^\d/.test(b);
  const alike = (a, b) => same(a, b) || longer(a, b) || longer(b, a);
  let best = box ? { thing: box.closest(".od-l") || box } : null;
  for (const [pattern, fits] of [BOARD_WORD, BOARD_WORD_SPACED].flatMap((p) => [[p, same], [p, alike]])) {
    const want = [...(words || "").matchAll(pattern)].map((m) => sameWord(m[0]));
    if (best || !want.length) break;
    const all = boardWords(pattern);
    for (let i = 0; i + want.length <= all.length; i++) {
      const found = want.every((w, k) => fits(w, all[i + k].word)) && thingOf(all[i], all[i + want.length - 1]);
      if (found && (!best || found.size <= best.size)) best = found; // (of two alike the later: it is on what it just wrote)
    }
  }
  if (!best) return false;
  let lit = best.thing;
  if (best.spot) {
    const [left, top, width, height] = best.spot.map((v, k) => (v / 100) * (k % 2 ? lit.offsetHeight : lit.offsetWidth));
    const place = `left:${lit.offsetLeft + left}px;top:${lit.offsetTop + top}px;width:${width}px;height:${height}px`;
    lit.after((lit = el("i", { class: "lit spot", style: place })));
  } else if (best.range && window.Highlight && (best.size > words.length + 60 || lit.querySelector(":scope > :is(br, ul, ol)"))) {
    lit = best.range;
    CSS.highlights.set("pointed", new Highlight(lit));
  } else lit.classList.add("lit");
  wb.lit = lit;
  if (!wb.byHand && !boxInFocus()) bringIntoView(lit);
  return true;
}

function pointOff() {
  window.CSS.highlights?.delete("pointed");
  if (wb.lit?.matches?.(".spot")) wb.lit.remove();
  wb.lit?.classList?.remove("lit");
  wb.lit = null;
}

// ---------------------------------------------------------------------------
// Looking back: the list of boards, the rules collected from them, and paper
// ---------------------------------------------------------------------------

function showBoardList(open) {
  const list = $("#boardList"), button = $("#boardListBtn"), many = state.boards.length;
  if (open === !list.classList.contains("hidden")) return;
  if (!open && list.contains(document.activeElement)) button.focus();
  button.setAttribute("aria-expanded", String(open));
  list.classList.toggle("hidden", !open);
  if (!open) return;
  const question = openQuestion(), then = (work) => () => { showBoardList(false); work(); };
  const items = state.boards.map((board, i) => {
    const asked = board.parts.filter(asks), picks = asked.flatMap((c) => Object.values(c.picks)).join(", ");
    const waiting = board.parts.includes(question) && !answered(question);
    const mark = waiting ? "to answer" : asked.some(answered) ? `answered ${picks}`.trim() : "";
    const here = i === state.boardIdx ? "true" : null, go = then(() => turnToBoard(i));
    return el("li", {}, el("button", { type: "button", class: "ghost", "aria-current": here, onclick: go },
      el("span", { class: "muted" }, String(i + 1)), el("span", { class: "name" }, boardName(board)),
      el("span", { class: "muted small" }, mark)));
  });
  const also = (label, work) => el("button", { type: "button", class: "small", onclick: then(work) }, label);
  list.replaceChildren(el("ol", {}, ...items), el("div", { class: "also" },
    hasRules() && !$("#boardRules").getClientRects().length ? also("Rules", showRules) : null, // (a phone has no room for it above)
    also("Print this board", () => printBoards([state.boards[state.boardIdx]])),
    many > 1 ? also(`Print all ${many}`, () => printBoards(state.boards)) : null));
  list.querySelector("[aria-current]").focus();
}

// A call's part as it is on the page, only to be read: what was typed, picked and put in order is in it as words.
function stillPart(call) {
  const part = el("div", { class: "board-part" });
  part.append(boardSheet(call.html));
  for (const n of part.querySelectorAll("[data-new]")) n.removeAttribute("data-new");
  for (const c of part.querySelectorAll("button.choice")) {
    c.classList.toggle("picked", c.dataset.choice === call.picks[c.closest(".choices").dataset.key]);
  }
  for (const list of part.querySelectorAll(".od")) {
    const place = (line) => Number(call.filled[boxesOf(line)[0].dataset.box]) || 0;
    list.append(...[...list.children].sort((a, b) => place(a) - place(b)));
  }
  for (const f of boxesOf(part)) {
    const toPick = f.options && !f.closest(".od") ? [...f.options].slice(1).map((o) => o.text).join(" / ") : "";
    f.replaceWith(el("span", { class: "blank", "data-box": f.dataset.box }, call.filled[f.dataset.box] || toPick));
  }
  return part;
}

const RULE_BOX = /<div class="viz callout (?:rule|key|trap|tip)"/;
const hasRules = () => state.boards.some((b) => b.parts.some((p) => RULE_BOX.test(p.html)));

// Every rule, key point, thing to watch out for and tip of the session, each once, with the board it is from.
function showRules() {
  const kinds = ".callout:is(.rule, .key, .trap, .tip)", seen = new Set(), found = [];
  state.boards.forEach((board, i) => {
    const boxes = board.parts.flatMap((p) => (RULE_BOX.test(p.html) ? [...stillPart(p).querySelectorAll(kinds)] : []))
      .filter((box) => !box.parentElement.closest(kinds) && !seen.has(boardText(box)) && seen.add(boardText(box)));
    if (!boxes.length) return;
    const show = () => { $("#rulesDlg").close(); turnToBoard(i); }, from = { type: "button", class: "link small", onclick: show };
    found.push(el("section", { class: "board-part" }, el("button", from, boardName(board)), ...boxes));
  });
  $("#rulesBody").replaceChildren(...found);
  openDialog($("#rulesDlg"));
}

// The page is one window high and hides the rest, so paper gets a sheet of its own.
function boardPaper(boards) {
  $("#boardPaper")?.remove();
  document.body.append(el("div", { id: "boardPaper", class: "board" }, ...boards.map((b) =>
    el("section", {}, el("h1", {}, boardName(b)), ...b.parts.filter((p) => !p.draft).map(stillPart)))));
}

async function printBoards(boards) {
  boardPaper(boards);
  await Promise.all([...document.querySelectorAll("#boardPaper img")].map((img) => img.decode().catch(() => {})));
  window.print();
}

// ---------------------------------------------------------------------------
// Room for the board
// ---------------------------------------------------------------------------

// Where session.css puts the board above the conversation, instead of beside it.
const stackedPanes = matchMedia("(max-width: 900px) and (min-height: 501px), (max-width: 900px) and (orientation: portrait), "
  + "(max-width: 559px)");

// What the Session tab shows (board.css): the board beside the conversation; on a narrow window the board, the conversation or
// both, as the learner chose; or the board with the window to itself. While there is no board there is nothing to choose.
function showPanes(chosen = "") {
  if (chosen) keep("tutor.panes", chosen);
  const view = $("#view-session"), stacked = stackedPanes.matches, some = state.boards.length > 0;
  const choice = kept("tutor.panes", "both");
  const now = wb.big ? "big" : wb.typing ? "typing" : !stacked ? "beside" : some ? choice : "none";
  view.dataset.panes = now;
  view.classList.toggle("brief", now === "board" || now === "big");
  $("#boardPanes").classList.toggle("hidden", !some || !stacked);
  for (const b of document.querySelectorAll("#boardPanes button")) b.setAttribute("aria-pressed", String(b.value === choice));
}

function enlargeBoard(on) {
  if (wb.big === on) return;
  const button = $("#boardBig"), does = on ? "Back to the whole page" : "Enlarge the board", hold = holdPlace();
  wb.big = on;
  button.setAttribute("aria-label", does);
  button.title = `${does} (${on ? "Esc" : "F"})`;
  showPanes();
  hold();
}

function wireBoardView() {
  const list = $("#boardList");
  const listed = () => !list.classList.contains("hidden");
  $("#boardListBtn").addEventListener("click", () => showBoardList(!listed()));
  $("#boardRules").addEventListener("click", showRules);
  $("#boardBig").addEventListener("click", () => enlargeBoard(!wb.big));
  for (const b of document.querySelectorAll("#boardPanes button")) b.addEventListener("click", () => showPanes(b.value));
  stackedPanes.addEventListener("change", () => showPanes());
  document.addEventListener("pointerdown", (e) => { if (!e.target.closest("#boardList, #boardListBtn")) showBoardList(false); });
  list.addEventListener("focusout", ({ relatedTarget: to }) => {
    if (to && !list.contains(to) && to !== $("#boardListBtn")) showBoardList(false);
  });

  // Escape takes back what was opened here before it stops the tutor.
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || document.querySelector("dialog[open]") || !$("#board").clientHeight || !(listed() || wb.big)) return;
    e.preventDefault();
    e.stopPropagation();
    if (listed()) showBoardList(false); else enlargeBoard(false);
  }, true);
  document.addEventListener("keydown", (e) => {
    // (On some keyboards the brackets need AltGr, which looks like Ctrl and Alt together.)
    const held = (e.ctrlKey || e.metaKey || e.altKey) && !e.getModifierState("AltGraph");
    if (isTyping(e) || held || e.defaultPrevented || document.querySelector("dialog[open]") || !$("#board").clientHeight) return;
    if (e.key === "[") turnToBoard(state.boardIdx - 1);
    else if (e.key === "]") turnToBoard(state.boardIdx + 1);
    else if (e.key.toLowerCase() === "f" && state.boards.length && !e.repeat) enlargeBoard(!wb.big);
  });

  // Printing from the browser's own menu prints the board on show.
  window.addEventListener("beforeprint", () => {
    if (!$("#boardPaper") && $("#board").clientHeight && state.boards.length) boardPaper([state.boards[state.boardIdx]]);
  });
  window.addEventListener("afterprint", () => $("#boardPaper")?.remove());
}
