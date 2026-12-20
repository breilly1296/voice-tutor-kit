# Using Voice Tutor

[← Back to the start page](../README.md)

Everything the app does, in detail. The [start page](../README.md) covers setting it up and a first session.

## A session, start to finish

1. **New subject**: give it a name and a line about the course, exam and exam date (the tutor reads this).
2. **Materials** tab: add PDFs, text or markdown files. Big PDFs take a minute. For large files already on disk you can use the command line instead (below). Adding a file again (a corrected copy, or a second click) replaces the earlier one. **Remove** takes a material out of the subject and deletes the app's copy of the file. A file that couldn't be read is listed with the reason until you dismiss it. The tutor's search treats a word and its plural as the same ("lease" finds "leases"). Three things the app does about what plain text extraction loses:
   - **Tables.** A PDF page holding a table of figures is kept with its columns in line, so the tutor can tell which column a number belongs to; the materials list says how many such pages a file has. (This is worked out when a file is added: add an older file again to get it.)
   - **The page as printed.** The tutor can look at any single page of a PDF you added as it is printed (figures, formulas, a table's ruled lines) when the text alone isn't enough. A page seen this way costs several times what its text does and stays in the conversation, so the tutor is told to read the text first. Sessions started before this was added don't have it.
   - **Scanned PDFs.** A PDF that is only pictures of pages has no text to search. It is listed with **Read it with Claude** and an estimate of the cost; nothing is sent until you press it. Claude then writes out every page (tables as tables, a line describing each figure), a few pages a request, and the file becomes a material like any other, marked as read by Claude with what it cost. Press **Stop** to pause; a reading that is stopped or fails keeps every page already read, and carrying on (or adding the same file again within a month) pays only for the rest. The estimate assumes about a full page of print per page, so a dense book costs more and sparse slides less. `TUTOR_READER_MODEL` picks the model: see Settings. Keep the Materials tab open on the hosted app while a scan is being read. A PDF with text on some pages and pictures on others is read as text, and the picture pages come up empty: the tutor can still view those one at a time.
3. Optional: **import a topic tracker** (.xlsx or .csv with Module and Topic columns; Section, Status and Notes are optional). Without one, the tutor adds topics as you cover them.
4. **Session** tab: type a focus if you like ("F2-M3 Thayer simulation", "quiz me on chapter 4"), press **Start session**, allow the microphone, and talk.
5. Press **End session** when you're done (it asks first, since ending can't be undone): the tutor records progress and where to start next time (see the **Progress** tab, where you can also change any status by hand).

**Deleting a subject.** **Materials** tab, **Delete subject…**, for the subject on show. It asks first. The subject's progress, plan, session history and the copies of the materials you added leave the app together; the files you added them from, elsewhere on the computer, aren't touched. A subject isn't erased: its folder is moved from `data/subjects` to `data/deleted`, under its name and the time. To put one back, stop the app, move that folder back into `data/subjects` under the name it had (without the time on the end), and start the app again. To erase one for good, delete its folder in `data/deleted`. A subject can't be deleted while a session is open in it or while a file is still being read into it.

**Thinking aloud.** Hands-free sends what you've said whenever you pause, so reading a question out or working through it aloud arrives in pieces. The tutor doesn't answer each piece: until you give an answer, ask it something or say you're stuck, it stays silent, and the app then waits longer before sending your next words (6 seconds by default; Settings → "Pause before sending while the tutor is just listening"). **Enter**, or **Send** with the text box empty (the way to do it on a phone), sends what it has heard at once. Words that reach the app after a pause had already sent the rest (the end of your sentence, often) go to the tutor marked as said before you heard its reply, and that reply is no longer cut off by them: you hear it to the end, and the tutor answers the late words only if its reply didn't already. It used to stop the reply and repeat its question.

**Answers and scores.** Answer choices on the board can be tapped to answer; the tap sends the choice's wording too, since the letters on your own platform may be in a different order. A question you have already answered (one you read out after answering it in your platform, or a miss being worked through) is shown with its choices marked "your answer" and "correct", and they can't be tapped. While you work through a set of questions with the tutor, it logs each first attempt silently; the count shows beside the clock (hover over it, or tap it, for the set), and ticking the set off records that count as the score, with how many of the set's questions it covers. A score the tutor could only estimate (the platform's percentage counts retries) is kept marked as an estimate.

A clock beside the buttons shows how long the session has run. **Pause** stops it, along with the tutor's voice and the mic, until you press **Resume** (typing a message resumes too). Time spent paused isn't counted: not in the session's length, which the note at the end and the session log give, and not against the plan step you were on. Pausing says nothing to the tutor and costs nothing. A reply cut off by Pause is spoken again from its start when you resume.

