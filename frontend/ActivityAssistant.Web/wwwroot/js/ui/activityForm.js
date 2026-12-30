/**
 * The Activity form. Every control is driven by the form state (state/formStore.js): what the
 * user types and what the assistant fills go through the same store, and the controls show
 * whatever the store holds. Fields filled by voice flash and get a "Voice" badge; fields the
 * assistant asked the user to handle get a note; after the review has been opened once, missing
 * required fields are marked.
 */
import { $, h, icon, render } from "../core/dom.js";
import { shallow, watch } from "../core/store.js";
import { validateForm } from "../lib/validation.js";
import { useFormStore } from "../state/formStore.js";
import { useUiStore } from "../state/uiStore.js";
import { startSession, stopSession, useVoice } from "../voice/voiceSession.js";
import { createCombobox } from "./combobox.js";
import { createNotesEditor } from "./notesEditor.js";

const FIELDS = ["fund_client", "corporate_access", "deal", "date", "time", "topic", "activity_format", "companies",
  "research", "cc_internal_team", "files", "notes"];
const COMBOS = {
  fund_client: { key: "fundClient", kind: "clients" },
  deal: { key: "deal", kind: "deals" },
  companies: { key: "companies", kind: "companies", multiple: true },
  research: { key: "research", kind: "research", multiple: true },
};

let reviewedOnce = false;
const combos = {};
let formatCombo = null;

function setValue(key, value) {
  useFormStore.getState().setValue(key, value);
}

/** Combobox fields, built again if the server switches between strict and relaxed input. */
function buildComboboxes(strict) {
  const free = !strict;
  const values = useFormStore.getState().values;
  for (const [field, c] of Object.entries(COMBOS)) {
    combos[field]?.destroy();
    combos[field] = createCombobox(document.getElementById(`input-${field}`), {
      kind: c.kind,
      multiple: !!c.multiple,
      allowFree: free,
      onChange: (v) => setValue(c.key, v),
      onPendingText: (text) => useFormStore.getState().setPendingText(field, text),
    });
    combos[field].setValue(values[c.key]);
  }
  formatCombo?.destroy();
  const formats = useUiStore.getState().meta.activity_formats;
  const select = document.getElementById("input-activity_format");
  select.dataset.placeholder = free ? "Choose or type a format" : "Choose an option";
  formatCombo = createCombobox(select, {
    options: formats.map((f) => ({ id: f, label: f })),
    allowFree: free,
    onChange: (o) => setValue("activityFormat", o?.label ?? ""),
    onPendingText: (text) => useFormStore.getState().setPendingText("activity_format", text),
  });
  formatCombo.setValue(formatOption(values.activityFormat, formats));
}

function formatOption(value, formats) {
  if (!value) return null;
  return formats.includes(value) ? { id: value, label: value } : { id: `free:${value}`, label: value, sublabel: "Not in list" };
}

/** Shows the store's values in the controls (only where they differ, so typing is never disturbed). */
function showValues(v, prev) {
  if (!prev || v.fundClient !== prev.fundClient) combos.fund_client?.setValue(v.fundClient);
  if (!prev || v.deal !== prev.deal) combos.deal?.setValue(v.deal);
  if (!prev || v.companies !== prev.companies) combos.companies?.setValue(v.companies);
  if (!prev || v.research !== prev.research) combos.research?.setValue(v.research);
  if (!prev || v.activityFormat !== prev.activityFormat) {
    formatCombo?.setValue(formatOption(v.activityFormat, useUiStore.getState().meta.activity_formats));
  }
  const date = $("#input-date");
  if (date.value !== v.date) date.value = v.date;
  const time = $("#input-time");
  if (time.value !== v.time) time.value = v.time;
  const topic = $("#input-topic");
  if (topic.value !== v.topic) topic.value = v.topic;
  $("#input-corporate_access").checked = v.corporateAccess;
  $("#input-cc_internal_team").checked = v.ccInternalTeam;
  if (!prev || v.files !== prev.files) showFiles(v.files);
  if (!prev || v.transcription !== prev.transcription) {
    const t = $("#transcription");
    if (v.transcription) t.textContent = v.transcription;
    else render(t, h("span", { class: "aa-empty" }, "Your spoken words appear here, verbatim, while the voice assistant is on."));
  }
}

