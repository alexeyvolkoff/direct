import { HttpDrive, createWebRTCTransport } from './http-drive.js';

export const APP_PROXY_MIME = 'application/x-web-app';
const REGISTRY_STORAGE_KEY = 'omd_proxied_apps_v1';
const COOKIE_STORAGE_PREFIX = 'omd_app_cookies_v1:';
// Cap open-ended Range: bytes=N- requests to 2 MB chunks so <video>/<audio>
// players start and seek immediately over WebRTC DataChannels without buffering
// entire multi-megabyte media files in memory.
const MAX_OPEN_RANGE_BYTES = 2 * 1024 * 1024;

// `${linkId}:${slug}` -> { linkId, slug, name, port, entryPath, icon, description }
const proxiedApps = new Map();
// `${linkId}:${port}` -> HttpDrive
const portDrives = new Map();
// linkId -> Array<AppItem>
const discoveredAppsCache = new Map();
// linkId -> Promise<Array<AppItem>>
const inFlightDiscovery = new Map();

let swBridgeInitialized = false;

function hydrateRegistryFromSession() {
    if (typeof sessionStorage === 'undefined') return;
    try {
        const raw = sessionStorage.getItem(REGISTRY_STORAGE_KEY);
        if (!raw) return;
        const parsed = JSON.parse(raw);
        if (Array.isArray(parsed)) {
            for (const entry of parsed) {
                if (entry && entry.linkId && entry.slug && entry.port > 0) {
                    proxiedApps.set(`${entry.linkId}:${entry.slug}`, entry);
                }
            }
        }
    } catch (_) {}
}

function persistRegistryToSession() {
    if (typeof sessionStorage === 'undefined') return;
    try {
        sessionStorage.setItem(REGISTRY_STORAGE_KEY, JSON.stringify(Array.from(proxiedApps.values())));
    } catch (_) {}
}

hydrateRegistryFromSession();

export function registerProxiedApp(linkId, appDef) {
    if (!linkId || !appDef || !appDef.slug) return null;
    const slug = String(appDef.slug).trim().toLowerCase();
    const port = parseInt(appDef.port, 10);
    if (!slug || isNaN(port) || port <= 0) return null;
    let entryPath = String(appDef.entryPath || '/').trim() || '/';
    if (!entryPath.startsWith('/')) entryPath = '/' + entryPath;
    const normalized = {
        linkId: String(linkId),
        slug,
        name: String(appDef.name || slug.charAt(0).toUpperCase() + slug.slice(1)),
        port,
        entryPath,
        icon: String(appDef.icon || slug),
        description: String(appDef.description || '')
    };
    proxiedApps.set(`${linkId}:${slug}`, normalized);
    persistRegistryToSession();
    return normalized;
}

export function getProxiedApp(linkId, slug) {
    if (!linkId || !slug) return null;
    const key = `${linkId}:${String(slug).trim().toLowerCase()}`;
    return proxiedApps.get(key) || null;
}

export function buildAppProxyUrl(linkId, slug, subPath = null) {
    const app = getProxiedApp(linkId, slug);
    const effPath = subPath != null ? subPath : (app ? app.entryPath : '/');
    const cleanPath = effPath.startsWith('/') ? effPath : '/' + effPath;
    return `/__app/${encodeURIComponent(linkId)}/${encodeURIComponent(slug)}${cleanPath}`;
}

export function getPortDrive(linkId, port) {
    const p = parseInt(port, 10);
    const key = `${linkId}:${p}`;
    let drive = portDrives.get(key);
    if (drive && !drive.closed) return drive;
    drive = new HttpDrive({
        targetLinkId: linkId,
        port: p,
        maxConns: 16,
        connectTimeoutMs: 25000,
        headerTimeoutMs: 120000,
        isPrivateMode: true
    });
    portDrives.set(key, drive);
    return drive;
}

export function setPortDrive(linkId, port, drive) {
    portDrives.set(`${linkId}:${parseInt(port, 10)}`, drive);
}

export function closePortDrive(linkId, port) {
    const key = `${linkId}:${parseInt(port, 10)}`;
    const drive = portDrives.get(key);
    if (drive) {
        try { drive.close(); } catch (_) {}
        portDrives.delete(key);
    }
}

export function closeAppProxyDrivesForNode(linkId) {
    for (const [key, drive] of portDrives.entries()) {
        if (key.startsWith(`${linkId}:`)) {
            try { drive.close(); } catch (_) {}
            portDrives.delete(key);
        }
    }
    discoveredAppsCache.delete(linkId);
}

// ── Isolated Per-(linkId, slug) Cookie Jar ──────────────────────────────────

function loadCookieJar(linkId, slug) {
    if (typeof sessionStorage === 'undefined') return {};
    try {
        const raw = sessionStorage.getItem(`${COOKIE_STORAGE_PREFIX}${linkId}:${slug}`);
        return raw ? JSON.parse(raw) : {};
    } catch (_) {
        return {};
    }
}

function saveCookieJar(linkId, slug, jar) {
    if (typeof sessionStorage === 'undefined') return;
    try {
        sessionStorage.setItem(`${COOKIE_STORAGE_PREFIX}${linkId}:${slug}`, JSON.stringify(jar));
    } catch (_) {}
}

