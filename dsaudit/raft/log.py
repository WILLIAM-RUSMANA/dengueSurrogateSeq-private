"""Persistent Raft metadata, write-ahead log (WAL), and snapshot storage.

WAL record wire format (big-endian):
    b"DSLG" + codec_byte (b"M" for msgpack, b"J" for JSON)
    + struct.pack(">II", payload_length, crc32)
    + payload_bytes

All metadata and rewrite operations are atomic and Windows-safe: temporary
files are flushed, optionally fsynced, and explicitly closed before
``os.replace()``.
"""

from __future__ import annotations

import hashlib
import json
import os
import struct
import uuid
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import msgpack  # type: ignore[import-not-found]
except ImportError:
    msgpack = None

WAL_MAGIC = b"DSLG"
HEADER_STRUCT = struct.Struct(">II")
HEADER_SIZE = 4 + 1 + HEADER_STRUCT.size  # 13 bytes


class CorruptLogError(Exception):
    """Raised when persistent Raft metadata, WAL records, or snapshots are corrupt."""


@dataclass
class LogEntry:
    """Single Raft log entry."""

    index: int
    term: int
    command: Any

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": int(self.index),
            "term": int(self.term),
            "command": self.command,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LogEntry":
        return cls(
            index=int(data["index"]),
            term=int(data["term"]),
            command=data.get("command"),
        )


