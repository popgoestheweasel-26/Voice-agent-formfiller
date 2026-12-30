/**
 * The Configuration screen (drawn into #config-root by mountConfigPanel):
 *  - the password prompt, when the server asks for one;
 *  - the CRM connection: its address, login values and options (secrets are only shown as
 *    "set, ends with ..." and never written back into the page);
 *  - the CRM's client lists that fill the form's Fund Client list;
 *  - the CRM numbers of the form's choices (add, change, remove);
 *  - what was sent to the CRM, what waits (held), the JSON sent, and "send again".
 *
 * Plain DOM, no framework: each card is built once and updates its own parts as its values
 * change, so a field being typed in is never redrawn. Every text from the server or the user is
 * inserted as text (h() and textContent), never as HTML.
 */
import { h, icon, render } from "../core/dom.js";
import { ConfigError, configApi, setConfigPassword } from "../lib/configApi.js";
import { useUiStore } from "../state/uiStore.js";
import { clearOptionCache } from "./optionCache.js";

const KINDS = [
  { kind: "clients", label: "Fund clients / execs", one: "client" },
  { kind: "deals", label: "Deals", one: "deal" },
  { kind: "companies", label: "Companies", one: "company" },
  { kind: "research", label: "Research", one: "research item" },
];
const CRM_FIELD = { clients: "IdFrep / IdComprep", deals: "IdDeal", companies: "IdCompanies", research: "IdProducts" };
const SECRETS = ["client_access_key", "api_key", "bearer_token"];
const NO_SECRETS = { client_access_key: "", api_key: "", bearer_token: "" };
const NOT_CLEARED = { client_access_key: false, api_key: false, bearer_token: false };
const STATUS_KINDS = ["sent", "pending", "held", "failed"];
const REFRESH_MS = 10_000;
const BUSY = "busy";   // a button's icon while its request runs

const message = (e) => (e instanceof Error ? e.message : String(e));
const when = (iso) => new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" });
const num = (n) => (n === undefined || n === null ? "" : Number(n).toLocaleString());
const toast = (text, tone) => useUiStore.getState().toast(text, tone);

// ------------------------------------------------------------------------------ small pieces
const spinner = () => h("span", { class: "spinner-border spinner-border-sm cfg-spinner", "aria-hidden": "true" });

/** A button in the CRM style: a navy primary one or a light one, with an icon and a text. */
function button({ variant = "light", iconName, text, cls = "", ...props }) {
  const look = variant === "primary" ? "btn btn-dark btn-aa" : variant === "quiet" ? "btn cfg-btn-quiet" : "btn btn-light btn-aa";
  const el = h("button", { type: "button", class: `${look} cfg-btn${cls ? ` ${cls}` : ""}`, ...props },
    iconName ? h("span", { class: "cfg-btn-icon", dataset: { icon: iconName } }, icon(iconName)) : null,
    text === undefined ? null : h("span", { class: "cfg-btn-text" }, text));
  return el;
}

/** Changes a button's icon (BUSY shows a spinner), only when it is a different one. */
function setIcon(btn, name) {
  const slot = btn.querySelector(".cfg-btn-icon");
  if (!slot || slot.dataset.icon === name) return;
  slot.dataset.icon = name;
  render(slot, name === BUSY ? spinner() : icon(name));
  if (name === BUSY) btn.setAttribute("aria-busy", "true");
  else btn.removeAttribute("aria-busy");
}

function setText(btn, text) {
  const slot = btn.querySelector(".cfg-btn-text");
  if (slot && slot.textContent !== text) slot.textContent = text;
}

/** Sets an input's value only when it differs (so the caret of a field being typed in stays). */
function setValue(el, value) {
  const v = value ?? "";
  if (el.value !== v) el.value = v;
}

/** Where a value comes from: typed on this tab, or backend/.env. */
function sourceTag(source) {
  if (source === "screen") return h("span", { class: "cfg-tag cfg-tag-screen" }, "set here");
  if (source === "env") return h("span", { class: "cfg-tag cfg-tag-env" }, "from backend/.env");
  return null;
}

/** A labelled field: its label (with where its value comes from), the control and a hint. */
function field(id, label, control, { hint, source } = {}) {
  const hintId = hint ? `${id}-hint` : null;
  if (hintId && control instanceof HTMLElement && /^(INPUT|SELECT|TEXTAREA)$/.test(control.tagName)) {
    control.setAttribute("aria-describedby", hintId);
  }
  return h("div", { class: "cfg-field" },
    h("div", { class: "cfg-label-row" }, h("label", { for: id, class: "cfg-label" }, label), sourceTag(source)),
    control,
    hint ? h("p", { class: "cfg-hint", id: hintId }, hint) : null);
}

/** A checkbox with its text (and where its value comes from). */
function checkbox(text, checked, onChange, { strong = false, source } = {}) {
  const input = h("input", { type: "checkbox", class: "cfg-check-input", onchange: (e) => onChange(e.target.checked) });
  input.checked = checked;
  const el = h("label", { class: `cfg-check${strong ? " cfg-check-strong" : ""}` }, input, h("span", {}, text), sourceTag(source));
  return { el, input };
}

function select(id, options, value, onChange, props = {}) {
  const el = h("select", { id, class: "form-select cfg-select", onchange: (e) => onChange(e.target.value), ...props },
    options.map(([v, label]) => h("option", { value: String(v) }, label)));
  el.value = String(value);
  return el;
}

const clientTypeOptions = [["fund", "Fund Client · IdFrep"], ["exec", "Company Exec · IdComprep"]];

/** An error under a form: announced when it appears. */
function errorLine(text, cls = "") {
  return h("p", { role: "alert", class: `cfg-error${cls ? ` ${cls}` : ""}` }, icon("exclamation-triangle"), " ", text);
}

/** A card of the screen: a titled section, with something on the right of its title. */
function card({ title, subtitle, right }, ...body) {
  return h("section", { class: "cfg-card", "aria-label": title, tabindex: "-1" },
    h("header", { class: "cfg-card-head" },
      h("div", {}, h("h2", { class: "cfg-card-title" }, title), subtitle ? h("p", { class: "cfg-card-sub" }, subtitle) : null),
      right ?? null),
    h("div", { class: "cfg-card-body" }, ...body));
}

function pill(tone, iconName, text) {
  return h("span", { class: `cfg-pill cfg-pill-${tone}` }, iconName ? icon(iconName) : null, iconName ? " " : null, text);
}

/** Asks before something that cannot be undone: SweetAlert2 when the page has it, else confirm(). */
async function confirmAsk(text, confirmText) {
  const Swal = globalThis.Swal;
  if (Swal && typeof Swal.fire === "function") {
    const r = await Swal.fire({
      text, icon: "warning", showCancelButton: true, focusCancel: true, reverseButtons: true,
      confirmButtonText: confirmText, cancelButtonText: "Cancel", buttonsStyling: false,
      customClass: { confirmButton: "btn btn-dark btn-aa", cancelButton: "btn btn-light btn-aa", actions: "cfg-swal-actions" },
    });
    return r?.isConfirmed === true;
  }
  return window.confirm(text);
}

/** Replaces a card that was drawn again, keeping the keyboard focus where it was if it can. */
function swap(oldEl, newEl) {
  const active = document.activeElement;
  const had = active && oldEl.contains(active);
  const key = had ? active.dataset?.cfgFocus : null;
  const id = had ? active.id : null;
  oldEl.replaceWith(newEl);
  if (!had) return;
  const target = (key && newEl.querySelector(`[data-cfg-focus="${key}"]`)) || (id && document.getElementById(id));
  if (target && !target.disabled) target.focus();
  if (document.activeElement !== target) newEl.focus();
}

