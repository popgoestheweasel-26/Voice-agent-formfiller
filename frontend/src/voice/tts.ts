/**
 * Spoken replies. Primary: Piper on the local backend (POST /api/tts -> WAV), a natural
 * offline voice. Fallback, shown in the panel: the browser's on-device voices
 * (voice.localService only, so reply text never leaves the computer). If neither is
 * available, replies are shown as text only.
 */
export type TtsEngine = "piper" | "browser" | "none";

type Listener = (engine: TtsEngine, reason: string) => void;

let audio: HTMLAudioElement | null = null;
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
    if (gen !== generation) return; // interrupted while synthesizing
    url = URL.createObjectURL(blob);
    const a = new Audio(url);
    audio = a;
    report("piper");
    const done = () => {
      if (url) URL.revokeObjectURL(url);
      if (audio === a) audio = null;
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

export function stopSpeaking(): void {
  generation++;
  fetching?.abort();
  fetching = null;
  if (audio) {
    audio.pause();
    audio = null;
  }
  if (typeof speechSynthesis !== "undefined") {
    utterance = null;
    speechSynthesis.cancel();
  }
}

// Voices load asynchronously in Chrome; touch the list early.
if (typeof speechSynthesis !== "undefined") speechSynthesis.getVoices();
