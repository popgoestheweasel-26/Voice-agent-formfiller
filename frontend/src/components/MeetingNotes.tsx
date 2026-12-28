import {
  AlertTriangle, Bell, CheckCircle2, Circle, ClipboardCopy, Clock, Download, FileAudio, FileText, HelpCircle, Info,
  Lightbulb, ListChecks, Loader2, Lock, Mic, MicOff, Pencil, Plus, RefreshCw, Save, ShieldCheck, Square, StickyNote,
  Target, Trash2, WifiOff, X,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { audioUrl, deleteMeeting, getMeeting, listMeetings, saveSummary, summarizeMeeting } from "../meeting/api";
import {
  NO_DECISIONS, NOT_SPECIFIED, clock, download, duration, lineTimes, meetingTitle, slug, summaryMarkdown, transcriptText,
} from "../meeting/format";
import {
  checkMicPermission, continueMeeting, discardResumable, dismissNotice, endMeeting, isRecording, resumeAfterReload, retryMicrophone,
  startMeeting, useElapsed, useMeeting,
} from "../meeting/meetingRecorder";
import type { ActionItem, Meeting, MeetingListItem, MeetingStatus, MeetingSummary, Segment, Statement } from "../meeting/types";
import { useUiStore } from "../state/uiStore";

const STATUS_LABEL: Record<MeetingStatus, string> = {
  recording: "Recording",
  transcribing: "Transcribing",
  summarizing: "Writing summary",
  done: "Summary ready",
  failed: "Summary failed",
  interrupted: "Interrupted",
};
const ACTIVE: MeetingStatus[] = ["recording", "transcribing", "summarizing"];

export function MeetingNotes() {
  const [items, setItems] = useState<MeetingListItem[]>([]);
  const [selected, setSelected] = useState<string | null>(null);
  const lastEndedId = useMeeting((s) => s.lastEndedId);
  const recording = useMeeting(isRecording);
  const toast = useUiStore((s) => s.toast);

  const refresh = useCallback(() => {
    listMeetings().then(setItems).catch(() => toast("Could not load meetings. Is the backend running?", "error"));
  }, [toast]);

  useEffect(refresh, [refresh]);
  useEffect(() => { void checkMicPermission(); }, []);
  useEffect(() => {
    if (lastEndedId) { setSelected(lastEndedId); refresh(); }
  }, [lastEndedId, refresh]);
  useEffect(() => {
    if (recording) setSelected(null);
  }, [recording]);

  return (
    <div className="grid gap-6 p-6 lg:grid-cols-[360px_1fr]">
      <div className="space-y-6">
        <Recorder />
        <section aria-label="Past meetings">
          <h2 className="mb-2 text-sm font-semibold text-slate-700">Meetings</h2>
          {items.length === 0 && <p className="text-sm text-slate-400">No meetings recorded yet.</p>}
          <ul className="space-y-1">
            {items.map((m) => (
              <li key={m.id}>
                <button
                  onClick={() => setSelected(m.id)}
                  disabled={recording && m.status === "recording"}
                  className={`w-full rounded-md px-3 py-2 text-left text-sm ${selected === m.id ? "bg-violet-50 ring-1 ring-violet-200" : "hover:bg-slate-50"}`}
                >
                  <div className="truncate font-medium text-slate-900">{meetingTitle(m)}</div>
                  <div className="flex flex-wrap gap-x-2 text-xs text-slate-500">
                    <span>{new Date(m.created_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</span>
                    <span>· {duration(m.recorded_s)}</span>
                    <span className={m.status === "failed" || m.status === "interrupted" ? "text-amber-700" : ""}>· {STATUS_LABEL[m.status]}</span>
                  </div>
                </button>
              </li>
            ))}
          </ul>
        </section>
      </div>
      <div className="min-w-0">
        {selected && !recording
          ? <MeetingDetail id={selected} onChanged={refresh} onDeleted={() => { setSelected(null); refresh(); }} />
          : <LiveTranscript />}
      </div>
    </div>
  );
}

// ------------------------------------------------------------------ recorder
function Recorder() {
  const s = useMeeting();
  const [title, setTitle] = useState("");
  const elapsed = useElapsed();
  const live = s.status === "recording" || s.status === "ending" || s.status === "reconnecting";
  const nextReminder = s.reminderS - (elapsed % s.reminderS);

  return (
    <section className="rounded-lg border border-slate-200 p-4" aria-label="Meeting recorder">
      <h2 className="flex items-center gap-2 text-base font-semibold text-slate-900">
        <Mic size={18} className="text-violet-600" /> Record a meeting
      </h2>

      {s.resumable && s.status === "idle" && (
        <div className="mt-3 rounded-md bg-amber-50 p-3 text-sm text-amber-900" role="alert">
          <p>A recording was in progress when this page was reloaded. It is still running on the server for a few minutes.</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <button onClick={() => void resumeAfterReload()} className="rounded-md bg-red-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-red-700">
              Resume recording
            </button>
            <button onClick={() => void resumeAfterReload(true)} className="rounded-md bg-white px-3 py-1.5 text-xs font-medium ring-1 ring-amber-200 hover:bg-amber-100">
              End it &amp; summarise
            </button>
            <button onClick={discardResumable} className="px-2 text-xs underline">Dismiss</button>
          </div>
        </div>
      )}

      {!live && s.status !== "connecting" && (
        <form className="mt-3 space-y-3" onSubmit={(e) => { e.preventDefault(); void startMeeting(title); }}>
          <input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            maxLength={200}
            placeholder="Meeting title (optional)"
            aria-label="Meeting title"
            className="w-full rounded-md border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400"
          />
          <button type="submit" className="inline-flex w-full items-center justify-center gap-2 rounded-md bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700">
            <Circle size={14} fill="currentColor" /> Start recording
          </button>
          <MicStatus />
          <p className="flex items-start gap-1.5 text-xs text-slate-500">
            <Lock size={13} className="mt-0.5 shrink-0 text-emerald-600" />
            Private: recorded, transcribed and summarised on this server. Nothing is sent anywhere else.
          </p>
          <p className="flex items-start gap-1.5 text-xs text-slate-500">
            <Bell size={13} className="mt-0.5 shrink-0" />
            Every {Math.round(s.reminderS / 60)} minutes you'll hear a beep and be asked whether to continue. Recording carries on either way.
          </p>
        </form>
      )}

      {s.status === "connecting" && (
        <div className="mt-3 flex items-center gap-2 text-sm text-slate-600"><Loader2 size={16} className="animate-spin" /> Starting…</div>
      )}

      {live && (
        <div className="mt-3 space-y-3">
          <div className="flex items-center gap-3">
            {s.status === "reconnecting" ? (
              <WifiOff size={16} className="text-amber-600" aria-label="Reconnecting" />
            ) : (
              <span className="relative flex h-3 w-3" aria-label="Recording">
                <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-red-400 opacity-75" />
                <span className="relative inline-flex h-3 w-3 rounded-full bg-red-600" />
              </span>
            )}
            <span className="font-mono text-2xl tabular-nums text-slate-900" data-testid="meeting-clock">{clock(elapsed)}</span>
            <span className="text-xs font-medium uppercase tracking-wide text-red-700">
              {s.status === "reconnecting" ? "Reconnecting" : s.status === "ending" ? "Ending" : "Recording"}
            </span>
          </div>
          <RecordingStatus />
          <MicMeter level={s.micLevel} />
          {s.reminder ? <ReminderBanner /> : (
            <p className="flex items-center gap-1.5 text-xs text-slate-500">
              <Clock size={12} /> Next reminder in {clock(nextReminder)}
            </p>
          )}
          <button
            onClick={endMeeting}
            disabled={s.status === "ending"}
            className="inline-flex w-full items-center justify-center gap-2 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {s.status === "ending" ? <Loader2 size={16} className="animate-spin" /> : <Square size={14} fill="currentColor" />}
            End meeting &amp; summarise
          </button>
          <p className="text-[11px] text-slate-400">Keep this tab open. Your screen stays on while recording.</p>
        </div>
      )}

      {(s.notice || s.error) && (
        <div className={`mt-3 flex items-start gap-2 rounded-md px-3 py-2 text-sm ${s.error ? "bg-red-50 text-red-800" : "bg-amber-50 text-amber-900"}`} role="alert">
          <span className="flex-1">{s.error ?? s.notice}</span>
          <button onClick={dismissNotice} aria-label="Dismiss" className="shrink-0 opacity-60 hover:opacity-100"><X size={14} /></button>
        </div>
      )}
    </section>
  );
}

function MicStatus() {
  const mic = useMeeting((s) => s.mic);
  const text = { granted: "Microphone: allowed", prompt: "Microphone: the browser will ask for permission", denied: "Microphone: blocked. Allow it in the browser's site settings.", unknown: "Microphone: the browser will ask for permission" }[mic];
  return (
    <p className={`flex items-center gap-1.5 text-xs ${mic === "denied" ? "text-red-700" : "text-slate-500"}`} data-testid="mic-status">
      {mic === "denied" ? <MicOff size={13} /> : <Mic size={13} className={mic === "granted" ? "text-emerald-600" : ""} />} {text}
    </p>
  );
}

function RecordingStatus() {
  const pending = useMeeting((s) => s.pending);
  const lines = useMeeting((s) => s.segments.length);
  const status = useMeeting((s) => s.status);
  const llmOk = useMeeting((s) => s.models?.llmOk ?? true);
  const micWarning = useMeeting((s) => s.micWarning);
  let text = `Listening · ${lines} line${lines === 1 ? "" : "s"} transcribed`;
  if (pending === 1) text = `Transcribing… · ${lines} lines so far`;
  if (pending > 1) text = `Transcription is catching up (${pending} parts waiting) · ${lines} lines so far`;
  if (status === "reconnecting") text = "Connection lost: still recording here, reconnecting…";
  return (
    <div className="space-y-1 text-xs" role="status">
      <p className={pending > 1 || status === "reconnecting" ? "text-amber-700" : "text-slate-600"}>{text}</p>
      {!llmOk && <p className="text-amber-700">The summary model is not running. The meeting is still recorded; summarise it later.</p>}
      {micWarning && (
        <p className="flex flex-wrap items-center gap-2 rounded bg-amber-50 px-2 py-1 font-medium text-amber-800" role="alert" data-testid="mic-warning">
          <MicOff size={13} /> {micWarning}
          {micWarning.includes("Retry") && (
            <button onClick={retryMicrophone} className="rounded bg-white px-2 py-0.5 ring-1 ring-amber-200 hover:bg-amber-100">Retry</button>
          )}
        </p>
      )}
    </div>
  );
}

function ReminderBanner() {
  const reminder = useMeeting((s) => s.reminder)!;
  return (
    <div className="rounded-md border border-amber-200 bg-amber-50 p-3" role="alertdialog" aria-labelledby="meeting-reminder">
      <p id="meeting-reminder" className="flex items-start gap-2 text-sm font-medium text-amber-900">
        <Bell size={16} className="mt-0.5 shrink-0" /> {reminder.message}
      </p>
      {reminder.stopsInS != null && (
        <p className="mt-1 text-xs text-amber-800">The recording stops at the maximum length in {clock(reminder.stopsInS)}.</p>
      )}
      <div className="mt-2 flex flex-wrap gap-2">
        <button onClick={continueMeeting} className="rounded-md bg-violet-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-violet-700">
          Continue recording
        </button>
        <button onClick={endMeeting} className="rounded-md bg-white px-3 py-1.5 text-xs font-medium text-slate-800 ring-1 ring-slate-200 hover:bg-slate-50">
          End meeting &amp; summarise
        </button>
      </div>
      <p className="mt-2 text-[11px] text-amber-800">Recording continues while this is shown. You can also say “continue recording”.</p>
    </div>
  );
}

function MicMeter({ level }: { level: number }) {
  const pct = Math.min(100, Math.round(level * 400));
  return (
    <div className="flex items-center gap-2 text-[11px] text-slate-400">
      <Mic size={12} />
      <div className="h-1 flex-1 overflow-hidden rounded-full bg-slate-100">
        <div className="h-full bg-emerald-500 transition-all duration-100" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function LiveTranscript() {
  const segments = useMeeting((s) => s.segments);
  const status = useMeeting((s) => s.status);
  const end = useRef<HTMLDivElement>(null);
  // A block body on purpose: newer Chrome returns a Promise from scrollIntoView, and an effect
  // that returns anything but a cleanup function crashes React (the whole page went blank).
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [segments]);

  return (
    <section className="rounded-lg border border-slate-200 p-5" aria-label="Live transcript">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="text-sm font-semibold text-slate-700">Live transcript</h2>
        <span className="rounded bg-slate-100 px-2 py-0.5 text-[11px] text-slate-500">Raw: exactly as heard</span>
      </div>
      {segments.length === 0 ? (
        <p className="text-sm text-slate-400">
          {status === "recording" ? "Listening… lines appear a few seconds after people pause." : "Start a recording, or pick a meeting on the left."}
        </p>
      ) : (
        <ol className="max-h-[65vh] space-y-1.5 overflow-auto text-sm">
          {segments.map((g) => <TranscriptLine key={g.idx} g={g} />)}
          <div ref={end} />
        </ol>
      )}
    </section>
  );
}

function TranscriptLine({ g, highlight }: { g: Segment; highlight?: boolean }) {
  return (
    <li id={`line-${g.idx}`} className={`flex gap-3 rounded px-1 ${highlight ? "bg-yellow-100" : ""}`}>
      <span className="shrink-0 font-mono text-xs leading-5 text-slate-400">{clock(g.start_s)}</span>
      <span className={g.text === "[unclear]" ? "italic text-slate-400" : "text-slate-800"}>{g.text}</span>
    </li>
  );
}

// -------------------------------------------------------------- saved meeting
function MeetingDetail({ id, onChanged, onDeleted }: { id: string; onChanged: () => void; onDeleted: () => void }) {
  const [m, setM] = useState<Meeting | null>(null);
  const [tab, setTab] = useState<"summary" | "transcript">("summary");
  const [highlight, setHighlight] = useState<number[]>([]);
  const [editing, setEditing] = useState(false);
  const toast = useUiStore((s) => s.toast);
  const prevStatus = useRef<MeetingStatus | null>(null);

  const load = useCallback(() => {
    getMeeting(id).then(setM).catch((e: Error) => toast(e.message, "error"));
  }, [id, toast]);

  useEffect(() => { setM(null); setTab("summary"); setEditing(false); setHighlight([]); load(); }, [load]);
  useEffect(() => {
    if (!m) return;
    if (prevStatus.current && prevStatus.current !== m.status) onChanged();
    prevStatus.current = m.status;
    if (!ACTIVE.includes(m.status)) return;
    const t = setTimeout(load, 2500); // follow transcription and summary progress
    return () => clearTimeout(t);
  }, [m, load, onChanged]);
  useEffect(() => {
    if (tab === "transcript" && highlight.length) document.getElementById(`line-${highlight[0]}`)?.scrollIntoView?.({ block: "center" });
  }, [tab, highlight]);

  if (!m) return <div className="flex items-center gap-2 p-6 text-sm text-slate-500"><Loader2 size={16} className="animate-spin" /> Loading…</div>;

  const busy = ACTIVE.includes(m.status);
  const title = meetingTitle(m);
  const resummarize = () => summarizeMeeting(m.id).then(load).catch((e: Error) => toast(e.message, "error"));
  const remove = () => {
    if (!confirm(`Delete “${title}”, its transcript, summary${m.has_audio ? " and audio" : ""}? This cannot be undone.`)) return;
    deleteMeeting(m.id).then(onDeleted).catch((e: Error) => toast(e.message, "error"));
  };
  const copy = () => navigator.clipboard.writeText(summaryMarkdown(m)).then(() => toast("Summary copied", "success"), () => toast("Could not copy", "error"));
  const showLines = (lines: number[]) => { setHighlight(lines); setTab("transcript"); };
  const save = (s: MeetingSummary) =>
    saveSummary(m.id, s).then(() => { setEditing(false); toast("Summary saved", "success"); load(); onChanged(); })
      .catch((e: Error) => toast(e.message, "error"));

  return (
    <article className="rounded-lg border border-slate-200" aria-label="Meeting">
      <header className="border-b px-6 py-4">
        <h2 className="text-xl font-semibold text-slate-900">{title}</h2>
        <div className="mt-1 text-sm text-slate-500">
          {new Date(m.created_at).toLocaleString([], { dateStyle: "full", timeStyle: "short" })} · {duration(m.recorded_s)} · {m.segments.length} lines
        </div>
        <div className="mt-3 flex flex-wrap gap-2">
          {m.summary && !editing && <Btn onClick={copy} icon={<ClipboardCopy size={14} />}>Copy summary</Btn>}
          {m.summary && !editing && <Btn onClick={() => download(`${slug(title)}-summary.md`, summaryMarkdown(m), "text/markdown")} icon={<Download size={14} />}>Summary (.md)</Btn>}
          {m.segments.length > 0 && <Btn onClick={() => download(`${slug(title)}-transcript.txt`, transcriptText(m.segments))} icon={<FileText size={14} />}>Transcript (.txt)</Btn>}
          {m.has_audio && <a href={audioUrl(m.id)} download className={BTN}><FileAudio size={14} /> Recording (.wav)</a>}
          {m.summary && !busy && !editing && <Btn onClick={() => { setTab("summary"); setEditing(true); }} icon={<Pencil size={14} />}>Edit summary</Btn>}
          {!busy && !editing && m.segments.length > 0 && <Btn onClick={resummarize} icon={<RefreshCw size={14} />}>{m.summary ? "Summarise again" : "Summarise"}</Btn>}
          {!busy && !editing && <Btn onClick={remove} icon={<Trash2 size={14} />} danger>Delete</Btn>}
        </div>
      </header>

      {busy && (
        <div className="flex items-center gap-2 border-b bg-violet-50 px-6 py-3 text-sm text-violet-900" role="status">
          <Loader2 size={16} className="animate-spin" />
          {m.status === "recording" ? "Still recording." : m.status === "transcribing"
            ? `Transcribing the last part${m.pending ? ` (${m.pending} left)` : ""}…`
            : "Writing and checking the summary… You can leave this page; it carries on."}
        </div>
      )}
      {(m.status === "failed" || m.status === "interrupted") && (
        <div className="flex flex-wrap items-center gap-3 border-b bg-amber-50 px-6 py-3 text-sm text-amber-900" role="alert">
          <AlertTriangle size={16} className="shrink-0" />
          <span className="flex-1">{m.error ?? "The server stopped during this meeting. The transcript up to that point is saved."}
            {m.summary && " The summary below is from an earlier run."}</span>
          {m.segments.length > 0 && (
            <button onClick={resummarize} className="rounded-md bg-amber-600 px-3 py-1.5 text-xs font-medium text-white hover:bg-amber-700">
              {m.summary ? "Try again" : "Summarise"}
            </button>
          )}
        </div>
      )}

      <div className="flex gap-1 border-b px-6" role="tablist">
        {([["summary", "Summary", "AI"], ["transcript", "Transcript", "raw"]] as const).map(([k, label, badge]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className={`-mb-px flex items-center gap-1.5 border-b-2 px-3 py-2.5 text-sm font-medium ${tab === k ? "border-violet-600 text-violet-700" : "border-transparent text-slate-500 hover:text-slate-800"}`}>
            {label}
            <span className={`rounded px-1.5 text-[10px] uppercase tracking-wide ${k === "summary" ? "bg-violet-100 text-violet-700" : "bg-slate-100 text-slate-500"}`}>{badge}</span>
            {k === "transcript" && <span className="text-xs text-slate-400">{m.segments.length}</span>}
          </button>
        ))}
      </div>

      {tab === "summary" && (
        editing && m.summary
          ? <SummaryEditor initial={m.summary} onCancel={() => setEditing(false)} onSave={save} />
          : m.summary
            ? <SummaryView m={m} onShowLines={showLines} />
            : <p className="px-6 py-8 text-sm text-slate-500">{busy ? "The summary will appear here." : "No summary yet."}</p>
      )}
      {tab === "transcript" && (
        <div className="px-6 py-4">
          <p className="mb-3 text-xs text-slate-500">
            The raw transcript, exactly as transcribed. <span className="italic">[unclear]</span> marks speech that could not be understood.
          </p>
          {m.segments.length === 0 ? <p className="text-sm text-slate-400">No speech was transcribed.</p> : (
            <ol className="max-h-[65vh] space-y-1.5 overflow-auto text-sm">
              {m.segments.map((g) => <TranscriptLine key={g.idx} g={g} highlight={highlight.includes(g.idx)} />)}
            </ol>
          )}
        </div>
      )}
    </article>
  );
}

function SummaryView({ m, onShowLines }: { m: Meeting; onShowLines: (lines: number[]) => void }) {
  const s = m.summary!;
  const src = (lines: number[]) => <Sources segments={m.segments} lines={lines} onShow={onShowLines} />;
  const warnings = [...(s.warnings ?? [])];
  return (
    <div className="space-y-7 px-6 py-5" data-testid="meeting-summary">
      {warnings.map((w, i) => (
        <p key={i} className="flex items-start gap-2 rounded-md bg-amber-50 px-3 py-2 text-xs text-amber-900"><Info size={14} className="mt-0.5 shrink-0" /> {w}</p>
      ))}

      <Section letter="A" title="Meeting overview" icon={<Target size={16} className="text-violet-600" />}>
        <p className="text-[15px] leading-relaxed text-slate-800">{s.overview || <span className="text-slate-400">No overview.</span>}</p>
        {s.outcome && <p className="mt-2 text-sm text-slate-700"><span className="font-medium">Outcome:</span> {s.outcome}</p>}
      </Section>

      <Section letter="B" title="Key discussion points" icon={<Lightbulb size={16} className="text-amber-500" />}>
        {s.topics.length === 0 ? <Empty>No discussion points were recorded.</Empty> : (
          <div className="grid gap-3 md:grid-cols-2">
            {s.topics.map((t, i) => (
              <div key={i} className="rounded-md border border-slate-100 bg-slate-50/60 p-3">
                <h4 className="mb-1.5 text-sm font-semibold text-slate-800">{t.title}</h4>
                <ul className="list-disc space-y-1 pl-5 text-sm text-slate-700">
                  {t.points.map((p, j) => <li key={j}>{p.text} {src(p.lines)}</li>)}
                </ul>
              </div>
            ))}
          </div>
        )}
      </Section>

      <Section letter="C" title="Decisions made" icon={<CheckCircle2 size={16} className="text-emerald-600" />}>
        {s.decisions.length === 0 ? <Empty>{NO_DECISIONS}</Empty> : <Items items={s.decisions} src={src} />}
        {s.proposals.length > 0 && (
          <div className="mt-3">
            <p className="text-xs font-medium uppercase tracking-wide text-slate-500">Proposed, not confirmed</p>
            <Items items={s.proposals} src={src} muted />
          </div>
        )}
      </Section>

      <Section letter="D" title="Action items" icon={<ListChecks size={16} className="text-violet-600" />}>
        {s.action_items.length === 0 ? <Empty>No action items were recorded.</Empty> : (
          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead>
                <tr className="border-b text-left text-xs text-slate-500">
                  <th className="py-1.5 pr-3 font-medium">Task</th><th className="py-1.5 pr-3 font-medium">Assigned to</th>
                  <th className="py-1.5 pr-3 font-medium">Deadline</th><th className="py-1.5 font-medium">Status</th>
                </tr>
              </thead>
              <tbody>
                {s.action_items.map((a, i) => (
                  <tr key={i} className="border-b border-slate-100 align-top">
                    <td className="py-2 pr-3 text-slate-800">{a.task} {src(a.lines)}</td>
                    <td className="py-2 pr-3 text-slate-700">{a.owner ?? <Unset />}</td>
                    <td className="py-2 pr-3 text-slate-700">{a.deadline ?? <Unset />}</td>
                    <td className="py-2"><StatusBadge status={a.status} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Section>

      <Section letter="E" title="Pending questions / follow-ups" icon={<HelpCircle size={16} className="text-sky-600" />}>
        {s.questions.length === 0 ? <Empty>None recorded.</Empty> : <Items items={s.questions} src={src} />}
      </Section>

      <Section letter="F" title="Important notes" icon={<StickyNote size={16} className="text-slate-500" />}>
        {s.notes.length === 0 ? <Empty>None.</Empty> : <Items items={s.notes} src={src} />}
      </Section>

      <CheckReport s={s} />
    </div>
  );
}

function Section({ letter, title, icon, children }: { letter: string; title: string; icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <section aria-label={title}>
      <h3 className="mb-2 flex items-center gap-2 text-sm font-semibold uppercase tracking-wide text-slate-600">
        {icon} <span className="text-slate-400">{letter}.</span> {title}
      </h3>
      {children}
    </section>
  );
}

function Items({ items, src, muted }: { items: Statement[]; src: (l: number[]) => React.ReactNode; muted?: boolean }) {
  return (
    <ul className={`list-disc space-y-1 pl-6 text-sm ${muted ? "text-slate-600" : "text-slate-800"}`}>
      {items.map((x, i) => <li key={i}>{x.text} {src(x.lines)}</li>)}
    </ul>
  );
}

const Empty = ({ children }: { children: React.ReactNode }) => <p className="text-sm text-slate-500">{children}</p>;
const Unset = () => <span className="text-slate-400">{NOT_SPECIFIED}</span>;

function StatusBadge({ status }: { status: ActionItem["status"] }) {
  const tone = status === "Agreed" ? "bg-emerald-50 text-emerald-700" : status === "Requested" ? "bg-sky-50 text-sky-700" : "bg-slate-100 text-slate-600";
  const tip = status === "Agreed" ? "Someone said they would do it" : status === "Requested" ? "Someone was asked; no answer was recorded" : "A need was mentioned; nobody took it on";
  return <span title={tip} className={`rounded px-1.5 py-0.5 text-xs ${tone}`}>{status}</span>;
}

/** Time links to the transcript lines a statement is based on. */
function Sources({ segments, lines, onShow }: { segments: Segment[]; lines: number[]; onShow: (l: number[]) => void }) {
  const at = lineTimes(segments, lines).slice(0, 2);
  if (!at.length) return null;
  return (
    <button onClick={() => onShow(lines)} title={at.map((x) => `“${x.text}”`).join("\n")}
      className="ml-1 whitespace-nowrap rounded bg-slate-100 px-1 font-mono text-[10px] text-slate-500 hover:bg-violet-100 hover:text-violet-700">
      {at.map((x) => clock(x.start_s)).join(", ")}
    </button>
  );
}

function CheckReport({ s }: { s: MeetingSummary }) {
  const [open, setOpen] = useState(false);
  const c = s.check ?? { kept: 0, removed: [], changed: [] };
  const n = c.removed.length + c.changed.length;
  return (
    <div className="rounded-md bg-slate-50 px-3 py-2 text-xs text-slate-600">
      <p className="flex flex-wrap items-center gap-1.5">
        <ShieldCheck size={14} className="text-emerald-600" />
        {s.edited ? "Edited by hand. " : ""}Written by the local model{s.model ? ` (${s.model})` : ""} and checked against the transcript:
        {" "}{c.kept} statements kept{c.removed.length ? `, ${c.removed.length} removed as unsupported` : ""}{c.changed.length ? `, ${c.changed.length} corrected` : ""}.
        {n > 0 && <button onClick={() => setOpen(!open)} className="font-medium text-violet-700 hover:underline">{open ? "Hide" : "Show"} details</button>}
      </p>
      {open && (
        <ul className="mt-2 space-y-1">
          {c.removed.map((r, i) => <li key={`r${i}`}><span className="text-red-700">Removed</span> “{r.text}”: {r.reason}.</li>)}
          {c.changed.map((r, i) => <li key={`c${i}`}><span className="text-amber-700">Corrected</span> “{r.text}”: {r.change}.</li>)}
        </ul>
      )}
      <p className="mt-1 text-slate-400">Check before sharing. Click a time to see the words it is based on.</p>
    </div>
  );
}

// ----------------------------------------------------------------- editor
const toLines = (items: Statement[]) => items.map((i) => i.text).join("\n");

function fromLines(text: string, before: Statement[]): Statement[] {
  const keep = new Map(before.map((b) => [b.text, b.lines]));
  return text.split("\n").map((t) => t.trim()).filter(Boolean).map((t) => ({ text: t, lines: keep.get(t) ?? [] }));
}

function SummaryEditor({ initial, onSave, onCancel }: { initial: MeetingSummary; onSave: (s: MeetingSummary) => void; onCancel: () => void }) {
  const [s, setS] = useState<MeetingSummary>(() => structuredClone(initial));
  const [texts, setTexts] = useState(() => ({
    decisions: toLines(initial.decisions), proposals: toLines(initial.proposals),
    questions: toLines(initial.questions), notes: toLines(initial.notes),
    topics: initial.topics.map((t) => toLines(t.points)),
  }));
  const setTask = (i: number, patch: Partial<ActionItem>) =>
    setS({ ...s, action_items: s.action_items.map((a, j) => (j === i ? { ...a, ...patch } : a)) });
  const submit = () => onSave({
    ...s,
    topics: s.topics.map((t, i) => ({ title: t.title, points: fromLines(texts.topics[i] ?? "", initial.topics[i]?.points ?? []) })),
    decisions: fromLines(texts.decisions, initial.decisions),
    proposals: fromLines(texts.proposals, initial.proposals),
    questions: fromLines(texts.questions, initial.questions),
    notes: fromLines(texts.notes, initial.notes),
    action_items: s.action_items.filter((a) => a.task.trim()).map((a) => ({ ...a, owner: a.owner?.trim() || null, deadline: a.deadline?.trim() || null })),
  });
  const area = "w-full rounded-md border border-slate-200 px-3 py-2 text-sm outline-none focus:border-slate-400";
  const label = "mb-1 block text-xs font-semibold uppercase tracking-wide text-slate-600";

  return (
    <form className="space-y-5 px-6 py-5" onSubmit={(e) => { e.preventDefault(); submit(); }} aria-label="Edit summary">
      <p className="text-xs text-slate-500">One item per line. Your edits are saved as typed.</p>
      <div><label className={label} htmlFor="ed-title">Title</label>
        <input id="ed-title" className={area} value={s.title} maxLength={200} onChange={(e) => setS({ ...s, title: e.target.value })} /></div>
      <div><label className={label} htmlFor="ed-overview">A. Meeting overview</label>
        <textarea id="ed-overview" className={area} rows={3} value={s.overview} onChange={(e) => setS({ ...s, overview: e.target.value })} />
        <input aria-label="Outcome" placeholder="Outcome (only if one was reached)" className={`${area} mt-2`} value={s.outcome ?? ""}
          onChange={(e) => setS({ ...s, outcome: e.target.value || null })} /></div>
      <div>
        <span className={label}>B. Key discussion points</span>
        {s.topics.map((t, i) => (
          <div key={i} className="mb-2 rounded-md border border-slate-100 p-2">
            <input aria-label={`Topic ${i + 1} title`} className={`${area} mb-1 font-medium`} value={t.title}
              onChange={(e) => setS({ ...s, topics: s.topics.map((x, j) => (j === i ? { ...x, title: e.target.value } : x)) })} />
            <textarea aria-label={`Topic ${i + 1} points`} className={area} rows={3} value={texts.topics[i] ?? ""}
              onChange={(e) => setTexts({ ...texts, topics: texts.topics.map((x, j) => (j === i ? e.target.value : x)) })} />
          </div>
        ))}
        <button type="button" className="inline-flex items-center gap-1 text-xs text-violet-700" onClick={() => {
          setS({ ...s, topics: [...s.topics, { title: "New topic", points: [] }] });
          setTexts({ ...texts, topics: [...texts.topics, ""] });
        }}><Plus size={12} /> Add topic</button>
      </div>
      {([["decisions", "C. Decisions made"], ["proposals", "Proposed, not confirmed"]] as const).map(([k, l]) => (
        <div key={k}><label className={label} htmlFor={`ed-${k}`}>{l}</label>
          <textarea id={`ed-${k}`} className={area} rows={3} value={texts[k]} onChange={(e) => setTexts({ ...texts, [k]: e.target.value })} /></div>
      ))}
      <div>
        <span className={label}>D. Action items</span>
        <div className="space-y-2">
          {s.action_items.map((a, i) => (
            <div key={i} className="grid gap-2 sm:grid-cols-[2fr_1fr_1fr_auto_auto]">
              <input aria-label={`Task ${i + 1}`} className={area} value={a.task} onChange={(e) => setTask(i, { task: e.target.value })} />
              <input aria-label={`Assigned to ${i + 1}`} placeholder={NOT_SPECIFIED} className={area} value={a.owner ?? ""} onChange={(e) => setTask(i, { owner: e.target.value })} />
              <input aria-label={`Deadline ${i + 1}`} placeholder={NOT_SPECIFIED} className={area} value={a.deadline ?? ""} onChange={(e) => setTask(i, { deadline: e.target.value })} />
              <select aria-label={`Status ${i + 1}`} className={area} value={a.status} onChange={(e) => setTask(i, { status: e.target.value })}>
                {["Agreed", "Requested", "Open", "Done"].map((x) => <option key={x}>{x}</option>)}
              </select>
              <button type="button" aria-label={`Remove task ${i + 1}`} className="px-2 text-slate-400 hover:text-red-600"
                onClick={() => setS({ ...s, action_items: s.action_items.filter((_, j) => j !== i) })}><X size={14} /></button>
            </div>
          ))}
        </div>
        <button type="button" className="mt-2 inline-flex items-center gap-1 text-xs text-violet-700"
          onClick={() => setS({ ...s, action_items: [...s.action_items, { task: "", owner: null, deadline: null, status: "Agreed", lines: [] }] })}>
          <Plus size={12} /> Add action item
        </button>
      </div>
      {([["questions", "E. Pending questions / follow-ups"], ["notes", "F. Important notes"]] as const).map(([k, l]) => (
        <div key={k}><label className={label} htmlFor={`ed-${k}`}>{l}</label>
          <textarea id={`ed-${k}`} className={area} rows={3} value={texts[k]} onChange={(e) => setTexts({ ...texts, [k]: e.target.value })} /></div>
      ))}
      <div className="flex gap-2">
        <button type="submit" className="inline-flex items-center gap-1.5 rounded-md bg-violet-600 px-4 py-2 text-sm font-medium text-white hover:bg-violet-700">
          <Save size={14} /> Save summary
        </button>
        <button type="button" onClick={onCancel} className="rounded-md px-4 py-2 text-sm text-slate-600 hover:bg-slate-100">Cancel</button>
      </div>
    </form>
  );
}

const BTN = "inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-xs font-medium ring-1 ring-slate-200 hover:bg-slate-50 text-slate-700";

function Btn({ children, icon, onClick, danger }: { children: React.ReactNode; icon: React.ReactNode; onClick: () => void; danger?: boolean }) {
  return (
    <button type="button" onClick={onClick} className={`${BTN} ${danger ? "text-red-700 ring-red-200 hover:bg-red-50" : ""}`}>
      {icon} {children}
    </button>
  );
}