function storeSetCookieHeaders(linkId, slug, rawHeaders) {
    if (!Array.isArray(rawHeaders) || rawHeaders.length === 0) return;
    let jar = null;
    let mutated = false;
    const now = Date.now();

    for (const [k, v] of rawHeaders) {
        if (!k || k.toLowerCase() !== 'set-cookie' || !v) continue;
        if (!jar) jar = loadCookieJar(linkId, slug);
        const parts = String(v).split(';').map((s) => s.trim());
        const firstEq = parts[0].indexOf('=');
        if (firstEq <= 0) continue;
        const cName = parts[0].slice(0, firstEq).trim();
        const cVal = parts[0].slice(firstEq + 1);
        if (!cName) continue;

        let expiresAt = null;
        let cookiePath = '/';
        let deleted = cVal === '' || cVal === 'deleted';

        for (let i = 1; i < parts.length; i++) {
            const attr = parts[i];
            const eq = attr.indexOf('=');
            const ak = (eq >= 0 ? attr.slice(0, eq) : attr).trim().toLowerCase();
            const av = eq >= 0 ? attr.slice(eq + 1).trim() : '';
            if (ak === 'max-age') {
                const secs = parseInt(av, 10);
                if (!isNaN(secs)) {
                    if (secs <= 0) deleted = true;
                    else expiresAt = now + secs * 1000;
                }
            } else if (ak === 'expires' && expiresAt === null) {
                const ts = Date.parse(av);
                if (!isNaN(ts)) {
                    if (ts <= now) deleted = true;
                    else expiresAt = ts;
                }
            } else if (ak === 'path' && av) {
                cookiePath = av.startsWith('/') ? av : '/' + av;
            }
        }

        if (deleted) {
            delete jar[cName];
        } else {
            jar[cName] = { value: cVal, path: cookiePath, expiresAt };
        }
        mutated = true;
    }

    if (mutated && jar) {
        saveCookieJar(linkId, slug, jar);
    }
}

function getCookieHeaderForPath(linkId, slug, reqPath) {
    const jar = loadCookieJar(linkId, slug);
    const entries = Object.entries(jar);
    if (entries.length === 0) return '';
    const now = Date.now();
    const cleanPath = (reqPath || '/').split('?')[0] || '/';
    const pairs = [];
    let expiredFound = false;

    for (const [name, meta] of entries) {
        if (!meta || typeof meta !== 'object') continue;
        if (meta.expiresAt && meta.expiresAt <= now) {
            delete jar[name];
            expiredFound = true;
            continue;
        }
        const cPath = meta.path || '/';
        if (cleanPath === cPath || cleanPath.startsWith(cPath.endsWith('/') ? cPath : cPath + '/') || cPath === '/') {
            pairs.push(`${name}=${meta.value}`);
        }
    }
    if (expiredFound) saveCookieJar(linkId, slug, jar);
    return pairs.join('; ');
}

// ── Header Rewriting & Early HTML Bootstrap Injection ───────────────────────

const DROPPED_REQ_HEADERS = new Set([
    'host',
    'connection',
    'keep-alive',
    'accept-encoding',
    'content-length',
    'transfer-encoding',
    'cookie',
    'origin',
    'referer',
    'sec-fetch-dest',
    'sec-fetch-mode',
    'sec-fetch-site',
    'sec-fetch-user',
    'upgrade-insecure-requests'
]);

const DROPPED_RES_HEADERS = new Set([
    'set-cookie',
    'x-frame-options',
    'content-length',
    'transfer-encoding',
    'connection',
    'keep-alive',
    'cross-origin-opener-policy',
    'cross-origin-embedder-policy',
    'cross-origin-resource-policy'
]);

function sanitizeCsp(cspValue) {
    if (!cspValue) return '';
    // Multiple CSP headers joined by ", " must each be sanitized independently
    return String(cspValue)
        .split(',')
        .map((policy) =>
            policy
                .split(';')
                .map((d) => d.trim())
                .filter((d) => d && !d.toLowerCase().startsWith('frame-ancestors'))
                .join('; ')
        )
        .filter(Boolean)
        .join(', ');
}

function normalizeProxySubPath(rawPath, linkId, slug) {
    const prefix = `/__app/${encodeURIComponent(linkId)}/${encodeURIComponent(slug)}`;
    const rawPrefix = `/__app/${linkId}/${slug}`;
    let p = rawPath || '/';
    if (p.startsWith(prefix)) {
        p = p.slice(prefix.length) || '/';
    } else if (p.startsWith(rawPrefix)) {
        p = p.slice(rawPrefix.length) || '/';
    }
    if (!p.startsWith('/')) p = '/' + p;
    return p;
}

function rewriteLocationHeader(locationVal, linkId, slug, port, currentRealPath) {
    if (!locationVal) return null;
    const prefix = `/__app/${encodeURIComponent(linkId)}/${encodeURIComponent(slug)}`;
    const trimmed = String(locationVal).trim();

    try {
        if (/^https?:\/\//i.test(trimmed)) {
            const u = new URL(trimmed);
            const isLocalAppOrigin =
                ((u.hostname === '127.0.0.1' || u.hostname === 'localhost' || u.hostname === '0.0.0.0') &&
                    (u.port === String(port) || u.port === '')) ||
                (typeof window !== 'undefined' && u.host === window.location.host);
            if (!isLocalAppOrigin) {
                return trimmed; // External OAuth/link redirect stays untouched
            }
            const sub = normalizeProxySubPath(u.pathname, linkId, slug);
            return `${prefix}${sub}${u.search}${u.hash}`;
        }
        const resolved = new URL(trimmed, `http://127.0.0.1:${port}${currentRealPath || '/'}`);
        const sub = normalizeProxySubPath(resolved.pathname, linkId, slug);
        return `${prefix}${sub}${resolved.search}${resolved.hash}`;
    } catch (_) {
        return trimmed.startsWith('/') ? `${prefix}${trimmed}` : `${prefix}/${trimmed}`;
    }
}

