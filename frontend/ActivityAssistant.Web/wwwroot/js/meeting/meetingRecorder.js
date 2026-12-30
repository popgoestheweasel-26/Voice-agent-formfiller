/**
 * Meeting recorder client: streams 16 kHz PCM to /ws/meeting (protocol in
 * backend/app/meetings/recorder.py) and shows the live transcript.
 *
 * - Reminders come from the server every 15 minutes (MEETING_REMINDER_MINUTES): a beep and a
 *   banner with "Continue recording" / "End meeting & summarise". Recording never pauses for
 *   it, and nothing happens if nobody answers.
 * - A dropped connection reconnects by itself. The last few minutes of audio are kept here and
 *   the server says how much it received, so exactly the missing audio is sent: nothing is
 *   lost or transcribed twice. After a page reload the recording can be resumed (the audio in
 *   between is recorded as silence, so the times stay right).
 *
 * Separate from the Activity form assistant; starting a meeting stops the form assistant so
 * only one of them uses the microphone.
 */
import { create } from "../core/store.js";
import { MicCapture } from "../audio/micCapture.js";
import { stopSession, useVoice } from "../voice/voiceSession.js";
import { getMeeting } from "./api.js";
import { playBeep } from "./beep.js";
export const useMeeting = create(() => ({
    status: "idle",
    meetingId: null,
    title: "",
    startedAt: null,
    recordedS: 0,
    reminderS: 900,
    maxS: 8 * 3600,
    resumeS: 180,
    keepAudio: true,
    segments: [],
    pending: 0,
    reminder: null,
    micLevel: 0,
    mic: "unknown",
    notice: null,
    micWarning: null,
    error: null,
    models: null,
    lastEndedId: null,
    resumable: null,
}));
const BYTES_PER_SECOND = 32000;
const RING_BYTES = 3 * 60 * BYTES_PER_SECOND; // audio kept for a reconnect: 3 minutes
const STORAGE_KEY = "meeting.live";
let ws = null;
let mic = null;
let wakeLock = null;
let key = "";
let nonce = "";
/** Audio captured since the start, by absolute byte offset; the last RING_BYTES are kept. */
let ring = [];
let ringBytes = 0;
let captured = 0;
let lastClockUpdate = 0;
let reconnectTimer = null;
let reconnectSince = 0;
let reconnectDelay = 1000;
let stopWhenResumed = false;
/** While the microphone is gone, silence is recorded in its place so the times stay right. */
let fillTimer = null;
let micRetryTimer = null;
let zeroSince = 0;
const CHUNK_BYTES = 1280; // 40 ms, like the worklet
const SILENT_WARNING_MS = 5000; // exact digital silence this long: the microphone is not delivering sound
const MIC_SILENT = "No sound is coming from the microphone. Check that it is not muted, unplugged or used by another app.";
const MIC_MUTED = "The microphone was muted by the system. Recording continues as silence until it is back.";
const MIC_LOST = "The microphone was disconnected. Reconnecting it… (silence is recorded meanwhile)";
function send(msg) {
    if (ws?.readyState === WebSocket.OPEN)
        ws.send(JSON.stringify(msg));
}
function remember(id, k = "", title = "") {
    try {
        if (id)
            sessionStorage.setItem(STORAGE_KEY, JSON.stringify({ id, key: k, title }));
        else
            sessionStorage.removeItem(STORAGE_KEY);
    }
    catch { /* storage blocked: resuming after a reload is not offered */ }
}
function remembered() {
    try {
        const v = JSON.parse(sessionStorage.getItem(STORAGE_KEY) ?? "null");
        return v && typeof v.id === "string" && typeof v.key === "string" ? { id: v.id, key: v.key, title: String(v.title ?? "") } : null;
    }
    catch {
        return null;
    }
}
async function keepAwake() {
    try {
        wakeLock = (await navigator.wakeLock?.request("screen")) ?? null;
        wakeLock?.addEventListener("release", () => { wakeLock = null; });
    }
    catch {
        wakeLock = null; // not supported or not allowed: the recording still works while the screen is on
    }
}
function stopFill() {
    if (fillTimer)
        clearInterval(fillTimer);
    fillTimer = null;
}
async function teardown() {
    if (reconnectTimer)
        clearTimeout(reconnectTimer);
    reconnectTimer = null;
    if (micRetryTimer)
        clearTimeout(micRetryTimer);
    micRetryTimer = null;
    stopFill();
    zeroSince = 0;
    const socket = ws;
    ws = null;
    if (socket && socket.readyState <= WebSocket.OPEN)
        socket.close();
    await mic?.stop();
    mic = null;
    await wakeLock?.release().catch(() => undefined);
    wakeLock = null;
    ring = [];
    ringBytes = 0;
    stopWhenResumed = false;
    useMeeting.setState({ micLevel: 0, reminder: null, micWarning: null });
}
function keep(data) {
    ring.push({ offset: captured, data });
    captured += data.byteLength;
    ringBytes += data.byteLength;
    while (ring.length > 1 && ringBytes - ring[0].data.byteLength >= RING_BYTES) {
        ringBytes -= ring[0].data.byteLength;
        ring.shift();
    }
}
function onMicChunk(pcm, level) {
    const s = useMeeting.getState();
    if (s.status !== "recording" && s.status !== "reconnecting" && s.status !== "ending")
        return;
    keep(pcm);
    if (s.status === "recording" && ws?.readyState === WebSocket.OPEN)
        ws.send(pcm);
    const now = performance.now();
    if (!fillTimer)
        watchSilence(level, now);
    if (now - lastClockUpdate > 250) {
        lastClockUpdate = now;
        useMeeting.setState({ micLevel: level });
    }
}
/** Exact zeros for seconds on end are not a quiet room: the track is muted or dead. */
function watchSilence(level, now) {
    const warning = useMeeting.getState().micWarning;
    if (level > 0) {
        zeroSince = 0;
        if (warning === MIC_SILENT || warning === MIC_MUTED)
            useMeeting.setState({ micWarning: null });
        return;
    }
    zeroSince = zeroSince || now;
    if (now - zeroSince >= SILENT_WARNING_MS && !warning)
        useMeeting.setState({ micWarning: MIC_SILENT });
}
function onMicLost() {
    const old = mic;
    mic = null;
    void old?.stop();
    useMeeting.setState({ micWarning: MIC_LOST, micLevel: 0 });
    // Keep the stream going with silence: the server, the clock and a reconnect all stay in step.
    if (!fillTimer)
        fillTimer = setInterval(() => onMicChunk(new ArrayBuffer(CHUNK_BYTES), 0), 40);
    const retry = async (left) => {
        micRetryTimer = null;
        if (!isRecording() || mic)
            return;
        const capture = new MicCapture(onMicChunk, micHooks);
        try {
            await capture.start();
            if (!isRecording()) {
                await capture.stop();
                return;
            }
            stopFill();
            mic = capture;
            zeroSince = 0;
            useMeeting.setState({ micWarning: null, notice: "The microphone is back. Recording continues." });
        }
        catch {
            await capture.stop();
            if (left > 0)
                micRetryTimer = setTimeout(() => void retry(left - 1), 2000);
            else
                useMeeting.setState({ micWarning: "The microphone could not be reconnected. Silence is being recorded: plug it back in and press Retry, or end the meeting." });
        }
    };
    micRetryTimer = setTimeout(() => void retry(15), 1000);
}
const micHooks = {
    onEnded: onMicLost,
    onMute: (muted) => {
        const w = useMeeting.getState().micWarning;
        if (muted && !w)
            useMeeting.setState({ micWarning: MIC_MUTED });
        if (!muted && w === MIC_MUTED)
            useMeeting.setState({ micWarning: null });
    },
};
/** "Retry" after the microphone could not be reconnected by itself. */
export function retryMicrophone() {
    if (!isRecording() || mic)
        return;
    if (micRetryTimer)
        clearTimeout(micRetryTimer);
    onMicLost();
}
/** After a resume: send the audio the server has not received, from the kept audio. */
function resend(received) {
    const start = ring.length ? ring[0].offset : captured;
    const from = Math.max(received, start);
    if (from > received)
        send({ type: "gap", bytes: from - received });
    for (const c of ring) {
        const end = c.offset + c.data.byteLength;
        if (end <= from)
            continue;
        ws?.send(c.offset >= from ? c.data : c.data.slice(from - c.offset));
    }
}
function micErrorMessage(e) {
    const name = e instanceof DOMException ? e.name : "";
    if (name === "NotAllowedError" || name === "SecurityError")
        return "Microphone access was blocked. Allow it for this site, then start again.";
    if (name === "NotFoundError" || name === "OverconstrainedError")
        return "No microphone was found. Connect one, then start again.";
    if (name === "NotReadableError")
        return "The microphone is in use by another app. Close that app, then start again.";
    return `The microphone could not start: ${e instanceof Error ? e.message : String(e)}.`;
}
function setTitleFlag(on) {
    const base = document.title.replace(/^⏰ /, "");
    document.title = on ? `⏰ ${base}` : base;
}
/** Exported for tests. */
export function handleMeetingMessage(msg) {
    switch (msg.type) {
        case "started": {
            const speech = (msg.speech ?? {});
            const llm = (msg.llm ?? {});
            key = String(msg.key ?? "");
            useMeeting.setState({
                status: "recording",
                meetingId: String(msg.id),
                startedAt: Date.now() - Number(msg.elapsed_s ?? 0) * 1000,
                reminderS: Number(msg.reminder_s ?? 900),
                maxS: Number(msg.max_s ?? 8 * 3600),
                resumeS: Number(msg.resume_s ?? 180),
                keepAudio: msg.keep_audio !== false,
                models: { speech: speech.model ?? "", llm: llm.model ?? "", llmOk: llm.ok !== false },
                resumable: null,
            });
            remember(String(msg.id), key, useMeeting.getState().title);
            break;
        }
        case "resumed": {
            const r = msg.reminder;
            useMeeting.setState({
                status: "recording",
                startedAt: Date.now() - Number(msg.elapsed_s ?? 0) * 1000,
                reminder: r ? { n: r.n, message: r.message, stopsInS: null } : useMeeting.getState().reminder,
                notice: null,
                resumable: null,
            });
            resend(Number(msg.received_bytes ?? 0));
            reconnectDelay = 1000;
            if (stopWhenResumed) {
                stopWhenResumed = false;
                send({ type: "stop" });
                useMeeting.setState({ status: "ending" });
            }
            break;
        }
        case "segment":
            useMeeting.setState((s) => (s.segments.some((g) => g.idx === Number(msg.idx)) ? s : {
                segments: mergeSegments(s.segments, [{ idx: Number(msg.idx), start_s: Number(msg.start_s), end_s: Number(msg.end_s), text: String(msg.text) }]),
            }));
            break;
        case "progress":
            useMeeting.setState({ pending: Number(msg.pending ?? 0), recordedS: Number(msg.recorded_s ?? 0) });
            break;
        case "reminder": {
            const stops = msg.stops_in_s == null ? null : Number(msg.stops_in_s);
            useMeeting.setState({ reminder: { n: Number(msg.n), message: String(msg.message), stopsInS: stops } });
            setTitleFlag(true);
            void playBeep(); // a beep only: nothing is spoken, so nothing extra ends up in the transcript
            break;
        }
        case "continued":
            setTitleFlag(false);
            useMeeting.setState({
                reminder: null,
                notice: msg.by === "voice" ? "Heard “continue recording”. Recording continues." : null,
            });
            break;
        case "ended":
            setTitleFlag(false);
            remember(null);
            useMeeting.setState({ status: "idle", lastEndedId: String(msg.id), notice: null, reminder: null, startedAt: null });
            void teardown();
            break;
        case "error":
            if (msg.recoverable === false) {
                const id = useMeeting.getState().meetingId;
                const ended = msg.code === "not_live" || msg.code === "replaced";
                if (ended)
                    remember(null);
                setTitleFlag(false);
                useMeeting.setState(ended
                    ? { status: "idle", lastEndedId: id, notice: String(msg.message), resumable: null, startedAt: null }
                    : { status: "error", error: String(msg.message) });
                void teardown();
            }
            else {
                useMeeting.setState({ notice: String(msg.message) });
            }
            break;
    }
}
function open(first, onFirstReply) {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${proto}://${location.host}/ws/meeting`);
    socket.binaryType = "arraybuffer";
    ws = socket;
    let answered = false;
    socket.onopen = () => socket.send(JSON.stringify(first));
    socket.onmessage = (e) => {
        if (typeof e.data !== "string")
            return;
        let msg;
        try {
            msg = JSON.parse(e.data);
        }
        catch {
            return;
        }
        handleMeetingMessage(msg);
        if (!answered && (msg.type === "started" || msg.type === "resumed")) {
            answered = true;
            onFirstReply(true);
        }
        if (!answered && msg.type === "error" && msg.recoverable === false) {
            answered = true;
            onFirstReply(false, String(msg.message));
        }
    };
    socket.onerror = () => { if (!answered) {
        answered = true;
        onFirstReply(false, "Could not reach the backend. Is it running on port 8000?");
    } };
    socket.onclose = () => {
        if (ws !== socket)
            return;
        ws = null;
        if (!answered) {
            answered = true;
            onFirstReply(false, "Could not reach the backend.");
            return;
        }
        const s = useMeeting.getState();
        if (s.status === "recording" || s.status === "ending" || s.status === "reconnecting") {
            if (s.status === "ending")
                stopWhenResumed = true;
            useMeeting.setState({ status: "reconnecting", notice: "Connection lost. Reconnecting… the microphone keeps recording." });
            reconnectSince = reconnectSince || Date.now();
            scheduleReconnect();
        }
    };
    return socket;
}
function scheduleReconnect() {
    if (reconnectTimer)
        return;
    const s = useMeeting.getState();
    if (Date.now() - reconnectSince > s.resumeS * 1000) {
        // The server has ended the meeting by now and is writing the summary.
        remember(null);
        useMeeting.setState({ status: "idle", lastEndedId: s.meetingId, startedAt: null,
            notice: "The connection could not be restored. Everything the server received is saved and will be summarised." });
        void teardown();
        return;
    }
    reconnectTimer = setTimeout(() => {
        reconnectTimer = null;
        const id = useMeeting.getState().meetingId;
        if (!id || useMeeting.getState().status !== "reconnecting")
            return;
        open({ type: "resume", id, key }, (ok) => {
            if (ok)
                reconnectSince = 0;
        });
        reconnectDelay = Math.min(reconnectDelay * 2, 5000);
        // If this attempt fails, onclose schedules the next one.
    }, reconnectDelay);
}
function connect(first) {
    return new Promise((resolve, reject) => {
        open(first, (ok, message) => (ok ? resolve() : reject(new Error(message))));
    });
}
async function startMic() {
    const capture = new MicCapture(onMicChunk, micHooks);
    try {
        await capture.start();
        mic = capture;
        useMeeting.setState({ mic: "granted" });
        void keepAwake();
        return true;
    }
    catch (e) {
        await capture.stop();
        useMeeting.setState({ mic: e instanceof DOMException && e.name === "NotAllowedError" ? "denied" : useMeeting.getState().mic });
        send({ type: "stop" });
        useMeeting.setState({ status: "error", error: micErrorMessage(e) });
        await teardown();
        return false;
    }
}
export async function startMeeting(title) {
    const s = useMeeting.getState();
    if (s.status !== "idle" && s.status !== "error")
        return;
    const voice = useVoice.getState().status;
    if (voice === "ready" || voice === "connecting")
        await stopSession(); // one microphone user at a time
    captured = 0;
    ring = [];
    ringBytes = 0;
    reconnectSince = 0;
    nonce = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
    useMeeting.setState({
        status: "connecting", title: title.trim(), segments: [], recordedS: 0, pending: 0, reminder: null,
        notice: null, micWarning: null, error: null, meetingId: null, lastEndedId: null, startedAt: null, resumable: null,
    });
    try {
        await connect({ type: "hello", title: title.trim(), nonce });
    }
    catch (e) {
        useMeeting.setState({ status: "error", error: e instanceof Error ? e.message : String(e) });
        await teardown();
        return;
    }
    await startMic();
}
/** Carry on a recording that was going on when the page was reloaded. */
export async function resumeAfterReload(andStop = false) {
    const r = useMeeting.getState().resumable;
    if (!r || useMeeting.getState().status !== "idle")
        return;
    key = r.key;
    captured = 0;
    ring = [];
    ringBytes = 0;
    useMeeting.setState({ status: "connecting", meetingId: r.id, title: r.title, segments: [], notice: null, error: null });
    let received = 0;
    let elapsed = 0;
    try {
        await new Promise((resolve, reject) => {
            const socket = open({ type: "resume", id: r.id, key: r.key }, (ok, message) => (ok ? resolve() : reject(new Error(message))));
            const prev = socket.onmessage;
            socket.onmessage = (e) => {
                if (typeof e.data === "string") {
                    try {
                        const m = JSON.parse(e.data);
                        if (m.type === "resumed") {
                            received = Number(m.received_bytes ?? 0);
                            elapsed = Number(m.elapsed_s ?? 0);
                        }
                    }
                    catch { /* handled below */ }
                }
                prev?.call(socket, e);
            };
        });
    }
    catch (e) {
        if (useMeeting.getState().status === "connecting") {
            useMeeting.setState({ status: "idle", resumable: null, notice: e instanceof Error ? e.message : String(e) });
        }
        remember(null);
        return;
    }
    // Show the lines saved before the reload (new ones keep arriving over the socket).
    void restoreTranscript(r.id);
    // The minutes while the page was reloading are recorded as silence: the times stay right.
    const lost = Math.max(0, Math.round(elapsed * BYTES_PER_SECOND) - received);
    const gap = lost - (lost % 2);
    if (gap > 0)
        send({ type: "gap", bytes: gap });
    captured = received + gap;
    if (andStop) {
        send({ type: "stop" });
        useMeeting.setState({ status: "ending" });
        return;
    }
    await startMic();
}
function mergeSegments(a, b) {
    const byIdx = new Map();
    for (const g of [...a, ...b])
        byIdx.set(g.idx, g);
    return [...byIdx.values()].sort((x, y) => x.start_s - y.start_s).slice(-500);
}
async function restoreTranscript(id) {
    try {
        const m = await getMeeting(id);
        if (useMeeting.getState().meetingId !== id)
            return;
        useMeeting.setState((s) => ({ segments: mergeSegments(m.segments ?? [], s.segments) }));
    }
    catch {
        /* only the display: the transcript is safe on the server and shown when the meeting ends */
    }
}
export function discardResumable() {
    remember(null);
    useMeeting.setState({ resumable: null });
}
export function continueMeeting() {
    send({ type: "continue" });
    setTitleFlag(false);
    useMeeting.setState({ reminder: null });
}
export function endMeeting() {
    const s = useMeeting.getState().status;
    if (s === "recording") {
        useMeeting.setState({ status: "ending", reminder: null });
        send({ type: "stop" });
    }
    else if (s === "reconnecting") {
        stopWhenResumed = true;
        useMeeting.setState({ reminder: null, notice: "Ending the meeting as soon as the connection is back…" });
    }
}
export function dismissNotice() {
    const s = useMeeting.getState();
    useMeeting.setState({ notice: null, error: null, status: s.status === "error" ? "idle" : s.status });
}
export function isRecording(s = useMeeting.getState()) {
    return s.status === "connecting" || s.status === "recording" || s.status === "reconnecting" || s.status === "ending";
}
/** Microphone permission, where the browser can tell without asking. */
export async function checkMicPermission() {
    try {
        const p = await navigator.permissions?.query({ name: "microphone" });
        if (!p)
            return;
        useMeeting.setState({ mic: p.state });
        p.onchange = () => useMeeting.setState({ mic: p.state });
    }
    catch {
        /* not supported (e.g. Firefox): shown as "will ask" */
    }
}
/** Seconds since the meeting started (0 when no meeting is running). */
export function elapsedSeconds(now = Date.now()) {
    const startedAt = useMeeting.getState().startedAt;
    return startedAt ? Math.max(0, (now - startedAt) / 1000) : 0;
}
/** Calls `onTick(seconds)` every second while a meeting runs (and once at each start and end).
 *  Returns a function that stops it. Replaces the screen's own one-second timer. */
