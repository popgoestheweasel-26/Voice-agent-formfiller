// @vitest-environment jsdom
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { until, viewHtml } from "./libs.js";
import { initVoicePanel } from "../../../ActivityAssistant.Web/wwwroot/js/ui/voicePanel.js";
import { useVoice } from "../../../ActivityAssistant.Web/wwwroot/js/voice/voiceSession.js";
import { useMeeting } from "../../../ActivityAssistant.Web/wwwroot/js/meeting/meetingRecorder.js";

const HEALTH = {
  ready: true,
  speech: { ok: true, model: "base.en", detail: "" },
  llm: { ok: true, model: "qwen2.5:1.5b", detail: "" },
  tts: { provider: "kokoro", model: "af_heart" },
};
let fetch;
const initial = useVoice.getState();

beforeAll(() => {
  fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(HEALTH)));
  document.body.innerHTML = viewHtml("ActivityView/_VoiceAssistant.cshtml");
  initVoicePanel();
});
afterAll(() => fetch.mockRestore());
beforeEach(() => useVoice.setState({ ...initial, panelOpen: false }));

const panel = () => document.getElementById("voice-panel");
const launcher = () => document.getElementById("voice-launcher");
const status = () => panel().querySelector('[data-testid="activity-label"]').textContent;
const button = (label) => [...panel().querySelectorAll("button")].find((b) => b.textContent.trim() === label);

describe("voice panel", () => {
  it("starts collapsed as a 'Fill by voice' button", () => {
    expect(launcher().hidden).toBe(false);
    expect(panel().hidden).toBe(true);
    expect(launcher().textContent).toContain("Fill by voice");
  });

  it("opens, shows the live state and the models in use", async () => {
    useVoice.setState({ panelOpen: true, status: "ready", phase: "listening" });
    expect(panel().hidden).toBe(false);
    expect(launcher().hidden).toBe(true);
    expect(status()).toBe("Listening");
    useVoice.setState({ phase: "processing" });
    expect(status()).toBe("Filling the form… (mic paused)");
    expect(panel().querySelector(".aa-orb").classList.contains("is-busy")).toBe(true);
    await until(() => expect(panel().querySelector('[data-testid="provider-bar"]').textContent)
      .toContain("Hearing: Whisper base.en"));
    const bar = panel().querySelector('[data-testid="provider-bar"]').textContent;
    expect(bar).toContain("Understanding: Ollama qwen2.5:1.5b");
    expect(bar).toContain("Natural voice (Kokoro af_heart)");
    expect(bar).toContain("Private: everything runs on this computer");
    expect(String(fetch.mock.calls[0][0])).toBe("/api/providers/health");
  });

  it("shows the conversation, and the mic level only rescales the orb", () => {
    useVoice.setState({ panelOpen: true, status: "ready", lines: [
      { id: 1, role: "user", text: "Call with ABC" },
      { id: 2, role: "assistant", text: "Which client?" },
    ] });
    const lines = panel().querySelector(".aa-voice-lines");
    const first = lines.firstElementChild;
    expect([...lines.children].map((l) => l.textContent)).toEqual(["Call with ABC", "Which client?"]);
    expect(first.classList.contains("aa-line-user")).toBe(true);
    useVoice.setState({ micLevel: 0.05 });
    expect(lines.firstElementChild).toBe(first);   // not redrawn
    expect(panel().querySelector(".aa-orb-core").style.transform).toBe("scale(1.3)");
  });

  it("enables the controls for a live session only", () => {
    useVoice.setState({ panelOpen: true, status: "idle" });
    expect(button("Start").disabled).toBe(false);
    expect(button("Pause").disabled).toBe(true);
    expect(panel().querySelector(".aa-voice-input").disabled).toBe(true);
    useVoice.setState({ status: "ready" });
    expect(button("Stop")).toBeTruthy();
    expect(button("Pause").disabled).toBe(false);
    expect(panel().querySelector(".aa-voice-input").disabled).toBe(false);
    useVoice.setState({ paused: true });
    expect(button("Resume")).toBeTruthy();
  });

  it("will not start while a meeting is being recorded", () => {
    const meeting = useMeeting.getState();
    useMeeting.setState({ status: "recording" });
    useVoice.setState({ panelOpen: true, status: "idle" });
    expect(button("Start").disabled).toBe(true);
    expect(panel().textContent).toContain("A meeting is being recorded");
    useMeeting.setState(meeting, true);
  });

  it("shows an error with Retry, and the assistant's question", () => {
    useVoice.setState({ panelOpen: true, status: "error", error: { message: "Ollama is not running", recoverable: true } });
    expect(panel().querySelector(".aa-voice-error").textContent)
      .toContain("Ollama is not running. Your form is unchanged; you can keep filling it by hand.");
    expect(button("Retry")).toBeTruthy();
    useVoice.setState({ status: "ready", error: null, phase: "needs_clarification", lastQuestion: "Which Rahul Sharma?" });
    const q = panel().querySelector(".aa-voice-question");
    expect(q.hidden).toBe(false);
    expect(q.textContent).toBe("Needs your answerWhich Rahul Sharma?");
  });
});