// ------------------------------------------------------------------------------ the screen
/** Draws the Configuration screen into `root`. Returns a function that stops it (and its timer). */
export function mountConfigPanel(root) {
  if (!root) return () => {};
  let data = null;
  let unlock = null;       // the password form, kept while the password is wrong
  let delivery = null;
  let connection = null;
  let clients = null;
  let records = null;
  let stopped = false;

  const changed = () => delivery?.refreshNow();

  const showLoading = () => {
    unlock = null;
    root.setAttribute("aria-busy", "true");
    render(root, h("p", { class: "cfg-loading", role: "status" }, spinner(), " Loading the settings…"));
  };

  const showLocked = (error) => {
    root.removeAttribute("aria-busy");
    if (unlock) {
      unlock.setError(error);
      return;
    }
    unlock = unlockForm(error, async (pw) => {
      setConfigPassword(pw);
      await load(true);
    });
    render(root, unlock.el);
    unlock.focus();
  };

  const showError = (error) => {
    unlock = null;
    root.removeAttribute("aria-busy");
    render(root, h("div", { class: "cfg-load-error" },
      h("p", { role: "alert", class: "cfg-error" }, icon("exclamation-triangle"), " Could not load the settings: ", error),
      button({ iconName: "arrow-clockwise", text: "Try again", onclick: () => { showLoading(); void load(); } })));
  };

  const mountConnection = () => {
    const c = connectionCard(data.connection, (conn) => {
      data = { ...data, connection: conn };
      mountConnection();
      changed();
    });
    if (connection) swap(connection.el, c.el);
    connection = c;
    return c;
  };

  const mountClients = (busy = null) => {
    const c = clientListCard({
      src: data.clients_source,
      crmUrl: data.connection.url,
      busy,
      live: () => clients,
      onSaved: (src, stillBusy) => {
        data = { ...data, clients_source: src };
        mountClients(stillBusy);
        clearOptionCache();
      },
      onLoaded: (src, recs) => {
        data = { ...data, clients_source: src, records: recs };
        mountClients();
        records.setRecords(recs);
        clearOptionCache();
        changed();
      },
    });
    if (clients) swap(clients.el, c.el);
    clients = c;
    return c;
  };

  const showReady = () => {
    unlock = null;
    root.removeAttribute("aria-busy");
    connection = null;
    clients = null;
    delivery?.stop();
    records = recordsCard(data.records, (recs) => {
      data = { ...data, records: recs };
      clearOptionCache();
      changed();
    });
    delivery = deliveryCard();
    const notice = data.password_required ? null : h("p", { class: "cfg-notice cfg-notice-warning" },
      icon("exclamation-triangle"),
      h("span", {}, "No password protects this tab: anyone who can open this screen can change these settings. On a shared server, set ",
        h("code", {}, "CONFIG_PASSWORD"), " in backend/.env and restart."));
    render(root, h("div", { class: "cfg-stack" },
      notice, mountConnection().el, mountClients().el, records.el, delivery.el));
    delivery.refreshNow();
  };

  async function load(triedPassword = false) {
    try {
      data = await configApi.load();
      if (stopped) return;
      showReady();
    } catch (e) {
      if (stopped) return;
      if (e instanceof ConfigError && e.status === 401) showLocked(triedPassword ? e.message : null);
      else showError(message(e));
    }
  }

  showLoading();
  void load();
  return () => {
    stopped = true;
    delivery?.stop();
    root.replaceChildren();
    root.removeAttribute("aria-busy");
  };
}

// ------------------------------------------------------------------------------ password
function unlockForm(error, onUnlock) {
  let busy = false;
  const input = h("input", {
    id: "config-password", type: "password", autocomplete: "current-password", class: "aa-input",
    placeholder: "Password", oninput: () => update(),
  });
  const open = button({ variant: "primary", iconName: "lock", text: "Open", type: "submit" });
  const errorSlot = h("div", {});
  const update = () => {
    open.disabled = !input.value || busy;
    setIcon(open, busy ? BUSY : "lock");
  };
  const setError = (text) => render(errorSlot, text ? h("p", { role: "alert", class: "cfg-error" }, text) : null);
  const el = h("form", {
    class: "cfg-unlock",
    onsubmit: async (e) => {
      e.preventDefault();
      if (!input.value || busy) return;
      busy = true;
      update();
      await onUnlock(input.value);
      busy = false;
      update();
    },
  },
  h("p", { class: "cfg-unlock-title" }, icon("lock"), " This tab needs the Configuration password"),
  h("label", { for: "config-password", class: "visually-hidden" }, "Configuration password"),
  input, errorSlot, open);
  setError(error);
  update();
  return { el, setError, focus: () => input.focus() };
}

// ------------------------------------------------------------------------------ connection
/** A secret value: never filled in; it says whether one is saved and how it ends. */
function secretField({ name, label, hint, info, source, multiline = false, onInput, onClear }) {
  const id = `config-${name}`;
  const hintId = `${id}-hint`;
  let shown = false;
  let value = "";
  let cleared = false;
  let control = null;
  const slot = h("div", { class: "cfg-secret-input" });

  const placeholder = () => (cleared
    ? "Will be removed when you save"
    : info.set ? `Saved${info.ends ? ` (ends …${info.ends})` : ""}. Type a new value to replace it.` : "Not set");

  const drawControl = () => {
    control = multiline && shown
      ? h("textarea", { id, rows: 3, class: "aa-input cfg-mono cfg-mono-small", spellcheck: "false", autocomplete: "off", "aria-describedby": hintId })
      : h("input", { id, type: shown ? "text" : "password", class: "aa-input cfg-mono", spellcheck: "false", autocomplete: "new-password", "aria-describedby": hintId });
    control.value = value;
    control.placeholder = placeholder();
    control.addEventListener("input", () => onInput(control.value));
    render(slot, control);
  };
  const toggle = button({ iconName: "eye", cls: "cfg-btn-square", onclick: () => { shown = !shown; drawControl(); drawToggle(); } });
  const drawToggle = () => {
    toggle.setAttribute("aria-label", shown ? `Hide ${label}` : `Show ${label}`);
    toggle.title = shown ? "Hide what you type" : "Show what you type";
    toggle.setAttribute("aria-pressed", shown ? "true" : "false");
    setIcon(toggle, shown ? "eye-slash" : "eye");
  };
  const remove = button({ text: "Remove", onclick: () => { onClear(); control.focus(); } });

  const update = (v, c) => {
    value = v;
    cleared = c;
    setValue(control, v);
    control.placeholder = placeholder();
    remove.hidden = !(info.set && !cleared && !value);
  };

  const el = h("div", { class: "cfg-field" },
    h("div", { class: "cfg-label-row" }, h("label", { for: id, class: "cfg-label" }, label), info.set ? sourceTag(source) : null),
    h("div", { class: "cfg-secret" }, slot, toggle, remove),
    h("p", { class: "cfg-hint", id: hintId }, hint));
  drawControl();
  drawToggle();
  update(value, cleared);
  return { el, update };
}