def _atomic_write_bytes(path: Path, data: bytes, fsync: bool = True) -> None:
    """Write ``data`` to ``path`` atomically (Windows-safe close before replace)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(data)
            fh.flush()
            if fsync:
                os.fsync(fh.fileno())
        os.replace(tmp_path, path)
    except Exception:
        try:
            if tmp_path.exists():
                tmp_path.unlink()
        except OSError:
            pass
        raise


def _encode_record(entry: LogEntry) -> bytes:
    """Encode a LogEntry into a framed WAL record with CRC32."""
    obj = entry.to_dict()
    if msgpack is not None:
        codec = b"M"
        payload = msgpack.packb(obj, use_bin_type=True)
    else:
        codec = b"J"
        payload = json.dumps(obj, separators=(",", ":"), sort_keys=True, default=str).encode("utf-8")
    crc = zlib.crc32(payload) & 0xFFFFFFFF
    return WAL_MAGIC + codec + HEADER_STRUCT.pack(len(payload), crc) + payload


def _decode_payload(codec: bytes, payload: bytes) -> LogEntry:
    """Decode payload bytes according to the record codec byte."""
    if codec == b"M":
        if msgpack is None:
            raise CorruptLogError("WAL contains msgpack record but msgpack is not installed")
        obj = msgpack.unpackb(payload, raw=False)
    elif codec == b"J":
        obj = json.loads(payload.decode("utf-8"))
    else:
        raise CorruptLogError(f"Unknown WAL codec byte: {codec!r}")
    if not isinstance(obj, dict) or "index" not in obj or "term" not in obj:
        raise CorruptLogError("Malformed WAL entry payload")
    return LogEntry.from_dict(obj)


class PersistentLog:
    """Durable Raft state: ``meta.json``, ``raft.log`` WAL, and ``snapshot.bin``."""

    def __init__(
        self,
        data_dir: str | Path,
        fsync: bool = True,
        truncate_corrupt: bool = False,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.fsync = bool(fsync)
        self.truncate_corrupt = bool(truncate_corrupt)

        self.meta_path = self.data_dir / "meta.json"
        self.wal_path = self.data_dir / "raft.log"
        self.snapshot_path = self.data_dir / "snapshot.bin"

        self.current_term: int = 0
        self.voted_for: str | None = None
        self.snapshot_index: int = 0
        self.snapshot_term: int = 0
        self.snapshot_sha256: str | None = None

        self._entries: list[LogEntry] = []
        self.truncated_bytes: int = 0

        self._load_meta()
        self._load_wal()

    # ------------------------------------------------------------------
    # Metadata persistence
    # ------------------------------------------------------------------
    def _load_meta(self) -> None:
        if not self.meta_path.exists():
            return
        try:
            raw = self.meta_path.read_bytes()
            meta = json.loads(raw.decode("utf-8"))
            if not isinstance(meta, dict):
                raise ValueError("meta.json root must be an object")
            self.current_term = int(meta.get("current_term", 0))
            voted_for = meta.get("voted_for")
            self.voted_for = str(voted_for) if voted_for is not None else None
            self.snapshot_index = int(meta.get("snapshot_index", 0))
            self.snapshot_term = int(meta.get("snapshot_term", 0))
            sha = meta.get("snapshot_sha256")
            self.snapshot_sha256 = str(sha) if sha is not None else None
        except Exception as exc:
            raise CorruptLogError(f"Failed to load {self.meta_path}: {exc}") from exc

    def _persist_meta(self) -> None:
        meta = {
            "current_term": self.current_term,
            "voted_for": self.voted_for,
            "snapshot_index": self.snapshot_index,
            "snapshot_term": self.snapshot_term,
            "snapshot_sha256": self.snapshot_sha256,
        }
        payload = json.dumps(meta, separators=(",", ":"), sort_keys=True).encode("utf-8")
        _atomic_write_bytes(self.meta_path, payload, fsync=self.fsync)

    def set_meta(self, current_term: int, voted_for: str | None) -> None:
        """Persist updated Raft term and vote atomically."""
        self.current_term = int(current_term)
        self.voted_for = str(voted_for) if voted_for is not None else None
        self._persist_meta()

    # ------------------------------------------------------------------
    # WAL loading & writing
    # ------------------------------------------------------------------
    def _load_wal(self) -> None:
        if not self.wal_path.exists():
            return
        data = self.wal_path.read_bytes()
        size = len(data)
        offset = 0
        entries: list[LogEntry] = []

        while offset < size:
            rec_start = offset
            if offset + HEADER_SIZE > size:
                self._handle_corrupt(rec_start, size, "truncated WAL record header")
                break
            magic = data[offset : offset + 4]
            if magic != WAL_MAGIC:
                self._handle_corrupt(rec_start, size, f"bad WAL magic {magic!r}")
                break
            codec = data[offset + 4 : offset + 5]
            if codec not in (b"M", b"J"):
                self._handle_corrupt(rec_start, size, f"invalid WAL codec {codec!r}")
                break
            length, expected_crc = HEADER_STRUCT.unpack_from(data, offset + 5)
            payload_start = offset + HEADER_SIZE
            payload_end = payload_start + length
            if payload_end > size:
                self._handle_corrupt(rec_start, size, "truncated WAL record payload")
                break
            payload = data[payload_start:payload_end]
            actual_crc = zlib.crc32(payload) & 0xFFFFFFFF
            if actual_crc != expected_crc:
                self._handle_corrupt(
                    rec_start,
                    size,
                    f"CRC32 mismatch (expected {expected_crc:#010x}, got {actual_crc:#010x})",
                )
                break
            try:
                entry = _decode_payload(codec, payload)
            except Exception as exc:
                self._handle_corrupt(rec_start, size, f"payload decode failed: {exc}")
                break

            offset = payload_end
            # Skip entries already compacted into a persisted snapshot
            if entry.index <= self.snapshot_index:
                continue
            expected_idx = (entries[-1].index + 1) if entries else (self.snapshot_index + 1)
            if entry.index != expected_idx:
                self._handle_corrupt(
                    rec_start,
                    size,
                    f"non-contiguous log index {entry.index} (expected {expected_idx})",
                )
                break
            entries.append(entry)

        self._entries = entries

    def _handle_corrupt(self, offset: int, file_size: int, reason: str) -> None:
        if not self.truncate_corrupt:
            raise CorruptLogError(f"Corrupt WAL at byte offset {offset}: {reason}")
        with open(self.wal_path, "r+b") as fh:
            fh.truncate(offset)
            fh.flush()
            if self.fsync:
                os.fsync(fh.fileno())
        self.truncated_bytes = file_size - offset

    def _rewrite_wal(self) -> None:
        blob = b"".join(_encode_record(e) for e in self._entries)
        _atomic_write_bytes(self.wal_path, blob, fsync=self.fsync)

    # ------------------------------------------------------------------
    # Log operations
    # ------------------------------------------------------------------
    @property
    def last_index(self) -> int:
        if self._entries:
            return self._entries[-1].index
        return self.snapshot_index

    @property
    def last_term(self) -> int:
        if self._entries:
            return self._entries[-1].term
        return self.snapshot_term

    def append(self, entries: list[LogEntry]) -> None:
        """Append contiguous entries to the WAL and in-memory index."""
        if not entries:
            return
        expected = self.last_index + 1
        chunks: list[bytes] = []
        for entry in entries:
            if entry.index != expected:
                raise ValueError(
                    f"Non-contiguous log append: got index {entry.index}, expected {expected}"
                )
            chunks.append(_encode_record(entry))
            expected += 1

        blob = b"".join(chunks)
        with open(self.wal_path, "ab") as fh:
            fh.write(blob)
            fh.flush()
            if self.fsync:
                os.fsync(fh.fileno())
        self._entries.extend(entries)

    def truncate_from(self, index: int) -> None:
        """Delete all log entries with ``entry.index >= index``."""
        if index <= self.snapshot_index:
            index = self.snapshot_index + 1
        if index > self.last_index:
            return
        cut = index - self.snapshot_index - 1
        del self._entries[cut:]
        self._rewrite_wal()

    def entry_at(self, index: int) -> LogEntry | None:
        """Return the LogEntry at ``index``, or None if compacted or out of range."""
        if index <= self.snapshot_index or index > self.last_index:
            return None
        return self._entries[index - self.snapshot_index - 1]

    def term_at(self, index: int) -> int:
        """Return the term at ``index`` (0 for index 0; snapshot_term for snapshot_index)."""
        if index == 0:
            return 0
        if index == self.snapshot_index:
            return self.snapshot_term
        if index < self.snapshot_index or index > self.last_index:
            return 0
        return self._entries[index - self.snapshot_index - 1].term

    def entries_from(self, index: int) -> list[LogEntry]:
        """Return all entries with ``entry.index >= index``."""
        if index > self.last_index:
            return []
        start_idx = max(index, self.snapshot_index + 1)
        pos = start_idx - self.snapshot_index - 1
        return list(self._entries[pos:])

    # ------------------------------------------------------------------
    # Snapshots & compaction
    # ------------------------------------------------------------------
    def save_snapshot(self, index: int, term: int, state_bytes: bytes) -> None:
        """Persist ``snapshot.bin`` + SHA-256 and compact the WAL prefix <= ``index``."""
        index = int(index)
        term = int(term)
        if index < self.snapshot_index:
            return
        sha = hashlib.sha256(state_bytes).hexdigest()
        _atomic_write_bytes(self.snapshot_path, state_bytes, fsync=self.fsync)

        self.snapshot_index = index
        self.snapshot_term = term
        self.snapshot_sha256 = sha
        self._persist_meta()

        # Compact log entries covered by the snapshot
        self._entries = [e for e in self._entries if e.index > index]
        self._rewrite_wal()

    def load_snapshot(self) -> tuple[int, int, bytes] | None:
        """Load and verify ``snapshot.bin``, returning ``(index, term, bytes)`` or None."""
        if self.snapshot_index == 0 or not self.snapshot_path.exists():
            return None
        data = self.snapshot_path.read_bytes()
        if self.snapshot_sha256 is not None:
            actual_sha = hashlib.sha256(data).hexdigest()
            if actual_sha != self.snapshot_sha256:
                raise CorruptLogError(
                    f"Snapshot SHA-256 mismatch: expected {self.snapshot_sha256}, got {actual_sha}"
                )
        return self.snapshot_index, self.snapshot_term, data

    # ------------------------------------------------------------------
    # Invariant I4 digest
    # ------------------------------------------------------------------
    def committed_digest(self, commit_index: int) -> str:
        """Compute a SHA-256 digest over snapshot metadata and committed log entries."""
        h = hashlib.sha256()
        header = json.dumps(
            {
                "snapshot_index": self.snapshot_index,
                "snapshot_term": self.snapshot_term,
                "snapshot_sha256": self.snapshot_sha256 or "",
                "commit_index": int(commit_index),
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        h.update(header)
        for entry in self._entries:
            if entry.index > commit_index:
                break
            h.update(b"\n")
            h.update(
                json.dumps(
                    entry.to_dict(),
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode("utf-8")
            )
        return h.hexdigest()
