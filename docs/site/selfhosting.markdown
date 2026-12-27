---
layout: page
title: Self-Hosting & Hybrid Gateway
permalink: /selfhosting/
nav_order: 2.5
---
# 🏗️ Self-Hosting Your Own Gateway (**Hybrid Architecture**)
<hr>

By default, **Disk Direct** nodes and clients coordinate WebRTC connections through the public **`disk.direct`** gateway. If you want **100% infrastructure sovereignty** — running your own coordination hub, custom domain, TURN relay, and DID vault with **zero vendor lock-in** — you can self-host **Direct Gateway v2** (`services/gateway/`) in **three deployment modes** using the exact same protocol and codebase.

> **Your Data Never Touches the Gateway**: Regardless of which gateway mode you choose, the gateway only handles WebRTC SDP/ICE signaling, optional encrypted DID vault backups, and short-lived TURN credentials. Every file transfer, media stream, WebSSH terminal, and AI request flows **directly peer-to-peer over DTLS-encrypted WebRTC DataChannels**, authenticated end-to-end with **DTLS Fingerprint Channel Binding**.
{: .important }

---

## 1. Choose Your Deployment Mode

| Deployment Mode | Monthly Cost | VPS Required? | Open Router Ports? | Best For |
|---|---|---|---|---|
| **A. Self-Hosted Docker on a VPS** | ~$4–6/mo VPS | Yes | Standard `80`/`443` (and `3478` if running `coturn`) | Teams & strict self-hosters wanting zero third-party cloud dependencies |
| **B. Home Box Docker behind a Tunnel** | **$0** | **No** | **No** | Home-labbers running everything on a Raspberry Pi, NAS, or mini-PC behind NAT |
| **C. Cloudflare Workers + Durable Objects** | **$0** (free tier) | **No** | **No** | Zero-maintenance global edge signaling, `/shared/:token` previews & 1 TB/mo free TURN |

All three modes share the exact same WinterCG / WebCrypto core (`services/gateway/core/`) and speak the same single-port `443` protocol (`WSS /ws/signaling`, `POST /api/ice-config`, `GET /.well-known/direct-gateway.json`, `GET /api/devices/nearby`).

---

## 2. Mode A — Self-Hosted Docker on a VPS (100% Sovereign)

Run the gateway + web SPA + optional self-hosted `coturn` relay on any Ubuntu/Debian VPS with Docker:

```bash
git clone https://github.com/alexeyvolkoff/direct.git
cd direct/services/gateway/docker
cp .env.example .env
```

Edit `.env` with your public domain and secrets:

```ini
GATEWAY_ORIGIN=https://cloud.yourdomain.com
SIGNALING_URLS=wss://cloud.yourdomain.com/ws/signaling
TURN_HOST=cloud.yourdomain.com
TURN_PORT=3478
TURN_SECRET=replace-with-a-long-random-hex-secret
```

Start the stack:

```bash
# Gateway + SPA only (put behind Caddy / Nginx for automatic TLS)
docker compose up -d

# Or include self-hosted coturn with ephemeral RFC 5389 HMAC-SHA1 credentials
docker compose --profile turn up -d
```

Place Caddy or Nginx in front of `127.0.0.1:8080` to terminate HTTPS/WSS on port `443`. Every client requesting `POST /api/ice-config` automatically receives short-lived `coturn-hmac` credentials scoped to that session.

---

## 3. Mode B — Home Box Docker behind a Tunnel (No VPS, No Open Ports)

