/**
 * The Meeting notes screen (port of the React MeetingNotes component).
 *
 * Left: the recorder (start, live clock, reminders, microphone status and level, reconnecting,
 * resume after a reload, notices) and the list of past meetings. Right: the live transcript
 * while recording, or the meeting picked on the left (summary in sections A–F, editable; raw
 * transcript; copy, downloads, summarise again, delete).
 *
 * Everything is drawn from the meeting store (`useMeeting`) with small, separate updates: the
 * microphone level only moves its bar, the clock only changes its text, and the live
 * transcript only adds the new lines.
 */
import { h, icon, render, show } from "../core/dom.js";
import { shallow, watch } from "../core/store.js";
import { audioUrl, deleteMeeting, getMeeting, listMeetings, saveSummary, summarizeMeeting } from "../meeting/api.js";
import {
  NO_DECISIONS, NOT_SPECIFIED, clock, download, duration, lineTimes, meetingTitle, slug, summaryMarkdown, transcriptText,
} from "../meeting/format.js";
import {
  checkMicPermission, continueMeeting, discardResumable, dismissNotice, endMeeting, isRecording, onElapsed,
  resumeAfterReload, retryMicrophone, startMeeting, useMeeting,
} from "../meeting/meetingRecorder.js";
import { useUiStore } from "../state/uiStore.js";

const STATUS_LABEL = {
  recording: "Recording",
  transcribing: "Transcribing",
  summarizing: "Writing summary",
  done: "Summary ready",
  failed: "Summary failed",
  interrupted: "Interrupted",
};
const ACTIVE = ["recording", "transcribing", "summarizing"];
const TASK_STATUSES = ["Agreed", "Requested", "Open", "Done"];

const toast = (message, tone) => useUiStore.getState().toast(message, tone);
const errorText = (e) => (e instanceof Error ? e.message : String(e));
const spinner = () => h("span", { class: "spinner-border spinner-border-sm mt-spin", "aria-hidden": "true" });
const isLive = (status) => status === "recording" || status === "ending" || status === "reconnecting";

function when(iso, dateStyle) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? String(iso ?? "") : d.toLocaleString([], { dateStyle, timeStyle: "short" });
}

/** Redraws part of the screen without losing the keyboard focus: the focused element is
 *  focused again if it survived, or its replacement with the same `data-fk` key. */
function keepFocus(container, draw) {
  const active = document.activeElement;
  const inside = !!active && active !== document.body && container.contains(active);
  const key = inside ? active.getAttribute("data-fk") : null;
  draw();
  if (!inside || document.activeElement === active) return;
  if (active.isConnected && container.contains(active)) { active.focus({ preventScroll: true }); return; }
  if (key) [...container.querySelectorAll("[data-fk]")].find((e) => e.getAttribute("data-fk") === key)?.focus({ preventScroll: true });
}

/** scrollIntoView, ignoring what it returns (current Chrome returns a Promise). */
function scrollTo(el, block) {
  try {
    const r = el?.scrollIntoView?.({ block });
    if (r && typeof r.catch === "function") r.catch(() => undefined);
  } catch { /* only cosmetic */ }
}

function transcriptLine(g, { id = false, highlight = false } = {}) {
  return h("li", { id: id ? `line-${g.idx}` : null, class: `mt-line${highlight ? " mt-line-highlight" : ""}`, tabindex: highlight ? "-1" : null },
    h("span", { class: "mt-line-time" }, clock(g.start_s)),
    h("span", { class: g.text === "[unclear]" ? "mt-line-text mt-unclear" : "mt-line-text" }, g.text));
}

// ======================================================================== screen
/**
 * Draws the screen into `root` and keeps it up to date. Returns a function that removes it
 * (and stops all its updates).
 */
