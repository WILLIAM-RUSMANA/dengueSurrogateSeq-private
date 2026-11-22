"""Tests for the dsaudit prototype. Run: python3 -m pytest tests -q"""

import json
import os
import shutil
import time

import pytest

from dsaudit.cache import MemoryCache, alias_key, meta_key
from dsaudit.config import Versions
from dsaudit.coordinator import RunConfig, results_checksum, run
from dsaudit.report import compare_results
from dsaudit.science import (compare_to_reference, normalise_record,
                             provenance_verdict, split_version, translate)
from dsaudit.source import PermanentError, SnapshotSource
from dsaudit.store import Store
from dsaudit.tasks import Ctx, Dataset, build_manifest, record_meta

HAVE_REDIS = shutil.which("redis-server") is not None
V = Versions()


def gb(acc):
    return open(f"data/genbank/{acc}.gb").read()


# ------------------------------------------------------------------ science
def test_translate_and_ambiguity():
    assert translate("ATGAAATAG") == "MK*"
    assert translate("ATGNAA") == "MX"       # ambiguous codon -> X


def test_split_version():
    assert split_version("AF180818.1") == ("AF180818", "1")
    assert split_version("AF180818") == ("AF180818", None)


@pytest.mark.parametrize("acc,used,expected", [
    ("AF180818", "TAK-003", "ATTENUATED DERIVATIVE"),   # PDK-13 derivative
    ("U87411", "TAK-003", "WRONG STRAIN"),              # 16681 parent
    ("U87412", "TAK-003", "CORRECT DONOR"),
    ("KU725665", "TAK-003", "CORRECT DONOR"),
    ("KX239894", "CYD-TDV", "NOT ASSESSED"),
])
def test_known_verdicts(acc, used, expected):
    meta = normalise_record(gb(acc))
    assert provenance_verdict(meta, used, None)[0] == expected


def test_compare_counts_and_epitopes():
    ref = {"nt": "ATG" * 100, "aa": "M" * 100}
    q_nt = "ATG" * 99 + "ATA"           # last codon M -> I
    out = compare_to_reference("DENV-2", q_nt, translate(q_nt), ref)
    assert out["nt_mismatch"] == 1 and out["aa_mismatch"] == 1
    assert out["nt_columns"] == 300 and out["epitope_mismatch_positions"] == []
    q2 = "ATG" * 70 + "ATA" + "ATG" * 29    # codon 71 differs: a DENV-2 epitope
    out2 = compare_to_reference("DENV-2", q2, translate(q2), ref)
    assert out2["epitope_mismatch_positions"] == [71]


# ------------------------------------------------------------ determinism
def test_manifest_deterministic_and_version_sensitive():
    ds = Dataset(max_seqs=20)
    a = build_manifest(V, ds, 10)
    b = build_manifest(V, Dataset(max_seqs=20), 10)
    assert [t["task_id"] for t in a] == [t["task_id"] for t in b]
    c = build_manifest(Versions(pipeline="dsaudit-9.9"), ds, 10)
    assert not {t["task_id"] for t in a} & {t["task_id"] for t in c}


def test_accession_use_not_collapsed():
    tasks = build_manifest(V, Dataset(max_seqs=5), 5, kinds=("provenance",))
    accs = {t["payload"]["accession_cited"].split(".")[0] for t in tasks}
    assert len(tasks) > len(accs)             # same accession, several uses
    assert len({t["task_id"] for t in tasks}) == len(tasks)


# -------------------------------------------------------------------- cache
def mkctx(cache=None, latency=0.0):
    return Ctx(SnapshotSource(sim_latency_ms=latency), cache or MemoryCache(),
               Dataset(max_seqs=5))


def test_cache_hit_avoids_upstream():
    ctx = mkctx()
    m1, hit1 = record_meta(ctx, "AF180818.1", V)
    m2, hit2 = record_meta(ctx, "AF180818.1", V)
    assert (hit1, hit2) == (False, True) and ctx.source.requests == 1
    assert m1 == m2


