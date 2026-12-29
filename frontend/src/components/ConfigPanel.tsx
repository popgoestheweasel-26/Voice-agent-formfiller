import {
  AlertTriangle, CheckCircle2, Eye, EyeOff, Loader2, Lock, Plus, RefreshCw, RotateCcw, Save, Send, Trash2,
} from "lucide-react";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import {
  ConfigError, configApi, setConfigPassword,
  type ClientList, type ClientListSpec, type ClientListState, type ClientListTest, type ClientListTestEntry,
  type ClientSource, type ClientSourceChange, type ClientType, type ConnectionChange,
  type CrmConfigData, type CrmConnection, type CrmKind, type CrmRecord, type CrmRecords, type CrmStatus, type SecretName,
} from "../lib/configApi";
import { useUiStore } from "../state/uiStore";
import { clearOptionCache } from "./Combobox";

const KINDS: { kind: CrmKind; label: string; one: string }[] = [
  { kind: "clients", label: "Fund clients / execs", one: "client" },
  { kind: "deals", label: "Deals", one: "deal" },
  { kind: "companies", label: "Companies", one: "company" },
  { kind: "research", label: "Research", one: "research item" },
];
const CRM_FIELD: Record<CrmKind, string> = { clients: "IdFrep / IdComprep", deals: "IdDeal", companies: "IdCompanies", research: "IdProducts" };
const SECRETS: SecretName[] = ["client_access_key", "api_key", "bearer_token"];
const NO_SECRETS: Record<SecretName, string> = { client_access_key: "", api_key: "", bearer_token: "" };
const NOT_CLEARED: Record<SecretName, boolean> = { client_access_key: false, api_key: false, bearer_token: false };

const box = "w-full rounded-md border border-slate-300 bg-white px-3 py-2 text-base text-slate-900 outline-none placeholder:text-slate-400 focus:border-slate-600 focus:ring-1 focus:ring-slate-600 disabled:bg-slate-50 disabled:text-slate-500 md:text-sm";
const btn = "inline-flex items-center justify-center gap-2 rounded-md px-3 py-2 text-sm font-medium disabled:cursor-not-allowed disabled:opacity-50";
const primary = `${btn} bg-slate-900 text-white hover:bg-slate-800`;
const secondary = `${btn} bg-white text-slate-700 ring-1 ring-slate-300 hover:bg-slate-50`;

const message = (e: unknown) => (e instanceof Error ? e.message : String(e));
const when = (iso: string) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });

