"""
Slides Generator — Dark-themed PPTX presentations.
Pipeline: topic → KB retrieval → LLM outline → python-pptx → PPTX file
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

# Dark theme colors (Jarvis brand)
BG_COLOR = "050709"
TITLE_COLOR = "6366F1"  # indigo
BODY_COLOR = "E2E8F0"  # light
ACCENT_COLOR = "22D3EE"  # cyan
SURFACE_COLOR = "111525"  # card bg


def hex_to_rgb(hex_str: str) -> tuple:
    """Convert hex color string to RGB tuple."""
    h = hex_str.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def emit(msg: str) -> None:
    """Helper to emit status messages."""
    log.info(msg)


async def generate_slides(
    topic: str,
    router: Any,
    n_slides: int = 8,
    status_callback: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """
    Generate a PPTX presentation or markdown outline.

    Args:
        topic: The presentation topic
        router: LLM router with .stream() method
        n_slides: Number of slides to generate
        status_callback: Optional callback for status updates

    Returns:
        Dictionary with presentation metadata and file path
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
            "error": "Router is required for slides generation",
            "type": "error",
        }

    try:
        await _emit(f"Generating {n_slides}-slide presentation on: {topic}")

        # Ground the outline in the user's own KB — previously this went
        # straight to the LLM with just the bare topic string, producing a
        # generic deck rather than one reflecting the user's actual notes.
        kb_context = ""
        try:
            from retrieval.engine import retrieve
            chunks = await retrieve(topic, QueryTier.COGNITION, top_k=8)
            kb_context = "\n\n".join(
                c.get("text", "")[:800] for c in chunks if c.get("text")
            )
        except Exception as e:
            log.debug("Slides KB retrieval skipped: %s", e)

        grounding = (
            f"\n\nGround the slides in this material from the user's own "
            f"knowledge base — reference it specifically rather than staying "
            f"generic about the topic:\n\n{kb_context}\n"
            if kb_context else ""
        )

        # System prompt for slide generation
        system_prompt = f"""Create a {n_slides}-slide presentation on: {topic}
{grounding}
Output ONLY valid JSON:
{{
  "title": "Main title",
  "slides": [
    {{"type": "title", "title": "...", "subtitle": "..."}},
    {{"type": "content", "title": "...", "bullets": ["...", "..."], "notes": "..."}},
    {{"type": "two_col", "title": "...", "left_header": "...", "left_bullets": [...], "right_header": "...", "right_bullets": [...]}},
    {{"type": "quote", "quote": "...", "attribution": "..."}},
    {{"type": "summary", "title": "Key Takeaways", "bullets": [...]}}
  ]
}}"""

        # Stream the LLM response
        outline_text = ""
        await _emit("Streaming outline from LLM...")

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": topic},
        ]
        async for chunk in router.stream(
            topic,
            messages,
            context_len=estimate_messages_tokens(messages),
        ):
            outline_text += chunk if isinstance(chunk, str) else getattr(chunk, "content", "")

        await _emit("Parsing generated outline...")

        # Extract JSON from response (strip markdown if present)
        outline_text = outline_text.strip()
        if outline_text.startswith("```json"):
            outline_text = outline_text[7:]
        if outline_text.startswith("```"):
            outline_text = outline_text[3:]
        if outline_text.endswith("```"):
            outline_text = outline_text[:-3]
        outline_text = outline_text.strip()

        # Parse JSON
        outline_data = json.loads(outline_text)
        title = outline_data.get("title", topic)
        slides = outline_data.get("slides", [])

        if not slides:
            return {
                "error": "No slides generated",
                "type": "error",
            }

        # Try to create PPTX
        pptx_file = None
        try:
            await _emit("Creating PPTX presentation...")
            pptx_file = await _create_pptx_presentation(title, slides)
        except ImportError:
            await _emit("python-pptx not available, generating markdown outline")
        except Exception as e:
            await _emit(f"PPTX creation error: {e}, generating markdown outline")

        # Save outline as JSON backup
        outline_filename = f"slides_{uuid.uuid4().hex[:8]}.json"
        outline_path = MEDIA_DIR / outline_filename
        with open(outline_path, "w") as f:
            json.dump(outline_data, f, indent=2)

        # Generate markdown outline as fallback
        markdown_file = await _create_markdown_outline(title, slides)

        await _emit(f"Presentation generation complete: {title}")

        # Return result
        if pptx_file:
            return {
                "url": f"/media/{pptx_file.name}",
                "title": title,
                "n_slides": len(slides),
                "type": "pptx",
                "markdown_url": f"/media/{markdown_file.name}" if markdown_file else None,
                "outline_url": f"/media/{outline_filename}",
            }
        elif markdown_file:
            return {
                "url": f"/media/{markdown_file.name}",
                "title": title,
                "n_slides": len(slides),
                "type": "markdown",
                "outline_url": f"/media/{outline_filename}",
            }
        else:
            return {
                "url": f"/media/{outline_filename}",
                "title": title,
                "n_slides": len(slides),
                "type": "json",
            }

    except json.JSONDecodeError as e:
        emit(f"Failed to parse outline JSON: {e}")
        return {
            "error": f"Outline parsing failed: {e}",
            "type": "error",
        }
    except Exception as e:
        emit(f"Slides generation error: {e}")
        return {
            "error": str(e),
            "type": "error",
        }


