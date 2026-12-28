// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../meeting/beep", () => ({ playBeep: () => Promise.resolve() }));
vi.mock("../voice/tts", () => ({ speak: vi.fn(), stopSpeaking: vi.fn(), resetTts: vi.fn(), onTtsEngine: vi.fn() }));

import { __setMeetingSocketForTests, handleMeetingMessage, useMeeting } from "../meeting/meetingRecorder";
import type { Meeting } from "../meeting/types";
import { MeetingNotes } from "./MeetingNotes";

let sent: unknown[] = [];
let puts: unknown[] = [];

const meeting: Meeting = {
  id: "abc123def456", title: "Payments review", created_at: "2026-12-24T10:00:00Z", ended_at: "2026-12-24T10:30:00Z",
  recorded_s: 1800, status: "done", end_reason: "stopped", error: null, has_audio: true, pending: 0, live: false, warnings: [],
  segments: [
    { idx: 0, start_s: 4, end_s: 9, text: "Maybe we should move the fraud check to a Kafka queue." },
    { idx: 1, start_s: 70, end_s: 75, text: "Priya, can you write up both options by next Thursday?" },
    { idx: 2, start_s: 76, end_s: 78, text: "[unclear]" },
  ],
  summary: {
    version: 2, title: "Payments review", overview: "Architecture review of the payments service.", outcome: null,
    topics: [{ title: "Latency", points: [{ text: "The fraud check is synchronous.", lines: [0] }] }],
    decisions: [], proposals: [{ text: "Move the fraud check to a Kafka queue.", lines: [0] }],
    action_items: [
      { task: "Write up both options", owner: "Priya", deadline: "by next Thursday", status: "Agreed", lines: [1] },
      { task: "Check the vendor contract", owner: null, deadline: null, status: "Open", lines: [] },
    ],
    questions: [], notes: [],
    check: { kept: 4, removed: [{ section: "decisions", text: "Kafka was approved.", reason: "not supported by the transcript" }], changed: [] },
    model: "qwen2.5:3b", parts: 1, seconds: 20, edited: false, warnings: [],
  },
};

beforeEach(() => {
  sent = [];
  puts = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (init?.method === "PUT") {
      puts.push(JSON.parse(String(init.body)));
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }
    if (url === "/api/meetings") return new Response(JSON.stringify([{ ...meeting, has_summary: true, segment_count: 3 }]), { status: 200 });
    if (url.startsWith("/api/meetings/")) return new Response(JSON.stringify(meeting), { status: 200 });
    return new Response("[]", { status: 200 });
  }));
  useMeeting.setState({ status: "idle", segments: [], reminder: null, notice: null, lastEndedId: null, resumable: null });
  __setMeetingSocketForTests({ readyState: 1, send: (d: unknown) => sent.push(typeof d === "string" ? JSON.parse(d) : "audio"), close: vi.fn() } as unknown as WebSocket);
});
afterEach(() => { cleanup(); __setMeetingSocketForTests(null); vi.unstubAllGlobals(); });

