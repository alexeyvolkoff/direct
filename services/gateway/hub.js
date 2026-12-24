/**
 * Self-hosted SignalingHub & RoomIndex for Direct Gateway v2 (Node.js 22+).
 */

import fs from "node:fs";
import path from "node:path";
import {
  randomHex,
  randomNonce,
  verifyChallengeSignature,
} from "./core/crypto.js";
import {
  ALLOWED_ROLES,
  AUTH_TIMEOUT_MS,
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
} from "./core/protocol.js";

export class SignalingHub {
  constructor(options = {}) {
    this.gatewayId = String(options.gatewayId || "direct-selfhosted");
    this.authTimeoutMs = Number(options.authTimeoutMs || AUTH_TIMEOUT_MS);
    this.keyPinsFile = options.keyPinsFile ? String(options.keyPinsFile) : "";

    /** @type {Map<string, { ws: any, state: any }>} */
    this.peers = new Map();
    /** @type {Map<string, Map<string, any>>} */
    this.rooms = new Map();
    /** @type {Map<string, string>} linkId -> pubKeyHash */
    this.keyPins = new Map();

    /**
     * Legacy HTTP signaling compatibility state (for published Capacitor mobile apps):
     * - legacyDevices: linkId -> { ownerToken, lastSeen, inbox: Array<{kind,payload,tunnelID,ID,from}> }
     * - legacyTunnels: tunnelId -> { initiatorId, targetId, ownerToken, lastSeen, inbox: Array<...> }
     */
    this.legacyDevices = new Map();
    this.legacyTunnels = new Map();

    this._sweepTimer = setInterval(() => this._sweepLegacyState(), 60_000);
    this._sweepTimer.unref?.();

    this._loadKeyPins();
  }

  _sweepLegacyState() {
    const now = Date.now();
    for (const [id, dev] of this.legacyDevices.entries()) {
      if (now - dev.lastSeen > 10 * 60_000) {
        this.legacyDevices.delete(id);
      }
    }
    for (const [tid, tun] of this.legacyTunnels.entries()) {
      if (now - tun.lastSeen > 5 * 60_000) {
        this.legacyTunnels.delete(tid);
      }
    }
  }

  registerLegacyDevice({ linkId, ownerToken = "" }) {
    if (!isValidLinkId(linkId)) {
      return { status: 400, body: { status: "error", error: "Invalid linkId" } };
    }
    const now = Date.now();
    const existing = this.legacyDevices.get(linkId);
    if (
      existing &&
      now - existing.lastSeen <= 10 * 60_000 &&
      existing.ownerToken &&
      ownerToken &&
      existing.ownerToken !== ownerToken
    ) {
      return { status: 403, body: { status: "error", error: "Device owned by another session" } };
    }
    if (existing) {
      existing.lastSeen = now;
      if (ownerToken) existing.ownerToken = ownerToken;
    } else {
      this.legacyDevices.set(linkId, { ownerToken, lastSeen: now, inbox: [] });
    }
    return { status: 200, body: { status: "ok", linkId } };
  }

  _enqueueLegacySignal(inbox, sig) {
    if (inbox.length >= 256) inbox.shift();
    inbox.push(sig);
  }

  _encodeLegacyPayloadFromV2(type, payload) {
    let text = "";
    if (typeof payload === "string") {
      text = payload;
    } else if (payload && typeof payload === "object") {
      if ((type === "offer" || type === "answer") && typeof payload.sdp === "string") {
        text = payload.sdp;
      } else if (type === "candidate" && typeof payload.candidate === "string") {
        text = payload.candidate;
      } else if (typeof payload.raw === "string") {
        text = payload.raw;
      } else {
        text = JSON.stringify(payload);
      }
    }
    return Buffer.from(text, "utf8").toString("base64");
  }

