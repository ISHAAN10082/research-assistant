"""
Context Compression and Smart Truncation
Built for: Efficient context management within token budgets

Features:
1. Smart context truncation (preserve important parts)
2. Token预算 management
3. Message summarization
4. Relevance-based filtering
5. Sliding window context
"""
import json
import time
import hashlib
from dataclasses import dataclass, field
from typing import Optional, Callable, Any
from datetime import datetime
import re

# ═══════════════════════════════════════════════════════════════════
# TOKEN ESTIMATOR
# ═══════════════════════════════════════════════════════════════════

def estimate_tokens(text: str) -> int:
    """
    Estimate token count for text.
    Rough approximation: ~4 chars per token for English.
    """
    # Split into words
    words = text.split()
    # Average token is ~1.3 words for English
    return int(len(words) * 1.3)

def estimate_tokens_messages(messages: list[dict]) -> int:
    """Estimate total tokens in messages list."""
    total = 0
    for msg in messages:
        # Role + content
        total += estimate_tokens(f"{msg.get('role', '')}: {msg.get('content', '')}")
        # Add overhead for role
        total += 4
    return total

# ═══════════════════════════════════════════════════════════════════
# CONTEXT COMPRESSOR
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CompressionResult:
    """Result of context compression."""
    original_tokens: int
    compressed_tokens: int
    compression_ratio: float
    messages: list[dict]
    dropped_count: int

class ContextCompressor:
    """
    Compresses context to fit within token budget.
    Strategies:
    1. Truncate middle (keep system + recent)
    2. Summarize old messages
    3. Filter by relevance
    4. Remove redundant content
    """

    def __init__(
        self,
        max_tokens: int = 128_000,
        preserve_system: bool = True,
        preserve_recent: int = 10
    ):
        self.max_tokens = max_tokens
        self.preserve_system = preserve_system
        self.preserve_recent = preserve_recent

    def compress(
        self,
        messages: list[dict],
        strategy: str = "smart"
    ) -> CompressionResult:
        """
        Compress messages to fit token budget.
        """
        original_tokens = estimate_tokens_messages(messages)

        if original_tokens <= self.max_tokens:
            return CompressionResult(
                original_tokens=original_tokens,
                compressed_tokens=original_tokens,
                compression_ratio=1.0,
                messages=messages,
                dropped_count=0
            )

        original_count = len(messages)

        if strategy == "truncate_middle":
            messages = self._truncate_middle(messages)
        elif strategy == "summarize_old":
            messages = self._summarize_old(messages)
        elif strategy == "smart":
            messages = self._smart_compress(messages)
        else:
            messages = self._truncate_middle(messages)

        compressed_tokens = estimate_tokens_messages(messages)

        return CompressionResult(
            original_tokens=original_tokens,
            compressed_tokens=compressed_tokens,
            compression_ratio=compressed_tokens / max(1, original_tokens),
            messages=messages,
            dropped_count=original_count - len(messages)
        )

    def _truncate_middle(self, messages: list[dict]) -> list[dict]:
        """Truncate middle messages, keep system + recent."""
        if not messages:
            return []

        # Separate system and non-system
        system_msgs = [m for m in messages if m.get("role") == "system"]
        other_msgs = [m for m in messages if m.get("role") != "system"]

        # Keep system
        result = system_msgs[:]

        # Calculate budget for recent messages
        system_tokens = estimate_tokens_messages(system_msgs)
        budget = self.max_tokens - system_tokens

        # Add recent messages until budget
        recent_added = 0
        for msg in reversed(other_msgs):
            msg_tokens = estimate_tokens_messages([msg])
            if budget >= msg_tokens:
                result.insert(len(system_msgs), msg)
                budget -= msg_tokens
                recent_added += 1
            else:
                break

        return result

    def _summarize_old(self, messages: list[dict]) -> list[dict]:
        """Summarize old messages, keep recent."""
        if not messages:
            return []

        system_msgs = [m for m in messages if m.get("role") == "system"]
        other_msgs = [m for m in messages if m.get("role") != "system"]

        # Keep all recent + system
        recent_count = min(self.preserve_recent, len(other_msgs))
        recent_msgs = other_msgs[-recent_count:]

        # Summarize old messages
        old_msgs = other_msgs[:-recent_count] if recent_count < len(other_msgs) else []

        if old_msgs:
            summary = self._create_summary(old_msgs)
            summary_msg = {
                "role": "system",
                "content": f"[Previous context summarized: {summary}]"
            }
            return system_msgs + [summary_msg] + recent_msgs

        return system_msgs + recent_msgs

    def _smart_compress(self, messages: list[dict]) -> list[dict]:
        """Smart compression: truncate middle, summarize oldest."""
        if not messages:
            return []

        system_msgs = [m for m in messages if m.get("role") == "system"]
        other_msgs = [m for m in messages if m.get("role") != "system"]

        total_tokens = estimate_tokens_messages(messages)

        # If only slightly over budget, truncate middle
        if total_tokens < self.max_tokens * 1.2:
            return self._truncate_middle(messages)

        # Otherwise, truncate middle + summarize oldest
        result = system_msgs[:]

        # Budget for non-system
        system_tokens = estimate_tokens_messages(system_msgs)
        budget = self.max_tokens - system_tokens

        # Split: recent + middle + old
        mid_count = max(0, len(other_msgs) - self.preserve_recent - 5)
        old_msgs = other_msgs[:mid_count] if mid_count > 0 else []
        recent_msgs = other_msgs[-self.preserve_recent:]

        # Summarize old
        if old_msgs:
            summary = self._create_summary(old_msgs)
            summary_tokens = estimate_tokens(f"[Previous context: {summary}]") + 4
            if summary_tokens < budget:
                result.append({
                    "role": "system",
                    "content": f"[Earlier context summarized: {summary}]"
                })
                budget -= summary_tokens

        # Add recent
        for msg in reversed(recent_msgs):
            msg_tokens = estimate_tokens_messages([msg])
            if budget >= msg_tokens:
                result.insert(len(system_msgs), msg)
                budget -= msg_tokens
            else:
                break

        return result

    def _create_summary(self, messages: list[dict]) -> str:
        """Create a summary of old messages."""
        if not messages:
            return ""

        topics = []
        actions = []

        for msg in messages:
            content = msg.get("content", "")[:200]  # First 200 chars

            # Extract simple patterns
            if "write" in content.lower() or "create" in content.lower():
                actions.append(content.split("\n")[0][:50])
            elif "?" in content:
                topics.append("Q&A conversation")

        summary_parts = []

        if topics:
            summary_parts.append(f"Topics: {', '.join(set(topics))}")
        if actions:
            summary_parts.append(f"Actions: {', '.join(actions[:3])}")
        if not summary_parts:
            summary_parts.append(f"{len(messages)} messages about {estimate_tokens_messages(messages)} tokens of discussion")

        return "; ".join(summary_parts)