describe("meeting notes page", () => {
  it("before recording: title, start, microphone status and privacy", () => {
    render(<MeetingNotes />);
    expect(screen.getByRole("button", { name: /Start recording/ })).toBeTruthy();
    expect(screen.getByLabelText("Meeting title")).toBeTruthy();
    expect(screen.getByTestId("mic-status").textContent).toContain("Microphone");
    expect(screen.getByText(/Nothing is sent anywhere else/)).toBeTruthy();
    expect(screen.getByText(/Every 15 minutes/)).toBeTruthy();
  });

  it("during recording: the reminder shows while recording carries on", async () => {
    render(<MeetingNotes />);
    handleMeetingMessage({ type: "started", id: "abc123def456", key: "k", reminder_s: 900, max_s: 28800, resume_s: 180, elapsed_s: 0 });
    handleMeetingMessage({ type: "reminder", n: 1, elapsed_s: 900, message: "15 minutes have passed. Would you like to continue recording?", stops_in_s: null });
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog.textContent).toContain("15 minutes have passed. Would you like to continue recording?");
    expect(dialog.textContent).toContain("Recording continues while this is shown");
    expect(screen.getByLabelText("Recording")).toBeTruthy();
    expect(screen.getByLabelText("Live transcript").textContent).toContain("Raw");
    fireEvent.click(within(dialog).getByRole("button", { name: "Continue recording" }));
    expect(sent).toContainEqual({ type: "continue" });
    expect(screen.queryByRole("alertdialog")).toBeNull();
    handleMeetingMessage({ type: "progress", recorded_s: 950, elapsed_s: 950, pending: 3 });
    expect((await screen.findByRole("status")).textContent).toContain("catching up");
  });

  it("live lines keep coming in a browser whose scrollIntoView returns a Promise (current Chrome)", async () => {
    // This crashed the page ~30 s into every meeting: the auto-scroll effect returned the Promise.
    const original = Element.prototype.scrollIntoView;
    Element.prototype.scrollIntoView = function () { return Promise.resolve(); } as unknown as typeof original;
    const errors: unknown[] = [];
    const onError = (e: ErrorEvent) => { errors.push(e.error); e.preventDefault(); };
    window.addEventListener("error", onError);
    try {
      render(<MeetingNotes />);
      handleMeetingMessage({ type: "started", id: "abc123def456", key: "k", reminder_s: 900, max_s: 28800, resume_s: 180, elapsed_s: 0 });
      for (let i = 0; i < 4; i++) {
        act(() => handleMeetingMessage({ type: "segment", idx: i, start_s: i * 5, end_s: i * 5 + 4, text: `Line number ${i}.` }));
      }
      const live = await screen.findByLabelText("Live transcript");
      expect(live.textContent).toContain("Line number 3.");
      expect(screen.getByRole("button", { name: /End meeting/ })).toBeTruthy();
      expect(errors).toEqual([]);
    } finally {
      Element.prototype.scrollIntoView = original;
      window.removeEventListener("error", onError);
    }
  });

  it("after recording: the summary in sections A–F, separate from the raw transcript", async () => {
    useMeeting.setState({ lastEndedId: "abc123def456" });
    render(<MeetingNotes />);
    const summary = await screen.findByTestId("meeting-summary");
    for (const s of ["Meeting overview", "Key discussion points", "Decisions made", "Action items", "Pending questions / follow-ups", "Important notes"]) {
      expect(within(summary).getByRole("region", { name: s })).toBeTruthy();
    }
    expect(summary.textContent).toContain("No confirmed decisions were recorded.");
    expect(summary.textContent).toContain("Proposed, not confirmed");
    const rows = within(summary).getAllByRole("row");
    expect(rows[2].textContent).toContain("Not specified");
    expect(summary.textContent).toContain("1 removed as unsupported");
    fireEvent.click(within(summary).getByRole("button", { name: "Show details" }));
    expect(summary.textContent).toContain("Kafka was approved.");

    // A time link opens the raw transcript at the line it is based on.
    fireEvent.click(within(rows[1]).getByRole("button", { name: "01:10" }));
    expect(screen.getByRole("tab", { name: /Transcript/ }).getAttribute("aria-selected")).toBe("true");
    expect(document.getElementById("line-1")!.className).toContain("bg-yellow-100");
    expect(screen.getByText(/raw transcript, exactly as transcribed/i)).toBeTruthy();
  });

  it("the summary can be corrected by hand", async () => {
    useMeeting.setState({ lastEndedId: "abc123def456" });
    render(<MeetingNotes />);
    await screen.findByTestId("meeting-summary");
    fireEvent.click(screen.getByRole("button", { name: /Edit summary/ }));
    fireEvent.change(screen.getByLabelText("A. Meeting overview"), { target: { value: "Corrected overview." } });
    fireEvent.change(screen.getByLabelText("C. Decisions made"), { target: { value: "Keep the vendor API for now" } });
    fireEvent.change(screen.getByLabelText("Assigned to 2"), { target: { value: "Rohan" } });
    fireEvent.click(screen.getByRole("button", { name: /Save summary/ }));
    await vi.waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0] as Meeting["summary"] & object;
    expect(body!.overview).toBe("Corrected overview.");
    expect(body!.decisions).toEqual([{ text: "Keep the vendor API for now", lines: [] }]);
    expect(body!.proposals).toEqual([{ text: "Move the fraud check to a Kafka queue.", lines: [0] }]);  // unchanged: evidence kept
    expect(body!.action_items[1].owner).toBe("Rohan");
  });

  it("offers to resume a recording interrupted by a page reload", () => {
    useMeeting.setState({ resumable: { id: "abc123def456", key: "k", title: "Payments review" } });
    render(<MeetingNotes />);
    expect(screen.getByRole("button", { name: "Resume recording" })).toBeTruthy();
    expect(screen.getByRole("button", { name: /End it & summarise/ })).toBeTruthy();
  });
});
