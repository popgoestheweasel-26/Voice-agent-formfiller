// @vitest-environment jsdom
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { loadLibs, until } from "./libs.js";
import { createCombobox, filterOptions } from "../../../ActivityAssistant.Web/wwwroot/js/ui/combobox.js";
import { clearOptionCache } from "../../../ActivityAssistant.Web/wwwroot/js/ui/optionCache.js";

const OPTIONS = [
  { id: "cli-011", label: "Rahul Sharma", sublabel: "Director, ABC Technologies, Mumbai" },
  { id: "cli-012", label: "Rahul Sharma", sublabel: "VP Finance, Sunrise Capital, Delhi" },
];
const FORMATS = ["Call", "Email", "Meeting In-Person", "Meeting Online", "Model", "Bespoke"].map((f) => ({ id: f, label: f }));

beforeAll(loadLibs);
let box = null;
afterEach(() => {
  box?.destroy();
  box = null;
  document.body.innerHTML = "";
  clearOptionCache();
  vi.restoreAllMocks();
});

function mount(config) {
  const select = document.createElement("select");
  if (config.multiple) select.multiple = true;
  document.body.append(select);
  box = createCombobox(select, config);
  return select;
}
const open = (select) => window.jQuery(select).select2("open");
const search = () => document.querySelector(".select2-container--open .select2-search__field");
const type = (text) => {
  const field = search();
  field.value = text;
  field.dispatchEvent(new Event("input", { bubbles: true }));
  field.dispatchEvent(new KeyboardEvent("keyup", { bubbles: true }));
};
const shown = () => [...document.querySelectorAll(".select2-results__option")].map((o) => o.textContent);
const choose = (text) => {
  const option = [...document.querySelectorAll(".select2-results__option--selectable")].find((o) => o.textContent.includes(text));
  option.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
};
const respond = (list) => vi.spyOn(globalThis, "fetch").mockImplementation(async () => new Response(JSON.stringify(list)));

describe("combobox (Select2)", () => {
  it("chooses a real option object, with its details, not the typed text", async () => {
    respond(OPTIONS);
    const onChange = vi.fn();
    const select = mount({ kind: "clients", onChange });
    open(select);
    type("rahul");
    await until(() => expect(shown().some((t) => t.includes("Mumbai"))).toBe(true));
    choose("Mumbai");
    expect(onChange).toHaveBeenCalledWith(OPTIONS[0]);
    expect(box.value()).toEqual(OPTIONS[0]);
  });

  it("reports typed-but-unchosen text so the review can flag it", async () => {
    respond([]);
    const pending = vi.fn();
    const select = mount({ kind: "clients", onPendingText: pending });
    open(select);
    type("Someone New");
    expect(pending).toHaveBeenLastCalledWith("Someone New");
    window.jQuery(select).select2("close");
    expect(pending).toHaveBeenLastCalledWith("Someone New");   // still not chosen
    expect(box.value()).toBeNull();
  });

  it("does not offer typed text as a value in strict mode", async () => {
    respond([]);
    const select = mount({ kind: "clients" });
    open(select);
    type("Invented Fund");
    await until(() => expect(shown()).toEqual(["No matching options"]));
    expect(shown().join()).not.toContain('Use "');
  });

  it("lists the first 50 as soon as it opens, and opens again from memory without a request", async () => {
    const fetch = respond(OPTIONS);
    const select = mount({ kind: "clients" });
    open(select);
    await until(() => expect(shown().filter((t) => t.startsWith("Rahul Sharma"))).toHaveLength(2));
    expect(String(fetch.mock.calls[0][0])).toBe("/api/options/clients?q=&limit=50");
    window.jQuery(select).select2("close");
    open(select);
    await until(() => expect(shown().filter((t) => t.startsWith("Rahul Sharma"))).toHaveLength(2));
    expect(fetch).toHaveBeenCalledTimes(1);
  });

  it("searches what is typed with the smaller limit", async () => {
    const fetch = respond([OPTIONS[0]]);
    const select = mount({ kind: "clients" });
    open(select);
    type("rah");
    await until(() => expect(fetch.mock.calls.some(([url]) => url === "/api/options/clients?q=rah&limit=20")).toBe(true));
  });

  it("with free typing allowed, lists real matches first and the typed text last", async () => {
    respond([OPTIONS[0]]);
    const onChange = vi.fn();
    const select = mount({ kind: "clients", allowFree: true, onChange });
    open(select);
    type("rah");
    await until(() => expect(shown()).toEqual(["Rahul SharmaDirector, ABC Technologies, Mumbai", 'Use "rah"Not in list']));
    choose('Use "rah"');
    expect(onChange).toHaveBeenLastCalledWith({ id: "free:rah", label: "rah", sublabel: "Not in list" });
  });

  it("with free typing allowed, keeps the typed text when the list closes", async () => {
    respond([OPTIONS[0]]);
    const onChange = vi.fn();
    const select = mount({ kind: "clients", allowFree: true, onChange });
    open(select);
    type("Someone New");
    await until(() => expect(shown().join()).toContain('Use "Someone New"'));
    expect(box.value()).toBeNull();            // shown as a choice, not chosen yet
    window.jQuery(select).select2("close");
    expect(onChange).toHaveBeenLastCalledWith({ id: "free:someone-new", label: "Someone New", sublabel: "Not in list" });
  });

  it("filters a fixed list here, with no request", async () => {
    const fetch = vi.spyOn(globalThis, "fetch");
    const onChange = vi.fn();
    const select = mount({ options: FORMATS, onChange });
    box.setValue(FORMATS[0]);
    open(select);
    expect(shown()).toHaveLength(6);           // all of them, although Call is chosen
    type("onl");
    await until(() => expect(shown()).toEqual(["Meeting Online"]));
    window.jQuery(select).select2("close");
    expect(box.value().label).toBe("Call");
    expect(onChange).not.toHaveBeenCalled();
    expect(fetch).not.toHaveBeenCalled();
  });

  it("shows values set by the assistant without reporting them as the user's choice", () => {
    const onChange = vi.fn();
    const select = mount({ kind: "companies", multiple: true, onChange });
    box.setValue([{ id: "co-1", label: "ABC Technologies" }, { id: "free:new-co", label: "New Co", sublabel: "Not in list" }]);
    expect(box.value().map((o) => o.label)).toEqual(["ABC Technologies", "New Co"]);
    expect(select.selectedOptions).toHaveLength(2);
    box.setValue([]);
    expect(box.value()).toEqual([]);
    expect(select.options).toHaveLength(0);   // server options are only kept while chosen
    expect(onChange).not.toHaveBeenCalled();
  });
});

describe("filterOptions", () => {
  const labels = (q) => filterOptions(FORMATS, q).map((o) => o.label);
  it("puts the start of the name first, then the start of a word, then anywhere", () => {
    expect(labels("m")).toEqual(["Meeting In-Person", "Meeting Online", "Model"]);
    expect(labels("on")).toEqual(["Meeting Online", "Meeting In-Person"]);   // a word's start, then "pers-on"
    expect(labels("person")).toEqual(["Meeting In-Person"]);
    expect(labels("spo")).toEqual(["Bespoke"]);
    expect(labels("")).toHaveLength(6);
    expect(labels("zzz")).toEqual([]);
  });
});
