# Test procedure

Run the automated tests first:

```bash
cd backend && pytest
cd frontend && npm test
```

## Setup for the manual tests

1. Start the backend and the frontend (see the README).
2. Open http://localhost:5173 and press the mic button.

The demo catalog in `backend/app/seed.py` contains the names used below. Each test starts
from a fresh page unless it says otherwise. You can type into the panel's text box
instead of speaking.

## Scenarios

**1. Complete activity in one sentence**
Say: "I had a call with ABC Capital today at 3 PM. The topic was quarterly investment
review. We discussed ABC Capital and XYZ Finance, along with the latest equity research."

Expected:
- Client = ABC Capital, Date = today, Time = 15:00, Format = Call, Topic = Quarterly
  Investment Review, Companies = ABC Capital and XYZ Finance.
- Equity research matches two items, so the assistant asks which one. Answer, and that
  item is added.
- Each filled field shows the Voice badge and a toast.

**2. Information given gradually (continuous mode)**
Say "I met with Bluewater." The client is set and the assistant asks a follow-up. Then
say "We discussed their portfolio strategy." The topic, and possibly notes, are filled.

**3. Changing the date**
Say "Actually it was last Monday." Only Date changes, to the most recent Monday before
today. Say "15th of January." The date becomes that day, and the assistant mentions the
year it assumed.

**4. Correcting a company**
After XYZ Finance is added, say "Not XYZ Finance, I meant XYZ Financial Group." XYZ
Finance is removed and XYZ Financial Group is added. Nothing is duplicated.

**5. Several companies**
Say "We discussed Contoso, Fabrikam and Northwind." All three are added as chips. Saying
"Contoso" again does not add it twice.

**6. Detailed notes**
Dictate a minute of notes with figures, dates and action items. They appear in Notes as
paragraphs and bullets, and every fact is kept. The Transcription tab has your wording
verbatim. Dictate more: the new notes are appended, not replacing the old ones.

**7. Required field not mentioned**
Describe a meeting without saying who it was with. The assistant asks for the Fund Client
/ Company Exec. Press Review & Save: the field is highlighted red and Confirm is disabled.

**8. Several autocomplete matches**
Say "The meeting was with John Smith." The assistant names both John Smiths, and nothing
is filled. Say "the one at Northwind": John Smith (CFO, Northwind Holdings) is selected.

**9. Corporate Access**
Say "Mark this as corporate access." The checkbox is ticked. Then say "Untick corporate
access": it is cleared. Mentioning access in passing, without a request, does not
change it.

**10. Repeat the question**
Press Repeat, or say "Can you repeat that?" The assistant repeats its last question. The
question is also shown in the panel under "Assistant asks".

**11. Interrupting the assistant**
Start talking while it is speaking. Its audio stops at once and it answers what you said.

**12. Gemini connection fails**
Option A: stop the backend. Option B: set a wrong `GEMINI_API_KEY` and restart.

Expected:
- The panel shows the error and a Retry button.
- The form keeps its values and still works by hand.
- With no key at all, the panel says GEMINI_API_KEY is not set.

**13. Reviewing and editing**
Say "I'm done" or press Review & Save. The review lists every field and marks the voice
ones. Press the pencil on Topic: the dialog closes and Topic is focused. Edit it by hand,
then tell the assistant to save.

Expected: it refuses, because the form changed after the review, and re-opens the review.

**14. Confirming the save**
In the review, the assistant asks whether to save. Say "yes, save it". The activity is
stored, and a toast and a banner show its id. Check it at `GET /api/activities`.

Repeat the test, but say "no, wait". Nothing is saved.

## Also check

- **Guided mode.** Switch to Guided. The assistant asks one question per missing field, in
  order.
- **Pause.** While paused, speech is not sent to Gemini.
- **Clear.** It ends the session and clears the transcript; the form keeps its values.
- **Typed but not selected.** Type in Companies without selecting anything, then open
  Review. It flags the typed text.
- **File attachments.** Say "I want to attach the deck." The Select Files field is
  highlighted and the assistant asks you to use Choose Files.
- **File limit.** Attach six files. Only five are kept, and a warning appears.


Want a cheaper alternative 
whisper ollama and piper 