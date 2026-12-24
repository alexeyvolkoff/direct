# Direct Gateway v2 Protocol Specification

Version: `2.0.0`
Transport: Single port `443` (HTTPS + WSS behind TLS proxy). No legacy ports (`9000`, `9010`, `9988`).

This specification defines the open HTTP and WebSocket contract implemented by the self-hosted Direct Gateway v2 (`services/gateway/`).

---

## 1. HTTP Contract

All API endpoints return `application/json; charset=utf-8` and support CORS (`Access-Control-Allow-Origin: *` or configured origins) for cross-origin / Capacitor mobile / custom gateway clients.

### 1.1 `GET /health`
Health probe for load balancers, Docker healthchecks, and mirror failover probes.

Response `200 OK`:
```json
{
  "ok": true,
  "protocol": "direct-gw-v2",
  "version": "2.0.0",
  "runtime": "node",
  "gatewayId": "disk.direct",
  "ts": 1766047200000
}
```

### 1.2 `GET /.well-known/direct-gateway.json`
Gateway discovery manifest consumed by `web/src/lib/gateway-config.js` and native clients.

Response `200 OK` (`Cache-Control: no-cache`):
```json
{
  "schema": 2,
  "id": "disk.direct",
  "brandName": "Disk Direct",
  "shortName": "Disk Direct",
  "origin": "https://disk.direct",
  "signalingUrls": [
    "wss://disk.direct/ws/signaling",
    "wss://mirror.disk.direct/ws/signaling"
  ],
  "iceConfigUrl": "https://disk.direct/api/ice-config",
  "hubUrl": "https://disk.direct:8765",
  "relayWsUrl": "wss://disk.direct:8765/gun",
  "turnHost": "disk.direct",
  "features": {
    "signalingV2": true,
    "rooms": true,
    "nearby": true,
    "dynamicIce": true
  },
  "skin": {
    "preset": "cool-iris",
    "logoDark": "/img/logo.svg",
    "logoLight": "/img/logo-dark.svg",
    "logoAlign": "center",
    "favicon": "/customtheme/onmydisk.svg",
    "tokens": {}
  },
  "mcpPresets": []
}
```

### 1.3 `POST /api/ice-config`
Returns fresh STUN/TURN `RTCIceServer[]` configuration. Replaces legacy hardcoded `turnuser`/`turnpass`.

Request body (optional JSON):
```json
{
  "peerId": "optional-link-id",
  "ttl": 3600
}
```

Response `200 OK` (`Cache-Control: no-store`):
```json
{
  "iceServers": [
    { "urls": ["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302"] },
    {
      "urls": [
        "turn:disk.direct:3478?transport=udp",
        "turn:disk.direct:3478?transport=tcp"
      ],
      "username": "1766050800:peer-id",
      "credential": "<hmac-sha1-base64>"
    }
  ],
  "ttl": 3600,
  "provider": "coturn-hmac"
}
```
Generates time-limited RFC 5389 HMAC-SHA1 credentials (`<expiry>:<peerId>` + `base64(HMAC-SHA1(secret, username))`) for self-hosted `coturn` (`use-auth-secret`).

### 1.4 `GET /api/devices/nearby`
Returns discoverable online storage nodes currently connected from the **same public IP** as the caller. Compatible with `web/src/lib/local-discovery.js`.

- Public IP extraction: `X-Forwarded-For` / `X-Real-IP` (when `TRUST_PROXY=true`) or socket remote address.
- Public IPs are hashed (`SHA-256`) before indexing; raw IPs are never persisted or exposed to clients.

Response `200 OK` (`Cache-Control: no-store`):
```json
{
  "devices": [
    {
      "linkId": "abc1234567",
      "deviceId": "abc1234567",
      "name": "Home NAS",
      "role": "node",
      "user": "",
      "meta": { "version": "3.1.5", "kind": "node" },
      "seenAt": 1766047200000
    }
  ]
}
```

