"""Dashboard demo endpoints: start a run, check parity, and inject faults.

These routes exist so the whole demo can be driven from the browser instead of
`docker compose run --rm client submit` and `docker kill`. They are mounted on
every control node (leader or follower), so any dashboard port works.

    GET  /v2/demo/inputs                  what the input data contains
    POST /v2/demo/runs                    build a manifest and submit it
    GET  /v2/demo/runs/{run_id}/summary   the audit's scientific findings
    POST /v2/demo/runs/{run_id}/verify    sequential re-run + checksum compare
    GET  /v2/demo/containers              state of the dsaudit-* containers
    POST /v2/demo/containers/{name}/{action}   kill | pause | unpause | start

Run submission builds the same DAG manifest as `dsaudit submit` (see
dsaudit/submit.py) and POSTs it to /v2/runs through ControlClient, which
follows the 307 redirect to the leader over the cluster network. The browser
cannot follow that redirect itself: the leader URL (http://ctl-N:8000) only
resolves inside Docker.

Fault injection talks to the Docker Engine API over /var/run/docker.sock,
which deploy/compose.local-3node.yml mounts into the control nodes. Only the
cluster's own containers (dsaudit-ctl-N, dsaudit-worker-N, dsaudit-cache-N)
and only kill / pause / unpause / start are allowed. Without the socket the
endpoints answer 501 and the dashboard hides the buttons.
"""

from __future__ import annotations

import asyncio
import csv
import hashlib
import http.client
import json
import multiprocessing
import os
import re
import socket
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import quote

from ..net.http import AsyncHTTPServer, Request, Response, json_response

DOCKER_SOCK = os.environ.get("DOCKER_SOCK", "/var/run/docker.sock")
_CONTAINER_RE = re.compile(r"^dsaudit-(ctl|worker|cache)-\d+$")
_ACTIONS = {"kill", "pause", "unpause", "start"}

# Bounds for browser-supplied run parameters.
_MAX_BATCH = 1000


# ------------------------------------------------------------ run building
def _demo_params(body: dict[str, Any]) -> dict[str, Any]:
    max_seqs = int(body.get("max_seqs", 20))
    batch_size = int(body.get("batch_size", 25))
    if max_seqs < 0:
        raise ValueError("max_seqs must be >= 0 (0 = all sequences)")
    if not 1 <= batch_size <= _MAX_BATCH:
        raise ValueError(f"batch_size must be between 1 and {_MAX_BATCH}")
    return {
        "max_seqs": max_seqs,
        "batch_size": batch_size,
        "extract_align": bool(body.get("extract_align", True)),
    }


def build_manifest(params: dict[str, Any]) -> list[dict]:
    """Same manifest `dsaudit submit` builds (blocking: call in a thread)."""
    from ..config import DEFAULT_VERSIONS
    from ..tasks import Dataset, build_dag_manifest

    ds = Dataset(max_seqs=params["max_seqs"] or None)
    return build_dag_manifest(
        DEFAULT_VERSIONS,
        ds,
        batch_size=params["batch_size"],
        mode="dynamic",
        workers=3,
        include_extract_align=params["extract_align"],
        include_aggregate=True,
    )


def sequential_results(params: dict[str, Any]) -> dict[str, Any]:
    """Run the whole manifest in one process and return its logical results.

    Runs in a separate process (CPU-heavy), so the control node's event loop
    keeps sending Raft heartbeats meanwhile.
    """
    from ..cache import NullCache
    from ..source import SnapshotSource
    from ..store import canonical
    from ..tasks import Ctx, Dataset, run_sequential_v2

    t0 = time.perf_counter()
    tasks = build_manifest(params)
    ds = Dataset(max_seqs=params["max_seqs"] or None)
    ctx = Ctx(SnapshotSource(), NullCache(), ds, worker="seq-A")
    seq_results, _ = run_sequential_v2(tasks, ctx)
    # canonical() is how the cluster stores a result's scientific content, so
    # the two sides are compared in exactly the same form.
    return {
        "results": {k: canonical(v) for k, v in seq_results.items()},
        "wall_seq_s": round(time.perf_counter() - t0, 3),
    }


