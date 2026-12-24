"""One-time model download (needs internet once; afterwards everything runs offline).

    python -m app.download_models                 # WHISPER_MODEL + PIPER_VOICE from .env
    python -m app.download_models small           # another Whisper size
    python -m app.download_models --voice en_GB-alan-medium   # another Piper voice

Ollama models are pulled with Ollama itself:  ollama pull qwen2.5:3b
Piper voices: https://huggingface.co/rhasspy/piper-voices (samples: https://rhasspy.github.io/piper-samples)
"""

from __future__ import annotations

import subprocess
import sys

from .config import get_settings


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

    s.piper_voice_dir.mkdir(parents=True, exist_ok=True)
    print(f"Downloading Piper voice '{voice}' into {s.piper_voice_dir} ...")
    subprocess.run([sys.executable, "-m", "piper_tts.download_voices", "--download-dir",
                    str(s.piper_voice_dir), voice], check=True)

    print("Done. Speech-to-text and speech output now work offline.")
    print(f"Next, if not done yet:  ollama pull {s.ollama_model}")


if __name__ == "__main__":
    main()
