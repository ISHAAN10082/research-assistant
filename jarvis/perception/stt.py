"""
Speech-to-Text — Groq Whisper primary, Deepgram backup, whisper.cpp offline.
"""
import asyncio
import io
import logging
import os
import subprocess
import tempfile
from pathlib import Path

import aiohttp
from groq import AsyncGroq

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    GROQ_API_KEY, DEEPGRAM_API_KEY, MODELS, JARVIS_DIR,
)

log = logging.getLogger(__name__)


class STTClient:
    """
    Async STT with automatic fallback.

    Priority:
      1. Groq Whisper-large-v3-turbo  (cloud, <3% WER, <500ms)
      2. Deepgram Nova-3               (cloud, ~3% WER, backup)
      3. whisper.cpp base.en           (offline, ~4% WER, fallback)
    """

    def __init__(self):
        self._groq = AsyncGroq(api_key=GROQ_API_KEY) if GROQ_API_KEY else None
        self._deepgram_key = DEEPGRAM_API_KEY
        self._offline_bin  = self._find_whisper_cpp()
        self._offline_model = JARVIS_DIR / "models" / "ggml-base.en.bin"

    def _find_whisper_cpp(self) -> str | None:
        for candidate in ["/usr/local/bin/whisper", "whisper-cpp", "whisper"]:
            if subprocess.run(["which", candidate], capture_output=True).returncode == 0:
                return candidate
        return None

    async def transcribe(self, wav_bytes: bytes) -> str:
        """Transcribe WAV bytes → text string."""
        # Try Groq first
        if self._groq and GROQ_API_KEY:
            try:
                text = await self._groq_transcribe(wav_bytes)
                if text:
                    return text
            except Exception as e:
                log.warning("Groq STT failed: %s", e)

        # Deepgram backup
        if self._deepgram_key:
            try:
                text = await self._deepgram_transcribe(wav_bytes)
                if text:
                    return text
            except Exception as e:
                log.warning("Deepgram STT failed: %s", e)

        # Offline whisper.cpp
        if self._offline_bin and self._offline_model.exists():
            try:
                return await self._offline_transcribe(wav_bytes)
            except Exception as e:
                log.warning("Offline STT failed: %s", e)

        log.error("All STT providers failed")
        return ""

    async def _groq_transcribe(self, wav_bytes: bytes) -> str:
        audio_file = ("audio.wav", io.BytesIO(wav_bytes), "audio/wav")
        response = await self._groq.audio.transcriptions.create(
            file=audio_file,
            model=MODELS["groq_whisper"],
            response_format="text",
            language="en",
        )
        return str(response).strip()

    async def _deepgram_transcribe(self, wav_bytes: bytes) -> str:
        url = "https://api.deepgram.com/v1/listen?model=nova-3&language=en"
        headers = {
            "Authorization": f"Token {self._deepgram_key}",
            "Content-Type": "audio/wav",
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(url, data=wav_bytes, headers=headers) as resp:
                data = await resp.json()
                return (
                    data.get("results", {})
                        .get("channels", [{}])[0]
                        .get("alternatives", [{}])[0]
                        .get("transcript", "")
                        .strip()
                )

    async def _offline_transcribe(self, wav_bytes: bytes) -> str:
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(wav_bytes)
            tmp_path = f.name
        try:
            proc = await asyncio.create_subprocess_exec(
                self._offline_bin,
                "-m", str(self._offline_model),
                "-f", tmp_path,
                "--no-timestamps",
                "-otxt",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=30.0)
            return stdout.decode().strip()
        finally:
            os.unlink(tmp_path)
