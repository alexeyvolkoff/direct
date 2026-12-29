// Shared WASM preloader for ArtCraft editors (PDFCraft, WordCraft, GridCraft, DeckCraft).
// Streams the hashed *_bg.wasm into the browser HTTP cache while reporting real byte progress,
// so the user sees an accurate progress bar instead of a blank screen during first load.

const warmedWasmUrls = new Set();

export function formatMB(bytes) {
  if (!bytes || bytes <= 0) return '0.0';
  return (bytes / (1024 * 1024)).toFixed(1);
}

/**
 * Verify a Craft bundle's index.html via GET and stream-warm its *_bg.wasm.
 * Uses GET (never HEAD) because some reverse-proxy paths return 401 to HEAD.
 */
export async function preloadCraftBundle({
  basePath,
  expectedMarker = '',
  rawBytesHint = 0,
  signal = null,
  onProgress = () => {},
}) {
  onProgress({ phase: 'checking', percent: 4, loadedBytes: 0, totalBytes: rawBytesHint });

  const idxRes = await fetch(basePath + 'index.html', {
    method: 'GET',
    cache: 'force-cache',
    credentials: 'same-origin',
    signal,
  });
  const ct = (idxRes.headers.get('content-type') || '').toLowerCase();
  const html = idxRes.ok && ct.includes('text/html') ? await idxRes.text() : '';
  if (
    !idxRes.ok ||
    !ct.includes('text/html') ||
    (expectedMarker && !html.toLowerCase().includes(expectedMarker.toLowerCase()))
  ) {
    throw new Error(`${expectedMarker || 'Craft'} bundle not available`);
  }

  const wasmMatch = html.match(/['"](\.\/[^'"]+_bg\.wasm)['"]/i);
  if (!wasmMatch) {
    onProgress({ phase: 'initializing', percent: 94, loadedBytes: 0, totalBytes: 0 });
    return { ok: true, wasmUrl: '' };
  }

  const wasmRel = wasmMatch[1].replace(/^\.\//, '');
  const wasmUrl = basePath + wasmRel;

  if (warmedWasmUrls.has(wasmUrl)) {
    onProgress({ phase: 'initializing', percent: 94, loadedBytes: rawBytesHint, totalBytes: rawBytesHint });
    return { ok: true, wasmUrl, cached: true };
  }

  onProgress({ phase: 'downloading', percent: 6, loadedBytes: 0, totalBytes: rawBytesHint });

  try {
    const wasmRes = await fetch(wasmUrl, {
      method: 'GET',
      cache: 'default',
      credentials: 'same-origin',
      signal,
    });
    if (!wasmRes.ok) {
      throw new Error(`WASM HTTP ${wasmRes.status}`);
    }

    const clHeader = Number(wasmRes.headers.get('content-length') || 0);
    const isCompressed = Boolean(wasmRes.headers.get('content-encoding'));
    // When Content-Encoding: gzip is present, ReadableStream chunks are decompressed bytes,
    // while Content-Length is the compressed wire size — prefer rawBytesHint as denominator.
    let denom = isCompressed ? (rawBytesHint || clHeader * 3) : (clHeader || rawBytesHint);

    if (wasmRes.body && typeof wasmRes.body.getReader === 'function') {
      const reader = wasmRes.body.getReader();
      let received = 0;
      let lastReport = 0;
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        received += value ? value.byteLength : 0;
        if (denom && received > denom) denom = received;
        const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
        if (now - lastReport >= 75) {
          lastReport = now;
          const pct = denom > 0 ? Math.min(92, Math.max(6, Math.round((received / denom) * 92))) : 48;
          onProgress({
            phase: 'downloading',
            percent: pct,
            loadedBytes: received,
            totalBytes: denom,
          });
        }
      }
      onProgress({
        phase: 'initializing',
        percent: 95,
        loadedBytes: received,
        totalBytes: received || denom,
      });
    } else {
      await wasmRes.arrayBuffer();
      onProgress({ phase: 'initializing', percent: 95, loadedBytes: denom, totalBytes: denom });
    }
    warmedWasmUrls.add(wasmUrl);
  } catch (err) {
    if (err && err.name === 'AbortError') throw err;
    console.warn('[craft-preloader] WASM preload skipped:', err);
    onProgress({ phase: 'initializing', percent: 80, loadedBytes: 0, totalBytes: 0 });
  }

  return { ok: true, wasmUrl };
}

/**
 * Derive 1–2 uppercase initials from a Direct display name / username / email.
 */
export function computeAuthorInitials(name) {
  const clean = String(name || '').trim();
  if (!clean) return '';
  const base = clean.includes('@') ? clean.split('@')[0] : clean;
  const parts = base.split(/[\s._-]+/).filter(Boolean);
  if (parts.length >= 2) {
    return (Array.from(parts[0])[0] + Array.from(parts[1])[0]).toUpperCase();
  }
  return Array.from(base).slice(0, 2).join('').toUpperCase();
}

/**
 * Sync WordCraft's native localStorage prefs (`wordcraft.ui`, camelCase schema)
 * before the iframe boots:
 *   - hides the built-in titlebar Discord pill (`showDiscord: false`)
 *   - binds the logged-in Direct user's name & initials (`author`, `initials`)
 */
export function syncWordCraftPrefs({ authorName = '', initials = '' } = {}) {
  if (typeof window === 'undefined' || !window.localStorage) return;
  try {
    const raw = window.localStorage.getItem('wordcraft.ui');
    const obj = raw ? JSON.parse(raw) : {};
    if (!obj || typeof obj !== 'object') return;
    let changed = false;
    if ('show_discord' in obj) {
      delete obj.show_discord;
      changed = true;
    }
    if (obj.showDiscord !== false) {
      obj.showDiscord = false;
      changed = true;
    }
    const cleanAuthor = String(authorName || '').trim();
    if (cleanAuthor) {
      const nextInitials = String(initials || computeAuthorInitials(cleanAuthor)).trim().slice(0, 2);
      if (obj.author !== cleanAuthor) {
        obj.author = cleanAuthor;
        changed = true;
      }
      if (nextInitials && obj.initials !== nextInitials) {
        obj.initials = nextInitials;
        changed = true;
      }
    }
    if (changed) {
      window.localStorage.setItem('wordcraft.ui', JSON.stringify(obj));
    }
  } catch (_) {}
}

export function hideWordCraftDiscordPref() {
  syncWordCraftPrefs();
}
