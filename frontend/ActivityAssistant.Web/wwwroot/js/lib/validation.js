import { FIELD_LABELS, PROGRESS_FIELDS } from "./formSpec.js";
import { htmlToText } from "./fieldMapping.js";
export function validateForm(v, formats, pendingText, maxFiles, strict) {
    const problems = [];
    const add = (field, problem) => problems.push({ field, label: FIELD_LABELS[field], problem });
    if (!strict) {
        // Relaxed mode: accept any input. Only the file limit is enforced.
        if (v.files.length > maxFiles)
            add("files", `At most ${maxFiles} files`);
        return problems;
    }
    if (!v.fundClient) {
        add("fund_client", pendingText.fund_client ? `"${pendingText.fund_client}" was typed but not selected from the list` : "Required");
    }
    if (!v.activityFormat)
        add("activity_format", "Required");
    else if (!formats.includes(v.activityFormat))
        add("activity_format", `"${v.activityFormat}" is not an available option`);
    for (const f of ["deal", "companies", "research"]) {
        if (pendingText[f])
            add(f, `"${pendingText[f]}" was typed but not selected from the list`);
    }
    if (!/^\d{4}-\d{2}-\d{2}$/.test(v.date))
        add("date", "Missing or invalid");
    if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(v.time))
        add("time", "Missing or invalid");
    if (v.files.length > maxFiles)
        add("files", `At most ${maxFiles} files`);
    return problems;
}
export function isFilled(field, v) {
    switch (field) {
        case "fund_client": return !!v.fundClient;
        case "deal": return !!v.deal;
        case "date": return !!v.date;
        case "time": return !!v.time;
        case "topic": return !!v.topic.trim();
        case "activity_format": return !!v.activityFormat;
        case "companies": return v.companies.length > 0;
        case "research": return v.research.length > 0;
        case "notes": return htmlToText(v.notesHtml).length > 0;
        case "files": return v.files.length > 0;
        default: return false;
    }
}
export function progress(v) {
    const filled = PROGRESS_FIELDS.filter((f) => isFilled(f, v)).length;
    return { filled, total: PROGRESS_FIELDS.length, pct: Math.round((filled / PROGRESS_FIELDS.length) * 100) };
}