  _decodeLegacyPayloadToV2(kind, payloadB64, port, service) {
    let decoded = "";
    if (typeof payloadB64 === "string" && payloadB64.length > 0) {
      try {
        decoded = Buffer.from(payloadB64, "base64").toString("utf8");
      } catch {
        decoded = payloadB64;
      }
    }
    if (kind === "offer" || kind === "answer") {
      return { sdp: decoded, type: kind, ...(port ? { port } : {}), ...(service ? { service } : {}) };
    }
    if (kind === "candidate") {
      return { candidate: decoded };
    }
    if (kind === "open") {
      return { port: port || 0, service: service || "", raw: decoded };
    }
    return decoded ? { raw: decoded } : null;
  }

  getOnlineDevicesForIds(linkIds = []) {
    const out = [];
    const now = Date.now();
    for (const rawId of Array.isArray(linkIds) ? linkIds.slice(0, MAX_PRESENCE_QUERY) : []) {
      const id = String(rawId || "").trim();
      if (!isValidLinkId(id)) continue;
      const wsEntry = this.peers.get(id);
      if (wsEntry) {
        out.push({
          linkId: id,
          linkID: id,
          id,
          online: true,
          role: wsEntry.state.role,
          name: wsEntry.state.meta?.name || id,
          meta: wsEntry.state.meta || {},
        });
        continue;
      }
      const leg = this.legacyDevices.get(id);
      if (leg && now - leg.lastSeen <= 10 * 60_000) {
        out.push({ linkId: id, linkID: id, id, online: true, role: "web", name: id });
      }
    }
    return out;
  }

  handleLegacySignaling({ linkID = "", ID = "", kind = "", payload = "", port = 0, service = "", senderId = "", ownerToken = "", linkIds = [] }) {
    const now = Date.now();
    const targetId = String(linkID || "").trim();
    const tunnelId = String(ID || "").trim();
    const sigKind = String(kind || "").trim().toLowerCase();
    const fromId = String(senderId || "").trim() || `legacy_${ownerToken.slice(0, 12) || "anon"}`;

    if (!sigKind) {
      return { status: 400, body: { status: "error", error: "Missing kind" } };
    }

    if (sigKind === "devices") {
      return { status: 200, body: { status: "ok", devices: this.getOnlineDevicesForIds(linkIds) } };
    }

    // 1. Poll for incoming signals
    if (sigKind === "poll") {
      // Sentinel poll from client-device-server.js
      if (tunnelId === "client-device-poll") {
        const dev = this.legacyDevices.get(targetId);
        if (!dev) {
          return { status: 200, body: { status: "ok", signals: [] } };
        }
        if (dev.ownerToken && ownerToken && dev.ownerToken !== ownerToken) {
          return { status: 403, body: { status: "error", error: "Forbidden" } };
        }
        dev.lastSeen = now;
        const signals = dev.inbox.splice(0, dev.inbox.length);
        return { status: 200, body: { status: "ok", signals } };
      }

      // Tunnel poll from webrtc-drive.js
      const tun = this.legacyTunnels.get(tunnelId);
      if (!tun) {
        return { status: 200, body: { status: "ok", signals: [] } };
      }
      if (tun.ownerToken && ownerToken && tun.ownerToken !== ownerToken) {
        return { status: 403, body: { status: "error", error: "Forbidden" } };
      }
      tun.lastSeen = now;
      const signals = tun.inbox.splice(0, tun.inbox.length);
      return { status: 200, body: { status: "ok", signals } };
    }

    if (!isValidLinkId(targetId)) {
      return { status: 400, body: { status: "error", error: "Invalid linkID" } };
    }

    // Track initiator tunnel for return routing of answer/candidates
    if (tunnelId && (sigKind === "offer" || sigKind === "open")) {
      if (!this.legacyTunnels.has(tunnelId)) {
        this.legacyTunnels.set(tunnelId, {
          initiatorId: fromId,
          targetId,
          ownerToken,
          lastSeen: now,
          inbox: [],
        });
      } else {
        this.legacyTunnels.get(tunnelId).lastSeen = now;
      }
    }

    // Route answer/candidate/done from a legacy answerer back to a legacy initiator tunnel
    const existingTun = tunnelId ? this.legacyTunnels.get(tunnelId) : null;
    if (
      existingTun &&
      (sigKind === "answer" || sigKind === "candidate" || sigKind === "done" || sigKind === "tunnel-closed") &&
      fromId === existingTun.targetId
    ) {
      existingTun.lastSeen = now;
      this._enqueueLegacySignal(existingTun.inbox, {
        kind: sigKind,
        payload: String(payload || ""),
        tunnelID: tunnelId,
        ID: tunnelId,
        from: fromId,
      });
      return { status: 200, body: { status: "ok" } };
    }

    // 2. Deliver to Gateway v2 WebSocket peer if online
    const wsTarget = this.peers.get(targetId);
    if (wsTarget) {
      const v2Type = sigKind === "tunnel-closed" ? "close" : sigKind;
      if (!RELAY_MESSAGE_TYPES.has(v2Type)) {
        return { status: 400, body: { status: "error", error: `Unsupported kind: ${sigKind}` } };
      }
      const envelope = JSON.stringify({
        type: v2Type,
        from: fromId,
        fromPubKeyHash: "legacy-http",
        to: targetId,
        tunnelId,
        ts: now,
        payload: this._decodeLegacyPayloadToV2(v2Type, payload, port, service),
      });
      if (this._safeSend(wsTarget.ws, envelope)) {
        const tun = tunnelId ? this.legacyTunnels.get(tunnelId) : null;
        const signals = tun ? tun.inbox.splice(0, tun.inbox.length) : [];
        return { status: 200, body: { status: "ok", signals } };
      }
    }

    // 3. Deliver to registered legacy HTTP-polling device if online
    const legacyTarget = this.legacyDevices.get(targetId);
    if (legacyTarget && now - legacyTarget.lastSeen <= 10 * 60_000) {
      this._enqueueLegacySignal(legacyTarget.inbox, {
        kind: sigKind,
        payload: String(payload || ""),
        tunnelID: tunnelId,
        ID: tunnelId,
        from: fromId,
      });
      return { status: 200, body: { status: "ok", signals: [] } };
    }

    return { status: 200, body: { status: "error", error: "Target peer offline" } };
  }

