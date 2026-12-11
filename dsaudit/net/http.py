"""Pure-stdlib asyncio HTTP/1.1 JSON server and client.

Speaks RFC 9112 HTTP/1.1 with exact Content-Length framing and Connection: close
so browsers, curl, requests, aiohttp, Docker containers, and localhost tests
interoperate cleanly with zero third-party dependencies.
"""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, urlsplit


class HTTPClientError(OSError):
    """Raised when an outgoing HTTP request fails or receives malformed data."""


@dataclass
class Request:
    method: str
    path: str
    query: dict[str, list[str]] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""
    path_params: dict[str, str] = field(default_factory=dict)

    def json(self) -> Any:
        if not self.body:
            return None
        return json.loads(self.body.decode("utf-8"))

    def query_param(self, key: str, default: str | None = None) -> str | None:
        vals = self.query.get(key)
        return vals[0] if vals else default


@dataclass
class Response:
    status: int = 200
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)


def json_response(
    data: Any,
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> Response:
    body = json.dumps(data, separators=(",", ":"), sort_keys=True, default=str).encode("utf-8")
    hdrs = {"Content-Type": "application/json; charset=utf-8"}
    if headers:
        hdrs.update(headers)
    return Response(status=status, body=body, headers=hdrs)


def text_response(
    text: str,
    status: int = 200,
    content_type: str = "text/plain; charset=utf-8",
    headers: dict[str, str] | None = None,
) -> Response:
    hdrs = {"Content-Type": content_type}
    if headers:
        hdrs.update(headers)
    return Response(status=status, body=text.encode("utf-8"), headers=hdrs)


def html_response(
    html: str,
    status: int = 200,
    headers: dict[str, str] | None = None,
) -> Response:
    return text_response(html, status=status, content_type="text/html; charset=utf-8", headers=headers)


def redirect_response(
    location: str,
    status: int = 307,
    body_json: Any = None,
    headers: dict[str, str] | None = None,
) -> Response:
    hdrs = {"Location": location}
    if headers:
        hdrs.update(headers)
    if body_json is not None:
        return json_response(body_json, status=status, headers=hdrs)
    return Response(status=status, body=b"", headers=hdrs)


def _reason_phrase(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Unknown"


def _compile_pattern(pattern: str) -> re.Pattern[str]:
    parts = pattern.strip("/").split("/") if pattern != "/" else [""]
    regex_parts = []
    for part in parts:
        if part.startswith("{") and part.endswith("}") and len(part) > 2:
            name = part[1:-1]
            regex_parts.append(f"(?P<{name}>[^/]+)")
        else:
            regex_parts.append(re.escape(part))
    if pattern == "/":
        return re.compile(r"^/$")
    return re.compile("^/" + "/".join(regex_parts) + "$")


Handler = Callable[[Request], Awaitable[Response]]


class AsyncHTTPServer:
    """Minimal RFC 9112 HTTP/1.1 server built on asyncio streams."""

    def __init__(self, read_timeout: float = 30.0, max_body_bytes: int = 64 * 1024 * 1024):
        self._routes: list[tuple[str, re.Pattern[str], Handler]] = []
        self._server: asyncio.AbstractServer | None = None
        self._tasks: set[asyncio.Task[Any]] = set()
        self.read_timeout = read_timeout
        self.max_body_bytes = max_body_bytes
        self.host: str = ""
        self.port: int = 0

    def add_route(self, method: str, pattern: str, handler: Handler) -> None:
        self._routes.append((method.upper(), _compile_pattern(pattern), handler))

    async def start(self, host: str = "127.0.0.1", port: int = 0) -> int:
        self._server = await asyncio.start_server(
            self._accept,
            host=host,
            port=port,
            limit=1024 * 1024,
        )
        sock = self._server.sockets[0]
        self.host, self.port = sock.getsockname()[:2]
        return self.port

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            try:
                await asyncio.wait_for(self._server.wait_closed(), timeout=2.0)
            except Exception:
                pass
            self._server = None
        if self._tasks:
            tasks = list(self._tasks)
            for t in tasks:
                t.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            self._tasks.clear()

    def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.create_task(self._handle_client(reader, writer))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _match_route(self, method: str, path: str) -> tuple[Handler | None, dict[str, str], bool]:
        path_matched = False
        for route_method, regex, handler in self._routes:
            m = regex.match(path)
            if m:
                path_matched = True
                if route_method == method or (method == "HEAD" and route_method == "GET"):
                    return handler, m.groupdict(), True
        return None, {}, path_matched

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            header_blob = await asyncio.wait_for(
                reader.readuntil(b"\r\n\r\n"),
                timeout=self.read_timeout,
            )
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError, asyncio.LimitOverrunError):
            await self._close_writer(writer)
            return
        except asyncio.CancelledError:
            await self._close_writer(writer)
            raise

        try:
            lines = header_blob[:-4].decode("latin-1").split("\r\n")
            if not lines or not lines[0]:
                await self._write_response(writer, json_response({"error": "bad_request"}, status=400))
                return
            req_parts = lines[0].split(" ", 2)
            if len(req_parts) != 3:
                await self._write_response(writer, json_response({"error": "bad_request"}, status=400))
                return
            method, target, _version = req_parts
            headers: dict[str, str] = {}
            for line in lines[1:]:
                if ":" in line:
                    k, v = line.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if headers.get("expect", "").lower() == "100-continue":
                writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
                await writer.drain()

            body = b""
            te = headers.get("transfer-encoding", "").lower()
            if "chunked" in te:
                body = await self._read_chunked(reader)
            elif "content-length" in headers:
                try:
                    length = int(headers["content-length"])
                except ValueError:
                    await self._write_response(writer, json_response({"error": "invalid_content_length"}, status=400))
                    return
                if length < 0 or length > self.max_body_bytes:
                    await self._write_response(writer, json_response({"error": "payload_too_large"}, status=413))
                    return
                if length > 0:
                    body = await asyncio.wait_for(reader.readexactly(length), timeout=self.read_timeout)

            split = urlsplit(target)
            path = split.path or "/"
            query = parse_qs(split.query, keep_blank_values=True)

            handler, path_params, path_matched = self._match_route(method.upper(), path)
            if handler is None:
                if path_matched:
                    resp = json_response({"error": "method_not_allowed"}, status=405)
                else:
                    resp = json_response({"error": "not_found", "path": path}, status=404)
            else:
                req = Request(
                    method=method.upper(),
                    path=path,
                    query=query,
                    headers=headers,
                    body=body,
                    path_params=path_params,
                )
                try:
                    resp = await handler(req)
                except Exception as exc:
                    resp = json_response({"error": "internal_error", "detail": f"{type(exc).__name__}: {exc}"}, status=500)

            await self._write_response(writer, resp, head_only=(method.upper() == "HEAD"))
        except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError):
            pass
        except asyncio.CancelledError:
            raise
        finally:
            await self._close_writer(writer)

    async def _read_chunked(self, reader: asyncio.StreamReader) -> bytes:
        chunks: list[bytes] = []
        total = 0
        while True:
            size_line = await asyncio.wait_for(reader.readline(), timeout=self.read_timeout)
            size_str = size_line.split(b";", 1)[0].strip()
            size = int(size_str, 16)
            if size == 0:
                # consume trailing CRLF
                await asyncio.wait_for(reader.readline(), timeout=self.read_timeout)
                break
            total += size
            if total > self.max_body_bytes:
                raise ValueError("chunked body exceeds max_body_bytes")
            data = await asyncio.wait_for(reader.readexactly(size), timeout=self.read_timeout)
            chunks.append(data)
            await asyncio.wait_for(reader.readexactly(2), timeout=self.read_timeout)  # CRLF
        return b"".join(chunks)

    async def _write_response(
        self,
        writer: asyncio.StreamWriter,
        resp: Response,
        head_only: bool = False,
    ) -> None:
        hdrs = dict(resp.headers)
        hdrs.setdefault("Content-Type", "application/octet-stream")
        hdrs["Content-Length"] = str(len(resp.body))
        hdrs["Connection"] = "close"
        status_line = f"HTTP/1.1 {resp.status} {_reason_phrase(resp.status)}\r\n"
        head = status_line + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
        writer.write(head.encode("latin-1"))
        if resp.body and not head_only:
            writer.write(resp.body)
        await writer.drain()

    @staticmethod
    async def _close_writer(writer: asyncio.StreamWriter) -> None:
        try:
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
        except Exception:
            pass


