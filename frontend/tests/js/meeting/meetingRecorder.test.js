// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
const mocks = vi.hoisted(() => ({ beep: vi.fn(() => Promise.resolve()), speak: vi.fn() }));
vi.mock("../../../ActivityAssistant.Web/wwwroot/js/meeting/beep.js", () => ({ playBeep: mocks.beep }));
vi.mock("../../../ActivityAssistant.Web/wwwroot/js/voice/tts.js", () => ({ speak: mocks.speak, stopSpeaking: vi.fn(), resetTts: vi.fn(), onTtsEngine: vi.fn() }));
vi.mock("../../../ActivityAssistant.Web/wwwroot/js/audio/micCapture.js", () => ({ MicCapture: class {
        start = () => Promise.resolve();
        stop = () => Promise.resolve();
    } }));
import { __meetingMicChunkForTests as chunk, __micHooksForTests as micHooks, __setMeetingSocketForTests, continueMeeting, endMeeting, handleMeetingMessage, resumeAfterReload, useMeeting, } from "../../../ActivityAssistant.Web/wwwroot/js/meeting/meetingRecorder.js";
let sent = [];
const pcm = (bytes = 1280) => new ArrayBuffer(bytes);
const started = { type: "started", id: "abc123def456", key: "secret-key", reminder_s: 900, max_s: 28800, resume_s: 180,
    elapsed_s: 0, speech: { model: "base.en" }, llm: { model: "qwen2.5:3b", ok: true } };
