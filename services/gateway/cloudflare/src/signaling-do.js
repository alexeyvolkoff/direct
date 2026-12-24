/**
 * DirectSignalingHub — Cloudflare Durable Object (WebSocket Hibernation + SQLite).
 *
 * Implements the full Direct Gateway v2 protocol (services/gateway/PROTOCOL.md)
 * while hibernating idle peers at zero CPU cost:
 *   - Edge auto-response for 25s `"ping"` -> `"pong"` heartbeats (never wakes the DO)
 *   - Durable Object SQLite tables for:
 *       1. `key_pins`      — anti-hijack linkId -> pubKeyHash pinning
 *       2. `public_shares` — edge OpenGraph /shared/:token metadata & cover thumbnail
 *       3. `did_vault`     — E2EE client-encrypted DID graph / device vault blobs
 */

import {
  hashClientIp,
  randomHex,
  randomNonce,
  verifyChallengeSignature,
} from "../../core/crypto.js";
import { corsHeaders, handleApiRequest, jsonResponse } from "../../core/http-router.js";
import {
  decodeCoverData,
  injectShareOgIntoHtml,
  isValidShareToken,
} from "../../core/og-share.js";
import {
  ALLOWED_ROLES,
  CLOSE_CODES,
  HEARTBEAT_INTERVAL_MS,
  MAX_PRESENCE_QUERY,
  MAX_ROOMS_PER_PEER,
  MAX_WS_FRAME_BYTES,
  RELAY_MESSAGE_TYPES,
  buildErrorFrame,
  buildNearbyDeviceEntry,
  isEphemeralLinkId,
  isValidLinkId,
  isValidRoomId,
  sanitizeMeta,
} from "../../core/protocol.js";

const MAX_COVER_B64_CHARS = 350_000; // ~256 KiB decoded thumbnail cap
const MAX_VAULT_CIPHERTEXT_CHARS = 512_000;
const SAFE_VAULT_KEY_RE = /^[A-Za-z0-9._:-]{4,128}$/;

function safeSend(ws, data) {
  try {
    ws.send(data);
    return true;
  } catch {
    return false;
  }
}

function safeClose(ws, code, reason) {
  try {
    ws.close(code, reason);
  } catch {}
}

function readAttachment(ws) {
  try {
    return ws.deserializeAttachment?.() || null;
  } catch {
    return null;
  }
}

function writeAttachment(ws, state) {
  try {
    ws.serializeAttachment?.(state);
  } catch {}
}

export class DirectSignalingHub {
  constructor(ctx, env = {}) {
    this.ctx = ctx;
    this.env = env;
    this._sqlReady = false;

    // Hibernation-friendly zero-CPU auto-response for 4-byte "ping" keepalives
    if (
      typeof this.ctx?.setWebSocketAutoResponse === "function" &&
      typeof globalThis.WebSocketRequestResponsePair === "function"
    ) {
      this.ctx.setWebSocketAutoResponse(
        new globalThis.WebSocketRequestResponsePair("ping", "pong")
      );
    }

    this._initSql();
  }

  _sql() {
    return this.ctx?.storage?.sql || null;
  }

  _initSql() {
    if (this._sqlReady) return;
    const sql = this._sql();
    if (!sql) return;
    sql.exec(`
      CREATE TABLE IF NOT EXISTS key_pins (
        link_id TEXT PRIMARY KEY,
        pub_key_hash TEXT NOT NULL,
        alg TEXT NOT NULL,
        pub_key TEXT NOT NULL,
        updated_at INTEGER NOT NULL
      );
      CREATE TABLE IF NOT EXISTS public_shares (
        token TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        description TEXT NOT NULL,
        cover_data TEXT NOT NULL,
        mime_type TEXT NOT NULL,
        link_id TEXT NOT NULL,
        owner_pub_hash TEXT NOT NULL,
        updated_at INTEGER NOT NULL
      );
      CREATE TABLE IF NOT EXISTS did_vault (
        vault_key TEXT PRIMARY KEY,
        ciphertext TEXT NOT NULL,
        owner_pub_hash TEXT NOT NULL,
        updated_at INTEGER NOT NULL
      );
    `);
    this._sqlReady = true;
  }

