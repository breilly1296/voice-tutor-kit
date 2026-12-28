"use strict";

// ---------------------------------------------------------------------------
// When what the learner says is sent (just talking, not holding a key). A pause sends it, and how long a pause it takes
// depends on what they said: someone who stops at "because" hasn't finished, someone who has said "that's my answer" has.
// Sent too early is mended as they go on (see goOn in turns.js); sent too late is only waiting.
// ---------------------------------------------------------------------------

// The words of a transcript as compared to tell whether something new was said: a final result that only adds
// punctuation or capitals to words already heard isn't new speech, and doesn't start the pause again.
const wordsOf = (text) => text.toLowerCase().replace(/’/g, "'").replace(/[^\p{L}\p{N}']+/gu, " ").trim();

// "Um" and the like: the sound of someone thinking, not something to answer or to stop for. ("Mm-hmm" is a yes.)
const FILLER = /^(?:u+h*m+|u+h+|e+r+m*|a+h+|h+m+|m+)$/;
const onlyFiller = (text) => !/\bm+[\s-]*hm+\b/i.test(text) && wordsOf(text).split(" ").every((w) => !w || FILLER.test(w));

// What is said to a goodbye ("okay, thanks, bye"): it needs no answer.
const BYE = "ok|okay|all right|alright|yes|yeah|yep|right|sure|cool|great|perfect|awesome|thanks?|thank you|so much|very much|a lot|for today"
  + "|you too|(?:good ?)?bye|good ?night|see you|talk to you|then|later|soon|tomorrow|next time";
const onlyBye = (text) => new RegExp(`^(?:(?:${BYE})(?: |$))+$`).test(wordsOf(text));

// What a listener says to show that they are following: not a wish to interrupt.
const onlyMurmur = (text) => /^(?:(?:m+ ?h+m+|u+h+ hu+h+|yeah|yes|yep|yup|ok|okay|right|all right|alright|sure|cool|i see|got it|gotcha)(?: |$))+$/.test(wordsOf(text));

// A thought that goes on. Measured on real sessions: of the messages the tutor chose only to listen to, a third ended in one
// of these; of those it answered, one in twenty did, and half of these were then gone on with.
const OPEN_WORDS = new Set(("um uh uhm er erm hmm hm mm and or nor but so because cause cuz if when while where which than the a an of to "
  + "for from with without at by as into onto between during per versus like about my your his her its our their i i'm it's is are "
  + "was were be been being am has having may might must shall he she they we we're plus minus times equals divided including "
  + "whereas although unless until since whether whose").split(" "));
// "Let me think about that for a second" asks for time. "Let me think. It's a liability" has the answer in it: only words that
// belong to asking may follow. "A second" and "wait" ask only at the end and after a word like "no" or "just": not in "you add
// a second", or "I'd wait".
const HOLD_ON = new RegExp(
  "(?:\\b(?:hold on|hang on|(?:give|gimme) (?:me )?(?:a|one) (?:second|sec|minute|moment)|let me (?:think|see|read|check|look|work))"
  + "(?: (?:to think|about|at|for|it|(?:this|that)(?: one)?|the|on|up|out|over|through|here|again|first|my|question|page|board"
  + "|book|notes|(?:a|one) (?:second|sec|minute|moment|bit|while)))*"
  + "|(?:^|\\b(?:no|oh|actually|um+|uh+|ok|okay|h+m+|so|well|just|sorry|but|now|wait) )(?:(?:a|one) (?:second|moment)|a sec|wait)"
  + "|\\bone sec|\\b(?:don't|do not) (?:talk|speak|answer|say anything)|^(?:.* )?just listen|\\b(?:thinking|talking|think) (?:out loud|aloud))"
  + "(?: please| ok| okay| yet| now| for (?:a|one) (?:second|sec|minute|moment|bit|while))*$");
// What a thought can stop at for a moment, and an answer end with ("it would", "a liability, I think"): not hurried, that's all.
const NOT_YET = /\b(?:would|could|should|will|can|might|probably|maybe|think|guess|know|mean|like|say)$/;
const FINISHED = /\b(?:that's my (?:final )?answer|go ahead|what do you think|i don't know|no idea|next question|next one|(?:go with|pick|choose|option|choice|letter|answer(?: is)?|say) [a-e])$|^[b-e]$/;

const HOLD_ON_MS = 15000;                // for "hold on", and the longest wait of all
const LONGER = [1, 1, 2];                // times the pause for thinking aloud, as the turns the tutor only listens to run on
const inEnglish = () => /^en\b/.test(settings.lang || "en-US");

const asksSomething = (reply) => /\?["”)]*\s*$/.test(reply);

// How long a pause sends these words, going by the first rule that fits.
function sendPauseMs(text = heardSoFar()) {
  const usual = settings.silenceMs, words = wordsOf(text), all = words.split(" "), en = inEnglish();
  if (en && FINISHED.test(words)) return Math.min(300, usual);
  if (en && HOLD_ON.test(words)) return HOLD_ON_MS;
  if ((en && OPEN_WORDS.has(all.at(-1))) || /[,…]\s*$/.test(text)) return Math.max(usual, Math.min(6000, 2 * usual));
  if (/\?\s*$/.test(text)) return usual / 2;
  const answers = all.length <= 6 && asksSomething(state.lastReply) && !(en && NOT_YET.test(words)); // (it may well be)
  if (state.listening && !answers) return Math.min(HOLD_ON_MS, Math.max(usual, settings.thinkMs) * LONGER[Math.min(state.listening, LONGER.length) - 1]);
  if (isDiscussion()) return 1.4 * usual; // (nobody is after quick answers in a book club)
  return answers && !state.listening ? usual / 2 : usual;
}

// Words still unfinished when the pause is over usually get marked final within a moment: wait this long for that
// before sending them as they are. (Safari on an iPhone, reportedly, marks nothing final until the mic stops.)
const FINAL_GRACE_MS = 700;

// When they last typed something, on the board or in the box under the conversation. While they do that they haven't finished,
// although they say nothing.
let typedAt = -Infinity;

// Send what was heard once the words have stayed the same for the pause. Every recognizer event re-arms this, but only a
// change to the words moves the moment it goes off.
function armSilenceTimer() {
  clearTimeout(listen.timer);
  if (!listen.heard) { releaseReply(); return; }
  // (The grace is only for words still unfinished: once they are final they go at once.)
  const due = Math.max(listen.changedAt + sendPauseMs(), typedAt + settings.silenceMs, listen.interim.trim() ? listen.graceUntil : 0);
  listen.timer = setTimeout(pauseOver, Math.max(0, due - performance.now()));
}

function pauseOver() {
  if (performance.now() < typedAt + settings.silenceMs) { armSilenceTimer(); return; }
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

// Forget what has been heard and not sent (Pause, End, a new press of the key to talk, or once it has been sent).
function clearHeard() {
  clearTimeout(listen.timer);
  Object.assign(listen, { finalText: "", interim: "", heard: "", changedAt: 0, graceUntil: 0, repeatNoted: false });
  showDraft("");
  resetVoiceTimings();
}

const heardSoFar = () => `${listen.finalText} ${listen.interim}`.replace(/\s+/g, " ").trim();

// via: what sent it, for the timings and the transcript: "pause", "unfinished words", "Enter", "Send" or "hold to talk".
function submitSpeech(via) {
  const text = heardSoFar(), unfinished = !!listen.interim.trim(), spokenAt = vt.lastAt;
  if (text) reportVoiceTimings(via);
  clearHeard();
  if (unfinished) closeRecognition("abort", true);
  if (text && !onlyFiller(text) && sendMessage(text, { via, spokenAt })) sentClick(); else { releaseReply(); nowQuiet(); }
  updateVoiceUI();
}

// ---------------------------------------------------------------------------
// Talking while the tutor does (with headphones on, when the mic stays open). "Mm-hm" lowers its voice for a moment and is
// then forgotten; anything more stops it. In its last sentence a "yes" is an answer, and is sent like any other.
// ---------------------------------------------------------------------------

const MURMUR_MS = 1200;
let murmur = 0; // the timer that forgets it

// Returns whether these words are for the tutor: then the pause after them sends them.
function talkedOver(said) {
  clearTimeout(murmur);
  if (!onlyMurmur(said)) { stopTutor(); return true; }
  if (nearlyDone(speech.current)) return true;
  soften(true);
  murmur = setTimeout(() => {
    soften(false);
    if (!onlyMurmur(heardSoFar())) return;
    if (!isAloud()) { armSilenceTimer(); return; } // the tutor has finished meanwhile: it is an answer after all
    clearHeard();
    closeRecognition("abort", true); // or the same word would come back marked final
    updateVoiceUI();
  }, MURMUR_MS);
  return false;
}

// ---------------------------------------------------------------------------
// The tutor chose to say nothing (they are thinking aloud, or reading a question out), and then neither did they. After a
// while it is told so, once, and decides whether to help or to go on waiting.
// ---------------------------------------------------------------------------

const QUIET_S = 15, LONG_QUIET_S = 45; // (the longer one after "hold on")
const BYE_MS = 4000;                      // after the tutor's goodbye
const NOT_FOR_IT = 8; // so many turns running that it only listened to: this isn't meant for the tutor (four was the most in real study)
let quietTime = 0;

const stopQuietTime = () => clearTimeout(quietTime);

function nowQuiet() {
  stopQuietTime();
  const turn = state.turn;
  if (!sessionOpen() || state.paused || state.busy || isSpeaking()) return;
  if (state.wrapped) {
    // The end is offered once they have said and written nothing for a moment: they may be going on after all.
    const wait = asksSomething(state.lastReply) ? 1000 * QUIET_S : BYE_MS;
    const offer = () => {
      if (listen.pttHeld || listen.pttSubmit || state.waiting || !onlyFiller(heardSoFar()) || performance.now() < typedAt + wait) {
        quietTime = setTimeout(offer, 500);
      } else if (!isSpeaking()) offerFinish(); // (Repeat: once that is over)
    };
    quietTime = setTimeout(offer, wait);
    return;
  }
  if (!state.listening || turn?.kind !== "message") return;
  if (state.listening >= NOT_FOR_IT) { pausedItself(); return; }
  const wait = 1000 * (HOLD_ON.test(wordsOf(turn.text)) ? LONG_QUIET_S : QUIET_S);
  let since = performance.now();
  const look = () => {
    since = Math.max(since, typedAt);
    if (performance.now() < since + wait) { quietTime = setTimeout(look, since + wait - performance.now()); return; }
    // Only when silence means something: the mic is open, and they aren't talking, typing or adding a file.
    if (listen.running && !listen.heard && !$("#textInput").value.trim() && !attach.items.some((i) => i.status !== "error")) {
      runTurn("quiet", "", [], { silence: Math.round((performance.now() - since) / 1000) });
    } else quietTime = setTimeout(look, 5000);
  };
  quietTime = setTimeout(look, wait);
}

// ---------------------------------------------------------------------------
// Voice timings (Settings: Show timings under the mic). How long each step of hearing you took, so that a slow speech
// service, a busy page and a long wait before sending can be told apart. One line in the browser's console for
// every message said, and under the mic when the setting is on. How long the tutor's answer took to be heard goes into the
// transcript as well, with their next message.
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
const inTenths = (ms) => `${(Math.max(0, ms) / 1000).toFixed(1)} s`;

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

function sayTimings(line, more = false) {
  console.info(`[voice] ${line}`);
  if (!settings.voiceTimings) return;
  const box = $("#voiceTimings");
  box.textContent = more && box.textContent ? `${box.textContent} · ${line}` : line;
}

function reportVoiceTimings(via) {
  if (!vt.lastAt) return; // nothing came from the recognizer for this message
  const parts = [];
  if (!vt.micReported) {
    vt.micReported = true;
    if (vt.readyAt) parts.push(`mic ready ${inTenths(vt.readyAt - vt.startAt)}`);
    if (vt.speechAt && vt.firstWordsAt >= vt.speechAt) parts.push(`first words ${inTenths(vt.firstWordsAt - vt.speechAt)} after you began`);
  }
  if (vt.gaps.length) {
    const sorted = [...vt.gaps].sort((a, b) => a - b);
    parts.push(`words updated every ${inTenths(sorted[Math.floor(sorted.length / 2)])}`);
  }
  parts.push(vt.finalAt >= vt.lastAt ? `marked final ${inTenths(vt.finalAt - vt.lastAt)} after the last word showed`
    : "last words never marked final");
  parts.push(`sent ${inTenths(performance.now() - vt.lastAt)} after it (${via})`);
  if (vt.observer) parts.push(`page stalls: ${vt.stalls}${vt.stalls ? ` (longest ${Math.round(vt.stallMax)} ms)` : ""}`);
  sayTimings(parts.join(" · "));
}

// The reply to it can be heard.
function noteFirstSound(turn) {
  if (!turn?.spokenAt) return;
  const ms = performance.now() - turn.spokenAt;
  sayTimings(`the tutor was heard ${inTenths(ms)} after your last word`, true);
  Object.assign(turn, { spokenAt: 0, waited: Math.round(ms / 100) / 10 });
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
