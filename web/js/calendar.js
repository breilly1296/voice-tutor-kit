"use strict";

// ---------------------------------------------------------------------------
// The Calendar tab: the plan a month at a time, and beside it the day that is picked. A day gone by shows what was ticked off
// on it, today and the days ahead what is planned. An item opens by itself, as anywhere else (items.js); a day's time is
// changed here.
// ---------------------------------------------------------------------------

const DAY_MS = 86400000;
const CAL_ROOM = 4; // items named in a day's square; any more are counted ("+2 more")
// Dates are worked out in UTC, where every day is 24 hours long.
const utcOf = (iso) => Date.parse(`${iso}T00:00:00Z`);
const isoOf = (ms) => new Date(ms).toISOString().slice(0, 10);
const between = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
const calendarShown = () => !$("#view-calendar").classList.contains("hidden");
const longDate = (iso) => fmtDate(iso, { weekday: "long", month: "long", day: "numeric" });

// asked: counts what the server is asked; only the answer to the last question is shown. subject: whose calendar that is.
// trouble: why it couldn't be had. at: the day the keyboard is on, in the month on show. form: the day whose time is being
// changed. (The rest is in state.cal: see base.js.)
const calTab = { asked: 0, subject: null, trouble: "", at: null, form: null };

async function loadCalendar() {
  const cal = state.cal, id = state.subjectId, asked = ++calTab.asked;
  if (!id || isDiscussion()) return; // a book club has no plan
  const late = () => asked !== calTab.asked || id !== state.subjectId; // asked for again since, or another subject is on show
  if (calTab.subject !== id) Object.assign(calTab, { subject: id, trouble: "", at: null, form: null });
  if (!cal.data) renderCalendar(); // it says that it is on its way
  let c;
  try {
    c = await api(`/api/subjects/${id}/plan/calendar`);
  } catch (err) {
    if (late()) return;
    calTab.trouble = plain(err);
    if (cal.data && calendarShown()) {
      notify(`The calendar couldn't be refreshed, so this is how it was. ${calTab.trouble}`,
        { kind: "error", again: () => loadCalendar() });
    }
    renderCalendar();
    return;
  }
  if (late()) return;
  calTab.trouble = "";
  // The month and the day being looked at are kept from one look to the next, until a new study day starts.
  if (c.exists && cal.data?.today !== c.today) cal.day = cal.month = null;
  cal.data = c;
  if (c.exists) {
    cal.day = between(cal.day || c.today, c.first, c.exam_date);
    cal.month = between(cal.month || cal.day.slice(0, 7), c.first.slice(0, 7), c.exam_date.slice(0, 7));
  }
  renderCalendar();
}

function renderCalendar() {
  const { data: c } = state.cal, there = !!c?.exists, box = $("#calEmpty");
  $("#calMain").classList.toggle("hidden", !there);
  box.classList.toggle("hidden", there);
  if (there) { renderMonth(c); renderCalDay(c); return; }
  const none = "The calendar shows your study plan day by day. The Plan tab is where you make one.";
  const [title, text, button] = c ? ["No plan yet", none, "Go to the Plan tab"]
    : calTab.trouble ? ["The calendar couldn't be loaded", calTab.trouble, "Try again"] : ["", "Opening the calendar…", ""];
  box.classList.toggle("waiting", !title);
  $("#calEmptyTitle").textContent = title;
  $("#calEmptyText").textContent = text;
  $("#calEmptyBtn").textContent = button;
  $("#calEmptyBtn").classList.toggle("hidden", !button);
}

// ---------------------------------------------------------------------------
// The month
// ---------------------------------------------------------------------------

// What a day's square says about its time, as [shown, read out, whether it is done]: done on a day gone by, to go today,
// planned on a day ahead.
function calTime(d, c) {
  const done = fmtMin(d.minutes_done), left = fmtMin(d.minutes_left);
  if (d.date < c.today) return d.minutes_done ? [done, `${done} done`, true] : ["", "nothing ticked off"];
  if (d.minutes_left) return [left, `${left} ${d.date === c.today ? "to go" : "planned"}`];
  if (d.date === c.today && d.minutes_done) return ["done", "all done", true];
  return d.budget ? ["", "nothing planned"] : ["off", "a day off"];
}

