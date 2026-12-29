import { ChevronDown, Loader2, X } from "lucide-react";
import { Fragment, useEffect, useId, useMemo, useRef, useState, type ReactNode } from "react";
import { searchOptions } from "../lib/api";
import { useFormStore } from "../state/formStore";
import type { FieldKey, Option, OptionKind } from "../types";

type Props = {
  field: FieldKey;
  placeholder: string;
  /** A list on the server to search (clients, deals, companies, research)... */
  kind?: OptionKind;
  /** ...or a fixed list, filtered here (Activity Format). Keep the array stable (useMemo). */
  options?: Option[];
  /** Characters needed before listing; 0 (default) lists options as soon as the field is focused. */
  minChars?: number;
  /** Accept text that is not in the list as a value (relaxed input mode). */
  allowFree?: boolean;
} & (
  | { multiple?: false; value: Option | null; onChange: (v: Option | null) => void }
  | { multiple: true; value: Option[]; onChange: (v: Option[]) => void }
);

const BROWSE_LIMIT = 50;   // options listed before anything is typed
const SEARCH_LIMIT = 20;
const DEBOUNCE_MS = 120;
const CACHE_MS = 5 * 60_000;
const FREE_ID = "__use_typed__";

// Answers already fetched, shared by every field: opening a list again, or typing a search
// typed before, shows the options at once with no request.
const cache = new Map<string, { at: number; options: Option[] }>();
export function clearOptionCache(): void {
  cache.clear();
}
function fromCache(key: string): Option[] | undefined {
  const hit = cache.get(key);
  if (hit && Date.now() - hit.at < CACHE_MS) return hit.options;
  cache.delete(key);
  return undefined;
}

const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();

/** Fixed lists: the start of the name first, then the start of a word, then anywhere. */
export function filterOptions(options: Option[], query: string): Option[] {
  const q = norm(query);
  if (!q) return options;
  const toks = q.split(" ");
  const rank = (o: Option) => {
    const label = norm(o.label);
    const words = label.split(" ");
    if (label.startsWith(q)) return 0;
    if (toks.every((t) => words.some((w) => w.startsWith(t)))) return 1;
    if (q.length >= 2 && label.includes(q)) return 2;   // one letter: only the start of a word
    return -1;
  };
  return options
    .map((o) => [rank(o), o] as const)
    .filter(([r]) => r >= 0)
    .sort((a, b) => a[0] - b[0])
    .map(([, o]) => o);
}

