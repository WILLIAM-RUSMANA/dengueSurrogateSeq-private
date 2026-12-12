"""Submit a run to an already-running control-plane cluster and wait for it.

Used against the Docker deployment (deploy/compose.local-3node.yml), where the
control nodes and workers are long-lived containers. The client builds the v2
DAG manifest, POSTs it to the leader (followers redirect), polls the run until
every task is done or failed, and optionally re-runs the same manifest
sequentially in-process to check that the distributed result checksum matches.

Run it from a container on the cluster network so the manifest's aligner
version matches the workers' (the image ships MAFFT):

    docker compose -f deploy/compose.local-3node.yml run --rm client \
        submit --max-seqs 20
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from .cache import NullCache
from .config import DEFAULT_VERSIONS
from .coordinator import results_checksum
from .source import SnapshotSource
from .tasks import Ctx, Dataset, build_dag_manifest, run_sequential_v2
from .worker_v2 import ControlClient


async def submit_remote(
    control_urls: list[str],
    *,
    max_seqs: int | None = 20,
    batch_size: int = 25,
    workers: int = 3,
    mode: str = "dynamic",
    include_extract_align: bool = True,
    run_id: str | None = None,
    timeout_s: float = 600.0,
    poll_s: float = 1.0,
    check_parity: bool = True,
    log=print,
) -> dict[str, Any]:
    versions = DEFAULT_VERSIONS
    ds = Dataset(max_seqs=max_seqs)
    tasks = build_dag_manifest(
        versions,
        ds,
        batch_size=batch_size,
        mode=mode,
        workers=workers,
        include_extract_align=include_extract_align,
        include_aggregate=True,
    )
    rid = run_id or f"run-{int(time.time() * 1000)}"

    client = ControlClient(control_urls, timeout=10.0, max_retries=40)
    try:
        status, body = await client.post(
            "/v2/runs",
            json_body={
                "run_id": rid,
                "tasks": tasks,
                "versions": versions.as_dict(),
                "config": {"mode": mode, "workers": workers},
            },
        )
        if status != 200:
            raise RuntimeError(f"POST /v2/runs failed: {status} {body!r}")
        log(f"submitted {rid}: {len(tasks)} tasks (max_seqs={max_seqs}, "
            f"batch={batch_size}, extract_align={include_extract_align})")

        t0 = time.perf_counter()
        deadline = time.monotonic() + timeout_s
        last = None
        st: dict[str, Any] = {}
        while True:
            code, st = await client.get(f"/v2/runs/{rid}/status")
            if code == 200 and isinstance(st, dict):
                c = st.get("counts", {})
                line = (f"  {st.get('status')}: done {c.get('done', 0)}/"
                        f"{c.get('total', 0)}  failed {c.get('failed', 0)}  "
                        f"leader {st.get('leader_id')}")
                if line != last:
                    log(line)
                    last = line
                if st.get("status") == "complete":
                    break
            if time.monotonic() >= deadline:
                raise TimeoutError(f"run {rid} did not finish in {timeout_s}s")
            await asyncio.sleep(poll_s)
        wall_s = time.perf_counter() - t0
        dist_keys: list[str] = []
        if check_parity:
            code, res = await client.get(f"/v2/runs/{rid}/results")
            if code != 200 or not isinstance(res, dict):
                raise RuntimeError(f"GET results failed: {code} {res!r}")
            dist_keys = sorted(res.get("results", {}))
    finally:
        await client.close()

    counts = st.get("counts", {})
    # Tasks are content-addressed: ones the cluster already finished in an
    # earlier run are not scheduled again, and their results stay attributed
    # to that earlier run.
    out: dict[str, Any] = {
        "run_id": rid,
        "status": st.get("status"),
        "n_tasks": len(tasks),
        "scheduled_tasks": counts.get("total", 0),
        "reused_tasks": len(tasks) - counts.get("total", 0),
        "counts": counts,
        "failed_tasks": st.get("failed_tasks", []),
        "wall_dist_s": round(wall_s, 3),
        "dist_checksum": st.get("results_checksum"),
        "leader_id": st.get("leader_id"),
    }

    if check_parity:
        log("running the same manifest sequentially for the parity check...")
        t1 = time.perf_counter()
        ctx = Ctx(SnapshotSource(), NullCache(), ds, worker="seq-A")
        seq_results, _ = run_sequential_v2(tasks, ctx)
        out["wall_seq_s"] = round(time.perf_counter() - t1, 3)
        # Compare over the results this run produced (all of them on a
        # fresh cluster; a subset when earlier runs covered some tasks).
        missing = [k for k in dist_keys if k not in seq_results]
        seq_subset = {k: seq_results[k] for k in dist_keys if k in seq_results}
        out["parity_results_compared"] = len(dist_keys)
        out["seq_results_total"] = len(seq_results)
        out["seq_checksum"] = results_checksum(seq_subset)
        out["identical"] = (
            not missing and out["seq_checksum"] == out["dist_checksum"]
        )
        if missing:
            out["keys_missing_from_sequential"] = missing[:10]

    out["ok"] = (
        out["status"] == "complete"
        and not counts.get("failed")
        and out.get("identical", True)
    )
    return out
