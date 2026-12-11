"""Control-plane node server bundling AsyncHTTPServer + RaftNode + AuditStateMachine + LeaderScheduler + ControlAPI.

Runnable as a standalone process or container entrypoint:
    python -m dsaudit.control.server --id ctl-1 --host 0.0.0.0 --port 8001 \
        --peers ctl-1=http://ctl-1:8001,ctl-2=http://ctl-2:8002,ctl-3=http://ctl-3:8003 \
        --data-dir /data/ctl-1
"""

from __future__ import annotations

import argparse
import asyncio
import json
import signal
import sys
from typing import Any, Callable

from ..net.http import AsyncHTTPServer
from .api import ControlAPI
from .scheduler import LeaderScheduler
from .statemachine import AuditStateMachine


def _parse_peers(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    raw = raw.strip()
    if not raw:
        return {}
    if raw.startswith("{"):
        parsed = json.loads(raw)
        return {str(k): str(v).rstrip("/") for k, v in parsed.items()}
    out: dict[str, str] = {}
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError(f"Invalid peer entry {item!r}; expected id=url")
        k, v = item.split("=", 1)
        out[k.strip()] = v.strip().rstrip("/")
    return out


class ControlNodeServer:
    """One complete control-plane node serving both Raft RPCs and the Control API."""

    def __init__(
        self,
        node_id: str,
        host: str = "127.0.0.1",
        port: int = 0,
        peers: dict[str, str] | None = None,
        data_dir: str = "",
        raft_kwargs: dict[str, Any] | None = None,
        scheduler_kwargs: dict[str, Any] | None = None,
        fault_filter: Any = None,
        clock: Callable[[], float] | None = None,
        cache_nodes: list[str] | None = None,
    ) -> None:
        self.node_id = str(node_id)
        self.host = str(host)
        self.port = int(port)
        self.peers: dict[str, str] = {
            str(k): str(v).rstrip("/") for k, v in (peers or {}).items()
        }
        self.data_dir = str(data_dir)
        self.raft_kwargs: dict[str, Any] = dict(raft_kwargs or {})
        self.scheduler_kwargs: dict[str, Any] = dict(scheduler_kwargs or {})
        self.fault_filter = fault_filter
        self.clock = clock
        self.cache_nodes: list[str] = list(cache_nodes or [])

        public_host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        self.url: str = f"http://{public_host}:{self.port}" if self.port else ""

        self.sm: AuditStateMachine = AuditStateMachine()
        self.server: AsyncHTTPServer | None = None
        self.transport: Any = None
        self.raft: Any = None
        self.scheduler: LeaderScheduler | None = None
        self.api: ControlAPI | None = None
        self._started: bool = False

    async def start(self) -> None:
        """Bind HTTP server, mount Raft + Control API routes, and start Raft + scheduler."""
        if self._started:
            return

        # Lazy import so statemachine/api unit tests do not require dsaudit.raft at import time.
        from ..raft import HttpTransport, RaftConfig, RaftNode

        self.server = AsyncHTTPServer()
        bound_port = await self.server.start(host=self.host, port=self.port)
        self.port = int(bound_port)

        public_host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        if self.node_id in self.peers and self.peers[self.node_id]:
            self.url = self.peers[self.node_id].rstrip("/")
        else:
            self.url = f"http://{public_host}:{self.port}"

        all_peer_urls = dict(self.peers)
        all_peer_urls[self.node_id] = self.url
        remote_peers = {k: v for k, v in all_peer_urls.items() if k != self.node_id}

        self.transport = HttpTransport(
            node_id=self.node_id,
            peers=remote_peers,
            fault_filter=self.fault_filter,
        )

        cfg_kwargs = dict(self.raft_kwargs)
        cfg_kwargs.setdefault("node_id", self.node_id)
        cfg_kwargs.setdefault("self_url", self.url)
        cfg_kwargs.setdefault("peers", remote_peers)
        cfg_kwargs.setdefault("data_dir", self.data_dir)
        raft_cfg = RaftConfig(**cfg_kwargs)

        self.raft = RaftNode(
            config=raft_cfg,
            state_machine=self.sm,
            transport=self.transport,
            clock=self.clock,
        )

        self.scheduler = LeaderScheduler(
            raft_node=self.raft,
            sm=self.sm,
            **self.scheduler_kwargs,
        )

        self.api = ControlAPI(
            raft_node=self.raft,
            sm=self.sm,
            scheduler=self.scheduler,
            peer_urls=all_peer_urls,
            cache_nodes=self.cache_nodes,
        )

        # Mount both Raft RPC and Control API routes synchronously right after bind
        self.transport.mount_routes(self.server, self.raft)
        self.api.mount_routes(self.server)

        await self.raft.start()
        await self.scheduler.start()
        self._started = True

    async def stop(self) -> None:
        """Gracefully stop scheduler, Raft node, and HTTP server."""
        if not self._started:
            return
        self._started = False

        if self.scheduler is not None:
            try:
                await self.scheduler.stop()
            except Exception:
                pass
        if self.raft is not None:
            try:
                await self.raft.stop()
            except Exception:
                pass
        if self.server is not None:
            try:
                await self.server.stop()
            except Exception:
                pass

    def debug_state(self) -> dict[str, Any]:
        """Return local debug state snapshot matching GET /v2/debug/state."""
        dump = self.sm.debug_dump()
        if self.raft is None:
            return {
                "node_id": self.node_id,
                "role": "stopped",
                "term": 0,
                "leader_id": None,
                "commit_index": 0,
                "last_applied": self.sm.last_applied_index,
                "log_digest": "",
                "events": [],
                **dump,
            }
        ld = getattr(self.raft, "log_digest", None)
        log_digest = str(ld()) if callable(ld) else str(ld or "")
        events = list(getattr(self.raft, "events", []) or [])
        role = getattr(self.raft, "role", "follower")
        role_str = str(role.value if hasattr(role, "value") else role).lower()
        term = int(
            getattr(self.raft, "current_term", getattr(self.raft, "term", 0))
        )
        return {
            "node_id": self.node_id,
            "role": role_str,
            "term": term,
            "leader_id": getattr(self.raft, "leader_id", None),
            "commit_index": int(getattr(self.raft, "commit_index", 0)),
            "last_applied": int(
                getattr(self.raft, "last_applied", self.sm.last_applied_index)
            ),
            "log_digest": log_digest,
            "events": events,
            **dump,
        }


async def _serve_forever(args: argparse.Namespace) -> None:
    peers = _parse_peers(args.peers)
    cache_nodes = [
        c.strip() for c in (args.cache_nodes or "").split(",") if c.strip()
    ]
    raft_kwargs: dict[str, Any] = {}
    if args.election_min_ms is not None:
        raft_kwargs["election_timeout_min_ms"] = args.election_min_ms
    if args.election_max_ms is not None:
        raft_kwargs["election_timeout_max_ms"] = args.election_max_ms
    if args.heartbeat_ms is not None:
        raft_kwargs["heartbeat_ms"] = args.heartbeat_ms
    if args.no_fsync:
        raft_kwargs["fsync"] = False

    scheduler_kwargs: dict[str, Any] = {
        "grace_s": args.grace_s,
        "ncbi_rate": args.ncbi_rate,
        "enable_backup_tasks": args.enable_backup_tasks,
    }

    node = ControlNodeServer(
        node_id=args.id,
        host=args.host,
        port=args.port,
        peers=peers,
        data_dir=args.data_dir,
        raft_kwargs=raft_kwargs,
        scheduler_kwargs=scheduler_kwargs,
        cache_nodes=cache_nodes,
    )
    await node.start()
    print(
        f"[dsaudit-ctl] node={node.node_id} listening on {node.host}:{node.port} "
        f"(url={node.url}, peers={len(peers)})",
        flush=True,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                loop.add_signal_handler(sig, stop_event.set)
            except (NotImplementedError, RuntimeError):
                pass

    try:
        await stop_event.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await node.stop()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Run a dsaudit v2 replicated control-plane node."
    )
    parser.add_argument("--id", required=True, help="Unique node ID (e.g., ctl-1)")
    parser.add_argument("--host", default="0.0.0.0", help="Bind host address")
    parser.add_argument("--port", type=int, default=8001, help="Bind TCP port")
    parser.add_argument(
        "--peers",
        default="",
        help="Comma-separated id=url list or JSON dict of peer control nodes",
    )
    parser.add_argument("--data-dir", default="", help="Persistent Raft log directory")
    parser.add_argument(
        "--cache-nodes",
        default="",
        help="Comma-separated list of Redis cache shard URLs for dashboard display",
    )
    parser.add_argument("--election-min-ms", type=int, default=None)
    parser.add_argument("--election-max-ms", type=int, default=None)
    parser.add_argument("--heartbeat-ms", type=int, default=None)
    parser.add_argument("--grace-s", type=float, default=3.0)
    parser.add_argument("--ncbi-rate", type=float, default=3.0)
    parser.add_argument("--enable-backup-tasks", action="store_true")
    parser.add_argument("--no-fsync", action="store_true")

    args = parser.parse_args(argv)
    try:
        asyncio.run(_serve_forever(args))
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()