function injectAppProxyBootstrap(htmlText, linkId, slug, realPathWithQuery, extraBootstrapJs = '') {
    const safeLinkId = JSON.stringify(String(linkId));
    const safeSlug = JSON.stringify(String(slug));
    const safeRealPath = JSON.stringify(String(realPathWithQuery || '/'));
    const prefix = `/__app/${encodeURIComponent(linkId)}/${encodeURIComponent(slug)}`;
    const safePrefix = JSON.stringify(prefix);

    const snippet = `<script data-omd-app-proxy="1">(function(){` +
        `var L=${safeLinkId},S=${safeSlug},P=${safePrefix},R=${safeRealPath};` +
        (extraBootstrapJs || '') +
        `function reg(){try{if(navigator.serviceWorker&&navigator.serviceWorker.controller){` +
        `navigator.serviceWorker.controller.postMessage({type:"REGISTER_APP_CLIENT",linkId:L,appSlug:S});` +
        `}}catch(e){}}` +
        `reg();` +
        `if(navigator.serviceWorker){try{navigator.serviceWorker.addEventListener("controllerchange",reg);}catch(e){}}` +
        `try{if(location.pathname.indexOf("/__app/")===0){` +
        `var target=R+(location.hash||"");` +
        `history.replaceState(history.state,"",target);` +
        `}}catch(e){}` +
        `try{if(S==="comfyui"&&typeof WebSocket==="function"){` +
        `var NativeWS=WebSocket;` +
        `function PolledWS(url,protos){` +
        `var u=new URL(String(url),location.href);` +
        `if(u.host!==location.host||(u.pathname!=="/ws"&&u.pathname!=="/api/ws")){return protos?new NativeWS(url,protos):new NativeWS(url);}` +
        `var self=new EventTarget();self.url=u.href;self.protocol="";self.extensions="";self.binaryType="arraybuffer";self.bufferedAmount=0;` +
        `self.CONNECTING=0;self.OPEN=1;self.CLOSING=2;self.CLOSED=3;self.readyState=0;` +
        `self.onopen=null;self.onmessage=null;self.onerror=null;self.onclose=null;` +
        `var cid=u.searchParams.get("clientId")||"",since=0,closed=false,timer=null;` +
        `function emit(t,ev){if(typeof self["on"+t]==="function"){try{self["on"+t](ev);}catch(_){}}self.dispatchEvent(ev);}` +
        `async function tick(){if(closed)return;try{` +
        `var r=await fetch("/api/omd_ws_poll?clientId="+encodeURIComponent(cid)+"&since="+since,{cache:"no-store"});` +
        `if(r.ok){var d=await r.json();if(d.sid&&!cid)cid=d.sid;if(typeof d.seq==="number"&&d.seq>since)since=d.seq;` +
        `if(self.readyState===0){self.readyState=1;emit("open",new Event("open"));}` +
        `var evs=d.events||[];for(var i=0;i<evs.length;i++){emit("message",new MessageEvent("message",{data:JSON.stringify(evs[i])}));}}` +
        `}catch(_){}if(!closed){timer=setTimeout(tick,750);}}` +
        `self.send=function(){};self.close=function(){if(closed)return;closed=true;if(timer)clearTimeout(timer);self.readyState=3;emit("close",new CloseEvent("close",{wasClean:true,code:1000}));};` +
        `setTimeout(tick,10);return self;` +
        `}` +
        `PolledWS.CONNECTING=0;PolledWS.OPEN=1;PolledWS.CLOSING=2;PolledWS.CLOSED=3;PolledWS.prototype=NativeWS.prototype;` +
        `window.WebSocket=PolledWS;` +
        `}else if(typeof WebSocket==="function"&&window.parent&&window.parent!==window){` +
        `var NativeWS2=WebSocket;` +
        `function P2PWS(url,protos){` +
        `var u;try{u=new URL(String(url),location.href);}catch(_){return protos?new NativeWS2(url,protos):new NativeWS2(url);}` +
        `if(u.host!==location.host){return protos?new NativeWS2(url,protos):new NativeWS2(url);}` +
        `var self=new EventTarget();self.url=u.href;self.protocol="";self.extensions="";self.binaryType="blob";self.bufferedAmount=0;` +
        `self.CONNECTING=0;self.OPEN=1;self.CLOSING=2;self.CLOSED=3;self.readyState=0;` +
        `self.onopen=null;self.onmessage=null;self.onerror=null;self.onclose=null;` +
        `var mc=new MessageChannel(),port=mc.port1,closed=false;` +
        `function emit(t,ev){if(typeof self["on"+t]==="function"){try{self["on"+t](ev);}catch(_){}}self.dispatchEvent(ev);}` +
        `port.onmessage=function(me){var m=me.data||{};` +
        `if(m.type==="open"){self.protocol=m.protocol||"";self.readyState=1;emit("open",new Event("open"));}` +
        `else if(m.type==="message"){var d=m.data;if(m.binary&&self.binaryType==="blob"){d=new Blob([m.data]);}emit("message",new MessageEvent("message",{data:d}));}` +
        `else if(m.type==="error"){emit("error",new Event("error"));}` +
        `else if(m.type==="close"){if(!closed){closed=true;self.readyState=3;emit("close",new CloseEvent("close",{code:m.code||1000,reason:m.reason||"",wasClean:!!m.wasClean}));try{port.close();}catch(_){}}}` +
        `};` +
        `self.send=function(data){if(self.readyState!==1)return;` +
        `if(typeof data==="string"){port.postMessage({type:"send",binary:false,data:data});}` +
        `else if(data instanceof ArrayBuffer){var cp=data.slice(0);port.postMessage({type:"send",binary:true,data:cp},[cp]);}` +
        `else if(ArrayBuffer.isView(data)){var cp2=data.buffer.slice(data.byteOffset,data.byteOffset+data.byteLength);port.postMessage({type:"send",binary:true,data:cp2},[cp2]);}` +
        `else if(typeof Blob!=="undefined"&&data instanceof Blob){data.arrayBuffer().then(function(ab){if(self.readyState===1)port.postMessage({type:"send",binary:true,data:ab},[ab]);});}` +
        `};` +
        `self.close=function(code,reason){if(closed)return;closed=true;self.readyState=2;try{port.postMessage({type:"close",code:code||1000,reason:reason||""});}catch(_){}` +
        `self.readyState=3;emit("close",new CloseEvent("close",{code:code||1000,reason:reason||"",wasClean:true}));try{port.close();}catch(_){}};` +
        `var protoList=Array.isArray(protos)?protos:(protos?[String(protos)]:[]);` +
        `window.parent.postMessage({type:"OMD_APP_WS_OPEN",linkId:L,appSlug:S,path:u.pathname+u.search,protocols:protoList},"*",[mc.port2]);` +
        `return self;` +
        `}` +
        `P2PWS.CONNECTING=0;P2PWS.OPEN=1;P2PWS.CLOSING=2;P2PWS.CLOSED=3;P2PWS.prototype=NativeWS2.prototype;` +
        `window.WebSocket=P2PWS;` +
        `}}catch(e){}` +
        `function notify(){try{if(window.parent&&window.parent!==window){` +
        `window.parent.postMessage({type:"OMD_APP_PROXY_STATE",linkId:L,appSlug:S,path:location.pathname+location.search+location.hash,title:document.title||""},"*");` +
        `}}catch(e){}}` +
        `try{var ps=history.pushState,rs=history.replaceState;` +
        `history.pushState=function(){var r=ps.apply(this,arguments);notify();return r;};` +
        `history.replaceState=function(){var r=rs.apply(this,arguments);notify();return r;};` +
        `window.addEventListener("popstate",notify);` +
        `window.addEventListener("DOMContentLoaded",notify);` +
        `window.addEventListener("load",notify);` +
        `}catch(e){}` +
        `})();</script>`;

    const headMatch = /<head(\s[^>]*)?>/i.exec(htmlText);
    if (headMatch) {
        const insertIdx = headMatch.index + headMatch[0].length;
        return htmlText.slice(0, insertIdx) + snippet + htmlText.slice(insertIdx);
    }
    if (/<!doctype\s+html[^>]*>/i.test(htmlText)) {
        return htmlText.replace(/<!doctype\s+html[^>]*>/i, (m) => m + snippet);
    }
    return snippet + htmlText;
}

