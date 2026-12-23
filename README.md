# Activity Voice Assistant (Gemini Live)

A voice assistant that fills in the **Activity** form from a spoken description. You
describe a call or meeting; Gemini Live extracts the details and the app puts each one into
its own field: searchable client and company lists, the deal dropdown, date and time,
checkboxes, and the rich-text Notes. You can review and correct everything, and nothing is
saved until you confirm.

Gemini Live is the only AI and voice service. The API key stays on the server.

## Integration path

The project folder held only the screenshot, not the existing application, so the form
could not be inspected. The Activity form is therefore rebuilt here as a React app, and
voice writes straight to React state (spec section 11, "our own application"). No DOM
selectors or coordinates are involved.

To drive the existing external application instead, two things need replacing:

1. **The option data.** `backend/app/seed.py` holds stand-in clients, deals, companies and
   research. `Catalog` would instead call the application's own search endpoints.
2. **The way values get into the form.** `frontend/src/lib/fieldMapping.ts` maps values onto
   this app's state. It would be replaced by a content script for the real DOM, written
   only after that DOM has been inspected.

**Activity Format options.** The screenshot shows only "Call". The other options in
`backend/app/form_spec.py` are placeholders to replace with the real list.

## Run it

Requirements: Python 3.11+, Node 20+, and a Gemini API key.

```bash
# Backend
cd backend
python -m venv .venv
.venv\Scripts\activate          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env           # then set GEMINI_API_KEY in .env
uvicorn app.main:app --reload --port 8000

# Frontend (second terminal)
cd frontend
npm install
npm run dev                      # http://localhost:5173
```

Open http://localhost:5173 in Chrome or Edge and press the mic button. Allow microphone
access when the browser asks.

Tests:

```bash
cd backend && pytest             # matching, date/time parsing, notes, tool flow
cd frontend && npm test          # field-mapping layer
```

Manual test scenarios: [docs/TESTING.md](docs/TESTING.md).

## How it works

```
Browser (React)                         FastAPI                          Gemini Live
 mic → AudioWorklet → 16 kHz PCM ──ws──▶ VoiceBridge ──────────────────▶ gemini-live-1
 speaker ◀── 24 kHz PCM ◀───────────ws── (holds API key) ◀────────────── audio + transcripts
                                          │  tool call: update_activity_fields(names as heard)
                                          ▼
                                    ToolHandler: resolve names against the catalog,
                                    parse dates/times, sanitise notes → patch of real options
 form store ◀── apply_patch ─────────────┘
   applies + verifies → patch_result ───▶ result back to Gemini (applied / needs_clarification /
                                          not_found / invalid) → assistant speaks
```

- **Extraction**: Gemini calls `update_activity_fields`, passing only the fields the user
  actually mentioned and the names as heard.
- **Field mapping**: `backend/app/tools.py` resolves each value against the catalog, the
  date/time parser or the fixed list. Ambiguous names (for example two people called "John
  Smith") come back as `needs_clarification` with the candidates, and the assistant asks
  which one. Unknown names come back as `not_found`. Nothing is invented.
- **Population**: `frontend/src/lib/fieldMapping.ts` applies the patch to the form store.
  Each patch key maps to exactly one field. After applying, the store re-reads its values
  and reports only verified fields back. Fields that were not mentioned are left alone.
- **Autocomplete fields** only ever hold real `{id, label}` options. Text typed but not
  selected is flagged at review.
- **Notes**: model-written HTML is sanitised on the server and loaded into the TipTap editor.
  New notes are appended by default.
- **Transcription**: the user's words, from Gemini's input transcription, kept verbatim and
  separate from Notes.
- **Manual edits** are reported to the model, so it doesn't overwrite them based on stale
  values.
- **Saving**: there are two ways to save, and both need the review screen to be open:
  - the **Confirm & Save** button;
  - a spoken confirmation. `submit_activity` is refused unless `open_review` ran first, the
    form hasn't changed since the review, and the user's own transcribed words after the
    review include a clear "yes / save / confirm".
- **Resilience**: sliding-window context compression lifts the 15-minute session limit.
  Session-resumption handles let a dropped or recycled connection reconnect with the
  conversation intact. If Gemini fails, the form is untouched and still works by hand.

## Files

| Path | Purpose |
|---|---|
| `backend/app/main.py` | REST API (`/api/options`, `/api/meta`, `/api/activities`) and `/ws/voice` |
| `backend/app/live_session.py` | Browser ⇄ Gemini Live bridge, protocol documented at the top |
| `backend/app/tools.py` | Function declarations and field-mapping and validation handlers |
| `backend/app/prompts.py` | System instruction for both modes |
| `backend/app/catalog.py` | Fuzzy name matching that never guesses |
| `backend/app/datetime_parse.py` | "last Monday", "15th of January", "3 pm" and so on |
| `backend/app/notes.py` | Notes HTML sanitiser |
| `backend/app/validation.py` | Required fields, review fingerprint, model-facing summary |
| `backend/app/db.py`, `seed.py` | SQLite catalog and saved activities |
| `frontend/src/voice/voiceSession.ts` | WebSocket client, mic and player, state machine, tool-action handling |
| `frontend/src/lib/fieldMapping.ts` | Field-mapping layer with verification |
| `frontend/src/state/formStore.ts` | Controlled form state, voice markers, manual-edit tracking |
| `frontend/src/components/*` | Form, autocomplete, editor, voice panel, review, toasts |
| `frontend/public/worklets/pcm-recorder.js` | Microphone downsampling to 16 kHz PCM16 |

## Phase map

| Phase | Where |
|---|---|
| 1 Inspect the form | Screenshot only; the form is rebuilt in `ActivityForm.tsx` (see "Integration path") |
| 2 Voice UI | `VoiceAssistant.tsx`: orb, states, transcript, controls, progress |
| 3 Gemini Live | `live_session.py`, `micCapture.ts`, `pcmPlayer.ts` |
| 4 Extraction | `tools.py` (declarations), `prompts.py` |
| 5 Field mapping | `tools.py` handlers, `fieldMapping.ts`, `formStore.ts` |
| 6 Autocomplete and dropdowns | `catalog.py`, `Combobox.tsx` |
| 7 Notes and transcription | `notes.py`, `RichTextEditor.tsx`, Transcription tab |
| 8 Guided mode and validation | `prompts.py` modes, `set_interaction_mode`, `validation.py` / `.ts` |
| 9 Review and confirmation | `open_review` / `submit_activity`, `ReviewDialog.tsx` |
| 10 Tests | `backend/tests`, `frontend/src/lib/*.test.ts`, `docs/TESTING.md` |

## Not included

- **By Proxy** user selector: not among the listed fields.
- The "+" (create new client) button: voice must never create records.
- Saved drafts: the spec makes them optional.
- **Voice can't attach files.** When the user mentions attachments, the assistant highlights
  Select Files and asks them to use Choose Files.
