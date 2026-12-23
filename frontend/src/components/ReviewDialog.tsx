import { AlertCircle, CheckCircle2, Loader2, Pencil, Sparkles, X } from "lucide-react";
import { useState } from "react";
import { htmlToText } from "../lib/fieldMapping";
import { FIELD_LABELS } from "../lib/formSpec";
import { submitActivity } from "../lib/submit";
import { validateForm } from "../lib/validation";
import { useFormStore } from "../state/formStore";
import { useUiStore } from "../state/uiStore";
import type { FieldKey } from "../types";

/** Review stage. Saving happens only from here: the Confirm button, or a spoken
 *  confirmation that the backend has verified while this dialog is open. */
export function ReviewDialog() {
  const open = useUiStore((s) => s.reviewOpen);
  const setOpen = useUiStore((s) => s.setReviewOpen);
  const meta = useUiStore((s) => s.meta);
  const v = useFormStore((s) => s.values);
  const sources = useFormStore((s) => s.sources);
  const pendingText = useFormStore((s) => s.pendingText);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (!open) return null;

  const problems = validateForm(v, meta.activity_formats, pendingText, meta.max_files, meta.strict_validation);
  const problemOf = (f: FieldKey) => problems.find((p) => p.field === f)?.problem;
  const notes = htmlToText(v.notesHtml);
  const rows: [FieldKey, string][] = [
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

  function edit(field: FieldKey) {
    setOpen(false);
    setTimeout(() => {
      const el = document.getElementById(`field-${field}`);
      el?.scrollIntoView({ behavior: "smooth", block: "center" });
      el?.querySelector<HTMLElement>("input, select, [contenteditable=true], button")?.focus();
    }, 50);
  }

  async function confirm() {
    setSaving(true);
    setError(null);
    const r = await submitActivity();
    setSaving(false);
    if (!r.ok) setError(r.error);
  }

  return (
    <div className="fixed inset-0 z-40 grid place-items-center bg-slate-900/40 p-4" role="dialog" aria-modal="true" aria-labelledby="review-title">
      <div className="flex max-h-[90vh] w-full max-w-2xl flex-col rounded-xl bg-white shadow-2xl">
        <div className="flex items-center justify-between border-b px-6 py-4">
          <h2 id="review-title" className="text-lg font-semibold">Review activity</h2>
          <button onClick={() => setOpen(false)} aria-label="Close review" className="rounded p-1 hover:bg-slate-100"><X size={18} /></button>
        </div>
        <div className="overflow-auto px-6 py-4">
          {problems.length > 0 ? (
            <p className="mb-4 flex items-start gap-2 rounded-md bg-red-50 px-3 py-2 text-sm text-red-700">
              <AlertCircle size={16} className="mt-0.5 shrink-0" /> Resolve the highlighted fields before saving.
            </p>
          ) : (
            <p className="mb-4 flex items-center gap-2 rounded-md bg-emerald-50 px-3 py-2 text-sm text-emerald-700">
              <CheckCircle2 size={16} /> {meta.strict_validation ? "All required fields are complete. " : ""}Nothing is saved until you confirm.
            </p>
          )}
          <dl className="divide-y">
            {rows.map(([field, value]) => {
              const problem = problemOf(field);
              return (
                <div key={field} className={`flex items-start gap-4 py-2.5 ${problem ? "bg-red-50/60" : ""}`}>
                  <dt className="w-48 shrink-0 text-sm font-medium text-slate-600">
                    {FIELD_LABELS[field]}
                    {sources[field] === "voice" && <Sparkles size={12} className="ml-1 inline text-violet-600" aria-label="filled by voice" />}
                  </dt>
                  <dd className="flex-1 whitespace-pre-wrap text-sm text-slate-900">
                    {value || <span className="text-slate-400">—</span>}
                    {problem && <span className="block text-xs text-red-600">{problem}</span>}
                  </dd>
                  <button onClick={() => edit(field)} className="rounded p-1 text-slate-500 hover:bg-slate-100" aria-label={`Edit ${FIELD_LABELS[field]}`}>
                    <Pencil size={14} />
                  </button>
                </div>
              );
            })}
          </dl>
          {error && <p className="mt-3 text-sm text-red-600">{error}</p>}
        </div>
        <div className="flex justify-end gap-3 border-t px-6 py-4">
          <button onClick={() => setOpen(false)} className="rounded-md border px-4 py-2 text-sm hover:bg-slate-50">Keep editing</button>
          <button
            onClick={confirm}
            disabled={problems.length > 0 || saving}
            className="inline-flex items-center gap-2 rounded-md bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-40"
          >
            {saving && <Loader2 size={14} className="animate-spin" />} Confirm &amp; Save
          </button>
        </div>
      </div>
    </div>
  );
}