### 1.5 `POST /api/ai-node` (also `GET /api/ai-node`)
Returns the gateway's configured public AI node (if enabled). Backward-compatible with `web/src/lib/ai-node.js`.

Response `200 OK`:
```json
{
  "aiNode": {
    "linkID": "public-ai-link-id",
    "name": "Direct Public AI",
    "online": true
  }
}
```
Returns `{ "aiNode": null }` when no public AI node is configured.

### 1.6 `GET /*` (Static SPA Hosting)
- Serves `web/dist` assets.
- `/sw.js`, `/index.html`, `/.well-known/direct-gateway.json`: `Cache-Control: no-cache`.
- Hashed assets (`/assets/*`): `Cache-Control: public, max-age=31536000, immutable`.
- Unknown non-API/non-file paths return `index.html` (`200 OK`) for SPA client-side routing.

---

## 2. WebSocket Signaling Contract (`WSS /ws/signaling`)

### 2.1 Connection URL
```text
wss://<gateway-host>/ws/signaling?linkId=<peerLinkId>
```
- `linkId` rules: `^[A-Za-z0-9._:-]{4,64}$`.
- If omitted, the gateway generates an ephemeral `eph_<16-hex>` ID and includes it in the initial `challenge` frame.

### 2.2 Challenge-Response Authentication

No cookies or server-side sessions are used. Every peer proves possession of a cryptographic keypair on each WebSocket connect.

**Step 1 — Server sends immediately upon accept:**
```json
{
  "type": "challenge",
  "nonce": "<32-byte base64url>",
  "ts": 1766047200000,
  "linkId": "<assigned-or-requested-linkId>",
  "gatewayId": "disk.direct"
}
```

**Step 2 — Client signs canonical UTF-8 payload:**
```text
direct-gw-v2\n<nonce>\n<linkId>\n<ts>
```
Supported algorithms (`alg`):
- `"ed25519"`: `pubKey` is raw 32-byte Ed25519 public key (base64url); `sig` is 64-byte signature (base64url).
- `"es256"`: ECDSA P-256 + SHA-256. `pubKey` is either GunDB SEA `"<x-b64url>.<y-b64url>"` OR raw 65-byte uncompressed SEC1 (`0x04 || X || Y`, base64url); `sig` is IEEE P1363 raw 64-byte `r || s` (base64url, native WebCrypto format).

Client sends:
```json
{
  "type": "register",
  "linkId": "<linkId>",
  "alg": "ed25519",
  "pubKey": "<base64url>",
  "sig": "<base64url>",
  "role": "node",
  "discoverable": true,
  "meta": {
    "name": "Beelink NAS",
    "kind": "node",
    "version": "3.1.5"
  }
}
```
- `role`: `"node"` | `"web"` | `"client"` | `"tunnel"` (default `"client"`).
- `discoverable`: boolean; when `true` and `role === "node"`, peer is indexed in the caller's hashed-IP nearby room.

**Step 3 — Server verification & Key Pinning:**
- Verifies `linkId` matches connection's `linkId`, `alg` is supported, and `crypto.subtle.verify()` succeeds.
- Computes `pubKeyHash = sha256(alg + ":" + normalizedPubKey).slice(0, 16)`.
- **Anti-hijack Key Pinning**:
  - For non-ephemeral `linkId`s: the first verified `pubKeyHash` is pinned and persisted on disk (`KEY_PINS_FILE`). Any subsequent connection attempting to register the same `linkId` with a different `pubKeyHash` is rejected with `code: "link_id_bound"` and close code `4003`.
  - If the same `pubKeyHash` reconnects while an older socket is still open (e.g. after NAT drop / zombie socket), the old socket is cleanly replaced (closed with `4000 "replaced"`).
  - Unauthenticated sockets that do not complete `register` within `10s` are closed with `4001 "auth_timeout"`.

**Step 4 — Server confirms:**
```json
{
  "type": "registered",
  "linkId": "<linkId>",
  "pubKeyHash": "<16-hex>",
  "gatewayId": "disk.direct",
  "heartbeatMs": 25000
}
```