// ── Generic RFC 6455 WebSocket Tunnel over Direct WebRTC P2P ────────────────

function wsConcat(a, b) {
    const out = new Uint8Array(a.length + b.length);
    out.set(a, 0);
    out.set(b, a.length);
    return out;
}

function wsEncodeClientFrame(opcode, payloadBytes) {
    const payload = payloadBytes instanceof Uint8Array ? payloadBytes : new Uint8Array(payloadBytes || 0);
    const len = payload.length;
    let headerLen = 2;
    if (len >= 126 && len <= 65535) headerLen += 2;
    else if (len > 65535) headerLen += 8;
    const mask = new Uint8Array(4);
    crypto.getRandomValues(mask);
    const frame = new Uint8Array(headerLen + 4 + len);
    frame[0] = 0x80 | (opcode & 0x0f);
    let off = 2;
    if (len < 126) {
        frame[1] = 0x80 | len;
    } else if (len <= 65535) {
        frame[1] = 0x80 | 126;
        frame[2] = (len >> 8) & 0xff;
        frame[3] = len & 0xff;
        off = 4;
    } else {
        frame[1] = 0x80 | 127;
        const hi = Math.floor(len / 0x100000000);
        const lo = len >>> 0;
        frame[2] = (hi >>> 24) & 0xff;
        frame[3] = (hi >>> 16) & 0xff;
        frame[4] = (hi >>> 8) & 0xff;
        frame[5] = hi & 0xff;
        frame[6] = (lo >>> 24) & 0xff;
        frame[7] = (lo >>> 16) & 0xff;
        frame[8] = (lo >>> 8) & 0xff;
        frame[9] = lo & 0xff;
        off = 10;
    }
    frame.set(mask, off);
    off += 4;
    for (let i = 0; i < len; i++) {
        frame[off + i] = payload[i] ^ mask[i & 3];
    }
    return frame;
}

function sendRawBytesChunked(transport, bytes) {
    const CHUNK = 16384;
    for (let off = 0; off < bytes.length; off += CHUNK) {
        if (!transport.isOpen) break;
        transport.send(bytes.slice(off, Math.min(bytes.length, off + CHUNK)));
    }
}

