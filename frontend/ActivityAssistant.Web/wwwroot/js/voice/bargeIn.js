export const SENSITIVITIES = ["off", "low", "normal", "high"];
const TUNING = {
    high: { margin: 7, overRoom: 10, minDb: -52, trigger: 5 },
    normal: { margin: 10, overRoom: 13, minDb: -48, trigger: 8 },
    low: { margin: 14, overRoom: 16, minDb: -42, trigger: 12 },
};
const ROOM_WINDOW = 50; // 2 s of chunks
const COUPLING_WINDOW = 125; // 5 s of chunks
const COUPLING_PRIOR = -6; // dB: until learned, assume the echo is almost as loud as the reply
const COUPLING_MIN_SAMPLES = 12;
const AUDIBLE_REF_DB = -45; // reference louder than this teaches the coupling
const GRACE_CHUNKS = 6; // first 240 ms of sound: learn only (echo cancellers adapt)
const FALLBACK_ECHO_WINDOW = 150;
const toDb = (level) => Math.max(20 * Math.log10(Math.max(level, 1e-7)), -90);
function percentile(values, p) {
    const s = [...values].sort((a, b) => a - b);
    return s[Math.min(s.length - 1, Math.floor((p / 100) * s.length))];
}
export class BargeInDetector {
    sensitivity;
    room = [];
    coupling = [];
    fallbackEcho = [];
    score = 0;
    run = 0; // chunks since the current speech started
    playingChunks = 0;
    constructor(sensitivity = "normal") {
        this.sensitivity = sensitivity;
    }
    setSensitivity(s) {
        this.sensitivity = s;
        this.score = 0;
    }
    /** Chunks of held audio that belong to the user's speech (plus a little lead-in). */
    get onsetChunks() {
        return this.run + 4;
    }
    roomDb() {
        return this.room.length >= 10 ? percentile(this.room, 10) : -60;
    }
    /**
     * Feed one mic chunk. `refDb`: loudness of what is being played right now (Piper), or
     * null if unknown (browser voice). Returns true when the user should interrupt.
     */
    observe(level, mode, refDb = null) {
        const db = toDb(level);
        if (mode === "silent") {
            this.room.push(db);
            if (this.room.length > ROOM_WINDOW)
                this.room.shift();
            this.score = 0;
            this.run = 0;
            this.playingChunks = 0;
            this.fallbackEcho = [];
            return false;
        }
        if (this.sensitivity === "off")
            return false;
        const t = TUNING[this.sensitivity];
        const floor = Math.max(t.minDb, this.roomDb() + t.overRoom);
        let threshold = floor;
        let learn = null;
        if (mode === "playing") {
            this.playingChunks++;
            if (refDb !== null) {
                const c = this.coupling.length >= COUPLING_MIN_SAMPLES ? percentile(this.coupling, 80) : COUPLING_PRIOR;
                threshold = Math.max(floor, refDb + c + t.margin);
                if (refDb > AUDIBLE_REF_DB)
                    learn = () => {
                        this.coupling.push(db - refDb);
                        if (this.coupling.length > COUPLING_WINDOW)
                            this.coupling.shift();
                    };
            }
            else {
                const loud = this.fallbackEcho.length >= 10 ? percentile(this.fallbackEcho, 90) : db + 20;
                threshold = Math.max(floor, loud + t.margin * 0.6);
                learn = () => {
                    this.fallbackEcho.push(db);
                    if (this.fallbackEcho.length > FALLBACK_ECHO_WINDOW)
                        this.fallbackEcho.shift();
                };
            }
        }
        const speech = db > threshold;
        // Learn the echo only from chunks that are not the user talking ("double talk"):
        // otherwise the user's own voice would raise the bar they have to clear.
        if (learn && (!speech || this.playingChunks <= GRACE_CHUNKS))
            learn();
        if (mode === "playing" && this.playingChunks <= GRACE_CHUNKS)
            return false;
        if (speech) {
            this.score += 1;
            this.run += 1;
        }
        else {
            this.score = Math.max(0, this.score - 0.5);
            if (this.score === 0)
                this.run = 0;
            else
                this.run += 1;
        }
        if (this.score >= t.trigger) {
            this.score = 0;
            return true;
        }
        return false;
    }
}
