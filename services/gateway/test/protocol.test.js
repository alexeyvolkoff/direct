import test from "node:test";
import assert from "node:assert/strict";
import {
  normalizePublicKey,
  randomNonce,
  signChallenge,
  toBase64Url,
  verifyChallengeSignature,
} from "../core/crypto.js";
import { buildIceConfig, generateCoturnIceServers } from "../core/ice.js";
import { buildGatewayManifest } from "../core/manifest.js";

async function generateEd25519Identity() {
  const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
  const rawPub = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
  return { alg: "ed25519", pubKey: toBase64Url(rawPub), privateKey: pair.privateKey };
}

async function generateEs256Identity() {
  const pair = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" },
    true,
    ["sign", "verify"]
  );
  const jwk = await crypto.subtle.exportKey("jwk", pair.publicKey);
  const rawPub = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
  return {
    alg: "es256",
    seaPubKey: `${jwk.x}.${jwk.y}`,
    rawPubKey: toBase64Url(rawPub),
    privateKey: pair.privateKey,
  };
}

test("Ed25519 challenge-response verify succeeds and rejects tampered payload", async () => {
  const id = await generateEd25519Identity();
  const nonce = randomNonce(32);
  const linkId = "node-ed25519-01";
  const ts = Date.now();

  const sig = await signChallenge({ alg: "ed25519", privateKey: id.privateKey, nonce, linkId, ts });
  const ok = await verifyChallengeSignature({ alg: "ed25519", pubKey: id.pubKey, sig, nonce, linkId, ts });
  assert.equal(ok.valid, true);
  assert.equal(ok.pubKeyHash.length, 16);

  const badLink = await verifyChallengeSignature({
    alg: "ed25519",
    pubKey: id.pubKey,
    sig,
    nonce,
    linkId: "other-node",
    ts,
  });
  assert.equal(badLink.valid, false);
});

test("ES256 supports both GunDB SEA x.y and raw SEC1 keys with identical pubKeyHash", async () => {
  const id = await generateEs256Identity();
  const nonce = randomNonce(32);
  const linkId = "browser-es256-01";
  const ts = Date.now();

  const normSea = normalizePublicKey("es256", id.seaPubKey);
  const normRaw = normalizePublicKey("es256", id.rawPubKey);
  assert.equal(normSea.normalized, normRaw.normalized);

  const sig = await signChallenge({ alg: "es256", privateKey: id.privateKey, nonce, linkId, ts });
  const resSea = await verifyChallengeSignature({ alg: "es256", pubKey: id.seaPubKey, sig, nonce, linkId, ts });
  const resRaw = await verifyChallengeSignature({ alg: "es256", pubKey: id.rawPubKey, sig, nonce, linkId, ts });

  assert.equal(resSea.valid, true);
  assert.equal(resRaw.valid, true);
  assert.equal(resSea.pubKeyHash, resRaw.pubKeyHash);
});

test("ICE config supports coturn HMAC-SHA1, static fallback, and STUN-only", async () => {
  const coturn = await generateCoturnIceServers({
    host: "turn.example.com",
    port: 3478,
    tlsPort: 5349,
    secret: "super-secret",
    peerId: "node123",
    ttl: 1800,
    nowSec: 1700000000,
  });
  assert.equal(coturn.username, "1700001800:node123");
  assert.ok(coturn.credential.length >= 20);
  assert.equal(coturn.urls.length, 3);

  const hmacIce = await buildIceConfig({
    TURN_HOST: "turn.example.com",
    TURN_SECRET: "super-secret",
  });
  assert.equal(hmacIce.provider, "coturn-hmac");
  assert.equal(hmacIce.iceServers.length, 2);

  const stunOnly = await buildIceConfig({});
  assert.equal(stunOnly.provider, "stun-only");
  assert.equal(stunOnly.iceServers.length, 1);
});

test("buildGatewayManifest produces schema 2 manifest with signalingUrls", () => {
  const manifest = buildGatewayManifest({
    GATEWAY_ID: "disk.direct",
    GATEWAY_ORIGIN: "https://disk.direct",
    SIGNALING_URLS: "wss://disk.direct/ws/signaling,wss://mirror.disk.direct/ws/signaling",
  });
  assert.equal(manifest.schema, 2);
  assert.deepEqual(manifest.signalingUrls, [
    "wss://disk.direct/ws/signaling",
    "wss://mirror.disk.direct/ws/signaling",
  ]);
  assert.equal(manifest.features.signalingV2, true);
  assert.equal(manifest.iceConfigUrl, "https://disk.direct/api/ice-config");
});