async function openProxiedWebSocket(reqData, port) {
    const { linkId, appSlug, path = '/', protocols = [] } = reqData;
    const app = getProxiedApp(linkId, appSlug);
    if (!app) {
        port.postMessage({ type: 'error' });
        port.postMessage({ type: 'close', code: 1006, reason: 'App not registered', wasClean: false });
        return;
    }

    const realPath = normalizeProxySubPath(path || '/', linkId, appSlug);
    const transport = createWebRTCTransport(linkId, '/api/signaling', app.port);
    let handshakeDone = false;
    let closed = false;
    let rxBuf = new Uint8Array(0);
    let fragOpcode = 0;
    let fragChunks = [];
    const textDecoder = new TextDecoder();
    const textEncoder = new TextEncoder();

    const finishClose = (code = 1006, reason = '', wasClean = false) => {
        if (closed) return;
        closed = true;
        try { transport.close(); } catch (_) {}
        try { port.postMessage({ type: 'close', code, reason, wasClean }); } catch (_) {}
        try { port.close(); } catch (_) {}
    };

    const parseFrames = () => {
        while (!closed && rxBuf.length >= 2) {
            const b0 = rxBuf[0];
            const b1 = rxBuf[1];
            const fin = (b0 & 0x80) !== 0;
            const opcode = b0 & 0x0f;
            const masked = (b1 & 0x80) !== 0;
            let len = b1 & 0x7f;
            let off = 2;
            if (len === 126) {
                if (rxBuf.length < 4) return;
                len = (rxBuf[2] << 8) | rxBuf[3];
                off = 4;
            } else if (len === 127) {
                if (rxBuf.length < 10) return;
                const hi = ((rxBuf[2] << 24) >>> 0) + (rxBuf[3] << 16) + (rxBuf[4] << 8) + rxBuf[5];
                const lo = ((rxBuf[6] << 24) >>> 0) + (rxBuf[7] << 16) + (rxBuf[8] << 8) + rxBuf[9];
                len = hi * 0x100000000 + lo;
                off = 10;
            }
            const maskLen = masked ? 4 : 0;
            if (rxBuf.length < off + maskLen + len) return;
            const payload = rxBuf.slice(off + maskLen, off + maskLen + len);
            if (masked) {
                const mk = rxBuf.subarray(off, off + 4);
                for (let i = 0; i < payload.length; i++) payload[i] ^= mk[i & 3];
            }
            rxBuf = rxBuf.slice(off + maskLen + len);

            if (opcode === 0x8) {
                let code = 1000;
                let reason = '';
                if (payload.length >= 2) {
                    code = (payload[0] << 8) | payload[1];
                    if (payload.length > 2) reason = textDecoder.decode(payload.subarray(2));
                }
                finishClose(code, reason, true);
                return;
            }
            if (opcode === 0x9) {
                try { sendRawBytesChunked(transport, wsEncodeClientFrame(0xA, payload)); } catch (_) {}
                continue;
            }
            if (opcode === 0xA) continue;

            if (opcode === 0x1 || opcode === 0x2) {
                if (fin) {
                    if (opcode === 0x1) {
                        port.postMessage({ type: 'message', binary: false, data: textDecoder.decode(payload) });
                    } else {
                        const ab = payload.buffer.slice(payload.byteOffset, payload.byteOffset + payload.byteLength);
                        port.postMessage({ type: 'message', binary: true, data: ab }, [ab]);
                    }
                } else {
                    fragOpcode = opcode;
                    fragChunks = [payload];
                }
            } else if (opcode === 0x0 && fragOpcode) {
                fragChunks.push(payload);
                if (fin) {
                    const total = fragChunks.reduce((s, c) => s + c.length, 0);
                    const merged = new Uint8Array(total);
                    let p = 0;
                    for (const c of fragChunks) { merged.set(c, p); p += c.length; }
                    const op = fragOpcode;
                    fragOpcode = 0;
                    fragChunks = [];
                    if (op === 0x1) {
                        port.postMessage({ type: 'message', binary: false, data: textDecoder.decode(merged) });
                    } else {
                        port.postMessage({ type: 'message', binary: true, data: merged.buffer }, [merged.buffer]);
                    }
                }
            }
        }
    };

    const onData = (bytes) => {
        if (closed || !bytes || bytes.length === 0) return;
        rxBuf = wsConcat(rxBuf, bytes);
        if (!handshakeDone) {
            let hdrEnd = -1;
            for (let i = 0; i < rxBuf.length - 3; i++) {
                if (rxBuf[i] === 13 && rxBuf[i + 1] === 10 && rxBuf[i + 2] === 13 && rxBuf[i + 3] === 10) {
                    hdrEnd = i;
                    break;
                }
            }
            if (hdrEnd < 0) return;
            const headText = textDecoder.decode(rxBuf.subarray(0, hdrEnd));
            rxBuf = rxBuf.slice(hdrEnd + 4);
            const firstLine = headText.split('\r\n')[0] || '';
            if (!/\s101\b/.test(firstLine)) {
                port.postMessage({ type: 'error' });
                finishClose(1006, 'WebSocket upgrade rejected', false);
                return;
            }
            const protoMatch = /^sec-websocket-protocol:\s*(.+)$/im.exec(headText);
            handshakeDone = true;
            port.postMessage({ type: 'open', protocol: protoMatch ? protoMatch[1].trim() : '' });
        }
        parseFrames();
    };

    port.onmessage = (ev) => {
        const m = ev.data || {};
        if (m.type === 'send' && handshakeDone && !closed && transport.isOpen) {
            try {
                const raw = m.binary ? new Uint8Array(m.data) : textEncoder.encode(String(m.data || ''));
                const frame = wsEncodeClientFrame(m.binary ? 0x2 : 0x1, raw);
                sendRawBytesChunked(transport, frame);
            } catch (_) {
                finishClose(1006, 'Send failed', false);
            }
        } else if (m.type === 'close') {
            try {
                if (handshakeDone && transport.isOpen) {
                    const code = m.code || 1000;
                    const reasonBytes = textEncoder.encode(String(m.reason || ''));
                    const closePayload = new Uint8Array(2 + reasonBytes.length);
                    closePayload[0] = (code >> 8) & 0xff;
                    closePayload[1] = code & 0xff;
                    closePayload.set(reasonBytes, 2);
                    sendRawBytesChunked(transport, wsEncodeClientFrame(0x8, closePayload));
                }
            } catch (_) {}
            finishClose(m.code || 1000, m.reason || '', true);
        }
    };

    try {
        await transport.connect(onData, () => finishClose(1006, 'Tunnel closed', false), 25000);
        const keyBytes = new Uint8Array(16);
        crypto.getRandomValues(keyBytes);
        const wsKey = btoa(String.fromCharCode(...keyBytes));
        let req = `GET ${realPath} HTTP/1.1\r\n` +
            `Host: 127.0.0.1:${app.port}\r\n` +
            `Upgrade: websocket\r\n` +
            `Connection: Upgrade\r\n` +
            `Sec-WebSocket-Key: ${wsKey}\r\n` +
            `Sec-WebSocket-Version: 13\r\n` +
            `Origin: http://127.0.0.1:${app.port}\r\n`;
        if (Array.isArray(protocols) && protocols.length > 0) {
            req += `Sec-WebSocket-Protocol: ${protocols.join(', ')}\r\n`;
        }
        const cookieStr = getCookieHeaderForPath(linkId, appSlug, realPath);
        if (cookieStr) req += `Cookie: ${cookieStr}\r\n`;
        req += `\r\n`;
        sendRawBytesChunked(transport, textEncoder.encode(req));
    } catch (err) {
        console.warn('[AppProxy] P2P WebSocket failed:', appSlug, realPath, err?.message || err);
        port.postMessage({ type: 'error' });
        finishClose(1006, err?.message || 'WebSocket tunnel failed', false);
    }
}

