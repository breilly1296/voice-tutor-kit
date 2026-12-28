"use strict";

// ---------------------------------------------------------------------------
// The Progress tab, from the top: what comes next time, the topics, how they like to be taught, past sessions, and a list of
// topics to bring in. A book club has its notebook of ideas first instead, then the threads left open.
//
// All of it is drawn again whenever the tutor has changed something, which is often while they are reading or typing here.
// So a row is only made again when what it says has changed (keepRows): the rest stays, with what is typed, open or in
// focus there.
// ---------------------------------------------------------------------------

const CONTROLS = "button, select, input, textarea, summary, a";
// What a part of the tab was drawn from. The day belongs to it: tomorrow "yesterday" is another day.
const drawnFrom = (data) => JSON.stringify([state.detail.memory.today, data]);

// Brings a list in line with what it should hold now. key: what tells an item from the others. make(item, row): the item's
// row, a new one or the one it had. A row that is being worked in (.editing) is left alone.
function keepRows(list, items, key, make) {
  const had = new Map([...list.children].map((row) => [row.dataset.key, row])), times = new Map();
  const here = list.contains(document.activeElement) ? document.activeElement : null;
  const rows = items.map((item) => {
    const name = String(key(item)), n = (times.get(name) || 0) + 1, id = n > 1 ? `${name} #${n}` : name;
    const old = had.get(id), from = drawnFrom(item);
    times.set(name, n);
    had.delete(id);
    if (old && (old.drawnFrom === from || old.matches(".editing"))) return old;
    const at = here && old?.contains(here) ? [...old.querySelectorAll(CONTROLS)].indexOf(here) : -1;
    const row = make(item, old);
    row.dataset.key = id;
    row.drawnFrom = from;
    if (old && old !== row) {
      old.replaceWith(row);
      if (at >= 0) row.querySelectorAll(CONTROLS)[at]?.focus({ preventScroll: true });
    }
    return row;
  });
  for (const row of had.values()) if (!row.matches(".editing")) row.remove();
  rows.forEach((row, i) => { if (list.children[i] !== row) list.insertBefore(row, list.children[i] || null); });
  // (A row that moves loses the focus.)
  if (here?.isConnected && document.activeElement !== here) here.focus({ preventScroll: true });
}

// Something in a row was changed by hand: it is drawn again when the page next looks, and what it stands in is looked through,
// also if what they show has come back meanwhile to what it was.
function drawAfresh(row) {
  for (let at = row; at; at = at.parentElement) at.drawnFrom = null;
}

// The same for a part without rows.
function redraw(box, data, draw) {
  const from = drawnFrom(data);
  if (box.drawnFrom === from) return;
  box.drawnFrom = from;
  box.replaceChildren(...draw());
}

function renderProgress() {
  const d = state.detail, club = isDiscussion();
  $('.tab[data-view="progress"]').textContent = club ? "Ideas" : "Progress";
  for (const part of document.querySelectorAll("#view-progress > [data-only]")) {
    part.classList.toggle("hidden", part.dataset.only !== (club ? "club" : "course"));
  }
  $("#notesTitle").textContent = club ? "How I like to talk" : "How I like to be taught";
  $("#newNote textarea").placeholder = club ? "For example: push back when you don't agree with me"
    : "For example: show me a picture before the formula";
  $("#pastTitle").textContent = club ? "Past conversations" : "Past sessions";
  if (!d) { clearProgress(); return; }
  if (club) {
    renderIdeas();
    renderThreads(d.progress.left_off || {});
  } else {
    renderNext(d);
    renderTopics();
  }
  renderNotes();
  renderPast();
}

// Another subject is on its way: nothing of this one stays, nor what was typed or picked in it.
function clearProgress() {
  for (const box of document.querySelectorAll("#view-progress .rows, #sections, #ideas, #leftOff, #pickUp")) {
    box.replaceChildren();
    box.drawnFrom = null;
  }
  for (const box of document.querySelectorAll("#view-progress :is(input, textarea)")) {
    if (box.type === "checkbox") box.checked = false; else box.value = "";
  }
  for (const box of document.querySelectorAll("#dueMore, #dueLater")) box.open = false;
  Object.assign(topicView, { only: new Set(), words: [], opened: new Map(), now: new Map(), stay: new Set() });
  pastOpen = false;
  $("#bringInSays").textContent = "";
  $("#bringInChanged").replaceChildren();
}

// ---------------------------------------------------------------------------
// Words, and rows with their buttons
// ---------------------------------------------------------------------------

const howMany = (n, one) => `${n} ${one}${n === 1 ? "" : "s"}`;
const capital = (text) => text.slice(0, 1).toUpperCase() + text.slice(1);
const brief = (text, most = 90) => (text.length > most ? `${text.slice(0, most).trimEnd()}…` : text);
const wordsSought = (box) => box.value.toLowerCase().split(/\s+/).filter(Boolean);

// "Dec 12", with the year if it isn't this one.
const sayDate = (iso, more = {}) => fmtDate(iso.slice(0, 10), { month: "short", day: "numeric",
  year: iso.slice(0, 4) === state.detail.memory.today.slice(0, 4) ? undefined : "numeric", ...more });

// As one says it: "yesterday", "today", "tomorrow", "on Sunday" for the week to come, otherwise "on Dec 12".
function sayDay(iso) {
  const noon = (day) => new Date(`${day.slice(0, 10)}T12:00`);
  const days = Math.round((noon(iso) - noon(state.detail.memory.today)) / 86400000);
  if (Math.abs(days) < 2) return ["yesterday", "today", "tomorrow"][days + 1];
  return `on ${days > 0 && days < 7 ? fmtDate(iso.slice(0, 10), { weekday: "long" }) : sayDate(iso)}`;
}

// A row: what it is, what there is to say of it, and what can be done with it. (A name as long as a paragraph isn't set in
// bold.)
const thing = (name, lines, buttons) => el("li", {},
  el("div", { class: "what" }, el("div", { class: name.length > 120 ? "" : "name" }, name), ...lines.filter(Boolean)),
  buttons.length ? el("div", { class: "acts" }, ...buttons) : null);
