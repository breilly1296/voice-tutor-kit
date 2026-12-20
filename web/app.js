"use strict";

const $ = (sel) => document.querySelector(sel);
const STATUSES = ["Not started", "In progress", "Practised with support", "Demonstrated", "Retention confirmed"];

// ---------------------------------------------------------------------------
// State and settings
// ---------------------------------------------------------------------------

const state = {
  subjects: [],
  subjectId: localStorage.getItem("tutor.subject") || null,
  detail: null,
  sessionId: null,
  ai: "Claude",           // who answers: Claude, or the provider set in its place (Settings, API keys)
  ended: false,
  paused: false,          // the learner pressed Pause: the clock is stopped, the mic is closed, the tutor is quiet
  endShownAt: 0,          // when End session took Start's place: a tap just after that was meant for Start
  clock: { base: 0, at: 0 },  // the session clock: seconds on it when it was last set, and when that was
  micBeforePause: false,  // whether the mic was on when Pause was pressed, to put it back on Resume
  keysEditable: false,    // this is the app on your own computer: its keys can be put in on the page (see openKeys)
  unheard: false,         // Pause cut the tutor's reply short (or came before it): it is said again on Resume
  busy: false,
  pending: "",            // learner speech captured while the tutor was still replying
  pendingFiles: [],       // ids of files attached to that speech
  pendingOverlap: false,  // that speech came before they had heard the reply (it is often the end of their last turn)
  listening: false,       // the tutor chose to stay quiet and listen: wait longer before sending what they say
  replyShown: false,      // some of the reply on its way has reached the page (shown, and soon spoken)
  interruptedAfter: "",   // the sentence the tutor was saying when cut off
  boards: [],
  boardIdx: -1,
  lastReply: "",
  usageText: "",
  usageShort: "",         // the same, cut to the cost, for a narrow screen
  jobsTimer: null,
  plan: null,
  planAll: null,
  cal: { data: null, month: null, day: null },  // the Calendar tab: the plan's days, the month shown ("2026-12"), the day picked
  course: null,   // the subject's course map as saved, with what the planner makes of it
  openScore: null,        // the plan item whose score form is open
};

// cloudSpeech: whether the browser may send your voice to its online speech service (Google's in Chrome,
// Microsoft's in Edge, Apple's in Safari) when it can't recognise speech on this device. Off: the mic stays off.
const DEFAULTS = { voice: "", rate: 1.0, mode: "handsfree", silenceMs: 1800,
  thinkMs: 6000, bargeIn: false, lang: "en-US", terms: false, cloudSpeech: false, voiceTimings: false };
const settings = { ...DEFAULTS, ...JSON.parse(localStorage.getItem("tutor.settings") || "{}") };
for (const gone of ["engine", "elevenVoice", "voiceURI"]) delete settings[gone]; // voice engines the app no longer has
const saveSettings = () => localStorage.setItem("tutor.settings", JSON.stringify(settings));

// ---------------------------------------------------------------------------
// Hosted behind Google's Identity-Aware Proxy (IAP), the sign-in expires now and then. IAP then answers
// background requests with 401 (it recognises them by X-Requested-With), and a small window renews it.
// Run locally, the app never answers 401, so none of this kicks in.
// ---------------------------------------------------------------------------

const nativeFetch = window.fetch.bind(window);
const IAP_REFRESH_URL = "/?gcp-iap-mode=DO_SESSION_REFRESH";
let signInRenewal = null;

function renewSignIn() {
  if (signInRenewal) return signInRenewal;
  signInRenewal = new Promise((resolve) => {
    const openWindow = () => window.open(IAP_REFRESH_URL, "iap-refresh", "width=520,height=640");
    let win = openWindow();
    if (!win) {
      // Popup blocked (it didn't come from a click): ask for one.
      const b = $("#banner");
      b.className = "banner info";
      b.textContent = "Your sign-in needs renewing. ";
      b.append(el("button", { class: "small primary", onclick: () => { win = openWindow(); } }, "Renew sign-in"));
    }
    const timer = setInterval(async () => {
      try {
        const r = await nativeFetch("/api/voice/status", { headers: { "X-Requested-With": "XMLHttpRequest" } });
        if (r.status === 401) return;
      } catch { return; }
      clearInterval(timer);
      if (win && !win.closed) win.close();
      banner("");
      resolve();
    }, 1500);
  }).finally(() => { signInRenewal = null; });
  return signInRenewal;
}

window.fetch = async (input, init = {}) => {
  const headers = new Headers(init.headers || {});
  headers.set("X-Requested-With", "XMLHttpRequest");
  const send = () => nativeFetch(input, { ...init, headers });
  const res = await send();
  if (res.status !== 401) return res;
  await renewSignIn();
  return send(); // IAP stopped the request before it reached the app, so sending it again is safe
};

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

// The server's explanation of a refused request, in words. (For a request it couldn't read at all, the
// explanation is a list of problems rather than a sentence.)
async function errorText(res) {
  // Refused before it reached the app, by Cloud Run's limit on one request (the local server has none).
  if (res.status === 413) return "That's too big to upload in one go: the hosted app takes at most 32 MB at a time. "
    + "Add files one at a time, or see docs/hosting-google-cloud.md for bigger PDFs.";
  let detail;
  try { detail = (await res.json()).detail; } catch { /* not JSON */ }
  if (Array.isArray(detail)) detail = detail.map((d) => (d && d.msg) || JSON.stringify(d)).join("; ");
  return (typeof detail === "string" && detail) || res.statusText || `Error ${res.status}`;
}

async function api(path, opts = {}) {
  const init = { ...opts };
  if (opts.json !== undefined) {
    init.body = JSON.stringify(opts.json);
    init.headers = { "Content-Type": "application/json" };
  }
  const res = await fetch(path, init);
  if (!res.ok) throw Object.assign(new Error(await errorText(res)), { status: res.status });
  return res.json();
}

// The session in progress is remembered, so a reloaded page (or a phone that dropped it) can pick it back up.
const rememberSession = () => localStorage.setItem("tutor.session", JSON.stringify({ id: state.sessionId }));
const forgetSession = () => localStorage.removeItem("tutor.session");

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v);
  }
  for (const c of children) if (c != null) node.append(c);
  return node;
}

function banner(msg, kind = "error") {
  const b = $("#banner");
  if (!msg) { b.classList.add("hidden"); return; }
  b.textContent = msg;
  b.className = `banner ${kind === "info" ? "info" : ""}`;
}

const statusClass = (s) => "st-" + s.replace(/\s+/g, "-");

// ---------------------------------------------------------------------------
// Speech output, one sentence at a time. In an ElevenLabs voice, each sentence's audio arrives as a stream of raw
// samples and is played through Web Audio a piece at a time as it comes, so the tutor starts talking well before
// ElevenLabs has finished the sentence. Without an ElevenLabs key (or when one is picked in Settings), the tutor
// speaks in a free voice instead: one of the browser's own (see "Free voices" below).
// ---------------------------------------------------------------------------

// spoken: what this reply has said so far, sent with each sentence so the voice carries on in the same tone.
const speech = { queue: [], buffer: "", current: null, lastSentence: "", streamDone: true, muteTurn: false, spoken: "" };
// Voice state. The API key stays on the server; the browser only receives audio.
const tts = { available: false, voices: [], defaultVoice: "", minSpeed: 0.7, maxSpeed: 1.2, failedUntil: 0,
              warned: "", error: "", chars: 0,
              shown: "" };  // the voice the list in Settings was last showing (see readSettings)
const audioCache = new Map(); // recent sentences' audio, so Repeat and Test voice don't pay twice
const PREFETCH = 3;           // sentences synthesised ahead of the one playing
const LEAD = 0.25;            // seconds of a sentence in hand before it starts, so a slow network doesn't stutter it
let audioCtx = null;

function audio() {
  if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  return audioCtx;
}

// A browser (an iPhone above all) lets sound play only once a tap or key press has started it, and the tutor's
// replies arrive later, after a request. So any tap or key press while sound isn't allowed starts the audio and
// plays a moment of silence. An iPhone stops it again after a call or a while in the background: the next tap
// starts it again.
function unlockAudio() {
  const ctx = audio();
  if (ctx.state === "running") return;
  ctx.resume().catch(() => { /* refused: the next tap tries again */ });
  const blank = ctx.createBufferSource();
  blank.buffer = ctx.createBuffer(1, 1, 22050);
  blank.connect(ctx.destination);
  blank.start();
}
for (const type of ["touchend", "click", "keydown"]) document.addEventListener(type, unlockAudio, true);

// Raw 16-bit little-endian samples as a playable buffer.
function pcmBuffer(bytes, rate) {
  const n = bytes.length >> 1, buf = audio().createBuffer(1, n, rate), out = buf.getChannelData(0);
  const view = new DataView(bytes.buffer, bytes.byteOffset, n * 2);
  for (let i = 0; i < n; i++) out[i] = view.getInt16(i * 2, true) / 32768;
  return buf;
}

function joinBuffers(parts, rate) {
  const n = parts.reduce((sum, p) => sum + p.length, 0);
  if (!n) return null;
  const whole = audio().createBuffer(1, n, rate), out = whole.getChannelData(0);
  let at = 0;
  for (const p of parts) { out.set(p.getChannelData(0), at); at += p.length; }
  return whole;
}

// The voice chosen in Settings, or the server's default until one is (or if the chosen one is gone).
const ttsVoice = () => (tts.voices.some((v) => v.id === settings.voice) ? settings.voice : tts.defaultVoice);

// Free voices: the ones the browser has for reading text aloud, which need no account and cost nothing. Some are
// made on this computer; others ("online") by the browser's maker, which is then sent the tutor's words. Picked in
// Settings like any voice (kept as "free:" and the voice's own name for itself). With no ElevenLabs voice to use,
// the tutor speaks in one unasked, and then only in one made on this computer.
const FREE = "free:";
const synth = window.speechSynthesis || null;
const free = { voices: [] };

// The language spoken in the sessions of the subject on show: its own, if it has one (language practice),
// otherwise the one in Settings. The microphone and the free voices go by this.
const speechLang = () => state.detail?.subject?.language || settings.lang || "en-US";

// The kinds of subject other than a course and a book club (tutor/kinds.py), in the page's words: what the box
// above the conversation asks for, and what "About it" is for when one is made.
const KINDS = {
  language: { focus: "What to talk about or practise (optional), e.g. ordering in a restaurant, or the past tense",
    about: "Your level, why you're learning it, what you find hard…" },
  interview: { focus: "What to practise (optional), e.g. behavioural questions, or a full mock interview",
    about: "The role or exam, who it's with, the date, what worries you…" },
  "teach-back": { focus: "What you'll explain (optional), e.g. how deferred tax arises",
    about: "The course or subject you're studying, and the exam if there is one…" },
  rehearsal: { focus: "What to run (optional), e.g. the whole talk, or just the opening",
    about: "What the talk is, who it's for, how long you have, the date…" },
};

function loadFreeVoices() {
  if (!synth) return;
  const want = speechLang().toLowerCase(), base = want.split("-")[0];
  const rank = (v) => (v.lang.toLowerCase().replace("_", "-") === want ? 0 : 1) + (v.localService ? 0 : 2);
  free.voices = synth.getVoices().filter((v) => v.lang.toLowerCase().startsWith(base))
    .sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
}
// The browser's list comes a moment after the page opens. Resolved once it has (or isn't going to).
const freeReady = new Promise((resolve) => {
  if (!synth) { resolve(); return; }
  loadFreeVoices();
  if (free.voices.length) { resolve(); return; }
  synth.addEventListener("voiceschanged", () => { loadFreeVoices(); resolve(); }, { once: true });
  setTimeout(resolve, 2000);
});
synth?.addEventListener("voiceschanged", () => {
  loadFreeVoices();
  if ($("#settingsDlg").open) fillVoices();
});

// The free voice to speak in: the one picked in Settings, else the first made on this computer.
function freeVoice() {
  const picked = settings.voice.startsWith(FREE) && free.voices.find((v) => FREE + v.voiceURI === settings.voice);
  return picked || free.voices.find((v) => v.localService) || null;
}
const elevenReady = () => tts.available && Date.now() >= tts.failedUntil && !!ttsVoice();
// Which voice speaks: "free" if one was picked, or if there is no ElevenLabs voice to use at all; "eleven"; or
// none (ElevenLabs is having a problem that will pass, or this browser has no voice: the reply is shown, not spoken).
function voiceEngine() {
  if (settings.voice.startsWith(FREE) && freeVoice()) return "free";
  if (elevenReady()) return "eleven";
  return !tts.available && freeVoice() ? "free" : "";
}
const useVoice = () => !!voiceEngine();
const ttsSpeed = () => Math.min(tts.maxSpeed, Math.max(tts.minSpeed, settings.rate));
const isSpeaking = () => !!speech.current || speech.queue.length > 0;

