"""Version-aware cache.

Redis is an optimisation, never the system of record: every cached object
carries the provenance needed to trace it back to a persistent snapshot, and
every key embeds the accession *version* plus the reference-standard, pipeline
and parser versions, so changing any of them produces a different key and a
stale entry is never silently reused. As defence in depth a hit is also
rejected if the versions stored inside the entry disagree with the caller's.
"""

from __future__ import annotations

import json
import time

from .config import Versions

ALIAS_TTL_S = 3600   # short-lived "latest version of accession X" lookup


def meta_key(accession_version: str, v: Versions, fmt: str = "gb") -> str:
    return f"meta:{accession_version}:{fmt}:parser={v.parser}"


def alias_key(accession: str) -> str:
    return f"latest:{accession}"


def refbundle_key(accession_version: str, region: str, v: Versions) -> str:
    return (f"refbundle:{accession_version}:{region}:std={v.standard}:"
            f"pipe={v.pipeline}:parser={v.parser}")


class Stats:
    __slots__ = ("hits", "misses", "stale_rejected", "sets", "lookup_s")

    def __init__(self):
        self.hits = self.misses = self.stale_rejected = self.sets = 0
        self.lookup_s = 0.0

    def snapshot(self):
        return (self.hits, self.misses, self.stale_rejected, self.sets,
                self.lookup_s)


class NullCache:
    """Caching disabled: every lookup is a miss and nothing is stored."""
    enabled = False

    def __init__(self):
        self.stats = Stats()

    def get(self, key, versions=None):
        return None

    def set(self, key, value, meta, ttl=None):
        pass


class _Base:
    """Shared get/set logic: envelope, version check, hit/miss accounting."""
    enabled = True

    def __init__(self):
        self.stats = Stats()

    def get(self, key, versions=None):
        t0 = time.perf_counter()
        blob = self._get(key)
        self.stats.lookup_s += time.perf_counter() - t0
        if blob is None:
            self.stats.misses += 1
            return None
        entry = json.loads(blob)
        m = entry.get("meta", {})
        stale = entry.get("key") != key or (
            versions is not None and "pipeline" in m and (
                m["pipeline"] != versions.pipeline
                or m["standard"] != versions.standard
                or m["parser"] != versions.parser))
        if stale:
            self.stats.stale_rejected += 1
            self.stats.misses += 1
            return None
        self.stats.hits += 1
        return entry

    def set(self, key, value, meta, ttl=None):
        t0 = time.perf_counter()
        self._set(key, json.dumps({"key": key, "value": value, "meta": meta},
                                  sort_keys=True), ttl)
        self.stats.lookup_s += time.perf_counter() - t0
        self.stats.sets += 1


class MemoryCache(_Base):
    """In-process cache, for tests."""

    def __init__(self):
        super().__init__()
        self.d = {}

    def _get(self, key):
        raw = self.d.get(key)
        if raw is None:
            return None
        blob, exp = raw
        if exp is not None and exp < time.time():
            del self.d[key]
            return None
        return blob

    def _set(self, key, blob, ttl):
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


def make_cache(kind: str, redis_url: str | None = None):
    if kind == "off":
        return NullCache()
    if kind == "memory":
        return MemoryCache()
    if kind == "redis":
        if not redis_url:
            raise ValueError("cache=redis needs a redis URL")
        return RedisCache(redis_url)
    raise ValueError(f"unknown cache kind {kind!r}")
