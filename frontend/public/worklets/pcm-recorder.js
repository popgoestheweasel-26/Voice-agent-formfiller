// AudioWorklet: converts microphone audio (context rate, usually 48 kHz) into
// 16 kHz mono 16-bit PCM in ~40 ms chunks, the format the backend's VAD and Whisper expect.
const TARGET_RATE = 16000;
const CHUNK_SAMPLES = 640; // 40 ms at 16 kHz

class PcmRecorder extends AudioWorkletProcessor {
  constructor() {
    super();
    this.step = sampleRate / TARGET_RATE;
    this.pos = 0; // position of the next output sample within the current input block
    this.out = new Int16Array(CHUNK_SAMPLES);
    this.n = 0;
    this.sumSq = 0;
  }

  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (!channel) return true;
    let pos = this.pos;
    while (pos < channel.length) {
      const i = Math.floor(pos);
      const frac = pos - i;
      const a = channel[i];
      const b = i + 1 < channel.length ? channel[i + 1] : a;
      const s = Math.max(-1, Math.min(1, a + (b - a) * frac));
      this.sumSq += s * s;
      this.out[this.n++] = s < 0 ? s * 0x8000 : s * 0x7fff;
      if (this.n === CHUNK_SAMPLES) {
        const level = Math.sqrt(this.sumSq / CHUNK_SAMPLES);
        const buf = this.out.buffer;
        this.port.postMessage({ pcm: buf, level }, [buf]);
        this.out = new Int16Array(CHUNK_SAMPLES);
        this.n = 0;
        this.sumSq = 0;
      }
      pos += this.step;
    }
    this.pos = pos - channel.length;
    return true;
  }
}

registerProcessor("pcm-recorder", PcmRecorder);
