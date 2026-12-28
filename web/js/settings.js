"use strict";

// ---------------------------------------------------------------------------
// Settings. A control in the dialog names the setting it changes (data-setting="rate"), and changes that one only. A new
// setting takes a control there, a default in base.js, and a line below if its value has to be put in words or if something
// has to happen at once when it changes.
// ---------------------------------------------------------------------------

const inSeconds = (ms) => `${ms / 1000} second${ms === 1000 ? "" : "s"}`;

// What a slider's value means: beside it, and as what a screen reader says for it.
const SETTING_WORDS = {
  rate: (v) => (v === 1 ? "normal" : `${v}×, ${v < 1 ? "slower" : "faster"} than normal`),
  silenceMs: inSeconds,
  thinkMs: inSeconds,
};

const SETTING_DOES = {
  voice: freshVoice,
  rate: freshVoice,
  mode: (mode) => { keepMic(mode); showMode(); restartListening(); },
  bargeIn: () => syncRecognition(),
  lang: hearAfresh,
  cloudSpeech: hearAfresh,
  voiceTimings: () => syncVoiceTimings(),
  reading: () => showReadingSize(),
};

function freshVoice() { // another voice, or another speed, deserves another try
  tts.failedUntil = 0;
  tts.warned = "";
}

function restartListening() {
  closeRecognition("stop");
  syncRecognition();
}

function hearAfresh() {
  if (listen.localStatus === "unavailable") listen.localLang = ""; // look again at what this device can do
  restartListening();
  showSpeechHint();
}

// Hands-free means an open mic, so choosing it opens the mic, unless the learner had muted it before they went over to
// holding a key. (During a pause the mic is off whatever happens: this is then how it will be on Resume.)
let micWas = { session: null, on: true };
function keepMic(mode) {
  if (!sessionOpen()) return;
  const on = state.paused ? state.micBeforePause : listen.on;
  if (mode === "ptt") { micWas = { session: state.sessionId, on }; return; }
  const next = micWas.session === state.sessionId ? micWas.on : true;
  if (state.paused) state.micBeforePause = next; else listen.on = next;
}

const settingControls = () => document.querySelectorAll("#settingsDlg [data-setting]");

function changeSetting(box) {
  const key = box.dataset.setting;
  const value = box.type === "checkbox" ? box.checked : box.type === "range" ? Number(box.value) : box.value;
  if (settings[key] === value) return;
  settings[key] = value;
  saveSettings(key);
  sayValue(box);
  SETTING_DOES[key]?.(value);
}

function showSetting(box) {
  const value = settings[box.dataset.setting];
  if (box.type === "checkbox") box.checked = value;
  else if (box.type === "radio") box.checked = box.value === value;
  else box.value = value;
  sayValue(box);
}

function sayValue(box) {
  const words = SETTING_WORDS[box.dataset.setting]?.(Number(box.value));
  if (!words) return;
  $(`#settingsDlg [data-words="${box.dataset.setting}"]`).textContent = words;
  box.setAttribute("aria-valuetext", words);
}

function openSettings() {
  fillLanguages();
  settingControls().forEach(showSetting);
  fillVoices();
  showMode();
  showSpeechHint();
  $("#termsInput").checked = settings.terms && termsSupported();
  $("#termsInput").disabled = !termsSupported();
  $("#termsHint").textContent = termsSupported() ? "" : "This browser can't do this. It takes Chrome on a computer, version 142 or later.";
  openDialog($("#settingsDlg"));
  showSpending();
}

function fillVoices() {
  const sel = $("#voiceSelect");
  sel.replaceChildren(...tts.voices.map((v) => el("option", { value: v.id },
    v.description ? `${v.name || v.id} (${v.description})` : v.name || v.id)));
  sel.value = ttsVoice();
  sel.disabled = $("#testVoiceBtn").disabled = !tts.available;
  const hint = tts.available ? "" : voiceOff();
  $("#voiceHint").textContent = hint;
  $("#voiceHint").classList.toggle("hidden", !hint);
  $("#rateInput").min = tts.minSpeed;
  $("#rateInput").max = tts.maxSpeed;
  showSetting($("#rateInput"));
}

const showMode = () => $("#handsfreeOnly").classList.toggle("hidden", settings.mode !== "handsfree");

