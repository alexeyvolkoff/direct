/**
 * Self-Hosted Node.js 22+ entrypoint for Direct Gateway v2.
 * Serves HTTP API, WebSocket signaling (/ws/signaling), and SPA static files (web/dist)
 * on a single port (default 8080 behind Caddy/Nginx TLS on 443).
 */

import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { WebSocketServer } from "ws";
import { hashClientIp } from "./core/crypto.js";
import { handleApiRequest } from "./core/http-router.js";
import { MAX_WS_FRAME_BYTES } from "./core/protocol.js";
import { SignalingHub } from "./hub.js";
import { createStaticHandler } from "./static.js";

function extractClientIp(req, trustProxy) {
  if (trustProxy) {
    const xff = req.headers["x-forwarded-for"];
    if (typeof xff === "string" && xff.trim()) return xff.split(",")[0].trim();
    const realIp = req.headers["x-real-ip"];
    if (typeof realIp === "string" && realIp.trim()) return realIp.trim();
  }
  return req.socket?.remoteAddress || "";
}

async function nodeReqToWebRequest(req, originFallback) {
  const host = req.headers.host || originFallback;
  const proto = req.headers["x-forwarded-proto"] === "https" ? "https" : "http";
  const url = `${proto}://${host}${req.url || "/"}`;

  const headers = new Headers();
  for (const [k, v] of Object.entries(req.headers)) {
    if (v === undefined) continue;
    if (Array.isArray(v)) {
      for (const item of v) headers.append(k, item);
    } else {
      headers.set(k, v);
    }
  }

  let body;
  if (req.method !== "GET" && req.method !== "HEAD") {
    const chunks = [];
    let total = 0;
    for await (const chunk of req) {
      total += chunk.length;
      if (total > 256 * 1024) {
        throw new Error("Request body too large");
      }
      chunks.push(chunk);
    }
    body = Buffer.concat(chunks);
  }

  return new Request(url, {
    method: req.method,
    headers,
    body,
  });
}

async function writeWebResponse(webResp, res) {
  const headersObj = {};
  webResp.headers.forEach((v, k) => {
    headersObj[k] = v;
  });
  res.writeHead(webResp.status, headersObj);
  if (webResp.body) {
    const buf = Buffer.from(await webResp.arrayBuffer());
    res.end(buf);
  } else {
    res.end();
  }
}

export function createNodeGateway(options = {}) {
  const config = { ...process.env, ...(options.config || {}) };
  const trustProxy = String(config.TRUST_PROXY ?? "true").toLowerCase() !== "false";
  const staticDir =
    options.staticDir !== undefined
      ? options.staticDir
      : config.STATIC_DIR || path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../web/dist");

  const hub = new SignalingHub({
    gatewayId: config.GATEWAY_ID || "direct-selfhosted",
    authTimeoutMs: options.authTimeoutMs,
    keyPinsFile: options.keyPinsFile ?? config.KEY_PINS_FILE ?? "",
  });

  const serveStatic = createStaticHandler(staticDir);

  const server = http.createServer(async (req, res) => {
    try {
      const clientIp = extractClientIp(req, trustProxy);
      const webReq = await nodeReqToWebRequest(req, "localhost");
      const apiResp = await handleApiRequest(webReq, {
        runtime: "node",
        config,
        clientIp,
        fetchImpl: options.fetchImpl,
        getNearbyDevices: (ipHash) => hub.getNearbyDevices(ipHash),
        getOnlineDevicesForIds: (linkIds) => hub.getOnlineDevicesForIds(linkIds),
        getAiNodeStatus: (linkId) => hub.getPeerStatus(linkId),
        registerLegacyDevice: (opts) => hub.registerLegacyDevice(opts),
        handleLegacySignaling: (opts) => hub.handleLegacySignaling(opts),
      });

      if (apiResp) {
        await writeWebResponse(apiResp, res);
        return;
      }

      const url = new URL(webReq.url);
      serveStatic(req, res, url.pathname);
    } catch (err) {
      if (!res.headersSent) {
        res.writeHead(500, { "Content-Type": "application/json; charset=utf-8" });
        res.end(JSON.stringify({ error: "internal_error", message: err?.message || "Internal error" }));
      }
    }
  });

  const wss = new WebSocketServer({
    noServer: true,
    maxPayload: MAX_WS_FRAME_BYTES,
  });

  server.on("upgrade", async (req, socket, head) => {
    try {
      const url = new URL(req.url || "/", `http://${req.headers.host || "localhost"}`);
      if (url.pathname !== "/ws/signaling") {
        socket.write("HTTP/1.1 404 Not Found\r\n\r\n");
        socket.destroy();
        return;
      }

      const requestedLinkId = url.searchParams.get("linkId") || "";
      const clientIp = extractClientIp(req, trustProxy);
      const ipHash = await hashClientIp(clientIp);

      wss.handleUpgrade(req, socket, head, (ws) => {
        hub.handleConnection(ws, { requestedLinkId, ipHash });
      });
    } catch {
      socket.destroy();
    }
  });

  return {
    server,
    wss,
    hub,
    async listen(port = Number(config.PORT || 8080), host = config.HOST || "0.0.0.0") {
      await new Promise((resolve, reject) => {
        server.once("error", reject);
        server.listen(port, host, () => {
          server.removeListener("error", reject);
          resolve();
        });
      });
      return server.address();
    },
    async close() {
      hub.closeAll();
      await new Promise((resolve) => wss.close(resolve));
      await new Promise((resolve) => server.close(resolve));
    },
  };
}

// Direct CLI entrypoint
const isMain = process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url);
if (isMain) {
  const gw = createNodeGateway();
  const port = Number(process.env.PORT || 8080);
  const host = process.env.HOST || "0.0.0.0";
  gw.listen(port, host).then((addr) => {
    const bound = typeof addr === "object" && addr ? `${addr.address}:${addr.port}` : `${host}:${port}`;
    console.log(`[Direct Gateway v2] Self-hosted server listening on http://${bound}`);
  });

  const shutdown = async () => {
    console.log("[Direct Gateway v2] Shutting down...");
    await gw.close();
    process.exit(0);
  };
  process.on("SIGTERM", shutdown);
  process.on("SIGINT", shutdown);
}
