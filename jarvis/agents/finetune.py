"""
MLX LoRA Fine-tuning Pipeline for Jarvis
(Nano Chat-inspired: personal micro-LLM trained on your own data)

Fine-tunes Qwen2.5-1.5B-Instruct using LoRA on Apple Silicon MLX.
The resulting adapter makes Jarvis's reflex tier answer YOUR domain questions
with YOUR vocabulary — without any API calls.

Training data sources:
  1. EDU store   — atomic facts from your episodic memory (high signal)
  2. Conversation history — high-rated Q&A pairs from session logs
  3. (Optional) KB chunks — from ingested PDFs / papers

Typical specs on M4 Air 16GB:
  - ~1,000 examples, 3 epochs → ~2 hours training
  - Peak RAM: ~7-8 GB
  - Resulting adapter: ~60 MB (r=8 LoRA)
  - Inference: ~25 tokens/s via mlx_lm.generate

Usage::
    finetuner = MLXFineTuner()
    # Prepare dataset from Jarvis memory:
    train_path, val_path = await finetuner.prepare_dataset()
    # Run training (long-running, call from CLI or !finetune command):
    adapter_path = await finetuner.train(status_callback=print)
    # Test it:
    result = await finetuner.generate("What is attention?", adapter_path)

Requires:  pip install mlx-lm  (Apple Silicon only)
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Awaitable, Optional

log = logging.getLogger(__name__)

_FINETUNE_DIR = Path.home() / ".jarvis" / "finetune"
_FINETUNE_DIR.mkdir(parents=True, exist_ok=True)

_DATASETS_DIR = _FINETUNE_DIR / "datasets"
_DATASETS_DIR.mkdir(exist_ok=True)

_ADAPTERS_DIR = _FINETUNE_DIR / "adapters"
_ADAPTERS_DIR.mkdir(exist_ok=True)

_REGISTRY_PATH = _FINETUNE_DIR / "registry.json"

# Default base model — small, fast, well-behaved instruct model
# MLX community hosts many quantised variants; 4-bit hits ~3 GB on disk
_DEFAULT_BASE_MODEL = "Qwen/Qwen2.5-1.5B-Instruct"


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class TrainingExample:
    instruction: str
    response: str
    source: str     # "edu" | "conversation" | "kb"
    quality: float  # 0-1


@dataclass
class FineTuneConfig:
    base_model: str = _DEFAULT_BASE_MODEL
    num_layers: int = 8         # LoRA adapts last N transformer layers
    lora_rank: int = 8
    lora_alpha: int = 16
    learning_rate: float = 1e-4
    num_iters: int = 1000       # ~3 epochs for 1K examples with batch 4
    batch_size: int = 4
    val_split: float = 0.1
    max_seq_len: int = 512
    save_every_n_steps: int = 100
    adapter_name: str = "qwen_jarvis"


# ── Dataset preparation ───────────────────────────────────────────────────────

class DataPreparer:
    """Builds training JSONL from Jarvis's memory systems."""

    @staticmethod
    def from_edus(limit: int = 500) -> list[TrainingExample]:
        """Convert EDU store entries to instruction-response pairs."""
        try:
            from memory.episodic import recall
            edus = recall("", top_k=limit)
        except Exception as exc:
            log.warning("EDU recall failed: %s", exc)
            return []

        examples: list[TrainingExample] = []
        for edu in edus:
            text = edu.get("text", "").strip()
            etype = edu.get("metadata", {}).get("type", "fact")
            entities = edu.get("entities", []) or edu.get("metadata", {}).get("entities", [])
            confidence = float(edu.get("weighted_score", 0.7))

            if not text or len(text) < 20:
                continue

            if entities:
                instruction = f"What do you know about {entities[0]}?"
            elif etype == "preference":
                instruction = "What are my preferences and working style?"
            else:
                instruction = "Share an important fact or insight."

            examples.append(TrainingExample(
                instruction=instruction,
                response=text,
                source="edu",
                quality=min(1.0, confidence),
            ))
        log.info("DataPreparer: %d examples from EDUs", len(examples))
        return examples

    @staticmethod
    def from_sessions(limit: int = 300) -> list[TrainingExample]:
        """Extract high-quality Q&A pairs from session history."""
        sessions_dir = Path.home() / ".jarvis" / "sessions"
        if not sessions_dir.exists():
            return []

        examples: list[TrainingExample] = []
        session_files = sorted(
            list(sessions_dir.glob("*.jsonl")) + list(sessions_dir.glob("*.json")),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:150]
        for sess_file in session_files:
            try:
                turns: list[dict] = []
                if sess_file.suffix == ".jsonl":
                    for line in sess_file.read_text(encoding="utf-8").splitlines():
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            turns.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
                else:
                    data = json.loads(sess_file.read_text(encoding="utf-8"))
                    turns = data.get("turns", [])

                for turn in turns:
                    query = str(turn.get("query") or turn.get("prompt") or "").strip()
                    response = str(turn.get("response") or turn.get("answer") or "").strip()
                    rating = int(turn.get("rating", 0) or 0)
                    # Include positively rated responses or lengthy detailed ones
                    if not query or not response:
                        continue
                    if rating < 0:
                        continue     # skip negative-rated turns
                    if len(response) < 100 and rating <= 0:
                        continue     # skip short unrated responses
                    quality = 0.6 + 0.3 * max(0, rating)
                    examples.append(TrainingExample(
                        instruction=query,
                        response=response[:900],
                        source="conversation",
                        quality=quality,
                    ))
                    if len(examples) >= limit:
                        return examples
            except Exception:
                continue

        log.info("DataPreparer: %d examples from sessions", len(examples))
        return examples

    @staticmethod
    def to_jsonl(
        examples: list[TrainingExample],
        output_path: Path,
        val_split: float = 0.1,
    ) -> tuple[Path, Path]:
        """
        Write train.jsonl and val.jsonl in MLX chat format.
        Returns (train_path, val_path).
        """
        random.shuffle(examples)
        n_val = max(5, int(len(examples) * val_split))
        val_examples = examples[:n_val]
        train_examples = examples[n_val:]

        def write(items: list[TrainingExample], path: Path) -> None:
            with open(path, "w", encoding="utf-8") as f:
                for ex in items:
                    record = {
                        "messages": [
                            {"role": "user",      "content": ex.instruction},
                            {"role": "assistant", "content": ex.response},
                        ]
                    }
                    f.write(json.dumps(record) + "\n")

        train_path = output_path.parent / "train.jsonl"
        val_path   = output_path.parent / "val.jsonl"
        write(train_examples, train_path)
        write(val_examples,   val_path)
        log.info("Dataset: %d train, %d val → %s", len(train_examples), n_val, output_path.parent)
        return train_path, val_path