function cleanForSpeech(text) {
  return text.replace(/[*_#`|>~]/g, "").replace(/\s+/g, " ").trim();
}

function enqueue(text) {
  speech.queue.push({ text, previous: speech.spoken.slice(-400) });
  speech.spoken = `${speech.spoken} ${cleanForSpeech(text)}`.trim().slice(-400);
}

function speakDelta(delta) {
  speech.buffer += delta;
  // Peel off complete sentences so speech starts before the reply finishes streaming.
  const re = /^([\s\S]*?[.!?…]["'”’)\]]*)\s+/;
  let m;
  while ((m = speech.buffer.match(re))) {
    if (m[1].trim()) enqueue(m[1].trim());
    speech.buffer = speech.buffer.slice(m[0].length);
  }
  prefetch();
  pump();
}

function flushSpeech() {
  if (speech.buffer.trim() && !speech.muteTurn) enqueue(speech.buffer.trim());
  speech.buffer = "";
  prefetch();
  pump();
}

// One sentence's audio as it arrives: the pieces so far (each a playable buffer), whether it has all come, and
// what went wrong if it didn't. The player sets onchange to hear of each new piece.
function fetchAudio(item) {
  const voice = ttsVoice();
  const speed = ttsSpeed();
  const text = cleanForSpeech(item.text);
  const key = `${voice}|${speed}|${text}`;
  const a = { parts: [], seconds: 0, done: false, error: null, onchange: null };
  const cached = audioCache.get(key);
  if (cached) {
    Object.assign(a, { parts: [cached], seconds: cached.duration, done: true });
    return a;
  }
  item.ctrl = new AbortController();
  (async () => {
    const r = await fetch("/api/voice/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, voice, speed, previous_text: item.previous || "" }),
      signal: item.ctrl.signal,
    });
    if (!r.ok) {
      const e = await r.json().catch(() => ({}));
      throw Object.assign(new Error(e.detail || `Voice error ${r.status}`), { status: e.status, code: e.code, retryAfter: e.retry_after });
    }
    const rate = Number(/rate=(\d+)/.exec(r.headers.get("Content-Type") || "")?.[1]) || 24000;
    const reader = r.body.getReader();
    let odd = null; // a byte left over when a piece ends half way through a sample
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      let bytes = value;
      if (odd) {
        bytes = new Uint8Array(value.length + 1);
        bytes.set(odd);
        bytes.set(value, 1);
        odd = null;
      }
      if (bytes.length % 2) { odd = bytes.slice(-1); bytes = bytes.subarray(0, bytes.length - 1); }
      if (!bytes.length) continue;
      const part = pcmBuffer(bytes, rate);
      a.parts.push(part);
      a.seconds += part.duration;
      a.onchange?.();
    }
    tts.chars += text.length;
    renderUsage();
    const whole = joinBuffers(a.parts, rate);
    if (whole) {
      audioCache.set(key, whole);
      if (audioCache.size > 60) audioCache.delete(audioCache.keys().next().value);
    }
  })().catch((err) => { a.error = err; }).finally(() => { a.done = true; a.onchange?.(); });
  return a;
}

function prefetch() {
  if (voiceEngine() !== "eleven") return; // a free voice makes its sound as it speaks
  for (const item of [speech.current, ...speech.queue].filter(Boolean).slice(0, PREFETCH)) {
    if (!item.audio) item.audio = fetchAudio(item);
  }
}

// While the mic is open, iOS routes sound as for a phone call: quiet, through the earpiece. So while the tutor
// talks with the mic shut (no headphones), ask Safari (16.4 and later) for ordinary playback, and hand the choice
// back to the browser whenever the mic is about to listen. Browsers without this setting skip it.
function setAudioSession(type) {
  if (!navigator.audioSession || navigator.audioSession.type === type) return;
  try { navigator.audioSession.type = type; } catch { /* refused here: leave it as it is */ }
}

function pump() {
  if (speech.current) return;
  if (!useVoice()) speech.queue = []; // no voice for now: the reply is shown, not spoken
  if (!speech.queue.length) {
    if (speech.streamDone) onSpeechIdle();
    return;
  }
  const item = speech.queue.shift();
  speech.current = item;
  speech.lastSentence = item.text;
  updateVoiceUI();
  syncRecognition();
  if (!settings.bargeIn) setAudioSession("playback"); // the mic has just been shut for this
  prefetch();
  if (voiceEngine() === "free") playFree(item);
  else playAudio(item);
}

// A sentence in a free voice. The browser says when it has finished, though not always (Chrome now and then
// forgets to): so it is also asked every half second whether it is still speaking, and if it has stopped, or has
// been at one sentence far too long, the tutor moves on rather than leave the mic shut for ever.
function playFree(item) {
  const text = cleanForSpeech(item.text);
  const u = (item.utterance = new SpeechSynthesisUtterance(text));
  const voice = freeVoice();
  if (voice) { u.voice = voice; u.lang = voice.lang; }
  u.rate = ttsSpeed();
  const startedAt = performance.now();
  let began = 0;
  const done = () => {
    u.onstart = u.onend = u.onerror = null;
    clearInterval(item.watch);
    finish(item);
  };
  u.onstart = () => { began = performance.now(); };
  u.onend = done;
  u.onerror = (e) => {
    if (e.error === "not-allowed") banner("The browser blocked sound until you click on the page. Click anywhere and the voice will work.", "info");
    done();
  };
  item.watch = setInterval(() => {
    const now = performance.now();
    const quiet = !synth.speaking && !synth.pending && now - (began || startedAt) > 1500;
    if (quiet || now - startedAt > 15000 + text.length * 200) { synth.cancel(); done(); }
  }, 500);
  synth.resume(); // (a browser can be left paused by another page)
  synth.speak(u);
}

function finish(item) {
  if (speech.current !== item) return; // a cancelled sentence finishing late
  speech.current = null;
  pump();
}

// Plays a sentence's pieces back to back as they arrive. A sentence with no audio (the service refused it, the network
// failed) is skipped: it is on the screen, and the tutor carries on with the next one. One cut short plays what
// came.
function playAudio(item) {
  const a = item.audio || (item.audio = fetchAudio(item));
  const ctx = audio();
  const sources = (item.sources = []);
  let next = 0;    // the next piece to schedule
  let until = 0;   // when the pieces scheduled so far run out, in the audio clock's time
  let playing = 0; // pieces scheduled that haven't finished
  const step = () => {
    if (speech.current !== item) return;
    // The first piece waits for a little in hand (unless that is all there is), so a slow network doesn't stutter it.
    if (next === 0 && !a.done && a.seconds < LEAD) return;
    while (next < a.parts.length) {
      const src = ctx.createBufferSource();
      src.buffer = a.parts[next++];
      src.connect(ctx.destination);
      until = Math.max(until, ctx.currentTime + 0.03); // a piece that came late starts as soon as it can
      src.start(until);
      until += src.buffer.duration;
      playing++;
      src.onended = () => { playing--; step(); };
      sources.push(src);
    }
    if (a.done && !playing) {
      a.onchange = null;
      if (a.error && !next) voiceFailed(a.error);
      finish(item);
    }
  };
  a.onchange = step;
  if (ctx.state !== "running") {
    ctx.resume().catch(() => {});
    // Sound not allowed yet (no tap since the page opened, or an iPhone that stopped it): say so rather than wait
    // for ever with the mic shut.
    setTimeout(() => {
      if (speech.current !== item || ctx.state === "running") return;
      banner("The browser blocked sound until you click on the page. Click anywhere and the voice will work.", "info");
      silence(item);
      finish(item);
    }, 1500);
  }
  step();
}

// Stops a sentence's sound at once, and anything that would follow it.
function silence(item) {
  if (!item) return;
  if (item.utterance) {
    item.utterance.onstart = item.utterance.onend = item.utterance.onerror = null;
    clearInterval(item.watch);
    synth.cancel();
  }
  if (item.audio) item.audio.onchange = null;
  for (const src of item.sources || []) {
    src.onended = null;
    try { src.stop(); } catch { /* not started */ }
  }
}

function voiceFailed(err) {
  // A rejected key or a missing model won't fix itself mid-session; a limit reached passes in a while, and a
  // network or server hiccup may be gone by the next sentence.
  const lasting = [401, 403, 404].includes(err.status);
  // A limit reached: wait as long as the service asked (within reason), or half a minute if it didn't say.
  const wait = err.status === 429 ? Math.min(120, Math.max(5, err.retryAfter || 30)) : 0;
  tts.failedUntil = Date.now() + (lasting ? 1e12 : wait * 1000);
  if (tts.warned !== err.message) {
    tts.warned = err.message;
    const after = lasting ? "" : wait ? ` Replies are shown without sound for ${wait} seconds.` : " Skipped that sentence.";
    banner(`${err.message}${after}`, lasting ? "error" : "info");
  }
}

function stopSpeaking() {
  if (!isSpeaking() && !speech.buffer) return;
  state.interruptedAfter = speech.lastSentence;
  for (const item of [speech.current, ...speech.queue]) item?.ctrl?.abort();
  silence(speech.current);
  speech.queue = [];
  speech.buffer = "";
  speech.current = null;
  if (state.busy) speech.muteTurn = true; // don't speak the rest of this reply
  onSpeechIdle();
}

function onSpeechIdle() {
  updateVoiceUI();
  syncRecognition();
}

function speakWhole(text) {
  stopSpeaking();
  speech.spoken = "";
  state.interruptedAfter = "";
  speech.muteTurn = false;
  speech.streamDone = true;
  speakDelta(text + " ");
  flushSpeech();
}

const voiceOff = () => {
  // ElevenLabs is set up but not working: say why, and what the tutor does meanwhile.
  if (tts.error && freeVoice()) return `The ElevenLabs voice isn't working: ${tts.error} Meanwhile the tutor speaks in one of this browser's free voices.`;
  const why = tts.error || (state.keysEditable
    ? "this browser has no voice of its own, and there is no ElevenLabs key yet (Settings › API keys adds one)."
    : "add ELEVENLABS_API_KEY where the app is hosted, or to its .env file, and start it again.");
  return `The tutor's voice is off: ${why} Until then its replies are shown, not spoken.`;
};

async function loadVoices() {
  const st = await api("/api/voice/status").catch(() => null);
  if (!st) return; // the server isn't answering: other requests will say so
  tts.available = !!st.available;
  state.keysEditable = !!st.setup;
  tts.error = st.error || "";
  tts.voices = st.voices || [];
  tts.defaultVoice = st.default_voice || tts.voices[0]?.id || "";
  if (st.min_speed) { tts.minSpeed = st.min_speed; tts.maxSpeed = st.max_speed; }
  await freeReady;
  // Worth a banner: ElevenLabs set up and not working, or no voice at all. (Speaking in a free voice for want of
  // an ElevenLabs key is the ordinary way to use the app, and Settings says so.)
  if (!tts.available && (tts.error || !freeVoice()) && $("#banner").classList.contains("hidden")) {
    banner(voiceOff(), tts.error ? "error" : "info");
  }
  if ($("#settingsDlg").open) fillVoices();
}

// ---------------------------------------------------------------------------
// Speech input (Web Speech API: Chrome and Edge)
// ---------------------------------------------------------------------------

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const listen = { on: false, rec: null, running: false, finalText: "", interim: "", timer: null, pttHeld: false, pttSubmit: false,
  waitVisible: false,   // the browser refused the mic while the page was out of sight: start again when it's back
  heard: "",            // the words heard so far, as compared (see wordsOf)
  changedAt: 0,         // when those words last changed: the pause before sending counts from here
  graceUntil: 0,        // words still unfinished once the pause was over: sent as they are at this time
  localLang: "",        // the language on-device recognition was last checked for (see localSpeech)
  localStatus: "",      // and what the check found: "checking", "available" or "unavailable"
  repeatNoted: false,   // this turn's unfinished words came with a word repeated over and over (see collapseRepeats)
  taken: [] };          // when another tab or app took speech recognition from this page lately (see "aborted")

// A touch screen with no keyboard (a phone): labels name what to tap, not keys it doesn't have.
const touchScreen = () => matchMedia("(hover: none) and (pointer: coarse)").matches;
// An iPhone or iPad (iPadOS says it's a Mac, but a Mac has no touch screen). Every browser there is Safari inside.
const onIOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

function shouldListen() {
  if (!SR || !state.sessionId || state.ended || state.paused) return false;
  if (settings.mode === "ptt") return listen.pttHeld;
  if (!listen.on) return false;
  if (isSpeaking() && !settings.bargeIn) return false; // avoid transcribing the tutor's own voice
  return true;
}

function syncRecognition() {
  const want = shouldListen();
  if (want && !listen.running) startRecognition();
  else if (!want && listen.running && listen.rec) closeRecognition("stop");
  updateVoiceUI();
}

// Chrome doesn't always keep its side of a recognizer's life. Now and then one asked to stop as it was starting
// carries on, and one can run on and hear nothing. The page used to wait on it for ever, saying "Listening…"
// with nothing listening, until the mic was muted and unmuted (which starts a new one). Now it checks every
// second (checkRecognizer), and does that itself.
const START_MS = 5000;  // a recognizer that hasn't begun listening by then is replaced
const END_MS = 2500;    // one asked to stop that hasn't ended by then is aborted, and a second later forgotten
                        // (online, as in Safari, the last words can take longer to come: 6 s)
const FRESH_MS = 15000; // on the device, one that has heard nothing for this long is replaced by a new one
const LATE_MS = 1500;   // words still coming this long after a stop, while the tutor talks, are the tutor's

// Close the recognizer: stop() still delivers the words it has, abort() drops them. Every stop and abort goes
// through here, so an "aborted" the page didn't ask for is known to be another tab or app taking the mic.
function closeRecognition(how, restartNow = false) {
  const rec = listen.rec;
  if (!rec || rec.closingAt) return;
  rec.closingAt = performance.now();
  rec.restartNow = restartNow;
  try { rec[how](); } catch { /* not started after all: the check forgets it */ }
}

// A recognizer has finished, by its end event or because the page gave up waiting for it.
function recognizerGone(rec) {
  if (listen.rec !== rec) return; // one forgotten earlier, ending late
  listen.running = false;
  listen.rec = null;
  if (listen.pttSubmit) {
    listen.pttSubmit = false;
    submitSpeech("push-to-talk");
  }
  // Chrome ends continuous recognition on its own now and then; start again while we still want it. (Not while
  // the page is out of sight and was refused for that: it starts again when the page is back.)
  if (shouldListen() && !listen.waitVisible) setTimeout(syncRecognition, rec.restartNow ? 0 : 200);
  updateVoiceUI();
}

// Give up on a recognizer that isn't doing its job: nothing more of it is heard, and a new one starts.
function forgetRecognizer(rec, why) {
  micNote(`${why}: started a new one`);
  for (const k of ["onresult", "onerror", "onend", "onstart", "onaudiostart", "onspeechstart"]) rec[k] = null;
  try { rec.abort(); } catch { /* already gone */ }
  rec.restartNow = true;
  recognizerGone(rec);
}

function checkRecognizer() {
  const rec = listen.rec, now = performance.now();
  if (!rec) return;
  if (rec.closingAt) {
    const endMs = rec.local ? END_MS : 6000;
    if (now - rec.closingAt > endMs + 1000) forgetRecognizer(rec, "the recognizer didn't end when asked to");
    else if (now - rec.closingAt > endMs && !rec.aborted) {
      rec.aborted = true;
      try { rec.abort(); } catch { /* already gone */ }
    }
    return;
  }
  if (!rec.readyAt) {
    if (now - rec.startAt > START_MS) forgetRecognizer(rec, "the recognizer didn't start listening");
    return;
  }
  // Heard nothing for a while: start a new one, as muting and unmuting would, in case this one has gone deaf.
  // Only on the device, where starting again is quick and costs nothing; never with words waiting to be sent.
  if (rec.local && !listen.heard && !isSpeaking() && now - Math.max(rec.readyAt, rec.resultAt) > FRESH_MS) {
    micNote(`nothing heard for ${FRESH_MS / 1000} s: starting a new recognizer`);
    closeRecognition("abort", true);
  }
}
setInterval(checkRecognizer, 1000);

// What the mic did by itself, in the browser's console (and on the timings line when that is shown).
function micNote(text) {
  console.info(`[mic] ${text}`);
  if (settings.voiceTimings) $("#voiceTimings").textContent = `Mic: ${text}.`;
}

// Chrome lets one page at a time recognise speech: two tabs of the tutor would take the mic from each other,
// back and forth, and neither would hear much. A tab starting to listen tells the others, and they let it
// have the mic, except that a tab in sight doesn't give way to one out of sight: it answers, and that one gives way.
const micChannel = typeof BroadcastChannel === "function" ? new BroadcastChannel("tutor-mic") : null;
const announceMic = () => micChannel?.postMessage({ listening: true, visible: !document.hidden });
micChannel?.addEventListener("message", (e) => {
  if (!e.data?.listening || !(listen.on || listen.pttHeld)) return;
  if (!document.hidden && !e.data.visible) { announceMic(); return; }
  listen.on = false;
  listen.pttHeld = false;
  syncRecognition();
  banner(`The mic moved to the tutor in another tab or window. ${touchScreen() ? "Tap" : "Press"} the mic button to use it here.`, "info");
});

// Your voice is recognised on this device: the browser's on-device recognition (a recent Chrome or Edge, with a
// language pack downloaded once). Only if you allow it in Settings does a browser that can't do that send your
// voice to its online speech service instead; otherwise the mic stays off and you type.
const localSupported = () => !!(SR && typeof SR.available === "function" && "processLocally" in SR.prototype);

// Whether on-device recognition works for this language: "available", "unavailable", or "checking" while the
// browser is asked (and the language pack downloaded, the first time). The answer is kept, and listening starts
// once it comes.
function localSpeech(lang) {
  if (!localSupported()) return "unavailable";
  if (listen.localLang !== lang) {
    listen.localLang = lang;
    listen.localStatus = "checking";
    checkLocal(lang).then((status) => {
      if (listen.localLang !== lang) return; // the language changed meanwhile: that one is being checked
      listen.localStatus = status;
      if ($("#settingsDlg").open) showSpeechHint();
      syncRecognition();
    });
  }
  return listen.localStatus;
}

async function checkLocal(lang) {
  try {
    let status = await SR.available({ langs: [lang], processLocally: true });
    if (status === "downloadable" || status === "downloading") {
      banner(`Downloading on-device speech recognition for ${lang} (once). The mic starts when it's done.`, "info");
      status = (await SR.install({ langs: [lang], processLocally: true })) ? "available" : "unavailable";
      if (status === "available") banner("");
    }
    return status === "available" ? "available" : "unavailable";
  } catch (err) {
    console.warn("on-device speech recognition check failed", err);
    return "unavailable";
  }
}

function localOnlyMessage(lang) {
  const why = localSupported()
    ? `this browser couldn't set up on-device speech recognition for ${lang}`
    : "this browser can't recognise speech on the device (a recent Chrome or Edge can)";
  return `The mic is off: ${why}, and sending your voice to the browser's online speech service is turned off in `
    + "Settings. Type instead, press the mic button to try again, or allow the online service in Settings.";
}

function startRecognition() {
  const lang = speechLang();
  const local = localSpeech(lang);
  if (local === "checking") return; // listening starts when the check is done
  if (local !== "available" && !settings.cloudSpeech) {
    listen.on = false;
    banner(localOnlyMessage(lang));
    updateVoiceUI();
    return;
  }
  const rec = new SR();
  rec.lang = lang;
  rec.continuous = true;
  rec.interimResults = true;
  if (local === "available") rec.processLocally = true; // the audio stays on this device
  const withTerms = local === "available" && applyTerms(rec);
  // What checkRecognizer goes by: when it was started, began listening, last heard words, and was asked to close.
  Object.assign(rec, { local: local === "available", startAt: performance.now(), readyAt: 0, resultAt: 0, closingAt: 0 });
  vt.startAt = rec.startAt;
  vt.readyAt = vt.speechAt = vt.firstWordsAt = 0;
  vt.micReported = false;
  // (Safari may not say when the audio starts: there, starting is enough.)
  rec.onstart = () => { if (!rec.local && !rec.readyAt) rec.readyAt = performance.now(); };
  rec.onaudiostart = () => {
    rec.readyAt = vt.readyAt = performance.now();
    // Asked to stop before it had begun (the tutor started talking): Chrome may not have taken that in.
    if (rec.closingAt) try { rec.abort(); } catch { /* already gone */ }
  };
  rec.onspeechstart = () => { if (!vt.speechAt) vt.speechAt = performance.now(); };
  rec.onresult = (e) => {
    if (state.paused) return; // the last words of a sentence cut off by Pause arrive after it: they aren't sent
    // A recognizer asked to stop when the tutor began talking and still sending words well after: it didn't
    // stop, and what it hears is the tutor. (checkRecognizer ends it.)
    if (rec.closingAt && isSpeaking() && !settings.bargeIn && performance.now() - rec.closingAt > LATE_MS) return;
    rec.resultAt = performance.now();
    if (!rec.readyAt) rec.readyAt = rec.resultAt;
    let interim = "", final = false;
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const r = e.results[i];
      if (r.isFinal) { listen.finalText += r[0].transcript + " "; final = true; }
      else interim += r[0].transcript;
    }
    listen.interim = collapseRepeats(interim);
    if (listen.interim !== interim && !listen.repeatNoted) {
      listen.repeatNoted = true;
      micNote(`the recognizer's guess at unfinished words repeated itself${withTerms ? " (course terms on)" : ""}: shown once`);
      console.info("[mic] its guess was:", interim);
    }
    showDraft((listen.finalText + listen.interim).trim());
    if (settings.bargeIn && isSpeaking() && (listen.finalText + interim).trim()) stopSpeaking();
    // The pause before sending counts from the last time the words changed, not from the last event: the
    // recognizer marks words final a second or so after they were said, usually without changing them. It goes
    // by the guess as it came, repeats and all: one still growing means the recognizer is still hearing you, and
    // the words shown standing still meanwhile mustn't send half a sentence.
    const words = wordsOf(listen.finalText + interim);
    const now = performance.now();
    if (words !== listen.heard) {
      listen.heard = words;
      listen.changedAt = now;
      listen.graceUntil = 0;
      noteWords(now);
    }
    if (final) vt.finalAt = now;
    if (settings.mode === "handsfree") armSilenceTimer();
  };
  rec.onerror = (e) => {
    if (e.error === "aborted" && !rec.closingAt) {
      // Not asked for: another tab or app began recognising speech, and Chrome lets one page do that at a time.
      // The mic starts again when this one ends, which takes it back; if it keeps being taken, stop fighting
      // over it and say why.
      const now = performance.now();
      listen.taken = listen.taken.filter((t) => now - t < 20000).concat(now);
      micNote("another tab or app took speech recognition");
      if (listen.taken.length >= 4) {
        listen.taken = [];
        listen.on = false;
        banner("Another tab or app keeps taking speech recognition from this page (is the tutor open twice?). Close it, then press the mic button.");
      }
      return;
    }
    if (withTerms && e.error === "phrases-not-supported") {
      settings.terms = false;
      saveSettings();
      banner(`Recognising course terms didn't work in this browser (${e.error}), so it's off again. The mic carries on as before.`);
      return; // the recognizer ends, and starts again without them
    }
    if (local === "available" && (e.error === "language-not-supported" || (e.error === "service-not-allowed" && !document.hidden))) {
      // On-device recognition didn't work here after all. Never fall back to the online service unasked.
      listen.localStatus = "unavailable";
      if (!settings.cloudSpeech) {
        listen.on = false;
        banner(localOnlyMessage(lang));
      }
      return; // the recognizer ends, and starts again with the online service only if that's allowed
    }
    if ((e.error === "not-allowed" || e.error === "service-not-allowed") && document.hidden) {
      // Refused because the page is out of sight (a phone's screen locked, another app in front), not by the
      // learner: listen again when it's back, rather than switching the mic off and saying it's blocked.
      listen.waitVisible = true;
      return;
    }
    if (e.error === "not-allowed" || e.error === "service-not-allowed") {
      listen.on = false;
      banner(onIOS
        ? "The microphone or speech recognition is blocked. Allow the microphone for this site (Settings › Apps › Safari › Microphone, or the site's settings in Safari's address bar), and check that Dictation is on (Settings › General › Keyboard): Safari's speech recognition needs it. Then tap the mic button."
        : "Microphone access is blocked. Allow the microphone for this page (the icon in the address bar), then press the mic button.");
    } else if (e.error === "network") {
      banner("Speech recognition needs an internet connection (the browser sends audio to its speech service).");
    } else if (e.error === "audio-capture") {
      banner("No microphone was found.");
    }
  };
  rec.onend = () => recognizerGone(rec);
  try {
    setAudioSession("auto"); // as the browser would have it with the mic open (see setAudioSession)
    rec.start();
    listen.rec = rec;
    listen.running = true;
    announceMic();
  } catch (err) {
    console.warn("recognition start failed", err);
    if (err.name === "InvalidStateError") {
      // The browser says it's already listening, but this page isn't: try again shortly, rather than say
      // "Starting mic…" for ever.
      setTimeout(syncRecognition, 1000);
    } else {
      listen.on = false; // otherwise the label says "Starting mic…" for ever
      banner(`The microphone didn't start (${err.message}). Press the mic button to try again.`);
    }
  }
}

// Keep the screen on during a session: hands-free, nobody touches the phone, and a locked screen stops the mic
// and the voice. Let go when the session ends or is paused. The browser lets go by itself when the page is out
// of sight, so it's asked for again when the page is back.
const wake = { lock: null, asking: false };

async function syncWakeLock() {
  const want = !!state.sessionId && !state.ended && !state.paused && document.visibilityState === "visible";
  if (want && !wake.lock && !wake.asking && "wakeLock" in navigator) {
    wake.asking = true;
    try {
      const lock = await navigator.wakeLock.request("screen");
      lock.addEventListener("release", () => { if (wake.lock === lock) wake.lock = null; });
      wake.lock = lock;
      syncWakeLock(); // the session may have ended or paused while it was being asked for
    } catch { /* refused (low battery, say): the screen may lock as it did before */ }
    wake.asking = false;
  } else if (!want && wake.lock) {
    const lock = wake.lock;
    wake.lock = null;
    lock.release().catch(() => {});
  }
}

// Back in sight (the phone unlocked, the app switched back to): listen again if the mic should be on, and keep
// the screen on again.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") return;
  listen.waitVisible = false;
  syncRecognition();
});