async def http_request(
    method: str,
    url: str,
    json_body: Any = None,
    body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 10.0,
) -> tuple[int, dict[str, str], bytes]:
    """Send an HTTP/1.1 request and return (status, lowercased_headers, body)."""
    split = urlsplit(url)
    if split.scheme not in ("http", ""):
        raise HTTPClientError(f"unsupported URL scheme: {split.scheme!r}")
    host = split.hostname
    if not host:
        raise HTTPClientError(f"missing host in URL: {url!r}")
    port = split.port or 80
    path = split.path or "/"
    if split.query:
        path = f"{path}?{split.query}"

    req_headers: dict[str, str] = {
        "Host": f"{host}:{port}",
        "Connection": "close",
        "Accept": "*/*",
    }
    payload = b""
    if json_body is not None:
        payload = json.dumps(json_body, separators=(",", ":"), default=str).encode("utf-8")
        req_headers["Content-Type"] = "application/json; charset=utf-8"
    elif body is not None:
        payload = body
    if headers:
        req_headers.update(headers)
    req_headers["Content-Length"] = str(len(payload))

    req_head = (
        f"{method.upper()} {path} HTTP/1.1\r\n"
        + "".join(f"{k}: {v}\r\n" for k, v in req_headers.items())
        + "\r\n"
    ).encode("latin-1")

    writer: asyncio.StreamWriter | None = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, port, limit=1024 * 1024),
            timeout=timeout,
        )
        writer.write(req_head)
        if payload:
            writer.write(payload)
        await asyncio.wait_for(writer.drain(), timeout=timeout)

        header_blob = await asyncio.wait_for(
            reader.readuntil(b"\r\n\r\n"),
            timeout=timeout,
        )
        lines = header_blob[:-4].decode("latin-1").split("\r\n")
        if not lines:
            raise HTTPClientError("empty HTTP response")
        parts = lines[0].split(" ", 2)
        if len(parts) < 2:
            raise HTTPClientError(f"malformed status line: {lines[0]!r}")
        status = int(parts[1])
        resp_headers: dict[str, str] = {}
        for line in lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                resp_headers[k.strip().lower()] = v.strip()

        if method.upper() == "HEAD" or status in (204, 304):
            resp_body = b""
        elif "content-length" in resp_headers:
            length = int(resp_headers["content-length"])
            resp_body = (
                await asyncio.wait_for(reader.readexactly(length), timeout=timeout)
                if length > 0
                else b""
            )
        else:
            resp_body = await asyncio.wait_for(reader.read(), timeout=timeout)
        return status, resp_headers, resp_body
    except asyncio.TimeoutError as exc:
        raise TimeoutError(f"HTTP {method} {url} timed out after {timeout}s") from exc
    except HTTPClientError:
        raise
    except (OSError, asyncio.IncompleteReadError, ValueError) as exc:
        raise HTTPClientError(f"HTTP {method} {url} failed: {exc}") from exc
    finally:
        if writer is not None:
            try:
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
            except Exception:
                pass
