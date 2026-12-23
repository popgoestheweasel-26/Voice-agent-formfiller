import { AlertTriangle, CheckCircle2, Info, Sparkles, XCircle } from "lucide-react";
import { useUiStore, type ToastTone } from "../state/uiStore";

const STYLE: Record<ToastTone, { cls: string; Icon: typeof Info }> = {
  voice: { cls: "border-violet-200 bg-violet-50 text-violet-800", Icon: Sparkles },
  info: { cls: "border-slate-200 bg-white text-slate-800", Icon: Info },
  warning: { cls: "border-amber-200 bg-amber-50 text-amber-800", Icon: AlertTriangle },
  error: { cls: "border-red-200 bg-red-50 text-red-800", Icon: XCircle },
  success: { cls: "border-emerald-200 bg-emerald-50 text-emerald-800", Icon: CheckCircle2 },
};

export function Toasts() {
  const toasts = useUiStore((s) => s.toasts);
  const dismiss = useUiStore((s) => s.dismissToast);
  return (
    <div className="pointer-events-none fixed right-4 top-4 z-50 flex w-80 flex-col gap-2" aria-live="polite">
      {toasts.map((t) => {
        const { cls, Icon } = STYLE[t.tone];
        return (
          <button
            key={t.id}
            onClick={() => dismiss(t.id)}
            className={`pointer-events-auto flex items-start gap-2 rounded-lg border px-3 py-2 text-left text-sm shadow-md ${cls}`}
          >
            <Icon size={16} className="mt-0.5 shrink-0" />
            <span>{t.message}</span>
          </button>
        );
      })}
    </div>
  );
}
