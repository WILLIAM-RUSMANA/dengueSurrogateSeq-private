"""Automated I1-I7 correctness invariant checker (§7.5).

Reads final state snapshots from every control node (`GET /v2/debug/state` or
`ControlNodeServer.debug_state()`) plus client-side ACK logs, and checks all
seven distributed-systems safety and completeness invariants:
  I1 — Completeness
  I2 — Logical uniqueness
  I3 — Scientific parity
  I4 — Log matching
  I5 — Election safety
  I6 — Fencing
  I7 — No acknowledged loss
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence


@dataclass
class InvariantReport:
    """Result of running I1-I7 invariant checks on a cluster snapshot."""

    all_passed: bool
    checks: dict[str, dict[str, Any]] = field(default_factory=dict)
    failures: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "all_passed": self.all_passed,
            "checks": dict(self.checks),
            "failures": list(self.failures),
        }


def _select_authoritative(alive_nodes: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not alive_nodes:
        return None
    return max(
        alive_nodes,
        key=lambda n: (
            int(n.get("last_applied", 0)),
            int(n.get("commit_index", 0)),
            1 if n.get("role") == "leader" else 0,
            str(n.get("node_id", "")),
        ),
    )


def _extract_failed_tasks(auth: dict[str, Any]) -> list[tuple[str, str]]:
    """Return [(task_id, last_error_str), ...] from failed_tasks and tasks_summary."""
    by_id: dict[str, str] = {}

    raw_failed = auth.get("failed_tasks")
    if isinstance(raw_failed, list):
        for i, item in enumerate(raw_failed):
            if isinstance(item, dict):
                tid = str(item.get("task_id", f"failed#{i}"))
                err = str(item.get("last_error") or "").strip()
                by_id[tid] = err
            else:
                by_id[str(item)] = ""
    elif isinstance(raw_failed, dict):
        for tid, val in raw_failed.items():
            if isinstance(val, dict):
                err = str(val.get("last_error") or "").strip()
            else:
                err = str(val or "").strip()
            by_id[str(tid)] = err

    summary = auth.get("tasks_summary")
    if isinstance(summary, dict):
        for tid, info in summary.items():
            if isinstance(info, dict) and info.get("status") == "failed":
                err = str(info.get("last_error") or "").strip()
                if str(tid) not in by_id or not by_id[str(tid)]:
                    by_id[str(tid)] = err
    elif isinstance(summary, list):
        for i, info in enumerate(summary):
            if isinstance(info, dict) and info.get("status") == "failed":
                tid = str(info.get("task_id", f"summary_failed#{i}"))
                err = str(info.get("last_error") or "").strip()
                if tid not in by_id or not by_id[tid]:
                    by_id[tid] = err

    return list(by_id.items())


def _extract_done_task_ids(auth: dict[str, Any]) -> set[str]:
    done_ids: set[str] = set()
    for tid in auth.get("acked_task_ids") or []:
        done_ids.add(str(tid))
    summary = auth.get("tasks_summary")
    if isinstance(summary, dict):
        for tid, info in summary.items():
            if isinstance(info, dict) and info.get("status") == "done":
                done_ids.add(str(tid))
    elif isinstance(summary, list):
        for info in summary:
            if isinstance(info, dict) and info.get("status") == "done" and "task_id" in info:
                done_ids.add(str(info["task_id"]))
    return done_ids


def check_invariants(
    node_states: Sequence[dict[str, Any]],
    client_ack_log: Iterable[str],
    reference_checksum: str | None = None,
    reference_results: dict[str, Any] | None = None,
) -> InvariantReport:
    """Verify all seven dsaudit v2 invariants (I1-I7) across control nodes."""
    nodes = list(node_states)
    alive_nodes = [n for n in nodes if n.get("alive", True)]
    auth = _select_authoritative(alive_nodes)

    checks: dict[str, dict[str, Any]] = {}
    failures: list[str] = []

    def record(code: str, name: str, passed: bool, detail: str, **extra: Any) -> None:
        entry = {"passed": passed, "name": name, "detail": detail, **extra}
        checks[code] = entry
        if not passed:
            failures.append(f"{code} ({name}): {detail}")

    # --------------------------------------------------------- I1: Completeness
    if auth is None:
        record("I1", "Completeness", False, "no alive control nodes available")
    else:
        counts = auth.get("counts") or {}
        pending = int(counts.get("pending", 0))
        claimed = int(counts.get("claimed", 0))
        blocked = int(counts.get("blocked", 0))
        done = int(counts.get("done", 0))
        failed = int(counts.get("failed", 0))
        total = int(counts.get("total", pending + claimed + blocked + done + failed))

        reasons: list[str] = []
        if pending != 0 or claimed != 0 or blocked != 0:
            reasons.append(
                f"incomplete tasks remain (pending={pending}, claimed={claimed}, blocked={blocked})"
            )
        if done + failed != total:
            reasons.append(f"done({done}) + failed({failed}) != total({total})")

        failed_entries = _extract_failed_tasks(auth)
        missing_error_ids = [tid for tid, err in failed_entries if not err]
        if missing_error_ids:
            reasons.append(f"failed tasks missing last_error: {missing_error_ids}")
        elif failed > 0 and len(failed_entries) < failed:
            reasons.append(
                f"{failed} failed task(s) recorded in counts but only "
                f"{len(failed_entries)} have recorded last_error"
            )

        if reasons:
            record(
                "I1",
                "Completeness",
                False,
                "; ".join(reasons),
                authoritative_node=auth.get("node_id"),
                counts=counts,
            )
        else:
            record(
                "I1",
                "Completeness",
                True,
                f"all {total} tasks terminal (done={done}, failed={failed}) on {auth.get('node_id')}",
                authoritative_node=auth.get("node_id"),
                counts=counts,
            )

    # --------------------------------------------------------- I2: Logical uniqueness
    if auth is None:
        record("I2", "Logical uniqueness", False, "no alive control nodes available")
    else:
        bad_conflicts = [
            (n.get("node_id"), int(n.get("conflicts", 0)))
            for n in alive_nodes
            if int(n.get("conflicts", 0)) != 0
        ]
        results_count = int(auth.get("results_count", 0))
        i2_reasons: list[str] = []
        if bad_conflicts:
            i2_reasons.append(f"non-zero conflicts detected: {bad_conflicts}")
        if results_count < 0:
            i2_reasons.append(f"invalid negative results_count={results_count}")
        if i2_reasons:
            record("I2", "Logical uniqueness", False, "; ".join(i2_reasons), results_count=results_count)
        else:
            record(
                "I2",
                "Logical uniqueness",
                True,
                f"conflicts=0 across {len(alive_nodes)} alive node(s), results_count={results_count}",
                results_count=results_count,
            )

    # --------------------------------------------------------- I3: Scientific parity
    expected_checksum = reference_checksum
    if expected_checksum is None and reference_results is not None:
        from dsaudit.coordinator import results_checksum

        expected_checksum = results_checksum(reference_results)

    if expected_checksum is None:
        record(
            "I3",
            "Scientific parity",
            True,
            "no reference checksum or reference results supplied (skipped)",
            skipped=True,
        )
    elif auth is None:
        record("I3", "Scientific parity", False, "no alive control nodes available")
    else:
        actual = auth.get("results_checksum")
        if actual == expected_checksum:
            record(
                "I3",
                "Scientific parity",
                True,
                f"results_checksum matches reference ({str(actual)[:16]}...)",
                expected=expected_checksum,
                actual=actual,
            )
        else:
            record(
                "I3",
                "Scientific parity",
                False,
                f"checksum mismatch: expected {expected_checksum}, got {actual}",
                expected=expected_checksum,
                actual=actual,
            )

    # --------------------------------------------------------- I4: Log matching
    if not alive_nodes:
        record("I4", "Log matching", False, "no alive control nodes available")
    else:
        by_applied: dict[int, list[tuple[str, str]]] = defaultdict(list)
        by_commit: dict[int, list[tuple[str, str]]] = defaultdict(list)
        commit_indices: dict[str, int] = {}

        for n in alive_nodes:
            nid = str(n.get("node_id", "?"))
            la = int(n.get("last_applied", 0))
            ci = int(n.get("commit_index", 0))
            commit_indices[nid] = ci
            if n.get("state_hash") is not None:
                by_applied[la].append((nid, str(n["state_hash"])))
            if n.get("log_digest") is not None:
                by_commit[ci].append((nid, str(n["log_digest"])))

        i4_errors: list[str] = []
        for idx, items in sorted(by_applied.items()):
            hashes = {h for _, h in items}
            if len(hashes) > 1:
                i4_errors.append(
                    f"state_hash mismatch at last_applied={idx}: {dict(items)}"
                )
        for idx, items in sorted(by_commit.items()):
            digests = {d for _, d in items}
            if len(digests) > 1:
                i4_errors.append(
                    f"log_digest mismatch at commit_index={idx}: {dict(items)}"
                )

        max_ci = max(commit_indices.values()) if commit_indices else 0
        lagging = [nid for nid, ci in commit_indices.items() if ci < max_ci]

        if i4_errors:
            record(
                "I4",
                "Log matching",
                False,
                "; ".join(i4_errors),
                lagging_nodes=lagging,
                commit_indices=commit_indices,
            )
        else:
            note = (
                f"all {len(alive_nodes)} alive nodes agree at equal indices"
                if not lagging
                else f"alive nodes agree at equal indices (catching up: {lagging})"
            )
            record(
                "I4",
                "Log matching",
                True,
                note,
                lagging_nodes=lagging,
                commit_indices=commit_indices,
            )

    # --------------------------------------------------------- I5: Election safety
    leaders_by_term: dict[int, set[str]] = defaultdict(set)
    for n in nodes:
        nid = str(n.get("node_id", "?"))
        for ev in n.get("events") or []:
            if isinstance(ev, dict) and ev.get("type") == "leader_elected":
                term = ev.get("term")
                leader_id = ev.get("node_id") or ev.get("leader_id") or nid
                if term is not None:
                    leaders_by_term[int(term)].add(str(leader_id))
        if n.get("role") == "leader" and n.get("term") is not None:
            leaders_by_term[int(n["term"])].add(nid)

    violated_terms = {
        term: sorted(leaders)
        for term, leaders in sorted(leaders_by_term.items())
        if len(leaders) > 1
    }
    if violated_terms:
        record(
            "I5",
            "Election safety",
            False,
            f"multiple leaders elected in same term: {violated_terms}",
            violated_terms=violated_terms,
        )
    else:
        record(
            "I5",
            "Election safety",
            True,
            f"at most one leader per term across {len(leaders_by_term)} observed term(s)",
            terms_checked=sorted(leaders_by_term),
        )

    # --------------------------------------------------------- I6: Fencing
    stale_fences: dict[str, int] = {}
    for n in nodes:
        nid = str(n.get("node_id", "?"))
        cnt = int(n.get("applied_stale_fences", 0))
        for ev in n.get("events") or []:
            if isinstance(ev, dict) and ev.get("type") in (
                "stale_fence_applied",
                "stale_nack_applied",
                "stale_renew_applied",
            ):
                cnt += 1
        if cnt > 0:
            stale_fences[nid] = cnt

    if stale_fences:
        record(
            "I6",
            "Fencing",
            False,
            f"stale NACK/RENEW applied on node(s): {stale_fences}",
            applied_stale_fences=stale_fences,
        )
    else:
        record(
            "I6",
            "Fencing",
            True,
            f"applied_stale_fences=0 across all {len(nodes)} node(s)",
        )

    # --------------------------------------------------------- I7: No acknowledged loss
    ack_list = [str(tid) for tid in client_ack_log]
    if auth is None:
        if ack_list:
            record("I7", "No acknowledged loss", False, "no alive control nodes to verify ACKs")
        else:
            record("I7", "No acknowledged loss", True, "no client ACKs logged")
    else:
        committed_acks = _extract_done_task_ids(auth)
        missing = [tid for tid in ack_list if tid not in committed_acks]
        if missing:
            record(
                "I7",
                "No acknowledged loss",
                False,
                f"{len(missing)} acknowledged task(s) missing from committed state: {missing[:10]}",
                missing_task_ids=missing,
            )
        else:
            record(
                "I7",
                "No acknowledged loss",
                True,
                f"all {len(ack_list)} client-acknowledged task(s) present in committed state",
            )

    return InvariantReport(
        all_passed=(len(failures) == 0),
        checks=checks,
        failures=failures,
    )
