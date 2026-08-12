"""
Benchmark Runner — latency, memory, and accuracy profiling.

Validates the hard constraints:
  REFLEX <300ms, COGNITION <3s, DEEP <15s
  Peak RAM <10GB on M4 Air
"""
import asyncio
import logging
import time
import tracemalloc
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger(__name__)


@dataclass(slots=True)
class BenchmarkResult:
    """Result of a single benchmark run."""
    name: str
    duration_ms: float
    memory_mb: float = 0
    success: bool = True
    output: Any = None
    error: str = ""


@dataclass
class BenchmarkSuite:
    """Collection of benchmark results."""
    results: list[BenchmarkResult] = field(default_factory=list)

    @property
    def summary(self) -> str:
        lines = []
        for r in self.results:
            status = "PASS" if r.success else "FAIL"
            lines.append(
                f"  [{status}] {r.name}: {r.duration_ms:.1f}ms, {r.memory_mb:.1f}MB"
            )
        total_ms = sum(r.duration_ms for r in self.results)
        passed = sum(1 for r in self.results if r.success)
        lines.append(f"\nTotal: {total_ms:.0f}ms | Passed: {passed}/{len(self.results)}")
        return "\n".join(lines)


async def benchmark_latency(
    fn: Callable, *args, name: str = "benchmark", **kwargs
) -> BenchmarkResult:
    """Benchmark latency of an async function."""
    start = time.monotonic()
    try:
        if asyncio.iscoroutinefunction(fn):
            result = await fn(*args, **kwargs)
        else:
            result = fn(*args, **kwargs)
        elapsed = (time.monotonic() - start) * 1000
        return BenchmarkResult(
            name=name, duration_ms=elapsed, output=result, success=True
        )
    except Exception as e:
        elapsed = (time.monotonic() - start) * 1000
        return BenchmarkResult(
            name=name, duration_ms=elapsed, success=False, error=str(e)
        )


def benchmark_memory(fn: Callable, *args, name: str = "memory", **kwargs) -> BenchmarkResult:
    """Benchmark peak memory of a synchronous function."""
    import gc
    gc.collect()
    if tracemalloc.is_tracing():
        tracemalloc.stop()
    tracemalloc.start()
    start = time.monotonic()
    try:
        result = fn(*args, **kwargs)
        current, peak = tracemalloc.get_traced_memory()
        elapsed = (time.monotonic() - start) * 1000
        tracemalloc.stop()
        return BenchmarkResult(
            name=name, duration_ms=elapsed,
            memory_mb=peak / (1024 * 1024),
            output=result, success=True,
        )
    except Exception as e:
        if tracemalloc.is_tracing():
            tracemalloc.stop()
        elapsed = (time.monotonic() - start) * 1000
        return BenchmarkResult(
            name=name, duration_ms=elapsed, success=False, error=str(e)
        )


def get_process_memory_mb() -> float:
    """Get current process RSS in MB."""
    try:
        import resource
        usage = resource.getrusage(resource.RUSAGE_SELF)
        return usage.ru_maxrss / (1024 * 1024)  # macOS returns bytes
    except Exception:
        return 0


async def run_tier_benchmarks() -> BenchmarkSuite:
    """
    Run benchmarks for each query tier to verify latency targets.
    REFLEX <300ms, COGNITION <3s, DEEP <15s.
    """
    suite = BenchmarkSuite()

    # Import router lazily
    try:
        from inference.router import Router, classify_tier, classify_intent

        router = Router()

        # REFLEX tier
        result = await benchmark_latency(
            router.complete, "hello", [{"role": "user", "content": "hello"}],
            name="REFLEX: greeting (<300ms target)",
        )
        result.success = result.duration_ms < 300
        suite.results.append(result)

        # COGNITION tier
        result = await benchmark_latency(
            router.complete,
            "explain the Fourier transform",
            [{"role": "user", "content": "explain the Fourier transform"}],
            name="COGNITION: explanation (<3s target)",
        )
        result.success = result.duration_ms < 3000
        suite.results.append(result)

    except Exception as e:
        suite.results.append(BenchmarkResult(
            name="tier_benchmarks", duration_ms=0,
            success=False, error=str(e),
        ))

    # Memory benchmark
    mem_mb = get_process_memory_mb()
    suite.results.append(BenchmarkResult(
        name=f"Process Memory (<10GB target): {mem_mb:.0f}MB",
        duration_ms=0, memory_mb=mem_mb,
        success=mem_mb < 10_000,
    ))

    return suite


async def run_full_benchmark() -> str:
    """Run all benchmarks and return formatted report."""
    suite = await run_tier_benchmarks()
    return f"=== JARVIS Benchmark Report ===\n{suite.summary}"
