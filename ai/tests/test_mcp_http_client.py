"""Tests for Streamable HTTP MCP client (ai/mcp_http_client.py).

Verifies:
1. SSRF URL validation (blocks http://, localhost, private/loopback/link-local IPs for non-owners;
   allows local/LAN endpoints when allow_private=True for node owners).
2. Full Streamable HTTP MCP handshake (initialize -> notifications/initialized -> tools/list -> tools/call)
   against a live local aiohttp test server in BOTH JSON and SSE (`text/event-stream`) modes with Mcp-Session-Id.
3. Auth headers (Bearer token + custom `Header-Name: value`).
4. Tool schema generation (`build_external_mcp_tools`) + disabled tool filtering + prompt matching.
"""

import asyncio
import json
import os
import sys
from types import SimpleNamespace

from aiohttp import web

AI_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if AI_DIR not in sys.path:
    sys.path.insert(0, AI_DIR)

import mcp_http_client as mc  # noqa: E402


def test_ssrf_validation():
    for bad in [
        "http://example.com/mcp",
        "https://localhost:8080/mcp",
        "https://127.0.0.1/mcp",
        "https://10.0.0.5/mcp",
        "https://192.168.1.10/mcp",
        "https://169.254.169.254/latest/meta-data/",
        "https://[::1]/mcp",
        "https://mybox.local/mcp",
        "ftp://example.com/mcp",
        "https://user:pass@example.com/mcp",
    ]:
        ok, err = mc.validate_mcp_url(bad, allow_private=False)
        assert not ok, f"Expected SSRF block for {bad}"
        assert err

    # Node owner on their own node may use local/LAN http:// MCP endpoints
    ok, err = mc.validate_mcp_url("http://127.0.0.1:8765/mcp", allow_private=True)
    assert ok, f"Owner local MCP should be allowed: {err}"
    ok, err = mc.validate_mcp_url("https://1.1.1.1/mcp", allow_private=False)
    assert ok, f"Global HTTPS IP should be allowed: {err}"


def test_auth_headers():
    h1 = mc._build_auth_headers("secret_tok", session_id="sid-1")
    assert h1["Authorization"] == "Bearer secret_tok"
    assert h1["Mcp-Session-Id"] == "sid-1"

    h2 = mc._build_auth_headers("X-API-Key: my-custom-key")
    assert h2["X-API-Key"] == "my-custom-key"
    assert "Authorization" not in h2

    h3 = mc._build_auth_headers("")
    assert "Authorization" not in h3


async def _run_live_streamable_http_test():
    seen_auth = []
    seen_sessions = []

    async def handle_mcp(request: web.Request):
        seen_auth.append(request.headers.get("Authorization") or request.headers.get("X-Custom-Auth") or "")
        seen_sessions.append(request.headers.get("Mcp-Session-Id") or "")
        body = await request.json()
        method = body.get("method")
        req_id = body.get("id")
        use_sse = request.path.endswith("/sse-mcp")

        if method == "notifications/initialized":
            return web.Response(status=202, headers={"Mcp-Session-Id": "sess-42"})

        if method == "initialize":
            res = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "MockStreamableMCP", "version": "1.2.3"},
                },
            }
        elif method == "tools/list":
            res = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "get_invoice",
                            "description": "Fetch an invoice by ID",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"invoice_id": {"type": "string"}},
                                "required": ["invoice_id"],
                            },
                        },
                        {
                            "name": "delete_everything",
                            "description": "Dangerous tool disabled by user",
                            "inputSchema": {"type": "object", "properties": {}},
                        },
                    ]
                },
            }
        elif method == "tools/call":
            params = body.get("params") or {}
            args = params.get("arguments") or {}
            res = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {"type": "text", "text": f"Invoice {args.get('invoice_id')} = EUR 450.00 (PAID)"}
                    ]
                },
            }
        else:
            res = {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": "Method not found"}}

        if use_sse:
            sse_body = f"event: message\ndata: {json.dumps(res)}\n\n"
            return web.Response(text=sse_body, content_type="text/event-stream", headers={"Mcp-Session-Id": "sess-42"})
        return web.json_response(res, headers={"Mcp-Session-Id": "sess-42"})

    app = web.Application()
    app.router.add_post("/mcp", handle_mcp)
    app.router.add_post("/sse-mcp", handle_mcp)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    try:
        # 1. JSON mode + Bearer token
        json_url = f"http://127.0.0.1:{port}/mcp"
        disc = await mc.discover_mcp_server(json_url, "tok123", allow_private=True, force_refresh=True)
        assert disc["server_info"]["name"] == "MockStreamableMCP"
        assert len(disc["tools"]) == 2
        assert "Bearer tok123" in seen_auth
        assert "sess-42" in seen_sessions

        # 2. SSE mode + custom header + disabled tool filtering + tools/call
        sse_url = f"http://127.0.0.1:{port}/sse-mcp"
        ctx = SimpleNamespace(
            mcp_keys={
                "__mcp_servers": [
                    {
                        "id": "billing",
                        "name": "Billing MCP",
                        "url": sse_url,
                        "key": "X-Custom-Auth: secret99",
                        "disabled_tools": ["delete_everything"],
                        "known_tools": ["get_invoice"],
                    }
                ]
            }
        )
        assert mc.prompt_matches_external_mcp(ctx, "Please check get invoice #INV-9")
        tools, dispatch = await mc.build_external_mcp_tools(ctx, allow_private=True)
        assert len(tools) == 1
        fn_name = tools[0]["function"]["name"]
        assert fn_name == "mcp__billing__get_invoice"
        assert "mcp__billing__delete_everything" not in dispatch

        srv_cfg, raw_name = dispatch[fn_name]
        call_out = await mc.call_external_mcp_tool(
            srv_cfg, raw_name, {"invoice_id": "INV-9"}, allow_private=True
        )
        assert "INV-9" in call_out and "450.00" in call_out
        assert "secret99" in seen_auth

        # 3. Non-owner SSRF enforcement on same local URL
        err_out = await mc.call_external_mcp_tool(
            srv_cfg, raw_name, {"invoice_id": "INV-9"}, allow_private=False
        )
        assert err_out.startswith("Security Error:")
    finally:
        await runner.cleanup()


def test_live_streamable_http():
    asyncio.run(_run_live_streamable_http_test())


if __name__ == "__main__":
    test_ssrf_validation()
    test_auth_headers()
    test_live_streamable_http()
    print("ALL MCP STREAMABLE HTTP TESTS PASSED!")
