import test from "node:test";
import assert from "node:assert/strict";
import { buildIceConfig } from "../core/ice.js";
import { signChallenge, toBase64Url } from "../core/crypto.js";
import { DirectSignalingHub } from "../cloudflare/src/signaling-do.js";

/**
 * Minimal in-memory SQLite + Hibernatable WebSocket shim mimicking Cloudflare DurableObjectState.
 */
function createMockSql() {
  const tables = {
    key_pins: new Map(),
    public_shares: new Map(),
    did_vault: new Map(),
  };
  return {
    exec(query, ...params) {
      const q = query.trim().replace(/\s+/g, " ");
      if (q.startsWith("CREATE TABLE")) {
        return { toArray: () => [] };
      }
      if (q.startsWith("SELECT pub_key_hash FROM key_pins WHERE link_id = ?")) {
        const row = tables.key_pins.get(params[0]);
        return { toArray: () => (row ? [{ pub_key_hash: row.pub_key_hash }] : []) };
      }
      if (q.startsWith("INSERT INTO key_pins")) {
        const [link_id, pub_key_hash, alg, pub_key, updated_at] = params;
        const prev = tables.key_pins.get(link_id);
        tables.key_pins.set(link_id, prev ? { ...prev, updated_at } : { link_id, pub_key_hash, alg, pub_key, updated_at });
        return { toArray: () => [] };
      }
      if (q.startsWith("SELECT token, title")) {
        const row = tables.public_shares.get(params[0]);
        return { toArray: () => (row ? [row] : []) };
      }
      if (q.startsWith("INSERT INTO public_shares")) {
        const [token, title, description, cover_data, mime_type, link_id, owner_pub_hash, updated_at] = params;
        tables.public_shares.set(token, { token, title, description, cover_data, mime_type, link_id, owner_pub_hash, updated_at });
        return { toArray: () => [] };
      }
      if (q.startsWith("DELETE FROM public_shares WHERE token = ?")) {
        tables.public_shares.delete(params[0]);
        return { toArray: () => [] };
      }
      if (q.startsWith("SELECT vault_key, ciphertext")) {
        const row = tables.did_vault.get(params[0]);
        return { toArray: () => (row ? [row] : []) };
      }
      if (q.startsWith("INSERT INTO did_vault")) {
        const [vault_key, ciphertext, owner_pub_hash, updated_at] = params;
        tables.did_vault.set(vault_key, { vault_key, ciphertext, owner_pub_hash, updated_at });
        return { toArray: () => [] };
      }
      throw new Error(`Unhandled mock SQL query: ${q}`);
    },
  };
}

function createMockWebSocketPairCtor() {
  return class MockWebSocketPair {
    constructor() {
      const makeEnd = () => ({
        _attachment: null,
        sent: [],
        closed: null,
        serializeAttachment(v) {
          this._attachment = JSON.parse(JSON.stringify(v));
        },
        deserializeAttachment() {
          return this._attachment ? JSON.parse(JSON.stringify(this._attachment)) : null;
        },
        send(data) {
          this.sent.push(data);
        },
        close(code = 1000, reason = "") {
          this.closed = { code, reason };
        },
      });
      this[0] = makeEnd();
      this[1] = makeEnd();
    }
  };
}

function createMockDoContext() {
  const sockets = new Set();
  const sql = createMockSql();
  let autoResp = null;
  return {
    sockets,
    storage: { sql },
    setWebSocketAutoResponse(pair) {
      autoResp = pair;
    },
    getAutoResponse() {
      return autoResp;
    },
    acceptWebSocket(ws) {
      sockets.add(ws);
      const origClose = ws.close.bind(ws);
      ws.close = (code, reason) => {
        origClose(code, reason);
        sockets.delete(ws);
      };
    },
    getWebSockets() {
      return [...sockets];
    },
  };
}

async function generateEd25519Identity() {
  const pair = await crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
  const rawPub = new Uint8Array(await crypto.subtle.exportKey("raw", pair.publicKey));
  return { alg: "ed25519", pubKey: toBase64Url(rawPub), privateKey: pair.privateKey };
}

