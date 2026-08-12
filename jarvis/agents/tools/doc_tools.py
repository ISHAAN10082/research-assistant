"""
Document Generation Tools — Typst, Mermaid, Manim for the Doc Agent.

All run as subprocesses (zero RAM in main process).
"""
import asyncio
import logging
import shutil
import tempfile
from pathlib import Path

log = logging.getLogger(__name__)


async def render_mermaid(diagram_code: str, output_path: str, fmt: str = "svg") -> dict:
    """
    Render a Mermaid diagram to SVG/PNG.
    Requires: npm install -g @mermaid-js/mermaid-cli
    """
    mmdc = shutil.which("mmdc")
    if not mmdc:
        return {"success": False, "error": "mermaid-cli not installed. Run: npm i -g @mermaid-js/mermaid-cli"}

    with tempfile.NamedTemporaryFile(suffix=".mmd", mode="w", delete=False) as f:
        f.write(diagram_code)
        input_path = f.name

    try:
        proc = await asyncio.create_subprocess_exec(
            mmdc, "-i", input_path, "-o", output_path, "-f", fmt,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
        return {
            "success": proc.returncode == 0,
            "output_path": output_path,
            "error": stderr.decode() if proc.returncode != 0 else "",
        }
    except asyncio.TimeoutError:
        return {"success": False, "error": "Mermaid render timeout"}
    finally:
        Path(input_path).unlink(missing_ok=True)


async def render_typst(typst_code: str, output_path: str) -> dict:
    """
    Render Typst markup to PDF.
    Requires: cargo install typst-cli OR brew install typst
    """
    typst = shutil.which("typst")
    if not typst:
        return {"success": False, "error": "typst not installed. Run: brew install typst"}

    with tempfile.NamedTemporaryFile(suffix=".typ", mode="w", delete=False) as f:
        f.write(typst_code)
        input_path = f.name

    try:
        proc = await asyncio.create_subprocess_exec(
            typst, "compile", input_path, output_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        return {
            "success": proc.returncode == 0,
            "output_path": output_path,
            "error": stderr.decode() if proc.returncode != 0 else "",
        }
    except asyncio.TimeoutError:
        return {"success": False, "error": "Typst compile timeout"}
    finally:
        Path(input_path).unlink(missing_ok=True)


async def render_manim(
    scene_code: str,
    scene_name: str = "Main",
    output_dir: str = "/tmp/manim_output",
    quality: str = "l",  # l=low, m=medium, h=high
) -> dict:
    """
    Render a Manim animation.
    Requires: pip install manim
    """
    with tempfile.NamedTemporaryFile(suffix=".py", mode="w", delete=False) as f:
        f.write(scene_code)
        script_path = f.name

    try:
        cmd = ["manim", f"-q{quality}", "--media_dir", output_dir, script_path, scene_name]
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=120)

        # Find output video
        output_files = list(Path(output_dir).rglob("*.mp4"))
        video_path = str(output_files[0]) if output_files else ""

        return {
            "success": proc.returncode == 0,
            "video_path": video_path,
            "output": stdout.decode()[:500],
            "error": stderr.decode()[:500] if proc.returncode != 0 else "",
        }
    except asyncio.TimeoutError:
        return {"success": False, "error": "Manim render timeout (120s)"}
    finally:
        Path(script_path).unlink(missing_ok=True)


def _escape_mermaid(text: str) -> str:
    """Escape characters that break Mermaid syntax."""
    # Replace characters that have special meaning in Mermaid
    for ch in '[]|{}()<>"\'/\\':
        text = text.replace(ch, "")
    return text.strip()


def generate_mermaid_diagram(diagram_type: str, **kwargs) -> str:
    """Generate Mermaid diagram code from structured input."""
    if diagram_type == "flowchart":
        nodes = kwargs.get("nodes", [])
        edges = kwargs.get("edges", [])
        lines = ["flowchart TD"]
        for n in nodes:
            label = _escape_mermaid(n.get("label", n["id"]))
            lines.append(f"    {n['id']}[{label}]")
        for e in edges:
            label = f"|{_escape_mermaid(e['label'])}|" if e.get("label") else ""
            lines.append(f"    {e['from']} -->{label} {e['to']}")
        return "\n".join(lines)

    elif diagram_type == "sequence":
        actors = kwargs.get("actors", [])
        messages = kwargs.get("messages", [])
        lines = ["sequenceDiagram"]
        for a in actors:
            lines.append(f"    participant {a}")
        for m in messages:
            arrow = "->>" if m.get("async") else "->"
            lines.append(f"    {m['from']}{arrow}{m['to']}: {m['text']}")
        return "\n".join(lines)

    elif diagram_type == "class":
        classes = kwargs.get("classes", [])
        lines = ["classDiagram"]
        for cls in classes:
            lines.append(f"    class {cls['name']} {{")
            for attr in cls.get("attributes", []):
                lines.append(f"        {attr}")
            for method in cls.get("methods", []):
                lines.append(f"        {method}")
            lines.append("    }")
        return "\n".join(lines)

    return f"%% Unknown diagram type: {diagram_type}"
