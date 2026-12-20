# Settings, keys and costs

[← Back to the start page](../README.md)

The app's settings live in a file called `.env` in the app's folder. It is plain text: open it with Notepad (Windows) or TextEdit (Mac). The app makes the file itself when you first put a key in; `.env.example`, next to it, lists every setting with an explanation, ready to copy from. A changed setting counts from the next time the app is started. (On a Mac, a file whose name starts with a dot is hidden: press Cmd+Shift+. in Finder to show it.)

## Keys

The app asks for its two keys the first time it opens, tries them, and writes them to `.env`. **Settings › API keys** changes them later. You can also write them into `.env` yourself:

```
ANTHROPIC_API_KEY=sk-ant-...
ELEVENLABS_API_KEY=...
```

**Claude.** Create a key in the [Claude Console](https://platform.claude.com/keys/api-keys). Usage is billed to that Console account's credit ([Billing](https://platform.claude.com/spending/billing)).

- A personal key or a **service account key** both work. A service account key (created by an organization admin) acts as a service account instead of as you, so it keeps working if your user is removed from the organization, and its usage shows up under that service account.
- If the key is scoped to the whole organization rather than one workspace, also set `ANTHROPIC_WORKSPACE_ID=wrkspc_...` (the workspace ID is on the Console's Workspaces page).
- Instead of a key, you can sign in with Anthropic's CLI: `ant auth login`. The app then needs no `ANTHROPIC_API_KEY`.
- Keep the key in `.env` rather than in a system-wide environment variable, which other tools would also pick up.

**Another provider in Claude's place.** Settings › API keys also takes a key for OpenAI, Gemini or Kimi, or the web address, key and model of any provider (or local model server) that takes OpenAI-style chat-completions requests. By hand, in `.env`:

```
TUTOR_PROVIDER=openai          # claude (the default), openai, gemini, kimi, or other
TUTOR_OTHER_API_KEY=...
TUTOR_OTHER_MODEL=...          # left out: the model that provider's quickstart uses
TUTOR_OTHER_BASE_URL=...       # only for "other": the address, ending in /v1 (http://localhost:11434/v1 for Ollama)
```

The conversation, the tools, the whiteboard, the tracker and the plan all work the same. What doesn't carry over: Claude's prompt cache settings and long-session housekeeping (`TUTOR_EFFORT`, `TUTOR_SPEED`, `TUTOR_CACHE_TTL`, `TUTOR_COMPACTION`, `TUTOR_EARLIER_THINKING`, `TUTOR_FALLBACKS`, `TUTOR_FILES_API` and `TUTOR_MAX_TOKENS` are Claude's), reading scanned PDFs, a PDF page seen as printed (an attached PDF is sent as its text), and the dollar estimate. A very long session can outgrow the model: the app says so, and a new session picks up from the tutor's notes. `TUTOR_OTHER_MAX_TOKENS` caps one reply (left out, the provider's own limit applies). This path was tested against a stand-in for such a provider, not against the real services.

**Voice.** With no voice key, the tutor speaks in a free voice: one of those your browser has for reading text aloud. Settings lists them under "Free". The ones made on your computer are used unless you pick another; the ones marked "online" are made by the browser's maker (Google for Chrome, Microsoft for Edge), usually sound better, and are sent the tutor's words. They cost nothing either way.

**A more natural voice (ElevenLabs, optional).** Create an API key at elevenlabs.io (Developers → API keys) with access to Text to Speech and Voices (read). Settings lists your account's voices (ElevenLabs' own and any you've added in their Voice Library). Each sentence is one streamed request to `eleven_v4_turbo`, with the sentences before it sent along so the tone carries on; it is billed by characters, $0.04 per 1,000 beyond what the plan includes, so an hour of tutoring (about 23,000 characters of the tutor talking) costs about $0.90. The key stays in the app on your computer; the browser only receives audio.

## Every setting

A value the app can't use (a misspelt `TUTOR_EFFORT`, a port that isn't a number) stops the server when it starts, with a message naming the setting and what it accepts.

| Variable | Default | Meaning |
|---|---|---|
| `TUTOR_PROVIDER` | `claude` | Who answers: `claude`, `openai`, `gemini`, `kimi`, or `other` (see Keys, above). Normally set on the page |
| `TUTOR_OTHER_API_KEY`, `TUTOR_OTHER_MODEL`, `TUTOR_OTHER_BASE_URL` | | The other provider's key, model and (for `other`) web address |
| `TUTOR_OTHER_MAX_TOKENS` | the provider's own | The most one reply may run to on another provider |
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
| `ELEVENLABS_API_KEY` | (unset) | A natural voice for the tutor, from ElevenLabs; without it the tutor speaks in one of the browser's free voices |
| `ELEVENLABS_MODEL` | `eleven_v4_turbo` | ElevenLabs voice model; `eleven_v4` is the most expressive, at twice the price. A model the plan lacks falls back to `eleven_flash_v2_5` |
| `ELEVENLABS_VOICE` | (the first) | The voice used until one is picked in Settings: a voice ID from your ElevenLabs voices |
| `TUTOR_DATA_DIR` | `./data` | Where subjects, materials, progress and transcripts are kept |
| `TUTOR_PORT` | `8765` | Local port |
| `TUTOR_DAY_START_HOUR` | `4` | The hour a new study day starts; `0` for midnight |
| `TUTOR_IDLE_CLOSE_HOURS` | `6` | A session untouched this long is closed and its summary saved; `0` to never close one |
| `TUTOR_ALLOWED_HOSTS` | (unset) | Extra names the local app may be opened under, comma-separated |
| `TUTOR_HOST` | `127.0.0.1` | The address the server listens on. The app has no login, so anything other than this computer is refused at startup unless it runs on Cloud Run (behind Google's sign-in) or `TUTOR_OPEN_NETWORK=yes` |
| `TUTOR_OPEN_NETWORK` | `no` | `yes` lets the server listen beyond this computer anyway: anyone who can reach it can use the tutor and read your data |

## What a session costs

The top right of the page shows the session's tokens and a dollar estimate ("412k in · 9k out · about $0.38"); hover over it, or tap it, for the breakdown. A narrow screen (a phone) shows only the dollars. The estimate uses Anthropic's list prices and counts every model run behind a reply, including the pass that summarises a very long session and a fallback model's turn. The Claude Console shows what was actually billed.

Most of what is sent each reply is the conversation so far, and Claude keeps that cached: reading it back costs a twentieth of the normal input price, while caching it afresh costs more than sending it plainly. `TUTOR_CACHE_TTL` sets how long the cache lasts after each reply:

- `1h` (the default): each new piece is cached at twice the input price, and the cache survives up to an hour of working in your course platform between tutor turns.
- `5m`: each new piece is cached at 1.25 times the input price, but after a pause of more than five minutes the whole conversation is cached again from the start, and that reply starts more slowly.

To see which suits how you study, compare the hover text after a typical session under each setting: a large "newly cached" figure next to a small "read back from its cache" one means the cache kept lapsing.

The tutor's reasoning behind each reply used to be sent back with every later request, and in a long session it was over a third of what was read back from the cache each time. `TUTOR_EARLIER_THINKING=drop` (the default) has the API leave it out: only the reply being worked on keeps its own reasoning, across its tool calls. Replaying a real 85-minute session both ways put its cache cost at about $3.00 instead of $4.20, with no extra cache writes: the part read back stays the same from one request to the next. What the tutor said, showed and recorded is all still there; what it no longer has is its private working from earlier turns, which is why the answer count lives in the app rather than in its head.
