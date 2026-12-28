"use strict";

// ---------------------------------------------------------------------------
// The Plan tab: today, how it stands, what is coming up, and all of it. (An item itself: items.js. The course map: course.js.)
// ---------------------------------------------------------------------------

const fmtMin = (m) => {
  const h = Math.floor(m / 60), r = Math.round(m % 60);
  return h ? `${h}h${r ? ` ${String(r).padStart(2, "0")}m` : ""}` : `${r}m`;
};
const fmtDate = (iso, opts = { weekday: "short", month: "short", day: "numeric" }) =>
  new Date(iso + "T12:00:00").toLocaleDateString(undefined, opts);

const DAILY_MOST = 720, DAY_MOST = 960; // minutes: what the server takes for every day, and for a single one

// asked: counts what the server is asked about the plan; only the answer to the last question is shown. subject: whose plan
// this is. trouble: why it couldn't be had. whole: the whole plan is open.
const planTab = { asked: 0, subject: null, trouble: "", whole: false };

// ---------------------------------------------------------------------------
// Getting the plan, and changing it
// ---------------------------------------------------------------------------

async function loadPlan(full = planTab.whole) {
  const id = state.subjectId, asked = ++planTab.asked;
  if (planTab.subject !== id) anotherPlan(id);
  if (!id || isDiscussion()) { // a book club has none
    showPlan(id && { exists: false, has_course: false });
    return state.plan;
  }
  let p;
  try {
    p = await api(`/api/subjects/${id}/plan${full ? "?full=true" : ""}`);
  } catch (err) {
    if (asked !== planTab.asked) return state.plan;
    planTab.trouble = plain(err);
    if (state.plan && state.view === "plan") {
      notify(`The plan couldn't be refreshed, so this is how it was. ${planTab.trouble}`,
        { kind: "error", again: () => loadPlan() });
    }
    renderPlan();
    return state.plan;
  }
  if (asked === planTab.asked) showPlan(p); // (or else it has been asked for again, or changed, since)
  return state.plan;
}

// Another subject is on show: nothing of the last one's plan stays.
function anotherPlan(id) {
  Object.assign(planTab, { subject: id, trouble: "", whole: false });
  mapPage.trouble = "";
  Object.assign(itemState, { settledAt: 0, away: 0, back: null });
  itemState.open.clear();
  itemState.busy.clear();
  for (const dialog of ["#itemDlg", "#pasteDlg", "#draftDlg", "#followDlg"]) $(dialog).close();
  $("#planDayForm").classList.add("hidden");
  $("#planBuild").reset();
  $("#planSettings").open = false;
  $("#planSettingsForm").filled = null;
  $("#planCopies").replaceChildren();
  renderPlan();
}

function showPlan(p) {
  planTab.trouble = "";
  if (p?.timer) p.timer.at = Date.now();
  state.plan = p;
  if (!planTab.whole) state.planAll = null; else if (p?.units) state.planAll = p.units;
  renderPlan();
  // The plan may just have changed under an item or a calendar that is on screen. (A calendar that isn't was drawn without it.)
  if (itemAlone && !itemState.busy.has(itemAlone.task)) loadItem(); else drawItem();
  if (calendarShown()) loadCalendar(); else if (state.cal.data) renderCalendar();
  if (planTab.whole && p?.exists && !p.units) loadPlan(true); // (the answer to a tick leaves the whole of it out)
}

// Asks the server for a change to the plan, and shows the plan that comes back. Resolves to the answer.
async function changePlan(what, json, subject = state.subjectId, method = "POST") {
  const asked = ++planTab.asked, here = () => subject === state.subjectId;
  let r;
  try {
    r = await api(`/api/subjects/${subject}/plan${what}`, { method, json });
  } catch (err) {
    if (err.status && here()) loadPlan(); // refused: the plan isn't what this page shows any more
    throw err;
  }
  if (here()) { if (asked === planTab.asked) showPlan(r.plan || r); else await loadPlan(); }
  return r;
}