const line = (...said) => el("p", { class: "small muted" }, ...said);
// about: what it is done to, for a screen reader, which would otherwise hear the same few words down the whole list.
const rowButton = (word, about, work, look = "") => el("button", { type: "button", class: `small ${look}`,
  "aria-label": about && `${word}: ${brief(about)}`, onclick: (e) => work(e.currentTarget) }, word);

// What has been changed for this subject is asked for again. (Not if another one is on show by now.)
const changed = async (subject) => { if (subject === state.subjectId) await refreshDetail(); };

const offerUndo = (subject, said, key, undone = () => {}) => notify(said, { undo: async () => {
  await api(`/api/subjects/${subject}/undo/${key}`, { method: "POST" });
  if (subject === state.subjectId) undone();
  await changed(subject);
} });

// Takes away what a row is about (path: what to delete). The keyboard goes on to the row that takes its place.
function takeAway(button, path, said) {
  const subject = state.subjectId, row = button.closest("[data-key]"), panel = button.closest(".panel");
  const near = row.nextElementSibling || row.previousElementSibling, here = document.activeElement === button;
  return act(button, async () => {
    const { undo } = await api(`/api/subjects/${subject}/${path}`, { method: "DELETE" });
    offerUndo(subject, said, undo);
    await changed(subject);
    if (here && !row.isConnected) (near?.isConnected ? near.querySelector(CONTROLS) : panel.querySelector("h2")).focus();
  });
}

// ---------------------------------------------------------------------------
// Next time
// ---------------------------------------------------------------------------

const UNTITLED = {
  misconception: "Something you had the wrong way round", question: "A question that didn't come easily",
  promise: "Something the tutor will come back to", open: "Something left open",
};

// What the tutor will ask (`ask`) has the answer in it, unless they put it on the list themselves or it is from before there
// was a list. So an item goes by its topic, or by its question up to the question mark, and the rest is only shown when
// asked for.
const hasAnswer = (i) => !!i.from && !i.cause;
const reviewName = (i) => capital(i.topic || i.cause
  || (hasAnswer(i) ? i.ask.match(/^[^?]{10,200}\?/)?.[0] || UNTITLED[i.kind] : i.ask));

function whyBack(i) {
  const { causes, gaps } = state.detail.memory, last = i.tries?.at(-1), made = sayDay(i.created);
  const cause = causes.find((c) => c.name === i.cause), alone = last?.result === "alone";
  if (alone && i.step) return `You got it by yourself ${sayDay(last.date)}, ${i.step} of ${gaps.length} times.`;
  // (Alone, but no step further: minutes after it went on the list, or missed again since. What put it there still holds.)
  if (last && !alone) return `${last.result === "helped" ? "You needed help with it" : "You missed it"} ${sayDay(last.date)}.`;
  if (cause) return `This has gone wrong ${cause.count} times, the last ${sayDay(cause.last)}.`;
  if (i.kind === "promise" && !i.from) return `You asked for this ${made}.`;
  if (i.kind === "promise") return `The tutor said ${made} that it would come back to this.`;
  if (i.kind === "open") return `Left open ${made}.`;
  if (i.kind === "question") return `${i.from ? "You missed it, or needed help with it," : "A weak spot, noted"} ${made}.`;
  const thought = i.belief ? `What you thought ${made}: “${i.belief.replace(/[.\s]+$/, "")}”.`
    : `You had it the wrong way round ${made}.`;
  return i.sure ? `${thought} You were sure of it.` : thought;
}

function reviewRow(i) {
  const name = reviewName(i), { today, waiting } = state.detail.memory;
  // (What the tutor has promised for next time is due then, even if that is today and its date says tomorrow.)
  const when = waiting.includes(i) ? `Back ${sayDay(i.due)}.` : i.due > today ? "Due next time." : i.due === today
    ? "Due today." : `Due since ${sayDay(i.due).replace("on ", "")}.`;
  return thing(name, [
    line(`${whyBack(i)} ${when}`),
    hasAnswer(i) ? el("details", { class: "small" },
      el("summary", {}, "The tutor's note, with the answer"), el("p", {}, i.ask)) : null,
  ], [
    rowButton("Quiz me on this", name,
      () => askTutor(i.from === "" ? `Ask me about this: ${name}` : `Quiz me on this from my review list: ${name}`)),
    rowButton("Take it off the list", name, (b) => takeAway(b, `review/${i.id}`, `Off the list: ${brief(name)}`), "ghost"),
  ]);
}

// What the tutor recorded of a topic, if they have set its status themselves since: that leaves the tutor's note and session
// as they were, with their date and the learner's words in the history.
const underTheirs = (t) => t.history?.find((h) => h.session && h.session === t.session && h.note === t.note);
// Whether the status is from themselves: set here, or in a list they brought in.
const theirMark = (t) => (t.session ? !!underTheirs(t) : t.status !== "Not started");

function dueTopicRow(t) {
  const alone = t.status === "Demonstrated", day = alone ? t.demonstrated || t.updated : t.updated;
  const when = day ? ` ${sayDay(day)}` : ""; // (a list doesn't say)
  const was = theirMark(t) ? `You marked it ${t.status}${when}.`
    : `You did it ${alone ? "by yourself" : "with support"}${when}.`;
  return thing(t.topic, [line(`${was} ${alone ? "Has it stuck?" : "Now by yourself?"}`)],
    [rowButton("Quiz me on this", t.topic, () => quizOn(t))]);
}

const quizOn = (t) => askTutor(`Quiz me on ${t.module}: ${t.topic}`);

const whereLeftOff = (left) => (left.next_start
  ? [line(`Where you left off${left.updated ? ` ${sayDay(left.updated)}` : ""}`), el("p", { class: "read" }, left.next_start),
    ...(left.takeaway ? [line("You said you would keep"), el("p", { class: "read" }, `“${left.takeaway}”`)] : [])]
  : []);

