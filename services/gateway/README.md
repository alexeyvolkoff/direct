# Direct Gateway v2 (`services/gateway`)

Lightweight, sovereign, **hybrid** P2P coordination gateway implementing [PROTOCOL.md](./PROTOCOL.md) on a single HTTPS/WSS port (`443`) with zero vendor lock-in.

Run the **same core protocol** in whichever deployment mode fits your setup:
1. **Self-Hosted Docker on VPS** (default — 100% sovereign, optional `coturn`)
2. **Self-Hosted Docker on Home Box behind a Tunnel** (Cloudflare Tunnel / Webhook Relay / Tailscale Funnel — no VPS, no open router ports; the tunnel only fronts WebRTC signaling while file/AI traffic flows directly peer-to-peer over DTLS!)
3. **Zero-VPS Serverless on Cloudflare Workers + Hibernatable WebSocket Durable Objects** (`cloudflare/` — SQLite Durable Object stores anti-hijack key pins, edge `/shared/:token` OpenGraph previews, and E2EE DID vault blobs, with optional **Cloudflare Calls TURN** 1 TB/month free tier!)

## End-to-End Security: DTLS Fingerprint Channel Binding

Regardless of whether signaling runs on your own VPS, behind a tunnel, or on Cloudflare Workers, **the signaling server cannot MITM your WebRTC DataChannel**:

- Every Direct storage node maintains a persistent Ed25519 identity keypair.
- On every WebRTC DataChannel open, the node extracts both the local and remote `a=fingerprint:sha-256 ...` lines from the live SDP exchange, signs `direct-dtls-bind-v1\n<linkId>\n<nodeFp>\n<peerFp>`, and sends a signed `dtls_bind` proof over the DataChannel.
- The browser (`web/src/lib/dtls-binding.js`) verifies the signature against the real DTLS fingerprints enforced by `RTCPeerConnection` and checks the node's public key against its pinned key (paired via QR / `direct://connect?server=<url>&node=<id>&pubKey=<pk>` or TOFU on first connect). Any mismatch immediately tears down the connection.

## What It Provides
- **WebSocket Signaling v2 (`WSS /ws/signaling`)** — Ed25519 + ECDSA P-256 challenge-response auth, persistent anti-hijack key pinning, WebRTC SDP/ICE relay, multi-device & SliceFS rooms, presence queries.
- **Pluggable Dynamic ICE/TURN (`POST /api/ice-config`)**:
  - `cloudflare-turn` (Cloudflare Calls TURN — 1 TB/mo free, zero VPS)
  - `coturn-hmac` (self-hosted `coturn` RFC 5389 HMAC-SHA1 ephemeral credentials)
  - `static` (transition fallback)
  - `stun-only` (LAN / direct UDP setups)
- **Edge OpenGraph `/shared/:token` & E2EE DID Vault** (built into the Cloudflare Durable Object adapter).
- **Nearby LAN Discovery (`GET /api/devices/nearby`)** — hashed-IP online node discovery.
- **Discovery Manifest (`GET /.well-known/direct-gateway.json`)** — branding, skin, feature flags, and ordered `signalingUrls[]` for mirror failover.

## Local Development & Tests

```bash
cd services/gateway
npm install
npm test
```

## Deployment Options

### Option A: Self-Hosted Docker (VPS or Home Box behind Tunnel)
```bash
cd services/gateway/docker
cp .env.example .env
# edit .env (GATEWAY_ORIGIN, TURN_SECRET or CLOUDFLARE_TURN_*, SIGNALING_URLS)
docker compose up -d                 # gateway + SPA (or put behind cloudflared / Webhook Relay)
docker compose --profile turn up -d  # gateway + SPA + self-hosted coturn
```

### Option B: Zero-VPS Cloudflare Workers + Durable Objects
See [cloudflare/README.md](./cloudflare/README.md):
```bash
cd services/gateway/cloudflare
npm install
npx wrangler deploy
```
