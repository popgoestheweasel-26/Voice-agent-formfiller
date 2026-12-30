// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setConfigPassword } from "../../../ActivityAssistant.Web/wwwroot/js/lib/configApi.js";
import { mountConfigPanel } from "../../../ActivityAssistant.Web/wwwroot/js/ui/configPanel.js";

let calls = [];
let password = "";
let data;
let root;
let stop = () => {};

function config() {
  return {
    password_required: false,
    connection: {
      enabled: true, url: "https://crm.example.com/services/activities", reg_id: "reg-1", uuqid: "u-1",
      is_potential: true, send_files: true,
      secrets: {
        client_access_key: { set: true, ends: "abcd" }, api_key: { set: true, ends: "wxyz" }, bearer_token: { set: true, ends: "sig1" },
      },
      source: { url: "env", reg_id: "env", uuqid: "env", enabled: "env", is_potential: "default", send_files: "default",
        client_access_key: "env", api_key: "env", bearer_token: "env" },
      token: { expires_at: "2026-12-29T10:00+05:30", expired: true },
      problem: null, active: true, file: "crm_config.json",
    },
    records: {
      problem: null,
      imported_clients: 0,
      kinds: {
        clients: [{ id: "cli-001", label: "ABC Capital", sublabel: "Fund Client", crm_id: null, client_type: "fund", added: false, fixed: false }],
        deals: [{ id: "crm-deal-109", label: "HDFC Bank – Equity Fundraising", sublabel: null, crm_id: "109", client_type: null, added: true, fixed: false }],
        companies: [],
        research: [],
      },
    },
    clients_source: {
      enabled: false, key_header: "X-Api-Key", use_crm_headers: true, hide_demo_clients: true, refresh_hours: 24, lists: [],
      secret: { set: false, ends: null }, source: {}, problem: null, imported: { total: 0, fund: 0, exec: 0 }, state: {},
    },
  };
}

function reply(status, body) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

