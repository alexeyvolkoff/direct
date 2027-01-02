import Gun from "gun/gun";
import { simpleHash, createChatCrypto } from "./omd-key.js";
import { getGatewayRelayWsUrl } from "./gateway-config.js";

const GUN_GET_TIMEOUT = 2500;

function serializeForGun(obj) {
  if (obj === null || typeof obj !== "object") return obj;
  const result = {};
  for (const key in obj) {
    if (!Object.prototype.hasOwnProperty.call(obj, key)) continue;
    const val = obj[key];
    if (val === undefined) continue;
    if (Array.isArray(val) || (typeof val === "object" && val !== null)) {
      result[key] = JSON.stringify(val);
    } else {
      result[key] = val;
    }
  }
  return result;
}

function deserializeFromGun(clean) {
  if (!clean) return clean;
  for (const key in clean) {
    if (!Object.prototype.hasOwnProperty.call(clean, key)) continue;
    if (["ciphertext", "iv", "nonce", "timestamp", "role"].includes(key)) continue;
    const val = clean[key];
    if (typeof val === "string" && (val.startsWith("[") || val.startsWith("{"))) {
      try {
        const parsed = JSON.parse(val);
        if (key === "content" || key === "encMeta" || key === "encExtras") {
          if (parsed && parsed.encrypted && parsed.ciphertext) {
            clean[key] = parsed;
          }
        } else {
          clean[key] = parsed;
        }
      } catch (e) {
        // keep raw string
      }
    }
  }
  return clean;
}

async function resolveGunLinks(clean, gun) {
  if (!clean) return clean;
  for (const prop in clean) {
    if (!Object.prototype.hasOwnProperty.call(clean, prop)) continue;
    const val = clean[prop];
    if (val && typeof val === "object" && "#" in val) {
      const resolvedVal = await getWithTimeout(gun.get(val["#"]), 1500);
      if (resolvedVal) {
        const cleanResolved = { ...resolvedVal };
        delete cleanResolved._;
        clean[prop] = cleanResolved;
      } else {
        clean[prop] = null;
      }
    }
  }
  return clean;
}

function getWithTimeout(gunChain, ms = GUN_GET_TIMEOUT) {
  let timer;
  const timeout = new Promise((resolve) => {
    timer = setTimeout(() => resolve(null), ms);
  });
  const read = new Promise((resolve) => {
    try {
      gunChain.once((data) => resolve(data));
    } catch (e) {
      resolve(null);
    }
  });
  return Promise.race([read, timeout]).finally(() => clearTimeout(timer));
}

// Local IndexedDB persistence for knowledge cards & chunk embeddings
// (avoids 5MB localStorage limits and ensures cards survive WebView restarts
// even if GunDB relay is slow or drops large payloads).
let _idbPromise = null;
function openKnowledgeIdb() {
  if (typeof indexedDB === "undefined") return Promise.resolve(null);
  if (_idbPromise) return _idbPromise;
  _idbPromise = new Promise((resolve) => {
    try {
      const req = indexedDB.open("omd_knowledge_v1", 1);
      req.onupgradeneeded = () => {
        const db = req.result;
        if (!db.objectStoreNames.contains("cards")) {
          const s = db.createObjectStore("cards", { keyPath: "key" });
          s.createIndex("tokenHash", "tokenHash", { unique: false });
        }
        if (!db.objectStoreNames.contains("chunks")) {
          db.createObjectStore("chunks", { keyPath: "key" });
        }
      };
      req.onsuccess = () => resolve(req.result);
      req.onerror = () => resolve(null);
    } catch (_) {
      resolve(null);
    }
  });
  return _idbPromise;
}

async function idbPut(storeName, value) {
  const db = await openKnowledgeIdb();
  if (!db) return;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(storeName, "readwrite");
      tx.objectStore(storeName).put(value);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    } catch (_) {
      resolve();
    }
  });
}

async function idbDelete(storeName, key) {
  const db = await openKnowledgeIdb();
  if (!db) return;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(storeName, "readwrite");
      tx.objectStore(storeName).delete(key);
      tx.oncomplete = () => resolve();
      tx.onerror = () => resolve();
    } catch (_) {
      resolve();
    }
  });
}

async function idbGet(storeName, key) {
  const db = await openKnowledgeIdb();
  if (!db) return null;
  return new Promise((resolve) => {
    try {
      const tx = db.transaction(storeName, "readonly");
      const req = tx.objectStore(storeName).get(key);
      req.onsuccess = () => resolve(req.result || null);
      req.onerror = () => resolve(null);
    } catch (_) {
      resolve(null);
    }
  });
}

async function idbGetAllCardsForToken(tokenHash) {
  const db = await openKnowledgeIdb();
  if (!db) return [];
  return new Promise((resolve) => {
    try {
      const tx = db.transaction("cards", "readonly");
      const idx = tx.objectStore("cards").index("tokenHash");
      const req = idx.getAll(tokenHash);
      req.onsuccess = () => resolve(Array.isArray(req.result) ? req.result : []);
      req.onerror = () => resolve([]);
    } catch (_) {
      resolve([]);
    }
  });
}

export class ChatStore {
  constructor(token) {
    if (!token) throw new Error("ChatStore requires omd_key");
    this.tokenHash = simpleHash(token);
    this.crypto = createChatCrypto(token);
    this.gun = Gun({ peers: [getGatewayRelayWsUrl()], localStorage: false });
    this.chatsCache = new Map();
    this._chatsCallbacks = new Set();
    this._notifyTimer = null;
    this._listener = null;
    this.knowledgeCache = new Map();
    this._knowledgeCallbacks = new Set();
    this._knowledgeListener = null;
    this.promptsCache = new Map();
    this._promptsCallbacks = new Set();
    this._promptsListener = null;
    this._promptsNotifyTimer = null;
    this._autoIntentCache = new Map();
    this._chatSoulListeners = new Map();
    this._messageStreams = new Map();
    this._lastResyncTs = 0;
    this._boundResync = null;
    if (typeof window !== "undefined") {
      this._boundResync = () => {
        if (typeof document !== "undefined" && document.visibilityState === "hidden") return;
        this._resyncOnWake();
      };
      window.addEventListener("online", this._boundResync);
      if (typeof document !== "undefined") {
        document.addEventListener("visibilitychange", this._boundResync);
      }
    }
  }

  get ready() {
    return this.crypto.ready;
  }

  onChatsChanged(cb) {
    this._chatsCallbacks.add(cb);
    if (!this._listener) this._subscribeChats();
    Promise.resolve().then(() => {
      if (this._chatsCallbacks.has(cb)) cb(this.listChats());
    });
    return () => this._chatsCallbacks.delete(cb);
  }

  _notify(immediate = false) {
    if (this._notifyTimer) {
      clearTimeout(this._notifyTimer);
      this._notifyTimer = null;
    }
    const fire = () => {
      const list = this.listChats();
      for (const cb of this._chatsCallbacks) cb(list);
    };
    if (immediate) {
      fire();
    } else {
      this._notifyTimer = setTimeout(fire, 50);
    }
  }

  async _processChatRecord(val, key) {
    if (!val || val.deleted) {
      if (this.chatsCache.get(key)) {
        this.chatsCache.delete(key);
        this._notify();
      }
      return;
    }
    try {
      await this.ready;
      let clean = { ...val };
      delete clean._;
      clean = deserializeFromGun(clean);
      // Drop null tombstones left behind when legacy plaintext metadata was scrubbed
      for (const mk of ["name", "title", "file", "summary", "attached_docs", "persona", "chatinfo"]) {
        if (clean[mk] === null) delete clean[mk];
      }
      if (clean.encMeta && clean.encMeta.encrypted) {
        try {
          const decryptedMeta = await this.crypto.decrypt(clean.encMeta);
          if (decryptedMeta && typeof decryptedMeta === "object") {
            clean = { ...clean, ...decryptedMeta };
          }
        } catch (e) {
          console.warn("[chat-store] chat metadata decrypt failed:", key, e);
        }
        delete clean.encMeta;
      }
      if (clean.chatinfo && typeof clean.chatinfo === "string") {
        try { clean.chatinfo = JSON.parse(clean.chatinfo); } catch (e) {}
      }
      if (clean.archived === "true" || clean.archived === true || clean.updated === "1970-01-01T00:00:00Z") {
        clean.archived = true;
      } else {
        clean.archived = false;
      }
      if (clean.auto_intent === "false" || clean.auto_intent === false) {
        clean.auto_intent = false;
        this._setLocalAutoIntent(key, false);
      } else if (clean.auto_intent === "true" || clean.auto_intent === true) {
        clean.auto_intent = true;
        this._setLocalAutoIntent(key, true);
      }
      if (clean.title || clean.name || clean.updated || clean.persona_id) {
        this.chatsCache.set(key, clean);
        this._notify();
      }
    } catch (e) {
      console.warn("[chat-store] chat record parse failed:", key, e);
    }
  }