  _loadKeyPins() {
    if (!this.keyPinsFile) return;
    try {
      if (fs.existsSync(this.keyPinsFile)) {
        const raw = JSON.parse(fs.readFileSync(this.keyPinsFile, "utf8"));
        if (raw && typeof raw === "object") {
          for (const [k, v] of Object.entries(raw)) {
            if (typeof v === "string") this.keyPins.set(k, v);
          }
        }
      }
    } catch (err) {
      console.warn("[gateway/hub] Failed to load key pins file:", err?.message || err);
    }
  }

  _saveKeyPins() {
    if (!this.keyPinsFile) return;
    try {
      const dir = path.dirname(this.keyPinsFile);
      fs.mkdirSync(dir, { recursive: true });
      const tmp = `${this.keyPinsFile}.tmp`;
      const obj = Object.fromEntries(this.keyPins.entries());
      fs.writeFileSync(tmp, JSON.stringify(obj, null, 2), { mode: 0o600 });
      fs.renameSync(tmp, this.keyPinsFile);
    } catch (err) {
      console.warn("[gateway/hub] Failed to persist key pins file:", err?.message || err);
    }
  }

  _safeSend(ws, data) {
    try {
      if (ws.readyState === 1) {
        ws.send(data);
        return true;
      }
    } catch {}
    return false;
  }

  getPeerStatus(linkId) {
    const entry = this.peers.get(linkId);
    if (!entry) return { online: false };
    return {
      online: true,
      linkId: entry.state.linkId,
      role: entry.state.role,
      meta: entry.state.meta || {},
      pubKeyHash: entry.state.pubKeyHash,
    };
  }

  getNearbyDevices(ipHash) {
    if (!ipHash) return [];
    const members = this.rooms.get(`ip:${ipHash}`);
    if (!members || members.size === 0) return [];
    return Array.from(members.values()).map(buildNearbyDeviceEntry);
  }

