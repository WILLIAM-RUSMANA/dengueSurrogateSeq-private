"""Raft RPC transports (in-memory and HTTP/1.1) and network fault injection."""

from __future__ import annotations

import abc
import asyncio
import copy
import json
import random
from typing import TYPE_CHECKING, Any

from dsaudit.net.http import AsyncHTTPServer, Request, Response, http_request, json_response

if TYPE_CHECKING:
    from dsaudit.raft.node import RaftNode


class FaultFilter:
    """Controllable network fault injector for partitions, isolation, pauses, and netem."""

    def __init__(self, seed: int | None = None) -> None:
        self._isolated: set[str] = set()
        self._partitions: list[tuple[set[str], set[str]]] = []
        self._paused: set[str] = set()
        self._delay_ms: float = 0.0
        self._loss_prob: float = 0.0
        self._rng = random.Random(seed)

    def isolate(self, node_id: str) -> None:
        """Drop all traffic to and from ``node_id``."""
        self._isolated.add(str(node_id))

    def unisolate(self, node_id: str) -> None:
        """Remove ``node_id`` from the isolated set."""
        self._isolated.discard(str(node_id))

    def partition(self, group_a: set[str], group_b: set[str]) -> None:
        """Drop all traffic between ``group_a`` and ``group_b`` in both directions."""
        self._partitions.append(({str(x) for x in group_a}, {str(x) for x in group_b}))

    def heal(self) -> None:
        """Clear all isolations, partitions, and node pauses."""
        self._isolated.clear()
        self._partitions.clear()
        self._paused.clear()

    def set_netem(
        self,
        delay_ms: float = 0.0,
        loss_prob: float = 0.0,
        seed: int | None = None,
    ) -> None:
        """Configure simulated one-way latency (ms) and packet loss probability [0, 1]."""
        self._delay_ms = max(0.0, float(delay_ms))
        self._loss_prob = max(0.0, min(1.0, float(loss_prob)))
        if seed is not None:
            self._rng = random.Random(seed)

    def pause(self, node_id: str) -> None:
        """Simulate a paused/frozen node (drops all inbound and outbound RPCs)."""
        self._paused.add(str(node_id))

    def resume(self, node_id: str) -> None:
        """Resume a previously paused node."""
        self._paused.discard(str(node_id))

    def is_paused(self, node_id: str) -> bool:
        return str(node_id) in self._paused

    def should_drop(self, src: str, dst: str) -> bool:
        """Return True if an RPC from ``src`` to ``dst`` should be dropped."""
        src_s = str(src)
        dst_s = str(dst)
        if src_s in self._paused or dst_s in self._paused:
            return True
        if src_s != dst_s and (src_s in self._isolated or dst_s in self._isolated):
            return True
        for group_a, group_b in self._partitions:
            if (src_s in group_a and dst_s in group_b) or (src_s in group_b and dst_s in group_a):
                return True
        if self._loss_prob > 0.0 and self._rng.random() < self._loss_prob:
            return True
        return False

    def get_delay_s(self, src: str, dst: str) -> float:
        """Return simulated one-way delay in seconds for an RPC from ``src`` to ``dst``."""
        if self._delay_ms <= 0.0:
            return 0.0
        return self._delay_ms / 1000.0


class Transport(abc.ABC):
    """Abstract Raft RPC transport."""

    bytes_sent: int = 0

    def get_bytes_sent(self, node_id: str) -> int:
        return self.bytes_sent

    @abc.abstractmethod
    async def send_request_vote(
        self, src_id: str, dst_id: str, req: dict[str, Any]
    ) -> dict[str, Any]:
        """Send a RequestVote RPC and return the decoded response dict."""

    @abc.abstractmethod
    async def send_append_entries(
        self, src_id: str, dst_id: str, req: dict[str, Any]
    ) -> dict[str, Any]:
        """Send an AppendEntries RPC and return the decoded response dict."""

    @abc.abstractmethod
    async def send_install_snapshot(
        self, src_id: str, dst_id: str, req: dict[str, Any]
    ) -> dict[str, Any]:
        """Send an InstallSnapshot RPC and return the decoded response dict."""


