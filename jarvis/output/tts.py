"""
TTS — Kokoro-82M (50x real-time, 100MB, Mac CPU).
Speaks to the active audio device.
"""
import asyncio
import io
import logging
import os
import sys
from functools import lru_cache

import numpy as np
import sounddevice as sd
import soundfile as sf

log = logging.getLogger(__name__)

SAMPLE_RATE_TTS = 24_000   # Kokoro output sample rate
DEFAULT_VOICE   = "af_heart"   # Kokoro voice


@lru_cache(maxsize=1)
def _load_kokoro():
    """Load Kokoro TTS pipeline (once)."""
    try:
        from kokoro import KPipeline
        pipeline = KPipeline(lang_code="a")   # 'a' = American English
        log.info("Kokoro TTS loaded")
        return pipeline
    except ImportError:
        log.error("kokoro not installed. Run: pip install kokoro")
        return None
    except Exception as e:
        log.error("Kokoro load error: %s", e)
        return None


class TTSPlayer:
    """
    Async TTS player with interrupt support.
    Call speak(text) to speak, interrupt() to stop mid-speech.
    """

    def __init__(self, voice: str = DEFAULT_VOICE, device: int | None = None):
        self._voice   = voice
        self._device  = device
        self._stop    = asyncio.Event()
        self._playing = False

    async def speak(self, text: str):
        """Synthesize and play text. Can be interrupted."""
        pipeline = _load_kokoro()
        if pipeline is None:
            await self._fallback_speak(text)
            return

        self._stop.clear()
        self._playing = True

        try:
            # Kokoro streams chunks — play each as it arrives
            loop = asyncio.get_event_loop()
            await loop.run_in_executor(None, self._synthesize_and_play, pipeline, text)
        finally:
            self._playing = False

    def _synthesize_and_play(self, pipeline, text: str):
        """Runs in thread — synthesizes and plays chunk by chunk."""
        try:
            for _, _, audio in pipeline(text, voice=self._voice, speed=1.0, split_pattern=r"[.!?]+"):
                if self._stop.is_set():
                    break
                if audio is None:
                    continue
                # audio is numpy float32
                sd.play(audio, samplerate=SAMPLE_RATE_TTS, device=self._device)
                sd.wait()
        except Exception as e:
            log.error("TTS synthesis error: %s", e)

    def interrupt(self):
        """Stop TTS immediately."""
        self._stop.set()
        sd.stop()
        log.debug("TTS interrupted")

    async def _fallback_speak(self, text: str):
        """macOS say command as fallback."""
        try:
            proc = await asyncio.create_subprocess_exec(
                "say", text,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
        except Exception as e:
            log.error("Fallback TTS failed: %s", e)

    @property
    def is_playing(self) -> bool:
        return self._playing


async def text_to_wav(text: str, voice: str = DEFAULT_VOICE) -> bytes:
    """Synthesize text to WAV bytes (for streaming to iPhone)."""
    pipeline = _load_kokoro()
    if pipeline is None:
        return b""

    audio_chunks = []
    try:
        for _, _, audio in pipeline(text, voice=voice, speed=1.0, split_pattern=r"[.!?]+"):
            if audio is not None:
                audio_chunks.append(audio)
    except Exception as e:
        log.error("TTS to WAV error: %s", e)
        return b""

    if not audio_chunks:
        return b""

    full_audio = np.concatenate(audio_chunks)
    buf = io.BytesIO()
    sf.write(buf, full_audio, SAMPLE_RATE_TTS, format="WAV", subtype="PCM_16")
    return buf.getvalue()
