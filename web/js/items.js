"use strict";

// ---------------------------------------------------------------------------
// One item of the study plan: a row of today's list (plan.js), or opened by itself from anywhere else (#itemDlg). What can be
// done about an item is done here, so that wherever it is ticked off, the same thing happens.
//
// An item is an entry as the server sends it: its state ("todo", "part", "covered" or "done"), minutes (for this day, or all
// that is left when it is opened by itself), done_min, task_left, link, how, scored, out_of and so on (see today.with_steps).
// ---------------------------------------------------------------------------

// open: today's rows that are unfolded. busy: the items something is being done about. settledAt: when the last answer came.
// away: when the course platform was opened from here; back: the item whose page they have come back from since.
const itemState = { open: new Set(), busy: new Set(), settledAt: 0, away: 0, back: null };
// The item that is open by itself: { task, subject, item (once it is here), trouble (why it isn't), asked (how often) }.
let itemAlone = null;

const SETTLE_MS = 500; // a list that has just moved: a press this soon after was meant for what was there before

const tooSoon = () => Date.now() - itemState.settledAt < SETTLE_MS;

const itemPath = (task, what) => `/tasks/${encodeURIComponent(task)}${what}`;
const isTodo = (e) => e.state === "todo";
const isPart = (e) => isTodo(e) && e.task_left > e.minutes; // more of it is planned for another day
// (One day can hold an item twice: a part of it that is done, and what is still to do.)
const rowName = (e) => `${isTodo(e) ? "" : "done "}${e.task}`;
const timerOf = (e) => (isTodo(e) && state.plan?.timer?.task === e.task ? state.plan.timer : null);
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const platformName = () => (state.plan?.book ? "Book" : state.plan?.provider || "Course");
const scoreWords = (e, r) => {
  const about = r.estimated ? "about " : ""; // (the tutor's estimate: a platform's percentage counts second tries)
  return e.kind === "exam" && r.total === 100 ? `score ${about}${r.correct}` : `${about}${r.correct} of ${r.total} right`;
};

// The form that is open under an item, if it is the one that this item, in this place, should have.
function formOf(e, alone) {
  const form = state.openScore;
  return form?.task === e.task && !!itemAlone === alone && isTodo(e) === ["score", "some"].includes(form.kind) ? form : null;
}
// "Concept videos": the label the server gives it says where first, and how it went last.
function kindName(e) {
  if (e.kind === "exam") return `${state.plan?.provider ? `In ${state.plan.provider}, i` : "I"}n one sitting`;
  const kind = e.label.replace(/^[^:]+: /, "").replace(/ \(covered.*\)$/, "");
  return kind[0].toUpperCase() + kind.slice(1);
}

// Brings a list in line with what it should show. rows: [{ key, from, draw(old) }]. A row whose `from` is what it was stays as
// it is; in one that is drawn again the keyboard goes back to the control it was on (its data-do).
function drawRows(list, rows) {
  const had = new Map([...list.children].map((node) => [node.dataset.key, node]));
  const at = list.contains(document.activeElement) ? document.activeElement : null;
  const row = at?.closest("[data-key]")?.dataset.key, spot = at?.dataset.do, caret = at?.selectionStart;
  const nodes = rows.map(({ key, from, draw }) => {
    const old = had.get(key), said = JSON.stringify(from);
    if (old?.drawnAs === said) return old;
    const node = draw(old);
    node.dataset.key = key;
    node.drawnAs = said;
    old?.replaceWith(node);
    return node;
  });
  for (const gone of [...list.children]) if (!nodes.includes(gone)) gone.remove();
  nodes.forEach((node, i) => { if (list.children[i] !== node) list.insertBefore(node, list.children[i] || null); });
  if (at?.isConnected) at.focus({ preventScroll: true }); // (its row may have been moved, which takes the keyboard off it)
  if (!at || at.isConnected || !spot) return;
  const again = list.querySelector(`[data-key="${CSS.escape(row)}"] [data-do="${spot}"]`);
  again?.focus({ preventScroll: true });
  if (caret != null) again?.setSelectionRange?.(caret, caret);
}

// ---------------------------------------------------------------------------
// Numbers as people type them
// ---------------------------------------------------------------------------

