import type { Meeting, MeetingListItem, MeetingSummary } from "./types";

async function json<T>(r: Response, what: string): Promise<T> {
  if (!r.ok) {
    const detail = await r.json().catch(() => null);
    throw new Error(typeof detail?.detail === "string" ? detail.detail : `${what} failed (${r.status})`);
  }
  return r.json();
}

export const listMeetings = async (): Promise<MeetingListItem[]> => json(await fetch("/api/meetings"), "Loading meetings");
export const getMeeting = async (id: string): Promise<Meeting> => json(await fetch(`/api/meetings/${id}`), "Loading the meeting");
export const summarizeMeeting = async (id: string): Promise<unknown> =>
  json(await fetch(`/api/meetings/${id}/summarize`, { method: "POST" }), "Summarising");
export const saveSummary = async (id: string, summary: MeetingSummary): Promise<{ summary: MeetingSummary }> =>
  json(await fetch(`/api/meetings/${id}/summary`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      title: summary.title, overview: summary.overview, outcome: summary.outcome, topics: summary.topics,
      decisions: summary.decisions, proposals: summary.proposals, action_items: summary.action_items,
      questions: summary.questions, notes: summary.notes,
    }),
  }), "Saving the summary");
export const deleteMeeting = async (id: string): Promise<unknown> =>
  json(await fetch(`/api/meetings/${id}`, { method: "DELETE" }), "Deleting");
export const audioUrl = (id: string): string => `/api/meetings/${id}/audio`;