export function ConfigPanel() {
  const [phase, setPhase] = useState<"loading" | "locked" | "ready" | "error">("loading");
  const [lockError, setLockError] = useState<string | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [data, setData] = useState<CrmConfigData | null>(null);
  const [connVersion, setConnVersion] = useState(0);
  const [clientsVersion, setClientsVersion] = useState(0);
  const [statusKey, setStatusKey] = useState(0);

  const load = useCallback(async (triedPassword = false) => {
    try {
      setData(await configApi.load());
      setPhase("ready");
      setLockError(null);
    } catch (e) {
      if (e instanceof ConfigError && e.status === 401) {
        setPhase("locked");
        setLockError(triedPassword ? e.message : null);
      } else {
        setLoadError(message(e));
        setPhase("error");
      }
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  if (phase === "loading") {
    return <p className="flex items-center gap-2 p-7 text-sm text-slate-500"><Loader2 size={16} className="animate-spin" /> Loading the settings…</p>;
  }
  if (phase === "locked") {
    return <Unlock error={lockError} onUnlock={(pw) => { setConfigPassword(pw); return load(true); }} />;
  }
  if (phase === "error" || !data) {
    return (
      <div className="space-y-3 p-7">
        <p className="flex items-center gap-2 text-sm text-red-700"><AlertTriangle size={16} /> Could not load the settings: {loadError}</p>
        <button className={secondary} onClick={() => { setPhase("loading"); void load(); }}><RefreshCw size={15} /> Try again</button>
      </div>
    );
  }

  const changed = () => setStatusKey((k) => k + 1);
  return (
    <div className="space-y-6 p-6">
      {!data.password_required && (
        <p className="flex items-start gap-2 rounded-md bg-amber-50 px-4 py-3 text-sm text-amber-900 ring-1 ring-amber-200">
          <AlertTriangle size={16} className="mt-0.5 shrink-0" />
          <span>No password protects this tab: anyone who can open this screen can change these settings. On a shared
            server, set <code className="font-mono">CONFIG_PASSWORD</code> in backend/.env and restart.</span>
        </p>
      )}
      <ConnectionCard
        key={`connection-${connVersion}`}
        conn={data.connection}
        onSaved={(connection) => { setData({ ...data, connection }); setConnVersion((v) => v + 1); changed(); }}
      />
      <ClientListCard
        key={`clients-${clientsVersion}`}
        src={data.clients_source}
        crmUrl={data.connection.url}
        onSaved={(clients_source) => { setData({ ...data, clients_source }); setClientsVersion((v) => v + 1); clearOptionCache(); }}
        onLoaded={(clients_source, records) => {
          setData({ ...data, clients_source, records }); setClientsVersion((v) => v + 1); clearOptionCache(); changed();
        }}
      />
      <RecordsCard
        records={data.records}
        onChange={(records) => { setData({ ...data, records }); clearOptionCache(); changed(); }}
      />
      <DeliveryCard refreshKey={statusKey} />
    </div>
  );
}

// ------------------------------------------------------------------------------ password
function Unlock({ error, onUnlock }: { error: string | null; onUnlock: (pw: string) => Promise<void> }) {
  const [pw, setPw] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <form
      className="mx-auto max-w-sm space-y-3 p-10"
      onSubmit={async (e) => { e.preventDefault(); setBusy(true); await onUnlock(pw); setBusy(false); }}
    >
      <p className="flex items-center gap-2 font-medium text-slate-800"><Lock size={16} /> This tab needs the Configuration password</p>
      <label htmlFor="config-password" className="sr-only">Configuration password</label>
      <input id="config-password" type="password" autoComplete="current-password" autoFocus className={box}
        value={pw} onChange={(e) => setPw(e.target.value)} placeholder="Password" />
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
      <button type="submit" className={primary} disabled={!pw || busy}>
        {busy ? <Loader2 size={15} className="animate-spin" /> : <Lock size={15} />} Open
      </button>
    </form>
  );
}

// ------------------------------------------------------------------------------ connection
function Card({ title, subtitle, right, children }: { title: string; subtitle?: string; right?: ReactNode; children: ReactNode }) {
  return (
    <section className="rounded-lg ring-1 ring-slate-200" aria-label={title}>
      <header className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-200 px-5 py-4">
        <div>
          <h2 className="text-base font-semibold text-slate-900">{title}</h2>
          {subtitle && <p className="mt-0.5 text-sm text-slate-500">{subtitle}</p>}
        </div>
        {right}
      </header>
      <div className="px-5 py-4">{children}</div>
    </section>
  );
}

function Source({ source }: { source?: "screen" | "env" | "default" }) {
  if (source === "screen") return <span className="rounded bg-sky-50 px-1.5 py-0.5 text-[11px] font-medium text-sky-700">set here</span>;
  if (source === "env") return <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-medium text-slate-600">from backend/.env</span>;
  return null;
}

function Labelled({ id, label, hint, source, children }: { id: string; label: string; hint?: string; source?: "screen" | "env" | "default"; children: ReactNode }) {
  return (
    <div className="space-y-1">
      <div className="flex items-center gap-2">
        <label htmlFor={id} className="text-sm font-medium text-slate-700">{label}</label>
        <Source source={source} />
      </div>
      {children}
      {hint && <p className="text-xs text-slate-500">{hint}</p>}
    </div>
  );
}

function SecretField({ name, label, hint, info, source, value, cleared, multiline, onChange, onClear }: {
  name: string; label: string; hint: string; info: { set: boolean; ends: string | null }; source?: "screen" | "env" | "default";
  value: string; cleared: boolean; multiline?: boolean; onChange: (v: string) => void; onClear: () => void;
}) {
  const [shown, setShown] = useState(false);
  const id = `config-${name}`;
  const placeholder = cleared
    ? "Will be removed when you save"
    : info.set ? `Saved${info.ends ? ` (ends …${info.ends})` : ""}. Type a new value to replace it.` : "Not set";
  return (
    <Labelled id={id} label={label} hint={hint} source={info.set ? source : undefined}>
      <div className="flex items-start gap-2">
        {multiline && shown ? (
          <textarea id={id} rows={3} className={`${box} font-mono text-xs placeholder:font-sans md:text-xs`} value={value} placeholder={placeholder}
            spellCheck={false} autoComplete="off" onChange={(e) => onChange(e.target.value)} />
        ) : (
          <input id={id} type={shown ? "text" : "password"} className={`${box} font-mono placeholder:font-sans`} value={value} placeholder={placeholder}
            spellCheck={false} autoComplete="new-password" onChange={(e) => onChange(e.target.value)} />
        )}
        <button type="button" className={`${secondary} px-2.5`} onClick={() => setShown((s) => !s)}
          aria-label={shown ? `Hide ${label}` : `Show ${label}`} title={shown ? "Hide what you type" : "Show what you type"}>
          {shown ? <EyeOff size={15} /> : <Eye size={15} />}
        </button>
        {info.set && !cleared && !value && (
          <button type="button" className={secondary} onClick={onClear}>Remove</button>
        )}
      </div>
    </Labelled>
  );
}

function ConnectionCard({ conn, onSaved }: { conn: CrmConnection; onSaved: (c: CrmConnection) => void }) {
  const toast = useUiStore((s) => s.toast);
  const [form, setForm] = useState({
    enabled: conn.enabled, url: conn.url, reg_id: conn.reg_id, uuqid: conn.uuqid,
    is_potential: conn.is_potential, send_files: conn.send_files,
  });
  const [secrets, setSecrets] = useState(NO_SECRETS);
  const [cleared, setCleared] = useState(NOT_CLEARED);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const change: ConnectionChange = {};
  for (const k of ["url", "reg_id", "uuqid"] as const) if (form[k].trim() !== conn[k]) change[k] = form[k].trim();
  for (const k of ["enabled", "is_potential", "send_files"] as const) if (form[k] !== conn[k]) change[k] = form[k];
  for (const k of SECRETS) {
    if (secrets[k].trim()) change[k] = secrets[k].trim();
    else if (cleared[k]) change[k] = "";
  }
  const dirty = Object.keys(change).length > 0;

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      onSaved(await configApi.saveConnection(change));
      toast("CRM settings saved. They apply to the next activity sent.", "success");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  const reset = async () => {
    if (!window.confirm("Forget the CRM values saved on this tab and use the ones in backend/.env again?")) return;
    try {
      onSaved(await configApi.resetConnection());
      toast("The values from backend/.env apply again.", "success");
    } catch (e) {
      setError(message(e));
    }
  };
  const anyFromScreen = Object.values(conn.source).includes("screen");
  const secret = (name: SecretName) => ({
    name, info: conn.secrets[name], source: conn.source[name], value: secrets[name], cleared: cleared[name],
    onChange: (v: string) => { setSecrets((s) => ({ ...s, [name]: v })); setCleared((c) => ({ ...c, [name]: false })); },
    onClear: () => setCleared((c) => ({ ...c, [name]: true })),
  });

  return (
    <Card
      title="CRM connection"
      subtitle="Where saved activities are sent, and the values the CRM checks on every request."
      right={conn.active
        ? <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-800 ring-1 ring-emerald-200"><CheckCircle2 size={14} /> Sending to the CRM</span>
        : <span className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-3 py-1 text-xs font-medium text-amber-900 ring-1 ring-amber-200"><AlertTriangle size={14} /> Not sending: {conn.problem}</span>}
    >
      <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); if (dirty) void save(); }}>
        <label className="flex items-center gap-2.5 text-sm font-medium text-slate-800">
          <input type="checkbox" className="h-4 w-4 accent-slate-900" checked={form.enabled}
            onChange={(e) => setForm({ ...form, enabled: e.target.checked })} />
          Send every saved activity to the CRM
          <Source source={conn.source.enabled} />
        </label>
        <Labelled id="config-url" label="CRM address (POST)" source={conn.source.url}
          hint="The full address of the CRM's activity service, e.g. https://crm.yourcompany.com/services/activities. It must be https.">
          <input id="config-url" type="url" className={box} value={form.url} spellCheck={false} autoComplete="off"
            placeholder="https://…/services/activities" onChange={(e) => setForm({ ...form, url: e.target.value })} />
        </Labelled>
        <div className="grid gap-5 md:grid-cols-2">
          <SecretField label="ClientAccessKey" hint="Sent as the ClientAccessKey header." {...secret("client_access_key")} />
          <SecretField label="X-Api-Key" hint="Sent as the X-Api-Key header." {...secret("api_key")} />
          <Labelled id="config-reg_id" label="RegID" hint="Sent as the RegID header." source={conn.source.reg_id}>
            <input id="config-reg_id" className={`${box} font-mono`} value={form.reg_id} spellCheck={false} autoComplete="off"
              onChange={(e) => setForm({ ...form, reg_id: e.target.value })} />
          </Labelled>
          <Labelled id="config-uuqid" label="UUQID" hint="The CRM user the activities are filed under: the UUQID header and uuqid in the body." source={conn.source.uuqid}>
            <input id="config-uuqid" className={`${box} font-mono`} value={form.uuqid} spellCheck={false} autoComplete="off"
              onChange={(e) => setForm({ ...form, uuqid: e.target.value })} />
          </Labelled>
        </div>
        <div className="space-y-1.5">
          <SecretField label="Bearer token" multiline
            hint="The CRM login token, sent as Authorization: Bearer …. Paste it with or without the word Bearer."
            {...secret("bearer_token")} />
          {conn.token && (
            <p className={`text-xs font-medium ${conn.token.expired ? "text-red-700" : "text-emerald-700"}`}>
              {conn.token.expired
                ? `The saved token expired on ${when(conn.token.expires_at)}: the CRM will refuse it until a new one is saved here.`
                : `The saved token is valid until ${when(conn.token.expires_at)}.`}
            </p>
          )}
        </div>
        <div className="flex flex-wrap gap-x-8 gap-y-2">
          <label className="flex items-center gap-2.5 text-sm text-slate-700">
            <input type="checkbox" className="h-4 w-4 accent-slate-900" checked={form.is_potential}
              onChange={(e) => setForm({ ...form, is_potential: e.target.checked })} />
            Mark activities as potential (IsPotential)
          </label>
          <label className="flex items-center gap-2.5 text-sm text-slate-700">
            <input type="checkbox" className="h-4 w-4 accent-slate-900" checked={form.send_files}
              onChange={(e) => setForm({ ...form, send_files: e.target.checked })} />
            Send the first attachment (FileBase64)
          </label>
        </div>
        {error && <p role="alert" className="flex items-center gap-2 text-sm text-red-700"><AlertTriangle size={15} /> {error}</p>}
        <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 pt-4">
          <button type="submit" className={primary} disabled={!dirty || busy}>
            {busy ? <Loader2 size={15} className="animate-spin" /> : <Save size={15} />} Save connection
          </button>
          {anyFromScreen && (
            <button type="button" className={secondary} onClick={reset}><RotateCcw size={15} /> Use backend/.env values</button>
          )}
          <span className="text-xs text-slate-500">Saved in data/{conn.file} on the server. Secret values are never shown again.</span>
        </div>
      </form>
    </Card>
  );
}


