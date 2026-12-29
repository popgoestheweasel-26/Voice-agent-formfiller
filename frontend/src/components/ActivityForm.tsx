import { Mic, MicOff, Paperclip, X } from "lucide-react";
import { useMemo, useRef } from "react";
import { validateForm } from "../lib/validation";
import { useFormStore } from "../state/formStore";
import { useUiStore } from "../state/uiStore";
import { startSession, stopSession, useVoice } from "../voice/voiceSession";
import { Combobox } from "./Combobox";
import { FieldShell } from "./FieldShell";
import { RichTextEditor } from "./RichTextEditor";

export function ActivityForm({ showMissing }: { showMissing: boolean }) {
  const v = useFormStore((s) => s.values);
  const pendingText = useFormStore((s) => s.pendingText);
  const setValue = useFormStore((s) => s.setValue);
  const meta = useUiStore((s) => s.meta);
  const free = !meta.strict_validation;
  const formatOptions = useMemo(() => meta.activity_formats.map((f) => ({ id: f, label: f })), [meta.activity_formats]);
  const format = v.activityFormat ? (formatOptions.find((o) => o.label === v.activityFormat) ?? { id: `free:${v.activityFormat}`, label: v.activityFormat }) : null;
  const problems = showMissing ? validateForm(v, meta.activity_formats, pendingText, meta.max_files, meta.strict_validation) : [];
  const missing = (f: string) => problems.some((p) => p.field === f);

  return (
    <div className="grid grid-cols-1 gap-x-10 gap-y-7 px-7 py-8 md:grid-cols-2">
      <FieldShell
        field="fund_client"
        label="Fund Client / Company Exec"
        required
        missing={missing("fund_client")}
        aside={
          <label className="flex cursor-pointer items-center gap-2 text-[15px] font-semibold text-slate-900">
            <input
              type="checkbox"
              className="h-4 w-4 accent-slate-800"
              checked={v.corporateAccess}
              onChange={(e) => setValue("corporateAccess", e.target.checked)}
            />
            Corporate Access
            <VoiceDot field="corporate_access" />
          </label>
        }
      >
        <Combobox
          kind="clients"
          field="fund_client"
          placeholder="Select, or type to search"
          allowFree={free}
          value={v.fundClient}
          onChange={(o) => setValue("fundClient", o)}
        />
      </FieldShell>

      <FieldShell field="deal" label="Tag a Deal" missing={missing("deal")}>
        <Combobox kind="deals" field="deal" allowFree={free} placeholder="Choose an option" value={v.deal} onChange={(o) => setValue("deal", o)} />
      </FieldShell>

      <FieldShell field="date" label="Date" missing={missing("date")}>
        <input id="input-date" type="date" className="field-input" value={v.date} onChange={(e) => setValue("date", e.target.value)} />
      </FieldShell>

      <FieldShell field="time" label="Time:" missing={missing("time")}>
        <input id="input-time" type="time" className="field-input" value={v.time} onChange={(e) => setValue("time", e.target.value)} />
      </FieldShell>

      <FieldShell field="topic" label="Topic">
        <input
          id="input-topic"
          className="field-input"
          placeholder="Enter Meeting Title"
          maxLength={free ? undefined : 200}
          value={v.topic}
          onChange={(e) => setValue("topic", e.target.value)}
        />
      </FieldShell>

      <FieldShell field="activity_format" label="Activity Format" required missing={missing("activity_format")}>
        {/* The same dropdown as the other fields: every format is listed on focus, also when one
            is already chosen (a browser datalist only showed options matching the current text). */}
        <Combobox
          field="activity_format"
          options={formatOptions}
          allowFree={free}
          placeholder={free ? "Choose or type a format" : "Choose an option"}
          value={format}
          onChange={(o) => setValue("activityFormat", o?.label ?? "")}
        />
      </FieldShell>

      <FieldShell field="companies" label="Companies Discussed" missing={missing("companies")}>
        <Combobox multiple allowFree={free} kind="companies" field="companies" placeholder="Type to Search..." value={v.companies} onChange={(o) => setValue("companies", o)} />
      </FieldShell>

      <FieldShell field="research" label="Research Discussed" missing={missing("research")}>
        <Combobox multiple allowFree={free} kind="research" field="research" placeholder="Type to Search..." value={v.research} onChange={(o) => setValue("research", o)} />
      </FieldShell>

      <div className="md:col-span-2">
        <label className="inline-flex cursor-pointer items-center gap-3 text-[15px] font-semibold text-slate-900" id="field-cc_internal_team">
          <input
            type="checkbox"
            className="h-4 w-4 accent-slate-800"
            checked={v.ccInternalTeam}
            onChange={(e) => setValue("ccInternalTeam", e.target.checked)}
          />
          Cc Internal Team
          <VoiceDot field="cc_internal_team" />
        </label>
      </div>

      <div className="md:col-span-2">
        <FileField />
      </div>

      <div className="md:col-span-2">
        <FormMicButton />
      </div>

      <div className="md:col-span-2">
        <NotesTabs />
      </div>
    </div>
  );
}