  _fetchChatsSnapshot() {
    const rootNode = this.gun.get("chats_" + this.tokenHash);
    rootNode.once((data) => {
      if (!data) return;
      for (const k of Object.keys(data)) {
        if (k === "_" || !k) continue;
        const item = data[k];
        if (item === null) {
          this._processChatRecord(null, k);
        } else if (item && typeof item === "object" && item["#"]) {
          this._watchChatSoul(k, item["#"]);
        } else if (item && typeof item === "object") {
          this._processChatRecord(item, k);
        } else {
          rootNode.get(k).once((chatData) => {
            if (chatData) this._processChatRecord(chatData, k);
          });
        }
      }
    });
  }

  _watchChatSoul(chatKey, soul) {
    if (!chatKey || !soul) return;
    const prev = this._chatSoulListeners.get(chatKey);
    if (prev && prev.soul === soul) {
      // Already watching live updates on this soul; do a lightweight once poke to pull latest
      try {
        this.gun.get(soul).once((resolved) => {
          if (resolved) this._processChatRecord(resolved, chatKey);
        });
      } catch (_) {}
      return;
    }
    if (prev && prev.chain) {
      try { prev.chain.off?.(); } catch (_) {}
    }
    const chain = this.gun.get(soul).on((resolved) => {
      if (resolved !== undefined) this._processChatRecord(resolved, chatKey);
    });
    this._chatSoulListeners.set(chatKey, { soul, chain });
  }

  _resyncOnWake() {
    const now = Date.now();
    if (now - this._lastResyncTs < 4000) return;
    this._lastResyncTs = now;
    if (this._listener) {
      try { this._fetchChatsSnapshot(); } catch (_) {}
    }
    for (const chatId of this._messageStreams.keys()) {
      this._fetchMessagesSnapshot(chatId).catch(() => {});
    }
  }

  _subscribeChats() {
    const rootNode = this.gun.get("chats_" + this.tokenHash);

    // Initial load: fetch all keys and resolve souls
    this._fetchChatsSnapshot();

    // Real-time map listener (handles additions, live soul updates, and cross-device deletes)
    this._listener = rootNode.map().on((val, key) => {
      if (!key || key === "_") return;
      if (val === null) {
        this._processChatRecord(null, key);
        return;
      }
      if (!val) return;
      if (val["#"]) {
        this._watchChatSoul(key, val["#"]);
      } else {
        this._processChatRecord(val, key);
      }
    });
  }

  listChats() {
    const list = Array.from(this.chatsCache.values());
    list.sort((a, b) => new Date(b.updated || 0) - new Date(a.updated || 0));
    return list;
  }

  // Документы, приаттаченные к чату через /learn (персистятся в записи чата).
  // Пока active=true — их факты инжектятся во все последующие ответы.
  getAttachedDocs(chatId) {
    const rec = this.chatsCache.get(chatId);
    if (!rec || !Array.isArray(rec.attached_docs)) return [];
    return rec.attached_docs.filter((d) => d && (d.docId || d.document_id));
  }

  async setAttachedDocs(chatId, docs) {
    await this.ready;
    return this.saveChat({ _id: chatId, attached_docs: Array.isArray(docs) ? docs : [] });
  }

  _getLocalAutoIntent(chatId) {
    if (!chatId) return undefined;
    if (this._autoIntentCache && this._autoIntentCache.has(chatId)) {
      return this._autoIntentCache.get(chatId);
    }
    if (typeof window !== "undefined" && window.localStorage) {
      try {
        const raw = localStorage.getItem("omd_chat_auto_intent:" + chatId);
        if (raw === "0" || raw === "false") return false;
        if (raw === "1" || raw === "true") return true;
      } catch (_) {}
    }
    return undefined;
  }

  _setLocalAutoIntent(chatId, enabled) {
    if (!chatId) return;
    const val = !!enabled;
    if (!this._autoIntentCache) this._autoIntentCache = new Map();
    this._autoIntentCache.set(chatId, val);
    if (typeof window !== "undefined" && window.localStorage) {
      try {
        localStorage.setItem("omd_chat_auto_intent:" + chatId, val ? "1" : "0");
      } catch (_) {}
    }
  }

  _clearLocalAutoIntent(chatId) {
    if (!chatId) return;
    if (this._autoIntentCache) this._autoIntentCache.delete(chatId);
    if (typeof window !== "undefined" && window.localStorage) {
      try {
        localStorage.removeItem("omd_chat_auto_intent:" + chatId);
      } catch (_) {}
    }
  }

  getAutoIntent(chatId) {
    if (!chatId) return true;
    const rec = this.chatsCache.get(chatId);
    if (rec && rec.auto_intent !== undefined) {
      return rec.auto_intent !== false && rec.auto_intent !== "false";
    }
    const localVal = this._getLocalAutoIntent(chatId);
    if (localVal !== undefined) return localVal;
    return true;
  }

  async setAutoIntent(chatId, enabled) {
    if (!chatId) return null;
    const val = !!enabled;
    this._setLocalAutoIntent(chatId, val);
    await this.ready;
    const existing = this.chatsCache.get(chatId);
    if (existing) {
      return this.saveChat({
        _id: chatId,
        auto_intent: val,
        updated: existing.updated || new Date().toISOString(),
      });
    }
    return null;
  }

  async saveChat(chatInfo) {
    await this.ready;
    const existing = this.chatsCache.get(chatInfo._id) || {};
    const nextPersona =
      chatInfo.persona !== undefined ? chatInfo.persona : (existing.persona || null);
    const nextPersonaId =
      chatInfo.persona !== undefined
        ? (chatInfo.persona && chatInfo.persona.id ? chatInfo.persona.id : "")
        : (chatInfo.persona_id !== undefined ? (chatInfo.persona_id || "") : (existing.persona_id || ""));
    const resolvedAutoIntent =
      chatInfo.auto_intent !== undefined
        ? !!chatInfo.auto_intent
        : existing.auto_intent !== undefined
          ? existing.auto_intent !== false && existing.auto_intent !== "false"
          : (this._getLocalAutoIntent(chatInfo._id) ?? true);
    this._setLocalAutoIntent(chatInfo._id, resolvedAutoIntent);
    const record = {
      ...existing,
      _id: chatInfo._id,
      name: chatInfo.name || existing.name || "",
      title: chatInfo.title || existing.title || "",
      file: chatInfo.file || existing.file || "",
      archived: chatInfo.archived !== undefined ? !!chatInfo.archived : !!existing.archived,
      auto_intent: resolvedAutoIntent,
      summary: typeof chatInfo.summary === "string" && chatInfo.summary
          ? chatInfo.summary
          : (existing.summary || ""),
      attached_docs: Array.isArray(chatInfo.attached_docs)
          ? chatInfo.attached_docs
          : (Array.isArray(existing.attached_docs) ? existing.attached_docs : []),
      persona_id: nextPersonaId,
      persona: nextPersona,
      updated: chatInfo.updated instanceof Date ? chatInfo.updated.toISOString() : (chatInfo.updated || new Date().toISOString()),
    };
    this.chatsCache.set(record._id, record);
    this._notify(true);

    // E2EE chat metadata before sending to GunDB relay (scrub legacy plaintext fields when encrypted)
    const sensitiveMeta = {
      name: record.name,
      title: record.title,
      file: record.file,
      summary: record.summary,
      attached_docs: record.attached_docs,
      persona: record.persona,
    };
    const encMeta = await this.crypto.encrypt(sensitiveMeta);
    const wireRecord = (encMeta && encMeta.encrypted)
      ? {
          _id: record._id,
          archived: record.archived,
          auto_intent: record.auto_intent,
          persona_id: record.persona_id,
          updated: record.updated,
          encMeta,
          name: null,
          title: null,
          file: null,
          summary: null,
          attached_docs: null,
          persona: null,
          chatinfo: null,
        }
      : record;
    const serialized = serializeForGun(wireRecord);
    return new Promise((resolve, reject) => {
      this.gun.get("chats_" + this.tokenHash).get(record._id).put(serialized, (ack) => {
        if (ack && ack.err) reject(new Error(ack.err));
        else resolve(record);
      });
    });
  }

