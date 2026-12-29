import { AlertTriangle, Sparkles } from "lucide-react";
import type { ReactNode } from "react";
import { useFormStore } from "../state/formStore";
import type { FieldKey } from "../types";

interface Props {
  field: FieldKey;
  label: ReactNode;
  required?: boolean;
  aside?: ReactNode;
  missing?: boolean;
  children: ReactNode;
  className?: string;
  /** id of the control the label names; null when there is no single control. */
  labelFor?: string | null;
}

/** Label + control wrapper: shows the required marker, a "filled by voice" badge with a
 *  flash animation, the assistant's manual-attention message, and missing-field state. */
export function FieldShell({ field, label, required, aside, missing, children, className = "", labelFor }: Props) {
  const filledAt = useFormStore((s) => s.voiceFilledAt[field]);
  const attention = useFormStore((s) => s.attention[field]);
  return (
    <div id={`field-${field}`} className={`scroll-mt-24 ${className}`}>
      <div className="mb-1 flex min-h-7 items-center justify-between gap-3">
        <label htmlFor={labelFor === null ? undefined : (labelFor ?? `input-${field}`)} className="flex items-center gap-2 text-[15px] font-semibold text-slate-900">
          <span>
            {label}
            {required && <span className="text-red-600">*</span>}
          </span>
          {filledAt && (
            <span className="inline-flex items-center gap-1 rounded-full bg-violet-100 px-2 py-0.5 text-[11px] font-medium text-violet-700">
              <Sparkles size={11} /> Voice
            </span>
          )}
        </label>
        {aside}
      </div>
      <div
        key={filledAt ?? 0}
        className={`rounded-md transition-colors ${filledAt ? "voice-flash" : ""} ${
          missing ? "ring-2 ring-red-300" : attention ? "ring-2 ring-amber-300" : ""
        }`}
      >
        {children}
      </div>
      {attention && (
        <p className="mt-1 flex items-center gap-1 text-xs text-amber-700">
          <AlertTriangle size={12} /> {attention}
        </p>
      )}
      {missing && !attention && <p className="mt-1 text-xs text-red-600">Required</p>}
    </div>
  );
}
