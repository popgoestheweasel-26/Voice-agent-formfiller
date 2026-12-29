// The Configuration tab's calls (backend/app/integration/crm_config.py and crm.py).
// The password, when the server asks for one, is kept in memory only: a reload asks again.

export type CrmKind = "clients" | "deals" | "companies" | "research";
export type SecretName = "client_access_key" | "api_key" | "bearer_token";
export type ClientType = "fund" | "exec";

export interface CrmConnection {
  enabled: boolean;
  url: string;
  reg_id: string;
  uuqid: string;
  is_potential: boolean;
  send_files: boolean;
  secrets: Record<SecretName, { set: boolean; ends: string | null }>;
  source: Record<string, "screen" | "env" | "default">;
  token: { expires_at: string; expired: boolean } | null;
  problem: string | null;
  active: boolean;
  file: string;
}

export interface CrmRecord {
  id: string;
  label: string;
  sublabel: string | null;
  crm_id: string | null;
  client_type: ClientType | null;
  added: boolean;   // added on this tab: can be renamed and removed
  fixed: boolean;   // the option's own id is its CRM number
}

export interface ClientList {
  id: string;
  name: string;
  url: string;
  client_type: ClientType;
  method: "GET" | "POST";
  body: string;
  list_path: string;
  id_field: string;
  name_field: string;
  description_field: string;
}

/** A list being edited: id is missing on a new one (the server gives it one). */
export type ClientListSpec = Omit<ClientList, "id"> & { id?: string };

export interface ClientListState {
  ok_at?: string; error?: string | null; error_at?: string | null; total?: number; pages?: number; skipped?: Record<string, number>;
}

export interface ClientSource {
  enabled: boolean;
  key_header: string;
  use_crm_headers: boolean;
  hide_demo_clients: boolean;
  refresh_hours: number;
  lists: ClientList[];
  secret: { set: boolean; ends: string | null };
  source: Record<string, "screen" | "env" | "default">;
  problem: string | null;
  imported: { total: number; fund: number; exec: number };
  state: {
    last_ok_at?: string; last_error?: string | null; last_error_at?: string | null; trigger?: string;
    added?: number; updated?: number; removed?: number; total?: number;
    lists?: Record<string, ClientListState>;
  };
}

export type ClientSourceChange = Partial<Pick<ClientSource, "enabled" | "key_header" | "use_crm_headers" | "hide_demo_clients" | "refresh_hours">>
  & { api_key?: string; lists?: ClientListSpec[] };

export interface ClientListTestEntry {
  id: string;
  name: string;
  url: string;
  client_type: ClientType;
  ok: boolean;
  error?: string;
  found?: number;
  usable?: number;
  pages?: number;
  note?: string | null;
  skipped?: Record<string, number>;
  detected?: { list_path: string; id_field: string; name_field: string; description_field: string };
  fields?: string[];
  first_entry?: string | null;
  sample?: { crm_id: string; label: string; sublabel: string | null }[];
}

export interface ClientListTest {
  ok: boolean;
  error?: string;
  lists: ClientListTestEntry[];
  merged: number;
}

export interface ClientLoadResult {
  added: number; updated: number; removed: number; total: number; duplicates_removed: number;
  lists: { id: string; name: string; ok: boolean; total?: number; pages?: number; skipped?: Record<string, number>; error?: string; kept?: number }[];
}

export type CrmRecords = { problem: string | null; kinds: Record<CrmKind, CrmRecord[]>; imported_clients: number };

export interface CrmConfigData {
  connection: CrmConnection;
  records: CrmRecords;
  clients_source: ClientSource;
  password_required: boolean;
}

export interface CrmDelivery {
  activity_id: string;
  status: "pending" | "sent" | "held" | "failed";
  attempts: number;
  last_error: string | null;
  warning: string | null;
  crm_response: string | null;
  queued_at: string;
  sent_at: string | null;
}

export interface CrmStatus {
  enabled: boolean;
  problem: string | null;
  url: string;
  pending: number;
  sent: number;
  held: number;
  failed: number;
  recent: CrmDelivery[];
}

export type ConnectionChange = Partial<Pick<CrmConnection, "enabled" | "url" | "reg_id" | "uuqid" | "is_potential" | "send_files">>
  & Partial<Record<SecretName, string>>;

export class ConfigError extends Error {
  readonly status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

let password = "";
export function setConfigPassword(value: string): void {
  password = value;
}

async function call<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (init.body) headers["Content-Type"] = "application/json";
  if (password) headers["X-Config-Password"] = password;
  const r = await fetch(path, { ...init, headers });
  if (!r.ok) {
    const body = await r.json().catch(() => null);
    throw new ConfigError(errorText(body?.detail) ?? `The server answered ${r.status}`, r.status);
  }
  return r.json();
}

function errorText(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    // FastAPI's checks of the request body: [{loc: ["body", "crm_id"], msg: "..."}]
    return detail.map((d: { loc?: unknown[]; msg?: string }) => {
      const field = (d.loc ?? []).filter((x) => x !== "body").join(".");
      return field ? `${field}: ${d.msg}` : d.msg;
    }).join("; ");
  }
  return null;
}

const json = (method: string, body: unknown): RequestInit => ({ method, body: JSON.stringify(body) });

export const configApi = {
  access: () => call<{ password_required: boolean }>("/api/crm/config/access"),
  load: () => call<CrmConfigData>("/api/crm/config"),
  saveConnection: (change: ConnectionChange) => call<CrmConnection>("/api/crm/config/connection", json("PUT", change)),
  resetConnection: () => call<CrmConnection>("/api/crm/config/connection", { method: "DELETE" }),
  addRecord: (rec: { kind: CrmKind; label: string; sublabel: string | null; crm_id: string; client_type: ClientType | null }) =>
    call<{ id: string; records: CrmConfigData["records"] }>("/api/crm/config/records", json("POST", rec)),
  changeRecord: (id: string, change: { crm_id?: string | null; client_type?: ClientType | null; label?: string; sublabel?: string | null }) =>
    call<{ records: CrmConfigData["records"] }>(`/api/crm/config/records/${encodeURIComponent(id)}`, json("PUT", change)),
  removeRecord: (id: string) =>
    call<{ records: CrmConfigData["records"] }>(`/api/crm/config/records/${encodeURIComponent(id)}`, { method: "DELETE" }),
  status: () => call<CrmStatus>("/api/crm/status?limit=30"),
  preview: (activityId: string) => call<{ url: string; headers: string[]; warning: string | null; body: unknown }>(
    `/api/crm/preview/${encodeURIComponent(activityId)}`),
  retry: () => call<{ requeued: number }>("/api/crm/retry", { method: "POST" }),
  saveClientSource: (change: ClientSourceChange) => call<ClientSource>("/api/crm/config/clients-source", json("PUT", change)),
  testClientSource: (change: ClientSourceChange) => call<ClientListTest>("/api/crm/config/clients-source/test", json("POST", change)),
  loadClients: () => call<{ result: ClientLoadResult; clients_source: ClientSource; records: CrmRecords }>("/api/crm/config/clients-source/load", { method: "POST" }),
};
