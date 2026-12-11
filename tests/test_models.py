"""Tests for §6 analytical models, I1-I7 invariant checker, chaos faults/schedules,
Config E Celery baseline, and deployment/CI artifacts."""

from __future__ import annotations

import asyncio
import json
import math
import struct
import zlib
from pathlib import Path

import pytest

from baselines.celery_app import CELERY_CONFIG, run_celery_audit
from dsaudit.chaos.checker import InvariantReport, check_invariants
from dsaudit.chaos.faults import FaultInjector, corrupt_wal_record, load_schedule
from dsaudit.config import Versions
from dsaudit.coordinator import results_checksum
from dsaudit.models import (
    amdahl_fit,
    backup_duplicate_bound,
    consistent_hash_expected_remap,
    gustafson_speedup,
    optimal_granularity,
    quorum_availability,
    raft_commit_throughput,
    recovery_time_bounds,
    split_vote_probability,
    spurious_redelivery_prob,
    summarize_models,
)
from dsaudit.tasks import Dataset, build_manifest

REPO = Path(__file__).resolve().parent.parent


# ================================================================== §6 Models
class TestAnalyticalModels:
    def test_amdahl_fit_v1_calibration(self):
        res = amdahl_fit([1, 2, 4], [1.0, 1.89, 3.14])
        assert 0.06 <= res["f"] <= 0.095
        assert 10.5 <= res["s_inf"] <= 17.0
        assert len(res["predicted"]) == 3
        assert res["r2"] > 0.99

    def test_amdahl_fit_exact_synthetic(self):
        true_f = 0.12
        ps = [1, 2, 4, 8, 16, 32]
        ss = [1.0 / (true_f + (1.0 - true_f) / p) for p in ps]
        res = amdahl_fit(ps, ss)
        assert abs(res["f"] - true_f) < 1e-6
        assert abs(res["s_inf"] - (1.0 / true_f)) < 1e-4
        assert res["r2"] > 0.999999

    def test_gustafson_speedup(self):
        assert math.isclose(gustafson_speedup(4, 0.1), 4 - 0.1 * 3)
        vals = gustafson_speedup([1, 2, 4, 8], 0.1)
        assert vals == [pytest.approx(1.0), pytest.approx(1.9), pytest.approx(3.7), pytest.approx(7.3)]

    def test_optimal_granularity_v1_calibration(self):
        # §6.2: N=2062, t=0.6ms, c=6ms, p=4 -> b* ~= 70 (exact ~71.8)
        res = optimal_granularity(N=2062, t=0.0006, c=0.006, p=4)
        assert 65.0 <= res["b_star"] <= 78.0
        predict = res["predict"]
        assert math.isclose(predict(res["b_star"]), res["t_min"], rel_tol=1e-9)
        for b in (1, 5, 25, 100, 500):
            assert predict(b) >= res["t_min"] - 1e-12

    def test_recovery_time_bounds(self):
        b = recovery_time_bounds(L=3.0, T_x=0.5, T_redo=0.4, T_e_min=0.15, T_e_max=0.30, rtt=0.005)
        assert math.isclose(b["worker_upper_s"], 3.0 + 0.5 + 0.4)
        assert math.isclose(b["worker_expected_s"], 1.5 + 0.25 + 0.4)
        # Default grace G == L
        assert math.isclose(b["leader_upper_s"], 0.30 + 0.005 + 3.0)
        assert math.isclose(b["leader_election_upper_s"], 0.305)
        # Custom grace
        b2 = recovery_time_bounds(L=3.0, T_x=0.5, T_redo=0.4, grace=1.0)
        assert math.isclose(b2["leader_upper_s"], 0.30 + 0.005 + 1.0)

    def test_split_vote_probability(self):
        res = split_vote_probability(n_candidates=3, rtt_s=0.005, timeout_window_s=0.15, trials=20000, seed=42)
        expected = 1.0 - (1.0 - 0.005 / 0.15) ** 3
        assert math.isclose(res["analytic"], expected, rel_tol=1e-9)
        assert abs(res["monte_carlo"] - res["analytic"]) < 0.015
        # Higher RTT increases split-vote probability
        high_rtt = split_vote_probability(n_candidates=3, rtt_s=0.050, timeout_window_s=0.15, trials=5000, seed=42)
        assert high_rtt["analytic"] > res["analytic"]
        # Single candidate never splits
        single = split_vote_probability(n_candidates=1, rtt_s=0.050)
        assert single["analytic"] == 0.0
        assert single["monte_carlo"] == 0.0

    def test_quorum_availability(self):
        a1 = quorum_availability(1, 0.05)
        a3 = quorum_availability(3, 0.05)
        a5 = quorum_availability(5, 0.05)
        assert a5 > a3 > a1
        assert math.isclose(a1, 0.95)
        assert math.isclose(a3, 0.95**3 + 3 * 0.05 * 0.95**2)
        assert math.isclose(a5, 0.95**5 + 5 * 0.05 * 0.95**4 + 10 * (0.05**2) * 0.95**3)

    def test_consistent_hash_expected_remap(self):
        for m in (3, 5, 10):
            r = consistent_hash_expected_remap(m)
            assert math.isclose(r["consistent_hash"], 1.0 / m)
            assert math.isclose(r["modulo"], (m - 1) / m)
            assert r["consistent_hash"] < r["modulo"]

    def test_raft_commit_throughput(self):
        t_b1 = raft_commit_throughput(B=1, rtt_s=0.005, t_fsync_s=0.002)
        t_b64 = raft_commit_throughput(B=64, rtt_s=0.005, t_fsync_s=0.002)
        t_high_rtt = raft_commit_throughput(B=64, rtt_s=0.050, t_fsync_s=0.002)
        assert math.isclose(t_b64, 64.0 * t_b1)
        assert t_high_rtt < t_b64

    def test_duplicates_models(self):
        p_low = spurious_redelivery_prob(lease_s=3.0, renew_interval_s=1.0, jitter_mean_s=0.02, jitter_std_s=0.01)
        p_high = spurious_redelivery_prob(lease_s=3.0, renew_interval_s=1.0, jitter_mean_s=1.9, jitter_std_s=0.2)
        assert p_low < 1e-6
        assert p_high > 0.25
        assert backup_duplicate_bound(0) == 0
        assert backup_duplicate_bound(3) == 3

    def test_summarize_models_serializable(self):
        summary = summarize_models()
        blob = json.dumps(summary)
        assert "amdahl_v1" in summary
        assert "quorum_availability" in summary
        assert "A(5)" in summary["quorum_availability"]["q=0.05"]
        assert len(blob) > 200


