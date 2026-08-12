"""
Editing Checkpoint System - Save/Restore/Revert for File Operations
Built for: Safe file editing with full history and recovery

Features:
1. Checkpoint creation before every edit
2. Atomic writes with rollback on failure
3. Full edit history with diff tracking
4. Branch-based checkpoints (experimental features)
5. Automatic cleanup of old checkpoints
6. Storage optimization (compression, dedup)
"""
import os
import json
import time
import hashlib
import shutil
import difflib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Callable, Any
from datetime import datetime, timedelta
from enum import Enum
import gzip
import asyncio

# ═══════════════════════════════════════════════════════════════════
# CHECKPOINT STORAGE
# ═══════════════════════════════════════════════════════════════════

CHECKPOINT_DIR = Path.home() / ".jarvis" / "code_agent" / "checkpoints"
CHECKPOINT_DIR.mkdir(parents=True, exist_ok=True)

@dataclass
class EditCheckpoint:
    """A single checkpoint of file state."""
    id: str
    file_path: str
    content: str
    content_hash: str
    created_at: float
    edit_type: str  # "create", "modify", "delete"
    parent_id: Optional[str] = None
    metadata: dict = field(default_factory=dict)
    compressed: bool = False
    size_bytes: int = 0

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "file_path": self.file_path,
            "content": self.content if not self.compressed else "",
            "content_hash": self.content_hash,
            "created_at": self.created_at,
            "edit_type": self.edit_type,
            "parent_id": self.parent_id,
            "metadata": self.metadata,
            "compressed": self.compressed,
            "size_bytes": self.size_bytes
        }