// Today is the one day that holds both what is still to do and what is done: that goes last.
const calEntries = (d) => [...d.entries.filter(isTodo), ...d.entries.filter((e) => !isTodo(e))];

// (What was only talked through isn't ticked off, so it has no tick.)
function calItem(e) {
  const talked = e.state === "covered", how = talked ? "talked" : !isTodo(e) ? "done" : e.kind === "exam" ? "exam" : e.where;
  return el("span", { class: `cal-item ${how}`, title: `${e.title}${talked ? ` (${whyAgain(e)})` : ""}` },
    `${e.short}${isPart(e) ? " (part)" : ""}`);
}

function calCell(iso, d, c) {
  const { month, day } = state.cal, date = +iso.slice(8), exam = iso === c.exam_date;
  // The first of a month says which month it is, as does the first square when it belongs to the month before.
  const num = el("span", { class: "cal-num" }, date === 1 ? fmtDate(iso, { month: "short", day: "numeric" }) : String(date));
  const other = iso.slice(0, 7) === month ? "" : " other";
  if (!d && !exam) return el("div", { class: `cal-cell out${other}` }, el("span", { class: "cal-head" }, num));

  const items = el("span", { class: "cal-items" }), entries = exam ? [] : calEntries(d);
  const room = entries.length > CAL_ROOM ? CAL_ROOM - 1 : CAL_ROOM, more = entries.length - room;
  let [time, said, done] = exam ? ["", c.book ? "finish date" : "exam day"] : calTime(d, c);
  if (exam) items.append(el("span", { class: "cal-item exam" }, c.book ? "Finish date" : "Exam day"));
  items.append(...entries.slice(0, room).map(calItem));
  if (more > 0) items.append(el("span", { class: "cal-more" }, `+${more}`, el("span", { class: "word" }, " more")));
  if (entries.length) said = `${plural(entries.length, "item")}, ${said}`;
  const when = iso < c.today ? " past" : iso === c.today ? " today" : "";
  return el("button", { type: "button", class: `cal-cell${when}${other}`, "data-day": iso, onclick: () => pickDay(iso),
    tabindex: iso === calTab.at ? "0" : "-1", "aria-pressed": String(iso === day),
    "aria-label": `${iso === c.today ? "Today, " : ""}${longDate(iso)}: ${said}` },
  el("span", { class: "cal-head" }, num, done ? el("span", { class: "cal-sign" }, "✓") : null,
    el("span", { class: "cal-time" }, time)), items);
}

function renderMonth(c) {
  const { month, day } = state.cal, byDate = new Map(c.days.map((d) => [d.date, d])), grid = $("#calGrid");
  $("#calTitle").textContent = fmtDate(`${month}-01`, { month: "long", year: "numeric" });
  $("#calPrev").disabled = month <= c.first.slice(0, 7);
  $("#calNext").disabled = month >= c.exam_date.slice(0, 7);
  // Whole weeks, Monday first (as the plan's own weeks run), from the week the month starts in to the one it ends in.
  const [year, number] = month.split("-").map(Number), start = Date.UTC(year, number - 1, 1), end = Date.UTC(year, number, 0);
  const from = start - ((new Date(start).getUTCDay() + 6) % 7) * DAY_MS;
  const to = end + ((7 - new Date(end).getUTCDay()) % 7) * DAY_MS;
  // One stop for Tab in the whole month: the day the keyboard was on last, or else the one that is picked, or the first.
  const seen = (iso) => iso && utcOf(iso) >= from && utcOf(iso) <= to;
  calTab.at = [calTab.at, day].find(seen) || between(isoOf(start), c.first, c.exam_date);
  const cells = [], weekday = (t) => new Date(t).toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" });
  for (let i = 0; i < 7; i++) cells.push(el("div", { class: "cal-dow", "aria-hidden": "true" }, weekday(from + i * DAY_MS)));
  for (let t = from; t <= to; t += DAY_MS) cells.push(calCell(isoOf(t), byDate.get(isoOf(t)), c));
  const here = grid.contains(document.activeElement);
  grid.replaceChildren(...cells);
  if (here) grid.querySelector('[tabindex="0"]').focus({ preventScroll: true });

  const key = (how, sign, words) => el("span", {}, el("span", { class: `cal-item ${how}` }, sign), ` ${words}`);
  $("#calKey").replaceChildren(key("course", platformName(), c.book ? "on your own" : "in your course"),
    key("tutor", "Tutor", "with the tutor"),
    c.book ? key("exam", "Finish", "your finish date") : key("exam", "Exam", "timed, in one sitting"),
    key("done", "Done", "ticked off"));
}