def test_unversioned_citation_resolves_through_alias():
    ctx = mkctx()
    record_meta(ctx, "AF180818", V)           # unversioned -> alias stored
    _, hit = record_meta(ctx, "AF180818", V)
    assert hit and ctx.source.requests == 1
    assert ctx.cache.get(alias_key("AF180818"), V)["value"]["version"] == "1"
    # the versioned citation of the same record shares the entry
    _, hit = record_meta(ctx, "AF180818.1", V)
    assert hit and ctx.source.requests == 1


def test_pipeline_version_change_never_reuses_stale_entry():
    cache = MemoryCache()
    record_meta(mkctx(cache), "U87412.1", V)
    ctx2 = mkctx(cache)
    _, hit = record_meta(ctx2, "U87412.1", Versions(parser="gbparse-2"))
    assert not hit and ctx2.source.requests == 1    # different key -> refetch


def test_stale_entry_with_wrong_versions_is_rejected():
    cache = MemoryCache()
    key = meta_key("U87412.1", V)
    # a (hypothetical) entry stored under the same key by another pipeline
    cache.set(key, {"x": 1}, {"pipeline": "old", "standard": V.standard,
                              "parser": V.parser})
    assert cache.get(key, V) is None
    assert cache.stats.stale_rejected == 1


def test_new_accession_version_is_a_different_key_not_a_silent_reuse():
    ctx = mkctx()
    record_meta(ctx, "AF180818.1", V)
    with pytest.raises(PermanentError):      # snapshot holds .1 only
        record_meta(ctx, "AF180818.2", V)


# -------------------------------------------------------------------- store
def mkstore(tmp_path):
    s = Store(str(tmp_path / "a.db"))
    s.submit([{"task_id": f"t{i}", "kind": "x", "payload": {"i": i}}
              for i in range(5)])
    return s


def test_submit_is_idempotent(tmp_path):
    s = mkstore(tmp_path)
    assert s.submit([{"task_id": "t0", "kind": "x", "payload": {}}]) == 0
    assert s.counts()["total"] == 5


def test_claim_is_exclusive_and_bounded(tmp_path):
    s = mkstore(tmp_path)
    a = s.claim("w0", 2, 30, 3)
    b = s.claim("w1", 2, 30, 3)
    assert len(a) == 2 and len(b) == 2
    assert not {r["task_id"] for r in a} & {r["task_id"] for r in b}


def test_expired_lease_is_redelivered(tmp_path):
    s = mkstore(tmp_path)
    got = s.claim("dead", 5, 0.05, 3)
    assert len(got) == 5 and s.claim("w1", 5, 30, 3) == []
    time.sleep(0.1)
    again = s.claim("w1", 5, 30, 3)
    assert len(again) == 5 and all(r["attempts"] == 2 for r in again)


def test_duplicate_delivery_gives_one_logical_result(tmp_path):
    s = mkstore(tmp_path)
    log = {"kind": "x", "attempt": 1, "started": 0, "finished": 1}
    res = [{"key": "k1", "kind": "x", "data": {"v": 1}, "trace": {}}]
    s.ack("t0", "w0", res, log, [])
    s.ack("t0", "w1", res, log, [])           # at-least-once: delivered twice
    r = s.db.execute("SELECT COUNT(*) n, MAX(write_count) w, MAX(conflicts) c "
                     "FROM results").fetchone()
    assert (r["n"], r["w"], r["c"]) == (1, 2, 0)
    res2 = [{"key": "k1", "kind": "x", "data": {"v": 2}, "trace": {}}]
    s.ack("t0", "w2", res2, log, [])          # a *different* rewrite is flagged
    assert s.db.execute("SELECT conflicts FROM results").fetchone()[0] == 1


