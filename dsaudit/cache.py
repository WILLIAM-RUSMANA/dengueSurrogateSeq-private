"""Version-aware cache (v1 single-backend + v2 consistent-hash sharded cache).

Redis is an optimisation, never the system of record: every cached object
carries the provenance needed to trace it back to a persistent snapshot, and
every key embeds the accession *version* plus the reference-standard, pipeline
and parser versions, so changing any of them produces a different key and a
stale entry is never silently reused. As defence in depth a hit is also
rejected if the versions stored inside the entry disagree with the caller's.
"""

from __future__ import annotations

import json
import threading
import time
from typing import Any, Callable

from .config import Versions
from .ring import ConsistentHashRing
from .singleflight import SingleFlightCoordinator

ALIAS_TTL_S = 3600   # short-lived "latest version of accession X" lookup

try:
    import redis as _redis_mod
    _SHARD_ERRORS: tuple[type[BaseException], ...] = (
        ConnectionError, OSError, _redis_mod.RedisError,
    )
except ImportError:  # pragma: no cover - redis is optional
    _redis_mod = None
    _SHARD_ERRORS = (ConnectionError, OSError)

_DELETE_IF_VALUE_LUA = """
if redis.call("GET", KEYS[1]) == ARGV[1] then
    return redis.call("DEL", KEYS[1])
else
    return 0
end
"""


def meta_key(accession_version: str, v: Versions, fmt: str = "gb") -> str:
    return f"meta:{accession_version}:{fmt}:parser={v.parser}"


def alias_key(accession: str) -> str:
    return f"latest:{accession}"


def refbundle_key(accession_version: str, region: str, v: Versions) -> str:
    return (f"refbundle:{accession_version}:{region}:std={v.standard}:"
            f"pipe={v.pipeline}:parser={v.parser}")


def align_key(
    seq_sha256: str,
    ref_accession_version: str,
    aligner_version: str,
    v: Versions,
) -> str:
    """Version-aware cache key for an aligned sequence product (§4.5)."""
    return (f"align:{seq_sha256}:{ref_accession_version}:"
            f"aligner={aligner_version}:std={v.standard}:"
            f"pipe={v.pipeline}:parser={v.parser}")


def _validate_entry(
    key: str,
    blob: str | None,
    versions: Versions | None,
) -> tuple[dict | None, bool]:
    """Decode envelope and validate key + version metadata.

    Returns ``(entry, is_stale)``.
    """
    if blob is None:
        return None, False
    entry = json.loads(blob)
    m = entry.get("meta", {})
    stale = entry.get("key") != key or (
        versions is not None and "pipeline" in m and (
            m["pipeline"] != versions.pipeline
            or m["standard"] != versions.standard
            or m["parser"] != versions.parser
            or (versions.aligner is not None and "aligner" in m
                and m["aligner"] != versions.aligner)
        )
    )
    if stale:
        return None, True
    return entry, False


class Stats:
    __slots__ = (
        "hits", "misses", "stale_rejected", "sets", "lookup_s",
        "singleflight_waits", "singleflight_coalesced", "singleflight_timeouts",
        "shard_errors", "remaps", "_lock",
    )

    def __init__(self):
        self._lock = threading.Lock()
        self.hits = self.misses = self.stale_rejected = self.sets = 0
        self.lookup_s = 0.0
        self.singleflight_waits = 0
        self.singleflight_coalesced = 0
        self.singleflight_timeouts = 0
        self.shard_errors = 0
        self.remaps = 0

    def inc(self, attr: str, delta: int | float = 1) -> None:
        with self._lock:
            setattr(self, attr, getattr(self, attr) + delta)

    def snapshot(self):
        with self._lock:
            return (self.hits, self.misses, self.stale_rejected, self.sets,
                    self.lookup_s)

    def full_snapshot(self) -> dict[str, int | float]:
        with self._lock:
            return {
                "hits": self.hits,
                "misses": self.misses,
                "stale_rejected": self.stale_rejected,
                "sets": self.sets,
                "lookup_s": self.lookup_s,
                "singleflight_waits": self.singleflight_waits,
                "singleflight_coalesced": self.singleflight_coalesced,
                "singleflight_timeouts": self.singleflight_timeouts,
                "shard_errors": self.shard_errors,
                "remaps": self.remaps,
            }