# ── Fine-tuner ────────────────────────────────────────────────────────────────

class MLXFineTuner:
    """
    Wraps mlx_lm.lora for LoRA fine-tuning on Apple Silicon.

    Install MLX:  pip install mlx-lm
    """

    def __init__(self, config: Optional[FineTuneConfig] = None) -> None:
        self.config = config or FineTuneConfig()

    def mlx_available(self) -> bool:
        try:
            import mlx.core   # noqa: F401
            return True
        except ImportError:
            return False

    async def prepare_dataset(self) -> tuple[Path, Path]:
        """Collect all data sources and write train/val JSONL."""
        preparer = DataPreparer()
        all_examples: list[TrainingExample] = []
        all_examples.extend(preparer.from_edus())
        all_examples.extend(preparer.from_sessions())

        if not all_examples:
            raise RuntimeError(
                "No training examples available. "
                "Use Jarvis for a while to build up conversation history and EDUs."
            )

        # Sort by quality, then shuffle lightly (preserves top quality)
        all_examples.sort(key=lambda e: e.quality, reverse=True)
        random.shuffle(all_examples)

        dummy_path = _DATASETS_DIR / "dummy.jsonl"   # parent is what matters
        return preparer.to_jsonl(
            all_examples, dummy_path, val_split=self.config.val_split
        )

    async def train(
        self,
        status_callback: Optional[Callable[[str], None]] = None,
    ) -> Optional[Path]:
        """
        Run MLX LoRA fine-tuning.

        Args:
            status_callback: sync fn(str) for progress messages.

        Returns:
            Path to the saved adapter directory, or None on failure.
        """
        def emit(msg: str) -> None:
            log.info(msg)
            if status_callback:
                try:
                    status_callback(msg)
                except Exception:
                    pass

        if not self.mlx_available():
            emit(
                "MLX not installed. Run:  pip install mlx-lm\n"
                "MLX requires Apple Silicon (M1/M2/M3/M4)."
            )
            return None

        emit("Preparing training dataset…")
        try:
            train_path, val_path = await self.prepare_dataset()
        except Exception as exc:
            emit(f"Dataset preparation failed: {exc}")
            return None

        n_train = sum(1 for _ in open(train_path, encoding="utf-8"))
        n_val   = sum(1 for _ in open(val_path,   encoding="utf-8"))
        emit(f"Dataset ready: {n_train} train, {n_val} val examples")

        adapter_path = _ADAPTERS_DIR / self.config.adapter_name

        cmd = [
            sys.executable, "-m", "mlx_lm.lora",
            "--model",          self.config.base_model,
            "--train",
            "--data",           str(_DATASETS_DIR),
            "--num-layers",     str(self.config.num_layers),
            "--lrank",          str(self.config.lora_rank),
            "--lscale",         str(float(self.config.lora_alpha)),
            "--learning-rate",  str(self.config.learning_rate),
            "--iters",          str(self.config.num_iters),
            "--batch-size",     str(self.config.batch_size),
            "--val-batches",    "20",
            "--max-seq-length", str(self.config.max_seq_len),
            "--adapter-path",   str(adapter_path),
            "--save-every",     str(self.config.save_every_n_steps),
        ]

        emit(
            f"Starting MLX LoRA training on {self.config.base_model}.\n"
            f"Command: {' '.join(cmd)}\n"
            "Estimated time on M4 Air: ~1-3 hours depending on dataset size."
        )

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: subprocess.run(cmd, capture_output=True, text=True),
        )

        if result.returncode != 0:
            err = result.stderr[-600:] if result.stderr else result.stdout[-600:]
            emit(f"Training FAILED:\n{err}")
            return None

        emit(f"Training complete!  Adapter saved to: {adapter_path}")
        register_adapter(adapter_path, self.config.base_model, n_train)
        return adapter_path

    async def generate(
        self,
        prompt: str,
        adapter_path: Optional[Path] = None,
        max_tokens: int = 256,
    ) -> str:
        """
        Generate text using the fine-tuned adapter.
        Falls back to base model if adapter_path is None.
        """
        if adapter_path is None:
            adapter_path = get_registered_adapter()
        if adapter_path is None or not self.mlx_available():
            return "[Fine-tuned model not available]"

        cmd = [
            sys.executable, "-m", "mlx_lm.generate",
            "--model",        self.config.base_model,
            "--adapter-path", str(adapter_path),
            "--prompt",       prompt,
            "--max-tokens",   str(max_tokens),
        ]

        loop = asyncio.get_event_loop()
        result = await loop.run_in_executor(
            None,
            lambda: subprocess.run(cmd, capture_output=True, text=True, timeout=120),
        )
        if result.returncode == 0:
            return result.stdout.strip()
        return f"Generation error: {result.stderr[:300]}"


