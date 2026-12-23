/**
 * Field-mapping layer: applies a resolved voice patch to the form values.
 *
 * Pure functions so the mapping can be unit-tested. Each patch key maps to exactly one
 * form field (never "the focused field"); keys not in the patch leave their field
 * untouched. After applying, `verifyPatch` re-reads the new values to confirm each field
 * holds what was intended, and only verified fields are reported as applied.
 */
import type { FieldKey, FieldPatch, FormValues, Option } from "../types";

export interface PatchOutcome {
  values: FormValues;
  applied: FieldKey[];
  added: Partial<Record<"companies" | "research", Option[]>>;
  failed: { field: FieldKey; reason: string }[];
}

const isEmptyHtml = (html: string) => htmlToText(html).trim() === "";

function mergeOptions(current: Option[], add: Option[] = [], removeIds: string[] = []) {
  const removed = current.filter((o) => !removeIds.includes(o.id));
  const seen = new Set(removed.map((o) => o.id));
  const added: Option[] = [];
  for (const o of add) {
    if (!seen.has(o.id)) {
      seen.add(o.id);
      added.push(o);
    }
  }
  return { list: [...removed, ...added], added };
}

export function applyPatch(values: FormValues, patch: FieldPatch): PatchOutcome {
  const next: FormValues = { ...values };
  const touched = new Set<FieldKey>();
  const added: PatchOutcome["added"] = {};

  for (const field of patch.clear ?? []) {
    touched.add(field);
    if (field === "fund_client") next.fundClient = null;
    if (field === "deal") next.deal = null;
    if (field === "topic") next.topic = "";
    if (field === "companies") next.companies = [];
    if (field === "research") next.research = [];
    if (field === "notes") next.notesHtml = "";
  }

  if (patch.fund_client) { next.fundClient = patch.fund_client; touched.add("fund_client"); }
  if (patch.deal) { next.deal = patch.deal; touched.add("deal"); }
  if (typeof patch.corporate_access === "boolean") { next.corporateAccess = patch.corporate_access; touched.add("corporate_access"); }
  if (typeof patch.cc_internal_team === "boolean") { next.ccInternalTeam = patch.cc_internal_team; touched.add("cc_internal_team"); }
  if (patch.date !== undefined) { next.date = patch.date; touched.add("date"); }
  if (patch.time !== undefined) { next.time = patch.time; touched.add("time"); }
  if (patch.topic !== undefined) { next.topic = patch.topic; touched.add("topic"); }
  if (patch.activity_format !== undefined) { next.activityFormat = patch.activity_format; touched.add("activity_format"); }

  if (patch.companies_add || patch.companies_remove) {
    const r = mergeOptions(next.companies, patch.companies_add, patch.companies_remove);
    next.companies = r.list;
    added.companies = r.added;
    touched.add("companies");
  }
  if (patch.research_add || patch.research_remove) {
    const r = mergeOptions(next.research, patch.research_add, patch.research_remove);
    next.research = r.list;
    added.research = r.added;
    touched.add("research");
  }

  if (patch.notes_html) {
    next.notesHtml =
      patch.notes_mode === "replace" || isEmptyHtml(next.notesHtml)
        ? patch.notes_html
        : next.notesHtml + patch.notes_html;
    touched.add("notes");
  }

  const failed = verifyPatch(next, patch, [...touched]);
  const failedSet = new Set(failed.map((f) => f.field));
  return { values: next, applied: [...touched].filter((f) => !failedSet.has(f)), added, failed };
}

/** Confirms each touched field now holds the intended value. */
export function verifyPatch(v: FormValues, patch: FieldPatch, touched: FieldKey[], allowedFormats?: string[]) {
  const failed: { field: FieldKey; reason: string }[] = [];
  const fail = (field: FieldKey, reason: string) => failed.push({ field, reason });
  for (const field of touched) {
    switch (field) {
      case "fund_client":
        if (patch.fund_client && v.fundClient?.id !== patch.fund_client.id) fail(field, "client not selected");
        break;
      case "deal":
        if (patch.deal && v.deal?.id !== patch.deal.id) fail(field, "deal not selected");
        break;
      case "date":
        if (!/^\d{4}-\d{2}-\d{2}$/.test(v.date)) fail(field, "invalid date");
        break;
      case "time":
        if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(v.time)) fail(field, "invalid time");
        break;
      case "activity_format":
        if (allowedFormats && !allowedFormats.includes(v.activityFormat)) fail(field, "not an available option");
        break;
      case "companies":
        for (const o of patch.companies_add ?? []) if (!v.companies.some((c) => c.id === o.id)) fail(field, `${o.label} missing`);
        break;
      case "research":
        for (const o of patch.research_add ?? []) if (!v.research.some((c) => c.id === o.id)) fail(field, `${o.label} missing`);
        break;
      case "notes":
        if (patch.notes_html && !v.notesHtml.includes(patch.notes_html)) fail(field, "notes not written");
        break;
    }
  }
  return failed;
}

const ENTITIES: Record<string, string> = { "&amp;": "&", "&lt;": "<", "&gt;": ">", "&quot;": '"', "&#39;": "'", "&nbsp;": " " };

export function htmlToText(html: string): string {
  return html
    .replace(/<\/(p|li|h\d|blockquote)>|<br\s*\/?>/gi, "\n")
    .replace(/<li>/gi, "• ")
    .replace(/<[^>]+>/g, "")
    .replace(/&[a-z#0-9]+;/gi, (e) => ENTITIES[e] ?? e)
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}
