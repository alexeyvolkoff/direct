import { writable } from "svelte/store";
import { Capacitor, CapacitorHttp } from "@capacitor/core";
import { APP_MODE_CHAT, APP_MODE_IMAGINE, isAiDomainMode, resolveAppMode } from "./app-mode.js";
import { pinNodePubKey } from "./dtls-binding.js";

export const DEFAULT_GATEWAY_ORIGIN = "https://disk.direct";
const ACTIVE_GATEWAY_STORAGE_KEY = "omd_active_gateway_v1";
const ACCEPTED_TOS_STORAGE_KEY = "omd_gateway_tos_accepted_v1";

const SAFE_COLOR_RE = /^(#[0-9a-fA-F]{3,8}|rgba?\(\s*\d{1,3}\s*,\s*\d{1,3}\s*,\s*\d{1,3}(?:\s*,\s*(?:0|1|0?\.\d+))?\s*\))$/;

const ALLOWED_CUSTOM_CSS_VARS = [
  "--accent",
  "--accent-hover",
  "--accent-active",
  "--accent-soft",
  "--bg-primary",
  "--bg-secondary",
  "--bg-card",
  "--sidebar-bg",
  "--border-color",
  "--wx-color-primary",
  "--wx-color-primary-hover",
  "--wx-color-primary-border",
  "--top-menu-color",
  "--top-menu-hover-color",
];

export const DEFAULT_GATEWAY = Object.freeze({
  schema: 1,
  id: "disk.direct",
  brandName: "Disk Direct",
  shortName: "Disk Direct",
  origin: "https://disk.direct",
  host: "disk.direct",
  relayWsUrl: "wss://disk.direct:8765/gun",
  hubUrl: "https://disk.direct:8765",
  turnHost: "disk.direct",
  signalingUrls: Object.freeze([]),
  iceConfigUrl: "",
  features: Object.freeze({
    signalingV2: false,
    dynamicIce: false,
    rooms: false,
    nearby: true,
    dtlsChannelBinding: true,
    edgeShareOg: false,
    didVault: false,
  }),
  oauthBridgeOrigin: "https://disk.direct",
  docsUrl: "https://docs.disk.direct",
  tosUrl: "https://disk.direct/tos",
  privacyUrl: "https://disk.direct/tos#gdpr",
  tosVersion: "2026-11",
  isCustom: false,
  mcpPresets: Object.freeze([]),
  skin: Object.freeze({
    preset: "cool-iris",
    logoDark: "/img/logo.svg",
    logoLight: "/img/logo-dark.svg",
    logoAlign: "center",
    favicon: "/customtheme/onmydisk.svg",
    tokens: {},
  }),
});

function isLocalBrowserHost() {
  if (typeof window === "undefined") return true;
  if (Capacitor.isNativePlatform()) return true;
  const h = String(window.location.hostname || "").toLowerCase();
  return !h || h === "localhost" || h === "127.0.0.1" || h === "[::1]";
}

function isCommunityOmdHost(host) {
  const h = String(host || "").toLowerCase();
  return h === "onmydisk.net" || h.endsWith(".onmydisk.net") || h === "onmydisk.com" || h.endsWith(".onmydisk.com");
}

function sanitizeColor(val, fallback = "") {
  if (typeof val !== "string") return fallback;
  const trimmed = val.trim();
  return SAFE_COLOR_RE.test(trimmed) ? trimmed : fallback;
}

function sanitizeUrl(val, baseOrigin = DEFAULT_GATEWAY_ORIGIN, fallback = "") {
  if (typeof val !== "string" || !val.trim()) return fallback;
  const raw = val.trim();
  try {
    if (raw.startsWith("/")) {
      return isLocalBrowserHost() ? `${baseOrigin}${raw}` : raw;
    }
    const u = new URL(raw, baseOrigin);
    if (u.protocol === "https:" || u.protocol === "http:" || u.protocol === "wss:" || u.protocol === "ws:") {
      return u.toString().replace(/\/$/, raw.endsWith("/") && u.pathname !== "/" ? "/" : "");
    }
  } catch (_) {}
  return fallback;
}

function sanitizeMcpPresets(rawList, baseOrigin = DEFAULT_GATEWAY_ORIGIN) {
  if (typeof window !== "undefined" && Capacitor.isNativePlatform()) {
    return [];
  }
  if (!Array.isArray(rawList)) return [];
  const out = [];
  for (const item of rawList) {
    if (!item || typeof item !== "object") continue;
    const id = String(item.id || "").trim().toLowerCase().replace(/[^a-z0-9_-]/g, "_").slice(0, 40);
    const name = String(item.name || "").trim().slice(0, 48);
    if (!id || !name) continue;
    out.push({
      id,
      name,
      url: sanitizeUrl(item.url || "", baseOrigin, ""),
      placeholder: String(item.placeholder || "api_key_...").trim().slice(0, 64),
      description: String(item.description || "").trim().slice(0, 120),
      badgeColor: sanitizeColor(item.badgeColor, "#8B5CF6"),
    });
  }
  return out;
}

export function normalizeGatewayInputUrl(rawInput) {
  if (typeof rawInput !== "string") return "";
  let raw = rawInput.trim();
  if (!raw) return "";
  if (!/^[a-zA-Z][a-zA-Z0-9+.-]*:\/\//.test(raw)) {
    const isLocalIp = /^(localhost|127\.0\.0\.1|\[::1\])(?::\d+)?(\/|$)/i.test(raw);
    raw = `${isLocalIp ? "http" : "https"}://${raw}`;
  }
  try {
    const u = new URL(raw);
    if (u.protocol !== "https:" && u.protocol !== "http:") return "";
    return u.origin;
  } catch (_) {
    return "";
  }
}

export function buildManifestForOrigin(origin, rawManifest = null) {
  const cleanOrigin = normalizeGatewayInputUrl(origin) || DEFAULT_GATEWAY_ORIGIN;
  let parsedUrl;
  try {
    parsedUrl = new URL(cleanOrigin);
  } catch (_) {
    parsedUrl = new URL(DEFAULT_GATEWAY_ORIGIN);
  }

  const host = parsedUrl.hostname.toLowerCase();
  const isHttps = parsedUrl.protocol === "https:";
  const wsProto = isHttps ? "wss:" : "ws:";
  const httpProto = isHttps ? "https:" : "http:";

  const rawLogoAlign = String(rawManifest?.skin?.logoAlign || "center").trim().toLowerCase();
  const logoAlign = ["left", "center", "right"].includes(rawLogoAlign) ? rawLogoAlign : "center";

  const rawSignalingUrls = Array.isArray(rawManifest?.signalingUrls) ? rawManifest.signalingUrls : [];
  const signalingUrls = rawSignalingUrls
    .map((u) => sanitizeUrl(u, cleanOrigin, ""))
    .filter((u) => u && (u.startsWith("wss://") || u.startsWith("ws://")));
  const rawFeatures = rawManifest?.features && typeof rawManifest.features === "object" ? rawManifest.features : {};
  const features = {
    signalingV2: Boolean(rawFeatures.signalingV2 && signalingUrls.length > 0),
    dynamicIce: Boolean(rawFeatures.dynamicIce),
    rooms: Boolean(rawFeatures.rooms),
    nearby: rawFeatures.nearby !== false,
    dtlsChannelBinding: rawFeatures.dtlsChannelBinding !== false,
    edgeShareOg: Boolean(rawFeatures.edgeShareOg),
    didVault: Boolean(rawFeatures.didVault),
  };
  const iceConfigUrl = sanitizeUrl(
    rawManifest?.iceConfigUrl,
    cleanOrigin,
    features.dynamicIce ? `${cleanOrigin}/api/ice-config` : ""
  );

  if (cleanOrigin === DEFAULT_GATEWAY_ORIGIN && (!rawManifest || rawManifest.id === "disk.direct")) {
    return {
      ...DEFAULT_GATEWAY,
      schema: Number(rawManifest?.schema || 1),
      signalingUrls,
      iceConfigUrl,
      features,
      mcpPresets: sanitizeMcpPresets(rawManifest?.mcpPresets, cleanOrigin),
      skin: {
        ...DEFAULT_GATEWAY.skin,
        logoAlign,
        logoDark: isLocalBrowserHost() ? `${DEFAULT_GATEWAY_ORIGIN}/img/logo.svg` : "/img/logo.svg",
        logoLight: isLocalBrowserHost() ? `${DEFAULT_GATEWAY_ORIGIN}/img/logo-dark.svg` : "/img/logo-dark.svg",
      },
    };
  }

  const isOmd = isCommunityOmdHost(host) || rawManifest?.skin?.preset === "omd-classic";
  const defaultBrand = isOmd
    ? "On My Disk"
    : host === "disk.direct" || host.endsWith(".disk.direct")
      ? "Disk Direct"
      : rawManifest?.brandName || host;

  const presetRaw = String(rawManifest?.skin?.preset || (isOmd ? "omd-classic" : "custom")).toLowerCase();
  const preset = ["cool-iris", "omd-classic", "custom"].includes(presetRaw)
    ? presetRaw
    : (isOmd ? "omd-classic" : "cool-iris");

  const omdAssetBase = isLocalBrowserHost() ? DEFAULT_GATEWAY_ORIGIN : "";
  const defaultLogoDark = preset === "omd-classic"
    ? `${omdAssetBase}/customtheme/logo-omd.svg`
    : `${cleanOrigin}/img/logo.svg`;
  const defaultLogoLight = preset === "omd-classic"
    ? `${omdAssetBase}/customtheme/logo-omd-dark.svg`
    : `${cleanOrigin}/img/logo-dark.svg`;
  const defaultFavicon = preset === "omd-classic"
    ? `${omdAssetBase}/customtheme/favicon-omd.svg`
    : `${cleanOrigin}/favicon.ico`;

  // On shared web/dist builds, generic /img/logo*.svg and /customtheme/onmydisk.svg carry
  // Disk Direct assets. For omd-classic gateways, map those generic paths to dedicated OMD assets.
  const rawLogoDark = String(rawManifest?.skin?.logoDark || "").trim();
  const rawLogoLight = String(rawManifest?.skin?.logoLight || "").trim();
  const rawFavicon = String(rawManifest?.skin?.favicon || "").trim();
  const effectiveRawLogoDark = (preset === "omd-classic" && /\/img\/logo\.svg(\?.*)?$/i.test(rawLogoDark))
    ? ""
    : rawLogoDark;
  const effectiveRawLogoLight = (preset === "omd-classic" && /\/img\/logo-dark\.svg(\?.*)?$/i.test(rawLogoLight))
    ? ""
    : rawLogoLight;
  const effectiveRawFavicon = (preset === "omd-classic" && /(\/customtheme\/onmydisk\.svg|\/favicon\.ico)(\?.*)?$/i.test(rawFavicon))
    ? ""
    : rawFavicon;

  const rawTokens = (rawManifest?.skin?.tokens && typeof rawManifest.skin.tokens === "object")
    ? rawManifest.skin.tokens
    : {};
  const cleanTokens = {};
  for (const [k, v] of Object.entries(rawTokens)) {
    const safe = sanitizeColor(v);
    if (safe) cleanTokens[k] = safe;
  }

  return {
    schema: Number(rawManifest?.schema || 1),
    id: String(rawManifest?.id || host).slice(0, 80),
    brandName: String(rawManifest?.brandName || defaultBrand).slice(0, 64),
    shortName: String(rawManifest?.shortName || rawManifest?.brandName || defaultBrand).slice(0, 32),
    origin: cleanOrigin,
    host,
    signalingUrls,
    iceConfigUrl,
    features,
    relayWsUrl: sanitizeUrl(rawManifest?.relayWsUrl, cleanOrigin, `${wsProto}//${host}:8765/gun`),
    hubUrl: sanitizeUrl(rawManifest?.hubUrl, cleanOrigin, `${httpProto}//${host}:8765`),
    turnHost: String(rawManifest?.turnHost || host).replace(/[^a-zA-Z0-9.-]/g, "") || host,
    oauthBridgeOrigin: sanitizeUrl(rawManifest?.oauthBridgeOrigin, cleanOrigin, DEFAULT_GATEWAY_ORIGIN),
    docsUrl: sanitizeUrl(rawManifest?.docsUrl, cleanOrigin, DEFAULT_GATEWAY.docsUrl),
    tosUrl: sanitizeUrl(rawManifest?.tosUrl, cleanOrigin, `${cleanOrigin}/tos`),
    privacyUrl: sanitizeUrl(rawManifest?.privacyUrl, cleanOrigin, `${cleanOrigin}/tos#gdpr`),
    tosVersion: String(rawManifest?.tosVersion || "1.0").slice(0, 32),
    isCustom: cleanOrigin !== DEFAULT_GATEWAY_ORIGIN,
    mcpPresets: sanitizeMcpPresets(rawManifest?.mcpPresets, cleanOrigin),
    skin: {
      preset,
      logoDark: sanitizeUrl(effectiveRawLogoDark, cleanOrigin, defaultLogoDark),
      logoLight: sanitizeUrl(effectiveRawLogoLight, cleanOrigin, defaultLogoLight),
      logoAlign,
      favicon: sanitizeUrl(effectiveRawFavicon, cleanOrigin, defaultFavicon),
      tokens: cleanTokens,
    },
  };
}

function loadInitialGateway() {
  if (typeof window === "undefined") return DEFAULT_GATEWAY;

  // Never override chat/imagine mode domains (ai-agent.direct, imagine.direct)
  if (isAiDomainMode(resolveAppMode())) {
    return DEFAULT_GATEWAY;
  }

  try {
    const raw = window.localStorage.getItem(ACTIVE_GATEWAY_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed && typeof parsed.origin === "string" && parsed.origin.trim()) {
        return buildManifestForOrigin(parsed.origin, parsed);
      }
    }
  } catch (_) {}

  // In a regular web browser on a non-local domain (e.g. direct.onmydisk.net or enterprise web host),
  // derive the initial gateway from window.location.origin automatically.
  if (!isLocalBrowserHost()) {
    const browserOrigin = window.location.origin;
    if (browserOrigin && browserOrigin !== DEFAULT_GATEWAY_ORIGIN) {
      return buildManifestForOrigin(browserOrigin, null);
    }
  }

  return buildManifestForOrigin(DEFAULT_GATEWAY_ORIGIN, DEFAULT_GATEWAY);
}

