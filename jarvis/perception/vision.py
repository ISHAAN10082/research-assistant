"""
Vision — Mac camera or uploaded image → Gemini 2.5 Pro → structured text.
"""
import asyncio
import base64
import logging
import subprocess
import tempfile
import os
from datetime import datetime
from pathlib import Path

import aiohttp

import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from config import GEMINI_API_KEY, GEMINI_BASE_URL, MODELS, OBSIDIAN_SCANS

log = logging.getLogger(__name__)


VISION_PROMPT = (
    "Extract all text, equations, diagrams, and figures from this image. "
    "Structure the output as Markdown. Use LaTeX ($$...$$) for all mathematical expressions. "
    "If there's a figure, describe it in detail. If there's a table, reproduce it as Markdown. "
    "Do not add commentary beyond what's in the image."
)


async def describe_image(image_bytes: bytes, mime: str = "image/jpeg", prompt: str = VISION_PROMPT) -> str:
    """Send image to Gemini Vision → return Markdown text."""
    if not GEMINI_API_KEY:
        return "[Gemini API key not set — vision unavailable]"

    b64 = base64.b64encode(image_bytes).decode()
    payload = {
        "contents": [
            {
                "parts": [
                    {"inline_data": {"mime_type": mime, "data": b64}},
                    {"text": prompt},
                ]
            }
        ],
        "generationConfig": {"temperature": 0.1, "maxOutputTokens": 4096},
    }

    url = (
        f"{GEMINI_BASE_URL}/models/{MODELS['gemini_pro']}:generateContent"
        f"?key={GEMINI_API_KEY}"
    )

    async with aiohttp.ClientSession() as session:
        async with session.post(url, json=payload) as resp:
            data = await resp.json()

    try:
        return data["candidates"][0]["content"]["parts"][0]["text"].strip()
    except (KeyError, IndexError) as e:
        log.error("Gemini vision parse error: %s | response: %s", e, data)
        return ""


async def capture_mac_camera() -> bytes:
    """Capture a frame from the Mac built-in camera using imagesnap."""
    with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
        tmp = f.name
    try:
        proc = await asyncio.create_subprocess_exec(
            "imagesnap", "-w", "0.5", tmp,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        await asyncio.wait_for(proc.wait(), timeout=10.0)
        with open(tmp, "rb") as f:
            return f.read()
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


async def scan_and_save(image_bytes: bytes, source: str = "mac_camera") -> tuple[str, Path]:
    """
    Run vision on image, save to Obsidian Scans, return (text, path).
    Called from the hotkey handler or iPhone Shortcut endpoint.
    """
    text = await describe_image(image_bytes)
    if not text:
        return "", Path()

    OBSIDIAN_SCANS.mkdir(parents=True, exist_ok=True)
    ts   = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    path = OBSIDIAN_SCANS / f"scan_{ts}.md"
    path.write_text(
        f"---\nsource: {source}\ncreated: {ts}\ntags: [jarvis/scan]\n---\n\n{text}\n"
    )
    log.info("Scan saved to %s", path)
    return text, path
