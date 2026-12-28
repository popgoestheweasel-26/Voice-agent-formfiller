"""Form assistant: the server ignores microphone audio while it works on a turn."""

from __future__ import annotations

import asyncio

import numpy as np

from tests.test_speech import load, silence


def test_form_assistant_ignores_audio_while_filling_the_form():
    from app.config import get_settings
    from app.voice_ws import VoiceSession

    async def go() -> None:
        s = VoiceSession(ws=None, settings=get_settings(), catalog=None, providers=None)  # type: ignore[arg-type]
        speech = np.concatenate([silence(0.5), load("clear.wav"), silence(1.2)]).tobytes()
        s._busy = True                                       # a turn is being worked on
        for i in range(0, len(speech), 1280):
            s.accept_audio(speech[i:i + 1280])
        assert s._turns.empty() and not s.segmenter.in_speech
        s._busy = False                                      # reply sent: listening again
        for i in range(0, len(speech), 1280):
            s.accept_audio(speech[i:i + 1280])
        assert s._turns.qsize() == 1 and s._busy is True     # the utterance pauses listening at once
        for i in range(0, len(speech), 1280):                # more talking while it works: ignored
            s.accept_audio(speech[i:i + 1280])
        assert s._turns.qsize() == 1
        await asyncio.sleep(0)

    asyncio.run(go())