/** The label with the typed words in bold. */
function highlight(label: string, query: string): ReactNode {
  const toks = norm(query).split(" ").filter(Boolean);
  if (!toks.length) return label;
  const re = new RegExp(`(${toks.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "ig");
  return label.split(re).map((part, i) =>
    i % 2 ? <mark key={i} className="bg-transparent font-semibold text-slate-950">{part}</mark> : <Fragment key={i}>{part}</Fragment>,
  );
}

/** Searchable dropdown over real options. Typed text is never a value: only a selected option
 *  is (or, in relaxed mode, the typed text chosen with "Use ..."). Unselected text is reported
 *  so the review can flag it. */
export function Combobox(props: Props) {
  const { kind, options, field, placeholder, minChars = 0, allowFree = false } = props;
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  // Fetched results remember which search they answer, so a list for an earlier text is
  // never mistaken for the answer to what is typed now.
  const [fetched, setFetched] = useState<{ key: string; options: Option[] }>({ key: "", options: [] });
  const [loading, setLoading] = useState(false);
  const [failedKey, setFailedKey] = useState("");
  const [retry, setRetry] = useState(0);
  const [active, setActive] = useState(0);
  const [editing, setEditing] = useState(false);
  const [enterPending, setEnterPending] = useState(false);
  const setPendingText = useFormStore((s) => s.setPendingText);
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  const typed = query.trim();
  const limit = typed ? SEARCH_LIMIT : BROWSE_LIMIT;
  const listing = open && typed.length >= minChars;
  const searchKey = kind && !options ? `${kind}|${norm(typed)}|${limit}` : "";

  useEffect(() => {
    if (!searchKey || !listing) {
      setLoading(false);
      return;
    }
    const key = searchKey;
    const hit = fromCache(key);
    if (hit) {
      setFetched({ key, options: hit });
      setFailedKey("");
      setLoading(false);
      return;
    }
    const ctrl = new AbortController();
    setLoading(true);
    const t = setTimeout(() => {
      searchOptions(kind as OptionKind, typed, ctrl.signal, limit)
        .then((r) => {
          cache.set(key, { at: Date.now(), options: r });
          setFetched({ key, options: r });
          setFailedKey("");
        })
        .catch(() => { if (!ctrl.signal.aborted) setFailedKey(key); })
        .finally(() => { if (!ctrl.signal.aborted) setLoading(false); });
    }, typed ? DEBOUNCE_MS : 0);
    return () => { clearTimeout(t); ctrl.abort(); };
  }, [searchKey, kind, typed, limit, listing, retry]);

  useEffect(() => { setPendingText(field, typed); }, [field, typed, setPendingText]);
  useEffect(() => { setActive(0); }, [typed, open]);

  const failed = !!searchKey && failedKey === searchKey;
  // Still waiting for the answer to what is typed now (the list shown is for earlier text).
  const stale = !!searchKey && listing && fetched.key !== searchKey && !failed;
  const results = useMemo(() => (options ? filterOptions(options, typed) : failed ? [] : fetched.options), [options, typed, fetched, failed]);
  const selected = props.multiple ? props.value : props.value ? [props.value] : [];
  const selectedIds = new Set(selected.map((o) => o.id));
  const matches = results.filter((o) => !(props.multiple && selectedIds.has(o.id)));
  const exactTyped = results.some((o) => o.label.toLowerCase() === typed.toLowerCase());
  const offerFree = allowFree && !!typed && !exactTyped && !selected.some((o) => o.label.toLowerCase() === typed.toLowerCase());
  // Real matches first, so Enter picks "Michael Brown" for "mich"; keeping the typed text is the last choice.
  const visible: Option[] = offerFree ? [...matches, { id: FREE_ID, label: `Use "${typed}"`, sublabel: "Not in list" }] : matches;
  const current = Math.min(active, visible.length - 1);
  const optionId = (i: number) => `${listId}-o${i}`;
  const single = !props.multiple ? props.value : null;
  const showList = open && (typed.length >= minChars || offerFree);

  // Keep the highlighted option in view while moving with the arrow keys.
  useEffect(() => {
    if (!showList || current < 0) return;
    const el = listRef.current?.querySelector<HTMLElement>(`[data-index="${current}"]`);
    el?.scrollIntoView?.({ block: "nearest" });
  }, [current, showList]);

  function choose(o: Option) {
    if (props.multiple) {
      if (!selectedIds.has(o.id)) props.onChange([...props.value, o]);
    } else {
      props.onChange(o);
      setOpen(false);
      setEditing(false);
    }
    setQuery("");
    inputRef.current?.focus();
  }

  function commitTyped() {
    const text = typed.replace(/\s+/g, " ");
    if (!text) return;
    const exact = results.find((o) => o.label.toLowerCase() === text.toLowerCase());
    if (exact) return choose(exact);
    if (selected.some((o) => o.label.toLowerCase() === text.toLowerCase())) {
      setQuery("");
      return;
    }
    const slug = text.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "item";
    choose({ id: `free:${slug}`, label: text, sublabel: "Not in list" });
  }

  function remove(id: string) {
    if (props.multiple) props.onChange(props.value.filter((o) => o.id !== id));
    else props.onChange(null);
  }

  const pick = (o: Option) => (o.id === FREE_ID ? commitTyped() : choose(o));

  // Enter pressed before the answer arrived: pick from the answer, not from the old list.
  useEffect(() => {
    if (!enterPending || stale) return;
    setEnterPending(false);
    if (visible[current]) pick(visible[current]);
    else if (allowFree && typed) commitTyped();
  }); // runs after every render while an Enter is waiting
  const startEditing = () => { setEditing(true); setOpen(true); setTimeout(() => inputRef.current?.focus()); };

  return (
    <div className="relative">
      <div className="flex min-h-[42px] flex-wrap items-center gap-1.5 border-b border-slate-300 px-2 py-1 focus-within:border-slate-700">
        {props.multiple &&
          props.value.map((o) => (
            <span key={o.id} className="inline-flex items-center gap-1 rounded bg-slate-100 py-0.5 pl-2 pr-1 text-sm text-slate-800">
              {o.label}
              <button type="button" aria-label={`Remove ${o.label}`} onClick={() => remove(o.id)} className="rounded p-0.5 hover:bg-slate-200">
                <X size={12} />
              </button>
            </span>
          ))}
        {single && !editing ? (
          <div className="flex flex-1 items-center justify-between py-1 text-base text-slate-900 md:text-[15px]">
            <button type="button" id={`input-${field}`} className="flex-1 text-left" title="Change selection" onClick={startEditing}>
              {single.label}
              {single.sublabel && <span className="ml-2 text-xs text-slate-500">{single.sublabel}</span>}
            </button>
            <button type="button" aria-label="Clear selection" onClick={() => remove(single.id)} className="rounded p-1 text-slate-400 hover:bg-slate-100">
              <X size={14} />
            </button>
          </div>
        ) : (
          <input
            ref={inputRef}
            id={`input-${field}`}
            role="combobox"
            aria-expanded={showList}
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={showList && current >= 0 ? optionId(current) : undefined}
            autoComplete="off"
            className="min-w-[8rem] flex-1 bg-transparent py-1 text-base outline-none placeholder:text-slate-400 md:text-[15px]"
            placeholder={single ? single.label : placeholder}
            value={query}
            onChange={(e) => { setQuery(e.target.value); setOpen(true); }}
            onFocus={() => setOpen(true)}
            onClick={() => setOpen(true)}
            onBlur={() => setTimeout(() => {
              if (allowFree && inputRef.current?.value.trim()) commitTyped();
              setOpen(false);
              if (!inputRef.current?.value) setEditing(false);
            }, 150)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault(); setOpen(true); setActive(Math.min(current + 1, visible.length - 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setActive(Math.max(current - 1, 0)); }
              else if (e.key === "Enter" && stale) { e.preventDefault(); setEnterPending(true); }
              else if (e.key === "Enter" && showList && visible[current]) { e.preventDefault(); pick(visible[current]); }
              else if (e.key === "Enter" && allowFree && typed) { e.preventDefault(); commitTyped(); }
              else if (e.key === "Escape") {
                setOpen(false);
                if (single) { setQuery(""); setEditing(false); }
              }
              else if (e.key === "Backspace" && !query && props.multiple && props.value.length) remove(props.value[props.value.length - 1].id);
            }}
          />
        )}
        {loading ? (
          <Loader2 size={14} className="animate-spin text-slate-400" aria-label="Loading options" />
        ) : (
          minChars === 0 && !single && (
            <button
              type="button"
              tabIndex={-1}
              aria-label={showList ? "Close list" : "Open list"}
              className="rounded p-0.5 text-slate-500 hover:bg-slate-100"
              onMouseDown={(e) => { e.preventDefault(); if (showList) setOpen(false); else { setOpen(true); inputRef.current?.focus(); } }}
            >
              <ChevronDown size={16} className={showList ? "rotate-180 transition-transform" : "transition-transform"} />
            </button>
          )
        )}
      </div>
      {typed && !open && !allowFree && (
        <p className="mt-1 text-xs text-amber-700">Select an option from the list — typed text is not saved.</p>
      )}
      {showList && (
        <ul ref={listRef} id={listId} role="listbox" aria-busy={stale} className={`absolute z-30 mt-1 max-h-64 w-full overflow-auto rounded-md border border-slate-200 bg-white py-1 shadow-lg ${stale ? "opacity-60" : ""}`}>
          {failed && !loading && (
            <li className="flex items-center justify-between gap-2 px-3 py-2 text-sm text-red-700">
              Couldn't load the list.
              <button
                type="button"
                className="rounded border border-red-200 px-2 py-0.5 text-xs hover:bg-red-50"
                onMouseDown={(e) => { e.preventDefault(); setRetry((n) => n + 1); }}
              >
                Try again
              </button>
            </li>
          )}
          {!failed && visible.length === 0 && !loading && !stale && <li className="px-3 py-2 text-sm text-slate-500">No matching options</li>}
          {!failed && visible.length === 0 && (loading || stale) && <li className="px-3 py-2 text-sm text-slate-500">Searching…</li>}
          {visible.map((o, i) => (
            <li
              key={o.id}
              id={optionId(i)}
              data-index={i}
              role="option"
              aria-selected={i === current}
              onMouseDown={(e) => { e.preventDefault(); pick(o); }}
              onMouseEnter={() => setActive(i)}
              className={`cursor-pointer px-3 py-2 text-sm ${i === current ? "bg-slate-100" : ""}`}
            >
              <div className={o.id === FREE_ID ? "font-medium text-violet-700" : "text-slate-900"}>
                {o.id === FREE_ID ? o.label : highlight(o.label, typed)}
              </div>
              {o.sublabel && <div className="text-xs text-slate-500">{o.sublabel}</div>}
            </li>
          ))}
          {!options && !failed && !stale && fetched.options.length >= limit && (
            <li className="border-t border-slate-100 px-3 py-1.5 text-xs text-slate-500" aria-hidden>
              Showing the first {limit}. Type to narrow the list.
            </li>
          )}
        </ul>
      )}
    </div>
  );
}
