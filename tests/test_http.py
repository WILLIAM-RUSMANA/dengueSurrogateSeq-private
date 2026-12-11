"""Tests for the stdlib asyncio HTTP/1.1 server and client."""

import asyncio
import json

import pytest

from dsaudit.net.http import (
    AsyncHTTPServer,
    html_response,
    http_request,
    json_response,
    redirect_response,
)


def test_http_get_post_params_redirect_and_large_payload():
    async def run():
        srv = AsyncHTTPServer()

        async def handle_ping(req):
            return json_response({"ok": True, "q": req.query_param("k")})

        async def handle_item(req):
            return json_response({"id": req.path_params["item_id"], "body": req.json()})

        async def handle_redirect(req):
            return redirect_response(
                "http://127.0.0.1:9999/v2/claim",
                status=307,
                body_json={"error": "not_leader", "leader_id": "ctl-1"},
            )

        async def handle_html(req):
            return html_response("<h1>dashboard</h1>")

        async def handle_slow(req):
            await asyncio.sleep(0.4)
            return json_response({"slow": True})

        srv.add_route("GET", "/ping", handle_ping)
        srv.add_route("POST", "/items/{item_id}", handle_item)
        srv.add_route("POST", "/redirect", handle_redirect)
        srv.add_route("GET", "/", handle_html)
        srv.add_route("GET", "/slow", handle_slow)

        port = await srv.start("127.0.0.1", 0)
        base = f"http://127.0.0.1:{port}"
        try:
            # GET + query
            st, hdrs, body = await http_request("GET", f"{base}/ping?k=hello")
            assert st == 200
            assert "application/json" in hdrs["content-type"]
            assert json.loads(body) == {"ok": True, "q": "hello"}

            # POST + path params + large >2MB JSON payload
            big = "ACGT" * 600_000  # 2.4 MB
            st, _, body = await http_request("POST", f"{base}/items/run-42", json_body={"seq": big})
            assert st == 200
            parsed = json.loads(body)
            assert parsed["id"] == "run-42"
            assert len(parsed["body"]["seq"]) == len(big)

            # 307 redirect with JSON body and Location header
            st, hdrs, body = await http_request("POST", f"{base}/redirect", json_body={})
            assert st == 307
            assert hdrs["location"] == "http://127.0.0.1:9999/v2/claim"
            assert json.loads(body)["leader_id"] == "ctl-1"

            # HTML route
            st, hdrs, body = await http_request("GET", f"{base}/")
            assert st == 200
            assert "text/html" in hdrs["content-type"]
            assert b"<h1>dashboard</h1>" in body

            # 404 & 405
            st, _, _ = await http_request("GET", f"{base}/missing")
            assert st == 404
            st, _, _ = await http_request("DELETE", f"{base}/ping")
            assert st == 405

            # Timeout handling
            with pytest.raises(TimeoutError):
                await http_request("GET", f"{base}/slow", timeout=0.05)
        finally:
            await srv.stop()

    asyncio.run(run())
