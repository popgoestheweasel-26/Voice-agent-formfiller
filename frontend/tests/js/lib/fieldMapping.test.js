import { describe, expect, it } from "vitest";
import { applyPatch, htmlToText } from "../../../ActivityAssistant.Web/wwwroot/js/lib/fieldMapping.js";
const base = () => ({
    fundClient: null,
    corporateAccess: false,
    deal: null,
    date: "2026-12-23",
    time: "15:29",
    topic: "Existing topic",
    activityFormat: "Call",
    companies: [{ id: "co-001", label: "ABC Capital" }],
    research: [],
    ccInternalTeam: true,
    files: [],
    notesHtml: "",
    transcription: "",
});
describe("applyPatch", () => {
    it("maps each key to its own field and leaves the rest untouched", () => {
        const r = applyPatch(base(), {
            fund_client: { id: "cli-001", label: "ABC Capital" },
            time: "15:00",
            activity_format: "Meeting Online",
        });
        expect(r.values.fundClient?.id).toBe("cli-001");
        expect(r.values.time).toBe("15:00");
        expect(r.values.activityFormat).toBe("Meeting Online");
        expect(r.values.topic).toBe("Existing topic");
        expect(r.values.date).toBe("2026-12-23");
        expect(r.values.ccInternalTeam).toBe(true);
        expect(r.applied.sort()).toEqual(["activity_format", "fund_client", "time"]);
    });
    it("adds companies without duplicates and removes by id", () => {
        const r = applyPatch(base(), {
            companies_add: [{ id: "co-001", label: "ABC Capital" }, { id: "co-002", label: "XYZ Finance" }],
        });
        expect(r.values.companies.map((c) => c.id)).toEqual(["co-001", "co-002"]);
        expect(r.added.companies?.map((c) => c.id)).toEqual(["co-002"]);
        const r2 = applyPatch(r.values, { companies_remove: ["co-002"], companies_add: [{ id: "co-003", label: "XYZ Financial Group" }] });
        expect(r2.values.companies.map((c) => c.id)).toEqual(["co-001", "co-003"]);
    });
    it("appends notes by default and replaces on request", () => {
        const r = applyPatch(base(), { notes_html: "<p>One</p>" });
        const r2 = applyPatch(r.values, { notes_html: "<p>Two</p>", notes_mode: "append" });
        expect(r2.values.notesHtml).toBe("<p>One</p><p>Two</p>");
        const r3 = applyPatch(r2.values, { notes_html: "<p>New</p>", notes_mode: "replace" });
        expect(r3.values.notesHtml).toBe("<p>New</p>");
    });
    it("sets checkboxes only when present in the patch", () => {
        const r = applyPatch(base(), { corporate_access: true });
        expect(r.values.corporateAccess).toBe(true);
        expect(r.values.ccInternalTeam).toBe(true);
    });
    it("flags values that fail verification", () => {
        const r = applyPatch(base(), { time: "25:99" });
        expect(r.failed[0].field).toBe("time");
        expect(r.applied).not.toContain("time");
    });
    it("clears only the fields asked for", () => {
        const r = applyPatch(base(), { clear: ["topic"] });
        expect(r.values.topic).toBe("");
        expect(r.values.companies).toHaveLength(1);
    });
});
describe("htmlToText", () => {
    it("turns editor HTML into readable text", () => {
        expect(htmlToText("<p>A &amp; B</p><ul><li>One</li><li>Two</li></ul>")).toBe("A & B\n• One\n• Two");
    });
});