function fakeSocket() {
    return { readyState: 1, send: (d) => sent.push(typeof d === "string" ? JSON.parse(d) : d.byteLength), close: vi.fn() };
}
beforeEach(() => {
    sent = [];
    mocks.beep.mockClear();
    mocks.speak.mockClear();
    sessionStorage.clear();
    useMeeting.setState({ status: "idle", segments: [], reminder: null, notice: null, lastEndedId: null, title: "Weekly sync" });
    __setMeetingSocketForTests(fakeSocket());
    handleMeetingMessage(started);
});
afterEach(() => { __setMeetingSocketForTests(null); vi.unstubAllGlobals(); });
describe("meeting recorder", () => {
    it("streams audio and shows the live transcript in time order, each line once", () => {
        expect(useMeeting.getState().status).toBe("recording");
        chunk(pcm(), 0.05);
        expect(sent).toEqual([1280]);
        handleMeetingMessage({ type: "segment", idx: 1, start_s: 9, end_s: 12, text: "Second." });
        handleMeetingMessage({ type: "segment", idx: 0, start_s: 1.2, end_s: 4, text: "Let's start with the budget." });
        handleMeetingMessage({ type: "segment", idx: 0, start_s: 1.2, end_s: 4, text: "Let's start with the budget." });
        expect(useMeeting.getState().segments.map((s) => s.text)).toEqual(["Let's start with the budget.", "Second."]);
    });
    it("keeps the meeting so it can be resumed after a page reload", () => {
        expect(JSON.parse(sessionStorage.getItem("meeting.live"))).toEqual({ id: "abc123def456", key: "secret-key", title: "Weekly sync" });
        handleMeetingMessage({ type: "ended", id: "abc123def456", reason: "stopped" });
        expect(sessionStorage.getItem("meeting.live")).toBeNull();
    });
    it("every 15 minutes: beeps and asks, without speaking and without pausing the recording", () => {
        handleMeetingMessage({ type: "reminder", n: 1, elapsed_s: 900, message: "15 minutes have passed. Would you like to continue recording?", stops_in_s: null });
        const s = useMeeting.getState();
        expect(s.reminder?.message).toBe("15 minutes have passed. Would you like to continue recording?");
        expect(s.status).toBe("recording");
        expect(mocks.beep).toHaveBeenCalledOnce();
        expect(mocks.speak).not.toHaveBeenCalled(); // nothing spoken: nothing extra in the transcript
        chunk(pcm(), 0.05);
        expect(sent).toEqual([1280]); // still recording while it is shown
        expect(document.title).toContain("⏰");
    });
    it("continue answers the reminder; the server confirms a spoken answer too", () => {
        handleMeetingMessage({ type: "reminder", n: 2, elapsed_s: 1800, message: "30 minutes have passed. Would you like to continue recording?", stops_in_s: null });
        continueMeeting();
        expect(sent).toContainEqual({ type: "continue" });
        expect(useMeeting.getState().reminder).toBeNull();
        handleMeetingMessage({ type: "reminder", n: 3, elapsed_s: 2700, message: "45 minutes…", stops_in_s: null });
        handleMeetingMessage({ type: "continued", by: "voice" });
        expect(useMeeting.getState().reminder).toBeNull();
        expect(useMeeting.getState().notice).toContain("Heard “continue recording”");
    });
    it("after a dropped connection, sends exactly the audio the server did not receive", () => {
        chunk(pcm(), 0.05);
        chunk(pcm(), 0.05);
        useMeeting.setState({ status: "reconnecting" });
        chunk(pcm(), 0.05); // kept, not sent: no connection
        expect(sent).toEqual([1280, 1280]);
        sent = [];
        handleMeetingMessage({ type: "resumed", id: "abc123def456", received_bytes: 1920, elapsed_s: 30, reminder: null });
        expect(sent).toEqual([640, 1280]); // the last half of chunk 2, then chunk 3
        expect(useMeeting.getState().status).toBe("recording");
    });
    it("reports audio it could not keep as a gap, so the times stay right", () => {
        for (let i = 0; i < 7; i++)
            chunk(pcm(1_000_000), 0.05); // more than the 3 minutes kept
        useMeeting.setState({ status: "reconnecting" });
        sent = [];
        handleMeetingMessage({ type: "resumed", id: "abc123def456", received_bytes: 0, elapsed_s: 300, reminder: null });
        const gap = sent[0];
        expect(gap.type).toBe("gap");
        expect(gap.bytes).toBeGreaterThan(0);
        expect(gap.bytes + sent.slice(1).reduce((a, b) => a + b, 0)).toBe(7_000_000);
    });
    it("ending asks the server to stop, then shows the finished meeting", () => {
        endMeeting();
        expect(sent).toContainEqual({ type: "stop" });
        expect(useMeeting.getState().status).toBe("ending");
        handleMeetingMessage({ type: "ended", id: "abc123def456", reason: "stopped" });
        expect(useMeeting.getState().status).toBe("idle");
        expect(useMeeting.getState().lastEndedId).toBe("abc123def456");
    });
    it("a recording that already ended on the server is shown instead of resumed", () => {
        handleMeetingMessage({ type: "error", code: "not_live", recoverable: false, message: "This recording has already ended." });
        const s = useMeeting.getState();
        expect(s.status).toBe("idle");
        expect(s.lastEndedId).toBe("abc123def456");
        expect(sessionStorage.getItem("meeting.live")).toBeNull();
    });
    it("after a page reload and Resume, the lines saved before the reload are shown again", async () => {
        const opened = [];
        class FakeWs {
            static OPEN = 1;
            readyState = 1;
            binaryType = "";
            sent = [];
            onopen;
            onmessage;
            onclose;
            onerror;
            constructor() { opened.push(this); }
            send(d) { this.sent.push(typeof d === "string" ? JSON.parse(d) : "audio"); }
            close() { }
        }
        vi.stubGlobal("WebSocket", FakeWs);
        vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({
            id: "abc123def456", segments: [{ idx: 0, start_s: 1, end_s: 4, text: "Before the reload." }],
        }), { status: 200 })));
        __setMeetingSocketForTests(null);
        useMeeting.setState({ status: "idle", segments: [], meetingId: null, resumable: { id: "abc123def456", key: "secret-key", title: "" } });
        const resuming = resumeAfterReload();
        const ws = opened[0];
        ws.onopen?.();
        expect(ws.sent[0]).toEqual({ type: "resume", id: "abc123def456", key: "secret-key" });
        ws.onmessage?.({ data: JSON.stringify({ type: "resumed", id: "abc123def456", received_bytes: 64000, elapsed_s: 3, reminder: null }) });
        ws.onmessage?.({ data: JSON.stringify({ type: "segment", idx: 1, start_s: 3.5, end_s: 5, text: "After the reload." }) });
        await resuming;
        await vi.waitFor(() => expect(useMeeting.getState().segments.map((g) => g.text)).toEqual(["Before the reload.", "After the reload."]));
        expect(ws.sent).toContainEqual({ type: "gap", bytes: 32000 }); // the reload second, as silence
        expect(useMeeting.getState().status).toBe("recording");
    });
    it("warns when the microphone delivers nothing but digital silence, and clears when sound is back", () => {
        let now = 1000;
        const clock = vi.spyOn(performance, "now").mockImplementation(() => now);
        try {
            for (let i = 0; i < 100; i++) {
                chunk(pcm(), 0);
                now += 40;
            } // 4 s of exact zeros: could be a pause
            expect(useMeeting.getState().micWarning).toBeNull();
            for (let i = 0; i < 40; i++) {
                chunk(pcm(), 0);
                now += 40;
            } // 5.6 s: the track is dead or muted
            expect(useMeeting.getState().micWarning).toMatch(/No sound is coming from the microphone/);
            chunk(pcm(), 0.02);
            expect(useMeeting.getState().micWarning).toBeNull();
            expect(sent.filter((x) => x === 1280).length).toBe(141); // every chunk was still sent
        }
        finally {
            clock.mockRestore();
        }
    });
    it("a microphone that disconnects is reconnected, with silence recorded in between", async () => {
        vi.useFakeTimers();
        try {
            micHooks.onEnded();
            expect(useMeeting.getState().micWarning).toMatch(/microphone was disconnected/);
            await vi.advanceTimersByTimeAsync(400);
            const filled = sent.filter((x) => x === 1280).length;
            expect(filled).toBeGreaterThanOrEqual(9); // 40 ms of silence every 40 ms
            await vi.advanceTimersByTimeAsync(700); // the retry opens the microphone again
            expect(useMeeting.getState().micWarning).toBeNull();
            expect(useMeeting.getState().notice).toMatch(/microphone is back/);
            const after = sent.length;
            await vi.advanceTimersByTimeAsync(400);
            expect(sent.length).toBe(after); // no more filler once it is back
            expect(useMeeting.getState().status).toBe("recording");
        }
        finally {
            vi.useRealTimers();
        }
    });
    it("a muted microphone is shown, and cleared when it is unmuted", () => {
        micHooks.onMute(true);
        expect(useMeeting.getState().micWarning).toMatch(/muted by the system/);
        micHooks.onMute(false);
        expect(useMeeting.getState().micWarning).toBeNull();
    });
});
