/**
 * Voice session controller: one WebSocket to the backend, which holds the Gemini Live
 * session (the API key never reaches the browser). Protocol is documented in
 * backend/app/live_session.py.
 */
import { create } from "zustand";
import { MicCapture } from "../audio/micCapture";
import { PcmPlayer } from "../audio/pcmPlayer";
import { FIELD_LABELS, VOICE_TOASTS } from "../lib/formSpec";
import { submitActivity } from "../lib/submit";
import { nowDefaults, toSnapshot, useFormStore } from "../state/formStore";
import { useUiStore } from "../state/uiStore";
import type { FieldKey, FieldPatch } from "../types";

export type Mode = "continuous" | "guided";
export type ConnStatus = "idle" | "connecting" | "ready" | "error";
export type Activity = "idle" | "connecting" | "listening" | "processing" | "speaking" | "paused" | "textonly" | "error";

export interface Line {
  id: number;
  role: "user" | "assistant";
  text: string;
}

interface VoiceState {
  status: ConnStatus;
  paused: boolean;
  speaking: boolean;
  processing: boolean;
  micLevel: number;
  lastUserSoundAt: number;
  mode: Mode;
  lines: Line[];
  lastQuestion: string;
  error: { message: string; recoverable: boolean } | null;
  /** Set when the session is connected but the microphone is unavailable (text-only). */
  micError: string | null;
  panelOpen: boolean;
}

export const useVoice = create<VoiceState>(() => ({
  status: "idle",
  paused: false,
  speaking: false,
  processing: false,
  micLevel: 0,
  lastUserSoundAt: 0,
  mode: "continuous",
  lines: [],
  lastQuestion: "",
  error: null,
  micError: null,
  panelOpen: false,
}));

/** What the orb shows. */
export function activityOf(s: VoiceState, now = Date.now()): Activity {
  if (s.status === "error") return "error";
  if (s.status === "connecting") return "connecting";
  if (s.status === "idle") return "idle";
  if (s.speaking) return "speaking";
  if (s.paused) return "paused";
  if (s.processing && now - s.lastUserSoundAt > 500) return "processing";
  return s.micError ? "textonly" : "listening";
}

let ws: WebSocket | null = null;
let mic: MicCapture | null = null;
let resumptionHandle: string | null = null;
let lineId = 1;
let assistantTurnOpen = false;
let manualTimer: ReturnType<typeof setTimeout> | null = null;

const player = new PcmPlayer((playing) => useVoice.setState({ speaking: playing }));

function send(msg: object): void {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(msg));
}

function pushText(role: Line["role"], text: string): void {
  useVoice.setState((s) => {
    const last = s.lines[s.lines.length - 1];
    const continuing = last && last.role === role && !(role === "assistant" && !assistantTurnOpen);
    if (role === "assistant") assistantTurnOpen = true;
    const lines = continuing
      ? [...s.lines.slice(0, -1), { ...last, text: last.text + text }]
      : [...s.lines, { id: lineId++, role, text: text.trimStart() }];
    return { lines: lines.slice(-40) };
  });
}

function extractQuestion(text: string): string {
  const sentences = text.trim().match(/[^.!?]+[.!?]+/g) ?? [text.trim()];
  const q = [...sentences].reverse().find((s) => s.trim().endsWith("?"));
  return (q ?? sentences[sentences.length - 1] ?? "").trim();
}

