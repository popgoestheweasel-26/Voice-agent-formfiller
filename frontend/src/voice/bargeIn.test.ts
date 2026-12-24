import { describe, expect, it } from "vitest";
import { BargeInDetector } from "./bargeIn";

const lvl = (db: number) => 10 ** (db / 20);
// Natural speech: syllables with short dips between them.
const speechPattern = (db: number, chunks: number) =>
  Array.from({ length: chunks }, (_, i) => lvl(i % 4 === 3 ? db - 25 : db));

function run(d: BargeInDetector, room: number[], playback: number[]): number | null {
  room.forEach((l) => d.observe(l, false));
  for (let i = 0; i < playback.length; i++) if (d.observe(playback[i], true)) return i;
  return null;
}

describe("barge-in", () => {
  it("normal speaking voice interrupts within ~0.5 s, despite gaps between syllables", () => {
    const d = new BargeInDetector();
    const quietEcho = Array(20).fill(lvl(-62));
    const at = run(d, Array(50).fill(lvl(-60)), [...quietEcho, ...speechPattern(-30, 30)]);
    expect(at).not.toBeNull();
    expect((at! - 20) * 40).toBeLessThanOrEqual(500);
  });

  it("the old fixed threshold case: speech at -28 dBFS (RMS 0.04) now interrupts", () => {
    const d = new BargeInDetector();
    expect(run(d, Array(50).fill(lvl(-55)), [...Array(10).fill(lvl(-58)), ...speechPattern(-28, 20)])).not.toBeNull();
  });

  it("the assistant's own voice leaking into the mic does not interrupt it", () => {
    const d = new BargeInDetector();
    const echo = Array.from({ length: 150 }, (_, i) => lvl(-40 + 6 * Math.sin(i / 2)));   // fluctuating echo
    expect(run(d, Array(50).fill(lvl(-60)), echo)).toBeNull();
  });

  it("the user can still interrupt over an echo", () => {
    const d = new BargeInDetector();
    const echo = Array.from({ length: 50 }, (_, i) => lvl(-40 + 6 * Math.sin(i / 2)));
    expect(run(d, Array(50).fill(lvl(-60)), [...echo, ...speechPattern(-22, 20)])).not.toBeNull();
  });

  it("steady room noise and single clicks do not interrupt", () => {
    const d = new BargeInDetector();
    const noisy = [...Array(100).fill(lvl(-48)), lvl(-15), ...Array(20).fill(lvl(-48)), lvl(-15), lvl(-15)];
    expect(run(d, Array(50).fill(lvl(-48)), noisy)).toBeNull();
  });
});
