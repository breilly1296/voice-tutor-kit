"use strict";

// ---------------------------------------------------------------------------
// Hearing the learner: the browser's speech recognition (the Web Speech API). What it hears is sent by pauses.js.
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
  deafAt: -Infinity,    // when a recognizer that noticed a voice and made no words of it was last replaced
  taken: [] };          // when another tab or app took speech recognition from this page lately (see "aborted")

// A touch screen with no keyboard (a phone): labels name what to tap, not keys it doesn't have.
const touchScreen = () => matchMedia("(hover: none) and (pointer: coarse)").matches;
// An iPhone or iPad (iPadOS says it's a Mac, but a Mac has no touch screen). Every browser there is Safari inside.
const onIOS = /iPhone|iPad|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);

function shouldListen() {
  if (!SR || !sessionOpen() || state.paused || state.moved) return false;
  if (settings.mode === "ptt") return listen.pttHeld;
  if (!listen.on) return false;
  return !isAloud() || settings.bargeIn; // not while the tutor's own voice would be heard
}

function syncRecognition() {
  const want = shouldListen();
  if (want && !listen.running) startRecognition();
  else if (!want && listen.running && listen.rec) closeRecognition("stop");
  updateVoiceUI();
}

// The mic button, M, and everything that offers to turn the mic on.
function switchMic(on = !listen.on) {
  listen.on = on;
  // On-device recognition that couldn't be set up (its language pack needs a click to download): try again.
  if (on && listen.localStatus === "unavailable") listen.localLang = "";
  syncRecognition();
}

// The mic can't do its work: it goes off, and why is said, with a way to try again.
function micTrouble(text) {
  listen.on = false;
  listen.pttHeld = false;
  notify(text, { kind: "error", sticky: true, again: settings.mode === "handsfree" ? () => switchMic(true) : null });
  updateVoiceUI();
}

// Chrome doesn't always keep its side of a recognizer's life. Now and then one asked to stop as it was starting
// carries on, and one can run on and hear nothing. The page used to wait on it for ever, saying "Listening…"
// with nothing listening, until the mic was muted and unmuted (which starts a new one). Now it checks every
// second (checkRecognizer), and does that itself.
const START_MS = 5000;  // a recognizer that hasn't begun listening by then is replaced
const END_MS = 2500;    // one asked to stop that hasn't ended by then is aborted, and a second later forgotten
                        // (online, as in Safari, the last words can take longer to come: 6 s)
const FRESH_MS = 20000; // on the device, one that has heard nothing for this long is replaced by a new one (Chrome ends one
                        // itself after 15 s of silence: if it is still there, it has probably gone deaf)...
const DEAF_MS = 3500;   // ...and so is one that has noticed a voice, but made no words of it in this time
const UNCLEAR_MS = 8000;       // that is said beside the mic for so long,
const AGAIN_MS = 3 * 60000;    // and in a notice, with a sound, when it happens again within this time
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
  if (listen.interim.trim()) Object.assign(listen, { finalText: `${listen.finalText}${listen.interim} `, interim: "" });
  if (listen.pttSubmit) {
    listen.pttSubmit = false;
    submitSpeech("hold to talk");
  }
  // Chrome ends one that has heard nothing for 15 s: a new one starts at once, so as not to miss a first word. (Not while
  // the page is out of sight and was refused for that: it starts again when the page is back. One that ended as soon as it
  // had begun is in trouble: a moment's rest, rather than a hundred of them a second.)
  const lived = performance.now() - rec.startAt;
  if (shouldListen() && !listen.waitVisible) setTimeout(syncRecognition, rec.restartNow || rec.closingAt || lived > 1000 ? 0 : 1000);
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
  // A new one, as muting and unmuting would give, in case this one has gone deaf. Only on the device, where starting again
  // is quick and costs nothing; never with words waiting to be sent. (A cough is a voice without words too: hence not often.)
  if (!rec.local || listen.heard || isSpeaking()) return;
  if (rec.voiceAt && !rec.resultAt && now - rec.voiceAt > DEAF_MS && now - listen.deafAt > 30000) {
    const again = now - listen.deafAt < AGAIN_MS;
    listen.deafAt = now;
    micNote("a voice, but no words: starting a new recognizer");
    closeRecognition("abort", true);
    noWordsCame(again);
  } else if (now - Math.max(rec.readyAt, rec.resultAt) > FRESH_MS) {
    micNote(`nothing heard for ${FRESH_MS / 1000} s: starting a new recognizer`);
    closeRecognition("abort", true);
  }
}
setInterval(checkRecognizer, 1000);

