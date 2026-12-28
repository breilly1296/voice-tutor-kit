"use strict";

// ---------------------------------------------------------------------------
// Speech output, one sentence at a time, in an ElevenLabs voice. Each sentence's audio arrives as a stream of raw
// samples and is played through Web Audio a piece at a time as it comes, so the tutor starts talking well before
// ElevenLabs has finished the sentence.
// ---------------------------------------------------------------------------

const speech = {
  queue: [],         // the sentences to come: { text, points, turn, previous, audio, sources, at }
  current: null,     // the one being said, or whose sound is on its way
  buffer: "",        // words that aren't a whole sentence yet
  turn: null,        // the turn whose reply is coming in (turns.js)
  begun: false,      // the tutor can be heard: until it is done the mic is shut, unless they have headphones on
  held: false,       // it has something to say, but the learner is talking: see holdReply
  muteTurn: false,   // the rest of this reply isn't spoken
  streamDone: true,  // the reply is over
  wordsDone: true,   // all of its words are here, though it may still be writing on the board
  lastSentence: "",  // the last one that could be heard
  pointed: "",       // the words on the board it is pointing at
  spoken: "",        // the end of what it has said so far, sent with each sentence so the voice carries on in the same tone
};
// Voice state. The API key stays on the server; the browser only receives audio.
const tts = { available: false, voices: [], defaultVoice: "", minSpeed: 0.7, maxSpeed: 1.2, failedUntil: 0,
              warned: "", error: "", chars: 0 };
const audioCache = new Map(); // recent sentences' audio, so Repeat and "Hear it" don't pay twice
const PREFETCH = 3;           // sentences synthesised ahead of the one playing
const LEAD = 0.25;            // seconds of a sentence in hand before it starts, so a slow network doesn't stutter it
const NO_SOUND_MS = 2500;     // a sentence that can't be heard for this long: the reply can be read meanwhile
const STALL_MS = 8000;        // a sentence whose sound stops coming for this long is left at what came
let audioCtx = null, volume = null; // everything the tutor says goes through `volume`
let closeBlocked = null;      // takes away the notice that the browser keeps the sound off

function audio() {
  if (!audioCtx) {
    audioCtx = new (window.AudioContext || window.webkitAudioContext)();
    audioCtx.onstatechange = () => setTimeout(() => { if (isAloud() && audioCtx.state !== "running") soundBlocked(); }, 1500);
    volume = audioCtx.createGain();
    volume.connect(audioCtx.destination);
  }
  return audioCtx;
}

