"""
Cleanup and Resource Management System
Built for: 24GB MacBook Air - minimal resource footprint

Features:
1. Automatic cleanup of temporary files
2. Memory management (LRU cache eviction)
3. Session cleanup after completion
4. Disk space monitoring
5. Connection pool cleanup
6. Checkpoint TTL management
7. Log rotation
8. Graceful shutdown
"""
import os
import sys
import time
import json
import shutil
import asyncio
import atexit
import weakref
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional, Callable, Any
from datetime import datetime, timedelta
from collections import OrderedDict
import psutil
import logging

# ═══════════════════════════════════════════════════════════════════
# RESOURCE TRACKER
# ═══════════════════════════════════════════════════════════════════

@dataclass
class ResourceUsage:
    """Current resource usage snapshot."""
    timestamp: float
    memory_mb: float
    disk_mb: float
    cpu_percent: float
    open_files: int
    threads: int

class ResourceTracker:
    """
    Tracks system resource usage.
    Prevents overconsumption on constrained hardware.
    """

    def __init__(self, max_memory_mb: int = 2000, max_disk_mb: int = 5000):
        self.max_memory_mb = max_memory_mb
        self.max_disk_mb = max_disk_mb
        self.peak_memory_mb: float = 0
        self.peak_disk_mb: float = 0
        self.snapshots: list[ResourceUsage] = []
        self.max_snapshots = 100

    def snapshot(self) -> ResourceUsage:
        """Take a resource usage snapshot."""
        process = psutil.Process()

        memory_info = process.memory_info()
        memory_mb = memory_info.rss / (1024 * 1024)

        # Get disk usage for workspace
        workspace = Path.home() / ".jarvis" / "code_agent"
        disk_usage = 0
        if workspace.exists():
            for f in workspace.rglob("*"):
                if f.is_file():
                    disk_usage += f.stat().st_size

        disk_mb = disk_usage / (1024 * 1024)

        usage = ResourceUsage(
            timestamp=time.time(),
            memory_mb=memory_mb,
            disk_mb=disk_mb,
            cpu_percent=process.cpu_percent(),
            open_files=len(process.open_files()),
            threads=process.num_threads()
        )

        # Update peaks
        self.peak_memory_mb = max(self.peak_memory_mb, memory_mb)
        self.peak_disk_mb = max(self.peak_disk_mb, disk_mb)

        # Record snapshot
        self.snapshots.append(usage)
        if len(self.snapshots) > self.max_snapshots:
            self.snapshots = self.snapshots[-self.max_snapshots:]

        return usage

    def check_resources(self) -> tuple[bool, str]:
        """
        Check if resources are within limits.
        Returns (ok, warning_message).
        """
        usage = self.snapshot()

        warnings = []

        if usage.memory_mb > self.max_memory_mb:
            warnings.append(f"Memory ({usage.memory_mb:.0f}MB) exceeds limit ({self.max_memory_mb}MB)")

        if usage.disk_mb > self.max_disk_mb:
            warnings.append(f"Disk ({usage.disk_mb:.0f}MB) exceeds limit ({self.max_disk_mb}MB)")

        if warnings:
            return False, "; ".join(warnings)

        return True, ""

    def get_stats(self) -> dict:
        """Get resource statistics."""
        if not self.snapshots:
            self.snapshot()

        latest = self.snapshots[-1]
        return {
            "current_memory_mb": latest.memory_mb,
            "peak_memory_mb": self.peak_memory_mb,
            "current_disk_mb": latest.disk_mb,
            "peak_disk_mb": self.peak_disk_mb,
            "cpu_percent": latest.cpu_percent,
            "open_files": latest.open_files,
            "threads": latest.threads
        }

# Global resource tracker
_resource_tracker = ResourceTracker()

# ═══════════════════════════════════════════════════════════════════
# CLEANUP MANAGER
# ═══════════════════════════════════════════════════════════════════

@dataclass
class CleanupRule:
    """A cleanup rule for a resource type."""
    name: str
    target_dir: Optional[Path]
    pattern: str  # glob pattern
    max_age_hours: int
    max_count: int
    enabled: bool = True