function renderNext({ progress, memory }) {
  const left = progress.left_off || {}, begun = progress.log.length > 0 || !!left.next_start;
  const { due, waiting, topics_due: again, each_time: each, gaps } = memory, underWay = sessionOpen();
  redraw($("#leftOff"), [left, begun, underWay], () => (begun ? whereLeftOff(left) : [
    el("p", {}, `${underWay ? "This is your first session in this subject." : "You haven't had a session in this subject yet."} `
      + "After each one, this says where you stopped and what the tutor will ask you again."),
    underWay ? "" : el("button", { type: "button", class: "primary", onclick: () => startSession() }, "Start a session"),
  ]));

  const list = (box, items, make = reviewRow) => {
    box.classList.toggle("hidden", !items.length);
    keepRows(box.matches(".rows") ? box : box.querySelector(".rows"), items, (i) => i.id || topicKey(i), make);
  };
  const more = due.slice(each);
  if (!$("#dueTopics .rows").children.length) $("#dueTopics").open = !due.length; // (then these are what comes back)
  list($("#dueNow"), due.slice(0, each));
  list($("#dueMore"), more);
  list($("#dueTopics"), again, dueTopicRow);
  list($("#dueLater"), waiting);
  $("#dueMore summary").textContent = `${more.length} more due after these: the tutor takes ${each} a session`;
  $("#dueTopics summary").textContent = `Topics to try again, if there's time: ${
    memory.topics_due_all > again.length ? `the first ${again.length} of ${memory.topics_due_all}` : again.length}`;
  $("#dueLater summary").textContent = `Coming back later: ${waiting.length}`;
  const none = !due.length && !waiting.length && !again.length;
  $("#comesBack").classList.toggle("hidden", none && !begun);
  $("#dueNone").textContent = none
    ? "Nothing at the moment. What the tutor wants to come back to goes on this list, and so does a kind of mistake you make twice." : "";
  const stuck = (progress.review || []).filter((i) => i.done && !i.removed && i.tries?.at(-1)?.result === "alone").length;
  $("#gapsWhy").textContent = [
    "What you miss comes back the next day.",
    gaps[1] > 1 ? `Each time you get it by yourself it stays away longer, ${gaps[1]} days and then ${gaps[2]}: `
      + "remembering it just before it slips is what makes it last."
      : "With the exam this close, nothing stays away for long, even once you get it by yourself.",
    "The third time, it has stuck and leaves the list.",
    stuck ? `${howMany(stuck, "thing")} ${stuck === 1 ? "has" : "have"} stuck so far.` : "",
  ].join(" ").trim();
}

function askMeAbout(e) {
  e.preventDefault();
  const box = $("#askInput"), ask = box.value.trim(), subject = state.subjectId;
  if (!ask) { box.focus(); return; }
  act($("#askForm button"), async () => {
    await api(`/api/subjects/${subject}/review`, { method: "POST", json: { ask } });
    if (box.value.trim() === ask) box.value = "";
    notify(sessionOpen() ? "On the list, and the tutor knows." : "On the list for next time.");
    await changed(subject);
  });
}

// ---------------------------------------------------------------------------
// The topics, by section
// ---------------------------------------------------------------------------

const STATUS_MEANS = {
  "Not started": "Nothing done on it with the tutor yet.",
  "In progress": "Begun. You can't do it yet without being led.",
  "Practised with support": "You did it with a hint, or with the rule in front of you.",
  "Demonstrated": "You did it by yourself, on a problem you hadn't seen.",
  "Retention confirmed": "You did it by yourself again, days later. It has stuck.",
};

// only: the statuses picked. words: what is searched for. opened: which sections are open, as they left them; now: the same
// while only some of the topics are on show. stay: topics whose status has just been changed here, which don't disappear
// from under their hand when that status isn't picked.
const topicView = { only: new Set(), words: [], opened: new Map(), now: new Map(), stay: new Set() };
const ROOM = 60;                // a search opens the sections with its first so many finds; the others say how many
const KEYS_SETTLE_MS = 900;     // the arrow keys pass through every status on the way: saved once they rest on one

const topicKey = (t) => `${t.module} · ${t.topic}`;
const demonstrated = (topics) => topics.filter((t) => ["Demonstrated", "Retention confirmed"].includes(t.status)).length;
const onlySome = () => topicView.only.size > 0 || topicView.words.length > 0;

function renderTopics() {
  const { topics } = state.detail.progress, { only, words, opened, now, stay } = topicView;
  const some = onlySome(), done = demonstrated(topics);
  for (const box of [$("#topicsTools"), $("#topicFind")]) box.classList.toggle("hidden", !topics.length);
  $("#topicsNone").classList.toggle("hidden", topics.length > 0);
  redraw($("#topicsTotal"), [done, topics.length], () =>
    [`${done} of ${howMany(topics.length, "topic")} demonstrated`, meter(done, topics.length)]);
  for (const pick of $("#statusPicks").children) {
    pick.setAttribute("aria-pressed", only.has(pick.dataset.status));
    pick.querySelector("b").textContent = topics.filter((t) => t.status === pick.dataset.status).length;
  }

  const fits = (t) => (!only.size || only.has(t.status) || stay.has(topicKey(t)))
    && words.every((w) => `${t.section} ${t.module} ${t.topic} ${t.note || ""} ${t.words || ""}`.toLowerCase().includes(w));
  const sections = new Map(), named = topics.some((t) => t.section), shown = [];
  for (const t of topics) {
    const name = (named ? t.section : t.module) || "Other topics";
    if (!sections.has(name)) sections.set(name, []);
    sections.get(name).push(t);
  }
  let room = ROOM, found = 0;
  for (const [name, all] of sections) {
    // Folded, unless something in it is under way. (Asked once: a section doesn't fold while they are in it.)
    if (!opened.has(name)) opened.set(name, sections.size === 1 || all.some((t) => t.status === "In progress"));
    const fit = some ? all.filter(fits) : all;
    if (!fit.length) continue;
    const roomy = room === ROOM || fit.length <= room, open = some ? now.get(name) ?? roomy : opened.get(name);
    if (roomy) room -= fit.length;
    found += fit.length;
    shown.push({ name, open, total: all.length, done: demonstrated(all), found: some ? fit.length : 0,
      topics: open ? fit : [] });
  }
  keepRows($("#sections"), shown, (s) => s.name, sectionRow);

  const sought = [words.length ? `with “${$("#topicFind").value.trim()}”` : "",
    only.size ? `marked ${[...only].join(" or ")}` : ""].filter(Boolean).join(" and ");
  const said = some ? `${found ? `${found} of ${topics.length}` : "No"} topics ${sought}.` : "";
  if ($("#topicsFound").textContent !== said) $("#topicsFound").textContent = said;
  $("#topicsAll").classList.toggle("hidden", !some);
}

