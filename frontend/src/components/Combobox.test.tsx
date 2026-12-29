// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useFormStore } from "../state/formStore";
import { Combobox, clearOptionCache, filterOptions } from "./Combobox";

const OPTIONS = [
  { id: "cli-011", label: "Rahul Sharma", sublabel: "Director, ABC Technologies, Mumbai" },
  { id: "cli-012", label: "Rahul Sharma", sublabel: "VP Finance, Sunrise Capital, Delhi" },
];

afterEach(() => {
  cleanup();
  clearOptionCache();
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

  it("lists options as soon as it is focused, and opens again from memory without a request", async () => {
    const fetch = vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(OPTIONS)));
    render(<Combobox kind="clients" field="fund_client" placeholder="Search" value={null} onChange={() => {}} />);
    const box = screen.getByRole("combobox");
    fireEvent.focus(box);
    expect(await screen.findAllByText("Rahul Sharma")).toHaveLength(2);
    expect(String(fetch.mock.calls[0][0])).toContain("limit=50");
    fireEvent.keyDown(box, { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
    fireEvent.click(box);
    expect(screen.getAllByText("Rahul Sharma")).toHaveLength(2);   // at once, from memory
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("picks with the arrow keys and Enter, and tells assistive technology which one is highlighted", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(JSON.stringify(OPTIONS)));
    const onChange = vi.fn();
    render(<Combobox kind="clients" field="fund_client" placeholder="Search" value={null} onChange={onChange} />);
    const box = screen.getByRole("combobox");
    fireEvent.focus(box);
    await screen.findAllByText("Rahul Sharma");
    fireEvent.keyDown(box, { key: "ArrowDown" });
    const options = screen.getAllByRole("option");
    expect(box.getAttribute("aria-activedescendant")).toBe(options[1].id);
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onChange).toHaveBeenCalledWith(OPTIONS[1]);
  });

  it("with free typing allowed, Enter picks the real match, not the half-typed text", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify([OPTIONS[0]])));
    const onChange = vi.fn();
    render(<Combobox allowFree kind="clients" field="fund_client" placeholder="Search" value={null} onChange={onChange} />);
    const box = screen.getByRole("combobox");
    fireEvent.focus(box);
    fireEvent.change(box, { target: { value: "rah" } });
    await waitFor(() => expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Rahul SharmaDirector, ABC Technologies, Mumbai", 'Use "rah"Not in list']));
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onChange).toHaveBeenCalledWith(OPTIONS[0]);
  });

  it("Enter pressed before the results arrive waits for them instead of picking from the old list", async () => {
    let answer: (r: Response) => void = () => {};
    vi.spyOn(globalThis, "fetch")
      .mockResolvedValueOnce(new Response(JSON.stringify([{ id: "cli-001", label: "ABC Capital" }])))   // the list on focus
      .mockImplementationOnce(() => new Promise<Response>((r) => { answer = r; }));                    // the search, slow
    const onChange = vi.fn();
    render(<Combobox kind="clients" field="fund_client" placeholder="Search" value={null} onChange={onChange} />);
    const box = screen.getByRole("combobox");
    fireEvent.focus(box);
    await screen.findByText("ABC Capital");
    fireEvent.change(box, { target: { value: "rahul" } });
    fireEvent.keyDown(box, { key: "Enter" });                 // ABC Capital is still on screen
    await waitFor(() => expect(answer).not.toBe(undefined));
    await new Promise((r) => setTimeout(r, 200));            // the search request is sent after the typing pause
    expect(onChange).not.toHaveBeenCalled();
    await act(async () => { answer(new Response(JSON.stringify([OPTIONS[1]]))); });
    await waitFor(() => expect(onChange).toHaveBeenCalledWith(OPTIONS[1]));
  });

  it("says so when the list cannot be loaded, and can try again", async () => {
    const fetch = vi.spyOn(globalThis, "fetch").mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValue(new Response(JSON.stringify(OPTIONS)));
    render(<Combobox kind="clients" field="fund_client" placeholder="Search" value={null} onChange={() => {}} />);
    fireEvent.focus(screen.getByRole("combobox"));
    fireEvent.mouseDown(await screen.findByText("Try again"));
    expect(await screen.findAllByText("Rahul Sharma")).toHaveLength(2);
    expect(screen.queryByText("No matching options")).toBeNull();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("filters a fixed list here, with no request, and Escape keeps the chosen value", async () => {
    const fetch = vi.spyOn(globalThis, "fetch");
    const formats = ["Call", "Email", "Meeting In-Person", "Meeting Online", "Model", "Bespoke"].map((f) => ({ id: f, label: f }));
    const onChange = vi.fn();
    render(<Combobox field="activity_format" options={formats} placeholder="Choose" value={formats[0]} onChange={onChange} />);
    fireEvent.click(screen.getByTitle("Change selection"));
    const box = await screen.findByRole("combobox");
    expect(screen.getAllByRole("option")).toHaveLength(6);           // all of them, although Call is chosen
    fireEvent.change(box, { target: { value: "onl" } });
    expect(screen.getAllByRole("option").map((o) => o.textContent)).toEqual(["Meeting Online"]);
    fireEvent.keyDown(box, { key: "Escape" });
    expect(screen.getByTitle("Change selection").textContent).toBe("Call");
    expect(onChange).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe("filterOptions", () => {
  const list = ["Call", "Email", "Meeting In-Person", "Meeting Online", "Model", "Bespoke"].map((f) => ({ id: f, label: f }));
  const labels = (q: string) => filterOptions(list, q).map((o) => o.label);
  it("puts the start of the name first, then the start of a word, then anywhere", () => {
    expect(labels("m")).toEqual(["Meeting In-Person", "Meeting Online", "Model"]);
    expect(labels("on")).toEqual(["Meeting Online", "Meeting In-Person"]);   // a word's start, then "pers-on"
    expect(labels("person")).toEqual(["Meeting In-Person"]);
    expect(labels("spo")).toEqual(["Bespoke"]);
    expect(labels("")).toHaveLength(6);
    expect(labels("zzz")).toEqual([]);
  });
});