// Minutes: "45", "1h 20m", "1:20" or "1.5h". null: nothing typed; NaN: not a time.
function minutesIn(text) {
  const said = text.trim().toLowerCase().replace(",", ".");
  if (!said) return null;
  const clock = said.match(/^(\d+):(\d\d)$/);
  if (clock) return 60 * clock[1] + +clock[2];
  const parts = said.match(/^(?:(\d+(?:\.\d+)?)\s*h(?:ours?|rs?)?)?\s*(?:(\d+)\s*(?:m(?:in(?:ute)?s?)?)?)?$/);
  return parts && (parts[1] || parts[2]) ? Math.round(60 * (parts[1] || 0) + +(parts[2] || 0)) : NaN;
}

const wholeIn = (text) => (!text.trim() ? null : /^\d+$/.test(text.trim()) ? +text : NaN);

// ---------------------------------------------------------------------------
// Buttons
// ---------------------------------------------------------------------------

// does: a name for it, by which the keyboard finds it again when its row is drawn anew (see drawRows). work gets the button.
const doButton = (words, does, work, attrs = {}) => el("button",
  { type: "button", "data-do": does, onclick: (e) => work(e.currentTarget), ...attrs }, words);
// One without an edge, for what is wanted less often.
const quietButton = (words, does, work, attrs = {}) => doButton(words, does, work, { class: "ghost small", ...attrs });

// One that opens an item by itself, with these things in it.
const openButton = (e, attrs, ...inside) => el("button",
  { type: "button", "data-open": e.task, "data-do": `open ${e.task}`, onclick: () => openItem(e), ...attrs }, ...inside);

// A small drawing for a button: strokes on a square of 16.
const strokes = (path, width = 1.6) => '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path fill="none" '
  + `stroke="currentColor" stroke-width="${width}" stroke-linecap="round" stroke-linejoin="round" d="${path}"/></svg>`;

// ---------------------------------------------------------------------------
// How an item looks
// ---------------------------------------------------------------------------

const TICK_PATHS = { true: "m3.5 8.5 2.9 2.9 6-6.5", mixed: "M4.4 8h7.2", false: "" };

// The circle does what Done does; on something that has been ticked off it takes that back.
function itemTick(e) {
  const checked = e.state === "done" ? "true" : isTodo(e) ? "false" : "mixed";
  const does = !isTodo(e) ? "Take this back" : isPart(e) ? "Tick off today's part" : "Tick off";
  const button = el("button", { type: "button", class: "tick", role: "checkbox", "aria-checked": checked, "data-do": "tick",
    "aria-label": e.title, title: does, disabled: itemState.busy.has(e.task),
    onclick: ({ currentTarget }) => (isTodo(e) ? tickOff(e, currentTarget, isPart(e)) : takeBack(e, currentTarget)) });
  button.innerHTML = strokes(TICK_PATHS[checked], 2.1);
  return button;
}

// brief: in a list, where a long name of the course platform would only be cut off.
function itemTag(e, brief = false) {
  const name = e.kind === "exam" ? "Exam" : e.where === "tutor" ? "Tutor" : platformName();
  return el("span", { class: `tag ${e.kind === "exam" ? "exam" : e.where}` }, brief && name.length > 8 ? "Course" : name);
}

// Why something that isn't done comes round again: a recall quiz that went badly, or what was only talked through.
const whyAgain = (e) => (e.too_few ? "too few right" : "talked through");

// What it is, how long, and how it stands, in one line.
function itemMeta(e) {
  const said = [kindName(e)];
  if (isTodo(e)) {
    said.push(fmtMin(e.minutes));
    if (e.optional) said.push("only if there's time");
    if (e.covered_on) said.push(`${whyAgain(e)} on ${fmtDate(e.covered_on)}, now to do ${e.too_few ? "again" : "alone"}`);
  } else {
    said.push(`${fmtMin(e.minutes)}${e.timed ? " on the clock" : ""}`);
    if (e.state === "part") said.push("part done");
    if (e.state === "covered") {
      said.push(whyAgain(e) + (e.task_done ? "" : e.too_few ? ", so it comes again" : ", not done alone yet"));
    }
  }
  if (e.result) said.push(scoreWords(e, e.result));
  return el("p", { class: "item-meta" }, itemTag(e), ` ${said.join(" · ")}`);
}

