/**
 * Gateway v2 protocol constants, validators, and envelope sanitizers.
 */

export const PROTOCOL_NAME = "direct-gw-v2";
export const PROTOCOL_VERSION = "2.0.0";

export const LINK_ID_RE = /^[A-Za-z0-9._:-]{4,64}$/;
export const ROOM_ID_RE = /^[A-Za-z0-9._:-]{3,96}$/;

export const ALLOWED_ROLES = new Set(["node", "web", "client", "tunnel"]);
export const RELAY_MESSAGE_TYPES = new Set([
  "open",
  "offer",
  "answer",
  "candidate",
  "done",
  "close",
]);

export const MAX_WS_FRAME_BYTES = 64 * 1024;
export const AUTH_TIMEOUT_MS = 10_000;
export const HEARTBEAT_INTERVAL_MS = 25_000;
export const MAX_PRESENCE_QUERY = 50;
export const MAX_ROOMS_PER_PEER = 32;

export const CLOSE_CODES = Object.freeze({
  REPLACED: 4000,
  AUTH_TIMEOUT: 4001,
  AUTH_INVALID: 4002,
  LINK_ID_BOUND: 4003,
  RATE_OR_SIZE: 4008,
});

export function isValidLinkId(id) {
  return typeof id === "string" && LINK_ID_RE.test(id);
}

export function isValidRoomId(id) {
  return typeof id === "string" && ROOM_ID_RE.test(id);
}

export function isEphemeralLinkId(id) {
  return typeof id === "string" && id.startsWith("eph_");
}

export function sanitizeMeta(raw) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const out = {};
  const keys = Object.keys(raw).slice(0, 16);
  for (const k of keys) {
    if (typeof k !== "string" || k.length > 32) continue;
    const v = raw[k];
    if (typeof v === "string") {
      out[k] = v.slice(0, 128);
    } else if (typeof v === "number" && Number.isFinite(v)) {
      out[k] = v;
    } else if (typeof v === "boolean") {
      out[k] = v;
    }
  }
  return out;
}

export function buildErrorFrame(code, message) {
  return JSON.stringify({
    type: "error",
    code: String(code || "bad_request"),
    message: String(message || "Invalid request"),
  });
}

export function buildNearbyDeviceEntry(peer) {
  const meta = peer.meta || {};
  return {
    linkId: peer.linkId,
    deviceId: peer.linkId,
    name: typeof meta.name === "string" && meta.name ? meta.name : peer.linkId,
    role: peer.role || "node",
    user: typeof meta.user === "string" ? meta.user : "",
    meta,
    seenAt: peer.seenAt || peer.joinedAt || Date.now(),
  };
}