**The mic looks after itself.** Chrome's speech recognition now and then stops hearing while still looking switched on, or doesn't stop when the tutor starts talking. The page checks it every second and starts a new one by itself: one that hasn't heard a word for 15 seconds is replaced, as muting and unmuting would. What it did is written to the browser's console as `[mic] …` lines. Chrome lets one page at a time use speech recognition, so with the tutor open in two tabs the mic goes to the one that started listening last, and the other says so and mutes. A tab you can see keeps the mic from one you can't.

If the page reloads mid-session (or a phone drops it), opening the app again brings the conversation and boards back, with the mic off until you turn it on; a paused session comes back paused, its clock where it stopped. If a reply fails, the error has a **Try again** button; speaking again works too. A session left open and untouched for six hours is closed by itself, with its summary saved, so "where we left off" is never lost to a forgotten tab.

**On a phone.** While a session is running (not paused), the app asks the browser to keep the screen on, since hands-free nobody touches it. If the screen locks or you switch apps anyway, the mic starts listening again when you come back. A phone plays sound only after a tap: the first tap anywhere on the page unlocks the tutor's voice for the rest of the visit. On an iPhone or iPad, Safari can't recognise speech on the device the way Chrome and Edge do, so voice input there works only once you allow the browser's online speech service in the app's Settings (your voice then goes to Apple), and needs Dictation turned on (Settings › General › Keyboard). Safari can be slow to settle the last words you said, so hands-free also sends when what it has heard stops changing for two pauses. While the tutor talks with the mic shut, the app asks Safari to play through the speaker as usual, not quietly as for a phone call; with "I'm wearing headphones" on, the mic stays open and that choice is Safari's.

### Book clubs

A subject can be a **book club** instead of a course: pick *A book club* under **Kind** when you create it (or `--style discussion` on the command line). Its sessions are an open conversation about what you're reading, not tutoring: the tutor is the other member of a two-person book club, follows where you take the talk, brings its own reading and opinions, puts the lines you're discussing on the board, and never quizzes or grades you. There is no topic tracker, answer count or study plan.

What it keeps instead is a notebook of **writing ideas**. When something you say has the seed of a piece in it (an essay, a story, a poem, an argument), the tutor saves it quietly as you talk: a working title, what the piece could be, its form, the passages it comes from, and your own words that sparked it. It develops an idea already in the notebook rather than saving a near-copy, and at the end of a session it saves anything still unsaved and records where to pick up. The **Ideas** tab (the Progress tab, for a book club) lists them newest first, with **Download as Markdown** to take them into a writing app; each new session starts with the notebook and the threads left open last time.

Put the text you're reading among the materials, so the tutor can quote it, plus any companion or notes you keep beside it; the subject's description is the place to say which file is which.

### Other kinds of subject

**New subject** offers four more kinds besides a course and a book club. Each is run by its own instructions, and each keeps the **Progress** tab's tracker, read in its own terms. None uses the study plan. What you write under **About it** matters more than for a course: it is how the tutor knows your level, your interview or your audience. Materials are optional for all four. (On the command line: `--style language --language es-ES`, `--style interview`, `--style teach-back` or `--style rehearsal`.)

**Language practice.** A conversation in the language you're learning, at your level. The tutor answers what you said, uses the right form if you made a mistake, and picks out at most one or two things to correct after your turn; new words and corrections go on the board. The tracker keeps words, phrases and grammar points, from "met" to "used unprompted" to "used again another day".

- Pick the language when you make the subject (a code such as `es-ES`; the box suggests the common ones). For this subject the microphone and the voice use that language in place of the one in Settings. You can change it on the Materials tab.
- **About it:** your level, why you're learning, what you find hard.
- The microphone is listening for that language, so anything you say in English arrives garbled. Type it instead.
- Recognising speech on your computer needs that language's speech pack, which the browser downloads once when the mic first starts. For a language it has none for, the app offers the browser's online service (Settings).
- A free voice has to exist for the language on your computer (Windows and macOS let you add voices in their own settings). ElevenLabs voices speak most languages.
- The tutor gets your words as text: it can't hear your accent.

**Interview practice.** The tutor is the interviewer: one question, then it listens until you've finished, follows up once or twice, and then steps out of the role to say what worked and what to change, with the outline of a stronger answer on the board. You answer again. Ask for "a full mock interview" to have it hold the feedback until the end. The tracker keeps kinds of question and how your answers are coming on.

- **About it:** the role or exam, who it's with, the date. **Materials:** the job description, your CV, a list of likely questions, your notes.

**Teach-back.** You do the teaching. The tutor plays a curious beginner: it asks what a term means, asks why, asks for an example, and sometimes gets it slightly wrong so that you have to put it right. It checks what you say against your materials, and steps out of the role to correct a mistake you don't catch. The tracker keeps which topics you can explain without help.

