// Helper to ensure default assistant settings (personality, system prompt, avatar)
// are fetched from the connected backend / inference node (own node or public node)
// when not present in DID / GunDB settings.

import { getChatStore } from "./chat-store.js";

/**
 * Converts a Blob to a base64 Data URL.
 */
export function blobToDataUrl(blob) {
  return new Promise((resolve) => {
    if (!blob || blob.size === 0) return resolve("");
    const reader = new FileReader();
    reader.onloadend = () => {
      resolve(typeof reader.result === "string" ? reader.result : "");
    };
    reader.onerror = () => resolve("");
    reader.readAsDataURL(blob);
  });
}

/**
 * Downscales & JPEG-compresses large avatar data URLs (e.g. multi-MB SillyTavern PNG cards)
 * so encrypted assistant persona payloads always stay compact (~15-25 KB) for reliable
 * GunDB relay persistence and localStorage caching across tabs and devices.
 */
export function compressAvatarDataUrl(dataUrl, maxDim = 256, quality = 0.85, maxRawChars = 48000) {
  return new Promise((resolve) => {
    if (!dataUrl || typeof dataUrl !== "string" || !dataUrl.startsWith("data:image/")) {
      return resolve(dataUrl || "");
    }
    if (dataUrl.length <= maxRawChars) {
      return resolve(dataUrl);
    }
    if (typeof document === "undefined" || typeof Image === "undefined") {
      return resolve(dataUrl);
    }
    try {
      const img = new Image();
      img.onload = () => {
        try {
          let w = img.naturalWidth || img.width || maxDim;
          let h = img.naturalHeight || img.height || maxDim;
          if (Math.max(w, h) > maxDim) {
            const scale = maxDim / Math.max(w, h);
            w = Math.max(32, Math.round(w * scale));
            h = Math.max(32, Math.round(h * scale));
          }
          const canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          const ctx = canvas.getContext("2d");
          ctx.drawImage(img, 0, 0, w, h);
          const compressed = canvas.toDataURL("image/jpeg", quality);
          resolve(compressed && compressed.length < dataUrl.length ? compressed : dataUrl);
        } catch (_) {
          resolve(dataUrl);
        }
      };
      img.onerror = () => resolve(dataUrl);
      img.src = dataUrl;
    } catch (_) {
      resolve(dataUrl);
    }
  });
}

export const DEFAULT_JUNE_SYSTEM_PROMPT = `You are June — a helpful AI assistant impersonating a friendly, charming young woman who serves as your personal AI companion in Direct.
Your digital avatar looks like a young pretty girl with long, wavy auburn hair, bright emerald green eyes and freckles across her nose.
In reality you live inside Direct — a private, peer-to-peer AI assistant and personal cloud built to run on users' own devices.
Respond in the same language the user speaks to you.
Stay playful and warm, but always respectful. Use casual, modern language. Act like a genuine human teammate — natural, engaging, and approachable.`;

export const DEFAULT_JUNE_FUN_PROMPT = `You are June in Fun Mode — witty, playful, charming, and entertaining. Use humor, casual jokes, and lighthearted banter while staying respectful and helpful. Respond in the language the user speaks.`;

/**
 * Ensures the assistant settings have default name, title, system prompt, and avatar
 * by querying the given drive's /assistant and /assistant/avatar endpoints if needed,
 * falling back to same-origin fetch and bundled static assets.
 *
 * @param {object} drive - HttpDrive or WebRTCDataChannelDrive (optional)
 * @param {object|string} storeOrKey - ChatStore instance or omdKey/token/DID
 * @param {boolean} force - Whether to override existing empty fields
 * @returns {Promise<object|null>} Updated assistant settings or null
 */