  _getKeyPin(linkId) {
    const sql = this._sql();
    if (!sql) return null;
    const rows = sql.exec("SELECT pub_key_hash FROM key_pins WHERE link_id = ?", linkId).toArray();
    return rows.length ? rows[0].pub_key_hash : null;
  }

  _setKeyPin(linkId, pubKeyHash, alg, pubKey) {
    const sql = this._sql();
    if (!sql) return;
    sql.exec(
      `INSERT INTO key_pins (link_id, pub_key_hash, alg, pub_key, updated_at)
       VALUES (?, ?, ?, ?, ?)
       ON CONFLICT(link_id) DO UPDATE SET updated_at = excluded.updated_at`,
      linkId,
      pubKeyHash,
      alg,
      pubKey,
      Date.now()
    );
  }

  _getShare(token) {
    const sql = this._sql();
    if (!sql) return null;
    const rows = sql
      .exec(
        "SELECT token, title, description, cover_data, mime_type, link_id, owner_pub_hash, updated_at FROM public_shares WHERE token = ?",
        token
      )
      .toArray();
    if (!rows.length) return null;
    const r = rows[0];
    return {
      token: r.token,
      title: r.title,
      description: r.description,
      coverData: r.cover_data,
      mimeType: r.mime_type,
      linkId: r.link_id,
      ownerPubHash: r.owner_pub_hash,
      updatedAt: r.updated_at,
    };
  }

  _upsertShare({ token, title, description, coverData, mimeType, linkId, ownerPubHash }) {
    const sql = this._sql();
    if (!sql) return;
    sql.exec(
      `INSERT INTO public_shares (token, title, description, cover_data, mime_type, link_id, owner_pub_hash, updated_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?)
       ON CONFLICT(token) DO UPDATE SET
         title = excluded.title,
         description = excluded.description,
         cover_data = excluded.cover_data,
         mime_type = excluded.mime_type,
         link_id = excluded.link_id,
         updated_at = excluded.updated_at`,
      token,
      title,
      description,
      coverData,
      mimeType,
      linkId,
      ownerPubHash,
      Date.now()
    );
  }

  _deleteShare(token) {
    const sql = this._sql();
    if (!sql) return;
    sql.exec("DELETE FROM public_shares WHERE token = ?", token);
  }

  _getVaultBlob(vaultKey) {
    const sql = this._sql();
    if (!sql) return null;
    const rows = sql
      .exec("SELECT vault_key, ciphertext, owner_pub_hash, updated_at FROM did_vault WHERE vault_key = ?", vaultKey)
      .toArray();
    if (!rows.length) return null;
    const r = rows[0];
    return {
      key: r.vault_key,
      ciphertext: r.ciphertext,
      ownerPubHash: r.owner_pub_hash,
      updatedAt: r.updated_at,
    };
  }

  _putVaultBlob(vaultKey, ciphertext, ownerPubHash) {
    const sql = this._sql();
    if (!sql) return;
    sql.exec(
      `INSERT INTO did_vault (vault_key, ciphertext, owner_pub_hash, updated_at)
       VALUES (?, ?, ?, ?)
       ON CONFLICT(vault_key) DO UPDATE SET
         ciphertext = excluded.ciphertext,
         updated_at = excluded.updated_at`,
      vaultKey,
      ciphertext,
      ownerPubHash,
      Date.now()
    );
  }

  _allSockets() {
    return typeof this.ctx?.getWebSockets === "function" ? this.ctx.getWebSockets() : [];
  }

  _findRegisteredPeer(linkId) {
    for (const ws of this._allSockets()) {
      const att = readAttachment(ws);
      if (att && att.registered && att.linkId === linkId) {
        return { ws, state: att };
      }
    }
    return null;
  }

  _getNearbyDevices(ipHash) {
    if (!ipHash) return [];
    const out = [];
    for (const ws of this._allSockets()) {
      const att = readAttachment(ws);
      if (att && att.registered && att.discoverable && att.role === "node" && att.ipHash === ipHash) {
        out.push(buildNearbyDeviceEntry(att));
      }
    }
    return out;
  }

