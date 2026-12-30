import { Lock, Wifi, WifiOff } from "lucide-react";
import { useEffect, useState } from "react";
import { fetchProviderHealth } from "../lib/api";
import type { ProviderHealth } from "../types";
import { useVoice } from "../voice/voiceSession";

const VOICE_LABEL = { piper: "Natural voice", browser: "Browser (on-device)", none: "Text only" } as const;
const ENGINE_NAME: Record<string, string> = { kokoro: "Kokoro", piper: "Piper" };

/** Active local models, backend status and the privacy indicator. */
export function ProviderBar() {
  const active = useVoice((s) => s.providers);
  const ttsEngine = useVoice((s) => s.ttsEngine);
  const ttsNote = useVoice((s) => s.ttsNote);
  const ttsOn = useVoice((s) => s.ttsOn);
  const [health, setHealth] = useState<ProviderHealth | null>(null);
  const [backendUp, setBackendUp] = useState<boolean | null>(null);

  useEffect(() => {
    let alive = true;
    const load = () =>
      fetchProviderHealth()
        .then((h) => { if (alive) { setHealth(h); setBackendUp(true); } })
        .catch(() => { if (alive) setBackendUp(false); });
    void load();
    const t = setInterval(load, 15000);
    return () => { alive = false; clearInterval(t); };
  }, []);

  const speechModel = active?.speech.model || health?.speech.model || "—";
  const llmModel = active?.llm.model || health?.llm.model || "—";
  const engine = health ? ENGINE_NAME[health.tts.provider] : undefined;
  const voiceModel = ttsEngine === "piper" && engine ? `${engine} ${health?.tts.model ?? ""}`.trim() : "";
  const problem = health && !health.ready ? (!health.llm.ok ? health.llm.detail : health.speech.detail) : null;

  return (
    <div className="space-y-1.5 border-b px-4 py-2.5 text-xs" data-testid="provider-bar">
      <div className="flex items-center gap-2">
        <span className="inline-flex items-center gap-1.5 font-medium text-emerald-700">
          <Lock size={12} /> Private: everything runs on this computer
        </span>
        <span className="ml-auto inline-flex items-center gap-1 text-slate-500" title="Backend connection">
          {backendUp === false ? <WifiOff size={12} className="text-red-500" /> : <Wifi size={12} className={backendUp ? "text-emerald-600" : ""} />}
          {backendUp === false ? "Backend offline" : backendUp ? "Connected" : "Checking…"}
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-slate-600">
        <span>Hearing: <b className="font-medium text-slate-800">Whisper {speechModel}</b></span>
        <span>Understanding: <b className="font-medium text-slate-800">Ollama {llmModel}</b></span>
        <span>
          Voice: <b className="font-medium text-slate-800">{ttsOn ? VOICE_LABEL[ttsEngine] : "Muted"}</b>
          {ttsOn && voiceModel && <span className="text-slate-500"> ({voiceModel})</span>}
        </span>
      </div>
      {problem && <p className="rounded bg-amber-50 px-2 py-1 text-amber-800">{problem}</p>}
      {ttsOn && ttsNote && ttsEngine !== "piper" && (
        <p className="rounded bg-amber-50 px-2 py-1 text-amber-800" data-testid="tts-note">{ttsNote}</p>
      )}
    </div>
  );
}