function handleJson(msg: Record<string, unknown>): void {
  const ui = useUiStore.getState();
  const form = useFormStore.getState();
  switch (msg.type) {
    case "status":
      if (msg.status === "connecting") useVoice.setState({ status: "connecting" });
      if (msg.status === "ready") useVoice.setState({ status: "ready", error: null });
      break;
    case "input_transcript": {
      const text = String(msg.text ?? "");
      const lines = useVoice.getState().lines;
      const newTurn = lines.length === 0 || lines[lines.length - 1].role !== "user";
      pushText("user", text);
      form.appendTranscript(text, newTurn);
      useVoice.setState({ processing: true });
      break;
    }
    case "output_transcript":
      pushText("assistant", String(msg.text ?? ""));
      break;
    case "interrupted":
      player.flush(); // barge-in: the user started talking over the assistant
      assistantTurnOpen = false;
      break;
    case "turn_complete": {
      const lines = useVoice.getState().lines;
      const last = [...lines].reverse().find((l) => l.role === "assistant");
      if (last && assistantTurnOpen) useVoice.setState({ lastQuestion: extractQuestion(last.text) });
      assistantTurnOpen = false;
      useVoice.setState({ processing: false });
      break;
    }
    case "tool":
      useVoice.setState({ processing: true });
      break;
    case "apply_patch": {
      const result = form.applyVoicePatch(msg.patch as FieldPatch);
      for (const field of result.appliedKeys) {
        let text = VOICE_TOASTS[field];
        if ((field === "companies" || field === "research") && result.added[field]?.length) {
          text = `${field === "companies" ? "Companies" : "Research"} added: ${result.added[field]!.map((o) => o.label).join(", ")}`;
        }
        if (field === "notes" && (msg.patch as FieldPatch).notes_mode !== "replace") text = "Notes updated";
        ui.toast(text, "voice");
      }
      for (const f of result.failed) ui.toast(`${FIELD_LABELS[f.field]} needs manual attention: ${f.reason}`, "warning");
      send({
        type: "patch_result",
        request_id: msg.request_id,
        result: { applied: result.applied, failed: result.failed },
        state: toSnapshot(),
      });
      break;
    }
    case "action":
      void handleAction(String(msg.action), (msg.payload ?? {}) as Record<string, unknown>, String(msg.request_id));
      break;
    case "mode":
      if (msg.mode === "guided" || msg.mode === "continuous") useVoice.setState({ mode: msg.mode });
      break;
    case "resumption_handle":
      resumptionHandle = String(msg.handle);
      break;
    case "go_away":
      // The upstream connection is about to be recycled; reconnect with the handle.
      void reconnect();
      break;
    case "error":
      useVoice.setState({
        status: "error",
        error: { message: String(msg.message ?? "Unknown error"), recoverable: msg.recoverable !== false },
      });
      void teardown(false);
      break;
  }
}

async function handleAction(action: string, payload: Record<string, unknown>, requestId: string) {
  const ui = useUiStore.getState();
  const form = useFormStore.getState();
  let result: Record<string, unknown> = { ok: true };
  if (action === "open_review") {
    ui.setReviewOpen(true);
  } else if (action === "attention") {
    const field = payload.field as FieldKey;
    form.setAttention(field, String(payload.message ?? "Please check this field"));
    ui.toast(`${FIELD_LABELS[field] ?? field}: ${payload.message}`, "warning");
    document.getElementById(`field-${field}`)?.scrollIntoView({ behavior: "smooth", block: "center" });
  } else if (action === "submit") {
    result = await submitActivity();
  } else {
    result = { ok: false, error: `unknown action ${action}` };
  }
  send({ type: "action_result", request_id: requestId, result, state: toSnapshot() });
}

function onMicChunk(pcm: ArrayBuffer, level: number): void {
  const s = useVoice.getState();
  const patch: Partial<VoiceState> = { micLevel: level };
  if (level > 0.03) patch.lastUserSoundAt = Date.now();
  useVoice.setState(patch);
  if (!s.paused && ws?.readyState === WebSocket.OPEN) ws.send(pcm);
}

async function teardown(clearStatus: boolean): Promise<void> {
  const socket = ws;
  ws = null;
  if (socket && socket.readyState <= WebSocket.OPEN) socket.close();
  await mic?.stop();
  mic = null;
  player.flush();
  useVoice.setState({ speaking: false, processing: false, micLevel: 0, paused: false, micError: null, ...(clearStatus ? { status: "idle" } : {}) });
}