class NullCache:
    """Caching disabled: every lookup is a miss and nothing is stored."""
    enabled = False

    def __init__(self):
        self.stats = Stats()

    def get(self, key, versions=None):
        return None

    def set(self, key, value, meta, ttl=None):
        pass

    def get_or_load(
        self,
        key: str,
        versions: Versions | None,
        loader: Callable[[], tuple[Any, dict]],
        ttl: int | float | None = None,
    ) -> tuple[Any, bool]:
        value, _meta = loader()
        return value, False


class _Base:
    """Shared get/set logic: envelope, version check, hit/miss accounting."""
    enabled = True

    def __init__(self):
        self.stats = Stats()

    def get(self, key, versions=None):
        t0 = time.perf_counter()
        blob = self._get(key)
        self.stats.inc("lookup_s", time.perf_counter() - t0)
        entry, stale = _validate_entry(key, blob, versions)
        if stale:
            self.stats.inc("stale_rejected")
            self.stats.inc("misses")
            return None
        if entry is None:
            self.stats.inc("misses")
            return None
        self.stats.inc("hits")
        return entry

    def set(self, key, value, meta, ttl=None):
        t0 = time.perf_counter()
        self._set(key, json.dumps({"key": key, "value": value, "meta": meta},
                                  sort_keys=True), ttl)
        self.stats.inc("lookup_s", time.perf_counter() - t0)
        self.stats.inc("sets")

    def get_or_load(
        self,
        key: str,
        versions: Versions | None,
        loader: Callable[[], tuple[Any, dict]],
        ttl: int | float | None = None,
    ) -> tuple[Any, bool]:
        entry = self.get(key, versions)
        if entry is not None:
            return entry["value"], True
        value, meta = loader()
        self.set(key, value, meta, ttl=ttl)
        return value, False


class MemoryCache(_Base):
    """In-process cache, for tests."""

    def __init__(self):
        super().__init__()
        self.d = {}
        self._lock = threading.Lock()

    def _get(self, key):
        with self._lock:
            raw = self.d.get(key)
            if raw is None:
                return None
            blob, exp = raw
            if exp is not None and exp < time.time():
                del self.d[key]
                return None
            return blob

    def _set(self, key, blob, ttl):
        with self._lock:
            self.d[key] = (blob, time.time() + ttl if ttl else None)


class RedisCache(_Base):
    """Shared across worker processes (and hosts)."""

    def __init__(self, url: str):
        import redis
        super().__init__()
        self.r = redis.Redis.from_url(url, socket_timeout=10)

    def _get(self, key):
        raw = self.r.get(key)
        return raw.decode() if raw is not None else None

    def _set(self, key, blob, ttl):
        if ttl:
            self.r.set(key, blob, ex=int(ttl))
        else:
            self.r.set(key, blob)


# ---------------------------------------------------------------- v2 shards
class MemoryShard:
    """Thread-safe in-memory shard with NX/PX leases and fault toggle."""

    def __init__(self, name: str) -> None:
        self.name = name
        self.down: bool = False
        self._lock = threading.Lock()
        self._data: dict[str, tuple[str, float | None]] = {}

    def _check_up(self) -> None:
        if self.down:
            raise ConnectionError(f"shard {self.name!r} down")

    def _get_live_locked(self, key: str) -> str | None:
        raw = self._data.get(key)
        if raw is None:
            return None
        val, exp = raw
        if exp is not None and time.monotonic() >= exp:
            del self._data[key]
            return None
        return val

    def get(self, key: str) -> str | None:
        self._check_up()
        with self._lock:
            return self._get_live_locked(key)

    def set(self, key: str, value: str, ttl: int | float | None = None) -> None:
        self._check_up()
        exp = time.monotonic() + float(ttl) if ttl is not None and ttl > 0 else None
        with self._lock:
            self._data[key] = (value, exp)

    def set_nx_px(self, key: str, value: str, ttl_ms: int) -> bool:
        self._check_up()
        exp = time.monotonic() + (float(ttl_ms) / 1000.0)
        with self._lock:
            if self._get_live_locked(key) is not None:
                return False
            self._data[key] = (value, exp)
            return True

    def delete_if_value(self, key: str, value: str) -> bool:
        self._check_up()
        with self._lock:
            if self._get_live_locked(key) == value:
                del self._data[key]
                return True
            return False

    def ping(self) -> bool:
        self._check_up()
        return True

    def flush(self) -> None:
        self._check_up()
        with self._lock:
            self._data.clear()