// A change of dates or times. was: the changes that take it back, one after the other.
async function patchPlan(changes, was, say) {
  const subject = state.subjectId, back = async () => { for (const each of was) await changePlan("", each, subject, "PATCH"); };
  await changePlan("", changes, subject, "PATCH");
  notify(say, was.length ? { undo: back } : {});
}

// ---------------------------------------------------------------------------
// The tab
// ---------------------------------------------------------------------------

const toDate = (p) => (p.book ? "your finish date" : "your exam");
const WHAT_A_PLAN_DOES = {
  course: "A study plan spreads the work in your course map over the days up to your exam, with tutor sessions in between. "
    + "You tick things off as you go, and when you get ahead or miss a day it is laid out again by itself.",
  book: "A study plan spreads the book's chapters over the days up to the date you want to finish by, with tutor sessions in "
    + "between. You tick things off as you go, and when you get ahead or miss a day it is laid out again by itself.",
};
// What there is to fill in, before there is a map.
const WHAT_A_MAP_HOLDS = {
  course: { all: "the units and modules, how long their videos are and how many questions they have", names: "units and modules" },
  book: { all: "the chapters, how many pages they have and how many questions", names: "chapters" },
};

function renderPlan() {
  const p = state.plan, club = isDiscussion();
  // Every course has a Plan tab, a book club has none. Without a plan there is nothing to put in a calendar.
  tabOf("plan").classList.toggle("hidden", club);
  if (club || p) tabOf("calendar").classList.toggle("hidden", !p?.exists);
  for (const s of document.querySelectorAll(".goal-date")) s.textContent = p?.book ? "Finish by" : "Exam date";
  $("#planTrouble").classList.toggle("hidden", !!p || !planTab.trouble);
  $("#planTrouble p").textContent = `Your plan couldn't be loaded. ${planTab.trouble}`;
  $("#planEmpty").classList.toggle("hidden", !p || p.exists);
  $("#planMain").classList.toggle("hidden", !p?.exists);
  renderCoursePanel();
  if (!p?.exists) {
    // A book is one from the start: its map says so, and until it has one, what the subject was made for.
    const kind = p?.book || (p && !p.has_course && currentSubject()?.purpose === "life") ? "book" : "course";
    $("#mapHolds").textContent = WHAT_A_MAP_HOLDS[kind].all;
    $("#mapNames").textContent = WHAT_A_MAP_HOLDS[kind].names;
    $("#planEmptyText").textContent = WHAT_A_PLAN_DOES[kind]
      + (p?.map_broken ? " First the course map has to be put right: it can't be used as it is." : "");
    $("#planBuild").classList.toggle("hidden", !p?.has_course);
    $("#planBegin").classList.toggle("hidden", !p || p.has_course || !!p.map_broken);
    return;
  }
  renderToday(p);
  renderPace(p);
  $("#planNext").classList.toggle("hidden", !p.upcoming.some((d) => d.entries.length));
  drawRows($("#planUpcoming"), p.upcoming.map((d) => ({ key: d.date, from: [d, p.provider], draw: () => dayCard(d) })));
  renderWhole(p);
  fillSettings(p);
}

// What a row is made from besides its item: when any of it changes, the row is drawn again.
const rowFrom = (e, now) => [e, now, state.plan.provider, sessionOpen(), itemState.open.has(rowName(e)), formOf(e, false),
  timerOf(e)?.running, !!timerOf(e) && itemState.back === e.task];

