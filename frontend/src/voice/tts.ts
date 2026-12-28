/**
 * Spoken replies. Primary: Piper on the local backend (POST /api/tts -> WAV), a natural
 * offline voice. Fallback, shown in the panel: the browser's on-device voices
 * (voice.localService only, so reply text never leaves the computer). If neither is
 * available, replies are shown as text only.
 */
export type TtsEngine = "piper" | "browser" | "none";

type Listener = (engine: TtsEngine, reason: string) => void;

let audio: HTMLAudioElement | null = null;
// Loudness of the Piper reply being played (dB per ENVELOPE_STEP_S), used to tell the
// assistant's own voice in the microphone apart from the user talking over it.
let envelope: Float32Array | null = null;
const ENVELOPE_STEP_S = 0.02;
let utterance: SpeechSynthesisUtterance | null = null;
let fetching: AbortController | null = null;
let generation = 0;
let piperBroken: string | null = null; // reason Piper failed; reset by resetTts()
let preferPiper = true;
let listener: Listener | null = null;
let lastEngine: TtsEngine = "piper";

function report(engine: TtsEngine, reason = ""): void {
  lastEngine = engine;
  listener?.(engine, reason);
}

export function onTtsEngine(fn: Listener | null): void {
  listener = fn;
}

export function currentTtsEngine(): TtsEngine {
  return lastEngine;
}

/** Use Piper (true) or only the browser voice (false, e.g. TTS_ENGINE=browser on the server). */
export function configureTts(usePiper: boolean): void {
  preferPiper = usePiper;
  piperBroken = null;
}

export function resetTts(): void {
  piperBroken = null;
}

function pickLocalVoice(): SpeechSynthesisVoice | null {
  if (typeof speechSynthesis === "undefined") return null;
  const voices = speechSynthesis.getVoices().filter((v) => v.localService);
  return voices.find((v) => /^en(-|_)?(GB|US|IN)?/i.test(v.lang) && v.default) ??
    voices.find((v) => /^en/i.test(v.lang)) ?? voices[0] ?? null;
}

function speakWithBrowser(text: string, gen: number, onStart: () => void, onEnd: () => void, reason: string): void {
  const voice = pickLocalVoice();
  if (!voice) {
    report("none", reason || "No on-device voice is installed.");
    onEnd();
    return;
  }
  report("browser", reason);
  const u = new SpeechSynthesisUtterance(text);
  u.voice = voice;
  u.lang = voice.lang;
  u.rate = 1.05;
  u.onstart = onStart;
  u.onend = u.onerror = () => {
    if (utterance === u) utterance = null;
    if (gen === generation) onEnd();
  };
  utterance = u;
  speechSynthesis.speak(u);
}

async function speakWithPiper(text: string, gen: number, onStart: () => void, onEnd: () => void): Promise<void> {
  fetching = new AbortController();
  let url: string | null = null;
  try {
    const r = await fetch("/api/tts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: text.slice(0, 1000) }),
      signal: fetching.signal,
    });
    if (!r.ok) {
      let detail = `HTTP ${r.status}`;
      try { detail = (await r.json()).detail ?? detail; } catch { /* not JSON */ }
      throw new Error(detail);
    }
    const blob = await r.blob();
    const env = await blob.arrayBuffer().then(wavEnvelope).catch(() => null);
    if (gen !== generation) return; // interrupted while synthesizing
    url = URL.createObjectURL(blob);
    const a = new Audio(url);
    audio = a;
    envelope = env;
    report("piper");
    const done = () => {
      if (url) URL.revokeObjectURL(url);
      if (audio === a) { audio = null; envelope = null; }
      if (gen === generation) onEnd();
    };
    a.onplay = onStart;
    a.onended = done;
    a.onerror = done;
    await a.play();
  } catch (e) {
    if (url) URL.revokeObjectURL(url);
    if (gen !== generation || (e instanceof DOMException && e.name === "AbortError")) return;
    piperBroken = e instanceof Error ? e.message : String(e);
    speakWithBrowser(text, gen, onStart, onEnd, `Piper unavailable: ${piperBroken}`);
  } finally {
    fetching = null;
  }
}

