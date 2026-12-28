import { describe, expect, it } from "vitest";
import env from "./__fixtures__/speechEnvelopes.json";
import { BargeInDetector, type Sensitivity } from "./bargeIn";

// Loudness envelopes (dBFS per 40 ms) of real Piper speech: three assistant questions and
// one user answer. The microphone is simulated as room noise + the reply leaking back
// (delayed, at some coupling) + optionally the user talking.
const ROOM = -55;
const lvl = (db: number) => 10 ** (db / 20);
const sumDb = (...dbs: number[]) => 10 * Math.log10(dbs.reduce((a, d) => a + 10 ** (d / 10), 0));
const REF_WINDOW = 10; // tts.ts reports the loudest of the last 0.4 s

interface Sim {
  reply: number[];
  coupling: number;          // dB: how loud the reply is in the mic relative to the file
  delay?: number;            // chunks of speaker -> mic delay (Bluetooth up to ~8)
  user?: { gain: number };   // the user starts talking a third of the way into the reply
  withReference?: boolean;   // false = browser voice (no reference)
  sensitivity?: Sensitivity;
  preparing?: number;        // chunks while Piper prepares the reply
}

const userStart = (reply: number[]) => Math.floor(reply.length / 3);

/** Returns the chunk index (from the start of playback) at which it interrupts, or null. */
function simulate(s: Sim): number | null {
  const d = new BargeInDetector(s.sensitivity ?? "normal");
  for (let i = 0; i < 50; i++) d.observe(lvl(ROOM), "silent");
  for (let i = 0; i < (s.preparing ?? 15); i++) if (d.observe(lvl(ROOM), "preparing")) return -1;
  const delay = s.delay ?? 3;
  const at = userStart(s.reply);
  for (let i = 0; i < s.reply.length; i++) {
    const parts = [ROOM, (s.reply[i - delay] ?? -90) + s.coupling];
    if (s.user && i >= at) parts.push((env.user[i - at] ?? -90) + s.user.gain);
    const ref = Math.max(...s.reply.slice(Math.max(0, i - REF_WINDOW), i + 1));
    if (d.observe(lvl(sumDb(...parts)), "playing", s.withReference === false ? null : ref)) return i;
  }
  return null;
}

describe("barge-in: the assistant's own voice never interrupts it", () => {
  // Coupling -3 dB = laptop speakers with no echo cancellation at all; -30 = good cancellation.
  for (const coupling of [-3, -10, -20, -30]) {
    for (const delay of [1, 3, 8]) {
      it(`echo at ${coupling} dB, ${delay * 40} ms speaker delay`, () => {
        for (const reply of env.assistant) expect(simulate({ reply, coupling, delay })).toBeNull();
      });
    }
  }
  it("also with the browser voice (no reference), for typical echo levels", () => {
    for (const coupling of [-10, -20, -30])
      for (const reply of env.assistant) expect(simulate({ reply, coupling, withReference: false })).toBeNull();
  });
  it("is not set off by the wait while the reply is being prepared (the reported bug)", () => {
    for (const reply of env.assistant) expect(simulate({ reply, coupling: -10, preparing: 25 })).toBeNull();
  });
});

describe("barge-in: the user can interrupt", () => {
  it("at normal speaking level over a typical echo, within about half a second", () => {
    for (const reply of env.assistant) {
      const hit = simulate({ reply, coupling: -20, user: { gain: 0 } });
      expect(hit).not.toBeNull();
      expect((hit! - userStart(reply)) * 40).toBeLessThanOrEqual(600);
    }
  });
  it("even over a very strong echo (no echo cancellation), when speaking clearly louder than the reply", () => {
    for (const reply of env.assistant) expect(simulate({ reply, coupling: -6, user: { gain: 10 } })).not.toBeNull();
  });
  it("with the browser voice", () => {
    for (const reply of env.assistant) expect(simulate({ reply, coupling: -20, withReference: false, user: { gain: 0 } })).not.toBeNull();
  });
  it("while the reply is still being prepared", () => {
    const d = new BargeInDetector();
    for (let i = 0; i < 50; i++) d.observe(lvl(ROOM), "silent");
    const hit = env.user.findIndex((db: number) => d.observe(lvl(sumDb(ROOM, db - 5)), "preparing"));
    expect(hit).toBeGreaterThan(0);
    expect(hit * 40).toBeLessThanOrEqual(600);
    expect(d.onsetChunks).toBeLessThanOrEqual(hit + 5); // only the user's own words are sent on
  });
});

describe("barge-in: sensitivity", () => {
  const reply = env.assistant[1];
  it("off never interrupts", () => {
    expect(simulate({ reply, coupling: -20, sensitivity: "off", user: { gain: 6 } })).toBeNull();
  });
  it("low needs more than high", () => {
    const high = simulate({ reply, coupling: -20, sensitivity: "high", user: { gain: 0 } });
    const low = simulate({ reply, coupling: -20, sensitivity: "low", user: { gain: 0 } });
    expect(high).not.toBeNull();
    expect(low === null || low > high!).toBe(true);
  });
  it("quiet speech far from the mic does not interrupt on low", () => {
    expect(simulate({ reply, coupling: -20, sensitivity: "low", user: { gain: -25 } })).toBeNull();
  });
});

describe("barge-in: noise", () => {
  it("steady room noise and single clicks do not interrupt", () => {
    const d = new BargeInDetector();
    for (let i = 0; i < 50; i++) d.observe(lvl(-48), "silent");
    const mic = [...Array(100).fill(-48), -15, ...Array(20).fill(-48), -15, -15];
    expect(mic.some((db) => d.observe(lvl(db), "playing", -80))).toBe(false);
  });
});
