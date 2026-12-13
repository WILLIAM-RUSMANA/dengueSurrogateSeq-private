"""HTTP/JSON control-plane API for dsaudit v2.

Mounts all worker, submission, status, debug, and dashboard routes on an
`AsyncHTTPServer`. Write endpoints and linearizable reads require Raft
leadership; followers respond with HTTP 307 + leader Location/hint (or 503
when no leader is currently known).
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from ..net.http import (
    AsyncHTTPServer,
    Request,
    Response,
    html_response,
    json_response,
    redirect_response,
)
from .scheduler import LeaderScheduler
from .statemachine import AuditStateMachine, CommandError, validate_command

_DASHBOARD_PATH = Path(__file__).parent / "dashboard" / "index.html"


def _is_not_leader_exc(exc: BaseException) -> bool:
    name = type(exc).__name__.lower()
    return "notleader" in name or "not_leader" in name


class ControlAPI:
    """Control-plane HTTP API backed by Raft + AuditStateMachine."""

    def __init__(
        self,
        raft_node: Any,
        sm: AuditStateMachine,
        scheduler: LeaderScheduler | None,
        peer_urls: dict[str, str],
        cache_nodes: list[str] | None = None,
    ) -> None:
        self.raft = raft_node
        self.sm = sm
        self.scheduler = scheduler
        self.peer_urls: dict[str, str] = {
            k: v.rstrip("/") for k, v in (peer_urls or {}).items()
        }
        self.cache_nodes: list[str] = list(cache_nodes or [])

    def mount_routes(self, server: AsyncHTTPServer) -> None:
        """Register all control-plane HTTP routes on `server`."""
        # Write endpoints (leader-only; followers return 307/503). Wrapped so a
        # body field that cannot be converted (e.g. "n": "abc") is a 400.
        w = self._bad_request_on_conversion
        server.add_route("POST", "/v2/runs", w(self.handle_submit_run))
        server.add_route("POST", "/v2/claim", w(self.handle_claim))
        server.add_route("POST", "/v2/renew", w(self.handle_renew))
        server.add_route("POST", "/v2/ack", w(self.handle_ack))
        server.add_route("POST", "/v2/nack", w(self.handle_nack))
        server.add_route("POST", "/v2/workers/register", w(self.handle_register_worker))
        server.add_route("POST", "/v2/ncbi/permit", self.handle_ncbi_permit)

        # Read / debug / dashboard endpoints
        server.add_route("GET", "/v2/status", self.handle_status)
        server.add_route("GET", "/v2/runs/{run_id}/status", self.handle_run_status)
        server.add_route("GET", "/v2/runs/{run_id}/results", self.handle_run_results)
        server.add_route("GET", "/v2/tasks/{task_id}/outputs", self.handle_task_outputs)
        server.add_route("GET", "/v2/debug/state", self.handle_debug_state)
        server.add_route("GET", "/", self.handle_dashboard)

        # Dashboard demo: start runs, verify parity, inject container faults.
        from .demo import DemoAPI

        DemoAPI(self).mount_routes(server)

    @staticmethod
    def _bad_request_on_conversion(handler: Any) -> Any:
        async def wrapped(req: Request) -> Response:
            try:
                return await handler(req)
            except (TypeError, ValueError, KeyError) as exc:
                return json_response(
                    {"error": "invalid_request", "detail": f"{type(exc).__name__}: {exc}"},
                    status=400,
                )

        return wrapped

    # ------------------------------------------------------------ Raft helpers
    def _node_id(self) -> str:
        return str(getattr(self.raft, "node_id", "unknown"))

    def _role(self) -> str:
        r = getattr(self.raft, "role", "follower")
        return str(r.value if hasattr(r, "value") else r).lower()

    def _term(self) -> int:
        if hasattr(self.raft, "current_term"):
            return int(self.raft.current_term)
        return int(getattr(self.raft, "term", 0))

    def _leader_id(self) -> str | None:
        lid = getattr(self.raft, "leader_id", None)
        return str(lid) if lid is not None else None

    def _leader_url(self, leader_id: str | None = None) -> str | None:
        lid = leader_id if leader_id is not None else self._leader_id()
        if not lid:
            return None
        return self.peer_urls.get(lid)

    def _commit_index(self) -> int:
        return int(getattr(self.raft, "commit_index", 0))

    def _last_applied(self) -> int:
        return int(getattr(self.raft, "last_applied", self.sm.last_applied_index))

    def _events(self) -> list[dict[str, Any]]:
        ev = getattr(self.raft, "events", None)
        if callable(ev):
            ev = ev()
        return list(ev) if ev else []

    def _log_digest(self) -> str:
        ld = getattr(self.raft, "log_digest", None)
        if callable(ld):
            return str(ld())
        return str(ld) if ld is not None else ""

    def _now(self) -> float:
        clk = getattr(self.raft, "clock", None)
        if callable(clk):
            return float(clk())
        return time.time()

    def _not_leader_response(
        self, req: Request, hint_leader_id: str | None = None
    ) -> Response:
        leader_id = hint_leader_id or self._leader_id()
        leader_url = self._leader_url(leader_id)
        if leader_id and leader_url and leader_id != self._node_id():
            location = f"{leader_url}{req.path}"
            if req.query:
                qs = urlencode([(k, v) for k, vals in req.query.items() for v in vals])
                if qs:
                    location = f"{location}?{qs}"
            return redirect_response(
                location,
                status=307,
                body_json={
                    "error": "not_leader",
                    "leader_id": leader_id,
                    "leader_url": leader_url,
                },
            )
        return json_response(
            {
                "error": "no_leader",
                "leader_id": leader_id,
                "leader_url": None,
            },
            status=503,
        )

    async def _propose_or_error(
        self, req: Request, command: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, Response | None]:
        if not self.raft.is_leader():
            return None, self._not_leader_response(req)
        # Never let a malformed command into the replicated log (audit F1).
        try:
            validate_command(command)
        except CommandError as exc:
            return None, json_response(
                {"error": "invalid_command", "detail": str(exc)}, status=400
            )
        try:
            res = await self.raft.propose(command)
            if isinstance(res, dict) and res.get("rejected") is True:
                return None, json_response(
                    {"error": "rejected_command", "detail": res.get("error")},
                    status=422,
                )
            return res, None
        except Exception as exc:
            if _is_not_leader_exc(exc):
                hint = getattr(exc, "leader_id", None)
                return None, self._not_leader_response(req, hint_leader_id=hint)
            return None, json_response(
                {
                    "error": "quorum_unavailable",
                    "detail": f"{type(exc).__name__}: {exc}",
                },
                status=503,
            )

    async def _ensure_linearizable(self, req: Request) -> Response | None:
        stale = (req.query_param("stale") or "").lower()
        if stale in ("1", "true", "yes"):
            return None
        if not self.raft.is_leader():
            return self._not_leader_response(req)
        try:
            await self.raft.read_index()
            return None
        except Exception as exc:
            if _is_not_leader_exc(exc):
                hint = getattr(exc, "leader_id", None)
                return self._not_leader_response(req, hint_leader_id=hint)
            return json_response(
                {
                    "error": "read_index_failed",
                    "detail": f"{type(exc).__name__}: {exc}",
                },
                status=503,
            )

    @staticmethod
    def _parse_json(req: Request) -> tuple[dict[str, Any] | None, Response | None]:
        try:
            body = req.json()
        except (ValueError, UnicodeDecodeError) as exc:
            return None, json_response(
                {"error": "invalid_json", "detail": str(exc)}, status=400
            )
        if body is None:
            return {}, None
        if not isinstance(body, dict):
            return None, json_response(
                {"error": "invalid_json", "detail": "expected JSON object"}, status=400
            )
        return body, None

    # --------------------------------------------------------- Write handlers
    async def handle_submit_run(self, req: Request) -> Response:
        if not self.raft.is_leader():
            return self._not_leader_response(req)
        body, err = self._parse_json(req)
        if err is not None:
            return err
        assert body is not None

        now = self._now()
        run_id = str(body.get("run_id") or f"run-{int(now * 1000)}")
        cmd = {
            "op": "SUBMIT",
            "run_id": run_id,
            "tasks": body.get("tasks") or [],
            "versions": body.get("versions") or {},
            "config": body.get("config") or {},
            "now": now,
            # Discard previous tasks and results first, atomically with this
            # insert. Absent/false keeps the normal behaviour, where tasks an
            # earlier run already finished are not scheduled again.
            "reset": bool(body.get("reset", False)),
        }
        res, err_resp = await self._propose_or_error(req, cmd)
        if err_resp is not None:
            return err_resp
        assert res is not None
        return json_response(
            {
                "run_id": res["run_id"],
                "inserted": res["inserted"],
                "total": res["total"],
            }
        )

    async def handle_claim(self, req: Request) -> Response:
        if not self.raft.is_leader():
            return self._not_leader_response(req)
        body, err = self._parse_json(req)
        if err is not None:
            return err
        assert body is not None

        if "worker" not in body:
            return json_response({"error": "missing_field", "field": "worker"}, status=400)

        cmd = {
            "op": "CLAIM",
            "worker": str(body["worker"]),
            "n": int(body.get("n", 1)),
            "partition": body.get("partition"),
            "now": self._now(),
            "lease_ms": int(body.get("lease_ms", 3000)),
            "preferred_keys": body.get("preferred_keys"),
            "run_id": body.get("run_id"),
        }
        res, err_resp = await self._propose_or_error(req, cmd)
        if err_resp is not None:
            return err_resp
        assert res is not None
        return json_response(
            {
                "claimed": res["claimed"],
                "remaining": res["remaining"],
            }
        )

    async def handle_renew(self, req: Request) -> Response:
        if not self.raft.is_leader():
            return self._not_leader_response(req)
        body, err = self._parse_json(req)
        if err is not None:
            return err
        assert body is not None

        cmd = {
            "op": "RENEW",
            "worker": str(body.get("worker", "")),
            "leases": body.get("leases") or [],
            "now": self._now(),
            "lease_ms": int(body.get("lease_ms", 3000)),
        }
        res, err_resp = await self._propose_or_error(req, cmd)
        if err_resp is not None:
            return err_resp
        assert res is not None
        return json_response(
            {
                "renewed": res["renewed"],
                "rejected": res["rejected"],
                "lease_expires": res.get("lease_expires"),
            }
        )

    async def handle_ack(self, req: Request) -> Response:
        if not self.raft.is_leader():
            return self._not_leader_response(req)
        body, err = self._parse_json(req)
        if err is not None:
            return err
        assert body is not None

        if "task_id" not in body:
            return json_response({"error": "missing_field", "field": "task_id"}, status=400)

        cmd = {
            "op": "ACK",
            "task_id": str(body["task_id"]),
            "worker": str(body.get("worker", "")),
            "token": body.get("token"),
            "results": body.get("results") or [],
            "snapshots": body.get("snapshots") or [],
            "log": body.get("log") or {},
            "now": self._now(),
            "outputs": body.get("outputs"),
        }
        res, err_resp = await self._propose_or_error(req, cmd)
        if err_resp is not None:
            return err_resp
        assert res is not None
        return json_response(
            {
                "ok": bool(res.get("ok", True)),
                "late_ack": bool(res.get("late_ack", False)),
                "released": res.get("released", []),
            }
        )

    async def handle_nack(self, req: Request) -> Response:
        if not self.raft.is_leader():
            return self._not_leader_response(req)
        body, err = self._parse_json(req)
        if err is not None:
            return err
        assert body is not None

        if "task_id" not in body:
            return json_response({"error": "missing_field", "field": "task_id"}, status=400)

        cmd = {
            "op": "NACK",
            "task_id": str(body["task_id"]),
            "worker": str(body.get("worker", "")),
            "token": body.get("token"),
            "error": str(body.get("error", "")),
            "log": body.get("log") or {},
            "max_attempts": int(body.get("max_attempts", 4)),
            "permanent": bool(body.get("permanent", False)),
            "backoff_base": float(body.get("backoff_base", 0.05)),
            "now": self._now(),
        }
        res, err_resp = await self._propose_or_error(req, cmd)
        if err_resp is not None:
            return err_resp
        assert res is not None
        return json_response(res)

    async def handle_register_worker(self, req: Request) -> Response:
        if not self.raft.is_leader():
            return self._not_leader_response(req)
        body, err = self._parse_json(req)
        if err is not None:
            return err
        assert body is not None

        if "worker_id" not in body:
            return json_response(
                {"error": "missing_field", "field": "worker_id"}, status=400
            )

        cmd = {
            "op": "REGISTER_WORKER",
            "worker_id": str(body["worker_id"]),
            "host": str(body.get("host", "unknown")),
            "pid": int(body.get("pid", 0)),
            "now": self._now(),
        }
        res, err_resp = await self._propose_or_error(req, cmd)
        if err_resp is not None:
            return err_resp
        assert res is not None
        return json_response(res)

    async def handle_ncbi_permit(self, req: Request) -> Response:
        if not self.raft.is_leader():
            return self._not_leader_response(req)
        if self.scheduler is None:
            return json_response({"granted": True, "wait_s": 0.0})
        wait_s = await self.scheduler.ncbi_bucket.acquire()
        if not self.raft.is_leader():
            return self._not_leader_response(req)
        return json_response({"granted": True, "wait_s": round(wait_s, 6)})

    # ---------------------------------------------------------- Read handlers
    async def handle_status(self, req: Request) -> Response:
        err_resp = await self._ensure_linearizable(req)
        if err_resp is not None:
            return err_resp

        summary = self.sm.status_summary()
        leader_id = self._leader_id()
        return json_response(
            {
                "node_id": self._node_id(),
                "role": self._role(),
                "term": self._term(),
                "leader_id": leader_id,
                "leader_url": self._leader_url(leader_id),
                "commit_index": self._commit_index(),
                "last_applied": self._last_applied(),
                "counts": summary["counts"],
                "workers": summary["workers"],
                "metrics": summary["metrics"],
                "runs": summary["runs"],
                "cache_nodes": list(self.cache_nodes),
                "peers": dict(self.peer_urls),
                "events": self._events()[-50:],
            }
        )

    async def handle_run_status(self, req: Request) -> Response:
        err_resp = await self._ensure_linearizable(req)
        if err_resp is not None:
            return err_resp

        run_id = req.path_params["run_id"]
        counts = self.sm.counts(run_id=run_id)
        summary = self.sm.status_summary(run_id=run_id)
        if counts["total"] == 0 and run_id not in self.sm.runs:
            status_str = "not_found"
        elif counts["total"] > 0 and (counts["done"] + counts["failed"]) == counts["total"]:
            status_str = "complete"
        else:
            status_str = "running"

        leader_id = self._leader_id()
        return json_response(
            {
                "run_id": run_id,
                "status": status_str,
                "counts": counts,
                "metrics": summary["metrics"],
                "failed_tasks": self.sm.failed_tasks(run_id=run_id),
                "results_checksum": summary["metrics"]["results_checksum"],
                "node_id": self._node_id(),
                "role": self._role(),
                "term": self._term(),
                "leader_id": leader_id,
                "leader_url": self._leader_url(leader_id),
                "commit_index": self._commit_index(),
                "last_applied": self._last_applied(),
            }
        )

    async def handle_run_results(self, req: Request) -> Response:
        err_resp = await self._ensure_linearizable(req)
        if err_resp is not None:
            return err_resp

        run_id = req.path_params["run_id"]
        results = self.sm.results_data(run_id=run_id)
        counts = self.sm.counts(run_id=run_id)
        summary = self.sm.status_summary(run_id=run_id)
        return json_response(
            {
                "run_id": run_id,
                "n_results": len(results),
                "checksum": self.sm.results_checksum(run_id=run_id),
                "results": results,
                "counts": counts,
                "metrics": summary["metrics"],
            }
        )

    async def handle_task_outputs(self, req: Request) -> Response:
        # Linearizable (leader + ReadIndex): a follower or a freshly elected
        # leader that has not applied the upstream ACK yet must not answer
        # "no outputs" (audit F2). Followers redirect to the leader.
        err_resp = await self._ensure_linearizable(req)
        if err_resp is not None:
            return err_resp
        task_id = req.path_params["task_id"]
        task = self.sm.tasks.get(task_id)
        if task is None:
            return json_response(
                {"error": "unknown_task", "task_id": task_id}, status=404
            )
        if task["state"] != "done":
            return json_response(
                {
                    "error": "outputs_not_available",
                    "task_id": task_id,
                    "state": task["state"],
                },
                status=409,
            )
        return json_response(
            {
                "task_id": task_id,
                "outputs": self.sm.get_outputs(task_id),
            }
        )

    async def handle_debug_state(self, req: Request) -> Response:
        # Local read only (NO ReadIndex) so checker.py can inspect every node
        # including followers and partitioned replicas.
        dump = self.sm.debug_dump()
        return json_response(
            {
                "node_id": self._node_id(),
                "role": self._role(),
                "term": self._term(),
                "leader_id": self._leader_id(),
                "commit_index": self._commit_index(),
                "last_applied": self._last_applied(),
                "log_digest": self._log_digest(),
                "events": self._events(),
                **dump,
            }
        )

    async def handle_dashboard(self, req: Request) -> Response:
        if _DASHBOARD_PATH.exists():
            html = _DASHBOARD_PATH.read_text(encoding="utf-8")
        else:
            html = "<!doctype html><html><body><h1>dsaudit v2 Control Plane</h1></body></html>"
        return html_response(html)