- **About it:** the course or subject. **Materials:** your textbook or notes, so your explanation is checked against them.

**Rehearsal.** You give your talk; the tutor says nothing until you say you've finished. Then it tells you how long it ran, what an audience would take away, and the two or three changes that would help most, with the outline as it heard it on the board. It can then play your audience and ask questions. The tracker keeps the sections of the talk and how each is going.

- **About it:** what the talk is, who it's for, how long you have. **Materials:** your script, slides or notes, if you have them.
- Hands-free mode sends your talk a pause at a time; the tutor keeps quiet through each piece. If it does speak up mid-talk, say "let me finish".
- The tutor gets your words as text. It can't hear tone, pace, volume or "um"s, and it can't see you or your slides; it says so rather than guess. Record yourself for those.

These four are new and were written without being tried on a real model: the app's tests check that each gets its instructions, its tracker and its notes, not how well it coaches. If one behaves oddly, its instructions are in `tutor/kinds.py`, in plain English, and can be edited.

### Study plan

A subject with a course map (`data/subjects/<id>/course.json`: units, modules with video/MCQ/TBS counts and minutes, and exams; described under "The course map" below) gets a **Plan** tab, and the app opens on it. The plan schedules everything up to the exam date in your daily time:

- each new module goes: videos, a teach-back with the tutor, a first attempt at the MCQs (record your score), the TBSs, then a tutor session working through your misses, and a short recall quiz three days later;
- after each unit there's a practice test and review; mini exams follow their units; the two simulated exams are fixed to long days about five and twelve days before the exam (if no day that week has four hours, the longest one), each reviewed the next day; the day before the exam is light;
- finished modules with a weak first attempt get rework sessions, and a new module scoring under 60% on its first attempt gets one too;
- spare time goes to weak-area sessions.

Tick items off on the Plan tab, or tell the tutor and it checks them off for you. A study day runs until 4 a.m., so work after midnight still counts for the day you started. Anything not done moves forward on its own the next day; long tasks split across days. If everything no longer fits before the exam, the plan says how much is over instead of overfilling days, and about how much more time a day would fit it back in. The two numbers can look far apart: what falls off the end is whole items (a mini exam and its review, say), so a plan that is full to its last day can be five minutes a day short and still show hours of work that don't fit, and it can go from "little slack" to "behind" and back as steps take a few minutes more or less than planned. Change one day's time on the Plan tab ("Re-plan today") or ask the tutor ("I can only do an hour on Christmas"); change the exam date or daily time under **Plan settings**.

The **Calendar** tab shows the same schedule a month at a time, from the plan's first day to the exam. Each day's square lists its items (blue for the course platform, green for the tutor, amber for an exam) and its time; a day gone by shows what was ticked off on it instead. Pick a day to read its items in full beside the month. The calendar is for looking: items are ticked off on the Plan tab, and the days ahead move whenever the plan is laid out again. On a phone the squares show a dot an item.

#### The course map (`course.json`)

The plan is built from one JSON file per subject, `data/subjects/<id>/course.json`, which you write on the **Materials** tab under **Course map**, or in any editor. The panel shows the map as JSON, checks it (**Check** lists what the planner can't use, and what is allowed but probably not meant), and saves it only when it can be used. **Draft one with Claude** turns a pasted contents page, syllabus or lesson list (or a material's own contents page and page headers) into a first version for you to correct: it fills in only numbers the source states, and tells you what it had to leave out. A draft is one request to the tutor's model, usually a few cents, and nothing is saved until you press Save. The map lists what the course contains and what you had already done when the plan was built. `tests/fixtures/course.json` is a complete, made-up example. The shortest useful one:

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
| `units[].modules[]` | `code` and `title` are required. A code is usually the unit's code, a hyphen and a short name (`F1-M2`), but any text unique in the course works. |
| …`videos`, `video_min` | Number of videos, and their total length in minutes at normal speed. No `video_min`, no video step. |
| …`mcqs`, `mcq_min` | Number of multiple-choice questions; `mcq_min` is optional (the app estimates the time from the number). |
| …`tbss`, `tbs_min` | The same for simulations. |
| …`state` | `new` (the default), `partial` or `done`: where you were when the plan was built. |
| …`done` | For a `partial` module, what is already finished: `{"videos": true, "mcqs": true, "tbss": true}`, any of the three. |
| …`first_attempt` | For a `done` module, your first score on its questions: `{"correct": 18, "total": 25, "note": "rushed"}`. Under 70%, the module gets a rework session after the mini exam that covers its unit. |
| `exams[]` | `code`, `title` and `minutes` are required; `url` is optional. A mini exam names the unit it comes `after` and the units it `covers`. A full simulated exam is marked `"simulated": true` (a code starting `SE` counts too): the first and last of them are placed on long days near the exam date. |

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