  async archiveChat(chatId, archived = true) {
    await this.ready;
    const existing = this.chatsCache.get(chatId) || { _id: chatId };
    const updated = archived ? "1970-01-01T00:00:00Z" : new Date().toISOString();
    return this.saveChat({
      ...existing,
      archived,
      updated,
    });
  }

  _getCachedMessages(chatId) {
    if (this._messagesCache && this._messagesCache.has(chatId)) {
      return [...this._messagesCache.get(chatId)];
    }
    if (typeof window !== "undefined" && window.localStorage) {
      try {
        const raw = localStorage.getItem("omd_chat_msgs:" + chatId);
        if (raw) {
          const list = JSON.parse(raw);
          if (Array.isArray(list)) {
            if (!this._messagesCache) this._messagesCache = new Map();
            this._messagesCache.set(chatId, list);
            return [...list];
          }
        }
      } catch (_) {}
    }
    return [];
  }

  _setCachedMessages(chatId, messages) {
    if (!this._messagesCache) this._messagesCache = new Map();
    this._messagesCache.set(chatId, messages);
    if (typeof window !== "undefined" && window.localStorage) {
      try {
        localStorage.setItem("omd_chat_msgs:" + chatId, JSON.stringify(messages));
      } catch (_) {}
    }
  }

  _clearCachedMessages(chatId) {
    if (this._messagesCache) this._messagesCache.delete(chatId);
    if (typeof window !== "undefined" && window.localStorage) {
      try {
        localStorage.removeItem("omd_chat_msgs:" + chatId);
      } catch (_) {}
    }
  }

  async deleteChat(chatId) {
    await this.ready;
    this.gun.get("chats_" + this.tokenHash).get(chatId).put(null);
    this.gun.get("chat_messages_" + chatId).put(null);
    this.chatsCache.delete(chatId);
    this._clearCachedMessages(chatId);
    this._clearLocalAutoIntent(chatId);
    this._notify(true);
  }

  _toMessageTime(ts) {
    if (!ts) return 0;
    if (typeof ts === "number") return ts;
    const num = Number(ts);
    if (!isNaN(num) && !String(ts).includes("-") && !String(ts).includes("T")) return num;
    const d = new Date(ts).getTime();
    return isNaN(d) ? 0 : d;
  }

  async _decodeGunMessage(val, nonce) {
    if (!val || typeof val !== "object") return null;
    let source = val;
    if ("#" in source && Object.keys(source).filter((k) => k !== "_").length === 1) {
      const resolved = await getWithTimeout(this.gun.get(source["#"]), 2000);
      if (!resolved || typeof resolved !== "object") return null;
      source = resolved;
    }
    let raw = { ...source };
    delete raw._;
    raw = await resolveGunLinks(raw, this.gun);
    raw = deserializeFromGun(raw);
    if (raw.content && raw.content.encrypted) {
      try {
        raw.content = await this.crypto.decrypt(raw.content);
      } catch (e) {
        raw.content = raw.content?.ciphertext ? "[unable to decrypt]" : raw.content;
      }
    }
    for (const ek of ["image", "sources", "facts", "newFact", "thinking", "diffs"]) {
      if (raw[ek] === null) delete raw[ek];
    }
    if (raw.encExtras && raw.encExtras.encrypted) {
      try {
        const decryptedExtras = await this.crypto.decrypt(raw.encExtras);
        if (decryptedExtras && typeof decryptedExtras === "object") {
          for (const ek of ["image", "sources", "facts", "newFact", "thinking", "diffs"]) {
            if (decryptedExtras[ek] !== undefined) {
              raw[ek] = decryptedExtras[ek];
            }
          }
        }
      } catch (e) {
        console.warn("[chat-store] message extras decrypt failed:", nonce, e);
      }
      delete raw.encExtras;
    }
    if (raw.sender && !raw.role) raw.role = raw.sender;
    const hasContent = raw.content && (typeof raw.content === "string" ? raw.content.trim().length > 0 : true);
    const hasMedia = raw.image || raw.facts || raw.newFact || raw.sources || raw.diffs;
    const isSystemEvent = ["delete", "removechat"].includes(raw.type);
    if (!hasContent && !hasMedia && !isSystemEvent && !raw.role) return null;
    const mNonce = String(raw.nonce || nonce);
    return { ...raw, nonce: mNonce };
  }

  _mergeMessageIntoCache(chatId, decoded) {
    if (!chatId || !decoded) return false;
    const cached = this._getCachedMessages(chatId);
    const mNonce = String(decoded.nonce);
    const idx = cached.findIndex((m) => String(m.nonce) === mNonce);
    let changed = false;
    if (idx >= 0) {
      const merged = { ...cached[idx], ...decoded, nonce: mNonce };
      if (
        merged.content !== cached[idx].content ||
        merged.timestamp !== cached[idx].timestamp ||
        merged.role !== cached[idx].role ||
        Boolean(merged.image) !== Boolean(cached[idx].image) ||
        Boolean(merged.sources) !== Boolean(cached[idx].sources)
      ) {
        cached[idx] = merged;
        changed = true;
      }
    } else {
      cached.push(decoded);
      changed = true;
    }
    if (changed) {
      cached.sort((a, b) => this._toMessageTime(a.timestamp) - this._toMessageTime(b.timestamp));
      this._setCachedMessages(chatId, cached);
    }
    return changed;
  }

  _removeMessageFromCache(chatId, nonce) {
    if (!chatId || !nonce) return false;
    const strNonce = String(nonce);
    const cached = this._getCachedMessages(chatId);
    const next = cached.filter((m) => String(m.nonce || m.id) !== strNonce);
    if (next.length !== cached.length) {
      this._setCachedMessages(chatId, next);
      return true;
    }
    return false;
  }

  _notifyMessageSubscribers(chatId, immediate = false) {
    const stream = this._messageStreams.get(chatId);
    if (!stream || stream.callbacks.size === 0) return;
    if (stream.notifyTimer) {
      clearTimeout(stream.notifyTimer);
      stream.notifyTimer = null;
    }
    const fire = () => {
      const current = this._messageStreams.get(chatId);
      if (!current || current.callbacks.size === 0) return;
      const list = this._getCachedMessages(chatId);
      for (const cb of current.callbacks) {
        try { cb(list); } catch (e) { console.warn("[chat-store] onMessagesChanged cb error:", e); }
      }
    };
    if (immediate) {
      fire();
    } else {
      stream.notifyTimer = setTimeout(fire, 60);
    }
  }

  async _ingestRemoteMessage(chatId, val, key) {
    if (!key || key === "_") return false;
    if (val === null) {
      const removed = this._removeMessageFromCache(chatId, key);
      if (removed) this._notifyMessageSubscribers(chatId);
      return removed;
    }
    if (!val || typeof val !== "object") return false;
    try {
      await this.ready;
      const decoded = await this._decodeGunMessage(val, key);
      if (!decoded) return false;
      const changed = this._mergeMessageIntoCache(chatId, decoded);
      if (changed) this._notifyMessageSubscribers(chatId);
      return changed;
    } catch (e) {
      console.warn("[chat-store] message ingest failed:", chatId, key, e);
      return false;
    }
  }

  async _fetchMessagesSnapshot(chatId, rootTimeoutMs = 2200, itemTimeoutMs = 1800) {
    await this.ready;
    let changedAny = false;
    try {
      const msgRoot = this.gun.get("chat_messages_" + chatId);
      const nodeData = await getWithTimeout(msgRoot, rootTimeoutMs);
      if (nodeData && typeof nodeData === "object") {
        const keys = Object.keys(nodeData).filter((k) => k && k !== "_");
        if (keys.length) {
          await Promise.allSettled(
            keys.map(async (nonce) => {
              const rawEntry = nodeData[nonce];
              if (rawEntry === null) {
                if (this._removeMessageFromCache(chatId, nonce)) changedAny = true;
                return;
              }
              const val = (rawEntry && typeof rawEntry === "object" && !("#" in rawEntry))
                ? rawEntry
                : await getWithTimeout(msgRoot.get(nonce), itemTimeoutMs);
              if (val) {
                const decoded = await this._decodeGunMessage(val, nonce);
                if (decoded && this._mergeMessageIntoCache(chatId, decoded)) {
                  changedAny = true;
                }
              }
            })
          );
        }
      }
    } catch (e) {
      console.warn("[chat-store] remote message fetch fallback to local cache:", e);
    }
    if (changedAny) {
      this._notifyMessageSubscribers(chatId);
    }
    return this._getCachedMessages(chatId);
  }