# ================================================================== I1-I7 Checker
def _healthy_cluster_states(ref_checksum: str = "abc123") -> list[dict]:
    base_events = [
        {"type": "leader_elected", "term": 1, "node_id": "ctl-1"},
        {"type": "leader_elected", "term": 2, "node_id": "ctl-2"},
    ]
    return [
        {
            "node_id": "ctl-1",
            "alive": True,
            "role": "follower",
            "term": 2,
            "commit_index": 20,
            "last_applied": 20,
            "log_digest": "loghash20",
            "state_hash": "statehash20",
            "events": list(base_events),
            "counts": {"pending": 0, "claimed": 0, "blocked": 0, "done": 3, "failed": 0, "total": 3},
            "tasks_summary": {
                "t1": {"status": "done"},
                "t2": {"status": "done"},
                "t3": {"status": "done"},
            },
            "results_count": 3,
            "results_checksum": ref_checksum,
            "conflicts": 0,
            "late_acks": 0,
            "rejected_nacks": 1,
            "rejected_renews": 1,
            "acked_task_ids": ["t1", "t2", "t3"],
            "applied_stale_fences": 0,
            "failed_tasks": [],
        },
        {
            "node_id": "ctl-2",
            "alive": True,
            "role": "leader",
            "term": 2,
            "commit_index": 20,
            "last_applied": 20,
            "log_digest": "loghash20",
            "state_hash": "statehash20",
            "events": list(base_events),
            "counts": {"pending": 0, "claimed": 0, "blocked": 0, "done": 3, "failed": 0, "total": 3},
            "tasks_summary": {
                "t1": {"status": "done"},
                "t2": {"status": "done"},
                "t3": {"status": "done"},
            },
            "results_count": 3,
            "results_checksum": ref_checksum,
            "conflicts": 0,
            "late_acks": 0,
            "rejected_nacks": 0,
            "rejected_renews": 0,
            "acked_task_ids": ["t1", "t2", "t3"],
            "applied_stale_fences": 0,
            "failed_tasks": [],
        },
        {
            "node_id": "ctl-3",
            "alive": True,
            "role": "follower",
            "term": 2,
            "commit_index": 18,
            "last_applied": 18,
            "log_digest": "loghash18",
            "state_hash": "statehash18",
            "events": list(base_events),
            "counts": {"pending": 1, "claimed": 0, "blocked": 0, "done": 2, "failed": 0, "total": 3},
            "tasks_summary": {"t1": {"status": "done"}, "t2": {"status": "done"}},
            "results_count": 2,
            "results_checksum": "older",
            "conflicts": 0,
            "late_acks": 0,
            "rejected_nacks": 0,
            "rejected_renews": 0,
            "acked_task_ids": ["t1", "t2"],
            "applied_stale_fences": 0,
            "failed_tasks": [],
        },
    ]