function connectionCard(conn, onSaved) {
  const form = {
    enabled: conn.enabled, url: conn.url ?? "", reg_id: conn.reg_id ?? "", uuqid: conn.uuqid ?? "",
    is_potential: conn.is_potential, send_files: conn.send_files,
  };
  const secrets = { ...NO_SECRETS };
  const cleared = { ...NOT_CLEARED };
  let busy = false;

  const changeOf = () => {
    const change = {};
    for (const k of ["url", "reg_id", "uuqid"]) if (form[k].trim() !== (conn[k] ?? "")) change[k] = form[k].trim();
    for (const k of ["enabled", "is_potential", "send_files"]) if (form[k] !== conn[k]) change[k] = form[k];
    for (const k of SECRETS) {
      if (secrets[k].trim()) change[k] = secrets[k].trim();
      else if (cleared[k]) change[k] = "";
    }
    return change;
  };

  const errorSlot = h("div", {});
  const setError = (text) => render(errorSlot, text ? errorLine(text) : null);

  const fields = {};
  const secret = (name, label, hint, multiline = false) => {
    fields[name] = secretField({
      name, label, hint, multiline, info: conn.secrets?.[name] ?? { set: false, ends: null }, source: conn.source?.[name],
      onInput: (v) => { secrets[name] = v; cleared[name] = false; update(); },
      onClear: () => { cleared[name] = true; update(); },
    });
    return fields[name].el;
  };
  const text = (key, props = {}) => h("input", {
    id: `config-${key}`, class: "aa-input", spellcheck: "false", autocomplete: "off", value: form[key],
    oninput: (e) => { form[key] = e.target.value; update(); }, ...props,
  });
  const flag = (key, label, opts) => checkbox(label, form[key], (v) => { form[key] = v; update(); }, opts).el;

  const saveBtn = button({ variant: "primary", iconName: "floppy", text: "Save connection", type: "submit", dataset: { cfgFocus: "save-connection" } });
  const anyFromScreen = Object.values(conn.source ?? {}).includes("screen");
  const resetBtn = anyFromScreen ? button({ iconName: "arrow-counterclockwise", text: "Use backend/.env values", onclick: () => void reset() }) : null;

  const update = () => {
    const dirty = Object.keys(changeOf()).length > 0;
    saveBtn.disabled = !dirty || busy;
    setIcon(saveBtn, busy ? BUSY : "floppy");
    for (const k of SECRETS) fields[k].update(secrets[k], cleared[k]);
  };

  const save = async () => {
    busy = true;
    setError(null);
    update();
    try {
      onSaved(await configApi.saveConnection(changeOf()));
      toast("CRM settings saved. They apply to the next activity sent.", "success");
    } catch (e) {
      setError(message(e));
    } finally {
      busy = false;
      update();
    }
  };
  const reset = async () => {
    if (!(await confirmAsk("Forget the CRM values saved on this tab and use the ones in backend/.env again?", "Use backend/.env values"))) return;
    try {
      onSaved(await configApi.resetConnection());
      toast("The values from backend/.env apply again.", "success");
    } catch (e) {
      setError(message(e));
    }
  };

  const token = conn.token
    ? h("p", { class: `cfg-token ${conn.token.expired ? "cfg-token-expired" : "cfg-token-ok"}` },
      conn.token.expired
        ? `The saved token expired on ${when(conn.token.expires_at)}: the CRM will refuse it until a new one is saved here.`
        : `The saved token is valid until ${when(conn.token.expires_at)}.`)
    : null;

  const form_ = h("form", {
    class: "cfg-form",
    onsubmit: (e) => { e.preventDefault(); if (!busy && Object.keys(changeOf()).length > 0) void save(); },
  },
  flag("enabled", "Send every saved activity to the CRM", { strong: true, source: conn.source?.enabled }),
  field("config-url", "CRM address (POST)", text("url", { type: "url", placeholder: "https://…/services/activities" }), {
    source: conn.source?.url,
    hint: "The full address of the CRM's activity service, e.g. https://crm.yourcompany.com/services/activities. It must be https.",
  }),
  h("div", { class: "cfg-grid-2" },
    secret("client_access_key", "ClientAccessKey", "Sent as the ClientAccessKey header."),
    secret("api_key", "X-Api-Key", "Sent as the X-Api-Key header."),
    field("config-reg_id", "RegID", text("reg_id", { class: "aa-input cfg-mono" }), { source: conn.source?.reg_id, hint: "Sent as the RegID header." }),
    field("config-uuqid", "UUQID", text("uuqid", { class: "aa-input cfg-mono" }), {
      source: conn.source?.uuqid, hint: "The CRM user the activities are filed under: the UUQID header and uuqid in the body.",
    })),
  h("div", { class: "cfg-tight" },
    secret("bearer_token", "Bearer token", "The CRM login token, sent as Authorization: Bearer …. Paste it with or without the word Bearer.", true),
    token),
  h("div", { class: "cfg-checks" },
    flag("is_potential", "Mark activities as potential (IsPotential)"),
    flag("send_files", "Send the first attachment (FileBase64)")),
  errorSlot,
  h("div", { class: "cfg-actions" }, saveBtn, resetBtn,
    h("span", { class: "cfg-small" }, `Saved in data/${conn.file} on the server. Secret values are never shown again.`)));

  const right = conn.active
    ? pill("ok", "check-circle", "Sending to the CRM")
    : pill("warn", "exclamation-triangle", `Not sending: ${conn.problem ?? ""}`);
  const el = card({ title: "CRM connection", subtitle: "Where saved activities are sent, and the values the CRM checks on every request.", right }, form_);
  update();
  return { el };
}

// ------------------------------------------------------------------------------ the CRM's client lists
const SHARED_FIELDS = ["enabled", "key_header", "use_crm_headers", "hide_demo_clients", "refresh_hours"];
const LIST_FIELDS = ["name", "url", "client_type", "method", "body", "list_path", "id_field", "name_field", "description_field"];
const REFRESH = [[1, "Every hour"], [6, "Every 6 hours"], [24, "Every day"], [0, "Only when I press Load"]];
const MAX_LISTS = 10;
const KIND_NAME = { fund: "Fund Client", exec: "Company Exec" };
const listName = (l, n) => (l.name ?? "").trim() || `${l.client_type === "exec" ? "Company exec" : "Fund client"} list ${n}`;

/** A list on the screen: `key` tells which one is which, also for a new one with no id yet. */
let newRows = 0;
const rowOf = (l) => ({ ...l, key: l.id });
const blankRow = (client_type) => ({
  key: `new-${++newRows}`, name: client_type === "exec" ? "Company execs" : "Fund clients", url: "", client_type,
  method: "GET", body: "", list_path: "", id_field: "", name_field: "", description_field: "",
});
const specOf = (r) => {
  const spec = r.id ? { id: r.id } : {};
  for (const k of LIST_FIELDS) spec[k] = typeof r[k] === "string" ? r[k].trim() : r[k];
  return spec;
};
const sameLists = (rows, saved) =>
  rows.length === saved.length && rows.every((r, i) => r.id === saved[i].id && LIST_FIELDS.every((k) => specOf(r)[k] === saved[i][k]));

/** The CRM's list addresses next to its activities address: …/services/activities → …/services/fundreps. */
export function suggestedListUrl(crmUrl, kind) {
  try {
    const u = new URL(crmUrl);
    if (u.protocol !== "https:" && u.hostname !== "127.0.0.1" && u.hostname !== "localhost") return "";
    const base = u.pathname.replace(/\/[^/]*$/, "");
    return `${u.origin}${base}/${kind === "exec" ? "companyreps" : "fundreps"}?pageIndex=1&pageSize=100&offset=1`;
  } catch {
    return "";
  }
}

