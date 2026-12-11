"""Tests for consistent-hash sharded cache and Memcache-lease single-flight (§4.5, §6.5)."""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from dsaudit.cache import (
    MemoryCache,
    MemoryShard,
    NullCache,
    RedisShard,
    ShardedCache,
    align_key,
    make_cache,
    meta_key,
    refbundle_key,
)
from dsaudit.config import Versions
from dsaudit.ring import ConsistentHashRing, modulo_remap_fraction
from dsaudit.singleflight import SingleFlightCoordinator

V = Versions()


# ------------------------------------------------------- consistent hash ring
def test_ring_basic_operations_and_preference_list():
    ring = ConsistentHashRing(["s0", "s1", "s2"], vnodes=64)
    assert ring.nodes == ["s0", "s1", "s2"]

    # Idempotent add_node
    ring.add_node("s1")
    assert ring.nodes == ["s0", "s1", "s2"]

    ring.add_node("s3")
    assert ring.nodes == ["s0", "s1", "s2", "s3"]

    for i in range(50):
        key = f"refbundle:AF180818.1:E:{i}"
        primary = ring.get_node(key)
        pref = ring.get_preference_list(key, k=3)
        assert pref[0] == primary
        assert len(pref) == 3
        assert len(set(pref)) == 3  # distinct physical nodes

    # Asking for more than len(nodes) caps at len(nodes)
    assert len(ring.get_preference_list("some-key", k=10)) == 4

    ring.remove_node("s2")
    assert "s2" not in ring.nodes
    for i in range(50):
        assert ring.get_node(f"k:{i}") != "s2"

    with pytest.raises(KeyError):
        ring.remove_node("nonexistent")

    empty = ConsistentHashRing()
    with pytest.raises(ValueError):
        empty.get_node("k")
    assert empty.get_preference_list("k", k=2) == []


@pytest.mark.parametrize("m", [3, 5])
def test_consistent_hash_remap_fraction_vs_modulo(m: int):
    nodes = [f"shard-{i}" for i in range(m)]
    keys = [f"align:seq-{i:05d}:AF180818.1" for i in range(10_000)]
    removed = nodes[0]

    ring = ConsistentHashRing(nodes, vnodes=128)
    ch_remap = ring.remap_fraction(keys, removed)
    mod_remap = modulo_remap_fraction(nodes, keys, removed)

    expected_ch = 1.0 / m
    expected_mod = (m - 1.0) / m

    # Consistent hashing remaps ~1/m of keys; modulo hashing remaps ~(m-1)/m.
    assert abs(ch_remap - expected_ch) < 0.05, (
        f"m={m}: ch_remap={ch_remap:.4f}, expected~{expected_ch:.4f}"
    )
    assert abs(mod_remap - expected_mod) < 0.03, (
        f"m={m}: mod_remap={mod_remap:.4f}, expected~{expected_mod:.4f}"
    )
    assert ch_remap < mod_remap * 0.6


def test_load_imbalance_decreases_with_virtual_nodes():
    nodes = [f"host-{i}" for i in range(5)]
    keys = [f"meta:ACC{i:06d}.1:gb" for i in range(10_000)]

    imbalances = {}
    for v in (1, 16, 128, 256):
        ring = ConsistentHashRing(nodes, vnodes=v)
        dist = ring.distribution(keys)
        assert sum(dist.values()) == len(keys)
        imbalances[v] = ring.imbalance(keys)

    # Higher V dramatically improves balance over V=1, converging near 1.0.
    assert imbalances[1] > imbalances[16]
    assert imbalances[16] > imbalances[128]
    assert imbalances[128] < 1.25
    assert imbalances[256] < 1.20
    assert imbalances[256] < imbalances[1]


# --------------------------------------------------------------- memory shard
def test_memory_shard_primitives_and_fault_toggle():
    s = MemoryShard("s0")
    assert s.ping() is True
    assert s.get("missing") is None

    # NX/PX exclusivity and CAS delete
    assert s.set_nx_px("k:lease", "tok-a", 5000) is True
    assert s.set_nx_px("k:lease", "tok-b", 5000) is False
    assert s.delete_if_value("k:lease", "tok-b") is False
    assert s.delete_if_value("k:lease", "tok-a") is True
    assert s.set_nx_px("k:lease", "tok-b", 5000) is True

    # TTL expiration
    s.set("ephemeral", "v", ttl=0.05)
    assert s.get("ephemeral") == "v"
    time.sleep(0.08)
    assert s.get("ephemeral") is None

    s.flush()
    assert s.get("k:lease") is None

    # Down toggle raises ConnectionError on all operations
    s.down = True
    for fn in (
        lambda: s.get("x"),
        lambda: s.set("x", "y"),
        lambda: s.set_nx_px("x", "t", 100),
        lambda: s.delete_if_value("x", "t"),
        lambda: s.ping(),
        lambda: s.flush(),
    ):
        with pytest.raises(ConnectionError):
            fn()