class TestInvariantChecker:
    def test_all_invariants_pass(self):
        ref_res = {"k1": {"v": 1}, "k2": {"v": 2}}
        cs = results_checksum(ref_res)
        states = _healthy_cluster_states(ref_checksum=cs)
        rep = check_invariants(states, ["t1", "t2", "t3"], reference_results=ref_res)
        assert isinstance(rep, InvariantReport)
        assert rep.all_passed is True
        assert rep.failures == []
        assert set(rep.checks) == {"I1", "I2", "I3", "I4", "I5", "I6", "I7"}
        assert rep.checks["I4"]["lagging_nodes"] == ["ctl-3"]
        d = rep.to_dict()
        assert d["all_passed"] is True

    def test_i1_completeness_failure_pending_and_missing_error(self):
        states = _healthy_cluster_states()
        for n in states[:2]:
            n["counts"] = {"pending": 1, "claimed": 0, "blocked": 0, "done": 2, "failed": 0, "total": 3}
        rep = check_invariants(states, ["t1", "t2"], reference_checksum="abc123")
        assert rep.all_passed is False
        assert rep.checks["I1"]["passed"] is False
        assert any(f.startswith("I1") for f in rep.failures)

        # Failed task without last_error must also fail I1
        states2 = _healthy_cluster_states()
        for n in states2[:2]:
            n["counts"] = {"pending": 0, "claimed": 0, "blocked": 0, "done": 2, "failed": 1, "total": 3}
            n["failed_tasks"] = [{"task_id": "t3", "last_error": ""}]
        rep2 = check_invariants(states2, ["t1", "t2"], reference_checksum="abc123")
        assert rep2.all_passed is False
        assert rep2.checks["I1"]["passed"] is False

    def test_i2_logical_uniqueness_failure(self):
        states = _healthy_cluster_states()
        states[1]["conflicts"] = 2
        rep = check_invariants(states, ["t1", "t2", "t3"], reference_checksum="abc123")
        assert rep.all_passed is False
        assert rep.checks["I2"]["passed"] is False

    def test_i3_scientific_parity_failure(self):
        states = _healthy_cluster_states(ref_checksum="actual_hash")
        rep = check_invariants(states, ["t1", "t2", "t3"], reference_checksum="expected_hash")
        assert rep.all_passed is False
        assert rep.checks["I3"]["passed"] is False

    def test_i4_log_matching_failure(self):
        # Divergent state_hash at equal last_applied
        states = _healthy_cluster_states()
        states[0]["state_hash"] = "corrupted_state"
        rep = check_invariants(states, ["t1", "t2", "t3"], reference_checksum="abc123")
        assert rep.all_passed is False
        assert rep.checks["I4"]["passed"] is False

        # Divergent log_digest at equal commit_index
        states2 = _healthy_cluster_states()
        states2[0]["log_digest"] = "divergent_log"
        rep2 = check_invariants(states2, ["t1", "t2", "t3"], reference_checksum="abc123")
        assert rep2.all_passed is False
        assert rep2.checks["I4"]["passed"] is False

    def test_i5_election_safety_failure(self):
        states = _healthy_cluster_states()
        # Dead node logs a second leader elected in term 2 -> must STILL fail I5!
        states[2]["alive"] = False
        states[2]["events"].append({"type": "leader_elected", "term": 2, "node_id": "ctl-3"})
        rep = check_invariants(states, ["t1", "t2", "t3"], reference_checksum="abc123")
        assert rep.all_passed is False
        assert rep.checks["I5"]["passed"] is False
        assert 2 in rep.checks["I5"]["violated_terms"]

    def test_i6_fencing_failure(self):
        states = _healthy_cluster_states()
        states[0]["applied_stale_fences"] = 1
        rep = check_invariants(states, ["t1", "t2", "t3"], reference_checksum="abc123")
        assert rep.all_passed is False
        assert rep.checks["I6"]["passed"] is False

    def test_i7_no_acknowledged_loss_failure(self):
        states = _healthy_cluster_states()
        rep = check_invariants(states, ["t1", "t2", "t3", "t_lost"], reference_checksum="abc123")
        assert rep.all_passed is False
        assert rep.checks["I7"]["passed"] is False
        assert "t_lost" in rep.checks["I7"]["missing_task_ids"]


