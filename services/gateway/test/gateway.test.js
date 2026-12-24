import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import WebSocket from "ws";
import { signChallenge, toBase64Url } from "../core/crypto.js";
import { createNodeGateway } from "../server.js";

async function makeEd25519Key() {
  const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
  const rawPub = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
  return { alg: "ed25519", pubKey: toBase64Url(rawPub), privateKey: pair.privateKey };
}

async function makeEs256Key() {
  const pair = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" },
    true,
    ["sign", "verify"]
  );
  const jwk = await crypto.subtle.exportKey("jwk", pair.publicKey);
  return { alg: "es256", pubKey: `${jwk.x}.${jwk.y}`, privateKey: pair.privateKey };
}

function createMessageQueue(ws) {
  const queue = [];
  const waiters = [];
  ws.on("message", (data) => {
    const str = data.toString("utf8");
    let parsed = str;
    if (str !== "pong") {
      try {
        parsed = JSON.parse(str);
      } catch {}
    }
    if (waiters.length > 0) {
      waiters.shift()(parsed);
    } else {
      queue.push(parsed);
    }
  });
  return {
    next(timeoutMs = 3000) {
      if (queue.length > 0) return Promise.resolve(queue.shift());
      return new Promise((resolve, reject) => {
        const timer = setTimeout(() => reject(new Error("Timed out waiting for WS message")), timeoutMs);
        waiters.push((msg) => {
          clearTimeout(timer);
          resolve(msg);
        });
      });
    },
  };
}

async function connectAndRegister(baseWsUrl, { linkId, key, role = "client", meta = {}, headers = {} }) {
  const url = linkId ? `${baseWsUrl}/ws/signaling?linkId=${encodeURIComponent(linkId)}` : `${baseWsUrl}/ws/signaling`;
  const ws = new WebSocket(url, { headers });
  const q = createMessageQueue(ws);

  const challenge = await q.next();
  assert.equal(challenge.type, "challenge");

  const effectiveLinkId = challenge.linkId;
  const sig = await signChallenge({
    alg: key.alg,
    privateKey: key.privateKey,
    nonce: challenge.nonce,
    linkId: effectiveLinkId,
    ts: challenge.ts,
  });

  ws.send(
    JSON.stringify({
      type: "register",
      linkId: effectiveLinkId,
      alg: key.alg,
      pubKey: key.pubKey,
      sig,
      role,
      meta,
    })
  );

  const reply = await q.next();
  return { ws, q, challenge, reply, linkId: effectiveLinkId };
}