### 2.3 Signaling Relay Messages

Allowed message types after registration:
- `"open"` — initiate a logical P2P tunnel (`payload` may carry `{ port, service, protocol, callerMeta }`)
- `"offer"` — WebRTC SDP offer (`payload`: `{ sdp, type: "offer" }`)
- `"answer"` — WebRTC SDP answer (`payload`: `{ sdp, type: "answer" }`)
- `"candidate"` — ICE candidate (`payload`: `{ candidate, sdpMid, sdpMLineIndex }`)
- `"done"` — end-of-candidates marker
- `"close"` — close/teardown tunnel notification

Client → Server:
```json
{
  "type": "offer",
  "to": "<targetLinkId>",
  "tunnelId": "<tunnel-uuid>",
  "payload": { "sdp": "v=0...", "type": "offer" }
}
```

Server → Target Peer (server overwrites `from`, `fromPubKeyHash`, `ts`):
```json
{
  "type": "offer",
  "from": "<senderLinkId>",
  "fromPubKeyHash": "<16-hex>",
  "to": "<targetLinkId>",
  "tunnelId": "<tunnel-uuid>",
  "ts": 1766047200123,
  "payload": { "sdp": "v=0...", "type": "offer" }
}
```

If target is not connected, Server → Sender:
```json
{
  "type": "peer_offline",
  "to": "<targetLinkId>",
  "tunnelId": "<tunnel-uuid>"
}
```

### 2.4 Rooms & Presence (Multi-Device & SliceFS Swarm Discovery)

Rooms are lightweight ephemeral peer sets identified by `room` (`^[A-Za-z0-9._:-]{3,96}$`), e.g.:
- `did:<mainPubHash>` — a user's own devices
- `slice:<volumeId>` — peers holding chunks of a SliceFS volume

Client → Server:
- Join room: `{ "type": "join", "room": "<roomId>", "meta": { ... } }`
  - Server replies to joiner: `{ "type": "room_peers", "room": "<roomId>", "peers": [ { "linkId", "role", "meta", "joinedAt" } ] }`
  - Server broadcasts to other room members: `{ "type": "peer_joined", "room": "<roomId>", "peer": { "linkId", "role", "meta", "joinedAt" } }`
- Leave room: `{ "type": "leave", "room": "<roomId>" }`
  - Server broadcasts to remaining members: `{ "type": "peer_left", "room": "<roomId>", "linkId": "<linkId>" }`
- Presence check: `{ "type": "query_presence", "linkIds": ["id1", "id2"] }` (max 50 per request)
  - Server replies: `{ "type": "presence", "statuses": { "id1": { "online": true, "role": "node", "meta": {...} }, "id2": { "online": false } } }`

On WebSocket close, the gateway automatically removes the peer from all joined rooms (including the nearby IP room) and broadcasts `peer_left`.

### 2.5 Heartbeat

- **Lightweight text ping**: Client sends literal 4-byte text frame `"ping"`. Server immediately replies `"pong"`.
- **JSON ping (also supported)**: `{ "type": "ping", "t": 1766047200000 }` → `{ "type": "pong", "t": 1766047200000 }`.
- **Client watchdog rule**: Clients MUST close and reconnect (or fail over to the next `signalingUrls` entry) if no `"pong"` is received within `30s`, and native Linux clients MUST set `TCP_USER_TIMEOUT = 30000` ms on the underlying TCP socket.

### 2.6 Standard Error Frame & Close Codes

Error frame:
```json
{ "type": "error", "code": "<error_code>", "message": "Human-readable details" }
```

| Close Code | Meaning |
|---|---|
| `4000` | Replaced by a newer connection with the same `linkId` + `pubKey` |
| `4001` | Authentication timeout (no `register` within 10s) |
| `4002` | Invalid signature or malformed registration |
| `4003` | `linkId` is already pinned to a different public key |
| `4008` | Rate limit / payload size exceeded (max frame 64 KiB) |
