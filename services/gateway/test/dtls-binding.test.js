import test from "node:test";
import assert from "node:assert/strict";
import { toBase64Url } from "../core/crypto.js";
import {
  buildDtlsBindPayload,
  clearNodePubKeyPin,
  extractDtlsFingerprint,
  getPinnedNodePubKey,
  pinNodePubKey,
  verifyDtlsBinding,
} from "../../../web/src/lib/dtls-binding.js";

function createMemoryStorage() {
  const m = new Map();
  return {
    getItem: (k) => (m.has(k) ? m.get(k) : null),
    setItem: (k, v) => m.set(k, String(v)),
    removeItem: (k) => m.delete(k),
  };
}

const NODE_FP = "sha-256 11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00";
const PEER_FP = "sha-256 AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99";
const MITM_FP = "sha-256 DE:AD:BE:EF:00:11:22:33:44:55:66:77:88:99:AA:BB:CC:DD:EE:FF:00:11:22:33:44:55:66:77:88:99:AA:BB";

const LOCAL_SDP = `v=0\r\no=- 1 2 IN IP4 127.0.0.1\r\na=fingerprint:${PEER_FP}\r\n`;
const REMOTE_SDP = `v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\na=fingerprint:${NODE_FP}\r\n`;
const MITM_REMOTE_SDP = `v=0\r\no=- 2 2 IN IP4 127.0.0.1\r\na=fingerprint:${MITM_FP}\r\n`;

async function makeNodeKey() {
  const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
  const pubKey = toBase64Url(new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey)));
  return { pubKey, privateKey: pair.privateKey };
}

async function signBind(nodeKey, linkId, nodeFp, peerFp) {
  const msg = new TextEncoder().encode(buildDtlsBindPayload(linkId, nodeFp, peerFp));
  const sig = await crypto.subtle.sign({ name: "Ed25519" }, nodeKey.privateKey, msg);
  return {
    type: "dtls_bind",
    v: 1,
    linkId,
    alg: "ed25519",
    pubKey: nodeKey.pubKey,
    nodeFp,
    peerFp,
    sig: toBase64Url(new Uint8Array(sig)),
  };
}

test("DTLS fingerprint extraction normalizes casing and whitespace", () => {
  assert.equal(
    extractDtlsFingerprint("v=0\r\na=fingerprint:SHA-256 aa:bb:cc:dd\r\n"),
    "sha-256 AA:BB:CC:DD"
  );
});

test("DTLS channel binding verifies valid Ed25519 proof, pins via TOFU, and blocks signaling MITM", async () => {
  const storage = createMemoryStorage();
  const realNode = await makeNodeKey();
  const mitmNode = await makeNodeKey();

  const validFrame = await signBind(realNode, "home-nas-01", NODE_FP, PEER_FP);

  // 1. First connect pins key (TOFU)
  const r1 = await verifyDtlsBinding({
    frame: validFrame,
    expectedLinkId: "home-nas-01",
    localSdp: LOCAL_SDP,
    remoteSdp: REMOTE_SDP,
    storage,
  });
  assert.equal(r1.valid, true);
  assert.equal(r1.pinStatus, "tofu_pinned");
  assert.equal(getPinnedNodePubKey("home-nas-01", storage), realNode.pubKey);

  // 2. Subsequent connect matches pinned key
  const r2 = await verifyDtlsBinding({
    frame: validFrame,
    expectedLinkId: "home-nas-01",
    localSdp: LOCAL_SDP,
    remoteSdp: REMOTE_SDP,
    storage,
  });
  assert.equal(r2.valid, true);
  assert.equal(r2.pinStatus, "matched");

  // 3. Signaling server swaps remote DTLS fingerprint in SDP -> rejected!
  const rMitmFp = await verifyDtlsBinding({
    frame: validFrame,
    expectedLinkId: "home-nas-01",
    localSdp: LOCAL_SDP,
    remoteSdp: MITM_REMOTE_SDP,
    storage,
  });
  assert.equal(rMitmFp.valid, false);
  assert.equal(rMitmFp.reason, "node_fingerprint_mismatch");

  // 4. MITM signs swapped fingerprint with its own key -> blocked by pinned key!
  const mitmFrame = await signBind(mitmNode, "home-nas-01", MITM_FP, PEER_FP);
  const rMitmKey = await verifyDtlsBinding({
    frame: mitmFrame,
    expectedLinkId: "home-nas-01",
    localSdp: LOCAL_SDP,
    remoteSdp: MITM_REMOTE_SDP,
    storage,
  });
  assert.equal(rMitmKey.valid, false);
  assert.equal(rMitmKey.reason, "pinned_key_mismatch");

  // 5. Explicit pre-pinning at pairing works with allowTofu=false
  clearNodePubKeyPin("home-nas-01", storage);
  pinNodePubKey("home-nas-01", realNode.pubKey, { source: "pairing", storage });
  const rStrict = await verifyDtlsBinding({
    frame: validFrame,
    expectedLinkId: "home-nas-01",
    localSdp: LOCAL_SDP,
    remoteSdp: REMOTE_SDP,
    allowTofu: false,
    storage,
  });
  assert.equal(rStrict.valid, true);
  assert.equal(rStrict.pinStatus, "matched");
});
