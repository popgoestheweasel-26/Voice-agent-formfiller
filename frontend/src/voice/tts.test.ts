// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { configureTts, onTtsEngine, speak, stopSpeaking } from "./tts";

class FakeAudio {
  static last: FakeAudio | null = null;
  onplay: (() => void) | null = null;
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  paused = false;
  constructor(public src: string) { FakeAudio.last = this; }
  play() { this.onplay?.(); return Promise.resolve(); }
  pause() { this.paused = true; }
}

const spoken: string[] = [];
const flush = () => new Promise((r) => setTimeout(r, 0));

beforeEach(() => {
  spoken.length = 0;
  FakeAudio.last = null;
  vi.stubGlobal("Audio", FakeAudio);
  URL.createObjectURL = vi.fn(() => "blob:wav");
  URL.revokeObjectURL = vi.fn();
  vi.stubGlobal("SpeechSynthesisUtterance", class { voice = null; lang = ""; rate = 1; onstart = null; onend = null; onerror = null; constructor(public text: string) {} });
  vi.stubGlobal("speechSynthesis", {
    getVoices: () => [{ lang: "en-US", localService: true, default: true }, { lang: "en-GB", localService: false, default: false }],
    speak: (u: { text: string }) => spoken.push(u.text),
    cancel: vi.fn(),
  });
  configureTts(true);
});
afterEach(() => {
  stopSpeaking();
  onTtsEngine(null);
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("speech output", () => {
  it("speaks with Piper through the local backend", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("RIFF", { status: 200 }));
    const engines: string[] = [];
    onTtsEngine((e) => engines.push(e));
    const onStart = vi.fn();
    const onEnd = vi.fn();
    speak("Which one did you mean?", onStart, onEnd);
    await flush(); await flush();
    expect(fetchSpy).toHaveBeenCalledWith("/api/tts", expect.objectContaining({ method: "POST" }));
    expect(JSON.parse(fetchSpy.mock.calls[0][1]!.body as string)).toEqual({ text: "Which one did you mean?" });
    expect(onStart).toHaveBeenCalled();
    FakeAudio.last!.onended!();
    expect(onEnd).toHaveBeenCalled();
    expect(engines).toEqual(["piper"]);
    expect(spoken).toEqual([]);
  });

  it("falls back to an on-device browser voice, visibly, when Piper is unavailable", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "Piper voice 'x' is not downloaded." }), { status: 503 }));
    const notes: string[] = [];
    onTtsEngine((e, why) => notes.push(`${e}: ${why}`));
    speak("Saved.", () => {}, () => {});
    await flush(); await flush();
    expect(spoken).toEqual(["Saved."]);
    expect(notes[0]).toMatch(/^browser: Piper unavailable: Piper voice 'x' is not downloaded/);
    // Later replies go straight to the fallback instead of retrying Piper every time.
    speak("Next.", () => {}, () => {});
    expect(spoken).toEqual(["Saved.", "Next."]);
  });

  it("stopping cancels a reply that is still being synthesized", async () => {
    let aborted = false;
    vi.spyOn(globalThis, "fetch").mockImplementation((_u, init) => new Promise((_res, rej) => {
      init!.signal!.addEventListener("abort", () => { aborted = true; rej(new DOMException("aborted", "AbortError")); });
    }));
    const onStart = vi.fn();
    speak("A long reply", onStart, () => {});
    stopSpeaking();
    await flush();
    expect(aborted).toBe(true);
    expect(onStart).not.toHaveBeenCalled();
    expect(spoken).toEqual([]);
  });
});
