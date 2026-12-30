// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { create, onListenerError, watch } from "../../../ActivityAssistant.Web/wwwroot/js/core/store.js";
import { guarded } from "../../../ActivityAssistant.Web/wwwroot/js/ui/panelGuard.js";
import { useMeeting } from "../../../ActivityAssistant.Web/wwwroot/js/meeting/meetingRecorder.js";

afterEach(() => {
  document.body.innerHTML = "";
  vi.restoreAllMocks();
});

describe("store", () => {
  it("a listener that throws does not stop the change nor the other listeners", () => {
    const errors = [];
    onListenerError((e) => errors.push(e.message));
    const store = create(() => ({ n: 0 }));
    const seen = [];
    store.subscribe(() => { throw new Error("screen broke"); });
    watch(store, (s) => s.n, (n) => seen.push(n));
    store.setState({ n: 1 });   // does not throw to the code that changed the state
    expect(store.getState().n).toBe(1);
    expect(seen).toEqual([0, 1]);
    expect(errors).toEqual(["screen broke"]);
  });
});

describe("guarded", () => {
  it("shows a notice instead of a broken screen, and can try again", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const root = document.createElement("div");
    document.body.append(root);
    let attempts = 0;
    await guarded(root, (r) => {
      attempts += 1;
      if (attempts === 1) throw new Error("could not load the module");
      r.textContent = "screen";
    });
    expect(root.querySelector('[role="alert"]').textContent).toContain("could not load the module");
    const again = [...root.querySelectorAll("button")].find((b) => b.textContent === "Show it again");
    again.click();
    await new Promise((r) => setTimeout(r, 0));
    expect(root.textContent).toBe("screen");
  });

  it("while a meeting is recorded, says so and offers to end it", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const before = useMeeting.getState();
    useMeeting.setState({ status: "recording" });
    const root = document.createElement("div");
    await guarded(root, () => { throw new Error("x"); });
    expect(root.textContent).toContain("but the recording is still running");
    expect([...root.querySelectorAll("button")].map((b) => b.textContent)).toContain("End meeting & summarise");
    useMeeting.setState(before, true);
  });

  it("can keep what is already on the screen (the hand-filled form) and add the notice above it", async () => {
    vi.spyOn(console, "error").mockImplementation(() => {});
    const root = document.createElement("div");
    root.innerHTML = "<form id='f'></form>";
    await guarded(root, () => { throw new Error("voice panel failed"); }, { replace: false, retry: false });
    expect(root.querySelector("#f")).not.toBeNull();
    expect(root.firstElementChild.getAttribute("role")).toBe("alert");
    expect(root.textContent).not.toContain("Show it again");
  });
});
