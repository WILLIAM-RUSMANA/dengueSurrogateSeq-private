#!/usr/bin/env bash
# dsaudit v2 container entrypoint. ROLE selects what the container runs:
#   ctl            Raft control-plane node (HTTP API + Raft RPC on one port)
#   worker         long-lived networked worker
#   cache          Redis cache shard
#   celery-worker  Config E baseline worker
# Any arguments are passed to `python -m dsaudit` instead (e.g. `submit`,
# `verify-v2`, `models`); a first argument that is an executable runs as-is.
set -euo pipefail

if [ "$#" -gt 0 ]; then
    if command -v "$1" >/dev/null 2>&1; then
        exec "$@"
    fi
    exec python -m dsaudit "$@"
fi

case "${ROLE:-ctl}" in
  ctl)
    # Raft timings default to values tuned for a LAN on bare metal
    # (150-300 ms election timeout). Container networking and volume fsync are
    # slower than that, so a heartbeat can arrive late and trigger a needless
    # election. ELECTION_MIN_MS / ELECTION_MAX_MS / HEARTBEAT_MS widen them;
    # deploy/compose.local-3node.yml sets values that suit a single host.
    ctl_timing=()
    if [ -n "${ELECTION_MIN_MS:-}" ]; then ctl_timing+=(--election-min-ms "${ELECTION_MIN_MS}"); fi
    if [ -n "${ELECTION_MAX_MS:-}" ]; then ctl_timing+=(--election-max-ms "${ELECTION_MAX_MS}"); fi
    if [ -n "${HEARTBEAT_MS:-}" ]; then ctl_timing+=(--heartbeat-ms "${HEARTBEAT_MS}"); fi
    exec python -m dsaudit ctl \
      --id "${NODE_ID:-ctl-1}" \
      --host "${BIND_HOST:-0.0.0.0}" \
      --port "${API_PORT:-8000}" \
      --peers "${PEERS:-}" \
      --data-dir "${DATA_DIR:-/var/lib/dsaudit}" \
      --cache-nodes "${CACHE_NODES:-}" \
      "${ctl_timing[@]}"
    ;;
  worker)
    cache_args=(--cache off)
    if [ -n "${CACHE_SHARDS:-}" ]; then
        cache_args=(--cache sharded --shard-urls "${CACHE_SHARDS}")
    fi
    exec python -m dsaudit worker \
      --worker-id "${WORKER_ID:-$(hostname)}" \
      --control-urls "${CONTROL_URLS:-http://ctl-1:8000,http://ctl-2:8000,http://ctl-3:8000}" \
      "${cache_args[@]}" \
      --prefetch "${PREFETCH:-1}" \
      --lease-s "${LEASE_S:-3.0}" \
      --keep-alive
    ;;
  cache)
    exec redis-server \
      --bind 0.0.0.0 \
      --port "${CACHE_PORT:-6379}" \
      --save "" \
      --appendonly no \
      --maxmemory "${CACHE_MAXMEMORY:-512mb}" \
      --maxmemory-policy allkeys-lru
    ;;
  celery-worker)
    exec celery -A baselines.celery_app worker \
      --loglevel=info \
      --concurrency="${CELERY_CONCURRENCY:-1}" \
      --prefetch-multiplier=1 \
      -Q dsaudit.tasks
    ;;
  *)
    echo "Unknown ROLE=${ROLE}; expected ctl|worker|cache|celery-worker" >&2
    exit 2
    ;;
esac