// ------------------------------------------------------------------------------ the CRM's client lists
const SHARED_FIELDS = ["enabled", "key_header", "use_crm_headers", "hide_demo_clients", "refresh_hours"] as const;
type SharedForm = Pick<ClientSource, (typeof SHARED_FIELDS)[number]>;
const LIST_FIELDS = ["name", "url", "client_type", "method", "body", "list_path", "id_field", "name_field", "description_field"] as const;
const REFRESH = [[1, "Every hour"], [6, "Every 6 hours"], [24, "Every day"], [0, "Only when I press Load"]] as const;
const MAX_LISTS = 10;
const KIND_NAME: Record<ClientType, string> = { fund: "Fund Client", exec: "Company Exec" };
const listName = (l: { name: string; client_type: ClientType }, n: number) =>
  l.name.trim() || `${l.client_type === "exec" ? "Company exec" : "Fund client"} list ${n}`;

/** A list on the screen: `key` tells React which one is which, also for a new one with no id yet. */
type ListRow = ClientListSpec & { key: string };
let newRows = 0;
const rowOf = (l: ClientList): ListRow => ({ ...l, key: l.id });
const blankRow = (client_type: ClientType): ListRow => ({
  key: `new-${++newRows}`, name: client_type === "exec" ? "Company execs" : "Fund clients", url: "", client_type,
  method: "GET", body: "", list_path: "", id_field: "", name_field: "", description_field: "",
});
const specOf = (r: ListRow): ClientListSpec => {
  const spec: ClientListSpec = { ...(r.id ? { id: r.id } : {}), ...Object.fromEntries(LIST_FIELDS.map((k) => [k, typeof r[k] === "string" ? r[k].trim() : r[k]])) } as ClientListSpec;
  return spec;
};
const sameLists = (rows: ListRow[], saved: ClientList[]) =>
  rows.length === saved.length && rows.every((r, i) => r.id === saved[i].id && LIST_FIELDS.every((k) => specOf(r)[k] === saved[i][k]));

/** The CRM's list addresses next to its activities address: …/services/activities → …/services/fundreps. */
function suggestedListUrl(crmUrl: string, kind: ClientType): string {
  try {
    const u = new URL(crmUrl);
    if (u.protocol !== "https:" && u.hostname !== "127.0.0.1" && u.hostname !== "localhost") return "";
    const base = u.pathname.replace(/\/[^/]*$/, "");
    return `${u.origin}${base}/${kind === "exec" ? "companyreps" : "fundreps"}?pageIndex=1&pageSize=100&offset=1`;
  } catch {
    return "";
  }
}