function clientListCard({ src, crmUrl, busy: initialBusy, live, onSaved, onLoaded }) {
  // The two usual addresses are always on screen: filled in from the CRM's address when not saved yet.
  const savedLists = src.lists ?? [];
  let rows = savedLists.map(rowOf);
  for (const kind of ["fund", "exec"]) {
    if (!rows.some((r) => r.client_type === kind)) rows.push({ ...blankRow(kind), url: suggestedListUrl(crmUrl, kind) });
  }
  const form = Object.fromEntries(SHARED_FIELDS.map((k) => [k, src[k]]));
  form.enabled = src.enabled || (savedLists.length === 0 && !!suggestedListUrl(crmUrl, "fund"));
  let apiKey = "";
  let keyCleared = false;
  let busy = initialBusy ?? null;
  const st = src.state ?? {};
  const im = src.imported ?? { total: 0, fund: 0, exec: 0 };
  const fromEnv = src.source?.lists === "env";
  const src_ = { ...src, lists: savedLists };

  const derive = () => {
    const used = rows.filter((r) => (r.url ?? "").trim());          // an emptied address is not used
    const change = {};
    for (const k of SHARED_FIELDS) {
      const v = typeof form[k] === "string" ? form[k].trim() : form[k];
      if (v !== src_[k]) change[k] = v;
    }
    if (apiKey.trim()) change.api_key = apiKey.trim();
    else if (keyCleared) change.api_key = "";
    if (!sameLists(used, src_.lists)) change.lists = used.map(specOf);
    const dirty = Object.keys(change).length > 0;
    const kh = form.key_header ?? "";
    const headerMode = kh === "X-Api-Key" ? "x" : kh.toLowerCase() === "authorization" ? "bearer" : "other";
    const willLoad = !!form.enabled && used.length > 0;
    return { used, change, dirty, headerMode, willLoad };
  };
  const main = (kind) => rows.find((r) => r.client_type === kind);
  const stateOf = (r) => (r?.id ? st.lists?.[r.id] : undefined);
  const setRow = (key, patch) => {
    const r = rows.find((x) => x.key === key);
    if (r) Object.assign(r, patch);
    sync();
  };

  // ---- the two usual addresses
  const top = ["fund", "exec"].map((kind) => {
    const id = `clients-${kind}-url`;
    const input = h("input", {
      id, type: "url", class: "aa-input", spellcheck: "false", autocomplete: "off",
      placeholder: kind === "fund" ? "https://…/services/fundreps?pageIndex=1&pageSize=100&offset=1" : "https://…/services/companyreps?pageIndex=1&pageSize=100&offset=1",
      oninput: (e) => {
        const r = main(kind);
        if (r) setRow(r.key, { url: e.target.value });
        else {
          rows.push({ ...blankRow(kind), url: e.target.value });
          sync();
        }
      },
    });
    const status = h("div", { class: "cfg-list-status" });
    const el = field(id, kind === "fund" ? "Fund clients address" : "Company execs address", h("div", {}, input, status));
    return { kind, input, status, el, shown: undefined };
  });

  // ---- what happened at the last load
  const last = (st.last_ok_at || st.last_error) ? h("div", { class: "cfg-last" },
    st.last_ok_at ? h("p", { class: "cfg-last-ok" },
      `Last loaded ${when(st.last_ok_at)}${st.trigger === "automatic" ? " (automatic refresh)" : ""}: `
      + `${num(st.total)} clients, ${st.added} new, ${st.updated} changed, ${st.removed} removed.`) : null,
    st.last_error ? h("p", { class: "cfg-error" }, icon("exclamation-triangle"), " ",
      h("span", {},
        `${st.last_error_at ? `${when(st.last_error_at)}: ` : ""}${st.last_error}`
        + `${im.total > 0 && !/kept/.test(st.last_error) ? " The clients loaded before are still used." : ""}`
        + `${/login again|refused/i.test(st.last_error) ? " Put a new Bearer token in the CRM connection above, then load again." : ""}`)) : null) : null;

  const errorSlot = h("div", {});
  const testSlot = h("div", {});
  const setError = (text) => render(errorSlot, text ? errorLine(text, "cfg-error-block") : null);
  const setTest = (test) => render(testSlot, test ? testResult(test) : null);

  // ---- buttons
  const submit = button({ variant: "primary", iconName: "floppy", text: "Save", type: "submit", dataset: { cfgFocus: "save-clients" } });
  const testBtn = button({ iconName: "eye", text: "Test", onclick: () => void runTest() });

  // ---- advanced settings
  const keyField = secretField({
    name: "clients-api-key", label: "Client list API key", hint: "Only if the CRM gave a separate key for its lists. It is sent to every address.",
    info: src.secret ?? { set: false, ends: null }, source: src.source?.api_key,
    onInput: (v) => { apiKey = v; keyCleared = false; sync(); },
    onClear: () => { keyCleared = true; sync(); },
  });
  const headerSelect = select("clients-header",
    [["x", "X-Api-Key: <key>"], ["bearer", "Authorization: Bearer <key>"], ["other", "Another header…"]], derive().headerMode,
    (v) => { form.key_header = v === "x" ? "X-Api-Key" : v === "bearer" ? "Authorization" : ""; sync(); },
    { "aria-describedby": "clients-header-hint" });
  const headerName = h("input", {
    "aria-label": "Header name", class: "aa-input cfg-mono", placeholder: "ApiKey", spellcheck: "false", autocomplete: "off",
    oninput: (e) => { form.key_header = e.target.value.replace(/[^A-Za-z0-9-]/g, ""); sync(); },
  });
  const refreshSelect = h("select", { id: "clients-refresh", class: "form-select cfg-select cfg-narrow", onchange: (e) => { form.refresh_hours = Number(e.target.value); sync(); } });
  let refreshOptions = "";
  const enabledBox = checkbox("Fill the Fund Client list from the CRM", form.enabled, (v) => { form.enabled = v; sync(); }, { strong: true, source: src.source?.enabled });
  const crmHeadersBox = checkbox("Send the CRM connection's login (ClientAccessKey, RegID, UUQID, token)", form.use_crm_headers, (v) => { form.use_crm_headers = v; sync(); });
  const hideDemoBox = checkbox("Hide the demo clients once the CRM's clients are loaded", form.hide_demo_clients, (v) => { form.hide_demo_clients = v; sync(); });

  const usedCount = h("span", { class: "cfg-legend-note" });
  const editorsBox = h("div", { class: "cfg-lists" });
  const editors = new Map();   // row key -> list editor
  const addFund = button({ iconName: "plus-lg", text: "Add a fund client address", onclick: () => addRow("fund") });
  const addExec = button({ iconName: "plus-lg", text: "Add a company exec address", onclick: () => addRow("exec") });
  const addRow = (kind) => {
    const r = blankRow(kind);
    rows = [...rows, r];
    sync();
    editors.get(r.key)?.focus();
  };
  const removeRow = (key) => {
    rows = rows.filter((x) => x.key !== key);
    sync();
    addFund.focus();
  };

  const formEl = h("form", {
    class: "cfg-form",
    onsubmit: (e) => {
      e.preventDefault();
      const { dirty, willLoad } = derive();
      if (busy === null && (dirty || willLoad)) void saveAndLoad();
    },
  },
  enabledBox.el,
  fromEnv ? h("p", { class: "cfg-small" }, "The addresses come from CRM_CLIENTS_URL / CRM_EXECS_URL in backend/.env. Saving here keeps your changes on this tab instead.") : null,
  h("div", { class: "cfg-grid-2" }, top.map((t) => t.el)),
  last,
  errorSlot,
  testSlot,
  h("div", { class: "cfg-actions" }, submit, testBtn,
    h("span", { class: "cfg-small" }, "Test reads the lists and changes nothing. Every page of a list is read.")),
  h("details", { class: "cfg-details" },
    h("summary", {}, "Advanced settings (a separate API key, more addresses, fields, refresh)"),
    h("div", { class: "cfg-details-body" },
      h("div", { class: "cfg-grid-2" },
        keyField.el,
        field("clients-header", "Send the key as", h("div", { class: "cfg-row" }, headerSelect, headerName), { hint: "The header the CRM expects the key in." })),
      h("div", { class: "cfg-checks" }, crmHeadersBox.el, hideDemoBox.el),
      field("clients-refresh", "Refresh the lists", refreshSelect),
      h("fieldset", { class: "cfg-fieldset" },
        h("legend", { class: "cfg-legend" }, "All addresses ", usedCount),
        editorsBox,
        h("div", { class: "cfg-row cfg-wrap" }, addFund, addExec)))));

  function sync() {
    const { used, dirty, headerMode, willLoad } = derive();
    // the two usual addresses
    for (const t of top) {
      const r = main(t.kind);
      setValue(t.input, r?.url ?? "");
      const state = stateOf(r);
      if (t.shown !== state) {
        t.shown = state;
        render(t.status, listStatus(state));
      }
    }
    enabledBox.input.checked = !!form.enabled;
    crmHeadersBox.input.checked = !!form.use_crm_headers;
    hideDemoBox.input.checked = !!form.hide_demo_clients;
    keyField.update(apiKey, keyCleared);
    headerSelect.value = headerMode;
    headerName.hidden = headerMode !== "other";
    setValue(headerName, form.key_header);
    const opts = REFRESH.some(([hrs]) => hrs === form.refresh_hours) ? REFRESH : [...REFRESH, [form.refresh_hours, `Every ${form.refresh_hours} hours`]];
    const optsKey = opts.map(([v]) => v).join(",");
    if (optsKey !== refreshOptions) {
      refreshOptions = optsKey;
      render(refreshSelect, opts.map(([v, label]) => h("option", { value: String(v) }, label)));
    }
    refreshSelect.value = String(form.refresh_hours);
    usedCount.textContent = `(${used.length} of ${MAX_LISTS} used)`;
    // the list editors, in order, without moving those already in place
    const keys = new Set(rows.map((r) => r.key));
    for (const [key, ed] of editors) if (!keys.has(key)) { ed.el.remove(); editors.delete(key); }
    rows.forEach((r, i) => {
      let ed = editors.get(r.key);
      if (!ed) {
        ed = listEditor({ onChange: (patch) => setRow(r.key, patch), onRemove: () => removeRow(r.key) });
        editors.set(r.key, ed);
      }
      ed.update(r, i + 1, stateOf(r));
      if (editorsBox.children[i] !== ed.el) editorsBox.insertBefore(ed.el, editorsBox.children[i] ?? null);
    });
    addFund.disabled = rows.length >= MAX_LISTS;
    addExec.disabled = rows.length >= MAX_LISTS;
    // buttons
    submit.disabled = busy !== null || (!dirty && !willLoad) || (!dirty && !!src.problem);
    setIcon(submit, busy === "save" ? BUSY : willLoad ? "arrow-clockwise" : "floppy");
    setText(submit, willLoad ? (dirty ? "Save and load clients" : "Load clients now") : "Save");
    testBtn.disabled = busy !== null || used.length === 0;
    setIcon(testBtn, busy === "test" ? BUSY : "eye");
  }

  const setBusy = (b) => { busy = b; sync(); };

  async function runTest() {
    const { change } = derive();
    setBusy("test");
    setError(null);
    try {
      setTest(await configApi.testClientSource(change));
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(null);
    }
  }

  /** Saves what changed, then (when the lists are on) loads the clients. Saving draws the card
   *  again: what follows (busy, an error) goes to the card on the screen (live()). */
  async function saveAndLoad() {
    const { change, dirty, willLoad } = derive();
    setBusy("save");
    setError(null);
    let saved = src;
    try {
      if (dirty) {
        saved = await configApi.saveClientSource(change);
        onSaved(saved, willLoad ? "save" : null);
        if (!willLoad) toast("Client list settings saved.", "success");
      }
      if (!willLoad) return;
      const r = await configApi.loadClients();
      const { total, added, updated, removed, lists } = r.result;
      onLoaded(r.clients_source, r.records);
      const failed = lists.filter((l) => !l.ok);
      toast(`${num(total)} clients in the form from ${lists.length - failed.length} of ${lists.length} lists `
        + `(${added} new, ${updated} changed, ${removed} removed).`, "success");
      for (const l of failed) toast(`${l.name} could not be loaded: ${l.error}. Its ${l.kept ?? 0} clients from before are kept.`, "warning");
    } catch (e) {
      (live() ?? self).setError(dirty && saved !== src ? `Saved, but the clients could not be loaded: ${message(e)}` : message(e));
    } finally {
      (live() ?? self).setBusy(null);
    }
  }

  const counts = [im.fund && `${num(im.fund)} fund`, im.exec && `${num(im.exec)} exec`].filter(Boolean).join(", ");
  const right = im.total > 0 && src.enabled
    ? pill("ok", "check-circle", `${num(im.total)} clients in the form (${counts})`)
    : pill("muted", null, im.total > 0 ? `Off: ${num(im.total)} clients loaded but not used` : "Not loaded: the form shows the demo clients");
  const el = card({
    title: "Client lists from the CRM",
    subtitle: "The form's Fund Client list is filled from the CRM: its fund clients and its company execs, merged. They are read with the CRM connection's login above.",
    right,
  }, formEl);
  const self = { el, setError, setBusy };
  sync();
  return self;
}