function VoiceDot({ field }: { field: "corporate_access" | "cc_internal_team" }) {
  const at = useFormStore((s) => s.voiceFilledAt[field]);
  return at ? <span key={at} className="voice-flash rounded-full bg-violet-100 px-1.5 text-[11px] font-medium text-violet-700">Voice</span> : null;
}

function FileField() {
  const files = useFormStore((s) => s.values.files);
  const setValue = useFormStore((s) => s.setValue);
  const max = useUiStore((s) => s.meta.max_files);
  const toast = useUiStore((s) => s.toast);
  const ref = useRef<HTMLInputElement>(null);

  function add(list: FileList | null) {
    if (!list) return;
    const names = new Set(files.map((f) => f.name));
    const next = [...files, ...Array.from(list).filter((f) => !names.has(f.name))];
    if (next.length > max) toast(`Only ${max} files can be attached; extra files were ignored.`, "warning");
    setValue("files", next.slice(0, max));
    if (ref.current) ref.current.value = "";
  }

  return (
    <FieldShell field="files" label={<>Select Files <span className="ml-2 text-sm font-medium text-slate-500">{files.length} / {max} files</span></>}>
      <div className="flex items-center gap-3 border border-slate-200 px-4 py-3">
        <button
          type="button"
          onClick={() => ref.current?.click()}
          disabled={files.length >= max}
          className="inline-flex items-center gap-2 rounded border border-slate-400 bg-slate-100 px-3 py-1.5 text-sm text-slate-900 hover:bg-slate-200 disabled:opacity-50"
        >
          <Paperclip size={14} /> Choose Files
        </button>
        <span className="text-sm text-slate-700">{files.length ? `${files.length} file${files.length > 1 ? "s" : ""} chosen` : "No file chosen"}</span>
        <input ref={ref} id="input-files" type="file" multiple hidden onChange={(e) => add(e.target.files)} />
      </div>
      {files.length === 0 ? (
        <p className="mt-2 text-sm italic text-slate-500">No file selected</p>
      ) : (
        <ul className="mt-2 flex flex-wrap gap-2">
          {files.map((f) => (
            <li key={f.name} className="inline-flex items-center gap-1 rounded bg-slate-100 py-1 pl-2 pr-1 text-sm">
              {f.name} <span className="text-xs text-slate-500">({Math.ceil(f.size / 1024)} KB)</span>
              <button type="button" aria-label={`Remove ${f.name}`} onClick={() => setValue("files", files.filter((x) => x !== f))} className="rounded p-0.5 hover:bg-slate-200">
                <X size={12} />
              </button>
            </li>
          ))}
        </ul>
      )}
    </FieldShell>
  );
}

function FormMicButton() {
  const status = useVoice((s) => s.status);
  const on = status === "ready" || status === "connecting";
  return (
    <button
      type="button"
      onClick={() => (on ? stopSession() : startSession())}
      title={on ? "Stop voice assistant" : "Fill this form by voice"}
      className={`grid h-14 w-14 place-items-center rounded-full transition ${on ? "bg-violet-600 text-white shadow-lg shadow-violet-300" : "bg-slate-200 text-slate-900 hover:bg-slate-300"}`}
    >
      {on ? <MicOff size={24} /> : <Mic size={24} />}
    </button>
  );
}

function NotesTabs() {
  const tab = useUiStore((s) => s.notesTab);
  const setTab = useUiStore((s) => s.setNotesTab);
  const transcription = useFormStore((s) => s.values.transcription);
  const tabCls = (t: string) =>
    `px-7 py-2.5 text-[15px] ${tab === t ? "-mb-px rounded-t border border-b-white border-slate-200 bg-white font-semibold text-slate-900" : "text-slate-600 hover:text-slate-900"}`;
  return (
    <FieldShell field="notes" label="" labelFor={null}>
      <div className="flex border-b border-slate-200" role="tablist">
        <button role="tab" aria-selected={tab === "notes"} className={tabCls("notes")} onClick={() => setTab("notes")}>Notes</button>
        <button role="tab" aria-selected={tab === "transcription"} className={tabCls("transcription")} onClick={() => setTab("transcription")}>Transcription</button>
      </div>
      <div className="mt-3">
        {tab === "notes" ? (
          <RichTextEditor />
        ) : (
          <div className="min-h-[260px] whitespace-pre-wrap border border-slate-200 bg-white px-6 py-5 text-[15px] leading-relaxed text-slate-800">
            {transcription || <span className="italic text-slate-400">Your spoken words appear here, verbatim, while the voice assistant is on.</span>}
          </div>
        )}
      </div>
    </FieldShell>
  );
}
