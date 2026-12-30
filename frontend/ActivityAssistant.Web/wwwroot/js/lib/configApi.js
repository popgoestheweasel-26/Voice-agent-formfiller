// The Configuration tab's calls (backend/app/integration/crm_config.py and crm.py).
// The password, when the server asks for one, is kept in memory only: a reload asks again.
export class ConfigError extends Error {
    status;
    constructor(message, status) {
        super(message);
        this.status = status;
    }
}
let password = "";
export function setConfigPassword(value) {
    password = value;
}
async function call(path, init = {}) {
    const headers = { Accept: "application/json" };
    if (init.body)
        headers["Content-Type"] = "application/json";
    if (password)
        headers["X-Config-Password"] = password;
    const r = await fetch(path, { ...init, headers });
    if (!r.ok) {
        const body = await r.json().catch(() => null);
        throw new ConfigError(errorText(body?.detail) ?? `The server answered ${r.status}`, r.status);
    }
    return r.json();
}
function errorText(detail) {
    if (typeof detail === "string")
        return detail;
    if (Array.isArray(detail)) {
        // FastAPI's checks of the request body: [{loc: ["body", "crm_id"], msg: "..."}]
        return detail.map((d) => {
            const field = (d.loc ?? []).filter((x) => x !== "body").join(".");
            return field ? `${field}: ${d.msg}` : d.msg;
        }).join("; ");
    }
    return null;
}
const json = (method, body) => ({ method, body: JSON.stringify(body) });
export const configApi = {
    access: () => call("/api/crm/config/access"),
    load: () => call("/api/crm/config"),
    saveConnection: (change) => call("/api/crm/config/connection", json("PUT", change)),
    resetConnection: () => call("/api/crm/config/connection", { method: "DELETE" }),
    addRecord: (rec) => call("/api/crm/config/records", json("POST", rec)),
    changeRecord: (id, change) => call(`/api/crm/config/records/${encodeURIComponent(id)}`, json("PUT", change)),
    removeRecord: (id) => call(`/api/crm/config/records/${encodeURIComponent(id)}`, { method: "DELETE" }),
    status: () => call("/api/crm/status?limit=30"),
    preview: (activityId) => call(`/api/crm/preview/${encodeURIComponent(activityId)}`),
    retry: () => call("/api/crm/retry", { method: "POST" }),
    saveClientSource: (change) => call("/api/crm/config/clients-source", json("PUT", change)),
    testClientSource: (change) => call("/api/crm/config/clients-source/test", json("POST", change)),
    loadClients: () => call("/api/crm/config/clients-source/load", { method: "POST" }),
};
