async function json(r, what) {
    if (!r.ok) {
        const detail = await r.json().catch(() => null);
        throw new Error(typeof detail?.detail === "string" ? detail.detail : `${what} failed (${r.status})`);
    }
    return r.json();
}
export const listMeetings = async () => json(await fetch("/api/meetings"), "Loading meetings");
export const getMeeting = async (id) => json(await fetch(`/api/meetings/${id}`), "Loading the meeting");
export const summarizeMeeting = async (id) => json(await fetch(`/api/meetings/${id}/summarize`, { method: "POST" }), "Summarising");
export const saveSummary = async (id, summary) => json(await fetch(`/api/meetings/${id}/summary`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
        title: summary.title, overview: summary.overview, outcome: summary.outcome, topics: summary.topics,
        decisions: summary.decisions, proposals: summary.proposals, action_items: summary.action_items,
        questions: summary.questions, notes: summary.notes,
    }),
}), "Saving the summary");
export const deleteMeeting = async (id) => json(await fetch(`/api/meetings/${id}`, { method: "DELETE" }), "Deleting");
export const audioUrl = (id) => `/api/meetings/${id}/audio`;
