"""Client-side consistent-hash ring with virtual nodes (§4.5, §6.5).

Maps cache keys to physical shards using SHA-256 truncated to a 64-bit
unsigned integer and virtual nodes ``f"{node}#vn{i}"`` ordered clockwise
around the ring.  When one of ``m`` shards leaves, the expected fraction of
keys remapped is ``1/m`` (compared to ``(m-1)/m`` under modulo hashing), and
load imbalance ``max/mean`` decreases as virtual nodes ``V`` grow
(Karger et al. 1997).
"""

from __future__ import annotations

import bisect
import hashlib
from collections.abc import Iterable


def _hash64(value: str) -> int:
    """Return a deterministic unsigned 64-bit SHA-256 digest prefix."""
    return int.from_bytes(hashlib.sha256(value.encode("utf-8")).digest()[:8], "big")


class ConsistentHashRing:
    """Consistent-hash ring supporting virtual nodes and clockwise preference lists."""

    def __init__(self, nodes: list[str] | None = None, vnodes: int = 128) -> None:
        if vnodes < 1:
            raise ValueError("vnodes must be >= 1")
        self.vnodes = int(vnodes)
        self._nodes: list[str] = []
        self._positions: list[int] = []
        self._ring_nodes: list[str] = []
        if nodes:
            seen: set[str] = set()
            for node in nodes:
                if node not in seen:
                    seen.add(node)
                    self._nodes.append(node)
            self._rebuild()

    def _rebuild(self) -> None:
        pairs: list[tuple[int, str]] = []
        for node in self._nodes:
            for i in range(self.vnodes):
                pairs.append((_hash64(f"{node}#vn{i}"), node))
        pairs.sort(key=lambda item: (item[0], item[1]))
        self._positions = [pos for pos, _ in pairs]
        self._ring_nodes = [node for _, node in pairs]

    @property
    def nodes(self) -> list[str]:
        """Physical nodes currently on the ring."""
        return list(self._nodes)

    def add_node(self, node: str) -> None:
        """Add a physical node with ``self.vnodes`` virtual replicas (idempotent)."""
        if node in self._nodes:
            return
        self._nodes.append(node)
        self._rebuild()

    def remove_node(self, node: str) -> None:
        """Remove a physical node and all its virtual replicas."""
        if node not in self._nodes:
            raise KeyError(f"node {node!r} not in ring")
        self._nodes.remove(node)
        self._rebuild()

    def get_node(self, key: str) -> str:
        """Return the primary physical node responsible for ``key``."""
        if not self._positions:
            raise ValueError("consistent hash ring has no nodes")
        idx = bisect.bisect_right(self._positions, _hash64(key))
        if idx == len(self._positions):
            idx = 0
        return self._ring_nodes[idx]

    def get_preference_list(self, key: str, k: int = 2) -> list[str]:
        """Return up to ``k`` distinct physical nodes clockwise from ``key``."""
        if not self._positions or k <= 0:
            return []
        target = min(k, len(self._nodes))
        n_pos = len(self._positions)
        start = bisect.bisect_right(self._positions, _hash64(key))
        pref: list[str] = []
        seen: set[str] = set()
        for step in range(n_pos):
            node = self._ring_nodes[(start + step) % n_pos]
            if node not in seen:
                seen.add(node)
                pref.append(node)
                if len(pref) == target:
                    break
        return pref

    def distribution(self, keys: Iterable[str]) -> dict[str, int]:
        """Count how many keys map to each physical node."""
        if not self._nodes:
            return {}
        counts = {node: 0 for node in self._nodes}
        for key in keys:
            counts[self.get_node(key)] += 1
        return counts

    def imbalance(self, keys: Iterable[str]) -> float:
        """Return load imbalance ``max / mean`` across all nodes on the ring."""
        dist = self.distribution(keys)
        if not dist:
            return 0.0
        total = sum(dist.values())
        if total == 0:
            return 0.0
        mean = total / len(dist)
        return max(dist.values()) / mean

    def remap_fraction(self, keys: Iterable[str], removed_node: str) -> float:
        """Fraction of ``keys`` that move to a different node if ``removed_node`` leaves."""
        if removed_node not in self._nodes:
            raise KeyError(f"node {removed_node!r} not in ring")
        remaining = [n for n in self._nodes if n != removed_node]
        if not remaining:
            raise ValueError("cannot remove the only node in the ring")
        key_list = list(keys)
        if not key_list:
            return 0.0
        after = ConsistentHashRing(remaining, vnodes=self.vnodes)
        moved = sum(1 for k in key_list if self.get_node(k) != after.get_node(k))
        return moved / len(key_list)


def modulo_remap_fraction(
    nodes: list[str],
    keys: Iterable[str],
    removed_node: str,
) -> float:
    """Fraction of ``keys`` remapped under naive ``hash(key) % m`` when ``removed_node`` leaves."""
    if removed_node not in nodes:
        raise KeyError(f"node {removed_node!r} not in nodes")
    remaining = [n for n in nodes if n != removed_node]
    if not remaining:
        raise ValueError("cannot remove the only node")
    key_list = list(keys)
    if not key_list:
        return 0.0
    m_before = len(nodes)
    m_after = len(remaining)
    moved = 0
    for key in key_list:
        h = _hash64(key)
        if nodes[h % m_before] != remaining[h % m_after]:
            moved += 1
    return moved / len(key_list)