  onMessagesChanged(chatId, cb) {
    if (!chatId || typeof cb !== "function") return () => {};
    let stream = this._messageStreams.get(chatId);
    if (!stream) {
      const msgRoot = this.gun.get("chat_messages_" + chatId);
      const soulListeners = new Map();
      stream = {
        callbacks: new Set(),
        notifyTimer: null,
        soulListeners,
        chain: null,
      };
      this._messageStreams.set(chatId, stream);

      // Real-time listener for incoming/updated/deleted messages from any device or slow Gun relay
      stream.chain = msgRoot.map().on((val, key) => {
        if (!key || key === "_") return;
        if (val === null) {
          this._ingestRemoteMessage(chatId, null, key);
          return;
        }
        if (!val) return;
        if (typeof val === "object" && val["#"] && Object.keys(val).filter((k) => k !== "_").length === 1) {
          const soul = val["#"];
          const prev = soulListeners.get(key);
          if (!prev || prev.soul !== soul) {
            if (prev && prev.chain) {
              try { prev.chain.off?.(); } catch (_) {}
            }
            const sChain = this.gun.get(soul).on((resolved) => {
              if (resolved !== undefined) {
                this._ingestRemoteMessage(chatId, resolved, key);
              }
            });
            soulListeners.set(key, { soul, chain: sChain });
          }
          return;
        }
        this._ingestRemoteMessage(chatId, val, key);
      });

      // Kick off an explicit snapshot fetch to wake cold Gun nodes on the relay
      this._fetchMessagesSnapshot(chatId, 2500, 1800).catch(() => {});
    }

    stream.callbacks.add(cb);

    return () => {
      const cur = this._messageStreams.get(chatId);
      if (!cur) return;
      cur.callbacks.delete(cb);
      if (cur.callbacks.size === 0) {
        if (cur.notifyTimer) clearTimeout(cur.notifyTimer);
        if (cur.chain) {
          try { cur.chain.off?.(); } catch (_) {}
        }
        for (const s of cur.soulListeners.values()) {
          try { s.chain?.off?.(); } catch (_) {}
        }
        cur.soulListeners.clear();
        this._messageStreams.delete(chatId);
      }
    };
  }

  async getMessages(chatId) {
    await this.ready;
    const initialCached = this._getCachedMessages(chatId);

    // If local cache is empty (cold chat created on another device), attach a live
    // collector so slow/chunked Gun relay replies settle cleanly on the FIRST open
    // instead of timing out with `[]` and requiring a re-click.
    if (initialCached.length === 0) {
      await new Promise((resolve) => {
        let settled = false;
        let settleTimer = null;
        let maxTimer = null;
        let unsub = null;
        const finish = () => {
          if (settled) return;
          settled = true;
          if (settleTimer) clearTimeout(settleTimer);
          if (maxTimer) clearTimeout(maxTimer);
          if (unsub) {
            try { unsub(); } catch (_) {}
          }
          resolve();
        };

        unsub = this.onMessagesChanged(chatId, (list) => {
          if (Array.isArray(list) && list.length > 0) {
            if (settleTimer) clearTimeout(settleTimer);
            settleTimer = setTimeout(finish, 320);
          }
        });

        // Also await snapshot fetch; if it immediately brings messages, settle after short window
        this._fetchMessagesSnapshot(chatId, 2800, 1800).then((list) => {
          if (Array.isArray(list) && list.length > 0) {
            if (settleTimer) clearTimeout(settleTimer);
            settleTimer = setTimeout(finish, 260);
          }
        }).catch(() => {});

        maxTimer = setTimeout(finish, 3200);
      });
      return this._getCachedMessages(chatId);
    }

    // Warm chat: quickly merge any remote updates without blocking long
    return this._fetchMessagesSnapshot(chatId, 1500, 1400);
  }

  async addMessage(chatId, msg) {
    await this.ready;
    const nonce = String(msg.nonce || ("msg_" + Date.now().toString(36) + "_" + Math.random().toString(36).slice(2, 7)));
    const timestamp = typeof msg.timestamp === "number"
      ? new Date(msg.timestamp).toISOString()
      : (msg.timestamp || new Date().toISOString());

    const cleanMsg = {
      nonce,
      timestamp,
      role: msg.role === "assistant" ? "assistant" : "user",
      content: msg.content ?? "",
      ...(msg.image ? {
        image: {
          path: msg.image.path || "",
          title: msg.image.title || "",
          description: msg.image.description || "",
          prompt: msg.image.prompt || (typeof msg.content === "string" ? msg.content : "") || "",
          url: msg.image.url || "",
        }
      } : {}),
      ...(msg.sources ? { sources: msg.sources } : {}),
      ...(msg.facts ? { facts: msg.facts } : {}),
      ...(msg.newFact ? { newFact: msg.newFact } : {}),
    };

    // 1. Immediately update local persistent cache
    const cached = this._getCachedMessages(chatId);
    const existingIdx = cached.findIndex((m) => String(m.nonce) === nonce);
    if (existingIdx >= 0) {
      if (!msg.timestamp && cached[existingIdx].timestamp) {
        cleanMsg.timestamp = cached[existingIdx].timestamp;
      }
      cached[existingIdx] = cleanMsg;
    } else {
      cached.push(cleanMsg);
    }
    this._setCachedMessages(chatId, cached);

    // 2. Encrypt content + sensitive extras and persist to Gun
    const encryptedContent = await this.crypto.encrypt(cleanMsg.content);
    const extrasObj = {};
    for (const ek of ["image", "sources", "facts", "newFact"]) {
      if (cleanMsg[ek] !== undefined) extrasObj[ek] = cleanMsg[ek];
    }
    const hasExtras = Object.keys(extrasObj).length > 0;
    const encExtras = hasExtras ? await this.crypto.encrypt(extrasObj) : null;
    const record = (encExtras && encExtras.encrypted)
      ? {
          nonce: cleanMsg.nonce,
          timestamp: cleanMsg.timestamp,
          role: cleanMsg.role,
          content: encryptedContent,
          encExtras,
          image: null,
          sources: null,
          facts: null,
          newFact: null,
        }
      : {
          ...cleanMsg,
          content: encryptedContent,
        };
    const serialized = serializeForGun(record);

    return new Promise((resolve) => {
      this.gun.get("chat_messages_" + chatId).get(nonce).put(serialized, (ack) => {
        if (ack && ack.err) {
          console.warn("[chat-store] Gun put message warning:", ack.err);
        }
        resolve(cleanMsg);
      });
      setTimeout(() => resolve(cleanMsg), 600);
    });
  }

  async deleteMessage(chatId, nonce) {
    if (!chatId || !nonce) return;
    await this.ready;
    const strNonce = String(nonce);

    // 1. Remove from local cache immediately
    const cached = this._getCachedMessages(chatId);
    const updated = cached.filter((m) => String(m.nonce || m.id) !== strNonce);
    this._setCachedMessages(chatId, updated);

    // 2. Put null in GunDB
    return new Promise((resolve) => {
      this.gun.get("chat_messages_" + chatId).get(strNonce).put(null, () => resolve(true));
      setTimeout(() => resolve(true), 400);
    });
  }

