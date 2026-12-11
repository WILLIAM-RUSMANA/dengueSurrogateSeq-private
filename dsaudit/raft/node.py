"""Asyncio Raft consensus node (Ongaro & Ousterhout 2014).

Implements:
- Leader election with randomized timeouts and persistent term/vote.
- Log replication with AppendEntries consistency check and fast-backtrack.
- Raft §5.4.2 commit restriction (only current-term entries advance commitIndex)
  with immediate leader NOOP append.
- Group commit batching (`group_commit_max_batch`, `group_commit_wait_ms`).
- Linearizable ReadIndex via fresh majority heartbeat confirmation.
- Automatic log compaction and InstallSnapshot RPC to lagging followers.
- Single-node fast path (`peers == {}`).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import random
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from dsaudit.raft.log import LogEntry, PersistentLog
from dsaudit.raft.rpc import Transport

MAX_ENTRIES_PER_APPEND = 512


class NotLeaderError(Exception):
    """Raised when a leader-only operation is invoked on a non-leader or deposed leader."""

    def __init__(
        self,
        message: str = "Node is not the leader",
        leader_id: str | None = None,
        leader_url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.leader_id = leader_id
        self.leader_url = leader_url


@dataclass
class RaftConfig:
    """Configuration for a RaftNode instance."""

    node_id: str
    self_url: str = ""
    peers: dict[str, str] = field(default_factory=dict)
    data_dir: str = ""
    election_timeout_min_ms: int = 150
    election_timeout_max_ms: int = 300
    heartbeat_ms: int = 50
    group_commit_max_batch: int = 64
    group_commit_wait_ms: float = 2.0
    snapshot_threshold: int = 10000
    fsync: bool = True
    truncate_corrupt: bool = False
    seed: int | None = None


class RaftNode:
    """Full Raft consensus state machine driver over asyncio."""

    def __init__(
        self,
        config: RaftConfig,
        state_machine: Any,
        transport: Transport,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.config = config
        self.node_id = str(config.node_id)
        self.state_machine = state_machine
        self.transport = transport
        self.clock: Callable[[], float] = clock if clock is not None else time.time

        # Peer topology (exclude self if accidentally listed in peers)
        self._peer_urls: dict[str, str] = {
            str(k): str(v) for k, v in config.peers.items() if str(k) != self.node_id
        }
        self._peer_ids: list[str] = sorted(self._peer_urls.keys())
        self._cluster_size: int = len(self._peer_ids) + 1
        self._quorum: int = (self._cluster_size // 2) + 1

        # Per-node RNG (salted by node_id when deterministic seed is given)
        if config.seed is not None:
            digest = hashlib.sha256(f"{config.seed}:{self.node_id}".encode("utf-8")).digest()
            self._rng = random.Random(int.from_bytes(digest[:8], "big"))
        else:
            self._rng = random.Random()

        # Persistent storage
        if config.data_dir:
            data_path = Path(config.data_dir)
        else:
            data_path = Path(tempfile.mkdtemp(prefix=f"dsaudit-raft-{self.node_id}-"))
        self.log = PersistentLog(
            data_path,
            fsync=config.fsync,
            truncate_corrupt=config.truncate_corrupt,
        )

        # Volatile Raft state
        self.role: str = "follower"
        self.leader_id: str | None = None
        self.commit_index: int = self.log.snapshot_index
        self.last_applied: int = self.log.snapshot_index

        # Restore persisted snapshot into state machine on startup
        snap = self.log.load_snapshot()
        if snap is not None:
            snap_idx, _snap_term, snap_bytes = snap
            self.state_machine.restore(snap_bytes)
            self.commit_index = snap_idx
            self.last_applied = snap_idx

        # Volatile leader state
        self.next_index: dict[str, int] = {}
        self.match_index: dict[str, int] = {}

        # Internal lifecycle & synchronization
        self._running: bool = False
        self._auto_noop: bool = True
        self._noop_index: int = 0
        self._noop_committed: asyncio.Event = asyncio.Event()
        self._leadership_lost: asyncio.Event = asyncio.Event()

        self._election_task: asyncio.Task[Any] | None = None
        self._leader_tasks: list[asyncio.Task[Any]] = []
        self._peer_wake: dict[str, asyncio.Event] = {}

        self._last_contact_mono: float = time.monotonic()
        self._current_election_timeout_s: float = self._sample_election_timeout()
        self._election_start_mono: float | None = None
        self._election_rounds: int = 0

        # Group commit & apply waiters
        self._pending_proposals: list[tuple[dict[str, Any], asyncio.Future[Any], float]] = []
        self._proposal_event: asyncio.Event = asyncio.Event()
        self._commit_waiters: dict[int, list[tuple[int, asyncio.Future[Any], float]]] = {}
        self._apply_waiters: list[tuple[int, asyncio.Future[None]]] = []

        # Observability metrics
        self.events: list[dict[str, Any]] = []
        self.commit_latencies_ms: list[float] = []
        self.group_commit_batches: int = 0
        self.group_commit_entries: int = 0

    # ------------------------------------------------------------------
    # Public properties & introspection
    # ------------------------------------------------------------------
    @property
    def current_term(self) -> int:
        return self.log.current_term

    @property
    def rpc_bytes_sent(self) -> int:
        return self.transport.get_bytes_sent(self.node_id)

    def is_leader(self) -> bool:
        return self.role == "leader"

    def _url_for(self, node_id: str | None) -> str | None:
        if node_id is None:
            return None
        if node_id == self.node_id:
            return self.config.self_url or None
        return self._peer_urls.get(node_id)

    def leader_url(self) -> str | None:
        return self._url_for(self.leader_id)

    def log_digest(self) -> str:
        return self.log.committed_digest(self.commit_index)

    def status(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "role": self.role,
            "term": self.current_term,
            "leader_id": self.leader_id,
            "leader_url": self.leader_url(),
            "commit_index": self.commit_index,
            "last_applied": self.last_applied,
            "last_log_index": self.log.last_index,
            "last_log_term": self.log.last_term,
            "snapshot_index": self.log.snapshot_index,
            "snapshot_term": self.log.snapshot_term,
            "state_hash": self.state_machine.state_hash(),
            "log_digest": self.log_digest(),
            "rpc_bytes_sent": self.rpc_bytes_sent,
            "peers": list(self._peer_ids),
            "group_commit_batches": self.group_commit_batches,
            "group_commit_entries": self.group_commit_entries,
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        """Start Raft background tasks (immediately elects self in single-node mode)."""
        if self._running:
            return
        self._running = True
        self._reset_election_timer()

        if self._cluster_size == 1:
            # Single-node mode: become leader immediately and commit locally
            new_term = self.log.current_term + 1
            self.log.set_meta(new_term, self.node_id)
            self.role = "candidate"
            self._election_start_mono = time.monotonic()
            self._election_rounds = 1
            self._become_leader(new_term)
        else:
            self._election_task = asyncio.create_task(
                self._election_loop(), name=f"raft-election-{self.node_id}"
            )

    async def stop(self) -> None:
        """Stop all background tasks and fail any pending proposals."""
        if not self._running:
            return
        self._running = False
        self._leadership_lost.set()

        tasks: list[asyncio.Task[Any]] = []
        if self._election_task is not None:
            tasks.append(self._election_task)
            self._election_task = None
        if self._leader_tasks:
            tasks.extend(self._leader_tasks)
            self._leader_tasks.clear()

        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        self._fail_pending(
            NotLeaderError("Raft node stopped", leader_id=None, leader_url=None)
        )
        self._fail_apply_waiters(
            NotLeaderError("Raft node stopped", leader_id=None, leader_url=None)
        )

    def step_down(self) -> None:
        """Voluntarily step down from leadership or candidacy to follower."""
        if self.role == "follower":
            return
        self._cancel_leader_tasks()
        self.role = "follower"
        self.leader_id = None
        self._leadership_lost.set()
        self._reset_election_timer()
        err = NotLeaderError("Leader stepped down", leader_id=None, leader_url=None)
        self._fail_pending(err)
        self._fail_apply_waiters(err)

    # ------------------------------------------------------------------
    # Timers & state transitions
    # ------------------------------------------------------------------
    def _sample_election_timeout(self) -> float:
        lo = max(1, int(self.config.election_timeout_min_ms))
        hi = max(lo, int(self.config.election_timeout_max_ms))
        return self._rng.uniform(lo, hi) / 1000.0

    def _reset_election_timer(self) -> None:
        self._last_contact_mono = time.monotonic()
        self._current_election_timeout_s = self._sample_election_timeout()

    def _cancel_leader_tasks(self) -> None:
        for task in self._leader_tasks:
            task.cancel()
        self._leader_tasks.clear()
        self._peer_wake.clear()

    def _fail_pending(self, exc: Exception) -> None:
        pending = self._pending_proposals
        self._pending_proposals = []
        self._proposal_event.clear()
        for _cmd, fut, _ts in pending:
            if not fut.done():
                fut.set_exception(exc)

        waiters = self._commit_waiters
        self._commit_waiters = {}
        for lst in waiters.values():
            for _term, fut, _ts in lst:
                if not fut.done():
                    fut.set_exception(exc)

    def _fail_apply_waiters(self, exc: Exception) -> None:
        waiters = self._apply_waiters
        self._apply_waiters = []
        for _idx, fut in waiters:
            if not fut.done():
                fut.set_exception(exc)

    def _notify_applied(self) -> None:
        if not self._apply_waiters:
            return
        remaining: list[tuple[int, asyncio.Future[None]]] = []
        for target_idx, fut in self._apply_waiters:
            if fut.done():
                continue
            if self.last_applied >= target_idx:
                fut.set_result(None)
            else:
                remaining.append((target_idx, fut))
        self._apply_waiters = remaining

    def _become_follower(self, new_term: int, leader_id: str | None = None) -> None:
        was_leader = self.role == "leader"
        if new_term > self.log.current_term:
            self.log.set_meta(new_term, None)
        if was_leader:
            self._cancel_leader_tasks()
            self._leadership_lost.set()
        self.role = "follower"
        if leader_id is not None:
            self.leader_id = leader_id
        self._election_start_mono = None
        self._election_rounds = 0
        self._reset_election_timer()
        if was_leader:
            err = NotLeaderError(
                "Stepped down from leadership",
                leader_id=self.leader_id,
                leader_url=self.leader_url(),
            )
            self._fail_pending(err)
            self._fail_apply_waiters(err)

    def _become_leader(self, term: int) -> None:
        if self.log.current_term != term:
            return
        self._cancel_leader_tasks()
        self.role = "leader"
        self.leader_id = self.node_id
        self._leadership_lost = asyncio.Event()
        self._noop_committed = asyncio.Event()

        now_mono = time.monotonic()
        election_ms = (
            (now_mono - self._election_start_mono) * 1000.0
            if self._election_start_mono is not None
            else 0.0
        )
        self.events.append(
            {
                "event": "leader_elected",
                "node_id": self.node_id,
                "term": term,
                "ts": self.clock(),
                "election_ms": round(election_ms, 3),
                "rounds": max(1, self._election_rounds),
            }
        )
        self._election_start_mono = None
        self._election_rounds = 0

        next_idx = self.log.last_index + 1
        self.next_index = {pid: next_idx for pid in self._peer_ids}
        self.match_index = {pid: 0 for pid in self._peer_ids}

        # Append current-term NOOP so prior-term entries commit (§5.4.2) and ReadIndex works
        if self._auto_noop:
            noop_entry = LogEntry(
                index=self.log.last_index + 1,
                term=term,
                command={"op": "NOOP", "now": self.clock()},
            )
            self.log.append([noop_entry])
            self._noop_index = noop_entry.index
        else:
            self._noop_index = 0
            self._noop_committed.set()

        if self._quorum == 1:
            self._advance_commit_index()

        # Start leader background tasks (group commit + per-peer replicators)
        if self._running:
            self._leader_tasks.append(
                asyncio.create_task(
                    self._group_commit_loop(term),
                    name=f"raft-batch-{self.node_id}-t{term}",
                )
            )
            for pid in self._peer_ids:
                wake = asyncio.Event()
                wake.set()
                self._peer_wake[pid] = wake
                self._leader_tasks.append(
                    asyncio.create_task(
                        self._peer_replicator(pid, term, wake),
                        name=f"raft-rep-{self.node_id}->{pid}-t{term}",
                    )
                )

    def _wake_replicators(self) -> None:
        for evt in self._peer_wake.values():
            evt.set()

    # ------------------------------------------------------------------
    # Election loop & RequestVote
    # ------------------------------------------------------------------
    async def _election_loop(self) -> None:
        try:
            while self._running:
                if self.role == "leader":
                    await asyncio.sleep(0.02)
                    continue
                elapsed = time.monotonic() - self._last_contact_mono
                remaining = self._current_election_timeout_s - elapsed
                if remaining > 0:
                    await asyncio.sleep(min(remaining, 0.015))
                    continue
                await self._run_election()
        except asyncio.CancelledError:
            raise

    async def _run_election(self) -> None:
        if not self._running or self.role == "leader":
            return

        if self._election_start_mono is None:
            self._election_start_mono = time.monotonic()
        self._election_rounds += 1

        new_term = self.log.current_term + 1
        self.role = "candidate"
        self.leader_id = None
        # Persist currentTerm and votedFor BEFORE sending RequestVote RPCs
        self.log.set_meta(new_term, self.node_id)
        self._reset_election_timer()
        election_deadline = self._last_contact_mono + self._current_election_timeout_s

        if self._quorum == 1:
            self._become_leader(new_term)
            return

        req = {
            "term": new_term,
            "candidate_id": self.node_id,
            "last_log_index": self.log.last_index,
            "last_log_term": self.log.last_term,
        }

        async def _ask_peer(pid: str) -> dict[str, Any] | None:
            try:
                return await self.transport.send_request_vote(self.node_id, pid, req)
            except asyncio.CancelledError:
                raise
            except Exception:
                return None

        tasks: set[asyncio.Task[dict[str, Any] | None]] = {
            asyncio.create_task(_ask_peer(pid)) for pid in self._peer_ids
        }
        votes = 1  # self vote

        try:
            while tasks and self._running and self.role == "candidate" and self.log.current_term == new_term:
                timeout = election_deadline - time.monotonic()
                if timeout <= 0:
                    break
                done, pending = await asyncio.wait(
                    tasks,
                    timeout=min(timeout, 0.02),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                tasks = pending
                if self.role != "candidate" or self.log.current_term != new_term:
                    break
                for finished in done:
                    resp = finished.result()
                    if resp is None:
                        continue
                    resp_term = int(resp.get("term", 0))
                    if resp_term > self.log.current_term:
                        self._become_follower(resp_term, leader_id=None)
                        return
                    if resp_term == new_term and resp.get("vote_granted"):
                        votes += 1
                        if votes >= self._quorum:
                            self._become_leader(new_term)
                            return
        finally:
            for t in tasks:
                t.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    async def handle_request_vote(self, req: dict[str, Any]) -> dict[str, Any]:
        """Handle an incoming RequestVote RPC."""
        if not self._running:
            raise ConnectionError(f"Node {self.node_id} is stopped")

        term = int(req["term"])
        candidate_id = str(req["candidate_id"])
        last_log_index = int(req["last_log_index"])
        last_log_term = int(req["last_log_term"])

        if term < self.log.current_term:
            return {"term": self.log.current_term, "vote_granted": False}

        if term > self.log.current_term:
            self._become_follower(term, leader_id=None)
            self.leader_id = None

        my_last_term = self.log.last_term
        my_last_index = self.log.last_index
        up_to_date = (last_log_term > my_last_term) or (
            last_log_term == my_last_term and last_log_index >= my_last_index
        )

        if (self.log.voted_for is None or self.log.voted_for == candidate_id) and up_to_date:
            # Persist vote BEFORE replying
            self.log.set_meta(self.log.current_term, candidate_id)
            self._reset_election_timer()
            return {"term": self.log.current_term, "vote_granted": True}

        return {"term": self.log.current_term, "vote_granted": False}

    # ------------------------------------------------------------------
    # Replication, AppendEntries & InstallSnapshot
    # ------------------------------------------------------------------
    async def _peer_replicator(self, peer_id: str, term: int, wake: asyncio.Event) -> None:
        heartbeat_s = max(0.005, self.config.heartbeat_ms / 1000.0)
        try:
            while self._running and self.role == "leader" and self.log.current_term == term:
                wake.clear()
                outcome = await self._replicate_to_peer(peer_id, term)
                if not self._running or self.role != "leader" or self.log.current_term != term:
                    break
                # Continue immediately if catching up or fast-backtracking
                if outcome == "conflict" or (
                    outcome == "ok" and self.next_index.get(peer_id, 1) <= self.log.last_index
                ):
                    await asyncio.sleep(0)
                    continue
                try:
                    await asyncio.wait_for(wake.wait(), timeout=heartbeat_s)
                except asyncio.TimeoutError:
                    pass
        except asyncio.CancelledError:
            raise

    async def _replicate_to_peer(self, peer_id: str, term: int) -> str:
        """Send one AppendEntries or InstallSnapshot RPC to ``peer_id``.

        Returns one of: ``"ok"``, ``"conflict"``, ``"stepdown"``, ``"error"``.
        """
        if self.role != "leader" or self.log.current_term != term:
            return "stepdown"

        ni = self.next_index.get(peer_id, self.log.last_index + 1)

        # Lagging follower needs InstallSnapshot
        if ni <= self.log.snapshot_index:
            return await self._send_snapshot_to_peer(peer_id, term)

        prev_log_index = ni - 1
        prev_log_term = self.log.term_at(prev_log_index)
        entries = self.log.entries_from(ni)[:MAX_ENTRIES_PER_APPEND]

        req = {
            "term": term,
            "leader_id": self.node_id,
            "prev_log_index": prev_log_index,
            "prev_log_term": prev_log_term,
            "entries": [e.to_dict() for e in entries],
            "leader_commit": self.commit_index,
        }

        try:
            resp = await self.transport.send_append_entries(self.node_id, peer_id, req)
        except asyncio.CancelledError:
            raise
        except Exception:
            return "error"

        if self.role != "leader" or self.log.current_term != term:
            return "stepdown"

        resp_term = int(resp.get("term", 0))
        if resp_term > self.log.current_term:
            self._become_follower(resp_term, leader_id=None)
            return "stepdown"

        if resp.get("success"):
            sent_end = prev_log_index + len(entries)
            new_match = int(resp.get("match_index", sent_end))
            # Never exceed what we actually verified/sent
            new_match = min(new_match, max(sent_end, self.log.snapshot_index))
            if new_match > self.match_index.get(peer_id, 0):
                self.match_index[peer_id] = new_match
            self.next_index[peer_id] = max(self.next_index.get(peer_id, 1), new_match + 1)
            self._advance_commit_index()
            return "ok"

        # Fast-backtrack using conflict_term / conflict_index
        conflict_term = int(resp.get("conflict_term", 0))
        conflict_index = int(resp.get("conflict_index", 0))
        if conflict_term > 0:
            found_idx = None
            for idx in range(min(prev_log_index, self.log.last_index), self.log.snapshot_index, -1):
                if self.log.term_at(idx) == conflict_term:
                    found_idx = idx
                    break
            if found_idx is not None:
                new_next = found_idx + 1
            elif self.log.snapshot_index > 0 and self.log.snapshot_term == conflict_term:
                new_next = self.log.snapshot_index + 1
            else:
                new_next = max(1, conflict_index)
        elif conflict_index > 0:
            new_next = max(1, conflict_index)
        else:
            new_next = max(1, ni - 1)

        self.next_index[peer_id] = min(new_next, self.log.last_index + 1)
        return "conflict"

    async def _send_snapshot_to_peer(self, peer_id: str, term: int) -> str:
        snap = self.log.load_snapshot()
        if snap is None:
            self.next_index[peer_id] = self.log.snapshot_index + 1
            return "conflict"
        snap_idx, snap_term, snap_bytes = snap
        req = {
            "term": term,
            "leader_id": self.node_id,
            "last_included_index": snap_idx,
            "last_included_term": snap_term,
            "data_b64": base64.b64encode(snap_bytes).decode("ascii"),
        }
        try:
            resp = await self.transport.send_install_snapshot(self.node_id, peer_id, req)
        except asyncio.CancelledError:
            raise
        except Exception:
            return "error"

        if self.role != "leader" or self.log.current_term != term:
            return "stepdown"

        resp_term = int(resp.get("term", 0))
        if resp_term > self.log.current_term:
            self._become_follower(resp_term, leader_id=None)
            return "stepdown"

        if resp.get("success"):
            if snap_idx > self.match_index.get(peer_id, 0):
                self.match_index[peer_id] = snap_idx
            self.next_index[peer_id] = max(self.next_index.get(peer_id, 1), snap_idx + 1)
            self._advance_commit_index()
            return "ok"
        return "error"

    async def handle_append_entries(self, req: dict[str, Any]) -> dict[str, Any]:
        """Handle an incoming AppendEntries RPC."""
        if not self._running:
            raise ConnectionError(f"Node {self.node_id} is stopped")

        term = int(req["term"])
        leader_id = str(req["leader_id"])
        prev_log_index = int(req["prev_log_index"])
        prev_log_term = int(req["prev_log_term"])
        entries = [LogEntry.from_dict(d) for d in req.get("entries", [])]
        leader_commit = int(req["leader_commit"])

        # Rule 1: reject stale term
        if term < self.log.current_term:
            return {
                "term": self.log.current_term,
                "success": False,
                "match_index": self.log.last_index,
            }

        # Recognize valid leader
        if term > self.log.current_term or self.role != "follower":
            self._become_follower(term, leader_id=leader_id)
        else:
            self.leader_id = leader_id
            self._reset_election_timer()

        # Rule 2: consistency check with fast-backtrack metadata
        if prev_log_index > self.log.last_index:
            return {
                "term": self.log.current_term,
                "success": False,
                "conflict_term": 0,
                "conflict_index": self.log.last_index + 1,
            }

        if prev_log_index < self.log.snapshot_index:
            # Filter entries to those strictly after our committed snapshot
            filtered = [e for e in entries if e.index > self.log.snapshot_index]
            if filtered and filtered[0].index != self.log.snapshot_index + 1:
                return {
                    "term": self.log.current_term,
                    "success": False,
                    "conflict_term": 0,
                    "conflict_index": self.log.snapshot_index + 1,
                }
            entries = filtered
            effective_prev = self.log.snapshot_index
        else:
            local_term = self.log.term_at(prev_log_index)
            if local_term != prev_log_term:
                conflict_term = local_term
                conflict_index = prev_log_index
                while (
                    conflict_index > self.log.snapshot_index + 1
                    and self.log.term_at(conflict_index - 1) == conflict_term
                ):
                    conflict_index -= 1
                return {
                    "term": self.log.current_term,
                    "success": False,
                    "conflict_term": conflict_term,
                    "conflict_index": conflict_index,
                }
            effective_prev = prev_log_index

        # Rules 3 & 4: truncate conflicting suffix and append new entries
        to_append: list[LogEntry] = []
        for idx_pos, entry in enumerate(entries):
            if entry.index <= self.log.snapshot_index:
                continue
            existing = self.log.entry_at(entry.index)
            if existing is not None:
                if existing.term != entry.term:
                    self.log.truncate_from(entry.index)
                    to_append = entries[idx_pos:]
                    break
            else:
                to_append = entries[idx_pos:]
                break

        if to_append:
            self.log.append(to_append)

        # Rule 5: advance commit_index conservatively up to verified matched prefix
        matched_up_to = entries[-1].index if entries else effective_prev
        matched_up_to = max(self.log.snapshot_index, matched_up_to)
        if leader_commit > self.commit_index:
            self.commit_index = min(leader_commit, matched_up_to)
            self._apply_committed()

        return {
            "term": self.log.current_term,
            "success": True,
            "match_index": matched_up_to,
        }

    async def handle_install_snapshot(self, req: dict[str, Any]) -> dict[str, Any]:
        """Handle an incoming InstallSnapshot RPC."""
        if not self._running:
            raise ConnectionError(f"Node {self.node_id} is stopped")

        term = int(req["term"])
        leader_id = str(req["leader_id"])
        last_included_index = int(req["last_included_index"])
        last_included_term = int(req["last_included_term"])
        data_bytes = base64.b64decode(req["data_b64"])

        if term < self.log.current_term:
            return {"term": self.log.current_term, "success": False}

        if term > self.log.current_term or self.role != "follower":
            self._become_follower(term, leader_id=leader_id)
        else:
            self.leader_id = leader_id
            self._reset_election_timer()

        # Ignore stale snapshots that do not advance past already committed state
        if last_included_index <= self.log.snapshot_index or last_included_index <= self.commit_index:
            return {"term": self.log.current_term, "success": True}

        # Retain suffix only if existing entry at last_included_index matches term
        existing = self.log.entry_at(last_included_index)
        if existing is None or existing.term != last_included_term:
            self.log.truncate_from(self.log.snapshot_index + 1)

        self.log.save_snapshot(last_included_index, last_included_term, data_bytes)
        self.state_machine.restore(data_bytes)
        self.commit_index = max(self.commit_index, last_included_index)
        self.last_applied = max(self.last_applied, last_included_index)
        self._notify_applied()
        return {"term": self.log.current_term, "success": True}

    # ------------------------------------------------------------------
    # Commit rule (§5.4.2), state machine apply & compaction
    # ------------------------------------------------------------------
    def _advance_commit_index(self) -> None:
        """Advance commit_index strictly per Raft §5.4.2 (current-term entries only)."""
        if self.role != "leader":
            return

        replicated = [self.log.last_index] + [
            self.match_index.get(pid, 0) for pid in self._peer_ids
        ]
        replicated.sort(reverse=True)
        candidate_n = replicated[self._quorum - 1]

        if candidate_n > self.commit_index:
            for n in range(candidate_n, self.commit_index, -1):
                if self.log.term_at(n) == self.log.current_term:
                    self.commit_index = n
                    break

        if self._noop_index > 0 and self.commit_index >= self._noop_index:
            self._noop_committed.set()

        self._apply_committed()

    def _apply_committed(self) -> None:
        while self.last_applied < self.commit_index:
            next_idx = self.last_applied + 1
            entry = self.log.entry_at(next_idx)
            if entry is None:
                break
            try:
                result = self.state_machine.apply(entry.command, entry.index, entry.term)
            except Exception as exc:
                # A committed entry can never be un-committed, so raising here would
                # recur on every replica at this index and stall the cluster forever.
                # The state machine is expected to be total; this is a backstop.
                result = {
                    "ok": False,
                    "rejected": True,
                    "error": f"apply_exception: {type(exc).__name__}: {exc}"[:500],
                }
                self.events.append(
                    {
                        "event": "apply_exception",
                        "node_id": self.node_id,
                        "index": entry.index,
                        "term": entry.term,
                        "error": result["error"],
                        "ts": self.clock(),
                    }
                )
            self.last_applied = next_idx

            waiters = self._commit_waiters.pop(next_idx, None)
            if waiters:
                now_mono = time.monotonic()
                for expected_term, fut, submitted_mono in waiters:
                    if fut.done():
                        continue
                    if entry.term == expected_term:
                        self.commit_latencies_ms.append((now_mono - submitted_mono) * 1000.0)
                        fut.set_result(result)
                    else:
                        fut.set_exception(
                            NotLeaderError(
                                "Entry overwritten by a newer term",
                                leader_id=self.leader_id,
                                leader_url=self.leader_url(),
                            )
                        )

        self._notify_applied()

        # Automatic snapshot compaction when log exceeds snapshot_threshold
        if (
            self.config.snapshot_threshold > 0
            and (self.log.last_index - self.log.snapshot_index) >= self.config.snapshot_threshold
            and self.last_applied > self.log.snapshot_index
        ):
            self.take_snapshot()

    def take_snapshot(self) -> bool:
        """Snapshot the state machine at ``last_applied`` and compact the WAL."""
        if self.last_applied <= self.log.snapshot_index:
            return False
        snap_idx = self.last_applied
        snap_term = self.log.term_at(snap_idx)
        state_bytes = self.state_machine.snapshot()
        self.log.save_snapshot(snap_idx, snap_term, state_bytes)
        return True

    # ------------------------------------------------------------------
    # Client API: propose (group commit) & ReadIndex
    # ------------------------------------------------------------------
    async def propose(self, command: dict[str, Any], timeout: float = 10.0) -> Any:
        """Propose a command to the replicated log via group commit."""
        if self.role != "leader":
            raise NotLeaderError(
                "Node is not the leader",
                leader_id=self.leader_id,
                leader_url=self.leader_url(),
            )
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Any] = loop.create_future()
        self._pending_proposals.append((command, fut, time.monotonic()))
        self._proposal_event.set()
        try:
            return await asyncio.wait_for(fut, timeout=timeout)
        except asyncio.TimeoutError as exc:
            if not fut.done():
                fut.cancel()
            raise TimeoutError(f"Proposal timed out after {timeout}s") from exc

    async def _group_commit_loop(self, term: int) -> None:
        max_batch = max(1, int(self.config.group_commit_max_batch))
        wait_s = max(0.0, float(self.config.group_commit_wait_ms) / 1000.0)
        try:
            while self._running and self.role == "leader" and self.log.current_term == term:
                if not self._pending_proposals:
                    self._proposal_event.clear()
                    await self._proposal_event.wait()
                if not self._running or self.role != "leader" or self.log.current_term != term:
                    break

                # Coalesce additional proposals arriving within wait_s up to max_batch
                if wait_s > 0.0 and len(self._pending_proposals) < max_batch:
                    deadline = time.monotonic() + wait_s
                    while (
                        len(self._pending_proposals) < max_batch
                        and self._running
                        and self.role == "leader"
                        and self.log.current_term == term
                    ):
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        self._proposal_event.clear()
                        try:
                            await asyncio.wait_for(self._proposal_event.wait(), timeout=remaining)
                        except asyncio.TimeoutError:
                            break

                if not self._running or self.role != "leader" or self.log.current_term != term:
                    break

                raw_batch = self._pending_proposals[:max_batch]
                del self._pending_proposals[:max_batch]
                if not self._pending_proposals:
                    self._proposal_event.clear()

                batch = [(cmd, fut, ts) for cmd, fut, ts in raw_batch if not fut.done()]
                if not batch:
                    continue

                base_idx = self.log.last_index + 1
                entries: list[LogEntry] = []
                for offset, (cmd, fut, submitted_mono) in enumerate(batch):
                    idx = base_idx + offset
                    entries.append(LogEntry(index=idx, term=term, command=cmd))
                    self._commit_waiters.setdefault(idx, []).append((term, fut, submitted_mono))

                # Single WAL write + fsync for the entire group-commit batch
                self.log.append(entries)
                self.group_commit_batches += 1
                self.group_commit_entries += len(entries)

                if self._quorum == 1:
                    self._advance_commit_index()
                else:
                    self._wake_replicators()
        except asyncio.CancelledError:
            raise

    async def read_index(self, timeout: float = 5.0) -> int:
        """Confirm leadership via a fresh majority heartbeat round and return linearizable read index."""
        if self.role != "leader":
            raise NotLeaderError(
                "Node is not the leader",
                leader_id=self.leader_id,
                leader_url=self.leader_url(),
            )

        deadline = time.monotonic() + timeout
        term = self.log.current_term
        lost_evt = self._leadership_lost
        noop_evt = self._noop_committed

        # Step 1: ensure current-term NOOP entry is committed
        if not noop_evt.is_set():
            noop_task = asyncio.create_task(noop_evt.wait())
            lost_task = asyncio.create_task(lost_evt.wait())
            try:
                remaining = max(0.0, deadline - time.monotonic())
                done, pending = await asyncio.wait(
                    {noop_task, lost_task},
                    timeout=remaining,
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for p in pending:
                    p.cancel()
                if pending:
                    await asyncio.gather(*pending, return_exceptions=True)
                if not done or lost_evt.is_set() or self.role != "leader" or self.log.current_term != term:
                    raise NotLeaderError(
                        "Leadership not confirmed for ReadIndex",
                        leader_id=self.leader_id if self.leader_id != self.node_id else None,
                        leader_url=self.leader_url() if self.leader_id != self.node_id else None,
                    )
            except BaseException:
                noop_task.cancel()
                lost_task.cancel()
                raise

        read_idx = self.commit_index

        # Step 2: confirm leadership with a fresh majority heartbeat round
        if self._quorum > 1:
            confirmed = await self._confirm_leadership_round(term, deadline)
            if not confirmed:
                raise NotLeaderError(
                    "Failed to confirm leadership quorum for ReadIndex",
                    leader_id=self.leader_id if self.leader_id != self.node_id else None,
                    leader_url=self.leader_url() if self.leader_id != self.node_id else None,
                )

        # Step 3: wait until state machine has applied at least read_idx
        if self.last_applied < read_idx:
            loop = asyncio.get_running_loop()
            fut: asyncio.Future[None] = loop.create_future()
            self._apply_waiters.append((read_idx, fut))
            remaining = max(0.0, deadline - time.monotonic())
            try:
                await asyncio.wait_for(fut, timeout=remaining)
            except asyncio.TimeoutError as exc:
                if not fut.done():
                    fut.cancel()
                raise NotLeaderError(
                    "Timed out waiting for ReadIndex apply",
                    leader_id=self.leader_id if self.leader_id != self.node_id else None,
                    leader_url=self.leader_url() if self.leader_id != self.node_id else None,
                ) from exc

        if self.role != "leader" or self.log.current_term != term:
            raise NotLeaderError(
                "Lost leadership during ReadIndex",
                leader_id=self.leader_id if self.leader_id != self.node_id else None,
                leader_url=self.leader_url() if self.leader_id != self.node_id else None,
            )

        return read_idx

    async def _confirm_leadership_round(self, term: int, deadline: float) -> bool:
        """Send a fresh heartbeat probe to all peers and return True iff a majority acknowledges ``term``."""

        async def _probe(pid: str) -> str:
            prev_idx = min(
                self.next_index.get(pid, self.log.last_index + 1) - 1,
                self.log.last_index,
            )
            if prev_idx < self.log.snapshot_index:
                prev_idx = self.log.snapshot_index
            req = {
                "term": term,
                "leader_id": self.node_id,
                "prev_log_index": prev_idx,
                "prev_log_term": self.log.term_at(prev_idx),
                "entries": [],
                "leader_commit": self.commit_index,
            }
            try:
                resp = await self.transport.send_append_entries(self.node_id, pid, req)
            except asyncio.CancelledError:
                raise
            except Exception:
                return "error"
            resp_term = int(resp.get("term", 0))
            if resp_term > term:
                if resp_term > self.log.current_term:
                    self._become_follower(resp_term, leader_id=None)
                return "higher_term"
            if resp_term == term:
                return "ack"
            return "stale"

        tasks: set[asyncio.Task[str]] = {
            asyncio.create_task(_probe(pid)) for pid in self._peer_ids
        }
        acks = 1  # self
        try:
            while tasks and self._running and self.role == "leader" and self.log.current_term == term:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return False
                done, pending = await asyncio.wait(
                    tasks,
                    timeout=min(remaining, 0.05),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                tasks = pending
                for finished in done:
                    res = finished.result()
                    if res == "higher_term":
                        return False
                    if res == "ack":
                        acks += 1
                        if acks >= self._quorum:
                            return self.role == "leader" and self.log.current_term == term
            return acks >= self._quorum and self.role == "leader" and self.log.current_term == term
        finally:
            for t in tasks:
                t.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
