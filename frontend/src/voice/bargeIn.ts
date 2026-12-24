/**
 * Decides when the user starts talking over the assistant, so its reply stops at once.
 *
 * Mic level arrives every 40 ms as RMS (0..1). A chunk counts as user speech when it is
 *  - louder than an absolute minimum (-45 dBFS),
 *  - 15 dB above the room's quiet level (learned while the assistant is silent), and
 *  - 10 dB above the assistant's own voice leaking back into the mic (echo): the median
 *    level during playback. Echo cancellation removes most of it; this guards the rest.
 *    A short burst of user speech barely moves a median over several seconds.
 * Speech chunks add to a counter and quiet chunks drain it slowly, so the short gaps
 * between syllables do not reset it. ~240 ms of speech interrupts.
 */
const MIN_DB = -45;
const OVER_ROOM_DB = 15;
const OVER_ECHO_DB = 10;
const ROOM_WINDOW = 50; // 2 s of chunks
const TRIGGER = 6;
const GRACE_CHUNKS = 8; // first 320 ms of playback: only learn the echo level

const toDb = (level: number) => 20 * Math.log10(Math.max(level, 1e-7));

function percentile(values: number[], p: number): number {
  const s = [...values].sort((a, b) => a - b);
  return s[Math.min(s.length - 1, Math.floor((p / 100) * s.length))];
}

export class BargeInDetector {
  private room: number[] = [];
  private echo: number[] = [];
  private score = 0;
  private playbackChunks = 0;

  /** Feed one mic chunk. Returns true when the user should interrupt the assistant. */
  observe(level: number, assistantSpeaking: boolean): boolean {
    const db = Math.max(toDb(level), -70);
    if (!assistantSpeaking) {
      this.room.push(db);
      if (this.room.length > ROOM_WINDOW) this.room.shift();
      this.echo = [];
      this.score = 0;
      this.playbackChunks = 0;
      return false;
    }
    this.playbackChunks++;
    const roomDb = this.room.length >= 10 ? percentile(this.room, 10) : -60;
    this.echo.push(db);
    if (this.echo.length > 150) this.echo.shift(); // last 6 s of playback
    if (this.playbackChunks <= GRACE_CHUNKS) return false;
    const echoDb = percentile(this.echo, 50);
    const threshold = Math.max(MIN_DB, roomDb + OVER_ROOM_DB, echoDb + OVER_ECHO_DB);
    const speech = db > threshold;
    this.score = speech ? this.score + 1 : Math.max(0, this.score - 0.5);
    if (this.score >= TRIGGER) {
      this.score = 0;
      return true;
    }
    return false;
  }
}