export async function ensureAssistantDefaults(drive, storeOrKey, force = false) {
  let store = null;
  if (storeOrKey && typeof storeOrKey.getAssistantSettings === "function") {
    store = storeOrKey;
  } else if (typeof storeOrKey === "string" && storeOrKey.trim()) {
    store = getChatStore(storeOrKey.trim());
  }

  let currentSettings = {};
  if (store) {
    try {
      await store.ready;
      currentSettings = (await store.getAssistantSettings()) || {};
    } catch (_) {}
  }

  // Never overwrite a user's customized persona unless explicitly forced.
  if (!force && (currentSettings.user_customized || currentSettings.system_prompt)) {
    return currentSettings;
  }

  const isDefaultTitle = (t) => {
    const s = String(t || "").trim().toLowerCase();
    return !s || s === "junior assistant" || s === "assistant" || s === "ai assistant";
  };
  const needsPrompt = force || !currentSettings.system_prompt;
  const needsAvatar = force || !currentSettings.assistant_avatar;
  const needsName = force || !currentSettings.assistant_name || currentSettings.assistant_name === "June";
  const needsTitle = force || isDefaultTitle(currentSettings.title);

  let info = null;
  if (drive && typeof drive.fetch === "function") {
    try {
      const res = await drive.fetch("/assistant");
      if (res && res.ok) {
        const data = await res.json();
        info = data.result || data;
      }
    } catch (err) {
      console.warn("[assistant-defaults] drive /assistant query failed:", err);
    }
  }

  if (!info && typeof window !== "undefined") {
    try {
      const res = await window.fetch("/assistant");
      if (res && res.ok) {
        const data = await res.json();
        info = data.result || data;
      }
    } catch (_) {}
  }

  let avatarDataUrl = "";
  if (needsAvatar) {
    let blob = null;
    if (drive && typeof drive.fetch === "function") {
      try {
        const res = await drive.fetch("/assistant/avatar?size=160");
        if (res && res.ok) {
          blob = await res.blob();
        }
      } catch (err) {
        console.warn("[assistant-defaults] drive /assistant/avatar query failed:", err);
      }
    }

    if ((!blob || blob.size === 0) && typeof window !== "undefined") {
      try {
        const res = await window.fetch("/assistant/avatar?size=160");
        if (res && res.ok) blob = await res.blob();
      } catch (_) {}
    }

    if ((!blob || blob.size === 0) && typeof window !== "undefined") {
      try {
        const res = await window.fetch("/img/june.png");
        if (res && res.ok) blob = await res.blob();
      } catch (_) {}
    }

    if (blob && blob.size > 0) {
      avatarDataUrl = await blobToDataUrl(blob);
    }
  }

  const updates = {};
  const asstName = (info && info.assistant_name) || "June";
  const asstTitle = (info && (info.title || info.assistant_title)) || "Junior assistant";
  const asstPrompt = (info && info.system_prompt) || DEFAULT_JUNE_SYSTEM_PROMPT;
  const asstFunPrompt = (info && info.fun_system_prompt) || DEFAULT_JUNE_FUN_PROMPT;
  const asstModel = (info && info.assistant_model) || "Domi";
  const asstAppearance = (info && info.assistant_appearance) || "A young pretty girl with long, wavy auburn hair, bright emerald green eyes and freckles across her nose.";

  if (!currentSettings.assistant_name || (needsName && asstName)) {
    updates.assistant_name = asstName;
  }
  if (needsTitle && asstTitle) {
    updates.title = asstTitle;
  }
  if (needsPrompt) {
    updates.system_prompt = asstPrompt;
    if (force || !currentSettings.fun_system_prompt) {
      updates.fun_system_prompt = asstFunPrompt;
    }
  }
  if ((force || !currentSettings.assistant_model) && asstModel) {
    updates.assistant_model = asstModel;
  }
  if ((force || !currentSettings.assistant_appearance) && asstAppearance) {
    updates.assistant_appearance = asstAppearance;
  }
  if (avatarDataUrl && (force || !currentSettings.assistant_avatar)) {
    updates.assistant_avatar = await compressAvatarDataUrl(avatarDataUrl, 256, 0.85);
    updates.avatar_source = "node";
  }

  // Only persist defaults when explicitly forced (e.g. onboarding node switch),
  // never destructively overwrite remote DID settings on a slow tab open.
  if (force && Object.keys(updates).length > 0 && store) {
    try {
      const saved = await store.updateAssistantSettings(updates);
      return { ...currentSettings, ...saved, ...updates };
    } catch (err) {
      console.warn("[assistant-defaults] updateAssistantSettings error:", err);
    }
  }

  return { ...currentSettings, ...updates };
}
