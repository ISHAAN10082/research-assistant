"""
Podcast Generator — NotebookLM-style audio podcasts.
Pipeline: topic → KB retrieval → LLM script → TTS synthesis → MP3
"""
import asyncio
import inspect
import json
import logging
import re
import time
import uuid
from pathlib import Path
from typing import Optional, Callable, Any, Dict

from inference.router import estimate_messages_tokens, QueryTier

log = logging.getLogger(__name__)

MEDIA_DIR = Path.home() / ".jarvis" / "media"
MEDIA_DIR.mkdir(parents=True, exist_ok=True)


def emit(msg: str) -> None:
    """Helper to emit status messages."""
    log.info(msg)


async def generate_podcast(
    topic: str,
    router: Any,
    duration_minutes: int = 3,
    status_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Generate a podcast-style dialogue script and optionally synthesize audio.

    Args:
        topic: The podcast topic
        router: LLM router with .stream() method
        duration_minutes: Target duration in minutes
        status_callback: Optional callback for status updates

    Returns:
        Dictionary with podcast metadata and media path
    """

    async def _emit(msg: str) -> None:
        """Local emit that respects async or sync callbacks."""
        emit(msg)
        if status_callback:
            res = status_callback(msg)
            if inspect.isawaitable(res):
                await res

    # Validate router
    if router is None:
        return {
            "error": "Router is required for podcast generation",
            "type": "error",
        }

    try:
        await _emit(f"Generating podcast script for: {topic}")

        # Ground the script in the user's own KB — previously this went
        # straight to the LLM with just the bare topic string, producing a
        # fluent podcast about the topic in general rather than about what's
        # actually in the user's notes/research.
        kb_context = ""
        try:
            from retrieval.engine import retrieve
            chunks = await retrieve(topic, QueryTier.COGNITION, top_k=8)
            kb_context = "\n\n".join(
                c.get("text", "")[:800] for c in chunks if c.get("text")
            )
        except Exception as e:
            log.debug("Podcast KB retrieval skipped: %s", e)

        grounding = (
            f"\n\nGround the discussion in this material from the user's own "
            f"knowledge base — reference it specifically rather than speaking "
            f"generically about the topic:\n\n{kb_context}"
            if kb_context else ""
        )

        # System prompt for podcast script generation
        system_prompt = f"""You are writing a podcast script for two speakers: HOST and EXPERT.
Create a natural, engaging {duration_minutes}-minute podcast about: {topic}
{grounding}

Output ONLY valid JSON (no markdown), exactly this structure:
{{
  "title": "Episode title",
  "segments": [
    {{"speaker": "HOST", "text": "Welcome! Today we're exploring..."}},
    {{"speaker": "EXPERT", "text": "Great to be here. ..."}},
    ...
  ]
}}
Keep each segment 1-3 sentences. Aim for 15-25 segments total."""

        # Stream the LLM response
        script_text = ""
        await _emit("Streaming script from LLM...")

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": topic},
        ]
        async for chunk in router.stream(
            topic,
            messages,
            context_len=estimate_messages_tokens(messages),
        ):
            script_text += chunk if isinstance(chunk, str) else getattr(chunk, "content", "")

        await _emit("Parsing generated script...")

        # Extract JSON from response (strip markdown if present)
        script_text = script_text.strip()
        if script_text.startswith("```json"):
            script_text = script_text[7:]
        if script_text.startswith("```"):
            script_text = script_text[3:]
        if script_text.endswith("```"):
            script_text = script_text[:-3]
        script_text = script_text.strip()

        # Parse JSON
        script_data = json.loads(script_text)
        title = script_data.get("title", f"Podcast: {topic}")
        segments = script_data.get("segments", [])

        if not segments:
            return {
                "error": "No segments generated",
                "type": "error",
            }

        await _emit(f"Generated {len(segments)} segments, attempting TTS synthesis...")

        # Try to synthesize with Kokoro TTS
        audio_file = None
        try:
            from output.tts import synthesize  # Import from output module

            await _emit("Synthesizing audio with Kokoro TTS...")

            # Generate audio for each segment
            wav_files = []
            for i, segment in enumerate(segments):
                speaker = segment.get("speaker", "HOST")
                text = segment.get("text", "")

                # Select voice parameters based on speaker
                voice_kwargs = {}
                if speaker == "EXPERT":
                    # Slightly higher pitch and slower rate for expert
                    voice_kwargs = {"pitch": 1.1, "speed": 0.9}

                await _emit(f"Synthesizing segment {i+1}/{len(segments)} ({speaker})...")

                # Synthesize this segment
                wav_path = await _synthesize_segment(
                    text, speaker, voice_kwargs, i
                )
                if wav_path:
                    wav_files.append(wav_path)

            if wav_files:
                # Concatenate WAV files
                await _emit("Concatenating audio segments...")
                audio_file = await _concatenate_audio(wav_files, title)

        except ImportError:
            await _emit("Kokoro TTS not available, saving script only")
        except Exception as e:
            await _emit(f"TTS synthesis error: {e}, saving script only")

        # Save script as backup
        script_filename = f"podcast_{uuid.uuid4().hex[:8]}.json"
        script_path = MEDIA_DIR / script_filename
        with open(script_path, "w") as f:
            json.dump(script_data, f, indent=2)

        await _emit(f"Podcast generation complete: {title}")

        # Return result
        if audio_file:
            return {
                "url": f"/media/{audio_file.name}",
                "title": title,
                "type": "audio",
                "segments": len(segments),
                "script_url": f"/media/{script_filename}",
            }
        else:
            return {
                "url": f"/media/{script_filename}",
                "title": title,
                "type": "script",
                "segments": len(segments),
            }

    except json.JSONDecodeError as e:
        await _emit(f"Failed to parse script JSON: {e}")
        return {
            "error": f"Script parsing failed: {e}",
            "type": "error",
        }
    except Exception as e:
        await _emit(f"Podcast generation error: {e}")
        return {
            "error": str(e),
            "type": "error",
        }


async def _synthesize_segment(
    text: str,
    speaker: str,
    voice_kwargs: Dict[str, Any],
    segment_index: int,
) -> Optional[Path]:
    """Synthesize a single segment using TTS."""
    try:
        import soundfile as sf
        from output.tts import synthesize

        # Create audio using Kokoro
        audio_data = await synthesize(text, **voice_kwargs)

        # Save WAV file
        wav_filename = f"podcast_segment_{segment_index:03d}_{speaker.lower()}.wav"
        wav_path = MEDIA_DIR / wav_filename

        # Handle different audio data formats
        if isinstance(audio_data, tuple):
            # (audio, sample_rate) format
            audio, sr = audio_data
        else:
            # Just audio data, assume default sample rate
            audio = audio_data
            sr = 22050

        sf.write(str(wav_path), audio, sr)
        return wav_path

    except Exception as e:
        log.warning(f"Segment synthesis failed: {e}")
        return None


async def _concatenate_audio(
    wav_files: list,
    title: str,
) -> Optional[Path]:
    """Concatenate multiple WAV files into a single audio file."""
    try:
        import soundfile as sf
        from scipy.io import wavfile

        audio_segments = []
        sample_rate = None

        # Load all WAV files
        for wav_path in wav_files:
            sr, audio = wavfile.read(str(wav_path))
            if sample_rate is None:
                sample_rate = sr
            elif sr != sample_rate:
                # Resample if necessary
                from scipy import signal
                num_samples = int(len(audio) * sample_rate / sr)
                audio = signal.resample(audio, num_samples)

            audio_segments.append(audio)

        if not audio_segments or sample_rate is None:
            return None

        # Concatenate
        import numpy as np
        combined = np.concatenate(audio_segments)

        # Save combined audio
        audio_filename = f"podcast_{uuid.uuid4().hex[:8]}.wav"
        audio_path = MEDIA_DIR / audio_filename
        wavfile.write(str(audio_path), sample_rate, combined)

        return audio_path

    except Exception as e:
        log.warning(f"Audio concatenation failed: {e}")
        return None