  _getOnlineDevicesForIds(linkIds = []) {
    const wanted = new Set(
      (Array.isArray(linkIds) ? linkIds : [])
        .slice(0, MAX_PRESENCE_QUERY)
        .map((s) => String(s || "").trim())
        .filter(isValidLinkId)
    );
    if (!wanted.size) return [];
    const out = [];
    for (const ws of this._allSockets()) {
      const att = readAttachment(ws);
      if (att && att.registered && wanted.has(att.linkId)) {
        out.push({
          linkId: att.linkId,
          linkID: att.linkId,
          id: att.linkId,
          online: true,
          role: att.role,
          name: att.meta?.name || att.linkId,
          meta: att.meta || {},
        });
      }
    }
    return out;
  }

  _getAiNodeStatus(linkId) {
    const found = this._findRegisteredPeer(linkId);
    return found ? { online: true, meta: found.state.meta || {} } : { online: false };
  }

  _getRoomPeers(room, excludeLinkId = "") {
    const peers = [];
    for (const ws of this._allSockets()) {
      const att = readAttachment(ws);
      if (!att || !att.registered || att.linkId === excludeLinkId) continue;
      if (Array.isArray(att.rooms) && att.rooms.includes(room)) {
        peers.push({
          linkId: att.linkId,
          role: att.role,
          meta: att.meta || {},
          joinedAt: att.joinedAt || att.connectedAt || Date.now(),
        });
      }
    }
    return peers;
  }

  _broadcastToRoom(room, frameObj, excludeWs = null) {
    const raw = JSON.stringify(frameObj);
    for (const ws of this._allSockets()) {
      if (ws === excludeWs) continue;
      const att = readAttachment(ws);
      if (att && att.registered && Array.isArray(att.rooms) && att.rooms.includes(room)) {
        safeSend(ws, raw);
      }
    }
  }