  async purgeMessagesFrom(chatId, nonce, text = "", options = {}) {
    if (!chatId) return;
    await this.ready;
    const strNonce = nonce ? String(nonce) : "";
    const targetTs = options?.timestamp ? String(options.timestamp) : "";
    const extraRemoveIds = new Set(
      Array.isArray(options?.removeIds) ? options.removeIds.filter(Boolean).map(String) : []
    );

    let list = this._getCachedMessages(chatId);
    const findTargetIdx = (arr) => {
      if (!Array.isArray(arr) || !arr.length) return -1;
      let i = strNonce ? arr.findIndex((m) => String(m.nonce || m.id) === strNonce) : -1;
      if (i === -1 && targetTs) {
        i = arr.findIndex((m) => String(m.timestamp || "") === targetTs);
      }
      if (i === -1 && text) {
        for (let k = arr.length - 1; k >= 0; k--) {
          if (arr[k]?.role === "user" && arr[k]?.content === text) {
            i = k;
            break;
          }
        }
      }
      return i;
    };

    let idx = findTargetIdx(list);
    if (idx === -1) {
      const loaded = await this.getMessages(chatId).catch(() => []);
      if (Array.isArray(loaded) && loaded.length) {
        list = loaded;
        idx = findTargetIdx(list);
      }
    }

    const keysToDelete = new Set(extraRemoveIds);
    if (strNonce) keysToDelete.add(strNonce);

    let remaining = list;
    if (idx !== -1) {
      const toRemove = list.slice(idx);
      remaining = list.slice(0, idx);
      for (const m of toRemove) {
        const key = String(m.nonce || m.id || "");
        if (key) keysToDelete.add(key);
      }
    } else if (keysToDelete.size > 0) {
      remaining = list.filter((m) => !keysToDelete.has(String(m.nonce || m.id || "")));
    }

    this._setCachedMessages(chatId, remaining);

    if (keysToDelete.size > 0) {
      await Promise.all(
        Array.from(keysToDelete).map(
          (key) =>
            new Promise((resolve) => {
              this.gun.get("chat_messages_" + chatId).get(key).put(null, () => resolve(true));
              setTimeout(() => resolve(true), 400);
            })
        )
      );
    }
  }

  // --- Knowledge Management ---

  onKnowledgeChanged(cb) {
    this._knowledgeCallbacks.add(cb);
    if (!this._knowledgeListener) this._subscribeKnowledge();
    Promise.resolve().then(() => {
      if (this._knowledgeCallbacks.has(cb)) cb(this.listKnowledge());
    });
    return () => this._knowledgeCallbacks.delete(cb);
  }

  _notifyKnowledge() {
    const list = this.listKnowledge();
    for (const cb of this._knowledgeCallbacks) cb(list);
  }

  _subscribeKnowledge() {
    this._loadKnowledgeFromIdb();
    this._knowledgeListener = this.gun.get("knowledge_" + this.tokenHash).map().on(async (val, key) => {
      if (!val || val.deleted) {
        if (this.knowledgeCache.get(key)) {
          this.knowledgeCache.delete(key);
          this._notifyKnowledge();
        }
        return;
      }
      try {
        let clean = { ...val };
        delete clean._;
        clean = deserializeFromGun(clean);
        if (clean.text && clean.text.encrypted) {
          try {
            clean.text = await this.crypto.decrypt(clean.text);
          } catch (e) {
            clean.text = clean.text?.ciphertext ? "[encrypted]" : clean.text;
          }
        }
        if (clean.tags && typeof clean.tags === "string") {
          try {
            clean.tags = JSON.parse(clean.tags);
          } catch {
            clean.tags = clean.tags.split(",").map((t) => t.trim()).filter(Boolean);
          }
        }
        if (!Array.isArray(clean.tags)) clean.tags = clean.tags ? [clean.tags] : [];
        if (clean.annotation_embedding && typeof clean.annotation_embedding === "string") {
          try {
            clean.annotation_embedding = JSON.parse(clean.annotation_embedding);
          } catch {
            clean.annotation_embedding = null;
          }
        }

        const prev = this.knowledgeCache.get(key);
        if (prev) {
          if (!clean.annotation_embedding && prev.annotation_embedding) {
            clean.annotation_embedding = prev.annotation_embedding;
          }
          if (!clean.imagePreview && prev.imagePreview) {
            clean.imagePreview = prev.imagePreview;
          }
          if (!clean.landmark && prev.landmark) clean.landmark = prev.landmark;
          if (!clean.event && prev.event) clean.event = prev.event;
          if (!clean.location && prev.location) clean.location = prev.location;
        }
        this.knowledgeCache.set(key, clean);
        idbPut("cards", { key: `${this.tokenHash}:${key}`, tokenHash: this.tokenHash, memoryId: key, card: clean });
        this._notifyKnowledge();
      } catch (e) {
        console.warn("[chat-store] knowledge parse failed:", key, e);
      }
    });
  }

  async _loadKnowledgeFromIdb() {
    if (this._idbLoaded) return;
    this._idbLoaded = true;
    try {
      const rows = await idbGetAllCardsForToken(this.tokenHash);
      let added = false;
      for (const row of rows) {
        if (row?.memoryId && row?.card && !this.knowledgeCache.has(row.memoryId)) {
          this.knowledgeCache.set(row.memoryId, row.card);
          added = true;
        }
      }
      if (added) this._notifyKnowledge();
      // Background: ensure existing locally-cached cards sync lightweight metadata (incl. landmarks) to GunDB without heavy blobs
      setTimeout(() => {
        this.compactKnowledgeInGun().catch(() => {});
      }, 4000);
    } catch (_) {}
  }

  async compactKnowledgeInGun() {
    if (this._compactingGun) return;
    this._compactingGun = true;
    try {
      const flagKey = `omd_gun_compact_v3_${this.tokenHash}`;
      if (typeof localStorage !== "undefined" && localStorage.getItem(flagKey) === "1") return;
      let count = 0;
      for (const [memoryId, card] of this.knowledgeCache.entries()) {
        if (!card || card.isChunk) continue;
        const patch = {
          _id: memoryId,
          memory_id: memoryId,
          document_id: card.document_id || "",
          title: card.title || "",
          contentType: card.contentType || "",
          mimeType: card.mimeType || "",
          taken_at: card.taken_at || "",
          takenAt: card.takenAt || "",
          location: card.location || "",
          gps: card.gps || "",
          landmark: card.landmark || "",
          event: card.event || "",
          duration: Number(card.duration || 0),
          content_hash: card.content_hash || "",
          timestamp: String(card.timestamp || ""),
          hasPreview: Boolean(card.imagePreview || card.hasPreview),
          ...(card.imagePreview ? { imagePreview: card.imagePreview } : {}),
          annotation_embedding: null,
        };
        if (Number.isFinite(card.gpsLat) && Number.isFinite(card.gpsLon)) {
          patch.gpsLat = card.gpsLat;
          patch.gpsLon = card.gpsLon;
        }
        this.gun.get("knowledge_" + this.tokenHash).get(memoryId).put(serializeForGun(patch));
        count++;
        if (count % 25 === 0) await new Promise((r) => setTimeout(r, 40));
      }
      if (typeof localStorage !== "undefined" && count > 0) {
        localStorage.setItem(flagKey, "1");
      }
    } finally {
      this._compactingGun = false;
    }
  }

  listKnowledge() {
    const list = Array.from(this.knowledgeCache.values()).filter((m) => m && !m.isChunk);
    list.sort((a, b) => new Date(b.created || b.timestamp || 0) - new Date(a.created || a.timestamp || 0));
    return list;
  }

  async getKnowledge() {
    await this.ready;
    return this.listKnowledge();
  }

  async deleteKnowledge(memoryId) {
    await this.ready;
    this.gun.get("knowledge_" + this.tokenHash).get(memoryId).put(null);
    this.knowledgeCache.delete(memoryId);
    await idbDelete("cards", `${this.tokenHash}:${memoryId}`);
    await this.deleteChunks(memoryId);
    this._notifyKnowledge();
  }

  async saveChunks(memoryId, chunks) {
    if (!Array.isArray(chunks) || chunks.length === 0) return;
    await idbPut("chunks", { key: `${this.tokenHash}:${memoryId}`, tokenHash: this.tokenHash, chunks });
    const node = this.gun.get("chunks_" + this.tokenHash).get(memoryId);
    const serialized = serializeForGun({ chunks, updated: new Date().toISOString() });
    return new Promise((resolve) => {
      node.put(serialized, () => resolve(true));
      setTimeout(() => resolve(true), 400);
    });
  }