class RedisShard:
    """Real Redis shard with atomic NX/PX leases and Lua CAS delete."""

    def __init__(self, name: str, url: str) -> None:
        import redis
        self.name = name
        self.url = url
        self.r = redis.Redis.from_url(url, socket_timeout=2.0)
        self._del_if_val = self.r.register_script(_DELETE_IF_VALUE_LUA)

    def get(self, key: str) -> str | None:
        raw = self.r.get(key)
        if raw is None:
            return None
        return raw.decode("utf-8") if isinstance(raw, bytes) else raw

    def set(self, key: str, value: str, ttl: int | float | None = None) -> None:
        if ttl is not None and ttl > 0:
            self.r.set(key, value, px=max(1, int(float(ttl) * 1000)))
        else:
            self.r.set(key, value)

    def set_nx_px(self, key: str, value: str, ttl_ms: int) -> bool:
        return bool(self.r.set(key, value, nx=True, px=max(1, int(ttl_ms))))

    def delete_if_value(self, key: str, value: str) -> bool:
        return bool(self._del_if_val(keys=[key], args=[value]))

    def ping(self) -> bool:
        return bool(self.r.ping())

    def flush(self) -> None:
        self.r.flushdb()


class _ShardFailover(Exception):
    """Internal signal that a shard operation failed and should fall through."""


class _FailoverShardProxy:
    """Wraps a shard during single-flight so shard errors trigger ring failover."""

    def __init__(self, shard: MemoryShard | RedisShard) -> None:
        self._shard = shard

    def set_nx_px(self, key: str, value: str, ttl_ms: int) -> bool:
        try:
            return self._shard.set_nx_px(key, value, ttl_ms)
        except _SHARD_ERRORS as exc:
            raise _ShardFailover() from exc

    def delete_if_value(self, key: str, value: str) -> bool:
        try:
            return self._shard.delete_if_value(key, value)
        except _SHARD_ERRORS:
            return False