// Safari on an iPhone doesn't shrink the page for the on-screen keyboard (Android does, told to by the viewport
// tag): it slides the whole page up, the header off the top, and can leave it there once the keyboard has gone.
// So while a text field has the keyboard, the page is sized to the part of the screen above it, and afterwards
// put back where it belongs. Pinch-zoom also shrinks the visible area, so that is left alone.
function fitKeyboard() {
  const vv = window.visualViewport, field = document.activeElement;
  const keyboard = !!vv && touchScreen() && vv.scale < 1.01 && vv.height < window.innerHeight - 100;
  const typing = !!field?.matches?.("input:not([type=range]):not([type=checkbox]):not([type=radio]), textarea");
  if (keyboard && typing && field.closest("dialog")) return; // a dialog floats over the page: Safari's own scrolling shows its field
  const height = keyboard && typing ? `${Math.round(vv.height)}px` : "";
  if (document.body.style.height !== height) document.body.style.height = height;
  if (window.scrollY || document.documentElement.scrollTop) window.scrollTo(0, 0);
  if (height) field.scrollIntoView({ block: "nearest" }); // a field low in a long view (a course map) stays in sight
}
if (window.visualViewport) {
  visualViewport.addEventListener("resize", fitKeyboard);
  // The keyboard closes after the field loses focus, and Safari settles the page after it: check once it has.
  document.addEventListener("focusout", () => setTimeout(fitKeyboard, 350));
}

// How long a pause sends what you said. Longer while the tutor is listening (it chose to say nothing because you
// were reading a question out or thinking aloud), so a pause to think doesn't hand it half a sentence.
const sendPauseMs = () => (state.listening ? Math.max(settings.thinkMs, settings.silenceMs) : settings.silenceMs);

// Course terms (Settings): on-device speech recognition can be told which words to expect, so that
// "accrual" stops coming through as "cruel". Off unless chosen; used only while speech is recognised on the device.
const termsSupported = () => !!(SR && typeof SR.available === "function" && window.SpeechRecognitionPhrase
  && "phrases" in SR.prototype);

const TERM_SKIP = new Set(("about above after again against also among and another any are because been before being "
  + "below between both but can could does doing down during each from further have having here into its itself just "
  + "more most much must not now off once only other our out over own same should some such than that the their them "
  + "then there these they this those through under until upon very was were what when where which while who whom "
  + "why will with within without would your part parts basic basics topic topics module section introduction overview "
  + "normal general other recording using").split(" "));

