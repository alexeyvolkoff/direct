/**
 * Dynamic STUN/TURN ICE server configuration fetcher for Direct web clients.
 * Calls POST /api/ice-config on the active gateway (HMAC-SHA1 coturn credentials),
 * caches for 50% of TTL, and falls back gracefully on older gateways.
 */

import { getGatewayBase } from "./omd-key.js";
import { getGatewayTurnHost } from "./gateway-config.js";

let _iceCache = { url: "", expiresAt: 0, iceServers: null };
let _iceInflight = null;

export function getFallbackIceServers() {
  const host = getGatewayTurnHost();
  const servers = [
    { urls: `stun:${host}:3478` },
    { urls: "stun:stun.l.google.com:19302" },
    { urls: "stun:stun1.l.google.com:19302" },
    { urls: `turn:${host}:3478?transport=udp`, username: "turnuser", credential: "turnpass" },
    { urls: `turn:${host}:3478?transport=tcp`, username: "turnuser", credential: "turnpass" },
  ];
  if (host !== "disk.direct") {
    servers.push(
      { urls: "turn:disk.direct:3478?transport=udp", username: "turnuser", credential: "turnpass" },
      { urls: "turn:disk.direct:3478?transport=tcp", username: "turnuser", credential: "turnpass" }
    );
  }
  return servers;
}

export async function fetchIceServers(peerId = "", { force = false } = {}) {
  const base = getGatewayBase();
  if (!base) return getFallbackIceServers();
  const url = `${base.replace(/\/+$/, "")}/api/ice-config`;

  const now = Date.now();
  if (!force && _iceCache.url === url && _iceCache.iceServers && now < _iceCache.expiresAt) {
    return _iceCache.iceServers;
  }
  if (_iceInflight) return _iceInflight;

  _iceInflight = (async () => {
    const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
    const timer = ctrl ? setTimeout(() => ctrl.abort(), 2500) : null;
    try {
      const resp = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ peerId: peerId || "" }),
        ...(ctrl ? { signal: ctrl.signal } : {}),
      });
      if (!resp.ok) return getFallbackIceServers();
      const data = await resp.json();
      if (data && Array.isArray(data.iceServers) && data.iceServers.length > 0) {
        const ttlSec = Number(data.ttl || 3600);
        const cacheMs = Math.max(60_000, Math.min(30 * 60_000, Math.floor((ttlSec * 1000) / 2)));
        _iceCache = { url, expiresAt: Date.now() + cacheMs, iceServers: data.iceServers };
        return data.iceServers;
      }
      return getFallbackIceServers();
    } catch (_) {
      return getFallbackIceServers();
    } finally {
      if (timer) clearTimeout(timer);
      _iceInflight = null;
    }
  })();

  return _iceInflight;
}
