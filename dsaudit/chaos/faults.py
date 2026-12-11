"""Chaos fault injector, WAL corruption utility, and schedule loader (§7.4).

Supports two execution modes:
  - "local": in-process asyncio / multiprocessing fault injection for fast,
    deterministic CI and Windows/macOS/Linux unit & integration tests.
  - "docker": command builders (and optional subprocess execution) for
    multi-host Docker / Linux fault injection via docker kill, docker network,
    tc netem, iptables, and libfaketime.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import random
import struct
import subprocess
import tempfile
import time
import zlib
from pathlib import Path
from typing import Any, Iterable

try:
    import yaml  # type: ignore
except ImportError:  # pragma: no cover - optional dependency
    yaml = None


# ------------------------------------------------------------------ Minimal YAML/JSON loader
def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx].rstrip()
    return line.rstrip()


def _split_top_level(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    in_single = False
    in_double = False
    escaped = False
    for ch in text:
        if escaped:
            buf.append(ch)
            escaped = False
            continue
        if ch == "\\" and in_double:
            buf.append(ch)
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
        elif ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
        elif not in_single and not in_double:
            if ch in "[{":
                depth += 1
                buf.append(ch)
            elif ch in "]}":
                depth -= 1
                buf.append(ch)
            elif ch == sep and depth == 0:
                parts.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        else:
            buf.append(ch)
    tail = "".join(buf).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def _split_key_val(text: str) -> tuple[str, str] | None:
    in_single = False
    in_double = False
    escaped = False
    for idx, ch in enumerate(text):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and in_double:
            escaped = True
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == ":" and not in_single and not in_double:
            if idx + 1 == len(text) or text[idx + 1].isspace():
                key = text[:idx].strip()
                val = text[idx + 1 :].strip()
                return _unquote(key), val
    return None


def _unquote(s: str) -> str:
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        return bytes(s[1:-1], "utf-8").decode("unicode_escape")
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    return s


def _parse_scalar(val: str) -> Any:
    v = val.strip()
    if not v:
        return None
    if v.startswith("[") and v.endswith("]"):
        inner = v[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(item) for item in _split_top_level(inner, ",") if item != ""]
    if v.startswith("{") and v.endswith("}"):
        inner = v[1:-1].strip()
        if not inner:
            return {}
        out: dict[str, Any] = {}
        for item in _split_top_level(inner, ","):
            if not item:
                continue
            kv = _split_key_val(item)
            if kv is None:
                raise ValueError(f"Invalid inline mapping entry: {item!r}")
            out[kv[0]] = _parse_scalar(kv[1])
        return out
    if (len(v) >= 2 and v[0] == '"' and v[-1] == '"') or (
        len(v) >= 2 and v[0] == "'" and v[-1] == "'"
    ):
        return _unquote(v)
    low = v.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "~"):
        return None
    try:
        return int(v)
    except ValueError:
        pass
    try:
        return float(v)
    except ValueError:
        pass
    return v


def _parse_simple_yaml(text: str) -> Any:
    raw_lines: list[tuple[int, str]] = []
    for raw in text.splitlines():
        cleaned = _strip_comment(raw)
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        raw_lines.append((indent, cleaned.lstrip(" ")))

    if not raw_lines:
        return {}

    def parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        indent, content = raw_lines[idx]
        if content == "-" or content.startswith("- "):
            return parse_list(idx, indent)
        return parse_dict(idx, indent)

    def parse_list(idx: int, list_indent: int) -> tuple[list[Any], int]:
        items: list[Any] = []
        n = len(raw_lines)
        while idx < n:
            indent, content = raw_lines[idx]
            if indent < list_indent:
                break
            if indent > list_indent:
                raise ValueError(f"Unexpected indentation at line: {content!r}")
            if not (content == "-" or content.startswith("- ")):
                break
            rest = content[2:].strip() if content.startswith("- ") else ""
            idx += 1
            if not rest:
                if idx < n and raw_lines[idx][0] > list_indent:
                    val, idx = parse_block(idx, raw_lines[idx][0])
                    items.append(val)
                else:
                    items.append(None)
                continue
            kv = _split_key_val(rest)
            if kv is not None:
                entry: dict[str, Any] = {}
                key, val_str = kv
                if val_str:
                    entry[key] = _parse_scalar(val_str)
                elif idx < n and raw_lines[idx][0] > list_indent + 2:
                    entry[key], idx = parse_block(idx, raw_lines[idx][0])
                elif idx < n and raw_lines[idx][0] == list_indent + 2 and (
                    raw_lines[idx][1] == "-" or raw_lines[idx][1].startswith("- ")
                ):
                    entry[key], idx = parse_list(idx, raw_lines[idx][0])
                else:
                    entry[key] = None
                if idx < n and raw_lines[idx][0] > list_indent:
                    extra, idx = parse_dict(idx, raw_lines[idx][0])
                    entry.update(extra)
                items.append(entry)
            else:
                items.append(_parse_scalar(rest))
        return items, idx

    def parse_dict(idx: int, dict_indent: int) -> tuple[dict[str, Any], int]:
        mapping: dict[str, Any] = {}
        n = len(raw_lines)
        while idx < n:
            indent, content = raw_lines[idx]
            if indent < dict_indent:
                break
            if indent > dict_indent:
                raise ValueError(f"Unexpected indentation in mapping at: {content!r}")
            if content == "-" or content.startswith("- "):
                break
            kv = _split_key_val(content)
            if kv is None:
                raise ValueError(f"Expected key: value pair, got: {content!r}")
            key, val_str = kv
            idx += 1
            if val_str in ("|", ">", "|-", ">-", "|+", ">+"):
                block_lines: list[str] = []
                while idx < n and raw_lines[idx][0] > dict_indent:
                    block_lines.append(raw_lines[idx][1])
                    idx += 1
                sep = "\n" if val_str.startswith("|") else " "
                mapping[key] = sep.join(block_lines)
            elif val_str:
                mapping[key] = _parse_scalar(val_str)
            elif idx < n and raw_lines[idx][0] > dict_indent:
                mapping[key], idx = parse_block(idx, raw_lines[idx][0])
            elif idx < n and raw_lines[idx][0] == dict_indent and (
                raw_lines[idx][1] == "-" or raw_lines[idx][1].startswith("- ")
            ):
                mapping[key], idx = parse_list(idx, dict_indent)
            else:
                mapping[key] = None
        return mapping, idx

    result, _ = parse_block(0, raw_lines[0][0])
    return result


def load_schedule(path: str | Path) -> dict[str, Any]:
    """Load a YAML or JSON chaos fault schedule (zero external dependencies required)."""
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if yaml is not None:
        data = yaml.safe_load(text)
        return data if data is not None else {}
    stripped = text.lstrip()
    if stripped.startswith("{") or stripped.startswith("["):
        return json.loads(text)
    return _parse_simple_yaml(text)


# ------------------------------------------------------------------ WAL corruption
def _scan_wal_spans(data: bytes) -> list[tuple[int, int]] | None:
    """Detect binary WAL framing (length + CRC32) and return payload (start, end) spans."""
    n = len(data)
    if n < 9:
        return None

    # 0. dsaudit Raft WAL framing: b"DSLG" + codec(1B) + >II(len, crc32) + payload
    if data[:4] == b"DSLG" and n >= 14:
        off = 0
        spans: list[tuple[int, int]] = []
        ok = True
        while off < n:
            if off + 13 > n or data[off : off + 4] != b"DSLG":
                ok = False
                break
            length, crc = struct.unpack_from(">II", data, off + 5)
            if length == 0 or off + 13 + length > n:
                ok = False
                break
            payload = data[off + 13 : off + 13 + length]
            if (zlib.crc32(payload) & 0xFFFFFFFF) != crc:
                ok = False
                break
            spans.append((off + 13, off + 13 + length))
            off += 13 + length
        if ok and spans and off == n:
            return spans

    # Candidate layouts:
    # 1. prefix (len, crc) + payload (>II or <II)
    # 2. prefix (crc, len) + payload (>II or <II)
    for fmt, len_first in ((">II", True), ("<II", True), (">II", False), ("<II", False)):
        off = 0
        spans: list[tuple[int, int]] = []
        ok = True
        while off < n:
            if off + 8 > n:
                ok = False
                break
            a, b = struct.unpack_from(fmt, data, off)
            length, crc = (a, b) if len_first else (b, a)
            if length == 0 or off + 8 + length > n:
                ok = False
                break
            payload = data[off + 8 : off + 8 + length]
            if (zlib.crc32(payload) & 0xFFFFFFFF) != crc:
                ok = False
                break
            spans.append((off + 8, off + 8 + length))
            off += 8 + length
        if ok and spans and off == n:
            return spans

    # 3. prefix len + payload + suffix crc (>I / <I)
    for fmt in (">I", "<I"):
        off = 0
        spans = []
        ok = True
        while off < n:
            if off + 8 > n:
                ok = False
                break
            (length,) = struct.unpack_from(fmt, data, off)
            if length == 0 or off + 4 + length + 4 > n:
                ok = False
                break
            payload = data[off + 4 : off + 4 + length]
            (crc,) = struct.unpack_from(fmt, data, off + 4 + length)
            if (zlib.crc32(payload) & 0xFFFFFFFF) != crc:
                ok = False
                break
            spans.append((off + 4, off + 4 + length))
            off += 4 + length + 4
        if ok and spans and off == n:
            return spans

    return None


def corrupt_wal_record(log_path: str | Path, record_index: int = -1) -> int:
    """Flip a byte inside the payload of a WAL record in `raft.log` so CRC32 fails on reload.

    Auto-detects length+CRC32 binary WAL framing (big/little endian, prefix or suffix CRC)
    and falls back to newline-delimited or raw byte flipping if framing is unrecognized.
    Writes atomically (closing the temp file before os.replace for Windows safety).

    Returns:
        The byte offset in `log_path` that was flipped.
    """
    p = Path(log_path)
    data = p.read_bytes()
    if not data:
        raise ValueError(f"WAL file is empty: {p}")

    spans = _scan_wal_spans(data)
    if spans is not None:
        idx = record_index if record_index >= 0 else len(spans) + record_index
        if idx < 0 or idx >= len(spans):
            raise IndexError(f"record_index {record_index} out of range for {len(spans)} WAL record(s)")
        start, end = spans[idx]
        flip_offset = start + (end - start) // 2
    else:
        # Fallback: line-delimited records if newlines present, else midpoint of file
        lines = data.splitlines(keepends=True)
        if len(lines) > 1:
            idx = record_index if record_index >= 0 else len(lines) + record_index
            if idx < 0 or idx >= len(lines):
                raise IndexError(f"record_index {record_index} out of range for {len(lines)} lines")
            start = sum(len(x) for x in lines[:idx])
            line_body_len = max(1, len(lines[idx].rstrip(b"\r\n")))
            flip_offset = start + line_body_len // 2
        else:
            flip_offset = len(data) // 2

    buf = bytearray(data)
    buf[flip_offset] ^= 0xFF

    # Atomic replace (close temp file BEFORE os.replace for Windows compatibility)
    fd, tmp_name = tempfile.mkstemp(prefix=".wal_corrupt_", dir=str(p.parent))
    try:
        with os.fdopen(fd, "wb") as tmp_fh:
            tmp_fh.write(buf)
            tmp_fh.flush()
            os.fsync(tmp_fh.fileno())
        os.replace(tmp_name, p)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return int(flip_offset)


# ------------------------------------------------------------------ FaultInjector
class FaultInjector:
    """Scripted, seeded fault injector supporting local/in-process and Docker/Linux modes."""

    def __init__(self, mode: str = "local", seed: int = 42):
        if mode not in ("local", "docker"):
            raise ValueError(f"Unsupported mode {mode!r}; expected 'local' or 'docker'")
        self.mode = mode
        self.seed = seed
        self.rng = random.Random(seed)
        self.history: list[dict[str, Any]] = []
        self._bg_tasks: set[asyncio.Task[Any]] = set()

    def _record(self, action: str, **details: Any) -> dict[str, Any]:
        ev = {"ts": time.time(), "mode": self.mode, "action": action, **details}
        self.history.append(ev)
        return ev

    # ---------------------------------------------- Local / in-process mode
    async def kill_node(self, server: Any) -> dict[str, Any]:
        """Immediately stop an in-process control/Raft node."""
        node_id = getattr(server, "node_id", None) or str(server)
        if hasattr(server, "kill") and callable(server.kill):
            res = server.kill()
            if inspect.isawaitable(res):
                await res
        elif hasattr(server, "stop") and callable(server.stop):
            res = server.stop()
            if inspect.isawaitable(res):
                await res
        else:
            raise TypeError(f"Server object {server!r} has neither stop() nor kill()")
        return self._record("kill_node", node_id=node_id)

    async def restart_node(self, factory: Any) -> Any:
        """Restart a node using a zero-arg callable/coroutine factory."""
        node = factory()
        if inspect.isawaitable(node):
            node = await node
        if hasattr(node, "start") and callable(node.start) and not getattr(node, "running", False):
            res = node.start()
            if inspect.isawaitable(res):
                await res
        node_id = getattr(node, "node_id", None) or str(node)
        self._record("restart_node", node_id=node_id)
        return node

    async def kill_worker(self, worker_task: Any) -> dict[str, Any]:
        """Kill an in-process worker asyncio.Task, Process, or worker object."""
        if isinstance(worker_task, asyncio.Task):
            worker_task.cancel()
            await asyncio.gather(worker_task, return_exceptions=True)
            target = worker_task.get_name()
        elif hasattr(worker_task, "kill") and callable(worker_task.kill):
            res = worker_task.kill()
            if inspect.isawaitable(res):
                await res
            target = getattr(worker_task, "name", str(worker_task))
        elif hasattr(worker_task, "stop") and callable(worker_task.stop):
            res = worker_task.stop()
            if inspect.isawaitable(res):
                await res
            target = getattr(worker_task, "worker_id", str(worker_task))
        else:
            raise TypeError(f"Unsupported worker handle: {worker_task!r}")
        return self._record("kill_worker", target=target)

    async def pause_worker(self, pause_event: Any, duration_s: float) -> dict[str, Any]:
        """Simulate SIGSTOP/SIGCONT in-process by toggling a pause Event for `duration_s`.

        Supports both conventions:
          - If `pause_event` is initially set (run-gate), clears it during pause and re-sets it.
          - If `pause_event` is initially unset (pause-flag), sets it during pause and clears it.
        """
        was_set = bool(pause_event.is_set())
        if was_set:
            pause_event.clear()
        else:
            pause_event.set()
        try:
            await asyncio.sleep(duration_s)
        finally:
            if was_set:
                pause_event.set()
            else:
                pause_event.clear()
        return self._record("pause_worker", duration_s=duration_s)

    def partition_node(
        self,
        fault_filter: Any,
        node_id: str,
        duration_s: float | None = None,
    ) -> dict[str, Any]:
        """Isolate a single node from all peers via an in-process FaultFilter."""
        if hasattr(fault_filter, "partition_node"):
            fault_filter.partition_node(node_id)
        elif hasattr(fault_filter, "isolate"):
            fault_filter.isolate(node_id)
        elif hasattr(fault_filter, "isolated") and isinstance(fault_filter.isolated, set):
            fault_filter.isolated.add(node_id)
        elif hasattr(fault_filter, "partition"):
            fault_filter.partition(node_id)
        else:
            raise TypeError(f"Unsupported fault_filter interface: {fault_filter!r}")

        if duration_s is not None:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                async def _auto_heal() -> None:
                    await asyncio.sleep(duration_s)
                    self.heal(fault_filter)

                task = loop.create_task(_auto_heal())
                self._bg_tasks.add(task)
                task.add_done_callback(self._bg_tasks.discard)

        return self._record("partition_node", node_id=node_id, duration_s=duration_s)

    def partition_groups(
        self,
        fault_filter: Any,
        group_a: Iterable[str],
        group_b: Iterable[str],
    ) -> dict[str, Any]:
        """Split the network between `group_a` and `group_b` via an in-process FaultFilter."""
        ga = list(group_a)
        gb = list(group_b)
        if hasattr(fault_filter, "partition_groups"):
            fault_filter.partition_groups(ga, gb)
        elif hasattr(fault_filter, "set_partition"):
            fault_filter.set_partition(ga, gb)
        elif hasattr(fault_filter, "partition"):
            fault_filter.partition(set(ga), set(gb))
        elif hasattr(fault_filter, "block_pair"):
            for a in ga:
                for b in gb:
                    fault_filter.block_pair(a, b)
                    fault_filter.block_pair(b, a)
        elif hasattr(fault_filter, "blocked_pairs") and isinstance(fault_filter.blocked_pairs, set):
            for a in ga:
                for b in gb:
                    fault_filter.blocked_pairs.add((a, b))
                    fault_filter.blocked_pairs.add((b, a))
        else:
            raise TypeError(f"Unsupported fault_filter interface: {fault_filter!r}")
        return self._record("partition_groups", group_a=ga, group_b=gb)

    def heal(self, fault_filter: Any) -> dict[str, Any]:
        """Remove all network partitions, delays, and packet drops on `fault_filter`."""
        if hasattr(fault_filter, "heal"):
            fault_filter.heal()
        elif hasattr(fault_filter, "clear"):
            fault_filter.clear()
        else:
            if hasattr(fault_filter, "isolated") and isinstance(fault_filter.isolated, set):
                fault_filter.isolated.clear()
            if hasattr(fault_filter, "blocked_pairs") and isinstance(fault_filter.blocked_pairs, set):
                fault_filter.blocked_pairs.clear()
            if hasattr(fault_filter, "delay_ms"):
                fault_filter.delay_ms = 0.0
            if hasattr(fault_filter, "loss_prob"):
                fault_filter.loss_prob = 0.0
        return self._record("heal")

    def inject_netem(
        self,
        fault_filter: Any,
        delay_ms: float = 0.0,
        loss_prob: float = 0.0,
    ) -> dict[str, Any]:
        """Inject simulated delay (ms) and packet loss probability into `fault_filter`."""
        if hasattr(fault_filter, "set_netem"):
            fault_filter.set_netem(delay_ms=delay_ms, loss_prob=loss_prob)
        elif hasattr(fault_filter, "inject_netem"):
            fault_filter.inject_netem(delay_ms=delay_ms, loss_prob=loss_prob)
        else:
            setattr(fault_filter, "delay_ms", float(delay_ms))
            setattr(fault_filter, "loss_prob", float(loss_prob))
        return self._record("inject_netem", delay_ms=float(delay_ms), loss_prob=float(loss_prob))

    def inject_clock_skew(self, clock_box: Any, delta_s: float) -> dict[str, Any]:
        """Inject a clock offset `delta_s` (seconds) into a mutable clock container."""
        if isinstance(clock_box, dict):
            clock_box["skew_s"] = float(delta_s)
            clock_box["delta_s"] = float(delta_s)
        elif isinstance(clock_box, list) and len(clock_box) >= 1:
            clock_box[0] = float(delta_s)
        elif hasattr(clock_box, "set_skew") and callable(clock_box.set_skew):
            clock_box.set_skew(float(delta_s))
        elif hasattr(clock_box, "skew_s"):
            clock_box.skew_s = float(delta_s)
        elif hasattr(clock_box, "offset_s"):
            clock_box.offset_s = float(delta_s)
        else:
            raise TypeError(f"Unsupported clock_box type: {type(clock_box)!r}")
        return self._record("inject_clock_skew", delta_s=float(delta_s))

    def corrupt_wal_record(self, log_path: str | Path, record_index: int = -1) -> int:
        """Corrupt a WAL record on disk and log the offset."""
        offset = corrupt_wal_record(log_path, record_index=record_index)
        self._record(
            "corrupt_wal_record",
            log_path=str(log_path),
            record_index=record_index,
            byte_offset=offset,
        )
        return offset

    # ---------------------------------------------- Docker / Linux mode helpers
    @staticmethod
    def docker_kill_cmd(container: str, signal_name: str = "SIGKILL") -> list[str]:
        return ["docker", "kill", "-s", signal_name, container]

    @staticmethod
    def docker_pause_cmds(container: str) -> tuple[list[str], list[str]]:
        return (
            ["docker", "kill", "-s", "SIGSTOP", container],
            ["docker", "kill", "-s", "SIGCONT", container],
        )

    @staticmethod
    def docker_partition_cmds(network: str, container: str) -> tuple[list[str], list[str]]:
        return (
            ["docker", "network", "disconnect", network, container],
            ["docker", "network", "connect", network, container],
        )

    @staticmethod
    def netem_cmd(
        container: str,
        delay_ms: float = 50.0,
        loss_pct: float = 5.0,
        interface: str = "eth0",
    ) -> list[str]:
        cmd = [
            "docker",
            "exec",
            container,
            "tc",
            "qdisc",
            "replace",
            "dev",
            interface,
            "root",
            "netem",
        ]
        if delay_ms > 0:
            cmd += ["delay", f"{delay_ms:g}ms"]
        if loss_pct > 0:
            cmd += ["loss", f"{loss_pct:g}%"]
        return cmd

    @staticmethod
    def netem_clear_cmd(container: str, interface: str = "eth0") -> list[str]:
        return ["docker", "exec", container, "tc", "qdisc", "del", "dev", interface, "root"]

    @staticmethod
    def iptables_drop_cmd(container: str, peer_ip: str, chain: str = "INPUT") -> list[str]:
        return ["docker", "exec", container, "iptables", "-A", chain, "-s", peer_ip, "-j", "DROP"]

    @staticmethod
    def iptables_flush_cmd(container: str) -> list[str]:
        return ["docker", "exec", container, "iptables", "-F"]

    @staticmethod
    def faketime_env(
        delta_s: float,
        lib_path: str = "/usr/lib/x86_64-linux-gnu/faketime/libfaketime.so.1",
    ) -> dict[str, str]:
        sign = "+" if delta_s >= 0 else "-"
        return {
            "LD_PRELOAD": lib_path,
            "FAKETIME": f"{sign}{abs(delta_s):.3f}s",
        }

    def run_docker_cmd(self, cmd: list[str], execute: bool = False) -> dict[str, Any]:
        """Log and optionally execute a Docker/Linux fault command."""
        if not execute:
            return self._record("docker_cmd_dry_run", cmd=cmd)
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return self._record(
            "docker_cmd",
            cmd=cmd,
            returncode=proc.returncode,
            stdout=proc.stdout.strip(),
            stderr=proc.stderr.strip(),
        )