export function onElapsed(onTick) {
    let timer = null;
    const update = (startedAt) => {
        if (timer) { clearInterval(timer); timer = null; }
        onTick(elapsedSeconds());
        if (startedAt) timer = setInterval(() => onTick(elapsedSeconds()), 1000);
    };
    let last = useMeeting.getState().startedAt;
    update(last);
    const unsub = useMeeting.subscribe((s) => { if (s.startedAt !== last) { last = s.startedAt; update(last); } });
    return () => { unsub(); if (timer) clearInterval(timer); };
}
if (typeof window !== "undefined") {
    useMeeting.setState({ resumable: remembered() });
    // Closing the tab mid-meeting asks first (the server keeps what was recorded either way).
    window.addEventListener("beforeunload", (e) => {
        if (isRecording())
            e.preventDefault();
    });
    document.addEventListener("visibilitychange", () => {
        if (document.visibilityState === "visible" && useMeeting.getState().status === "recording" && !wakeLock)
            void keepAwake();
    });
}
/** Test hooks. */
export function __setMeetingSocketForTests(fake) {
    ws = fake;
    captured = 0;
    ring = [];
    ringBytes = 0;
}
export const __meetingMicChunkForTests = onMicChunk;
export const __resendForTests = resend;
export const __micHooksForTests = micHooks;