class CleanupManager:
    """
    Manages cleanup of temporary and old resources.
    Rules-based with automatic scheduling.
    """

    def __init__(self):
        self.rules: list[CleanupRule] = []
        self.last_cleanup: dict[str, float] = {}
        self._cleanup_interval = 3600  # 1 hour between cleanups

        # Register default rules
        self._register_default_rules()

    def _register_default_rules(self):
        """Register default cleanup rules."""
        agent_dir = Path.home() / ".jarvis" / "code_agent"

        # Temp files
        self.add_rule(CleanupRule(
            name="temp_files",
            target_dir=agent_dir / "temp",
            pattern="*.tmp",
            max_age_hours=1,
            max_count=0
        ))

        # Old checkpoints (keep last 7 days)
        self.add_rule(CleanupRule(
            name="checkpoints",
            target_dir=agent_dir / "checkpoints",
            pattern="*.json",
            max_age_hours=168,  # 7 days
            max_count=100
        ))

        # Session files (keep last 30 days)
        self.add_rule(CleanupRule(
            name="sessions",
            target_dir=agent_dir / "sessions",
            pattern="*.json",
            max_age_hours=720,  # 30 days
            max_count=50
        ))

        # Memory files (keep last 14 days)
        self.add_rule(CleanupRule(
            name="memory",
            target_dir=agent_dir / "memory",
            pattern="*.json",
            max_age_hours=336,  # 14 days
            max_count=20
        ))

        # Log files
        self.add_rule(CleanupRule(
            name="logs",
            target_dir=agent_dir / "logs",
            pattern="*.log",
            max_age_hours=72,  # 3 days
            max_count=5
        ))

        # Python cache
        self.add_rule(CleanupRule(
            name="pycache",
            target_dir=agent_dir,
            pattern="**/__pycache__",
            max_age_hours=24,
            max_count=0
        ))

    def add_rule(self, rule: CleanupRule):
        """Add a cleanup rule."""
        self.rules.append(rule)

    async def cleanup(self, rule_name: str = None) -> dict:
        """
        Run cleanup based on rules.
        Returns cleanup statistics.
        """
        stats = {"files_removed": 0, "bytes_freed": 0, "errors": []}

        rules_to_run = [r for r in self.rules if r.enabled and (rule_name is None or r.name == rule_name)]

        for rule in rules_to_run:
            try:
                rule_stats = await self._cleanup_rule(rule)
                stats["files_removed"] += rule_stats["files_removed"]
                stats["bytes_freed"] += rule_stats["bytes_freed"]
            except Exception as e:
                stats["errors"].append(f"{rule.name}: {str(e)}")

        self.last_cleanup["all"] = time.time()

        return stats

    async def _cleanup_rule(self, rule: CleanupRule) -> dict:
        """Clean up a specific rule."""
        stats = {"files_removed": 0, "bytes_freed": 0}

        if not rule.target_dir or not rule.target_dir.exists():
            return stats

        now = time.time()
        max_age_seconds = rule.max_age_hours * 3600

        # Find matching files
        files = []
        for f in rule.target_dir.rglob(rule.pattern):
            if f.is_file():
                age = now - f.stat().st_mtime
                files.append((f, age))

        # Sort by age
        files.sort(key=lambda x: x[1], reverse=True)

        # Remove excess
        if rule.max_count > 0 and len(files) > rule.max_count:
            for f, age in files[rule.max_count:]:
                try:
                    size = f.stat().st_size
                    f.unlink()
                    stats["files_removed"] += 1
                    stats["bytes_freed"] += size
                except:
                    pass

        # Remove old
        for f, age in files:
            if age > max_age_seconds:
                try:
                    size = f.stat().st_size
                    f.unlink()
                    stats["files_removed"] += 1
                    stats["bytes_freed"] += size
                except:
                    pass

        return stats

    async def auto_cleanup(self, interval_seconds: int = 3600):
        """Run cleanup automatically at interval."""
        while True:
            await asyncio.sleep(interval_seconds)

            # Check resources first
            ok, warning = _resource_tracker.check_resources()
            if not ok:
                logging.warning(f"Running cleanup due to resource pressure: {warning}")
                await self.cleanup()
            else:
                # Run selective cleanup
                await self.cleanup("temp_files")

# Global cleanup manager
_cleanup_manager = CleanupManager()

# ═══════════════════════════════════════════════════════════════════
# MEMORY MANAGER - LRU Cache with Auto-Eviction
# ═══════════════════════════════════════════════════════════════════

class MemoryManager:
    """
    LRU memory manager with automatic eviction.
    Keeps frequently accessed items, evicts least recent.
    """

    def __init__(self, max_size_mb: int = 500, max_items: int = 1000):
        self.max_size_mb = max_size_mb
        self.max_items = max_items
        self._cache: OrderedDict[str, tuple[Any, int]] = OrderedDict()  # key -> (value, size_bytes)
        self._current_size_mb: float = 0
        self._access_counts: dict[str, int] = {}

    def get(self, key: str) -> Optional[Any]:
        """Get item from cache."""
        if key in self._cache:
            # Move to end (most recent)
            self._cache.move_to_end(key)
            self._access_counts[key] = self._access_counts.get(key, 0) + 1
            return self._cache[key][0]
        return None

    def set(self, key: str, value: Any, size_bytes: int = None):
        """Set item in cache with size tracking."""
        # Estimate size if not provided
        if size_bytes is None:
            size_bytes = len(str(value).encode())

        size_mb = size_bytes / (1024 * 1024)

        # Evict if necessary
        while (
            self._current_size_mb + size_mb > self.max_size_mb or
            len(self._cache) >= self.max_items
        ):
            if not self._cache:
                break
            self._evict_lru()

        # Add item
        self._cache[key] = (value, size_bytes)
        self._cache.move_to_end(key)
        self._current_size_mb += size_mb
        self._access_counts[key] = 0

    def _evict_lru(self):
        """Evict least recently used item."""
        if not self._cache:
            return

        # Get LRU item (first item)
        key = next(iter(self._cache))
        value, size_bytes = self._cache[key]

        del self._cache[key]
        self._current_size_mb -= size_bytes / (1024 * 1024)
        del self._access_counts[key]

    def clear(self):
        """Clear all cache."""
        self._cache.clear()
        self._current_size_mb = 0
        self._access_counts.clear()

    def get_stats(self) -> dict:
        """Get cache statistics."""
        total_accesses = sum(self._access_counts.values())
        return {
            "items": len(self._cache),
            "size_mb": self._current_size_mb,
            "max_size_mb": self.max_size_mb,
            "total_accesses": total_accesses,
            "hit_rate": total_accesses / max(1, len(self._cache))
        }