export function mountMeetingNotes(root) {
  if (!root) return () => {};
  root.__mtUnmount?.();
  const cleanups = [];
  let alive = true;
  let items = [];
  let selected = null;
  let recording = isRecording();
  let detail = null;

  const recorder = createRecorder(cleanups);
  const listEl = h("ul", { class: "mt-list" });
  const emptyEl = h("p", { class: "mt-empty" }, "No meetings recorded yet.");
  const past = h("section", { class: "mt-past", "aria-label": "Past meetings" },
    h("h2", { class: "mt-heading" }, "Meetings"), emptyEl, listEl);
  const live = createLiveTranscript(cleanups);
  const main = h("div", { class: "mt-main" }, live.el);
  render(root, h("div", { class: "mt-grid" }, h("div", { class: "mt-side" }, recorder, past), main));

  function refresh() {
    listMeetings()
      .then((list) => { if (!alive) return; items = Array.isArray(list) ? list : []; drawList(); })
      .catch(() => { if (alive) toast("Could not load meetings. Is the backend running?", "error"); });
  }

  function select(id) {
    if (selected === id) return;
    selected = id;
    drawList();
    drawMain();
  }

  function drawList() {
    show(emptyEl, items.length === 0);
    keepFocus(listEl, () => render(listEl, items.map((m) => {
      const warn = m.status === "failed" || m.status === "interrupted";
      const current = selected === m.id;
      return h("li", {},
        h("button", {
          type: "button",
          class: `mt-item${current ? " is-selected" : ""}`,
          "data-fk": `meeting-${m.id}`,
          "aria-current": current ? "true" : null,
          disabled: recording && m.status === "recording",
          onclick: () => select(m.id),
        },
        h("span", { class: "mt-item-title" }, meetingTitle(m)),
        h("span", { class: "mt-item-meta" },
          h("span", {}, when(m.created_at, "medium")),
          h("span", {}, `· ${duration(m.recorded_s)}`),
          h("span", { class: warn ? "mt-warn-text" : null }, `· ${STATUS_LABEL[m.status] ?? m.status}`))));
    })));
  }

  /** The right side: the meeting picked on the left, or the live transcript. */
  function drawMain() {
    const want = selected && !recording ? selected : null;
    if (detail && detail.id !== want) {
      detail.destroy();
      detail.el.remove();
      detail = null;
    }
    if (want && !detail) {
      detail = createDetail(want, {
        onChanged: refresh,
        onDeleted: () => { selected = null; drawList(); drawMain(); refresh(); },
      });
      main.append(detail.el);
    }
    live.setVisible(!want);
  }

  refresh();
  void checkMicPermission();
  cleanups.push(watch(useMeeting, (s) => s.lastEndedId, (id) => {
    if (id) { select(id); refresh(); }
  }));
  cleanups.push(watch(useMeeting, isRecording, (rec) => {
    recording = rec;
    if (rec) selected = null;
    drawList();
    drawMain();
  }));

  const unmount = () => {
    if (!alive) return;
    alive = false;
    for (const off of cleanups) off();
    detail?.destroy();
    detail = null;
    root.replaceChildren();
    delete root.__mtUnmount;
  };
  root.__mtUnmount = unmount;
  return unmount;
}