// The languages speech recognition commonly knows, this browser's own first. One that was chosen before stays on the list.
const LANGUAGES = ["en-US", "en-GB", "en-AU", "en-CA", "en-IN", "en-IE", "en-NZ", "en-ZA", "de-DE", "es-ES", "es-MX", "es-US",
  "fr-FR", "fr-CA", "hi-IN", "id-ID", "it-IT", "ja-JP", "ko-KR", "nl-NL", "pl-PL", "pt-BR", "pt-PT", "ru-RU", "sv-SE", "th-TH",
  "tr-TR", "uk-UA", "vi-VN", "zh-CN", "zh-TW"];

function fillLanguages() {
  const own = navigator.languages.filter((l) => /^[a-z]{2,3}-[A-Z]{2}$/.test(l));
  const names = new Intl.DisplayNames(["en"], { type: "language", languageDisplay: "standard" });
  const nameOf = (code) => { try { return names.of(code); } catch { return code; } }; // one typed in when this was a text box
  const others = LANGUAGES.map((code) => [code, nameOf(code)]).sort((a, b) => a[1].localeCompare(b[1])).map(([code]) => code);
  $("#langInput").replaceChildren(...[...new Set([...own, settings.lang, ...others])]
    .map((code) => el("option", { value: code }, nameOf(code))));
}

// Where your voice is turned into text, under the switch for the online service.
function showSpeechHint() {
  const lang = settings.lang || "en-US", here = $("#langInput").selectedOptions[0]?.textContent || lang;
  let text;
  if (!SR) text = "This browser has no speech recognition: type instead.";
  else if (!localSupported()) {
    text = settings.cloudSpeech
      ? "This browser can't recognise speech on the device, so it sends your voice to its online service."
      : "This browser can't recognise speech on the device, so the mic stays off. Type, or use Chrome on a computer, version 139 or later.";
  } else if (listen.localLang === lang && listen.localStatus === "available") {
    text = "Now: your speech is recognised on this device, and your voice doesn't leave it.";
  } else if (listen.localLang === lang && listen.localStatus === "unavailable") {
    text = settings.cloudSpeech
      ? `Now: this device can't recognise ${here}, so the browser's online service does.`
      : `Now: this device can't recognise ${here}, so the mic stays off.`;
  } else {
    text = "Now: your speech is recognised on this device. A language pack is downloaded once, when the mic first starts.";
  }
  $("#speechHint").textContent = text;
}

// ---------------------------------------------------------------------------
// What it costs: this session in the header, this month and last month in Settings
// ---------------------------------------------------------------------------

const count = (n) => Math.round(n || 0).toLocaleString();

// u: what this session has used so far, as the server counts it.
function showUsage(u) {
  state.usage = u;
  renderUsage();
}

function renderUsage() {
  const u = state.usage, tokens = u ? u.input + u.cache_read + u.cache_write + u.output : 0;
  $("#costBtn").classList.toggle("hidden", !tokens);
  if (!tokens) { costPopup.close(); return; }
  // On a model the app has no price for the cost isn't known: how many tokens there were is then all it can say.
  const sum = u.cost > 0 ? inDollars(u.cost) : `${count(Math.ceil(tokens / 1000))}k tokens`;
  if ($("#costSum").textContent !== sum) $("#costSum").textContent = sum;
  if (costPopup.shown()) spellOutCost();
}

function spellOutCost() {
  const u = state.usage, unpriced = u.unpriced_models?.join(" and ");
  const row = (what, amount, note) => el("div", { class: "cost-row" }, el("span", {}, what), el("b", {}, amount),
    note ? el("span", { class: "muted small" }, note) : null);
  const sum = u.cost < 0.01 ? "Under 1 cent" : `About ${inDollars(u.cost)}`;
  $("#costRows").replaceChildren(...[
    el("p", { class: "cost-head" }, u.cost > 0 ? `${sum} so far in this session` : "This session so far"),
    row("Sent to Claude", `${count(u.input + u.cache_read + u.cache_write)} tokens`,
      u.cache_read ? `${count(u.cache_read)} of them were read back from its memory, which costs much less.` : ""),
    row("Written by Claude", `${count(u.output)} tokens`),
    tts.chars ? row("Spoken by the voice", `${count(tts.chars)} characters`,
      "Since this page was opened. ElevenLabs bills these: they aren't in the dollars.") : null,
    u.unpriced ? el("p", { class: "muted small" },
      `${count(u.unpriced)} tokens went to ${unpriced ? `${unpriced}, which` : "a model"} this app has no price for. `
      + "They aren't in the dollars either.") : null,
  ].filter(Boolean));
}

function openSpending() {
  costPopup.close(true);
  openSettings();
  $("#spending").scrollIntoView({ block: "start" });
  $("#spendingTitle").focus({ preventScroll: true });
}

const SPENT_ON = { session: "Sessions", scan: "Reading scanned pages", draft: "Drafting course maps" };

