import { create } from "zustand";
import type { Meta } from "../types";
import { DEFAULT_ACTIVITY_FORMATS, FIELD_LABELS, MAX_FILES, REQUIRED_FIELDS } from "../lib/formSpec";

export type ToastTone = "voice" | "info" | "warning" | "error" | "success";

export interface Toast {
  id: number;
  message: string;
  tone: ToastTone;
}

interface UiStore {
  meta: Meta;
  toasts: Toast[];
  reviewOpen: boolean;
  lastSaved: { id: string; created_at: string } | null;
  notesTab: "notes" | "transcription";
  toast: (message: string, tone?: ToastTone) => void;
  dismissToast: (id: number) => void;
  setReviewOpen: (open: boolean) => void;
  setMeta: (meta: Meta) => void;
  setLastSaved: (saved: UiStore["lastSaved"]) => void;
  setNotesTab: (tab: UiStore["notesTab"]) => void;
}

let nextToastId = 1;

export const useUiStore = create<UiStore>((set, get) => ({
  meta: {
    activity_formats: DEFAULT_ACTIVITY_FORMATS,
    required_fields: REQUIRED_FIELDS,
    field_labels: FIELD_LABELS,
    max_files: MAX_FILES,
    max_file_bytes: 25 * 1024 * 1024,
    strict_validation: false,
    tts_engine: "piper",
    barge_in: "normal",
  },
  toasts: [],
  reviewOpen: false,
  lastSaved: null,
  notesTab: "notes",
  toast: (message, tone = "info") => {
    const id = nextToastId++;
    set((s) => ({ toasts: [...s.toasts.slice(-4), { id, message, tone }] }));
    setTimeout(() => get().dismissToast(id), tone === "error" ? 7000 : 3500);
  },
  dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
  setReviewOpen: (reviewOpen) => set({ reviewOpen }),
  setMeta: (meta) => set({ meta }),
  setLastSaved: (lastSaved) => set({ lastSaved }),
  setNotesTab: (notesTab) => set({ notesTab }),
}));