  async getChunks(memoryId) {
    await this.ready;
    const localRow = await idbGet("chunks", `${this.tokenHash}:${memoryId}`);
    if (localRow && Array.isArray(localRow.chunks) && localRow.chunks.length > 0) {
      return localRow.chunks;
    }
    const data = await getWithTimeout(this.gun.get("chunks_" + this.tokenHash).get(memoryId), 2000);
    if (!data || !data.chunks) return [];
    if (typeof data.chunks === "string") {
      try {
        const parsed = JSON.parse(data.chunks);
        if (Array.isArray(parsed) && parsed.length > 0) {
          idbPut("chunks", { key: `${this.tokenHash}:${memoryId}`, tokenHash: this.tokenHash, chunks: parsed });
        }
        return parsed;
      } catch { return []; }
    }
    if (Array.isArray(data.chunks)) {
      if (data.chunks.length > 0) {
        idbPut("chunks", { key: `${this.tokenHash}:${memoryId}`, tokenHash: this.tokenHash, chunks: data.chunks });
      }
      return data.chunks;
    }
    return [];
  }

  async deleteChunks(memoryId) {
    await idbDelete("chunks", `${this.tokenHash}:${memoryId}`);
    this.gun.get("chunks_" + this.tokenHash).get(memoryId).put(null);
  }

  /** Дописывает annotation_embedding в существующую карточку (merge-put) и апдейтит кэш. */
  updateKnowledgeEmbedding(memoryId, embedding) {
    if (!memoryId || !Array.isArray(embedding)) return;
    this.gun
      .get("knowledge_" + this.tokenHash)
      .get(memoryId)
      .put({ annotation_embedding: JSON.stringify(embedding) });
    const cached = this.knowledgeCache.get(memoryId);
    if (cached) {
      const copy = { ...cached, annotation_embedding: embedding };
      this.knowledgeCache.set(memoryId, copy);
      this._notifyKnowledge();
    }
  }

  async addKnowledge(memo) {
    await this.ready;
    // Дедуп: если карточка для этого документа уже есть (по document_id-пути,
    // либо по имени для персональных), обновляем её вместо создания новой.
    const hasPath = !!memo.document_id && !memo.document_id.startsWith("user:note:");
    let existingId = null;
    for (const cached of this.knowledgeCache.values()) {
      if (!cached || cached.isChunk) continue;
      const cpath = cached.document_id || "";
      if (hasPath && cpath && cpath === memo.document_id) {
        existingId = cached._id || cached.memory_id || cached.id;
        break;
      }
      const personal = !cpath || cpath.startsWith("user:note:");
      const cTitle = (cached.title || "").toLowerCase().trim();
      const mTitle = (memo.title || "").toLowerCase().trim();
      if (!hasPath && personal && mTitle && cTitle === mTitle && !existingId) {
        existingId = cached._id || cached.memory_id || cached.id;
      }
    }
    const useExisting = existingId && !memo.memory_id && !memo._id;
    const memoryId = useExisting
      ? existingId
      : (memo.memory_id || memo._id || Math.random().toString(36).substr(2, 9));
    if (useExisting) {
      await this.deleteChunks(memoryId);
    }
    const tags = Array.isArray(memo.tags)
      ? memo.tags.filter(Boolean)
      : (typeof memo.tags === "string" ? memo.tags.split(",").map((t) => t.trim()).filter(Boolean) : []);
    const entry = {
      _id: memoryId,
      memory_id: memoryId,
      document_id: memo.document_id || "",
      title: memo.title || (memo.document_id ? memo.document_id.split("/").pop() : "Note"),
      text: await this.crypto.encrypt(memo.text || ""),
      tags,
      collection: memo.collection || "user",
      relevance: memo.relevance || "contextual",
      created: memo.created || new Date().toISOString(),
      timestamp: String(memo.timestamp || Date.now()),
      updated: new Date().toISOString(),
    };
    if (memo.imagePreview) {
      entry.imagePreview = memo.imagePreview;
    }
    if (memo.content_hash) {
      entry.content_hash = String(memo.content_hash);
    }
    if (memo.contentType) {
      entry.contentType = String(memo.contentType);
    }
    if (memo.mimeType) {
      entry.mimeType = String(memo.mimeType);
    }
    if (memo.taken_at) {
      entry.taken_at = String(memo.taken_at);
    }
    if (memo.gps) {
      entry.gps = String(memo.gps);
    }
    if (Number(memo.duration) > 0) {
      entry.duration = Number(memo.duration);
    }
    if (memo.landmark) {
      entry.landmark = String(memo.landmark);
    }
    if (memo.event) {
      entry.event = String(memo.event);
    }
    if (memo.location) {
      entry.location = String(memo.location);
    }
    if (memo.takenAt) {
      entry.takenAt = String(memo.takenAt);
    }
    if (Number.isFinite(memo.gpsLat) && Number.isFinite(memo.gpsLon)) {
      entry.gpsLat = memo.gpsLat;
      entry.gpsLon = memo.gpsLon;
    }
    if (Array.isArray(memo.annotation_embedding) && memo.annotation_embedding.length > 0) {
      entry.annotation_embedding = JSON.stringify(memo.annotation_embedding);
    }
    if (Array.isArray(memo.chunks) && memo.chunks.length > 0) {
      entry.chunk_count = memo.chunks.length;
      await this.saveChunks(memoryId, memo.chunks);
    }
    const cacheEntry = { ...entry, text: memo.text, tags };
    if (entry.annotation_embedding) {
      cacheEntry.annotation_embedding = memo.annotation_embedding;
    }
    this.knowledgeCache.set(memoryId, cacheEntry);
    await idbPut("cards", { key: `${this.tokenHash}:${memoryId}`, tokenHash: this.tokenHash, memoryId, card: cacheEntry });
    this._notifyKnowledge();

    // Keep GunDB knowledge_${tokenHash} free of 768-d annotation_embedding (~10KB/card),
    // while keeping compact imagePreview so offline devices can still render album covers.
    const gunEntry = { ...entry };
    if (gunEntry.imagePreview) {
      gunEntry.hasPreview = true;
    }
    delete gunEntry.annotation_embedding;

    const serialized = serializeForGun(gunEntry);
    return new Promise((resolve) => {
      let done = false;
      const finish = () => {
        if (done) return;
        done = true;
        resolve(cacheEntry);
      };
      this.gun.get("knowledge_" + this.tokenHash).get(memoryId).put(serialized, () => finish());
      setTimeout(finish, 1200);
    });
  }

  async stripKnowledgePreviews() {
    await this.ready;
    let cleaned = 0;
    for (const [memoryId, cached] of this.knowledgeCache.entries()) {
      if (!cached || cached.isChunk) continue;
      const docId = cached.document_id || "";
      if (!docId || docId.startsWith("user:note:")) continue;
      if (!cached.imagePreview && !cached.image_preview) continue;
      const updated = { ...cached, hasPreview: true };
      delete updated.imagePreview;
      delete updated.image_preview;
      this.knowledgeCache.set(memoryId, updated);
      await idbPut("cards", { key: `${this.tokenHash}:${memoryId}`, tokenHash: this.tokenHash, memoryId, card: updated });
      this.gun.get("knowledge_" + this.tokenHash).get(memoryId).put({ imagePreview: null, hasPreview: true });
      cleaned++;
      if (cleaned % 20 === 0) await new Promise((r) => setTimeout(r, 10));
    }
    if (cleaned > 0) this._notifyKnowledge();
    return { cleaned };
  }

  static cosineSimilarity(a, b) {
    if (!a || !b || a.length !== b.length || a.length === 0) return 0;
    let dot = 0, normA = 0, normB = 0;
    for (let i = 0; i < a.length; i++) {
      dot += a[i] * b[i];
      normA += a[i] * a[i];
      normB += b[i] * b[i];
    }
    const denom = Math.sqrt(normA) * Math.sqrt(normB);
    return denom === 0 ? 0 : dot / denom;
  }

  selectRelevantKnowledge(queryEmbedding, topN = 5) {
    if (!queryEmbedding || !Array.isArray(queryEmbedding) || queryEmbedding.length === 0) {
      return this.listKnowledge().map((m) => ({
        id: m._id || m.memory_id || m.id || "",
        title: m.title || "",
        text: m.text || "",
        tags: Array.isArray(m.tags) ? m.tags : [],
      }));
    }
    const scored = this.listKnowledge().map((m) => {
      const emb = m.annotation_embedding;
      const score = (Array.isArray(emb) && emb.length > 0)
        ? ChatStore.cosineSimilarity(queryEmbedding, emb)
        : -1;
      return { card: m, score };
    });
    scored.sort((a, b) => b.score - a.score);
    return scored.slice(0, topN).map(({ card: m }) => ({
      id: m._id || m.memory_id || m.id || "",
      title: m.title || "",
      text: m.text || "",
      tags: Array.isArray(m.tags) ? m.tags : [],
      score: scored.find((s) => s.card === m)?.score,
    }));
  }