async def _create_pptx_presentation(
    title: str,
    slides: list,
) -> Optional[Path]:
    """Create a PPTX presentation from slide data."""
    try:
        from pptx import Presentation
        from pptx.util import Inches, Pt, Emu
        from pptx.dml.color import RGBColor
        from pptx.enum.text import PP_ALIGN

        # Create presentation
        prs = Presentation()
        prs.slide_width = Inches(13.33)
        prs.slide_height = Inches(7.5)

        # Get color RGBs
        bg_rgb = RGBColor(*hex_to_rgb(BG_COLOR))
        title_rgb = RGBColor(*hex_to_rgb(TITLE_COLOR))
        body_rgb = RGBColor(*hex_to_rgb(BODY_COLOR))
        accent_rgb = RGBColor(*hex_to_rgb(ACCENT_COLOR))
        surface_rgb = RGBColor(*hex_to_rgb(SURFACE_COLOR))

        # Create slides
        for slide_idx, slide_data in enumerate(slides):
            slide_type = slide_data.get("type", "content")

            if slide_type == "title":
                slide = _add_title_slide(
                    prs, slide_data, bg_rgb, title_rgb, body_rgb
                )
            elif slide_type == "content":
                slide = _add_content_slide(
                    prs, slide_data, bg_rgb, title_rgb, body_rgb, accent_rgb, slide_idx
                )
            elif slide_type == "two_col":
                slide = _add_two_col_slide(
                    prs, slide_data, bg_rgb, title_rgb, body_rgb, accent_rgb, slide_idx
                )
            elif slide_type == "quote":
                slide = _add_quote_slide(
                    prs, slide_data, bg_rgb, title_rgb, accent_rgb
                )
            elif slide_type == "summary":
                slide = _add_content_slide(
                    prs, slide_data, bg_rgb, title_rgb, body_rgb, accent_rgb, slide_idx
                )
            else:
                # Default to content slide
                slide = _add_content_slide(
                    prs, slide_data, bg_rgb, title_rgb, body_rgb, accent_rgb, slide_idx
                )

        # Save PPTX
        pptx_filename = f"presentation_{uuid.uuid4().hex[:8]}.pptx"
        pptx_path = MEDIA_DIR / pptx_filename
        prs.save(str(pptx_path))

        return pptx_path

    except Exception as e:
        log.warning(f"PPTX creation failed: {e}")
        raise


def _add_title_slide(prs, slide_data, bg_rgb, title_rgb, body_rgb):
    """Add a title slide."""
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Pt, Inches
    from pptx.enum.text import PP_ALIGN

    blank_layout = prs.slide_layouts[6]  # Blank layout
    slide = prs.slides.add_slide(blank_layout)
    background = slide.background
    fill = background.fill
    fill.solid()
    fill.fore_color.rgb = bg_rgb

    # Add title
    title_box = slide.shapes.add_textbox(
        Inches(0.5), Inches(2.5), Inches(12.33), Inches(2)
    )
    title_frame = title_box.text_frame
    title_frame.word_wrap = True
    p = title_frame.paragraphs[0]
    p.text = slide_data.get("title", "")
    p.font.size = Pt(72)
    p.font.bold = True
    p.font.color.rgb = title_rgb
    p.alignment = PP_ALIGN.CENTER

    # Add subtitle
    subtitle_text = slide_data.get("subtitle", "")
    if subtitle_text:
        subtitle_box = slide.shapes.add_textbox(
            Inches(0.5), Inches(4.7), Inches(12.33), Inches(1.5)
        )
        subtitle_frame = subtitle_box.text_frame
        subtitle_frame.word_wrap = True
        p = subtitle_frame.paragraphs[0]
        p.text = subtitle_text
        p.font.size = Pt(32)
        p.font.color.rgb = body_rgb
        p.alignment = PP_ALIGN.CENTER

    return slide