class CheckpointManager:
    """
    Manages checkpoints for all file operations.
    Provides save/restore/revert functionality.
    """

    def __init__(self, max_checkpoints: int = 1000, max_age_days: int = 7):
        self.max_checkpoints = max_checkpoints
        self.max_age_days = max_age_days
        self._cache: dict[str, EditCheckpoint] = {}
        self._file_index: dict[str, list[str]] = {}  # file_path -> checkpoint_ids
        self._load_index()

    def _load_index(self):
        """Load checkpoint index from disk."""
        index_file = CHECKPOINT_DIR / "index.json"
        if index_file.exists():
            try:
                data = json.loads(index_file.read_text())
                self._file_index = data.get("file_index", {})
            except:
                self._file_index = {}

    def _save_index(self):
        """Save checkpoint index to disk."""
        index_file = CHECKPOINT_DIR / "index.json"
        index_file.write_text(json.dumps({
            "file_index": self._file_index,
            "updated_at": time.time()
        }))

    def _make_id(self, file_path: str) -> str:
        """Generate unique checkpoint ID."""
        return f"cp_{hashlib.md5(f'{file_path}{time.time()}'.encode()).hexdigest()[:12]}"

    def _make_hash(self, content: str) -> str:
        """Generate content hash."""
        return hashlib.sha256(content.encode()).hexdigest()[:16]

    def save_checkpoint(
        self,
        file_path: str,
        content: str,
        edit_type: str = "modify",
        metadata: dict = None
    ) -> str:
        """
        Save a checkpoint before editing.
        Returns checkpoint ID.
        """
        # Get parent checkpoint (most recent for this file)
        parent_id = None
        if file_path in self._file_index:
            parent_id = self._file_index[file_path][-1]

        # Create checkpoint
        checkpoint_id = self._make_id(file_path)
        content_hash = self._make_hash(content)

        checkpoint = EditCheckpoint(
            id=checkpoint_id,
            file_path=file_path,
            content=content,
            content_hash=content_hash,
            created_at=time.time(),
            edit_type=edit_type,
            parent_id=parent_id,
            metadata=metadata or {},
            size_bytes=len(content.encode())
        )

        # Compress if large
        if len(content) > 10000:
            checkpoint.content = self._compress(content)
            checkpoint.compressed = True

        # Save to disk
        checkpoint_file = CHECKPOINT_DIR / f"{checkpoint_id}.json"
        checkpoint_file.write_text(json.dumps(checkpoint.to_dict()))

        # Update index
        if file_path not in self._file_index:
            self._file_index[file_path] = []
        self._file_index[file_path].append(checkpoint_id)

        # Cache in memory
        self._cache[checkpoint_id] = checkpoint

        # Cleanup old checkpoints
        self._cleanup_old()

        # Save index
        self._save_index()

        return checkpoint_id

    def get_checkpoint(self, checkpoint_id: str) -> Optional[EditCheckpoint]:
        """Get a checkpoint by ID."""
        # Check cache first
        if checkpoint_id in self._cache:
            return self._cache[checkpoint_id]

        # Load from disk
        checkpoint_file = CHECKPOINT_DIR / f"{checkpoint_id}.json"
        if not checkpoint_file.exists():
            return None

        try:
            data = json.loads(checkpoint_file.read_text())
            checkpoint = EditCheckpoint(**data)

            # Decompress if needed
            if checkpoint.compressed and checkpoint.content:
                checkpoint.content = self._decompress(checkpoint.content)
                checkpoint.compressed = False

            self._cache[checkpoint_id] = checkpoint
            return checkpoint
        except:
            return None

    def get_latest(self, file_path: str) -> Optional[EditCheckpoint]:
        """Get the most recent checkpoint for a file."""
        if file_path not in self._file_index or not self._file_index[file_path]:
            return None
        return self.get_checkpoint(self._file_index[file_path][-1])

    def restore_checkpoint(self, checkpoint_id: str, target_path: str = None) -> bool:
        """Restore a checkpoint to a file."""
        checkpoint = self.get_checkpoint(checkpoint_id)
        if not checkpoint:
            return False

        target = target_path or checkpoint.file_path

        # Ensure directory exists
        Path(target).parent.mkdir(parents=True, exist_ok=True)

        # Write content
        Path(target).write_text(checkpoint.content)
        return True

    def revert_to_parent(self, checkpoint_id: str) -> bool:
        """Revert to the parent of a checkpoint."""
        checkpoint = self.get_checkpoint(checkpoint_id)
        if not checkpoint or not checkpoint.parent_id:
            return False

        return self.restore_checkpoint(checkpoint.parent_id)

    def get_history(self, file_path: str, limit: int = 10) -> list[EditCheckpoint]:
        """Get edit history for a file."""
        if file_path not in self._file_index:
            return []

        checkpoints = []
        for cp_id in self._file_index[file_path][-limit:]:
            cp = self.get_checkpoint(cp_id)
            if cp:
                checkpoints.append(cp)

        return checkpoints

    def get_diff(self, checkpoint_id1: str, checkpoint_id2: str) -> str:
        """Get unified diff between two checkpoints."""
        cp1 = self.get_checkpoint(checkpoint_id1)
        cp2 = self.get_checkpoint(checkpoint_id2)

        if not cp1 or not cp2:
            return ""

        lines1 = cp1.content.splitlines(keepends=True)
        lines2 = cp2.content.splitlines(keepends=True)

        return "".join(difflib.unified_diff(
            lines1, lines2,
            fromfile=f"checkpoint:{checkpoint_id1}",
            tofile=f"checkpoint:{checkpoint_id2}"
        ))

    def _cleanup_old(self):
        """Clean up old checkpoints beyond max_age or max_count."""
        now = time.time()
        max_age_seconds = self.max_age_days * 86400

        for file_path, cp_ids in list(self._file_index.items()):
            # Remove old checkpoints
            valid_ids = []
            for cp_id in cp_ids:
                cp = self.get_checkpoint(cp_id)
                if cp and (now - cp.created_at) < max_age_seconds:
                    valid_ids.append(cp_id)
                else:
                    # Delete checkpoint file
                    cp_file = CHECKPOINT_DIR / f"{cp_id}.json"
                    cp_file.unlink(missing_ok=True)
                    if cp_id in self._cache:
                        del self._cache[cp_id]

            # Keep only last max_checkpoints
            self._file_index[file_path] = valid_ids[-self.max_checkpoints:]

            # Remove empty entries
            if not self._file_index[file_path]:
                del self._file_index[file_path]

    def _compress(self, content: str) -> str:
        """Compress content using gzip."""
        compressed = gzip.compress(content.encode())
        return compressed.hex()

    def _decompress(self, content: str) -> str:
        """Decompress content."""
        try:
            compressed = bytes.fromhex(content)
            return gzip.decompress(compressed).decode()
        except:
            return content

    def create_branch(self, checkpoint_id: str, branch_name: str) -> str:
        """Create a branch from a checkpoint (for experimental changes)."""
        checkpoint = self.get_checkpoint(checkpoint_id)
        if not checkpoint:
            return None

        # Create new checkpoint on branch
        new_id = self._make_id(f"{checkpoint.file_path}:{branch_name}")
        new_checkpoint = EditCheckpoint(
            id=new_id,
            file_path=checkpoint.file_path,
            content=checkpoint.content,
            content_hash=checkpoint.content_hash,
            created_at=time.time(),
            edit_type="branch",
            parent_id=checkpoint_id,
            metadata={"branch": branch_name}
        )

        # Save
        checkpoint_file = CHECKPOINT_DIR / f"{new_id}.json"
        checkpoint_file.write_text(json.dumps(new_checkpoint.to_dict()))

        # Update index
        if checkpoint.file_path not in self._file_index:
            self._file_index[checkpoint.file_path] = []
        self._file_index[checkpoint.file_path].append(new_id)
        self._save_index()

        return new_id

