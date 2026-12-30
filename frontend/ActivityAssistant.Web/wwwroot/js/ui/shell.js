/**
 * The page shell: the three sections (Activity, Meeting notes, Configuration) live in one
 * page. The menu switches between them without a reload, so a meeting being recorded, or a
 * voice session, keeps running. Each section's address (/ActivityView, /MeetingNotesView,
 * /ConfigurationView) still opens that section directly.
 */
import { $, $$, h, render } from "../core/dom.js";
import { clock } from "../meeting/format.js";
import { isRecording, onElapsed, useMeeting } from "../meeting/meetingRecorder.js";

const TITLES = { activity: "Activity", meetings: "Meeting notes", config: "Configuration" };
const shownHandlers = new Map();   // section -> [handler]
const shownOnce = new Set();
let current = "activity";
let started = false;

/** Runs `handler({ first })` every time `section` is shown (also now, if it is showing). */
export function onSectionShown(section, handler) {
  const list = shownHandlers.get(section) ?? [];
  list.push(handler);
  shownHandlers.set(section, list);
  if (started && section === current) queueMicrotask(() => handler({ first: true }));
}

export function currentSection() {
  return current;
}

export function showSection(section, { push = true } = {}) {
  if (!TITLES[section]) return;
  const first = !shownOnce.has(section);
  current = section;
  for (const el of $$("[data-section]")) el.hidden = el.dataset.section !== section;
  // The voice assistant belongs to the Activity form (its session keeps running while hidden).
  const voice = document.getElementById("voice-root");
  if (voice) voice.hidden = section !== "activity";
  for (const a of $$("[data-section-link]")) {
    const on = a.dataset.sectionLink === section;
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "page");
    else a.removeAttribute("aria-current");
  }
  document.title = `${TITLES[section]} · Activity Assistant`;
  if (push) {
    const link = $(`[data-section-link="${section}"]`);
    if (link && location.pathname !== new URL(link.href).pathname) history.pushState({ section }, "", link.href);
  }
  shownOnce.add(section);
  for (const handler of shownHandlers.get(section) ?? []) handler({ first });
  updateStatus();
}

/** The menu's notices: a meeting being recorded (seen from the other sections), or one that
 *  was interrupted and can be resumed. */
let elapsed = 0;
function updateStatus() {
  const root = document.getElementById("sidebar-status");
  if (!root) return;
  const m = useMeeting.getState();
  const items = [];
  if (isRecording(m) && current !== "meetings") {
    items.push(h("button", { type: "button", class: "aa-pill aa-pill-recording", onclick: () => showSection("meetings") },
      h("span", { class: "aa-rec-dot" }), `Recording meeting · ${clock(elapsed)}`,
      m.reminder !== null ? h("span", { class: "badge text-bg-warning" }, "Continue?") : null));
  }
  if (m.resumable !== null && m.status === "idle" && current !== "meetings") {
    items.push(h("button", { type: "button", class: "aa-pill aa-pill-resume", onclick: () => showSection("meetings") },
      "A meeting recording was interrupted · Resume"));
  }
  render(root, items);
}

function sectionOfPath(path) {
  const p = path.toLowerCase();
  if (p.startsWith("/meetingnotesview")) return "meetings";
  if (p.startsWith("/configurationview")) return "config";
  return "activity";
}

export function initShell(initial) {
  current = TITLES[initial] ? initial : sectionOfPath(location.pathname);
  for (const a of $$("[data-section-link]")) {
    a.addEventListener("click", (e) => {
      if (e.ctrlKey || e.metaKey || e.shiftKey || e.button !== 0) return;   // new tab: the browser opens it
      e.preventDefault();
      showSection(a.dataset.sectionLink);
    });
  }
  window.addEventListener("popstate", (e) => showSection(e.state?.section ?? sectionOfPath(location.pathname), { push: false }));
  history.replaceState({ section: current }, "");
  useMeeting.subscribe(updateStatus);
  onElapsed((s) => { elapsed = s; updateStatus(); });
  started = true;
  showSection(current, { push: false });
}
