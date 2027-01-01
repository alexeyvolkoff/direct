/**
 * DTLS Fingerprint Channel Binding (anti-MITM verification over untrusted signaling).
 *
 * Prevents a compromised or untrusted signaling server (self-hosted, tunnel, or
 * Cloudflare Worker) from substituting DTLS certificate fingerprints in SDP
 * offer/answer frames to MITM the WebRTC DataChannel.
 *
 * Canonical signed transcript (UTF-8):
 *   direct-dtls-bind-v1\n<linkId>\n<nodeFp>\n<peerFp>
 *
 * Where:
 *   - nodeFp = normalized `a=fingerprint:...` from the remote peer's SDP (pc.remoteDescription.sdp)
 *   - peerFp = normalized `a=fingerprint:...` from our local SDP (pc.localDescription.sdp)
 *   - sig    = Ed25519 signature over the transcript using the node's long-term identity key
 */

const PIN_STORAGE_KEY = "omd_node_pubkey_pins_v1";
const textEncoder = new TextEncoder();

function fromBase64Url(str) {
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

function toHex(bytes) {
  let out = "";
  for (let i = 0; i < bytes.length; i++) {
    out += bytes[i].toString(16).padStart(2, "0");
  }
  return out;
}

export function normalizeDtlsFingerprint(raw) {
  if (typeof raw !== "string") return "";
  const cleaned = raw.trim().replace(/^a=fingerprint:/i, "").trim();
  const parts = cleaned.split(/\s+/);
  if (parts.length < 2) return "";
  const alg = parts[0].toLowerCase();
  const hex = parts[1].toUpperCase();
  if (!/^sha-(?:256|384|512)$/.test(alg)) return "";
  if (!/^[0-9A-F]{2}(:[0-9A-F]{2})+$/.test(hex)) return "";
  return `${alg} ${hex}`;
}

export function extractDtlsFingerprint(sdp) {
  if (typeof sdp !== "string" || !sdp) return "";
  const match = sdp.match(/^a=fingerprint:([^\r\n]+)/m);
  if (!match) return "";
  return normalizeDtlsFingerprint(match[1]);
}

export function buildDtlsBindPayload(linkId, nodeFp, peerFp) {
  return `direct-dtls-bind-v1\n${String(linkId || "").trim()}\n${normalizeDtlsFingerprint(nodeFp)}\n${normalizeDtlsFingerprint(peerFp)}`;
}

function readPinStore(storage) {
  const store = storage ?? (typeof localStorage !== "undefined" ? localStorage : null);
  if (!store) return {};
  try {
    const raw = store.getItem(PIN_STORAGE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

function writePinStore(map, storage) {
  const store = storage ?? (typeof localStorage !== "undefined" ? localStorage : null);
  if (!store) return;
  try {
    store.setItem(PIN_STORAGE_KEY, JSON.stringify(map));
  } catch {}
}

export function getPinnedNodePubKey(linkId, storage = null) {
  const id = String(linkId || "").trim();
  if (!id) return "";
  const map = readPinStore(storage);
  const entry = map[id];
  if (!entry) return "";
  return typeof entry === "string" ? entry : String(entry.pubKey || "");
}

export function pinNodePubKey(linkId, pubKey, { alg = "ed25519", source = "tofu", storage = null } = {}) {
  const id = String(linkId || "").trim();
  const key = String(pubKey || "").trim();
  if (!id || !key) return;
  const map = readPinStore(storage);
  map[id] = { alg, pubKey: key, source, pinnedAt: Date.now() };
  writePinStore(map, storage);
}

export function clearNodePubKeyPin(linkId, storage = null) {
  const id = String(linkId || "").trim();
  if (!id) return;
  const map = readPinStore(storage);
  if (id in map) {
    delete map[id];
    writePinStore(map, storage);
  }
}

async function computePubKeyHash(alg, pubKey) {
  const digest = await crypto.subtle.digest("SHA-256", textEncoder.encode(`${alg}:${pubKey}`));
  return toHex(new Uint8Array(digest)).slice(0, 16);
}

/**
 * Verifies a node's `dtls_bind` frame against the live WebRTC PeerConnection SDPs
 * and pinned identity key (or pins on first trust when `allowTofu` is true).
 *
 * Returns:
 *   { valid: true, pubKey, pubKeyHash, nodeFp, peerFp, pinStatus: "matched" | "tofu_pinned" }
 *   or { valid: false, reason, details? }
 */
export async function verifyDtlsBinding({
  frame,
  expectedLinkId,
  localSdp,
  remoteSdp,
  expectedPubKey = "",
  allowTofu = true,
  storage = null,
}) {
  if (!frame || typeof frame !== "object" || frame.type !== "dtls_bind") {
    return { valid: false, reason: "invalid_frame" };
  }

  const primaryLinkId = String(frame.linkId || "").trim();
  const altLinkId = String(frame.altLinkId || "").trim();
  const targetId = String(expectedLinkId || "").trim();
  let matchedLinkId = primaryLinkId;
  let sig = String(frame.sig || "").trim();

  if (!primaryLinkId) {
    return { valid: false, reason: "link_id_mismatch" };
  }
  if (targetId && targetId !== primaryLinkId) {
    if (altLinkId && targetId === altLinkId && frame.altSig) {
      matchedLinkId = altLinkId;
      sig = String(frame.altSig || "").trim();
    } else {
      return {
        valid: false,
        reason: "link_id_mismatch",
        details: { expectedLinkId: targetId, frameLinkId: primaryLinkId, altLinkId },
      };
    }
  }
  const linkId = matchedLinkId;

  const alg = String(frame.alg || "ed25519").toLowerCase();
  if (alg !== "ed25519") {
    return { valid: false, reason: "unsupported_algorithm" };
  }

  const actualRemoteFp = extractDtlsFingerprint(remoteSdp);
  const actualLocalFp = extractDtlsFingerprint(localSdp);
  const claimedNodeFp = normalizeDtlsFingerprint(frame.nodeFp);
  const claimedPeerFp = normalizeDtlsFingerprint(frame.peerFp);

  if (!actualRemoteFp || !claimedNodeFp || claimedNodeFp !== actualRemoteFp) {
    return {
      valid: false,
      reason: "node_fingerprint_mismatch",
      details: { actualRemoteFp, claimedNodeFp },
    };
  }
  if (!actualLocalFp || !claimedPeerFp || claimedPeerFp !== actualLocalFp) {
    return {
      valid: false,
      reason: "peer_fingerprint_mismatch",
      details: { actualLocalFp, claimedPeerFp },
    };
  }

  const pubKey = String(frame.pubKey || "").trim();
  let pubBytes;
  let sigBytes;
  try {
    pubBytes = fromBase64Url(pubKey);
    sigBytes = fromBase64Url(sig);
  } catch {
    return { valid: false, reason: "malformed_key_or_sig" };
  }
  if (pubBytes.length !== 32 || sigBytes.length !== 64) {
    return { valid: false, reason: "invalid_key_or_sig_length" };
  }

  // Verify Ed25519 signature over canonical DTLS transcript
  let verified = false;
  try {
    const key = await crypto.subtle.importKey("raw", pubBytes, { name: "Ed25519" }, false, ["verify"]);
    const msg = textEncoder.encode(buildDtlsBindPayload(linkId, claimedNodeFp, claimedPeerFp));
    verified = await crypto.subtle.verify({ name: "Ed25519" }, key, sigBytes, msg);
  } catch (err) {
    return { valid: false, reason: "crypto_error", details: err?.message };
  }

  if (!verified) {
    return { valid: false, reason: "signature_mismatch" };
  }

  // Check against explicitly paired key OR stored pin
  const pinned = String(expectedPubKey || "").trim() || getPinnedNodePubKey(linkId, storage);
  let pinStatus = "matched";
  if (pinned) {
    if (pinned !== pubKey) {
      return {
        valid: false,
        reason: "pinned_key_mismatch",
        details: { expected: pinned, received: pubKey },
      };
    }
  } else if (allowTofu) {
    pinNodePubKey(linkId, pubKey, { alg, source: "tofu", storage });
    pinStatus = "tofu_pinned";
  } else {
    return { valid: false, reason: "unpinned_node" };
  }

  const pubKeyHash = await computePubKeyHash(alg, pubKey);
  return {
    valid: true,
    pubKey,
    pubKeyHash,
    nodeFp: claimedNodeFp,
    peerFp: claimedPeerFp,
    pinStatus,
  };
}
