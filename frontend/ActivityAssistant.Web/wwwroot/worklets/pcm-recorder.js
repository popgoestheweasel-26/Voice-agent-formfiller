// AudioWorklet: converts microphone audio (context rate, usually 48 kHz) into
// 16 kHz mono 16-bit PCM in ~40 ms chunks, the format the backend's VAD and Whisper expect.
//
// Going down to 16 kHz keeps only sound below 8 kHz. What lies above (the hiss of "s", "sh",
// "f", fans, the microphone's own noise) must be filtered out first: taking every third
// sample without that folds it back into the speech band as distortion, and Whisper hears
// a rougher voice than the person's. Each output sample is therefore a low-pass filtered
// (windowed-sinc, cut at 7.6 kHz) value of the input at that moment, which also works when
// the input rate is not a multiple of 16 kHz (44.1 kHz).
const TARGET_RATE = 16000;
const CHUNK_SAMPLES = 640; // 40 ms at 16 kHz
const CUTOFF_HZ = 7600;    // a little below 8 kHz, so the filter has stopped by 8 kHz
const PHASES = 256;        // fractional positions the filter is worked out for

/** Filter weights per phase: row p holds the 2*half taps for an output p/PHASES of a sample
 *  after an input sample. Blackman-windowed sinc; each row sums to 1 (no change in level). */
function buildKernel(inputRate, half) {
  const fc = Math.min(CUTOFF_HZ, inputRate * 0.475) / inputRate;
  const taps = 2 * half;
  const table = new Float32Array(PHASES * taps);
  for (let p = 0; p < PHASES; p++) {
    const frac = p / PHASES;
    let sum = 0;
    for (let j = 0; j < taps; j++) {
      const d = j - (half - 1) - frac; // distance (input samples) from the output moment
      const x = 2 * fc * d;
      const sinc = d === 0 ? 1 : Math.sin(Math.PI * x) / (Math.PI * x);
      const w = (d + half) / (2 * half); // 0..1 across the window
      const blackman = 0.42 - 0.5 * Math.cos(2 * Math.PI * w) + 0.08 * Math.cos(4 * Math.PI * w);
      const v = 2 * fc * sinc * Math.max(0, blackman);
      table[p * taps + j] = v;
      sum += v;
    }
    for (let j = 0; j < taps; j++) table[p * taps + j] /= sum;
  }
  return table;
}

class PcmRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / TARGET_RATE;
    this.half = Math.ceil(16 * Math.max(1, this.step)); // filter reach, in input samples
    this.taps = 2 * this.half;
    this.kernel = buildKernel(sampleRate, this.half);
    // Input not yet used, starting with `half` samples of silence before the first sound.
    this.buf = new Float32Array(this.taps + 4096);
    this.len = this.half;
    this.pos = this.half; // where the next output sample is taken, in `buf`
    this.out = new Int16Array(CHUNK_SAMPLES);
    this.n = 0;
    this.sumSq = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    if (this.len + channel.length > this.buf.length) {
      const bigger = new Float32Array((this.len + channel.length) * 2);
      bigger.set(this.buf.subarray(0, this.len));
      this.buf = bigger;
    }
    this.buf.set(channel, this.len);
    this.len += channel.length;

    const { buf, kernel, taps, half } = this;
    let pos = this.pos;
    for (;;) {
      let i = Math.floor(pos);
      let phase = Math.round((pos - i) * PHASES);
      if (phase === PHASES) { i += 1; phase = 0; }
      if (i + half >= this.len) break; // the filter needs `half` samples after this moment
      let acc = 0;
      const k0 = i - half + 1;
      const row = phase * taps;
      for (let j = 0; j < taps; j++) acc += buf[k0 + j] * kernel[row + j];
      const s = Math.max(-1, Math.min(1, acc));
      this.sumSq += s * s;
      this.out[this.n++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      if (this.n === CHUNK_SAMPLES) {
        const level = Math.sqrt(this.sumSq / CHUNK_SAMPLES);
        const out = this.out.buffer;
        this.port.postMessage({ pcm: out, level }, [out]);
        this.out = new Int16Array(CHUNK_SAMPLES);
        this.n = 0;
        this.sumSq = 0;
      }
      pos += this.step;
    }
    // Drop input no later output can reach.
    const keepFrom = Math.floor(pos) - half + 1;
    if (keepFrom > 0) {
      buf.copyWithin(0, keepFrom, this.len);
      this.len -= keepFrom;
      pos -= keepFrom;
    }
    this.pos = pos;
    return true;
  }
}

registerProcessor("pcm-recorder", PcmRecorder);