const meter = (n, of) => el("span", { class: "meter", "aria-hidden": "true" },
  el("span", { style: `width: ${of ? (100 * n) / of : 0}%` }));

// A section: its name and how far it has got, and when it is open its modules and their topics.
function sectionRow(s, had) {
  const box = had || el("details", { class: "part" }, el("summary", { onclick: (e) => {
    e.preventDefault(); // (opened by drawing it, with its rows in it)
    (onlySome() ? topicView.now : topicView.opened).set(s.name, !box.open);
    renderTopics();
  } }), el("div"));
  box.firstChild.replaceChildren(el("span", { class: "name" }, s.name), el("span", { class: "far small muted" },
    s.found ? el("b", {}, `${s.found} found`) : null, `${s.done} of ${s.total} demonstrated`, meter(s.done, s.total)));
  const modules = [];
  for (const t of s.topics) {
    if (modules.at(-1)?.name !== t.module) modules.push({ name: t.module, topics: [] });
    modules.at(-1).topics.push(t);
  }
  keepRows(box.lastChild, modules, (m) => m.name, (m, was) => {
    const module = was || el("div", { class: "module" },
      m.name === s.name ? null : el("h3", {}, m.name), el("ul", { class: "rows" }));
    keepRows(module.lastChild, m.topics, topicKey, topicRow);
    return module;
  });
  box.open = s.open;
  return box;
}

function topicRow(t) {
  const noted = underTheirs(t) || t;
  const row = thing(t.topic, [
    t.updated && theirMark(t) ? line(`${t.by === "list" ? "From the list you brought in" : "You set this yourself"} ${sayDay(t.updated)}.`) : null,
    noted.note ? noteOn(t, noted) : null,
  ], [statusPicker(t), rowButton("Quiz me", t.topic, () => quizOn(t))]);
  row.classList.add("topic");
  return row;
}

// What the tutor wrote when it set the status: one line of it until it is opened, or a section would be as long as a
// chapter. The tutor goes by it in every session, so one that is wrong can be put right.
function noteOn(t, { note, words, updated }) {
  return el("details", { class: "note small" },
    el("summary", {}, el("span", {}, `${updated ? `${sayDate(updated)}: ` : ""}${note}`)),
    words ? line(`You said: “${words}”`) : null,
    t.corrected ? line(`You put this note right ${sayDay(t.corrected)}.`) : null,
    rowButton("Correct this note", t.topic, (b) => correctNote(b.closest(".topic"), t, note), "ghost"));
}

function correctNote(row, t, note) {
  const subject = state.subjectId;
  const close = async (look) => {
    row.classList.remove("editing");
    drawAfresh(row);
    await look();
    const now = [...document.querySelectorAll("#sections .topic")].find((r) => r.dataset.key === topicKey(t));
    now?.querySelector("summary, select").focus();
  };
  const form = noteForm({ text: note }, "Save", async ({ text }) => {
    const { undo } = await api(`/api/subjects/${subject}/topic/note`,
      { method: "PUT", json: { module: t.module, topic: t.topic, note: text } });
    topicView.stay.add(topicKey(t));
    offerUndo(subject, `${text ? "Note put right" : "Note taken away"}: ${brief(t.topic)}`, undo);
    await close(() => changed(subject));
  }, () => close(async () => renderTopics()), { label: `The note on ${t.topic}`, most: 1000, topic: true });
  row.classList.add("editing");
  row.querySelector(".note").replaceWith(form);
  form.querySelector("textarea").focus();
}

function statusPicker(t) {
  const subject = state.subjectId;
  const pick = el("select", { "aria-label": `Status of ${t.topic}` }, ...STATUSES.map((s) => el("option", {}, s)));
  const show = (status) => { pick.value = status; pick.className = statusClass(status); };
  // there: what the tracker has. news: whether that has changed since the page was drawn.
  let there = t.status, news = false, timer = null, saving = false, byKeys = false;
  const save = async () => {
    clearTimeout(timer);
    timer = null;
    if (saving) return; // (what is picked by the end of it is saved after it)
    saving = true;
    while (pick.value !== there && !timer) {
      const status = pick.value;
      topicView.stay.add(topicKey(t));
      try {
        const { undo } = await api(`/api/subjects/${subject}/topic`,
          { method: "PUT", json: { module: t.module, topic: t.topic, status } });
        there = status;
        news = true;
        offerUndo(subject, `Set to “${status}”: ${brief(t.topic)}`, undo);
      } catch (err) {
        if (pick.value === status) show(there);
        notify(`“${brief(t.topic)}” is still “${there}”. ${plain(err)}`, { kind: "error" });
      }
    }
    saving = false;
    if (timer) return; // they are still choosing
    pick.closest(".topic").classList.remove("editing");
    if (news) {
      news = false;
      drawAfresh(pick);
      await changed(subject);
    }
  };
  show(there);
  pick.addEventListener("keydown", () => { byKeys = true; });
  pick.addEventListener("pointerdown", () => { byKeys = false; });
  pick.addEventListener("change", () => {
    show(pick.value);
    pick.closest(".topic").classList.add("editing");
    clearTimeout(timer);
    timer = setTimeout(save, byKeys ? KEYS_SETTLE_MS : 0);
  });
  pick.addEventListener("blur", () => { if (timer) save(); });
  return pick;
}