// ====================================================================== recorder
function createRecorder(cleanups) {
  let elapsed = 0;

  // A recording that was going on when the page was reloaded.
  const resumeBox = h("div", { class: "mt-resume", role: "alert", hidden: true },
    h("p", { class: "mt-resume-text" },
      "A recording was in progress when this page was reloaded. It is still running on the server for a few minutes."),
    h("div", { class: "mt-row" },
      h("button", { type: "button", class: "btn btn-aa mt-btn mt-btn-record", onclick: () => void resumeAfterReload() }, "Resume recording"),
      h("button", { type: "button", class: "btn btn-light btn-aa mt-btn", onclick: () => void resumeAfterReload(true) }, "End it & summarise"),
      h("button", { type: "button", class: "mt-link", onclick: () => discardResumable() }, "Dismiss")));

  // Before recording.
  const titleInput = h("input", {
    type: "text", class: "aa-input", maxlength: "200", placeholder: "Meeting title (optional)", "aria-label": "Meeting title", autocomplete: "off",
  });
  const micStatus = h("p", { class: "mt-note", "data-testid": "mic-status" });
  const reminderNote = h("span", {});
  const form = h("form", {
    class: "mt-form", hidden: true,
    onsubmit: (e) => { e.preventDefault(); void startMeeting(titleInput.value); },
  },
  titleInput,
  h("button", { type: "submit", class: "btn btn-aa mt-btn-record mt-block" }, icon("circle-fill", "mt-small-icon"), "Start recording"),
  micStatus,
  h("p", { class: "mt-note" }, icon("lock", "mt-ok"),
    h("span", {}, "Private: recorded, transcribed and summarised on this server. Nothing is sent anywhere else.")),
  h("p", { class: "mt-note" }, icon("bell"), reminderNote));

  const connecting = h("div", { class: "mt-connecting", role: "status", hidden: true }, spinner(), h("span", {}, "Starting…"));

  // While recording.
  const indicator = h("span", { class: "mt-indicator-slot" });
  const clockEl = h("span", { class: "mt-clock", "data-testid": "meeting-clock" }, clock(0));
  const stateLabel = h("span", { class: "mt-state" });
  const statusText = h("p", { class: "mt-status-text" });
  const llmWarning = h("p", { class: "mt-amber-text", hidden: true },
    "The summary model is not running. The meeting is still recorded; summarise it later.");
  const micWarningSlot = h("div", {});
  const statusEl = h("div", { class: "mt-status", role: "status" }, statusText, llmWarning, micWarningSlot);
  const meterBar = h("div", { class: "mt-meter-bar" });
  const meterTrack = h("div", {
    class: "mt-meter-track", role: "meter", "aria-label": "Microphone level", "aria-valuemin": "0", "aria-valuemax": "100", "aria-valuenow": "0",
  }, meterBar);
  const meter = h("div", { class: "mt-meter" }, icon("mic"), meterTrack);
  const reminderSlot = h("div", {});
  const nextReminderText = h("span", {});
  const nextReminder = h("p", { class: "mt-note mt-note-inline" }, icon("clock"), nextReminderText);
  const endIcon = h("span", { class: "mt-icon-slot", "aria-hidden": "true" });
  const endButton = h("button", { type: "button", class: "btn btn-dark btn-aa mt-block", onclick: () => endMeeting() },
    endIcon, "End meeting & summarise");
  const liveBlock = h("div", { class: "mt-live", hidden: true },
    h("div", { class: "mt-clock-row" }, indicator, clockEl, stateLabel),
    statusEl, meter, reminderSlot, nextReminder, endButton,
    h("p", { class: "mt-tiny" }, "Keep this tab open. Your screen stays on while recording."));

  const noticeSlot = h("div", {});

  const el = h("section", { class: "mt-panel mt-recorder", "aria-label": "Meeting recorder" },
    h("h2", { class: "mt-recorder-title" }, icon("mic", "mt-accent"), "Record a meeting"),
    resumeBox, form, connecting, liveBlock, noticeSlot);

  const updateNextReminder = () => {
    const every = useMeeting.getState().reminderS;
    const next = every > 0 ? every - (Math.floor(elapsed) % every) : 0; // whole seconds, in step with the clock
    nextReminderText.textContent = `Next reminder in ${clock(next)}`;
  };

  cleanups.push(watch(useMeeting, (s) => ({ status: s.status, resumable: s.resumable }), ({ status, resumable }) => {
    const live = isLive(status);
    show(resumeBox, !!resumable && status === "idle");
    show(form, !live && status !== "connecting");
    show(connecting, status === "connecting");
    show(liveBlock, live);
    stateLabel.textContent = status === "reconnecting" ? "Reconnecting" : status === "ending" ? "Ending" : "Recording";
    render(indicator, status === "reconnecting"
      ? h("i", { class: "bi bi-wifi-off mt-amber-icon", role: "img", "aria-label": "Reconnecting" })
      : h("span", { class: "mt-rec", role: "img", "aria-label": "Recording" }, h("span", { class: "mt-rec-ping" }), h("span", { class: "mt-rec-dot" })));
    endButton.disabled = status === "ending";
    render(endIcon, status === "ending" ? spinner() : icon("stop-fill"));
  }, shallow));

  cleanups.push(watch(useMeeting, (s) => s.mic, (mic) => {
    const text = {
      granted: "Microphone: allowed",
      prompt: "Microphone: the browser will ask for permission",
      denied: "Microphone: blocked. Allow it in the browser's site settings.",
      unknown: "Microphone: the browser will ask for permission",
    }[mic] ?? "Microphone: the browser will ask for permission";
    micStatus.classList.toggle("mt-error-text", mic === "denied");
    render(micStatus, mic === "denied" ? icon("mic-mute") : icon("mic", mic === "granted" ? "mt-ok" : ""), h("span", {}, text));
  }));

  cleanups.push(watch(useMeeting, (s) => s.reminderS, (reminderS) => {
    reminderNote.textContent = `Every ${Math.round(reminderS / 60)} minutes you'll hear a beep and be asked whether to continue. Recording carries on either way.`;
    updateNextReminder();
  }));

  cleanups.push(watch(useMeeting, (s) => ({
    pending: s.pending, lines: s.segments.length, status: s.status, llmOk: s.models?.llmOk ?? true,
  }), ({ pending, lines, status, llmOk }) => {
    let text = `Listening · ${lines} line${lines === 1 ? "" : "s"} transcribed`;
    if (pending === 1) text = `Transcribing… · ${lines} lines so far`;
    if (pending > 1) text = `Transcription is catching up (${pending} parts waiting) · ${lines} lines so far`;
    if (status === "reconnecting") text = "Connection lost: still recording here, reconnecting…";
    statusText.textContent = text;
    statusText.classList.toggle("mt-amber-text", pending > 1 || status === "reconnecting");
    show(llmWarning, !llmOk);
  }, shallow));

  cleanups.push(watch(useMeeting, (s) => s.micWarning, (warning) => {
    render(micWarningSlot, warning ? h("p", { class: "mt-micwarn", role: "alert", "data-testid": "mic-warning" },
      icon("mic-mute"), h("span", {}, warning),
      warning.includes("Retry") && h("button", { type: "button", class: "mt-mini-btn", onclick: () => retryMicrophone() }, "Retry")) : null);
  }));

  // The level meter moves several times a second: only its width changes.
  cleanups.push(watch(useMeeting, (s) => s.micLevel, (level) => {
    const pct = Math.min(100, Math.round((Number(level) || 0) * 400));
    meterBar.style.width = `${pct}%`;
    meterTrack.setAttribute("aria-valuenow", String(pct));
  }));

  cleanups.push(watch(useMeeting, (s) => s.reminder, (reminder) => {
    show(nextReminder, !reminder);
    render(reminderSlot, reminder ? reminderBanner(reminder) : null);
  }));

  cleanups.push(watch(useMeeting, (s) => ({ notice: s.notice, error: s.error }), ({ notice, error }) => {
    render(noticeSlot, notice || error
      ? h("div", { class: `mt-notice ${error ? "mt-notice-error" : "mt-notice-warning"}`, role: "alert" },
        h("span", { class: "mt-grow" }, error ?? notice),
        h("button", { type: "button", class: "mt-x", "aria-label": "Dismiss", onclick: () => dismissNotice() }, icon("x-lg")))
      : null);
  }, shallow));

  cleanups.push(onElapsed((seconds) => {
    elapsed = seconds;
    clockEl.textContent = clock(seconds);
    updateNextReminder();
  }));

  return el;
}

