/**
 * Builds the /.well-known/direct-gateway.json discovery manifest
 * compatible with web/src/lib/gateway-config.js (schema 2 superset of schema 1).
 */

function parseCsv(val) {
  if (Array.isArray(val)) return val.map((s) => String(s).trim()).filter(Boolean);
  if (typeof val !== "string") return [];
  return val
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

function parseJsonSafe(val, fallback) {
  if (val && typeof val === "object") return val;
  if (typeof val !== "string" || !val.trim()) return fallback;
  try {
    return JSON.parse(val);
  } catch {
    return fallback;
  }
}

export function buildGatewayManifest(config = {}, requestUrl = "") {
  let origin = (config.GATEWAY_ORIGIN || config.origin || "").trim().replace(/\/+$/, "");
  if (!origin && requestUrl) {
    try {
      origin = new URL(requestUrl).origin;
    } catch {
      origin = "https://disk.direct";
    }
  }
  if (!origin) origin = "https://disk.direct";

  let parsed;
  try {
    parsed = new URL(origin);
  } catch {
    parsed = new URL("https://disk.direct");
  }

  const host = parsed.hostname;
  const wsProto = parsed.protocol === "https:" ? "wss:" : "ws:";
  const defaultSignalingUrl = `${wsProto}//${parsed.host}/ws/signaling`;

  const configuredSignaling = parseCsv(config.SIGNALING_URLS || config.signalingUrls);
  const signalingUrls = configuredSignaling.length > 0 ? configuredSignaling : [defaultSignalingUrl];

  const id = String(config.GATEWAY_ID || config.id || host).trim();
  const brandName = String(config.BRAND_NAME || config.brandName || "Disk Direct").trim();
  const shortName = String(config.SHORT_NAME || config.shortName || brandName).trim();

  const hubUrl = String(config.HUB_URL || config.hubUrl || `${origin}:8765`).trim();
  const relayWsUrl = String(
    config.RELAY_WS_URL || config.relayWsUrl || `${wsProto}//${host}:8765/gun`
  ).trim();
  const turnHost = String(config.TURN_HOST || config.turnHost || host).trim();

  const customSkin = parseJsonSafe(config.SKIN_JSON || config.skin, {});
  const mcpPresets = parseJsonSafe(config.MCP_PRESETS_JSON || config.mcpPresets, []);

  return {
    schema: 2,
    id,
    brandName,
    shortName,
    origin,
    host,
    signalingUrls,
    iceConfigUrl: `${origin}/api/ice-config`,
    hubUrl,
    relayWsUrl,
    turnHost,
    oauthBridgeOrigin: String(config.OAUTH_BRIDGE_ORIGIN || config.oauthBridgeOrigin || origin).trim(),
    docsUrl: String(config.DOCS_URL || config.docsUrl || "https://docs.disk.direct").trim(),
    tosUrl: String(config.TOS_URL || config.tosUrl || `${origin}/tos`).trim(),
    privacyUrl: String(config.PRIVACY_URL || config.privacyUrl || `${origin}/tos#gdpr`).trim(),
    tosVersion: String(config.TOS_VERSION || config.tosVersion || "2026-12").trim(),
    features: {
      signalingV2: true,
      rooms: true,
      nearby: true,
      dynamicIce: true,
      dtlsChannelBinding: true,
      edgeShareOg: Boolean(config.EDGE_SHARE_OG !== "false"),
      didVault: Boolean(config.DID_VAULT_ENABLED !== "false"),
    },
    mcpPresets: Array.isArray(mcpPresets) ? mcpPresets : [],
    skin: {
      preset: "cool-iris",
      logoDark: "/img/logo.svg",
      logoLight: "/img/logo-dark.svg",
      logoAlign: "center",
      favicon: "/customtheme/onmydisk.svg",
      tokens: {},
      ...customSkin,
    },
  };
}
