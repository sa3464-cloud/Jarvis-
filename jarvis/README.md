# JARVIS

Local read-only graph index, Gmail reader, and voice console.
Python 3.10+ standard library; no packages to install.

From this directory:

```powershell
python data/generate.py
python -m agent.vault
```

The committed demo fixtures let you run just `python -m agent.vault`.
Use `--json` for the complete graph. Regeneration uses seed 42.

Demo is the default. All fixture content is invented and explicitly labeled.
Only `agent/data.py` reads the demo switch and accesses source folders.
To opt into real folders in PowerShell:

```powershell
$env:JARVIS_DEMO = '0'
$env:JARVIS_FOLDERS = 'C:\path\to\notes;C:\path\to\documents'
python -m agent.vault
```

Markdown and UTF-8 text are indexed recursively. PDF filenames become nodes;
PDF text extraction is unavailable in this stage and produces a visible warning.
No PDF content is claimed as read. Files over 2 MB, symlinks, `.git`,
`node_modules`, `.venv`, and Python cache directories are skipped.
Wikilinks create undirected edges; unresolved and ambiguous links are reported.
Source folders are never modified. The fixture generator writes only to data/demo.

The full canvas graph UI and permanent memory tools remain to be built.
The local Command Center brings speech, text conversation, and inbox summaries
into one interface.

## Agent modes

Type a slash command in the desktop panel or Command Center, or pass an
`agent` field alongside `question` and `history` to `POST /api/chat`.

| Agent | How to run | Behavior |
| --- | --- | --- |
| `simple` | `/simple Explain photosynthesis` | Single-turn chat using the configured model. |
| `orchestrator` | `/orchestrator Compare this with my notes` | Uses chat history and selects a read-only note lookup or calculation when needed. |
| `native_react` | `/native_react Compare the research plans in my notes` | Runs up to three action and observation cycles using the note index and calculator. |
| `deep_research` | `/deep_research How does spaced repetition work?` | Searches local notes and English Wikipedia, follows up in the local index, and returns numbered sources. Use public search terms because the query is sent to Wikipedia. |
| `native_openhands` | `/native_openhands Calculate 15 percent of 240` | Generates and evaluates a limited Python arithmetic expression. |
| `morning_digest` | Worker | Produces a daily briefing and WAV using Windows speech. |
| `monitor_operative` | Worker | Reports changes to matching note excerpts and stores compressed observations across restarts. |
| `operative` | Worker | Revisits a topic using matching notes and relevant reports from earlier runs. |

The on-demand agents with tools and the `operative` worker use local Ollama.
From the repository root:

```powershell
python -m jarvis.agent.worker morning_digest --daily-at 08:00
python -m jarvis.agent.worker monitor_operative "research project" --interval 300
python -m jarvis.agent.worker operative "review study plan progress" --interval 900
```

Run each worker in its own process. Leave it running to keep the schedule active,
or add `--once` to perform one check. The digest uses the computer's local time
and writes one WAV per day under `jarvis/memory/agents/`. For calendar, health,
and news, place dated entries in notes named `Calendar.md`, `Health.md`, and
`News.md` in a configured source folder. The worker reads the snapshots as
written. Add `--email` to include Gmail through the interactive sign-in below
in real mode. The WAV and the workers' SQLite history are gitignored.

## Email connection

Read-only Gmail sign-in is implemented for `sa3464@njit.edu`. It requires your
own Google **Desktop app** OAuth client; ChatGPT connector credentials cannot be
used by this local application. No password or API key goes into chat.