// They may have been talking all that time, to a page that said it was listening. (Or it was a cough: once is only shown.)
const heardNoWords = () => performance.now() < listen.deafAt + UNCLEAR_MS;
function noWordsCame(again) {
  updateVoiceUI();
  setTimeout(updateVoiceUI, UNCLEAR_MS);
  if (!again) return;
  lostSound();
  notify("The mic hears a voice, but no words come of it: the last thing you said may be lost. Please say it again. If this goes on, "
    + "see which microphone the browser uses.", { kind: "error", sticky: true });
}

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
  notify(`The mic moved to the tutor in another tab or window. ${touchScreen() ? "Tap" : "Press"} the mic button to use it here.`, { sticky: true });
});

// ---------------------------------------------------------------------------
// Where the voice is turned into text: on this device (Chrome on a computer, from version 139, with a language pack downloaded
// once). Only if it is allowed in Settings does a browser that can't do that send the voice to its online speech service
// instead; otherwise the mic stays off and the learner types.
// ---------------------------------------------------------------------------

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

const languageName = (code) => { try { return new Intl.DisplayNames(["en"], { type: "language", languageDisplay: "standard" }).of(code); } catch { return code; } };

async function checkLocal(lang) {
  let closeNote = null;
  try {
    let status = await SR.available({ langs: [lang], processLocally: true });
    if (status === "downloadable" || status === "downloading") {
      closeNote = notify(`Getting the language pack for ${languageName(lang)}, once, so that your speech stays on this device. The mic starts when it's in.`, { sticky: true });
      status = (await SR.install({ langs: [lang], processLocally: true })) ? "available" : "unavailable";
    }
    return status === "available" ? "available" : "unavailable";
  } catch (err) {
    console.warn("on-device speech recognition check failed", err);
    return "unavailable";
  } finally {
    closeNote?.();
  }
}

function localOnlyMessage(lang) {
  const why = localSupported() ? `this browser couldn't set up speech recognition on the device for ${languageName(lang)}`
    : "this browser can't turn speech into text on the device (Chrome on a computer can, from version 139)";
  return `The mic is off: ${why}, and sending your voice to the browser's online service is switched off in Settings. You can type instead, or allow that service there.`;
}

// ---------------------------------------------------------------------------
// Listening
// ---------------------------------------------------------------------------

function startRecognition() {
  const lang = settings.lang || "en-US";
  const local = localSpeech(lang);
  if (local === "checking") return; // listening starts when the check is done
  if (local !== "available" && !settings.cloudSpeech) { micTrouble(localOnlyMessage(lang)); return; }
  const rec = new SR();
  rec.lang = lang;
  rec.continuous = true;
  rec.interimResults = true;
  if ("unspokenPunctuation" in rec) rec.unspokenPunctuation = true; // (a question mark says that the question is over)
  if (local === "available") rec.processLocally = true; // the audio stays on this device
  const withTerms = local === "available" && applyTerms(rec);
  // What checkRecognizer goes by: when it was started, began listening, noticed a voice, last had words, and was asked to close.
  Object.assign(rec, { local: local === "available", startAt: performance.now(), readyAt: 0, voiceAt: 0, resultAt: 0, closingAt: 0 });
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
  rec.onspeechstart = () => {
    rec.voiceAt ||= performance.now();
    vt.speechAt ||= rec.voiceAt;
  };
  rec.onresult = (e) => {
    if (state.paused) return; // the last words of a sentence cut off by Pause arrive after it: they aren't sent
    // A recognizer asked to stop when the tutor began talking and still sending words well after: it didn't
    // stop, and what it hears is the tutor. (checkRecognizer ends it.)
    if (rec.closingAt && isAloud() && !settings.bargeIn && performance.now() - rec.closingAt > LATE_MS) return;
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
      micNote(`the recognizer's guess at unfinished words repeated itself${withTerms ? " (with expected words on)" : ""}: shown once`);
      console.info("[mic] its guess was:", interim);
    }
    showDraft((listen.finalText + listen.interim).trim());
    const said = listen.finalText + interim;
    let sends = settings.mode === "handsfree";
    if (!onlyFiller(said)) {
      if (settings.bargeIn && isAloud()) sends &&= talkedOver(said);
      else holdReply(); // still talking, and the reply to what came before hasn't been heard: it waits
    }
    // The pause before sending counts from the last time the words changed, not from the last event: the
    // recognizer marks words final a second or so after they were said, usually without changing them. It goes
    // by the guess as it came, repeats and all: one still growing means the recognizer is still hearing you, and
    // the words shown standing still meanwhile mustn't send half a sentence.
    const words = wordsOf(said);
    const now = performance.now();
    if (words !== listen.heard) {
      listen.heard = words;
      listen.changedAt = now;
      listen.graceUntil = 0;
      noteWords(now);
      updateVoiceUI();
    }
    if (final) vt.finalAt = now;
    if (sends) armSilenceTimer(); else clearTimeout(listen.timer);
  };
  rec.onerror = (e) => recognitionError(e.error, rec, withTerms);
  rec.onend = () => recognizerGone(rec);
  try {
    setAudioSession("auto"); // as the browser would have it with the mic open (see setAudioSession)
    rec.start();
    listen.rec = rec;
    listen.running = true;
    announceMic();
  } catch (err) {
    console.warn("recognition start failed", err);
    // The browser says it's already listening, but this page isn't: try again shortly, rather than wait for ever.
    if (err.name === "InvalidStateError") setTimeout(syncRecognition, 1000);
    else micTrouble(`The mic didn't start (${err.message}).`);
  }
}

