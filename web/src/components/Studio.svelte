<script>
  import { createEventDispatcher, onMount, onDestroy, tick } from "svelte";
  import { fly, fade } from "svelte/transition";
  import { _, locale } from "../lib/i18n/index.js";
  import lightGallery from "lightgallery";
  import { setupGalleryPagination, isJustFileName } from "../lib/gallery-pagination.js";
  import FolderPicker from "./FolderPicker.svelte";
  import PersonaLoreBuilder from "./PersonaLoreBuilder.svelte";
  import { deviceRegistry } from "../lib/device-registry.js";
  import { profileStore } from "../lib/profile-store.js";
  import { getViewerSettings } from "../lib/viewer-settings.js";
  import {
    parseStoragePath,
    DEFAULT_STORAGE_PATH,
    getLocalDevice
  } from "../lib/storage-path.js";
  import { issueConsent, getClientDeviceServer } from "../lib/client-device-server.js";
  import { getOrCreateLocalLinkId } from "../lib/local-client.js";
  import { mcpKeysStore, getMcpPayload, saveMcpAppKey } from "../lib/mcp-keys.js";
  import { injectPngAiMetadata } from "../lib/png-ai-meta.js";
  import { setDidStudioEnabled } from "../lib/identity/persistent.js";
  import { getClientPlatform, isNativeMobile, isPrimaryWebGateway, sanitizeExternalCheckoutText } from "../lib/platform.js";
  import { getAcquisitionHeaderValue } from "../lib/acquisition.js";
  import {
    contentModeStore,
    setGlobalContentMode,
    hasSensitiveReadmeContent,
    hasSensitiveTag,
    stripSensitiveHashtags
  } from "../lib/content-mode.js";
  import { aiNodeStore, aiOnmychatHeaders, getClientHordeSettings, setRenderNode, clearRenderNode } from "../lib/ai-node.js";
  import {
    pushSubViewHistory,
    dismissSubViewHistory,
    enrichCreationAttributes,
    parseReadmeSidecarText,
    buildTimelineDayGroups,
    buildMonthScrubberMarkers,
  } from "../lib/media-albums.js";
  import { isStoryOrLongReadme, parseStoryReadmeMeta } from "../lib/story-composer.js";
  import StoryComicView from "./StoryComicView.svelte";
  import ShareStoryModal from "./ShareStoryModal.svelte";
  import ReportContentModal from "./ReportContentModal.svelte";
  import PersonalLoraModal from "./PersonalLoraModal.svelte";
  import BrandAmbassadorStudio from "./BrandAmbassadorStudio.svelte";
  let reportStudioItem = null;
  let personalLoraEnabled = false;
  let personalLoraModels = [];
  let personalLoraRunningJob = null;
  let personalLoraThumbs = {};
  let brandAmbassadorEnabled = false;
  let showPersonalLoraModal = false;
  let personalLoraDefaultTab = "vault";

  function openPersonalLora(tab = "train") {
    personalLoraDefaultTab = tab;
    showPersonalLoraModal = true;
  }

  function usePersonalLoraInStudio(model) {
    if (!model || !model.preset_id) return;
    sliders = { ...sliders, archetypes: [model.preset_id], archetype: model.preset_id };
    saveLocalSliders(sliders);
    activeTab = "gallery";
  }

  function _ploraFetch(url, opts) {
    if (httpDrive && typeof httpDrive.fetch === "function") {
      return httpDrive.fetch(url, opts);
    }
    return fetch(url, opts);
  }

  const _ploraThumbInFlight = new Set();
  async function hydratePersonalLoraThumbs(models) {
    const headers = buildAuthHeaders();
    for (const m of models || []) {
      if (!m || !m.id || !m.has_thumb || personalLoraThumbs[m.id] || _ploraThumbInFlight.has(m.id)) continue;
      _ploraThumbInFlight.add(m.id);
      try {
        const res = await _ploraFetch(`/personal-lora/models/${encodeURIComponent(m.id)}/thumb`, {
          method: "GET",
          headers,
        });
        if (res && res.ok) {
          const blob = await res.blob();
          personalLoraThumbs = { ...personalLoraThumbs, [m.id]: URL.createObjectURL(blob) };
        }
      } catch (_) {
        _ploraThumbInFlight.delete(m.id);
      }
    }
  }

  async function refreshPersonalLoraSummary() {
    if (isMobileClientApp) return;
    try {
      const res = await _ploraFetch("/personal-lora/status", {
        method: "GET",
        headers: buildAuthHeaders(),
      });
      if (res && res.ok) {
        const d = await res.json();
        personalLoraEnabled = Boolean(d && d.enabled);
        personalLoraModels = Array.isArray(d && d.models) ? d.models : [];
        personalLoraRunningJob = (Array.isArray(d && d.jobs) ? d.jobs : []).find((j) =>
          j && ["queued", "staging", "provisioning_gpu", "training", "saving"].includes(j.status)
        ) || null;
        hydratePersonalLoraThumbs(personalLoraModels);
      }
    } catch (_) {}
  }
  import defaultKreaPresets from "../lib/krea_presets.json";

  let civitaiAccounts = [];
  $: userCivitaiMcpApps = Object.values(($mcpKeysStore && $mcpKeysStore.byApp) || {}).filter((app) => {
    if (!app || !app.key) return false;
    const id = String(app.appId || "").toLowerCase();
    const name = String(app.name || "").toLowerCase();
    const url = String(app.url || "").toLowerCase();
    return id === "civitai" || id.startsWith("civitai_") || id.startsWith("civitai-") || url.includes("civitai.") || name.includes("civitai");
  });
  $: hasCivitaiToken = userCivitaiMcpApps.length > 0;
  $: canPublishCivitai = true;
  $: effectiveCivitaiAccounts = userCivitaiMcpApps.map((app) => {
    const resolved = (civitaiAccounts || []).find((a) => String(a.id || "").toLowerCase() === String(app.appId || "").toLowerCase());
    if (resolved) return resolved;
    return {
      id: app.appId,
      username: "",
      label: app.name || app.appId
    };
  });

  export let httpDrive = null;
  export let deviceDrive = null;
  export let targetDevice = null;
  export let isPublicAiNode = false;
  export let initialStorySeed = null;
  export let initialEditPersona = null;
  export let targetLinkId = "";
  export let isPrivateMode = false;
  export let omdKey = "";
  export let chatStore = null;
  export let isDarkTheme = true;
  export let contentMode = "work";
  export let isOverlayHeader = false;
  export let sidebarOpen = true;
  export let showCloseButton = true;
  export let defaultStorage = "";
  export let userName = "";
  export let sdxlSupported = true;
  export let kreaSupported = true;

  const isMobileClientApp = isNativeMobile();
  // Optional server-provided extension banner/modal slot (empty in open-source deployments)
  let studioBanner = null;
  let dismissedStudioBanner = false;
  let highlightStudioBanner = false;
  let bannerHighlightTimer = null;
  let showStudioBannerModal = false;
  let bannerActionBusy = "";
  let bannerActionNote = "";
  try {
    if (typeof sessionStorage !== "undefined") {
      dismissedStudioBanner = sessionStorage.getItem("omd_studio_banner_dismissed") === "1";
    }
  } catch (_err) {}

  function dismissStudioBanner() {
    dismissedStudioBanner = true;
    try {
      if (typeof sessionStorage !== "undefined") {
        sessionStorage.setItem("omd_studio_banner_dismissed", "1");
      }
    } catch (_err) {}
  }

  function triggerStudioBannerHighlight() {
    if (isMobileClientApp || !studioBanner) return;
    dismissedStudioBanner = false;
    try {
      if (typeof sessionStorage !== "undefined") {
        sessionStorage.removeItem("omd_studio_banner_dismissed");
      }
    } catch (_err) {}
    highlightStudioBanner = false;
    if (bannerHighlightTimer) clearTimeout(bannerHighlightTimer);
    tick().then(() => {
      highlightStudioBanner = true;
      bannerHighlightTimer = setTimeout(() => {
        highlightStudioBanner = false;
      }, 2400);
    });
  }

  function handleStudioBannerAction(act) {
    if (isMobileClientApp || !act) return;
    if (act.kind === "modal") {
      bannerActionNote = "";
      bannerActionBusy = "";
      showStudioBannerModal = true;
    } else if (act.kind === "connect_node") {
      showStudioBannerModal = false;
      showRenderNodePopup = true;
      renderNodeInput = activeRenderNodeId || renderNodeInput;
    } else if (act.kind === "soon") {
      bannerActionNote = studioBanner?.modal?.checkout_soon_msg || "";
    } else if (act.kind === "checkout" && act.endpoint && act.plan_id) {
      runStudioBannerCheckout(act.endpoint, act.plan_id);
    }
  }

  async function runStudioBannerCheckout(endpoint, planId) {
    if (isMobileClientApp || bannerActionBusy) return;
    bannerActionBusy = planId;
    bannerActionNote = "";
    const openedMsg = studioBanner?.modal?.checkout_opened_msg || "";
    const soonMsg = studioBanner?.modal?.checkout_soon_msg || "";
    try {
      const fetchFn = getKreaFetch();
      const res = await fetchFn(endpoint, {
        method: "POST",
        headers: {
          ...buildAuthHeaders(),
          "Content-Type": "application/json",
        },
        body: JSON.stringify({ plan_id: planId, source: "studio" }),
      });
      if (res && res.ok) {
        const data = await res.json();
        if (data && data.checkout_url) {
          window.open(data.checkout_url, "_blank", "noopener,noreferrer");
          bannerActionNote = openedMsg;
        } else {
          bannerActionNote = soonMsg;
        }
      } else {
        bannerActionNote = soonMsg;
      }
    } catch (_err) {
      bannerActionNote = soonMsg;
    } finally {
      bannerActionBusy = "";
    }
  }

  // Studio capability state (gated silently by DID flag + /krea/status)
  let studioTier = "standard";
  let kreaBackendMode = "modal";
  let kreaAllowed = false;
  let videoAllowed = false;
  let directorAllowed = false;
  let uncensoredEntitled = false;
  $: effectiveContentMode = $contentModeStore || contentMode || "work";
  $: canToggleWorkFun = Boolean(isPrivateMode || uncensoredEntitled);
  $: canImportCivitaiLoras = Boolean(isPrivateMode || studioTier === "owner");

  $: if (statusLoadedOnce && !canToggleWorkFun && (sliders.base_model === "semi_realism" || sliders.base_model === "sick_ollie")) {
    setBaseModel("realism");
  }

  let _lastSyncedPresetsMode = "";
  $: if (statusLoadedOnce && effectiveContentMode && effectiveContentMode !== _lastSyncedPresetsMode) {
    _lastSyncedPresetsMode = effectiveContentMode;
    refreshStudioStatusAndPresets();
  }

  let _lastSyncedAiNodeSig = "";
  $: {
    const sig = `${$aiNodeStore?.choice || ""}:${$aiNodeStore?.aiMode || ""}:${$aiNodeStore?.renderNodeId || ""}`;
    if (statusLoadedOnce && sig !== _lastSyncedAiNodeSig) {
      _lastSyncedAiNodeSig = sig;
      refreshStudioStatusAndPresets();
    } else if (!statusLoadedOnce) {
      _lastSyncedAiNodeSig = sig;
    }
  }

  let showRenderNodePopup = false;
  let renderNodeInput = "";
  let renderNodeInfo = null;
  let isProbingRenderNode = false;
  let renderNodeError = "";

  $: activeRenderNodeId = ($aiNodeStore?.renderNodeId || "").trim();
  $: renderNodeShortLabel = (() => {
    if (!activeRenderNodeId) return $_("krea_render_node_btn", {}, "GPU");
    if (renderNodeInfo?.online && renderNodeInfo?.gpu_name) {
      const shortGpu = String(renderNodeInfo.gpu_name).replace(/NVIDIA GeForce\s+/i, "").replace(/NVIDIA\s+/i, "").trim();
      return shortGpu.length > 16 ? shortGpu.slice(0, 16) : shortGpu;
    }
    return activeRenderNodeId.slice(0, 8);
  })();

  async function probeAndSaveRenderNode(targetId = null, force = true) {
    const cleanId = String(targetId !== null ? targetId : renderNodeInput || activeRenderNodeId || "").trim();
    if (!cleanId) return;
    if (!/^[a-zA-Z0-9_-]{6,80}$/.test(cleanId)) {
      renderNodeError = $_("krea_render_node_invalid", {}, "Invalid LinkID format");
      return;
    }
    isProbingRenderNode = true;
    renderNodeError = "";
    try {
      const fetchFn = getKreaFetch();
      const res = await fetchFn("/krea/render-node/probe", {
        method: "POST",
        headers: buildAuthHeaders(),
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          link_id: cleanId,
          force,
          settings: getClientHordeSettings(),
        }),
      });
      setRenderNode(cleanId);
      renderNodeInput = cleanId;
      if (res && res.ok) {
        const info = await res.json();
        renderNodeInfo = info;
        if (!info.online) {
          renderNodeError = $_("krea_render_node_sleeping_hint", {}, "Node is currently sleeping or offline. Start your Vast.ai / cloud instance and retry.");
        }
      } else {
        renderNodeInfo = { link_id: cleanId, online: false, state: "offline" };
        renderNodeError = $_("krea_render_node_sleeping_hint", {}, "Node is currently sleeping or offline. Start your Vast.ai / cloud instance and retry.");
      }
      await refreshStudioStatusAndPresets();
    } catch (err) {
      renderNodeInfo = { link_id: cleanId, online: false, state: "offline" };
      renderNodeError = err?.message || $_("krea_render_node_sleeping_hint", {}, "Node is currently sleeping or offline. Start your Vast.ai / cloud instance and retry.");
    } finally {
      isProbingRenderNode = false;
    }
  }

  async function disconnectRenderNode() {
    clearRenderNode();
    renderNodeInfo = null;
    renderNodeInput = "";
    renderNodeError = "";
    showRenderNodePopup = false;
    await refreshStudioStatusAndPresets();
  }

  function toggleStudioContentMode() {
    const next = effectiveContentMode === "fun" ? "work" : "fun";
    contentMode = setGlobalContentMode(next);
  }
  let kreaDailyRemaining = null;
  let kreaDailyLimit = null;
  let memberCredits = null;
  let kreaLockNotice = "";
  let generationError = "";
  let mediaGenDisabled = false;
  let statusLoadedOnce = false;
  let sdxlModelLabels = null;
  const DEFAULT_SDXL_WORK_LABELS = {
    realistic: "RealVisXL V5",
    perfect: "DreamShaper XL",
    fantasy: "ZavyChroma XL",
    tooned: "RealCartoon XL",
  };
  function sdxlLabel(slot, mode = effectiveContentMode, labels = sdxlModelLabels) {
    const key = String(slot || "realistic").replace(/^sdxl_/, "");
    const bucket = mode === "fun" ? (labels?.fun || labels?.work) : labels?.work;
    return (bucket && bucket[key]) || DEFAULT_SDXL_WORK_LABELS[key] || "SDXL";
  }
  let pendingSavedDirectorOpen = false;
  let activeVideoModalItem = null;
  let serverStudioEnabledFlag = false;

  $: hasDidStudio = Boolean(serverStudioEnabledFlag || ($profileStore && $profileStore.studio) || isPrivateMode);
  $: effectiveKreaSupported = Boolean(kreaSupported || (statusLoadedOnce && kreaAllowed && serverStudioEnabledFlag));
  $: canShowStudioTab = Boolean(hasDidStudio && effectiveKreaSupported && kreaAllowed);
  $: canShowVideoTab = Boolean(hasDidStudio && effectiveKreaSupported && kreaAllowed && videoAllowed);
  $: canShowTurboTab = Boolean(isPrivateMode || studioTier === "owner");
  $: isNodeOwner = Boolean(isPrivateMode && !isPublicAiNode);
  $: canShowDirectorStoryboard = Boolean(hasDidStudio && directorAllowed);
  $: canShowDirector = true;

  $: if (
    statusLoadedOnce &&
    canShowStudioTab &&
    studioTier === "guest_trial" &&
    isSdxlModel(sliders.base_model) &&
    !userPickedEngineMode
  ) {
    setBaseModel(lastDitModel || "realism", true);
  }

  $: if (!canShowDirectorStoryboard && directorTab === "storyboard") {
    directorTab = "prompt";
  }
  $: if (canShowDirector && pendingSavedDirectorOpen) {
    pendingSavedDirectorOpen = false;
    showDirectorPanel = true;
  }

  function extractUrlFromText(txt) {
    if (!txt || isMobileClientApp || !isPrimaryWebGateway()) return "";
    const m = String(txt).match(/https?:\/\/[^\s)>]+/);
    return m ? m[0].replace(/[.,;!?]+$/, "") : "";
  }

  function stripUrlFromText(txt) {
    if (!txt) return "";
    return String(txt).replace(/https?:\/\/[^\s)>]+/g, "").replace(/[:—–\-]\s*$/, "").trim();
  }

  const dispatch = createEventDispatcher();

  let innerWidth = typeof window !== "undefined" ? window.innerWidth : 1024;
  $: isMobile = innerWidth < 768;

  // Active top tab: 'gallery' | 'personas'
  let activeTab = "gallery";

  // Gallery items & Personas
  let items = [];

  let mainLibrarySortOrder = typeof localStorage !== "undefined"
    ? localStorage.getItem("omd_krea_sort") || localStorage.getItem("omd_creations_sort") || "desc"
    : "desc";
  let sortOrder = mainLibrarySortOrder; // 'desc' (newest first) | 'asc' (oldest first)

  function getItemTimestamp(item) {
    if (!item) return 0;
    const name = item.name || item.id || "";
    // 1. Try YYYYMMDD_HHMMSS (e.g. KREA_00001_20261015_145535.png, IMG_00001_20261013_081139.png)
    const matchYmdHms = name.match(/_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})/);
    if (matchYmdHms) {
      const [_, y, m, d, h, min, s] = matchYmdHms;
      const parsedTime = new Date(parseInt(y, 10), parseInt(m, 10) - 1, parseInt(d, 10), parseInt(h, 10), parseInt(min, 10), parseInt(s, 10)).getTime();
      if (!isNaN(parsedTime)) return parsedTime;
    }
    // 2. Try 13-digit Unix ms timestamp (e.g. krea_1729000000000.png)
    const match13 = name.match(/_(\d{13})/);
    if (match13) {
      const parsedTime = parseInt(match13[1], 10);
      if (!isNaN(parsedTime)) return parsedTime;
    }
    // 3. Try item.date
    if (item.date instanceof Date) {
      const t = item.date.getTime();
      if (!isNaN(t) && t > 0) return t;
    } else if (typeof item.date === "number" && !isNaN(item.date) && item.date > 0) {
      return item.date;
    } else if (item.date) {
      const t = new Date(item.date).getTime();
      if (!isNaN(t) && t > 0) return t;
    }
    return 0;
  }

  function sortItemsList(list, order = sortOrder) {
    return [...list].sort((a, b) => {
      const timeA = getItemTimestamp(a);
      const timeB = getItemTimestamp(b);
      if (timeA !== timeB) {
        return order === "desc" ? timeB - timeA : timeA - timeB;
      }
      return order === "desc"
        ? (b.name || "").localeCompare(a.name || "")
        : (a.name || "").localeCompare(b.name || "");
    });
  }

  async function toggleSortOrder() {
    sortOrder = sortOrder === "desc" ? "asc" : "desc";
    if (!activeStorySubfolder) {
      mainLibrarySortOrder = sortOrder;
      if (typeof localStorage !== "undefined") {
        localStorage.setItem("omd_krea_sort", sortOrder);
        localStorage.setItem("omd_creations_sort", sortOrder);
      }
    }
    items = sortItemsList(items, sortOrder);
    await tick();
    initLightGallery();
  }

  const SELECTED_PERSONAS_KEY = "krea_selected_personas";

  function getLocalSelectedPersonas(currentPersonas) {
    if (typeof localStorage === "undefined") return [];
    try {
      const raw = localStorage.getItem(SELECTED_PERSONAS_KEY);
      if (raw) {
        const ids = JSON.parse(raw);
        if (Array.isArray(ids)) {
          return (currentPersonas || []).filter((p) => ids.includes(p.id));
        }
      }
    } catch (_) {}
    return [];
  }

  function saveLocalSelectedPersonas(selectedList) {
    if (typeof localStorage === "undefined") return;
    try {
      localStorage.setItem(
        SELECTED_PERSONAS_KEY,
        JSON.stringify((selectedList || []).map((p) => p.id))
      );
    } catch (_) {}
  }

  let personas = [];
  let selectedPersonas = [];
  $: selectedPersona = selectedPersonas[0] || null;

  $: if (typeof localStorage !== "undefined" && selectedPersonas) {
    saveLocalSelectedPersonas(selectedPersonas);
  }
  let isLoadingFiles = true;
  let isGenerating = false;
  let generationElapsed = 0;
  let generationTimer = null;
  let generatingPrompt = "";
  let generatingPersona = "";
  let generatingStage = "warming"; // "warming" | "generating" | "saving"
  let warmingPhase = "preparing"; // "preparing" | "booting" | "loading_models"
  let generatingPassLabel = "";
  let generatingStep = 0;
  let generatingTotalSteps = 0;
  let isGpuWarm = false;
  let gpuWarmUntil = 0;
  let lastGenFinishedAt = 0;
  let isRandomizingPrompt = false;

  // --- AI Director's Chair State ---
  let showDirectorPanel = false;
  let directorTab = "prompt"; // "prompt" | "storyboard"
  let directorArtMode = "auto"; // "auto" | "editorial" | "abstract" | "surreal" | "cinema"
  let directorInput = "";
  let isDirectorThinking = false;
  let directorMessages = [];
  let promptUndoStack = [];
  let directorInputEl = null;
  let directorFeedEl = null;
  let studioMainEl = null;
  let composerHeight = 200;

  let defaultDirectorProfile = {
    name: "June",
    title: "",
    personality: "",
    avatarUrl: "/img/june.png",
    loaded: false
  };
  let directorSeatId = "default";
  let showDirectorSeatMenu = false;
  let directorHistoryLoadedKey = "";
  let directorHistoryLoadSeq = 0;

  $: canSwitchDirectorPersona = Boolean(isPrivateMode || studioTier === "owner");
  $: activeDirectorPersona = (canSwitchDirectorPersona && directorSeatId && directorSeatId.startsWith("persona:"))
    ? ((personas || []).find((p) => p && `persona:${p.id}` === directorSeatId) || null)
    : null;
  $: activeDirector = activeDirectorPersona
    ? {
        seatKey: `persona_${activeDirectorPersona.id}`,
        isCustom: true,
        id: activeDirectorPersona.id,
        name: activeDirectorPersona.name || "Persona",
        title: $_("krea_dir_role_persona", {}, "Ассистент режиссёра · Персона"),
        personality: [activeDirectorPersona.personality, activeDirectorPersona.passport || activeDirectorPersona.prompt]
          .filter((v) => typeof v === "string" && v.trim())
          .join("\n"),
        avatar: activeDirectorPersona.avatar || activeDirectorPersona.avatarData || defaultDirectorProfile.avatarUrl || "/img/june.png"
      }
    : {
        seatKey: "default",
        isCustom: false,
        id: "default",
        name: defaultDirectorProfile.name || "June",
        title: $_("krea_dir_role_default", {}, "Ассистент режиссёра"),
        personality: defaultDirectorProfile.personality || "",
        avatar: defaultDirectorProfile.avatarUrl || "/img/june.png"
      };

  async function loadDefaultDirectorProfile() {
    let nextName = defaultDirectorProfile.name || "June";
    let nextTitle = defaultDirectorProfile.title || "";
    let nextPersonality = defaultDirectorProfile.personality || "";
    let nextAvatar = defaultDirectorProfile.avatarUrl || "/img/june.png";

    try {
      if (chatStore && typeof chatStore.getAssistantSettings === "function") {
        const s = await chatStore.getAssistantSettings();
        if (s && typeof s === "object") {
          if (s.assistant_name && String(s.assistant_name).trim()) nextName = String(s.assistant_name).trim();
          if (s.title && String(s.title).trim()) nextTitle = String(s.title).trim();
          const loreBits = [s.system_prompt, s.style].filter((x) => typeof x === "string" && x.trim());
          if (loreBits.length) nextPersonality = loreBits.join("\n");
          if (typeof s.assistant_avatar === "string" && s.assistant_avatar.trim()) {
            const rawAv = s.assistant_avatar.trim();
            if (rawAv.startsWith("data:image/")) {
              nextAvatar = rawAv;
            } else if (rawAv.length > 50 && /^[A-Za-z0-9+/=]+$/.test(rawAv.replace(/\s+/g, ""))) {
              nextAvatar = "data:image/jpeg;base64," + rawAv;
            }
          }
        }
      }
    } catch (_) {}

    try {
      const fetchFn = getKreaFetch();
      const res = await fetchFn("/assistant", { headers: buildAuthHeaders() });
      if (res && res.ok) {
        const data = await res.json();
        const info = data?.result || data || {};
        if (!nextName || nextName === "June") {
          if (info.assistant_name && String(info.assistant_name).trim()) {
            nextName = String(info.assistant_name).trim();
          }
        }
        if (!nextTitle && (info.title || info.assistant_title)) {
          nextTitle = String(info.title || info.assistant_title).trim();
        }
        if (!nextPersonality) {
          const loreBits = [info.system_prompt, info.style].filter((x) => typeof x === "string" && x.trim());
          if (loreBits.length) nextPersonality = loreBits.join("\n");
        }
      }
    } catch (_) {}

    if (!nextAvatar || nextAvatar === "/img/june.png") {
      try {
        const fetchFn = getKreaFetch();
        const resAv = await fetchFn("/assistant/avatar?size=160", { headers: buildAuthHeaders() });
        if (resAv && resAv.ok) {
          const blob = await resAv.blob();
          if (blob && blob.size > 0 && String(blob.type || "").startsWith("image/")) {
            if (defaultDirectorProfile.avatarUrl && defaultDirectorProfile.avatarUrl.startsWith("blob:")) {
              try { URL.revokeObjectURL(defaultDirectorProfile.avatarUrl); } catch (_) {}
            }
            nextAvatar = URL.createObjectURL(blob);
          }
        }
      } catch (_) {}
    }

    defaultDirectorProfile = {
      name: nextName || "June",
      title: nextTitle,
      personality: nextPersonality,
      avatarUrl: nextAvatar || "/img/june.png",
      loaded: true
    };
  }

  async function loadDirectorHistoryForSeat(seatKey) {
    const seq = ++directorHistoryLoadSeq;
    const cleanSeat = seatKey || "default";
    let loaded = [];
    try {
      if (chatStore && typeof chatStore.getDirectorHistory === "function") {
        loaded = await chatStore.getDirectorHistory(cleanSeat);
      } else if (typeof localStorage !== "undefined") {
        const raw = localStorage.getItem("omd_director_msgs_local:" + cleanSeat);
        if (raw) {
          const parsed = JSON.parse(raw);
          if (Array.isArray(parsed)) loaded = parsed;
        }
      }
      // One-time migration from legacy sessionStorage into persistent default seat
      if (cleanSeat === "default" && (!Array.isArray(loaded) || loaded.length === 0) && typeof sessionStorage !== "undefined") {
        const legacyRaw = sessionStorage.getItem("krea_director_msgs_v1");
        if (legacyRaw) {
          const legacyParsed = JSON.parse(legacyRaw);
          if (Array.isArray(legacyParsed) && legacyParsed.length > 0) {
            loaded = legacyParsed;
            await persistDirectorHistory("default", legacyParsed);
          }
          sessionStorage.removeItem("krea_director_msgs_v1");
        }
      }
    } catch (_) {}

    if (seq !== directorHistoryLoadSeq) return;
    directorMessages = Array.isArray(loaded) ? loaded : [];
    if (showDirectorPanel && directorMessages.length > 0) {
      scrollDirectorFeedToBottom();
    }
  }

  async function persistDirectorHistory(seatKey, msgs) {
    const cleanSeat = seatKey || "default";
    try {
      if (chatStore && typeof chatStore.saveDirectorHistory === "function") {
        await chatStore.saveDirectorHistory(cleanSeat, msgs);
      } else if (typeof localStorage !== "undefined") {
        localStorage.setItem("omd_director_msgs_local:" + cleanSeat, JSON.stringify((msgs || []).slice(-40)));
      }
    } catch (_) {}
  }

  async function clearCurrentDirectorChat() {
    const seatKey = activeDirector?.seatKey || "default";
    directorMessages = [];
    try {
      if (chatStore && typeof chatStore.clearDirectorHistory === "function") {
        await chatStore.clearDirectorHistory(seatKey);
      }
      if (typeof localStorage !== "undefined") {
        localStorage.removeItem("omd_director_msgs_local:" + seatKey);
      }
      if (typeof sessionStorage !== "undefined") {
        sessionStorage.removeItem("krea_director_msgs_v1");
      }
    } catch (_) {}
  }

  function selectDirectorSeat(nextSeatId) {
    const target = canSwitchDirectorPersona ? (nextSeatId || "default") : "default";
    directorSeatId = target;
    showDirectorSeatMenu = false;
    try {
      localStorage.setItem("krea_director_seat_v1", target);
    } catch (_) {}
  }

  $: {
    const nextHistKey = `${chatStore?.tokenHash || "local"}:${activeDirector?.seatKey || "default"}`;
    if (nextHistKey !== directorHistoryLoadedKey) {
      directorHistoryLoadedKey = nextHistKey;
      loadDirectorHistoryForSeat(activeDirector?.seatKey || "default");
    }
  }

  function trackComposerHeight(node) {
    const updateHeight = () => {
      const nextH = Math.ceil(node.getBoundingClientRect().height || node.offsetHeight || 0);
      if (nextH > 0 && nextH !== composerHeight) {
        const delta = nextH - composerHeight;
        const wasNearBottom = studioMainEl
          ? (studioMainEl.scrollHeight - studioMainEl.scrollTop - studioMainEl.clientHeight <= 80)
          : false;
        composerHeight = nextH;
        if (delta > 4 && wasNearBottom && studioMainEl) {
          requestAnimationFrame(() => {
            if (studioMainEl) studioMainEl.scrollTop += delta;
          });
        }
      }
    };
    updateHeight();
    let ro = null;
    if (typeof ResizeObserver !== "undefined") {
      ro = new ResizeObserver(updateHeight);
      ro.observe(node);
    }
    return {
      destroy() {
        if (ro) ro.disconnect();
      }
    };
  }

  // Storyboard & Multi-scene Series State
  let storyTitle = "";
  let storySlug = "";
  let storySetting = "";
  let storyIdea = "";
  let storySceneCount = 4;
  let storyScenes = [];
  let savedStoriesList = [];
  let savedSettingPresets = [];
  let isPlanningStory = false;
  let refiningSceneIdx = -1;
  let isShootingSeries = false;
  let stopSeriesRequested = false;
  let shootingSceneIdx = -1;
  let isSavingStory = false;
  let isExportingStory = false;
  let isSetupCollapsed = false;

  // Gallery Story Subfolder Filter & Timeline / Auto-Albums State
  let storyFolders = [];
  let storyFolderCovers = {};
  let storyFolderSensitive = {};
  let activeStorySubfolder = "";
  let hoveredVideoId = null;
  let playingVideoId = null;

  let kreaGalleryMode = typeof localStorage !== "undefined"
    ? localStorage.getItem("omd_krea_gallery_mode") || "timeline"
    : "timeline"; // 'timeline' | 'albums'
  let activeKreaAlbum = null;
  let kreaAlbumBackToken = "";
  let kreaStoryBackToken = "";
  let kreaLightboxBackToken = "";
  let kreaScrubberOpen = false;
  let activeKreaScrubberKey = "";

  function setKreaGalleryMode(nextMode) {
    kreaGalleryMode = nextMode;
    if (nextMode === "timeline" && activeKreaAlbum) {
      closeKreaAlbum();
    }
    kreaScrubberOpen = false;
    if (typeof localStorage !== "undefined") {
      localStorage.setItem("omd_krea_gallery_mode", nextMode);
    }
  }

  function openKreaAlbum(album) {
    const hadAlbum = Boolean(activeKreaAlbum);
    activeKreaAlbum = album;
    kreaScrubberOpen = false;
    if (!hadAlbum) {
      if (kreaAlbumBackToken) {
        dismissSubViewHistory(kreaAlbumBackToken, { popHistory: false });
      }
      kreaAlbumBackToken = pushSubViewHistory("krea-album", () => {
        kreaAlbumBackToken = "";
        activeKreaAlbum = null;
        kreaScrubberOpen = false;
      });
    }
    if (studioMainEl) {
      studioMainEl.scrollTo({ top: 0, behavior: "auto" });
    } else if (scrollContainerEl) {
      scrollContainerEl.scrollTo({ top: 0, behavior: "auto" });
    }
  }

  function closeKreaAlbum() {
    activeKreaAlbum = null;
    kreaScrubberOpen = false;
    if (kreaAlbumBackToken) {
      const tok = kreaAlbumBackToken;
      kreaAlbumBackToken = "";
      dismissSubViewHistory(tok, { popHistory: true });
    }
  }

  $: enrichedKreaMap = (() => {
    const map = new Map();
    for (const it of items || []) {
      if (!it) continue;
      const takenMs = getItemTimestamp(it);
      const parsedDesc = parseReadmeSidecarText(it.description || "");
      const enriched = enrichCreationAttributes({
        filename: it.name,
        path: it.path,
        title: it.title || parsedDesc.title || "",
        description: parsedDesc.description || it.description || "",
        prompt: it.prompt || parsedDesc.prompt || "",
        modelHint: it.model || parsedDesc.model || "",
        rawText: it.description || "",
        personaHint: it.persona || "",
        storyFolder: activeStorySubfolder || "",
        isVideo: Boolean(it.isVideo),
        explicitTags: parsedDesc.explicitTags,
        knownPersonas: personas || [],
      });
      map.set(it.id, {
        ...enriched,
        takenMs,
      });
    }
    return map;
  })();

  $: kreaAutoAlbums = (() => {
    const pickCover = (arr) =>
      arr.find((x) => effectiveContentMode === "fun" || (!x.sensitive && !(x.hasSidecarReadme && !x.readmeLoaded))) ||
      arr.find((x) => effectiveContentMode === "fun" || !x.sensitive) ||
      arr[0] ||
      null;

    // 1. Personas
    const pBuckets = new Map();
    for (const p of personas || []) {
      if (p && p.name) {
        const k = p.name.trim().toLowerCase();
        pBuckets.set(k, {
          key: k,
          title: p.name.trim(),
          avatarUrl: p.avatar || "",
          items: [],
        });
      }
    }
    for (const it of items || []) {
      const meta = enrichedKreaMap.get(it.id);
      if (!meta) continue;
      for (const pName of meta.personas) {
        const k = pName.toLowerCase();
        if (!pBuckets.has(k)) {
          pBuckets.set(k, { key: k, title: pName, avatarUrl: "", items: [] });
        }
        pBuckets.get(k).items.push(it);
      }
    }
    const personaAlbums = Array.from(pBuckets.values())
      .filter((b) => b.items.length > 0)
      .sort((a, b) => b.items.length - a.items.length || a.title.localeCompare(b.title))
      .map((b) => ({
        kind: "persona",
        id: `persona:${b.key}`,
        title: b.title,
        avatarUrl: b.avatarUrl,
        count: b.items.length,
        coverItem: pickCover(b.items),
        itemIds: new Set(b.items.map((x) => x.id)),
      }));

    // 2. Story Subfolders
    const storyAlbums = (storyFolders || []).map((sf) => ({
      kind: "story_folder",
      id: `story:${sf}`,
      slug: sf,
      title: sf.replace(/_/g, " "),
      coverUrl: storyFolderCovers[sf] || "",
      sensitive: Boolean(storyFolderSensitive[sf]),
    }));

    // 3. Models & Formats
    const mBuckets = new Map();
    for (const it of items || []) {
      const meta = enrichedKreaMap.get(it.id);
      if (!meta || !meta.modelKey) continue;
      if (!mBuckets.has(meta.modelKey)) {
        mBuckets.set(meta.modelKey, {
          key: meta.modelKey,
          title: meta.modelLabel || meta.modelKey,
          items: [],
        });
      }
      mBuckets.get(meta.modelKey).items.push(it);
    }
    const modelAlbums = Array.from(mBuckets.values())
      .filter((b) => b.items.length > 0)
      .sort((a, b) => b.items.length - a.items.length)
      .map((b) => ({
        kind: "model",
        id: `model:${b.key}`,
        title: b.title,
        count: b.items.length,
        coverItem: pickCover(b.items),
        itemIds: new Set(b.items.map((x) => x.id)),
      }));

    // 4. Themes, Styles & #Tags
    const tBuckets = new Map();
    for (const it of items || []) {
      const meta = enrichedKreaMap.get(it.id);
      if (!meta) continue;
      for (const t of meta.semanticTags) {
        if (!tBuckets.has(t)) tBuckets.set(t, []);
        tBuckets.get(t).push(it);
      }
    }
    const minTagCnt = (items || []).length >= 10 ? 2 : 1;
    const tagAlbums = Array.from(tBuckets.entries())
      .filter(([, arr]) => arr.length >= minTagCnt)
      .sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]))
      .slice(0, 24)
      .map(([tag, arr]) => ({
        kind: "tag",
        id: `tag:${tag}`,
        title: `#${tag}`,
        count: arr.length,
        coverItem: pickCover(arr),
        itemIds: new Set(arr.map((x) => x.id)),
      }));

    return {
      personas: personaAlbums,
      stories: storyAlbums,
      models: modelAlbums,
      tags: tagAlbums,
      totalCount: personaAlbums.length + storyAlbums.length + modelAlbums.length + tagAlbums.length,
    };
  })();

  $: if (kreaGalleryMode === "albums" && !activeKreaAlbum && !activeStorySubfolder) {
    const coverList = [
      ...(kreaAutoAlbums.personas || []),
      ...(kreaAutoAlbums.models || []),
      ...(kreaAutoAlbums.tags || []),
    ];
    for (const alb of coverList) {
      const ci = alb?.coverItem;
      if (ci && ci.hasSidecarReadme && !ci.readmeLoaded) {
        enqueueLazyReadme(ci);
      }
    }
  }

  $: filteredKreaItems = (() => {
    const base = activeKreaAlbum && activeKreaAlbum.itemIds
      ? (items || []).filter((it) => activeKreaAlbum.itemIds.has(it.id))
      : (items || []);
    return base.map((it) => {
      const meta = enrichedKreaMap.get(it.id);
      return meta && it.takenMs !== meta.takenMs ? Object.assign(it, { takenMs: meta.takenMs }) : it;
    });
  })();

  let kreaVisibleLimit = 36;
  let _lastKreaFilterSig = "";
  $: {
    const sig = `${activeKreaAlbum?.id || ""}|${activeStorySubfolder || ""}|${sortOrder}`;
    if (sig !== _lastKreaFilterSig) {
      _lastKreaFilterSig = sig;
      kreaVisibleLimit = 36;
    }
  }

  $: visibleKreaItems = filteredKreaItems.slice(0, kreaVisibleLimit);

  $: kreaTimelineGroups = buildTimelineDayGroups(visibleKreaItems, {
    localeStr: $locale || undefined,
    undatedLabel: $_("media_undated", {}, "Undated"),
  });

  $: kreaDisplayGroups = (() => {
    if (!isGenerating) return kreaTimelineGroups;
    const now = new Date();
    const y = now.getFullYear();
    const mo = String(now.getMonth() + 1).padStart(2, "0");
    const d = String(now.getDate()).padStart(2, "0");
    const todayKey = `${y}-${mo}-${d}`;
    const todayMonthKey = `${y}-${mo}`;
    const loc = $locale || undefined;
    const todayLabel = now.toLocaleDateString(loc, {
      day: "numeric",
      month: "long",
      year: "numeric",
      weekday: "short",
    });
    const todayMonthShort = now.toLocaleDateString(loc, { month: "short", year: "2-digit" });

    if (kreaTimelineGroups.length > 0) {
      const targetIdx = (activeStorySubfolder || activeKreaAlbum)
        ? 0
        : kreaTimelineGroups.findIndex((g) => g.dayKey === todayKey);
      if (targetIdx >= 0) {
        return kreaTimelineGroups.map((g, idx) =>
          idx === targetIdx ? { ...g, hasPlaceholder: true } : g
        );
      }
    }

    return [
      {
        dayKey: todayKey,
        monthKey: todayMonthKey,
        monthShort: todayMonthShort,
        dayLabel: todayLabel,
        placesCount: new Map(),
        topPlace: "",
        items: [],
        hasPlaceholder: true,
      },
      ...kreaTimelineGroups,
    ];
  })();

  function kreaLoadMoreSentinel(node) {
    if (typeof IntersectionObserver === "undefined") return {};
    const io = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting && kreaVisibleLimit < filteredKreaItems.length) {
          kreaVisibleLimit = Math.min(filteredKreaItems.length, kreaVisibleLimit + 36);
        }
      }
    }, { rootMargin: "300px 0px" });
    io.observe(node);
    return {
      destroy() {
        try { io.disconnect(); } catch (_) {}
      }
    };
  }

  $: kreaMonthScrubber = buildMonthScrubberMarkers(filteredKreaItems, $locale || undefined);
  let kreaStreamWidth = 0;
  $: kreaGridCols = isMobile ? 1 : Math.max(1, Math.floor(((kreaStreamWidth || 1200) + 16) / (240 + 16)));
  $: kreaShowTimelineScrubber =
    activeTab === "gallery" &&
    (kreaGalleryMode === "timeline" || Boolean(activeKreaAlbum) || Boolean(activeStorySubfolder)) &&
    !(isLoadingFiles && items.length === 0 && !isGenerating) &&
    (items.length > 0 || isGenerating) &&
    kreaMonthScrubber.length >= 2;

  async function jumpToKreaMonth(sc) {
    if (!sc) return;
    activeKreaScrubberKey = sc.key;
    kreaScrubberOpen = false;
    // If target month is beyond current paginated window, expand window to include it
    const idx = filteredKreaItems.findIndex((it) => {
      const d = new Date(it.takenMs || it.mtimeMs || it.mtime || 0);
      const k = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
      return k === sc.key;
    });
    if (idx >= 0 && idx + 36 > kreaVisibleLimit) {
      kreaVisibleLimit = Math.min(filteredKreaItems.length, idx + 36);
      await tick();
    }
    const scroller = studioMainEl || scrollContainerEl;
    if (scroller) {
      const targetEl = scroller.querySelector(`[data-krea-month="${sc.key}"]`);
      if (targetEl) {
        targetEl.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    }
  }

  let studioCanScrollUp = false;
  let studioCanScrollDown = false;
  let copiedFilenameId = null;

  async function copyCardFilename(item) {
    const fname = String(item?.name || "").trim();
    if (!fname) return;
    try {
      await navigator.clipboard.writeText(fname);
      copiedFilenameId = item.id || fname;
      setTimeout(() => {
        if (copiedFilenameId === (item.id || fname)) copiedFilenameId = null;
      }, 1500);
    } catch (_) {}
  }

  function updateStudioScrollNav() {
    const scroller = studioMainEl || scrollContainerEl;
    if (!scroller) {
      studioCanScrollUp = false;
      studioCanScrollDown = false;
      return;
    }
    const scrollable = Math.max(0, scroller.scrollHeight - scroller.clientHeight);
    const hasMoreLazy = activeTab === "gallery" && filteredKreaItems.length > kreaVisibleLimit;
    studioCanScrollUp = scroller.scrollTop > 180;
    studioCanScrollDown = (scrollable > 220 && (scrollable - scroller.scrollTop) > 180) || hasMoreLazy;
  }

  function scrollStudioToTop() {
    const scroller = studioMainEl || scrollContainerEl;
    if (!scroller) return;
    scroller.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function scrollStudioToBottom() {
    if (activeTab === "gallery" && filteredKreaItems.length > kreaVisibleLimit) {
      kreaVisibleLimit = filteredKreaItems.length;
      await tick();
    }
    const scroller = studioMainEl || scrollContainerEl;
    if (!scroller) return;
    scroller.scrollTo({ top: scroller.scrollHeight, behavior: "smooth" });
  }

  $: {
    void activeTab;
    void items.length;
    void filteredKreaItems.length;
    void kreaVisibleLimit;
    void activeStorySubfolder;
    void composerHeight;
    if (typeof window !== "undefined") {
      tick().then(() => updateStudioScrollNav());
    }
  }

  function handleKreaGalleryScroll() {
    updateStudioScrollNav();
    const scroller = studioMainEl || scrollContainerEl;
    if (!scroller || kreaMonthScrubber.length < 2) return;
    const anchors = scroller.querySelectorAll("[data-krea-month]");
    const topRef = scroller.getBoundingClientRect().top;
    let cur = kreaMonthScrubber[0]?.key || "";
    for (const el of anchors) {
      if (el.getBoundingClientRect().top - topRef <= 120) {
        cur = el.getAttribute("data-krea-month") || cur;
      } else {
        break;
      }
    }
    activeKreaScrubberKey = cur;
  }

  function getKreaFetch() {
    return (httpDrive && typeof httpDrive.fetch === "function")
      ? (p, opts) => httpDrive.fetch(p, opts)
      : (p, opts) => fetch(p, opts);
  }

  function buildAuthHeaders() {
    const h = {
      "Content-Type": "application/json",
      "X-Client": "svar"
    };
    const activeToken = omdKey || (typeof window !== "undefined" && (window.__omdKey || window.identity?.token)) || "";
    if (activeToken) {
      h["Token"] = activeToken;
      h["X-OMD-Token"] = activeToken;
    }
    const effectiveDid = (httpDrive && httpDrive.didPub) || (typeof window !== "undefined" && (window.identity?.mainPub || window.identity?.pair?.pub)) || "";
    if (effectiveDid) {
      h["X-OMD-Caller-DID"] = effectiveDid;
    }
    if (httpDrive && httpDrive.isPrivateMode !== undefined) {
      h["X-OMD-Private-Mode"] = httpDrive.isPrivateMode ? "1" : "0";
    } else {
      h["X-OMD-Private-Mode"] = "1";
    }
    const acqHeader = getAcquisitionHeaderValue();
    if (acqHeader) {
      h["X-OMD-Acquisition"] = acqHeader;
    }
    Object.assign(h, aiOnmychatHeaders($aiNodeStore));
    return h;
  }

  const KREA_SLIDERS_KEY = "krea_studio_sliders_v1";

  function getLocalSliders() {
    try {
      let raw = null;
      if (typeof localStorage !== "undefined") {
        raw = localStorage.getItem(KREA_SLIDERS_KEY);
      }
      if (!raw && typeof sessionStorage !== "undefined") {
        raw = sessionStorage.getItem(KREA_SLIDERS_KEY);
      }
      if (raw) {
        const parsed = JSON.parse(raw);
        console.log("[KreaStudio] Restored sliders from storage:", parsed);
        return parsed;
      }
    } catch (err) {
      console.warn("[KreaStudio] Failed to read sliders from storage:", err);
    }
    return null;
  }

  function saveLocalSliders(s) {
    if (!s) return;
    try {
      const activeStyles = Array.isArray(s.styles) ? s.styles.filter((x) => x && x !== "none") : [];
      const primaryStyle = activeStyles.length > 0 ? activeStyles[0] : "none";
      const activeArchetypes = Array.isArray(s.archetypes) ? s.archetypes.filter(Boolean) : [];
      const primaryArchetype = activeArchetypes.length > 0 ? activeArchetypes[0] : null;

      const cleanedStyleWeights = {};
      for (const stId of activeStyles) {
        if (s.style_weights?.[stId] !== undefined) {
          cleanedStyleWeights[stId] = s.style_weights[stId];
        }
      }
      const cleanedArchetypeWeights = {};
      for (const aId of activeArchetypes) {
        if (s.archetype_weights?.[aId] !== undefined) {
          cleanedArchetypeWeights[aId] = s.archetype_weights[aId];
        }
      }

      const payload = {
        base_model: s.base_model || "anima",
        detail: typeof s.detail === "number" ? s.detail : 0.5,
        styles: activeStyles,
        style_weights: cleanedStyleWeights,
        style: primaryStyle,
        style_strength: typeof s.style_strength === "number" ? s.style_strength : 0.8,
        archetypes: activeArchetypes,
        archetype_weights: cleanedArchetypeWeights,
        archetype: primaryArchetype,
        archetype_strength: typeof s.archetype_strength === "number" ? s.archetype_strength : 0.4,
        isolate_characters: s.isolate_characters !== false,
        aspect: s.aspect || "864x1152",
        ipadapter_weight: typeof s.ipadapter_weight === "number" ? s.ipadapter_weight : 0.65,
        face_restore_visibility: typeof s.face_restore_visibility === "number" ? s.face_restore_visibility : 0.30,
        inpaint_denoise: typeof s.inpaint_denoise === "number" ? s.inpaint_denoise : 0.94,
        steps: typeof s.steps === "number" ? s.steps : (isSdxlModel(s.base_model) ? 6 : (s.base_model === "anima" ? 25 : 12)),
        cfg: typeof s.cfg === "number" ? s.cfg : (isSdxlModel(s.base_model) ? 1.0 : (s.base_model === "realism" ? 1.5 : (s.base_model === "semi_realism" ? 2.0 : 3.0)))
      };
      const jsonStr = JSON.stringify(payload);

      let saved = false;
      if (typeof localStorage !== "undefined") {
        try {
          localStorage.removeItem(KREA_SLIDERS_KEY);
          localStorage.setItem(KREA_SLIDERS_KEY, jsonStr);
          saved = true;
        } catch (lsErr) {
          console.warn("[KreaStudio] localStorage.setItem failed (quota exceeded?), falling back to sessionStorage:", lsErr);
        }
      }

      if (typeof sessionStorage !== "undefined") {
        try {
          sessionStorage.setItem(KREA_SLIDERS_KEY, jsonStr);
          saved = true;
        } catch (_) {}
      }

      if (saved) {
        console.log("[KreaStudio] Saved sliders to storage:", payload);
      }
    } catch (err) {
      console.warn("[KreaStudio] Failed to save sliders to storage:", err);
    }
  }

  function closeStyleDropdown() {
    showStyleDropdown = false;
    sliders.styles = Array.isArray(sliders.styles) ? sliders.styles.filter((x) => x && x !== "none") : [];
    sliders.style = sliders.styles[0] || "none";
    if (sliders.styles.length > 0 && sliders.style_weights?.[sliders.style]) {
      sliders.style_strength = sliders.style_weights[sliders.style];
    }
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function closeArchetypeDropdown() {
    showArchetypeDropdown = false;
    sliders.archetypes = Array.isArray(sliders.archetypes) ? sliders.archetypes.filter(Boolean) : [];
    sliders.archetype = sliders.archetypes[0] || null;
    if (sliders.archetypes.length > 0 && sliders.archetype_weights?.[sliders.archetype]) {
      sliders.archetype_strength = sliders.archetype_weights[sliders.archetype];
    }
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  const SDXL_BASE_MODELS = ["sdxl_realistic", "sdxl_perfect", "sdxl_fantasy", "sdxl_tooned"];
  const TURBO_BASE_MODELS = ["turbo_zit", "turbo_zit_real", "turbo_anima", "zit", "z_image"];
  const VIDEO_BASE_MODELS = ["minimax_h3", "video", "h3"];
  const videoExtRegex = /\.(mp4|webm|mov)$/i;

  function isSdxlModel(m) {
    const v = String(m || "").trim().toLowerCase();
    return v === "sdxl" || SDXL_BASE_MODELS.includes(v);
  }

  function isH3ImageModel(m) {
    const v = String(m || "").trim().toLowerCase();
    return v === "turbo_h3" || v === "h3_image";
  }

  function isTurboModel(m) {
    const v = String(m || "").trim().toLowerCase();
    return TURBO_BASE_MODELS.includes(v);
  }

  function normalizeTurboModel(m) {
    const v = String(m || "").trim().toLowerCase();
    if (v === "turbo_anima") return "turbo_anima";
    if (v === "turbo_zit_real") return "turbo_zit_real";
    return "turbo_zit";
  }

  $: isTurboH3 = studioEngineMode === "dit" && isH3ImageModel(sliders.base_model);
  $: maxAttachedRefs = isTurboH3 ? 4 : (studioEngineMode === "turbo" ? 1 : 2);

  function isVideoModel(m) {
    const v = String(m || "").trim().toLowerCase();
    return VIDEO_BASE_MODELS.includes(v);
  }

  function normalizeSdxlModel(m) {
    const v = String(m || "").trim().toLowerCase();
    if (SDXL_BASE_MODELS.includes(v)) return v;
    return "sdxl_realistic";
  }

  function isStyleCompatibleWithCat(s, cat) {
    if (!s) return false;
    if (s.id === "none") return true;
    if (cat === "sdxl") {
      return Array.isArray(s.models) && s.models.includes("sdxl");
    }
    return !s.models || s.models.includes("all") || s.models.includes(cat);
  }

  const initialSavedSliders = getLocalSliders();
  const rawSavedStyles = (initialSavedSliders && Array.isArray(initialSavedSliders.styles))
    ? initialSavedSliders.styles.filter((x) => x && x !== "none")
    : ((initialSavedSliders && initialSavedSliders.style && initialSavedSliders.style !== "none") ? [initialSavedSliders.style] : []);
  // Migrate legacy sdxl_* checkpoint IDs out of styles into base_model if present
  const legacyCkptFromStyles = rawSavedStyles.find((id) => SDXL_BASE_MODELS.includes(id));
  const initStyles = rawSavedStyles.filter((id) => !SDXL_BASE_MODELS.includes(id));
  const initPrimaryStyle = initStyles.length > 0 ? initStyles[0] : "none";

  const initArchetypes = (initialSavedSliders && Array.isArray(initialSavedSliders.archetypes))
    ? initialSavedSliders.archetypes.filter(Boolean)
    : ((initialSavedSliders && initialSavedSliders.archetype) ? [initialSavedSliders.archetype] : []);
  const initPrimaryArchetype = initArchetypes.length > 0 ? initArchetypes[0] : null;

  const rawSavedBaseModel = (initialSavedSliders && initialSavedSliders.base_model) || "";
  const initialHasStudioFlag = Boolean(
    isPrivateMode || (typeof window !== "undefined" && window.__omdProfile && window.__omdProfile.studio)
  );
  const initBaseModel = isTurboModel(rawSavedBaseModel)
    ? normalizeTurboModel(rawSavedBaseModel)
    : ((!kreaSupported || !initialHasStudioFlag)
        ? normalizeSdxlModel(legacyCkptFromStyles || rawSavedBaseModel)
        : (isSdxlModel(rawSavedBaseModel)
            ? normalizeSdxlModel(legacyCkptFromStyles || rawSavedBaseModel)
            : (isH3ImageModel(rawSavedBaseModel)
                ? "turbo_h3"
                : (rawSavedBaseModel || "realism"))));

  let lastSdxlModel = isSdxlModel(initBaseModel)
    ? normalizeSdxlModel(initBaseModel)
    : (legacyCkptFromStyles || "sdxl_realistic");
  let lastTurboModel = isTurboModel(initBaseModel) ? normalizeTurboModel(initBaseModel) : "turbo_zit";
  let lastDitModel = (!isSdxlModel(initBaseModel) && !isTurboModel(initBaseModel) && !isVideoModel(initBaseModel)) ? initBaseModel : "realism";

  let videoQuality = (initialSavedSliders && initialSavedSliders.video_quality === "fast") ? "fast" : "hd";
  const VALID_VIDEO_DURATIONS = [5, 8, 10, 15];
  let videoDuration = (initialSavedSliders && VALID_VIDEO_DURATIONS.includes(Number(initialSavedSliders.video_duration)))
    ? Number(initialSavedSliders.video_duration)
    : 5;
  let videoRefMode = (initialSavedSliders && (initialSavedSliders.video_ref_mode === "subject" || initialSavedSliders.video_ref_mode === "keyframe"))
    ? initialSavedSliders.video_ref_mode
    : "keyframe";
  let extendingVideoItem = null;
  const ASPECT_RATIO_TO_PX = {
    "9:16": "768x1344",
    "3:4": "864x1152",
    "1:1": "1024x1024",
    "4:3": "1152x864",
    "16:9": "1344x768",
    "896x1152": "864x1152",
    "1152x896": "1152x864",
  };
  const normalizeSavedAspect = (a) => {
    const raw = String(a || "").trim();
    if (ASPECT_RATIO_TO_PX[raw]) return ASPECT_RATIO_TO_PX[raw];
    const m = raw.match(/^(\d{3,4})x(\d{3,4})$/i);
    if (m && Number(m[1]) >= 256 && Number(m[2]) >= 256) return `${m[1]}x${m[2]}`;
    return "864x1152";
  };
  let videoAspect = normalizeSavedAspect(initialSavedSliders && initialSavedSliders.video_aspect);

  const initRawSteps = (initialSavedSliders && typeof initialSavedSliders.steps === "number") ? initialSavedSliders.steps : null;
  const initRawCfg = (initialSavedSliders && typeof initialSavedSliders.cfg === "number") ? initialSavedSliders.cfg : null;

  // Sliders state (restored from localStorage if available, with reGen-native steps/cfg normalized in SDXL mode)
  let sliders = {
    base_model: initBaseModel,
    detail: (initialSavedSliders && typeof initialSavedSliders.detail === "number") ? initialSavedSliders.detail : 0.5,
    negative_prompt: (initialSavedSliders && typeof initialSavedSliders.negative_prompt === "string") ? initialSavedSliders.negative_prompt : "",
    horde_native: true,
    styles: initStyles,
    style_weights: (initialSavedSliders && typeof initialSavedSliders.style_weights === "object" && initialSavedSliders.style_weights) ? initialSavedSliders.style_weights : {},
    style: initPrimaryStyle,
    style_strength: (initialSavedSliders && typeof initialSavedSliders.style_strength === "number") ? initialSavedSliders.style_strength : 0.8,
    archetypes: initArchetypes,
    archetype_weights: (initialSavedSliders && typeof initialSavedSliders.archetype_weights === "object" && initialSavedSliders.archetype_weights) ? initialSavedSliders.archetype_weights : {},
    archetype: initPrimaryArchetype,
    archetype_strength: (initialSavedSliders && typeof initialSavedSliders.archetype_strength === "number") ? initialSavedSliders.archetype_strength : 0.9,
    isolate_characters: (initialSavedSliders && typeof initialSavedSliders.isolate_characters === "boolean") ? initialSavedSliders.isolate_characters : true,
    aspect: normalizeSavedAspect(initialSavedSliders && initialSavedSliders.aspect),
    ipadapter_weight: (initialSavedSliders && typeof initialSavedSliders.ipadapter_weight === "number") ? initialSavedSliders.ipadapter_weight : 0.65,
    face_restore_visibility: (initialSavedSliders && typeof initialSavedSliders.face_restore_visibility === "number") ? initialSavedSliders.face_restore_visibility : 0.30,
    inpaint_denoise: (initialSavedSliders && typeof initialSavedSliders.inpaint_denoise === "number") ? initialSavedSliders.inpaint_denoise : 0.94,
    turbo_denoise: (initialSavedSliders && typeof initialSavedSliders.turbo_denoise === "number") ? initialSavedSliders.turbo_denoise : 0.65,
    video_quality: videoQuality,
    video_duration: videoDuration,
    video_aspect: videoAspect,
    steps: isVideoModel(initBaseModel)
      ? (videoQuality === "fast" ? 4 : 8)
      : (isTurboModel(initBaseModel)
          ? ((initRawSteps !== null && initRawSteps >= 4 && initRawSteps <= 20) ? initRawSteps : 8)
          : (isSdxlModel(initBaseModel)
              ? ((initRawSteps !== null && initRawSteps >= 4 && initRawSteps <= 45) ? initRawSteps : 24)
              : (isH3ImageModel(initBaseModel)
                  ? ((initRawSteps !== null && initRawSteps >= 4 && initRawSteps <= 20) ? initRawSteps : 6)
                  : (initRawSteps !== null ? initRawSteps : (initBaseModel === "anima" ? 25 : 12))))),
    cfg: isVideoModel(initBaseModel)
      ? 1.0
      : (isTurboModel(initBaseModel)
          ? ((initRawCfg !== null && initRawCfg >= 1.0 && initRawCfg <= 4.0) ? initRawCfg : 1.0)
          : (isSdxlModel(initBaseModel)
              ? ((initRawCfg !== null && initRawCfg >= 1.0 && initRawCfg <= 9.0) ? initRawCfg : 4.5)
              : (isH3ImageModel(initBaseModel)
                  ? 1.0
                  : (initRawCfg !== null ? initRawCfg : (initBaseModel === "realism" ? 1.5 : (initBaseModel === "semi_realism" ? 2.0 : 3.0))))))
  };

  $: studioEngineMode = isVideoModel(sliders.base_model)
    ? "video"
    : (isTurboModel(sliders.base_model)
        ? "turbo"
        : (isSdxlModel(sliders.base_model) ? "sdxl" : "dit"));

  let userPickedEngineMode = false;

  function switchEngineMode(mode) {
    userPickedEngineMode = true;
    if (mode === "sdxl") {
      setBaseModel(lastSdxlModel || "sdxl_realistic");
    } else if (mode === "turbo") {
      setBaseModel(lastTurboModel || "turbo_zit");
    } else if (mode === "video") {
      setBaseModel("minimax_h3");
    } else {
      setBaseModel(lastDitModel || "realism");
    }
  }

  function cycleEngineMode() {
    const modes = [];
    if (sdxlSupported !== false) modes.push("sdxl");
    if (canShowTurboTab) modes.push("turbo");
    if (canShowStudioTab) modes.push("dit");
    if (canShowVideoTab) modes.push("video");
    if (modes.length <= 1) return;
    const idx = modes.indexOf(studioEngineMode);
    const next = modes[(idx + 1) % modes.length];
    switchEngineMode(next);
  }

  async function refreshCreationsWithReconnect() {
    try {
      const resDev = resolveDevice();
      const drv = resDev?.drive || deviceDrive;
      if (drv && !resDev?.local) {
        if (typeof drv.probeAndReconnect === "function") {
          await drv.probeAndReconnect(3000).catch(() => {});
        } else if (!drv.isConnected && typeof drv.reconnect === "function") {
          await drv.reconnect().catch(() => {});
        }
      }
    } catch (_) {}
    loadPersonas();
    loadCreations();
  }

  function setVideoQuality(q) {
    videoQuality = q === "fast" ? "fast" : "hd";
    sliders.video_quality = videoQuality;
    if (isVideoModel(sliders.base_model)) {
      sliders.steps = videoQuality === "fast" ? 4 : 8;
    }
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function setVideoDuration(sec) {
    const n = Number(sec);
    videoDuration = VALID_VIDEO_DURATIONS.includes(n) ? n : 5;
    sliders.video_duration = videoDuration;
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function setVideoRefMode(mode) {
    videoRefMode = mode === "subject" ? "subject" : (mode === "swap" ? "swap" : "keyframe");
    sliders.video_ref_mode = videoRefMode;
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function setVideoAspect(asp) {
    videoAspect = asp;
    sliders.video_aspect = asp;
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function setBaseModel(rawModel, force = false) {
    const model = rawModel === "sdxl"
      ? (lastSdxlModel || "sdxl_realistic")
      : (isTurboModel(rawModel)
          ? normalizeTurboModel(rawModel)
          : (isH3ImageModel(rawModel) ? "turbo_h3" : rawModel));
    const requiresCloud = !isSdxlModel(model) && !isTurboModel(model);
    const cloudPermitted = isVideoModel(model) ? canShowVideoTab : canShowStudioTab;
    if (isTurboModel(model) && !force && statusLoadedOnce && !canShowTurboTab) {
      generationError = "";
      sliders.base_model = lastSdxlModel || "sdxl_realistic";
      sliders.cfg = 4.5;
      sliders.steps = 24;
      sliders = { ...sliders };
      saveLocalSliders(sliders);
      return;
    }
    if (requiresCloud && !force && (!effectiveKreaSupported || (statusLoadedOnce && !cloudPermitted))) {
      generationError = "";
      if (!isSdxlModel(sliders.base_model)) {
        sliders.base_model = lastSdxlModel || "sdxl_realistic";
        sliders.cfg = 4.5;
        sliders.steps = 24;
        sliders = { ...sliders };
        saveLocalSliders(sliders);
      }
      return;
    }
    if (isSdxlModel(model)) {
      lastSdxlModel = normalizeSdxlModel(model);
    } else if (isTurboModel(model)) {
      lastTurboModel = normalizeTurboModel(model);
    } else if (!isVideoModel(model)) {
      lastDitModel = model;
    }
    if (sliders.base_model === model) {
      if (isSdxlModel(model)) {
        generationError = "";
        if (sliders.steps < 4 || sliders.steps > 45 || sliders.cfg < 1.0 || sliders.cfg > 9.0) {
          sliders.steps = 24;
          sliders.cfg = 4.5;
          sliders = { ...sliders };
          saveLocalSliders(sliders);
        }
      } else if (isTurboModel(model)) {
        generationError = "";
        if (sliders.steps < 4 || sliders.steps > 20 || sliders.cfg < 1.0 || sliders.cfg > 4.0) {
          sliders.steps = 8;
          sliders.cfg = 1.0;
          sliders = { ...sliders };
          saveLocalSliders(sliders);
        }
      } else if (isVideoModel(model)) {
        generationError = "";
        sliders.steps = videoQuality === "fast" ? 4 : 8;
        sliders.cfg = 1.0;
        sliders = { ...sliders };
        saveLocalSliders(sliders);
      }
      return;
    }
    sliders.base_model = model;
    if (isSdxlModel(model)) {
      sliders.cfg = 4.5;
      sliders.steps = 24;
      generationError = "";
    } else if (isTurboModel(model)) {
      sliders.cfg = 1.0;
      sliders.steps = 8;
      generationError = "";
    } else if (isH3ImageModel(model)) {
      sliders.cfg = 1.0;
      sliders.steps = 6;
      generationError = "";
    } else if (isVideoModel(model)) {
      sliders.cfg = 1.0;
      sliders.steps = videoQuality === "fast" ? 4 : 8;
      generationError = "";
    } else if (model === "realism") {
      sliders.cfg = kreaBackendMode === "local" ? 1.0 : 1.5;
      sliders.steps = kreaBackendMode === "local" ? 8 : 12;
    } else if (model === "semi_realism") {
      sliders.cfg = 2.0;
      sliders.steps = 12;
    } else if (model === "sick_ollie") {
      sliders.cfg = 1.0;
      sliders.steps = 8;
    } else {
      sliders.cfg = kreaBackendMode === "local" ? 1.0 : 3.0;
      sliders.steps = kreaBackendMode === "local" ? 8 : 25;
    }
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function setAspect(aspect) {
    sliders.aspect = normalizeSavedAspect(aspect);
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  $: if (typeof localStorage !== "undefined" && sliders) {
    saveLocalSliders(sliders);
  }

  let showSlidersPanel = typeof window !== "undefined" ? window.innerWidth >= 768 : true;
  let showPromptTokensPreview = false;
  let showStyleDropdown = false;
  let showArchetypeDropdown = false;
  let showAdvancedSettings = false;

  function closeAdvancedSettings() {
    showAdvancedSettings = false;
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function resetAdvancedToModelDefaults() {
    if (isSdxlModel(sliders.base_model)) {
      sliders.cfg = 1.45;
      sliders.steps = 7;
    } else if (sliders.base_model === "realism") {
      sliders.cfg = kreaBackendMode === "local" ? 1.0 : 1.5;
      sliders.steps = kreaBackendMode === "local" ? 8 : 12;
    } else if (sliders.base_model === "semi_realism") {
      sliders.cfg = 2.0;
      sliders.steps = 12;
    } else if (sliders.base_model === "sick_ollie") {
      sliders.cfg = 1.0;
      sliders.steps = 8;
    } else if (isH3ImageModel(sliders.base_model)) {
      sliders.cfg = 1.0;
      sliders.steps = 6;
    } else {
      sliders.cfg = kreaBackendMode === "local" ? 1.0 : 3.0;
      sliders.steps = kreaBackendMode === "local" ? 8 : 25;
    }
    sliders.detail = 0.5;
    sliders.negative_prompt = "";
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  // 1. Art Styles & Archetypes from unified registry + CivitAI SDXL catalog
  const CUSTOM_CIVITAI_STORAGE_KEY = "direct_custom_civitai_loras_v1";
  function loadSavedCustomCivitaiLoras() {
    if (typeof localStorage === "undefined") return [];
    try {
      const raw = localStorage.getItem(CUSTOM_CIVITAI_STORAGE_KEY);
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.filter((x) => x && x.id && x.civitai_version_id) : [];
    } catch (_) {
      return [];
    }
  }
  function persistCustomCivitaiLoras(list) {
    if (typeof localStorage === "undefined") return;
    try {
      localStorage.setItem(CUSTOM_CIVITAI_STORAGE_KEY, JSON.stringify(list || []));
    } catch (_) {}
  }

  let customCivitaiLoras = loadSavedCustomCivitaiLoras();

  // CivitAI LoRA Browser Modal State ("character" | "style")
  let showCivitaiLoraModal = false;
  let civitaiModalMode = "character"; // "character" | "style"
  let civitaiModalContext = "toolbar"; // "toolbar" | "factory" | "persona_form"
  let civitaiModalEcosystem = "sdxl"; // "sdxl" | "krea2" | "anima"
  let civitaiSearchQuery = "";
  let civitaiSearchSort = "Most Downloaded";
  let showCivitaiSortMenu = false;
  let civitaiSearchResults = [];
  let isSearchingCivitaiLoras = false;
  let civitaiSearchError = "";
  let civitaiSearchSeq = 0;

  $: civitaiModalEcoLabel = civitaiModalEcosystem === "anima"
    ? "Anima"
    : (civitaiModalEcosystem === "zit"
        ? "Z-Image Turbo"
        : (civitaiModalEcosystem === "krea2" ? "Krea 2" : "SDXL"));

  async function searchCivitaiCatalog() {
    const seq = ++civitaiSearchSeq;
    isSearchingCivitaiLoras = true;
    civitaiSearchError = "";
    try {
      const fetchFn = getKreaFetch();
      const mcpPayload = getMcpPayload();
      const res = await fetchFn("/horde/civitai/loras", {
        method: "POST",
        headers: { ...buildAuthHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify({
          mode: civitaiModalMode,
          q: (civitaiSearchQuery || "").trim(),
          sort: civitaiSearchSort,
          limit: 24,
          ecosystem: civitaiModalEcosystem,
          omd_key: omdKey || "",
          mcp_keys: mcpPayload,
          settings: { mcp_keys: mcpPayload, content_mode: effectiveContentMode }
        })
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data = await res.json();
      if (seq !== civitaiSearchSeq) return;
      civitaiSearchResults = Array.isArray(data.items) ? data.items : [];
    } catch (err) {
      if (seq !== civitaiSearchSeq) return;
      civitaiSearchError = err?.message || String(err);
      civitaiSearchResults = [];
    } finally {
      if (seq === civitaiSearchSeq) {
        isSearchingCivitaiLoras = false;
      }
    }
  }

  function prefetchCivitaiLoras(cards) {
    if (!canImportCivitaiLoras || !Array.isArray(cards) || cards.length === 0) return;
    const byEco = {};
    for (const c of cards) {
      if (!c || !c.civitai_version_id) continue;
      const eco = (Array.isArray(c.models) && c.models[0]) ? String(c.models[0]).toLowerCase() : "sdxl";
      if (eco !== "sdxl" && eco !== "zit" && eco !== "anima" && !(eco === "krea2" && kreaBackendMode === "local")) continue;
      if (!byEco[eco]) byEco[eco] = [];
      byEco[eco].push(c);
    }
    const ecos = Object.keys(byEco);
    if (ecos.length === 0) return;
    try {
      const fetchFn = getKreaFetch();
      const mcpPayload = getMcpPayload();
      for (const eco of ecos) {
        fetchFn("/horde/civitai/loras/prefetch", {
          method: "POST",
          headers: { ...buildAuthHeaders(), "Content-Type": "application/json" },
          body: JSON.stringify({
            loras: byEco[eco],
            ecosystem: eco,
            omd_key: omdKey || "",
            mcp_keys: mcpPayload,
            settings: { mcp_keys: mcpPayload }
          })
        }).catch(() => {});
      }
    } catch {}
  }

  function openCivitaiLoraModal(mode = "character", targetContext = "toolbar") {
    if (!canImportCivitaiLoras) return;
    civitaiModalMode = mode === "style" ? "style" : "character";
    civitaiModalContext = targetContext || "toolbar";
    if (targetContext === "persona_form") {
      civitaiModalEcosystem = personaModalEngineCat || "sdxl";
    } else {
      civitaiModalEcosystem = currentBaseCategory || "sdxl";
    }
    civitaiSearchQuery = "";
    showCivitaiSortMenu = false;
    showStyleDropdown = false;
    showArchetypeDropdown = false;
    showCivitaiLoraModal = true;
    searchCivitaiCatalog();
  }

  function switchCivitaiModalMode(nextMode) {
    if (civitaiModalMode === nextMode) return;
    civitaiModalMode = nextMode;
    searchCivitaiCatalog();
  }

  function switchCivitaiModalEcosystem(nextEco) {
    if (!nextEco || civitaiModalEcosystem === nextEco) return;
    civitaiModalEcosystem = nextEco;
    searchCivitaiCatalog();
  }

  function isCustomLoraAdded(id) {
    return customCivitaiLoras.some((x) => x.id === id)
      || (effectivePresets.archetypes || []).some((x) => x.civitai_version_id && `civitai_${x.civitai_version_id}` === id)
      || (effectivePresets.art_styles || []).some((x) => x.civitai_version_id && `civitai_${x.civitai_version_id}` === id);
  }

  function addCustomCivitaiLora(card) {
    if (!card || !card.civitai_version_id) return;
    const targetEco = (Array.isArray(card.models) && card.models[0]) ? card.models[0] : civitaiModalEcosystem;
    const norm = {
      id: card.id || `civitai_${card.civitai_version_id}`,
      name: card.name || `LoRA ${card.civitai_version_id}`,
      civitai_name: card.civitai_name || card.name || "",
      civitai_model_id: String(card.civitai_model_id || ""),
      civitai_version_id: String(card.civitai_version_id),
      base_model: card.base_model || civitaiModalEcoLabel,
      size_mb: card.size_mb || 0,
      category: civitaiModalMode === "style" ? "style" : "character",
      image_url: card.image_url || "",
      trained_words: Array.isArray(card.trained_words) ? card.trained_words : [],
      description: card.description || `${card.base_model || civitaiModalEcoLabel} LoRA`,
      icon: "",
      filename: `civitai_${card.civitai_version_id}.safetensors`,
      trigger: `<${card.id || `civitai_${card.civitai_version_id}`}>`,
      strength: card.strength ?? (targetEco !== "sdxl" ? 0.85 : (civitaiModalMode === "style" ? 0.75 : 0.9)),
      models: [targetEco],
      is_custom: true
    };

    const existingIdx = customCivitaiLoras.findIndex((x) => x.id === norm.id);
    if (existingIdx !== -1) {
      customCivitaiLoras[existingIdx] = norm;
      customCivitaiLoras = [...customCivitaiLoras];
    } else {
      customCivitaiLoras = [norm, ...customCivitaiLoras];
    }
    persistCustomCivitaiLoras(customCivitaiLoras);
    prefetchCivitaiLoras([norm]);

    // Immediately select in the caller context
    if (civitaiModalContext === "factory") {
      if (targetEco === "anima" && sliders.base_model !== "anima") {
        setBaseModel("anima");
      } else if (targetEco === "krea2" && (isSdxlModel(sliders.base_model) || sliders.base_model === "anima")) {
        setBaseModel("realism");
      } else if (targetEco === "sdxl" && !isSdxlModel(sliders.base_model)) {
        setBaseModel(lastSdxlModel || "sdxl_realistic");
      }
      if (norm.category === "character") {
        aiFactoryArchetype = norm.id;
      } else if (!aiFactoryStyles.includes(norm.id)) {
        aiFactoryStyles = [...aiFactoryStyles, norm.id];
      }
      showCivitaiLoraModal = false;
    } else if (civitaiModalContext === "persona_form") {
      personaFormPresetEnabled = true;
      if (targetEco === "sdxl" && !isSdxlModel(personaFormBaseModel)) {
        personaFormBaseModel = "sdxl_realistic";
      } else if (targetEco === "anima" && personaFormBaseModel !== "anima") {
        personaFormBaseModel = "anima";
      } else if (targetEco === "krea2" && (isSdxlModel(personaFormBaseModel) || personaFormBaseModel === "anima")) {
        personaFormBaseModel = "realism";
      }
      if (norm.category === "character") {
        if (!personaFormArchetypes.includes(norm.id)) {
          personaFormArchetypes = [...personaFormArchetypes, norm.id];
          personaFormArchetypeWeights = { ...personaFormArchetypeWeights, [norm.id]: norm.strength };
          personaFormUseFaceRef = false;
        }
        avatarGenArchetype = norm.id;
      } else {
        if (!personaFormStyles.includes(norm.id)) {
          personaFormStyles = [...personaFormStyles, norm.id];
          personaFormStyleWeights = { ...personaFormStyleWeights, [norm.id]: norm.strength };
        }
      }
      showCivitaiLoraModal = false;
    } else {
      if (targetEco === "sdxl" && !isSdxlModel(sliders.base_model)) {
        setBaseModel(lastSdxlModel || "sdxl_realistic");
      } else if (targetEco === "zit" && sliders.base_model !== "turbo_zit") {
        setBaseModel("turbo_zit");
      } else if (targetEco === "anima" && sliders.base_model !== "anima" && sliders.base_model !== "turbo_anima") {
        setBaseModel(studioEngineMode === "turbo" ? "turbo_anima" : "anima");
      } else if (targetEco === "krea2" && (isSdxlModel(sliders.base_model) || isTurboModel(sliders.base_model) || sliders.base_model === "anima")) {
        setBaseModel("realism");
      }
      if (norm.category === "character") {
        sliders.archetypes = [norm.id];
        sliders.archetype = norm.id;
        sliders.archetype_weights = { ...(sliders.archetype_weights || {}), [norm.id]: norm.strength };
      } else {
        sliders.styles = [norm.id];
        sliders.style = norm.id;
        sliders.style_weights = { ...(sliders.style_weights || {}), [norm.id]: norm.strength };
      }
      sliders = { ...sliders };
      saveLocalSliders(sliders);
      showCivitaiLoraModal = false;
    }
  }

  function removeCustomCivitaiLora(id, e) {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    customCivitaiLoras = customCivitaiLoras.filter((x) => x.id !== id);
    persistCustomCivitaiLoras(customCivitaiLoras);
    if ((sliders.archetypes || []).includes(id)) {
      sliders.archetypes = sliders.archetypes.filter((x) => x !== id);
      sliders.archetype = sliders.archetypes[0] || null;
      sliders = { ...sliders };
      saveLocalSliders(sliders);
    }
    if ((sliders.styles || []).includes(id)) {
      sliders.styles = sliders.styles.filter((x) => x !== id);
      sliders.style = sliders.styles[0] || "none";
      sliders = { ...sliders };
      saveLocalSliders(sliders);
    }
  }

  const STANDARD_SDXL_PRESETS = {
    art_styles: [
      {
        id: "none",
        name: "Free",
        description: "Pure base checkpoint guided by your prompt",
        icon: "",
        image_url: "",
        filename: "",
        trigger: "",
        strength: 0.0,
        models: ["all"]
      },
      {
        id: "sdxl_lora_real_humans",
        name: "Real Humans",
        civitai_name: "Real Humans",
        civitai_version_id: "262705",
        base_model: "SDXL 1.0",
        description: "Authentic natural skin texture & candid photography",
        icon: "",
        image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/e9fdda22-7af8-4e91-84ca-641caff8d41c/width=256/4587751.jpeg",
        filename: "real-humans-PublicPrompts.safetensors",
        trigger: "<Real Humans>",
        strength: 0.7,
        models: ["sdxl"]
      },
      {
        id: "sdxl_lora_cinematic_shot",
        name: "Cinematic Shot",
        civitai_name: "Juggernaut Cinematic XL LoRA",
        civitai_version_id: "131991",
        base_model: "SDXL 1.0",
        description: "Atmospheric 35mm movie lighting, depth & color grading",
        icon: "",
        image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/60a7446c-62ee-4238-8687-dffa7324f844/width=256/1844260.jpeg",
        filename: "civitai_131991.safetensors",
        trigger: "<Cinematic Shot>",
        strength: 0.75,
        models: ["sdxl"]
      },
      {
        id: "sdxl_lora_anime_screencap",
        name: "Anime Aesthetic XL",
        civitai_name: "Aesthetic Anime LoRA",
        civitai_version_id: "331598",
        base_model: "SDXL 1.0",
        description: "Crisp modern anime broadcast aesthetic & cel shading",
        icon: "",
        image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/7cd96ef0-a9dc-4906-b258-f389ff640a1a/width=256/6328373.jpeg",
        filename: "civitai_331598.safetensors",
        trigger: "<Anime Aesthetic XL>",
        strength: 0.8,
        models: ["sdxl"]
      },
      {
        id: "sdxl_lora_eldritch_comics",
        name: "Eldritch Comics",
        civitai_name: "Eldritch Comics",
        civitai_version_id: "305491",
        base_model: "SDXL 1.0",
        description: "Expressive graphic novel ink linework & vibrant colors",
        icon: "",
        image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/09e5cda5-31bb-4601-8e71-462b1ebc7ba6/width=256/5678307.jpeg",
        filename: "civitai_305491.safetensors",
        trigger: "<Eldritch Comics>",
        strength: 0.8,
        models: ["sdxl"]
      }
    ],
    archetypes: [
      { id: "sdxl_domi", name: "SLDomi (Domi)", civitai_name: "SLDomi", civitai_version_id: "1377183", base_model: "SDXL 1.0", description: "Charismatic blonde portrait preset with blue eyes", icon: "", image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/2dd69f45-69f3-4b25-9f02-67c0610765c5/width=256/56075413.jpeg", filename: "XLDomiv2.safetensors", trigger: "<Domi>", strength: 1.0, models: ["sdxl"] },
      { id: "sdxl_judith", name: "Judith B", civitai_name: "Judith B", civitai_version_id: "2360657", base_model: "Pony", description: "Sleek blonde portrait preset with green eyes & freckles", icon: "", image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/ac70cb91-ccd3-4601-8754-f1d5ea5b77d3/width=256/108221436.jpeg", filename: "JudithCB_r2-000011.safetensors", trigger: "<Judith>", strength: 1.0, models: ["sdxl"] },
      { id: "sdxl_lana", name: "Svetlana (Lana)", civitai_name: "svetlana", civitai_version_id: "2599427", base_model: "SDXL 1.0", description: "Radiant Slavic copper-auburn portrait preset", icon: "", image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/c060b0ae-6f46-4968-a61a-5565df48d27d/width=256/117559750.jpeg", filename: "svetlana.safetensors", trigger: "<Lana>", strength: 1.0, models: ["sdxl"] },
      { id: "sdxl_oriana", name: "Oriana XL", civitai_name: "ORIANA-XSTAR-XL", civitai_version_id: "2903793", base_model: "SDXL 1.0", description: "Glamorous honey-blonde portrait preset", icon: "", image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/e9f4420d-87a8-4314-937a-063324438379/width=256/129028954.jpeg", filename: "ORIANA-XSTAR-XL-FINAL.safetensors", trigger: "<Oriana>", strength: 1.0, models: ["sdxl"] },
      { id: "sdxl_vera", name: "Verotika (Vera)", civitai_name: "VEROTIKA-XSTAR-XL", civitai_version_id: "1130986", base_model: "SDXL 1.0", description: "Striking fiery redhead portrait preset", icon: "", image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/b98edfe9-1294-4c4a-8814-2d3ffb1f068a/width=256/43775214.jpeg", filename: "VEROTIKA-XSTAR-XL-FINAL.safetensors", trigger: "<Vera>", strength: 1.0, models: ["sdxl"] },
      { id: "sdxl_bianca", name: "Bianca XL", civitai_name: "BIANCA-XSTAR-XL", civitai_version_id: "1198981", base_model: "SDXL 1.0", description: "Edgy short platinum-blonde bob portrait preset", icon: "", image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/5981dc82-5c87-494d-8bca-a12822a9117a/width=256/47386274.jpeg", filename: "BIANCA-XSTAR-XL.safetensors", trigger: "<Bianca>", strength: 1.0, models: ["sdxl"] },
      { id: "sdxl_beatrice", name: "Beatrice XL", civitai_name: "BEATRICE-XSTAR-XL", civitai_version_id: "2612904", base_model: "SDXL 1.0", description: "Glamorous golden-blonde European portrait preset", icon: "", image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/8cce104f-1c65-465d-b609-b4abebcc778b/width=256/118088057.jpeg", filename: "BEATRICE-XSTAR-XL-FINAL.safetensors", trigger: "<Beatrice>", strength: 1.0, models: ["sdxl"] },
      { id: "sdxl_minerva", name: "Minerva XL", civitai_name: "MINERVA-XSTAR-XL", civitai_version_id: "2807620", base_model: "SDXL 1.0", description: "Icy platinum-blonde freckled portrait preset", icon: "", image_url: "https://image.civitai.com/xG1nkqKTMzGDvpLrqFT7WA/c0161468-55af-4384-8cbb-10305f57e099/width=256/125529679.jpeg", filename: "MINERVA-XSTAR-XL-FINAL.safetensors", trigger: "<Minerva>", strength: 1.0, models: ["sdxl"] }
    ]
  };

  const SDXL_PRESET_THUMB_MAP = Object.fromEntries(
    [...STANDARD_SDXL_PRESETS.art_styles, ...STANDARD_SDXL_PRESETS.archetypes]
      .filter((x) => x && x.id && x.image_url)
      .map((x) => [x.id, x])
  );

  let kreaPresets = initialHasStudioFlag ? defaultKreaPresets : STANDARD_SDXL_PRESETS;

  $: effectivePresets = (() => {
    const rawStyles = (kreaPresets && Array.isArray(kreaPresets.art_styles)) ? kreaPresets.art_styles : [];
    const rawArchs = (kreaPresets && Array.isArray(kreaPresets.archetypes)) ? kreaPresets.archetypes : [];
    const visibleCustomLoras = canImportCivitaiLoras ? customCivitaiLoras : [];
    const customStyles = visibleCustomLoras.filter((x) => x.category === "style");
    const customChars = visibleCustomLoras.filter((x) => x.category !== "style");

    const enrichItem = (item) => {
      if (!item) return item;
      const fallbackMeta = SDXL_PRESET_THUMB_MAP[item.id];
      if (fallbackMeta) {
        return {
          ...fallbackMeta,
          ...item,
          name: fallbackMeta.name || item.name,
          image_url: item.image_url || fallbackMeta.image_url || "",
          civitai_version_id: item.civitai_version_id || fallbackMeta.civitai_version_id || "",
          base_model: item.base_model || fallbackMeta.base_model || "",
          icon: (item.image_url || fallbackMeta.image_url) ? "" : (item.icon || "")
        };
      }
      return item;
    };

    let baseStyles = canShowStudioTab
      ? rawStyles.map(enrichItem)
      : rawStyles.filter((s) => s && (s.id === "none" || (Array.isArray(s.models) && s.models.includes("sdxl")))).map(enrichItem);
    let baseArchs = canShowStudioTab
      ? rawArchs.map(enrichItem)
      : rawArchs.filter((a) => a && Array.isArray(a.models) && a.models.includes("sdxl")).map(enrichItem);

    if (!canShowStudioTab) {
      if (baseStyles.length <= 1) baseStyles = [...STANDARD_SDXL_PRESETS.art_styles];
      if (baseArchs.length === 0) baseArchs = [...STANDARD_SDXL_PRESETS.archetypes];
    }

    const seenStyleIds = new Set(baseStyles.map((s) => s.id));
    const mergedStyles = [...baseStyles, ...customStyles.filter((cs) => !seenStyleIds.has(cs.id))];
    const seenArchIds = new Set(baseArchs.map((a) => a.id));
    const mergedArchs = [...baseArchs, ...customChars.filter((ca) => !seenArchIds.has(ca.id))];

    return {
      art_styles: mergedStyles,
      archetypes: mergedArchs
    };
  })();

  $: currentBaseCategory = isTurboModel(sliders.base_model)
    ? (sliders.base_model === "turbo_anima" ? "anima" : "zit")
    : ((!canShowStudioTab || isSdxlModel(sliders.base_model)) ? "sdxl" : (sliders.base_model === "anima" ? "anima" : "krea2"));

  $: filteredArtStyles = (effectivePresets.art_styles || []).filter((s) => isStyleCompatibleWithCat(s, currentBaseCategory));

  $: stylePresets = filteredArtStyles.map((s) => ({
    id: s.id,
    label: (!s.image_url && s.icon ? s.icon + " " : "") + (s.id === "none" ? $_("krea_style_none", {}, s.name) : s.name),
    name: s.id === "none" ? $_("krea_style_none", {}, s.name) : s.name,
    desc: s.id === "none"
      ? $_("krea_style_none_desc", {}, s.description || "")
      : (s.is_custom ? (s.description || `${s.base_model || "SDXL"} LoRA`) : $_(`krea_preset_desc_${s.id}`, {}, s.description || "")),
    image_url: s.image_url || "",
    base_model: s.base_model || "",
    is_custom: Boolean(s.is_custom),
    trigger: s.trigger,
    lora: s.filename,
    strength: s.strength
  }));

  $: filteredArchetypes = (effectivePresets.archetypes || []).filter((a) => {
    if (!a.models || a.models.includes("all")) return true;
    return a.models.includes(currentBaseCategory);
  });

  $: archetypePresets = filteredArchetypes.map((a) => {
    const resolvedPersonalId = a.personal_lora_id || (a.is_personal && String(a.id || "").startsWith("personal_") ? String(a.id).slice("personal_".length) : "");
    const resolvedImageUrl = a.is_personal
      ? (personalLoraThumbs[resolvedPersonalId] || (a.image_url && a.image_url.startsWith("data:") ? a.image_url : ""))
      : (a.image_url || "");
    return {
      id: a.id,
      personal_lora_id: resolvedPersonalId,
      label: (!resolvedImageUrl && a.icon ? a.icon + " " : "") + a.name,
      name: a.name,
      desc: a.is_personal
        ? $_("plora_preset_desc", {}, "Private Personal LoRA · Bound exclusively to your DID")
        : (a.is_custom ? (a.description || `${a.base_model || "SDXL"} LoRA`) : $_(`krea_preset_desc_${a.id}`, {}, a.description || "")),
      image_url: resolvedImageUrl,
      base_model: a.base_model || "",
      is_custom: Boolean(a.is_custom),
      is_personal: Boolean(a.is_personal),
      trigger: a.trigger,
      lora: a.filename,
      strength: a.strength
    };
  });

  $: {
    const missingPersonal = filteredArchetypes
      .filter((a) => a.is_personal && a.image_url && !a.image_url.startsWith("data:"))
      .map((a) => ({
        id: a.personal_lora_id || (String(a.id || "").startsWith("personal_") ? String(a.id).slice("personal_".length) : ""),
        has_thumb: true
      }))
      .filter((m) => m.id && !personalLoraThumbs[m.id]);
    if (missingPersonal.length > 0) {
      hydratePersonalLoraThumbs(missingPersonal);
    }
  }

  const _studioRuntime = {
    prevBaseModel: null,
    prevPresetsSig: "",
    driveCleanup: null,
    subscribedDrive: null,
    lastDriveInstance: null,
    lastDriveConnected: false,
    lastStoragePath: "",
    lastPassKeySignature: null,
    creationsLoadSeq: 0,
    initialMounted: false,
    isDestroyed: false
  };

  function syncBaseModelPresets(curModel, presetsObj) {
    const cat = (!canShowStudioTab || isSdxlModel(curModel)) ? "sdxl" : (curModel === "anima" ? "anima" : "krea2");
    const availableStyles = ((presetsObj && presetsObj.art_styles) || [])
      .filter((s) => isStyleCompatibleWithCat(s, cat))
      .map((s) => s.id);
    const availableArchetypes = ((presetsObj && presetsObj.archetypes) || [])
      .filter((a) => !a.models || a.models.includes("all") || a.models.includes(cat))
      .map((a) => a.id);
    const sig = `${curModel}|${cat}|${availableStyles.join(",")}|${availableArchetypes.join(",")}`;
    if (curModel === _studioRuntime.prevBaseModel && sig === _studioRuntime.prevPresetsSig) return;
    _studioRuntime.prevBaseModel = curModel;
    _studioRuntime.prevPresetsSig = sig;

    let changed = false;
    if (sliders.styles && sliders.styles.length > 0) {
      const filtered = sliders.styles.filter((id) => availableStyles.includes(id));
      if (filtered.length !== sliders.styles.length) {
        sliders.styles = filtered;
        sliders.style = sliders.styles[0] || "none";
        changed = true;
      }
    }
    if (sliders.archetypes && sliders.archetypes.length > 0) {
      const filtered = sliders.archetypes.filter((id) => availableArchetypes.includes(id));
      if (filtered.length !== sliders.archetypes.length) {
        sliders.archetypes = filtered;
        sliders.archetype = sliders.archetypes[0] || null;
        changed = true;
      }
    }
    if (changed) {
      sliders = { ...sliders };
      saveLocalSliders(sliders);
    }
  }

  $: syncBaseModelPresets(sliders.base_model, effectivePresets);

  $: activeStyleObjs = stylePresets.filter((s) => (sliders.styles || []).includes(s.id));
  $: activeStyleObj = activeStyleObjs[0] || stylePresets.find((s) => s.id === sliders.style) || stylePresets[0] || { label: $_("krea_free_style", {}, "Free"), lora: "" };
  $: activeStyleLabel = (() => {
    const list = (sliders.styles || []).filter((id) => id !== "none");
    if (list.length === 0) return $_("krea_free_style", {}, "Free");
    if (list.length === 1) {
      const s = activeStyleObjs[0];
      const w = sliders.style_weights?.[s?.id] ?? s?.strength;
      return s ? `${s.name}${w !== undefined ? ` (${w})` : ""}` : $_("krea_1_style", {}, "1 стиль");
    }
    if (list.length === 2) {
      const s1 = activeStyleObjs[0];
      const s2 = activeStyleObjs[1];
      const w1 = sliders.style_weights?.[s1?.id] ?? s1?.strength;
      const w2 = sliders.style_weights?.[s2?.id] ?? s2?.strength;
      return `${s1?.name || "1"}${w1 !== undefined ? ` (${w1})` : ""}, ${s2?.name || "2"}${w2 !== undefined ? ` (${w2})` : ""}`;
    }
    return `${activeStyleObjs[0]?.name || $_("krea_style_label", {}, "Стиль")} +${list.length - 1} (${list.length})`;
  })();

  $: activeArchetypeObjs = archetypePresets.filter((a) => (sliders.archetypes || []).includes(a.id));
  $: activeArchetypeObj = activeArchetypeObjs[0] || null;
  $: activeArchetypeLabel = (() => {
    const list = sliders.archetypes || [];
    if (list.length === 0) return $_("krea_free_style", {}, "Free");
    if (list.length === 1) {
      const a = activeArchetypeObjs[0];
      const w = sliders.archetype_weights?.[a?.id] ?? a?.strength;
      return a ? `${a.name}${w !== undefined ? ` (${w})` : ""}` : $_("krea_1_archetype", {}, "1 типаж");
    }
    if (list.length === 2) {
      const a1 = activeArchetypeObjs[0];
      const a2 = activeArchetypeObjs[1];
      const w1 = sliders.archetype_weights?.[a1?.id] ?? a1?.strength;
      const w2 = sliders.archetype_weights?.[a2?.id] ?? a2?.strength;
      return `${a1?.name || "1"}${w1 !== undefined ? ` (${w1})` : ""}, ${a2?.name || "2"}${w2 !== undefined ? ` (${w2})` : ""}`;
    }
    return `${activeArchetypeObjs[0]?.name || $_("krea_archetype_label", {}, "Персонаж")} +${list.length - 1} (${list.length})`;
  })();

  function getArchetypeToken(id) {
    const ap = archetypePresets.find((a) => a.id === id);
    if (!ap) return "";
    const weight = sliders.archetype_weights?.[id] ?? ap.strength ?? 0.8;
    const loraPart = ap.lora ? `LoRA: ${ap.lora.replace('.safetensors', '')} (${weight}) + ` : "";
    return `${loraPart}${ap.trigger || ""}`;
  }

  function getStyleToken(id) {
    const sp = stylePresets.find((s) => s.id === id);
    if (!sp || !sp.trigger) return "";
    const weight = sliders.style_weights?.[id] ?? sp.strength ?? 0.8;
    const loraPart = sp.lora ? `LoRA: ${sp.lora.replace('.safetensors', '')} (${weight}) + ` : "";
    return `${loraPart}${sp.trigger || ""}`;
  }

  $: activeStyleTokens = activeStyleObjs
    .map((sp) => getStyleToken(sp.id))
    .filter(Boolean)
    .join(" | ");

  $: activeArchetypeTokens = activeArchetypeObjs
    .map((ap) => getArchetypeToken(ap.id))
    .filter(Boolean)
    .join(" | ");

  // Prompt & Auto-resize
  let promptText = "";
  let textareaEl = null;

  // Reference Images (max 2)
  let attachedReferences = []; // [{ id, name, path, preview, dataUrl }]
  let refFileInputEl = null;
  let isUploadingRef = false;
  let sdxlRefMode = "faceswap"; // "faceswap" | "inpaint"
  let sdxlFaceTarget = "auto"; // "auto" | "left" | "right" | "second"
  let sdxlInpaintTarget = "outfit"; // "outfit" | "background" | "person"
  let activeRefPopoverIdx = null;

  // Prompt History
  let showPromptsPopup = false;
  let promptsSearchQuery = "";
  let recentPrompts = [];
  let unsubPrompts = null;
  let unsubDeviceRegistry = null;

  $: filteredPrompts = recentPrompts
    .filter((p) => {
      if (!promptsSearchQuery.trim()) return true;
      const q = promptsSearchQuery.toLowerCase();
      const txt = (typeof p === "string" ? p : p.text || p.prompt || "").toLowerCase();
      const st = (p.style || "").toLowerCase();
      return txt.includes(q) || st.includes(q);
    })
    .sort((a, b) => {
      const ta = new Date(a.lastUsed || a.created || a.date || 0).getTime();
      const tb = new Date(b.lastUsed || b.created || b.date || 0).getTime();
      return tb - ta;
    });

  function resizeTextarea() {
    if (!textareaEl) return;
    const minH = 28;
    const maxH = 150;
    if (!promptText || !promptText.trim()) {
      textareaEl.style.height = `${minH}px`;
      textareaEl.style.overflowY = "hidden";
      return;
    }
    textareaEl.style.height = "auto";
    const scrollH = textareaEl.scrollHeight;
    const newH = Math.min(Math.max(scrollH, minH), maxH);
    textareaEl.style.height = `${newH}px`;
    textareaEl.style.overflowY = scrollH > maxH ? "auto" : "hidden";
  }

  function resizeDirectorTextarea() {
    if (!directorInputEl) return;
    const minH = 42;
    const maxH = 140;
    if (!directorInput || !directorInput.trim()) {
      directorInputEl.style.height = `${minH}px`;
      directorInputEl.style.overflowY = "hidden";
      return;
    }
    directorInputEl.style.height = "auto";
    const scrollH = directorInputEl.scrollHeight;
    const newH = Math.min(Math.max(scrollH, minH), maxH);
    directorInputEl.style.height = `${newH}px`;
    directorInputEl.style.overflowY = scrollH > maxH ? "auto" : "hidden";
  }

  // Storage resolution
  let showFolderPicker = false;
  let showStorageSourceChooser = false;
  let storageSources = [];
  let storagePickerDevice = null;
  let foundDevice = null;

  // Persona Modal (create / edit manually) — Persona 2.0 (Character/Lore + Native Render Preset)
  let showPersonaModal = false;
  let editingPersonaId = null;
  let personaFormName = "";
  let personaFormTitle = "";
  let personaFormPrompt = "";
  let personaFormPersonality = "";
  let personaFormLoreTraits = null;
  let personaFormAvatarData = "";
  let personaFormAvatarPreview = "";
  let personaFormCivitaiAccount = "";
  let personaFormPresetEnabled = false;
  let personaFormBaseModel = initialHasStudioFlag ? "realism" : "sdxl_realistic";
  let personaFormArchetypes = [];
  let personaFormArchetypeWeights = {};
  let personaFormStyles = [];
  let personaFormStyleWeights = {};
  let personaFormUseFaceRef = true;
  let isSavingPersona = false;
  let isGeneratingAvatar = false;
  let avatarGenError = "";
  let aiFactoryError = "";
  let isAnalyzingFace = false;
  let avatarGenArchetype = "prompt";
  let personaFormAutoName = "";
  let showPassportDetails = false;

  function pickPersonaWizardArchetype(arch) {
    if (!arch) return;
    const isSame = avatarGenArchetype === arch.id && personaFormArchetypes.includes(arch.id);
    if (isSame) {
      // Clicking again deselects back to custom mode
      avatarGenArchetype = "prompt";
      personaFormArchetypes = [];
      personaFormPresetEnabled = false;
      personaFormUseFaceRef = true;
      showPassportDetails = true;
      return;
    }
    avatarGenArchetype = arch.id;
    const cleanName = String(arch.rawName || arch.name || "").replace(/^[^\p{L}\p{N}]+/u, "").trim();
    if (!personaFormName.trim() || personaFormName.trim() === personaFormAutoName) {
      personaFormName = cleanName;
      personaFormAutoName = cleanName;
    }
    const rawTrigger = String(arch.trigger || "").trim();
    const fallbackDesc = String(arch.hint || "").trim();
    const passportText = (rawTrigger && !rawTrigger.startsWith("<"))
      ? rawTrigger
      : (archetypeDefaultPassports[arch.id] || fallbackDesc || cleanName);
    if (passportText) {
      personaFormPrompt = passportText;
    }
    if (arch.image_url) {
      personaFormAvatarPreview = arch.image_url;
      personaFormAvatarData = arch.image_url;
    }
    personaFormPresetEnabled = true;
    personaFormArchetypes = [arch.id];
    const presetFull = (effectivePresets.archetypes || []).find((a) => a.id === arch.id);
    const defStrength = Number(presetFull?.strength || 0.9);
    personaFormArchetypeWeights = { [arch.id]: defStrength };
    const isArchSdxl = Array.isArray(presetFull?.models) && presetFull.models.includes("sdxl") && !presetFull.models.includes("krea2");
    if (isArchSdxl) {
      personaFormBaseModel = normalizeSdxlModel(personaFormBaseModel);
    } else if (canShowStudioTab) {
      personaFormBaseModel = (Array.isArray(presetFull?.models) && presetFull.models.includes("anima")) ? "anima" : "realism";
    }
    personaFormUseFaceRef = false;
    avatarGenError = "";
  }

  // Owner-only Persona Voice Individualization state
  let personaModalTab = "profile"; // "profile" | "lore" | "render" | "voice"
  let personaLoraDropdownOpen = null; // null | "character" | "style"
  let personaFormVoiceEngine = "direct_chatterbox";
  let personaFormVoiceLanguage = "auto";
  let personaFormChatterboxVoice = "default";
  let personaFormKokoroVoice = "june";
  let personaFormSileroRuVoice = "xenia";
  let personaFormQwen3Voice = "vivian";
  let personaFormVoicePrompt = "NATF2.pt";
  let availableNodeVoices = [];
  let isLoadingNodeVoices = false;
  let isUploadingVoice = false;
  let isPreviewingVoice = false;
  let voiceStatusMsg = "";
  let voiceStatusType = "info";
  let voiceDeleteConfirm = false;
  let voicePreviewAudio = null;
  let voicePreviewUrl = "";
  let voiceFileInputEl = null;

  $: personaVoiceOptionsForEngine = availableNodeVoices.filter((v) => v && v.engine === personaFormVoiceEngine);
  $: activePersonaVoiceId = personaFormVoiceEngine === "direct"
    ? personaFormKokoroVoice
    : (personaFormVoiceEngine === "direct_qwen3_tts"
      ? personaFormQwen3Voice
      : (personaFormVoiceEngine === "direct_silero_ru"
        ? personaFormSileroRuVoice
        : (personaFormVoiceEngine === "personaplex" ? personaFormVoicePrompt : personaFormChatterboxVoice)));
  $: canDeleteSelectedVoice = Boolean(activePersonaVoiceId && activePersonaVoiceId.startsWith("custom:"));

  $: if (!canShowStudioTab && !isSdxlModel(personaFormBaseModel)) {
    personaFormBaseModel = "sdxl_realistic";
  }
  $: personaModalEngineCat = (!canShowStudioTab || isSdxlModel(personaFormBaseModel)) ? "sdxl" : (personaFormBaseModel === "anima" ? "anima" : "krea2");
  $: personaModalArchetypes = (effectivePresets.archetypes || []).filter((a) => !a.models || a.models.includes("all") || a.models.includes(personaModalEngineCat));
  $: personaModalStyles = (effectivePresets.art_styles || []).filter((s) => s.id !== "none" && isStyleCompatibleWithCat(s, personaModalEngineCat));

  // Direct CivitAI API Publish Modal state
  let showCivitaiPublishModal = false;
  let civitaiPubMode = "single"; // "single" | "story"
  let civitaiPubItems = [];
  let civitaiPubTitle = "";
  let civitaiPubDetail = "";
  let civitaiPubTags = "";
  let civitaiPubAccountId = "";
  let civitaiPubCustomToken = "";
  let civitaiPubSaveKey = true;
  let civitaiPubImmediate = true;
  let civitaiPubIncludeMeta = true;
  let civitaiPubPersonaId = "";
  let isPublishingCivitai = false;
  let civitaiPubError = "";
  let civitaiPubResult = null;

  // AI Persona Factory Modal (Scenario A + Scenario B combined)
  let showAiFactoryModal = false;
  let aiFactoryArchetype = initialHasStudioFlag ? "alt" : "sdxl_domi";
  let aiFactoryStyles = [];
  let isGeneratingAiPersona = false;
  let generatedAiPersona = null;
  // Confirmation Modal state
  let deleteConfirmTarget = null;
  let isDeletingItem = false;
  $: aiArchetypes = (effectivePresets.archetypes || [])
    .filter((a) => {
      const models = Array.isArray(a.models) ? a.models : [];
      if (!canShowStudioTab || studioEngineMode === "sdxl") {
        return models.includes("sdxl") || models.includes("all");
      }
      const studioCat = sliders.base_model === "anima" ? "anima" : "krea2";
      return models.includes(studioCat) || models.includes("all");
    })
    .map((a) => {
      const locDesc = a.is_custom ? (a.description || `${a.base_model || "SDXL"} LoRA`) : $_(`krea_preset_desc_${a.id}`, {}, a.description || "");
      return {
        id: a.id,
        name: (!a.image_url && a.icon ? a.icon + " " : "") + a.name,
        rawName: a.name,
        title: a.title || `${a.name} / ${locDesc}`,
        hint: locDesc,
        image_url: a.image_url || "",
        base_model: a.base_model || "",
        is_custom: Boolean(a.is_custom),
        trigger: a.trigger || "",
        icon: a.icon || "",
        lora: a.filename || ""
      };
    });
  $: aiStyles = (effectivePresets.art_styles || [])
    .filter((s) => {
      if (!s || s.id === "none") return false;
      const models = Array.isArray(s.models) ? s.models : [];
      if (!canShowStudioTab || studioEngineMode === "sdxl") {
        return models.includes("sdxl") || models.includes("all");
      }
      const studioCat = sliders.base_model === "anima" ? "anima" : "krea2";
      return models.includes(studioCat) || models.includes("all");
    })
    .map((s) => ({
      id: s.id,
      name: (!s.image_url && s.icon ? s.icon + " " : "") + s.name,
      rawName: s.name,
      hint: s.is_custom ? (s.description || `${s.base_model || "SDXL"} LoRA`) : $_(`krea_preset_desc_${s.id}`, {}, s.description || ""),
      image_url: s.image_url || "",
      base_model: s.base_model || "",
      is_custom: Boolean(s.is_custom)
    }));
  $: if (aiArchetypes.length > 0 && (!aiFactoryArchetype || !aiArchetypes.some((a) => a.id === aiFactoryArchetype))) {
    aiFactoryArchetype = aiArchetypes[0].id;
  }

  function toggleAiFactoryStyle(styleId) {
    if (aiFactoryStyles.includes(styleId)) {
      aiFactoryStyles = aiFactoryStyles.filter((x) => x !== styleId);
    } else {
      aiFactoryStyles = [...aiFactoryStyles, styleId];
    }
  }

  // Dynamic Scene & Action Generator (combines vivid action, emotion, lighting, and camera angle)
  const dynamicActionScenes = [
    "running dynamically through a neon-lit rain-soaked alleyway, coat billowing, wet asphalt reflections",
    "adjusting dark sunglasses while leaning against a vintage sports car, wind blowing hair, golden sunset light",
    "sipping steaming espresso on a foggy morning Parisian balcony at sunrise, intimate mood, soft bokeh",
    "confidently leaping across city rooftops under a glowing moon, mid-air freeze frame, dynamic action pose",
    "laughing candidly at an outdoor summer music festival, warm sun flare, colorful confetti falling around",
    "crouching behind a concrete column in a high-tech data center, holding a tactical scanner, suspenseful atmosphere",
    "vibing with vintage over-ear headphones in an atmospheric vinyl record shop, warm retro tungsten lighting",
    "walking briskly through a crowded Tokyo Shibuya crossing at twilight, transparent umbrella, city motion blur",
    "drawing a ceremonial katana in a blossom-filled garden, sakura petals swirling in the gust of wind, dynamic stance",
    "relaxing on a deep emerald velvet lounge couch under warm amber lamps, looking over shoulder with an enigmatic smirk",
    "riding a sleek cafe racer motorcycle down an empty coastal highway at golden hour, hair flying in the sea breeze",
    "stepping out of a vintage yellow cab into rainy downtown Manhattan, steam rising from underground subway grates",
    "dancing under moody laser lights in an underground warehouse venue, subtle motion trails, electric atmosphere",
    "inspecting an antique camera at a sun-drenched wooden workbench, dust motes floating in sunbeams",
    "standing on an open rooftop helipad overlooking a vast futuristic metropolis skyline, strong wind blowing scarf"
  ];

  const dynamicCameraAngles = [
    "cinematic Dutch angle shot, intense dynamic composition, shallow depth of field",
    "low-angle heroic perspective, wide-angle 24mm lens, dramatic cinematic scale",
    "over-the-shoulder tracking perspective, anamorphic lens flare, motion blur",
    "cinematic eye-level candid medium shot, 50mm f/1.4 lens, creamy soft bokeh",
    "dynamic three-quarter action angle, sharp foreground focus, diagonal cinematic lines",
    "atmospheric high-angle establishing shot, cinematic framing, moody cinematic lighting"
  ];

  // LightGallery & Blob Cache
  let scrollContainerEl;
  let lgInstance = null;
  let lgPagination = null;
  let copiedPromptId = null;
  let imageBlobCache = {};
  let thumbBlobCache = {};

  // Visual Showcase Cards for empty gallery state (compressed SFW Krea 2 renders)
  const studioShowcaseCards = [
    {
      id: "tokyo_neon",
      image: "/img/studio/studio_tokyo.webp",
      titleKey: "krea_showcase_tokyo",
      titleFallback: "Rainy Tokyo Night",
      tag: "35mm · Neon",
      aspect: "864x1152",
      prompt: "Atmospheric 35mm f/1.4 street portrait in a rain-drenched narrow Tokyo backstreet at night, zero readable signage. Leaning casually against a wet dark-tiled wall in the left third, a stylish young woman in a plain matte-black cropped bomber jacket turns toward the camera with a subtle knowing smile, raindrops catching on her collar and wind-tousled hair. Out-of-focus magenta and electric-teal light pools shimmer across slick asphalt behind her, casting dual-tone rim light along her profile."
    },
    {
      id: "iceland_ice",
      image: "/img/studio/studio_iceland.webp",
      titleKey: "krea_showcase_iceland",
      titleFallback: "Iceland Diamond Beach",
      tag: "85mm · Editorial",
      aspect: "864x1152",
      prompt: "Medium-format editorial fashion photograph on 85mm f/2.0 lens along Iceland's black volcanic sand Diamond Beach under crisp 6500K overcast Arctic twilight. Positioned off-center beside a massive translucent blue glacial ice boulder, a poised woman in an oversized charcoal wool coat and emerald silk scarf turns three-quarters toward the sea breeze, windblown strands catching cool diffused sky light. Wet volcanic pebbles mirror pale glacier-blue highlights in the foreground."
    },
    {
      id: "orient_express",
      image: "/img/studio/studio_orient.webp",
      titleKey: "krea_showcase_orient",
      titleFallback: "Orient Express Dusk",
      tag: "50mm · Luxury",
      aspect: "864x1152",
      prompt: "Intimate cinematic editorial portrait on 50mm f/2.0 inside a vintage mahogany-paneled luxury dining car gliding through snowy alpine twilight. Seated beside a wide frost-rimmed carriage window, a woman in a plain deep-burgundy velvet evening dress rests her chin lightly against one hand, gazing out at passing blue mountain silhouettes. A small brass Art Deco table lamp bathes her cheekbone in warm 2700K tungsten glow contrasting with cool 7000K twilight blue outside."
    },
    {
      id: "kyoto_rain",
      image: "/img/studio/studio_kyoto.webp",
      titleKey: "krea_showcase_kyoto",
      titleFallback: "Kyoto Bamboo Rain",
      tag: "50mm · Candid",
      aspect: "864x1152",
      prompt: "Candid medium-format travel portrait on 50mm f/1.8 lens in a misty Kyoto bamboo grove during gentle afternoon rain. Positioned in the right third along a rain-slicked cobblestone path, a young woman in a tailored cream trench coat holds a clear vinyl umbrella beaded with glistening rainwater droplets, pausing mid-step to glance warmly back over her shoulder. Towering wet jade-green bamboo stalks fade into silver atmospheric mist behind her."
    },
    {
      id: "morpho_glass",
      image: "/img/studio/studio_morpho.webp",
      titleKey: "krea_showcase_morpho",
      titleFallback: "Morpho Conservatory",
      tag: "85mm · Surreal",
      aspect: "864x1152",
      prompt: "Poetic fine-art editorial photograph on 85mm f/2.0 inside an overgrown Victorian iron-and-glass botanical conservatory bathed in humid shafts of golden morning sun. Standing calmly amid lush damp ferns, a figure in a plain ivory pleated silk gown extends one open hand as iridescent blue Morpho butterflies hover around her shoulders and wrist, their wings flashing electric sapphire against steamed glass panes."
    }
  ];

  // 3-Click Visual Shot Builder ("Мастер композиции кадра") — Photo-Booth simplicity for Studio
  let showShotBuilderDrawer = false;
  let shotSubjectId = "model";
  let shotSettingId = "tokyo_rain";
  let shotActionId = "over_shoulder";

  const shotSubjects = [
    { id: "model", emoji: "✨", labelKey: "krea_sb_subj_model", fallback: "Editorial Muse", prompt: "a poised young woman with authentic natural features and expressive eyes" },
    { id: "abstract", emoji: "🎨", labelKey: "krea_sb_subj_abstract", fallback: "Abstract / No Person", prompt: "" },
    { id: "couple", emoji: "🥂", labelKey: "krea_sb_subj_duo", fallback: "Two Friends", prompt: "two stylish close friends sharing natural effortless chemistry with clean spatial separation" },
    { id: "traveler", emoji: "🧥", labelKey: "krea_sb_subj_traveler", fallback: "Solo Traveler", prompt: "a relaxed candid traveler in timeless minimalist outerwear" }
  ];

  const shotSettings = [
    { id: "tokyo_rain", emoji: "🌃", labelKey: "krea_sb_set_tokyo", fallback: "Tokyo Neon Rain", prompt: "in a rain-slicked narrow Tokyo backstreet at night with out-of-focus magenta and teal light reflections on wet asphalt, zero readable signage", abstractPrompt: "Rain-beaded vertical fluted dark glass wall reflecting out-of-focus magenta and electric-teal Tokyo night bokeh across wet black basalt stone" },
    { id: "iceland_ice", emoji: "🧊", labelKey: "krea_sb_set_iceland", fallback: "Iceland Diamond Beach", prompt: "along Iceland's black volcanic sand Diamond Beach beside translucent blue glacial ice boulders under crisp 6500K overcast Arctic twilight", abstractPrompt: "Monumental translucent blue glacial ice monolith resting off-center on wet black volcanic sand under crisp 6500K Arctic twilight, delicate internal air bubbles catching cold sky light" },
    { id: "paris_cafe", emoji: "☕", labelKey: "krea_sb_set_paris", fallback: "Paris Morning Café", prompt: "inside a quiet sunlit Parisian corner cafe beside tall lace-curtained windows with warm 8 AM morning light illuminating a marble bistro table", abstractPrompt: "Minimalist overhead still-life of a hand-thrown white porcelain espresso cup on veined Carrara marble, long low-angle morning sunbeams casting lacy window-mullion shadows and curling steam" },
    { id: "kyoto_bamboo", emoji: "🎋", labelKey: "krea_sb_set_kyoto", fallback: "Kyoto Bamboo Rain", prompt: "along a rain-dampened cobblestone path inside a misty Kyoto bamboo grove with silver atmospheric haze and mossy emerald light", abstractPrompt: "Vertical architectural rhythm of rain-slicked jade-green Kyoto bamboo stalks fading into layered silver mountain mist, cool diffused daylight and crisp foreground water droplets" },
    { id: "orient_dusk", emoji: "🚂", labelKey: "krea_sb_set_orient", fallback: "Vintage Luxury Train", prompt: "inside a mahogany-paneled 1920s luxury dining car gliding through snowy alpine dusk, warm 2700K brass table lamp contrasting with 7000K twilight blue outside", abstractPrompt: "Intimate macro study of a fluted Art Deco brass lamp and crystal glass resting on polished mahogany beside a frost-rimmed train window framing deep blue alpine twilight" },
    { id: "optical_prism", emoji: "🔮", labelKey: "krea_sb_set_prism", fallback: "Caustic Glass Prism", prompt: "inside a minimalist gallery space where collimated warm sunlight passes through tall fluted crystal pillars casting sharp prismatic caustic ribbons", abstractPrompt: "Fine-art studio macro of an asymmetrical hand-blown smoked crystal monolith tilted on honed black slate, a single 3200K tungsten beam splitting into razor-sharp indigo, amber, and cyan caustic ribbons" },
    { id: "brutalist_light", emoji: "🏛️", labelKey: "krea_sb_set_brutalist", fallback: "Brutalist Light Shafts", prompt: "inside a towering raw board-formed concrete architectural atrium sliced by a dramatic diagonal shaft of late-afternoon golden sunlight", abstractPrompt: "Architectural fine-art 24mm tilt-shift study inside a towering raw board-formed concrete atrium, three cantilevered geometric balconies sliced by one razor-edged diagonal shaft of warm 4200K afternoon light" }
  ];

  const shotActions = [
    { id: "over_shoulder", emoji: "👀", labelKey: "krea_sb_act_shoulder", fallback: "Glance Over Shoulder", prompt: "pausing mid-stride in the right third of the frame to glance warmly back over her shoulder with subtle wind-tousled hair, shot on 50mm f/1.8" },
    { id: "editorial_85", emoji: "📷", labelKey: "krea_sb_act_closeup", fallback: "Editorial 85mm Close-Up", prompt: "framed off-center in an intimate medium-format 85mm f/2.0 three-quarter portrait with calm natural expression and shallow optical depth" },
    { id: "window_coffee", emoji: "☕", labelKey: "krea_sb_act_window", fallback: "Relaxed Window Pause", prompt: "seated comfortably near the window wrapping both hands around a plain porcelain cup, laughing softly as she glances slightly off-camera, 50mm f/2.0" },
    { id: "silk_motion", emoji: "🌬️", labelKey: "krea_sb_act_motion", fallback: "Wind & Flowing Fabric", prompt: "captured mid-motion at 1/2000s as wind lifts flowing plain silk fabric and stray hair strands across soft directional light, 70mm f/2.2" },
    { id: "macro_sculpture", emoji: "🔬", labelKey: "krea_sb_act_macro", fallback: "Macro Optical Detail", prompt: "captured on a 100mm macro medium-format lens at f/5.6 with generous negative space, crisp optical refraction, tactile micro-textures, and gallery-print tonal precision" }
  ];

  function buildShotBuilderPrompt() {
    const subj = shotSubjects.find((s) => s.id === shotSubjectId) || shotSubjects[0];
    const sett = shotSettings.find((s) => s.id === shotSettingId) || shotSettings[0];
    const act = shotActions.find((a) => a.id === shotActionId) || shotActions[0];
    if (subj.id === "abstract") {
      return `${sett.abstractPrompt}, ${act.id === "macro_sculpture" ? act.prompt : "captured on medium-format lens with deliberate negative space, razor-clean optical reflections, tactile surface imperfections, and museum exhibition clarity"}, zero people, zero text.`;
    }
    const personaLabel = selectedPersonas.length > 0
      ? selectedPersonas.map((p) => p.name).join(" and ")
      : subj.prompt;
    return `Medium-format candid editorial photograph of ${personaLabel}, ${act.prompt}, ${sett.prompt}. Authentic skin texture, natural physical color science, crisp foreground-to-background depth, plain unprinted attire, zero text.`;
  }

  function applyShowcaseCard(card, autoGenerate = false) {
    if (!card) return;
    if (canShowStudioTab && studioTier === "guest_trial" && isSdxlModel(sliders.base_model)) {
      setBaseModel(lastDitModel || "realism", true);
    }
    pushPromptUndo(promptText);
    promptText = card.prompt;
    if (card.aspect && typeof setAspect === "function") {
      try { setAspect(card.aspect); } catch (_) {}
    }
    tick().then(() => {
      resizeTextarea();
      if (autoGenerate && !isGenerating) {
        handleGenerate();
      }
    });
  }

  function applyShotBuilder(autoGenerate = false) {
    if (canShowStudioTab && studioTier === "guest_trial" && isSdxlModel(sliders.base_model)) {
      setBaseModel(lastDitModel || "realism", true);
    }
    pushPromptUndo(promptText);
    promptText = buildShotBuilderPrompt();
    showShotBuilderDrawer = false;
    tick().then(() => {
      resizeTextarea();
      if (autoGenerate && !isGenerating) {
        handleGenerate();
      }
    });
  }

  // Legacy prompt suggestions kept for randomizer compatibility
  const promptSuggestions = studioShowcaseCards.map((c) => c.prompt);

  function resolveDevice() {
    if (foundDevice) return foundDevice;
    const raw = (
      defaultStorage ||
      (typeof localStorage !== "undefined" ? localStorage.getItem("omd_default_storage") : "") ||
      (typeof window !== "undefined" && window.__omdProfile?.defaultStorage) ||
      ""
    ).trim();
    const parsed = parseStoragePath(raw);
    if (parsed.device && !parsed.device.isAiNode) return parsed.device;
    if (parsed.deviceName && parsed.deviceName.toLowerCase() !== "local") {
      const match = deviceRegistry.list().find(
        (d) => d && (
          (d.name && d.name.toLowerCase() === parsed.deviceName.toLowerCase()) ||
          (d.linkId && d.linkId.toLowerCase() === parsed.deviceName.toLowerCase())
        )
      );
      if (match && !match.isAiNode) return match;
    }
    const isOwnedOrLocal = (d) => Boolean(d && !d.isAiNode && (d.local === true || d.isOwner === true));
    if (deviceDrive) {
      const d = deviceRegistry.list().find((x) => x.drive === deviceDrive && !x.isAiNode);
      if (d) return d;
    }
    if (isOwnedOrLocal(targetDevice)) return targetDevice;
    if (targetLinkId) {
      const d = deviceRegistry.get(targetLinkId) || deviceRegistry.getByPrefix(targetLinkId) || deviceRegistry.getByName(targetLinkId);
      if (isOwnedOrLocal(d)) return d;
    }
    const connectedOwnedDev = deviceRegistry.list().find((d) => isOwnedOrLocal(d) && d.drive && (d.drive.isConnected || d.drive.status === "connected"));
    if (connectedOwnedDev) return connectedOwnedDev;
    const local = getLocalDevice();
    if (local) return local;
    if (targetDevice && !targetDevice.isAiNode) return targetDevice;
    return (
      deviceRegistry.list().find((d) => isOwnedOrLocal(d)) ||
      deviceRegistry.list().find((d) => !d.isAiNode) ||
      null
    );
  }

  function getTargetDrive() {
    const resDev = resolveDevice();
    return (
      resDev?.drive ||
      deviceDrive ||
      targetDevice?.drive ||
      (typeof window !== "undefined" && window.currentP2PDrive) ||
      null
    );
  }

  function syncDeviceDriveState(curDrive, curStorageRaw, privMode) {
    if (curDrive !== _studioRuntime.subscribedDrive) {
      if (_studioRuntime.driveCleanup) {
        try { _studioRuntime.driveCleanup(); } catch (_) {}
        _studioRuntime.driveCleanup = null;
      }
      _studioRuntime.subscribedDrive = curDrive;
      if (curDrive) {
        const onStatus = (st) => {
          if (st === "connected" && !_studioRuntime.isDestroyed) {
            if (!items || items.length === 0) loadCreations();
            if (!personas || personas.length === 0) loadPersonas();
          }
        };
        if (typeof curDrive.addStatusListener === "function") {
          curDrive.addStatusListener(onStatus);
          _studioRuntime.driveCleanup = () => {
            if (typeof curDrive.removeStatusListener === "function") {
              curDrive.removeStatusListener(onStatus);
            }
          };
        } else if (typeof curDrive.onStatusChange === "function") {
          const prev = curDrive.onStatusChange;
          curDrive.onStatusChange = (st) => {
            try { prev(st); } catch (_) {}
            onStatus(st);
          };
          _studioRuntime.driveCleanup = () => {
            curDrive.onStatusChange = prev;
          };
        }
      }
    }

    const isConn = !!(curDrive && (curDrive.isConnected || curDrive.status === "connected"));
    const curStorage = curStorageRaw || "";
    const driveChanged = curDrive !== _studioRuntime.lastDriveInstance;
    const storageChanged = curStorage !== _studioRuntime.lastStoragePath;
    const connChanged = isConn !== _studioRuntime.lastDriveConnected;
    if (driveChanged || connChanged || storageChanged) {
      const wasInitialized = _studioRuntime.initialMounted;
      _studioRuntime.lastDriveInstance = curDrive;
      _studioRuntime.lastDriveConnected = isConn;
      _studioRuntime.lastStoragePath = curStorage;
      if (wasInitialized) {
        if (driveChanged || storageChanged) {
          foundDevice = null;
          items = [];
          imageBlobCache = {};
          thumbBlobCache = {};
          if (isConn || privMode || curStorage) {
            loadCreations();
            loadPersonas();
          }
        } else if (connChanged && isConn) {
          // Same drive reconnected after a transient flicker: keep already-loaded gallery & blob cache intact!
          if ((!items || items.length === 0) && !isLoadingFiles) {
            loadCreations();
          }
          if (!personas || personas.length === 0) {
            loadPersonas();
          }
        }
      }
    }
  }

  $: syncDeviceDriveState(deviceDrive, defaultStorage, isPrivateMode);

  async function ensureFolderRecursive(drive, folder) {
    if (!drive) return;
    try {
      if (typeof drive.issueConsent === "function") {
        await drive.issueConsent(folder, { writable: true }).catch(() => {});
      }
      const parts = folder.split("/").filter(Boolean);
      let cur = "";
      for (const seg of parts) {
        cur += "/" + seg;
        if (typeof drive.homeMkDir === "function") {
          await drive.homeMkDir(cur).catch(() => {});
        } else if (typeof drive.mkDir === "function") {
          await drive.mkDir(cur).catch(() => {});
        } else if (typeof drive.mkdir === "function") {
          await drive.mkdir(cur).catch(() => {});
        }
      }
    } catch (_) {}
  }

  const ensureFolder = ensureFolderRecursive;

  async function writeDriveFile(drive, filePath, b64Data) {
    if (!drive || !filePath) return;
    try {
      if (typeof drive.writeFileChunked === "function") {
        await drive.writeFileChunked(filePath, b64Data, 32768);
      } else if (typeof drive.homeWrite === "function") {
        await drive.homeWrite(filePath, b64Data);
      } else if (typeof drive.putFile === "function") {
        await drive.putFile(filePath, b64Data, { encoding: "base64" });
      }
    } catch (e) {
      console.warn("[KreaStudio] writeDriveFile failed:", filePath, e);
    }
  }

  async function writeDriveText(drive, filePath, text) {
    if (!drive || !filePath) return;
    try {
      const b64 = btoa(unescape(encodeURIComponent(text)));
      await writeDriveFile(drive, filePath, b64);
    } catch (e) {
      console.warn("[KreaStudio] writeDriveText failed:", filePath, e);
    }
  }

  async function readDriveText(drive, filePath) {
    if (!drive || !filePath) return null;
    try {
      if (typeof drive.getFileContent === "function") {
        const blob = await drive.getFileContent(filePath);
        if (blob && typeof blob.text === "function") {
          return await blob.text();
        }
      } else if (typeof drive.getFile === "function") {
        const c = await drive.getFile(filePath);
        return typeof c === "string" ? c : JSON.stringify(c);
      }
    } catch (_) {}
    return null;
  }

  function guessImageMime(filePath, currentType = "") {
    if (currentType && currentType.startsWith("image/")) return currentType;
    const lower = String(filePath || "").toLowerCase();
    if (lower.endsWith(".jpg") || lower.endsWith(".jpeg")) return "image/jpeg";
    if (lower.endsWith(".webp")) return "image/webp";
    if (lower.endsWith(".gif")) return "image/gif";
    return "image/png";
  }

  async function readDriveBlobAsDataUrl(drive, filePath) {
    if (!drive || !filePath) return null;
    try {
      if (typeof drive.getFileContent === "function") {
        const rawBlob = await drive.getFileContent(filePath);
        if (rawBlob && rawBlob.size > 0) {
          const mime = guessImageMime(filePath, rawBlob.type);
          const blob = rawBlob.type === mime ? rawBlob : new Blob([rawBlob], { type: mime });
          return await new Promise((resolve) => {
            const reader = new FileReader();
            reader.onloadend = () => resolve(reader.result || null);
            reader.onerror = () => resolve(null);
            reader.readAsDataURL(blob);
          });
        }
      }
    } catch (_) {}
    return null;
  }

  function getBaseStorage() {
    let raw = (
      defaultStorage ||
      (typeof localStorage !== "undefined" ? localStorage.getItem("omd_default_storage") : "") ||
      (typeof window !== "undefined" && window.__omdProfile?.defaultStorage) ||
      DEFAULT_STORAGE_PATH ||
      "/Data"
    ).trim();

    const parsed = (parseStoragePath && parseStoragePath(raw)) || {};
    let clean = (parsed.folder || parsed.subpath || raw || "").replace(/^\/+|\/+$/g, "");

    const knownUsers = [
      userName,
      typeof window !== "undefined" && window.__omdProfile?.user,
      typeof window !== "undefined" && window.__omdProfile?.name
    ].filter(Boolean);

    for (const u of knownUsers) {
      const uLower = u.toLowerCase();
      if (clean.toLowerCase() === uLower) {
        clean = (DEFAULT_STORAGE_PATH || "/Data").replace(/^\/+/, "");
        break;
      } else if (clean.toLowerCase().startsWith(uLower + "/")) {
        clean = clean.slice(u.length).replace(/^\/+/, "");
      }
    }

    clean = clean.replace(/^(home|Users)\/[^\/]+(\/|$)/i, "").replace(/^\/+|\/+$/g, "");
    clean = clean.replace(/^private\//i, "");
    if (clean.endsWith("/generated")) {
      clean = clean.slice(0, -"/generated".length);
    } else if (clean.endsWith("generated")) {
      clean = clean.slice(0, -"generated".length);
    }
    clean = clean.replace(/^\/+|\/+$/g, "");

    if (!clean) {
      clean = (DEFAULT_STORAGE_PATH || "/Data").replace(/^\/+/, "");
    }
    return clean || "Data";
  }

  function getTargetFolder() {
    const base = getBaseStorage();
    return `/${base}/generated`;
  }

  function getPersonasFolder() {
    const base = getBaseStorage();
    return `/${base}/personas`;
  }

  function getUploadFolder() {
    const base = getBaseStorage();
    return `/${base}/upload`;
  }

  async function attachRefFile(file) {
    if (!file) return;
    if (attachedReferences.length >= maxAttachedRefs) {
      generationError = $_("krea_err_max_refs_dyn", { max: maxAttachedRefs }, `Максимум ${maxAttachedRefs} референса для выбранной модели.`);
      return;
    }
    isUploadingRef = true;
    try {
      const reader = new FileReader();
      const rawDataUrl = await new Promise((resolve, reject) => {
        reader.onload = () => resolve(reader.result);
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      const dataUrl = await downscaleImage(rawDataUrl, 1024);
      const rawName = (file.name && file.name.trim()) ? file.name.trim() : `clipboard_${Date.now()}.png`;
      const cleanName = `ref_${Date.now()}_${rawName.replace(/[^a-zA-Z0-9._-]/g, "_")}`;
      const uploadFolder = getUploadFolder();
      const drive = getTargetDrive();
      if (drive && (drive.isConnected || drive.status === "connected")) {
        try {
          await ensureFolderRecursive(drive, uploadFolder);
          const b64 = dataUrl.includes(",") ? dataUrl.split(",")[1] : dataUrl;
          await writeDriveFile(drive, `${uploadFolder}/${cleanName}`, b64);
        } catch (err) {
          console.warn("[KreaStudio] Error saving uploaded ref to drive:", err);
        }
      }
      attachedReferences = [
        ...attachedReferences,
        {
          id: `ref_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
          name: rawName,
          path: `${uploadFolder}/${cleanName}`,
          preview: dataUrl,
          dataUrl: dataUrl
        }
      ];
    } catch (err) {
      console.error("[KreaStudio] Error reading reference image:", err);
      generationError = $_("krea_err_load_ref", { error: err.message }, `Ошибка загрузки референса: ${err.message}`);
    } finally {
      isUploadingRef = false;
    }
  }

  async function handleRefFileSelected(e) {
    const file = e.target.files?.[0];
    try {
      if (file) await attachRefFile(file);
    } finally {
      if (e.target) e.target.value = "";
    }
  }

  async function handleComposerPaste(e) {
    const items = Array.from(e.clipboardData?.items || []);
    const imgItems = items.filter((it) => it && it.kind === "file" && String(it.type || "").startsWith("image/"));
    if (imgItems.length === 0) return;
    e.preventDefault();
    for (const item of imgItems) {
      if (attachedReferences.length >= maxAttachedRefs) {
        generationError = $_("krea_err_max_refs_dyn", { max: maxAttachedRefs }, `Максимум ${maxAttachedRefs} референса для выбранной модели.`);
        break;
      }
      const blob = item.getAsFile();
      if (!blob) continue;
      const ext = (String(blob.type || "image/png").split("/")[1] || "png").replace(/[^a-z0-9]/gi, "") || "png";
      const fileName = (blob.name && blob.name !== "image.png") ? blob.name : `pasted_${Date.now()}.${ext}`;
      const namedFile = new File([blob], fileName, { type: blob.type || "image/png" });
      await attachRefFile(namedFile);
    }
  }

  function removeReference(idx) {
    attachedReferences = attachedReferences.filter((_, i) => i !== idx);
    activeRefPopoverIdx = null;
  }

  function toggleRefPopover(idx) {
    if (isTurboH3) return;
    if (studioEngineMode !== "sdxl" && studioEngineMode !== "turbo") return;
    if (studioEngineMode === "turbo" && idx !== 0) return;
    if (studioEngineMode === "sdxl" && sdxlRefMode === "inpaint" && idx === 1 && sdxlInpaintTarget !== "person") return;
    activeRefPopoverIdx = activeRefPopoverIdx === idx ? null : idx;
  }

  function resetRefStrengths(mode = "face") {
    if (mode === "inpaint") {
      sliders = { ...sliders, inpaint_denoise: 0.94 };
    } else {
      sliders = { ...sliders, ipadapter_weight: 0.65, face_restore_visibility: 0.30 };
    }
  }

  function swapReferences() {
    if (attachedReferences.length >= 2) {
      attachedReferences = [attachedReferences[1], attachedReferences[0]];
    }
  }

  function getGalleryItemRefIndex(item, refs) {
    if (!item || item.isVideo || !Array.isArray(refs) || refs.length === 0) return -1;
    const itemPath = item.path || "";
    const itemName = item.title || item.name || "";
    return refs.findIndex((r) => {
      if (!r) return false;
      if (itemPath && r.path) return r.path === itemPath;
      return Boolean(itemName && r.name === itemName);
    });
  }

  async function resolveGalleryItemDataUrl(item) {
    let dataUrl = "";
    const drive = getTargetDrive();
    if (item.path && drive && (drive.isConnected || drive.status === "connected")) {
      try {
        dataUrl = await readDriveBlobAsDataUrl(drive, item.path);
      } catch (_) {}
    }
    if (!dataUrl) {
      const fullUrl = getFullImageUrl(item);
      try {
        const fetchFn = (fullUrl.startsWith("/p2p/") || fullUrl.startsWith("blob:"))
          ? (p, opts) => fetch(p, opts)
          : ((httpDrive && typeof httpDrive.fetch === "function")
              ? (p, opts) => httpDrive.fetch(p, opts)
              : (p, opts) => fetch(p, opts));
        const res = await fetchFn(fullUrl);
        if (res.ok) {
          const rawBlob = await res.blob();
          const mime = guessImageMime(item.path || item.name, rawBlob.type);
          const blob = rawBlob.type === mime ? rawBlob : new Blob([rawBlob], { type: mime });
          const reader = new FileReader();
          dataUrl = await new Promise((resolve, reject) => {
            reader.onload = () => resolve(reader.result);
            reader.onerror = reject;
            reader.readAsDataURL(blob);
          });
        }
      } catch (_) {}
    }
    return dataUrl || getFullImageUrl(item);
  }

  async function addGalleryItemAsReference(item) {
    if (!item || item.isVideo) return;
    const existingIdx = getGalleryItemRefIndex(item, attachedReferences);
    if (existingIdx >= 0) {
      removeReference(existingIdx);
      return;
    }
    const name = item.title || item.name || "Gallery image";
    const dataUrl = await resolveGalleryItemDataUrl(item);
    const newRef = {
      id: `ref_gallery_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      name,
      path: item.path || "",
      preview: dataUrl,
      dataUrl
    };
    if (studioEngineMode === "video") {
      setVideoRefMode("subject");
    }
    if (attachedReferences.length >= maxAttachedRefs) {
      attachedReferences = [...attachedReferences.slice(0, maxAttachedRefs - 1), newRef];
    } else {
      attachedReferences = [...attachedReferences, newRef];
    }
  }

  async function resolveGalleryVideoSource(item) {
    if (!item) return "";
    let dataUrl = "";
    const drive = getTargetDrive();
    if (item.path && drive && (drive.isConnected || drive.status === "connected")) {
      try {
        dataUrl = await readDriveBlobAsDataUrl(drive, item.path);
      } catch (_) {}
    }
    if (!dataUrl) {
      const fullUrl = getFullImageUrl(item);
      try {
        const fetchFn = (fullUrl.startsWith("/p2p/") || fullUrl.startsWith("blob:"))
          ? (p, opts) => fetch(p, opts)
          : ((httpDrive && typeof httpDrive.fetch === "function")
              ? (p, opts) => httpDrive.fetch(p, opts)
              : (p, opts) => fetch(p, opts));
        const res = await fetchFn(fullUrl);
        if (res.ok) {
          const rawBlob = await res.blob();
          const blob = rawBlob.type && rawBlob.type.startsWith("video/")
            ? rawBlob
            : new Blob([rawBlob], { type: "video/mp4" });
          const reader = new FileReader();
          dataUrl = await new Promise((resolve, reject) => {
            reader.onload = () => resolve(reader.result);
            reader.onerror = reject;
            reader.readAsDataURL(blob);
          });
        }
      } catch (_) {}
    }
    return dataUrl || item.path || item.url || getFullImageUrl(item);
  }

  async function extendGalleryVideo(item) {
    if (!item || !item.isVideo) return;
    if (!canShowVideoTab) {
      return;
    }
    if (extendingVideoItem && (extendingVideoItem.path === item.path || extendingVideoItem.name === item.name)) {
      extendingVideoItem = null;
      return;
    }
    const videoSource = await resolveGalleryVideoSource(item);
    const posterPreview = item.coverUrl || item.poster || "";
    extendingVideoItem = {
      id: `ext_vid_${Date.now()}`,
      name: item.title || item.name || "H3 Video",
      path: item.path || "",
      duration: item.duration || 5,
      preview: posterPreview,
      videoSource
    };
    switchEngineMode("video");
    // When extending a video, default attached images to Subject/Character (Ref2VA + Tail Guide)
    // so uploading a character portrait introduces them into the scene instead of locking frame_idx=-1 as a static end frame.
    setVideoRefMode("subject");
    activeTab = "gallery";
    await tick();
    if (textareaEl) {
      textareaEl.focus();
      resizeTextarea();
    }
  }

  function clearExtendingVideo() {
    extendingVideoItem = null;
  }

  async function animateGalleryItem(item) {
    if (!item || item.isVideo) return;
    if (!canShowVideoTab) {
      return;
    }

    const existingIdx = getGalleryItemRefIndex(item, attachedReferences);
    if (studioEngineMode === "video" && existingIdx >= 0 && videoRefMode === "keyframe") {
      removeReference(existingIdx);
      return;
    }

    extendingVideoItem = null;
    setVideoRefMode("keyframe");

    const appendSecondKeyframe = studioEngineMode === "video" && attachedReferences.length >= 1;
    const name = item.title || item.name || (appendSecondKeyframe ? "End frame" : "First frame");
    const dataUrl = await resolveGalleryItemDataUrl(item);

    // Auto-detect image aspect ratio to snap videoAspect when picking the primary #1 frame
    if (!appendSecondKeyframe) {
      try {
        const dims = await new Promise((resolve) => {
          const probe = new Image();
          probe.onload = () => resolve({ w: probe.naturalWidth || 0, h: probe.naturalHeight || 0 });
          probe.onerror = () => resolve(null);
          probe.src = dataUrl;
        });
        if (dims && dims.w > 0 && dims.h > 0) {
          const ratio = dims.w / dims.h;
          if (ratio < 0.66) setVideoAspect("768x1344");
          else if (ratio < 0.90) setVideoAspect("864x1152");
          else if (ratio <= 1.12) setVideoAspect("1024x1024");
          else if (ratio <= 1.55) setVideoAspect("1152x864");
          else setVideoAspect("1344x768");
        }
      } catch (_) {}
    }

    const newRef = {
      id: `ref_anim_${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
      name,
      path: item.path || "",
      preview: dataUrl,
      dataUrl
    };

    if (appendSecondKeyframe) {
      attachedReferences = [attachedReferences[0], newRef];
    } else {
      attachedReferences = [newRef];
      switchEngineMode("video");
    }

    activeTab = "gallery";
    await tick();
    if (textareaEl) {
      textareaEl.focus();
      resizeTextarea();
    }
  }

  $: displayFolder = getTargetFolder();

  function applyPersonaRenderPreset(p) {
    if (!p || !p.render_preset || p.render_preset.enabled === false) return;
    const rp = p.render_preset;
    if (Array.isArray(rp.custom_loras) && rp.custom_loras.length > 0) {
      let mergedCustom = [...customCivitaiLoras];
      let addedAny = false;
      for (const cl of rp.custom_loras) {
        if (cl && cl.id && cl.civitai_version_id && !mergedCustom.some((x) => x.id === cl.id)) {
          mergedCustom.push({ ...cl, is_custom: true });
          addedAny = true;
        }
      }
      if (addedAny) {
        customCivitaiLoras = mergedCustom;
        persistCustomCivitaiLoras(customCivitaiLoras);
      }
      if (canImportCivitaiLoras) {
        prefetchCivitaiLoras(rp.custom_loras);
      }
    }
    const nextModel = rp.base_model || sliders.base_model || "realism";
    if (sliders.base_model !== nextModel) {
      setBaseModel(nextModel);
    }
    if (Array.isArray(rp.archetypes)) {
      sliders.archetypes = [...rp.archetypes];
      sliders.archetype = rp.archetypes[0] || null;
      sliders.archetype_weights = { ...(rp.archetype_weights || {}) };
      if (sliders.archetype && sliders.archetype_weights[sliders.archetype] !== undefined) {
        sliders.archetype_strength = sliders.archetype_weights[sliders.archetype];
      }
    }
    if (Array.isArray(rp.styles)) {
      sliders.styles = [...rp.styles];
      sliders.style = rp.styles[0] || "none";
      sliders.style_weights = { ...(rp.style_weights || {}) };
      if (sliders.style !== "none" && sliders.style_weights[sliders.style] !== undefined) {
        sliders.style_strength = sliders.style_weights[sliders.style];
      }
    }
    if (typeof rp.negative_prompt === "string" && rp.negative_prompt) {
      sliders.negative_prompt = rp.negative_prompt;
    }
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function selectPersona(p) {
    if (selectedPersonas.some((x) => x.id === p.id)) {
      selectedPersonas = selectedPersonas.filter((x) => x.id !== p.id);
    } else {
      selectedPersonas = [...selectedPersonas, p];
      if (selectedPersonas.length === 1) {
        applyPersonaRenderPreset(p);
      }
    }
  }

  function removeSelectedPersona(pId) {
    selectedPersonas = selectedPersonas.filter((x) => x.id !== pId);
  }

  function toggleStyle(id, multi = false) {
    if (!sliders.styles) sliders.styles = [];
    if (!sliders.style_weights) sliders.style_weights = {};

    if (!multi) {
      if (sliders.styles.length === 1 && sliders.styles[0] === id) {
        sliders.styles = [];
        sliders.style = "none";
        sliders.style_weights = {};
      } else {
        sliders.styles = [id];
        sliders.style = id;
        const sp = stylePresets.find((s) => s.id === id);
        const str = sp?.strength ?? 0.8;
        sliders.style_weights = { [id]: str };
        sliders.style_strength = str;
      }
    } else {
      if (sliders.styles.includes(id)) {
        sliders.styles = sliders.styles.filter((x) => x !== id);
        delete sliders.style_weights[id];
      } else {
        sliders.styles = [...sliders.styles, id];
        const sp = stylePresets.find((s) => s.id === id);
        if (sp && sp.strength !== undefined && sp.strength !== null) {
          sliders.style_weights[id] = sp.strength;
        }
      }
      sliders.style = sliders.styles[0] || "none";
      if (sliders.styles.length > 0 && sliders.style_weights[sliders.style]) {
        sliders.style_strength = sliders.style_weights[sliders.style];
      }
    }
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function updateStyleWeight(id, val) {
    if (!sliders.style_weights) sliders.style_weights = {};
    sliders.style_weights[id] = val;
    if (sliders.style === id) {
      sliders.style_strength = val;
    }
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function toggleArchetype(id, multi = false) {
    if (!sliders.archetypes) sliders.archetypes = [];
    if (!sliders.archetype_weights) sliders.archetype_weights = {};

    if (!multi) {
      if (sliders.archetypes.length === 1 && sliders.archetypes[0] === id) {
        sliders.archetypes = [];
        sliders.archetype = null;
        sliders.archetype_weights = {};
      } else {
        sliders.archetypes = [id];
        sliders.archetype = id;
        const foundAp = archetypePresets.find((a) => a.id === id);
        const str = foundAp?.strength ?? 0.4;
        sliders.archetype_weights = { [id]: str };
        sliders.archetype_strength = str;
      }
    } else {
      if (sliders.archetypes.includes(id)) {
        sliders.archetypes = sliders.archetypes.filter((x) => x !== id);
        delete sliders.archetype_weights[id];
      } else {
        sliders.archetypes = [...sliders.archetypes, id];
        const foundAp = archetypePresets.find((a) => a.id === id);
        if (foundAp && foundAp.strength !== undefined && foundAp.strength !== null) {
          sliders.archetype_weights[id] = foundAp.strength;
        }
      }
      sliders.archetype = sliders.archetypes[0] || null;
      if (sliders.archetypes.length > 0 && sliders.archetype_weights[sliders.archetype]) {
        sliders.archetype_strength = sliders.archetype_weights[sliders.archetype];
      }
    }
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function updateArchetypeWeight(id, val) {
    if (!sliders.archetype_weights) sliders.archetype_weights = {};
    sliders.archetype_weights[id] = val;
    if (sliders.archetype === id) {
      sliders.archetype_strength = val;
    }
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  function captureStudioSettingsIntoPersonaForm() {
    personaFormPresetEnabled = true;
    personaFormBaseModel = canShowStudioTab ? (sliders.base_model || "realism") : normalizeSdxlModel(sliders.base_model);
    personaFormArchetypes = Array.isArray(sliders.archetypes) ? [...sliders.archetypes.filter(Boolean)] : [];
    personaFormArchetypeWeights = { ...(sliders.archetype_weights || {}) };
    for (const aid of personaFormArchetypes) {
      if (personaFormArchetypeWeights[aid] === undefined) {
        const preset = (effectivePresets.archetypes || []).find((a) => a.id === aid);
        personaFormArchetypeWeights[aid] = preset?.strength ?? 0.8;
      }
    }
    personaFormStyles = Array.isArray(sliders.styles) ? [...sliders.styles.filter((s) => s && s !== "none")] : [];
    personaFormStyleWeights = { ...(sliders.style_weights || {}) };
    for (const sid of personaFormStyles) {
      if (personaFormStyleWeights[sid] === undefined) {
        const preset = (effectivePresets.art_styles || []).find((s) => s.id === sid);
        personaFormStyleWeights[sid] = preset?.strength ?? 0.8;
      }
    }
    personaFormUseFaceRef = personaFormArchetypes.length === 0;
  }

  function togglePersonaFormArchetype(archId) {
    if (personaFormArchetypes.includes(archId)) {
      personaFormArchetypes = personaFormArchetypes.filter((x) => x !== archId);
      const copy = { ...personaFormArchetypeWeights };
      delete copy[archId];
      personaFormArchetypeWeights = copy;
    } else {
      personaFormArchetypes = [...personaFormArchetypes, archId];
      const preset = (effectivePresets.archetypes || []).find((a) => a.id === archId);
      personaFormArchetypeWeights = { ...personaFormArchetypeWeights, [archId]: preset?.strength ?? 0.8 };
      personaFormUseFaceRef = false;
    }
  }

  function togglePersonaFormStyle(styleId) {
    if (personaFormStyles.includes(styleId)) {
      personaFormStyles = personaFormStyles.filter((x) => x !== styleId);
      const copy = { ...personaFormStyleWeights };
      delete copy[styleId];
      personaFormStyleWeights = copy;
    } else {
      personaFormStyles = [...personaFormStyles, styleId];
      const preset = (effectivePresets.art_styles || []).find((s) => s.id === styleId);
      personaFormStyleWeights = { ...personaFormStyleWeights, [styleId]: preset?.strength ?? 0.8 };
    }
  }

  function stopVoicePreview() {
    if (voicePreviewAudio) {
      try {
        voicePreviewAudio.pause();
        voicePreviewAudio.removeAttribute("src");
        voicePreviewAudio.load();
      } catch (_) {}
      voicePreviewAudio = null;
    }
    if (voicePreviewUrl) {
      try { URL.revokeObjectURL(voicePreviewUrl); } catch (_) {}
      voicePreviewUrl = "";
    }
    isPreviewingVoice = false;
  }

  function nodeVoiceFetch(path, opts = {}) {
    return (httpDrive && typeof httpDrive.fetch === "function")
      ? httpDrive.fetch(path, opts)
      : fetch(path, opts);
  }

  async function loadNodeVoicesAndPrefs(personaId = null, existingVoicePrefs = null) {
    if (!isNodeOwner) return;
    isLoadingNodeVoices = true;
    voiceStatusMsg = "";
    voiceDeleteConfirm = false;
    // Hydrate from persona's saved voice_prefs first as immediate fallback
    if (existingVoicePrefs && typeof existingVoicePrefs === "object") {
      if (existingVoicePrefs.engine) personaFormVoiceEngine = existingVoicePrefs.engine;
      if (existingVoicePrefs.language) personaFormVoiceLanguage = existingVoicePrefs.language;
      if (existingVoicePrefs.chatterbox_voice) personaFormChatterboxVoice = existingVoicePrefs.chatterbox_voice;
      if (existingVoicePrefs.kokoro_voice) personaFormKokoroVoice = existingVoicePrefs.kokoro_voice;
      if (existingVoicePrefs.silero_ru_voice) personaFormSileroRuVoice = existingVoicePrefs.silero_ru_voice;
      if (existingVoicePrefs.qwen3_voice) personaFormQwen3Voice = existingVoicePrefs.qwen3_voice;
      if (existingVoicePrefs.voice_prompt) personaFormVoicePrompt = existingVoicePrefs.voice_prompt;
    }
    try {
      const reqs = [nodeVoiceFetch("/ai/voice/api/voices", { method: "GET" })];
      if (personaId) {
        reqs.push(nodeVoiceFetch(`/ai/voice/api/personas/${encodeURIComponent(personaId)}/prefs`, { method: "GET" }));
      }
      const [vRes, pRes] = await Promise.all(reqs);
      if (vRes && vRes.ok) {
        const vd = await vRes.json();
        if (Array.isArray(vd?.voices)) {
          availableNodeVoices = vd.voices;
        }
      }
      if (pRes && pRes.ok) {
        const pd = await pRes.json();
        const pr = pd?.prefs;
        if (pr && typeof pr === "object") {
          if (pr.engine) personaFormVoiceEngine = pr.engine;
          if (pr.language) personaFormVoiceLanguage = pr.language;
          if (pr.chatterbox_voice) personaFormChatterboxVoice = pr.chatterbox_voice;
          if (pr.kokoro_voice) personaFormKokoroVoice = pr.kokoro_voice;
          if (pr.silero_ru_voice) personaFormSileroRuVoice = pr.silero_ru_voice;
          if (pr.qwen3_voice) personaFormQwen3Voice = pr.qwen3_voice;
          if (pr.voice_prompt) personaFormVoicePrompt = pr.voice_prompt;
        }
      }
    } catch (err) {
      console.warn("[KreaStudio] Failed loading node voices/prefs:", err);
    } finally {
      isLoadingNodeVoices = false;
    }
  }

  function handleActivePersonaVoiceChange(newVal) {
    voiceDeleteConfirm = false;
    stopVoicePreview();
    if (personaFormVoiceEngine === "direct") {
      personaFormKokoroVoice = newVal;
    } else if (personaFormVoiceEngine === "direct_qwen3_tts") {
      personaFormQwen3Voice = newVal;
    } else if (personaFormVoiceEngine === "direct_silero_ru") {
      personaFormSileroRuVoice = newVal;
    } else if (personaFormVoiceEngine === "personaplex") {
      personaFormVoicePrompt = newVal;
    } else {
      personaFormChatterboxVoice = newVal;
    }
  }

  async function handleVoiceSampleUpload(ev) {
    if (!isNodeOwner) return;
    const file = ev?.target?.files?.[0];
    if (!file) return;
    isUploadingVoice = true;
    voiceStatusMsg = "";
    voiceStatusType = "info";
    voiceDeleteConfirm = false;
    try {
      const fd = new FormData();
      fd.append("file", file);
      const cleanPersonaLabel = (personaFormName || "").trim().replace(/[^A-Za-z0-9._-]+/g, "_");
      const baseStem = file.name.replace(/\.[^.]+$/, "");
      fd.append("label", cleanPersonaLabel ? `${cleanPersonaLabel}_${baseStem}` : baseStem);
      if (editingPersonaId) fd.append("persona_id", editingPersonaId);

      const res = await nodeVoiceFetch("/ai/voice/api/voices/upload", {
        method: "POST",
        body: fd
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data?.detail || `HTTP ${res.status}`);
      }
      if (Array.isArray(data?.voices)) {
        availableNodeVoices = data.voices;
      }
      if (data?.voice?.id) {
        personaFormChatterboxVoice = data.voice.id;
        if (personaFormVoiceEngine === "direct") {
          personaFormVoiceEngine = "direct_chatterbox";
        }
      }
      voiceStatusType = "success";
      voiceStatusMsg = $_("krea_persona_voice_uploaded", { name: data?.voice?.name || file.name }, `Голос "${data?.voice?.name || file.name}" загружен`);
    } catch (err) {
      console.warn("[KreaStudio] Voice upload error:", err);
      voiceStatusType = "error";
      voiceStatusMsg = $_("krea_persona_voice_upload_err", { error: err?.message || String(err) }, `Ошибка загрузки голоса: ${err?.message || err}`);
    } finally {
      isUploadingVoice = false;
      if (ev?.target) ev.target.value = "";
    }
  }

  async function confirmDeleteSelectedVoice() {
    if (!isNodeOwner || !canDeleteSelectedVoice) return;
    const fname = activePersonaVoiceId.slice("custom:".length);
    voiceDeleteConfirm = false;
    stopVoicePreview();
    voiceStatusMsg = "";
    try {
      const res = await nodeVoiceFetch(`/ai/voice/api/voices/${encodeURIComponent(fname)}`, {
        method: "DELETE"
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data?.detail || `HTTP ${res.status}`);
      }
      if (Array.isArray(data?.voices)) {
        availableNodeVoices = data.voices;
      }
      if (personaFormChatterboxVoice === activePersonaVoiceId) personaFormChatterboxVoice = "default";
      if (personaFormVoicePrompt === activePersonaVoiceId) personaFormVoicePrompt = "NATF2.pt";
      voiceStatusType = "info";
      voiceStatusMsg = $_("krea_persona_voice_deleted", {}, "Пользовательский голос удалён");
    } catch (err) {
      voiceStatusType = "error";
      voiceStatusMsg = err?.message || String(err);
    }
  }

  async function togglePreviewPersonaVoice() {
    if (!isNodeOwner) return;
    if (isPreviewingVoice) {
      stopVoicePreview();
      return;
    }
    if (personaFormVoiceEngine === "personaplex" && !personaFormVoicePrompt.startsWith("custom:")) {
      voiceStatusType = "info";
      voiceStatusMsg = $_("krea_persona_voice_personaplex_hint", {}, "Голоса PersonaPlex звучат непосредственно во время звонка.");
      return;
    }
    isPreviewingVoice = true;
    voiceStatusMsg = "";
    try {
      const pName = (personaFormName || "Companion").trim();
      const isMl = personaFormVoiceEngine === "direct_chatterbox_ml";
      const isSileroRu = personaFormVoiceEngine === "direct_silero_ru";
      const isQwen3 = personaFormVoiceEngine === "direct_qwen3_tts";
      const sampleText = (isMl || isSileroRu || isQwen3)
        ? `Привет! Это ${pName}. Рада слышать твой голос — я на связи, когда будешь готов.`
        : `Hey! It's ${pName}. Nice to hear your voice — ready whenever you are.`;
      const ttsEngine = personaFormVoiceEngine === "direct"
        ? "kokoro"
        : (isQwen3 ? "qwen3_tts" : (isSileroRu ? "silero_ru" : (isMl ? "chatterbox_ml" : "chatterbox")));
      const ttsVoice = personaFormVoiceEngine === "direct"
        ? (personaFormKokoroVoice || "june")
        : (isQwen3
          ? (personaFormQwen3Voice || "vivian")
          : (isSileroRu
            ? (personaFormSileroRuVoice || "xenia")
            : (personaFormVoiceEngine === "personaplex" ? personaFormVoicePrompt : (personaFormChatterboxVoice || "default"))));

      const res = await nodeVoiceFetch("/api/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: sampleText, voice: ttsVoice, engine: ttsEngine })
      });
      if (!res.ok) {
        const errTxt = await res.text().catch(() => `HTTP ${res.status}`);
        throw new Error(errTxt || `HTTP ${res.status}`);
      }
      const blob = await res.blob();
      voicePreviewUrl = URL.createObjectURL(blob);
      const audio = new Audio(voicePreviewUrl);
      voicePreviewAudio = audio;
      audio.onended = () => stopVoicePreview();
      audio.onerror = () => stopVoicePreview();
      await audio.play();
    } catch (err) {
      console.warn("[KreaStudio] Voice preview error:", err);
      voiceStatusType = "error";
      voiceStatusMsg = $_("krea_persona_voice_preview_err", { error: err?.message || String(err) }, `Не удалось воспроизвести пример: ${err?.message || err}`);
      stopVoicePreview();
    }
  }

  function closePersonaModal(saved = false) {
    stopVoicePreview();
    personaLoraDropdownOpen = null;
    showPersonaModal = false;
    dispatch("persona-modal-close", { saved: Boolean(saved) });
  }

  function openCreatePersonaModal() {
    if (userCivitaiMcpApps.length > 0 && civitaiAccounts.length !== userCivitaiMcpApps.length) {
      refreshCivitaiAccounts();
    }
    stopVoicePreview();
    personaModalTab = "profile";
    personaLoraDropdownOpen = null;
    editingPersonaId = null;
    personaFormName = "";
    personaFormAutoName = "";
    personaFormTitle = "";
    personaFormPrompt = "";
    personaFormPersonality = "";
    personaFormLoreTraits = null;
    avatarGenArchetype = "prompt";
    avatarGenError = "";
    showPassportDetails = false;
    personaFormAvatarData = "";
    personaFormAvatarPreview = "";
    personaFormCivitaiAccount = "";
    personaFormVoiceEngine = "direct_chatterbox";
    personaFormVoiceLanguage = "auto";
    personaFormChatterboxVoice = "default";
    personaFormKokoroVoice = "june";
    personaFormVoicePrompt = "NATF2.pt";
    voiceStatusMsg = "";
    voiceDeleteConfirm = false;
    personaFormPresetEnabled = false;
    personaFormBaseModel = canShowStudioTab ? (sliders.base_model || "realism") : normalizeSdxlModel(sliders.base_model);
    personaFormArchetypes = [];
    personaFormArchetypeWeights = {};
    personaFormStyles = [];
    personaFormStyleWeights = {};
    personaFormUseFaceRef = true;
    showPersonaModal = true;
    if (isNodeOwner) {
      loadNodeVoicesAndPrefs(null, null);
    }
  }

  function openEditPersonaModal(p) {
    if (userCivitaiMcpApps.length > 0 && civitaiAccounts.length !== userCivitaiMcpApps.length) {
      refreshCivitaiAccounts();
    }
    stopVoicePreview();
    personaModalTab = "profile";
    personaLoraDropdownOpen = null;
    editingPersonaId = p.id;
    personaFormName = p.name || "";
    personaFormAutoName = "";
    personaFormTitle = p.title || "";
    avatarGenArchetype = p.archetype || (Array.isArray(p.render_preset?.archetypes) && p.render_preset.archetypes[0]) || "prompt";
    avatarGenError = "";
    showPassportDetails = true;
    personaFormPrompt = p.prompt || "";
    personaFormPersonality = p.personality || "";
    personaFormLoreTraits = p.lore_traits && typeof p.lore_traits === "object"
      ? { ...p.lore_traits, interests: Array.isArray(p.lore_traits.interests) ? [...p.lore_traits.interests] : [] }
      : null;
    personaFormAvatarData = p.avatarData || "";
    personaFormAvatarPreview = p.avatar || "";
    personaFormCivitaiAccount = p.civitai_account || "";
    personaFormVoiceEngine = p.voice_prefs?.engine || "direct_chatterbox";
    personaFormVoiceLanguage = p.voice_prefs?.language || "auto";
    personaFormChatterboxVoice = p.voice_prefs?.chatterbox_voice || "default";
    personaFormKokoroVoice = p.voice_prefs?.kokoro_voice || "june";
    personaFormVoicePrompt = p.voice_prefs?.voice_prompt || "NATF2.pt";
    voiceStatusMsg = "";
    voiceDeleteConfirm = false;
    const rp = p.render_preset;
    const isKreaLoraPersona = /krea2|krea_2|krea-2|anima/i.test(String(p.lora || "")) || String(p.engine || "").toLowerCase() === "krea2";
    if (rp && typeof rp === "object") {
      personaFormPresetEnabled = rp.enabled !== false;
      const rawRpBase = rp.base_model || "";
      const effectiveBase = (isKreaLoraPersona && isSdxlModel(rawRpBase)) ? "realism" : (rawRpBase || (isKreaLoraPersona ? "realism" : "sdxl_realistic"));
      personaFormBaseModel = (canShowStudioTab || isKreaLoraPersona) ? (effectiveBase || "realism") : normalizeSdxlModel(effectiveBase || sliders.base_model);
      personaFormArchetypes = Array.isArray(rp.archetypes) ? [...rp.archetypes] : (p.archetype ? [p.archetype] : []);
      personaFormArchetypeWeights = { ...(rp.archetype_weights || {}) };
      personaFormStyles = Array.isArray(rp.styles) ? [...rp.styles] : [];
      personaFormStyleWeights = { ...(rp.style_weights || {}) };
      personaFormUseFaceRef = rp.use_face_ref !== undefined ? Boolean(rp.use_face_ref) : (personaFormArchetypes.length === 0);
    } else if (p.archetype) {
      personaFormPresetEnabled = true;
      personaFormBaseModel = (canShowStudioTab || isKreaLoraPersona) ? "realism" : normalizeSdxlModel(sliders.base_model);
      personaFormArchetypes = [p.archetype];
      personaFormArchetypeWeights = { [p.archetype]: 0.8 };
      personaFormStyles = [];
      personaFormStyleWeights = {};
      personaFormUseFaceRef = false;
    } else {
      personaFormPresetEnabled = false;
      personaFormBaseModel = canShowStudioTab ? (sliders.base_model || "realism") : normalizeSdxlModel(sliders.base_model);
      personaFormArchetypes = [];
      personaFormArchetypeWeights = {};
      personaFormStyles = [];
      personaFormStyleWeights = {};
      personaFormUseFaceRef = true;
    }
    showPersonaModal = true;
    if (isNodeOwner) {
      loadNodeVoicesAndPrefs(p.id, p.voice_prefs || null);
    }
  }

  function openAiPersonaModal() {
    aiFactoryArchetype = aiArchetypes[0]?.id || (canShowStudioTab && studioEngineMode !== "sdxl" ? "alt" : "sdxl_domi");
    aiFactoryStyles = [];
    generatedAiPersona = null;
    showAiFactoryModal = true;
  }

  function downscaleImage(dataUrl, maxDim = 768) {
    return new Promise((resolve) => {
      if (typeof Image === "undefined") {
        resolve(dataUrl);
        return;
      }
      const img = new Image();
      img.onload = () => {
        let w = img.width;
        let h = img.height;
        if (w <= maxDim && h <= maxDim) {
          resolve(dataUrl);
          return;
        }
        if (w > h) {
          h = Math.round((h * maxDim) / w);
          w = maxDim;
        } else {
          w = Math.round((w * maxDim) / h);
          h = maxDim;
        }
        const canvas = document.createElement("canvas");
        canvas.width = w;
        canvas.height = h;
        const ctx = canvas.getContext("2d");
        ctx.drawImage(img, 0, 0, w, h);
        resolve(canvas.toDataURL("image/jpeg", 0.9));
      };
      img.onerror = () => resolve(dataUrl);
      img.src = dataUrl;
    });
  }

  async function handleAvatarUpload(e) {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async (ev) => {
      const rawDataUrl = ev.target.result;
      const dataUrl = await downscaleImage(rawDataUrl, 768);
      personaFormAvatarData = dataUrl;
      personaFormAvatarPreview = dataUrl;
      if (!personaFormPrompt.trim()) {
        await analyzeFaceForPassport(dataUrl);
      }
    };
    reader.readAsDataURL(file);
  }

  async function analyzeFaceForPassport(imgInput) {
    const imgData = imgInput || personaFormAvatarData || personaFormAvatarPreview;
    if (!imgData) {
      alert($_("krea_err_upload_face_first", {}, "Сначала загрузите фотографию лица."));
      return;
    }
    isAnalyzingFace = true;
    try {
      const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
        ? (p, opts) => httpDrive.fetch(p, opts)
        : (p, opts) => fetch(p, opts);

      const res = await fetchFn("/personas/describe-face", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          image: imgData,
          omd_key: omdKey || ""
        })
      });

      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }

      const data = await res.json();
      if (data.prompt) {
        personaFormPrompt = data.prompt;
      }
      if (data.title && !personaFormTitle.trim()) {
        personaFormTitle = data.title;
      }
    } catch (err) {
      console.warn("[KreaStudio] Face vision error:", err);
      alert($_("krea_err_vision_failed", { error: err.message }, `Не удалось распознать черты лица через Vision: ${err.message}`));
    } finally {
      isAnalyzingFace = false;
    }
  }

  const archetypeDefaultPassports = {
    sdxl_judith: "Sleek expressive young woman with blonde hair, bright emerald-green eyes, subtle freckles across nose, sculpted cheekbones, soft natural daylight",
    sdxl_domi: "Charismatic stylish blonde woman with expressive blue eyes, shoulder-length layered hair, confident radiant smile, modern chic outfit",
    sdxl_lana: "Radiant Slavic young woman with copper-auburn wavy hair, expressive green-blue eyes, warm natural beauty, gentle poised expression",
    sdxl_oriana: "Glamorous confident woman with long honey-blonde hair, luminous blue eyes, sculpted facial features, magnetic poised presence",
    sdxl_vera: "Striking elegant woman with vibrant fiery red hair, piercing blue eyes, sharp refined features, confident subtle smile",
    sdxl_bianca: "Edgy poised woman with short platinum-blonde side-swept bob hair, striking blue eyes, refined features, tailored modern attire",
    sdxl_beatrice: "Glamorous European beauty with warm golden-blonde wavy hair, defined arched eyebrows, blue eyes, timeless effortless style",
    sdxl_minerva: "Striking young woman with icy platinum-blonde hair, bright blue eyes, subtle freckles, full sculpted lips, enigmatic aura",
    domi: "DomiK, attractive woman with piercing hazel gaze, shoulder-length stylish layered haircut, confident radiant smile, modern chic outfit, magnetic presence",
    ada: "ada_wong, short sleek black bob hair, elegant crimson silk dress, captivating dark eyes, confident enigmatic expression, cinematic espionage aesthetics",
    brie: "kxbrie woman, blonde wavy hair, sparkling blue eyes, radiant playful smile, sun-kissed natural complexion, stylish casual summer attire",
    tifa: "Stunning athletic martial artist with long waist-length glossy black hair tied in dolphin-tail tip, captivating ruby-red eyes, toned athletic build, iconic white top with suspenders",
    alt: "Young alternative woman with chin-length jet-black hair with vibrant purple streaks, dark winged eyeliner, small silver nose ring, velvet choker, expressive moody gaze",
    influencer: "Stunning 22-year-old lifestyle influencer with long wavy honey-blonde hair, warm hazel eyes, glowing tanned skin, soft natural makeup, charming candid smile",
    business: "Sophisticated modern woman with sleek dark brunette bob, confident warm brown eyes, sharp tailored blazer, intelligent poised expression",
    cyberpunk: "Futuristic young cyber-operative with asymmetrical platinum hair and teal neon tips, glowing optic cyberware around temple, dark techwear jacket",
    anime: "Artistic girl with voluminous pastel pink wavy hair, large luminous violet eyes, playful gentle expression, delicate porcelain skin",
    luna: "Lun4, attractive young woman, sweet and flirtatious gaze, charming smile, alluring presence"
  };

  async function parseNdjsonOrJsonResponse(res) {
    const ct = (res.headers?.get?.("content-type") || "").toLowerCase();
    if (ct.includes("ndjson") && res.body && typeof res.body.getReader === "function") {
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = "";
      let resultObj = null;
      while (true) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let nl;
        while ((nl = buf.indexOf("\n")) !== -1) {
          const line = buf.slice(0, nl).trim();
          buf = buf.slice(nl + 1);
          if (!line) continue;
          try {
            const ev = JSON.parse(line);
            if (ev.type === "result") resultObj = ev.data;
            else if (ev.type === "error") throw new Error(ev.detail || "Generation failed");
          } catch (e) {
            if (e instanceof SyntaxError) continue;
            throw e;
          }
        }
      }
      if (buf.trim()) {
        try {
          const ev = JSON.parse(buf.trim());
          if (ev.type === "result") resultObj = ev.data;
          else if (ev.type === "error") throw new Error(ev.detail || "Generation failed");
        } catch (e) {
          if (!(e instanceof SyntaxError)) throw e;
        }
      }
      if (!resultObj) throw new Error("Empty NDJSON response");
      return resultObj;
    }
    return await res.json();
  }

  async function generateAvatarForPersona() {
    if (isGeneratingAvatar) return;
    avatarGenError = "";
    let cleanPrompt = personaFormPrompt.trim();
    if (!cleanPrompt && avatarGenArchetype && avatarGenArchetype !== "prompt") {
      const archPreset = (effectivePresets.archetypes || []).find(a => a.id === avatarGenArchetype);
      const rawTrigger = (archPreset && archPreset.trigger) ? String(archPreset.trigger).trim() : "";
      cleanPrompt = (rawTrigger && !rawTrigger.startsWith("<"))
        ? rawTrigger
        : (archetypeDefaultPassports[avatarGenArchetype] || rawTrigger || "");
      if (cleanPrompt) {
        personaFormPrompt = cleanPrompt;
      }
    }

    if (!cleanPrompt && avatarGenArchetype === "prompt") {
      avatarGenError = $_("krea_err_fill_passport", {}, "Заполните словесный паспорт персоны или выберите типаж для генерации аватара.");
      return;
    }

    isGeneratingAvatar = true;
    try {
      const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
        ? (p, opts) => httpDrive.fetch(p, opts)
        : (p, opts) => fetch(p, opts);

      const useSdxlAvatar = !canShowStudioTab || String(avatarGenArchetype || "").startsWith("sdxl_") || String(avatarGenArchetype || "").startsWith("civitai_") || isSdxlModel(sliders.base_model);
      let chosenSliders = useSdxlAvatar
        ? {
            base_model: isSdxlModel(personaFormBaseModel) ? personaFormBaseModel : "sdxl_realistic",
            styles: [...personaFormStyles],
            style: personaFormStyles[0] || "none",
            custom_loras: customCivitaiLoras,
            detail: 0.5,
            steps: 7,
            cfg: 1.45
          }
        : { style: "photorealistic", detail: 0.5 };
      if (avatarGenArchetype && avatarGenArchetype !== "prompt") {
        chosenSliders.archetypes = [avatarGenArchetype];
      }

      const mcpPayload = getMcpPayload();
      const res = await fetchFn("/generate/krea2", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "application/x-ndjson" },
        body: JSON.stringify({
          prompt: "close-up headshot avatar portrait, looking directly at camera, soft studio rim light, natural skin detail, crisp sharp focus, stylish modest outfit",
          persona_prompt: cleanPrompt || "",
          sliders: chosenSliders,
          width: 768,
          height: 768,
          steps: useSdxlAvatar ? 7 : 8,
          cfg: useSdxlAvatar ? 1.45 : 1.0,
          omd_key: omdKey || "",
          mcp_keys: mcpPayload,
          settings: { mcp_keys: mcpPayload, content_mode: effectiveContentMode }
        })
      });

      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }

      const data = await parseNdjsonOrJsonResponse(res);
      isGpuWarm = true;
      lastGenFinishedAt = Date.now();
      gpuWarmUntil = lastGenFinishedAt + 290000;
      if (data.url) {
        const imgResp = await fetchFn(data.url);
        if (imgResp.ok) {
          const blob = await imgResp.blob();
          const base64 = await new Promise((resolve) => {
            const reader = new FileReader();
            reader.onloadend = () => resolve(reader.result);
            reader.onerror = () => resolve(null);
            reader.readAsDataURL(blob);
          });
          if (base64) {
            personaFormAvatarPreview = base64;
            personaFormAvatarData = base64;
          }
        }
      }
    } catch (err) {
      console.error("[KreaStudio] Avatar generation error:", err);
      avatarGenError = $_("krea_err_avatar_gen", { error: err.message }, `Ошибка генерации аватара: ${err.message}`);
    } finally {
      isGeneratingAvatar = false;
    }
  }

  function startChatWithPersona(p, e) {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    if (!p) return;
    dispatch("start-persona-chat", { persona: p });
  }

  function startCallWithPersona(p, e) {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    if (!p || !isNodeOwner) return;
    if (typeof window !== "undefined") {
      window.dispatchEvent(new CustomEvent("omd-open-voice-call", {
        detail: {
          persona: p,
          linkId: targetLinkId || targetDevice?.linkId || httpDrive?.targetLinkId || ""
        }
      }));
    }
  }

  async function savePersona(startChatAfter = false) {
    if (!personaFormName.trim() || !personaFormPrompt.trim()) return null;
    const shouldStartChat = startChatAfter === true;
    isSavingPersona = true;
    try {
      const id = editingPersonaId || ("persona_" + Date.now());
      const existingPersona = personas.find((x) => x.id === id) || {};
      const relevantCustomLoras = personaFormPresetEnabled
        ? customCivitaiLoras.filter((cl) => personaFormArchetypes.includes(cl.id) || personaFormStyles.includes(cl.id))
        : [];
      const existingIsKreaLora = /krea2|krea_2|krea-2|anima/i.test(String(existingPersona.lora || ""));
      const resolvedFormBase = (canShowStudioTab || existingIsKreaLora)
        ? ((existingIsKreaLora && isSdxlModel(personaFormBaseModel)) ? "realism" : (personaFormBaseModel || "realism"))
        : normalizeSdxlModel(personaFormBaseModel);
      const resolvedPersonaEngine = personaFormPresetEnabled
        ? (isSdxlModel(resolvedFormBase) ? "sdxl" : (resolvedFormBase === "anima" ? "anima" : "krea2"))
        : (editingPersonaId && existingPersona.engine
            ? existingPersona.engine
            : (canShowStudioTab ? "krea2" : "sdxl"));
      const renderPresetObj = personaFormPresetEnabled
        ? {
            enabled: true,
            engine: resolvedPersonaEngine,
            base_model: resolvedFormBase,
            archetypes: [...personaFormArchetypes],
            archetype_weights: { ...personaFormArchetypeWeights },
            styles: [...personaFormStyles],
            style_weights: { ...personaFormStyleWeights },
            custom_loras: relevantCustomLoras,
            use_face_ref: Boolean(personaFormUseFaceRef)
          }
        : null;
      const primaryArchId = personaFormPresetEnabled && personaFormArchetypes.length > 0
        ? personaFormArchetypes[0]
        : (existingPersona.archetype || "");
      const primaryArchPreset = primaryArchId
        ? (effectivePresets.archetypes || []).find((a) => a.id === primaryArchId)
        : null;

      const voicePrefsObj = isNodeOwner
        ? {
            engine: personaFormVoiceEngine || "direct_chatterbox",
            language: personaFormVoiceLanguage || "auto",
            chatterbox_voice: personaFormChatterboxVoice || "default",
            kokoro_voice: personaFormKokoroVoice || "june",
            silero_ru_voice: personaFormSileroRuVoice || "xenia",
            qwen3_voice: personaFormQwen3Voice || "vivian",
            voice_prompt: personaFormVoicePrompt || "NATF2.pt"
          }
        : (existingPersona.voice_prefs || undefined);

      const pObj = {
        ...existingPersona,
        id,
        name: personaFormName.trim(),
        title: personaFormTitle.trim() || "Character",
        prompt: personaFormPrompt.trim(),
        personality: personaFormPersonality.trim(),
        ...(personaFormLoreTraits ? { lore_traits: personaFormLoreTraits } : {}),
        archetype: primaryArchId,
        lora: primaryArchPreset?.filename || existingPersona.lora || "",
        engine: resolvedPersonaEngine,
        render_preset: renderPresetObj,
        ...(voicePrefsObj ? { voice_prefs: voicePrefsObj } : {}),
        avatar: personaFormAvatarPreview || "",
        avatarData: personaFormAvatarData || "",
        civitai_account: personaFormCivitaiAccount || "",
        createdAt: existingPersona.createdAt || Date.now(),
        updatedAt: Date.now()
      };

      // 1. Первичное и авторитетное хранилище — целевой накопитель пользователя (P2P Drive)
      const drive = getTargetDrive();
      if (drive && (drive.isConnected || drive.status === "connected")) {
        const pFolder = getPersonasFolder();
        await ensureFolderRecursive(drive, pFolder);
        try {
          await writeDriveText(drive, `${pFolder}/${id}.json`, JSON.stringify(pObj, null, 2));
          if (personaFormAvatarData) {
            const b64 = personaFormAvatarData.includes(",") ? personaFormAvatarData.split(",")[1] : personaFormAvatarData;
            await writeDriveFile(drive, `${pFolder}/${id}.png`, b64);
          }
        } catch (err) {
          console.warn("[KreaStudio] Failed saving persona to drive:", err);
        }
      }

      // 2. На AI-ноду сохраняем ТОЛЬКО если пользователь явно выбрал саму ноду как целевой накопитель
      const targetDev = resolveDevice();
      const isAiNodeTarget = Boolean(targetDev && targetDev.isAiNode);
      if (isAiNodeTarget) {
        try {
          const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
            ? (p, opts) => httpDrive.fetch(p, opts)
            : (p, opts) => fetch(p, opts);
          const postPayload = JSON.stringify({ ...pObj, omd_key: omdKey || "", save_local: true });
          const postHeaders = { "Content-Type": "application/json" };
          const res = await fetchFn("/personas", {
            method: "POST",
            headers: postHeaders,
            body: postPayload
          });
          if (res.ok) {
            const resData = await res.json();
            if (resData.persona) {
              if (resData.persona.avatar_url) pObj.avatar_url = resData.persona.avatar_url;
              if (!pObj.avatar && resData.persona.avatar) pObj.avatar = resData.persona.avatar;
            }
          }
        } catch (err) {
          console.warn("[KreaStudio] Error saving persona to AI node:", err);
        }
      }

      // 2b. Для владельца ноды синхронизируем настройки голоса с voice_prefs.json на ноде
      if (isNodeOwner && voicePrefsObj) {
        try {
          await nodeVoiceFetch(`/ai/voice/api/personas/${encodeURIComponent(id)}/prefs`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(voicePrefsObj)
          });
        } catch (err) {
          console.warn("[KreaStudio] Failed syncing persona voice prefs:", err);
        }
      }
      stopVoicePreview();

      const existingIdx = personas.findIndex((x) => x.id === id);
      if (existingIdx !== -1) {
        personas[existingIdx] = pObj;
        personas = [...personas];
      } else {
        personas = [pObj, ...personas];
      }

      if (selectedPersonas.some((x) => x.id === id)) {
        selectedPersonas = selectedPersonas.map((x) => (x.id === id ? pObj : x));
      }

      dispatch("personas-change", { personas });
      if (shouldStartChat) {
        stopVoicePreview();
        personaLoraDropdownOpen = null;
        showPersonaModal = false;
      } else {
        closePersonaModal(true);
      }
      if (shouldStartChat) {
        dispatch("start-persona-chat", { persona: pObj });
      }
      return pObj;
    } catch (err) {
      console.error("[KreaStudio] Error saving persona:", err);
      return null;
    } finally {
      isSavingPersona = false;
    }
  }

  function deletePersona(p, e) {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    deleteConfirmTarget = {
      type: "persona",
      item: p,
      title: $_("delete_persona_title", {}, "Удалить персону"),
      name: p.name || $_("krea_persona", {}, "Персона"),
      subtext: $_("delete_persona_subtext", {}, "Словесный паспорт и аватар персоны будут безвозвратно удалены.")
    };
  }

  async function executeDeletePersona(p) {
    // 1. Удаляем из целевого накопителя (P2P Drive)
    const drive = getTargetDrive();
    if (drive && (drive.isConnected || drive.status === "connected")) {
      const pFolder = getPersonasFolder();
      try {
        if (typeof drive.unlink === "function") {
          await drive.unlink(`${pFolder}/${p.id}.json`).catch(() => {});
          await drive.unlink(`${pFolder}/${p.id}.png`).catch(() => {});
        } else if (typeof drive.removeFile === "function") {
          await drive.removeFile(`${pFolder}/${p.id}.json`).catch(() => {});
          await drive.removeFile(`${pFolder}/${p.id}.png`).catch(() => {});
        } else if (typeof drive.deleteFile === "function") {
          await drive.deleteFile(`${pFolder}/${p.id}.json`).catch(() => {});
          await drive.deleteFile(`${pFolder}/${p.id}.png`).catch(() => {});
        }
      } catch (_) {}
    }

    // 2. С AI-ноды удаляем ТОЛЬКО если она была выбрана как целевой накопитель
    const targetDev = resolveDevice();
    if (targetDev && targetDev.isAiNode) {
      try {
        const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
          ? (p, opts) => httpDrive.fetch(p, opts)
          : (p, opts) => fetch(p, opts);
        await fetchFn(`/personas/${p.id}`, { method: "DELETE" });
      } catch (err) {
        console.warn("[KreaStudio] Error deleting persona via API:", err);
      }
    }

    personas = personas.filter((x) => x.id !== p.id);
    selectedPersonas = selectedPersonas.filter((x) => x.id !== p.id);
    dispatch("personas-change", { personas });
  }

  async function generateAiPersona() {
    isGeneratingAiPersona = true;
    aiFactoryError = "";
    generatedAiPersona = null;
    try {
      const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
        ? (p, opts) => httpDrive.fetch(p, opts)
        : (p, opts) => fetch(p, opts);

      const mcpPayload = getMcpPayload();
      const factoryCustomLoras = customCivitaiLoras.filter(
        (cl) => cl.id === aiFactoryArchetype || aiFactoryStyles.includes(cl.id)
      );
      const res = await fetchFn("/personas/generate", {
        method: "POST",
        headers: { "Content-Type": "application/json", "Accept": "application/x-ndjson" },
        body: JSON.stringify({
          archetype: aiFactoryArchetype,
          styles: aiFactoryStyles,
          base_model: (!canShowStudioTab || studioEngineMode === "sdxl") ? (isSdxlModel(sliders.base_model) ? sliders.base_model : "sdxl_realistic") : (sliders.base_model || "realism"),
          custom_loras: factoryCustomLoras,
          omd_key: omdKey || "",
          mcp_keys: mcpPayload,
          settings: { mcp_keys: mcpPayload, content_mode: effectiveContentMode }
        })
      });

      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }

      const data = await parseNdjsonOrJsonResponse(res);
      if (data && data.avatar) {
        isGpuWarm = true;
        lastGenFinishedAt = Date.now();
        gpuWarmUntil = lastGenFinishedAt + 290000;
      }
      generatedAiPersona = data;
    } catch (err) {
      console.error("[KreaStudio] AI Persona generation error:", err);
      aiFactoryError = $_("krea_err_persona_gen", { error: err.message }, `Ошибка генерации персоны: ${err.message}`);
    } finally {
      isGeneratingAiPersona = false;
    }
  }

  async function saveAiGeneratedPersona(startChatAfter = false) {
    if (!generatedAiPersona) return null;
    const shouldStartChat = startChatAfter === true;
    const aiPresetBase = generatedAiPersona.render_preset?.base_model || "";
    const resolvedAiEngine = generatedAiPersona.engine
      || (aiPresetBase ? (isSdxlModel(aiPresetBase) ? "sdxl" : (aiPresetBase === "anima" ? "anima" : "krea2")) : ((canShowStudioTab && studioEngineMode !== "sdxl") ? "krea2" : "sdxl"));
    const pObj = {
      id: generatedAiPersona.id || ("persona_" + Date.now()),
      name: generatedAiPersona.name,
      title: generatedAiPersona.title,
      prompt: generatedAiPersona.prompt,
      personality: generatedAiPersona.personality || "",
      archetype: generatedAiPersona.archetype || aiFactoryArchetype || "",
      lora: generatedAiPersona.lora || "",
      engine: resolvedAiEngine,
      render_preset: generatedAiPersona.render_preset || null,
      avatar: generatedAiPersona.avatar || "",
      avatarData: generatedAiPersona.avatarData || generatedAiPersona.avatar || "",
      createdAt: Date.now()
    };

    // 1. Первичное сохранение — в целевой накопитель (P2P Drive)
    const drive = getTargetDrive();
    if (drive && (drive.isConnected || drive.status === "connected")) {
      const pFolder = getPersonasFolder();
      await ensureFolderRecursive(drive, pFolder);
      try {
        await writeDriveText(drive, `${pFolder}/${pObj.id}.json`, JSON.stringify(pObj, null, 2));
        if (pObj.avatarData) {
          const b64 = pObj.avatarData.includes(",") ? pObj.avatarData.split(",")[1] : pObj.avatarData;
          await writeDriveFile(drive, `${pFolder}/${pObj.id}.png`, b64);
        }
      } catch (err) {
        console.warn("[KreaStudio] Error saving generated AI persona to drive:", err);
      }
    }

    // 2. На AI-ноду сохраняем ТОЛЬКО если нода выбрана как целевой накопитель
    const targetDev = resolveDevice();
    const isAiNodeTarget = Boolean(targetDev && targetDev.isAiNode);
    if (isAiNodeTarget) {
      try {
        const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
          ? (p, opts) => httpDrive.fetch(p, opts)
          : (p, opts) => fetch(p, opts);
        const postPayload = JSON.stringify({ ...pObj, omd_key: omdKey || "", save_local: true });
        const postHeaders = { "Content-Type": "application/json" };
        const res = await fetchFn("/personas", {
          method: "POST",
          headers: postHeaders,
          body: postPayload
        });
        if (res.ok) {
          const resData = await res.json();
          if (resData.persona) {
            if (resData.persona.avatar_url) pObj.avatar_url = resData.persona.avatar_url;
            if (!pObj.avatar && resData.persona.avatar) pObj.avatar = resData.persona.avatar;
          }
        }
      } catch (err) {
        console.warn("[KreaStudio] Error saving generated persona to AI node:", err);
      }
    }

    personas = [pObj, ...personas];
    selectedPersonas = [pObj, ...selectedPersonas.filter((x) => x.id !== pObj.id)];
    dispatch("personas-change", { personas });
    showAiFactoryModal = false;
    generatedAiPersona = null;
    if (shouldStartChat) {
      dispatch("start-persona-chat", { persona: pObj });
    }
    return pObj;
  }

  async function loadPersonas() {
    let loaded = [];
    const drive = getTargetDrive();
    const pFolder = getPersonasFolder();

    // 1. Сначала загружаем персоны с диска через бэкенд API (/personas)
    try {
      const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
        ? (p, opts) => httpDrive.fetch(p, opts)
        : (p, opts) => fetch(p, opts);
      const res = await fetchFn("/personas");
      if (res.ok) {
        const data = await res.json();
        if (Array.isArray(data.personas) && data.personas.length > 0) {
          loaded = data.personas;
        }
      }
    } catch (err) {
      console.warn("[KreaStudio] Error loading personas from API:", err);
    }

    // 2. Дополняем и синхронизируем из P2P Drive (/${base}/personas)
    if (drive && !drive.isConnected && typeof drive.waitUntilConnected === "function") {
      await drive.waitUntilConnected(2000).catch(() => {});
    }

    if (drive && (drive.isConnected || drive.status === "connected")) {
      await ensureFolderRecursive(drive, pFolder);
      try {
        let files = [];
        if (typeof drive.getFiles === "function") {
          files = await drive.getFiles(pFolder);
        } else if (typeof drive.list === "function") {
          files = await drive.list(pFolder);
        }
        if (Array.isArray(files)) {
          const jsonFiles = files.filter((f) => {
            const name = f.name || f.value || f;
            return typeof name === "string" && name.endsWith(".json") && !name.startsWith(".");
          });
          const drivePersonas = [];
          for (const jf of jsonFiles) {
            const fname = jf.name || jf.value || jf;
            try {
              const text = await readDriveText(drive, `${pFolder}/${fname}`);
              if (text) {
                const pData = JSON.parse(text);
                const baseName = fname.replace(/\.json$/, "");
                const avatarData = await readDriveBlobAsDataUrl(drive, `${pFolder}/${baseName}.png`);
                if (avatarData) {
                  pData.avatar = avatarData;
                  pData.avatarData = avatarData;
                }
                drivePersonas.push(pData);
              }
            } catch (_) {}
          }
          if (drivePersonas.length > 0) {
            const driveIds = new Set(drivePersonas.map((p) => p.id));
            loaded = [...drivePersonas, ...loaded.filter((p) => !driveIds.has(p.id))];
          }
        }
      } catch (_) {}
    }

    personas = loaded;
    // Подгружаем аватары через fetchFn и конвертируем в Data URL (base64) для автономной передачи
    const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
      ? (path, opts) => httpDrive.fetch(path, opts)
      : (path, opts) => fetch(path, opts);
    for (const p of personas) {
      if (p.avatar && (p.avatar.startsWith("/personas/") || p.avatar.startsWith("/assistant/avatar")) && !p.avatar.startsWith("data:")) {
        try {
          const avRes = await fetchFn(p.avatar);
          if (avRes.ok) {
            const blob = await avRes.blob();
            if (blob && blob.size > 0) {
              const reader = new FileReader();
              const b64 = await new Promise((res) => {
                reader.onload = () => res(reader.result);
                reader.onerror = () => res(null);
                reader.readAsDataURL(blob);
              });
              if (b64) {
                p.avatar = b64;
                p.avatarData = b64;
              }
            }
          }
        } catch (_) {}
      }
    }
    personas = [...personas];
    selectedPersonas = getLocalSelectedPersonas(personas);
    dispatch("personas-change", { personas });
  }

  async function loadCreations() {
    const loadSeq = ++_studioRuntime.creationsLoadSeq;
    isLoadingFiles = true;
    const targetFolder = getTargetFolder();
    let rawList = [];
    let effectiveFolder = targetFolder;

    const resDev = resolveDevice();
    let activeDrive = resDev?.drive || deviceDrive;

    if (activeDrive && !activeDrive.isConnected) {
      if (typeof activeDrive.reconnect === "function") {
        await activeDrive.reconnect().catch(() => {});
      } else if (typeof activeDrive.waitUntilConnected === "function") {
        await activeDrive.waitUntilConnected(2000).catch(() => {});
      }
    }

    const rawStorage = (defaultStorage || "").trim();
    const parsedStorage = parseStoragePath(rawStorage);
    const isLocalOpfsDrive = Boolean(
      resDev?.local === true ||
      (activeDrive && typeof activeDrive.sendRPC !== "function" && typeof activeDrive.getFileContent === "function")
    );
    const hasSpecificDevice = !!(
      parsedStorage.deviceName &&
      parsedStorage.deviceName.toLowerCase() !== "local" &&
      !isLocalOpfsDrive &&
      !(parsedStorage.device && parsedStorage.device.local === true)
    );

    // When a specific target device is configured (e.g. /Linux-desktop/Private/OnMyChat),
    // strictly scan ONLY that target folder on that device!
    const candidateFolders = [targetFolder];
    if (!hasSpecificDevice) {
      const cleanBase = getBaseStorage();
      if (cleanBase && !candidateFolders.includes(`/${cleanBase}/generated`)) {
        candidateFolders.push(`/${cleanBase}/generated`);
      }
      if (!candidateFolders.includes("/Private/Data/generated")) {
        candidateFolders.push("/Private/Data/generated");
      }
      if (!candidateFolders.includes("/Data/generated")) {
        candidateFolders.push("/Data/generated");
      }
      if (!candidateFolders.includes("/Private/OnMyChat/generated")) {
        candidateFolders.push("/Private/OnMyChat/generated");
      }
      if (!candidateFolders.includes("/OnMyChat/generated")) {
        candidateFolders.push("/OnMyChat/generated");
      }
      if (!candidateFolders.includes("/Data/generated")) {
        candidateFolders.push("/Data/generated");
      }
      if (!candidateFolders.includes("/generated")) {
        candidateFolders.push("/generated");
      }
    }

    try {
      if (activeDrive && typeof activeDrive.getFiles === "function" && (activeDrive.isConnected || activeDrive.status === "connected")) {
        let retriedReconnect = false;
        for (const cand of candidateFolders) {
          try {
            const devFiles = await activeDrive.getFiles(cand);
            if (Array.isArray(devFiles) && devFiles.length > 0) {
              rawList = devFiles;
              effectiveFolder = cand;
              break;
            }
          } catch (e) {
            const errMsg = String(e?.message || e || "").toLowerCase();
            const isConnErr =
              !activeDrive.isConnected ||
              (activeDrive.dc && activeDrive.dc.readyState !== "open") ||
              /disconnect|closed|timeout|not connected|ice|sctp|channel/.test(errMsg);
            if (isConnErr && !retriedReconnect && !isLocalOpfsDrive && typeof activeDrive.forceReconnect === "function") {
              retriedReconnect = true;
              const ok = await activeDrive.forceReconnect().catch(() => false);
              if (ok) {
                try {
                  const devFiles = await activeDrive.getFiles(cand);
                  if (Array.isArray(devFiles) && devFiles.length > 0) {
                    rawList = devFiles;
                    effectiveFolder = cand;
                    break;
                  }
                } catch (_) {}
              }
            }
          }
        }
      }

      // ONLY if NO specific device was chosen and no files were found, check other owned/local devices or httpDrive
      if (!hasSpecificDevice && (!rawList || rawList.length === 0)) {
        const otherConnected = deviceRegistry.list().filter(
          (d) => d && !d.isAiNode && (d.local === true || d.isOwner === true) && d.drive && (d.drive.isConnected || d.drive.status === "connected") && d.drive !== activeDrive
        );
        for (const dev of otherConnected) {
          for (const cand of candidateFolders) {
            try {
              const devFiles = await dev.drive.getFiles(cand);
              if (Array.isArray(devFiles) && devFiles.length > 0) {
                rawList = devFiles;
                effectiveFolder = cand;
                activeDrive = dev.drive;
                foundDevice = dev;
                break;
              }
            } catch (_) {}
          }
          if (rawList && rawList.length > 0) break;
        }
      }

      const dirItems = (rawList || []).filter((f) => {
        const name = f.name || f.value || "";
        return name && !name.startsWith(".") && (f.isDir || f.type === "folder");
      });
      if (!activeStorySubfolder) {
        storyFolders = dirItems.map((d) => d.name || d.value).sort();
        // Lazily resolve 1 cover thumbnail URL per story subfolder in background
        (async () => {
          const dev = activeDevSegment || getDevSegment();
          for (const sf of storyFolders) {
            if (storyFolderCovers[sf]) continue;
            try {
              const sfPath = `${effectiveFolder}/${sf}`.replace(/\/+/g, "/");
              let sfFiles = [];
              if (activeDrive && typeof activeDrive.getFiles === "function") {
                sfFiles = (await activeDrive.getFiles(sfPath).catch(() => [])) || [];
              }
              const firstImg = sfFiles.find((x) => {
                const nm = x.name || x.value || "";
                return nm && !x.isDir && /\.(jpe?g|png|webp)$/i.test(nm) && !/\.cover\./i.test(nm);
              });
              const firstVid = !firstImg && sfFiles.find((x) => {
                const nm = x.name || x.value || "";
                return nm && !x.isDir && /\.(mp4|webm|mov)$/i.test(nm);
              });
              const coverEntry = firstImg || firstVid;
              if (coverEntry) {
                let isStorySens = Boolean(
                  coverEntry.isSensitive ||
                  coverEntry.sensitive ||
                  hasSensitiveTag(coverEntry) ||
                  hasSensitiveReadmeContent(coverEntry.customAttributes?.description || "")
                );
                if (!isStorySens && activeDrive) {
                  const folderReadmeName = sfFiles?.readmeFile?.name || "";
                  if (folderReadmeName) {
                    const folderMd = await readDriveText(activeDrive, `${sfPath}/${folderReadmeName}`).catch(() => null);
                    if (folderMd && !isHtmlFallbackResponse(folderMd) && hasSensitiveReadmeContent(folderMd)) {
                      isStorySens = true;
                    }
                  }
                  if (!isStorySens) {
                    const cName = coverEntry.name || coverEntry.value || "";
                    const sidecarNm =
                      coverEntry.companionReadmeName ||
                      (coverEntry.hasCompanionReadme ? `${cName.replace(/\.[^/.]+$/, "")}.Readme.md` : "");
                    if (sidecarNm) {
                      const sidecarMd = await readDriveText(activeDrive, `${sfPath}/${sidecarNm}`).catch(() => null);
                      if (sidecarMd && !isHtmlFallbackResponse(sidecarMd) && hasSensitiveReadmeContent(sidecarMd)) {
                        isStorySens = true;
                      }
                    }
                  }
                }
                storyFolderSensitive = { ...storyFolderSensitive, [sf]: isStorySens };
                if (firstImg) {
                  const nm = firstImg.name || firstImg.value;
                  storyFolderCovers = { ...storyFolderCovers, [sf]: `/p2p/${dev}${encodeURI(`${sfPath}/${nm}`)}?resize=true&width=480&height=480` };
                } else if (firstVid) {
                  const nm = (firstVid.name || firstVid.value).replace(/\.[^/.]+$/, ".cover.jpg");
                  storyFolderCovers = { ...storyFolderCovers, [sf]: `/p2p/${dev}${encodeURI(`${sfPath}/${nm}`)}?resize=true&width=480&height=480` };
                }
              }
            } catch (_) {}
          }
        })();
      } else if (activeDrive && typeof activeDrive.getFiles === "function") {
        try {
          const subPath = `${effectiveFolder}/${activeStorySubfolder}`.replace(/\/+/g, "/");
          const subFiles = await activeDrive.getFiles(subPath);
          if (Array.isArray(subFiles)) {
            rawList = subFiles;
            effectiveFolder = subPath;
          }
        } catch (_) {
          rawList = [];
        }
      }
    } catch (err) {
      console.error("[KreaStudio] Error scanning folder:", err);
    }

    const existingReadmeMap = new Map();
    for (const f of rawList || []) {
      const nm = String(f?.name || f?.value || "");
      if (nm && /\.readme\.md$/i.test(nm)) {
        existingReadmeMap.set(nm.toLowerCase(), nm);
      }
    }

    const imageExtRegex = /\.(jpe?g|png|webp|gif|mp4|webm|mov)$/i;
    const imageFiles = (rawList || []).filter((f) => {
      const name = f.name || f.value || "";
      if (!name) return false;
      if (name.startsWith(".") || name === "folder.jpg" || name.endsWith(".cover.jpg") || name.endsWith(".cover.png")) return false;
      return imageExtRegex.test(name) && !f.isDir;
    });

    let localPromptCache = {};
    try {
      localPromptCache = JSON.parse(localStorage.getItem("krea_file_prompts") || "{}");
    } catch (_) {}

    const parsedItems = imageFiles.map((f) => {
      const name = f.name || f.value;
      const cleanPath = `${effectiveFolder}/${name}`.replace(/\/+/g, "/");
      const isVid = videoExtRegex.test(name);
      const readmeBaseLower = (name.replace(/\.[^/.]+$/, "") + ".readme.md").toLowerCase();
      const readmeFullLower = (name + ".readme.md").toLowerCase();
      const companionReadmeName =
        f.companionReadmeName ||
        existingReadmeMap.get(readmeBaseLower) ||
        existingReadmeMap.get(readmeFullLower) ||
        "";
      const hasSidecarReadme = Boolean(f.hasCompanionReadme || companionReadmeName);
      const cachedMeta = sidecarReadmeCache.get(cleanPath) || null;
      const initialSensitive = Boolean(
        cachedMeta?.sensitive ||
        f.isSensitive ||
        f.sensitive ||
        hasSensitiveTag(f) ||
        hasSensitiveReadmeContent(f.customAttributes?.description || "") ||
        hasSensitiveReadmeContent(localPromptCache[name] || "")
      );
      let mtime = getItemTimestamp({ name, date: f.lastModified || f.date || (f.mtime ? f.mtime * 1000 : null) }) || Date.now();
      return {
        id: name,
        name,
        path: cleanPath,
        isVideo: isVid,
        title: cachedMeta?.title || name.replace(/\.[^.]+$/, ""),
        description: cachedMeta?.description || "",
        prompt: cachedMeta?.prompt || localPromptCache[name] || "",
        sensitive: initialSensitive,
        hasSidecarReadme,
        companionReadmeName,
        readmeLoaded: Boolean(cachedMeta || !hasSidecarReadme),
        blobUrl: imageBlobCache[cleanPath] || imageBlobCache[name] || null,
        thumbBlobUrl: thumbBlobCache[cleanPath] || thumbBlobCache[name] || null,
        coverBlobUrl: isVid ? (thumbBlobCache[cleanPath + ":cover"] || null) : null,
        persona: "",
        date: mtime
      };
    });

    if (loadSeq !== _studioRuntime.creationsLoadSeq || _studioRuntime.isDestroyed) return;

    const finalIsLocalOpfs = Boolean(
      activeDrive && typeof activeDrive.sendRPC !== "function" && typeof activeDrive.getFileContent === "function"
    );
    if (finalIsLocalOpfs && parsedItems.length > 0) {
      await Promise.all(parsedItems.map(async (it) => {
        try {
          if (!it.blobUrl) {
            const rawBlob = await activeDrive.getFileContent(it.path);
            if (rawBlob && rawBlob.size > 0) {
              const mime = it.isVideo
                ? (it.name.toLowerCase().endsWith(".webm") ? "video/webm" : "video/mp4")
                : guessImageMime(it.path, rawBlob.type);
              const typedBlob = rawBlob.type === mime ? rawBlob : new Blob([rawBlob], { type: mime });
              const objUrl = URL.createObjectURL(typedBlob);
              it.blobUrl = objUrl;
              if (!it.isVideo) {
                it.thumbBlobUrl = objUrl;
                thumbBlobCache[it.path] = objUrl;
                thumbBlobCache[it.name] = objUrl;
              }
              imageBlobCache[it.path] = objUrl;
              imageBlobCache[it.name] = objUrl;
            }
          }
          if (it.isVideo && !it.coverBlobUrl) {
            const covPath = it.path.replace(/\.[^/.]+$/, "") + ".cover.jpg";
            const covBlob = await activeDrive.getFileContent(covPath).catch(() => null);
            if (covBlob && covBlob.size > 0) {
              const covUrl = URL.createObjectURL(covBlob.type === "image/jpeg" ? covBlob : new Blob([covBlob], { type: "image/jpeg" }));
              it.coverBlobUrl = covUrl;
              thumbBlobCache[it.path + ":cover"] = covUrl;
              thumbBlobCache[it.name + ":cover"] = covUrl;
            }
          }
        } catch (_) {}
      }));
      if (loadSeq !== _studioRuntime.creationsLoadSeq || _studioRuntime.isDestroyed) return;
    }

    // Reset lazy readme queue BEFORE mounting new cards so visible cards observed during tick() are not dropped
    lazyReadmeQueue = [];
    lazyReadmeInFlight.clear();

    items = sortItemsList(parsedItems, sortOrder);
    isLoadingFiles = false;
    dispatch("count-change", items.length);

    if (activeStorySubfolder) {
      for (const it of items) {
        if (it && it.hasSidecarReadme && !it.readmeLoaded) {
          enqueueLazyReadme(it);
        }
      }
    }

    await tick();
    if (loadSeq !== _studioRuntime.creationsLoadSeq || _studioRuntime.isDestroyed) return;
    initLightGallery();
  }

  // In-memory cache of parsed .Readme.md sidecars (keyed by item.path) to avoid re-reading on reload/visibilitychange
  const sidecarReadmeCache = new Map();
  let lazyReadmeQueue = [];
  const lazyReadmeInFlight = new Set();
  let lazyReadmeActiveWorkers = 0;
  let lazyReadmeFlushTimer = null;
  let lazyReadmeFlushTick = 0;
  let lazyReadmeObserver = null;
  const lazyReadmeNodeMap = new WeakMap();

  function resolveItemReadmeLocation(item) {
    const fallbackBase = String(item?.name || "").replace(/\.[^/.]+$/, "") + ".Readme.md";
    const baseName = item?.companionReadmeName || fallbackBase;
    const itemPath = String(item?.path || "");
    const lastSlash = itemPath.lastIndexOf("/");
    const readmePath = lastSlash >= 0
      ? `${itemPath.slice(0, lastSlash + 1)}${baseName}`
      : baseName;
    return { readmePath, baseName };
  }

  function scheduleLazyReadmeFlush() {
    if (lazyReadmeFlushTimer || _studioRuntime.isDestroyed) return;
    lazyReadmeFlushTimer = setTimeout(() => {
      lazyReadmeFlushTimer = null;
      if (!_studioRuntime.isDestroyed) {
        lazyReadmeFlushTick += 1;
        items = [...items];
      }
    }, 80);
  }

  function formatGalleryCardLabel(item) {
    if (!item) return "";
    const rawTitle = String(item.title || "").trim();
    const fallbackName = String(item.name || "").replace(/\.[^/.]+$/, "").trim();
    const stripBooruPrefix = (txt) =>
      String(txt || "")
        .replace(/^(?:\s*\(?\s*(?:score_\d+(?:_up)?(?::[\d.]+)?|masterpiece|best quality|highres|absurdres|newest|very aesthetic|aesthetic|rating_\w+|safe|general)\s*\)?\s*,?\s*)+/i, "")
        .trim();

    if (rawTitle && !isJustFileName(rawTitle, item.name, item.path)) {
      const cleanedTitle = stripBooruPrefix(rawTitle);
      if (cleanedTitle) return cleanedTitle;
    }
    const rawDesc = String(item.description || "").trim();
    if (rawDesc) {
      const cleanedDesc = stripBooruPrefix(rawDesc);
      if (cleanedDesc) return cleanedDesc;
    }
    const rawPrompt = String(item.prompt || "").trim();
    if (rawPrompt) {
      const firstLine = stripBooruPrefix(rawPrompt.split(/\r?\n/)[0] || "");
      if (firstLine) {
        return firstLine.length > 64 ? firstLine.slice(0, 61).trimEnd() + "…" : firstLine;
      }
    }
    // Consistently format raw machine-generated filenames (e.g. KREA_00002_20261124_135516 -> Krea · 13:55)
    const m = fallbackName.match(/^(KREA|SDXL|ANIMA|MUSE|ZIT|H3IMG|H3VID|IMG|VID|COMFY)[_-](?:\d+[_-])?(\d{8})[_-](\d{2})(\d{2})\d{2}/i);
    if (m) {
      const tagMap = {
        KREA: "Krea",
        SDXL: "Express",
        ANIMA: "Anima",
        MUSE: "Muse",
        ZIT: "Z-Image",
        H3IMG: "Studio",
        H3VID: "Video",
        IMG: "Image",
        VID: "Video",
        COMFY: "Studio",
      };
      const label = tagMap[m[1].toUpperCase()] || m[1];
      return `${label} · ${m[3]}:${m[4]}`;
    }
    return fallbackName || rawTitle || "";
  }

  function isHtmlFallbackResponse(txt, contentType = "") {
    const ct = String(contentType || "").toLowerCase();
    if (ct.includes("text/html") || ct.includes("application/xhtml")) return true;
    const sample = String(txt || "").trimStart().slice(0, 512);
    if (!sample) return false;
    if (/^(?:<!doctype\s+html\b|<html\b|<head\b|<meta\b|<script\b)/i.test(sample)) return true;
    if (/<\/head>\s*<body\b/i.test(String(txt || "").slice(0, 4096))) return true;
    return false;
  }

  function applyParsedSidecarToItem(item, txt) {
    if (!item || !txt || isHtmlFallbackResponse(txt)) return false;
    const titleMatch = txt.match(/^#\s*([^\n]+)/);
    const title = titleMatch ? titleMatch[1].trim() : item.title;
    const promptMatch = txt.match(/<!--\s*prompt:\s*([\s\S]*?)-->/i);
    let prompt = promptMatch ? promptMatch[1].trim() : item.prompt;
    const sensitive = hasSensitiveReadmeContent(txt);
    const descText = stripSensitiveHashtags(
      txt.replace(/<!--\s*prompt:[\s\S]*?-->/gi, "").replace(/^#\s*[^\n]+\n+/, "").trim()
    );
    if (!prompt) prompt = descText;
    item.title = title;
    item.prompt = prompt;
    item.description = descText;
    item.sensitive = sensitive;
    item.readmeLoaded = true;
    sidecarReadmeCache.set(item.path, { title, prompt, description: descText, sensitive });
    if (prompt) setBoundedPromptCache(item.name, prompt);
    return true;
  }

  async function loadSingleItemSidecarReadme(item, loadSeq) {
    if (!item || !item.path || item.readmeLoaded || !item.hasSidecarReadme) return;
    const cached = sidecarReadmeCache.get(item.path);
    if (cached) {
      item.title = cached.title || item.title;
      item.prompt = cached.prompt || item.prompt;
      item.description = cached.description || item.description;
      item.sensitive = Boolean(cached.sensitive);
      item.readmeLoaded = true;
      scheduleLazyReadmeFlush();
      return;
    }

    if (!item.prompt && chatStore && typeof chatStore.getPromptForFile === "function") {
      try {
        const cachedPrompt = await chatStore.getPromptForFile(item.name).catch(() => "");
        if (cachedPrompt) {
          item.prompt = cachedPrompt;
          setBoundedPromptCache(item.name, cachedPrompt);
        }
      } catch (_) {}
    }

    const drive = getTargetDrive();
    const { readmePath, baseName } = resolveItemReadmeLocation(item);
    try {
      let txt = "";
      if (drive && (drive.isConnected || drive.status === "connected")) {
        const candidate = await readDriveText(drive, readmePath).catch(() => null);
        if (candidate && !isHtmlFallbackResponse(candidate)) txt = candidate;
      }
      if (!txt && httpDrive && typeof httpDrive.fetch === "function") {
        const resp = await httpDrive.fetch(readmePath).catch(() => null);
        if (resp && resp.ok) {
          const ct = resp.headers?.get?.("content-type") || "";
          const candidate = await resp.text().catch(() => "");
          if (candidate && !isHtmlFallbackResponse(candidate, ct)) txt = candidate;
        }
      }
      if (!txt && typeof window !== "undefined") {
        const resp = await window.fetch(`/generated/${baseName}`).catch(() => null);
        if (resp && resp.ok) {
          const ct = resp.headers?.get?.("content-type") || "";
          const candidate = await resp.text().catch(() => "");
          if (candidate && !isHtmlFallbackResponse(candidate, ct)) txt = candidate;
        }
      }
      if (loadSeq !== _studioRuntime.creationsLoadSeq || _studioRuntime.isDestroyed) return;
      if (txt) {
        applyParsedSidecarToItem(item, txt);
        scheduleLazyReadmeFlush();
      } else {
        item.readmeLoaded = true;
        sidecarReadmeCache.set(item.path, {
          title: item.title,
          prompt: item.prompt,
          description: item.description,
          sensitive: Boolean(item.sensitive),
        });
        scheduleLazyReadmeFlush();
      }
    } catch (_) {
      item.readmeLoaded = true;
      scheduleLazyReadmeFlush();
    }
  }

  function drainLazyReadmeQueue() {
    const MAX_CONCURRENCY = 4;
    const seq = _studioRuntime.creationsLoadSeq;
    while (lazyReadmeActiveWorkers < MAX_CONCURRENCY && lazyReadmeQueue.length > 0) {
      const nextItem = lazyReadmeQueue.shift();
      if (!nextItem || nextItem.readmeLoaded || !nextItem.hasSidecarReadme) continue;
      lazyReadmeActiveWorkers += 1;
      loadSingleItemSidecarReadme(nextItem, seq)
        .finally(() => {
          lazyReadmeInFlight.delete(nextItem.path);
          lazyReadmeActiveWorkers = Math.max(0, lazyReadmeActiveWorkers - 1);
          if (seq === _studioRuntime.creationsLoadSeq && !_studioRuntime.isDestroyed) {
            drainLazyReadmeQueue();
          }
        });
    }
  }

  function enqueueLazyReadme(item) {
    if (!item || !item.path || item.readmeLoaded || !item.hasSidecarReadme) return;
    if (lazyReadmeInFlight.has(item.path)) return;
    lazyReadmeInFlight.add(item.path);
    lazyReadmeQueue.push(item);
    drainLazyReadmeQueue();
  }

  function getSharedLazyReadmeObserver() {
    if (lazyReadmeObserver || typeof IntersectionObserver === "undefined") return lazyReadmeObserver;
    lazyReadmeObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries) {
          if (entry.isIntersecting) {
            const it = lazyReadmeNodeMap.get(entry.target);
            if (it) enqueueLazyReadme(it);
            try { lazyReadmeObserver.unobserve(entry.target); } catch (_) {}
          }
        }
      },
      { root: null, rootMargin: "350px 0px", threshold: 0.01 }
    );
    return lazyReadmeObserver;
  }

  function lazyReadme(node, item) {
    let cur = item;
    const obs = getSharedLazyReadmeObserver();
    const attach = () => {
      if (!cur || cur.readmeLoaded || !cur.hasSidecarReadme) return;
      if (obs) {
        lazyReadmeNodeMap.set(node, cur);
        obs.observe(node);
      } else {
        enqueueLazyReadme(cur);
      }
    };
    attach();
    return {
      update(nextItem) {
        cur = nextItem;
        if (cur && !cur.readmeLoaded && cur.hasSidecarReadme) {
          attach();
        }
      },
      destroy() {
        try { obs && obs.unobserve(node); } catch (_) {}
      }
    };
  }

  function deleteCreation(item, e) {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    deleteConfirmTarget = {
      type: "image",
      item: item,
      title: item?.isVideo ? $_("delete_video", {}, "Удалить видео") : $_("delete_creation", {}, "Удалить изображение"),
      name: item.title || item.name || (item?.isVideo ? $_("krea_video", {}, "Видео") : $_("krea_image", {}, "Изображение")),
      subtext: $_("delete_creation_subtext", {}, "Файл будет безвозвратно удалён из подключенного хранилища.")
    };
  }

  async function executeDeleteCreation(item) {
    try {
      const fullPath = item.path;
      const { readmePath } = resolveItemReadmeLocation(item);
      const coverPath = item.isVideo ? fullPath.replace(/\.[^/.]+$/, "") + ".cover.jpg" : "";
      const drive = getTargetDrive();
      if (drive && typeof drive.removeFile === "function") {
        await drive.removeFile(fullPath, true).catch(() => {});
        await drive.removeFile(readmePath, true).catch(() => {});
        if (coverPath) await drive.removeFile(coverPath, true).catch(() => {});
      } else if (httpDrive && typeof httpDrive.fetch === "function") {
        await httpDrive.fetch(fullPath, { method: "DELETE" }).catch(() => {});
        await httpDrive.fetch(readmePath, { method: "DELETE" }).catch(() => {});
        if (coverPath) await httpDrive.fetch(coverPath, { method: "DELETE" }).catch(() => {});
      }
      if (hoveredVideoId === item.id) {
        hoveredVideoId = null;
        playingVideoId = null;
      }
      items = items.filter((x) => x.id !== item.id);
      dispatch("count-change", items.length);
      const key = item.path || item.name;
      if (imageBlobCache[key]) {
        try { URL.revokeObjectURL(imageBlobCache[key]); } catch (_) {}
        delete imageBlobCache[key];
      }
      if (thumbBlobCache[key]) {
        try { URL.revokeObjectURL(thumbBlobCache[key]); } catch (_) {}
        delete thumbBlobCache[key];
      }
      if (thumbBlobCache[key + ":cover"]) {
        try { URL.revokeObjectURL(thumbBlobCache[key + ":cover"]); } catch (_) {}
        delete thumbBlobCache[key + ":cover"];
      }
    } catch (err) {
      console.warn("[KreaStudio] Failed to delete creation:", err);
    }
  }

  async function executeConfirmDelete() {
    if (!deleteConfirmTarget || isDeletingItem) return;
    const target = deleteConfirmTarget;
    deleteConfirmTarget = null;
    isDeletingItem = true;
    try {
      if (target.type === "persona") {
        await executeDeletePersona(target.item);
      } else if (target.type === "image") {
        await executeDeleteCreation(target.item);
      }
    } catch (err) {
      console.error("[KreaStudio] Deletion error:", err);
    } finally {
      isDeletingItem = false;
    }
  }

  function getDevSegment() {
    const dev = resolveDevice();
    let seg = (dev?.prefix || dev?.linkId || targetLinkId || targetDevice?.linkId || dev?.name || targetDevice?.name || "").trim();
    if (!seg) {
      const first = deviceRegistry.list().find((d) => !d.isAiNode && d.drive && d.drive.isConnected) || deviceRegistry.list().find((d) => !d.isAiNode);
      if (first) {
        seg = first.prefix || first.linkId || "";
      }
    }
    seg = seg.replace(/^\/+|\/+$/g, "");
    return seg || "local";
  }

  $: activeDevSegment = (deviceDrive, targetLinkId, targetDevice, defaultStorage, getDevSegment());

  function getThumbnailUrl(item) {
    if (!item) return "";
    if (item.thumbBlobUrl) return item.thumbBlobUrl;
    if (thumbBlobCache[item.path]) return thumbBlobCache[item.path];
    if (thumbBlobCache[item.name]) return thumbBlobCache[item.name];
    if (item.blobUrl) return item.blobUrl;
    if (imageBlobCache[item.path]) return imageBlobCache[item.path];
    if (imageBlobCache[item.name]) return imageBlobCache[item.name];
    const dev = activeDevSegment || getDevSegment();
    const cleanPath = (item.path || "").startsWith("/") ? item.path : `/${item.path || ""}`;
    return `/p2p/${dev}${encodeURI(cleanPath)}?resize=true&width=480&height=480`;
  }

  function getImmediateMemoryUrl(item, imgCache = imageBlobCache, thCache = thumbBlobCache) {
    if (!item) return "";
    if (item.isVideo) {
      const key = (item.path || item.name || "") + ":cover";
      return item.coverBlobUrl || thCache[key] || thCache[(item.name || "") + ":cover"] || item.thumbBlobUrl || "";
    }
    return (
      item.thumbBlobUrl ||
      thCache[item.path] ||
      thCache[item.name] ||
      item.blobUrl ||
      imgCache[item.path] ||
      imgCache[item.name] ||
      ""
    );
  }

  function lazyLoad(node, src) {
    let currentSrc = src || "";
    let observer = null;
    let intersected = false;
    const isMemoryUrl = (u) => Boolean(u && (u.startsWith("blob:") || u.startsWith("data:")));

    const markLoaded = () => {
      node.classList.add("thumb-loaded");
      if (node.parentElement) {
        node.parentElement.classList.remove("thumb-loading");
        node.parentElement.classList.add("thumb-ready");
      }
    };
    const markLoading = () => {
      node.classList.remove("thumb-loaded");
      if (node.parentElement) {
        node.parentElement.classList.remove("thumb-ready");
        node.parentElement.classList.add("thumb-loading");
      }
    };
    const revealDecoded = () => {
      if (typeof node.decode === "function") {
        node.decode().catch(() => {}).finally(markLoaded);
      } else {
        markLoaded();
      }
    };
    const onLoad = () => revealDecoded();
    node.addEventListener("load", onLoad);

    const show = () => {
      intersected = true;
      if (currentSrc && node.getAttribute("src") !== currentSrc) {
        markLoading();
        node.src = currentSrc;
        if (node.complete && node.naturalWidth > 0) {
          revealDecoded();
        }
      } else if (node.complete && node.naturalWidth > 0 && node.getAttribute("src")) {
        revealDecoded();
      }
    };

    // Load in-memory blob:/data: URLs immediately without waiting on IntersectionObserver
    if (isMemoryUrl(currentSrc) || typeof IntersectionObserver === "undefined") {
      show();
      return {
        update(newSrc) {
          const next = newSrc || "";
          if (next !== currentSrc) {
            currentSrc = next;
            if (currentSrc) show();
          }
        },
        destroy() {
          node.removeEventListener("load", onLoad);
        }
      };
    }

    const root = null; // viewport-based lazy loading
    observer = new IntersectionObserver((entries) => {
      for (const entry of entries) {
        if (entry.isIntersecting) {
          show();
          try { observer.unobserve(node); } catch (_) {}
        }
      }
    }, { root, rootMargin: "150px 0px", threshold: 0.01 });
    observer.observe(node);
    return {
      update(newSrc) {
        const next = newSrc || "";
        if (next !== currentSrc) {
          currentSrc = next;
          if ((intersected || isMemoryUrl(currentSrc)) && currentSrc) {
            try { observer && observer.unobserve(node); } catch (_) {}
            show();
          }
        }
      },
      destroy() {
        node.removeEventListener("load", onLoad);
        try { observer && observer.disconnect(); } catch (_) {}
      }
    };
  }

  function getFullImageUrl(item) {
    if (!item) return "";
    if (item.blobUrl) return item.blobUrl;
    if (imageBlobCache[item.path]) return imageBlobCache[item.path];
    if (imageBlobCache[item.name]) return imageBlobCache[item.name];
    const dev = activeDevSegment || getDevSegment();
    const cleanPath = (item.path || "").startsWith("/") ? item.path : `/${item.path || ""}`;
    return `/p2p/${dev}${encodeURI(cleanPath)}`;
  }

  function getVideoPosterUrl(item) {
    if (!item) return "";
    const key = (item.path || item.name || "") + ":cover";
    if (item.coverBlobUrl) return item.coverBlobUrl;
    if (thumbBlobCache[key]) return thumbBlobCache[key];
    if (item.thumbBlobUrl) return item.thumbBlobUrl;
    const dev = activeDevSegment || getDevSegment();
    const cleanPath = (item.path || "").startsWith("/") ? item.path : `/${item.path || ""}`;
    const coverPath = cleanPath.replace(/\.[^/.]+$/, "") + ".cover.jpg";
    return `/p2p/${dev}${encodeURI(coverPath)}?resize=true&width=480&height=480`;
  }

  function getViewImageUrl(item) {
    if (!item) return "";
    if (item.blobUrl) return item.blobUrl;
    if (imageBlobCache[item.path]) return imageBlobCache[item.path];
    if (imageBlobCache[item.name]) return imageBlobCache[item.name];
    const dev = activeDevSegment || getDevSegment();
    const cleanPath = (item.path || "").startsWith("/") ? item.path : `/${item.path || ""}`;
    if (item.isVideo) return `/p2p/${dev}${encodeURI(cleanPath)}`;
    const vs = getViewerSettings();
    const base = `/p2p/${dev}${encodeURI(cleanPath)}`;
    return vs.downscaleImages ? `${base}?resize=true&width=${vs.scaleTo}&height=${vs.scaleTo}` : base;
  }

  async function fetchImageBlobViaWebRTC(filePath, query = "") {
    const drive = getTargetDrive();
    if (!drive || !drive.isConnected) return null;
    try {
      const lowerFp = String(filePath || "").toLowerCase();
      const fallbackMime = lowerFp.endsWith(".mp4")
        ? "video/mp4"
        : (lowerFp.endsWith(".webm")
            ? "video/webm"
            : (lowerFp.endsWith(".mov")
                ? "video/quicktime"
                : (lowerFp.endsWith(".jpg") || lowerFp.endsWith(".jpeg") ? "image/jpeg" : "image/png")));
      if (typeof drive.sendRPC === "function" && typeof drive.getFileContent === "function") {
        const openRes = await drive.sendRPC("Open", { path: filePath, query });
        if (openRes && openRes.status === "ok" && openRes.result) {
          const totalSize = openRes.result.size || 0;
          const mimeType = openRes.result.mimeType || fallbackMime;
          const rawBlob = await drive.getFileContent(filePath, totalSize, null, 0, query);
          if (rawBlob && rawBlob.size > 0) {
            const typedBlob = new Blob([rawBlob], { type: mimeType });
            return URL.createObjectURL(typedBlob);
          }
        }
      } else if (typeof drive.getFileContent === "function") {
        const rawBlob = await drive.getFileContent(filePath);
        if (rawBlob && rawBlob.size > 0) {
          const mimeType = rawBlob.type && rawBlob.type !== "application/octet-stream" ? rawBlob.type : fallbackMime;
          const typedBlob = rawBlob.type === mimeType ? rawBlob : new Blob([rawBlob], { type: mimeType });
          return URL.createObjectURL(typedBlob);
        }
      }
    } catch (e) {
      console.warn("[KreaStudio] WebRTC fetch blob failed:", filePath, e);
    }
    return null;
  }

  async function fetchLargeImageBlob(fetchFn, url, defaultMime = "") {
    const CHUNK_SIZE = 128 * 1024; // 128 KB safe chunk size for WebRTC SCTP
    const baseHeaders = buildAuthHeaders();
    delete baseHeaders["Content-Type"];

    let offset = 0;
    let totalLength = null;
    let detectedMime = defaultMime;
    const chunks = [];

    while (totalLength === null || offset < totalLength) {
      const end = totalLength !== null ? Math.min(offset + CHUNK_SIZE - 1, totalLength - 1) : offset + CHUNK_SIZE - 1;
      const resp = await fetchFn(url, {
        headers: {
          ...baseHeaders,
          Range: `bytes=${offset}-${end}`
        }
      });
      if (!resp.ok && resp.status !== 206) {
        throw new Error(`Range fetch failed: HTTP ${resp.status}`);
      }

      if (!detectedMime) {
        const ct = (resp.headers.get("Content-Type") || resp.headers.get("content-type") || "").split(";")[0].trim();
        if (ct && ct !== "application/octet-stream" && !ct.includes("application/json") && !ct.includes("text/html")) {
          detectedMime = ct;
        }
      }

      const cr = resp.headers.get("Content-Range") || resp.headers.get("content-range");
      if (cr) {
        const match = /\/(\d+)$/.exec(cr);
        if (match) totalLength = parseInt(match[1], 10);
      }
      const blob = await resp.blob();
      chunks.push(blob);
      offset += blob.size;

      // If server returned 200 OK (full body in a single response without Content-Range), stop immediately
      if (resp.status === 200 && !cr) {
        break;
      }
      if (blob.size === 0 || (totalLength === null && blob.size < CHUNK_SIZE) || (totalLength !== null && offset >= totalLength)) {
        break;
      }
    }

    const lowerUrl = String(url || "").toLowerCase();
    const finalMime = detectedMime || (lowerUrl.includes(".mp4") ? "video/mp4" : (lowerUrl.includes(".jpg") || lowerUrl.includes(".jpeg") ? "image/jpeg" : "image/png"));
    return new Blob(chunks, { type: finalMime });
  }

  // Concurrency limiter for thumbnail fallback fetches so we NEVER flood WebRTC DataChannels
  // with 50-100 simultaneous requests (which causes SCTP abort & reconnect loops).
  const MAX_THUMB_FALLBACK_CONCURRENCY = 4;
  let _activeThumbFallbacks = 0;
  const _thumbFallbackQueue = [];
  function enqueueThumbFallback(taskFn) {
    return new Promise((resolve) => {
      const run = async () => {
        if (_studioRuntime.isDestroyed) { resolve(); return; }
        _activeThumbFallbacks++;
        try {
          await taskFn();
        } catch (_) {
        } finally {
          _activeThumbFallbacks--;
          const next = _thumbFallbackQueue.shift();
          if (next) next();
          resolve();
        }
      };
      if (_activeThumbFallbacks < MAX_THUMB_FALLBACK_CONCURRENCY) {
        run();
      } else {
        _thumbFallbackQueue.push(run);
      }
    });
  }

  async function handleImageError(item, e) {
    if (!item || item._fallbackTried) {
      e?.target?.parentElement?.classList.remove("thumb-loading");
      return;
    }
    if (!e || !e.target || !e.target.src || e.target.src === window.location.href) return;
    item._fallbackTried = true;
    const imgEl = e.target;

    await enqueueThumbFallback(async () => {
      if (_studioRuntime.isDestroyed || (imgEl && !document.body.contains(imgEl))) return;

      // 1. Try reading thumbnail via WebRTC getFileContent (keep separate from full-res blobUrl!)
      const webrtcThumbUrl = await fetchImageBlobViaWebRTC(item.path, "resize=true&width=480&height=480");
      if (webrtcThumbUrl) {
        item.thumbBlobUrl = webrtcThumbUrl;
        thumbBlobCache[item.path] = webrtcThumbUrl;
        thumbBlobCache[item.name] = webrtcThumbUrl;
        if (imgEl) imgEl.src = webrtcThumbUrl;
        return;
      }

      // 1b. Fast resized thumbnail from AI node (/chat/image/{name}?size=480 -> ~25KB JPEG in 1 request)
      // Much faster than downloading full 2-3MB PNGs via WebRTC/homeRead/206 chunks!
      try {
        const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
          ? (p, opts) => httpDrive.fetch(p, opts)
          : (p, opts) => fetch(p, opts);
        const thumbResp = await fetchFn(`/chat/image/${encodeURIComponent(item.name)}?size=480`);
        if (thumbResp && thumbResp.ok) {
          const thumbBlob = await thumbResp.blob();
          if (thumbBlob && thumbBlob.size > 0) {
            const thumbUrl = URL.createObjectURL(thumbBlob);
            item.thumbBlobUrl = thumbUrl;
            thumbBlobCache[item.path] = thumbUrl;
            thumbBlobCache[item.name] = thumbUrl;
            if (imgEl) imgEl.src = thumbUrl;
            return;
          }
        }
      } catch (_) {}

      // 2. Full-res WebRTC fallback if thumbnail endpoints were unavailable
      const webrtcFullUrl = await fetchImageBlobViaWebRTC(item.path, "");
      if (webrtcFullUrl) {
        item.blobUrl = webrtcFullUrl;
        imageBlobCache[item.path] = webrtcFullUrl;
        imageBlobCache[item.name] = webrtcFullUrl;
        if (imgEl) imgEl.src = webrtcFullUrl;
        return;
      }

      // 3. Try reading via drive homeRead
      const drive = getTargetDrive();
      if (drive) {
        try {
          if (typeof drive.homeRead === "function") {
            const b64 = await drive.homeRead(item.path);
            if (b64) {
              item.blobUrl = `data:image/png;base64,${b64}`;
              imageBlobCache[item.path] = item.blobUrl;
              imageBlobCache[item.name] = item.blobUrl;
              if (imgEl) imgEl.src = item.blobUrl;
              return;
            }
          }
        } catch (_) {}
      }

      // 4. Last-resort full-res chunked fallback
      try {
        const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
          ? (p, opts) => httpDrive.fetch(p, opts)
          : (p, opts) => fetch(p, opts);
        const blob = await fetchLargeImageBlob(fetchFn, `/chat/image/${encodeURIComponent(item.name)}`);
        if (blob && blob.size > 0) {
          item.blobUrl = URL.createObjectURL(blob);
          imageBlobCache[item.path] = item.blobUrl;
          imageBlobCache[item.name] = item.blobUrl;
          if (imgEl) imgEl.src = item.blobUrl;
          return;
        }
      } catch (_) {}

      // All fallbacks failed — stop spinner so broken/missing cards stay idle at 0% CPU
      imgEl?.parentElement?.classList.remove("thumb-loading");
    });
  }

  async function handleVideoPosterError(item, e) {
    if (!item || item._posterFallbackTried) {
      e?.target?.parentElement?.classList.remove("thumb-loading");
      return;
    }
    if (!e || !e.target || !e.target.src || e.target.src === window.location.href) return;
    item._posterFallbackTried = true;

    const coverPath = (item.path || "").replace(/\.[^/.]+$/, "") + ".cover.jpg";
    const coverName = (item.name || "").replace(/\.[^/.]+$/, "") + ".cover.jpg";
    const coverKey = (item.path || item.name || "") + ":cover";
    const applyPoster = (url) => {
      item.coverBlobUrl = url;
      thumbBlobCache[coverKey] = url;
      if (e && e.target) e.target.src = url;
    };

    // 1. Try resized .cover.jpg via WebRTC getFileContent, then full .cover.jpg
    const webrtcCoverThumb = await fetchImageBlobViaWebRTC(coverPath, "resize=true&width=480&height=480");
    if (webrtcCoverThumb) {
      applyPoster(webrtcCoverThumb);
      return;
    }
    const webrtcCoverFull = await fetchImageBlobViaWebRTC(coverPath, "");
    if (webrtcCoverFull) {
      applyPoster(webrtcCoverFull);
      return;
    }

    // 2. Fallback to OnMyDisk's native P2P video frame extractor (?poster) for external .mp4 files
    const webrtcNativePoster = await fetchImageBlobViaWebRTC(item.path, "poster");
    if (webrtcNativePoster) {
      applyPoster(webrtcNativePoster);
      return;
    }

    // 3. Try reading .cover.jpg via drive.homeRead
    const drive = getTargetDrive();
    if (drive && typeof drive.homeRead === "function") {
      try {
        const b64 = await drive.homeRead(coverPath);
        if (b64) {
          applyPoster(`data:image/jpeg;base64,${b64}`);
          return;
        }
      } catch (_) {}
    }

    // 4. Ephemeral /chat/image/{coverName} fallback
    try {
      const fetchFn = (httpDrive && typeof httpDrive.fetch === "function")
        ? (p, opts) => httpDrive.fetch(p, opts)
        : (p, opts) => fetch(p, opts);
      const blob = await fetchLargeImageBlob(fetchFn, `/chat/image/${encodeURIComponent(coverName)}?size=480`, "image/jpeg");
      if (blob && blob.size > 0 && String(blob.type || "").startsWith("image/")) {
        applyPoster(URL.createObjectURL(blob));
        return;
      }
    } catch (_) {}

    e?.target?.parentElement?.classList.remove("thumb-loading");
  }

  async function handleVideoPreviewError(item, e) {
    if (!item || item._videoPreviewFallbackTried) return;
    item._videoPreviewFallbackTried = true;
    const webrtcVideoUrl = await fetchImageBlobViaWebRTC(item.path, "");
    if (webrtcVideoUrl) {
      item.blobUrl = webrtcVideoUrl;
      imageBlobCache[item.path] = webrtcVideoUrl;
      imageBlobCache[item.name] = webrtcVideoUrl;
      if (e && e.target && hoveredVideoId === item.id) {
        e.target.src = webrtcVideoUrl;
        e.target.play().catch(() => {});
      }
    }
  }

  function buildDevicePush() {
    try {
      const storage = (defaultStorage || "").trim();
      const parsed = parseStoragePath(storage);
      let targetDev = parsed.device || resolveDevice() || targetDevice || null;
      if ((!targetDev || targetDev.local) && parsed.deviceName && parsed.deviceName.toLowerCase() !== "local") {
        const found = deviceRegistry.getByName(parsed.deviceName) ||
                      deviceRegistry.getByPrefix(parsed.deviceName) ||
                      deviceRegistry.get(parsed.deviceName);
        if (found) targetDev = found;
      }

      const aiNodeId = targetLinkId || (targetDevice && targetDevice.isAiNode ? targetDevice.linkId : "") || httpDrive?.targetLinkId || "";
      const server = getClientDeviceServer();
      let linkId = targetDev?.linkId || server?.linkId || getOrCreateLocalLinkId();
      if (linkId === parsed.deviceName || linkId === "local" || linkId === "This Device") {
        linkId = server?.linkId || getOrCreateLocalLinkId();
      }
      if (!linkId || (aiNodeId && linkId.toLowerCase() === aiNodeId.toLowerCase())) {
        return null;
      }
      const folder = getTargetFolder().replace(/^\/+/, "");
      if (!folder) return null;
      const grant = issueConsent(folder, { writable: true, openWindow: false });
      if (!grant?.token) return null;
      const didPub = (typeof window !== "undefined" && (window.identity?.mainPub || window.identity?.pair?.pub)) || "";
      return { linkId, consentToken: grant.token, folder, didPub };
    } catch (e) {
      console.warn("[KreaStudio] buildDevicePush error:", e);
      return null;
    }
  }

  const CIVITAI_URL_REGEX = /https?:\/\/(?:www\.)?civitai\.(?:com|red)\/(?:images|posts)\/\d+/i;

  function applyImportedSettings(applied) {
    if (!applied || typeof applied !== "object") return;
    if (Array.isArray(applied.custom_loras) && applied.custom_loras.length > 0 && canImportCivitaiLoras) {
      let mergedCustom = [...customCivitaiLoras];
      let changedCustom = false;
      for (const cl of applied.custom_loras) {
        if (!cl || !cl.id || !cl.civitai_version_id) continue;
        const idx = mergedCustom.findIndex((x) => x.id === cl.id);
        if (idx === -1) {
          mergedCustom = [{ ...cl, is_custom: true }, ...mergedCustom];
          changedCustom = true;
        } else {
          const prev = mergedCustom[idx];
          const updated = {
            ...prev,
            name: (cl.name && !String(cl.name).startsWith("LoRA ")) ? cl.name : (prev.name || cl.name),
            civitai_name: (cl.civitai_name && !String(cl.civitai_name).startsWith("LoRA ")) ? cl.civitai_name : (prev.civitai_name || cl.civitai_name),
            civitai_model_id: cl.civitai_model_id || prev.civitai_model_id || "",
            description: cl.description || prev.description || `${cl.base_model || prev.base_model || "SDXL"} LoRA`,
            image_url: cl.image_url || prev.image_url || "",
            base_model: cl.base_model || prev.base_model || "",
            strength: cl.strength !== undefined ? cl.strength : prev.strength,
          };
          if (JSON.stringify(updated) !== JSON.stringify(prev)) {
            mergedCustom[idx] = updated;
            changedCustom = true;
          }
        }
      }
      if (changedCustom) {
        customCivitaiLoras = mergedCustom;
        persistCustomCivitaiLoras(customCivitaiLoras);
      }
      prefetchCivitaiLoras(applied.custom_loras);
    }
    if (applied.base_model) {
      const normModel = isSdxlModel(applied.base_model) ? normalizeSdxlModel(applied.base_model) : applied.base_model;
      if (isSdxlModel(normModel)) lastSdxlModel = normModel;
      else lastDitModel = normModel;
      _studioRuntime.prevBaseModel = normModel;
      sliders.base_model = normModel;
    }
    if (Array.isArray(applied.styles)) {
      sliders.styles = applied.styles.filter((x) => x && x !== "none" && !SDXL_BASE_MODELS.includes(x));
      sliders.style = sliders.styles[0] || "none";
      sliders.style_weights = (applied.style_weights && typeof applied.style_weights === "object")
        ? { ...applied.style_weights }
        : {};
      if (sliders.styles.length > 0 && sliders.style_weights[sliders.style] !== undefined) {
        sliders.style_strength = sliders.style_weights[sliders.style];
      }
    }
    if (Array.isArray(applied.archetypes)) {
      sliders.archetypes = applied.archetypes.filter(Boolean);
      sliders.archetype = sliders.archetypes[0] || null;
      sliders.archetype_weights = (applied.archetype_weights && typeof applied.archetype_weights === "object")
        ? { ...applied.archetype_weights }
        : {};
      if (sliders.archetypes.length > 0 && sliders.archetype_weights[sliders.archetype] !== undefined) {
        sliders.archetype_strength = sliders.archetype_weights[sliders.archetype];
      }
    }
    if (typeof applied.steps === "number" && applied.steps > 0) {
      sliders.steps = applied.steps;
    }
    if (typeof applied.cfg === "number" && applied.cfg > 0) {
      sliders.cfg = applied.cfg;
    }
    if (typeof applied.sampler === "string" && applied.sampler.trim()) {
      sliders.sampler = applied.sampler.trim();
    }
    if (typeof applied.negative_prompt === "string" && applied.negative_prompt.trim()) {
      sliders.negative_prompt = applied.negative_prompt.trim();
    }
    if (applied.aspect) {
      sliders.aspect = applied.aspect;
    }
    sliders = { ...sliders };
    saveLocalSliders(sliders);
  }

  async function runGeneration(overrideOpts = null) {
    const isOverride = overrideOpts && typeof overrideOpts === "object" && !(overrideOpts instanceof Event);
    const effectiveBaseModel = (isOverride && overrideOpts.base_model) ? String(overrideOpts.base_model) : sliders.base_model;
    const isVideoGen = isVideoModel(effectiveBaseModel);
    const isExtendingVideo = isVideoGen && Boolean(extendingVideoItem && extendingVideoItem.videoSource);
    const overrideRefs = (isOverride && Array.isArray(overrideOpts.reference_images) && overrideOpts.reference_images.length > 0)
      ? overrideOpts.reference_images
      : null;
    const effectiveVideoRefMode = (isOverride && overrideOpts.video_ref_mode) ? String(overrideOpts.video_ref_mode) : videoRefMode;
    const effectiveVideoDuration = (isOverride && overrideOpts.duration) ? Number(overrideOpts.duration) : videoDuration;
    const effectiveVideoQuality = (isOverride && overrideOpts.quality) ? String(overrideOpts.quality) : videoQuality;
    let cleanPrompt = isOverride && typeof overrideOpts.prompt === "string"
      ? overrideOpts.prompt.trim()
      : promptText.trim();
    const refCount = overrideRefs ? overrideRefs.length : attachedReferences.length;
    const isKreaRefSwapReady = Boolean(
      !isVideoGen &&
      refCount === 1 &&
      sliders.ref_pose_mode === "swap_face" &&
      ((Array.isArray(sliders.archetypes) && sliders.archetypes.filter(Boolean).length > 0) || selectedPersonas.length > 0)
    );
    if (!cleanPrompt && isVideoGen && !isExtendingVideo && refCount > 0) {
      cleanPrompt = refCount >= 2 && effectiveVideoRefMode === "keyframe"
        ? "<Picture 1> smoothly transitions into <Picture 2> with natural cinematic movement, fluid camera motion, and realistic lighting.\nAudio: Natural ambient environmental atmosphere and subtle realistic foley in crisp stereo."
        : "<Picture 1> comes alive with natural subtle movement, gentle breathing, realistic camera micro-motion, and cinematic lighting.\nAudio: Natural ambient room tone and subtle realistic environmental foley in crisp stereo.";
    }
    if (!cleanPrompt && selectedPersonas.length === 0 && !isExtendingVideo && !overrideRefs && !isKreaRefSwapReady) return null;
    if (mediaGenDisabled) {
      generationError = $_("strata_media_gen_disabled", {}, "Image & video generation is paused while Strata MoE is active on the GPU. Browsing your gallery remains available.");
      return null;
    }
    if (isGenerating) return null;

    generationError = "";
    const cloudPermitted = isVideoGen ? canShowVideoTab : canShowStudioTab;
    if (!isSdxlModel(effectiveBaseModel) && (!effectiveKreaSupported || (statusLoadedOnce && !cloudPermitted))) {
      if (sdxlSupported !== false) {
        setBaseModel(lastSdxlModel || "sdxl_realistic", true);
      }
      return null;
    }

    // Auto-extract if user pasted a CivitAI image/post URL directly into the main composer
    if (!isOverride && canShowDirector && CIVITAI_URL_REGEX.test(cleanPrompt)) {
      isDirectorThinking = true;
      try {
        const fetchFnPre = getKreaFetch();
        const mcpPayloadPre = getMcpPayload();
        const preRes = await fetchFnPre("/krea/director/prompt", {
          method: "POST",
          headers: buildAuthHeaders(),
          body: JSON.stringify({
            omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
            instruction: cleanPrompt,
            current_prompt: "",
            base_model: sliders.base_model || "realism",
            persona_name: selectedPersonas.map((p) => p.name).join(", "),
            persona_prompt: selectedPersonas.map((p) => p.prompt || p.passport || "").join("; "),
            warmup_gpu: !isSdxlModel(sliders.base_model),
            mcp_keys: mcpPayloadPre,
            settings: {
              platform: getClientPlatform(),
              language: $locale || "ru",
              content_mode: effectiveContentMode,
              mcp_keys: mcpPayloadPre,
              ...getClientHordeSettings()
            }
          })
        });
        if (!preRes || !preRes.ok) {
          let errMsg = preRes ? `HTTP ${preRes.status}` : $_("krea_err_no_response", {}, "No response from server");
          if (preRes) {
            try {
              const ed = await preRes.json();
              errMsg = ed.detail || ed.error || errMsg;
            } catch (_) {}
          }
          generationError = sanitizeExternalCheckoutText(errMsg);
          return null;
        }
        const preData = await preRes.json();
        if (preData && preData.applied_settings) {
          applyImportedSettings(preData.applied_settings);
        }
        if (preData && preData.prompt) {
          pushPromptUndo(promptText);
          promptText = preData.prompt.trim();
          cleanPrompt = promptText;
          await tick();
          resizeTextarea();
        }
      } catch (preErr) {
        generationError = sanitizeExternalCheckoutText(preErr.message || String(preErr));
        return null;
      } finally {
        isDirectorThinking = false;
      }
    }

    const targetSubfolder = isOverride && overrideOpts.subfolder ? String(overrideOpts.subfolder).trim() : "";
    const targetPrefix = isOverride && overrideOpts.filenamePrefix ? String(overrideOpts.filenamePrefix).trim() : "";
    const customTitle = isOverride && overrideOpts.customTitle ? String(overrideOpts.customTitle).trim() : "";
    const customDescription = isOverride && overrideOpts.customDescription ? String(overrideOpts.customDescription).trim() : "";
    const chosenAspect = (isOverride && overrideOpts.aspect)
      ? overrideOpts.aspect
      : (isVideoGen ? videoAspect : sliders.aspect);

    // Save prompt to history
    if (cleanPrompt) {
      if (chatStore && typeof chatStore.savePrompt === "function") {
        chatStore.savePrompt(cleanPrompt, sliders.style || "krea").catch(() => {});
      }
      const newEntry = {
        id: "p_" + Date.now(),
        text: cleanPrompt,
        style: sliders.style || "krea",
        lastUsed: new Date().toISOString()
      };
      recentPrompts = [newEntry, ...recentPrompts.filter((x) => (x.text || x.prompt || x) !== cleanPrompt)].slice(0, 50);
      try {
        localStorage.setItem("krea_recent_prompts", JSON.stringify(recentPrompts));
      } catch (_) {}
    }

    isGenerating = true;
    generatingPrompt = cleanPrompt || selectedPersonas.map((p) => p.name).join(", ");
    generatingPersona = selectedPersonas.map((p) => p.name).join(", ");
    
    const isLocalSdxlGen = isSdxlModel(effectiveBaseModel);
    const now = Date.now();
    const warm = gpuWarmUntil > now;
    isGpuWarm = warm;
    // Local SDXL has no cloud GPU wakeup — start directly in "generating"
    generatingStage = isLocalSdxlGen ? "generating" : "warming";
    warmingPhase = isLocalSdxlGen ? "loading_models" : (warm ? "loading_models" : "booting");
    generatingPassLabel = "";
    generatingStep = 0;
    generatingTotalSteps = 0;

    activeTab = "gallery";
    generationElapsed = 0;
    const t0 = Date.now();
    generationTimer = setInterval(() => {
      generationElapsed = ((Date.now() - t0) / 1000).toFixed(1);
    }, 100);

    const [wStr, hStr] = String(chosenAspect || "864x1152").split("x");
    const width = parseInt(wStr, 10) || 896;
    const height = parseInt(hStr, 10) || 1152;

    // Собираем референсные изображения (override из сториборда, вручную прикрепленные или Face Lock персоны)
    const resolvedRefImages = [];
    if (overrideRefs) {
      for (const r of overrideRefs) {
        if (r && typeof r === "string") resolvedRefImages.push(r);
      }
    } else if (attachedReferences.length > 0 && !isLocalSdxlGen) {
      for (const r of attachedReferences) {
        const d = r.dataUrl || r.preview;
        if (d && typeof d === "string") resolvedRefImages.push(d);
      }
    } else if (selectedPersonas.length > 0) {
      for (const sp of selectedPersonas) {
        if (sp.render_preset && sp.render_preset.enabled !== false && sp.render_preset.use_face_ref === true) {
          const avRef = sp.avatarData || (typeof sp.avatar === "string" && sp.avatar.startsWith("data:") ? sp.avatar : "");
          if (avRef && resolvedRefImages.length < 2) {
            resolvedRefImages.push(avRef);
          }
        }
      }
    }

    const targetDev = resolveDevice();
    const targetDriveForSave = getTargetDrive();
    const isAiNodeTarget = Boolean(targetDev && targetDev.isAiNode);
    const shouldSaveOnAiNode = Boolean(isAiNodeTarget || !targetDriveForSave || (httpDrive && targetDriveForSave === httpDrive));
    const baseStorage = getBaseStorage();
    const fetchFn = getKreaFetch();

    const effectiveSteps = isVideoGen
      ? (effectiveVideoQuality === "fast" ? 4 : 8)
      : (sliders.steps || (effectiveBaseModel === "anima" ? 25 : 12));
    const effectiveCfg = isVideoGen
      ? 1.0
      : (sliders.cfg || (effectiveBaseModel === "realism" ? 1.5 : (effectiveBaseModel === "semi_realism" ? 2.0 : 3.0)));
    const endpointPath = isVideoGen ? "/generate/krea/video" : "/generate/krea2";
    const reqTimeoutMs = isVideoGen ? 1200000 : 600000;

    const payload = {
      omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
      prompt: cleanPrompt,
      persona_id: selectedPersonas.length > 0 ? selectedPersonas.map((p) => p.id).join(",") : null,
      persona_name: selectedPersonas.length > 0 ? selectedPersonas.map((p) => p.name).join(", ") : null,
      persona_prompt: selectedPersonas.length > 0 ? selectedPersonas.map((p) => p.prompt || p.passport || "").join("; ") : "",
      reference_images: resolvedRefImages,
      reference_image: resolvedRefImages[0] || null,
      sliders: {
        base_model: effectiveBaseModel || "realism",
        detail: sliders.detail,
        negative_prompt: sliders.negative_prompt || "",
        horde_native: true,
        custom_loras: customCivitaiLoras,
        styles: Array.isArray(sliders.styles) ? sliders.styles.filter((x) => x && x !== "none") : [],
        style: (sliders.styles && sliders.styles.length > 0) ? sliders.styles[0] : "none",
        style_weights: sliders.style_weights || {},
        style_strength: sliders.style_strength,
        archetypes: Array.isArray(sliders.archetypes) ? sliders.archetypes.filter(Boolean) : [],
        archetype: (sliders.archetypes && sliders.archetypes.length > 0) ? sliders.archetypes[0] : null,
        archetype_weights: sliders.archetype_weights || {},
        archetype_strength: sliders.archetype_strength,
        isolate_characters: sliders.isolate_characters !== false,
        steps: effectiveSteps,
        cfg: effectiveCfg,
        ref_boost: (isOverride && typeof overrideOpts.ref_boost === "number")
          ? overrideOpts.ref_boost
          : (typeof sliders.ref_boost === "number" ? sliders.ref_boost : 4.0),
        ref_pose_mode: (isOverride && typeof overrideOpts.ref_pose_mode === "string")
          ? overrideOpts.ref_pose_mode
          : ((resolvedRefImages.length > 1 && sliders.ref_pose_mode === "swap_face")
              ? "aligned"
              : (sliders.ref_pose_mode || ((sliders.ref_boost ?? 4.0) < 2.5 ? "beside" : "aligned"))),
        swap_face_denoise: typeof sliders.swap_face_denoise === "number" ? sliders.swap_face_denoise : 0.78,
        ...(isVideoGen
          ? {
              video_quality: effectiveVideoQuality,
              video_duration: effectiveVideoDuration,
              video_ref_mode: effectiveVideoRefMode,
              video_aspect: chosenAspect
            }
          : {}),
        ...(isTurboModel(effectiveBaseModel) && effectiveBaseModel !== "turbo_h3" && resolvedRefImages.length > 0
          ? {
              turbo_denoise: typeof sliders.turbo_denoise === "number" ? sliders.turbo_denoise : 0.65
            }
          : {}),
        ...(isLocalSdxlGen && resolvedRefImages.length > 0
          ? {
              sdxl_ref_mode: sdxlRefMode || "faceswap",
              sdxl_face_target: sdxlFaceTarget || "auto",
              sdxl_inpaint_target: sdxlInpaintTarget || "outfit",
              ipadapter_weight: typeof sliders.ipadapter_weight === "number" ? sliders.ipadapter_weight : 0.65,
              face_restore_visibility: typeof sliders.face_restore_visibility === "number" ? sliders.face_restore_visibility : 0.30,
              inpaint_denoise: typeof sliders.inpaint_denoise === "number" ? sliders.inpaint_denoise : 0.94
            }
          : {}),
        content_mode: effectiveContentMode
      },
      width,
      height,
      steps: effectiveSteps,
      cfg: effectiveCfg,
      ...(isVideoGen
        ? {
            duration: effectiveVideoDuration,
            quality: effectiveVideoQuality,
            fps: 24,
            video_ref_mode: resolvedRefImages.length > 0 ? effectiveVideoRefMode : "auto",
            extend_video: (isOverride && overrideOpts.extend_video !== undefined)
              ? overrideOpts.extend_video
              : (isExtendingVideo ? extendingVideoItem.videoSource : null)
          }
        : {}),
      subfolder: targetSubfolder || null,
      filename_prefix: targetPrefix || null,
      custom_title: customTitle || null,
      custom_description: customDescription || null,
      stream: true,
      client: "svar",
      image_delivery: "inline",
      save_local: shouldSaveOnAiNode,
      mcp_keys: getMcpPayload(),
      settings: {
        defaultStorage: baseStorage,
        content_mode: effectiveContentMode,
        client: "svar",
        image_delivery: "inline",
        mcp_keys: getMcpPayload(),
        ...getClientHordeSettings()
      }
    };

    const abortCtrl = new AbortController();
    const timeoutHandle = setTimeout(() => {
      try { abortCtrl.abort(); } catch (_) {}
    }, reqTimeoutMs);

    try {
      let res = null;
      const requestHeaders = buildAuthHeaders();

      // 1. Via P2P tunnel to node (httpDrive)
      if (httpDrive && typeof httpDrive.fetch === "function") {
        const fetchOpts = {
          method: "POST",
          headers: requestHeaders,
          body: JSON.stringify(payload),
          signal: abortCtrl.signal,
          timeoutMs: reqTimeoutMs
        };
        try {
          res = await httpDrive.fetch(endpointPath, fetchOpts);
        } catch (driveErr) {
          if (driveErr?.name === "AbortError" || abortCtrl.signal.aborted) {
            throw driveErr;
          }
          // One automatic retry with a fresh P2P tunnel in case the cached channel closed after sleep
          try {
            await new Promise((r) => setTimeout(r, 400));
            res = await httpDrive.fetch(endpointPath, fetchOpts);
          } catch (retryErr) {
            throw new Error($_("krea_err_p2p_node", { err: retryErr.message || retryErr }, `P2P node connection error: ${retryErr.message || retryErr}. Please reload the page (F5).`));
          }
        }
      } else {
        // 2. Direct HTTP request (fallback when running without P2P drive)
        res = await fetch(endpointPath, {
          method: "POST",
          headers: requestHeaders,
          body: JSON.stringify(payload),
          signal: abortCtrl.signal
        });
      }

      if (!res || !res.ok) {
        let errDetail = res ? `HTTP ${res.status}` : $_("krea_err_no_response", {}, "No response from server");
        if (res) {
          try {
            const errData = await res.json();
            if (errData && errData.detail) errDetail = errData.detail;
            else if (errData && errData.error) errDetail = errData.error;
          } catch (_) {}
        }
        throw new Error(errDetail);
      }

      const ctype = (res.headers && res.headers.get && (res.headers.get("content-type") || res.headers.get("Content-Type"))) || "";
      let data = null;

      if (ctype.includes("ndjson") && res.body && typeof res.body.getReader === "function") {
        const reader = res.body.getReader();
        const decoder = new TextDecoder("utf-8");
        let streamBuf = "";

        const handleStreamLine = (rawLine) => {
          const trimmed = rawLine.trim();
          if (!trimmed) return;
          let evt = null;
          try {
            evt = JSON.parse(trimmed);
          } catch (_) {
            return;
          }
          if (!evt || typeof evt !== "object") return;
          if (evt.type === "progress") {
            if (evt.stage) {
              const nextStage = (isLocalSdxlGen && evt.stage === "warming") ? "generating" : evt.stage;
              const stageRank = { warming: 0, generating: 1, saving: 2 };
              if ((stageRank[nextStage] ?? 0) >= (stageRank[generatingStage] ?? 0)) {
                generatingStage = nextStage;
              }
            }
            if (evt.phase) {
              warmingPhase = evt.phase;
              if (evt.phase === "multi_char_base") {
                generatingPassLabel = $_("krea_stage_multi_char_base", { total: evt.pass_total || 2 }, "Базовая сцена (изоляция лиц)...");
              } else if (evt.phase === "multi_char_face") {
                generatingPassLabel = $_(
                  "krea_stage_multi_char_face",
                  { name: evt.char_name || "", index: evt.pass_index || 1, total: evt.pass_total || 1 },
                  `Прорисовка ${evt.char_name || ""} (${evt.pass_index || 1}/${evt.pass_total || 1})...`
                );
              } else {
                generatingPassLabel = "";
              }
            }
            if (typeof evt.step === "number") generatingStep = evt.step;
            if (typeof evt.total_steps === "number" && evt.total_steps > 0) generatingTotalSteps = evt.total_steps;
          } else if (evt.type === "result" && evt.data) {
            data = evt.data;
          } else if (evt.type === "error") {
            throw new Error(evt.detail || $_("krea_err_generation", {}, "Generation failed"));
          }
        };

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          streamBuf += decoder.decode(value, { stream: true });
          let nlIdx;
          while ((nlIdx = streamBuf.indexOf("\n")) !== -1) {
            const line = streamBuf.slice(0, nlIdx);
            streamBuf = streamBuf.slice(nlIdx + 1);
            handleStreamLine(line);
          }
        }
        streamBuf += decoder.decode();
        if (streamBuf.trim()) {
          handleStreamLine(streamBuf);
        }
        if (!data) {
          throw new Error($_("krea_err_empty_stream", {}, "Generation stream ended without a result"));
        }
      } else {
        data = await res.json();
      }

      const filename = data.video || data.image || (isVideoGen ? `H3_${Date.now()}.mp4` : `krea_${Date.now()}.png`);
      const itemIsVideo = isVideoGen || Boolean(data.is_video) || videoExtRegex.test(filename);

      // Update live quota / entitlement state from server response
      if (data.tier) studioTier = data.tier;
      if (typeof data.krea_allowed === "boolean") kreaAllowed = data.krea_allowed;
      if (typeof data.video_allowed === "boolean") videoAllowed = data.video_allowed;
      if (typeof data.credits === "number") memberCredits = data.credits;
      if (typeof data.krea_daily_remaining === "number") kreaDailyRemaining = data.krea_daily_remaining;
      if (typeof data.krea_daily_limit === "number") kreaDailyLimit = data.krea_daily_limit;
      if (typeof data.krea_notice === "string") kreaLockNotice = data.krea_notice;

      // GPU generation completed — now downloading chunk stream and saving!
      generatingStage = "saving";
      if (!isSdxlModel(sliders.base_model)) {
        isGpuWarm = true;
        lastGenFinishedAt = Date.now();
        gpuWarmUntil = lastGenFinishedAt + 290000;
      }

      const folder = getTargetFolder();
      const effectiveSub = data.subfolder || targetSubfolder || "";
      const destFolder = effectiveSub ? `${folder}/${effectiveSub}` : folder;
      const fullImagePath = `${destFolder}/${filename}`;
      if (effectiveSub && !storyFolders.includes(effectiveSub)) {
        storyFolders = [...storyFolders, effectiveSub].sort();
      }

      let localBlobUrl = null;
      let imageBlob = null;
      if (data.url) {
        try {
          imageBlob = await fetchLargeImageBlob(fetchFn, data.url, itemIsVideo ? "video/mp4" : "image/png");
          // Verify full image decode before mounting so truncated chunks never paint a top strip
          if (!itemIsVideo && imageBlob && imageBlob.size > 0 && typeof createImageBitmap === "function") {
            try {
              const bmp = await createImageBitmap(imageBlob);
              bmp.close();
            } catch (_) {
              const retryHeaders = buildAuthHeaders();
              delete retryHeaders["Content-Type"];
              const fullResp = await fetchFn(data.url, { headers: retryHeaders });
              if (fullResp && fullResp.ok) {
                const rawFull = await fullResp.blob();
                if (rawFull && rawFull.size > 0) {
                  imageBlob = new Blob([rawFull], { type: "image/png" });
                }
              }
            }
          }
          if (imageBlob && imageBlob.size > 0) {
            localBlobUrl = URL.createObjectURL(imageBlob);
            imageBlobCache[fullImagePath] = localBlobUrl;
            imageBlobCache[filename] = localBlobUrl;
            imageBlobCache = { ...imageBlobCache };
            if (!itemIsVideo) {
              thumbBlobCache[fullImagePath] = localBlobUrl;
              thumbBlobCache[filename] = localBlobUrl;
              thumbBlobCache = { ...thumbBlobCache };
            }
          }
        } catch (fetchErr) {
          console.warn("[KreaStudio] Preload/save error:", fetchErr);
        }
      }

      let localCoverBlobUrl = null;
      let coverBlob = null;
      if (itemIsVideo && data.cover_url) {
        try {
          coverBlob = await fetchLargeImageBlob(fetchFn, data.cover_url, "image/jpeg");
          if (coverBlob && coverBlob.size > 0) {
            localCoverBlobUrl = URL.createObjectURL(coverBlob);
            thumbBlobCache[fullImagePath + ":cover"] = localCoverBlobUrl;
            thumbBlobCache[filename + ":cover"] = localCoverBlobUrl;
            thumbBlobCache = { ...thumbBlobCache };
          }
        } catch (coverErr) {
          console.warn("[KreaStudio] Video cover preload warning:", coverErr);
        }
      }

      if (chatStore && typeof chatStore.associateFileWithPrompt === "function") {
        chatStore.associateFileWithPrompt("", filename, cleanPrompt).catch(() => {});
      }
      setBoundedPromptCache(filename, cleanPrompt);

      const resolvedTitle = (data.title && !isJustFileName(data.title, filename, fullImagePath))
        ? data.title.trim()
        : (customTitle || "");
      const resolvedDesc = stripSensitiveHashtags(
        (data.description && !isJustFileName(data.description, filename, fullImagePath))
          ? data.description.trim()
          : (customDescription || "")
      );
      const itemSensitive = Boolean(
        data.sensitive ||
        hasSensitiveTag(data.tags) ||
        hasSensitiveReadmeContent(cleanPrompt)
      );

      const newItem = {
        id: filename,
        name: filename,
        path: fullImagePath,
        isVideo: itemIsVideo,
        duration: data.duration || (itemIsVideo ? videoDuration : null),
        subfolder: effectiveSub,
        title: resolvedTitle || resolvedDesc || cleanPrompt.slice(0, 48),
        description: resolvedDesc,
        prompt: cleanPrompt,
        sensitive: itemSensitive,
        blobUrl: localBlobUrl,
        thumbBlobUrl: !itemIsVideo ? localBlobUrl : null,
        coverBlobUrl: localCoverBlobUrl,
        imageBlob,
        persona: selectedPersonas.map((p) => p.name).join(", ") || "",
        date: Date.now(),
        gpuTime: data.gpu_time || null,
        totalTime: data.total_time || null
      };

      // Clear placeholder state BEFORE inserting newItem so the day-group grid never wraps and jumps mid-paint
      isGenerating = false;
      clearInterval(generationTimer);
      clearTimeout(timeoutHandle);
      activeTab = "gallery";
      if (studioTier === "guest_trial" || studioTier === "muse" || studioTier === "member") {
        refreshStudioStatusAndPresets().catch(() => {});
      }

      if (!activeStorySubfolder || activeStorySubfolder === effectiveSub) {
        items = sortItemsList([newItem, ...items.filter((x) => x.id !== newItem.id)], sortOrder);
        dispatch("count-change", items.length);
      }

      if (!resolvedTitle || !resolvedDesc) {
        ensureItemPromptAndTitle(newItem).then(() => {
          items = [...items];
        }).catch(() => {});
      }

      await tick();
      initLightGallery();

      // Случай 2 и 3: Сохранение на целевое веб/remote устройство через фронтенд (targetDrive)
      if (!data.saved_locally && imageBlob) {
        const targetDrive = getTargetDrive();
        if (targetDrive) {
          if (!targetDrive.isConnected && typeof targetDrive.connect === "function") {
            try {
              await targetDrive.connect();
            } catch (connErr) {
              console.warn("[KreaStudio] Connect targetDrive error:", connErr);
            }
          }
          const blobToBase64 = (bl) => new Promise((resolve) => {
            const reader = new FileReader();
            reader.onloadend = () => resolve((reader.result || "").split(",")[1] || "");
            reader.onerror = () => resolve(null);
            reader.readAsDataURL(bl);
          });
          const imageBase64 = await blobToBase64(imageBlob);

          if (imageBase64) {
            try {
              await ensureFolderRecursive(targetDrive, destFolder);
              const title = data.title || customTitle || cleanPrompt.slice(0, 30) || "";
              const desc = stripSensitiveHashtags(data.description || customDescription || "");
              const genModelStamp = String(
                data.model ||
                (itemIsVideo ? "minimax-h3" : (effectiveBaseModel || ""))
              ).trim();
              let readmeContent = `# ${title}\n\n${desc}\n`;
              if (itemSensitive) {
                readmeContent += `\n#sensitive\n`;
              }
              if (genModelStamp) {
                readmeContent += `\n<!-- model: ${genModelStamp} -->\n`;
              }
              if (cleanPrompt) {
                readmeContent += `\n<!-- prompt: ${cleanPrompt} -->\n`;
              }
              const readmeFilename = filename.replace(/\.[^/.]+$/, "") + ".Readme.md";
              const fullReadmePath = `${destFolder}/${readmeFilename}`;

              await writeDriveFile(targetDrive, fullImagePath, imageBase64);
              await writeDriveText(targetDrive, fullReadmePath, readmeContent);
              if (itemIsVideo && coverBlob) {
                const coverB64 = await blobToBase64(coverBlob);
                if (coverB64) {
                  const coverFilename = data.cover || (filename.replace(/\.[^/.]+$/, "") + ".cover.jpg");
                  await writeDriveFile(targetDrive, `${destFolder}/${coverFilename}`, coverB64).catch(() => {});
                }
              }
              console.log("[KreaStudio] Successfully saved creation and companion Readme to drive:", fullImagePath);
            } catch (driveErr) {
              console.warn("[KreaStudio] Direct save to targetDrive warning:", driveErr);
            }
          }
        }
      }
      return newItem;
    } catch (err) {
      console.error("[KreaStudio] Generation error:", err);
      const rawErrMsg = err.name === "AbortError"
        ? (isVideoGen
            ? $_("krea_err_video_timeout", {}, "Таймаут генерации видео (20 мин): сетевой туннель или GPU-воркер не ответили вовремя.")
            : $_("krea_err_timeout", {}, "Таймаут генерации (10 мин): сетевой туннель или нода не ответили вовремя."))
        : (err.message || String(err));
      generationError = sanitizeExternalCheckoutText(rawErrMsg);
      return null;
    } finally {
      clearTimeout(timeoutHandle);
      clearInterval(generationTimer);
      isGenerating = false;
    }
  }

  async function pickRandomSuggestion() {
    if (isRandomizingPrompt) return;
    isRandomizingPrompt = true;

    const fallbackGenerate = () => {
      const personaName = selectedPersonas.length > 0 ? selectedPersonas.map((p) => p.name).join(", ") : "";
      const hasChar = Boolean(personaName || (activeArchetypeObjs && activeArchetypeObjs.length > 0));
      const stylePart = (sliders.styles && sliders.styles.length > 0)
        ? `, ${sliders.styles.join(", ")} style`
        : ((sliders.style && sliders.style !== "none") ? `, ${sliders.style} style` : "");
      const lightings = [
        "bathed in warm golden hour rim lighting with long dramatic shadows",
        "illuminated by cool moody neon hues reflecting off slick wet surfaces",
        "soft diffuse morning skylight highlighting natural textures",
        "dramatic chiaroscuro lighting with deep rich blacks and vibrant warm highlights",
        "dappled sunlight filtering through lush tree canopy with subtle lens flare",
        "dim atmospheric twilight lighting creating an intimate serene warmth"
      ];
      const framings = [
        "sweeping panoramic establishing shot, monumental scale, crystal clear horizon",
        "dramatic low-angle ground perspective looking across sculpted geology toward the sky",
        "high-angle crane shot looking down across deep environmental layers",
        "cinematic wide-angle view, deep atmospheric backdrop, immersive depth"
      ];

      if (!hasChar) {
        const landscapes = [
          "Towering jagged alpine mountain peaks rising above a mirror-like turquoise glacial lake, morning mist weaving through pine forests",
          "A dramatic wind-swept coastal cliff overlooking churning ocean waves crashing against dark volcanic sea stacks",
          "Vast rolling desert sand dunes rippled by the wind, casting deep golden shadows under a twilight sky with a crescent moon",
          "An ancient mystical moss-covered redwood forest, ethereal god rays piercing through dense canopy illuminating winding streams",
          "Panoramic view of a sprawling neon-lit metropolis in twilight rain, towering glass spires reflecting amber sunset glow",
          "Majestic northern lights dancing in vibrant green and violet ribbons over a tranquil snow-covered Arctic fjord",
          "A deep sandstone slot canyon with sculpted undulating orange rock walls, warm ambient light glowing from above",
          "A tranquil secluded tropical cove with turquoise water gently lapping against powdery white sand, framed by wild lush cliffs"
        ];
        const ls = landscapes[Math.floor(Math.random() * landscapes.length)];
        const l = lightings[Math.floor(Math.random() * lightings.length)];
        const f = framings[Math.floor(Math.random() * framings.length)];
        return `${ls}, ${l}, ${f}${stylePart}.`;
      }

      const lead = personaName ? `${personaName}, ` : "";
      const actions = [
        "running swiftly across rain-slicked neon cobblestones, trench coat billowing in the wind",
        "stepping purposefully down a monumental concrete spiral staircase in a brutalist art gallery",
        "kneeling on one knee to inspect intricate antique clockwork gears on a subterranean vault floor",
        "leaning against the fender of a vintage roadster parked on an open coastal cliff overlooking crashing waves",
        "walking full-stride through an overgrown sunlit botanical atrium surrounded by towering palms and ferns",
        "working intently at a cluttered wooden workbench, soldering glowing vacuum tubes in a dimly lit workshop",
        "leaping gracefully across an industrial rooftop gap against a panoramic twilight skyline",
        "sitting cross-legged on a patterned kilim rug on an open desert terrace examining ancient star charts",
        "perched casually on the stone balustrade of a bridge spanning a misty river in early morning light",
        "hiking with dynamic energy along a wind-swept rocky mountain ridge as low clouds drift through the peaks",
        "striding purposefully through a crowded neon-lit market alley under heavy rain with a transparent umbrella",
        "skating fluidly down an oceanfront boulevard between swaying palm trees in warm afternoon light"
      ];
      const a = actions[Math.floor(Math.random() * actions.length)];
      const l = lightings[Math.floor(Math.random() * lightings.length)];
      const f = framings[Math.floor(Math.random() * framings.length)];
      return `${lead}${a}, ${l}, ${f}${stylePart}.`;
    };

    try {
      // Only pass promptText as keywords if it is a short user-typed topic (<= 4 words, no sentence punctuation)
      // Never pass an already generated full prompt as keywords!
      let userKeywords = "";
      const trimmed = (promptText || "").trim();
      const words = trimmed.split(/\s+/).filter(Boolean);
      if (words.length > 0 && words.length <= 4 && !/[.!?\n]/.test(trimmed)) {
        userKeywords = trimmed;
      }

      const archetypesStr = (activeArchetypeObjs || []).map(a => `${a.label} (${a.desc})`).join("; ");
      const stylesStr = (activeStyleObjs || []).map(s => s.name).join(", ");
      const payload = {
        omd_key: omdKey || "",
        persona_name: selectedPersonas.length > 0 ? selectedPersonas.map((p) => p.name).join(", ") : "",
        persona_prompt: selectedPersonas.length > 0 ? selectedPersonas.map((p) => p.prompt || p.passport || "").join("; ") : "",
        style: stylesStr || ((sliders.style && sliders.style !== "none") ? sliders.style : ""),
        archetypes: archetypesStr,
        keywords: userKeywords,
        settings: {
          content_mode: effectiveContentMode,
          ...getClientHordeSettings()
        }
      };

      let resp = null;
      const randHeaders = buildAuthHeaders();

      // 1. Try P2P WebRTC data channel directly to OnMyChat API (binds this to httpDrive)
      if (httpDrive && typeof httpDrive.fetch === "function") {
        try {
          resp = await httpDrive.fetch("/generate/prompt/random", {
            method: "POST",
            headers: randHeaders,
            body: JSON.stringify(payload)
          });
        } catch (driveErr) {
          console.warn("[KreaStudio] httpDrive.fetch failed:", driveErr);
        }
      }

      // 2. If httpDrive was not available or failed, try standard HTTP endpoints
      if (!resp || !resp.ok) {
        for (const ep of ["/generate/prompt/random", "/ai/generate/prompt/random"]) {
          try {
            const r = await fetch(ep, {
              method: "POST",
              headers: randHeaders,
              body: JSON.stringify(payload)
            });
            if (r.ok) {
              resp = r;
              break;
            }
          } catch (_) {}
        }
      }

      if (resp && resp.ok) {
        const data = await resp.json().catch(() => null);
        if (data && data.prompt && data.prompt.trim()) {
          promptText = data.prompt.trim();
        } else {
          promptText = fallbackGenerate();
        }
      } else {
        promptText = fallbackGenerate();
      }
    } catch (err) {
      console.warn("[KreaStudio] pickRandomSuggestion error:", err);
      promptText = fallbackGenerate();
    } finally {
      isRandomizingPrompt = false;
      await tick();
      resizeTextarea();
      if (textareaEl) textareaEl.focus();
    }
  }

  function selectPrompt(p) {
    promptText = typeof p === "string" ? p : p.text || p.prompt || "";
    showPromptsPopup = false;
    tick().then(() => {
      resizeTextarea();
      if (textareaEl) textareaEl.focus();
    });
  }

  function handleDeletePrompt(e, p) {
    e.stopPropagation();
    const pId = p._id || p.id;
    if (chatStore && typeof chatStore.deletePrompt === "function" && pId) {
      chatStore.deletePrompt(pId).catch(() => {});
    }
    recentPrompts = recentPrompts.filter((x) => (x._id || x.id || x) !== (pId || p));
    try {
      localStorage.setItem("krea_recent_prompts", JSON.stringify(recentPrompts));
    } catch (_) {}
  }

  function formatPromptTime(iso) {
    if (!iso) return "";
    try {
      const d = new Date(iso);
      if (isNaN(d.getTime())) return "";
      const now = new Date();
      const diffMs = now.getTime() - d.getTime();
      const diffMins = Math.floor(diffMs / 60000);
      const diffHours = Math.floor(diffMs / 3600000);
      const diffDays = Math.floor(diffMs / 86400000);
      if (diffMins < 1) return $_("krea_time_just_now", {}, "только что");
      if (diffMins < 60) return $_("krea_time_mins_ago", { count: diffMins }, `${diffMins} мин назад`);
      if (diffHours < 24) return $_("krea_time_hours_ago", { count: diffHours }, `${diffHours} ч назад`);
      if (diffDays < 7) return $_("krea_time_days_ago", { count: diffDays }, `${diffDays} дн назад`);
      return d.toLocaleDateString();
    } catch (_) {
      return "";
    }
  }

  function handleDocumentClick(e) {
    if (showPromptsPopup && !e.target.closest(".prompts-popup") && !e.target.closest(".toggle-history-pill")) {
      showPromptsPopup = false;
    }
    if (showStyleDropdown && !e.target.closest(".style-dropdown-control")) {
      closeStyleDropdown();
    }
    if (showArchetypeDropdown && !e.target.closest(".archetype-dropdown-control")) {
      closeArchetypeDropdown();
    }
    if (showAdvancedSettings && !e.target.closest(".advanced-settings-control")) {
      closeAdvancedSettings();
    }
    if (showRenderNodePopup && !e.target.closest(".render-node-control")) {
      showRenderNodePopup = false;
    }
    if (activeRefPopoverIdx !== null && !e.target.closest(".ref-chip-wrap")) {
      activeRefPopoverIdx = null;
    }
    if (showDirectorSeatMenu && !e.target.closest(".director-seat-control")) {
      showDirectorSeatMenu = false;
    }
  }

  function handleKeydown(e) {
    if (e.key === "Escape") {
      if (activeRefPopoverIdx !== null) {
        activeRefPopoverIdx = null;
      }
      if (activeVideoModalItem) {
        activeVideoModalItem = null;
      }
      if (deleteConfirmTarget) {
        deleteConfirmTarget = null;
      }
      if (showStyleDropdown) {
        closeStyleDropdown();
      }
      if (showArchetypeDropdown) {
        closeArchetypeDropdown();
      }
      if (showAdvancedSettings) {
        closeAdvancedSettings();
      }
      if (showPromptsPopup) {
        showPromptsPopup = false;
      }
    }
  }

  async function downloadImage(item) {
    if (!item) return;
    const src = item.blobUrl || `${getFullImageUrl(item)}?download=true`;
    const fileName = item.name || (item.isVideo ? "creation.mp4" : "creation.png");
    let href = src;
    let objectUrl = null;
    if (!item.isVideo && /\.png(\?|$)/i.test(fileName)) {
      try {
        const res = await fetch(src);
        if (res.ok) {
          const rawBlob = await res.blob();
          const taggedBlob = await injectPngAiMetadata(rawBlob);
          objectUrl = URL.createObjectURL(taggedBlob);
          href = objectUrl;
        }
      } catch (_) {}
    }
    const a = document.createElement("a");
    a.href = href;
    a.download = fileName;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    if (objectUrl) {
      setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
    }
  }

  function openVideoInViewer(item, scopeItems = null) {
    if (!item) return;
    const dev = resolveDevice();
    const devSeg = activeDevSegment || getDevSegment() || dev?.linkId || targetLinkId || "";
    const pool = Array.isArray(scopeItems) && scopeItems.length > 0 ? scopeItems : items;
    const videoPlaylist = pool
      .filter(
        (it) =>
          it &&
          it.isVideo &&
          (effectiveContentMode === "fun" || !it.sensitive) &&
          (it.path || it.name)
      )
      .map((it) => {
        const rawPath = String(it.path || it.name || "").trim();
        const cleanPath = rawPath.startsWith("/") ? rawPath : `/${rawPath}`;
        const url = devSeg ? `/p2p/${devSeg}${encodeURI(cleanPath)}` : getViewImageUrl(it);
        const poster = getVideoPosterUrl(it) || (url + (url.includes("?") ? "&" : "?") + "poster");
        const title = it.title || it.name;
        const description = it.description || it.prompt || "";
        return {
          id: devSeg ? `/${devSeg}${cleanPath}` : cleanPath,
          realPath: cleanPath,
          url,
          poster,
          name: it.name,
          title,
          description,
          customAttributes: { title, description },
          size: it.size || 0
        };
      });

    dispatch("open-file", {
      source: {
        path: item.path,
        fullPath: item.path,
        name: item.name,
        title: item.title || item.name,
        description: item.description || item.prompt || "",
        customAttributes: {
          title: item.title || item.name,
          description: item.description || item.prompt || ""
        },
        isDir: false,
        type: item.isVideo ? "video" : "image",
        mimeType: item.isVideo ? "video/mp4" : "image/png",
        linkId: dev?.linkId || targetLinkId || "",
        targetDevice: dev || targetDevice || null,
        videoPlaylist
      }
    });
  }

  function shareImage(item) {
    if (!item || typeof window === "undefined") return;
    const dev = resolveDevice();
    const devSeg = activeDevSegment || getDevSegment() || dev?.linkId || targetLinkId || "";
    const rawPath = String(item.path || "").trim();
    const cleanRel = rawPath.startsWith("/") ? rawPath : `/${rawPath}`;
    const prefixedId = devSeg && !cleanRel.startsWith(`/${devSeg}/`)
      ? `/${devSeg}${cleanRel}`
      : cleanRel;
    window.dispatchEvent(
      new CustomEvent("omd-share-item", {
        detail: {
          id: prefixedId,
          path: rawPath,
          name: item.name,
          title: item.title || item.name,
          description: item.description || item.prompt || "",
          preview: item.isVideo ? getVideoPosterUrl(item) : getThumbnailUrl(item),
          customAttributes: {
            title: item.title || item.name,
            description: item.description || item.prompt || ""
          },
          isDir: false,
          type: item.isVideo ? "video" : "image",
          mimeType: item.isVideo ? "video/mp4" : "image/png",
          linkId: dev?.linkId || targetLinkId || ""
        }
      })
    );
  }

  function setBoundedPromptCache(fileName, promptStr) {
    if (!fileName || !promptStr || typeof localStorage === "undefined") return;
    try {
      const cache = JSON.parse(localStorage.getItem("krea_file_prompts") || "{}");
      delete cache[fileName];
      cache[fileName] = promptStr;
      const keys = Object.keys(cache);
      while (keys.length > 80) {
        delete cache[keys.shift()];
      }
      localStorage.setItem("krea_file_prompts", JSON.stringify(cache));
    } catch (_) {
      try {
        localStorage.removeItem("gun/");
        localStorage.removeItem("krea_file_prompts");
      } catch (__) {}
    }
  }

  async function refreshCivitaiAccounts() {
    try {
      const fetchFn = getKreaFetch();
      const mcpPayload = getMcpPayload();
      const res = await fetchFn("/krea/civitai/accounts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          mcp_keys: mcpPayload,
          settings: { mcp_keys: mcpPayload }
        })
      });
      if (res && res.ok) {
        const data = await res.json();
        if (data && Array.isArray(data.accounts)) {
          civitaiAccounts = data.accounts;
        }
      }
    } catch (_) {}
  }

  function resolveDefaultCivitaiAccount(personaHint = "") {
    const avail = effectiveCivitaiAccounts || [];
    if (personaHint) {
      const foundP = (personas || []).find((p) => p.id === personaHint || p.name === personaHint);
      if (foundP && foundP.civitai_account && avail.some((a) => a.id === foundP.civitai_account)) {
        return foundP.civitai_account;
      }
    }
    if (typeof window !== "undefined") {
      try {
        const savedAcc = window.localStorage.getItem("omc_civitai_pub_account") || window.sessionStorage.getItem("omc_civitai_pub_account") || "";
        if (savedAcc && (savedAcc === "custom" || avail.some((a) => a.id === savedAcc))) {
          return savedAcc;
        }
      } catch (_) {}
    }
    if (avail.length > 0) return avail[0].id;
    return "custom";
  }

  async function blobToDataUrl(blobOrUrl) {
    if (!blobOrUrl) return "";
    let actualBlob = blobOrUrl;
    if (typeof actualBlob === "string") {
      if (actualBlob.startsWith("data:")) return actualBlob;
      try {
        const r = await fetch(actualBlob);
        if (!r.ok) return "";
        actualBlob = await r.blob();
      } catch (_) {
        return "";
      }
    }
    if (typeof Blob !== "undefined" && !(actualBlob instanceof Blob)) return "";
    return await new Promise((resolve) => {
      const reader = new FileReader();
      reader.onloadend = () => resolve(typeof reader.result === "string" ? reader.result : "");
      reader.onerror = () => resolve("");
      reader.readAsDataURL(actualBlob);
    });
  }

  let autopilotToastMsg = "";
  let autopilotToastTimer = null;

  function showAutopilotToast(msg) {
    autopilotToastMsg = msg;
    if (autopilotToastTimer) clearTimeout(autopilotToastTimer);
    autopilotToastTimer = setTimeout(() => {
      autopilotToastMsg = "";
    }, 3500);
  }

  async function sendItemsToAutopilot(itemsToSend, titleText = "", detailText = "", tagsText = "", personaIdText = "") {
    if (isPublishingCivitai || !itemsToSend || !itemsToSend.length) return;
    isPublishingCivitai = true;
    try {
      const targetDev = resolveDevice();
      const isAiNodeTarget = Boolean(targetDev && targetDev.isAiNode);
      const drive = getTargetDrive();
      const fetchFn = getKreaFetch();

      const payloadImages = [];
      for (const it of itemsToSend) {
        const safePrompt = it.prompt && !isHtmlFallbackResponse(it.prompt) ? it.prompt : "";
        const entry = {
          image_name: it.name || it.image_name || "creation.png",
          image_path: it.path || it.image_path || "",
          story_slug: it.story_slug || it.subfolder || activeStorySubfolder || "",
          prompt: safePrompt
        };

        if (!isAiNodeTarget) {
          if (it.blob instanceof Blob) {
            entry.data_b64 = await blobToDataUrl(it.blob);
          }
          if (!entry.data_b64 && it.blobUrl) {
            entry.data_b64 = await blobToDataUrl(it.blobUrl);
          }
          if (!entry.data_b64 && entry.image_path) {
            const tmpBlobUrl = await fetchImageBlobViaWebRTC(entry.image_path, "").catch(() => null);
            if (tmpBlobUrl) {
              entry.data_b64 = await blobToDataUrl(tmpBlobUrl);
              try {
                if (typeof tmpBlobUrl === "string" && tmpBlobUrl.startsWith("blob:")) {
                  URL.revokeObjectURL(tmpBlobUrl);
                }
              } catch (_) {}
            }
          }
          if (!entry.data_b64 && entry.image_path && httpDrive && typeof httpDrive.fetch === "function") {
            try {
              const r = await httpDrive.fetch(entry.image_path);
              if (r && r.ok) entry.data_b64 = await blobToDataUrl(await r.blob());
            } catch (_) {}
          }
          if (!entry.data_b64 && entry.image_path && drive && typeof drive.homeRead === "function") {
            try {
              const b64 = await drive.homeRead(entry.image_path);
              if (b64) entry.data_b64 = b64;
            } catch (_) {}
          }
        }
        payloadImages.push(entry);
      }

      const res = await fetchFn("/krea/autopilot/intake", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          images: payloadImages,
          title: isHtmlFallbackResponse(titleText) ? "" : titleText,
          detail: isHtmlFallbackResponse(detailText) ? "" : detailText,
          tags: tagsText,
          persona_id: personaIdText || ""
        })
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || data.error || `HTTP ${res.status}`);
      }
      for (const it of itemsToSend) {
        it.civitaiPostUrl = data.autopilot_url || "/autopilot";
      }
      items = [...items];
      showAutopilotToast($_("autopilot_sent_toast", {}, "🚀 Sent to Autopilot for review"));
    } catch (err) {
      generationError = err.message || String(err);
    } finally {
      isPublishingCivitai = false;
    }
  }

  async function publishToCivitai(item) {
    if (!item) return;
    await ensureItemPromptAndTitle(item);
    const cleanStem = (item.name || "").replace(/\.[^.]+$/, "");
    const title = (item.title && item.title !== cleanStem) ? item.title : "";
    const detail = (item.description && item.description !== item.prompt) ? item.description : "";
    const tags = item.isVideo ? "video, minimax h3, comfyui" : "";
    const personaId = item.persona || (selectedPersona && selectedPersona.id !== "none" ? selectedPersona.id : "") || "";
    await sendItemsToAutopilot([item], title, detail, tags, personaId);
  }

  async function openPublishStoryToCivitai() {
    const renderedScenes = (storyScenes || []).filter((s) => s.image_name);
    if (renderedScenes.length === 0) {
      generationError = $_("civitai_err_no_scenes", {}, "Please shoot at least one story frame before publishing.");
      return;
    }
    await persistCurrentStory(true).catch(() => {});
    const storyItems = renderedScenes.map((sc) => ({
      name: sc.image_name,
      path: sc.image_path || (storySlug ? `${storySlug}/${sc.image_name}` : sc.image_name),
      story_slug: storySlug || "",
      prompt: sc.visual_prompt || sc.prompt || "",
      blob: sc.imageBlob || null,
      blobUrl: sc.blobUrl || ""
    }));
    civitaiPubMode = "story";
    civitaiPubItems = storyItems;
    civitaiPubTitle = (storyTitle || "").trim();
    civitaiPubDetail = renderedScenes
      .map((s) => (s.narrative ? `${s.title ? `**${s.scene_number}. ${s.title}**\n` : ""}${s.narrative}` : ""))
      .filter(Boolean)
      .join("\n\n");
    civitaiPubTags = "";
    civitaiPubPersonaId = (selectedPersona && selectedPersona.id !== "none") ? selectedPersona.id : "";
    civitaiPubError = "";
    civitaiPubResult = null;
    if (!civitaiPubAccountId) {
      let savedAcc = "";
      try { savedAcc = window.localStorage.getItem("omc_civitai_pub_account") || ""; } catch (_) {}
      if (savedAcc && (civitaiAccounts || []).some((a) => a.id === savedAcc)) {
        civitaiPubAccountId = savedAcc;
      } else if (civitaiAccounts && civitaiAccounts.length > 0) {
        civitaiPubAccountId = civitaiAccounts[0].id;
      } else {
        civitaiPubAccountId = "custom";
      }
    }
    showCivitaiPublishModal = true;
  }

  let activeStoryReadme = "";
  let showKreaShareStoryModal = false;
  let kreaShareStoryItems = [];
  let kreaShareStoryTitle = "";
  let kreaSelectMode = false;
  let kreaSelectedIds = new Set();

  $: hasKreaStoryComic = Boolean(activeStorySubfolder && isStoryOrLongReadme(activeStoryReadme));
  $: kreaComicMediaVer = items.length + Object.keys(imageBlobCache).length + Object.keys(thumbBlobCache).length + lazyReadmeFlushTick;

  async function loadActiveKreaStoryReadme(slug = activeStorySubfolder) {
    if (!slug) {
      activeStoryReadme = "";
      return;
    }
    const folderReal = `${getTargetFolder()}/${slug}`.replace(/\/+/g, "/");
    const readmeReal = `${folderReal}/Readme.md`;
    const drive = getTargetDrive();
    let txt = "";
    try {
      if (drive) {
        txt = (await readDriveText(drive, readmeReal).catch(() => "")) || "";
      }
      if (!txt) {
        const dev = activeDevSegment || getDevSegment();
        const r = await fetch(`/p2p/${dev}${encodeURI(readmeReal)}`).catch(() => null);
        if (r && r.ok) {
          const ct = (r.headers.get("content-type") || "").toLowerCase();
          if (!ct.includes("text/html")) {
            txt = await r.text();
          }
        }
      }
    } catch (_) {}
    if (activeStorySubfolder === slug) {
      activeStoryReadme = txt || "";
    }
  }

  async function handleSaveKreaStoryReadme(nextMd) {
    if (!activeStorySubfolder) return;
    const drive = getTargetDrive();
    if (!drive) throw new Error("Target drive is not connected");
    const folderReal = `${getTargetFolder()}/${activeStorySubfolder}`.replace(/\/+/g, "/");
    const readmeReal = `${folderReal}/Readme.md`;
    await writeDriveText(drive, readmeReal, String(nextMd || ""));
    activeStoryReadme = String(nextMd || "");
  }

  $: if (!activeStorySubfolder) {
    activeStoryReadme = "";
  }

  function resolveKreaComicMediaUrl(relOrName = "") {
    const low = String(relOrName || "").split("/").pop().toLowerCase();
    const matched = items.find((it) => String(it?.name || "").toLowerCase() === low);
    if (matched) {
      return matched.isVideo ? getFullImageUrl(matched) : getViewImageUrl(matched);
    }
    if (!activeStorySubfolder || !low) return "";
    const dev = activeDevSegment || getDevSegment();
    const fallbackPath = `${getTargetFolder()}/${activeStorySubfolder}/${String(relOrName || "").replace(/^\.\//, "")}`.replace(/\/+/g, "/");
    return `/p2p/${dev}${encodeURI(fallbackPath)}`;
  }

  function resolveKreaComicPosterUrl(relOrName = "") {
    const low = String(relOrName || "").split("/").pop().toLowerCase();
    const matched = items.find((it) => String(it?.name || "").toLowerCase() === low);
    return matched ? getVideoPosterUrl(matched) : "";
  }

  function handleKreaComicImageClick(e) {
    const low = String(e?.detail?.filename || e?.filename || "").toLowerCase();
    const matched = items.find((it) => String(it?.name || "").toLowerCase() === low);
    if (matched) {
      openGallery(matched, items);
    }
  }

  function shareKreaStoryFolder(slug = activeStorySubfolder) {
    if (!slug || typeof window === "undefined") return;
    const dev = activeDevSegment || getDevSegment();
    const folderId = `/${dev}${getTargetFolder()}/${slug}`.replace(/\/+/g, "/");
    window.dispatchEvent(
      new CustomEvent("omd-share-folder", {
        detail: { folderId },
      })
    );
  }

  function toggleKreaSelectMode() {
    kreaSelectMode = !kreaSelectMode;
    if (!kreaSelectMode && kreaSelectedIds.size > 0) {
      kreaSelectedIds = new Set();
    }
  }

  function toggleKreaCardSelected(item, e) {
    if (e) e.stopPropagation();
    if (!item) return;
    const next = new Set(kreaSelectedIds);
    if (next.has(item.id)) {
      next.delete(item.id);
    } else {
      next.add(item.id);
    }
    kreaSelectedIds = next;
  }

  function openKreaShareStory(rawList, title = "") {
    if (!Array.isArray(rawList) || rawList.length === 0) return;
    const dev = activeDevSegment || getDevSegment();
    kreaShareStoryItems = rawList.map((it) => ({
      ...it,
      filename: it.name,
      docId: `/${dev}${it.path?.startsWith("/") ? it.path : "/" + (it.path || "")}`,
      resolvedSeg: dev,
      resolvedPath: it.path?.startsWith("/") ? it.path : "/" + (it.path || ""),
      isSensitive: Boolean(it.sensitive),
      previewUrl: it.isVideo ? getVideoPosterUrl(it) : getThumbnailUrl(it),
    }));
    kreaShareStoryTitle = title || "";
    showKreaShareStoryModal = true;
    if (kreaSelectMode) {
      kreaSelectMode = false;
      kreaSelectedIds = new Set();
    }
  }

  function openKreaShareStoryForAlbum(alb, e) {
    if (e) e.stopPropagation();
    if (!alb || !alb.itemIds) return;
    const list = items.filter((it) => alb.itemIds.has(it.id));
    openKreaShareStory(list, alb.title || "");
  }

  async function openPublishStoryFolderToCivitai(slug = activeStorySubfolder) {
    const cleanSlug = String(slug || "").trim();
    if (!cleanSlug) return;

    const drive = getTargetDrive();
    const dev = activeDevSegment || getDevSegment();
    const folderReal = `${getTargetFolder()}/${cleanSlug}`.replace(/\/+/g, "/");

    let readmeTxt = "";
    let storyJson = null;
    try {
      if (drive) {
        readmeTxt = (await readDriveText(drive, `${folderReal}/Readme.md`).catch(() => "")) || "";
        const rawJson = await readDriveText(drive, `${folderReal}/story.json`).catch(() => "");
        if (rawJson) storyJson = JSON.parse(rawJson);
      }
      if (!readmeTxt) {
        const r = await fetch(`/p2p/${dev}${encodeURI(`${folderReal}/Readme.md`)}`).catch(() => null);
        if (r && r.ok && !(r.headers.get("content-type") || "").includes("text/html")) {
          readmeTxt = await r.text();
        }
      }
    } catch (_) {}

    // Gather image files inside the story folder
    let candidateImages = [];
    if (activeStorySubfolder === cleanSlug && items.length > 0) {
      candidateImages = items
        .filter((it) => !it.isVideo && !/^(?:folder\.jpg|.*\.cover\.jpe?g)$/i.test(it.name || ""))
        .map((it) => ({
          name: it.name,
          path: it.path || `${folderReal}/${it.name}`,
          story_slug: cleanSlug,
          prompt: it.prompt || "",
          blob: it.blob || null,
          blobUrl: it.blobUrl || imageBlobCache[it.path] || imageBlobCache[it.name] || "",
        }));
    } else {
      let rawFiles = [];
      if (drive && typeof drive.getFiles === "function") {
        rawFiles = (await drive.getFiles(folderReal).catch(() => [])) || [];
      }
      candidateImages = rawFiles
        .filter((f) => {
          const nm = f?.name || f?.value || "";
          return nm && !f.isDir && /\.(jpe?g|png|webp)$/i.test(nm) && !/^(?:folder\.jpg|.*\.cover\.jpe?g)$/i.test(nm);
        })
        .sort((a, b) => String(a.name || a.value).localeCompare(String(b.name || b.value), undefined, { numeric: true }))
        .map((f) => {
          const nm = f.name || f.value;
          return {
            name: nm,
            path: `${folderReal}/${nm}`,
            story_slug: cleanSlug,
            prompt: "",
            blob: null,
            blobUrl: "",
          };
        });
    }

    if (candidateImages.length === 0) {
      generationError = $_("civitai_err_no_scenes", {}, "No image frames found in this story folder to publish.");
      return;
    }

    const parsedMeta = parseStoryReadmeMeta(readmeTxt);
    // Normalize chronological ascending filename order as baseline (gallery `items` may be newest-first)
    const chronoImages = [...candidateImages].sort((a, b) =>
      String(a.name || "").localeCompare(String(b.name || ""), undefined, { numeric: true })
    );
    const byLower = new Map(chronoImages.map((img) => [img.name.toLowerCase(), img]));

    // Prefer canonical `story.json` scene order when available; only use `Readme.md` order
    // when it covers the full folder (so unreferenced mid-story images are never appended AFTER the finale).
    const storySceneNames = Array.isArray(storyJson?.scenes)
      ? storyJson.scenes
          .map((sc) => {
            const raw = String(sc?.image_name || sc?.image_path || "").trim();
            return raw ? raw.split("/").pop() : "";
          })
          .filter(Boolean)
      : [];

    const ordered = [];
    const picked = new Set();
    const pushByName = (refName) => {
      const m = byLower.get(String(refName || "").toLowerCase());
      if (m && !picked.has(m.name.toLowerCase())) {
        picked.add(m.name.toLowerCase());
        ordered.push(m);
      }
    };

    if (storySceneNames.length > 0) {
      for (const nm of storySceneNames) pushByName(nm);
    } else if (parsedMeta.referencedFiles.length >= chronoImages.length && parsedMeta.referencedFiles.length > 0) {
      for (const refName of parsedMeta.referencedFiles) pushByName(refName);
    }
    for (const img of chronoImages) {
      if (!picked.has(img.name.toLowerCase())) {
        picked.add(img.name.toLowerCase());
        ordered.push(img);
      }
    }

    civitaiPubMode = "story";
    civitaiPubItems = ordered.slice(0, 20);
    civitaiPubTitle = (
      parsedMeta.title ||
      storyJson?.story_title ||
      cleanSlug.replace(/_/g, " ")
    ).trim();
    civitaiPubDetail = (
      parsedMeta.cleanDetail ||
      (Array.isArray(storyJson?.scenes)
        ? storyJson.scenes
            .map((s) => (s.narrative ? `${s.title ? `**${s.scene_number}. ${s.title}**\n` : ""}${s.narrative}` : ""))
            .filter(Boolean)
            .join("\n\n")
        : "")
    ).trim();
    civitaiPubTags = "";
    civitaiPubPersonaId = (selectedPersona && selectedPersona.id !== "none") ? selectedPersona.id : "";
    civitaiPubError = "";
    civitaiPubResult = null;

    if (!civitaiPubAccountId) {
      let savedAcc = "";
      try { savedAcc = window.localStorage.getItem("omc_civitai_pub_account") || ""; } catch (_) {}
      if (savedAcc && (effectiveCivitaiAccounts || []).some((a) => a.id === savedAcc)) {
        civitaiPubAccountId = savedAcc;
      } else if (effectiveCivitaiAccounts && effectiveCivitaiAccounts.length > 0) {
        civitaiPubAccountId = effectiveCivitaiAccounts[0].id;
      } else if (civitaiAccounts && civitaiAccounts.length > 0) {
        civitaiPubAccountId = civitaiAccounts[0].id;
      } else {
        civitaiPubAccountId = "custom";
      }
    }
    showCivitaiPublishModal = true;
  }

  async function submitCivitaiPublish() {
    if (isPublishingCivitai || !civitaiPubItems.length) return;
    const rawCustomTok = civitaiPubCustomToken.trim();
    if (civitaiPubAccountId === "custom" && !rawCustomTok) {
      civitaiPubError = $_("civitai_err_missing_token", {}, "Enter a CivitAI API key (or add one in Settings → MCP API Keys).");
      return;
    }
    isPublishingCivitai = true;
    civitaiPubError = "";
    civitaiPubResult = null;

    try {
      if (typeof window !== "undefined" && civitaiPubAccountId && civitaiPubAccountId !== "custom") {
        try {
          window.localStorage.setItem("omc_civitai_pub_account", civitaiPubAccountId);
        } catch (_) {
          try { window.sessionStorage.setItem("omc_civitai_pub_account", civitaiPubAccountId); } catch (__) {}
        }
      }

      const targetDev = resolveDevice();
      const isAiNodeTarget = Boolean(targetDev && targetDev.isAiNode);
      const drive = getTargetDrive();
      const fetchFn = getKreaFetch();

      const payloadImages = [];
      for (const it of civitaiPubItems) {
        const entry = {
          image_name: it.name || it.image_name || "creation.png",
          image_path: it.path || it.image_path || "",
          story_slug: it.story_slug || it.subfolder || activeStorySubfolder || "",
          prompt: it.prompt || ""
        };

        if (!isAiNodeTarget) {
          if (it.blob instanceof Blob) {
            entry.data_b64 = await blobToDataUrl(it.blob);
          }
          if (!entry.data_b64 && it.blobUrl) {
            entry.data_b64 = await blobToDataUrl(it.blobUrl);
          }
          if (!entry.data_b64 && entry.image_path) {
            const tmpBlobUrl = await fetchImageBlobViaWebRTC(entry.image_path, "").catch(() => null);
            if (tmpBlobUrl) {
              entry.data_b64 = await blobToDataUrl(tmpBlobUrl);
              try {
                if (typeof tmpBlobUrl === "string" && tmpBlobUrl.startsWith("blob:")) {
                  URL.revokeObjectURL(tmpBlobUrl);
                }
              } catch (_) {}
            }
          }
          if (!entry.data_b64 && entry.image_path && httpDrive && typeof httpDrive.fetch === "function") {
            try {
              const r = await httpDrive.fetch(entry.image_path);
              if (r && r.ok) entry.data_b64 = await blobToDataUrl(await r.blob());
            } catch (_) {}
          }
          if (!entry.data_b64 && entry.image_path && drive && typeof drive.homeRead === "function") {
            try {
              const b64 = await drive.homeRead(entry.image_path);
              if (b64) entry.data_b64 = b64;
            } catch (_) {}
          }
        }
        payloadImages.push(entry);
      }

      const mcpPayload = getMcpPayload();
      const res = await fetchFn("/krea/civitai/publish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          images: payloadImages,
          title: civitaiPubTitle.trim(),
          detail: civitaiPubDetail.trim(),
          tags: civitaiPubTags.trim(),
          publish: Boolean(civitaiPubImmediate),
          include_meta: Boolean(civitaiPubIncludeMeta),
          account_id: civitaiPubAccountId === "custom" ? "" : civitaiPubAccountId,
          custom_token: civitaiPubAccountId === "custom" ? rawCustomTok : "",
          persona_id: civitaiPubPersonaId || "",
          mcp_keys: mcpPayload,
          settings: { mcp_keys: mcpPayload }
        })
      });

      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || data.error || `HTTP ${res.status}`);
      }
      civitaiPubResult = data;
      if (civitaiPubAccountId === "custom" && rawCustomTok && civitaiPubSaveKey) {
        try {
          const byApp = ($mcpKeysStore && $mcpKeysStore.byApp) || {};
          const existingMatch = Object.values(byApp).find((a) => a && a.key === rawCustomTok);
          let savedAppId = existingMatch ? existingMatch.appId : "";
          if (!savedAppId) {
            const uname = String(data.username || "").trim();
            const slug = uname.toLowerCase().replace(/[^a-z0-9_-]/g, "_");
            if (!byApp["civitai"]) {
              savedAppId = "civitai";
            } else if (slug) {
              savedAppId = `civitai_${slug}`;
            } else {
              savedAppId = `civitai_${Date.now().toString(36)}`;
            }
            const accLabel = uname ? `CivitAI (@${uname})` : "CivitAI";
            await saveMcpAppKey(savedAppId, {
              name: accLabel,
              url: "https://civitai.com/user/account",
              key: rawCustomTok
            });
          }
          await refreshCivitaiAccounts();
          civitaiPubAccountId = savedAppId;
          civitaiPubCustomToken = "";
          if (typeof window !== "undefined") {
            try { window.localStorage.setItem("omc_civitai_pub_account", savedAppId); } catch (_) {
              try { window.sessionStorage.setItem("omc_civitai_pub_account", savedAppId); } catch (__) {}
            }
          }
        } catch (_) {}
      }
      if (civitaiPubMode === "single" && civitaiPubItems[0]) {
        civitaiPubItems[0].civitaiPostUrl = data.post_url;
        items = [...items];
      }
    } catch (err) {
      civitaiPubError = err.message || String(err);
    } finally {
      isPublishingCivitai = false;
    }
  }

  async function ensureItemPromptAndTitle(item) {
    if (!item) return;
    if (item.readmeLoaded && item.title && item.title !== item.name.replace(/\.[^.]+$/, "") && item.prompt && item.description) return;
    if (item.path && sidecarReadmeCache.has(item.path)) {
      const c = sidecarReadmeCache.get(item.path);
      if (c.title) item.title = c.title;
      if (c.prompt) item.prompt = c.prompt;
      if (c.description) item.description = c.description;
      item.sensitive = Boolean(c.sensitive);
      item.readmeLoaded = true;
      return;
    }
    const { readmePath, baseName } = resolveItemReadmeLocation(item);
    try {
      const drive = getTargetDrive();
      let txt = "";
      if (drive && (drive.isConnected || drive.status === "connected")) {
        const candidate = await readDriveText(drive, readmePath).catch(() => null);
        if (candidate && !isHtmlFallbackResponse(candidate)) txt = candidate;
      }
      if (!txt && httpDrive && typeof httpDrive.fetch === "function") {
        const resp = await httpDrive.fetch(readmePath).catch(() => null);
        if (resp && resp.ok) {
          const ct = resp.headers?.get?.("content-type") || "";
          const candidate = await resp.text().catch(() => "");
          if (candidate && !isHtmlFallbackResponse(candidate, ct)) txt = candidate;
        }
      }
      if (!txt && typeof window !== "undefined") {
        const resp = await window.fetch(`/generated/${baseName}`).catch(() => null);
        if (resp && resp.ok) {
          const ct = resp.headers?.get?.("content-type") || "";
          const candidate = await resp.text().catch(() => "");
          if (candidate && !isHtmlFallbackResponse(candidate, ct)) txt = candidate;
        }
      }
      if (txt) {
        applyParsedSidecarToItem(item, txt);
      } else {
        item.readmeLoaded = true;
      }
    } catch (_) {
      item.readmeLoaded = true;
    }
  }

  function copyPrompt(text, id) {
    if (!navigator.clipboard || !text) return;
    navigator.clipboard.writeText(text).then(() => {
      copiedPromptId = id;
      setTimeout(() => { copiedPromptId = null; }, 2000);
    });
  }

  function repeatPrompt(text, item = null) {
    if (!text) return;
    promptText = text;
    if (item?.persona) {
      const match = personas.find(
        (p) => p.name && (p.name.toLowerCase() === item.persona.toLowerCase() || item.persona.toLowerCase().includes(p.name.toLowerCase()))
      );
      if (match && !selectedPersonas.some((sp) => sp.id === match.id)) {
        selectedPersonas = [match];
      }
    }
    activeTab = "studio";
    tick().then(() => {
      if (textareaEl) {
        textareaEl.focus();
        resizeTextarea();
      }
    });
  }

  async function openGallery(activeItem, scopeItems = null) {
    if (activeItem && effectiveContentMode !== "fun") {
      if (!activeItem.sensitive && activeItem.hasSidecarReadme && !activeItem.readmeLoaded) {
        await ensureItemPromptAndTitle(activeItem);
        items = [...items];
      }
      if (activeItem.sensitive) {
        return;
      }
    }
    if (activeItem && activeItem.isVideo) {
      await ensureItemPromptAndTitle(activeItem);
      openVideoInViewer(activeItem, scopeItems);
      return;
    }

    const pool = Array.isArray(scopeItems) && scopeItems.length > 0 ? scopeItems : items;
    const validItems = pool.filter(
      (it) =>
        it &&
        !it.isVideo &&
        (effectiveContentMode === "fun" || (!it.sensitive && !(it.hasSidecarReadme && !it.readmeLoaded))) &&
        (it.blobUrl || it.url || it.path || it.id)
    );
    if (!validItems.length) return;

    if (activeItem) {
      await ensureItemPromptAndTitle(activeItem);
      const swReady = typeof navigator !== "undefined" && navigator.serviceWorker && navigator.serviceWorker.controller;
      if (!activeItem.blobUrl && (!swReady || activeItem.thumbBlobUrl)) {
        const fullBlob = await fetchImageBlobViaWebRTC(activeItem.path, "");
        if (fullBlob) {
          activeItem.blobUrl = fullBlob;
          imageBlobCache[activeItem.path] = fullBlob;
          imageBlobCache[activeItem.name] = fullBlob;
        }
      }
    }

    let startIndex = 0;
    if (activeItem) {
      const idx = validItems.findIndex((it) => it.id === activeItem.id);
      if (idx !== -1) startIndex = idx;
    }

    if (lgPagination) {
      try { lgPagination.cleanup(); } catch (_) {}
      lgPagination = null;
    }
    if (lgInstance) {
      try { lgInstance.destroy(); } catch (_) {}
      lgInstance = null;
    }

    const escapeCaption = (s) => String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
    const dynamicEl = validItems.map((it) => {
      const srcUrl = it.blobUrl || getViewImageUrl(it);
      const thumbUrl = it.thumbBlobUrl || it.blobUrl || getThumbnailUrl(it);
      const rawTitle = (it.title || "").trim();
      const rawDesc = (it.description || it.prompt || "").trim();
      const title = isJustFileName(rawTitle, it.name, it.path) ? "" : rawTitle;
      const desc = isJustFileName(rawDesc, it.name, it.path) ? "" : rawDesc;
      let descHtml = "";
      if (title && desc) {
        descHtml = `<div class="omd-gallery-caption"><h4>${escapeCaption(title)}</h4><p>${escapeCaption(desc)}</p></div>`;
      } else if (title) {
        descHtml = `<div class="omd-gallery-caption"><h4>${escapeCaption(title)}</h4></div>`;
      } else if (desc) {
        descHtml = `<div class="omd-gallery-caption"><p>${escapeCaption(desc)}</p></div>`;
      }
      return {
        src: srcUrl,
        thumb: thumbUrl,
        downloadUrl: it.blobUrl || `${getFullImageUrl(it)}?download=true`,
        subHtml: descHtml,
        title: title,
        description: desc,
        name: it.name,
        path: it.path
      };
    });

    const galleryDiv = document.createElement("div");
    document.body.appendChild(galleryDiv);

    lgPagination = setupGalleryPagination(galleryDiv, dynamicEl, startIndex);

    lgInstance = lightGallery(galleryDiv, {
      licenseKey: "GPLv3",
      dynamic: true,
      dynamicEl,
      download: true,
      counter: true,
      closable: true,
      showCloseIcon: true,
      escKey: true,
      swipeToClose: true,
      slideEndAnimation: true,
      mobileSettings: {
        controls: false,
        showCloseIcon: true,
        download: true,
      },
    });
    lgPagination.setInstance(lgInstance);

    const ensureSlideFullBlob = async (idx) => {
      const it = validItems[idx];
      if (!it || it.blobUrl) return;
      const swReady = typeof navigator !== "undefined" && navigator.serviceWorker && navigator.serviceWorker.controller;
      if (swReady && !it.thumbBlobUrl) return;
      const fullBlob = await fetchImageBlobViaWebRTC(it.path, "");
      if (fullBlob) {
        it.blobUrl = fullBlob;
        imageBlobCache[it.path] = fullBlob;
        imageBlobCache[it.name] = fullBlob;
        if (dynamicEl[idx]) {
          dynamicEl[idx].src = fullBlob;
          dynamicEl[idx].downloadUrl = fullBlob;
        }
        const imgEl = document.querySelector(`.lg-current .lg-image, .lg-item[data-lg-item-id="${idx}"] .lg-image`);
        if (imgEl && imgEl.src !== fullBlob) {
          imgEl.src = fullBlob;
        }
      }
    };
    galleryDiv.addEventListener("lgAfterSlide", (ev) => {
      const idx = ev?.detail?.index;
      if (typeof idx === "number") ensureSlideFullBlob(idx).catch(() => {});
    });

    let closedFromBack = false;
    if (kreaLightboxBackToken) {
      dismissSubViewHistory(kreaLightboxBackToken, { popHistory: false });
      kreaLightboxBackToken = "";
    }
    kreaLightboxBackToken = pushSubViewHistory("krea-lightbox", () => {
      closedFromBack = true;
      kreaLightboxBackToken = "";
      if (lgInstance) {
        try { lgInstance.closeGallery(); } catch (_) {}
      }
    });

    const cleanupGalleryModal = () => {
      try {
        if (lgPagination) lgPagination.cleanup();
        if (lgInstance) lgInstance.destroy();
      } catch (_) {}
      lgPagination = null;
      lgInstance = null;
      if (galleryDiv.parentNode) galleryDiv.parentNode.removeChild(galleryDiv);
      if (kreaLightboxBackToken && !closedFromBack) {
        const tok = kreaLightboxBackToken;
        kreaLightboxBackToken = "";
        dismissSubViewHistory(tok, { popHistory: true });
      }
    };

    galleryDiv.addEventListener("lgAfterClose", cleanupGalleryModal);
    galleryDiv.addEventListener("onCloseAfter", cleanupGalleryModal);

    lgInstance.openGallery(startIndex);
  }

  function initLightGallery() {
    // Gallery uses dynamic openGallery(item) modal viewer
  }

  function handleSwitchToCreations() {
    dispatch("switch-creations");
  }

  // =========================================================================
  // 🎬 AI DIRECTOR'S CHAIR FUNCTIONS (Prompt Co-Pilot & Multi-Scene Storyboard)
  // =========================================================================
  let directorWidth = typeof localStorage !== "undefined"
    ? Math.max(320, Math.min(780, parseInt(localStorage.getItem("krea_director_width_v1") || "390", 10) || 390))
    : 390;
  let isResizingDirector = false;

  function startDirectorResize(e) {
    if (innerWidth <= 960) return;
    e.preventDefault();
    isResizingDirector = true;
    const startX = e.clientX;
    const startW = directorWidth;
    const prevUserSelect = document.body.style.userSelect;
    const prevCursor = document.body.style.cursor;
    document.body.style.userSelect = "none";
    document.body.style.cursor = "col-resize";

    const onMove = (ev) => {
      if (typeof ev.clientX !== "number") return;
      const delta = startX - ev.clientX;
      const maxW = Math.max(360, Math.min(820, Math.floor(window.innerWidth * 0.58)));
      directorWidth = Math.max(320, Math.min(maxW, startW + delta));
      resizeDirectorTextarea();
    };

    const onUp = () => {
      isResizingDirector = false;
      document.body.style.userSelect = prevUserSelect;
      document.body.style.cursor = prevCursor;
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onUp);
      try {
        localStorage.setItem("krea_director_width_v1", String(Math.round(directorWidth)));
      } catch (_) {}
    };

    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onUp);
  }

  function resetDirectorWidth() {
    directorWidth = 390;
    try {
      localStorage.setItem("krea_director_width_v1", "390");
    } catch (_) {}
    tick().then(resizeDirectorTextarea);
  }

  function scrollDirectorFeedToBottom() {
    tick().then(() => {
      if (directorFeedEl) {
        directorFeedEl.scrollTop = directorFeedEl.scrollHeight;
      }
      if (typeof requestAnimationFrame === "function") {
        requestAnimationFrame(() => {
          if (directorFeedEl) {
            directorFeedEl.scrollTop = directorFeedEl.scrollHeight;
          }
        });
      }
    });
  }

  function toggleDirectorPanel() {
    if (!canShowDirector) {
      showDirectorPanel = false;
      return;
    }
    if (!canShowDirectorStoryboard) {
      directorTab = "prompt";
    }
    showDirectorPanel = !showDirectorPanel;
    try {
      localStorage.setItem("krea_director_open_v1", showDirectorPanel ? "1" : "0");
    } catch (_) {}
    if (showDirectorPanel) {
      if (canShowDirectorStoryboard) {
        loadSavedStories().catch(() => {});
      }
      scrollDirectorFeedToBottom();
      tick().then(() => {
        resizeDirectorTextarea();
        if (directorTab === "prompt" && directorInputEl) directorInputEl.focus();
      });
    }
  }

  function pushPromptUndo(prevText) {
    const val = (prevText || "").trim();
    if (!val) return;
    if (promptUndoStack[promptUndoStack.length - 1] === val) return;
    promptUndoStack = [...promptUndoStack.slice(-14), val];
  }

  function undoDirectorPrompt() {
    if (promptUndoStack.length === 0) return;
    const prev = promptUndoStack[promptUndoStack.length - 1];
    promptUndoStack = promptUndoStack.slice(0, -1);
    promptText = prev;
    tick().then(resizeTextarea);
  }

  function applyDirectorQuickHint(template) {
    directorInput = template;
    tick().then(() => {
      resizeDirectorTextarea();
      if (directorInputEl) {
        directorInputEl.focus();
        directorInputEl.selectionStart = directorInputEl.selectionEnd = directorInput.length;
      }
    });
  }

  function applyDirectorSnapshot(snapText, snapSettings = null) {
    if (!snapText) return;
    if (snapSettings) {
      applyImportedSettings(snapSettings);
    }
    pushPromptUndo(promptText);
    promptText = snapText;
    tick().then(resizeTextarea);
  }

  let isDirectorImportingCivitai = false;

  async function askDirectorPrompt(andGenerate = false, opts = {}) {
    const isRework = Boolean(opts?.isRework);
    const hasOverride = typeof opts?.overrideInstruction === "string" && opts.overrideInstruction.trim().length > 0;
    const instr = (hasOverride ? opts.overrideInstruction : (directorInput || "")).trim();
    if (!instr || isDirectorThinking) return;
    isDirectorThinking = true;
    const basePrompt = typeof opts?.basePrompt === "string" ? opts.basePrompt.trim() : (promptText || "").trim();
    isDirectorImportingCivitai = CIVITAI_URL_REGEX.test(instr) || CIVITAI_URL_REGEX.test(basePrompt);

    const activeSeatKey = activeDirector?.seatKey || "default";
    const activeDirName = activeDirector?.name || "June";
    if (!isRework) {
      const userMsg = {
        id: "dm_" + Date.now(),
        role: "user",
        text: (opts?.displayLabel || instr),
        ts: Date.now()
      };
      directorMessages = [...directorMessages, userMsg];
      persistDirectorHistory(activeSeatKey, directorMessages);
      if (!hasOverride) directorInput = "";
    }
    await tick();
    resizeDirectorTextarea();
    if (directorFeedEl) directorFeedEl.scrollTop = directorFeedEl.scrollHeight;

    try {
      const fetchFn = getKreaFetch();
      const archetypesStr = (activeArchetypeObjs || []).map((a) => `${a.label} (${a.id})`).join(", ");
      const stylesStr = (activeStyleObjs || []).filter((s) => s.id !== "none").map((s) => s.name || s.label).join(", ");
      const mcpPayload = getMcpPayload();
      const chatHist = directorMessages
        .slice(-7, -1)
        .filter((m) => !m.isError)
        .map((m) => ({
          role: m.role,
          content: m.role === "assistant" && m.promptSnapshot ? `${m.text}\nPrompt: ${m.promptSnapshot}` : m.text
        }));

      const directorRefImgs = (attachedReferences || [])
        .slice(0, 3)
        .map((r) => r?.dataUrl || r?.preview || "")
        .filter((v) => typeof v === "string" && v.length > 0);

      const res = await fetchFn("/krea/director/prompt", {
        method: "POST",
        headers: buildAuthHeaders(),
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          instruction: instr,
          current_prompt: basePrompt,
          base_model: sliders.base_model || "realism",
          persona_name: selectedPersonas.map((p) => p.name).join(", "),
          persona_prompt: selectedPersonas.map((p) => p.prompt || p.passport || "").join("; "),
          persona_personality: selectedPersonas.map((p) => p.personality || "").filter(Boolean).join("; "),
          director_name: activeDirName,
          director_title: activeDirector?.title || "",
          director_personality: activeDirector?.personality || "",
          director_is_custom_persona: Boolean(activeDirector?.isCustom),
          director_mode: directorArtMode || "auto",
          styles: stylesStr,
          archetypes: archetypesStr,
          history: chatHist,
          reference_images: directorRefImgs.length > 0 ? directorRefImgs : undefined,
          extend_video: (studioEngineMode === "video" && extendingVideoItem?.videoSource) ? extendingVideoItem.videoSource : undefined,
          video_ref_mode: studioEngineMode === "video" ? videoRefMode : undefined,
          warmup_gpu: Boolean(andGenerate),
          mcp_keys: mcpPayload,
          settings: {
            language: $locale || "ru",
            content_mode: effectiveContentMode,
            mcp_keys: mcpPayload,
            ...getClientHordeSettings()
          }
        })
      });

      if (!res || !res.ok) {
        let errTxt = res ? `HTTP ${res.status}` : $_("krea_err_no_response", {}, "No response from server");
        if (res) {
          try {
            const ed = await res.json();
            errTxt = ed.detail || ed.error || errTxt;
          } catch (_) {}
        }
        throw new Error(errTxt);
      }

      const data = await res.json();
      if (data && data.applied_settings) {
        applyImportedSettings(data.applied_settings);
      }
      if (data && data.prompt) {
        pushPromptUndo(promptText);
        promptText = data.prompt.trim();
        await tick();
        resizeTextarea();
      }
      directorMessages = [
        ...directorMessages,
        {
          id: "da_" + Date.now(),
          role: "assistant",
          text: data.reply || $_("krea_dir_prompt_updated", {}, "Prompt updated!"),
          promptSnapshot: (data.prompt || promptText || "").trim(),
          prevPrompt: basePrompt,
          sourceInstruction: instr,
          appliedSettings: data.applied_settings || null,
          directorName: activeDirName,
          ts: Date.now()
        }
      ];
      await persistDirectorHistory(activeSeatKey, directorMessages);

      await tick();
      if (directorFeedEl) directorFeedEl.scrollTop = directorFeedEl.scrollHeight;

      if (andGenerate && promptText.trim()) {
        await runGeneration();
      }
    } catch (err) {
      directorMessages = [
        ...directorMessages,
        {
          id: "de_" + Date.now(),
          role: "assistant",
          isError: true,
          prevPrompt: basePrompt,
          sourceInstruction: instr,
          text: $_("krea_dir_error_prefix", { err: err.message || err }, `Error: ${err.message || err}`)
        }
      ];
    } finally {
      isDirectorThinking = false;
      isDirectorImportingCivitai = false;
    }
  }

  async function reworkDirectorMessage(msgId) {
    if (isDirectorThinking) return;
    const msgIdx = directorMessages.findIndex((m) => m.id === msgId);
    if (msgIdx < 0) return;
    const targetMsg = directorMessages[msgIdx];
    let userIdx = -1;
    for (let i = msgIdx - 1; i >= 0; i--) {
      if (directorMessages[i]?.role === "user") {
        userIdx = i;
        break;
      }
    }
    const instr = (targetMsg?.sourceInstruction || (userIdx >= 0 ? directorMessages[userIdx]?.text : "") || "").trim();
    if (!instr) return;

    let basePrompt = "";
    if (typeof targetMsg?.prevPrompt === "string") {
      basePrompt = targetMsg.prevPrompt;
    } else {
      for (let i = (userIdx >= 0 ? userIdx : msgIdx) - 1; i >= 0; i--) {
        if (directorMessages[i]?.role === "assistant" && directorMessages[i]?.promptSnapshot) {
          basePrompt = directorMessages[i].promptSnapshot;
          break;
        }
      }
    }

    const activeSeatKey = activeDirector?.seatKey || "default";
    // Keep up through the triggering user message and drop the old reply (and any turns after it)
    const cutEnd = userIdx >= 0 ? userIdx + 1 : msgIdx;
    directorMessages = directorMessages.slice(0, cutEnd);
    persistDirectorHistory(activeSeatKey, directorMessages);

    if (basePrompt !== (promptText || "").trim()) {
      pushPromptUndo(promptText);
      promptText = basePrompt;
      await tick();
      resizeTextarea();
    }

    await askDirectorPrompt(false, {
      isRework: true,
      overrideInstruction: instr,
      basePrompt
    });
  }

  function saveSettingPreset() {
    const clean = (storySetting || "").trim();
    if (!clean) return;
    const label = (storyTitle || clean.slice(0, 32)).trim();
    const entry = { id: "sp_" + Date.now(), label, setting: clean };
    savedSettingPresets = [entry, ...savedSettingPresets.filter((x) => x.setting !== clean)].slice(0, 15);
    try {
      localStorage.setItem("krea_saved_settings_v1", JSON.stringify(savedSettingPresets));
    } catch (_) {}
  }

  function deleteSettingPreset(id) {
    savedSettingPresets = savedSettingPresets.filter((x) => x.id !== id);
    try {
      localStorage.setItem("krea_saved_settings_v1", JSON.stringify(savedSettingPresets));
    } catch (_) {}
  }

  function saveActiveDraftStoryToLocal() {
    try {
      const draft = {
        storyTitle,
        storySlug,
        storySetting,
        storyIdea,
        storySceneCount,
        storyScenes: storyScenes.map((s) => ({
          scene_number: s.scene_number,
          title: s.title,
          narrative: s.narrative,
          visual_prompt: s.visual_prompt,
          aspect: s.aspect,
          image_name: s.image_name || "",
          image_path: s.image_path || "",
          video_name: s.video_name || "",
          video_path: s.video_path || "",
          video_duration: s.video_duration || 0,
          status: s.image_name ? "done" : "draft"
        }))
      };
      localStorage.setItem("krea_active_story_draft_v1", JSON.stringify(draft));
    } catch (_) {}
  }

  $: storyTotalShots = storyScenes.length;
  $: storyKeyframesCount = storyScenes.filter((s) => s.image_name || s.blobUrl || s.image_path).length;
  $: storyClipsCount = storyScenes.filter((s) => s.video_name || s.video_path).length;
  $: storyTotalDurationSec = storyScenes.reduce((acc, s) => acc + (Number(s.duration) || Number(videoDuration) || 5), 0);

  async function planVideoStoryboardFromPrompt(seedOverride = "") {
    if (!canShowDirectorStoryboard) return;
    const seedText = (seedOverride || directorInput || promptText || "").trim();
    showDirectorPanel = true;
    directorTab = "storyboard";
    loadSavedStories().catch(() => {});
    if (seedText) {
      storyIdea = seedText;
      if (storyScenes.length === 0) {
        storySceneCount = Math.min(Math.max(Number(storySceneCount) || 4, 3), 4);
      }
      saveActiveDraftStoryToLocal();
      await planOrContinueStory("plan");
    } else {
      isSetupCollapsed = false;
    }
  }

  async function planOrContinueStory(mode = "plan") {
    if (isPlanningStory) return;
    if (mode === "plan" && !storySetting.trim() && !storyIdea.trim()) {
      alert($_("krea_story_err_empty_idea", {}, "Briefly describe the setting or story idea."));
      return;
    }
    isPlanningStory = true;
    try {
      const fetchFn = getKreaFetch();
      const mcpPayload = getMcpPayload();
      const archetypesStr = (activeArchetypeObjs || []).map((a) => `${a.label} (${a.id})`).join(", ");
      const stylesStr = (activeStyleObjs || []).filter((s) => s.id !== "none").map((s) => s.name || s.label).join(", ");
      const personasPayload = selectedPersonas.map((p) => ({
        id: p.id,
        name: p.name,
        title: p.title || "",
        prompt: p.prompt || p.passport || "",
        personality: p.personality || ""
      }));

      const res = await fetchFn("/krea/director/storyboard", {
        method: "POST",
        headers: buildAuthHeaders(),
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          action: mode === "continue" && storyScenes.length > 0 ? "continue" : "plan",
          story_title: storyTitle.trim(),
          setting: storySetting.trim(),
          idea: storyIdea.trim(),
          scene_count: Number(storySceneCount) || 4,
          base_model: sliders.base_model || "realism",
          personas: personasPayload,
          styles: stylesStr,
          archetypes: archetypesStr,
          existing_scenes: mode === "continue" ? storyScenes : null,
          warmup_gpu: false,
          mcp_keys: mcpPayload,
          settings: {
            language: $locale || "ru",
            content_mode: effectiveContentMode,
            mcp_keys: mcpPayload,
            ...getClientHordeSettings()
          }
        })
      });

      if (!res || !res.ok) {
        let errTxt = res ? `HTTP ${res.status}` : $_("krea_err_no_response", {}, "No response from server");
        if (res) {
          try {
            const ed = await res.json();
            errTxt = ed.detail || ed.error || errTxt;
          } catch (_) {}
        }
        throw new Error(errTxt);
      }

      const data = await res.json();
      if (!storyTitle.trim() && data.story_title) storyTitle = data.story_title;
      if (!storySlug.trim() && data.story_slug) storySlug = data.story_slug;
      if (!storySetting.trim() && data.setting) storySetting = data.setting;

      const mappedNew = (data.scenes || []).map((sc, i) => ({
        id: `sc_${Date.now()}_${i}`,
        scene_number: sc.scene_number || ((mode === "continue" ? storyScenes.length : 0) + i + 1),
        title: sc.title || $_("krea_story_scene_num", { num: i + 1 }, `Scene ${i + 1}`),
        narrative: sc.narrative || "",
        visual_prompt: sc.visual_prompt || "",
        aspect: sc.aspect || sliders.aspect || "864x1152",
        duration: VALID_VIDEO_DURATIONS.includes(Number(sc.duration)) ? Number(sc.duration) : (videoDuration || 5),
        status: "draft",
        image_name: "",
        image_path: "",
        blobUrl: null,
        showPrompt: false,
        showRefine: false,
        refineText: "",
        usePrevRef: (mode === "continue" && storyScenes.length > 0) || i > 0
      }));

      if (mode === "continue" && storyScenes.length > 0) {
        storyScenes = [...storyScenes, ...mappedNew];
        storyIdea = "";
      } else {
        storyScenes = mappedNew;
        if (data.story_slug) storySlug = data.story_slug;
        if (data.story_title) storyTitle = data.story_title;
      }
      isSetupCollapsed = true;
      saveActiveDraftStoryToLocal();
      await persistCurrentStory(true);
    } catch (err) {
      alert($_("krea_story_err_plan", { err: err.message || err }, `Failed to plan storyboard: ${err.message || err}`));
    } finally {
      isPlanningStory = false;
    }
  }

  async function refineSingleScene(idx) {
    const sc = storyScenes[idx];
    if (!sc || refiningSceneIdx !== -1) return;
    const instr = (sc.refineText || "").trim();
    if (!instr) return;

    refiningSceneIdx = idx;
    try {
      const fetchFn = getKreaFetch();
      const mcpPayload = getMcpPayload();
      const res = await fetchFn("/krea/director/storyboard", {
        method: "POST",
        headers: buildAuthHeaders(),
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          action: "refine_scene",
          story_title: storyTitle.trim(),
          setting: storySetting.trim(),
          idea: instr,
          base_model: sliders.base_model || "realism",
          personas: selectedPersonas.map((p) => ({ name: p.name, title: p.title || "", prompt: p.prompt || "", personality: p.personality || "" })),
          existing_scenes: storyScenes,
          target_scene_index: idx,
          warmup_gpu: false,
          mcp_keys: mcpPayload,
          settings: { language: $locale || "ru", content_mode: effectiveContentMode, mcp_keys: mcpPayload, ...getClientHordeSettings() }
        })
      });
      if (!res || !res.ok) throw new Error(res ? `HTTP ${res.status}` : $_("krea_err_network", {}, "Network error"));
      const data = await res.json();
      if (data && data.scene) {
        storyScenes[idx] = {
          ...storyScenes[idx],
          title: data.scene.title || sc.title,
          narrative: data.scene.narrative || sc.narrative,
          visual_prompt: data.scene.visual_prompt || sc.visual_prompt,
          aspect: data.scene.aspect || sc.aspect,
          refineText: "",
          showRefine: false
        };
        storyScenes = [...storyScenes];
        saveActiveDraftStoryToLocal();
      }
    } catch (err) {
      alert($_("krea_story_err_refine", { err: err.message || err }, `Failed to update scene: ${err.message || err}`));
    } finally {
      refiningSceneIdx = -1;
    }
  }

  function removeStoryScene(idx) {
    storyScenes = storyScenes
      .filter((_, i) => i !== idx)
      .map((s, i) => ({ ...s, scene_number: i + 1 }));
    saveActiveDraftStoryToLocal();
  }

  function addManualStoryScene() {
    const nextNum = storyScenes.length + 1;
    storyScenes = [
      ...storyScenes,
      {
        id: `sc_${Date.now()}_${nextNum}`,
        scene_number: nextNum,
        title: $_("krea_story_scene_num", { num: nextNum }, `Scene ${nextNum}`),
        narrative: "",
        visual_prompt: "",
        aspect: sliders.aspect || "864x1152",
        duration: videoDuration || 5,
        status: "draft",
        image_name: "",
        image_path: "",
        blobUrl: null,
        showPrompt: true,
        showRefine: false,
        refineText: "",
        usePrevRef: storyScenes.length > 0
      }
    ];
    saveActiveDraftStoryToLocal();
  }

  async function persistCurrentStory(silent = false) {
    if (storyScenes.length === 0 && !storyTitle.trim()) return null;
    isSavingStory = true;
    try {
      const fetchFn = getKreaFetch();
      const mcpPayload = getMcpPayload();
      const baseStorage = getBaseStorage();
      const cleanScenes = storyScenes.map((s, i) => ({
        scene_number: s.scene_number || i + 1,
        title: s.title || $_("krea_story_scene_num", { num: i + 1 }, `Scene ${i + 1}`),
        narrative: s.narrative || "",
        visual_prompt: s.visual_prompt || "",
        aspect: s.aspect || "864x1152",
        image_name: s.image_name || "",
        image_path: s.image_path || ""
      }));

      const res = await fetchFn("/krea/story/save", {
        method: "POST",
        headers: buildAuthHeaders(),
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          story_title: storyTitle.trim() || $_("krea_story_default_title", {}, "New Story"),
          story_slug: storySlug.trim(),
          setting: storySetting.trim(),
          personas: selectedPersonas.map((p) => ({ id: p.id, name: p.name, title: p.title || "", prompt: p.prompt || "" })),
          scenes: cleanScenes,
          save_local: true,
          mcp_keys: mcpPayload,
          settings: { defaultStorage: baseStorage, mcp_keys: mcpPayload }
        })
      });

      if (res && res.ok) {
        const data = await res.json();
        if (data.story_slug) {
          storySlug = data.story_slug;
          if (!storyFolders.includes(storySlug)) {
            storyFolders = [...storyFolders, storySlug].sort();
          }
        }
        // Save to remote targetDrive if not saved locally on AI node
        if (!data.saved_locally && data.readme_markdown && data.story_slug) {
          const targetDrive = getTargetDrive();
          if (targetDrive) {
            try {
              const subFolder = `${getTargetFolder()}/${data.story_slug}`;
              await ensureFolderRecursive(targetDrive, subFolder);
              await writeDriveText(targetDrive, `${subFolder}/Readme.md`, data.readme_markdown);
              await writeDriveText(targetDrive, `${subFolder}/story.json`, JSON.stringify(data.story_json, null, 2));
            } catch (e) {
              console.warn("[Director] Remote story save warning:", e);
            }
          }
        }
        // Also mirror in localStorage index for instant access
        try {
          const list = JSON.parse(localStorage.getItem("krea_saved_stories_v1") || "[]");
          const entry = {
            story_slug: data.story_slug,
            story_title: storyTitle.trim() || $_("krea_story_default_title", {}, "New Story"),
            setting: storySetting.trim(),
            scene_count: cleanScenes.length,
            updated_at: new Date().toISOString(),
            story: data.story_json
          };
          const merged = [entry, ...list.filter((x) => x.story_slug !== entry.story_slug)].slice(0, 30);
          localStorage.setItem("krea_saved_stories_v1", JSON.stringify(merged));
          savedStoriesList = merged;
        } catch (_) {}
        saveActiveDraftStoryToLocal();
        return data;
      }
    } catch (err) {
      if (!silent) alert($_("krea_story_err_save", { err: err.message || err }, `Failed to save story: ${err.message || err}`));
    } finally {
      isSavingStory = false;
    }
    return null;
  }

  async function loadSavedStories() {
    let localList = [];
    try {
      localList = JSON.parse(localStorage.getItem("krea_saved_stories_v1") || "[]");
    } catch (_) {}

    try {
      const fetchFn = getKreaFetch();
      const res = await fetchFn("/krea/stories", { headers: buildAuthHeaders() });
      if (res && res.ok) {
        const data = await res.json();
        if (Array.isArray(data.stories) && data.stories.length > 0) {
          const bySlug = new Map();
          for (const st of [...data.stories, ...localList]) {
            if (st && st.story_slug && !bySlug.has(st.story_slug)) {
              bySlug.set(st.story_slug, st);
            }
          }
          savedStoriesList = Array.from(bySlug.values());
          return;
        }
      }
    } catch (_) {}
    savedStoriesList = localList;
  }

  function openSavedStory(entry) {
    if (!entry) return;
    const st = entry.story || entry;
    storyTitle = st.story_title || entry.story_title || "";
    storySlug = st.story_slug || entry.story_slug || "";
    storySetting = st.setting || entry.setting || "";
    storyIdea = "";
    const folder = getTargetFolder();
    storyScenes = (st.scenes || []).map((sc, i) => {
      const imgName = sc.image_name || "";
      const fullP = imgName && storySlug ? `${folder}/${storySlug}/${imgName}` : (sc.image_path || "");
      return {
        id: `sc_${Date.now()}_${i}`,
        scene_number: sc.scene_number || i + 1,
        title: sc.title || $_("krea_story_scene_num", { num: i + 1 }, `Scene ${i + 1}`),
        narrative: sc.narrative || "",
        visual_prompt: sc.visual_prompt || "",
        aspect: sc.aspect || "864x1152",
        status: imgName ? "done" : "draft",
        image_name: imgName,
        image_path: fullP,
        blobUrl: (fullP && imageBlobCache[fullP]) || (imgName && imageBlobCache[imgName]) || null,
        showPrompt: false,
        showRefine: false,
        refineText: ""
      };
    });
    isSetupCollapsed = storyScenes.length > 0;
    saveActiveDraftStoryToLocal();
  }

  let confirmResetStoryboard = false;
  $: hasActiveStoryboardDraft = Boolean(
    storyScenes.length > 0 ||
    storyTitle.trim() ||
    storySetting.trim() ||
    storyIdea.trim() ||
    storySlug
  );

  function startFreshStory(keepSetting = false) {
    storyTitle = "";
    storySlug = "";
    if (!keepSetting) storySetting = "";
    storyIdea = "";
    storyScenes = [];
    stitchedMovieItem = null;
    pendingStorySeedConflict = null;
    confirmResetStoryboard = false;
    isSetupCollapsed = false;
    if (!keepSetting) {
      try {
        localStorage.removeItem("krea_active_story_draft_v1");
      } catch (_) {}
    } else {
      saveActiveDraftStoryToLocal();
    }
  }

  function requestResetStoryboard() {
    if (storyScenes.length > 0) {
      confirmResetStoryboard = true;
    } else {
      startFreshStory(false);
    }
  }

  let draftStoryRestored = false;
  let pendingStorySeedConflict = null;

  function applySeedPersona(seed) {
    if (seed?.persona && (seed.persona.id || seed.persona.name)) {
      const pMatch = (personas || []).find(
        (p) =>
          (seed.persona.id && p.id === seed.persona.id) ||
          (seed.persona.name && p.name && p.name.toLowerCase() === seed.persona.name.toLowerCase())
      );
      const chosen = pMatch || seed.persona;
      if (chosen && (chosen.id || chosen.name)) {
        const exists = selectedPersonas.some(
          (sp) => (chosen.id && sp.id === chosen.id) || (chosen.name && sp.name === chosen.name)
        );
        if (!exists) selectedPersonas = [...selectedPersonas, chosen];
      }
    } else if (seed?.personaName && personas && personas.length > 0) {
      const pMatch = personas.find(
        (p) => p.name && p.name.toLowerCase() === String(seed.personaName).toLowerCase()
      );
      if (pMatch && !selectedPersonas.some((sp) => sp.id === pMatch.id)) {
        selectedPersonas = [...selectedPersonas, pMatch];
      }
    }
  }

  function buildSceneFromSeed(seed, sceneNumber) {
    const imgName = seed.image_name || (seed.image_path ? seed.image_path.split("/").pop() : "");
    const imgPath = seed.image_path || (imgName ? `generated/${imgName}` : "");
    return {
      scene_number: sceneNumber,
      title: (seed.scene_title || seed.title || "").trim() || $_("krea_story_scene_num", { num: sceneNumber }, `Scene ${sceneNumber}`),
      narrative: (seed.description || seed.narrative || "").trim(),
      visual_prompt: (seed.prompt || "").trim(),
      aspect: seed.aspect || aspectRatio || "864x1152",
      status: "done",
      image_name: imgName,
      image_path: imgPath,
      blobUrl: seed.blobUrl || (imgPath && imageBlobCache[imgPath]) || (imgName && imageBlobCache[imgName]) || null,
      showPrompt: false,
      showRefine: false,
      refineText: ""
    };
  }

  function startStoryFromSeed(seed) {
    if (!seed) return;
    pendingStorySeedConflict = null;
    directorTab = "storyboard";
    if (canShowDirector) {
      showDirectorPanel = true;
    } else {
      pendingSavedDirectorOpen = true;
    }
    storySlug = "";
    storyTitle = (seed.title || "").trim();
    storySetting = (seed.setting || seed.description || "").trim();
    storyIdea = (seed.idea || "").trim();
    stitchedMovieItem = null;
    selectedPersonas = [];
    applySeedPersona(seed);

    storyScenes = [buildSceneFromSeed(seed, 1)];
    isSetupCollapsed = false;
    saveActiveDraftStoryToLocal();
  }

  function appendSeedToStory(seed) {
    if (!seed) return;
    pendingStorySeedConflict = null;
    directorTab = "storyboard";
    if (canShowDirector) {
      showDirectorPanel = true;
    } else {
      pendingSavedDirectorOpen = true;
    }
    applySeedPersona(seed);
    const nextNum = storyScenes.length + 1;
    storyScenes = [...storyScenes, buildSceneFromSeed(seed, nextNum)];
    if (!storySetting.trim() && seed.setting) {
      storySetting = seed.setting.trim();
    }
    saveActiveDraftStoryToLocal();
  }

  function handleIncomingStorySeed(seed) {
    if (!seed) return;
    directorTab = "storyboard";
    if (canShowDirector) {
      showDirectorPanel = true;
    } else {
      pendingSavedDirectorOpen = true;
    }
    if (storyScenes.length > 0) {
      pendingStorySeedConflict = seed;
    } else {
      startStoryFromSeed(seed);
    }
  }

  function startStoryFromGalleryItem(item) {
    if (!item || item.isVideo) return;
    const rawName = item.name || (item.path ? item.path.split("/").pop() : "");
    const rawPath = item.path || (rawName ? `generated/${rawName}` : "");
    handleIncomingStorySeed({
      image_name: rawName,
      image_path: rawPath,
      blobUrl: item.blobUrl || (rawPath && imageBlobCache[rawPath]) || (rawName && imageBlobCache[rawName]) || null,
      title: item.title || "",
      description: item.description || "",
      prompt: item.prompt || "",
      setting: item.description || "",
      personaName: item.persona || ""
    });
  }

  $: if (draftStoryRestored && initialStorySeed) {
    const seedCopy = initialStorySeed;
    dispatch("story-seed-consumed");
    handleIncomingStorySeed(seedCopy);
  }

  $: if (initialEditPersona) {
    const targetPersona = initialEditPersona;
    dispatch("edit-persona-consumed");
    activeTab = "personas";
    openEditPersonaModal(targetPersona);
  }

  async function selectStorySubfolder(sub, { fromBack = false } = {}) {
    const nextSub = sub || "";
    if (!activeStorySubfolder && nextSub) {
      mainLibrarySortOrder = sortOrder;
      if (kreaStoryBackToken) {
        dismissSubViewHistory(kreaStoryBackToken, { popHistory: false });
      }
      kreaStoryBackToken = pushSubViewHistory("krea-story", () => {
        kreaStoryBackToken = "";
        selectStorySubfolder("", { fromBack: true });
      });
    } else if (activeStorySubfolder && !nextSub && kreaStoryBackToken) {
      const tok = kreaStoryBackToken;
      kreaStoryBackToken = "";
      if (!fromBack) {
        dismissSubViewHistory(tok, { popHistory: true });
      }
    }
    if (nextSub && activeKreaAlbum) {
      activeKreaAlbum = null;
    }
    activeStorySubfolder = nextSub;
    if (nextSub) {
      sortOrder = "asc"; // Show story frames in 01, 02, 03 narrative order
    } else {
      sortOrder = mainLibrarySortOrder || "desc";
    }
    if (scrollContainerEl) {
      scrollContainerEl.scrollTop = 0;
    }
    await loadCreations();
    if (sub) {
      loadActiveKreaStoryReadme(sub);
      const match = savedStoriesList.find((s) => s.story_slug === sub);
      if (match) {
        openSavedStory(match);
      } else {
        // Try reading story.json from targetDrive
        try {
          const drive = getTargetDrive();
          if (drive) {
            const raw = await readDriveText(drive, `${getTargetFolder()}/${sub}/story.json`).catch(() => null);
            if (raw) {
              const parsed = JSON.parse(raw);
              openSavedStory({ story_slug: sub, story: parsed });
            }
          }
        } catch (_) {}
      }
    }
  }

  async function shootSingleScene(idx) {
    const sc = storyScenes[idx];
    if (!sc || isGenerating) return false;
    if (!sc.visual_prompt || !sc.visual_prompt.trim()) {
      alert($_("krea_story_err_empty_vprompt", {}, "This scene has an empty visual prompt."));
      return false;
    }

    // Ensure we have a valid storySlug before shooting so all frames land in the same subfolder!
    if (!storySlug.trim()) {
      const saved = await persistCurrentStory(true);
      if (!storySlug.trim()) {
        storySlug = (saved && saved.story_slug) || `story_${Date.now()}`;
      }
    }

    shootingSceneIdx = idx;
    storyScenes[idx] = { ...storyScenes[idx], status: "shooting" };
    storyScenes = [...storyScenes];

    const padNum = String(sc.scene_number || idx + 1).padStart(2, "0");
    const sceneHeader = `${sc.scene_number || idx + 1}. ${sc.title || $_("krea_story_scene_num", { num: idx + 1 }, `Scene ${idx + 1}`)}`;

    let storyRefImages = null;
    let storyRefBoost = null;
    let finalPrompt = sc.visual_prompt;
    const baseModelLow = String(sliders.base_model || "realism").toLowerCase();
    const supportsImgRef = !baseModelLow.startsWith("sdxl") && !baseModelLow.includes("pony") && !baseModelLow.includes("illustrious") && !baseModelLow.includes("anima");
    if (idx > 0 && sc.usePrevRef && supportsImgRef && attachedReferences.length === 0) {
      const prevShot = storyScenes.slice(0, idx).reverse().find((s) => s.image_name || s.image_path || s.blobUrl);
      if (prevShot) {
        const refDataUrl = await resolveSceneImageDataUrl(prevShot);
        if (refDataUrl) {
          storyRefImages = [refDataUrl];
          storyRefBoost = typeof sliders.ref_boost === "number" ? sliders.ref_boost : 4.0;
        }
      }
    }

    const item = await runGeneration({
      prompt: finalPrompt,
      aspect: sc.aspect || sliders.aspect || "864x1152",
      subfolder: storySlug,
      filenamePrefix: `Scene_${padNum}`,
      customTitle: sceneHeader,
      customDescription: sc.narrative || "",
      ...(storyRefImages ? { reference_images: storyRefImages, ref_boost: storyRefBoost } : {})
    });

    shootingSceneIdx = -1;
    if (item && item.name) {
      storyScenes[idx] = {
        ...storyScenes[idx],
        status: "done",
        image_name: item.name,
        image_path: item.path,
        blobUrl: item.blobUrl || null,
        imageBlob: item.imageBlob || null
      };
      storyScenes = [...storyScenes];
      await persistCurrentStory(true);
      return true;
    } else {
      storyScenes[idx] = { ...storyScenes[idx], status: sc.image_name ? "done" : "draft" };
      storyScenes = [...storyScenes];
      return false;
    }
  }

  async function shootAllRemainingScenes() {
    if (isShootingSeries || isGenerating) return;
    const pendingIndices = storyScenes
      .map((s, idx) => (!s.image_name ? idx : -1))
      .filter((idx) => idx >= 0);
    if (pendingIndices.length === 0) {
      alert($_("krea_story_all_shot", {}, "All scenes are already shot! You can reshoot any card with 🔄 or continue the story."));
      return;
    }

    isShootingSeries = true;
    stopSeriesRequested = false;
    try {
      for (const idx of pendingIndices) {
        if (stopSeriesRequested) break;
        const ok = await shootSingleScene(idx);
        if (!ok || stopSeriesRequested) break;
      }
    } finally {
      isShootingSeries = false;
      stopSeriesRequested = false;
    }
  }

  let animatingSceneIdx = -1;
  let isAnimatingSeries = false;
  let stopVideoSeriesRequested = false;

  async function resolveSceneImageDataUrl(sc) {
    if (!sc) return "";
    if (sc.imageBlob) {
      return await blobToDataUrl(sc.imageBlob).catch(() => "");
    }
    if (sc.blobUrl && typeof sc.blobUrl === "string" && sc.blobUrl.startsWith("data:")) {
      return sc.blobUrl;
    }
    const imgPath = sc.image_path || (storySlug && sc.image_name ? `${getTargetFolder()}/${storySlug}/${sc.image_name}` : "");
    if (imgPath) {
      const tmpBlobUrl = await fetchImageBlobViaWebRTC(imgPath, "").catch(() => null);
      if (tmpBlobUrl) {
        const dUrl = await blobToDataUrl(tmpBlobUrl).catch(() => "");
        try {
          if (typeof tmpBlobUrl === "string" && tmpBlobUrl.startsWith("blob:")) {
            URL.revokeObjectURL(tmpBlobUrl);
          }
        } catch (_) {}
        if (dUrl) return dUrl;
      }
      const httpDrive = getTargetHttpDrive();
      if (httpDrive && typeof httpDrive.fetch === "function") {
        try {
          const r = await httpDrive.fetch(imgPath);
          if (r && r.ok) {
            const dUrl = await blobToDataUrl(await r.blob()).catch(() => "");
            if (dUrl) return dUrl;
          }
        } catch (_) {}
      }
    }
    return "";
  }

  async function animateSingleScene(idx, withNextTransition = false) {
    const sc = storyScenes[idx];
    if (!sc || isGenerating) return false;

    const hasOwnFrame = !!(sc.image_name || sc.blobUrl || sc.image_path);
    const prevSc = idx > 0 ? storyScenes[idx - 1] : null;
    const prevClipSource = prevSc ? (prevSc.video_path || (prevSc.video_name ? `/chat/image/${prevSc.video_name}` : "")) : "";
    const prevFrameSc = !hasOwnFrame && !prevClipSource && idx > 0
      ? storyScenes.slice(0, idx).reverse().find((s) => s.image_name || s.blobUrl || s.image_path)
      : null;

    if (!hasOwnFrame && !prevClipSource && !prevFrameSc) {
      generationError = $_("krea_story_err_shoot_first", {}, "Shoot the keyframe image first before animating.");
      return false;
    }

    if (!storySlug.trim()) {
      const saved = await persistCurrentStory(true);
      if (!storySlug.trim()) {
        storySlug = (saved && saved.story_slug) || `story_${Date.now()}`;
      }
    }

    animatingSceneIdx = idx;
    let refs = [];
    let extendSource = null;

    if (hasOwnFrame) {
      const frame1 = await resolveSceneImageDataUrl(sc);
      if (!frame1) {
        animatingSceneIdx = -1;
        generationError = $_("krea_story_err_load_frame", {}, "Failed to load keyframe image for video generation.");
        return false;
      }
      refs = [frame1];
      const nextSc = withNextTransition ? storyScenes[idx + 1] : null;
      if (nextSc && (nextSc.image_name || nextSc.blobUrl || nextSc.image_path)) {
        const frame2 = await resolveSceneImageDataUrl(nextSc);
        if (frame2) refs.push(frame2);
      }
    } else if (prevClipSource) {
      // Seamless direct continuation from the tail of the previous scene's video clip
      extendSource = prevClipSource;
    } else if (prevFrameSc) {
      // Direct I2V from the previous rendered frame using THIS scene's action/prompt (no intermediate static frame needed!)
      const frame1 = await resolveSceneImageDataUrl(prevFrameSc);
      if (!frame1) {
        animatingSceneIdx = -1;
        generationError = $_("krea_story_err_load_frame", {}, "Failed to load keyframe image for video generation.");
        return false;
      }
      refs = [frame1];
    }

    const padNum = String(sc.scene_number || idx + 1).padStart(2, "0");
    const sceneHeader = `${sc.scene_number || idx + 1}. ${sc.title || $_("krea_story_scene_num", { num: idx + 1 }, `Scene ${idx + 1}`)}`;
    const visualDesc = (sc.visual_prompt || "").trim();
    const moodDesc = (sc.narrative || "").trim();
    const nextScForPrompt = refs.length >= 2 ? storyScenes[idx + 1] : null;
    const nextVisualDesc = (nextScForPrompt?.visual_prompt || "").trim();
    const nextMoodDesc = (nextScForPrompt?.narrative || "").trim();
    const motionPrompt = extendSource
      ? `Continue the action seamlessly from the end of the previous shot, keeping exact outfit, setting, lighting, and identity.${visualDesc ? ` ${visualDesc}` : ""}${moodDesc ? `\nAction and mood: ${moodDesc}` : ""}`
      : (refs.length >= 2
        ? `Continuous uninterrupted single-take shot from <Picture 1> to <Picture 2>. Starting from <Picture 1>${visualDesc ? ` (${visualDesc})` : ""}, the subject performs a natural, physically plausible continuous motion${moodDesc ? ` — ${moodDesc}` : ""} — and arrives seamlessly at <Picture 2>${nextVisualDesc ? ` (${nextVisualDesc})` : ""}${nextMoodDesc ? ` (${nextMoodDesc})` : ""}, maintaining consistent identity, anatomy, wardrobe, and lighting with smooth cinematic camera motion.`
        : `<Picture 1> comes alive with natural, expressive physical movement and fluid cinematic camera motion, preserving exact identity, wardrobe, and lighting.${visualDesc ? ` ${visualDesc}` : ""}${moodDesc ? `\nAction and mood: ${moodDesc}` : ""}`);

    const shotDuration = VALID_VIDEO_DURATIONS.includes(Number(sc.duration)) ? Number(sc.duration) : (videoDuration || 5);
    const item = await runGeneration({
      prompt: motionPrompt,
      base_model: "minimax_h3",
      reference_images: refs,
      video_ref_mode: extendSource ? "auto" : "keyframe",
      extend_video: extendSource,
      duration: shotDuration,
      quality: videoQuality || "hd",
      aspect: sc.aspect || sliders.aspect || "864x1152",
      subfolder: storySlug,
      filenamePrefix: `Clip_${padNum}`,
      customTitle: `${sceneHeader} (Video)`,
      customDescription: sc.narrative || ""
    });

    animatingSceneIdx = -1;
    if (item && item.name) {
      storyScenes[idx] = {
        ...storyScenes[idx],
        video_name: item.name,
        video_path: item.path,
        videoBlobUrl: item.blobUrl || null
      };
      storyScenes = [...storyScenes];
      await persistCurrentStory(true).catch(() => {});
      return true;
    }
    return false;
  }

  async function animateAllRemainingScenes() {
    if (isAnimatingSeries || isGenerating) return;
    const hasSeedFrame = storyScenes.some((s) => s.image_name || s.blobUrl || s.image_path || s.video_name || s.video_path);
    if (!hasSeedFrame) {
      generationError = $_("krea_story_err_shoot_first", {}, "Shoot the keyframe image first before animating.");
      return;
    }
    const pendingIndices = storyScenes
      .map((s, idx) => (!s.video_name ? idx : -1))
      .filter((idx) => idx >= 0);
    if (pendingIndices.length === 0) {
      generationError = $_("krea_story_all_animated", {}, "All shot scenes already have video clips! You can re-animate any scene individually.");
      return;
    }

    isAnimatingSeries = true;
    stopVideoSeriesRequested = false;
    try {
      for (const idx of pendingIndices) {
        if (stopVideoSeriesRequested) break;
        const ok = await animateSingleScene(idx, false);
        if (!ok || stopVideoSeriesRequested) break;
      }
    } finally {
      isAnimatingSeries = false;
      stopVideoSeriesRequested = false;
    }
  }

  let isStitchingStory = false;
  let stitchedMovieItem = null;

  async function stitchStoryMovie(crossfadeSec = 0.0) {
    if (isStitchingStory || isAnimatingSeries || isGenerating) return;
    const clipScenes = storyScenes.filter((s) => s.video_name || s.video_path);
    if (clipScenes.length < 2) {
      generationError = $_("krea_story_need_two_clips", {}, "Generate at least 2 video clips in the storyboard first.");
      return;
    }

    isStitchingStory = true;
    generationError = "";
    try {
      const fetchFn = getKreaFetch();
      const baseStorage = getActiveStorageRoot();
      const mcpPayload = buildMcpKeysPayload();
      const clipRefs = clipScenes.map((sc) => {
        if (sc.video_path) return sc.video_path;
        if (sc.video_name) return `/chat/image/${sc.video_name}`;
        return "";
      }).filter(Boolean);

      const res = await fetchFn("/krea/storyboard/stitch", {
        method: "POST",
        headers: buildAuthHeaders(),
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          clip_refs: clipRefs,
          story_slug: storySlug.trim(),
          story_title: storyTitle.trim() || $_("krea_story_default_title", {}, "New Story"),
          story_description: storySetting.trim() || "",
          crossfade_sec: crossfadeSec,
          save_local: true,
          device_push: isTrustedNodeHost ? null : (devicePushTarget || null),
          mcp_keys: mcpPayload,
          settings: { defaultStorage: baseStorage, mcp_keys: mcpPayload }
        })
      });

      if (!res || !res.ok) {
        let errTxt = `HTTP ${res ? res.status : "network"}`;
        try {
          const errJson = await res.json();
          if (errJson?.detail) errTxt = errJson.detail;
        } catch (_) {}
        throw new Error(errTxt);
      }

      const data = await res.json();
      let blobUrl = "";
      if (data.url) {
        try {
          const vRes = await fetchFn(data.url, { headers: buildAuthHeaders() });
          if (vRes && vRes.ok) {
            const vBlob = await vRes.blob();
            if (vBlob && vBlob.size > 0) {
              blobUrl = URL.createObjectURL(vBlob);
            }
          }
        } catch (_) {}
      }

      const relPath = data.path
        ? (data.path.startsWith("generated/") ? data.path : `generated/${data.path}`)
        : (storySlug ? `generated/${storySlug}/${data.video}` : `generated/${data.video}`);

      const movieItem = {
        id: `movie_${Date.now()}`,
        name: data.video || data.image,
        path: relPath,
        subfolder: data.subfolder || storySlug || "",
        is_video: true,
        duration: data.duration || 0,
        clips_count: data.clips_count || clipScenes.length,
        title: data.title || storyTitle || "Movie",
        description: data.description || "",
        cover: data.cover || "",
        cover_url: data.cover_url || "",
        url: data.url || "",
        blobUrl
      };

      stitchedMovieItem = movieItem;
      galleryItems = [movieItem, ...galleryItems];
    } catch (err) {
      generationError = err?.message || String(err);
    } finally {
      isStitchingStory = false;
    }
  }

  async function exportStoryPack(openCivitai = false) {
    if (isExportingStory || storyScenes.length === 0) return;
    isExportingStory = true;
    try {
      const saved = await persistCurrentStory(true);
      const mdContent = (saved && saved.readme_markdown) || `# ${storyTitle}\n\n${storyScenes.map((s) => `## ${s.scene_number}. ${s.title}\n\n${s.narrative}\n`).join("\n")}`;

      // Copy formatted story + prompts to clipboard for easy CivitAI post description pasting
      if (navigator.clipboard) {
        const postSummary = `${storyTitle ? storyTitle + "\n\n" : ""}${storySetting ? "Setting: " + storySetting + "\n\n" : ""}` +
          storyScenes.map((s) => `[${s.scene_number}. ${s.title}]\n${s.narrative}`).join("\n\n");
        await navigator.clipboard.writeText(postSummary).catch(() => {});
      }

      const renderedScenes = storyScenes.filter((s) => s.image_name);
      if (renderedScenes.length > 0) {
        const { default: JSZip } = await import("jszip");
        const zip = new JSZip();
        zip.file("Story.md", mdContent);

        const fetchFn = getKreaFetch();
        const drive = getTargetDrive();

        for (const sc of renderedScenes) {
          const padNum = String(sc.scene_number || 1).padStart(2, "0");
          const ext = (sc.image_name.split(".").pop() || "png").toLowerCase();
          const zipImgName = `${padNum}_${(storySlug || "scene")}.${ext}`;
          let blob = sc.imageBlob || null;

          if (!blob && sc.blobUrl && sc.blobUrl.startsWith("blob:")) {
            try {
              const r = await fetch(sc.blobUrl);
              if (r.ok) blob = await r.blob();
            } catch (_) {}
          }
          if (!blob && sc.image_path && drive && typeof drive.homeRead === "function") {
            try {
              const b64 = await drive.homeRead(sc.image_path);
              if (b64) {
                const bin = atob(b64);
                const arr = new Uint8Array(bin.length);
                for (let k = 0; k < bin.length; k++) arr[k] = bin.charCodeAt(k);
                blob = new Blob([arr], { type: "image/png" });
              }
            } catch (_) {}
          }
          if (!blob && sc.image_name) {
            try {
              blob = await fetchLargeImageBlob(fetchFn, `/chat/image/${sc.image_name}`);
            } catch (_) {}
          }
          if (blob && blob.size > 0) {
            zip.file(zipImgName, blob);
          }
        }

        const zipBlob = await zip.generateAsync({ type: "blob" });
        const dlUrl = URL.createObjectURL(zipBlob);
        const a = document.createElement("a");
        a.href = dlUrl;
        a.download = `${storySlug || "story"}_civitai_pack.zip`;
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        setTimeout(() => URL.revokeObjectURL(dlUrl), 5000);
      }
    } catch (err) {
      alert($_("krea_story_err_export", { err: err.message || err }, `Failed to export story pack: ${err.message || err}`));
    } finally {
      isExportingStory = false;
    }
  }

  const handleP2pReconnected = () => {
    if (_studioRuntime.isDestroyed) return;
    if ((!items || items.length === 0) && !isLoadingFiles) {
      foundDevice = null;
      loadCreations();
    }
    if (!personas || personas.length === 0) {
      loadPersonas();
    }
    checkKreaStatus().catch(() => {});
  };

  onMount(async () => {
    if (typeof window !== "undefined") {
      window.addEventListener("omd-p2p-reconnected", handleP2pReconnected);
    }
    if (chatStore && typeof chatStore.onPromptsChanged === "function") {
      unsubPrompts = chatStore.onPromptsChanged((list) => {
        if (Array.isArray(list) && list.length > 0) {
          const same = list.length === recentPrompts.length && list.every((v, idx) => v === recentPrompts[idx]);
          if (!same) recentPrompts = list;
        }
      });
    }
    try {
      const local = JSON.parse(localStorage.getItem("krea_recent_prompts") || "[]");
      if (Array.isArray(local) && local.length > 0 && recentPrompts.length === 0) {
        recentPrompts = local;
      }
      if (localStorage.getItem("krea_director_open_v1") === "1" && (typeof window === "undefined" || window.innerWidth > 960)) {
        if (canShowDirector) {
          showDirectorPanel = true;
        } else {
          pendingSavedDirectorOpen = true;
        }
      }
      const savedSeat = localStorage.getItem("krea_director_seat_v1");
      if (savedSeat && typeof savedSeat === "string") {
        directorSeatId = savedSeat;
      }
      loadDefaultDirectorProfile().catch(() => {});
      const savedPresets = JSON.parse(localStorage.getItem("krea_saved_settings_v1") || "[]");
      if (Array.isArray(savedPresets)) savedSettingPresets = savedPresets;
      const savedDraft = JSON.parse(localStorage.getItem("krea_active_story_draft_v1") || "null");
      if (savedDraft && typeof savedDraft === "object") {
        storyTitle = savedDraft.storyTitle || "";
        storySlug = savedDraft.storySlug || "";
        storySetting = savedDraft.storySetting || "";
        storyIdea = savedDraft.storyIdea || "";
        storySceneCount = savedDraft.storySceneCount || 4;
        if (Array.isArray(savedDraft.storyScenes) && savedDraft.storyScenes.length > 0) {
          storyScenes = savedDraft.storyScenes.map((s, i) => ({
            ...s,
            id: `sc_init_${i}`,
            showPrompt: false,
            showRefine: false,
            refineText: ""
          }));
          isSetupCollapsed = true;
        }
      }
    } catch (_) {}
    draftStoryRestored = true;

    await refreshStudioStatusAndPresets();

    if (typeof deviceRegistry.subscribe === "function") {
      let lastResolvedDrive = getTargetDrive();
      unsubDeviceRegistry = deviceRegistry.subscribe(() => {
        if (!_studioRuntime.initialMounted || _studioRuntime.isDestroyed) return;
        const nextDrive = getTargetDrive();
        if (nextDrive && (nextDrive !== lastResolvedDrive || items.length === 0)) {
          lastResolvedDrive = nextDrive;
          foundDevice = null;
          loadCreations();
          loadPersonas();
        }
      });
    }

    _studioRuntime.initialMounted = true;
    await loadPersonas();
    await loadCreations();
    if (canShowDirectorStoryboard) {
      loadSavedStories().catch(() => {});
    }
    scrollDirectorFeedToBottom();
    tick().then(() => {
      resizeTextarea();
      resizeDirectorTextarea();
    });
  });

  async function refreshStudioStatusAndPresets() {
    try {
      const fetchFn = getKreaFetch();
      const mcpPayload = getMcpPayload();
      const reqBody = JSON.stringify({
        omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
        mcp_keys: mcpPayload,
        settings: {
          platform: getClientPlatform(),
          language: $locale || "ru",
          content_mode: effectiveContentMode,
          mcp_keys: mcpPayload,
          ...getClientHordeSettings()
        }
      });
      const reqHeaders = {
        ...buildAuthHeaders(),
        "Content-Type": "application/json",
        "X-OMD-Platform": getClientPlatform()
      };

      fetchFn(`/krea/presets?content_mode=${encodeURIComponent(effectiveContentMode)}`, {
        method: "POST",
        headers: reqHeaders,
        body: reqBody
      }).then(async (res) => {
        if (res && res.ok) {
          const data = await res.json();
          if (data && data.art_styles && data.archetypes) {
            kreaPresets = data;
          }
        }
      }).catch(() => {});

      if (!isMobileClientApp) {
        refreshPersonalLoraSummary();

        fetchFn("/ambassador/status", {
          method: "GET",
          headers: buildAuthHeaders()
        }).then(async (res) => {
          if (res && res.ok) {
            const d = await res.json();
            brandAmbassadorEnabled = Boolean(
              d && d.enabled && (d.is_owner || (d.entitlement && d.entitlement.active))
            );
            if (!brandAmbassadorEnabled && activeTab === "ambassador") {
              activeTab = "gallery";
            }
          }
        }).catch(() => {});
      }

      const res = await fetchFn("/krea/status", {
        method: "POST",
        headers: reqHeaders,
        body: reqBody
      });
      if (res && res.ok) {
        const data = await res.json();
        statusLoadedOnce = true;
        studioBanner = (!isMobileClientApp && data && typeof data.studio_banner === "object") ? data.studio_banner : null;
        mediaGenDisabled = Boolean(data && data.media_generation_disabled === true);
        _lastSyncedPresetsMode = effectiveContentMode;
        if (data && data.tier) studioTier = data.tier;
        if (data && (data.krea_backend === "local" || data.krea_backend === "modal" || data.krea_backend === "render_node")) {
          kreaBackendMode = data.krea_backend;
        }
        if (data && data.render_node && typeof data.render_node === "object") {
          renderNodeInfo = data.render_node;
        } else if (!activeRenderNodeId) {
          renderNodeInfo = null;
        }
        uncensoredEntitled = Boolean((data && data.uncensored === true) || isPrivateMode);
        kreaAllowed = Boolean(data && data.krea_allowed === true);
        videoAllowed = (data && typeof data.video_allowed === "boolean") ? data.video_allowed : kreaAllowed;
        const serverStudioEnabled = Boolean(
          data && (
            data.studio_enabled === true ||
            (kreaAllowed && data.tier && data.tier !== "guest" && data.tier !== "standard")
          )
        );
        serverStudioEnabledFlag = serverStudioEnabled;
        directorAllowed = (data && typeof data.director_allowed === "boolean")
          ? data.director_allowed
          : Boolean(serverStudioEnabled || isPrivateMode);
        if (!isPrivateMode) {
          setDidStudioEnabled(serverStudioEnabled);
        }
        if (data && typeof data.credits === "number") memberCredits = data.credits;
        else memberCredits = null;
        if (data && typeof data.krea_daily_remaining === "number") kreaDailyRemaining = data.krea_daily_remaining;
        else kreaDailyRemaining = null;
        if (data && typeof data.krea_daily_limit === "number") kreaDailyLimit = data.krea_daily_limit;
        else kreaDailyLimit = null;
        kreaLockNotice = sanitizeExternalCheckoutText((data && data.krea_notice) || "");

        if (data && Array.isArray(data.civitai_accounts)) {
          civitaiAccounts = data.civitai_accounts;
        }
        if (data && data.sdxl_models && typeof data.sdxl_models === "object") {
          sdxlModelLabels = data.sdxl_models;
        }
        if (data && data.gpu_warm) {
          const remSec = typeof data.gpu_warm_remaining === "number" ? data.gpu_warm_remaining : 290;
          gpuWarmUntil = Date.now() + remSec * 1000;
          isGpuWarm = remSec > 0;
        } else {
          gpuWarmUntil = 0;
          isGpuWarm = false;
        }

        const effectiveStudio = Boolean((serverStudioEnabled || isPrivateMode) && (kreaSupported || (kreaAllowed && serverStudioEnabled)) && kreaAllowed);
        const effectiveVideo = Boolean(effectiveStudio && videoAllowed);
        const effectiveTurbo = Boolean(isPrivateMode || studioTier === "owner");
        if (!effectiveStudio) {
          if (!isSdxlModel(sliders.base_model) && !(effectiveTurbo && isTurboModel(sliders.base_model)) && sdxlSupported !== false) {
            setBaseModel(lastSdxlModel || "sdxl_realistic", true);
          }
        } else {
          generationError = "";
          if (!effectiveVideo && isVideoModel(sliders.base_model)) {
            setBaseModel(lastDitModel || "realism", true);
          } else if (
            isSdxlModel(sliders.base_model) &&
            !userPickedEngineMode &&
            (studioTier === "guest_trial" || !rawSavedBaseModel)
          ) {
            setBaseModel(lastDitModel || "realism", true);
          } else if (rawSavedBaseModel && !isSdxlModel(rawSavedBaseModel) && sliders.base_model !== rawSavedBaseModel) {
            if ((!isVideoModel(rawSavedBaseModel) || effectiveVideo) && (!isTurboModel(rawSavedBaseModel) || effectiveTurbo)) {
              setBaseModel(rawSavedBaseModel, true);
            }
          }
        }
      }
    } catch (_) {}
  }

  function syncPassKeySignature(byAppObj) {
    const byApp = byAppObj || {};
    const sig = Object.keys(byApp)
      .sort()
      .map((k) => `${k}:${(byApp[k] && byApp[k].key) || ""}`)
      .join("|");
    if (_studioRuntime.lastPassKeySignature === null) {
      _studioRuntime.lastPassKeySignature = sig;
    } else if (sig !== _studioRuntime.lastPassKeySignature) {
      _studioRuntime.lastPassKeySignature = sig;
      refreshStudioStatusAndPresets();
    }
  }

  $: syncPassKeySignature($mcpKeysStore && $mcpKeysStore.byApp);

  onDestroy(() => {
    _studioRuntime.isDestroyed = true;
    if (typeof window !== "undefined") {
      window.removeEventListener("omd-p2p-reconnected", handleP2pReconnected);
    }
    if (_studioRuntime.driveCleanup) {
      try { _studioRuntime.driveCleanup(); } catch (_) {}
      _studioRuntime.driveCleanup = null;
    }
    if (unsubPrompts) unsubPrompts();
    if (unsubDeviceRegistry) unsubDeviceRegistry();
    if (lgPagination) {
      try { lgPagination.cleanup(); } catch (_) {}
      lgPagination = null;
    }
    if (lgInstance) {
      try { lgInstance.destroy(true); } catch (_) {}
      lgInstance = null;
    }
    if (generationTimer) {
      clearInterval(generationTimer);
    }
    if (defaultDirectorProfile?.avatarUrl && defaultDirectorProfile.avatarUrl.startsWith("blob:")) {
      try { URL.revokeObjectURL(defaultDirectorProfile.avatarUrl); } catch (_) {}
    }
  });
</script>

<svelte:window bind:innerWidth={innerWidth} on:click={handleDocumentClick} on:keydown={handleKeydown} />

<div class="krea-studio-root skin-chat {isDarkTheme ? 'dark-theme' : 'light-theme'}" class:overlay-header={isOverlayHeader}>
  <!-- Header / Top Bar -->
  <header class="studio-header">
    <div class="header-left">
      {#if !sidebarOpen}
        <button
          type="button"
          class="icon-btn sidebar-toggle-btn"
          title={$_("unfold", {}, "Развернуть сайдбар")}
          aria-label={$_("unfold", {}, "Развернуть сайдбар")}
          on:click={() => dispatch("toggle-sidebar")}
        >
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="2">
            <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
            <line x1="9" y1="3" x2="9" y2="21" />
          </svg>
        </button>
      {/if}

      <div class="header-mode-toggle-group">
        {#if canShowTurboTab || canShowStudioTab || canShowVideoTab}
          {#if isMobile}
            <button
              type="button"
              class="mode-toggle-btn active mobile-single-toggle"
              title={studioEngineMode === "sdxl"
                ? $_("studio_mode_express_hint", {}, "Express (SDXL) — tap to switch mode")
                : studioEngineMode === "turbo"
                  ? $_("studio_mode_turbo_hint", {}, "Turbo (Z-Image Turbo / Anima Turbo) — tap to switch mode")
                  : studioEngineMode === "dit"
                    ? $_("studio_mode_studio_hint", {}, "Studio (DiT) — tap to switch mode")
                    : $_("studio_mode_video_hint", {}, "Video — tap to switch mode")}
              on:click={cycleEngineMode}
            >
              <span class="mode-icon">{studioEngineMode === "sdxl" ? "⚡" : studioEngineMode === "turbo" ? "🔥" : studioEngineMode === "dit" ? "✨" : "🎬"}</span>
            </button>
          {:else}
          <div class="header-mode-toggle" role="tablist" aria-label={$_("studio_mode_aria", {}, "Generation mode")}>
            {#if sdxlSupported !== false}
            <button
              type="button"
              role="tab"
              aria-selected={studioEngineMode === "sdxl"}
              class="mode-toggle-btn"
              class:active={studioEngineMode === "sdxl"}
              title={$_("studio_mode_express_hint", {}, "Express (SDXL / Pony / Illustrious) — local generation")}
              on:click={() => switchEngineMode("sdxl")}
            >
              <span class="mode-icon">⚡</span>
              <span class="mode-toggle-label">{$_("studio_mode_express", {}, "Express")}</span>
            </button>
            {/if}
            {#if canShowTurboTab}
              <button
                type="button"
                role="tab"
                aria-selected={studioEngineMode === "turbo"}
                class="mode-toggle-btn"
                class:active={studioEngineMode === "turbo"}
                title={$_("studio_mode_turbo_hint", {}, "Turbo (Z-Image Turbo / Anima Turbo v1.1) — local 8-step DiT generation on RTX GPU")}
                on:click={() => switchEngineMode("turbo")}
              >
                <span class="mode-icon">🔥</span>
                <span class="mode-toggle-label">{$_("studio_mode_turbo", {}, "Turbo")}</span>
              </button>
            {/if}
            {#if canShowStudioTab}
              <button
                type="button"
                role="tab"
                aria-selected={studioEngineMode === "dit"}
                class="mode-toggle-btn"
                class:active={studioEngineMode === "dit"}
                title={$_("studio_mode_studio_hint", {}, "Studio (DiT: Krea 2 / Muse / H3 Pro) — next-gen cinematic rendering")}
                on:click={() => switchEngineMode("dit")}
              >
                <span class="mode-icon">✨</span>
                <span class="mode-toggle-label">{$_("studio_mode_studio", {}, "Studio")}</span>
              </button>
            {/if}
            {#if canShowVideoTab}
              <button
                type="button"
                role="tab"
                aria-selected={studioEngineMode === "video"}
                class="mode-toggle-btn"
                class:active={studioEngineMode === "video"}
                title={$_("studio_mode_video_hint", {}, "Video + Stereo Audio (MiniMax-H3) — 24fps omni-modal video & sound generation")}
                on:click={() => switchEngineMode("video")}
              >
                <span class="mode-icon">🎬</span>
                <span class="mode-toggle-label">{$_("studio_mode_video", {}, "Video")}</span>
              </button>
            {/if}
          </div>
          {/if}
        {:else}
          <div class="studio-brand-pill" title={$_("krea_studio", {}, "Creative Studio")}>
            <span class="mode-icon">⚡</span>
            <span class="mode-text mode-text-full">{$_("krea_studio", {}, "Creative Studio")}</span>
            <span class="mode-text mode-text-short">Studio</span>
          </div>
        {/if}
        {#if items.length > 0}
          <span class="header-count-pill" title={$_("generated", {}, "Creations")}>
            {items.length}
          </span>
        {/if}
        {#if canShowStudioTab && kreaDailyRemaining !== null && kreaDailyLimit !== null}
          <span
            class="studio-tier-badge muse"
            title={`${kreaDailyRemaining}/${kreaDailyLimit}`}
          >
            ✨ {kreaDailyRemaining}/{kreaDailyLimit}
          </span>
        {:else if canShowStudioTab && memberCredits !== null}
          <span
            class="studio-tier-badge member"
            title={`${memberCredits}`}
          >
            💎 {memberCredits}
          </span>
        {/if}
      </div>
    </div>

    <!-- Centered Mode Switcher: Gallery vs Personas -->
    {#if isMobile}
      <button
        type="button"
        class="icon-btn mobile-tab-toggle-btn"
        class:is-active={activeTab === "personas"}
        title={activeTab === "gallery" ? $_("krea_tab_personas", {}, "Персоны") : $_("krea_tab_gallery", {}, "Галерея")}
        aria-label={activeTab === "gallery" ? $_("krea_tab_personas", {}, "Персоны") : $_("krea_tab_gallery", {}, "Галерея")}
        on:click={() => (activeTab = activeTab === "gallery" ? "personas" : "gallery")}
      >
        {#if activeTab === "gallery"}
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
            <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
            <circle cx="9" cy="7" r="4" />
            <path d="M23 21v-2a4 4 0 0 0-3-3.87" />
            <path d="M16 3.13a4 4 0 0 1 0 7.75" />
          </svg>
        {:else}
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
            <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
            <circle cx="8.5" cy="8.5" r="1.5" />
            <polyline points="21 15 16 10 5 21" />
          </svg>
        {/if}
      </button>
    {:else}
    <div class="header-tabs">
      <button
        class="tab-btn"
        class:active={activeTab === "gallery"}
        title={$_("krea_tab_gallery", {}, "Галерея")}
        aria-label={$_("krea_tab_gallery", {}, "Галерея")}
        on:click={() => (activeTab = "gallery")}
      >
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
          <rect x="3" y="3" width="18" height="18" rx="2" ry="2" />
          <circle cx="8.5" cy="8.5" r="1.5" />
          <polyline points="21 15 16 10 5 21" />
        </svg>
        <span class="tab-label">{$_("krea_tab_gallery", {}, "Галерея")}</span>
        {#if items.length > 0}
          <span class="badge">{items.length}</span>
        {/if}
      </button>

      <button
        class="tab-btn"
        class:active={activeTab === "personas"}
        title={$_("krea_tab_personas", {}, "Персоны")}
        aria-label={$_("krea_tab_personas", {}, "Персоны")}
        on:click={() => (activeTab = "personas")}
      >
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
          <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2" />
          <circle cx="9" cy="7" r="4" />
          <path d="M23 21v-2a4 4 0 0 0-3-3.87" />
          <path d="M16 3.13a4 4 0 0 1 0 7.75" />
        </svg>
        <span class="tab-label">{$_("krea_tab_personas", {}, "Персоны")}</span>
        {#if personas.length > 0}
          <span class="badge">{personas.length}</span>
        {/if}
      </button>

      {#if !isMobileClientApp && brandAmbassadorEnabled}
        <button
          class="tab-btn"
          class:active={activeTab === "ambassador"}
          title={$_("amb_tab_label", {}, "Brand Muse")}
          aria-label={$_("amb_tab_label", {}, "Brand Muse")}
          on:click={() => (activeTab = "ambassador")}
        >
          <span aria-hidden="true">📣</span>
          <span class="tab-label">{$_("amb_tab_label", {}, "Brand Muse")}</span>
        </button>
      {/if}
    </div>
    {/if}

    <div class="header-right">
      {#if canToggleWorkFun}
        <button
          type="button"
          class="studio-mode-toggle-btn"
          class:is-fun={effectiveContentMode === "fun"}
          title={effectiveContentMode === "fun"
            ? $_("fun_mode_active", {}, "Режим Fun: фильтры отключены")
            : $_("work_mode_active", {}, "Режим Work: безопасные фильтры и блюр #sensitive")}
          on:click={toggleStudioContentMode}
        >
          <span class="studio-mode-icon">{effectiveContentMode === "fun" ? "✨" : "💼"}</span>
          <span class="studio-mode-label">{effectiveContentMode === "fun" ? "Fun" : "Work"}</span>
        </button>
      {/if}

      <!-- Sort Order Toggle -->
      <button
        type="button"
        class="icon-btn sort-order-btn"
        class:is-active={sortOrder === "asc"}
        title={sortOrder === "desc" ? $_("krea_sort_desc", {}, "Дата (сначала новые)") : $_("krea_sort_asc", {}, "Дата (сначала старые)")}
        aria-label={sortOrder === "desc" ? $_("krea_sort_desc", {}, "Дата (сначала новые)") : $_("krea_sort_asc", {}, "Дата (сначала старые)")}
        on:click={toggleSortOrder}
      >
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
          {#if sortOrder === "desc"}
            <path d="M4 6h9M4 12h7M4 18h5" />
            <path d="M16 15l3 3 3-3" />
            <path d="M19 6v12" />
          {:else}
            <path d="M4 6h5M4 12h7M4 18h9" />
            <path d="M16 9l3-3 3 3" />
            <path d="M19 18V6" />
          {/if}
        </svg>
      </button>

      <button
        class="icon-btn"
        class:spinning={isLoadingFiles}
        title={$_("krea_refresh", {}, "Обновить")}
        on:click={refreshCreationsWithReconnect}
      >
        <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
          <polyline points="23 4 23 10 17 10" />
          <polyline points="1 20 1 14 7 14" />
          <path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15" />
        </svg>
      </button>

      {#if showCloseButton}
        <button
          class="icon-btn close-btn"
          title={$_("krea_close", {}, "Закрыть")}
          on:click={() => dispatch("close")}
        >
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
            <line x1="18" y1="6" x2="6" y2="18" />
            <line x1="6" y1="6" x2="18" y2="18" />
          </svg>
        </button>
      {/if}
    </div>
  </header>

  <!-- Main Workspace + AI Director Split -->
  <div class="studio-body-split">
  <div class="studio-canvas-col" style={`--composer-h: ${Math.max(composerHeight, 130)}px;`}>
  <main class="studio-main" bind:this={studioMainEl} on:scroll={handleKreaGalleryScroll}>
    {#if activeTab === "ambassador" && !isMobileClientApp && brandAmbassadorEnabled}
      <BrandAmbassadorStudio {httpDrive} {omdKey} {isDarkTheme} />
    {:else if activeTab === "personas"}
      <!-- PERSONAS VIEW -->
      <section class="personas-section" in:fade={{ duration: 150 }}>
        {#if !isMobileClientApp && personalLoraEnabled}
          <div class="plora-personas-banner">
            <div class="plora-personas-top">
              <div class="plora-personas-copy">
                <div class="plora-personas-title-row">
                  <span class="plora-personas-badge">🔒 Krea 2 LoRA</span>
                  <h4>{$_("krea_plora_banner_title", {}, "Private LoRA & AI Muse Factory")}</h4>
                  {#if personalLoraRunningJob}
                    <button
                      type="button"
                      class="plora-personas-live-pill"
                      on:click={() => openPersonalLora(personalLoraRunningJob.stage === "generating_dataset" ? "muse" : "train")}
                    >
                      <span class="plora-live-dot"></span>
                      {personalLoraRunningJob.name} · {personalLoraRunningJob.percent || 5}%
                    </button>
                  {/if}
                </div>
                <p>{$_("krea_plora_banner_sub", {}, "Train your private likeness from 10 selfies or cast & train an original AI Muse LoRA from scratch — locked exclusively to your Direct DID.")}</p>
              </div>
              <div class="plora-personas-actions">
                <button type="button" class="plora-pbtn primary" on:click={() => openPersonalLora("muse")}>
                  🎭 {$_("krea_plora_btn_muse", {}, "Create AI Muse (LoRA)")}
                </button>
                <button type="button" class="plora-pbtn secondary" on:click={() => openPersonalLora("train")}>
                  📸 {$_("krea_plora_btn_train", {}, "Train My LoRA")}
                </button>
                <button type="button" class="plora-pbtn ghost" on:click={() => openPersonalLora("vault")}>
                  🔒 {$_("krea_plora_btn_vault", {}, "My LoRAs")}
                  {#if personalLoraModels.length > 0}
                    <span class="plora-pbtn-count">{personalLoraModels.length}</span>
                  {/if}
                </button>
              </div>
            </div>

            {#if personalLoraModels.length > 0}
              <div class="plora-personas-strip">
                {#each personalLoraModels as pm (pm.id)}
                  <div class="plora-mini-card">
                    <div class="plora-mini-thumb">
                      {#if personalLoraThumbs[pm.id]}
                        <img src={personalLoraThumbs[pm.id]} alt={pm.name} />
                      {:else}
                        <span>🔒</span>
                      {/if}
                    </div>
                    <div class="plora-mini-meta">
                      <strong>🔒 {pm.name}</strong>
                      <code>{pm.trigger}</code>
                    </div>
                    <button
                      type="button"
                      class="plora-mini-use"
                      on:click={() => usePersonalLoraInStudio(pm)}
                    >
                      🎨 {$_("krea_plora_use_btn", {}, "Use")}
                    </button>
                  </div>
                {/each}
              </div>
            {/if}
          </div>
        {/if}

        <div class="section-toolbar">
          <div class="section-desc">
            <h3>{$_("krea_personas_title", {}, "Библиотека персон")}</h3>
            <p>{$_("krea_personas_subtitle", {}, "Словесные паспорта и внешности персонажей, закрепляемые за генерациями")}</p>
          </div>
          <div class="toolbar-actions">
            {#if selectedPersonas.length > 0}
              <button class="go-gallery-btn" on:click={() => (activeTab = "gallery")}>
                <span>🎨 {$_("krea_to_studio", {}, "В студию")} ({selectedPersonas.length}) ➔</span>
              </button>
            {/if}
            <button class="ai-factory-btn" on:click={openAiPersonaModal}>
              <span class="btn-sparkle">✨</span> {$_("krea_ai_factory", {}, "AI Фабрика персон")}
            </button>
            <button class="create-persona-btn" on:click={openCreatePersonaModal}>
              <span>+</span> {$_("krea_create_manual", {}, "Создать вручную")}
            </button>
          </div>
        </div>

        <div class="personas-grid">
          {#each personas as p (p.id)}
            <!-- svelte-ignore a11y-click-events-have-key-events -->
            <!-- svelte-ignore a11y-no-static-element-interactions -->
            <div
              class="persona-card"
              class:selected={selectedPersonas.some((x) => x.id === p.id)}
              on:click={() => selectPersona(p)}
            >
              <div class="persona-avatar-wrap">
                {#if p.avatar}
                  <img src={p.avatar} alt={p.name} class="persona-avatar" />
                {:else}
                  <div class="persona-avatar-placeholder">
                    {p.name.slice(0, 1).toUpperCase()}
                  </div>
                {/if}
                {#if selectedPersonas.some((x) => x.id === p.id)}
                  <div class="active-check-badge">✓</div>
                {/if}
              </div>

              <div class="persona-info">
                <div class="persona-header-row">
                  <span class="persona-name">{p.name}</span>
                  {#if p.render_preset && p.render_preset.enabled !== false && p.render_preset.archetypes && p.render_preset.archetypes.length > 0}
                    <span class="persona-ref-chip" title={$_("krea_persona_native_chip_hint", {}, "Native character LoRA & render preset")}>🎛️ {p.render_preset.archetypes.join(", ")}</span>
                  {:else if p.avatarData || p.avatar}
                    <span class="persona-ref-chip" title={studioEngineMode === "sdxl" || !canShowStudioTab ? $_("krea_persona_oneshot_ref_sdxl_hint", {}, "One-Shot Face Likeness: IP-Adapter Plus Face & ReActor FaceSwap") : $_("krea_persona_oneshot_ref_krea_hint", {}, "One-Shot Face Likeness: Identity Edit dual conditioning")}>📸 One-Shot Ref</span>
                  {/if}
                  {#if p.personality}
                    <span class="persona-ref-chip" title={p.personality}>💬 {$_("krea_persona_lore_chip", {}, "Lore")}</span>
                  {/if}
                  {#if p.title}
                    <span class="persona-title-chip">{p.title}</span>
                  {/if}
                </div>
                <p class="persona-passport" title={p.prompt}>{p.prompt}</p>
              </div>

              <div class="persona-actions">
                <button
                  class="card-action-btn select-btn"
                  class:active={selectedPersonas.some((x) => x.id === p.id)}
                  on:click={(e) => { e.stopPropagation(); selectPersona(p); }}
                >
                  {selectedPersonas.some((x) => x.id === p.id) ? "✓ " + $_("krea_persona_selected", {}, "Выбрана") : "+ " + $_("krea_persona_select", {}, "Выбрать")}
                </button>
                <button
                  class="card-action-btn chat-btn"
                  title={$_("krea_persona_chat_hint", { name: p.name }, `Начать чат с ${p.name}`)}
                  on:click={(e) => startChatWithPersona(p, e)}
                >
                  💬 {$_("krea_persona_chat", {}, "Чат")}
                </button>
                {#if isNodeOwner}
                  <button
                    class="card-action-btn call-btn"
                    title={$_("krea_persona_call_hint", { name: p.name }, `Позвонить ${p.name}`)}
                    on:click={(e) => startCallWithPersona(p, e)}
                  >
                    📞 {$_("krea_persona_call", {}, "Звонок")}
                  </button>
                {/if}
                <button
                  class="card-action-btn icon-only"
                  title={$_("krea_persona_edit", {}, "Редактировать")}
                  on:click={(e) => { e.stopPropagation(); openEditPersonaModal(p); }}
                >
                  ✎
                </button>
                <button
                  class="card-action-btn icon-only danger"
                  title={$_("krea_persona_delete", {}, "Удалить")}
                  on:click={(e) => deletePersona(p, e)}
                >
                  ✕
                </button>
              </div>
            </div>
          {/each}

          <!-- New Persona Card Slot -->
          <!-- svelte-ignore a11y-click-events-have-key-events -->
          <!-- svelte-ignore a11y-no-static-element-interactions -->
          <div class="persona-card add-new-slot" on:click={openAiPersonaModal}>
            <div class="add-slot-circle">✨</div>
            <span class="add-slot-label">{$_("krea_ai_factory", {}, "AI Фабрика персон")}</span>
            <span class="add-slot-hint">{$_("krea_factory_hint", {}, "Создать по типажу в 1 клик")}</span>
          </div>
        </div>
      </section>
    {:else}
      <!-- GALLERY VIEW -->
      <section
        class="gallery-section"
        class:has-desktop-scrubber={!isMobile && kreaShowTimelineScrubber}
        bind:this={scrollContainerEl}
        in:fade={{ duration: 150 }}
      >
        <div class="krea-gallery-subbar">
          <div class="krea-subbar-left">
            <div class="krea-mode-seg" role="tablist">
              <button
                type="button"
                role="tab"
                class="krea-seg-btn"
                class:active={kreaGalleryMode === "timeline" && !activeKreaAlbum}
                on:click={() => setKreaGalleryMode("timeline")}
              >
                <span>{$_("media_timeline", {}, "Timeline")}</span>
              </button>
              <button
                type="button"
                role="tab"
                class="krea-seg-btn"
                class:active={kreaGalleryMode === "albums" || Boolean(activeKreaAlbum)}
                on:click={() => setKreaGalleryMode("albums")}
              >
                <span>{$_("media_auto_albums", {}, "Auto-Albums")}</span>
                {#if kreaAutoAlbums.totalCount > 0}
                  <span class="krea-seg-count">{kreaAutoAlbums.totalCount}</span>
                {/if}
              </button>
            </div>

            {#if activeKreaAlbum}
              <div class="krea-album-crumb">
                <button type="button" class="story-folder-pill active" on:click={closeKreaAlbum}>
                  ← {$_("media_all_albums", {}, "All albums")}
                </button>
                <span class="krea-crumb-title">{activeKreaAlbum.title} ({filteredKreaItems.length})</span>
                {#if filteredKreaItems.length > 0}
                  <button
                    type="button"
                    class="story-open-director-chip krea-story-cta"
                    on:click={() => openKreaShareStory(filteredKreaItems, activeKreaAlbum.title)}
                  >
                    📖 {$_("share_a_story", {}, "Share a story")}
                  </button>
                {/if}
              </div>
            {:else if storyFolders.length > 0 || activeStorySubfolder}
              <div class="story-folders-inline">
                <button
                  type="button"
                  class="story-folder-pill"
                  class:active={!activeStorySubfolder}
                  on:click={() => selectStorySubfolder("")}
                >
                  📁 {$_("krea_all_creations", {}, "Все работы")}
                </button>
                {#each storyFolders as sf}
                  <button
                    type="button"
                    class="story-folder-pill"
                    class:active={activeStorySubfolder === sf}
                    on:click={() => selectStorySubfolder(sf)}
                    title={`generated/${sf}`}
                  >
                    🎞️ {sf}
                  </button>
                {/each}
                {#if activeStorySubfolder && canShowDirectorStoryboard}
                  <button
                    type="button"
                    class="story-open-director-chip"
                    on:click={() => { showDirectorPanel = true; directorTab = "storyboard"; }}
                  >
                    🎬 {$_("krea_storyboard_tab", {}, "Storyboard")}
                  </button>
                {/if}
                {#if activeStorySubfolder}
                  <button
                    type="button"
                    class="story-open-director-chip krea-civitai-cta"
                    on:click={() => openPublishStoryFolderToCivitai(activeStorySubfolder)}
                  >
                    🚀 {$_("story_publish_civitai_btn", {}, "Publish to CivitAI")}
                  </button>
                  <button
                    type="button"
                    class="story-open-director-chip"
                    on:click={() => shareKreaStoryFolder(activeStorySubfolder)}
                  >
                    🔗 {$_("story_share_link_btn", {}, "Share Link")}
                  </button>
                {/if}
              </div>
            {/if}
          </div>

          <div class="krea-subbar-right">
            {#if kreaSelectedIds.size > 0}
              <button
                type="button"
                class="story-open-director-chip krea-story-cta"
                on:click={() =>
                  openKreaShareStory(
                    items.filter((it) => kreaSelectedIds.has(it.id)),
                    activeKreaAlbum?.title || ""
                  )}
              >
                📖 {$_("share_a_story", {}, "Share a story")} ({kreaSelectedIds.size})
              </button>
            {/if}
            {#if (kreaGalleryMode === "timeline" || activeKreaAlbum) && filteredKreaItems.length > 0 && !activeStorySubfolder}
              <button
                type="button"
                class="story-folder-pill"
                class:active={kreaSelectMode || kreaSelectedIds.size > 0}
                on:click={toggleKreaSelectMode}
              >
                ✓ {$_("select", {}, "Select")}
              </button>
            {/if}
            {#if isMobile && (kreaGalleryMode === "timeline" || activeKreaAlbum || activeStorySubfolder) && kreaMonthScrubber.length >= 2}
              <button
                type="button"
                class="krea-scrubber-btn"
                class:active={kreaScrubberOpen}
                title={$_("media_jump_date", {}, "Jump to date")}
                on:click={() => (kreaScrubberOpen = !kreaScrubberOpen)}
              >
                <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
                  <rect x="3" y="4" width="18" height="18" rx="2" ry="2" />
                  <line x1="16" y1="2" x2="16" y2="6" />
                  <line x1="8" y1="2" x2="8" y2="6" />
                  <line x1="3" y1="10" x2="21" y2="10" />
                </svg>
              </button>
            {/if}
          </div>
        </div>

        {#if isLoadingFiles && items.length === 0 && !isGenerating}
          <div class="empty-gallery loading-gallery">
            <div class="gallery-load-spinner"></div>
            <p class="loading-gallery-text">{$_("krea_loading_creations", {}, "Загрузка творений...")}</p>
          </div>
        {:else if items.length === 0 && !isGenerating}
          <div class="empty-gallery studio-welcome-stage">
            <div class="welcome-stage-head">
              {#if !isMobileClientApp && studioBanner?.is_trial && studioBanner?.badge}
                <span class="welcome-trial-pill">{studioBanner.badge}</span>
              {/if}
              <h3>{$_("krea_welcome_title", {}, "Create your first shot in seconds")}</h3>
              <p>{$_("krea_welcome_desc", {}, "Pick any showcase card to try instantly, or compose a scene below in 3 clicks.")}</p>
            </div>

            <!-- Aesthetic Fanned Showcase Carousel (inspired by landing showcase) -->
            <div class="studio-showcase-fan" aria-label={$_("krea_showcase_aria", {}, "Example Krea 2 renders")}>
              {#each studioShowcaseCards as card, cIdx (card.id)}
                <div
                  class="studio-showcase-card"
                  class:is-center={cIdx === 2}
                  class:is-left-far={cIdx === 0}
                  class:is-left-mid={cIdx === 1}
                  class:is-right-mid={cIdx === 3}
                  class:is-right-far={cIdx === 4}
                >
                  <button
                    type="button"
                    class="studio-showcase-hit"
                    on:click={() => applyShowcaseCard(card, false)}
                    title={$_("krea_showcase_use_hint", {}, "Click to load this prompt into the composer")}
                  >
                    <img src={card.image} alt={$_(card.titleKey, {}, card.titleFallback)} loading="eager" />
                    <div class="studio-showcase-grad"></div>
                    <span class="studio-showcase-tag">{card.tag}</span>
                    <div class="studio-showcase-meta">
                      <span class="studio-showcase-title">{$_(card.titleKey, {}, card.titleFallback)}</span>
                    </div>
                  </button>
                  <button
                    type="button"
                    class="studio-showcase-try"
                    on:click|stopPropagation={() => applyShowcaseCard(card, true)}
                    title={$_("krea_showcase_try_hint", {}, "Generate with this prompt right now")}
                  >
                    ⚡ {$_("krea_showcase_try", {}, "Try")}
                  </button>
                </div>
              {/each}
            </div>

            <!-- 3-Click Visual Shot Builder ("Мастер кадра") -->
            <div class="shot-builder-card">
              <div class="shot-builder-head">
                <span class="shot-builder-title">🎬 {$_("krea_sb_title", {}, "Shot Builder")}</span>
                <span class="shot-builder-sub">{$_("krea_sb_subtitle", {}, "1. Subject · 2. Setting · 3. Pose")}</span>
              </div>

              <div class="shot-builder-row">
                <span class="sb-row-label">{$_("krea_sb_step1", {}, "Subject")}</span>
                <div class="sb-chips">
                  {#each shotSubjects as s (s.id)}
                    <button
                      type="button"
                      class="sb-chip"
                      class:active={shotSubjectId === s.id}
                      on:click={() => { shotSubjectId = s.id; promptText = buildShotBuilderPrompt(); tick().then(resizeTextarea); }}
                    >
                      <span>{s.emoji}</span>
                      <span>{$_(s.labelKey, {}, s.fallback)}</span>
                    </button>
                  {/each}
                </div>
              </div>

              <div class="shot-builder-row">
                <span class="sb-row-label">{$_("krea_sb_step2", {}, "Setting")}</span>
                <div class="sb-chips">
                  {#each shotSettings as st (st.id)}
                    <button
                      type="button"
                      class="sb-chip"
                      class:active={shotSettingId === st.id}
                      on:click={() => { shotSettingId = st.id; promptText = buildShotBuilderPrompt(); tick().then(resizeTextarea); }}
                    >
                      <span>{st.emoji}</span>
                      <span>{$_(st.labelKey, {}, st.fallback)}</span>
                    </button>
                  {/each}
                </div>
              </div>

              <div class="shot-builder-row">
                <span class="sb-row-label">{$_("krea_sb_step3", {}, "Framing")}</span>
                <div class="sb-chips">
                  {#each shotActions as ac (ac.id)}
                    <button
                      type="button"
                      class="sb-chip"
                      class:active={shotActionId === ac.id}
                      on:click={() => { shotActionId = ac.id; promptText = buildShotBuilderPrompt(); tick().then(resizeTextarea); }}
                    >
                      <span>{ac.emoji}</span>
                      <span>{$_(ac.labelKey, {}, ac.fallback)}</span>
                    </button>
                  {/each}
                </div>
              </div>

              <div class="shot-builder-actions">
                <button type="button" class="sb-btn-secondary" on:click={() => applyShotBuilder(false)}>
                  ✨ {$_("krea_sb_fill", {}, "Fill prompt")}
                </button>
                <button type="button" class="sb-btn-primary" on:click={() => applyShotBuilder(true)}>
                  ⚡ {$_("krea_sb_generate", {}, "Generate shot")}
                </button>
                {#if !isMobileClientApp && studioBanner?.chip_label && !activeRenderNodeId}
                  <button
                    type="button"
                    class="sb-btn-pro"
                    on:click={() => handleStudioBannerAction({ kind: "modal" })}
                  >
                    {studioBanner.chip_label}
                  </button>
                {/if}
              </div>
            </div>
          </div>
        {:else if kreaGalleryMode === "albums" && !activeKreaAlbum && !activeStorySubfolder && !isGenerating}
          <!-- CREATIONS AUTO-ALBUMS SHOWCASE -->
          <div class="krea-albums-showcase" in:fade={{ duration: 140 }}>
            {#if kreaAutoAlbums.personas.length > 0}
              <div class="krea-album-block">
                <div class="krea-album-head">
                  <h4>🎭 {$_("krea_personas_tab", {}, "Personas")}</h4>
                  <span class="krea-album-badge">{kreaAutoAlbums.personas.length}</span>
                </div>
                <div class="krea-personas-shelf">
                  {#each kreaAutoAlbums.personas as pAlb (pAlb.id)}
                    {@const cItem = pAlb.coverItem}
                    {@const cUrl = cItem ? (cItem.isVideo ? getVideoPosterUrl(cItem) : getThumbnailUrl(cItem)) : ""}
                    {@const blurCover = Boolean(cItem && effectiveContentMode !== "fun" && (cItem.sensitive || (cItem.hasSidecarReadme && !cItem.readmeLoaded)))}
                    <button type="button" class="krea-persona-album-tile" on:click={() => openKreaAlbum(pAlb)}>
                      <div class="krea-persona-ring">
                        {#if pAlb.avatarUrl}
                          <img src={pAlb.avatarUrl} alt={pAlb.title} loading="lazy" />
                        {:else if cUrl}
                          <img src={cUrl} alt={pAlb.title} loading="lazy" class:sensitive-blur={blurCover} />
                        {:else}
                          <span>{pAlb.title.slice(0, 1).toUpperCase()}</span>
                        {/if}
                      </div>
                      <span class="krea-pa-name">{pAlb.title}</span>
                      <span class="krea-pa-count">{pAlb.count}</span>
                    </button>
                  {/each}
                </div>
              </div>
            {/if}

            {#if kreaAutoAlbums.stories.length > 0}
              <div class="krea-album-block">
                <div class="krea-album-head">
                  <h4>🎬 {$_("media_stories", {}, "Stories & Series")}</h4>
                  <span class="krea-album-badge">{kreaAutoAlbums.stories.length}</span>
                </div>
                <div class="krea-albums-grid">
                  {#each kreaAutoAlbums.stories as stAlb (stAlb.id)}
                    {@const blurStoryCover = Boolean(effectiveContentMode !== "fun" && stAlb.sensitive)}
                    <div class="krea-album-card-wrap">
                      <button
                        type="button"
                        class="krea-album-card"
                        on:click={() => {
                          setKreaGalleryMode("timeline");
                          selectStorySubfolder(stAlb.slug);
                        }}
                      >
                        <div class="krea-album-cover">
                          {#if stAlb.coverUrl}
                            <img src={stAlb.coverUrl} alt={stAlb.title} loading="lazy" class:sensitive-blur={blurStoryCover} />
                          {:else}
                            <div class="krea-album-fallback folder-fallback">
                              <svg viewBox="0 0 16 16" width="64" height="64" aria-hidden="true">
                                <path fill="currentColor" d="M9.828 3h3.982a2 2 0 0 1 1.992 2.181l-.637 7A2 2 0 0 1 13.174 14H2.825a2 2 0 0 1-1.991-1.819l-.637-7a2 2 0 0 1 .342-1.31L.5 3a2 2 0 0 1 2-2h3.672a2 2 0 0 1 1.414.586l.828.828A2 2 0 0 0 9.828 3m-8.322.12q.322-.119.684-.12h5.396l-.707-.707A1 1 0 0 0 6.172 2H2.5a1 1 0 0 0-1 .981z" />
                              </svg>
                            </div>
                          {/if}
                          <div class="krea-album-grad">
                            <span class="krea-album-title">{stAlb.title}</span>
                          </div>
                        </div>
                      </button>
                      <button
                        type="button"
                        class="krea-album-fab civitai"
                        title={$_("story_publish_civitai_btn", {}, "Publish to CivitAI")}
                        on:click|stopPropagation={() => openPublishStoryFolderToCivitai(stAlb.slug)}
                      >🚀</button>
                    </div>
                  {/each}
                </div>
              </div>
            {/if}

            {#if kreaAutoAlbums.models.length > 0}
              <div class="krea-album-block">
                <div class="krea-album-head">
                  <h4>🎛️ {$_("media_models", {}, "Models & Formats")}</h4>
                  <span class="krea-album-badge">{kreaAutoAlbums.models.length}</span>
                </div>
                <div class="krea-albums-grid compact">
                  {#each kreaAutoAlbums.models as mAlb (mAlb.id)}
                    {@const cItem = mAlb.coverItem}
                    {@const cUrl = cItem ? (cItem.isVideo ? getVideoPosterUrl(cItem) : getThumbnailUrl(cItem)) : ""}
                    {@const blurCover = Boolean(cItem && effectiveContentMode !== "fun" && (cItem.sensitive || (cItem.hasSidecarReadme && !cItem.readmeLoaded)))}
                    <div class="krea-album-card-wrap">
                      <button type="button" class="krea-album-card compact" on:click={() => openKreaAlbum(mAlb)}>
                        <div class="krea-album-cover">
                          {#if cUrl}
                            <img src={cUrl} alt={mAlb.title} loading="lazy" class:sensitive-blur={blurCover} />
                          {:else}
                            <div class="krea-album-fallback">🎛️</div>
                          {/if}
                          <div class="krea-album-grad">
                            <span class="krea-album-title">{mAlb.title}</span>
                          </div>
                          <span class="krea-album-count">{mAlb.count}</span>
                        </div>
                      </button>
                      <button
                        type="button"
                        class="krea-album-fab"
                        title={$_("share_a_story", {}, "Share a story")}
                        on:click|stopPropagation={(e) => openKreaShareStoryForAlbum(mAlb, e)}
                      >📖</button>
                    </div>
                  {/each}
                </div>
              </div>
            {/if}

            {#if kreaAutoAlbums.tags.length > 0}
              <div class="krea-album-block">
                <div class="krea-album-head">
                  <h4>🏷️ {$_("media_themes", {}, "Themes & Tags")}</h4>
                  <span class="krea-album-badge">{kreaAutoAlbums.tags.length}</span>
                </div>
                <div class="krea-albums-grid compact">
                  {#each kreaAutoAlbums.tags as tAlb (tAlb.id)}
                    {@const cItem = tAlb.coverItem}
                    {@const cUrl = cItem ? (cItem.isVideo ? getVideoPosterUrl(cItem) : getThumbnailUrl(cItem)) : ""}
                    {@const blurCover = Boolean(cItem && effectiveContentMode !== "fun" && (cItem.sensitive || (cItem.hasSidecarReadme && !cItem.readmeLoaded)))}
                    <div class="krea-album-card-wrap">
                      <button type="button" class="krea-album-card compact" on:click={() => openKreaAlbum(tAlb)}>
                        <div class="krea-album-cover">
                          {#if cUrl}
                            <img src={cUrl} alt={tAlb.title} loading="lazy" class:sensitive-blur={blurCover} />
                          {:else}
                            <div class="krea-album-fallback">#</div>
                          {/if}
                          <div class="krea-album-grad">
                            <span class="krea-album-title">{tAlb.title}</span>
                          </div>
                          <span class="krea-album-count">{tAlb.count}</span>
                        </div>
                      </button>
                      <button
                        type="button"
                        class="krea-album-fab"
                        title={$_("share_a_story", {}, "Share a story")}
                        on:click|stopPropagation={(e) => openKreaShareStoryForAlbum(tAlb, e)}
                      >📖</button>
                    </div>
                  {/each}
                </div>
              </div>
            {/if}

            {#if kreaAutoAlbums.totalCount === 0}
              <div class="empty-gallery">
                <p>{$_("media_no_albums_yet", {}, "Switch to Timeline to browse all media.")}</p>
              </div>
            {/if}
          </div>

        {:else}
          <div
            class="krea-timeline-stream"
            bind:clientWidth={kreaStreamWidth}
            style={!isMobile ? `--krea-cols: ${kreaGridCols};` : ""}
          >
            {#if activeStorySubfolder && hasKreaStoryComic}
              <div class="krea-story-comic-lead" style={!isMobile ? "grid-column: 1 / -1; min-width: 0;" : ""}>
                <StoryComicView
                  markdown={activeStoryReadme}
                  folderTitle={activeStorySubfolder}
                  {isDarkTheme}
                  mediaVersion={kreaComicMediaVer}
                  resolveMediaUrl={resolveKreaComicMediaUrl}
                  resolvePosterUrl={resolveKreaComicPosterUrl}
                  isSensitiveMedia={(rel) => {
                    const low = String(rel || "").split("/").pop().toLowerCase();
                    const m = items.find((x) => String(x?.name || "").toLowerCase() === low);
                    return Boolean(m && (m.sensitive || (m.hasSidecarReadme && !m.readmeLoaded)));
                  }}
                  canShare={true}
                  canEdit={true}
                  canPublishCivitai={true}
                  onSave={handleSaveKreaStoryReadme}
                  on:image-click={handleKreaComicImageClick}
                  on:share={() => shareKreaStoryFolder(activeStorySubfolder)}
                  on:publish-civitai={() => openPublishStoryFolderToCivitai(activeStorySubfolder)}
                />
              </div>
            {/if}
            {#each kreaDisplayGroups as kGroup, kgIdx (kGroup.dayKey)}
              {@const isNewMonth = kgIdx === 0 || kreaDisplayGroups[kgIdx - 1].monthKey !== kGroup.monthKey}
              {@const groupItemCount = kGroup.items.length + (kGroup.hasPlaceholder ? 1 : 0)}
              {@const groupSpan = isMobile ? 1 : Math.min(kreaGridCols, Math.max(1, groupItemCount))}
              <div
                class="krea-day-group"
                style={!isMobile ? `${isNewMonth && kgIdx > 0 ? "grid-column-start: 1; " : ""}grid-column-end: span ${groupSpan}; min-width: 0;` : ""}
                data-krea-month={isNewMonth ? kGroup.monthKey : undefined}
              >
                {#if activeStorySubfolder && hasKreaStoryComic && kreaDisplayGroups.length <= 1}
                  <div class="krea-story-files-footer-head">
                    <span>📎 {$_("story_files_footer", {}, "Files")} · {groupItemCount}</span>
                  </div>
                {:else}
                  <div class="krea-day-sticky-head" class:is-sticky-head={isMobile || groupItemCount > kreaGridCols}>
                    <span class="krea-day-label" title={kGroup.dayLabel}>{kGroup.dayLabel}</span>
                    <span class="krea-day-count">{groupItemCount}</span>
                  </div>
                {/if}
                <div
                  class="gallery-grid"
                  style={!isMobile ? `grid-template-columns: repeat(${groupSpan}, minmax(0, 1fr));` : ""}
                >
            {#if kGroup.hasPlaceholder}
              <div class="gallery-card placeholder-card">
                <div class="placeholder-preview">
                  <div class="shimmer-mesh"></div>
                  <div class="glow-orb"></div>
                  <div class="placeholder-content">
                    <div class="status-pill">
                      <span class="pulse-dot"></span>
                      {#if generatingStage === "warming"}
                        <span class="status-text">⚡ {$_("krea_stage_warming", {}, "Прогрев студии")} {generationElapsed}s</span>
                      {:else if generatingStage === "generating"}
                        <span class="status-text">
                          🎨 {$_("krea_stage_generating", {}, "Генерация")}
                          {#if generatingTotalSteps > 0 && generatingStep > 0}
                            ({generatingStep}/{generatingTotalSteps})
                          {/if}
                          {generationElapsed}s
                        </span>
                      {:else}
                        <span class="status-text">📥 {$_("krea_stage_saving", {}, "Сохранение")} {generationElapsed}s</span>
                      {/if}
                    </div>
                    <p class="placeholder-prompt" title={generatingPrompt}>{generatingPrompt}</p>
                    <div class="placeholder-progress-bar">
                      <div
                        class="progress-bar-fill"
                        class:downloading={generatingStage === "saving"}
                        class:determinate={generatingStage === "generating" && generatingTotalSteps > 0 && generatingStep > 0}
                        style={generatingStage === "generating" && generatingTotalSteps > 0 && generatingStep > 0
                          ? `width: ${Math.max(6, Math.min(100, Math.round((generatingStep / generatingTotalSteps) * 100)))}%;`
                          : ""}
                      ></div>
                    </div>
                  </div>
                </div>
                <div class="card-footer-info placeholder-footer">
                  <span class="card-title">
                    {#if generatingStage === "warming"}
                      {warmingPhase === "loading_models"
                        ? $_("krea_stage_loading_models_hint", {}, "Загрузка модели и художественных стилей...")
                        : $_("krea_stage_warming_hint", {}, "Подготовка студии и загрузка моделей...")}
                    {:else if generatingStage === "generating"}
                      {generatingPassLabel
                        ? (generatingTotalSteps > 0 && generatingStep > 0
                            ? `${generatingPassLabel} (${generatingStep}/${generatingTotalSteps})`
                            : generatingPassLabel)
                        : (generatingTotalSteps > 0 && generatingStep > 0
                            ? $_("krea_stage_generating_steps_hint", { step: generatingStep, total: generatingTotalSteps }, `Отрисовка кадра (шаг ${generatingStep} из ${generatingTotalSteps})...`)
                            : (warmingPhase === "loading_models"
                              ? $_("krea_stage_loading_models_hint", {}, "Загрузка модели и художественных стилей...")
                              : $_("krea_stage_generating_hint", {}, "Отрисовка кадра нейросетью...")))}
                    {:else}
                      {$_("krea_stage_saving_hint", {}, "Запись файла и подготовка кадра...")}
                    {/if}
                  </span>
                  {#if generatingPersona}
                    <span class="persona-tag">👤 {generatingPersona}</span>
                  {/if}
                </div>
              </div>
            {/if}
            {#each kGroup.items as item (item.id)}
              {@const itemRefIdx = getGalleryItemRefIndex(item, attachedReferences)}
              {@const itemPendingSensitive = effectiveContentMode !== "fun" && Boolean(item.hasSidecarReadme && !item.readmeLoaded)}
              {@const itemConfirmedSensitive = effectiveContentMode !== "fun" && Boolean(item.sensitive)}
              {@const itemShouldBlur = itemConfirmedSensitive || itemPendingSensitive}
              {@const clickScope = activeKreaAlbum ? filteredKreaItems : kGroup.items}
              {@const immediateMemUrl = getImmediateMemoryUrl(item, imageBlobCache, thumbBlobCache)}
              {@const isKreaSelected = kreaSelectedIds.has(item.id)}
              <div class="gallery-card" use:lazyReadme={item} class:is-attached-ref={itemRefIdx >= 0} class:is-sensitive-card={itemShouldBlur} class:is-story-selected={isKreaSelected}>
                <!-- svelte-ignore a11y-click-events-have-key-events -->
                <!-- svelte-ignore a11y-no-static-element-interactions -->
                <div
                  class="gallery-card-thumb-wrap"
                  class:thumb-ready={Boolean(immediateMemUrl)}
                  class:is-sensitive-thumb-wrap={itemShouldBlur}
                  role="button"
                  tabindex="0"
                  on:click={() => {
                    if (kreaSelectMode || kreaSelectedIds.size > 0) {
                      toggleKreaCardSelected(item);
                    } else {
                      openGallery(item, clickScope);
                    }
                  }}
                  on:keydown={(e) => {
                    if (e.key === "Enter") {
                      if (kreaSelectMode || kreaSelectedIds.size > 0) toggleKreaCardSelected(item);
                      else openGallery(item, clickScope);
                    }
                  }}
                  on:mouseenter={() => {
                    if (item.isVideo && !itemShouldBlur) hoveredVideoId = item.id;
                  }}
                  on:mouseleave={() => {
                    if (item.isVideo && hoveredVideoId === item.id) {
                      hoveredVideoId = null;
                      playingVideoId = null;
                    }
                  }}
                >
                  {#if !activeStorySubfolder}
                    <button
                      type="button"
                      class="krea-card-select-check"
                      class:visible={kreaSelectMode || isKreaSelected}
                      class:checked={isKreaSelected}
                      title={$_("select", {}, "Select")}
                      on:click|stopPropagation={(e) => toggleKreaCardSelected(item, e)}
                    >
                      {isKreaSelected ? "✓" : ""}
                    </button>
                  {/if}
                  {#if item.isVideo}
                    {#if immediateMemUrl}
                      <img
                        src={immediateMemUrl}
                        alt={item.title || item.prompt}
                        class="gallery-thumb thumb-loaded"
                        class:sensitive-blur={itemShouldBlur}
                        decoding="async"
                        on:error={(e) => handleVideoPosterError(item, e)}
                      />
                    {:else}
                      <img
                        src=""
                        alt={item.title || item.prompt}
                        use:lazyLoad={(activeDevSegment, getVideoPosterUrl(item))}
                        class="gallery-thumb"
                        class:sensitive-blur={itemShouldBlur}
                        loading="lazy"
                        on:error={(e) => handleVideoPosterError(item, e)}
                      />
                    {/if}
                    {#if hoveredVideoId === item.id && !itemShouldBlur}
                      <video
                        src={(activeDevSegment, getFullImageUrl(item))}
                        autoplay
                        muted
                        loop
                        playsinline
                        preload="auto"
                        class="gallery-video-hover-layer"
                        class:is-playing={playingVideoId === item.id}
                        on:playing={() => {
                          if (hoveredVideoId === item.id) playingVideoId = item.id;
                        }}
                        on:error={(e) => handleVideoPreviewError(item, e)}
                      ></video>
                    {/if}
                    <div class="video-card-badge" title={$_("krea_video_stereo_badge", {}, "Видео со стереозвуком MiniMax-H3 (клик для просмотра со звуком)")}>
                      <span>🎬 MP4 · 🔊</span>
                      {#if item.duration}
                        <span>{item.duration}s</span>
                      {/if}
                    </div>
                  {:else}
                    {#if immediateMemUrl}
                      <img
                        src={immediateMemUrl}
                        alt={item.title || item.prompt}
                        class="gallery-thumb thumb-loaded"
                        class:sensitive-blur={itemShouldBlur}
                        decoding="async"
                        on:error={(e) => handleImageError(item, e)}
                      />
                    {:else}
                      <img
                        src=""
                        alt={item.title || item.prompt}
                        use:lazyLoad={(activeDevSegment, getThumbnailUrl(item))}
                        class="gallery-thumb"
                        class:sensitive-blur={itemShouldBlur}
                        loading="lazy"
                        on:error={(e) => handleImageError(item, e)}
                      />
                    {/if}
                    {#if itemRefIdx >= 0}
                      <div class="attached-ref-card-badge">
                        {studioEngineMode === "video"
                          ? (itemRefIdx === 0
                              ? $_("krea_card_keyframe_start", {}, "🎬 #1 Старт")
                              : $_("krea_card_keyframe_end", {}, "🎬 #2 Финал"))
                          : `📎 #${itemRefIdx + 1}`}
                      </div>
                    {/if}
                  {/if}
                  {#if itemConfirmedSensitive}
                    <div class="sensitive-gallery-badge">🔞 Sensitive</div>
                  {/if}
                  <div class="card-thumb-badges">
                    <span class="ai-gen-badge" title={$_("ai_generated_notice", {}, "AI-generated synthetic media")}>✨ AI</span>
                    {#if item.persona}
                      <span class="persona-tag">👤 {item.persona}</span>
                    {/if}
                    {#if item.totalTime}
                      <span class="card-time-tag" title={$_("krea_total_time", { total: item.totalTime, gpu: item.gpuTime ? `, GPU: ${item.gpuTime}s` : "" }, `Полное время: ${item.totalTime}s${item.gpuTime ? `, генерация GPU: ${item.gpuTime}s` : ""}`)}>
                        ⚡ {item.totalTime}s{#if item.gpuTime}<span class="gpu-sub">({item.gpuTime}s)</span>{/if}
                      </span>
                    {/if}
                  </div>
                </div>

                <div class="card-footer-info">
                  <div class="card-meta">
                    <span
                      class="card-title"
                      title={item.description && item.title && item.description !== item.title ? `${item.title} — ${item.description}` : (item.description || item.title || item.prompt)}
                    >
                      {formatGalleryCardLabel(item)}
                    </span>
                    {#if item.name}
                      <button
                        type="button"
                        class="card-filename-btn"
                        class:copied={copiedFilenameId === (item.id || item.name)}
                        title={`${$_("studio_copy_filename", {}, "Copy filename")}: ${item.name}`}
                        on:click|stopPropagation={() => copyCardFilename(item)}
                      >
                        <span class="card-filename-text">{item.name}</span>
                        {#if copiedFilenameId === (item.id || item.name)}
                          <svg viewBox="0 0 24 24" width="10" height="10" fill="none" stroke="#10b981" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                            <polyline points="20 6 9 17 4 12" />
                          </svg>
                        {:else}
                          <svg viewBox="0 0 24 24" width="10" height="10" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                            <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
                            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                          </svg>
                        {/if}
                      </button>
                    {/if}
                  </div>

                  <!-- svelte-ignore a11y-click-events-have-key-events -->
                  <!-- svelte-ignore a11y-no-static-element-interactions -->
                  <div class="card-toolbar" on:click|stopPropagation>
                    {#if item.prompt || item.title}
                      <button
                        type="button"
                        class="toolbar-btn"
                        class:copied={copiedPromptId === item.id}
                        title={$_("copy_prompt", {}, "Копировать промпт")}
                        on:click|stopPropagation={() => copyPrompt(item.prompt || item.title, item.id)}
                      >
                        {#if copiedPromptId === item.id}
                          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="#10b981" stroke-width="2.5">
                            <polyline points="20 6 9 17 4 12" />
                          </svg>
                        {:else}
                          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
                            <rect x="9" y="9" width="13" height="13" rx="2" ry="2" />
                            <path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1" />
                          </svg>
                        {/if}
                      </button>

                      <button
                        type="button"
                        class="toolbar-btn"
                        title={$_("repeat_prompt", {}, "Повторить промпт")}
                        on:click|stopPropagation={() => repeatPrompt(item.prompt || item.title, item)}
                      >
                        <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
                          <polyline points="1 4 1 10 7 10" />
                          <path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10" />
                        </svg>
                      </button>
                    {/if}

                    <button
                      type="button"
                      class="toolbar-btn"
                      title={$_("download", {}, "Скачать")}
                      on:click|stopPropagation={() => downloadImage(item)}
                    >
                      <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
                        <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                        <polyline points="7 10 12 15 17 10" />
                        <line x1="12" y1="15" x2="12" y2="3" />
                      </svg>
                    </button>

                    <button
                      type="button"
                      class="toolbar-btn"
                      title={$_("share", {}, "Поделиться")}
                      on:click|stopPropagation={() => shareImage(item)}
                    >
                      <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
                        <circle cx="18" cy="5" r="3" />
                        <circle cx="6" cy="12" r="3" />
                        <circle cx="18" cy="19" r="3" />
                        <line x1="8.59" y1="13.51" x2="15.42" y2="17.49" />
                        <line x1="15.41" y1="6.51" x2="8.59" y2="10.49" />
                      </svg>
                    </button>

                    {#if !isPrivateMode && studioTier !== "owner"}
                      <button
                        type="button"
                        class="toolbar-btn"
                        title={$_("report_ai_content", {}, "Report offensive content")}
                        aria-label={$_("report_ai_content", {}, "Report offensive content")}
                        on:click|stopPropagation={() => { reportStudioItem = item; }}
                      >
                        <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2">
                          <path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z" />
                          <line x1="4" y1="22" x2="4" y2="15" />
                        </svg>
                      </button>
                    {/if}

                    {#if canPublishCivitai}
                      <button
                        type="button"
                        class="toolbar-btn civitai-publish-btn {item.civitaiPostUrl ? 'published' : ''}"
                        disabled={isPublishingCivitai}
                        title={item.civitaiPostUrl ? $_("civitai_already_published_hint", {}, "In Autopilot (click to resend)") : $_("publish_civitai", {}, "Publish")}
                        on:click|stopPropagation={() => publishToCivitai(item)}
                      >
                        <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                          <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                          <polyline points="17 8 12 3 7 8" />
                          <line x1="12" y1="3" x2="12" y2="15" />
                        </svg>
                      </button>
                    {/if}

                    {#if !item.isVideo}
                      {#if canShowDirectorStoryboard}
                        <button
                          type="button"
                          class="toolbar-btn card-story-btn"
                          title={$_("krea_start_story_from_image_hint", {}, "Start a new storyboard from this image")}
                          on:click|stopPropagation={() => startStoryFromGalleryItem(item)}
                        >
                          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                            <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
                            <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
                          </svg>
                        </button>
                      {/if}
                      {#if canShowVideoTab}
                        <button
                          type="button"
                          class="toolbar-btn card-animate-btn"
                          class:active={studioEngineMode === "video" && itemRefIdx >= 0 && videoRefMode === "keyframe"}
                          title={studioEngineMode === "video" && itemRefIdx >= 0 && videoRefMode === "keyframe"
                            ? $_("krea_remove_video_keyframe", { idx: itemRefIdx + 1 }, `Убрать опорный кадр #${itemRefIdx + 1}`)
                            : (studioEngineMode === "video" && attachedReferences.length === 1 && videoRefMode === "keyframe"
                                ? $_("krea_add_second_keyframe", {}, "Добавить как #2 финальный кадр перехода (<Picture 2>)")
                                : (studioEngineMode === "video" && attachedReferences.length >= 2 && videoRefMode === "keyframe"
                                    ? $_("krea_replace_second_keyframe", {}, "Заменить #2 финальный кадр перехода (<Picture 2>)")
                                    : $_("krea_animate_with_sound", {}, "Оживить кадр со звуком — задать #1 старт (MiniMax-H3 FL2VA)")))}
                          on:click|stopPropagation={() => animateGalleryItem(item)}
                        >
                          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                            <rect x="2" y="4" width="20" height="16" rx="2" ry="2" />
                            <polygon points="10 9 15 12 10 15 10 9" fill="currentColor" stroke="none" />
                          </svg>
                        </button>
                      {/if}

                      {#if studioEngineMode !== "sdxl"}
                        <button
                          type="button"
                          class="toolbar-btn card-ref-btn"
                          class:active={itemRefIdx >= 0}
                          title={itemRefIdx >= 0
                            ? $_("krea_remove_ref_idx", { idx: itemRefIdx + 1 }, `Убрать референс #${itemRefIdx + 1}`)
                            : (studioEngineMode === "video"
                                ? $_("krea_use_as_subject_ref", {}, "Референс персонажа / образа для свободной видеосцены (Ref2VA)")
                                : (attachedReferences.length === 1
                                    ? $_("krea_use_as_second_ref", {}, "Добавить как референс #2")
                                    : (attachedReferences.length >= 2
                                        ? $_("krea_replace_second_ref", {}, "Заменить референс #2")
                                        : $_("krea_use_as_ref", {}, "Использовать как референс"))))}
                          on:click|stopPropagation={() => addGalleryItemAsReference(item)}
                        >
                          <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                            <path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z" />
                            <circle cx="12" cy="13" r="4" />
                          </svg>
                        </button>
                      {/if}
                    {:else if canShowVideoTab}
                      <button
                        type="button"
                        class="toolbar-btn card-extend-btn"
                        class:active={Boolean(extendingVideoItem && ((extendingVideoItem.path && extendingVideoItem.path === item.path) || extendingVideoItem.name === item.name))}
                        title={extendingVideoItem && ((extendingVideoItem.path && extendingVideoItem.path === item.path) || extendingVideoItem.name === item.name)
                          ? $_("krea_cancel_extend_video", {}, "Отменить продолжение этого видео")
                          : $_("krea_extend_video_btn", {}, "Продлить видео (+5 сек со звуком, MiniMax-H3 Continuity)")}
                        on:click|stopPropagation={() => extendGalleryVideo(item)}
                      >
                        <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                          <polygon points="5 4 15 12 5 20 5 4" />
                          <line x1="19" y1="7" x2="19" y2="17" />
                          <line x1="15" y1="12" x2="23" y2="12" />
                        </svg>
                      </button>
                    {/if}
                    <button
                      type="button"
                      class="toolbar-btn card-delete-btn"
                      title={$_("krea_persona_delete", {}, "Удалить")}
                      on:click|stopPropagation={(e) => deleteCreation(item, e)}
                    >
                      <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                        <line x1="18" y1="6" x2="6" y2="18" />
                        <line x1="6" y1="6" x2="18" y2="18" />
                      </svg>
                    </button>
                  </div>
                </div>
              </div>
            {/each}
                </div>
              </div>
            {/each}
            {#if filteredKreaItems.length > kreaVisibleLimit}
              <div
                class="krea-load-more-sentinel"
                style="grid-column: 1 / -1; height: 48px;"
                use:kreaLoadMoreSentinel
              ></div>
            {/if}
          </div>
        {/if}
      </section>
    {/if}
  </main>

  {#if studioCanScrollUp || studioCanScrollDown}
    <div
      class="studio-scroll-nav"
      transition:fade={{ duration: 140 }}
    >
      {#if studioCanScrollUp}
        <button
          type="button"
          class="studio-scroll-btn"
          title={$_("studio_scroll_top", {}, "Scroll to top")}
          aria-label={$_("studio_scroll_top", {}, "Scroll to top")}
          on:click={scrollStudioToTop}
        >
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="18 15 12 9 6 15" />
            <line x1="6" y1="6" x2="18" y2="6" />
          </svg>
        </button>
      {/if}
      {#if studioCanScrollDown}
        <button
          type="button"
          class="studio-scroll-btn"
          title={$_("studio_scroll_bottom", {}, "Scroll to bottom")}
          aria-label={$_("studio_scroll_bottom", {}, "Scroll to bottom")}
          on:click={scrollStudioToBottom}
        >
          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round">
            <polyline points="6 9 12 15 18 9" />
            <line x1="6" y1="18" x2="18" y2="18" />
          </svg>
        </button>
      {/if}
    </div>
  {/if}

  {#if kreaShowTimelineScrubber && (!isMobile || kreaScrubberOpen)}
    {#if isMobile && kreaScrubberOpen}
      <!-- svelte-ignore a11y_click_events_have_key_events -->
      <!-- svelte-ignore a11y_no_static_element_interactions -->
      <div class="krea-scrubber-backdrop" on:click={() => (kreaScrubberOpen = false)}></div>
    {/if}
    <nav class="krea-date-scrubber" class:mobile-open={isMobile && kreaScrubberOpen} aria-label="Creations date scrubber">
      {#each kreaMonthScrubber.slice(0, 36) as sc (sc.key)}
        <button
          type="button"
          class="krea-scrubber-tick"
          class:active={activeKreaScrubberKey === sc.key}
          title={sc.fullLabel}
          on:click={() => jumpToKreaMonth(sc)}
        >
          <span>{sc.shortLabel} '{String(sc.year).slice(-2)}</span>
          <span class="krea-scrubber-dot"></span>
        </button>
      {/each}
    </nav>
  {/if}

  <!-- Sticky Bottom Generation Composer with Sliders -->
  {#if activeTab !== "ambassador"}
  <footer class="studio-composer" use:trackComposerHeight>
    {#if showShotBuilderDrawer && items.length > 0}
      <div class="shot-builder-card shot-builder-popover" transition:fade={{ duration: 120 }}>
        <div class="shot-builder-head">
          <span class="shot-builder-title">🎬 {$_("krea_sb_title", {}, "Shot Builder")}</span>
          <button type="button" class="studio-notice-close" aria-label={$_("close", {}, "Close")} on:click={() => (showShotBuilderDrawer = false)}>✕</button>
        </div>
        <div class="shot-builder-row">
          <span class="sb-row-label">{$_("krea_sb_step1", {}, "Subject")}</span>
          <div class="sb-chips">
            {#each shotSubjects as s (s.id)}
              <button type="button" class="sb-chip" class:active={shotSubjectId === s.id} on:click={() => { shotSubjectId = s.id; promptText = buildShotBuilderPrompt(); tick().then(resizeTextarea); }}>
                <span>{s.emoji}</span><span>{$_(s.labelKey, {}, s.fallback)}</span>
              </button>
            {/each}
          </div>
        </div>
        <div class="shot-builder-row">
          <span class="sb-row-label">{$_("krea_sb_step2", {}, "Setting")}</span>
          <div class="sb-chips">
            {#each shotSettings as st (st.id)}
              <button type="button" class="sb-chip" class:active={shotSettingId === st.id} on:click={() => { shotSettingId = st.id; promptText = buildShotBuilderPrompt(); tick().then(resizeTextarea); }}>
                <span>{st.emoji}</span><span>{$_(st.labelKey, {}, st.fallback)}</span>
              </button>
            {/each}
          </div>
        </div>
        <div class="shot-builder-row">
          <span class="sb-row-label">{$_("krea_sb_step3", {}, "Framing")}</span>
          <div class="sb-chips">
            {#each shotActions as ac (ac.id)}
              <button type="button" class="sb-chip" class:active={shotActionId === ac.id} on:click={() => { shotActionId = ac.id; promptText = buildShotBuilderPrompt(); tick().then(resizeTextarea); }}>
                <span>{ac.emoji}</span><span>{$_(ac.labelKey, {}, ac.fallback)}</span>
              </button>
            {/each}
          </div>
        </div>
        <div class="shot-builder-actions">
          <button type="button" class="sb-btn-secondary" on:click={() => applyShotBuilder(false)}>✨ {$_("krea_sb_fill", {}, "Fill prompt")}</button>
          <button type="button" class="sb-btn-primary" on:click={() => applyShotBuilder(true)}>⚡ {$_("krea_sb_generate", {}, "Generate shot")}</button>
        </div>
      </div>
    {/if}

    {#if !isMobileClientApp && studioBanner && (!canShowStudioTab || studioBanner.is_trial) && !activeRenderNodeId && !dismissedStudioBanner}
      <div class="studio-byo-teaser" class:is-trial={Boolean(studioBanner.is_trial)} class:highlight-pulse={highlightStudioBanner} transition:fade={{ duration: 150 }}>
        <div class="studio-byo-teaser-copy">
          {#if studioBanner.badge}
            <span class="studio-byo-badge">{studioBanner.badge}</span>
          {/if}
          {#if studioBanner.text}
            <span class="studio-byo-text">{studioBanner.text}</span>
          {/if}
        </div>
        <div class="studio-byo-actions">
          {#each (studioBanner.actions || []) as act}
            {#if act.kind === "link" && act.href}
              <a
                href={act.href}
                target="_blank"
                rel="noopener noreferrer"
                class="studio-byo-btn"
                class:primary={Boolean(act.primary)}
                class:ghost={Boolean(act.ghost)}
              >
                {act.label}
              </a>
            {:else}
              <button
                type="button"
                class="studio-byo-btn"
                class:primary={Boolean(act.primary)}
                class:ghost={Boolean(act.ghost)}
                on:click={(e) => {
                  e.stopPropagation();
                  handleStudioBannerAction(act);
                }}
              >
                {act.label}
              </button>
            {/if}
          {/each}
          <button
            type="button"
            class="studio-notice-close"
            aria-label={$_("close", {}, "Close")}
            on:click={dismissStudioBanner}
          >
            ✕
          </button>
        </div>
      </div>
    {/if}

    {#if autopilotToastMsg}
      <div class="studio-notice-banner" style="background: rgba(16, 185, 129, 0.14); border-color: rgba(16, 185, 129, 0.35);" transition:fade={{ duration: 120 }}>
        <div class="studio-notice-text" style="color: #6ee7b7;">{autopilotToastMsg}</div>
        <div class="studio-notice-actions">
          <button type="button" class="studio-notice-close" on:click={() => (autopilotToastMsg = "")} aria-label="Close">
            ✕
          </button>
        </div>
      </div>
    {/if}
    {#if mediaGenDisabled}
      <div class="studio-notice-banner" transition:fade={{ duration: 120 }}>
        <div class="studio-notice-text">⚡ {$_("strata_media_gen_disabled", {}, "Image & video generation is paused while Strata MoE is active on the GPU. Browsing your gallery remains available.")}</div>
      </div>
    {/if}
    {#if generationError}
      {@const sanitizedErr = sanitizeExternalCheckoutText(generationError)}
      {@const errLink = extractUrlFromText(sanitizedErr)}
      {@const errCleanText = stripUrlFromText(sanitizedErr)}
      <div class="studio-notice-banner" transition:fade={{ duration: 120 }}>
        <div class="studio-notice-text">{errCleanText || sanitizedErr}</div>
        <div class="studio-notice-actions">
          {#if errLink && !isMobileClientApp}
            <a href={errLink} target="_blank" rel="noopener noreferrer" class="studio-notice-cta">
              ⚡ Creative Studio →
            </a>
          {/if}
          <button type="button" class="studio-notice-close" on:click={() => (generationError = "")} aria-label="Close">
            ✕
          </button>
        </div>
      </div>
    {/if}

    <!-- Controls Row -->
    <div class="composer-controls-row">
      <div class="composer-controls-right">
        <!-- Quick AI Assistant Director Toggle Pill -->
        {#if canShowDirector}
          <button
            type="button"
            class="toggle-director-pill"
            class:open={showDirectorPanel}
            class:active={showDirectorPanel}
            title={`${activeDirector.name} — ${activeDirector.title}`}
            on:click={toggleDirectorPanel}
          >
            <img
              src={activeDirector.avatar}
              alt=""
              class="director-pill-avatar"
              on:error={(e) => { if (e.currentTarget.src !== "/img/june.png") e.currentTarget.src = "/img/june.png"; }}
            />
            <span class="pill-label-desktop">{activeDirector.name}</span>
            <span class="pill-chevron">{showDirectorPanel ? "▶" : "◀"}</span>
          </button>
        {/if}

        <!-- Prompt History Toggle Pill -->
        <button
          type="button"
          class="toggle-history-pill"
          class:open={showPromptsPopup}
          class:active={showPromptsPopup}
          title={$_("krea_prompt_history", {}, "История промптов")}
          on:click|stopPropagation={() => (showPromptsPopup = !showPromptsPopup)}
        >
          <span class="pill-label-desktop">{$_("krea_history_pill", {}, "История")}</span>
          <span class="pill-label-mobile">🕒</span>
          <span class="pill-chevron">{showPromptsPopup ? "▼" : "▲"}</span>
        </button>

        <!-- Tags Preview Toggle Button -->
        <button
          type="button"
          class="toggle-tokens-btn"
          class:open={showPromptTokensPreview}
          class:active={showPromptTokensPreview}
          title={$_("krea_toggle_tags_title", {}, "Показать/скрыть теги")}
          on:click={() => (showPromptTokensPreview = !showPromptTokensPreview)}
        >
          <span class="pill-label-desktop">{$_("krea_show_tags", {}, "Теги")}</span>
          <span class="pill-label-mobile">🏷️</span>
          <span class="pill-chevron">{showPromptTokensPreview ? "▼" : "▲"}</span>
        </button>

        <!-- Parameters Toggle Button -->
        <button
          class="toggle-sliders-btn"
          class:open={showSlidersPanel}
          title={$_("krea_params_sliders", {}, "Параметры")}
          on:click={() => (showSlidersPanel = !showSlidersPanel)}
        >
          <span class="pill-label-desktop">{$_("krea_params_sliders", {}, "Параметры")}</span>
          <span class="pill-label-mobile">🎛️</span>
          <span class="pill-chevron">{showSlidersPanel ? "▼" : "▲"}</span>
        </button>

        <!-- GPU Render Node Control (P2P Vast.ai / Cloud GPU by LinkID) -->
        <div class="render-node-control" class:active={showRenderNodePopup}>
          <button
            type="button"
            class="render-node-pill"
            class:connected={Boolean(activeRenderNodeId && renderNodeInfo?.online)}
            class:sleeping={Boolean(activeRenderNodeId && !renderNodeInfo?.online)}
            class:open={showRenderNodePopup}
            title={activeRenderNodeId
              ? (renderNodeInfo?.online
                ? `${renderNodeInfo.gpu_name || "GPU"} (${activeRenderNodeId})`
                : $_("krea_render_node_sleeping_hint", {}, "Node is currently sleeping or offline. Start your Vast.ai / cloud instance and retry."))
              : $_("krea_render_node_title", {}, "Connect a remote GPU Render Node (Vast.ai / RunPod LinkID)")}
            on:click={(e) => {
              e.stopPropagation();
              showRenderNodePopup = !showRenderNodePopup;
              if (showRenderNodePopup) {
                renderNodeInput = activeRenderNodeId || renderNodeInput;
                showAdvancedSettings = false;
                showStyleDropdown = false;
                showArchetypeDropdown = false;
              }
            }}
          >
            <span class="rn-dot" class:online={Boolean(activeRenderNodeId && renderNodeInfo?.online)} class:offline={Boolean(activeRenderNodeId && !renderNodeInfo?.online)}></span>
            <span class="pill-label-desktop">{renderNodeShortLabel}</span>
            <span class="pill-label-mobile">⚡</span>
            <span class="pill-chevron">{showRenderNodePopup ? "▼" : "▲"}</span>
          </button>

          {#if showRenderNodePopup}
            <!-- svelte-ignore a11y-click-events-have-key-events -->
            <!-- svelte-ignore a11y-no-static-element-interactions -->
            <div class="dropdown-popup-menu render-node-popup" transition:fade={{ duration: 100 }} on:click|stopPropagation>
              <div class="popup-menu-header">
                <span>{$_("krea_render_node_header", {}, "GPU Render Node")}</span>
                {#if activeRenderNodeId}
                  <span class="rn-status-badge" class:online={Boolean(renderNodeInfo?.online)} class:offline={!renderNodeInfo?.online}>
                    {renderNodeInfo?.online ? $_("krea_render_node_online", {}, "Online") : $_("krea_render_node_sleeping", {}, "Sleeping")}
                  </span>
                {/if}
              </div>
              <p class="rn-desc">
                {$_("krea_render_node_desc", {}, "Keep your chat LLM and browser gallery here while routing image & video rendering to your cloud GPU node by LinkID.")}
              </p>
              <div class="rn-input-row">
                <input
                  type="text"
                  class="rn-link-input"
                  placeholder={$_("krea_render_node_placeholder", {}, "Paste GPU Node LinkID...")}
                  bind:value={renderNodeInput}
                  on:keydown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      probeAndSaveRenderNode(renderNodeInput, true);
                    }
                  }}
                />
                <button
                  type="button"
                  class="rn-connect-btn"
                  disabled={isProbingRenderNode || !renderNodeInput.trim()}
                  on:click={() => probeAndSaveRenderNode(renderNodeInput, true)}
                >
                  {isProbingRenderNode ? "..." : $_("krea_render_node_connect", {}, "Connect")}
                </button>
              </div>
              {#if activeRenderNodeId && renderNodeInfo}
                <div class="rn-details-box" class:online={Boolean(renderNodeInfo.online)}>
                  {#if renderNodeInfo.online}
                    <div class="rn-gpu-line">
                      <strong>{renderNodeInfo.gpu_name || "Cloud GPU"}</strong>
                      {#if renderNodeInfo.vram_gb}
                        <span>• {renderNodeInfo.vram_gb} GB</span>
                      {/if}
                    </div>
                    <div class="rn-tags">
                      {#if renderNodeInfo.has_strataring}<span class="rn-chip">StrataRing</span>{/if}
                      {#if renderNodeInfo.has_krea2}<span class="rn-chip">Krea 2 BF16</span>{/if}
                      {#if renderNodeInfo.has_zimage}<span class="rn-chip">Z-Image</span>{/if}
                      {#if renderNodeInfo.has_minimax_h3}<span class="rn-chip">MiniMax H3</span>{/if}
                      {#if renderNodeInfo.has_sdxl}<span class="rn-chip">SDXL</span>{/if}
                    </div>
                  {:else}
                    <div class="rn-offline-text">
                      {$_("krea_render_node_sleeping_hint", {}, "Node is currently sleeping or offline. Start your Vast.ai / cloud instance and retry.")}
                    </div>
                  {/if}
                  <div class="rn-footer-actions">
                    <button
                      type="button"
                      class="mini-act-btn"
                      disabled={isProbingRenderNode}
                      on:click={() => probeAndSaveRenderNode(activeRenderNodeId, true)}
                    >
                      ↻ {$_("krea_render_node_check", {}, "Check")}
                    </button>
                    <button
                      type="button"
                      class="mini-act-btn"
                      on:click={disconnectRenderNode}
                    >
                      {$_("krea_render_node_disconnect", {}, "Disconnect")}
                    </button>
                  </div>
                </div>
              {/if}
              {#if renderNodeError && (!renderNodeInfo || renderNodeInfo.online)}
                <div class="rn-error-msg">{renderNodeError}</div>
              {/if}

            </div>
          {/if}
        </div>

        <!-- Gear Settings Control (Extreme Right) -->
        <div class="advanced-settings-control" class:active={showAdvancedSettings}>
          <button
            type="button"
            class="advanced-gear-btn"
            class:active={showAdvancedSettings}
            title={$_("krea_advanced_gear_title", {}, "Параметры генерации: Шаги, CFG, Детализация")}
            on:click={(e) => {
              e.stopPropagation();
              showAdvancedSettings = !showAdvancedSettings;
              if (showAdvancedSettings) {
                showRenderNodePopup = false;
                showStyleDropdown = false;
                showArchetypeDropdown = false;
              }
            }}
          >
            <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
              <path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/>
              <circle cx="12" cy="12" r="3"/>
            </svg>
            <span class="gear-summary-text pill-label-desktop">{sliders.steps} {$_("krea_steps_short", {}, "ш.")} / {sliders.cfg} cfg</span>
            <span class="pill-chevron">{showAdvancedSettings ? "▼" : "▲"}</span>
          </button>

          {#if showAdvancedSettings}
            <!-- svelte-ignore a11y-click-events-have-key-events -->
            <!-- svelte-ignore a11y-no-static-element-interactions -->
            <div class="dropdown-popup-menu advanced-popup" transition:fade={{ duration: 100 }} on:click|stopPropagation>
              <div class="popup-menu-header">
                <span>{$_("krea_advanced_settings", {}, "Параметры генерации")}</span>
                <button
                  type="button"
                  class="popup-reset-link"
                  on:click={resetAdvancedToModelDefaults}
                  title={$_("krea_advanced_reset_title", {}, "Сбросить к рекомендованным значениям для выбранной модели")}
                >
                  {$_("krea_reset", {}, "Сбросить")}
                </button>
              </div>

              <div class="advanced-popup-body">
                <!-- Setting 1: Detail Slider -->
                <div class="advanced-setting-row">
                  <div class="setting-title-row">
                    <span class="setting-name">{$_("krea_detail_label", {}, "Детализация (Detail):")}</span>
                    <span class="setting-val-badge">{sliders.detail > 0 ? `+${sliders.detail}` : sliders.detail}</span>
                  </div>
                  <input
                    type="range"
                    min="0.0"
                    max="1.0"
                    step="0.1"
                    bind:value={sliders.detail}
                    on:input={() => { sliders = { ...sliders }; saveLocalSliders(sliders); }}
                    class="slider-input advanced-slider"
                  />
                  <div class="setting-subtext">
                    <span>{$_("krea_detail_soft", {}, "Мягко (0.0)")}</span>
                    <span>{$_("krea_detail_normal", {}, "Норма (0.5)")}</span>
                    <span>{$_("krea_detail_ultra", {}, "Чётко (1.0)")}</span>
                  </div>
                </div>

                <!-- Setting 2: Steps Slider -->
                <div class="advanced-setting-row">
                  <div class="setting-title-row">
                    <span class="setting-name">{$_("krea_steps", {}, "Шаги (Steps):")}</span>
                    <span class="setting-val-badge">{sliders.steps} {studioEngineMode === "sdxl" ? (sliders.steps <= 8 ? "(Fast)" : "(SDXL)") : (sliders.steps <= 8 ? "(Turbo)" : "")}</span>
                  </div>
                  {#if studioEngineMode === "sdxl"}
                    <input
                      type="range"
                      min="4"
                      max="45"
                      step="1"
                      bind:value={sliders.steps}
                      on:input={() => { sliders = { ...sliders }; saveLocalSliders(sliders); }}
                      class="slider-input advanced-slider"
                    />
                    <div class="setting-subtext">
                      <span>6 (Fast)</span>
                      <span>24 (SDXL/Pony)</span>
                      <span>45 (Max)</span>
                    </div>
                  {:else if studioEngineMode === "turbo"}
                    <input
                      type="range"
                      min="4"
                      max="20"
                      step="1"
                      bind:value={sliders.steps}
                      on:input={() => { sliders = { ...sliders }; saveLocalSliders(sliders); }}
                      class="slider-input advanced-slider"
                    />
                    <div class="setting-subtext">
                      <span>4 (Draft)</span>
                      <span>8 (Turbo)</span>
                      <span>12 (HQ)</span>
                      <span>20 (Max)</span>
                    </div>
                  {:else}
                    <input
                      type="range"
                      min="1"
                      max="60"
                      step="1"
                      bind:value={sliders.steps}
                      on:input={() => { sliders = { ...sliders }; saveLocalSliders(sliders); }}
                      class="slider-input advanced-slider"
                    />
                    <div class="setting-subtext">
                      <span>8 (Turbo)</span>
                      <span>12 (Muse)</span>
                      <span>30 (Full)</span>
                      <span>60 (Max)</span>
                    </div>
                  {/if}
                </div>

                <!-- Setting 3: CFG Scale -->
                <div class="advanced-setting-row">
                  <div class="setting-title-row">
                    <span class="setting-name">{$_("krea_cfg", {}, "Сила промпта (CFG Scale):")}</span>
                    <span class="setting-val-badge">{sliders.cfg}</span>
                  </div>
                  {#if studioEngineMode === "sdxl"}
                    <input
                      type="range"
                      min="1.0"
                      max="9.0"
                      step="0.1"
                      bind:value={sliders.cfg}
                      on:input={() => { sliders = { ...sliders }; saveLocalSliders(sliders); }}
                      class="slider-input advanced-slider"
                    />
                    <div class="setting-subtext">
                      <span>2.0 (Fast)</span>
                      <span>4.5 (Pony)</span>
                      <span>7.0 (Strong)</span>
                    </div>
                  {:else if studioEngineMode === "turbo"}
                    <input
                      type="range"
                      min="1.0"
                      max="4.0"
                      step="0.1"
                      bind:value={sliders.cfg}
                      on:input={() => { sliders = { ...sliders }; saveLocalSliders(sliders); }}
                      class="slider-input advanced-slider"
                    />
                    <div class="setting-subtext">
                      <span>1.0 (Turbo)</span>
                      <span>2.0 (Guided)</span>
                      <span>4.0 (Max)</span>
                    </div>
                  {:else}
                    <input
                      type="range"
                      min="1.0"
                      max="12.0"
                      step="0.1"
                      bind:value={sliders.cfg}
                      on:input={() => { sliders = { ...sliders }; saveLocalSliders(sliders); }}
                      class="slider-input advanced-slider"
                    />
                    <div class="setting-subtext">
                      <span>1.0 ({$_("krea_cfg_soft", {}, "Мягко")})</span>
                      <span>1.5 ({$_("krea_realism", {}, "Реализм")})</span>
                      <span>2.0 ({$_("krea_semi_realism", {}, "Полуреализм")})</span>
                      <span>3.0 ({$_("krea_anima", {}, "Анима")})</span>
                    </div>
                  {/if}
                </div>

                <!-- Setting 4: Negative Prompt -->
                <div class="advanced-setting-row">
                  <div class="setting-title-row">
                    <span class="setting-name">{$_("krea_negative_prompt_label", {}, "Negative prompt:")}</span>
                    {#if sliders.negative_prompt}
                      <button
                        type="button"
                        class="popup-reset-link"
                        on:click={() => { sliders.negative_prompt = ""; sliders = { ...sliders }; saveLocalSliders(sliders); }}
                      >
                        {$_("krea_clear", {}, "Clear")}
                      </button>
                    {/if}
                  </div>
                  <textarea
                    rows="2"
                    class="negative-prompt-textarea"
                    placeholder={$_("krea_negative_prompt_placeholder", {}, "Exclude details (e.g. glasses, hat, dark background)...")}
                    bind:value={sliders.negative_prompt}
                    on:input={() => { sliders = { ...sliders }; saveLocalSliders(sliders); }}
                  ></textarea>
                </div>
              </div>

              <div class="popup-menu-footer">
                <span class="popup-count-hint">
                  {$_("krea_model_label", {}, "Модель:")}
                  {#if sliders.base_model === "sdxl_realistic"}
                    {sdxlLabel("realistic", effectiveContentMode, sdxlModelLabels)}
                  {:else if sliders.base_model === "sdxl_perfect"}
                    {sdxlLabel("perfect", effectiveContentMode, sdxlModelLabels)}
                  {:else if sliders.base_model === "sdxl_fantasy"}
                    {sdxlLabel("fantasy", effectiveContentMode, sdxlModelLabels)}
                  {:else if sliders.base_model === "sdxl_tooned"}
                    {sdxlLabel("tooned", effectiveContentMode, sdxlModelLabels)}
                  {:else if sliders.base_model === "anima"}
                    {$_("krea_anima", {}, "Анима")}
                  {:else if sliders.base_model === "sick_ollie"}
                    {$_("krea_raw_ollie", {}, "Raw")}
                  {:else if sliders.base_model === "semi_realism"}
                    {$_("krea_semi_realism", {}, "Полуреализм")}
                  {:else}
                    {$_("krea_realism", {}, "Реализм")}
                  {/if}
                </span>
                <button
                  type="button"
                  class="popup-done-btn"
                  on:click={closeAdvancedSettings}
                >
                  {$_("krea_done", {}, "Готово")}
                </button>
              </div>
            </div>
          {/if}
        </div>
      </div>
    </div>

    <!-- Sliders and Style Presets Panel -->
    {#if showSlidersPanel}
      <div class="sliders-panel" class:video-sliders-panel={studioEngineMode === "video"} in:fade={{ duration: 120 }}>
        {#if studioEngineMode === "video"}
          <!-- Video Card 1: Quality & Turbo Steps -->
          <div class="param-card model-card">
            <div class="model-pill-control">
              <div class="model-pill-header">
                <span>{$_("krea_video_engine", {}, "Движок и качество")}</span>
                <span class="model-pill-hint">MiniMax-H3 · 🔊 Stereo</span>
              </div>
              <div class="pill-toggle-wrapper">
                <button
                  type="button"
                  class="pill-btn"
                  class:active={videoQuality === "fast"}
                  on:click={() => setVideoQuality("fast")}
                  title={$_("krea_video_fast_hint", {}, "Fast 480p (4 шага LightX2V Turbo) — быстрый черновой рендер со стереозвуком")}
                >
                  <span class="pill-icon">⚡</span>
                  <span>Fast 480p</span>
                </button>
                <button
                  type="button"
                  class="pill-btn"
                  class:active={videoQuality === "hd"}
                  on:click={() => setVideoQuality("hd")}
                  title={$_("krea_video_hd_hint", {}, "HD 768p (8 шагов LightX2V) — кинематографичная чёткость и синхронный стереозвук")}
                >
                  <span class="pill-icon">🎬</span>
                  <span>HD 768p</span>
                </button>
              </div>
            </div>
          </div>

          <!-- Video Card 2: Duration (5s / 8s / 10s / 15s @ 24fps + Continuity) -->
          <div class="param-card video-duration-card">
            <div class="model-pill-control">
              <div class="model-pill-header">
                <span>{$_("krea_video_duration", {}, "Длительность")}</span>
                <span class="model-pill-hint">
                  {#if videoDuration === 15}
                    362 к. · 3 сегм.
                  {:else if videoDuration === 10}
                    243 к. · 2 сегм.
                  {:else if videoDuration === 8}
                    192 к. · 24fps
                  {:else}
                    124 к. · 24fps
                  {/if}
                </span>
              </div>
              <div class="pill-toggle-wrapper">
                <button
                  type="button"
                  class="pill-btn"
                  class:active={videoDuration === 5}
                  on:click={() => setVideoDuration(5)}
                  title={$_("krea_video_5s_hint", {}, "5 секунд (124 кадра @ 24fps + стереозвук)")}
                >
                  <span>5 {$_("krea_sec_short", {}, "с")}</span>
                </button>
                <button
                  type="button"
                  class="pill-btn"
                  class:active={videoDuration === 8}
                  on:click={() => setVideoDuration(8)}
                  title={$_("krea_video_8s_hint", {}, "8 секунд (192 кадра @ 24fps + расширенная стереосцена)")}
                >
                  <span>8 {$_("krea_sec_short", {}, "с")}</span>
                </button>
                <button
                  type="button"
                  class="pill-btn"
                  class:active={videoDuration === 10}
                  on:click={() => setVideoDuration(10)}
                  title={$_("krea_video_10s_hint", {}, "10 секунд (243 кадра — бесшовная склейка 2 сегментов в AV-латентах)")}
                >
                  <span>10 {$_("krea_sec_short", {}, "с")}</span>
                </button>
                <button
                  type="button"
                  class="pill-btn"
                  class:active={videoDuration === 15}
                  on:click={() => setVideoDuration(15)}
                  title={$_("krea_video_15s_hint", {}, "15 секунд (362 кадра — бесшовная склейка 3 сегментов в AV-латентах с удержанием лица)")}
                >
                  <span>15 {$_("krea_sec_short", {}, "с")}</span>
                </button>
              </div>
            </div>
          </div>

          <!-- Video Card 3: Video Aspect Ratio -->
          <div class="param-card aspect-settings-card">
            <div class="card-header-row">
              <span class="select-label">{$_("krea_video_aspect", {}, "Формат видео:")}</span>
            </div>
            <div class="aspect-chips">
              <button
                type="button"
                class="aspect-chip"
                class:active={videoAspect === "768x1344"}
                on:click={() => setVideoAspect("768x1344")}
                title={$_("krea_video_aspect_9_16", {}, "9:16 Вертикальное / Reels / Shorts")}
              >
                <svg class="aspect-frame-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="4.5" y="1" width="7" height="14" rx="1.4" /></svg>
                <span>9:16</span>
              </button>
              <button
                type="button"
                class="aspect-chip"
                class:active={videoAspect === "864x1152"}
                on:click={() => setVideoAspect("864x1152")}
                title={$_("krea_video_aspect_3_4", {}, "3:4 Портрет (родной формат Studio)")}
              >
                <svg class="aspect-frame-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="3" y="1.5" width="10" height="13" rx="1.5" /></svg>
                <span>3:4</span>
              </button>
              <button
                type="button"
                class="aspect-chip"
                class:active={videoAspect === "1024x1024"}
                on:click={() => setVideoAspect("1024x1024")}
                title={$_("krea_video_aspect_1_1", {}, "1:1 Квадратное видео")}
              >
                <svg class="aspect-frame-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="2.5" y="2.5" width="11" height="11" rx="1.5" /></svg>
                <span>1:1</span>
              </button>
              <button
                type="button"
                class="aspect-chip"
                class:active={videoAspect === "1152x864"}
                on:click={() => setVideoAspect("1152x864")}
                title={$_("krea_video_aspect_4_3", {}, "4:3 Альбомное (родной формат Studio)")}
              >
                <svg class="aspect-frame-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="1.5" y="3" width="13" height="10" rx="1.5" /></svg>
                <span>4:3</span>
              </button>
              <button
                type="button"
                class="aspect-chip"
                class:active={videoAspect === "1344x768"}
                on:click={() => setVideoAspect("1344x768")}
                title={$_("krea_video_aspect_16_9", {}, "16:9 Киноширокоформатное")}
              >
                <svg class="aspect-frame-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="1" y="4.5" width="14" height="7" rx="1.4" /></svg>
                <span>16:9</span>
              </button>
            </div>
          </div>
        {:else}
        <!-- Card 1: Base Model (Mode-dependent: SDXL Express vs DiT Studio) -->
        <div class="param-card model-card">
          <div class="model-pill-control">
            <div class="model-pill-header">
              <span>{$_("krea_base_model", {}, "Базовая модель")}</span>
              <span class="model-pill-hint">
                {#if studioEngineMode === "turbo"}
                  {sliders.base_model === "turbo_anima"
                    ? "Anima Turbo v1.1 (Local)"
                    : (sliders.base_model === "turbo_zit_real"
                        ? "CyberRealistic ZIT v9 (Local)"
                        : "Z-Image Turbo BF16 (Local)")}
                {:else if studioEngineMode === "sdxl" || !canShowStudioTab}
                  {#if sliders.base_model === "sdxl_perfect"}
                    {sdxlLabel("perfect", effectiveContentMode, sdxlModelLabels)}
                  {:else if sliders.base_model === "sdxl_fantasy"}
                    {sdxlLabel("fantasy", effectiveContentMode, sdxlModelLabels)}
                  {:else if sliders.base_model === "sdxl_tooned"}
                    {sdxlLabel("tooned", effectiveContentMode, sdxlModelLabels)}
                  {:else}
                    {sdxlLabel("realistic", effectiveContentMode, sdxlModelLabels)}
                  {/if}
                {:else if isH3ImageModel(sliders.base_model)}
                  H3 Pro (Local)
                {:else if sliders.base_model === "anima"}
                  Anima V1.1
                {:else if sliders.base_model === "sick_ollie"}
                  Sick Ollie
                {:else if sliders.base_model === "semi_realism"}
                  Muse Yogi
                {:else}
                  {kreaBackendMode === "local" ? "Krea 2 Turbo" : "CyberReal Krea 2"}
                {/if}
              </span>
            </div>
            <div class="pill-toggle-wrapper">
              {#if studioEngineMode === "turbo"}
                <button
                  type="button"
                  class="pill-btn"
                  class:active={sliders.base_model === "turbo_zit" || sliders.base_model === "zit" || sliders.base_model === "z_image"}
                  on:click={() => setBaseModel("turbo_zit")}
                  title={$_("krea_turbo_zit_title", {}, "Official Z-Image Turbo (BF16) — universal 8-step local DiT & full CivitAI ZIT LoRA compatibility")}
                >
                  <span class="pill-icon">🔥</span>
                  <span>Z-Image</span>
                </button>
                <button
                  type="button"
                  class="pill-btn"
                  class:active={sliders.base_model === "turbo_zit_real"}
                  on:click={() => setBaseModel("turbo_zit_real")}
                  title={$_("krea_turbo_zit_real_title", {}, "CyberRealistic Z-Image Turbo v9.0 (FP8) — 8-step local photorealism on RTX GPU")}
                >
                  <span class="pill-icon">📸</span>
                  <span>CyberReal</span>
                </button>
                <button
                  type="button"
                  class="pill-btn"
                  class:active={sliders.base_model === "turbo_anima"}
                  on:click={() => setBaseModel("turbo_anima")}
                  title={$_("krea_turbo_anima_title", {}, "Anima Turbo v1.1 — 8-step local anime & 2D art on RTX GPU")}
                >
                  <span class="pill-icon">🌸</span>
                  <span>Anima Turbo</span>
                </button>
              {:else if studioEngineMode === "sdxl"}
                <button
                  type="button"
                  class="pill-btn"
                  class:active={sliders.base_model === "sdxl_realistic" || sliders.base_model === "sdxl"}
                  on:click={() => setBaseModel("sdxl_realistic")}
                  title={`Realistic (${sdxlLabel("realistic", effectiveContentMode, sdxlModelLabels)}): ${$_("sdxl_realistic_desc", {}, "natural photography, crisp lighting & lifelike detail")}`}
                >
                  <span class="pill-icon">📸</span>
                  <span>Realistic</span>
                </button>
                <button
                  type="button"
                  class="pill-btn"
                  class:active={sliders.base_model === "sdxl_perfect"}
                  on:click={() => setBaseModel("sdxl_perfect")}
                  title={`Perfect (${sdxlLabel("perfect", effectiveContentMode, sdxlModelLabels)}): ${$_("sdxl_perfect_desc", {}, "balanced composition, vivid looks & cinematic lighting")}`}
                >
                  <span class="pill-icon">💎</span>
                  <span>Perfect</span>
                </button>
                <button
                  type="button"
                  class="pill-btn"
                  class:active={sliders.base_model === "sdxl_fantasy"}
                  on:click={() => setBaseModel("sdxl_fantasy")}
                  title={`Fantasy (${sdxlLabel("fantasy", effectiveContentMode, sdxlModelLabels)}): ${$_("sdxl_fantasy_desc", {}, "fantasy, concept art & painterly illustration")}`}
                >
                  <span class="pill-icon">🔮</span>
                  <span>Fantasy</span>
                </button>
                <button
                  type="button"
                  class="pill-btn"
                  class:active={sliders.base_model === "sdxl_tooned"}
                  on:click={() => setBaseModel("sdxl_tooned")}
                  title={`Tooned (${sdxlLabel("tooned", effectiveContentMode, sdxlModelLabels)}): ${$_("sdxl_tooned_desc", {}, "stylized 2.5D semi-realism & illustration")}`}
                >
                  <span class="pill-icon">🎨</span>
                  <span>Tooned</span>
                </button>
              {:else}
                <button
                  type="button"
                  class="pill-btn"
                  class:active={sliders.base_model === "realism"}
                  class:locked-pill={statusLoadedOnce && !kreaAllowed}
                  on:click={() => setBaseModel("realism")}
                  title={$_("krea_realism_title", {}, "Photorealism — high-detail photorealistic visual engine")}
                >
                  <span class="pill-icon">{statusLoadedOnce && !kreaAllowed ? "🔒" : "📸"}</span>
                  <span>{$_("krea_realism", {}, "Реализм")}</span>
                </button>
                {#if canToggleWorkFun}
                  <button
                    type="button"
                    class="pill-btn"
                    class:active={sliders.base_model === "semi_realism"}
                    class:locked-pill={statusLoadedOnce && !kreaAllowed}
                    on:click={() => setBaseModel("semi_realism")}
                    title={$_("krea_semi_realism_title", {}, "Muse by Stable Yogi — 2.5D / Semi-realism, мягкий киношный свет и комиксы")}
                  >
                    <span class="pill-icon">{statusLoadedOnce && !kreaAllowed ? "🔒" : "🎨"}</span>
                    <span>{$_("krea_semi_realism", {}, "Полуреализм")}</span>
                  </button>
                  <button
                    type="button"
                    class="pill-btn"
                    class:active={sliders.base_model === "sick_ollie"}
                    class:locked-pill={statusLoadedOnce && !kreaAllowed}
                    on:click={() => setBaseModel("sick_ollie")}
                    title={$_("krea_raw_ollie_title", {}, "Sick Ollie Krea 2 — живой, дерзкий, нефильтрованный фотореализм (NVFP4)")}
                  >
                    <span class="pill-icon">{statusLoadedOnce && !kreaAllowed ? "🔒" : "🎞️"}</span>
                    <span>{$_("krea_raw_ollie", {}, "Raw")}</span>
                  </button>
                {/if}
                <button
                  type="button"
                  class="pill-btn"
                  class:active={isH3ImageModel(sliders.base_model)}
                  class:locked-pill={statusLoadedOnce && !kreaAllowed}
                  on:click={() => setBaseModel("turbo_h3")}
                  title={$_("krea_turbo_h3_title", {}, "H3 Pro — детализированная фотогенерация и перенос внешности/сцены по референсам (до 4 фото)")}
                >
                  <span class="pill-icon">{statusLoadedOnce && !kreaAllowed ? "🔒" : "💎"}</span>
                  <span>H3 Pro</span>
                </button>
              {/if}
            </div>
          </div>
        </div>

        <!-- Card 2: Art Style (Multi-select with CivitAI thumbnails & inline LoRA sliders) -->
        <div class="param-card style-card">
          <div class="dropdown-control style-dropdown-control" class:active={showStyleDropdown}>
            <span class="select-label">{$_("krea_art_style", {}, "Стиль арта:")}</span>
            <button
              type="button"
              class="dropdown-trigger-btn"
              class:has-style={(sliders.styles || []).length > 0}
              class:active={showStyleDropdown}
              on:click={(e) => {
                e.stopPropagation();
                showStyleDropdown = !showStyleDropdown;
                if (showStyleDropdown) showArchetypeDropdown = false;
              }}
            >
              <span class="trigger-label-with-thumb">
                {#if activeStyleObjs[0]?.image_url}
                  <img src={activeStyleObjs[0].image_url} alt="" class="lora-thumb-mini" loading="lazy" />
                {/if}
                <span class="trigger-label">{activeStyleLabel}</span>
              </span>
              <svg class="chevron" class:open={showStyleDropdown} viewBox="0 0 20 20" fill="currentColor" width="13" height="13">
                <path fill-rule="evenodd" d="M5.293 7.293a1 1 0 011.414 0L10 10.586l3.293-3.293a1 1 0 111.414 1.414l-4 4a1 1 0 01-1.414 0l-4-4a1 1 0 010-1.414z" clip-rule="evenodd"/>
              </svg>
            </button>

            {#if showStyleDropdown}
              <!-- svelte-ignore a11y-click-events-have-key-events -->
              <!-- svelte-ignore a11y-no-static-element-interactions -->
              <div class="dropdown-popup-menu style-popup" transition:fade={{ duration: 100 }} on:click|stopPropagation>
                <div class="popup-menu-header">
                  <span>{$_("krea_image_style", {}, "Styles & Concepts (LoRA)")}</span>
                  <div class="popup-header-actions">
                    {#if !isMobileClientApp && personalLoraEnabled}
                      <button
                        type="button"
                        class="civitai-add-inline-btn"
                        on:click={() => {
                          showArchetypeDropdown = false;
                          personalLoraDefaultTab = "train";
                          showPersonalLoraModal = true;
                        }}
                      >
                        🔒 {$_("plora_short_btn", {}, "My LoRA")}
                      </button>
                    {/if}
                    {#if canImportCivitaiLoras}
                      <button
                        type="button"
                        class="civitai-add-inline-btn"
                        on:click={() => openCivitaiLoraModal("style", "toolbar")}
                      >
                        + CivitAI
                      </button>
                    {/if}
                    {#if (sliders.styles || []).length > 0}
                      <button
                        type="button"
                        class="popup-reset-link"
                        on:click={() => { sliders.styles = []; sliders.style = "none"; sliders = { ...sliders }; saveLocalSliders(sliders); }}
                      >
                        {$_("krea_reset", {}, "Сбросить")}
                      </button>
                    {/if}
                  </div>
                </div>
                <div class="popup-options-list">
                  <button
                    type="button"
                    class="popup-option-item"
                    class:selected={(sliders.styles || []).length === 0}
                    on:click={() => { sliders.styles = []; sliders.style = "none"; sliders = { ...sliders }; saveLocalSliders(sliders); }}
                  >
                    <div class="option-check-icon radio" class:checked={(sliders.styles || []).length === 0}>
                      {#if (sliders.styles || []).length === 0}
                        <svg class="check-svg" viewBox="0 0 24 24" width="11" height="11">
                          <path fill="currentColor" d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/>
                        </svg>
                      {/if}
                    </div>
                    <div class="option-main">
                      <span class="option-label">{$_("krea_free_style", {}, "Free")}</span>
                      <span class="option-desc">{$_("krea_free_style_desc", {}, "Без LoRA (управляется текстом промпта)")}</span>
                    </div>
                  </button>

                  {#each stylePresets as sp}
                    {#if sp.id !== "none"}
                      {@const isChecked = (sliders.styles || []).includes(sp.id)}
                      <div class="popup-option-card" class:selected={isChecked}>
                        <button
                          type="button"
                          class="popup-option-row"
                          on:click={() => toggleStyle(sp.id, false)}
                        >
                          <!-- svelte-ignore a11y-click-events-have-key-events -->
                          <!-- svelte-ignore a11y-no-static-element-interactions -->
                          <div
                            class="option-check-icon checkbox"
                            class:checked={isChecked}
                            title={$_("krea_multiselect_tooltip", {}, "Мультивыбор (добавить/убрать)")}
                            on:click|stopPropagation={() => toggleStyle(sp.id, true)}
                          >
                            {#if isChecked}
                              <svg class="check-svg" viewBox="0 0 24 24" width="11" height="11">
                                <path fill="currentColor" d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/>
                              </svg>
                            {/if}
                          </div>
                          {#if sp.image_url}
                            <img src={sp.image_url} alt="" class="lora-thumb-row" loading="lazy" />
                          {/if}
                          <div class="option-main">
                            <span class="option-label">
                              {sp.label}
                              {#if sp.base_model}
                                <span class="lora-base-tag">{sp.base_model.replace(" 1.0", "")}</span>
                              {/if}
                            </span>
                            <span class="option-desc">{sp.desc}</span>
                          </div>
                          {#if sp.is_custom}
                            <!-- svelte-ignore a11y-click-events-have-key-events -->
                            <!-- svelte-ignore a11y-no-static-element-interactions -->
                            <span
                              class="custom-lora-remove-btn"
                              title={$_("krea_civitai_remove_lora", {}, "Remove from list")}
                              on:click={(ev) => removeCustomCivitaiLora(sp.id, ev)}
                            >✕</span>
                          {/if}
                        </button>
                        {#if isChecked && sp.lora}
                          <!-- svelte-ignore a11y-click-events-have-key-events -->
                          <!-- svelte-ignore a11y-no-static-element-interactions -->
                          <div class="option-inline-slider-row" on:click|stopPropagation on:mousedown|stopPropagation>
                            <input
                              type="range"
                              min="0.1"
                              max="1.0"
                              step="0.05"
                              value={sliders.style_weights?.[sp.id] ?? sp.strength ?? 0.8}
                              on:input={(e) => updateStyleWeight(sp.id, parseFloat(e.target.value))}
                              class="inline-weight-slider"
                            />
                            <span class="inline-weight-val">
                              {sliders.style_weights?.[sp.id] ?? sp.strength ?? 0.8}
                            </span>
                          </div>
                        {/if}
                      </div>
                    {/if}
                  {/each}
                </div>
                <div class="popup-menu-footer">
                  {#if canImportCivitaiLoras}
                    <button
                      type="button"
                      class="civitai-footer-btn"
                      on:click={() => openCivitaiLoraModal("style", "toolbar")}
                    >
                      {$_("krea_civitai_add_style_btn", {}, "+ Add Style / Concept from CivitAI")}
                    </button>
                  {/if}
                  <button
                    type="button"
                    class="popup-done-btn"
                    on:click={closeStyleDropdown}
                  >
                    {$_("krea_done", {}, "Готово")}
                  </button>
                </div>
              </div>
            {/if}
          </div>
        </div>

        <!-- Card 3: Archetype / Character LoRA (Multi-select with CivitAI thumbnails & inline LoRA sliders) -->
        <div class="param-card archetype-card">
          <div class="dropdown-control archetype-dropdown-control" class:active={showArchetypeDropdown}>
            <span class="select-label">{$_("krea_archetype_lora", {}, "Character:")}</span>
            <button
              type="button"
              class="dropdown-trigger-btn"
              class:has-archetype={(sliders.archetypes || []).length > 0}
              class:active={showArchetypeDropdown}
              on:click={(e) => {
                e.stopPropagation();
                showArchetypeDropdown = !showArchetypeDropdown;
                if (showArchetypeDropdown) showStyleDropdown = false;
              }}
            >
              <span class="trigger-label-with-thumb">
                {#if activeArchetypeObjs[0]?.image_url}
                  <img src={activeArchetypeObjs[0].image_url} alt="" class="lora-thumb-mini" loading="lazy" />
                {/if}
                <span class="trigger-label">{activeArchetypeLabel}</span>
              </span>
              <svg class="chevron" class:open={showArchetypeDropdown} viewBox="0 0 20 20" fill="currentColor" width="13" height="13">
                <path fill-rule="evenodd" d="M5.293 7.293a1 1 0 011.414 0L10 10.586l3.293-3.293a1 1 0 111.414 1.414l-4 4a1 1 0 01-1.414 0l-4-4a1 1 0 010-1.414z" clip-rule="evenodd"/>
              </svg>
            </button>

            {#if showArchetypeDropdown}
              <!-- svelte-ignore a11y-click-events-have-key-events -->
              <!-- svelte-ignore a11y-no-static-element-interactions -->
              <div class="dropdown-popup-menu archetype-popup" transition:fade={{ duration: 100 }} on:click|stopPropagation>
                <div class="popup-menu-header">
                  <span>{$_("krea_appearance_lora", {}, "Characters (LoRA)")}</span>
                  <div class="popup-header-actions">
                    {#if !isMobileClientApp && personalLoraEnabled}
                      <button
                        type="button"
                        class="civitai-add-inline-btn"
                        on:click={() => {
                          showArchetypeDropdown = false;
                          personalLoraDefaultTab = "train";
                          showPersonalLoraModal = true;
                        }}
                      >
                        🔒 {$_("plora_short_btn", {}, "My LoRA")}
                      </button>
                    {/if}
                    {#if canImportCivitaiLoras}
                      <button
                        type="button"
                        class="civitai-add-inline-btn"
                        on:click={() => openCivitaiLoraModal("character", "toolbar")}
                      >
                        + CivitAI
                      </button>
                    {/if}
                    {#if (sliders.archetypes || []).length > 0}
                      <button
                        type="button"
                        class="popup-reset-link"
                        on:click={() => { sliders.archetypes = []; sliders.archetype = null; sliders = { ...sliders }; saveLocalSliders(sliders); }}
                      >
                        {$_("krea_reset", {}, "Сбросить")}
                      </button>
                    {/if}
                  </div>
                </div>
                <div class="popup-options-list">
                  <button
                    type="button"
                    class="popup-option-item"
                    class:selected={(sliders.archetypes || []).length === 0}
                    on:click={() => { sliders.archetypes = []; sliders.archetype = null; sliders = { ...sliders }; saveLocalSliders(sliders); }}
                  >
                    <div class="option-check-icon radio" class:checked={(sliders.archetypes || []).length === 0}>
                      {#if (sliders.archetypes || []).length === 0}
                        <svg class="check-svg" viewBox="0 0 24 24" width="11" height="11">
                          <path fill="currentColor" d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/>
                        </svg>
                      {/if}
                    </div>
                    <div class="option-main">
                      <span class="option-label">{$_("krea_free_style", {}, "Free")}</span>
                      <span class="option-desc">{$_("krea_free_style_desc", {}, "Без LoRA (управляется текстом промпта)")}</span>
                    </div>
                  </button>
                  {#each archetypePresets as ap}
                    {@const isChecked = (sliders.archetypes || []).includes(ap.id)}
                    <div class="popup-option-card archetype-item" class:selected={isChecked}>
                      <button
                        type="button"
                        class="popup-option-row"
                        on:click={() => toggleArchetype(ap.id, false)}
                      >
                        <!-- svelte-ignore a11y-click-events-have-key-events -->
                        <!-- svelte-ignore a11y-no-static-element-interactions -->
                        <div
                          class="option-check-icon checkbox"
                          class:checked={isChecked}
                          title={$_("krea_multiselect_tooltip", {}, "Мультивыбор (добавить/убрать)")}
                          on:click|stopPropagation={() => toggleArchetype(ap.id, true)}
                        >
                          {#if isChecked}
                            <svg class="check-svg" viewBox="0 0 24 24" width="11" height="11">
                              <path fill="currentColor" d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/>
                            </svg>
                          {/if}
                        </div>
                        {#if ap.image_url}
                          <img src={ap.image_url} alt="" class="lora-thumb-row" loading="lazy" />
                        {/if}
                        <div class="option-main">
                          <span class="option-label">
                            {ap.label}
                            {#if ap.is_personal}
                              <span class="lora-base-tag">🔒 {$_("plora_only_you", {}, "Only You")}</span>
                            {:else if ap.base_model}
                              <span class="lora-base-tag">{ap.base_model.replace(" 1.0", "")}</span>
                            {/if}
                          </span>
                          <span class="option-desc">{ap.desc}</span>
                        </div>
                        {#if ap.is_custom}
                          <!-- svelte-ignore a11y-click-events-have-key-events -->
                          <!-- svelte-ignore a11y-no-static-element-interactions -->
                          <span
                            class="custom-lora-remove-btn"
                            title={$_("krea_civitai_remove_lora", {}, "Remove from list")}
                            on:click={(ev) => removeCustomCivitaiLora(ap.id, ev)}
                          >✕</span>
                        {/if}
                      </button>
                      {#if isChecked && (ap.lora || ap.is_personal)}
                        <!-- svelte-ignore a11y-click-events-have-key-events -->
                        <!-- svelte-ignore a11y-no-static-element-interactions -->
                        <div class="option-inline-slider-row" on:click|stopPropagation on:mousedown|stopPropagation>
                          <input
                            type="range"
                            min="0.1"
                            max="1.0"
                            step="0.05"
                            value={sliders.archetype_weights?.[ap.id] ?? ap.strength ?? 0.8}
                            on:input={(e) => updateArchetypeWeight(ap.id, parseFloat(e.target.value))}
                            class="inline-weight-slider"
                          />
                          <span class="inline-weight-val">
                            {sliders.archetype_weights?.[ap.id] ?? ap.strength ?? 0.8}
                          </span>
                        </div>
                      {/if}
                    </div>
                  {/each}
                </div>
                {#if (sliders.archetypes || []).length >= 2 && studioEngineMode !== "video" && studioEngineMode !== "sdxl" && studioEngineMode !== "turbo" && studioEngineMode !== "anima" && !isTurboH3}
                  <button
                    type="button"
                    class="multi-char-isolate-row"
                    class:active={sliders.isolate_characters !== false}
                    on:click={() => {
                      sliders = { ...sliders, isolate_characters: sliders.isolate_characters === false };
                      saveLocalSliders(sliders);
                    }}
                    title={$_("krea_isolate_characters_hint", {}, "Render clean base group scene first, then refine each character face individually with its own LoRA to eliminate trait bleed")}
                  >
                    <div class="option-check-icon checkbox" class:checked={sliders.isolate_characters !== false}>
                      {#if sliders.isolate_characters !== false}
                        <svg class="check-svg" viewBox="0 0 24 24" width="11" height="11">
                          <path fill="currentColor" d="M9 16.17L4.83 12l-1.42 1.41L9 19 21 7l-1.41-1.41z"/>
                        </svg>
                      {/if}
                    </div>
                    <div class="multi-char-isolate-text">
                      <span class="multi-char-isolate-label">{$_("krea_isolate_characters_label", {}, "Isolate character faces (no LoRA bleed)")}</span>
                      <span class="multi-char-isolate-sub">{$_("krea_isolate_characters_sub", {}, "Applies each LoRA per face automatically")}</span>
                    </div>
                  </button>
                {/if}
                <div class="popup-menu-footer">
                  {#if canImportCivitaiLoras}
                    <button
                      type="button"
                      class="civitai-footer-btn"
                      on:click={() => openCivitaiLoraModal("character", "toolbar")}
                    >
                      {$_("krea_civitai_add_char_btn", {}, "+ Add Character from CivitAI")}
                    </button>
                  {/if}
                  <button
                    type="button"
                    class="popup-done-btn"
                    on:click={closeArchetypeDropdown}
                  >
                    {$_("krea_done", {}, "Готово")}
                  </button>
                </div>
              </div>
            {/if}
          </div>
        </div>

        <!-- Card 4: Aspect Ratio -->
        <div class="param-card aspect-settings-card">
          <div class="card-header-row">
            <span class="select-label">{$_("krea_aspect_ratio", {}, "Формат:")}</span>
          </div>

          <div class="aspect-chips">
            <button
              type="button"
              class="aspect-chip"
              class:active={sliders.aspect === "768x1344"}
              on:click={() => setAspect("768x1344")}
              title={$_("krea_aspect_9_16", {}, "9:16 Вертикальный / Reels (768x1344)")}
            >
              <svg class="aspect-frame-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="4.5" y="1" width="7" height="14" rx="1.4" /></svg>
              <span>9:16</span>
            </button>
            <button
              type="button"
              class="aspect-chip"
              class:active={sliders.aspect === "864x1152"}
              on:click={() => setAspect("864x1152")}
              title={$_("krea_aspect_portrait", {}, "3:4 Портрет (864x1152)")}
            >
              <svg class="aspect-frame-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="3" y="1.5" width="10" height="13" rx="1.5" /></svg>
              <span>3:4</span>
            </button>
            <button
              type="button"
              class="aspect-chip"
              class:active={sliders.aspect === "1024x1024"}
              on:click={() => setAspect("1024x1024")}
              title={$_("krea_aspect_square", {}, "1:1 Квадрат (1024x1024)")}
            >
              <svg class="aspect-frame-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="2.5" y="2.5" width="11" height="11" rx="1.5" /></svg>
              <span>1:1</span>
            </button>
            <button
              type="button"
              class="aspect-chip"
              class:active={sliders.aspect === "1152x864"}
              on:click={() => setAspect("1152x864")}
              title={$_("krea_aspect_landscape", {}, "4:3 Альбомный (1152x864)")}
            >
              <svg class="aspect-frame-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="1.5" y="3" width="13" height="10" rx="1.5" /></svg>
              <span>4:3</span>
            </button>
            <button
              type="button"
              class="aspect-chip"
              class:active={sliders.aspect === "1344x768"}
              on:click={() => setAspect("1344x768")}
              title={$_("krea_aspect_16_9", {}, "16:9 Киноширокоформатный (1344x768)")}
            >
              <svg class="aspect-frame-icon" viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="1" y="4.5" width="14" height="7" rx="1.4" /></svg>
              <span>16:9</span>
            </button>
          </div>
        </div>
        {/if}
      </div>
    {/if}

    <!-- Prompts History Popup -->
    {#if showPromptsPopup}
      <!-- svelte-ignore a11y-click-events-have-key-events -->
      <!-- svelte-ignore a11y-no-noninteractive-element-interactions -->
      <div class="prompts-popup" role="dialog" tabindex="-1">
        <div class="prompts-popup-header">
          <div class="prompts-header-title">
            <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2">
              <circle cx="12" cy="12" r="10" />
              <polyline points="12 6 12 12 16 14" />
            </svg>
            <span>{$_("krea_prompt_history", {}, "История промптов")}</span>
          </div>
          <button
            type="button"
            class="prompts-popup-close"
            on:click={() => (showPromptsPopup = false)}
          >
            <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2.5">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>

        {#if recentPrompts.length > 5}
          <div class="prompts-search-wrap">
            <input
              type="text"
              class="prompts-search-input"
              placeholder={$_("krea_search_history", {}, "Поиск в истории...")}
              bind:value={promptsSearchQuery}
            />
          </div>
        {/if}

        <div class="prompts-popup-list">
          {#each filteredPrompts as p}
            <div class="prompt-item" on:click={() => selectPrompt(p)}>
              <div class="prompt-item-content">
                <div class="prompt-item-text">{p.text || p.prompt || p}</div>
                <div class="prompt-item-meta">
                  {#if p.style}
                    <span class="prompt-style-badge">{p.style}</span>
                  {/if}
                  <span class="prompt-time">{formatPromptTime(p.lastUsed || p.created || p.date)}</span>
                </div>
              </div>
              <button
                type="button"
                class="prompt-delete-btn"
                title={$_("krea_persona_delete", {}, "Удалить")}
                on:click={(e) => handleDeletePrompt(e, p)}
              >
                <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2">
                  <polyline points="3 6 5 6 21 6" />
                  <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                </svg>
              </button>
            </div>
          {:else}
            <div class="prompts-empty-state">
              <svg viewBox="0 0 24 24" width="28" height="28" fill="none" stroke="currentColor" stroke-width="1.5">
                <circle cx="12" cy="12" r="10" />
                <polyline points="12 6 12 12 16 14" />
              </svg>
              <span>{$_("krea_no_recent_prompts", {}, "Нет недавних промптов")}</span>
            </div>
          {/each}
        </div>
      </div>
    {/if}

    <!-- Active Modifiers & Prompt Preview Bar -->
    {#if selectedPersonas.length > 0 || activeStyleObjs.some(s => s.id !== "none") || activeArchetypeObjs.length > 0}
      <div class="active-modifiers-bar">
        {#each selectedPersonas as p (p.id)}
          <div class="active-pill persona-pill" in:fade={{ duration: 100 }} title={$_("krea_active_passport", {}, "Активный словесный паспорт")}>
            <span class="pill-icon">👤</span>
            <span class="pill-text">{p.name}</span>
            <button
              type="button"
              class="pill-remove-btn"
              title={$_("krea_clear_persona", { name: p.name }, `Сбросить ${p.name}`)}
              on:click|stopPropagation={() => removeSelectedPersona(p.id)}
            >✕</button>
          </div>
        {/each}

        {#each activeStyleObjs as sp (sp.id)}
          {#if sp.id !== "none"}
            <div class="active-pill style-pill" in:fade={{ duration: 100 }} title={sp.desc}>
              {#if sp.image_url}
                <img src={sp.image_url} alt="" class="pill-lora-thumb" loading="lazy" />
              {/if}
              <span class="pill-text">{sp.label} {sliders.style_weights?.[sp.id] !== undefined ? `(${sliders.style_weights[sp.id]})` : (sp.strength ? `(${sp.strength})` : "")}</span>
              <button
                type="button"
                class="pill-remove-btn"
                title={$_("krea_remove_style", { name: sp.name || sp.label }, `Убрать стиль ${sp.label}`)}
                on:click|stopPropagation={() => toggleStyle(sp.id)}
              >✕</button>
            </div>
          {/if}
        {/each}

        {#each activeArchetypeObjs as ap (ap.id)}
          <div class="active-pill archetype-pill" in:fade={{ duration: 100 }} title={ap.desc}>
            {#if ap.image_url}
              <img src={ap.image_url} alt="" class="pill-lora-thumb" loading="lazy" />
            {/if}
            <span class="pill-text">{ap.label} {sliders.archetype_weights?.[ap.id] !== undefined ? `(${sliders.archetype_weights[ap.id]})` : (ap.strength ? `(${ap.strength})` : "")}</span>
            <button
              type="button"
              class="pill-remove-btn"
              title={$_("krea_remove_archetype", { name: ap.name || ap.label }, `Сбросить типаж LoRA ${ap.label}`)}
              on:click|stopPropagation={() => toggleArchetype(ap.id)}
            >✕</button>
          </div>
        {/each}
      </div>
    {/if}

    {#if showPromptTokensPreview}
      <div class="tokens-preview-panel" transition:fly={{ y: 6, duration: 150 }}>
        <div class="tokens-preview-header">
          <span class="preview-title">⚡ {$_("krea_final_pipeline", {}, "Итоговый пайплайн:")}</span>
        </div>
        <div class="tokens-preview-body">
          {#if selectedPersonas.length > 0}
            {#each selectedPersonas as p}
              <div class="token-row">
                <span class="token-badge token-badge-persona">👤 {$_("krea_passport_badge", {}, "Паспорт")} ({p.name})</span>
                <span class="token-text">{p.prompt}</span>
              </div>
              {#if p.avatarData || p.avatar}
                <div class="token-row">
                  <span class="token-badge token-badge-ref">📸 One-Shot Face Ref ({p.name})</span>
                  <span class="token-text">{studioEngineMode === "sdxl" || !canShowStudioTab ? $_("krea_sdxl_oneshot_pipeline_desc", {}, "IP-Adapter Plus Face + ReActor FaceSwap (avatar likeness active)") : "Krea 2 Identity Edit (native dual-conditioning likeness active)"}</span>
                </div>
              {/if}
            {/each}
          {/if}
          {#if activeStyleTokens}
            <div class="token-row">
              <span class="token-badge token-badge-style">🎨 {$_("krea_style_badge", {}, "Стиль")} ({activeStyleLabel})</span>
              <span class="token-text">{activeStyleTokens}</span>
            </div>
          {/if}
          {#if activeArchetypeObjs.length > 0}
            {#each activeArchetypeObjs as ap}
              <div class="token-row">
                <span class="token-badge token-badge-archetype">🧬 LoRA ({ap.label})</span>
                <span class="token-text">{getArchetypeToken(ap.id)}</span>
              </div>
            {/each}
          {/if}
          <div class="token-row">
            <span class="token-badge token-badge-user">✍️ {$_("krea_prompt_badge", {}, "Сюжет")}</span>
            <span class="token-text">{promptText.trim() || $_("krea_prompt_empty_hint", {}, "(пусто — введите желаемое действие или локацию)")}</span>
          </div>
        </div>
      </div>
    {/if}

    {#if studioEngineMode === "video" && extendingVideoItem}
      <div class="attached-refs-bar extend-video-bar">
        <span class="refs-label">
          {videoRefMode === "swap"
            ? $_("krea_swap_video_label", {}, "🎭 Исходное видео:")
            : $_("krea_extend_video_label_dyn", { sec: videoDuration }, `🎞 Продолжение (+${videoDuration}с):`)}
        </span>
        <div class="refs-list">
          <div class="ref-chip extend-video-chip">
            <span class="ref-chip-idx">{videoRefMode === "swap" ? "🎭" : `+${videoDuration}${$_("krea_sec_short", {}, "с")}`}</span>
            {#if extendingVideoItem.preview}
              <img src={extendingVideoItem.preview} alt="" class="ref-chip-img" />
            {/if}
            <span class="ref-chip-title">{extendingVideoItem.name}</span>
            <button
              type="button"
              class="ref-chip-del"
              title={$_("krea_cancel_extend_video", {}, "Отменить продолжение видео")}
              on:click|stopPropagation={clearExtendingVideo}
            >✕</button>
          </div>
        </div>
        <div class="sdxl-ref-controls">
          <span class="sdxl-duo-hint">
            {videoRefMode === "swap"
              ? $_("krea_swap_video_hint", {}, "Прикрепите фото нового персонажа ниже — модель заменит героя в этом видео")
              : (attachedReferences.length > 0 && videoRefMode === "keyframe"
                  ? $_("krea_extend_to_frame_hint", {}, "Эпизод продолжится с сохранением музыки/звука и придёт к выбранной финальной сцене")
                  : $_("krea_extend_video_hint", {}, "Хвост видео и звука бесшовно стыкуется со следующим действием"))}
          </span>
        </div>
      </div>
    {/if}

    <!-- Attached Reference Images Bar -->
    {#if attachedReferences.length > 0 && studioEngineMode !== "sdxl"}
      <div class="attached-refs-bar">
        <span class="refs-label">
          {studioEngineMode === "video"
            ? (videoRefMode === "subject"
                ? $_("krea_video_subjects_count", { count: attachedReferences.length }, `Персонажи Ref2VA (${attachedReferences.length}/2):`)
                : $_("krea_video_keyframes_count", { count: attachedReferences.length }, `Опорные кадры (${attachedReferences.length}/2):`))
            : $_("krea_refs_count_dyn", { count: attachedReferences.length, max: maxAttachedRefs }, `Референсы (${attachedReferences.length}/${maxAttachedRefs}):`)}
        </span>
        <div class="refs-list">
          {#each attachedReferences as ref, idx}
            {@const isInpaintSceneChip = studioEngineMode === "sdxl" && sdxlRefMode === "inpaint" && idx === 0}
            {@const isTurboImg2ImgChip = studioEngineMode === "turbo" && !isTurboH3 && idx === 0}
            {@const isInactiveInpaintSecond = studioEngineMode === "sdxl" && sdxlRefMode === "inpaint" && idx === 1 && sdxlInpaintTarget !== "person"}
            {@const canTuneRef = (studioEngineMode === "sdxl" && !isInactiveInpaintSecond) || isTurboImg2ImgChip}
            <div class="ref-chip-wrap">
              <!-- svelte-ignore a11y-click-events-have-key-events -->
              <!-- svelte-ignore a11y-no-static-element-interactions -->
              <div
                class="ref-chip"
                class:interactive={canTuneRef}
                class:open={activeRefPopoverIdx === idx && canTuneRef}
                title={canTuneRef
                  ? $_("krea_ref_tune_hint", {}, "Нажмите, чтобы настроить силу сходства или перерисовки")
                  : (ref.name || $_("krea_ref_img", { idx: idx + 1 }, `Картинка ${idx + 1}`))}
                on:click|stopPropagation={() => { if (canTuneRef) toggleRefPopover(idx); }}
              >
                <span class="ref-chip-idx">
                  {studioEngineMode === "video"
                    ? (videoRefMode === "subject" || videoRefMode === "swap"
                        ? `#${idx + 1} ${$_("krea_subject_idx_short", {}, "Образ")}`
                        : (extendingVideoItem
                            ? (attachedReferences.length >= 2 && idx === 0
                                ? $_("krea_keyframe_idx_mid", {}, "#1 Предфинал")
                                : $_("krea_keyframe_idx_end", {}, "#2 Финал"))
                            : (idx === 0
                                ? $_("krea_keyframe_idx_start", {}, "#1 Старт")
                                : $_("krea_keyframe_idx_end", {}, "#2 Финал"))))
                    : (isTurboImg2ImgChip ? "img2img" : `#${idx + 1}`)}
                </span>
                <img src={ref.preview} alt={$_("krea_ref_img", { idx: idx + 1 }, `Картинка ${idx + 1}`)} class="ref-chip-img" />
                <span class="ref-chip-title">{ref.name || $_("krea_ref_img", { idx: idx + 1 }, `Картинка ${idx + 1}`)}</span>
                {#if canTuneRef}
                  <span class="ref-chip-weight">
                    {#if isTurboImg2ImgChip}
                      {(sliders.turbo_denoise ?? 0.65).toFixed(2)}
                    {:else if isInpaintSceneChip}
                      {(sliders.inpaint_denoise ?? 0.94).toFixed(2)}
                    {:else if attachedReferences.length >= 2 && sdxlRefMode === "faceswap"}
                      {(sliders.face_restore_visibility ?? 0.30) <= 0.02
                        ? $_("krea_ref_raw_short", {}, "raw")
                        : (sliders.face_restore_visibility ?? 0.30).toFixed(2)}
                    {:else}
                      {(sliders.ipadapter_weight ?? 0.65) <= 0.02
                        ? $_("krea_ref_face_only_short", {}, "лицо")
                        : (sliders.ipadapter_weight ?? 0.65).toFixed(2)}
                    {/if}
                  </span>
                {/if}
                <button
                  type="button"
                  class="ref-chip-del"
                  title={$_("krea_delete_ref", {}, "Удалить референс")}
                  on:click|stopPropagation={() => removeReference(idx)}
                >✕</button>
              </div>

              {#if activeRefPopoverIdx === idx && canTuneRef}
                <!-- svelte-ignore a11y-click-events-have-key-events -->
                <!-- svelte-ignore a11y-no-static-element-interactions -->
                <div class="ref-weight-popover" on:click|stopPropagation>
                  <div class="ref-popover-header">
                    <span class="ref-popover-title">
                      {isTurboImg2ImgChip
                        ? $_("krea_ref_popover_turbo_title", {}, "Turbo img2img")
                        : (isInpaintSceneChip
                            ? $_("krea_ref_popover_inpaint_title", {}, "Сила ретуши")
                            : $_("krea_ref_popover_face_title", {}, "Перенос образа"))}
                    </span>
                    <div class="ref-popover-actions">
                      {#if isTurboImg2ImgChip}
                        {#if Math.abs((sliders.turbo_denoise ?? 0.65) - 0.65) > 0.005}
                          <button
                            type="button"
                            class="ref-popover-reset"
                            on:click={() => { sliders = { ...sliders, turbo_denoise: 0.65 }; saveLocalSliders(sliders); }}
                          >{$_("krea_ref_reset_btn", {}, "Сброс")}</button>
                        {/if}
                      {:else if isInpaintSceneChip ? Math.abs((sliders.inpaint_denoise ?? 0.94) - 0.94) > 0.005 : (Math.abs((sliders.ipadapter_weight ?? 0.65) - 0.65) > 0.005 || Math.abs((sliders.face_restore_visibility ?? 0.30) - 0.30) > 0.005)}
                        <button
                          type="button"
                          class="ref-popover-reset"
                          on:click={() => resetRefStrengths(isInpaintSceneChip ? "inpaint" : "face")}
                        >{$_("krea_ref_reset_btn", {}, "Сброс")}</button>
                      {/if}
                      <button
                        type="button"
                        class="ref-popover-close"
                        aria-label="Close"
                        on:click={() => (activeRefPopoverIdx = null)}
                      >✕</button>
                    </div>
                  </div>

                  {#if isTurboImg2ImgChip}
                    <div class="ref-popover-row">
                      <div class="ref-popover-label-row">
                        <span class="setting-name">{$_("krea_ref_turbo_denoise_label", {}, "Сила перерисовки (Denoise)")}</span>
                        <span class="setting-val-badge">{(sliders.turbo_denoise ?? 0.65).toFixed(2)}</span>
                      </div>
                      <input
                        type="range"
                        min="0.25"
                        max="0.95"
                        step="0.05"
                        class="advanced-slider"
                        value={sliders.turbo_denoise ?? 0.65}
                        on:input={(e) => { sliders = { ...sliders, turbo_denoise: parseFloat(e.currentTarget.value) }; saveLocalSliders(sliders); }}
                      />
                      <div class="setting-subtext">
                        {$_("krea_ref_turbo_denoise_hint", {}, "0.35 — лёгкая стилизация · 0.65 — баланс композиции и промпта · 0.85 — сильная перерисовка")}
                      </div>
                    </div>
                  {:else if isInpaintSceneChip}
                    <div class="ref-popover-row">
                      <div class="ref-popover-label-row">
                        <span class="setting-name">{$_("krea_ref_inpaint_denoise_label", {}, "Сила перерисовки")}</span>
                        <span class="setting-val-badge">{(sliders.inpaint_denoise ?? 0.94).toFixed(2)}</span>
                      </div>
                      <input
                        type="range"
                        min="0.50"
                        max="0.98"
                        step="0.02"
                        class="advanced-slider"
                        value={sliders.inpaint_denoise ?? 0.94}
                        on:input={(e) => { sliders = { ...sliders, inpaint_denoise: parseFloat(e.currentTarget.value) }; }}
                      />
                      <div class="setting-subtext">
                        {$_("krea_ref_inpaint_denoise_hint", {}, "0.55 — деликатная правка ткани и света · 0.94 — полная замена одежды или фона")}
                      </div>
                    </div>
                  {:else}
                    {#if !(attachedReferences.length >= 2 && sdxlRefMode === "faceswap")}
                      <div class="ref-popover-row">
                        <div class="ref-popover-label-row">
                          <span class="setting-name">{$_("krea_ref_ipa_weight_label", {}, "Образ и причёска")}</span>
                          <span class="setting-val-badge">
                            {(sliders.ipadapter_weight ?? 0.65) <= 0.02
                              ? $_("krea_ref_face_only_badge", {}, "Только лицо")
                              : (sliders.ipadapter_weight ?? 0.65).toFixed(2)}
                          </span>
                        </div>
                        <input
                          type="range"
                          min="0"
                          max="0.95"
                          step="0.05"
                          class="advanced-slider"
                          value={sliders.ipadapter_weight ?? 0.65}
                          on:input={(e) => { sliders = { ...sliders, ipadapter_weight: parseFloat(e.currentTarget.value) }; }}
                        />
                        <div class="setting-subtext">
                          {$_("krea_ref_ipa_weight_hint", {}, "0 — свободная смена волос по промпту · 0.65 — баланс · 0.90 — макс. сходство с фото")}
                        </div>
                      </div>
                    {/if}

                    <div class="ref-popover-row">
                      <div class="ref-popover-label-row">
                        <span class="setting-name">{$_("krea_ref_restore_label", {}, "Сглаживание кожи")}</span>
                        <span class="setting-val-badge">
                          {(sliders.face_restore_visibility ?? 0.30) <= 0.02
                            ? $_("krea_ref_off_badge", {}, "Выкл")
                            : (sliders.face_restore_visibility ?? 0.30).toFixed(2)}
                        </span>
                      </div>
                      <input
                        type="range"
                        min="0"
                        max="0.85"
                        step="0.05"
                        class="advanced-slider"
                        value={sliders.face_restore_visibility ?? 0.30}
                        on:input={(e) => { sliders = { ...sliders, face_restore_visibility: parseFloat(e.currentTarget.value) }; }}
                      />
                      <div class="setting-subtext">
                        {$_("krea_ref_restore_hint", {}, "Ниже (0.15–0.30) — точнее живые черты · Выше — бьюти-фильтр для размытых исходников")}
                      </div>
                    </div>
                  {/if}
                </div>
              {/if}
            </div>
            {#if idx === 0 && attachedReferences.length >= 2}
              <button
                type="button"
                class="swap-refs-btn"
                title={studioEngineMode === "video"
                  ? $_("krea_swap_keyframes_hint", {}, "Поменять местами #1 Старт ↔ #2 Финал")
                  : $_("krea_swap_refs_hint", {}, "Поменять местами референсы #1 ↔ #2")}
                on:click={swapReferences}
              >⇄</button>
            {/if}
          {/each}
          {#if attachedReferences.length < maxAttachedRefs}
            <button
              type="button"
              class="add-ref-mini-btn"
              title={studioEngineMode === "video"
                ? (videoRefMode === "subject"
                    ? $_("krea_add_subject_ref_hint", {}, "Добавить фото персонажа (<Picture 1..3>) для сохранения внешности или ввода в сцену")
                    : $_("krea_add_end_keyframe", {}, "Загрузить файл или кликните 🎬 на второй карточке в галерее"))
                : $_("krea_add_more_refs", {}, "Добавить ещё референс")}
              on:click={() => refFileInputEl?.click()}
            >
              {studioEngineMode === "video"
                ? (videoRefMode === "subject"
                    ? $_("krea_add_subject_ref_btn", {}, "+ Персонаж")
                    : $_("krea_add_end_frame_btn", {}, "+ Финальный кадр"))
                : $_("krea_add_ref_btn", {}, "+ Ещё картинка")}
            </button>
          {/if}
        </div>
        {#if isTurboH3}
          <div class="sdxl-ref-controls">
            <span class="sdxl-duo-hint">
              {attachedReferences.length === 1
                ? $_("krea_turbo_h3_ref_hint_1", {}, "Перенос внешности и образа по фото #1 — просто опишите нужную сцену")
                : $_("krea_turbo_h3_ref_hint_multi", {}, "Можно указывать #1, #2… прямо в промпте (например: внешность с #1, одежда и фон с #2)")}
            </span>
          </div>
        {/if}
        {#if studioEngineMode !== "video" && studioEngineMode !== "sdxl" && studioEngineMode !== "turbo" && studioEngineMode !== "anima" && !isTurboH3}
          {@const _rawPoseMode = sliders.ref_pose_mode || ((sliders.ref_boost ?? 4.0) < 2.5 ? "beside" : "aligned")}
          {@const _refPoseMode = (attachedReferences.length > 1 && _rawPoseMode === "swap_face") ? "aligned" : _rawPoseMode}
          {@const _refBoostVal = typeof sliders.ref_boost === "number" ? sliders.ref_boost : 4.0}
          {@const _swapDenoiseVal = typeof sliders.swap_face_denoise === "number" ? sliders.swap_face_denoise : 0.78}
          <div class="sdxl-ref-controls">
            <div class="sdxl-ref-mode-group" role="tablist" aria-label="Reference pose mode">
              <button
                type="button"
                role="tab"
                aria-selected={_refPoseMode === "aligned"}
                class="sdxl-mode-pill"
                class:active={_refPoseMode === "aligned"}
                title={$_("krea_ref_boost_strict_hint", {}, "Exact pose (aligned): preserve pose, framing and composition while editing details")}
                on:click={() => { sliders = { ...sliders, ref_pose_mode: "aligned", ref_boost: 4.0 }; }}
              >
                🔒 {$_("krea_ref_boost_strict_short", {}, "Exact pose")}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={_refPoseMode === "beside"}
                class="sdxl-mode-pill"
                class:active={_refPoseMode === "beside"}
                title={$_("krea_ref_boost_repose_hint", {}, "New pose (beside): unpin pose and outfit from the canvas so the person can be freely restaged while keeping likeness")}
                on:click={() => { sliders = { ...sliders, ref_pose_mode: "beside", ref_boost: 2.0 }; }}
              >
                🎭 {$_("krea_ref_boost_repose_short", {}, "New pose")}
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={_refPoseMode === "next_shot"}
                class="sdxl-mode-pill"
                class:active={_refPoseMode === "next_shot"}
                title={$_("krea_ref_next_shot_hint", {}, "Next shot (scene continuation): keep room, lighting & existing actors from #1 while unlocking framing to pull back, restage, or bring a new character (#2) into the scene")}
                on:click={() => { sliders = { ...sliders, ref_pose_mode: "next_shot", ref_boost: attachedReferences.length > 1 ? 1.8 : 0.65 }; }}
              >
                🎬 {$_("krea_ref_next_shot_short", {}, "Next shot")}
              </button>
              {#if attachedReferences.length === 1}
                <button
                  type="button"
                  role="tab"
                  aria-selected={_refPoseMode === "swap_face"}
                  class="sdxl-mode-pill"
                  class:active={_refPoseMode === "swap_face"}
                  title={$_("krea_ref_swap_face_hint", {}, "Swap face (LoRA inpaint): preserve 100% of the reference photo (pose, outfit, background) and replace only the face & hair with your selected Character LoRA")}
                  on:click={() => { sliders = { ...sliders, ref_pose_mode: "swap_face", swap_face_denoise: _swapDenoiseVal }; }}
                >
                  👤 {$_("krea_ref_swap_face_short", {}, "Swap face")}
                </button>
              {/if}
            </div>
            {#if _refPoseMode === "swap_face" && attachedReferences.length === 1}
              <label
                class="krea-ref-boost-slider"
                title={$_("krea_ref_swap_strength_hint", {}, "Face swap strength (denoise: 0.65 = keep more original expression/hair, 0.78 = balanced, 0.90 = strong LoRA likeness)")}
              >
                <span class="krea-ref-boost-label">{$_("krea_ref_swap_strength_label", {}, "Strength")}</span>
                <input
                  type="range"
                  min="0.50"
                  max="0.95"
                  step="0.02"
                  value={_swapDenoiseVal}
                  on:input={(e) => {
                    const v = parseFloat(e.currentTarget.value);
                    if (!Number.isNaN(v)) {
                      sliders = { ...sliders, swap_face_denoise: Math.round(v * 100) / 100, ref_pose_mode: "swap_face" };
                    }
                  }}
                />
                <span class="krea-ref-boost-val">{Math.round(_swapDenoiseVal * 100)}%</span>
              </label>
            {:else}
              <label
                class="krea-ref-boost-slider"
                title={$_("krea_ref_boost_slider_hint", {}, "Reference similarity strength (ref_boost: 0.5 = loose, 2.0 = balanced, 4.0 = strong likeness)")}
              >
                <span class="krea-ref-boost-label">{$_("krea_ref_boost_label", {}, "Boost")}</span>
                <input
                  type="range"
                  min="0.2"
                  max="6.0"
                  step="0.05"
                  value={_refBoostVal}
                  on:input={(e) => {
                    const v = parseFloat(e.currentTarget.value);
                    if (!Number.isNaN(v)) {
                      sliders = { ...sliders, ref_boost: Math.round(v * 100) / 100, ref_pose_mode: _refPoseMode };
                    }
                  }}
                />
                <span class="krea-ref-boost-val">{_refBoostVal.toFixed(2).replace(/0$/, "")}</span>
              </label>
            {/if}
            {#if _refPoseMode === "next_shot"}
              <span class="sdxl-duo-hint">
                {attachedReferences.length > 1
                  ? $_("krea_ref_next_shot_badge_2", {}, "🎬 #1 Сцена/прошлый кадр + #2 Входящий персонаж")
                  : $_("krea_ref_next_shot_badge_1", {}, "🎬 Сохраняет комнату и героев #1, открывая смену ракурса и ввод 3-го персонажа")}
              </span>
            {/if}
          </div>
        {/if}
        {#if studioEngineMode === "video"}
          <div class="sdxl-ref-controls">
            <div class="sdxl-ref-mode-group" role="tablist" aria-label="Video reference mode">
              <button
                type="button"
                role="tab"
                aria-selected={videoRefMode === "keyframe"}
                class="sdxl-mode-pill"
                class:active={videoRefMode === "keyframe"}
                title={extendingVideoItem
                  ? $_("krea_video_mode_end_frame_hint", {}, "FL2VA: фото #1 становится точным финальным кадром продолжения (используйте готовый кадр сцены, а не портрет)")
                  : $_("krea_video_mode_keyframe_hint", {}, "FL2VA: #1 становится точным стартовым кадром видео (и #2 — финальным кадром перехода)")}
                on:click={() => setVideoRefMode("keyframe")}
              >
                <span>🎬 {extendingVideoItem ? $_("krea_video_mode_end_frame", {}, "Финал") : $_("krea_video_mode_keyframe", {}, "Кадр")}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={videoRefMode === "subject"}
                class="sdxl-mode-pill"
                class:active={videoRefMode === "subject"}
                title={$_("krea_video_mode_subject_hint", {}, "Ref2VA: переносит точное лицо и внешность персонажа в любую новую позу, ракурс и сцену")}
                on:click={() => setVideoRefMode("subject")}
              >
                <span>👤 {$_("krea_video_mode_subject", {}, "Персонаж")}</span>
              </button>
              {#if extendingVideoItem}
                <button
                  type="button"
                  role="tab"
                  aria-selected={videoRefMode === "swap"}
                  class="sdxl-mode-pill"
                  class:active={videoRefMode === "swap"}
                  title={$_("krea_video_mode_swap_hint", {}, "Заменить персонажа в выбранном видео на образ с фото #1")}
                  on:click={() => setVideoRefMode("swap")}
                >
                  <span>🎭 {$_("krea_video_mode_swap", {}, "Замена")}</span>
                </button>
              {/if}
            </div>
            <span class="sdxl-duo-hint">
              {videoRefMode === "swap"
                ? $_("krea_video_swap_badge", {}, "🎭 Замена персонажа в видео на #1")
                : (videoRefMode === "subject"
                    ? (extendingVideoItem
                        ? $_("krea_video_ext_subject_badge", {}, "🎞 Продолжение хвоста видео + ввод персонажа (<Picture 1>)")
                        : $_("krea_video_ref2va_badge", {}, "👤 Свободная сцена с сохранением лица (<Picture 1>)"))
                    : (extendingVideoItem
                        ? (attachedReferences.length >= 2
                            ? $_("krea_video_ext_mid_end_badge", {}, "🎞 Продолжение → #1 Предфинал → #2 Финал (со звуком)")
                            : $_("krea_video_ext_end_badge", {}, "🎞 Продолжение → финал на #1 (со звуком и музыкой)"))
                        : (attachedReferences.length >= 2
                            ? $_("krea_video_fl2va_badge", {}, "🎬 #1 Старт (<Picture 1>) → #2 Финал (<Picture 2>)")
                            : $_("krea_video_i2va_badge_pick2", {}, "🎬 #1 Старт · кликните 🎬 на 2-й карточке для #2 Финал"))))}
            </span>
          </div>
        {:else if studioEngineMode === "sdxl"}
          <div class="sdxl-ref-controls">
            <div class="sdxl-ref-mode-group" role="tablist" aria-label={$_("krea_sdxl_ref_mode_aria", {}, "Reference mode")}>
              <button
                type="button"
                role="tab"
                aria-selected={sdxlRefMode === "faceswap"}
                class="sdxl-mode-pill"
                class:active={sdxlRefMode === "faceswap"}
                title={$_("krea_sdxl_mode_face_hint", {}, "Transfer face from reference into a brand-new scene (ReActor HyperSwap 256)")}
                on:click={() => (sdxlRefMode = "faceswap")}
              >
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <circle cx="12" cy="8" r="4" />
                  <path d="M5 20a7 7 0 0 1 14 0" />
                </svg>
                <span>{$_("krea_sdxl_mode_face", {}, "Face")}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={sdxlRefMode === "inpaint"}
                class="sdxl-mode-pill"
                class:active={sdxlRefMode === "inpaint"}
                title={$_("krea_sdxl_mode_inpaint_hint", {}, "Auto-Inpaint: replace outfit, background, or person on photo #1 while preserving unmasked pixels")}
                on:click={() => (sdxlRefMode = "inpaint")}
              >
                <svg viewBox="0 0 24 24" width="13" height="13" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M15 4V2" /><path d="M15 16v-2" /><path d="M8 9h2" /><path d="M20 9h2" />
                  <path d="M17.8 11.8 19 13" /><path d="M15 9h.01" /><path d="M17.8 6.2 19 5" />
                  <path d="m3 21 9-9" /><path d="M12.2 6.2 11 5" />
                </svg>
                <span>{$_("krea_sdxl_mode_inpaint", {}, "Retouch")}</span>
              </button>
            </div>
            {#if sdxlRefMode === "inpaint"}
              <div class="sdxl-face-target-group" role="group" aria-label={$_("krea_sdxl_inpaint_target_aria", {}, "Retouch target")}>
                <button
                  type="button"
                  class="sdxl-target-pill"
                  class:active={sdxlInpaintTarget === "outfit"}
                  title={$_("krea_sdxl_inpaint_outfit_hint", {}, "Replace clothing on photo #1 — face, hair, hands, and background stay untouched")}
                  on:click={() => (sdxlInpaintTarget = "outfit")}
                >{$_("krea_sdxl_inpaint_outfit", {}, "Outfit")}</button>
                <button
                  type="button"
                  class="sdxl-target-pill"
                  class:active={sdxlInpaintTarget === "background"}
                  title={$_("krea_sdxl_inpaint_bg_hint", {}, "Replace background & environment around the person on photo #1")}
                  on:click={() => (sdxlInpaintTarget = "background")}
                >{$_("krea_sdxl_inpaint_bg", {}, "Background")}</button>
                <button
                  type="button"
                  class="sdxl-target-pill"
                  class:active={sdxlInpaintTarget === "person"}
                  title={$_("krea_sdxl_inpaint_person_hint", {}, "Replace the foreground person on photo #1 while keeping the background (photo #2 swaps face)")}
                  on:click={() => (sdxlInpaintTarget = "person")}
                >{$_("krea_sdxl_inpaint_person", {}, "Person")}</button>
              </div>
              {#if sdxlInpaintTarget === "person" && attachedReferences.length >= 2}
                <span class="sdxl-duo-hint" title={$_("krea_sdxl_inpaint_duo_hint_title", {}, "Photo #1 provides the scene & background, photo #2 transfers the face")}>
                  {$_("krea_sdxl_inpaint_duo_hint", {}, "#1 scene · #2 face")}
                </span>
              {/if}
            {:else if attachedReferences.length === 1}
              <div class="sdxl-face-target-group" role="group" aria-label={$_("krea_sdxl_face_target_aria", {}, "Target face in frame")}>
                <button
                  type="button"
                  class="sdxl-target-pill"
                  class:active={sdxlFaceTarget === "auto"}
                  title={$_("krea_sdxl_face_auto_hint", {}, "Primary (largest) face in frame")}
                  on:click={() => (sdxlFaceTarget = "auto")}
                >{$_("krea_sdxl_face_auto", {}, "Auto")}</button>
                <button
                  type="button"
                  class="sdxl-target-pill"
                  class:active={sdxlFaceTarget === "left"}
                  title={$_("krea_sdxl_face_left_hint", {}, "Left person (handy for duo scenes with a character)")}
                  on:click={() => (sdxlFaceTarget = "left")}
                >{$_("krea_sdxl_face_left", {}, "Left")}</button>
                <button
                  type="button"
                  class="sdxl-target-pill"
                  class:active={sdxlFaceTarget === "right"}
                  title={$_("krea_sdxl_face_right_hint", {}, "Right person (handy for duo scenes with a character)")}
                  on:click={() => (sdxlFaceTarget = "right")}
                >{$_("krea_sdxl_face_right", {}, "Right")}</button>
                <button
                  type="button"
                  class="sdxl-target-pill"
                  class:active={sdxlFaceTarget === "second"}
                  title={$_("krea_sdxl_face_second_hint", {}, "Second largest face in frame")}
                  on:click={() => (sdxlFaceTarget = "second")}
                >{$_("krea_sdxl_face_second", {}, "2nd")}</button>
              </div>
            {:else if attachedReferences.length >= 2}
              <span class="sdxl-duo-hint" title={$_("krea_sdxl_duo_hint_title", {}, "In a duo scene #1 maps to the person on the left and #2 to the person on the right")}>
                {$_("krea_sdxl_duo_hint", {}, "#1 → left · #2 → right")}
              </span>
            {/if}
          </div>
        {/if}
      </div>
    {/if}

    <!-- Prompt Textarea and Actions -->
    <div class="composer-input-row" class:disabled={mediaGenDisabled}>
      <textarea
        bind:this={textareaEl}
        bind:value={promptText}
        placeholder={studioEngineMode === "video"
          ? (extendingVideoItem
              ? $_("krea_video_extend_placeholder", {}, "Опишите следующее действие (+5 сек) — или сразу нажмите Продлить для естественного продолжения...")
              : (attachedReferences.length > 0
                  ? (videoRefMode === "subject"
                      ? $_("krea_video_ref2va_placeholder", {}, "Опишите любую новую сцену, ракурс, диалог (<d>[Russian] ...</d>) и стереозвук для персонажа...")
                      : $_("krea_video_i2v_placeholder", {}, "Опишите движение <Picture 1>, камеру и стереозвук (Audio: ...) — или сразу нажмите Снять видео..."))
                  : $_("krea_video_t2v_placeholder", {}, "Опишите видеосцену, движение камеры и звук (Audio: ...) — или попросите Режиссёра 🎬...")))
          : (studioEngineMode === "sdxl" && attachedReferences.length > 0 && sdxlRefMode === "inpaint"
              ? (sdxlInpaintTarget === "background"
                ? $_("krea_sdxl_inpaint_bg_placeholder", {}, "Describe the new background & lighting (person and outfit stay intact)...")
                : (sdxlInpaintTarget === "person"
                  ? $_("krea_sdxl_inpaint_person_placeholder", {}, "Describe the new character in this scene...")
                  : $_("krea_sdxl_inpaint_outfit_placeholder", {}, "Describe the new outfit / look (face, hands & background stay intact)...")))
              : $_("krea_prompt_placeholder", {}, "Describe the image..."))}
        rows="1"
        class="prompt-textarea"
        disabled={mediaGenDisabled}
        on:input={resizeTextarea}
        on:paste={handleComposerPaste}
        on:keydown={(e) => {
          if (e.key === "Enter" && !e.shiftKey) {
            e.preventDefault();
            if (!mediaGenDisabled) runGeneration();
          }
        }}
      ></textarea>

      <div class="composer-bottom-bar">
        <div class="composer-controls-left">
          <!-- Active Personas Group -->
          {#if selectedPersonas.length > 0}
            <div class="active-personas-wrap">
              {#each selectedPersonas as p (p.id)}
                <div class="active-persona-pill" in:fade={{ duration: 100 }}>
                  <span class="pill-avatar-icon">👤</span>
                  <span class="pill-name">{p.name}</span>
                  <button class="pill-clear-btn" title={$_("krea_clear_persona", { name: p.name }, `Сбросить ${p.name}`)} on:click={() => removeSelectedPersona(p.id)}>
                    ✕
                  </button>
                </div>
              {/each}
              <button class="add-more-personas-btn" title={$_("krea_add_more_personas", {}, "Добавить еще персону")} on:click={() => (activeTab = "personas")}>
                <span class="pill-label-desktop">{$_("krea_add_more", {}, "+ Еще")}</span>
                <span class="pill-label-mobile">+👤</span>
              </button>
            </div>
          {:else}
            <button class="pick-persona-btn" title={$_("krea_pick_persona", {}, "+ Выбрать персону")} on:click={() => (activeTab = "personas")}>
              <span class="pill-label-desktop">{$_("krea_pick_persona", {}, "+ Выбрать персону")}</span>
              <span class="pill-label-mobile">+👤</span>
            </button>
          {/if}

          {#if items.length > 0 && studioEngineMode !== "video"}
            <button
              type="button"
              class="pick-persona-btn"
              class:active={showShotBuilderDrawer}
              title={$_("krea_sb_title", {}, "Shot Builder")}
              on:click={() => (showShotBuilderDrawer = !showShotBuilderDrawer)}
            >
              <span class="pill-label-desktop">🎬 {$_("krea_sb_title", {}, "Shot Builder")}</span>
              <span class="pill-label-mobile">🎬</span>
            </button>
          {/if}

          <!-- Hidden file input for references -->
          <input
            type="file"
            bind:this={refFileInputEl}
            accept="image/png,image/jpeg,image/webp"
            on:change={handleRefFileSelected}
            style="display: none;"
          />

          <!-- Add Reference Photo Pill (hidden in SDXL Express where local reference nodes are disabled) -->
          {#if studioEngineMode !== "sdxl"}
            <button
              type="button"
              class="add-photo-pill"
              class:active={attachedReferences.length > 0}
              disabled={attachedReferences.length >= maxAttachedRefs || isUploadingRef}
              title={attachedReferences.length >= maxAttachedRefs
                ? $_("krea_attach_ref_max_dyn", { max: maxAttachedRefs }, `Прикреплено ${maxAttachedRefs} из ${maxAttachedRefs} (максимум)`)
                : $_("krea_attach_ref_title_dyn", { max: maxAttachedRefs }, `Добавить картинку-референс (до ${maxAttachedRefs} шт.)`)}
              on:click={() => refFileInputEl?.click()}
            >
              <span class="pill-label-desktop">
                {#if isUploadingRef}
                  {$_("krea_uploading_ref", {}, "⏳ Загрузка...")}
                {:else if attachedReferences.length >= maxAttachedRefs}
                  {$_("krea_add_photo_max_dyn", { count: attachedReferences.length, max: maxAttachedRefs }, `📷 Фото (${attachedReferences.length}/${maxAttachedRefs})`)}
                {:else if attachedReferences.length > 0}
                  {$_("krea_add_photo_n_dyn", { count: attachedReferences.length, max: maxAttachedRefs }, `+ Добавить фото (${attachedReferences.length}/${maxAttachedRefs})`)}
                {:else}
                  {$_("krea_add_photo_pill", {}, "+ Добавить фото")}
                {/if}
              </span>
              <span class="pill-label-mobile">
                {#if isUploadingRef}
                  ⏳
                {:else if attachedReferences.length > 0}
                  📷{attachedReferences.length}
                {:else}
                  +📷
                {/if}
              </span>
            </button>
          {/if}
        </div>

        <div class="composer-actions">
          <button
            type="button"
            class="generate-submit-btn"
            class:busy={isGenerating}
            disabled={mediaGenDisabled || isGenerating || (!promptText.trim() && selectedPersonas.length === 0 && !(studioEngineMode === "video" && (attachedReferences.length > 0 || extendingVideoItem)) && !(attachedReferences.length === 1 && sliders.ref_pose_mode === "swap_face" && Array.isArray(sliders.archetypes) && sliders.archetypes.filter(Boolean).length > 0))}
            title={mediaGenDisabled
              ? $_("strata_media_gen_disabled", {}, "Image & video generation is paused while Strata MoE is active on the GPU. Browsing your gallery remains available.")
              : (studioEngineMode === "video"
                  ? (extendingVideoItem
                      ? (videoRefMode === "swap"
                          ? $_("krea_swap_submit_btn", {}, "Заменить персонажа")
                          : $_("krea_extend_submit_btn_dyn", { sec: videoDuration }, `Продлить +${videoDuration}с`))
                      : $_("krea_generate_video_btn", {}, "Снять видео"))
                  : $_("krea_generate_btn", {}, "Сгенерировать"))}
            aria-label={studioEngineMode === "video"
              ? (extendingVideoItem
                  ? (videoRefMode === "swap"
                      ? $_("krea_swap_submit_btn", {}, "Заменить персонажа")
                      : $_("krea_extend_submit_btn_dyn", { sec: videoDuration }, `Продлить +${videoDuration}с`))
                  : $_("krea_generate_video_btn", {}, "Снять видео"))
              : $_("krea_generate_btn", {}, "Сгенерировать")}
            on:click={() => runGeneration()}
          >
            <svg class="imagine-gen-svg" viewBox="0 0 44 44" width="32" height="32" fill="none" aria-hidden="true">
              <defs>
                <linearGradient id="studioGenRingGrad" x1="4" y1="6" x2="40" y2="38" gradientUnits="userSpaceOnUse">
                  <stop offset="0%" stop-color="#C084FC" />
                  <stop offset="100%" stop-color="#EC4899" />
                </linearGradient>
                <linearGradient id="studioGenSparkDark" x1="0" y1="-13" x2="0" y2="13" gradientUnits="userSpaceOnUse">
                  <stop offset="0%" stop-color="#FFFFFF" />
                  <stop offset="100%" stop-color="#FBCFE8" />
                </linearGradient>
                <linearGradient id="studioGenSparkLight" x1="0" y1="-13" x2="0" y2="13" gradientUnits="userSpaceOnUse">
                  <stop offset="0%" stop-color="#8B5CF6" />
                  <stop offset="100%" stop-color="#DB2777" />
                </linearGradient>
                <!-- 5 seamless clockwise fading comet-tail segments behind the orbiting star at -38 deg -->
                <linearGradient id="studioComet0" x1="12.16" y1="12.59" x2="-3.64" y2="17.12" gradientUnits="userSpaceOnUse">
                  <stop offset="0%" stop-color="#A855F7" stop-opacity="0" />
                  <stop offset="100%" stop-color="#C084FC" stop-opacity="0.08" />
                </linearGradient>
                <linearGradient id="studioComet1" x1="-3.64" y1="17.12" x2="-16.23" y2="6.56" gradientUnits="userSpaceOnUse">
                  <stop offset="0%" stop-color="#C084FC" stop-opacity="0.08" />
                  <stop offset="100%" stop-color="#C084FC" stop-opacity="0.24" />
                </linearGradient>
                <linearGradient id="studioComet2" x1="-16.23" y1="6.56" x2="-14.51" y2="-9.79" gradientUnits="userSpaceOnUse">
                  <stop offset="0%" stop-color="#C084FC" stop-opacity="0.24" />
                  <stop offset="100%" stop-color="#D946EF" stop-opacity="0.48" />
                </linearGradient>
                <linearGradient id="studioComet3" x1="-14.51" y1="-9.79" x2="-0.61" y2="-17.49" gradientUnits="userSpaceOnUse">
                  <stop offset="0%" stop-color="#D946EF" stop-opacity="0.48" />
                  <stop offset="100%" stop-color="#EC4899" stop-opacity="0.76" />
                </linearGradient>
                <linearGradient id="studioComet4" x1="-0.61" y1="-17.49" x2="12.59" y2="-12.16" gradientUnits="userSpaceOnUse">
                  <stop offset="0%" stop-color="#EC4899" stop-opacity="0.76" />
                  <stop offset="72%" stop-color="#F472B6" stop-opacity="0.94" />
                  <stop offset="100%" stop-color="#FDE047" stop-opacity="1" />
                </linearGradient>
              </defs>
              <g transform="translate(22, 22)">
                <!-- Canonical open brand ring (idle state) -->
                <circle
                  class="imagine-ring-idle"
                  cx="0"
                  cy="0"
                  r="17.5"
                  stroke="url(#studioGenRingGrad)"
                  stroke-width="2.9"
                  stroke-dasharray="90 20"
                  stroke-linecap="round"
                  transform="rotate(-38)"
                />
                <!-- Central 4-point brand star -->
                <path
                  class="imagine-star-main"
                  d="M0 -12.5 C1.3 -4.2 4.2 -1.3 12.5 0 C4.2 1.3 1.3 4.2 0 12.5 C-1.3 4.2 -4.2 1.3 -12.5 0 C-4.2 -1.3 -1.3 -4.2 0 -12.5 Z"
                />
                <!-- Orbiting golden star + fading comet trail (spins smoothly during generation) -->
                <g class="imagine-orbit-spin">
                  <g class="imagine-comet-tail" stroke-linecap="round">
                    <path d="M 12.16 12.59 A 17.5 17.5 0 0 1 -3.64 17.12" stroke="url(#studioComet0)" stroke-width="1.5" />
                    <path d="M -3.64 17.12 A 17.5 17.5 0 0 1 -16.23 6.56" stroke="url(#studioComet1)" stroke-width="1.9" />
                    <path d="M -16.23 6.56 A 17.5 17.5 0 0 1 -14.51 -9.79" stroke="url(#studioComet2)" stroke-width="2.3" />
                    <path d="M -14.51 -9.79 A 17.5 17.5 0 0 1 -0.61 -17.49" stroke="url(#studioComet3)" stroke-width="2.7" />
                    <path d="M -0.61 -17.49 A 17.5 17.5 0 0 1 12.59 -12.16" stroke="url(#studioComet4)" stroke-width="3.0" />
                  </g>
                  <path
                    class="imagine-star-accent"
                    d="M 13.79 -14.87 C 14.32 -12.15 15.20 -11.27 17.89 -10.77 C 15.20 -10.27 14.32 -9.39 13.79 -6.67 C 13.26 -9.39 12.38 -10.27 9.69 -10.77 C 12.38 -11.27 13.26 -12.15 13.79 -14.87 Z"
                  />
                </g>
              </g>
            </svg>
          </button>
        </div>
      </div>
    </div>
  </footer>
  {/if}
  </div>

  {#if !isMobileClientApp && showStudioBannerModal && studioBanner?.modal}
    <!-- svelte-ignore a11y_click_events_have_key_events -->
    <!-- svelte-ignore a11y_no_static_element_interactions -->
    <div class="gpu-unlock-backdrop" transition:fade={{ duration: 140 }} on:click={() => (showStudioBannerModal = false)}>
      <div
        class="gpu-unlock-modal"
        class:single-col={(studioBanner.modal.cards || []).length <= 1}
        role="dialog"
        aria-modal="true"
        aria-labelledby="gpu-unlock-title"
        on:click|stopPropagation
      >
        <div class="gpu-unlock-head">
          <div>
            <h3 id="gpu-unlock-title">{studioBanner.modal.title}</h3>
            {#if studioBanner.modal.subtitle}
              <p class="gpu-unlock-sub">{studioBanner.modal.subtitle}</p>
            {/if}
          </div>
          <button type="button" class="studio-notice-close" aria-label={$_("close", {}, "Close")} on:click={() => (showStudioBannerModal = false)}>✕</button>
        </div>

        <div class="gpu-unlock-grid">
          {#each (studioBanner.modal.cards || []) as card}
            <div class="gpu-unlock-card" class:featured={Boolean(card.featured)}>
              <div class="gpu-unlock-card-top">
                {#if card.badge}
                  <span class="gpu-unlock-tag" class:subtle={!card.featured}>{card.badge}</span>
                {/if}
                {#if card.title}<h4>{card.title}</h4>{/if}
                {#if card.desc}<p>{card.desc}</p>{/if}
              </div>
              {#if card.callout}
                <div class="gpu-unlock-autopause">{card.callout}</div>
              {/if}
              <div class="gpu-unlock-links">
                {#each (card.items || []) as item}
                  {#if item.kind === "link" && item.href}
                    <a
                      href={item.href}
                      target="_blank"
                      rel="noopener noreferrer"
                      class="gpu-pack-btn"
                      class:primary={Boolean(item.primary)}
                      class:ghost={Boolean(item.ghost)}
                    >
                      <span>{item.label}</span>
                      {#if item.badge}<strong>{item.badge}</strong>{/if}
                    </a>
                  {:else}
                    <button
                      type="button"
                      class="gpu-pack-btn"
                      class:primary={Boolean(item.primary)}
                      class:ghost={Boolean(item.ghost)}
                      class:soon={item.kind === "soon"}
                      disabled={item.kind === "checkout" && Boolean(bannerActionBusy)}
                      on:click={() => handleStudioBannerAction(item)}
                    >
                      <span>{item.label}</span>
                      {#if item.badge}
                        <strong class:soon-pill={item.kind === "soon"}>{item.kind === "checkout" && bannerActionBusy === item.plan_id ? "..." : item.badge}</strong>
                      {/if}
                    </button>
                  {/if}
                {/each}
              </div>
              {#if card.featured && bannerActionNote}
                <div class="gpu-unlock-note">{bannerActionNote}</div>
              {/if}
              {#if card.legal}
                <div class="gpu-unlock-legal">{card.legal}</div>
              {/if}
            </div>
          {/each}
        </div>
      </div>
    </div>
  {/if}

  <!-- 🎬 AI DIRECTOR'S CHAIR RIGHT PANEL -->
  {#if showDirectorPanel && canShowDirector}
    <aside
      class="director-panel"
      class:resizing={isResizingDirector}
      style={innerWidth > 960 ? `width: ${directorWidth}px; min-width: ${directorWidth}px; max-width: ${directorWidth}px;` : ""}
      transition:fly={{ x: 40, duration: 180 }}
    >
      <!-- svelte-ignore a11y-no-static-element-interactions -->
      <div
        class="director-resize-handle"
        class:active={isResizingDirector}
        title={$_("krea_dir_resize_hint", {}, "Drag edge to resize (double-click to reset)")}
        on:pointerdown={startDirectorResize}
        on:dblclick={resetDirectorWidth}
      ></div>
      <div class="director-header">
        <div class="director-seat-control">
          {#if canSwitchDirectorPersona && personas.length > 0}
            <button
              type="button"
              class="director-seat-trigger"
              class:open={showDirectorSeatMenu}
              title={$_("krea_dir_switch_hint", {}, "Выбрать, кто сидит в кресле режиссёра")}
              on:click|stopPropagation={() => { showDirectorSeatMenu = !showDirectorSeatMenu; }}
            >
              <img
                src={activeDirector.avatar}
                alt={activeDirector.name}
                class="director-header-avatar"
                on:error={(e) => { if (e.currentTarget.src !== "/img/june.png") e.currentTarget.src = "/img/june.png"; }}
              />
              <div class="director-seat-meta">
                <div class="director-title-row">
                  <span class="director-title">{activeDirector.name}</span>
                  <svg class="director-seat-chevron" class:open={showDirectorSeatMenu} viewBox="0 0 20 20" width="13" height="13" fill="currentColor" aria-hidden="true">
                    <path fill-rule="evenodd" d="M5.293 7.293a1 1 0 011.414 0L10 10.586l3.293-3.293a1 1 0 111.414 1.414l-4 4a1 1 0 01-1.414 0l-4-4a1 1 0 010-1.414z" clip-rule="evenodd" />
                  </svg>
                </div>
                <div class="director-subtitle">{activeDirector.title}</div>
              </div>
            </button>

            {#if showDirectorSeatMenu}
              <!-- svelte-ignore a11y-click-events-have-key-events -->
              <!-- svelte-ignore a11y-no-static-element-interactions -->
              <div class="director-seat-menu" transition:fade={{ duration: 100 }} on:click|stopPropagation>
                <div class="director-seat-menu-header">
                  {$_("krea_dir_seat_menu_title", {}, "В кресле режиссёра")}
                </div>
                <button
                  type="button"
                  class="director-seat-option"
                  class:active={!activeDirector.isCustom}
                  on:click={() => selectDirectorSeat("default")}
                >
                  <img
                    src={defaultDirectorProfile.avatarUrl || "/img/june.png"}
                    alt={defaultDirectorProfile.name || "June"}
                    class="director-seat-opt-avatar"
                    on:error={(e) => { if (e.currentTarget.src !== "/img/june.png") e.currentTarget.src = "/img/june.png"; }}
                  />
                  <div class="director-seat-opt-info">
                    <div class="director-seat-opt-name">
                      <span>{defaultDirectorProfile.name || "June"}</span>
                      <span class="director-seat-badge">{$_("krea_dir_seat_default_badge", {}, "По умолчанию")}</span>
                    </div>
                    <div class="director-seat-opt-desc">{$_("krea_dir_role_default", {}, "Ассистент режиссёра")}</div>
                  </div>
                  {#if !activeDirector.isCustom}
                    <span class="director-seat-check">✓</span>
                  {/if}
                </button>
                {#each personas as p (p.id)}
                  <button
                    type="button"
                    class="director-seat-option"
                    class:active={activeDirector.isCustom && activeDirector.id === p.id}
                    on:click={() => selectDirectorSeat(`persona:${p.id}`)}
                  >
                    <img
                      src={p.avatar || p.avatarData || "/img/june.png"}
                      alt={p.name}
                      class="director-seat-opt-avatar"
                      on:error={(e) => { if (e.currentTarget.src !== "/img/june.png") e.currentTarget.src = "/img/june.png"; }}
                    />
                    <div class="director-seat-opt-info">
                      <div class="director-seat-opt-name"><span>{p.name}</span></div>
                      <div class="director-seat-opt-desc">{(p.personality || p.passport || p.prompt || $_("krea_dir_role_persona", {}, "Персона")).slice(0, 60)}</div>
                    </div>
                    {#if activeDirector.isCustom && activeDirector.id === p.id}
                      <span class="director-seat-check">✓</span>
                    {/if}
                  </button>
                {/each}
              </div>
            {/if}
          {:else}
            <div class="director-title-group">
              <img
                src={activeDirector.avatar}
                alt={activeDirector.name}
                class="director-header-avatar"
                on:error={(e) => { if (e.currentTarget.src !== "/img/june.png") e.currentTarget.src = "/img/june.png"; }}
              />
              <div>
                <div class="director-title">{activeDirector.name}</div>
                <div class="director-subtitle">{activeDirector.title}</div>
              </div>
            </div>
          {/if}
        </div>
        <button type="button" class="director-close-btn" title={$_("krea_dir_hide_panel", {}, "Hide panel")} on:click={toggleDirectorPanel}>✕</button>
      </div>

      {#if canShowDirectorStoryboard}
        <div class="director-mode-tabs">
          <button
            type="button"
            class="director-tab-btn"
            class:active={directorTab === "prompt"}
            on:click={() => { directorTab = "prompt"; scrollDirectorFeedToBottom(); }}
          >
            ✍️ {$_("krea_dir_tab_prompt", {}, "Prompt Co-Pilot")}
          </button>
          <button
            type="button"
            class="director-tab-btn"
            class:active={directorTab === "storyboard"}
            on:click={() => { directorTab = "storyboard"; loadSavedStories().catch(() => {}); }}
          >
            🎞️ {$_("krea_storyboard_tab", {}, "Storyboard")}
            {#if storyScenes.length > 0}
              <span class="director-tab-badge">{storyScenes.length}</span>
            {/if}
          </button>
        </div>
      {/if}

      {#if directorTab === "prompt"}
        <!-- TAB 1: PROMPT CO-PILOT -->
        <div class="director-context-bar">
          {#if selectedPersonas.length > 0}
            <span class="ctx-chip persona">👤 {selectedPersonas.map((p) => p.name).join(", ")}</span>
          {/if}
          <span class="ctx-chip muted">
            {promptText.trim() ? $_("krea_dir_char_count", { count: promptText.trim().length }, `${promptText.trim().length} chars`) : $_("krea_dir_empty_prompt", {}, "Empty prompt")}
          </span>
          {#if promptUndoStack.length > 0}
            <button type="button" class="ctx-undo-btn" title={$_("krea_dir_undo_hint", {}, "Restore previous prompt in composer")} on:click={undoDirectorPrompt}>
              ↶ {$_("krea_dir_undo", {}, "Undo")}
            </button>
          {/if}
        </div>

        <div class="director-mode-bar" role="group" aria-label={$_("krea_dir_mode_label", {}, "Art Direction Mode")}>
          <button type="button" class="dir-mode-pill" class:active={directorArtMode === "auto"} on:click={() => (directorArtMode = "auto")}>🎯 {$_("krea_dir_mode_auto", {}, "Auto")}</button>
          <button type="button" class="dir-mode-pill" class:active={directorArtMode === "editorial"} on:click={() => (directorArtMode = "editorial")}>📷 {$_("krea_dir_mode_editorial", {}, "Editorial")}</button>
          <button type="button" class="dir-mode-pill" class:active={directorArtMode === "abstract"} on:click={() => (directorArtMode = "abstract")}>🎨 {$_("krea_dir_mode_abstract", {}, "Abstract Art")}</button>
          <button type="button" class="dir-mode-pill" class:active={directorArtMode === "surreal"} on:click={() => (directorArtMode = "surreal")}>✨ {$_("krea_dir_mode_surreal", {}, "Surreal")}</button>
          <button type="button" class="dir-mode-pill" class:active={directorArtMode === "cinema"} on:click={() => (directorArtMode = "cinema")}>🎬 {$_("krea_dir_mode_cinema", {}, "Cinema")}</button>
        </div>

        <div class="director-quick-chips">
          <button
            type="button"
            class="quick-chip inspire-chip"
            disabled={isDirectorThinking}
            title={$_("krea_dir_inspire_hint", {}, "Invent a fresh front-page-worthy concept for the selected art mode and engine")}
            on:click={() => askDirectorPrompt(false, { overrideInstruction: "__INSPIRE__", displayLabel: `🎲 ${$_("krea_dir_inspire", {}, "Front-page idea")}` })}
          >
            🎲 {$_("krea_dir_inspire", {}, "Front-page idea")}
          </button>
          {#if studioEngineMode === "video" && canShowDirectorStoryboard}
            <button
              type="button"
              class="quick-chip video-story-chip"
              disabled={isPlanningStory}
              title={$_("krea_dir_auto_storyboard_hint", {}, "Turn your video idea into a multi-shot Storyboard with keyframes and clips")}
              on:click={() => planVideoStoryboardFromPrompt()}
            >
              🎞️ {$_("krea_dir_auto_storyboard", {}, "Auto-Storyboard")}
            </button>
          {/if}
          <button type="button" class="quick-chip" on:click={() => applyDirectorQuickHint($_("krea_dir_hint_plot", {}, "Invent an atmospheric storyline and detailed scene tailored to the active model, style, and persona: "))}>✨ {$_("krea_dir_chip_plot", {}, "Invent plot")}</button>
          <button type="button" class="quick-chip" title={$_("krea_dir_chip_civitai_hint", {}, "Paste a CivitAI image link (.com / .red) + optional edit — model, LoRAs, and prompt will be imported automatically!")} on:click={() => applyDirectorQuickHint("https://civitai.red/images/ — ")}>🔗 {$_("krea_dir_chip_civitai", {}, "CivitAI link")}</button>
          <button type="button" class="quick-chip" on:click={() => applyDirectorQuickHint($_("krea_dir_hint_pose", {}, "Change pose and camera angle: make "))}>🧍‍♀️ {$_("krea_dir_chip_pose", {}, "Pose / angle")}</button>
          <button type="button" class="quick-chip" on:click={() => applyDirectorQuickHint($_("krea_dir_hint_outfit", {}, "Change the outfit to: "))}>👗 {$_("krea_dir_chip_outfit", {}, "Outfit")}</button>
          <button type="button" class="quick-chip" on:click={() => applyDirectorQuickHint($_("krea_dir_hint_setting", {}, "Move the scene to this location and lighting: "))}>🌆 {$_("krea_dir_chip_setting", {}, "Setting & light")}</button>
          <button type="button" class="quick-chip" on:click={() => applyDirectorQuickHint($_("krea_dir_hint_emotion", {}, "Add vivid emotion, playful gaze, and sensual charm while keeping the composition"))}>🔥 {$_("krea_dir_chip_emotion", {}, "Emotion / charm")}</button>
          <button type="button" class="quick-chip" on:click={() => applyDirectorQuickHint($_("krea_dir_hint_adapt", {}, "Translate into English and adapt the prompt structure ideally for the selected base model"))}>🎯 {$_("krea_dir_chip_adapt", {}, "Fit model")}</button>
        </div>

        <div class="director-feed" bind:this={directorFeedEl}>
          {#if directorMessages.length === 0}
            <div class="director-empty-hint">
              <img
                src={activeDirector.avatar}
                alt={activeDirector.name}
                class="empty-director-avatar"
                on:error={(e) => { if (e.currentTarget.src !== "/img/june.png") e.currentTarget.src = "/img/june.png"; }}
              />
              <div class="empty-director-greeting">
                {$_("krea_dir_empty_greeting", { name: activeDirector.name }, `Пофантазируй вместе с ${activeDirector.name}!`)}
              </div>
              <p><strong>{$_("krea_dir_empty_p1_bold", {}, "Drop a CivitAI link")}</strong> ({$_("krea_dir_empty_p1_eg", {}, "e.g.")} <code>civitai.red/images/...</code> + <em>{$_("krea_dir_empty_p1_ex", {}, "\"holding a sword\"")}</em>) — {$_("krea_dir_empty_p1_rest", {}, "the model, LoRA weights, and prompt will be pulled in automatically!")}</p>
              <p>{$_("krea_dir_empty_p2", {}, "Or describe an idea from scratch or tweak the composer prompt in plain words.")}</p>
            </div>
          {:else}
            {#each directorMessages as msg (msg.id)}
              <div class="director-msg {msg.role}" class:error={msg.isError}>
                {#if msg.role === "assistant"}
                  <div class="director-msg-author">
                    <img
                      src={activeDirector.avatar}
                      alt=""
                      class="director-msg-avatar"
                      on:error={(e) => { if (e.currentTarget.src !== "/img/june.png") e.currentTarget.src = "/img/june.png"; }}
                    />
                    <span>{msg.directorName || activeDirector.name}</span>
                  </div>
                {/if}
                <div class="msg-bubble">{msg.text}</div>
                {#if msg.role === "assistant" && msg.promptSnapshot}
                  <div class="msg-prompt-preview">
                    <div class="msg-prompt-text">{msg.promptSnapshot}</div>
                    <div class="msg-prompt-actions">
                      <button type="button" class="mini-act-btn" on:click={() => applyDirectorSnapshot(msg.promptSnapshot, msg.appliedSettings)}>
                        ✓ {$_("krea_dir_to_composer", {}, "To composer")}
                      </button>
                      <button
                        type="button"
                        class="mini-act-btn"
                        disabled={isDirectorThinking}
                        title={$_("krea_dir_rework_hint", {}, "Regenerate this Director reply and prompt")}
                        on:click={() => reworkDirectorMessage(msg.id)}
                      >
                        ↻ {$_("krea_dir_rework", {}, "Rework")}
                      </button>
                      <button type="button" class="mini-act-btn" on:click={() => copyPrompt(msg.promptSnapshot, msg.id)}>
                        {copiedPromptId === msg.id ? $_("krea_copied", {}, "Copied!") : $_("krea_copy", {}, "Copy")}
                      </button>
                      {#if !isPrivateMode && studioTier !== "owner"}
                        <button
                          type="button"
                          class="mini-act-btn"
                          title={$_("report_ai_content", {}, "Report offensive content")}
                          aria-label={$_("report_ai_content", {}, "Report offensive content")}
                          on:click={() => {
                            reportStudioItem = {
                              kind: "chat",
                              messageId: msg.id || "",
                              contentExcerpt: [msg.text, msg.promptSnapshot].filter(Boolean).join("\n").slice(0, 500),
                              prompt: msg.promptSnapshot || msg.text || "",
                              model: "director",
                            };
                          }}
                        >
                          <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: -1px;">
                            <path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z" />
                            <line x1="4" y1="22" x2="4" y2="15" />
                          </svg>
                        </button>
                      {/if}
                    </div>
                  </div>
                {:else if msg.role === "assistant"}
                  <div class="msg-prompt-actions" style="margin-top: 4px;">
                    <button
                      type="button"
                      class="mini-act-btn"
                      disabled={isDirectorThinking}
                      title={$_("krea_dir_rework_hint", {}, "Regenerate this Director reply and prompt")}
                      on:click={() => reworkDirectorMessage(msg.id)}
                    >
                      ↻ {$_("krea_dir_rework", {}, "Rework")}
                    </button>
                    {#if !msg.isError && !isPrivateMode && studioTier !== "owner"}
                      <button
                        type="button"
                        class="mini-act-btn"
                        title={$_("report_ai_content", {}, "Report offensive content")}
                        aria-label={$_("report_ai_content", {}, "Report offensive content")}
                        on:click={() => {
                          reportStudioItem = {
                            kind: "chat",
                            messageId: msg.id || "",
                            contentExcerpt: String(msg.text || "").slice(0, 500),
                            prompt: String(msg.text || ""),
                            model: "director",
                          };
                        }}
                      >
                        <svg viewBox="0 0 24 24" width="12" height="12" fill="none" stroke="currentColor" stroke-width="2" style="vertical-align: -1px;">
                          <path d="M4 15s1-1 4-1 5 2 8 2 4-1 4-1V3s-1 1-4 1-5-2-8-2-4 1-4 1z" />
                          <line x1="4" y1="22" x2="4" y2="15" />
                        </svg>
                      </button>
                    {/if}
                  </div>
                {/if}
              </div>
            {/each}
          {/if}
          {#if isDirectorThinking}
            <div class="director-msg assistant">
              <div class="director-msg-author">
                <img
                  src={activeDirector.avatar}
                  alt=""
                  class="director-msg-avatar"
                  on:error={(e) => { if (e.currentTarget.src !== "/img/june.png") e.currentTarget.src = "/img/june.png"; }}
                />
                <span>{activeDirector.name}</span>
              </div>
              <div class="msg-bubble thinking-bubble">
                <span class="dot-pulse"></span> {isDirectorImportingCivitai ? $_("krea_dir_thinking_civitai_named", { name: activeDirector.name }, `${activeDirector.name} разбирает пресет с CivitAI...`) : $_("krea_dir_thinking_named", { name: activeDirector.name }, `${activeDirector.name} придумывает сцену...`)}
              </div>
            </div>
          {/if}
        </div>

        <div class="director-composer">
          <textarea
            bind:this={directorInputEl}
            bind:value={directorInput}
            rows="1"
            class="director-textarea"
            placeholder={$_("krea_dir_input_placeholder", {}, "Any idea, image or link to refer...")}
            on:input={resizeDirectorTextarea}
            on:paste={handleComposerPaste}
            on:keydown={(e) => {
              if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) {
                e.preventDefault();
                askDirectorPrompt(true);
              } else if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                askDirectorPrompt(false);
              }
            }}
          ></textarea>
          <div class="director-composer-btns">
            {#if directorMessages.length > 0}
              <button
                type="button"
                class="dir-clear-btn"
                title={$_("krea_dir_clear_chat_hint", {}, "Clear chat with Director")}
                on:click={clearCurrentDirectorChat}
              >
                {$_("krea_clear", {}, "Clear")}
              </button>
            {/if}
            <button
              type="button"
              class="dir-rewrite-btn"
              disabled={isDirectorThinking || !directorInput.trim()}
              on:click={() => askDirectorPrompt(false)}
              title={$_("krea_dir_update_prompt_hint", {}, "Build or update prompt in Studio (Enter)")}
            >
              ✍️ {$_("krea_dir_update_prompt", {}, "Update prompt")}
            </button>
            {#if studioEngineMode === "video" && canShowDirectorStoryboard}
              <button
                type="button"
                class="dir-storyboard-btn"
                disabled={isPlanningStory || isDirectorThinking}
                on:click={() => planVideoStoryboardFromPrompt()}
                title={$_("krea_dir_auto_storyboard_hint", {}, "Turn your video idea into a multi-shot Storyboard with keyframes and clips")}
              >
                🎞️ {$_("krea_storyboard_tab", {}, "Storyboard")}
              </button>
            {/if}
            <button
              type="button"
              class="dir-shoot-now-btn"
              disabled={isDirectorThinking || isGenerating || !directorInput.trim()}
              on:click={() => askDirectorPrompt(true)}
              title={$_("krea_dir_shoot_now_hint", {}, "Update prompt and shoot immediately (Ctrl+Enter)")}
            >
              ⚡ {$_("krea_dir_shoot_now", {}, "Shoot")}
            </button>
          </div>
        </div>
      {:else}
        <!-- TAB 2: MULTI-SCENE STORYBOARD & COMICS -->
        <div class="storyboard-body">
          {#if pendingStorySeedConflict}
            <div class="story-seed-banner">
              <div class="story-seed-banner-title">
                📖 {$_("krea_story_seed_exists_title", { count: storyScenes.length }, `Storyboard already has ${storyScenes.length} scene(s)`)}
              </div>
              <div class="story-seed-banner-actions">
                <button
                  type="button"
                  class="story-seed-append-btn"
                  on:click={() => appendSeedToStory(pendingStorySeedConflict)}
                >
                  ➕ {$_("krea_story_seed_append", { num: storyScenes.length + 1 }, `Add as scene #${storyScenes.length + 1}`)}
                </button>
                <button
                  type="button"
                  class="story-seed-new-btn"
                  on:click={() => startStoryFromSeed(pendingStorySeedConflict)}
                >
                  📖 {$_("krea_story_seed_new", {}, "Start new story")}
                </button>
                <button
                  type="button"
                  class="story-seed-cancel-btn"
                  on:click={() => (pendingStorySeedConflict = null)}
                >
                  ✕
                </button>
              </div>
            </div>
          {/if}
          <!-- Saved Stories & New Story Bar -->
          <div class="story-projects-bar">
            <select
              class="story-select"
              value={storySlug}
              on:change={(e) => {
                const val = e.target.value;
                if (!val) return;
                const found = savedStoriesList.find((x) => x.story_slug === val);
                if (found) openSavedStory(found);
              }}
            >
              <option value="">📂 {$_("krea_story_saved_list", { count: savedStoriesList.length }, `Saved stories (${savedStoriesList.length})`)}</option>
              {#each savedStoriesList as st}
                <option value={st.story_slug}>{st.story_title} ({$_("krea_story_scenes_short", { count: st.scene_count || (st.story?.scenes?.length || 0) }, `${st.scene_count || (st.story?.scenes?.length || 0)} sc.`)})</option>
              {/each}
            </select>
            <button type="button" class="story-new-btn" title={$_("krea_story_new_hint", {}, "Start a brand-new story")} on:click={() => startFreshStory(false)}>
              {$_("krea_story_new_btn", {}, "+ New")}
            </button>
            {#if storySetting.trim() && storyScenes.length > 0}
              <button type="button" class="story-new-btn subtle" title={$_("krea_story_same_world_hint", {}, "New story in the same world/setting")} on:click={() => startFreshStory(true)}>
                {$_("krea_story_same_world_btn", {}, "Same world")}
              </button>
            {/if}
            {#if hasActiveStoryboardDraft}
              <button
                type="button"
                class="story-reset-btn"
                title={$_("krea_story_reset_hint", {}, "Clear current storyboard draft and scenes")}
                on:click={requestResetStoryboard}
              >
                ↺ {$_("krea_story_reset_btn", {}, "Reset")}
              </button>
            {/if}
          </div>

          {#if confirmResetStoryboard}
            <div class="story-reset-banner" role="alertdialog" aria-label={$_("krea_story_reset_btn", {}, "Reset")}>
              <div class="story-reset-banner-title">
                {$_("krea_story_reset_confirm_title", { count: storyScenes.length }, `Clear current storyboard (${storyScenes.length} scene(s))? Saved stories will remain untouched.`)}
              </div>
              <div class="story-seed-banner-actions">
                <button
                  type="button"
                  class="story-reset-confirm-btn"
                  on:click={() => startFreshStory(false)}
                >
                  ↺ {$_("krea_story_reset_confirm_btn", {}, "Reset storyboard")}
                </button>
                <button
                  type="button"
                  class="story-seed-cancel-btn"
                  on:click={() => (confirmResetStoryboard = false)}
                >
                  {$_("krea_story_reset_cancel_btn", {}, "Cancel")}
                </button>
              </div>
            </div>
          {/if}

          <!-- NLE Production Pipeline Stepper -->
          {#if storyTotalShots > 0}
            <div class="story-pipeline-bar" role="navigation" aria-label={$_("krea_story_pipeline_label", {}, "Production stages")}>
              <button
                type="button"
                class="pipeline-step"
                class:done={storyTotalShots > 0}
                class:active={!isSetupCollapsed}
                title={$_("krea_story_stage_shots_hint", {}, "Edit story setup or replan shot list")}
                on:click={() => (isSetupCollapsed = !isSetupCollapsed)}
              >
                <span class="pipe-num">1</span>
                <span class="pipe-lbl">{$_("krea_story_stage_shots", { count: storyTotalShots }, `Shots (${storyTotalShots})`)}</span>
              </button>
              <span class="pipe-arrow" aria-hidden="true">›</span>
              <button
                type="button"
                class="pipeline-step"
                class:done={storyKeyframesCount >= storyTotalShots}
                class:active={isShootingSeries || (storyKeyframesCount < storyTotalShots && storyTotalShots > 0)}
                disabled={mediaGenDisabled || isGenerating || storyKeyframesCount >= storyTotalShots}
                title={$_("krea_story_stage_keyframes_hint", {}, "Shoot all remaining keyframe stills")}
                on:click={shootAllRemainingScenes}
              >
                <span class="pipe-num">2</span>
                <span class="pipe-lbl">{$_("krea_story_stage_keyframes", { done: storyKeyframesCount, total: storyTotalShots }, `Frames ${storyKeyframesCount}/${storyTotalShots}`)}</span>
              </button>
              {#if canShowVideoTab}
                <span class="pipe-arrow" aria-hidden="true">›</span>
                <button
                  type="button"
                  class="pipeline-step"
                  class:done={storyClipsCount >= storyTotalShots}
                  class:active={isAnimatingSeries || (storyKeyframesCount > 0 && storyClipsCount < storyTotalShots)}
                  disabled={mediaGenDisabled || isGenerating || storyKeyframesCount === 0 || storyClipsCount >= storyTotalShots}
                  title={$_("krea_story_stage_clips_hint", {}, "Animate remaining shots into MiniMax H3 clips")}
                  on:click={animateAllRemainingScenes}
                >
                  <span class="pipe-num">3</span>
                  <span class="pipe-lbl">{$_("krea_story_stage_clips", { done: storyClipsCount, total: storyTotalShots }, `Clips ${storyClipsCount}/${storyTotalShots}`)}</span>
                </button>
                <span class="pipe-arrow" aria-hidden="true">›</span>
                <button
                  type="button"
                  class="pipeline-step"
                  class:done={!!stitchedMovieItem}
                  class:active={storyClipsCount >= 2 && !stitchedMovieItem}
                  disabled={isStitchingStory || isAnimatingSeries || isGenerating || storyClipsCount < 2}
                  title={$_("krea_story_stitch_hint", {}, "Stitch generated scene video clips into one MP4 movie via FFmpeg")}
                  on:click={() => stitchStoryMovie(0)}
                >
                  <span class="pipe-num">4</span>
                  <span class="pipe-lbl">{$_("krea_story_stage_stitch", {}, "MP4")}</span>
                </button>
                <span class="pipeline-runtime" title={$_("krea_story_runtime_hint", {}, "Estimated total movie duration")}>~{storyTotalDurationSec}s</span>
              {/if}
            </div>
          {/if}

          <!-- Collapsible Setting & Plot Card -->
          <div class="story-setup-card">
            <button type="button" class="setup-card-toggle" on:click={() => (isSetupCollapsed = !isSetupCollapsed)}>
              <span class="setup-toggle-title">
                🌍 {storyTitle.trim() || $_("krea_story_setup_header", {}, "Setting & Premise")}
                {#if storySlug}
                  <span class="slug-pill">/{storySlug}</span>
                {/if}
              </span>
              <span>{isSetupCollapsed ? "▼" : "▲"}</span>
            </button>

            {#if !isSetupCollapsed}
              <div class="setup-fields">
                <input
                  type="text"
                  class="dir-input"
                  placeholder={$_("krea_story_title_placeholder", {}, "Story title (or let the Director invent one)")}
                  bind:value={storyTitle}
                  on:input={saveActiveDraftStoryToLocal}
                />

                <div class="field-label-row">
                  <span>{$_("krea_story_setting_label", {}, "Setting / world & atmosphere:")}</span>
                  {#if storySetting.trim()}
                    <button type="button" class="text-link-btn" on:click={saveSettingPreset}>📌 {$_("krea_story_save_preset", {}, "Save preset")}</button>
                  {/if}
                </div>
                {#if savedSettingPresets.length > 0}
                  <div class="setting-presets-row">
                    {#each savedSettingPresets as sp (sp.id)}
                      <div class="preset-chip-wrap">
                        <button type="button" class="preset-chip" on:click={() => { storySetting = sp.setting; saveActiveDraftStoryToLocal(); }} title={sp.setting}>
                          {sp.label}
                        </button>
                        <button type="button" class="preset-chip-x" on:click={() => deleteSettingPreset(sp.id)}>✕</button>
                      </div>
                    {/each}
                  </div>
                {/if}
                <textarea
                  rows="2"
                  class="dir-textarea"
                  placeholder={$_("krea_story_setting_placeholder", {}, "E.g.: Rainy evening in a penthouse above neon Tokyo, warm fireplace glow...")}
                  bind:value={storySetting}
                  on:input={saveActiveDraftStoryToLocal}
                ></textarea>

                <div class="field-label-row">
                  <span>{storyScenes.length > 0 ? $_("krea_story_next_label", {}, "What happens next (or new premise):") : $_("krea_story_premise_label", {}, "Plot premise in a few words:")}</span>
                </div>
                <textarea
                  rows="2"
                  class="dir-textarea"
                  placeholder={$_("krea_story_idea_placeholder", {}, "Describe the idea or plot twist in plain words...")}
                  bind:value={storyIdea}
                  on:input={saveActiveDraftStoryToLocal}
                ></textarea>

                <div class="plan-controls-row">
                  <label class="scene-count-label">
                    {$_("krea_story_frames_label", {}, "Frames:")}
                    <select bind:value={storySceneCount} class="count-select">
                      <option value={2}>2</option>
                      <option value={3}>3</option>
                      <option value={4}>4</option>
                      <option value={5}>5</option>
                      <option value={6}>6</option>
                    </select>
                  </label>

                  {#if storyScenes.length > 0}
                    <button
                      type="button"
                      class="plan-btn secondary"
                      disabled={isPlanningStory}
                      on:click={() => planOrContinueStory("plan")}
                    >
                      🔄 {$_("krea_story_replan_btn", {}, "Replan")}
                    </button>
                    <button
                      type="button"
                      class="plan-btn primary"
                      disabled={isPlanningStory}
                      on:click={() => planOrContinueStory("continue")}
                    >
                      {isPlanningStory ? $_("krea_story_writing", {}, "Writing...") : $_("krea_story_continue_count", { count: storySceneCount }, `➕ Continue (+${storySceneCount})`)}
                    </button>
                  {:else}
                    <button
                      type="button"
                      class="plan-btn primary full"
                      disabled={isPlanningStory}
                      on:click={() => planOrContinueStory("plan")}
                    >
                      {isPlanningStory ? $_("krea_story_planning", {}, "🎬 Director is scripting scenes...") : $_("krea_story_plan_count", { count: storySceneCount }, `🎬 Plan ${storySceneCount} scenes`)}
                    </button>
                  {/if}
                </div>
              </div>
            {/if}
          </div>

          <!-- Scenes List -->
          <div class="story-scenes-list">
            {#if storyScenes.length === 0 && !isPlanningStory}
              <div class="director-empty-hint compact">
                <p>{$_("krea_story_empty_hint", {}, "Enter a Setting and a brief Premise above (and select a Persona if starring in the story) — the Director will write literary narrative, dialogue, and visual frame prompts.")}</p>
              </div>
            {:else}
              {#each storyScenes as sc, idx (sc.id || idx)}
                <div class="scene-card" class:shooting={shootingSceneIdx === idx} class:done={!!sc.image_name}>
                  <div class="scene-card-head">
                    <span class="scene-num">#{sc.scene_number || idx + 1}</span>
                    <input
                      type="text"
                      class="scene-title-input"
                      bind:value={sc.title}
                      on:change={saveActiveDraftStoryToLocal}
                    />
                    {#if canShowVideoTab}
                      <select
                        class="scene-duration-select"
                        value={VALID_VIDEO_DURATIONS.includes(Number(sc.duration)) ? Number(sc.duration) : (videoDuration || 5)}
                        on:change={(e) => {
                          sc.duration = Number(e.target.value) || 5;
                          storyScenes = [...storyScenes];
                          saveActiveDraftStoryToLocal();
                        }}
                        title={$_("krea_story_shot_duration_hint", {}, "Clip duration for this shot")}
                      >
                        {#each VALID_VIDEO_DURATIONS as dSec}
                          <option value={dSec}>{dSec}s</option>
                        {/each}
                      </select>
                    {/if}
                    <select
                      class="scene-aspect-select"
                      bind:value={sc.aspect}
                      on:change={saveActiveDraftStoryToLocal}
                      title={$_("krea_story_frame_aspect_hint", {}, "Frame aspect ratio")}
                    >
                      <option value="768x1344">9:16</option>
                      <option value="864x1152">3:4</option>
                      <option value="1024x1024">1:1</option>
                      <option value="1152x864">4:3</option>
                      <option value="1344x768">16:9</option>
                    </select>
                    <button type="button" class="scene-del-btn" title={$_("krea_story_del_scene_hint", {}, "Delete scene")} on:click={() => removeStoryScene(idx)}>✕</button>
                  </div>

                  {#if sc.blobUrl || sc.image_path}
                    <div class="scene-thumb-box">
                      <img
                        src={sc.blobUrl || getThumbnailUrl({ path: sc.image_path, name: sc.image_name })}
                        alt={sc.title}
                        class="scene-thumb-img"
                      />
                      <span class="scene-done-badge">✓ {$_("krea_story_shot_done", {}, "Shot")}</span>
                    </div>
                  {/if}

                  <textarea
                    rows="3"
                    class="scene-narrative-box"
                    placeholder={$_("krea_story_narrative_placeholder", {}, "Scene literary prose & dialogue...")}
                    bind:value={sc.narrative}
                    on:change={saveActiveDraftStoryToLocal}
                  ></textarea>

                  <div class="scene-sub-toggles">
                    <button type="button" class="scene-sub-link" on:click={() => { sc.showPrompt = !sc.showPrompt; storyScenes = [...storyScenes]; }}>
                      🎥 {$_("krea_story_frame_prompt_btn", {}, "Frame prompt")} {sc.showPrompt ? "▲" : "▼"}
                    </button>
                    <button type="button" class="scene-sub-link" on:click={() => { sc.showRefine = !sc.showRefine; storyScenes = [...storyScenes]; }}>
                      🪄 {$_("krea_story_ai_refine_btn", {}, "AI tweak")}
                    </button>
                    <button
                      type="button"
                      class="scene-sub-link"
                      title={$_("krea_story_send_composer_hint", {}, "Send this scene's prompt to main Studio composer")}
                      on:click={() => { pushPromptUndo(promptText); promptText = sc.visual_prompt; tick().then(resizeTextarea); }}
                    >
                      ↗ {$_("krea_dir_to_composer", {}, "To composer")}
                    </button>
                    {#if idx > 0 && studioEngineMode !== "sdxl" && studioEngineMode !== "anima" && studioEngineMode !== "video"}
                      <button
                        type="button"
                        class="scene-sub-link"
                        class:active-ref={!!sc.usePrevRef}
                        title={$_("krea_story_use_prev_ref_hint", {}, "Use previous frame as outfit/setting reference (follows Studio ref_boost)")}
                        on:click={() => { sc.usePrevRef = !sc.usePrevRef; storyScenes = [...storyScenes]; }}
                      >
                        {sc.usePrevRef ? "🔗" : "⛓️‍💥"} {$_("krea_story_use_prev_ref", {}, "Ref #1")}
                      </button>
                    {/if}
                  </div>

                  {#if sc.showPrompt}
                    <textarea
                      rows="3"
                      class="scene-vprompt-box"
                      placeholder={$_("krea_story_vprompt_placeholder", {}, "English diffusion visual prompt...")}
                      bind:value={sc.visual_prompt}
                      on:change={saveActiveDraftStoryToLocal}
                    ></textarea>
                  {/if}

                  {#if sc.showRefine}
                    <div class="scene-refine-row">
                      <input
                        type="text"
                        class="dir-input small"
                        placeholder={$_("krea_story_refine_placeholder", {}, "What should change in this scene?")}
                        bind:value={sc.refineText}
                        on:keydown={(e) => e.key === "Enter" && refineSingleScene(idx)}
                      />
                      <button
                        type="button"
                        class="mini-act-btn primary"
                        disabled={refiningSceneIdx !== -1 || !(sc.refineText || "").trim()}
                        on:click={() => refineSingleScene(idx)}
                      >
                        {refiningSceneIdx === idx ? "..." : $_("krea_ok", {}, "OK")}
                      </button>
                    </div>
                  {/if}

                  {#if sc.videoBlobUrl || sc.video_path}
                    <div class="scene-video-box">
                      <video
                        src={sc.videoBlobUrl || getFullImageUrl({ path: sc.video_path, name: sc.video_name })}
                        controls
                        muted
                        playsinline
                        preload="metadata"
                        class="scene-video-player"
                      ></video>
                      <span class="scene-video-badge">🎥 {$_("krea_story_video_done", {}, "Clip")}</span>
                    </div>
                  {/if}

                  <div class="scene-actions-row">
                    <button
                      type="button"
                      class="shoot-scene-btn"
                      disabled={isGenerating}
                      on:click={() => shootSingleScene(idx)}
                    >
                      {#if shootingSceneIdx === idx}
                        ⏳ {$_("krea_story_shooting_elapsed", { sec: generationElapsed }, `Shooting (${generationElapsed}s)...`)}
                      {:else if sc.image_name}
                        🔄 {$_("krea_story_reshoot_btn", {}, "Reshoot frame")}
                      {:else}
                        🎬 {$_("krea_story_shoot_frame_btn", {}, "Shoot frame")}
                      {/if}
                    </button>
                    {#if canShowVideoTab && (sc.image_name || sc.blobUrl || sc.image_path || (idx > 0 && (storyScenes[idx - 1]?.video_name || storyScenes[idx - 1]?.video_path || storyScenes[idx - 1]?.image_name || storyScenes[idx - 1]?.blobUrl || storyScenes[idx - 1]?.image_path)))}
                      <button
                        type="button"
                        class="animate-scene-btn"
                        disabled={isGenerating}
                        on:click={() => animateSingleScene(idx, false)}
                        title={$_("krea_story_animate_hint", {}, "Animate this keyframe into a MiniMax H3 video clip")}
                      >
                        {#if animatingSceneIdx === idx}
                          ⏳ {$_("krea_story_animating_elapsed", { sec: generationElapsed }, `Video (${generationElapsed}s)...`)}
                        {:else if sc.video_name}
                          🔄 {$_("krea_story_revideo_btn", {}, "Re-video")}
                        {:else}
                          🎥 {$_("krea_story_animate_btn", {}, "Video")}
                        {/if}
                      </button>
                      {#if storyScenes[idx + 1] && (storyScenes[idx + 1].image_name || storyScenes[idx + 1].blobUrl || storyScenes[idx + 1].image_path)}
                        <button
                          type="button"
                          class="transition-scene-btn"
                          disabled={isGenerating}
                          on:click={() => animateSingleScene(idx, true)}
                          title={$_("krea_story_transition_hint", { next: idx + 2 }, `Generate keyframe transition video to scene #${idx + 2}`)}
                        >
                          🎞️ → #{idx + 2}
                        </button>
                      {/if}
                    {/if}
                  </div>
                </div>
              {/each}

              <div class="story-continue-inline">
                <button type="button" class="add-scene-inline-btn" on:click={addManualStoryScene}>{$_("krea_story_add_empty_scene", {}, "+ Empty scene")}</button>
                <button
                  type="button"
                  class="add-scene-inline-btn highlight"
                  disabled={isPlanningStory}
                  on:click={() => { isSetupCollapsed = false; }}
                >
                  ➕ {$_("krea_story_continue_plot_btn", {}, "Continue story...")}
                </button>
              </div>
            {/if}
          </div>

          <!-- Sticky Storyboard Footer -->
          {#if storyScenes.length > 0}
            <div class="storyboard-footer">
              {#if stitchedMovieItem}
                <div class="stitched-movie-box">
                  <div class="stitched-movie-header">
                    <span>🎬 {$_("krea_story_full_movie", {}, "Full Movie")} ({stitchedMovieItem.duration}s)</span>
                    <a
                      class="stitched-movie-dl"
                      href={stitchedMovieItem.blobUrl || getFullImageUrl(stitchedMovieItem)}
                      download={stitchedMovieItem.name || "movie.mp4"}
                      title={$_("krea_download", {}, "Download")}
                    >⬇ MP4</a>
                  </div>
                  <!-- svelte-ignore a11y-media-has-caption -->
                  <video
                    src={stitchedMovieItem.blobUrl || getFullImageUrl(stitchedMovieItem)}
                    controls
                    playsinline
                    preload="metadata"
                    class="stitched-movie-player"
                  ></video>
                </div>
              {/if}
              {#if isShootingSeries}
                <button type="button" class="series-stop-btn" on:click={() => (stopSeriesRequested = true)}>
                  ⏹ {$_("krea_story_stop_after_frame", {}, "Stop after current frame")}
                </button>
              {:else if isAnimatingSeries}
                <button type="button" class="series-stop-btn" on:click={() => (stopVideoSeriesRequested = true)}>
                  ⏹ {$_("krea_story_stop_after_clip", {}, "Stop after current clip")}
                </button>
              {:else}
                <div class="series-primary-row">
                  <button
                    type="button"
                    class="series-shoot-all-btn"
                    disabled={isGenerating}
                    on:click={shootAllRemainingScenes}
                  >
                    ▶️ {$_("krea_story_shoot_series", { count: storyScenes.filter((s) => !s.image_name).length || storyScenes.length }, `Shoot series (${storyScenes.filter((s) => !s.image_name).length || storyScenes.length})`)}
                  </button>
                  {#if canShowVideoTab && storyScenes.some((s) => s.image_name || s.blobUrl || s.image_path)}
                    <button
                      type="button"
                      class="series-animate-btn"
                      disabled={isGenerating}
                      on:click={animateAllRemainingScenes}
                      title={$_("krea_story_animate_all_hint", {}, "Animate all shot keyframes into MiniMax H3 video clips")}
                    >
                      🎥 {$_("krea_story_animate_series", { count: storyScenes.filter((s) => !s.video_name).length || storyScenes.length }, `Animate (${storyScenes.filter((s) => !s.video_name).length || storyScenes.length})`)}
                    </button>
                  {/if}
                </div>
              {/if}
              <div class="storyboard-footer-sub">
                <button
                  type="button"
                  class="story-util-btn"
                  disabled={isSavingStory}
                  on:click={() => persistCurrentStory(false)}
                  title={$_("krea_story_save_md_hint", {}, "Save illustrated Readme.md and story.json into story folder")}
                >
                  {isSavingStory ? "💾..." : "💾 Story.md"}
                </button>
                {#if storySlug}
                  <button
                    type="button"
                    class="story-util-btn"
                    on:click={() => selectStorySubfolder(storySlug)}
                    title={$_("krea_story_open_gallery_hint", {}, "Show this story folder in Gallery")}
                  >
                    📁 {$_("krea_story_in_gallery", {}, "In gallery")}
                  </button>
                {/if}
                {#if storyScenes.filter((s) => s.video_name || s.video_path).length >= 2}
                  <button
                    type="button"
                    class="story-util-btn stitch"
                    disabled={isStitchingStory || isAnimatingSeries || isGenerating}
                    on:click={() => stitchStoryMovie(0)}
                    title={$_("krea_story_stitch_hint", {}, "Stitch generated scene video clips into one MP4 movie via FFmpeg")}
                  >
                    {#if isStitchingStory}
                      ⏳ {$_("krea_story_stitching", {}, "Stitching...")}
                    {:else}
                      🎞️ {$_("krea_story_stitch_btn", { count: storyScenes.filter((s) => s.video_name || s.video_path).length }, `Stitch (${storyScenes.filter((s) => s.video_name || s.video_path).length})`)}
                    {/if}
                  </button>
                {/if}
                <button
                  type="button"
                  class="story-util-btn"
                  disabled={isExportingStory}
                  on:click={() => exportStoryPack(false)}
                  title={$_("krea_story_zip_hint", {}, "Download ZIP archive with all frames and Story.md")}
                >
                  {isExportingStory ? "📦..." : "📦 ZIP"}
                </button>
                {#if canPublishCivitai}
                  <button
                    type="button"
                    class="story-util-btn civitai"
                    disabled={isPublishingCivitai}
                    on:click={openPublishStoryToCivitai}
                    title={$_("krea_story_civitai_direct_hint", {}, "Publish shot frames and story text directly to CivitAI")}
                  >
                    🚀 {$_("krea_story_to_civitai", {}, "Publish")}
                  </button>
                {/if}
              </div>
            </div>
          {/if}
        </div>
      {/if}
    </aside>
  {/if}
  </div>

  <!-- Modal: Manual Create/Edit Persona -->
  {#if showPersonaModal}
    <div class="modal-backdrop" on:click={() => closePersonaModal(false)}>
      <!-- svelte-ignore a11y-click-events-have-key-events -->
      <!-- svelte-ignore a11y-no-static-element-interactions -->
      <div class="persona-modal-card" on:click|stopPropagation>
        <div class="modal-header">
          <h3>{editingPersonaId ? $_("krea_edit_persona", {}, "Редактировать персону") : $_("krea_new_persona", {}, "Новая персона")}</h3>
          <button class="modal-close-btn" on:click={() => closePersonaModal(false)}>✕</button>
        </div>

        <div class="persona-modal-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            class="persona-modal-tab"
            class:active={personaModalTab === "profile"}
            aria-selected={personaModalTab === "profile"}
            on:click={() => (personaModalTab = "profile")}
          >
            <span class="persona-step-num">1</span> ✨ {$_("wizard_step_look", {}, "Look & LoRA")}
          </button>
          <button
            type="button"
            role="tab"
            class="persona-modal-tab"
            class:active={personaModalTab === "lore"}
            aria-selected={personaModalTab === "lore"}
            on:click={() => (personaModalTab = "lore")}
          >
            <span class="persona-step-num">2</span> 🧠 {$_("krea_persona_tab_lore", {}, "Характер и лор")}
            {#if personaFormPersonality.trim()}
              <span class="persona-tab-dot"></span>
            {/if}
          </button>
          <button
            type="button"
            role="tab"
            class="persona-modal-tab"
            class:active={personaModalTab === "render"}
            aria-selected={personaModalTab === "render"}
            on:click={() => (personaModalTab = "render")}
          >
            <span class="persona-step-num">3</span> 🎨 {$_("krea_persona_tab_render", {}, "Стиль и LoRA")}
            {#if personaFormPresetEnabled}
              <span class="persona-tab-dot"></span>
            {/if}
          </button>
          {#if isNodeOwner}
            <button
              type="button"
              role="tab"
              class="persona-modal-tab"
              class:active={personaModalTab === "voice"}
              aria-selected={personaModalTab === "voice"}
              on:click={() => (personaModalTab = "voice")}
            >
              <span class="persona-step-num">4</span> 🎙️ {$_("krea_persona_tab_voice", {}, "Голос")}
            </button>
          {/if}
        </div>

        <div class="modal-body">
          {#if personaModalTab === "profile"}
            <!-- Visual 1-click Character / LoRA Picker -->
            <div class="modal-field">
              <div class="modal-label-row">
                <span class="wizard-pick-label">{$_("wizard_pick_lora_hint", {}, "Pick a LoRA character (1-click autofill) or customize below:")}</span>
                {#if canImportCivitaiLoras}
                  <button
                    type="button"
                    class="civitai-add-inline-btn"
                    on:click={() => openCivitaiLoraModal("character", "persona_form")}
                  >
                    {$_("krea_civitai_add_char_btn", {}, "+ Add from CivitAI")}
                  </button>
                {/if}
              </div>
              <div class="wizard-lora-strip">
                {#each aiArchetypes as arch (arch.id)}
                  {@const isPicked = avatarGenArchetype === arch.id || personaFormArchetypes.includes(arch.id)}
                  <button
                    type="button"
                    class="wizard-lora-card"
                    class:selected={isPicked}
                    on:click={() => pickPersonaWizardArchetype(arch)}
                    title={arch.hint || arch.rawName}
                  >
                    {#if arch.image_url}
                      <img src={arch.image_url} alt={arch.rawName} class="wizard-lora-thumb" loading="lazy" />
                    {:else}
                      <div class="wizard-lora-thumb-fallback">{arch.icon || "✨"}</div>
                    {/if}
                    <span class="wizard-lora-name">{arch.rawName}</span>
                    {#if isPicked}
                      <span class="wizard-lora-check">✓</span>
                    {/if}
                  </button>
                {/each}
              </div>
            </div>

            <div class="wizard-identity-row">
              <div class="avatar-preview-container wizard-avatar-box">
                {#if isGeneratingAvatar}
                  <div class="avatar-loading-box">
                    <span class="avatar-spinner">⏳</span>
                    <span>{canShowStudioTab && !isSdxlModel(sliders.base_model) ? "Krea 2..." : $_("krea_creating", {}, "Создание...")}</span>
                  </div>
                {:else if personaFormAvatarPreview}
                  <img src={personaFormAvatarPreview} alt="Avatar" class="avatar-preview-box" />
                {:else}
                  <div class="avatar-empty-box">👤</div>
                {/if}
              </div>

              <div class="wizard-identity-fields">
                <div class="persona-modal-row-2">
                  <div class="modal-field">
                    <label for="p-name">{$_("krea_persona_name", {}, "Имя персоны:")}</label>
                    <input
                      id="p-name"
                      type="text"
                      placeholder={$_("krea_persona_name_placeholder", {}, "например: Ника, Кира, Alex...")}
                      bind:value={personaFormName}
                      class="modal-input"
                    />
                  </div>
                  <div class="modal-field">
                    <label for="p-title">{$_("krea_persona_role", {}, "Амплуа / Роль:")}</label>
                    <input
                      id="p-title"
                      type="text"
                      placeholder={$_("krea_persona_role_placeholder", {}, "например: Фотомодель, Муза, Tech Lead...")}
                      bind:value={personaFormTitle}
                      class="modal-input"
                    />
                  </div>
                </div>

                <div class="wizard-avatar-btns">
                  <button
                    type="button"
                    class="generate-avatar-btn"
                    disabled={isGeneratingAvatar || (!personaFormPrompt.trim() && avatarGenArchetype === "prompt")}
                    on:click={generateAvatarForPersona}
                  >
                    {#if isGeneratingAvatar}
                      ⏳ {$_("krea_creating", {}, "Создание...")}
                    {:else}
                      ✨ {$_("krea_generate_btn", {}, "Сгенерировать")}
                    {/if}
                  </button>
                  <label class="wizard-upload-btn" for="p-avatar">
                    📁 {$_("krea_upload_photo_short", {}, "Фото")}
                    <input
                      id="p-avatar"
                      type="file"
                      accept="image/png,image/jpeg,image/webp"
                      on:change={handleAvatarUpload}
                      class="wizard-file-hidden"
                      disabled={isGeneratingAvatar || isAnalyzingFace}
                    />
                  </label>
                  {#if personaFormAvatarPreview}
                    <button
                      type="button"
                      class="vision-inline-link"
                      disabled={isAnalyzingFace}
                      on:click={() => analyzeFaceForPassport(personaFormAvatarData || personaFormAvatarPreview)}
                    >
                      {#if isAnalyzingFace}
                        ⏳ {$_("krea_analyzing_face", {}, "Анализируем...")}
                      {:else}
                        🔍 {$_("krea_autofill_photo", {}, "Заполнить по фото")}
                      {/if}
                    </button>
                  {/if}
                </div>
                {#if avatarGenError}
                  <div class="persona-inline-error" role="alert">{avatarGenError}</div>
                {/if}
              </div>
            </div>

            <details class="wizard-details" open={showPassportDetails || !personaFormPrompt.trim()}>
              <summary class="wizard-details-summary">
                <span>📝 {$_("wizard_passport_details", {}, "Appearance description (Verbal passport)")}</span>
                {#if personaFormPrompt.trim()}
                  <span class="wizard-details-ok">✓</span>
                {/if}
              </summary>
              <div class="wizard-details-body">
                <textarea
                  id="p-prompt"
                  rows="3"
                  placeholder={$_("krea_persona_prompt_placeholder", {}, "детальное словесное описание внешности для фиксации лица во всех генерациях...")}
                  bind:value={personaFormPrompt}
                  class="modal-textarea"
                ></textarea>
                <span class="field-hint">{$_("krea_passport_hint", {}, "Фиксирует внешность персонажа во всех генерациях. Фотография лица анализируется Vision-нейросетью для извлечения черт.")}</span>
              </div>
            </details>
          {:else if personaModalTab === "lore"}
            <PersonaLoreBuilder
              bind:personality={personaFormPersonality}
              bind:traits={personaFormLoreTraits}
              personaName={personaFormName}
              personaTitle={personaFormTitle}
              lightTheme={!isDarkTheme}
              on:suggestTitle={(e) => {
                if (!personaFormTitle.trim() && e.detail) personaFormTitle = e.detail;
              }}
            />
          {:else if personaModalTab === "voice" && isNodeOwner}
            <div class="modal-field persona-voice-section">
              <div class="persona-voice-header">
                <span class="persona-voice-title">🎙️ {$_("krea_persona_voice_section", {}, "Голос персоны (звонки и озвучка)")}</span>
                {#if isLoadingNodeVoices}
                  <span class="persona-voice-badge">{$_("loading", {}, "Загрузка...")}</span>
                {/if}
              </div>

              <div class="persona-voice-field">
                <label for="p-voice-engine" class="persona-voice-sublabel">{$_("krea_persona_voice_engine", {}, "Движок речи:")}</label>
                <select
                  id="p-voice-engine"
                  bind:value={personaFormVoiceEngine}
                  on:change={() => { voiceDeleteConfirm = false; stopVoicePreview(); }}
                  class="select-styled modal-input persona-voice-select-full"
                >
                  <option value="direct_chatterbox">Ollama + Chatterbox Turbo (EN · laughs/sighs)</option>
                  <option value="direct_silero_ru">Ollama + Silero v5 (RU · ultra-fast)</option>
                  <option value="direct_qwen3_tts">Ollama + Qwen3-TTS 0.6B (RU / 10 langs)</option>
                  <option value="direct_chatterbox_ml">Ollama + Chatterbox Multilingual (RU / 23 langs)</option>
                  <option value="direct">Ollama + Kokoro 82M (ultra-fast)</option>
                  <option value="personaplex">PersonaPlex 4-bit</option>
                </select>
              </div>

              <div class="persona-voice-grid">
                <div class="persona-voice-col">
                  <label for="p-voice-lang" class="persona-voice-sublabel">{$_("krea_persona_voice_lang", {}, "Язык речи:")}</label>
                  <select
                    id="p-voice-lang"
                    bind:value={personaFormVoiceLanguage}
                    class="select-styled modal-input persona-voice-select-full"
                  >
                    <option value="auto">Auto-detect</option>
                    <option value="ru">Русский (RU)</option>
                    <option value="en">English (EN)</option>
                    <option value="de">Deutsch (DE)</option>
                    <option value="it">Italiano (IT)</option>
                    <option value="fr">Français (FR)</option>
                    <option value="es">Español (ES)</option>
                  </select>
                </div>

                <div class="persona-voice-col">
                  <label for="p-voice-select" class="persona-voice-sublabel">{$_("krea_persona_voice_select", {}, "Голос:")}</label>
                  <div class="persona-voice-select-row">
                    <select
                      id="p-voice-select"
                      value={activePersonaVoiceId}
                      on:change={(e) => handleActivePersonaVoiceChange(e.currentTarget.value)}
                      class="select-styled modal-input persona-voice-select-full"
                    >
                      {#if personaVoiceOptionsForEngine.length === 0}
                        <option value={activePersonaVoiceId}>{activePersonaVoiceId || "default"}</option>
                      {:else}
                        {#each personaVoiceOptionsForEngine as v (v.id)}
                          <option value={v.id}>{v.name}</option>
                        {/each}
                      {/if}
                    </select>
                    {#if canDeleteSelectedVoice}
                      {#if voiceDeleteConfirm}
                        <button
                          type="button"
                          class="persona-voice-mini-btn danger"
                          on:click={confirmDeleteSelectedVoice}
                        >
                          {$_("confirm_delete", {}, "Удалить?")}
                        </button>
                        <button
                          type="button"
                          class="persona-voice-mini-btn"
                          on:click={() => (voiceDeleteConfirm = false)}
                        >
                          ✕
                        </button>
                      {:else}
                        <button
                          type="button"
                          class="persona-voice-mini-btn danger"
                          title={$_("krea_persona_voice_delete", {}, "Удалить пользовательский голос")}
                          on:click={() => (voiceDeleteConfirm = true)}
                        >
                          🗑
                        </button>
                      {/if}
                    {/if}
                  </div>
                </div>
              </div>

              <div class="persona-voice-actions">
                <input
                  type="file"
                  accept="audio/*,.wav,.mp3,.ogg,.m4a,.webm,.flac"
                  bind:this={voiceFileInputEl}
                  on:change={handleVoiceSampleUpload}
                  style="display: none;"
                />
                <button
                  type="button"
                  class="persona-voice-action-btn"
                  disabled={isUploadingVoice}
                  on:click={() => voiceFileInputEl && voiceFileInputEl.click()}
                >
                  {#if isUploadingVoice}
                    ⏳ {$_("krea_persona_voice_uploading", {}, "Загрузка...")}
                  {:else}
                    ⬆️ {$_("krea_persona_voice_upload", {}, "Загрузить образец голоса")}
                  {/if}
                </button>
                <button
                  type="button"
                  class="persona-voice-action-btn preview"
                  class:active={isPreviewingVoice}
                  on:click={togglePreviewPersonaVoice}
                >
                  {#if isPreviewingVoice}
                    ⏹ {$_("krea_persona_voice_stop", {}, "Остановить")}
                  {:else}
                    ▶ {$_("krea_persona_voice_preview", {}, "Прослушать")}
                  {/if}
                </button>
              </div>

              {#if voiceStatusMsg}
                <div class="persona-voice-status {voiceStatusType}">{voiceStatusMsg}</div>
              {/if}
              <span class="field-hint">{$_("krea_persona_voice_upload_hint", {}, "Загрузите чистую запись голоса (5–15 сек, WAV/MP3/OGG/M4A) для zero-shot клонирования в Chatterbox. Доступно только владельцу ноды.")}</span>
            </div>
          {:else if personaModalTab === "render"}
            <div class="modal-field persona-render-section">
              <div class="modal-label-row" style="align-items: center; justify-content: space-between; display: flex; gap: 8px; flex-wrap: wrap;">
                <label style="display: inline-flex; align-items: center; gap: 8px; margin: 0; cursor: pointer;">
                  <input type="checkbox" bind:checked={personaFormPresetEnabled} />
                  <span>🎛️ {$_("krea_persona_native_preset", {}, "Закрепить родную модель и веса LoRA за персоной")}</span>
                </label>
                <button
                  type="button"
                  class="vision-inline-link"
                  on:click={captureStudioSettingsIntoPersonaForm}
                >
                  📥 {$_("krea_capture_studio_settings", {}, "Взять текущие из Студии")}
                </button>
              </div>
              {#if personaFormPresetEnabled}
                <div style="margin-top: 10px; display: flex; flex-direction: column; gap: 9px;">
                  <div class="persona-modal-row-2" style="align-items: end;">
                    <div style="min-width: 0;">
                      <label for="p-base-model" style="display: block; font-size: 11.5px; opacity: 0.85; margin-bottom: 4px;">{$_("krea_base_engine", {}, "Базовая модель:")}</label>
                      <select id="p-base-model" bind:value={personaFormBaseModel} class="select-styled modal-input persona-voice-select-full">
                        <option value="sdxl_realistic">⚡ Express · Realistic</option>
                        <option value="sdxl_perfect">⚡ Express · Perfect</option>
                        <option value="sdxl_fantasy">⚡ Express · Fantasy</option>
                        <option value="sdxl_tooned">⚡ Express · Tooned</option>
                        {#if canShowStudioTab}
                          <option value="realism">🎬 Studio · Krea 2 Realism</option>
                          <option value="semi_realism">🎬 Studio · Muse Semi-Realism</option>
                          <option value="anima">🎬 Studio · Anima Aesthetic 2D</option>
                        {/if}
                      </select>
                    </div>
                    <div style="display: flex; align-items: center; min-height: 38px;">
                      <label style="display: inline-flex; align-items: center; gap: 7px; font-size: 12px; cursor: pointer; margin: 0;">
                        <input type="checkbox" bind:checked={personaFormUseFaceRef} style="margin: 0;" />
                        <span>📸 {$_("krea_persona_face_lock", {}, "Face Lock from avatar")}</span>
                      </label>
                    </div>
                  </div>

                  <div class="persona-combo-wrap">
                    <div class="persona-combo-header">
                      <span style="font-size: 11.5px; opacity: 0.85;">{$_("krea_persona_archetypes", {}, "Characters (LoRA):")}</span>
                      {#if canImportCivitaiLoras}
                        <button
                          type="button"
                          class="civitai-add-inline-btn"
                          on:click={() => openCivitaiLoraModal("character", "persona_form")}
                        >
                          {$_("krea_civitai_add_char_btn", {}, "+ Add Character from CivitAI")}
                        </button>
                      {/if}
                    </div>
                    <button
                      type="button"
                      class="persona-combo-trigger"
                      class:open={personaLoraDropdownOpen === "character"}
                      on:click={() => (personaLoraDropdownOpen = personaLoraDropdownOpen === "character" ? null : "character")}
                    >
                      <div class="persona-combo-tags">
                        {#if personaFormArchetypes.length === 0}
                          <span class="persona-combo-placeholder">{$_("none", {}, "None")}</span>
                        {:else}
                          {#each personaFormArchetypes as aid (aid)}
                            {@const arch = personaModalArchetypes.find((a) => a.id === aid)}
                            <span class="persona-combo-tag">
                              {#if arch?.image_url}
                                <img src={arch.image_url} alt="" class="persona-combo-tag-thumb" />
                              {:else if arch?.icon}
                                <span>{arch.icon}</span>
                              {/if}
                              <span class="persona-combo-tag-name">{arch?.name || aid}</span>
                              <!-- svelte-ignore a11y-click-events-have-key-events -->
                              <!-- svelte-ignore a11y-no-static-element-interactions -->
                              <span
                                class="persona-combo-tag-rm"
                                on:click|stopPropagation={() => togglePersonaFormArchetype(aid)}
                              >×</span>
                            </span>
                          {/each}
                        {/if}
                      </div>
                      <span class="persona-combo-caret">▾</span>
                    </button>
                    {#if personaLoraDropdownOpen === "character"}
                      <div class="persona-combo-menu">
                        {#each personaModalArchetypes as arch (arch.id)}
                          {@const isSel = personaFormArchetypes.includes(arch.id)}
                          <button
                            type="button"
                            class="persona-combo-item"
                            class:active={isSel}
                            on:click={() => togglePersonaFormArchetype(arch.id)}
                          >
                            <span class="persona-combo-check">{isSel ? "✓" : ""}</span>
                            {#if arch.image_url}
                              <img src={arch.image_url} alt="" class="persona-combo-item-thumb" loading="lazy" />
                            {:else if arch.icon}
                              <span class="persona-combo-item-icon">{arch.icon}</span>
                            {/if}
                            <span class="persona-combo-item-name" title={arch.name}>{arch.name}</span>
                          </button>
                        {/each}
                      </div>
                    {/if}
                    {#each personaFormArchetypes as aid (aid)}
                      {@const arch = personaModalArchetypes.find((a) => a.id === aid)}
                      <div class="persona-combo-weight-row">
                        <span class="persona-combo-weight-label" title={arch?.name || aid}>{arch?.name || aid}</span>
                        <input
                          type="range"
                          min="0.1"
                          max="1.4"
                          step="0.05"
                          value={personaFormArchetypeWeights[aid] ?? 0.8}
                          on:input={(ev) => { personaFormArchetypeWeights = { ...personaFormArchetypeWeights, [aid]: parseFloat(ev.target.value) }; }}
                          style="flex: 1;"
                        />
                        <span class="persona-combo-weight-val">{(personaFormArchetypeWeights[aid] ?? 0.8).toFixed(2)}</span>
                      </div>
                    {/each}
                  </div>

                  <div class="persona-combo-wrap">
                    <div class="persona-combo-header">
                      <span style="font-size: 11.5px; opacity: 0.85;">{$_("krea_persona_styles", {}, "Style / Concept LoRAs (optional):")}</span>
                      {#if canImportCivitaiLoras}
                        <button
                          type="button"
                          class="civitai-add-inline-btn"
                          on:click={() => openCivitaiLoraModal("style", "persona_form")}
                        >
                          {$_("krea_civitai_add_style_short", {}, "+ Add Style from CivitAI")}
                        </button>
                      {/if}
                    </div>
                    <button
                      type="button"
                      class="persona-combo-trigger"
                      class:open={personaLoraDropdownOpen === "style"}
                      on:click={() => (personaLoraDropdownOpen = personaLoraDropdownOpen === "style" ? null : "style")}
                    >
                      <div class="persona-combo-tags">
                        {#if personaFormStyles.length === 0}
                          <span class="persona-combo-placeholder">{$_("none", {}, "None")}</span>
                        {:else}
                          {#each personaFormStyles as sid (sid)}
                            {@const st = personaModalStyles.find((s) => s.id === sid)}
                            <span class="persona-combo-tag">
                              {#if st?.image_url}
                                <img src={st.image_url} alt="" class="persona-combo-tag-thumb" />
                              {:else if st?.icon}
                                <span>{st.icon}</span>
                              {/if}
                              <span class="persona-combo-tag-name">{st?.name || sid}</span>
                              <!-- svelte-ignore a11y-click-events-have-key-events -->
                              <!-- svelte-ignore a11y-no-static-element-interactions -->
                              <span
                                class="persona-combo-tag-rm"
                                on:click|stopPropagation={() => togglePersonaFormStyle(sid)}
                              >×</span>
                            </span>
                          {/each}
                        {/if}
                      </div>
                      <span class="persona-combo-caret">▾</span>
                    </button>
                    {#if personaLoraDropdownOpen === "style"}
                      <div class="persona-combo-menu">
                        {#each personaModalStyles as st (st.id)}
                          {@const isSel = personaFormStyles.includes(st.id)}
                          <button
                            type="button"
                            class="persona-combo-item"
                            class:active={isSel}
                            on:click={() => togglePersonaFormStyle(st.id)}
                          >
                            <span class="persona-combo-check">{isSel ? "✓" : ""}</span>
                            {#if st.image_url}
                              <img src={st.image_url} alt="" class="persona-combo-item-thumb" loading="lazy" />
                            {:else if st.icon}
                              <span class="persona-combo-item-icon">{st.icon}</span>
                            {/if}
                            <span class="persona-combo-item-name" title={st.name}>{st.name}</span>
                          </button>
                        {/each}
                      </div>
                    {/if}
                    {#each personaFormStyles as sid (sid)}
                      {@const st = personaModalStyles.find((s) => s.id === sid)}
                      <div class="persona-combo-weight-row">
                        <span class="persona-combo-weight-label" title={st?.name || sid}>{st?.name || sid}</span>
                        <input
                          type="range"
                          min="0.1"
                          max="1.4"
                          step="0.05"
                          value={personaFormStyleWeights[sid] ?? 0.8}
                          on:input={(ev) => { personaFormStyleWeights = { ...personaFormStyleWeights, [sid]: parseFloat(ev.target.value) }; }}
                          style="flex: 1;"
                        />
                        <span class="persona-combo-weight-val">{(personaFormStyleWeights[sid] ?? 0.8).toFixed(2)}</span>
                      </div>
                    {/each}
                  </div>
                  <span class="field-hint">{$_("krea_persona_native_preset_hint", {}, "When this persona is selected, Studio automatically applies her model and LoRA weights. For a dedicated character LoRA (e.g. Domi), disable Face Lock.")}</span>
                </div>
              {/if}
            </div>

            {#if effectiveCivitaiAccounts.length > 0}
              <div class="modal-field">
                <label for="p-civitai-acc">{$_("civitai_persona_acc_label", {}, "CivitAI publishing account (MCP):")}</label>
                <select id="p-civitai-acc" bind:value={personaFormCivitaiAccount} class="select-styled modal-input persona-voice-select-full">
                  <option value="">{$_("civitai_default_acc", {}, "Default")}</option>
                  {#each effectiveCivitaiAccounts as acc}
                    <option value={acc.id}>{acc.label}</option>
                  {/each}
                </select>
              </div>
            {/if}
          {/if}
        </div>

        <div class="modal-footer">
          {#if personaModalTab === "profile"}
            <button class="cancel-btn" on:click={() => closePersonaModal(false)}>{$_("krea_cancel", {}, "Cancel")}</button>
          {:else}
            <button
              class="cancel-btn"
              on:click={() => (personaModalTab = personaModalTab === "lore" ? "profile" : (personaModalTab === "render" ? "lore" : "render"))}
            >
              ← {$_("wizard_back", {}, "Back")}
            </button>
          {/if}
          <div class="modal-footer-actions">
            {#if personaModalTab === "profile"}
              <button
                class="chat-save-btn"
                disabled={isSavingPersona || !personaFormName.trim() || !personaFormPrompt.trim()}
                on:click={() => savePersona(true)}
              >
                💬 {$_("krea_save_and_chat", {}, "Save & Chat")}
              </button>
              <button
                class="save-btn"
                on:click={() => (personaModalTab = "lore")}
              >
                {$_("wizard_next_lore", {}, "Next: Personality →")}
              </button>
            {:else}
              <button
                class="save-btn"
                disabled={isSavingPersona || !personaFormName.trim() || !personaFormPrompt.trim()}
                on:click={() => savePersona(false)}
              >
                {isSavingPersona ? $_("krea_saving", {}, "Saving...") : $_("krea_save", {}, "Save")}
              </button>
              <button
                class="chat-save-btn wizard-chat-primary"
                disabled={isSavingPersona || !personaFormName.trim() || !personaFormPrompt.trim()}
                on:click={() => savePersona(true)}
              >
                💬 {$_("krea_save_and_chat", {}, "Save & Chat")}
              </button>
            {/if}
          </div>
        </div>
      </div>
    </div>
  {/if}

  <!-- Modal: Direct CivitAI API Publish -->
  {#if showCivitaiPublishModal}
    <!-- svelte-ignore a11y-click-events-have-key-events -->
    <!-- svelte-ignore a11y-no-static-element-interactions -->
    <div class="modal-backdrop" on:click={() => { if (!isPublishingCivitai) showCivitaiPublishModal = false; }}>
      <!-- svelte-ignore a11y-click-events-have-key-events -->
      <!-- svelte-ignore a11y-no-static-element-interactions -->
      <div class="persona-modal-card civitai-publish-modal" on:click|stopPropagation>
        <div class="modal-header">
          <h3>🚀 {$_("civitai_pub_modal_title", {}, "Publish to CivitAI")} {civitaiPubMode === "story" ? $_("civitai_pub_frames_count", { count: civitaiPubItems.length }, `(${civitaiPubItems.length} frames)`) : ""}</h3>
          <button class="modal-close-btn" disabled={isPublishingCivitai} on:click={() => (showCivitaiPublishModal = false)}>✕</button>
        </div>

        <div class="modal-body">
          <div class="modal-field">
            <label for="civ-pub-acc">{$_("civitai_pub_acc_label", {}, "Publishing account (from your MCP keys):")}</label>
            <select id="civ-pub-acc" bind:value={civitaiPubAccountId} class="select-styled modal-input" disabled={isPublishingCivitai}>
              {#each effectiveCivitaiAccounts as acc}
                <option value={acc.id}>{acc.label}</option>
              {/each}
              <option value="custom">{$_("civitai_pub_custom_acc_opt", {}, "➕ Add / use another CivitAI API key...")}</option>
            </select>
          </div>

          {#if civitaiPubAccountId === "custom"}
            <div class="modal-field">
              <label for="civ-pub-tok">{$_("civitai_pub_token_label", {}, "CivitAI API Key (Bearer):")}</label>
              <input
                id="civ-pub-tok"
                type="password"
                placeholder={$_("civitai_pub_token_placeholder", {}, "Paste the API key for your CivitAI account...")}
                bind:value={civitaiPubCustomToken}
                class="modal-input"
                disabled={isPublishingCivitai}
              />
              <label class="civitai-check-row" style="margin-top: 6px;">
                <input type="checkbox" bind:checked={civitaiPubSaveKey} disabled={isPublishingCivitai} />
                <span>{$_("civitai_pub_save_key_check", {}, "Save this account in my MCP keys (encrypted with DID)")}</span>
              </label>
            </div>
          {/if}

          <div class="modal-field">
            <label for="civ-pub-title">{$_("civitai_pub_title_label", {}, "Post title:")}</label>
            <input
              id="civ-pub-title"
              type="text"
              placeholder={$_("civitai_pub_title_placeholder", {}, "Artwork or story title...")}
              bind:value={civitaiPubTitle}
              class="modal-input"
              disabled={isPublishingCivitai}
            />
          </div>

          <div class="modal-field">
            <label for="civ-pub-detail">{$_("civitai_pub_detail_label", {}, "Description / story:")}</label>
            <textarea
              id="civ-pub-detail"
              rows={civitaiPubMode === "story" ? 5 : 3}
              placeholder={$_("civitai_pub_detail_placeholder", {}, "Post caption on CivitAI (optional)...")}
              bind:value={civitaiPubDetail}
              class="modal-textarea"
              disabled={isPublishingCivitai}
            ></textarea>
          </div>

          <div class="modal-field">
            <label for="civ-pub-tags">{$_("civitai_pub_tags_label", {}, "Tags (comma-separated, optional):")}</label>
            <input
              id="civ-pub-tags"
              type="text"
              placeholder={$_("civitai_pub_tags_placeholder", {}, "e.g.: anime, portrait, cyberpunk")}
              bind:value={civitaiPubTags}
              class="modal-input"
              disabled={isPublishingCivitai}
            />
          </div>

          <div class="civitai-pub-toggles">
            <label class="civitai-check-row">
              <input type="checkbox" bind:checked={civitaiPubIncludeMeta} disabled={isPublishingCivitai} />
              <span>{$_("civitai_pub_include_meta", {}, "Attach prompt, checkpoint & LoRAs (for model gallery indexing)")}</span>
            </label>
            <label class="civitai-check-row">
              <input type="checkbox" bind:checked={civitaiPubImmediate} disabled={isPublishingCivitai} />
              <span>{$_("civitai_pub_immediate", {}, "Publish immediately (uncheck to save as draft on your account)")}</span>
            </label>
          </div>

          {#if civitaiPubError}
            <div class="civitai-pub-alert error">⚠️ {civitaiPubError}</div>
          {/if}

          {#if civitaiPubResult}
            <div class="civitai-pub-alert success">
              <div class="civitai-pub-success-head">
                <strong>
                  {civitaiPubResult.published ? $_("civitai_pub_done_live", {}, "✅ Post published!") : $_("civitai_pub_done_draft", {}, "📝 Draft saved!")}
                </strong>
                {#if civitaiPubResult.username}
                  <span class="civitai-user-pill">@{civitaiPubResult.username}</span>
                {/if}
              </div>
              {#if civitaiPubResult.linked_resources && civitaiPubResult.linked_resources.length > 0}
                <div class="civitai-linked-res">
                  {$_("civitai_pub_linked_res", { list: civitaiPubResult.linked_resources.join(" • ") }, `Linked resources: ${civitaiPubResult.linked_resources.join(" • ")}`)}
                </div>
              {/if}
              <div class="civitai-pub-links">
                <a href={civitaiPubResult.post_url} target="_blank" rel="noopener noreferrer" class="civitai-open-post-btn">
                  {$_("civitai_pub_open_btn", {}, "Open on CivitAI ↗")}
                </a>
                {#if civitaiPubResult.published && civitaiPubResult.edit_url}
                  <a href={civitaiPubResult.edit_url} target="_blank" rel="noopener noreferrer" class="civitai-edit-post-link">
                    {$_("krea_persona_edit", {}, "Edit")}
                  </a>
                {/if}
              </div>
            </div>
          {/if}
        </div>

        <div class="modal-footer">
          <button class="cancel-btn" disabled={isPublishingCivitai} on:click={() => (showCivitaiPublishModal = false)}>
            {civitaiPubResult ? $_("krea_done", {}, "Done") : $_("krea_cancel", {}, "Cancel")}
          </button>
          {#if !civitaiPubResult}
            <button
              class="save-btn civitai-submit-btn"
              disabled={isPublishingCivitai}
              on:click={submitCivitaiPublish}
            >
              {#if isPublishingCivitai}
                ⏳ {$_("civitai_pub_uploading", {}, "Uploading to CivitAI...")}
              {:else}
                {civitaiPubImmediate ? $_("civitai_pub_submit_live", {}, "🚀 Publish") : $_("civitai_pub_submit_draft", {}, "📝 Save draft")}
              {/if}
            </button>
          {/if}
        </div>
      </div>
    </div>
  {/if}

  {#if !isMobileClientApp && showPersonalLoraModal}
    <PersonalLoraModal
      open={showPersonalLoraModal}
      {httpDrive}
      {omdKey}
      {isDarkTheme}
      defaultTab={personalLoraDefaultTab}
      on:close={() => { showPersonalLoraModal = false; refreshPersonalLoraSummary(); }}
      on:updated={() => { checkKreaStatus(true); refreshPersonalLoraSummary(); }}
      on:select={(e) => {
        const pid = e.detail && e.detail.presetId;
        checkKreaStatus(true);
        refreshPersonalLoraSummary();
        if (pid) {
          sliders = { ...sliders, archetypes: [pid], archetype: pid };
          saveLocalSliders(sliders);
          activeTab = "gallery";
        }
        showPersonalLoraModal = false;
      }}
    />
  {/if}

  {#if reportStudioItem}
    <ReportContentModal
      open={true}
      {isDarkTheme}
      {httpDrive}
      kind={reportStudioItem.kind || (reportStudioItem.isVideo ? "video" : "image")}
      messageId={reportStudioItem.messageId || ""}
      contentExcerpt={reportStudioItem.contentExcerpt || ""}
      prompt={reportStudioItem.prompt || reportStudioItem.title || ""}
      itemPath={reportStudioItem.path || ""}
      model={reportStudioItem.model || ""}
      on:close={() => { reportStudioItem = null; }}
    />
  {/if}

  <ShareStoryModal
    show={showKreaShareStoryModal}
    {isDarkTheme}
    items={kreaShareStoryItems}
    albumTitle={kreaShareStoryTitle}
    explicitParentFolderId={`/${activeDevSegment || getDevSegment()}${getTargetFolder()}`.replace(/\/+/g, "/")}
    isCreations={true}
    targetDevice={resolveDevice()}
    storageDevice={resolveDevice()}
    deviceDrive={getTargetDrive()}
    {httpDrive}
    {defaultStorage}
    {omdKey}
    on:close={() => (showKreaShareStoryModal = false)}
    on:story-created={(e) => {
      const sub = e?.detail?.subfolderName;
      if (sub && !storyFolders.includes(sub)) {
        storyFolders = [...storyFolders, sub].sort();
      }
    }}
    on:open-story={(e) => {
      const sub = e?.detail?.subfolderName;
      if (sub) {
        setKreaGalleryMode("timeline");
        selectStorySubfolder(sub);
      }
    }}
    on:share-folder={(e) => {
      const sub = e?.detail?.subfolderName;
      if (sub) shareKreaStoryFolder(sub);
    }}
    on:publish-civitai={(e) => {
      const sub = e?.detail?.subfolderName;
      if (sub) openPublishStoryFolderToCivitai(sub);
    }}
  />

  <!-- Modal: AI Persona Factory (Scenario A + B combined) -->
  {#if showAiFactoryModal}
    <div class="modal-backdrop" on:click={() => (showAiFactoryModal = false)}>
      <!-- svelte-ignore a11y-click-events-have-key-events -->
      <!-- svelte-ignore a11y-no-static-element-interactions -->
      <div class="persona-modal-card ai-factory-modal" on:click|stopPropagation>
        <div class="modal-header">
          <div class="ai-factory-title">
            <span class="ai-icon">✨</span>
            <h3>{$_("krea_factory_title", {}, "AI Фабрика персон")}</h3>
          </div>
          <button class="modal-close-btn" on:click={() => (showAiFactoryModal = false)}>✕</button>
        </div>

        <div class="modal-body">
          <div class="modal-field">
            <div class="factory-section-head">
              <label style="margin: 0;">{$_("krea_select_archetype", {}, "Character:")}</label>
              {#if canImportCivitaiLoras}
                <button
                  type="button"
                  class="civitai-add-inline-btn"
                  on:click={() => openCivitaiLoraModal("character", "factory")}
                >
                  {$_("krea_civitai_add_char_btn", {}, "+ Add Character from CivitAI")}
                </button>
              {/if}
            </div>
            <div class="archetype-grid visual-lora-grid">
              {#each aiArchetypes as arch}
                <button
                  type="button"
                  class="archetype-card visual-arch-card"
                  class:active={aiFactoryArchetype === arch.id}
                  on:click={() => (aiFactoryArchetype = arch.id)}
                >
                  {#if arch.image_url}
                    <img src={arch.image_url} alt="" class="factory-lora-thumb" loading="lazy" />
                  {/if}
                  <div class="factory-lora-meta">
                    <span class="arch-name">{arch.name}</span>
                    <span class="arch-hint">{arch.hint}</span>
                  </div>
                </button>
              {/each}
              {#if canImportCivitaiLoras}
                <button
                  type="button"
                  class="archetype-card add-civitai-factory-card"
                  on:click={() => openCivitaiLoraModal("character", "factory")}
                >
                  <span class="add-plus-circle">+</span>
                  <span class="arch-name">{$_("krea_civitai_add_card_title", {}, "Add from CivitAI")}</span>
                  <span class="arch-hint">{currentBaseCategory === "zit" ? "Z-Image Turbo LoRAs" : (currentBaseCategory === "anima" ? "Anima LoRAs" : (currentBaseCategory === "krea2" ? "Krea 2 LoRAs" : $_("krea_civitai_add_card_hint", {}, "Browse SDXL character LoRAs")))}</span>
                </button>
              {/if}
            </div>
          </div>

          {#if aiStyles.length > 0}
            <div class="modal-field">
              <div class="factory-section-head">
                <label style="margin: 0;">{$_("krea_persona_styles", {}, "Style / Concept LoRAs (optional):")}</label>
                {#if canImportCivitaiLoras}
                  <button
                    type="button"
                    class="civitai-add-inline-btn"
                    on:click={() => openCivitaiLoraModal("style", "factory")}
                  >
                    {$_("krea_civitai_add_style_short", {}, "+ Add Style from CivitAI")}
                  </button>
                {/if}
              </div>
              <div class="persona-lora-chip-grid">
                {#each aiStyles as st}
                  <button
                    type="button"
                    class="persona-lora-chip-btn"
                    class:active={aiFactoryStyles.includes(st.id)}
                    on:click={() => toggleAiFactoryStyle(st.id)}
                  >
                    {#if st.image_url}
                      <img src={st.image_url} alt="" class="persona-chip-thumb" loading="lazy" />
                    {/if}
                    <span>{st.name}</span>
                  </button>
                {/each}
              </div>
            </div>
          {/if}

          {#if aiFactoryError}
            <div class="persona-inline-error" role="alert">{aiFactoryError}</div>
          {/if}

          <div class="ai-factory-action-row">
            <button
              class="generate-ai-persona-btn"
              class:busy={isGeneratingAiPersona}
              disabled={isGeneratingAiPersona}
              on:click={generateAiPersona}
            >
              {#if isGeneratingAiPersona}
                <div class="spinner"></div>
                <span>{$_("krea_creating", {}, "Generating portrait...")}</span>
              {:else}
                <span>🎲 {$_("krea_factory_generate_btn", {}, "Сгенерировать паспорт и портрет")}</span>
              {/if}
            </button>
          </div>

          <!-- Generated Persona Preview -->
          {#if generatedAiPersona}
            <div class="generated-persona-card" in:fade={{ duration: 150 }}>
              <div class="gen-avatar-col">
                {#if generatedAiPersona.avatar}
                  <img src={generatedAiPersona.avatar} alt="Avatar" class="gen-avatar-img" />
                {:else}
                  <div class="gen-avatar-empty">👤</div>
                {/if}
              </div>
              <div class="gen-info-col">
                <div class="gen-field">
                  <span class="gen-label">{$_("krea_name_label", {}, "Имя:")}</span>
                  <input type="text" bind:value={generatedAiPersona.name} class="modal-input small" />
                </div>
                <div class="gen-field">
                  <span class="gen-label">{$_("krea_role_label", {}, "Роль:")}</span>
                  <input type="text" bind:value={generatedAiPersona.title} class="modal-input small" />
                </div>
                <div class="gen-field">
                  <span class="gen-label">{$_("krea_verbal_passport", {}, "Словесный паспорт:")}</span>
                  <textarea rows="3" bind:value={generatedAiPersona.prompt} class="modal-textarea small"></textarea>
                </div>
              </div>
            </div>
          {/if}
        </div>

        <div class="modal-footer">
          <button class="cancel-btn" on:click={() => (showAiFactoryModal = false)}>{$_("krea_close", {}, "Закрыть")}</button>
          {#if generatedAiPersona}
            <div class="modal-footer-actions">
              <button class="chat-save-btn" on:click={() => saveAiGeneratedPersona(true)}>
                💬 {$_("krea_save_and_chat", {}, "Сохранить и в чат")}
              </button>
              <button class="save-btn" on:click={() => saveAiGeneratedPersona(false)}>
                💾 {$_("krea_save_to_personas", {}, "Сохранить в мои персоны")}
              </button>
            </div>
          {/if}
        </div>
      </div>
    </div>
  {/if}

  <!-- Modal: CivitAI LoRA Browser (Characters & Styles/Concepts) -->
  {#if showCivitaiLoraModal && canImportCivitaiLoras}
    <!-- svelte-ignore a11y-click-events-have-key-events -->
    <!-- svelte-ignore a11y-no-static-element-interactions -->
    <div class="modal-backdrop" on:click={() => { showCivitaiSortMenu = false; showCivitaiLoraModal = false; }}>
      <!-- svelte-ignore a11y-click-events-have-key-events -->
      <!-- svelte-ignore a11y-no-static-element-interactions -->
      <div class="persona-modal-card civitai-browser-modal" on:click|stopPropagation={() => (showCivitaiSortMenu = false)}>
        <div class="modal-header">
          <div class="civitai-browser-head-left">
            <h3>{civitaiModalEcosystem === "sdxl" ? $_("krea_civitai_modal_title", {}, "Add SDXL LoRA from CivitAI") : `${civitaiModalEcoLabel} · CivitAI LoRA`}</h3>
            {#if (canShowStudioTab || canShowTurboTab) && studioEngineMode !== "sdxl"}
              <div class="civitai-mode-pills">
                {#if canShowTurboTab}
                  <button
                    type="button"
                    class="civitai-mode-pill"
                    class:active={civitaiModalEcosystem === "zit"}
                    on:click={() => switchCivitaiModalEcosystem("zit")}
                  >
                    ZIT
                  </button>
                {/if}
                {#if canShowStudioTab}
                  <button
                    type="button"
                    class="civitai-mode-pill"
                    class:active={civitaiModalEcosystem === "krea2"}
                    on:click={() => switchCivitaiModalEcosystem("krea2")}
                  >
                    Krea 2
                  </button>
                {/if}
                <button
                  type="button"
                  class="civitai-mode-pill"
                  class:active={civitaiModalEcosystem === "anima"}
                  on:click={() => switchCivitaiModalEcosystem("anima")}
                >
                  Anima
                </button>
              </div>
            {/if}
            <div class="civitai-mode-pills">
              <button
                type="button"
                class="civitai-mode-pill"
                class:active={civitaiModalMode === "character"}
                on:click={() => switchCivitaiModalMode("character")}
              >
                {$_("krea_civitai_tab_characters", {}, "Characters")}
              </button>
              <button
                type="button"
                class="civitai-mode-pill"
                class:active={civitaiModalMode === "style"}
                on:click={() => switchCivitaiModalMode("style")}
              >
                {$_("krea_civitai_tab_styles", {}, "Styles / Concepts")}
              </button>
            </div>
          </div>
          <button class="modal-close-btn" on:click={() => (showCivitaiLoraModal = false)}>✕</button>
        </div>

        <div class="civitai-search-toolbar">
          <input
            type="text"
            class="modal-input civitai-search-input"
            placeholder={civitaiModalMode === "character"
              ? $_("krea_civitai_search_char_ph", {}, "Search character name or paste CivitAI model link / ID...")
              : $_("krea_civitai_search_style_ph", {}, "Search art style, aesthetic, lighting, or paste CivitAI link / ID...")}
            bind:value={civitaiSearchQuery}
            on:keydown={(e) => { if (e.key === "Enter") searchCivitaiCatalog(); }}
          />
          <!-- svelte-ignore a11y-click-events-have-key-events -->
          <!-- svelte-ignore a11y-no-static-element-interactions -->
          <div class="civitai-sort-dropdown" on:click|stopPropagation>
            <button
              type="button"
              class="civitai-sort-trigger"
              class:open={showCivitaiSortMenu}
              aria-haspopup="listbox"
              aria-expanded={showCivitaiSortMenu}
              on:click={() => (showCivitaiSortMenu = !showCivitaiSortMenu)}
            >
              <span class="civitai-sort-label">
                {civitaiSearchSort === "Highest Rated"
                  ? $_("krea_civitai_sort_rated", {}, "Highest Rated")
                  : civitaiSearchSort === "Newest"
                    ? $_("krea_civitai_sort_newest", {}, "Newest")
                    : $_("krea_civitai_sort_downloads", {}, "Most Downloaded")}
              </span>
              <span class="civitai-sort-caret" aria-hidden="true">▾</span>
            </button>
            {#if showCivitaiSortMenu}
              <div class="civitai-sort-menu" role="listbox">
                {#each [
                  { value: "Most Downloaded", label: $_("krea_civitai_sort_downloads", {}, "Most Downloaded") },
                  { value: "Highest Rated", label: $_("krea_civitai_sort_rated", {}, "Highest Rated") },
                  { value: "Newest", label: $_("krea_civitai_sort_newest", {}, "Newest") }
                ] as opt}
                  <button
                    type="button"
                    role="option"
                    aria-selected={civitaiSearchSort === opt.value}
                    class="civitai-sort-option"
                    class:active={civitaiSearchSort === opt.value}
                    on:click={() => {
                      civitaiSearchSort = opt.value;
                      showCivitaiSortMenu = false;
                      searchCivitaiCatalog();
                    }}
                  >
                    <span>{opt.label}</span>
                    {#if civitaiSearchSort === opt.value}
                      <span class="civitai-sort-check">✓</span>
                    {/if}
                  </button>
                {/each}
              </div>
            {/if}
          </div>
          <button
            type="button"
            class="save-btn civitai-search-go-btn"
            disabled={isSearchingCivitaiLoras}
            on:click={searchCivitaiCatalog}
          >
            {isSearchingCivitaiLoras ? "..." : $_("krea_civitai_search_btn", {}, "Search")}
          </button>
        </div>

        <div class="modal-body civitai-browser-body">
          {#if isSearchingCivitaiLoras}
            <div class="civitai-browser-empty">
              <div class="spinner"></div>
              <span>{civitaiModalEcosystem === "sdxl" ? $_("krea_civitai_searching", {}, "Searching SDXL-compatible CivitAI LoRAs...") : `Searching ${civitaiModalEcoLabel} CivitAI LoRAs...`}</span>
            </div>
          {:else if civitaiSearchError}
            <div class="civitai-browser-empty">
              <span>{$_("krea_civitai_error", { error: civitaiSearchError }, `Could not query CivitAI: ${civitaiSearchError}`)}</span>
            </div>
          {:else if civitaiSearchResults.length === 0}
            <div class="civitai-browser-empty">
              <span>{civitaiModalEcosystem === "sdxl" ? $_("krea_civitai_empty", {}, "No matching SDXL LoRAs (under 400 MB) found. Try another keyword or paste a CivitAI link.") : `No matching ${civitaiModalEcoLabel} LoRAs found. Try another keyword or paste a CivitAI link.`}</span>
            </div>
          {:else}
            <div class="civitai-results-grid">
              {#each civitaiSearchResults as item (item.id)}
                {@const alreadyAdded = isCustomLoraAdded(item.id)}
                <div class="civitai-lora-card" class:added={alreadyAdded}>
                  <div class="civitai-card-media">
                    {#if item.image_url}
                      <img src={item.image_url} alt={item.name} loading="lazy" />
                    {/if}
                    <span class="civitai-card-base">{item.base_model.replace(" 1.0", "")}</span>
                    <span class="civitai-card-size">{Math.round(item.size_mb)} MB</span>
                  </div>
                  <div class="civitai-card-info">
                    <div class="civitai-card-title" title={item.name}>{item.name}</div>
                    {#if item.trained_words && item.trained_words.length > 0}
                      <div class="civitai-card-trigger" title={item.trained_words.join(", ")}>
                        {$_("krea_civitai_trigger", {}, "Trigger")}: {item.trained_words[0]}
                      </div>
                    {:else}
                      <div class="civitai-card-trigger muted">{$_("krea_civitai_no_trigger", {}, "No trigger word needed")}</div>
                    {/if}
                    <div class="civitai-card-actions">
                      {#if item.url}
                        <a href={item.url} target="_blank" rel="noopener noreferrer" class="civitai-ext-link" title={$_("krea_civitai_open_link", {}, "View on CivitAI")}>↗</a>
                      {/if}
                      <button
                        type="button"
                        class="civitai-pick-btn"
                        class:added={alreadyAdded}
                        on:click={() => addCustomCivitaiLora(item)}
                      >
                        {alreadyAdded ? $_("krea_civitai_select_btn", {}, "✓ Select") : $_("krea_civitai_add_select_btn", {}, "+ Add & Select")}
                      </button>
                    </div>
                  </div>
                </div>
              {/each}
            </div>
          {/if}
        </div>
      </div>
    </div>
  {/if}

  <!-- Delete Confirmation Modal (Native OMD Style) -->
  {#if deleteConfirmTarget}
    <!-- svelte-ignore a11y-click-events-have-key-events -->
    <!-- svelte-ignore a11y-no-static-element-interactions -->
    <div
      class="confirm-modal-overlay"
      transition:fade={{ duration: 150 }}
      on:click|self={() => (deleteConfirmTarget = null)}
    >
      <div class="confirm-modal-box" transition:fly={{ y: 20, duration: 200 }}>
        <div class="confirm-modal-header">
          <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="#f85149" stroke-width="2" class="confirm-danger-icon">
            <path stroke-linecap="round" stroke-linejoin="round" d="M19 7l-.867 12.142A2 2 0 0116.138 21H7.862a2 2 0 01-1.995-1.858L5 7m5 4v6m4-6v6m1-10V4a1 1 0 00-1-1h-4a1 1 0 00-1 1v3M4 7h16" />
          </svg>
          <h3>{deleteConfirmTarget.title}</h3>
        </div>
        <div class="confirm-modal-body">
          <p>
            {$_("krea_delete_confirm_text", { name: deleteConfirmTarget.name }, `Вы уверены, что хотите удалить «${deleteConfirmTarget.name}»?`)}
          </p>
          {#if deleteConfirmTarget.subtext}
            <p class="confirm-modal-subtext">{deleteConfirmTarget.subtext}</p>
          {/if}
        </div>
        <div class="confirm-modal-actions">
          <button
            class="confirm-btn cancel"
            on:click={() => (deleteConfirmTarget = null)}
            disabled={isDeletingItem}
          >
            {$_("cancel", {}, "Отмена")}
          </button>
          <button
            class="confirm-btn danger"
            on:click={executeConfirmDelete}
            disabled={isDeletingItem}
          >
            {isDeletingItem ? $_("krea_deleting", {}, "Удаление...") : $_("delete", {}, "Удалить")}
          </button>
        </div>
      </div>
    </div>
  {/if}
</div>

<style>
  .krea-studio-root {
    display: flex;
    flex-direction: column;
    height: 100%;
    width: 100%;
    background: var(--bg-primary, #0F0A10);
    color: #F7ECF2;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
    position: relative;
    overflow: hidden;
  }

  /* Header */
  .studio-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    min-height: calc(56px + env(safe-area-inset-top, 0px));
    padding: env(safe-area-inset-top, 0px) 14px 0 14px;
    background: rgba(15, 10, 16, 0.95);
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    backdrop-filter: blur(12px);
    z-index: 20;
    gap: 12px;
    box-sizing: border-box;
  }

  .header-left {
    display: flex;
    align-items: center;
    gap: 12px;
  }

  .sidebar-toggle-btn {
    background: transparent;
    border: none;
    color: #998094;
    cursor: pointer;
    width: 34px;
    height: 34px;
    padding: 0;
    border-radius: 8px;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }

  .sidebar-toggle-btn:hover {
    background: rgba(255, 255, 255, 0.08);
    color: #fff;
  }

  .header-title-row {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .studio-badge {
    font-size: 16px;
    font-weight: 700;
    background: var(--accent-gradient);
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
  }

  .turbo-pill {
    font-size: 11px;
    font-weight: 600;
    background: rgba(167, 139, 250, 0.15);
    color: #c4b5fd;
    border: 1px solid rgba(167, 139, 250, 0.3);
    padding: 2px 7px;
    border-radius: 10px;
  }

  .header-subtitle {
    font-size: 11px;
    color: #998094;
    margin-top: 1px;
  }

  /* Header Tabs */
  .header-tabs {
    display: flex;
    align-items: center;
    background: rgba(255, 255, 255, 0.05);
    padding: 3px;
    border-radius: 20px;
    border: 1px solid rgba(255, 255, 255, 0.08);
    gap: 4px;
  }

  .tab-btn {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 6px 14px;
    border-radius: 16px;
    background: transparent;
    border: none;
    color: #998094;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.2s ease;
  }

  .tab-btn:hover {
    color: #fff;
  }

  .tab-btn.active {
    background: linear-gradient(135deg, #9333EA 0%, #7c3aed 100%);
    color: #ffffff;
    box-shadow: 0 2px 10px rgba(124, 58, 237, 0.35);
  }

  .tab-btn .badge {
    font-size: 10px;
    background: rgba(0, 0, 0, 0.3);
    padding: 1px 6px;
    border-radius: 8px;
  }

  .header-right {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .icon-btn {
    background: transparent;
    border: 1px solid rgba(255, 255, 255, 0.08);
    color: #998094;
    border-radius: 8px;
    width: 32px;
    height: 32px;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: all 0.2s;
  }

  .icon-btn:hover {
    background: rgba(255, 255, 255, 0.08);
    color: #fff;
  }

  .sort-order-btn {
    position: relative;
  }

  .sort-order-btn:hover {
    color: var(--accent-blue, #F472B6);
  }

  .sort-order-btn.is-active {
    color: var(--accent-blue, #F472B6);
    background: color-mix(in srgb, var(--accent) 12%, transparent);
    border-color: color-mix(in srgb, var(--accent) 30%, transparent);
  }

  .icon-btn.spinning svg {
    animation: spin 1s linear infinite;
  }

  @keyframes spin {
    100% { transform: rotate(360deg); }
  }

  /* Main Area */
  .studio-main {
    flex: 1;
    overflow-y: auto;
    padding: 20px 24px calc(var(--composer-h, 220px) + 28px) 24px;
    scroll-padding-bottom: calc(var(--composer-h, 220px) + 28px);
  }

  /* Personas View */
  .personas-section {
    max-width: 1200px;
    margin: 0 auto;
  }

  .section-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 20px;
    gap: 16px;
  }

  .toolbar-actions {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .section-desc h3 {
    margin: 0 0 4px 0;
    font-size: 18px;
    font-weight: 600;
  }

  .section-desc p {
    margin: 0;
    font-size: 13px;
    color: #998094;
  }

  .ai-factory-btn {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 8px 16px;
    border-radius: 8px;
    background: var(--accent-gradient);
    color: #fff;
    border: none;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    box-shadow: 0 4px 12px color-mix(in srgb, var(--accent) 35%, transparent);
    transition: all 0.2s;
  }

  .ai-factory-btn:hover {
    transform: translateY(-1px);
    box-shadow: 0 6px 18px color-mix(in srgb, var(--accent) 50%, transparent);
  }

  .create-persona-btn {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 16px;
    border-radius: 8px;
    background: var(--accent-gradient);
    color: #fff;
    border: none;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    box-shadow: 0 4px 12px color-mix(in srgb, var(--accent) 30%, transparent);
    transition: all 0.2s;
  }

  .create-persona-btn:hover {
    opacity: 0.95;
    transform: translateY(-1px);
  }

  .personas-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
    gap: 18px;
  }

  .persona-card {
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 14px;
    padding: 16px;
    display: flex;
    flex-direction: column;
    gap: 12px;
    cursor: pointer;
    transition: all 0.2s cubic-bezier(0.16, 1, 0.3, 1);
    position: relative;
  }

  .persona-card:hover {
    background: rgba(255, 255, 255, 0.06);
    border-color: rgba(167, 139, 250, 0.3);
    transform: translateY(-2px);
  }

  .persona-card.selected {
    border-color: #8b5cf6;
    background: rgba(139, 92, 246, 0.08);
    box-shadow: 0 0 20px rgba(139, 92, 246, 0.25);
  }

  .persona-avatar-wrap {
    position: relative;
    width: 64px;
    height: 64px;
    border-radius: 50%;
    overflow: hidden;
    background: rgba(255, 255, 255, 0.08);
  }

  .persona-avatar {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }

  .persona-avatar-placeholder {
    width: 100%;
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-weight: 700;
    font-size: 20px;
    color: #c4b5fd;
    background: linear-gradient(135deg, #581C87 0%, #4c1d95 100%);
  }

  .active-check-badge {
    position: absolute;
    bottom: 0;
    right: 0;
    background: #10b981;
    color: #fff;
    width: 20px;
    height: 20px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 11px;
    font-weight: bold;
    border: 2px solid var(--bg-primary, #0F0A10);
  }

  .persona-header-row {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 4px;
  }

  .persona-name {
    font-weight: 700;
    font-size: 16px;
  }

  .persona-title-chip {
    font-size: 11px;
    color: #a78bfa;
    background: rgba(167, 139, 250, 0.12);
    padding: 2px 6px;
    border-radius: 6px;
  }

  .persona-ref-chip {
    font-size: 10px;
    font-weight: 700;
    color: var(--accent-hover);
    background: color-mix(in srgb, var(--accent) 15%, transparent);
    border: 1px solid color-mix(in srgb, var(--accent) 35%, transparent);
    padding: 2px 6px;
    border-radius: 6px;
    display: inline-flex;
    align-items: center;
    gap: 3px;
  }

  .persona-passport {
    font-size: 12px;
    color: #998094;
    line-height: 1.4;
    display: -webkit-box;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
    margin: 0;
  }

  .persona-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-top: auto;
    padding-top: 8px;
    border-top: 1px solid rgba(255, 255, 255, 0.05);
  }

  .card-action-btn {
    border: none;
    border-radius: 6px;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    background: rgba(255, 255, 255, 0.08);
    color: #F2E5ED;
    transition: all 0.15s;
  }

  .card-action-btn:hover {
    background: rgba(255, 255, 255, 0.15);
  }

  .card-action-btn.select-btn.active {
    background: #8b5cf6;
    color: #fff;
  }

  .card-action-btn.chat-btn {
    background: rgba(139, 92, 246, 0.16);
    border: 1px solid rgba(167, 139, 250, 0.32);
    color: #e9d5ff;
  }

  .card-action-btn.chat-btn:hover {
    background: #7c3aed;
    border-color: #7c3aed;
    color: #ffffff;
  }

  .card-action-btn.call-btn {
    background: rgba(16, 185, 129, 0.16);
    border: 1px solid rgba(52, 211, 153, 0.34);
    color: #a7f3d0;
  }

  .card-action-btn.call-btn:hover {
    background: #059669;
    border-color: #059669;
    color: #ffffff;
  }

  .persona-modal-tabs {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 0 20px 10px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    flex-shrink: 0;
  }

  .persona-modal-tab {
    position: relative;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    border: 1px solid transparent;
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
    background: transparent;
    color: rgba(242, 229, 237, 0.7);
    transition: all 0.15s;
  }

  .persona-modal-tab:hover {
    background: rgba(255, 255, 255, 0.06);
    color: #F2E5ED;
  }

  .persona-modal-tab.active {
    background: rgba(139, 92, 246, 0.18);
    border-color: rgba(167, 139, 250, 0.36);
    color: #ffffff;
  }

  .persona-tab-dot {
    width: 6px;
    height: 6px;
    border-radius: 50%;
    background: #a78bfa;
  }

  .persona-step-num {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 17px;
    height: 17px;
    border-radius: 50%;
    font-size: 10.5px;
    font-weight: 700;
    background: rgba(255, 255, 255, 0.12);
    color: inherit;
  }

  .persona-modal-tab.active .persona-step-num {
    background: rgba(167, 139, 250, 0.4);
  }

  .wizard-pick-label {
    font-size: 12.5px;
    font-weight: 600;
    color: rgba(242, 229, 237, 0.88);
  }

  .wizard-lora-strip {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(84px, 1fr));
    gap: 8px;
    max-height: 196px;
    overflow-y: auto;
    padding: 4px 2px;
  }

  .wizard-lora-card {
    position: relative;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 5px;
    padding: 6px;
    border-radius: 10px;
    border: 1px solid rgba(255, 255, 255, 0.1);
    background: rgba(255, 255, 255, 0.04);
    color: rgba(242, 229, 237, 0.9);
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .wizard-lora-card:hover {
    background: rgba(255, 255, 255, 0.09);
    border-color: rgba(167, 139, 250, 0.45);
    transform: translateY(-1px);
  }

  .wizard-lora-card.selected {
    background: rgba(139, 92, 246, 0.22);
    border-color: #a78bfa;
    box-shadow: 0 0 0 1px rgba(167, 139, 250, 0.4);
  }

  .wizard-lora-thumb,
  .wizard-lora-thumb-fallback {
    width: 64px;
    height: 64px;
    border-radius: 8px;
    object-fit: cover;
    display: flex;
    align-items: center;
    justify-content: center;
    background: rgba(255, 255, 255, 0.06);
    font-size: 22px;
  }

  .wizard-lora-name {
    font-size: 11.5px;
    font-weight: 600;
    max-width: 100%;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .wizard-lora-check {
    position: absolute;
    top: 4px;
    right: 4px;
    width: 18px;
    height: 18px;
    border-radius: 50%;
    background: #8b5cf6;
    color: #fff;
    font-size: 11px;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .wizard-identity-row {
    display: flex;
    gap: 14px;
    align-items: flex-start;
  }

  .wizard-avatar-box {
    flex-shrink: 0;
  }

  .wizard-identity-fields {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .wizard-avatar-btns {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .wizard-upload-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 6px 11px;
    border-radius: 8px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(255, 255, 255, 0.06);
    color: rgba(242, 229, 237, 0.9);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    margin: 0;
  }

  .wizard-upload-btn:hover {
    background: rgba(255, 255, 255, 0.12);
  }

  .wizard-file-hidden {
    display: none;
  }

  .wizard-details {
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 10px;
    background: rgba(255, 255, 255, 0.025);
    padding: 8px 12px;
  }

  .wizard-details-summary {
    display: flex;
    align-items: center;
    justify-content: space-between;
    cursor: pointer;
    font-size: 12.5px;
    font-weight: 600;
    color: rgba(242, 229, 237, 0.8);
    list-style: none;
  }

  .wizard-details-summary::-webkit-details-marker {
    display: none;
  }

  .wizard-details-ok {
    color: #34d399;
    font-weight: 700;
  }

  .wizard-details-body {
    margin-top: 8px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .persona-inline-error {
    padding: 8px 12px;
    border-radius: 8px;
    background: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(248, 113, 113, 0.35);
    color: #fca5a5;
    font-size: 12.5px;
    line-height: 1.4;
  }

  .wizard-chat-primary {
    background: linear-gradient(135deg, #8b5cf6, #ec4899) !important;
    color: #ffffff !important;
    border-color: transparent !important;
  }

  .krea-studio-root.light-theme .wizard-pick-label,
  .krea-studio-root.light-theme .wizard-details-summary {
    color: #2c263f;
  }

  .krea-studio-root.light-theme .wizard-lora-card {
    background: #ffffff;
    border-color: rgba(30, 27, 46, 0.12);
    color: #1e1b2e;
  }

  .krea-studio-root.light-theme .wizard-lora-card.selected {
    background: rgba(124, 58, 237, 0.12);
    border-color: #7c3aed;
  }

  .krea-studio-root.light-theme .wizard-upload-btn {
    background: rgba(30, 27, 46, 0.05);
    border-color: rgba(30, 27, 46, 0.15);
    color: #2c263f;
  }

  .krea-studio-root.light-theme .wizard-details {
    background: rgba(30, 27, 46, 0.03);
    border-color: rgba(30, 27, 46, 0.11);
  }

  .krea-studio-root.light-theme .persona-inline-error {
    background: rgba(239, 68, 68, 0.08);
    border-color: rgba(220, 38, 38, 0.25);
    color: #b91c1c;
  }

  .persona-modal-row-2 {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 10px;
  }

  .persona-modal-row-2 > * {
    min-width: 0;
  }

  .persona-render-section {
    background: rgba(120, 140, 255, 0.05);
    border: 1px solid rgba(120, 140, 255, 0.18);
    border-radius: 10px;
    padding: 12px;
  }

  .persona-combo-wrap {
    position: relative;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .persona-combo-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }

  .persona-combo-trigger {
    width: 100%;
    min-height: 38px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 5px 10px;
    border-radius: 9px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(255, 255, 255, 0.05);
    color: #F2E5ED;
    cursor: pointer;
    text-align: left;
    transition: border-color 0.15s, background 0.15s;
  }

  .persona-combo-trigger:hover,
  .persona-combo-trigger.open {
    border-color: rgba(167, 139, 250, 0.55);
    background: rgba(255, 255, 255, 0.08);
  }

  .persona-combo-tags {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 5px;
    flex: 1;
    min-width: 0;
  }

  .persona-combo-placeholder {
    font-size: 12.5px;
    opacity: 0.55;
  }

  .persona-combo-tag {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    max-width: 210px;
    padding: 2px 7px;
    border-radius: 6px;
    font-size: 12px;
    font-weight: 500;
    background: rgba(139, 92, 246, 0.24);
    border: 1px solid rgba(167, 139, 250, 0.42);
    color: #f3e8ff;
  }

  .persona-combo-tag-thumb {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    object-fit: cover;
    flex-shrink: 0;
  }

  .persona-combo-tag-name {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .persona-combo-tag-rm {
    font-size: 13px;
    line-height: 1;
    opacity: 0.75;
    padding: 0 2px;
    cursor: pointer;
  }

  .persona-combo-tag-rm:hover {
    opacity: 1;
    color: #fca5a5;
  }

  .persona-combo-caret {
    font-size: 12px;
    opacity: 0.7;
    flex-shrink: 0;
    transition: transform 0.15s;
  }

  .persona-combo-trigger.open .persona-combo-caret {
    transform: rotate(180deg);
  }

  .persona-combo-menu {
    display: flex;
    flex-direction: column;
    gap: 2px;
    max-height: 210px;
    overflow-y: auto;
    padding: 5px;
    border-radius: 9px;
    border: 1px solid rgba(167, 139, 250, 0.32);
    background: #1a1320;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.45);
  }

  .persona-combo-item {
    display: flex;
    align-items: center;
    gap: 8px;
    width: 100%;
    padding: 6px 8px;
    border: none;
    border-radius: 6px;
    background: transparent;
    color: #F2E5ED;
    font-size: 12.5px;
    text-align: left;
    cursor: pointer;
    transition: background 0.12s;
  }

  .persona-combo-item:hover {
    background: rgba(255, 255, 255, 0.07);
  }

  .persona-combo-item.active {
    background: rgba(139, 92, 246, 0.22);
    color: #ffffff;
  }

  .persona-combo-check {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 1px solid rgba(255, 255, 255, 0.22);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    font-size: 11px;
    font-weight: 700;
    flex-shrink: 0;
  }

  .persona-combo-item.active .persona-combo-check {
    background: #8b5cf6;
    border-color: #8b5cf6;
    color: #ffffff;
  }

  .persona-combo-item-thumb {
    width: 22px;
    height: 22px;
    border-radius: 5px;
    object-fit: cover;
    flex-shrink: 0;
  }

  .persona-combo-item-icon {
    width: 22px;
    text-align: center;
    flex-shrink: 0;
  }

  .persona-combo-item-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .persona-combo-weight-row {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 12px;
    padding: 2px 4px;
  }

  .persona-combo-weight-label {
    max-width: 140px;
    min-width: 72px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    opacity: 0.85;
  }

  .persona-combo-weight-val {
    min-width: 34px;
    text-align: right;
    font-variant-numeric: tabular-nums;
  }

  .persona-voice-section {
    background: rgba(16, 185, 129, 0.06);
    border: 1px solid rgba(52, 211, 153, 0.22);
    border-radius: 10px;
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    overflow: hidden;
  }

  .persona-voice-field,
  .persona-voice-col {
    min-width: 0;
    width: 100%;
  }

  .persona-voice-select-full {
    width: 100%;
    max-width: 100%;
    min-width: 0;
    box-sizing: border-box;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .persona-voice-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }

  .persona-voice-title {
    font-size: 13px;
    font-weight: 600;
    color: #F2E5ED;
  }

  .persona-voice-badge {
    font-size: 11px;
    opacity: 0.75;
    color: #a7f3d0;
  }

  .persona-voice-grid {
    display: grid;
    grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
    gap: 10px;
    align-items: end;
  }

  @media (max-width: 600px) {
    .persona-voice-grid,
    .persona-modal-row-2 {
      grid-template-columns: minmax(0, 1fr);
    }
    .persona-modal-tabs {
      padding: 0 14px 10px;
      overflow-x: auto;
    }
  }

  .persona-voice-sublabel {
    display: block;
    font-size: 11.5px;
    opacity: 0.85;
    margin-bottom: 4px;
  }

  .persona-voice-select-row {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .persona-voice-select-row select {
    flex: 1;
    min-width: 0;
  }

  .persona-voice-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .persona-voice-action-btn {
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    background: rgba(255, 255, 255, 0.07);
    color: #F2E5ED;
    transition: all 0.15s;
  }

  .persona-voice-action-btn:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.14);
  }

  .persona-voice-action-btn:disabled {
    opacity: 0.55;
    cursor: wait;
  }

  .persona-voice-action-btn.preview {
    background: rgba(16, 185, 129, 0.16);
    border-color: rgba(52, 211, 153, 0.34);
    color: #a7f3d0;
  }

  .persona-voice-action-btn.preview:hover,
  .persona-voice-action-btn.preview.active {
    background: #059669;
    border-color: #059669;
    color: #ffffff;
  }

  .persona-voice-mini-btn {
    border: 1px solid rgba(255, 255, 255, 0.15);
    border-radius: 7px;
    padding: 6px 9px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    background: rgba(255, 255, 255, 0.08);
    color: #F2E5ED;
    white-space: nowrap;
    transition: all 0.15s;
  }

  .persona-voice-mini-btn.danger:hover {
    background: rgba(239, 68, 68, 0.22);
    border-color: rgba(248, 113, 113, 0.45);
    color: #fca5a5;
  }

  .persona-voice-status {
    font-size: 12px;
    padding: 6px 10px;
    border-radius: 7px;
    background: rgba(255, 255, 255, 0.06);
    color: #e2e8f0;
  }

  .persona-voice-status.success {
    background: rgba(16, 185, 129, 0.14);
    color: #6ee7b7;
  }

  .persona-voice-status.error {
    background: rgba(239, 68, 68, 0.14);
    color: #fca5a5;
  }

  .card-action-btn.icon-only {
    padding: 5px 8px;
  }

  .card-action-btn.danger:hover {
    background: rgba(239, 68, 68, 0.2);
    color: #f87171;
  }

  .add-new-slot {
    align-items: center;
    justify-content: center;
    border: 2px dashed rgba(255, 255, 255, 0.12);
    background: transparent;
    min-height: 180px;
  }

  .add-slot-circle {
    width: 44px;
    height: 44px;
    border-radius: 50%;
    background: rgba(255, 255, 255, 0.06);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 24px;
    color: #a78bfa;
    margin-bottom: 6px;
  }

  .add-slot-label {
    font-size: 14px;
    font-weight: 600;
    color: #F2E5ED;
  }

  .add-slot-hint {
    font-size: 11px;
    color: #7D6376;
  }

  /* Gallery View */
  .gallery-section {
    width: 100%;
    max-width: none;
    margin: 0;
    box-sizing: border-box;
  }

  .gallery-section.has-desktop-scrubber {
    padding-right: 56px;
  }

  .empty-gallery {
    text-align: center;
    padding: 60px 20px;
    max-width: 600px;
    margin: 0 auto;
  }

  .loading-gallery {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 14px;
    padding: 80px 20px;
  }

  .gallery-load-spinner {
    width: 34px;
    height: 34px;
    border-radius: 50%;
    border: 3px solid rgba(139, 92, 246, 0.2);
    border-top-color: #8b5cf6;
    animation: gallerySpin 0.8s linear infinite;
  }

  .krea-studio-root.light-theme .gallery-load-spinner {
    border-color: color-mix(in srgb, var(--accent) 18%, transparent);
    border-top-color: var(--accent);
  }

  .loading-gallery-text {
    margin: 0 !important;
    font-size: 13.5px;
    color: #998094;
  }

  @keyframes gallerySpin {
    0% { transform: rotate(0deg); }
    100% { transform: rotate(360deg); }
  }

  .empty-icon {
    font-size: 48px;
    margin-bottom: 12px;
  }

  .empty-gallery h3 {
    margin: 0 0 8px 0;
    font-size: 20px;
  }

  .empty-gallery p {
    color: #998094;
    font-size: 14px;
    margin-bottom: 24px;
  }

  .empty-suggestions {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    justify-content: center;
  }

  .sug-pill {
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.08);
    color: #c4b5fd;
    padding: 6px 12px;
    border-radius: 16px;
    font-size: 12px;
    cursor: pointer;
    transition: all 0.2s;
  }

  .sug-pill:hover {
    background: rgba(167, 139, 250, 0.15);
    border-color: rgba(167, 139, 250, 0.4);
  }

  .sug-pill-pro {
    background: linear-gradient(135deg, rgba(99, 102, 241, 0.24), rgba(236, 72, 153, 0.18));
    border-color: rgba(129, 140, 248, 0.55);
    color: #e0e7ff;
    font-weight: 600;
  }

  /* ===== STUDIO WELCOME SHOWCASE CAROUSEL & 3-CLICK SHOT BUILDER ===== */
  .studio-welcome-stage {
    max-width: 960px;
    padding: 6px 16px 14px;
    margin: 0 auto;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
  }

  .welcome-stage-head {
    text-align: center;
    max-width: 580px;
  }

  .welcome-stage-head h3 {
    margin: 4px 0 4px;
    font-size: 19px;
    font-weight: 700;
    letter-spacing: -0.02em;
  }

  .welcome-stage-head p {
    margin: 0;
    font-size: 13px;
    color: #a99bb8;
  }

  .welcome-trial-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 3px 11px;
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 600;
    background: linear-gradient(135deg, rgba(16, 185, 129, 0.18), rgba(139, 92, 246, 0.22));
    border: 1px solid rgba(52, 211, 153, 0.45);
    color: #a7f3d0;
    margin-bottom: 2px;
  }

  .studio-showcase-fan {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 100%;
    padding: 4px 8px 6px;
    position: relative;
  }

  .studio-showcase-card {
    position: relative;
    flex: 0 0 144px;
    width: 144px;
    aspect-ratio: 3 / 4;
    margin: 0 -13px;
    border-radius: 16px;
    overflow: hidden;
    border: 1.5px solid rgba(196, 184, 219, 0.22);
    background: #16131f;
    box-shadow: 0 14px 34px rgba(0, 0, 0, 0.44);
    transition: transform 0.28s cubic-bezier(0.22, 1, 0.36, 1), box-shadow 0.25s ease, border-color 0.2s ease, z-index 0s;
  }

  .studio-showcase-card.is-left-far { transform: translateY(14px) rotate(-7deg) scale(0.91); z-index: 1; }
  .studio-showcase-card.is-left-mid { transform: translateY(5px) rotate(-3.2deg) scale(0.96); z-index: 2; }
  .studio-showcase-card.is-center   { transform: translateY(-4px) scale(1.04); z-index: 3; border-color: rgba(192, 132, 252, 0.55); }
  .studio-showcase-card.is-right-mid { transform: translateY(5px) rotate(3.2deg) scale(0.96); z-index: 2; }
  .studio-showcase-card.is-right-far { transform: translateY(14px) rotate(7deg) scale(0.91); z-index: 1; }

  .studio-showcase-card:hover {
    transform: translateY(-10px) rotate(0deg) scale(1.08) !important;
    z-index: 10 !important;
    border-color: rgba(192, 132, 252, 0.85);
    box-shadow: 0 22px 46px rgba(124, 58, 237, 0.34);
  }

  .studio-showcase-hit {
    appearance: none;
    border: none;
    padding: 0;
    margin: 0;
    width: 100%;
    height: 100%;
    display: block;
    background: transparent;
    cursor: pointer;
    position: relative;
    text-align: left;
  }

  .studio-showcase-hit img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }

  .studio-showcase-grad {
    position: absolute;
    inset: 0;
    background: linear-gradient(180deg, rgba(13, 11, 18, 0.08) 0%, rgba(13, 11, 18, 0.05) 48%, rgba(13, 11, 18, 0.88) 100%);
    pointer-events: none;
  }

  .studio-showcase-tag {
    position: absolute;
    top: 8px;
    left: 8px;
    padding: 2px 7px;
    border-radius: 999px;
    font-size: 10px;
    font-weight: 600;
    background: rgba(13, 11, 18, 0.68);
    backdrop-filter: blur(6px);
    color: #e9d5ff;
    border: 1px solid rgba(255, 255, 255, 0.14);
  }

  .studio-showcase-meta {
    position: absolute;
    left: 10px;
    right: 54px;
    bottom: 10px;
    pointer-events: none;
  }

  .studio-showcase-title {
    display: block;
    font-size: 12.5px;
    font-weight: 700;
    color: #ffffff;
    line-height: 1.2;
    text-shadow: 0 1px 6px rgba(0, 0, 0, 0.7);
  }

  .studio-showcase-try {
    position: absolute;
    right: 8px;
    bottom: 8px;
    padding: 4px 9px;
    border-radius: 999px;
    border: 1px solid rgba(192, 132, 252, 0.65);
    background: linear-gradient(135deg, #7c3aed, #a855f7);
    color: #ffffff;
    font-size: 11px;
    font-weight: 700;
    cursor: pointer;
    box-shadow: 0 4px 12px rgba(124, 58, 237, 0.45);
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.18s ease, transform 0.15s ease, filter 0.15s ease;
  }

  .studio-showcase-card.is-center .studio-showcase-try,
  .studio-showcase-card:hover .studio-showcase-try {
    opacity: 1;
    pointer-events: auto;
  }

  .studio-showcase-try:hover {
    transform: scale(1.06);
    filter: brightness(1.1);
  }

  @media (max-width: 760px) {
    .studio-showcase-try {
      opacity: 1;
      pointer-events: auto;
    }
    .studio-showcase-fan {
      justify-content: flex-start;
      overflow-x: auto;
      gap: 10px;
      padding: 8px 4px 12px;
      scroll-snap-type: x mandatory;
      -webkit-overflow-scrolling: touch;
    }
    .studio-showcase-card {
      flex: 0 0 148px;
      width: 148px;
      margin: 0;
      transform: none !important;
      scroll-snap-align: center;
    }
  }

  .shot-builder-card {
    width: 100%;
    max-width: 780px;
    border-radius: 16px;
    padding: 14px 16px;
    background: rgba(24, 20, 36, 0.84);
    border: 1px solid rgba(196, 184, 219, 0.18);
    text-align: left;
    display: flex;
    flex-direction: column;
    gap: 10px;
    box-sizing: border-box;
  }

  .shot-builder-popover {
    margin: 0 auto 10px;
    max-width: 860px;
    box-shadow: 0 12px 30px rgba(0, 0, 0, 0.35);
  }

  .shot-builder-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }

  .shot-builder-title {
    font-size: 13.5px;
    font-weight: 700;
    color: #f3e8ff;
  }

  .shot-builder-sub {
    font-size: 11.5px;
    color: #9e8fb2;
  }

  .shot-builder-row {
    display: flex;
    align-items: flex-start;
    gap: 10px;
  }

  .sb-row-label {
    flex: 0 0 68px;
    font-size: 11.5px;
    font-weight: 600;
    color: #a78bfa;
    padding-top: 5px;
  }

  .sb-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    flex: 1;
  }

  .sb-chip {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 10px;
    border-radius: 999px;
    border: 1px solid rgba(196, 184, 219, 0.18);
    background: rgba(255, 255, 255, 0.04);
    color: #d8d0e5;
    font-size: 12px;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .sb-chip:hover {
    background: rgba(168, 85, 247, 0.14);
    border-color: rgba(192, 132, 252, 0.45);
  }

  .sb-chip.active {
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.38), rgba(168, 85, 247, 0.28));
    border-color: rgba(192, 132, 252, 0.8);
    color: #ffffff;
    font-weight: 600;
  }

  .shot-builder-actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    padding-top: 4px;
  }

  .sb-btn-secondary {
    padding: 7px 13px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.24);
    background: rgba(255, 255, 255, 0.06);
    color: #e9d5ff;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .sb-btn-secondary:hover {
    background: rgba(168, 85, 247, 0.16);
    border-color: rgba(192, 132, 252, 0.5);
  }

  .sb-btn-primary {
    padding: 7px 16px;
    border-radius: 10px;
    border: 1px solid rgba(192, 132, 252, 0.6);
    background: linear-gradient(135deg, #7c3aed, #a855f7);
    color: #ffffff;
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
    box-shadow: 0 4px 14px rgba(124, 58, 237, 0.35);
    transition: transform 0.15s ease, filter 0.15s ease;
  }

  .sb-btn-primary:hover {
    transform: translateY(-1px);
    filter: brightness(1.08);
  }

  .sb-btn-pro {
    margin-left: auto;
    padding: 6px 12px;
    border-radius: 10px;
    border: 1px solid rgba(129, 140, 248, 0.45);
    background: linear-gradient(135deg, rgba(99, 102, 241, 0.22), rgba(236, 72, 153, 0.16));
    color: #e0e7ff;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }

  @media (max-width: 640px) {
    .shot-builder-row { flex-direction: column; gap: 5px; }
    .sb-row-label { flex: none; padding-top: 0; }
    .sb-btn-pro { margin-left: 0; }
  }

  /* Light theme support for Welcome Carousel & Shot Builder */
  .krea-studio-root.light-theme .welcome-stage-head h3 { color: #1e1b4b; }
  .krea-studio-root.light-theme .welcome-stage-head p { color: #5b5470; }
  .krea-studio-root.light-theme .welcome-trial-pill {
    background: linear-gradient(135deg, rgba(16, 185, 129, 0.14), rgba(124, 58, 237, 0.12));
    border-color: rgba(5, 150, 105, 0.4);
    color: #065f46;
  }
  .krea-studio-root.light-theme .studio-showcase-card {
    background: #ffffff;
    border-color: rgba(124, 58, 237, 0.22);
    box-shadow: 0 12px 26px rgba(15, 23, 42, 0.16);
  }
  .krea-studio-root.light-theme .shot-builder-card {
    background: #ffffff;
    border-color: #e2e8f0;
    box-shadow: 0 6px 20px rgba(15, 23, 42, 0.06);
  }
  .krea-studio-root.light-theme .shot-builder-title { color: #1e1b4b; }
  .krea-studio-root.light-theme .shot-builder-sub { color: #64748b; }
  .krea-studio-root.light-theme .sb-row-label { color: #6d28d9; }
  .krea-studio-root.light-theme .sb-chip {
    background: #f8fafc;
    border-color: #cbd5e1;
    color: #334155;
  }
  .krea-studio-root.light-theme .sb-chip.active {
    background: #ede9fe;
    border-color: #7c3aed;
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .sb-btn-secondary {
    background: #f1f5f9;
    border-color: #cbd5e1;
    color: #334155;
  }
  .krea-studio-root.light-theme .sb-btn-pro {
    background: #eef2ff;
    border-color: #a5b4fc;
    color: #3730a3;
  }

  /* Director 2.0 Art Mode Bar & Inspire Chip */
  .director-mode-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    padding: 6px 12px 2px;
  }

  .dir-mode-pill {
    padding: 4px 9px;
    border-radius: 999px;
    border: 1px solid rgba(196, 184, 219, 0.18);
    background: rgba(255, 255, 255, 0.04);
    color: #bfb5d1;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .dir-mode-pill:hover {
    border-color: rgba(192, 132, 252, 0.5);
    color: #ffffff;
  }

  .dir-mode-pill.active {
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.42), rgba(168, 85, 247, 0.28));
    border-color: rgba(192, 132, 252, 0.8);
    color: #ffffff;
  }

  .quick-chip.inspire-chip {
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.28), rgba(236, 72, 153, 0.22));
    border-color: rgba(192, 132, 252, 0.55);
    color: #f3e8ff;
    font-weight: 600;
  }

  .krea-studio-root.light-theme .dir-mode-pill {
    background: #f8fafc;
    border-color: #cbd5e1;
    color: #475569;
  }

  .krea-studio-root.light-theme .dir-mode-pill.active {
    background: #ede9fe;
    border-color: #7c3aed;
    color: #4c1d95;
  }

  .krea-studio-root.light-theme .quick-chip.inspire-chip {
    background: #f5f3ff;
    border-color: #a78bfa;
    color: #5b21b6;
  }

  .studio-byo-teaser.is-trial {
    background: linear-gradient(90deg, rgba(16, 185, 129, 0.12), rgba(124, 58, 237, 0.14));
    border-color: rgba(52, 211, 153, 0.35);
  }

  .krea-studio-root.light-theme .studio-byo-teaser.is-trial {
    background: linear-gradient(90deg, #ecfdf5, #f5f3ff);
    border-color: #6ee7b7;
  }

  .gpu-pack-btn.soon strong.soon-pill {
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    background: rgba(255, 255, 255, 0.22);
    letter-spacing: 0.02em;
  }

  .sug-pill-pro:hover {
    background: linear-gradient(135deg, rgba(99, 102, 241, 0.38), rgba(236, 72, 153, 0.28));
    border-color: rgba(165, 180, 252, 0.85);
    transform: translateY(-1px);
  }

  .krea-studio-root.light-theme .sug-pill-pro {
    background: linear-gradient(135deg, #e0e7ff, #fce7f3);
    border-color: #818cf8;
    color: #312e81;
  }

  .gallery-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(240px, 1fr));
    gap: 16px;
  }

  .gallery-card {
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
    overflow: hidden;
    display: flex;
    flex-direction: column;
    transition: border-color 0.2s ease, transform 0.2s ease;
  }

  .gallery-card.placeholder-card {
    position: relative;
  }

  /* Dynamic Generating Placeholder Card */
  .placeholder-card {
    position: relative;
    border: 1px solid rgba(139, 92, 246, 0.45);
    box-shadow: 0 0 25px rgba(139, 92, 246, 0.2);
    animation: placeholderBorderGlow 3s ease-in-out infinite alternate;
  }

  @keyframes placeholderBorderGlow {
    0% {
      border-color: rgba(139, 92, 246, 0.35);
      box-shadow: 0 0 15px rgba(139, 92, 246, 0.15);
    }
    100% {
      border-color: color-mix(in srgb, var(--accent) 65%, transparent);
      box-shadow: 0 0 30px color-mix(in srgb, var(--accent) 30%, transparent);
    }
  }

  .placeholder-preview {
    position: relative;
    aspect-ratio: 3 / 4;
    overflow: hidden;
    background: radial-gradient(circle at 50% 40%, #1a102f 0%, #0F0A10 70%, #0F0A10 100%);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
    box-sizing: border-box;
  }

  .shimmer-mesh {
    position: absolute;
    inset: -60%;
    background: radial-gradient(circle at 50% 50%, rgba(139, 92, 246, 0.25), transparent 55%),
                radial-gradient(circle at 80% 20%, color-mix(in srgb, var(--accent) 20%, transparent), transparent 45%),
                radial-gradient(circle at 20% 80%, color-mix(in srgb, var(--accent) 20%, transparent), transparent 45%);
    animation: rotateMesh 10s linear infinite;
  }

  @keyframes rotateMesh {
    0% { transform: rotate(0deg); }
    100% { transform: rotate(360deg); }
  }

  .glow-orb {
    position: absolute;
    width: 140px;
    height: 140px;
    border-radius: 50%;
    background: radial-gradient(circle, color-mix(in srgb, var(--accent) 35%, transparent) 0%, transparent 70%);
    filter: blur(20px);
    animation: floatOrb 4s ease-in-out infinite alternate;
  }

  @keyframes floatOrb {
    0% { transform: translate(-20px, -15px) scale(0.9); }
    100% { transform: translate(20px, 15px) scale(1.15); }
  }

  .placeholder-content {
    position: relative;
    z-index: 2;
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    gap: 12px;
    width: 100%;
  }

  .status-pill {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    padding: 6px 14px;
    border-radius: 9999px;
    background: rgba(15, 10, 16, 0.75);
    backdrop-filter: blur(12px);
    border: 1px solid rgba(255, 255, 255, 0.15);
    font-size: 12px;
    font-weight: 600;
    color: #FCF7FA;
    box-shadow: 0 4px 15px rgba(0, 0, 0, 0.4);
  }

  .pulse-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #10b981;
    box-shadow: 0 0 10px #10b981;
    animation: pulseDotAnim 1.2s ease-in-out infinite;
  }

  @keyframes pulseDotAnim {
    0%, 100% { transform: scale(0.85); opacity: 0.6; }
    50% { transform: scale(1.35); opacity: 1; }
  }

  .placeholder-prompt {
    font-size: 13px;
    line-height: 1.45;
    color: rgba(255, 255, 255, 0.9);
    display: -webkit-box;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
    text-overflow: ellipsis;
    margin: 0;
    font-weight: 500;
    text-shadow: 0 1px 4px rgba(0, 0, 0, 0.8);
    max-width: 90%;
  }

  .placeholder-progress-bar {
    width: 75%;
    height: 4px;
    background: rgba(255, 255, 255, 0.12);
    border-radius: 9999px;
    overflow: hidden;
    position: relative;
  }

  .progress-bar-fill {
    position: absolute;
    top: 0;
    bottom: 0;
    left: 0;
    width: 35%;
    border-radius: 9999px;
    background: var(--accent-gradient);
    animation: indeterminateProgress 1.6s cubic-bezier(0.4, 0, 0.2, 1) infinite;
  }

  .progress-bar-fill.downloading {
    background: linear-gradient(90deg, var(--accent), #10b981);
    animation: indeterminateProgress 0.9s cubic-bezier(0.4, 0, 0.2, 1) infinite;
  }

  .progress-bar-fill.determinate {
    left: 0;
    animation: none;
    transition: width 0.22s ease;
  }

  @keyframes indeterminateProgress {
    0% { left: -35%; width: 35%; }
    50% { left: 40%; width: 45%; }
    100% { left: 100%; width: 35%; }
  }

  .placeholder-footer {
    opacity: 0.85;
  }

  .krea-studio-root.light-theme .placeholder-preview {
    background: radial-gradient(circle at 50% 40%, #ede9fe 0%, #F2E5ED 70%, #F7ECF2 100%);
  }

  .krea-studio-root.light-theme .status-pill {
    background: rgba(255, 255, 255, 0.9);
    color: #0F0A10;
    border-color: rgba(0, 0, 0, 0.12);
    box-shadow: 0 4px 15px rgba(0, 0, 0, 0.08);
  }

  .krea-studio-root.light-theme .placeholder-prompt {
    color: #1A121D;
    text-shadow: none;
  }

  .krea-studio-root.light-theme .placeholder-progress-bar {
    background: rgba(15, 10, 16, 0.12);
  }

  .gallery-card:hover {
    border-color: rgba(255, 255, 255, 0.2);
    transform: translateY(-2px);
  }

  .gallery-card-thumb-wrap {
    display: block;
    aspect-ratio: 3 / 4;
    overflow: hidden;
    background: linear-gradient(145deg, #1A121D 0%, #221727 100%);
    cursor: pointer;
    position: relative;
  }

  .krea-studio-root.light-theme .gallery-card-thumb-wrap {
    background: linear-gradient(145deg, #F2E5ED 0%, #F7ECF2 100%);
  }

  .gallery-card-thumb-wrap::before {
    content: "";
    position: absolute;
    inset: 0;
    margin: auto;
    width: 28px;
    height: 28px;
    border-radius: 50%;
    border: 2px solid rgba(153, 128, 148, 0.18);
    border-top-color: rgba(167, 139, 250, 0.6);
    opacity: 0;
    animation: none;
    pointer-events: none;
    will-change: transform;
  }

  .krea-studio-root.light-theme .gallery-card-thumb-wrap::before {
    border-color: rgba(153, 128, 148, 0.16);
    border-top-color: color-mix(in srgb, var(--accent) 60%, transparent);
  }

  .gallery-card-thumb-wrap.thumb-loading::before {
    opacity: 1;
    animation: gallerySpin 0.9s linear infinite;
  }

  .gallery-card-thumb-wrap.thumb-ready {
    background: rgba(15, 10, 16, 0.4);
  }

  .krea-studio-root.light-theme .gallery-card-thumb-wrap.thumb-ready {
    background: #F7ECF2;
  }

  .gallery-card-thumb-wrap.thumb-ready::before {
    opacity: 0;
    animation: none;
  }

  .gallery-thumb {
    width: 100%;
    height: 100%;
    object-fit: cover;
    opacity: 0;
    transition: opacity 0.24s ease, transform 0.3s ease, filter 0.16s ease;
    position: relative;
    z-index: 1;
  }

  .gallery-thumb.thumb-loaded {
    opacity: 1;
  }

  .gallery-thumb[src=""] {
    opacity: 0;
  }

  .gallery-card:hover .gallery-thumb.thumb-loaded {
    transform: scale(1.03);
  }

  .card-footer-info {
    padding: 8px 8px 8px 10px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 12px;
    gap: 0;
    min-height: 40px;
    position: relative;
    overflow: hidden;
  }

  .card-meta {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    justify-content: center;
    gap: 2px;
    min-width: 0;
    flex: 1;
    overflow: hidden;
  }

  .card-title {
    width: 100%;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    color: #E6D3DF;
    font-weight: 500;
    font-size: 11.5px;
    min-width: 0;
  }

  .card-filename-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    max-width: 100%;
    padding: 0;
    margin: 0;
    border: none !important;
    background: transparent !important;
    box-shadow: none !important;
    color: #9b8597;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 10px;
    line-height: 1.2;
    cursor: pointer;
    opacity: 0.78;
    transition: opacity 0.15s ease, color 0.15s ease;
  }
  .card-filename-btn:hover {
    opacity: 1;
    color: var(--accent, #F472B6);
  }
  .card-filename-btn.copied {
    opacity: 1;
    color: #10b981;
  }
  .card-filename-btn svg {
    flex-shrink: 0;
    opacity: 0.75;
  }
  .card-filename-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .krea-studio-root.light-theme .card-filename-btn {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .card-filename-btn:hover {
    color: var(--accent, #DB2777);
  }
  .krea-studio-root.light-theme .card-filename-btn.copied {
    color: #059669;
  }

  .card-thumb-badges {
    position: absolute;
    left: 7px;
    right: 7px;
    bottom: 7px;
    display: flex;
    align-items: center;
    gap: 5px;
    flex-wrap: wrap;
    pointer-events: none;
    z-index: 3;
  }

  .ai-gen-badge {
    font-size: 9px;
    font-weight: 700;
    letter-spacing: 0.03em;
    background: rgba(15, 10, 16, 0.72);
    backdrop-filter: blur(6px);
    border: 1px solid rgba(255, 255, 255, 0.22);
    color: #f3e8ff;
    padding: 2px 5px;
    border-radius: 6px;
    white-space: nowrap;
    flex-shrink: 0;
  }

  .persona-tag {
    font-size: 10px;
    background: rgba(30, 27, 75, 0.78);
    backdrop-filter: blur(6px);
    border: 1px solid rgba(167, 139, 250, 0.35);
    color: #ede9fe;
    padding: 2px 6px;
    border-radius: 6px;
    white-space: nowrap;
    flex-shrink: 0;
  }

  .card-time-tag {
    font-size: 10px;
    background: rgba(15, 10, 16, 0.78);
    backdrop-filter: blur(6px);
    border: 1px solid rgba(255, 255, 255, 0.16);
    color: #FCF7FA;
    padding: 2px 6px;
    border-radius: 6px;
    white-space: nowrap;
    flex-shrink: 0;
    display: inline-flex;
    align-items: center;
    gap: 3px;
  }
  .card-time-tag .gpu-sub {
    color: #c4b5fd;
    font-size: 9.5px;
    font-weight: 600;
  }

  .card-toolbar {
    display: flex;
    align-items: center;
    gap: 1px;
    flex-shrink: 0;
    margin-left: 5px;
  }

  @media (hover: hover) {
    .gallery-card .card-toolbar {
      max-width: 0;
      margin-left: 0;
      overflow: hidden;
      opacity: 0;
      pointer-events: none;
      transition: opacity 0.16s ease;
    }
    .gallery-card:hover .card-toolbar,
    .gallery-card:focus-within .card-toolbar {
      max-width: 240px;
      margin-left: 4px;
      opacity: 1;
      pointer-events: auto;
    }
    .gallery-card:hover .card-title,
    .gallery-card:focus-within .card-title {
      text-overflow: clip;
      -webkit-mask-image: linear-gradient(90deg, #000 0%, #000 calc(100% - 16px), transparent 100%);
      mask-image: linear-gradient(90deg, #000 0%, #000 calc(100% - 16px), transparent 100%);
    }
  }

  @media (hover: none) {
    .gallery-card .card-title {
      text-overflow: clip;
      -webkit-mask-image: linear-gradient(90deg, #000 0%, #000 calc(100% - 16px), transparent 100%);
      mask-image: linear-gradient(90deg, #000 0%, #000 calc(100% - 16px), transparent 100%);
    }
  }

  .card-toolbar .toolbar-btn {
    background: transparent;
    border: none;
    color: #998094;
    width: 21px;
    height: 23px;
    border-radius: 5px;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: all 0.15s ease;
    padding: 0;
    font-size: 11px;
    opacity: 0.78;
    flex-shrink: 0;
  }

  .gallery-card:hover .card-toolbar .toolbar-btn {
    opacity: 0.92;
  }

  .card-toolbar .toolbar-btn:hover {
    background: rgba(255, 255, 255, 0.12);
    color: #ffffff;
    opacity: 1;
  }

  .card-toolbar .toolbar-btn.copied {
    color: #10b981;
    opacity: 1;
  }

  .card-toolbar .card-delete-btn:hover {
    color: #f87171;
    background: rgba(239, 68, 68, 0.18);
  }

  /* Sticky Composer */
  .studio-composer {
    position: absolute;
    bottom: 0;
    left: 0;
    right: 0;
    background: rgba(15, 10, 16, 0.96);
    border-top: 1px solid rgba(255, 255, 255, 0.1);
    backdrop-filter: blur(16px);
    padding: 14px 20px;
    z-index: 30;
    box-shadow: 0 -10px 30px rgba(0, 0, 0, 0.5);
  }

  .composer-controls-row {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    margin-bottom: 8px;
    gap: 6px;
    width: 100%;
    box-sizing: border-box;
  }

  .composer-controls-left {
    display: flex;
    align-items: center;
    gap: 6px;
    min-width: 0;
    flex-wrap: wrap;
    flex: 1;
  }

  .pill-label-mobile {
    display: none;
  }

  .active-persona-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(139, 92, 246, 0.18);
    border: 1px solid rgba(139, 92, 246, 0.4);
    padding: 0 10px;
    border-radius: 12px;
    height: 26px;
    font-size: 11px;
    font-weight: 500;
    font-family: inherit;
    box-sizing: border-box;
    white-space: nowrap;
  }

  .pill-name {
    font-weight: 500;
    font-size: 11px;
    font-family: inherit;
    color: #e9d5ff;
  }

  .pill-hint {
    color: #a78bfa;
    font-size: 11px;
    font-weight: 500;
  }

  .pill-clear-btn {
    background: transparent;
    border: none;
    color: #c4b5fd;
    cursor: pointer;
    font-size: 11px;
    padding: 0 2px;
  }

  .pick-persona-btn,
  .add-photo-pill {
    background: transparent;
    border: 1px solid rgba(167, 139, 250, 0.3);
    color: #c4b5fd;
    padding: 0 9px;
    height: 26px;
    border-radius: 12px;
    font-size: 11px;
    font-weight: 500;
    font-family: inherit;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    cursor: pointer;
    box-sizing: border-box;
    white-space: nowrap;
    transition: all 0.15s ease;
    flex-shrink: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .pick-persona-btn:hover,
  .add-photo-pill:hover:not(:disabled) {
    background: rgba(139, 92, 246, 0.15);
    border-color: rgba(167, 139, 250, 0.5);
    color: #ede9fe;
  }

  .add-photo-pill.active {
    background: rgba(139, 92, 246, 0.2);
    border-color: rgba(167, 139, 250, 0.5);
    color: #ede9fe;
  }

  .add-photo-pill:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  .composer-controls-right {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    margin-left: auto;
    gap: 4px;
    flex-shrink: 0;
  }

  .toggle-history-pill,
  .toggle-tokens-btn,
  .toggle-sliders-btn {
    background: transparent;
    border: 1px solid rgba(167, 139, 250, 0.3);
    color: #c4b5fd;
    padding: 0 10px;
    border-radius: 12px;
    font-size: 11px;
    font-weight: 500;
    font-family: inherit;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    height: 26px;
    box-sizing: border-box;
    white-space: nowrap;
    transition: all 0.15s ease;
  }

  .toggle-history-pill:hover,
  .toggle-tokens-btn:hover,
  .toggle-sliders-btn:hover {
    background: rgba(139, 92, 246, 0.15);
    border-color: rgba(167, 139, 250, 0.5);
    color: #ede9fe;
  }

  .toggle-history-pill.open,
  .toggle-history-pill.active,
  .toggle-tokens-btn.open,
  .toggle-tokens-btn.active,
  .toggle-sliders-btn.open {
    color: #c4b5fd;
    border-color: rgba(167, 139, 250, 0.3);
    background: rgba(139, 92, 246, 0.15);
  }

  .pill-chevron {
    font-size: 10px;
    line-height: 1;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    margin-left: 2px;
    color: currentColor;
    font-weight: 600;
  }

  /* Sliders Panel & Param Cards */
  .sliders-panel {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
    gap: 12px;
    padding: 12px 14px;
    background: rgba(0, 0, 0, 0.35);
    border-radius: 12px;
    border: 1px solid rgba(255, 255, 255, 0.05);
    margin-bottom: 12px;
  }

  .param-card {
    display: flex;
    flex-direction: column;
    justify-content: center;
    background: rgba(255, 255, 255, 0.02);
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 10px;
    padding: 10px 12px;
    min-height: 56px;
    min-width: 0;
    box-sizing: border-box;
  }

  .param-card.aspect-settings-card {
    justify-content: flex-start;
  }

  .card-header-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    width: 100%;
    margin-bottom: 6px;
    min-height: 18px;
  }

  .card-header-row .select-label {
    margin: 0;
    line-height: 1;
    font-size: 11px;
    color: #998094;
  }

  .advanced-settings-control {
    position: relative;
    display: inline-flex !important;
    flex-direction: row !important;
    align-items: center;
    min-width: 0 !important;
    width: auto !important;
    flex-shrink: 0;
    margin: 0 !important;
    padding: 0 !important;
    gap: 0 !important;
  }

  .composer-controls-right :global(.dropdown-control) {
    min-width: 0 !important;
    width: auto !important;
    display: inline-flex !important;
    flex-direction: row !important;
    gap: 0 !important;
    margin: 0 !important;
    padding: 0 !important;
  }

  .advanced-gear-btn {
    height: 26px;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 0 9px;
    background: transparent;
    border: 1px solid rgba(167, 139, 250, 0.3);
    border-radius: 12px;
    color: #c4b5fd;
    font-size: 11px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.15s ease;
    white-space: nowrap;
    max-width: 100%;
    box-sizing: border-box;
  }

  .advanced-gear-btn svg {
    color: #a78bfa;
    flex-shrink: 0;
    transition: transform 0.3s cubic-bezier(0.34, 1.56, 0.64, 1);
  }

  .advanced-gear-btn:hover {
    background: rgba(255, 255, 255, 0.06);
    border-color: rgba(167, 139, 250, 0.3);
    color: #F7ECF2;
  }

  .advanced-gear-btn:hover svg {
    transform: rotate(45deg);
  }

  .advanced-gear-btn.active {
    background: rgba(139, 92, 246, 0.15);
    border-color: #8b5cf6;
    color: #ede9fe;
    box-shadow: 0 0 10px rgba(139, 92, 246, 0.25);
  }

  .advanced-gear-btn.active svg {
    transform: rotate(90deg);
    color: #c4b5fd;
  }

  .gear-summary-text {
    font-family: inherit;
    font-size: 11px;
    font-weight: 500;
  }


  .dropdown-popup-menu.advanced-popup {
    left: auto !important;
    right: 0 !important;
    bottom: calc(100% + 8px);
    width: 320px;
    max-width: calc(100vw - 32px);
    padding: 10px 0 6px 0;
    box-sizing: border-box;
  }

  .advanced-popup-body {
    display: flex;
    flex-direction: column;
    gap: 14px;
    padding: 8px 14px 10px;
  }

  .advanced-setting-row {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .setting-title-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 12px;
  }

  .setting-name {
    font-weight: 500;
    color: #F2E5ED;
  }

  .setting-val-badge {
    font-size: 11px;
    font-weight: 700;
    color: #c4b5fd;
    background: rgba(139, 92, 246, 0.2);
    border: 1px solid rgba(139, 92, 246, 0.3);
    padding: 1px 7px;
    border-radius: 6px;
    font-variant-numeric: tabular-nums;
  }

  .advanced-slider {
    width: 100%;
    height: 5px;
    margin: 2px 0 0;
    accent-color: #8b5cf6;
    cursor: pointer;
  }

  .setting-subtext {
    display: flex;
    justify-content: space-between;
    font-size: 9px;
    color: #7D6376;
    line-height: 1;
    margin-top: 2px;
  }

  .slider-control {
    display: flex;
    flex-direction: column;
    gap: 4px;
    transition: opacity 0.2s ease;
  }

  .slider-control.disabled {
    opacity: 0.35;
    pointer-events: none;
  }

  .slider-header {
    display: flex;
    justify-content: space-between;
    font-size: 11px;
    color: #998094;
  }

  .slider-val {
    font-weight: 600;
    color: #c4b5fd;
  }

  .slider-input {
    width: 100%;
    accent-color: #8b5cf6;
    height: 4px;
    cursor: pointer;
  }

  .slider-ticks {
    display: flex;
    justify-content: space-between;
    font-size: 9px;
    color: #7D6376;
  }

  /* Model Pill Toggle Control */
  .model-pill-control {
    display: flex;
    flex-direction: column;
    gap: 4px;
    width: 100%;
    min-width: 0;
  }

  .model-pill-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 11px;
    color: #998094;
    min-height: 18px;
    margin-bottom: 2px;
  }

  .model-pill-hint {
    font-size: 10px;
    font-weight: 600;
    color: #a78bfa;
    background: rgba(167, 139, 250, 0.12);
    padding: 1px 6px;
    border-radius: 6px;
    white-space: nowrap;
  }

  .pill-toggle-wrapper {
    display: flex;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-radius: 8px;
    padding: 2px;
    gap: 2px;
    width: 100%;
    min-width: 0;
    box-sizing: border-box;
  }

  .pill-btn {
    flex: 1 1 0;
    min-width: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 3px;
    padding: 5px 3px;
    border-radius: 6px;
    border: none;
    background: transparent;
    color: #998094;
    font-size: 11px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.15s ease;
    box-sizing: border-box;
    overflow: hidden;
  }

  .pill-btn span:not(.pill-icon) {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    min-width: 0;
  }

  .pill-btn:hover {
    color: #F2E5ED;
    background: rgba(255, 255, 255, 0.05);
  }

  .pill-btn.active {
    background: var(--accent-gradient);
    color: #ffffff;
    font-weight: 600;
    box-shadow: 0 2px 6px rgba(124, 58, 237, 0.35);
  }

  .pill-icon {
    font-size: 12px;
    line-height: 1;
    flex-shrink: 0;
  }

  .select-control {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .select-label {
    font-size: 11px;
    color: #998094;
  }

  /* Dropdown Controls */
  .dropdown-control {
    position: relative;
    display: flex;
    flex-direction: column;
    gap: 6px;
    min-width: 0;
    width: 100%;
    max-width: 100%;
  }

  .dropdown-trigger-btn {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.1);
    color: #E6D3DF;
    font-size: 12px;
    font-weight: 500;
    padding: 6px 10px;
    border-radius: 8px;
    cursor: pointer;
    transition: all 0.15s ease;
    height: 32px;
    width: 100%;
    min-width: 0;
    max-width: 100%;
    overflow: hidden;
    box-sizing: border-box;
  }

  .dropdown-trigger-btn:hover {
    background: rgba(255, 255, 255, 0.1);
    color: #ffffff;
    border-color: rgba(255, 255, 255, 0.2);
  }

  .dropdown-trigger-btn.active {
    background: rgba(139, 92, 246, 0.2);
    border-color: #8b5cf6;
    color: #f3e8ff;
    box-shadow: 0 0 0 2px rgba(139, 92, 246, 0.25);
  }

  .dropdown-trigger-btn.has-style {
    background: rgba(139, 92, 246, 0.15);
    border-color: rgba(139, 92, 246, 0.45);
    color: #f3e8ff;
    font-weight: 600;
  }

  .dropdown-trigger-btn.has-style.active {
    border-color: #8b5cf6;
    box-shadow: 0 0 0 2px rgba(139, 92, 246, 0.25);
  }

  .dropdown-trigger-btn.has-archetype {
    background: color-mix(in srgb, var(--accent) 15%, transparent);
    border-color: color-mix(in srgb, var(--accent) 50%, transparent);
    color: #fdf2f8;
    font-weight: 600;
  }

  .dropdown-trigger-btn.has-archetype.active {
    border-color: var(--accent);
    box-shadow: 0 0 0 2px color-mix(in srgb, var(--accent) 25%, transparent);
  }

  .trigger-label {
    flex: 1 1 auto;
    min-width: 0;
    text-align: left;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    font-size: 12px;
  }

  .chevron {
    flex-shrink: 0;
    color: #998094;
    transition: transform 0.2s ease;
  }

  .chevron.open {
    transform: rotate(180deg);
    color: inherit;
  }

  /* Floating Dropdown Popup Menu */
  .dropdown-popup-menu {
    position: absolute;
    bottom: calc(100% + 8px);
    left: 0;
    width: 300px;
    max-width: calc(100vw - 32px);
    background: var(--bg-secondary, #1A121D);
    border: 1px solid rgba(255, 255, 255, 0.15);
    border-radius: 12px;
    box-shadow: 0 16px 36px rgba(0, 0, 0, 0.6), 0 0 0 1px rgba(255, 255, 255, 0.05);
    backdrop-filter: blur(20px);
    z-index: 100;
    overflow: hidden;
    padding: 6px 0;
  }

  .archetype-popup {
    left: auto;
    right: 0;
  }

  @media (max-width: 600px) {
    .dropdown-popup-menu {
      left: 0;
      right: auto;
      width: calc(100vw - 40px);
    }
  }

  .popup-menu-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 6px 12px 6px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    font-size: 10px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    color: #998094;
    margin-bottom: 4px;
  }

  .popup-reset-link {
    background: transparent;
    border: none;
    color: var(--accent-hover);
    font-size: 10px;
    cursor: pointer;
    padding: 0;
    text-transform: none;
    font-weight: 500;
  }

  .popup-reset-link:hover {
    text-decoration: underline;
  }

  .popup-options-list {
    max-height: 350px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 0 4px;
  }

  .popup-option-card {
    display: flex;
    flex-direction: column;
    border-radius: 8px;
    background: transparent;
    transition: background 0.12s ease;
    border: 1px solid transparent;
  }

  .popup-option-card:hover {
    background: rgba(255, 255, 255, 0.05);
  }

  .popup-option-card.selected {
    background: rgba(139, 92, 246, 0.18);
    border-color: rgba(139, 92, 246, 0.35);
  }

  .archetype-popup .popup-option-card.selected {
    background: color-mix(in srgb, var(--accent) 18%, transparent);
    border-color: color-mix(in srgb, var(--accent) 35%, transparent);
  }

  .popup-option-row {
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: 10px;
    padding: 8px 10px 4px;
    background: transparent;
    border: none;
    color: #F7ECF2;
    cursor: pointer;
    text-align: left;
    width: 100%;
    box-sizing: border-box;
  }

  .option-inline-slider-row {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 2px 12px 10px 34px;
    box-sizing: border-box;
    min-height: 26px;
  }

  .inline-weight-slider {
    flex: 1;
    height: 6px;
    -webkit-appearance: none;
    appearance: none;
    background: rgba(255, 255, 255, 0.2);
    border-radius: 6px;
    outline: none;
    cursor: pointer;
    accent-color: #8b5cf6;
    margin: 0;
  }

  .inline-weight-slider::-webkit-slider-thumb {
    -webkit-appearance: none;
    appearance: none;
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: #8b5cf6;
    border: 2px solid #ffffff;
    cursor: pointer;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.4);
  }

  .inline-weight-slider::-moz-range-thumb {
    width: 16px;
    height: 16px;
    border-radius: 50%;
    background: #8b5cf6;
    border: 2px solid #ffffff;
    cursor: pointer;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.4);
  }

  .archetype-popup .inline-weight-slider {
    accent-color: var(--accent);
  }

  .archetype-popup .inline-weight-slider::-webkit-slider-thumb {
    background: var(--accent);
  }

  .archetype-popup .inline-weight-slider::-moz-range-thumb {
    background: var(--accent);
  }

  .inline-weight-val {
    font-size: 12px;
    font-weight: 700;
    color: #c4b5fd;
    min-width: 32px;
    text-align: right;
    font-variant-numeric: tabular-nums;
  }

  .archetype-popup .inline-weight-val {
    color: var(--accent-hover);
  }

  .popup-option-item {
    display: flex;
    align-items: center;
    justify-content: flex-start;
    gap: 10px;
    padding: 7px 10px;
    border-radius: 8px;
    background: transparent;
    border: none;
    color: #F7ECF2;
    cursor: pointer;
    text-align: left;
    transition: background 0.12s ease;
    width: 100%;
    box-sizing: border-box;
  }

  .popup-option-item:hover {
    background: rgba(255, 255, 255, 0.08);
  }

  .popup-option-item.selected {
    background: rgba(139, 92, 246, 0.18);
    color: #f3e8ff;
  }

  .archetype-popup .popup-option-item.selected {
    background: color-mix(in srgb, var(--accent) 18%, transparent);
    color: #fdf2f8;
  }

  .option-main {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
    text-align: left;
  }

  .option-label {
    font-size: 12px;
    font-weight: 600;
    line-height: 1.2;
  }

  .option-desc {
    font-size: 10px;
    color: #998094;
    line-height: 1.25;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .popup-option-item.selected .option-desc {
    color: #E6D3DF;
  }

  .option-check {
    font-size: 13px;
    font-weight: 700;
    color: #a78bfa;
    flex-shrink: 0;
    margin-left: auto;
  }

  .active-personas-wrap {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
  }

  .add-more-personas-btn {
    background: rgba(255, 255, 255, 0.05);
    border: 1px dashed rgba(255, 255, 255, 0.2);
    color: #998094;
    font-size: 11px;
    padding: 3px 8px;
    border-radius: 12px;
    cursor: pointer;
    transition: all 0.15s;
  }

  .add-more-personas-btn:hover {
    background: rgba(255, 255, 255, 0.12);
    color: #fff;
  }

  .go-gallery-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(139, 92, 246, 0.2);
    border: 1.5px solid #8b5cf6;
    color: #f3e8ff;
    padding: 8px 16px;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    box-shadow: 0 2px 8px rgba(139, 92, 246, 0.25);
    transition: all 0.2s;
  }

  .go-gallery-btn:hover {
    background: #8b5cf6;
    color: #ffffff;
    box-shadow: 0 4px 14px rgba(139, 92, 246, 0.4);
    transform: translateY(-1px);
  }

  .option-check-icon {
    width: 18px;
    height: 18px;
    border-radius: 4px;
    border: 1.5px solid rgba(255, 255, 255, 0.25);
    background: rgba(255, 255, 255, 0.04);
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    box-sizing: border-box;
    transition: all 0.15s ease;
    color: #ffffff;
  }

  .option-check-icon.radio {
    border-radius: 50%;
  }

  .option-check-icon.checked {
    background: var(--accent);
    border-color: var(--accent);
    color: #ffffff;
    box-shadow: 0 0 8px color-mix(in srgb, var(--accent) 35%, transparent);
  }

  .option-check-icon .check-svg {
    display: block;
  }

  .popup-menu-footer {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 6px 12px;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    margin-top: 4px;
    background: rgba(0, 0, 0, 0.2);
  }

  .multi-char-isolate-row {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 8px 12px;
    border: none;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    background: rgba(139, 92, 246, 0.08);
    color: inherit;
    text-align: left;
    cursor: pointer;
    transition: background 0.15s ease;
  }

  .multi-char-isolate-row:hover {
    background: rgba(139, 92, 246, 0.15);
  }

  .multi-char-isolate-row:not(.active) {
    background: rgba(255, 255, 255, 0.02);
    opacity: 0.78;
  }

  .multi-char-isolate-text {
    display: flex;
    flex-direction: column;
    gap: 1px;
    min-width: 0;
  }

  .multi-char-isolate-label {
    font-size: 11.5px;
    font-weight: 600;
    color: #f3e8ff;
    line-height: 1.25;
  }

  .multi-char-isolate-sub {
    font-size: 10.5px;
    color: #c4b5fd;
    line-height: 1.2;
  }

  .popup-count-hint {
    font-size: 11px;
    color: #998094;
  }

  .popup-done-btn {
    background: #8b5cf6;
    color: #fff;
    border: none;
    border-radius: 6px;
    font-size: 11px;
    font-weight: 600;
    padding: 4px 12px;
    cursor: pointer;
    transition: background 0.15s;
  }

  .popup-done-btn:hover {
    background: #7c3aed;
  }

  .aspect-chips {
    display: flex;
    align-items: center;
    gap: 4px;
    height: 28px;
    width: 100%;
    box-sizing: border-box;
  }

  .aspect-chip {
    flex: 1 1 0;
    min-width: 0;
    height: 28px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    box-sizing: border-box;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.08);
    color: #E6D3DF;
    font-size: 11px;
    padding: 0 5px;
    border-radius: 8px;
    cursor: pointer;
    transition: all 0.15s;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .aspect-frame-icon {
    flex: 0 0 auto;
    fill: color-mix(in srgb, currentColor 10%, transparent);
    stroke: currentColor;
    stroke-width: 1.5;
    opacity: 0.78;
    transition: opacity 0.15s, fill 0.15s;
  }

  .aspect-chip:hover .aspect-frame-icon {
    opacity: 1;
  }

  .aspect-chip.active {
    background: rgba(139, 92, 246, 0.25);
    border-color: #8b5cf6;
    color: #f3e8ff;
    font-weight: 600;
  }

  .aspect-chip.active .aspect-frame-icon {
    opacity: 1;
    fill: color-mix(in srgb, currentColor 24%, transparent);
  }

  /* Active Modifiers Bar */
  .active-modifiers-bar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 8px;
    margin-bottom: 8px;
    padding: 0 2px;
  }

  .active-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 11px;
    font-weight: 500;
    padding: 3px 8px;
    border-radius: 12px;
    line-height: 1.2;
    transition: all 0.2s ease;
  }

  .persona-pill {
    background: rgba(139, 92, 246, 0.2);
    border: 1px solid rgba(139, 92, 246, 0.4);
    color: #ddd6fe;
  }

  .style-pill {
    background: color-mix(in srgb, var(--accent) 20%, transparent);
    border: 1px solid color-mix(in srgb, var(--accent) 35%, transparent);
    color: #FBCFE8;
  }

  .archetype-pill {
    background: color-mix(in srgb, var(--accent) 20%, transparent);
    border: 1px solid color-mix(in srgb, var(--accent) 40%, transparent);
    color: #fbcfe8;
  }

  .pill-remove-btn {
    background: transparent;
    border: none;
    color: inherit;
    opacity: 0.7;
    cursor: pointer;
    font-size: 10px;
    padding: 0 2px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
  }

  .pill-remove-btn:hover {
    opacity: 1;
  }


  /* Tokens Preview Panel */
  .tokens-preview-panel {
    background: rgba(15, 10, 16, 0.95);
    border: 1px solid rgba(153, 128, 148, 0.2);
    border-radius: 10px;
    padding: 10px 12px;
    margin-bottom: 8px;
    font-size: 11px;
    line-height: 1.5;
    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4);
  }

  .tokens-preview-header {
    margin-bottom: 6px;
  }

  .preview-title {
    font-weight: 600;
    color: #c4b5fd;
    font-size: 11px;
    letter-spacing: 0.2px;
  }

  .tokens-preview-body {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .token-row {
    display: flex;
    align-items: baseline;
    gap: 6px;
    word-break: break-word;
  }

  .token-badge {
    display: inline-block;
    flex-shrink: 0;
    font-size: 10px;
    font-weight: 600;
    padding: 1px 6px;
    border-radius: 6px;
  }

  .token-badge-persona {
    background: rgba(139, 92, 246, 0.25);
    color: #c4b5fd;
  }

  .token-badge-ref {
    background: color-mix(in srgb, var(--accent) 25%, transparent);
    color: #F9A8D4;
    border: 1px solid color-mix(in srgb, var(--accent) 40%, transparent);
  }

  .token-badge-style {
    background: color-mix(in srgb, var(--accent) 25%, transparent);
    color: #F9A8D4;
  }

  .token-badge-archetype {
    background: color-mix(in srgb, var(--accent) 25%, transparent);
    color: var(--accent-hover);
  }

  .token-badge-user {
    background: rgba(34, 197, 94, 0.25);
    color: #86efac;
  }

  .token-text {
    color: #E6D3DF;
    font-size: 11px;
  }

  /* Composer Input (unified full-width textarea + bottom toolbar with +Persona/+Photo and brand Generate icon) */
  .composer-input-row {
    display: flex;
    flex-direction: column;
    gap: 6px;
    align-items: stretch;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 16px;
    padding: 10px 10px 6px 14px;
    box-sizing: border-box;
    transition: border-color 0.2s, box-shadow 0.2s;
  }

  .composer-input-row:focus-within {
    border-color: #8b5cf6;
    box-shadow: 0 0 0 2px rgba(139, 92, 246, 0.18);
  }

  .composer-input-row.disabled {
    opacity: 0.65;
  }

  .prompt-textarea {
    flex: none;
    width: 100%;
    min-width: 0;
    display: block;
    margin: 0;
    background: transparent;
    border: none;
    border-radius: 0;
    color: #fff;
    padding: 2px 4px 2px 0;
    font-size: 14px;
    font-family: inherit;
    resize: none;
    line-height: 22px;
    height: 28px;
    min-height: 28px;
    max-height: 150px;
    box-sizing: border-box;
    outline: none;
    overflow-y: hidden;
  }

  .prompt-textarea:focus {
    border-color: transparent;
  }

  .composer-bottom-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    min-height: 36px;
  }

  .composer-actions {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }

  /* Prompts Popup */
  .prompts-popup {
    position: absolute;
    bottom: calc(100% + 10px);
    left: 20px;
    right: 20px;
    max-width: 820px;
    margin: 0 auto;
    background: var(--bg-secondary, #1A121D);
    border: 1px solid rgba(255, 255, 255, 0.15);
    border-radius: 16px;
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.5);
    backdrop-filter: blur(24px);
    z-index: 60;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    animation: popIn 0.2s cubic-bezier(0.16, 1, 0.3, 1);
  }

  @keyframes popIn {
    from {
      opacity: 0;
      transform: translateY(8px) scale(0.96);
    }
    to {
      opacity: 1;
      transform: translateY(0) scale(1);
    }
  }

  .prompts-popup-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px 16px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  }

  .prompts-header-title {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 0.85rem;
    font-weight: 600;
    color: #ffffff;
  }

  .prompts-popup-close {
    background: transparent;
    border: none;
    color: #998094;
    cursor: pointer;
    padding: 4px;
    display: flex;
    align-items: center;
    justify-content: center;
    border-radius: 6px;
    transition: color 0.15s ease;
  }

  .prompts-popup-close:hover {
    color: #ffffff;
  }

  .prompts-search-wrap {
    padding: 8px 14px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  }

  .prompts-search-input {
    width: 100%;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-radius: 8px;
    padding: 6px 12px;
    font-size: 0.82rem;
    color: #ffffff;
    outline: none;
    box-sizing: border-box;
  }

  .prompts-search-input:focus {
    border-color: #8b5cf6;
  }

  .prompts-popup-list {
    max-height: 280px;
    overflow-y: auto;
    padding: 6px;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .prompt-item {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 8px 12px;
    border-radius: 10px;
    cursor: pointer;
    transition: background 0.15s ease;
  }

  .prompt-item:hover {
    background: rgba(255, 255, 255, 0.08);
  }

  .prompt-item-content {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .prompt-item-text {
    font-size: 0.86rem;
    color: #ffffff;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .prompt-item-meta {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 0.72rem;
    color: #998094;
  }

  .prompt-style-badge {
    background: rgba(139, 92, 246, 0.2);
    color: var(--accent-hover);
    padding: 1px 6px;
    border-radius: 4px;
    font-weight: 500;
    text-transform: capitalize;
  }

  .prompt-time {
    font-size: 0.72rem;
    color: #998094;
  }

  .prompt-delete-btn {
    background: transparent;
    border: none;
    color: #998094;
    cursor: pointer;
    padding: 6px;
    border-radius: 6px;
    display: flex;
    align-items: center;
    justify-content: center;
    opacity: 0;
    transition: all 0.15s ease;
  }

  .prompt-item:hover .prompt-delete-btn {
    opacity: 1;
  }

  .prompt-delete-btn:hover {
    color: #ef4444;
    background: rgba(239, 68, 68, 0.15);
  }

  .prompts-empty-state {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 8px;
    padding: 32px 16px;
    color: #998094;
    font-size: 0.85rem;
  }


  .generate-submit-btn {
    width: 38px;
    height: 38px;
    padding: 0;
    border-radius: 50%;
    background: transparent;
    border: none;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
    cursor: pointer;
    transition: transform 0.18s ease, background 0.18s ease, filter 0.18s ease, opacity 0.18s ease;
  }

  .generate-submit-btn .imagine-gen-svg {
    display: block;
    overflow: visible;
    filter: drop-shadow(0 0 6px rgba(192, 132, 252, 0.35));
    transition: filter 0.18s ease, transform 0.18s ease;
  }

  .generate-submit-btn .imagine-ring-idle {
    opacity: 1;
    transition: opacity 0.28s ease;
  }

  .generate-submit-btn .imagine-orbit-spin {
    transform-origin: 0px 0px;
  }

  .generate-submit-btn .imagine-comet-tail {
    opacity: 0;
    transition: opacity 0.28s ease;
  }

  .generate-submit-btn .imagine-star-main {
    fill: url(#studioGenSparkDark);
    transform-origin: 0px 0px;
  }

  .generate-submit-btn .imagine-star-accent {
    fill: #FDE047;
    transform-origin: 13.79px -10.77px;
    transition: transform 0.25s ease, filter 0.25s ease;
  }

  .generate-submit-btn:hover:not(:disabled) {
    background: rgba(192, 132, 252, 0.14);
    transform: scale(1.06);
  }

  .generate-submit-btn:hover:not(:disabled) .imagine-gen-svg {
    filter: drop-shadow(0 0 10px rgba(236, 72, 153, 0.6));
  }

  .generate-submit-btn:active:not(:disabled) {
    transform: scale(0.96);
  }

  .generate-submit-btn:disabled:not(.busy) {
    opacity: 0.35;
    filter: saturate(0.25);
    cursor: not-allowed;
  }

  .generate-submit-btn.busy {
    background: transparent;
    cursor: progress;
  }

  .generate-submit-btn.busy .imagine-gen-svg {
    filter: drop-shadow(0 0 10px rgba(236, 72, 153, 0.65));
  }

  .generate-submit-btn.busy .imagine-ring-idle {
    opacity: 0;
  }

  .generate-submit-btn.busy .imagine-comet-tail {
    opacity: 1;
  }

  .generate-submit-btn.busy .imagine-orbit-spin {
    animation: imagineOrbitSpin 1.35s linear infinite;
  }

  .generate-submit-btn.busy .imagine-star-main {
    animation: imagineStarPulse 1.8s ease-in-out infinite;
  }

  .generate-submit-btn.busy .imagine-star-accent {
    transform: scale(1.16);
    filter: drop-shadow(0 0 4px rgba(253, 224, 71, 0.95));
  }

  @keyframes imagineOrbitSpin {
    from { transform: rotate(0deg); }
    to { transform: rotate(360deg); }
  }

  @keyframes imagineStarPulse {
    0%, 100% { transform: scale(1); opacity: 1; }
    50% { transform: scale(0.88); opacity: 0.78; }
  }

  .spinner {
    display: inline-block;
    width: 14px;
    height: 14px;
    border: 2px solid rgba(255, 255, 255, 0.3);
    border-top-color: #fff;
    border-radius: 50%;
    box-sizing: border-box;
    animation: spin 0.8s linear infinite;
  }

  /* Modal */
  .modal-backdrop {
    position: fixed;
    inset: 0;
    background: rgba(0, 0, 0, 0.7);
    backdrop-filter: blur(8px);
    z-index: 100;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px;
  }

  .persona-modal-card {
    background: var(--bg-secondary, #1A121D);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 16px;
    width: 100%;
    max-width: 540px;
    max-height: 90vh;
    overflow-y: auto;
    box-shadow: 0 20px 50px rgba(0, 0, 0, 0.6);
  }

  .modal-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 16px 20px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  }

  .modal-header h3 {
    margin: 0;
    font-size: 17px;
  }

  .ai-factory-title {
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .ai-icon {
    font-size: 20px;
  }

  .modal-close-btn {
    background: transparent;
    border: none;
    color: #998094;
    cursor: pointer;
    font-size: 16px;
  }

  .modal-body {
    padding: 20px;
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  .modal-field {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .modal-field label {
    font-size: 12px;
    font-weight: 600;
    color: #E6D3DF;
  }

  .modal-input, .modal-textarea {
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 8px;
    color: #fff;
    padding: 8px 12px;
    font-size: 13px;
    font-family: inherit;
    outline: none;
  }

  .modal-input.small, .modal-textarea.small {
    padding: 6px 10px;
    font-size: 12px;
  }

  .modal-textarea {
    resize: vertical;
  }

  .modal-input:focus, .modal-textarea:focus {
    border-color: #8b5cf6;
  }

  .field-hint {
    font-size: 11px;
    color: #7D6376;
  }

  .avatar-upload-row {
    display: flex;
    align-items: center;
    gap: 12px;
  }

  .avatar-generator-card {
    display: flex;
    align-items: flex-start;
    gap: 14px;
    padding: 12px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
  }

  .avatar-preview-container {
    flex-shrink: 0;
  }

  .avatar-preview-box {
    width: 68px;
    height: 68px;
    border-radius: 12px;
    object-fit: cover;
    border: 1.5px solid rgba(139, 92, 246, 0.5);
    display: block;
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.3);
  }

  .avatar-loading-box {
    width: 68px;
    height: 68px;
    border-radius: 12px;
    background: rgba(139, 92, 246, 0.1);
    border: 1.5px dashed rgba(139, 92, 246, 0.6);
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    font-size: 10px;
    color: var(--accent-hover);
    gap: 4px;
  }

  .avatar-spinner {
    font-size: 18px;
    animation: avatarSpin 1.5s linear infinite;
  }

  @keyframes avatarSpin {
    0% { transform: rotate(0deg); }
    100% { transform: rotate(360deg); }
  }

  .avatar-empty-box {
    width: 68px;
    height: 68px;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.05);
    border: 1px dashed rgba(255, 255, 255, 0.15);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 26px;
    color: #7D6376;
  }

  .avatar-actions-col {
    display: flex;
    flex-direction: column;
    gap: 10px;
    flex: 1;
    min-width: 0;
  }

  .avatar-controls-row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .archetype-select {
    flex: 1;
    min-width: 140px;
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 8px;
    color: #F7ECF2;
    padding: 7px 10px;
    font-size: 12px;
    outline: none;
    cursor: pointer;
  }

  .archetype-select:focus {
    border-color: #8b5cf6;
  }

  .archetype-select option {
    background: var(--bg-secondary, #1A121D);
    color: #fff;
  }

  .generate-avatar-btn {
    background: var(--accent-gradient);
    color: #ffffff;
    border: none;
    border-radius: 8px;
    padding: 7px 14px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
    transition: all 0.15s ease;
    box-shadow: 0 2px 8px rgba(124, 58, 237, 0.3);
  }

  .generate-avatar-btn:hover:not(:disabled) {
    background: linear-gradient(135deg, #8b5cf6, #9333EA);
    transform: translateY(-1px);
    box-shadow: 0 4px 12px rgba(124, 58, 237, 0.4);
  }

  .generate-avatar-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
    transform: none;
  }

  .avatar-manual-upload {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .upload-hint {
    font-size: 11px;
    color: #998094;
  }

  .modal-label-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }

  .vision-inline-link {
    background: transparent;
    border: none;
    color: #a78bfa;
    font-size: 11px;
    font-weight: 500;
    cursor: pointer;
    padding: 0;
    transition: color 0.15s;
    text-decoration: underline;
    text-underline-offset: 2px;
  }

  .vision-inline-link:hover:not(:disabled) {
    color: var(--accent-hover);
  }

  .vision-inline-link:disabled {
    opacity: 0.6;
    cursor: wait;
    text-decoration: none;
  }

  .vision-analyze-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    background: rgba(139, 92, 246, 0.15);
    border: 1px solid rgba(139, 92, 246, 0.4);
    color: var(--accent-hover);
    padding: 6px 12px;
    border-radius: 8px;
    font-size: 11px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.15s ease;
    margin-top: 4px;
    width: fit-content;
  }

  .vision-analyze-btn:hover:not(:disabled) {
    background: rgba(139, 92, 246, 0.28);
    border-color: var(--accent);
    color: #ffffff;
  }

  .vision-analyze-btn:disabled {
    opacity: 0.6;
    cursor: wait;
  }

  .file-input {
    font-size: 12px;
    color: #998094;
  }

  /* AI Factory Archetypes */
  .archetype-grid {
    display: grid;
    grid-template-columns: repeat(2, 1fr);
    gap: 8px;
  }

  .archetype-card {
    display: flex;
    flex-direction: column;
    align-items: flex-start;
    padding: 10px 12px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    cursor: pointer;
    text-align: left;
    transition: all 0.15s;
  }

  .archetype-card:hover {
    background: rgba(255, 255, 255, 0.08);
    border-color: rgba(167, 139, 250, 0.3);
  }

  .archetype-card.active {
    background: rgba(139, 92, 246, 0.15);
    border-color: #8b5cf6;
    box-shadow: 0 0 12px rgba(139, 92, 246, 0.25);
  }

  .arch-name {
    font-size: 13px;
    font-weight: 600;
    color: #fff;
    margin-bottom: 2px;
  }

  .arch-hint {
    font-size: 11px;
    color: #998094;
    line-height: 1.3;
  }

  .ai-factory-action-row {
    margin-top: 4px;
  }

  .generate-ai-persona-btn {
    width: 100%;
    padding: 10px 16px;
    border-radius: 10px;
    background: var(--accent-gradient);
    border: none;
    color: #fff;
    font-weight: 600;
    font-size: 13px;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    box-shadow: 0 4px 14px rgba(124, 58, 237, 0.35);
  }

  .generate-ai-persona-btn:hover:not(:disabled) {
    opacity: 0.95;
    transform: translateY(-1px);
  }

  .generated-persona-card {
    display: flex;
    gap: 14px;
    padding: 12px;
    background: rgba(0, 0, 0, 0.3);
    border: 1px solid rgba(255, 255, 255, 0.1);
    border-radius: 12px;
    margin-top: 6px;
  }

  .gen-avatar-col {
    width: 90px;
    flex-shrink: 0;
  }

  .gen-avatar-img {
    width: 90px;
    height: 115px;
    object-fit: cover;
    border-radius: 8px;
    border: 1px solid rgba(255, 255, 255, 0.15);
  }

  .gen-avatar-empty {
    width: 90px;
    height: 115px;
    display: flex;
    align-items: center;
    justify-content: center;
    background: rgba(255, 255, 255, 0.05);
    border-radius: 8px;
    font-size: 32px;
  }

  .gen-info-col {
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .gen-field {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .gen-label {
    font-size: 11px;
    color: #998094;
    font-weight: 600;
  }

  .modal-footer {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 10px;
    padding: 14px 20px;
    background: rgba(0, 0, 0, 0.2);
    border-top: 1px solid rgba(255, 255, 255, 0.08);
  }

  .cancel-btn {
    background: transparent;
    border: 1px solid rgba(255, 255, 255, 0.1);
    color: #998094;
    padding: 7px 14px;
    border-radius: 8px;
    font-size: 13px;
    cursor: pointer;
  }

  .modal-footer-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .chat-save-btn {
    background: rgba(139, 92, 246, 0.18);
    border: 1px solid rgba(167, 139, 250, 0.42);
    color: #f3e8ff;
    padding: 7px 14px;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .chat-save-btn:hover:not(:disabled) {
    background: rgba(139, 92, 246, 0.34);
    border-color: #a78bfa;
    color: #ffffff;
  }

  .chat-save-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  .save-btn {
    background: var(--accent-gradient);
    border: none;
    color: #fff;
    padding: 7px 18px;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }

  .save-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  /* =========================================================================
     LIGHT THEME OVERRIDES (matches rest of SVAR / OnMyChat)
     ========================================================================= */
  .krea-studio-root.light-theme {
    background: #F7ECF2;
    color: #0F0A10;
  }

  /* Header */
  .krea-studio-root.light-theme .studio-header {
    background: #FCF7FA;
    border-bottom: 1px solid #F2E5ED;
  }

  .krea-studio-root.light-theme .sidebar-toggle-btn {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .sidebar-toggle-btn:hover {
    background: #F2E5ED;
    color: #0F0A10;
  }

  .krea-studio-root.light-theme .turbo-pill {
    background: #ede9fe;
    color: #6d28d9;
    border-color: #ddd6fe;
  }

  .krea-studio-root.light-theme .header-subtitle {
    color: #7D6376;
  }

  .krea-studio-root.light-theme .header-tabs {
    background: #F2E5ED;
    border-color: #E6D3DF;
  }

  .krea-studio-root.light-theme .tab-btn {
    color: #664D5F;
  }
  .krea-studio-root.light-theme .tab-btn:hover {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .tab-btn.active {
    background: #ffffff;
    color: #0F0A10;
    box-shadow: 0 1px 4px rgba(0, 0, 0, 0.12);
  }
  .krea-studio-root.light-theme .tab-btn .badge {
    background: #F2E5ED;
    color: #664D5F;
  }
  .krea-studio-root.light-theme .tab-btn.active .badge {
    background: #F7ECF2;
    color: #0F0A10;
  }

  .krea-studio-root.light-theme .icon-btn {
    border-color: #E6D3DF;
    color: #7D6376;
  }
  .krea-studio-root.light-theme .icon-btn:hover {
    background: #F2E5ED;
    color: #0F0A10;
  }

  /* Main & Sections */
  .krea-studio-root.light-theme .section-desc h3 {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .section-desc p {
    color: #7D6376;
  }

  /* Personas */
  .krea-studio-root.light-theme .persona-card {
    background: #ffffff;
    border-color: rgba(0, 0, 0, 0.08);
    box-shadow: 0 2px 10px rgba(0, 0, 0, 0.04);
  }
  .krea-studio-root.light-theme .persona-card:hover {
    background: #ffffff;
    border-color: #8b5cf6;
    box-shadow: 0 6px 18px rgba(139, 92, 246, 0.15);
  }
  .krea-studio-root.light-theme .persona-card.selected {
    border-color: #8b5cf6;
    background: #f5f3ff;
    box-shadow: 0 0 0 2px rgba(139, 92, 246, 0.3), 0 6px 18px rgba(139, 92, 246, 0.12);
  }
  .krea-studio-root.light-theme .persona-name {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .persona-title-chip {
    color: #7c3aed;
    background: #ede9fe;
  }
  .krea-studio-root.light-theme .persona-passport {
    color: #664D5F;
  }
  .krea-studio-root.light-theme .persona-actions {
    border-top-color: #F7ECF2;
  }
  .krea-studio-root.light-theme .card-action-btn {
    background: #F7ECF2;
    color: #352339;
  }
  .krea-studio-root.light-theme .card-action-btn:hover {
    background: #F2E5ED;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .card-action-btn.select-btn.active {
    background: #8b5cf6;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .card-action-btn.chat-btn {
    background: #ede9fe;
    border-color: #c4b5fd;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .card-action-btn.chat-btn:hover {
    background: #7c3aed;
    border-color: #6d28d9;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .card-action-btn.call-btn {
    background: #d1fae5;
    border-color: #6ee7b7;
    color: #065f46;
  }
  .krea-studio-root.light-theme .card-action-btn.call-btn:hover {
    background: #059669;
    border-color: #047857;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .persona-modal-tabs {
    border-bottom-color: #e5e7eb;
  }
  .krea-studio-root.light-theme .persona-modal-tab {
    color: #4b5563;
  }
  .krea-studio-root.light-theme .persona-modal-tab:hover {
    background: #f3f4f6;
    color: #111827;
  }
  .krea-studio-root.light-theme .persona-modal-tab.active {
    background: #ede9fe;
    border-color: #c4b5fd;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .persona-render-section {
    background: #f5f3ff;
    border-color: #ddd6fe;
  }
  .krea-studio-root.light-theme .persona-combo-trigger {
    background: #ffffff;
    border-color: #d1d5db;
    color: #1f2937;
  }
  .krea-studio-root.light-theme .persona-combo-trigger:hover,
  .krea-studio-root.light-theme .persona-combo-trigger.open {
    border-color: #8b5cf6;
    background: #ffffff;
  }
  .krea-studio-root.light-theme .persona-combo-tag {
    background: #ede9fe;
    border-color: #c4b5fd;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .persona-combo-menu {
    background: #ffffff;
    border-color: #c4b5fd;
    box-shadow: 0 8px 20px rgba(15, 10, 16, 0.12);
  }
  .krea-studio-root.light-theme .persona-combo-item {
    color: #1f2937;
  }
  .krea-studio-root.light-theme .persona-combo-item:hover {
    background: #f3f4f6;
  }
  .krea-studio-root.light-theme .persona-combo-item.active {
    background: #ede9fe;
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .persona-combo-check {
    border-color: #cbd5e1;
  }
  .krea-studio-root.light-theme .persona-voice-section {
    background: #ecfdf5;
    border-color: #a7f3d0;
  }
  .krea-studio-root.light-theme .persona-voice-title {
    color: #064e3b;
  }
  .krea-studio-root.light-theme .persona-voice-badge {
    color: #047857;
  }
  .krea-studio-root.light-theme .persona-voice-action-btn {
    background: #ffffff;
    border-color: #d1d5db;
    color: #1f2937;
  }
  .krea-studio-root.light-theme .persona-voice-action-btn:hover:not(:disabled) {
    background: #f3f4f6;
  }
  .krea-studio-root.light-theme .persona-voice-action-btn.preview {
    background: #d1fae5;
    border-color: #6ee7b7;
    color: #065f46;
  }
  .krea-studio-root.light-theme .persona-voice-action-btn.preview:hover,
  .krea-studio-root.light-theme .persona-voice-action-btn.preview.active {
    background: #059669;
    border-color: #047857;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .persona-voice-mini-btn {
    background: #ffffff;
    border-color: #d1d5db;
    color: #374151;
  }
  .krea-studio-root.light-theme .persona-voice-mini-btn.danger:hover {
    background: #fee2e2;
    border-color: #fca5a5;
    color: #b91c1c;
  }
  .krea-studio-root.light-theme .persona-voice-status {
    background: #f3f4f6;
    color: #1f2937;
  }
  .krea-studio-root.light-theme .persona-voice-status.success {
    background: #d1fae5;
    color: #065f46;
  }
  .krea-studio-root.light-theme .persona-voice-status.error {
    background: #fee2e2;
    color: #991b1b;
  }
  .krea-studio-root.light-theme .chat-save-btn {
    background: #ede9fe;
    border-color: #c4b5fd;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .chat-save-btn:hover:not(:disabled) {
    background: #7c3aed;
    border-color: #6d28d9;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .card-action-btn.danger:hover {
    background: #fee2e2;
    color: #dc2626;
  }
  .krea-studio-root.light-theme .go-gallery-btn {
    background: #ede9fe;
    border: 1.5px solid #8b5cf6;
    color: #5b21b6;
    box-shadow: 0 1px 4px rgba(139, 92, 246, 0.15);
  }
  .krea-studio-root.light-theme .go-gallery-btn:hover {
    background: #7c3aed;
    border-color: #6d28d9;
    color: #ffffff;
    box-shadow: 0 4px 14px rgba(109, 40, 217, 0.3);
  }
  .krea-studio-root.light-theme .add-more-personas-btn {
    background: #FCF7FA;
    border-color: #E6D3DF;
    color: #7D6376;
  }
  .krea-studio-root.light-theme .add-more-personas-btn:hover {
    background: #ede9fe;
    border-color: #8b5cf6;
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .add-new-slot {
    border-color: #E6D3DF;
    background: #ffffff;
  }
  .krea-studio-root.light-theme .add-new-slot:hover {
    border-color: #8b5cf6;
    background: #faf5ff;
  }
  .krea-studio-root.light-theme .add-slot-circle {
    background: #ede9fe;
    color: #7c3aed;
  }
  .krea-studio-root.light-theme .add-slot-label {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .add-slot-hint {
    color: #7D6376;
  }

  /* Gallery */
  .krea-studio-root.light-theme .empty-gallery h3 {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .empty-gallery p {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .sug-pill {
    background: #ffffff;
    border-color: #E6D3DF;
    color: #6d28d9;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.05);
  }
  .krea-studio-root.light-theme .sug-pill:hover {
    background: #ede9fe;
    border-color: #a78bfa;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .gallery-card {
    background: #ffffff;
    border-color: rgba(0, 0, 0, 0.08);
    box-shadow: 0 3px 12px rgba(0, 0, 0, 0.05);
  }
  .krea-studio-root.light-theme .gallery-card:hover {
    border-color: #8b5cf6;
    box-shadow: 0 6px 20px rgba(0, 0, 0, 0.1);
  }
  .krea-studio-root.light-theme .card-footer-info {
    background: #ffffff;
    border-top: 1px solid #F7ECF2;
  }
  .krea-studio-root.light-theme .card-toolbar .toolbar-btn {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .card-toolbar .toolbar-btn:hover {
    background: color-mix(in srgb, var(--accent) 10%, transparent);
    color: #9333EA;
  }
  .krea-studio-root.light-theme .card-toolbar .card-delete-btn:hover {
    background: rgba(239, 68, 68, 0.12);
    color: #dc2626;
  }
  .krea-studio-root.light-theme .card-title {
    color: #1A121D;
  }
  .krea-studio-root.light-theme .placeholder-footer .persona-tag {
    background: #ede9fe;
    border-color: rgba(109, 40, 217, 0.2);
    color: #6d28d9;
  }

  /* Composer & Bottom Panel */
  .krea-studio-root.light-theme .studio-composer {
    background: linear-gradient(180deg, rgba(247, 236, 242, 0) 0%, rgba(247, 236, 242, 0.98) 25%);
    border-top: none;
    box-shadow: none;
  }
  .krea-studio-root.light-theme .active-persona-pill {
    background: #ede9fe;
    border-color: #c4b5fd;
  }
  .krea-studio-root.light-theme .pill-name {
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .pill-hint {
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .pill-clear-btn {
    color: #7c3aed;
  }
  .krea-studio-root.light-theme .pick-persona-btn,
  .krea-studio-root.light-theme .add-photo-pill,
  .krea-studio-root.light-theme .toggle-history-pill,
  .krea-studio-root.light-theme .toggle-tokens-btn,
  .krea-studio-root.light-theme .toggle-sliders-btn,
  .krea-studio-root.light-theme .advanced-gear-btn {
    background: #ffffff;
    border: 1px solid #c4b5fd;
    color: #6d28d9;
    box-shadow: 0 1px 3px rgba(109, 40, 217, 0.06);
  }
  .krea-studio-root.light-theme .pick-persona-btn:hover,
  .krea-studio-root.light-theme .add-photo-pill:hover:not(:disabled),
  .krea-studio-root.light-theme .toggle-history-pill:hover,
  .krea-studio-root.light-theme .toggle-tokens-btn:hover,
  .krea-studio-root.light-theme .toggle-sliders-btn:hover,
  .krea-studio-root.light-theme .advanced-gear-btn:hover {
    background: #f5f3ff;
    color: #5b21b6;
    border-color: #a78bfa;
  }
  .krea-studio-root.light-theme .add-photo-pill.active,
  .krea-studio-root.light-theme .toggle-history-pill.open,
  .krea-studio-root.light-theme .toggle-history-pill.active,
  .krea-studio-root.light-theme .toggle-tokens-btn.open,
  .krea-studio-root.light-theme .toggle-tokens-btn.active,
  .krea-studio-root.light-theme .toggle-sliders-btn.open,
  .krea-studio-root.light-theme .advanced-gear-btn.active {
    color: #6d28d9;
    border-color: #c4b5fd;
    background: #f5f3ff;
  }
  .krea-studio-root.light-theme .sliders-panel {
    background: #ffffff;
    border-color: #E6D3DF;
    box-shadow: 0 4px 20px rgba(0, 0, 0, 0.06);
  }
  .krea-studio-root.light-theme .slider-header,
  .krea-studio-root.light-theme .select-label {
    color: #664D5F;
  }
  .krea-studio-root.light-theme .slider-val {
    color: #7c3aed;
  }
  .krea-studio-root.light-theme .slider-ticks {
    color: #998094;
  }
  .krea-studio-root.light-theme .dropdown-trigger-btn {
    background: #ffffff;
    border-color: #E6D3DF;
    color: #1A121D;
  }

  .krea-studio-root.light-theme .dropdown-trigger-btn:hover {
    background: #FCF7FA;
    border-color: #998094;
  }

  .krea-studio-root.light-theme .dropdown-trigger-btn.active {
    background: #ede9fe;
    border-color: #8b5cf6;
    color: #5b21b6;
    box-shadow: 0 0 0 2px rgba(139, 92, 246, 0.15);
  }

  .krea-studio-root.light-theme .dropdown-trigger-btn.has-style {
    background: #ede9fe;
    border-color: #a78bfa;
    color: #5b21b6;
  }

  .krea-studio-root.light-theme .dropdown-trigger-btn.has-archetype {
    background: #fdf2f8;
    color: #be185d;
  }

  .krea-studio-root.light-theme .inline-weight-slider {
    background: #E6D3DF;
    accent-color: #7c3aed;
  }

  .krea-studio-root.light-theme .inline-weight-slider::-webkit-slider-thumb {
    background: #7c3aed;
    border: 2px solid #ffffff;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.25);
  }

  .krea-studio-root.light-theme .inline-weight-slider::-moz-range-thumb {
    background: #7c3aed;
    border: 2px solid #ffffff;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.25);
  }

  .krea-studio-root.light-theme .archetype-popup .inline-weight-slider {
    accent-color: #db2777;
  }

  .krea-studio-root.light-theme .archetype-popup .inline-weight-slider::-webkit-slider-thumb {
    background: #db2777;
    border: 2px solid #ffffff;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.25);
  }

  .krea-studio-root.light-theme .archetype-popup .inline-weight-slider::-moz-range-thumb {
    background: #db2777;
    border: 2px solid #ffffff;
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.25);
  }

  .krea-studio-root.light-theme .inline-weight-val {
    color: #5b21b6;
    font-weight: 700;
  }

  .krea-studio-root.light-theme .archetype-popup .inline-weight-val {
    color: #9d174d;
    font-weight: 700;
  }

  .krea-studio-root.light-theme .popup-menu-footer {
    border-top-color: #F7ECF2;
    background: #ffffff;
  }

  .krea-studio-root.light-theme .multi-char-isolate-row {
    border-top-color: #F3E4EE;
    background: #F8F3FF;
  }

  .krea-studio-root.light-theme .multi-char-isolate-row:hover {
    background: #F1E7FE;
  }

  .krea-studio-root.light-theme .multi-char-isolate-row:not(.active) {
    background: #FDFBFD;
    opacity: 0.82;
  }

  .krea-studio-root.light-theme .multi-char-isolate-label {
    color: #3B1D5A;
  }

  .krea-studio-root.light-theme .multi-char-isolate-sub {
    color: #6D28D9;
  }

  .krea-studio-root.light-theme .popup-count-hint {
    color: #664D5F;
  }

  .krea-studio-root.light-theme .detail-val,
  .krea-studio-root.light-theme .slider-val {
    color: #6d28d9;
    font-weight: 700;
  }

  .krea-studio-root.light-theme .detail-header,
  .krea-studio-root.light-theme .slider-header {
    color: #664D5F;
  }

  .krea-studio-root.light-theme .detail-ticks,
  .krea-studio-root.light-theme .slider-ticks {
    color: #7D6376;
  }

  .krea-studio-root.light-theme .slider-input {
    background: #E6D3DF;
  }

  .krea-studio-root.light-theme .option-check {
    color: #7c3aed;
  }

  .krea-studio-root.light-theme .archetype-popup .option-check {
    color: #db2777;
  }

  .krea-studio-root.light-theme .option-check-icon {
    border-color: #E6D3DF;
    background: #ffffff;
  }

  .krea-studio-root.light-theme .option-check-icon.checked {
    background: #7c3aed;
    border-color: #7c3aed;
    color: #ffffff;
    box-shadow: 0 1px 3px rgba(124, 58, 237, 0.25);
  }

  .krea-studio-root.light-theme .archetype-popup .option-check-icon.checked {
    background: var(--accent);
    border-color: var(--accent);
    color: #ffffff;
    box-shadow: 0 1px 3px color-mix(in srgb, var(--accent) 25%, transparent);
  }

  .krea-studio-root.light-theme .aspect-chip {
    background: #F7ECF2;
    border-color: #F2E5ED;
    color: #664D5F;
  }
  .krea-studio-root.light-theme .aspect-chip:hover {
    background: #F2E5ED;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .aspect-chip.active {
    background: #ede9fe;
    border-color: #8b5cf6;
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .pill-toggle-wrapper {
    background: #F7ECF2;
    border-color: #E6D3DF;
  }
  .krea-studio-root.light-theme .pill-btn {
    color: #664D5F;
  }
  .krea-studio-root.light-theme .pill-btn:hover {
    color: #0F0A10;
    background: #F2E5ED;
  }
  .krea-studio-root.light-theme .pill-btn.active {
    background: var(--accent-gradient);
    color: #ffffff;
    box-shadow: 0 2px 6px rgba(124, 58, 237, 0.25);
  }
  .krea-studio-root.light-theme .model-pill-hint {
    color: #6d28d9;
  }

  .krea-studio-root.light-theme .advanced-gear-btn svg {
    color: #7c3aed;
  }
  .krea-studio-root.light-theme .advanced-gear-btn:hover {
    background: #ede9fe;
    border-color: #8b5cf6;
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .advanced-gear-btn.active {
    background: #ede9fe;
    border-color: #7c3aed;
    color: #5b21b6;
    box-shadow: 0 0 0 2px rgba(124, 58, 237, 0.15);
  }
  .krea-studio-root.light-theme .advanced-popup {
    background: #ffffff;
    border-color: #F2E5ED;
    box-shadow: 0 16px 36px rgba(0, 0, 0, 0.12), 0 0 0 1px rgba(0, 0, 0, 0.05);
  }
  .krea-studio-root.light-theme .advanced-popup .setting-name {
    color: #1A121D;
  }
  .krea-studio-root.light-theme .advanced-popup .setting-val-badge {
    color: #6d28d9;
    background: #ede9fe;
    border-color: #c4b5fd;
  }
  .krea-studio-root.light-theme .advanced-popup .setting-subtext {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .advanced-popup .advanced-slider {
    background: #E6D3DF;
    accent-color: #7c3aed;
  }
  .krea-studio-root.light-theme .param-card {
    background: #FCF7FA;
    border-color: #F2E5ED;
  }
  .krea-studio-root.light-theme .persona-pill {
    background: #ede9fe;
    border-color: #c4b5fd;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .style-pill {
    background: #FCE7F3;
    border-color: #F9A8D4;
    color: #9D174D;
  }
  .krea-studio-root.light-theme .archetype-pill {
    background: #fce7f3;
    border-color: var(--accent-hover);
    color: #9d174d;
  }
  .krea-studio-root.light-theme .tokens-preview-panel {
    background: #ffffff;
    border-color: #E6D3DF;
    box-shadow: 0 4px 16px rgba(0, 0, 0, 0.08);
  }
  .krea-studio-root.light-theme .preview-title {
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .token-text {
    color: #352339;
  }
  .krea-studio-root.light-theme .composer-input-row {
    background: #ffffff;
    border-color: #E6D3DF;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.04);
  }
  .krea-studio-root.light-theme .composer-input-row:focus-within {
    border-color: #8b5cf6;
    box-shadow: 0 0 0 3px rgba(139, 92, 246, 0.15);
  }
  .krea-studio-root.light-theme .prompt-textarea {
    background: transparent;
    border-color: transparent;
    color: #0F0A10;
    box-shadow: none;
  }
  .krea-studio-root.light-theme .prompt-textarea::placeholder {
    color: #998094;
  }
  .krea-studio-root.light-theme .prompt-textarea:focus {
    border-color: transparent;
    box-shadow: none;
  }
  .krea-studio-root.light-theme .generate-submit-btn:hover:not(:disabled) {
    background: rgba(139, 92, 246, 0.1);
  }
  .krea-studio-root.light-theme .generate-submit-btn .imagine-gen-svg {
    filter: drop-shadow(0 1px 4px rgba(139, 92, 246, 0.25));
  }
  .krea-studio-root.light-theme .generate-submit-btn .imagine-star-main {
    fill: url(#studioGenSparkLight);
  }
  .krea-studio-root.light-theme .generate-submit-btn .imagine-star-accent {
    fill: #F59E0B;
  }
  .krea-studio-root.light-theme .generate-submit-btn.busy {
    background: transparent;
  }
  .krea-studio-root.light-theme .attached-refs-bar {
    background: #ffffff;
    border-color: #F2E5ED;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.04);
  }
  .krea-studio-root.light-theme .refs-label {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .ref-chip {
    background: #F7ECF2;
    border-color: #E6D3DF;
    color: #1A121D;
  }
  .krea-studio-root.light-theme .ref-chip.interactive:hover,
  .krea-studio-root.light-theme .ref-chip.open {
    background: #f5f3ff;
    border-color: #8b5cf6;
  }
  .krea-studio-root.light-theme .ref-chip-weight {
    background: #ede9fe;
    color: #6d28d9;
    border-color: #c4b5fd;
  }
  .krea-studio-root.light-theme .ref-weight-popover {
    background: #ffffff;
    border-color: #F2E5ED;
    box-shadow: 0 14px 34px rgba(15, 10, 16, 0.14), 0 0 0 1px rgba(15, 10, 16, 0.04);
  }
  .krea-studio-root.light-theme .ref-popover-header {
    border-bottom-color: #F7ECF2;
  }
  .krea-studio-root.light-theme .ref-popover-title {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .ref-popover-close {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .ref-popover-close:hover {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .ref-weight-popover .setting-name {
    color: #1A121D;
  }
  .krea-studio-root.light-theme .ref-weight-popover .setting-val-badge {
    color: #6d28d9;
    background: #ede9fe;
    border-color: #c4b5fd;
  }
  .krea-studio-root.light-theme .ref-weight-popover .setting-subtext {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .ref-weight-popover .advanced-slider {
    background: #E6D3DF;
    accent-color: #7c3aed;
  }
  .krea-studio-root.light-theme .add-ref-mini-btn {
    background: #ffffff;
    border-color: #E6D3DF;
    color: #664D5F;
  }
  .krea-studio-root.light-theme .add-ref-mini-btn:hover {
    background: #f5f3ff;
    border-color: #7c3aed;
    color: #7c3aed;
  }
  .krea-studio-root.light-theme .sdxl-ref-mode-badge {
    background: #f5f3ff;
    border-color: #ddd6fe;
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .sdxl-ref-mode-group {
    background: #F7ECF2;
    border-color: #F2E5ED;
  }
  .krea-studio-root.light-theme .sdxl-mode-pill {
    color: #664D5F;
  }
  .krea-studio-root.light-theme .sdxl-mode-pill:hover {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .sdxl-mode-pill.active {
    background: #ffffff;
    color: #6d28d9;
    box-shadow: 0 1px 3px rgba(15, 10, 16, 0.08);
  }
  .krea-studio-root.light-theme .sdxl-face-target-group {
    background: #F7ECF2;
    border-color: #F2E5ED;
  }
  .krea-studio-root.light-theme .sdxl-target-pill {
    color: #664D5F;
  }
  .krea-studio-root.light-theme .sdxl-target-pill:hover {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .sdxl-target-pill.active {
    background: #ffffff;
    color: #6d28d9;
    box-shadow: 0 1px 3px rgba(15, 10, 16, 0.08);
  }
  .krea-studio-root.light-theme .sdxl-duo-hint {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .prompts-popup {
    background: #ffffff;
    border-color: #F2E5ED;
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.12);
  }
  .krea-studio-root.light-theme .prompts-popup-header {
    border-bottom-color: #F7ECF2;
  }
  .krea-studio-root.light-theme .prompts-header-title {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .prompts-popup-close {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .prompts-popup-close:hover {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .prompts-search-wrap {
    border-bottom-color: #F7ECF2;
  }
  .krea-studio-root.light-theme .prompts-search-input {
    background: #FCF7FA;
    border-color: #E6D3DF;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .prompt-item:hover {
    background: #FCF7FA;
  }
  .krea-studio-root.light-theme .prompt-item-text {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .prompt-item-meta {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .prompt-style-badge {
    background: #ede9fe;
    color: #7c3aed;
  }
  .krea-studio-root.light-theme .prompt-delete-btn {
    color: #998094;
  }
  .krea-studio-root.light-theme .prompts-empty-state {
    color: #7D6376;
  }

  /* Modal */
  .krea-studio-root.light-theme .persona-modal-card {
    background: #ffffff;
    border-color: #F2E5ED;
    color: #0F0A10;
    box-shadow: 0 20px 50px rgba(0, 0, 0, 0.15);
  }
  .krea-studio-root.light-theme .modal-header {
    border-bottom-color: #F7ECF2;
  }
  .krea-studio-root.light-theme .modal-header h3 {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .modal-close-btn {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .modal-close-btn:hover {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .modal-field label {
    color: #352339;
  }
  .krea-studio-root.light-theme .modal-input,
  .krea-studio-root.light-theme .modal-textarea {
    background: #FCF7FA;
    border-color: #E6D3DF;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .field-hint {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .archetype-card {
    background: #FCF7FA;
    border-color: #F2E5ED;
  }
  .krea-studio-root.light-theme .archetype-card:hover {
    background: #F7ECF2;
    border-color: #E6D3DF;
  }
  .krea-studio-root.light-theme .archetype-card.active {
    background: #ede9fe;
    border-color: #8b5cf6;
  }
  .krea-studio-root.light-theme .arch-name {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .arch-hint {
    color: #7D6376;
  }
  .krea-studio-root.light-theme .generated-persona-card {
    background: #FCF7FA;
    border-color: #F2E5ED;
  }
  .krea-studio-root.light-theme .avatar-generator-card {
    background: #FCF7FA;
    border-color: #F2E5ED;
  }
  .krea-studio-root.light-theme .archetype-select {
    background: #ffffff;
    border-color: #E6D3DF;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .archetype-select option {
    background: #ffffff;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .avatar-empty-box {
    background: #F7ECF2;
    border-color: #E6D3DF;
    color: #998094;
  }
  .krea-studio-root.light-theme .modal-footer {
    background: #FCF7FA;
    border-top-color: #F2E5ED;
  }
  .krea-studio-root.light-theme .cancel-btn {
    border-color: #E6D3DF;
    color: #664D5F;
  }
  .krea-studio-root.light-theme .cancel-btn:hover {
    background: #F2E5ED;
    color: #0F0A10;
  }

  /* ── Custom Confirmation Modal ─────────────────── */
  .confirm-modal-overlay {
    position: fixed;
    top: 0;
    left: 0;
    right: 0;
    bottom: 0;
    background: rgba(0, 0, 0, 0.75);
    backdrop-filter: blur(6px);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 10000;
    padding: 16px;
  }

  .confirm-modal-box {
    background: var(--bg-secondary, #1A121D);
    border: 1px solid var(--border-color, #352339);
    border-radius: 14px;
    width: 440px;
    max-width: 92vw;
    padding: 24px;
    box-shadow: 0 20px 45px rgba(0, 0, 0, 0.6);
    color: #F7ECF2;
    font-family: inherit;
    display: flex;
    flex-direction: column;
  }

  .confirm-modal-header {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-bottom: 14px;
  }

  .confirm-modal-header h3 {
    margin: 0;
    font-size: 1.15rem;
    font-weight: 600;
    color: #F7ECF2;
  }

  .confirm-danger-icon {
    color: #f85149;
    flex-shrink: 0;
  }

  .confirm-modal-body p {
    margin: 0 0 8px 0;
    font-size: 0.95rem;
    line-height: 1.5;
    color: #D4BECF;
    word-break: break-word;
    overflow-wrap: anywhere;
  }

  .confirm-modal-body strong {
    word-break: break-word;
    overflow-wrap: anywhere;
    color: #ffffff;
    font-weight: 600;
  }

  .confirm-modal-subtext {
    font-size: 0.85rem !important;
    color: #998094 !important;
    margin-bottom: 0 !important;
  }

  .confirm-modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 10px;
    margin-top: 22px;
  }

  .confirm-btn {
    padding: 9px 18px;
    border-radius: 8px;
    font-size: 0.9rem;
    font-weight: 500;
    cursor: pointer;
    border: 1px solid transparent;
    transition: background 0.15s, border-color 0.15s, transform 0.1s;
  }

  .confirm-btn:active {
    transform: scale(0.98);
  }

  .confirm-btn.cancel {
    background: #221727;
    border-color: var(--border-color, #352339);
    color: #D4BECF;
  }

  .confirm-btn.cancel:hover {
    background: var(--border-color, #352339);
  }

  .confirm-btn.danger {
    background: #da3633;
    color: #ffffff;
    border-color: rgba(255, 255, 255, 0.1);
  }

  .confirm-btn.danger:hover {
    background: #b82a28;
  }

  .confirm-btn:disabled {
    opacity: 0.6;
    cursor: not-allowed;
  }

  /* Confirmation Modal (Light Theme) */
  .krea-studio-root.light-theme .confirm-modal-box {
    background: #ffffff;
    border-color: #F2E5ED;
    box-shadow: 0 20px 45px rgba(0, 0, 0, 0.15);
    color: #0F0A10;
  }

  .krea-studio-root.light-theme .confirm-modal-header h3 {
    color: #0F0A10;
  }

  .krea-studio-root.light-theme .confirm-modal-body p {
    color: #352339;
  }

  .krea-studio-root.light-theme .confirm-modal-body strong {
    color: #0F0A10;
  }

  .krea-studio-root.light-theme .confirm-modal-subtext {
    color: #7D6376 !important;
  }

  .krea-studio-root.light-theme .confirm-btn.cancel {
    background: #F7ECF2;
    border-color: #E6D3DF;
    color: #352339;
  }

  .krea-studio-root.light-theme .confirm-btn.cancel:hover {
    background: #F2E5ED;
  }

  .krea-studio-root.light-theme .confirm-btn.danger {
    background: #ef4444;
    color: #ffffff;
  }

  .krea-studio-root.light-theme .confirm-btn.danger:hover {
    background: #dc2626;
  }

  /* Attached References Bar & Chips */
  .attached-refs-bar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    padding: 6px 14px;
    background: rgba(15, 10, 16, 0.7);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 12px;
    margin-bottom: 8px;
    backdrop-filter: blur(12px);
  }

  .refs-label {
    font-size: 0.75rem;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    color: #998094;
  }

  .refs-list {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }

  .ref-chip-wrap {
    position: relative;
    display: inline-flex;
    align-items: center;
  }

  .ref-chip {
    display: flex;
    align-items: center;
    gap: 6px;
    background: rgba(26, 18, 29, 0.85);
    border: 1px solid rgba(139, 92, 246, 0.4);
    padding: 3px 8px 3px 4px;
    border-radius: 20px;
    font-size: 0.78rem;
    color: #F7ECF2;
    transition: border-color 0.15s ease, background 0.15s ease;
  }

  .ref-chip.interactive {
    cursor: pointer;
    user-select: none;
  }

  .ref-chip.interactive:hover,
  .ref-chip.open {
    border-color: #8b5cf6;
    background: rgba(46, 16, 101, 0.45);
  }

  .ref-chip-weight {
    font-size: 0.68rem;
    font-weight: 600;
    padding: 1px 6px;
    border-radius: 9px;
    background: rgba(139, 92, 246, 0.2);
    border: 1px solid rgba(139, 92, 246, 0.35);
    color: #ddd6fe;
    line-height: 1.25;
  }

  .ref-weight-popover {
    position: absolute;
    bottom: calc(100% + 10px);
    left: 0;
    width: 280px;
    padding: 12px 14px;
    border-radius: 14px;
    background: rgba(15, 10, 16, 0.96);
    border: 1px solid rgba(139, 92, 246, 0.32);
    box-shadow: 0 16px 38px rgba(0, 0, 0, 0.45);
    backdrop-filter: blur(16px);
    z-index: 95;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .ref-popover-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding-bottom: 6px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  }

  .ref-popover-title {
    font-size: 0.78rem;
    font-weight: 700;
    color: #FCF7FA;
  }

  .ref-popover-actions {
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }

  .ref-popover-reset {
    border: none;
    background: transparent;
    color: #8b5cf6;
    font-size: 0.72rem;
    font-weight: 600;
    cursor: pointer;
    padding: 0;
  }

  .ref-popover-reset:hover {
    text-decoration: underline;
  }

  .ref-popover-close {
    border: none;
    background: transparent;
    color: #998094;
    font-size: 0.82rem;
    cursor: pointer;
    padding: 0 2px;
    line-height: 1;
  }

  .ref-popover-close:hover {
    color: #FCF7FA;
  }

  .ref-popover-row {
    display: flex;
    flex-direction: column;
    gap: 5px;
  }

  .ref-popover-label-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }

  .ref-chip-idx {
    font-size: 0.7rem;
    font-weight: 700;
    background: #8b5cf6;
    color: #ffffff;
    padding: 1px 6px;
    border-radius: 10px;
  }

  .ref-chip-img {
    width: 24px;
    height: 24px;
    border-radius: 50%;
    object-fit: cover;
    border: 1px solid rgba(255, 255, 255, 0.2);
  }

  .ref-chip-title {
    max-width: 120px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .ref-chip-del {
    background: transparent;
    border: none;
    color: #998094;
    cursor: pointer;
    font-size: 0.85rem;
    padding: 0 2px;
    line-height: 1;
    transition: color 0.15s;
  }

  .ref-chip-del:hover {
    color: #ef4444;
  }

  .add-ref-mini-btn {
    background: rgba(255, 255, 255, 0.06);
    border: 1px dashed rgba(255, 255, 255, 0.2);
    color: #E6D3DF;
    font-size: 0.75rem;
    padding: 3px 10px;
    border-radius: 14px;
    cursor: pointer;
    transition: all 0.2s ease;
  }

  .add-ref-mini-btn:hover {
    background: rgba(139, 92, 246, 0.15);
    border-color: #8b5cf6;
    color: var(--accent-hover);
  }

  .sdxl-ref-controls {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-left: auto;
    flex-wrap: wrap;
  }

  .sdxl-ref-mode-group {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    padding: 2px;
    border-radius: 14px;
    background: rgba(26, 18, 29, 0.8);
    border: 1px solid rgba(255, 255, 255, 0.1);
  }

  .sdxl-mode-pill {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    border: none;
    background: transparent;
    color: #998094;
    font-size: 0.72rem;
    font-weight: 600;
    padding: 3px 9px;
    border-radius: 11px;
    cursor: pointer;
    transition: background 0.15s ease, color 0.15s ease, box-shadow 0.15s ease;
    white-space: nowrap;
  }

  .sdxl-mode-pill:hover {
    color: #F2E5ED;
  }

  .sdxl-mode-pill.active {
    background: rgba(139, 92, 246, 0.35);
    color: #ffffff;
  }

  .krea-ref-boost-slider {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 3px 9px;
    border-radius: 14px;
    background: rgba(26, 18, 29, 0.8);
    border: 1px solid rgba(255, 255, 255, 0.1);
    font-size: 0.72rem;
    color: #c8b6c4;
    white-space: nowrap;
  }

  .krea-ref-boost-slider input[type="range"] {
    width: 72px;
    height: 4px;
    accent-color: #a855f7;
    cursor: pointer;
    margin: 0;
  }

  .krea-ref-boost-label {
    font-weight: 600;
    opacity: 0.85;
  }

  .krea-ref-boost-val {
    min-width: 24px;
    text-align: right;
    font-variant-numeric: tabular-nums;
    font-weight: 700;
    color: #f2e5ed;
  }

  :global([data-theme="light"]) .krea-ref-boost-slider {
    background: rgba(15, 23, 42, 0.05);
    border-color: rgba(15, 23, 42, 0.12);
    color: #475569;
  }

  :global([data-theme="light"]) .krea-ref-boost-val {
    color: #0f172a;
  }

  .sdxl-face-target-group {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    padding: 2px;
    border-radius: 14px;
    background: rgba(26, 18, 29, 0.8);
    border: 1px solid rgba(255, 255, 255, 0.1);
  }

  .sdxl-target-pill {
    border: none;
    background: transparent;
    color: #998094;
    font-size: 0.72rem;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 11px;
    cursor: pointer;
    transition: background 0.15s ease, color 0.15s ease;
    white-space: nowrap;
  }

  .sdxl-target-pill:hover {
    color: #F2E5ED;
  }

  .sdxl-target-pill.active {
    background: rgba(139, 92, 246, 0.35);
    color: #ffffff;
  }

  .sdxl-duo-hint {
    font-size: 0.72rem;
    color: #998094;
    white-space: nowrap;
  }


  .card-toolbar .card-ref-btn:hover {
    background: rgba(139, 92, 246, 0.28);
    color: #ede9fe;
  }

  /* Header Mode Switcher (CyberCraft / Krea Studio) */
  .header-mode-toggle-group {
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }
  .header-count-pill {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 24px;
    height: 24px;
    padding: 0 8px;
    font-size: 0.78rem;
    font-weight: 600;
    border-radius: 9999px;
    background: rgba(255, 255, 255, 0.12);
    color: rgba(255, 255, 255, 0.9);
    border: 1px solid rgba(255, 255, 255, 0.14);
    box-shadow: 0 1px 3px rgba(0, 0, 0, 0.15);
  }
  :global(.light-theme) .header-count-pill {
    background: rgba(0, 0, 0, 0.06);
    color: #352339;
    border-color: rgba(0, 0, 0, 0.08);
  }
  .header-mode-toggle {
    display: inline-flex;
    align-items: center;
    background: rgba(15, 10, 16, 0.55);
    backdrop-filter: blur(12px);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 9999px;
    padding: 3px;
    gap: 2px;
  }
  :global(.light-theme) .header-mode-toggle {
    background: rgba(247, 236, 242, 0.9);
    border-color: rgba(0, 0, 0, 0.1);
  }
  .mode-toggle-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 13px;
    border-radius: 9999px;
    border: 1px solid transparent;
    background: transparent;
    color: rgba(255, 255, 255, 0.65);
    font-size: 0.88rem;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.18s cubic-bezier(0.16, 1, 0.3, 1);
    user-select: none;
  }
  :global(.light-theme) .mode-toggle-btn {
    color: rgba(26, 18, 29, 0.7);
  }
  .mode-toggle-btn:hover:not(.active) {
    color: rgba(255, 255, 255, 0.95);
    background: rgba(255, 255, 255, 0.08);
  }
  :global(.light-theme) .mode-toggle-btn:hover:not(.active) {
    color: #0F0A10;
    background: rgba(0, 0, 0, 0.05);
  }
  .mode-toggle-btn.active {
    background: linear-gradient(135deg, color-mix(in srgb, var(--accent) 40%, transparent), color-mix(in srgb, var(--accent) 40%, transparent));
    border-color: color-mix(in srgb, var(--accent) 50%, transparent);
    color: #fff;
    font-weight: 600;
    box-shadow: 0 2px 10px color-mix(in srgb, var(--accent) 25%, transparent);
  }
  :global(.light-theme) .mode-toggle-btn.active {
    background: linear-gradient(135deg, color-mix(in srgb, var(--accent) 18%, transparent), color-mix(in srgb, var(--accent) 18%, transparent));
    border-color: color-mix(in srgb, var(--accent) 40%, transparent);
    color: #7E22CE;
  }
  .mode-toggle-btn .mode-icon {
    font-size: 0.95rem;
  }
  .mode-toggle-btn.locked {
    opacity: 0.72;
  }

  .mode-text-short {
    display: none;
  }

  /* Responsive Mobile Layout (max-width: 768px) */
  @media (max-width: 768px) {
    .studio-header {
      flex-wrap: nowrap;
      padding: 6px 8px;
      gap: 4px;
    }

    .header-left {
      gap: 4px;
      flex: 0 1 auto;
      min-width: 0;
    }

    .header-mode-toggle-group {
      gap: 4px;
      min-width: 0;
    }

    .header-mode-toggle {
      padding: 2px;
      gap: 2px;
    }

    .mode-toggle-btn {
      padding: 4px 7px;
      font-size: 0.85rem;
      gap: 0;
    }

    .mobile-single-toggle {
      width: 32px;
      height: 32px;
      padding: 0;
      border-radius: 999px;
      justify-content: center;
      flex-shrink: 0;
    }

    .mobile-tab-toggle-btn {
      width: 32px;
      height: 32px;
      padding: 4px;
      flex-shrink: 0;
    }

    .mode-toggle-label,
    .header-tabs .tab-label,
    .header-tabs .tab-btn .badge,
    .studio-mode-label,
    .header-count-pill {
      display: none;
    }

    .studio-mode-toggle-btn {
      padding: 4px 7px;
      font-size: 0.85rem;
      min-width: 30px;
      justify-content: center;
    }

    .studio-tier-badge {
      padding: 2px 6px;
      font-size: 11px;
    }

    .header-right {
      gap: 3px;
      flex-shrink: 0;
      margin-left: auto;
    }

    .header-right .icon-btn {
      width: 30px;
      height: 30px;
      padding: 4px;
    }

    /* Compact single-row segmented control matching MediaLibrary */
    .header-tabs {
      order: 0;
      width: auto;
      margin-top: 0;
      padding: 2px;
      gap: 2px;
      border-radius: 10px;
      flex-shrink: 0;
    }

    .header-tabs .tab-btn {
      flex: 0 0 auto;
      justify-content: center;
      padding: 5px 8px;
      font-size: 12px;
      gap: 0;
    }

    /* Sticky Bottom Composer */
    .studio-composer {
      padding: 10px 10px 12px 10px;
    }

    .composer-controls-row {
      margin-bottom: 6px;
      gap: 4px;
      flex-wrap: nowrap;
      align-items: center;
      width: 100%;
      justify-content: flex-end;
    }

    .composer-controls-left {
      gap: 4px;
      flex-wrap: nowrap;
      min-width: 0;
      flex-shrink: 1;
    }

    .active-personas-wrap {
      flex-wrap: nowrap;
      gap: 4px;
      min-width: 0;
    }

    .active-persona-pill .pill-name {
      max-width: 58px;
      overflow: hidden;
      text-overflow: ellipsis;
    }

    .composer-controls-right {
      margin-left: auto;
      justify-content: flex-end;
      gap: 3px;
      flex-wrap: nowrap;
      flex-shrink: 0;
    }

    .pill-label-desktop {
      display: none !important;
    }

    .pill-label-mobile {
      display: inline-flex;
      align-items: center;
      font-size: 12px;
      line-height: 1;
    }

    .pick-persona-btn,
    .add-more-personas-btn,
    .add-photo-pill,
    .active-persona-pill,
    .toggle-director-pill,
    .toggle-history-pill,
    .toggle-tokens-btn,
    .toggle-sliders-btn,
    .advanced-gear-btn {
      font-size: 11px;
      padding: 0 6px;
      gap: 3px;
      height: 26px;
      white-space: nowrap;
      flex-shrink: 0;
    }

    .active-persona-pill {
      flex-shrink: 1;
      min-width: 0;
    }

    /* Input Row: unified full-width textarea + bottom action bar */
    .composer-input-row {
      flex-direction: column;
      align-items: stretch;
      gap: 6px;
      padding: 8px 8px 5px 12px;
      border-radius: 14px;
    }

    .prompt-textarea {
      flex: none;
      width: 100%;
      min-height: 28px;
      max-height: 126px;
      font-size: 15px;
      line-height: 22px;
      padding: 2px 2px 2px 0;
      box-sizing: border-box;
    }

    .composer-bottom-bar {
      min-height: 34px;
      gap: 6px;
    }

    .composer-actions {
      width: auto;
      display: flex;
      align-items: center;
      justify-content: center;
    }

    .generate-submit-btn {
      width: 36px;
      height: 36px;
      padding: 0;
    }

    /* Prompts popup */
    .prompts-popup {
      left: 10px;
      right: 10px;
      max-height: 60vh;
    }

    /* Sliders panel on mobile */
    .sliders-panel {
      grid-template-columns: 1fr;
      padding: 10px;
      gap: 10px;
      max-height: 45vh;
      overflow-y: auto;
    }

    .studio-main {
      padding: 10px 10px calc(var(--composer-h, 240px) + 24px) 10px;
      scroll-padding-bottom: calc(var(--composer-h, 240px) + 24px);
    }

    .gallery-grid {
      gap: 12px;
      grid-template-columns: 1fr;
    }
  }

  @media (max-width: 640px) {
    .mode-text-full {
      display: none;
    }
    .mode-text-short {
      display: inline;
    }
  }

  /* =======================================================================
     🎬 AI DIRECTOR'S CHAIR & SPLIT WORKSPACE STYLES
     ======================================================================= */
  .studio-body-split {
    display: flex;
    flex: 1;
    min-height: 0;
    width: 100%;
    position: relative;
    overflow: hidden;
  }

  .studio-canvas-col {
    display: flex;
    flex-direction: column;
    flex: 1;
    min-width: 0;
    min-height: 0;
    position: relative;
    overflow: hidden;
  }

  .director-pill-avatar {
    width: 17px;
    height: 17px;
    border-radius: 50%;
    object-fit: cover;
    flex-shrink: 0;
    border: 1px solid rgba(167, 139, 250, 0.55);
  }

  .toggle-director-pill {
    background: transparent;
    border: 1px solid rgba(167, 139, 250, 0.3);
    color: #c4b5fd;
    padding: 0 10px;
    border-radius: 12px;
    height: 26px;
    font-size: 11px;
    font-weight: 500;
    font-family: inherit;
    display: inline-flex;
    align-items: center;
    gap: 6px;
    box-sizing: border-box;
    cursor: pointer;
    transition: all 0.15s ease;
    white-space: nowrap;
  }

  .toggle-director-pill:hover {
    background: rgba(139, 92, 246, 0.15);
    border-color: rgba(167, 139, 250, 0.5);
    color: #ede9fe;
  }

  .toggle-director-pill.open,
  .toggle-director-pill.active {
    background: rgba(139, 92, 246, 0.22);
    border-color: rgba(167, 139, 250, 0.55);
    color: #ede9fe;
    font-weight: 600;
  }

  /* Story Subfolders Filter Bar in Gallery */
  .story-folders-bar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 16px;
    padding-bottom: 10px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.07);
  }

  .story-folder-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 12px;
    border-radius: 14px;
    font-size: 12px;
    font-weight: 500;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.1);
    color: #E6D3DF;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .story-folder-pill:hover {
    background: rgba(139, 92, 246, 0.16);
    border-color: rgba(139, 92, 246, 0.4);
    color: #fff;
  }

  .story-folder-pill.active {
    background: var(--accent-gradient);
    border-color: transparent;
    color: #fff;
    font-weight: 600;
  }

  .story-open-director-chip {
    margin-left: auto;
    padding: 5px 11px;
    border-radius: 14px;
    font-size: 12px;
    font-weight: 600;
    background: color-mix(in srgb, var(--accent) 18%, transparent);
    border: 1px solid color-mix(in srgb, var(--accent) 45%, transparent);
    color: #fbcfe8;
    cursor: pointer;
  }

  /* Director Panel */
  .director-panel {
    position: relative;
    flex-shrink: 0;
    width: 390px;
    min-width: 320px;
    max-width: 820px;
    height: 100%;
    background: rgba(15, 10, 16, 0.98);
    border-left: 1px solid rgba(255, 255, 255, 0.1);
    display: flex;
    flex-direction: column;
    z-index: 35;
    box-shadow: -8px 0 28px rgba(0, 0, 0, 0.45);
  }

  .director-resize-handle {
    position: absolute;
    top: 0;
    bottom: 0;
    left: -4px;
    width: 8px;
    cursor: col-resize;
    z-index: 45;
    display: flex;
    align-items: center;
    justify-content: center;
    touch-action: none;
  }

  .director-resize-handle::after {
    content: "";
    width: 2px;
    height: 100%;
    background: transparent;
    transition: background 0.15s ease;
  }

  .director-resize-handle:hover::after,
  .director-resize-handle.active::after {
    background: #8b5cf6;
  }

  .director-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 12px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
    background: rgba(26, 18, 29, 0.8);
    position: relative;
  }

  .director-seat-control {
    position: relative;
    min-width: 0;
    flex: 1;
  }

  .director-seat-trigger {
    display: flex;
    align-items: center;
    gap: 10px;
    padding: 4px 8px 4px 4px;
    border-radius: 10px;
    background: transparent;
    border: 1px solid transparent;
    color: inherit;
    cursor: pointer;
    text-align: left;
    max-width: 100%;
    transition: background 0.15s ease, border-color 0.15s ease;
  }

  .director-seat-trigger:hover,
  .director-seat-trigger.open {
    background: rgba(139, 92, 246, 0.12);
    border-color: rgba(167, 139, 250, 0.28);
  }

  .director-header-avatar {
    width: 34px;
    height: 34px;
    border-radius: 50%;
    object-fit: cover;
    flex-shrink: 0;
    border: 1.5px solid rgba(167, 139, 250, 0.65);
    box-shadow: 0 2px 10px rgba(139, 92, 246, 0.22);
  }

  .director-seat-meta {
    min-width: 0;
  }

  .director-title-row {
    display: flex;
    align-items: center;
    gap: 4px;
  }

  .director-seat-chevron {
    color: #998094;
    flex-shrink: 0;
    transition: transform 0.15s ease;
  }

  .director-seat-chevron.open {
    transform: rotate(180deg);
    color: #c4b5fd;
  }

  .director-seat-menu {
    position: absolute;
    top: calc(100% + 6px);
    left: 0;
    right: 0;
    min-width: 240px;
    max-height: 300px;
    overflow-y: auto;
    background: #1A121D;
    border: 1px solid rgba(167, 139, 250, 0.28);
    border-radius: 12px;
    padding: 6px;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.55);
    z-index: 60;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }

  .director-seat-menu-header {
    font-size: 10.5px;
    font-weight: 600;
    text-transform: uppercase;
    letter-spacing: 0.04em;
    color: #998094;
    padding: 4px 8px 5px;
  }

  .director-seat-option {
    display: flex;
    align-items: center;
    gap: 9px;
    width: 100%;
    padding: 6px 8px;
    border-radius: 8px;
    background: transparent;
    border: 1px solid transparent;
    color: #F2E5ED;
    text-align: left;
    cursor: pointer;
    transition: background 0.14s ease, border-color 0.14s ease;
  }

  .director-seat-option:hover {
    background: rgba(255, 255, 255, 0.06);
  }

  .director-seat-option.active {
    background: rgba(139, 92, 246, 0.2);
    border-color: rgba(167, 139, 250, 0.45);
  }

  .director-seat-opt-avatar {
    width: 30px;
    height: 30px;
    border-radius: 50%;
    object-fit: cover;
    flex-shrink: 0;
    border: 1px solid rgba(255, 255, 255, 0.16);
  }

  .director-seat-opt-info {
    min-width: 0;
    flex: 1;
  }

  .director-seat-opt-name {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 12.5px;
    font-weight: 600;
    color: #FCF7FA;
  }

  .director-seat-badge {
    font-size: 9.5px;
    font-weight: 600;
    padding: 1px 5px;
    border-radius: 5px;
    background: rgba(168, 85, 247, 0.2);
    color: #d8b4fe;
  }

  .director-seat-opt-desc {
    font-size: 11px;
    color: #998094;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .director-seat-check {
    color: #c4b5fd;
    font-weight: 700;
    font-size: 13px;
    flex-shrink: 0;
  }

  .director-title-group {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .director-icon {
    font-size: 20px;
  }

  .director-title {
    font-size: 14px;
    font-weight: 700;
    color: #FCF7FA;
  }

  .director-subtitle {
    font-size: 11px;
    color: #998094;
  }

  .director-close-btn {
    background: transparent;
    border: none;
    color: #998094;
    font-size: 15px;
    width: 28px;
    height: 28px;
    border-radius: 6px;
    cursor: pointer;
  }

  .director-close-btn:hover {
    background: rgba(255, 255, 255, 0.08);
    color: #fff;
  }

  .director-mode-tabs {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 4px;
    margin: 8px 12px;
    padding: 3px;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.1);
  }

  .director-tab-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    padding: 6px 10px;
    border-radius: 9px;
    border: none;
    background: transparent;
    color: #E6D3DF;
    font-size: 12px;
    font-weight: 600;
    font-family: inherit;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .director-tab-btn:hover {
    color: #ffffff;
    background: rgba(255, 255, 255, 0.06);
  }

  .director-tab-btn.active {
    background: linear-gradient(135deg, #9333EA 0%, #7c3aed 100%);
    color: #ffffff;
    box-shadow: 0 2px 8px rgba(124, 58, 237, 0.35);
  }

  .director-tab-badge {
    font-size: 10px;
    background: rgba(0, 0, 0, 0.3);
    padding: 1px 6px;
    border-radius: 8px;
  }

  .director-context-bar {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 5px;
    padding: 8px 12px;
    background: rgba(255, 255, 255, 0.025);
    border-top: 1px solid rgba(255, 255, 255, 0.06);
    border-bottom: 1px solid rgba(255, 255, 255, 0.06);
  }

  .ctx-chip {
    font-size: 11px;
    font-weight: 500;
    padding: 2px 8px;
    border-radius: 8px;
    border: 1px solid rgba(167, 139, 250, 0.3);
    background: rgba(139, 92, 246, 0.18);
    color: #ede9fe;
  }

  .ctx-chip.persona {
    border-color: color-mix(in srgb, var(--accent) 35%, transparent);
    background: color-mix(in srgb, var(--accent) 18%, transparent);
    color: #fce7f3;
  }

  .ctx-chip.muted {
    border-color: rgba(255, 255, 255, 0.12);
    background: rgba(255, 255, 255, 0.06);
    color: #E6D3DF;
  }

  .ctx-undo-btn {
    margin-left: auto;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 7px;
    border: 1px solid rgba(250, 204, 21, 0.45);
    background: rgba(250, 204, 21, 0.15);
    color: #fef08a;
    cursor: pointer;
  }

  .director-quick-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    padding: 8px 12px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.06);
  }

  .quick-chip {
    font-size: 11px;
    font-weight: 500;
    font-family: inherit;
    padding: 4px 9px;
    border-radius: 10px;
    border: 1px solid rgba(255, 255, 255, 0.16);
    background: rgba(255, 255, 255, 0.06);
    color: #F2E5ED;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .quick-chip:hover {
    background: rgba(139, 92, 246, 0.2);
    border-color: rgba(167, 139, 250, 0.45);
    color: #fff;
  }

  .director-feed {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .director-empty-hint {
    margin: auto 0;
    text-align: center;
    color: #998094;
    font-size: 12.5px;
    line-height: 1.5;
    padding: 16px 10px;
  }

  .director-empty-hint.compact {
    margin: 12px 0;
    padding: 14px 10px;
    background: rgba(255, 255, 255, 0.02);
    border: 1px dashed rgba(255, 255, 255, 0.1);
    border-radius: 10px;
  }

  .empty-clapper {
    font-size: 28px;
    margin-bottom: 8px;
  }

  .empty-director-avatar {
    width: 56px;
    height: 56px;
    border-radius: 50%;
    object-fit: cover;
    margin: 0 auto 10px;
    display: block;
    border: 2px solid rgba(167, 139, 250, 0.65);
    box-shadow: 0 4px 18px rgba(139, 92, 246, 0.28);
  }

  .empty-director-greeting {
    font-size: 13.5px;
    font-weight: 700;
    color: #FCF7FA;
    margin-bottom: 8px;
  }

  .director-msg-author {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 11px;
    font-weight: 600;
    color: #bfa7ba;
    padding-left: 2px;
  }

  .director-msg-avatar {
    width: 17px;
    height: 17px;
    border-radius: 50%;
    object-fit: cover;
    border: 1px solid rgba(167, 139, 250, 0.45);
  }

  .director-msg {
    display: flex;
    flex-direction: column;
    gap: 6px;
    max-width: 94%;
  }

  .director-msg.user {
    align-self: flex-end;
  }

  .director-msg.assistant {
    align-self: flex-start;
  }

  .msg-bubble {
    padding: 8px 11px;
    border-radius: 11px;
    font-size: 12.5px;
    line-height: 1.45;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }

  .director-msg.user .msg-bubble {
    background: linear-gradient(135deg, #9333EA 0%, #7c3aed 100%);
    color: #fff;
    border-bottom-right-radius: 3px;
  }

  .director-msg.assistant .msg-bubble {
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.1);
    color: #F2E5ED;
    border-bottom-left-radius: 3px;
  }

  .director-msg.error .msg-bubble {
    background: rgba(239, 68, 68, 0.16);
    border-color: rgba(239, 68, 68, 0.4);
    color: #fca5a5;
  }

  .thinking-bubble {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    color: #c4b5fd !important;
  }

  .dot-pulse {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: var(--accent);
    animation: pulse 1s infinite ease-in-out;
  }

  @keyframes pulse {
    0%, 100% { transform: scale(0.85); opacity: 0.5; }
    50% { transform: scale(1.2); opacity: 1; }
  }

  .msg-prompt-preview {
    background: rgba(0, 0, 0, 0.35);
    border: 1px solid rgba(139, 92, 246, 0.3);
    border-radius: 9px;
    padding: 8px 10px;
  }

  .msg-prompt-text {
    font-size: 11.5px;
    color: #E6D3DF;
    line-height: 1.4;
    max-height: 110px;
    overflow-y: auto;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  }

  .msg-prompt-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 6px;
  }

  .mini-act-btn {
    font-size: 11px;
    padding: 3px 8px;
    border-radius: 6px;
    border: 1px solid rgba(255, 255, 255, 0.12);
    background: rgba(255, 255, 255, 0.06);
    color: #F2E5ED;
    cursor: pointer;
    transition: background 0.15s ease, border-color 0.15s ease, opacity 0.15s ease;
  }

  .mini-act-btn:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.13);
    border-color: rgba(255, 255, 255, 0.24);
  }

  .mini-act-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  .mini-act-btn.primary {
    background: #8b5cf6;
    border-color: transparent;
    color: #fff;
    font-weight: 600;
  }

  .director-composer {
    padding: 10px 12px;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    background: rgba(15, 10, 16, 0.95);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .director-textarea {
    width: 100%;
    display: block;
    margin: 0;
    box-sizing: border-box;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 10px;
    color: #F7ECF2;
    padding: 10px 12px;
    font-size: 13.5px;
    line-height: 20px;
    height: 42px;
    min-height: 42px;
    max-height: 140px;
    font-family: inherit;
    resize: none;
    overflow-y: hidden;
    transition: border-color 0.2s;
  }

  .dir-textarea,
  .dir-input {
    width: 100%;
    box-sizing: border-box;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 9px;
    color: #F7ECF2;
    padding: 8px 10px;
    font-size: 12.5px;
    font-family: inherit;
    resize: vertical;
  }

  .director-textarea:focus,
  .dir-textarea:focus,
  .dir-input:focus {
    outline: none;
    border-color: #8b5cf6;
  }

  .dir-input.small {
    padding: 5px 8px;
    font-size: 12px;
  }

  .director-composer-btns {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .dir-clear-btn {
    background: transparent;
    border: 1px solid rgba(255, 255, 255, 0.12);
    color: #998094;
    border-radius: 8px;
    padding: 6px 9px;
    font-size: 11.5px;
    cursor: pointer;
  }

  .dir-rewrite-btn {
    flex: 1;
    background: linear-gradient(135deg, #9333EA 0%, #7c3aed 100%);
    border: none;
    color: #fff;
    border-radius: 8px;
    padding: 7px 10px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }

  .dir-storyboard-btn {
    background: rgba(139, 92, 246, 0.16);
    border: 1px solid rgba(139, 92, 246, 0.45);
    color: #ddd6fe;
    border-radius: 8px;
    padding: 7px 9px;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
  }

  .dir-storyboard-btn:hover:not(:disabled) {
    background: rgba(139, 92, 246, 0.28);
    color: #fff;
  }

  .dir-storyboard-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  .quick-chip.video-story-chip {
    background: rgba(139, 92, 246, 0.18);
    border-color: rgba(139, 92, 246, 0.48);
    color: #e9d5ff;
    font-weight: 600;
  }

  .quick-chip.video-story-chip:hover:not(:disabled) {
    background: rgba(139, 92, 246, 0.32);
    color: #fff;
  }

  .story-pipeline-bar {
    display: flex;
    align-items: center;
    gap: 4px;
    padding: 6px 12px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.07);
    background: rgba(139, 92, 246, 0.06);
    overflow-x: auto;
    scrollbar-width: none;
  }

  .story-pipeline-bar::-webkit-scrollbar {
    display: none;
  }

  .pipeline-step {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 7px;
    border-radius: 999px;
    border: 1px solid rgba(255, 255, 255, 0.12);
    background: rgba(255, 255, 255, 0.04);
    color: #bfa6b8;
    font-size: 11px;
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
    transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
  }

  .pipeline-step:hover:not(:disabled) {
    background: rgba(139, 92, 246, 0.2);
    border-color: rgba(139, 92, 246, 0.45);
    color: #fff;
  }

  .pipeline-step.active {
    background: rgba(139, 92, 246, 0.2);
    border-color: rgba(167, 139, 250, 0.55);
    color: #f3e8ff;
    font-weight: 600;
  }

  .pipeline-step.done {
    background: rgba(16, 185, 129, 0.15);
    border-color: rgba(52, 211, 153, 0.45);
    color: #a7f3d0;
  }

  .pipeline-step:disabled {
    opacity: 0.45;
    cursor: default;
  }

  .pipe-num {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 14px;
    height: 14px;
    border-radius: 50%;
    background: rgba(255, 255, 255, 0.12);
    font-size: 9.5px;
    font-weight: 700;
  }

  .pipeline-step.done .pipe-num {
    background: rgba(16, 185, 129, 0.35);
    color: #ecfdf5;
  }

  .pipe-arrow {
    color: rgba(255, 255, 255, 0.28);
    font-size: 11px;
    user-select: none;
  }

  .pipeline-runtime {
    margin-left: auto;
    font-size: 10.5px;
    font-weight: 600;
    color: #c4b5fd;
    background: rgba(139, 92, 246, 0.14);
    border: 1px solid rgba(139, 92, 246, 0.3);
    border-radius: 6px;
    padding: 2px 6px;
    white-space: nowrap;
  }

  .scene-duration-select {
    background: rgba(139, 92, 246, 0.14);
    border: 1px solid rgba(139, 92, 246, 0.35);
    border-radius: 5px;
    color: #ddd6fe;
    font-size: 11px;
    font-weight: 600;
    padding: 2px 4px;
    cursor: pointer;
  }

  .dir-shoot-now-btn {
    background: var(--accent-gradient);
    border: none;
    color: #fff;
    border-radius: 8px;
    padding: 7px 11px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }

  .dir-rewrite-btn:disabled,
  .dir-shoot-now-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  /* Storyboard Tab */
  .storyboard-body {
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  .story-projects-bar {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 8px 12px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.07);
  }

  .story-select {
    flex: 1;
    min-width: 0;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 7px;
    color: #F2E5ED;
    padding: 5px 8px;
    font-size: 11.5px;
  }

  .story-new-btn {
    background: rgba(139, 92, 246, 0.18);
    border: 1px solid rgba(139, 92, 246, 0.4);
    color: #ddd6fe;
    border-radius: 7px;
    padding: 5px 8px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
  }

  .story-new-btn.subtle {
    background: color-mix(in srgb, var(--accent) 14%, transparent);
    border-color: color-mix(in srgb, var(--accent) 35%, transparent);
    color: #fbcfe8;
  }

  .story-reset-btn {
    background: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(239, 68, 68, 0.38);
    color: #fca5a5;
    border-radius: 7px;
    padding: 5px 8px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
    transition: background 0.15s ease, border-color 0.15s ease, color 0.15s ease;
  }

  .story-reset-btn:hover {
    background: rgba(239, 68, 68, 0.28);
    border-color: rgba(248, 113, 113, 0.65);
    color: #fee2e2;
  }

  .story-reset-banner {
    margin: 8px 12px 0;
    border-radius: 9px;
    border: 1px solid rgba(239, 68, 68, 0.5);
    background: rgba(239, 68, 68, 0.12);
    padding: 9px 10px;
    display: flex;
    flex-direction: column;
    gap: 7px;
  }

  .story-reset-banner-title {
    font-size: 12px;
    font-weight: 600;
    color: #fecaca;
    line-height: 1.35;
  }

  .story-reset-confirm-btn {
    flex: 1;
    min-width: 120px;
    padding: 6px 10px;
    border-radius: 7px;
    border: none;
    background: #dc2626;
    color: #ffffff;
    font-size: 11.5px;
    font-weight: 700;
    cursor: pointer;
  }

  .story-reset-confirm-btn:hover {
    background: #b91c1c;
  }

  .story-setup-card {
    margin: 8px 12px;
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 10px;
    background: rgba(255, 255, 255, 0.025);
    flex-shrink: 0;
  }

  .setup-card-toggle {
    width: 100%;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 8px 11px;
    background: transparent;
    border: none;
    color: #F2E5ED;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    text-align: left;
  }

  .setup-toggle-title {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .slug-pill {
    font-size: 10.5px;
    color: #a78bfa;
    margin-left: 4px;
    font-weight: 500;
  }

  .setup-fields {
    padding: 4px 10px 10px 10px;
    display: flex;
    flex-direction: column;
    gap: 7px;
  }

  .field-label-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 11px;
    color: #998094;
  }

  .text-link-btn {
    background: transparent;
    border: none;
    color: #c4b5fd;
    font-size: 11px;
    cursor: pointer;
    padding: 0;
  }

  .setting-presets-row {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
  }

  .preset-chip-wrap {
    display: inline-flex;
    align-items: center;
    background: rgba(139, 92, 246, 0.14);
    border: 1px solid rgba(139, 92, 246, 0.3);
    border-radius: 8px;
    overflow: hidden;
  }

  .preset-chip {
    background: transparent;
    border: none;
    color: #ddd6fe;
    font-size: 10.5px;
    padding: 2px 6px;
    cursor: pointer;
    max-width: 130px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .preset-chip-x {
    background: transparent;
    border: none;
    color: #998094;
    font-size: 10px;
    padding: 2px 5px;
    cursor: pointer;
  }

  .plan-controls-row {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-top: 2px;
  }

  .scene-count-label {
    font-size: 11.5px;
    color: #998094;
    display: inline-flex;
    align-items: center;
    gap: 4px;
  }

  .count-select {
    background: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 6px;
    color: #fff;
    padding: 3px 5px;
    font-size: 11.5px;
  }

  .plan-btn {
    border: none;
    border-radius: 8px;
    padding: 7px 10px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    color: #fff;
  }

  .plan-btn.primary {
    flex: 1;
    background: var(--accent-gradient);
  }

  .plan-btn.secondary {
    background: rgba(255, 255, 255, 0.08);
    color: #E6D3DF;
  }

  .plan-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .story-scenes-list {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 4px 12px 12px 12px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .scene-card {
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 11px;
    padding: 9px 10px;
    display: flex;
    flex-direction: column;
    gap: 7px;
  }

  .scene-card.shooting {
    border-color: var(--accent);
    box-shadow: 0 0 14px color-mix(in srgb, var(--accent) 25%, transparent);
  }

  .scene-card.done {
    border-color: rgba(16, 185, 129, 0.35);
  }

  .scene-card-head {
    display: flex;
    align-items: center;
    gap: 6px;
  }

  .scene-num {
    font-size: 11px;
    font-weight: 700;
    color: #c4b5fd;
    background: rgba(139, 92, 246, 0.2);
    padding: 2px 6px;
    border-radius: 6px;
  }

  .scene-title-input {
    flex: 1;
    min-width: 0;
    background: transparent;
    border: 1px solid transparent;
    border-radius: 5px;
    color: #F7ECF2;
    font-size: 12.5px;
    font-weight: 600;
    padding: 2px 5px;
  }

  .scene-title-input:focus {
    outline: none;
    border-color: rgba(139, 92, 246, 0.5);
    background: rgba(255, 255, 255, 0.04);
  }

  .scene-aspect-select {
    background: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 5px;
    color: #E6D3DF;
    font-size: 11px;
    padding: 2px 4px;
  }

  .scene-del-btn {
    background: transparent;
    border: none;
    color: #7D6376;
    cursor: pointer;
    font-size: 12px;
  }

  .scene-del-btn:hover {
    color: #f87171;
  }

  .scene-thumb-box {
    position: relative;
    border-radius: 8px;
    overflow: hidden;
    max-height: 180px;
    background: var(--bg-primary, #0F0A10);
  }

  .scene-thumb-img {

    width: 100%;
    max-height: 180px;
    object-fit: cover;
    display: block;
  }

  .scene-done-badge {
    position: absolute;
    top: 6px;
    right: 6px;
    background: rgba(16, 185, 129, 0.9);
    color: #fff;
    font-size: 10px;
    font-weight: 700;
    padding: 2px 6px;
    border-radius: 6px;
  }

  .scene-narrative-box,
  .scene-vprompt-box {
    width: 100%;
    box-sizing: border-box;
    background: rgba(0, 0, 0, 0.25);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 7px;
    color: #F2E5ED;
    padding: 6px 8px;
    font-size: 12px;
    line-height: 1.42;
    font-family: inherit;
    resize: vertical;
  }

  .scene-vprompt-box {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px;
    color: #E6D3DF;
    border-color: rgba(139, 92, 246, 0.3);
  }

  .scene-sub-toggles {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .scene-sub-link {
    background: transparent;
    border: none;
    color: #a78bfa;
    font-size: 11px;
    padding: 0;
    cursor: pointer;
  }

  .scene-sub-link:hover {
    text-decoration: underline;
  }

  .scene-refine-row {
    display: flex;
    gap: 6px;
  }

  .scene-actions-row {
    display: flex;
    gap: 6px;
  }

  .shoot-scene-btn {
    width: 100%;
    border: 1px solid rgba(139, 92, 246, 0.4);
    background: rgba(139, 92, 246, 0.16);
    color: #ede9fe;
    border-radius: 7px;
    padding: 5px 10px;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
  }

  .shoot-scene-btn:hover:not(:disabled) {
    background: #8b5cf6;
    color: #fff;
  }

  .shoot-scene-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .scene-video-box {
    position: relative;
    width: 100%;
    border-radius: 8px;
    overflow: hidden;
    background: #09060b;
    border: 1px solid rgba(16, 185, 129, 0.35);
    margin-top: 4px;
  }

  .scene-video-player {
    display: block;
    width: 100%;
    max-height: 220px;
    object-fit: contain;
    background: #000;
  }

  .scene-video-badge {
    position: absolute;
    top: 6px;
    left: 6px;
    padding: 2px 7px;
    border-radius: 999px;
    background: rgba(15, 10, 16, 0.78);
    color: #6ee7b7;
    font-size: 10.5px;
    font-weight: 700;
    pointer-events: none;
    border: 1px solid rgba(16, 185, 129, 0.4);
  }

  .animate-scene-btn,
  .transition-scene-btn {
    border: 1px solid rgba(16, 185, 129, 0.45);
    background: rgba(16, 185, 129, 0.14);
    color: #a7f3d0;
    border-radius: 7px;
    padding: 5px 8px;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
    white-space: nowrap;
  }

  .animate-scene-btn:hover:not(:disabled),
  .transition-scene-btn:hover:not(:disabled) {
    background: #10b981;
    color: #fff;
  }

  .animate-scene-btn:disabled,
  .transition-scene-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  .series-primary-row {
    display: flex;
    gap: 6px;
    width: 100%;
  }

  .series-primary-row > .series-shoot-all-btn,
  .series-primary-row > .series-animate-btn {
    flex: 1;
    width: auto;
  }

  .series-animate-btn {
    border: none;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12.5px;
    font-weight: 700;
    color: #fff;
    background: linear-gradient(135deg, #059669, #0d9488);
    cursor: pointer;
    transition: filter 0.15s ease;
  }

  .series-animate-btn:hover:not(:disabled) {
    filter: brightness(1.1);
  }

  .series-animate-btn:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }

  .stitched-movie-box {
    border-radius: 8px;
    border: 1px solid rgba(16, 185, 129, 0.45);
    background: rgba(16, 185, 129, 0.08);
    padding: 6px;
    display: flex;
    flex-direction: column;
    gap: 5px;
  }

  .stitched-movie-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 11.5px;
    font-weight: 700;
    color: #6ee7b7;
  }

  .stitched-movie-dl {
    padding: 2px 7px;
    border-radius: 6px;
    background: rgba(16, 185, 129, 0.22);
    color: #ecfdf5;
    text-decoration: none;
    font-size: 11px;
    font-weight: 700;
  }

  .stitched-movie-dl:hover {
    background: #10b981;
    color: #fff;
  }

  .stitched-movie-player {
    width: 100%;
    max-height: 180px;
    border-radius: 6px;
    background: #000;
    object-fit: contain;
  }

  .story-util-btn.stitch {
    border-color: rgba(16, 185, 129, 0.45);
    background: rgba(16, 185, 129, 0.14);
    color: #a7f3d0;
  }

  .story-util-btn.stitch:hover:not(:disabled) {
    background: #10b981;
    color: #fff;
  }

  .story-seed-banner {
    border-radius: 9px;
    border: 1px solid rgba(139, 92, 246, 0.55);
    background: rgba(139, 92, 246, 0.14);
    padding: 9px 10px;
    display: flex;
    flex-direction: column;
    gap: 7px;
  }

  .story-seed-banner-title {
    font-size: 12px;
    font-weight: 700;
    color: #ede9fe;
  }

  .story-seed-banner-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .story-seed-append-btn {
    flex: 1;
    min-width: 140px;
    padding: 6px 10px;
    border-radius: 7px;
    border: none;
    background: linear-gradient(135deg, #059669, #0d9488);
    color: #fff;
    font-size: 11.5px;
    font-weight: 700;
    cursor: pointer;
  }

  .story-seed-new-btn {
    padding: 6px 10px;
    border-radius: 7px;
    border: 1px solid rgba(255, 255, 255, 0.18);
    background: rgba(255, 255, 255, 0.08);
    color: #f3e8ff;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
  }

  .story-seed-cancel-btn {
    padding: 6px 9px;
    border-radius: 7px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: transparent;
    color: #cbb6d9;
    font-size: 11.5px;
    cursor: pointer;
  }

  .scene-sub-link.active-ref {
    background: rgba(16, 185, 129, 0.18);
    border-color: rgba(16, 185, 129, 0.5);
    color: #6ee7b7;
  }

  .story-continue-inline {
    display: flex;
    gap: 6px;
    padding-top: 2px;
  }

  .add-scene-inline-btn {
    flex: 1;
    padding: 6px 8px;
    border-radius: 8px;
    border: 1px dashed rgba(255, 255, 255, 0.16);
    background: transparent;
    color: #998094;
    font-size: 11.5px;
    cursor: pointer;
  }

  .add-scene-inline-btn.highlight {
    border-color: color-mix(in srgb, var(--accent) 45%, transparent);
    color: #f9a8d4;
  }

  .storyboard-footer {
    padding: 10px 12px;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
    background: rgba(15, 10, 16, 0.96);
    display: flex;
    flex-direction: column;
    gap: 7px;
  }

  .series-shoot-all-btn,
  .series-stop-btn {
    width: 100%;
    border: none;
    border-radius: 8px;
    padding: 8px 12px;
    font-size: 12.5px;
    font-weight: 700;
    color: #fff;
    cursor: pointer;
  }

  .series-shoot-all-btn {
    background: var(--accent-gradient);
  }

  .series-stop-btn {
    background: #ef4444;
  }

  .storyboard-footer-sub {
    display: flex;
    gap: 6px;
  }

  .story-util-btn {
    flex: 1;
    padding: 5px 8px;
    border-radius: 7px;
    border: 1px solid rgba(255, 255, 255, 0.12);
    background: rgba(255, 255, 255, 0.05);
    color: #E6D3DF;
    font-size: 11px;
    font-weight: 600;
    cursor: pointer;
  }

  .story-util-btn.civitai {
    border-color: color-mix(in srgb, var(--accent) 40%, transparent);
    background: color-mix(in srgb, var(--accent) 12%, transparent);
    color: #F9A8D4;
  }

  /* Light Theme Overrides for Director Panel & Buttons */
  .krea-studio-root.light-theme .toggle-director-pill {
    background: #ffffff;
    border: 1px solid #c4b5fd;
    color: #6d28d9;
    box-shadow: 0 1px 3px rgba(109, 40, 217, 0.06);
  }
  .krea-studio-root.light-theme .toggle-director-pill:hover {
    background: #f5f3ff;
    color: #5b21b6;
    border-color: #a78bfa;
  }
  .krea-studio-root.light-theme .toggle-director-pill.open,
  .krea-studio-root.light-theme .toggle-director-pill.active {
    background: #ede9fe;
    color: #5b21b6;
    border-color: #8b5cf6;
    font-weight: 600;
  }

  .krea-studio-root.light-theme .story-folders-bar {
    border-bottom-color: #F2E5ED;
  }
  .krea-studio-root.light-theme .story-folder-pill:not(.active) {
    background: #ffffff;
    border-color: #E6D3DF;
    color: #352339;
  }
  .krea-studio-root.light-theme .story-folder-pill:not(.active):hover {
    background: #ede9fe;
    border-color: #a78bfa;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .story-open-director-chip {
    background: #ede9fe;
    border-color: #8b5cf6;
    color: #5b21b6;
  }

  .krea-studio-root.light-theme .director-panel {
    background: #FCF7FA;
    border-left-color: #E6D3DF;
    color: #0F0A10;
    box-shadow: -6px 0 22px rgba(15, 10, 16, 0.08);
  }
  .krea-studio-root.light-theme .director-header,
  .krea-studio-root.light-theme .director-composer,
  .krea-studio-root.light-theme .storyboard-footer {
    background: #ffffff;
    border-color: #F2E5ED;
  }
  .krea-studio-root.light-theme .director-title,
  .krea-studio-root.light-theme .scene-title-input,
  .krea-studio-root.light-theme .setup-card-toggle,
  .krea-studio-root.light-theme .empty-director-greeting {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .director-subtitle,
  .krea-studio-root.light-theme .director-msg-author {
    color: #664D5F;
  }
  .krea-studio-root.light-theme .mini-act-btn {
    background: #ffffff;
    border-color: #E6D3DF;
    color: #352339;
  }
  .krea-studio-root.light-theme .mini-act-btn:hover:not(:disabled) {
    background: #F7ECF2;
    border-color: #c4b5fd;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .mini-act-btn.primary {
    background: #8b5cf6;
    border-color: transparent;
    color: #ffffff;
  }

  /* GPU Render Node pill & popup (dark + light themes) */
  .render-node-control {
    position: relative;
    display: inline-flex;
    align-items: center;
  }
  .render-node-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 10px;
    border-radius: 999px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(255, 255, 255, 0.05);
    color: #e6d5e0;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
    transition: background 0.15s ease, border-color 0.15s ease;
  }
  .render-node-pill:hover,
  .render-node-pill.open {
    background: rgba(255, 255, 255, 0.11);
    border-color: rgba(167, 139, 250, 0.55);
  }
  .render-node-pill.connected {
    border-color: rgba(16, 185, 129, 0.5);
    background: rgba(16, 185, 129, 0.12);
    color: #a7f3d0;
  }
  .render-node-pill.sleeping {
    border-color: rgba(245, 158, 11, 0.55);
    background: rgba(245, 158, 11, 0.12);
    color: #fde68a;
  }
  .rn-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: rgba(255, 255, 255, 0.35);
    flex-shrink: 0;
  }
  .rn-dot.online {
    background: #10b981;
    box-shadow: 0 0 6px rgba(16, 185, 129, 0.8);
  }
  .rn-dot.offline {
    background: #f59e0b;
    box-shadow: 0 0 6px rgba(245, 158, 11, 0.7);
  }
  .render-node-popup {
    right: 0;
    left: auto;
    width: 310px;
    max-width: calc(100vw - 24px);
    padding: 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    z-index: 60;
  }
  .rn-status-badge {
    font-size: 10.5px;
    font-weight: 600;
    padding: 2px 7px;
    border-radius: 999px;
  }
  .rn-status-badge.online {
    background: rgba(16, 185, 129, 0.18);
    color: #6ee7b7;
  }
  .rn-status-badge.offline {
    background: rgba(245, 158, 11, 0.2);
    color: #fcd34d;
  }
  .rn-desc {
    margin: 0;
    font-size: 11.5px;
    line-height: 1.4;
    color: #b79eb0;
  }
  .rn-input-row {
    display: flex;
    gap: 6px;
  }
  .rn-link-input {
    flex: 1;
    min-width: 0;
    padding: 6px 9px;
    border-radius: 7px;
    border: 1px solid rgba(255, 255, 255, 0.16);
    background: rgba(15, 10, 16, 0.7);
    color: #f8edf4;
    font-size: 12px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  }
  .rn-connect-btn {
    padding: 6px 11px;
    border-radius: 7px;
    border: none;
    background: #8b5cf6;
    color: #ffffff;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
  }
  .rn-connect-btn:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
  .rn-details-box {
    padding: 8px 10px;
    border-radius: 8px;
    border: 1px solid rgba(245, 158, 11, 0.35);
    background: rgba(245, 158, 11, 0.08);
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .rn-details-box.online {
    border-color: rgba(16, 185, 129, 0.38);
    background: rgba(16, 185, 129, 0.08);
  }
  .rn-gpu-line {
    font-size: 12px;
    color: #f2e5ed;
    display: flex;
    gap: 5px;
    align-items: center;
    flex-wrap: wrap;
  }
  .rn-tags {
    display: flex;
    flex-wrap: wrap;
    gap: 4px;
  }
  .rn-chip {
    font-size: 10.5px;
    padding: 2px 6px;
    border-radius: 5px;
    background: rgba(139, 92, 246, 0.22);
    color: #ddd6fe;
  }
  .rn-offline-text {
    font-size: 11.5px;
    line-height: 1.35;
    color: #fde68a;
  }
  .rn-footer-actions {
    display: flex;
    gap: 6px;
    margin-top: 2px;
  }
  .rn-error-msg {
    font-size: 11.5px;
    color: #fca5a5;
  }
  .rn-template-link {
    font-size: 11.5px;
    padding-top: 4px;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
  }
  .rn-template-link a {
    color: #c4b5fd;
    text-decoration: none;
  }
  .rn-template-link a:hover {
    text-decoration: underline;
  }

  .krea-studio-root.light-theme .render-node-pill {
    background: #ffffff;
    border-color: #E6D3DF;
    color: #352339;
  }
  .krea-studio-root.light-theme .render-node-pill:hover,
  .krea-studio-root.light-theme .render-node-pill.open {
    background: #F7ECF2;
    border-color: #8b5cf6;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .render-node-pill.connected {
    background: #ecfdf5;
    border-color: #10b981;
    color: #065f46;
  }
  .krea-studio-root.light-theme .render-node-pill.sleeping {
    background: #fffbeb;
    border-color: #f59e0b;
    color: #92400e;
  }
  .krea-studio-root.light-theme .rn-dot {
    background: #b8a3b2;
  }
  .krea-studio-root.light-theme .rn-status-badge.online {
    background: #d1fae5;
    color: #065f46;
  }
  .krea-studio-root.light-theme .rn-status-badge.offline {
    background: #fef3c7;
    color: #92400e;
  }
  .krea-studio-root.light-theme .rn-desc {
    color: #664D5F;
  }
  .krea-studio-root.light-theme .rn-link-input {
    background: #ffffff;
    border-color: #D8C4D1;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .rn-details-box {
    background: #fffbeb;
    border-color: #fbbf24;
  }
  .krea-studio-root.light-theme .rn-details-box.online {
    background: #ecfdf5;
    border-color: #34d399;
  }
  .krea-studio-root.light-theme .rn-gpu-line {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .rn-chip {
    background: #ede9fe;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .rn-offline-text {
    color: #92400e;
  }
  .krea-studio-root.light-theme .rn-error-msg {
    color: #b91c1c;
  }
  .krea-studio-root.light-theme .rn-template-link {
    border-top-color: #E6D3DF;
  }
  .krea-studio-root.light-theme .rn-template-link a {
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .director-seat-trigger:hover,
  .krea-studio-root.light-theme .director-seat-trigger.open {
    background: #f5f3ff;
    border-color: #c4b5fd;
  }
  .krea-studio-root.light-theme .director-seat-menu {
    background: #ffffff;
    border-color: #E6D3DF;
    box-shadow: 0 12px 28px rgba(15, 10, 16, 0.14);
  }
  .krea-studio-root.light-theme .director-seat-option {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .director-seat-option:hover {
    background: #F7ECF2;
  }
  .krea-studio-root.light-theme .director-seat-option.active {
    background: #ede9fe;
    border-color: #a78bfa;
  }
  .krea-studio-root.light-theme .director-seat-opt-name {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .director-seat-opt-desc {
    color: #664D5F;
  }
  .krea-studio-root.light-theme .director-seat-badge {
    background: #ede9fe;
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .director-seat-check {
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .director-close-btn {
    color: #664D5F;
  }
  .krea-studio-root.light-theme .director-close-btn:hover {
    background: #F2E5ED;
    color: #0F0A10;
  }

  .krea-studio-root.light-theme .director-mode-tabs {
    background: #F2E5ED;
    border-color: #E6D3DF;
  }
  .krea-studio-root.light-theme .director-tab-btn {
    color: #352339;
    background: transparent;
  }
  .krea-studio-root.light-theme .director-tab-btn:hover {
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .animate-scene-btn:hover:not(:disabled),
  .krea-studio-root.light-theme .transition-scene-btn:hover:not(:disabled) {
    background: #059669;
    border-color: #059669;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .stitched-movie-box {
    background: #ecfdf5;
    border-color: #10b981;
  }
  .krea-studio-root.light-theme .stitched-movie-header {
    color: #065f46;
  }
  .krea-studio-root.light-theme .stitched-movie-dl {
    background: #d1fae5;
    color: #065f46;
  }
  .krea-studio-root.light-theme .stitched-movie-dl:hover {
    background: #059669;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .story-util-btn.stitch {
    background: #ecfdf5;
    border-color: #10b981;
    color: #065f46;
  }
  .krea-studio-root.light-theme .story-util-btn.stitch:hover:not(:disabled) {
    background: #059669;
    border-color: #059669;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .story-seed-banner {
    background: #f5f3ff;
    border-color: #8b5cf6;
  }
  .krea-studio-root.light-theme .story-seed-banner-title {
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .story-seed-new-btn {
    background: #ffffff;
    border-color: #c4b5fd;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .story-seed-cancel-btn {
    border-color: #ddd6fe;
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .story-reset-btn {
    background: #fef2f2;
    border-color: #fca5a5;
    color: #b91c1c;
  }
  .krea-studio-root.light-theme .story-reset-btn:hover {
    background: #fee2e2;
    border-color: #ef4444;
    color: #991b1b;
  }
  .krea-studio-root.light-theme .story-reset-banner {
    background: #fef2f2;
    border-color: #f87171;
  }
  .krea-studio-root.light-theme .story-reset-banner-title {
    color: #991b1b;
  }
  .krea-studio-root.light-theme .dir-storyboard-btn,
  .krea-studio-root.light-theme .quick-chip.video-story-chip {
    background: #f5f3ff;
    border-color: #8b5cf6;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .dir-storyboard-btn:hover:not(:disabled),
  .krea-studio-root.light-theme .quick-chip.video-story-chip:hover:not(:disabled) {
    background: #7c3aed;
    border-color: #7c3aed;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .story-pipeline-bar {
    background: #faf5ff;
    border-bottom-color: #e9d5ff;
  }
  .krea-studio-root.light-theme .pipeline-step {
    background: #ffffff;
    border-color: #d8c6d4;
    color: #5c4658;
  }
  .krea-studio-root.light-theme .pipeline-step:hover:not(:disabled) {
    background: #f5f3ff;
    border-color: #8b5cf6;
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .pipeline-step.active {
    background: #ede9fe;
    border-color: #8b5cf6;
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .pipeline-step.done {
    background: #ecfdf5;
    border-color: #10b981;
    color: #065f46;
  }
  .krea-studio-root.light-theme .pipe-num {
    background: rgba(91, 33, 182, 0.12);
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .pipeline-step.done .pipe-num {
    background: #10b981;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .pipe-arrow {
    color: #998094;
  }
  .krea-studio-root.light-theme .pipeline-runtime,
  .krea-studio-root.light-theme .scene-duration-select {
    background: #f5f3ff;
    border-color: #c4b5fd;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .scene-sub-link.active-ref {
    background: #ecfdf5;
    border-color: #10b981;
    color: #065f46;
  }
  .krea-studio-root.light-theme .add-scene-inline-btn {
    background: #ffffff;
    border-color: #998094;
    color: #352339;
    font-weight: 500;
  }
  .krea-studio-root.light-theme .add-scene-inline-btn.highlight {
    background: #fdf2f8;
    border-color: #db2777;
    color: #9d174d;
  }
  .krea-studio-root.light-theme .story-util-btn {
    background: #FCF7FA;
    border-color: #E6D3DF;
    color: #1A121D;
  }
  .krea-studio-root.light-theme .story-util-btn:hover {
    background: #F2E5ED;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .story-util-btn.civitai {
    background: #FCE7F3;
    border-color: var(--accent-hover);
    color: #BE185D;
  }

  .civitai-publish-btn.published {
    color: #34d399 !important;
  }
  .civitai-publish-modal {
    max-width: 520px;
    width: 94%;
  }
  .civitai-pub-toggles {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-top: 4px;
    padding: 10px 12px;
    border-radius: 10px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.08);
  }
  .civitai-check-row {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 12.5px;
    color: #E6D3DF;
    cursor: pointer;
    user-select: none;
  }
  .civitai-check-row input[type="checkbox"] {
    accent-color: #8b5cf6;
    width: 15px;
    height: 15px;
    flex-shrink: 0;
  }
  .civitai-pub-alert {
    margin-top: 10px;
    padding: 11px 13px;
    border-radius: 10px;
    font-size: 12.5px;
    line-height: 1.45;
  }
  .civitai-pub-alert.error {
    background: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(239, 68, 68, 0.35);
    color: #fca5a5;
  }
  .civitai-pub-alert.success {
    background: rgba(16, 185, 129, 0.13);
    border: 1px solid rgba(16, 185, 129, 0.35);
    color: #d1fae5;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .civitai-pub-success-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .civitai-user-pill {
    font-size: 11px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    background: rgba(139, 92, 246, 0.25);
    color: #ddd6fe;
  }
  .civitai-linked-res {
    font-size: 11.5px;
    opacity: 0.9;
  }
  .civitai-pub-links {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-top: 2px;
  }
  .civitai-open-post-btn {
    display: inline-flex;
    align-items: center;
    padding: 6px 12px;
    border-radius: 8px;
    background: #10b981;
    color: #ffffff !important;
    font-weight: 600;
    font-size: 12px;
    text-decoration: none;
  }
  .civitai-open-post-btn:hover {
    background: #059669;
  }
  .civitai-edit-post-link {
    font-size: 12px;
    color: #F9A8D4;
    text-decoration: underline;
  }
  .krea-studio-root.light-theme .civitai-pub-toggles {
    background: #FCF7FA;
    border-color: #F2E5ED;
  }
  .krea-studio-root.light-theme .civitai-check-row {
    color: #352339;
  }
  .krea-studio-root.light-theme .civitai-pub-alert.error {
    background: #fef2f2;
    border-color: #fecaca;
    color: #b91c1c;
  }
  .krea-studio-root.light-theme .civitai-pub-alert.success {
    background: #ecfdf5;
    border-color: #a7f3d0;
    color: #065f46;
  }
  .krea-studio-root.light-theme .civitai-user-pill {
    background: #ede9fe;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .civitai-edit-post-link {
    color: #DB2777;
  }

  @media (max-width: 960px) {
    .director-panel {
      position: absolute;
      top: 0;
      right: 0;
      bottom: 0;
      width: min(100%, 390px);
      min-width: 0;
      max-width: 100%;
    }

    .director-resize-handle {
      display: none;
    }
  }

  .studio-brand-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 5px 12px;
    border-radius: 999px;
    font-size: 13px;
    font-weight: 600;
    background: rgba(139, 92, 246, 0.14);
    border: 1px solid rgba(139, 92, 246, 0.32);
    color: inherit;
  }

  .studio-tier-badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 600;
    white-space: nowrap;
  }

  .studio-tier-badge.muse {
    background: linear-gradient(135deg, color-mix(in srgb, var(--accent) 18%, transparent), rgba(139, 92, 246, 0.22));
    border: 1px solid color-mix(in srgb, var(--accent) 42%, transparent);
    color: #fbcfe8;
  }

  .krea-studio-root.light-theme .studio-tier-badge.muse {
    background: #fdf2f8;
    border-color: #f9a8d4;
    color: #9d174d;
  }

  .studio-tier-badge.member {
    background: color-mix(in srgb, var(--accent) 16%, transparent);
    border: 1px solid color-mix(in srgb, var(--accent) 38%, transparent);
    color: #FBCFE8;
  }

  .krea-studio-root.light-theme .studio-tier-badge.member {
    background: #FDF2F8;
    border-color: #F9A8D4;
    color: #BE185D;
  }

  .studio-tier-badge.guest-pass-btn {
    background: rgba(255, 255, 255, 0.06);
    border: 1px dashed rgba(139, 92, 246, 0.5);
    color: inherit;
    cursor: pointer;
    transition: background 0.15s ease, border-color 0.15s ease;
  }

  .studio-tier-badge.guest-pass-btn:hover {
    background: rgba(139, 92, 246, 0.18);
    border-style: solid;
  }

  .pill-btn.locked-pill {
    opacity: 0.68;
  }

  .studio-notice-banner {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 9px 12px;
    margin-bottom: 8px;
    border-radius: 10px;
    background: rgba(139, 92, 246, 0.14);
    border: 1px solid rgba(139, 92, 246, 0.38);
    font-size: 12.5px;
    line-height: 1.45;
  }

  .krea-studio-root.light-theme .studio-notice-banner {
    background: #f5f3ff;
    border-color: #c4b5fd;
    color: #3b0764;
  }

  .studio-byo-teaser {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px 12px;
    padding: 8px 12px;
    margin-bottom: 8px;
    border-radius: 10px;
    background: linear-gradient(135deg, rgba(99, 102, 241, 0.14), rgba(236, 72, 153, 0.10));
    border: 1px solid rgba(129, 140, 248, 0.36);
    font-size: 12.5px;
    line-height: 1.4;
  }

  .krea-studio-root.light-theme .studio-byo-teaser {
    background: linear-gradient(135deg, #eef2ff, #fdf2f8);
    border-color: #c7d2fe;
    color: #1e1b4b;
  }

  .studio-byo-teaser-copy {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    flex: 1 1 260px;
    min-width: 0;
  }

  .studio-byo-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    border-radius: 999px;
    background: rgba(99, 102, 241, 0.25);
    border: 1px solid rgba(129, 140, 248, 0.45);
    color: #e0e7ff;
    font-size: 11px;
    font-weight: 700;
    white-space: nowrap;
  }

  .krea-studio-root.light-theme .studio-byo-badge {
    background: #e0e7ff;
    border-color: #a5b4fc;
    color: #3730a3;
  }

  .studio-byo-text {
    color: inherit;
    opacity: 0.94;
  }

  .studio-byo-actions {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 6px;
  }

  .studio-byo-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 5px 10px;
    border-radius: 8px;
    border: 1px solid rgba(148, 163, 184, 0.32);
    background: rgba(255, 255, 255, 0.08);
    color: inherit;
    font-size: 12px;
    font-weight: 600;
    text-decoration: none;
    cursor: pointer;
    white-space: nowrap;
    transition: background 0.15s ease, border-color 0.15s ease;
  }

  .studio-byo-btn:hover {
    background: rgba(255, 255, 255, 0.16);
    border-color: rgba(129, 140, 248, 0.6);
  }

  .studio-byo-btn.primary {
    background: #6366f1;
    border-color: #6366f1;
    color: #ffffff;
  }

  .studio-byo-btn.primary:hover {
    background: #4f46e5;
  }

  .studio-byo-btn.ghost {
    background: transparent;
  }

  .krea-studio-root.light-theme .studio-byo-btn {
    background: #ffffff;
    border-color: #c7d2fe;
    color: #312e81;
  }

  .krea-studio-root.light-theme .studio-byo-btn.primary {
    background: #4f46e5;
    border-color: #4f46e5;
    color: #ffffff;
  }

  .krea-studio-root.light-theme .studio-byo-btn.ghost {
    background: transparent;
  }

  .studio-byo-teaser.highlight-pulse {
    animation: studioByoPulse 0.75s ease-in-out 3;
    border-color: #a5b4fc;
    box-shadow: 0 0 0 3px rgba(129, 140, 248, 0.35), 0 8px 24px rgba(99, 102, 241, 0.28);
  }

  @keyframes studioByoPulse {
    0%, 100% {
      transform: scale(1);
    }
    50% {
      transform: scale(1.012);
    }
  }

  .gpu-unlock-backdrop {
    position: fixed;
    inset: 0;
    z-index: 12000;
    background: rgba(7, 6, 14, 0.72);
    backdrop-filter: blur(6px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }

  .gpu-unlock-modal {
    width: min(760px, 100%);
    max-height: calc(100dvh - 32px);
    overflow-y: auto;
    border-radius: 16px;
    background: #14111f;
    border: 1px solid rgba(167, 139, 250, 0.32);
    color: #f4f2fb;
    padding: 20px 22px;
    box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55);
  }

  .gpu-unlock-modal.single-col {
    width: min(460px, 100%);
  }

  .krea-studio-root.light-theme .gpu-unlock-modal {
    background: #ffffff;
    border-color: #c7d2fe;
    color: #1e1b4b;
    box-shadow: 0 24px 64px rgba(30, 27, 75, 0.18);
  }

  .gpu-unlock-head {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 16px;
  }

  .gpu-unlock-head h3 {
    margin: 0 0 4px 0;
    font-size: 18px;
    font-weight: 700;
  }

  .gpu-unlock-sub {
    margin: 0;
    font-size: 13px;
    opacity: 0.8;
    line-height: 1.45;
  }

  .gpu-unlock-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
    gap: 14px;
  }

  .gpu-unlock-card {
    display: flex;
    flex-direction: column;
    gap: 12px;
    padding: 16px;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(148, 163, 184, 0.22);
  }

  .gpu-unlock-card.featured {
    background: linear-gradient(145deg, rgba(99, 102, 241, 0.16), rgba(236, 72, 153, 0.09));
    border-color: rgba(129, 140, 248, 0.48);
  }

  .krea-studio-root.light-theme .gpu-unlock-card {
    background: #f8fafc;
    border-color: #e2e8f0;
  }

  .krea-studio-root.light-theme .gpu-unlock-card.featured {
    background: linear-gradient(145deg, #eef2ff, #fdf2f8);
    border-color: #a5b4fc;
  }

  .gpu-unlock-tag {
    display: inline-flex;
    align-items: center;
    padding: 2px 9px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 700;
    background: rgba(99, 102, 241, 0.28);
    color: #e0e7ff;
    margin-bottom: 8px;
  }

  .gpu-unlock-tag.subtle {
    background: rgba(148, 163, 184, 0.18);
    color: #cbd5e1;
  }

  .krea-studio-root.light-theme .gpu-unlock-tag {
    background: #e0e7ff;
    color: #3730a3;
  }

  .krea-studio-root.light-theme .gpu-unlock-tag.subtle {
    background: #e2e8f0;
    color: #334155;
  }

  .gpu-unlock-card h4 {
    margin: 0 0 6px 0;
    font-size: 15px;
    font-weight: 700;
  }

  .gpu-unlock-card p {
    margin: 0;
    font-size: 12.5px;
    line-height: 1.45;
    opacity: 0.86;
  }

  .gpu-unlock-autopause {
    padding: 8px 10px;
    border-radius: 9px;
    background: rgba(16, 185, 129, 0.16);
    border: 1px solid rgba(52, 211, 153, 0.42);
    color: #a7f3d0;
    font-size: 12.5px;
    font-weight: 700;
    line-height: 1.35;
  }

  .krea-studio-root.light-theme .gpu-unlock-autopause {
    background: #ecfdf5;
    border-color: #6ee7b7;
    color: #065f46;
  }

  .gpu-unlock-packs,
  .gpu-unlock-links {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-top: auto;
  }

  .gpu-pack-btn {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    width: 100%;
    padding: 10px 12px;
    border-radius: 10px;
    border: 1px solid rgba(148, 163, 184, 0.3);
    background: rgba(255, 255, 255, 0.08);
    color: inherit;
    font-size: 13px;
    font-weight: 600;
    text-decoration: none;
    cursor: pointer;
    box-sizing: border-box;
    transition: background 0.15s ease, border-color 0.15s ease, transform 0.12s ease;
  }

  .gpu-pack-btn:hover:not(:disabled) {
    background: rgba(255, 255, 255, 0.15);
    border-color: rgba(129, 140, 248, 0.65);
    transform: translateY(-1px);
  }

  .gpu-pack-btn.primary {
    background: #6366f1;
    border-color: #6366f1;
    color: #ffffff;
  }

  .gpu-pack-btn.primary:hover:not(:disabled) {
    background: #4f46e5;
  }

  .gpu-pack-btn.ghost {
    background: transparent;
  }

  .krea-studio-root.light-theme .gpu-pack-btn {
    background: #ffffff;
    border-color: #cbd5e1;
    color: #1e1b4b;
  }

  .krea-studio-root.light-theme .gpu-pack-btn.primary {
    background: #4f46e5;
    border-color: #4f46e5;
    color: #ffffff;
  }

  .gpu-unlock-note {
    padding: 8px 10px;
    border-radius: 8px;
    background: rgba(99, 102, 241, 0.14);
    border: 1px solid rgba(129, 140, 248, 0.35);
    font-size: 12px;
    line-height: 1.4;
  }

  .gpu-unlock-legal {
    font-size: 11px;
    opacity: 0.72;
  }

  .studio-notice-text {
    flex: 1;
    white-space: pre-line;
  }

  .studio-notice-actions {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }

  .studio-notice-cta {
    display: inline-flex;
    align-items: center;
    padding: 5px 11px;
    border-radius: 7px;
    background: var(--accent-gradient);
    color: #fff !important;
    font-weight: 600;
    font-size: 12px;
    text-decoration: none;
    white-space: nowrap;
  }

  .studio-notice-pass-btn {
    padding: 5px 9px;
    border-radius: 7px;
    border: 1px solid rgba(255, 255, 255, 0.22);
    background: rgba(255, 255, 255, 0.08);
    color: inherit;
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    white-space: nowrap;
  }

  .krea-studio-root.light-theme .studio-notice-pass-btn {
    border-color: #c4b5fd;
    background: #fff;
  }

  .studio-notice-close {
    background: transparent;
    border: none;
    color: inherit;
    opacity: 0.7;
    cursor: pointer;
    font-size: 14px;
    padding: 2px 5px;
  }

  /* Video Mode Card & Controls Styles */
  .sliders-panel.video-sliders-panel {
    grid-template-columns: minmax(0, 1.15fr) minmax(0, 0.9fr) minmax(0, 1.35fr);
  }

  @media (max-width: 900px) {
    .sliders-panel.video-sliders-panel {
      grid-template-columns: 1fr;
    }
  }

  .gallery-video-hover-layer {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    display: block;
    object-fit: cover;
    opacity: 0;
    transition: opacity 0.22s ease, transform 0.3s ease;
    pointer-events: none;
    z-index: 2;
  }

  .gallery-video-hover-layer.is-playing {
    opacity: 1;
  }

  .gallery-card:hover .gallery-video-hover-layer {
    transform: scale(1.03);
  }

  .video-card-badge {
    position: absolute;
    top: 8px;
    left: 8px;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 3px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.01em;
    color: #FCF7FA;
    background: rgba(15, 10, 16, 0.76);
    border: 1px solid rgba(139, 92, 246, 0.45);
    backdrop-filter: blur(8px);
    pointer-events: none;
    z-index: 3;
  }

  .toolbar-btn.card-animate-btn:hover,
  .toolbar-btn.card-animate-btn.active,
  .toolbar-btn.card-extend-btn:hover,
  .toolbar-btn.card-extend-btn.active {
    color: #c4b5fd;
    background: rgba(139, 92, 246, 0.24);
    opacity: 1;
  }

  .extend-video-chip {
    border-color: rgba(139, 92, 246, 0.55) !important;
    background: rgba(139, 92, 246, 0.14) !important;
  }

  .card-toolbar .card-ref-btn.active {
    color: #ede9fe;
    background: rgba(139, 92, 246, 0.28);
    opacity: 1;
  }

  .krea-studio-root.light-theme .toolbar-btn.card-animate-btn.active,
  .krea-studio-root.light-theme .toolbar-btn.card-extend-btn.active,
  .krea-studio-root.light-theme .card-toolbar .card-ref-btn.active {
    color: #6d28d9;
    background: rgba(124, 58, 237, 0.16);
    opacity: 1;
  }

  .gallery-card.is-attached-ref {
    border-color: rgba(139, 92, 246, 0.75);
    box-shadow: 0 0 0 1px rgba(139, 92, 246, 0.45), 0 8px 22px rgba(139, 92, 246, 0.18);
  }

  .krea-studio-root.light-theme .gallery-card.is-attached-ref {
    border-color: #7c3aed;
    box-shadow: 0 0 0 2px rgba(124, 58, 237, 0.22), 0 6px 18px rgba(124, 58, 237, 0.14);
  }

  .attached-ref-card-badge {
    position: absolute;
    top: 8px;
    left: 8px;
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 3px 9px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.01em;
    color: #ffffff;
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.92), color-mix(in srgb, var(--accent) 92%, transparent));
    border: 1px solid rgba(221, 214, 254, 0.55);
    box-shadow: 0 3px 10px rgba(15, 10, 16, 0.45);
    backdrop-filter: blur(8px);
    pointer-events: none;
    z-index: 3;
  }

  .swap-refs-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 26px;
    height: 26px;
    border-radius: 999px;
    border: 1px solid rgba(139, 92, 246, 0.42);
    background: rgba(139, 92, 246, 0.16);
    color: #ddd6fe;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
    transition: all 0.16s ease;
    padding: 0;
  }

  .swap-refs-btn:hover {
    background: rgba(139, 92, 246, 0.34);
    border-color: #a78bfa;
    color: #ffffff;
    transform: scale(1.06);
  }

  .krea-studio-root.light-theme .swap-refs-btn {
    background: #f5f3ff;
    border-color: #c4b5fd;
    color: #6d28d9;
  }

  .krea-studio-root.light-theme .swap-refs-btn:hover {
    background: #ede9fe;
    border-color: #7c3aed;
    color: #5b21b6;
  }

  /* --- CivitAI LoRA Thumbnails, Browser Modal & Negative Prompt --- */
  .trigger-label-with-thumb {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    min-width: 0;
    overflow: hidden;
  }
  .lora-thumb-mini {
    width: 22px;
    height: 22px;
    border-radius: 5px;
    object-fit: cover;
    object-position: center 20%;
    flex-shrink: 0;
    border: 1px solid rgba(255, 255, 255, 0.22);
  }
  .lora-thumb-row {
    width: 36px;
    height: 36px;
    border-radius: 7px;
    object-fit: cover;
    object-position: center 18%;
    flex-shrink: 0;
    border: 1px solid rgba(255, 255, 255, 0.16);
    background: rgba(255, 255, 255, 0.04);
  }
  .pill-lora-thumb {
    width: 18px;
    height: 18px;
    border-radius: 4px;
    object-fit: cover;
    object-position: center 20%;
    flex-shrink: 0;
  }
  .lora-base-tag {
    display: inline-block;
    margin-left: 5px;
    padding: 1px 5px;
    font-size: 9.5px;
    font-weight: 600;
    border-radius: 4px;
    background: rgba(139, 92, 246, 0.18);
    color: #c4b5fd;
    vertical-align: middle;
  }
  .popup-header-actions {
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }
  .civitai-add-inline-btn {
    padding: 3px 9px;
    font-size: 11px;
    font-weight: 600;
    border-radius: 6px;
    border: 1px solid rgba(168, 85, 247, 0.45);
    background: rgba(168, 85, 247, 0.16);
    color: #e9d5ff;
    cursor: pointer;
    transition: all 0.15s ease;
  }
  .civitai-add-inline-btn:hover {
    background: rgba(168, 85, 247, 0.32);
    border-color: #c084fc;
    color: #fff;
  }
  .civitai-footer-btn {
    padding: 5px 10px;
    font-size: 11.5px;
    font-weight: 600;
    border-radius: 7px;
    border: 1px dashed rgba(168, 85, 247, 0.5);
    background: rgba(168, 85, 247, 0.1);
    color: #d8b4fe;
    cursor: pointer;
    transition: all 0.15s ease;
  }
  .civitai-footer-btn:hover {
    background: rgba(168, 85, 247, 0.24);
    color: #fff;
  }
  .custom-lora-remove-btn {
    margin-left: auto;
    padding: 2px 6px;
    font-size: 11px;
    opacity: 0.55;
    border-radius: 5px;
    cursor: pointer;
  }
  .custom-lora-remove-btn:hover {
    opacity: 1;
    background: rgba(248, 81, 73, 0.2);
    color: #ff7b72;
  }
  .negative-prompt-textarea {
    width: 100%;
    margin-top: 5px;
    padding: 6px 8px;
    border-radius: 7px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(0, 0, 0, 0.28);
    color: inherit;
    font-size: 11.5px;
    line-height: 1.35;
    resize: vertical;
    min-height: 44px;
    max-height: 110px;
    font-family: inherit;
  }
  .negative-prompt-textarea:focus {
    outline: none;
    border-color: rgba(168, 85, 247, 0.65);
  }
  .factory-section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 8px;
  }
  .visual-arch-card {
    display: flex !important;
    flex-direction: row !important;
    align-items: center !important;
    gap: 10px !important;
    padding: 8px 10px !important;
    text-align: left !important;
  }
  .factory-lora-thumb {
    width: 46px;
    height: 54px;
    border-radius: 8px;
    object-fit: cover;
    object-position: center 16%;
    flex-shrink: 0;
    border: 1px solid rgba(255, 255, 255, 0.16);
  }
  .factory-lora-meta {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }
  .add-civitai-factory-card {
    border-style: dashed !important;
    border-color: rgba(168, 85, 247, 0.45) !important;
    align-items: center !important;
    justify-content: center !important;
    text-align: center !important;
  }
  .add-plus-circle {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 26px;
    height: 26px;
    border-radius: 999px;
    background: rgba(168, 85, 247, 0.22);
    color: #e9d5ff;
    font-size: 16px;
    font-weight: 700;
    margin-bottom: 2px;
  }
  .persona-lora-chip-grid {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    margin-top: 6px;
  }
  .persona-lora-chip-btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    padding: 4px 9px 4px 5px;
    border-radius: 8px;
    cursor: pointer;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(0, 0, 0, 0.22);
    color: inherit;
    transition: all 0.14s ease;
  }
  .persona-lora-chip-btn.active {
    border-color: #a855f7;
    background: rgba(168, 85, 247, 0.24);
    color: #fff;
  }
  .persona-chip-thumb {
    width: 22px;
    height: 22px;
    border-radius: 5px;
    object-fit: cover;
    object-position: center 20%;
  }
  .civitai-browser-modal {
    width: min(860px, 95vw) !important;
    max-width: 860px !important;
    max-height: 86vh !important;
    display: flex;
    flex-direction: column;
  }
  .civitai-browser-head-left {
    display: flex;
    align-items: center;
    gap: 14px;
    flex-wrap: wrap;
  }
  .civitai-mode-pills {
    display: inline-flex;
    background: rgba(255, 255, 255, 0.06);
    padding: 3px;
    border-radius: 9px;
    gap: 3px;
  }
  .civitai-mode-pill {
    padding: 4px 12px;
    border-radius: 7px;
    border: none;
    background: transparent;
    color: rgba(255, 255, 255, 0.72);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }
  .civitai-mode-pill.active {
    background: rgba(168, 85, 247, 0.35);
    color: #fff;
  }
  .civitai-search-toolbar {
    display: flex;
    gap: 8px;
    padding: 10px 18px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
  }
  .civitai-search-input {
    flex: 1;
  }
  .select-styled {
    color-scheme: dark;
    background-color: rgba(255, 255, 255, 0.06);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 8px;
    color: #f8fafc;
    cursor: pointer;
  }
  .select-styled:focus {
    border-color: #8b5cf6;
    outline: none;
  }
  .select-styled option {
    background-color: #1A121D;
    color: #f8fafc;
  }
  .civitai-sort-dropdown {
    position: relative;
    width: 176px;
    flex-shrink: 0;
  }
  .civitai-sort-trigger {
    width: 100%;
    height: 100%;
    min-height: 36px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 0 12px;
    border-radius: 8px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(255, 255, 255, 0.05);
    color: #f8fafc;
    font-size: 13px;
    font-family: inherit;
    font-weight: 500;
    cursor: pointer;
    transition: border-color 0.15s ease, background 0.15s ease;
  }
  .civitai-sort-trigger:hover {
    background: rgba(255, 255, 255, 0.08);
    border-color: rgba(168, 85, 247, 0.45);
  }
  .civitai-sort-trigger.open,
  .civitai-sort-trigger:focus-visible {
    border-color: #8b5cf6;
    outline: none;
  }
  .civitai-sort-label {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .civitai-sort-caret {
    font-size: 11px;
    opacity: 0.72;
    transition: transform 0.15s ease;
  }
  .civitai-sort-trigger.open .civitai-sort-caret {
    transform: rotate(180deg);
  }
  .civitai-sort-menu {
    position: absolute;
    top: calc(100% + 5px);
    right: 0;
    min-width: 100%;
    padding: 5px;
    border-radius: 10px;
    background: #1a1222;
    border: 1px solid rgba(168, 85, 247, 0.35);
    box-shadow: 0 12px 28px rgba(0, 0, 0, 0.55);
    z-index: 40;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .civitai-sort-option {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    width: 100%;
    padding: 7px 10px;
    border: none;
    border-radius: 7px;
    background: transparent;
    color: rgba(255, 255, 255, 0.86);
    font-size: 12.5px;
    font-family: inherit;
    text-align: left;
    cursor: pointer;
    transition: background 0.12s ease, color 0.12s ease;
  }
  .civitai-sort-option:hover {
    background: rgba(168, 85, 247, 0.18);
    color: #ffffff;
  }
  .civitai-sort-option.active {
    background: rgba(168, 85, 247, 0.32);
    color: #ffffff;
    font-weight: 600;
  }
  .civitai-sort-check {
    color: #c084fc;
    font-size: 12px;
    font-weight: 700;
  }
  .civitai-search-go-btn {
    padding: 0 16px;
    white-space: nowrap;
  }
  .civitai-browser-body {
    overflow-y: auto;
    padding: 14px 18px;
    min-height: 300px;
  }
  .civitai-browser-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 10px;
    min-height: 240px;
    opacity: 0.75;
    font-size: 13px;
    text-align: center;
  }
  .civitai-results-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(175px, 1fr));
    gap: 12px;
  }
  .civitai-lora-card {
    display: flex;
    flex-direction: column;
    border-radius: 11px;
    overflow: hidden;
    border: 1px solid rgba(255, 255, 255, 0.12);
    background: rgba(255, 255, 255, 0.03);
    transition: border-color 0.15s ease, transform 0.15s ease;
  }
  .civitai-lora-card:hover {
    border-color: rgba(168, 85, 247, 0.55);
    transform: translateY(-1px);
  }
  .civitai-card-media {
    position: relative;
    width: 100%;
    aspect-ratio: 3 / 4;
    background: rgba(0, 0, 0, 0.35);
    overflow: hidden;
  }
  .civitai-card-media img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: center 15%;
  }
  .civitai-card-base {
    position: absolute;
    top: 7px;
    left: 7px;
    padding: 2px 6px;
    font-size: 10px;
    font-weight: 700;
    border-radius: 5px;
    background: rgba(15, 10, 25, 0.78);
    color: #e9d5ff;
    backdrop-filter: blur(4px);
  }
  .civitai-card-size {
    position: absolute;
    bottom: 7px;
    right: 7px;
    padding: 2px 6px;
    font-size: 10px;
    border-radius: 5px;
    background: rgba(15, 10, 25, 0.75);
    color: rgba(255, 255, 255, 0.85);
  }
  .civitai-card-info {
    display: flex;
    flex-direction: column;
    gap: 4px;
    padding: 9px 10px 10px;
    flex: 1;
  }
  .civitai-card-title {
    font-size: 12.5px;
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .civitai-card-trigger {
    font-size: 10.5px;
    opacity: 0.72;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .civitai-card-trigger.muted {
    opacity: 0.45;
  }
  .civitai-card-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    margin-top: auto;
    padding-top: 6px;
  }
  .civitai-ext-link {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 26px;
    height: 26px;
    border-radius: 6px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    color: inherit;
    text-decoration: none;
    font-size: 12px;
    opacity: 0.75;
  }
  .civitai-ext-link:hover {
    opacity: 1;
    border-color: rgba(255, 255, 255, 0.35);
  }
  .civitai-pick-btn {
    flex: 1;
    height: 26px;
    border-radius: 6px;
    border: 1px solid rgba(168, 85, 247, 0.55);
    background: rgba(168, 85, 247, 0.22);
    color: #f3e8ff;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.14s ease;
  }
  .civitai-pick-btn:hover {
    background: rgba(168, 85, 247, 0.42);
    color: #fff;
  }
  .civitai-pick-btn.added {
    border-color: rgba(52, 211, 153, 0.5);
    background: rgba(16, 185, 129, 0.18);
    color: #a7f3d0;
  }

  /* Light theme overrides for CivitAI LoRA UI & Negative Prompt */
  .krea-studio-root.light-theme .lora-thumb-mini,
  .krea-studio-root.light-theme .lora-thumb-row,
  .krea-studio-root.light-theme .factory-lora-thumb {
    border-color: rgba(124, 58, 237, 0.22);
    background: #f5f3ff;
  }
  .krea-studio-root.light-theme .lora-base-tag {
    background: #ede9fe;
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .civitai-add-inline-btn {
    background: #f5f3ff;
    border-color: rgba(124, 58, 237, 0.35);
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .civitai-add-inline-btn:hover {
    background: #ede9fe;
    border-color: #7c3aed;
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .civitai-footer-btn {
    background: #faf5ff;
    border-color: rgba(124, 58, 237, 0.4);
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .civitai-footer-btn:hover {
    background: #ede9fe;
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .negative-prompt-textarea {
    background: #f8fafc;
    border-color: #cbd5e1;
    color: #1e293b;
  }
  .krea-studio-root.light-theme .negative-prompt-textarea:focus {
    border-color: #7c3aed;
    background: #ffffff;
  }
  .krea-studio-root.light-theme .persona-lora-chip-btn {
    background: #f8fafc;
    border-color: #e2e8f0;
    color: #334155;
  }
  .krea-studio-root.light-theme .persona-lora-chip-btn.active {
    background: #ede9fe;
    border-color: #7c3aed;
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .add-plus-circle {
    background: #ede9fe;
    color: #6d28d9;
  }
  .krea-studio-root.light-theme .civitai-mode-pills {
    background: #f1f5f9;
  }
  .krea-studio-root.light-theme .civitai-mode-pill {
    color: #475569;
  }
  .krea-studio-root.light-theme .civitai-mode-pill.active {
    background: #7c3aed;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .select-styled {
    color-scheme: light;
    background-color: #FCF7FA;
    border-color: #E6D3DF;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .select-styled option {
    background-color: #ffffff;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .civitai-search-toolbar {
    border-bottom-color: #e2e8f0;
  }
  .krea-studio-root.light-theme .civitai-sort-trigger {
    background: #FCF7FA;
    border-color: #E6D3DF;
    color: #0F0A10;
  }
  .krea-studio-root.light-theme .civitai-sort-trigger:hover {
    background: #F7ECF2;
    border-color: #c4b5fd;
  }
  .krea-studio-root.light-theme .civitai-sort-trigger.open {
    border-color: #7c3aed;
    background: #ffffff;
  }
  .krea-studio-root.light-theme .civitai-sort-menu {
    background: #ffffff;
    border-color: #ddd6fe;
    box-shadow: 0 10px 26px rgba(15, 10, 16, 0.14);
  }
  .krea-studio-root.light-theme .civitai-sort-option {
    color: #334155;
  }
  .krea-studio-root.light-theme .civitai-sort-option:hover {
    background: #f5f3ff;
    color: #4c1d95;
  }
  .krea-studio-root.light-theme .civitai-sort-option.active {
    background: #ede9fe;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .civitai-sort-check {
    color: #7c3aed;
  }
  .krea-studio-root.light-theme .civitai-lora-card {
    background: #ffffff;
    border-color: #e2e8f0;
    color: #1e293b;
  }
  .krea-studio-root.light-theme .civitai-lora-card:hover {
    border-color: #8b5cf6;
  }
  .krea-studio-root.light-theme .civitai-ext-link {
    border-color: #cbd5e1;
    color: #475569;
  }
  .krea-studio-root.light-theme .civitai-pick-btn {
    background: #f5f3ff;
    border-color: rgba(124, 58, 237, 0.45);
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .civitai-pick-btn:hover {
    background: #7c3aed;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .civitai-pick-btn.added {
    background: #ecfdf5;
    border-color: #34d399;
    color: #065f46;
  }

  .studio-mode-toggle-btn {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    height: 32px;
    padding: 0 11px;
    border-radius: 999px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    border: 1px solid rgba(255, 255, 255, 0.16);
    background: rgba(255, 255, 255, 0.06);
    color: #e2e8f0;
    transition: all 0.16s ease;
    white-space: nowrap;
  }
  .studio-mode-toggle-btn:hover {
    background: rgba(255, 255, 255, 0.12);
  }
  .studio-mode-toggle-btn.is-fun {
    background: linear-gradient(135deg, rgba(236, 72, 153, 0.24), rgba(139, 92, 246, 0.28));
    border-color: rgba(236, 72, 153, 0.55);
    color: #fbcfe8;
  }
  .krea-studio-root.light-theme .studio-mode-toggle-btn {
    background: rgba(15, 23, 42, 0.05);
    border-color: rgba(15, 23, 42, 0.15);
    color: #1e293b;
  }
  .krea-studio-root.light-theme .studio-mode-toggle-btn:hover {
    background: rgba(15, 23, 42, 0.1);
  }
  .krea-studio-root.light-theme .studio-mode-toggle-btn.is-fun {
    background: linear-gradient(135deg, rgba(236, 72, 153, 0.16), rgba(139, 92, 246, 0.18));
    border-color: rgba(219, 39, 119, 0.45);
    color: #9d174d;
  }

  .gallery-card-thumb-wrap.is-sensitive-thumb-wrap {
    overflow: hidden;
    cursor: default;
  }
  .gallery-thumb.sensitive-blur,
  .krea-album-cover img.sensitive-blur,
  .krea-persona-ring img.sensitive-blur {
    filter: blur(26px) saturate(0.72);
    transform: scale(1.12);
    pointer-events: none;
    user-select: none;
  }
  .sensitive-gallery-badge {
    position: absolute;
    top: 10px;
    left: 10px;
    z-index: 4;
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.02em;
    background: rgba(15, 23, 42, 0.82);
    color: #f8fafc;
    border: 1px solid rgba(255, 255, 255, 0.2);
    backdrop-filter: blur(8px);
    pointer-events: none;
  }
  .krea-studio-root.light-theme .sensitive-gallery-badge {
    background: rgba(255, 255, 255, 0.92);
    color: #1e293b;
    border-color: rgba(15, 23, 42, 0.18);
  }

  /* Creations Timeline, Auto-Albums & Date Scrubber */
  .krea-gallery-subbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    margin-bottom: 14px;
    flex-wrap: wrap;
  }
  .krea-subbar-left {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }
  .krea-mode-seg {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    padding: 3px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.1);
  }
  .krea-studio-root.light-theme .krea-mode-seg {
    background: rgba(15, 23, 42, 0.04);
    border-color: rgba(15, 23, 42, 0.1);
  }
  .krea-seg-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 4px 12px;
    border-radius: 999px;
    border: none;
    background: transparent;
    color: inherit;
    opacity: 0.72;
    font-size: 0.8rem;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
  }
  .krea-seg-btn.active {
    opacity: 1;
    background: #8b5cf6;
    color: #ffffff;
  }
  .krea-seg-count {
    font-size: 0.7rem;
    padding: 1px 6px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.2);
  }
  .story-folders-inline,
  .krea-album-crumb {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .krea-crumb-title {
    font-size: 0.86rem;
    font-weight: 700;
  }
  .krea-scrubber-btn {
    width: 32px;
    height: 32px;
    border-radius: 8px;
    border: 1px solid rgba(255, 255, 255, 0.14);
    background: rgba(255, 255, 255, 0.05);
    color: inherit;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
  }
  .krea-scrubber-btn.active {
    color: #ec4899;
    border-color: rgba(236, 72, 153, 0.45);
    background: rgba(236, 72, 153, 0.12);
  }
  .krea-timeline-stream {
    display: grid;
    grid-template-columns: repeat(var(--krea-cols, 5), minmax(0, 1fr));
    column-gap: 16px;
    row-gap: 22px;
    width: 100%;
    align-items: start;
  }
  @media (max-width: 768px) {
    .gallery-section.has-desktop-scrubber {
      padding-right: 0;
    }
    .krea-timeline-stream {
      display: flex;
      flex-direction: column;
      gap: 20px;
    }
  }
  .krea-day-group {
    display: flex;
    flex-direction: column;
    gap: 10px;
    min-width: 0;
  }
  .krea-day-sticky-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 6px 4px;
    min-width: 0;
  }
  .krea-day-sticky-head.is-sticky-head {
    position: sticky;
    top: -20px;
    z-index: 8;
    backdrop-filter: blur(8px);
    background: rgba(15, 10, 18, 0.84);
  }
  .krea-studio-root.light-theme .krea-day-sticky-head.is-sticky-head {
    background: rgba(248, 250, 252, 0.88);
  }
  .krea-day-label {
    font-size: 0.92rem;
    font-weight: 700;
    text-transform: capitalize;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    min-width: 0;
  }
  .krea-day-count {
    font-size: 0.76rem;
    opacity: 0.65;
    flex-shrink: 0;
  }
  .krea-albums-showcase {
    display: flex;
    flex-direction: column;
    gap: 26px;
    padding-bottom: 28px;
  }
  .krea-album-block {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .krea-album-head {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .krea-album-head h4 {
    margin: 0;
    font-size: 1rem;
    font-weight: 700;
  }
  .krea-album-badge {
    font-size: 0.74rem;
    padding: 2px 8px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.08);
    opacity: 0.8;
  }
  .krea-personas-shelf {
    display: flex;
    gap: 14px;
    overflow-x: auto;
    padding-bottom: 6px;
  }
  .krea-persona-album-tile {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 5px;
    min-width: 90px;
    background: transparent;
    border: none;
    color: inherit;
    cursor: pointer;
    padding: 6px 4px;
    border-radius: 12px;
  }
  .krea-persona-album-tile:hover {
    background: rgba(255, 255, 255, 0.06);
  }
  .krea-persona-ring {
    width: 74px;
    height: 74px;
    border-radius: 50%;
    overflow: hidden;
    border: 2px solid rgba(139, 92, 246, 0.45);
    display: flex;
    align-items: center;
    justify-content: center;
    background: rgba(255, 255, 255, 0.05);
    font-weight: 700;
    font-size: 1.3rem;
  }
  .krea-persona-ring img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .krea-pa-name {
    font-size: 0.82rem;
    font-weight: 600;
    max-width: 92px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .krea-pa-count {
    font-size: 0.72rem;
    opacity: 0.65;
  }
  .krea-albums-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
    gap: 14px;
  }
  .krea-albums-grid.compact {
    grid-template-columns: repeat(auto-fill, minmax(165px, 1fr));
  }
  .krea-album-card {
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 14px;
    overflow: hidden;
    padding: 0;
    background: rgba(255, 255, 255, 0.04);
    cursor: pointer;
    text-align: left;
    color: inherit;
    transition: transform 0.15s ease, border-color 0.15s ease;
  }
  .krea-studio-root.light-theme .krea-album-card {
    border-color: rgba(15, 23, 42, 0.12);
    background: #ffffff;
  }
  .krea-album-card:hover {
    transform: translateY(-2px);
    border-color: #8b5cf6;
  }
  .krea-album-cover {
    position: relative;
    height: 146px;
    overflow: hidden;
    background: rgba(255, 255, 255, 0.04);
  }
  .krea-album-card.compact .krea-album-cover {
    height: 116px;
  }
  .krea-album-cover img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .krea-album-fallback {
    width: 100%;
    height: 100%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 1.6rem;
    opacity: 0.65;
    box-sizing: border-box;
  }
  .krea-album-fallback.folder-fallback {
    opacity: 1;
    padding-bottom: 14px;
    color: var(--accent, var(--wx-color-primary, #929CD4));
  }
  .krea-album-grad {
    position: absolute;
    inset: auto 0 0 0;
    padding: 22px 12px 10px;
    background: linear-gradient(to top, rgba(0, 0, 0, 0.8), transparent);
    color: #ffffff;
  }
  .krea-album-title {
    font-size: 0.86rem;
    font-weight: 700;
  }
  .krea-album-count {
    position: absolute;
    top: 8px;
    right: 8px;
    padding: 2px 8px;
    border-radius: 999px;
    background: rgba(0, 0, 0, 0.58);
    color: #ffffff;
    font-size: 0.72rem;
    font-weight: 600;
  }
  .krea-scrubber-backdrop {
    position: absolute;
    inset: 0;
    z-index: 24;
    background: rgba(0, 0, 0, 0.18);
  }
  .krea-date-scrubber {
    position: absolute;
    right: 12px;
    top: calc((100% - var(--composer-h, 180px)) / 2);
    transform: translateY(-50%);
    z-index: 25;
    display: flex;
    flex-direction: column;
    align-items: flex-end;
    gap: 4px;
    padding: 8px 5px;
    border-radius: 12px;
    background: rgba(22, 25, 35, 0.86);
    border: 1px solid rgba(255, 255, 255, 0.12);
    backdrop-filter: blur(8px);
    max-height: calc(100% - var(--composer-h, 180px) - 24px);
    overflow-y: auto;
  }
  .krea-studio-root.light-theme .krea-date-scrubber {
    background: rgba(255, 255, 255, 0.92);
    border-color: rgba(15, 23, 42, 0.12);
  }
  .krea-date-scrubber.mobile-open {
    padding: 10px 8px;
    gap: 6px;
    box-shadow: 0 12px 28px rgba(0, 0, 0, 0.4);
  }
  .krea-scrubber-tick {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    background: transparent;
    border: none;
    color: inherit;
    opacity: 0.7;
    font-size: 0.68rem;
    padding: 2px 5px;
    border-radius: 6px;
    cursor: pointer;
    white-space: nowrap;
  }
  .krea-date-scrubber.mobile-open .krea-scrubber-tick {
    font-size: 0.78rem;
    padding: 5px 8px;
  }
  .krea-scrubber-tick:hover,
  .krea-scrubber-tick.active {
    opacity: 1;
    color: #ec4899;
    font-weight: 700;
  }
  .krea-scrubber-dot {
    width: 5px;
    height: 5px;
    border-radius: 50%;
    background: currentColor;
  }
  .krea-subbar-right {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .krea-story-cta {
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.25), rgba(236, 72, 153, 0.22)) !important;
    border-color: rgba(139, 92, 246, 0.5) !important;
  }
  .krea-civitai-cta {
    background: linear-gradient(135deg, rgba(37, 99, 235, 0.24), rgba(124, 58, 237, 0.28)) !important;
    border-color: rgba(96, 165, 250, 0.5) !important;
  }
  .krea-album-card-wrap {
    position: relative;
    display: flex;
    width: 100%;
  }
  .krea-album-card-wrap > .krea-album-card {
    width: 100%;
  }
  .krea-album-fab {
    position: absolute;
    top: 8px;
    left: 8px;
    z-index: 4;
    width: 30px;
    height: 30px;
    border-radius: 50%;
    border: 1px solid rgba(255, 255, 255, 0.28);
    background: rgba(15, 15, 26, 0.82);
    color: #fff;
    font-size: 13.5px;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    opacity: 0;
    transform: scale(0.92);
    transition: opacity 0.15s ease, transform 0.15s ease, background 0.15s ease;
  }
  .krea-album-card-wrap:hover .krea-album-fab,
  .krea-album-fab:focus-visible {
    opacity: 1;
    transform: scale(1);
  }
  .krea-album-fab:hover {
    background: rgba(124, 58, 237, 0.94);
  }
  .krea-album-fab.civitai:hover {
    background: rgba(37, 99, 235, 0.94);
  }
  @media (hover: none) {
    .krea-album-fab {
      opacity: 0.92;
      transform: scale(1);
    }
  }
  .krea-story-files-footer-head {
    display: flex;
    align-items: center;
    padding: 6px 8px 8px;
    font-size: 0.8rem;
    font-weight: 650;
    opacity: 0.72;
    border-top: 1px solid rgba(128, 128, 150, 0.18);
  }
  .gallery-card.is-story-selected {
    outline: 2.5px solid #8b5cf6;
    outline-offset: -2px;
  }
  .krea-card-select-check {
    position: absolute;
    top: 8px;
    left: 8px;
    z-index: 6;
    width: 24px;
    height: 24px;
    border-radius: 50%;
    border: 2px solid rgba(255, 255, 255, 0.85);
    background: rgba(12, 12, 22, 0.58);
    color: #fff;
    font-size: 12px;
    font-weight: 800;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    opacity: 0;
    transition: opacity 0.15s ease, background 0.15s ease;
  }
  .gallery-card-thumb-wrap:hover .krea-card-select-check,
  .krea-card-select-check.visible {
    opacity: 1;
  }
  .krea-card-select-check.checked {
    background: #7c3aed;
    border-color: #c4b5fd;
  }

  /* Quick Scroll Top / Bottom floating pill (tucked cleanly into right scrubber gutter) */
  .studio-scroll-nav {
    position: absolute;
    right: 12px;
    bottom: calc(var(--composer-h, 180px) + 14px);
    z-index: 26;
    display: flex;
    flex-direction: column;
    gap: 2px;
    padding: 3px;
    border-radius: 10px;
    background: rgba(22, 25, 35, 0.86);
    border: 1px solid rgba(255, 255, 255, 0.12);
    backdrop-filter: blur(8px);
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.28);
  }
  .studio-scroll-btn {
    width: 32px;
    height: 32px;
    padding: 0;
    border-radius: 7px;
    border: none !important;
    outline: none;
    box-shadow: none !important;
    background: transparent;
    color: #e2e8f0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background 0.15s ease, color 0.15s ease, transform 0.12s ease;
  }
  .studio-scroll-btn:hover {
    background: color-mix(in srgb, var(--accent, #ec4899) 20%, transparent);
    color: #ffffff;
  }
  .studio-scroll-btn:focus-visible {
    background: color-mix(in srgb, var(--accent, #ec4899) 24%, transparent);
  }
  .studio-scroll-btn:active {
    transform: scale(0.92);
  }
  .krea-studio-root.light-theme .studio-scroll-nav {
    background: rgba(255, 255, 255, 0.92);
    border-color: rgba(15, 23, 42, 0.12);
    box-shadow: 0 4px 14px rgba(15, 23, 42, 0.1);
  }
  .krea-studio-root.light-theme .studio-scroll-btn {
    color: #334155;
  }
  .krea-studio-root.light-theme .studio-scroll-btn:hover {
    background: color-mix(in srgb, var(--accent, #ec4899) 14%, transparent);
    color: #0f172a;
  }
  @media (max-width: 768px) {
    .studio-scroll-nav {
      right: 10px;
      bottom: calc(var(--composer-h, 150px) + 12px);
    }
    .studio-scroll-btn {
      width: 34px;
      height: 34px;
    }
  }
  /* Private LoRA & AI Muse Factory banner on Personas tab */
  .plora-personas-banner {
    display: flex;
    flex-direction: column;
    gap: 12px;
    padding: 14px 16px;
    margin-bottom: 16px;
    border-radius: 16px;
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.16), rgba(236, 72, 153, 0.09));
    border: 1px solid rgba(167, 139, 250, 0.28);
  }
  .krea-studio-root.light-theme .plora-personas-banner {
    background: linear-gradient(135deg, #f5f0ff, #fdf2f8);
    border-color: #d8c8f2;
  }
  .plora-personas-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    flex-wrap: wrap;
  }
  .plora-personas-copy {
    flex: 1;
    min-width: 240px;
  }
  .plora-personas-title-row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    margin-bottom: 4px;
  }
  .plora-personas-title-row h4 {
    margin: 0;
    font-size: 15px;
    font-weight: 700;
  }
  .plora-personas-badge {
    font-size: 10.5px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 999px;
    background: rgba(124, 58, 237, 0.25);
    color: #ddd6fe;
  }
  .krea-studio-root.light-theme .plora-personas-badge {
    background: #ede9fe;
    color: #5b21b6;
  }
  .plora-personas-live-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 3px 9px;
    border-radius: 999px;
    border: 1px solid rgba(16, 185, 129, 0.45);
    background: rgba(16, 185, 129, 0.16);
    color: #6ee7b7;
    font-size: 11.5px;
    font-weight: 700;
    cursor: pointer;
  }
  .krea-studio-root.light-theme .plora-personas-live-pill {
    background: #d1fae5;
    color: #065f46;
  }
  .plora-live-dot {
    width: 7px;
    height: 7px;
    border-radius: 999px;
    background: #10b981;
    box-shadow: 0 0 8px rgba(16, 185, 129, 0.8);
  }
  .plora-personas-copy p {
    margin: 0;
    font-size: 12.5px;
    line-height: 1.4;
    opacity: 0.82;
  }
  .plora-personas-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .plora-pbtn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 8px 13px;
    border-radius: 11px;
    font-size: 12.5px;
    font-weight: 700;
    cursor: pointer;
    border: 1px solid transparent;
    transition: transform 0.12s ease, opacity 0.12s ease, background 0.14s ease;
  }
  .plora-pbtn:hover { transform: translateY(-1px); }
  .plora-pbtn.primary {
    background: linear-gradient(135deg, #7c3aed, #db2777);
    color: #ffffff;
    box-shadow: 0 4px 14px rgba(124, 58, 237, 0.3);
  }
  .plora-pbtn.secondary {
    background: rgba(139, 92, 246, 0.18);
    border-color: rgba(167, 139, 250, 0.38);
    color: #ede9fe;
  }
  .krea-studio-root.light-theme .plora-pbtn.secondary {
    background: #ffffff;
    border-color: #c4b5fd;
    color: #4c1d95;
  }
  .plora-pbtn.ghost {
    background: rgba(255, 255, 255, 0.06);
    border-color: rgba(196, 184, 219, 0.22);
    color: inherit;
  }
  .krea-studio-root.light-theme .plora-pbtn.ghost {
    background: rgba(255, 255, 255, 0.72);
    border-color: #d8cee8;
  }
  .plora-pbtn-count {
    font-size: 11px;
    padding: 1px 6px;
    border-radius: 999px;
    background: rgba(124, 58, 237, 0.35);
    color: #ffffff;
  }
  .plora-personas-strip {
    display: flex;
    gap: 10px;
    flex-wrap: wrap;
    padding-top: 10px;
    border-top: 1px solid rgba(196, 184, 219, 0.16);
  }
  .krea-studio-root.light-theme .plora-personas-strip {
    border-top-color: #e4d9f5;
  }
  .plora-mini-card {
    display: inline-flex;
    align-items: center;
    gap: 9px;
    padding: 6px 10px 6px 6px;
    border-radius: 12px;
    background: rgba(15, 12, 26, 0.45);
    border: 1px solid rgba(196, 184, 219, 0.2);
  }
  .krea-studio-root.light-theme .plora-mini-card {
    background: #ffffff;
    border-color: #dfd5ef;
  }
  .plora-mini-thumb {
    width: 36px;
    height: 36px;
    border-radius: 9px;
    overflow: hidden;
    background: rgba(139, 92, 246, 0.2);
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .plora-mini-thumb img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .plora-mini-meta {
    display: flex;
    flex-direction: column;
    gap: 2px;
    font-size: 12px;
  }
  .plora-mini-meta code {
    font-size: 10.5px;
    opacity: 0.72;
  }
  .plora-mini-use {
    padding: 5px 10px;
    border-radius: 8px;
    border: none;
    background: rgba(124, 58, 237, 0.28);
    color: #ede9fe;
    font-size: 11.5px;
    font-weight: 700;
    cursor: pointer;
  }
  .plora-mini-use:hover {
    background: #7c3aed;
    color: #ffffff;
  }
  .krea-studio-root.light-theme .plora-mini-use {
    background: #ede9fe;
    color: #5b21b6;
  }
  .krea-studio-root.light-theme .plora-mini-use:hover {
    background: #7c3aed;
    color: #ffffff;
  }
</style>