async function showSpending() {
  const box = $("#spendingBox"), limit = $("#monthLimit");
  const line = (text, ...more) => el("p", { class: "muted small" }, text, ...more);
  const sums = (...amounts) => el("dl", { class: "sums" }, ...["Today", "This month", "Last month"].map((what, i) =>
    el("div", {}, el("dt", {}, what), el("dd", {}, amounts[i] ?? "…"))));
  const source = line("Claude only, worked out from list prices. The Claude Console shows what was billed, and ElevenLabs bills "
    + "the voice itself.");
  // It takes up its room from the start, so that nothing below it moves under the pointer once the sums are in.
  if (!box.childElementCount) box.replaceChildren(sums(), source);
  limit.disabled = true; // until it is known what was set
  fieldProblem(limit, "");
  let c;
  try {
    c = await api("/api/costs?months=2");
  } catch (err) {
    box.replaceChildren(line(`It can't be added up just now. ${plain(err)} The Claude Console shows what was billed.`));
    return;
  }
  const [here, last] = c.months; // (as the server counts them: a day goes on until four in the morning, and so does a month)
  const on = Object.entries(here.by).filter(([, d]) => d > 0)
    .map(([kind, d]) => `${SPENT_ON[kind] || kind} ${inDollars(d)}`);
  box.replaceChildren(sums(...[c.today, here.cost, last?.cost || 0].map(inDollars)), ...[
    on.length > 1 ? line(`This month: ${on.join(", ")}.`) : null,
    c.unpriced?.length ? line(`Some of it is missing: this app has no price for ${c.unpriced.join(" or ")}.`) : null,
    source,
  ].filter(Boolean));
  limit.value = c.limit ?? "";
  limit.disabled = false;
}

// How much a month may cost before they are told. The server keeps it, so it holds on every device.
async function saveLimit() {
  const box = $("#monthLimit"), dollars = Number(box.value.replace(/[$\s]|,(?=\d{3})/g, ""));
  if (fieldProblem(box, dollars >= 0 && dollars <= 100000 ? "" : "An amount in dollars, like 30.")) return;
  const save = () => api("/api/costs/limit", { method: "PUT", json: { dollars: dollars || null } });
  await save().catch((err) => notify(`The amount for a month wasn't saved. ${plain(err)}`, { kind: "error",
    again: async () => { await save(); box.value = dollars || ""; } })); // (it shows what is kept, if they have opened this again)
}

// Once this month has cost more than that: { say, about: which month and which amount }. Until then null.
async function monthOver() {
  const c = await api("/api/costs?months=1").catch(() => null), now = c?.months[0];
  if (!c?.limit || now.cost <= c.limit) return null;
  return { about: `${now.month} ${c.limit}`,
    say: `This month has cost about ${inDollars(now.cost)} so far, more than the ${inDollars(c.limit)} you set in Settings.` };
}

let costPopup = null;

function wireSettings() {
  $("#settingsBtn").addEventListener("click", openSettings);
  // (A select or a switch sends both. The second finds nothing left to change.)
  for (const type of ["input", "change"]) {
    $("#settingsDlg").addEventListener(type, (e) => { if (e.target.dataset.setting) changeSetting(e.target); });
  }
  $("#testVoiceBtn").addEventListener("click",
    () => speakWhole("Let's look at this together. What do you think the first step is?"));
  $("#termsInput").addEventListener("change", (e) => setTerms(e.target.checked)); // it may turn out not to work here
  costPopup = popup($("#costBtn"), $("#costBox"), async () => {
    spellOutCost();
    $("#costOver").textContent = (await monthOver())?.say || "";
  });
  $("#monthBtn").addEventListener("click", openSpending);
  $("#monthLimit").addEventListener("change", saveLimit);
  const wrongAmount = () => $("#monthLimit").matches('[aria-invalid="true"]');
  $("#settingsDlg form").addEventListener("submit", (e) => { // Done, or Enter: not with an amount that wasn't taken
    if (wrongAmount()) { e.preventDefault(); $("#monthLimit").focus(); }
  });
  $("#settingsDlg").addEventListener("close", () => { // (Escape, or a press beside it)
    if (wrongAmount()) notify("The amount for a month wasn't saved. It has to be in dollars, like 30.", { kind: "error" });
  });
  // Switched off here, M is a key like any other: it doesn't get as far as the microphone (listening.js).
  document.addEventListener("keydown", (e) => {
    if (!settings.mKey && e.key.toLowerCase() === "m") e.stopPropagation();
  }, true);
}