function recognitionError(error, rec, withTerms) {
  if (error === "aborted" && !rec.closingAt) {
    // Not asked for: another tab or app began recognising speech, and Chrome lets one page do that at a time.
    // The mic starts again when this one ends, which takes it back; if it keeps being taken, stop fighting
    // over it and say why.
    const now = performance.now();
    listen.taken = listen.taken.filter((t) => now - t < 20000).concat(now);
    micNote("another tab or app took speech recognition");
    if (listen.taken.length >= 4) {
      listen.taken = [];
      micTrouble("Another tab or app keeps taking the mic from this page. Is the tutor open twice? Close the other one first.");
    }
    return;
  }
  if (withTerms && error === "phrases-not-supported") {
    settings.terms = false;
    saveSettings("terms");
    keep("tutor.told.terms", true); // so the start page doesn't offer it
    notify("This browser couldn't listen for expected words, so that is off again. The mic carries on as before.");
    return; // the recognizer ends, and starts again without them
  }
  if (rec.local && (error === "language-not-supported" || (error === "service-not-allowed" && !document.hidden))) {
    // On-device recognition didn't work here after all. Never fall back to the online service unasked.
    listen.localStatus = "unavailable";
    if (!settings.cloudSpeech) micTrouble(localOnlyMessage(rec.lang));
    return; // the recognizer ends, and starts again with the online service only if that's allowed
  }
  if (error === "not-allowed" || error === "service-not-allowed") {
    // Refused because the page is out of sight (a phone's screen locked, another app in front), not by the
    // learner: listen again when it's back, rather than switching the mic off and saying it's blocked.
    if (document.hidden) { listen.waitVisible = true; return; }
    micTrouble(onIOS
      ? "The microphone or speech recognition is blocked. Allow the microphone for this site (Settings › Apps › Safari › Microphone, or the site's settings in Safari's address bar), and check that Dictation is on (Settings › General › Keyboard): Safari's speech recognition needs it."
      : "The microphone is blocked. Allow it for this page (the icon in the address bar), then try again.");
  } else if (error === "network") {
    micTrouble("The browser's online speech service can't be reached. Check your internet connection.");
  } else if (error === "audio-capture") {
    micTrouble("No microphone was found. Plug one in or switch it on, then try again.");
  }
}

// Back in sight (the phone unlocked, the app switched back to): listen again if the mic should be on, and keep
// the screen on again.
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") return;
  listen.waitVisible = false;
  syncRecognition();
});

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

// ---------------------------------------------------------------------------
// Expected words (Settings): recognition on the device can be told what is likely to be said, so that "accrual" stops
// coming through as "cruel". Off unless chosen, and only possible in Chrome on a computer, from version 142.
// ---------------------------------------------------------------------------

const termsSupported = () => !!(SR && typeof SR.available === "function" && window.SpeechRecognitionPhrase
  && "phrases" in SR.prototype);
const MOST_TERMS = 200;

