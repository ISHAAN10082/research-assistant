"""
Browser Tools — web page reading for documentation and research.

Uses httpx for lightweight fetching (not full browser-use unless needed).
browser-use (Playwright) is lazy-loaded only for JavaScript-heavy pages.
"""
import asyncio
import logging
import re
from dataclasses import dataclass, field

import httpx

log = logging.getLogger(__name__)


@dataclass(slots=True)
class PageContent:
    """Extracted content from a web page."""
    url: str
    title: str = ""
    text: str = ""
    links: list[str] = field(default_factory=list)
    success: bool = True
    error: str = ""


async def fetch_page(url: str, *, max_chars: int = 50000) -> PageContent:
    """
    Fetch and extract text from a URL. Uses httpx (lightweight).
    Falls back to browser-use for JavaScript-heavy pages.
    """
    try:
        async with httpx.AsyncClient(
            timeout=15.0, follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0 (Jarvis Research Bot)"},
        ) as client:
            resp = await client.get(url)
            resp.raise_for_status()

            content_type = resp.headers.get("content-type", "")
            if "text/html" in content_type:
                return _parse_html(url, resp.text, max_chars)
            elif "application/json" in content_type:
                return PageContent(url=url, text=resp.text[:max_chars])
            else:
                return PageContent(url=url, text=resp.text[:max_chars])

    except Exception as e:
        log.warning("fetch_page failed for %s: %s", url, e)
        return PageContent(url=url, success=False, error=str(e))


def _parse_html(url: str, html: str, max_chars: int) -> PageContent:
    """Extract readable text from HTML."""
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html, "html.parser")

        # Remove script, style, nav, footer
        for tag in soup(["script", "style", "nav", "footer", "header", "aside"]):
            tag.decompose()

        title = soup.title.string if soup.title else ""

        # Get text
        text = soup.get_text(separator="\n", strip=True)
        # Clean up whitespace
        text = re.sub(r"\n{3,}", "\n\n", text)
        text = text[:max_chars]

        # Get links
        links = []
        for a in soup.find_all("a", href=True)[:50]:
            href = a["href"]
            if href.startswith("http"):
                links.append(href)

        return PageContent(url=url, title=title or "", text=text, links=links)

    except ImportError:
        # BeautifulSoup not available — raw text extraction
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text)[:max_chars]
        return PageContent(url=url, text=text)


async def fetch_documentation(url: str) -> PageContent:
    """
    Fetch documentation page — optimized for docs sites.
    Extracts main content, skips navigation/sidebar.
    """
    page = await fetch_page(url, max_chars=100000)
    if not page.success:
        return page

    # Try to extract main content area
    try:
        from bs4 import BeautifulSoup
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(url)
            soup = BeautifulSoup(resp.text, "html.parser")

            # Common doc site content selectors
            main = (
                soup.find("main")
                or soup.find("article")
                or soup.find(class_=re.compile(r"content|docs|markdown|prose"))
                or soup.find(id=re.compile(r"content|docs|main"))
            )
            if main:
                for tag in main(["script", "style", "nav"]):
                    tag.decompose()
                page.text = main.get_text(separator="\n", strip=True)[:100000]

    except Exception:
        pass  # Use original parsed text

    return page


async def search_docs(base_url: str, query: str) -> list[PageContent]:
    """
    Search within a documentation site.
    Tries common search API patterns used by doc frameworks.
    """
    from urllib.parse import urljoin
    results = []

    async with httpx.AsyncClient(timeout=10.0) as client:
        # Try sitemap-based search
        try:
            sitemap_url = urljoin(base_url.rstrip("/") + "/", "sitemap.xml")
            resp = await client.get(sitemap_url)
            if resp.status_code == 200:
                import xml.etree.ElementTree as ET
                try:
                    root = ET.fromstring(resp.text)
                except ET.ParseError:
                    return results
                ns = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}
                urls = [loc.text for loc in root.findall(".//sm:loc", ns) if loc.text]
                # Filter URLs containing query terms
                query_words = query.lower().split()
                matching = [u for u in urls if any(w in u.lower() for w in query_words)][:5]
                for url in matching:
                    page = await fetch_page(url, max_chars=20000)
                    if page.success:
                        results.append(page)
        except Exception:
            pass

    return results
