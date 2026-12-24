/**
 * Direct Gateway v2 WebSocket Signaling Client + Dynamic ICE Config fetcher.
 *
 * Protocol: services/gateway/PROTOCOL.md
 * - Uses ECDSA P-256 (WebCrypto native across all modern browsers & Capacitor WebViews)
 * - Automatic failover across ordered `signalingUrls[]`
 * - Lightweight "ping" / "pong" heartbeat with 30s watchdog against zombie sockets
 * - Rooms (multi-device presence & SliceFS swarm discovery) + query_presence
 * - Dynamic POST /api/ice-config fetcher with TTL caching and graceful fallback
 */

import {
  getGatewayIceConfigUrl,
  getGatewayOrigin,
  getGatewaySignalingUrls,
  isDynamicIceEnabled,
  isSignalingV2Enabled,
} from "./gateway-config.js";

const KEYPAIR_STORAGE_KEY = "omd_gw_v2_es256_jwk_v1";
const CONNECT_TIMEOUT_MS = 4000;
const HEARTBEAT_MS = 25000;
const PONG_WATCHDOG_MS = 35000;

function toBase64Url(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let bin = "";
  for (let i = 0; i < arr.length; i++) bin += String.fromCharCode(arr[i]);
  return btoa(bin).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

async function getOrCreateSignalingKeypair() {
  if (typeof crypto === "undefined" || !crypto.subtle) {
    throw new Error("WebCrypto unavailable");
  }

  // Try restoring persisted JWK keypair so linkId key pinning stays stable across reloads
  if (typeof localStorage !== "undefined") {
    try {
      const saved = localStorage.getItem(KEYPAIR_STORAGE_KEY);
      if (saved) {
        const parsed = JSON.parse(saved);
        if (parsed && parsed.privateJwk && parsed.pubKey) {
          const privateKey = await crypto.subtle.importKey(
            "jwk",
            parsed.privateJwk,
            { name: "ECDSA", namedCurve: "P-256" },
            false,
            ["sign"]
          );
          return { alg: "es256", pubKey: parsed.pubKey, privateKey };
        }
      }
    } catch (_) {}
  }

  const pair = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" },
    true,
    ["sign", "verify"]
  );
  const privateJwk = await crypto.subtle.exportKey("jwk", pair.privateKey);
  const publicJwk = await crypto.subtle.exportKey("jwk", pair.publicKey);
  const pubKey = `${publicJwk.x}.${publicJwk.y}`;

  if (typeof localStorage !== "undefined") {
    try {
      localStorage.setItem(KEYPAIR_STORAGE_KEY, JSON.stringify({ privateJwk, pubKey }));
    } catch (_) {}
  }

  return { alg: "es256", pubKey, privateKey: pair.privateKey };
}

async function signChallenge(privateKey, nonce, linkId, ts) {
  const payload = new TextEncoder().encode(`direct-gw-v2\n${nonce}\n${linkId}\n${ts}`);
  const sigBuf = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, privateKey, payload);
  return toBase64Url(new Uint8Array(sigBuf));
}

// --- Dynamic ICE / TURN credentials cache ---
let _iceCache = { url: "", expiresAt: 0, iceServers: null };
let _iceInflight = null;

/**
 * Fetches fresh STUN/TURN credentials from POST /api/ice-config.
 * Returns null if dynamic ICE is not enabled or unreachable (caller falls back to defaults).
 */
export async function fetchDynamicIceServers(peerId = "", { force = false } = {}) {
  if (!isDynamicIceEnabled() && !force) return null;
  const iceUrl = getGatewayIceConfigUrl();
  if (!iceUrl) return null;

  const now = Date.now();
  if (!force && _iceCache.url === iceUrl && _iceCache.iceServers && now < _iceCache.expiresAt) {
    return _iceCache.iceServers;
  }
  if (_iceInflight) return _iceInflight;

  _iceInflight = (async () => {
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), 2500) : null;
    try {
      const resp = await fetch(iceUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ peerId: peerId || "" }),
        ...(ctrl ? { signal: ctrl.signal } : {}),
      });
      if (!resp.ok) return null;
      const data = await resp.json();
      if (data && Array.isArray(data.iceServers) && data.iceServers.length > 0) {
        const ttlSec = Number(data.ttl || 3600);
        // Refresh at 50% of TTL (capped between 60s and 30m)
        const cacheMs = Math.max(60_000, Math.min(30 * 60_000, Math.floor((ttlSec * 1000) / 2)));
        _iceCache = { url: iceUrl, expiresAt: Date.now() + cacheMs, iceServers: data.iceServers };
        return data.iceServers;
      }
      return null;
    } catch (_) {
      return null;
    } finally {
      if (timer) clearTimeout(timer);
      _iceInflight = null;
    }
  })();

  return _iceInflight;
}

