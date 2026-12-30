// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { configureTts, onTtsEngine, playbackPosition, playbackReferenceDb, speak, speechChunks, stopSpeaking, wavEnvelope } from "./tts";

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
  it("speaks with the backend's natural voice", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("RIFF", { status: 200 }));
    const engines: string[] = [];
    onTtsEngine((e) => engines.push(e));
    const onStart = vi.fn();
    const onEnd = vi.fn();
    speak("Which one did you mean?", onStart, onEnd);
    await vi.waitFor(() => expect(onStart).toHaveBeenCalled());
    expect(fetchSpy).toHaveBeenCalledWith("/api/tts", expect.objectContaining({ method: "POST" }));
    expect(JSON.parse(fetchSpy.mock.calls[0][1]!.body as string)).toEqual({ text: "Which one did you mean?" });
    expect(onStart).toHaveBeenCalled();
    FakeAudio.last!.onended!();
    await vi.waitFor(() => expect(onEnd).toHaveBeenCalled());
    expect(engines).toEqual(["piper"]);
    expect(spoken).toEqual([]);
  });

  it("falls back to an on-device browser voice, visibly, when the natural voice is unavailable", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ detail: "Piper voice 'x' is not downloaded." }), { status: 503 }));
    const notes: string[] = [];
    onTtsEngine((e, why) => notes.push(`${e}: ${why}`));
    speak("Saved.", () => {}, () => {});
    await flush(); await flush();
    expect(spoken).toEqual(["Saved."]);
    expect(notes[0]).toMatch(/^browser: Natural voice unavailable: Piper voice 'x' is not downloaded/);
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


describe("speaking a reply sentence by sentence", () => {
  it("says the first sentence alone, then the rest in pieces cut at sentence ends", () => {
    expect(speechChunks("Got it. I've set the fund client to HDFC Fund Desk. What time was the meeting?"))
      .toEqual(["Got it.", "I've set the fund client to HDFC Fund Desk. What time was the meeting?"]);
    expect(speechChunks("The deal is 4.5 crore, e.g. the equity part. Save it?"))
      .toEqual(["The deal is 4.5 crore, e.g. the equity part.", "Save it?"]);
    expect(speechChunks("  One.   Two.  ")).toEqual(["One.", "Two."]);
    expect(speechChunks("Here's the summary: a call with Sarah Chen about the equity fundraising, on December 29. Save it?"))
      .toEqual(["Here's the summary:", "a call with Sarah Chen about the equity fundraising, on December 29. Save it?"]);
    expect(speechChunks("Okay, done.")).toEqual(["Okay, done."]);            // short: not cut
    expect(speechChunks("   ")).toEqual([]);
    const long = Array.from({ length: 12 }, (_, i) => `Sentence number ${i + 1} is here.`).join(" ");
    const parts = speechChunks(long, 70);
    expect(parts[0]).toBe("Sentence number 1 is here.");
    expect(parts.every((x) => x.length <= 70)).toBe(true);
    expect(parts.join(" ")).toBe(long);
  });

  it("plays the pieces in order, making the next one while the current one plays", async () => {
    const asked: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_u: string, init: RequestInit) => {
      asked.push(JSON.parse(init.body as string).text);
      return new Response(wav([[1, 0.3]]), { status: 200 });
    }));
    const onStart = vi.fn();
    const onEnd = vi.fn();
    speak("Got it. I've set the fund client. What time was it?", onStart, onEnd);
    await vi.waitFor(() => expect(FakeAudio.last).not.toBeNull());
    const first = FakeAudio.last!;
    await flush();
    expect(asked).toEqual(["Got it.", "I've set the fund client. What time was it?"]);   // the second is ready early
    expect(onStart).toHaveBeenCalledTimes(1);
    (first as unknown as { currentTime: number }).currentTime = 0.5;
    expect(playbackPosition()).toEqual({ played_s: 0.5, total_s: expect.any(Number) });
    first.onended!();
    await vi.waitFor(() => expect(FakeAudio.last).not.toBe(first));
    (FakeAudio.last as unknown as { currentTime: number }).currentTime = 0.25;
    expect(playbackPosition()).toEqual({ played_s: 1.25, total_s: 2 });                 // across both pieces
    expect(onEnd).not.toHaveBeenCalled();
    FakeAudio.last!.onended!();
    await vi.waitFor(() => expect(onEnd).toHaveBeenCalledTimes(1));
    expect(onStart).toHaveBeenCalledTimes(1);
    expect(spoken).toEqual([]);
  });

  it("says the rest with the browser voice when a later piece cannot be made", async () => {
    let n = 0;
    vi.stubGlobal("fetch", vi.fn(async () => (++n === 1
      ? new Response(wav([[0.5, 0.3]]), { status: 200 })
      : new Response(JSON.stringify({ detail: "Kokoro could not synthesize speech (Error)." }), { status: 503 }))));
    const onEnd = vi.fn();
    speak("First one. Then the second one.", () => {}, onEnd);
    await vi.waitFor(() => expect(FakeAudio.last).not.toBeNull());
    FakeAudio.last!.onended!();
    await vi.waitFor(() => expect(spoken).toEqual(["Then the second one."]));
    expect(onEnd).not.toHaveBeenCalled();                       // the browser voice ends it
  });

  it("stopping mid-reply plays nothing more", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(wav([[0.5, 0.3]]), { status: 200 })));
    const onEnd = vi.fn();
    speak("First one. Then the second one.", () => {}, onEnd);
    await vi.waitFor(() => expect(FakeAudio.last).not.toBeNull());
    const first = FakeAudio.last!;
    stopSpeaking();
    expect(first.paused).toBe(true);
    first.onended?.();
    await flush(); await flush();
    expect(FakeAudio.last).toBe(first);
    expect(onEnd).not.toHaveBeenCalled();
    expect(playbackPosition()).toBeNull();
  });
});

