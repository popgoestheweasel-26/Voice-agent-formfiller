import type { ActionItem, Meeting, MeetingSummary, Segment, Statement } from "./types";

export const NOT_SPECIFIED = "Not specified";
export const NO_DECISIONS = "No confirmed decisions were recorded.";

export function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const ss = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${String(m).padStart(2, "0")}:${ss}`;
}

export function duration(seconds: number): string {
  const m = Math.round(seconds / 60);
  if (seconds < 60) return `${Math.round(seconds)} s`;
  return m >= 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m} min`;
}

export function meetingTitle(m: Pick<Meeting, "title" | "created_at">): string {
  return m.title || `Meeting on ${new Date(m.created_at).toLocaleDateString()}`;
}

export function transcriptText(segments: Segment[]): string {
  return segments.map((s) => `[${clock(s.start_s)}] ${s.text}`).join("\n");
}

/** Start times of the transcript lines a statement is based on. */
export function lineTimes(segments: Segment[], lines: number[]): { idx: number; start_s: number; text: string }[] {
  const byIdx = new Map(segments.map((s) => [s.idx, s]));
  return lines.map((i) => byIdx.get(i)).filter((s): s is Segment => !!s);
}

const cell = (s: string | null) => (s && s.trim() ? s.replace(/\|/g, "\\|") : NOT_SPECIFIED);

function bullets(items: Statement[]): string[] {
  return items.map((i) => `- ${i.text}`);
}

/** The summary as clean Markdown (sections A–F), for an email, a document or a ticket. */
export function summaryMarkdown(m: Meeting, s: MeetingSummary = m.summary!): string {
  const when = new Date(m.created_at);
  const out = [
    `# ${meetingTitle(m)}`,
    "",
    `**Date:** ${when.toLocaleDateString()} ${when.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}  `,
    `**Length:** ${duration(m.recorded_s)}`,
    "",
    "## Meeting overview",
    "",
    s.overview || "No overview.",
    "",
  ];
  if (s.outcome) out.push(`**Outcome:** ${s.outcome}`, "");
  out.push("## Key discussion points", "");
  if (s.topics.length) {
    for (const t of s.topics) out.push(`### ${t.title}`, "", ...bullets(t.points), "");
  } else out.push("No discussion points were recorded.", "");
  out.push("## Decisions made", "");
  out.push(...(s.decisions.length ? bullets(s.decisions) : [NO_DECISIONS]), "");
  if (s.proposals.length) out.push("**Proposed, not confirmed:**", "", ...bullets(s.proposals), "");
  out.push("## Action items", "");
  if (s.action_items.length) {
    out.push("| Task | Assigned To | Deadline | Status |", "|---|---|---|---|");
    out.push(...s.action_items.map((a: ActionItem) => `| ${cell(a.task)} | ${cell(a.owner)} | ${cell(a.deadline)} | ${cell(a.status)} |`));
    out.push("");
  } else out.push("No action items were recorded.", "");
  out.push("## Pending questions / follow-ups", "");
  out.push(...(s.questions.length ? bullets(s.questions) : ["None recorded."]), "");
  out.push("## Important notes", "");
  out.push(...(s.notes.length ? bullets(s.notes) : ["None."]), "");
  out.push(s.edited
    ? "_Summary written by the local AI model and edited by hand._"
    : "_Summary written by the local AI model and checked against the transcript. Check before sharing._");
  return out.join("\n").trimEnd() + "\n";
}

export function download(filename: string, text: string, type = "text/plain"): void {
  const url = URL.createObjectURL(new Blob([text], { type: `${type};charset=utf-8` }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function slug(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 60) || "meeting";
}
