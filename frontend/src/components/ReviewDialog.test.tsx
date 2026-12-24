// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { useFormStore } from "../state/formStore";
import { useUiStore } from "../state/uiStore";
import { ReviewDialog } from "./ReviewDialog";

beforeEach(() => {
  useFormStore.getState().reset();
  useUiStore.setState({ reviewOpen: true, meta: { ...useUiStore.getState().meta, activity_formats: ["Call", "Meeting"], strict_validation: false } });
});

const setStrict = (strict_validation: boolean) =>
  useUiStore.setState({ meta: { ...useUiStore.getState().meta, strict_validation } });

describe("ReviewDialog without restrictions (default)", () => {
  it("allows saving with empty or free-text fields", () => {
    useFormStore.getState().setValue("fundClient", { id: "free:someone-new", label: "Someone New", sublabel: "Not in list" });
    useFormStore.getState().setValue("activityFormat", "Lunch");
    render(<ReviewDialog />);
    expect(screen.getByRole("button", { name: /confirm & save/i })).toHaveProperty("disabled", false);
    expect(screen.getByText(/Someone New/)).toBeTruthy();
  });
});
afterEach(cleanup);

describe("ReviewDialog", () => {
  it("blocks saving while the required client is missing (strict mode)", () => {
    setStrict(true);
    render(<ReviewDialog />);
    expect(screen.getByRole("button", { name: /confirm & save/i })).toHaveProperty("disabled", true);
    expect(screen.getByText(/Resolve the highlighted fields/)).toBeTruthy();
  });

  it("shows AI vs manual sources and the original transcription", () => {
    const store = useFormStore.getState();
    store.applyVoicePatch({ fund_client: { id: "cli-001", label: "ABC Capital" } });
    store.setValue("topic", "Typed by me");
    store.appendTranscript("I had a call with ABC Capital", true);
    render(<ReviewDialog />);
    expect(screen.getByRole("button", { name: /confirm & save/i })).toHaveProperty("disabled", false);
    expect(screen.getAllByText("AI").length).toBeGreaterThan(0);
    expect(screen.getByText("Manual")).toBeTruthy();
    expect(screen.getByTestId("review-transcription").textContent).toContain("I had a call with ABC Capital");
  });
});