def test_bounded_retries_then_dead_letter(tmp_path):
    s = Store(str(tmp_path / "b.db"))
    s.submit([{"task_id": "t", "kind": "x", "payload": {}}])
    log = {"kind": "x", "attempt": 1, "started": 0, "finished": 1}
    for i in range(3):
        row = None
        for _ in range(100):
            row = s.claim("w", 1, 30, 3)
            if row:
                break
            time.sleep(0.05)
        assert row, f"not redelivered on attempt {i + 1}"
        s.nack("t", "w", "boom", log, 3, backoff_base=0.01)
    c = s.counts()
    assert c["failed"] == 1 and c["pending"] == 0
    assert "boom" in s.failed_tasks()[0]["last_error"]


# --------------------------------------------- end-to-end scientific parity
@pytest.fixture(scope="module")
def seq_result(tmp_path_factory):
    d = tmp_path_factory.mktemp("seq")
    return run(RunConfig(mode="sequential", max_seqs=40, run_dir=str(d)))


@pytest.mark.parametrize("mode,cache", [("static", "off"), ("dynamic", "off"),
                                        ("dynamic", "redis")])
def test_distributed_equals_sequential(seq_result, tmp_path, mode, cache):
    if cache == "redis" and not HAVE_REDIS:
        pytest.skip("redis-server not installed")
    s = run(RunConfig(mode=mode, cache=cache, workers=3, max_seqs=40,
                      batch_size=7, run_dir=str(tmp_path)))
    assert s["metrics"]["status"] == "complete"
    par = compare_results(seq_result["_results"], s["_results"])
    assert par["identical"], par
    assert s["checksum"] == seq_result["checksum"]


def test_repeated_runs_are_deterministic(tmp_path):
    a = run(RunConfig(workers=3, max_seqs=30, run_dir=str(tmp_path / "a")))
    b = run(RunConfig(workers=2, max_seqs=30, run_dir=str(tmp_path / "b")))
    assert a["checksum"] == b["checksum"]


def test_transient_faults_are_retried_without_changing_output(seq_result,
                                                              tmp_path):
    s = run(RunConfig(workers=3, max_seqs=40, batch_size=7, inject_every=3,
                      run_dir=str(tmp_path)))
    m = s["metrics"]
    assert m["attempt_errors"] > 0 and m["tasks_failed"] == 0
    assert s["checksum"] == seq_result["checksum"]


def test_worker_kill_recovers_to_identical_output(seq_result, tmp_path):
    s = run(RunConfig(workers=3, max_seqs=40, batch_size=2, lease_s=1.0,
                      kill_worker=True, kill_at=0.2, run_dir=str(tmp_path),
                      sim_latency_ms=5.0))
    m = s["metrics"]
    assert m["kill"]["victim"] and m["status"] == "complete"
    assert m["tasks_redelivered"] >= 1 and m["tasks_failed"] == 0
    assert m["conflicting_writes"] == 0
    assert s["checksum"] == seq_result["checksum"]


def test_static_partition_strands_work_when_its_worker_dies(tmp_path):
    s = run(RunConfig(mode="static", workers=3, max_seqs=40, batch_size=2,
                      lease_s=1.0, kill_worker=True, kill_at=0.2,
                      sim_latency_ms=5.0, run_dir=str(tmp_path),
                      timeout_s=30))
    assert s["metrics"]["status"] == "stranded"
    assert s["metrics"]["tasks_done"] < s["metrics"]["tasks_total"]


def test_provenance_snapshots_are_persisted(tmp_path):
    s = run(RunConfig(workers=2, max_seqs=5, run_dir=str(tmp_path)))
    st = Store(str(tmp_path / "audit.db"))
    n = st.db.execute("SELECT COUNT(*) FROM snapshots").fetchone()[0]
    assert n >= 17
    row = st.db.execute("SELECT sha256, text FROM snapshots LIMIT 1").fetchone()
    import hashlib
    assert hashlib.sha256(row["text"].encode()).hexdigest() == row["sha256"]
