import { saveActivity } from "./api";
import { validateForm } from "./validation";
import { useFormStore } from "../state/formStore";
import { useUiStore } from "../state/uiStore";

export type SubmitOutcome = { ok: true; id: string } | { ok: false; error: string };

/** The only path that saves an activity. Called from the review dialog's confirm button,
 *  or by the voice session after the backend has verified an explicit spoken confirmation. */
export async function submitActivity(): Promise<SubmitOutcome> {
  const ui = useUiStore.getState();
  const form = useFormStore.getState();
  if (!ui.reviewOpen) return { ok: false, error: "the review screen is not open" };
  const problems = validateForm(form.values, ui.meta.activity_formats, form.pendingText, ui.meta.max_files, ui.meta.strict_validation);
  if (problems.length) {
    return { ok: false, error: problems.map((p) => `${p.label}: ${p.problem}`).join("; ") };
  }
  try {
    const saved = await saveActivity(form.values);
    ui.setLastSaved(saved);
    ui.setReviewOpen(false);
    ui.toast("Activity saved", "success");
    form.reset();
    return { ok: true, id: saved.id };
  } catch (e) {
    const error = e instanceof Error ? e.message : String(e);
    ui.toast(`Save failed: ${error}`, "error");
    return { ok: false, error };
  }
}