  _joinRoomInternal(roomId, peerEntry, broadcast = true) {
    let members = this.rooms.get(roomId);
    if (!members) {
      members = new Map();
      this.rooms.set(roomId, members);
    }

    const others = Array.from(members.keys()).filter((id) => id !== peerEntry.linkId);
    const record = {
      linkId: peerEntry.linkId,
      role: peerEntry.role || "client",
      meta: peerEntry.meta || {},
      joinedAt: peerEntry.joinedAt || Date.now(),
      seenAt: Date.now(),
    };
    members.set(peerEntry.linkId, record);

    if (broadcast && others.length > 0) {
      const payload = JSON.stringify({
        type: "peer_joined",
        room: roomId,
        peer: record,
      });
      for (const otherId of others) {
        const target = this.peers.get(otherId);
        if (target) this._safeSend(target.ws, payload);
      }
    }

    return Array.from(members.values()).filter((m) => m.linkId !== peerEntry.linkId);
  }

  _leaveRoomInternal(roomId, linkId, broadcast = true) {
    const members = this.rooms.get(roomId);
    if (!members || !members.has(linkId)) return;
    members.delete(linkId);
    if (members.size === 0) {
      this.rooms.delete(roomId);
      return;
    }

    if (broadcast) {
      const payload = JSON.stringify({
        type: "peer_left",
        room: roomId,
        linkId,
      });
      for (const otherId of members.keys()) {
        const target = this.peers.get(otherId);
        if (target) this._safeSend(target.ws, payload);
      }
    }
  }

  handleConnection(ws, { requestedLinkId = "", ipHash = "" } = {}) {
    const linkId = requestedLinkId || `eph_${randomHex(8)}`;
    if (!isValidLinkId(linkId)) {
      this._safeSend(ws, buildErrorFrame("invalid_link_id", "Invalid linkId"));
      ws.close(CLOSE_CODES.AUTH_INVALID, "invalid_link_id");
      return;
    }

    const nonce = randomNonce(32);
    const challengeTs = Date.now();
    const state = {
      linkId,
      nonce,
      challengeTs,
      ipHash,
      authenticated: false,
      role: "client",
      pubKeyHash: "",
      meta: {},
      rooms: new Set(),
      nearbyRoom: "",
    };

    const authTimer = setTimeout(() => {
      if (!state.authenticated) {
        this._safeSend(ws, buildErrorFrame("auth_timeout", "Registration timed out"));
        try {
          ws.close(CLOSE_CODES.AUTH_TIMEOUT, "auth_timeout");
        } catch {}
      }
    }, this.authTimeoutMs);
    authTimer.unref?.();

    this._safeSend(
      ws,
      JSON.stringify({
        type: "challenge",
        nonce,
        ts: challengeTs,
        linkId,
        gatewayId: this.gatewayId,
      })
    );

    const cleanup = () => {
      clearTimeout(authTimer);
      if (!state.authenticated) return;
      state.authenticated = false;

      if (state.nearbyRoom) {
        this._leaveRoomInternal(state.nearbyRoom, state.linkId, false);
        state.nearbyRoom = "";
      }
      for (const room of state.rooms) {
        this._leaveRoomInternal(room, state.linkId, true);
      }
      state.rooms.clear();

      const current = this.peers.get(state.linkId);
      if (current && current.ws === ws) {
        this.peers.delete(state.linkId);
      }
    };

    ws.on("message", async (rawData, isBinary) => {
      if (isBinary) {
        this._safeSend(ws, buildErrorFrame("binary_unsupported", "Text JSON frames only"));
        return;
      }
      const text = typeof rawData === "string" ? rawData : rawData.toString("utf8");
      if (text === "ping") {
        this._safeSend(ws, "pong");
        return;
      }
      if (Buffer.byteLength(text, "utf8") > MAX_WS_FRAME_BYTES) {
        this._safeSend(ws, buildErrorFrame("frame_too_large", "Frame exceeds 64 KiB limit"));
        ws.close(CLOSE_CODES.RATE_OR_SIZE, "frame_too_large");
        return;
      }

      let msg;
      try {
        msg = JSON.parse(text);
      } catch {
        this._safeSend(ws, buildErrorFrame("invalid_json", "Malformed JSON"));
        return;
      }
      if (!msg || typeof msg !== "object") {
        this._safeSend(ws, buildErrorFrame("invalid_frame", "Expected JSON object"));
        return;
      }

      if (msg.type === "ping") {
        this._safeSend(ws, JSON.stringify({ type: "pong", t: msg.t ?? Date.now() }));
        return;
      }

      if (!state.authenticated) {
        if (msg.type !== "register") {
          this._safeSend(ws, buildErrorFrame("unauthenticated", "Must complete register handshake first"));
          return;
        }
        await this._handleRegister(ws, state, msg, authTimer);
        return;
      }

      if (RELAY_MESSAGE_TYPES.has(msg.type)) {
        this._handleRelay(ws, state, msg);
        return;
      }

      if (msg.type === "join") {
        this._handleJoin(ws, state, msg);
        return;
      }

      if (msg.type === "leave") {
        this._handleLeave(state, msg);
        return;
      }

      if (msg.type === "query_presence") {
        this._handleQueryPresence(ws, msg);
        return;
      }

      this._safeSend(ws, buildErrorFrame("unknown_type", `Unsupported message type: ${String(msg.type)}`));
    });

    ws.on("close", cleanup);
    ws.on("error", cleanup);
  }