function reminderBanner(reminder) {
  return h("div", { class: "mt-reminder", role: "alertdialog", "aria-labelledby": "meeting-reminder" },
    h("p", { id: "meeting-reminder", class: "mt-reminder-msg" }, icon("bell"), h("span", {}, reminder.message)),
    reminder.stopsInS != null && h("p", { class: "mt-reminder-sub" },
      `The recording stops at the maximum length in ${clock(reminder.stopsInS)}.`),
    h("div", { class: "mt-row" },
      h("button", { type: "button", class: "btn btn-dark btn-aa mt-btn", onclick: () => continueMeeting() }, "Continue recording"),
      h("button", { type: "button", class: "btn btn-light btn-aa mt-btn", onclick: () => endMeeting() }, "End meeting & summarise")),
    h("p", { class: "mt-reminder-sub mt-tiny" }, "Recording continues while this is shown. You can also say “continue recording”."));
}

// =============================================================== live transcript
function createLiveTranscript(cleanups) {
  const empty = h("p", { class: "mt-empty" });
  // Not an aria-live region on purpose: a screen reader reading every line aloud during the
  // meeting would be picked up by the microphone and end up in the transcript.
  const list = h("ol", { class: "mt-lines", hidden: true });
  const el = h("section", { class: "mt-panel", "aria-label": "Live transcript" },
    h("div", { class: "mt-panel-head" },
      h("h2", { class: "mt-heading" }, "Live transcript"),
      h("span", { class: "mt-tag" }, "Raw: exactly as heard")),
    empty, list);
  const rows = new Map(); // segment idx -> { li, seg }
  let visible = true;

  const scrollToEnd = () => { if (visible) scrollTo(list.lastElementChild, "end"); };

  /** Brings the list in line with `segments`, touching only the lines that changed. */
  function sync(segments) {
    const keep = new Set(segments.map((g) => g.idx));
    for (const [idx, row] of rows) {
      if (!keep.has(idx)) { row.li.remove(); rows.delete(idx); }
    }
    segments.forEach((g, i) => {
      let row = rows.get(g.idx);
      if (!row) {
        row = { li: transcriptLine(g), seg: g };
        rows.set(g.idx, row);
      } else if (row.seg !== g && (row.seg.text !== g.text || row.seg.start_s !== g.start_s)) {
        const li = transcriptLine(g);
        row.li.replaceWith(li);
        row.li = li;
      }
      row.seg = g;
      const at = list.children[i];
      if (at !== row.li) list.insertBefore(row.li, at ?? null);
    });
  }

  const updateEmpty = () => {
    const { segments, status } = useMeeting.getState();
    show(empty, segments.length === 0);
    show(list, segments.length > 0);
    empty.textContent = status === "recording"
      ? "Listening… lines appear a few seconds after people pause."
      : "Start a recording, or pick a meeting on the left.";
  };

  cleanups.push(watch(useMeeting, (s) => s.segments, (segments) => {
    sync(segments);
    updateEmpty();
    scrollToEnd();
  }));
  cleanups.push(watch(useMeeting, (s) => s.status, updateEmpty));

  return {
    el,
    setVisible(v) {
      if (v === visible) return;
      visible = v;
      show(el, v);
      scrollToEnd();
    },
  };
}