test("Node self-hosted gateway E2E: HTTP API, SPA hosting, WS signaling, key pinning, rooms, nearby", async () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "direct-gw-node-test-"));
  const staticDir = path.join(tmpDir, "dist");
  fs.mkdirSync(path.join(staticDir, "assets"), { recursive: true });
  fs.writeFileSync(path.join(staticDir, "index.html"), "<!doctype html><html>SPA_ROOT</html>");
  fs.writeFileSync(path.join(staticDir, "sw.js"), "// sw");
  fs.writeFileSync(path.join(staticDir, "assets", "app.1234.js"), "console.log('ok');");

  const pinsFile = path.join(tmpDir, "pins.json");
  const gw = createNodeGateway({
    staticDir,
    keyPinsFile: pinsFile,
    config: {
      GATEWAY_ID: "selfhosted.test",
      GATEWAY_ORIGIN: "https://selfhosted.test",
      BRAND_NAME: "Test Self-Hosted",
      TURN_HOST: "turn.selfhosted.test",
      TURN_SECRET: "unit-test-secret",
      PUBLIC_AI_NODE_LINK_ID: "ai-node-01",
      PUBLIC_AI_NODE_NAME: "Local AI",
    },
  });

  const addr = await gw.listen(0, "127.0.0.1");
  const httpBase = `http://127.0.0.1:${addr.port}`;
  const wsBase = `ws://127.0.0.1:${addr.port}`;

  try {
    // 1. /health + /.well-known/direct-gateway.json + /api/ice-config
    const health = await (await fetch(`${httpBase}/health`)).json();
    assert.equal(health.ok, true);
    assert.equal(health.runtime, "node");
    assert.equal(health.gatewayId, "selfhosted.test");

    const manifest = await (await fetch(`${httpBase}/.well-known/direct-gateway.json`)).json();
    assert.equal(manifest.schema, 2);
    assert.equal(manifest.brandName, "Test Self-Hosted");
    assert.equal(manifest.signalingUrls[0], "wss://selfhosted.test/ws/signaling");

    const ice = await (
      await fetch(`${httpBase}/api/ice-config`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ peerId: "browser-1", ttl: 600 }),
      })
    ).json();
    assert.equal(ice.provider, "coturn-hmac");
    assert.equal(ice.iceServers.length, 2);

    // 2. SPA static hosting + Cache-Control + SPA fallback
    const spaRoute = await fetch(`${httpBase}/p2p/abc123/Documents/file.pdf`);
    assert.equal(spaRoute.status, 200);
    assert.match(await spaRoute.text(), /SPA_ROOT/);

    const swResp = await fetch(`${httpBase}/sw.js`);
    assert.equal(swResp.headers.get("cache-control"), "no-cache");

    const assetResp = await fetch(`${httpBase}/assets/app.1234.js`);
    assert.match(assetResp.headers.get("cache-control"), /immutable/);

    // 3. Register C++ node (Ed25519) + Browser client (ES256 GunDB format)
    const nodeKey = await makeEd25519Key();
    const browserKey = await makeEs256Key();
    const attackerKey = await makeEd25519Key();

    const nodeConn = await connectAndRegister(wsBase, {
      linkId: "ai-node-01",
      key: nodeKey,
      role: "node",
      meta: { name: "Beelink NAS", version: "3.1.5" },
      headers: { "X-Forwarded-For": "203.0.113.42" },
    });
    assert.equal(nodeConn.reply.type, "registered");
    assert.equal(nodeConn.reply.linkId, "ai-node-01");

    // 4. Verify /api/ai-node reports legacy-compatible online shape, /api/devices, and /api/devices/nearby + /api/my-nearby
    const aiResp = await (await fetch(`${httpBase}/api/ai-node`, { method: "POST" })).json();
    assert.equal(aiResp.status, "ok");
    assert.equal(aiResp.aiNode.linkID, "ai-node-01");
    assert.equal(aiResp.aiNode.online, true);
    assert.equal(aiResp.aiNode.status, "online");
    assert.equal(aiResp.aiNode.type, "ai-node");
    assert.deepEqual(aiResp.aiNode.capabilities, ["chat"]);
    assert.equal(aiResp.aiNode.name, "Beelink NAS");

    const devicesResp = await (
      await fetch(`${httpBase}/api/devices`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ linkIds: ["ai-node-01", "offline-node"] }),
      })
    ).json();
    assert.equal(devicesResp.status, "ok");
    assert.equal(devicesResp.devices.length, 1);
    assert.equal(devicesResp.devices[0].linkID, "ai-node-01");

    const myNearby = await (
      await fetch(`${httpBase}/api/my-nearby`, {
        headers: { "X-Forwarded-For": "203.0.113.42" },
      })
    ).json();
    assert.equal(myNearby.status, "ok");
    assert.equal(myNearby.devices.length, 1);

    const restResp = await (await fetch(`${httpBase}/rest`, { method: "POST" })).json();
    assert.equal(restResp.status, "ok");

    const nearbySame = await (
      await fetch(`${httpBase}/api/devices/nearby`, {
        headers: { "X-Forwarded-For": "203.0.113.42" },
      })
    ).json();
    assert.equal(nearbySame.devices.length, 1);
    assert.equal(nearbySame.devices[0].linkId, "ai-node-01");

    const nearbyOther = await (
      await fetch(`${httpBase}/api/devices/nearby`, {
        headers: { "X-Forwarded-For": "198.51.100.7" },
      })
    ).json();
    assert.equal(nearbyOther.devices.length, 0);

    // 5. Connect browser client & test Offer/Answer relay + spoofed `from` protection
    const browserConn = await connectAndRegister(wsBase, {
      linkId: "browser-client-1",
      key: browserKey,
      role: "web",
      meta: { name: "Chrome" },
    });
    assert.equal(browserConn.reply.type, "registered");

    browserConn.ws.send(
      JSON.stringify({
        type: "offer",
        from: "spoofed-admin",
        to: "ai-node-01",
        tunnelId: "tun-42",
        payload: { sdp: "v=0-offer" },
      })
    );
    const relayedOffer = await nodeConn.q.next();
    assert.equal(relayedOffer.type, "offer");
    assert.equal(relayedOffer.from, "browser-client-1");
    assert.equal(relayedOffer.tunnelId, "tun-42");
    assert.equal(relayedOffer.payload.sdp, "v=0-offer");

    // Peer offline notice
    browserConn.ws.send(
      JSON.stringify({
        type: "offer",
        to: "nonexistent-node",
        tunnelId: "tun-99",
        payload: {},
      })
    );
    const offlineMsg = await browserConn.q.next();
    assert.equal(offlineMsg.type, "peer_offline");
    assert.equal(offlineMsg.to, "nonexistent-node");

    // 6. Rooms (SliceFS / multi-device) + query_presence + literal "ping" -> "pong"
    nodeConn.ws.send(JSON.stringify({ type: "join", room: "slice:vol-1" }));
    const nodeRoomPeers = await nodeConn.q.next();
    assert.equal(nodeRoomPeers.type, "room_peers");
    assert.equal(nodeRoomPeers.peers.length, 0);

    browserConn.ws.send(JSON.stringify({ type: "join", room: "slice:vol-1" }));
    const browserRoomPeers = await browserConn.q.next();
    assert.equal(browserRoomPeers.type, "room_peers");
    assert.equal(browserRoomPeers.peers.length, 1);
    assert.equal(browserRoomPeers.peers[0].linkId, "ai-node-01");

    const joinedNotice = await nodeConn.q.next();
    assert.equal(joinedNotice.type, "peer_joined");
    assert.equal(joinedNotice.peer.linkId, "browser-client-1");

    // Presence query
    browserConn.ws.send(
      JSON.stringify({ type: "query_presence", linkIds: ["ai-node-01", "missing-node"] })
    );
    const presence = await browserConn.q.next();
    assert.equal(presence.type, "presence");
    assert.equal(presence.statuses["ai-node-01"].online, true);
    assert.equal(presence.statuses["missing-node"].online, false);

    // Zero-wakeup literal ping -> pong
    browserConn.ws.send("ping");
    assert.equal(await browserConn.q.next(), "pong");

    // 6.5 Legacy HTTP signaling compat bridge: old mobile client (HTTP /api/signaling) <-> WS v2 Node
    const signinResp = await (
      await fetch(`${httpBase}/signin`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ action: "signin", device_key: "mobkey123", remember: true }),
      })
    ).json();
    assert.equal(signinResp.status, "ok");

    const legacyOfferResp = await (
      await fetch(`${httpBase}/api/signaling`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          linkID: "ai-node-01",
          ID: "legacy-tun-1",
          kind: "offer",
          payload: Buffer.from("v=0-legacy-offer").toString("base64"),
          senderId: "old-ios-app",
          token: "mobkey123",
        }),
      })
    ).json();
    assert.equal(legacyOfferResp.status, "ok");

    const nodeReceivedLegacyOffer = await nodeConn.q.next();
    assert.equal(nodeReceivedLegacyOffer.type, "offer");
    assert.equal(nodeReceivedLegacyOffer.from, "old-ios-app");
    assert.equal(nodeReceivedLegacyOffer.tunnelId, "legacy-tun-1");
    assert.equal(nodeReceivedLegacyOffer.payload.sdp, "v=0-legacy-offer");

    // WS v2 Node sends answer back -> queued for legacy mobile poll
    nodeConn.ws.send(
      JSON.stringify({
        type: "answer",
        to: "old-ios-app",
        tunnelId: "legacy-tun-1",
        payload: { sdp: "v=0-node-answer", type: "answer" },
      })
    );
    await new Promise((r) => setTimeout(r, 30));

    const pollResp = await (
      await fetch(`${httpBase}/api/signaling`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          linkID: "ai-node-01",
          ID: "legacy-tun-1",
          kind: "poll",
          senderId: "old-ios-app",
          token: "mobkey123",
        }),
      })
    ).json();
    assert.equal(pollResp.status, "ok");
    assert.equal(pollResp.signals.length, 1);
    assert.equal(pollResp.signals[0].kind, "answer");
    assert.equal(Buffer.from(pollResp.signals[0].payload, "base64").toString("utf8"), "v=0-node-answer");

    // Legacy offer to offline target returns status:"error"
    const legacyOffline = await (
      await fetch(`${httpBase}/api/signaling`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          linkID: "offline-node",
          ID: "legacy-tun-2",
          kind: "offer",
          payload: Buffer.from("v=0").toString("base64"),
          senderId: "old-ios-app",
          token: "mobkey123",
        }),
      })
    ).json();
    assert.equal(legacyOffline.status, "error");

    // 7. Anti-hijack key pinning: attacker tries to register "ai-node-01" -> rejected (4003)
    const hijackAttempt = await connectAndRegister(wsBase, {
      linkId: "ai-node-01",
      key: attackerKey,
      role: "node",
    });
    assert.equal(hijackAttempt.reply.type, "error");
    assert.equal(hijackAttempt.reply.code, "link_id_bound");
    hijackAttempt.ws.close();

    // Disconnect node -> browser receives peer_left and nearby becomes empty
    nodeConn.ws.close();
    const leftNotice = await browserConn.q.next();
    assert.equal(leftNotice.type, "peer_left");
    assert.equal(leftNotice.linkId, "ai-node-01");

    const nearbyAfterClose = await (
      await fetch(`${httpBase}/api/devices/nearby`, {
        headers: { "X-Forwarded-For": "203.0.113.42" },
      })
    ).json();
    assert.equal(nearbyAfterClose.devices.length, 0);

    // Verify key pins persisted on disk
    assert.equal(fs.existsSync(pinsFile), true);

    browserConn.ws.close();
  } finally {
    await gw.close();
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});