  async _handleRegister(ws, state, msg, authTimer) {
    const reqLinkId = String(msg.linkId || state.linkId || "");
    if (!isValidLinkId(reqLinkId) || reqLinkId !== state.linkId) {
      this._safeSend(ws, buildErrorFrame("link_id_mismatch", "linkId must match connection linkId"));
      ws.close(CLOSE_CODES.AUTH_INVALID, "link_id_mismatch");
      return;
    }

    const verification = await verifyChallengeSignature({
      alg: msg.alg,
      pubKey: msg.pubKey,
      sig: msg.sig,
      nonce: state.nonce,
      linkId: state.linkId,
      ts: state.challengeTs,
    });

    if (!verification.valid) {
      this._safeSend(ws, buildErrorFrame("auth_failed", `Signature verification failed: ${verification.reason}`));
      ws.close(CLOSE_CODES.AUTH_INVALID, "auth_failed");
      return;
    }

    if (!isEphemeralLinkId(state.linkId)) {
      const bound = this.keyPins.get(state.linkId);
      if (bound && bound !== verification.pubKeyHash) {
        this._safeSend(ws, buildErrorFrame("link_id_bound", "linkId is already pinned to another public key"));
        ws.close(CLOSE_CODES.LINK_ID_BOUND, "link_id_bound");
        return;
      }
      if (!bound) {
        this.keyPins.set(state.linkId, verification.pubKeyHash);
        this._saveKeyPins();
      }
    }

    // Replace existing live socket for same peer
    const existing = this.peers.get(state.linkId);
    if (existing && existing.ws !== ws) {
      const oldState = existing.state;
      oldState.authenticated = false;
      if (oldState.nearbyRoom) {
        this._leaveRoomInternal(oldState.nearbyRoom, state.linkId, false);
        oldState.nearbyRoom = "";
      }
      for (const room of oldState.rooms) {
        this._leaveRoomInternal(room, state.linkId, true);
      }
      oldState.rooms.clear();
      try {
        existing.ws.close(CLOSE_CODES.REPLACED, "replaced");
      } catch {}
    }

    clearTimeout(authTimer);
    state.authenticated = true;
    state.nonce = "";
    state.role = ALLOWED_ROLES.has(msg.role) ? msg.role : "client";
    state.pubKeyHash = verification.pubKeyHash;
    state.meta = sanitizeMeta(msg.meta);
    const discoverable = msg.discoverable !== false;
    state.nearbyRoom = state.role === "node" && discoverable && state.ipHash ? `ip:${state.ipHash}` : "";

    this.peers.set(state.linkId, { ws, state });

    if (state.nearbyRoom) {
      this._joinRoomInternal(
        state.nearbyRoom,
        {
          linkId: state.linkId,
          role: state.role,
          meta: state.meta,
          joinedAt: Date.now(),
        },
        false
      );
    }

    this._safeSend(
      ws,
      JSON.stringify({
        type: "registered",
        linkId: state.linkId,
        pubKeyHash: verification.pubKeyHash,
        gatewayId: this.gatewayId,
        heartbeatMs: HEARTBEAT_INTERVAL_MS,
      })
    );
  }

