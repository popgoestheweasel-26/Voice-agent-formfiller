import { ChevronDown, Loader2, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { searchOptions } from "../lib/api";
import { useFormStore } from "../state/formStore";
import type { FieldKey, Option, OptionKind } from "../types";

type Props = {
  kind: OptionKind;
  field: FieldKey;
  placeholder: string;
  /** Characters needed before searching; 0 lists options on focus (dropdown behaviour). */
  minChars?: number;
  /** Accept text that is not in the list as a value (relaxed input mode). */
  allowFree?: boolean;
} & (
  | { multiple?: false; value: Option | null; onChange: (v: Option | null) => void }
  | { multiple: true; value: Option[]; onChange: (v: Option[]) => void }
);

/** Searchable autocomplete over real catalog options. Typed text is never a value: only a
 *  selected option is. Unselected text is reported so review can flag it. */
export function Combobox(props: Props) {
  const { kind, field, placeholder, minChars = 2, allowFree = false } = props;
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const [results, setResults] = useState<Option[]>([]);
  const [loading, setLoading] = useState(false);
  const [active, setActive] = useState(0);
  const [editing, setEditing] = useState(false);
  const setPendingText = useFormStore((s) => s.setPendingText);
  const listId = useId();
  const inputRef = useRef<HTMLInputElement>(null);

  const selected = props.multiple ? props.value : props.value ? [props.value] : [];
  const selectedIds = new Set(selected.map((o) => o.id));

  useEffect(() => {
    if (!open || query.trim().length < minChars) {
      setResults([]);
      return;
    }
    const ctrl = new AbortController();
    setLoading(true);
    const t = setTimeout(() => {
      searchOptions(kind, query.trim(), ctrl.signal)
        .then((r) => { setResults(r); setActive(0); })
        .catch(() => undefined)
        .finally(() => setLoading(false));
    }, 150);
    return () => { clearTimeout(t); ctrl.abort(); };
  }, [kind, query, open, minChars]);

  useEffect(() => { setPendingText(field, query.trim()); }, [field, query, setPendingText]);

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
    const text = query.trim().replace(/\s+/g, " ");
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

  const matches = results.filter((o) => !(props.multiple && selectedIds.has(o.id)));
  const typed = query.trim();
  const offerFree = allowFree && !!typed && !results.some((o) => o.label.toLowerCase() === typed.toLowerCase());
  const FREE_ID = "__use_typed__";
  const visible: Option[] = offerFree ? [{ id: FREE_ID, label: `Use "${typed}"`, sublabel: "Not in list" }, ...matches] : matches;
  const pick = (o: Option) => (o.id === FREE_ID ? commitTyped() : choose(o));
  const single = !props.multiple ? props.value : null;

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
          <div className="flex flex-1 items-center justify-between py-1 text-[15px] text-slate-900">
            <button
              type="button"
              className="flex-1 text-left"
              title="Change selection"
              onClick={() => { setEditing(true); setOpen(true); setTimeout(() => inputRef.current?.focus()); }}
            >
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
            role="combobox"
            aria-expanded={open}
            aria-controls={listId}
            className="min-w-[8rem] flex-1 bg-transparent py-1 text-[15px] outline-none placeholder:text-slate-400"
            placeholder={placeholder}
            value={query}
            onChange={(e) => { setQuery(e.target.value); setOpen(true); }}
            onFocus={() => setOpen(true)}
            onBlur={() => setTimeout(() => {
              if (allowFree && inputRef.current?.value.trim()) commitTyped();
              setOpen(false);
              if (!inputRef.current?.value) setEditing(false);
            }, 150)}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { e.preventDefault(); setActive((a) => Math.min(a + 1, visible.length - 1)); }
              else if (e.key === "ArrowUp") { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)); }
              else if (e.key === "Enter" && visible[active]) { e.preventDefault(); pick(visible[active]); }
              else if (e.key === "Enter" && allowFree && typed) { e.preventDefault(); commitTyped(); }
              else if (e.key === "Escape") setOpen(false);
              else if (e.key === "Backspace" && !query && props.multiple && props.value.length) remove(props.value[props.value.length - 1].id);
            }}
          />
        )}
        {loading ? <Loader2 size={14} className="animate-spin text-slate-400" /> : minChars === 0 && !single && <ChevronDown size={16} className="text-slate-500" />}
      </div>
      {query.trim() && !open && !allowFree && (
        <p className="mt-1 text-xs text-amber-700">Select an option from the list — typed text is not saved.</p>
      )}
      {open && (query.trim().length >= minChars || offerFree) && (
        <ul id={listId} role="listbox" className="absolute z-30 mt-1 max-h-64 w-full overflow-auto rounded-md border border-slate-200 bg-white py-1 shadow-lg">
          {visible.length === 0 && !loading && <li className="px-3 py-2 text-sm text-slate-500">No matching options</li>}
          {visible.map((o, i) => (
            <li
              key={o.id}
              role="option"
              aria-selected={i === active}
              onMouseDown={(e) => { e.preventDefault(); pick(o); }}
              onMouseEnter={() => setActive(i)}
              className={`cursor-pointer px-3 py-2 text-sm ${i === active ? "bg-slate-100" : ""}`}
            >
              <div className={o.id === FREE_ID ? "font-medium text-violet-700" : "text-slate-900"}>{o.label}</div>
              {o.sublabel && <div className="text-xs text-slate-500">{o.sublabel}</div>}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