function pickDay(iso) {
  state.cal.day = calTab.at = iso;
  renderCalendar();
  // On a phone the day's items are under the month, mostly out of sight: bring them up.
  $("#calDay").scrollIntoView({ block: "nearest", behavior: calm.matches ? "auto" : "smooth" });
}

// Shows the month `by` further, or with 0 today again.
function calMove(by) {
  const cal = state.cal, c = cal.data;
  if (!c?.exists) return;
  if (!by) {
    const today = between(c.today, c.first, c.exam_date);
    cal.month = today.slice(0, 7);
    pickDay(today);
    return;
  }
  const [year, month] = cal.month.split("-").map(Number);
  cal.month = between(isoOf(Date.UTC(year, month - 1 + by, 1)).slice(0, 7), c.first.slice(0, 7), c.exam_date.slice(0, 7));
  renderCalendar();
}

// The arrows go from day to day and from week to week, Home and End to the ends of a week, Page Up and Page Down to the same
// day of another month. What is picked stays until Enter or Space.
function calKeys(e) {
  const c = state.cal.data, at = e.target.closest("[data-day]")?.dataset.day;
  if (!at || e.ctrlKey || e.altKey || e.metaKey) return;
  const t = utcOf(at), weekday = (new Date(t).getUTCDay() + 6) % 7;
  const days = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7, Home: -weekday, End: 6 - weekday }[e.key];
  let to = days === undefined ? null : isoOf(t + days * DAY_MS);
  if (e.key === "PageUp" || e.key === "PageDown") {
    const [year, month, day] = at.split("-").map(Number), then = month - 1 + (e.key === "PageUp" ? -1 : 1);
    to = isoOf(Date.UTC(year, then, Math.min(day, new Date(Date.UTC(year, then + 1, 0)).getUTCDate())));
  }
  if (!to) return;
  e.preventDefault();
  calTab.at = between(to, c.first, c.exam_date);
  state.cal.month = calTab.at.slice(0, 7);
  renderMonth(c);
}

// ---------------------------------------------------------------------------
// The day that is picked, spelled out beside the month
// ---------------------------------------------------------------------------

function renderCalDay(c) {
  const iso = state.cal.day, d = c.days.find((x) => x.date === iso), said = dayText(iso, d, c);
  const rows = [{ key: "head", from: [iso, c.today, said], draw: () => el("div", {},
    el("h2", {}, iso === c.today ? `Today, ${longDate(iso)}` : longDate(iso)), el("p", {}, said)) }];
  if (d && iso !== c.exam_date) {
    const entries = calEntries(d), ahead = iso >= c.today, form = calTab.form === iso;
    if (entries.length) {
      rows.push({ key: "items", from: [iso, entries, state.plan?.provider],
        draw: () => el("ul", { class: "cal-list" }, ...entries.map((e) => el("li", {}, dayLine(e, false)))) });
    }
    if (iso === c.today) {
      rows.push({ key: "go", from: 0,
        draw: () => el("div", { class: "row" }, doButton("Go to today's plan", "go", () => showView("plan"))) });
    }
    // (The form stays as it is while it is open: something may be typed there.)
    if (ahead && state.plan?.exists) {
      rows.push({ key: "time", from: form ? iso : [iso, d.budget, d.custom], draw: () => dayTime(d, form) });
    }
    if (iso > c.today && entries.length) {
      rows.push({ key: "note", from: 0, draw: () => el("p", { class: "muted small" },
        "The days ahead are laid out again whenever you tick something off or miss a day, so this can move.") });
    }
  }
  drawRows($("#calDay"), rows);
}

