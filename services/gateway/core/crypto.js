/**
 * Pure WebCrypto helpers for Direct Gateway v2 (Node.js 22+ & browser compatible).
 * Supports Ed25519 and ECDSA P-256 (both raw SEC1 and GunDB SEA "x.y" base64url keys).
 */

const textEncoder = new TextEncoder();

export function toBase64Url(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let binary = "";
  for (let i = 0; i < arr.length; i++) {
    binary += String.fromCharCode(arr[i]);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

export function fromBase64Url(str) {
  if (typeof str !== "string" || !str.length) {
    throw new Error("Invalid base64url string");
  }
  const normalized = str.replace(/-/g, "+").replace(/_/g, "/");
  const pad = normalized.length % 4 === 0 ? "" : "=".repeat(4 - (normalized.length % 4));
  const binary = atob(normalized + pad);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
}

export function toBase64(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let binary = "";
  for (let i = 0; i < arr.length; i++) {
    binary += String.fromCharCode(arr[i]);
  }
  return btoa(binary);
}

export function toHex(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let out = "";
  for (let i = 0; i < arr.length; i++) {
    out += arr[i].toString(16).padStart(2, "0");
  }
  return out;
}

export function randomNonce(byteLen = 32) {
  const buf = new Uint8Array(byteLen);
  crypto.getRandomValues(buf);
  return toBase64Url(buf);
}

export function randomHex(byteLen = 8) {
  const buf = new Uint8Array(byteLen);
  crypto.getRandomValues(buf);
  return toHex(buf);
}

export async function sha256Hex(input) {
  const data = typeof input === "string" ? textEncoder.encode(input) : input;
  const digest = await crypto.subtle.digest("SHA-256", data);
  return toHex(new Uint8Array(digest));
}

export async function hmacSha1Base64(secret, message) {
  const key = await crypto.subtle.importKey(
    "raw",
    textEncoder.encode(secret),
    { name: "HMAC", hash: "SHA-1" },
    false,
    ["sign"]
  );
  const sig = await crypto.subtle.sign("HMAC", key, textEncoder.encode(message));
  return toBase64(new Uint8Array(sig));
}

export function buildChallengePayload(nonce, linkId, ts) {
  return `direct-gw-v2\n${nonce}\n${linkId}\n${ts}`;
}

/**
 * Normalizes a public key string so identical keys always hash to the same pubKeyHash.
 * - ed25519: 32-byte raw base64url
 * - es256:   either GunDB SEA "x.y" base64url or 65-byte uncompressed SEC1 base64url -> normalized to "x.y"
 */
export function normalizePublicKey(alg, pubKey) {
  if (typeof pubKey !== "string" || !pubKey.trim()) {
    throw new Error("Missing public key");
  }
  const clean = pubKey.trim();

  if (alg === "ed25519") {
    const raw = fromBase64Url(clean);
    if (raw.length !== 32) {
      throw new Error("Ed25519 public key must be 32 raw bytes");
    }
    return { normalized: toBase64Url(raw), raw };
  }

  if (alg === "es256") {
    if (clean.includes(".")) {
      const parts = clean.split(".");
      if (parts.length !== 2 || !parts[0] || !parts[1]) {
        throw new Error("Invalid ES256 x.y public key");
      }
      const x = fromBase64Url(parts[0]);
      const y = fromBase64Url(parts[1]);
      if (x.length !== 32 || y.length !== 32) {
        throw new Error("ES256 x and y coordinates must be 32 bytes each");
      }
      const xStr = toBase64Url(x);
      const yStr = toBase64Url(y);
      return { normalized: `${xStr}.${yStr}`, jwk: { kty: "EC", crv: "P-256", x: xStr, y: yStr } };
    }
    const raw = fromBase64Url(clean);
    if (raw.length !== 65 || raw[0] !== 0x04) {
      throw new Error("ES256 raw public key must be 65-byte uncompressed SEC1 (0x04 || X || Y)");
    }
    const xStr = toBase64Url(raw.subarray(1, 33));
    const yStr = toBase64Url(raw.subarray(33, 65));
    return { normalized: `${xStr}.${yStr}`, jwk: { kty: "EC", crv: "P-256", x: xStr, y: yStr } };
  }

  throw new Error(`Unsupported signature algorithm: ${alg}`);
}

export async function computePubKeyHash(alg, normalizedPubKey) {
  const full = await sha256Hex(`${alg}:${normalizedPubKey}`);
  return full.slice(0, 16);
}

/**
 * Verifies a Gateway v2 registration challenge signature.
 * Returns { valid: true, pubKeyHash, normalizedPubKey } or { valid: false, reason }.
 */
export async function verifyChallengeSignature({ alg, pubKey, sig, nonce, linkId, ts }) {
  try {
    if (alg !== "ed25519" && alg !== "es256") {
      return { valid: false, reason: "unsupported_algorithm" };
    }
    const parsed = normalizePublicKey(alg, pubKey);
    const sigBytes = fromBase64Url(sig);
    const payload = textEncoder.encode(buildChallengePayload(nonce, linkId, ts));

    let cryptoKey;
    let verified = false;

    if (alg === "ed25519") {
      if (sigBytes.length !== 64) {
        return { valid: false, reason: "invalid_signature_length" };
      }
      cryptoKey = await crypto.subtle.importKey(
        "raw",
        parsed.raw,
        { name: "Ed25519" },
        false,
        ["verify"]
      );
      verified = await crypto.subtle.verify({ name: "Ed25519" }, cryptoKey, sigBytes, payload);
    } else {
      if (sigBytes.length !== 64) {
        return { valid: false, reason: "invalid_signature_length" };
      }
      cryptoKey = await crypto.subtle.importKey(
        "jwk",
        parsed.jwk,
        { name: "ECDSA", namedCurve: "P-256" },
        false,
        ["verify"]
      );
      verified = await crypto.subtle.verify(
        { name: "ECDSA", hash: "SHA-256" },
        cryptoKey,
        sigBytes,
        payload
      );
    }

    if (!verified) {
      return { valid: false, reason: "signature_mismatch" };
    }

    const pubKeyHash = await computePubKeyHash(alg, parsed.normalized);
    return { valid: true, pubKeyHash, normalizedPubKey: parsed.normalized };
  } catch (err) {
    return { valid: false, reason: err?.message || "verification_error" };
  }
}

/**
 * Helper for tests & JS/browser clients to sign a Gateway v2 challenge.
 */
export async function signChallenge({ alg, privateKey, nonce, linkId, ts }) {
  const payload = textEncoder.encode(buildChallengePayload(nonce, linkId, ts));
  let sigBuf;
  if (alg === "ed25519") {
    sigBuf = await crypto.subtle.sign({ name: "Ed25519" }, privateKey, payload);
  } else if (alg === "es256") {
    sigBuf = await crypto.subtle.sign({ name: "ECDSA", hash: "SHA-256" }, privateKey, payload);
  } else {
    throw new Error(`Unsupported algorithm: ${alg}`);
  }
  return toBase64Url(new Uint8Array(sigBuf));
}

export function normalizeClientIp(rawIp) {
  if (typeof rawIp !== "string") return "";
  let ip = rawIp.trim();
  if (!ip) return "";
  // Take first IP if X-Forwarded-For list
  const comma = ip.indexOf(",");
  if (comma !== -1) ip = ip.slice(0, comma).trim();
  // Strip IPv4-mapped IPv6 prefix ::ffff:1.2.3.4
  if (ip.toLowerCase().startsWith("::ffff:")) {
    ip = ip.slice(7);
  }
  return ip;
}

export async function hashClientIp(rawIp) {
  const ip = normalizeClientIp(rawIp);
  if (!ip) return "";
  return (await sha256Hex(`direct-nearby-v2:${ip}`)).slice(0, 32);
}
