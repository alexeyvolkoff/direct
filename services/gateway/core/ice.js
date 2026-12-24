/**
 * Dynamic STUN/TURN ICE server configuration generator for Direct Gateway v2.
 * Supports pluggable TURN providers in priority order:
 * 1. Cloudflare Calls TURN (CLOUDFLARE_TURN_TOKEN_ID + CLOUDFLARE_TURN_API_TOKEN, 1 TB free/mo)
 * 2. Self-hosted coturn RFC 5389 HMAC-SHA1 ephemeral credentials (TURN_HOST + TURN_SECRET)
 * 3. Static fallback TURN (transition-only, TURN_HOST + TURN_USERNAME + TURN_CREDENTIAL)
 * 4. STUN-only fallback (configurable via STUN_URLS)
 */

import { hmacSha1Base64 } from "./crypto.js";

const DEFAULT_STUN_URLS = [
  "stun:stun.l.google.com:19302",
  "stun:stun1.l.google.com:19302",
];

function clampTtl(rawTtl) {
  const n = Number(rawTtl);
  if (!Number.isFinite(n) || n <= 0) return 3600;
  return Math.max(300, Math.min(86400, Math.floor(n)));
}

function parseStunUrls(config) {
  const raw = config.STUN_URLS || config.stunUrls;
  if (typeof raw === "string" && raw.trim()) {
    const list = raw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    if (list.length) return list;
  }
  return DEFAULT_STUN_URLS;
}

export async function generateCloudflareIceServers({
  tokenId,
  apiToken,
  ttl = 3600,
  fetchImpl = globalThis.fetch,
}) {
  if (typeof fetchImpl !== "function") {
    throw new Error("fetch unavailable for Cloudflare TURN");
  }
  const safeId = encodeURIComponent(String(tokenId).trim());
  const url = `https://rtc.live.cloudflare.com/v1/turn/keys/${safeId}/credentials/generate-ice-servers`;
  const resp = await fetchImpl(url, {
    method: "POST",
    headers: {
      Authorization: `Bearer ${String(apiToken).trim()}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ ttl: clampTtl(ttl) }),
  });
  if (!resp.ok) {
    throw new Error(`Cloudflare TURN HTTP ${resp.status}`);
  }
  const data = await resp.json();
  const rawList = Array.isArray(data?.iceServers)
    ? data.iceServers
    : data?.iceServers && typeof data.iceServers === "object"
      ? [data.iceServers]
      : [];
  if (!rawList.length) {
    throw new Error("Cloudflare TURN returned empty iceServers");
  }
  return rawList;
}

export async function generateCoturnIceServers({
  host,
  port = 3478,
  tlsPort = 0,
  secret,
  peerId = "peer",
  ttl = 3600,
  nowSec = Math.floor(Date.now() / 1000),
}) {
  const safePeer =
    String(peerId || "peer")
      .replace(/[^A-Za-z0-9._-]/g, "")
      .slice(0, 48) || "peer";
  const expiry = nowSec + clampTtl(ttl);
  const username = `${expiry}:${safePeer}`;
  const credential = await hmacSha1Base64(secret, username);

  const urls = [
    `turn:${host}:${port}?transport=udp`,
    `turn:${host}:${port}?transport=tcp`,
  ];
  if (tlsPort && Number(tlsPort) > 0) {
    urls.push(`turns:${host}:${Number(tlsPort)}?transport=tcp`);
  }

  return { urls, username, credential };
}

export async function buildIceConfig(config = {}, opts = {}) {
  const ttl = clampTtl(opts.ttl ?? config.TURN_TTL ?? 3600);
  const peerId = opts.peerId || "peer";
  const stunUrls = parseStunUrls(config);

  // 1. Pluggable Cloudflare Calls TURN (zero-VPS, 1 TB/mo free tier)
  const cfTokenId = String(config.CLOUDFLARE_TURN_TOKEN_ID || "").trim();
  const cfApiToken = String(config.CLOUDFLARE_TURN_API_TOKEN || "").trim();
  if (cfTokenId && cfApiToken) {
    try {
      const cfServers = await generateCloudflareIceServers({
        tokenId: cfTokenId,
        apiToken: cfApiToken,
        ttl,
        fetchImpl: opts.fetchImpl || globalThis.fetch,
      });
      return {
        iceServers: [{ urls: stunUrls }, ...cfServers],
        ttl,
        provider: "cloudflare-turn",
      };
    } catch (_) {
      // Fall through cleanly to coturn / static / stun-only
    }
  }

  // 2. Self-hosted coturn RFC 5389 HMAC-SHA1
  const turnHost = (config.TURN_HOST || "").trim();
  const turnSecret = (config.TURN_SECRET || "").trim();
  const turnPort = Number(config.TURN_PORT || 3478) || 3478;
  const turnTlsPort = Number(config.TURN_TLS_PORT || 0) || 0;

  if (turnHost && turnSecret) {
    const coturnEntry = await generateCoturnIceServers({
      host: turnHost,
      port: turnPort,
      tlsPort: turnTlsPort,
      secret: turnSecret,
      peerId,
      ttl,
    });
    return {
      iceServers: [{ urls: stunUrls }, coturnEntry],
      ttl,
      provider: "coturn-hmac",
    };
  }

  // 3. Static transition TURN
  const staticUser = (config.TURN_USERNAME || "").trim();
  const staticCred = (config.TURN_CREDENTIAL || "").trim();
  if (turnHost && staticUser && staticCred) {
    return {
      iceServers: [
        { urls: stunUrls },
        {
          urls: [
            `turn:${turnHost}:${turnPort}?transport=udp`,
            `turn:${turnHost}:${turnPort}?transport=tcp`,
          ],
          username: staticUser,
          credential: staticCred,
        },
      ],
      ttl,
      provider: "static",
    };
  }

  // 4. STUN-only fallback
  return {
    iceServers: [{ urls: stunUrls }],
    ttl,
    provider: "stun-only",
  };
}
