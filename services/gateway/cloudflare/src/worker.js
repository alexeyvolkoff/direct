/**
 * Cloudflare Worker entrypoint for Direct Gateway v2 (Hybrid Signaling + Edge OG + E2EE Vault).
 *
 * Routes:
 *   - WSS  /ws/signaling                 -> DirectSignalingHub Durable Object (hibernatable)
 *   - GET  /health                       -> DirectSignalingHub DO
 *   - GET  /.well-known/direct-gateway.json -> DirectSignalingHub DO
 *   - ANY  /api/*                        -> DirectSignalingHub DO (ICE, nearby, devices, share-meta, vault)
 *   - GET  /shared/*                     -> DirectSignalingHub DO (edge OG HTML + ?preview=1 cover image)
 *   - GET  /*                            -> Static SPA assets (env.ASSETS) when bundled
 */

export { DirectSignalingHub } from "./signaling-do.js";

function shouldRouteToHub(pathname, request) {
  if (pathname === "/ws/signaling") return true;
  if (pathname === "/health") return true;
  if (pathname === "/.well-known/direct-gateway.json") return true;
  if (pathname.startsWith("/api/")) return true;
  if (pathname.startsWith("/shared/")) return true;
  if (pathname === "/signin" || pathname === "/rest") return true;
  if ((request.headers.get("Upgrade") || "").toLowerCase() === "websocket") return true;
  return false;
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const pathname = url.pathname;

    if (shouldRouteToHub(pathname, request)) {
      const hubName = String(env.HUB_SHARD_NAME || "default").trim() || "default";
      const id = env.SIGNALING_HUB.idFromName(hubName);
      const stub = env.SIGNALING_HUB.get(id);
      return stub.fetch(request);
    }

    if (env.ASSETS && typeof env.ASSETS.fetch === "function") {
      return env.ASSETS.fetch(request);
    }

    return new Response(
      JSON.stringify({
        ok: true,
        service: "direct-gateway-cloudflare",
        hint: "Mount [assets] in wrangler.toml or deploy web/dist to Cloudflare Pages.",
      }),
      {
        status: 200,
        headers: { "Content-Type": "application/json; charset=utf-8" },
      }
    );
  },
};