/** How a list did at its last load, under its address. */
function listStatus(state) {
  if (state?.error) return h("p", { class: "cfg-list-error" }, icon("exclamation-triangle"), " ", state.error);
  if (state?.ok_at) {
    return h("p", { class: "cfg-list-ok" },
      `${num(state.total)} loaded${state.pages && state.pages > 1 ? ` from ${state.pages} pages` : ""}, ${when(state.ok_at)}`);
  }
  return null;
}

/** One address of the advanced list: built once, then updated as the row changes. */
function listEditor({ onChange, onRemove }) {
  const title = h("p", { class: "cfg-list-title" });
  const stateSlot = h("span", { class: "cfg-list-head-state" });
  const remove = button({ variant: "quiet", iconName: "trash", text: "Remove", cls: "cfg-btn-remove", onclick: onRemove });
  const labels = {};
  const label = (f, text) => (labels[f] = h("label", { class: "cfg-label" }, text));
  const wrap = (f, text, control, hint) => h("div", { class: "cfg-field" }, h("div", { class: "cfg-label-row" }, label(f, text)), control, hint ?? null);
  const textIn = (f, props = {}) => h("input", {
    class: "aa-input", spellcheck: "false", autocomplete: "off", oninput: (e) => onChange({ [f]: e.target.value }), ...props,
  });
  const inputs = {
    name: textIn("name", { maxlength: 60, placeholder: "Fund clients", spellcheck: null }),
    client_type: select(null, clientTypeOptions, "fund", (v) => onChange({ client_type: v })),
    url: textIn("url", { type: "url" }),
    method: select(null, [["GET", "GET"], ["POST", "POST"]], "GET", (v) => onChange({ method: v })),
    body: h("textarea", {
      rows: 3, class: "aa-input cfg-mono cfg-mono-small", spellcheck: "false", placeholder: '{"pageSize": 10000}',
      oninput: (e) => onChange({ body: e.target.value }),
    }),
    list_path: textIn("list_path", { class: "aa-input cfg-mono" }),
    id_field: textIn("id_field", { class: "aa-input cfg-mono" }),
    name_field: textIn("name_field", { class: "aa-input cfg-mono" }),
    description_field: textIn("description_field", { class: "aa-input cfg-mono" }),
  };
  const urlHint = h("p", { class: "cfg-hint" });
  const bodyField = wrap("body", "Request body (JSON, optional)", inputs.body);

  const el = h("div", { class: "cfg-list", role: "group" },
    h("div", { class: "cfg-list-head" }, title, h("div", { class: "cfg-row cfg-center" }, stateSlot, remove)),
    h("div", { class: "cfg-grid-name" },
      wrap("name", "Name", inputs.name),
      wrap("client_type", "Its clients are sent as", inputs.client_type)),
    h("div", { class: "cfg-grid-url" },
      wrap("url", "Address", inputs.url, urlHint),
      wrap("method", "Method", inputs.method)),
    bodyField,
    h("details", { class: "cfg-details" },
      h("summary", {}, "Where the clients are in the answer (found automatically; set only if Test cannot find them)"),
      h("div", { class: "cfg-details-body cfg-grid-2" },
        wrap("list_path", "List", inputs.list_path),
        wrap("id_field", "CRM number of a client", inputs.id_field),
        wrap("name_field", "Name", inputs.name_field),
        wrap("description_field", "Description (optional)", inputs.description_field))));

  let lastState;
  const update = (row, n, state) => {
    const name = listName(row, n);
    const exec = row.client_type === "exec";
    title.textContent = `${n}. ${name}`;
    el.setAttribute("aria-label", name);
    remove.setAttribute("aria-label", `Remove ${name}`);
    for (const [f, control] of Object.entries(inputs)) {
      const id = `list-${n}-${f === "client_type" ? "type" : f}`;
      control.id = id;
      labels[f].htmlFor = id;
      if (f === "client_type" || f === "method") control.value = row[f];
      else setValue(control, row[f]);
    }
    urlHint.id = `list-${n}-url-hint`;
    inputs.url.setAttribute("aria-describedby", urlHint.id);
    urlHint.textContent = `The CRM's address that lists the ${exec ? "company execs" : "fund clients"}. A list in pages (pageIndex, page or offset in the address) is read to its last page; a larger pageSize means fewer requests.`;
    inputs.url.placeholder = exec ? "https://…/services/companyexecs" : "https://…/services/fundclients";
    inputs.id_field.placeholder = exec ? "e.g. IdComprep" : "e.g. IdFrep";
    inputs.name_field.placeholder = "e.g. Name, or FirstName+LastName";
    inputs.list_path.placeholder = "e.g. data or result.items";
    inputs.description_field.placeholder = exec ? "e.g. Designation" : "e.g. CompanyName";
    bodyField.hidden = row.method !== "POST";
    if (state !== lastState) {
      lastState = state;
      render(stateSlot,
        state?.ok_at && !state.error ? h("span", { class: "cfg-small" },
          `${num(state.total)} loaded${state.pages && state.pages > 1 ? ` (${state.pages} pages)` : ""} ${when(state.ok_at)}`) : null,
        state?.error ? h("span", { class: "cfg-list-error" }, icon("exclamation-triangle"), " ", state.error) : null);
    }
  };
  return { el, update, focus: () => inputs.name.focus() };
}