let _currentGateway = loadInitialGateway();
export const gatewayConfig = writable(_currentGateway);

gatewayConfig.subscribe((val) => {
  if (val) _currentGateway = val;
});

export function getActiveGateway() {
  return _currentGateway || DEFAULT_GATEWAY;
}

export function getGatewayOrigin() {
  if (typeof window !== "undefined" && isAiDomainMode(resolveAppMode()) && !isLocalBrowserHost()) {
    return window.location.origin;
  }
  return getActiveGateway().origin || DEFAULT_GATEWAY_ORIGIN;
}

export function getGatewayHost() {
  if (typeof window !== "undefined" && isAiDomainMode(resolveAppMode()) && !isLocalBrowserHost()) {
    return window.location.hostname || "disk.direct";
  }
  return getActiveGateway().host || "disk.direct";
}

export function getGatewayRelayWsUrl() {
  return getActiveGateway().relayWsUrl || DEFAULT_GATEWAY.relayWsUrl;
}

export function getGatewayHubUrl() {
  return getActiveGateway().hubUrl || DEFAULT_GATEWAY.hubUrl;
}

export function getGatewayTurnHost() {
  return getActiveGateway().turnHost || "disk.direct";
}

export function getGatewaySignalingUrls() {
  const gw = getActiveGateway();
  return Array.isArray(gw?.signalingUrls) ? gw.signalingUrls : [];
}

