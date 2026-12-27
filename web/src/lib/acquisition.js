/**
 * First-touch acquisition / referrer capture for Direct Web & PWA clients.
 *
 * Silently records where a user first came from (external document.referrer,
 * landing domain/path, UTM parameters, ?ref=/via= params) in localStorage so
 * requests forwarded over the P2P tunnel (where HTTP Referer & client IP are
 * not visible to the AI node) still carry clean, privacy-respecting origin
 * metadata in the `X-OMD-Acquisition` header.
 */

import { syncContentModeFromAcquisition } from './content-mode.js';

const STORAGE_KEY = 'direct_acq_v1';

const SELF_DOMAINS = [
  'disk.direct',
  'aiassistant.direct',
  'imagine.direct',
  'ai-agent.direct',
  'direct.app',
  'onmydisk.net',
  'onmydisk.com',
  'localhost',
  '127.0.0.1'
];

const HOST_ALIASES = {
  't.co': 'x.com',
  'twitter.com': 'x.com',
  'mobile.twitter.com': 'x.com',
  'mobile.x.com': 'x.com',
  'l.facebook.com': 'facebook.com',
  'lm.facebook.com': 'facebook.com',
  'm.facebook.com': 'facebook.com',
  'l.instagram.com': 'instagram.com',
  'out.reddit.com': 'reddit.com',
  'old.reddit.com': 'reddit.com',
  'new.reddit.com': 'reddit.com',
  'sh.reddit.com': 'reddit.com',
  'amp.reddit.com': 'reddit.com',
  'm.youtube.com': 'youtube.com',
  'youtu.be': 'youtube.com',
  'l.messenger.com': 'messenger.com',
  'lnkd.in': 'linkedin.com',
  't.me': 'telegram.org',
  'web.telegram.org': 'telegram.org',
  'news.ycombinator.com': 'hackernews',
  'com.google.android.googlequicksearchbox': 'google.com',
  'com.reddit.frontpage': 'reddit.com',
  'com.twitter.android': 'x.com',
  'org.telegram.messenger': 'telegram.org',
  'com.discord': 'discord.com',
  'com.linkedin.android': 'linkedin.com'
};

function isSelfHost(host) {
  if (!host) return true;
  const h = host.toLowerCase().trim();
  if (!h || h.endsWith('.local')) return true;
  for (const own of SELF_DOMAINS) {
    if (h === own || h.endsWith('.' + own)) return true;
  }
  return false;
}

export function normalizeReferrerHost(rawReferrer) {
  if (!rawReferrer || typeof rawReferrer !== 'string') return '';
  const trimmed = rawReferrer.trim();
  if (!trimmed) return '';
  try {
    let host = '';
    if (trimmed.startsWith('android-app://')) {
      host = trimmed.slice('android-app://'.length).split('/')[0].toLowerCase();
    } else {
      const parsed = new URL(trimmed);
      host = (parsed.hostname || '').toLowerCase();
    }
    if (!host) return '';
    if (host.startsWith('www.')) host = host.slice(4);
    if (isSelfHost(host)) return '';
    if (HOST_ALIASES[host]) return HOST_ALIASES[host];
    if (host.startsWith('google.') || host.includes('.google.')) return 'google.com';
    if (host.startsWith('yandex.') || host.includes('.yandex.')) return 'yandex.ru';
    if (host.endsWith('.bing.com') || host === 'bing.com') return 'bing.com';
    if (host.endsWith('.duckduckgo.com') || host === 'duckduckgo.com') return 'duckduckgo.com';
    if (host.endsWith('.reddit.com')) return 'reddit.com';
    if (host.endsWith('.github.com') || host === 'github.io' || host.endsWith('.github.io')) return 'github.com';
    if (host.endsWith('.aihorde.net') || host === 'aihorde.net') return 'aihorde.net';
    if (host.endsWith('.civitai.com') || host === 'civitai.com') return 'civitai.com';
    return host.slice(0, 64);
  } catch (_) {
    return '';
  }
}

function sanitizeVal(val, maxLen = 80) {
  if (!val || typeof val !== 'string') return '';
  return val.replace(/[\r\n\t]+/g, ' ').trim().slice(0, maxLen);
}