/** What Test found: per list, how many entries, where the clients were found, a sample. */
function testResult(test) {
  if (test.error && (test.lists ?? []).length === 0) {
    return h("p", { role: "status", class: "cfg-test-failed" }, icon("exclamation-triangle"), " Test failed: ", test.error);
  }
  const lists = test.lists ?? [];
  const passed = lists.filter((l) => l.ok).length;
  return h("div", { role: "status", class: "cfg-test" },
    h("p", { class: test.ok ? "cfg-test-ok" : "cfg-test-bad" },
      test.ok
        ? `Test passed: ${num(test.merged)} clients would be in the form after merging the ${lists.length} list${lists.length === 1 ? "" : "s"}. Nothing was changed.`
        : `${passed} of ${lists.length} lists could be read; ${num(test.merged)} clients from those. Nothing was changed.`),
    lists.map(listTest));
}

function listTest(l) {
  const head = () => [h("span", { class: "cfg-strong" }, l.name), " ", h("span", { class: "cfg-quiet" }, `(${KIND_NAME[l.client_type] ?? l.client_type})`)];
  if (!l.ok) {
    return h("p", { class: "cfg-test-failed" }, icon("exclamation-triangle"), " ", h("span", {}, head(), `: ${l.error ?? ""}`));
  }
  const skipped = Object.entries(l.skipped ?? {});
  const d = l.detected;
  return h("div", { class: "cfg-test-list" },
    h("p", { class: "cfg-test-ok" }, head(),
      `: ${num(l.found)} entries found${l.pages && l.pages > 1 ? ` on ${l.pages} pages` : ""}, ${num(l.usable)} can be loaded`
      + `${skipped.length > 0 ? ` (skipped: ${skipped.map(([why, n]) => `${n} ${why}`).join(", ")})` : ""}.`),
    l.note ? h("p", { class: "cfg-test-note" }, `Note: ${l.note}.`) : null,
    d ? h("p", { class: "cfg-test-read" },
      "Read from: list ", h("code", {}, d.list_path || "(the whole answer)"),
      ", number ", h("code", {}, d.id_field), ", name ", h("code", {}, d.name_field),
      d.description_field ? [", description ", h("code", {}, d.description_field)] : null, ".") : null,
    l.sample && l.sample.length > 0 ? h("div", { class: "table-responsive" }, h("table", { class: "cfg-sample" },
      h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "CRM number"), h("th", { scope: "col" }, "Name"), h("th", { scope: "col" }, "Shown under it"))),
      h("tbody", {}, l.sample.map((r) => h("tr", {},
        h("td", { class: "cfg-mono" }, r.crm_id), h("td", {}, r.label), h("td", { class: "cfg-quiet" }, r.sublabel ?? "")))))) : null,
    l.first_entry ? h("details", { class: "cfg-first-entry" },
      h("summary", {}, "The first entry as the CRM sent it"),
      h("pre", { class: "cfg-pre" }, l.first_entry)) : null);
}