export function getGatewayIceConfigUrl() {
  return getActiveGateway()?.iceConfigUrl || "";
}

export function isSignalingV2Enabled() {
  const gw = getActiveGateway();
  return Boolean(gw?.features?.signalingV2 && Array.isArray(gw?.signalingUrls) && gw.signalingUrls.length > 0);
}

export function isDynamicIceEnabled() {
  return Boolean(getActiveGateway()?.features?.dynamicIce);
}

export function isDtlsBindingEnabled() {
  return getActiveGateway()?.features?.dtlsChannelBinding !== false;
}

/**
 * Parses a custom gateway pairing deep-link or URL query, e.g.:
 *   direct://connect?server=https://my-hub.workers.dev&node=<linkId>&pubKey=<ed25519b64url>
 *   https://disk.direct/?server=https://my-hub.example.com
 */
export function parseGatewayDeepLink(rawUrl) {
  if (typeof rawUrl !== "string" || !rawUrl.trim()) return null;
  try {
    const normalized = rawUrl.trim().replace(/^direct:\/\//i, "https://direct.local/");
    const u = new URL(normalized);
    const serverRaw = u.searchParams.get("server") || u.searchParams.get("gateway") || "";
    const serverOrigin = normalizeGatewayInputUrl(serverRaw);
    if (!serverOrigin) return null;
    return {
      serverOrigin,
      nodeLinkId: String(u.searchParams.get("node") || u.searchParams.get("linkId") || "").trim(),
      nodePubKey: String(u.searchParams.get("pubKey") || u.searchParams.get("pk") || "").trim(),
    };
  } catch (_) {
    return null;
  }
}

export function getGatewayOauthBridgeOrigin() {
  return getActiveGateway().oauthBridgeOrigin || DEFAULT_GATEWAY_ORIGIN;
}

export function getGatewayDocsUrl(subpath = "") {
  const gw = getActiveGateway();
  let base = gw?.docsUrl || "";
  if (!base) {
    const h = String(gw?.host || "disk.direct").toLowerCase();
    if (h === "disk.direct" || h.endsWith(".disk.direct") || h.includes("aiassistant")) {
      base = "https://docs.disk.direct";
    } else if (!isCommunityOmdHost(h) && h && !h.startsWith("localhost") && !/^\d+\.\d+\.\d+\.\d+$/.test(h)) {
      const parts = h.split(".");
      const rootDomain = parts.length > 2 ? parts.slice(-2).join(".") : h;
      base = `https://docs.${rootDomain}`;
    } else {
      base = DEFAULT_GATEWAY.docsUrl;
    }
  }
  base = base.replace(/\/+$/, "");
  if (!subpath) return base;
  const cleanSub = subpath.startsWith("/") ? subpath : `/${subpath}`;
  return `${base}${cleanSub}`;
}

export function getGatewayTosUrl() {
  const mode = resolveAppMode();
  if (isAiDomainMode(mode)) {
    const fallbackOrigin = mode === APP_MODE_IMAGINE ? "https://imagine.direct" : "https://ai-agent.direct";
    return isLocalBrowserHost() ? `${fallbackOrigin}/tos` : "/tos";
  }
  const gw = getActiveGateway();
  if (!isLocalBrowserHost() && !gw.isCustom && gw.origin === window.location.origin) {
    return "/tos";
  }
  return gw.tosUrl || `${gw.origin}/tos`;
}

export function getGatewayPrivacyUrl() {
  const mode = resolveAppMode();
  if (isAiDomainMode(mode)) {
    const fallbackOrigin = mode === APP_MODE_IMAGINE ? "https://imagine.direct" : "https://ai-agent.direct";
    return isLocalBrowserHost() ? `${fallbackOrigin}/tos#gdpr` : "/tos#gdpr";
  }
  const gw = getActiveGateway();
  if (!isLocalBrowserHost() && !gw.isCustom && gw.origin === window.location.origin) {
    return "/tos#gdpr";
  }
  return gw.privacyUrl || `${gw.origin}/tos#gdpr`;
}

function readAcceptedTosMap() {
  if (typeof window === "undefined") return {};
  try {
    const raw = window.localStorage.getItem(ACCEPTED_TOS_STORAGE_KEY);
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch (_) {
    return {};
  }
}

export function isGatewayTosAccepted(manifest) {
  if (!manifest || !manifest.origin) return false;
  if (manifest.origin === DEFAULT_GATEWAY_ORIGIN) return true;
  const map = readAcceptedTosMap();
  const entry = map[manifest.origin];
  if (!entry) return false;
  return entry.version === (manifest.tosVersion || "1.0");
}

export function acceptGatewayTos(manifest) {
  if (typeof window === "undefined" || !manifest?.origin) return;
  try {
    const map = readAcceptedTosMap();
    map[manifest.origin] = {
      version: manifest.tosVersion || "1.0",
      acceptedAt: Date.now(),
      brandName: manifest.brandName || manifest.host || "",
    };
    window.localStorage.setItem(ACCEPTED_TOS_STORAGE_KEY, JSON.stringify(map));
  } catch (_) {}
}

async function httpGetJsonOrProbe(url, timeoutMs = 8000) {
  if (typeof window !== "undefined" && Capacitor.isNativePlatform() && CapacitorHttp?.get) {
    const res = await CapacitorHttp.get({
      url,
      connectTimeout: timeoutMs,
      readTimeout: timeoutMs,
      headers: { Accept: "application/json, text/html;q=0.8, */*;q=0.5" },
    });
    return {
      status: Number(res?.status || 0),
      data: res?.data,
    };
  }

  const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
  const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
  try {
    const res = await fetch(url, {
      method: "GET",
      mode: "cors",
      cache: "no-cache",
      signal: ctrl?.signal,
      headers: { Accept: "application/json" },
    });
    let data = null;
    const ct = String(res.headers.get("content-type") || "").toLowerCase();
    if (res.ok && (ct.includes("json") || url.endsWith(".json"))) {
      try {
        data = await res.json();
      } catch (_) {}
    }
    return { status: res.status, data };
  } finally {
    if (timer) clearTimeout(timer);
  }
}

/**
 * Fetches `/.well-known/direct-gateway.json` from the target gateway URL.
 * Falls back to a synthesized manifest if the gateway is alive (responds to
 * `/manifest.json` or `/tos`) so legacy/self-hosted OMD nodes also work cleanly.
 */
export async function fetchGatewayManifest(inputUrl) {
  const origin = normalizeGatewayInputUrl(inputUrl);
  if (!origin) {
    throw new Error("Invalid gateway URL");
  }

  if (origin === DEFAULT_GATEWAY_ORIGIN) {
    return buildManifestForOrigin(DEFAULT_GATEWAY_ORIGIN, DEFAULT_GATEWAY);
  }

  const manifestUrl = `${origin}/.well-known/direct-gateway.json`;
  try {
    const res = await httpGetJsonOrProbe(manifestUrl, 8000);
    if (res.status >= 200 && res.status < 300 && res.data) {
      const parsed = typeof res.data === "string" ? JSON.parse(res.data) : res.data;
      if (parsed && typeof parsed === "object") {
        return buildManifestForOrigin(origin, parsed);
      }
    }
  } catch (_) {
    // Fall through to reachability probe below
  }

  // Fallback reachability probe for nodes without /.well-known/direct-gateway.json
  let reachable = false;
  try {
    const probe = await httpGetJsonOrProbe(`${origin}/manifest.json`, 6000);
    if (probe.status >= 200 && probe.status < 500) {
      reachable = true;
      const pData = typeof probe.data === "string" ? (() => { try { return JSON.parse(probe.data); } catch (_) { return null; } })() : probe.data;
      if (pData && typeof pData === "object" && pData.name) {
        return buildManifestForOrigin(origin, {
          brandName: pData.name,
          shortName: pData.short_name || pData.name,
        });
      }
    }
  } catch (_) {}

  if (!reachable && typeof window !== "undefined" && !Capacitor.isNativePlatform()) {
    // Browser no-cors reachability check when target node hasn't added CORS on /manifest.json yet
    try {
      await fetch(`${origin}/favicon.ico`, { method: "GET", mode: "no-cors", cache: "no-cache" });
      reachable = true;
    } catch (_) {}
  }

  if (!reachable) {
    throw new Error(`Cannot reach gateway at ${origin}`);
  }

  return buildManifestForOrigin(origin, null);
}

function sanitizeCssUrl(val, fallback = "") {
  const raw = typeof val === "string" && val.trim() ? val.trim() : fallback;
  return String(raw || "").replace(/["'()\\\r\n]/g, "");
}

function resolveFaviconMime(url) {
  const clean = String(url || "").split("?")[0].toLowerCase();
  if (clean.endsWith(".svg")) return "image/svg+xml";
  if (clean.endsWith(".png")) return "image/png";
  if (clean.endsWith(".webp")) return "image/webp";
  return "image/x-icon";
}

/**
 * Applies the active gateway's CSS skin classes, favicon/manifest links, & whitelisted custom tokens to `<html>`.
 * Strictly no-ops in chat mode (`.skin-chat` / `aiassistant.direct`).
 */
export function applyGatewaySkinToDom(gateway = getActiveGateway()) {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  if (!root) return;

  // NEVER modify standalone chat/imagine-domain theme or assets!
  if (isAiDomainMode(resolveAppMode())) {
    return;
  }

  const preset = gateway?.skin?.preset || "cool-iris";
  const rawAlign = String(gateway?.skin?.logoAlign || "center").trim().toLowerCase();
  const logoAlign = ["left", "center", "right"].includes(rawAlign) ? rawAlign : "center";
  root.classList.toggle("gateway-skin-omd", preset === "omd-classic");
  root.classList.toggle("gateway-skin-custom", preset === "custom");
  root.style.setProperty("--sidebar-logo-align", logoAlign);

  // Clear any previously injected custom gateway CSS variables
  for (const cssVar of ALLOWED_CUSTOM_CSS_VARS) {
    root.style.removeProperty(cssVar);
  }

  if (preset === "custom" && gateway?.skin?.tokens) {
    const t = gateway.skin.tokens;
    for (const cssVar of ALLOWED_CUSTOM_CSS_VARS) {
      const val = sanitizeColor(t[cssVar]);
      if (val) {
        root.style.setProperty(cssVar, val);
      }
    }
    const accent = sanitizeColor(t.accent || t["--accent"]);
    const accentHover = sanitizeColor(t.accentHover || t["--accent-hover"]) || accent;
    if (accent) {
      root.style.setProperty("--accent", accent);
      root.style.setProperty("--wx-color-primary", accent);
      root.style.setProperty("--wx-color-primary-border", accent);
      root.style.setProperty("--top-menu-color", accent);
    }
    if (accentHover) {
      root.style.setProperty("--accent-hover", accentHover);
      root.style.setProperty("--wx-color-primary-hover", accentHover);
      root.style.setProperty("--top-menu-hover-color", accentHover);
    }
  }

  // Update document favicons, PWA manifest, and theme-color to match gateway skin
  const omdAssetBase = isLocalBrowserHost() ? DEFAULT_GATEWAY_ORIGIN : "";
  const defaultFav = preset === "omd-classic"
    ? `${omdAssetBase}/customtheme/favicon-omd.svg`
    : "/customtheme/onmydisk.svg";
  const favUrl = sanitizeCssUrl(gateway?.skin?.favicon, defaultFav) || defaultFav;
  const favMime = resolveFaviconMime(favUrl);
  const icon192 = preset === "omd-classic"
    ? `${omdAssetBase}/customtheme/icon-omd-192.png`
    : (preset === "custom" && gateway?.skin?.favicon ? favUrl : "/icon-192.png");
  const icon512 = preset === "omd-classic"
    ? `${omdAssetBase}/customtheme/icon-omd-512.png`
    : (preset === "custom" && gateway?.skin?.favicon ? favUrl : "/icon-512.png");
  const themeColor = preset === "omd-classic"
    ? "#202A2F"
    : (sanitizeColor(gateway?.skin?.tokens?.["--bg-secondary"]) || "#1F2430");

  const tcEl = document.querySelector('meta[name="theme-color"]');
  if (tcEl) tcEl.setAttribute("content", themeColor);

  const appleTitleEl = document.querySelector('meta[name="apple-mobile-web-app-title"]');
  if (appleTitleEl && gateway?.shortName) {
    appleTitleEl.setAttribute("content", gateway.shortName);
  }

  if (typeof window !== "undefined" && !Capacitor.isNativePlatform()) {
    const mfEl = document.getElementById("omd-manifest");
    if (mfEl) {
      mfEl.setAttribute("href", preset === "omd-classic" ? "/manifest-omd.json" : "/manifest.json");
    }
  }

  const shortcutEl = document.getElementById("omd-shortcut-icon");
  if (shortcutEl) shortcutEl.setAttribute("href", favUrl);
  const svgIconEl = document.getElementById("omd-svg-icon");
  if (svgIconEl) {
    svgIconEl.setAttribute("href", favUrl);
    svgIconEl.setAttribute("type", favMime);
  }
  const appleIconEl = document.getElementById("omd-apple-icon");
  if (appleIconEl) appleIconEl.setAttribute("href", icon192);
  const png192El = document.getElementById("omd-png192-icon");
  if (png192El) png192El.setAttribute("href", icon192);
  const png512El = document.getElementById("omd-png512-icon");
  if (png512El) png512El.setAttribute("href", icon512);
}

/**
 * Returns icon colors and Filemanager inline CSS variables matching the active gateway skin.
 */
export function getGatewayBrandPalette(gateway = getActiveGateway(), isDarkTheme = true) {
  const preset = gateway?.skin?.preset || "cool-iris";
  const rawAlign = String(gateway?.skin?.logoAlign || "center").trim().toLowerCase();
  const logoAlign = ["left", "center", "right"].includes(rawAlign) ? rawAlign : "center";
  const omdAssetBase = isLocalBrowserHost() ? DEFAULT_GATEWAY_ORIGIN : "";

  if (preset === "omd-classic") {
    const logoDark = sanitizeCssUrl(gateway?.skin?.logoDark, `${omdAssetBase}/customtheme/logo-omd.svg`);
    const logoLight = sanitizeCssUrl(gateway?.skin?.logoLight, `${omdAssetBase}/customtheme/logo-omd-dark.svg`);
    return {
      appIconColor: isDarkTheme ? "#37A9EF" : "#184562",
      brandColor: isDarkTheme ? "#2996CC" : "#184562",
      brandHoverColor: isDarkTheme ? "#37A9EF" : "#2996CC",
      fmInlineStyle: isDarkTheme
        ? `--logo-url: url('${logoDark}'); --sidebar-logo-align: ${logoAlign}; --top-menu-color: #2996CC; --top-menu-hover-color: #37A9EF; --wx-color-primary: #2996CC; --wx-color-primary-border: #37A9EF; --wx-color-primary-hover: #37A9EF; --wx-color-primary-selected: rgba(41, 150, 204, 0.25); --wx-fm-select-background: rgba(41, 150, 204, 0.25); --wx-background: #202A2F; --wx-background-alt: #18242B; --wx-background-hover: #29363D; --wx-fm-background: #101C22; --bg-secondary: #202A2F; --bg-primary: #101C22; --border-color: #3D4F57; --wx-border: 1px solid #3D4F57; --selected-text: #D6EEFA; --sidebar-shadow: 4px 0 16px rgba(0, 0, 0, 0.25);`
        : `--logo-url: url('${logoLight}'); --sidebar-logo-align: ${logoAlign}; --top-menu-color: #184562; --top-menu-hover-color: #2996CC; --wx-color-primary: #184562; --wx-color-primary-border: #184562; --wx-color-primary-hover: #2996CC; --wx-color-primary-selected: #E4F1FA; --wx-fm-select-background: #E4F1FA; --wx-background: #FFFFFF; --wx-background-alt: #F4F8FA; --wx-background-hover: #ECF0F2; --wx-fm-background: #F6F8F9; --bg-secondary: #FFFFFF; --bg-primary: #F6F8F9; --border-color: #D6DDE1; --wx-border: 1px solid #D6DDE1; --selected-text: #184562; --sidebar-shadow: 3px 0 14px rgba(0, 0, 0, 0.05);`,
    };
  }

  if (preset === "custom") {
    const t = gateway?.skin?.tokens || {};
    const darkAcc = sanitizeColor(t.accentDark || t.accent || t["--accent"], "#7B86C4");
    const darkHover = sanitizeColor(t.accentHoverDark || t.accentHover || t["--accent-hover"], darkAcc);
    const lightAcc = sanitizeColor(t.accentLight || t.accent || t["--accent"], "#46508A");
    const lightHover = sanitizeColor(t.accentHoverLight || t.accentHover || t["--accent-hover"], lightAcc);
    const c = isDarkTheme ? darkAcc : lightAcc;
    const ch = isDarkTheme ? darkHover : lightHover;
    const logoDark = sanitizeCssUrl(gateway?.skin?.logoDark, "/img/logo.svg");
    const logoLight = sanitizeCssUrl(gateway?.skin?.logoLight, "/img/logo-dark.svg");
    return {
      appIconColor: c,
      brandColor: c,
      brandHoverColor: ch,
      fmInlineStyle: isDarkTheme
        ? `--logo-url: url('${logoDark}'); --sidebar-logo-align: ${logoAlign}; --top-menu-color: ${c}; --top-menu-hover-color: ${ch}; --wx-color-primary: ${c}; --wx-color-primary-border: ${c}; --wx-color-primary-hover: ${ch}; --wx-color-primary-selected: color-mix(in srgb, ${c} 22%, transparent); --wx-fm-select-background: color-mix(in srgb, ${c} 22%, transparent); --wx-background: #1F2430; --wx-background-alt: #191D28; --wx-background-hover: #282E3D; --wx-fm-background: #151821; --bg-secondary: #1F2430; --bg-primary: #151821; --border-color: #32394B; --wx-border: 1px solid #32394B; --selected-text: #EEF0F6; --sidebar-shadow: 4px 0 16px rgba(0, 0, 0, 0.25);`
        : `--logo-url: url('${logoLight}'); --sidebar-logo-align: ${logoAlign}; --top-menu-color: ${c}; --top-menu-hover-color: ${ch}; --wx-color-primary: ${c}; --wx-color-primary-border: ${c}; --wx-color-primary-hover: ${ch}; --wx-color-primary-selected: color-mix(in srgb, ${c} 14%, #FFFFFF); --wx-fm-select-background: color-mix(in srgb, ${c} 14%, #FFFFFF); --wx-background: #FFFFFF; --wx-background-alt: #F1F3F9; --wx-background-hover: #E9ECF5; --wx-fm-background: #F6F7FA; --bg-secondary: #FFFFFF; --bg-primary: #F6F7FA; --border-color: #D8DCE8; --wx-border: 1px solid #D8DCE8; --selected-text: ${c}; --sidebar-shadow: 3px 0 14px rgba(22, 25, 37, 0.05);`,
    };
  }

  // Default: Disk Direct "cool-iris" (Sketch #1)
  const defLogoDark = sanitizeCssUrl(gateway?.skin?.logoDark, "/img/logo.svg");
  const defLogoLight = sanitizeCssUrl(gateway?.skin?.logoLight, "/img/logo-dark.svg");
  return {
    appIconColor: isDarkTheme ? "#8691CC" : "#46508A",
    brandColor: isDarkTheme ? "#7B86C4" : "#46508A",
    brandHoverColor: isDarkTheme ? "#929CD4" : "#5863A6",
    fmInlineStyle: isDarkTheme
      ? `--logo-url: url('${defLogoDark}'); --sidebar-logo-align: ${logoAlign}; --top-menu-color: #7B86C4; --top-menu-hover-color: #929CD4; --wx-color-primary: #5863A6; --wx-color-primary-border: #6672B8; --wx-color-primary-hover: #6874BA; --wx-color-primary-selected: rgba(123, 134, 196, 0.18); --wx-fm-select-background: rgba(123, 134, 196, 0.18); --wx-background: #1F2430; --wx-background-alt: #191D28; --wx-background-hover: #282E3D; --wx-fm-background: #151821; --bg-secondary: #1F2430; --bg-primary: #151821; --border-color: #32394B; --wx-border: 1px solid #32394B; --selected-text: #DCE0F5; --sidebar-shadow: 4px 0 16px rgba(0, 0, 0, 0.25);`
      : `--logo-url: url('${defLogoLight}'); --sidebar-logo-align: ${logoAlign}; --top-menu-color: #46508A; --top-menu-hover-color: #5863A6; --wx-color-primary: #3D467A; --wx-color-primary-border: #3D467A; --wx-color-primary-hover: #5863A6; --wx-color-primary-selected: #E9ECF7; --wx-fm-select-background: #E9ECF7; --wx-background: #FFFFFF; --wx-background-alt: #F1F3F9; --wx-background-hover: #E9ECF5; --wx-fm-background: #F6F7FA; --bg-secondary: #FFFFFF; --bg-primary: #F6F7FA; --border-color: #D8DCE8; --wx-border: 1px solid #D8DCE8; --selected-text: #343C6B; --sidebar-shadow: 3px 0 14px rgba(22, 25, 37, 0.05);`,
  };
}

export function activateGateway(manifest) {
  const normalized = buildManifestForOrigin(manifest?.origin || DEFAULT_GATEWAY_ORIGIN, manifest);
  if (typeof window !== "undefined") {
    try {
      if (normalized.origin === DEFAULT_GATEWAY_ORIGIN && !normalized.isCustom) {
        window.localStorage.removeItem(ACTIVE_GATEWAY_STORAGE_KEY);
      } else {
        window.localStorage.setItem(ACTIVE_GATEWAY_STORAGE_KEY, JSON.stringify(normalized));
      }
    } catch (_) {}
  }
  _currentGateway = normalized;
  gatewayConfig.set(normalized);
  applyGatewaySkinToDom(normalized);
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("omd-gateway-changed", { detail: normalized }));
  }
  return normalized;
}

/**
 * Applies a gateway pairing deep-link (`direct://connect?server=<url>&node=<id>&pubKey=<pk>`).
 * Fetches `/.well-known/direct-gateway.json` from the target server, activates it,
 * and pre-pins the node's Ed25519 public key for strict DTLS channel binding.
 */
export async function applyGatewayDeepLink(rawUrl) {
  const parsed = parseGatewayDeepLink(rawUrl);
  if (!parsed) return null;
  if (parsed.nodeLinkId && parsed.nodePubKey) {
    pinNodePubKey(parsed.nodeLinkId, parsed.nodePubKey, { alg: "ed25519", source: "deeplink" });
  }
  let manifest = null;
  try {
    const resp = await fetch(`${parsed.serverOrigin}/.well-known/direct-gateway.json`, {
      method: "GET",
      cache: "no-cache",
      headers: { Accept: "application/json" },
    });
    if (resp.ok) manifest = await resp.json();
  } catch (_) {}
  const active = activateGateway(manifest ? { ...manifest, origin: parsed.serverOrigin } : { origin: parsed.serverOrigin });
  return { gateway: active, nodeLinkId: parsed.nodeLinkId, nodePubKey: parsed.nodePubKey };
}

export function resetGatewayToDefault() {
  if (typeof window !== "undefined") {
    try {
      window.localStorage.removeItem(ACTIVE_GATEWAY_STORAGE_KEY);
    } catch (_) {}
  }
  const baseOrigin = (!isLocalBrowserHost() && typeof window !== "undefined" && window.location.origin)
    ? window.location.origin
    : DEFAULT_GATEWAY_ORIGIN;
  const def = baseOrigin === DEFAULT_GATEWAY_ORIGIN
    ? buildManifestForOrigin(DEFAULT_GATEWAY_ORIGIN, DEFAULT_GATEWAY)
    : buildManifestForOrigin(baseOrigin, null);
  _currentGateway = def;
  gatewayConfig.set(def);
  applyGatewaySkinToDom(def);
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent("omd-gateway-changed", { detail: def }));
  }
  return def;
}

