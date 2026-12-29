import type { FormValues, Meta, Option, OptionKind, ProviderHealth } from "../types";

export async function fetchProviderHealth(): Promise<ProviderHealth> {
  const r = await fetch("/api/providers/health");
  if (!r.ok) throw new Error(`health: ${r.status}`);
  return r.json();
}

export async function fetchMeta(): Promise<Meta> {
  const r = await fetch("/api/meta");
  if (!r.ok) throw new Error(`meta: ${r.status}`);
  return r.json();
}

export async function searchOptions(kind: OptionKind, q: string, signal?: AbortSignal, limit = 20): Promise<Option[]> {
  const r = await fetch(`/api/options/${kind}?q=${encodeURIComponent(q)}&limit=${limit}`, { signal });
  if (!r.ok) throw new Error(`search: ${r.status}`);
  return r.json();
}

export async function saveActivity(v: FormValues): Promise<{ id: string; created_at: string }> {
  const body = new FormData();
  body.append(
    "activity",
    JSON.stringify({
      fund_client: v.fundClient,
      corporate_access: v.corporateAccess,
      deal: v.deal,
      date: v.date,
      time: v.time,
      topic: v.topic,
      activity_format: v.activityFormat,
      companies: v.companies,
      research: v.research,
      cc_internal_team: v.ccInternalTeam,
      notes_html: v.notesHtml,
      transcription: v.transcription,
    }),
  );
  for (const f of v.files) body.append("files", f, f.name);
  const r = await fetch("/api/activities", { method: "POST", body });
  if (!r.ok) {
    const detail = await r.json().catch(() => null);
    const problems = detail?.detail?.problems as { label: string; problem: string }[] | undefined;
    throw new Error(problems ? problems.map((p) => `${p.label}: ${p.problem}`).join("; ") : `Save failed (${r.status})`);
  }
  return r.json();
}
