"""
Shared aiohttp session for external source fetches (step 01b, REFACTOR_PLAN.md).

Every `fetch_*` in pipeline/sources/clients.py, retrieval/semantic_scholar.py,
and the web-search helpers in retrieval/engine.py previously opened a brand
new `aiohttp.ClientSession()` per call — a fresh TCP+TLS handshake per
external source, inside the retrieval latency budget. This module gives them
one pooled, keepalive-enabled session for the life of the process instead.

Not a drop-in for inference/providers.py's LLM calls (bearer-auth provider
traffic already has its own httpx-based ConnectionPool in
agents/optimization/latency.py) — this is specifically for the ~60 unauthenticated
or lightly-authenticated source/API fetches on the retrieval critical path.
"""
import asyncio

import aiohttp

_lock: asyncio.Lock | None = None
_session: aiohttp.ClientSession | None = None


def _get_lock() -> asyncio.Lock:
    # Lazily created so importing this module doesn't require a running
    # event loop (asyncio.Lock() binds to one on some Python versions).
    global _lock
    if _lock is None:
        _lock = asyncio.Lock()
    return _lock


async def get_shared_session() -> aiohttp.ClientSession:
    global _session
    if _session is None or _session.closed:
        async with _get_lock():
            if _session is None or _session.closed:
                _session = aiohttp.ClientSession(
                    connector=aiohttp.TCPConnector(limit=100, ttl_dns_cache=300),
                )
    return _session


async def close_shared_session() -> None:
    """Call on process shutdown to avoid an 'Unclosed client session' warning."""
    global _session
    if _session is not None and not _session.closed:
        await _session.close()
    _session = None


class _PooledSessionCM:
    """
    Drop-in replacement for `async with aiohttp.ClientSession(...) as s:`.

    Returns the shared, pooled session instead of opening a new one, and
    never closes it on exit. Any headers/timeout that used to be passed at
    session-construction time must move to the individual .get()/.post()
    call instead — aiohttp accepts both there.
    """
    async def __aenter__(self) -> aiohttp.ClientSession:
        return await get_shared_session()

    async def __aexit__(self, *exc_info) -> bool:
        return False


def pooled_session() -> _PooledSessionCM:
    return _PooledSessionCM()