// Apply persisted gateway skin immediately on module load to prevent theme flash
if (typeof document !== "undefined") {
  applyGatewaySkinToDom(_currentGateway);
}

// In a regular web browser (never on native mobile or localhost), hydrate gateway
// manifest (skin, branding, relay URLs, MCP presets) from same-origin /.well-known/direct-gateway.json.
if (typeof window !== "undefined" && !isLocalBrowserHost() && !Capacitor.isNativePlatform()) {
  const activeOrigin = _currentGateway?.isCustom ? _currentGateway.origin : window.location.origin;
  if (activeOrigin === window.location.origin && !isAiDomainMode(resolveAppMode())) {
    fetch("/.well-known/direct-gateway.json", { method: "GET", cache: "no-cache", headers: { Accept: "application/json" } })
      .then((r) => (r.ok ? r.json() : null))
      .then((manifest) => {
        if (!manifest || typeof manifest !== "object") return;
        if (window.location.origin !== DEFAULT_GATEWAY_ORIGIN) {
          const hydrated = buildManifestForOrigin(window.location.origin, manifest);
          _currentGateway = hydrated;
          gatewayConfig.set(hydrated);
          applyGatewaySkinToDom(hydrated);
          return;
        }
        if (Array.isArray(manifest.mcpPresets)) {
          const presets = sanitizeMcpPresets(manifest.mcpPresets, window.location.origin);
          if (presets.length > 0) {
            _currentGateway = { ..._currentGateway, mcpPresets: presets };
            gatewayConfig.set(_currentGateway);
          }
        }
      })
      .catch(() => {});
  } else if (isAiDomainMode(resolveAppMode()) && window.location.origin) {
    fetch("/.well-known/direct-gateway.json", { method: "GET", cache: "no-cache", headers: { Accept: "application/json" } })
      .then((r) => (r.ok ? r.json() : null))
      .then((manifest) => {
        if (!manifest || typeof manifest !== "object" || !Array.isArray(manifest.mcpPresets)) return;
        const presets = sanitizeMcpPresets(manifest.mcpPresets, window.location.origin);
        if (presets.length > 0) {
          _currentGateway = { ..._currentGateway, mcpPresets: presets };
          gatewayConfig.set(_currentGateway);
        }
      })
      .catch(() => {});
  }
}

