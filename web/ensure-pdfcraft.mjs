// Ensures official PDFCraft WASM web bundle is present in web/public/pdfcraft/v0.23.2/
// before `vite build`. Kept out of Git because pdfcraft-web-*_bg.wasm is 116 MB raw
// (exceeding GitHub's 100 MB per-file limit). Cached in /tmp so CI & local rebuilds
// download the 47 MB release zip only once.
// Mobile APK/IPA builds set COMPRESS_ASSETS=0 (or SKIP_PDFCRAFT=1) and skip this bundle.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { execFileSync } from 'node:child_process';

const VERSION = '0.23.2';
const ZIP_NAME = `pdfcraft-web-${VERSION}.zip`;
const DOWNLOAD_URL = `https://github.com/storytold/pdfcraft/releases/download/v${VERSION}/${ZIP_NAME}`;

const ROOT = process.cwd();
const DEST_DIR = path.join(ROOT, 'public', 'pdfcraft', `v${VERSION}`);
const MARKER = path.join(DEST_DIR, 'index.html');
const UID_TAG = typeof process.getuid === 'function' ? String(process.getuid()) : 'user';
const CACHE_DIR = process.env.PDFCRAFT_CACHE_DIR || path.join(os.tmpdir(), `direct-pdfcraft-cache-${UID_TAG}`);
const CACHE_ZIP = path.join(CACHE_DIR, ZIP_NAME);

if (process.env.SKIP_PDFCRAFT === '1' || process.env.COMPRESS_ASSETS === '0') {
  fs.rmSync(path.join(ROOT, 'public', 'pdfcraft'), { recursive: true, force: true });
  console.log('[ensure-pdfcraft] skipped & cleaned (mobile / SKIP_PDFCRAFT=1)');
  process.exit(0);
}

if (fs.existsSync(MARKER)) {
  console.log(`[ensure-pdfcraft] already present: public/pdfcraft/v${VERSION}`);
  process.exit(0);
}

fs.mkdirSync(CACHE_DIR, { recursive: true });

if (!fs.existsSync(CACHE_ZIP) || fs.statSync(CACHE_ZIP).size < 10_000_000) {
  console.log(`[ensure-pdfcraft] downloading ${DOWNLOAD_URL} ...`);
  const tmpZip = CACHE_ZIP + '.part';
  execFileSync('curl', ['-fsSL', '--retry', '3', '-o', tmpZip, DOWNLOAD_URL], { stdio: 'inherit' });
  fs.renameSync(tmpZip, CACHE_ZIP);
}

const tmpExtract = fs.mkdtempSync(path.join(os.tmpdir(), 'pdfcraft-extract-'));
try {
  execFileSync('unzip', ['-q', '-o', CACHE_ZIP, '-d', tmpExtract], { stdio: 'inherit' });
  const innerDir = path.join(tmpExtract, `pdfcraft-web-${VERSION}`);
  const srcDir = fs.existsSync(innerDir) ? innerDir : tmpExtract;
  fs.rmSync(DEST_DIR, { recursive: true, force: true });
  fs.mkdirSync(DEST_DIR, { recursive: true });

  // Copy only web runtime files (skip README/HOSTING/licenses bloat)
  const keepEntries = new Set(['index.html', 'snippets', 'models']);
  for (const ent of fs.readdirSync(srcDir, { withFileTypes: true })) {
    const isRuntime =
      keepEntries.has(ent.name) ||
      ent.name.endsWith('.js') ||
      ent.name.endsWith('.wasm') ||
      ent.name.endsWith('.ico');
    if (!isRuntime) continue;
    fs.cpSync(path.join(srcDir, ent.name), path.join(DEST_DIR, ent.name), { recursive: true });
  }
  console.log(`[ensure-pdfcraft] ready in public/pdfcraft/v${VERSION}`);
} finally {
  fs.rmSync(tmpExtract, { recursive: true, force: true });
}
