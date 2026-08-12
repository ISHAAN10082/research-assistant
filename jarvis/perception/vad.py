"""
Silero VAD — Voice Activity Detection.
Reads from sounddevice, emits speech segments as bytes for STT.
"""
import asyncio
import logging
import time
from collections import deque
from io import BytesIO

import numpy as np
import sounddevice as sd
import soundfile as sf
import torch

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import (
    SAMPLE_RATE, VAD_CHUNK_MS, VAD_THRESHOLD,
    SILENCE_TIMEOUT_S, MAX_SPEECH_S,
)

log = logging.getLogger(__name__)

# Silero VAD model (loaded once at import)
_vad_model = None
_vad_utils  = None

def _load_silero():
    global _vad_model, _vad_utils
    if _vad_model is None:
        log.info("Loading Silero VAD model...")
        _vad_model, _vad_utils = torch.hub.load(
            "snakers4/silero-vad",
            "silero_vad",
            force_reload=False,
            onnx=False,
        )
        _vad_model.eval()
        log.info("Silero VAD ready")
    return _vad_model, _vad_utils


class VADStream:
    """
    Async generator that yields complete speech utterances as WAV bytes.

    Usage:
        async for wav_bytes in VADStream():
            text = await stt.transcribe(wav_bytes)
    """

    def __init__(
        self,
        device: int | None = None,
        push_to_talk: bool = False,
    ):
        self.device         = device
        self.push_to_talk   = push_to_talk
        self._queue: asyncio.Queue[np.ndarray | None] = asyncio.Queue()
        self._ptt_active    = False
        self._stream        = None

        model, utils = _load_silero()
        self._model = model
        (self._get_speech_ts,
         self._save_audio,
         self._read_audio,
         self._VADIterator,
         self._collect_chunks) = utils

        self._vad_iter = self._VADIterator(
            self._model,
            threshold=VAD_THRESHOLD,
            sampling_rate=SAMPLE_RATE,
            min_silence_duration_ms=int(SILENCE_TIMEOUT_S * 1000),
            speech_pad_ms=80,
        )

        self._chunk_samples = int(SAMPLE_RATE * VAD_CHUNK_MS / 1000)

    # ── PTT control ──────────────────────────────────────────────────────────
    def start_ptt(self):  self._ptt_active = True
    def stop_ptt(self):   self._ptt_active = False

    # ── sounddevice callback → queue ─────────────────────────────────────────
    def _sd_callback(self, indata, frames, time_info, status):
        if status:
            log.debug("sounddevice status: %s", status)
        chunk = indata[:, 0].copy()                 # mono
        self._queue.put_nowait(chunk)

    # ── Main async generator ──────────────────────────────────────────────────
    async def __aiter__(self):
        loop = asyncio.get_event_loop()

        self._stream = sd.InputStream(
            samplerate=SAMPLE_RATE,
            blocksize=self._chunk_samples,
            dtype="float32",
            channels=1,
            device=self.device,
            callback=self._sd_callback,
        )
        self._stream.start()
        log.info("VAD stream started (device=%s)", self.device or "default")

        speech_buf: list[np.ndarray] = []
        recording              = False
        last_speech_ts         = 0.0
        recording_start_ts     = 0.0

        try:
            while True:
                chunk = await asyncio.wait_for(self._queue.get(), timeout=5.0)

                if self.push_to_talk and not self._ptt_active:
                    speech_buf.clear()
                    recording = False
                    self._vad_iter.reset_states()
                    continue

                # Feed to Silero
                tensor = torch.from_numpy(chunk)
                speech_dict = self._vad_iter(tensor, return_seconds=False)

                now = time.monotonic()

                if speech_dict is not None and speech_dict.get("start") is not None:
                    # Speech started
                    if not recording:
                        recording          = True
                        recording_start_ts = now
                        log.debug("Speech started")

                if recording:
                    speech_buf.append(chunk)
                    last_speech_ts = now

                    # Detect end: silence timeout or max length
                    silence_gap  = now - last_speech_ts
                    total_dur    = now - recording_start_ts
                    end_of_turn  = (
                        (speech_dict is not None and speech_dict.get("end") is not None)
                        or silence_gap > SILENCE_TIMEOUT_S
                        or total_dur   > MAX_SPEECH_S
                    )

                    if end_of_turn and len(speech_buf) > 3:
                        audio = np.concatenate(speech_buf)
                        wav   = _array_to_wav(audio)
                        yield wav

                        speech_buf.clear()
                        recording = False
                        self._vad_iter.reset_states()
                        log.debug("Utterance emitted (%.1fs)", total_dur)

        except asyncio.TimeoutError:
            log.warning("VAD: queue timeout — no audio received")
        except asyncio.CancelledError:
            pass
        finally:
            self._stream.stop()
            self._stream.close()
            log.info("VAD stream stopped")


def _array_to_wav(audio: np.ndarray) -> bytes:
    """Convert float32 numpy array → WAV bytes (16kHz mono)."""
    buf = BytesIO()
    sf.write(buf, audio, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()


def list_audio_devices() -> list[dict]:
    """Return all available audio input devices."""
    return [
        {"index": i, "name": d["name"], "channels": d["max_input_channels"]}
        for i, d in enumerate(sd.query_devices())
        if d["max_input_channels"] > 0
    ]
