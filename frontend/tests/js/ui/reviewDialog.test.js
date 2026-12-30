// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import { renderReview } from "../../../ActivityAssistant.Web/wwwroot/js/ui/reviewDialog.js";
import { useFormStore } from "../../../ActivityAssistant.Web/wwwroot/js/state/formStore.js";
import { useUiStore } from "../../../ActivityAssistant.Web/wwwroot/js/state/uiStore.js";

let body;
let confirm;
beforeEach(() => {
  useFormStore.getState().reset();
  useUiStore.setState({ reviewOpen: true, meta: { ...useUiStore.getState().meta, activity_formats: ["Call", "Meeting"], strict_validation: false } });
  document.body.innerHTML = `<div id="body"></div><button id="confirm"><span class="spinner-border d-none"></span> Confirm &amp; Save</button>`;
  body = document.getElementById("body");
  confirm = document.getElementById("confirm");
});

const setStrict = (strict_validation) => useUiStore.setState({ meta: { ...useUiStore.getState().meta, strict_validation } });
const sourceTags = () => [...body.querySelectorAll(".aa-src")].map((t) => t.textContent);

describe("review without restrictions (default)", () => {
  it("allows saving with empty or free-text fields", () => {
    useFormStore.getState().setValue("fundClient", { id: "free:someone-new", label: "Someone New", sublabel: "Not in list" });
    useFormStore.getState().setValue("activityFormat", "Lunch");
    renderReview(body, confirm);
    expect(confirm.disabled).toBe(false);
    expect(body.textContent).toContain("Someone New (Not in list)");
    expect(body.textContent).toContain("Nothing is saved until you confirm.");
  });
});

describe("review", () => {
  it("blocks saving while the required client is missing (strict mode)", () => {
    setStrict(true);
    renderReview(body, confirm);
    expect(confirm.disabled).toBe(true);
    expect(body.textContent).toContain("Resolve the highlighted fields");
    expect(body.querySelector(".aa-review-row.has-problem").textContent).toContain("Required");
  });

  it("shows AI vs manual sources and the original transcription", () => {
    const store = useFormStore.getState();
    store.applyVoicePatch({ fund_client: { id: "cli-001", label: "ABC Capital" } });
    store.setValue("topic", "Typed by me");
    store.appendTranscript("I had a call with ABC Capital", true);
    renderReview(body, confirm);
    expect(confirm.disabled).toBe(false);
    expect(sourceTags()).toContain("AI");
    expect(sourceTags()).toContain("Manual");
    expect(body.querySelector('[data-testid="review-transcription"]').textContent).toContain("I had a call with ABC Capital");
  });

  it("never turns values into markup", () => {
    useFormStore.getState().setValue("topic", '<img src=x onerror="alert(1)">');
    renderReview(body, confirm);
    expect(body.querySelector("img")).toBeNull();
    expect(body.textContent).toContain('<img src=x onerror="alert(1)">');
  });

  it("says when nothing was dictated", () => {
    renderReview(body, confirm);
    expect(body.querySelector('[data-testid="review-transcription"]').textContent).toBe("Nothing was dictated.");
  });
});