export class SignalingV2Client {
  constructor() {
    this.ws = null;
    this.linkId = "";
    this.role = "web";
    this.meta = {};
    this.connected = false;
    this.activeUrl = "";

    this._connectPromise = null;
    this._heartbeatTimer = null;
    this._reconnectTimer = null;
    this._reconnectAttempt = 0;
    this._lastPongAt = 0;
    this._disposed = false;
    this._signalHandlers = new Set();
    this._roomHandlers = new Set();
    this._presenceResolvers = [];
    this._joinedRooms = new Map(); // room -> meta
  }

  configure({ linkId, role = "web", meta = {} }) {
    if (linkId) this.linkId = linkId;
    if (role) this.role = role;
    if (meta && typeof meta === "object") this.meta = { ...this.meta, ...meta };
  }

  onSignal(fn) {
    if (typeof fn === "function") this._signalHandlers.add(fn);
  }

  offSignal(fn) {
    this._signalHandlers.delete(fn);
  }

  onRoomEvent(fn) {
    if (typeof fn === "function") this._roomHandlers.add(fn);
  }

  offRoomEvent(fn) {
    this._roomHandlers.delete(fn);
  }

  async connect() {
    if (this.connected && this.ws && this.ws.readyState === WebSocket.OPEN) {
      return true;
    }
    if (this._connectPromise) return this._connectPromise;

    this._disposed = false;
    const urls = getGatewaySignalingUrls();
    if (!urls.length) return false;

    this._connectPromise = (async () => {
      const keypair = await getOrCreateSignalingKeypair();
      for (const baseUrl of urls) {
        try {
          await this._connectToUrl(baseUrl, keypair);
          this._reconnectAttempt = 0;
          return true;
        } catch (err) {
          console.warn("[SignalingV2] Failed to connect to", baseUrl, err?.message || err);
        }
      }
      this._scheduleReconnect();
      return false;
    })().finally(() => {
      this._connectPromise = null;
    });

    return this._connectPromise;
  }

  _connectToUrl(baseUrl, keypair) {
    return new Promise((resolve, reject) => {
      let settled = false;
      const wsUrl = this.linkId
        ? `${baseUrl}${baseUrl.includes("?") ? "&" : "?"}linkId=${encodeURIComponent(this.linkId)}`
        : baseUrl;

      let ws;
      try {
        ws = new WebSocket(wsUrl);
      } catch (err) {
        return reject(err);
      }

      const timeout = setTimeout(() => {
        if (!settled) {
          settled = true;
          try { ws.close(); } catch (_) {}
          reject(new Error("WebSocket handshake timed out"));
        }
      }, CONNECT_TIMEOUT_MS);

      ws.onmessage = async (event) => {
        const raw = typeof event.data === "string" ? event.data : "";
        if (raw === "pong") {
          this._lastPongAt = Date.now();
          return;
        }
        let msg;
        try {
          msg = JSON.parse(raw);
        } catch {
          return;
        }

        if (msg.type === "pong") {
          this._lastPongAt = Date.now();
          return;
        }

        if (msg.type === "challenge" && !settled) {
          try {
            const effectiveId = msg.linkId || this.linkId;
            this.linkId = effectiveId;
            const sig = await signChallenge(keypair.privateKey, msg.nonce, effectiveId, msg.ts);
            ws.send(
              JSON.stringify({
                type: "register",
                linkId: effectiveId,
                alg: keypair.alg,
                pubKey: keypair.pubKey,
                sig,
                role: this.role,
                meta: this.meta,
              })
            );
          } catch (err) {
            clearTimeout(timeout);
            settled = true;
            try { ws.close(); } catch (_) {}
            reject(err);
          }
          return;
        }

        if (msg.type === "registered" && !settled) {
          clearTimeout(timeout);
          settled = true;
          this.ws = ws;
          this.connected = true;
          this.activeUrl = baseUrl;
          this._lastPongAt = Date.now();
          this._startHeartbeat(msg.heartbeatMs || HEARTBEAT_MS);
          // Rejoin any previously joined rooms on reconnect
          for (const [room, meta] of this._joinedRooms.entries()) {
            this._rawSend({ type: "join", room, meta });
          }
          resolve(true);
          return;
        }

        if (msg.type === "error" && !settled) {
          clearTimeout(timeout);
          settled = true;
          try { ws.close(); } catch (_) {}
          reject(new Error(`${msg.code}: ${msg.message}`));
          return;
        }

        if (msg.type === "presence") {
          const resolver = this._presenceResolvers.shift();
          if (resolver) resolver(msg.statuses || {});
          return;
        }

        if (msg.type === "room_peers" || msg.type === "peer_joined" || msg.type === "peer_left") {
          for (const fn of this._roomHandlers) {
            try { fn(msg); } catch (_) {}
          }
          return;
        }

        // Signaling relay or peer_offline
        for (const fn of this._signalHandlers) {
          try { fn(msg); } catch (_) {}
        }
      };

      ws.onerror = () => {
        if (!settled) {
          clearTimeout(timeout);
          settled = true;
          reject(new Error("WebSocket error"));
        }
      };

      ws.onclose = () => {
        if (!settled) {
          clearTimeout(timeout);
          settled = true;
          reject(new Error("WebSocket closed during handshake"));
          return;
        }
        if (this.ws === ws) {
          this.ws = null;
          this.connected = false;
          this._stopHeartbeat();
          if (!this._disposed) {
            this._scheduleReconnect();
          }
        }
      };
    });
  }

