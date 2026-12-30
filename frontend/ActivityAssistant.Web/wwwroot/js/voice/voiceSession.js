/**
 * Voice session client. Streams 16 kHz PCM to the local backend, which runs VAD, Whisper
 * speech-to-text, Ollama extraction and the allowlisted actions. Protocol is documented in
 * backend/app/voice_ws.py. Replies are spoken by Piper (see tts.ts).
 */
import { create } from "../core/store.js";
import { MicCapture } from "../audio/micCapture.js";
import { FIELD_LABELS, VOICE_TOASTS } from "../lib/formSpec.js";
import { submitActivity } from "../lib/submit.js";
import { nowDefaults, toSnapshot, useFormStore } from "../state/formStore.js";
import { useUiStore } from "../state/uiStore.js";
import { BargeInDetector, SENSITIVITIES } from "./bargeIn.js";
import { onTtsEngine, playbackPosition, playbackReferenceDb, resetTts, speak, stopSpeaking } from "./tts.js";
export const MIC_SENSITIVITIES = ["low", "normal", "high"];
const SENSITIVITY_KEY = "voice.bargeIn"; // this browser's own choice, if any
const MIC_KEY = "voice.micSensitivity";
export const useVoice = create(() => ({
    status: "idle",
    phase: "listening",
    providers: null,
    paused: false,
    speaking: false,
    ttsOn: true,
    ttsEngine: "piper",
    ttsNote: "",
    micLevel: 0,
    mode: "continuous",
    lines: [],
    lastQuestion: "",
    clarification: "",
    error: null,
    micError: null,
    panelOpen: false,
    bargeIn: storedSensitivity() ?? "normal",
    micSensitivity: storedMicSensitivity() ?? "normal",
}));
export function activityOf(s) {
    if (s.status === "error")
        return "error";
    if (s.status === "connecting")
        return "connecting";
    if (s.status === "idle")
        return "idle";
    if (s.speaking)
        return "speaking";
    if (s.paused)
        return "paused";
    if (s.phase === "listening" && s.micError)
        return "textonly";
    return s.phase;
}
let ws = null;
let mic = null;
let lineId = 1;
let manualTimer = null;
// Audio captured while the assistant speaks is held back (half-duplex) unless the user
// clearly talks over it, in which case speech stops and the held audio is sent.
let heldWhileSpeaking = [];
let bargeIn = new BargeInDetector();
// Listening pauses while the assistant fills the form: nothing is sent while the server is
// working on a turn, while the reply is being prepared and spoken (held for barge-in only),
// and for a short echo tail afterwards.
export const BUSY_PHASES = ["transcribing", "processing", "updating_fields", "saving"];
// After the reply ends, ignore the mic this long: Bluetooth headsets play audio up to ~0.3 s
// late, and the room echoes on a little.
const ECHO_TAIL_MS = 600;
const HOLD_CHUNKS = 25; // ~1 s of audio held while the assistant speaks
const REPLY_START_TIMEOUT_MS = 8000;
let replyPendingSince = null; // reply received, speech not started yet
let echoGuardUntil = 0;
export function isListeningPaused(s) {
    return BUSY_PHASES.includes(s.phase);
}
function send(msg) {
    if (ws?.readyState === WebSocket.OPEN)
        ws.send(JSON.stringify(msg));
}
function addLine(role, text, kind) {
    useVoice.setState((s) => ({ lines: [...s.lines, { id: lineId++, role, text, kind }].slice(-40) }));
}
function sayAloud(text) {
    const s = useVoice.getState();
    if (!s.ttsOn)
        return;
    replyPendingSince = performance.now();
    speak(text, () => { replyPendingSince = null; useVoice.setState({ speaking: true }); }, () => {
        replyPendingSince = null;
        echoGuardUntil = performance.now() + ECHO_TAIL_MS;
        useVoice.setState({ speaking: false });
        heldWhileSpeaking = [];
    });
}
/** Exported for tests. */
export function handleServerMessage(msg) {
    const ui = useUiStore.getState();
    const form = useFormStore.getState();
    switch (msg.type) {
        case "ready":
            useVoice.setState({
                status: "ready",
                error: null,
                providers: {
                    local: msg.local === true,
                    speech: msg.speech,
                    llm: msg.llm,
                },
            });
            break;
        case "state":
            useVoice.setState({ phase: msg.state });
            break;
        case "user_transcript": {
            const text = String(msg.text ?? "");
            addLine("user", text);
            form.appendTranscript(text, true);
            break;
        }
        case "assistant": {
            const text = String(msg.text ?? "");
            const kind = String(msg.kind ?? "info");
            addLine("assistant", text, kind);
            const patch = {};
            if (["question", "clarification", "review"].includes(kind))
                patch.lastQuestion = text;
            patch.clarification = kind === "clarification" ? text : "";
            useVoice.setState(patch);
            sayAloud(text);
            break;
        }
        case "apply_patch": {
            const result = form.applyVoicePatch(msg.patch);
            for (const field of result.appliedKeys) {
                let text = VOICE_TOASTS[field];
                if ((field === "companies" || field === "research") && result.added[field]?.length) {
                    text = `${field === "companies" ? "Companies" : "Research"} added: ${result.added[field].map((o) => o.label).join(", ")}`;
                }
                ui.toast(text, "voice");
            }
            for (const f of result.failed)
                ui.toast(`${FIELD_LABELS[f.field]} needs manual attention: ${f.reason}`, "warning");
            send({
                type: "patch_result",
                request_id: msg.request_id,
                result: { applied_keys: result.appliedKeys, failed: result.failed },
                state: toSnapshot(),
            });
            break;
        }
        case "action":
            void handleAction(String(msg.action), (msg.payload ?? {}), String(msg.request_id));
            break;
        case "mode":
            if (msg.mode === "guided" || msg.mode === "continuous")
                useVoice.setState({ mode: msg.mode });
            break;
        case "error":
            if (msg.recoverable === false) {
                useVoice.setState({ status: "error", error: { message: String(msg.message), recoverable: false } });
                void teardown(false);
            }
            else {
                useVoice.setState({ error: { message: String(msg.message), recoverable: true } });
            }
            break;
    }
}
async function handleAction(action, payload, requestId) {
    const ui = useUiStore.getState();
    const form = useFormStore.getState();
    let result = { ok: true };
    if (action === "open_review") {
        ui.setReviewOpen(true);
    }
    else if (action === "attention") {
        const field = payload.field;
        form.setAttention(field, String(payload.message ?? "Please check this field"));
    }
    else if (action === "submit") {
        result = await submitActivity();
    }
    else {
        result = { ok: false, error: `unknown action ${action}` };
    }
    send({ type: "action_result", request_id: requestId, result, state: toSnapshot() });
}
function onMicChunk(pcm, level) {
    const s = useVoice.getState();
    useVoice.setState({ micLevel: level });
    if (s.paused || ws?.readyState !== WebSocket.OPEN)
        return;
    const now = performance.now();
    if (replyPendingSince !== null && now - replyPendingSince > REPLY_START_TIMEOUT_MS)
        replyPendingSince = null;
    const replying = s.speaking || replyPendingSince !== null;
    if (!replying && (isListeningPaused(s) || now < echoGuardUntil)) {
        bargeIn.observe(level, "silent");
        return; // filling the form: listening is paused
    }
    if (replying) {
        const interrupt = s.speaking
            ? bargeIn.observe(level, "playing", playbackReferenceDb())
            : bargeIn.observe(level, "preparing"); // nothing audible yet: no echo
        // Held, not sent: only if the user talks over the reply is the start of their words sent.
        heldWhileSpeaking = [...heldWhileSpeaking.slice(-(HOLD_CHUNKS - 1)), pcm];
        if (interrupt) {
            const at = playbackPosition(); // read before playback stops
            interruptAssistant();
            // Lets the server discard the utterance if it was only the reply's own echo.
            send({ type: "barge_in", ...(at ?? {}) });
            for (const b of heldWhileSpeaking.slice(-bargeIn.onsetChunks))
                ws.send(b);
            heldWhileSpeaking = [];
        }
        return;
    }
    bargeIn.observe(level, "silent");
    ws.send(pcm);
}
export function interruptAssistant() {
    replyPendingSince = null;
    stopSpeaking();
    useVoice.setState({ speaking: false });
}
async function teardown(clearStatus) {
    const socket = ws;
    ws = null;
    if (socket && socket.readyState <= WebSocket.OPEN)
        socket.close();
    await mic?.stop();
    mic = null;
    stopSpeaking();
    useVoice.setState({ speaking: false, micLevel: 0, paused: false, micError: null, ...(clearStatus ? { status: "idle", providers: null } : {}) });
}
function connect() {
    return new Promise((resolve, reject) => {
        const proto = location.protocol === "https:" ? "wss" : "ws";
        const socket = new WebSocket(`${proto}://${location.host}/ws/voice`);
        socket.binaryType = "arraybuffer";
        ws = socket;
        let opened = false;
        socket.onopen = () => {
            opened = true;
            useFormStore.getState().takeUnreportedManual();
            const s = useVoice.getState();
            socket.send(JSON.stringify({
                type: "hello",
                interaction_mode: s.mode,
                mic_sensitivity: s.micSensitivity,
                form_state: toSnapshot(),
                timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
                today: nowDefaults().date,
            }));
            resolve();
        };
        socket.onmessage = (e) => {
            if (typeof e.data !== "string")
                return;
            try {
                handleServerMessage(JSON.parse(e.data));
            }
            catch (err) {
                console.error("bad message", err);
            }
        };
        socket.onerror = () => {
            if (!opened)
                reject(new Error("Could not reach the backend. Is it running on port 8000?"));
        };
        socket.onclose = (ev) => {
            if (ws === socket) {
                ws = null;
                if (useVoice.getState().status !== "error") {
                    const message = ev.code === 1013 ? "Too many voice sessions are open. Close one and retry."
                        : "Connection to the backend was lost.";
                    useVoice.setState({ status: "error", error: { message, recoverable: true } });
                }
                void mic?.stop();
                mic = null;
            }
        };
    });
}
function micErrorMessage(e) {
    const name = e instanceof DOMException ? e.name : "";
    if (name === "NotAllowedError" || name === "SecurityError")
        return "Microphone access was blocked. Allow it for this site (lock icon in the address bar), then press Retry mic.";
    if (name === "NotFoundError" || name === "OverconstrainedError")
        return "No microphone was found. Connect one, or check Windows Settings → Privacy & security → Microphone, then press Retry mic.";
    if (name === "NotReadableError")
        return "The microphone is in use by another app or could not be started. Close that app, then press Retry mic.";
    return `Microphone could not start: ${e instanceof Error ? e.message : String(e)}.`;
}
export async function startMic() {
    await mic?.stop();
    mic = null;
    bargeIn = new BargeInDetector(useVoice.getState().bargeIn);
    const capture = new MicCapture(onMicChunk);
    try {
        await capture.start();
        mic = capture;
        useVoice.setState({ micError: null });
    }
    catch (e) {
        await capture.stop();
        useVoice.setState({ micError: micErrorMessage(e) });
    }
}
export async function startSession() {
    const s = useVoice.getState();
    if (s.status === "ready" || s.status === "connecting")
        return;
    useVoice.setState({ status: "connecting", error: null, micError: null, panelOpen: true, paused: false });
    try {
        await connect();
    }
    catch (e) {
        useVoice.setState({ status: "error", error: { message: e instanceof Error ? e.message : String(e), recoverable: true } });
        await teardown(false);
        return;
    }
    await startMic();
}
export async function stopSession() {
    await teardown(true);
}
export async function retry() {
    await teardown(true);
    resetTts(); // give Piper another chance after the user fixed it
    await startSession();
}
export function togglePause() {
    const paused = !useVoice.getState().paused;
    useVoice.setState({ paused });
    if (paused)
        send({ type: "flush" });
}
function storedSensitivity() {
    try {
        const v = localStorage.getItem(SENSITIVITY_KEY);
        return SENSITIVITIES.includes(v) ? v : null;
    }
    catch {
        return null;
    }
}
/** The server's default (BARGE_IN_SENSITIVITY), unless this browser has its own choice. */
export function configureBargeIn(serverDefault) {
    if (storedSensitivity() || !SENSITIVITIES.includes(serverDefault))
        return;
    useVoice.setState({ bargeIn: serverDefault });
    bargeIn.setSensitivity(serverDefault);
}
export function setBargeInSensitivity(level) {
    try {
        localStorage.setItem(SENSITIVITY_KEY, level);
    }
    catch { /* private mode */ }
    useVoice.setState({ bargeIn: level });
    bargeIn.setSensitivity(level);
}
function storedMicSensitivity() {
    try {
        const v = localStorage.getItem(MIC_KEY);
        return MIC_SENSITIVITIES.includes(v) ? v : null;
    }
    catch {
        return null;
    }
}
/** The server's default (MIC_SENSITIVITY), unless this browser has its own choice. */
export function configureMic(serverDefault) {
    if (storedMicSensitivity() || !MIC_SENSITIVITIES.includes(serverDefault))
        return;
    useVoice.setState({ micSensitivity: serverDefault });
}
/** Remembered in this browser and applied to a running session at once. */
export function setMicSensitivity(level) {
    if (!MIC_SENSITIVITIES.includes(level))
        return;
    try {
        localStorage.setItem(MIC_KEY, level);
    }
    catch { /* private mode */ }
    useVoice.setState({ micSensitivity: level });
    send({ type: "mic_sensitivity", level });
}
export function toggleTts() {
    const ttsOn = !useVoice.getState().ttsOn;
    if (!ttsOn)
        interruptAssistant();
    useVoice.setState({ ttsOn });
}
export function repeatQuestion() {
    interruptAssistant();
    send({ type: "text", text: "Please repeat that." });
}
export function sendText(text) {
    if (!text.trim())
        return;
    interruptAssistant();
    addLine("user", text);
    useFormStore.getState().appendTranscript(text, true);
    send({ type: "text", text });
}
export function setMode(mode) {
    useVoice.setState({ mode });
    send({ type: "interaction_mode", mode });
}
export async function clearSession() {
    await teardown(true);
    useVoice.setState({ lines: [], lastQuestion: "", clarification: "", error: null });
}
export function setPanelOpen(open) {
    useVoice.setState({ panelOpen: open });
}
onTtsEngine((ttsEngine, ttsNote) => useVoice.setState({ ttsEngine, ttsNote }));
useFormStore.subscribe((state, prev) => {
    if (state.unreportedManual === prev.unreportedManual || !state.unreportedManual.length)
        return;
    if (manualTimer)
        clearTimeout(manualTimer);
    manualTimer = setTimeout(() => {
        if (ws?.readyState !== WebSocket.OPEN)
            return;
        const fields = useFormStore.getState().takeUnreportedManual();
        send({ type: "form_state", state: toSnapshot(), manual_fields: fields });
    }, 600);
});
/** Test hook: route outgoing messages to a fake socket. */
export function __setSocketForTests(fake) {
    ws = fake;
    replyPendingSince = null;
    echoGuardUntil = 0;
}
/** Test hook: feed one microphone chunk as the AudioWorklet would. */
export const __micChunkForTests = onMicChunk;
