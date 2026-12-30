// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("../../../ActivityAssistant.Web/wwwroot/js/meeting/beep.js", () => ({ playBeep: () => Promise.resolve() }));
vi.mock("../../../ActivityAssistant.Web/wwwroot/js/voice/tts.js", () => ({ speak: vi.fn(), stopSpeaking: vi.fn(), resetTts: vi.fn(), onTtsEngine: vi.fn() }));

import { __setMeetingSocketForTests, handleMeetingMessage, useMeeting } from "../../../ActivityAssistant.Web/wwwroot/js/meeting/meetingRecorder.js";
import { mountMeetingNotes } from "../../../ActivityAssistant.Web/wwwroot/js/ui/meetingNotes.js";

let sent = [];
let puts = [];
let deletes = [];
let root = null;
let unmount = null;

const meeting = {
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

// ------------------------------------------------------------------ DOM helpers
/** Not inside anything hidden (the screen hides parts with the `hidden` attribute). */
function visible(el) {
  for (let e = el; e; e = e.parentElement) if (e.hidden) return false;
  return true;
}
const all = (selector, within = root) => [...within.querySelectorAll(selector)].filter(visible);
const one = (selector, within = root) => all(selector, within)[0] ?? null;
const text = (el) => (el.textContent ?? "").replace(/\s+/g, " ").trim();
const matches = (value, name) => (name instanceof RegExp ? name.test(value) : value === name);

/** A visible button (or link) by its text, or by its aria-label. */
function button(name, within = root) {
  const found = all("button, a[href]", within).filter((b) => matches(text(b), name) || matches(b.getAttribute("aria-label") ?? "", name));
  if (found.length !== 1) throw new Error(`Expected one button ${name}, found ${found.length}`);
  return found[0];
}
const queryButton = (name, within = root) =>
  all("button, a[href]", within).find((b) => matches(text(b), name) || matches(b.getAttribute("aria-label") ?? "", name)) ?? null;

/** A form control by its label (<label for>) or aria-label. */
function byLabel(name) {
  const label = all("label").find((l) => matches(text(l), name));
  const el = label ? document.getElementById(label.htmlFor) : one(`[aria-label="${name}"]`);
  if (!el) throw new Error(`No control labelled ${name}`);
  return el;
}
const byText = (re) => all("p, span, li, div").find((e) => re.test(text(e))) ?? null;
const role = (r, within = root) => all(`[role="${r}"]`, within);

function type(el, value) {
  el.value = value;
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}

function mount() {
  root = document.createElement("div");
  root.id = "meeting-notes-root";
  document.body.append(root);
  unmount = mountMeetingNotes(root);
}

const waitFor = (check) => vi.waitFor(check, { timeout: 2000, interval: 10 });

beforeEach(() => {
  sent = [];
  puts = [];
  deletes = [];
  vi.stubGlobal("fetch", vi.fn(async (url, init) => {
    if (init?.method === "PUT") {
      puts.push(JSON.parse(String(init.body)));
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }
    if (init?.method === "DELETE") {
      deletes.push(url);
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    }
    if (url === "/api/meetings") return new Response(JSON.stringify([{ ...meeting, has_summary: true, segment_count: 3 }]), { status: 200 });
    if (url.startsWith("/api/meetings/")) return new Response(JSON.stringify(meeting), { status: 200 });
    return new Response("[]", { status: 200 });
  }));
  useMeeting.setState({
    status: "idle", segments: [], reminder: null, notice: null, lastEndedId: null, resumable: null,
    startedAt: null, pending: 0, micWarning: null, error: null, micLevel: 0,
  });
  __setMeetingSocketForTests({ readyState: 1, send: (d) => sent.push(typeof d === "string" ? JSON.parse(d) : "audio"), close: vi.fn() });
});

afterEach(() => {
  unmount?.();
  unmount = null;
  root?.remove();
  root = null;
  __setMeetingSocketForTests(null);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("meeting notes page", () => {
  it("before recording: title, start, microphone status and privacy", () => {
    mount();
    expect(button(/Start recording/)).toBeTruthy();
    expect(byLabel("Meeting title").tagName).toBe("INPUT");
    expect(one('[data-testid="mic-status"]').textContent).toContain("Microphone");
    expect(byText(/Nothing is sent anywhere else/)).toBeTruthy();
    expect(byText(/Every 15 minutes/)).toBeTruthy();
  });

  it("during recording: the reminder shows while recording carries on", async () => {
    mount();
    handleMeetingMessage({ type: "started", id: "abc123def456", key: "k", reminder_s: 900, max_s: 28800, resume_s: 180, elapsed_s: 0 });
    handleMeetingMessage({ type: "reminder", n: 1, elapsed_s: 900, message: "15 minutes have passed. Would you like to continue recording?", stops_in_s: null });
    const [dialog] = role("alertdialog");
    expect(dialog.textContent).toContain("15 minutes have passed. Would you like to continue recording?");
    expect(dialog.textContent).toContain("Recording continues while this is shown");
    expect(one('[aria-label="Recording"]')).toBeTruthy();
    expect(one('[aria-label="Live transcript"]').textContent).toContain("Raw");
    button("Continue recording", dialog).click();
    expect(sent).toContainEqual({ type: "continue" });
    expect(role("alertdialog")).toEqual([]);
    handleMeetingMessage({ type: "progress", recorded_s: 950, elapsed_s: 950, pending: 3 });
    const status = role("status");
    expect(status).toHaveLength(1);
    expect(status[0].textContent).toContain("catching up");
  });

  it("live lines keep coming in a browser whose scrollIntoView returns a Promise (current Chrome)", () => {
    // This crashed the React page ~30 s into every meeting: the auto-scroll effect returned the Promise.
    const original = Element.prototype.scrollIntoView;
    const scrolled = vi.fn(() => Promise.resolve());
    Element.prototype.scrollIntoView = scrolled;
    const errors = [];
    const onError = (e) => { errors.push(e.error); e.preventDefault(); };
    window.addEventListener("error", onError);
    try {
      mount();
      handleMeetingMessage({ type: "started", id: "abc123def456", key: "k", reminder_s: 900, max_s: 28800, resume_s: 180, elapsed_s: 0 });
      for (let i = 0; i < 4; i++) {
        handleMeetingMessage({ type: "segment", idx: i, start_s: i * 5, end_s: i * 5 + 4, text: `Line number ${i}.` });
      }
      const live = one('[aria-label="Live transcript"]');
      expect(live.textContent).toContain("Line number 3.");
      expect(button(/End meeting/)).toBeTruthy();
      expect(scrolled).toHaveBeenCalled();
      expect(errors).toEqual([]);
    } finally {
      Element.prototype.scrollIntoView = original;
      window.removeEventListener("error", onError);
    }
  });

  it("after recording: the summary in sections A–F, separate from the raw transcript", async () => {
    useMeeting.setState({ lastEndedId: "abc123def456" });
    mount();
    await waitFor(() => expect(one('[data-testid="meeting-summary"]')).toBeTruthy());
    const summary = one('[data-testid="meeting-summary"]');
    for (const s of ["Meeting overview", "Key discussion points", "Decisions made", "Action items", "Pending questions / follow-ups", "Important notes"]) {
      expect(summary.querySelector(`section[aria-label="${s}"]`)).toBeTruthy();
    }
    expect(summary.textContent).toContain("No confirmed decisions were recorded.");
    expect(summary.textContent).toContain("Proposed, not confirmed");
    const rows = all("tr", summary);
    expect(rows[2].textContent).toContain("Not specified");
    expect(summary.textContent).toContain("1 removed as unsupported");
    button("Show details", summary).click();
    expect(summary.textContent).toContain("Kafka was approved.");

    // A time link opens the raw transcript at the line it is based on.
    button("01:10", rows[1]).click();
    const transcriptTab = role("tab").find((t) => /Transcript/.test(text(t)));
    expect(transcriptTab.getAttribute("aria-selected")).toBe("true");
    expect(document.getElementById("line-1").className).toContain("mt-line-highlight");
    expect(byText(/raw transcript, exactly as transcribed/i)).toBeTruthy();
  });

  it("the summary can be corrected by hand", async () => {
    useMeeting.setState({ lastEndedId: "abc123def456" });
    mount();
    await waitFor(() => expect(one('[data-testid="meeting-summary"]')).toBeTruthy());
    button(/Edit summary/).click();
    type(byLabel("A. Meeting overview"), "Corrected overview.");
    type(byLabel("C. Decisions made"), "Keep the vendor API for now");
    type(byLabel("Assigned to 2"), "Rohan");
    button(/Save summary/).click();
    await waitFor(() => expect(puts.length).toBe(1));
    const body = puts[0];
    expect(body.overview).toBe("Corrected overview.");
    expect(body.decisions).toEqual([{ text: "Keep the vendor API for now", lines: [] }]);
    expect(body.proposals).toEqual([{ text: "Move the fraud check to a Kafka queue.", lines: [0] }]); // unchanged: evidence kept
    expect(body.action_items[1].owner).toBe("Rohan");
  });

  it("offers to resume a recording interrupted by a page reload", () => {
    useMeeting.setState({ resumable: { id: "abc123def456", key: "k", title: "Payments review" } });
    mount();
    expect(button("Resume recording")).toBeTruthy();
    expect(button(/End it & summarise/)).toBeTruthy();
  });

  // ------------------------------------------------------- checks for the port itself
  it("lists past meetings; picking one opens it, and Delete asks first", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(false);
    mount();
    await waitFor(() => expect(queryButton(/Payments review/)).toBeTruthy());
    const item = button(/Payments review/);
    expect(item.textContent).toContain("30 min");
    expect(item.textContent).toContain("Summary ready");
    item.focus();
    item.click();
    const picked = button(/Payments review/);
    expect(picked.getAttribute("aria-current")).toBe("true");
    expect(document.activeElement).toBe(picked); // the redrawn list keeps the keyboard focus
    await waitFor(() => expect(one('[data-testid="meeting-summary"]')).toBeTruthy());
    expect(one('[aria-label="Live transcript"]')).toBeNull(); // the meeting replaces the live transcript
    expect(queryButton(/Recording \(\.wav\)/).getAttribute("href")).toBe("/api/meetings/abc123def456/audio");

    button("Delete").click();
    await waitFor(() => expect(confirm).toHaveBeenCalledOnce());
    expect(confirm.mock.calls[0][0]).toContain("Delete “Payments review”, its transcript, summary and audio?");
    expect(deletes).toEqual([]);

    confirm.mockReturnValue(true);
    button("Delete").click();
    await waitFor(() => expect(deletes).toEqual(["/api/meetings/abc123def456"]));
    await waitFor(() => expect(one('[aria-label="Live transcript"]')).toBeTruthy());
    expect(one('[aria-label="Meeting"]')).toBeNull();
  });

  it("starting a recording leaves the open meeting for the live transcript; list items stay escaped text", async () => {
    vi.stubGlobal("fetch", vi.fn(async (url) => {
      if (url === "/api/meetings") {
        return new Response(JSON.stringify([{ ...meeting, title: "<img src=x onerror=alert(1)>", has_summary: true, segment_count: 3 }]), { status: 200 });
      }
      return new Response(JSON.stringify(meeting), { status: 200 });
    }));
    useMeeting.setState({ lastEndedId: "abc123def456" });
    mount();
    await waitFor(() => expect(one('[data-testid="meeting-summary"]')).toBeTruthy());
    expect(root.querySelector("img")).toBeNull();
    expect(text(root.querySelector(".mt-item-title"))).toBe("<img src=x onerror=alert(1)>");

    handleMeetingMessage({ type: "started", id: "new000000001", key: "k", reminder_s: 900, max_s: 28800, resume_s: 180, elapsed_s: 0 });
    expect(one('[aria-label="Meeting"]')).toBeNull();
    expect(one('[aria-label="Live transcript"]').textContent).toContain("Listening… lines appear");
    expect(one('[data-testid="meeting-clock"]').textContent).toBe("00:00");
    expect(byText(/Next reminder in 15:00/)).toBeTruthy();
  });

  it("the microphone level and new lines do not redraw the lines already shown", () => {
    mount();
    handleMeetingMessage({ type: "started", id: "abc123def456", key: "k", reminder_s: 900, max_s: 28800, resume_s: 180, elapsed_s: 0 });
    handleMeetingMessage({ type: "segment", idx: 0, start_s: 1, end_s: 3, text: "First." });
    const first = one('[aria-label="Live transcript"] li');
    useMeeting.setState({ micLevel: 0.1 });
    expect(one('[role="meter"]').getAttribute("aria-valuenow")).toBe("40");
    handleMeetingMessage({ type: "segment", idx: 1, start_s: 5, end_s: 7, text: "Second." });
    handleMeetingMessage({ type: "segment", idx: 2, start_s: 3, end_s: 4, text: "In between." });
    const lines = all('[aria-label="Live transcript"] li');
    expect(lines.map((li) => [text(li.querySelector(".mt-line-time")), text(li.querySelector(".mt-line-text"))]))
      .toEqual([["00:01", "First."], ["00:03", "In between."], ["00:05", "Second."]]);
    expect(lines[0]).toBe(first);
  });

  it("microphone warnings, notices and errors can be read and dismissed", () => {
    mount();
    handleMeetingMessage({ type: "started", id: "abc123def456", key: "k", reminder_s: 900, max_s: 28800, resume_s: 180, elapsed_s: 0 });
    useMeeting.setState({ micWarning: "The microphone could not be reconnected. Silence is being recorded: plug it back in and press Retry, or end the meeting." });
    expect(one('[data-testid="mic-warning"]').getAttribute("role")).toBe("alert");
    expect(button("Retry", one('[data-testid="mic-warning"]'))).toBeTruthy();
    handleMeetingMessage({ type: "error", recoverable: true, message: "Transcription is slow." });
    const notice = role("alert").find((a) => a.textContent.includes("Transcription is slow."));
    button("Dismiss", notice).click();
    expect(role("alert").some((a) => a.textContent.includes("Transcription is slow."))).toBe(false);
    handleMeetingMessage({ type: "error", recoverable: false, code: "boom", message: "The server failed." });
    expect(useMeeting.getState().status).toBe("error");
    expect(role("alert").some((a) => a.textContent.includes("The server failed."))).toBe(true);
    expect(button(/Start recording/)).toBeTruthy(); // can start again
  });
});
