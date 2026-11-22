"""Persistent store + durable task broker (single SQLite file, WAL mode).

Stand-in for the proposal's RabbitMQ + PostgreSQL pair. It gives the same
*semantics* the design relies on, behind a small interface:

  claim    a worker leases up to `prefetch` pending tasks (competing consumers)
  ack      results are upserted idempotently and the task is marked done, in
           ONE transaction, so a crash can never leave a result without its ack
           or an ack without its result
  nack     bounded retry with backoff; past max_attempts the task is dead-
           lettered ('failed') with its error, never silently dropped
  lease    a claim that expires (worker died) is redelivered to anyone able to
           take it. Delivery is at-least-once; the idempotent upsert on the
           logical result key keeps it from producing duplicate results.

It is NOT a networked broker, so it demonstrates the protocol on one host only.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT UNIQUE NOT NULL,
  kind TEXT NOT NULL,
  payload TEXT NOT NULL,
  partition INTEGER,                -- static mode: the only worker allowed
  state TEXT NOT NULL DEFAULT 'pending',   -- pending|claimed|done|failed
  attempts INTEGER NOT NULL DEFAULT 0,
  claimed_by TEXT,
  lease_expires REAL,
  available_at REAL NOT NULL DEFAULT 0,
  enqueued_at REAL NOT NULL,
  finished_at REAL,
  last_error TEXT
);
CREATE INDEX IF NOT EXISTS tasks_state ON tasks(state, available_at, seq);
CREATE TABLE IF NOT EXISTS results(
  logical_key TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  task_id TEXT NOT NULL,
  data TEXT NOT NULL,               -- scientific content (canonical JSON)
  data_sha TEXT NOT NULL,
  trace TEXT NOT NULL,              -- retrieval/cache/worker trail
  write_count INTEGER NOT NULL DEFAULT 1,
  conflicts INTEGER NOT NULL DEFAULT 0   -- a rewrite whose content differed
);
CREATE TABLE IF NOT EXISTS snapshots(
  accession_version TEXT PRIMARY KEY,
  sha256 TEXT NOT NULL,
  source_id TEXT NOT NULL,
  retrieved_at REAL NOT NULL,
  retrieved_by TEXT,
  text TEXT NOT NULL                -- the audit evidence itself
);
CREATE TABLE IF NOT EXISTS task_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL, kind TEXT, worker TEXT, attempt INTEGER,
  started REAL, finished REAL, outcome TEXT, n_results INTEGER,
  cache_hits INTEGER, cache_misses INTEGER, cache_stale INTEGER,
  cache_s REAL, upstream_requests INTEGER, error TEXT
);
CREATE TABLE IF NOT EXISTS workers(
  worker_id TEXT PRIMARY KEY, pid INTEGER, started REAL
);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class Store:
    def __init__(self, path: str):
        self.path = path
        self.db = sqlite3.connect(path, timeout=60, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA busy_timeout=60000")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    # ------------------------------------------------------------ meta
    def set_meta(self, k, v):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES(?,?)",
                        (k, canonical(v)))

    def get_meta(self, k, default=None):
        r = self.db.execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return json.loads(r["v"]) if r else default

    # ----------------------------------------------------------- submit
    def submit(self, tasks: list[dict]) -> int:
        """Enqueue tasks. Idempotent on task_id: re-submitting is a no-op."""
        now = time.time()
        self.db.execute("BEGIN IMMEDIATE")
        before = self.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        self.db.executemany(
            "INSERT OR IGNORE INTO tasks(task_id,kind,payload,partition,"
            "enqueued_at) VALUES(?,?,?,?,?)",
            [(t["task_id"], t["kind"], canonical(t["payload"]),
              t.get("partition"), now) for t in tasks])
        after = self.db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        self.db.execute("COMMIT")
        return after - before

    # ------------------------------------------------------------ claim
    def claim(self, worker: str, n: int, lease_s: float, max_attempts: int,
              partition: int | None = None) -> list[sqlite3.Row]:
        now = time.time()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            # Redelivery: leases that expired belong to workers presumed dead.
            self.db.execute(
                "UPDATE tasks SET state='failed', claimed_by=NULL, "
                "finished_at=?, last_error=COALESCE(last_error,'') || "
                "' | lease expired after max attempts' "
                "WHERE state='claimed' AND lease_expires<? AND attempts>=?",
                (now, now, max_attempts))
            self.db.execute(
                "UPDATE tasks SET state='pending', claimed_by=NULL "
                "WHERE state='claimed' AND lease_expires<?", (now,))
            if partition is None:
                rows = self.db.execute(
                    "SELECT task_id FROM tasks WHERE state='pending' AND "
                    "partition IS NULL AND available_at<=? ORDER BY seq "
                    "LIMIT ?", (now, n)).fetchall()
            else:
                rows = self.db.execute(
                    "SELECT task_id FROM tasks WHERE state='pending' AND "
                    "partition=? AND available_at<=? ORDER BY seq LIMIT ?",
                    (partition, now, n)).fetchall()
            ids = [r["task_id"] for r in rows]
            claimed = []
            if ids:
                q = ",".join("?" * len(ids))
                self.db.execute(
                    f"UPDATE tasks SET state='claimed', claimed_by=?, "
                    f"lease_expires=?, attempts=attempts+1 "
                    f"WHERE task_id IN ({q})", (worker, now + lease_s, *ids))
                claimed = self.db.execute(
                    f"SELECT * FROM tasks WHERE task_id IN ({q}) ORDER BY seq",
                    ids).fetchall()
            self.db.execute("COMMIT")
            return claimed
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def remaining(self, partition: int | None = None) -> int:
        """Tasks not yet terminal (pending or claimed) in this worker's scope."""
        if partition is None:
            q, a = ("SELECT COUNT(*) FROM tasks WHERE state IN "
                    "('pending','claimed') AND partition IS NULL"), ()
        else:
            q, a = ("SELECT COUNT(*) FROM tasks WHERE state IN "
                    "('pending','claimed') AND partition=?"), (partition,)
        return self.db.execute(q, a).fetchone()[0]

    # -------------------------------------------------------------- ack
    def ack(self, task_id: str, worker: str, results: list[dict],
            log: dict, snapshots: list[dict]):
        """Persist results, snapshots, the attempt log and the ack atomically."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            for s in snapshots:
                self.db.execute(
                    "INSERT OR IGNORE INTO snapshots VALUES(?,?,?,?,?,?)",
                    (s["accession_version"], s["sha256"], s["source_id"],
                     s["retrieved_at"], worker, s["text"]))
            for r in results:
                data = canonical(r["data"])
                dsha = sha(data)
                cur = self.db.execute(
                    "SELECT data_sha FROM results WHERE logical_key=?",
                    (r["key"],)).fetchone()
                if cur is None:
                    self.db.execute(
                        "INSERT INTO results(logical_key,kind,task_id,data,"
                        "data_sha,trace) VALUES(?,?,?,?,?,?)",
                        (r["key"], r["kind"], task_id, data, dsha,
                         canonical(r["trace"])))
                else:
                    self.db.execute(
                        "UPDATE results SET write_count=write_count+1, "
                        "conflicts=conflicts+?, trace=? WHERE logical_key=?",
                        (0 if cur["data_sha"] == dsha else 1,
                         canonical(r["trace"]), r["key"]))
            self.db.execute(
                "UPDATE tasks SET state='done', finished_at=?, claimed_by=?, "
                "lease_expires=NULL WHERE task_id=?",
                (log["finished"], worker, task_id))
            self._log(task_id, worker, log, "ok", len(results), None)
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def nack(self, task_id: str, worker: str, error: str, log: dict,
             max_attempts: int, backoff_base: float = 0.05):
        """Failure: retry later with exponential backoff, or dead-letter."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT attempts FROM tasks WHERE task_id=?",
                                  (task_id,)).fetchone()
            attempts = row["attempts"]
            if attempts >= max_attempts:
                self.db.execute(
                    "UPDATE tasks SET state='failed', claimed_by=NULL, "
                    "finished_at=?, last_error=? WHERE task_id=?",
                    (log["finished"], error[:500], task_id))
            else:
                delay = min(backoff_base * 2 ** (attempts - 1), 5.0)
                self.db.execute(
                    "UPDATE tasks SET state='pending', claimed_by=NULL, "
                    "lease_expires=NULL, available_at=?, last_error=? "
                    "WHERE task_id=?",
                    (time.time() + delay, error[:500], task_id))
            self._log(task_id, worker, log, "error", 0, error[:500])
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def _log(self, task_id, worker, log, outcome, n_results, error):
        self.db.execute(
            "INSERT INTO task_log(task_id,kind,worker,attempt,started,"
            "finished,outcome,n_results,cache_hits,cache_misses,cache_stale,"
            "cache_s,upstream_requests,error) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (task_id, log.get("kind"), worker, log.get("attempt"),
             log["started"], log["finished"], outcome, n_results,
             log.get("cache_hits", 0), log.get("cache_misses", 0),
             log.get("cache_stale", 0), log.get("cache_s", 0.0),
             log.get("upstream_requests", 0), error))

    # ------------------------------------------------------------ views
    def counts(self) -> dict:
        rows = self.db.execute(
            "SELECT state, COUNT(*) n FROM tasks GROUP BY state").fetchall()
        c = {"pending": 0, "claimed": 0, "done": 0, "failed": 0}
        c.update({r["state"]: r["n"] for r in rows})
        c["total"] = sum(c.values())
        return c

    def register_worker(self, worker_id: str, pid: int):
        self.db.execute("INSERT OR REPLACE INTO workers VALUES(?,?,?)",
                        (worker_id, pid, time.time()))

    def inflight_by_worker(self) -> dict:
        rows = self.db.execute(
            "SELECT claimed_by w, COUNT(*) n FROM tasks WHERE state='claimed' "
            "GROUP BY claimed_by").fetchall()
        return {r["w"]: r["n"] for r in rows}

    def results_data(self) -> dict:
        """logical_key -> parsed scientific content."""
        return {r["logical_key"]: json.loads(r["data"])
                for r in self.db.execute(
                    "SELECT logical_key, data FROM results")}

    def failed_tasks(self):
        return [dict(r) for r in self.db.execute(
            "SELECT task_id, kind, attempts, last_error FROM tasks "
            "WHERE state='failed'")]