// ================================================================ saved meeting
function createDetail(id, { onChanged, onDeleted }) {
  const el = h("article", { class: "mt-panel mt-detail", "aria-label": "Meeting" });
  let m = null;
  let mKey = "";
  let tab = "summary";
  let highlight = [];
  let editing = false;
  let editor = null;
  let checkOpen = false;
  let prevStatus = null;
  let timer = null;
  let alive = true;

  const headerSlot = h("div", {});
  const bannerSlot = h("div", {});
  let bannerKey = null;
  const tabs = {};
  const tablist = h("div", { class: "mt-tabs", role: "tablist", "aria-label": "Meeting views" });
  for (const [k, label, badge] of [["summary", "Summary", "AI"], ["transcript", "Transcript", "raw"]]) {
    const count = h("span", { class: "mt-tab-count" });
    const button = h("button", {
      type: "button", role: "tab", id: `mt-tab-${k}`, "aria-controls": "mt-tabpanel", class: "mt-tab",
      onclick: () => selectTab(k),
      onkeydown: (e) => {
        if (e.key !== "ArrowLeft" && e.key !== "ArrowRight" && e.key !== "Home" && e.key !== "End") return;
        e.preventDefault();
        const next = k === "summary" ? "transcript" : "summary";
        const to = e.key === "Home" ? "summary" : e.key === "End" ? "transcript" : next;
        selectTab(to);
        tabs[to].button.focus();
      },
    }, label, h("span", { class: `mt-badge ${k === "summary" ? "mt-badge-ai" : "mt-badge-raw"}` }, badge), k === "transcript" ? count : null);
    tabs[k] = { button, count };
    tablist.append(button);
  }
  const panel = h("div", { class: "mt-tabpanel", role: "tabpanel", id: "mt-tabpanel" });

  const load = () => getMeeting(id)
    .then((next) => { if (alive) setMeeting(next); })
    .catch((e) => { if (alive) toast(errorText(e), "error"); });

  function setMeeting(next) {
    const key = JSON.stringify(next);
    const changed = key !== mKey || !m;
    const first = !m;
    m = next;
    mKey = key;
    if (prevStatus && prevStatus !== m.status) onChanged();
    prevStatus = m.status;
    if (timer) clearTimeout(timer);
    timer = ACTIVE.includes(m.status) ? setTimeout(load, 2500) : null; // follow transcription and summary progress
    if (first) render(el, headerSlot, bannerSlot, tablist, panel);
    if (changed) drawAll();
  }

  const busy = () => ACTIVE.includes(m.status);

  function drawAll() {
    drawHeader();
    drawBanners();
    drawTabs();
    drawPanel();
  }

  function drawHeader() {
    const title = meetingTitle(m);
    const b = busy();
    const btn = (key, iconName, text, onclick, danger = false) => h("button", {
      type: "button", class: `btn btn-light btn-aa mt-btn${danger ? " mt-btn-danger" : ""}`, "data-fk": key, onclick,
    }, icon(iconName), text);
    keepFocus(headerSlot, () => render(headerSlot, h("header", { class: "mt-detail-head" },
      h("h2", { class: "mt-detail-title" }, title),
      h("div", { class: "mt-detail-meta" }, `${when(m.created_at, "full")} · ${duration(m.recorded_s)} · ${m.segments.length} lines`),
      h("div", { class: "mt-actions" },
        m.summary && !editing && btn("copy", "clipboard", "Copy summary", copy),
        m.summary && !editing && btn("md", "download", "Summary (.md)",
          () => download(`${slug(title)}-summary.md`, summaryMarkdown(m), "text/markdown")),
        m.segments.length > 0 && btn("txt", "file-earmark-text", "Transcript (.txt)",
          () => download(`${slug(title)}-transcript.txt`, transcriptText(m.segments))),
        m.has_audio && h("a", { href: audioUrl(m.id), download: true, class: "btn btn-light btn-aa mt-btn", "data-fk": "wav" },
          icon("file-earmark-music"), "Recording (.wav)"),
        m.summary && !b && !editing && btn("edit", "pencil", "Edit summary", startEditing),
        !b && !editing && m.segments.length > 0 && btn("again", "arrow-clockwise", m.summary ? "Summarise again" : "Summarise", resummarize),
        !b && !editing && btn("delete", "trash", "Delete", remove, true)))));
  }

  function drawBanners() {
    let key = "";
    let content = null;
    if (busy()) {
      const text = m.status === "recording" ? "Still recording." : m.status === "transcribing"
        ? `Transcribing the last part${m.pending ? ` (${m.pending} left)` : ""}…`
        : "Writing and checking the summary… You can leave this page; it carries on.";
      key = `busy:${text}`;
      content = h("div", { class: "mt-banner mt-banner-busy", role: "status" }, spinner(), h("span", {}, text));
    } else if (m.status === "failed" || m.status === "interrupted") {
      const text = `${m.error ?? "The server stopped during this meeting. The transcript up to that point is saved."}${m.summary ? " The summary below is from an earlier run." : ""}`;
      const action = m.segments.length > 0 ? (m.summary ? "Try again" : "Summarise") : "";
      key = `fail:${text}:${action}`;
      content = h("div", { class: "mt-banner mt-banner-warning", role: "alert" },
        icon("exclamation-triangle"), h("span", { class: "mt-grow" }, text),
        action && h("button", { type: "button", class: "mt-banner-btn", "data-fk": "retry", onclick: resummarize }, action));
    }
    if (key === bannerKey) return;
    bannerKey = key;
    keepFocus(bannerSlot, () => render(bannerSlot, content));
  }

  function drawTabs() {
    for (const [k, { button, count }] of Object.entries(tabs)) {
      const on = tab === k;
      button.setAttribute("aria-selected", String(on));
      button.tabIndex = on ? 0 : -1;
      button.classList.toggle("is-active", on);
      count.textContent = String(m.segments.length);
    }
    panel.setAttribute("aria-labelledby", `mt-tab-${tab}`);
  }

  function drawPanel() {
    if (tab === "summary") {
      if (editing && m.summary) {
        editor ??= createEditor(m.summary, { onSave: save, onCancel: stopEditing });
        keepFocus(panel, () => render(panel, editor));
        return;
      }
      render(panel, m.summary
        ? summaryView(m, showLines, { get: () => checkOpen, set: (v) => { checkOpen = v; } })
        : h("p", { class: "mt-panel-empty" }, busy() ? "The summary will appear here." : "No summary yet."));
      return;
    }
    const oldList = panel.querySelector(".mt-lines");
    const scroll = oldList ? oldList.scrollTop : 0;
    render(panel, h("div", { class: "mt-transcript" },
      h("p", { class: "mt-note" }, h("span", {}, "The raw transcript, exactly as transcribed. ",
        h("em", {}, "[unclear]"), " marks speech that could not be understood.")),
      m.segments.length === 0
        ? h("p", { class: "mt-empty" }, "No speech was transcribed.")
        : h("ol", { class: "mt-lines" }, m.segments.map((g) => transcriptLine(g, { id: true, highlight: highlight.includes(g.idx) })))));
    const list = panel.querySelector(".mt-lines");
    if (list && scroll) list.scrollTop = scroll;
  }

  function scrollToHighlight() {
    if (tab !== "transcript" || !highlight.length) return;
    const line = panel.querySelector(`[id="line-${highlight[0]}"]`);
    if (!line) return;
    line.focus?.({ preventScroll: true });
    scrollTo(line, "center");
  }

  function selectTab(k) {
    if (!m) return;
    const changed = tab !== k;
    tab = k;
    if (changed) {
      if (k !== "summary") checkOpen = false;
      drawTabs();
      drawPanel();
    }
    if (changed) scrollToHighlight();
  }

  function showLines(lines) {
    highlight = lines;
    tab = "transcript";
    checkOpen = false;
    drawTabs();
    drawPanel();
    scrollToHighlight();
  }

  function startEditing() {
    tab = "summary";
    editing = true;
    editor = null;
    checkOpen = false;
    drawHeader();
    drawTabs();
    drawPanel();
    panel.querySelector("#ed-title")?.focus();
  }

  function stopEditing() {
    editing = false;
    editor = null;
    drawHeader();
    drawPanel();
    headerSlot.querySelector('[data-fk="edit"]')?.focus();
  }

  function resummarize() {
    summarizeMeeting(m.id).then(load).catch((e) => toast(errorText(e), "error"));
  }

  function copy() {
    const text = summaryMarkdown(m);
    const clip = navigator.clipboard;
    if (!clip?.writeText) { toast("Could not copy", "error"); return; }
    clip.writeText(text).then(() => toast("Summary copied", "success"), () => toast("Could not copy", "error"));
  }

  async function remove() {
    const title = meetingTitle(m);
    const meetingId = m.id;
    const question = `Delete “${title}”, its transcript, summary${m.has_audio ? " and audio" : ""}? This cannot be undone.`;
    if (!(await confirmDelete(question))) return;
    deleteMeeting(meetingId).then(() => { if (alive) onDeleted(); }).catch((e) => toast(errorText(e), "error"));
  }

  function save(summary) {
    saveSummary(m.id, summary)
      .then(() => {
        if (!alive) return;
        toast("Summary saved", "success");
        stopEditing();
        load();
        onChanged();
      })
      .catch((e) => toast(errorText(e), "error"));
  }

  render(el, h("div", { class: "mt-loading", role: "status" }, spinner(), h("span", {}, "Loading…")));
  load();

  return {
    id,
    el,
    destroy() {
      alive = false;
      if (timer) clearTimeout(timer);
      timer = null;
    },
  };
}

