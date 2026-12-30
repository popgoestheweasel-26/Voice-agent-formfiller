// The microphone worklet (wwwroot/worklets/pcm-recorder.js), run as the browser runs it: 128-sample
// blocks at the microphone's rate in, 16 kHz 16-bit chunks of 640 samples out.
import { readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const SOURCE = readFileSync(resolve(dirname(fileURLToPath(import.meta.url)),
    "../../../ActivityAssistant.Web/wwwroot/worklets/pcm-recorder.js"), "utf8");

function makeRecorder(rate) {
    let Processor;
    class AudioWorkletProcessor { constructor() { this.port = { postMessage: (m) => this.sent.push(m) }; this.sent = []; } }
    new Function("AudioWorkletProcessor", "registerProcessor", "sampleRate", SOURCE)(
        AudioWorkletProcessor, (_name, cls) => { Processor = cls; }, rate);
    return new Processor();
}

/** Feed `seconds` of a tone (or a function of time) and return the 16 kHz output as floats. */
function record(rate, signal, seconds = 1) {
    const rec = makeRecorder(rate);
    const total = Math.round(rate * seconds);
    for (let start = 0; start < total; start += 128) {
        const block = new Float32Array(Math.min(128, total - start));
        for (let i = 0; i < block.length; i++) block[i] = signal((start + i) / rate);
        rec.process([[block]]);
    }
    const out = [];
    for (const m of rec.sent) for (const v of new Int16Array(m.pcm)) out.push(v / 32768);
    return { out, sent: rec.sent };
}

const tone = (hz, amp = 0.5) => (t) => amp * Math.sin(2 * Math.PI * hz * t);
const rms = (xs) => Math.sqrt(xs.reduce((a, x) => a + x * x, 0) / xs.length);
const db = (x, ref) => 20 * Math.log10(x / ref);

describe("microphone audio at 16 kHz", () => {
    for (const rate of [48000, 44100]) {
        it(`keeps speech at its level (${rate} Hz)`, () => {
            for (const hz of [300, 1000, 3000, 6000]) {
                const { out } = record(rate, tone(hz));
                expect(Math.abs(db(rms(out.slice(400)), 0.5 / Math.SQRT2))).toBeLessThan(0.5);
            }
        });

        it(`removes sound above 8 kHz instead of folding it into the speech band (${rate} Hz)`, () => {
            // A 12 kHz hiss at 48 kHz, taken every third sample, would come back as a 4 kHz tone.
            for (const hz of [9000, 12000, 16000]) {
                const { out } = record(rate, tone(hz));
                expect(db(rms(out.slice(400)), 0.5 / Math.SQRT2)).toBeLessThan(-40);
            }
        });

        it(`gives 16,000 samples a second in 40 ms chunks with their level (${rate} Hz)`, () => {
            const { out, sent } = record(rate, tone(1000, 0.25), 2);
            expect(sent.every((m) => new Int16Array(m.pcm).length === 640)).toBe(true);
            expect(Math.abs(out.length - 32000)).toBeLessThanOrEqual(640);
            expect(sent[10].level).toBeCloseTo(0.25 / Math.SQRT2, 2);
        });
    }

    it("clips a too-loud input rather than wrapping around", () => {
        const { out } = record(48000, tone(500, 1.5), 0.5);
        expect(Math.max(...out)).toBeLessThanOrEqual(1);
        expect(Math.min(...out)).toBeGreaterThanOrEqual(-1);
        expect(Math.max(...out)).toBeGreaterThan(0.99);
    });
});