/** A PCM16 mono WAV: `parts` = [seconds, amplitude 0..1] of a 440 Hz tone. */
function wav(parts: [number, number][], rate = 22050): ArrayBuffer {
  const samples = parts.flatMap(([sec, amp]) => Array.from({ length: Math.round(sec * rate) }, (_, i) => amp * Math.sin((2 * Math.PI * 440 * i) / rate)));
  const buf = new ArrayBuffer(44 + samples.length * 2);
  const v = new DataView(buf);
  const str = (o: number, t: string) => [...t].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF"); v.setUint32(4, 36 + samples.length * 2, true); str(8, "WAVE");
  str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, "data"); v.setUint32(40, samples.length * 2, true);
  samples.forEach((x, i) => v.setInt16(44 + i * 2, Math.round(x * 32767), true));
  return buf;
}

describe("reply loudness (for telling echo from the user)", () => {
  it("reads a WAV's loudness every 20 ms", () => {
    const env = wavEnvelope(wav([[0.2, 0], [0.2, 0.5], [0.2, 0.05]]))!;
    expect(env.length).toBe(30);
    expect(env[5]).toBeLessThan(-80);                    // silence
    expect(env[15]).toBeCloseTo(-9, 0);                  // 0.5 sine = -9 dBFS
    expect(env[25]).toBeCloseTo(-29, 0);
    expect(wavEnvelope(new TextEncoder().encode("not a wav file at all, definitely not").buffer)).toBeNull();
  });

  it("reports the loudest point of the last 0.4 s of playback, and nothing for the browser voice", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(wav([[0.5, 0.5], [1, 0]]), { status: 200 })));
    speak("Hello", () => undefined, () => undefined);
    await vi.waitFor(() => expect(FakeAudio.last).not.toBeNull());
    const a = FakeAudio.last! as unknown as { currentTime: number };
    a.currentTime = 0.3;
    expect(playbackReferenceDb()).toBeCloseTo(-9, 0);
    a.currentTime = 0.8;                                  // 0.3 s after the tone: still inside the window
    expect(playbackReferenceDb()).toBeCloseTo(-9, 0);
    a.currentTime = 1.2;
    expect(playbackReferenceDb()!).toBeLessThan(-80);
    stopSpeaking();
    expect(playbackReferenceDb()).toBeNull();
  });
});