# --------------------------------------------------------------- singleflight
def _run_concurrent_fetch(singleflight: bool) -> tuple[int, dict]:
    shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
    cache = ShardedCache(
        shards,
        vnodes=128,
        singleflight=singleflight,
        lease_ttl_ms=5000,
        wait_timeout_s=5.0,
    )
    keys = [meta_key(f"ACC{i:04d}.1", V) for i in range(21)]
    num_threads = 16
    load_lock = threading.Lock()
    load_count = 0

    def make_loader(k: str):
        def _load():
            nonlocal load_count
            time.sleep(0.015)
            with load_lock:
                load_count += 1
            return {"key": k, "payload": f"record-{k}"}, V.as_dict()
        return _load

    # Synchronize all 16 threads per key so every cold key sees a 16-way herd.
    barriers = [threading.Barrier(num_threads) for _ in keys]

    def worker(_tid: int):
        out = {}
        for idx, k in enumerate(keys):
            barriers[idx].wait()
            val, _hit = cache.get_or_load(k, V, make_loader(k))
            out[k] = val
        return out

    with ThreadPoolExecutor(max_workers=num_threads) as pool:
        results = list(pool.map(worker, range(num_threads)))

    # Every thread must receive identical valid values for all 21 keys.
    for r in results:
        assert len(r) == 21
        for k in keys:
            assert r[k] == {"key": k, "payload": f"record-{k}"}

    return load_count, cache.stats.full_snapshot()


def test_singleflight_eliminates_thundering_herd():
    loads_sf, stats_sf = _run_concurrent_fetch(singleflight=True)
    loads_no_sf, _stats_no_sf = _run_concurrent_fetch(singleflight=False)

    assert loads_sf == 21, f"expected exactly 21 upstream loads, got {loads_sf}"
    assert loads_no_sf > 21, f"expected herd > 21 without single-flight, got {loads_no_sf}"
    assert stats_sf["singleflight_coalesced"] > 0
    assert stats_sf["singleflight_waits"] > 0
    assert stats_sf["singleflight_timeouts"] == 0


def test_singleflight_lease_holder_crash_takeover():
    shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
    cache = ShardedCache(
        shards,
        vnodes=128,
        singleflight=True,
        lease_ttl_ms=100,
        wait_timeout_s=2.0,
    )
    key = meta_key("AF180818.1", V)

    # Simulate a crashed worker that acquired the lease on the primary shard
    # and died before populating or releasing it.
    primary_name = cache.ring.get_node(key)
    primary_shard = shards[primary_name]
    assert primary_shard.set_nx_px(f"{key}:lease", "dead-worker-token", 100)

    calls = 0

    def loader():
        nonlocal calls
        calls += 1
        return {"accession": "AF180818.1", "recovered": True}, V.as_dict()

    t0 = time.monotonic()
    val, hit = cache.get_or_load(key, V, loader)
    elapsed = time.monotonic() - t0

    assert hit is False
    assert calls == 1
    assert val == {"accession": "AF180818.1", "recovered": True}
    # Had to wait for the 100 ms dead lease to expire before taking over.
    assert elapsed >= 0.08
    assert cache.stats.singleflight_waits >= 1
    assert cache.stats.singleflight_timeouts == 0

    # Subsequent call hits the populated cache immediately without calling loader.
    val2, hit2 = cache.get_or_load(key, V, loader)
    assert hit2 is True
    assert val2 == val
    assert calls == 1


