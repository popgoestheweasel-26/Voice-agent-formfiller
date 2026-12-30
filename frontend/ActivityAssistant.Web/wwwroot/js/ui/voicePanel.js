/**
 * The floating voice assistant: a "Fill by voice" button, or the open panel with the status
 * orb, the active models, mode and sensitivity settings, the live transcript, a text box and the
 * controls. Everything shown comes from the voice session state (voice/voiceSession.js).
 *
 * The microphone level changes about 25 times a second: it only rescales the orb, nothing else
 * is redrawn for it.
 */
import { $, h, icon, render } from "../core/dom.js";
import { shallow, watch } from "../core/store.js";
import { fetchProviderHealth } from "../lib/api.js";
import { progress } from "../lib/validation.js";
import { isRecording, useMeeting } from "../meeting/meetingRecorder.js";
import { useFormStore } from "../state/formStore.js";
import { useUiStore } from "../state/uiStore.js";
import { SENSITIVITIES } from "../voice/bargeIn.js";
import {
  activityOf, clearSession, interruptAssistant, MIC_SENSITIVITIES, repeatQuestion, retry, sendText,
  setBargeInSensitivity, setMicSensitivity, setMode, setPanelOpen, startMic, startSession, stopSession,
  togglePause, toggleTts, useVoice,
} from "../voice/voiceSession.js";

export const ACTIVITY_LABEL = {
  idle: "Idle",
  connecting: "Connecting…",
  listening: "Listening",
  hearing: "Listening… (speech detected)",
  transcribing: "Transcribing… (mic paused)",
  processing: "Filling the form… (mic paused)",
  updating_fields: "Updating fields… (mic paused)",
  needs_clarification: "Needs clarification",
  ready_for_review: "Ready for review",
  saving: "Saving…",
  speaking: "Speaking",
  paused: "Paused",
  textonly: "Text only (no microphone)",
  error: "Error",
};
const BUSY = ["connecting", "transcribing", "processing", "updating_fields", "saving"];
const MUTED_ICON = ["idle", "error", "textonly"];
const VOICE_LABEL = { piper: "Natural voice", browser: "Browser (on-device)", none: "Text only" };
const ENGINE_NAME = { kokoro: "Kokoro", piper: "Piper" };
const HEALTH_EVERY_MS = 15000;

/** The status orb: colour by activity, a ring while hearing or speaking, a spinner while busy. */
function orb(size) {
  const core = h("span", { class: "aa-orb-core" }, icon("mic"));
  const el = h("span", { class: "aa-orb", style: { "--size": `${size}px` } },
    h("span", { class: "aa-orb-ring" }), h("span", { class: "aa-orb-spin" }), core);
  return { el, core };
}

function updateOrb(o, activity, level) {
  o.el.dataset.activity = activity;
  o.el.classList.toggle("is-busy", BUSY.includes(activity));
  const want = MUTED_ICON.includes(activity) ? "mic-mute" : "mic";
  if (o.core.dataset.icon !== want) {
    o.core.dataset.icon = want;
    render(o.core, icon(want));
  }
  const scale = activity === "listening" || activity === "hearing" ? 1 + Math.min(level * 6, 0.35) : 1;
  o.core.style.transform = `scale(${scale})`;
}

function ctl(label, ico, onclick, extra = {}) {
  const b = h("button", { type: "button", class: `aa-ctl${extra.primary ? " is-primary" : ""}`, onclick },
    h("span", { class: "aa-ctl-icon" }, icon(ico)), h("span", { class: "aa-ctl-label" }, label));
  return b;
}

function setCtl(b, label, ico, disabled, primary) {
  b.querySelector(".aa-ctl-label").textContent = label;
  if (b.dataset.icon !== ico) {
    b.dataset.icon = ico;
    render(b.querySelector(".aa-ctl-icon"), ico === "spinner" ? h("span", { class: "spinner-border spinner-border-sm" }) : icon(ico));
  }
  b.disabled = !!disabled;
  b.classList.toggle("is-primary", !!primary);
}

