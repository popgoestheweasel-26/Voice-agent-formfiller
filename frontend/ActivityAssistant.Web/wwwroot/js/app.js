/**
 * Entry point of the page. The server draws the form with the backend's settings already in it
 * (#app-meta), so nothing waits for a request before the form can be used.
 */
import { fetchMeta } from "./lib/api.js";
import { useUiStore } from "./state/uiStore.js";
import { configureTts } from "./voice/tts.js";
import { configureBargeIn, configureMic } from "./voice/voiceSession.js";
import { initShell, onSectionShown } from "./ui/shell.js";
import { initToasts } from "./ui/toasts.js";
import { initActivityForm } from "./ui/activityForm.js";
import { initReviewDialog } from "./ui/reviewDialog.js";
import { initVoicePanel } from "./ui/voicePanel.js";
import { guarded } from "./ui/panelGuard.js";

function readJson(id) {
  try {
    return JSON.parse(document.getElementById(id)?.textContent ?? "null");
  } catch {
    return null;
  }
}

function applyMeta(meta) {
  useUiStore.getState().setMeta({ ...useUiStore.getState().meta, ...meta });
  configureTts(meta.tts_engine !== "browser");
  configureBargeIn(meta.barge_in);
  configureMic(meta.mic_sensitivity);
}

const boot = readJson("app-boot") ?? { section: "activity", metaFromBackend: false };
const meta = readJson("app-meta");
if (meta) applyMeta(meta);

// Each part starts on its own: one that fails shows a notice and the others still work (the
// form can always be filled by hand).
const activitySection = document.querySelector('[data-section="activity"]');
initToasts();
void guarded(activitySection, initActivityForm, { replace: false, retry: false });
void guarded(activitySection, initReviewDialog, { replace: false, retry: false });
void guarded(activitySection, initVoicePanel, { replace: false, retry: false });

// Meeting notes and Configuration are set up the first time they are opened.
let meetings = null;
onSectionShown("meetings", () => {
  meetings ??= guarded(document.getElementById("meeting-notes-root"),
    (root) => import("./ui/meetingNotes.js").then((m) => m.mountMeetingNotes(root)));
});
let config = null;
onSectionShown("config", () => {
  config ??= guarded(document.getElementById("config-root"),
    (root) => import("./ui/configPanel.js").then((m) => m.mountConfigPanel(root)));
});

initShell(boot.section);

if (!boot.metaFromBackend) {
  // The backend did not answer while the page was drawn: ask again from here.
  fetchMeta()
    .then((m) => {
      applyMeta(m);
      document.getElementById("backend-offline-banner")?.setAttribute("hidden", "");
    })
    .catch(() => useUiStore.getState().toast("Could not reach the backend. Start it on port 8000.", "error"));
}