function dayText(iso, d, c) {
  if (iso === c.exam_date) {
    const days = Math.round((utcOf(iso) - utcOf(c.today)) / DAY_MS), name = c.book ? "Your finish date" : "Exam day";
    const rest = days < 0 ? "" : c.book ? " The plan's work all comes before it." : " Nothing else is planned for it.";
    return `${name}${days > 0 ? `, ${plural(days, "day")} from today` : ""}.${rest}`;
  }
  const done = fmtMin(d.minutes_done), left = fmtMin(d.minutes_left);
  if (iso < c.today) return d.minutes_done ? `${done} of study ticked off.` : "Nothing was ticked off on this day.";
  if (iso === c.today && (d.minutes_left || d.minutes_done)) {
    return d.minutes_left ? `${left} to go${d.minutes_done ? `, ${done} done` : ""}.` : `All done for today: ${done}.`;
  }
  return d.minutes_left ? `${left} planned.` : d.budget ? "Nothing is planned." : "A day off.";
}

// How much time a day has, and a form to change it: for that day, or up to another one (a holiday, say).
function dayTime(d, open) {
  const show = (on) => {
    calTab.form = on ? d.date : null;
    renderCalDay(state.cal.data);
    if (on) $("#cdMin").select(); else $('#calDay [data-do="time"]')?.focus({ preventScroll: true });
  };
  if (!open) {
    return el("p", {}, d.budget ? `${fmtMin(d.budget)} of study time${d.custom ? ", for this day alone" : ""}. ` : "",
      doButton(d.budget ? "Change this day's time" : "Give this day some time", "time", () => show(true), { class: "link" }));
  }
  const box = (attrs) => el("input", { autocomplete: "off", "aria-describedby": "cdProblem", ...attrs });
  const min = box({ id: "cdMin", inputmode: "numeric", value: d.budget });
  const to = box({ id: "cdTo", type: "date", min: d.date, max: isoOf(utcOf(state.cal.data.exam_date) - DAY_MS) });
  const save = async (button, minutes) => {
    const c = state.cal.data, subject = state.subjectId, last = to.value || d.date;
    if (to.validity.badInput || last < d.date || last >= c.exam_date) { // (badInput: half a date)
      fieldProblem(to, `A day from ${fmtDate(d.date)} up to the last one before ${toDate(c)}.`);
      return;
    }
    const saved = await setDays(button, c.days.filter((x) => x.date >= d.date && x.date <= last), minutes);
    if (!saved || subject !== state.subjectId || calTab.form !== d.date) return; // (another day's may be open by now)
    if (state.cal.day === d.date) show(false); else calTab.form = null;
  };
  const quiet = (words, work) => doButton(words, null, work, { class: "ghost" });
  const form = el("form", { class: "fields", novalidate: "", oninput: () => clearProblems(form),
    onkeydown: (e) => { if (e.key === "Escape") show(false); },
    onsubmit: (e) => {
      e.preventDefault();
      const minutes = minutesOf(min, DAY_MOST);
      if (minutes === null) fieldProblem(min, "How many minutes?");
      else if (minutes !== undefined) save(form.querySelector("button"), minutes);
    } },
  el("label", {}, "Minutes that day ", min), el("label", {}, "Also the days up to ", to),
  el("div", {}, el("button", {}, "Save"), quiet("No time", (b) => save(b, 0)), quiet("The usual time", (b) => save(b, null)),
    quiet("Cancel", () => show(false))),
  el("p", { class: "problem", id: "cdProblem", role: "alert" }));
  return form;
}

function wireCalendar() {
  $("#calPrev").addEventListener("click", () => calMove(-1));
  $("#calNext").addEventListener("click", () => calMove(1));
  $("#calTodayBtn").addEventListener("click", () => calMove(0));
  $("#calGrid").addEventListener("keydown", calKeys);
  $("#calGrid").addEventListener("focusin", (e) => { calTab.at = e.target.closest("[data-day]")?.dataset.day || calTab.at; });
  $("#calEmptyBtn").addEventListener("click", (e) => (state.cal.data ? showView("plan") : act(e.currentTarget, loadCalendar)));
}