// change: what to show from now on: { only } or { words }.
function showTopics(change) {
  Object.assign(topicView, change, { now: new Map(), stay: new Set() });
  renderTopics();
}

function showAllTopics() {
  $("#topicFind").value = "";
  showTopics({ only: new Set(), words: [] });
}

// ---------------------------------------------------------------------------
// How they like to be taught
// ---------------------------------------------------------------------------

function renderNotes() {
  const { notes } = state.detail.memory;
  keepRows($("#notes"), notes, (n) => n.id, noteRow);
  $("#notesAbout").textContent = notes.length
    ? "The tutor goes by these in every session. Some it wrote down itself, from what you told it. Change or delete any of them."
    : "Nothing yet. The tutor goes by what you write here in every session, and adds to it when you tell it how you like it.";
}

const noteRow = (n) => thing(n.text, [
  line([n.by === "learner" ? "From you" : "From the tutor", n.updated ? sayDate(n.updated) : "",
    n.scope === "all" ? "for all your subjects" : ""].filter(Boolean).join(", ")),
], [
  rowButton("Edit", n.text, (b) => editNote(b.closest("[data-key]"), n), "ghost"),
  rowButton("Delete", n.text, (b) => takeAway(b, `notes/${n.id}`, `Deleted: ${brief(n.text)}`), "ghost"),
]);

// The form for a note, new or not. save({ text, everywhere }) saves it. topic: it is on a topic, so it can be left empty (it
// goes then) and holds for no other subject.
function noteForm(n, word, save, cancel = null, { label = n ? "The note" : "A new note", most = 300, topic = false } = {}) {
  const text = el("textarea", { rows: topic ? "3" : "2", maxlength: most, "aria-label": label });
  const all = el("input", { type: "checkbox" }), go = el("button", {}, word);
  const form = el("form", { class: "note-form", onsubmit: (e) => {
    e.preventDefault();
    if (text.value.trim() || topic) act(go, () => save({ text: text.value.trim(), everywhere: all.checked })); else text.focus();
  } }, text, el("div", { class: "row" },
    topic ? null : el("label", { class: "pick" }, all, "For all my subjects"), el("span", { class: "spacer" }),
    cancel ? el("button", { type: "button", class: "ghost", onclick: cancel }, "Cancel") : null, go));
  text.value = n?.text || "";
  all.checked = n?.scope === "all";
  text.addEventListener("keydown", (e) => { // (a note is one line, however long: Enter saves it)
    if (e.key !== "Enter" || e.isComposing) return;
    e.preventDefault();
    form.requestSubmit();
  });
  return form;
}

function editNote(row, n) {
  const subject = state.subjectId;
  const close = async (id, look) => {
    row.classList.remove("editing");
    drawAfresh(row);
    await look();
    [...$("#notes").children].find((r) => r.dataset.key === id)?.querySelector("button").focus();
  };
  const form = noteForm(n, "Save", async (note) => {
    const at = `/api/subjects/${subject}/notes`;
    const saved = await api(`${at}/${n.id}`, { method: "PATCH", json: note }).catch((err) => {
      if (err.status !== 404) throw err;
      return api(at, { method: "POST", json: note }); // deleted meanwhile: what they have written is a note all the same
    });
    await close(saved.id, () => changed(subject));
  }, () => close(n.id, async () => renderNotes()));
  row.classList.add("editing");
  row.replaceChildren(form);
  form.querySelector("textarea").focus();
}

async function addNote(note) {
  const subject = state.subjectId, text = $("#newNote textarea");
  await api(`/api/subjects/${subject}/notes`, { method: "POST", json: note });
  if (text.value.trim() === note.text) text.value = "";
  $("#newNote input").checked = false;
  await changed(subject);
}

// ---------------------------------------------------------------------------
// Past sessions
// ---------------------------------------------------------------------------

const PAST_SHOWN = 5;
let pastOpen = false; // whether all of them are on show

function renderPast() {
  const { log } = state.detail.progress, club = isDiscussion(), more = log.length > PAST_SHOWN;
  // (From the end: the sessions of long ago have no id, and new ones come in before them.)
  keepRows($("#past"), pastOpen ? log : log.slice(0, PAST_SHOWN), (e) => e.session || log.length - log.indexOf(e), pastRow);
  $("#pastAll").classList.toggle("hidden", !more);
  $("#pastAll").textContent = pastOpen ? `Show only the last ${PAST_SHOWN}` : `Show all ${log.length}`;
  $("#pastAll").setAttribute("aria-expanded", pastOpen);
  $("#pastNone").textContent = log.length ? ""
    : `None yet. ${club ? "A conversation" : "A session"} is listed here once it is over, to look back at.`;
}

function pastRow(e) {
  const day = sayDate(e.date, { weekday: "short" });
  const about = [e.minutes ? fmtMin(e.minutes) : "", ...(e.modules || [])].filter(Boolean).join(" · ");
  return thing(day, [about ? line(about) : null, el("p", {}, e.summary),
    e.files?.length ? el("div", { class: "bubble-files" }, ...e.files.map((f) => fileView(f, e.session))) : null,
    e.erased ? line(`You deleted what was said in it ${sayDay(e.erased)}.`) : null],
  e.session && !e.erased ? [rowButton("Look back", about ? `${day}, ${about}` : day, (b) => act(b, () => lookBack(e.session)))] : []);
}

function showAllPast() {
  pastOpen = !pastOpen;
  renderPast();
  if (pastOpen) $("#past").children[PAST_SHOWN].querySelector(CONTROLS)?.focus(); // on to the first of the others
  else $("#pastAll").scrollIntoView({ block: "nearest" });
}

// ---------------------------------------------------------------------------
// Bringing in a list of topics
// ---------------------------------------------------------------------------