def summarize_results(results: dict[str, Any]) -> dict[str, Any]:
    """Turn a run's logical results into the audit's scientific findings.

    Result keys are prefixed by kind: prov| (provenance verdict per citation),
    refprof| (one reference's E region), aln| (an aligned sequence),
    cmp| (one circulating sequence vs one reference), agg| (run scope).
    The dashboard shows these, not the task mechanics.
    """
    from ..config import EPITOPES, TAK003_CANDIDATES, VACCINE_OF

    tak003 = {acc for accs in TAK003_CANDIDATES.values() for acc in accs}
    epitope_label = {(s, p): lbl for s, p, lbl, _ in EPITOPES}

    verdicts: dict[str, dict[str, Any]] = {}
    refs: dict[str, dict[str, Any]] = {}
    # (serotype, reference) -> running distance stats over circulating seqs
    pairs: dict[tuple[str, str], dict[str, Any]] = {}
    # (serotype, E position) -> the circulating sequences that differ from the
    # TAK-003 reference there. A set, because a serotype can have several
    # candidate TAK-003 records and one sequence must not be counted twice.
    epitope_hits: dict[tuple[str, int], set[str]] = {}
    engineered: list[dict[str, Any]] = []
    seqs_by_sero: dict[str, set[str]] = {}
    n_compare = 0

    for key, val in results.items():
        kind = key.split("|", 1)[0]
        if kind == "prov":
            acc = str(val.get("accession_version") or val.get("accession_cited") or "")
            base = acc.split(".")[0]
            # One accession can be cited by several papers; keep one row per
            # accession and count the citations.
            row = verdicts.setdefault(base, {
                "accession": base,
                "verdict": val.get("verdict"),
                "basis": val.get("verdict_basis"),
                "strain": val.get("strain"),
                "definition": val.get("definition"),
                "used_for": val.get("used_for") or VACCINE_OF.get(base),
                "citations": 0,
                "pmids": [],
            })
            row["citations"] += 1
            pmid = str(val.get("pmid") or "")
            if pmid and pmid not in row["pmids"]:
                row["pmids"].append(pmid)
        elif kind == "refprof":
            acc = str(val.get("accession") or "")
            refs[acc] = {
                "accession": acc,
                "serotype": val.get("serotype"),
                "nt_len": val.get("nt_len"),
                "aa_len": val.get("aa_len"),
                "is_tak003": acc in tak003,
                "vaccine": VACCINE_OF.get(acc),
            }
            for e in val.get("engineered") or []:
                engineered.append({"accession": acc, "serotype": val.get("serotype"), **e})
        elif kind == "cmp":
            if val.get("status") != "OK":
                continue
            n_compare += 1
            sero = str(val.get("serotype"))
            ref = str(val.get("reference"))
            sid = str(val.get("seq_id"))
            seqs_by_sero.setdefault(sero, set()).add(sid)
            nt_cols = val.get("nt_columns") or 0
            st = pairs.setdefault((sero, ref), {
                "serotype": sero, "reference": ref, "n": 0,
                "sum": 0.0, "min": None, "max": None,
                "aa_sum": 0, "is_tak003": ref in tak003,
                "vaccine": VACCINE_OF.get(ref),
            })
            d = (val.get("nt_mismatch") or 0) / nt_cols if nt_cols else 0.0
            st["n"] += 1
            st["sum"] += d
            st["aa_sum"] += val.get("aa_mismatch") or 0
            st["min"] = d if st["min"] is None else min(st["min"], d)
            st["max"] = d if st["max"] is None else max(st["max"], d)
            if ref in tak003:
                for pos in val.get("epitope_mismatch_positions") or []:
                    epitope_hits.setdefault((sero, int(pos)), set()).add(sid)

    distances = []
    for (sero, ref), st in sorted(pairs.items()):
        n = max(1, st["n"])
        distances.append({
            "serotype": sero,
            "reference": ref,
            "vaccine": st["vaccine"],
            "is_tak003": st["is_tak003"],
            "n_sequences": st["n"],
            "mean_distance": round(st["sum"] / n, 5),
            "min_distance": round(st["min"] or 0.0, 5),
            "max_distance": round(st["max"] or 0.0, 5),
            "mean_aa_mismatch": round(st["aa_sum"] / n, 2),
        })

    # Reference sensitivity: within one serotype, how much the mean distance
    # moves depending on which cited reference a study picks.
    spread = []
    for sero in sorted({d["serotype"] for d in distances}):
        rows = [d for d in distances if d["serotype"] == sero and d["is_tak003"]]
        if len(rows) < 2:
            continue
        lo = min(rows, key=lambda r: r["mean_distance"])
        hi = max(rows, key=lambda r: r["mean_distance"])
        spread.append({
            "serotype": sero,
            "lowest": lo["reference"], "lowest_mean": lo["mean_distance"],
            "highest": hi["reference"], "highest_mean": hi["mean_distance"],
            "delta": round(hi["mean_distance"] - lo["mean_distance"], 5),
            "pct_of_lowest": round(
                100 * (hi["mean_distance"] - lo["mean_distance"]) / lo["mean_distance"], 1
            ) if lo["mean_distance"] else 0.0,
        })

    epitopes = [
        {
            "serotype": s, "position": p,
            "label": epitope_label.get((s, p), ""),
            "n_differing": len(ids),
            "n_sequences": len(seqs_by_sero.get(s, ())),
        }
        for (s, p), ids in sorted(epitope_hits.items(), key=lambda kv: -len(kv[1]))
    ]

    verdict_counts: dict[str, int] = {}
    for row in verdicts.values():
        v = str(row.get("verdict") or "UNKNOWN")
        verdict_counts[v] = verdict_counts.get(v, 0) + 1

    return {
        "provenance": sorted(verdicts.values(), key=lambda r: r["accession"]),
        "verdict_counts": verdict_counts,
        "references": sorted(refs.values(), key=lambda r: (r["serotype"] or "", r["accession"])),
        "distances": distances,
        "reference_sensitivity": spread,
        "epitopes": epitopes,
        "engineered": engineered,
        "totals": {
            "comparisons": n_compare,
            "sequences": sum(len(v) for v in seqs_by_sero.values()),
            "by_serotype": {s: len(v) for s, v in sorted(seqs_by_sero.items())},
        },
    }