function ClientListCard({ src, crmUrl, onSaved, onLoaded }: {
  src: ClientSource; crmUrl: string; onSaved: (s: ClientSource) => void; onLoaded: (s: ClientSource, r: CrmRecords) => void;
}) {
  const toast = useUiStore((s) => s.toast);
  // The two usual addresses are always on screen: filled in from the CRM's address when not saved yet.
  const [rows, setRows] = useState<ListRow[]>(() => {
    const rs = src.lists.map(rowOf);
    for (const kind of ["fund", "exec"] as const) {
      if (!rs.some((r) => r.client_type === kind)) rs.push({ ...blankRow(kind), url: suggestedListUrl(crmUrl, kind) });
    }
    return rs;
  });
  const [form, setForm] = useState<SharedForm>(() => ({
    ...(Object.fromEntries(SHARED_FIELDS.map((k) => [k, src[k]])) as SharedForm),
    enabled: src.enabled || (src.lists.length === 0 && !!suggestedListUrl(crmUrl, "fund")),
  }));
  const [apiKey, setApiKey] = useState("");
  const [keyCleared, setKeyCleared] = useState(false);
  const [busy, setBusy] = useState<"save" | "test" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [test, setTest] = useState<ClientListTest | null>(null);
  const set = <K extends keyof SharedForm>(k: K, v: SharedForm[K]) => setForm((f) => ({ ...f, [k]: v }));
  const setRow = (key: string, patch: Partial<ListRow>) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, ...patch } : r)));

  const used = rows.filter((r) => r.url.trim());          // an emptied address is not used
  const change: ClientSourceChange = {};
  for (const k of SHARED_FIELDS) {
    const v = typeof form[k] === "string" ? (form[k] as string).trim() : form[k];
    if (v !== src[k]) (change as Record<string, unknown>)[k] = v;
  }
  if (apiKey.trim()) change.api_key = apiKey.trim();
  else if (keyCleared) change.api_key = "";
  if (!sameLists(used, src.lists)) change.lists = used.map(specOf);
  const dirty = Object.keys(change).length > 0;
  const headerMode = form.key_header === "X-Api-Key" ? "x" : form.key_header.toLowerCase() === "authorization" ? "bearer" : "other";
  const st = src.state;
  const im = src.imported;
  const fromEnv = src.source.lists === "env";
  const willLoad = form.enabled && used.length > 0;

  const test_ = async () => {
    setBusy("test");
    setError(null);
    try {
      setTest(await configApi.testClientSource(change));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(null);
    }
  };
  /** Saves what changed, then (when the lists are on) loads the clients. */
  const saveAndLoad = async () => {
    setBusy("save");
    setError(null);
    let saved = src;
    try {
      if (dirty) {
        saved = await configApi.saveClientSource(change);
        onSaved(saved);
        if (!willLoad) toast("Client list settings saved.", "success");
      }
      if (!willLoad) return;
      const r = await configApi.loadClients();
      const { total, added, updated, removed, lists } = r.result;
      onLoaded(r.clients_source, r.records);
      const failed = lists.filter((l) => !l.ok);
      toast(`${total.toLocaleString()} clients in the form from ${lists.length - failed.length} of ${lists.length} lists `
        + `(${added} new, ${updated} changed, ${removed} removed).`, "success");
      for (const l of failed) toast(`${l.name} could not be loaded: ${l.error}. Its ${l.kept ?? 0} clients from before are kept.`, "warning");
    } catch (e) {
      setError(dirty && saved !== src ? `Saved, but the clients could not be loaded: ${message(e)}` : message(e));
    } finally {
      setBusy(null);
    }
  };

  const counts = [im.fund && `${im.fund.toLocaleString()} fund`, im.exec && `${im.exec.toLocaleString()} exec`].filter(Boolean).join(", ");
  const main = (kind: ClientType) => rows.find((r) => r.client_type === kind);
  return (
    <Card
      title="Client lists from the CRM"
      subtitle="The form's Fund Client list is filled from the CRM: its fund clients and its company execs, merged. They are read with the CRM connection's login above."
      right={im.total > 0 && src.enabled
        ? <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 text-xs font-medium text-emerald-800 ring-1 ring-emerald-200"><CheckCircle2 size={14} /> {im.total.toLocaleString()} clients in the form ({counts})</span>
        : <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-600">
            {im.total > 0 ? `Off: ${im.total.toLocaleString()} clients loaded but not used` : "Not loaded: the form shows the demo clients"}</span>}
    >
      <form className="space-y-5" onSubmit={(e) => { e.preventDefault(); if (dirty || willLoad) void saveAndLoad(); }}>
        <label className="flex items-center gap-2.5 text-sm font-medium text-slate-800">
          <input type="checkbox" className="h-4 w-4 accent-slate-900" checked={form.enabled} onChange={(e) => set("enabled", e.target.checked)} />
          Fill the Fund Client list from the CRM
          <Source source={src.source.enabled} />
        </label>
        {fromEnv && (
          <p className="text-xs text-slate-500">The addresses come from CRM_CLIENTS_URL / CRM_EXECS_URL in backend/.env. Saving here keeps your changes on this tab instead.</p>
        )}
        <div className="grid gap-5 md:grid-cols-2">
          {(["fund", "exec"] as const).map((kind) => {
            const r = main(kind);
            const id = `clients-${kind}-url`;
            const state = r?.id ? st.lists?.[r.id] : undefined;
            return (
              <Labelled key={kind} id={id} label={kind === "fund" ? "Fund clients address" : "Company execs address"}>
                <input id={id} type="url" className={box} value={r?.url ?? ""} spellCheck={false} autoComplete="off"
                  placeholder={kind === "fund" ? "https://…/services/fundreps?pageIndex=1&pageSize=100&offset=1" : "https://…/services/companyreps?pageIndex=1&pageSize=100&offset=1"}
                  onChange={(e) => r ? setRow(r.key, { url: e.target.value }) : setRows((rs) => [...rs, { ...blankRow(kind), url: e.target.value }])} />
                <ListStatus state={state} />
              </Labelled>
            );
          })}
        </div>
        {(st.last_ok_at || st.last_error) && (
          <div className="space-y-1 text-sm">
            {st.last_ok_at && (
              <p className="text-slate-600">Last loaded {when(st.last_ok_at)}{st.trigger === "automatic" ? " (automatic refresh)" : ""}:
                {" "}{st.total?.toLocaleString()} clients, {st.added} new, {st.updated} changed, {st.removed} removed.</p>
            )}
            {st.last_error && (
              <p className="flex items-start gap-2 text-red-700"><AlertTriangle size={15} className="mt-0.5 shrink-0" />
                <span>{st.last_error_at ? `${when(st.last_error_at)}: ` : ""}{st.last_error}{im.total > 0 && !/kept/.test(st.last_error) ? " The clients loaded before are still used." : ""}
                  {/login again|refused/i.test(st.last_error) ? " Put a new Bearer token in the CRM connection above, then load again." : ""}</span></p>
            )}
          </div>
        )}
        {error && <p role="alert" className="flex items-start gap-2 text-sm text-red-700"><AlertTriangle size={15} className="mt-0.5 shrink-0" /> {error}</p>}
        {test && <TestResult test={test} />}
        <div className="flex flex-wrap items-center gap-3 border-t border-slate-100 pt-4">
          <button type="submit" className={primary} disabled={busy !== null || (!dirty && !willLoad) || (!dirty && !!src.problem)}>
            {busy === "save" ? <Loader2 size={15} className="animate-spin" /> : willLoad ? <RefreshCw size={15} /> : <Save size={15} />}
            {willLoad ? (dirty ? "Save and load clients" : "Load clients now") : "Save"}
          </button>
          <button type="button" className={secondary} disabled={busy !== null || used.length === 0} onClick={test_}>
            {busy === "test" ? <Loader2 size={15} className="animate-spin" /> : <Eye size={15} />} Test
          </button>
          <span className="text-xs text-slate-500">Test reads the lists and changes nothing. Every page of a list is read.</span>
        </div>

        <details className="rounded-md bg-slate-50 px-4 py-3 ring-1 ring-slate-200">
          <summary className="cursor-pointer text-sm font-medium text-slate-700">Advanced settings (a separate API key, more addresses, fields, refresh)</summary>
          <div className="mt-4 space-y-5">
            <div className="grid gap-5 md:grid-cols-2">
              <SecretField name="clients-api-key" label="Client list API key" hint="Only if the CRM gave a separate key for its lists. It is sent to every address."
                info={src.secret} source={src.source.api_key} value={apiKey} cleared={keyCleared}
                onChange={(v) => { setApiKey(v); setKeyCleared(false); }} onClear={() => setKeyCleared(true)} />
              <Labelled id="clients-header" label="Send the key as" hint="The header the CRM expects the key in.">
                <div className="flex gap-2">
                  <select id="clients-header" className={box} value={headerMode}
                    onChange={(e) => set("key_header", e.target.value === "x" ? "X-Api-Key" : e.target.value === "bearer" ? "Authorization" : "")}>
                    <option value="x">X-Api-Key: &lt;key&gt;</option>
                    <option value="bearer">Authorization: Bearer &lt;key&gt;</option>
                    <option value="other">Another header…</option>
                  </select>
                  {headerMode === "other" && (
                    <input aria-label="Header name" className={`${box} font-mono`} value={form.key_header} placeholder="ApiKey"
                      onChange={(e) => set("key_header", e.target.value.replace(/[^A-Za-z0-9-]/g, ""))} />
                  )}
                </div>
              </Labelled>
            </div>
            <div className="flex flex-wrap gap-x-8 gap-y-2">
              <label className="flex items-center gap-2.5 text-sm text-slate-700">
                <input type="checkbox" className="h-4 w-4 accent-slate-900" checked={form.use_crm_headers}
                  onChange={(e) => set("use_crm_headers", e.target.checked)} />
                Send the CRM connection's login (ClientAccessKey, RegID, UUQID, token)
              </label>
              <label className="flex items-center gap-2.5 text-sm text-slate-700">
                <input type="checkbox" className="h-4 w-4 accent-slate-900" checked={form.hide_demo_clients}
                  onChange={(e) => set("hide_demo_clients", e.target.checked)} />
                Hide the demo clients once the CRM's clients are loaded
              </label>
            </div>
            <Labelled id="clients-refresh" label="Refresh the lists">
              <select id="clients-refresh" className={`${box} md:max-w-xs`} value={form.refresh_hours} onChange={(e) => set("refresh_hours", Number(e.target.value))}>
                {REFRESH.map(([h, label]) => <option key={h} value={h}>{label}</option>)}
                {!REFRESH.some(([h]) => h === form.refresh_hours) && <option value={form.refresh_hours}>Every {form.refresh_hours} hours</option>}
              </select>
            </Labelled>
            <fieldset className="space-y-3">
              <legend className="mb-2 text-sm font-medium text-slate-800">
                All addresses <span className="font-normal text-slate-500">({used.length} of {MAX_LISTS} used)</span>
              </legend>
              {rows.map((r, i) => (
                <ListEditor key={r.key} row={r} n={i + 1} state={r.id ? st.lists?.[r.id] : undefined}
                  onChange={(patch) => setRow(r.key, patch)} onRemove={() => setRows((rs) => rs.filter((x) => x.key !== r.key))} />
              ))}
              <div className="flex flex-wrap gap-2">
                <button type="button" className={secondary} disabled={rows.length >= MAX_LISTS} onClick={() => setRows((rs) => [...rs, blankRow("fund")])}>
                  <Plus size={15} /> Add a fund client address
                </button>
                <button type="button" className={secondary} disabled={rows.length >= MAX_LISTS} onClick={() => setRows((rs) => [...rs, blankRow("exec")])}>
                  <Plus size={15} /> Add a company exec address
                </button>
              </div>
            </fieldset>
          </div>
        </details>
      </form>
    </Card>
  );
}