const barOf = (done, all) => {
  const fill = el("i");
  fill.style.width = `${all ? Math.min(100, 100 * done / all) : 0}%`;
  return el("div", { class: "bar", "aria-hidden": "true" }, fill);
};

// A row of today's list. now: what to do first, which is always unfolded.
function itemRow(e, now = false) {
  const name = rowName(e), open = now || itemState.open.has(name) || !!formOf(e, false);
  const unfold = () => {
    if (!itemState.open.delete(name)) itemState.open.add(name);
    if (open) state.openScore = null;
    renderPlan();
  };
  const title = now ? e.title : doButton(e.title, "unfold", unfold, { "aria-expanded": String(open) });
  const body = el("div", { class: "item-body" }, el("h3", { class: "item-title" }, title), itemMeta(e));
  if (open) body.append(...itemDetails(e, false));
  return el("li", { class: `plan-item${now ? " now" : ""}`, "data-task": e.task, "data-state": e.state }, itemTick(e), body);
}

// What is under the title of an item that is unfolded, or open by itself.
function itemDetails(e, alone) {
  const form = formOf(e, alone), out = [], todo = isTodo(e);
  if (todo && e.done_min) {
    const left = isPart(e) ? `${fmtMin(e.task_left)} left in all` : "this is the last part";
    out.push(barOf(e.done_min, e.task_minutes),
      el("p", { class: "muted small" }, `${fmtMin(e.done_min)} of ${fmtMin(e.task_minutes)} done, ${left}.`));
  } else if (todo && isPart(e)) out.push(el("p", { class: "muted small" }, `A part of it: ${fmtMin(e.task_minutes)} in all.`));
  if (todo && e.how) out.push(el("p", { class: "item-how" }, e.how));
  if (e.note) out.push(el("p", { class: "item-how muted" }, `Noted: ${e.note}`));
  if (timerOf(e)) out.push(clockLine(state.plan.timer));
  out.push(form ? itemForm(e, form, alone) : itemActions(e));
  return out;
}

function itemActions(e) {
  const disabled = itemState.busy.has(e.task), button = (words, does, work) => doButton(words, does, work, { disabled });
  const quiet = (words, does, work) => quietButton(words, does, work, { disabled });
  if (!isTodo(e)) {
    return el("div", { class: "item-acts" },
      quiet("Undo", "undo", (b) => takeBack(e, b)),
      quiet(e.timed ? "Change the time" : "Say how long it took", "time", () => openForm(e, "time")),
      e.scored && e.state !== "covered"
        ? quiet(e.result ? "Change the score" : "Add the score", "fix", () => openForm(e, "fix")) : null);
  }
  const part = isPart(e), tutor = e.where === "tutor", main = [], more = [];
  if (tutor) main.push(button(sessionOpen() ? "Go to this next" : "Start with the tutor", "start", () => startItem(e)));
  if (e.link?.url) {
    main.push(el("a", { class: "button", href: e.link.url, target: "_blank", rel: "noopener noreferrer", "data-do": "open",
      onclick: () => goThere(e) }, e.link.label));
  }
  if (part) main.push(button("Did today's part", "part", (b) => tickOff(e, b, true)));
  main.push(button(part ? "Finished all of it" : "Done", "all", (b) => tickOff(e, b, false)));
  if (tutor) more.push(quiet("Talked through, not done alone", "covered", (b) => talkedThrough(e, b)));
  if (e.holds?.number > 1) more.push(quiet("Did some of it", "some", () => openForm(e, "some")));
  if (!tutor && !e.link?.url && !timerOf(e)) more.push(quiet("Start the clock", "clock", (b) => runClock(b, e.task, true)));
  more.push(quiet("Leave out", "skip", (b) => leaveOut(e, b)));
  if (e.last) { // open by itself: what was done of it another day has no row here
    more.push(quiet(e.last === "covered" ? `Undo “${whyAgain(e)}”` : "Undo the last part", "undo", (b) => takeBack(e, b)));
  }
  return el("div", {}, el("div", { class: "item-acts" }, ...main), el("div", { class: "item-acts" }, ...more));
}

