// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
const tts = vi.hoisted(() => ({ onStart: null, onEnd: null, refDb: -90 }));
vi.mock("../../../ActivityAssistant.Web/wwwroot/js/voice/tts.js", () => ({
    speak: (_t, onStart, onEnd) => { tts.onStart = onStart; tts.onEnd = onEnd; },
    stopSpeaking: vi.fn(),
    resetTts: vi.fn(),
    onTtsEngine: vi.fn(),
    playbackReferenceDb: () => tts.refDb,
    playbackPosition: () => ({ played_s: 1.5, total_s: 4 }),
}));
import { __micChunkForTests as chunk, __setSocketForTests, configureBargeIn, configureMic, handleServerMessage, setBargeInSensitivity, setMicSensitivity, useVoice, } from "../../../ActivityAssistant.Web/wwwroot/js/voice/voiceSession.js";
let audioSent = 0;
let messages = [];
const pcm = () => new Int16Array(640).buffer;
beforeEach(() => {
    audioSent = 0;
    messages = [];
    tts.refDb = -90;
    useVoice.setState({ status: "ready", phase: "listening", paused: false, speaking: false, ttsOn: true, lines: [] });
    __setSocketForTests({ readyState: 1, send: (d) => { if (typeof d !== "string")
            audioSent++;
        else
            messages.push(JSON.parse(d)); } });
});
afterEach(() => { __setSocketForTests(null); vi.useRealTimers(); });
describe("listening pauses while the assistant fills the form", () => {
    it("sends audio while listening", () => {
        chunk(pcm(), 0.01);
        expect(audioSent).toBe(1);
    });
    it.each(["transcribing", "processing", "updating_fields", "saving"])("sends nothing while %s", (phase) => {
        handleServerMessage({ type: "state", state: phase });
        for (let i = 0; i < 20; i++)
            chunk(pcm(), 0.2); // even loud talking
        expect(audioSent).toBe(0);
    });
    it("holds audio while the reply is prepared and spoken, then resumes after a short echo tail", () => {
        vi.useFakeTimers();
        handleServerMessage({ type: "state", state: "processing" });
        handleServerMessage({ type: "assistant", kind: "info", text: "Added ABC Capital." });
        handleServerMessage({ type: "state", state: "listening" });
        chunk(pcm(), 0.005); // Piper still synthesising: held, not sent
        expect(audioSent).toBe(0);
        tts.onStart();
        chunk(pcm(), 0.005); // speaking (quiet room, no barge-in): held
        expect(audioSent).toBe(0);
        tts.onEnd();
        chunk(pcm(), 0.005); // echo tail: still ignored
        expect(audioSent).toBe(0);
        vi.advanceTimersByTime(700); // echo tail is 600 ms (Bluetooth delay)
        chunk(pcm(), 0.005);
        expect(audioSent).toBe(1); // listening again
    });
});
const lvl = (db) => 10 ** (db / 20);
describe("talking over the assistant", () => {
    it("its own echo does not interrupt; the user's voice does, and only their words are sent", () => {
        setBargeInSensitivity("normal");
        for (let i = 0; i < 50; i++)
            chunk(pcm(), lvl(-55)); // learn the room
        audioSent = 0;
        handleServerMessage({ type: "assistant", kind: "question", text: "Which Rahul Sharma did you mean?" });
        tts.onStart();
        tts.refDb = -12;
        for (let i = 0; i < 60; i++)
            chunk(pcm(), lvl(i % 3 ? -30 : -45)); // reply leaking back at about -18 dB
        expect(useVoice.getState().speaking).toBe(true);
        expect(audioSent).toBe(0);
        let n = 0;
        while (useVoice.getState().speaking && n < 40) {
            chunk(pcm(), lvl(n % 4 === 3 ? -40 : -8));
            n++;
        } // user talks
        expect(useVoice.getState().speaking).toBe(false);
        expect(n * 40).toBeLessThanOrEqual(600);
        expect(messages).toContainEqual({ type: "barge_in", played_s: 1.5, total_s: 4 });
        expect(audioSent).toBeGreaterThan(0);
        expect(audioSent).toBeLessThanOrEqual(n + 4); // not the second of echo before it
    });
    it("off never interrupts", () => {
        setBargeInSensitivity("off");
        handleServerMessage({ type: "assistant", kind: "question", text: "Shall I save it?" });
        tts.onStart();
        for (let i = 0; i < 40; i++)
            chunk(pcm(), lvl(-6));
        expect(useVoice.getState().speaking).toBe(true);
        expect(messages.some((m) => m.type === "barge_in")).toBe(false);
        setBargeInSensitivity("normal");
    });
    it("remembers the user's choice over the server default", () => {
        localStorage.removeItem("voice.bargeIn");
        useVoice.setState({ bargeIn: "normal" });
        configureBargeIn("low");
        expect(useVoice.getState().bargeIn).toBe("low");
        setBargeInSensitivity("high");
        configureBargeIn("low");
        expect(useVoice.getState().bargeIn).toBe("high");
        expect(localStorage.getItem("voice.bargeIn")).toBe("high");
        localStorage.removeItem("voice.bargeIn");
    });
});
describe("microphone sensitivity", () => {
    afterEach(() => { localStorage.removeItem("voice.micSensitivity"); useVoice.setState({ micSensitivity: "normal" }); });
    it("is sent to the server at once and remembered in this browser", () => {
        setMicSensitivity("high");
        expect(useVoice.getState().micSensitivity).toBe("high");
        expect(messages).toContainEqual({ type: "mic_sensitivity", level: "high" });
        expect(localStorage.getItem("voice.micSensitivity")).toBe("high");
    });
    it("takes the server default unless this browser has its own choice", () => {
        configureMic("low");
        expect(useVoice.getState().micSensitivity).toBe("low");
        setMicSensitivity("high");
        configureMic("low");
        expect(useVoice.getState().micSensitivity).toBe("high");
    });
    it("ignores unknown levels", () => {
        configureMic("loudest");
        setMicSensitivity("loudest");
        expect(useVoice.getState().micSensitivity).toBe("normal");
        expect(messages.some((m) => m.type === "mic_sensitivity")).toBe(false);
    });
});
