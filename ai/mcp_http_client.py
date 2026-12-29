"""
Streamable HTTP MCP Client (MCP spec 2025-03-26) for Direct AI Assistant.

Allows users to register arbitrary Streamable HTTP MCP servers right from the browser UI
(encrypted inside their DID graph), run automatic `tools/list` discovery, and invoke
external MCP tools (`tools/call`) seamlessly inside the assistant's agent loop.

Security:
- Enforces strict SSRF validation for non-owner callers on shared/public nodes:
  blocks http://, localhost, private/loopback/link-local/metadata IP ranges (IPv4 & IPv6),
  and DNS hostnames resolving to non-global IPs.
- Trusted node owners on their own self-hosted AI node may additionally connect LAN/localhost
  MCP servers (`allow_private=True`).
"""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import re
import socket
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

import aiohttp

logger = logging.getLogger("direct.mcp_http")

MCP_PROTOCOL_VERSION = "2025-03-26"
MCP_CLIENT_INFO = {"name": "Direct-AI-Assistant", "version": "1.0.0"}

DISCOVER_TIMEOUT_SEC = 12.0
TOOL_CALL_TIMEOUT_SEC = 25.0
TOOLS_CACHE_TTL_SEC = 300.0
MAX_TOOLS_PER_SERVER = 40
MAX_TOTAL_EXTERNAL_TOOLS = 80
MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # 2 MiB safety cap

# (url, key_hash) -> {"ts": float, "tools": list, "server_info": dict, "protocol_version": str}
_TOOLS_CACHE: Dict[Tuple[str, str], Dict[str, Any]] = {}


def _sanitize_slug(raw: str, max_len: int = 24) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(raw or "").strip()).strip("_")
    return (s or "srv")[:max_len]


def _key_fingerprint(key: str) -> str:
    if not key:
        return "nokey"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def _is_forbidden_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped:
        ip_obj = ip_obj.ipv4_mapped
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    )


def validate_mcp_url(url: str, allow_private: bool = False) -> Tuple[bool, str]:
    """Validates a Streamable HTTP MCP endpoint URL against SSRF rules."""
    raw = str(url or "").strip()
    if not raw:
        return False, "MCP server URL is required."
    if len(raw) > 2048:
        return False, "MCP server URL is too long."

    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if allow_private:
        if scheme not in ("https", "http"):
            return False, "MCP server URL must start with https:// or http://."
    else:
        if scheme != "https":
            return False, "Public AI nodes only allow https:// MCP servers (self-host your own AI node for local http:// MCP)."

    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "MCP server URL is missing a valid hostname."
    if parsed.username or parsed.password:
        return False, "Embedded credentials in URL are not allowed; use the API Key / Token field."

    if not allow_private:
        if host in ("localhost", "localhost.localdomain") or host.endswith(".local") or host.endswith(".internal"):
            return False, "Localhost and internal hostnames are blocked on public AI nodes."

        # Check literal IP first
        try:
            ip_lit = ipaddress.ip_address(host.strip("[]"))
            if _is_forbidden_ip(ip_lit):
                return False, "Private, loopback, or link-local IP addresses are blocked on public AI nodes."
            return True, ""
        except ValueError:
            pass

        # Resolve DNS and verify every resolved IP is globally routable
        try:
            infos = socket.getaddrinfo(host, parsed.port or 443, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            return False, f"Could not resolve hostname '{host}': {exc}"
        if not infos:
            return False, f"Hostname '{host}' did not resolve to any IP address."
        for info in infos:
            addr = info[4][0]
            try:
                ip_obj = ipaddress.ip_address(addr)
            except ValueError:
                return False, f"Invalid resolved IP '{addr}'."
            if _is_forbidden_ip(ip_obj):
                return False, f"Hostname '{host}' resolves to a private/internal IP and is blocked on public AI nodes."

    return True, ""


def _build_auth_headers(api_key: str, session_id: str = "") -> Dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": MCP_PROTOCOL_VERSION,
        "User-Agent": "Direct-MCP-Client/1.0",
    }
    if session_id:
        headers["Mcp-Session-Id"] = session_id

    tok = str(api_key or "").strip()
    if tok:
        # Support optional "Header-Name: value" syntax (e.g. "X-API-Key: secret")
        if ":" in tok and not tok.lower().startswith(("bearer ", "basic ")):
            h_name, h_val = tok.split(":", 1)
            h_name = h_name.strip()
            h_val = h_val.strip()
            if re.fullmatch(r"[A-Za-z0-9-]{2,48}", h_name) and h_val:
                headers[h_name] = h_val
            else:
                headers["Authorization"] = f"Bearer {tok}"
        elif tok.lower().startswith(("bearer ", "basic ")):
            headers["Authorization"] = tok
        else:
            headers["Authorization"] = f"Bearer {tok}"
    return headers


