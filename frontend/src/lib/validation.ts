import type { FieldKey, FormValues, Problem } from "../types";
import { FIELD_LABELS, PROGRESS_FIELDS } from "./formSpec";
import { htmlToText } from "./fieldMapping";

export function validateForm(
  v: FormValues,
  formats: string[],
  pendingText: Partial<Record<FieldKey, string>>,
  maxFiles: number,
  strict: boolean,
): Problem[] {
  const problems: Problem[] = [];
  const add = (field: FieldKey, problem: string) => problems.push({ field, label: FIELD_LABELS[field], problem });

  if (!strict) {
    // Relaxed mode: accept any input. Only the file limit is enforced.
    if (v.files.length > maxFiles) add("files", `At most ${maxFiles} files`);
    return problems;
  }

  if (!v.fundClient) {
    add("fund_client", pendingText.fund_client ? `"${pendingText.fund_client}" was typed but not selected from the list` : "Required");
  }
  if (!v.activityFormat) add("activity_format", "Required");
  else if (!formats.includes(v.activityFormat)) add("activity_format", `"${v.activityFormat}" is not an available option`);
  for (const f of ["deal", "companies", "research"] as const) {
    if (pendingText[f]) add(f, `"${pendingText[f]}" was typed but not selected from the list`);
  }
  if (!/^\d{4}-\d{2}-\d{2}$/.test(v.date)) add("date", "Missing or invalid");
  if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(v.time)) add("time", "Missing or invalid");
  if (v.files.length > maxFiles) add("files", `At most ${maxFiles} files`);
  return problems;
}

export function isFilled(field: FieldKey, v: FormValues): boolean {
  switch (field) {
    case "fund_client": return !!v.fundClient;
    case "deal": return !!v.deal;
    case "date": return !!v.date;
    case "time": return !!v.time;
    case "topic": return !!v.topic.trim();
    case "activity_format": return !!v.activityFormat;
    case "companies": return v.companies.length > 0;
    case "research": return v.research.length > 0;
    case "notes": return htmlToText(v.notesHtml).length > 0;
    case "files": return v.files.length > 0;
    default: return false;
  }
}

export function progress(v: FormValues) {
  const filled = PROGRESS_FIELDS.filter((f) => isFilled(f, v)).length;
  return { filled, total: PROGRESS_FIELDS.length, pct: Math.round((filled / PROGRESS_FIELDS.length) * 100) };
}
