/**
 * Web-Standard HTTP API router for Direct Gateway v2.
 * Handles:
 *   GET  /health
 *   GET  /.well-known/direct-gateway.json
 *   POST /api/ice-config
 *   GET  /api/devices/nearby
 *   GET|POST /api/ai-node
 *   OPTIONS * (CORS preflight)
 *
 * Returns null if the request should be passed through to static SPA hosting.
 */

import { hashClientIp } from "./crypto.js";
import { buildIceConfig } from "./ice.js";
import { buildGatewayManifest } from "./manifest.js";
import { PROTOCOL_NAME, PROTOCOL_VERSION } from "./protocol.js";

export function corsHeaders(config = {}, reqOrigin = "") {
  const allowed = (config.CORS_ORIGINS || "*").trim();
  const allowOrigin =
    allowed === "*"
      ? "*"
      : allowed
          .split(",")
          .map((s) => s.trim())
          .includes(reqOrigin)
        ? reqOrigin
        : allowed.split(",")[0].trim();

  return {
    "Access-Control-Allow-Origin": allowOrigin,
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, Accept",
    "Access-Control-Max-Age": "86400",
  };
}

export function jsonResponse(body, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      ...extraHeaders,
    },
  });
}

export async function handleApiRequest(request, ctx) {
  const {
    runtime,
    config = {},
    clientIp = "",
    getNearbyDevices,
    getOnlineDevicesForIds,
    getAiNodeStatus,
    registerLegacyDevice,
    handleLegacySignaling,
    fetchImpl,
  } = ctx;

  const url = new URL(request.url);
  const path = url.pathname;
  const method = request.method.toUpperCase();
  const reqOrigin = request.headers.get("Origin") || "";
  const cors = corsHeaders(config, reqOrigin);

  if (
    method === "OPTIONS" &&
    (path.startsWith("/api/") ||
      path.startsWith("/.well-known/") ||
      path === "/health" ||
      path === "/signin" ||
      path === "/rest")
  ) {
    return new Response(null, { status: 204, headers: cors });
  }

  if (path === "/health" && method === "GET") {
    return jsonResponse(
      {
        ok: true,
        protocol: PROTOCOL_NAME,
        version: PROTOCOL_VERSION,
        runtime,
        gatewayId: String(config.GATEWAY_ID || url.hostname),
        ts: Date.now(),
      },
      200,
      { ...cors, "Cache-Control": "no-store" }
    );
  }

  if (path === "/.well-known/direct-gateway.json" && method === "GET") {
    const manifest = buildGatewayManifest(config, request.url);
    return jsonResponse(manifest, 200, {
      ...cors,
      "Cache-Control": "no-cache",
    });
  }

  if (path === "/api/ice-config" && (method === "POST" || method === "GET")) {
    let body = {};
    if (method === "POST") {
      try {
        const text = await request.text();
        if (text.trim()) body = JSON.parse(text);
      } catch {
        return jsonResponse({ error: "invalid_json" }, 400, cors);
      }
    }
    const ice = await buildIceConfig(config, {
      peerId: body.peerId,
      ttl: body.ttl,
      fetchImpl,
    });
    return jsonResponse(ice, 200, {
      ...cors,
      "Cache-Control": "no-store",
    });
  }

  if ((path === "/api/devices/nearby" || path === "/api/my-nearby") && method === "GET") {
    const ipHash = await hashClientIp(clientIp);
    const devices = ipHash && typeof getNearbyDevices === "function" ? await getNearbyDevices(ipHash) : [];
    return jsonResponse({ status: "ok", devices }, 200, {
      ...cors,
      "Cache-Control": "no-store",
    });
  }

  if (path === "/api/devices" && method === "POST" && typeof getOnlineDevicesForIds === "function") {
    let body = {};
    try {
      const text = await request.text();
      if (text.trim()) body = JSON.parse(text);
    } catch {
      return jsonResponse({ status: "error", error: "invalid_json" }, 400, cors);
    }
    const devices = await getOnlineDevicesForIds(body.linkIds || []);
    return jsonResponse({ status: "ok", devices }, 200, {
      ...cors,
      "Cache-Control": "no-store",
    });
  }

  if (path === "/api/ai-node" && (method === "POST" || method === "GET")) {
    const configuredLinkId = String(config.PUBLIC_AI_NODE_LINK_ID || "").trim();
    if (!configuredLinkId) {
      return jsonResponse({ status: "ok", aiNode: null }, 200, {
        ...cors,
        "Cache-Control": "no-store",
      });
    }
    let online = false;
    let name = String(config.PUBLIC_AI_NODE_NAME || "Direct Public AI").trim();
    if (typeof getAiNodeStatus === "function") {
      const st = await getAiNodeStatus(configuredLinkId);
      if (st) {
        online = Boolean(st.online);
        if (st.meta?.name) name = st.meta.name;
      }
    }
    if (!online) {
      return jsonResponse({ status: "ok", aiNode: null }, 200, {
        ...cors,
        "Cache-Control": "no-store",
      });
    }
    return jsonResponse(
      {
        status: "ok",
        aiNode: {
          linkID: configuredLinkId,
          name,
          shareName: String(config.PUBLIC_AI_NODE_SHARE || name),
          owner: String(config.PUBLIC_AI_NODE_OWNER || "system"),
          type: "ai-node",
          capabilities: ["chat"],
          status: "online",
          online: true,
        },
      },
      200,
      { ...cors, "Cache-Control": "no-store" }
    );
  }

  // Best-effort legacy profile sync endpoint (storage-path.js / Settings.svelte)
  if (path === "/rest" && method === "POST") {
    return jsonResponse({ status: "ok" }, 200, {
      ...cors,
      "Cache-Control": "no-store",
    });
  }

  // Legacy compatibility endpoints for already-published Capacitor mobile clients
  if (path === "/signin" && method === "POST") {
    let body = {};
    try {
      const text = await request.text();
      if (text.trim()) body = JSON.parse(text);
    } catch {}
    const deviceKey = String(body.device_key || body.token || "").trim();
    return jsonResponse(
      {
        ok: true,
        status: "ok",
        user: "anonymous",
        session: deviceKey,
        token: deviceKey,
      },
      200,
      { ...cors, "Cache-Control": "no-store" }
    );
  }

  if (path === "/api/device/register" && method === "POST" && typeof registerLegacyDevice === "function") {
    let body = {};
    try {
      const text = await request.text();
      if (text.trim()) body = JSON.parse(text);
    } catch {
      return jsonResponse({ status: "error", error: "invalid_json" }, 400, cors);
    }
    const authHeader = request.headers.get("Authorization") || "";
    const tokenFromHeader = authHeader.replace(/^(token|bearer)\s*[: ]?/i, "").trim();
    const ownerToken = String(url.searchParams.get("token") || tokenFromHeader || body.token || "").trim();
    const result = await registerLegacyDevice({
      linkId: body.linkId || body.linkID || "",
      ownerToken,
    });
    return jsonResponse(result.body, result.status, { ...cors, "Cache-Control": "no-store" });
  }

  if (path === "/api/signaling" && (method === "POST" || method === "GET") && typeof handleLegacySignaling === "function") {
    let body = {};
    if (method === "POST") {
      try {
        const text = await request.text();
        if (text.trim()) body = JSON.parse(text);
      } catch {
        return jsonResponse({ status: "error", error: "invalid_json" }, 400, cors);
      }
    }
    const authHeader = request.headers.get("Authorization") || "";
    const tokenFromHeader = authHeader.replace(/^(token|bearer)\s*[: ]?/i, "").trim();
    const ownerToken = String(body.token || url.searchParams.get("token") || tokenFromHeader || "").trim();
    const result = await handleLegacySignaling({
      linkID: body.linkID || body.linkId || url.searchParams.get("linkID") || url.searchParams.get("linkId") || "",
      ID: body.ID || body.tunnelId || body.tunnelID || url.searchParams.get("ID") || url.searchParams.get("tunnelId") || "",
      kind: body.kind || url.searchParams.get("kind") || "",
      payload: body.payload || url.searchParams.get("payload") || "",
      port: Number(body.port || url.searchParams.get("port") || 0) || 0,
      service: body.service || url.searchParams.get("service") || "",
      senderId: body.senderId || url.searchParams.get("senderId") || "",
      ownerToken,
      linkIds: Array.isArray(body.linkIds) ? body.linkIds : [],
    });
    return jsonResponse(result.body, result.status, { ...cors, "Cache-Control": "no-store" });
  }

  return null;
}
