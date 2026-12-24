/**
 * Edge OpenGraph /shared/:token preview renderer & HTML injector.
 * Works identically in Cloudflare Workers and Node.js 22+.
 */

const SAFE_SHARE_TOKEN_RE = /^[A-Za-z0-9._-]{4,128}$/;

export function isValidShareToken(token) {
  return typeof token === "string" && SAFE_SHARE_TOKEN_RE.test(token);
}

export function escapeHtml(str) {
  return String(str || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * Decodes either raw base64 or a `data:image/...;base64,...` URI into bytes + mimeType.
 */
export function decodeCoverData(coverData, fallbackMime = "image/jpeg") {
  if (typeof coverData !== "string" || !coverData.trim()) return null;
  let mime = String(fallbackMime || "image/jpeg").trim() || "image/jpeg";
  let b64 = coverData.trim();
  const match = b64.match(/^data:([a-zA-Z0-9/+.-]+);base64,(.+)$/s);
  if (match) {
    mime = match[1];
    b64 = match[2];
  }
  const binary = atob(b64.replace(/\s+/g, ""));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    bytes[i] = binary.charCodeAt(i);
  }
  return { bytes, mimeType: mime };
}

/**
 * Renders an OpenGraph meta tag block or replaces placeholders in SPA index.html.
 */
export function injectShareOgIntoHtml(html, share, shareUrl) {
  const title = escapeHtml(share?.title || "Shared via Direct");
  const desc = escapeHtml(
    share?.description || "Private peer-to-peer shared file or album on Direct."
  );
  const url = escapeHtml(shareUrl);
  const hasCover = Boolean(share?.coverData);
  const previewUrl = hasCover
    ? escapeHtml(`${shareUrl.replace(/\?.*$/, "")}?preview=1`)
    : "";
  const mime = escapeHtml(share?.mimeType || "image/jpeg");

  const ogTags = [
    `<meta property="og:type" content="website" />`,
    `<meta property="og:title" content="${title}" />`,
    `<meta property="og:description" content="${desc}" />`,
    `<meta property="og:url" content="${url}" />`,
    hasCover ? `<meta property="og:image" content="${previewUrl}" />` : "",
    hasCover ? `<meta property="og:image:type" content="${mime}" />` : "",
    `<meta name="twitter:card" content="${hasCover ? "summary_large_image" : "summary"}" />`,
    `<meta name="twitter:title" content="${title}" />`,
    `<meta name="twitter:description" content="${desc}" />`,
    hasCover ? `<meta name="twitter:image" content="${previewUrl}" />` : "",
  ]
    .filter(Boolean)
    .join("\n    ");

  if (!html) {
    return `<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>${title}</title>
    ${ogTags}
  </head>
  <body>
    <p>${title}</p>
  </body>
</html>`;
  }

  // Support existing Direct web/index.html placeholders if present
  if (html.includes("{OG_TITLE}") || html.includes("{IMG_TYPE}")) {
    return html
      .replace(/\{OG_TITLE\}/g, title)
      .replace(/\{OG_DESCRIPTION\}/g, desc)
      .replace(/\{OG_URL\}/g, url)
      .replace(/\{OG_IMAGE\}/g, previewUrl)
      .replace(/\{IMG_TYPE\}/g, mime);
  }

  if (html.includes("</head>")) {
    return html.replace("</head>", `    ${ogTags}\n  </head>`);
  }
  return `${ogTags}\n${html}`;
}
