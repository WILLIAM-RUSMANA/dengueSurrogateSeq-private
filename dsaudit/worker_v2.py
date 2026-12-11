"""Networked HTTP worker v2 with renewable leases, 307 redirect following,
cluster-wide NCBI rate limiting, pause simulation, and idempotent ACK retry.

Implements distributed_proj.md §4.3 (leases & fencing), §4.4 (scheduling &
cluster rate limiting), and §5.1 (DAG upstream output fetching).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import socket
import time
import traceback
from typing import Any
from urllib.parse import urlsplit

from .cache import make_cache
from .net.http import HTTPClientError, http_request
from .source import LiveNcbiSource, PermanentError, SnapshotSource, TransientError
from .tasks import Ctx, Dataset, execute_with_outputs


def _extract_base_url(location: str, fallback: str) -> str:
    sp = urlsplit(location)
    if sp.scheme and sp.netloc:
        return f"{sp.scheme}://{sp.netloc}"
    return fallback.rstrip("/")


def _decode_json_body(body: bytes) -> Any:
    if not body:
        return None
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return body.decode("utf-8", errors="replace")


class ControlClient:
    """HTTP JSON client for the Raft control plane.

    Tracks the current leader URL, follows 307 redirects (via Location header
    or JSON `leader_url`), and rotates across `control_urls` with exponential
    backoff on connection failures, timeouts, or 503 responses.
    """

    def __init__(
        self,
        control_urls: list[str],
        timeout: float = 5.0,
        max_retries: int = 20,
        base_backoff: float = 0.05,
        max_backoff: float = 1.0,
    ):
        if not control_urls:
            raise ValueError("control_urls must be non-empty")
        self.control_urls: list[str] = [u.rstrip("/") for u in control_urls]
        self.leader_url: str = self.control_urls[0]
        self.timeout = float(timeout)
        self.max_retries = int(max_retries)
        self.base_backoff = float(base_backoff)
        self.max_backoff = float(max_backoff)
        self._rr_index = 0
        self.stats = {
            "requests": 0,
            "redirects": 0,
            "retries": 0,
            "failures": 0,
        }

    def _next_url(self, exclude: str | None = None) -> str:
        n = len(self.control_urls)
        if n == 1:
            return self.control_urls[0]
        for _ in range(n):
            self._rr_index = (self._rr_index + 1) % n
            cand = self.control_urls[self._rr_index]
            if cand != exclude:
                return cand
        return self.control_urls[0]

    def _remember_url(self, base_url: str) -> None:
        base_url = base_url.rstrip("/")
        if base_url and base_url not in self.control_urls:
            self.control_urls.append(base_url)

    async def request(
        self,
        method: str,
        path: str,
        json_body: Any = None,
        max_retries: int | None = None,
        timeout: float | None = None,
    ) -> tuple[int, Any]:
        retries = self.max_retries if max_retries is None else int(max_retries)
        req_timeout = self.timeout if timeout is None else float(timeout)
        if not path.startswith("/"):
            path = "/" + path

        target = self.leader_url or self.control_urls[0]
        last_err: Exception | None = None
        last_status: int | None = None
        last_data: Any = None
        redirect_hops = 0
        max_redirects = max(8, len(self.control_urls) * 3)

        attempt = 0
        while attempt <= retries:
            url = target + path
            self.stats["requests"] += 1
            try:
                status, headers, raw_body = await http_request(
                    method, url, json_body=json_body, timeout=req_timeout
                )
            except (HTTPClientError, TimeoutError, OSError) as exc:
                last_err = exc
                self.stats["failures"] += 1
                self.stats["retries"] += 1
                target = self._next_url(exclude=target)
                self.leader_url = target
                attempt += 1
                if attempt > retries:
                    break
                delay = min(self.base_backoff * (1.5 ** (attempt - 1)), self.max_backoff)
                await asyncio.sleep(delay)
                continue

            data = _decode_json_body(raw_body)

            # Follow 307 / 308 / 301 / 302 leader redirects immediately
            if status in (307, 308, 301, 302):
                self.stats["redirects"] += 1
                redirect_hops += 1
                loc = headers.get("location")
                body_leader = data.get("leader_url") if isinstance(data, dict) else None
                new_base = None
                if isinstance(body_leader, str) and body_leader.strip():
                    new_base = _extract_base_url(body_leader.strip(), target)
                elif loc:
                    new_base = _extract_base_url(loc, target)

                if new_base and new_base != target and redirect_hops <= max_redirects:
                    self._remember_url(new_base)
                    self.leader_url = new_base
                    target = new_base
                    continue

                # Redirect loop or missing target: rotate & back off
                target = self._next_url(exclude=target)
                self.leader_url = target
                attempt += 1
                self.stats["retries"] += 1
                if attempt > retries:
                    last_status, last_data = status, data
                    break
                delay = min(self.base_backoff * (1.5 ** (attempt - 1)), self.max_backoff)
                await asyncio.sleep(delay)
                continue

            # Retryable control-plane states (election in progress, unavailable)
            if status in (502, 503, 504):
                last_status, last_data = status, data
                self.stats["retries"] += 1
                body_leader = data.get("leader_url") if isinstance(data, dict) else None
                if isinstance(body_leader, str) and body_leader.strip():
                    new_base = _extract_base_url(body_leader.strip(), target)
                    self._remember_url(new_base)
                    target = new_base
                else:
                    target = self._next_url(exclude=target)
                self.leader_url = target
                attempt += 1
                if attempt > retries:
                    break
                delay = min(self.base_backoff * (1.5 ** (attempt - 1)), self.max_backoff)
                await asyncio.sleep(delay)
                continue

            # Success or non-retryable 4xx/5xx from live leader
            self.leader_url = target
            return status, data

        if last_status is not None:
            return last_status, last_data
        raise HTTPClientError(
            f"ControlClient failed {method} {path} after {retries + 1} attempts: {last_err}"
        )

    async def get(self, path: str, **kwargs) -> tuple[int, Any]:
        return await self.request("GET", path, **kwargs)

    async def post(self, path: str, json_body: Any = None, **kwargs) -> tuple[int, Any]:
        return await self.request("POST", path, json_body=json_body, **kwargs)

    async def close(self) -> None:
        return None


class RemoteNcbiRateLimiter:
    """Cluster-wide NCBI rate limiter backed by the leader's POST /v2/ncbi/permit."""

    def __init__(
        self,
        client: ControlClient,
        loop: asyncio.AbstractEventLoop | None = None,
        worker_id: str | None = None,
    ):
        self.client = client
        self.loop = loop
        self.worker_id = worker_id or f"w-{os.getpid()}"
        self.permits_acquired = 0

    async def acquire_async(self) -> None:
        while True:
            status, data = await self.client.post(
                "/v2/ncbi/permit",
                json_body={"worker_id": self.worker_id},
            )
            if status == 200:
                if isinstance(data, dict):
                    granted = data.get("granted", data.get("allowed", True))
                    if not granted:
                        wait_s = float(data.get("wait_s", data.get("retry_after", 0.1)) or 0.1)
                        await asyncio.sleep(max(0.05, wait_s))
                        continue
                self.permits_acquired += 1
                return
            if status == 429:
                wait_s = 0.2
                if isinstance(data, dict):
                    wait_s = float(data.get("wait_s", data.get("retry_after", 0.2)) or 0.2)
                await asyncio.sleep(max(0.05, wait_s))
                continue
            raise HTTPClientError(f"POST /v2/ncbi/permit returned HTTP {status}: {data!r}")

    def acquire(self) -> None:
        """Synchronous acquire compatible with LiveNcbiSource.fetch()."""
        if self.loop is not None and self.loop.is_running():
            fut = asyncio.run_coroutine_threadsafe(self.acquire_async(), self.loop)
            fut.result()
        else:
            asyncio.run(self.acquire_async())