/** Asks before deleting: a SweetAlert2 dialog when the page has it, else the browser's. */
async function confirmDelete(text) {
  const Swal = globalThis.Swal;
  if (Swal && typeof Swal.fire === "function") {
    const r = await Swal.fire({
      title: "Delete this meeting?", text, icon: "warning", showCancelButton: true, focusCancel: true,
      confirmButtonText: "Delete", cancelButtonText: "Cancel", confirmButtonColor: "#b91c1c",
    });
    return !!r?.isConfirmed;
  }
  return window.confirm(text);
}

// ===================================================================== summary
function summaryView(m, onShowLines, checkState) {
  const s = m.summary;
  const src = (lines) => sources(m.segments, lines ?? [], onShowLines);
  const empty = (text) => h("p", { class: "mt-section-empty" }, text);
  const items = (list, muted = false) => h("ul", { class: `mt-bullets${muted ? " mt-muted-list" : ""}` },
    list.map((x) => h("li", {}, x.text, " ", src(x.lines))));

  return h("div", { class: "mt-summary", "data-testid": "meeting-summary" },
    (s.warnings ?? []).map((w) => h("p", { class: "mt-summary-warning" }, icon("info-circle"), h("span", {}, w))),

    section("A", "Meeting overview", icon("bullseye", "mt-accent"),
      h("p", { class: "mt-overview" }, s.overview || h("span", { class: "mt-faint" }, "No overview.")),
      s.outcome && h("p", { class: "mt-outcome" }, h("span", { class: "mt-strong" }, "Outcome:"), " ", s.outcome)),

    section("B", "Key discussion points", icon("lightbulb", "mt-amber-icon"),
      s.topics.length === 0 ? empty("No discussion points were recorded.") : h("div", { class: "mt-topics" },
        s.topics.map((t) => h("div", { class: "mt-topic" },
          h("h4", { class: "mt-topic-title" }, t.title),
          h("ul", { class: "mt-bullets" }, t.points.map((p) => h("li", {}, p.text, " ", src(p.lines)))))))),

    section("C", "Decisions made", icon("check-circle", "mt-ok"),
      s.decisions.length === 0 ? empty(NO_DECISIONS) : items(s.decisions),
      s.proposals.length > 0 && h("div", { class: "mt-proposals" },
        h("p", { class: "mt-caps" }, "Proposed, not confirmed"),
        items(s.proposals, true))),

    section("D", "Action items", icon("list-check", "mt-accent"),
      s.action_items.length === 0 ? empty("No action items were recorded.") : h("div", { class: "mt-table-wrap" },
        h("table", { class: "mt-table" },
          h("thead", {}, h("tr", {},
            h("th", { scope: "col" }, "Task"), h("th", { scope: "col" }, "Assigned to"),
            h("th", { scope: "col" }, "Deadline"), h("th", { scope: "col" }, "Status"))),
          h("tbody", {}, s.action_items.map((a) => h("tr", {},
            h("td", { class: "mt-task-cell" }, a.task, " ", src(a.lines)),
            h("td", {}, a.owner ?? unset()),
            h("td", {}, a.deadline ?? unset()),
            h("td", {}, statusBadge(a.status)))))))),

    section("E", "Pending questions / follow-ups", icon("question-circle", "mt-sky"),
      s.questions.length === 0 ? empty("None recorded.") : items(s.questions)),

    section("F", "Important notes", icon("sticky", "mt-faint"),
      s.notes.length === 0 ? empty("None.") : items(s.notes)),

    checkReport(s, checkState));
}