// ------------------------------------------------------------------------------ DOM helpers
// Plain-DOM stand-ins for the Testing Library queries the React tests used.
const norm = (s) => String(s ?? "").replace(/\s+/g, " ").trim();
const matches = (text, m) => (typeof m === "string" ? text === m : m.test(text));
const visible = (el) => !el.closest("[hidden]");
/** An element's own text (its text nodes, not its children's), as getByText reads it. */
const ownText = (el) => norm([...el.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join(""));

function one(found, what) {
  if (found.length !== 1) throw new Error(`${found.length} elements for ${what}`);
  return found[0];
}
const allByText = (m, within = root) => [...within.querySelectorAll("*")].filter((el) => visible(el) && matches(ownText(el), m));
const byText = (m, within = root) => one(allByText(m, within), `text ${m}`);
const queryByText = (m, within = root) => allByText(m, within)[0] ?? null;

function byLabel(m, within = root) {
  const fromLabels = [...within.querySelectorAll("label")]
    .filter((l) => matches(norm(l.textContent), m))
    .map((l) => l.control ?? (l.htmlFor ? document.getElementById(l.htmlFor) : l.querySelector("input, select, textarea")))
    .filter(Boolean);
  const fromAria = [...within.querySelectorAll("[aria-label]")].filter((el) => matches(norm(el.getAttribute("aria-label")), m));
  return one([...fromLabels, ...fromAria].filter(visible), `label ${m}`);
}

const nameOf = (b) => norm(b.getAttribute("aria-label") ?? b.textContent);
const buttons = (m, within = root) => [...within.querySelectorAll("button")].filter((b) => visible(b) && matches(nameOf(b), m));
const button = (m, within = root) => one(buttons(m, within), `button ${m}`);
const byDisplayValue = (v) => one([...root.querySelectorAll("input, textarea")].filter((el) => el.value === v), `value ${v}`);

/** Types a value as a user would: the field's input and change events. */
function change(el, value) {
  el.value = value;
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
}

async function waitFor(fn, timeout = 2000) {
  const end = Date.now() + timeout;
  for (;;) {
    try {
      return await fn();
    } catch (e) {
      if (Date.now() > end) throw e;
      await new Promise((r) => setTimeout(r, 10));
    }
  }
}
const find = (fn) => waitFor(fn);

function mount() {
  stop = mountConfigPanel(root);
}

// ------------------------------------------------------------------------------ setup
beforeEach(() => {
  calls = [];
  password = "";
  data = config();
  setConfigPassword("");
  root = document.createElement("div");
  root.className = "cfg-root";
  document.body.append(root);
  vi.stubGlobal("fetch", vi.fn(async (url, init) => {
    const method = init?.method ?? "GET";
    const headers = init?.headers ?? {};
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body, headers });
    if (password && headers["X-Config-Password"] !== password && url.startsWith("/api/crm/config")) {
      return reply(401, { detail: headers["X-Config-Password"] ? "wrong password" : "the Configuration password is needed" });
    }
    if (url === "/api/crm/config") return reply(200, data);
    if (url === "/api/crm/config/connection" && method === "PUT") {
      return reply(200, { ...data.connection, ...body, source: { ...data.connection.source, url: "screen" } });
    }
    if (url === "/api/crm/config/records" && method === "POST") {
      const rec = { id: `crm-cli-${body.crm_id}`, label: body.label, sublabel: "Fund Client", crm_id: body.crm_id, client_type: "fund", added: true, fixed: false };
      return reply(200, { id: rec.id, records: { ...data.records, kinds: { ...data.records.kinds, clients: [...data.records.kinds.clients, rec] } } });
    }
    if (url.startsWith("/api/crm/config/records/") && method === "PUT") {
      return reply(200, { records: { ...data.records, kinds: { ...data.records.kinds,
        clients: [{ ...data.records.kinds.clients[0], crm_id: "1234", client_type: "exec" }] } } });
    }
    if (url.startsWith("/api/crm/status")) {
      return reply(200, { enabled: true, problem: null, url: "", pending: 0, sent: 1, held: 1, failed: 0, recent: [
        { activity_id: "aaa70333e3ff", status: "held", attempts: 0, last_error: "no CRM id for client 'ABC Capital'", warning: null,
          crm_response: null, queued_at: "2026-12-29T15:10:44+05:30", sent_at: null },
      ] });
    }
    if (url === "/api/crm/retry") return reply(200, { requeued: 1 });
    if (url === "/api/crm/config/clients-source" && method === "PUT") {
      const lists = body.lists ? body.lists.map((l, i) => ({ ...l, id: l.id ?? `list-new${i}` })) : data.clients_source.lists;
      return reply(200, { ...data.clients_source, ...body, lists, api_key: undefined, problem: null,
        secret: body.api_key ? { set: true, ends: String(body.api_key).slice(-4) } : data.clients_source.secret });
    }
    if (url === "/api/crm/config/clients-source/test") {
      return reply(200, { ok: true, merged: 25, lists: [
        { id: "list-a", name: "Fund clients", url: "https://crm.example.com/services/fundclients", client_type: "fund", ok: true,
          found: 3, usable: 2, skipped: { "no number": 1 }, fields: ["IdFrep", "Name"],
          detected: { list_path: "data", id_field: "IdFrep", name_field: "Name", description_field: "" },
          first_entry: '{"IdFrep": 7729, "Name": "HDFC Fund Desk"}',
          sample: [{ crm_id: "7729", label: "HDFC Fund Desk", sublabel: "Fund Client" }, { crm_id: "7730", label: "Kotak Desk", sublabel: "Fund Client" }] },
        { id: "list-b", name: "Company execs", url: "https://crm.example.com/services/companyexecs", client_type: "exec", ok: true,
          found: 23, usable: 23, pages: 3, note: null, skipped: {}, fields: ["IdComprep", "Name"],
          detected: { list_path: "data", id_field: "IdComprep", name_field: "Name", description_field: "Designation" },
          first_entry: null, sample: [{ crm_id: "1234", label: "Sarah Chen", sublabel: "CEO, Contoso Ltd" }] },
      ] });
    }
    if (url === "/api/crm/config/clients-source/load") {
      return reply(200, { result: { added: 4, updated: 0, removed: 0, total: 4, duplicates_removed: 0, lists: [
          { id: "list-new0", name: "Fund clients", ok: true, total: 2, skipped: {} },
          { id: "list-new1", name: "Company execs", ok: true, total: 2, skipped: {} }] },
        clients_source: { ...data.clients_source, enabled: true, imported: { total: 4, fund: 2, exec: 2 },
          state: { last_ok_at: "2026-12-29T16:00:00+05:30", total: 4, added: 4, updated: 0, removed: 0 } },
        records: { ...data.records, imported_clients: 4 } });
    }
    return reply(404, { detail: "not found" });
  }));
});

