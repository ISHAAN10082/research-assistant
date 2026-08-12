"""Integrations package for Jarvis agents."""
from .llm import chat_completion, complete, PROVIDERS
from .search import search_web, search_academic, comprehensive_search

__all__ = [
    "chat_completion",
    "complete",
    "PROVIDERS",
    "search_web",
    "search_academic",
    "comprehensive_search"
]