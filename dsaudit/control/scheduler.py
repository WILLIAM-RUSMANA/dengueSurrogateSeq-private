"""Leader-only background scheduler and cluster-wide NCBI rate limiter.

Runs on every control node, but only proposes commands while its local Raft
node is the active leader. On failover, the new leader's scheduler seamlessly
takes over from the committed state machine without losing any leases or tasks.
"""

from __future__ import annotations

import asyncio
import math
import time
from typing import Any, Callable

from .statemachine import AuditStateMachine


class TokenBucket:
    """Async cluster-wide token bucket rate limiter (held on the Raft leader)."""

    def __init__(
        self,
        rate: float = 3.0,
        capacity: float = 3.0,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if rate <= 0:
            raise ValueError("TokenBucket rate must be > 0")
        if capacity <= 0:
            raise ValueError("TokenBucket capacity must be > 0")
        self.rate = float(rate)
        self.capacity = float(capacity)
        self._clock = clock or time.monotonic
        self._tokens = float(capacity)
        self._last = self._clock()
        self._lock = asyncio.Lock()

    async def acquire(self, tokens: float = 1.0) -> float:
        """Wait until `tokens` are available, consume them, and return wait_s."""
        total_wait = 0.0
        async with self._lock:
            while True:
                now = self._clock()
                elapsed = max(0.0, now - self._last)
                self._last = now
                self._tokens = min(self.capacity, self._tokens + elapsed * self.rate)
                if self._tokens >= tokens:
                    self._tokens -= tokens
                    return total_wait
                deficit = tokens - self._tokens
                wait_s = deficit / self.rate
                await asyncio.sleep(wait_s)
                total_wait += wait_s


class LeaderScheduler:
    """Leader background loop proposing lease expiry and optional backup tasks."""

    def __init__(
        self,
        raft_node: Any,
        sm: AuditStateMachine,
        expire_interval_s: float = 0.15,
        grace_s: float = 3.0,
        max_attempts: int = 4,
        ncbi_rate: float = 3.0,
        enable_backup_tasks: bool = False,
        backup_lease_ms: int = 3000,
    ) -> None:
        self.raft = raft_node
        self.sm = sm
        self.expire_interval_s = float(expire_interval_s)
        self.grace_s = float(grace_s)
        self.max_attempts = int(max_attempts)
        self.enable_backup_tasks = bool(enable_backup_tasks)
        self.backup_lease_ms = int(backup_lease_ms)
        self.ncbi_bucket = TokenBucket(
            rate=ncbi_rate,
            capacity=max(1.0, float(ncbi_rate)),
        )
        self._task: asyncio.Task[Any] | None = None
        self._running = False

    def _now(self) -> float:
        clk = getattr(self.raft, "clock", None)
        if callable(clk):
            return float(clk())
        return time.time()

    def _term(self) -> int:
        if hasattr(self.raft, "current_term"):
            return int(self.raft.current_term)
        return int(getattr(self.raft, "term", 1))

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="leader-scheduler")

    async def stop(self) -> None:
        self._running = False
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    def find_stragglers(self, now: float) -> list[dict[str, Any]]:
        """Identify claimed tasks whose elapsed duration exceeds mu + 3*sigma."""
        counts = self.sm.counts()
        if counts["pending"] > 0 or counts["claimed"] == 0:
            return []

        stragglers: list[dict[str, Any]] = []
        for t in sorted(self.sm.tasks.values(), key=lambda x: x["seq"]):
            if t["state"] != "claimed" or t["backup_leases"]:
                continue
            if t["claimed_at"] is None:
                continue
            ks = self.sm.kind_stats.get(t["kind"])
            if not ks or int(ks["count"]) < 3:
                continue
            n = float(ks["count"])
            mu = float(ks["sum_dur"]) / n
            var = max(0.0, float(ks["sum_dur_sq"]) / n - mu * mu)
            sigma = math.sqrt(var)
            threshold = max(mu + 3.0 * sigma, 0.05)
            elapsed = now - float(t["claimed_at"])
            if elapsed > threshold:
                stragglers.append(t)
        return stragglers

    async def tick_once(self) -> dict[str, Any] | None:
        """Execute a single leader scheduler tick (also callable directly in tests)."""
        if not self.raft.is_leader():
            return None

        now = self._now()
        leader_term = self._term()

        claimed_tasks = [t for t in self.sm.tasks.values() if t["state"] == "claimed"]
        tkey = str(leader_term)
        needs_grace_stamp = bool(claimed_tasks) and (tkey not in self.sm.term_first_seen)
        has_expired = any(
            (t["lease_expires"] is not None and t["lease_expires"] < now)
            or any(b["expires"] < now for b in t["backup_leases"])
            for t in claimed_tasks
        )

        expire_res: dict[str, Any] | None = None
        if has_expired or needs_grace_stamp:
            cmd = {
                "op": "EXPIRE",
                "now": now,
                "max_attempts": self.max_attempts,
                "leader_term": leader_term,
                "grace_s": self.grace_s,
            }
            expire_res = await self.raft.propose(cmd)

        if self.enable_backup_tasks and self.raft.is_leader():
            stragglers = self.find_stragglers(now)
            if stragglers:
                busy_workers = {
                    t["claimed_by"]
                    for t in self.sm.tasks.values()
                    if t["state"] == "claimed" and t["claimed_by"]
                }
                idle_workers = sorted(
                    wid for wid in self.sm.workers if wid not in busy_workers
                )
                for task, idle_w in zip(stragglers, idle_workers):
                    await self.raft.propose(
                        {
                            "op": "ISSUE_BACKUP",
                            "task_id": task["task_id"],
                            "worker": idle_w,
                            "now": self._now(),
                            "lease_ms": self.backup_lease_ms,
                        }
                    )

        return expire_res

    async def _loop(self) -> None:
        while self._running:
            try:
                await asyncio.sleep(self.expire_interval_s)
                if not self._running:
                    break
                await self.tick_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                # Leadership change, transient network/quorum loss, or shutdown:
                # stay alive and retry on the next tick.
                continue