const FEW_CHANGES = 5; // how many of the statuses that differ are shown

async function bringIn(file) {
  const subject = state.subjectId, says = $("#bringInSays"), box = $("#bringInChanged"), form = new FormData(), named = `“${file.name}”`;
  form.append("file", file);
  says.className = "small muted";
  says.textContent = `Reading ${named}…`;
  box.replaceChildren();
  let r;
  try {
    r = await api(`/api/subjects/${subject}/import-topics`, { method: "POST", body: form });
  } catch (err) {
    if (subject !== state.subjectId) throw err;
    says.className = "problem";
    says.textContent = `${named} couldn't be used. ${plain(err)}`;
    return;
  }
  const added = `${howMany(r.added, "topic")} added`;
  if (r.undo) offerUndo(subject, `${added}.`, r.undo, () => { says.textContent = "Taken out again."; box.replaceChildren(); });
  await changed(subject);
  if (subject !== state.subjectId) return;
  const where = r.where.map(([name, n]) => `${n} in ${name}`), others = where.length - 6, were = r.rows - r.added;
  const unknown = r.unknown.slice(0, 4).map((s) => `“${brief(s, 30)}”`).join(" or "), differ = r.changed.length;
  const but = !differ ? "" : `, ${were === 1 ? "" : `${differ === were ? "all" : differ} of them `}with another status`;
  says.className = "small";
  says.textContent = [
    r.added ? `${added} from ${named}: ${where.slice(0, 6).join(", ")}${others > 0 ? ` and more in ${others} others` : ""}.`
      : r.rows ? `Nothing to add: the topics in ${named} are all here already${but}.`
        : `${named} has the right headings, but no topics under them.`,
    !r.added || !were ? "" : `${were} ${were === 1 ? "was" : "were"} here already${
      but || (were === 1 ? " and stays as it was" : " and stay as they were")}.`,
    unknown ? `The app doesn't know the status ${unknown}, so ${r.added ? "new topics with it count as not started"
      : "topics with it stay as they are"}. It goes by the five names under Topics.` : "",
  ].filter(Boolean).join(" ");
  if (differ) offerStatuses(subject, named, r.changed);
}

// The topics that have another status in the list than here: a few of them, to see what taking those over would do, and one
// button for them all. The ones shown first are those it would set back: a list from long ago is behind what the tutor has
// recorded since.
function offerStatuses(subject, named, differ) {
  const n = differ.length, box = $("#bringInChanged"), says = $("#bringInSays");
  const behind = (c) => STATUSES.indexOf(c.listed) < STATUSES.indexOf(c.here), back = differ.filter(behind).length;
  const few = [...differ].sort((a, b) => behind(b) - behind(a)).slice(0, FEW_CHANGES);
  const statuses = (count) => `${count} changed status${count === 1 ? "" : "es"}`;
  const take = el("button", { type: "button", onclick: () => act(take, async () => {
    const { taken, undo } = await api(`/api/subjects/${subject}/import-topics/statuses`, { method: "POST", json: differ });
    if (undo) offerUndo(subject, `${statuses(taken)} taken over.`, undo, () => { says.textContent = "The statuses are as they were."; });
    if (take.isConnected) { // (not if another list, or another subject, has taken its place meanwhile)
      box.replaceChildren();
      $("#bringInBtn").focus({ preventScroll: true });
      says.textContent = `${statuses(taken)} taken over from ${named}.${
        taken < n ? " A topic whose status has changed here since keeps it." : ""}`;
    }
    await changed(subject);
  }) }, `Take over ${statuses(n)}`);
  box.replaceChildren(
    el("ul", { class: "small" }, ...few.map((c) => el("li", {}, brief(c.topic),
      el("span", { class: "muted" }, `: ${c.here} here, ${c.listed} in the list`))),
      n > few.length ? el("li", { class: "muted" }, `and ${n - few.length} more${
        back ? `. ${back} of the ${n} ${back === 1 ? "is" : "are"} further on here than in the list.` : ""}`) : null),
    take);
}

// ---------------------------------------------------------------------------
// A book club: the notebook, and the threads left open
// ---------------------------------------------------------------------------

const FEW_IDEAS = 3; // no search among so few

function renderIdeas() {
  const { ideas, subject } = state.detail, words = wordsSought($("#ideaFind")), newest = [...ideas].reverse();
  $("#ideasTools").classList.toggle("hidden", !ideas.length);
  $("#ideaFind").classList.toggle("hidden", ideas.length <= FEW_IDEAS && !words.length);
  $("#ideasExport").href = `/api/subjects/${subject.id}/ideas.md`;
  const first = !$("#ideas").children.length;
  keepRows($("#ideas"), newest, (i) => i.id, ideaRow);
  if (first && newest.length) $("#ideas").firstElementChild.open = true;
  let found = 0;
  newest.forEach((idea, n) => {
    const texts = [idea.idea, ...idea.quotes.map((q) => q.text), idea.draft || "", ...(idea.sources || [])];
    const fits = words.every((w) => [idea.title, idea.form || "", ...texts].some((t) => t.toLowerCase().includes(w)));
    const row = $("#ideas").children[n];
    // (They may be taking that very word out of the draft: what they write in stays.)
    row.classList.toggle("hidden", !fits && !row.contains(document.activeElement));
    row.querySelector(".glimpse").replaceChildren(...glimpse(texts, words[0]));
    found += fits;
  });
  $("#ideasNone").textContent = !ideas.length
    ? "Nothing here yet. When something you say could become a piece of writing, the tutor keeps it here, in your own words."
    : found ? "" : `No idea has “${$("#ideaFind").value.trim()}” in it.`;
}

// What shows of a folded idea: how it begins, or the place where the word that is searched for turns up.
function glimpse(texts, word) {
  for (const text of word ? texts : []) {
    const at = text.toLowerCase().indexOf(word), end = at + word.length;
    if (at < 0) continue;
    const before = `${at > 60 ? "…" : ""}${text.slice(Math.max(0, at - 60), at)}`;
    return [before, el("mark", {}, text.slice(at, end)), text.slice(end, end + 160)];
  }
  return [texts[0]];
}

