/**
 * Searchable dropdowns (Select2, as in the CRM) over real options: clients, deals, companies,
 * research (searched on the server) or a fixed list (Activity Format).
 *
 * Typed text is never a value by itself: only a chosen option is, or, in relaxed mode
 * (allowFree), the typed text chosen with "Use ...", which is also kept when the list closes.
 * Typed text that was not chosen is reported (onPendingText) so the review can flag it.
 *
 * Behaviour kept from the previous screen:
 *  - the list opens at once with the first 50 options; typing searches (after 120 ms), 20 results;
 *  - answers are cached for 5 minutes and shared by every field (optionCache.js);
 *  - matches from the start of the name first, then the start of a word, then anywhere;
 *  - Enter pressed while a search is still running picks from its answer, not from the old list.
 */
import { searchOptions } from "../lib/api.js";
import { fromCache, toCache } from "./optionCache.js";

export const BROWSE_LIMIT = 50;   // options listed before anything is typed
export const SEARCH_LIMIT = 20;
const DEBOUNCE_MS = 120;
const MORE_ID = "__more__";

export const norm = (s) => String(s ?? "").toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();

/** Rank of an option for a query: 0 start of the name, 1 start of words, 2 anywhere, -1 no match. */
export function rank(label, query) {
  const q = norm(query);
  if (!q) return 0;
  const l = norm(label);
  const words = l.split(" ");
  if (l.startsWith(q)) return 0;
  if (q.split(" ").every((t) => words.some((w) => w.startsWith(t)))) return 1;
  if (q.length >= 2 && l.includes(q)) return 2;   // one letter: only the start of a word
  return -1;
}

/** Fixed lists: the options that match, best first. */
export function filterOptions(options, query) {
  if (!norm(query)) return options;
  return options
    .map((o) => [rank(o.label, query), o])
    .filter(([r]) => r >= 0)
    .sort((a, b) => a[0] - b[0])
    .map(([, o]) => o);
}

export function slugOf(text) {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "item";
}

