import {
  ChevronDown, Eraser, ListChecks, Loader2, Mic, MicOff, Pause, Play, RefreshCw, Repeat2, Send, Sparkles,
  Volume2, VolumeX, X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { progress } from "../lib/validation";
import { useFormStore } from "../state/formStore";
import { useUiStore } from "../state/uiStore";
import {
  activityOf, clearSession, interruptAssistant, repeatQuestion, retry, sendText, setMode, setPanelOpen, startMic,
  setBargeInSensitivity, setMicSensitivity, MIC_SENSITIVITIES, type MicSensitivity, startSession, stopSession, togglePause, toggleTts, useVoice, type Activity,
} from "../voice/voiceSession";
import { SENSITIVITIES, type Sensitivity } from "../voice/bargeIn";
import { isRecording, useMeeting } from "../meeting/meetingRecorder";
import { ProviderBar } from "./ProviderBar";

export const ACTIVITY_LABEL: Record<Activity, string> = {
  idle: "Idle",
  connecting: "Connecting…",
  listening: "Listening",
  hearing: "Listening… (speech detected)",
  transcribing: "Transcribing… (mic paused)",
  processing: "Filling the form… (mic paused)",
  updating_fields: "Updating fields… (mic paused)",
  needs_clarification: "Needs clarification",
  ready_for_review: "Ready for review",
  saving: "Saving…",
  speaking: "Speaking",
  paused: "Paused",
  textonly: "Text only (no microphone)",
  error: "Error",
};

const ORB_COLOR: Record<Activity, string> = {
  idle: "from-slate-400 to-slate-500",
  connecting: "from-slate-400 to-violet-400",
  listening: "from-violet-500 to-fuchsia-500",
  hearing: "from-fuchsia-500 to-pink-500",
  transcribing: "from-amber-400 to-orange-500",
  processing: "from-amber-400 to-orange-500",
  updating_fields: "from-emerald-400 to-teal-500",
  needs_clarification: "from-sky-400 to-blue-500",
  ready_for_review: "from-emerald-500 to-green-600",
  saving: "from-emerald-500 to-green-600",
  speaking: "from-sky-400 to-indigo-500",
  paused: "from-slate-300 to-slate-400",
  textonly: "from-amber-300 to-amber-500",
  error: "from-red-400 to-red-600",
};

const BUSY: Activity[] = ["connecting", "transcribing", "processing", "updating_fields", "saving"];

function Orb({ activity, level, size = 64 }: { activity: Activity; level: number; size?: number }) {
  const scale = activity === "listening" || activity === "hearing" ? 1 + Math.min(level * 6, 0.35) : 1;
  return (
    <div className="relative grid place-items-center" style={{ width: size, height: size }}>
      {(activity === "hearing" || activity === "speaking") && (
        <span className={`orb-ring absolute inset-0 rounded-full bg-gradient-to-br ${ORB_COLOR[activity]}`} />
      )}
      {BUSY.includes(activity) && <span className="orb-spin absolute inset-1 rounded-full border-4 border-white/40 border-t-white" />}
      <span
        className={`relative grid place-items-center rounded-full bg-gradient-to-br text-white shadow-lg transition-transform duration-75 ${ORB_COLOR[activity]}`}
        style={{ width: size * 0.78, height: size * 0.78, transform: `scale(${scale})` }}
      >
        {["idle", "error", "textonly"].includes(activity) ? <MicOff size={size * 0.32} /> : <Mic size={size * 0.32} />}
      </span>
    </div>
  );
}

export function VoiceAssistant() {
  const state = useVoice();
  const activity = activityOf(state);
  const { bargeIn, micSensitivity, status, paused, mode, lines, lastQuestion, error, micError, panelOpen, micLevel, speaking, ttsOn } = state;
  const values = useFormStore((s) => s.values);
  const setReviewOpen = useUiStore((s) => s.setReviewOpen);
  const [text, setText] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const prog = progress(values);
  const live = status === "ready" || status === "connecting";
  const meetingBusy = useMeeting(isRecording);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [lines]);

  if (!panelOpen) {
    return (
      <button
        onClick={() => { setPanelOpen(true); if (status === "idle" && !meetingBusy) void startSession(); }}
        className="fixed bottom-6 right-6 z-30 flex items-center gap-3 rounded-full bg-white py-2 pl-2 pr-5 shadow-xl ring-1 ring-slate-200 hover:shadow-2xl"
        aria-label="Open voice assistant"
      >
        <Orb activity={activity} level={micLevel} size={48} />
        <span className="text-sm font-medium text-slate-800">{status === "idle" ? "Fill by voice" : ACTIVITY_LABEL[activity]}</span>
      </button>
    );
  }

  return (
    <section className="fixed bottom-6 right-6 z-30 flex max-h-[86vh] w-[400px] flex-col overflow-hidden rounded-2xl bg-white shadow-2xl ring-1 ring-slate-200" aria-label="Voice assistant">
      <header className="flex items-center gap-3 border-b px-4 py-3">
        <button onClick={() => speaking && interruptAssistant()} aria-label={speaking ? "Stop speaking" : "Assistant status"} className="rounded-full">
          <Orb activity={activity} level={micLevel} />
        </button>
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <Sparkles size={14} className="text-violet-600" /> Activity Assistant
          </div>
          <div className="text-xs text-slate-500" aria-live="polite" data-testid="activity-label">{ACTIVITY_LABEL[activity]}</div>
        </div>
        <button onClick={toggleTts} className="rounded p-1 text-slate-500 hover:bg-slate-100" aria-label={ttsOn ? "Mute spoken replies" : "Speak replies"}>
          {ttsOn ? <Volume2 size={18} /> : <VolumeX size={18} />}
        </button>
        <button onClick={() => setPanelOpen(false)} className="rounded p-1 text-slate-500 hover:bg-slate-100" aria-label="Minimise">
          <ChevronDown size={18} />
        </button>
      </header>

      <ProviderBar />

      {meetingBusy && !live && (
        <div className="border-b bg-amber-50 px-4 py-2.5 text-sm text-amber-900">
          A meeting is being recorded, so the microphone is in use. End the meeting first to fill the form by voice.
        </div>
      )}

      <div className="flex items-center gap-2 border-b px-4 py-2 text-xs">
        <span className="text-slate-500">Mode</span>
        <div className="inline-flex rounded-md bg-slate-100 p-0.5">
          {(["continuous", "guided"] as const).map((m) => (
            <button
              key={m}
              onClick={() => setMode(m)}
              className={`rounded px-2.5 py-1 capitalize ${mode === m ? "bg-white font-medium text-slate-900 shadow-sm" : "text-slate-600"}`}
            >
              {m}
            </button>
          ))}
        </div>
        <label
          className="flex items-center gap-1 text-slate-500"
          title="How easily talking over the assistant stops it. Use Low (or headphones) if it stops by itself; Off to only stop it by tapping the orb."
        >
          Interrupt
          <select
            value={bargeIn}
            onChange={(e) => setBargeInSensitivity(e.target.value as Sensitivity)}
            className="rounded border border-slate-200 bg-white px-1 py-0.5 text-xs capitalize text-slate-700"
            aria-label="Interrupt sensitivity"
          >
            {SENSITIVITIES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <label
          className="flex items-center gap-1 text-slate-500"
          title="How quiet a voice still counts as speech. Low for a noisy room (only a clear, close voice); High if you speak softly or sit away from the microphone."
        >
          Mic
          <select
            value={micSensitivity}
            onChange={(e) => setMicSensitivity(e.target.value as MicSensitivity)}
            className="rounded border border-slate-200 bg-white px-1 py-0.5 text-xs capitalize text-slate-700"
            aria-label="Microphone sensitivity"
          >
            {MIC_SENSITIVITIES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <div className="ml-auto flex items-center gap-2" title={`${prog.filled} of ${prog.total} key fields filled`}>
          <div className="h-1.5 w-20 overflow-hidden rounded-full bg-slate-200">
            <div className="h-full rounded-full bg-violet-600 transition-all" style={{ width: `${prog.pct}%` }} />
          </div>
          <span className="tabular-nums text-slate-600">{prog.filled}/{prog.total}</span>
        </div>
      </div>

      {error && (
        <div className="flex items-start gap-2 border-b bg-red-50 px-4 py-2.5 text-sm text-red-700" role="alert">
          <span className="flex-1">{error.message.replace(/[.\s]*$/, ".")} Your form is unchanged; you can keep filling it by hand.</span>
          {error.recoverable && (
            <button onClick={() => void retry()} className="inline-flex shrink-0 items-center gap-1 rounded bg-white px-2 py-1 text-xs font-medium ring-1 ring-red-200">
              <RefreshCw size={12} /> Retry
            </button>
          )}
        </div>
      )}

      {micError && status === "ready" && (
        <div className="flex items-start gap-2 border-b bg-amber-50 px-4 py-2.5 text-sm text-amber-800">
          <MicOff size={16} className="mt-0.5 shrink-0" />
          <span className="flex-1">{micError} Meanwhile you can type below.</span>
          <button onClick={() => void startMic()} className="inline-flex shrink-0 items-center gap-1 rounded bg-white px-2 py-1 text-xs font-medium ring-1 ring-amber-200">
            <RefreshCw size={12} /> Retry mic
          </button>
        </div>
      )}

      {lastQuestion && (
        <div className={`border-b px-4 py-2.5 text-sm ${activity === "needs_clarification" ? "bg-sky-50 text-sky-900" : "bg-violet-50 text-violet-900"}`}>
          <div className="text-[11px] font-medium uppercase tracking-wide opacity-70">
            {activity === "needs_clarification" ? "Needs your answer" : "Assistant asks"}
          </div>
          {lastQuestion}
        </div>
      )}

      <div ref={scroller} className="min-h-[120px] flex-1 space-y-2 overflow-auto px-4 py-3 text-sm">
        {lines.length === 0 && (
          <p className="text-slate-400">
            {status === "idle"
              ? "Press Start and describe your activity, e.g. “I had a call with Rahul Sharma from ABC Technologies yesterday at 3 PM about the enterprise software deal.”"
              : "Live transcript appears here."}
          </p>
        )}
        {lines.map((l) => (
          <div key={l.id} className={l.role === "user" ? "text-right" : ""}>
            <span className={`inline-block max-w-[85%] rounded-2xl px-3 py-1.5 text-left ${
              l.role === "user" ? "bg-slate-900 text-white" : l.kind === "error" ? "bg-red-50 text-red-800" : "bg-slate-100 text-slate-800"
            }`}>
              {l.text}
            </span>
          </div>
        ))}
      </div>

      <form className="flex items-center gap-2 border-t px-3 py-2" onSubmit={(e) => { e.preventDefault(); sendText(text); setText(""); }}>
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          disabled={status !== "ready"}
          maxLength={1500}
          placeholder={status === "ready" ? "Or type a message…" : "Start the assistant to type"}
          className="flex-1 rounded-md border border-slate-200 px-2.5 py-1.5 text-sm outline-none focus:border-slate-400 disabled:bg-slate-50"
        />
        <button type="submit" disabled={status !== "ready" || !text.trim()} className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100 disabled:opacity-40" aria-label="Send">
          <Send size={16} />
        </button>
      </form>

      <footer className="grid grid-cols-5 gap-1 border-t bg-slate-50 px-2 py-2">
        <Ctl
          label={live ? "Stop" : "Start"}
          onClick={() => (live ? stopSession() : startSession())}
          disabled={!live && meetingBusy}
          icon={status === "connecting" ? <Loader2 size={18} className="animate-spin" /> : live ? <X size={18} /> : <Mic size={18} />}
          primary={!live}
        />
        <Ctl label={paused ? "Resume" : "Pause"} disabled={status !== "ready"} onClick={togglePause} icon={paused ? <Play size={18} /> : <Pause size={18} />} />
        <Ctl label="Repeat" disabled={status !== "ready"} onClick={repeatQuestion} icon={<Repeat2 size={18} />} />
        <Ctl label="Review" onClick={() => setReviewOpen(true)} icon={<ListChecks size={18} />} />
        <Ctl label="Clear" onClick={() => void clearSession()} icon={<Eraser size={18} />} />
      </footer>
    </section>
  );
}

function Ctl({ label, icon, onClick, disabled, primary }: { label: string; icon: React.ReactNode; onClick: () => void; disabled?: boolean; primary?: boolean }) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className={`flex flex-col items-center gap-0.5 rounded-md py-1.5 text-[11px] disabled:opacity-40 ${primary ? "bg-violet-600 text-white hover:bg-violet-700" : "text-slate-700 hover:bg-slate-200"}`}
    >
      {icon}
      {label}
    </button>
  );
}
