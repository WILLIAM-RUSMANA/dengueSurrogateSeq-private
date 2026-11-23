"""Where GenBank records come from.

SnapshotSource  reads the committed data/genbank/*.gb files. An optional
                *simulated* per-request latency stands in for network time so
                that the I/O side of the workload can be exercised
                reproducibly. Results that use it are labelled simulated.
LiveNcbiSource  fetches from NCBI Entrez, rate-limited across ALL worker
                processes by a file-lock limiter (NCBI allows 3 req/s without
                an API key). No personal details are sent: only a generic tool
                name.
"""

from __future__ import annotations

try:
    import fcntl

    def _lock(fd):
        fcntl.flock(fd, fcntl.LOCK_EX)

    def _unlock(fd):
        fcntl.flock(fd, fcntl.LOCK_UN)
except ImportError:  # Windows
    import msvcrt

    def _lock(fd):
        os.lseek(fd, 0, os.SEEK_SET)
        while True:
            try:
                msvcrt.locking(fd, msvcrt.LK_LOCK, 1)
                return
            except OSError:  # LK_LOCK gives up after ~10s; keep waiting
                continue

    def _unlock(fd):
        os.lseek(fd, 0, os.SEEK_SET)
        try:
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
import hashlib
import os
import time
import urllib.error
import urllib.request
import zlib
from dataclasses import dataclass

from .config import GENBANK_DIR
from .science import split_version


class TransientError(Exception):
    """A retryable failure (network, rate limit, 5xx)."""


class PermanentError(Exception):
    """A failure that retrying cannot fix (record or version does not exist)."""


@dataclass
class Fetched:
    accession_version: str
    text: str
    source_id: str          # where it came from (path or URL)
    retrieved_at: float
    sha256: str


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


class SnapshotSource:
    kind = "snapshot"

    def __init__(self, directory=GENBANK_DIR, sim_latency_ms: float = 0.0):
        self.dir = directory
        self.sim_latency_ms = sim_latency_ms
        self.requests = 0       # "upstream" requests issued by this process

    def fetch(self, cited: str) -> Fetched:
        acc, ver = split_version(cited)
        path = os.path.join(self.dir, f"{acc}.gb")
        self.requests += 1
        if self.sim_latency_ms:
            # Deterministic +-25% jitter per accession so heterogeneity is
            # reproducible rather than random.
            j = (zlib.crc32(acc.encode()) % 51 - 25) / 100.0
            time.sleep(self.sim_latency_ms * (1 + j) / 1000.0)
        if not os.path.exists(path):
            raise PermanentError(f"no snapshot for {acc}")
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        got = next(l.split()[1] for l in text.splitlines()
                   if l.startswith("VERSION"))
        if ver is not None and got != f"{acc}.{ver}":
            raise PermanentError(
                f"{cited} requested but the snapshot holds {got}")
        return Fetched(got, text, f"file:{path}", time.time(), _sha(text))


class RateLimiter:
    """Cross-process limiter: at most `rate` acquisitions per second."""

    def __init__(self, path: str, rate: float = 3.0):
        self.path, self.interval = path, 1.0 / rate

    def acquire(self):
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            _lock(fd)
            os.lseek(fd, 0, os.SEEK_SET)
            raw = os.read(fd, 32).decode().strip() or "0"
            wait = float(raw) + self.interval - time.time()
            if wait > 0:
                time.sleep(wait)
            os.lseek(fd, 0, os.SEEK_SET)
            os.write(fd, f"{time.time():.6f}".encode().ljust(32))
        finally:
            _unlock(fd)
            os.close(fd)


class LiveNcbiSource:
    kind = "live"
    URL = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
           "?db=nuccore&id={cited}&rettype=gb&retmode=text&tool=dsaudit")

    def __init__(self, limiter: RateLimiter, timeout: float = 60.0):
        self.limiter, self.timeout, self.requests = limiter, timeout, 0

    def fetch(self, cited: str) -> Fetched:
        self.limiter.acquire()
        url = self.URL.format(cited=cited)
        self.requests += 1
        try:
            with urllib.request.urlopen(url, timeout=self.timeout) as r:
                text = r.read().decode()
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                raise TransientError(f"HTTP {e.code} for {cited}") from e
            raise PermanentError(f"HTTP {e.code} for {cited}") from e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise TransientError(f"{type(e).__name__}: {e}") from e
        if not text.lstrip().startswith("LOCUS"):
            raise TransientError(f"unexpected body for {cited}: {text[:60]!r}")
        got = next(l.split()[1] for l in text.splitlines()
                   if l.startswith("VERSION"))
        return Fetched(got, text, url, time.time(), _sha(text))
