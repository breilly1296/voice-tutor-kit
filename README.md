# Voice Tutor

A spoken study tutor that runs on your own computer. You give it your study materials and talk to it; it tutors you through them the way a good human tutor would. It asks, you answer out loud, and it guides you with questions and hints instead of handing you answers. It keeps a topic tracker of what you've shown you can do, so each session picks up where the last one ended.

- **Talk naturally.** Hands-free mode keeps the mic open and sends your turn when you pause. The tutor replies by voice, sentence by sentence as it thinks.
- **Socratic by design.** It finds out what you think before teaching, gives the smallest hint that gets you moving, and won't do the next step of your problem for you. Concepts get taught; your problems get solved by you.
- **Your materials.** It searches your PDFs and notes for real practice problems and checks your answers against the official explanations, never reading the answer key out before you've answered.
- **A shared whiteboard.** Problems, answer choices, tables, working and drawings (T-accounts, journal entries, timelines, decision trees, charts) appear beside the conversation instead of being read aloud.
- **Honest progress.** Five statuses (Not started, In progress, Practised with support, Demonstrated, Retention confirmed). The app refuses "Demonstrated" unless you did it with no help, and "Retention confirmed" unless you'd demonstrated it in an earlier session.

This is a copy to run for yourself: on your own computer, with your own subjects and files, and your own accounts for the services it uses.

