export type OptionKind = "clients" | "deals" | "companies" | "research";

/** A real catalog option. Autocomplete fields only ever hold these, never free text. */
export interface Option {
  id: string;
  label: string;
  sublabel?: string | null;
}

export type FieldKey =
  | "fund_client"
  | "corporate_access"
  | "deal"
  | "date"
  | "time"
  | "topic"
  | "activity_format"
  | "companies"
  | "research"
  | "cc_internal_team"
  | "files"
  | "notes";

export type FieldSource = "default" | "voice" | "manual";

export interface FormValues {
  fundClient: Option | null;
  corporateAccess: boolean;
  deal: Option | null;
  date: string; // YYYY-MM-DD
  time: string; // HH:MM (24h)
  topic: string;
  activityFormat: string;
  companies: Option[];
  research: Option[];
  ccInternalTeam: boolean;
  files: File[];
  notesHtml: string;
  transcription: string;
}

/** Resolved patch sent by the backend after it has matched every value to a real option. */
export interface FieldPatch {
  fund_client?: Option;
  deal?: Option;
  corporate_access?: boolean;
  cc_internal_team?: boolean;
  date?: string;
  time?: string;
  topic?: string;
  activity_format?: string;
  companies_add?: Option[];
  companies_remove?: string[];
  research_add?: Option[];
  research_remove?: string[];
  notes_html?: string;
  notes_mode?: "append" | "replace";
  clear?: Array<"fund_client" | "deal" | "topic" | "companies" | "research" | "notes">;
}

/** Form as reported to the backend (snake_case, mirrors backend FormSnapshot). */
export interface FormSnapshot {
  fund_client: Option | null;
  corporate_access: boolean;
  deal: Option | null;
  date: string;
  time: string;
  topic: string;
  activity_format: string;
  companies: Option[];
  research: Option[];
  cc_internal_team: boolean;
  notes_html: string;
  notes_text: string;
  files: string[];
  sources: Partial<Record<FieldKey, FieldSource>>;
}

export interface Meta {
  activity_formats: string[];
  required_fields: FieldKey[];
  field_labels: Record<FieldKey, string>;
  max_files: number;
  max_file_bytes: number;
  /** false: the form accepts any input (free-text options, any format, nothing required). */
  strict_validation: boolean;
  tts_engine: "kokoro" | "piper" | "browser";
  /** Default for talking over the assistant: off | low | normal | high. */
  barge_in?: string;
  mic_sensitivity?: string;
}

export interface ProviderHealth {
  ready: boolean;
  speech: { provider: string; ok: boolean; detail: string; model?: string; device?: string };
  llm: { provider: string; ok: boolean; detail: string; model?: string; base_url?: string };
  tts: { provider: string; ok: boolean; detail: string; model?: string };
}

export interface Problem {
  field: FieldKey;
  label: string;
  problem: string;
}