Each chapter becomes: read it on your own (`read_min`, or 3 minutes a page from `pages`; split across days when it's long), a teach-back with the tutor, the chapter's own `questions` answered alone in writing before looking at its answers (record your first-attempt score; under 60% adds a rework session), a tutor session on what you missed and on its `scenarios`, and a recall quiz three days later. Each part ends with a tutor review across its chapters, where a course has a practice test and flashcards. `questions_min` overrides the 2 minutes a question; `sections` (titles, in order) tell you where each chapter's reading starts and ends; `state`, `done` (`read`, `questions`) and `first_attempt` work as for a course. The plan runs to the date you want to have finished the book by (asked for where a course asks for its exam date), with no exam-day logistics at the end, and the Plan and Calendar tabs and the tutor speak of it that way.

The file is checked whenever it is used. One the planner can't work with (an unknown `state`, a module without a title, a number that isn't one) stops with a message naming the problem, instead of an error that names nothing. Check it yourself with `.\.venv\Scripts\python -m tutor.cli check-course <subject>`, which also points out things that are allowed but probably not meant (an exam that comes after a unit the course doesn't have is never planned).

The plan is built from the map once, when the Plan tab asks for your exam date and daily time. Changing the map afterwards doesn't change a plan that exists. To plan from the changed map, delete `plan.json` in the subject's folder and build again; that also forgets what you had ticked off, so get the map right before you start.

**The whiteboard** sits beside the conversation (on a phone held upright, above it, each with half the screen); ‹ › go back to earlier boards. Besides text and tables, the tutor draws on it: T-accounts, journal entries with blanks for you to fill in, worked calculations, timelines, process flows, decision trees, charts, answer choices you can click to answer, coloured rule and exam-trap boxes, and free-hand diagrams.

**Attachments:** paste a screenshot (Ctrl+V), drop files on the conversation, or press **Attach**. Images, PDFs up to 20 pages, and text, CSV and Excel files go with your next message, typed or spoken. Everything attached is read by Claude again with every reply, so longer documents belong on the Materials tab, where the tutor searches them instead. (Attachments travel inside each request, read back from Claude's cache; `TUTOR_FILES_API=on` uploads images and PDFs to Claude's file storage once instead, which keeps requests smaller but keeps a copy there until the session ends: see Privacy.)

**Start today's session** with no focus and the tutor leads you through today's items: it tells you what to do in your course platform, waits while you do it, and runs the tutor items itself. **Start with tutor** on one item opens a session just for it.

| Key | What it does |
|---|---|
| Space | Interrupt the tutor. In push-to-talk mode, hold while you speak (holding the mic button works too). |
| M | Mute or unmute the mic |

On a phone, with no keyboard: tap the mic button to mute or unmute it (in push-to-talk mode, hold it while you speak and let go to send), tap **Stop talking** to interrupt, and press **Send** with the text box empty to send what the mic has heard without waiting for the pause.

**Settings:** the tutor's voice (any of your ElevenLabs voices, or one of the browser's free ones) and speaking rate (0.7–1.2×); hands-free or push-to-talk (use push-to-talk if you think aloud with long pauses); how long a pause ends your turn; and a headphones option that keeps the mic open while the tutor talks so you can interrupt just by speaking. Without headphones the mic pauses while the tutor speaks, so it doesn't transcribe its own voice. Speech is recognised on the device; a switch lets a browser that can't do that send your voice to its online speech service instead (off unless you turn it on; the mic stays off without it).

### Command line

These are for Windows (PowerShell), run in the app's folder. On a Mac, write `.venv/bin/python` in place of `.\.venv\Scripts\python`.

```powershell
.\.venv\Scripts\python -m tutor.cli list
.\.venv\Scripts\python -m tutor.cli new "Organic Chemistry" --description "Klein 4th ed., final on May 12"
.\.venv\Scripts\python -m tutor.cli add organic-chemistry "C:\path\chapter1.pdf" "C:\path\chapter2.pdf"
.\.venv\Scripts\python -m tutor.cli add organic-chemistry "C:\path\scanned-notes.pdf" --read-scans
.\.venv\Scripts\python -m tutor.cli import-topics organic-chemistry "C:\path\tracker.xlsx"
.\.venv\Scripts\python -m tutor.cli check-course organic-chemistry
```

A file added with `add` is read where it is and not copied, so removing that material later never touches your file. Adding the same file again replaces what was read from it before. A scanned PDF is skipped with a note of what reading it would cost; `--read-scans` has Claude read it (this spends Claude credits, and needs the API key the server uses). If that stops part-way, the same command carries on from the pages already read.