function renderToday(p) {
  const t = p.today, todo = t.entries.filter(isTodo), done = t.entries.filter((e) => !isTodo(e));
  $("#planTodayTitle").textContent = `Today, ${longDate(t.date)}`;
  $("#planTodaySub").textContent = todayText(p, todo.length, done.length);
  const over = p.days_left <= 0, form = $("#planDayForm");
  if (over) form.classList.add("hidden");
  $("#planDayBtn").classList.toggle("hidden", over || !form.classList.contains("hidden"));
  $("#planStartBtn").textContent = sessionOpen() ? "Back to the session"
    : todo.length ? "Start today's session" : "Start a session";

  // First what the clock is running on, or else the first that is still to do.
  const timed = todo.find(timerOf), now = timed || todo[0], times = new Map();
  const rows = (entries) => entries.map((e) => {
    times.set(e.task, (times.get(e.task) || 0) + 1);
    return { key: `${e.task} ${times.get(e.task)}`, from: rowFrom(e, e === now), draw: () => itemRow(e, e === now) };
  });
  drawRows($("#planDone"), rows(done));
  drawRows($("#planToday"), rows(todo));
  $("#planToday").classList.toggle("hidden", !todo.length);
  $("#planDone").classList.toggle("hidden", !done.length);
  $("#planDoneTitle").classList.toggle("hidden", !done.length || !todo.length);
  // A clock on something that isn't on today's list.
  const clock = timed ? null : p.timer;
  $("#planClock").classList.toggle("hidden", !clock);
  $("#planClock").replaceChildren(...(clock ? [lineButton(clock), clockLine(clock)] : []));
}

function todayText(p, todo, done) {
  const t = p.today, soon = p.upcoming.find((d) => d.entries.length);
  const next = soon ? ` Next is ${fmtDate(soon.date, { weekday: "long" })}, with ${fmtMin(soon.minutes_left)}.` : "";
  if (p.status === "exam_today") return p.book ? "This is the day you wanted to finish by." : "Exam today. Good luck.";
  if (p.status === "exam_passed") return "Nothing is planned any more.";
  if (todo) return `${fmtMin(t.minutes_left)} to go${t.minutes_done ? `, ${fmtMin(t.minutes_done)} done` : ""}.`;
  if (done) return `That's all for today: ${fmtMin(t.minutes_done)}.${next}`;
  return `${t.budget ? "Nothing is planned for today." : "A day off."}${next}`;
}

// An item's title, which opens the item by itself.
const lineButton = (e) => openButton(e, { class: "link" }, e.title);

// A day of "Coming up".
function dayCard(d) {
  const sum = d.entries.length ? fmtMin(d.minutes_left) : d.budget ? "nothing planned" : "day off";
  return el("section", { class: "day" }, el("h3", {}, fmtDate(d.date), " ", el("span", { class: "muted" }, sum)),
    d.entries.length ? el("ul", {}, ...d.entries.map((e) => el("li", {}, dayLine(e)))) : null);
}

// An item in a line: where it is done, what it is, how long. It opens by itself. brief: see itemTag.
function dayLine(e, brief = true) {
  const how = { done: " (done)", part: " (part done)", covered: ` (${whyAgain(e)})` }[e.state] || (isPart(e) ? " (part)" : "");
  return openButton(e, { class: "day-line", "data-state": e.state }, itemTag(e, brief),
    el("span", { class: "what" }, e.title + how), el("span", { class: "muted" }, fmtMin(e.minutes)));
}

// ---------------------------------------------------------------------------
// How it stands
// ---------------------------------------------------------------------------

const PACE_WORDS = { on_track: "On track.", tight: "Little to spare.", behind: "Behind.", done: "All done." };

function paceText(p) {
  switch (p.status) {
    case "exam_passed": return "With a new date, what is still open is planned up to it.";
    case "exam_today": return `Nothing more is planned${p.book ? "." : ", and what wasn't done no longer matters."}`;
    case "done": return `Nothing is left to do on the plan${p.left_out.length ? ", apart from what you left out" : ""}.`
      + (p.upcoming.some((d) => d.entries.length) ? " What is coming up is extra practice with the tutor." : "");
    case "behind": return `${fmtMin(p.overflow_min)} of work no longer fits before ${toDate(p)}. ` + (p.short_per_day
      ? `About ${fmtMin(p.short_per_day)} more a day${p.short_own ? ", also on the days with a time of their own," : ""} `
        + "would fit it in."
      : "No amount of time a day would fit all of it: move the date, or leave something out.");
    case "tight":
      return `Everything fits, but the work runs up to ${longDate(p.main_finish)}. A day you miss has to be made up.`;
  }
  if (!p.main_left) {
    return p.book ? "The chapters are done. What is left are short recall sessions."
      : "The course's own work is done. What is left are recall sessions, and what has a day of its own, such as the "
        + "simulated exams.";
  }
  const early = p.spare_days > 0 ? `, ${plural(p.spare_days, "day")} sooner than it has to be` : "";
  return `The work is done by ${longDate(p.main_finish)}${early}.`;
}

