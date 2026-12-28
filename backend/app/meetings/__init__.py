"""Meeting recorder: records a meeting, transcribes it live with Whisper and summarises it
with Ollama at the end. Completely separate from the Activity form: its own database file,
audio folder, WebSocket (/ws/meeting) and REST endpoints (/api/meetings)."""