function connect(): Promise<void> {
  return new Promise((resolve, reject) => {
    const proto = location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(`${proto}://${location.host}/ws/voice`);
    socket.binaryType = "arraybuffer";
    ws = socket;
    let opened = false;
    socket.onopen = () => {
      opened = true;
      useFormStore.getState().takeUnreportedManual(); // hello carries the full form
      socket.send(JSON.stringify({
        type: "hello",
        form_state: toSnapshot(),
        mode: useVoice.getState().mode,
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
        today: nowDefaults().date, // the user's local "today" anchors relative dates
        resumption_handle: resumptionHandle,
      }));
      resolve();
    };
    socket.onmessage = (e) => {
      if (e.data instanceof ArrayBuffer) {
        player.play(e.data);
        useVoice.setState({ processing: false });
      } else {
        try { handleJson(JSON.parse(e.data)); } catch (err) { console.error("bad message", err); }
      }
    };
    socket.onerror = () => {
      if (!opened) reject(new Error("Could not reach the voice server. Is the backend running on port 8000?"));
    };
    socket.onclose = () => {
      if (ws === socket) {
        ws = null;
        const s = useVoice.getState();
        if (s.status !== "error") {
          useVoice.setState({ status: "error", error: { message: "Connection to the voice server was lost.", recoverable: true } });
        }
        void mic?.stop();
        mic = null;
      }
    };
  });
}

export async function startSession(): Promise<void> {
  const s = useVoice.getState();
  if (s.status === "ready" || s.status === "connecting") return;
  player.unlock();
  useVoice.setState({ status: "connecting", error: null, micError: null, panelOpen: true, paused: false });
  try {
    await connect();
  } catch (e) {
    useVoice.setState({ status: "error", error: { message: e instanceof Error ? e.message : String(e), recoverable: true } });
    await teardown(false);
    return;
  }
  await startMic();
}

function micErrorMessage(e: unknown): string {
  const name = e instanceof DOMException ? e.name : "";
  if (name === "NotAllowedError" || name === "SecurityError")
    return "Microphone access was blocked. Allow it for this site (lock icon in the address bar), then press Retry mic.";
  if (name === "NotFoundError" || name === "OverconstrainedError")
    return "No microphone was found. Connect one, or check Windows Settings → Privacy & security → Microphone, then press Retry mic.";
  if (name === "NotReadableError")
    return "The microphone is in use by another app or could not be started. Close that app, then press Retry mic.";
  return `Microphone could not start: ${e instanceof Error ? e.message : String(e)}.`;
}

/** Start (or restart) only the microphone. If it fails, the session stays connected
 *  and the assistant can still be used by typing, and its replies are still spoken. */
export async function startMic(): Promise<void> {
  await mic?.stop();
  mic = null;
  const capture = new MicCapture(onMicChunk);
  try {
    await capture.start();
    mic = capture;
    useVoice.setState({ micError: null });
  } catch (e) {
    await capture.stop();
    useVoice.setState({ micError: micErrorMessage(e) });
  }
}

export async function stopSession(): Promise<void> {
  await teardown(true);
}

async function reconnect(): Promise<void> {
  await teardown(true);
  await startSession();
}

export async function retry(): Promise<void> {
  await reconnect();
}

export function togglePause(): void {
  const paused = !useVoice.getState().paused;
  useVoice.setState({ paused });
  if (paused) send({ type: "audio_end" });
}

export function repeatQuestion(): void {
  player.flush();
  send({ type: "text", text: "Please repeat your last question." });
}

export function sendText(text: string): void {
  if (!text.trim()) return;
  player.flush();
  pushText("user", text);
  useFormStore.getState().appendTranscript(text, true);
  send({ type: "text", text });
}

export function setMode(mode: Mode): void {
  useVoice.setState({ mode });
  send({ type: "mode", mode });
}

/** End the session and forget its conversation. The form itself is kept. */
export async function clearSession(): Promise<void> {
  resumptionHandle = null;
  await teardown(true);
  useVoice.setState({ lines: [], lastQuestion: "", error: null });
}

export function setPanelOpen(open: boolean): void {
  useVoice.setState({ panelOpen: open });
}

// Report manual edits to the model (debounced) so it never overwrites the user's own values
// on the basis of stale knowledge.
useFormStore.subscribe((state, prev) => {
  if (state.unreportedManual === prev.unreportedManual || !state.unreportedManual.length) return;
  if (manualTimer) clearTimeout(manualTimer);
  manualTimer = setTimeout(() => {
    if (ws?.readyState !== WebSocket.OPEN) return;
    const fields = useFormStore.getState().takeUnreportedManual();
    send({ type: "form_state", state: toSnapshot(), manual_fields: fields.map((f) => FIELD_LABELS[f]) });
  }, 800);
});