function renderPace(p) {
  const n = p.days_left;
  $("#planDays").textContent = n > 0 ? `${plural(n, "day")} to ${toDate(p)}` : n === 0 ? `Today is ${toDate(p)}`
    : `${p.book ? "Your finish date" : "Your exam"} was ${n === -1 ? "yesterday" : `${-n} days ago`}`;
  $("#planExam").textContent = fmtDate(p.exam_date, { weekday: "long", month: "long", day: "numeric", year: "numeric" });
  const word = PACE_WORDS[p.status];
  $("#planPace").replaceChildren(...(word ? [el("b", { "data-status": p.status }, word), " "] : []), paceText(p));
  for (const node of [$("#planBar").parentElement, $("#planPct")]) node.classList.toggle("hidden", p.status === "exam_today");
  $("#planBar").style.width = `${p.progress.pct}%`;
  $("#planPct").textContent = `${p.progress.pct}% done: ${fmtMin(p.progress.done_min)} of ${fmtMin(p.progress.total_min)}.`;
  const help = paceHelp(p);
  drawRows($("#planHelp"), help.map(([words, does, work]) => ({ key: does,
    from: [words, p.weekday_min, p.weekend_min, p.exam_date], draw: () => doButton(words, does, (b) => act(b, work)) })));
  $("#planHelp").classList.toggle("hidden", !help.length);
  renderPlanNotes(p);
  renderLeftOut(p);
}

// What would help, as buttons: [words, name, work].
function paceHelp(p) {
  const more = p.short_per_day, { weekday_min, weekend_min } = p, out = [];
  const raised = (min) => min && min + more; // a day off stays one
  if (p.status === "behind" && more && !p.short_own && Math.max(weekday_min, weekend_min) + more <= DAILY_MOST) {
    const now = [[weekday_min, "a weekday"], [weekend_min, "a weekend day"]].filter(([min]) => min)
      .map(([min, day]) => `${fmtMin(raised(min))} on ${day}`);
    out.push([`Study ${fmtMin(more)} more a day`, "more", () => patchPlan(
      { weekday_min: raised(weekday_min), weekend_min: raised(weekend_min) }, [{ weekday_min, weekend_min }],
      `The plan has ${now.join(" and ")} now.`)]);
  }
  if ((p.status === "behind" && !more) || p.status === "exam_passed") {
    out.push([p.status === "behind" ? "Move the date" : "Set a new date", "date", async () => {
      $("#planSettings").open = true;
      $("#psExam").focus();
      $("#planSettings").scrollIntoView({ block: "nearest" });
    }]);
  }
  return out;
}

// What doesn't fit, and what else is worth a look, each with what can be done about it.
function renderPlanNotes(p) {
  const notes = p.overflow.length ? [overNote(p)] : [];
  const note = (key, from, text, words, work) => notes.push({ key, from, draw: () => el("section", {}, el("p", {}, text),
    words ? doButton(words, key, (b) => act(b, work), { class: "small" }) : null) });
  for (const o of p.long_items) {
    note(`long ${o.task}`, o, `${o.title} takes ${fmtMin(o.minutes)} in one go. `
      + `${longDate(o.date)} is given over to it, and has ${fmtMin(o.day_min)}.`,
    o.minutes <= DAY_MOST ? `Give that day ${fmtMin(o.minutes)}` : "",
    () => patchPlan({ day: o.date, day_min: o.minutes }, [{ day: o.date, day_min: o.custom ? o.day_min : null }],
      `${longDate(o.date)} has ${fmtMin(o.minutes)} now.`));
  }
  for (const h of p.time_hints) {
    const min = fmtMin(Math.abs(h.minutes)), then = h.ratio > 1 ? `would take ${min} more` : `would free ${min}`;
    note(`times ${h.kind}`, h, `${h.what} take you about ${h.ratio} times the planned minutes (${h.timed} timed). `
      + `Planned that way, the ${h.open} still open ${then}.`,
    "Plan them that way", async () => {
      const subject = state.subjectId;
      await changePlan("/times", { kind: h.kind }, subject);
      notify(`${h.what} are planned by the time they take you now.`,
        { undo: () => changePlan("/times", { kind: h.kind, back: true }, subject) });
    });
  }
  drawRows($("#planNotes"), notes);
  $("#planNotes").classList.toggle("hidden", !notes.length);
}

