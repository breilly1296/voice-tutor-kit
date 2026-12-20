# How Voice Tutor works

[← Back to the start page](../README.md)

For anyone who wants to read or change the code.

## Running it by hand

The start files (`Start Voice Tutor.bat`, `Start Voice Tutor.command`) do this for you. By hand, on Windows:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python -m tutor.server
```

On a Mac or Linux: `python3 -m venv .venv`, then `.venv/bin/python -m pip install -r requirements.txt` and `.venv/bin/python -m tutor.server`. Then open http://127.0.0.1:8765 in Chrome or Edge.

`requirements.txt` names exact versions: the set the tests were last run against. Its first lines say how to upgrade.

The server listens only on this computer, and answers only when it's opened as `127.0.0.1` or `localhost` (to reach it under another name, list that name in `TUTOR_ALLOWED_HOSTS`). Before it starts listening, it checks its settings and that it can write to the data folder. If a setting is mistyped (`TUTOR_EFFORT=hihg`) or the folder can't be written to, it says which and stops, rather than failing on your first sentence.

## The parts

- `tutor/session.py`: one session = one conversation with Claude over the Messages API, streamed so speech starts before the reply is finished. The system prompt is fixed for the session and the history is append-only, so each turn reads the earlier ones from the prompt cache. The session also keeps its own clock (time spent in it, less the time it was paused), saved with the rest of its state.
- `tutor/other.py`: another provider in Claude's place (OpenAI, Gemini, Kimi, or anything that takes OpenAI-style chat-completions requests). The history stays in Claude's format; each request is translated on its way out, and the streamed reply is handed to the session as the same events and message shape Claude's library gives. What a provider wants handed back (reasoning while a reply's tool calls are going, a signature on a tool call) is kept beside the message and returned as it came.
- `tutor/kinds.py`: the instructions for the four other kinds of subject (language practice, interview practice, teach-back, rehearsal), each with its opening and closing note. They share the course's tracker and tools.
- `tutor/prompts.py`: the tutor's teaching and speaking instructions. Edit this to change how it teaches.
- `tutor/tools.py`: the tools Claude can call: `search_materials`, `read_pages`, `view_page` (one PDF page as printed, sent back inside the tool's result), `show_on_board`, `record_progress`, `keep_listening` (say nothing this turn: the session ends the turn without asking Claude again, and the learner's next words join its result), `log_answer` (the silent first-attempt count), `save_session_summary`, and with a study plan `complete_plan_task`, `get_plan` and `set_day_time` (one day, or a run of days with its own weekend time; it reports when every module's first pass and the whole plan finish, and names holidays in the run).
- `tutor/plan.py`: the study plan. Builds the ordered task list from `course.json`, packs it into days by each day's time budget, and re-packs from today whenever something is ticked off or a new day starts (`plan.json`).
- `tutor/today.py`: the day as the app runs it: the current step and its timer, the link into the course platform and exact instructions for each step, ticking steps off with the real time spent, the notes that tell the tutor what just happened, and which session belongs to today (`today.json`).
- `tutor/materials.py`: PDF/text extraction (a page with a table of figures is also kept laid out in columns), a page map from running headers and contents pages, and BM25 keyword search that counts a word's singular and plural as the same word.
- `tutor/reader.py`: the two things Claude is asked to read outside a session, each only on request: a scanned PDF's pages into text (a few pages a request, kept as they come back so nothing is paid for twice), and a course's contents page into a draft course map (structured output, with gaps left as gaps).
- `tutor/store.py`: JSON files under `data/subjects/<id>/` (progress, materials, session transcripts, course map and plan).
- `tutor/voice.py`: ElevenLabs text-to-speech proxy. Each sentence is one streamed request for raw 24 kHz samples (`pcm_24000`): the server passes each piece on as it comes, and the browser plays it through Web Audio straight away, so the tutor starts talking well before a sentence is finished. The browser asks for each sentence as soon as it's complete (up to 3 ahead of the one playing) and keeps the recent audio, so Repeat costs nothing; each request carries the sentences before it, for continuous intonation. It lists the account's voices for Settings (kept for 10 minutes) and falls back to `eleven_flash_v2_5` if the plan lacks the model. A sentence ElevenLabs can't voice (offline, busy) is skipped, with a note saying why: it is on the screen. A rejected key stops the voice until the page is reloaded; a rate limit pauses it for a moment, and credits run out are said plainly.
- `tutor/config.py`: the settings, checked as they are read. `tutor/log.py`: the server's log, readable lines in a terminal and one JSON entry per event on Cloud Run.
- `tutor/attachments.py`: files attached to a chat message, stored beside the session and turned into image, PDF or text blocks for each request. With `TUTOR_FILES_API=on`, images and PDFs are uploaded once through the Files API and named by id in each request; if that upload fails, or the stored copy later goes missing, they are sent inline instead.
- `tutor/cost.py`: token totals over every model run behind a reply, and the dollar estimate, from a price table to update when prices change.
- `tutor/board.py`: turns the tutor's board content (markdown plus drawing blocks) into HTML and SVG.
- `web/`: the browser app (Web Speech API for listening; for speaking, ElevenLabs' streamed audio played through Web Audio, or with no ElevenLabs key the browser's own speech synthesis). The day-runner endpoints it was built on (`/api/today…`) are still served and tested, for a future front end to use.

**Who can call it.** The app has no login of its own: locally it trusts this computer, hosted it sits behind Google's sign-in. It still refuses two things a web page elsewhere could try from your browser: a request that changes anything must carry the header the app's own page sends, and the local server answers only under its own address. The page is also served with a content security policy, and the whiteboard shows any HTML in the tutor's text as plain characters, keeps only ordinary web links, and loads no pictures from other sites.

## Tests

```powershell
.\.venv\Scripts\python tests\run_all.py              # all of them, a few minutes
.\.venv\Scripts\python tests\run_all.py plan today   # only these
```

Twenty-two programs, none of which calls Claude or ElevenLabs or reads `data/`: each works in a temporary folder with made-up keys, on made-up material (`tests/fixtures/course.json` is the course). `smoke_test` (storage, tracker rules, search, board), `backend_test` (the server's housekeeping), `mock_api_test` (the shape of what is sent to Claude), `recovery_test` (failed turns, restarts, reloads), `clock_test` (the session clock and Pause), `attach_test`, `cost_test`, `board_test`, `voice_test`, `plan_test`, `today_test`, `materials_test`, `reader_test` (tables, the page as printed, scanned PDFs, the course map panel), `listen_test` (the tutor staying quiet, words said before a reply was heard, earlier thinking left out), `coaching_test` (the answer count, estimates, runs of days, the first-pass date, answered choices), `book_test` (book courses: the steps a chapter and a part become, and the words the tabs and the tutor use), `discussion_test` (book clubs: the partner's prompt and tools, writing ideas saved, developed and exported, a course left as it was), `setup_test` (keys put in on the page: tried, saved, used at once, never sent back), `kinds_test` (the four other kinds of subject: their instructions, tools, notes and tracker), `subjects_test` (deleting a subject: moved aside, not erased), `other_test` (another provider in Claude's place, against a stand-in for one) and `startup_test`. Each can also be run by itself (`.\.venv\Scripts\python tests\plan_test.py`). The runner needs nothing installed beyond the app's own requirements, and `deploy.ps1` runs it before deploying. There is no CI.

`stress_api.py` hammers a running test server with double taps, simultaneous requests and bad input. `make_test_data.py <empty folder>` makes throwaway data for it and prints how to start the server on that data with `fake_claude.py` standing in for Claude.

## Ideas for later

- Local speech recognition (Whisper) so audio never leaves the machine.
- Reading the picture pages of a PDF that otherwise has text (today only a PDF with no text at all is offered to Claude to read).
- A form for the course map (units and modules as rows to fill in) beside the JSON editor.