def test_singleflight_wait_timeout_falls_back_to_loader():
    shard = MemoryShard("s0")
    coord = SingleFlightCoordinator(
        lease_ttl_ms=5000,
        wait_timeout_s=0.05,
        initial_backoff_s=0.005,
        max_backoff_s=0.015,
    )
    key = "slow-key"
    # Hold a lease longer than wait_timeout_s.
    assert shard.set_nx_px(f"{key}:lease", "long-holder", 5000)

    stored = {}
    calls = 0

    def get_fn():
        return stored.get(key)

    def set_fn(val, meta):
        stored[key] = {"key": key, "value": val, "meta": meta}

    def loader():
        nonlocal calls
        calls += 1
        return {"fallback": True}, V.as_dict()

    from dsaudit.cache import Stats
    st = Stats()
    val, hit = coord.execute(shard, key, get_fn, set_fn, loader, st)

    assert hit is False
    assert calls == 1
    assert val == {"fallback": True}
    assert st.singleflight_waits == 1
    assert st.singleflight_timeouts == 1


def test_singleflight_releases_lease_on_loader_error():
    shards = {"s0": MemoryShard("s0")}
    cache = ShardedCache(shards, singleflight=True, lease_ttl_ms=5000)
    key = meta_key("ERR.1", V)

    def failing_loader():
        raise RuntimeError("upstream boom")

    with pytest.raises(RuntimeError, match="upstream boom"):
        cache.get_or_load(key, V, failing_loader)

    # Lease must already be released so the next caller succeeds immediately.
    t0 = time.monotonic()
    val, hit = cache.get_or_load(key, V, lambda: ({"ok": 1}, V.as_dict()))
    assert time.monotonic() - t0 < 0.2
    assert hit is False
    assert val == {"ok": 1}


# -------------------------------------------------------------- shard failure
def test_shard_failure_transparent_remap():
    shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
    cache = ShardedCache(shards, vnodes=128, singleflight=True)

    keys = [refbundle_key(f"REF{i:03d}.1", "E", V) for i in range(60)]
    for k in keys:
        val, hit = cache.get_or_load(k, V, lambda k=k: ({"k": k}, V.as_dict()))
        assert hit is False
        assert val == {"k": k}

    # Verify all keys hit while all shards are healthy.
    for k in keys:
        ent = cache.get(k, V)
        assert ent is not None and ent["value"] == {"k": k}
    assert cache.stats.shard_errors == 0

    # Take down shard-0 mid-run.
    shards["shard-0"].down = True

    affected = [k for k in keys if cache.ring.get_node(k) == "shard-0"]
    unaffected = [k for k in keys if cache.ring.get_node(k) != "shard-0"]
    assert len(affected) > 0 and len(unaffected) > 0

    # Unaffected keys remain cache hits on their primary shards.
    for k in unaffected:
        ent = cache.get(k, V)
        assert ent is not None and ent["value"] == {"k": k}

    # Affected keys fail over to the next live node in the ring, reload cleanly,
    # and then hit on that fallback shard.
    reloaded = 0

    def reload_for(k: str):
        def _load():
            nonlocal reloaded
            reloaded += 1
            return {"k": k}, V.as_dict()
        return _load

    for k in affected:
        val, hit = cache.get_or_load(k, V, reload_for(k))
        assert hit is False
        assert val == {"k": k}
        # Confirm it is now stored on the next ring node.
        next_node = cache.ring.get_preference_list(k, k=2)[1]
        assert shards[next_node].get(k) is not None

    assert reloaded == len(affected)
    assert cache.stats.shard_errors > 0
    assert cache.stats.remaps > 0

    # Second read of affected keys hits the fallback shard without reloading.
    for k in affected:
        val, hit = cache.get_or_load(k, V, reload_for(k))
        assert hit is True
        assert val == {"k": k}
    assert reloaded == len(affected)


def test_all_shards_down_degrades_gracefully():
    shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(2)}
    for s in shards.values():
        s.down = True
    cache = ShardedCache(shards, singleflight=True)

    assert cache.get("k1", V) is None
    cache.set("k1", {"x": 1}, V.as_dict())
    val, hit = cache.get_or_load("k1", V, lambda: ({"x": 2}, V.as_dict()))
    assert hit is False
    assert val == {"x": 2}
    assert cache.stats.shard_errors > 0


# -------------------------------------------- versioning & align_key invalidation
def test_sharded_cache_version_aware_stale_rejection():
    shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
    cache = ShardedCache(shards, vnodes=128, singleflight=True)

    key = meta_key("U87412.1", V)
    # Write an entry whose internal version metadata disagrees with V.
    cache.set(
        key,
        {"strain": "stale-data"},
        {"pipeline": "old-pipeline", "standard": V.standard, "parser": V.parser},
    )

    # Direct get rejects stale entry.
    assert cache.get(key, V) is None
    assert cache.stats.stale_rejected == 1

    # get_or_load rejects stale entry and reloads fresh value.
    val, hit = cache.get_or_load(
        key, V, lambda: ({"strain": "fresh-data"}, V.as_dict())
    )
    assert hit is False
    assert val == {"strain": "fresh-data"}
    assert cache.stats.stale_rejected == 2

    # Next read hits the freshly cached value.
    val2, hit2 = cache.get_or_load(
        key, V, lambda: ({"strain": "should-not-run"}, V.as_dict())
    )
    assert hit2 is True
    assert val2 == {"strain": "fresh-data"}