function escapeRe(s) {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** The label with the typed words in bold (as DOM nodes, never HTML from the server). */
function highlighted(label, query) {
  const span = document.createElement("span");
  const toks = norm(query).split(" ").filter(Boolean);
  if (!toks.length) {
    span.textContent = label;
    return span;
  }
  const re = new RegExp(`(${toks.map(escapeRe).join("|")})`, "ig");
  label.split(re).forEach((part, i) => {
    if (!part) return;
    if (i % 2) {
      const m = document.createElement("mark");
      m.textContent = part;
      span.append(m);
    } else span.append(document.createTextNode(part));
  });
  return span;
}

const toOption = (d) => ({
  id: String(d.id),
  label: d.label ?? d.text,
  sublabel: d.sublabel ?? d.element?.dataset?.sublabel ?? null,
});

/**
 * createCombobox(selectElement, {
 *   kind?: "clients" | "deals" | "companies" | "research"   (search the server), or
 *   options?: [{id, label, sublabel?}]                       (a fixed list),
 *   multiple?, allowFree?, placeholder?,
 *   onChange(valueOrList), onPendingText(text)
 * }) -> { setValue(optionOrNullOrList), focus(), destroy() }
 *
 * onChange is called only for the user's own choices, never for setValue.
 */
export function createCombobox(select, config) {
  const $ = window.jQuery;
  const { kind, multiple = false, allowFree = false, onChange = () => {}, onPendingText = () => {} } = config;
  const fixed = config.options ?? null;
  const $sel = $(select);
  let silent = false;
  let typed = "";               // what is in the search box now
  let term = "";                // the search the list on screen answers (for bold text and order)
  let lastResults = [];         // options of the latest answer
  let loading = false;
  let enterPending = false;
  let chosenWhileOpen = false;

  if (fixed) {
    select.replaceChildren(new Option("", ""));
    for (const o of fixed) select.append(optionElement(o, false));
  } else if (!multiple && !select.querySelector('option[value=""]')) {
    // A single <select> with nothing selected selects the first option added to it: an empty
    // first option keeps a "Use ..." entry (added by Select2 while typing) from being chosen silently.
    select.prepend(new Option("", ""));
  }

  function optionElement(o, selected) {
    const el = new Option(o.label, o.id, selected, selected);
    if (o.sublabel) el.dataset.sublabel = o.sublabel;
    return el;
  }

  // Server lists: our own transport, so cached answers show at once and an empty search is not delayed.
  const transport = (params, success, failure) => {
    const term = (params.data?.term ?? "").trim();
    const limit = term ? SEARCH_LIMIT : BROWSE_LIMIT;
    const key = `${kind}|${norm(term)}|${limit}`;
    const hit = fromCache(key);
    if (hit) {
      loading = false;
      queueMicrotask(() => success({ options: hit, term, limit }));
      return { abort() {} };
    }
    const ctrl = new AbortController();
    loading = true;
    const timer = setTimeout(() => {
      searchOptions(kind, term, ctrl.signal, limit)
        .then((options) => {
          toCache(key, options);
          loading = false;
          success({ options, term, limit });
        })
        .catch((e) => {
          loading = false;
          if (!ctrl.signal.aborted) failure(e);
        });
    }, term ? DEBOUNCE_MS : 0);
    return { abort() { clearTimeout(timer); ctrl.abort(); loading = false; } };
  };

  const settings = {
    width: "100%",
    placeholder: config.placeholder ?? select.dataset.placeholder ?? "",
    allowClear: !multiple,
    multiple,
    tags: allowFree,
    language: {
      searching: () => "Searching…",
      noResults: () => "No matching options",
      errorLoading: () => "Couldn't load the list. Close it and open it again to retry.",
    },
    createTag: (params) => {
      const text = (params.term ?? "").trim().replace(/\s+/g, " ");
      if (!text) return null;
      const lower = text.toLowerCase();
      if (lastResults.some((o) => o.label.toLowerCase() === lower)) return null;   // it is in the list
      return { id: `free:${slugOf(text)}`, text, label: text, sublabel: "Not in list", newTag: true };
    },
    // Real matches first, so Enter picks "Michael Brown" for "mich"; keeping the typed text is the last choice.
    insertTag: (data, tag) => { data.push(tag); },
    templateResult: (d) => {
      if (d.loading) return d.text;
      if (d.id === MORE_ID) {
        const more = document.createElement("span");
        more.className = "aa-opt-more";
        more.textContent = d.text;
        return more;
      }
      const wrap = document.createElement("span");
      if (d.newTag) {
        const free = document.createElement("span");
        free.className = "aa-opt-free";
        free.textContent = `Use "${d.text}"`;
        wrap.append(free);
      } else wrap.append(highlighted(d.label ?? d.text, term));
      const sub = d.sublabel ?? d.element?.dataset?.sublabel;
      if (sub) {
        const s = document.createElement("span");
        s.className = "aa-opt-sub";
        s.textContent = sub;
        wrap.append(s);
      }
      return wrap;
    },
    templateSelection: (d) => {
      const label = d.label ?? d.text;
      const sub = d.sublabel ?? d.element?.dataset?.sublabel;
      if (multiple || !sub || !d.id) return label;
      const wrap = document.createElement("span");
      wrap.append(document.createTextNode(label));
      const s = document.createElement("small");
      s.className = "text-muted ms-2";
      s.textContent = sub;
      wrap.append(s);
      return wrap;
    },
  };

  if (fixed) {
    settings.matcher = (params, data) => {
      if (!data.id) return null;
      term = (params.term ?? "").trim();
      return !term || rank(data.text, term) >= 0 ? data : null;
    };
    settings.sorter = (data) => {
      lastResults = data.filter((d) => !d.newTag).map(toOption);
      if (!term) return data;
      return [...data].sort((a, b) => (a.newTag ? 9 : rank(a.text, term)) - (b.newTag ? 9 : rank(b.text, term)));
    };
  } else {
    settings.ajax = {
      transport,
      delay: 0,
      data: (params) => ({ term: params.term ?? "" }),
      processResults: ({ options, term: answered, limit }) => {
        term = answered;
        lastResults = options;
        const results = options.map((o) => ({ id: o.id, text: o.label, label: o.label, sublabel: o.sublabel ?? null }));
        if (!answered && options.length >= limit) {
          results.push({ id: MORE_ID, text: `Showing the first ${limit}. Type to narrow the list.`, disabled: true });
        }
        return { results };
      },
    };
    settings.minimumInputLength = 0;
  }

  $sel.select2(settings);
  const instance = $sel.data("select2");

  function currentValue() {
    const data = $sel.select2("data").filter((d) => d.id && d.id !== MORE_ID);
    const list = data.map(toOption);
    return multiple ? list : (list[0] ?? null);
  }

  function setPending(text) {
    typed = text;
    onPendingText(text.trim());
  }

  // Watch what is typed in the search box of this field.
  let searchField = null;
  const onInput = () => setPending(searchField?.value ?? "");
  const onKeydown = (e) => {
    if (e.key === "Enter" && loading) {
      // The list on screen is for earlier text: wait for the answer to what is typed now.
      e.preventDefault();
      e.stopImmediatePropagation();
      enterPending = true;
    }
  };
  $sel.on("select2:open", () => {
    chosenWhileOpen = false;
    term = "";
    searchField = multiple
      ? select.nextElementSibling?.querySelector(".select2-search__field")
      : document.querySelector(".select2-container--open .select2-dropdown .select2-search__field");
    searchField?.addEventListener("input", onInput);
    searchField?.addEventListener("keydown", onKeydown, true);
  });
  $sel.on("select2:select select2:unselect select2:clear", () => { chosenWhileOpen = true; });
  // Results for the waiting Enter have arrived: pick the highlighted one.
  instance.on("results:all", () => {
    if (!enterPending) return;
    enterPending = false;
    setTimeout(() => instance.trigger("results:select", {}), 0);
  });
  $sel.on("select2:closing", () => {
    const text = (searchField?.value ?? typed).trim();
    if (allowFree && text && !chosenWhileOpen) commitTyped(text);
  });
  $sel.on("select2:close", () => {
    searchField?.removeEventListener("input", onInput);
    searchField?.removeEventListener("keydown", onKeydown, true);
    const left = (multiple ? searchField?.value : "") ?? "";
    setPending(chosenWhileOpen || allowFree ? "" : (searchField?.value || typed || left));
    searchField = null;
  });
  $sel.on("change", () => {
    if (silent) return;
    setPending("");
    onChange(currentValue());
  });

  // Relaxed mode: what was typed is kept when the list closes (an exact match picks that option).
  function commitTyped(text) {
    const lower = text.toLowerCase();
    const exact = lastResults.find((o) => o.label.toLowerCase() === lower);
    const option = exact ?? { id: `free:${slugOf(text)}`, label: text, sublabel: "Not in list" };
    const value = currentValue();
    if (multiple) {
      if (value.some((o) => o.id === option.id || o.label.toLowerCase() === lower)) return;
      setValue([...value, option], true);
    } else {
      if (value?.label.toLowerCase() === lower) return;
      setValue(option, true);
    }
    chosenWhileOpen = true;
  }

  /** Shows `value` (an option, null, or a list of options). notify: also call onChange. */
  function setValue(value, notify = false) {
    const list = multiple ? (value ?? []) : value ? [value] : [];
    silent = true;
    try {
      const ids = new Set(list.map((o) => String(o.id)));
      for (const el of [...select.options]) {
        if (!fixed && el.value && !ids.has(el.value)) el.remove();   // server options are only kept while chosen
        else el.selected = ids.has(el.value);
      }
      for (const o of list) {
        const existing = [...select.options].find((el) => el.value === String(o.id));
        if (existing) {
          existing.selected = true;
          existing.text = o.label;
          if (o.sublabel) existing.dataset.sublabel = o.sublabel;
        } else select.append(optionElement(o, true));
      }
      $sel.trigger("change");
    } finally {
      silent = false;
    }
    if (notify) onChange(currentValue());
  }

  /** Same ids and labels as shown already (the store echoing the user's own choice). */
  function shows(value) {
    const want = multiple ? (value ?? []) : value ? [value] : [];
    const have = multiple ? currentValue() : currentValue() ? [currentValue()] : [];
    return want.length === have.length && want.every((o, i) => String(o.id) === String(have[i].id) && o.label === have[i].label);
  }

  return {
    setValue: (v) => { if (!shows(v)) setValue(v, false); },
    value: currentValue,
    focus: () => $sel.select2("open"),
    destroy: () => {
      $sel.off("select2:open select2:select select2:unselect select2:clear select2:closing select2:close change");
      $sel.select2("destroy");
    },
  };
}
