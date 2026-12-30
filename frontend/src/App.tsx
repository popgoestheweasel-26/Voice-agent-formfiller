import { CheckCircle2, ListChecks, X } from "lucide-react";
import { useEffect, useState } from "react";
import { ActivityForm } from "./components/ActivityForm";
import { ConfigPanel } from "./components/ConfigPanel";
import { MeetingNotes } from "./components/MeetingNotes";
import { PanelErrorBoundary } from "./components/PanelErrorBoundary";
import { ReviewDialog } from "./components/ReviewDialog";
import { Toasts } from "./components/Toasts";
import { VoiceAssistant } from "./components/VoiceAssistant";
import { fetchMeta } from "./lib/api";
import { clock } from "./meeting/format";
import { isRecording, useElapsed, useMeeting } from "./meeting/meetingRecorder";
import { configureTts } from "./voice/tts";
import { configureBargeIn, configureMic } from "./voice/voiceSession";
import { useUiStore } from "./state/uiStore";

export default function App() {
  const setMeta = useUiStore((s) => s.setMeta);
  const toast = useUiStore((s) => s.toast);
  const lastSaved = useUiStore((s) => s.lastSaved);
  const reviewOpen = useUiStore((s) => s.reviewOpen);
  const setReviewOpen = useUiStore((s) => s.setReviewOpen);
  const [reviewed, setReviewed] = useState(false);
  const [tab, setTab] = useState<"activity" | "meetings" | "config">("activity");
  const recording = useMeeting(isRecording);
  const elapsed = useElapsed();
  const reminderOpen = useMeeting((s) => s.reminder !== null);
  const resumable = useMeeting((s) => s.resumable !== null && s.status === "idle");

  useEffect(() => {
    fetchMeta().then((m) => { setMeta(m); configureTts(m.tts_engine !== "browser"); configureBargeIn(m.barge_in); configureMic(m.mic_sensitivity); }).catch(() => toast("Could not reach the backend. Start it on port 8000.", "error"));
  }, [setMeta, toast]);

  // After a review has been opened once, keep highlighting missing required fields.
  useEffect(() => { if (reviewOpen) setReviewed(true); }, [reviewOpen]);

  return (
    <div className="mx-auto max-w-6xl px-4 py-8 pb-32">
      <nav className="mb-4 flex items-center gap-1" aria-label="Sections">
        {([["activity", "Activity form"], ["meetings", "Meeting notes"], ["config", "Configuration"]] as const).map(([key, label]) => (
          <button
            key={key}
            onClick={() => setTab(key)}
            aria-current={tab === key ? "page" : undefined}
            className={`whitespace-nowrap rounded-md px-3 py-2 text-sm font-medium sm:px-4 ${tab === key ? "bg-white text-slate-900 shadow-sm ring-1 ring-slate-200" : "text-slate-600 hover:bg-white/60"}`}
          >
            {label}
          </button>
        ))}
        {recording && tab !== "meetings" && (
          <button onClick={() => setTab("meetings")} className="ml-auto inline-flex items-center gap-2 rounded-full bg-red-50 px-3 py-1.5 text-xs font-medium text-red-700 ring-1 ring-red-200">
            <span className="h-2 w-2 animate-pulse rounded-full bg-red-600" /> Recording meeting · {clock(elapsed)}
            {reminderOpen && <span className="rounded bg-amber-100 px-1.5 text-amber-800">Continue?</span>}
          </button>
        )}
        {resumable && tab !== "meetings" && (
          <button onClick={() => setTab("meetings")} className="ml-auto inline-flex items-center gap-2 rounded-full bg-amber-50 px-3 py-1.5 text-xs font-medium text-amber-800 ring-1 ring-amber-200">
            A meeting recording was interrupted · Resume
          </button>
        )}
      </nav>
      {tab === "config" ? (
        <div className="rounded-lg bg-white shadow-sm ring-1 ring-slate-200">
          <header className="border-b border-slate-200 px-7 py-5">
            <h1 className="text-2xl font-semibold text-slate-900">Configuration</h1>
            <p className="mt-1 text-sm text-slate-500">The company CRM: its connection values and the CRM numbers of the form's choices.</p>
          </header>
          <PanelErrorBoundary>
            <ConfigPanel />
          </PanelErrorBoundary>
        </div>
      ) : tab === "meetings" ? (
        <div className="rounded-lg bg-white shadow-sm ring-1 ring-slate-200">
          <header className="border-b border-slate-200 px-7 py-5">
            <h1 className="text-2xl font-semibold text-slate-900">Meeting notes</h1>
          </header>
          <PanelErrorBoundary>
            <MeetingNotes />
          </PanelErrorBoundary>
        </div>
      ) : (
      <div className="rounded-lg bg-white shadow-sm ring-1 ring-slate-200">
        <header className="flex items-center justify-between border-b border-slate-200 px-7 py-5">
          <h1 className="text-2xl font-semibold text-slate-900">Activity</h1>
          <div className="flex items-center gap-4">
            <button
              onClick={() => setReviewOpen(true)}
              className="inline-flex items-center gap-2 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
            >
              <ListChecks size={16} /> Review &amp; Save
            </button>
            <X size={22} className="text-slate-400" aria-hidden />
          </div>
        </header>
        {lastSaved && (
          <div className="flex items-center gap-2 border-b bg-emerald-50 px-7 py-2.5 text-sm text-emerald-800">
            <CheckCircle2 size={16} /> Activity {lastSaved.id} saved. The form has been reset for the next activity.
          </div>
        )}
        <ActivityForm showMissing={reviewed} />
      </div>
      )}
      {tab === "activity" && <VoiceAssistant />}
      <ReviewDialog />
      <Toasts />
    </div>
  );
}
