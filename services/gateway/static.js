/**
 * Static SPA file server for Direct Gateway v2 (serves web/dist):
 *   - Path-traversal safe resolution
 *   - Cache-Control: no-cache on /sw.js and /index.html
 *   - Cache-Control: public, max-age=31536000, immutable on /assets/*
 *   - Single-Page Application fallback to index.html for non-file routes
 */

import fs from "node:fs";
import path from "node:path";

const MIME_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".mjs": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".webp": "image/webp",
  ".gif": "image/gif",
  ".ico": "image/x-icon",
  ".woff": "font/woff",
  ".woff2": "font/woff2",
  ".ttf": "font/ttf",
  ".wasm": "application/wasm",
  ".txt": "text/plain; charset=utf-8",
  ".xml": "application/xml; charset=utf-8",
  ".webmanifest": "application/manifest+json; charset=utf-8",
};

function getMimeType(filePath) {
  const ext = path.extname(filePath).toLowerCase();
  return MIME_TYPES[ext] || "application/octet-stream";
}

function getCacheControl(urlPath) {
  if (urlPath === "/sw.js" || urlPath === "/index.html" || urlPath === "/") {
    return "no-cache";
  }
  if (urlPath.startsWith("/assets/")) {
    return "public, max-age=31536000, immutable";
  }
  return "public, max-age=3600";
}

export function createStaticHandler(staticDir) {
  const rootDir = staticDir ? path.resolve(staticDir) : "";

  return function serveStatic(req, res, pathname) {
    if (!rootDir || !fs.existsSync(rootDir)) {
      res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("SPA static directory not configured");
      return;
    }

    if (req.method !== "GET" && req.method !== "HEAD") {
      res.writeHead(405, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Method Not Allowed");
      return;
    }

    let decodedPath;
    try {
      decodedPath = decodeURIComponent(pathname || "/");
    } catch {
      res.writeHead(400, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Bad Request");
      return;
    }

    const rel = decodedPath === "/" ? "index.html" : decodedPath.replace(/^\/+/, "");
    const candidate = path.resolve(rootDir, rel);

    // Prevent directory traversal outside staticDir
    if (candidate !== rootDir && !candidate.startsWith(rootDir + path.sep)) {
      res.writeHead(403, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Forbidden");
      return;
    }

    let filePath = null;
    let effectiveUrlPath = decodedPath;

    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      filePath = candidate;
    } else if (!path.extname(rel) || !rel.startsWith("assets/")) {
      // SPA fallback to index.html for client-side routes (e.g. /p2p/..., /chat, /settings)
      const indexFile = path.join(rootDir, "index.html");
      if (fs.existsSync(indexFile) && fs.statSync(indexFile).isFile()) {
        filePath = indexFile;
        effectiveUrlPath = "/index.html";
      }
    }

    if (!filePath) {
      res.writeHead(404, { "Content-Type": "text/plain; charset=utf-8" });
      res.end("Not Found");
      return;
    }

    const stat = fs.statSync(filePath);
    res.writeHead(200, {
      "Content-Type": getMimeType(filePath),
      "Content-Length": stat.size,
      "Cache-Control": getCacheControl(effectiveUrlPath),
    });

    if (req.method === "HEAD") {
      res.end();
      return;
    }

    const stream = fs.createReadStream(filePath);
    stream.on("error", () => {
      if (!res.headersSent) {
        res.writeHead(500);
      }
      res.end();
    });
    stream.pipe(res);
  };
}
