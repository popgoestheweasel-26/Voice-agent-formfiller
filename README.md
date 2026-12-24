# Activity Voice Assistant (fully offline: Whisper + Ollama + Piper)

Fill in the **Activity** form by speaking or typing. Example:

> "I had a call with Rahul Sharma from ABC Technologies about the enterprise software deal yesterday at 3 PM."

The assistant fills in the client, deal, date, time, topic and format. It asks when a name matches more than one record, opens a review, and saves only after you say "yes, save it" (or click **Confirm & Save**). The form also works fully by hand when no AI service is running.

| Step | Runs on this computer | Cost |
|---|---|---|
| Hearing (speech-to-text) | faster-whisper (`small`; `large-v3-turbo` on a GPU server) | Free |
| Understanding | Ollama (`qwen2.5:3b`; `qwen3:8b` on a GPU server) | Free |
| Speaking (text-to-speech) | Piper (`en_US-lessac-medium`) | Free |

There are no API keys and no cloud services, and no internet is needed after the one-time model download. If a component fails, you see a clear error and the form stays as it was; nothing is ever sent elsewhere.

---

## 1. Folder structure

```
backend/
  app/
    main.py              FastAPI app: REST API, /ws/voice, /api/tts, /api/providers/health
    voice_ws.py          One voice session: WebSocket protocol, VAD, turn queue, size limits
    config.py            All settings (from backend/.env)
    download_models.py   python -m app.download_models  (Whisper model + Piper voice)
    audio/vad.py         Energy VAD with adaptive noise floor -> utterances
    providers/
      base.py            Speech / LLM / TTS protocols, ProviderError, Health
      whisper_local.py   faster-whisper (model cached in memory)
      ollama_llm.py      Ollama /api/chat with JSON-schema constrained output (localhost only)
      piper_tts.py       Piper voice (cached in memory) -> WAV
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
    form_spec.py         Field definitions; ACTIVITY_FORMATS beyond "Call" are placeholders
    validation.py, notes.py, schemas.py, db.py, seed.py
  scripts/eval_llm.py    Benchmark Ollama models on 8 extraction cases
  models/                Whisper models + models/piper/ voices (downloaded, git-ignored)
  tests/                 154 pytest tests (+ fixtures/*.wav)
frontend/
  src/
    voice/voiceSession.ts  WebSocket client, mic streaming, half-duplex + barge-in
    voice/tts.ts           Plays Piper audio; falls back to an on-device browser voice
    components/            ActivityForm, Combobox, ReviewDialog, VoiceAssistant, ProviderBar
    state/formStore.ts     Form state = single source of truth (sources: AI / manual / default)
  public/worklets/pcm-recorder.js   16 kHz PCM capture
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
          Browser form (React state)            POST /api/tts ──► Piper ──WAV──► speaker
```

