/**
 * Activity form state. Every control in the form is controlled by this store, so voice
 * updates go through React state rather than poking DOM input values.
 */
import { create } from "../core/store.js";
import { applyPatch, htmlToText } from "../lib/fieldMapping.js";
import { FIELD_LABELS } from "../lib/formSpec.js";
const pad = (n) => String(n).padStart(2, "0");
export function nowDefaults() {
    const d = new Date();
    return {
        date: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`,
        time: `${pad(d.getHours())}:${pad(d.getMinutes())}`,
    };
}
function initialValues() {
    return {
        fundClient: null,
        corporateAccess: false,
        deal: null,
        ...nowDefaults(),
        topic: "",
        activityFormat: "Call", // the form's own default, as in the original screen
        companies: [],
        research: [],
        ccInternalTeam: false,
        files: [],
        notesHtml: "",
        transcription: "",
    };
}
const initialSources = () => ({
    date: "default",
    time: "default",
    activity_format: "default",
});
const FIELD_OF = {
    fundClient: "fund_client",
    corporateAccess: "corporate_access",
    deal: "deal",
    date: "date",
    time: "time",
    topic: "topic",
    activityFormat: "activity_format",
    companies: "companies",
    research: "research",
    ccInternalTeam: "cc_internal_team",
    files: "files",
    notesHtml: "notes",
};
export const useFormStore = create((set, get) => ({
    values: initialValues(),
    sources: initialSources(),
    voiceFilledAt: {},
    attention: {},
    pendingText: {},
    notesVersion: 0,
    unreportedManual: [],
    setValue: (key, value) => {
        const field = FIELD_OF[key];
        set((s) => {
            const voiceFilledAt = { ...s.voiceFilledAt };
            const attention = { ...s.attention };
            if (field) {
                delete voiceFilledAt[field];
                delete attention[field];
            }
            return {
                values: { ...s.values, [key]: value },
                sources: field ? { ...s.sources, [field]: "manual" } : s.sources,
                voiceFilledAt,
                attention,
                unreportedManual: field && !s.unreportedManual.includes(field) ? [...s.unreportedManual, field] : s.unreportedManual,
            };
        });
    },
    applyVoicePatch: (patch) => {
        const outcome = applyPatch(get().values, patch);
        const now = Date.now();
        set((s) => {
            const sources = { ...s.sources };
            const voiceFilledAt = { ...s.voiceFilledAt };
            const attention = { ...s.attention };
            const pendingText = { ...s.pendingText };
            for (const f of outcome.applied) {
                sources[f] = "voice";
                voiceFilledAt[f] = now;
                delete attention[f];
                delete pendingText[f];
            }
            return {
                values: outcome.values,
                sources,
                voiceFilledAt,
                attention,
                pendingText,
                notesVersion: outcome.applied.includes("notes") ? s.notesVersion + 1 : s.notesVersion,
            };
        });
        // Re-read the committed state to confirm the store really holds the new values.
        const committed = get().values;
        const failed = [...outcome.failed];
        if (patch.fund_client && committed.fundClient?.id !== patch.fund_client.id) {
            failed.push({ field: "fund_client", reason: "state did not update" });
        }
        const failedKeys = new Set(failed.map((f) => f.field));
        const appliedKeys = outcome.applied.filter((f) => !failedKeys.has(f));
        return { applied: appliedKeys.map((f) => FIELD_LABELS[f]), appliedKeys, failed, added: outcome.added };
    },
    appendTranscript: (text, newTurn) => set((s) => {
        const cur = s.values.transcription;
        const sep = newTurn && cur ? "\n\n" : "";
        return { values: { ...s.values, transcription: cur + sep + (newTurn ? text.trimStart() : text) } };
    }),
    setAttention: (field, message) => set((s) => {
        const attention = { ...s.attention };
        if (message)
            attention[field] = message;
        else
            delete attention[field];
        return { attention };
    }),
    setPendingText: (field, text) => set((s) => {
        if ((s.pendingText[field] ?? "") === text)
            return s;
        const pendingText = { ...s.pendingText };
        if (text)
            pendingText[field] = text;
        else
            delete pendingText[field];
        return { pendingText };
    }),
    takeUnreportedManual: () => {
        const fields = get().unreportedManual;
        if (fields.length)
            set({ unreportedManual: [] });
        return fields;
    },
    reset: () => set((s) => ({
        values: initialValues(),
        sources: initialSources(),
        voiceFilledAt: {},
        attention: {},
        pendingText: {},
        notesVersion: s.notesVersion + 1,
        unreportedManual: [],
    })),
}));
export function toSnapshot() {
    const { values: v, sources } = useFormStore.getState();
    return {
        fund_client: v.fundClient,
        corporate_access: v.corporateAccess,
        deal: v.deal,
        date: v.date,
        time: v.time,
        topic: v.topic,
        activity_format: v.activityFormat,
        companies: v.companies,
        research: v.research,
        cc_internal_team: v.ccInternalTeam,
        notes_html: v.notesHtml,
        notes_text: htmlToText(v.notesHtml),
        files: v.files.map((f) => f.name),
        sources,
    };
}