def _parse_sse_jsonrpc(text: str, expected_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Extracts the matching JSON-RPC response object from a Streamable HTTP SSE body."""
    last_obj = None
    data_lines: List[str] = []

    def _flush() -> Optional[Dict[str, Any]]:
        nonlocal last_obj
        if not data_lines:
            return None
        payload = "\n".join(data_lines).strip()
        data_lines.clear()
        if not payload or payload == "[DONE]":
            return None
        try:
            obj = json.loads(payload)
        except Exception:
            return None
        if isinstance(obj, dict):
            last_obj = obj
            if expected_id is not None and obj.get("id") == expected_id:
                return obj
            if "result" in obj or "error" in obj:
                return obj
        return None

    for line in text.splitlines():
        if not line.strip():
            hit = _flush()
            if hit is not None and (expected_id is None or hit.get("id") == expected_id):
                return hit
            continue
        if line.startswith("data:"):
            data_lines.append(line[5:].lstrip())
    hit = _flush()
    if hit is not None:
        return hit
    return last_obj


async def _rpc_post(
    session: aiohttp.ClientSession,
    url: str,
    api_key: str,
    payload: Dict[str, Any],
    session_id: str = "",
    timeout_sec: float = DISCOVER_TIMEOUT_SEC,
) -> Tuple[Optional[Dict[str, Any]], str]:
    """Sends a JSON-RPC message to a Streamable HTTP MCP endpoint and returns (parsed_response, new_session_id)."""
    headers = _build_auth_headers(api_key, session_id=session_id)
    req_id = payload.get("id")
    async with session.post(
        url,
        json=payload,
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=timeout_sec),
        allow_redirects=False,
    ) as resp:
        new_sid = (resp.headers.get("Mcp-Session-Id") or resp.headers.get("mcp-session-id") or session_id or "").strip()
        if resp.status == 202:
            # Accepted notification (e.g. notifications/initialized)
            return None, new_sid
        raw = await resp.content.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise RuntimeError("MCP server response exceeded 2 MiB safety limit.")
        text = raw.decode("utf-8", errors="replace").strip()
        if resp.status >= 400:
            detail = text[:300] if text else f"HTTP {resp.status}"
            raise RuntimeError(f"MCP HTTP {resp.status}: {detail}")
        if not text:
            return None, new_sid

        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "text/event-stream" in ctype or text.startswith("event:") or text.startswith("data:"):
            parsed = _parse_sse_jsonrpc(text, expected_id=req_id)
        else:
            parsed = json.loads(text)
            if isinstance(parsed, list):
                parsed = next((x for x in parsed if isinstance(x, dict) and (req_id is None or x.get("id") == req_id)), parsed[0] if parsed else None)
        if isinstance(parsed, dict) and "error" in parsed and parsed["error"]:
            err = parsed["error"]
            msg = err.get("message") if isinstance(err, dict) else str(err)
            code = err.get("code") if isinstance(err, dict) else ""
            raise RuntimeError(f"MCP error {code}: {msg}".strip())
        return parsed if isinstance(parsed, dict) else None, new_sid


async def _init_session(
    session: aiohttp.ClientSession,
    url: str,
    api_key: str,
    timeout_sec: float = DISCOVER_TIMEOUT_SEC,
) -> Tuple[str, Dict[str, Any], str]:
    """Performs MCP initialize + notifications/initialized handshake."""
    init_req = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": MCP_CLIENT_INFO,
        },
    }
    resp, sid = await _rpc_post(session, url, api_key, init_req, timeout_sec=timeout_sec)
    result = (resp or {}).get("result") or {}
    server_info = result.get("serverInfo") if isinstance(result.get("serverInfo"), dict) else {}
    proto = str(result.get("protocolVersion") or MCP_PROTOCOL_VERSION)

    # Best-effort notifications/initialized (per MCP spec)
    try:
        await _rpc_post(
            session,
            url,
            api_key,
            {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
            session_id=sid,
            timeout_sec=min(5.0, timeout_sec),
        )
    except Exception:
        pass
    return sid, server_info, proto


async def discover_mcp_server(
    url: str,
    api_key: str = "",
    *,
    allow_private: bool = False,
    force_refresh: bool = False,
    timeout_sec: float = DISCOVER_TIMEOUT_SEC,
) -> Dict[str, Any]:
    """Connects to a Streamable HTTP MCP server and returns discovered tools + serverInfo."""
    ok, err = await asyncio.to_thread(validate_mcp_url, url, allow_private)
    if not ok:
        raise ValueError(err)

    cache_key = (url.strip(), _key_fingerprint(api_key))
    now = time.time()
    if not force_refresh:
        cached = _TOOLS_CACHE.get(cache_key)
        if cached and (now - cached["ts"]) < TOOLS_CACHE_TTL_SEC:
            return cached

    async with aiohttp.ClientSession() as session:
        sid, server_info, proto = await _init_session(session, url.strip(), api_key, timeout_sec=timeout_sec)
        tools: List[Dict[str, Any]] = []
        cursor = None
        for _ in range(3):  # up to 3 pagination pages
            params = {"cursor": cursor} if cursor else {}
            resp, sid = await _rpc_post(
                session,
                url.strip(),
                api_key,
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": params},
                session_id=sid,
                timeout_sec=timeout_sec,
            )
            res = (resp or {}).get("result") or {}
            page_tools = res.get("tools") if isinstance(res.get("tools"), list) else []
            for t in page_tools:
                if not isinstance(t, dict) or not t.get("name"):
                    continue
                schema = t.get("inputSchema")
                if not isinstance(schema, dict):
                    schema = {"type": "object", "properties": {}}
                tools.append({
                    "name": str(t["name"]).strip(),
                    "description": str(t.get("description") or "").strip()[:500],
                    "inputSchema": schema,
                })
                if len(tools) >= MAX_TOOLS_PER_SERVER:
                    break
            cursor = res.get("nextCursor")
            if not cursor or len(tools) >= MAX_TOOLS_PER_SERVER:
                break

    entry = {
        "ts": now,
        "tools": tools,
        "server_info": server_info,
        "protocol_version": proto,
    }
    _TOOLS_CACHE[cache_key] = entry
    return entry


def _flatten_mcp_call_result(result: Any) -> str:
    """Converts MCP `tools/call` result payload into clean text for the LLM."""
    if not isinstance(result, dict):
        return str(result)
    is_err = bool(result.get("isError"))
    content = result.get("content")
    parts: List[str] = []
    if isinstance(content, list):
        for blk in content:
            if not isinstance(blk, dict):
                parts.append(str(blk))
                continue
            btype = blk.get("type")
            if btype == "text":
                parts.append(str(blk.get("text") or ""))
            elif btype == "resource":
                res = blk.get("resource") or {}
                txt = res.get("text") or res.get("uri") or json.dumps(res, ensure_ascii=False)
                parts.append(str(txt))
            elif btype == "image":
                parts.append(f"[Image returned: {blk.get('mimeType', 'image')}]")
            else:
                parts.append(json.dumps(blk, ensure_ascii=False))
    elif "structuredContent" in result:
        parts.append(json.dumps(result["structuredContent"], ensure_ascii=False))
    else:
        parts.append(json.dumps(result, ensure_ascii=False))

    out = "\n".join(p for p in parts if p).strip() or "(empty response)"
    if len(out) > 12000:
        out = out[:12000] + "\n... [truncated]"
    return f"Error from MCP tool: {out}" if is_err else out


async def call_external_mcp_tool(
    server_cfg: Dict[str, Any],
    raw_tool_name: str,
    arguments: Dict[str, Any],
    *,
    allow_private: bool = False,
    timeout_sec: float = TOOL_CALL_TIMEOUT_SEC,
) -> str:
    """Invokes a single tool on an external Streamable HTTP MCP server."""
    url = str(server_cfg.get("url") or "").strip()
    api_key = str(server_cfg.get("key") or "").strip()
    ok, err = await asyncio.to_thread(validate_mcp_url, url, allow_private)
    if not ok:
        return f"Security Error: {err}"

    try:
        async with aiohttp.ClientSession() as session:
            sid, _, _ = await _init_session(session, url, api_key, timeout_sec=min(10.0, timeout_sec))
            resp, _ = await _rpc_post(
                session,
                url,
                api_key,
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {
                        "name": raw_tool_name,
                        "arguments": arguments if isinstance(arguments, dict) else {},
                    },
                },
                session_id=sid,
                timeout_sec=timeout_sec,
            )
            return _flatten_mcp_call_result((resp or {}).get("result"))
    except Exception as exc:
        logger.warning("[MCP HTTP] tools/call failed (%s @ %s): %s", raw_tool_name, url, exc)
        return f"Error calling MCP tool '{raw_tool_name}': {exc}"


def extract_enabled_mcp_servers(ctx: Any) -> List[Dict[str, Any]]:
    """Extracts enabled Streamable HTTP MCP server configs from ctx.mcp_keys."""
    mcp_keys = getattr(ctx, "mcp_keys", None) if ctx is not None else None
    if not isinstance(mcp_keys, dict):
        return []
    raw_list = mcp_keys.get("__mcp_servers")
    if not isinstance(raw_list, list):
        return []
    out: List[Dict[str, Any]] = []
    seen_urls = set()
    for item in raw_list[:8]:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url or url in seen_urls:
            continue
        seen_urls.add(url)
        out.append({
            "id": _sanitize_slug(item.get("id") or item.get("name") or "mcp", max_len=20),
            "name": str(item.get("name") or item.get("id") or "Custom MCP").strip()[:60],
            "url": url,
            "key": str(item.get("key") or "").strip(),
            "disabled_tools": {str(x) for x in (item.get("disabled_tools") or []) if x},
            "known_tools": [str(x) for x in (item.get("known_tools") or []) if x],
        })
    return out


def prompt_matches_external_mcp(ctx: Any, prompt: str) -> bool:
    """Returns True if the user has enabled external MCP servers and their prompt mentions one of their servers/tools or 'mcp'."""
    servers = extract_enabled_mcp_servers(ctx)
    if not servers:
        return False
    low = str(prompt or "").lower()
    if any(k in low for k in ("mcp", "tool", "tools", "инструмент")):
        return True
    for srv in servers:
        for token in [srv["id"].lower(), srv["name"].lower()] + [t.lower() for t in srv.get("known_tools") or []]:
            tok = token.strip()
            if len(tok) >= 3 and tok in low:
                return True
            # Also match space-separated form of snake_case tool names (e.g. "get_weather" -> "get weather")
            spaced = tok.replace("_", " ").replace("-", " ").strip()
            if len(spaced) >= 4 and spaced in low:
                return True
    return False


async def build_external_mcp_tools(
    ctx: Any,
    *,
    allow_private: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Tuple[Dict[str, Any], str]]]:
    """Discovers tools for all enabled user Streamable HTTP MCP servers and returns (openai_tools, dispatch_map)."""
    servers = extract_enabled_mcp_servers(ctx)
    if not servers:
        return [], {}

    async def _discover_one(srv: Dict[str, Any]):
        try:
            info = await discover_mcp_server(
                srv["url"],
                srv["key"],
                allow_private=allow_private,
                force_refresh=False,
                timeout_sec=8.0,
            )
            return srv, info.get("tools") or []
        except Exception as exc:
            logger.warning("[MCP HTTP] Skipping unreachable MCP server %s (%s): %s", srv["name"], srv["url"], exc)
            return srv, []

    results = await asyncio.gather(*(_discover_one(s) for s in servers))
    openai_tools: List[Dict[str, Any]] = []
    dispatch_map: Dict[str, Tuple[Dict[str, Any], str]] = {}

    for srv, tools in results:
        disabled = srv.get("disabled_tools") or set()
        for t in tools:
            raw_name = t["name"]
            if raw_name in disabled:
                continue
            fn_name = f"mcp__{srv['id']}__{_sanitize_slug(raw_name, max_len=36)}"[:64]
            if fn_name in dispatch_map:
                continue
            desc = t.get("description") or f"Call {raw_name} on {srv['name']}"
            schema = t.get("inputSchema") if isinstance(t.get("inputSchema"), dict) else {"type": "object", "properties": {}}
            if "type" not in schema:
                schema = {"type": "object", **schema}
            openai_tools.append({
                "type": "function",
                "function": {
                    "name": fn_name,
                    "description": f"[{srv['name']} MCP] {desc}",
                    "parameters": schema,
                },
            })
            dispatch_map[fn_name] = (srv, raw_name)
            if len(openai_tools) >= MAX_TOTAL_EXTERNAL_TOOLS:
                return openai_tools, dispatch_map

    return openai_tools, dispatch_map