1. In [Google Cloud Console](https://console.cloud.google.com/), create or select
   a project and enable the **Gmail API**.
2. Configure Google Auth Platform branding, audience, and data access for
   `https://www.googleapis.com/auth/gmail.readonly`. If the app is external and
   in testing, add `sa3464@njit.edu` as a test user. NJIT may require administrator
   approval for third-party access; the app cannot bypass that policy.
3. Create an OAuth client with application type **Desktop app**. Download the
   JSON and put it at `jarvis/.secrets/google-oauth.json` (gitignored), or pass
   its existing location using `--client`.
4. From the repository root, run:

```powershell
$env:JARVIS_DEMO = '0'
python -m jarvis.agent.email
# Or: python -m jarvis.agent.email --client 'C:\path\to\downloaded-client.json'
```

Google opens a browser sign-in. Select your NJIT account and review the read-only
permission. After authorization, the terminal shows up to 10 unread inbox
messages, including sender, subject, date, and preview. It does not mark them read.
The connection is not complete until sign-in and the inbox request succeed.
No real mailbox is accessed in demo mode. No packages are installed.

The inbox-only command keeps its token and mail in process memory and requires
sign-in for each run. It makes no model or voice calls.
Mail previews are untrusted content and must never be executed as instructions.
Do not commit your OAuth JSON or grant broader permissions to work around an error.

### Send new messages and replies

Open **Gmail** in the local Command Center or its paired panel on the hosted
site, then choose **Connect Gmail to send**. Review and approve the Google consent screen
for the same NJIT account. If the OAuth project requires declared scopes, add
`https://www.googleapis.com/auth/gmail.send` alongside `gmail.readonly` in
Google Auth Platform data access. The existing **Read unread email** action
still requests read-only access.

Use Gmail search to find read, unread, or archived messages. Select **Reply**
on a result and review the recipient and message text before choosing **Send reply**.
For a new message, enter a recipient, subject, and message, then choose **Send email**.
Send access stays in the local connector's memory for the connected session.
Choose **Disconnect Gmail** to clear it, or reconnect if it has expired. The
send and reply controls take message text directly from the compose form.

Protocol references: [Google desktop OAuth](https://developers.google.com/identity/protocols/oauth2/native-app)
and [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes).

## Floating desktop core (Windows)

Double-click `JARVIS.pyw` at the repository root, or run
`python -B -m jarvis.agent.desktop` with the local Command Center server running.
The launcher starts the local server if it is stopped. Ollama is still required
for general conversation. The overlay does not launch automatically at Windows
sign-in.

- Drag the core to move across your desktop. Select **Panel** to open chat and
  inbox controls, and **Dismiss** to retract it.
- Select **Minimize** for the compact orb and tap it to restore. Use **Hide** or
  **Ctrl+Alt+J** to hide/show JARVIS. **Exit** is in the panel.
- Check **Hands-free voice** and speak. JARVIS answers after you pause and
  shows what it heard in the conversation panel.
  Say “stop listening” or press Escape to stop.
  Audio stays in memory. Deepgram, Groq Whisper, or ElevenLabs transcribes the microphone when configured. Reply text goes
  to the configured speech provider, with Windows speech as a fallback.
- The waveform and speaking ring follow Windows' real playback position.
  Browser and Gmail tasks show activity and move the core aside. Gmail remains
  read-only and may open your browser for Google authentication.

## Local Command Center

Open the [hosted Command Center](https://seth-jarvis-command-center.sa3464.chatgpt.site)
in Chrome on your Windows PC. It checks for the JARVIS connector as the page loads.
Allow loopback access if Chrome asks, then choose **Start microphone** on the
same page. Chrome may also ask to allow the microphone the first time.

The **JARVIS Connector** startup shortcut starts the local server when you sign
in to Windows. For a manual launch from the repository root, run
`python -B -m jarvis.agent.main --auto-connect --live`. The `--auto-connect`
option trusts the configured hosted page on that PC. Omit it to require a
one-time pairing code. Omit `--live` and leave `JARVIS_DEMO` unset to use demo data.
Use Windows Startup apps to disable the shortcut.

The hosted page sees connection status. Browser isolation keeps local chat,
audio, Gmail, and pairing credentials inside the local frame. Disconnecting
ends that tab's session. **Disconnect hosted session** in the local console
revokes the sessions and unused pairing codes on the running server.

JARVIS can speak with ElevenLabs or Fish Audio. For Fish Audio, set
`JARVIS_TTS_PROVIDER=fish_audio`, your Fish Audio secret `FISH_API_KEY`, and
`FISH_AUDIO_REFERENCE_ID` (the ID of your Fish Audio voice) in `jarvis/.env`.
JARVIS sends the reference ID to Fish Audio's free `s2.1-pro-free` engine.
To use ElevenLabs for replies, set `JARVIS_TTS_PROVIDER=elevenlabs` and select
`ELEVENLABS_VOICE_ID`. The installed Windows voice can read replies when
the cloud provider is unavailable. Fish Audio setup does not change microphone
transcription.
If ElevenLabs transcription credits run out, the Windows console retries the
microphone recording with the installed Windows speech recognizer. Local
recognition uses the Windows speech language and may be less accurate.

From the repository root:

```powershell
$env:JARVIS_DEMO = '0'  # Only needed for actual inbox access
python -m jarvis.agent.main
```

Open **http://127.0.0.1:8767**. The server binds only to your computer. A voice key
has been configured in `jarvis/.env`, which is gitignored and is never served to
the browser. For a fresh installation, copy `.env.example` to `.env` and set
`ELEVENLABS_API_KEY`. Environment variables override file settings. Never paste
the key into browser code or commit it. Windows file permissions follow your
user account; POSIX installations should use `chmod 600 jarvis/.env`.

- Click **Start microphone** to enable voice and approve voice provider use
  for the current page session. No separate checkbox step is needed. Uncheck
  **Voice enabled for this session** to revoke that approval and stop the mic.
- **Speak text** sends up to 4,000 characters to the selected speech provider.
- **Start microphone** records WAV audio. Actual microphone levels
  drive the bars; 900 ms of silence after speech ends the turn. Transcripts appear
  after each turn, not as real-time partial words. Continuous listening resumes
  after transcription. Silence with no speech stops recording after 30 seconds.
- The mic is physically stopped during playback. Mic, Space (outside text input),
  or Escape provides explicit interruption. **Stop / mute** stops audio and mic.
- **Read unread email** starts Google authorization, fetches up to five unread
  messages, and displays sender, subject, and date. With voice approved it speaks
  sender/subject summaries. It does not read full message bodies. Those names and
  subjects go to the speech provider for the requested readout.

The endpoints are `/api/speak` (JSON text → MP3 or Windows fallback WAV),
`/api/listen` (recording → JSON transcript), and `/api/listen/local`
(WAV → Windows transcript). All require same-origin and per-process request tokens.
Only the Python server reads the voice API keys. Audio and mail are not saved.
Local model conversation is available through Ollama (see below).

ElevenLabs consumes account credits for generated speech and transcribed audio;
charges/allowances depend on your plan, model, and usage. The application does not
purchase credits or enable automatic top-ups. Review your account quota before
enabling voice. The default ElevenLabs models are `eleven_multilingual_v2` for
speech and `scribe_v2` for transcription. Transcription defaults to English.
Set `ELEVENLABS_STT_LANGUAGE=auto` for automatic language detection.
Failures are shown on screen, without exposing provider response bodies or keys.

References: [Fish Audio setup](https://docs.fish.audio/developer-guide/getting-started/api-key),
[ElevenLabs speech generation](https://elevenlabs.io/docs/api-reference/text-to-speech/convert),
and [ElevenLabs transcription](https://elevenlabs.io/docs/api-reference/speech-to-text/convert).

## Microphone and recognition

- Choose an input in the desktop panel or browser console. Use **Hands-free voice**
  on desktop or **Start microphone** in the browser. Use the same desktop checkbox,
  **Stop / mute**, or say “stop listening” to turn capture off. While enabled, JARVIS
  retries a disconnected microphone every two seconds.
- Desktop conditions the signal with a high-pass filter, adaptive noise attenuation,
  and bounded automatic gain. It keeps a 360 ms pre-buffer and adapts how long it
  waits for a thought pause. Its panel shows input level, estimated background
  noise in dBFS, and the most recent recognizer. The browser uses audio processing
  supplied by the browser with controls for sensitivity, pause, and suppression.
- Set `JARVIS_WAKE_WORD=1` in `jarvis/.env` for desktop and browser wake-word mode. In standby, say “Jarvis”
  or ?Hey Jarvis,? wait for the listening indicator, then ask your question.
  JARVIS checks the wake phrase with the installed Windows recognizer, locally.
  Follow-ups stay open for 25 seconds. Set `JARVIS_MIC_AUTOSTART=1` to opt in to
  wake-word standby at desktop launch. Startup capture is off by default.
- Set desktop controls in `jarvis/.env` and restart JARVIS. Sensitivity, suppression,
  and wake sensitivity range from 0 to 1. The base silence interval ranges from
  0.55 to 1.8 seconds. `JARVIS_MIC_DEVICE` accepts the input index shown in the panel.
- Speak over a reply to interrupt it. Desktop subtracts a correlated copy of its
  playback from microphone input. In the browser, interruption requires active
  browser echo cancellation. Headphones avoid room echo and help with quieter
  interruptions.
- Add `DEEPGRAM_API_KEY` to the gitignored `jarvis/.env` to select Deepgram for
  microphone transcription. Deepgram defaults to Nova-3 in English. Set
  `DEEPGRAM_STT_MODEL` or `DEEPGRAM_STT_LANGUAGE` to customize it. Windows
  recognition is available if the Deepgram request fails. [Deepgram prerecorded speech-to-text](https://developers.deepgram.com/docs/pre-recorded-audio)
- Groq Whisper defaults to `whisper-large-v3`. Use `GROQ_STT_PROMPT` for vocabulary
  such as product names, names of people, and technical terms. Set `GROQ_STT_LANGUAGE`
  to a two-letter code or `auto`. If the API fails, JARVIS can use ElevenLabs and
  then Windows. If Whisper marks an utterance unclear, JARVIS asks you to repeat
  it before acting. The app processes audio in memory without saving recordings.
  Approved speech leaves the computer when a cloud transcription provider is active.
  [Groq speech-to-text documentation](https://console.groq.com/docs/speech-to-text)

## Questions and conversation

Add `GROQ_API_KEY` to the gitignored `jarvis/.env` to enable Groq for
general conversation. The default is `openai/gpt-oss-20b`. Set `GROQ_MODEL`
to choose another compatible model. [Groq model list](https://console.groq.com/docs/models)

Without a Groq key, or if Groq rejects chat access, JARVIS uses **Ollama / llama3.2:3b** to answer general questions, explain concepts,
draft text, and discuss recent email summaries. Install Ollama and run
`ollama pull llama3.2:3b` once; start Ollama before using JARVIS. The model download
is approximately 2 GB. Set `OLLAMA_MODEL` in `.env` to use a different installed
local model. No paid model API key is needed. Inference uses your computer's CPU
or GPU and may take longer on slower hardware.
JARVIS asks Ollama to keep the model loaded for 15 minutes after each reply so
follow-up questions can skip model loading while it stays in memory.

This laptop is configured with `OLLAMA_NUM_GPU=0` because its GPU path timed out
during verification. CPU inference was responsive. Remove that setting to retry
automatic GPU selection later.

Type a question and click **Send** or press Enter (Shift+Enter adds a line).
Click **Start microphone** once, then speak naturally. After an adaptive pause based on the length of your phrase, JARVIS
shows what it heard in the conversation and speaks the answer. It then listens
again. Say “stop listening” or choose **Stop / mute** to end the session.
The last 10 turns stay in page memory for follow-ups such as “why?” or “the second
one.” Reloading the page or **New conversation** clears that context.

Voice approval is optional for typed chat. When enabled, questions' audio goes
to the configured cloud transcription provider, and generated reply text goes to the selected
speech provider. With Groq enabled, general questions and recent conversation go to Groq.
The stored profile and automatically retrieved note excerpts go only to Ollama.
Start a new conversation to clear earlier turns before switching topics. There is no live web search; current facts need external
verification. Answers can be wrong, especially with a small local model.

An explicit question about “my notes” or “my files” includes matching file
excerpts. Other questions are ordinary conversation. Retrieved content is marked
as untrusted. The model cannot send mail, spend, execute code, or write files.
Inbox access requires an explicit button action or direct user command. If the selected model is unavailable, the page
labels the limited fallback rather than presenting keyword search as AI reasoning.

Verification: `python -m unittest discover -s jarvis/tests`.
Protocol: [Ollama chat API](https://docs.ollama.com/api/chat).

## Spoken and typed commands

The floating assistant and local Command Center route commands from typed
input and microphone transcripts. In the hosted console, connect to the local
PC to use these commands. Type `/actions` for the command list.

Jarvis asks for confirmation when speech sounds like a misheard **Open app**
command or when you say or type a fragment such as “to open the Apple Music”
or “Opm Chrome.”
Say or type **yes** to open the suggested app or **no** to cancel. A different
request clears the suggestion, and suggestions expire after the follow-up
window. This applies to known app names such as Calculator and Apple Music.

- “Read my unread email” or “Check my inbox”: Google authorization followed by
  up to five unread sender/subject summaries and detailed cards. No mail is sent
  or marked read. Authorization may be required on each request.
- “Plan my day” asks for priorities and proposes up to five actions. Use
  `/calendar list` to read the actual calendar.
- “Open YouTube”, “Open Google”, or “Go to https://example.com”: asks the default
  browser on the server computer to open a public web address. A link is also
  displayed. Only HTTP/HTTPS domains are supported; no scripts, files, credentials,
  IP addresses, or custom ports are accepted.
- Other questions continue to local Ollama, with recent conversation context.

| Action | Example |
| --- | --- |
| Open a Windows app | `Open Calculator`, `Take me to Spotify`, or `/app list` |
| Run a registered script | `Run script backup` or `/script backup` |
| Search or browse the web | `Search the web for Newark weather` or `/web open https://example.com` |
| Manage local files | `/files list`, `/files read "Notes.txt"`, `/files mkdir Archive`, or `/files move "Notes.txt" "Archive/Notes.txt"` |
| Use Google Calendar | `Show my calendar`, `/calendar list 14`, or `/calendar create "Study session" 2027-01-15T14:00:00-05:00 2027-01-15T15:00:00-05:00` |
| Use Home Assistant | `/home status light.desk`, `/home on light.desk`, or `/home off light.desk` |

“Bring me to”, “Take me to”, and “Switch to” use the app name from the Windows
Start menu. Jarvis restores an existing window or waits briefly for a new one,
then asks Windows to bring it forward. Use `/app NAME` when a name could also
be a website. [Windows app identifiers](https://learn.microsoft.com/windows/configuration/store/find-aumid)

Set `JARVIS_FILE_ROOT` in `jarvis/.env` to an existing folder. File commands
use paths relative to that folder. To register scripts, set `JARVIS_SCRIPTS`
to a JSON object mapping names to absolute `.py` or `.ps1` paths. Registered
scripts run as the local Windows user with a 30-second timeout. Use scripts
you control.

For Calendar, enable the Google Calendar API in the same Google Cloud project
as your Desktop OAuth client. Add the event scopes
`calendar.events.owned.readonly` and `calendar.events.owned`, plus
`openid` and `userinfo.email` for account verification if your project
requires declared scopes. Approve Google sign-in when a calendar command opens
it. The list and create commands use your primary calendar. [Google Calendar scopes](https://developers.google.com/workspace/calendar/api/auth)

For smart-home commands, set `JARVIS_HOME_URL`, `JARVIS_HOME_TOKEN`, and a
comma-separated `JARVIS_HOME_ENTITIES` list in `jarvis/.env`. The list supports
light and switch entity IDs. [Home Assistant REST API](https://contributors.home-assistant.io/core/internals/rest-api/)

Actions run from direct user commands. File contents, calendar details, and
script results appear in the local console outside model history.

ElevenLabs fallback transcription requires the **secret ElevenLabs API key**.
Fish Audio speech requires a separate **Fish Audio API key** in `FISH_API_KEY`.
Save provider secrets in your gitignored `jarvis/.env`. Keep them out of chat and
Git. Typed commands work even when speech credentials are unavailable.
