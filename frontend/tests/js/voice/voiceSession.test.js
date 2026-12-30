// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { useFormStore } from "../../../ActivityAssistant.Web/wwwroot/js/state/formStore.js";
import { __setSocketForTests, activityOf, handleServerMessage, useVoice } from "../../../ActivityAssistant.Web/wwwroot/js/voice/voiceSession.js";
let sent = [];
beforeEach(() => {
    sent = [];
    useFormStore.getState().reset();
    useVoice.setState({ status: "ready", ttsOn: false, lines: [], lastQuestion: "", clarification: "" });
    __setSocketForTests({ readyState: 1, send: (d) => sent.push(JSON.parse(d)) });
});
afterEach(() => __setSocketForTests(null));
describe("voice session messages", () => {
    it("applies a patch to React state and reports the verified field keys back", () => {
        handleServerMessage({ type: "apply_patch", request_id: "r1", patch: { fund_client: { id: "cli-011", label: "Rahul Sharma" }, time: "15:00" } });
        const v = useFormStore.getState().values;
        expect(v.fundClient?.id).toBe("cli-011");
        expect(v.time).toBe("15:00");
        expect(useFormStore.getState().sources.fund_client).toBe("voice");
        const reply = sent.find((m) => m.type === "patch_result");
        expect(reply.request_id).toBe("r1");
        expect(reply.result.applied_keys.sort()).toEqual(["fund_client", "time"]);
        expect(reply.state.fund_client.id).toBe("cli-011");
    });
    it("keeps the transcript separate from notes", () => {
        handleServerMessage({ type: "user_transcript", text: "we discussed pricing", source: "speech" });
        const v = useFormStore.getState().values;
        expect(v.transcription).toBe("we discussed pricing");
        expect(v.notesHtml).toBe("");
    });
    it("tracks clarification questions and pipeline states", () => {
        handleServerMessage({ type: "assistant", kind: "clarification", text: "Which Rahul Sharma did you mean?" });
        handleServerMessage({ type: "state", state: "needs_clarification" });
        const s = useVoice.getState();
        expect(s.lastQuestion).toBe("Which Rahul Sharma did you mean?");
        expect(s.clarification).toBe("Which Rahul Sharma did you mean?");
        expect(activityOf(s)).toBe("needs_clarification");
    });
    it("shows a recoverable provider error without ending the session", () => {
        handleServerMessage({ type: "error", recoverable: true, message: "Ollama is not running" });
        const s = useVoice.getState();
        expect(s.status).toBe("ready");
        expect(s.error?.message).toContain("Ollama");
    });
});