def _add_content_slide(prs, slide_data, bg_rgb, title_rgb, body_rgb, accent_rgb, slide_idx):
    """Add a content slide with bullets."""
    from pptx.util import Pt, Inches
    from pptx.enum.text import PP_ALIGN

    blank_layout = prs.slide_layouts[6]  # Blank layout
    slide = prs.slides.add_slide(blank_layout)
    background = slide.background
    fill = background.fill
    fill.solid()
    fill.fore_color.rgb = bg_rgb

    # Add title
    title_box = slide.shapes.add_textbox(
        Inches(0.5), Inches(0.4), Inches(12.33), Inches(0.8)
    )
    title_frame = title_box.text_frame
    title_frame.word_wrap = True
    p = title_frame.paragraphs[0]
    p.text = slide_data.get("title", "")
    p.font.size = Pt(44)
    p.font.bold = True
    p.font.color.rgb = title_rgb

    # Add bullets
    bullets = slide_data.get("bullets", [])
    if bullets:
        content_box = slide.shapes.add_textbox(
            Inches(1), Inches(1.5), Inches(11.33), Inches(5.5)
        )
        text_frame = content_box.text_frame
        text_frame.word_wrap = True

        for i, bullet in enumerate(bullets):
            if i == 0:
                p = text_frame.paragraphs[0]
            else:
                p = text_frame.add_paragraph()

            p.text = bullet
            p.font.size = Pt(24)
            p.font.color.rgb = body_rgb
            p.level = 0
            p.space_before = Pt(6)

    # Add slide number in footer
    footer_box = slide.shapes.add_textbox(
        Inches(12), Inches(7.1), Inches(0.8), Inches(0.3)
    )
    footer_frame = footer_box.text_frame
    p = footer_frame.paragraphs[0]
    p.text = str(slide_idx + 1)
    p.font.size = Pt(12)
    p.font.color.rgb = RGBColor(100, 100, 100)
    p.alignment = PP_ALIGN.RIGHT

    return slide


def _add_two_col_slide(prs, slide_data, bg_rgb, title_rgb, body_rgb, accent_rgb, slide_idx):
    """Add a two-column slide."""
    from pptx.util import Pt, Inches
    from pptx.enum.text import PP_ALIGN
    from pptx.dml.color import RGBColor

    blank_layout = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank_layout)
    background = slide.background
    fill = background.fill
    fill.solid()
    fill.fore_color.rgb = bg_rgb

    # Add title
    title_box = slide.shapes.add_textbox(
        Inches(0.5), Inches(0.4), Inches(12.33), Inches(0.8)
    )
    title_frame = title_box.text_frame
    p = title_frame.paragraphs[0]
    p.text = slide_data.get("title", "")
    p.font.size = Pt(44)
    p.font.bold = True
    p.font.color.rgb = title_rgb

    # Left column
    left_header = slide_data.get("left_header", "")
    left_bullets = slide_data.get("left_bullets", [])

    left_header_box = slide.shapes.add_textbox(
        Inches(0.5), Inches(1.4), Inches(5.5), Inches(0.5)
    )
    left_header_frame = left_header_box.text_frame
    p = left_header_frame.paragraphs[0]
    p.text = left_header
    p.font.size = Pt(20)
    p.font.bold = True
    p.font.color.rgb = accent_rgb

    left_box = slide.shapes.add_textbox(
        Inches(0.5), Inches(2), Inches(5.5), Inches(5)
    )
    left_frame = left_box.text_frame
    left_frame.word_wrap = True

    for i, bullet in enumerate(left_bullets):
        if i == 0:
            p = left_frame.paragraphs[0]
        else:
            p = left_frame.add_paragraph()
        p.text = bullet
        p.font.size = Pt(18)
        p.font.color.rgb = body_rgb

    # Right column
    right_header = slide_data.get("right_header", "")
    right_bullets = slide_data.get("right_bullets", [])

    right_header_box = slide.shapes.add_textbox(
        Inches(7.33), Inches(1.4), Inches(5.5), Inches(0.5)
    )
    right_header_frame = right_header_box.text_frame
    p = right_header_frame.paragraphs[0]
    p.text = right_header
    p.font.size = Pt(20)
    p.font.bold = True
    p.font.color.rgb = accent_rgb

    right_box = slide.shapes.add_textbox(
        Inches(7.33), Inches(2), Inches(5.5), Inches(5)
    )
    right_frame = right_box.text_frame
    right_frame.word_wrap = True

    for i, bullet in enumerate(right_bullets):
        if i == 0:
            p = right_frame.paragraphs[0]
        else:
            p = right_frame.add_paragraph()
        p.text = bullet
        p.font.size = Pt(18)
        p.font.color.rgb = body_rgb

    # Add slide number
    footer_box = slide.shapes.add_textbox(
        Inches(12), Inches(7.1), Inches(0.8), Inches(0.3)
    )
    footer_frame = footer_box.text_frame
    p = footer_frame.paragraphs[0]
    p.text = str(slide_idx + 1)
    p.font.size = Pt(12)
    p.font.color.rgb = RGBColor(100, 100, 100)
    p.alignment = PP_ALIGN.RIGHT

    return slide