class InMemoryTransport(Transport):
    """In-process Raft RPC transport with full FaultFilter support."""

    def __init__(self, fault_filter: FaultFilter | None = None) -> None:
        self.fault_filter: FaultFilter = fault_filter if fault_filter is not None else FaultFilter()
        self._nodes: dict[str, RaftNode] = {}
        self.bytes_sent: int = 0
        self.bytes_sent_by_node: dict[str, int] = {}

    def register(self, node_id_or_node: str | RaftNode, node: RaftNode | None = None) -> None:
        if node is None:
            target = node_id_or_node
            node_id = target.node_id  # type: ignore[union-attr]
        else:
            node_id = str(node_id_or_node)
            target = node
        self._nodes[node_id] = target  # type: ignore[assignment]

    def unregister(self, node_id: str) -> None:
        self._nodes.pop(str(node_id), None)

    def get_bytes_sent(self, node_id: str) -> int:
        return self.bytes_sent_by_node.get(str(node_id), 0)

    def _account_bytes(self, src_id: str, req: dict[str, Any]) -> None:
        size = len(json.dumps(req, separators=(",", ":"), default=str).encode("utf-8"))
        self.bytes_sent += size
        self.bytes_sent_by_node[src_id] = self.bytes_sent_by_node.get(src_id, 0) + size

    async def _dispatch(
        self,
        src_id: str,
        dst_id: str,
        method_name: str,
        req: dict[str, Any],
    ) -> dict[str, Any]:
        if self.fault_filter.should_drop(src_id, dst_id):
            raise ConnectionError(f"RPC dropped by fault filter: {src_id} -> {dst_id}")
        delay = self.fault_filter.get_delay_s(src_id, dst_id)
        if delay > 0.0:
            await asyncio.sleep(delay)
        target = self._nodes.get(dst_id)
        if target is None or not getattr(target, "_running", True):
            raise ConnectionError(f"Peer {dst_id!r} is unreachable")
        self._account_bytes(src_id, req)
        handler = getattr(target, method_name)
        resp = await handler(copy.deepcopy(req))
        if self.fault_filter.should_drop(dst_id, src_id):
            raise ConnectionError(f"RPC reply dropped by fault filter: {dst_id} -> {src_id}")
        return copy.deepcopy(resp)

    async def send_request_vote(
        self, src_id: str, dst_id: str, req: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._dispatch(src_id, dst_id, "handle_request_vote", req)

    async def send_append_entries(
        self, src_id: str, dst_id: str, req: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._dispatch(src_id, dst_id, "handle_append_entries", req)

    async def send_install_snapshot(
        self, src_id: str, dst_id: str, req: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._dispatch(src_id, dst_id, "handle_install_snapshot", req)


class HttpTransport(Transport):
    """Real TCP HTTP/1.1 JSON Raft transport built on ``dsaudit.net.http``."""

    def __init__(
        self,
        node_id: str,
        peers: dict[str, str],
        fault_filter: FaultFilter | None = None,
        timeout: float = 1.0,
    ) -> None:
        self.node_id = str(node_id)
        self.peers: dict[str, str] = {str(k): str(v).rstrip("/") for k, v in peers.items()}
        self.fault_filter = fault_filter
        self.timeout = float(timeout)
        self.bytes_sent: int = 0

    async def _post(
        self,
        src_id: str,
        dst_id: str,
        endpoint: str,
        req: dict[str, Any],
    ) -> dict[str, Any]:
        if self.fault_filter is not None:
            if self.fault_filter.should_drop(src_id, dst_id):
                raise ConnectionError(f"RPC dropped by fault filter: {src_id} -> {dst_id}")
            delay = self.fault_filter.get_delay_s(src_id, dst_id)
            if delay > 0.0:
                await asyncio.sleep(delay)

        base_url = self.peers.get(dst_id)
        if not base_url:
            raise ConnectionError(f"Unknown peer {dst_id!r}")

        payload = json.dumps(req, separators=(",", ":"), default=str).encode("utf-8")
        self.bytes_sent += len(payload)

        status, _hdrs, body = await http_request(
            "POST",
            f"{base_url}{endpoint}",
            body=payload,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=self.timeout,
        )
        if self.fault_filter is not None and self.fault_filter.should_drop(dst_id, src_id):
            raise ConnectionError(f"RPC reply dropped by fault filter: {dst_id} -> {src_id}")
        if status != 200:
            raise ConnectionError(f"Peer {dst_id} returned HTTP {status} on {endpoint}")
        return json.loads(body.decode("utf-8"))

    async def send_request_vote(
        self, src_id: str, dst_id: str, req: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._post(src_id, dst_id, "/raft/vote", req)

    async def send_append_entries(
        self, src_id: str, dst_id: str, req: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._post(src_id, dst_id, "/raft/append", req)

    async def send_install_snapshot(
        self, src_id: str, dst_id: str, req: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._post(src_id, dst_id, "/raft/snapshot", req)

    @staticmethod
    def mount_routes(server: AsyncHTTPServer, node: RaftNode) -> None:
        """Mount the three Raft JSON POST endpoints on a shared AsyncHTTPServer."""

        async def handle_vote(req: Request) -> Response:
            payload = req.json()
            resp = await node.handle_request_vote(payload)
            return json_response(resp)

        async def handle_append(req: Request) -> Response:
            payload = req.json()
            resp = await node.handle_append_entries(payload)
            return json_response(resp)

        async def handle_snapshot(req: Request) -> Response:
            payload = req.json()
            resp = await node.handle_install_snapshot(payload)
            return json_response(resp)

        server.add_route("POST", "/raft/vote", handle_vote)
        server.add_route("POST", "/raft/append", handle_append)
        server.add_route("POST", "/raft/snapshot", handle_snapshot)


def mount_routes(server: AsyncHTTPServer, node: RaftNode) -> None:
    """Module-level convenience wrapper for ``HttpTransport.mount_routes``."""
    HttpTransport.mount_routes(server, node)