class ShardedCache:
    """Consistent-hash sharded cache with optional Memcache-lease single-flight."""
    enabled = True

    def __init__(
        self,
        shards: dict[str, MemoryShard | RedisShard],
        vnodes: int = 128,
        singleflight: bool = True,
        lease_ttl_ms: int = 5000,
        wait_timeout_s: float = 10.0,
    ) -> None:
        if not shards:
            raise ValueError("ShardedCache requires at least one shard")
        self.shards: dict[str, MemoryShard | RedisShard] = dict(shards)
        self.ring = ConsistentHashRing(list(self.shards.keys()), vnodes=vnodes)
        self.singleflight = bool(singleflight)
        self.coordinator = SingleFlightCoordinator(
            lease_ttl_ms=lease_ttl_ms,
            wait_timeout_s=wait_timeout_s,
        )
        self.stats = Stats()

    def get(self, key: str, versions: Versions | None = None) -> dict | None:
        pref = self.ring.get_preference_list(key, k=len(self.shards))
        for idx, name in enumerate(pref):
            shard = self.shards[name]
            t0 = time.perf_counter()
            try:
                blob = shard.get(key)
            except _SHARD_ERRORS:
                self.stats.inc("lookup_s", time.perf_counter() - t0)
                self.stats.inc("shard_errors")
                if idx + 1 < len(pref):
                    self.stats.inc("remaps")
                continue
            self.stats.inc("lookup_s", time.perf_counter() - t0)
            entry, stale = _validate_entry(key, blob, versions)
            if stale:
                self.stats.inc("stale_rejected")
                self.stats.inc("misses")
                return None
            if entry is None:
                self.stats.inc("misses")
                return None
            self.stats.inc("hits")
            return entry
        self.stats.inc("misses")
        return None

    def set(
        self,
        key: str,
        value: Any,
        meta: dict,
        ttl: int | float | None = None,
    ) -> None:
        blob = json.dumps({"key": key, "value": value, "meta": meta},
                          sort_keys=True)
        pref = self.ring.get_preference_list(key, k=len(self.shards))
        for idx, name in enumerate(pref):
            shard = self.shards[name]
            t0 = time.perf_counter()
            try:
                shard.set(key, blob, ttl=ttl)
            except _SHARD_ERRORS:
                self.stats.inc("lookup_s", time.perf_counter() - t0)
                self.stats.inc("shard_errors")
                if idx + 1 < len(pref):
                    self.stats.inc("remaps")
                continue
            self.stats.inc("lookup_s", time.perf_counter() - t0)
            self.stats.inc("sets")
            return

    def get_or_load(
        self,
        key: str,
        versions: Versions | None,
        loader: Callable[[], tuple[Any, dict]],
        ttl: int | float | None = None,
    ) -> tuple[Any, bool]:
        if not self.singleflight:
            entry = self.get(key, versions)
            if entry is not None:
                return entry["value"], True
            value, meta = loader()
            self.set(key, value, meta, ttl=ttl)
            return value, False

        pref = self.ring.get_preference_list(key, k=len(self.shards))
        stale_counted = False
        for idx, name in enumerate(pref):
            shard = self.shards[name]
            proxy = _FailoverShardProxy(shard)

            def _get_fn(s=shard) -> dict | None:
                nonlocal stale_counted
                t0 = time.perf_counter()
                try:
                    blob = s.get(key)
                except _SHARD_ERRORS as exc:
                    self.stats.inc("lookup_s", time.perf_counter() - t0)
                    raise _ShardFailover() from exc
                self.stats.inc("lookup_s", time.perf_counter() - t0)
                entry, stale = _validate_entry(key, blob, versions)
                if stale:
                    if not stale_counted:
                        self.stats.inc("stale_rejected")
                        stale_counted = True
                    return None
                return entry

            def _set_fn(val: Any, meta: dict, s=shard, start_idx=idx) -> None:
                blob = json.dumps({"key": key, "value": val, "meta": meta},
                                  sort_keys=True)
                t0 = time.perf_counter()
                try:
                    s.set(key, blob, ttl=ttl)
                    self.stats.inc("lookup_s", time.perf_counter() - t0)
                    self.stats.inc("sets")
                    return
                except _SHARD_ERRORS:
                    self.stats.inc("lookup_s", time.perf_counter() - t0)
                    self.stats.inc("shard_errors")
                    if start_idx + 1 < len(pref):
                        self.stats.inc("remaps")
                for fb_idx, fb_name in enumerate(pref[start_idx + 1:],
                                                 start=start_idx + 1):
                    fb_shard = self.shards[fb_name]
                    t1 = time.perf_counter()
                    try:
                        fb_shard.set(key, blob, ttl=ttl)
                        self.stats.inc("lookup_s", time.perf_counter() - t1)
                        self.stats.inc("sets")
                        return
                    except _SHARD_ERRORS:
                        self.stats.inc("lookup_s", time.perf_counter() - t1)
                        self.stats.inc("shard_errors")
                        if fb_idx + 1 < len(pref):
                            self.stats.inc("remaps")

            try:
                value, hit = self.coordinator.execute(
                    proxy, key, _get_fn, _set_fn, loader, self.stats
                )
            except _ShardFailover:
                self.stats.inc("shard_errors")
                if idx + 1 < len(pref):
                    self.stats.inc("remaps")
                continue

            if hit:
                self.stats.inc("hits")
            else:
                self.stats.inc("misses")
            return value, hit

        # All shards are unavailable: cache is an optimisation only, so load directly.
        self.stats.inc("misses")
        value, _meta = loader()
        return value, False


def make_cache(
    kind: str,
    redis_url: str | None = None,
    shard_urls: list[str] | dict[str, str] | None = None,
    vnodes: int = 128,
    singleflight: bool = True,
):
    if kind == "off":
        return NullCache()
    if kind == "memory":
        return MemoryCache()
    if kind == "redis":
        if not redis_url:
            raise ValueError("cache=redis needs a redis URL")
        return RedisCache(redis_url)
    if kind == "sharded":
        if shard_urls is not None:
            if isinstance(shard_urls, dict):
                shards: dict[str, MemoryShard | RedisShard] = {
                    name: RedisShard(name, url)
                    for name, url in shard_urls.items()
                }
            else:
                shards = {
                    f"shard-{i}": RedisShard(f"shard-{i}", url)
                    for i, url in enumerate(shard_urls)
                }
        else:
            shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
        return ShardedCache(shards, vnodes=vnodes, singleflight=singleflight)
    raise ValueError(f"unknown cache kind {kind!r}")