function overNote(p) {
  const few = 4, many = p.overflow.length > few + 1, all = itemState.open.has("overflow");
  const line = (o) => el("li", { "data-task": o.task },
    el("div", {}, el("p", {}, lineButton(o), `${o.task_left > o.minutes ? " (part)" : ""} ${fmtMin(o.minutes)}`),
      el("p", { class: "muted small" }, o.why)),
    quietButton("Leave out", `skip ${o.task}`, (b) => leaveOut(o, b), { "aria-label": `Leave out ${o.title}` }));
  const showAll = () => { if (!itemState.open.delete("overflow")) itemState.open.add("overflow"); renderPlan(); };
  return { key: "over", from: [p.overflow, all], draw: () => el("section", { class: many && all ? "long" : "" },
    el("h3", {}, `Doesn't fit before ${toDate(p)}`),
    el("ul", { class: "plan-list" }, ...(many && !all ? p.overflow.slice(0, few) : p.overflow).map(line)),
    many ? quietButton(all ? "Show fewer" : `Show all ${p.overflow.length}`, "all", showAll) : null) };
}

function renderLeftOut(p) {
  const box = $("#planLeftOut"), names = new Map(p.left_out.map((o) => [o.task, o.title]));
  box.classList.toggle("hidden", !p.left_out.length);
  box.querySelector("summary").textContent = `Left out: ${plural(p.left_out.length, "item")}`;
  drawRows(box.querySelector("ul"), p.left_out.map((o) => {
    const along = names.get(o.with); // it comes back with that one
    return { key: o.task, from: [o, along], draw: () => el("li", { "data-task": o.task },
      el("p", {}, lineButton(o), ` ${fmtMin(o.minutes)}`,
        along ? el("span", { class: "muted small" }, ` along with ${along}`) : null),
      along ? null : quietButton("Put back", "back", (b) => putBack(o, b), { "aria-label": `Put back ${o.title}` })) };
  }));
}

// ---------------------------------------------------------------------------
// The whole plan, unit by unit
// ---------------------------------------------------------------------------

function renderWhole(p) {
  const box = $("#planAll");
  if (!planTab.whole) { $("#planAllBox").open = false; return; }
  if (!state.planAll) {
    const words = planTab.trouble ? `It couldn't be loaded. ${planTab.trouble}` : "Getting it…";
    box.replaceChildren(el("p", { class: "muted", role: "status" }, words));
    return;
  }
  const here = state.planAll.find((u) => u.done_min < u.total_min); // the unit they are in
  drawRows(box, state.planAll.map((u) => ({ key: u.code ?? "", from: u,
    draw: (old) => unitBox(u, old ? old.open : u === here) })));
}

function unitBox(u, open) {
  const name = u.code === null ? "Exams and the last days" : u.title && u.title !== u.code ? `${u.code} ${u.title}` : u.code;
  const stands = !u.total_min ? "left out" : u.done_min >= u.total_min ? "done"
    : `${fmtMin(u.done_min)} of ${fmtMin(u.total_min)} done${u.until ? `, up to ${fmtDate(u.until)}` : ""}`;
  const row = (r) => el("li", {},
    el("p", {}, r.code ? `${r.code}${r.title && r.title !== r.code ? ` ${r.title}` : ""}` : r.title || "The whole unit"),
    el("div", { class: "steps" }, ...r.items.map(stepButton)));
  return el("details", { class: "unit", open: open ? "" : null },
    el("summary", {}, el("h3", {}, name), " ", el("span", { class: "muted small" }, stands)), el("ul", {}, ...u.rows.map(row)));
}