# ═══════════════════════════════════════════════════════════════════
# SLIDING WINDOW CONTEXT
# ═══════════════════════════════════════════════════════════════════

class SlidingWindowContext:
    """
    Sliding window context manager.
    Maintains rolling window of recent messages.
    """

    def __init__(self, window_size: int = 20, max_tokens: int = 60000):
        self.window_size = window_size
        self.max_tokens = max_tokens
        self.messages: list[dict] = []
        self.metadata: dict = {}

    def add(self, message: dict):
        """Add a message to the window."""
        self.messages.append(message)
        self._trim()

    def _trim(self):
        """Trim to window size and token budget."""
        # First trim by count
        while len(self.messages) > self.window_size:
            self.messages.pop(0)

        # Then trim by tokens
        while estimate_tokens_messages(self.messages) > self.max_tokens and len(self.messages) > 1:
            self.messages.pop(0)

    def get_messages(self) -> list[dict]:
        """Get current messages."""
        return self.messages.copy()

    def clear(self):
        """Clear all messages."""
        self.messages.clear()
        self.metadata.clear()

    def set_metadata(self, key: str, value: Any):
        """Set session metadata."""
        self.metadata[key] = value

    def get_metadata(self, key: str) -> Optional[Any]:
        """Get session metadata."""
        return self.metadata.get(key)

# ═══════════════════════════════════════════════════════════════════
# CONTEXT BUFFER - For Streaming
# ═══════════════════════════════════════════════════════════════════

class ContextBuffer:
    """
    Buffer for accumulating streaming context.
    Tracks partial messages and tool results.
    """

    def __init__(self):
        self.current_message: str = ""
        self.tool_calls: list[dict] = []
        self.tool_results: list[dict] = []
        self.total_tokens: int = 0

    def add_text(self, text: str):
        """Add text to current message."""
        self.current_message += text
        self.total_tokens = estimate_tokens(self.current_message)

    def add_tool_call(self, tool_call: dict):
        """Add a tool call."""
        self.tool_calls.append(tool_call)

    def add_tool_result(self, result: dict):
        """Add a tool result."""
        self.tool_results.append(result)

    def is_complete(self) -> bool:
        """Check if message is complete."""
        # Complete if no pending tool calls
        return len(self.tool_calls) == 0

    def finalize(self) -> dict:
        """Finalize the current message."""
        message = {
            "content": self.current_message,
            "tool_calls": self.tool_calls.copy(),
            "tool_results": self.tool_results.copy(),
            "tokens": self.total_tokens
        }

        self.clear()
        return message

    def clear(self):
        """Clear buffer."""
        self.current_message = ""
        self.tool_calls.clear()
        self.tool_results.clear()
        self.total_tokens = 0

    def get_partial(self) -> str:
        """Get partial content for display."""
        return self.current_message[-500:] if len(self.current_message) > 500 else self.current_message