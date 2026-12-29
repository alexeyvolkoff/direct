<script>
  import { createEventDispatcher, onMount, onDestroy } from "svelte";
  import { fade, fly } from "svelte/transition";
  import { _, locale, setLocale, SUPPORTED_LANGUAGES } from "../lib/i18n/index.js";
  import { aiNodeStore, aiOnmychatHeaders } from "../lib/ai-node.js";
  import { getAcquisitionHeaderValue } from "../lib/acquisition.js";
  import { HttpDrive } from "../lib/http-drive.js";
  import { resolvePublicNodeLinkId } from "../lib/webrtc-drive.js";
  import { pushSubViewHistory, dismissSubViewHistory } from "../lib/media-albums.js";
  import {
    sharePhoto,
    savePhoto,
    detectInAppBrowser,
    buildOpenInDirectAppUrl,
    buildOpenInExternalBrowserUrl,
  } from "../lib/social-share.js";
  import { isNativeMobile } from "../lib/platform.js";
  import PersonalLoraModal from "./PersonalLoraModal.svelte";

  const isNativeMobileApp = isNativeMobile();
  let personalLoraEnabled = false;
  let personalLoraPrice = 19;
  let personalLoraConfigured = false;
  let showPersonalLoraModal = false;

  export let httpDrive = null;
  export let omdKey = "";
  export let isDarkTheme = true;
  export let showStudioSwitch = true;
  export let canClose = false;
  export let initialPresetId = "";

  const dispatch = createEventDispatcher();
  let subViewToken = "";
  let isSharing = false;
  let inAppInfo = detectInAppBrowser();
  let showInAppShareTip = false;

  const FALLBACK_PRESETS = [
    {
      id: "mystery_companion",
      kind: "mystery",
      category: "surprise",
      emoji: "?",
      badge: "Surprise",
      preview_url: "/img/booth/mystery_companion.webp",
      gradient: "linear-gradient(135deg, #311068 0%, #7c3aed 48%, #ec4899 100%)",
      accent: "#e879f9",
      title: "Mystery Companion",
      subtitle: "Wild animal, alien, Yeti, Santa or fantasy hero — who will you get?",
    },
    {
      id: "white_wolf",
      category: "wild",
      emoji: "🐺",
      badge: "Trending",
      preview_url: "/img/booth/white_wolf.webp",
      gradient: "linear-gradient(135deg, #1e3a5f 0%, #4b79a1 50%, #c9d6df 100%)",
      accent: "#60a5fa",
      title: "Snowy White Wolf",
      subtitle: "Arctic pine forest at golden winter dusk",
    },
    {
      id: "black_panther",
      category: "wild",
      emoji: "🐆",
      badge: "Viral",
      preview_url: "/img/booth/black_panther.webp",
      gradient: "linear-gradient(135deg, #0f2027 0%, #203a43 55%, #2c5364 100%)",
      accent: "#34d399",
      title: "Black Panther",
      subtitle: "Misty emerald jungle twilight portrait",
    },
    {
      id: "paris_twilight",
      category: "travel",
      emoji: "🗼",
      badge: "Classic",
      preview_url: "/img/booth/paris_twilight.webp",
      gradient: "linear-gradient(135deg, #2b1d4a 0%, #7b4397 50%, #dc9c6b 100%)",
      accent: "#f59e0b",
      title: "Parisian Twilight",
      subtitle: "Eiffel Tower lights from a chic balcony",
    },
    {
      id: "alpine_chalet",
      category: "winter",
      emoji: "🏔️",
      badge: "Cozy",
      preview_url: "/img/booth/alpine_chalet.webp",
      gradient: "linear-gradient(135deg, #3c2a21 0%, #8b5a2b 50%, #d4a373 100%)",
      accent: "#fb923c",
      title: "Alpine Winter Chalet",
      subtitle: "Snowy peaks & warm chalet glow",
    },
    {
      id: "monaco_supercar",
      category: "luxury",
      emoji: "🏎️",
      badge: "Luxury",
      preview_url: "/img/booth/monaco_supercar.webp",
      gradient: "linear-gradient(135deg, #18181b 0%, #3f3f46 50%, #b45309 100%)",
      accent: "#fbbf24",
      title: "Monaco Night Supercar",
      subtitle: "Monte Carlo lights & matte hypercar",
    },
    {
      id: "aurora_iceland",
      category: "travel",
      emoji: "🌌",
      badge: "Epic",
      preview_url: "/img/booth/aurora_iceland.webp",
      gradient: "linear-gradient(135deg, #09203f 0%, #1d5b79 50%, #2af598 100%)",
      accent: "#2dd4bf",
      title: "Iceland Northern Lights",
      subtitle: "Emerald aurora over crystal ice beach",
    },
    {
      id: "tokyo_neon",
      category: "urban",
      emoji: "🌧️",
      badge: "Neon",
      preview_url: "/img/booth/tokyo_neon.webp",
      gradient: "linear-gradient(135deg, #1a103c 0%, #6d28d9 50%, #ec4899 100%)",
      accent: "#f472b6",
      title: "Tokyo Neon Rain",
      subtitle: "Clear umbrella & glowing Shinjuku reflections",
    },
    {
      id: "magazine_cover",
      category: "studio",
      emoji: "📸",
      badge: "Studio",
      preview_url: "/img/booth/magazine_cover.webp",
      gradient: "linear-gradient(135deg, #1f1c2c 0%, #4a4560 55%, #928dab 100%)",
      accent: "#a78bfa",
      title: "Editorial Studio Portrait",
      subtitle: "Timeless high-fashion studio lighting",
    },
    {
      id: "custom_idea",
      kind: "custom",
      category: "custom",
      emoji: "✨",
      badge: "Custom",
      preview_url: "/img/booth/custom_idea.webp",
      gradient: "linear-gradient(135deg, #0f172a 0%, #3730a3 50%, #0ea5e9 100%)",
      accent: "#38bdf8",
      title: "Your Idea",
      subtitle: "Describe any scene you imagine — we polish & render it in studio quality",
    },
  ];

  let presets = FALLBACK_PRESETS;
  let activeCategory = "all";
  let selectedPresetId = initialPresetId || "mystery_companion";
  let _lastAppliedInitialPreset = initialPresetId;

  $: if (initialPresetId && initialPresetId !== _lastAppliedInitialPreset) {
    _lastAppliedInitialPreset = initialPresetId;
    if (presets.some((p) => p.id === initialPresetId)) {
      selectedPresetId = initialPresetId;
      activeCategory = "all";
    }
  }
  let customPrompt = "";
  let lastCompanionId = "";
  let resultCompanion = null;
  let selfieDataUrl = "";
  let selfieFileName = "";
  let isDragOver = false;

  let isGenerating = false;
  let progressStage = "";
  let progressPercent = 0;
  let resultImageUrl = "";
  let resultTitle = "";
  let resultSeconds = 0;
  let showOriginalCompare = false;

  let quota = { unlimited: false, remaining: 3, limit: 3, used: 0 };
  let errorBanner = "";
  let toastMessage = "";
  let toastTimer = null;
  let langMenuOpen = false;
  let langDropdownEl;

  $: activeLangObj = SUPPORTED_LANGUAGES.find((l) => l.code === $locale) || SUPPORTED_LANGUAGES[0];

  function selectLanguage(code) {
    setLocale(code);
    langMenuOpen = false;
  }

  function handleWindowClick(e) {
    if (langMenuOpen && langDropdownEl && !langDropdownEl.contains(e.target)) {
      langMenuOpen = false;
    }
  }

  function handleWindowKeydown(e) {
    if (e.key === "Escape") {
      if (showCameraModal) {
        closeCameraModal();
        return;
      }
      if (langMenuOpen) {
        langMenuOpen = false;
      }
    }
  }

  let cameraInputEl;
  let galleryInputEl;

  // In-app Live Selfie Camera modal (fixes Mobile Firefox & desktop browsers where
  // <input type="file" capture="user"> is ignored or falls back to gallery-only)
  let showCameraModal = false;
  let cameraVideoEl;
  let cameraStream = null;
  let cameraFacingMode = "user";
  let cameraLoading = false;
  let cameraError = "";
  let cameraPermissionDenied = false;

  function stopCameraStream() {
    if (cameraStream) {
      try {
        cameraStream.getTracks().forEach((t) => t.stop());
      } catch (_) {}
      cameraStream = null;
    }
    if (cameraVideoEl) {
      try {
        cameraVideoEl.srcObject = null;
      } catch (_) {}
    }
  }

  function closeCameraModal() {
    stopCameraStream();
    showCameraModal = false;
    cameraLoading = false;
    cameraError = "";
    cameraPermissionDenied = false;
  }

  async function startCameraStream(facing = cameraFacingMode) {
    stopCameraStream();
    cameraLoading = true;
    cameraError = "";
    cameraPermissionDenied = false;
    try {
      const md = typeof navigator !== "undefined" ? navigator.mediaDevices : null;
      if (!md || typeof md.getUserMedia !== "function") {
        throw new Error("UNSUPPORTED");
      }
      let stream = null;
      try {
        stream = await md.getUserMedia({
          video: {
            facingMode: { ideal: facing },
            width: { ideal: 1280 },
            height: { ideal: 1280 },
          },
          audio: false,
        });
      } catch (firstErr) {
        // Retry with minimal constraint if facingMode/resolution is rejected by driver
        const ename = String(firstErr?.name || "");
        if (ename === "NotAllowedError" || ename === "PermissionDeniedError" || ename === "SecurityError") {
          throw firstErr;
        }
        stream = await md.getUserMedia({ video: true, audio: false });
      }
      if (!showCameraModal) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      cameraStream = stream;
      // Wait a tick for <video> to bind
      await new Promise((r) => setTimeout(r, 30));
      if (cameraVideoEl) {
        cameraVideoEl.srcObject = stream;
        try {
          await cameraVideoEl.play();
        } catch (_) {}
      }
    } catch (err) {
      const ename = String(err?.name || "");
      if (ename === "NotAllowedError" || ename === "PermissionDeniedError" || ename === "SecurityError") {
        cameraPermissionDenied = true;
        cameraError = $_(
          "booth_camera_perm_denied",
          {},
          "Camera permission is blocked in your browser. Allow camera access in site settings (e.g. Firefox → Site Settings → Camera) or use System Camera / Gallery below."
        );
      } else {
        cameraError = $_(
          "booth_camera_unavailable",
          {},
          "Couldn't start the live camera directly. You can use the system camera or pick a photo from your gallery below."
        );
      }
    } finally {
      cameraLoading = false;
    }
  }

  async function openSelfieCamera() {
    const hasGetUserMedia =
      typeof navigator !== "undefined" &&
      Boolean(navigator.mediaDevices && typeof navigator.mediaDevices.getUserMedia === "function") &&
      (typeof window === "undefined" || window.isSecureContext !== false);

    if (!hasGetUserMedia) {
      cameraInputEl?.click();
      return;
    }
    cameraFacingMode = "user";
    showCameraModal = true;
    await startCameraStream("user");
  }

  async function toggleCameraFacing() {
    const next = cameraFacingMode === "user" ? "environment" : "user";
    cameraFacingMode = next;
    await startCameraStream(next);
  }

  function captureSelfieFromVideo() {
    if (!cameraVideoEl || !cameraVideoEl.videoWidth || !cameraVideoEl.videoHeight) return;
    const maxDim = 1024;
    let w = cameraVideoEl.videoWidth;
    let h = cameraVideoEl.videoHeight;
    if (Math.max(w, h) > maxDim) {
      const scale = maxDim / Math.max(w, h);
      w = Math.max(64, Math.round(w * scale));
      h = Math.max(64, Math.round(h * scale));
    }
    const canvas = document.createElement("canvas");
    canvas.width = w;
    canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (cameraFacingMode === "user") {
      ctx.translate(w, 0);
      ctx.scale(-1, 1);
    }
    ctx.drawImage(cameraVideoEl, 0, 0, w, h);
    selfieDataUrl = canvas.toDataURL("image/jpeg", 0.92);
    selfieFileName = "selfie-camera.jpg";
    resultImageUrl = "";
    errorBanner = "";
    closeCameraModal();
  }

  function fallbackToSystemCamera() {
    closeCameraModal();
    cameraInputEl?.click();
  }

  function fallbackToGallery() {
    closeCameraModal();
    galleryInputEl?.click();
  }

  $: categories = ["all", ...Array.from(new Set(presets.map((p) => p.category).filter(Boolean)))];
  $: filteredPresets = activeCategory === "all"
    ? presets
    : presets.filter((p) => p.category === activeCategory);
  $: selectedPreset = presets.find((p) => p.id === selectedPresetId) || presets[0];
  $: isMysterySelected = selectedPreset?.kind === "mystery" || selectedPreset?.id === "mystery_companion";
  $: isCustomSelected = selectedPreset?.kind === "custom" || selectedPreset?.id === "custom_idea";
  $: canGenerate = Boolean(
    selfieDataUrl &&
    selectedPreset &&
    (!isCustomSelected || customPrompt.trim().length >= 3) &&
    !isGenerating &&
    (quota.unlimited || quota.remaining > 0)
  );

  function showToast(msg) {
    toastMessage = msg;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastMessage = "";
    }, 3200);
  }

  let _fallbackDrive = null;
  let _lastLoadedDrive = null;

  $: if (httpDrive && httpDrive !== _lastLoadedDrive) {
    _lastLoadedDrive = httpDrive;
    loadPresetsFromBackend();
  }

  async function resolveApiFetch() {
    if (httpDrive && typeof httpDrive.fetch === "function") {
      return (p, opts) => httpDrive.fetch(p, opts);
    }
    if (typeof window !== "undefined" && typeof window.__omdGetHttpDrive === "function") {
      const drv = window.__omdGetHttpDrive();
      if (drv && typeof drv.fetch === "function") {
        return (p, opts) => drv.fetch(p, opts);
      }
    }
    if (_fallbackDrive && typeof _fallbackDrive.fetch === "function") {
      return (p, opts) => _fallbackDrive.fetch(p, opts);
    }
    try {
      const pubId = await resolvePublicNodeLinkId();
      if (pubId) {
        _fallbackDrive = new HttpDrive({
          targetLinkId: pubId,
          port: 4000,
          isPrivateMode: false,
          authToken: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
        });
        return (p, opts) => _fallbackDrive.fetch(p, opts);
      }
    } catch (_) {}
    return (p, opts) => fetch(p, opts);
  }

  function buildHeaders() {
    const h = {
      "Content-Type": "application/json",
      "X-Client": "direct-booth",
    };
    const tok = omdKey || (typeof window !== "undefined" && (window.__omdKey || window.identity?.token)) || "";
    if (tok) {
      h["Token"] = tok;
      h["X-OMD-Token"] = tok;
    }
    const did = (httpDrive && httpDrive.didPub) || (typeof window !== "undefined" && (window.identity?.mainPub || window.identity?.pair?.pub)) || "";
    if (did) h["X-OMD-Caller-DID"] = did;
    const acq = getAcquisitionHeaderValue();
    if (acq) h["X-OMD-Acquisition"] = acq;
    Object.assign(h, aiOnmychatHeaders($aiNodeStore));
    return h;
  }

  async function loadPresetsFromBackend() {
    try {
      const fetchFn = await resolveApiFetch();
      const resp = await fetchFn("/booth/presets", {
        method: "GET",
        headers: buildHeaders(),
      });
      if (!resp.ok) return;
      const data = await resp.json();
      if (Array.isArray(data.presets) && data.presets.length > 0) {
        presets = data.presets;
        if (!presets.some((p) => p.id === selectedPresetId)) {
          selectedPresetId = presets[0].id;
        }
      }
      if (data.quota && typeof data.quota === "object") {
        quota = { ...quota, ...data.quota };
      }
    } catch (_) {
      // Fallback presets stay active cleanly
    }
  }

  async function checkPersonalLoraSupport() {
    if (isNativeMobileApp) return;
    try {
      const fetchFn = await resolveBoothFetch();
      const res = await fetchFn("/personal-lora/status", {
        method: "GET",
        headers: buildBoothHeaders(false),
      });
      if (res && res.ok) {
        const d = await res.json();
        personalLoraEnabled = Boolean(d && d.enabled);
        personalLoraConfigured = Boolean(d && d.configured);
        if (d && d.price_usd) personalLoraPrice = Number(d.price_usd);
      }
    } catch (_) {}
  }

  onMount(() => {
    loadPresetsFromBackend();
    checkPersonalLoraSupport();
    if (canClose) {
      subViewToken = pushSubViewHistory("photobooth", () => {
        subViewToken = "";
        dispatch("close");
      });
    }
  });

  onDestroy(() => {
    stopCameraStream();
    if (subViewToken) {
      dismissSubViewHistory(subViewToken, { popHistory: false });
      subViewToken = "";
    }
  });

  function closeBooth() {
    if (subViewToken) {
      const tok = subViewToken;
      subViewToken = "";
      dismissSubViewHistory(tok, { popHistory: true });
    }
    dispatch("close");
  }

  async function compressSelfieFile(file) {
    if (!file) return;
    if (!file.type || !file.type.startsWith("image/")) {
      errorBanner = $_("booth_error_invalid_image", {}, "Please choose an image file (JPG, PNG, or WebP).");
      return;
    }
    errorBanner = "";
    try {
      const bitmapUrl = URL.createObjectURL(file);
      const img = await new Promise((resolve, reject) => {
        const el = new Image();
        el.onload = () => resolve(el);
        el.onerror = () => reject(new Error("Could not decode image"));
        el.src = bitmapUrl;
      });
      URL.revokeObjectURL(bitmapUrl);

      const maxDim = 1024;
      let w = img.naturalWidth || img.width;
      let h = img.naturalHeight || img.height;
      if (Math.max(w, h) > maxDim) {
        const scale = maxDim / Math.max(w, h);
        w = Math.max(64, Math.round(w * scale));
        h = Math.max(64, Math.round(h * scale));
      }
      const canvas = document.createElement("canvas");
      canvas.width = w;
      canvas.height = h;
      const ctx = canvas.getContext("2d");
      ctx.drawImage(img, 0, 0, w, h);
      selfieDataUrl = canvas.toDataURL("image/jpeg", 0.92);
      selfieFileName = file.name || "selfie.jpg";
      resultImageUrl = "";
    } catch (err) {
      errorBanner = err?.message || $_("booth_error_invalid_image", {}, "Could not read photo.");
    }
  }

  function handleFileInput(e) {
    const file = e?.target?.files?.[0];
    if (file) compressSelfieFile(file);
    if (e?.target) e.target.value = "";
  }

  function handleDrop(e) {
    e.preventDefault();
    isDragOver = false;
    const file = e?.dataTransfer?.files?.[0];
    if (file) compressSelfieFile(file);
  }

  function stageLabel(stage) {
    if (stage === "preparing" || stage === "warming") {
      return $_("booth_stage_preparing", {}, "Preparing your portrait securely...");
    }
    if (stage === "finishing" || stage === "saving") {
      return $_("booth_stage_finishing", {}, "Polishing lighting & details...");
    }
    return $_("booth_stage_generating", {}, "Rendering your scene (~35s)...");
  }

  async function generatePhoto() {
    if (!canGenerate) return;
    isGenerating = true;
    errorBanner = "";
    resultImageUrl = "";
    resultCompanion = null;
    showOriginalCompare = false;
    progressStage = "preparing";
    progressPercent = 12;
    if (typeof document !== "undefined") {
      setTimeout(() => {
        document.querySelector(".booth-cta-bar")?.scrollIntoView({ behavior: "smooth", block: "center" });
      }, 40);
    }

    const fakeTick = setInterval(() => {
      if (progressPercent < 88) {
        progressPercent = Math.min(88, progressPercent + 3);
      }
    }, 1400);

    try {
      const fetchFn = await resolveApiFetch();
      const resp = await fetchFn("/booth/generate", {
        method: "POST",
        headers: buildHeaders(),
        body: JSON.stringify({
          preset_id: selectedPreset.id,
          selfie_data: selfieDataUrl,
          custom_prompt: isCustomSelected ? customPrompt.trim() : undefined,
          last_companion_id: isMysterySelected && lastCompanionId ? lastCompanionId : undefined,
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          watermark: true,
          stream: true,
        }),
      });

      if (!resp.ok) {
        let detail = `HTTP ${resp.status}`;
        try {
          const errJson = await resp.json();
          if (errJson?.detail) detail = String(errJson.detail);
        } catch (_) {}
        throw new Error(detail);
      }

      const contentType = resp.headers.get("content-type") || "";
      if (contentType.includes("application/x-ndjson") && resp.body) {
        const reader = resp.body.getReader();
        const dec = new TextDecoder();
        let buf = "";
        let finalData = null;

        while (true) {
          const { value, done } = await reader.read();
          if (done) break;
          buf += dec.decode(value, { stream: true });
          let nl;
          while ((nl = buf.indexOf("\n")) !== -1) {
            const line = buf.slice(0, nl).trim();
            buf = buf.slice(nl + 1);
            if (!line) continue;
            let ev;
            try { ev = JSON.parse(line); } catch { continue; }
            if (ev.type === "progress") {
              progressStage = ev.stage || "generating";
              if (progressStage === "generating") progressPercent = Math.max(progressPercent, 35);
              if (progressStage === "finishing") progressPercent = Math.max(progressPercent, 90);
              if (typeof ev.step === "number" && typeof ev.total_steps === "number" && ev.total_steps > 0) {
                progressPercent = Math.max(progressPercent, Math.round(25 + (ev.step / ev.total_steps) * 65));
              }
            } else if (ev.type === "result" && ev.data) {
              finalData = ev.data;
            } else if (ev.type === "error") {
              throw new Error(ev.detail || "Generation failed");
            }
          }
        }
        if (!finalData?.image_data_url) {
          throw new Error($_("booth_error_empty", {}, "No image returned. Please try again."));
        }
        resultImageUrl = finalData.image_data_url;
        resultTitle = finalData.title || selectedPreset.title;
        resultSeconds = finalData.total_time || 0;
        if (finalData.companion) {
          resultCompanion = finalData.companion;
          lastCompanionId = finalData.companion.id || "";
        }
        if (finalData.quota) quota = { ...quota, ...finalData.quota };
        progressPercent = 100;
      } else {
        const data = await resp.json();
        if (!data?.image_data_url) {
          throw new Error(data?.detail || $_("booth_error_empty", {}, "No image returned."));
        }
        resultImageUrl = data.image_data_url;
        resultTitle = data.title || selectedPreset.title;
        resultSeconds = data.total_time || 0;
        if (data.companion) {
          resultCompanion = data.companion;
          lastCompanionId = data.companion.id || "";
        }
        if (data.quota) quota = { ...quota, ...data.quota };
        progressPercent = 100;
      }
    } catch (err) {
      errorBanner = err?.message || $_("booth_error_generic", {}, "Could not generate photo. Please try again.");
    } finally {
      clearInterval(fakeTick);
      isGenerating = false;
    }
  }

  function buildShareCaption() {
    const base = $_("booth_share_text", {}, "Made in seconds with Direct Photobooth (imagine.direct)");
    const titlePart = resultCompanion
      ? `${resultCompanion.emoji || ""} ${resultCompanion.name}`.trim()
      : (resultTitle || "");
    return titlePart ? `${titlePart} — ${base} #ImagineDirect` : `${base} #ImagineDirect`;
  }

  function getResultFilename() {
    return `direct-booth-${selectedPreset?.id || "photo"}.png`;
  }

  async function downloadResult() {
    if (!resultImageUrl || isSharing) return;
    isSharing = true;
    try {
      const res = await savePhoto({
        imageUrl: resultImageUrl,
        filename: getResultFilename(),
      });
      if (res?.status === "saved-gallery") {
        showToast($_("booth_saved_gallery_toast", {}, "Saved to Photos!"));
      } else if (res?.status === "inapp-hint") {
        showInAppShareTip = true;
        showToast($_("booth_inapp_longpress_toast", {}, "Press & hold the photo above to save it, or open in Disk Direct app."));
      } else {
        showToast($_("booth_saved_toast", {}, "Photo downloaded!"));
      }
    } catch (err) {
      errorBanner = err?.message || $_("booth_save_failed", {}, "Could not save photo. Please try again.");
    } finally {
      isSharing = false;
    }
  }

  async function shareResult() {
    if (!resultImageUrl || isSharing) return;
    isSharing = true;
    try {
      const res = await sharePhoto({
        imageUrl: resultImageUrl,
        filename: getResultFilename(),
        title: `${resultTitle || "Direct Photobooth"} · imagine.direct`,
        text: buildShareCaption(),
        shareUrl: "https://booth.imagine.direct",
      });
      if (res?.status === "inapp-hint") {
        showInAppShareTip = true;
        showToast($_("booth_inapp_longpress_toast", {}, "Press & hold the photo above to save it, or open in Disk Direct app."));
      } else if (res?.status === "downloaded-fallback") {
        showToast($_("booth_saved_toast", {}, "Photo downloaded!"));
      }
    } catch (err) {
      errorBanner = err?.message || $_("booth_save_failed", {}, "Could not share photo. Please try again.");
    } finally {
      isSharing = false;
    }
  }

  async function shareToSocial(platform) {
    if (!resultImageUrl || isSharing) return;
    isSharing = true;
    try {
      const res = await sharePhoto({
        imageUrl: resultImageUrl,
        filename: getResultFilename(),
        title: `${resultTitle || "Direct Photobooth"} · imagine.direct`,
        text: buildShareCaption(),
        shareUrl: "https://booth.imagine.direct",
        platform,
      });

      if (res?.status === "shared") {
        if (res.captionCopied) {
          showToast($_("booth_share_caption_copied", {}, "Caption copied — paste it into your post!"));
        }
        return;
      }
      if (res?.status === "aborted") return;

      if (res?.status === "inapp-hint") {
        showInAppShareTip = true;
        showToast($_("booth_inapp_longpress_toast", {}, "Press & hold the photo above to save it, or open in Disk Direct app."));
        return;
      }

      if (res?.status === "web-intent") {
        if (platform === "x") {
          showToast(
            res.copied
              ? $_("booth_share_x_copied", {}, "Image copied — press Ctrl+V in your X post!")
              : $_("booth_share_x_saved", {}, "Photo saved — attach it to your X post!")
          );
        } else if (platform === "facebook") {
          showToast(
            res.copied
              ? $_("booth_share_fb_copied", {}, "Image copied — paste or attach it in Facebook!")
              : $_("booth_share_fb_saved", {}, "Photo saved — attach it to your Facebook post!")
          );
        } else if (platform === "instagram") {
          showToast($_("booth_share_ig_ready", {}, "Photo saved & caption copied — upload it to Instagram!"));
        }
      }
    } catch (err) {
      errorBanner = err?.message || $_("booth_save_failed", {}, "Could not share photo. Please try again.");
    } finally {
      isSharing = false;
    }
  }

  function openInNativeApp() {
    const url = buildOpenInDirectAppUrl(selectedPresetId);
    window.location.href = url;
  }

  function openInSystemBrowser() {
    const url = buildOpenInExternalBrowserUrl(selectedPresetId);
    window.location.href = url;
  }

  function openFullStudio() {
    dispatch("open-studio");
  }

  function toggleTheme() {
    dispatch("toggle-theme", { dark: !isDarkTheme });
  }