afterEach(() => {
  // Every id on the screen is used once (two cards or rows with the same id break the labels).
  const ids = [...root.querySelectorAll("[id]")].map((el) => el.id);
  const dupes = ids.filter((id, i) => ids.indexOf(id) !== i);
  stop();
  root.remove();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  expect(dupes).toEqual([]);
});

describe("ConfigPanel", () => {
  it("asks for the password when the server needs one, and says when it is wrong", async () => {
    password = "open-sesame";
    mount();
    const input = await find(() => byLabel("Configuration password"));
    change(input, "nope");
    button(/open/i).click();
    expect((await find(() => one([...root.querySelectorAll("[role=alert]")], "alert"))).textContent).toContain("wrong password");
    change(input, "open-sesame");
    await waitFor(() => expect(button(/open/i).disabled).toBe(false));
    button(/open/i).click();
    expect(await find(() => byText("CRM connection"))).toBeTruthy();
    expect(calls.filter((c) => c.url === "/api/crm/config").at(-1)?.headers["X-Config-Password"]).toBe("open-sesame");
  });

  it("never fills in a secret, and saves only what was changed", async () => {
    mount();
    const token = await find(() => byLabel("Bearer token"));
    expect(token.value).toBe("");
    expect(token.getAttribute("placeholder")).toContain("ends …sig1");
    expect(byText(/saved token expired/i)).toBeTruthy();
    expect(byText(/No password protects this tab/)).toBeTruthy();
    const save = button(/save connection/i);
    expect(save.disabled).toBe(true);

    change(token, "new.jwt.token");
    change(byLabel("RegID"), " reg-2 ");
    save.click();
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ reg_id: "reg-2", bearer_token: "new.jwt.token" });
  });

  it("removes a secret only when asked to", async () => {
    mount();
    await find(() => byLabel("X-Api-Key"));
    const removes = buttons("Remove");
    removes[1].click();                                            // X-Api-Key
    button(/save connection/i).click();
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ api_key: "" });
  });

  it("adds a CRM record with its number and type", async () => {
    mount();
    const name = await find(() => byLabel("Name shown in the form"));
    const add = button(/^add$/i);
    change(name, "HDFC Fund Desk");
    expect(add.disabled).toBe(true);                               // no CRM number yet
    change(byLabel("CRM number"), "77a29");
    expect(byLabel("CRM number").value).toBe("7729");              // digits only
    add.click();
    await find(() => byDisplayValue("HDFC Fund Desk"));            // the new row, renamable
    expect(calls.find((c) => c.method === "POST")?.body).toEqual(
      { kind: "clients", label: "HDFC Fund Desk", sublabel: null, crm_id: "7729", client_type: "fund" });
  });

  it("gives a list option its CRM number", async () => {
    mount();
    const row = (await find(() => byText("ABC Capital"))).closest("li");
    expect(byText(/No CRM number/, row)).toBeTruthy();
    change(byLabel("CRM number of ABC Capital", row), "1234");
    change(one([...row.querySelectorAll("select")], "combobox"), "exec");
    button("Save ABC Capital", row).click();
    await waitFor(() => expect(calls.some((c) => c.url === "/api/crm/config/records/cli-001")).toBe(true));
    expect(calls.find((c) => c.url === "/api/crm/config/records/cli-001")?.body).toEqual({ crm_id: "1234", client_type: "exec" });
    await waitFor(() => expect(queryByText(/No CRM number/)).toBeNull());
  });

  it("shows what is waiting and sends it again", async () => {
    mount();
    expect(await find(() => byText("no CRM id for client 'ABC Capital'"))).toBeTruthy();
    button(/send waiting ones again/i).click();
    await waitFor(() => expect(calls.some((c) => c.url === "/api/crm/retry" && c.method === "POST")).toBe(true));
  });

  const FUND = "https://crm.example.com/services/fundreps?pageIndex=1&pageSize=100&offset=1";
  const EXEC = "https://crm.example.com/services/companyreps?pageIndex=1&pageSize=100&offset=1";
  const empty = { method: "GET", body: "", list_path: "", id_field: "", name_field: "", description_field: "" };

  it("fills in both list addresses from the CRM's address, and saves and loads them with one click", async () => {
    mount();
    const fund = await find(() => byLabel("Fund clients address"));
    expect(fund.value).toBe(FUND);
    expect(byLabel("Company execs address").value).toBe(EXEC);
    expect(byLabel(/Fill the Fund Client list from the CRM/).checked).toBe(true);
    button(/save and load clients/i).click();
    expect(await find(() => byText("4 clients in the form (2 fund, 2 exec)"))).toBeTruthy();
    expect(calls.find((c) => c.url === "/api/crm/config/clients-source")?.body).toEqual({ enabled: true, lists: [
      { name: "Fund clients", url: FUND, client_type: "fund", ...empty },
      { name: "Company execs", url: EXEC, client_type: "exec", ...empty },
    ] });
    expect(calls.some((c) => c.url === "/api/crm/config/clients-source/load")).toBe(true);
    expect(await find(() => byText(/4 clients from the CRM's client lists are in the form/))).toBeTruthy();
  });

  it("tests both addresses as they are on the screen, before saving them", async () => {
    mount();
    change(await find(() => byLabel("Company execs address")), "https://crm.example.com/services/execs");
    button(/^test$/i).click();
    expect(await find(() => byText(/Test passed: 25 clients would be in the form after merging the 2 lists/))).toBeTruthy();
    expect(byText("Kotak Desk")).toBeTruthy();
    expect(byText("CEO, Contoso Ltd")).toBeTruthy();
    expect(byText(/23 entries found on 3 pages, 23 can be loaded/)).toBeTruthy();
    expect(calls.find((c) => c.url === "/api/crm/config/clients-source/test")?.body.lists.map((l) => l.url))
      .toEqual([FUND, "https://crm.example.com/services/execs"]);
    expect(calls.some((c) => c.url === "/api/crm/config/clients-source")).toBe(false);   // nothing saved
  });

  it("drops an address that is emptied, keeps the other one's id, and shows each one's state", async () => {
    data.clients_source = { ...data.clients_source, enabled: true, imported: { total: 3, fund: 2, exec: 1 },
      lists: [
        { id: "list-a", name: "Fund clients", url: FUND, client_type: "fund", ...empty },
        { id: "list-b", name: "Company execs", url: EXEC, client_type: "exec", ...empty },
      ],
      state: { lists: { "list-a": { ok_at: "2026-12-29T16:00:00+05:30", total: 2, pages: 1 }, "list-b": { error: "HTTP 401: Login again!" } } } };
    mount();
    expect(await find(() => byText("3 clients in the form (2 fund, 1 exec)"))).toBeTruthy();
    expect(allByText("HTTP 401: Login again!").length).toBeGreaterThan(0);
    expect(button(/load clients now/i)).toBeTruthy();              // nothing changed yet
    change(byLabel("Company execs address"), "");
    button(/save and load clients/i).click();
    await waitFor(() => expect(calls.some((c) => c.url === "/api/crm/config/clients-source")).toBe(true));
    const body = calls.find((c) => c.url === "/api/crm/config/clients-source")?.body;
    expect(Object.keys(body)).toEqual(["lists"]);
    expect(body.lists.map((l) => l.id)).toEqual(["list-a"]);
  });

  it("keeps the lists off until asked when addresses were saved before", async () => {
    data.clients_source = { ...data.clients_source, enabled: false,
      lists: [{ id: "list-1", name: "Company execs", url: EXEC, client_type: "exec", ...empty }] };
    mount();
    expect((await find(() => byLabel(/Fill the Fund Client list from the CRM/))).checked).toBe(false);
    expect(byLabel("Fund clients address").value).toBe(FUND);     // suggested beside it
    button(/^save$/i).click();
    await waitFor(() => expect(calls.some((c) => c.url === "/api/crm/config/clients-source")).toBe(true));
    expect(calls.some((c) => c.url === "/api/crm/config/clients-source/load")).toBe(false);
  });

  // Not in the React tests: what the plain-DOM screen must keep without React's guarantees.
  it("shows server text as text, never as HTML", async () => {
    data.connection = { ...data.connection, active: false, problem: '<img src=x onerror="alert(1)">' };
    data.records.kinds.clients[0].label = "<b>ABC</b> Capital";
    mount();
    expect(await find(() => byText('Not sending: <img src=x onerror="alert(1)">'))).toBeTruthy();
    expect(byText("<b>ABC</b> Capital")).toBeTruthy();
    expect(root.querySelector("img, b")).toBeNull();
  });

  it("does not put a saved secret back into the page", async () => {
    mount();
    change(await find(() => byLabel("Bearer token")), "new.jwt.token");
    button(/save connection/i).click();
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    await waitFor(() => expect(byLabel("Bearer token").value).toBe(""));
    expect(root.innerHTML).not.toContain("new.jwt.token");
    expect(button(/save connection/i).disabled).toBe(true);
  });
});