**On this page:** [What you can use it for](#what-you-can-use-it-for) · [What you need](#what-you-need) · [Set it up](#set-it-up) · [Your first session](#your-first-session) · [Another AI in Claude's place](#another-ai-in-claudes-place) · [If something goes wrong](#if-something-goes-wrong) · [Updating](#updating) · [Privacy](#privacy)

## What you can use it for

Each subject you create has a **Kind**, which decides how its sessions run.

| Kind | What a session is |
|---|---|
| **A course** | Tutoring from your materials: questions, hints, practice problems, and a topic tracker. Can follow a study plan that runs up to your exam date. |
| **A book club** | An open conversation about what you're reading, with no quizzing. Ideas for writing that come up are kept in a notebook. |
| **Language practice** | A conversation in the language you're learning, at your level, with one or two corrections after your turn. |
| **Interview practice** | The tutor asks a question, hears your whole answer, follows up, then tells you what worked and what to change. You answer again. |
| **Teach-back** | You explain a topic to a curious beginner who asks why, asks for examples, and checks what you say against your materials. |
| **Rehearsal** | You give your talk without interruption. Then you hear how long it ran and what an audience would take away, and it can ask the questions they would. |

A course is the one the app was built around and has had the most use. The last four are newer and have had less: [Using Voice Tutor](docs/using-it.md#other-kinds-of-subject) says what to expect from each.

## What you need

- **A Windows PC or a Mac** with a microphone.
- **Chrome or Edge.** They turn your speech into text on the computer itself, so your voice doesn't leave it. In other browsers you can type to the tutor.
- **An account with an AI provider**, for the tutor itself. The app was built and tested on **Claude**, and that is the one these steps walk through. ChatGPT (OpenAI), Gemini (Google), Kimi (Moonshot) and other providers can be used in its place: see [Another AI in Claude's place](#another-ai-in-claudes-place).
- **Nothing for the voice, unless you want a better one.** The tutor speaks in one of your browser's free voices, which need no account. They sound more like a machine. An optional **ElevenLabs account** adds a natural one.

What it costs:

| | You pay | Roughly |
|---|---|---|
| The app | Nothing | Free, and yours to change |
| The tutor (Claude) | Anthropic, for what you use | A few dollars for an hour-long session with the default model. The app shows a running estimate in its top right corner. |
| A natural voice (optional) | ElevenLabs | About $0.90 an hour beyond what your ElevenLabs plan includes |

For Claude you need **a Claude account for developers** (the "Claude Console") with some credit on it. A Claude.ai subscription by itself is not this, though the Max, Ultra and Team plans include monthly credit you can [claim for it](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers).

## Set it up

About fifteen minutes, once.

### 1. Install Python

Python is the free language the app is written in.

- Go to [python.org/downloads](https://www.python.org/downloads/) and download the installer for your computer.
- **Windows:** run it, and on its first screen tick **Add python.exe to PATH** before pressing **Install Now**.
- **Mac:** open the downloaded file and click through the installer.

### 2. Download Voice Tutor

- On this page on GitHub, press the green **Code** button, then **Download ZIP**.
- Unzip it (Windows: right-click the ZIP › **Extract All**; Mac: double-click it).
- Move the folder somewhere it can stay, such as your Documents folder. Your subjects and progress will be kept inside it.

### 3. Start it

**Windows:** open the folder and double-click **Start Voice Tutor** (its full name is `Start Voice Tutor.bat`).

- The first time, Windows may show a blue box, "Windows protected your PC". Click **More info**, then **Run anyway**.

**Mac:** open the folder and double-click **Start Voice Tutor.command**.

- The first time, macOS will probably refuse because the file was downloaded. Open **System Settings › Privacy & Security**, scroll down to the message about "Start Voice Tutor.command", click **Open Anyway**, and double-click the file again.
- If that doesn't work: open the **Terminal** app, type `bash ` (with a space after it), drag the file into the Terminal window, and press Return.

A window with text opens. The first start sets the app up, which takes a minute or two; after that it starts in seconds. Then your browser opens with the app.

> **Keep the text window open while you use the tutor, and close it to stop.**

If the browser that opens isn't Chrome or Edge, copy the address (`http://127.0.0.1:8765`) into one of them.

### 4. Give it your Claude key

The app opens on a **Welcome** screen with two boxes: one for the tutor's AI, which it needs, and one for a voice, which is optional. A key is a long password that lets the app use your account.

1. Go to [platform.claude.com](https://platform.claude.com/) and create an account (or sign in).
2. Add credit: open [Billing](https://platform.claude.com/spending/billing) and buy a small amount to start with.
3. Open [API keys](https://platform.claude.com/keys/api-keys) and press **Create key**. If it first offers other ways to connect, choose **Somewhere else**. Give the key any name.
4. Copy the key (it starts with `sk-ant-` and is shown only once) and paste it into the first box on the Welcome screen.

Using ChatGPT, Gemini, Kimi or another provider instead? Pick it in that first box and follow [Another AI in Claude's place](#another-ai-in-claudes-place).

### 5. Optional: give it a more natural voice

Leave the second box empty and the tutor speaks in a free voice that comes with your browser. You can pick among them in **Settings › Voice**, and add an ElevenLabs voice any time later:

1. Create an account at [elevenlabs.io](https://elevenlabs.io/).
2. Under **Developers › API keys**, create a key with access to **Text to Speech** and **Voices (read)**.
3. Paste it into the second box.

### 6. Save

Press **Check and save**. The app tries each key and tells you if one is wrong. They are saved on your computer only, and **Settings › API keys** changes them later.

## Your first session

1. Press **New subject**. Give it a name, pick its **Kind** (a course, unless you want one of the [others](#what-you-can-use-it-for)), and write a line about what you're studying. The tutor reads that line.
2. On the **Materials** tab, add your PDFs, text or notes. A big PDF takes a minute.
3. On the **Session** tab, press **Start session**. Allow the microphone when the browser asks, and talk. The first time, the browser downloads a speech pack, which takes a moment.
4. Press **End session** when you're done: the tutor records your progress and where to pick up next time.

To use it again another day, double-click **Start Voice Tutor** again.

A subject you no longer want: **Materials** tab, **Delete subject…**. It asks first, and it moves the subject into a `deleted` folder inside the `data` folder rather than erasing it, so a mistake can be undone.

There is much more: study plans, scanned PDFs, attaching screenshots and files, the topic tracker, a command line. See [Using Voice Tutor](docs/using-it.md).

## Another AI in Claude's place

If you already pay for another provider's API, the first box on the Welcome screen (**The tutor's AI**) lets you pick it instead of Claude:

- **ChatGPT (OpenAI)**
- **Gemini (Google)**
- **Kimi (Moonshot)**
- **Another provider:** anything that takes OpenAI-style requests, including a model running on your own computer with Ollama or LM Studio.

Pick it, follow the link shown to create a key on that provider's site, paste the key, and press **Check and save**. The model box is filled in with the one that provider starts people on; if your account doesn't have it, the app says so and lists the ones it does.

What to expect:

- **How well it teaches depends on the model.** The tutor's instructions were written and tested with Claude. Use the provider's strongest model; small or local models may ignore the "don't give the answer away" rules or stumble over the whiteboard and the tracker.
- **Two things only Claude does:** reading a scanned PDF (pictures of pages) into text, and looking at a PDF page as printed. Everything else works the same.
- **No dollar estimate.** The corner of the screen counts tokens but not cost; the provider's own site shows what you've spent.
- **Not tried against the real services.** This part was tested against a stand-in that speaks the same format, not with real OpenAI, Gemini or Kimi accounts. If a provider refuses something, the message on screen and the server window say what; please report it.

You can change provider later under **Settings › API keys**; a key you've put in for one stays saved when you move to another.

## If something goes wrong

| What you see | What to do |
|---|---|
| "Voice Tutor needs Python" in the text window | Install Python (step 1), then start it again. On Windows, if it is installed and this still shows, run the installer again, choose **Modify**, and tick **Add Python to environment variables**. |
| "What the app needs couldn't be installed" | The first start downloads a few things: check the internet connection and start it again. |
| The Welcome screen says Claude didn't accept the key | Copy the key again, all of it. If you've lost it, create a new one: the Console shows each key only once. |
| "Your Claude account has no credit left" | Add credit under [Billing](https://platform.claude.com/spending/billing) and try again. |
| Another provider "has no model called…" | Pick one from the list the model box now offers (your account's own models), and save again. |
| "This session has grown longer than … can take in" (another provider) | End the session and start a new one: the tutor picks up from its notes. Claude sessions tidy themselves up and don't hit this. |
| The mic doesn't hear you | Use Chrome or Edge, and allow the microphone for the page (the icon at the left of the address bar). |
| The mic turns your words into nonsense in a language subject | Its mic listens for the language you're learning, so English arrives garbled: type it instead. |
| No voice | Click once anywhere on the page (a browser plays sound only after a click), and check the computer's volume. In **Settings**, try another voice and press **Test voice**. |
| The text window closes at once, or says the port is in use | Voice Tutor may already be running in another window: close that one first. |

Anything else that stops the app is explained in the text window, in plain words.

## Updating

Download the ZIP again and unzip it. Then move two things from your old folder into the new one:

- the **`data`** folder: your subjects and progress;
- the **`.env`** file: your keys. On a Mac it is hidden: press Cmd+Shift+. in Finder to show it. If you skip it, the app just asks for your keys again.

## Privacy

In short: your files and progress stay on your computer, your voice stays on it in Chrome and Edge, and the words of each conversation go to the AI provider you chose.

**What stays on this computer**

- Your materials, progress and transcripts, in the `data` folder.
- Your keys, in the `.env` file.

**What goes to the Claude API**

- Each turn: the conversation, the tutor's instructions (the system prompt, which includes the subject's topic tracker and a map of your materials), and any pages the tutor reads.
- Attachments travel inside each request, and nothing is left in your Claude workspace's file storage.
- A scanned PDF's pages, only when you press **Read it with Claude** (or use `--read-scans`).
- A course map draft: what you pasted, or the contents page and page headers of the material you chose.
- With another provider in Claude's place, all of that goes to that provider instead, under its terms. Check what it does with what you send: these notes cover only Anthropic and ElevenLabs.

One setting changes the second point. With `TUTOR_FILES_API=on`, images and PDFs you attach are instead uploaded to your Claude workspace's file storage under a neutral name, so later replies can refer to them. The app deletes them when the session ends, and each expires by itself after 30 days if the session is never closed. Meanwhile anyone with an API key for that workspace could use them, and the Files API is outside zero data retention.

**Your voice**

- Chrome and Edge recognise your speech on the device, so the audio stays on it.
- A browser that can't do that (Safari, an older Chrome) leaves the mic off unless you allow its online speech service in Settings. Your audio then goes to Google, Microsoft or Apple under that browser's own terms, which don't promise what the API terms below do.

**The tutor's voice**

- With no ElevenLabs key, the tutor speaks in a free voice made on this computer, and its words go nowhere.
- Settings also lists the browser's online voices (marked "online"). Pick one of those and the tutor's words are sent to the browser's maker (Google for Chrome, Microsoft for Edge) to be spoken.
- With an ElevenLabs key, the text of the tutor's replies is sent to ElevenLabs to be spoken, a sentence at a time with the few sentences before it. ElevenLabs keeps a history of what it generates.

**Model training**, per each provider's terms as of December 2026

- **Anthropic** doesn't use what is sent through the Claude API to train models without the organization's express permission. Content its safety systems flag can be kept for up to two years, and a zero data retention arrangement can be asked of Anthropic.
- **ElevenLabs**, on plans below Enterprise, may use what is sent to it to train its models unless you opt out (in ElevenLabs: your profile › Terms and privacy › Data use). The opt-out covers only what is sent afterwards.
- **The browser's online speech service**, when you allow it, is the other path these terms don't cover.

## More

- [Using Voice Tutor](docs/using-it.md): everything the app does.
- [Settings, keys and costs](docs/settings.md): a cheaper or faster model, where data is kept, what a session costs.
- [Hosting on Google Cloud](docs/hosting-google-cloud.md) (advanced): run your copy as a private website, to use it from a phone.
- [How it works](docs/how-it-works.md): the code and its tests.

Shared under the [MIT license](LICENSE): use it and change it as you like, with no warranty.