function showFiles(files) {
  const max = useUiStore.getState().meta.max_files;
  $("#files-count").textContent = `${files.length} / ${max} files`;
  $("#files-chosen").textContent = files.length ? `${files.length} file${files.length > 1 ? "s" : ""} chosen` : "No file chosen";
  $("#choose-files").disabled = files.length >= max;
  $("#files-empty").hidden = files.length > 0;
  render($("#file-list"), files.map((f) =>
    h("li", { class: "aa-file" },
      f.name, " ", h("span", { class: "aa-muted" }, `(${Math.ceil(f.size / 1024)} KB)`),
      h("button", {
        type: "button",
        class: "aa-file-remove",
        "aria-label": `Remove ${f.name}`,
        onclick: () => setValue("files", useFormStore.getState().values.files.filter((x) => x !== f)),
      }, icon("x")))));
}

function addFiles(list) {
  if (!list?.length) return;
  const files = useFormStore.getState().values.files;
  const max = useUiStore.getState().meta.max_files;
  const names = new Set(files.map((f) => f.name));
  const next = [...files];
  for (const f of list) {
    if (names.has(f.name)) continue;   // the same name once only (also within one choice)
    names.add(f.name);
    next.push(f);
  }
  if (next.length > max) useUiStore.getState().toast(`Only ${max} files can be attached; extra files were ignored.`, "warning");
  setValue("files", next.slice(0, max));
}

/** Voice badge + flash, the assistant's attention note, and missing-field marks. */
function showFieldStates() {
  const form = useFormStore.getState();
  const ui = useUiStore.getState();
  const problems = reviewedOnce
    ? validateForm(form.values, ui.meta.activity_formats, form.pendingText, ui.meta.max_files, ui.meta.strict_validation)
    : [];
  for (const field of FIELDS) {
    const shell = document.getElementById(`field-${field}`);
    if (!shell) continue;
    const filledAt = form.voiceFilledAt[field];
    const badge = shell.querySelector(".aa-voice-badge");
    if (badge) badge.hidden = !filledAt;
    if (filledAt && shell.dataset.flashedAt !== String(filledAt)) {
      shell.dataset.flashedAt = String(filledAt);
      const target = shell.querySelector(".aa-control") ?? shell;
      target.classList.remove("aa-flash");
      void target.offsetWidth;            // restart the animation
      target.classList.add("aa-flash");
    }
    const attention = form.attention[field];
    const missing = problems.find((p) => p.field === field);
    const typedNotChosen = !ui.meta.strict_validation ? null
      : (COMBOS[field] || field === "activity_format") && form.pendingText[field] ? "Select an option from the list — typed text is not saved." : null;
    shell.classList.toggle("is-missing", !!missing);
    shell.classList.toggle("needs-attention", !!attention && !missing);
    const note = shell.querySelector(".aa-note");
    if (!note) continue;
    const text = attention ?? (missing ? missing.problem : typedNotChosen);
    note.hidden = !text;
    note.className = `aa-note ${attention ? "aa-note-attention" : missing ? "aa-note-missing" : "aa-note-hint"}`;
    if (text) render(note, attention ? icon("exclamation-triangle") : null, attention ? " " : "", text);
  }
}

function showLastSaved(saved) {
  const box = $("#last-saved");
  box.classList.toggle("d-none", !saved);
  if (saved) box.querySelector("span").textContent = `Activity ${saved.id} saved. The form has been reset for the next activity.`;
}