export function initVoicePanel() {
  const root = document.getElementById("voice-root");
  const launcher = document.getElementById("voice-launcher");
  const panel = document.getElementById("voice-panel");
  if (!root || !launcher || !panel) return;

  // Provider health, polled while the panel is open (declared first: the watchers below run at once).
  let health = null;
  let backendUp = null;
  let healthTimer = null;
  let healthAlive = 0;

  // ---------------------------------------------------------------- collapsed: "Fill by voice"
  const launcherOrb = { el: launcher.querySelector(".aa-orb"), core: launcher.querySelector(".aa-orb-core") };
  const launcherText = launcher.querySelector(".aa-voice-launcher-text");
  launcher.addEventListener("click", () => {
    setPanelOpen(true);
    if (useVoice.getState().status === "idle" && !isRecording(useMeeting.getState())) void startSession();
  });

  // ---------------------------------------------------------------- open panel (built once)
  const headerOrb = orb(64);
  const orbButton = h("button", { type: "button", class: "aa-orb-btn", onclick: () => useVoice.getState().speaking && interruptAssistant() }, headerOrb.el);
  const status = h("div", { class: "aa-voice-status", "aria-live": "polite", "data-testid": "activity-label" });
  const ttsButton = h("button", { type: "button", class: "aa-icon-btn", onclick: toggleTts });
  const header = h("header", { class: "aa-voice-head" },
    orbButton,
    h("div", { class: "aa-voice-titles" },
      h("div", { class: "aa-voice-title" }, icon("stars"), " Activity Assistant"),
      status),
    ttsButton,
    h("button", { type: "button", class: "aa-icon-btn", "aria-label": "Minimise", onclick: () => setPanelOpen(false) }, icon("chevron-down")));

  // Provider bar: privacy, backend status, active models.
  const backendState = h("span", { class: "aa-backend", title: "Backend connection" });
  const models = h("div", { class: "aa-models" });
  const providerProblem = h("p", { class: "aa-inline-warn", hidden: true });
  const ttsNote = h("p", { class: "aa-inline-warn", hidden: true, "data-testid": "tts-note" });
  const providerBar = h("div", { class: "aa-provider-bar", "data-testid": "provider-bar" },
    h("div", { class: "aa-provider-top" },
      h("span", { class: "aa-private" }, icon("lock"), " Private: everything runs on this computer"),
      backendState),
    models, providerProblem, ttsNote);

  const meetingNotice = h("div", { class: "aa-voice-notice", hidden: true },
    "A meeting is being recorded, so the microphone is in use. End the meeting first to fill the form by voice.");

  // Mode, interrupt and microphone settings, progress.
  const modeButtons = ["continuous", "guided"].map((m) =>
    h("button", { type: "button", class: "aa-seg", "data-mode": m, onclick: () => setMode(m) }, m));
  const bargeSelect = h("select", { class: "aa-mini-select", "aria-label": "Interrupt sensitivity", onchange: (e) => setBargeInSensitivity(e.target.value) },
    SENSITIVITIES.map((s) => h("option", { value: s }, s)));
  const micSelect = h("select", { class: "aa-mini-select", "aria-label": "Microphone sensitivity", onchange: (e) => setMicSensitivity(e.target.value) },
    MIC_SENSITIVITIES.map((s) => h("option", { value: s }, s)));
  const progressBar = h("div", { class: "aa-progress-fill" });
  const progressText = h("span", { class: "aa-progress-text" });
  const progressWrap = h("div", { class: "aa-progress" }, h("div", { class: "aa-progress-track" }, progressBar), progressText);
  const settings = h("div", { class: "aa-voice-settings" },
    h("span", { class: "aa-muted-sm" }, "Mode"),
    h("div", { class: "aa-segmented" }, modeButtons),
    h("label", { class: "aa-setting", title: "How easily talking over the assistant stops it. Use Low (or headphones) if it stops by itself; Off to only stop it by tapping the orb." },
      "Interrupt", bargeSelect),
    h("label", { class: "aa-setting", title: "How quiet a voice still counts as speech. Low for a noisy room (only a clear, close voice); High if you speak softly or sit away from the microphone." },
      "Mic", micSelect),
    progressWrap);

  const errorBox = h("div", { class: "aa-voice-error", role: "alert", hidden: true });
  const micErrorBox = h("div", { class: "aa-voice-micerror", hidden: true });
  const question = h("div", { class: "aa-voice-question", hidden: true });
  const transcript = h("div", { class: "aa-voice-lines" });

  const input = h("input", { class: "aa-voice-input", maxlength: "1500" });
  const sendButton = h("button", { type: "submit", class: "aa-icon-btn", "aria-label": "Send" }, icon("send"));
  const textForm = h("form", {
    class: "aa-voice-form",
    onsubmit: (e) => {
      e.preventDefault();
      sendText(input.value);
      input.value = "";
      sendButton.disabled = true;
    },
  }, input, sendButton);
  input.addEventListener("input", () => { sendButton.disabled = useVoice.getState().status !== "ready" || !input.value.trim(); });

  const startBtn = ctl("Start", "mic", () => {
    const s = useVoice.getState().status;
    if (s === "ready" || s === "connecting") void stopSession();
    else void startSession();
  });
  const pauseBtn = ctl("Pause", "pause-fill", togglePause);
  const repeatBtn = ctl("Repeat", "repeat", repeatQuestion);
  const reviewBtn = ctl("Review", "list-check", () => useUiStore.getState().setReviewOpen(true));
  const clearBtn = ctl("Clear", "eraser", () => void clearSession());
  const footer = h("footer", { class: "aa-voice-foot" }, startBtn, pauseBtn, repeatBtn, reviewBtn, clearBtn);

  render(panel, header, providerBar, meetingNotice, settings, errorBox, micErrorBox, question, transcript, textForm, footer);

  // ---------------------------------------------------------------- drawing from the state
  const activityNow = () => activityOf(useVoice.getState());
  const meetingBusy = () => isRecording(useMeeting.getState());

  watch(useVoice, (s) => s.panelOpen, (open) => {
    root.dataset.open = String(open);
    launcher.hidden = open;
    panel.hidden = !open;
    if (open) startHealth();
    else stopHealth();
  });

  // Orb and status line (activity changes) — and the mic level, which only rescales the orb.
  watch(useVoice, (s) => [activityOf(s), s.micLevel, s.status], ([activity, level, st]) => {
    updateOrb(headerOrb, activity, level);
    updateOrb(launcherOrb, activity, level);
    status.textContent = ACTIVITY_LABEL[activity];
    launcherText.textContent = st === "idle" ? "Fill by voice" : ACTIVITY_LABEL[activity];
    orbButton.setAttribute("aria-label", useVoice.getState().speaking ? "Stop speaking" : "Assistant status");
  }, shallow);

  watch(useVoice, (s) => s.ttsOn, (on) => {
    ttsButton.setAttribute("aria-label", on ? "Mute spoken replies" : "Speak replies");
    render(ttsButton, icon(on ? "volume-up" : "volume-mute"));
  });

  watch(useVoice, (s) => [s.mode, s.bargeIn, s.micSensitivity], ([mode, barge, mic]) => {
    for (const b of modeButtons) b.classList.toggle("is-active", b.dataset.mode === mode);
    bargeSelect.value = barge;
    micSelect.value = mic;
  }, shallow);

  watch(useFormStore, (s) => s.values, (values) => {
    const p = progress(values);
    progressBar.style.width = `${p.pct}%`;
    progressText.textContent = `${p.filled}/${p.total}`;
    progressWrap.title = `${p.filled} of ${p.total} key fields filled`;
  });

  watch(useVoice, (s) => s.error, (error) => {
    errorBox.hidden = !error;
    if (!error) return;
    render(errorBox,
      h("span", {}, `${error.message.replace(/[.\s]*$/, ".")} Your form is unchanged; you can keep filling it by hand.`),
      error.recoverable ? h("button", { type: "button", class: "aa-chip-btn", onclick: () => void retry() }, icon("arrow-repeat"), " Retry") : null);
  });

  watch(useVoice, (s) => [s.micError, s.status], ([micError, st]) => {
    micErrorBox.hidden = !(micError && st === "ready");
    if (micErrorBox.hidden) return;
    render(micErrorBox, icon("mic-mute"),
      h("span", {}, `${micError} Meanwhile you can type below.`),
      h("button", { type: "button", class: "aa-chip-btn", onclick: () => void startMic() }, icon("arrow-repeat"), " Retry mic"));
  }, shallow);

  watch(useVoice, (s) => [s.lastQuestion, activityOf(s) === "needs_clarification"], ([q, clarifying]) => {
    question.hidden = !q;
    question.classList.toggle("is-clarification", clarifying);
    if (q) render(question, h("div", { class: "aa-voice-question-label" }, clarifying ? "Needs your answer" : "Assistant asks"), q);
  }, shallow);

  watch(useVoice, (s) => [s.lines, s.status], ([lines, st]) => {
    if (!lines.length) {
      render(transcript, h("p", { class: "aa-voice-hint" }, st === "idle"
        ? "Press Start and describe your activity, e.g. “I had a call with Rahul Sharma from ABC Technologies yesterday at 3 PM about the enterprise software deal.”"
        : "Live transcript appears here."));
    } else {
      render(transcript, lines.map((l) =>
        h("div", { class: `aa-line aa-line-${l.role}${l.kind === "error" ? " aa-line-error" : ""}` }, h("span", {}, l.text))));
    }
    transcript.scrollTop = transcript.scrollHeight;
  }, shallow);

  const drawControls = () => {
    const s = useVoice.getState();
    const live = s.status === "ready" || s.status === "connecting";
    const busy = meetingBusy();
    setCtl(startBtn, live ? "Stop" : "Start", s.status === "connecting" ? "spinner" : live ? "x-lg" : "mic", !live && busy, !live);
    setCtl(pauseBtn, s.paused ? "Resume" : "Pause", s.paused ? "play-fill" : "pause-fill", s.status !== "ready");
    setCtl(repeatBtn, "Repeat", "repeat", s.status !== "ready");
    input.disabled = s.status !== "ready";
    input.placeholder = s.status === "ready" ? "Or type a message…" : "Start the assistant to type";
    sendButton.disabled = s.status !== "ready" || !input.value.trim();
    meetingNotice.hidden = !(busy && !live);
  };
  watch(useVoice, (s) => [s.status, s.paused], drawControls, shallow);
  useMeeting.subscribe(drawControls);

  // Active models: from the running session, else from the health check.
  const drawProviders = () => {
    const s = useVoice.getState();
    const speechModel = s.providers?.speech.model || health?.speech.model || "—";
    const llmModel = s.providers?.llm.model || health?.llm.model || "—";
    const engine = health ? ENGINE_NAME[health.tts.provider] : undefined;
    const voiceModel = s.ttsEngine === "piper" && engine ? `${engine} ${health?.tts.model ?? ""}`.trim() : "";
    render(backendState,
      backendUp === false ? icon("wifi-off", "text-danger") : icon("wifi", backendUp ? "text-success" : ""),
      backendUp === false ? " Backend offline" : backendUp ? " Connected" : " Checking…");
    render(models,
      h("span", {}, "Hearing: ", h("b", {}, `Whisper ${speechModel}`)),
      h("span", {}, "Understanding: ", h("b", {}, `Ollama ${llmModel}`)),
      h("span", {}, "Voice: ", h("b", {}, s.ttsOn ? VOICE_LABEL[s.ttsEngine] ?? s.ttsEngine : "Muted"),
        s.ttsOn && voiceModel ? h("span", { class: "aa-muted-sm" }, ` (${voiceModel})`) : null));
    const problem = health && !health.ready ? (!health.llm.ok ? health.llm.detail : health.speech.detail) : null;
    providerProblem.hidden = !problem;
    providerProblem.textContent = problem ?? "";
    const note = s.ttsOn && s.ttsNote && s.ttsEngine !== "piper" ? s.ttsNote : "";
    ttsNote.hidden = !note;
    ttsNote.textContent = note;
  };
  watch(useVoice, (s) => [s.providers, s.ttsEngine, s.ttsNote, s.ttsOn], drawProviders, shallow);

  function startHealth() {
    if (healthTimer) return;
    const run = ++healthAlive;
    const load = () => fetchProviderHealth()
      .then((hlth) => { if (run === healthAlive) { health = hlth; backendUp = true; drawProviders(); } })
      .catch(() => { if (run === healthAlive) { backendUp = false; drawProviders(); } });
    void load();
    healthTimer = setInterval(load, HEALTH_EVERY_MS);
  }
  function stopHealth() {
    healthAlive++;
    if (healthTimer) clearInterval(healthTimer);
    healthTimer = null;
  }
}