# Global memory manager
_memory_manager = MemoryManager()

# ═══════════════════════════════════════════════════════════════════
# GRACEFUL SHUTDOWN
# ═══════════════════════════════════════════════════════════════════

class ShutdownManager:
    """
    Manages graceful shutdown of all resources.
    Ensures clean exit with resource cleanup.
    """

    def __init__(self):
        self._shutdown_started = False
        self._shutdown_callbacks: list[Callable] = []
        self._cleanup_timeout = 30  # seconds

    def register_callback(self, callback: Callable):
        """Register a shutdown callback."""
        self._shutdown_callbacks.append(callback)

    async def shutdown(self, signum=None):
        """Perform graceful shutdown."""
        if self._shutdown_started:
            return

        self._shutdown_started = True
        logging.info(f"Shutdown started (signal: {signum})")

        # Run cleanup callbacks
        for callback in self._shutdown_callbacks:
            try:
                if asyncio.iscoroutinefunction(callback):
                    await asyncio.wait_for(callback(), timeout=self._cleanup_timeout)
                else:
                    callback()
            except Exception as e:
                logging.error(f"Shutdown callback error: {e}")

        # Final cleanup
        try:
            await self.cleanup_all()
        except Exception as e:
            logging.error(f"Final cleanup error: {e}")

        logging.info("Shutdown complete")

    async def cleanup_all(self):
        """Clean up all resources."""
        # Clean temp files
        await _cleanup_manager.cleanup()

        # Clear memory cache
        _memory_manager.clear()

        # Close connection pools
        from .latency import _connection_pool
        await _connection_pool.close_all()

# Global shutdown manager
_shutdown_manager = ShutdownManager()

# Register shutdown handlers
def setup_shutdown_handlers():
    """
    Register the process's SIGTERM/SIGINT/atexit shutdown handlers.

    Call this explicitly and exactly once, from the main thread, early in the
    real entry point (main.py) — it used to fire as an import-time side effect
    of agents/__init__.py's barrel import, which meant graceful shutdown only
    existed by accident, and only in processes where something happened to
    import the agents package (main.py itself never did). Idempotent.
    """
    import threading
    import signal

    def signal_handler(signum, frame):
        asyncio.create_task(_shutdown_manager.shutdown(signum))

    # FastAPI/Uvicorn can import the agent stack from a background thread.
    # Python only allows process signal registration from the main thread, so
    # we skip that part when called elsewhere.
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, signal_handler)
        signal.signal(signal.SIGINT, signal_handler)
    else:
        logging.debug("Skipping signal handler registration outside main thread")

    # Register atexit – only schedule if a loop is running
    def _atexit_shutdown():
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(_shutdown_manager.shutdown())
        except RuntimeError:
            pass  # no running loop at interpreter exit — nothing to clean up

    atexit.register(_atexit_shutdown)

# ═══════════════════════════════════════════════════════════════════
# LOG ROTATION
# ═══════════════════════════════════════════════════════════════════

class LogRotation:
    """
    Manages log file rotation.
    Keeps logs small and manageable.
    """

    def __init__(
        self,
        log_dir: Path = None,
        max_size_mb: float = 10,
        max_files: int = 5
    ):
        self.log_dir = log_dir or (Path.home() / ".jarvis" / "code_agent" / "logs")
        self.max_size_mb = max_size_mb
        self.max_files = max_files
        self.log_dir.mkdir(parents=True, exist_ok=True)

    def rotate_if_needed(self, log_name: str = "agent.log"):
        """Rotate log file if it exceeds max size."""
        log_file = self.log_dir / log_name

        if not log_file.exists():
            return

        size_mb = log_file.stat().st_size / (1024 * 1024)

        if size_mb > self.max_size_mb:
            self._rotate(log_file)

    def _rotate(self, log_file: Path):
        """Perform log rotation."""
        # Remove oldest if at max files
        oldest = self.log_dir / f"{log_file.stem}.{self.max_files}{log_file.suffix}"
        if oldest.exists():
            oldest.unlink()

        # Shift others
        for i in range(self.max_files - 1, 0, -1):
            current = self.log_dir / f"{log_file.stem}.{i}{log_file.suffix}"
            if current.exists():
                next_file = self.log_dir / f"{log_file.stem}.{i+1}{log_file.suffix}"
                current.rename(next_file)

        # Rename current to .1
        first = self.log_dir / f"{log_file.stem}.1{log_file.suffix}"
        log_file.rename(first)

# Global log rotation
_log_rotation = LogRotation()
