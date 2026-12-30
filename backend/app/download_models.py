"""One-time model download (needs internet once; afterwards everything runs offline).

    python -m app.download_models                 # WHISPER_MODEL, the Kokoro voice and PIPER_VOICE
    python -m app.download_models small           # another Whisper size
    python -m app.download_models --voice en_GB-alan-medium   # another Piper voice

The Kokoro model (about 120 MB with all its voices) is the natural voice used by default
(TTS_ENGINE=kokoro, KOKORO_VOICE picks one of its voices). The Piper voice (about 60 MB) is the
fallback, used when Kokoro cannot be.

Ollama models are pulled with Ollama itself:  ollama pull qwen2.5:3b
Piper voices: https://huggingface.co/rhasspy/piper-voices (samples: https://rhasspy.github.io/piper-samples)
"""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

from .config import get_settings
from .providers import kokoro_tts

# SHA-256 of the Kokoro v1.0 release files: a changed or broken download is not used.
KOKORO_FILES = {
    kokoro_tts.MODEL_FILE: "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    kokoro_tts.VOICES_FILE: "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download_kokoro(model_dir: Path) -> None:
    import httpx

    model_dir.mkdir(parents=True, exist_ok=True)
    for name, sha in KOKORO_FILES.items():
        target = model_dir / name
        if target.is_file() and _sha256(target) == sha:
            print(f"  {name}: already downloaded")
            continue
        part = target.with_name(target.name + ".part")
        print(f"  {name}: downloading ...")
        with httpx.stream("GET", kokoro_tts.DOWNLOAD_BASE + name, follow_redirects=True, timeout=60) as r:
            r.raise_for_status()
            with part.open("wb") as f:
                for chunk in r.iter_bytes(1 << 20):
                    f.write(chunk)
        if _sha256(part) != sha:
            part.unlink()
            raise SystemExit(f"{name}: the download does not match its checksum; try again")
        part.replace(target)


def main() -> None:
    s = get_settings()
    args = sys.argv[1:]
    voice = s.piper_voice
    if "--voice" in args:
        i = args.index("--voice")
        voice = args[i + 1]
        del args[i:i + 2]
    name = args[0] if args else s.whisper_model

    from faster_whisper import WhisperModel

    s.whisper_model_dir.mkdir(parents=True, exist_ok=True)
    print(f"Downloading Whisper '{name}' into {s.whisper_model_dir} ...")
    WhisperModel(name, device="cpu", compute_type="int8", download_root=str(s.whisper_model_dir))

    if s.tts_engine == "kokoro":
        print(f"Downloading the Kokoro voice into {s.kokoro_model_dir} ...")
        download_kokoro(s.kokoro_model_dir)

    s.piper_voice_dir.mkdir(parents=True, exist_ok=True)
    print(f"Downloading Piper voice '{voice}' into {s.piper_voice_dir} ...")
    subprocess.run([sys.executable, "-m", "piper_tts.download_voices", "--download-dir",
                    str(s.piper_voice_dir), voice], check=True)

    print("Done. Speech-to-text and speech output now work offline.")
    print(f"Next, if not done yet:  ollama pull {s.ollama_model}")


if __name__ == "__main__":
    main()