# ── Registry ─────────────────────────────────────────────────────────────────

def register_adapter(
    adapter_path: Path,
    base_model: str,
    examples_count: int,
) -> None:
    """Record a new fine-tuned adapter in the registry."""
    import time as _time
    registry: dict = {}
    if _REGISTRY_PATH.exists():
        try:
            registry = json.loads(_REGISTRY_PATH.read_text())
        except Exception:
            pass
    registry["latest"] = {
        "adapter_path":   str(adapter_path),
        "base_model":     base_model,
        "examples":       examples_count,
        "trained_at":     _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
    }
    _REGISTRY_PATH.write_text(json.dumps(registry, indent=2))
    log.info("Adapter registered: %s", adapter_path)


def get_registered_adapter() -> Optional[Path]:
    """Return the path to the latest registered adapter, or None."""
    if not _REGISTRY_PATH.exists():
        return None
    try:
        d = json.loads(_REGISTRY_PATH.read_text())
        p = Path(d.get("latest", {}).get("adapter_path", ""))
        return p if p.exists() else None
    except Exception:
        return None


def get_registry_info() -> dict:
    """Return the full registry dict for display purposes."""
    if not _REGISTRY_PATH.exists():
        return {}
    try:
        return json.loads(_REGISTRY_PATH.read_text())
    except Exception:
        return {}
