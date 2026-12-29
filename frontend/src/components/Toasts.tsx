import { AlertTriangle, CheckCircle2, Info, Sparkles, X, XCircle } from "lucide-react";
import { useUiStore, type ToastTone } from "../state/uiStore";

const STYLE: Record<ToastTone, { cls: string; Icon: typeof Info }> = {
  voice: { cls: "border-violet-200 bg-violet-50 text-violet-800", Icon: Sparkles },
  info: { cls: "border-slate-200 bg-white text-slate-800", Icon: Info },
  warning: { cls: "border-amber-200 bg-amber-50 text-amber-800", Icon: AlertTriangle },
  error: { cls: "border-red-200 bg-red-50 text-red-800", Icon: XCircle },
  success: { cls: "border-emerald-200 bg-emerald-50 text-emerald-800", Icon: CheckCircle2 },
};

// A toast never takes a click meant for what is under it (it can cover the Review & Save
// button): only its small close button reacts to the mouse.
export function Toasts() {
  const toasts = useUiStore((s) => s.toasts);
  const dismiss = useUiStore((s) => s.dismissToast);
  return (
    <div className="pointer-events-none fixed right-4 top-4 z-50 flex w-80 flex-col gap-2" aria-live="polite">
      {toasts.map((t) => {
        const { cls, Icon } = STYLE[t.tone];
        return (
          <div key={t.id} className={`flex items-start gap-2 rounded-lg border px-3 py-2 text-left text-sm shadow-md ${cls}`}>
            <Icon size={16} className="mt-0.5 shrink-0" />
            <span className="flex-1">{t.message}</span>
            <button onClick={() => dismiss(t.id)} aria-label="Dismiss" className="pointer-events-auto -mr-1 rounded p-0.5 opacity-60 hover:opacity-100">
              <X size={14} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
