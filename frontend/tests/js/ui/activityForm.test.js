// @vitest-environment jsdom
import { beforeAll, beforeEach, describe, expect, it } from "vitest";
import { loadLibs, until, viewHtml } from "./libs.js";
import { initActivityForm } from "../../../ActivityAssistant.Web/wwwroot/js/ui/activityForm.js";
import { useFormStore } from "../../../ActivityAssistant.Web/wwwroot/js/state/formStore.js";
import { useUiStore } from "../../../ActivityAssistant.Web/wwwroot/js/state/uiStore.js";

const FORMATS = ["Call", "Email", "Meeting In-Person", "Meeting Online", "Model", "Bespoke"];

beforeAll(() => {
  loadLibs();
  document.body.innerHTML = viewHtml("ActivityView/_ActivityForm.cshtml", [
    [/@if \(!Model\.MetaFromBackend\)\s*\{[\s\S]*?\n    \}/, ""],
    [/@foreach[^{]*\{[^}]*\}/,FORMATS.map((f) => `<option value="${f}">${f}</option>`).join("")],
    ["@(free ? 2000 : 200)", "2000"],
    ['@(free ? "Choose or type a format" : "Choose an option")', "Choose or type a format"],
    ["@Model.Meta.MaxFiles", "5"],
  ]);
  useUiStore.setState({ meta: { ...useUiStore.getState().meta, activity_formats: FORMATS, max_files: 2, strict_validation: false } });
  initActivityForm();
});
beforeEach(() => {
  useFormStore.getState().reset();
  useUiStore.setState({ reviewOpen: false, lastSaved: null, toasts: [] });
});

const field = (name) => document.getElementById(`field-${name}`);
const input = (name) => document.getElementById(`input-${name}`);
const selectedLabels = (name) => [...input(name).selectedOptions].map((o) => o.text);
const file = (name, size = 2048) => new File([new Uint8Array(size)], name);
function chooseFiles(list) {
  Object.defineProperty(input("files"), "files", { value: list, configurable: true });
  input("files").dispatchEvent(new Event("change"));
}

describe("activity form", () => {
  it("shows values filled by voice, marks them and flashes the field", () => {
    useFormStore.getState().applyVoicePatch({
      topic: "Q3 results",
      fund_client: { id: "cli-001", label: "ABC Capital" },
      companies_add: [{ id: "co-1", label: "ABC Technologies" }],
      activity_format: "Meeting Online",
    });
    expect(input("topic").value).toBe("Q3 results");
    expect(selectedLabels("fund_client")).toEqual(["ABC Capital"]);
    expect(selectedLabels("companies")).toEqual(["ABC Technologies"]);
    expect(selectedLabels("activity_format")).toEqual(["Meeting Online"]);
    expect(field("topic").querySelector(".aa-voice-badge").hidden).toBe(false);
    expect(field("topic").querySelector(".aa-control").classList.contains("aa-flash")).toBe(true);
  });

  it("sends what the user types to the form state, as a manual value", () => {
    input("topic").value = "Typed";
    input("topic").dispatchEvent(new Event("input"));
    input("corporate_access").checked = true;
    input("corporate_access").dispatchEvent(new Event("change"));
    const s = useFormStore.getState();
    expect(s.values.topic).toBe("Typed");
    expect(s.values.corporateAccess).toBe(true);
    expect(s.sources.topic).toBe("manual");
  });

  it("removes the voice badge when the user changes the field", () => {
    useFormStore.getState().applyVoicePatch({ topic: "By voice" });
    input("topic").value = "By hand";
    input("topic").dispatchEvent(new Event("input"));
    expect(field("topic").querySelector(".aa-voice-badge").hidden).toBe(true);
  });

  it("adds files once each, up to the limit, and says when some were left out", () => {
    chooseFiles([file("a.pdf"), file("a.pdf"), file("b.pdf"), file("c.pdf")]);
    expect(useFormStore.getState().values.files.map((f) => f.name)).toEqual(["a.pdf", "b.pdf"]);
    expect(document.getElementById("file-list").textContent).toContain("a.pdf (2 KB)");
    expect(document.getElementById("files-count").textContent).toBe("2 / 2 files");
    expect(document.getElementById("choose-files").disabled).toBe(true);
    expect(useUiStore.getState().toasts.at(-1).message).toMatch(/Only 2 files/);
    document.querySelector('[aria-label="Remove a.pdf"]').click();
    expect(useFormStore.getState().values.files.map((f) => f.name)).toEqual(["b.pdf"]);
  });

  it("marks missing required fields after the review has been opened once (strict mode)", async () => {
    useUiStore.setState({ meta: { ...useUiStore.getState().meta, strict_validation: true } });
    expect(field("fund_client").classList.contains("is-missing")).toBe(false);
    useUiStore.getState().setReviewOpen(true);
    useUiStore.getState().setReviewOpen(false);
    expect(field("fund_client").classList.contains("is-missing")).toBe(true);
    expect(field("fund_client").querySelector(".aa-note").textContent).toBe("Required");
    expect(input("topic").maxLength).toBe(200);
    useFormStore.getState().applyVoicePatch({ fund_client: { id: "cli-001", label: "ABC Capital" } });
    expect(field("fund_client").classList.contains("is-missing")).toBe(false);
    useUiStore.setState({ meta: { ...useUiStore.getState().meta, strict_validation: false } });
  });

  it("shows the assistant's question about a field", () => {
    useFormStore.getState().setAttention("deal", "Which deal did you mean?");
    expect(field("deal").classList.contains("needs-attention")).toBe(true);
    expect(field("deal").querySelector(".aa-note").textContent).toContain("Which deal did you mean?");
  });

  it("puts notes written by the assistant in the editor, and keeps the dictation in the Transcription tab", () => {
    useFormStore.getState().applyVoicePatch({ notes_html: "<p>Discussed the merger.</p>", notes_mode: "replace" });
    expect(document.querySelector("#notes-editor [contenteditable=true]").textContent).toContain("Discussed the merger.");
    useFormStore.getState().appendTranscript("I had a call with ABC", true);
    expect(document.getElementById("transcription").textContent).toContain("I had a call with ABC");
  });

  it("confirms a saved activity", () => {
    useUiStore.getState().setLastSaved({ id: "ACT-7" });
    const banner = document.getElementById("last-saved");
    expect(banner.classList.contains("d-none")).toBe(false);
    expect(banner.textContent).toContain("Activity ACT-7 saved. The form has been reset for the next activity.");
  });

  it("opens the review", async () => {
    document.getElementById("open-review").click();
    await until(() => expect(useUiStore.getState().reviewOpen).toBe(true));
  });
});