// A step of a module: what it is, and when it is planned, or what became of it.
function stepButton(i) {
  const day = i.on ? fmtDate(i.on, { month: "short", day: "numeric" }) : "";
  const stands = { done: `done ${day}`, left_out: "left out", no_room: day ? "doesn't all fit" : "doesn't fit",
    covered: `${whyAgain(i)}, again ${day}`, part: `part done, ${day}`, todo: day }[i.state].trim();
  return openButton(i, { class: "step", "data-state": i.state, "aria-label": `${i.title}, ${stands}` },
    i.step, " ", el("span", { class: "muted" }, i.state === "done" ? `✓ ${day}` : stands));
}

// ---------------------------------------------------------------------------
// Dates and times
// ---------------------------------------------------------------------------

const NO_TIME = "The plan needs some time to put the work in.";

// The minutes in a box, whole ones up to `most`; null if it is empty; undefined if they can't be, which is then said beside it.
function minutesOf(input, most) {
  const n = minutesIn(input.value);
  if (n === null || n <= most) return n;
  fieldProblem(input, isNaN(n) ? "Minutes, please: 90, or 1h 30m."
    : `${most / 60} hours is the most ${most === DAILY_MOST ? "for an everyday time" : "a day can have"}.`);
}

// The date in a box, from tomorrow to five years ahead; undefined if it can't be, which is then said beside it.
function dateOf(input, today, ask) {
  const least = isoOf(utcOf(today) + DAY_MS), most = `${+today.slice(0, 4) + 5}${today.slice(4)}`;
  if (input.value >= least && input.value <= most) return input.value;
  fieldProblem(input, !input.value ? ask : input.value < least ? "That day is today or has passed. Pick a later one."
    : "That is more than five years ahead.");
}

const askDate = (p) => (p.book ? "Pick the day you want to finish by." : "Pick the date of your exam.");

const clearProblems = (form) => {
  for (const input of form.querySelectorAll('[aria-invalid="true"]')) fieldProblem(input, "");
};

function buildPlan(e) {
  e.preventDefault();
  const now = new Date(), form = $("#planBuild");
  clearProblems(form);
  const exam_date = dateOf($("#pbExam"), isoOf(now.getTime() - now.getTimezoneOffset() * 60000), askDate(state.plan));
  const minutes = [];
  for (const [box, most] of [["#pbWeekday", DAILY_MOST], ["#pbWeekend", DAILY_MOST], ["#pbToday", DAY_MOST]]) {
    if (!exam_date || minutes.includes(undefined)) return;
    minutes.push(minutesOf($(box), most));
  }
  const [weekday, weekend, today_min] = minutes;
  if (today_min === undefined) return;
  if (!weekday && !weekend) { fieldProblem($("#pbWeekday"), NO_TIME); return; }
  const subject = state.subjectId;
  act($("#planBuildBtn"), async () => {
    await changePlan("", { exam_date, weekday_min: weekday || 0, weekend_min: weekend || 0, today_min }, subject);
    if (subject !== state.subjectId) return;
    form.reset();
    scroller().scrollTop = 0;
    $("#planTodayTitle").focus({ preventScroll: true });
  });
}

// The settings as they are, but for a box in which something was typed that isn't saved yet.
function fillSettings(p) {
  const form = $("#planSettingsForm"), was = form.filled;
  $("#psEach").textContent = `For each ${p.book ? "chapter" : "module"}`;
  $("#psOrder").parentElement.classList.toggle("hidden", p.questions_first === null); // none of them has questions
  form.filled = { "#psExam": p.exam_date, "#psWeekday": p.weekday_min, "#psWeekend": p.weekend_min,
                  "#psOrder": p.questions_first ? "questions" : "talk" };
  for (const [box, value] of Object.entries(form.filled)) if (!was || $(box).value === String(was[box])) $(box).value = value;
}

