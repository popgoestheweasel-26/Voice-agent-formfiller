/** A short two-tone beep (Web Audio, no file needed). Resolves when it has finished. */
export function playBeep(): Promise<void> {
  const Ctx = window.AudioContext ?? (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
  if (!Ctx) return Promise.resolve();
  const ctx = new Ctx();
  const tone = (freq: number, at: number, dur: number) => {
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.frequency.value = freq;
    gain.gain.setValueAtTime(0.0001, ctx.currentTime + at);
    gain.gain.exponentialRampToValueAtTime(0.35, ctx.currentTime + at + 0.02);
    gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + at + dur);
    osc.connect(gain).connect(ctx.destination);
    osc.start(ctx.currentTime + at);
    osc.stop(ctx.currentTime + at + dur + 0.02);
  };
  tone(880, 0, 0.18);
  tone(660, 0.25, 0.18);
  tone(880, 0.5, 0.3);
  return new Promise((resolve) => setTimeout(() => { void ctx.close().catch(() => undefined); resolve(); }, 900));
}