function section(letter, title, sectionIcon, ...children) {
  return h("section", { class: "mt-section", "aria-label": title },
    h("h3", { class: "mt-section-title" }, sectionIcon, h("span", { class: "mt-faint" }, `${letter}.`), " ", title),
    children);
}

const unset = () => h("span", { class: "mt-faint" }, NOT_SPECIFIED);

function statusBadge(status) {
  const tone = status === "Agreed" ? "mt-st-agreed" : status === "Requested" ? "mt-st-requested" : "mt-st-other";
  const tip = status === "Agreed" ? "Someone said they would do it"
    : status === "Requested" ? "Someone was asked; no answer was recorded"
      : "A need was mentioned; nobody took it on";
  return h("span", { title: tip, class: `mt-status-badge ${tone}` }, status);
}

/** Time links to the transcript lines a statement is based on. */
function sources(segments, lines, onShow) {
  const at = lineTimes(segments, lines).slice(0, 2);
  if (!at.length) return null;
  const times = at.map((x) => clock(x.start_s)).join(", ");
  return h("button", {
    type: "button", class: "mt-src", title: at.map((x) => `“${x.text}”`).join("\n"),
    "aria-label": `${times}: show in the transcript`, onclick: () => onShow(lines),
  }, times);
}

function checkReport(s, state) {
  const c = s.check ?? { kept: 0, removed: [], changed: [] };
  const removed = c.removed ?? [];
  const changed = c.changed ?? [];
  const n = removed.length + changed.length;
  const box = h("div", { class: "mt-check" });
  const draw = () => {
    const open = state.get();
    keepFocus(box, () => render(box,
      h("p", { class: "mt-check-line" }, icon("shield-check", "mt-ok"),
        h("span", {},
          `${s.edited ? "Edited by hand. " : ""}Written by the local model${s.model ? ` (${s.model})` : ""} and checked against the transcript: `
          + `${c.kept} statements kept${removed.length ? `, ${removed.length} removed as unsupported` : ""}${changed.length ? `, ${changed.length} corrected` : ""}.`),
        n > 0 && h("button", {
          type: "button", class: "mt-link-btn", "data-fk": "check", "aria-expanded": String(open), "aria-controls": "mt-check-details",
          onclick: () => { state.set(!open); draw(); },
        }, `${open ? "Hide" : "Show"} details`)),
      open && h("ul", { class: "mt-check-list", id: "mt-check-details" },
        removed.map((r) => h("li", {}, h("span", { class: "mt-error-text" }, "Removed"), ` “${r.text}”: ${r.reason}.`)),
        changed.map((r) => h("li", {}, h("span", { class: "mt-amber-text" }, "Corrected"), ` “${r.text}”: ${r.change}.`))),
      h("p", { class: "mt-faint mt-check-foot" }, "Check before sharing. Click a time to see the words it is based on.")));
  };
  draw();
  return box;
}

// ====================================================================== editor
const toLines = (items) => (items ?? []).map((i) => i.text).join("\n");

function fromLines(text, before) {
  const keep = new Map((before ?? []).map((b) => [b.text, b.lines]));
  return text.split("\n").map((t) => t.trim()).filter(Boolean).map((t) => ({ text: t, lines: keep.get(t) ?? [] }));
}