// A browser (an iPhone above all) lets sound play only once a tap or key press has started it, and the tutor's
// replies arrive later, after a request. So any tap or key press while sound isn't allowed starts the audio and
// plays a moment of silence. An iPhone stops it again after a call or a while in the background: the next tap
// starts it again.
function unlockAudio() {
  const ctx = audio();
  if (ctx.state === "running") return;
  ctx.resume().then(() => {
    if (!closeBlocked) return;
    closeBlocked();
    closeBlocked = null;
    hearLast(); // what the browser kept quiet
  }).catch(() => { /* refused: the next tap tries again */ });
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
const useVoice = () => tts.available && Date.now() >= tts.failedUntil && !!ttsVoice();
const ttsSpeed = () => Math.min(tts.maxSpeed, Math.max(tts.minSpeed, settings.rate));
const isSpeaking = () => !!speech.current || speech.queue.length > 0;
// ...and is it out loud: a sentence whose sound is still being fetched can't be mistaken for the learner's voice.
const isAloud = () => speech.begun && isSpeaking();

// ---------------------------------------------------------------------------
// From words to sentences
// ---------------------------------------------------------------------------

const ARROW = /\s*(?:[→⇒⟶⟹➔➜➞➡←⇐↔⇔]\uFE0F?|<?[-=]+>)\s*/g;
const EMOJI = /[\u{1F000}-\u{1FAFF}\p{Emoji_Presentation}✓✔✗✘\uFE0F\u20E3]\u200D?|\p{Extended_Pictographic}(?=\uFE0F)/gu;

// An arrow is "to" from one number to another, or after a "from"; anything else ("prices up → sales down") is only a pause.
function sayArrow(arrow, at, all) {
  const before = all.slice(0, at), after = all.slice(at + arrow.length);
  if (!/[\p{L}\p{N}%)"”’]$/u.test(before) || !after) return " ";
  return (/\d[%kmb]?$/i.test(before) && /^[-−$€£]?\d/.test(after)) || /\bfrom(?: (?!to )[^\s,;:]+){1,3}$/i.test(before) ? " to " : ", ";
}

// A sentence as the voice gets it: without what is only there to be seen, nor the ids by which the tutor knows an idea in
// the notebook or something to bring back, "(idea-2)" or "(r14)". "" if there is nothing to say in it.
function cleanForSpeech(text) {
  const { ideas = [], progress } = state.detail || {}, ids = [...ideas, ...(progress?.review || [])].map((i) => i.id);
  const onlyIds = (words) => words.split(/,? and |, ?/).every((x) => ids.includes(x));
  const said = text.replace(/\s*[([]([^()[\]]+)[)\]]/g, (all, inside) => (onlyIds(inside) ? "" : all))
    .replace(/\bidea-(\d+)\b/g, (id, n) => (ids.includes(id) ? `idea ${n}` : id)).replace(/[*_#`|~{}]/g, "")
    .replace(/[↑⬆]/g, " up ").replace(/[↓⬇]/g, " down ").replace(ARROW, sayArrow).replace(EMOJI, " ")
    .replace(/>/g, "").replace(/\s+/g, " ").replace(/ (?=[.,!?;:…]+(?: |$))/g, "").trim();
  return /[\p{L}\p{N}]/u.test(said) ? said : "";
}

// A full stop that doesn't end the sentence: "Dr. Cash", "e.g. rent", and the number of an item in a list.
const NOT_AN_END = /(?:(?:^|[\s("“])(?:Mr|Mrs|Ms|Dr|Cr|Prof|St|vs|e\.g|i\.e|cf|approx|pp|U\.S|Co|Inc|Corp|Ltd|Jan|Feb|Aug|Sept|Oct|Nov|Dec)|^\s*\d{1,2})\.$/i;

// Where the first whole sentence in these words ends (what may come next included), or 0 if there is none yet.
function sentenceEnd(text) {
  const end = /[.!?…]["'”’)\]}]*\s+|\n+/g;
  for (let m; (m = end.exec(text));) {
    const at = m.index + m[0].length, upTo = text.slice(0, m.index + 1);
    if (NOT_AN_END.test(upTo) || (/\bno\.$/i.test(upTo) && /\d/.test(text[at]))) continue;
    const said = text.slice(0, at);
    if (said.split("{").length > said.split("}").length && !m[0].includes("\n")) continue; // in the middle of what it points at
    return at;
  }
  return 0;
}

// The words in braces are on the board, and are pointed at as they are said: which, and how far into the sentence (0 to 1).
function pointsIn(raw) {
  const points = [], text = raw.replace(/\{([^{}\n]{1,160})\}/g, "$1");
  let braces = 0;
  for (const m of raw.matchAll(/\{([^{}\n]{1,160})\}/g)) {
    points.push({ words: m[1], at: (m.index - braces) / text.length });
    braces += 2;
  }
  return { text, points };
}

function enqueue(raw, turn = speech.turn) {
  const { text, points } = pointsIn(raw.trim()), clean = cleanForSpeech(text);
  if (!clean) return;
  const from = turn ? turn.reply.length - speech.buffer.length : 0, to = from + raw.length; // its place in the reply (see showWords)
  speech.queue.push({ text, points, turn, from, to, previous: speech.spoken, audio: null, sources: [], timers: [], at: 0 });
  if (turn) turn.said += text.length;
  speech.spoken = [...`${speech.spoken} ${clean}`.trim()].slice(-400).join(""); // (whole letters: half of one can't be sent)
}

// A reply is about to come. What is still to be heard of an earlier one is said first.
function startVoice(turn) {
  Object.assign(speech, { turn, streamDone: false, wordsDone: false, spoken: "", buffer: "",
                          muteTurn: (state.paused && turn.kind !== "end") || !!turn.unspoken });
  if (isSpeaking()) return;
  Object.assign(speech, { begun: false, held: listen.pttHeld }); // (they are holding the key to talk: it waits until they let go)
  pointAtBoard("");
}

function speakDelta(delta) {
  speech.buffer += delta;
  speech.wordsDone = false;
  // Peel off whole sentences, so that speech starts before the reply has finished coming.
  for (let end; (end = sentenceEnd(speech.buffer));) {
    enqueue(speech.buffer.slice(0, end));
    speech.buffer = speech.buffer.slice(end);
  }
  prefetch();
  pump();
}

function flushSpeech() {
  if (!speech.muteTurn) enqueue(speech.buffer);
  speech.buffer = "";
  speech.wordsDone = true;
  speech.streamDone = !state.busy;
  prefetch();
  pump();
}

// Says something whole: turn, for a reply that hasn't been heard; without one, something said again, or only said in passing.
function speakWhole(text, turn = null) {
  dropSpeech();
  Object.assign(speech, { spoken: "", held: listen.pttHeld }); // (they are holding the key to talk: it waits until they let go)
  if (turn) turn.spokenAt = 0; // (it was a pause that kept them waiting for it, say, and not the tutor: see noteFirstSound)
  let rest = text;
  for (let end; (end = sentenceEnd(rest));) {
    enqueue(rest.slice(0, end), turn);
    rest = rest.slice(end);
  }
  sayAside(rest, turn);
}

function sayAside(text, turn = null) {
  enqueue(text, turn);
  prefetch();
  pump();
}

// ---------------------------------------------------------------------------
// From sentences to sound
// ---------------------------------------------------------------------------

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
  const ctrl = item.ctrl = new AbortController();
  let stalled;
  const alive = () => {
    clearTimeout(stalled);
    stalled = setTimeout(() => ctrl.abort(new Error("The voice took too long.")), STALL_MS);
  };
  alive();
  (async () => {
    const r = await fetch("/api/voice/speak", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, voice, speed, previous_text: item.previous || "" }),
      signal: ctrl.signal,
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
      alive();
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
  })().catch((err) => { a.error = err; }).finally(() => {
    clearTimeout(stalled);
    a.done = true;
    a.onchange?.();
  });
  return a;
}

function prefetch() {
  if (!useVoice()) return;
  for (const item of [speech.current, ...speech.queue].filter(Boolean).slice(0, PREFETCH)) item.audio ||= fetchAudio(item);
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
    if (speech.streamDone || speech.wordsDone) onSpeechIdle();
    return;
  }
  const item = speech.current = speech.queue.shift();
  showWords(item.turn);
  setTimeout(() => { if (speech.current === item && !item.at && !speech.held) showWords(item.turn, true); }, NO_SOUND_MS);
  updateVoiceUI();
  prefetch();
  playAudio(item);
}

// Plays a sentence's pieces back to back as they arrive. A sentence with no audio (the service refused it, the network
// failed) is skipped: it is on the screen, and the tutor carries on with the next one. One cut short plays what
// came.
function playAudio(item) {
  const a = item.audio ||= fetchAudio(item);
  const ctx = audio();
  let next = 0;    // the next piece to schedule
  let until = 0;   // when the pieces scheduled so far run out, in the audio clock's time
  let playing = 0; // pieces scheduled that haven't finished
  const step = () => {
    if (speech.current !== item) return;
    // The first piece waits for a little in hand (unless that is all there is), so a slow network doesn't stutter it...
    if (next === 0 && !a.done && a.seconds < LEAD) return;
    // ...and for the learner, who is talking (releaseReply comes back here), and for the browser to allow it.
    if (next === 0 && ((speech.held && !speech.begun) || ctx.state !== "running")) return;
    if (next === 0 && a.parts.length) canBeHeard(item);
    while (next < a.parts.length) {
      const src = ctx.createBufferSource();
      src.buffer = a.parts[next++];
      src.connect(volume);
      until = Math.max(until, ctx.currentTime + 0.03); // a piece that came late starts as soon as it can
      src.start(until);
      until += src.buffer.duration;
      playing++;
      src.onended = () => { playing--; step(); };
      item.sources.push(src);
    }
    if (a.done && !playing) {
      a.onchange = null;
      if (a.error && !next) voiceFailed(a.error);
      if (next && item.turn) item.turn.sounded += item.text.length;
      item.timers.forEach(clearTimeout);
      const last = item.points.at(-1)?.words; // (said before its time, if the voice was quicker than reckoned: see point)
      if (next && last && speech.pointed !== last && !speech.queue.length) pointAtBoard(last);
      speech.current = null;
      pump();
    }
  };
  a.onchange = step;
  if (ctx.state !== "running") {
    ctx.resume().then(step).catch(() => {});
    setTimeout(() => { if (speech.current === item && ctx.state !== "running") soundBlocked(); }, 1500);
  }
  step();
}

// Sound isn't allowed yet (no tap since the page opened, or an iPhone that stopped it): say so rather than wait for ever,
// and say it all once it is.
function soundBlocked() {
  dropSpeech();
  if (state.busy) speech.muteTurn = true;
  state.unheard = !!state.sessionId;
  closeBlocked ||= notify(`The browser keeps the sound off until you ${touchScreen() ? "tap" : "click"} the page. `
    + `${touchScreen() ? "Tap" : "Click"} anywhere to hear the tutor.`, { sticky: true });
  onSpeechIdle();
}

// A sentence's first sound is about to play. With the reply's first the mic shuts: now, and not while the sound was still
// being fetched, so the last thing the learner says before it is still heard.
function canBeHeard(item) {
  item.at = audio().currentTime;
  speech.lastSentence = item.text;
  if (item.turn) item.turn.heard = true;
  point(item);
  if (speech.begun) return;
  speech.begun = true;
  noteFirstSound(item.turn);
  if (!settings.bargeIn) {
    closeRecognition("abort"); // it had heard nothing (or this would be on hold): whatever comes now is the tutor
    setAudioSession("playback");
  }
  updateVoiceUI();
}

// Points at the words on the board as they are said. The last ones stay lit until the tutor says something else: they are
// often what it has just asked about.
function point(item) {
  pointAtBoard("");
  const seconds = item.audio.done ? item.audio.seconds : item.text.length / (15 * ttsSpeed());
  item.timers = item.points.map(({ words, at }) => setTimeout(pointAtBoard, 1000 * at * seconds, words));
}

function pointAtBoard(words) {
  if (words) pointAt(words); else if (speech.pointed) pointOff();
  speech.pointed = words;
}

// The learner is talking, or has begun to again, while the tutor is quiet: what it has to say waits, unspoken. What they say
// then takes it back (see goOn), or they turn out to have said nothing and it is spoken after all.
function holdReply() {
  if (speech.held || isAloud() || !(state.busy || isSpeaking())) return;
  speech.held = true;
  updateVoiceUI();
}

function releaseReply() {
  if (!speech.held || listen.pttHeld) return; // (while they hold the key to talk it goes on waiting)
  speech.held = false;
  speech.current?.audio?.onchange?.();
  updateVoiceUI();
}

// Quieter for a moment: they have murmured something, and may be about to say more (see listening.js).
function soften(on) {
  if (volume) volume.gain.setTargetAtTime(on ? 0.3 : 1, audioCtx.currentTime, 0.06);
}

// A short falling note, for someone who is looking at something else.
function note(from, to, loud, seconds, wait = 0) {
  if (audio().state !== "running") return;
  const t = audioCtx.currentTime + wait, osc = audioCtx.createOscillator(), gain = audioCtx.createGain();
  osc.frequency.setValueAtTime(from, t);
  osc.frequency.exponentialRampToValueAtTime(to, t + seconds / 2);
  gain.gain.setValueAtTime(loud, t);
  gain.gain.exponentialRampToValueAtTime(0.0005, t + 0.9 * seconds);
  osc.connect(gain).connect(audioCtx.destination);
  osc.start(t);
  osc.stop(t + seconds);
}

// A soft click when what they said has been sent (Settings).
const sentClick = () => { if (settings.click) note(880, 660, 0.05, 0.1); };
// Two lower ones: what they said didn't arrive.
function lostSound() {
  note(520, 500, 0.08, 0.25);
  note(390, 370, 0.08, 0.35, 0.22);
}

// ---------------------------------------------------------------------------
// Stopping
// ---------------------------------------------------------------------------

// They have cut the tutor off. Their next message says in what (see cutOff), if there was something they missed.
function stopSpeaking() {
  if (!isSpeaking() && !speech.buffer) return;
  if (speech.begun && (speech.current?.turn || speech.queue[0]?.turn) && !nearlyDone(speech.current)) state.interruptedAfter = speech.lastSentence;
  dropSpeech();
  if (state.busy) speech.muteTurn = true; // the rest of this reply isn't spoken
  onSpeechIdle();
}

// Whether it was in the last words of its last sentence.
function nearlyDone(item) {
  if (!item?.at || !item.audio.done || speech.queue.length || speech.buffer || !speech.wordsDone) return false;
  return audio().currentTime - item.at > 0.6 * item.audio.seconds;
}

// Whatever is being said stops here. Returns the sentence the tutor was cut off in, now or by an earlier Stop.
function cutOff() {
  stopSpeaking();
  const cut = state.interruptedAfter;
  state.interruptedAfter = "";
  return cut;
}

// Drops what is being said and what was to follow (or of it what `which` says), without counting it as cutting the tutor off.
function dropSpeech(which = () => true) {
  for (const item of [speech.current, ...speech.queue]) if (item && which(item)) item.ctrl?.abort();
  speech.queue = speech.queue.filter((item) => !which(item));
  speech.buffer = "";
  showWords(speech.turn);
  if (!speech.current || !which(speech.current)) return;
  silence(speech.current);
  Object.assign(speech, { current: null, begun: false, held: false });
}

function silence(item) {
  if (item.audio) item.audio.onchange = null;
  item.timers.forEach(clearTimeout);
  for (const src of item.sources) {
    src.onended = null;
    try { src.stop(); } catch { /* not started */ }
  }
  if (!item.at || !item.turn) return;
  const part = (audio().currentTime - item.at) / Math.max(item.audio.seconds, item.text.length / 20);
  item.turn.sounded += Math.round(item.text.length * Math.min(1, Math.max(0, part)));
}

// How much of a turn's reply was heard, from 0 to 1; null if nothing of it was to be. For the transcript.
const heardPart = (turn) => (turn?.said ? Math.min(1, Math.round(100 * turn.sounded / turn.said) / 100) : null);

function onSpeechIdle() {
  showWords(speech.turn);
  if (speech.streamDone || speech.wordsDone) {
    Object.assign(speech, { begun: false, held: false });
    // Also if its sound never came: it has been there to read. (Unless they stopped it as it began: see goOn.)
    if (speech.turn?.reply && !speech.turn.stopping) speech.turn.heard = true;
  }
  soften(false);
  updateVoiceUI();
  syncRecognition();
  nowQuiet();
}

// ---------------------------------------------------------------------------
// The voice service
// ---------------------------------------------------------------------------

function voiceFailed(err) {
  // A rejected key or a missing model won't fix itself mid-session; a limit reached passes in a while, and a
  // network or server hiccup may be gone by the next sentence.
  const lasting = [401, 403, 404].includes(err.status);
  // A limit reached: wait as long as the service asked (within reason), or half a minute if it didn't say.
  const wait = err.status === 429 ? Math.min(120, Math.max(5, err.retryAfter || 30)) : 0;
  tts.failedUntil = Date.now() + (lasting ? 1e12 : wait * 1000);
  const what = unreached(err) ? "The voice couldn't be reached." : err.message;
  if (tts.warned === what) return;
  tts.warned = what;
  const after = lasting ? "Until that is put right, replies are shown and not spoken."
    : wait ? `Replies are shown without sound for ${wait} seconds.` : "That sentence was skipped: it is on the screen.";
  notify(`${what} ${after}`, { kind: "error", sticky: lasting });
}

const VOICE_OFF = "The tutor's voice is off: add ELEVENLABS_API_KEY to the .env file and restart the server. "
  + "Until then its replies are shown, not spoken.";
const voiceOff = () => (tts.error ? `The tutor's voice is off: ${tts.error} Until then its replies are shown, not spoken.` : VOICE_OFF);

async function loadVoices() {
  const st = await api("/api/voice/status").catch(() => null);
  if (!st) return; // the server isn't answering: other requests will say so
  tts.available = !!st.available;
  tts.error = st.error || "";
  tts.voices = st.voices || [];
  tts.defaultVoice = st.default_voice || tts.voices[0]?.id || "";
  if (st.min_speed) { tts.minSpeed = st.min_speed; tts.maxSpeed = st.max_speed; }
  // Without a key it is said once: some are happy to read. What has gone wrong with one is said every time.
  if (!tts.available && (tts.error || !kept("tutor.told.voice"))) {
    notify(voiceOff(), { sticky: true, kind: tts.error ? "error" : "" });
    if (!tts.error) keep("tutor.told.voice", true);
  }
  if ($("#settingsDlg").open) fillVoices();
}
