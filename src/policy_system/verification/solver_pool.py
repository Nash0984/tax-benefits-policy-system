from __future__ import annotations

import concurrent.futures
import math
import threading
import time
from collections.abc import Callable
from typing import Any, TypeVar

from pydantic import BaseModel

T = TypeVar("T")

MIN_RECOVERY_BACKOFF_MS = 100
MAX_RECOVERY_BACKOFF_MS = 5000
DEFAULT_SOLVE_TIMEOUT_MS = 2000


class SolverPoolTelemetry(BaseModel):
    """Operational telemetry ported from z3WorkerPool.ts (wait latencies, crashes, backoff)."""

    max_workers: int
    total_submitted: int
    total_completed: int
    total_timed_out: int
    total_crashed: int
    recovery_restarts: int
    last_backoff_ms: int
    p50_wait_ms: float
    p95_wait_ms: float


def compute_recovery_backoff_ms(crash_attempt: int) -> int:
    """Exponential crash-recovery backoff bounded to 100ms..5000ms (z3WorkerPool.ts parity)."""
    if crash_attempt <= 0:
        return MIN_RECOVERY_BACKOFF_MS
    raw = MIN_RECOVERY_BACKOFF_MS * (2 ** (crash_attempt - 1))
    return int(min(MAX_RECOVERY_BACKOFF_MS, max(MIN_RECOVERY_BACKOFF_MS, raw)))


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, math.ceil((pct / 100.0) * len(sorted_vals)) - 1))
    return round(sorted_vals[idx], 2)


class PreWarmedCpSatPool:
    """
    Bounded pre-warmed solver pool isolating OR-Tools CP-SAT / Z3 C++ execution from the
    FastAPI event loop, enforcing hard per-solve wall timeouts and exponential recovery backoff.
    """

    def __init__(
        self,
        *,
        max_workers: int = 2,
        max_queue_depth: int = 64,
        solve_timeout_ms: int = DEFAULT_SOLVE_TIMEOUT_MS,
        use_processes: bool = False,
    ) -> None:
        self.max_workers = max(1, max_workers)
        self.max_queue_depth = max(1, max_queue_depth)
        self.solve_timeout_ms = max(50, solve_timeout_ms)
        self._use_processes = use_processes
        self._lock = threading.Lock()
        self._inflight = 0
        self._total_submitted = 0
        self._total_completed = 0
        self._total_timed_out = 0
        self._total_crashed = 0
        self._recovery_restarts = 0
        self._consecutive_crashes = 0
        self._last_backoff_ms = 0
        self._wait_samples_ms: list[float] = []
        self._executor = self._spawn_executor()

    def _spawn_executor(self) -> concurrent.futures.Executor:
        if self._use_processes:
            return concurrent.futures.ProcessPoolExecutor(max_workers=self.max_workers)
        return concurrent.futures.ThreadPoolExecutor(
            max_workers=self.max_workers, thread_name_prefix="cpsat-worker"
        )

    def _restart_pool_locked(self) -> None:
        self._consecutive_crashes += 1
        self._recovery_restarts += 1
        self._last_backoff_ms = compute_recovery_backoff_ms(self._consecutive_crashes)
        old_exec = self._executor
        try:
            old_exec.shutdown(wait=False, cancel_futures=True)
        except TypeError:
            old_exec.shutdown(wait=False)
        self._executor = self._spawn_executor()

    def submit_and_wait(
        self,
        fn: Callable[..., T],
        *args: Any,
        timeout_ms: int | None = None,
        **kwargs: Any,
    ) -> T:
        eff_timeout_s = (timeout_ms or self.solve_timeout_ms) / 1000.0
        enqueue_ns = time.monotonic_ns()
        with self._lock:
            if self._inflight >= self.max_queue_depth:
                raise OverflowError(
                    f"CP-SAT solver pool wait queue full ({self._inflight}/{self.max_queue_depth})."
                )
            self._inflight += 1
            self._total_submitted += 1
            executor = self._executor

        def _timed_entry() -> tuple[float, T]:
            start_ns = time.monotonic_ns()
            wait_ms = (start_ns - enqueue_ns) / 1_000_000.0
            return wait_ms, fn(*args, **kwargs)

        try:
            fut = executor.submit(_timed_entry)
            wait_ms, out = fut.result(timeout=eff_timeout_s)
            with self._lock:
                self._total_completed += 1
                self._consecutive_crashes = 0
                self._wait_samples_ms.append(wait_ms)
                if len(self._wait_samples_ms) > 512:
                    self._wait_samples_ms = self._wait_samples_ms[-512:]
            return out
        except concurrent.futures.TimeoutError as exc:
            with self._lock:
                self._total_timed_out += 1
                self._restart_pool_locked()
            raise TimeoutError(
                f"CP-SAT solver execution exceeded {int(eff_timeout_s * 1000)}ms wall timeout."
            ) from exc
        except concurrent.futures.BrokenExecutor:
            with self._lock:
                self._total_crashed += 1
                self._restart_pool_locked()
            raise
        finally:
            with self._lock:
                self._inflight = max(0, self._inflight - 1)

    def telemetry(self) -> SolverPoolTelemetry:
        with self._lock:
            samples = sorted(self._wait_samples_ms)
            return SolverPoolTelemetry(
                max_workers=self.max_workers,
                total_submitted=self._total_submitted,
                total_completed=self._total_completed,
                total_timed_out=self._total_timed_out,
                total_crashed=self._total_crashed,
                recovery_restarts=self._recovery_restarts,
                last_backoff_ms=self._last_backoff_ms,
                p50_wait_ms=_percentile(samples, 50.0),
                p95_wait_ms=_percentile(samples, 95.0),
            )

    def shutdown(self) -> None:
        with self._lock:
            self._executor.shutdown(wait=False)