// ------------------------------------------------------------------------------ CRM records
function recordsCard(initial, onChange) {
  let records = initial;
  let kind = "clients";
  let filter = "";
  const rowEls = new Map();   // row key -> record row (keeps what is being typed in a row)

  const tabs = KINDS.map((k) => {
    const count = h("span", { class: "cfg-tab-count" });
    const b = h("button", {
      type: "button", role: "tab", id: `cfg-tab-${k.kind}`, "aria-controls": "cfg-records-panel", class: "cfg-tab",
      onclick: () => choose(k.kind),
    }, k.label, " ", count);
    return { k, b, count };
  });
  const tablist = h("div", {
    class: "cfg-tabs", role: "tablist", "aria-label": "Kind of record",
    onkeydown: (e) => {
      const i = KINDS.findIndex((k) => k.kind === kind);
      const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
      const to = e.key === "Home" ? 0 : e.key === "End" ? KINDS.length - 1 : step ? (i + step + KINDS.length) % KINDS.length : -1;
      if (to < 0) return;
      e.preventDefault();
      choose(KINDS[to].kind);
      tabs[to].b.focus();
    },
  }, tabs.map((t) => t.b));

  const problemSlot = h("div", { class: "cfg-slot" });
  const importedSlot = h("div", { class: "cfg-slot" });
  const addSlot = h("div", {});
  const fieldName = h("span", { class: "cfg-mono" });
  const filterInput = h("input", {
    id: "config-filter", class: "aa-input cfg-filter", placeholder: "Filter…", type: "search",
    oninput: (e) => { filter = e.target.value; drawList(); },
  });
  const list = h("ul", { class: "cfg-records" });
  const panel = h("div", { role: "tabpanel", id: "cfg-records-panel", class: "cfg-records-panel" },
    importedSlot, addSlot,
    h("div", { class: "cfg-records-bar" },
      h("p", { class: "cfg-records-field" }, "Sent to the CRM as ", fieldName),
      h("label", { for: "config-filter", class: "visually-hidden" }, "Filter the list"),
      filterInput),
    list);

  const el = card({
    title: "CRM records",
    subtitle: "The CRM's number for each choice in the form's lists. An activity that uses a choice without a number waits (held) until it gets one.",
  }, problemSlot, tablist, panel);

  function choose(k) {
    filter = "";
    filterInput.value = "";
    if (k === kind) {
      drawList();
      return;
    }
    kind = k;
    for (const r of rowEls.values()) r.el.remove();
    rowEls.clear();
    drawAdd();
    draw();
  }

  function drawAdd() {
    const meta = KINDS.find((k) => k.kind === kind);
    render(addSlot, addRecord(kind, meta.one, (recs) => setRecords(recs, true)).el);
  }

  function drawList() {
    const all = records.kinds?.[kind] ?? [];
    const q = filter.trim().toLowerCase();
    const rows = q ? all.filter((r) => `${r.label} ${r.sublabel ?? ""} ${r.crm_id ?? ""}`.toLowerCase().includes(q)) : all;
    const keys = rows.map((r) => `${r.id}|${r.crm_id}|${r.client_type}|${r.label}|${r.sublabel}`);
    const wanted = new Set(keys);
    for (const [key, r] of rowEls) if (!wanted.has(key)) { r.el.remove(); rowEls.delete(key); }
    list.querySelector(".cfg-records-empty")?.remove();
    rows.forEach((row, i) => {
      let r = rowEls.get(keys[i]);
      if (!r) {
        r = recordRow(row, kind, (recs) => setRecords(recs, true));
        rowEls.set(keys[i], r);
      }
      if (list.children[i] !== r.el) list.insertBefore(r.el, list.children[i] ?? null);
    });
    if (rows.length === 0) list.append(h("li", { class: "cfg-records-empty" }, "Nothing here."));
  }

  function draw() {
    render(problemSlot, records.problem ? h("p", { class: "cfg-notice cfg-notice-error" }, icon("exclamation-triangle"), " ", records.problem) : null);
    for (const t of tabs) {
      const on = t.k.kind === kind;
      const all = records.kinds?.[t.k.kind] ?? [];
      t.b.setAttribute("aria-selected", on ? "true" : "false");
      t.b.tabIndex = on ? 0 : -1;
      t.b.classList.toggle("cfg-tab-on", on);
      t.count.textContent = `${all.filter((r) => r.crm_id).length}/${all.length}`;
    }
    panel.setAttribute("aria-labelledby", `cfg-tab-${kind}`);
    render(importedSlot, kind === "clients" && records.imported_clients > 0
      ? h("p", { class: "cfg-notice cfg-notice-info" },
        `${num(records.imported_clients)} clients from the CRM's client lists are in the form and carry their CRM numbers already; they are not listed here. Below: clients added by hand.`)
      : null);
    fieldName.textContent = CRM_FIELD[kind];
    drawList();
  }

  /** New records from the server (`fromHere`: changed on this card, so the form's lists change). */
  function setRecords(recs, fromHere = false) {
    records = recs;
    draw();
    if (fromHere) onChange(recs);
  }

  drawAdd();
  draw();
  return { el, setRecords: (recs) => setRecords(recs, false) };
}

function addRecord(kind, one, onAdded) {
  let busy = false;
  const ready = () => label.value.trim() !== "" && /^\d{1,12}$/.test(crmId.value);
  const label = h("input", { id: `add-label-${kind}`, class: "aa-input", oninput: () => update() });
  const sublabel = h("input", {
    id: `add-sublabel-${kind}`, class: "aa-input", oninput: () => update(),
    placeholder: kind === "clients" ? "e.g. CFO, Contoso Ltd" : kind === "deals" ? "e.g. Open" : "",
  });
  const crmId = h("input", {
    id: `add-crm-${kind}`, class: "aa-input cfg-mono", inputmode: "numeric", placeholder: "7729",
    oninput: (e) => { const v = e.target.value.replace(/\D/g, "").slice(0, 12); setValue(e.target, v); update(); },
  });
  const type = kind === "clients" ? select("add-type", clientTypeOptions, "fund", () => update()) : null;
  const addBtn = button({ variant: "primary", iconName: "plus-lg", text: "Add", type: "submit", cls: "cfg-btn-full" });
  const errorSlot = h("div", {});
  const setError = (text) => render(errorSlot, text ? h("p", { role: "alert", class: "cfg-error cfg-error-block" }, text) : null);
  const update = () => {
    addBtn.disabled = !ready() || busy;
    setIcon(addBtn, busy ? BUSY : "plus-lg");
  };
  const cell = (id, text, control) => h("div", {}, h("label", { for: id, class: "cfg-label-small" }, text), control);

  const add = async () => {
    busy = true;
    setError(null);
    update();
    const name = label.value.trim();
    try {
      const res = await configApi.addRecord({
        kind, label: name, sublabel: sublabel.value.trim() || null, crm_id: crmId.value, client_type: kind === "clients" ? type.value : null,
      });
      onAdded(res.records);
      toast(`Added ${name}: it can be chosen in the form now.`, "success");
      label.value = "";
      sublabel.value = "";
      crmId.value = "";
    } catch (e) {
      setError(message(e));
    } finally {
      busy = false;
      update();
    }
  };

  const el = h("form", {
    class: "cfg-add",
    onsubmit: (e) => { e.preventDefault(); if (ready() && !busy) void add(); },
  },
  h("p", { class: "cfg-add-title" }, `Add a ${one} from the CRM`),
  h("div", { class: `cfg-add-grid${kind === "clients" ? " cfg-add-grid-clients" : ""}` },
    cell(label.id, "Name shown in the form", label),
    cell(sublabel.id, "Description (optional)", sublabel),
    cell(crmId.id, "CRM number", crmId),
    type ? cell("add-type", "Type", type) : null,
    h("div", { class: "cfg-add-go" }, addBtn)),
  errorSlot);
  update();
  return { el };
}