</script>

<svelte:window on:click={handleWindowClick} on:keydown={handleWindowKeydown} />

<div class="booth-shell {isDarkTheme ? 'dark-theme' : 'light-theme'}">
  <header class="booth-header">
    <div class="booth-header-left">
      {#if canClose}
        <button
          type="button"
          class="booth-back-btn"
          on:click={closeBooth}
          title={$_("booth_back", {}, "Back")}
          aria-label={$_("booth_back", {}, "Back")}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <polyline points="15 18 9 12 15 6"></polyline>
          </svg>
        </button>
      {/if}
      <div class="booth-brand">
        <span class="booth-logo-mark" aria-hidden="true">✨</span>
        <div class="booth-brand-text">
          <h1>{$_("booth_title", {}, "Direct Photobooth")}</h1>
          <span class="booth-brand-sub">imagine.direct</span>
        </div>
      </div>
    </div>

    <div class="booth-header-actions">
      {#if !quota.unlimited}
        <span class="booth-quota-pill" class:exhausted={quota.remaining <= 0}>
          {$_("booth_quota_left", { count: quota.remaining, limit: quota.limit }, `${quota.remaining}/${quota.limit} free today`)}
        </span>
      {/if}
      <div class="booth-lang-wrap" bind:this={langDropdownEl}>
        <button
          type="button"
          class="booth-lang-btn"
          aria-haspopup="listbox"
          aria-expanded={langMenuOpen}
          aria-label={$_("booth_language", {}, "Language")}
          title={$_("booth_language", {}, "Language")}
          on:click|stopPropagation={() => { langMenuOpen = !langMenuOpen; }}
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <circle cx="12" cy="12" r="10"></circle>
            <path d="M2 12h20"></path>
            <path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"></path>
          </svg>
          <span>{activeLangObj.shortCode}</span>
          <span class="booth-lang-caret" aria-hidden="true">▾</span>
        </button>
        {#if langMenuOpen}
          <div class="booth-lang-menu" role="listbox" aria-label={$_("booth_language", {}, "Language")} transition:fade={{ duration: 120 }}>
            {#each SUPPORTED_LANGUAGES as langItem (langItem.code)}
              <button
                type="button"
                role="option"
                aria-selected={$locale === langItem.code}
                class="booth-lang-option"
                class:active={$locale === langItem.code}
                on:click={() => selectLanguage(langItem.code)}
              >
                <span class="booth-lang-code">{langItem.shortCode}</span>
                <span class="booth-lang-name">{langItem.nativeName}</span>
                {#if $locale === langItem.code}
                  <span class="booth-lang-check" aria-hidden="true">✓</span>
                {/if}
              </button>
            {/each}
          </div>
        {/if}
      </div>
      <button
        type="button"
        class="booth-icon-btn"
        on:click={toggleTheme}
        title={isDarkTheme ? $_("light_theme", {}, "Light theme") : $_("dark_theme", {}, "Dark theme")}
        aria-label={isDarkTheme ? $_("light_theme", {}, "Light theme") : $_("dark_theme", {}, "Dark theme")}
      >
        {isDarkTheme ? "☀️" : "🌙"}
      </button>
      {#if !isNativeMobileApp && personalLoraEnabled}
        <button
          type="button"
          class="booth-plora-header-pill"
          on:click={() => { showPersonalLoraModal = true; }}
          title={$_("plora_title", {}, "Personal LoRA Studio")}
        >
          🔒 {$_("plora_short_btn", {}, "My LoRA")}
        </button>
      {/if}
      {#if showStudioSwitch}
        <button type="button" class="booth-studio-pill" class:compact-hide={canClose} on:click={openFullStudio}>
          {$_("booth_open_studio", {}, "Full Studio")} →
        </button>
      {/if}
    </div>
  </header>

  <main class="booth-main">
    {#if inAppInfo.isInApp}
      <div class="booth-inapp-banner" role="region" aria-label={$_("booth_open_in_app", {}, "Open in Disk Direct")}>
        <div class="booth-inapp-copy">
          <strong>{$_("booth_inapp_title", {}, "Opened inside an in-app browser")}</strong>
          <span>{$_("booth_inapp_desc", {}, "Open in Disk Direct app or your browser for 1-tap photo saving & sharing.")}</span>
        </div>
        <div class="booth-inapp-actions">
          <button type="button" class="booth-btn-primary small" on:click={openInNativeApp}>
            {$_("booth_open_in_app", {}, "Open in App")}
          </button>
          {#if inAppInfo.isAndroid}
            <button type="button" class="booth-btn-secondary small" on:click={openInSystemBrowser}>
              {$_("booth_open_in_browser", {}, "Browser")}
            </button>
          {/if}
        </div>
      </div>
    {/if}

    <div class="booth-privacy-bar">
      <span aria-hidden="true">🛡️</span>
      <span>{$_("booth_privacy_note", {}, "Zero storage · Your selfie is deleted immediately after rendering.")}</span>
    </div>

    {#if errorBanner}
      <div class="booth-alert" role="alert" transition:fade={{ duration: 150 }}>
        <span>{errorBanner}</span>
        <button type="button" class="booth-alert-close" on:click={() => { errorBanner = ""; }} aria-label={$_("close", {}, "Close")}>×</button>
      </div>
    {/if}

    {#if resultImageUrl}
      <section class="booth-result-card" in:fly={{ y: 14, duration: 220 }}>
        <div class="booth-result-media">
          <img
            src={showOriginalCompare ? selfieDataUrl : resultImageUrl}
            alt={resultTitle}
            class="booth-result-img"
          />
          <button
            type="button"
            class="booth-compare-pill"
            on:pointerdown={() => { showOriginalCompare = true; }}
            on:pointerup={() => { showOriginalCompare = false; }}
            on:pointerleave={() => { showOriginalCompare = false; }}
          >
            {showOriginalCompare ? $_("booth_original", {}, "Original") : $_("booth_hold_compare", {}, "Hold to compare")}
          </button>
        </div>

        <div class="booth-result-footer">
          {#if resultCompanion}
            <div class="booth-reveal-banner">
              <span>🎉 {$_("booth_reveal_prefix", {}, "Surprise reveal")}: <strong>{resultCompanion.emoji} {resultCompanion.name}</strong></span>
            </div>
          {/if}
          <div class="booth-result-meta">
            <h2>{resultTitle}</h2>
            {#if resultSeconds > 0}
              <span class="booth-meta-time">{resultSeconds}s</span>
            {/if}
          </div>

          <div class="booth-share-strip">
            <span class="booth-share-label">{$_("booth_share_to", {}, "Share to")}:</span>
            <div class="booth-social-row">
              <button
                type="button"
                class="booth-social-btn social-fb"
                on:click={() => shareToSocial("facebook")}
                title="Facebook"
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <path d="M14 13.5h2.5l1-4H14v-2c0-1.03 0-2 2-2h1.5V2.14c-.326-.043-1.557-.14-2.857-.14C11.928 2 10 3.657 10 6.7v2.8H7v4h3V22h4v-8.5z" />
                </svg>
                <span>Facebook</span>
              </button>
              <button
                type="button"
                class="booth-social-btn social-ig"
                on:click={() => shareToSocial("instagram")}
                title="Instagram"
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <rect x="2" y="2" width="20" height="20" rx="5" ry="5"></rect>
                  <path d="M16 11.37A4 4 0 1 1 12.63 8 4 4 0 0 1 16 11.37z"></path>
                  <line x1="17.5" y1="6.5" x2="17.51" y2="6.5"></line>
                </svg>
                <span>Instagram</span>
              </button>
              <button
                type="button"
                class="booth-social-btn social-x"
                on:click={() => shareToSocial("x")}
                title="X"
              >
                <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
                  <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
                </svg>
                <span>X</span>
              </button>
              <button
                type="button"
                class="booth-social-btn social-save"
                on:click={downloadResult}
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                  <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"></path>
                  <polyline points="7 10 12 15 17 10"></polyline>
                  <line x1="12" y1="15" x2="12" y2="3"></line>
                </svg>
                <span>{$_("booth_save", {}, "Save")}</span>
              </button>
            </div>
          </div>

          {#if inAppInfo.isInApp || showInAppShareTip}
            <div class="booth-inapp-tip">
              <span>💡 {$_("booth_inapp_save_tip", {}, "Tip: press & hold the image above to save it to your phone, or open Photobooth in the Disk Direct app for instant sharing.")}</span>
            </div>
          {/if}

          <div class="booth-result-actions">
            <button type="button" class="booth-btn-primary" on:click={shareResult}>
              {$_("booth_share", {}, "Share Photo")}
            </button>
            {#if quota.unlimited || quota.remaining > 0}
              {#if resultCompanion || isMysterySelected}
                <button
                  type="button"
                  class="booth-btn-secondary"
                  on:click={() => { selectedPresetId = "mystery_companion"; generatePhoto(); }}
                >
                  🎲 {$_("booth_roll_again", {}, "Roll Another Surprise")}
                </button>
              {:else}
                <button
                  type="button"
                  class="booth-btn-secondary"
                  on:click={() => generatePhoto()}
                >
                  🔄 {$_("booth_regenerate", {}, "Regenerate")}
                </button>
              {/if}
            {/if}
            <button
              type="button"
              class="booth-btn-ghost"
              on:click={() => { resultImageUrl = ""; resultCompanion = null; }}
            >
              {$_("booth_try_another", {}, "Try Another Scene")}
            </button>
          </div>
        </div>
      </section>
    {:else}
      <!-- Step 1: Selfie Capture -->
      <section class="booth-step-card">
        <div class="booth-step-header">
          <span class="booth-step-num">1</span>
          <div>
            <h2>{$_("booth_step1_title", {}, "Take or upload a selfie")}</h2>
            <p>{$_("booth_step1_sub", {}, "Front-facing photo with clear lighting gives the sharpest likeness.")}</p>
          </div>
        </div>

        <input
          bind:this={cameraInputEl}
          type="file"
          accept="image/*"
          capture="user"
          class="booth-hidden-input"
          on:change={handleFileInput}
        />
        <input
          bind:this={galleryInputEl}
          type="file"
          accept="image/*"
          class="booth-hidden-input"
          on:change={handleFileInput}
        />

        <!-- svelte-ignore a11y_no_static_element_interactions -->
        <div
          class="booth-dropzone"
          class:has-selfie={Boolean(selfieDataUrl)}
          class:drag-over={isDragOver}
          on:dragover|preventDefault={() => { isDragOver = true; }}
          on:dragleave={() => { isDragOver = false; }}
          on:drop={handleDrop}
        >
          {#if selfieDataUrl}
            <div class="booth-selfie-preview-row">
              <img src={selfieDataUrl} alt={$_("booth_your_selfie", {}, "Your selfie")} class="booth-selfie-thumb" />
              <div class="booth-selfie-info">
                <strong>{$_("booth_selfie_ready", {}, "Selfie ready!")}</strong>
                <span>{selfieFileName}</span>
                <div class="booth-selfie-btns">
                  <button type="button" class="booth-btn-secondary small" on:click={openSelfieCamera}>
                    📷 {$_("booth_retake", {}, "Retake")}
                  </button>
                  <button type="button" class="booth-btn-ghost small" on:click={() => galleryInputEl?.click()}>
                    {$_("booth_change_photo", {}, "Change")}
                  </button>
                </div>
              </div>
            </div>
          {:else}
            <div class="booth-upload-empty">
              <div class="booth-upload-actions">
                <button type="button" class="booth-btn-primary" on:click={openSelfieCamera}>
                  📷 {$_("booth_take_selfie", {}, "Take Selfie")}
                </button>
                <button type="button" class="booth-btn-secondary" on:click={() => galleryInputEl?.click()}>
                  🖼️ {$_("booth_upload_photo", {}, "Choose Photo")}
                </button>
              </div>
              <span class="booth-drop-hint">{$_("booth_drop_hint", {}, "or drag & drop a photo here")}</span>
            </div>
          {/if}
        </div>
      </section>

      <!-- Step 2: Scene Presets -->
      <section class="booth-step-card">
        <div class="booth-step-header">
          <span class="booth-step-num">2</span>
          <div>
            <h2>{$_("booth_step2_title", {}, "Choose your scene")}</h2>
            <p>{$_("booth_step2_sub", {}, "Tap any preset — studio-quality photorealism in ~35 seconds.")}</p>
          </div>
        </div>

        <div class="booth-cat-row" role="tablist">
          {#each categories as cat}
            <button
              type="button"
              role="tab"
              aria-selected={activeCategory === cat}
              class="booth-cat-chip"
              class:active={activeCategory === cat}
              on:click={() => { activeCategory = cat; }}
            >
              {cat === "all" ? $_("booth_cat_all", {}, "All") : cat}
            </button>
          {/each}
        </div>

        <div class="booth-scene-grid">
          {#each filteredPresets as preset (preset.id)}
            <button
              type="button"
              class="booth-scene-card"
              class:selected={selectedPresetId === preset.id}
              style="--card-grad: {preset.gradient}; --card-accent: {preset.accent || '#7c83f7'};"
              on:click={() => { selectedPresetId = preset.id; }}
            >
              <div class="booth-scene-art" class:mystery-art={preset.kind === "mystery" || preset.id === "mystery_companion"} class:custom-art={preset.kind === "custom" || preset.id === "custom_idea"}>
                {#if preset.preview_url}
                  <img
                    src={preset.preview_url}
                    alt={preset.title}
                    class="booth-scene-thumb"
                    loading="lazy"
                    on:error={(e) => { e.currentTarget.style.display = "none"; }}
                  />
                {/if}
                {#if preset.kind === "mystery" || preset.id === "mystery_companion"}
                  <span class="booth-mystery-q" aria-hidden="true">?</span>
                {:else}
                  <span class="booth-scene-emoji" aria-hidden="true">{preset.emoji}</span>
                {/if}
                {#if preset.badge}
                  <span class="booth-scene-badge">{preset.badge}</span>
                {/if}
                {#if selectedPresetId === preset.id}
                  <span class="booth-scene-check" aria-hidden="true">✓</span>
                {/if}
              </div>
              <div class="booth-scene-text">
                <strong>
                  {#if preset.id === "mystery_companion"}
                    {$_("booth_mystery_title", {}, preset.title)}
                  {:else if preset.id === "custom_idea"}
                    {$_("booth_custom_title", {}, preset.title)}
                  {:else}
                    {preset.title}
                  {/if}
                </strong>
                <span>
                  {#if preset.id === "mystery_companion"}
                    {$_("booth_mystery_sub", {}, preset.subtitle)}
                  {:else if preset.id === "custom_idea"}
                    {$_("booth_custom_sub", {}, preset.subtitle)}
                  {:else}
                    {preset.subtitle}
                  {/if}
                </span>
              </div>
            </button>
          {/each}
        </div>

        {#if isCustomSelected}
          <div class="booth-custom-box" transition:fly={{ y: 8, duration: 180 }}>
            <label for="booth-custom-prompt" class="booth-custom-label">
              ✨ {$_("booth_custom_label", {}, "Describe your photo idea (any language)")}
            </label>
            <textarea
              id="booth-custom-prompt"
              class="booth-custom-textarea"
              rows="3"
              maxlength="320"
              bind:value={customPrompt}
              placeholder={$_("booth_custom_placeholder", {}, "e.g. Drinking espresso on Mars with a golden retriever, sunset lighting...")}
            ></textarea>
            <div class="booth-custom-meta">
              <div class="booth-idea-chips">
                <button type="button" class="booth-idea-chip" on:click={() => { customPrompt = $_("booth_idea_chip_1", {}, "Drinking espresso on Mars with a fluffy corgi"); }}>
                  {$_("booth_idea_chip_1", {}, "Drinking espresso on Mars with a fluffy corgi")}
                </button>
                <button type="button" class="booth-idea-chip" on:click={() => { customPrompt = $_("booth_idea_chip_2", {}, "Riding a vintage red Vespa through sunset Rome"); }}>
                  {$_("booth_idea_chip_2", {}, "Riding a vintage red Vespa through sunset Rome")}
                </button>
                <button type="button" class="booth-idea-chip" on:click={() => { customPrompt = $_("booth_idea_chip_3", {}, "Astronaut floating inside a sunlit crystal space station"); }}>
                  {$_("booth_idea_chip_3", {}, "Astronaut floating inside a sunlit crystal space station")}
                </button>
              </div>
              <span class="booth-char-count">{customPrompt.length}/320</span>
            </div>
          </div>
        {/if}
      </section>

      <!-- Step 3: Render CTA / Progress -->
      <section class="booth-cta-bar">
        {#if isGenerating}
          <div class="booth-progress-box">
            <div class="booth-progress-top">
              <span class="booth-spinner" aria-hidden="true"></span>
              <span>{stageLabel(progressStage)}</span>
              <strong>{progressPercent}%</strong>
            </div>
            <div class="booth-progress-track">
              <div class="booth-progress-fill" style="width: {progressPercent}%"></div>
            </div>
          </div>
        {:else}
          <button
            type="button"
            class="booth-btn-primary booth-generate-btn"
            disabled={!canGenerate}
            on:click={generatePhoto}
          >
            {#if isMysterySelected}
              🎲 {$_("booth_generate_mystery", {}, "Reveal My Mystery Companion")}
            {:else}
              ✨ {$_("booth_generate_btn", {}, "Create My Photo")}
            {/if}
          </button>
          {#if !selfieDataUrl}
            <span class="booth-cta-hint">{$_("booth_need_selfie_hint", {}, "Add a selfie in Step 1 to unlock rendering.")}</span>
          {:else if isCustomSelected && customPrompt.trim().length < 3}
            <span class="booth-cta-hint">{$_("booth_need_prompt_hint", {}, "Write a short scene idea above to start rendering.")}</span>
          {:else if !quota.unlimited && quota.remaining <= 0}
            <span class="booth-cta-hint">{$_("booth_quota_exhausted_hint", {}, "Free daily limit reached — open Imagine Direct Studio to continue.")}</span>
          {/if}
        {/if}
      </section>
    {/if}

    <!-- Personal LoRA Funnel CTA (always visible on web — both before & after rendering a selfie) -->
    {#if !isNativeMobileApp && personalLoraEnabled}
      <section class="booth-plora-card" in:fly={{ y: 8, duration: 200 }}>
        <div class="booth-plora-copy">
          <div class="booth-plora-badge">🔒 {$_("plora_private_badge", {}, "DID-Locked · Zero Retention")}</div>
          <h3>{$_("booth_plora_cta_title", {}, "Want 100% photographic likeness in any scene or AI video?")}</h3>
          <p>{$_("booth_plora_cta_desc", {}, "Upload 10 selfies — train your own private Krea 2 .safetensors LoRA bound strictly to your DID. Ephemeral GPU & selfies are wiped automatically.")}</p>
        </div>
        <button
          type="button"
          class="booth-plora-btn"
          on:click={() => { showPersonalLoraModal = true; }}
        >
          {#if personalLoraConfigured}
            ✨ {$_("booth_plora_cta_btn_price", { values: { price: `$${personalLoraPrice}` } }, `Train My Personal LoRA · $${personalLoraPrice}`)}
          {:else}
            ✨ {$_("booth_plora_cta_btn", {}, "Personal LoRA Studio")}
          {/if}
        </button>
      </section>
    {/if}

    <!-- Conversion Footer CTA -->
    <section class="booth-studio-banner">
      <div>
        <strong>{$_("booth_studio_cta_title", {}, "Want custom prompts, 5s video reels & private GPU?")}</strong>
        <p>{$_("booth_studio_cta_sub", {}, "Open the full Imagine Direct Studio — private, local-first creative power.")}</p>
      </div>
      <button type="button" class="booth-btn-secondary" on:click={openFullStudio}>
        {$_("booth_open_studio", {}, "Full Studio")} →
      </button>
    </section>
  </main>

  {#if showCameraModal}
    <!-- svelte-ignore a11y_click_events_have_key_events a11y_no_static_element_interactions -->
    <div class="booth-cam-backdrop" transition:fade={{ duration: 150 }} on:click|self={closeCameraModal}>
      <div class="booth-cam-modal" role="dialog" aria-modal="true" aria-label={$_("booth_take_selfie", {}, "Take Selfie")}>
        <div class="booth-cam-header">
          <strong>📷 {$_("booth_take_selfie", {}, "Take Selfie")}</strong>
          <button
            type="button"
            class="booth-cam-close"
            aria-label={$_("close", {}, "Close")}
            on:click={closeCameraModal}
          >✕</button>
        </div>

        <div class="booth-cam-stage">
          {#if cameraError}
            <div class="booth-cam-error">
              <span class="booth-cam-error-icon" aria-hidden="true">{cameraPermissionDenied ? "🔒" : "📷"}</span>
              <p>{cameraError}</p>
              <div class="booth-cam-fallback-row">
                <button type="button" class="booth-btn-primary small" on:click={fallbackToSystemCamera}>
                  {$_("booth_camera_system_fallback", {}, "System Camera")}
                </button>
                <button type="button" class="booth-btn-secondary small" on:click={fallbackToGallery}>
                  🖼️ {$_("booth_upload_photo", {}, "Choose Photo")}
                </button>
              </div>
            </div>
          {:else}
            <!-- svelte-ignore a11y_media_has_caption -->
            <video
              bind:this={cameraVideoEl}
              class="booth-cam-video"
              class:mirrored={cameraFacingMode === "user"}
              autoplay
              playsinline
              muted
            ></video>
            {#if cameraLoading}
              <div class="booth-cam-loading">
                <span class="booth-spinner" aria-hidden="true"></span>
                <span>{$_("booth_camera_starting", {}, "Starting camera...")}</span>
              </div>
            {/if}
          {/if}
        </div>

        {#if !cameraError}
          <div class="booth-cam-controls">
            <button
              type="button"
              class="booth-btn-ghost small"
              on:click={toggleCameraFacing}
              disabled={cameraLoading}
              title={$_("booth_camera_flip", {}, "Flip Camera")}
            >
              🔄 {$_("booth_camera_flip", {}, "Flip")}
            </button>

            <button
              type="button"
              class="booth-cam-shutter"
              on:click={captureSelfieFromVideo}
              disabled={cameraLoading || !cameraStream}
              aria-label={$_("booth_camera_snap", {}, "Capture Photo")}
            >
              <span class="booth-cam-shutter-inner"></span>
            </button>

            <button
              type="button"
              class="booth-btn-ghost small"
              on:click={fallbackToGallery}
            >
              🖼️ {$_("booth_camera_gallery_short", {}, "Gallery")}
            </button>
          </div>
        {/if}
      </div>
    </div>
  {/if}

  {#if toastMessage}
    <div class="booth-toast" transition:fade={{ duration: 150 }}>{toastMessage}</div>
  {/if}

  {#if !isNativeMobileApp && showPersonalLoraModal}
    <PersonalLoraModal
      open={showPersonalLoraModal}
      {httpDrive}
      {omdKey}
      {isDarkTheme}
      initialSelfieDataUrl={selfieDataUrl}
      on:close={() => { showPersonalLoraModal = false; }}
      on:open-studio={() => { showPersonalLoraModal = false; openFullStudio(); }}
      on:select={() => { showPersonalLoraModal = false; openFullStudio(); }}
    />
  {/if}
</div>

<style>
  .booth-shell,
  .booth-shell *,
  .booth-shell *::before,
  .booth-shell *::after {
    box-sizing: border-box;
  }

  .booth-shell {
    --b-bg: #11141d;
    --b-surface: #1a1f2c;
    --b-surface-2: #222838;
    --b-border: #2e364a;
    --b-text: #eef1f8;
    --b-muted: #9aa4be;
    --b-accent: #7b86c4;
    --b-accent-strong: #6366f1;
    --b-accent-hover: #818cf8;
    --b-shadow: 0 12px 32px rgba(0, 0, 0, 0.32);

    min-height: 100dvh;
    width: 100%;
    max-width: 100%;
    background: var(--b-bg);
    color: var(--b-text);
    display: flex;
    flex-direction: column;
    font-family: inherit;
    overflow-x: hidden;
    overflow-y: auto;
  }

  .booth-shell.light-theme {
    --b-bg: #f5f7fb;
    --b-surface: #ffffff;
    --b-surface-2: #edf1f8;
    --b-border: #d8dfec;
    --b-text: #161b29;
    --b-muted: #5b657e;
    --b-accent: #46508a;
    --b-accent-strong: #4f46e5;
    --b-accent-hover: #4338ca;
    --b-shadow: 0 10px 28px rgba(22, 27, 41, 0.08);
  }

  .booth-header {
    position: sticky;
    top: 0;
    z-index: 20;
    width: 100%;
    max-width: 100%;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: calc(12px + env(safe-area-inset-top, 0px)) 16px 12px;
    background: color-mix(in srgb, var(--b-surface) 88%, transparent);
    backdrop-filter: blur(12px);
    border-bottom: 1px solid var(--b-border);
  }

  .booth-header-left {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
    flex: 1 1 auto;
  }

  .booth-back-btn {
    width: 34px;
    height: 34px;
    border-radius: 10px;
    border: 1px solid var(--b-border);
    background: var(--b-surface-2);
    color: var(--b-text);
    cursor: pointer;
    display: grid;
    place-items: center;
    flex-shrink: 0;
    padding: 0;
    transition: border-color 0.15s ease, background 0.15s ease;
  }

  .booth-back-btn:hover {
    border-color: var(--b-accent-strong);
  }

  .booth-brand {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
    flex: 1 1 auto;
  }

  .booth-logo-mark {
    width: 36px;
    height: 36px;
    border-radius: 11px;
    background: linear-gradient(135deg, var(--b-accent-strong), #ec4899);
    display: grid;
    place-items: center;
    font-size: 18px;
    box-shadow: 0 4px 14px rgba(99, 102, 241, 0.35);
    flex-shrink: 0;
  }

  .booth-brand-text {
    min-width: 0;
    overflow: hidden;
  }

  .booth-brand-text h1 {
    margin: 0;
    font-size: 16px;
    font-weight: 700;
    line-height: 1.15;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .booth-brand-sub {
    display: block;
    font-size: 11px;
    color: var(--b-muted);
    letter-spacing: 0.02em;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .booth-header-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-shrink: 0;
  }

  .booth-quota-pill {
    font-size: 12px;
    font-weight: 600;
    padding: 5px 10px;
    border-radius: 999px;
    background: var(--b-surface-2);
    border: 1px solid var(--b-border);
    color: var(--b-text);
    white-space: nowrap;
  }

  .booth-quota-pill.exhausted {
    border-color: #ef4444;
    color: #ef4444;
  }

  .booth-icon-btn {
    width: 34px;
    height: 34px;
    border-radius: 10px;
    border: 1px solid var(--b-border);
    background: var(--b-surface-2);
    color: var(--b-text);
    cursor: pointer;
    font-size: 15px;
    display: grid;
    place-items: center;
  }

  .booth-lang-wrap {
    position: relative;
  }

  .booth-lang-btn {
    height: 34px;
    padding: 0 10px;
    border-radius: 10px;
    border: 1px solid var(--b-border);
    background: var(--b-surface-2);
    color: var(--b-text);
    cursor: pointer;
    font-size: 12px;
    font-weight: 700;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    transition: border-color 0.15s ease;
  }

  .booth-lang-btn:hover {
    border-color: var(--b-accent-strong);
  }

  .booth-lang-caret {
    font-size: 10px;
    opacity: 0.72;
  }

  .booth-lang-menu {
    position: absolute;
    top: calc(100% + 6px);
    right: 0;
    width: 210px;
    max-height: 320px;
    overflow-y: auto;
    background: var(--b-surface);
    border: 1px solid var(--b-border);
    border-radius: 12px;
    box-shadow: var(--b-shadow);
    padding: 5px;
    z-index: 50;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .booth-lang-option {
    width: 100%;
    border: none;
    background: transparent;
    color: var(--b-text);
    border-radius: 8px;
    padding: 7px 9px;
    font-size: 12.5px;
    cursor: pointer;
    display: flex;
    align-items: center;
    gap: 8px;
    text-align: left;
  }

  .booth-lang-option:hover {
    background: var(--b-surface-2);
  }

  .booth-lang-option.active {
    background: color-mix(in srgb, var(--b-accent-strong) 18%, var(--b-surface-2));
    font-weight: 700;
  }

  .booth-lang-code {
    width: 24px;
    font-size: 11px;
    font-weight: 700;
    color: var(--b-muted);
    flex-shrink: 0;
  }

  .booth-lang-name {
    flex: 1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .booth-lang-check {
    color: var(--b-accent-strong);
    font-weight: 800;
  }

  .booth-studio-pill {
    border: 1px solid var(--b-border);
    background: var(--b-surface-2);
    color: var(--b-text);
    border-radius: 999px;
    padding: 6px 12px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
  }

  .booth-studio-pill:hover {
    border-color: var(--b-accent-strong);
  }

  .booth-main {
    width: 100%;
    max-width: 860px;
    min-width: 0;
    margin: 0 auto;
    padding: 16px 16px calc(40px + env(safe-area-inset-bottom, 0px));
    display: flex;
    flex-direction: column;
    gap: 16px;
  }

  .booth-inapp-banner {
    width: 100%;
    max-width: 100%;
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 10px;
    padding: 11px 14px;
    border-radius: 14px;
    background: color-mix(in srgb, var(--b-accent-strong) 14%, var(--b-surface));
    border: 1px solid color-mix(in srgb, var(--b-accent-strong) 40%, var(--b-border));
  }

  .booth-inapp-copy {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
    flex: 1 1 200px;
  }

  .booth-inapp-copy strong {
    font-size: 13px;
    color: var(--b-text);
  }

  .booth-inapp-copy span {
    font-size: 12px;
    color: var(--b-muted);
    line-height: 1.35;
  }

  .booth-inapp-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }

  .booth-inapp-tip {
    margin-bottom: 12px;
    padding: 9px 12px;
    border-radius: 11px;
    background: color-mix(in srgb, var(--b-accent-strong) 12%, var(--b-surface-2));
    border: 1px solid color-mix(in srgb, var(--b-accent-strong) 32%, var(--b-border));
    font-size: 12.5px;
    line-height: 1.4;
    color: var(--b-text);
  }

  .booth-privacy-bar {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    padding: 8px 14px;
    border-radius: 12px;
    background: color-mix(in srgb, var(--b-accent-strong) 10%, var(--b-surface));
    border: 1px solid color-mix(in srgb, var(--b-accent-strong) 25%, var(--b-border));
    font-size: 12.5px;
    color: var(--b-muted);
    text-align: center;
  }

  .booth-alert {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 11px 14px;
    border-radius: 12px;
    background: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(239, 68, 68, 0.45);
    color: #fca5a5;
    font-size: 13px;
  }

  .light-theme .booth-alert {
    color: #b91c1c;
    background: #fef2f2;
  }

  .booth-alert-close {
    background: none;
    border: none;
    color: inherit;
    font-size: 18px;
    cursor: pointer;
    line-height: 1;
  }

  .booth-step-card,
  .booth-result-card,
  .booth-studio-banner {
    width: 100%;
    max-width: 100%;
    min-width: 0;
    background: var(--b-surface);
    border: 1px solid var(--b-border);
    border-radius: 18px;
    padding: 18px;
    box-shadow: var(--b-shadow);
  }

  .booth-step-header {
    display: flex;
    align-items: flex-start;
    gap: 12px;
    margin-bottom: 14px;
    min-width: 0;
  }

  .booth-step-header > div {
    min-width: 0;
    flex: 1;
  }

  .booth-step-num {
    width: 28px;
    height: 28px;
    border-radius: 999px;
    background: var(--b-accent-strong);
    color: #ffffff;
    font-weight: 700;
    font-size: 13px;
    display: grid;
    place-items: center;
    flex-shrink: 0;
  }

  .booth-step-header h2 {
    margin: 0;
    font-size: 16px;
    font-weight: 700;
  }

  .booth-step-header p {
    margin: 2px 0 0;
    font-size: 13px;
    color: var(--b-muted);
  }

  .booth-hidden-input {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
    opacity: 0;
    pointer-events: none;
  }

  .booth-dropzone {
    border: 1.5px dashed var(--b-border);
    border-radius: 14px;
    padding: 18px;
    background: var(--b-surface-2);
    transition: border-color 0.15s ease, background 0.15s ease;
  }

  .booth-dropzone.drag-over {
    border-color: var(--b-accent-strong);
    background: color-mix(in srgb, var(--b-accent-strong) 12%, var(--b-surface-2));
  }

  .booth-upload-empty {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 10px;
    padding: 8px 0;
  }

  .booth-upload-actions {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 10px;
  }

  .booth-drop-hint {
    font-size: 12px;
    color: var(--b-muted);
  }

  .booth-selfie-preview-row {
    display: flex;
    align-items: center;
    gap: 14px;
  }

  .booth-selfie-thumb {
    width: 76px;
    height: 76px;
    border-radius: 14px;
    object-fit: cover;
    border: 2px solid var(--b-accent-strong);
    flex-shrink: 0;
  }

  .booth-selfie-info {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
  }

  .booth-selfie-info span {
    font-size: 12px;
    color: var(--b-muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .booth-selfie-btns {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 4px;
  }

  .booth-cat-row {
    display: flex;
    gap: 6px;
    max-width: 100%;
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    padding-bottom: 10px;
    margin-bottom: 4px;
  }

  .booth-cat-row::-webkit-scrollbar {
    display: none;
  }

  .booth-cat-chip {
    padding: 5px 12px;
    border-radius: 999px;
    border: 1px solid var(--b-border);
    background: var(--b-surface-2);
    color: var(--b-muted);
    font-size: 12px;
    font-weight: 600;
    text-transform: capitalize;
    cursor: pointer;
    white-space: nowrap;
  }

  .booth-cat-chip.active {
    background: var(--b-accent-strong);
    border-color: var(--b-accent-strong);
    color: #ffffff;
  }

  .booth-scene-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
  }

  @media (min-width: 680px) {
    .booth-scene-grid {
      grid-template-columns: repeat(4, minmax(0, 1fr));
    }
  }

  .booth-scene-card {
    text-align: left;
    padding: 0;
    border-radius: 14px;
    overflow: hidden;
    border: 2px solid var(--b-border);
    background: var(--b-surface-2);
    color: var(--b-text);
    cursor: pointer;
    display: flex;
    flex-direction: column;
    transition: transform 0.14s ease, border-color 0.14s ease, box-shadow 0.14s ease;
  }

  .booth-scene-card:hover {
    transform: translateY(-2px);
    border-color: var(--card-accent);
  }

  .booth-scene-card.selected {
    border-color: var(--card-accent);
    box-shadow: 0 0 0 3px color-mix(in srgb, var(--card-accent) 28%, transparent);
  }

  .booth-scene-art {
    position: relative;
    aspect-ratio: 4 / 5;
    min-height: 150px;
    background: var(--card-grad);
    display: grid;
    place-items: center;
    overflow: hidden;
  }

  .booth-scene-thumb {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: center 20%;
    z-index: 1;
    transition: transform 0.25s ease;
  }

  .booth-scene-card:hover .booth-scene-thumb {
    transform: scale(1.04);
  }

  .booth-scene-emoji {
    position: relative;
    z-index: 0;
    font-size: 38px;
    filter: drop-shadow(0 4px 10px rgba(0, 0, 0, 0.35));
  }

  .booth-mystery-q {
    position: relative;
    z-index: 0;
    font-size: 72px;
    font-weight: 900;
    line-height: 1;
    color: #ffffff;
    text-shadow: 0 0 24px rgba(232, 121, 249, 0.85), 0 6px 18px rgba(0, 0, 0, 0.45);
    animation: booth-pulse-q 2.6s ease-in-out infinite;
  }

  @keyframes booth-pulse-q {
    0%, 100% { transform: scale(1) rotate(-3deg); }
    50% { transform: scale(1.09) rotate(3deg); }
  }

  .booth-custom-box {
    margin-top: 14px;
    padding: 14px;
    border-radius: 14px;
    background: var(--b-surface-2);
    border: 1.5px solid var(--b-accent-strong);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .booth-custom-label {
    font-size: 13px;
    font-weight: 700;
    color: var(--b-text);
  }

  .booth-custom-textarea {
    width: 100%;
    resize: vertical;
    min-height: 74px;
    padding: 10px 12px;
    border-radius: 10px;
    border: 1px solid var(--b-border);
    background: var(--b-surface);
    color: var(--b-text);
    font-family: inherit;
    font-size: 14px;
    line-height: 1.4;
    box-sizing: border-box;
  }

  .booth-custom-textarea:focus {
    outline: none;
    border-color: var(--b-accent-strong);
  }

  .booth-custom-meta {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }

  .booth-idea-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .booth-idea-chip {
    max-width: 100%;
    border: 1px solid var(--b-border);
    background: var(--b-surface);
    color: var(--b-muted);
    border-radius: 12px;
    padding: 5px 10px;
    font-size: 11.5px;
    text-align: left;
    white-space: normal;
    line-height: 1.3;
    cursor: pointer;
    transition: border-color 0.15s ease, color 0.15s ease;
  }

  .booth-idea-chip:hover {
    border-color: var(--b-accent-strong);
    color: var(--b-text);
  }

  .booth-char-count {
    font-size: 11px;
    color: var(--b-muted);
    margin-left: auto;
  }

  .booth-reveal-banner {
    padding: 8px 14px;
    border-radius: 12px;
    margin-bottom: 10px;
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.22), rgba(236, 72, 153, 0.22));
    border: 1px solid rgba(232, 121, 249, 0.45);
    font-size: 13.5px;
    color: var(--b-text);
  }

  .booth-scene-badge {
    position: absolute;
    top: 7px;
    left: 7px;
    z-index: 2;
    font-size: 10px;
    font-weight: 700;
    padding: 3px 8px;
    border-radius: 999px;
    background: rgba(0, 0, 0, 0.56);
    color: #ffffff;
    backdrop-filter: blur(6px);
  }

  .booth-scene-check {
    position: absolute;
    top: 7px;
    right: 7px;
    z-index: 2;
    width: 24px;
    height: 24px;
    border-radius: 999px;
    background: #ffffff;
    color: #111827;
    font-size: 13px;
    font-weight: 800;
    display: grid;
    place-items: center;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
  }

  .booth-scene-text {
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .booth-scene-text strong {
    font-size: 13px;
    font-weight: 700;
    line-height: 1.25;
  }

  .booth-scene-text span {
    font-size: 11px;
    color: var(--b-muted);
    line-height: 1.3;
  }

  .booth-cta-bar {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 8px;
  }

  .booth-generate-btn {
    width: 100%;
    max-width: 420px;
    padding: 14px 24px;
    font-size: 16px;
  }

  .booth-cta-hint {
    font-size: 12px;
    color: var(--b-muted);
    text-align: center;
  }

  .booth-progress-box {
    width: 100%;
    background: var(--b-surface);
    border: 1px solid var(--b-border);
    border-radius: 14px;
    padding: 16px;
  }

  .booth-progress-top {
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 14px;
    margin-bottom: 10px;
  }

  .booth-progress-top strong {
    margin-left: auto;
  }

  .booth-spinner {
    width: 16px;
    height: 16px;
    border: 2.5px solid var(--b-border);
    border-top-color: var(--b-accent-strong);
    border-radius: 50%;
    animation: booth-spin 0.8s linear infinite;
  }

  @keyframes booth-spin {
    to { transform: rotate(360deg); }
  }

  .booth-progress-track {
    height: 8px;
    border-radius: 999px;
    background: var(--b-surface-2);
    overflow: hidden;
  }

  .booth-progress-fill {
    height: 100%;
    background: linear-gradient(90deg, var(--b-accent-strong), #ec4899);
    border-radius: 999px;
    transition: width 0.35s ease;
  }

  .booth-result-card {
    padding: 14px;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }

  .booth-result-media {
    position: relative;
    border-radius: 14px;
    overflow: hidden;
    background: #0b0d14;
    display: flex;
    justify-content: center;
  }

  .booth-result-img {
    width: 100%;
    max-height: 68vh;
    object-fit: contain;
    display: block;
    -webkit-touch-callout: default;
    user-select: auto;
  }

  .booth-compare-pill {
    position: absolute;
    bottom: 12px;
    left: 12px;
    padding: 6px 12px;
    border-radius: 999px;
    border: 1px solid rgba(255, 255, 255, 0.25);
    background: rgba(15, 18, 28, 0.72);
    color: #ffffff;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    backdrop-filter: blur(8px);
    user-select: none;
  }

  .booth-result-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin-bottom: 10px;
  }

  .booth-result-meta h2 {
    margin: 0;
    font-size: 17px;
  }

  .booth-meta-time {
    font-size: 12px;
    color: var(--b-muted);
  }

  .booth-share-strip {
    display: flex;
    flex-direction: column;
    gap: 8px;
    margin-bottom: 12px;
  }

  .booth-share-label {
    font-size: 12px;
    font-weight: 600;
    color: var(--b-muted);
    text-transform: uppercase;
    letter-spacing: 0.04em;
  }

  .booth-social-row {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 8px;
  }

  @media (min-width: 560px) {
    .booth-social-row {
      grid-template-columns: repeat(4, minmax(0, 1fr));
    }
  }

  .booth-social-btn {
    min-width: 0;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 7px;
    padding: 10px 10px;
    border-radius: 12px;
    border: 1px solid var(--b-border);
    background: var(--b-surface-2);
    color: var(--b-text);
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
    transition: transform 0.12s ease, filter 0.15s ease, border-color 0.15s ease;
  }

  .booth-social-btn:hover {
    transform: translateY(-1px);
    filter: brightness(1.08);
  }

  .booth-social-btn.social-fb {
    background: #1877f2;
    border-color: #1877f2;
    color: #ffffff;
  }

  .booth-social-btn.social-ig {
    background: linear-gradient(135deg, #f58529 0%, #dd2a7b 52%, #8134af 100%);
    border-color: transparent;
    color: #ffffff;
  }

  .booth-social-btn.social-x {
    background: #0f1419;
    border-color: #2f3336;
    color: #ffffff;
  }

  .light-theme .booth-social-btn.social-x {
    background: #111827;
    border-color: #111827;
    color: #ffffff;
  }

  .booth-social-btn.social-save {
    background: var(--b-surface-2);
    border-color: var(--b-accent-strong);
    color: var(--b-text);
  }

  .booth-result-actions {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
  }

  @media (max-width: 560px) {
    .booth-header {
      padding: calc(8px + env(safe-area-inset-top, 0px)) 10px 8px;
      gap: 6px;
    }
    .booth-header-left {
      gap: 6px;
    }
    .booth-brand {
      gap: 7px;
    }
    .booth-logo-mark {
      width: 30px;
      height: 30px;
      border-radius: 9px;
      font-size: 15px;
    }
    .booth-back-btn,
    .booth-icon-btn {
      width: 32px;
      height: 32px;
      border-radius: 9px;
    }
    .booth-lang-btn {
      height: 32px;
      padding: 0 7px;
      gap: 4px;
      font-size: 11.5px;
    }
    .booth-header-actions {
      gap: 5px;
    }
    .booth-brand-text h1 {
      font-size: 14px;
    }
    .booth-quota-pill {
      display: none;
    }
    .booth-studio-pill {
      padding: 5px 9px;
      font-size: 11px;
    }
    .booth-main {
      padding: 12px 10px calc(32px + env(safe-area-inset-bottom, 0px));
      gap: 12px;
    }
    .booth-step-card,
    .booth-result-card,
    .booth-studio-banner {
      padding: 13px;
      border-radius: 15px;
    }
    .booth-dropzone {
      padding: 14px 12px;
    }
    .booth-upload-actions {
      width: 100%;
    }
    .booth-upload-actions button {
      flex: 1 1 130px;
    }
    .booth-result-actions {
      flex-direction: column;
    }
    .booth-result-actions button {
      width: 100%;
    }
  }

  @media (max-width: 440px) {
    .booth-brand-sub {
      display: none;
    }
    .booth-studio-pill.compact-hide {
      display: none;
    }
    .booth-scene-art {
      min-height: 125px;
    }
  }

  .booth-btn-primary,
  .booth-btn-secondary,
  .booth-btn-ghost {
    border-radius: 12px;
    padding: 10px 18px;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
    border: 1px solid transparent;
    transition: opacity 0.15s ease, transform 0.12s ease, background 0.15s ease;
  }

  .booth-btn-primary.small,
  .booth-btn-secondary.small,
  .booth-btn-ghost.small {
    padding: 6px 12px;
    font-size: 12px;
    border-radius: 9px;
  }

  .booth-btn-primary {
    background: linear-gradient(135deg, var(--b-accent-strong), #7c3aed);
    color: #ffffff;
  }

  .booth-btn-primary:hover:not(:disabled) {
    filter: brightness(1.08);
  }

  .booth-btn-primary:disabled {
    opacity: 0.48;
    cursor: not-allowed;
  }

  .booth-btn-secondary {
    background: var(--b-surface-2);
    border-color: var(--b-border);
    color: var(--b-text);
  }

  .booth-btn-secondary:hover {
    border-color: var(--b-accent-strong);
  }

  .booth-btn-ghost {
    background: transparent;
    border-color: var(--b-border);
    color: var(--b-muted);
  }

  .booth-btn-ghost:hover {
    color: var(--b-text);
    border-color: var(--b-muted);
  }

  .booth-studio-banner {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    flex-wrap: wrap;
    background: color-mix(in srgb, var(--b-accent-strong) 8%, var(--b-surface));
  }

  .booth-studio-banner strong {
    display: block;
    font-size: 14px;
  }

  .booth-studio-banner p {
    margin: 3px 0 0;
    font-size: 12.5px;
    color: var(--b-muted);
  }

  .booth-toast {
    position: fixed;
    bottom: calc(20px + env(safe-area-inset-bottom, 0px));
    left: 50%;
    transform: translateX(-50%);
    max-width: calc(100vw - 24px);
    text-align: center;
    padding: 10px 18px;
    border-radius: 999px;
    background: #111827;
    color: #ffffff;
    font-size: 13px;
    font-weight: 600;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
    z-index: 60;
  }

  .booth-cam-backdrop {
    position: fixed;
    inset: 0;
    z-index: 70;
    background: rgba(8, 10, 18, 0.76);
    backdrop-filter: blur(8px);
    display: grid;
    place-items: center;
    padding: 16px;
  }

  .booth-cam-modal {
    width: min(460px, 100%);
    max-height: calc(100dvh - 32px);
    background: var(--b-surface);
    color: var(--b-text);
    border: 1px solid var(--b-border);
    border-radius: 18px;
    box-shadow: var(--b-shadow);
    overflow: hidden;
    display: flex;
    flex-direction: column;
  }

  .booth-cam-header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 12px 16px;
    border-bottom: 1px solid var(--b-border);
    font-size: 15px;
  }

  .booth-cam-close {
    width: 32px;
    height: 32px;
    border-radius: 9px;
    border: 1px solid var(--b-border);
    background: var(--b-surface-2);
    color: var(--b-text);
    cursor: pointer;
    display: grid;
    place-items: center;
    font-size: 14px;
  }

  .booth-cam-stage {
    position: relative;
    width: 100%;
    aspect-ratio: 3 / 4;
    max-height: 62dvh;
    background: #090b12;
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
  }

  .booth-cam-video {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }

  .booth-cam-video.mirrored {
    transform: scaleX(-1);
  }

  .booth-cam-loading {
    position: absolute;
    inset: 0;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 10px;
    color: #eef1f8;
    font-size: 13.5px;
    background: rgba(9, 11, 18, 0.55);
  }

  .booth-cam-error {
    padding: 24px 20px;
    text-align: center;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 12px;
    color: #eef1f8;
  }

  .booth-cam-error-icon {
    font-size: 32px;
  }

  .booth-cam-error p {
    margin: 0;
    font-size: 13.5px;
    line-height: 1.5;
    color: #cbd5e1;
    max-width: 340px;
  }

  .booth-cam-fallback-row {
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 10px;
    margin-top: 4px;
  }

  .booth-cam-controls {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 14px 18px calc(14px + env(safe-area-inset-bottom, 0px));
    background: var(--b-surface);
    border-top: 1px solid var(--b-border);
    gap: 12px;
  }

  .booth-cam-shutter {
    width: 64px;
    height: 64px;
    border-radius: 50%;
    border: 3px solid var(--b-accent-strong);
    background: transparent;
    padding: 4px;
    cursor: pointer;
    display: grid;
    place-items: center;
    flex-shrink: 0;
    transition: transform 0.12s ease;
  }

  .booth-cam-shutter:active:not(:disabled) {
    transform: scale(0.93);
  }

  .booth-cam-shutter:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }

  .booth-cam-shutter-inner {
    width: 100%;
    height: 100%;
    border-radius: 50%;
    background: var(--b-accent-strong);
    display: block;
  }

  .booth-plora-card {
    margin-top: 14px;
    padding: 16px 18px;
    border-radius: 16px;
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.14), rgba(147, 51, 234, 0.08));
    border: 1px solid rgba(167, 139, 250, 0.34);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 14px;
    flex-wrap: wrap;
  }

  .booth-shell.light-theme .booth-plora-card {
    background: linear-gradient(135deg, #f5f3ff, #faf5ff);
    border-color: #d8b4fe;
  }

  .booth-plora-copy {
    flex: 1;
    min-width: 220px;
  }

  .booth-plora-badge {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    font-weight: 700;
    padding: 2px 9px;
    border-radius: 999px;
    background: rgba(139, 92, 246, 0.22);
    color: #c4b5fd;
    margin-bottom: 6px;
  }

  .booth-shell.light-theme .booth-plora-badge {
    background: #ede9fe;
    color: #6d28d9;
  }

  .booth-plora-copy h3 {
    margin: 0 0 4px;
    font-size: 14.5px;
    font-weight: 700;
    color: var(--b-text);
  }

  .booth-plora-copy p {
    margin: 0;
    font-size: 12.5px;
    line-height: 1.45;
    color: var(--b-muted);
  }

  .booth-plora-btn {
    padding: 10px 16px;
    border-radius: 12px;
    border: none;
    background: linear-gradient(135deg, #7c3aed, #9333ea);
    color: #ffffff;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
    white-space: nowrap;
    box-shadow: 0 8px 20px rgba(124, 58, 237, 0.28);
    transition: filter 0.15s ease, transform 0.12s ease;
  }

  .booth-plora-btn:hover {
    filter: brightness(1.08);
    transform: translateY(-1px);
  }

  .booth-plora-header-pill {
    padding: 6px 11px;
    border-radius: 999px;
    border: 1px solid rgba(167, 139, 250, 0.42);
    background: rgba(124, 58, 237, 0.2);
    color: #e9d5ff;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
    white-space: nowrap;
    transition: filter 0.15s ease, background 0.15s ease;
  }

  .booth-plora-header-pill:hover {
    background: rgba(124, 58, 237, 0.34);
  }

  .booth-shell.light-theme .booth-plora-header-pill {
    background: #f3e8ff;
    border-color: #c4b5fd;
    color: #5b21b6;
  }
</style>