# Global checkpoint manager
checkpoint_manager = CheckpointManager()

# ═══════════════════════════════════════════════════════════════════
# ATOMIC EDITOR - Safe File Editing with Rollback
# ═══════════════════════════════════════════════════════════════════

class AtomicEditor:
    """
    Atomic file editor with automatic checkpointing and rollback.
    All edits are wrapped in checkpoints for safe recovery.
    """

    def __init__(self, checkpoint_mgr: CheckpointManager = None):
        self.checkpoint_mgr = checkpoint_mgr or checkpoint_manager

    def edit_file(
        self,
        file_path: str,
        old_content: str,
        new_content: str,
        backup: bool = True
    ) -> tuple[bool, str]:
        """
        Edit a file with automatic checkpointing.
        Returns (success, message_or_error).
        """
        try:
            path = Path(file_path)

            # Verify current content matches old_content
            if path.exists():
                current = path.read_text()
                if current != old_content:
                    return False, "Content mismatch - file may have been modified"

            # Save checkpoint before edit
            checkpoint_id = self.checkpoint_mgr.save_checkpoint(
                file_path=file_path,
                content=old_content,
                edit_type="modify",
                metadata={"operation": "edit_file"}
            )

            # Perform atomic write
            temp_path = path.parent / f".{path.name}.tmp"
            temp_path.write_text(new_content)

            # Verify write
            verified = temp_path.read_text()
            if verified != new_content:
                temp_path.unlink()
                return False, "Write verification failed"

            # Atomic rename
            temp_path.replace(path)

            return True, checkpoint_id

        except Exception as e:
            return False, str(e)

    def create_file(
        self,
        file_path: str,
        content: str = ""
    ) -> tuple[bool, str]:
        """Create a new file with checkpointing."""
        try:
            path = Path(file_path)

            if path.exists():
                return False, "File already exists"

            # Save checkpoint
            checkpoint_id = self.checkpoint_mgr.save_checkpoint(
                file_path=file_path,
                content="",
                edit_type="create",
                metadata={"operation": "create_file"}
            )

            # Create file
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)

            return True, checkpoint_id

        except Exception as e:
            return False, str(e)

    def delete_file(self, file_path: str) -> tuple[bool, str]:
        """Delete a file with checkpointing."""
        try:
            path = Path(file_path)

            if not path.exists():
                return False, "File does not exist"

            # Save checkpoint with current content
            content = path.read_text()
            checkpoint_id = self.checkpoint_mgr.save_checkpoint(
                file_path=file_path,
                content=content,
                edit_type="delete",
                metadata={"operation": "delete_file"}
            )

            # Delete file
            path.unlink()

            return True, checkpoint_id

        except Exception as e:
            return False, str(e)

    def restore(self, checkpoint_id: str) -> tuple[bool, str]:
        """Restore from a checkpoint."""
        try:
            success = self.checkpoint_mgr.restore_checkpoint(checkpoint_id)
            if success:
                return True, checkpoint_id
            return False, "Checkpoint not found"
        except Exception as e:
            return False, str(e)

    def revert_last(self, file_path: str) -> tuple[bool, str]:
        """Revert the last edit to a file."""
        latest = self.checkpoint_mgr.get_latest(file_path)
        if not latest:
            return False, "No checkpoints found"

        if latest.parent_id:
            return self.restore(latest.parent_id)
        return False, "No parent checkpoint to revert to"

# Global atomic editor
atomic_editor = AtomicEditor()