**Why it is cheap and fast:**
- VAD sends only speech to Whisper, so silence costs nothing.
- All three models load once and stay in memory.
- Dates, times, choices and confirmations are parsed by rules.
- The LLM runs only for free-form descriptions.
- Ollama reuses the cached static system prompt.
- Replies come from templates, and Piper speaks about 15 times faster than real time.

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
- Node 20 or newer
- [Ollama](https://ollama.com/download)
- About 5 GB of free disk space

```bash
# Backend
cd backend
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env            # macOS/Linux: cp .env.example .env

# Frontend
cd ../frontend
npm install
```

## 4. Model downloads (one time, needs internet)

```bash
cd backend
python -m app.download_models          # Whisper small (466 MB) + Piper voice (63 MB) -> backend/models/
ollama pull qwen2.5:3b                 # 1.9 GB  (or qwen2.5:1.5b, 1.0 GB, faster)
```

After this, no internet is needed. Whisper loads with `local_files_only=True`, and Piper reads its voice from `backend/models/piper/`.

## 5. Running

```bash
# Terminal 1: only if Ollama is NOT already running (check http://localhost:11434).
# On Windows/macOS the Ollama app starts it at login, so usually skip this.
ollama serve
# Terminal 2
cd backend && .venv\Scripts\activate && uvicorn app.main:app --port 8000
# Terminal 3
cd frontend && npm run dev
```

Open http://localhost:5173 and click **Fill by voice**. The panel shows:
- 🔒 "Private: everything runs on this computer"
- "Connected"
- "Hearing: Whisper small · Understanding: Ollama qwen2.5:3b · Voice: Piper (en_US-lessac-medium)"

You can also type into the panel, for example if no microphone is connected.

Check readiness at any time: http://localhost:8000/api/providers/health

**Putting it on a server for phones and laptops:** see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## 6. Configuration

All settings live in `backend/.env`; see [backend/.env.example](backend/.env.example) for every option and its default.

**Input restrictions** (`STRICT_VALIDATION`). The default is `false`, which means no restrictions:
- Every field accepts any text: names not in the lists, any Activity Format.
- Missing fields don't block saving.
- Typed names are saved as entered and marked "Not in list".

The assistant still never invents values. When a name matches two real records, it still asks which one. Set `true` to allow only list options and to enforce the required fields.

**Whisper models** (`WHISPER_MODEL`):

| Model | Download | Time for a 6 s sentence (this laptop's CPU)* | Test recordings, clean / with noise | Use |
|---|---|---|---|---|
| base | 142 MB | 2.4 s | all correct / misheard "ABC Capital" as "ABC Capitol" | Fastest |
| **small** (default) | 466 MB | 3.8 s | all correct / all correct | Best on a laptop or CPU server |
| **large-v3-turbo** | 1.6 GB | 11.6 s (≈0.5 s on a GPU, estimate) | all correct / all correct | Best on a GPU server; strongest with accents |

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

**Piper voices** (`PIPER_VOICE`). Listen to samples at https://rhasspy.github.io/piper-samples. `medium` voices are about 63 MB, and `low` voices are smaller and faster but sound flatter.

```bash
python -m app.download_models --voice en_GB-alan-medium    # then set PIPER_VOICE=en_GB-alan-medium
```

- `PIPER_LENGTH_SCALE` sets the speed: 0.85 is faster, 1.2 is slower.
- `TTS_ENGINE=browser` skips Piper and uses the browser's built-in on-device voice instead.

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
cd backend && pytest -q            # 154 tests, ~30 s
cd frontend && npx vitest run      # 25 tests
```

The suites cover:
- **Speech:** real Whisper on recorded WAVs (clear, long, multiple sentences), silence, noise, and the end of a turn being detected when background noise starts as the user stops.
- **Interrupting:** normal speaking volume stops the assistant; its own echoed voice, steady noise and clicks do not.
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
| Every turn is slow (more than 15 s) | Use `OLLAMA_MODEL=qwen2.5:1.5b`. Close other heavy apps. |
| "Requested device not found" / no microphone | Connect a mic and press **Retry mic**. Meanwhile, type in the panel. |
| Sentences are cut off | Raise `END_SILENCE_MS` (for example to 1200). |
| Assistant keeps listening after I stop | Fixed: the noise level is now learned from the last 2 s, so a fan or office noise no longer keeps the turn open. Press **Pause** to end a turn at once. |
| Assistant doesn't stop when I talk over it | Fixed: it now reacts to normal speaking volume within about 0.3 s. Use headphones, or keep the speaker volume moderate, if it doesn't. |
| A typed name is not accepted | `STRICT_VALIDATION=true` is set, which allows only existing records. Remove it (the default is no restrictions). |

## 11. Known limitations

- **CPU-only latency is about 11 s per free-form sentence** with qwen2.5:3b (about 6 s with 1.5b). Rule-handled turns are instant. A GPU server brings this to about 1–2 s (estimate, not measured).
- Local models occasionally miss a field. The rule backups catch common phrasings, the grounding step makes models drop values rather than invent them, and the review step catches gaps.
- **Interrupting has been tested with simulated microphone levels, not yet on real phones.** Test it on the devices your users have.
- **Piper (`piper-tts`) is GPL-3.0 licensed.** That's fine for internal use. If you distribute this app to others, check the licence implications, or set `TTS_ENGINE=browser` and remove `piper-tts`.
- The catalogs (clients, companies, deals, research) are demo seed data. Activity formats other than "Call" are placeholders, since the original screenshot shows only "Call". Replace both in `seed.py` and `form_spec.py`.
- English is tuned and tested. Other languages work through Whisper, and Piper has voices for many languages, but the rule-based date and confirmation parsing is English-only.
- File uploads are manual only. The assistant never attaches files.