class NetworkWorker:
    """Stateless networked worker speaking HTTP/JSON to the Raft control plane."""

    def __init__(
        self,
        worker_id: str,
        control_urls: list[str],
        cfg: dict | None = None,
        cache=None,
        dataset=None,
        event_log_path: str | None = None,
        pause_event: asyncio.Event | None = None,
        partition: int | None = None,
        preferred_keys: list[str] | None = None,
    ):
        self.worker_id = worker_id
        self.control_urls = list(control_urls)
        self.cfg = dict(cfg or {})
        self.client = ControlClient(
            self.control_urls,
            timeout=float(self.cfg.get("http_timeout", 5.0)),
            max_retries=int(self.cfg.get("http_retries", 20)),
        )
        if cache is not None:
            self.cache = cache
        else:
            ckind = self.cfg.get("cache", "off")
            if ckind == "sharded":
                self.cache = make_cache(
                    ckind,
                    redis_url=self.cfg.get("redis_url"),
                    shard_urls=self.cfg.get("shard_urls"),
                    vnodes=int(self.cfg.get("vnodes", 128)),
                    singleflight=bool(self.cfg.get("singleflight", True)),
                )
            else:
                self.cache = make_cache(ckind, self.cfg.get("redis_url"))
        self.dataset = (
            dataset
            if dataset is not None
            else Dataset(
                scale=int(self.cfg.get("scale", 1)),
                max_seqs=self.cfg.get("max_seqs"),
            )
        )
        self.event_log_path = event_log_path
        self.pause_event = pause_event
        self.partition = partition if partition is not None else self.cfg.get("partition")
        self.preferred_keys = (
            list(preferred_keys)
            if preferred_keys is not None
            else (
                list(self.cfg["preferred_keys"])
                if self.cfg.get("preferred_keys") is not None
                else None
            )
        )

        self.acked_task_ids: list[str] = []
        self.stats: dict[str, Any] = {
            "tasks_claimed": 0,
            "tasks_acked": 0,
            "tasks_nacked": 0,
            "renewals_sent": 0,
            "renewals_ok": 0,
            "renewals_failed": 0,
            "late_acks": 0,
            "errors": 0,
            "upstream_fetches": 0,
        }

        self._stop_event = asyncio.Event()
        self._active_leases: dict[str, Any] = {}
        self._renew_task: asyncio.Task[Any] | None = None

    def stop(self) -> None:
        """Signal the worker and its renewal loop to stop cleanly."""
        self._stop_event.set()

    def _append_event(self, record: dict) -> None:
        if not self.event_log_path:
            return
        parent = os.path.dirname(self.event_log_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(self.event_log_path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, sort_keys=True, default=str) + "\n")
            fh.flush()

    async def _sleep_or_stop(self, seconds: float) -> bool:
        """Sleep up to `seconds`, returning False early if stop was requested."""
        if self._stop_event.is_set():
            return False
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)
            return False
        except asyncio.TimeoutError:
            return True

    async def _wait_if_paused(self) -> bool:
        """Block while pause_event is cleared (simulating SIGSTOP).

        Returns False if stop() was requested while paused.
        """
        if self._stop_event.is_set():
            return False
        if self.pause_event is None or self.pause_event.is_set():
            return True
        wait_unpause = asyncio.create_task(self.pause_event.wait())
        wait_stop = asyncio.create_task(self._stop_event.wait())
        try:
            done, pending = await asyncio.wait(
                [wait_unpause, wait_stop],
                return_when=asyncio.FIRST_COMPLETED,
            )
            for p in pending:
                p.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
        except asyncio.CancelledError:
            wait_unpause.cancel()
            wait_stop.cancel()
            raise
        return not self._stop_event.is_set()

    def _make_source(self, loop: asyncio.AbstractEventLoop):
        if self.cfg.get("source") == "live":
            limiter = RemoteNcbiRateLimiter(
                self.client, loop=loop, worker_id=self.worker_id
            )
            return LiveNcbiSource(limiter)
        return SnapshotSource(sim_latency_ms=float(self.cfg.get("sim_latency_ms", 0.0)))

    async def _register(self) -> None:
        payload = {
            "worker_id": self.worker_id,
            "pid": os.getpid(),
            "host": socket.gethostname(),
            "partition": self.partition,
            "preferred_keys": self.preferred_keys or [],
        }
        try:
            await self.client.post("/v2/workers/register", json_body=payload)
        except Exception:
            # Registration failure is non-fatal; claim retries will discover leader.
            pass

    async def _renew_loop(self, lease_s: float) -> None:
        interval = max(0.05, lease_s / 3.0)
        while not self._stop_event.is_set():
            if not await self._sleep_or_stop(interval):
                break
            if not await self._wait_if_paused():
                break
            active = list(self._active_leases.items())
            if not active:
                continue
            leases_payload = [
                {"task_id": tid, "token": tok} for tid, tok in active
            ]
            self.stats["renewals_sent"] += 1
            try:
                status, _data = await self.client.post(
                    "/v2/renew",
                    json_body={
                        "worker_id": self.worker_id,
                        "worker": self.worker_id,
                        "leases": leases_payload,
                        "lease_s": lease_s,
                        "lease_ms": int(lease_s * 1000),
                    },
                    max_retries=3,
                )
                if status == 200:
                    self.stats["renewals_ok"] += 1
                else:
                    self.stats["renewals_failed"] += 1
            except Exception:
                self.stats["renewals_failed"] += 1

    async def _fetch_upstream_outputs(self, task: dict) -> dict | None:
        kind = task["kind"]
        payload = (
            task["payload"]
            if isinstance(task["payload"], dict)
            else json.loads(task["payload"])
        )
        dep_ids: list[str] = []
        if kind == "compare":
            align_tid = payload.get("align_task_id")
            if align_tid:
                dep_ids = [align_tid]
            elif task.get("depends_on"):
                dep_ids = list(task["depends_on"])
        elif kind == "aggregate":
            dep_ids = []
        elif task.get("depends_on"):
            dep_ids = list(task["depends_on"])

        if not dep_ids:
            return None

        upstream: dict[str, Any] = {}
        for dep_id in dep_ids:
            status, body = await self.client.get(f"/v2/tasks/{dep_id}/outputs")
            if status != 200 or not isinstance(body, dict) or "outputs" not in body:
                # Never run a dependent task without its upstream output (audit F2):
                # raising here NACKs the task as transient so it is retried later.
                raise TransientError(
                    f"upstream outputs for {dep_id} unavailable "
                    f"(HTTP {status}: {body!r:.200})"
                )
            upstream[dep_id] = body["outputs"]
        return upstream or None

    async def _claim_batch(self, lease_s: float) -> tuple[list[dict], bool]:
        """Claim a batch of tasks. Returns (tasks, queue_done)."""
        status, data = await self.client.post(
            "/v2/claim",
            json_body={
                "worker_id": self.worker_id,
                "worker": self.worker_id,
                "n": int(self.cfg.get("prefetch", 1)),
                "lease_s": lease_s,
                "lease_ms": int(lease_s * 1000),
                "partition": self.partition,
                "preferred_keys": self.preferred_keys or [],
                "run_id": self.cfg.get("run_id"),
            },
        )
        if status != 200 or data is None:
            return [], False
        if isinstance(data, list):
            return data, False
        if isinstance(data, dict):
            tasks = (
                data.get("claimed")
                if "claimed" in data
                else data.get("tasks")
            ) or []
            done_flag = bool(data.get("done") or data.get("all_done"))
            remaining = data.get("remaining")
            total = data.get("total")
            if not tasks and done_flag:
                return [], True
            if not tasks and remaining == 0:
                if total is not None and total > 0:
                    return [], True
                if self.stats["tasks_claimed"] > 0:
                    return [], True
                if await self._check_status_complete(require_nonempty=True):
                    return [], True
            return tasks, False
        return [], False

    async def _check_status_complete(self, require_nonempty: bool = False) -> bool:
        try:
            status, data = await self.client.get("/v2/status", max_retries=2)
            if status != 200 or not isinstance(data, dict):
                return False
            counts = data.get("counts") if isinstance(data.get("counts"), dict) else data
            total = counts.get("total", 0)
            if not total:
                return False
            if require_nonempty and total > 0:
                # For a partitioned worker whose own partition had 0 tasks,
                # remaining==0 + total>0 means nothing will ever arrive in its partition.
                if self.partition is not None:
                    return True
            done = counts.get("done", 0)
            failed = counts.get("failed", 0)
            if done + failed >= total:
                return True
            if data.get("status") in ("complete", "completed"):
                return True
        except Exception:
            pass
        return False

    async def run(self) -> dict[str, Any]:
        """Register, run lease renewal, and process tasks until done or stopped."""
        loop = asyncio.get_running_loop()
        lease_s = float(self.cfg.get("lease_s", 5.0))
        idle_poll = float(self.cfg.get("idle_poll_s", 0.05))
        exit_on_empty = bool(self.cfg.get("exit_on_empty", True))
        ack_retries = int(self.cfg.get("ack_retries", 50))
        task_delay_s = float(self.cfg.get("task_delay_s", 0.0))

        source = self._make_source(loop)
        ctx = Ctx(
            source,
            self.cache,
            self.dataset,
            worker=self.worker_id,
            inject_every=int(self.cfg.get("inject_every", 0)),
        )

        await self._register()
        self._renew_task = asyncio.create_task(self._renew_loop(lease_s))
        empty_polls = 0

        try:
            while not self._stop_event.is_set():
                if not await self._wait_if_paused():
                    break

                try:
                    claimed, queue_done = await self._claim_batch(lease_s)
                except Exception:
                    self.stats["errors"] += 1
                    if not await self._sleep_or_stop(idle_poll):
                        break
                    continue

                if not claimed:
                    if queue_done and exit_on_empty:
                        break
                    empty_polls += 1
                    if exit_on_empty and empty_polls >= 5:
                        if await self._check_status_complete():
                            break
                    if not await self._sleep_or_stop(idle_poll):
                        break
                    continue

                empty_polls = 0
                for row in claimed:
                    if self._stop_event.is_set():
                        break
                    task_id = row["task_id"]
                    token = row.get(
                        "token",
                        row.get("lease_token", row.get("fencing_token")),
                    )
                    attempt = int(row.get("attempt", row.get("attempts", 1)))
                    raw_payload = row["payload"]
                    payload = (
                        raw_payload
                        if isinstance(raw_payload, dict)
                        else json.loads(raw_payload)
                    )
                    task = {
                        "task_id": task_id,
                        "kind": row["kind"],
                        "payload": payload,
                        "depends_on": row.get("depends_on") or [],
                    }

                    self.stats["tasks_claimed"] += 1
                    self._active_leases[task_id] = token

                    if not await self._wait_if_paused():
                        self._active_leases.pop(task_id, None)
                        break

                    t0 = time.time()
                    st = ctx.cache.stats
                    before = st.snapshot()
                    req0 = ctx.source.requests
                    ctx.new_snapshots = []

                    try:
                        upstream_outputs = await self._fetch_upstream_outputs(task)
                        if task_delay_s > 0:
                            if not await self._sleep_or_stop(task_delay_s):
                                self._active_leases.pop(task_id, None)
                                break
                        results, outputs = await asyncio.to_thread(
                            execute_with_outputs,
                            task,
                            ctx,
                            attempt,
                            upstream_outputs,
                        )
                    except Exception as exc:
                        if not await self._wait_if_paused():
                            self._active_leases.pop(task_id, None)
                            break
                        self._active_leases.pop(task_id, None)
                        transient = not isinstance(exc, PermanentError)
                        log = {
                            "kind": task["kind"],
                            "attempt": attempt,
                            "started": t0,
                            "finished": time.time(),
                        }
                        err_msg = f"{type(exc).__name__}: {exc}"
                        self.stats["tasks_nacked"] += 1
                        self.stats["errors"] += 1
                        try:
                            await self.client.post(
                                "/v2/nack",
                                json_body={
                                    "task_id": task_id,
                                    "worker_id": self.worker_id,
                                    "worker": self.worker_id,
                                    "token": token,
                                    "error": err_msg,
                                    "permanent": not transient,
                                    "transient": transient,
                                    "max_attempts": int(self.cfg.get("max_attempts", 4)),
                                    "backoff_base": float(self.cfg.get("backoff_base", 0.05)),
                                    "log": log,
                                },
                                max_retries=ack_retries,
                            )
                        except Exception:
                            pass
                        self._append_event({
                            "event": "nack",
                            "ts": time.time(),
                            "worker_id": self.worker_id,
                            "task_id": task_id,
                            "token": token,
                            "attempt": attempt,
                            "error": err_msg,
                            "permanent": not transient,
                        })
                        if self.cfg.get("debug"):
                            traceback.print_exc()
                        continue

                    t1 = time.time()
                    after = st.snapshot()
                    req_delta = ctx.source.requests - req0
                    self.stats["upstream_fetches"] += req_delta
                    log = {
                        "kind": task["kind"],
                        "attempt": attempt,
                        "started": t0,
                        "finished": t1,
                        "cache_hits": after[0] - before[0],
                        "cache_misses": after[1] - before[1],
                        "cache_stale": after[2] - before[2],
                        "cache_s": after[4] - before[4],
                        "upstream_requests": req_delta,
                    }

                    # Pause check BEFORE sending ACK (accurately simulates SIGSTOP mid-task)
                    if not await self._wait_if_paused():
                        self._active_leases.pop(task_id, None)
                        break

                    ack_payload = {
                        "task_id": task_id,
                        "worker_id": self.worker_id,
                        "worker": self.worker_id,
                        "token": token,
                        "results": results,
                        "snapshots": list(ctx.new_snapshots),
                        "log": log,
                        "outputs": outputs,
                    }

                    # Retry ACK idempotently on leader failover until 200 OK
                    ack_status, ack_resp = await self.client.post(
                        "/v2/ack",
                        json_body=ack_payload,
                        max_retries=ack_retries,
                    )
                    self._active_leases.pop(task_id, None)
                    if ack_status == 200:
                        self.acked_task_ids.append(task_id)
                        self.stats["tasks_acked"] += 1
                        if isinstance(ack_resp, dict) and ack_resp.get("late_ack"):
                            self.stats["late_acks"] += 1
                        self._append_event({
                            "event": "ack_ok",
                            "ts": time.time(),
                            "worker_id": self.worker_id,
                            "task_id": task_id,
                            "token": token,
                            "attempt": attempt,
                            "status": ack_status,
                            "late_ack": bool(
                                isinstance(ack_resp, dict) and ack_resp.get("late_ack")
                            ),
                        })
                    else:
                        self.stats["errors"] += 1
                        self._append_event({
                            "event": "ack_failed",
                            "ts": time.time(),
                            "worker_id": self.worker_id,
                            "task_id": task_id,
                            "token": token,
                            "attempt": attempt,
                            "status": ack_status,
                            "response": ack_resp,
                        })
        finally:
            self._stop_event.set()
            if self._renew_task is not None:
                self._renew_task.cancel()
                await asyncio.gather(self._renew_task, return_exceptions=True)
                self._renew_task = None
            await self.client.close()

        return dict(self.stats)


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m dsaudit.worker_v2",
        description="Networked dsaudit v2 worker with renewable leases.",
    )
    ap.add_argument(
        "--worker-id",
        default=f"w-{socket.gethostname()}-{os.getpid()}",
        help="Unique worker identifier",
    )
    ap.add_argument(
        "--control-urls",
        required=True,
        help="Comma-separated list of control-plane base URLs",
    )
    ap.add_argument("--lease-s", type=float, default=5.0)
    ap.add_argument("--prefetch", type=int, default=1)
    ap.add_argument("--source", choices=("snapshot", "live"), default="snapshot")
    ap.add_argument("--sim-latency-ms", type=float, default=0.0)
    ap.add_argument("--cache", choices=("off", "memory", "redis", "sharded"), default="off")
    ap.add_argument("--redis-url", default=None)
    ap.add_argument("--shard-urls", default=None)
    ap.add_argument("--scale", type=int, default=1)
    ap.add_argument("--max-seqs", type=int, default=None)
    ap.add_argument("--partition", type=int, default=None)
    ap.add_argument("--preferred-keys", default=None)
    ap.add_argument("--event-log", default=None)
    ap.add_argument("--inject-every", type=int, default=0)
    ap.add_argument("--idle-poll-s", type=float, default=0.05)
    ap.add_argument("--keep-alive", action="store_true", default=False)
    ap.add_argument("--debug", action="store_true", default=False)
    return ap.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    urls = [u.strip() for u in args.control_urls.split(",") if u.strip()]
    pref_keys = (
        [k.strip() for k in args.preferred_keys.split(",") if k.strip()]
        if args.preferred_keys
        else None
    )
    shard_urls = (
        [u.strip() for u in args.shard_urls.split(",") if u.strip()]
        if args.shard_urls
        else None
    )
    cfg = {
        "lease_s": args.lease_s,
        "prefetch": args.prefetch,
        "source": args.source,
        "sim_latency_ms": args.sim_latency_ms,
        "cache": args.cache,
        "redis_url": args.redis_url,
        "shard_urls": shard_urls,
        "scale": args.scale,
        "max_seqs": args.max_seqs,
        "inject_every": args.inject_every,
        "idle_poll_s": args.idle_poll_s,
        "exit_on_empty": not args.keep_alive,
        "debug": args.debug,
    }
    worker = NetworkWorker(
        worker_id=args.worker_id,
        control_urls=urls,
        cfg=cfg,
        event_log_path=args.event_log,
        partition=args.partition,
        preferred_keys=pref_keys,
    )
    stats = asyncio.run(worker.run())
    print(json.dumps({"worker_id": worker.worker_id, "stats": stats}, sort_keys=True))


if __name__ == "__main__":
    main()
