"""Config E baseline: Celery + 3-node RabbitMQ quorum queues + Redis result backend (§8).

Wraps `dsaudit.tasks.execute` so Config E executes the exact same deterministic
scientific functions as dsaudit v2, enabling an apples-to-apples performance and
fault-tolerance comparison.

Celery and Kombu are imported optionally so `CELERY_CONFIG`, `execute_audit_task`,
and eager parity checks can run in environments where Celery is not installed.
"""

from __future__ import annotations

import os
import time
from typing import Any, Sequence

from dsaudit.cache import make_cache
from dsaudit.coordinator import results_checksum
from dsaudit.source import SnapshotSource
from dsaudit.tasks import Ctx, Dataset, execute

try:
    from celery import Celery, group  # type: ignore
    from kombu import Queue  # type: ignore

    HAS_CELERY = True
except ImportError:  # pragma: no cover - optional dependency
    Celery = None
    group = None
    Queue = None
    HAS_CELERY = False


DEFAULT_BROKER_URL = os.environ.get(
    "CELERY_BROKER_URL",
    "amqp://dsaudit:dsaudit@rabbitmq-1:5672//",
)
DEFAULT_RESULT_BACKEND = os.environ.get(
    "CELERY_RESULT_BACKEND",
    "redis://redis-backend:6379/0",
)
QUORUM_QUEUE_NAME = "dsaudit.tasks"

CELERY_CONFIG: dict[str, Any] = {
    "broker_url": DEFAULT_BROKER_URL,
    "result_backend": DEFAULT_RESULT_BACKEND,
    "task_acks_late": True,
    "task_reject_on_worker_lost": True,
    "worker_prefetch_multiplier": 1,
    "task_serializer": "json",
    "result_serializer": "json",
    "accept_content": ["json"],
    "broker_connection_retry_on_startup": True,
    "broker_transport_options": {
        "confirm_publish": True,
    },
    "task_default_queue": QUORUM_QUEUE_NAME,
    "task_default_delivery_mode": "persistent",
    "task_queue_arguments": {"x-queue-type": "quorum"},
    "task_queues_spec": [
        {
            "name": QUORUM_QUEUE_NAME,
            "routing_key": QUORUM_QUEUE_NAME,
            "queue_arguments": {"x-queue-type": "quorum"},
        }
    ],
}


def execute_audit_task(task: dict[str, Any], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute one dsaudit task dictionary using `dsaudit.tasks.execute`."""
    c = cfg or {}
    source = SnapshotSource(sim_latency_ms=float(c.get("sim_latency_ms", 0.0)))
    cache_mode = str(c.get("cache", "off"))
    cache = make_cache(cache_mode, c.get("redis_url"))
    dataset = Dataset(
        scale=int(c.get("scale", 1)),
        max_seqs=c.get("max_seqs"),
    )
    worker_name = str(c.get("worker_id", f"celery-{os.getpid()}"))
    ctx = Ctx(
        source=source,
        cache=cache,
        dataset=dataset,
        worker=worker_name,
        inject_every=int(c.get("inject_every", 0)),
    )
    attempt = int(c.get("attempt", 1))
    t0 = time.perf_counter()
    rows = execute(task, ctx, attempt=attempt)
    elapsed_s = time.perf_counter() - t0
    return {
        "task_id": task["task_id"],
        "kind": task["kind"],
        "results": rows,
        "snapshots": ctx.new_snapshots,
        "elapsed_s": elapsed_s,
        "upstream_requests": source.requests,
    }


def _build_celery_app() -> Any:
    if not HAS_CELERY:
        return None
    celery_app = Celery("dsaudit_baseline_e")
    conf = {
        k: v
        for k, v in CELERY_CONFIG.items()
        if k not in ("task_queue_arguments", "task_queues_spec")
    }
    conf["task_queues"] = [
        Queue(
            spec["name"],
            routing_key=spec["routing_key"],
            queue_arguments=dict(spec["queue_arguments"]),
        )
        for spec in CELERY_CONFIG["task_queues_spec"]
    ]
    celery_app.conf.update(conf)
    return celery_app


app = _build_celery_app()

if app is not None:

    @app.task(
        name="dsaudit.execute_task",
        acks_late=True,
        reject_on_worker_lost=True,
        queue=QUORUM_QUEUE_NAME,
    )
    def celery_execute_task(task: dict[str, Any], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
        return execute_audit_task(task, cfg)

else:
    celery_execute_task = None


def run_celery_audit(
    tasks: Sequence[dict[str, Any]],
    cfg: dict[str, Any] | None = None,
    *,
    eager: bool = False,
    timeout_s: float = 600.0,
) -> dict[str, Any]:
    """Run a list of dsaudit tasks under Config E (Celery + RabbitMQ quorum queues).

    Args:
        tasks: Deterministic task list from `dsaudit.tasks.build_manifest`.
        cfg: Optional worker/dataset config dictionary.
        eager: If True, executes tasks synchronously in-process for parity testing
            without requiring a live RabbitMQ/Celery cluster.
        timeout_s: Maximum time to wait for distributed Celery results.

    Returns:
        Summary dictionary including logical results, SHA-256 checksum, wall time,
        and Config E metadata.
    """
    t0 = time.perf_counter()
    outputs: list[dict[str, Any]] = []

    if eager:
        for task in tasks:
            outputs.append(execute_audit_task(task, cfg))
    else:
        if not HAS_CELERY or app is None or celery_execute_task is None:
            raise RuntimeError(
                "celery is not installed; install celery or pass eager=True for local dry-run"
            )
        job = group(
            celery_execute_task.s(task, cfg).set(queue=QUORUM_QUEUE_NAME)
            for task in tasks
        )
        async_result = job.apply_async()
        outputs = list(async_result.get(timeout=timeout_s))

    wall_s = time.perf_counter() - t0
    logical_results: dict[str, Any] = {}
    extra_writes = 0
    conflicts = 0
    total_upstream = 0

    for item in outputs:
        total_upstream += int(item.get("upstream_requests", 0))
        for row in item.get("results") or []:
            key = row["key"]
            data = row["data"]
            if key in logical_results:
                extra_writes += 1
                if logical_results[key] != data:
                    conflicts += 1
            else:
                logical_results[key] = data

    return {
        "config": "E",
        "mode": "celery_eager" if eager else "celery_rabbitmq_quorum",
        "tasks_total": len(tasks),
        "tasks_done": len(outputs),
        "n_results": len(logical_results),
        "checksum": results_checksum(logical_results),
        "wall_s": wall_s,
        "throughput_tasks_per_s": (len(outputs) / wall_s) if wall_s > 0 else 0.0,
        "extra_writes": extra_writes,
        "conflicts": conflicts,
        "upstream_requests": total_upstream,
        "celery_config": {
            "task_acks_late": CELERY_CONFIG["task_acks_late"],
            "worker_prefetch_multiplier": CELERY_CONFIG["worker_prefetch_multiplier"],
            "queue_arguments": CELERY_CONFIG["task_queue_arguments"],
        },
        "_results": logical_results,
    }