function ListStatus({ state }: { state?: ClientListState }) {
  if (state?.error) return <p className="mt-1 flex items-start gap-1 text-xs text-red-700"><AlertTriangle size={13} className="mt-px shrink-0" /> {state.error}</p>;
  if (state?.ok_at) {
    return <p className="mt-1 text-xs text-emerald-700">{state.total?.toLocaleString()} loaded{state.pages && state.pages > 1 ? ` from ${state.pages} pages` : ""}, {when(state.ok_at)}</p>;
  }
  return null;
}

function ListEditor({ row, n, state, onChange, onRemove }: {
  row: ListRow; n: number; state?: ClientListState; onChange: (patch: Partial<ListRow>) => void; onRemove: () => void;
}) {
  const id = (f: string) => `list-${n}-${f}`;
  const title = listName(row, n);
  return (
    <div className="space-y-4 rounded-md px-4 py-4 ring-1 ring-slate-200" aria-label={title} role="group">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm font-medium text-slate-800">{n}. {title}</p>
        <div className="flex items-center gap-3">
          {state?.ok_at && !state.error && <span className="text-xs text-slate-500">{state.total?.toLocaleString()} loaded{state.pages && state.pages > 1 ? ` (${state.pages} pages)` : ""} {when(state.ok_at)}</span>}
          {state?.error && <span className="flex items-center gap-1 text-xs text-red-700"><AlertTriangle size={13} /> {state.error}</span>}
          <button type="button" className={`${btn} px-2 py-1 text-slate-500 hover:bg-red-50 hover:text-red-700`} onClick={onRemove} aria-label={`Remove ${title}`}>
            <Trash2 size={15} /> Remove
          </button>
        </div>
      </div>
      <div className="grid gap-4 md:grid-cols-[1fr_12rem]">
        <Labelled id={id("name")} label="Name">
          <input id={id("name")} className={box} value={row.name} maxLength={60} placeholder="Fund clients" onChange={(e) => onChange({ name: e.target.value })} />
        </Labelled>
        <Labelled id={id("type")} label="Its clients are sent as">
          <ClientTypeSelect id={id("type")} value={row.client_type} onChange={(v) => onChange({ client_type: v })} />
        </Labelled>
      </div>
      <div className="grid gap-4 md:grid-cols-[1fr_8rem]">
        <Labelled id={id("url")} label="Address"
          hint={`The CRM's address that lists the ${row.client_type === "exec" ? "company execs" : "fund clients"}. A list in pages (pageIndex, page or offset in the address) is read to its last page; a larger pageSize means fewer requests.`}>
          <input id={id("url")} type="url" className={box} value={row.url} spellCheck={false} autoComplete="off"
            placeholder={row.client_type === "exec" ? "https://…/services/companyexecs" : "https://…/services/fundclients"}
            onChange={(e) => onChange({ url: e.target.value })} />
        </Labelled>
        <Labelled id={id("method")} label="Method">
          <select id={id("method")} className={box} value={row.method} onChange={(e) => onChange({ method: e.target.value as "GET" | "POST" })}>
            <option value="GET">GET</option>
            <option value="POST">POST</option>
          </select>
        </Labelled>
      </div>
      {row.method === "POST" && (
        <Labelled id={id("body")} label="Request body (JSON, optional)">
          <textarea id={id("body")} rows={3} className={`${box} font-mono text-xs md:text-xs`} value={row.body} spellCheck={false}
            placeholder='{"pageSize": 10000}' onChange={(e) => onChange({ body: e.target.value })} />
        </Labelled>
      )}
      <details className="rounded-md bg-slate-50 px-4 py-3 ring-1 ring-slate-200">
        <summary className="cursor-pointer text-sm font-medium text-slate-700">Where the clients are in the answer (found automatically; set only if Test cannot find them)</summary>
        <div className="mt-3 grid gap-4 md:grid-cols-2">
          {([
            ["list_path", "List", "e.g. data or result.items"],
            ["id_field", "CRM number of a client", row.client_type === "exec" ? "e.g. IdComprep" : "e.g. IdFrep"],
            ["name_field", "Name", "e.g. Name, or FirstName+LastName"],
            ["description_field", "Description (optional)", row.client_type === "exec" ? "e.g. Designation" : "e.g. CompanyName"],
          ] as const).map(([k, label, ph]) => (
            <Labelled key={k} id={id(k)} label={label}>
              <input id={id(k)} className={`${box} font-mono`} value={row[k]} placeholder={ph} spellCheck={false}
                onChange={(e) => onChange({ [k]: e.target.value })} />
            </Labelled>
          ))}
        </div>
      </details>
    </div>
  );
}

