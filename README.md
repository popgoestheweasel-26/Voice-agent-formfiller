# Activity Voice Assistant (fully offline: Whisper + Ollama + Kokoro)

Fill in the **Activity** form by speaking or typing. Example:

> "I had a call with Rahul Sharma from ABC Technologies about the enterprise software deal yesterday at 3 PM."

The assistant fills in the client, deal, date, time, topic and format. It asks when a name matches more than one record, opens a review, and saves only after you say "yes, save it" (or click **Confirm & Save**). The form also works fully by hand when no AI service is running.

While it fills the form, the assistant stops listening (the panel shows "mic paused"), so further talk, other voices or its own echo don't start another turn. It listens again once it has replied. You can still talk over a reply to interrupt it; how easily is set by `BARGE_IN_SENSITIVITY` and the **Interrupt** menu in the panel (see Configuration).

**Meeting notes** (second tab, completely separate from the form) records a meeting, transcribes it live, and writes a summary that is checked against the transcript: overview, key points by topic, decisions, action items (task, owner, deadline, status), open questions and notes. Every 15 minutes it beeps and asks "Would you like to continue recording?". Recording never stops for the question. See [Meeting notes](#meeting-notes).

| Step | Runs on this computer | Cost |
|---|---|---|
| Hearing (speech-to-text) | faster-whisper (`small`; `large-v3-turbo` on a GPU server) | Free |
| Understanding | Ollama (`qwen2.5:3b`; `qwen3:8b` on a GPU server) | Free |
| Speaking (text-to-speech) | Kokoro (`af_heart`, a natural assistant-like voice); Piper (`en_US-lessac-medium`) as the fallback | Free |

There are no API keys and no cloud services, and no internet is needed after the one-time model download. If a component fails, you see a clear error and the form stays as it was; nothing is ever sent elsewhere. (The one exception is opt-in: if you connect other applications and set a webhook address, events go to that address. See [Connecting other applications](#connecting-other-applications).)

---

## 1. Folder structure

```
backend/
  app/
    main.py              FastAPI app: REST API, /ws/voice, /api/tts, /api/providers/health
    voice_ws.py          One voice session: WebSocket protocol, VAD, turn queue, size limits
    config.py            All settings (from backend/.env)
    download_models.py   python -m app.download_models  (Whisper model + Kokoro and Piper voices)
    audio/vad.py         Energy VAD with adaptive noise floor -> utterances
    providers/
      base.py            Speech / LLM / TTS protocols, ProviderError, Health
      whisper_local.py   faster-whisper (model cached in memory)
      ollama_llm.py      Ollama /api/chat with JSON-schema constrained output (localhost only)
      kokoro_tts.py      Kokoro voice (cached in memory) -> WAV, the default
      piper_tts.py       Piper voice (cached in memory) -> WAV, the fallback
      registry.py        Builds the three local providers once; no fallback to anything remote
    assistant/
      engine.py          Turn engine: rule fast-paths -> LLM extraction -> grounding -> actions
      extraction.py      Strict Pydantic schema the LLM must fill (extra fields rejected)
      prompts.py         Static system prompt (prefix-cached by Ollama)
      grounding.py       Drops any value the user's own words do not support
      actions.py         The 5 allowlisted actions and their permission checks
      replies.py         Template replies (no LLM needed to speak)
    catalog.py           Option lookup: exact / alias / fuzzy, qualifiers ("the one from Mumbai")
    datetime_parse.py    Rule-based dates and times ("yesterday", "3 PM")
    form_spec.py         Field definitions; ACTIVITY_FORMATS (the real Activity Format list)
    validation.py, notes.py, schemas.py, db.py, seed.py
  scripts/eval_llm.py    Benchmark Ollama models on 8 extraction cases
  models/                Whisper models + models/kokoro/ + models/piper/ voices (downloaded, git-ignored)
    meetings/            Meeting notes, separate from the form:
      recorder.py        /ws/meeting session: resumable recording, pause-based windows, 15-min reminders
      summarize.py       One structured Ollama call per part (cached, done during the meeting), merge
      verify.py          Checks every summary statement against the transcript; removes unsupported ones
      store.py           Its own SQLite file (data/meetings.db) and audio folder (data/meetings/)
      api.py             /api/meetings REST endpoints + /ws/meeting
    integration/         For other applications (off until API_KEYS is set):
      api.py             /api/v1: API keys, activities, meetings, event list, idempotent saves
      store.py           Events, webhook deliveries and idempotency keys (in the activity database)
      webhooks.py        Signed webhook sender, retried with backoff for 24 h
    activities.py        Saving an activity (one code path for the screen and /api/v1)
  tests/                 pytest tests (+ fixtures/*.wav)
frontend/
  ActivityAssistant.sln
  ActivityAssistant.Web/   The web screen: ASP.NET Core MVC, laid out like the CRM
    Program.cs             Pages + a reverse proxy (YARP) that forwards /api and /ws to the backend
    ViewController/        ActivityView, MeetingNotesView, ConfigurationView (one page, three sections)
    Controllers/           GET /frontend/health (is the site up, does it reach the backend)
    Models/ Services/      Backend settings, the backend client (settings cached 30 s), proxy routes
    Views/                 Razor views: layout, Activity form, review dialog, voice panel, the two other tabs
    wwwroot/
      js/voice/voiceSession.js  WebSocket client, mic streaming, half-duplex + barge-in
      js/voice/tts.js           Plays the backend voice sentence by sentence; falls back to an on-device browser voice
      js/meeting/               Meeting recorder client (beep, reminder, wake lock), formatting, API
      js/ui/                    activityForm, combobox (Select2), reviewDialog, voicePanel, meetingNotes, configPanel
      js/state/formStore.js     Form state = single source of truth (sources: AI / manual / default)
      worklets/pcm-recorder.js  16 kHz PCM capture
      lib/                      Bootstrap, Bootstrap Icons, jQuery, Select2, SweetAlert2 (MIT, as in the CRM)
  ActivityAssistant.Web.Tests/  xUnit: pages, backend-down fallback, the proxy (HTTP, uploads, WebSockets)
  tests/js/                Vitest + jsdom tests of the browser code (development only)
docs/TESTING.md          Manual test script
```

## 2. Architecture

```
Browser mic ──16 kHz PCM──► /ws/voice ──► VAD ──utterance──► Whisper ──text──┐
                                                                             ▼
          ┌──────────── Turn engine ─────────────────────────────────────────────┐
          │ 1. Rule fast-paths, no LLM: "yes, save it", "the one from Mumbai",     │
          │    "the second one", repeat, mode switch, "that's all", attach file    │
          │ 2. Ollama extraction into a strict JSON schema (one retry if invalid)  │
          │ 3. Grounding: every value must appear in the user's own words          │
          │ 4. ActionExecutor: only the 5 allowlisted actions, with permission     │
          │    checks                                                              │
          └──────────────────────────────────────────────────────────────────────┘
                          │ apply_patch                         │ reply text
                          ▼                                     ▼
          Browser form (form store)             POST /api/tts ──► Kokoro ──WAV──► speaker
```

**Why it is cheap and fast:**
- VAD sends only speech to Whisper, so silence costs nothing.
- All three models load once and stay in memory.
- Dates, times, choices and confirmations are parsed by rules.
- The LLM runs only for free-form descriptions.
- Ollama reuses the cached static system prompt.
- Replies come from templates. They are spoken sentence by sentence: the next sentence is made while the first plays, so speech starts in about a second.

**Safety is enforced in code, not only in the prompt** (`assistant/actions.py`, `assistant/grounding.py`, `assistant/engine.py`):

| Rule | Where it is enforced |
|---|---|
| Cannot create, modify or delete records | Only 5 actions exist: `update_activity_fields`, `request_clarification`, `open_review`, `submit_activity`, `set_interaction_mode`. Anything else raises `ActionDenied`. There is no write path to clients, companies or deals. |
| No save without confirmation | `submit_activity` requires all three: the review was opened; the form fingerprint (SHA-256) is unchanged since; the user's own transcribed words contain a save request or "yes" right after the save prompt. Any negation ("no", "wait", "change") blocks it. |
| No invented values | `grounding.py` drops every value whose words are not in what the user said, including dates, notes sentences and options. |
| No partial or ambiguous matches | `catalog.resolve_named` selects only a unique strong match. Otherwise it asks, and the answer must be one of the offered ids. |
| Only fields the user mentioned | The patch contains only grounded fields. A client's firm is not added to Companies Discussed unless it is said to be discussed. |
| No overwriting manual edits | Fields edited by hand are held back, and the assistant asks before overwriting. |
| No SQL, shell, files or other tools | The LLM output is a data schema (`extra="forbid"`), never a command. The prompt marks user text as data. File requests only highlight the Select Files field. |
| Nothing leaves the computer | The backend refuses non-localhost Ollama URLs, and no cloud SDK is installed or imported. `/api/tts` accepts only allowed origins and at most 1,000 characters. |

**Privacy:** Audio, transcripts and replies never leave the computer. Tests run real Whisper, Ollama and Piper with every non-loopback network connection blocked. Raw audio and transcripts are not logged. The panel shows "Private: everything runs on this computer".

**Interaction states** shown in the panel: Idle, Listening, Listening (speech detected), Transcribing, Processing, Updating fields, Needs clarification, Ready for review, Saving, Speaking, Paused, Text only, Error.

## 3. Installation

Requirements:
- Windows, macOS or Linux
- Python 3.11 or newer
- The [.NET SDK](https://dotnet.microsoft.com/download) 8 or newer (10 recommended) for the web screen
- Node 20 or newer, only to run the browser-code tests
- [Ollama](https://ollama.com/download)
- About 5 GB of free disk space

```bash
# Backend
cd backend
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # macOS/Linux: cp .env.example .env

# Web screen
cd ../frontend
dotnet build ActivityAssistant.sln
npm install                       # optional: only for the browser-code tests
```

## 4. Model downloads (one time, needs internet)

```bash
cd backend
python -m app.download_models          # Whisper small (466 MB) + Kokoro (120 MB) + Piper voice (63 MB) -> backend/models/
ollama pull qwen2.5:3b                 # 1.9 GB  (or qwen2.5:1.5b, 1.0 GB, faster)
```

After this, no internet is needed. Whisper loads with `local_files_only=True`, and Kokoro and Piper read their voices from `backend/models/kokoro/` and `backend/models/piper/`.

## 5. Running

```bash
# Terminal 1: only if Ollama is NOT already running (check http://localhost:11434).
# On Windows/macOS the Ollama app starts it at login, so usually skip this.
ollama serve
# Terminal 2
cd backend && .venv\Scripts\activate && uvicorn app.main:app --port 8000
# Terminal 3
cd frontend/ActivityAssistant.Web && dotnet run
```

Open http://localhost:5173 and click **Fill by voice**. The panel shows:
- 🔒 "Private: everything runs on this computer"
- "Connected"
- "Hearing: Whisper small · Understanding: Ollama qwen2.5:3b · Voice: Natural voice (Kokoro af_heart)"

You can also type into the panel, for example if no microphone is connected.

Check readiness at any time: http://localhost:8000/api/providers/health

**How the web screen reaches the backend.** The browser talks only to the web screen (port 5173). It forwards `/api/...` and `/ws/...` to the backend on 127.0.0.1:8000 unchanged and streamed, WebSockets included, adding about 1 ms per request. The backend's settings are put in the page when it is drawn, so the form opens without waiting for a request. If the backend is down, the page still opens and the form can be filled by hand. On a server, Caddy sends `/api` and `/ws` straight to the backend and only the pages to the web screen.

Other ports or addresses: `dotnet run --urls http://localhost:5200 --Backend:BaseUrl http://127.0.0.1:8001`, or the `Backend` section of `appsettings.json`. If the page's address changes, add it to `ALLOWED_ORIGINS` in `backend/.env`.

**Putting it on a server for phones and laptops:** see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## 6. Configuration

All settings live in `backend/.env`; see [backend/.env.example](backend/.env.example) for every option and its default.

**Input restrictions** (`STRICT_VALIDATION`). The default is `false`, which means no restrictions:
- Every field accepts any text: names not in the lists, any Activity Format.
- Missing fields don't block saving.
- Typed names are saved as entered and marked "Not in list".
- The voice assistant only ever fills a name from the lists, in both modes. A name it heard that is not clearly one of them is asked about ("Did you mean ...?") or left out with "I couldn't find ...": it never becomes a new client.
- **Learned names:** when the assistant could not place a name and you then choose the person (by voice, or in the dropdown), it remembers how it heard that name; next time it picks that person directly. Correcting its choice in the dropdown replaces what it learned. Learned names are kept apart from the records (which are never changed); list or remove them with `GET` / `DELETE /api/crm/config/learned-names`.

The assistant still never invents values. When a name matches two real records, it still asks which one. Set `true` to allow only list options and to enforce the required fields.

**Whisper models** (`WHISPER_MODEL`):

| Model | Download | Time for a 6 s sentence (this laptop's CPU)* | Test recordings, clean / with noise | Use |
|---|---|---|---|---|
| base | 142 MB | 2.4 s | all correct / misheard "ABC Capital" as "ABC Capitol" | Superseded by base.en |
| **base.en** | 142 MB | 0.8 s | with name hints, as accurate as `small` without them on the 18-clip test | Fastest; English only; weaker with strong accents |
| small | 466 MB | 3.8 s | all correct / all correct | Multilingual; `small.en` is better for English |
| **small.en** (default) | 466 MB | 2.7 s | 10 activity sentences, 4 voices, room noise: 0 % word errors and 17/17 names with name hints (base.en: 2.5 %, 15/17; without hints 3.7 %, 12/17) | Best on a laptop or CPU server |
| **large-v3-turbo** | 1.6 GB | 11.6 s (≈0.5 s on a GPU, estimate) | all correct / all correct | Best on a GPU server; strongest with accents |

**Name hints** (`WHISPER_NAME_HINTS=true`, default): Whisper is told the client and company names from the catalog, so unusual names are spelled right ("Fabrikam" instead of "Faber-Cam", "Granite Peak" instead of "Grait Peak"). This costs no time and raised `small` from 79 to 83 of 84 key words on an 18-clip test (9 form sentences, clean and with office noise). On a noise-only clip, no names were invented. Whisper reads only ~700 characters of names, so with a large list (the CRM's thousands of clients) it is told the clients, deals and companies of the latest saved activities first, then each whole list that still fits.

**Microphone audio:** the browser records at 48 kHz (or 44.1 kHz); the page low-pass filters it at 7.6 kHz before taking the 16 kHz Whisper needs. Without the filter, hiss and "s"/"sh" sounds above 8 kHz folded back into the speech band as distortion.

**Fastest setup on a CPU laptop:** `WHISPER_MODEL=base.en` and `OLLAMA_MODEL=qwen2.5:1.5b`. Fields fill about 7 s after you stop talking, instead of about 14 s with `small` + `qwen2.5:3b`. The cost is some accuracy: 7/8 on the benchmark, and weaker on strong accents. On this laptop the wait is mostly the language model writing its answer (about 90 tokens at 10 tokens/s for 3b, 20 for 1.5b). Shorter field names, more CPU threads and an optional-field schema were tried and didn't help. Two checks catch the small model's typical slips. A deal is kept only if one is named ("deal", "IPO", "placement"…) or it matches a real deal, so the topic isn't copied into the deal field. Notes that merely repeat the whole sentence are dropped when its details already went into their own fields. A GPU server brings the whole turn to about 2 s (estimate).

**Microphone sensitivity** (`MIC_SENSITIVITY`, default `normal`; **Mic** in the panel, remembered per browser). How quiet a voice may be and still count as speech. Measured on a recorded sentence played at lower and lower volume: *Low* still hears it at 22 dB below normal speaking level, *Normal* at 32 dB, *High* at 40 dB. Steady room noise starts no turn at any setting. A change applies at once, also during a session.

**Interrupting** (`BARGE_IN_SENSITIVITY`, default `normal`). The microphone also hears the assistant's own voice from the speakers. To tell that apart from the user, the browser compares the microphone with the loudness of the exact part of the reply that is playing, and learns how much of the speaker reaches the mic on that device. The learning uses only moments when nobody is talking. Only a voice clearly louder than that echo interrupts. Nothing interrupts while the reply is still being prepared, before any sound plays. As a second check, if what was heard after an interruption just repeats the words that were playing, the server ignores it and keeps listening.

| Setting | Interrupts when | Use for |
|---|---|---|
| `off` | never (the mic waits until the reply ends) | very noisy rooms, speakerphones |
| `low` | the user speaks clearly louder than the reply | loud speakers, shared offices |
| `normal` | normal speaking volume, within about 0.3 s | laptops and phones (default) |
| `high` | quieter speech | headsets |

Each user can change it with the **Interrupt** menu in the voice panel. Their choice is kept in that browser and wins over the server default.

\* int8 on an i7-7700T. The test recordings are synthetic, clear US-English speech; real accents and phone mics benefit more from the larger models. With an NVIDIA GPU, set `WHISPER_DEVICE=cuda` and `WHISPER_COMPUTE_TYPE=float16`. Set `WHISPER_LANGUAGE=auto` for non-English speech.

**Ollama models** (`OLLAMA_MODEL`). Any model that supports Ollama's structured `format` output works. Measured with `backend/scripts/eval_llm.py` on an i7-7700T (4 cores, no GPU):

| Model | Download | Score (8 cases) | Median time per sentence (CPU) | Use |
|---|---|---|---|---|
| qwen2.5:1.5b | 1.0 GB | 7/8 | 6.2 s | Fastest; occasionally drops a notes sentence |
| **qwen2.5:3b** (default) | 1.9 GB | 8/8 | 10.9 s | Best on a laptop or CPU server |
| qwen2.5:7b | 4.7 GB | 6/8 (without rule backups) | 26.6 s | Not better than qwen3:8b |
| **qwen3:8b** | 5.2 GB | 8/8 (7/8 even without rule backups) | 26.6 s (≈1–2 s on a GPU, estimate) | Best on a GPU server |

Rule backups fill a date ("today", "on Monday"), time ("at 11 am"), format ("Zoom") or client ("with Bluewater") that the model left out, which is why the small models score this well. Thinking models (qwen3) are run with thinking off.

Run `python scripts/eval_llm.py qwen2.5:1.5b` to benchmark your own machine.

**The voice** (`TTS_ENGINE`, default `kokoro`). Kokoro is a small neural voice (82M parameters, Apache-2.0) that sounds like a modern voice assistant. It runs on the CPU: on a 4-thread laptop it makes speech at about 0.6× real time, so replies are spoken sentence by sentence and the first sentence starts in about a second. Pick its voice with `KOKORO_VOICE`: `af_heart` (warm US female, the default), `af_bella`, `af_nicole`, `af_sarah`, `am_michael` or `am_fenrir` (US male), `bf_emma` or `bf_isabella` (UK female), `bm_george` or `bm_lewis` (UK male). `KOKORO_SPEED` sets the speed (1.1 is a little faster). If Kokoro is not installed or downloaded, the Piper voice speaks instead and the health check says why.

**Piper voices** (`PIPER_VOICE`, the fallback, or `TTS_ENGINE=piper` on a slow computer). Listen to samples at https://rhasspy.github.io/piper-samples. `medium` voices are about 63 MB, and `low` voices are smaller and faster but sound flatter.

```bash
python -m app.download_models --voice en_GB-alan-medium    # then set PIPER_VOICE=en_GB-alan-medium
```

- `PIPER_LENGTH_SCALE` sets the speed: 0.85 is faster, 1.2 is slower.
- `TTS_ENGINE=browser` skips the backend voices and uses the browser's built-in on-device voice instead.

## Meeting notes

Open the **Meeting notes** tab, optionally type a title, and press **Start recording**. Lines appear in the live transcript a few seconds after people pause. Press **End meeting & summarise** when you're done. The meeting page has two tabs:
- **Summary (AI):** sections A–F. You can edit it, copy it, or download it as Markdown.
- **Transcript (raw):** exactly as heard, never paraphrased. Downloads as .txt, and the audio as .wav.

| | |
|---|---|
| Reminders | Every `MEETING_REMINDER_MINUTES` (15): at 15, 30, 45, 60 min and so on. It beeps and shows "15 minutes have passed. Would you like to continue recording?" with **Continue recording** and **End meeting & summarise**. Saying "continue recording" also works. Nothing is spoken, so nothing extra is recorded. With no answer, it keeps recording. The timer runs on the server, so a slow or sleeping browser tab can't make it drift. `MEETING_MAX_MINUTES` (480) only stops a recording that was forgotten. |
| Nothing is lost | Each line is saved as soon as it is transcribed. If the connection drops, the browser keeps recording and holds up to 3 minutes of audio. On reconnect, it sends exactly what the server missed: no gaps, no doubled lines. A reloaded page offers **Resume recording** within `MEETING_RESUME_SECONDS` (180). A browser that never comes back still gets its summary. If the server itself stops, the meeting is marked "Interrupted" with everything up to that point; press **Summarise**. |
| Transcript | The same Whisper model as the form, with no second copy in memory. Audio is cut at natural pauses into 10–28 s windows, so sentences are rarely split. Passages Whisper could not make out are marked `[unclear]` and are never guessed. |
| Summary | The same Ollama model and context size as the form, so there is no second model or reload. A short meeting takes one call. A long one is split into parts. Each part is summarised while the meeting is still going, so ending it only waits for the last part and one small overview call. A failed summary can be retried and is never shown as finished. |
| Grounding | Every statement is checked against the transcript before it is shown. Content that is not supported is removed, along with numbers and names that were never said. A suggestion without agreement is listed as a proposal, not a decision. An owner is kept only when a line about that task names them, and a deadline only when it was said. Otherwise "Not specified" is shown. Each item links to its transcript lines, and **Show details** lists what the check removed. |
| Privacy | Everything stays on this computer: `data/meetings.db` and `data/meetings/*.wav`, separate from the Activity database. Set `MEETING_KEEP_AUDIO=false` to keep text only. **Delete** removes the transcript, summary and audio. |
| Microphone | Starting a meeting stops the form assistant, so only one of them uses the mic. The screen is kept on while recording (on browsers that allow it). |

**Measured on this laptop** (Intel i7-7700T, 4 cores, no GPU; `base.en` + `qwen2.5:1.5b`):

| | Before | Now |
|---|---|---|
| Wait for the summary after a 1-hour meeting (synthetic, ~8,000 words) | 557 s | **72–83 s** (the first four of five parts are done while the meeting runs) |
| Total model time for that hour | 557 s | 316–361 s |
| Action items in that hour with the right owner and deadline | 1 of 6 (with `qwen2.5:3b`) | 6 of 6 |
| Wait after a 90-second meeting, live through `/ws/meeting` (Piper voices, Whisper, Ollama) | 40 s | 30–34 s |

With `qwen2.5:3b` the summaries read better, but each call takes about twice as long. The wait after a 1-hour meeting was 165 s.

## Connecting other applications

Other systems (a CRM, reporting, ...) can use the server through `/api/v1`. It is off until `API_KEYS` is set in `backend/.env`, and it sends nothing anywhere unless `WEBHOOK_URL` is set as well.

- **API keys:** one per application (`API_KEYS=crm:k_...,reports:k_...`), sent as `X-API-Key` or `Authorization: Bearer`. The shared Caddy password does not apply to `/api/v1/`.
- **Read and save:** activities and meeting notes. A save sent with an `Idempotency-Key` header is saved once, however often it is repeated.
- **Event list:** `GET /api/v1/events?after=<seq>` returns everything since the last call: `activity.saved` (from the screen or an app), `meeting.summarized` and `meeting.summary_failed`. Nothing is missed, even after days offline.
- **Webhooks:** each event is POSTed to `WEBHOOK_URL`, signed with HMAC-SHA256 (`WEBHOOK_SECRET`) and retried for 24 hours.

Free examples, using only the Python standard library: [`deploy/integration/receiver_example.py`](deploy/integration/receiver_example.py) (checks the signature) and [`pull_example.py`](deploy/integration/pull_example.py). The full reference is [`deploy/package/API.txt`](deploy/package/API.txt), section 7. The tests are in `backend/tests/test_integration.py`.

## Company CRM and the Configuration tab

Each saved activity can also be sent to the company CRM, in the CRM's own JSON (`IdFrep`, `IdDeal`, `IdProducts`, ...). It is saved here first, then sent in the background and retried, so the screen never waits for the CRM.

The **Configuration** tab, beside Meeting notes, holds everything this needs:
- **CRM connection:** the address, ClientAccessKey, X-Api-Key, RegID, Bearer token, UUQID and on/off. Values saved there override the `CRM_*` lines of `backend/.env` and apply to the next request, without a restart. Secret values are never shown again, only their last 4 characters. When the token is a JWT, the tab shows when it expires.
- **CRM records:** the CRM's number for each list option. New CRM records (a name and the CRM's number) can be added, and they appear in the form's lists at once. An activity whose client, deal, company or research has no number is held, not guessed. It is sent as soon as the number is saved.
- **Client lists from the CRM:** the CRM lists fund clients and company execs at different addresses, with one API key. Add each address on the tab (up to 10, each marked Fund Client or Company Exec), or set `CRM_CLIENTS_URL` and `CRM_EXECS_URL`. The form's Fund Client list becomes all of them merged. Each client keeps its CRM number (sent as IdFrep or IdComprep), so no mapping is needed. A list in pages (`?pageIndex=1&pageSize=10&offset=1`) is read to its last page. "Test" shows what each address would bring and changes nothing. The lists are refreshed on a schedule. If one address fails, its clients from before are kept while the others update. The demo clients stay until the CRM's clients are loaded, then give way to them.
- **Sending:** what was sent, what waits and why, and the exact JSON of each activity.

Set `CONFIG_PASSWORD` in `backend/.env` on any shared server: without it, anyone who can open the app can change these values. The voice assistant has no access to the tab. The tab saves to `crm_config.json` and `crm_ids.json` beside the database. The reference is [`deploy/package/API.txt`](deploy/package/API.txt), section 8. The tests are in `backend/tests/test_crm.py` and `frontend/tests/js/ui/configPanel.test.js`.

## 7. Hardware requirements and resource use

| | Minimum | Recommended |
|---|---|---|
| CPU | 4 cores, AVX2 | 8 cores, or an NVIDIA GPU with 4 GB or more |
| RAM | 8 GB (use qwen2.5:1.5b) | 16 GB |
| Disk | 3 GB (models + app) | 5 GB |

Measured on the development machine (i7-7700T, 16 GB, Intel HD 630):

| Item | Measurement |
|---|---|
| Backend with Whisper base and the Piper voice loaded | ~300 MB RAM (app 53 MB + Whisper 149 MB + Piper 97 MB); Whisper small adds ~300 MB |
| Ollama with qwen2.5:3b | 2.2 GB RAM while loaded (unloads after `OLLAMA_KEEP_ALIVE`, default 30 min) |
| One spoken turn end to end | ~10–14 s; ~1–2 s of that is Whisper |
| Piper speaking a reply | 0.4 s for a 7 s reply, 0.8 s for a 13 s reply (after first load) |
| One-time model load on the first turn | ~30–40 s, then warm |
| Turns handled by rules, no LLM | Under 0.1 s: "Yes, save it", "The one from Mumbai", "That's all" |
| While idle | CPU near 0; silence never reaches Whisper |

## 8. Swapping or adding a local model

1. Implement the protocol in `app/providers/base.py`:
   - speech: `async transcribe(pcm16: bytes, sample_rate: int) -> str`
   - LLM: `async complete_json(system: str, user: str, schema: dict) -> str`
   - TTS: `async synthesize(text: str) -> bytes` (WAV)
   - all: `async health() -> Health`, plus `name`, `model` and `local` attributes
2. Raise `ProviderError("plain-English message")` on failure. It is shown to the user, and the form stays unchanged.
3. Register it in `app/providers/registry.py`. It must not open non-loopback connections; `tests/test_offline_network.py` enforces this.
4. Add settings to `config.py` and `.env.example`, and add tests.

The provider only transcribes, fills the JSON schema or speaks. All decisions and permissions stay in `assistant/`, so a new model cannot bypass them.

## 9. Tests

```bash
cd backend && pytest -q                       # backend, ~60 s
cd frontend && npx vitest run                 # browser code (jsdom, with the real jQuery/Select2/Bootstrap)
cd frontend && dotnet test ActivityAssistant.sln   # web screen: pages, fallback, proxy, WebSockets
```

The suites cover:
- **Speech:** real Whisper on recorded WAVs (clear, long, multiple sentences), silence, noise, and the end of a turn being detected when background noise starts as the user stops.
- **Interrupting:** normal speaking volume stops the assistant; its own echoed voice (strong or delayed, as over Bluetooth), steady noise and clicks do not, including while the reply is being prepared. Each sensitivity level, and the server dropping an echo that got through.
- **Speaking:** real Piper output, the `/api/tts` limits and origin check, the visible browser-voice fallback, and interrupting a reply.
- **LLM:** extraction, missing values, ambiguity, invalid JSON with retry, hallucinated options, prompt injection.
- **Mapping:** exact, alias and fuzzy matches; duplicate names; unknown names; manual edits; invalid dropdown values.
- **Workflow:** provider failure, review fingerprint, spoken confirmation, unauthorized save, no accidental save.
- **Network guard:** the real Whisper + Ollama + Piper stack with every non-loopback connection blocked. It also checks that no cloud SDK is imported.

Tests that need Ollama, a Whisper model or a Piper voice skip themselves when those are missing. Manual scenarios are in [docs/TESTING.md](docs/TESTING.md).

## 10. Troubleshooting

| Symptom | Fix |
|---|---|
| `ollama serve` says "bind: Only one usage of each socket address" | Ollama is already running (tray app). Nothing to do; skip `ollama serve`. |
| "'ollama' is not recognized" | Restart the terminal or VS Code after installing Ollama, or use `& "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe"`. |
| "Ollama is not running at http://localhost:11434" | Start Ollama (tray app or `ollama serve`). The form still works by hand. |
| "model 'qwen2.5:3b' not found" | `ollama pull qwen2.5:3b`, or set `OLLAMA_MODEL` to a model in `ollama list`. |
| "Whisper model 'small' is not downloaded" | `python -m app.download_models` (once, needs internet). |
| Panel says "Voice: Browser (on-device)" with "Piper unavailable: …" | The voice isn't downloaded or piper-tts isn't installed. Run `python -m app.download_models`, then press **Retry**. |
| Voice sounds robotic | That's the browser fallback voice; see the row above. Or try another Piper voice. |
| First reply takes 30–40 s | The model is loading. Later turns are faster. Keep `WHISPER_PRELOAD=true` and `PIPER_PRELOAD=true`. |
| Every turn is slow (more than 10 s) | Use the fastest setup: `WHISPER_MODEL=base.en` and `OLLAMA_MODEL=qwen2.5:1.5b` (see Configuration). Close other heavy apps. |
| "Requested device not found" / no microphone | Connect a mic and press **Retry mic**. Meanwhile, type in the panel. |
| Sentences are cut off | Raise `END_SILENCE_MS` (for example to 1200). |
| It doesn't react when I speak softly, or only to some words | Set **Mic** to *High* in the panel (or `MIC_SENSITIVITY=high` for everyone). |
| Other people or room noise start turns | Set **Mic** to *Low*: only a clear voice close to the microphone counts. |
| Assistant keeps listening after I stop | Fixed: the noise level is now learned from the last 2 s, so a fan or office noise no longer keeps the turn open. Press **Pause** to end a turn at once. |
| Assistant stops by itself, as if interrupted, while it is still asking | The mic is picking up its voice too strongly (loud speakers, speakerphone). Set **Interrupt** to *Low* in the panel, or `BARGE_IN_SENSITIVITY=low` for everyone. *Off* never interrupts. |
| Assistant doesn't stop when I talk over it | Set **Interrupt** to *High*, or use a headset. On *Off* it never stops. |
| Assistant keeps going while it fills the form | Fixed: the mic is paused from the end of your sentence until the reply has been spoken ("mic paused" in the panel). Say the rest after it answers, or type it. |
| Meeting transcript lags behind ("catching up") | Normal on a slow CPU during long talking: lines catch up, and the rest is transcribed after you end the meeting. Meetings use `WHISPER_MODEL`; `base.en` is the fastest that is still accurate. |
| Meeting shows "No sound is coming from the microphone" or "The microphone was disconnected" | The microphone is muted, unplugged or taken by another app (for example a call app), so the browser receives silence. Recording continues, with silence in its place. It reconnects by itself when the microphone comes back; otherwise plug it in and press **Retry**. |
| No beep at 15:00 | The banner still shows; the beep needs the page to have been clicked once (browsers block sound before that). On phones, keep the screen on and the browser in front: phones stop the microphone of a browser in the background. |
| Meeting summary failed | Usually Ollama wasn't running. The transcript is saved: open the meeting and press **Summarise**. |
| A typed name is not accepted | `STRICT_VALIDATION=true` is set, which allows only existing records. Remove it (the default is no restrictions). |

## 11. Known limitations

- **CPU-only latency is about 11 s per free-form sentence** with qwen2.5:3b (about 6 s with 1.5b). Rule-handled turns are instant. A GPU server brings this to about 1–2 s (estimate, not measured).
- Local models occasionally miss a field. The rule backups catch common phrasings, the grounding step makes models drop values rather than invent them, and the review step catches gaps.
- **Interrupting has been tested with simulated microphone levels, built from real Piper speech and several echo strengths and delays, not yet on real phones.** Try it on the devices your users have, and set `BARGE_IN_SENSITIVITY` to suit them.
- **Piper (`piper-tts`) is GPL-3.0 licensed.** That's fine for internal use. If you distribute this app to others, check the licence implications, or set `TTS_ENGINE=browser` and remove `piper-tts`.
- The catalogs (clients, companies, deals, research) are demo seed data. Replace them in `seed.py`. The Activity Format list (Call, Email, Meeting In-Person, Meeting Online, Model, Bespoke) is the real one, in `form_spec.py`. By voice, a plain "meeting" does not say which kind, so the assistant asks "in person or online?". "Model" is recognised only in phrases such as "the model" or "model update", because a bare "model" also comes up in ordinary talk ("their business model").
- English is tuned and tested. Other languages work through Whisper, and Piper has voices for many languages, but the rule-based date and confirmation parsing is English-only.
- File uploads are manual only. The assistant never attaches files.
- **Meeting notes don't tell speakers apart.** The transcript is one stream of text without names, and the summary uses names only when people say them ("Anita, can you…"). Unbroken speech with no pause is cut at 28 s, which can garble one word at the cut.
- Meeting summaries are written by a small local model and then checked against the transcript by word overlap. That check removes invented content, but it can also remove a correct statement that was paraphrased too freely, and it cannot catch every change in meaning. Check summaries before sending; each item links to its transcript lines.