def _add_quote_slide(prs, slide_data, bg_rgb, title_rgb, accent_rgb):
    """Add a quote slide."""
    from pptx.util import Pt, Inches
    from pptx.enum.text import PP_ALIGN

    blank_layout = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank_layout)
    background = slide.background
    fill = background.fill
    fill.solid()
    fill.fore_color.rgb = bg_rgb

    # Add quote
    quote = slide_data.get("quote", "")
    quote_box = slide.shapes.add_textbox(
        Inches(1.5), Inches(2.5), Inches(10.33), Inches(3)
    )
    quote_frame = quote_box.text_frame
    quote_frame.word_wrap = True
    p = quote_frame.paragraphs[0]
    p.text = f'"{quote}"'
    p.font.size = Pt(40)
    p.font.italic = True
    p.font.color.rgb = accent_rgb
    p.alignment = PP_ALIGN.CENTER

    # Add attribution
    attribution = slide_data.get("attribution", "")
    if attribution:
        attr_box = slide.shapes.add_textbox(
            Inches(1.5), Inches(5.7), Inches(10.33), Inches(0.8)
        )
        attr_frame = attr_box.text_frame
        p = attr_frame.paragraphs[0]
        p.text = f"— {attribution}"
        p.font.size = Pt(20)
        p.font.color.rgb = title_rgb
        p.alignment = PP_ALIGN.CENTER

    return slide


async def _create_markdown_outline(title: str, slides: list) -> Optional[Path]:
    """Create a markdown outline of the presentation."""
    try:
        markdown_lines = [f"# {title}\n"]

        for i, slide in enumerate(slides, 1):
            slide_type = slide.get("type", "content")
            slide_title = slide.get("title", "")

            markdown_lines.append(f"## Slide {i}: {slide_title}")

            if slide_type == "title":
                subtitle = slide.get("subtitle", "")
                if subtitle:
                    markdown_lines.append(f"\n_Subtitle:_ {subtitle}\n")

            elif slide_type == "content":
                bullets = slide.get("bullets", [])
                if bullets:
                    for bullet in bullets:
                        markdown_lines.append(f"- {bullet}")
                notes = slide.get("notes", "")
                if notes:
                    markdown_lines.append(f"\n_Notes:_ {notes}\n")

            elif slide_type == "two_col":
                left_header = slide.get("left_header", "")
                left_bullets = slide.get("left_bullets", [])
                if left_header:
                    markdown_lines.append(f"\n### {left_header}")
                    for bullet in left_bullets:
                        markdown_lines.append(f"- {bullet}")

                right_header = slide.get("right_header", "")
                right_bullets = slide.get("right_bullets", [])
                if right_header:
                    markdown_lines.append(f"\n### {right_header}")
                    for bullet in right_bullets:
                        markdown_lines.append(f"- {bullet}")

            elif slide_type == "quote":
                quote = slide.get("quote", "")
                attribution = slide.get("attribution", "")
                markdown_lines.append(f"\n> {quote}")
                if attribution:
                    markdown_lines.append(f"> — {attribution}")

            markdown_lines.append("")

        # Save markdown
        md_filename = f"slides_outline_{uuid.uuid4().hex[:8]}.md"
        md_path = MEDIA_DIR / md_filename
        with open(md_path, "w") as f:
            f.write("\n".join(markdown_lines))

        return md_path

    except Exception as e:
        log.warning(f"Markdown outline creation failed: {e}")
        return None
