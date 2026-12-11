"""Memcache-lease style single-flight coordinator (§4.5; Nishtala et al. 2013).

Prevents cache thundering herds on cold keys: concurrent misses race on
``SET key:lease <token> NX PX lease_ttl_ms``.  Exactly one winner loads from
upstream and populates the cache, while losers wait with bounded exponential
backoff and jitter before re-reading.  If the lease holder crashes, the lease
expires after ``lease_ttl_ms`` and a waiting worker acquires a fresh lease
and takes over the load.
"""

from __future__ import annotations

import random
import time
import uuid
from typing import Any, Callable


def _inc_stat(stats: Any, name: str, delta: int = 1) -> None:
    if stats is None:
        return
    inc = getattr(stats, "inc", None)
    if callable(inc):
        inc(name, delta)
    else:
        setattr(stats, name, getattr(stats, name, 0) + delta)


class SingleFlightCoordinator:
    """Lease-based single-flight coordinator over a shard supporting NX/PX locks."""

    def __init__(
        self,
        lease_ttl_ms: int = 5000,
        wait_timeout_s: float = 10.0,
        initial_backoff_s: float = 0.005,
        max_backoff_s: float = 0.05,
    ) -> None:
        if lease_ttl_ms < 1:
            raise ValueError("lease_ttl_ms must be >= 1")
        if wait_timeout_s < 0:
            raise ValueError("wait_timeout_s must be >= 0")
        self.lease_ttl_ms = int(lease_ttl_ms)
        self.wait_timeout_s = float(wait_timeout_s)
        self.initial_backoff_s = float(initial_backoff_s)
        self.max_backoff_s = float(max_backoff_s)

    def _run_winner(
        self,
        shard: Any,
        lease_key: str,
        token: str,
        get_fn: Callable[[], dict | None],
        set_fn: Callable[[Any, dict], None],
        loader: Callable[[], tuple[Any, dict]],
        stats: Any,
        was_waiter: bool = False,
    ) -> tuple[Any, bool]:
        try:
            # Double-check in case a previous holder populated right before
            # releasing or expiring the lease.
            entry = get_fn()
            if entry is not None:
                if was_waiter:
                    _inc_stat(stats, "singleflight_coalesced")
                return entry["value"], True
            value, meta = loader()
            set_fn(value, meta)
            return value, False
        finally:
            try:
                shard.delete_if_value(lease_key, token)
            except Exception:
                # Best-effort release: if the shard failed, the lease expires
                # on its own or is irrelevant on a dead shard.
                pass

    def execute(
        self,
        shard: Any,
        key: str,
        get_fn: Callable[[], dict | None],
        set_fn: Callable[[Any, dict], None],
        loader: Callable[[], tuple[Any, dict]],
        stats: Any = None,
    ) -> tuple[Any, bool]:
        """Coordinate cache lookup and single-flight loading for ``key``.

        Returns ``(value, hit)`` where ``hit`` is True if served from cache
        (including coalesced single-flight reads) and False if loaded via
        ``loader()``.
        """
        # 1. Fast path: already cached.
        entry = get_fn()
        if entry is not None:
            return entry["value"], True

        lease_key = f"{key}:lease"
        token = uuid.uuid4().hex

        # 2. Race for the single-flight lease.
        if shard.set_nx_px(lease_key, token, self.lease_ttl_ms):
            return self._run_winner(
                shard, lease_key, token, get_fn, set_fn, loader, stats,
                was_waiter=False,
            )

        # 3. Loser path: wait with bounded exponential backoff + jitter.
        _inc_stat(stats, "singleflight_waits")
        deadline = time.monotonic() + self.wait_timeout_s
        backoff = self.initial_backoff_s

        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break

            jitter = random.uniform(0.0, backoff * 0.25)
            sleep_s = min(backoff + jitter, remaining)
            if sleep_s > 0:
                time.sleep(sleep_s)
            backoff = min(self.max_backoff_s, backoff * 2.0)

            entry = get_fn()
            if entry is not None:
                _inc_stat(stats, "singleflight_coalesced")
                return entry["value"], True

            # Check if the lease expired (holder crashed or finished/released)
            # and attempt takeover.
            if shard.set_nx_px(lease_key, token, self.lease_ttl_ms):
                return self._run_winner(
                    shard, lease_key, token, get_fn, set_fn, loader, stats,
                    was_waiter=True,
                )

        # Final check before timing out and falling back to loader().
        entry = get_fn()
        if entry is not None:
            _inc_stat(stats, "singleflight_coalesced")
            return entry["value"], True

        _inc_stat(stats, "singleflight_timeouts")
        value, meta = loader()
        set_fn(value, meta)
        return value, False
