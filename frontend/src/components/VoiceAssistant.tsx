import {
  ChevronDown, Eraser, ListChecks, Loader2, Mic, MicOff, Pause, Play, RefreshCw, Repeat2, Send, Sparkles, X,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { progress } from "../lib/validation";
import { useFormStore } from "../state/formStore";
import { useUiStore } from "../state/uiStore";
import {
  activityOf, clearSession, repeatQuestion, retry, sendText, setMode, setPanelOpen, startMic, startSession, stopSession,
  togglePause, useVoice, type Activity,
} from "../voice/voiceSession";

const LABEL: Record<Activity, string> = {
  idle: "Voice assistant is off",
  connecting: "Connecting…",
  listening: "Listening",
  processing: "Processing…",
  speaking: "Speaking",
  paused: "Paused",
  textonly: "Text only (no microphone)",
  error: "Connection problem",
};

const ORB_COLOR: Record<Activity, string> = {
  idle: "from-slate-400 to-slate-500",
  connecting: "from-slate-400 to-violet-400",
  listening: "from-violet-500 to-fuchsia-500",
  processing: "from-amber-400 to-orange-500",
  speaking: "from-sky-400 to-indigo-500",
  paused: "from-slate-300 to-slate-400",
  textonly: "from-amber-300 to-amber-500",
  error: "from-red-400 to-red-600",
};

function useActivity(): Activity {
  const state = useVoice();
  const [, tick] = useState(0);
  // Re-evaluate periodically: "processing" depends on time since the user last spoke.
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 250);
    return () => clearInterval(t);
  }, []);
  return activityOf(state);
}

function Orb({ activity, level, size = 64 }: { activity: Activity; level: number; size?: number }) {
  const scale = activity === "listening" ? 1 + Math.min(level * 6, 0.35) : 1;
  return (
    <div className="relative grid place-items-center" style={{ width: size, height: size }}>
      {(activity === "listening" || activity === "speaking") && (
        <span className={`orb-ring absolute inset-0 rounded-full bg-gradient-to-br ${ORB_COLOR[activity]}`} />
      )}
      {activity === "processing" || activity === "connecting" ? (
        <span className="orb-spin absolute inset-1 rounded-full border-4 border-white/40 border-t-white" />
      ) : null}
      <span
        className={`relative grid place-items-center rounded-full bg-gradient-to-br text-white shadow-lg transition-transform duration-75 ${ORB_COLOR[activity]}`}
        style={{ width: size * 0.78, height: size * 0.78, transform: `scale(${scale})` }}
      >
        {activity === "idle" || activity === "error" || activity === "textonly" ? <MicOff size={size * 0.32} /> : <Mic size={size * 0.32} />}
      </span>
    </div>
  );
}

export function VoiceAssistant() {
  const activity = useActivity();
  const { status, paused, mode, lines, lastQuestion, error, micError, panelOpen, micLevel } = useVoice();
  const values = useFormStore((s) => s.values);
  const setReviewOpen = useUiStore((s) => s.setReviewOpen);
  const [text, setText] = useState("");
  const scroller = useRef<HTMLDivElement>(null);
  const prog = progress(values);
  const live = status === "ready" || status === "connecting";

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight });
  }, [lines]);

  if (!panelOpen) {
    return (
      <button
        onClick={() => { setPanelOpen(true); if (status === "idle") void startSession(); }}
        className="fixed bottom-6 right-6 z-30 flex items-center gap-3 rounded-full bg-white py-2 pl-2 pr-5 shadow-xl ring-1 ring-slate-200 hover:shadow-2xl"
        aria-label="Open voice assistant"
      >
        <Orb activity={activity} level={micLevel} size={48} />
        <span className="text-sm font-medium text-slate-800">{status === "idle" ? "Fill by voice" : LABEL[activity]}</span>
      </button>
    );
  }

  return (
    <section className="fixed bottom-6 right-6 z-30 flex max-h-[80vh] w-[380px] flex-col overflow-hidden rounded-2xl bg-white shadow-2xl ring-1 ring-slate-200" aria-label="Voice assistant">
      <header className="flex items-center gap-3 border-b px-4 py-3">
        <Orb activity={activity} level={micLevel} />
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-1.5 text-sm font-semibold text-slate-900">
            <Sparkles size={14} className="text-violet-600" /> Activity Assistant
          </div>
          <div className="text-xs text-slate-500" aria-live="polite">{LABEL[activity]}</div>
        </div>
        <button onClick={() => setPanelOpen(false)} className="rounded p-1 text-slate-500 hover:bg-slate-100" aria-label="Minimise">
          <ChevronDown size={18} />
        </button>
      </header>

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
        <div className="ml-auto flex items-center gap-2" title={`${prog.filled} of ${prog.total} key fields filled`}>
          <div className="h-1.5 w-20 overflow-hidden rounded-full bg-slate-200">
            <div className="h-full rounded-full bg-violet-600 transition-all" style={{ width: `${prog.pct}%` }} />
          </div>
          <span className="tabular-nums text-slate-600">{prog.filled}/{prog.total}</span>
        </div>
      </div>

      {error && (
        <div className="flex items-start gap-2 border-b bg-red-50 px-4 py-2.5 text-sm text-red-700">
          <span className="flex-1">{error.message.replace(/[.\s]*$/, ".")} Your form is unchanged; you can keep filling it by hand.</span>
          {error.recoverable && (
            <button onClick={() => void retry()} className="inline-flex items-center gap-1 rounded bg-white px-2 py-1 text-xs font-medium ring-1 ring-red-200">
              <RefreshCw size={12} /> Retry
            </button>
          )}
        </div>
      )}

      {micError && status === "ready" && (
        <div className="flex items-start gap-2 border-b bg-amber-50 px-4 py-2.5 text-sm text-amber-800">
          <MicOff size={16} className="mt-0.5 shrink-0" />
          <span className="flex-1">{micError} Meanwhile you can type below; replies are still spoken.</span>
          <button onClick={() => void startMic()} className="inline-flex shrink-0 items-center gap-1 rounded bg-white px-2 py-1 text-xs font-medium ring-1 ring-amber-200">
            <RefreshCw size={12} /> Retry mic
          </button>
        </div>
      )}

      {lastQuestion && (
        <div className="border-b bg-violet-50 px-4 py-2.5 text-sm text-violet-900">
          <div className="text-[11px] font-medium uppercase tracking-wide text-violet-500">Assistant asks</div>
          {lastQuestion}
        </div>
      )}

      <div ref={scroller} className="min-h-[140px] flex-1 space-y-2 overflow-auto px-4 py-3 text-sm">
        {lines.length === 0 && (
          <p className="text-slate-400">
            {status === "idle"
              ? "Press the mic and describe your activity, e.g. “I had a call with ABC Capital today at 3 PM about the quarterly investment review.”"
              : "Live transcript appears here."}
          </p>
        )}
        {lines.map((l) => (
          <div key={l.id} className={l.role === "user" ? "text-right" : ""}>
            <span className={`inline-block max-w-[85%] rounded-2xl px-3 py-1.5 text-left ${l.role === "user" ? "bg-slate-900 text-white" : "bg-slate-100 text-slate-800"}`}>
              {l.text}
            </span>
          </div>
        ))}
      </div>

      <form
        className="flex items-center gap-2 border-t px-3 py-2"
        onSubmit={(e) => { e.preventDefault(); sendText(text); setText(""); }}
      >
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          disabled={status !== "ready"}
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