/** Speak `text`, interrupting anything already playing. */
export function speak(text: string, onStart: () => void, onEnd: () => void): void {
  stopSpeaking();
  const gen = ++generation;
  if (preferPiper && !piperBroken) {
    void speakWithPiper(text, gen, onStart, onEnd);
  } else {
    speakWithBrowser(text, gen, onStart, onEnd, piperBroken ? `Piper unavailable: ${piperBroken}` : "");
  }
}

/**
 * Loudness envelope of a PCM16 WAV file, in dBFS per 20 ms (mixed to mono). Null if the
 * bytes are not a PCM16 WAV.
 */
export function wavEnvelope(buf: ArrayBuffer, stepS = ENVELOPE_STEP_S): Float32Array | null {
  const v = new DataView(buf);
  const tag = (o: number) => String.fromCharCode(v.getUint8(o), v.getUint8(o + 1), v.getUint8(o + 2), v.getUint8(o + 3));
  if (buf.byteLength < 44 || tag(0) !== "RIFF" || tag(8) !== "WAVE") return null;
  let rate = 0, channels = 1, bits = 0, off = 12;
  while (off + 8 <= buf.byteLength) {
    const id = tag(off), size = v.getUint32(off + 4, true), body = off + 8;
    if (id === "fmt ") {
      channels = v.getUint16(body + 2, true);
      rate = v.getUint32(body + 4, true);
      bits = v.getUint16(body + 14, true);
    } else if (id === "data") {
      if (bits !== 16 || !rate) return null;
      const frames = Math.floor(Math.min(size, buf.byteLength - body) / (2 * channels));
      const step = Math.max(1, Math.round(rate * stepS));
      const out = new Float32Array(Math.ceil(frames / step));
      for (let k = 0; k < out.length; k++) {
        let sum = 0, n = 0;
        for (let f = k * step; f < Math.min(frames, (k + 1) * step); f++) {
          for (let c = 0; c < channels; c++) {
            const x = v.getInt16(body + 2 * (f * channels + c), true) / 32768;
            sum += x * x;
            n++;
          }
        }
        out[k] = Math.max(-90, 10 * Math.log10(sum / Math.max(n, 1) + 1e-12));
      }
      return out;
    }
    off = body + size + (size % 2);
  }
  return null;
}

/**
 * How loud the reply is right now: the loudest point of the last `windowS` seconds of
 * playback (covers speaker delay and room echo). Null when unknown (browser voice).
 */
export function playbackReferenceDb(windowS = 0.4): number | null {
  if (!audio || !envelope) return null;
  const t = audio.currentTime;
  const i1 = Math.min(envelope.length - 1, Math.floor(t / ENVELOPE_STEP_S));
  const i0 = Math.max(0, Math.floor((t - windowS) / ENVELOPE_STEP_S));
  let max = -90;
  for (let i = i0; i <= i1; i++) max = Math.max(max, envelope[i]);
  return max;
}

/** Where the Piper reply is (seconds played, total), or null (browser voice / nothing). */
export function playbackPosition(): { played_s: number; total_s: number } | null {
  if (!audio || !envelope) return null;
  const total = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : envelope.length * ENVELOPE_STEP_S;
  return { played_s: audio.currentTime, total_s: total };
}

export function stopSpeaking(): void {
  generation++;
  fetching?.abort();
  fetching = null;
  if (audio) {
    audio.pause();
    audio = null;
  }
  envelope = null;
  if (typeof speechSynthesis !== "undefined") {
    utterance = null;
    speechSynthesis.cancel();
  }
}

// Voices load asynchronously in Chrome; touch the list early.
if (typeof speechSynthesis !== "undefined") speechSynthesis.getVoices();
