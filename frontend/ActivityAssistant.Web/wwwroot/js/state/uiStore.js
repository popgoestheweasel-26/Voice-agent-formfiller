import { create } from "../core/store.js";
import { DEFAULT_ACTIVITY_FORMATS, FIELD_LABELS, MAX_FILES, REQUIRED_FIELDS } from "../lib/formSpec.js";
let nextToastId = 1;
export const useUiStore = create((set, get) => ({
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