  async fetch(request) {
    this._initSql();
    const url = new URL(request.url);
    const path = url.pathname;
    const method = request.method.toUpperCase();
    const reqOrigin = request.headers.get("Origin") || "";
    const cors = corsHeaders(this.env, reqOrigin);
    const clientIp =
      request.headers.get("CF-Connecting-IP") ||
      request.headers.get("X-Forwarded-For") ||
      request.headers.get("X-Real-IP") ||
      "";

    // 1. WebSocket Signaling Upgrade (/ws/signaling)
    if (path === "/ws/signaling" && (request.headers.get("Upgrade") || "").toLowerCase() === "websocket") {
      return this._handleWebSocketUpgrade(request, url, clientIp);
    }

    // 2. Edge OpenGraph public share endpoints (/shared/:token & /api/share-meta)
    if (path.startsWith("/shared/")) {
      return this._handleSharedRoute(request, url, cors);
    }
    if (path === "/api/share-meta" && (method === "POST" || method === "DELETE" || method === "OPTIONS")) {
      if (method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
      return this._handleShareMetaApi(request, method, cors);
    }

    // 3. E2EE DID Vault over DO SQLite (/api/vault/:key)
    if (path.startsWith("/api/vault/")) {
      if (method === "OPTIONS") return new Response(null, { status: 204, headers: cors });
      return this._handleVaultApi(request, url, method, cors);
    }

    // 4. Standard Direct Gateway v2 HTTP API (/health, /.well-known/direct-gateway.json, /api/ice-config, /api/devices/nearby, ...)
    const apiRes = await handleApiRequest(request, {
      runtime: "cloudflare-do",
      config: this.env,
      clientIp,
      getNearbyDevices: (ipHash) => this._getNearbyDevices(ipHash),
      getOnlineDevicesForIds: (ids) => this._getOnlineDevicesForIds(ids),
      getAiNodeStatus: (id) => this._getAiNodeStatus(id),
      fetchImpl: this.env.__fetchImpl || globalThis.fetch,
    });
    if (apiRes) return apiRes;

    return jsonResponse({ error: "not_found" }, 404, cors);
  }

  async _handleWebSocketUpgrade(request, url, clientIp) {
    const requestedLinkId = (url.searchParams.get("linkId") || "").trim();
    if (requestedLinkId && !isValidLinkId(requestedLinkId)) {
      return jsonResponse({ error: "invalid_link_id" }, 400);
    }
    const linkId = requestedLinkId || `eph_${randomHex(8)}`;
    const ipHash = await hashClientIp(clientIp);
    const nonce = randomNonce(32);
    const challengeTs = Date.now();

    const PairCtor = this.env.__WebSocketPair || globalThis.WebSocketPair;
    const pair = new PairCtor();
    const [client, server] = Object.values(pair);

    this.ctx.acceptWebSocket(server);
    writeAttachment(server, {
      linkId,
      nonce,
      challengeTs,
      registered: false,
      role: "client",
      discoverable: false,
      pubKeyHash: "",
      ipHash,
      meta: {},
      rooms: [],
      connectedAt: challengeTs,
      joinedAt: 0,
      seenAt: challengeTs,
    });

    safeSend(
      server,
      JSON.stringify({
        type: "challenge",
        nonce,
        ts: challengeTs,
        linkId,
        gatewayId: String(this.env.GATEWAY_ID || url.hostname || "direct-cf-gateway"),
      })
    );

    const RespCtor = this.env.__Response || globalThis.Response;
    return new RespCtor(null, { status: 101, webSocket: client });
  }

  async webSocketMessage(ws, rawMessage) {
    this._initSql();
    const text =
      typeof rawMessage === "string"
        ? rawMessage
        : new TextDecoder().decode(
            rawMessage instanceof ArrayBuffer ? new Uint8Array(rawMessage) : rawMessage
          );

    if (text.length > MAX_WS_FRAME_BYTES) {
      safeSend(ws, buildErrorFrame("frame_too_large", "WebSocket frame exceeds 64 KiB limit"));
      safeClose(ws, CLOSE_CODES.RATE_OR_SIZE, "frame_too_large");
      return;
    }

    if (text === "ping") {
      safeSend(ws, "pong");
      return;
    }

    let msg;
    try {
      msg = JSON.parse(text);
    } catch {
      safeSend(ws, buildErrorFrame("invalid_json", "Expected JSON object"));
      return;
    }
    if (!msg || typeof msg !== "object" || Array.isArray(msg)) {
      safeSend(ws, buildErrorFrame("invalid_frame", "Expected JSON object"));
      return;
    }

    if (msg.type === "ping") {
      safeSend(ws, JSON.stringify({ type: "pong", t: msg.t ?? Date.now() }));
      return;
    }

    const att = readAttachment(ws);
    if (!att) {
      safeClose(ws, CLOSE_CODES.AUTH_INVALID, "missing_state");
      return;
    }

    // Registration handshake
    if (!att.registered) {
      if (msg.type !== "register") {
        safeSend(ws, buildErrorFrame("not_registered", "Must register before sending signaling frames"));
        return;
      }
      await this._handleRegister(ws, att, msg);
      return;
    }

    att.seenAt = Date.now();
    const type = String(msg.type || "");

    // Signaling relay (open, offer, answer, candidate, done, close)
    if (RELAY_MESSAGE_TYPES.has(type)) {
      const to = String(msg.to || "").trim();
      const tunnelId = String(msg.tunnelId || "").trim();
      if (!isValidLinkId(to) || !tunnelId || tunnelId.length > 96) {
        safeSend(ws, buildErrorFrame("invalid_relay", "Valid `to` and `tunnelId` required"));
        return;
      }
      const target = this._findRegisteredPeer(to);
      if (!target) {
        safeSend(ws, JSON.stringify({ type: "peer_offline", to, tunnelId }));
        return;
      }
      safeSend(
        target.ws,
        JSON.stringify({
          type,
          from: att.linkId,
          fromPubKeyHash: att.pubKeyHash,
          to,
          tunnelId,
          ts: Date.now(),
          payload: msg.payload ?? null,
        })
      );
      return;
    }

    // Rooms
    if (type === "join") {
      const room = String(msg.room || "").trim();
      if (!isValidRoomId(room)) {
        safeSend(ws, buildErrorFrame("invalid_room", "Invalid room ID"));
        return;
      }
      const rooms = Array.isArray(att.rooms) ? [...att.rooms] : [];
      if (!rooms.includes(room)) {
        if (rooms.length >= MAX_ROOMS_PER_PEER) {
          safeSend(ws, buildErrorFrame("room_limit", "Too many joined rooms"));
          return;
        }
        rooms.push(room);
        att.rooms = rooms;
        if (msg.meta && typeof msg.meta === "object") {
          att.meta = { ...att.meta, ...sanitizeMeta(msg.meta) };
        }
        writeAttachment(ws, att);
        this._broadcastToRoom(
          room,
          {
            type: "peer_joined",
            room,
            peer: {
              linkId: att.linkId,
              role: att.role,
              meta: att.meta || {},
              joinedAt: att.joinedAt || Date.now(),
            },
          },
          ws
        );
      }
      safeSend(
        ws,
        JSON.stringify({
          type: "room_peers",
          room,
          peers: this._getRoomPeers(room, att.linkId),
        })
      );
      return;
    }

    if (type === "leave") {
      const room = String(msg.room || "").trim();
      const rooms = Array.isArray(att.rooms) ? att.rooms : [];
      if (rooms.includes(room)) {
        att.rooms = rooms.filter((r) => r !== room);
        writeAttachment(ws, att);
        this._broadcastToRoom(room, { type: "peer_left", room, linkId: att.linkId }, ws);
      }
      return;
    }

    if (type === "query_presence") {
      const ids = Array.isArray(msg.linkIds) ? msg.linkIds.slice(0, MAX_PRESENCE_QUERY) : [];
      const statuses = {};
      for (const rawId of ids) {
        const id = String(rawId || "").trim();
        if (!isValidLinkId(id)) continue;
        const found = this._findRegisteredPeer(id);
        statuses[id] = found
          ? { online: true, role: found.state.role, meta: found.state.meta || {} }
          : { online: false };
      }
      safeSend(ws, JSON.stringify({ type: "presence", statuses }));
      return;
    }

    safeSend(ws, buildErrorFrame("unknown_type", `Unsupported message type: ${type}`));
  }

  async _handleRegister(ws, att, msg) {
    const claimedId = String(msg.linkId || "").trim();
    if (claimedId !== att.linkId) {
      safeSend(ws, buildErrorFrame("link_id_mismatch", "register.linkId must match challenge.linkId"));
      safeClose(ws, CLOSE_CODES.AUTH_INVALID, "link_id_mismatch");
      return;
    }

    const alg = String(msg.alg || "").toLowerCase();
    const pubKey = String(msg.pubKey || "");
    const sig = String(msg.sig || "");
    const role = ALLOWED_ROLES.has(msg.role) ? msg.role : "client";

    const verified = await verifyChallengeSignature({
      alg,
      pubKey,
      sig,
      nonce: att.nonce,
      linkId: att.linkId,
      ts: att.challengeTs,
    });
    if (!verified.valid) {
      safeSend(ws, buildErrorFrame("auth_failed", verified.reason || "Invalid signature"));
      safeClose(ws, CLOSE_CODES.AUTH_INVALID, "auth_failed");
      return;
    }

    // Durable anti-hijack key pinning in DO SQLite
    if (!isEphemeralLinkId(att.linkId)) {
      const existingPin = this._getKeyPin(att.linkId);
      if (existingPin && existingPin !== verified.pubKeyHash) {
        safeSend(
          ws,
          buildErrorFrame("link_id_bound", "linkId is already pinned to a different public key")
        );
        safeClose(ws, CLOSE_CODES.LINK_ID_BOUND, "link_id_bound");
        return;
      }
      this._setKeyPin(att.linkId, verified.pubKeyHash, alg, verified.normalizedPubKey);
    }

    // Replace any older socket for the same verified linkId
    for (const other of this._allSockets()) {
      if (other === ws) continue;
      const otherAtt = readAttachment(other);
      if (otherAtt && otherAtt.registered && otherAtt.linkId === att.linkId) {
        otherAtt.registered = false;
        writeAttachment(other, otherAtt);
        safeClose(other, CLOSE_CODES.REPLACED, "replaced");
      }
    }

    const now = Date.now();
    att.registered = true;
    att.pubKeyHash = verified.pubKeyHash;
    att.alg = alg;
    att.role = role;
    att.discoverable = Boolean(msg.discoverable) && role === "node";
    att.meta = sanitizeMeta(msg.meta);
    att.joinedAt = now;
    att.seenAt = now;
    writeAttachment(ws, att);

    safeSend(
      ws,
      JSON.stringify({
        type: "registered",
        linkId: att.linkId,
        pubKeyHash: verified.pubKeyHash,
        gatewayId: String(this.env.GATEWAY_ID || "direct-cf-gateway"),
        heartbeatMs: HEARTBEAT_INTERVAL_MS,
      })
    );
  }

  webSocketClose(ws) {
    this._cleanupSocket(ws);
  }

  webSocketError(ws) {
    this._cleanupSocket(ws);
  }

  _cleanupSocket(ws) {
    const att = readAttachment(ws);
    if (!att || !att.registered) return;
    const rooms = Array.isArray(att.rooms) ? att.rooms : [];
    att.registered = false;
    att.rooms = [];
    writeAttachment(ws, att);
    for (const room of rooms) {
      this._broadcastToRoom(room, { type: "peer_left", room, linkId: att.linkId }, ws);
    }
  }

  async _handleSharedRoute(request, url, cors) {
    const token = decodeURIComponent(url.pathname.slice("/shared/".length).split("/")[0] || "").trim();
    if (!isValidShareToken(token)) {
      return jsonResponse({ error: "invalid_share_token" }, 400, cors);
    }
    const share = this._getShare(token);

    if (url.searchParams.has("preview") || url.searchParams.has("cover")) {
      if (!share || !share.coverData) {
        return new Response("Not Found", { status: 404 });
      }
      const decoded = decodeCoverData(share.coverData, share.mimeType);
      if (!decoded) return new Response("Not Found", { status: 404 });
      return new Response(decoded.bytes, {
        status: 200,
        headers: {
          "Content-Type": decoded.mimeType,
          "Cache-Control": "public, max-age=300",
          ...cors,
        },
      });
    }

    // If caller explicitly asks for JSON metadata (SPA hydration), return JSON
    if (url.searchParams.get("format") === "json") {
      if (!share) return jsonResponse({ error: "not_found" }, 404, cors);
      return jsonResponse(
        {
          token: share.token,
          title: share.title,
          description: share.description,
          hasCover: Boolean(share.coverData),
          mimeType: share.mimeType,
          linkId: share.linkId,
          updatedAt: share.updatedAt,
        },
        200,
        { ...cors, "Cache-Control": "no-cache" }
      );
    }

    // Render OpenGraph-enriched HTML (using SPA index.html from ASSETS when mounted)
    let baseHtml = "";
    if (this.env.ASSETS && typeof this.env.ASSETS.fetch === "function") {
      try {
        const idxResp = await this.env.ASSETS.fetch(new Request(new URL("/index.html", url.origin)));
        if (idxResp.ok) baseHtml = await idxResp.text();
      } catch {}
    }
    const html = injectShareOgIntoHtml(baseHtml, share, url.toString());
    return new Response(html, {
      status: 200,
      headers: {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "no-cache",
      },
    });
  }

  async _handleShareMetaApi(request, method, cors) {
    let body = {};
    try {
      body = JSON.parse((await request.text()) || "{}");
    } catch {
      return jsonResponse({ error: "invalid_json" }, 400, cors);
    }

    const token = String(body.token || "").trim();
    if (!isValidShareToken(token)) {
      return jsonResponse({ error: "invalid_share_token" }, 400, cors);
    }

    // Require cryptographic proof of peer identity (Ed25519 or ES256 signature over share token + ts)
    const alg = String(body.alg || "").toLowerCase();
    const pubKey = String(body.pubKey || "");
    const sig = String(body.sig || "");
    const ts = Number(body.ts || 0);
    if (!Number.isFinite(ts) || Math.abs(Date.now() - ts) > 5 * 60_000) {
      return jsonResponse({ error: "stale_timestamp" }, 401, cors);
    }
    const verified = await verifyChallengeSignature({
      alg,
      pubKey,
      sig,
      nonce: `share:${token}`,
      linkId: String(body.linkId || token),
      ts,
    });
    if (!verified.valid) {
      return jsonResponse({ error: "unauthorized", reason: verified.reason }, 401, cors);
    }

    const existing = this._getShare(token);
    if (existing && existing.ownerPubHash && existing.ownerPubHash !== verified.pubKeyHash) {
      return jsonResponse({ error: "forbidden" }, 403, cors);
    }

    if (method === "DELETE") {
      this._deleteShare(token);
      return jsonResponse({ ok: true, deleted: token }, 200, cors);
    }

    const coverData = String(body.coverData || "");
    if (coverData.length > MAX_COVER_B64_CHARS) {
      return jsonResponse({ error: "cover_too_large" }, 413, cors);
    }

    this._upsertShare({
      token,
      title: String(body.title || "Shared via Direct").slice(0, 160),
      description: String(body.description || "").slice(0, 320),
      coverData,
      mimeType: String(body.mimeType || "image/jpeg").slice(0, 64),
      linkId: String(body.linkId || "").slice(0, 64),
      ownerPubHash: verified.pubKeyHash,
    });
    return jsonResponse({ ok: true, token }, 200, cors);
  }

  async _handleVaultApi(request, url, method, cors) {
    const vaultKey = decodeURIComponent(url.pathname.slice("/api/vault/".length)).trim();
    if (!SAFE_VAULT_KEY_RE.test(vaultKey)) {
      return jsonResponse({ error: "invalid_vault_key" }, 400, cors);
    }

    if (method === "GET") {
      const blob = this._getVaultBlob(vaultKey);
      if (!blob) return jsonResponse({ error: "not_found" }, 404, cors);
      return jsonResponse(
        { ok: true, key: blob.key, ciphertext: blob.ciphertext, updatedAt: blob.updatedAt },
        200,
        { ...cors, "Cache-Control": "no-store" }
      );
    }

    if (method === "PUT" || method === "POST") {
      let body = {};
      try {
        body = JSON.parse((await request.text()) || "{}");
      } catch {
        return jsonResponse({ error: "invalid_json" }, 400, cors);
      }
      const ciphertext = String(body.ciphertext || "");
      if (!ciphertext || ciphertext.length > MAX_VAULT_CIPHERTEXT_CHARS) {
        return jsonResponse({ error: "invalid_ciphertext" }, 400, cors);
      }
      const ts = Number(body.ts || 0);
      if (!Number.isFinite(ts) || Math.abs(Date.now() - ts) > 5 * 60_000) {
        return jsonResponse({ error: "stale_timestamp" }, 401, cors);
      }
      const verified = await verifyChallengeSignature({
        alg: String(body.alg || "").toLowerCase(),
        pubKey: String(body.pubKey || ""),
        sig: String(body.sig || ""),
        nonce: `vault:${vaultKey}`,
        linkId: vaultKey,
        ts,
      });
      if (!verified.valid) {
        return jsonResponse({ error: "unauthorized", reason: verified.reason }, 401, cors);
      }
      const existing = this._getVaultBlob(vaultKey);
      if (existing && existing.ownerPubHash && existing.ownerPubHash !== verified.pubKeyHash) {
        return jsonResponse({ error: "forbidden" }, 403, cors);
      }
      this._putVaultBlob(vaultKey, ciphertext, verified.pubKeyHash);
      return jsonResponse({ ok: true, key: vaultKey, updatedAt: Date.now() }, 200, cors);
    }

    return jsonResponse({ error: "method_not_allowed" }, 405, cors);
  }
}
