/**
 * Spoken replies. Primary: the natural offline voice of the local backend (Kokoro, or Piper;
 * POST /api/tts -> WAV), spoken sentence by sentence so the first one starts sooner. Fallback,
 * shown in the panel: the browser's on-device voices (voice.localService only, so reply text
 * never leaves the computer). If neither is available, replies are shown as text only.
 */
/** "piper" is the backend's own voice (Kokoro or Piper), kept as the name for compatibility. */
export type TtsEngine = "piper" | "browser" | "none";
const SERVER_VOICE = "Natural voice";

type Listener = (engine: TtsEngine, reason: string) => void;

let audio: HTMLAudioElement | null = null;
// Loudness of the reply piece being played (dB per ENVELOPE_STEP_S), used to tell the
// assistant's own voice in the microphone apart from the user talking over it.
let envelope: Float32Array | null = null;
const ENVELOPE_STEP_S = 0.02;
let utterance: SpeechSynthesisUtterance | null = null;
let fetching: AbortController | null = null;
let generation = 0;
let serverBroken: string | null = null; // reason the backend voice failed; reset by resetTts()
let preferServer = true;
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

/** Use the backend's voice (true) or only the browser voice (false, e.g. TTS_ENGINE=browser). */
export function configureTts(useServer: boolean): void {
  preferServer = useServer;
  serverBroken = null;
}

export function resetTts(): void {
  serverBroken = null;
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

/**
 * The pieces a reply is spoken in, one after another: the first sentence alone (so it starts
 * playing sooner; a long one is cut at its first colon or comma), then the rest in pieces of up
 * to `maxLen` characters, cut at sentence ends. A dot inside a number ("4.5") or before a
 * lower-case word does not end a sentence.
 */
export function speechChunks(text: string, maxLen = 220): string[] {
  const clean = text.replace(/\s+/g, " ").trim().slice(0, 1000);
  if (!clean) return [];
  const sentences = clean.split(/(?<=[.!?])\s+(?=["'(]?[A-Z0-9])/).filter(Boolean);
  const first = sentences[0];
  if (first.length > FIRST_PIECE_MAX) {
    const cut = first.slice(FIRST_PIECE_MIN, FIRST_PIECE_MAX).search(/[:;,] /);
    if (cut >= 0) {
      const at = FIRST_PIECE_MIN + cut + 1;
      sentences.splice(0, 1, first.slice(0, at), first.slice(at + 1));
    }
  }
  const out: string[] = [];
  for (const s of sentences) {
    const last = out.length - 1;
    if (out.length > 1 && out[last].length + 1 + s.length <= maxLen) out[last] += ` ${s}`;
    else out.push(s);
  }
  return out;
}

const FIRST_PIECE_MIN = 12;   // a long first sentence is cut at a colon or comma in this range
const FIRST_PIECE_MAX = 70;

type Piece = { blob: Blob; env: Float32Array | null };

/** What is being said, for playbackPosition(): characters and (once made) seconds of each piece. */
let plan: { chars: number[]; secs: (number | null)[]; current: number } | null = null;

function fetchPiece(text: string, signal: AbortSignal): Promise<Piece> {
  return fetch("/api/tts", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text }),
    signal,
  }).then(async (r) => {
    if (!r.ok) {
      let detail = `HTTP ${r.status}`;
      try { detail = (await r.json()).detail ?? detail; } catch { /* not JSON */ }
      throw new Error(detail);
    }
    const blob = await r.blob();
    const env = await blob.arrayBuffer().then(wavEnvelope).catch(() => null);
    return { blob, env };
  });
}

/** Plays one piece; resolves when it ends (or is stopped), rejects if it cannot be played. */
function playPiece(piece: Piece, signal: AbortSignal, onPlay: () => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(piece.blob);
    const a = new Audio(url);
    audio = a;
    envelope = piece.env;
    const finish = (error?: unknown) => {
      URL.revokeObjectURL(url);
      if (audio === a) { audio = null; envelope = null; }
      signal.removeEventListener("abort", stopped);
      if (error) reject(error); else resolve();
    };
    const stopped = () => { a.pause(); finish(); };            // interrupted: silence it now
    signal.addEventListener("abort", stopped);
    a.onplay = onPlay;
    a.onended = () => finish();
    a.onerror = () => finish(new Error("the audio could not be played"));
    a.play().catch((e) => finish(e));
  });
}

async function speakWithServer(text: string, gen: number, onStart: () => void, onEnd: () => void): Promise<void> {
  const pieces = speechChunks(text);
  if (!pieces.length) { onEnd(); return; }
  const ctrl = new AbortController();
  fetching = ctrl;
  plan = { chars: pieces.map((p) => p.length), secs: pieces.map(() => null), current: 0 };
  let started = false;
  const once = () => { if (!started) { started = true; onStart(); } };
  let next = fetchPiece(pieces[0], ctrl.signal);
  for (let i = 0; i < pieces.length; i++) {
    let piece: Piece;
    try {
      piece = await next;
      if (gen !== generation) return;                // interrupted while it was being made
      if (plan) { plan.current = i; plan.secs[i] = piece.env ? piece.env.length * ENVELOPE_STEP_S : null; }
      if (i + 1 < pieces.length) {                     // made while this piece plays
        next = fetchPiece(pieces[i + 1], ctrl.signal);
        next.catch(() => undefined);
      }
      report("piper");
      await playPiece(piece, ctrl.signal, once);
    } catch (e) {
      if (gen !== generation || (e instanceof DOMException && e.name === "AbortError")) return;
      serverBroken = e instanceof Error ? e.message : String(e);
      if (fetching === ctrl) fetching = null;
      plan = null;
      speakWithBrowser(pieces.slice(i).join(" "), gen, once, onEnd, `${SERVER_VOICE} unavailable: ${serverBroken}`);
      return;
    }
    if (gen !== generation) return;
  }
  if (fetching === ctrl) fetching = null;
  plan = null;
  onEnd();
}

/** Speak `text`, interrupting anything already playing. */
export function speak(text: string, onStart: () => void, onEnd: () => void): void {
  stopSpeaking();
  const gen = ++generation;
  if (preferServer && !serverBroken) {
    void speakWithServer(text, gen, onStart, onEnd);
  } else {
    speakWithBrowser(text, gen, onStart, onEnd, serverBroken ? `${SERVER_VOICE} unavailable: ${serverBroken}` : "");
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

/**
 * Where the reply is (seconds played, total), across all its pieces, or null (browser voice /
 * nothing playing). Pieces not made yet are estimated from their length.
 */
export function playbackPosition(): { played_s: number; total_s: number } | null {
  if (!audio || !envelope) return null;
  const own = Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : envelope.length * ENVELOPE_STEP_S;
  if (!plan) return { played_s: audio.currentTime, total_s: own };
  const p = plan;
  let knownSecs = 0, knownChars = 0;
  p.secs.forEach((s, i) => { if (s !== null) { knownSecs += s; knownChars += p.chars[i]; } });
  const perChar = knownChars ? knownSecs / knownChars : 0.065;
  const secs = p.secs.map((s, i) => (i === p.current ? own : s ?? p.chars[i] * perChar));
  const before = secs.slice(0, p.current).reduce((a, b) => a + b, 0);
  return { played_s: before + audio.currentTime, total_s: secs.reduce((a, b) => a + b, 0) };
}

export function stopSpeaking(): void {
  generation++;
  fetching?.abort();
  fetching = null;
  plan = null;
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
