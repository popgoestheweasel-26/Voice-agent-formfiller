/** Gapless playback of the assistant's 24 kHz PCM16 speech, with instant flush on barge-in. */
const RATE = 24000;

export class PcmPlayer {
  private ctx: AudioContext | null = null;
  private analyser: AnalyserNode | null = null;
  private nextTime = 0;
  private sources = new Set<AudioBufferSourceNode>();
  private levelBuf: Uint8Array<ArrayBuffer> | null = null;

  constructor(private onPlayingChange: (playing: boolean) => void) {}

  private ensure(): AudioContext {
    if (!this.ctx) {
      this.ctx = new AudioContext();
      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 256;
      this.analyser.connect(this.ctx.destination);
      this.levelBuf = new Uint8Array(new ArrayBuffer(this.analyser.fftSize));
    }
    if (this.ctx.state === "suspended") void this.ctx.resume();
    return this.ctx;
  }

  /** Call from a user gesture so the browser allows audio output. */
  unlock(): void {
    this.ensure();
  }

  play(data: ArrayBuffer): void {
    const ctx = this.ensure();
    const samples = new Int16Array(data, 0, Math.floor(data.byteLength / 2));
    if (!samples.length) return;
    const buffer = ctx.createBuffer(1, samples.length, RATE);
    const ch = buffer.getChannelData(0);
    for (let i = 0; i < samples.length; i++) ch[i] = samples[i] / 0x8000;
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(this.analyser!);
    const start = Math.max(this.nextTime, ctx.currentTime + 0.03);
    src.start(start);
    this.nextTime = start + buffer.duration;
    const wasIdle = this.sources.size === 0;
    this.sources.add(src);
    src.onended = () => {
      this.sources.delete(src);
      if (this.sources.size === 0) this.onPlayingChange(false);
    };
    if (wasIdle) this.onPlayingChange(true);
  }

  /** Stop immediately (the user interrupted the assistant). */
  flush(): void {
    for (const s of this.sources) {
      s.onended = null;
      try { s.stop(); } catch { /* already stopped */ }
    }
    const had = this.sources.size > 0;
    this.sources.clear();
    this.nextTime = 0;
    if (had) this.onPlayingChange(false);
  }

  get playing(): boolean {
    return this.sources.size > 0;
  }

  level(): number {
    if (!this.analyser || !this.levelBuf) return 0;
    this.analyser.getByteTimeDomainData(this.levelBuf);
    let sum = 0;
    for (const v of this.levelBuf) sum += ((v - 128) / 128) ** 2;
    return Math.sqrt(sum / this.levelBuf.length);
  }

  async close(): Promise<void> {
    this.flush();
    await this.ctx?.close().catch(() => undefined);
    this.ctx = null;
    this.analyser = null;
  }
}
