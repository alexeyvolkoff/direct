/**
 * Unified Social Share & Gallery Save helper.
 *
 * Uses the native Capacitor `SocialShare` plugin on Android & iOS
 * (`SocialSharePlugin.java` / `SocialSharePlugin.swift`), with graceful
 * Web Share API (files), Blob download, clipboard, and social web-intent
 * fallbacks on mobile & desktop browsers.
 */

export function getNativeSocialSharePlugin() {
  if (typeof window === "undefined") return null;
  const cap = window.Capacitor;
  if (!cap) return null;
  const isNative = typeof cap.isNativePlatform === "function" ? cap.isNativePlatform() : Boolean(cap.isNative);
  if (!isNative) return null;
  const plugin = cap.Plugins?.SocialShare;
  if (plugin && typeof plugin.shareImage === "function") {
    return plugin;
  }
  return null;
}

export function isNativeSocialShareAvailable() {
  return Boolean(getNativeSocialSharePlugin());
}

export function detectInAppBrowser() {
  if (typeof window === "undefined" || typeof navigator === "undefined") {
    return { isInApp: false, name: "", isAndroid: false, isIOS: false };
  }
  const cap = window.Capacitor;
  const isCapacitorNative =
    Boolean(cap) && (typeof cap.isNativePlatform === "function" ? cap.isNativePlatform() : Boolean(cap.isNative));
  if (isCapacitorNative) {
    return { isInApp: false, name: "", isAndroid: false, isIOS: false };
  }

  const ua = navigator.userAgent || "";
  const isAndroid = /Android/i.test(ua);
  const isIOS = /iPhone|iPad|iPod/i.test(ua);

  if (/FBAN|FBAV|FB_IAB|FBIOS|FB4A/i.test(ua)) {
    return { isInApp: true, name: "facebook", isAndroid, isIOS };
  }
  if (/Instagram/i.test(ua)) {
    return { isInApp: true, name: "instagram", isAndroid, isIOS };
  }
  if (/Messenger|Orca-Android/i.test(ua)) {
    return { isInApp: true, name: "messenger", isAndroid, isIOS };
  }
  if (/BytedanceWebview|musical_ly|TikTok|Line\/|MicroMessenger/i.test(ua)) {
    return { isInApp: true, name: "social", isAndroid, isIOS };
  }
  return { isInApp: false, name: "", isAndroid, isIOS };
}

export function buildOpenInDirectAppUrl(presetId = "") {
  const iab = detectInAppBrowser();
  const q = presetId ? `?preset=${encodeURIComponent(presetId)}` : "";
  if (iab.isAndroid) {
    const fallbackUrl = `https://booth.imagine.direct/${q}`;
    return `intent://booth.imagine.direct/${q}#Intent;scheme=https;package=net.onmydisk.app;S.browser_fallback_url=${encodeURIComponent(fallbackUrl)};end`;
  }
  return `direct://booth${q}`;
}

export function buildOpenInExternalBrowserUrl(presetId = "") {
  const q = presetId ? `?preset=${encodeURIComponent(presetId)}` : "";
  return `intent://booth.imagine.direct/${q}#Intent;scheme=https;end`;
}

function decodeDataUrlToBlob(dataUrl) {
  const commaIdx = dataUrl.indexOf(",");
  if (commaIdx === -1) {
    throw new Error("Invalid data URL");
  }
  const meta = dataUrl.slice(5, commaIdx);
  const mime = (meta.split(";")[0] || "image/png").trim();
  const base64 = dataUrl.slice(commaIdx + 1);
  const binary = atob(base64);
  const len = binary.length;
  const bytes = new Uint8Array(len);
  for (let i = 0; i < len; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new Blob([bytes], { type: mime });
}

export async function imageUrlToBlob(imageUrl) {
  if (!imageUrl) throw new Error("Missing image URL");
  if (imageUrl.startsWith("data:")) {
    return decodeDataUrlToBlob(imageUrl);
  }
  const resp = await fetch(imageUrl);
  if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
  return resp.blob();
}

export async function imageUrlToDataUrl(imageUrl) {
  if (!imageUrl) throw new Error("Missing image URL");
  if (imageUrl.startsWith("data:")) return imageUrl;
  const blob = await imageUrlToBlob(imageUrl);
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onloadend = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(new Error("Failed to encode image"));
    reader.readAsDataURL(blob);
  });
}

async function copyImageBlobToClipboard(blob) {
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard && typeof ClipboardItem !== "undefined" && navigator.clipboard.write) {
      const pngBlob = blob.type === "image/png" ? blob : new Blob([blob], { type: "image/png" });
      await navigator.clipboard.write([new ClipboardItem({ "image/png": pngBlob })]);
      return true;
    }
  } catch (_) {}
  return false;
}