// ---------------------------------------------------------------------------
// What becomes of an item
// ---------------------------------------------------------------------------

// Does something about an item. Until that is done none of its buttons can be pressed, wherever it is shown, and nor can those
// of the item that takes its place under the pointer just after. work resolves to what to say. Returns whether it worked.
// (Whatever they have gone on to meanwhile, another form, item or subject, is left as it is.)
async function itemWork(e, button, work) {
  if (itemState.busy.has(e.task) || tooSoon()) return false;
  const alone = itemAlone, form = state.openScore, subject = state.subjectId;
  const here = !!document.activeElement.closest("[data-task]"); // the keyboard is on an item
  const buttons = () => document.querySelectorAll(`[data-task="${CSS.escape(e.task)}"] button`);
  itemState.busy.add(e.task);
  for (const other of buttons()) if (other !== button) other.disabled = true;
  const worked = await act(button, async () => {
    const { say, ...how } = await work(subject);
    if (form && state.openScore === form) { state.openScore = null; renderPlan(); }
    if (alone && itemAlone === alone) $("#itemDlg").close();
    if (say) notify(say, how);
  });
  if (subject !== state.subjectId) return worked;
  itemState.busy.delete(e.task);
  itemState.settledAt = worked ? Date.now() : 0;
  for (const other of buttons()) other.disabled = false;
  if (worked && !alone && here && [null, document.body, $("#main")].includes(document.activeElement)) placeKeyboard(e.task);
  return worked;
}

// The row went elsewhere with the keyboard on it: that goes along, or to the next thing to do.
function placeKeyboard(task) {
  const there = $(`#view-plan [data-task="${CSS.escape(task)}"] .tick`) || $("#planToday .tick") || $("#planTodayTitle");
  there.focus({ preventScroll: true });
}

function tickOff(e, button, part) {
  if (tooSoon()) return;
  if (e.scored) openForm(e, "score", part); else sendTick(e, button, { part });
}

function sendTick(e, button, what) {
  return itemWork(e, button, async (subject) => {
    const r = await changePlan(itemPath(e.task, "/done"), { seen: e.done_min, ...what }, subject);
    const row = r.today.entries.findLast((x) => x.task === e.task && !isTodo(x)), said = [];
    const next = r.again && (r.again === r.today.date ? "is still for today" : `comes on ${fmtDate(r.again)}`);
    const score = what.total ? `, ${scoreWords(e, what)}` : "";
    if (what.outcome === "covered") {
      said.push(`Talked through: ${e.title}.`, r.again ? `It comes round again on ${fmtDate(r.again)}, to do alone.` : "");
    } else if (row?.state === "part") {
      said.push(`Part done: ${e.title}${score}.`, next ? `The rest ${next}.` : "The rest doesn't fit any more.");
    } else said.push(`Done: ${e.title}${score}.`);
    if (row?.timed && !what.spent) said.push(`It took ${fmtMin(row.minutes)}.`);
    said.push(reworkWords(r));
    if (r.timer_forgotten) {
      const why = `The clock said ${fmtMin(r.timer_forgotten)}, which can't be right, so ${fmtMin(row.minutes)} were counted.`;
      if (itemAlone || subject !== state.subjectId) said.push(why);
      else openForm(e, "time", false, `${why} How long was it really?`);
    }
    return { say: said.filter(Boolean).join(" "), undo: () => undoTick(e, subject) };
  });
}

const reworkWords = (r) => (r.added.length ? `That is under 60%, so this is on your plan now: ${r.added.join(", ")}.`
  : r.removed.length ? `${r.removed.join(", ")} is off your plan again.` : "");

const talkedThrough = (e, button) => sendTick(e, button, { outcome: "covered" });

const undoTick = (e, subject, any_day = false) => changePlan(itemPath(e.task, "/undo"), { any_day }, subject);

function takeBack(e, button) {
  return itemWork(e, button, async (subject) => {
    await undoTick(e, subject, !!itemAlone);
    return { say: `Taken back: ${e.title}.` };
  });
}