  _startHeartbeat(intervalMs) {
    this._stopHeartbeat();
    this._heartbeatTimer = setInterval(() => {
      if (!this.ws || this.ws.readyState !== WebSocket.OPEN) {
        this._stopHeartbeat();
        return;
      }
      if (Date.now() - this._lastPongAt > PONG_WATCHDOG_MS) {
        console.warn("[SignalingV2] Pong watchdog expired, cycling WebSocket");
        try { this.ws.close(4000, "pong_timeout"); } catch (_) {}
        return;
      }
      try {
        this.ws.send("ping");
      } catch (_) {}
    }, intervalMs);
  }

  _stopHeartbeat() {
    if (this._heartbeatTimer) {
      clearInterval(this._heartbeatTimer);
      this._heartbeatTimer = null;
    }
  }

  _scheduleReconnect() {
    if (this._disposed || this._reconnectTimer) return;
    const delay = Math.min(30_000, 1000 * Math.pow(2, Math.min(this._reconnectAttempt++, 5)));
    this._reconnectTimer = setTimeout(() => {
      this._reconnectTimer = null;
      if (!this._disposed) {
        this.connect().catch(() => {});
      }
    }, delay);
  }

  _rawSend(obj) {
    if (!this.ws || this.ws.readyState !== WebSocket.OPEN) return false;
    try {
      this.ws.send(JSON.stringify(obj));
      return true;
    } catch {
      return false;
    }
  }

  async sendSignal(type, to, tunnelId, payload) {
    if (!this.connected) {
      const ok = await this.connect();
      if (!ok) return false;
    }
    return this._rawSend({ type, to, tunnelId, payload });
  }

  async joinRoom(room, meta = {}) {
    this._joinedRooms.set(room, meta);
    if (!this.connected) {
      const ok = await this.connect();
      if (!ok) return false;
    }
    return this._rawSend({ type: "join", room, meta });
  }

  leaveRoom(room) {
    this._joinedRooms.delete(room);
    return this._rawSend({ type: "leave", room });
  }

  async queryPresence(linkIds = []) {
    if (!this.connected) {
      const ok = await this.connect();
      if (!ok) return {};
    }
    return new Promise((resolve) => {
      const timer = setTimeout(() => resolve({}), 4000);
      this._presenceResolvers.push((statuses) => {
        clearTimeout(timer);
        resolve(statuses);
      });
      if (!this._rawSend({ type: "query_presence", linkIds })) {
        clearTimeout(timer);
        resolve({});
      }
    });
  }

  close() {
    this._disposed = true;
    this._stopHeartbeat();
    if (this._reconnectTimer) {
      clearTimeout(this._reconnectTimer);
      this._reconnectTimer = null;
    }
    if (this.ws) {
      try { this.ws.close(1000, "client_close"); } catch (_) {}
      this.ws = null;
    }
    this.connected = false;
  }
}

let _sharedV2 = null;

export function getSharedSignalingV2() {
  if (!_sharedV2) {
    _sharedV2 = new SignalingV2Client();
  }
  return _sharedV2;
}

export { isSignalingV2Enabled, isDynamicIceEnabled, getGatewayOrigin };