function ideaRow(idea, had) {
  const row = had || newIdea(idea), fill = (css, ...what) => row.querySelector(css).replaceChildren(...what);
  const when = (iso) => (iso ? el("span", { class: "when muted small" }, sayDate(iso)) : "");
  const written = wordCount(idea.draft || "");
  fill("h3", idea.title);
  fill(".about", [
    idea.form, idea.quotes.length ? howMany(idea.quotes.length, "quote") : "",
    written ? `a draft of ${howMany(written, "word")}` : "", idea.updated ? sayDate(idea.updated) : "",
  ].filter(Boolean).join(" · "));
  fill(".read", idea.idea);
  fill(".quotes", ...idea.quotes.map((q) => el("li", {}, `“${q.text}” `, when(q.when))));
  row.querySelector(".in-words").classList.toggle("hidden", !idea.quotes.length);
  fill(".from", idea.sources?.length ? `From ${idea.sources.join("; ")}` : "");
  const earlier = [...(idea.earlier || [])].reverse();
  row.querySelector(".earlier").classList.toggle("hidden", !earlier.length);
  fill(".earlier summary", `How it read before (${earlier.length})`);
  fill(".earlier div", ...earlier.map((v) => el("p", {}, `${v.idea} `, when(v.when))));
  row.draft.update(idea.draft || "");
  return row;
}

// The parts of an idea that stay when it is drawn again: ideaRow fills in the rest.
function newIdea(idea) {
  const subject = state.subjectId, now = () => state.detail.ideas.find((i) => i.id === idea.id) || idea;
  const row = el("details", { class: "idea" }, el("summary", {},
    el("h3"), el("span", { class: "about small muted" }), el("span", { class: "glimpse", "aria-hidden": "true" })));
  row.draft = unsavedDrafts.get(`${subject}/${idea.id}`) || draftBox(subject, idea);
  const acts = el("div", { class: "acts" },
    rowButton("Talk about this", null, () => askTutor(`Let's work on my idea: ${now().title}`)),
    rowButton("Rename", null, () => rename(row, subject, now()), "ghost"),
    rowButton("Remove", null, async (b) => {
      await row.draft.save();
      takeAway(b, `ideas/${idea.id}`, `Removed: ${brief(now().title)}`);
    }, "ghost"));
  row.append(el("div", { class: "whole" },
    el("div", { class: "so-far" }, el("p", { class: "read" }),
      el("div", { class: "in-words" }, el("h4", {}, "In your words"), el("ul", { class: "quotes" })),
      el("p", { class: "from small muted" }),
      el("details", { class: "earlier" }, el("summary", { class: "small" }), el("div", { class: "small" }))),
    row.draft.box, acts));
  row.draft.showHow();
  return row;
}

function rename(row, subject, idea) {
  const title = el("input", { maxlength: "300", "aria-label": "Title" }), go = el("button", {}, "Save");
  const acts = row.querySelector(".acts");
  const close = () => { form.replaceWith(acts); acts.children[1].focus(); };
  const form = el("form", { class: "row", onsubmit: (e) => {
    e.preventDefault();
    if (!title.value.trim()) { title.focus(); return; }
    act(go, async () => {
      await api(`/api/subjects/${subject}/ideas/${idea.id}`, { method: "PATCH", json: { title: title.value.trim() } });
      close();
      await changed(subject);
    });
  } }, title, go, el("button", { type: "button", class: "ghost", onclick: close }, "Cancel"));
  title.value = idea.title;
  acts.replaceWith(form);
  title.select();
}

function renderThreads(left) {
  const { log } = state.detail.progress, threads = left.open_items || [], underWay = sessionOpen();
  redraw($("#pickUp"), [left, log.length > 0, underWay], () => [
    ...whereLeftOff(left),
    left.read_up_to ? el("p", {}, `You have read up to ${left.read_up_to}.`) : "",
    threads.length ? "" : el("p", { class: "muted" }, log.length ? `Nothing ${left.next_start ? "else " : ""}was left open.`
      : "What you don't get to the end of is listed here, to pick up next time."),
    log.length || underWay ? ""
      : el("button", { type: "button", class: "primary", onclick: () => startSession() }, "Start a conversation"),
  ]);
  keepRows($("#threads"), threads, (text) => text, (text) => thing(text, [],
    [rowButton("Talk about this", text, () => askTutor(`Let's pick this up again: ${text}`))]));
}

// ---------------------------------------------------------------------------
// The draft of an idea saves itself: a moment after they stop typing, and at once when they leave the box or the page. What
// the server doesn't have yet is kept in this browser as well, and sent when the notebook is next opened.
// ---------------------------------------------------------------------------

const SAVE_AFTER_MS = 1000, TRY_AGAIN_MS = 15000;
const MOST_LEAVING = 60000; // the most bytes a browser still sends for a page that is being closed
const wordCount = (text) => text.split(/\s+/).filter(Boolean).length;

// The boxes whose text isn't saved yet, by "<subject>/<idea>": the notebook may be left and come back to meanwhile.
const unsavedDrafts = new Map();