# ================================================================== Chaos Faults & Schedule
class _DummyFilter:
    def __init__(self):
        self.isolated: set[str] = set()
        self.blocked_pairs: set[tuple[str, str]] = set()
        self.delay_ms: float = 0.0
        self.loss_prob: float = 0.0

    def heal(self):
        self.isolated.clear()
        self.blocked_pairs.clear()
        self.delay_ms = 0.0
        self.loss_prob = 0.0


class _DummyServer:
    def __init__(self, node_id: str):
        self.node_id = node_id
        self.running = True

    async def stop(self):
        self.running = False

    async def start(self):
        self.running = True


class TestChaosFaultsAndSchedule:
    def test_load_tier1_schedule_has_all_12_scenarios(self):
        sched = load_schedule(REPO / "dsaudit" / "chaos" / "schedules" / "tier1_faults.yaml")
        assert sched["schedule"] == "tier1_faults"
        scenarios = sched["scenarios"]
        assert len(scenarios) == 12
        ids = {s["id"] for s in scenarios}
        expected_ids = {
            "kill_one_worker",
            "kill_half_workers_one_host",
            "pause_worker_2L",
            "kill_follower",
            "kill_leader_during_ack_burst",
            "partition_leader_from_majority",
            "partition_one_worker_host",
            "kill_two_of_three_ctl",
            "kill_cache_shard",
            "leader_clock_skew_500ms",
            "netem_5pct_loss_50ms_delay",
            "corrupt_wal_record_on_disk",
        }
        assert ids == expected_ids
        for sc in scenarios:
            assert sc["repeats"] >= 5
            assert len(sc["seeds"]) >= 5
            assert sc["invariants"] == ["I1", "I2", "I3", "I4", "I5", "I6", "I7"]
            assert isinstance(sc["pass_criteria"], str) and len(sc["pass_criteria"]) > 10

    def test_corrupt_wal_record_breaks_crc_for_target_record_only(self, tmp_path: Path):
        # Build a 3-record WAL using >II (length, crc32) + payload framing
        records = [b'{"term":1,"idx":1,"cmd":"SUBMIT"}', b'{"term":1,"idx":2,"cmd":"CLAIM"}', b'{"term":1,"idx":3,"cmd":"ACK"}']
        wal_path = tmp_path / "raft.log"
        raw = bytearray()
        for payload in records:
            crc = zlib.crc32(payload) & 0xFFFFFFFF
            raw.extend(struct.pack(">II", len(payload), crc))
            raw.extend(payload)
        wal_path.write_bytes(bytes(raw))

        offset = corrupt_wal_record(wal_path, record_index=-1)
        corrupted = wal_path.read_bytes()
        assert len(corrupted) == len(raw)
        assert corrupted[offset] == (raw[offset] ^ 0xFF)

        # Verify record 0 and 1 still pass CRC32, while record 2 fails CRC32
        off = 0
        crc_ok = []
        for _ in range(3):
            length, stored_crc = struct.unpack_from(">II", corrupted, off)
            payload = corrupted[off + 8 : off + 8 + length]
            crc_ok.append((zlib.crc32(payload) & 0xFFFFFFFF) == stored_crc)
            off += 8 + length
        assert crc_ok == [True, True, False]

    def test_corrupt_wal_record_dslg_format_and_raft_fault_filter(self, tmp_path: Path):
        # Verify exact compatibility with dsaudit/raft/log.py b"DSLG" WAL framing
        records = [b'{"index":1,"term":1,"command":"a"}', b'{"index":2,"term":1,"command":"b"}']
        wal_path = tmp_path / "raft_dslg.log"
        raw = bytearray()
        for payload in records:
            crc = zlib.crc32(payload) & 0xFFFFFFFF
            raw.extend(b"DSLGJ" + struct.pack(">II", len(payload), crc) + payload)
        wal_path.write_bytes(bytes(raw))

        offset = corrupt_wal_record(wal_path, record_index=-1)
        corrupted = wal_path.read_bytes()
        assert corrupted[offset] == (raw[offset] ^ 0xFF)
        # First record stays intact, second record CRC fails
        l0, c0 = struct.unpack_from(">II", corrupted, 5)
        p0 = corrupted[13 : 13 + l0]
        assert (zlib.crc32(p0) & 0xFFFFFFFF) == c0
        off1 = 13 + l0
        l1, c1 = struct.unpack_from(">II", corrupted, off1 + 5)
        p1 = corrupted[off1 + 13 : off1 + 13 + l1]
        assert (zlib.crc32(p1) & 0xFFFFFFFF) != c1

        # Verify FaultInjector integrates cleanly with dsaudit.raft.rpc.FaultFilter
        from dsaudit.raft.rpc import FaultFilter

        flt = FaultFilter(seed=42)
        fi = FaultInjector(mode="local", seed=42)
        fi.partition_groups(flt, ["ctl-1"], ["ctl-2", "ctl-3"])
        assert flt.should_drop("ctl-1", "ctl-2") is True
        assert flt.should_drop("ctl-2", "ctl-3") is False
        fi.heal(flt)
        assert flt.should_drop("ctl-1", "ctl-2") is False
        fi.partition_node(flt, "ctl-1")
        assert flt.should_drop("ctl-1", "ctl-3") is True
        fi.heal(flt)
        fi.inject_netem(flt, delay_ms=25.0, loss_prob=0.0)
        assert math.isclose(flt.get_delay_s("ctl-1", "ctl-2"), 0.025)

    def test_fault_injector_local_and_docker_helpers(self, tmp_path: Path):
        async def _run():
            fi = FaultInjector(mode="local", seed=7)
            srv = _DummyServer("ctl-1")
            await fi.kill_node(srv)
            assert srv.running is False

            restarted = await fi.restart_node(lambda: _DummyServer("ctl-1"))
            assert restarted.running is True

            # Pause worker (run-gate initially set)
            gate = asyncio.Event()
            gate.set()
            await fi.pause_worker(gate, 0.02)
            assert gate.is_set() is True

            # Kill worker task
            async def sleeper():
                await asyncio.sleep(10)

            wt = asyncio.create_task(sleeper())
            await fi.kill_worker(wt)
            assert wt.cancelled()

            # Partition, netem, heal, clock skew
            flt = _DummyFilter()
            fi.partition_node(flt, "ctl-1")
            assert "ctl-1" in flt.isolated
            fi.partition_groups(flt, ["ctl-1"], ["ctl-2", "ctl-3"])
            assert ("ctl-1", "ctl-2") in flt.blocked_pairs
            fi.inject_netem(flt, delay_ms=50.0, loss_prob=0.05)
            assert flt.delay_ms == 50.0 and flt.loss_prob == 0.05
            fi.heal(flt)
            assert not flt.isolated and not flt.blocked_pairs and flt.delay_ms == 0.0

            clock_box = {"skew_s": 0.0}
            fi.inject_clock_skew(clock_box, 0.5)
            assert clock_box["skew_s"] == 0.5

        asyncio.run(_run())

        # Docker command builders
        fi_docker = FaultInjector(mode="docker", seed=1)
        assert fi_docker.docker_kill_cmd("dsaudit-ctl-1") == ["docker", "kill", "-s", "SIGKILL", "dsaudit-ctl-1"]
        stop_cmd, cont_cmd = fi_docker.docker_pause_cmds("dsaudit-worker-1")
        assert "SIGSTOP" in stop_cmd and "SIGCONT" in cont_cmd
        disc, conn = fi_docker.docker_partition_cmds("dsaudit-net", "dsaudit-ctl-1")
        assert disc[2] == "disconnect" and conn[2] == "connect"
        netem = fi_docker.netem_cmd("dsaudit-ctl-1", delay_ms=50, loss_pct=5)
        assert "netem" in netem and "50ms" in netem and "5%" in netem
        ipt = fi_docker.iptables_drop_cmd("dsaudit-ctl-1", "10.0.0.2")
        assert "iptables" in ipt and "DROP" in ipt
        env = fi_docker.faketime_env(0.5)
        assert "libfaketime.so.1" in env["LD_PRELOAD"]
        assert env["FAKETIME"] == "+0.500s"
        rec = fi_docker.run_docker_cmd(netem, execute=False)
        assert rec["action"] == "docker_cmd_dry_run"