test("buildIceConfig supports Cloudflare Calls TURN and falls back cleanly on error", async () => {
  const okCfg = await buildIceConfig(
    {
      CLOUDFLARE_TURN_TOKEN_ID: "cf-key-123",
      CLOUDFLARE_TURN_API_TOKEN: "cf-secret-xyz",
      TURN_HOST: "fallback.direct",
      TURN_SECRET: "coturn-secret",
    },
    {
      ttl: 1800,
      fetchImpl: async (url, init) => {
        assert.match(url, /rtc\.live\.cloudflare\.com\/v1\/turn\/keys\/cf-key-123/);
        assert.equal(init.headers.Authorization, "Bearer cf-secret-xyz");
        return new Response(
          JSON.stringify({
            iceServers: [
              {
                urls: ["turn:turn.cloudflare.com:3478?transport=udp"],
                username: "cf-user",
                credential: "cf-pass",
              },
            ],
          }),
          { status: 200, headers: { "Content-Type": "application/json" } }
        );
      },
    }
  );
  assert.equal(okCfg.provider, "cloudflare-turn");
  assert.equal(okCfg.iceServers.length, 2);
  assert.equal(okCfg.iceServers[1].username, "cf-user");

  // Fallback to coturn-hmac if Cloudflare API fails
  const fbCfg = await buildIceConfig(
    {
      CLOUDFLARE_TURN_TOKEN_ID: "cf-key-123",
      CLOUDFLARE_TURN_API_TOKEN: "cf-secret-xyz",
      TURN_HOST: "fallback.direct",
      TURN_SECRET: "coturn-secret",
    },
    {
      fetchImpl: async () => new Response("upstream error", { status: 503 }),
    }
  );
  assert.equal(fbCfg.provider, "coturn-hmac");
  assert.match(fbCfg.iceServers[1].urls[0], /fallback\.direct/);
});