function saveDates(e) {
  e.preventDefault();
  const p = state.plan, form = $("#planSettingsForm"), { exam_date, weekday_min, weekend_min, questions_first } = p;
  const was = { exam_date, weekday_min, weekend_min, questions_first }, now = { ...was };
  clearProblems(form);
  if ($("#psExam").value !== was.exam_date) now.exam_date = dateOf($("#psExam"), p.today.date, askDate(p));
  if (!now.exam_date) return;
  for (const [name, box] of [["weekday_min", "#psWeekday"], ["weekend_min", "#psWeekend"]]) {
    const n = minutesOf($(box), DAILY_MOST);
    if (n === undefined) return;
    now[name] = n ?? was[name]; // (an empty box: it stays as it is)
  }
  if (!now.weekday_min && !now.weekend_min) { fieldProblem($("#psWeekday"), NO_TIME); return; }
  if (questions_first !== null) now.questions_first = $("#psOrder").value === "questions";
  const changed = Object.keys(now).filter((name) => now[name] !== was[name]);
  const of = (all, names) => Object.fromEntries(names.map((name) => [name, all[name]]));
  // (A date that has passed can't be gone back to.)
  const back = changed.filter((name) => name !== "exam_date" || was.exam_date > p.today.date);
  const none = { weekday_min: "on weekdays", weekend_min: "at weekends" }[changed.find((name) => now[name] === 0)];
  const each = p.book ? "chapter" : "module";
  const say = none ? `There is no study time ${none} now.`
    : changed.join() !== "questions_first" ? "What is still to do is laid out again."
      : now.questions_first ? `In each ${each} the questions come first now, then the teach-back.`
        : `In each ${each} the teach-back comes first now, then the questions.`;
  const subject = state.subjectId, sent = Object.fromEntries(Object.keys(form.filled).map((box) => [box, $(box).value]));
  act($("#planSaveBtn"), async () => {
    if (changed.length) await patchPlan(of(now, changed), back.length ? [of(was, back)] : [], `Saved. ${say}`);
    if (subject !== state.subjectId) return;
    form.filled = sent; // (what they typed since then isn't saved yet)
    fillSettings(state.plan);
  });
}

// Today's time, changed where it is said.
function openDayForm(open) {
  $("#planDayForm").classList.toggle("hidden", !open);
  $("#planDayBtn").classList.toggle("hidden", open);
  if (!open) { $("#planDayBtn").focus(); return; }
  const t = state.plan.today;
  clearProblems($("#planDayForm"));
  $("#planDayMin").value = t.budget;
  $("#planDayUsual").textContent = `The usual ${fmtMin(usualTime(t.date))}`;
  $("#planDayUsual").classList.toggle("hidden", !t.custom);
  $("#planDayMin").select();
}

const usualTime = (iso) => state.plan[[0, 6].includes(new Date(utcOf(iso)).getUTCDay()) ? "weekend_min" : "weekday_min"];

// Gives a day, or some days in a row, their own time, or with null the usual one again. days: as the plan or the calendar has
// them.
function setDays(button, days, min) {
  const first = days[0], last = days.at(-1), name = first.date === state.plan.today.date ? "Today" : longDate(first.date);
  const has = min ?? usualTime(first.date), own = days.filter((d) => d.custom).map((d) => ({ day: d.date, day_min: d.budget }));
  if (first === last) {
    const back = own.length ? own : [{ day: first.date, day_min: null }];
    return act(button, () => patchPlan({ day: first.date, day_min: min }, back,
      has ? `${name} has ${fmtMin(has)} now.` : `${name} is a day off now.`));
  }
  const all = { day: first.date, day_to: last.date }, span = `${fmtDate(first.date)} to ${fmtDate(last.date)}`;
  return act(button, () => patchPlan({ ...all, day_min: min }, [{ ...all, day_min: null }, ...own],
    min === null ? `${span}: the usual time again.` : min ? `${span}: ${fmtMin(min)} a day now.` : `${span}: days off now.`));
}

async function setToday(button, min) {
  const subject = state.subjectId;
  if (await setDays(button, [state.plan.today], min) && subject === state.subjectId) openDayForm(false);
}

// ---------------------------------------------------------------------------
// Earlier plans
// ---------------------------------------------------------------------------

