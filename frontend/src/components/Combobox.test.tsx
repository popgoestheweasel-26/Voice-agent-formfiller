// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useFormStore } from "../state/formStore";
import { Combobox } from "./Combobox";

const OPTIONS = [
  { id: "cli-011", label: "Rahul Sharma", sublabel: "Director, ABC Technologies, Mumbai" },
  { id: "cli-012", label: "Rahul Sharma", sublabel: "VP Finance, Sunrise Capital, Delhi" },
];

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  useFormStore.getState().reset();
});

describe("Combobox", () => {
  it("selects a real option object, not the typed text", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(OPTIONS)));
    const onChange = vi.fn();
    render(<Combobox kind="clients" field="fund_client" placeholder="Search" value={null} onChange={onChange} />);
    fireEvent.focus(screen.getByRole("combobox"));
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "rahul" } });
    const mumbai = await screen.findByText("Director, ABC Technologies, Mumbai");
    fireEvent.mouseDown(mumbai);
    expect(onChange).toHaveBeenCalledWith(OPTIONS[0]);
  });

  it("reports typed-but-unselected text so review can flag it", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("[]"));
    render(<Combobox kind="clients" field="fund_client" placeholder="Search" value={null} onChange={() => {}} />);
    fireEvent.change(screen.getByRole("combobox"), { target: { value: "Someone New" } });
    await waitFor(() => expect(useFormStore.getState().pendingText.fund_client).toBe("Someone New"));
  });

  it("does not offer free-text values in strict mode", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response("[]"));
    render(<Combobox kind="clients" field="fund_client" placeholder="Search" value={null} onChange={() => {}} />);
    await act(async () => {
      fireEvent.focus(screen.getByRole("combobox"));
      fireEvent.change(screen.getByRole("combobox"), { target: { value: "Invented Fund" } });
    });
    await screen.findByText("No matching options");
    expect(screen.queryByText(/Use "/)).toBeNull();
  });
});