test("DirectSignalingHub Cloudflare DO: Hibernation WS signaling, SQLite key pinning, Edge OG shares & E2EE vault", async () => {
  const ctx = createMockDoContext();
  const MockPair = createMockWebSocketPairCtor();
  const env = {
    GATEWAY_ID: "cf-test.direct",
    __WebSocketPair: MockPair,
    __Response: class MockUpgradeResponse {
      constructor(body, init) {
        this.status = init?.status ?? 200;
        this.webSocket = init?.webSocket ?? null;
      }
    },
    ASSETS: {
      async fetch() {
        return new Response("<html><head><title>Direct</title></head><body>SPA</body></html>", { status: 200 });
      },
    },
  };
  const hub = new DirectSignalingHub(ctx, env);

  // 1. Health + Manifest
  const hRes = await hub.fetch(new Request("https://cf-test.direct/health"));
  const hJson = await hRes.json();
  assert.equal(hJson.ok, true);
  assert.equal(hJson.runtime, "cloudflare-do");

  const mRes = await hub.fetch(new Request("https://cf-test.direct/.well-known/direct-gateway.json"));
  const mJson = await mRes.json();
  assert.equal(mJson.schema, 2);
  assert.equal(mJson.features.dtlsChannelBinding, true);
  assert.equal(mJson.features.edgeShareOg, true);

  // 2. Connect & register nodeA + webB over Hibernatable WebSocket
  const nodeId = await generateEd25519Identity();
  const webId = await generateEd25519Identity();
  const attackerId = await generateEd25519Identity();

  const upgradeNode = await hub.fetch(
    new Request("https://cf-test.direct/ws/signaling?linkId=home-nas-01", {
      headers: { Upgrade: "websocket", "CF-Connecting-IP": "203.0.113.10" },
    })
  );
  assert.equal(upgradeNode.status, 101);
  const wsNode = ctx.getWebSockets()[0];
  const chNode = JSON.parse(wsNode.sent.shift());
  assert.equal(chNode.type, "challenge");

  const sigNode = await signChallenge({
    alg: "ed25519",
    privateKey: nodeId.privateKey,
    nonce: chNode.nonce,
    linkId: "home-nas-01",
    ts: chNode.ts,
  });
  await hub.webSocketMessage(
    wsNode,
    JSON.stringify({
      type: "register",
      linkId: "home-nas-01",
      alg: "ed25519",
      pubKey: nodeId.pubKey,
      sig: sigNode,
      role: "node",
      discoverable: true,
      meta: { name: "Home NAS" },
    })
  );
  const regNode = JSON.parse(wsNode.sent.shift());
  assert.equal(regNode.type, "registered");

  // 3. Anti-hijack key pinning rejects attacker trying to claim home-nas-01
  await hub.fetch(
    new Request("https://cf-test.direct/ws/signaling?linkId=home-nas-01", {
      headers: { Upgrade: "websocket" },
    })
  );
  const wsAttacker = ctx.getWebSockets().find((s) => s !== wsNode);
  const chAtt = JSON.parse(wsAttacker.sent.shift());
  const sigAtt = await signChallenge({
    alg: "ed25519",
    privateKey: attackerId.privateKey,
    nonce: chAtt.nonce,
    linkId: "home-nas-01",
    ts: chAtt.ts,
  });
  await hub.webSocketMessage(
    wsAttacker,
    JSON.stringify({
      type: "register",
      linkId: "home-nas-01",
      alg: "ed25519",
      pubKey: attackerId.pubKey,
      sig: sigAtt,
      role: "node",
    })
  );
  assert.equal(wsAttacker.closed?.code, 4003);

  // 4. Nearby discovery on same public IP
  const nearbyRes = await hub.fetch(
    new Request("https://cf-test.direct/api/devices/nearby", {
      headers: { "CF-Connecting-IP": "203.0.113.10" },
    })
  );
  const nearbyJson = await nearbyRes.json();
  assert.equal(nearbyJson.devices.length, 1);
  assert.equal(nearbyJson.devices[0].linkId, "home-nas-01");

  // 5. Connect webB & relay SDP offer to home-nas-01
  await hub.fetch(
    new Request("https://cf-test.direct/ws/signaling?linkId=browser-01", {
      headers: { Upgrade: "websocket" },
    })
  );
  const wsWeb = ctx.getWebSockets().find((s) => s !== wsNode);
  const chWeb = JSON.parse(wsWeb.sent.shift());
  const sigWeb = await signChallenge({
    alg: "ed25519",
    privateKey: webId.privateKey,
    nonce: chWeb.nonce,
    linkId: "browser-01",
    ts: chWeb.ts,
  });
  await hub.webSocketMessage(
    wsWeb,
    JSON.stringify({
      type: "register",
      linkId: "browser-01",
      alg: "ed25519",
      pubKey: webId.pubKey,
      sig: sigWeb,
      role: "web",
    })
  );
  assert.equal(JSON.parse(wsWeb.sent.shift()).type, "registered");

  await hub.webSocketMessage(
    wsWeb,
    JSON.stringify({
      type: "offer",
      to: "home-nas-01",
      tunnelId: "tun-42",
      payload: { type: "offer", sdp: "v=0\r\na=fingerprint:sha-256 AA:BB\r\n" },
    })
  );
  const relayed = JSON.parse(wsNode.sent.shift());
  assert.equal(relayed.type, "offer");
  assert.equal(relayed.from, "browser-01");
  assert.equal(relayed.tunnelId, "tun-42");

  // 6. Edge OpenGraph /shared/:token publish + HTML preview + ?preview=1 binary image + owner guard
  const shareTs = Date.now();
  const shareSig = await signChallenge({
    alg: "ed25519",
    privateKey: nodeId.privateKey,
    nonce: "share:winter-album-99",
    linkId: "home-nas-01",
    ts: shareTs,
  });
  const fakePngB64 = Buffer.from([0x89, 0x50, 0x4e, 0x47]).toString("base64");
  const putShareRes = await hub.fetch(
    new Request("https://cf-test.direct/api/share-meta", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: "winter-album-99",
        linkId: "home-nas-01",
        title: "Alpine Photos <2026>",
        description: "Shared P2P album",
        coverData: `data:image/png;base64,${fakePngB64}`,
        mimeType: "image/png",
        alg: "ed25519",
        pubKey: nodeId.pubKey,
        sig: shareSig,
        ts: shareTs,
      }),
    })
  );
  assert.equal(putShareRes.status, 200);

  const ogRes = await hub.fetch(new Request("https://cf-test.direct/shared/winter-album-99"));
  const ogHtml = await ogRes.text();
  assert.match(ogHtml, /og:title" content="Alpine Photos &lt;2026&gt;"/);
  assert.match(ogHtml, /og:image" content="https:\/\/cf-test\.direct\/shared\/winter-album-99\?preview=1"/);

  const prevRes = await hub.fetch(new Request("https://cf-test.direct/shared/winter-album-99?preview=1"));
  assert.equal(prevRes.status, 200);
  assert.equal(prevRes.headers.get("Content-Type"), "image/png");
  const prevBytes = new Uint8Array(await prevRes.arrayBuffer());
  assert.deepEqual([...prevBytes], [0x89, 0x50, 0x4e, 0x47]);

  // Attacker cannot overwrite someone else's share
  const badShareSig = await signChallenge({
    alg: "ed25519",
    privateKey: attackerId.privateKey,
    nonce: "share:winter-album-99",
    linkId: "home-nas-01",
    ts: shareTs,
  });
  const badShareRes = await hub.fetch(
    new Request("https://cf-test.direct/api/share-meta", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        token: "winter-album-99",
        linkId: "home-nas-01",
        title: "Hijacked",
        alg: "ed25519",
        pubKey: attackerId.pubKey,
        sig: badShareSig,
        ts: shareTs,
      }),
    })
  );
  assert.equal(badShareRes.status, 403);

  // 7. E2EE DID Vault over DO SQLite
  const vTs = Date.now();
  const vSig = await signChallenge({
    alg: "ed25519",
    privateKey: webId.privateKey,
    nonce: "vault:did:alexey:devices",
    linkId: "did:alexey:devices",
    ts: vTs,
  });
  const vPut = await hub.fetch(
    new Request("https://cf-test.direct/api/vault/did:alexey:devices", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        ciphertext: "aesgcm:v1:opaque-ciphertext-blob",
        alg: "ed25519",
        pubKey: webId.pubKey,
        sig: vSig,
        ts: vTs,
      }),
    })
  );
  assert.equal(vPut.status, 200);

  const vGet = await hub.fetch(new Request("https://cf-test.direct/api/vault/did:alexey:devices"));
  const vJson = await vGet.json();
  assert.equal(vJson.ciphertext, "aesgcm:v1:opaque-ciphertext-blob");
});