export function initActivityForm() {
  const form = useFormStore.getState();
  buildComboboxes(useUiStore.getState().meta.strict_validation);

  // Plain inputs and checkboxes.
  $("#input-date").addEventListener("change", (e) => setValue("date", e.target.value));
  $("#input-time").addEventListener("change", (e) => setValue("time", e.target.value));
  $("#input-topic").addEventListener("input", (e) => setValue("topic", e.target.value));
  $("#input-corporate_access").addEventListener("change", (e) => setValue("corporateAccess", e.target.checked));
  $("#input-cc_internal_team").addEventListener("change", (e) => setValue("ccInternalTeam", e.target.checked));

  // Files.
  const fileInput = $("#input-files");
  $("#choose-files").addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", () => {
    addFiles(fileInput.files);
    fileInput.value = "";
  });

  // Notes: the store holds the HTML; voice updates (and resets) bump notesVersion.
  const editor = createNotesEditor($("#notes-editor"), {
    placeholder: $("#notes-editor").dataset.placeholder,
    onChange: (html) => setValue("notesHtml", html),
  });
  editor.setHtml(form.values.notesHtml);
  watch(useFormStore, (s) => s.notesVersion, () => editor.setHtml(useFormStore.getState().values.notesHtml));

  // Notes / Transcription tabs follow the UI store (and set it when clicked).
  for (const [tab, id] of [["notes", "#tab-notes"], ["transcription", "#tab-transcription"]]) {
    $(id).addEventListener("shown.bs.tab", () => useUiStore.getState().setNotesTab(tab));
  }
  watch(useUiStore, (s) => s.notesTab, (tab) => {
    const btn = $(tab === "transcription" ? "#tab-transcription" : "#tab-notes");
    if (!btn.classList.contains("active") && window.bootstrap) window.bootstrap.Tab.getOrCreateInstance(btn).show();
  });

  // The microphone button starts or stops the voice assistant.
  $("#form-mic").addEventListener("click", () => {
    const status = useVoice.getState().status;
    if (status === "ready" || status === "connecting") void stopSession();
    else void startSession();
  });
  watch(useVoice, (s) => s.status, (status) => {
    const on = status === "ready" || status === "connecting";
    const btn = $("#form-mic");
    btn.classList.toggle("is-on", on);
    btn.title = on ? "Stop voice assistant" : "Fill this form by voice";
    btn.setAttribute("aria-label", btn.title);
    render(btn, icon(on ? "mic-mute" : "mic"));
  });

  $("#open-review").addEventListener("click", () => useUiStore.getState().setReviewOpen(true));

  // Store -> controls.
  let prev = null;
  watch(useFormStore, (s) => s.values, (v) => {
    showValues(v, prev);
    prev = v;
  });
  watch(useFormStore, (s) => [s.voiceFilledAt, s.attention, s.pendingText, s.values], showFieldStates, shallow);
  watch(useUiStore, (s) => s.reviewOpen, (open) => {
    if (open) reviewedOnce = true;   // after a review has been opened once, keep marking missing fields
    showFieldStates();
  });
  watch(useUiStore, (s) => s.lastSaved, showLastSaved);
  watch(useUiStore, (s) => s.meta, (meta, old) => {
    if (old && (meta.strict_validation !== old.strict_validation || meta.activity_formats !== old.activity_formats)) {
      buildComboboxes(meta.strict_validation);
    }
    $("#input-topic").maxLength = meta.strict_validation ? 200 : 2000;
    showFiles(useFormStore.getState().values.files);
    showFieldStates();
  });
}

/** Moves to a field and focuses its control (used by the review's edit buttons). */
export function focusField(field) {
  const shell = document.getElementById(`field-${field}`);
  if (!shell) return;
  shell.scrollIntoView({ behavior: "smooth", block: "center" });
  if (COMBOS[field]) combos[field]?.focus();
  else if (field === "activity_format") formatCombo?.focus();
  else if (field === "notes") shell.querySelector("[contenteditable=true]")?.focus();
  else shell.querySelector("input, button")?.focus();
}
