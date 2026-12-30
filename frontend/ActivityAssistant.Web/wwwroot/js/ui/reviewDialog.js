/**
 * Review stage (a Bootstrap dialog). Saving happens only from here: the Confirm button, or a
 * spoken confirmation that the backend has verified while this dialog is open (lib/submit.js
 * refuses to save when it is closed).
 */
import { h, icon, render } from "../core/dom.js";
import { shallow, watch } from "../core/store.js";
import { htmlToText } from "../lib/fieldMapping.js";
import { FIELD_LABELS } from "../lib/formSpec.js";
import { submitActivity } from "../lib/submit.js";
import { validateForm } from "../lib/validation.js";
import { useFormStore } from "../state/formStore.js";
import { useUiStore } from "../state/uiStore.js";
import { useVoice } from "../voice/voiceSession.js";
import { focusField } from "./activityForm.js";

const SOURCE_TAG = {
  voice: { text: "AI", cls: "aa-src-ai" },
  manual: { text: "Manual", cls: "aa-src-manual" },
  default: { text: "Default", cls: "aa-src-default" },
};

let saving = false;
let error = null;

function rows(v) {
  const notes = htmlToText(v.notesHtml);
  return [
    ["fund_client", v.fundClient ? `${v.fundClient.label}${v.fundClient.sublabel ? ` (${v.fundClient.sublabel})` : ""}` : ""],
    ["corporate_access", v.corporateAccess ? "Yes" : "No"],
    ["deal", v.deal?.label ?? ""],
    ["date", v.date],
    ["time", v.time],
    ["topic", v.topic],
    ["activity_format", v.activityFormat],
    ["companies", v.companies.map((c) => c.label).join(", ")],
    ["research", v.research.map((c) => c.label).join(", ")],
    ["cc_internal_team", v.ccInternalTeam ? "Yes" : "No"],
    ["files", v.files.map((f) => f.name).join(", ")],
    ["notes", notes.length > 280 ? `${notes.slice(0, 280)}…` : notes],
  ];
}

/** Draws the dialog's content from the current form. Exported for tests. */
export function renderReview(body, confirmButton) {
  const { values: v, sources, pendingText } = useFormStore.getState();
  const meta = useUiStore.getState().meta;
  const clarification = useVoice.getState().clarification;
  const problems = validateForm(v, meta.activity_formats, pendingText, meta.max_files, meta.strict_validation);
  const problemOf = (f) => problems.find((p) => p.field === f)?.problem;
  const notes = htmlToText(v.notesHtml);

  render(body,
    problems.length > 0
      ? h("p", { class: "aa-review-msg aa-review-bad" }, icon("exclamation-circle"), " Resolve the highlighted fields before saving.")
      : h("p", { class: "aa-review-msg aa-review-ok" }, icon("check-circle"),
        ` ${meta.strict_validation ? "All required fields are complete. " : ""}Nothing is saved until you confirm.`),
    h("dl", { class: "aa-review-list" }, rows(v).map(([field, value]) => {
      const problem = problemOf(field);
      const src = sources[field] ? SOURCE_TAG[sources[field]] : null;
      return h("div", { class: `aa-review-row${problem ? " has-problem" : ""}` },
        h("dt", {}, FIELD_LABELS[field], src ? h("span", { class: `aa-src ${src.cls}` }, src.text) : null),
        h("dd", {}, value || h("span", { class: "aa-muted" }, "—"), problem ? h("span", { class: "aa-review-problem" }, problem) : null),
        h("button", {
          type: "button",
          class: "aa-review-edit",
          "aria-label": `Edit ${FIELD_LABELS[field]}`,
          onclick: () => edit(field),
        }, icon("pencil")));
    })),
    clarification ? h("p", { class: "aa-review-msg aa-review-info" }, icon("stars"), ` Unresolved: ${clarification}`) : null,
    notes && sources.notes === "voice"
      ? h("details", { class: "aa-review-details", open: true }, h("summary", {}, "AI-generated notes"), h("p", {}, notes))
      : null,
    h("details", { class: "aa-review-details" },
      h("summary", {}, "Original transcription"),
      h("p", { "data-testid": "review-transcription" }, v.transcription || "Nothing was dictated.")),
    error ? h("p", { class: "aa-review-error", role: "alert" }, error) : null,
  );
  if (confirmButton) {
    confirmButton.disabled = problems.length > 0 || saving;
    confirmButton.querySelector(".spinner-border")?.classList.toggle("d-none", !saving);
  }
}

function edit(field) {
  useUiStore.getState().setReviewOpen(false);
  setTimeout(() => focusField(field), 350);   // after the dialog has closed
}

export function initReviewDialog() {
  const el = document.getElementById("review-modal");
  const body = document.getElementById("review-body");
  const confirm = document.getElementById("review-confirm");
  if (!el || !window.bootstrap) return;
  const modal = window.bootstrap.Modal.getOrCreateInstance(el);
  const redraw = () => { if (useUiStore.getState().reviewOpen) renderReview(body, confirm); };

  confirm.addEventListener("click", async () => {
    saving = true;
    error = null;
    redraw();
    const r = await submitActivity();
    saving = false;
    if (!r.ok) error = r.error;
    redraw();
  });

  // The store decides whether the dialog is open (the voice assistant can open it too).
  watch(useUiStore, (s) => s.reviewOpen, (open) => {
    if (open) {
      error = null;
      renderReview(body, confirm);
      modal.show();
    } else {
      modal.hide();
    }
  });
  el.addEventListener("hidden.bs.modal", () => {
    if (useUiStore.getState().reviewOpen) useUiStore.getState().setReviewOpen(false);
  });

  // Keep the content current while it is open (voice can still change fields).
  watch(useFormStore, (s) => [s.values, s.sources, s.pendingText], redraw, shallow);
  watch(useVoice, (s) => s.clarification, redraw);
  watch(useUiStore, (s) => s.meta, redraw);
}