def test_align_key_invalidation_on_version_changes():
    shards = {f"shard-{i}": MemoryShard(f"shard-{i}") for i in range(3)}
    cache = ShardedCache(shards, vnodes=128, singleflight=True)

    seq_sha = "a1b2c3d4e5f6"
    ref_ver = "AF180818.1"
    v1 = Versions(pipeline="dsaudit-2.0.0", parser="gbparse-1", standard="tak003-donors-v1")
    v2_pipe = Versions(pipeline="dsaudit-2.1.0", parser="gbparse-1", standard="tak003-donors-v1")
    v2_std = Versions(pipeline="dsaudit-2.0.0", parser="gbparse-1", standard="tak003-donors-v2")
    v2_parser = Versions(pipeline="dsaudit-2.0.0", parser="gbparse-2", standard="tak003-donors-v1")

    k_base = align_key(seq_sha, ref_ver, "mafft-7.520", v1)
    k_aligner = align_key(seq_sha, ref_ver, "mafft-7.526", v1)
    k_pipe = align_key(seq_sha, ref_ver, "mafft-7.520", v2_pipe)
    k_std = align_key(seq_sha, ref_ver, "mafft-7.520", v2_std)
    k_parser = align_key(seq_sha, ref_ver, "mafft-7.520", v2_parser)
    k_ref = align_key(seq_sha, "AF180818.2", "mafft-7.520", v1)
    k_seq = align_key("ffffffffffff", ref_ver, "mafft-7.520", v1)

    all_keys = {k_base, k_aligner, k_pipe, k_std, k_parser, k_ref, k_seq}
    assert len(all_keys) == 7

    cache.set(k_base, {"aligned": "ATG---"}, v1.as_dict())
    assert cache.get(k_base, v1)["value"] == {"aligned": "ATG---"}
    assert cache.get(k_aligner, v1) is None
    assert cache.get(k_pipe, v2_pipe) is None
    assert cache.get(k_std, v2_std) is None
    assert cache.get(k_parser, v2_parser) is None


# ----------------------------------------------- uniform API & make_cache
def test_stats_backward_compat_and_uniform_get_or_load():
    for cache in (NullCache(), MemoryCache(), make_cache("sharded")):
        snap = cache.stats.snapshot()
        assert isinstance(snap, tuple) and len(snap) == 5
        full = cache.stats.full_snapshot()
        assert {
            "hits", "misses", "stale_rejected", "sets", "lookup_s",
            "singleflight_waits", "singleflight_coalesced",
            "singleflight_timeouts", "shard_errors", "remaps",
        } <= set(full)

        calls = 0

        def loader():
            nonlocal calls
            calls += 1
            return {"n": calls}, V.as_dict()

        v1, h1 = cache.get_or_load("u:1", V, loader)
        v2, h2 = cache.get_or_load("u:1", V, loader)
        assert h1 is False
        assert v1 == {"n": 1}
        if cache.enabled:
            assert h2 is True and v2 == {"n": 1} and calls == 1
        else:
            assert h2 is False and v2 == {"n": 2} and calls == 2


def test_make_cache_sharded_factory():
    c_mem = make_cache("sharded", vnodes=64, singleflight=False)
    assert isinstance(c_mem, ShardedCache)
    assert len(c_mem.shards) == 3
    assert all(isinstance(s, MemoryShard) for s in c_mem.shards.values())
    assert c_mem.ring.vnodes == 64
    assert c_mem.singleflight is False

    c_redis = make_cache(
        "sharded",
        shard_urls=["redis://127.0.0.1:6379/0", "redis://127.0.0.1:6380/0"],
        vnodes=32,
        singleflight=True,
    )
    assert isinstance(c_redis, ShardedCache)
    assert len(c_redis.shards) == 2
    assert all(isinstance(s, RedisShard) for s in c_redis.shards.values())
    assert c_redis.ring.vnodes == 32
    assert c_redis.singleflight is True
