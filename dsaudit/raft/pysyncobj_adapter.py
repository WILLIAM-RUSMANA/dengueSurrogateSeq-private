"""Optional PySyncObj consensus fallback behind the same interface as RaftNode.

Per ``distributed_proj.md`` §3.1 and §4.1, this adapter wraps ``pysyncobj``
when installed and raises a clear ``ImportError`` with installation guidance
otherwise.
"""

from __future__ import annotations

import asyncio
from typing import Any

from dsaudit.raft.node import NotLeaderError, RaftConfig

try:
    import pysyncobj  # type: ignore[import-not-found]
    from pysyncobj import SyncObj, SyncObjConf, replicated  # type: ignore[import-not-found]

    HAS_PYSYNCOBJ = True
except ImportError:
    pysyncobj = None
    SyncObj = None
    SyncObjConf = None
    replicated = None
    HAS_PYSYNCOBJ = False


class PySyncObjConsensus:
    """Consensus adapter implementing the RaftNode interface via PySyncObj."""

    def __init__(self, config: RaftConfig, state_machine: Any) -> None:
        if not HAS_PYSYNCOBJ:
            raise ImportError(
                "PySyncObjConsensus requires the optional 'pysyncobj' package, which is "
                "not installed. Install it with `pip install pysyncobj` or use the "
                "built-in `dsaudit.raft.RaftNode` implementation."
            )
        self.config = config
        self.node_id = config.node_id
        self.state_machine = state_machine
        self._applied_index: int = 0
        self._sync_obj: Any = None

    async def start(self) -> None:
        """Start the underlying PySyncObj replica."""
        sm = self.state_machine
        adapter = self

        class _ReplicatedSM(SyncObj):  # type: ignore[valid-type,misc]
            def __init__(self, self_addr: str, partner_addrs: list[str], conf: Any) -> None:
                super().__init__(self_addr, partner_addrs, conf=conf)

            @replicated  # type: ignore[misc]
            def apply_command(self, command: dict[str, Any]) -> Any:
                adapter._applied_index += 1
                term = int(getattr(self, "_SyncObj__raftCurrentTerm", 1))
                return sm.apply(command, adapter._applied_index, term)

        self_addr = self.config.self_url.replace("http://", "").replace("https://", "")
        partners = [
            url.replace("http://", "").replace("https://", "")
            for pid, url in self.config.peers.items()
            if pid != self.node_id
        ]
        conf = SyncObjConf(
            dynamicMembershipChange=False,
            fullDumpFile=f"{self.config.data_dir}/pysyncobj.dump" if self.config.data_dir else None,
        )
        self._sync_obj = _ReplicatedSM(self_addr, partners, conf)

    async def stop(self) -> None:
        """Destroy the underlying PySyncObj replica."""
        if self._sync_obj is not None:
            self._sync_obj.destroy()
            self._sync_obj = None

    def is_leader(self) -> bool:
        if self._sync_obj is None:
            return False
        return bool(self._sync_obj._isLeader())

    def leader_url(self) -> str | None:
        if self._sync_obj is None:
            return None
        leader = self._sync_obj._getLeader()
        return str(leader) if leader is not None else None

    async def propose(self, command: dict[str, Any], timeout: float = 10.0) -> Any:
        if not self.is_leader():
            raise NotLeaderError("Node is not the PySyncObj leader", leader_url=self.leader_url())
        loop = asyncio.get_running_loop()
        return await asyncio.wait_for(
            loop.run_in_executor(None, lambda: self._sync_obj.apply_command(command, sync=True)),
            timeout=timeout,
        )

    async def read_index(self, timeout: float = 5.0) -> int:
        if not self.is_leader():
            raise NotLeaderError("Node is not the PySyncObj leader", leader_url=self.leader_url())
        # Propose a lightweight NOOP barrier to guarantee linearizable read ordering
        await self.propose({"op": "NOOP"}, timeout=timeout)
        return self._applied_index

    def status(self) -> dict[str, Any]:
        raw = self._sync_obj.getStatus() if self._sync_obj is not None else {}
        return {
            "node_id": self.node_id,
            "backend": "pysyncobj",
            "role": "leader" if self.is_leader() else "follower",
            "leader_url": self.leader_url(),
            "last_applied": self._applied_index,
            "state_hash": self.state_machine.state_hash(),
            "raw": raw,
        }