function recordRow(row, kind, onChange) {
  let busy = false;
  const errorSlot = h("div", {});
  const setError = (text) => render(errorSlot, text ? h("p", { role: "alert", class: "cfg-error cfg-error-block" }, text) : null);
  const savedId = row.crm_id ?? "";

  const nameIn = row.added ? h("input", { "aria-label": `Name of ${row.label}`, class: "aa-input", value: row.label, oninput: () => update() }) : null;
  const subIn = row.added ? h("input", {
    "aria-label": `Description of ${row.label}`, class: "aa-input", value: row.sublabel ?? "", placeholder: "Description", oninput: () => update(),
  }) : null;
  const type = kind === "clients"
    ? select(`type-${row.id}`, clientTypeOptions, row.client_type ?? "fund", () => update(), { "aria-label": `Type of ${row.label}` })
    : null;
  const crmId = h("input", {
    id: `crm-${row.id}`, class: "aa-input cfg-mono", inputmode: "numeric", placeholder: "—", value: savedId,
    disabled: !!row.fixed, title: row.fixed ? "This option's own id is its CRM number" : undefined,
    oninput: (e) => { setValue(e.target, e.target.value.replace(/\D/g, "").slice(0, 12)); update(); },
  });
  const saveBtn = button({ iconName: "floppy", text: "Save", type: "submit", "aria-label": `Save ${row.label}` });
  const removeBtn = row.added
    ? button({ iconName: "trash", cls: "cfg-btn-square cfg-danger", "aria-label": `Remove ${row.label}`, onclick: () => void remove() })
    : null;

  const values = () => ({
    id: crmId.value, clientType: type ? type.value : (row.client_type ?? "fund"),
    label: nameIn ? nameIn.value : row.label, sublabel: subIn ? subIn.value : (row.sublabel ?? ""),
  });
  const derive = () => {
    const v = values();
    const idChanged = v.id !== savedId || (kind === "clients" && v.id !== "" && v.clientType !== row.client_type);
    const renamed = !!row.added && (v.label.trim() !== row.label || v.sublabel.trim() !== (row.sublabel ?? ""));
    const dirty = (idChanged || renamed) && (!row.added || (v.id !== "" && v.label.trim() !== ""));
    return { v, idChanged, renamed, dirty };
  };
  const update = () => {
    saveBtn.disabled = !derive().dirty || busy;
    setIcon(saveBtn, busy ? BUSY : "floppy");
    if (removeBtn) removeBtn.disabled = busy;
  };

  const save = async () => {
    const { v, idChanged, renamed } = derive();
    busy = true;
    setError(null);
    update();
    const change = {};
    if (idChanged) {
      change.crm_id = v.id || null;
      if (kind === "clients" && v.id) change.client_type = v.clientType;
    }
    if (renamed) {
      change.label = v.label.trim();
      change.sublabel = v.sublabel.trim() || null;
    }
    try {
      onChange((await configApi.changeRecord(row.id, change)).records);
      toast(`Saved ${v.label.trim()}.`, "success");
    } catch (e) {
      setError(message(e));
    } finally {
      busy = false;
      update();
    }
  };
  const remove = async () => {
    if (!(await confirmAsk(`Remove ${row.label} from the form's list? Activities already saved keep it; any not yet sent that use it will wait.`, "Remove"))) return;
    busy = true;
    update();
    try {
      onChange((await configApi.removeRecord(row.id)).records);
      toast(`Removed ${row.label}.`, "success");
    } catch (e) {
      setError(message(e));
      busy = false;
      update();
    }
  };

  const el = h("li", { class: "cfg-record" },
    h("form", { class: "cfg-record-form", onsubmit: (e) => { e.preventDefault(); if (derive().dirty && !busy) void save(); } },
      h("div", { class: "cfg-record-main" },
        row.added
          ? h("div", { class: "cfg-grid-2 cfg-grid-tight" }, nameIn, subIn)
          : [h("p", { class: "cfg-record-label" }, row.label), row.sublabel ? h("p", { class: "cfg-record-sub" }, row.sublabel) : null],
        h("p", { class: "cfg-record-tags" },
          row.added ? h("span", { class: "cfg-tag cfg-tag-screen" }, "added here") : null,
          !row.crm_id ? h("span", { class: "cfg-record-missing" }, "No CRM number: activities that use it wait") : null)),
      type ? h("div", { class: "cfg-record-type" }, type) : null,
      h("div", { class: "cfg-record-id" },
        h("label", { for: crmId.id, class: "visually-hidden" }, `CRM number of ${row.label}`), crmId),
      saveBtn, removeBtn),
    errorSlot);
  update();
  return { el };
}

// ------------------------------------------------------------------------------ sending
function deliveryCard() {
  let status = null;
  let failed = false;
  let preview = null;   // { id, text }
  let timer = null;

  const refresh = () => {
    configApi.status().then((s) => { status = s; failed = false; draw(); }).catch(() => { failed = true; draw(); });
  };
  const stop = () => {
    if (timer !== null) clearInterval(timer);
    timer = null;
  };
  const tick = () => {
    if (!el.isConnected) { stop(); return; }
    if (document.hidden || el.closest("[hidden]")) return;   // the section is not on screen
    refresh();
  };
  /** Reads the status now and every 10 seconds from now. */
  const refreshNow = () => {
    stop();
    refresh();
    timer = setInterval(tick, REFRESH_MS);
  };

  const retry = async () => {
    try {
      const { requeued } = await configApi.retry();
      toast(requeued ? `${requeued} activit${requeued === 1 ? "y is" : "ies are"} being sent again.` : "Nothing was waiting.", "success");
      refresh();
    } catch (e) {
      toast(message(e), "error");
    }
  };
  const showPreview = async (id) => {
    if (preview?.id === id) {
      preview = null;
      draw();
      return;
    }
    try {
      const p = await configApi.preview(id);
      preview = { id, text: JSON.stringify({ url: p.url, headers: p.headers, warning: p.warning, body: p.body }, null, 2) };
    } catch (e) {
      preview = { id, text: message(e) };
    }
    draw();
  };

  const refreshBtn = button({ iconName: "arrow-clockwise", text: "Refresh", onclick: refresh });
  const retryBtn = button({ variant: "primary", iconName: "send", text: "Send waiting ones again", onclick: () => void retry(), disabled: true });
  const body = h("div", {});
  const el = card({
    title: "Sending",
    subtitle: "Every activity saved while sending is on, newest first. Refreshes every 10 seconds.",
    right: h("div", { class: "cfg-row" }, refreshBtn, retryBtn),
  }, body);

  function draw() {
    retryBtn.disabled = !status || status.held + status.failed === 0;
    // keep the focus on a "Show JSON" button when the list is drawn again
    const active = document.activeElement;
    const focusId = active && body.contains(active) ? active.dataset?.cfgFocus : null;
    render(body,
      failed ? h("p", { class: "cfg-error cfg-error-block" }, "Could not load the sending status.") : null,
      status ? [
        h("div", { class: "cfg-counts" }, STATUS_KINDS.map((k) =>
          h("span", { class: `cfg-status cfg-status-${k}` }, `${status[k]} ${k === "held" ? "waiting (held)" : k}`))),
        (status.recent ?? []).length === 0
          ? h("p", { class: "cfg-empty" }, "No activity has been queued for the CRM yet.")
          : h("ul", { class: "cfg-deliveries" }, status.recent.map((d) => {
            const open = preview?.id === d.activity_id;
            return h("li", { class: "cfg-delivery" },
              h("div", { class: "cfg-delivery-head" },
                h("span", { class: `cfg-status cfg-status-small cfg-status-${d.status}` }, d.status),
                h("span", { class: "cfg-mono cfg-delivery-id" }, d.activity_id),
                h("span", { class: "cfg-small" },
                  `saved ${when(d.queued_at)}${d.sent_at ? ` · sent ${when(d.sent_at)}` : ""}${d.attempts ? ` · ${d.attempts} attempt${d.attempts === 1 ? "" : "s"}` : ""}`),
                h("button", {
                  type: "button", class: "cfg-link", "aria-expanded": open ? "true" : "false",
                  dataset: { cfgFocus: `json-${d.activity_id}` }, onclick: () => void showPreview(d.activity_id),
                }, open ? "Hide JSON" : "Show JSON")),
              d.last_error && d.status !== "sent" ? h("p", { class: "cfg-delivery-error" }, d.last_error) : null,
              d.warning ? h("p", { class: "cfg-delivery-warning" }, d.warning) : null,
              open ? h("pre", { class: "cfg-pre cfg-pre-tall" }, preview.text) : null);
          })),
      ] : null);
    if (focusId) [...body.querySelectorAll("[data-cfg-focus]")].find((b) => b.dataset.cfgFocus === focusId)?.focus();
  }

  return { el, refreshNow, stop };
}