// The words this subject's tracker uses (its sections, modules and topics), as the terms to expect. Not the
// subject's description: that is ordinary prose, and favouring ordinary words only adds mistakes.
function subjectTerms() {
  const d = state.detail;
  if (!d) return [];
  const words = new Map();
  const add = (text) => {
    for (const raw of String(text || "").split(/[^A-Za-z'-]+/)) {
      const w = raw.replace(/^[-']+|[-']+$/g, "");
      const key = w.toLowerCase();
      if (w.length < 4 || TERM_SKIP.has(key) || words.has(key)) continue;
      words.set(key, /^[A-Z]{2,}$/.test(w) ? w : key); // acronyms (GAAP) as written
    }
  };
  add(d.subject?.name);
  for (const t of d.progress?.topics || []) { add(t.section); add(t.module); add(t.topic); }
  // A book club has no tracker: its files' names (a canto's title names who is in it) and its ideas instead.
  if (isDiscussion()) {
    for (const m of d.materials || []) add(m.name.replace(/\.[a-z0-9]+$/i, ""));
    for (const i of d.ideas || []) add(i.title);
  }
  return [...words.values()].slice(0, 300);
}

// Give a recognizer the subject's terms, when that's switched on and possible. True if it was.
function applyTerms(rec) {
  if (!settings.terms || !termsSupported()) return false;
  const terms = subjectTerms();
  if (!terms.length) return false;
  try {
    rec.processLocally = true;
    rec.phrases = terms.map((t) => new SpeechRecognitionPhrase(t, 3.0));
    return true;
  } catch (err) {
    console.warn("Course terms weren't applied", err);
    return false;
  }
}

// The Settings switch. Turning it on checks that this browser can recognise speech on the device for the chosen
// language, and downloads the language pack if it needs to (this needs the click, so it happens here).
async function setTerms(on) {
  const hint = $("#termsHint");
  if (on) {
    const lang = speechLang();
    try {
      let status = await SR.available({ langs: [lang], processLocally: true });
      if (status === "downloadable" || status === "downloading") {
        hint.textContent = "Downloading this language's speech recognition pack…";
        status = (await SR.install({ langs: [lang], processLocally: true })) ? "available" : "unavailable";
      }
      if (status !== "available") throw new Error(`on-device speech recognition isn't available for ${lang} here`);
      settings.terms = true;
      hint.textContent = `On: ${subjectTerms().length} terms from this subject's ${isDiscussion() ? "files and ideas" : "tracker"}.`;
    } catch (err) {
      settings.terms = false;
      $("#termsInput").checked = false;
      hint.textContent = `Couldn't turn this on: ${err.message}.`;
    }
  } else {
    settings.terms = false;
    hint.textContent = "";
  }
  saveSettings();
  closeRecognition("stop"); // it starts again with the new setting
}

// The words of a transcript as compared to tell whether something new was said: a final result that only adds
// punctuation or capitals to words already heard isn't new speech, and doesn't start the pause again.
const wordsOf = (text) => text.toLowerCase().replace(/[^\p{L}\p{N}']+/gu, " ").trim();

// The recognizer's guess at words still being said can get stuck, and give one word thirty times over until its
// final version of them comes a few seconds later, without the repeats. In that guess, a word or a phrase of up to
// three words coming three or more times in a row is shown once (and sent once, if the pause sends it unfinished).
// Words marked final are left as they are: "no, no, no" said and recognised keeps all three.
function collapseRepeats(text) {
  const words = text.split(/\s+/).filter(Boolean);
  const same = (a, b, n) => {
    for (let k = 0; k < n; k++) if (wordsOf(words[a + k]) !== wordsOf(words[b + k])) return false;
    return true;
  };
  const out = [];
  let changed = false;
  for (let i = 0; i < words.length;) {
    let n = 1, times = 1;
    for (; n <= 3; n++) {
      times = 1;
      while (i + (times + 1) * n <= words.length && same(i, i + times * n, n)) times++;
      if (times >= 3) break;
    }
    if (times >= 3) {
      out.push(...words.slice(i, i + n));
      i += times * n;
      changed = true;
    } else out.push(words[i++]);
  }
  return changed ? out.join(" ") : text;
}

// Words still unfinished when the pause is over usually get marked final within a moment: wait this long for that
// before sending them as they are. (Safari on an iPhone, reportedly, marks nothing final until the mic stops.)
const FINAL_GRACE_MS = 700;

// Send what was heard once the words have stayed the same for the pause set in Settings. Every recognizer event
// re-arms this, but only a change to the words moves the moment it goes off.
function armSilenceTimer() {
  clearTimeout(listen.timer);
  if (!listen.heard) return;
  // (The grace is only for words still unfinished: once they are final they go at once.)
  const due = Math.max(listen.changedAt + sendPauseMs(), listen.interim.trim() ? listen.graceUntil : 0);
  listen.timer = setTimeout(pauseOver, Math.max(0, due - performance.now()));
}

function pauseOver() {
  const unfinished = !!listen.interim.trim();
  if (unfinished && !listen.graceUntil) {
    listen.graceUntil = performance.now() + FINAL_GRACE_MS;
    armSilenceTimer();
    return;
  }
  submitSpeech(unfinished ? "unfinished words" : "pause");
  // Those words were sent unfinished: drop them from the recognizer rather than have them come back marked
  // final as the start of the next turn. It starts listening again by itself.
  if (unfinished) closeRecognition("abort");
}

// Forget what has been heard and not sent (Pause, End, a new push-to-talk, or once it has been sent).
function clearHeard() {
  clearTimeout(listen.timer);
  listen.finalText = "";
  listen.interim = "";
  listen.heard = "";
  listen.changedAt = 0;
  listen.graceUntil = 0;
  listen.repeatNoted = false;
  resetVoiceTimings();
}

// reason: what sent it, for the voice timings ("pause", "unfinished words", "Enter", "Send", "push-to-talk").
function submitSpeech(reason = "") {
  const text = (listen.finalText + " " + listen.interim).replace(/\s+/g, " ").trim();
  if (text) reportVoiceTimings(reason);
  clearHeard();
  showDraft("");
  if (text) sendMessage(text);
}

// ---------------------------------------------------------------------------
// Voice timings (Settings: Show voice timings). How long each step of hearing you took, so that a slow speech
// service, a busy page and a long wait before sending can be told apart. One line in the browser's console for
// every message said, and under the mic when the setting is on. Nothing of it goes to the server.
// ---------------------------------------------------------------------------

const vt = {
  startAt: 0, readyAt: 0,  // the recognizer was asked to start, and its audio began
  speechAt: 0,             // it heard you begin to speak (once in each run of the recognizer)
  firstWordsAt: 0,         // the first words shown after that
  micReported: false,      // that run's start-up has been reported, with the first message heard in it
  firstAt: 0, lastAt: 0,   // this message: when its words first showed, and last changed
  gaps: [],                // the time between one change to its words and the next, while they came in
  finalAt: 0,              // the last time words were marked final
  stalls: 0, stallMax: 0,  // page tasks over 50 ms while the mic was on (counted only while the setting is on)
  observer: null,
};

function noteWords(now) {
  if (vt.lastAt) vt.gaps.push(now - vt.lastAt);
  else vt.firstAt = now;
  vt.lastAt = now;
  if (vt.speechAt && !vt.firstWordsAt) vt.firstWordsAt = now;
}

function resetVoiceTimings() {
  vt.firstAt = vt.lastAt = vt.finalAt = 0;
  vt.gaps = [];
  vt.stalls = vt.stallMax = 0;
}

function reportVoiceTimings(reason) {
  if (!vt.lastAt) return; // nothing came from the recognizer for this message
  const s = (ms) => `${(Math.max(0, ms) / 1000).toFixed(1)} s`;
  const parts = [];
  if (!vt.micReported) {
    vt.micReported = true;
    if (vt.readyAt) parts.push(`mic ready ${s(vt.readyAt - vt.startAt)}`);
    if (vt.speechAt && vt.firstWordsAt >= vt.speechAt) parts.push(`first words ${s(vt.firstWordsAt - vt.speechAt)} after you began`);
  }
  if (vt.gaps.length) {
    const sorted = [...vt.gaps].sort((a, b) => a - b);
    parts.push(`words updated every ${s(sorted[Math.floor(sorted.length / 2)])}`);
  }
  parts.push(vt.finalAt >= vt.lastAt ? `marked final ${s(vt.finalAt - vt.lastAt)} after the last word showed`
    : "last words never marked final");
  parts.push(`sent ${s(performance.now() - vt.lastAt)} after it${reason ? ` (${reason})` : ""}`);
  if (vt.observer) parts.push(`page stalls: ${vt.stalls}${vt.stalls ? ` (longest ${Math.round(vt.stallMax)} ms)` : ""}`);
  const line = parts.join(" · ");
  console.info(`[voice] ${line}`);
  if (settings.voiceTimings) $("#voiceTimings").textContent = line;
}

// Show or hide the timings line, and count the page's stalls only while it is shown.
function syncVoiceTimings() {
  const on = !!settings.voiceTimings, line = $("#voiceTimings");
  line.classList.toggle("hidden", !on);
  if (on && !line.textContent) line.textContent = "Voice timings show here after the next thing you say.";
  if (!on) line.textContent = "";
  if (on && !vt.observer && typeof PerformanceObserver === "function"
      && PerformanceObserver.supportedEntryTypes?.includes("longtask")) {
    vt.observer = new PerformanceObserver((list) => {
      if (!listen.running) return;
      for (const e of list.getEntries()) {
        vt.stalls++;
        vt.stallMax = Math.max(vt.stallMax, e.duration);
      }
    });
    vt.observer.observe({ type: "longtask" });
  } else if (!on && vt.observer) {
    vt.observer.disconnect();
    vt.observer = null;
  }
}

// ---------------------------------------------------------------------------
// Voice UI
// ---------------------------------------------------------------------------

function updateVoiceUI() {
  const mic = $("#micBtn");
  const inSession = !!state.sessionId && !state.ended;
  mic.disabled = !inSession || !SR || state.paused;
  mic.setAttribute("aria-pressed", String(settings.mode === "ptt" ? listen.pttHeld : listen.on));
  mic.classList.toggle("live", listen.running);
  $("#stopSpeakBtn").classList.toggle("hidden", !isSpeaking());
  let label;
  if (!inSession) label = state.ended ? "Session ended" : "Not in a session";
  // (Ending a paused session leaves it paused while the tutor says goodbye: then the usual labels show.)
  else if (state.paused && !state.busy && !isSpeaking()) label = "Paused. Press Resume to carry on";
  else if (isSpeaking()) label = settings.bargeIn ? "Tutor speaking (talk to interrupt)" : touchScreen() ? "Tutor speaking" : "Tutor speaking (Space to interrupt)";
  else if (state.busy) label = "Tutor thinking…";
  else if (settings.mode === "ptt") label = listen.pttHeld ? "Listening… let go to send" : touchScreen() ? "Hold the mic to talk" : "Hold Space or the mic to talk";
  else if (!listen.on) label = touchScreen() ? "Mic muted (tap the mic to unmute)" : "Mic muted (M to unmute)";
  else if (!listen.running) label = "Starting mic…";
  else label = state.listening ? `Listening, take your time (${touchScreen() ? "Send" : "Enter"} sends now)` : "Listening…";
  $("#stateLabel").textContent = label;
  syncWakeLock(); // every change of session state (started, paused, ended, back in sight) passes through here
}

// ---------------------------------------------------------------------------
// Conversation
// ---------------------------------------------------------------------------

function addBubble(kind, text, files = []) {
  const t = $("#transcript");
  const hint = t.querySelector(".hint");
  if (hint) hint.remove();
  const b = el("div", { class: `bubble ${kind}` }, text);
  if (files.length) b.append(el("div", { class: "bubble-files" }, ...files.map(fileView)));
  const draft = t.querySelector(".bubble.draft");
  if (draft) t.insertBefore(b, draft); // what you're still saying stays at the bottom
  else t.append(b);
  t.scrollTop = t.scrollHeight;
  return b;
}

// Live, wrapping preview of what the learner is saying, as a faint bubble.
function showDraft(text) {
  const t = $("#transcript");
  let d = t.querySelector(".bubble.draft");
  if (!text) { if (d) d.remove(); return; }
  if (!d) {
    const hint = t.querySelector(".hint");
    if (hint) hint.remove();
    d = el("div", { class: "bubble learner draft" });
  }
  if (d !== t.lastElementChild) t.append(d);
  d.textContent = text;
  t.scrollTop = t.scrollHeight;
}

async function sendMessage(text) {
  if (!state.sessionId || state.ended) return;
  if (state.paused) await setPaused(false); // typing to the tutor, or tapping an answer, is carrying on
  if (!state.sessionId || state.ended) return; // it turned out to have been closed while it was paused
  const files = attach.items.length ? await takeAttachments() : [];
  if (!text && !files.length) return;
  const ids = files.map((f) => f.id);
  if (state.busy) {
    state.pending = (state.pending + " " + text).trim();
    state.pendingFiles.push(...ids);
    // Said before any of the reply on its way had reached them: often just the end of what they had been saying
    // (the last words reach the page after the pause that sent the rest). If they cut the tutor off instead,
    // the server's note says that, not this.
    if (!state.replyShown) state.pendingOverlap = true;
    addBubble("learner", text, files);
    return;
  }
  addBubble("learner", text, files);
  runTurn("message", text, ids);
}

// ---------------------------------------------------------------------------
// Attachments: screenshots, photos and files that go with the next message
// ---------------------------------------------------------------------------

const attach = { items: [] }; // { key, name, kind, status: uploading | ready | error, id, preview, done }
const MAX_IMAGE_EDGE = 2576;   // Claude reads images up to this long edge; bigger ones are only scaled down

const fileUrl = (id) => `/api/sessions/${state.sessionId}/files/${id}`;

function fileView(f) {
  if (f.kind === "image") {
    const a = el("a", { href: fileUrl(f.id), target: "_blank", rel: "noopener", title: f.name });
    a.append(el("img", { src: fileUrl(f.id), alt: f.name }));
    return a;
  }
  const label = f.kind === "pdf" ? `PDF · ${f.name}${f.pages ? ` (${f.pages} page${f.pages === 1 ? "" : "s"})` : ""}` : f.name;
  return el("a", { class: "file-chip", href: fileUrl(f.id), target: "_blank", rel: "noopener" }, label);
}

// Big photos and screenshots are scaled down before upload: same detail for Claude, a fraction of the bytes.
async function shrinkImage(file) {
  if (file.type === "image/gif") return file;
  let bmp;
  try { bmp = await createImageBitmap(file); } catch { return file; }
  const scale = Math.min(1, MAX_IMAGE_EDGE / Math.max(bmp.width, bmp.height));
  if (scale === 1 && file.size <= 4 * 1024 * 1024) { bmp.close(); return file; }
  const canvas = document.createElement("canvas");
  canvas.width = Math.round(bmp.width * scale);
  canvas.height = Math.round(bmp.height * scale);
  canvas.getContext("2d").drawImage(bmp, 0, 0, canvas.width, canvas.height);
  bmp.close();
  const toBlob = (type, q) => new Promise((res) => canvas.toBlob(res, type, q));
  let blob = file.type === "image/png" ? await toBlob("image/png") : null;
  if (!blob || blob.size > 4 * 1024 * 1024) blob = await toBlob("image/jpeg", 0.9);
  return blob || file;
}

function addAttachments(fileList) {
  const files = [...fileList];
  if (!files.length) return;
  if (!state.sessionId || state.ended) { banner("Start a session first, then attach files."); return; }
  for (const f of files) {
    if (attach.items.length >= 10) { banner("Up to 10 files can go with one message."); break; }
    const image = f.type.startsWith("image/");
    const name = f.name && f.name !== "image.png" ? f.name : `screenshot ${new Date().toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}.png`;
    const item = { key: Math.random().toString(36).slice(2), name, kind: image ? "image" : "file", status: "uploading",
                   preview: image ? URL.createObjectURL(f) : "" };
    attach.items.push(item);
    item.done = (async () => {
      try {
        const blob = image ? await shrinkImage(f) : f;
        const form = new FormData();
        form.append("files", blob, blob.type === "image/jpeg" && !/\.jpe?g$/i.test(name) ? name.replace(/\.\w+$/, "") + ".jpg" : name);
        const r = await api(`/api/sessions/${state.sessionId}/files`, { method: "POST", body: form });
        if (r.errors && r.errors.length) throw new Error(r.errors[0]);
        Object.assign(item, r.files[0], { status: "ready" });
      } catch (err) {
        item.status = "error";
        item.error = err.message;
      }
      renderTray();
    })();
  }
  renderTray();
}

function removeAttachment(key) {
  const item = attach.items.find((i) => i.key === key);
  if (item && item.preview) URL.revokeObjectURL(item.preview);
  attach.items = attach.items.filter((i) => i.key !== key);
  renderTray();
}

function clearAttachments() {
  for (const i of attach.items) if (i.preview) URL.revokeObjectURL(i.preview);
  attach.items = [];
  renderTray();
}

function renderTray() {
  const tray = $("#attachTray");
  tray.replaceChildren(...attach.items.map((i) => {
    const chip = el("div", { class: `att-chip ${i.status}`, title: i.error || i.name });
    if (i.preview) chip.append(el("img", { src: i.preview, alt: "" }));
    chip.append(el("span", { class: "att-name" },
      i.status === "error" ? i.error : i.status === "uploading" ? `${i.name} (adding…)` :
      i.kind === "pdf" && i.pages ? `${i.name} (${i.pages} page${i.pages === 1 ? "" : "s"})` : i.name));
    const x = el("button", { type: "button", class: "att-x", title: "Remove", "aria-label": `Remove ${i.name}` }, "×");
    x.addEventListener("click", () => removeAttachment(i.key));
    chip.append(x);
    return chip;
  }));
  tray.classList.toggle("hidden", !attach.items.length);
}

// Waits for uploads still in progress, then hands over the files that made it and empties the tray.
// A file that couldn't be attached stays in the tray with its reason until it's removed.
async function takeAttachments() {
  await Promise.all(attach.items.map((i) => i.done));
  const ready = attach.items.filter((i) => i.status === "ready");
  for (const i of ready) if (i.preview) URL.revokeObjectURL(i.preview);
  attach.items = attach.items.filter((i) => i.status !== "ready");
  renderTray();
  return ready.map(({ id, name, kind, pages }) => ({ id, name, kind, pages }));
}

async function runTurn(kind, text = "", files = [], overlapped = false) {
  // A "Try again" from an earlier failure no longer applies once the conversation moves on.
  document.querySelectorAll("#transcript button.retry").forEach((b) => b.remove());
  state.busy = true;
  state.replyShown = false;
  state.unheard = false; // the conversation has moved on from whatever a pause cut short
  speech.muteTurn = false;
  speech.streamDone = false;
  speech.spoken = ""; // a new reply: its voice starts fresh
  // A new message stops the reply being spoken, so the tutor is told they were cut off. Not for words that
  // arrived before any of that reply had (most often the tail of what they had been saying): the reply to
  // the rest of it plays to the end, and whatever the tutor says next is spoken after it.
  if (kind === "message" && !overlapped) stopSpeaking();
  const body = { kind, text, files, interrupted_after: kind === "message" ? state.interruptedAfter : "",
                 overlapped: kind === "message" && overlapped };
  state.interruptedAfter = "";
  updateVoiceUI();
  const bubble = addBubble("tutor", "");
  let reply = "";
  let reached = false;  // the server got this turn (it then finishes it even if the connection drops)
  let failure = null;
  try {
    const res = await fetch(`/api/sessions/${state.sessionId}/turn`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    reached = true;
    if (!res.ok) {
      const msg = await errorText(res);
      if (res.status === 404) { sessionGone(msg); return; }
      if (res.status === 409) { sessionClosed(msg); return; }
      failure = { message: msg, again: null };
      return;
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const chunk = buf.slice(0, i);
        buf = buf.slice(i + 2);
        if (!chunk.startsWith("data: ")) continue;
        const ev = JSON.parse(chunk.slice(6));
        if (ev.type === "text") {
          state.replyShown = true;
          if (!reply && state.listening) { state.listening = false; updateVoiceUI(); }
          reply += ev.text;
          bubble.textContent = reply;
          $("#transcript").scrollTop = $("#transcript").scrollHeight;
          $("#statusLine").textContent = "";
          if (!speech.muteTurn) speakDelta(ev.text);
        } else if (ev.type === "error") {
          // The turn failed on the server. Unless it can't succeed (bad credentials), it can be asked for again.
          failure = { message: ev.message, again: ev.retry === false ? null : { kind: "retry" } };
        } else handleEvent(ev);
      }
    }
  } catch (err) {
    // No response at all: the server never got this turn, so "Try again" sends it again. A reply that broke
    // off part-way did reach the server, which finishes it regardless: "Try again" then fetches that reply.
    console.error(err);
    const lost = !reached || err instanceof TypeError || err.name === "AbortError";
    failure = { message: lost ? "Lost the connection to the tutor." : err.message,
                again: reached ? { kind: "retry" } : { kind, text, files } };
  } finally {
    state.busy = false;
    speech.streamDone = true;
    $("#statusLine").textContent = "";
    if (!reply.trim()) bubble.remove();
    else state.lastReply = reply;
    if (failure) turnFailed(failure.message, failure.again, reply.trim() ? bubble : null);
    // An End that didn't go through leaves the session open: End can be pressed again.
    if (kind === "end" && !state.ended) $("#endBtn").disabled = $("#pauseBtn").disabled = false;
    flushSpeech();
    updateVoiceUI();
    if (state.pending || state.pendingFiles.length) sendPending();
    else hearLast(); // paused and resumed while this reply was still arriving: now it can be said in full
  }
}

// What the learner said while the tutor was still replying goes next. Not while the session is paused:
// it waits for Resume.
function sendPending() {
  if (!(state.pending || state.pendingFiles.length) || state.busy || state.paused || state.ended || !state.sessionId) return;
  const t = state.pending, f = state.pendingFiles, overlapped = state.pendingOverlap;
  state.pending = "";
  state.pendingFiles = [];
  state.pendingOverlap = false;
  runTurn("message", t, f, overlapped);
}

function handleEvent(ev) {
  switch (ev.type) {
    case "status":
      $("#statusLine").textContent = ev.text;
      break;
    case "board":
      addBoard(ev);
      break;
    case "progress":
      if (ev.topic) addBubble("note", `Tracker: ${ev.topic} → ${ev.status}`);
      refreshDetail();
      break;
    case "idea":
      addBubble("note", `${ev.created ? "Writing idea saved" : "Writing idea updated"}: ${ev.title} (see Ideas)`);
      refreshDetail();
      break;
    case "plan":
      loadPlan();
      break;
    case "listening":
      // The tutor said nothing on purpose: keep listening, and give them longer before sending.
      state.listening = true;
      updateVoiceUI();
      break;
    case "tally":
      showTally(ev);
      break;
    case "usage":
      showUsage(ev);
      break;
    case "done":
      setClock(ev.clock);
      if (ev.ended) onSessionEnded();
      break;
  }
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

const clockRunning = () => !!state.sessionId && !state.ended && !state.paused;
const clockSeconds = () => state.clock.base + (clockRunning() ? (Date.now() - state.clock.at) / 1000 : 0);

function setClock(c) {
  if (!c) return;
  state.clock = { base: c.elapsed_s, at: Date.now() };
  state.paused = !!c.paused;
  renderClock();
}

function renderClock() {
  const inSession = !!state.sessionId && !state.ended;
  const clock = $("#sessionClock"), btn = $("#pauseBtn");
  clock.classList.toggle("hidden", !inSession);
  btn.classList.toggle("hidden", !inSession);
  if (!inSession) return;
  const text = fmtClock(clockSeconds());
  if (clock.textContent !== text) clock.textContent = text;
  clock.classList.toggle("paused", state.paused);
  btn.textContent = state.paused ? "Resume" : "Pause";
  btn.classList.toggle("primary", state.paused);
}

// Pause: the clock stops, the tutor goes quiet and the mic closes, until Resume (or until you type to the
// tutor). The tutor isn't told; a reply it was part-way through still arrives, on screen, unspoken.
async function setPaused(paused) {
  if (!state.sessionId || state.ended || state.paused === paused) return;
  const sessionId = state.sessionId;
  const before = { clock: state.clock, mic: listen.on, micBeforePause: state.micBeforePause };
  state.clock = { base: clockSeconds(), at: Date.now() }; // shown at once; the server's answer then sets it exactly
  state.paused = paused;
  if (paused) {
    state.micBeforePause = listen.on;
    listen.on = false;
    listen.pttHeld = false;
    clearHeard();  // half a sentence, said as Pause was pressed, isn't sent
    showDraft("");
    state.unheard = state.busy || isSpeaking() || !!speech.buffer;
    stopSpeaking();
    if (state.busy) speech.muteTurn = true; // a reply still on its way isn't spoken into the pause
  } else {
    listen.on = state.micBeforePause;
  }
  renderClock();
  syncRecognition();
  try {
    const r = await api(`/api/sessions/${sessionId}/pause`, { method: "POST", json: { paused } });
    if (state.sessionId !== sessionId || state.ended) return;
    setClock(r.clock);
    if (!state.paused && !(state.pending || state.pendingFiles.length)) hearLast();
  } catch (err) {
    if (state.sessionId !== sessionId || state.ended) return;
    if (err.status === 404) { sessionGone(err.message); return; }
    if (err.status === 409) { sessionClosed(err.message); return; }
    // It didn't reach the server: put things back as they were, clock included.
    state.paused = !paused;
    state.clock = paused ? before.clock : { base: before.clock.base, at: Date.now() };
    state.micBeforePause = before.micBeforePause;
    listen.on = before.mic;
    banner(`Couldn't ${paused ? "pause" : "resume"} the session: ${err.message}`);
  }
  renderClock();
  syncRecognition();
  sendPending();
}

// Back from a pause that cut the tutor off: it says its last reply again, from the start.
function hearLast() {
  if (!state.unheard || state.busy || state.paused || state.ended) return;
  state.unheard = false;
  if (state.lastReply) speakWhole(state.lastReply);
}

// A quiet count of first-attempt answers while working through a set with the tutor (it logs them; nobody
// has to say the score out loud). null hides it.
function showTally(t) {
  const chip = $("#tallyChip");
  if (!chip) return;
  chip.classList.toggle("hidden", !t);
  if (!t) return;
  chip.textContent = `${t.correct}/${t.total}`;
  chip.title = `${t.set}: ${t.correct} of ${t.total} right on the first attempt, counted by the tutor as you go.`;
}

function showUsage(u) {
  const n = (x) => Math.round(x || 0).toLocaleString();
  const cost = u.cost || 0;
  const dollars = cost >= 0.005 ? `$${cost.toFixed(2)}` : cost > 0 ? "under $0.01" : "";
  state.usageText = `${Math.round((u.input + u.cache_read + u.cache_write) / 1000)}k in · ${Math.round(u.output / 1000)}k out`
    + (dollars ? ` · about ${dollars}` : "");
  // What a narrow screen shows: the cost alone (the rest is a tap away).
  state.usageShort = dollars || `${Math.round((u.input + u.cache_read + u.cache_write + u.output) / 1000)}k tokens`;
  renderUsage();
  // Reading from the cache is the cheap way for the conversation to go back to Claude; writing to it is the
  // dear one. A session that keeps re-writing a lot (after long pauses) is where the cache lifetime matters.
  const hour = u.cache_write_1h || 0;
  const kept = !u.cache_write ? "" : hour >= u.cache_write ? " (kept an hour)" : hour ? ` (${n(hour)} of them kept an hour)` : " (kept five minutes)";
  $("#usage").title = [
    "This session so far, in tokens.",
    `Sent to ${state.ai}: ${n(u.cache_read)} read back from its cache, ${n(u.cache_write)} newly cached${kept}, ${n(u.input)} not cached.`,
    `Written by ${state.ai}: ${n(u.output)}.`,
    dollars ? `About ${dollars} at list prices. The Claude Console shows what was actually billed.` : "",
    u.unpriced ? `${n(u.unpriced)} tokens ran on a model this app has no price for and aren't in ${dollars ? "that" : "a dollar"} figure.` : "",
  ].filter(Boolean).join("\n");
}

// A turn got no answer: say so (out loud too, for someone listening rather than looking) and offer one
// press to ask again. `partial` is the bubble holding whatever arrived before it failed.
function turnFailed(message, again, partial = null) {
  const b = addBubble("error", message);
  if (again) {
    b.append(" ", el("button", {
      class: "small retry", type: "button",
      onclick: () => {
        b.remove();
        if (partial) partial.remove(); // the whole reply comes again
        runTurn(again.kind, again.text || "", again.files || []);
      },
    }, "Try again"));
    $("#transcript").scrollTop = $("#transcript").scrollHeight; // the button made the bubble taller: keep it in view
  }
  if (!speech.muteTurn) speakDelta(again ? "Sorry, that didn't come through. Say it again, or press Try again. " : "Sorry, something went wrong. ");
}

// Back to the state before any session, whatever was on screen.
function leaveSession() {
  state.ended = true;
  state.pending = "";
  state.pendingFiles = [];
  state.pendingOverlap = false;
  state.listening = false;
  showTally(null);
  forgetSession();
  clearAttachments();
  listen.on = false;
  syncRecognition();
  $("#endBtn").classList.add("hidden");
  if ($("#endDlg").open) $("#endDlg").close(); // the session ended some other way while End was being asked about
  $("#startBtn").classList.remove("hidden");
  $("#startBtn").disabled = false;
  $("#planStartBtn").disabled = false;
  $("#subjectSelect").disabled = false;
  state.paused = false;
  renderClock();
  updateVoiceUI();
}

// The server no longer has this session at all.
function sessionGone(message) {
  leaveSession();
  addBubble("note", message || "That session can't be found. Start a new one.");
}

// The server closed this session while the page sat open (it had been idle for hours, or was ended elsewhere).
function sessionClosed(message) {
  leaveSession();
  addBubble("note", message || "This session has ended.");
  refreshDetail();
  loadPlan();
}

// Everything that turns the page into "in a session", for a new session and for one picked back up.
function enterSession(sessionId, clock = { elapsed_s: 0, paused: false }) {
  state.sessionId = sessionId;
  state.ended = false;
  state.unheard = false;
  state.listening = false;
  showTally(null);
  state.micBeforePause = false;
  $("#pauseBtn").disabled = false;
  setClock(clock);
  rememberSession();
  clearAttachments();
  $("#planStartBtn").disabled = false; // it now reads "Back to the session"
  state.boards = [];
  state.boardIdx = -1;
  renderBoard();
  $("#transcript").innerHTML = "";
  $("#startBtn").classList.add("hidden");
  $("#endBtn").classList.remove("hidden");
  $("#endBtn").disabled = false;
  state.endShownAt = Date.now();
  $("#subjectSelect").disabled = true;
}

// After a reload: if a session was in progress, show its conversation and boards again and carry on in it.
async function resumeSession() {
  let saved = null;
  try { saved = JSON.parse(localStorage.getItem("tutor.session") || "null"); } catch { /* unreadable: ignore */ }
  if (!saved || !saved.id) return false;
  let s;
  try {
    s = await api(`/api/sessions/${encodeURIComponent(saved.id)}`);
  } catch (err) {
    if (err.status === 404) forgetSession(); // otherwise (offline, say) keep it for the next reload
    return false;
  }
  if (s.ended) {
    forgetSession();
    if (s.stale) banner("Your earlier session was left open for hours, so it has been closed and its summary saved. Start a new one when you're ready.", "info");
    return false;
  }
  if (s.subject_id !== state.subjectId && state.subjects.some((x) => x.id === s.subject_id)) {
    state.subjectId = s.subject_id;
    localStorage.setItem("tutor.subject", s.subject_id);
    $("#subjectSelect").value = s.subject_id;
    await refreshDetail();
  }
  enterSession(s.session_id, s.clock);
  for (const item of s.history || []) {
    if (item.kind === "board") addBoard(item);
    else {
      addBubble(item.kind === "learner" ? "learner" : "tutor", item.text || "", item.files || []);
      if (item.kind === "tutor") state.lastReply = item.text;
    }
  }
  if (s.usage) showUsage(s.usage);
  // The mic stays off until they choose: a page that was only reloaded shouldn't start listening by itself.
  listen.on = false;
  addBubble("note", state.paused ? "Picked up where you left off. The session is paused: press Resume to carry on."
    : settings.mode === "ptt" ? `Picked up where you left off. Hold ${touchScreen() ? "the mic" : "Space or the mic"} to talk, or type.`
    : `Picked up where you left off. The mic is off: ${touchScreen() ? "tap" : "press M or"} the mic button to talk, or type.`);
  showView("session");
  updateVoiceUI();
  syncRecognition();
  return true;
}

async function startSession(taskId = null) {
  if (!state.subjectId) { banner("Create or pick a subject first."); return; }
  if (state.sessionId && !state.ended) { showView("session"); return; }
  showView("session");
  banner("");
  $("#startBtn").disabled = true;
  $("#planStartBtn").disabled = true;
  try {
    const { session_id, clock } = await api("/api/sessions", { method: "POST", json: { subject_id: state.subjectId, focus: taskId ? "" : $("#focusInput").value, task_id: taskId } });
    enterSession(session_id, clock);
    listen.on = settings.mode === "handsfree";
    await runTurn("start"); // (sound was unlocked by this click before the request: see unlockAudio)
  } catch (err) {
    banner(err.message);
    $("#startBtn").disabled = false;
    $("#planStartBtn").disabled = false;
  }
}

async function endSession() {
  if (!state.sessionId || state.ended) return;
  $("#endBtn").disabled = $("#pauseBtn").disabled = true;
  listen.on = false;
  clearHeard();
  showDraft("");
  syncRecognition();
  if (state.busy) { state.pending = ""; while (state.busy) await new Promise((r) => setTimeout(r, 200)); }
  stopSpeaking();
  state.interruptedAfter = "";
  await runTurn("end");
}

function onSessionEnded() {
  state.ended = true;
  state.listening = false;
  forgetSession();
  clearAttachments();
  listen.on = false;
  syncRecognition();
  $("#endBtn").classList.add("hidden");
  $("#startBtn").classList.remove("hidden");
  $("#startBtn").disabled = false;
  $("#planStartBtn").disabled = false;
  $("#subjectSelect").disabled = false;
  // The clock stopped when the session ended: say what it reached (time spent paused isn't in it).
  const minutes = Math.round(state.clock.base / 60);
  addBubble("note", `Session ended${minutes >= 1 ? ` after ${fmtMin(minutes)}` : ""}. ${isDiscussion()
    ? "Your writing ideas and where you left off are on the Ideas tab." : "Your tracker has been updated (see Progress)."}`);
  state.paused = false;
  renderClock();
  refreshDetail();
  loadPlan();
  updateVoiceUI();
}

// ---------------------------------------------------------------------------
// Whiteboard
// ---------------------------------------------------------------------------

function addBoard(ev) {
  if (ev.mode === "append" && state.boards.length) {
    const last = state.boards[state.boards.length - 1];
    last.html += "<hr>" + ev.html;
    if (ev.title) last.title = ev.title;
  } else {
    state.boards.push({ title: ev.title || "Whiteboard", html: ev.html });
  }
  state.boardIdx = state.boards.length - 1;
  renderBoard();
}

function renderBoard() {
  const b = state.boards[state.boardIdx];
  $("#boardTitle").textContent = b ? b.title : "Whiteboard";
  // Board HTML is built by the server's renderer: any HTML in the tutor's text arrives as plain characters,
  // links lead only to ordinary web pages, and pictures from elsewhere are left out.
  $("#board").innerHTML = b ? b.html : '<p class="muted">Problems, entries and working will appear here.</p>';
  $("#boardPos").textContent = state.boards.length > 1 ? `${state.boardIdx + 1}/${state.boards.length}` : "";
  $("#boardPrev").disabled = state.boardIdx <= 0;
  $("#boardNext").disabled = state.boardIdx >= state.boards.length - 1;
}

// ---------------------------------------------------------------------------
// Subjects, progress, materials
// ---------------------------------------------------------------------------

async function loadSubjects() {
  state.subjects = await api("/api/subjects");
  const sel = $("#subjectSelect");
  sel.innerHTML = "";
  if (!state.subjects.length) sel.append(el("option", { value: "" }, "No subjects yet"));
  for (const s of state.subjects) sel.append(el("option", { value: s.id }, s.name));
  if (!state.subjects.some((s) => s.id === state.subjectId)) state.subjectId = state.subjects[0]?.id || null;
  if (state.subjectId) sel.value = state.subjectId;
  await refreshDetail();
}

// watching: this is the look, every few seconds, at files still being read in. It redraws the lists of
// files only, and it survives a dropped connection (Claude reading a scanned book can take many minutes).
async function refreshDetail(watching = false) {
  clearTimeout(state.jobsTimer);
  if (!state.subjectId) { state.detail = null; followSpeechLang(); renderProgress(); renderMaterials(); renderPlan(); return; }
  const again = () => { state.jobsTimer = setTimeout(() => refreshDetail(true), 3000); };
  try {
    state.detail = await api(`/api/subjects/${state.subjectId}`);
  } catch (err) {
    if (watching !== true) throw err;
    again();
    return;
  }
  followSpeechLang();
  if (watching !== true) renderProgress();
  renderMaterials();
  if (state.detail.jobs.some((j) => j.status === "processing" || j.status === "reading")) again();
}

// A book club (a subject with the discussion style): talked about, not tutored. Its Progress tab is its
// notebook of writing ideas instead of a topic tracker.
const isDiscussion = () => state.detail?.subject?.style === "discussion";

function renderIdeas(d) {
  const box = $("#ideas");
  box.innerHTML = "";
  $("#ideasExport").href = `/api/subjects/${d.subject.id}/ideas.md`;
  $("#ideasExport").classList.toggle("hidden", !d.ideas?.length);
  if (!d.ideas?.length) {
    box.append(el("p", { class: "muted" }, "No ideas yet. As you talk, the ideas for writing that come up are kept here."));
    return;
  }
  for (const i of [...d.ideas].reverse()) {
    const meta = [i.form, (i.sources || []).join(", "), (i.updated || "").slice(0, 10)].filter(Boolean).join(" · ");
    const remove = el("button", { class: "ghost small", title: "Take this idea out of the notebook", onclick: async () => {
      if (!confirm(`Remove "${i.title}" from your writing ideas?`)) return;
      try { await api(`/api/subjects/${d.subject.id}/ideas/${i.id}`, { method: "DELETE" }); } catch (err) { banner(err.message); }
      refreshDetail();
    } }, "Remove");
    box.append(el("div", { class: "idea" },
      el("div", { class: "idea-head" }, el("b", {}, i.title), remove),
      meta ? el("div", { class: "muted small" }, meta) : null,
      el("p", {}, i.idea),
      i.spark ? el("p", { class: "spark small" }, i.spark) : null));
  }
}

function renderProgress() {
  const d = state.detail;
  const leftOff = $("#leftOff"), counts = $("#counts"), topics = $("#topics"), log = $("#sessionLog");
  [leftOff, counts, topics, log].forEach((n) => (n.innerHTML = ""));
  const disc = isDiscussion();
  $('.tab[data-view="progress"]').textContent = disc ? "Ideas" : "Progress";
  ["#countsPanel", "#topicsPanel"].forEach((id) => $(id).classList.toggle("hidden", disc));
  $(".progress-top").classList.toggle("solo", disc);
  $("#ideasPanel").classList.toggle("hidden", !disc);
  $("#focusInput").placeholder = disc
    ? "What you'd like to talk about (optional), e.g. Francesca, or why Ulysses is in Hell"
    : KINDS[d?.subject?.style]?.focus || "Today's focus (optional), e.g. F2-M3 Thayer simulation, or 'quiz me on treasury stock'";
  if (!d) return;
  const p = d.progress;
  if (disc) renderIdeas(d);

  const lo = p.left_off || {};
  if (lo.next_start || lo.weak_spots?.length || lo.open_items?.length) {
    if (lo.next_start) leftOff.append(el("p", {}, el("b", {}, disc ? "Pick up: " : "Start here: "), lo.next_start));
    const list = (title, items) => items?.length && leftOff.append(el("div", {}, el("b", {}, title), el("ul", {}, ...items.map((i) => el("li", {}, i)))));
    list("Weak spots", lo.weak_spots);
    list(disc ? "Open threads" : "Still open", lo.open_items);
    if (lo.updated) leftOff.append(el("p", { class: "muted small" }, `Recorded ${lo.updated}`));
  } else leftOff.append(el("p", { class: "muted" }, "No sessions yet."));

  for (const s of STATUSES) {
    const n = p.topics.filter((t) => t.status === s).length;
    counts.append(el("div", { class: `count ${statusClass(s)}` }, el("span", {}, s), el("b", {}, String(n))));
  }
  counts.append(el("div", { class: "count" }, el("span", {}, "Total"), el("b", {}, String(p.topics.length))));

  const filter = $("#topicFilter").value.trim().toLowerCase();
  const shown = p.topics.filter((t) => !filter || `${t.section} ${t.module} ${t.topic} ${t.status} ${t.note || ""}`.toLowerCase().includes(filter));
  if (!p.topics.length) topics.append(el("p", { class: "muted" }, "No topics yet. Import a tracker (Materials tab), or the tutor will add topics as you cover them."));
  let section = null, table = null, lastModule = null;
  for (const t of shown) {
    if (!table || (t.section || "") !== section) {
      section = t.section || "";
      if (section) topics.append(el("div", { class: "section-title" }, section));
      table = el("table", { class: "topics" }, el("tr", {}, el("th", {}, "Module"), el("th", {}, "Topic"), el("th", {}, "Status"), el("th", {}, "Notes")));
      topics.append(table);
      lastModule = null;
    }
    const select = el("select", { class: statusClass(t.status), "aria-label": `Status of ${t.topic}` }, ...STATUSES.map((s) => el("option", { value: s }, s)));
    select.value = t.status;
    select.addEventListener("change", async () => {
      try {
        await api(`/api/subjects/${state.subjectId}/topic`, { method: "PUT", json: { module: t.module, topic: t.topic, status: select.value } });
        await refreshDetail();
      } catch (err) { banner(err.message); }
    });
    table.append(el("tr", {},
      el("td", { class: "module" }, t.module === lastModule ? "" : t.module),
      el("td", { class: "topic" }, t.topic),
      el("td", { class: "status" }, select),
      el("td", { class: "small" }, t.note || "", t.updated && t.status !== "Not started" ? el("span", { class: "muted" }, ` (${t.updated})`) : null),
    ));
    lastModule = t.module;
  }

  if (!p.log.length) log.append(el("p", { class: "muted" }, "No sessions yet."));
  for (const e of p.log) {
    log.append(el("div", { class: "entry" },
      el("b", {}, e.date), e.minutes ? el("span", { class: "muted" }, ` · ${e.minutes} min`) : null,
      e.modules?.length ? el("span", { class: "muted" }, ` · ${e.modules.join(", ")}`) : null,
      el("div", {}, e.summary)));
  }
}

const fmtDollars = (d) => (d == null ? "" : d < 0.01 ? "under 1 cent" : `about $${d.toFixed(2)}`);

// What reading a scanned file's remaining pages would cost: "about $1.20 with claude-opus-5-5".
function readingCost(j) {
  const e = j.estimate || {};
  return [fmtDollars(e.dollars), e.model ? `with ${e.model}` : ""].filter(Boolean).join(" ");
}

function jobRow(j) {
  const call = async (path, method) => {
    try { await api(`/api/subjects/${state.subjectId}/jobs/${j.id}${path}`, { method }); } catch (err) { banner(err.message); }
    refreshDetail();
  };
  const dismiss = el("button", { class: "ghost small", title: "Take this off the list", onclick: () => call("", "DELETE") }, "Dismiss");
  const left = (j.pages || 0) - (j.read || 0);
  const cost = readingCost(j);
  const readBtn = (label) => el("button", { class: "small", title: "Send the pages to Claude to be written out as text. This uses your Claude credits.",
    onclick: () => call("/read", "POST") }, cost ? `${label} (${fmtDollars(j.estimate.dollars)})` : label);

  if (j.status === "processing") return el("div", { class: "job" }, `Processing ${j.name}…`);
  if (j.status === "reading") {
    return el("div", { class: "job ask" },
      el("span", {}, `Claude is reading ${j.name}: ${j.read || 0} of ${j.pages} pages…`),
      el("span", { class: "acts" }, j.stop
        ? el("span", { class: "muted small" }, "Stopping after the pages now being read…")
        : el("button", { class: "ghost small", title: "Stop after the pages now being read. What has been read is kept.",
            onclick: () => call("", "DELETE") }, "Stop")));
  }
  if (j.status === "scanned" && !j.can_read) {
    return el("div", { class: "job ask" },
      el("span", {}, `${j.name} is a scan: ${j.pages} page${j.pages === 1 ? "" : "s"} of pictures, with no text to search. Only Claude can read a scan into text, and the tutor is set to run on ${state.ai} (Settings, API keys).`),
      el("span", { class: "acts" }, dismiss));
  }
  if (j.status === "scanned") {
    const said = j.read
      ? `${j.name}: ${j.read} of ${j.pages} scanned pages have been read. Reading the other ${left} costs ${cost || "more Claude credits"}.`
      : `${j.name} is a scan: ${j.pages} page${j.pages === 1 ? "" : "s"} of pictures, with no text to search. Claude can read ${j.pages === 1 ? "it" : "them"} into text${cost ? `, for ${cost}` : ""}.`;
    return el("div", { class: "job ask" }, el("span", {}, said),
      el("span", { class: "acts" }, readBtn(j.read ? "Carry on reading" : "Read it with Claude"), dismiss));
  }
  // The message usually starts with the file's name already.
  const said = (j.error || "").startsWith(j.name) ? j.error : `${j.name}: ${j.error}`;
  return el("div", { class: "job error" }, el("span", {}, said),
    el("span", { class: "acts" }, j.can_read && left > 0 ? readBtn("Try again") : null, dismiss));
}

// The description box is filled when a subject is opened. After that it is left alone while it holds
// something not yet saved: the lists beside it are redrawn often (every few seconds while a file is read in).
function showDescription(d) {
  const box = $("#subjectDesc");
  const saved = d?.subject.description || "", id = d?.subject.id || null;
  if (state.descOf !== id || box.value === state.descSaved) box.value = saved;
  // A language subject's language can be changed here too.
  const lang = d?.subject.language || "";
  $("#subjectLangRow").classList.toggle("hidden", d?.subject.style !== "language");
  if (state.descOf !== id || $("#subjectLang").value === state.langSaved) $("#subjectLang").value = lang;
  state.langSaved = lang;
  state.descOf = id;
  state.descSaved = saved;
}

function renderMaterials() {
  const d = state.detail;
  const list = $("#materials"), jobs = $("#jobs");
  list.innerHTML = "";
  jobs.innerHTML = "";
  showDescription(d);
  fillCourseMaterials();
  if (!d) return;
  for (const j of d.jobs) jobs.append(jobRow(j));
  if (!d.materials.length) list.append(el("p", { class: "muted" }, "No materials yet."));
  for (const m of d.materials) {
    const notes = [`${m.page_count} pages`];
    if (m.table_pages) notes.push(`${m.table_pages} with tables kept in columns`);
    if (m.read_by) notes.push(`scanned; text read by Claude${m.read_by.cost ? ` ($${m.read_by.cost.toFixed(2)})` : ""}`);
    list.append(el("div", { class: "mat" },
      el("span", {}, m.name, el("span", { class: "muted small" }, ` · ${notes.join(" · ")}`)),
      el("button", { class: "ghost small", title: "Remove from this subject", onclick: async () => {
        await api(`/api/subjects/${state.subjectId}/materials/${m.id}`, { method: "DELETE" });
        refreshDetail();
      } }, "Remove")));
  }
}

// ---------------------------------------------------------------------------
// Course map (Materials tab): the file a study plan is built from
// ---------------------------------------------------------------------------

function fillCourseMaterials() {
  const sel = $("#courseMaterial");
  const chosen = sel.value;
  sel.innerHTML = "";
  sel.append(el("option", { value: "" }, "(none)"));
  for (const m of state.detail?.materials || []) sel.append(el("option", { value: m.id }, m.name));
  if ([...sel.options].some((o) => o.value === chosen)) sel.value = chosen;
}

function showCourseIssues(r, okText = "") {
  const box = $("#courseIssues");
  box.innerHTML = "";
  for (const e of r.errors || []) box.append(el("div", { class: "issue error" }, e));
  for (const w of r.warnings || []) box.append(el("div", { class: "issue warn" }, `Note: ${w}`));
  if (okText && !(r.errors || []).length) box.append(el("div", { class: "issue ok" }, okText));
}

function renderCourse() {
  const c = state.course;
  const status = $("#courseStatus");
  const dirty = !!c && $("#courseText").value !== c.text;
  $("#courseRevertBtn").classList.toggle("hidden", !dirty);
  $("#courseSaveBtn").disabled = !c || !dirty;
  if (!c) { status.textContent = ""; return; }
  if (!c.exists) status.textContent = "This subject has no course map yet.";
  else if (c.errors.length) status.textContent = "The saved course map can't be used as it is. What is wrong with it is listed below.";
  else {
    status.textContent = `Saved: ${c.summary}.` + (c.has_plan
      ? " Your plan was built from the map as it was then: editing the map doesn't add, remove or re-time the plan's items."
      : " Set your exam date on the Plan tab to build a plan from it.");
  }
}

async function loadCourse() {
  $("#courseSaved").textContent = "";
  $("#courseDraftNote").textContent = "";
  if (!state.subjectId) { state.course = null; $("#courseText").value = ""; showCourseIssues({}); renderCourse(); return; }
  const subject = state.subjectId;
  try {
    const c = await api(`/api/subjects/${subject}/course`);
    if (subject !== state.subjectId) return; // another subject was chosen meanwhile
    // Edits not yet saved stay in the box when the map is merely loaded again (opening the tab).
    const edited = state.course && state.course.subject === subject && $("#courseText").value !== state.course.text;
    state.course = { ...c, subject };
    if (!edited) { $("#courseText").value = c.text; showCourseIssues(c.exists ? c : {}); }
  } catch (err) {
    state.course = null;
    $("#courseStatus").textContent = `Couldn't load the course map: ${err.message}`;
  }
  renderCourse();
}

async function checkCourse(save) {
  const text = $("#courseText").value;
  $("#courseSaved").textContent = "";
  try {
    const r = await api(`/api/subjects/${state.subjectId}/course${save ? "" : "?check=1"}`, { method: "PUT", json: { text } });
    if (r.saved) {
      state.course = { ...state.course, ...r, exists: true, text };
      showCourseIssues(r);
      $("#courseSaved").textContent = "Saved.";
      await loadPlan(); // a subject that now has a course map gets its Plan tab
    } else {
      showCourseIssues(r, `This map can be used: ${r.summary}.${save ? "" : " It isn't saved yet."}`);
      if (save && r.errors.length) $("#courseSaved").textContent = "Not saved: fix what is listed above first.";
    }
  } catch (err) { banner(err.message); }
  renderCourse();
}

async function draftCourse() {
  const source = $("#courseSource").value.trim(), material = $("#courseMaterial").value;
  const note = $("#courseDraftNote"), btn = $("#courseDraftBtn");
  if (!source && !material) { note.textContent = "Paste something to draft from, or choose a material."; $("#courseSource").focus(); return; }
  const box = $("#courseText");
  if (state.course && box.value !== state.course.text && box.value.trim()) {
    // Never write over edits without being asked twice.
    if (btn.dataset.sure !== "1") {
      btn.dataset.sure = "1";
      note.textContent = "The map below has changes that aren't saved. Press again to replace it with a new draft.";
      return;
    }
  }
  delete btn.dataset.sure;
  btn.disabled = true;
  note.textContent = `${state.ai} is drafting the map… this can take a minute.`;
  const subject = state.subjectId;
  try {
    const r = await api(`/api/subjects/${subject}/course/draft`, { method: "POST", json: { source, material_id: material || null } });
    if (subject !== state.subjectId) return;
    box.value = r.text;
    showCourseIssues(r, `Draft: ${r.summary}. Check it against your course, then press Save.`);
    note.textContent = [r.note, r.cost ? `This draft cost ${fmtDollars(r.cost)}.` : ""].filter(Boolean).join(" ");
  } catch (err) {
    note.textContent = `No draft: ${err.message}`;
  } finally {
    btn.disabled = false;
  }
  renderCourse();
}

// ---------------------------------------------------------------------------
// Settings dialog
// ---------------------------------------------------------------------------

function renderUsage() {
  const voiceText = tts.chars ? `voice ${(tts.chars / 1000).toFixed(1)}k chars` : "";
  const full = [state.usageText, voiceText].filter(Boolean).join(" · ");
  $("#usage").replaceChildren(...(full ? [el("span", { class: "usage-long" }, full), el("span", { class: "usage-short" }, state.usageShort || full)] : []));
}

function fillVoices() {
  const sel = $("#voiceSelect");
  const eleven = tts.voices.map((v) => el("option", { value: v.id },
    v.description ? `${v.name || v.id} (${v.description})` : v.name || v.id));
  const freeOnes = free.voices.map((v) => el("option", { value: FREE + v.voiceURI },
    v.localService || /online/i.test(v.name) ? v.name : `${v.name} (online)`));
  sel.replaceChildren(...[["ElevenLabs", eleven], ["Free: this browser's own", freeOnes]]
    .filter(([, options]) => options.length).map(([label, options]) => el("optgroup", { label }, ...options)));
  const speaking = voiceEngine() || (tts.available ? "eleven" : "free"); // (ElevenLabs out for a moment: still its voice)
  sel.value = speaking === "free" && freeVoice() ? FREE + freeVoice().voiceURI : ttsVoice();
  sel.disabled = !eleven.length && !freeOnes.length;
  tts.shown = sel.value;
  const usingFree = speaking === "free" && !!freeVoice();
  let hint = "";
  if (!tts.available && (tts.error || !freeVoice())) hint = voiceOff();
  else if (usingFree) {
    hint = (freeVoice().localService
      ? "A free voice, made on this computer."
      : "A free voice made online by the browser's maker (Google in Chrome, Microsoft in Edge), which is sent the tutor's words.")
      + (tts.available ? "" : state.keysEditable ? " An ElevenLabs key (API keys, below) adds more natural voices."
        : " An ElevenLabs key adds more natural voices.");
  }
  $("#voiceHint").textContent = hint;
  $("#voiceHint").classList.toggle("hidden", !hint);
  $("#rateInput").min = tts.minSpeed;
  $("#rateInput").max = tts.maxSpeed;
}

function openSettings() {
  fillVoices();
  $("#rateInput").value = settings.rate;
  $("#rateVal").textContent = `${$("#rateInput").value}×`;
  $("#silenceInput").value = settings.silenceMs;
  $("#silenceVal").textContent = `${(settings.silenceMs / 1000).toFixed(1)} s`;
  $("#thinkInput").value = settings.thinkMs;
  $("#thinkVal").textContent = `${(settings.thinkMs / 1000).toFixed(1)} s`;
  $("#bargeInput").checked = settings.bargeIn;
  $("#termsInput").checked = settings.terms && termsSupported();
  $("#termsInput").disabled = !termsSupported();
  $("#termsHint").textContent = termsSupported() ? "" : "This browser can't do this (it needs a recent Chrome or Edge).";
  $("#langInput").value = settings.lang;
  $("#cloudSpeechInput").checked = settings.cloudSpeech;
  showSpeechHint();
  $("#timingsInput").checked = settings.voiceTimings;
  document.querySelectorAll('input[name="mode"]').forEach((r) => (r.checked = r.value === settings.mode));
  $("#keysBtn").classList.toggle("hidden", !state.keysEditable);
  $("#settingsDlg").showModal();
}

// ---------------------------------------------------------------------------
// The app's keys, put in on the page. Someone who has just set the app up has no Claude key yet: the page opens
// this as "Welcome" and they paste one in (and, for the voice, an ElevenLabs one), instead of editing the .env
// file. Settings opens it again to change a key. The server tries each key, saves the ones that work, and uses
// them at once. Keys only go in: the page is never shown one.
// ---------------------------------------------------------------------------

function keyNote(which, text = "", kind = "error") {
  const n = $(`#${which}KeyNote`);
  n.textContent = text;
  n.className = `key-note small ${text ? kind : "hidden"}`;
}

// Who answers, wherever the page names them (Claude, or the provider set in its place).
function showAi(name) {
  state.ai = name || "Claude";
  $("#courseDraftBox summary").textContent = `Draft one with ${state.ai}`;
  $("#courseDraftBtn").textContent = `Draft with ${state.ai}`;
}

let setup = null; // what /api/setup last said: which provider, and whether there are keys (never the keys)

// The boxes for the provider picked: Claude's key, or another provider's key, model and (if it isn't one the
// app knows by name) web address.
function showProvider() {
  const id = $("#providerSelect").value;
  const preset = (setup?.providers || []).find((p) => p.id === id);
  const current = setup?.provider === id; // the one in use: show what is saved for it
  $("#claudeFields").classList.toggle("hidden", id !== "claude");
  $("#otherFields").classList.toggle("hidden", id === "claude");
  if (id === "claude") return;
  $("#otherUrlRow").classList.toggle("hidden", !!preset);
  $("#otherUrlInput").value = current ? setup.other_url : "";
  $("#otherKeyInput").value = "";
  $("#otherKeyLabel").textContent = preset ? `${preset.name} key` : "Key (leave empty for a model on this computer)";
  $("#otherKeyInput").placeholder = current && setup.other_key ? "A key is saved. Paste another to replace it." : "Paste the key";
  $("#otherModelInput").value = current ? setup.other_model : (preset?.model || "");
  $("#otherModelInput").placeholder = preset ? "" : "The model's name, as the provider writes it";
  $("#otherModels").innerHTML = "";
  const help = $("#otherHelp");
  help.innerHTML = "";
  if (preset) {
    help.append("Create a key at ", el("a", { href: preset.keys_url, target: "_blank", rel: "noopener noreferrer" },
      preset.keys_url.replace(/^https:\/\//, "")), `, and paste it here. The tutor is paid for from your ${preset.name} account. `
      + `The model is filled in with the one ${preset.name} starts people on; any other of theirs can be typed in its place.`);
  } else {
    help.append("Any provider or model server that takes OpenAI-style requests. For a model running on this computer "
      + "(Ollama, LM Studio), the address looks like http://localhost:11434/v1. The model must be one that can call tools.");
  }
  keyNote("ai");
}

// why: "missing" (no key yet: Welcome), "rejected" (the one saved isn't accepted), or nothing (Settings).
async function openKeys(why = "", said = "") {
  const st = await api("/api/setup").catch(() => null);
  if (!st?.editable) return;
  setup = st;
  $("#keysTitle").textContent = why === "missing" ? "Welcome to Voice Tutor" : "API keys";
  $("#keysIntro").textContent = (why === "missing"
    ? "One last step: the app needs a key for the AI that does the tutoring, and can use one for its voice. "
    : "The keys that connect the app to the tutor's AI and to its voice. ")
    + "They are saved on this computer, in the app's folder, and sent only to the service each belongs to.";
  const sel = $("#providerSelect");
  if (sel.options.length === 2) { // the providers the app knows by name, between Claude and "another"
    for (const p of st.providers || []) sel.insertBefore(el("option", { value: p.id }, p.label), sel.options[sel.options.length - 1]);
  }
  sel.value = st.provider || "claude";
  showProvider();
  $("#claudeKeyInput").value = $("#voiceKeyInput").value = "";
  $("#claudeKeyInput").placeholder = st.claude_key ? "A key is saved. Paste another to replace it." : "Paste your Claude key (sk-ant-…)";
  $("#voiceKeyInput").placeholder = st.voice_key ? "A key is saved. Paste another to replace it." : "Paste your ElevenLabs key, or leave empty for a free voice";
  const ai = st.provider === "claude" ? "claude" : "ai";
  keyNote("claude");
  keyNote("ai");
  keyNote(ai, why === "rejected" ? said : "");
  keyNote("voice");
  const has = st.provider === "claude" ? st.claude_key : true;
  $("#keysLaterBtn").textContent = has && !why ? "Close" : "Not now";
  if ($("#settingsDlg").open) $("#settingsDlg").close();
  if (!$("#keysDlg").open) $("#keysDlg").showModal();
  (st.provider === "claude" ? $("#claudeKeyInput") : $("#otherKeyInput")).focus();
}

async function saveKeys(e) {
  e.preventDefault();
  const provider = $("#providerSelect").value;
  const json = { provider, elevenlabs_key: $("#voiceKeyInput").value.trim() };
  const ai = provider === "claude" ? "claude" : "ai";
  if (provider === "claude") {
    json.anthropic_key = $("#claudeKeyInput").value.trim();
    const changing = setup?.provider !== "claude";
    if (!json.anthropic_key && !json.elevenlabs_key && !(changing && setup?.claude_key)) { keyNote("claude", "Paste a key first."); return; }
  } else {
    Object.assign(json, { other_key: $("#otherKeyInput").value.trim(), other_url: $("#otherUrlInput").value.trim(),
      other_model: $("#otherModelInput").value.trim() });
    if (!json.other_model) { keyNote("ai", "Type the name of the model to use."); return; }
  }
  const btn = $("#keysSaveBtn");
  btn.disabled = true;
  btn.textContent = "Checking…";
  keyNote("claude");
  keyNote("ai");
  keyNote("voice");
  try {
    const r = await api("/api/setup", { method: "POST", json });
    setup = r;
    let open = false; // stay open while there is something to read or put right
    for (const [which, name] of [["claude", "Claude"], ["voice", "ElevenLabs"]]) {
      const res = r[which];
      if (!res) continue;
      if (res.ok) {
        $(`#${which}KeyInput`).value = "";
        $(`#${which}KeyInput`).placeholder = "A key is saved. Paste another to replace it.";
        keyNote(which, res.warning || `${name} accepted the key: it's saved.`, res.warning ? "error" : "ok");
      } else keyNote(which, res.error);
      if (!res.ok || res.warning) open = true;
    }
    if (r.ai) {
      // Another provider: the models its account has, to pick from when the one typed isn't among them.
      $("#otherModels").innerHTML = "";
      for (const m of r.ai.models || []) $("#otherModels").append(el("option", { value: m }));
      if (r.ai.ok) {
        $("#otherKeyInput").value = "";
        $("#otherKeyInput").placeholder = r.other_key ? "A key is saved. Paste another to replace it." : "Paste the key";
        keyNote("ai", r.ai.warning || `${r.provider_name} answered: the tutor now runs on ${r.other_model}.`, r.ai.warning ? "error" : "ok");
      } else keyNote("ai", r.ai.error);
      if (!r.ai.ok || r.ai.warning) open = true;
    }
    showAi(r.provider_name);
    if (r[ai]?.ok) { banner(""); refreshDetail().catch(() => {}); } // what was said about the key no longer holds
    if (r.voice?.ok) {
      tts.failedUntil = 0;
      tts.warned = "";
      audioCache.clear();
      // A key for ElevenLabs is a wish for its voices: let go of a free voice picked for want of one.
      if (settings.voice.startsWith(FREE)) { settings.voice = ""; saveSettings(); }
      banner(""); // anything said about the voice no longer holds
    }
    if (r.claude?.ok || r.voice?.ok) await loadVoices();
    const has = r.provider === "claude" ? r.claude_key : true;
    $("#keysLaterBtn").textContent = has ? "Close" : "Not now";
    if (!open && has) $("#keysDlg").close();
  } catch (err) {
    keyNote(ai, err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = "Check and save";
  }
}

// Where your voice is turned into text, in Settings under the online-service switch.
function showSpeechHint() {
  const lang = speechLang();
  let text;
  if (!SR) text = "This browser has no speech recognition: type instead.";
  else if (!localSupported()) {
    text = settings.cloudSpeech
      ? "This browser can't recognise speech on the device, so it sends your voice to its online service."
      : "This browser can't recognise speech on the device, so the mic stays off. Type, or use a recent Chrome or Edge.";
  } else if (listen.localLang === lang && listen.localStatus === "available") {
    text = "Speech is recognised on this device: your voice doesn't leave it.";
  } else if (listen.localLang === lang && listen.localStatus === "unavailable") {
    text = settings.cloudSpeech
      ? `On-device recognition isn't available for ${lang} here, so the browser's online service is used.`
      : `On-device recognition isn't available for ${lang} here, so the mic stays off.`;
  } else {
    text = "Speech is recognised on this device (a language pack is downloaded once, when the mic first starts).";
  }
  if (state.detail?.subject?.language) text += ` (This subject has a language of its own, ${lang}, used in place of the one above.)`;
  $("#speechHint").textContent = text;
}

// The subject on show changed, or its language did: the free voices on offer and the recognizer follow it.
function followSpeechLang() {
  const lang = speechLang();
  if (state.spokenLang === lang) return;
  const first = state.spokenLang === undefined;
  state.spokenLang = lang;
  if (first && lang === (settings.lang || "en-US")) return; // as the page started: nothing to change
  loadFreeVoices();
  fillVoices();
  if (listen.localStatus === "unavailable") listen.localLang = ""; // another language: check for it afresh
  showSpeechHint();
}

function readSettings() {
  // Only a voice picked from the list is kept as the choice: the one the list opened on may be a stand-in (a free
  // voice for want of an ElevenLabs key), and keeping that would hold on to it once there is a key.
  const picked = $("#voiceSelect").value;
  if (picked && picked !== tts.shown) {
    settings.voice = tts.shown = picked;
    stopSpeaking();
  }
  tts.failedUntil = 0; // a new voice or setting deserves a fresh try
  tts.warned = "";
  settings.rate = parseFloat($("#rateInput").value);
  settings.silenceMs = parseInt($("#silenceInput").value, 10);
  settings.thinkMs = parseInt($("#thinkInput").value, 10);
  settings.bargeIn = $("#bargeInput").checked;
  const lang = $("#langInput").value.trim() || "en-US";
  if (lang !== settings.lang) {
    settings.lang = lang;
    loadFreeVoices(); // the free voices offered are the ones for this language
    fillVoices();
  }
  settings.cloudSpeech = $("#cloudSpeechInput").checked;
  if (listen.localStatus === "unavailable") listen.localLang = ""; // a new language or a click: check again
  showSpeechHint();
  settings.mode = document.querySelector('input[name="mode"]:checked')?.value || "handsfree";
  $("#rateVal").textContent = `${settings.rate}×`;
  $("#silenceVal").textContent = `${(settings.silenceMs / 1000).toFixed(1)} s`;
  $("#thinkVal").textContent = `${(settings.thinkMs / 1000).toFixed(1)} s`;
  saveSettings();
  if (settings.mode === "handsfree" && state.sessionId && !state.ended) listen.on = true;
  closeRecognition("stop"); // restart with the new language/mode
  syncRecognition();
}

// ---------------------------------------------------------------------------
// Study plan
// ---------------------------------------------------------------------------

const fmtMin = (m) => { const h = Math.floor(m / 60), r = Math.round(m % 60); return h ? `${h}h${r ? ` ${String(r).padStart(2, "0")}m` : ""}` : `${r}m`; };
const fmtDate = (iso, opts = { weekday: "short", month: "short", day: "numeric" }) =>
  new Date(iso + "T12:00:00").toLocaleDateString(undefined, opts);
const SCORED = new Set(["mcq", "practice", "exam", "questions"]);

async function loadPlan(full = !!state.planAll) {
  if (!state.subjectId) { state.plan = null; renderPlan(); return null; }
  try {
    state.plan = await api(`/api/subjects/${state.subjectId}/plan${full ? "?full=true" : ""}`);
    if (full && state.plan.weeks) state.planAll = state.plan.weeks;
  } catch (err) {
    state.plan = null;
    banner(`Couldn't load the plan: ${err.message}`);
  }
  renderPlan();
  if (calendarShown()) loadCalendar();  // the plan may just have changed under a calendar that is on screen
  return state.plan;
}

// Where a plan item is done: with the tutor, or in the course platform, under the name its course map gives it.
function planTag(e) {
  return el("span", { class: `tag ${e.where}` }, e.where === "course" ? (state.plan?.provider || "Course") : "Tutor");
}

function renderTask(e) {
  const row = el("div", { class: `task${e.done ? " done" : ""}` });
  row.append(el("div", { class: "check", title: e.done ? "Done" : "To do" }));
  // The label repeats the tag ("Becker: MCQs"); show only what follows it.
  const meta = el("div", { class: "tmeta" }, planTag(e), el("span", {}, e.label.replace(/^[^:]+: /, "")),
    el("span", {}, fmtMin(e.minutes)));
  if (!e.done && e.partial) meta.append(el("span", {}, `part: ${fmtMin(e.task_left)} of it left in all`));
  if (e.done && e.partial) meta.append(el("span", {}, "part done"));
  if (e.result) meta.append(el("span", {}, `first attempt ${e.result.correct}/${e.result.total} (${Math.round(100 * e.result.correct / e.result.total)}%)`));
  row.append(el("div", {}, el("div", { class: "ttitle" }, e.title), meta));

  const actions = el("div", { class: "tactions" });
  if (e.done) {
    actions.append(el("button", { class: "ghost small", onclick: () => planUndo(e.task) }, "Undo"));
  } else {
    if (e.where === "tutor") actions.append(el("button", { class: "primary small", onclick: () => startSession(e.task) }, "Start with tutor"));
    if (e.partial && e.task_left > e.minutes) {
      actions.append(el("button", { class: "small", onclick: () => planDone(e, e.minutes) }, "Did today's part"));
    }
    actions.append(el("button", { class: "small", onclick: () => {
      if (SCORED.has(e.kind)) { state.openScore = state.openScore === e.task ? null : e.task; renderPlan(); }
      else planDone(e);
    } }, e.partial && e.task_left > e.minutes ? "Finished all of it" : "Done"));
  }
  row.append(actions);
  if (!e.done) row.append(el("div", { class: "tdetail" }, e.detail));

  if (!e.done && state.openScore === e.task) {
    const isExam = e.kind === "exam";
    const correct = el("input", { type: "number", min: "0", class: "mini", placeholder: isExam ? "score" : "right" });
    const total = el("input", { type: "number", min: "1", class: "mini", value: isExam ? "100" : (e.questions || "") });
    const form = el("div", { class: "score" },
      el("span", {}, isExam ? (state.plan?.provider ? `${state.plan.provider}'s score:` : "Exam score:") : "First attempt:"), correct,
      el("span", {}, isExam ? "out of" : "right out of"), total,
      el("button", { class: "primary small", onclick: () => {
        const c = parseInt(correct.value, 10), t = parseInt(total.value, 10);
        if (!(t > 0) || !(c >= 0) || c > t) { correct.focus(); return; }
        planDone(e, null, c, t);
      } }, "Save"),
      el("button", { class: "ghost small", onclick: () => planDone(e) }, "Skip score"));
    row.append(form);
    setTimeout(() => correct.focus(), 0);
  }
  return row;
}

function renderDayList(days, container) {
  for (const d of days) {
    const box = el("div", { class: "day" });
    const total = d.entries.reduce((a, e) => a + e.minutes, 0);
    box.append(el("div", { class: "day-head" }, el("span", {}, fmtDate(d.date)), el("span", { class: "muted" }, fmtMin(total))));
    const ul = el("ul");
    for (const e of d.entries) ul.append(el("li", {}, planTag(e), " ", e.title, " ", el("span", { class: "m" }, `· ${fmtMin(e.minutes)}`)));
    box.append(ul);
    container.append(box);
  }
}

const PLAN_EMPTY_TEXT = $("#planEmptyText").textContent; // what the page says before any plan exists
const BOOK_EMPTY_TEXT = "The plan schedules every chapter (reading it, its questions, and tutor sessions on what you missed "
  + "and on its scenarios) up to the date you want to finish the book by, and re-plans itself whenever you get ahead or fall behind.";

function renderPlan() {
  const p = state.plan;
  const empty = $("#planEmpty"), main = $("#planMain");
  // A book's plan runs up to the date you want to have finished it by; a course's, up to its exam.
  document.querySelectorAll(".goal-date").forEach((s) => { s.textContent = p?.book ? "Finish by" : "Exam date"; });
  // A self-paced subject (no plan and no course map to build one from) has no Plan tab, and no Calendar.
  const selfPaced = !!p && !p.exists && !p.has_course;
  for (const name of ["plan", "calendar"]) {
    $(`.tab[data-view="${name}"]`).classList.toggle("hidden", selfPaced);
    if (selfPaced && !$(`#view-${name}`).classList.contains("hidden")) showView("session");
  }
  if (!p || !p.exists) {
    main.classList.add("hidden");
    empty.classList.remove("hidden");
    $("#planEmptyText").classList.toggle("hidden", false);
    $("#planBuildBtn").disabled = !(p && p.has_course);
    // Either way round: a subject can gain a course map (the Materials tab) while this page is open.
    $("#planEmptyText").textContent = p && !p.has_course
      ? "This subject has no course map yet, so there's nothing to plan from."
      : p?.book ? BOOK_EMPTY_TEXT : PLAN_EMPTY_TEXT;
    return;
  }
  empty.classList.add("hidden");
  main.classList.remove("hidden");
  $("#planDays").textContent = `${p.days_left} days`;
  $("#planExam").textContent = `${p.book ? "to your finish date" : "to your exam"}, ${fmtDate(p.exam_date, { weekday: "long", month: "long", day: "numeric" })}`;
  const pace = $("#planPace");
  pace.className = `pace ${p.status}`;
  // What no longer fits is whole items, so its size overstates a plan that is only a little short: say
  // how much more time a day would fit it back in, when the planner has worked that out.
  pace.textContent = p.status === "behind" ? `Behind: ${fmtMin(p.overflow_min)} of work no longer fits. `
      + (p.short_per_day ? `About ${fmtMin(p.short_per_day)} more a day would fit all of it back in.` : "Add time on the coming days.")
    : p.status === "tight" ? `On schedule, with little slack: the plan runs to ${fmtDate(p.main_finish)}. Make up any missed day.`
    : `On track: the plan finishes ${fmtDate(p.main_finish)}.`;
  $("#planBar").style.width = `${p.progress.pct}%`;
  $("#planPct").textContent = `${p.progress.pct}% of the plan done (${fmtMin(p.progress.done_min)} of ${fmtMin(p.progress.total_min)})`;

  const t = p.today;
  const left = t.entries.filter((e) => !e.done);
  $("#planTodayTitle").textContent = `Today, ${fmtDate(t.date, { weekday: "long", month: "long", day: "numeric" })}`;
  $("#planTodaySub").textContent = left.length
    ? `${fmtMin(t.minutes_left)} to go${t.minutes_done ? `, ${fmtMin(t.minutes_done)} done` : ""}. Start the session and the tutor walks you through it, or tick items off here.`
    : t.minutes_done ? `All done for today (${fmtMin(t.minutes_done)}). Nice work.` : "Nothing scheduled today.";
  $("#planStartBtn").textContent = state.sessionId && !state.ended ? "Back to the session" : left.length ? "Start today's session" : "Start a session";
  const list = $("#planToday");
  list.innerHTML = "";
  for (const e of t.entries) list.append(renderTask(e));
  if (!t.entries.length) list.append(el("p", { class: "muted" }, "Nothing scheduled today."));
  $("#planDayMin").placeholder = String(t.budget);

  const up = $("#planUpcoming");
  up.innerHTML = "";
  renderDayList(p.upcoming, up);

  const all = $("#planAll");
  all.innerHTML = "";
  if (state.planAll && !all.classList.contains("hidden")) {
    for (const w of state.planAll) {
      all.append(el("div", { class: "week-head" }, `Week of ${fmtDate(w.week_of, { month: "long", day: "numeric" })}`));
      renderDayList(w.days, all);
    }
  }
  if (document.activeElement?.closest?.(".plan-settings") == null) {
    $("#psExam").value = p.exam_date;
    $("#psWeekday").value = p.weekday_min;
    $("#psWeekend").value = p.weekend_min;
  }
}

async function planDone(e, minutes = null, correct = null, total = null) {
  try {
    const body = { minutes, correct, total };
    const r = await api(`/api/subjects/${state.subjectId}/plan/tasks/${encodeURIComponent(e.task)}/done`, { method: "POST", json: body });
    state.openScore = null;
    if (r.added?.length) banner(`Added to your plan because the first attempt was under 60%: ${r.added.join(", ")}.`, "info");
    await loadPlan();
  } catch (err) { banner(err.message); }
}

async function planUndo(taskId) {
  try {
    await api(`/api/subjects/${state.subjectId}/plan/tasks/${encodeURIComponent(taskId)}/undo`, { method: "POST" });
    await loadPlan();
  } catch (err) { banner(err.message); }
}

async function planPatch(body) {
  try {
    await api(`/api/subjects/${state.subjectId}/plan`, { method: "PATCH", json: body });
    await loadPlan();
  } catch (err) { banner(err.message); }
}

// ---------------------------------------------------------------------------
// Calendar: the plan's schedule a month at a time. A day gone by shows what was ticked off on it, today and
// the days ahead what is planned. It is for looking: items are ticked off on the Plan tab.
// ---------------------------------------------------------------------------

const DAY_MS = 86400000;
const CAL_ROOM = 4;  // items named in a day's square; any more are counted ("+2 more")
// Dates are worked out in UTC, where every day is 24 hours long.
const utcOf = (iso) => Date.parse(`${iso}T00:00:00Z`);
const isoOf = (ms) => new Date(ms).toISOString().slice(0, 10);
const between = (v, lo, hi) => (v < lo ? lo : v > hi ? hi : v);
const calendarShown = () => !$("#view-calendar").classList.contains("hidden");
const longDate = (iso) => fmtDate(iso, { weekday: "long", month: "long", day: "numeric" });

async function loadCalendar() {
  const cal = state.cal;
  if (!state.subjectId) { cal.data = null; renderCalendar(); return; }
  try {
    const c = await api(`/api/subjects/${state.subjectId}/plan/calendar`);
    // The month and the day being looked at are kept from one look to the next, until a new study day starts.
    if (c.exists && cal.data?.today !== c.today) cal.day = cal.month = null;
    cal.data = c;
    if (c.exists) {
      cal.day = between(cal.day || c.today, c.first, c.exam_date);
      cal.month = between(cal.month || cal.day.slice(0, 7), c.first.slice(0, 7), c.exam_date.slice(0, 7));
    }
  } catch (err) {
    cal.data = null;
    banner(`Couldn't load the calendar: ${err.message}`);
  }
  renderCalendar();
}

// What a day's square says about its time, as [shown, read out]: done on a day gone by, to go today,
// planned on a day ahead.
function calTime(d, c) {
  if (d.date < c.today) return d.minutes_done ? [`✓ ${fmtMin(d.minutes_done)}`, `${fmtMin(d.minutes_done)} done`] : ["", "nothing ticked off"];
  if (d.minutes_left) return [fmtMin(d.minutes_left), `${fmtMin(d.minutes_left)} ${d.date === c.today ? "to go" : "planned"}`];
  if (d.date === c.today && d.minutes_done) return ["✓ done", "all done"];
  return d.budget ? ["", "nothing scheduled"] : ["off", "a day off"];
}

function calItem(e) {
  const cls = e.done ? "done" : e.kind === "exam" ? "exam" : e.where;
  const part = e.partial && !e.done ? " (part)" : "";
  return el("span", { class: `cal-item ${cls}`, title: `${e.title}${part} · ${fmtMin(e.minutes)}${e.done ? " · done" : ""}` }, e.short + part);
}

function calCell(iso, d, c) {
  const cal = state.cal;
  const dayOfMonth = +iso.slice(8);
  // The first of a month says which month it is, as does the first square when it belongs to the month before.
  const num = el("span", { class: "cal-num" }, dayOfMonth === 1 ? fmtDate(iso, { month: "short", day: "numeric" }) : String(dayOfMonth));
  const other = iso.slice(0, 7) === cal.month ? "" : " other";
  const isExam = iso === c.exam_date;
  if (!d && !isExam) return el("div", { class: `cal-cell out${other}` }, el("span", { class: "cal-head" }, num));

  const when = iso < c.today ? " past" : iso === c.today ? " today" : "";
  const cell = el("button", { class: `cal-cell${when}${other}${iso === cal.day ? " picked" : ""}`, "aria-pressed": String(iso === cal.day),
    onclick: () => {
      cal.day = iso;
      renderCalendar();
      // On a phone the day's details are under the month, mostly off screen: bring them up.
      $("#calDay").scrollIntoView({ block: "nearest", behavior: "smooth" });
    } });
  const items = el("span", { class: "cal-items" });
  let time = "", said = c.book ? "finish date" : "exam day";
  if (isExam) {
    items.append(el("span", { class: "cal-item exam" }, c.book ? "Finish date" : "Exam day"));
  } else {
    // Today's square has room for what is still to do before what is done.
    const entries = iso === c.today ? [...d.entries.filter((e) => !e.done), ...d.entries.filter((e) => e.done)] : d.entries;
    for (const e of entries.slice(0, entries.length > CAL_ROOM ? CAL_ROOM - 1 : CAL_ROOM)) items.append(calItem(e));
    if (entries.length > CAL_ROOM) items.append(el("span", { class: "cal-more" }, `+${entries.length - (CAL_ROOM - 1)}`, el("span", { class: "word" }, " more")));
    [time, said] = calTime(d, c);
    if (entries.length) said = `${entries.length} item${entries.length === 1 ? "" : "s"}, ${said}`;
  }
  cell.setAttribute("aria-label", `${iso === c.today ? "Today, " : ""}${longDate(iso)}: ${said}`);
  cell.append(el("span", { class: "cal-head" }, num, el("span", { class: "cal-time" }, time)), items);
  return cell;
}

function calEntry(e, c) {
  const meta = el("div", { class: "tmeta" },
    el("span", { class: `tag ${e.where}` }, e.where === "course" ? (c.provider || (c.book ? "Book" : "Course")) : "Tutor"),
    el("span", {}, e.label.replace(/^[^:]+: /, "")), el("span", {}, fmtMin(e.minutes)));
  if (e.done) meta.append(el("span", {}, e.partial ? "part done" : "done"));
  else if (e.partial) meta.append(el("span", {}, `part: ${fmtMin(e.task_left)} of it left in all`));
  if (e.result) meta.append(el("span", {}, `first attempt ${e.result.correct}/${e.result.total} (${Math.round(100 * e.result.correct / e.result.total)}%)`));
  const row = el("div", { class: `cal-entry${e.done ? " done" : ""}` }, el("div", { class: "ttitle" }, e.title), meta);
  if (!e.done) row.append(el("div", { class: "tdetail" }, e.detail));
  return row;
}

// The day that is picked, spelled out beside the month.
function renderCalDay(c, d) {
  const box = $("#calDay");
  const iso = state.cal.day;
  box.innerHTML = "";
  box.append(el("h3", {}, iso === c.today ? `Today, ${longDate(iso)}` : longDate(iso)));
  if (iso === c.exam_date) {
    const days = Math.round((utcOf(iso) - utcOf(c.today)) / DAY_MS);
    const name = c.book ? "Your finish date" : "Exam day";
    const rest = c.book ? " The plan's work all comes before it." : " Nothing else is planned for it.";
    box.append(el("p", { class: "cal-sub" }, days > 0 ? `${name}, ${days} day${days === 1 ? "" : "s"} from today.${rest}`
      : days === 0 ? `${name}.${rest}` : `${name}.`));
    return;
  }
  const done = d.minutes_done, left = d.minutes_left;
  let sub;
  if (iso < c.today) sub = done ? `${fmtMin(done)} of study ticked off.` : "Nothing was ticked off on this day.";
  else if (iso === c.today) {
    sub = left ? `${fmtMin(left)} to go${done ? `, ${fmtMin(done)} done` : ""}.` : done ? `All done for today (${fmtMin(done)}).` : "Nothing scheduled today.";
  } else if (left) sub = `${fmtMin(left)} planned. The day's study time is ${fmtMin(d.budget)}.`;
  else sub = d.budget ? "Nothing scheduled." : "A day off: no study time is set for this day.";
  if (d.custom && iso >= c.today && (left || d.budget)) sub += " Its time was changed for this day alone.";
  box.append(el("p", { class: "cal-sub" }, sub));
  // What is still to do comes first (today is the one day that holds both).
  for (const e of [...d.entries.filter((x) => !x.done), ...d.entries.filter((x) => x.done)]) box.append(calEntry(e, c));
  if (iso === c.today) box.append(el("div", { class: "row" }, el("button", { class: "small", onclick: () => showView("plan") }, "Tick these off on the Plan tab")));
  else if (iso > c.today && d.entries.length) box.append(el("p", { class: "muted small" }, "The days ahead are planned again whenever you tick something off or miss a day, so this can move."));
}

function renderCalendar() {
  const cal = state.cal, c = cal.data;
  $("#calEmpty").classList.toggle("hidden", !c || c.exists);
  $("#calMain").classList.toggle("hidden", !c?.exists);
  if (!c?.exists) return;
  const byDate = new Map(c.days.map((d) => [d.date, d]));
  $("#calTitle").textContent = fmtDate(`${cal.month}-01`, { month: "long", year: "numeric" });
  $("#calPrev").disabled = cal.month <= c.first.slice(0, 7);
  $("#calNext").disabled = cal.month >= c.exam_date.slice(0, 7);

  // Whole weeks, Monday first (as the plan's own weeks run), from the week the month starts in to the one it ends in.
  const grid = $("#calGrid");
  grid.innerHTML = "";
  const monday = utcOf("2024-01-01");
  for (let i = 0; i < 7; i++) grid.append(el("div", { class: "cal-dow" }, new Date(monday + i * DAY_MS).toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" })));
  const [year, month] = cal.month.split("-").map(Number);
  const first = Date.UTC(year, month - 1, 1), last = Date.UTC(year, month, 0);
  const from = first - ((new Date(first).getUTCDay() + 6) % 7) * DAY_MS;
  const to = last + ((7 - new Date(last).getUTCDay()) % 7) * DAY_MS;
  for (let t = from; t <= to; t += DAY_MS) grid.append(calCell(isoOf(t), byDate.get(isoOf(t)), c));

  const key = $("#calKey");
  key.innerHTML = "";
  key.append(el("span", { class: "cal-item course" }, c.provider || (c.book ? "Book" : "Course")),
    el("span", {}, c.book ? "on your own" : "in your course"),
    el("span", { class: "cal-item tutor" }, "Tutor"), el("span", {}, "with the tutor"),
    el("span", { class: "cal-item exam" }, c.book ? "Finish" : "Exam"), el("span", {}, c.book ? "your finish date" : "timed, one sitting"),
    el("span", { class: "cal-item done" }, "Done"), el("span", {}, "ticked off"));
  renderCalDay(c, byDate.get(cal.day));
}

// Move the month shown by one, or (0) go back to today.
function calMove(months) {
  const cal = state.cal, c = cal.data;
  if (!c?.exists) return;
  if (!months) {
    cal.day = between(c.today, c.first, c.exam_date);
    cal.month = cal.day.slice(0, 7);
  } else {
    const [year, month] = cal.month.split("-").map(Number);
    cal.month = between(isoOf(Date.UTC(year, month - 1 + months, 1)).slice(0, 7), c.first.slice(0, 7), c.exam_date.slice(0, 7));
  }
  renderCalendar();
}

// ---------------------------------------------------------------------------
// Wiring
// ---------------------------------------------------------------------------

function showView(name) {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.view === name));
  document.querySelectorAll(".view").forEach((v) => v.classList.toggle("hidden", v.id !== `view-${name}`));
  if (name === "plan" && state.plan) loadPlan();
  if (name === "calendar") loadCalendar();
  if (name === "materials") loadCourse();
}

function isTyping(e) {
  const t = e.target;
  return t instanceof HTMLInputElement || t instanceof HTMLTextAreaElement || t instanceof HTMLSelectElement || t.isContentEditable;
}

// Push-to-talk: Space held down, or the mic button held (a phone has no Space key).
function pttStart() {
  if (settings.mode !== "ptt" || !state.sessionId || state.ended || state.paused) return;
  listen.pttHeld = true;
  clearHeard();
  if (listen.localStatus === "unavailable") listen.localLang = ""; // a press is a click: try on-device again
  syncRecognition();
}

function pttEnd() {
  if (settings.mode !== "ptt" || !listen.pttHeld) return;
  listen.pttHeld = false;
  if (listen.running && listen.rec) {
    listen.pttSubmit = true; // submit once the last words are finalised
    closeRecognition("stop");
  } else submitSpeech("push-to-talk");
  updateVoiceUI();
}

document.addEventListener("keydown", (e) => {
  if (isTyping(e) || document.querySelector("dialog[open]")) return;
  if (e.code === "Space") {
    e.preventDefault();
    // Space is the talk/interrupt key: never let it also press a focused button.
    if (document.activeElement instanceof HTMLButtonElement) document.activeElement.blur();
    if (e.repeat) return;
    if (isSpeaking()) stopSpeaking();
    pttStart();
  } else if ((e.key === "m" || e.key === "M") && !state.paused) { // a paused session's mic stays closed
    listen.on = !listen.on;
    syncRecognition();
  } else if (e.key === "Enter" && settings.mode === "handsfree" && (listen.finalText + listen.interim).trim()) {
    e.preventDefault(); // send what has been heard so far, without waiting for the pause
    submitSpeech("Enter");
  }
});

document.addEventListener("keyup", (e) => {
  if (e.code !== "Space") return;
  if (!isTyping(e)) e.preventDefault();
  pttEnd();
});

function wire() {
  document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => showView(t.dataset.view)));
  $("#subjectSelect").addEventListener("change", async (e) => {
    state.subjectId = e.target.value;
    localStorage.setItem("tutor.subject", state.subjectId);
    state.planAll = null;
    state.course = null;
    Object.assign(state.cal, { data: null, month: null, day: null });
    $("#courseSource").value = "";
    await refreshDetail();
    await loadPlan();
    await loadCourse();
  });
  $("#startBtn").addEventListener("click", () => startSession());
  $("#planStartBtn").addEventListener("click", () => startSession());
  $("#planBuildBtn").addEventListener("click", async () => {
    const exam = $("#pbExam").value;
    if (!exam) { $("#pbExam").focus(); return; }
    const today = $("#pbToday").value;
    try {
      await api(`/api/subjects/${state.subjectId}/plan`, { method: "POST", json: {
        exam_date: exam, weekday_min: +$("#pbWeekday").value || 0, weekend_min: +$("#pbWeekend").value || 0,
        today_min: today === "" ? null : +today } });
      banner("");
      await loadPlan();
    } catch (err) { banner(err.message); }
  });
  $("#planDayBtn").addEventListener("click", () => {
    const v = $("#planDayMin").value;
    planPatch({ day: state.plan.today.date, day_min: v === "" ? null : +v });
    $("#planDayMin").value = "";
  });
  $("#planSaveBtn").addEventListener("click", () => planPatch({
    exam_date: $("#psExam").value || null, weekday_min: +$("#psWeekday").value, weekend_min: +$("#psWeekend").value }));
  $("#planAllBtn").addEventListener("click", async () => {
    const all = $("#planAll");
    const show = all.classList.contains("hidden");
    all.classList.toggle("hidden", !show);
    $("#planAllBtn").textContent = show ? "Hide" : "Show";
    if (show) await loadPlan(true); else { state.planAll = null; renderPlan(); }
  });
  $("#calPrev").addEventListener("click", () => calMove(-1));
  $("#calNext").addEventListener("click", () => calMove(1));
  $("#calTodayBtn").addEventListener("click", () => calMove(0));
  $("#calToPlanBtn").addEventListener("click", () => showView("plan"));
  // End asks first. A tap in the first second after End took Start's place was meant for Start (a double tap,
  // or a second "did that work?" tap), so it does nothing at all.
  $("#endBtn").addEventListener("click", () => {
    if (Date.now() - state.endShownAt < 1000) return;
    $("#endDlg").returnValue = "";
    $("#endDlg").showModal();
  });
  $("#endDlg").addEventListener("close", () => { if ($("#endDlg").returnValue === "end") endSession(); });
  $("#pauseBtn").addEventListener("click", () => setPaused(!state.paused));
  setInterval(() => { if (clockRunning()) renderClock(); }, 500);
  // Push-to-talk on the mic button: held while you speak, sent when you let go. Pointer capture keeps the release
  // coming here even if the finger slides off the button.
  const mic = $("#micBtn");
  let pressedAt = 0, interrupted = false;
  mic.addEventListener("pointerdown", (e) => {
    if (settings.mode !== "ptt" || mic.disabled || e.button !== 0) return;
    e.preventDefault();
    try { mic.setPointerCapture(e.pointerId); } catch { /* a pointer already gone: pointerup still comes here */ }
    pressedAt = Date.now();
    interrupted = isSpeaking();
    if (interrupted) stopSpeaking();
    pttStart();
  });
  const release = () => {
    if (!pressedAt) return;
    const quick = Date.now() - pressedAt < 400;
    pressedAt = 0;
    pttEnd();
    // A quick tap that wasn't cutting the tutor off: they don't know it has to be held.
    if (quick && !interrupted) banner(`Push-to-talk is on: hold the mic button${touchScreen() ? "" : " (or Space)"} while you speak, and let go to send.`, "info");
  };
  mic.addEventListener("pointerup", release);
  mic.addEventListener("pointercancel", release);
  mic.addEventListener("lostpointercapture", release);
  mic.addEventListener("click", () => {
    if (settings.mode === "ptt") return; // held, not clicked: see the pointer handlers above
    listen.on = !listen.on;
    // On-device recognition that couldn't be set up (its language pack needs a click to download): try again.
    if (listen.on && listen.localStatus === "unavailable") listen.localLang = "";
    syncRecognition();
  });
  $("#stopSpeakBtn").addEventListener("click", stopSpeaking);
  $("#repeatBtn").addEventListener("click", () => state.lastReply && speakWhole(state.lastReply));
  $("#textForm").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("#textInput").value.trim();
    if (!text && !attach.items.length) {
      // Send with the box empty sends what the mic has heard so far without waiting for the pause, as Enter does
      // with no box focused. On a phone, with no Enter key, this is the only way to.
      if (settings.mode === "handsfree" && (listen.finalText + listen.interim).trim()) submitSpeech("Send");
      return;
    }
    $("#textInput").value = "";
    if (!state.sessionId || state.ended) { banner("Start a session first."); return; }
    sendMessage(text);
  });
  if (touchScreen()) $("#textInput").placeholder = "Or type here"; // no Enter key or Ctrl+V to mention
  // The cost's breakdown and the answer count's set are in tooltips, which a phone never shows (and a narrow
  // screen shows only the cost): a tap spells them out, and another puts them away.
  const toggleInfo = (text) => {
    if (!text) return;
    const shown = !$("#banner").classList.contains("hidden") && $("#banner").textContent === text;
    banner(shown ? "" : text, "info");
  };
  $("#usage").addEventListener("click", () => toggleInfo([$("#usage").title,
    tts.chars ? `ElevenLabs voice: ${(tts.chars / 1000).toFixed(1)}k characters spoken.` : ""].filter(Boolean).join("\n")));
  $("#tallyChip").addEventListener("click", () => toggleInfo($("#tallyChip").title));
  $("#attachBtn").addEventListener("click", () => $("#attachInput").click());
  $("#attachInput").addEventListener("change", (e) => { addAttachments(e.target.files); e.target.value = ""; });
  document.addEventListener("paste", (e) => {
    if ($("#view-session").classList.contains("hidden")) return;
    const files = [...(e.clipboardData?.files || [])];
    if (!files.length) return; // ordinary text pastes as usual
    e.preventDefault();
    addAttachments(files);
  });
  const talk = $(".talk-panel");
  talk.addEventListener("dragover", (e) => {
    if (![...(e.dataTransfer?.types || [])].includes("Files")) return;
    e.preventDefault();
    talk.classList.add("dropping");
  });
  talk.addEventListener("dragleave", (e) => { if (!talk.contains(e.relatedTarget)) talk.classList.remove("dropping"); });
  talk.addEventListener("drop", (e) => {
    if (!e.dataTransfer?.files?.length) return;
    e.preventDefault();
    talk.classList.remove("dropping");
    addAttachments(e.dataTransfer.files);
  });
  $("#boardPrev").addEventListener("click", () => { state.boardIdx--; renderBoard(); });
  $("#boardNext").addEventListener("click", () => { state.boardIdx++; renderBoard(); });
  // Answer choices on the board: tapping one answers for you.
  // (Choices of a question already answered are shown, not buttons: tapping them does nothing.)
  $("#board").addEventListener("click", (e) => {
    const c = e.target.closest("button.choice");
    if (!c || !state.sessionId || state.ended) return;
    $("#board").querySelectorAll("button.choice").forEach((x) => x.classList.toggle("picked", x === c));
    // The wording goes too: the letters on the board may not be the ones on the learner's own platform.
    const wording = (c.querySelector(".ch-t")?.textContent || "").trim();
    sendMessage(`I'll go with ${c.dataset.choice}${wording ? `: ${wording}` : ""}.`);
  });
  $("#topicFilter").addEventListener("input", renderProgress);

  $("#settingsBtn").addEventListener("click", openSettings);
  ["#voiceSelect", "#rateInput", "#silenceInput", "#thinkInput", "#bargeInput", "#langInput", "#cloudSpeechInput"].forEach((s) => $(s).addEventListener("change", readSettings));
  ["#rateInput", "#silenceInput", "#thinkInput"].forEach((s) => $(s).addEventListener("input", readSettings));
  $("#termsInput").addEventListener("change", () => setTerms($("#termsInput").checked));
  // Only what is shown changes: the mic carries on as it was (readSettings would restart it).
  $("#timingsInput").addEventListener("change", () => {
    settings.voiceTimings = $("#timingsInput").checked;
    saveSettings();
    syncVoiceTimings();
  });
  document.querySelectorAll('input[name="mode"]').forEach((r) => r.addEventListener("change", readSettings));
  $("#keysBtn").addEventListener("click", () => openKeys());
  $("#keysForm").addEventListener("submit", saveKeys);
  $("#providerSelect").addEventListener("change", showProvider);
  $("#keysLaterBtn").addEventListener("click", () => $("#keysDlg").close());
  $("#testVoiceBtn").addEventListener("click", () => speakWhole("Let's look at this together. What do you think the first step is?"));

  // The boxes for the kind picked: language practice asks which language, and "About it" says what helps.
  const showKind = () => {
    const kind = $("#newSubjectStyle").value, isLang = kind === "language";
    $("#newSubjectLangRow").classList.toggle("hidden", !isLang);
    $("#newSubjectLang").required = isLang;
    $("#newSubjectDesc").placeholder = KINDS[kind]?.about || (kind === "discussion"
      ? "The book, the translation or edition, what you want from talking about it…" : "Course, exam, textbook, exam date…");
    $("#newSubjectName").placeholder = { language: "e.g. Spanish", interview: "e.g. Analyst interview at Acme",
      "teach-back": "e.g. Biology, taught back", rehearsal: "e.g. Conference talk" }[kind] || (kind === "discussion" ? "e.g. Inferno" : "e.g. CPA FAR");
  };
  $("#newSubjectStyle").addEventListener("change", showKind);
  $("#newSubjectBtn").addEventListener("click", () => { $("#subjectForm").reset(); showKind(); $("#subjectDlg").showModal(); });
  $("#subjectDlg").addEventListener("close", async () => {
    if ($("#subjectDlg").returnValue !== "create") return;
    try {
      const s = await api("/api/subjects", { method: "POST", json: { name: $("#newSubjectName").value,
        description: $("#newSubjectDesc").value, style: $("#newSubjectStyle").value,
        language: $("#newSubjectStyle").value === "language" ? $("#newSubjectLang").value.trim() : "" } });
      state.subjectId = s.id;
      localStorage.setItem("tutor.subject", s.id);
      await loadSubjects();
      showView("materials");
    } catch (err) { banner(err.message); }
  });

  // Delete the subject on show, after asking. Not with a session open in it: that is ended first.
  $("#deleteSubjectBtn").addEventListener("click", () => {
    const s = state.subjects.find((x) => x.id === state.subjectId);
    if (!s) return;
    if (state.sessionId && !state.ended) { banner(`End the session first, then delete ${s.name}.`, "info"); return; }
    $("#deleteTitle").textContent = `Delete ${s.name}?`;
    $("#deleteDlg").returnValue = "";
    $("#deleteDlg").showModal();
  });
  $("#deleteDlg").addEventListener("close", async () => {
    if ($("#deleteDlg").returnValue !== "delete" || !state.subjectId) return;
    try {
      const r = await api(`/api/subjects/${state.subjectId}`, { method: "DELETE" });
      state.subjectId = null;
      localStorage.removeItem("tutor.subject");
      state.planAll = null;
      state.course = null;
      Object.assign(state.cal, { data: null, month: null, day: null });
      $("#courseSource").value = "";
      await loadSubjects(); // shows the first of the subjects left, if there is one
      if (state.subjectId) localStorage.setItem("tutor.subject", state.subjectId);
      await loadPlan();
      await loadCourse();
      banner(`${r.deleted} was deleted. To undo that, or to erase it for good, see the folder ${r.kept_in}`, "info");
    } catch (err) { banner(err.message); }
  });

  $("#saveDescBtn").addEventListener("click", async () => {
    if (!state.subjectId) return;
    const json = { description: $("#subjectDesc").value };
    if (state.detail?.subject.style === "language") json.language = $("#subjectLang").value.trim();
    try {
      await api(`/api/subjects/${state.subjectId}`, { method: "PATCH", json });
    } catch (err) { $("#descSaved").textContent = err.message; return; }
    $("#descSaved").textContent = "Saved. Applies from the next session.";
    if ("language" in json) refreshDetail().catch(() => {});
  });
  $("#materialInput").addEventListener("change", async (e) => {
    if (!state.subjectId || !e.target.files.length) return;
    const files = [...e.target.files];
    const form = new FormData();
    for (const f of files) form.append("files", f);
    e.target.value = "";
    // A big PDF over a phone's connection takes a while to send: say so, rather than nothing happening.
    const btn = $("#materialInput").closest("label");
    btn.classList.add("busy");
    btn.firstChild.textContent = `Uploading ${files.length === 1 ? files[0].name : `${files.length} files`}…`;
    try {
      await api(`/api/subjects/${state.subjectId}/materials`, { method: "POST", body: form });
      await refreshDetail();
    } catch (err) { banner(err.message); }
    finally {
      btn.classList.remove("busy");
      btn.firstChild.textContent = "Add files";
    }
  });
  $("#courseText").addEventListener("input", () => {
    $("#courseSaved").textContent = "";
    delete $("#courseDraftBtn").dataset.sure;
    renderCourse();
  });
  $("#courseSaveBtn").addEventListener("click", () => checkCourse(true));
  $("#courseCheckBtn").addEventListener("click", () => checkCourse(false));
  $("#courseRevertBtn").addEventListener("click", () => {
    $("#courseText").value = state.course?.text || "";
    showCourseIssues(state.course?.exists ? state.course : {});
    $("#courseSaved").textContent = "";
    renderCourse();
  });
  $("#courseDraftBtn").addEventListener("click", draftCourse);
  $("#trackerInput").addEventListener("change", async (e) => {
    if (!state.subjectId || !e.target.files.length) return;
    const form = new FormData();
    form.append("file", e.target.files[0]);
    e.target.value = "";
    try {
      const r = await api(`/api/subjects/${state.subjectId}/import-topics`, { method: "POST", body: form });
      $("#importResult").textContent = `Read ${r.rows} rows, added ${r.added} topics.`;
      await refreshDetail();
    } catch (err) { banner(err.message); }
  });
}

async function init() {
  wire();
  if (!SR) banner(onIOS
    ? "Voice input isn't available in this browser. On an iPhone or iPad, open the app in Safari. You can still type to the tutor."
    : "Voice input needs Chrome or Edge. In this browser you can still type to the tutor.", "info");
  loadVoices();
  updateVoiceUI();
  syncVoiceTimings();
  try {
    await loadSubjects();
    const resumed = await resumeSession();
    const p = await loadPlan(false);
    if (p?.exists && !resumed) showView("plan"); // open on today's plan, unless a session is in progress
  } catch (err) {
    banner(`Couldn't load subjects: ${err.message}`);
  }
  const check = await api("/api/check").catch((err) => ({ ok: false, error: err.message }));
  state.keysEditable = !!check.setup;
  showAi(check.provider_name);
  if (!check.ok) banner(`${state.ai} API: ${check.error}`);
  // No working Claude key, on your own computer: ask for one here rather than send anyone to the .env file.
  if (!check.ok && check.keys && check.setup) openKeys(check.keys, check.error);
}

init();
