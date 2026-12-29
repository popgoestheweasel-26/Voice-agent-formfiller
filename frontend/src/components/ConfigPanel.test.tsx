// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { setConfigPassword, type CrmConfigData } from "../lib/configApi";
import { ConfigPanel } from "./ConfigPanel";

type Call = { url: string; method: string; body: unknown; headers: Record<string, string> };
let calls: Call[] = [];
let password = "";
let data: CrmConfigData;
let reactWarnings: string[] = [];

function config(): CrmConfigData {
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

function reply(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

beforeEach(() => {
  reactWarnings = [];
  const error = console.error;
  vi.spyOn(console, "error").mockImplementation((...a: unknown[]) => {
    if (String(a[0]).includes("same key") || String(a[0]).includes("unique \"key\"")) reactWarnings.push(String(a[0]));
    else error(...a);
  });
  calls = [];
  password = "";
  data = config();
  setConfigPassword("");
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const headers = (init?.headers ?? {}) as Record<string, string>;
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, method, body, headers });
    if (password && headers["X-Config-Password"] !== password && url.startsWith("/api/crm/config")) {
      return reply(401, { detail: headers["X-Config-Password"] ? "wrong password" : "the Configuration password is needed" });
    }
    if (url === "/api/crm/config") return reply(200, data);
    if (url === "/api/crm/config/connection" && method === "PUT") {
      return reply(200, { ...data.connection, ...(body as object), source: { ...data.connection.source, url: "screen" } });
    }
    if (url === "/api/crm/config/records" && method === "POST") {
      const b = body as { kind: "clients"; label: string; crm_id: string };
      const rec = { id: `crm-cli-${b.crm_id}`, label: b.label, sublabel: "Fund Client", crm_id: b.crm_id, client_type: "fund" as const, added: true, fixed: false };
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
      const b = body as Record<string, unknown> & { lists?: Record<string, unknown>[] };
      const lists = b.lists ? b.lists.map((l, i) => ({ ...l, id: l.id ?? `list-new${i}` })) : data.clients_source.lists;
      return reply(200, { ...data.clients_source, ...b, lists, api_key: undefined, problem: null,
        secret: b.api_key ? { set: true, ends: String(b.api_key).slice(-4) } : data.clients_source.secret });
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
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  expect(reactWarnings).toEqual([]);     // e.g. two cards with the same key
});

describe("ConfigPanel", () => {
  it("asks for the password when the server needs one, and says when it is wrong", async () => {
    password = "open-sesame";
    render(<ConfigPanel />);
    const input = await screen.findByLabelText("Configuration password");
    fireEvent.change(input, { target: { value: "nope" } });
    fireEvent.click(screen.getByRole("button", { name: /open/i }));
    expect((await screen.findByRole("alert")).textContent).toContain("wrong password");
    fireEvent.change(input, { target: { value: "open-sesame" } });
    fireEvent.click(screen.getByRole("button", { name: /open/i }));
    expect(await screen.findByText("CRM connection")).toBeTruthy();
    expect(calls.filter((c) => c.url === "/api/crm/config").at(-1)?.headers["X-Config-Password"]).toBe("open-sesame");
  });

  it("never fills in a secret, and saves only what was changed", async () => {
    render(<ConfigPanel />);
    const token = await screen.findByLabelText("Bearer token");
    expect((token as HTMLInputElement).value).toBe("");
    expect(token.getAttribute("placeholder")).toContain("ends …sig1");
    expect(screen.getByText(/saved token expired/i)).toBeTruthy();
    expect(screen.getByText(/No password protects this tab/)).toBeTruthy();
    const save = screen.getByRole("button", { name: /save connection/i });
    expect((save as HTMLButtonElement).disabled).toBe(true);

    fireEvent.change(token, { target: { value: "new.jwt.token" } });
    fireEvent.change(screen.getByLabelText("RegID"), { target: { value: " reg-2 " } });
    fireEvent.click(save);
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ reg_id: "reg-2", bearer_token: "new.jwt.token" });
  });

  it("removes a secret only when asked to", async () => {
    render(<ConfigPanel />);
    await screen.findByLabelText("X-Api-Key");
    const removes = screen.getAllByRole("button", { name: "Remove" });
    fireEvent.click(removes[1]);                                 // X-Api-Key
    fireEvent.click(screen.getByRole("button", { name: /save connection/i }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ api_key: "" });
  });

  it("adds a CRM record with its number and type", async () => {
    render(<ConfigPanel />);
    const name = await screen.findByLabelText("Name shown in the form");
    const add = screen.getByRole("button", { name: /^add$/i });
    fireEvent.change(name, { target: { value: "HDFC Fund Desk" } });
    expect((add as HTMLButtonElement).disabled).toBe(true);                                   // no CRM number yet
    fireEvent.change(screen.getByLabelText("CRM number"), { target: { value: "77a29" } });
    expect((screen.getByLabelText("CRM number") as HTMLInputElement).value).toBe("7729");   // digits only
    fireEvent.click(add);
    await screen.findByDisplayValue("HDFC Fund Desk");             // the new row, renamable
    expect(calls.find((c) => c.method === "POST")?.body).toEqual(
      { kind: "clients", label: "HDFC Fund Desk", sublabel: null, crm_id: "7729", client_type: "fund" });
  });

  it("gives a list option its CRM number", async () => {
    render(<ConfigPanel />);
    const row = (await screen.findByText("ABC Capital")).closest("li")!;
    expect(within(row).getByText(/No CRM number/)).toBeTruthy();
    fireEvent.change(within(row).getByLabelText("CRM number of ABC Capital"), { target: { value: "1234" } });
    fireEvent.change(within(row).getByRole("combobox"), { target: { value: "exec" } });
    fireEvent.click(within(row).getByRole("button", { name: "Save ABC Capital" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/crm/config/records/cli-001")).toBe(true));
    expect(calls.find((c) => c.url === "/api/crm/config/records/cli-001")?.body).toEqual({ crm_id: "1234", client_type: "exec" });
    await waitFor(() => expect(screen.queryByText(/No CRM number/)).toBeNull());
  });

  it("shows what is waiting and sends it again", async () => {
    render(<ConfigPanel />);
    expect(await screen.findByText("no CRM id for client 'ABC Capital'")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /send waiting ones again/i }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/crm/retry" && c.method === "POST")).toBe(true));
  });

  const FUND = "https://crm.example.com/services/fundreps?pageIndex=1&pageSize=100&offset=1";
  const EXEC = "https://crm.example.com/services/companyreps?pageIndex=1&pageSize=100&offset=1";
  const empty = { method: "GET", body: "", list_path: "", id_field: "", name_field: "", description_field: "" };

  it("fills in both list addresses from the CRM's address, and saves and loads them with one click", async () => {
    render(<ConfigPanel />);
    const fund = await screen.findByLabelText("Fund clients address") as HTMLInputElement;
    expect(fund.value).toBe(FUND);
    expect((screen.getByLabelText("Company execs address") as HTMLInputElement).value).toBe(EXEC);
    expect((screen.getByLabelText(/Fill the Fund Client list from the CRM/) as HTMLInputElement).checked).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: /save and load clients/i }));
    expect(await screen.findByText("4 clients in the form (2 fund, 2 exec)")).toBeTruthy();
    expect(calls.find((c) => c.url === "/api/crm/config/clients-source")?.body).toEqual({ enabled: true, lists: [
      { name: "Fund clients", url: FUND, client_type: "fund", ...empty },
      { name: "Company execs", url: EXEC, client_type: "exec", ...empty },
    ] });
    expect(calls.some((c) => c.url === "/api/crm/config/clients-source/load")).toBe(true);
    expect(await screen.findByText(/4 clients from the CRM's client lists are in the form/)).toBeTruthy();
    expect(reactWarnings).toEqual([]);
  });

  it("tests both addresses as they are on the screen, before saving them", async () => {
    render(<ConfigPanel />);
    fireEvent.change(await screen.findByLabelText("Company execs address"), { target: { value: "https://crm.example.com/services/execs" } });
    fireEvent.click(screen.getByRole("button", { name: /^test$/i }));
    expect(await screen.findByText(/Test passed: 25 clients would be in the form after merging the 2 lists/)).toBeTruthy();
    expect(screen.getByText("Kotak Desk")).toBeTruthy();
    expect(screen.getByText("CEO, Contoso Ltd")).toBeTruthy();
    expect(screen.getByText(/23 entries found on 3 pages, 23 can be loaded/)).toBeTruthy();
    expect((calls.find((c) => c.url === "/api/crm/config/clients-source/test")?.body as { lists: { url: string }[] }).lists.map((l) => l.url))
      .toEqual([FUND, "https://crm.example.com/services/execs"]);
    expect(calls.some((c) => c.url === "/api/crm/config/clients-source")).toBe(false);   // nothing saved
    expect(reactWarnings).toEqual([]);
  });

  it("drops an address that is emptied, keeps the other one's id, and shows each one's state", async () => {
    data.clients_source = { ...data.clients_source, enabled: true, imported: { total: 3, fund: 2, exec: 1 },
      lists: [
        { id: "list-a", name: "Fund clients", url: FUND, client_type: "fund", ...empty } as never,
        { id: "list-b", name: "Company execs", url: EXEC, client_type: "exec", ...empty } as never,
      ],
      state: { lists: { "list-a": { ok_at: "2026-12-29T16:00:00+05:30", total: 2, pages: 1 }, "list-b": { error: "HTTP 401: Login again!" } } } };
    render(<ConfigPanel />);
    expect(await screen.findByText("3 clients in the form (2 fund, 1 exec)")).toBeTruthy();
    expect(screen.getAllByText("HTTP 401: Login again!").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /load clients now/i })).toBeTruthy();       // nothing changed yet
    fireEvent.change(screen.getByLabelText("Company execs address"), { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /save and load clients/i }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/crm/config/clients-source")).toBe(true));
    const body = calls.find((c) => c.url === "/api/crm/config/clients-source")?.body as { lists: { id?: string }[] };
    expect(Object.keys(body)).toEqual(["lists"]);
    expect(body.lists.map((l) => l.id)).toEqual(["list-a"]);
  });

  it("keeps the lists off until asked when addresses were saved before", async () => {
    data.clients_source = { ...data.clients_source, enabled: false,
      lists: [{ id: "list-1", name: "Company execs", url: EXEC, client_type: "exec", ...empty } as never] };
    render(<ConfigPanel />);
    expect((await screen.findByLabelText(/Fill the Fund Client list from the CRM/) as HTMLInputElement).checked).toBe(false);
    expect((screen.getByLabelText("Fund clients address") as HTMLInputElement).value).toBe(FUND);   // suggested beside it
    fireEvent.click(screen.getByRole("button", { name: /^save$/i }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/crm/config/clients-source")).toBe(true));
    expect(calls.some((c) => c.url === "/api/crm/config/clients-source/load")).toBe(false);
  });
});