def describe_inputs() -> dict[str, Any]:
    """Summarise the input files baked into the image (blocking)."""
    from ..config import (CONTROL_ACCESSIONS, CORPUS_CSV, GENBANK_DIR,
                          SEROTYPES)
    from ..tasks import Dataset

    ds = Dataset()
    serotypes = []
    for s in SEROTYPES:
        circ, refs = ds.load(s)
        serotypes.append({
            "serotype": s,
            "file": os.path.relpath(ds.path(s), Path(CORPUS_CSV).parent),
            "circulating": len(circ),
            "references": len(refs),
        })
    with open(CORPUS_CSV, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    vaccine_rows = [r for r in rows if r["use_type"] == "VACCINE REFERENCE"]
    gb = sorted(p.name for p in Path(GENBANK_DIR).glob("*.gb"))
    return {
        "serotypes": serotypes,
        "corpus_rows": len(rows),
        "vaccine_reference_rows": len(vaccine_rows),
        "control_accessions": sorted(CONTROL_ACCESSIONS),
        "genbank_records": len(gb),
    }


# ------------------------------------------------------ Docker Engine API
class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float = 10.0) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._path)
        self.sock = s


def _docker(method: str, path: str) -> tuple[int, Any]:
    conn = _UnixHTTPConnection(DOCKER_SOCK)
    try:
        conn.request(method, path)
        resp = conn.getresponse()
        raw = resp.read()
        try:
            body = json.loads(raw) if raw else None
        except ValueError:
            body = raw.decode("utf-8", "replace")
        return resp.status, body
    finally:
        conn.close()