const TERM_SKIP = new Set(("about above after again against also among and another any are because been before being "
  + "below between both but can could does doing down during each from further have having here into its itself just "
  + "more most much must not now off once only other our out over own same should some such than that the their them "
  + "then there these they this those through under until upon very was were what when where which while who whom "
  + "why will with within without would your you part parts basic basics topic topics module section introduction overview "
  + "normal general other recording using question answer total next first second third today date year years month months").split(" "));

// The names (up to three words, each with a capital) and the words of so many letters in a text, those it has most often first.
function termsIn(text, most, letters = 5) {
  const times = new Map(), add = (term, by) => times.set(term, (times.get(term) || 0) + by);
  for (const [name] of String(text || "").matchAll(/\p{Lu}[\p{L}'’-]+(?: \p{Lu}[\p{L}'’-]+){1,2}/gu)) add(name, 2);
  for (const [raw] of String(text || "").matchAll(/\p{L}[\p{L}'’-]*\p{L}/gu)) {
    const word = /^\p{Lu}{2,}$/u.test(raw) ? raw : raw.toLowerCase(); // letters like GAAP as they are written
    if ((word.length >= letters || /^\p{Lu}{2,}$/u.test(raw)) && !TERM_SKIP.has(word)) add(word, 1);
  }
  return [...times].sort((a, b) => b[1] - a[1]).slice(0, most).map(([term]) => term);
}

// What this learner is likely to say now: what stands on the board, the names of their topics, and a book club's files and
// ideas. Not the subject's description: that is ordinary prose, and favouring ordinary words only adds mistakes.
// Returns [term, how much to favour it].
function expectedTerms() {
  const d = state.detail, terms = new Map();
  const take = (list, boost) => { for (const t of list) if (terms.size < MOST_TERMS && !terms.has(t)) terms.set(t, boost); };
  const box = document.createElement("template");
  box.innerHTML = state.boards.slice(-2).flatMap((b) => [b.title, ...b.parts.map((p) => p.html)]).join(" ");
  take(termsIn(box.content.textContent, 60, 8), 4); // (a board is prose too: its longest words only)
  if (d) {
    const topics = d.progress.topics, open = topics.filter((t) => t.status !== "Not started");
    take(termsIn([d.subject.name, ...open.map((t) => `${t.module}. ${t.topic}`)].join(". "), 80), 3);
    if (isDiscussion()) take(termsIn([...d.materials.map((m) => m.name.replace(/\.[a-z0-9]+$/i, "")), ...d.ideas.map((i) => i.title)].join(". "), 80), 3);
    take(termsIn(topics.map((t) => `${t.section || ""}. ${t.module}. ${t.topic}`).join(". "), MOST_TERMS), 2);
  }
  return [...terms];
}

// Give a recognizer the expected words, when that's switched on and possible. True if it was.
function applyTerms(rec) {
  if (!settings.terms || !termsSupported()) return false;
  const terms = expectedTerms();
  if (!terms.length) return false;
  try {
    rec.processLocally = true;
    rec.phrases = terms.map(([term, boost]) => new SpeechRecognitionPhrase(term, boost));
    return true;
  } catch (err) {
    console.warn("the expected words weren't taken", err);
    return false;
  }
}

// The Settings switch, and the question on the start page. Turning it on checks that this browser can recognise speech on the
// device for the chosen language, and downloads the language pack if it needs to (this needs the click, so it happens here).
// say: puts what comes of it where they are looking.
async function setTerms(on, say = (text) => { $("#termsHint").textContent = text; }) {
  const lang = settings.lang || "en-US";
  settings.terms = false;
  say("");
  if (on) {
    try {
      let status = await SR.available({ langs: [lang], processLocally: true });
      if (status === "downloadable" || status === "downloading") {
        say("Getting the language pack…");
        status = (await SR.install({ langs: [lang], processLocally: true })) ? "available" : "unavailable";
      }
      if (status !== "available") throw new Error(`this device can't recognise ${languageName(lang)} by itself`);
      settings.terms = true;
      const some = expectedTerms().slice(0, 4).map(([term]) => term).join(", ");
      say(some ? `On. Among others: ${some}.` : "On. There are no topics yet to take words from.");
    } catch (err) {
      $("#termsInput").checked = false;
      say(`This couldn't be turned on: ${err.message}.`);
    }
  }
  saveSettings("terms");
  keep("tutor.told.terms", true); // they have decided, so the start page doesn't ask
  renderStart();
  closeRecognition("stop"); // it starts again with the new setting
}
