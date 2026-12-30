import { describe, expect, it } from "vitest";
import { clock, lineTimes, summaryMarkdown, transcriptText } from "../../../ActivityAssistant.Web/wwwroot/js/meeting/format.js";
const summary = {
    version: 2, title: "x", overview: "Weekly review of the sales pipeline.", outcome: null,
    topics: [{ title: "Pipeline", points: [{ text: "Pipeline up 10%", lines: [0] }] }],
    decisions: [], proposals: [{ text: "Move the launch to March", lines: [1] }],
    action_items: [
        { task: "Send the deck", owner: "Rahul", deadline: "by Friday", status: "Agreed", lines: [0] },
        { task: "Check pricing | tiers", owner: null, deadline: null, status: "Open", lines: [] },
    ],
    questions: [{ text: "Who owns pricing?", lines: [1] }], notes: [],
    check: { kept: 5, removed: [], changed: [] }, model: "qwen2.5:3b", parts: 1, seconds: 12, edited: false, warnings: [],
};
const meeting = {
    id: "abc123def456", title: "Q3 pipeline review", created_at: "2026-12-24T10:00:00Z", ended_at: null, recorded_s: 3540,
    status: "done", end_reason: "stopped", error: null, has_audio: true, pending: 0, live: false, warnings: [],
    segments: [{ idx: 0, start_s: 5, end_s: 8, text: "Welcome." }, { idx: 1, start_s: 3725, end_s: 3730, text: "Thanks all." }],
    summary,
};
describe("meeting formatting", () => {
    it("formats clocks", () => {
        expect(clock(65)).toBe("01:05");
        expect(clock(3725)).toBe("1:02:05");
    });
    it("writes the summary as Markdown in sections A to F", () => {
        const md = summaryMarkdown(meeting);
        expect(md).toContain("# Q3 pipeline review");
        expect(md).toContain("**Length:** 59 min");
        expect(md).toContain("## Meeting overview\n\nWeekly review of the sales pipeline.");
        expect(md).toContain("## Key discussion points\n\n### Pipeline\n\n- Pipeline up 10%");
        expect(md).toContain("## Decisions made\n\nNo confirmed decisions were recorded.");
        expect(md).toContain("**Proposed, not confirmed:**\n\n- Move the launch to March");
        expect(md).toContain("| Task | Assigned To | Deadline | Status |");
        expect(md).toContain("| Send the deck | Rahul | by Friday | Agreed |");
        expect(md).toContain("| Check pricing \\| tiers | Not specified | Not specified | Open |");
        expect(md).toContain("## Pending questions / follow-ups\n\n- Who owns pricing?");
        expect(md).toContain("## Important notes\n\nNone.");
        expect(md).toContain("checked against the transcript");
        expect(md).not.toContain("Outcome");
    });
    it("writes the transcript with times, and finds the lines a statement is based on", () => {
        expect(transcriptText(meeting.segments)).toBe("[00:05] Welcome.\n[1:02:05] Thanks all.");
        expect(lineTimes(meeting.segments, [1, 7])).toEqual([meeting.segments[1]]);
    });
});
