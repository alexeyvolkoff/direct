# Direct Gateway v2 — Cloudflare Workers + Durable Objects Adapter

Deploy your own zero-VPS Direct signaling hub, edge OpenGraph `/shared/:token` previews, E2EE DID vault, and pluggable TURN endpoint on Cloudflare in 2 minutes.

> **Security note:** Cloudflare only sees WebRTC SDP signaling and encrypted vault ciphertexts. All file transfers, AI chat streams, and media flow **peer-to-peer over DTLS-encrypted WebRTC DataChannels**, verified end-to-end with **DTLS fingerprint channel binding** (Ed25519 signature over local + remote DTLS fingerprints).

## Quick Deploy

```bash
cd services/gateway/cloudflare
npm install
npx wrangler login
npx wrangler deploy
```

### Optional: Add Cloudflare Calls TURN (1 TB/month Free)

For strict symmetric NAT / corporate firewall traversal without running your own `coturn` VPS:

1. Create a TURN key in the Cloudflare Dashboard under **Realtime / Calls → TURN**.
2. Add the two secrets to your Worker:

```bash
npx wrangler secret put CLOUDFLARE_TURN_TOKEN_ID
npx wrangler secret put CLOUDFLARE_TURN_API_TOKEN
```

`POST /api/ice-config` will automatically switch to `provider: "cloudflare-turn"` and mint short-lived credentials per WebRTC session.

### Optional: Bundle the Direct Web App in the Same Worker

1. Build the frontend: `cd ../../../web && npm ci && npm run build`
2. Uncomment the `[assets]` block in `wrangler.toml`.
3. Run `npx wrangler deploy`.

### Connect Your Node & Mobile App

- **Home Node (`onmydisk`):** set your gateway URL to `https://<your-worker>.workers.dev` (or your custom domain).
- **Web / Mobile (`direct.disk.app`):** open Settings → Gateway Server, enter your custom URL, or open the deep-link:
  `direct://connect?server=https://<your-worker>.workers.dev`