// ── Core Proxy Request Handler ──────────────────────────────────────────────

const GZIP_WORTHY_EXT_RE = /\.(?:js|mjs|cjs|css|wasm|svg|json|map|txt|xml|ttf|otf|eot)(?:$|\?)/i;

export async function executeProxiedFetch(reqData, opts = {}) {
    const { linkId, appSlug, path, method = 'GET', headers = {}, bodyBuffer = null, referrer = '' } = reqData;
    const { replyPort = null, signal = null } = opts;
    let app = getProxiedApp(linkId, appSlug);
    if (!app) {
        // Attempt on-demand node discovery if tab reloaded directly on an app URL
        try {
            await discoverNodeApps(linkId, { force: true });
            app = getProxiedApp(linkId, appSlug);
        } catch (_) {}
    }
    if (!app) {
        return {
            status: 404,
            statusText: 'App Not Registered',
            headers: { 'Content-Type': 'text/plain; charset=utf-8' },
            bodyBuffer: new TextEncoder().encode(`App "${appSlug}" is not available on this node.`).buffer
        };
    }

    const realPath = normalizeProxySubPath(path || '/', linkId, appSlug);
    const localOrigin = `http://127.0.0.1:${app.port}`;
    const outHeaders = [['Host', `127.0.0.1:${app.port}`]];
    let reqContentType = '';

    for (const [k, v] of Object.entries(headers || {})) {
        const kl = k.toLowerCase();
        if (kl === 'content-type') reqContentType = String(v).toLowerCase();
        if (DROPPED_REQ_HEADERS.has(kl)) continue;
        if (kl.startsWith('x-omd-')) continue;
        let headerVal = String(v);
        if (kl === 'range') {
            const openRange = /^bytes=(\d+)-\s*$/i.exec(headerVal);
            if (openRange) {
                const start = parseInt(openRange[1], 10);
                if (!isNaN(start) && start >= 0) {
                    headerVal = `bytes=${start}-${start + MAX_OPEN_RANGE_BYTES - 1}`;
                }
            }
        }
        outHeaders.push([k, headerVal]);
    }

    const upperMethod = String(method || 'GET').toUpperCase();
    // Request gzip on large static text/JS/CSS/WASM assets to cut WebRTC transfer by ~3x,
    // then decompress natively in the host window via DecompressionStream('gzip').
    if (upperMethod === 'GET' && typeof DecompressionStream === 'function' && GZIP_WORTHY_EXT_RE.test(realPath)) {
        outHeaders.push(['Accept-Encoding', 'gzip']);
    }
    if (upperMethod !== 'GET' && upperMethod !== 'HEAD') {
        outHeaders.push(['Origin', localOrigin]);
    }
    let refSubPath = realPath;
    if (referrer) {
        try {
            const ru = new URL(referrer);
            refSubPath = normalizeProxySubPath(ru.pathname + ru.search, linkId, appSlug);
        } catch (_) {}
    }
    outHeaders.push(['Referer', `${localOrigin}${refSubPath}`]);

    const cookieStr = getCookieHeaderForPath(linkId, appSlug, realPath);
    if (cookieStr) {
        outHeaders.push(['Cookie', cookieStr]);
    }

    const drive = getPortDrive(linkId, app.port);
    const resp = await drive.fetch(realPath, {
        method: upperMethod,
        headers: outHeaders,
        body: bodyBuffer && bodyBuffer.byteLength > 0 ? bodyBuffer : null,
        signal: signal || undefined
    });

    const rawHeaders = resp._rawHeaders || [];
    storeSetCookieHeaders(linkId, appSlug, rawHeaders);

    if (resp.status === 301 || resp.status === 302 || resp.status === 303 || resp.status === 307 || resp.status === 308) {
        const loc = resp.headers.get('location');
        try { await resp.arrayBuffer(); } catch (_) {}
        if (loc) {
            const rewritten = rewriteLocationHeader(loc, linkId, appSlug, app.port, realPath);
            return {
                status: resp.status,
                statusText: resp.statusText || 'Found',
                redirectUrl: rewritten,
                headers: {}
            };
        }
    }

    const contentEncoding = (resp.headers.get('content-encoding') || '').toLowerCase();
    const shouldDecompressGzip = contentEncoding.includes('gzip') && typeof DecompressionStream === 'function';

    const cleanHeaders = {};
    resp.headers.forEach((val, key) => {
        const kl = key.toLowerCase();
        if (DROPPED_RES_HEADERS.has(kl)) return;
        if (kl === 'content-encoding' && shouldDecompressGzip) return;
        if (kl === 'content-security-policy') {
            const cleaned = sanitizeCsp(val);
            if (cleaned) cleanHeaders['Content-Security-Policy'] = cleaned;
            return;
        }
        cleanHeaders[key] = val;
    });
    cleanHeaders['Cache-Control'] = cleanHeaders['Cache-Control'] || 'no-store';

    if (upperMethod === 'HEAD' || resp.status === 204 || resp.status === 205 || resp.status === 304) {
        return {
            status: resp.status,
            statusText: resp.statusText || '',
            headers: cleanHeaders,
            bodyBuffer: null
        };
    }

    const contentType = (resp.headers.get('content-type') || '').toLowerCase();
    const bodyStream = (shouldDecompressGzip && resp.body)
        ? resp.body.pipeThrough(new DecompressionStream('gzip'))
        : resp.body;

    // Stream long-lived server responses (SSE, Connect-RPC, gRPC-Web, NDJSON) directly over MessageChannel
    // instead of buffering until connection close.
    const isStreaming = Boolean(
        replyPort &&
        bodyStream &&
        (
            contentType.includes('text/event-stream') ||
            contentType.includes('application/connect') ||
            contentType.includes('application/grpc') ||
            contentType.includes('application/x-ndjson') ||
            contentType.includes('multipart/x-mixed-replace') ||
            reqContentType.includes('application/connect') ||
            reqContentType.includes('application/grpc')
        )
    );

    if (isStreaming) {
        replyPort.postMessage({
            streaming: true,
            status: resp.status,
            statusText: resp.statusText || 'OK',
            headers: cleanHeaders
        });
        const reader = bodyStream.getReader();
        let canceled = false;
        const prevOnMsg = replyPort.onmessage;
        replyPort.onmessage = (ev) => {
            if (ev?.data?.type === 'cancel') {
                canceled = true;
                try { reader.cancel(); } catch (_) {}
            }
            if (typeof prevOnMsg === 'function') prevOnMsg(ev);
        };
        try {
            while (!canceled) {
                const { value, done } = await reader.read();
                if (done) break;
                if (value && value.byteLength > 0) {
                    const copy = value.buffer.slice(value.byteOffset, value.byteOffset + value.byteLength);
                    replyPort.postMessage({ type: 'chunk', chunk: copy }, [copy]);
                }
            }
            if (!canceled) {
                replyPort.postMessage({ type: 'end' });
            }
        } catch (streamErr) {
            if (!canceled) {
                try {
                    replyPort.postMessage({ type: 'error', error: streamErr?.message || 'Stream interrupted' });
                } catch (_) {}
            }
        } finally {
            try { reader.releaseLock(); } catch (_) {}
        }
        return null;
    }

    if (contentType.includes('text/html')) {
        let htmlText = bodyStream ? await new Response(bodyStream).text() : await resp.text();
        let extraBootstrapJs = '';

        // Auto-authenticate Antigravity CLI Hub (owner-only): exchange #t=<bootstrapToken>
        // via POST /auth over the P2P tunnel and inject the live sessionToken directly into
        // window.__APP_CONFIG__.csrfToken + localStorage so Connect-RPC works immediately
        // (even on bookmarks, reloads, or after hub restarts).
        if (app.slug === 'antigravity') {
            try {
                const extractBootstrap = (a) => {
                    const m = /[#&]t=([0-9a-fA-F_-]+)/.exec(String(a?.entryPath || ''));
                    return m ? m[1] : '';
                };
                const exchangeBootstrap = async (bt) => {
                    if (!bt) return '';
                    const authRes = await drive.fetch('/auth', {
                        method: 'POST',
                        headers: [
                            ['Host', `127.0.0.1:${app.port}`],
                            ['Origin', localOrigin],
                            ['Content-Type', 'application/json']
                        ],
                        body: JSON.stringify({ bootstrapToken: bt })
                    });
                    if (!authRes || !authRes.ok) return '';
                    const authJson = await authRes.json();
                    return authJson && authJson.sessionToken ? String(authJson.sessionToken) : '';
                };

                let bootTok = extractBootstrap(app);
                let sessionTok = await exchangeBootstrap(bootTok);
                if (!sessionTok) {
                    await discoverNodeApps(linkId, { force: true });
                    app = getProxiedApp(linkId, appSlug) || app;
                    bootTok = extractBootstrap(app);
                    sessionTok = await exchangeBootstrap(bootTok);
                }
                if (sessionTok) {
                    const safeTok = JSON.stringify(sessionTok);
                    htmlText = htmlText.replace(/"csrfToken"\s*:\s*"[^"]*"/, () => `"csrfToken":${safeTok}`);
                    extraBootstrapJs = `try{localStorage.setItem("agy_session_csrf_token",${safeTok});}catch(_){}`;
                }
            } catch (agyAuthErr) {
                console.warn('[AppProxy] Antigravity hub auto-auth warning:', agyAuthErr?.message || agyAuthErr);
            }
        }

        const injected = injectAppProxyBootstrap(htmlText, linkId, appSlug, realPath, extraBootstrapJs);
        const encoded = new TextEncoder().encode(injected);
        return {
            status: resp.status,
            statusText: resp.statusText || 'OK',
            headers: cleanHeaders,
            bodyBuffer: encoded.buffer
        };
    }

    const ab = bodyStream ? await new Response(bodyStream).arrayBuffer() : await resp.arrayBuffer();
    return {
        status: resp.status,
        statusText: resp.statusText || 'OK',
        headers: cleanHeaders,
        bodyBuffer: ab
    };
}

// ── Service Worker Bridge (Host Window Side) ────────────────────────────────

function notifySwHostReady() {
    if (typeof navigator === 'undefined' || !navigator.serviceWorker) return;
    // Never register an embedded /__app/ iframe itself as a host window
    if (typeof window !== 'undefined' && window.location.pathname.startsWith('/__app/')) return;
    const post = (sw) => {
        if (!sw) return;
        try { sw.postMessage({ type: 'REGISTER_APP_HOST' }); } catch (_) {}
    };
    if (navigator.serviceWorker.controller) {
        post(navigator.serviceWorker.controller);
    }
    navigator.serviceWorker.ready
        .then((reg) => post(reg && reg.active))
        .catch(() => {});
}

export function initAppProxyServiceWorkerBridge() {
    if (swBridgeInitialized) return;
    if (typeof navigator === 'undefined' || !navigator.serviceWorker) return;
    if (typeof window !== 'undefined' && window.location.pathname.startsWith('/__app/')) return;
    swBridgeInitialized = true;

    notifySwHostReady();
    navigator.serviceWorker.addEventListener('controllerchange', notifySwHostReady);

    // Bidirectional WebSocket bridge for embedded /__app/ iframes
    if (typeof window !== 'undefined') {
        window.addEventListener('message', (event) => {
            const data = event.data;
            if (!data || data.type !== 'OMD_APP_WS_OPEN') return;
            const wsPort = event.ports && event.ports[0];
            if (!wsPort) return;
            openProxiedWebSocket(data, wsPort);
        });
    }

    navigator.serviceWorker.addEventListener('message', async (event) => {
        const data = event.data;
        if (!data || data.type !== 'APP_PROXY_FETCH') return;
        const replyPort = event.ports && event.ports[0];
        if (!replyPort) return;

        const abortCtrl = typeof AbortController !== 'undefined' ? new AbortController() : null;
        if (abortCtrl) {
            replyPort.onmessage = (ev) => {
                if (ev?.data?.type === 'cancel') {
                    try { abortCtrl.abort(); } catch (_) {}
                }
            };
        }

        try {
            const res = await executeProxiedFetch(data, { replyPort, signal: abortCtrl ? abortCtrl.signal : null });
            if (res === null) return; // Already streamed over replyPort
            const transfer = res.bodyBuffer instanceof ArrayBuffer ? [res.bodyBuffer] : [];
            replyPort.postMessage(res, transfer);
        } catch (err) {
            if (err && err.name === 'AbortError') return;
            console.error('[AppProxy] P2P fetch error:', data.appSlug, data.path, err);
            try {
                replyPort.postMessage({
                    error: (err && err.message) ? err.message : 'P2P App Proxy tunnel failed',
                    status: 502
                });
            } catch (_) {}
        }
    });
}

// ── Node Root Discovery & Item Formatting ───────────────────────────────────

export function appDefToFileItem(linkId, appDef) {
    const registered = registerProxiedApp(linkId, appDef);
    if (!registered) return null;
    const safeDisplayName = registered.name.replace(/\//g, '-');
    return {
        id: `/${safeDisplayName}`,
        value: registered.name,
        name: registered.name,
        type: 'code',
        itemType: 'app',
        isDir: false,
        lazy: false,
        ext: '',
        size: 0,
        date: new Date(),
        mimeType: APP_PROXY_MIME,
        customAttributes: {
            uiAction: 'web-app',
            appSlug: registered.slug,
            appName: registered.name,
            port: registered.port,
            entryPath: registered.entryPath,
            icon: registered.icon,
            description: registered.description
        }
    };
}

export function getCachedNodeAppItems(linkId) {
    return discoveredAppsCache.get(linkId) || null;
}

export async function discoverNodeApps(linkId, { force = false } = {}) {
    if (!linkId) return [];
    if (!force && discoveredAppsCache.has(linkId)) {
        return discoveredAppsCache.get(linkId);
    }
    if (!force && inFlightDiscovery.has(linkId)) {
        return inFlightDiscovery.get(linkId);
    }

    const run = (async () => {
        try {
            const drive = getPortDrive(linkId, 4000);
            const resp = await drive.fetch('/api/node/apps', {
                method: 'GET',
                headers: [['X-Client', 'svar']],
                connectTimeoutMs: 12000,
                timeoutMs: 12000
            });
            if (!resp.ok) {
                discoveredAppsCache.set(linkId, []);
                return [];
            }
            const payload = await resp.json();
            const rawApps = Array.isArray(payload?.apps) ? payload.apps : [];
            const items = rawApps
                .map((a) => appDefToFileItem(linkId, a))
                .filter(Boolean);
            discoveredAppsCache.set(linkId, items);
            return items;
        } catch (err) {
            closePortDrive(linkId, 4000);
            console.debug('[AppProxy] Node app discovery skipped for', linkId, err?.message || err);
            discoveredAppsCache.set(linkId, []);
            return [];
        } finally {
            inFlightDiscovery.delete(linkId);
        }
    })();

    inFlightDiscovery.set(linkId, run);
    return run;
}

export function mergeAppsIntoRootItems(devicePrefix, rootItems, appItems) {
    const base = Array.isArray(rootItems) ? rootItems : [];
    if (!Array.isArray(appItems) || appItems.length === 0) return base;

    const cleanPrefix = devicePrefix || '';
    const existingSlugs = new Set();
    for (const item of base) {
        if (!item) continue;
        if (item.mimeType === APP_PROXY_MIME && item.customAttributes?.appSlug) {
            existingSlugs.add(String(item.customAttributes.appSlug).toLowerCase());
        }
    }

    const toInsert = [];
    for (const appItem of appItems) {
        const slug = String(appItem.customAttributes?.appSlug || '').toLowerCase();
        if (!slug || existingSlugs.has(slug)) continue;
        existingSlugs.add(slug);
        let candidateId = cleanPrefix + appItem.id;
        if (base.some((f) => f && f.id === candidateId && f.mimeType !== APP_PROXY_MIME)) {
            candidateId = `${cleanPrefix}${appItem.id} (App)`;
        }
        toInsert.push({
            ...appItem,
            id: candidateId,
            parent: cleanPrefix || '/'
        });
    }

    if (toInsert.length === 0) return base;

    // Place proxied web apps right next to Terminal and Chats at the root of the node
    const withoutOld = base.filter((f) => !(f && f.mimeType === APP_PROXY_MIME && toInsert.some((n) => n.customAttributes?.appSlug === f.customAttributes?.appSlug)));
    let lastBuiltinAppIdx = -1;
    for (let i = 0; i < withoutOld.length; i++) {
        const m = withoutOld[i]?.mimeType;
        if (m === 'application/x-terminal' || m === 'application/x-chat' || m === APP_PROXY_MIME) {
            lastBuiltinAppIdx = i;
        }
    }
    if (lastBuiltinAppIdx >= 0) {
        return [
            ...withoutOld.slice(0, lastBuiltinAppIdx + 1),
            ...toInsert,
            ...withoutOld.slice(lastBuiltinAppIdx + 1)
        ];
    }
    return [...withoutOld, ...toInsert];
}

