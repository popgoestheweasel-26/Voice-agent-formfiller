/** Microphone capture producing 16 kHz PCM16 chunks via an AudioWorklet. */
export interface MicHooks {
  /** The microphone went away (unplugged, taken by another app, permission revoked). */
  onEnded?: () => void;
  /** The system muted or unmuted the microphone track (it then delivers silence). */
  onMute?: (muted: boolean) => void;
}

export class MicCapture {
  private ctx: AudioContext | null = null;
  private stream: MediaStream | null = null;
  private node: AudioWorkletNode | null = null;
  private stopped = false;

  /** `hooks` are optional: without them the capture behaves exactly as before. */
  constructor(private onChunk: (pcm: ArrayBuffer, level: number) => void, private hooks?: MicHooks) {}

  async start(): Promise<void> {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    this.ctx = new AudioContext();
    await this.ctx.audioWorklet.addModule("/worklets/pcm-recorder.js");
    const source = this.ctx.createMediaStreamSource(this.stream);
    this.node = new AudioWorkletNode(this.ctx, "pcm-recorder");
    this.node.port.onmessage = (e: MessageEvent<{ pcm: ArrayBuffer; level: number }>) =>
      this.onChunk(e.data.pcm, e.data.level);
    source.connect(this.node);
    // The worklet has no output to hear; a muted connection keeps it processing everywhere.
    const mute = this.ctx.createGain();
    mute.gain.value = 0;
    this.node.connect(mute).connect(this.ctx.destination);
    if (this.hooks) this.watch(this.ctx, this.stream);
  }

  private watch(ctx: AudioContext, stream: MediaStream): void {
    const hooks = this.hooks!;
    for (const track of stream.getAudioTracks()) {
      track.addEventListener("ended", () => { if (!this.stopped) hooks.onEnded?.(); });
      track.addEventListener("mute", () => { if (!this.stopped) hooks.onMute?.(true); });
      track.addEventListener("unmute", () => { if (!this.stopped) hooks.onMute?.(false); });
    }
    // Phones suspend audio for a call or when another app plays sound; carry on afterwards.
    ctx.addEventListener("statechange", () => {
      if (!this.stopped && ctx.state !== "running" && ctx.state !== "closed") void ctx.resume().catch(() => undefined);
    });
  }

  async stop(): Promise<void> {
    this.stopped = true;
    this.node?.port.close();
    this.node?.disconnect();
    this.stream?.getTracks().forEach((t) => t.stop());
    await this.ctx?.close().catch(() => undefined);
    this.ctx = null;
    this.stream = null;
    this.node = null;
  }
}