function leaveOut(e, button) {
  return itemWork(e, button, async (subject) => {
    const { along } = await changePlan(itemPath(e.task, "/skip"), {}, subject);
    return { say: `Left out: ${e.title}.${along.length ? ` With it: ${along.join("; ")}.` : ""}`,
      undo: () => changePlan(itemPath(e.task, "/unskip"), {}, subject) };
  });
}

function putBack(e, button) {
  return itemWork(e, button, async (subject) => {
    const { along } = await changePlan(itemPath(e.task, "/unskip"), {}, subject);
    return { say: `Back on the plan: ${[e.title, ...along].join("; ")}.`,
      undo: () => changePlan(itemPath(e.task, "/skip"), {}, subject) };
  });
}

function startItem(e) {
  $("#itemDlg").close();
  startSession(e.task, e.title);
}

// ---------------------------------------------------------------------------
// The form under an item
// ---------------------------------------------------------------------------

// kind: "score" (how it went, as it is ticked off), "some" (how much of it was done), "time" (how long it took), or "fix" (its
// score, once it is ticked off). part: whether only today's part is being ticked off. why: what to say above it.
function openForm(e, kind, part = false, why = "") {
  const same = state.openScore?.task === e.task && state.openScore.kind === kind && state.openScore.part === part;
  state.openScore = same ? null : { task: e.task, kind, part, why, typed: {} };
  renderPlan();
  drawItem();
  (itemAlone ? $("#itemBody") : $("#view-plan")).querySelector(".item-form input")?.focus();
}

function closeForm(e) {
  state.openScore = null;
  renderPlan();
  drawItem();
  if (!itemAlone) placeKeyboard(e.task);
}

function itemForm(e, form, alone) {
  const exam = e.kind === "exam", what = e.holds?.what || "questions", id = alone ? "itemAloneProblem" : "itemProblem";
  // How many questions the score is out of: today's, or all that have none yet.
  const rest = !isTodo(e) || form.part ? e.out_of
    : e.questions ? e.questions - (e.done_min && e.result ? e.result.total : 0) : e.out_of;
  const field = (name, label, value = "", attrs = {}) => {
    const input = el("input", { inputmode: "numeric", autocomplete: "off", "data-do": name, "aria-describedby": id, ...attrs,
      value: form.typed[name] ?? value ?? "", oninput: () => {
        form.typed[name] = input.value;
        for (const other of input.form.querySelectorAll('[aria-invalid="true"]')) fieldProblem(other, "");
      } });
    return el("label", {}, `${label} `, input);
  };
  const fields = [], some = form.kind === "some";
  if (some) fields.push(field("count", `How many of its ${e.holds.number} ${what}`));
  if (some && e.scored) fields.push(field("right", "How many right"));
  if (some && e.kind === "tbs") fields.push(field("of", "out of")); // (one simulation holds many answers)
  if (form.kind === "score" || form.kind === "fix") {
    fields.push(field("right", exam ? "Score" : "Right", form.kind === "fix" ? e.result?.correct : ""),
      field("of", "out of", form.kind === "fix" && e.result ? e.result.total : rest));
  }
  if (e.scored && !exam && form.kind !== "time") {
    fields.push(field("missed", "Which ones you missed", form.kind === "fix" ? e.missed?.join(", ") : "",
      { inputmode: "text", placeholder: "optional" }));
  }
  if (form.kind !== "fix" && !(some && what === "minutes")) {
    fields.push(field("spent", "Minutes it took", form.kind === "time" && e.timed ? e.minutes : "",
      form.kind === "time" ? {} : { placeholder: "optional" }));
  }
  const quiet = (words, does, work) => doButton(words, does, work, { class: "ghost" });
  const save = (ev) => { ev.preventDefault(); saveForm(e, form, ev.target); };
  return el("form", { class: "item-form fields", novalidate: "", onsubmit: save },
    form.why ? el("p", {}, form.why) : form.kind === "score" && form.part ? el("p", {}, "How did today's part go?") : null,
    ...fields, el("div", {}, el("button", { "data-do": "save" }, "Save"),
      form.kind === "score" ? quiet("No score", "noscore", (b) => sendTick(e, b, { part: form.part })) : null,
      quiet("Cancel", "cancel", () => closeForm(e))),
    el("p", { class: "problem", id, role: "alert" }));
}

