# Voice Tutor

A local, spoken study tutor for any subject. You give it your study materials; it tutors you through them in conversation, the way a good human tutor would: it asks, you answer out loud, and it guides you with questions and hints instead of handing you answers. It keeps track of what you've shown you can do, of what you got wrong and why, and of what it promised to come back to, so each session picks up where the last one ended.

- **Talk naturally.** The mic stays open and a pause sends your words: a short pause after an answer, a longer one when you stop mid-sentence. The tutor starts talking while the rest of its reply is still being written.
- **It teaches by asking, and knows when to stop asking.** It finds out what you think before it teaches, gives the smallest hint that gets you moving, and tells you plainly what nobody could work out. See [How it teaches](#how-it-teaches).
- **Your materials.** PDF, Word, PowerPoint, Excel, EPUB, web pages and text. It finds real practice problems in them and checks your answers against the official explanations, never reading the answer key out before you've answered.
- **A shared whiteboard.** Problems, tables, working and drawings (T-accounts, journal entries, timelines, decision trees, charts, formulas) appear beside the conversation while the tutor talks about them, with boxes to fill in, choices to tap and steps to put in order.
- **Honest progress.** Five statuses (Not started, In progress, Practised with support, Demonstrated, Retention confirmed). The tutor can't give you "Demonstrated" unless you solved a problem with no help, nor "Retention confirmed" unless you did it alone again at least a week later (two to six days when your exam is near). After that it asks again about once a month.

Voice Tutor and its code are free for anyone to use and change for their own purposes. No permission is given for commercial use, which includes selling it. It comes as is, with no guarantees.

## Requirements

- Windows, Linux or a Mac with Apple silicon (M1 or later), with Python 3.12 or newer. (On an older Intel Mac one of the packages, `cryptography`, has no ready-made version to install.)
- **A recent Chrome on a computer** (139 or later) for voice input: it recognises speech on the device, so your voice doesn't leave it (a language pack is downloaded once, the first time). Edge, Safari and Chrome on a phone can't do that yet: there you type, or allow the browser's online speech service (Settings; see Privacy).
- Optional but recommended: an **ElevenLabs API key** for the tutor's voice (see Setup). Without it the tutor's replies are shown on screen but not spoken.
- Claude API access (below). The tutor uses Claude Opus 5.5.

## Setup

On this page on GitHub, press **Code**, then **Download ZIP**, unzip it somewhere it can stay, and open a terminal in the folder that has `run.ps1` in it (on Windows that can be a folder inside one of the same name).

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
```

On a Mac or Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

The other commands on this page are written for Windows too: on a Mac or Linux, `.venv/bin/python` takes the place of `.\.venv\Scripts\python`.

`requirements.txt` names exact versions: the set the tests were last run against. Its first lines say how to upgrade. (On Windows `run.ps1`, below, does all of this by itself, and installs the packages again when `requirements.txt` has changed.)

**Credentials**, one of:

- Sign in with Anthropic's CLI: `ant auth login` (a Claude Console account; usage is billed to that Console organization). On Windows, install `ant` with Go (`go install github.com/anthropics/anthropic-cli/v2/cmd/ant@latest`). A sign-in made inside WSL is only found by an app that runs inside WSL too.
- Or create an API key in the [Claude Console](https://platform.claude.com/keys/api-keys), buy some credit there under [Billing](https://platform.claude.com/spending/billing), and put the key in a `.env` file in this folder: `ANTHROPIC_API_KEY=...` (see `.env.example`). The app reads that file when it starts. Keep it in `.env` rather than a system-wide environment variable, which other tools such as Claude Code would also pick up.
  - A personal key or a **service account key** both work. A service account key (created by an organization admin) acts as a service account instead of as you, so it keeps working if your user is removed from the organization, and its usage shows up under that service account.
  - If the key is scoped to the whole organization rather than one workspace, also set `ANTHROPIC_WORKSPACE_ID=wrkspc_...` (the workspace ID is on the Console's Workspaces page).

**Voice (ElevenLabs, optional):** create an API key at elevenlabs.io (Developers → API keys) with access to Text to Speech and Voices (read), and add it to `.env` as `ELEVENLABS_API_KEY=...`. Settings lists your account's voices (ElevenLabs' own and any you've added in their Voice Library). Each sentence is one streamed request to `eleven_v4_turbo`, with the sentences before it sent along so the tone carries on; it is billed by characters, $0.04 per 1,000 beyond what the plan includes, so an hour of tutoring (about 23,000 characters of the tutor talking, going by this app's own sessions) costs about $0.90. The key stays on the server; the browser only receives audio.

## Run

On Windows:

```powershell
powershell -ExecutionPolicy Bypass -File run.ps1
```

(Windows doesn't run scripts unless it is told to: a plain `.\run.ps1` is refused on most computers. The same goes for `deploy.ps1`.) `run.ps1` opens the browser by itself once the server answers.

On a Mac or Linux: `.venv/bin/python -m tutor.server`, then open http://127.0.0.1:8765 in Chrome.

Keep the terminal open while you use the tutor. Ctrl+C in it stops the app. The server listens only on this computer, and answers only when it's opened as `127.0.0.1` or `localhost` (to reach it under another name, list that name in `TUTOR_ALLOWED_HOSTS`).

Before it starts listening, the server checks its settings and that it can write to the data folder. If a setting is mistyped (`TUTOR_EFFORT=hihg`) or the folder can't be written to, it says which and stops, rather than failing on your first sentence.

## Using it

1. **Name what you're studying.** The first time, the page asks by itself; later, **New subject** is in the ⋯ menu beside the subject's name. Say whether it is a course, a book to study or a book club, and add a line about it: the course or book, any exam date, how you like to study. The tutor reads this. **About this subject** in the same menu changes the name and that line later, and says whether you are preparing for an exam or learning for life: that changes how the tutor practises with you.
2. **Add your files** on the **Materials** tab (see [Study materials](#study-materials)). It works without any, but it is better with them.
3. **Start** on the **Session** tab. It says what comes next: today's plan, where you left off, what wants checking again. Press **Start a session** for that, pick one of the suggestions under it, or open **Something else** and type what you want to work on. Allow the microphone, and talk.
4. **End** when you're done. It asks first: **Sum up first** has you say what you take away from today, and the tutor adds what's missing; **End now** saves and says goodbye. Either way the tutor records your progress and where to start next time, and a card shows what came of the session. What you say you would keep from it stands on the start page next time, in your own words. You can also just say that you're done: the tutor names one thing that went well and what it will start with next time, and a few seconds after its goodbye the page offers to finish.

Each tab has its own address, so Back, Forward, bookmarks and a reload work. While a session runs, the header shows its state and time on the other tabs, and leads back to it. A reply appears as it is said, a sentence at a time (to see it all at once: Settings, More).

### Talking

**When your words are sent.** A pause sends them, and how long a pause depends on what you said. The usual one is 1.8 seconds (Settings). It is half that after a short answer to a question, and less after "that's my answer" or "I don't know". It is longer when you stop at a word like "because" or "the", and fifteen seconds after "hold on" or "let me think". **Enter**, or **Send** with the text box empty, sends what it has heard at once. If you go on talking just after your words have gone, the tutor's reply to the first half is taken back and it answers the whole.

**Thinking aloud.** Reading a question out or working it through arrives in pieces. The tutor doesn't answer each piece: until you give an answer, ask it something or say you're stuck, it stays silent, and the app waits longer before sending your next words (3 seconds, and twice that when you go on for long; Settings → **When you think aloud, wait**). After a quarter of a minute of silence it looks whether you were waiting for it.

**Stopping the tutor.** Press **Space** or **Stop**. It works while it is still thinking, too. Say in Settings that you're wearing headphones and you can cut in by speaking; then "mm-hm" and "yeah" only lower its voice for a moment. Without headphones the mic is closed while the tutor speaks, so that it doesn't transcribe its own voice. **Repeat** says the last reply again.

**Pause** stops the clock, the tutor's voice and the mic until you press **Resume** (typing a message resumes too). What you had begun to say stays there, and goes on when you do. Time spent paused isn't counted: not in the session's length, and not in the plan (only the clock you've started on a plan item runs on, since you may have paused to do that item). Nor is a silence of 25 minutes or more, in case you walked away without pausing; the card at the end says how much that was. Pausing says nothing to the tutor and costs nothing; a reply it cut off is spoken again from its start when you resume.

**When it hears somebody else.** The tutor pauses by itself when what it hears plainly isn't meant for it: a phone call, a television, people talking to each other. None of that is kept: it goes from the page, from the conversation and from the transcript. The tutor says that it has paused, in case you aren't looking. If it was meant for the tutor after all, press **I was talking to you** on the card, and it is said again. (A file you had added waits to be sent again.) The page pauses by itself, too, after eight messages in a row that the tutor only listened to. Nobody has judged those, so they stay until you press **Throw it away**.

**The mic looks after itself.** Chrome's speech recognition now and then stops hearing while still looking switched on, or doesn't stop when the tutor starts talking. The page checks it every second and starts a new one by itself: Chrome ends one that has heard nothing for 15 seconds, so one that is still running after 20 has gone deaf and is replaced, as muting and unmuting would. When there is a voice and no words come of it, that is said beside the mic, and in a message with a sound if it goes on. (All this goes for recognition on the device. With the online speech service, so on a phone, only one that doesn't start or doesn't stop is replaced.) What it did is written to the browser's console as `[mic] …` lines.

**When something breaks.** If the connection drops in the middle of a reply, the page picks the reply up where it was, and the tutor is asked for the rest if Claude itself broke off. If a reply fails for good, the message says why in plain words and has a **Try again** button; speaking again works too. If the page reloads mid-session (or a phone drops it), opening the app again brings the conversation and the boards back (and, in the same tab, what you had begun to type), with the mic off until you turn it on. A session left open and untouched for six hours is closed by itself, with its summary saved, so "where we left off" is never lost to a forgotten tab. If you start a new session while the last one is still open, its notes are saved first. That can take up to a minute, and the page says so.

**One session, one place.** A session that is still open is offered on the Session tab, also when it belongs to another subject. And it can move: open it in another window or on your phone, press **Carry on here**, and the first page gives it up and offers to bring it back. Between two windows of one browser that happens at once. A page on another device only notices when something is next said or sent there, and goes on listening until then: pause it before you leave it.

| Key | What it does |
|---|---|
| Space | Stops the tutor. With "Hold to talk", hold it while you speak (holding the mic button works too). While the keyboard is on a button, Space presses that button. |
| Esc | Stops the tutor, wherever the keyboard is. (With the whiteboard enlarged, or its list open, the first press closes that.) |
| M | Switches the mic on or off (can be turned off in Settings, under More). |
| Enter | Sends what you typed, or, with nothing typed, what the mic has heard. In a box on the whiteboard it goes to the next one, and in the last it sends. |
| [ and ] | Go to the board before and after this one. |
| F | Enlarges the whiteboard, and Esc or F puts it back. |

**On a phone.** Tap the mic to switch it on or off (with "Hold to talk", hold it while you speak and let go to send), tap **Stop** to interrupt, and press **Send** with the text box empty to send without waiting for the pause. While a session is running (not paused), the app asks the browser to keep the screen on. If the screen locks or you switch apps anyway, the mic starts listening again when you come back. A phone plays sound only after a tap: the first tap anywhere on the page unlocks the tutor's voice (an iPhone may want another after a call or a while in the background). Voice input there works only once you allow the browser's online speech service in Settings (on an iPhone your voice then goes to Apple, and Dictation has to be on: Settings › General › Keyboard).

**Settings** keeps changes as you make them: the tutor's voice and speed; **Just talk** or **Hold to talk** (if you think aloud with long pauses); how long a pause sends your words; headphones; the size of the text you read at length; the language you speak, and whether to expect the subject's own words (names and terms from your topic list are then heard right more often; the start page asks about that once, in a browser that can do it: Chrome 142 or later on a computer); the online speech service; and what this month and last month cost. Under More: a whole reply shown at once, the M key, a soft click when your words are sent, and timings under the mic. (How long you waited for the tutor's first sound is kept in the transcript in any case.)

### How it teaches

It is a Socratic tutor, in the sense that research on teaching supports: asking brings out what you half know and puts what you believe to the test, but it can't bring out what was never there. So:

- **What you can work out, it asks.** One question at a time, and not one whose answer stands on the board or is a guess between two.
- **What nobody can work out, it tells you:** a name, a date, a threshold, a convention. It asks for it again a few questions later.
- **What is new, it shows:** a case first, then the name for it; a method as a whole worked example, then one with the last steps left to you, then one alone.
- **Your answer gets a plain verdict first,** part by part. When it is right but might be a guess, it asks for the reason. When it is wrong, it finds out why: a slip, a gap, a misread question and a wrong belief each need something else.
- **When you're stuck, the help has an end.** A hint, then a different picture, then the step itself with its reason. "Just tell me" and "walk me through it" are always honoured, and then you do the next one.
- **It doesn't give in, and it doesn't dig in.** If you disagree, it goes through the working again and either changes its mind or shows you why not.
- **It comes back.** What you got wrong, what you only got with help and what it promised to return to go on a review list. The app keeps the dates: an item returns the next day, then after longer and longer gaps, until you've had it alone often enough. What it promised to come back to is the first thing the next session does, unless you open that one for something in particular. (If it only says that it will come back to something and doesn't put it on the list, the app asks it to, in case it meant another day; twice a session at most.) The kinds of mistake you repeat are counted too, so that it can say what to look for.

Tell it how you like to be taught ("no pep talk", "use Fahrenheit", "always start with the numbers") and it keeps that for every later session in the subject, or in all your subjects if you say so; the **Progress** tab lists what it has kept, and you can change it there. All of this is in `tutor/prompts.py` (the dates of the review list in `tutor/memory.py`): to change how the tutor teaches, edit it and start the app again.

**Answers and scores.** While you work through a set of questions with the tutor, it logs each first attempt silently; the session's count shows beside the clock, and ticking a set off records that set's count as its score, with how many of its questions it covers. A score the tutor could only estimate (a platform's percentage counts retries) is marked as one: "about 18 of 24 right".

### The whiteboard

It sits beside the conversation. In a narrow window, or on a phone, **Board**, **Both** and **Talk** say which of the two you see. Besides text and tables the tutor draws: T-accounts, journal entries, worked calculations, timelines and number lines to scale (standing upright on a phone, a long gap is drawn shorter, and that is said), process flows, steps to put in order, decision trees, bar and line charts, formulas with real fractions, quoted passages with their line numbers, coloured boxes for a rule, a tip or a trap, and free-hand diagrams.

- **You can answer on it.** Fill in the boxes and press **Check**; a box you leave empty is sent as empty, and you can still change an answer afterwards. Put steps in order by dragging them, or with the arrows beside them. Tap an answer choice to send it: the tap sends the choice's wording too, since the letters on your own platform may be in a different order. Saying your answer works as well, and what you have written in the boxes goes along with the next thing you say. A question you answered somewhere else, on your own platform say, is shown with "your answer" and "correct" on it, and can't be tapped.
- **It grows.** The tutor adds a step, or changes one number, on the board you are looking at, and what is new lights up. As it talks it lights up the thing it means. If you have scrolled away, a button says that there is something new.
- **It keeps.** ‹ › go through the session's boards, and the board's title opens the list of them. **Rules**, beside ‹ › (on a phone, in that list), puts all the rules, key points, tips and traps of the session together, and **Print** in the list makes a sheet of one board or of all of them. The boards of past sessions are kept with the sessions, on the Progress tab.
- **Passages are checked.** A quotation from your files is compared with them. If a word is wrong, or the line isn't there, the tutor hears of it, and puts it right or says that it is from memory.

### Attachments

Paste a screenshot (Ctrl+V), drop files on the page, or press **Attach**. Images, PDFs up to 20 pages, and Word, PowerPoint, Excel, CSV and text files go with your next message, typed or spoken; if one is still on its way, the message waits for it. Each is checked when you attach it: a big photo or screenshot is made smaller by itself, and all the images and PDFs of one session can be about 21 MB together. Everything attached is read by Claude again with every reply, so longer documents belong on the Materials tab, where the tutor searches them instead; **Keep in materials** on an attached file (not on a picture: the materials take none) puts it there, and so does **Add to materials** on one that is too long to attach. Should Claude refuse a file all the same, the session goes on without it. What you attach belongs to that session, and the next one doesn't have it: the card at the end, and **Past sessions** on the Progress tab, list the files you sent that aren't in your materials, each with **Keep in materials**, and when the tutor can't find something it names them. (Attachments travel inside each request, read back from Claude's cache; `TUTOR_FILES_API=on` uploads images and PDFs to Claude's file storage once instead, which keeps requests smaller but keeps a copy there until the session ends: see Privacy.)

### Study materials

The **Materials** tab holds the files the tutor teaches from. Press **Add files**, drop files anywhere on the page, or paste them. It takes PDF, Word, PowerPoint, Excel, EPUB, web pages, CSV, text and Markdown, and for a kind it can't read it says what to save it as. Tables, formulas, powers and the numbers of notes stay what they are (12,000 with a note 1 isn't read as 12,0001), and so does what was filled into a PDF's form. A big file goes up in pieces and carries on after a lost connection; if the page was closed meanwhile, add the same file again and it goes on from there. Files are read in the background, so you can talk to the tutor meanwhile, and it is told when one is ready.

- **How much the tutor can use.** Each file says how many pages it has and whether all of them can be searched. It says how many pages are only pictures, which are damaged, and whether the letters came out wrong. Claude can write out the picture pages of a PDF (another kind of file has to be saved as a PDF first): the button says what that costs before anything is sent, and you can choose the pages, stop, and carry on later.
- **What is it?** Say whether a file is your textbook, notes, slides, practice questions, answers, or a book you're reading. The tutor then never shows an answer before you've given yours. This and the rest that can be done with a file (rename it, replace it with a new version, read it again, download the original, remove it) is in the ⋯ menu in its row.
- **A name that is there already.** The app asks: **Replace it**, **Keep both**, or don't add it. A protected PDF asks for its password in its own row; the password isn't kept.
- **Removing** a file can be undone at once, and for 30 days under **Removed files**.

**Reading a file.** Press its name to open it in the app: its contents beside the page (from the file's own bookmarks, headings or contents page; you can correct them), the text the tutor reads and, of a PDF, the page as printed, or both. Go to a page by its place in the file or by the number printed on it, and search in the file. Each page has an address of its own, so it can be bookmarked (it opens while that subject is the one on show). In a file marked as a book you're reading, **I'm here** marks how far you've got, and the tutor gives nothing away after that. **Ask the tutor about this page**, or about a passage you've selected, takes it into the session you're in, or starts one.

**Searching.** The box at the top of the tab searches as the tutor does, so you can see what it would find: a line you half remember (some words may be wrong), a question by its opening words, its amounts or its ID, "chapter seven", "Canto IV", the number printed on a page, and words in another form or spelling (in Latin, Greek and Cyrillic letters; in other alphabets a word is found as it is written). When something isn't in your files the search says so, and the tutor tells you instead of quoting from memory.

### Study plan

The **Plan** tab is made from a course map (below): the units and modules of your course or book, with how long their videos are and how many questions they have. Give it an exam date and the minutes you have on a weekday and at the weekend, and it schedules everything up to that date:

- each new module goes: videos, a teach-back with the tutor, a first attempt at the questions (record your score), the simulations (with theirs, if you know it), then a tutor session on what you missed, and a short recall quiz three days later (with fewer than six in ten right it comes round again after two days). If you would rather try the questions before you talk a module through, choose that under **Plan settings**: only what is still to do moves, and the teach-back then starts from what you missed;
- after each unit there is a practice test and a review; mini exams follow their units; each simulated exam gets a long day of its own, the last on the nearest day with four hours at least five days before the exam, and one a week before that for each of the others (if no day that week has four hours, the longest one), and is reviewed the next day; the day before the exam is light;
- a new module with a first score under 60% gets a rework session, and so does one you had finished before with under 70%, after the mini exam that covers its unit;
- spare time goes to weak-area sessions of half an hour, forty at most.

**Start today's session** has the tutor lead you through the day's items: it says what to do on your course platform, waits while you do it, and runs its own items itself. **Start with the tutor** on one item opens a session just for that.

**Ticking off.** Tick an item yourself or tell the tutor. An item that is longer than today's part of it asks which you mean: today's part, all of it, or some of it (so many questions, so many minutes). *Done* means that you did it. An item the tutor only talked through with you stays on the plan and comes back two days later. (When the tutor ticks off a teach-back or a review and the session has nothing on record for it, the app asks the tutor once which of the two it was.) **Leave out** takes one off the plan, with what makes no sense without it, and it can be put back; anything ticked off can be taken back, also days later, from its day in the calendar. **Start the clock** times an item (where it has a link to your course platform, opening that starts the clock instead), and once you've timed five of a kind the plan can go by how long they really take you.

**When things change.** What isn't done moves forward by itself the next day, and long items are split across days. A study day runs until 4 a.m. **Change today's time** if today is shorter or longer than usual, or ask the tutor ("I can only do an hour on Christmas"); the date and the usual times are under **Plan settings**. If not everything fits before the date, the page says what doesn't and offers what can be done about it: more time a day (it says how much), another date if no amount of time would do, or leaving something out. The two numbers can look far apart: what falls off the end is whole items, so a plan that is full to its last day can be five minutes a day short and still show hours of work that don't fit. Replacing a plan keeps the one before it, ticks and scores included, under **Earlier plans**.

The **Calendar** tab shows the same schedule a month at a time, with the day you choose beside it: what is planned, or what was done if it has gone by. An item opens from its day and can be ticked off there. You can set the time for that day there, too, or for a stretch of days.

#### The course map

In a new subject the **Plan** tab offers three ways to make one; after that, **Plan → Open the course map** shows it as a table you can fill in. **Paste a table** takes rows copied from a spreadsheet, a web page or a PDF, or a book's contents page (whose page numbers give each chapter its length), and says what it took each column for. **Draft with Claude** makes a first version of a course's map from a contents page, a syllabus or one of your files: it fills in only numbers the source states, says what it had to leave out, and tells you the cost first. Nothing is saved until you press **Save**, and rough numbers will do to begin with. If you change the map later, a name corrected in the app goes into the plan at once; anything else is shown first, with what it would do to your plan, and what you've done stays done.

The map is one JSON file per subject, `data/subjects/<id>/course.json`. **Edit as text** shows it, and any editor will do (a name corrected there reaches the plan with the next change you save in the app). `tests/fixtures/course.json` is a complete, made-up example. The shortest useful one:

```json
{
  "provider": "Becker",
  "links": {"home": "https://example.com/course"},
  "units": [
    {"code": "F1", "title": "Conceptual framework", "modules": [
      {"code": "F1-M1", "title": "Standards and framework", "videos": 5, "video_min": 80, "mcqs": 30, "tbss": 2}
    ]}
  ],
  "exams": [
    {"code": "ME1", "title": "Mini Exam 1", "covers": ["F1"], "after": "F1", "minutes": 75},
    {"code": "SE1", "title": "Simulated Exam 1", "simulated": true, "minutes": 240}
  ]
}
```

| Field | Meaning |
|---|---|
| `kind`, `title` | Optional. `"book"` for a book worked through chapter by chapter (below), with `title` its name; the default is a course. |
| `provider` | What the course platform is called. The app uses it wherever it names the platform ("Becker: MCQs", "Open F1 in Becker"); without it, it says "the course platform". |
| `version`, `notes` | Optional. Shown to the tutor as background. |
| `links` | Optional web addresses: `home`, `practice` (practice tests), `flashcards`. The app's "Open in…" buttons use them. |
| `units[]` | In course order. Each has a `code`, a `title`, a `modules` list, and optionally a `url` its buttons open. |
| `units[].modules[]` | `code` and `title` are required; while a title is empty (`""`), the plan goes by the code. A code is usually the unit's code, a hyphen and a short name (`F1-M2`), but any text unique in the course works. |
| …`videos`, `video_min` | Number of videos, and their total length in minutes at normal speed. No `video_min`, no video step. |
| …`mcqs`, `mcq_min` | Number of multiple-choice questions; `mcq_min` is optional (the app estimates the time from the number). |
| …`tbss`, `tbs_min` | The same for simulations. |
| …`state` | `new` (the default), `partial` or `done`: where you were when the plan was made. |
| …`done` | For a `partial` module, what is already finished: `{"videos": true, "mcqs": true, "tbss": true}`, any of the three. |
| …`first_attempt` | For a `done` module, your first score on its questions: `{"correct": 18, "total": 25, "note": "rushed"}`. Under 70%, the module gets a rework session after the mini exam that covers its unit. |
| `exams[]` | `code`, `title` and `minutes` are required; `url` is optional. A mini exam names the unit it comes `after` and the units it `covers`. A full simulated exam is marked `"simulated": true` (a code starting `SE` counts too): these are placed on long days near the exam date. |

**A book instead of a course.** A textbook worked through on its own, with no course platform and no exam, is mapped with `"kind": "book"` and its `title`; its units are the book's parts and its modules are chapters:

```json
{
  "kind": "book",
  "title": "Trail to Summit",
  "units": [
    {"code": "Part I", "title": "On the Trail", "modules": [
      {"code": "Ch04", "title": "Navigation", "pages": 22, "read_min": 50,
       "sections": ["4.1 Maps, scales, symbols and grids", "4.9 Poor visibility and getting lost"],
       "questions": 15, "scenarios": 4}
    ]}
  ]
}
```

Each chapter becomes: read it on your own (`read_min`, or 3 minutes a page from `pages`; split across days when it's long), a teach-back with the tutor, the chapter's own `questions` answered alone in writing before looking at its answers (record your first score; under 60% adds a rework session), a tutor session on what you missed and on its `scenarios`, and a recall quiz three days later. Each part ends with a tutor review across its chapters, where a course has a practice test and flashcards. **Plan settings** can put a chapter's questions before its teach-back here, too. `questions_min` overrides the 2 minutes a question; `sections` (titles, in order) tell you where each chapter's reading starts and ends; `state` and `done` (`read`, `questions`) work as for a course; the `first_attempt` of a finished chapter is only shown to the tutor. The plan runs to the date you want to have finished the book by.

A map is checked whenever it is used or saved. One the planner can't work with (an unknown `state`, a module without a title, a number that isn't one) is refused with a message that names the place and usually what was meant. `.\.venv\Scripts\python -m tutor.cli check-course <subject>` checks one from the command line, and also points out what is allowed but probably not meant.

### Progress

The **Progress** tab shows what the tutor knows about you, and lets you correct it. What you change there is told to the tutor if a session is open, and most of it can be taken back with **Undo**.

- **Next time:** where you left off, and what the tutor will bring back: what you got wrong or found hard, what it promised to return to, and topics that are due for another look. **Quiz me on this** starts with one of them; **Take it off the list** drops it. Under **Ask me about** you can add your own.
- **Topics,** by section, with their status and the evidence for it: your own words, the date, what you did. Filter them by status or search them. You can set a status yourself; it is then marked as set by you. Open the tutor's note on a topic to read what you said, or to correct it: the tutor goes by these notes in every session.
- **How I like to be taught:** the notes the tutor goes by in every session. Some it wrote down from what you told it. Change them, delete them, or add one, for this subject or for all.
- **Past sessions:** open one to read its conversation and its whiteboards again, or to delete them for good.
- **Bring in a list of topics** from a spreadsheet (.xlsx or .csv) with the columns Module and Topic, and if you like Section, Status and Notes. Bringing a list in again adds the topics that are new. Where it gives another status than the one here, the page shows some of those topics and offers to take the statuses over, with Undo; a blank one changes nothing.

### Book clubs

A subject can be a **book club** instead of a course: choose it when you add the subject (or `--style discussion` on the command line). Its sessions are an open conversation about what you're reading, not tutoring: the tutor is the other member of a two-person book club, follows where you take the talk, brings its own reading and opinions, puts the lines you're discussing on the board, and never quizzes or grades you. There is no topic tracker, answer count or study plan.

What it keeps instead is a **Notebook** of writing ideas, on the tab that is called Progress in a course and Ideas here. When something you say has the seed of a piece in it (an essay, a story, a poem, an argument), the tutor saves it quietly as you talk: a working title, what the piece could be, its form, the passages it comes from, and your own words that sparked it. It develops an idea that is there already rather than saving a near-copy, and nothing quoted is overwritten. (An earlier version of the app did overwrite quotes. The first time this one meets such a notebook, it puts them back out of the old conversations.) Each idea has room for your draft, which saves itself as you write. **Download** gives you the whole notebook as one Markdown file. A new session starts with the notebook and the threads left open last time.

Put the text you're reading among the materials, so the tutor can quote it, plus any companion or notes you keep beside it; say with **What is it?** which file is which, and with **I'm here** how far you've got.

### Copies, moving and deleting

These are under **About this subject**, in the ⋯ menu beside the subject's name.

- **Go back to an earlier copy.** Before the first change of each study day the app copies the topic tracker and notes, the study plan, the course map and the writing ideas, and keeps the copies of the last 14 days you studied on. Going back to one keeps what you have now as a copy too.
- **Download a copy** makes one zip file of the subject, with or without the original files. **Bring in a copy**, under **New subject**, puts it into another installation of the app; if the subject is there already, you choose between replacing it and keeping both.
- **Delete** moves the subject to a `deleted` folder inside the data folder. The app never erases that by itself.

### Command line

```powershell
.\.venv\Scripts\python -m tutor.cli list
.\.venv\Scripts\python -m tutor.cli new "Organic Chemistry" --description "Klein 4th ed., final on May 12"
.\.venv\Scripts\python -m tutor.cli add organic-chemistry "C:\path\chapter1.pdf" "C:\path\slides.pptx"
.\.venv\Scripts\python -m tutor.cli add organic-chemistry "C:\path\scanned-notes.pdf" --read-scans
.\.venv\Scripts\python -m tutor.cli import-topics organic-chemistry "C:\path\tracker.xlsx"
.\.venv\Scripts\python -m tutor.cli check-course organic-chemistry
```

It can be used while the app is running: the two take turns with the files. It ends with exit code 0 when done, 1 when it wasn't done or not all of it (there is no such subject or file, say), and 2 when the command itself was mistyped. A scan that waits for `--read-scans` is no error.

- `add` takes every kind of file the Materials tab takes, except a PDF that needs a password: that one goes in on the Materials tab. The file is read where it is and not copied, so removing that material later never touches your file. Adding the same file again replaces what was read from it before. A scanned PDF is skipped with a note of what reading it would cost; `--read-scans` has Claude read it (this spends Claude credits, with the same key or sign-in as the server). If that stops part-way, the same command carries on from the pages already read.

## Settings (`.env`)

A value the app can't use (a misspelt `TUTOR_EFFORT`, a port that isn't a number) stops the server when it starts, with a message naming the setting and what it accepts. The names of models aren't checked then: if your account doesn't have the tutor's, the page says so.

| Variable | Default | Meaning |
|---|---|---|
| `TUTOR_MODEL` | `claude-opus-5-5` | Claude model |
| `TUTOR_READER_MODEL` | the tutor's model | The model that reads a scanned PDF's pages into text. A cheaper one saves the most here: at list prices a page costs roughly 3 cents on `claude-opus-5-5`, half that on `claude-sonnet-5-5`, and under a tenth of a cent on `claude-haiku-5-5`, with less careful reading of tables and small print as the model gets smaller |
| `TUTOR_EFFORT` | `medium` | Thinking depth, one of `low`, `medium`, `high`, `xhigh`, `max`: `low` replies faster; `medium` checks your work more carefully |
| `TUTOR_SPEED` | (unset) | `fast` runs Opus 5.5 up to 2.5x faster at twice the token price |
| `TUTOR_MAX_TOKENS` | `64000` | The most one reply may run to, thinking included |
| `TUTOR_FALLBACKS` | `default` | If a safety classifier declines a turn, the API retries it on a fallback model; `off` to disable |
| `TUTOR_COMPACTION` | `on` | Summarise older context server-side in very long sessions |
| `TUTOR_EARLIER_THINKING` | `drop` | The tutor's reasoning from earlier replies: `drop` leaves it out of each new request (the conversation, boards and tool calls are all still sent; see below), `keep` sends it all back |
| `TUTOR_CACHE_TTL` | `1h` | How long Claude keeps the conversation cached between replies: `1h` or `5m` (see below) |
| `TUTOR_FILES_API` | `off` | `on` uploads attached images and PDFs to Claude's file storage once instead of sending them inside every request. Off by default so nothing you attach is kept on Anthropic's side (the Files API is outside zero data retention) |
| `ELEVENLABS_API_KEY` | (unset) | The tutor's voice, from ElevenLabs; without it replies are shown but not spoken |
| `ELEVENLABS_MODEL` | `eleven_v4_turbo` | ElevenLabs voice model; `eleven_v4` is the most expressive, at twice the price. A sentence your model is refused for is spoken with `eleven_flash_v2_5`, and the next one with yours again; after three in a row, or if your plan lacks the model, the other one is used for ten minutes at a time |
| `ELEVENLABS_VOICE` | (the first) | The voice used until one is picked in Settings: a voice ID from your ElevenLabs voices |
| `TUTOR_DATA_DIR` | `./data` | Where subjects, materials, progress and transcripts are kept |
| `TUTOR_PORT` | `8765` | Local port |
| `TUTOR_DAY_START_HOUR` | `4` | The hour a new study day starts; `0` for midnight |
| `TUTOR_IDLE_CLOSE_HOURS` | `6` | A session untouched this long is closed and its summary saved; `0` to never close one |
| `TUTOR_ALLOWED_HOSTS` | (unset) | Extra names the local app may be opened under, comma-separated |
| `TUTOR_HOST` | `127.0.0.1` | The address the server listens on. The app has no login, so anything other than this computer is refused at startup unless it runs on Cloud Run (behind Google's sign-in) or `TUTOR_OPEN_NETWORK=yes` |
| `TUTOR_OPEN_NETWORK` | `no` | `yes` lets the server listen beyond this computer anyway: anyone who can reach it can use the tutor and read your data |
| `TUTOR_LINK_SUBJECT` | (unset) | The one subject a day planner may read, by the name of its folder: see [The day planner's link](#the-day-planners-link) |
| `TUTOR_SITE` | (unset) | This app's own address, for the links in what the planner reads |
| `TUTOR_NOTIFY_URL` | (unset) | Where the planner takes notices that something changed. Unset, nobody is told. Only works on Google Cloud |

## What a session costs

The top right of the page shows what the session has cost so far, roughly; press it for the breakdown. Settings shows what was spent today, this month and last month, which the app keeps in `data/costs.jsonl`: sessions, scans that Claude read and course maps it drafted. All of it is an estimate from Anthropic's list prices. It counts every model run behind a reply, including the pass that summarises a very long session and a fallback model's turn. The Claude Console shows what was actually billed. (What ElevenLabs charges isn't in it.) Under Spending in Settings you can also give an amount to be told at: once a month has cost more, the card at a session's end says so, once in each browser, and so does the menu under the cost. Nothing stops because of it.

Most of what is sent each reply is the conversation so far, and Claude keeps that cached: reading it back costs a twentieth of the normal input price, while caching it afresh costs more than sending it plainly. `TUTOR_CACHE_TTL` sets how long the cache lasts after each reply:

- `1h` (the default): each new piece is cached at twice the input price, and the cache survives up to an hour of working in your course platform between tutor turns.
- `5m`: each new piece is cached at 1.25 times the input price, but after a pause of more than five minutes the whole conversation is cached again from the start, and that reply starts more slowly.

To see which suits how you study, compare the breakdown after a typical session under each setting: when only a small part of what was sent was read back from its memory, the cache kept lapsing.

`TUTOR_EARLIER_THINKING=drop` (the default) has the API leave the tutor's reasoning from earlier replies out: only the reply being worked on keeps its own. Replaying a real 85-minute session both ways put its cache cost at about $3.00 instead of $4.20. What the tutor said, showed and recorded is all still there; what it no longer has is its private working from earlier turns, which is why the answer count, the review list and what it promised live in the app rather than in its head.

## Hosting on Google Cloud (private website)

The tutor can run as a private website on Google Cloud Run. Google's Identity-Aware Proxy (IAP) asks for a Google sign-in before anything reaches the app, and lets in only the accounts you grant. The app itself has no logins.

- **Code:** built from `Dockerfile`. `.gcloudignore` uploads only `Dockerfile`, `requirements.txt`, `tutor/` and `web/`, never `.env`, `data/` or study files. Inside the container the app runs as an ordinary user (number 10001), not as root: it can read its code and write only to `/data`.
- **Data:** the subject folders live in a private Cloud Storage bucket (`<project>-data`), mounted at `/data` as belonging to that user (`deploy.ps1` sets this on every deploy). If the app finds it can't write there, it refuses to start and says so in its log; Cloud Run then keeps serving the version that was already running.
- **Logs:** each thing the server reports is one entry in Cloud Logging with its severity, and an unexpected error carries the place in the code it came from. The app's own messages leave out what you said and what is in your files; Cloud Run's request log, beside them, has the addresses asked for, and so the words you search your materials for. Read the latest with `gcloud run services logs read ai-tutor --project your-project-id --region us-central1 --limit 50`.
- **Keys:** `ANTHROPIC_API_KEY` and `ELEVENLABS_API_KEY` come from Secret Manager (`anthropic-api-key`, `elevenlabs-api-key`). `deploy.ps1` fails until both secrets exist. To add one from `.env` without printing it (this is ElevenLabs'; for Claude's put `ANTHROPIC_API_KEY` and `anthropic-api-key` in their places; and after changing a key, `gcloud secrets versions add` in place of `create`):

  ```powershell
  (Select-String -Path .env -Pattern '^ELEVENLABS_API_KEY=(.+)$').Matches[0].Groups[1].Value |
    gcloud secrets create elevenlabs-api-key --data-file=- --project your-project-id
  gcloud secrets add-iam-policy-binding elevenlabs-api-key --project your-project-id `
    --member serviceAccount:tutor-runtime@your-project-id.iam.gserviceaccount.com --role roles/secretmanager.secretAccessor
  ```
- **Server:** one instance at most, since sessions live in memory and it's the only writer of the data files. Sessions are also saved to the bucket after every turn, so one carries on after Cloud Run stops an idle server.
- **The first visit after a break:** Cloud Run stops the server about 15 minutes after the last request, and the next visit waits while it starts again. The app keeps that short by loading what only talking to Claude needs (the `anthropic` package, most of what there is to load) just after the page is up instead of before. To have no wait at all, keep one server running (`--min-instances 1` in `deploy.ps1`): it is then billed around the clock.
- **Timezone:** `TZ` sets the clock the study plan uses for "today", to New York's. To change it, change it in `deploy.ps1`, which sets it on every deploy.
- **Backups:** the app keeps copies of the tracker, plan, course map and writing ideas from the last 14 days you studied on (About this subject → Go back to an earlier copy), and a subject can be downloaded whole. But the bucket holds the only copy of your transcripts and files. Turn on object versioning once, so an overwritten or deleted file can be brought back, and let old versions expire after 30 days so they don't pile up:

  ```powershell
  gcloud storage buckets update gs://your-project-id-data --versioning --project your-project-id
  '{"rule":[{"action":{"type":"Delete"},"condition":{"daysSinceNoncurrentTime":30}}]}' | Set-Content lifecycle.json
  gcloud storage buckets update gs://your-project-id-data --lifecycle-file lifecycle.json --project your-project-id
  ```
- **Sign-in expiry:** when the IAP sign-in expires, the page opens a small window to renew it and retries the request.

**Redeploy after a code change:** `.\deploy.ps1` with `-Project your-project-id` (needs the gcloud CLI signed in to the Google account that owns the project: `gcloud auth login`). It runs the offline tests first and doesn't deploy if one fails; `.\deploy.ps1 -SkipTests` deploys regardless. It asks before deploying when a session was used in the last quarter of an hour, since a reply that is being given could be cut off; `-Yes` skips the question. If a day planner reads a subject, give `-LinkSubject` and `-Planner` each time as well.

**One-time setup** (put your own project's ID in place of `your-project-id` throughout; region `us-central1`):

```powershell
gcloud projects create your-project-id --name "Voice Tutor"
gcloud billing projects link your-project-id --billing-account <billing-account-id>
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com `
  secretmanager.googleapis.com iap.googleapis.com storage.googleapis.com `
  cloudresourcemanager.googleapis.com --project your-project-id
gcloud storage buckets create gs://your-project-id-data --location us-central1 --uniform-bucket-level-access `
  --public-access-prevention --project your-project-id
gcloud storage cp -r data/subjects gs://your-project-id-data/
gcloud storage cp data/*.json* gs://your-project-id-data/   # what the tutor knows about you for every subject, and what was spent (if there is any yet)
# Secrets: both as under Keys, above, so that the values are never printed
gcloud iam service-accounts create tutor-runtime --project your-project-id
#   ...grant it roles/secretmanager.secretAccessor on both secrets and roles/storage.objectUser on the bucket
.\deploy.ps1 -Project your-project-id -NoIap -Yes   # private, but nobody can open it until the sign-in below is set up (-Yes: the sessions just copied look as if somebody were studying)
```

A project with no organization can't have Google's sign-in made for it from the command line, so that part is done once in the Cloud Console:

1. **Google Auth Platform > Get started:** app name, your email as support and contact address, audience **External**. Then, under **Audience**, add your Gmail as a test user (only test users can sign in while the app is in Testing).
2. **Clients > Create client:** type **Web application**. Keep the dialog open: its secret is shown only once. Give IAP the client ID and secret with `gcloud beta iap settings set <file> --project your-project-id --resource-type cloud-run --service ai-tutor --region us-central1`, where the file holds `{"accessSettings":{"oauthSettings":{"clientId":"…","clientSecret":"…"}}}`. Delete the file afterwards.
3. Edit the client and add the redirect URI `https://iap.googleapis.com/v1/oauth/clientIds/<client-id>:handleRedirect`.
4. **Cloud Run > ai-tutor > Security:** tick **Identity Aware Proxy (IAP)** and redeploy. From then on, `.\deploy.ps1` keeps IAP on.
5. Let yourself in:

   ```powershell
   gcloud beta iap web add-iam-policy-binding --member user:<you> --role roles/iap.httpsResourceAccessor `
     --region us-central1 --resource-type cloud-run --service ai-tutor --project your-project-id
   ```

A custom domain doesn't work with this setup: Cloud Run's free domain mapping can't get its HTTPS certificate while IAP is on, because IAP intercepts Google's ownership check. The supported route is an external HTTPS load balancer with IAP on its backend (about $18 a month). For one person the run.app address is fine; add it to the phone's home screen.

**Cost** for one person is a few dollars a month or less: Cloud Run bills while a request is open or the server is running, and stops about 15 minutes after the last one. Claude and ElevenLabs usage is billed by those services as before.

### The day planner's link

A day planner can read one subject (`-LinkSubject` in `deploy.ps1`, with the planner's address as `-Planner`; off unless you set it): the exam and the weekly hours, how long each of the next 14 days' study is, the steps to come, what was done in the last 14 days, and the exam dates. It reads only that, and changes nothing here.

- **The link** (`tutor/link.py`) is a second, small Cloud Run service, `tutor-link`, with one MCP tool, `read_study`, at the address `deploy.ps1` prints. `deploy.ps1` puts it live from the same build, after the website. It doesn't wake the website, and is billed only while it answers.
- **Who gets in:** only accounts with `roles/run.invoker` on it, with a token of Google's whose audience is its address. The website's own sign-in is as it was, and the planner's account can't open the website. The link's account can read the data bucket and not write to it.
- **Notices** (`tutor/notice.py`): the website tells the planner when what the link says has changed, about ten seconds after the change. The notice is empty and signed by the website's account, `tutor-runtime`. One that is lost does no harm: the planner also asks by itself.
- The simulated exams and the exam have a date but no time, since the app doesn't know it. What was ticked off beyond the time in sessions, on the course platform say, is given without a time as well.

**One-time setup:**

```powershell
gcloud iam service-accounts create tutor-link --project your-project-id
gcloud storage buckets add-iam-policy-binding gs://your-project-id-data --project your-project-id `
  --member serviceAccount:tutor-link@your-project-id.iam.gserviceaccount.com --role roles/storage.objectViewer
.\deploy.ps1 -Project your-project-id -LinkSubject organic-chemistry -Planner https://your-planner.example.com
gcloud run services add-iam-policy-binding tutor-link --project your-project-id --region us-central1 `
  --member serviceAccount:<the planner's service account> --role roles/run.invoker
```

**To end it:** disconnect it in the planner, `gcloud run services delete tutor-link --project your-project-id --region us-central1`, and deploy without `-LinkSubject`.

**Try it on this computer:** set `TUTOR_LINK_SUBJECT` and run `.\.venv\Scripts\python -m tutor.link`. It answers at the app's port plus one (http://127.0.0.1:8766/mcp), and only to this computer.

**Laptop and website.** Once the website is in use, it holds the real data: the local app's `data/` folder is a separate copy and doesn't sync. To move a subject from one to the other, download it (About this subject → Download a copy) and bring it in on the other side (New subject → Bring in a copy), where you choose between replacing the subject that is there and keeping both. Cloud Run takes at most 32 MB in one request. The Materials tab sends bigger files in pieces, so that limit doesn't matter there; a subject's copy has to fit, so leave the original files out of it for a big one.

## Privacy

Your materials, progress and transcripts stay in `data/` on this computer; those of the website are in your own storage bucket at Google (see Hosting). What goes elsewhere:

- **To Claude, with each turn:** the conversation, the tutor's instructions (which include the subject's topic tracker, what it has kept about how you like to be taught, and a map of your materials) and any pages the tutor reads. Attachments travel inside each request, and nothing is left in your Claude workspace's file storage. With `TUTOR_FILES_API=on`, images and PDFs you attach are instead uploaded there under a neutral name so later replies can refer to them; the app deletes them when the session ends, each expires by itself after 30 days if the session is never closed, anyone with an API key for that workspace could use them meanwhile, and the Files API is outside zero data retention.
- **To Claude, only when you press the button for it:** the pages of a scanned PDF (or with `--read-scans`), and for a course map draft what you pasted, or the contents page and page headers of the material you chose.
- **What wasn't meant for the tutor:** the app takes it out of the conversation and the transcript once the tutor has noticed. By then it had gone to Claude, with the turns in which the tutor was listening.
- **Your voice:** Chrome on a computer recognises it on the device, so the audio stays there. A browser that can't do that (Edge, Safari, Chrome on a phone) leaves the mic off unless you allow its online speech service in Settings; your audio then goes to Google, Microsoft or Apple under that browser's own terms, which don't promise what the API terms below do.
- **To a day planner, only if it is set up** (see [The day planner's link](#the-day-planners-link)): one subject's exam date, study times, the names of the steps to come, and when and how long you studied. Nothing of what was said, of your answers or of your files.
- **To ElevenLabs, with a key set:** the text of the tutor's replies, a sentence at a time with the few sentences before it. ElevenLabs keeps a history of what it generates. Without a key, nothing is spoken.

A removed file goes to the subject's bin and is erased after 30 days, when the subject is next opened after a start of the app. A deleted subject is moved to a `deleted` folder inside the data folder and stays there until you erase it yourself.

**Model training**, per each provider's terms as of December 2026. Anthropic doesn't use what is sent through the Claude API to train models without the organization's express permission; content its safety systems flag can be kept for up to two years, and a zero data retention arrangement can be asked of Anthropic. Google Cloud (Cloud Run, the data bucket, logs, Secret Manager) doesn't train on customer data without permission. ElevenLabs, on plans below Enterprise, may use what is sent to it to train its models unless you opt out (in ElevenLabs: your profile › Terms and privacy › Data use), and the opt-out covers only what is sent afterwards. The browser's online speech service, when you allow it, is the other path these terms don't cover.

## How it works

One session is one conversation with Claude over the Messages API. The system prompt is fixed for the session and the history is append-only, so each turn reads the earlier ones from the prompt cache. Replies stream: a sentence is spoken as soon as it is complete, and a board is drawn line by line while Claude is still writing it.

**The conversation**

- `tutor/session.py`: a session. Its turns and tool calls, replies that are stopped, broken off or taken back, closing and picking up again, and its own clock (time spent in it, less the time it was paused; what goes into the log leaves out silences of 25 minutes or more as well).
- `tutor/prompts.py`: how the tutor teaches and speaks, and what it is told as a session starts.
- `tutor/tools.py`: what the tutor can do. Materials: `search_materials`, `read_pages`, `view_page` (a page as printed), `material_contents`, `set_reading_position`. The whiteboard: `show_on_board`. Records: `record_progress`, `log_answer`, `schedule_review`, `record_review`, `remember`, `save_session_summary`; in a book club `save_idea` and `read_idea`. The plan: `complete_plan_task`, `get_plan`, `set_day_time`. And `keep_listening` (say nothing this turn) and `pause_session`.
- `tutor/live.py`: speaking and drawing a tool call while it is still being written.
- `tutor/memory.py`: what is to come back and when, the kinds of mistake that repeat, and how you like to be taught.
- `tutor/board.py`, `drawings.py`, `shown.py`: the whiteboard. Its markdown and drawing blocks turned into HTML and SVG, and what stands on it after each call.
- `tutor/claude.py`: the Claude client, and what its errors mean in plain words. `tutor/voice.py`: ElevenLabs' speech, passed on as it arrives. `tutor/attachments.py`: files sent with a message. `tutor/cost.py`: tokens and dollars.

**The materials**

- `tutor/library.py`: the Materials tab's side of the server. `tutor/intake.py`: files on their way in, which survive a restart. `tutor/extract.py`: reading them in a process of its own, so that a long PDF never holds up the voice.
- `tutor/kinds.py`, `pdf.py`, `office.py`, `text.py`: each kind of file turned into pages of text; `pdfpage.py`: the words of a printed page as one sees them, with a table's figures under their headings. `tutor/materials.py`, `ingest.py`, `bin.py`: the record made of a file, adding and replacing it, and what was removed.
- `tutor/search.py`, `words.py`: the search. BM25 over every page, with headings, numbered parts, forms of a word, near spellings and lines quoted from memory.
- `tutor/reader.py`: what Claude reads outside a session, only on request: scanned pages into text, and a syllabus into a course map.

**The plan and the records**

- `tutor/coursemap.py`, `maptable.py`: the course map, and making one from a pasted table. `tutor/plan.py`: the schedule built from it, packed into days and re-packed as you go. `tutor/replan.py`: following a map that has changed. `tutor/today.py`: the day's steps and ticking them off. `tutor/planning.py`: the Plan, Calendar and Course map's side of the server.
- `tutor/records.py`: the Progress tab's side of the server.
- `tutor/link.py`, `notice.py`: what a day planner may read of a subject, and telling it when that has changed.

**Underneath**

- `tutor/server.py`, `shared.py`: the web server. `tutor/store.py`: the JSON files under `data/subjects/<id>/`; the app and the command line take turns with them (a `.lock` file). `tutor/upkeep.py`: daily copies, a subject out as a zip and in again, spending, and tidying up at the start. `tutor/config.py`: the settings. `tutor/log.py`: the server's log. `tutor/cli.py`: the command line.
- `web/`: the page. Plain JavaScript with no build step, a file to each part of it; `index.html` lists them in order.

**Who can call it.** The app has no login of its own: locally it trusts this computer, hosted it sits behind Google's sign-in. It still refuses two things a web page elsewhere could try from your browser: a request that changes anything must carry the header the app's own page sends, and the local server answers only under its own address. The page is also served with a content security policy, and the whiteboard shows HTML in the tutor's text as plain characters (only `<br>`, `<sub>` and `<sup>` work), keeps only links to web pages and mail addresses, and loads no pictures from other sites.

### Tests

```powershell
.\.venv\Scripts\python tests\run_all.py              # all of them, several at a time
.\.venv\Scripts\python tests\run_all.py plan today   # only these
```

72 programs, none of which calls Claude or ElevenLabs or reads `data/`: each works in a temporary folder with made-up keys, on made-up material, and needs nothing beyond the app's own requirements. `deploy.ps1` runs them all before it deploys. Each can also be run by itself (`.\.venv\Scripts\python tests\plan_test.py`), and says at its top what it checks. By area:

- **The conversation:** `mock_api` (the shape of what is sent to Claude), `turns` and `turns_random` (replies stopped, taken back, asked for again; learners who do anything at any moment), `failures`, `recovery`, `refused`, `badfiles`, `attach`, `listen`, `live`, `clock`, `cost`, `backend`, `voice`, `discussion` (book clubs), `teaching`, `coaching`, `remember`, `names`.
- **The whiteboard:** `board`, and `board_look` for how the drawings come out in a browser. `.\.venv\Scripts\python tests\board_gallery.py out.html` writes a page with every kind of drawing.
- **The materials:** `kinds`, `pdfpage`, `materials`, `reader`, `search`, `library`, `kept`, `material_tools`.
- **The plan:** `plan`, `plan_fit`, `plan_done`, `plan_random`, `plan_tools`, `replan`, `planning`, `coursemap`, `book`, `today`.
- **The data and what surrounds the app:** `smoke`, `files`, `saved` (data written by an earlier version opens unchanged), `records`, `subjects`, `upkeep`, `startup`, `stress` (double taps, everything at once, bad input), `cli`, `scripts`, `page_files`, `link` and `notice` (the day planner).
- **The page,** in a headless Chrome or Edge, with a stand-in for Claude, the microphone and the voice: `page`, and all whose names end in `_page` (`session_page`, `talk_page`, `board_page`, `materials_page`, `plan_page` and so on). Without either browser they are skipped, and the run says so. Most take a folder as an argument and put pictures there.

`make_test_data.py <empty folder>` makes a throwaway data folder and prints how to start the app on it with `fake_claude.py` standing in for Claude: a way to try the whole app without spending anything. There is no CI yet.

## Ideas for later

- Local speech recognition (Whisper), so that a browser that can't recognise speech on the device needs no online service.
