"""Deterministic Raft-replicated control-plane state machine for dsaudit v2.

Ports v1's SQLite store semantics (submit, claim, ack, nack, lease expiry,
retry with exponential backoff, dead-lettering, atomic result upsert + snapshot
persistence) to a 100% pure, deterministic in-memory state machine driven by
Raft log entries.

Strict determinism guarantees:
- NEVER reads the wall clock (`time.time()`), randomness, or disk inside `apply()`.
- Every timestamp (`now`) is stamped once by the Raft leader into the command.
- Every collection iteration order is deterministic (sorted keys or monotonic `seq`).
- `NACK` and `RENEW` are strictly fenced by `(term, lease_seq)`.
- `ACK` is atomic (snapshots + results + attempt log + task completion + DAG release).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import zlib
from typing import Any

from ..store import SCHEMA, canonical, sha


# ---------------------------------------------------------------- validation
class CommandError(ValueError):
    """A command is malformed and must never be applied."""


_SCALAR = (str, int, float, bool, type(None))


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _need_num(d: dict, field: str, *, optional: bool = False) -> None:
    if field not in d or d[field] is None:
        if optional:
            return
        raise CommandError(f"missing numeric field {field!r}")
    if not _is_num(d[field]):
        raise CommandError(f"field {field!r} must be a finite number, got {d[field]!r}")


def _need_present(d: dict, field: str) -> None:
    if field not in d or d[field] is None:
        raise CommandError(f"missing field {field!r}")


def _need_token(v: Any, where: str) -> None:
    if v is None:
        return
    if not isinstance(v, (list, tuple)) or len(v) != 2 or not all(_is_num(x) for x in v):
        raise CommandError(f"{where}: token must be null or [term, lease_seq], got {v!r}")


def _need_list(d: dict, field: str) -> list:
    v = d.get(field)
    if v is None:
        return []
    if not isinstance(v, list):
        raise CommandError(f"field {field!r} must be a list")
    return v


def _need_json(v: Any, where: str) -> None:
    try:
        json.dumps(v, sort_keys=True, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise CommandError(f"{where}: not canonical JSON ({exc})") from exc


def _check_log(log: Any, where: str) -> None:
    if log is None:
        return
    if not isinstance(log, dict):
        raise CommandError(f"{where}: log must be an object")
    for f in ("started", "finished", "attempt", "cache_hits", "cache_misses",
              "cache_stale", "cache_s", "upstream_requests"):
        _need_num(log, f, optional=True)


def validate_command(command: Any) -> None:
    """Raise ``CommandError`` unless ``command`` can be applied without error.

    Pure and deterministic. The API calls it before proposing (so a bad request
    gets HTTP 400 and never enters the log), and ``apply()`` calls it again so a
    malformed entry that does reach the log is rejected identically on every
    replica instead of raising and stalling the apply loop.
    """
    if not isinstance(command, dict):
        raise CommandError("command must be an object")
    op = command.get("op")
    _need_json(command, f"{op}")

    if op == "NOOP":
        _need_num(command, "now", optional=True)
        _need_num(command, "grace_s", optional=True)
    elif op == "SUBMIT":
        _need_num(command, "now", optional=True)
        if command.get("reset") is not None and not isinstance(command["reset"], bool):
            raise CommandError("field 'reset' must be a boolean")
        for f in ("versions", "config"):
            if command.get(f) is not None and not isinstance(command[f], dict):
                raise CommandError(f"field {f!r} must be an object")
        for i, raw in enumerate(_need_list(command, "tasks")):
            where = f"tasks[{i}]"
            if not isinstance(raw, dict):
                raise CommandError(f"{where} must be an object")
            _need_present(raw, "task_id")
            _need_present(raw, "kind")
            payload = raw.get("payload", {})
            if isinstance(payload, str):
                try:
                    json.loads(payload)
                except ValueError as exc:
                    raise CommandError(f"{where}.payload is not valid JSON") from exc
            if raw.get("depends_on") is not None and not isinstance(raw["depends_on"], list):
                raise CommandError(f"{where}.depends_on must be a list")
            _need_num(raw, "partition", optional=True)
            _need_num(raw, "priority", optional=True)
    elif op == "CLAIM":
        _need_present(command, "worker")
        _need_num(command, "now")
        _need_num(command, "n", optional=True)
        _need_num(command, "partition", optional=True)
        _need_num(command, "lease_ms", optional=True)
        for k in _need_list(command, "preferred_keys"):
            if not isinstance(k, _SCALAR):
                raise CommandError("preferred_keys must contain scalars")
    elif op == "RENEW":
        _need_num(command, "now")
        _need_num(command, "lease_ms", optional=True)
        for i, item in enumerate(_need_list(command, "leases")):
            if not isinstance(item, dict):
                raise CommandError(f"leases[{i}] must be an object")
            _need_present(item, "task_id")
            _need_token(item.get("token"), f"leases[{i}]")
    elif op == "ACK":
        _need_present(command, "task_id")
        _need_num(command, "now")
        _need_token(command.get("token"), "ACK")
        for i, r in enumerate(_need_list(command, "results")):
            where = f"results[{i}]"
            if not isinstance(r, dict):
                raise CommandError(f"{where} must be an object")
            if r.get("key") is None and r.get("logical_key") is None:
                raise CommandError(f"{where} needs 'key' or 'logical_key'")
            if "data" not in r:
                raise CommandError(f"{where} is missing 'data'")
        for i, s in enumerate(_need_list(command, "snapshots")):
            where = f"snapshots[{i}]"
            if not isinstance(s, dict):
                raise CommandError(f"{where} must be an object")
            for f in ("accession_version", "sha256", "source_id", "text"):
                _need_present(s, f)
            _need_num(s, "retrieved_at", optional=True)
        _check_log(command.get("log"), "ACK")
    elif op == "NACK":
        _need_present(command, "task_id")
        _need_num(command, "now")
        _need_token(command.get("token"), "NACK")
        _need_num(command, "max_attempts", optional=True)
        _need_num(command, "backoff_base", optional=True)
        _check_log(command.get("log"), "NACK")
    elif op == "EXPIRE":
        _need_num(command, "now")
        for f in ("max_attempts", "leader_term", "grace_s"):
            _need_num(command, f, optional=True)
    elif op == "ISSUE_BACKUP":
        _need_present(command, "task_id")
        _need_present(command, "worker")
        _need_num(command, "now")
        _need_num(command, "lease_ms", optional=True)
    elif op == "REGISTER_WORKER":
        _need_present(command, "worker_id")
        _need_num(command, "pid", optional=True)
        _need_num(command, "now", optional=True)
    else:
        raise CommandError(f"unknown op {op!r}")


class AuditStateMachine:
    """Pure deterministic replicated task-queue and provenance state machine."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.last_applied_index: int = 0
        self.last_applied_term: int = 0
        self.next_seq: int = 0
        self.lease_seq: int = 0

        self.tasks: dict[str, dict[str, Any]] = {}
        self.runs: dict[str, dict[str, Any]] = {}
        self.results: dict[str, dict[str, Any]] = {}
        self.snapshots: dict[str, dict[str, Any]] = {}
        self.task_log: list[dict[str, Any]] = []
        self.task_outputs: dict[str, Any] = {}
        self.workers: dict[str, dict[str, Any]] = {}
        self.meta: dict[str, Any] = {}

        # Leader failover grace tracking (stringified term keys for exact JSON round-trip)
        self.term_first_seen: dict[str, float] = {}
        self.term_grace_until: dict[str, float] = {}

        # Per-kind runtime statistics for straggler detection: kind -> {count, sum_dur, sum_dur_sq}
        self.kind_stats: dict[str, dict[str, float | int]] = {}

        # Correctness, fencing, and redelivery counters
        self.late_acks: int = 0
        self.rejected_nacks: int = 0
        self.rejected_renews: int = 0
        self.expired_redeliveries: int = 0
        self.backup_leases_issued: int = 0
        self.applied_stale_fences: int = 0  # Invariant I6: MUST always remain 0
        self.rejected_commands: int = 0  # malformed log entries rejected by apply()
        self.acked_task_ids: list[str] = []
        self._acked_set: set[str] = set()
        self.fencing_events: list[dict[str, Any]] = []

    # -------------------------------------------------------------- Raft SM API
    def apply(self, command: dict[str, Any], index: int = 0, term: int = 1) -> dict[str, Any]:
        """Apply one committed Raft log entry deterministically."""
        if index > self.last_applied_index:
            self.last_applied_index = index
        if term > self.last_applied_term:
            self.last_applied_term = term

        # apply() must be total: an exception here would recur on every replica
        # at the same index and stall the cluster forever. Malformed entries are
        # rejected deterministically instead (same outcome on every replica).
        try:
            validate_command(command)
        except CommandError as exc:
            return self._reject(command, index, term, f"invalid_command: {exc}")

        handlers = {
            "NOOP": self._apply_noop,
            "SUBMIT": self._apply_submit,
            "CLAIM": self._apply_claim,
            "RENEW": self._apply_renew,
            "ACK": self._apply_ack,
            "NACK": self._apply_nack,
            "EXPIRE": self._apply_expire,
            "ISSUE_BACKUP": self._apply_issue_backup,
            "REGISTER_WORKER": self._apply_register_worker,
        }
        try:
            return handlers[command["op"]](command, index, term)
        except Exception as exc:  # backstop; validate_command should prevent this
            return self._reject(
                command, index, term, f"apply_error: {type(exc).__name__}: {exc}"
            )

    def _reject(
        self, command: Any, index: int, term: int, error: str
    ) -> dict[str, Any]:
        self.rejected_commands += 1
        op = command.get("op") if isinstance(command, dict) else None
        self.fencing_events.append(
            {
                "op": str(op),
                "reason": "rejected_command",
                "error": error[:500],
                "index": index,
                "term": term,
            }
        )
        return {"ok": False, "rejected": True, "error": error[:500]}

    def _apply_noop(self, command: dict[str, Any], index: int, term: int) -> dict[str, Any]:
        tkey = str(term)
        if "now" in command and command["now"] is not None:
            now = float(command["now"])
            grace_s = float(command.get("grace_s", 3.0))
            if tkey not in self.term_first_seen:
                self.term_first_seen[tkey] = now
            if tkey not in self.term_grace_until:
                self.term_grace_until[tkey] = now + grace_s
        return {"ok": True}

    def _apply_submit(self, command: dict[str, Any], index: int, term: int) -> dict[str, Any]:
        run_id = str(command.get("run_id") or "default")
        now = float(command.get("now", 0.0))
        versions = _deep_copy(command.get("versions") or {})
        config = _deep_copy(command.get("config") or {})

        # `reset` clears the previous audit's work in the SAME log entry that
        # inserts the new tasks, so every replica sees one atomic transition and
        # the run really starts from nothing (used by the dashboard, which runs
        # the audit fresh each time instead of reusing earlier results).
        # Deliberately kept: Raft bookkeeping (last_applied_*), `lease_seq` —
        # fencing tokens must never go backwards, or a lease issued before the
        # reset could be replayed — registered workers, and
        # `applied_stale_fences`, which is a safety invariant that must stay 0
        # for the life of the cluster rather than be zeroed on demand.
        if bool(command.get("reset")):
            self.tasks = {}
            self.runs = {}
            self.results = {}
            self.snapshots = {}
            self.task_log = []
            self.task_outputs = {}
            self.kind_stats = {}
            self.acked_task_ids = []
            self._acked_set = set()
            self.fencing_events = []
            self.late_acks = 0
            self.rejected_nacks = 0
            self.rejected_renews = 0
            self.expired_redeliveries = 0
            self.backup_leases_issued = 0

        run = self.runs.get(run_id)
        if run is None:
            run = {
                "run_id": run_id,
                "versions": versions,
                "config": config,
                "submitted_at": now,
                "task_ids": [],
            }
            self.runs[run_id] = run
        else:
            if versions and not run["versions"]:
                run["versions"] = versions
            if config and not run["config"]:
                run["config"] = config

        if config or versions:
            self.meta["config"] = {**config, "versions": versions}

        inserted = 0
        for raw in command.get("tasks") or []:
            tid = str(raw["task_id"])
            if tid in self.tasks:
                continue

            self.next_seq += 1
            raw_payload = raw.get("payload", {})
            if isinstance(raw_payload, str):
                payload = json.loads(raw_payload)
            else:
                payload = _deep_copy(raw_payload)

            deps = [str(d) for d in (raw.get("depends_on") or [])]
            if deps and not all(
                d in self.tasks and self.tasks[d]["state"] == "done" for d in deps
            ):
                state = "blocked"
            else:
                state = "pending"

            part = raw.get("partition")
            self.tasks[tid] = {
                "seq": self.next_seq,
                "task_id": tid,
                "run_id": run_id,
                "kind": str(raw["kind"]),
                "payload": payload,
                "partition": int(part) if part is not None else None,
                "priority": int(raw.get("priority", 0)),
                "locality_key": (
                    str(raw["locality_key"])
                    if raw.get("locality_key") is not None
                    else None
                ),
                "depends_on": deps,
                "state": state,
                "attempts": 0,
                "claimed_by": None,
                "claimed_at": None,
                "lease_token": None,
                "lease_term": None,
                "lease_expires": None,
                "backup_leases": [],
                "available_at": 0.0,
                "enqueued_at": now,
                "finished_at": None,
                "last_error": None,
            }
            run["task_ids"].append(tid)
            inserted += 1

        return {
            "inserted": inserted,
            "total": len(run["task_ids"]),
            "run_id": run_id,
        }

    def _apply_claim(self, command: dict[str, Any], index: int, term: int) -> dict[str, Any]:
        worker = str(command["worker"])
        n = max(0, int(command.get("n", 1)))
        part = command.get("partition")
        partition = int(part) if part is not None else None
        now = float(command["now"])
        lease_ms = float(command.get("lease_ms", 3000))
        preferred_keys = set(command.get("preferred_keys") or [])
        run_id = command.get("run_id")

        if worker in self.workers:
            self.workers[worker]["last_seen"] = now

        eligible = [
            t
            for t in self.tasks.values()
            if t["state"] == "pending"
            and t["available_at"] <= now
            and t["partition"] == partition
            and (run_id is None or t["run_id"] == run_id)
        ]
        eligible.sort(
            key=lambda t: (
                0 if (preferred_keys and t["locality_key"] in preferred_keys) else 1,
                t["priority"],
                t["seq"],
            )
        )

        claimed: list[dict[str, Any]] = []
        expires = now + lease_ms / 1000.0
        for t in eligible[:n]:
            self.lease_seq += 1
            token = [int(term), int(self.lease_seq)]
            t["state"] = "claimed"
            t["claimed_by"] = worker
            t["claimed_at"] = now
            t["lease_token"] = token
            t["lease_term"] = int(term)
            t["lease_expires"] = expires
            t["attempts"] += 1
            t["backup_leases"] = []

            claimed.append(
                {
                    "task_id": t["task_id"],
                    "run_id": t["run_id"],
                    "kind": t["kind"],
                    "payload": _deep_copy(t["payload"]),
                    "partition": t["partition"],
                    "priority": t["priority"],
                    "locality_key": t["locality_key"],
                    "depends_on": list(t["depends_on"]),
                    "attempts": t["attempts"],
                    "token": list(token),
                    "lease_token": list(token),
                    "lease_expires": expires,
                    "claimed_by": worker,
                    "claimed_at": now,
                }
            )

        return {
            "claimed": claimed,
            "remaining": self.remaining(partition=partition),
        }

    def _apply_renew(self, command: dict[str, Any], index: int, term: int) -> dict[str, Any]:
        worker = str(command.get("worker") or "")
        now = float(command["now"])
        lease_ms = float(command.get("lease_ms", 3000))
        new_expires = now + lease_ms / 1000.0

        if worker in self.workers:
            self.workers[worker]["last_seen"] = now

        renewed: list[str] = []
        rejected: list[str] = []

        for item in command.get("leases") or []:
            tid = str(item["task_id"])
            raw_tok = item.get("token")
            token = [int(raw_tok[0]), int(raw_tok[1])] if raw_tok is not None else None
            t = self.tasks.get(tid)

            if t is not None and t["state"] == "claimed" and token is not None:
                if t["lease_token"] == token:
                    t["lease_expires"] = new_expires
                    renewed.append(tid)
                    continue
                matched_backup = False
                for b in t["backup_leases"]:
                    if b["token"] == token:
                        b["expires"] = new_expires
                        matched_backup = True
                        break
                if matched_backup:
                    renewed.append(tid)
                    continue

            # Strictly fenced: stale token or non-claimed task is REJECTED, never applied.
            self.rejected_renews += 1
            reason = (
                "unknown_task"
                if t is None
                else ("stale_token" if t["state"] == "claimed" else f"state_{t['state']}")
            )
            self.fencing_events.append(
                {
                    "op": "RENEW",
                    "task_id": tid,
                    "worker": worker,
                    "token": token,
                    "current_token": list(t["lease_token"]) if (t and t["lease_token"]) else None,
                    "state": t["state"] if t else None,
                    "reason": reason,
                    "index": index,
                    "term": term,
                    "now": now,
                }
            )
            rejected.append(tid)

        return {
            "renewed": renewed,
            "rejected": rejected,
            "lease_expires": new_expires,
        }

    def _apply_ack(self, command: dict[str, Any], index: int, term: int) -> dict[str, Any]:
        tid = str(command["task_id"])
        worker = str(command.get("worker") or "")
        raw_tok = command.get("token")
        token = [int(raw_tok[0]), int(raw_tok[1])] if raw_tok is not None else None
        now = float(command["now"])
        results_in = command.get("results") or []
        snapshots_in = command.get("snapshots") or []
        log_in = command.get("log") or {}
        outputs = command.get("outputs")

        if worker in self.workers:
            self.workers[worker]["last_seen"] = now

        t = self.tasks.get(tid)
        if t is None:
            return {"ok": False, "error": "unknown_task", "late_ack": False, "released": []}

        # 1. Store snapshots idempotently by accession_version
        for s in snapshots_in:
            av = str(s["accession_version"])
            if av not in self.snapshots:
                self.snapshots[av] = {
                    "accession_version": av,
                    "sha256": str(s["sha256"]),
                    "source_id": str(s["source_id"]),
                    "retrieved_at": float(s.get("retrieved_at", now)),
                    "retrieved_by": worker,
                    "text": str(s["text"]),
                }

        # 2. Upsert results by logical_key (canonical JSON + data_sha)
        for r in results_in:
            lkey = str(r.get("key") if "key" in r else r["logical_key"])
            data_str = canonical(r["data"])
            dsha = sha(data_str)
            trace_str = canonical(r.get("trace", {}))
            cur = self.results.get(lkey)
            if cur is None:
                self.results[lkey] = {
                    "logical_key": lkey,
                    "kind": str(r.get("kind", t["kind"])),
                    "task_id": tid,
                    "run_id": t["run_id"],
                    "data": data_str,
                    "data_sha": dsha,
                    "trace": trace_str,
                    "write_count": 1,
                    "conflicts": 0,
                }
            else:
                cur["write_count"] += 1
                if cur["data_sha"] != dsha:
                    cur["conflicts"] += 1
                cur["trace"] = trace_str

        # 3. Determine whether this ACK is late (stale token or already done)
        was_done = t["state"] == "done"
        backup_tokens = [b["token"] for b in t["backup_leases"]]
        late_ack = was_done or (
            t["lease_token"] != token and token not in backup_tokens
        )
        if late_ack:
            self.late_acks += 1
            self.fencing_events.append(
                {
                    "op": "ACK",
                    "task_id": tid,
                    "worker": worker,
                    "token": token,
                    "current_token": list(t["lease_token"]) if t["lease_token"] else None,
                    "state": t["state"],
                    "reason": "late_ack",
                    "index": index,
                    "term": term,
                    "now": now,
                }
            )

        # 4. Append attempt log entry
        started = float(
            log_in.get(
                "started",
                t["claimed_at"] if t["claimed_at"] is not None else now,
            )
        )
        finished = float(log_in.get("finished", now))
        self.task_log.append(
            {
                "id": len(self.task_log) + 1,
                "task_id": tid,
                "kind": str(log_in.get("kind", t["kind"])),
                "worker": worker,
                "attempt": int(log_in.get("attempt", t["attempts"])),
                "started": started,
                "finished": finished,
                "outcome": "ok",
                "n_results": len(results_in),
                "cache_hits": int(log_in.get("cache_hits", 0) or 0),
                "cache_misses": int(log_in.get("cache_misses", 0) or 0),
                "cache_stale": int(log_in.get("cache_stale", 0) or 0),
                "cache_s": float(log_in.get("cache_s", 0.0) or 0.0),
                "upstream_requests": int(log_in.get("upstream_requests", 0) or 0),
                "error": None,
                "late_ack": late_ack,
            }
        )

        # 5. Store intermediate task outputs if provided
        if outputs is not None:
            self.task_outputs[tid] = _deep_copy(outputs)

        # 6. Mark task done, clear leases, update per-kind runtime stats
        if not was_done:
            t["state"] = "done"
            t["finished_at"] = finished
            t["claimed_by"] = worker
            t["lease_token"] = None
            t["lease_term"] = None
            t["lease_expires"] = None
            t["backup_leases"] = []

            dur = max(0.0, finished - started)
            ks = self.kind_stats.setdefault(
                t["kind"], {"count": 0, "sum_dur": 0.0, "sum_dur_sq": 0.0}
            )
            ks["count"] = int(ks["count"]) + 1
            ks["sum_dur"] = float(ks["sum_dur"]) + dur
            ks["sum_dur_sq"] = float(ks["sum_dur_sq"]) + dur * dur

        if tid not in self._acked_set:
            self._acked_set.add(tid)
            self.acked_task_ids.append(tid)

        # 7. Atomic DAG release: unblock any blocked tasks whose depends_on are all done
        released: list[str] = []
        blocked_sorted = sorted(
            (other for other in self.tasks.values() if other["state"] == "blocked"),
            key=lambda x: x["seq"],
        )
        for other in blocked_sorted:
            if all(
                d in self.tasks and self.tasks[d]["state"] == "done"
                for d in other["depends_on"]
            ):
                other["state"] = "pending"
                released.append(other["task_id"])

        return {
            "ok": True,
            "late_ack": late_ack,
            "released": released,
        }

    def _apply_nack(self, command: dict[str, Any], index: int, term: int) -> dict[str, Any]:
        tid = str(command["task_id"])
        worker = str(command.get("worker") or "")
        raw_tok = command.get("token")
        token = [int(raw_tok[0]), int(raw_tok[1])] if raw_tok is not None else None
        error = str(command.get("error", ""))[:500]
        log_in = command.get("log") or {}
        max_attempts = int(command.get("max_attempts", 4))
        permanent = bool(command.get("permanent", False))
        backoff_base = float(command.get("backoff_base", 0.05))
        now = float(command["now"])

        if worker in self.workers:
            self.workers[worker]["last_seen"] = now

        t = self.tasks.get(tid)
        # Strictly fenced: only active primary lease holder may NACK
        if t is None or t["state"] != "claimed" or t["lease_token"] != token:
            self.rejected_nacks += 1
            reason = "unknown_task" if t is None else "stale_token"
            self.fencing_events.append(
                {
                    "op": "NACK",
                    "task_id": tid,
                    "worker": worker,
                    "token": token,
                    "current_token": list(t["lease_token"]) if (t and t["lease_token"]) else None,
                    "state": t["state"] if t else None,
                    "reason": reason,
                    "index": index,
                    "term": term,
                    "now": now,
                }
            )
            return {"applied": False, "reason": reason}

        started = float(
            log_in.get(
                "started",
                t["claimed_at"] if t["claimed_at"] is not None else now,
            )
        )
        finished = float(log_in.get("finished", now))

        self.task_log.append(
            {
                "id": len(self.task_log) + 1,
                "task_id": tid,
                "kind": str(log_in.get("kind", t["kind"])),
                "worker": worker,
                "attempt": int(log_in.get("attempt", t["attempts"])),
                "started": started,
                "finished": finished,
                "outcome": "error",
                "n_results": 0,
                "cache_hits": int(log_in.get("cache_hits", 0) or 0),
                "cache_misses": int(log_in.get("cache_misses", 0) or 0),
                "cache_stale": int(log_in.get("cache_stale", 0) or 0),
                "cache_s": float(log_in.get("cache_s", 0.0) or 0.0),
                "upstream_requests": int(log_in.get("upstream_requests", 0) or 0),
                "error": error,
                "late_ack": False,
            }
        )

        t["claimed_by"] = None
        t["lease_token"] = None
        t["lease_term"] = None
        t["lease_expires"] = None
        t["backup_leases"] = []
        t["last_error"] = error

        if permanent or t["attempts"] >= max_attempts:
            t["state"] = "failed"
            t["finished_at"] = finished
            new_state = "failed"
        else:
            delay = min(backoff_base * (2 ** max(0, t["attempts"] - 1)), 5.0)
            t["state"] = "pending"
            t["available_at"] = now + delay
            new_state = "pending"

        return {"applied": True, "state": new_state}

    def _apply_expire(self, command: dict[str, Any], index: int, term: int) -> dict[str, Any]:
        now = float(command["now"])
        max_attempts = int(command.get("max_attempts", 4))
        leader_term = int(command.get("leader_term", term))
        grace_s = float(command.get("grace_s", 3.0))

        tkey = str(leader_term)
        if tkey not in self.term_first_seen:
            self.term_first_seen[tkey] = now
        grace_deadline = self.term_first_seen[tkey] + grace_s

        expired: list[str] = []
        failed: list[str] = []

        claimed_sorted = sorted(
            (t for t in self.tasks.values() if t["state"] == "claimed"),
            key=lambda x: x["seq"],
        )
        for t in claimed_sorted:
            # Prune expired backup leases (respecting post-failover grace period)
            if t["backup_leases"]:
                kept_backups = []
                for b in t["backup_leases"]:
                    if b["expires"] < now:
                        if int(b["term"]) < leader_term and now < grace_deadline:
                            kept_backups.append(b)
                    else:
                        kept_backups.append(b)
                t["backup_leases"] = kept_backups

            if t["lease_expires"] is None or not (t["lease_expires"] < now):
                continue

            # Post-failover grace period: do not prematurely expire leases granted
            # under an older term until grace_s has elapsed in the new term.
            lease_term = int(t["lease_term"]) if t["lease_term"] is not None else 0
            if lease_term < leader_term and now < grace_deadline:
                continue

            t["claimed_by"] = None
            t["lease_token"] = None
            t["lease_term"] = None
            t["lease_expires"] = None
            t["backup_leases"] = []
            self.expired_redeliveries += 1

            if t["attempts"] >= max_attempts:
                t["state"] = "failed"
                t["finished_at"] = now
                prev = t["last_error"] or ""
                suffix = "lease expired after max attempts"
                t["last_error"] = (f"{prev} | {suffix}" if prev else suffix)[:500]
                failed.append(t["task_id"])
            else:
                t["state"] = "pending"
                t["available_at"] = now
                expired.append(t["task_id"])

        return {"expired": expired, "failed": failed}

    def _apply_issue_backup(
        self, command: dict[str, Any], index: int, term: int
    ) -> dict[str, Any]:
        tid = str(command["task_id"])
        worker = str(command["worker"])
        now = float(command["now"])
        lease_ms = float(command.get("lease_ms", 3000))

        t = self.tasks.get(tid)
        if t is None or t["state"] != "claimed":
            return {"issued": False, "reason": "not_claimed"}

        self.lease_seq += 1
        token = [int(term), int(self.lease_seq)]
        expires = now + lease_ms / 1000.0
        t["backup_leases"].append(
            {
                "worker": worker,
                "token": token,
                "term": int(term),
                "expires": expires,
                "issued_at": now,
            }
        )
        self.backup_leases_issued += 1
        return {
            "issued": True,
            "task_id": tid,
            "worker": worker,
            "token": list(token),
            "lease_expires": expires,
        }

    def _apply_register_worker(
        self, command: dict[str, Any], index: int, term: int
    ) -> dict[str, Any]:
        wid = str(command["worker_id"])
        host = str(command.get("host", "unknown"))
        pid = int(command.get("pid", 0))
        now = float(command.get("now", 0.0))
        self.workers[wid] = {
            "worker_id": wid,
            "host": host,
            "pid": pid,
            "registered_at": now,
            "last_seen": now,
        }
        return {"ok": True, "worker_id": wid}

    # -------------------------------------------------------- Snapshot & Hash
    def _state_dict(self) -> dict[str, Any]:
        return {
            "last_applied_index": self.last_applied_index,
            "last_applied_term": self.last_applied_term,
            "next_seq": self.next_seq,
            "lease_seq": self.lease_seq,
            "tasks": self.tasks,
            "runs": self.runs,
            "results": self.results,
            "snapshots": self.snapshots,
            "task_log": self.task_log,
            "task_outputs": self.task_outputs,
            "workers": self.workers,
            "meta": self.meta,
            "term_first_seen": self.term_first_seen,
            "term_grace_until": self.term_grace_until,
            "kind_stats": self.kind_stats,
            "late_acks": self.late_acks,
            "rejected_nacks": self.rejected_nacks,
            "rejected_renews": self.rejected_renews,
            "expired_redeliveries": self.expired_redeliveries,
            "backup_leases_issued": self.backup_leases_issued,
            "applied_stale_fences": self.applied_stale_fences,
            "rejected_commands": self.rejected_commands,
            "acked_task_ids": self.acked_task_ids,
            "fencing_events": self.fencing_events,
        }

    def state_hash(self) -> str:
        """SHA-256 over canonical deterministic serialization of full state."""
        blob = canonical(self._state_dict()).encode("utf-8")
        return hashlib.sha256(blob).hexdigest()

    def snapshot(self) -> bytes:
        """Return canonical zlib-compressed JSON bytes of the full state."""
        raw = canonical(self._state_dict()).encode("utf-8")
        return zlib.compress(raw, level=6)

    def restore(self, data: bytes) -> None:
        """Restore full state from bytes produced by `snapshot()`."""
        try:
            raw = zlib.decompress(data)
        except zlib.error:
            raw = data
        d = json.loads(raw.decode("utf-8"))

        self.last_applied_index = int(d.get("last_applied_index", 0))
        self.last_applied_term = int(d.get("last_applied_term", 0))
        self.next_seq = int(d.get("next_seq", 0))
        self.lease_seq = int(d.get("lease_seq", 0))

        self.tasks = d.get("tasks", {})
        self.runs = d.get("runs", {})
        self.results = d.get("results", {})
        self.snapshots = d.get("snapshots", {})
        self.task_log = d.get("task_log", [])
        self.task_outputs = d.get("task_outputs", {})
        self.workers = d.get("workers", {})
        self.meta = d.get("meta", {})
        self.term_first_seen = d.get("term_first_seen", {})
        self.term_grace_until = d.get("term_grace_until", {})
        self.kind_stats = d.get("kind_stats", {})

        self.late_acks = int(d.get("late_acks", 0))
        self.rejected_nacks = int(d.get("rejected_nacks", 0))
        self.rejected_renews = int(d.get("rejected_renews", 0))
        self.expired_redeliveries = int(d.get("expired_redeliveries", 0))
        self.backup_leases_issued = int(d.get("backup_leases_issued", 0))
        self.applied_stale_fences = int(d.get("applied_stale_fences", 0))
        self.rejected_commands = int(d.get("rejected_commands", 0))
        self.acked_task_ids = list(d.get("acked_task_ids", []))
        self._acked_set = set(self.acked_task_ids)
        self.fencing_events = list(d.get("fencing_events", []))

    # ---------------------------------------------------- SQLite Materialization
    def materialize_sqlite(self, path: str) -> None:
        """Write a v1-compatible SQLite database atomically (Windows-safe)."""
        abs_path = os.path.abspath(path)
        os.makedirs(os.path.dirname(abs_path), exist_ok=True)
        tmp_path = f"{abs_path}.tmp.{os.getpid()}"
        if os.path.exists(tmp_path):
            os.remove(tmp_path)

        conn = sqlite3.connect(tmp_path)
        try:
            conn.executescript(SCHEMA)

            tasks_sorted = sorted(self.tasks.values(), key=lambda x: x["seq"])
            conn.executemany(
                "INSERT INTO tasks(seq,task_id,kind,payload,partition,state,"
                "attempts,claimed_by,lease_expires,available_at,enqueued_at,"
                "finished_at,last_error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        t["seq"],
                        t["task_id"],
                        t["kind"],
                        canonical(t["payload"]),
                        t["partition"],
                        t["state"],
                        t["attempts"],
                        t["claimed_by"],
                        t["lease_expires"],
                        t["available_at"],
                        t["enqueued_at"],
                        t["finished_at"],
                        t["last_error"],
                    )
                    for t in tasks_sorted
                ],
            )

            conn.executemany(
                "INSERT INTO results(logical_key,kind,task_id,data,data_sha,"
                "trace,write_count,conflicts) VALUES(?,?,?,?,?,?,?,?)",
                [
                    (
                        r["logical_key"],
                        r["kind"],
                        r["task_id"],
                        r["data"],
                        r["data_sha"],
                        r["trace"],
                        r["write_count"],
                        r["conflicts"],
                    )
                    for r in sorted(self.results.values(), key=lambda x: x["logical_key"])
                ],
            )

            conn.executemany(
                "INSERT INTO snapshots(accession_version,sha256,source_id,"
                "retrieved_at,retrieved_by,text) VALUES(?,?,?,?,?,?)",
                [
                    (
                        s["accession_version"],
                        s["sha256"],
                        s["source_id"],
                        s["retrieved_at"],
                        s["retrieved_by"],
                        s["text"],
                    )
                    for s in sorted(
                        self.snapshots.values(), key=lambda x: x["accession_version"]
                    )
                ],
            )

            conn.executemany(
                "INSERT INTO task_log(id,task_id,kind,worker,attempt,started,"
                "finished,outcome,n_results,cache_hits,cache_misses,cache_stale,"
                "cache_s,upstream_requests,error) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        l["id"],
                        l["task_id"],
                        l["kind"],
                        l["worker"],
                        l["attempt"],
                        l["started"],
                        l["finished"],
                        l["outcome"],
                        l["n_results"],
                        l["cache_hits"],
                        l["cache_misses"],
                        l["cache_stale"],
                        l["cache_s"],
                        l["upstream_requests"],
                        l["error"],
                    )
                    for l in self.task_log
                ],
            )

            conn.executemany(
                "INSERT INTO workers(worker_id,pid,started) VALUES(?,?,?)",
                [
                    (w["worker_id"], w.get("pid", 0), w.get("registered_at", 0.0))
                    for w in sorted(self.workers.values(), key=lambda x: x["worker_id"])
                ],
            )

            conn.executemany(
                "INSERT INTO meta(k,v) VALUES(?,?)",
                [(k, canonical(v)) for k, v in sorted(self.meta.items())],
            )

            conn.commit()
        finally:
            conn.close()

        os.replace(tmp_path, abs_path)

    # ----------------------------------------------------------- Read Helpers
    def counts(self, run_id: str | None = None) -> dict[str, int]:
        c = {"blocked": 0, "pending": 0, "claimed": 0, "done": 0, "failed": 0}
        for t in self.tasks.values():
            if run_id is not None and t["run_id"] != run_id:
                continue
            st = t["state"]
            c[st] = c.get(st, 0) + 1
        c["total"] = sum(c.values())
        return c

    def remaining(self, partition: int | None = None) -> int:
        """Count non-terminal tasks (blocked, pending, claimed) for this partition scope."""
        return sum(
            1
            for t in self.tasks.values()
            if t["state"] in ("blocked", "pending", "claimed")
            and t["partition"] == partition
        )

    def results_data(self, run_id: str | None = None) -> dict[str, Any]:
        """Map logical_key -> parsed scientific content."""
        out: dict[str, Any] = {}
        for k in sorted(self.results):
            r = self.results[k]
            if run_id is not None and r.get("run_id") != run_id:
                continue
            out[k] = json.loads(r["data"])
        return out

    def results_raw(self) -> dict[str, str]:
        """Map logical_key -> the stored canonical JSON string of its content."""
        return {k: r["data"] for k, r in self.results.items()}

    def results_checksum(self, run_id: str | None = None) -> str:
        """SHA-256 over key-sorted logical results; matches dsaudit.coordinator.results_checksum."""
        h = hashlib.sha256()
        for k in sorted(self.results):
            r = self.results[k]
            if run_id is not None and r.get("run_id") != run_id:
                continue
            h.update(k.encode())
            h.update(b"\t")
            h.update(r["data"].encode())
            h.update(b"\n")
        return h.hexdigest()

    def failed_tasks(self, run_id: str | None = None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for t in sorted(self.tasks.values(), key=lambda x: x["seq"]):
            if t["state"] != "failed":
                continue
            if run_id is not None and t["run_id"] != run_id:
                continue
            out.append(
                {
                    "task_id": t["task_id"],
                    "kind": t["kind"],
                    "attempts": t["attempts"],
                    "last_error": t["last_error"],
                }
            )
        return out

    def get_outputs(self, task_id: str) -> Any:
        return self.task_outputs.get(task_id)

    def status_summary(self, run_id: str | None = None) -> dict[str, Any]:
        c = self.counts(run_id=run_id)
        if run_id is None:
            res_vals = list(self.results.values())
        else:
            res_vals = [r for r in self.results.values() if r.get("run_id") == run_id]
        conflicts = sum(int(r["conflicts"]) for r in res_vals)
        extra_writes = sum(max(0, int(r["write_count"]) - 1) for r in res_vals)

        # Read-only views for the dashboard: what each worker is doing now and
        # how many tasks it has finished, plus mean duration per task kind.
        busy: dict[str, str] = {}
        done_by: dict[str, int] = {}
        for t in self.tasks.values():
            w = t.get("claimed_by")
            if not w:
                continue
            if t["state"] == "claimed":
                busy[w] = t["kind"]
            elif t["state"] == "done":
                done_by[w] = done_by.get(w, 0) + 1
        workers = {}
        for k, v in sorted(self.workers.items()):
            workers[k] = {**dict(v), "current_kind": busy.get(k), "tasks_done": done_by.get(k, 0)}

        kind_stats = {}
        for kind, ks in sorted(self.kind_stats.items()):
            n = int(ks.get("count", 0)) or 1
            kind_stats[kind] = {
                "count": int(ks.get("count", 0)),
                "mean_s": float(ks.get("sum_dur", 0.0)) / n,
            }

        return {
            "counts": c,
            "workers": workers,
            "metrics": {
                "kind_stats": kind_stats,
                "logical_results": len(res_vals),
                "results_checksum": self.results_checksum(run_id=run_id),
                "snapshots_persisted": len(self.snapshots),
                "extra_writes_of_same_result": extra_writes,
                "conflicts": conflicts,
                "late_acks": self.late_acks,
                "rejected_nacks": self.rejected_nacks,
                "rejected_renews": self.rejected_renews,
                "expired_redeliveries": self.expired_redeliveries,
                "backup_leases_issued": self.backup_leases_issued,
                "applied_stale_fences": self.applied_stale_fences,
                "rejected_commands": self.rejected_commands,
                "attempts_total": len(self.task_log),
            },
            "runs": sorted(self.runs.keys()),
        }

    def debug_dump(self) -> dict[str, Any]:
        """Full deterministic state dump for the automated invariant checker (I1–I7)."""
        conflicts = sum(int(r["conflicts"]) for r in self.results.values())
        extra_writes = sum(max(0, int(r["write_count"]) - 1) for r in self.results.values())
        tasks_summary = {
            tid: {
                "seq": t["seq"],
                "run_id": t["run_id"],
                "kind": t["kind"],
                "state": t["state"],
                "attempts": t["attempts"],
                "claimed_by": t["claimed_by"],
                "lease_token": list(t["lease_token"]) if t["lease_token"] else None,
                "depends_on": list(t["depends_on"]),
                "last_error": t["last_error"],
            }
            for tid, t in sorted(self.tasks.items())
        }
        return {
            "counts": self.counts(),
            "tasks_summary": tasks_summary,
            "results_count": len(self.results),
            "results_checksum": self.results_checksum(),
            "conflicts": conflicts,
            "extra_writes": extra_writes,
            "late_acks": self.late_acks,
            "rejected_nacks": self.rejected_nacks,
            "rejected_renews": self.rejected_renews,
            "expired_redeliveries": self.expired_redeliveries,
            "backup_leases_issued": self.backup_leases_issued,
            "acked_task_ids": sorted(self.acked_task_ids),
            "applied_stale_fences": self.applied_stale_fences,
            "rejected_commands": self.rejected_commands,
            "fencing_events": list(self.fencing_events),
            "workers": {k: dict(v) for k, v in sorted(self.workers.items())},
            "snapshots_count": len(self.snapshots),
            "last_applied_index": self.last_applied_index,
            "last_applied_term": self.last_applied_term,
            "state_hash": self.state_hash(),
        }


def _deep_copy(obj: Any) -> Any:
    """Fast JSON round-trip copy guaranteeing isolation from caller mutations."""
    return json.loads(json.dumps(obj, sort_keys=True, separators=(",", ":")))
