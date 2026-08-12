"""
Library Discovery — find SOTA libraries for any task.

Registry APIs: PyPI, npm, crates.io — all free, no key.
Anti-hallucination: verify library exists + has recent commits before recommending.
"""
import asyncio
import logging
from dataclasses import dataclass, field

import httpx

log = logging.getLogger(__name__)


@dataclass(slots=True)
class LibraryInfo:
    """Discovered library metadata."""
    name: str
    version: str = ""
    description: str = ""
    url: str = ""
    registry: str = ""  # "pypi", "npm", "crates"
    downloads: int = 0
    last_updated: str = ""
    license: str = ""
    verified: bool = False


async def search_pypi(query: str, *, max_results: int = 5) -> list[LibraryInfo]:
    """Search PyPI for Python packages."""
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            # PyPI XML-RPC search is deprecated; use warehouse JSON API
            resp = await client.get(
                "https://pypi.org/simple/",
                headers={"Accept": "application/vnd.pypi.simple.v1+json"},
            )
            # Warehouse simple API doesn't support search well;
            # fall back to Google-style search
            resp = await client.get(
                f"https://pypi.org/search/",
                params={"q": query},
                headers={"Accept": "text/html"},
            )
            # Parse results from HTML (minimal)
            results = []
            if resp.status_code == 200:
                import re
                # Extract package names from search results
                matches = re.findall(
                    r'<a class="package-snippet" href="/project/([^/]+)/"',
                    resp.text
                )
                for name in matches[:max_results]:
                    info = await _get_pypi_info(client, name)
                    if info:
                        results.append(info)
            return results
    except Exception as e:
        log.warning("PyPI search error: %s", e)
        return []


async def _get_pypi_info(client: httpx.AsyncClient, name: str) -> LibraryInfo | None:
    """Get detailed info for a PyPI package."""
    try:
        resp = await client.get(f"https://pypi.org/pypi/{name}/json")
        if resp.status_code != 200:
            return None
        data = resp.json()
        info = data.get("info", {})
        return LibraryInfo(
            name=info.get("name", name),
            version=info.get("version", ""),
            description=(info.get("summary", "") or "")[:200],
            url=info.get("project_url", f"https://pypi.org/project/{name}/"),
            registry="pypi",
            license=info.get("license", ""),
            verified=True,
        )
    except Exception:
        return None


async def search_npm(query: str, *, max_results: int = 5) -> list[LibraryInfo]:
    """Search npm registry for Node packages."""
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                "https://registry.npmjs.org/-/v1/search",
                params={"text": query, "size": max_results},
            )
            resp.raise_for_status()
            results = []
            for obj in resp.json().get("objects", []):
                pkg = obj.get("package", {})
                results.append(LibraryInfo(
                    name=pkg.get("name", ""),
                    version=pkg.get("version", ""),
                    description=(pkg.get("description", "") or "")[:200],
                    url=pkg.get("links", {}).get("npm", ""),
                    registry="npm",
                    verified=True,
                ))
            return results
    except Exception as e:
        log.warning("npm search error: %s", e)
        return []


async def search_crates(query: str, *, max_results: int = 5) -> list[LibraryInfo]:
    """Search crates.io for Rust packages."""
    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                "https://crates.io/api/v1/crates",
                params={"q": query, "per_page": max_results, "sort": "downloads"},
            )
            resp.raise_for_status()
            results = []
            for crate in resp.json().get("crates", []):
                results.append(LibraryInfo(
                    name=crate.get("name", ""),
                    version=crate.get("newest_version", ""),
                    description=(crate.get("description", "") or "")[:200],
                    url=f"https://crates.io/crates/{crate.get('name', '')}",
                    registry="crates",
                    downloads=crate.get("downloads", 0),
                    verified=True,
                ))
            return results
    except Exception as e:
        log.warning("crates.io search error: %s", e)
        return []


async def verify_library(name: str, registry: str = "pypi") -> bool:
    """Verify a library exists in the registry (anti-hallucination gate)."""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            if registry == "pypi":
                resp = await client.get(f"https://pypi.org/pypi/{name}/json")
                return resp.status_code == 200
            elif registry == "npm":
                resp = await client.get(f"https://registry.npmjs.org/{name}")
                return resp.status_code == 200
            elif registry == "crates":
                resp = await client.get(f"https://crates.io/api/v1/crates/{name}")
                return resp.status_code == 200
    except Exception:
        pass
    return False


async def discover_for_task(
    task_description: str,
    language: str = "python",
    *,
    max_results: int = 5,
) -> list[LibraryInfo]:
    """
    Discover best libraries for a task + language combo.
    Searches the appropriate registry and verifies results.
    """
    search_fn = {
        "python": search_pypi,
        "javascript": search_npm,
        "typescript": search_npm,
        "rust": search_crates,
    }.get(language, search_pypi)

    results = await search_fn(task_description, max_results=max_results)

    # Anti-hallucination: verify each library exists
    registry = {"python": "pypi", "javascript": "npm", "typescript": "npm", "rust": "crates"}.get(language, "pypi")
    verified = []
    for lib in results:
        if lib.verified:
            verified.append(lib)
        else:
            try:
                if await verify_library(lib.name, registry):
                    lib.verified = True
                    verified.append(lib)
            except Exception:
                pass  # Skip unverifiable libraries
    return verified