function draftBox(subject, idea) {
  const id = `${subject}/${idea.id}`, left = kept("tutor.drafts", {})[id];
  const text = el("textarea", { maxlength: "200000", placeholder: "Write it here, as it comes." });
  const says = el("span", { class: "small muted" }), long = el("span", { class: "small muted" });
  const trouble = el("p", { class: "problem", role: "alert" });
  let timer = null, saving = Promise.resolve();
  // has: the draft as the notebook has it, and after it any that was sent without word of whether it arrived (see
  // _drafts_joined in records.py). before: what it had until just now, and until when.
  let has = left?.was || [idea.draft || ""], before = { texts: [], at: 0 };
  const unsaved = () => has.length > 1 || text.value !== has[0];
  text.value = left ? left.text : has[0];

  function showHow() {
    const words = wordCount(text.value), all = kept("tutor.drafts", {});
    long.textContent = words ? howMany(words, "word") : "";
    draft.box.closest(".idea")?.classList.toggle("editing", unsaved());
    if (unsaved()) unsavedDrafts.set(id, draft); else unsavedDrafts.delete(id);
    if (unsaved()) all[id] = { text: text.value, was: has }; else delete all[id];
    try {
      keep("tutor.drafts", Object.keys(all).length ? all : null);
    } catch { /* no room left in this browser: the server has it in a second */ }
  }
  const saveIn = (ms) => { clearTimeout(timer); timer = setTimeout(save, ms); };
  // What is typed now, once the answer to the one before is here.
  const save = (how) => (saving = saving.then(() => send(how)));

  async function send({ leaving = false } = {}) {
    clearTimeout(timer);
    if (!unsaved()) return;
    says.textContent = "Saving…";
    const sent = text.value, was = has, json = { draft: sent, was };
    has = [...new Set([was[0], ...was.slice(1).slice(-3), sent])];
    showHow();
    try {
      const now = await api(`/api/subjects/${subject}/ideas/${idea.id}`, { method: "PATCH", json,
        keepalive: leaving && new Blob([JSON.stringify(json)]).size < MOST_LEAVING });
      const more = text.value !== sent; // they have typed on
      before = { texts: was, at: Date.now() };
      has = [sent]; // (what the tutor has added to it comes with the next look at the idea: see update)
      says.textContent = more ? "Saving…" : "Saved";
      trouble.replaceChildren();
      if (more) saveIn(SAVE_AFTER_MS);
      const ideas = state.detail?.subject.id === subject ? state.detail.ideas : [];
      const here = ideas.find((i) => i.id === idea.id);
      if (here) Object.assign(here, now); else ideas.push(now); // (removed and put back elsewhere, between two refreshes)
    } catch (err) {
      says.textContent = "";
      const gone = err.status === 404;
      complain(gone ? `${plain(err)} Copy what you wrote before you leave this page.`
        : `Not saved yet. ${plain(err)} What you wrote is kept in this browser.`, !gone);
      if (!gone) saveIn(TRY_AGAIN_MS);
    }
    showHow();
    if (subject === state.subjectId && state.detail) renderIdeas();
  }

  // (Said once, not again with every try.)
  function complain(why, again) {
    if (trouble.firstChild?.textContent === why) return;
    trouble.replaceChildren(el("span", {}, why),
      again ? el("button", { type: "button", class: "small", onclick: () => save() }, "Try again") : "");
    const row = draft.box.closest(".idea");
    if (row) row.open = true;
  }

  text.addEventListener("input", () => { says.textContent = "Saving…"; saveIn(SAVE_AFTER_MS); showHow(); });
  text.addEventListener("blur", () => save());
  if (left) saveIn(0);
  const draft = {
    save, showHow,
    box: el("div", { class: "draft" }, el("label", {}, "Draft", text),
      el("div", { class: "row" }, says, el("span", { class: "spacer" }), long), trouble),
    // The idea as the server has it now. (Asked for just before a save, it can still come in with the draft from before.)
    update(now) {
      if (unsaved() || now === has[0] || (before.texts.includes(now) && Date.now() - before.at < 10000)) return;
      // The cursor stays where it is, and in what they wrote: the tutor's lines go below that, without the spaces at its end.
      const own = [text.value, text.value.trimEnd()].find((part) => now.startsWith(part)) ?? now;
      const [from, to] = [text.selectionStart, text.selectionEnd].map((at) => Math.min(at, own.length));
      text.value = now;
      if (document.activeElement === text) text.setSelectionRange(from, to);
      has = [text.value];
      showHow();
    },
  };
  return draft;
}

const saveDrafts = (how) => { for (const draft of unsavedDrafts.values()) draft.save(how); };

// ---------------------------------------------------------------------------

function wireProgress() {
  $("#askForm").addEventListener("submit", askMeAbout);

  const pickStatus = (s) => {
    const only = new Set(topicView.only);
    if (!only.delete(s)) only.add(s);
    showTopics({ only });
  };
  $("#statusPicks").append(...STATUSES.map((s) => el("button", { type: "button", class: `small ${statusClass(s)}`,
    "data-status": s, onclick: () => pickStatus(s) }, `${s} `, el("b"))));
  $("#statusMeans dl").append(...STATUSES.flatMap((s) => [el("dt", {}, s), el("dd", {}, STATUS_MEANS[s])]));
  let typing = null;
  $("#topicFind").addEventListener("input", () => {
    clearTimeout(typing);
    typing = setTimeout(() => { if (state.detail) showTopics({ words: wordsSought($("#topicFind")) }); }, 150);
  });
  $("#topicsAll").addEventListener("click", () => { showAllTopics(); $("#topicFind").focus(); });

  $("#newNote").append(noteForm(null, "Add", addNote));
  $("#pastAll").addEventListener("click", showAllPast);

  for (const button of document.querySelectorAll("#bringInBtn, #topicsNone button")) {
    button.addEventListener("click", () => $("#bringInFile").click());
  }
  $("#bringInFile").addEventListener("change", async (e) => {
    const [file] = e.target.files;
    e.target.value = ""; // so that the same file can be chosen again, once it has been put right
    if (!file) return;
    await act($("#bringInBtn"), () => bringIn(file));
    ($("#bringInChanged button") || $("#bringInSays")).scrollIntoView({ block: "nearest" });
    // (The button in "No topics yet" has gone, and the focus with it.)
    if (document.activeElement === document.body) $("#bringInBtn").focus({ preventScroll: true });
  });

  $("#ideaFind").addEventListener("input", () => { if (state.detail) renderIdeas(); });
  window.addEventListener("pagehide", () => saveDrafts({ leaving: true }));
  document.addEventListener("visibilitychange", () => { if (document.hidden) saveDrafts({ leaving: true }); });
  window.addEventListener("online", () => saveDrafts());
}