  _handleRelay(ws, state, msg) {
    const to = msg.to;
    if (!isValidLinkId(to)) {
      this._safeSend(ws, buildErrorFrame("invalid_target", "Missing or invalid target linkId"));
      return;
    }

    const tunnelId = typeof msg.tunnelId === "string" ? msg.tunnelId.slice(0, 128) : "";
    const target = this.peers.get(to);
    if (!target) {
      // Fallback bridge: deliver to legacy HTTP-polling initiator tunnel or registered legacy device
      const legacyKind = msg.type === "close" ? "tunnel-closed" : msg.type;
      const legacyPayload = this._encodeLegacyPayloadFromV2(msg.type, msg.payload);
      const tun = tunnelId ? this.legacyTunnels.get(tunnelId) : null;
      if (tun && (tun.initiatorId === to || !to)) {
        tun.lastSeen = Date.now();
        this._enqueueLegacySignal(tun.inbox, {
          kind: legacyKind,
          payload: legacyPayload,
          tunnelID: tunnelId,
          ID: tunnelId,
          from: state.linkId,
        });
        return;
      }
      const legacyDev = this.legacyDevices.get(to);
      if (legacyDev && Date.now() - legacyDev.lastSeen <= 10 * 60_000) {
        this._enqueueLegacySignal(legacyDev.inbox, {
          kind: legacyKind,
          payload: legacyPayload,
          tunnelID: tunnelId,
          ID: tunnelId,
          from: state.linkId,
        });
        return;
      }

      this._safeSend(ws, JSON.stringify({ type: "peer_offline", to, tunnelId }));
      return;
    }

    const envelope = JSON.stringify({
      type: msg.type,
      from: state.linkId,
      fromPubKeyHash: state.pubKeyHash,
      to,
      tunnelId,
      ts: Date.now(),
      payload: msg.payload ?? null,
    });

    if (!this._safeSend(target.ws, envelope)) {
      this._safeSend(ws, JSON.stringify({ type: "peer_offline", to, tunnelId }));
    }
  }

  _handleJoin(ws, state, msg) {
    const room = msg.room;
    if (!isValidRoomId(room) || room.startsWith("ip:")) {
      this._safeSend(ws, buildErrorFrame("invalid_room", "Invalid room identifier"));
      return;
    }
    if (!state.rooms.has(room) && state.rooms.size >= MAX_ROOMS_PER_PEER) {
      this._safeSend(ws, buildErrorFrame("room_limit", `Maximum ${MAX_ROOMS_PER_PEER} rooms per peer`));
      return;
    }

    const peerMeta = { ...state.meta, ...sanitizeMeta(msg.meta) };
    const peers = this._joinRoomInternal(
      room,
      {
        linkId: state.linkId,
        role: state.role,
        meta: peerMeta,
        joinedAt: Date.now(),
      },
      true
    );
    state.rooms.add(room);

    this._safeSend(ws, JSON.stringify({ type: "room_peers", room, peers }));
  }

  _handleLeave(state, msg) {
    const room = msg.room;
    if (!isValidRoomId(room)) return;
    state.rooms.delete(room);
    this._leaveRoomInternal(room, state.linkId, true);
  }

  _handleQueryPresence(ws, msg) {
    const raw = Array.isArray(msg.linkIds) ? msg.linkIds : [];
    const linkIds = raw.filter(isValidLinkId).slice(0, MAX_PRESENCE_QUERY);
    const statuses = {};
    for (const id of linkIds) {
      statuses[id] = this.getPeerStatus(id);
    }
    this._safeSend(ws, JSON.stringify({ type: "presence", statuses }));
  }

  closeAll() {
    clearInterval(this._sweepTimer);
    for (const { ws } of this.peers.values()) {
      try {
        ws.close(1001, "server_shutdown");
      } catch {}
    }
    this.peers.clear();
    this.rooms.clear();
    this.legacyDevices.clear();
    this.legacyTunnels.clear();
  }
}
