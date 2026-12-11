# dsaudit v2 unified container image supporting ROLE=ctl|worker|cache|celery-worker
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app \
    ROLE=ctl

# System tools: MAFFT for alignment, iproute2/iptables/faketime for chaos (§3.2),
# chrony for NTP offset logging, curl/procps for healthchecks and diagnostics.
RUN apt-get update && apt-get install -y --no-install-recommends \
    mafft \
    iproute2 \
    iptables \
    faketime \
    chrony \
    curl \
    procps \
    redis-server \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python dependencies for dsaudit v2 + Celery Config E baseline
RUN pip install --no-cache-dir \
    biopython \
    numpy \
    scipy \
    pandas \
    matplotlib \
    pytest \
    redis \
    requests \
    pydantic \
    pyyaml \
    msgpack \
    celery

COPY . /app

RUN cat <<'EOF' > /usr/local/bin/dsaudit-entrypoint.sh
#!/usr/bin/env bash
set -euo pipefail

if [ "$#" -gt 0 ]; then
    exec "$@"
fi

case "${ROLE:-ctl}" in
  ctl)
    exec python -m dsaudit ctl \
      --node-id "${NODE_ID:-ctl-1}" \
      --host "${BIND_HOST:-0.0.0.0}" \
      --api-port "${API_PORT:-8000}" \
      --raft-port "${RAFT_PORT:-9000}" \
      --peers "${PEERS:-}" \
      --data-dir "${DATA_DIR:-/var/lib/dsaudit}"
    ;;
  worker)
    exec python -m dsaudit worker \
      --worker-id "${WORKER_ID:-$(hostname)}" \
      --control-urls "${CONTROL_URLS:-http://ctl-1:8000,http://ctl-2:8000,http://ctl-3:8000}" \
      --cache-shards "${CACHE_SHARDS:-}" \
      --prefetch "${PREFETCH:-1}" \
      --lease-s "${LEASE_S:-3.0}"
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
EOF
RUN chmod +x /usr/local/bin/dsaudit-entrypoint.sh

EXPOSE 8000 9000 6379

ENTRYPOINT ["/usr/local/bin/dsaudit-entrypoint.sh"]