// What is typed in the form, or null when something isn't right (which is then said, with the cursor there).
function formValues(e, form, node) {
  const input = (name) => node.querySelector(`[data-do="${name}"]`);
  const got = {}, right = input("right"), of = input("of"), count = input("count"), spent = input("spent");
  if (count) {
    got.count = wholeIn(count.value);
    if (!got.count) return fieldProblem(count, `How many ${e.holds.what} did you do? A whole number.`) && null;
    if (got.count > e.holds.number) return fieldProblem(count, `There are only ${e.holds.number}.`) && null;
  }
  if (right && (right.value.trim() || !count)) {
    got.correct = wholeIn(right.value);
    got.total = of ? wholeIn(of.value) : got.count;
    if (got.correct === null || isNaN(got.correct)) {
      const ask = e.kind === "exam" ? "What was the score?" : "How many did you get right?";
      return fieldProblem(right, `${ask} A whole number.`) && null;
    }
    if (!got.total) return fieldProblem(of, "Out of how many? A whole number.") && null;
    if (got.correct > got.total) return fieldProblem(right, "Right can't be more than the total.") && null;
  }
  const missed = input("missed")?.value.split(/[,;\s]+/).filter(Boolean);
  if (missed?.length) got.missed = missed;
  if (spent && (spent.value.trim() || form.kind === "time")) {
    got.spent = minutesIn(spent.value);
    if (!(got.spent >= 1 && got.spent <= 960)) {
      return fieldProblem(spent, got.spent > 960 ? "That is more than 16 hours." : "How many minutes did it take?") && null;
    }
  }
  return got;
}

function saveForm(e, form, node) {
  const got = formValues(e, form, node), button = node.querySelector('[data-do="save"]');
  if (!got) return;
  if (form.kind === "score") sendTick(e, button, { part: form.part, ...got });
  else if (form.kind === "some") sendTick(e, button, e.holds.what === "minutes" ? { minutes: got.count } : got);
  else {
    itemWork(e, button, async (subject) => {
      const r = await changePlan(itemPath(e.task, form.kind === "time" ? "/time" : "/score"), got, subject);
      return { say: form.kind === "time" ? `Saved: ${fmtMin(got.spent)} for ${e.title}.`
        : `Saved: ${scoreWords(e, got)}, ${e.title}. ${reworkWords(r)}`.trim() };
    });
  }
}

// ---------------------------------------------------------------------------
// The clock on an item: it starts when they open its page in the course platform, or by hand, and what it says is what the item
// took when it is ticked off
// ---------------------------------------------------------------------------

// The course platform opens in a tab of its own.
function goThere(e) {
  itemState.away = Date.now();
  itemState.back = null;
  changePlan("/timer", { task: e.task, on: true }).then(renderPlan).catch(() => {}); // (their way there comes first)
}

const runClock = (button, task, on) => act(button, () => changePlan("/timer", { task, on }));

function clockWords() {
  const { elapsed_s: s, running, at } = state.plan.timer, seconds = s + (running ? (Date.now() - at) / 1000 : 0);
  return seconds < 60 ? "less than a minute" : fmtMin(Math.floor(seconds / 60));
}

function clockLine(timer) {
  const back = itemState.back === timer.task, time = el("b", { class: "clock-time" }, clockWords());
  const goOnThere = () => { itemState.back = null; itemState.away = Date.now(); renderPlan(); };
  return el("div", { class: `clock-line${back ? " back" : ""}` },
    back ? el("p", { role: "status" }, `Back from ${state.plan.provider || "the course"}? `, time, " on the clock.")
      : el("p", {}, timer.running ? "On the clock: " : "The clock is stopped at ", time),
    back ? quietButton("Not finished yet", "yet", goOnThere)
      : timer.running ? quietButton("Stop it for now", "stop", (b) => runClock(b, timer.task, false))
        : quietButton("Go on", "goon", (b) => runClock(b, timer.task, true)),
    quietButton("Don't count the time", "nocount", (b) => act(b, async () => {
      itemState.back = null;
      await changePlan("/timer", { task: null });
    })));
}