function createEditor(initial, { onSave, onCancel }) {
  const s = JSON.parse(JSON.stringify(initial));
  const texts = {
    decisions: toLines(initial.decisions), proposals: toLines(initial.proposals),
    questions: toLines(initial.questions), notes: toLines(initial.notes),
    topics: initial.topics.map((t) => toLines(t.points)),
  };
  const label = (text, forId) => h("label", { class: "mt-label", for: forId }, text);
  const listArea = (key) => h("textarea", {
    id: `ed-${key}`, class: "aa-input mt-area", rows: "3", value: texts[key], oninput: (e) => { texts[key] = e.target.value; },
  });

  const topicsEl = h("div", {});
  const drawTopics = () => render(topicsEl, s.topics.map((t, i) => h("div", { class: "mt-edit-topic" },
    h("input", {
      type: "text", class: "aa-input mt-edit-topic-title", "aria-label": `Topic ${i + 1} title`, value: t.title,
      oninput: (e) => { s.topics[i].title = e.target.value; },
    }),
    h("textarea", {
      class: "aa-input mt-area", rows: "3", "aria-label": `Topic ${i + 1} points`, value: texts.topics[i] ?? "",
      oninput: (e) => { texts.topics[i] = e.target.value; },
    }))));

  const tasksEl = h("div", { class: "mt-edit-tasks" });
  const drawTasks = () => render(tasksEl, s.action_items.map((a, i) => {
    const status = h("select", {
      class: "aa-input", "aria-label": `Status ${i + 1}`, onchange: (e) => { a.status = e.target.value; },
    }, [...TASK_STATUSES, ...(TASK_STATUSES.includes(a.status) ? [] : [a.status])].map((x) => h("option", { value: x }, x)));
    status.value = a.status;
    return h("div", { class: "mt-edit-task" },
      h("input", { type: "text", class: "aa-input", "aria-label": `Task ${i + 1}`, value: a.task, oninput: (e) => { a.task = e.target.value; } }),
      h("input", {
        type: "text", class: "aa-input", "aria-label": `Assigned to ${i + 1}`, placeholder: NOT_SPECIFIED, value: a.owner ?? "",
        oninput: (e) => { a.owner = e.target.value; },
      }),
      h("input", {
        type: "text", class: "aa-input", "aria-label": `Deadline ${i + 1}`, placeholder: NOT_SPECIFIED, value: a.deadline ?? "",
        oninput: (e) => { a.deadline = e.target.value; },
      }),
      status,
      h("button", {
        type: "button", class: "mt-x mt-x-danger", "aria-label": `Remove task ${i + 1}`,
        onclick: () => {
          s.action_items.splice(i, 1);
          drawTasks();
          (tasksEl.querySelector(`[aria-label="Remove task ${Math.min(i + 1, s.action_items.length)}"]`) ?? addTask).focus();
        },
      }, icon("x-lg")));
  }));
  const addTask = h("button", {
    type: "button", class: "mt-add",
    onclick: () => {
      s.action_items.push({ task: "", owner: null, deadline: null, status: "Agreed", lines: [] });
      drawTasks();
      tasksEl.querySelector(`[aria-label="Task ${s.action_items.length}"]`)?.focus();
    },
  }, icon("plus"), "Add action item");

  const submit = () => onSave({
    ...s,
    topics: s.topics.map((t, i) => ({ title: t.title, points: fromLines(texts.topics[i] ?? "", initial.topics[i]?.points ?? []) })),
    decisions: fromLines(texts.decisions, initial.decisions),
    proposals: fromLines(texts.proposals, initial.proposals),
    questions: fromLines(texts.questions, initial.questions),
    notes: fromLines(texts.notes, initial.notes),
    action_items: s.action_items.filter((a) => a.task.trim())
      .map((a) => ({ ...a, owner: a.owner?.trim() || null, deadline: a.deadline?.trim() || null })),
  });

  drawTopics();
  drawTasks();

  return h("form", { class: "mt-editor", "aria-label": "Edit summary", onsubmit: (e) => { e.preventDefault(); submit(); } },
    h("p", { class: "mt-note" }, "One item per line. Your edits are saved as typed."),
    h("div", {}, label("Title", "ed-title"),
      h("input", { id: "ed-title", type: "text", class: "aa-input", maxlength: "200", value: s.title, oninput: (e) => { s.title = e.target.value; } })),
    h("div", {}, label("A. Meeting overview", "ed-overview"),
      h("textarea", { id: "ed-overview", class: "aa-input mt-area", rows: "3", value: s.overview, oninput: (e) => { s.overview = e.target.value; } }),
      h("input", {
        type: "text", class: "aa-input mt-mt", "aria-label": "Outcome", placeholder: "Outcome (only if one was reached)", value: s.outcome ?? "",
        oninput: (e) => { s.outcome = e.target.value || null; },
      })),
    h("div", { role: "group", "aria-labelledby": "ed-topics-label" },
      h("span", { class: "mt-label", id: "ed-topics-label" }, "B. Key discussion points"),
      topicsEl,
      h("button", {
        type: "button", class: "mt-add",
        onclick: () => {
          s.topics.push({ title: "New topic", points: [] });
          texts.topics.push("");
          drawTopics();
          topicsEl.querySelector(`[aria-label="Topic ${s.topics.length} title"]`)?.focus();
        },
      }, icon("plus"), "Add topic")),
    [["decisions", "C. Decisions made"], ["proposals", "Proposed, not confirmed"]].map(([k, l]) =>
      h("div", {}, label(l, `ed-${k}`), listArea(k))),
    h("div", { role: "group", "aria-labelledby": "ed-tasks-label" },
      h("span", { class: "mt-label", id: "ed-tasks-label" }, "D. Action items"),
      tasksEl,
      addTask),
    [["questions", "E. Pending questions / follow-ups"], ["notes", "F. Important notes"]].map(([k, l]) =>
      h("div", {}, label(l, `ed-${k}`), listArea(k))),
    h("div", { class: "mt-row" },
      h("button", { type: "submit", class: "btn btn-dark btn-aa" }, icon("save"), "Save summary"),
      h("button", { type: "button", class: "btn btn-light btn-aa", onclick: () => onCancel() }, "Cancel")));
}