Already have a home server, NAS, or mini-PC? Run the exact same Docker container at home and expose port `8080` through any HTTPS tunnel — **Cloudflare Tunnel (`cloudflared`)**, **[Webhook Relay](https://webhookrelay.com/)**, or **Tailscale Funnel**:

```bash
cd direct/services/gateway/docker
cp .env.example .env
# Set GATEWAY_ORIGIN=https://direct.yourdomain.com
docker compose up -d
```

Then point your tunnel to `http://127.0.0.1:8080` (for example with `cloudflared` or a Webhook Relay ingress).

> **Zero Data-Plane Tunnel Overhead**: The tunnel **only fronts lightweight WebRTC signaling** (tiny JSON SDP/ICE handshakes). Once peers exchange ICE candidates, the **WebRTC DataChannel connects directly peer-to-peer over DTLS** — your files, videos, and AI streams **never pass through the tunnel**, and the tunnel provider cannot decrypt or MITM your DataChannel payload.
{: .tip }

For strict symmetric NAT / corporate firewall traversal without running a VPS `coturn`, you can still pair your home Docker gateway with **Cloudflare Calls TURN** (1 TB/month free) by adding `CLOUDFLARE_TURN_TOKEN_ID` and `CLOUDFLARE_TURN_API_TOKEN` to `.env`.

---

## 4. Mode C — Zero-VPS Serverless (Cloudflare Workers + Durable Objects)

Deploy a complete, globally distributed signaling hub, **E2EE DID Vault**, edge **OpenGraph `/shared/:token` link previews**, and **pluggable TURN** directly to Cloudflare in 2 minutes:

```bash
cd direct/services/gateway/cloudflare
npm install
npx wrangler login
npx wrangler deploy
```

### What Runs Inside Your Worker
* **Hibernatable WebSocket Durable Object (`SignalingHubDO`):** maintains persistent node & browser signaling sessions with zero-CPU `"ping"`/`"pong"` auto-responses while hibernating.
* **Built-In SQLite Storage (Durable Object SQLite):**
  * `key_pins` — persistent Ed25519 anti-hijack key pinning per `linkId`.
  * `public_shares` — edge OpenGraph HTML cards and `?preview=1` cover images for `/shared/:token` links (works even if your home node is asleep!).
  * `did_vault` — end-to-end encrypted (`SEA` / `AES-GCM`) DID profile & device-list sync so your own Worker acts as your private login & device-discovery hub for both browsers and mobile apps.
* **Optional Bundled Web App:** build `web/` (`npm run build`), uncomment `[assets]` in `wrangler.toml`, and `wrangler deploy` serves both the PWA and signaling from the same domain.

### Optional: Enable Cloudflare Calls TURN (1 TB/Month Free)

1. In the Cloudflare Dashboard, open **Realtime / Calls → TURN** and create a TURN token.
2. Store the credentials as Worker secrets:

```bash
npx wrangler secret put CLOUDFLARE_TURN_TOKEN_ID
npx wrangler secret put CLOUDFLARE_TURN_API_TOKEN
```

`POST /api/ice-config` will automatically switch to `provider: "cloudflare-turn"` and mint short-lived per-session TURN credentials.

### Pluggable ICE / TURN Priority

`services/gateway/core/ice.js` automatically selects the best available provider in priority order:
1. **`cloudflare-turn`** — Cloudflare Calls TURN API (zero VPS, 1 TB/mo free)
2. **`coturn-hmac`** — Self-hosted `coturn` with RFC 5389 HMAC-SHA1 ephemeral credentials
3. **`static`** — Static transition credentials (if configured)
4. **`stun-only`** — Pure STUN for LAN / open-NAT networks

---

## 5. End-to-End Security: DTLS Fingerprint Channel Binding

A critical question for any self-hosted or serverless WebRTC signaling hub is:

> *"If the signaling server relays SDP offers/answers, could a compromised signaling server swap the DTLS fingerprints and MITM the WebRTC DataChannel?"*

**Direct eliminates this threat with cryptographic DTLS Fingerprint Channel Binding (`direct-dtls-bind-v1`):**

1. **Persistent Node Identity:** Every C++ `onmydisk` storage node generates and persists a 32-byte **Ed25519** seed (`P2P/SignalingV2Seed`).
2. **Signed Handshake Proof:** Immediately when the WebRTC FS/RPC DataChannel opens, the node extracts both live `a=fingerprint:sha-256 ...` values from its local and remote SDP descriptions and signs:
   ```text
   direct-dtls-bind-v1
   <linkId>
   <nodeDtlsFingerprint>
   <peerDtlsFingerprint>
   ```
   and sends the signed `dtls_bind` frame inside the DataChannel.
3. **Browser Verification & Hard-Abort:** The client (`web/src/lib/dtls-binding.js`) extracts the real DTLS fingerprints enforced by `RTCPeerConnection` (`pc.localDescription.sdp` and `pc.remoteDescription.sdp`), verifies the Ed25519 signature over **both** fingerprints, and checks the node's public key against its local pin store (`omd_node_pubkey_pins_v1`). Any mismatch immediately tears down the connection with a `security_error`.

### Key Pinning & Upgrade Policy
* **New Pairings (Zero-Trust from Packet 1):** Pairing via QR code or a `direct://connect` deep link carries the node's `pubKey` out-of-band, pre-pinning it before the first WebRTC handshake ever occurs.
* **Previously Paired Legacy Devices:** Devices paired before the channel-binding release record the node's Ed25519 public key via **TOFU (Trust On First Use)** on their next connection (`source: "tofu"`), display a **one-time security notice** showing the accepted key's short fingerprint (`pubKeyHash`), where to match it on the node (`[P2P] IdentityFingerprint` in `onmydisk.conf` or the startup log, with a direct link to the verification steps below), and a **"Re-pair by QR"** button so the user explicitly knows a key was accepted, enforce strict pinning on every subsequent session, and can be re-paired via QR at any time to upgrade to out-of-band strict pre-pinning (`source: "pinned"`).

### Verifying Your Node's Fingerprint Out-of-Band
The short fingerprint shown in the browser notice is computed identically on both node and client as the first 16 lowercase hex characters of `SHA-256("ed25519:" + base64url(raw_pubkey_32))`. You can read it directly on your server without touching the private seed:
* **Node startup log** (`journalctl -u onmydisk` or `docker logs`):
  ```text
  [LinkClient] Node Ed25519 identity fingerprint: <16-hex-chars> (pubKey: <base64url>)
  ```
* **Node settings file** (`onmydisk.conf` / QSettings `[P2P]` section):
  ```ini
  [P2P]
  IdentityFingerprint=<16-hex-chars>
  IdentityPubKey=<base64url>
  ```
* **Manual cross-check from `IdentityPubKey`:**
  ```bash
  printf 'ed25519:%s' '<IdentityPubKey>' | sha256sum | cut -c1-16
  ```

---

## 6. Connecting Your Nodes, Web Client & Mobile Apps

### 1. Point Your Home Node to Your Gateway
Edit `/etc/onmydisk/onmydisk.conf` (or configure via your node's setup):

```ini
[Network]
host=cloud.yourdomain.com
```

Restart the node (`sudo systemctl restart onmydisk`).

### 2. Connect Browser or Mobile App (1-Click Deep Link)
Every Direct Gateway exposes a discovery manifest at `GET /.well-known/direct-gateway.json`. You can switch your web browser or **Disk Direct** iOS/Android app in two ways:

* **In the UI:** Open **Settings → Gateway Server** and enter `https://cloud.yourdomain.com`.
* **1-Click Deep Link (with Pre-Pinned Node Key):**
  ```text
  direct://connect?server=https://cloud.yourdomain.com&node=<LinkID>&pubKey=<Ed25519Base64Url>
  ```
  Opening this link on mobile (or passing `?server=...&node=...&pubKey=...` in the browser) switches the client to your gateway manifest and pre-pins your node's Ed25519 public key for immediate zero-trust verification.
