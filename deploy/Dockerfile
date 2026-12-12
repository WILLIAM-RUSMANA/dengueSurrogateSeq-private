# dsaudit v2 unified container image supporting ROLE=ctl|worker|cache|celery-worker
# Build from the repository root:  docker build -f deploy/Dockerfile -t dsaudit:v2 .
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

# Python dependencies for dsaudit v2 + Celery Config E baseline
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

# The checkout may have CRLF line endings on Windows; bash needs LF.
RUN sed -i 's/\r$//' deploy/entrypoint.sh \
    && install -m 0755 deploy/entrypoint.sh /usr/local/bin/dsaudit-entrypoint.sh \
    && mkdir -p /var/lib/dsaudit

# 8000: control API + Raft RPC (same port), 6379: Redis when ROLE=cache
EXPOSE 8000 6379

ENTRYPOINT ["/usr/local/bin/dsaudit-entrypoint.sh"]
