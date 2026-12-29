import type { FieldKey } from "../types";

export const FIELD_LABELS: Record<FieldKey, string> = {
  fund_client: "Fund Client / Company Exec",
  corporate_access: "Corporate Access",
  deal: "Tag a Deal",
  date: "Date",
  time: "Time",
  topic: "Topic",
  activity_format: "Activity Format",
  companies: "Companies Discussed",
  research: "Research Discussed",
  cc_internal_team: "Cc Internal Team",
  files: "Select Files",
  notes: "Notes",
};

export const REQUIRED_FIELDS: FieldKey[] = ["fund_client", "activity_format"];

/** Fallback until /api/meta loads; the backend's form_spec.py is the source of truth. */
// The real list comes from GET /api/meta (backend/app/form_spec.py); this copy is used until it loads.
export const DEFAULT_ACTIVITY_FORMATS = ["Call", "Email", "Meeting In-Person", "Meeting Online", "Model", "Bespoke"];
export const MAX_FILES = 5;

/** Toast shown when voice fills a field. */
export const VOICE_TOASTS: Record<FieldKey, string> = {
  fund_client: "Client identified",
  corporate_access: "Corporate Access updated",
  deal: "Deal tagged",
  date: "Date updated",
  time: "Time updated",
  topic: "Topic populated",
  activity_format: "Activity format set",
  companies: "Companies updated",
  research: "Research updated",
  cc_internal_team: "Cc Internal Team updated",
  files: "Files updated",
  notes: "Notes generated",
};

/** Fields that count towards the completion indicator. */
export const PROGRESS_FIELDS: FieldKey[] = [
  "fund_client",
  "activity_format",
  "topic",
  "date",
  "time",
  "companies",
  "research",
  "notes",
];