def docker_available() -> bool:
    return os.path.exists(DOCKER_SOCK)


def list_containers() -> list[dict[str, Any]]:
    filters = quote(json.dumps({"name": ["dsaudit-"]}))
    status, body = _docker("GET", f"/containers/json?all=1&filters={filters}")
    if status != 200 or not isinstance(body, list):
        raise RuntimeError(f"docker list failed: {status} {body!r}")
    out = []
    for c in body:
        name = (c.get("Names") or ["?"])[0].lstrip("/")
        if not _CONTAINER_RE.match(name):
            continue
        out.append({"name": name, "state": c.get("State"), "status": c.get("Status")})
    return sorted(out, key=lambda c: c["name"])


def container_action(name: str, action: str) -> tuple[int, Any]:
    path = f"/containers/{name}/{action}"
    if action == "kill":
        path += "?signal=SIGKILL"
    return _docker("POST", path)


# ------------------------------------------------------------------ routes
class DemoAPI:
    def __init__(self, control: Any) -> None:
        # `control` is the ControlAPI: gives peer URLs and the local state machine.
        self.control = control
        self._inputs: dict[str, Any] | None = None
        self._pool: ProcessPoolExecutor | None = None

    def mount_routes(self, server: AsyncHTTPServer) -> None:
        server.add_route("GET", "/v2/demo/inputs", self.handle_inputs)
        server.add_route("POST", "/v2/demo/runs", self.handle_start_run)
        server.add_route("GET", "/v2/demo/runs/{run_id}/summary", self.handle_summary)
        server.add_route("POST", "/v2/demo/runs/{run_id}/verify", self.handle_verify)
        server.add_route("GET", "/v2/demo/containers", self.handle_containers)
        server.add_route(
            "POST", "/v2/demo/containers/{name}/{action}", self.handle_container_action
        )

    def _peer_urls(self) -> list[str]:
        urls = list(self.control.peer_urls.values())
        return urls or ["http://127.0.0.1:8000"]

    async def handle_inputs(self, req: Request) -> Response:
        if self._inputs is None:
            self._inputs = await asyncio.to_thread(describe_inputs)
        return json_response(self._inputs)

    async def handle_start_run(self, req: Request) -> Response:
        from ..config import DEFAULT_VERSIONS
        from ..worker_v2 import ControlClient

        try:
            params = _demo_params(req.json() or {})
        except (TypeError, ValueError) as exc:
            return json_response({"error": "invalid_request", "detail": str(exc)}, status=400)

        tasks = await asyncio.to_thread(build_manifest, params)
        run_id = f"demo-{int(time.time() * 1000)}"
        client = ControlClient(self._peer_urls(), timeout=30.0, max_retries=20)
        try:
            status, body = await client.post(
                "/v2/runs",
                json_body={
                    # Always start from nothing: the dashboard exists to watch
                    # the audit actually run (and to break it mid-flight), so
                    # reusing an earlier run's results would leave it idle.
                    "reset": True,
                    "run_id": run_id,
                    "tasks": tasks,
                    "versions": DEFAULT_VERSIONS.as_dict(),
                    "config": {"mode": "dynamic", "workers": 3, **params},
                },
            )
        finally:
            await client.close()
        if status != 200 or not isinstance(body, dict):
            return json_response(
                {"error": "submit_failed", "status": status, "detail": body}, status=502
            )
        return json_response({
            "run_id": run_id,
            "params": params,
            "n_tasks": len(tasks),
            "scheduled": body.get("inserted", 0),
        })

    async def handle_summary(self, req: Request) -> Response:
        """The audit's findings for a run: verdicts, distances, epitope hits.

        A run holds only the results its own tasks produced; tasks an earlier
        run already finished keep that run's id. `all=1` summarises every
        result the cluster holds, which is what the dashboard shows.
        """
        sm = self.control.sm
        run_id = req.path_params["run_id"]
        scope_all = (req.query_param("all") or "").lower() in ("1", "true", "yes")
        if not scope_all and run_id not in sm.runs:
            return json_response({"error": "unknown_run", "run_id": run_id}, status=404)
        results = sm.results_data(run_id=None if scope_all else run_id)
        summary = await asyncio.to_thread(summarize_results, results)
        return json_response({
            "run_id": run_id,
            "scope": "cluster" if scope_all else "run",
            "n_results": len(results),
            **summary,
        })

    async def handle_verify(self, req: Request) -> Response:
        sm = self.control.sm
        run_id = req.path_params["run_id"]
        run = sm.runs.get(run_id)
        if run is None:
            return json_response({"error": "unknown_run", "run_id": run_id}, status=404)
        counts = sm.counts(run_id=run_id)
        # total == 0 means every task was already computed by an earlier run,
        # so there is nothing outstanding and the check can go ahead.
        if counts["done"] + counts["failed"] < counts["total"]:
            return json_response(
                {"error": "run_not_complete", "counts": counts}, status=409
            )
        cfg = run.get("config") or {}
        try:
            params = _demo_params(cfg)
        except (TypeError, ValueError) as exc:
            return json_response({"error": "not_a_demo_run", "detail": str(exc)}, status=400)

        # Snapshot the cluster's results BEFORE the sequential re-run, which
        # takes minutes on the full dataset. Starting another run resets the
        # store, so reading it afterwards would compare against whatever the
        # newer run had written by then and report phantom differences.
        stored = sm.results_raw()

        if self._pool is None:
            self._pool = ProcessPoolExecutor(
                max_workers=1, mp_context=multiprocessing.get_context("spawn")
            )
        loop = asyncio.get_running_loop()
        seq = await loop.run_in_executor(self._pool, sequential_results, params)
        seq_results: dict[str, str] = seq["results"]
        missing = sorted(k for k in seq_results if k not in stored)
        mismatched = sorted(
            k for k, v in seq_results.items() if k in stored and stored[k] != v
        )
        h_seq, h_dist = hashlib.sha256(), hashlib.sha256()
        for k in sorted(seq_results):
            h_seq.update(k.encode()); h_seq.update(b"\t")
            h_seq.update(seq_results[k].encode()); h_seq.update(b"\n")
            if k in stored:
                h_dist.update(k.encode()); h_dist.update(b"\t")
                h_dist.update(stored[k].encode()); h_dist.update(b"\n")
        return json_response({
            "run_id": run_id,
            "results_compared": len(seq_results),
            "dist_checksum": h_dist.hexdigest(),
            "seq_checksum": h_seq.hexdigest(),
            "seq_results_total": len(seq_results),
            "wall_seq_s": seq["wall_seq_s"],
            "missing": missing[:10],
            "mismatched": mismatched[:10],
            "identical": not missing and not mismatched,
            "node_id": self.control._node_id(),
        })

    async def handle_containers(self, req: Request) -> Response:
        if not docker_available():
            return json_response({"available": False, "containers": []}, status=200)
        try:
            items = await asyncio.to_thread(list_containers)
        except Exception as exc:
            return json_response(
                {"available": False, "error": f"{type(exc).__name__}: {exc}"}, status=200
            )
        return json_response({"available": True, "containers": items})

    async def handle_container_action(self, req: Request) -> Response:
        name = req.path_params["name"]
        action = req.path_params["action"]
        if not _CONTAINER_RE.match(name) or action not in _ACTIONS:
            return json_response({"error": "not_allowed", "name": name, "action": action}, status=403)
        if not docker_available():
            return json_response(
                {"error": "docker_socket_missing", "detail": DOCKER_SOCK}, status=501
            )
        status, body = await asyncio.to_thread(container_action, name, action)
        if status not in (204, 304):
            msg = body.get("message") if isinstance(body, dict) else body
            return json_response({"error": "docker_error", "status": status, "detail": msg}, status=502)
        return json_response({"ok": True, "name": name, "action": action})