// The plans that were replaced: by a new one, by a changed course map, or by one of these.
async function showPlanCopies() {
  const box = $("#planCopies"), subject = state.subjectId;
  const button = (words, work) => doButton(words, null, (b) => act(b, work), { class: "small" });
  const say = (text, ...more) => box.replaceChildren(el("p", { class: "muted small" }, text), ...more.filter(Boolean));
  if (!box.childElementCount) say("Looking…");
  let copies;
  try {
    copies = await api(`/api/subjects/${subject}/plan/versions`);
  } catch (err) {
    if (subject === state.subjectId) say(`They couldn't be listed. ${plain(err)}`, button("Try again", showPlanCopies));
    return;
  }
  if (subject !== state.subjectId) return;
  const when = { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" };
  const copy = (c) => el("li", {},
    el("div", {}, el("b", {}, new Date(c.saved).toLocaleString([], when)), el("p", { class: "muted small" },
      `Before ${c.before}. ${c.done} of ${plural(c.items, "item")} done, up to ${fmtDate(c.exam_date)}.`)),
    button("Put it back", () => swapPlan(c.id, "That plan is back.")));
  say("When a plan is replaced, the one before it is kept here with all that was ticked off."
    + (copies.length ? "" : " There are none yet."),
  copies.length ? el("ul", { class: "copies" }, ...copies.map(copy)) : null,
  el("div", { class: "row" }, button("Start this plan over, with nothing ticked off",
    () => swapPlan(null, "The plan starts over, with nothing ticked off."))));
}

// Puts a kept plan in the place of the one there is, or without an id a new one that starts over.
async function swapPlan(id, say) {
  const subject = state.subjectId, { exam_date, weekday_min, weekend_min, questions_first } = state.plan;
  if (id) await changePlan("/restore", { id }, subject);
  else await changePlan("", { exam_date, weekday_min, weekend_min, questions_first: !!questions_first, replace: true }, subject);
  await sayReplaced(say, subject);
}

// Says that the plan has been replaced. Undo puts the one before it back: it is the newest of those that are kept.
async function sayReplaced(say, subject) {
  const list = () => { if (subject === state.subjectId && $("#planSettings").open) showPlanCopies(); };
  const [before] = await api(`/api/subjects/${subject}/plan/versions`).catch(() => []);
  list();
  notify(say, before ? { undo: async () => { await changePlan("/restore", { id: before.id }, subject); list(); } } : {});
}

function wirePlan() {
  wireItems();
  $("#planAgainBtn").addEventListener("click", (e) => act(e.currentTarget, () => loadPlan()));
  $("#planStartBtn").addEventListener("click", () => startSession());
  $("#planBuild").addEventListener("submit", buildPlan);
  $("#planSettingsForm").addEventListener("submit", saveDates);
  $("#planSettings").addEventListener("toggle", () => { if ($("#planSettings").open) showPlanCopies(); });
  for (const form of ["#planBuild", "#planSettingsForm", "#planDayForm"].map($)) {
    form.addEventListener("input", () => clearProblems(form));
  }

  $("#planDayBtn").addEventListener("click", () => openDayForm(true));
  $("#planDayForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const min = minutesOf($("#planDayMin"), DAY_MOST);
    if (min === null) fieldProblem($("#planDayMin"), "How many minutes do you have today?");
    else if (min !== undefined) setToday(e.target.querySelector("button"), min);
  });
  $("#planDayOff").addEventListener("click", (e) => setToday(e.currentTarget, 0));
  $("#planDayUsual").addEventListener("click", (e) => setToday(e.currentTarget, null));
  $("#planDayCancel").addEventListener("click", () => openDayForm(false));
  $("#planDayForm").addEventListener("keydown", (e) => { if (e.key === "Escape") openDayForm(false); });

  $("#planAllBox").addEventListener("toggle", () => {
    const open = $("#planAllBox").open;
    if (open === planTab.whole) return;
    planTab.whole = open;
    if (open) { renderPlan(); loadPlan(); } else { state.planAll = null; $("#planAll").replaceChildren(); }
  });
}