function readStored() {
  if (typeof window === 'undefined' || !window.localStorage) return null;
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' ? parsed : null;
  } catch (_) {
    return null;
  }
}

function writeStored(data) {
  if (typeof window === 'undefined' || !window.localStorage) return;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
  } catch (_) {}
}

/**
 * Capture first-touch acquisition details on page load.
 * Preserves earliest `first_seen` and first non-direct referrer/UTM attribution.
 */
export function captureFirstAcquisition() {
  if (typeof window === 'undefined') return null;
  try {
    const existing = readStored();
    const nowSec = Math.floor(Date.now() / 1000);

    const loc = window.location || {};
    const landingHost = sanitizeVal((loc.hostname || '').toLowerCase(), 64);
    const landingPath = sanitizeVal(loc.pathname || '/', 96);
    const params = new URLSearchParams(loc.search || '');

    const utmSource = sanitizeVal(params.get('utm_source') || params.get('ref') || params.get('via') || '', 64).toLowerCase();
    const utmMedium = sanitizeVal(params.get('utm_medium') || '', 48).toLowerCase();
    const utmCampaign = sanitizeVal(params.get('utm_campaign') || '', 64);

    const rawRef = sanitizeVal(typeof document !== 'undefined' ? (document.referrer || '') : '', 220);
    const refHost = normalizeReferrerHost(rawRef);

    // Strip query string from referrer if very long, keep clean URL up to 160 chars
    let cleanRef = '';
    if (refHost && rawRef) {
      try {
        const u = new URL(rawRef);
        cleanRef = sanitizeVal(`${u.origin}${u.pathname}`, 160);
      } catch (_) {
        cleanRef = sanitizeVal(rawRef, 160);
      }
    }

    if (existing) {
      let changed = false;
      // Upgrade attribution if previously 'direct' and we now observe a real external source/UTM
      if ((!existing.ref_host || existing.ref_host === 'direct') && (refHost || utmSource)) {
        existing.ref_host = refHost || utmSource;
        if (cleanRef) existing.referrer = cleanRef;
        changed = true;
      }
      if (!existing.utm_source && utmSource) {
        existing.utm_source = utmSource;
        changed = true;
      }
      if (!existing.utm_medium && utmMedium) {
        existing.utm_medium = utmMedium;
        changed = true;
      }
      if (!existing.utm_campaign && utmCampaign) {
        existing.utm_campaign = utmCampaign;
        changed = true;
      }
      if (!existing.landing_host && landingHost) {
        existing.landing_host = landingHost;
        changed = true;
      }
      if (changed) writeStored(existing);
      syncContentModeFromAcquisition(existing);
      return existing;
    }

    const record = {
      first_seen: nowSec,
      landing_host: landingHost,
      landing_path: landingPath,
      ref_host: refHost || utmSource || 'direct',
      referrer: cleanRef,
      utm_source: utmSource,
      utm_medium: utmMedium,
      utm_campaign: utmCampaign
    };
    writeStored(record);
    syncContentModeFromAcquisition(record);
    return record;
  } catch (_) {
    return null;
  }
}

export function getStoredAcquisition() {
  return readStored() || captureFirstAcquisition();
}

/**
 * Compact URL-encoded header value suitable for HTTP/P2P headers (<= 380 chars).
 */
export function getAcquisitionHeaderValue() {
  const data = getStoredAcquisition();
  if (!data) return '';
  try {
    const p = new URLSearchParams();
    if (data.ref_host) p.set('src', data.ref_host);
    if (data.landing_host) p.set('land', data.landing_host);
    if (data.landing_path && data.landing_path !== '/') p.set('path', data.landing_path.slice(0, 64));
    if (data.utm_source) p.set('us', data.utm_source);
    if (data.utm_medium) p.set('um', data.utm_medium);
    if (data.utm_campaign) p.set('uc', data.utm_campaign);
    if (data.first_seen) p.set('fs', String(data.first_seen));
    if (data.referrer) p.set('ref', data.referrer.slice(0, 140));
    const encoded = p.toString();
    return encoded.length <= 380 ? encoded : encoded.slice(0, 380);
  } catch (_) {
    return '';
  }
}