  _settingsTimestampMs(obj) {
    if (!obj || typeof obj !== "object") return 0;
    const raw = obj.updated || obj.updated_at || "";
    const ts = Date.parse(raw);
    return Number.isFinite(ts) ? ts : 0;
  }

  _preferLocalOverRemoteSettings(remote, local) {
    if (!local || typeof local !== "object") return false;
    if (!remote || typeof remote !== "object") return true;
    const localCustom = Boolean(local.user_customized || (local.assistant_name && local.assistant_name !== "June"));
    const remoteCustom = Boolean(remote.user_customized || (remote.assistant_name && remote.assistant_name !== "June"));
    const localTs = this._settingsTimestampMs(local);
    const remoteTs = this._settingsTimestampMs(remote);
    if (localCustom && !remoteCustom && localTs >= remoteTs) {
      return true;
    }
    if (localTs > 0 && remoteTs > 0 && localTs > remoteTs) {
      return true;
    }
    return false;
  }

  async _pushEncryptedSettingsToGun(merged) {
    if (!this.gun || !this.tokenHash || !merged) return;
    try {
      await this.ready;
      const encrypted = await this.crypto.encrypt(merged);
      const node = this.gun.get("settings_" + this.tokenHash).get("current");
      return await new Promise((resolve) => {
        const timer = setTimeout(() => resolve(false), 3000);
        try {
          node.put(encrypted, (ack) => {
            clearTimeout(timer);
            if (ack && ack.err) {
              console.warn("[chat-store] _pushEncryptedSettingsToGun ack notice:", ack.err);
              resolve(false);
              return;
            }
            resolve(true);
          });
        } catch (err) {
          clearTimeout(timer);
          resolve(false);
        }
      });
    } catch (_) {
      return false;
    }
  }