// They have come back to this page after opening the course platform from it.
function cameBack() {
  const timer = state.plan?.timer;
  if (document.hidden || !itemState.away || Date.now() - itemState.away < 3000) return;
  itemState.away = 0;
  if (!timer?.running) return;
  itemState.back = timer.task;
  renderPlan();
  drawItem();
  if (!itemAlone) $("#view-plan .clock-line.back")?.scrollIntoView({ block: "nearest" });
}

// ---------------------------------------------------------------------------
// An item by itself
// ---------------------------------------------------------------------------

function openItem(e) {
  state.openScore = null;
  itemAlone = { task: e.task, subject: state.subjectId, item: null, trouble: "", asked: 0 };
  $("#itemTitle").textContent = e.title;
  drawItem();
  openDialog($("#itemDlg"));
  loadItem();
}

async function loadItem() {
  const alone = itemAlone, asked = ++alone.asked;
  let { item } = alone, trouble = "";
  alone.trouble = "";
  drawItem();
  try {
    item = await api(`/api/subjects/${alone.subject}/plan${itemPath(alone.task, "")}`);
  } catch (err) {
    trouble = plain(err);
    if (err.status) item = null; // (it may have left the plan)
  }
  if (alone !== itemAlone || asked !== alone.asked) return; // it was closed, or is asked for again
  Object.assign(alone, { item, trouble });
  drawItem();
}

function drawItem() {
  if (!itemAlone) return;
  const { item: e, trouble, task } = itemAlone;
  if (!e) {
    $("#itemBody").replaceChildren(el("p", { class: "muted", role: "status" }, trouble || "Opening…"),
      ...(trouble ? [el("div", { class: "row" }, el("button", { type: "button", onclick: loadItem }, "Try again"))] : []));
    return;
  }
  const from = [e, formOf(e, true), timerOf(e)?.running, itemState.back, sessionOpen()];
  drawRows($("#itemBody"), [{ key: "item", from, draw: () => {
    const out = el("div", { class: "item-alone", "data-task": task }, itemMeta(e), el("p", {}, whenPlanned(e)));
    if (!e.left_out) out.append(...itemDetails(e, true));
    else {
      if (e.how) out.append(el("p", { class: "item-how" }, e.how));
      out.append(el("div", { class: "item-acts" }, doButton("Put back", "back", (b) => putBack(e, b))));
    }
    return out;
  } }]);
}

// When an item is planned, or what became of it.
function whenPlanned(e) {
  const day = (iso) => fmtDate(iso, { weekday: "long", month: "long", day: "numeric" });
  if (e.left_out) return "Left out of the plan.";
  if (e.state === "done") return e.on ? `Done on ${day(e.on)}.` : "Done.";
  if (!e.days.length) return e.why ? `It doesn't fit: ${e.why}.` : "It isn't planned for any day.";
  const parts = e.days.length > 1 || e.why; // (with a reason, some of it doesn't fit)
  const days = e.days.map((d) => (parts ? `${fmtDate(d.date)} (${fmtMin(d.minutes)})` : day(d.date)));
  return `Planned for ${days.length > 1 ? `${days.slice(0, -1).join(", ")} and ${days.at(-1)}` : days[0]}.`
    + (e.why ? ` The rest doesn't fit: ${e.why}.` : "");
}

function wireItems() {
  $("#itemClose").addEventListener("click", () => $("#itemDlg").close());
  $("#itemDlg").addEventListener("close", () => {
    const { task } = itemAlone, at = document.activeElement;
    itemAlone = null;
    state.openScore = null;
    // The browser gives the keyboard back to what the item was opened from, unless that has been drawn again meanwhile. (Then
    // it is still in the dialog for a moment.)
    if (at && at !== document.body && !$("#itemDlg").contains(at)) return;
    ($(`.view:not(.hidden) [data-open="${CSS.escape(task)}"]`) || $("#main")).focus({ preventScroll: true });
  });
  document.addEventListener("visibilitychange", cameBack);
  window.addEventListener("focus", cameBack);
  setInterval(() => {
    if (document.hidden || !state.plan?.timer?.running) return;
    for (const time of document.querySelectorAll(".clock-time")) time.textContent = clockWords();
  }, 5000);
}