async function copyTextToClipboard(text) {
  if (!text) return false;
  try {
    if (typeof window !== "undefined" && window.OmdNative && typeof window.OmdNative.copyToClipboard === "function") {
      window.OmdNative.copyToClipboard(text);
      return true;
    }
  } catch (_) {}
  try {
    if (typeof navigator !== "undefined" && navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (_) {}
  try {
    if (typeof document !== "undefined") {
      const ta = document.createElement("textarea");
      ta.value = text;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand("copy");
      document.body.removeChild(ta);
      if (ok) return true;
    }
  } catch (_) {}
  return false;
}

function triggerBlobDownload(blob, filename) {
  const objectUrl = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = objectUrl;
  a.download = filename || "direct-booth.png";
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => {
    try {
      URL.revokeObjectURL(objectUrl);
    } catch (_) {}
  }, 15000);
}

async function tryWebFileShare({ blob, filename, title, text }) {
  try {
    if (typeof navigator === "undefined" || typeof navigator.share !== "function") {
      return "unsupported";
    }
    const file = new File([blob], filename || "direct-booth.png", { type: blob.type || "image/png" });
    if (typeof navigator.canShare === "function" && navigator.canShare({ files: [file] })) {
      await navigator.share({
        title: title || "Direct Photobooth",
        text: text || "",
        files: [file],
      });
      return "shared";
    }
  } catch (err) {
    if (err?.name === "AbortError") return "aborted";
  }
  return "unsupported";
}

export async function savePhoto({ imageUrl, filename = "direct-booth.png" }) {
  if (!imageUrl) return { status: "error" };
  const nativePlugin = getNativeSocialSharePlugin();
  if (nativePlugin && typeof nativePlugin.saveImage === "function") {
    const dataUrl = await imageUrlToDataUrl(imageUrl);
    const res = await nativePlugin.saveImage({ dataUrl, filename });
    return { status: "saved-gallery", via: "native", ...res };
  }

  const iab = detectInAppBrowser();
  if (iab.isInApp) {
    // Facebook/Instagram in-app WebViews silently block <a download> on Blob/data URLs.
    // Still attempt download in case a newer WebView allows it, and return inapp-hint so UI guides long-press save.
    try {
      const blob = await imageUrlToBlob(imageUrl);
      triggerBlobDownload(blob, filename);
    } catch (_) {}
    return { status: "inapp-hint", via: "inapp", inAppName: iab.name };
  }

  const blob = await imageUrlToBlob(imageUrl);
  triggerBlobDownload(blob, filename);
  return { status: "downloaded", via: "web" };
}

export async function sharePhoto({
  imageUrl,
  filename = "direct-booth.png",
  title = "Direct Photobooth · imagine.direct",
  text = "",
  shareUrl = "https://booth.imagine.direct",
  platform = "",
}) {
  if (!imageUrl) return { status: "error" };

  // 1. Native Capacitor SocialShare plugin (Android FileProvider Intent / iOS UIActivityViewController)
  const nativePlugin = getNativeSocialSharePlugin();
  if (nativePlugin) {
    const dataUrl = await imageUrlToDataUrl(imageUrl);
    const res = await nativePlugin.shareImage({
      dataUrl,
      filename,
      title,
      text,
      url: shareUrl,
      platform: platform || "",
    });
    if (res?.aborted) {
      return { status: "aborted", via: "native" };
    }
    return {
      status: "shared",
      via: "native",
      target: res?.target || "chooser",
      captionCopied: Boolean(res?.captionCopied),
    };
  }

  // 2. Web Share API with files (mobile Safari/Chrome & modern desktop browsers)
  const blob = await imageUrlToBlob(imageUrl);
  const iab = detectInAppBrowser();
  const isMobileUa =
    typeof navigator !== "undefined" && /Android|iPhone|iPad|iPod/i.test(navigator.userAgent || "");

  if (!platform || platform === "instagram" || isMobileUa) {
    const webStatus = await tryWebFileShare({ blob, filename, title, text });
    if (webStatus === "shared" || webStatus === "aborted") {
      return { status: webStatus, via: "web-share" };
    }
  }

  // 2b. Facebook / Instagram in-app browsers block file downloads and Web Share files.
  // Guide the user to long-press the image or open in Disk Direct app instead of launching a broken URL-only web sharer.
  if (iab.isInApp) {
    const copiedCaption = await copyTextToClipboard(`${text} ${shareUrl}`.trim());
    return {
      status: "inapp-hint",
      via: "inapp",
      inAppName: iab.name,
      copiedCaption,
      platform: platform || "",
    };
  }

  // 3. Platform-specific web fallbacks (desktop browsers or older WebView without native plugin)
  if (platform === "x") {
    const copied = await copyImageBlobToClipboard(blob);
    if (!copied) triggerBlobDownload(blob, filename);
    const intentUrl = `https://x.com/intent/tweet?text=${encodeURIComponent(text)}&url=${encodeURIComponent(shareUrl)}`;
    window.open(intentUrl, "_blank", "noopener,noreferrer");
    return { status: "web-intent", platform: "x", copied };
  }

  if (platform === "facebook") {
    const copied = await copyImageBlobToClipboard(blob);
    if (!copied) triggerBlobDownload(blob, filename);
    const fbUrl = `https://www.facebook.com/sharer/sharer.php?u=${encodeURIComponent(shareUrl)}&quote=${encodeURIComponent(text)}`;
    window.open(fbUrl, "_blank", "noopener,noreferrer");
    return { status: "web-intent", platform: "facebook", copied };
  }

  if (platform === "instagram") {
    triggerBlobDownload(blob, filename);
    await copyTextToClipboard(`${text} ${shareUrl}`.trim());
    window.open("https://www.instagram.com/", "_blank", "noopener,noreferrer");
    return { status: "web-intent", platform: "instagram", copied: false };
  }

  // 4. Generic fallback when Web Share is unavailable: save image cleanly
  triggerBlobDownload(blob, filename);
  return { status: "downloaded-fallback", via: "web" };
}