function TestResult({ test }: { test: ClientListTest }) {
  if (test.error && test.lists.length === 0) {
    return <p role="status" className="flex items-start gap-2 rounded-md bg-red-50 px-3 py-2 text-sm text-red-800"><AlertTriangle size={15} className="mt-0.5 shrink-0" /> Test failed: {test.error}</p>;
  }
  const passed = test.lists.filter((l) => l.ok).length;
  return (
    <div role="status" className="space-y-3">
      <p className={`text-sm font-medium ${test.ok ? "text-emerald-900" : "text-red-800"}`}>
        {test.ok
          ? `Test passed: ${test.merged.toLocaleString()} clients would be in the form after merging the ${test.lists.length} list${test.lists.length === 1 ? "" : "s"}. Nothing was changed.`
          : `${passed} of ${test.lists.length} lists could be read; ${test.merged.toLocaleString()} clients from those. Nothing was changed.`}
      </p>
      {test.lists.map((l) => <ListTest key={l.id} l={l} />)}
    </div>
  );
}

function ListTest({ l }: { l: ClientListTestEntry }) {
  const head = <><span className="font-medium">{l.name}</span> <span className="text-slate-500">({KIND_NAME[l.client_type]})</span></>;
  if (!l.ok) {
    return <p className="flex items-start gap-2 rounded-md bg-red-50 px-3 py-2 text-sm text-red-800"><AlertTriangle size={15} className="mt-0.5 shrink-0" /><span>{head}: {l.error}</span></p>;
  }
  const skipped = Object.entries(l.skipped ?? {});
  const d = l.detected;
  return (
    <div className="space-y-3 rounded-md bg-emerald-50/60 px-4 py-3 text-sm ring-1 ring-emerald-200">
      <p className="text-emerald-900">
        {head}: {l.found?.toLocaleString()} entries found{l.pages && l.pages > 1 ? ` on ${l.pages} pages` : ""}, {l.usable?.toLocaleString()} can be loaded
        {skipped.length > 0 && ` (skipped: ${skipped.map(([why, n]) => `${n} ${why}`).join(", ")})`}.
      </p>
      {l.note && <p className="text-xs text-amber-800">Note: {l.note}.</p>}
      {d && (
        <p className="text-slate-700">
          Read from: list <code className="font-mono">{d.list_path || "(the whole answer)"}</code>, number <code className="font-mono">{d.id_field}</code>,
          name <code className="font-mono">{d.name_field}</code>{d.description_field && <>, description <code className="font-mono">{d.description_field}</code></>}.
        </p>
      )}
      {l.sample && l.sample.length > 0 && (
        <table className="w-full text-left text-sm">
          <thead><tr className="text-xs text-slate-500"><th className="py-1 pr-3 font-medium">CRM number</th><th className="py-1 pr-3 font-medium">Name</th><th className="py-1 font-medium">Shown under it</th></tr></thead>
          <tbody>
            {l.sample.map((r) => (
              <tr key={r.crm_id} className="border-t border-emerald-100">
                <td className="py-1 pr-3 font-mono">{r.crm_id}</td><td className="py-1 pr-3">{r.label}</td><td className="py-1 text-slate-500">{r.sublabel ?? ""}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {l.first_entry && (
        <details>
          <summary className="cursor-pointer text-xs font-medium text-slate-600">The first entry as the CRM sent it</summary>
          <pre className="mt-2 max-h-56 overflow-auto rounded bg-slate-900 p-3 text-xs text-slate-100">{l.first_entry}</pre>
        </details>
      )}
    </div>
  );
}

// ------------------------------------------------------------------------------ CRM records
function RecordsCard({ records, onChange }: { records: CrmRecords; onChange: (r: CrmRecords) => void }) {
  const [kind, setKind] = useState<CrmKind>("clients");
  const [filter, setFilter] = useState("");
  const all = records.kinds[kind] ?? [];
  const q = filter.trim().toLowerCase();
  const rows = q ? all.filter((r) => `${r.label} ${r.sublabel ?? ""} ${r.crm_id ?? ""}`.toLowerCase().includes(q)) : all;
  const meta = KINDS.find((k) => k.kind === kind)!;

  return (
    <Card
      title="CRM records"
      subtitle="The CRM's number for each choice in the form's lists. An activity that uses a choice without a number waits (held) until it gets one."
    >
      {records.problem && (
        <p className="mb-4 flex items-center gap-2 rounded-md bg-red-50 px-3 py-2 text-sm text-red-800"><AlertTriangle size={15} /> {records.problem}</p>
      )}
      <div className="mb-4 flex flex-wrap gap-1" role="tablist" aria-label="Kind of record">
        {KINDS.map((k) => {
          const list = records.kinds[k.kind] ?? [];
          const mapped = list.filter((r) => r.crm_id).length;
          return (
            <button key={k.kind} role="tab" aria-selected={kind === k.kind} onClick={() => { setKind(k.kind); setFilter(""); }}
              className={`rounded-md px-3 py-1.5 text-sm font-medium ${kind === k.kind ? "bg-slate-900 text-white" : "text-slate-600 ring-1 ring-slate-200 hover:bg-slate-50"}`}>
              {k.label} <span className={kind === k.kind ? "text-slate-300" : "text-slate-400"}>{mapped}/{list.length}</span>
            </button>
          );
        })}
      </div>
      {kind === "clients" && records.imported_clients > 0 && (
        <p className="mb-4 rounded-md bg-sky-50 px-3 py-2 text-sm text-sky-900 ring-1 ring-sky-200">
          {records.imported_clients.toLocaleString()} clients from the CRM's client lists are in the form and carry their CRM
          numbers already; they are not listed here. Below: clients added by hand.
        </p>
      )}
      <AddRecord key={kind} kind={kind} one={meta.one} onAdded={onChange} />
      <div className="mt-5 flex items-center justify-between gap-3">
        <p className="text-sm text-slate-600">Sent to the CRM as <span className="font-mono">{CRM_FIELD[kind]}</span></p>
        <label htmlFor="config-filter" className="sr-only">Filter the list</label>
        <input id="config-filter" className={`${box} max-w-56`} placeholder="Filter…" value={filter} onChange={(e) => setFilter(e.target.value)} />
      </div>
      <ul className="mt-3 divide-y divide-slate-100 rounded-md ring-1 ring-slate-200">
        {rows.length === 0 && <li className="px-4 py-3 text-sm text-slate-400">Nothing here.</li>}
        {rows.map((r) => (
          <RecordRow key={`${r.id}|${r.crm_id}|${r.client_type}|${r.label}|${r.sublabel}`} row={r} kind={kind} onChange={onChange} />
        ))}
      </ul>
    </Card>
  );
}

function ClientTypeSelect({ id, value, onChange }: { id: string; value: ClientType; onChange: (v: ClientType) => void }) {
  return (
    <select id={id} className={box} value={value} onChange={(e) => onChange(e.target.value as ClientType)}>
      <option value="fund">Fund Client · IdFrep</option>
      <option value="exec">Company Exec · IdComprep</option>
    </select>
  );
}

function AddRecord({ kind, one, onAdded }: { kind: CrmKind; one: string; onAdded: (r: CrmRecords) => void }) {
  const toast = useUiStore((s) => s.toast);
  const [label, setLabel] = useState("");
  const [sublabel, setSublabel] = useState("");
  const [crmId, setCrmId] = useState("");
  const [clientType, setClientType] = useState<ClientType>("fund");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ready = label.trim() !== "" && /^\d{1,12}$/.test(crmId);

  const add = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await configApi.addRecord({
        kind, label: label.trim(), sublabel: sublabel.trim() || null, crm_id: crmId, client_type: kind === "clients" ? clientType : null,
      });
      onAdded(res.records);
      toast(`Added ${label.trim()}: it can be chosen in the form now.`, "success");
      setLabel(""); setSublabel(""); setCrmId("");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form className="rounded-md bg-slate-50 p-4 ring-1 ring-slate-200" onSubmit={(e) => { e.preventDefault(); if (ready) void add(); }}>
      <p className="mb-3 text-sm font-medium text-slate-800">Add a {one} from the CRM</p>
      <div className={`grid gap-3 ${kind === "clients" ? "md:grid-cols-[2fr_2fr_1fr_1.6fr_auto]" : "md:grid-cols-[2fr_2fr_1fr_auto]"}`}>
        <div>
          <label htmlFor={`add-label-${kind}`} className="mb-1 block text-xs font-medium text-slate-600">Name shown in the form</label>
          <input id={`add-label-${kind}`} className={box} value={label} onChange={(e) => setLabel(e.target.value)} />
        </div>
        <div>
          <label htmlFor={`add-sublabel-${kind}`} className="mb-1 block text-xs font-medium text-slate-600">Description (optional)</label>
          <input id={`add-sublabel-${kind}`} className={box} value={sublabel} onChange={(e) => setSublabel(e.target.value)}
            placeholder={kind === "clients" ? "e.g. CFO, Contoso Ltd" : kind === "deals" ? "e.g. Open" : ""} />
        </div>
        <div>
          <label htmlFor={`add-crm-${kind}`} className="mb-1 block text-xs font-medium text-slate-600">CRM number</label>
          <input id={`add-crm-${kind}`} className={`${box} font-mono`} inputMode="numeric" value={crmId} placeholder="7729"
            onChange={(e) => setCrmId(e.target.value.replace(/\D/g, "").slice(0, 12))} />
        </div>
        {kind === "clients" && (
          <div>
            <label htmlFor="add-type" className="mb-1 block text-xs font-medium text-slate-600">Type</label>
            <ClientTypeSelect id="add-type" value={clientType} onChange={setClientType} />
          </div>
        )}
        <div className="flex items-end">
          <button type="submit" className={`${primary} w-full`} disabled={!ready || busy}>
            {busy ? <Loader2 size={15} className="animate-spin" /> : <Plus size={15} />} Add
          </button>
        </div>
      </div>
      {error && <p role="alert" className="mt-2 text-sm text-red-700">{error}</p>}
    </form>
  );
}

function RecordRow({ row, kind, onChange }: { row: CrmRecord; kind: CrmKind; onChange: (r: CrmRecords) => void }) {
  const toast = useUiStore((s) => s.toast);
  const [crmId, setCrmId] = useState(row.crm_id ?? "");
  const [clientType, setClientType] = useState<ClientType>(row.client_type ?? "fund");
  const [label, setLabel] = useState(row.label);
  const [sublabel, setSublabel] = useState(row.sublabel ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const idChanged = crmId !== (row.crm_id ?? "") || (kind === "clients" && crmId !== "" && clientType !== row.client_type);
  const renamed = row.added && (label.trim() !== row.label || sublabel.trim() !== (row.sublabel ?? ""));
  const dirty = (idChanged || renamed) && (!row.added || (crmId !== "" && label.trim() !== ""));

  const save = async () => {
    setBusy(true);
    setError(null);
    const change: Parameters<typeof configApi.changeRecord>[1] = {};
    if (idChanged) {
      change.crm_id = crmId || null;
      if (kind === "clients" && crmId) change.client_type = clientType;
    }
    if (renamed) {
      change.label = label.trim();
      change.sublabel = sublabel.trim() || null;
    }
    try {
      onChange((await configApi.changeRecord(row.id, change)).records);
      toast(`Saved ${label.trim()}.`, "success");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  };
  const remove = async () => {
    if (!window.confirm(`Remove ${row.label} from the form's list? Activities already saved keep it; any not yet sent that use it will wait.`)) return;
    setBusy(true);
    try {
      onChange((await configApi.removeRecord(row.id)).records);
      toast(`Removed ${row.label}.`, "success");
    } catch (e) {
      setError(message(e));
      setBusy(false);
    }
  };

  return (
    <li className="px-4 py-3">
      <form className="flex flex-wrap items-center gap-3" onSubmit={(e) => { e.preventDefault(); if (dirty) void save(); }}>
        <div className="min-w-48 flex-1">
          {row.added ? (
            <div className="grid gap-2 sm:grid-cols-2">
              <input aria-label={`Name of ${row.label}`} className={box} value={label} onChange={(e) => setLabel(e.target.value)} />
              <input aria-label={`Description of ${row.label}`} className={box} value={sublabel} placeholder="Description"
                onChange={(e) => setSublabel(e.target.value)} />
            </div>
          ) : (
            <>
              <p className="text-sm font-medium text-slate-900">{row.label}</p>
              {row.sublabel && <p className="text-xs text-slate-500">{row.sublabel}</p>}
            </>
          )}
          <p className="mt-1 flex flex-wrap items-center gap-2 text-[11px]">
            {row.added && <span className="rounded bg-sky-50 px-1.5 py-0.5 font-medium text-sky-700">added here</span>}
            {!row.crm_id && <span className="font-medium text-amber-700">No CRM number: activities that use it wait</span>}
          </p>
        </div>
        {kind === "clients" && (
          <div className="w-60">
            <ClientTypeSelect id={`type-${row.id}`} value={clientType} onChange={setClientType} />
          </div>
        )}
        <div className="w-28">
          <label htmlFor={`crm-${row.id}`} className="sr-only">CRM number of {row.label}</label>
          <input id={`crm-${row.id}`} className={`${box} font-mono`} inputMode="numeric" value={crmId} placeholder="—"
            disabled={row.fixed} title={row.fixed ? "This option's own id is its CRM number" : undefined}
            onChange={(e) => setCrmId(e.target.value.replace(/\D/g, "").slice(0, 12))} />
        </div>
        <button type="submit" className={secondary} disabled={!dirty || busy} aria-label={`Save ${row.label}`}>
          {busy ? <Loader2 size={15} className="animate-spin" /> : <Save size={15} />} Save
        </button>
        {row.added && (
          <button type="button" className={`${secondary} px-2.5 text-red-700`} onClick={remove} disabled={busy} aria-label={`Remove ${row.label}`}>
            <Trash2 size={15} />
          </button>
        )}
      </form>
      {error && <p role="alert" className="mt-1.5 text-sm text-red-700">{error}</p>}
    </li>
  );
}

// ------------------------------------------------------------------------------ sending
const STATUS_STYLE: Record<string, string> = {
  sent: "bg-emerald-50 text-emerald-800 ring-emerald-200",
  pending: "bg-sky-50 text-sky-800 ring-sky-200",
  held: "bg-amber-50 text-amber-900 ring-amber-200",
  failed: "bg-red-50 text-red-800 ring-red-200",
};

function DeliveryCard({ refreshKey }: { refreshKey: number }) {
  const toast = useUiStore((s) => s.toast);
  const [status, setStatus] = useState<CrmStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const [preview, setPreview] = useState<{ id: string; text: string } | null>(null);

  const refresh = useCallback(() => {
    configApi.status().then((s) => { setStatus(s); setFailed(false); }).catch(() => setFailed(true));
  }, []);
  useEffect(() => {
    refresh();
    const t = window.setInterval(refresh, 10_000);
    return () => window.clearInterval(t);
  }, [refresh, refreshKey]);

  const retry = async () => {
    try {
      const { requeued } = await configApi.retry();
      toast(requeued ? `${requeued} activit${requeued === 1 ? "y is" : "ies are"} being sent again.` : "Nothing was waiting.", "success");
      refresh();
    } catch (e) {
      toast(message(e), "error");
    }
  };
  const showPreview = async (id: string) => {
    if (preview?.id === id) { setPreview(null); return; }
    try {
      const p = await configApi.preview(id);
      setPreview({ id, text: JSON.stringify({ url: p.url, headers: p.headers, warning: p.warning, body: p.body }, null, 2) });
    } catch (e) {
      setPreview({ id, text: message(e) });
    }
  };

  return (
    <Card
      title="Sending"
      subtitle="Every activity saved while sending is on, newest first. Refreshes every 10 seconds."
      right={
        <div className="flex gap-2">
          <button className={secondary} onClick={refresh}><RefreshCw size={15} /> Refresh</button>
          <button className={primary} onClick={retry} disabled={!status || status.held + status.failed === 0}>
            <Send size={15} /> Send waiting ones again
          </button>
        </div>
      }
    >
      {failed && <p className="mb-3 text-sm text-red-700">Could not load the sending status.</p>}
      {status && (
        <>
          <div className="mb-4 flex flex-wrap gap-2 text-sm">
            {(["sent", "pending", "held", "failed"] as const).map((k) => (
              <span key={k} className={`rounded-full px-3 py-1 font-medium ring-1 ${STATUS_STYLE[k]}`}>
                {status[k]} {k === "held" ? "waiting (held)" : k}
              </span>
            ))}
          </div>
          {status.recent.length === 0 ? (
            <p className="text-sm text-slate-400">No activity has been queued for the CRM yet.</p>
          ) : (
            <ul className="divide-y divide-slate-100 rounded-md ring-1 ring-slate-200">
              {status.recent.map((d) => (
                <li key={d.activity_id} className="px-4 py-3 text-sm">
                  <div className="flex flex-wrap items-center gap-3">
                    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ring-1 ${STATUS_STYLE[d.status]}`}>{d.status}</span>
                    <span className="font-mono text-slate-700">{d.activity_id}</span>
                    <span className="text-xs text-slate-500">saved {when(d.queued_at)}{d.sent_at ? ` · sent ${when(d.sent_at)}` : ""}{d.attempts ? ` · ${d.attempts} attempt${d.attempts === 1 ? "" : "s"}` : ""}</span>
                    <button className="ml-auto text-xs font-medium text-slate-600 underline-offset-2 hover:underline" onClick={() => showPreview(d.activity_id)}>
                      {preview?.id === d.activity_id ? "Hide JSON" : "Show JSON"}
                    </button>
                  </div>
                  {d.last_error && d.status !== "sent" && <p className="mt-1 text-red-700">{d.last_error}</p>}
                  {d.warning && <p className="mt-1 text-amber-800">{d.warning}</p>}
                  {preview?.id === d.activity_id && (
                    <pre className="mt-2 max-h-80 overflow-auto rounded-md bg-slate-900 p-3 text-xs text-slate-100">{preview.text}</pre>
                  )}
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </Card>
  );
}