  async getAssistantSettings() {
    await this.ready;
    const local = this._readSettingsLocal();
    const chain = this.gun.get("settings_" + this.tokenHash).get("current");
    // GunDB relay may respond with slight latency on a fresh tab or reload.
    // When local mirror exists, wait briefly for relay; otherwise wait longer for cold start.
    const timeoutMs = local ? 1500 : GUN_GET_TIMEOUT;
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const raw = await getWithTimeout(chain, timeoutMs);
        if (raw) {
          let clean = { ...raw };
          delete clean._;
          let candidate = clean;
          if (clean.encrypted && clean.ciphertext) {
            try {
              const decrypted = await this.crypto.decrypt(clean);
              if (decrypted && typeof decrypted === "object") {
                candidate = decrypted;
              }
            } catch (e) {
              console.warn("[chat-store] decrypt settings failed:", e);
              candidate = null;
            }
          }
          if (candidate && typeof candidate === "object") {
            if (this._preferLocalOverRemoteSettings(candidate, local)) {
              // Local mirror is newer (or user-customized vs stale remote defaults) — re-sync to relay
              this._pushEncryptedSettingsToGun(local).catch(() => {});
              return local;
            }
            this._writeSettingsLocal(candidate);
            return candidate;
          }
        }
      } catch (e) {
        console.warn("[chat-store] getAssistantSettings attempt failed:", e);
      }
      if (local && attempt === 0) {
        // Local mirror is available — return immediately and ensure relay has it
        this._pushEncryptedSettingsToGun(local).catch(() => {});
        return local;
      }
    }
    if (local) console.info("[chat-store] GunDB settings unreachable, using local mirror");
    return local;
  }

  subscribeAssistantSettings(callback) {
    if (!this.gun || !this.tokenHash) return () => {};
    const chain = this.gun.get("settings_" + this.tokenHash).get("current");
    chain.on(async (val) => {
      if (!val) return;
      let clean = { ...val };
      delete clean._;
      let candidate = clean;
      if (clean.encrypted && clean.ciphertext) {
        try {
          const decrypted = await this.crypto.decrypt(clean);
          if (decrypted && typeof decrypted === "object") {
            candidate = decrypted;
          } else {
            return;
          }
        } catch (e) {
          return;
        }
      }
      const local = this._readSettingsLocal();
      if (this._preferLocalOverRemoteSettings(candidate, local)) {
        return;
      }
      this._writeSettingsLocal(candidate);
      callback(candidate);
    });

    // Instant cross-tab synchronization via browser localStorage 'storage' event
    const localKey = this._settingsLocalKey();
    const onStorage = (ev) => {
      if (!ev || ev.key !== localKey || !ev.newValue) return;
      try {
        const parsed = JSON.parse(ev.newValue);
        if (parsed && typeof parsed === "object") {
          callback(parsed);
        }
      } catch (_) {}
    };
    if (typeof window !== "undefined") {
      window.addEventListener("storage", onStorage);
    }

    return () => {
      try { chain.off(); } catch (e) {}
      if (typeof window !== "undefined") {
        window.removeEventListener("storage", onStorage);
      }
    };
  }

  _settingsLocalKey() {
    return "omc_assistant_settings_" + this.tokenHash;
  }

  _writeSettingsLocal(obj) {
    if (typeof localStorage === "undefined") return;
    try {
      localStorage.setItem(this._settingsLocalKey(), JSON.stringify(obj));
    } catch (e) {
      console.warn("[chat-store] write settings local failed:", e);
    }
  }

  _readSettingsLocal() {
    if (typeof localStorage === "undefined") return null;
    try {
      const raw = localStorage.getItem(this._settingsLocalKey());
      if (raw) return JSON.parse(raw);
    } catch (e) {
      console.warn("[chat-store] read settings local failed:", e);
    }
    return null;
  }

  async updateAssistantSettings(settings) {
    await this.ready;
    if (!this.gun || !this.tokenHash) throw new Error("GunDB store not initialized");
    const existing = this._readSettingsLocal() || (await this.getAssistantSettings()) || {};
    delete existing._id;
    delete existing.encrypted;
    delete existing.ciphertext;
    delete existing.iv;

    const merged = { ...existing, ...settings };
    if (merged.avatar_source === "default") {
      delete merged.assistant_avatar;
      delete merged.avatarUrl;
    }
    merged.updated = new Date().toISOString();

    // Write to local cache immediately so other tabs (via storage event) and reloads never lose changes
    this._writeSettingsLocal(merged);

    await this._pushEncryptedSettingsToGun(merged);
    return merged;
  }

  onPromptsChanged(cb) {
    this._promptsCallbacks.add(cb);
    if (!this._promptsListener) this._subscribePrompts();
    Promise.resolve().then(() => {
      if (this._promptsCallbacks.has(cb)) cb(this.listPrompts());
    });
    return () => this._promptsCallbacks.delete(cb);
  }

  _notifyPrompts() {
    if (this._promptsNotifyTimer) {
      clearTimeout(this._promptsNotifyTimer);
      this._promptsNotifyTimer = null;
    }
    this._promptsNotifyTimer = setTimeout(() => {
      const list = this.listPrompts();
      for (const cb of this._promptsCallbacks) cb(list);
    }, 50);
  }

  _subscribePrompts() {
    this._promptsListener = this.gun.get("prompts_" + this.tokenHash).map().on((val, key) => {
      if (!val) {
        if (this.promptsCache.has(key)) {
          this.promptsCache.delete(key);
          this._notifyPrompts();
        }
        return;
      }
      try {
        let clean = { ...val };
        delete clean._;
        this.promptsCache.set(key, clean);
        this._notifyPrompts();
      } catch (e) {
        console.warn("[chat-store] prompt item parse error:", key, e);
      }
    });
  }

  listPrompts() {
    const list = Array.from(this.promptsCache.values());
    list.sort((a, b) => new Date(b.lastUsed || b.created || 0) - new Date(a.lastUsed || a.created || 0));
    return list;
  }

  async savePrompt(prompt, style = "", negative = "") {
    await this.ready;
    if (!prompt || !prompt.trim()) return null;
    const cleanPrompt = prompt.trim();
    const cleanStyle = (style || "").trim();
    const promptId = "p_" + simpleHash(cleanPrompt + cleanStyle);

    const node = this.gun.get("prompts_" + this.tokenHash).get(promptId);
    const existing = await getWithTimeout(node, 1000);

    let entry;
    if (existing) {
      entry = { ...existing };
      delete entry._;
      entry.lastUsed = new Date().toISOString();
      entry.usageCount = (entry.usageCount || 1) + 1;
    } else {
      entry = {
        _id: promptId,
        id: promptId,
        type: "prompt",
        text: cleanPrompt,
        style: cleanStyle,
        negative: (negative || "").trim(),
        created: new Date().toISOString(),
        lastUsed: new Date().toISOString(),
        usageCount: 1,
      };
    }

    return new Promise((resolve) => {
      node.put(entry, () => {
        this.promptsCache.set(promptId, entry);
        this._notifyPrompts();
        resolve(promptId);
      });
    });
  }

  async deletePrompt(promptId) {
    await this.ready;
    if (!promptId) return;
    const node = this.gun.get("prompts_" + this.tokenHash).get(promptId);
    return new Promise((resolve) => {
      node.put(null, () => {
        this.promptsCache.delete(promptId);
        this._notifyPrompts();
        resolve(true);
      });
    });
  }

  async associateFileWithPrompt(promptId, fileName, promptText = "") {
    await this.ready;
    if (!fileName) return;
    const cleanFileName = fileName.replace(/^\/+/, "");
    const assocId = "f_" + cleanFileName;
    const node = this.gun.get("prompt_associations_" + this.tokenHash).get(assocId);
    return new Promise((resolve) => {
      node.put({
        _id: assocId,
        type: "association",
        promptId: promptId || "",
        fileName: cleanFileName,
        promptText: promptText || "",
        timestamp: new Date().toISOString()
      }, () => resolve(true));
    });
  }

  async getPromptForFile(fileName) {
    await this.ready;
    if (!fileName) return null;
    const cleanFileName = fileName.replace(/^\/+/, "");
    const assocId = "f_" + cleanFileName;
    const node = this.gun.get("prompt_associations_" + this.tokenHash).get(assocId);
    const val = await getWithTimeout(node, 1000);
    if (val && (val.promptText || val.promptId)) {
      if (val.promptText) return val.promptText;
      if (val.promptId && this.promptsCache.has(val.promptId)) {
        return this.promptsCache.get(val.promptId).text;
      }
    }
    return null;
  }

  _directorStorageKey(seatKey = "default") {
    const cleanSeat = String(seatKey || "default").replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 80) || "default";
    return `omd_director_msgs:${this.tokenHash}:${cleanSeat}`;
  }

  async getDirectorHistory(seatKey = "default") {
    await this.ready;
    const cleanSeat = String(seatKey || "default").replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 80) || "default";
    const lsKey = this._directorStorageKey(cleanSeat);
    let localList = [];
    if (typeof window !== "undefined" && window.localStorage) {
      try {
        const raw = localStorage.getItem(lsKey);
        if (raw) {
          const parsed = JSON.parse(raw);
          if (Array.isArray(parsed)) localList = parsed;
        }
      } catch (_) {}
    }

    try {
      const node = this.gun.get("director_chats_" + this.tokenHash).get(cleanSeat);
      const remote = await getWithTimeout(node, 1500);
      if (remote && typeof remote.messages_json === "string") {
        const remoteList = JSON.parse(remote.messages_json);
        if (Array.isArray(remoteList)) {
          const remoteUpdated = Number(remote.updated || 0);
          const localUpdated = localList.length ? Number(localList[localList.length - 1]?.ts || 0) : 0;
          if (remoteList.length > 0 && (localList.length === 0 || remoteUpdated >= localUpdated)) {
            if (typeof window !== "undefined" && window.localStorage) {
              try {
                localStorage.setItem(lsKey, JSON.stringify(remoteList));
              } catch (_) {}
            }
            return remoteList;
          }
        }
      }
    } catch (_) {}

    return localList;
  }

  async saveDirectorHistory(seatKey = "default", messages = []) {
    await this.ready;
    const cleanSeat = String(seatKey || "default").replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 80) || "default";
    const lsKey = this._directorStorageKey(cleanSeat);
    const trimmed = (Array.isArray(messages) ? messages : [])
      .slice(-40)
      .map((m) => ({
        id: m.id || ("dm_" + Date.now()),
        role: m.role === "user" ? "user" : "assistant",
        text: String(m.text || ""),
        promptSnapshot: m.promptSnapshot ? String(m.promptSnapshot) : "",
        appliedSettings: m.appliedSettings || null,
        directorName: m.directorName ? String(m.directorName) : "",
        isError: Boolean(m.isError),
        ts: Number(m.ts || Date.now()),
      }));

    if (typeof window !== "undefined" && window.localStorage) {
      try {
        localStorage.setItem(lsKey, JSON.stringify(trimmed));
      } catch (_) {}
    }

    const payload = {
      seat: cleanSeat,
      messages_json: JSON.stringify(trimmed),
      updated: Date.now(),
    };
    const node = this.gun.get("director_chats_" + this.tokenHash).get(cleanSeat);
    return new Promise((resolve) => {
      node.put(payload, () => resolve(trimmed));
    });
  }

  async clearDirectorHistory(seatKey = "default") {
    await this.ready;
    const cleanSeat = String(seatKey || "default").replace(/[^a-zA-Z0-9_-]/g, "_").slice(0, 80) || "default";
    const lsKey = this._directorStorageKey(cleanSeat);
    if (typeof window !== "undefined" && window.localStorage) {
      try {
        localStorage.removeItem(lsKey);
      } catch (_) {}
    }
    const node = this.gun.get("director_chats_" + this.tokenHash).get(cleanSeat);
    return new Promise((resolve) => {
      node.put({ seat: cleanSeat, messages_json: "[]", updated: Date.now() }, () => resolve(true));
    });
  }

  destroy() {
    this._chatsCallbacks.clear();
    this._knowledgeCallbacks.clear();
    this._promptsCallbacks.clear();
    if (this._promptsNotifyTimer) clearTimeout(this._promptsNotifyTimer);
    if (this._listener) {
      try { this._listener.off?.(); } catch (_) {}
      this._listener = null;
    }
    if (this._knowledgeListener) {
      try { this._knowledgeListener.off?.(); } catch (_) {}
      this._knowledgeListener = null;
    }
    if (this._promptsListener) {
      try { this._promptsListener.off?.(); } catch (_) {}
      this._promptsListener = null;
    }
    for (const s of this._chatSoulListeners.values()) {
      try { s.chain?.off?.(); } catch (_) {}
    }
    this._chatSoulListeners.clear();
    for (const stream of this._messageStreams.values()) {
      if (stream.notifyTimer) clearTimeout(stream.notifyTimer);
      try { stream.chain?.off?.(); } catch (_) {}
      for (const s of stream.soulListeners.values()) {
        try { s.chain?.off?.(); } catch (_) {}
      }
      stream.soulListeners.clear();
      stream.callbacks.clear();
    }
    this._messageStreams.clear();
    if (this._boundResync && typeof window !== "undefined") {
      window.removeEventListener("online", this._boundResync);
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", this._boundResync);
      }
      this._boundResync = null;
    }
  }
}

export function getChatIcon(title = "") {
  if (!title) return "💬";
  const emojiRegex = /^(\p{Emoji_Presentation}|\p{Extended_Pictographic})/u;
  const match = title.trim().match(emojiRegex);
  if (match) return match[0];
  const lower = title.toLowerCase();
  if (lower.includes("rag") || lower.includes("knowledge") || lower.includes("doc")) return "💡";
  if (lower.includes("guide") || lower.includes("help") || lower.includes("how")) return "✨";
  if (lower.includes("invoice") || lower.includes("bill") || lower.includes("finance")) return "📄";
  if (lower.includes("report") || lower.includes("summary") || lower.includes("draft")) return "📝";
  if (lower.includes("code") || lower.includes("bug") || lower.includes("dev")) return "💻";
  if (lower.includes("check") || lower.includes("test")) return "🔍";
  return "💬";
}

let _instance = null;

export function getChatStore(token) {
  if (_instance && _instance.currentToken === token) return _instance;
  if (_instance) _instance.destroy?.();
  _instance = new ChatStore(token);
  _instance.currentToken = token;
  return _instance;
}