# ================================================================== Config E & Deploy Artifacts
class TestBaselineAndDeployArtifacts:
    def test_celery_config_properties(self):
        assert CELERY_CONFIG["task_acks_late"] is True
        assert CELERY_CONFIG["task_reject_on_worker_lost"] is True
        assert CELERY_CONFIG["worker_prefetch_multiplier"] == 1
        assert CELERY_CONFIG["task_queue_arguments"] == {"x-queue-type": "quorum"}
        assert "redis://" in CELERY_CONFIG["result_backend"]
        assert CELERY_CONFIG["task_queues_spec"][0]["queue_arguments"] == {"x-queue-type": "quorum"}

    def test_celery_eager_parity_smoke(self):
        ds = Dataset(max_seqs=1)
        tasks = build_manifest(Versions(), ds, batch_size=5, kinds=("provenance",))[:3]
        out = run_celery_audit(tasks, cfg={"max_seqs": 1}, eager=True)
        assert out["config"] == "E"
        assert out["tasks_done"] == 3
        assert out["conflicts"] == 0
        assert len(out["checksum"]) == 64

    def test_deploy_baseline_makefile_ci_files_exist_and_valid(self):
        expected_files = [
            REPO / "baselines" / "compose.celery.yml",
            REPO / "deploy" / "Dockerfile",
            REPO / "deploy" / "compose.ctl.yml",
            REPO / "deploy" / "compose.worker.yml",
            REPO / "deploy" / "compose.cache.yml",
            REPO / "deploy" / "compose.local-3node.yml",
            REPO / "deploy" / "hosts.yaml",
            REPO / "Makefile",
            REPO / ".github" / "workflows" / "ci.yml",
        ]
        for path in expected_files:
            assert path.exists(), f"Missing expected artifact: {path}"
            assert path.stat().st_size > 100, f"Artifact unexpectedly small: {path}"

        dockerfile = (REPO / "deploy" / "Dockerfile").read_text(encoding="utf-8")
        for tok in ("python:3.12-slim", "mafft", "iproute2", "iptables", "faketime", "chrony", "ROLE"):
            assert tok in dockerfile

        local_compose = load_schedule(REPO / "deploy" / "compose.local-3node.yml")
        svcs = local_compose["services"]
        for name in ("ctl-1", "ctl-2", "ctl-3", "cache-1", "cache-2", "cache-3", "worker-1", "worker-2", "worker-3"):
            assert name in svcs
            assert "NET_ADMIN" in svcs[name]["cap_add"]

        celery_compose = load_schedule(REPO / "baselines" / "compose.celery.yml")
        for name in ("rabbitmq-1", "rabbitmq-2", "rabbitmq-3", "redis-backend", "celery-worker"):
            assert name in celery_compose["services"]

        hosts = load_schedule(REPO / "deploy" / "hosts.yaml")
        assert len(hosts["hosts"]) == 3

        makefile = (REPO / "Makefile").read_text(encoding="utf-8")
        for target in (
            "test:",
            "test-v2:",
            "verify-v2:",
            "bench-v2:",
            "bench-all:",
            "docker-build:",
            "docker-up-local:",
            "docker-down-local:",
        ):
            assert target in makefile

        ci_text = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        assert "pytest" in ci_text
        assert "pull_request" in ci_text
