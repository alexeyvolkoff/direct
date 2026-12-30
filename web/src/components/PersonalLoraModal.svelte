<script>
  import { createEventDispatcher, onMount, onDestroy } from "svelte";
  import { fade, fly } from "svelte/transition";
  import { _ } from "../lib/i18n/index.js";
  import { aiNodeStore, aiOnmychatHeaders } from "../lib/ai-node.js";

  export let open = false;
  export let httpDrive = null;
  export let omdKey = "";
  export let isDarkTheme = true;
  export let initialSelfieDataUrl = "";
  export let defaultTab = "train"; // "train" | "vault"

  const dispatch = createEventDispatcher();

  let activeTab = defaultTab || "train";
  let _wasOpen = false;
  let loadingStatus = false;
  let statusData = {
    enabled: false,
    configured: false,
    trainer_ready: false,
    price_usd: 19,
    plan_id: "personal_lora",
    min_photos: 8,
    max_photos: 15,
    has_did: false,
    is_owner: false,
    credits: 0,
    can_train: false,
    can_import: false,
    active_backend: "none",
    workers: [],
    colab_url: "",
    models: [],
    jobs: [],
  };

  // Owner-only Colab / BYO GPU Pull-Worker panel
  let showWorkerPanel = false;
  let workerToken = "";
  let workerTokenVisible = false;
  let loadingWorkerToken = false;
  let workerCopiedKey = "";
  let workerCopiedTimer = null;

  // Training wizard state
  let photos = []; // [{ id, dataUrl, name }]
  let charName = "";
  let subjectClass = "person"; // "woman" | "man" | "person"
  let consentConfirmed = false;
  let isDragOver = false;
  let fileInputEl;

  // Synthetic AI Muse Factory state (decoupled from Brand Muse campaigns)
  const MUSE_STARTER_PRESETS = [
    {
      id: "alt_kira",
      label: "🖤 Alt Muse",
      name: "Kira",
      subjectClass: "woman",
      baseSeed: 88001,
      prompt:
        "a striking 21-year-old Slavic alternative young woman with messy layered jet-black wolf-cut hair falling to her collarbone with wispy choppy bangs framing her forehead and delicate face-framing strands, captivating large pale stormy grey-green eyes with crisp thin black winged eyeliner and natural dark lashes, delicate heart-shaped face with defined cheekbones, petite slightly upturned nose with a tiny delicate silver nose stud, plush natural muted berry-rose lips, fair luminous porcelain skin with authentic fine pores and soft cool pink blush across her nose bridge and cheeks, subtle ironic cool-girl charm, slender feminine figure",
    },
    {
      id: "tokyo_street",
      label: "🏙️ Tokyo Street",
      name: "Sora",
      subjectClass: "woman",
      baseSeed: null,
      prompt:
        "a 22-year-old Japanese editorial fashion model with a sleek chin-length jet-black hime bob haircut, dark expressive almond eyes with minimal clean makeup, sculpted cheekbones, natural soft satin skin with authentic pores, effortless understated Tokyo streetwear charisma, slender build",
    },
    {
      id: "med_curly",
      label: "☀️ Mediterranean",
      name: "Elena",
      subjectClass: "woman",
      baseSeed: null,
      prompt:
        "a 24-year-old Mediterranean woman with voluminous dark espresso wavy curls framing her shoulders, warm sunlit olive skin with light freckles, expressive deep hazel-brown eyes, natural full eyebrows, warm genuine smile, timeless Italian cinema beauty",
    },
    {
      id: "noir_lead",
      label: "🎬 Cinematic Male",
      name: "Marcus",
      subjectClass: "man",
      baseSeed: null,
      prompt:
        "a charismatic 28-year-old European man with tousled dark brown hair, sharp jawline with light neat stubble, calm steel-blue eyes, weathered natural skin texture with subtle laugh lines, effortless indie cinema presence",
    },
  ];
  let museName = "";
  let museSubjectClass = "woman";
  let museAppearance = "";
  let museBaseSeed = null;
  let museDatasetSize = 12;
  let castingBusy = false;
  let castSession = null;
  let castPollTimer = null;
  let castBlobUrls = {};
  let selectedCandidateIdx = -1;
  let previewCandidateIdx = -1;
  let startingMuseTrain = false;

  let submittingJob = false;
  let startingCheckout = false;
  let errorMsg = "";
  let successMsg = "";
  let activeJob = null;
  let recentlyCompletedModel = null;
  let bodyEl = null;
  let pollTimer = null;
  let jobPreviewUrl = "";
  let jobPreviewSeq = 0;

  // Vault / import state
  let showImportBox = false;
  let importFile = null;
  let importAvatarFile = null;
  let importName = "";
  let importSubjectClass = "person";
  let importTrigger = "";
  let importTargetDid = "";
  let importing = false;
  let confirmDeleteId = "";
  let deletingId = "";
  let thumbBlobUrls = {};

  function getCallerDid() {
    if (httpDrive && httpDrive.didPub) return String(httpDrive.didPub).trim();
    if (typeof window !== "undefined") {
      const id = window.identity;
      if (id && (id.mainPub || id.pair?.pub)) return String(id.mainPub || id.pair.pub).trim();
      try {
        const stored = localStorage.getItem("omd_did_pub") || "";
        if (stored) return stored.trim();
      } catch (_) {}
    }
    return "";
  }

  function getFetchFn() {
    if (httpDrive && typeof httpDrive.fetch === "function") {
      return (url, opts) => httpDrive.fetch(url, opts);
    }
    return (url, opts) => fetch(url, opts);
  }

  function buildHeaders(isJson = true) {
    const h = {
      ...(aiOnmychatHeaders($aiNodeStore) || {}),
      "X-Client": "svar",
    };
    if (isJson) h["Content-Type"] = "application/json";
    const tok = omdKey || (typeof window !== "undefined" && (window.__omdKey || window.identity?.token)) || "";
    if (tok) {
      h["Token"] = tok;
      h["X-OMD-Token"] = tok;
    }
    const did = getCallerDid();
    if (did) h["X-OMD-Caller-DID"] = did;
    return h;
  }

  function formatBytes(bytes) {
    const b = Number(bytes || 0);
    if (!b) return "";
    if (b >= 1024 * 1024 * 1024) return `${(b / (1024 * 1024 * 1024)).toFixed(2)} GB`;
    if (b >= 1024 * 1024) return `${(b / (1024 * 1024)).toFixed(1)} MB`;
    return `${Math.round(b / 1024)} KB`;
  }

  function revokeThumbUrls() {
    for (const u of Object.values(thumbBlobUrls)) {
      try { URL.revokeObjectURL(u); } catch (_) {}
    }
    thumbBlobUrls = {};
  }

  async function hydrateThumbs(models) {
    const fetchFn = getFetchFn();
    const headers = buildHeaders(false);
    for (const m of models || []) {
      if (!m || !m.id || !m.has_thumb || thumbBlobUrls[m.id]) continue;
      try {
        const res = await fetchFn(`/personal-lora/models/${encodeURIComponent(m.id)}/thumb`, {
          method: "GET",
          headers,
        });
        if (res && res.ok) {
          const blob = await res.blob();
          thumbBlobUrls = { ...thumbBlobUrls, [m.id]: URL.createObjectURL(blob) };
        }
      } catch (_) {}
    }
  }

  async function refreshStatus() {
    loadingStatus = true;
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn("/personal-lora/status", {
        method: "GET",
        headers: buildHeaders(false),
      });
      if (res && res.ok) {
        const data = await res.json();
        statusData = { ...statusData, ...data };
        const running = (data.jobs || []).find((j) =>
          ["queued", "staging", "provisioning_gpu", "training", "saving"].includes(j.status)
        );
        if (running) {
          activeJob = running;
          hydrateJobDatasetPreview(running);
          startPollingJob(running.job_id);
        }
        hydrateThumbs(data.models || []);
      }
    } catch (err) {
      console.warn("[PersonalLoraModal] status fetch failed:", err);
    } finally {
      loadingStatus = false;
    }
  }

  function revokeJobPreviewUrl() {
    if (jobPreviewUrl) {
      try { URL.revokeObjectURL(jobPreviewUrl); } catch (_) {}
      jobPreviewUrl = "";
    }
    jobPreviewSeq = 0;
  }

  function formatEta(etaSeconds) {
    const s = Number(etaSeconds || 0);
    if (!s || s <= 0) return "";
    if (s < 60) return $_("plora_eta_lt_min", {}, "< 1 min left");
    const m = Math.max(1, Math.round(s / 60));
    return $_("plora_eta_min", { min: m }, `~${m} min left`);
  }

  async function hydrateJobDatasetPreview(job) {
    if (!job || !job.job_id || job.stage !== "generating_dataset") {
      if (jobPreviewUrl) revokeJobPreviewUrl();
      return;
    }
    const seq = Number(job.dataset_preview_seq || 0);
    if (seq <= 0 || seq === jobPreviewSeq) return;
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/personal-lora/jobs/${encodeURIComponent(job.job_id)}/preview?seq=${seq}`, {
        method: "GET",
        headers: buildHeaders(false),
      });
      if (res && res.ok) {
        const blob = await res.blob();
        const nextUrl = URL.createObjectURL(blob);
        if (jobPreviewUrl) {
          try { URL.revokeObjectURL(jobPreviewUrl); } catch (_) {}
        }
        jobPreviewUrl = nextUrl;
        jobPreviewSeq = seq;
      }
    } catch (_) {}
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  function startPollingJob(jobId) {
    stopPolling();
    if (!jobId) return;
    pollTimer = setInterval(async () => {
      try {
        const fetchFn = getFetchFn();
        const res = await fetchFn(`/personal-lora/jobs/${encodeURIComponent(jobId)}`, {
          method: "GET",
          headers: buildHeaders(false),
        });
        if (!res || !res.ok) return;
        const data = await res.json();
        if (data && data.job) {
          activeJob = data.job;
          hydrateJobDatasetPreview(data.job);
          if (data.job.status === "ready") {
            stopPolling();
            revokeJobPreviewUrl();
            await refreshStatus();
            const finished = (statusData.models || []).find((m) => m && m.id === data.job.lora_id)
              || data.job.model
              || (statusData.models && statusData.models[0])
              || null;
            recentlyCompletedModel = finished;
            activeTab = "vault";
            successMsg = "";
            if (bodyEl) {
              try { bodyEl.scrollTo({ top: 0, behavior: "smooth" }); } catch (_) {}
            }
            dispatch("updated", { models: statusData.models });
          } else if (data.job.status === "failed") {
            stopPolling();
            revokeJobPreviewUrl();
            errorMsg = data.job.error || $_("plora_job_failed", {}, "Training failed. Your credit has been refunded.");
            if (bodyEl) {
              try { bodyEl.scrollTo({ top: 0, behavior: "smooth" }); } catch (_) {}
            }
            await refreshStatus();
          }
        }
      } catch (_) {}
    }, 4500);
  }

  async function downscaleImageToJpegDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onerror = () => reject(new Error("Read error"));
      reader.onload = () => {
        const img = new Image();
        img.onerror = () => reject(new Error("Invalid image"));
        img.onload = () => {
          const maxSide = 1024;
          let w = img.naturalWidth || img.width;
          let h = img.naturalHeight || img.height;
          if (w > maxSide || h > maxSide) {
            const scale = maxSide / Math.max(w, h);
            w = Math.max(1, Math.round(w * scale));
            h = Math.max(1, Math.round(h * scale));
          }
          const canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          const ctx = canvas.getContext("2d");
          ctx.drawImage(img, 0, 0, w, h);
          resolve(canvas.toDataURL("image/jpeg", 0.9));
        };
        img.src = String(reader.result || "");
      };
      reader.readAsDataURL(file);
    });
  }

  async function addFiles(fileList) {
    errorMsg = "";
    const maxP = statusData.max_photos || 15;
    const files = Array.from(fileList || []).filter((f) => f && f.type && f.type.startsWith("image/"));
    if (!files.length) return;
    const next = [...photos];
    for (const f of files) {
      if (next.length >= maxP) break;
      try {
        const dataUrl = await downscaleImageToJpegDataUrl(f);
        next.push({
          id: `${Date.now()}_${Math.random().toString(36).slice(2, 7)}`,
          dataUrl,
          name: f.name || "selfie.jpg",
        });
      } catch (_) {}
    }
    photos = next;
  }

  function removePhoto(id) {
    photos = photos.filter((p) => p.id !== id);
  }

  function handleDrop(e) {
    e.preventDefault();
    isDragOver = false;
    if (e.dataTransfer && e.dataTransfer.files) {
      addFiles(e.dataTransfer.files);
    }
  }

  async function handleStartCheckout() {
    errorMsg = "";
    successMsg = "";
    if (!getCallerDid()) {
      errorMsg = $_("plora_did_required", {}, "Please sign in with your Direct DID first so your Personal LoRA is bound exclusively to you.");
      return;
    }
    startingCheckout = true;
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn("/paddle/checkout", {
        method: "POST",
        headers: buildHeaders(true),
        body: JSON.stringify({ plan_id: statusData.plan_id || "personal_lora" }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.checkout_url) {
        window.open(data.checkout_url, "_blank", "noopener,noreferrer");
        successMsg = $_("plora_checkout_opened", {}, "Checkout opened in a new tab. Once payment completes, your Personal LoRA training credit activates automatically.");
        // Light poll for credit activation
        let ticks = 0;
        const creditPoll = setInterval(async () => {
          ticks += 1;
          await refreshStatus();
          if (statusData.credits > 0 || ticks >= 40) clearInterval(creditPoll);
        }, 4000);
      } else {
        errorMsg = data.detail || data.error || $_("plora_checkout_unavailable", {}, "Checkout is not active yet.");
      }
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      startingCheckout = false;
    }
  }

  async function handleStartTraining() {
    errorMsg = "";
    successMsg = "";
    const minP = statusData.min_photos || 8;
    if (photos.length < minP) {
      errorMsg = $_("plora_need_more_photos", { min: minP }, `Please add at least ${minP} clear selfies (recommended: 10).`);
      return;
    }
    if (!consentConfirmed) {
      errorMsg = $_("plora_consent_required", {}, "Please confirm photo ownership & consent before starting.");
      return;
    }
    submittingJob = true;
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn("/personal-lora/jobs", {
        method: "POST",
        headers: buildHeaders(true),
        body: JSON.stringify({
          name: charName.trim() || "My Likeness",
          subject_class: subjectClass,
          photos: photos.map((p) => p.dataUrl),
          consent_confirmed: true,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      activeJob = {
        job_id: data.job_id,
        name: charName.trim() || "My Likeness",
        status: data.status || "queued",
        stage: "staging",
        percent: 8,
      };
      photos = [];
      startPollingJob(data.job_id);
      await refreshStatus();
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      submittingJob = false;
    }
  }

  async function handleImportSubmit() {
    errorMsg = "";
    successMsg = "";
    if (!importFile) {
      errorMsg = $_("plora_pick_safetensors", {}, "Please choose a .safetensors file.");
      return;
    }
    importing = true;
    try {
      const fd = new FormData();
      fd.append("file", importFile);
      fd.append("name", importName.trim() || importFile.name.replace(/\.safetensors$/i, ""));
      fd.append("subject_class", importSubjectClass);
      if (importTrigger.trim()) fd.append("trigger", importTrigger.trim());
      if (statusData.is_owner && importTargetDid.trim()) fd.append("target_did", importTargetDid.trim());
      if (importAvatarFile) fd.append("avatar", importAvatarFile);

      const fetchFn = getFetchFn();
      const res = await fetchFn("/personal-lora/import", {
        method: "POST",
        headers: buildHeaders(false),
        body: fd,
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      successMsg = $_("plora_import_ok", {}, "Personal LoRA securely bound to your DID vault!");
      importFile = null;
      importAvatarFile = null;
      importName = "";
      importTrigger = "";
      importTargetDid = "";
      showImportBox = false;
      await refreshStatus();
      dispatch("updated", { models: statusData.models });
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      importing = false;
    }
  }

  async function handleDownloadModel(m) {
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/personal-lora/models/${encodeURIComponent(m.id)}/download`, {
        method: "GET",
        headers: buildHeaders(false),
      });
      if (!res || !res.ok) throw new Error("Download failed");
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${(m.name || m.id).toLowerCase().replace(/[^a-z0-9]+/g, "_")}_krea2_personal.safetensors`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    }
  }

  async function handleDeleteModel(loraId) {
    deletingId = loraId;
    errorMsg = "";
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/personal-lora/models/${encodeURIComponent(loraId)}`, {
        method: "DELETE",
        headers: buildHeaders(false),
      });
      if (!res || !res.ok) throw new Error("Delete failed");
      confirmDeleteId = "";
      await refreshStatus();
      dispatch("updated", { models: statusData.models });
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      deletingId = "";
    }
  }

  function handleUseInStudio(model) {
    dispatch("select", { presetId: model.preset_id || `personal_${model.id}`, model });
    close();
  }

  function getWorkerNodeUrl() {
    if (typeof window !== "undefined" && window.location && window.location.origin) {
      return window.location.origin;
    }
    return "https://ai-agent.direct";
  }

  async function fetchWorkerToken(rotate = false) {
    loadingWorkerToken = true;
    errorMsg = "";
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/personal-lora/worker/token${rotate ? "?rotate=1" : ""}`, {
        method: "POST",
        headers: buildHeaders(false),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      workerToken = data.token || "";
      if (Array.isArray(data.workers)) {
        statusData = { ...statusData, workers: data.workers };
      }
      if (rotate) {
        successMsg = $_("plora_worker_rotated", {}, "Worker token rotated. Update running workers with the new token.");
      }
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      loadingWorkerToken = false;
    }
  }

  async function toggleWorkerPanel() {
    showWorkerPanel = !showWorkerPanel;
    if (showWorkerPanel && !workerToken) {
      await fetchWorkerToken(false);
    }
  }

  async function copyWorkerField(key, value) {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      workerCopiedKey = key;
      if (workerCopiedTimer) clearTimeout(workerCopiedTimer);
      workerCopiedTimer = setTimeout(() => { workerCopiedKey = ""; }, 2200);
    } catch (_) {}
  }

  function stopCastPolling() {
    if (castPollTimer) {
      clearInterval(castPollTimer);
      castPollTimer = null;
    }
  }

  function revokeCastBlobUrls() {
    for (const u of Object.values(castBlobUrls)) {
      try { URL.revokeObjectURL(u); } catch (_) {}
    }
    castBlobUrls = {};
  }

  function applyMusePreset(preset) {
    if (!preset) return;
    museName = preset.name;
    museSubjectClass = preset.subjectClass;
    museAppearance = preset.prompt;
    museBaseSeed = preset.baseSeed || null;
  }

  async function hydrateCastImages(cast) {
    if (!cast || !cast.cast_id || !Array.isArray(cast.candidates)) return;
    const fetchFn = getFetchFn();
    const headers = buildHeaders(false);
    for (const cand of cast.candidates) {
      const k = `${cast.cast_id}:${cand.index}`;
      if (castBlobUrls[k]) continue;
      try {
        const res = await fetchFn(`/personal-lora/muse/cast/${encodeURIComponent(cast.cast_id)}/img/${cand.index}`, {
          method: "GET",
          headers,
        });
        if (res && res.ok) {
          const blob = await res.blob();
          castBlobUrls = { ...castBlobUrls, [k]: URL.createObjectURL(blob) };
        }
      } catch (_) {}
    }
  }

  async function pollCastSession(castId) {
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/personal-lora/muse/cast/${encodeURIComponent(castId)}`, {
        method: "GET",
        headers: buildHeaders(false),
      });
      if (!res || !res.ok) return;
      const data = await res.json();
      const c = data.cast;
      if (!c) return;
      castSession = c;
      await hydrateCastImages(c);
      if (c.candidates && c.candidates.length > 0 && selectedCandidateIdx < 0) {
        selectedCandidateIdx = 0;
      }
      if (c.status === "ready") {
        castingBusy = false;
        stopCastPolling();
      } else if (c.status === "failed") {
        castingBusy = false;
        stopCastPolling();
        errorMsg = c.error || $_("plora_muse_cast_failed", {}, "Casting failed. Please try again.");
      }
    } catch (_) {}
  }

  async function handleStartCast(forceFreshSeeds = false) {
    if (castingBusy || startingMuseTrain) return;
    errorMsg = "";
    successMsg = "";
    if (!museAppearance.trim() || museAppearance.trim().length < 12) {
      errorMsg = $_("plora_muse_err_prompt", {}, "Describe your AI muse's appearance first (hair, eyes, vibe).");
      return;
    }
    castingBusy = true;
    selectedCandidateIdx = -1;
    stopCastPolling();
    revokeCastBlobUrls();
    castSession = null;
    try {
      const fetchFn = getFetchFn();
      const payload = {
        name: museName.trim(),
        subject_class: museSubjectClass,
        appearance_prompt: museAppearance.trim(),
        count: 4,
      };
      if (!forceFreshSeeds && museBaseSeed) {
        payload.base_seed = Number(museBaseSeed);
      }
      const res = await fetchFn("/personal-lora/muse/cast", {
        method: "POST",
        headers: buildHeaders(true),
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      castSession = {
        cast_id: data.cast_id,
        status: "casting",
        total: data.total || 4,
        completed: 0,
        candidates: [],
      };
      castPollTimer = setInterval(() => pollCastSession(data.cast_id), 2500);
      await pollCastSession(data.cast_id);
    } catch (err) {
      castingBusy = false;
      errorMsg = String((err && err.message) || err);
    }
  }

  async function handleStartMuseTraining() {
    if (startingMuseTrain || !castSession || selectedCandidateIdx < 0) return;
    const cand = (castSession.candidates || []).find((c) => c.index === selectedCandidateIdx);
    if (!cand) return;
    errorMsg = "";
    successMsg = "";
    startingMuseTrain = true;
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn("/personal-lora/muse/train", {
        method: "POST",
        headers: buildHeaders(true),
        body: JSON.stringify({
          name: museName.trim() || "My AI Muse",
          subject_class: museSubjectClass,
          appearance_prompt: museAppearance.trim(),
          seed: Number(cand.seed),
          cast_id: castSession.cast_id,
          candidate_index: Number(cand.index),
          dataset_size: Number(museDatasetSize || 12),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      activeJob = {
        job_id: data.job_id,
        name: museName.trim() || "My AI Muse",
        status: "staging",
        stage: "generating_dataset",
        percent: 4,
        detail: $_("plora_muse_stage_ds", {}, "Generating All-Weather dataset…"),
      };
      successMsg = $_("plora_muse_train_started", {}, "AI Muse LoRA pipeline started! Building All-Weather dataset then training automatically.");
      startPollingJob(data.job_id);
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      startingMuseTrain = false;
    }
  }

  function openCastPreview(idx) {
    previewCandidateIdx = idx;
  }

  function stepCastPreview(delta) {
    if (!castSession || !Array.isArray(castSession.candidates) || castSession.candidates.length === 0) return;
    const sorted = [...castSession.candidates].sort((a, b) => a.index - b.index);
    const pos = sorted.findIndex((c) => c.index === previewCandidateIdx);
    const nextPos = pos < 0 ? 0 : (pos + delta + sorted.length) % sorted.length;
    previewCandidateIdx = sorted[nextPos].index;
  }

  function close() {
    previewCandidateIdx = -1;
    stopPolling();
    stopCastPolling();
    dispatch("close");
  }

  function handleKeydown(e) {
    if (!open) return;
    if (previewCandidateIdx >= 0) {
      if (e.key === "Escape") {
        e.preventDefault();
        previewCandidateIdx = -1;
      } else if (e.key === "ArrowLeft") {
        e.preventDefault();
        stepCastPreview(-1);
      } else if (e.key === "ArrowRight") {
        e.preventDefault();
        stepCastPreview(1);
      }
      return;
    }
    if (e.key === "Escape") close();
  }

  $: if (open && !_wasOpen) {
    _wasOpen = true;
    activeTab = defaultTab || "train";
    errorMsg = "";
    successMsg = "";
    recentlyCompletedModel = null;
    if (initialSelfieDataUrl && photos.length === 0) {
      photos = [{ id: "booth_seed", dataUrl: initialSelfieDataUrl, name: "booth_selfie.jpg" }];
    }
    refreshStatus();
  } else if (!open && _wasOpen) {
    _wasOpen = false;
    stopPolling();
    stopCastPolling();
  }

  onMount(() => {
    window.addEventListener("keydown", handleKeydown);
  });

  onDestroy(() => {
    window.removeEventListener("keydown", handleKeydown);
    if (workerCopiedTimer) clearTimeout(workerCopiedTimer);
    stopPolling();
    stopCastPolling();
    revokeThumbUrls();
    revokeCastBlobUrls();
    revokeJobPreviewUrl();
  });
</script>

{#if open}
  <!-- svelte-ignore a11y-click-events-have-key-events -->
  <!-- svelte-ignore a11y-no-static-element-interactions -->
  <div
    class="plora-backdrop {isDarkTheme ? 'dark-theme' : 'light-theme'}"
    transition:fade={{ duration: 140 }}
    on:click={close}
  >
    <div
      class="plora-modal"
      role="dialog"
      aria-modal="true"
      aria-label={$_("plora_title", {}, "Personal LoRA Studio")}
      transition:fly={{ y: 16, duration: 180 }}
      on:click|stopPropagation
    >
      <header class="plora-header">
        <div class="plora-title-group">
          <div class="plora-badge-pill">🔒 {$_("plora_private_badge", {}, "DID-Locked · Zero Retention")}</div>
          <h2>{$_("plora_title", {}, "Personal LoRA Studio")}</h2>
          <p>{$_("plora_subtitle", {}, "Train a private Krea 2 likeness model from 10 selfies — accessible exclusively by your Direct DID.")}</p>
        </div>
        <button type="button" class="plora-close" on:click={close} aria-label={$_("close", {}, "Close")}>✕</button>
      </header>

      <nav class="plora-tabs" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "train"}
          class="plora-tab"
          class:active={activeTab === "train"}
          on:click={() => { activeTab = "train"; }}
        >
          📸 {$_("plora_tab_train", {}, "Train from 10 Selfies")}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "muse"}
          class="plora-tab"
          class:active={activeTab === "muse"}
          on:click={() => { activeTab = "muse"; }}
        >
          🎭 {$_("plora_tab_muse", {}, "Create AI Muse")}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === "vault"}
          class="plora-tab"
          class:active={activeTab === "vault"}
          on:click={() => { activeTab = "vault"; }}
        >
          🔒 {$_("plora_tab_vault", {}, "My Private LoRAs")}
          {#if statusData.models && statusData.models.length > 0}
            <span class="plora-tab-count">{statusData.models.length}</span>
          {/if}
        </button>
      </nav>

      <div class="plora-body" bind:this={bodyEl}>
        <div class="plora-guarantees">
          <span>🔒 {$_("plora_guar_did", {}, "Only your DID can see or invoke this LoRA")}</span>
          <span>🧹 {$_("plora_guar_wipe", {}, "Ephemeral GPU & selfies wiped automatically")}</span>
          <span>💾 {$_("plora_guar_own", {}, "Download .safetensors anytime")}</span>
        </div>

        {#if statusData.is_owner}
          <div class="plora-worker-bar">
            <div class="plora-worker-status">
              {#if statusData.workers && statusData.workers.length > 0}
                <span class="plora-worker-dot online"></span>
                <strong>{$_("plora_worker_online", {}, "BYO / Colab Worker Online")}:</strong>
                <span>{statusData.workers[0].label} ({statusData.workers[0].vram_gb} GB)</span>
              {:else}
                <span class="plora-worker-dot"></span>
                <span>
                  {$_("plora_worker_backend", {}, "Active trainer")}:
                  <strong>{statusData.active_backend === "modal" ? "Modal H100" : statusData.active_backend === "vast" ? "Vast.ai" : statusData.active_backend === "local" ? "Local" : "—"}</strong>
                </span>
              {/if}
            </div>
            <button type="button" class="plora-btn-secondary small" on:click={toggleWorkerPanel}>
              ⚡ {showWorkerPanel ? $_("close", {}, "Close") : $_("plora_worker_connect_btn", {}, "Connect Colab / Own GPU")}
            </button>
          </div>

          {#if showWorkerPanel}
            <div class="plora-worker-panel" transition:fly={{ y: -6, duration: 150 }}>
              <p class="plora-worker-desc">
                {$_("plora_worker_desc", {}, "Use your own Google Colab Pro (A100/L4), RunPod, or home GPU at $0 extra cloud cost. While connected, training jobs route to your worker automatically with Drive-cached weights and zero selfie retention.")}
              </p>

              <div class="plora-worker-actions-top">
                <a
                  class="plora-btn-primary small plora-link-btn"
                  href={statusData.colab_url || "https://colab.research.google.com/github/alexeyvolkoff/direct/blob/main/ai/tools/Direct_Personal_LoRA_Colab.ipynb"}
                  target="_blank"
                  rel="noopener noreferrer"
                >
                  🚀 {$_("plora_worker_open_colab", {}, "Open in Google Colab")} ↗
                </a>
                <button type="button" class="plora-btn-ghost small" disabled={loadingWorkerToken} on:click={() => refreshStatus()}>
                  🔄 {$_("refresh", {}, "Refresh")}
                </button>
              </div>

              <div class="plora-worker-fields">
                <div class="plora-worker-row">
                  <span class="plora-worker-lbl">{$_("plora_worker_node_url", {}, "Direct Node URL")}</span>
                  <div class="plora-worker-copy">
                    <code>{getWorkerNodeUrl()}</code>
                    <button type="button" class="plora-btn-secondary small" on:click={() => copyWorkerField("url", getWorkerNodeUrl())}>
                      {workerCopiedKey === "url" ? "✓" : $_("copy", {}, "Copy")}
                    </button>
                  </div>
                </div>

                <div class="plora-worker-row">
                  <span class="plora-worker-lbl">{$_("plora_worker_token_lbl", {}, "Worker Token")}</span>
                  <div class="plora-worker-copy">
                    <code>{loadingWorkerToken ? "…" : (workerTokenVisible ? workerToken : (workerToken ? `${workerToken.slice(0, 10)}••••••••••••` : "—"))}</code>
                    <button type="button" class="plora-btn-ghost small" on:click={() => { workerTokenVisible = !workerTokenVisible; }}>
                      {workerTokenVisible ? "🙈" : "👁️"}
                    </button>
                    <button type="button" class="plora-btn-secondary small" disabled={!workerToken} on:click={() => copyWorkerField("tok", workerToken)}>
                      {workerCopiedKey === "tok" ? "✓" : $_("copy", {}, "Copy")}
                    </button>
                    <button type="button" class="plora-btn-ghost small" disabled={loadingWorkerToken} on:click={() => fetchWorkerToken(true)} title={$_("plora_worker_rotate", {}, "Rotate token")}>
                      ♻️
                    </button>
                  </div>
                </div>

                <div class="plora-worker-row">
                  <span class="plora-worker-lbl">{$_("plora_worker_cli_lbl", {}, "RunPod / Own GPU CLI")}</span>
                  <div class="plora-worker-copy">
                    <code class="cli">curl -fsSL https://raw.githubusercontent.com/alexeyvolkoff/direct/main/ai/tools/direct_lora_worker.py -o direct_lora_worker.py &amp;&amp; python3 direct_lora_worker.py --server-url {getWorkerNodeUrl()} --token {workerTokenVisible ? workerToken : "<TOKEN>"} --provider byo</code>
                    <button
                      type="button"
                      class="plora-btn-secondary small"
                      disabled={!workerToken}
                      on:click={() => copyWorkerField("cli", `curl -fsSL https://raw.githubusercontent.com/alexeyvolkoff/direct/main/ai/tools/direct_lora_worker.py -o direct_lora_worker.py && python3 direct_lora_worker.py --server-url ${getWorkerNodeUrl()} --token ${workerToken} --provider byo`)}
                    >
                      {workerCopiedKey === "cli" ? "✓" : $_("copy", {}, "Copy")}
                    </button>
                  </div>
                </div>
              </div>
            </div>
          {/if}
        {/if}

        {#if recentlyCompletedModel}
          <div class="plora-done-card" transition:fly={{ y: -8, duration: 180 }}>
            <div class="plora-done-left">
              <div class="plora-done-thumb">
                {#if thumbBlobUrls[recentlyCompletedModel.id]}
                  <img src={thumbBlobUrls[recentlyCompletedModel.id]} alt={recentlyCompletedModel.name} />
                {:else}
                  <span>🔒</span>
                {/if}
              </div>
              <div class="plora-done-info">
                <div class="plora-done-title-row">
                  <strong>🎉 {$_("plora_done_title", { name: recentlyCompletedModel.name }, `"${recentlyCompletedModel.name}" is Ready!`)}</strong>
                  <code>{recentlyCompletedModel.trigger}</code>
                </div>
                <p>{$_("plora_done_sub", {}, "Bound exclusively to your Direct DID · Ephemeral GPU & source photos permanently wiped.")}</p>
              </div>
            </div>
            <div class="plora-done-actions">
              <button type="button" class="plora-btn-primary small" on:click={() => handleUseInStudio(recentlyCompletedModel)}>
                🎨 {$_("plora_done_use_btn", {}, "Use in Studio Now")}
              </button>
              <button type="button" class="plora-btn-secondary small" on:click={() => handleDownloadModel(recentlyCompletedModel)}>
                📥 {$_("plora_done_dl_btn", {}, "Download .safetensors")}
              </button>
              <button type="button" class="plora-btn-ghost small" aria-label={$_("close", {}, "Close")} on:click={() => { recentlyCompletedModel = null; }}>
                ✕
              </button>
            </div>
          </div>
        {/if}

        {#if errorMsg}
          <div class="plora-alert is-error" role="alert">
            <span>{errorMsg}</span>
            <button type="button" on:click={() => { errorMsg = ""; }}>×</button>
          </div>
        {/if}

        {#if successMsg}
          <div class="plora-alert is-success">
            <span>{successMsg}</span>
            <button type="button" on:click={() => { successMsg = ""; }}>×</button>
          </div>
        {/if}

        {#if activeTab === "train"}
          {#if !statusData.has_did}
            <div class="plora-did-gate">
              <div class="plora-did-gate-icon">🔑</div>
              <h3>{$_("plora_signin_title", {}, "Connect your Direct DID first")}</h3>
              <p>{$_("plora_signin_desc", {}, "Your Personal LoRA is cryptographically bound to your DID so no other user can ever access it. Open Studio to create or unlock your DID in seconds.")}</p>
              <button type="button" class="plora-btn-primary" on:click={() => { dispatch("open-studio"); close(); }}>
                {$_("plora_open_studio_signin", {}, "Open Studio to Sign In")} →
              </button>
            </div>
          {:else if activeJob && ["queued", "staging", "provisioning_gpu", "training", "saving"].includes(activeJob.status)}
            <div class="plora-progress-card">
              <div class="plora-progress-top">
                <strong>✨ {$_("plora_training_in_progress", {}, "Training")} · {activeJob.name}{activeJob.gpu_name ? ` (${activeJob.gpu_name})` : ""}</strong>
                <span class="plora-progress-metrics">
                  {#if activeJob.eta_seconds > 0}
                    <span class="plora-eta-pill">⏱ {formatEta(activeJob.eta_seconds)}</span>
                  {/if}
                  <span>{activeJob.percent || 10}%</span>
                </span>
              </div>
              <div class="plora-progress-bar">
                <div class="plora-progress-fill" style="width: {Math.max(6, Math.min(100, activeJob.percent || 10))}%"></div>
              </div>
              <div class="plora-progress-body">
                {#if jobPreviewUrl && activeJob.stage === "generating_dataset"}
                  <div class="plora-ds-preview">
                    <img src={jobPreviewUrl} alt={$_("plora_ds_preview_lbl", {}, "Latest generated frame")} />
                    <span>{activeJob.dataset_preview_seq || 1}/{activeJob.dataset_total || 12}</span>
                  </div>
                {/if}
                <p class="plora-progress-stage">
                  {#if activeJob.detail}
                    {activeJob.detail}
                  {:else if activeJob.stage === "provisioning_gpu"}
                    {$_("plora_stage_gpu", {}, "Provisioning ephemeral cloud GPU (auto-wiped after completion)…")}
                  {:else if activeJob.stage === "training"}
                    {$_("plora_stage_training", {}, "Training All-Weather Krea 2 LoRA (~35 min). You can close this window — we'll notify you in the Bell inbox!")}
                  {:else if activeJob.stage === "saving"}
                    {$_("plora_stage_saving", {}, "Encrypting & binding .safetensors to your private DID vault and wiping GPU…")}
                  {:else}
                    {$_("plora_stage_staging", {}, "Stripping EXIF metadata and preparing clean training set…")}
                  {/if}
                </p>
              </div>
            </div>
          {:else}
            <div class="plora-form-grid">
              <div class="plora-field">
                <label for="plora-name">{$_("plora_name_label", {}, "Model Name")}</label>
                <input
                  id="plora-name"
                  type="text"
                  maxlength="48"
                  bind:value={charName}
                  placeholder={$_("plora_name_placeholder", {}, "e.g. Alex, My Likeness")}
                />
              </div>

              <div class="plora-field">
                <span class="plora-label">{$_("plora_class_label", {}, "Subject Class")}</span>
                <div class="plora-class-row">
                  {#each [["woman", $_("plora_class_woman", {}, "Woman")], ["man", $_("plora_class_man", {}, "Man")], ["person", $_("plora_class_person", {}, "Person")]] as [val, lbl]}
                    <button
                      type="button"
                      class="plora-chip"
                      class:active={subjectClass === val}
                      on:click={() => { subjectClass = val; }}
                    >
                      {lbl}
                    </button>
                  {/each}
                </div>
              </div>
            </div>

            <!-- 10-Selfie Dropzone -->
            <input
              bind:this={fileInputEl}
              type="file"
              accept="image/*"
              multiple
              class="plora-hidden"
              on:change={(e) => { addFiles(e.currentTarget.files); e.currentTarget.value = ""; }}
            />
            <div
              class="plora-dropzone"
              class:drag-over={isDragOver}
              on:dragover|preventDefault={() => { isDragOver = true; }}
              on:dragleave={() => { isDragOver = false; }}
              on:drop={handleDrop}
              on:click={() => fileInputEl && fileInputEl.click()}
            >
              <div class="plora-drop-head">
                <strong>📸 {$_("plora_upload_title", {}, "Upload 8–15 clear selfies")}</strong>
                <span class="plora-count-badge" class:ready={photos.length >= (statusData.min_photos || 8)}>
                  {photos.length} / {statusData.min_photos || 8}+
                </span>
              </div>
              <p>{$_("plora_upload_hint", {}, "Mix natural daylight, indoor lighting, front & 3/4 angles, and different expressions. EXIF/GPS metadata is stripped automatically.")}</p>
            </div>

            {#if photos.length > 0}
              <div class="plora-photo-grid">
                {#each photos as p (p.id)}
                  <div class="plora-photo-tile">
                    <img src={p.dataUrl} alt={p.name} />
                    <button
                      type="button"
                      class="plora-photo-rm"
                      title={$_("remove", {}, "Remove")}
                      on:click|stopPropagation={() => removePhoto(p.id)}
                    >✕</button>
                  </div>
                {/each}
              </div>
            {/if}

            <label class="plora-consent">
              <input type="checkbox" bind:checked={consentConfirmed} />
              <span>{$_("plora_consent_text", {}, "I confirm these photos are of myself (or I have explicit consent) and understand uploaded photos are deleted immediately after training.")}</span>
            </label>

            <div class="plora-cta-row">
              {#if statusData.can_train}
                <button
                  type="button"
                  class="plora-btn-primary"
                  disabled={submittingJob || photos.length < (statusData.min_photos || 8) || !consentConfirmed}
                  on:click={handleStartTraining}
                >
                  {#if submittingJob}
                    {$_("plora_starting", {}, "Starting training…")}
                  {:else}
                    🚀 {$_("plora_start_train_btn", {}, "Start Personal LoRA Training (~35 min)")}
                  {/if}
                </button>
                {#if statusData.credits > 0}
                  <span class="plora-credit-note">
                    {$_("plora_credits_avail", { count: statusData.credits }, `${statusData.credits} training credit ready`)}
                  </span>
                {/if}
              {:else if statusData.configured}
                <button
                  type="button"
                  class="plora-btn-primary"
                  disabled={startingCheckout}
                  on:click={handleStartCheckout}
                >
                  {#if startingCheckout}
                    {$_("plora_opening_checkout", {}, "Opening checkout…")}
                  {:else}
                    ✨ {$_("plora_unlock_btn", { price: `$${statusData.price_usd || 19}` }, `Unlock Personal LoRA — $${statusData.price_usd || 19} (One-Time)`)}
                  {/if}
                </button>
                <span class="plora-credit-note">
                  {$_("plora_paddle_note", {}, "One-time payment via Paddle · 20 starter renders + downloadable .safetensors")}
                </span>
              {:else}
                <div class="plora-soon-box">
                  <div class="plora-soon-row">
                    <span class="plora-soon-pill">{$_("soon", {}, "Soon")}</span>
                    <strong>{$_("plora_soon_title", {}, "1-Click Cloud LoRA Training ($19 one-time) launches Jan 2027")}</strong>
                  </div>
                  <p>{$_("plora_soon_desc", {}, "Instant ephemeral GPU training from 10 selfies opens right after our Paddle launch. Already have a .safetensors LoRA? Bind it privately to your DID in the next tab.")}</p>
                </div>
              {/if}
            </div>
          {/if}
        {:else if activeTab === "muse"}
          <!-- Decoupled Synthetic AI Muse Factory Tab -->
          {#if !statusData.has_did}
            <div class="plora-did-gate">
              <div class="plora-did-gate-icon">🔑</div>
              <h3>{$_("plora_signin_title", {}, "Connect your Direct DID first")}</h3>
              <p>{$_("plora_signin_desc", {}, "Your Personal LoRA is cryptographically bound to your DID so no other user can ever access it. Open Studio to create or unlock your DID in seconds.")}</p>
              <button type="button" class="plora-btn-primary" on:click={() => { dispatch("open-studio"); close(); }}>
                {$_("plora_open_studio_signin", {}, "Open Studio to Sign In")} →
              </button>
            </div>
          {:else if activeJob && ["queued", "staging", "provisioning_gpu", "training", "saving"].includes(activeJob.status)}
            <div class="plora-progress-card">
              <div class="plora-progress-top">
                <strong>🎭 {$_("plora_training_in_progress", {}, "Training")} · {activeJob.name}{activeJob.gpu_name ? ` (${activeJob.gpu_name})` : ""}</strong>
                <span class="plora-progress-metrics">
                  {#if activeJob.eta_seconds > 0}
                    <span class="plora-eta-pill">⏱ {formatEta(activeJob.eta_seconds)}</span>
                  {/if}
                  <span>{activeJob.percent || 5}%</span>
                </span>
              </div>
              <div class="plora-progress-bar">
                <div class="plora-progress-fill" style="width: {Math.max(5, Math.min(100, activeJob.percent || 5))}%"></div>
              </div>
              <div class="plora-progress-body">
                {#if jobPreviewUrl && activeJob.stage === "generating_dataset"}
                  <div class="plora-ds-preview">
                    <img src={jobPreviewUrl} alt={$_("plora_ds_preview_lbl", {}, "Latest generated frame")} />
                    <span>{activeJob.dataset_preview_seq || 1}/{activeJob.dataset_total || 12}</span>
                  </div>
                {/if}
                <p class="plora-progress-stage">
                  {#if activeJob.detail}
                    {activeJob.detail}
                  {:else if activeJob.stage === "generating_dataset"}
                    {$_("plora_muse_stage_ds", {}, "Generating diverse All-Weather dataset frames locked to your chosen face…")}
                  {:else if activeJob.stage === "provisioning_gpu"}
                    {$_("plora_stage_gpu", {}, "Provisioning ephemeral cloud GPU (auto-wiped after completion)…")}
                  {:else if activeJob.stage === "training"}
                    {$_("plora_stage_training", {}, "Training All-Weather Krea 2 LoRA (~30 min). You can close this window — we'll notify you in the Bell inbox!")}
                  {:else}
                    {$_("plora_stage_saving", {}, "Encrypting & binding .safetensors to your private DID vault and wiping GPU…")}
                  {/if}
                </p>
              </div>
            </div>
          {:else}
            <div class="plora-muse-intro">
              <p>{$_("plora_muse_intro", {}, "Invent an original AI character from scratch for creative studio shoots, stories, or videos — no photos needed. Cast 4 faces, pick your favorite, and we'll generate an All-Weather dataset and train a private Krea 2 LoRA automatically.")}</p>
              <div class="plora-preset-row">
                <span class="plora-preset-lbl">{$_("plora_muse_presets", {}, "Quick starters")}:</span>
                {#each MUSE_STARTER_PRESETS as preset (preset.id)}
                  <button
                    type="button"
                    class="plora-chip small"
                    on:click={() => applyMusePreset(preset)}
                  >
                    {preset.label}
                  </button>
                {/each}
              </div>
            </div>

            <div class="plora-form-grid">
              <div class="plora-field">
                <label for="plora-muse-name">{$_("plora_muse_name_label", {}, "Muse Name")}</label>
                <input
                  id="plora-muse-name"
                  type="text"
                  maxlength="48"
                  bind:value={museName}
                  placeholder={$_("plora_muse_name_ph", {}, "e.g. Kira, Sora, Elena")}
                />
              </div>

              <div class="plora-field">
                <span class="plora-label">{$_("plora_class_label", {}, "Subject Class")}</span>
                <div class="plora-class-row">
                  {#each [["woman", $_("plora_class_woman", {}, "Woman")], ["man", $_("plora_class_man", {}, "Man")], ["person", $_("plora_class_person", {}, "Person")]] as [val, lbl]}
                    <button
                      type="button"
                      class="plora-chip"
                      class:active={museSubjectClass === val}
                      on:click={() => { museSubjectClass = val; }}
                    >
                      {lbl}
                    </button>
                  {/each}
                </div>
              </div>
            </div>

            <div class="plora-field">
              <label for="plora-muse-app">{$_("plora_muse_app_label", {}, "Appearance Description (Visual Passport)")}</label>
              <textarea
                id="plora-muse-app"
                rows="3"
                maxlength="1500"
                class="plora-textarea"
                bind:value={museAppearance}
                on:input={() => { museBaseSeed = null; }}
                placeholder={$_("plora_muse_app_ph", {}, "Describe age, hair cut & color, eye color, face shape, skin tone, subtle vibe…")}
              ></textarea>
            </div>

            <div class="plora-muse-cast-bar">
              {#if statusData.can_train}
                <button
                  type="button"
                  class="plora-btn-secondary"
                  disabled={castingBusy || startingMuseTrain || museAppearance.trim().length < 12}
                  on:click={() => handleStartCast(Boolean(castSession))}
                >
                  {#if castingBusy}
                    ⏳ {$_("plora_muse_casting_progress", { done: castSession?.completed || 0, total: castSession?.total || 4 }, `Casting ${castSession?.completed || 0}/${castSession?.total || 4}…`)}
                  {:else if castSession && castSession.candidates && castSession.candidates.length > 0}
                    🎲 {$_("plora_muse_recast_btn", {}, "Cast 4 New Faces")}
                  {:else}
                    🎲 {$_("plora_muse_cast_btn", {}, "Cast 4 Faces (~1 min)")}
                  {/if}
                </button>
              {:else if statusData.configured}
                <button type="button" class="plora-btn-primary" disabled={startingCheckout} on:click={handleStartCheckout}>
                  ✨ {$_("plora_unlock_btn", { price: `$${statusData.price_usd || 19}` }, `Unlock Personal LoRA — $${statusData.price_usd || 19} (One-Time)`)}
                </button>
              {:else}
                <div class="plora-soon-box">
                  <div class="plora-soon-row">
                    <span class="plora-soon-pill">{$_("soon", {}, "Soon")}</span>
                    <strong>{$_("plora_soon_title", {}, "1-Click Cloud LoRA Training ($19 one-time) launches Jan 2027")}</strong>
                  </div>
                </div>
              {/if}

              {#if castSession && castSession.candidates && castSession.candidates.length > 0}
                <div class="plora-ds-size">
                  <span>{$_("plora_muse_ds_frames", {}, "Dataset")}:</span>
                  {#each [10, 12, 15] as n}
                    <button
                      type="button"
                      class="plora-chip small"
                      class:active={museDatasetSize === n}
                      on:click={() => { museDatasetSize = n; }}
                    >
                      {n}
                    </button>
                  {/each}
                </div>
              {/if}
            </div>

            {#if castSession}
              <div class="plora-cast-grid">
                {#each Array(castSession.total || 4) as _slot, idx}
                  {@const cand = (castSession.candidates || []).find((c) => c.index === idx)}
                  {@const blobUrl = cand ? castBlobUrls[`${castSession.cast_id}:${cand.index}`] : ""}
                  {@const isRenderingNow = castingBusy && !cand && idx === (castSession.completed || 0)}
                  <!-- svelte-ignore a11y-click-events-have-key-events -->
                  <!-- svelte-ignore a11y-no-static-element-interactions -->
                  <div
                    class="plora-cast-card"
                    class:selected={cand && selectedCandidateIdx === cand.index}
                    class:loading={!cand || !blobUrl}
                    class:rendering-now={isRenderingNow}
                    on:click={() => { if (cand) selectedCandidateIdx = cand.index; }}
                    on:dblclick={() => { if (cand && blobUrl) openCastPreview(cand.index); }}
                  >
                    {#if blobUrl}
                      <img src={blobUrl} alt={`Candidate #${idx + 1}`} />
                      <button
                        type="button"
                        class="plora-cast-zoom"
                        title={$_("plora_muse_zoom", {}, "Zoom & inspect face")}
                        aria-label={$_("plora_muse_zoom", {}, "Zoom & inspect face")}
                        on:click|stopPropagation={() => openCastPreview(cand.index)}
                      >
                        🔍
                      </button>
                      <span class="plora-cast-seed">#{idx + 1} · {cand.seed}</span>
                      {#if selectedCandidateIdx === cand.index}
                        <span class="plora-cast-check">✓</span>
                      {/if}
                    {:else}
                      <div class="plora-cast-skeleton" class:is-active={isRenderingNow}>
                        {#if isRenderingNow}
                          <span class="plora-cast-spinner" aria-hidden="true"></span>
                          <small>#{idx + 1} · Krea 2</small>
                        {:else}
                          <span class="plora-cast-pulse-dot" aria-hidden="true"></span>
                          <small>#{idx + 1}</small>
                        {/if}
                      </div>
                    {/if}
                  </div>
                {/each}
              </div>

              {#if castSession.candidates && castSession.candidates.length > 0 && statusData.can_train}
                <div class="plora-cta-row">
                  <button
                    type="button"
                    class="plora-btn-primary"
                    disabled={castingBusy || startingMuseTrain || selectedCandidateIdx < 0}
                    on:click={handleStartMuseTraining}
                  >
                    {#if startingMuseTrain}
                      {$_("plora_starting", {}, "Starting training…")}
                    {:else}
                      🚀 {$_("plora_muse_train_btn", { count: museDatasetSize }, `Generate ${museDatasetSize} All-Weather Frames & Train LoRA`)}
                    {/if}
                  </button>
                  <span class="plora-credit-note">
                    {$_("plora_muse_train_hint", {}, "Auto-builds 12 varied lighting/angle shots (~4 min) then trains on your Colab worker or Modal L40S.")}
                  </span>
                </div>
              {/if}
            {/if}
          {/if}
        {:else}
          <!-- My Private LoRAs Vault Tab -->
          <div class="plora-vault-toolbar">
            <span class="plora-vault-caption">
              🔒 {$_("plora_vault_caption", {}, "Visible and usable ONLY when signed in with your Direct DID.")}
            </span>
            {#if statusData.can_import}
              <button
                type="button"
                class="plora-btn-secondary"
                on:click={() => { showImportBox = !showImportBox; }}
              >
                {showImportBox ? $_("cancel", {}, "Cancel") : `+ ${$_("plora_import_btn", {}, "Import .safetensors")}`}
              </button>
            {/if}
          </div>

          {#if showImportBox && statusData.can_import}
            <div class="plora-import-box" transition:fly={{ y: -6, duration: 140 }}>
              <div class="plora-form-grid">
                <div class="plora-field">
                  <label for="plora-imp-file">{$_("plora_imp_file", {}, "LoRA File (.safetensors)")}</label>
                  <input
                    id="plora-imp-file"
                    type="file"
                    accept=".safetensors"
                    on:change={(e) => { importFile = (e.currentTarget.files && e.currentTarget.files[0]) || null; }}
                  />
                </div>
                <div class="plora-field">
                  <label for="plora-imp-avatar">{$_("plora_imp_avatar", {}, "Preview Avatar (optional)")}</label>
                  <input
                    id="plora-imp-avatar"
                    type="file"
                    accept="image/*"
                    on:change={(e) => { importAvatarFile = (e.currentTarget.files && e.currentTarget.files[0]) || null; }}
                  />
                </div>
                <div class="plora-field">
                  <label for="plora-imp-name">{$_("plora_name_label", {}, "Model Name")}</label>
                  <input id="plora-imp-name" type="text" bind:value={importName} placeholder="e.g. Alex" />
                </div>
                <div class="plora-field">
                  <label for="plora-imp-trig">{$_("plora_trigger_label", {}, "Trigger Word (optional)")}</label>
                  <input id="plora-imp-trig" type="text" bind:value={importTrigger} placeholder="auto-generated if blank" />
                </div>
                {#if statusData.is_owner}
                  <div class="plora-field plora-field-full">
                    <label for="plora-imp-did">{$_("plora_target_did_label", {}, "Bind to Specific User DID (optional — defaults to your own DID)")}</label>
                    <input id="plora-imp-did" type="text" bind:value={importTargetDid} placeholder="did:gun:... (leave blank for your own DID)" />
                  </div>
                {/if}
              </div>
              <div class="plora-import-actions">
                <button type="button" class="plora-btn-primary" disabled={importing || !importFile} on:click={handleImportSubmit}>
                  {importing ? $_("plora_importing", {}, "Binding to DID vault…") : $_("plora_bind_btn", {}, "Bind Privately to DID")}
                </button>
              </div>
            </div>
          {/if}

          {#if loadingStatus && (!statusData.models || statusData.models.length === 0)}
            <div class="plora-empty">{$_("loading", {}, "Loading…")}</div>
          {:else if !statusData.models || statusData.models.length === 0}
            <div class="plora-empty">
              <div class="plora-empty-icon">🔒</div>
              <p>{$_("plora_vault_empty", {}, "You don't have any private Personal LoRAs bound to this DID yet.")}</p>
            </div>
          {:else}
            <div class="plora-model-list">
              {#each statusData.models as m (m.id)}
                <div class="plora-model-card">
                  <div class="plora-model-thumb">
                    {#if thumbBlobUrls[m.id]}
                      <img src={thumbBlobUrls[m.id]} alt={m.name} />
                    {:else}
                      <span>🔒</span>
                    {/if}
                  </div>
                  <div class="plora-model-meta">
                    <div class="plora-model-title-row">
                      <strong>{m.name}</strong>
                      <span class="plora-only-you">🔒 {$_("plora_only_you", {}, "Only You")}</span>
                    </div>
                    <div class="plora-model-sub">
                      <span>{m.subject_class}</span>
                      {#if m.trigger}
                        <span>· <code>{m.trigger}</code></span>
                      {/if}
                      {#if m.file_size_bytes}
                        <span>· {formatBytes(m.file_size_bytes)}</span>
                      {/if}
                    </div>
                  </div>
                  <div class="plora-model-actions">
                    <button type="button" class="plora-btn-primary small" on:click={() => handleUseInStudio(m)}>
                      {$_("plora_use_in_studio", {}, "Use in Studio")}
                    </button>
                    <button type="button" class="plora-btn-secondary small" on:click={() => handleDownloadModel(m)}>
                      ⬇ .safetensors
                    </button>
                    {#if confirmDeleteId === m.id}
                      <button
                        type="button"
                        class="plora-btn-danger small"
                        disabled={deletingId === m.id}
                        on:click={() => handleDeleteModel(m.id)}
                      >
                        {deletingId === m.id ? "…" : $_("confirm_delete", {}, "Confirm Delete")}
                      </button>
                      <button type="button" class="plora-btn-ghost small" on:click={() => { confirmDeleteId = ""; }}>
                        {$_("cancel", {}, "Cancel")}
                      </button>
                    {:else}
                      <button type="button" class="plora-btn-ghost small" on:click={() => { confirmDeleteId = m.id; }}>
                        🗑️
                      </button>
                    {/if}
                  </div>
                </div>
              {/each}
            </div>
          {/if}
        {/if}
      </div>
    </div>

    {#if previewCandidateIdx >= 0 && castSession}
      {@const prevCand = (castSession.candidates || []).find((c) => c.index === previewCandidateIdx)}
      {@const prevUrl = prevCand ? castBlobUrls[`${castSession.cast_id}:${prevCand.index}`] : ""}
      {#if prevCand && prevUrl}
        <!-- svelte-ignore a11y-click-events-have-key-events -->
        <!-- svelte-ignore a11y-no-static-element-interactions -->
        <div
          class="plora-lightbox"
          transition:fade={{ duration: 120 }}
          on:click|stopPropagation={() => { previewCandidateIdx = -1; }}
        >
          <div class="plora-lightbox-inner" on:click|stopPropagation>
            <div class="plora-lightbox-top">
              <span class="plora-lightbox-title">#{prevCand.index + 1} · Seed {prevCand.seed}</span>
              <div class="plora-lightbox-actions">
                <button
                  type="button"
                  class="plora-btn-primary small"
                  on:click={() => { selectedCandidateIdx = prevCand.index; previewCandidateIdx = -1; }}
                >
                  {#if selectedCandidateIdx === prevCand.index}
                    ✓ {$_("plora_muse_selected_face", {}, "Selected")}
                  {:else}
                    ✓ {$_("plora_muse_select_face", {}, "Select This Face")}
                  {/if}
                </button>
                <button
                  type="button"
                  class="plora-close"
                  aria-label={$_("close", {}, "Close")}
                  on:click={() => { previewCandidateIdx = -1; }}
                >✕</button>
              </div>
            </div>

            <div class="plora-lightbox-stage">
              {#if (castSession.candidates || []).length > 1}
                <button type="button" class="plora-lightbox-nav prev" on:click={() => stepCastPreview(-1)} aria-label="Previous">‹</button>
              {/if}
              <img src={prevUrl} alt={`Candidate #${prevCand.index + 1}`} />
              {#if (castSession.candidates || []).length > 1}
                <button type="button" class="plora-lightbox-nav next" on:click={() => stepCastPreview(1)} aria-label="Next">›</button>
              {/if}
            </div>
          </div>
        </div>
      {/if}
    {/if}
  </div>
{/if}

<style>
  .plora-backdrop {
    position: fixed;
    inset: 0;
    z-index: 100040;
    background: rgba(8, 7, 15, 0.72);
    backdrop-filter: blur(8px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }
  .plora-modal {
    width: 100%;
    max-width: 680px;
    max-height: 90vh;
    display: flex;
    flex-direction: column;
    border-radius: 20px;
    overflow: hidden;
    background: #161322;
    border: 1px solid rgba(196, 184, 219, 0.18);
    color: #f3effb;
    box-shadow: 0 24px 64px rgba(0, 0, 0, 0.55);
  }
  .plora-backdrop.light-theme .plora-modal {
    background: #ffffff;
    border-color: #ddd6eb;
    color: #1e1b4b;
    box-shadow: 0 24px 64px rgba(30, 27, 75, 0.18);
  }
  .plora-header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    padding: 20px 22px 14px;
    border-bottom: 1px solid rgba(196, 184, 219, 0.12);
  }
  .plora-backdrop.light-theme .plora-header {
    border-bottom-color: #ebe5f5;
  }
  .plora-badge-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    font-weight: 700;
    padding: 3px 9px;
    border-radius: 999px;
    background: rgba(139, 92, 246, 0.18);
    color: #c4b5fd;
    margin-bottom: 6px;
  }
  .plora-backdrop.light-theme .plora-badge-pill {
    background: #f3e8ff;
    color: #6d28d9;
  }
  .plora-title-group h2 {
    margin: 0;
    font-size: 19px;
    font-weight: 700;
  }
  .plora-title-group p {
    margin: 4px 0 0;
    font-size: 13px;
    opacity: 0.78;
    line-height: 1.4;
  }
  .plora-close {
    width: 32px;
    height: 32px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.18);
    background: transparent;
    color: inherit;
    cursor: pointer;
    flex-shrink: 0;
  }
  .plora-close:hover {
    background: rgba(239, 68, 68, 0.16);
  }
  .plora-tabs {
    display: flex;
    gap: 6px;
    padding: 10px 22px;
    border-bottom: 1px solid rgba(196, 184, 219, 0.1);
  }
  .plora-backdrop.light-theme .plora-tabs {
    border-bottom-color: #ebe5f5;
  }
  .plora-tab {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 7px 14px;
    border-radius: 10px;
    border: 1px solid transparent;
    background: transparent;
    color: inherit;
    font-size: 13px;
    font-weight: 600;
    opacity: 0.72;
    cursor: pointer;
  }
  .plora-tab.active {
    opacity: 1;
    background: rgba(139, 92, 246, 0.18);
    border-color: rgba(167, 139, 250, 0.35);
    color: #e9d5ff;
  }
  .plora-backdrop.light-theme .plora-tab.active {
    background: #f3e8ff;
    border-color: #d8b4fe;
    color: #5b21b6;
  }
  .plora-tab-count {
    font-size: 11px;
    padding: 1px 6px;
    border-radius: 999px;
    background: rgba(139, 92, 246, 0.35);
  }
  .plora-body {
    padding: 16px 22px 22px;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 14px;
  }
  .plora-guarantees {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    font-size: 11.5px;
    padding: 9px 12px;
    border-radius: 12px;
    background: rgba(16, 185, 129, 0.09);
    border: 1px solid rgba(16, 185, 129, 0.22);
    color: #a7f3d0;
  }
  .plora-backdrop.light-theme .plora-guarantees {
    background: #ecfdf5;
    border-color: #a7f3d0;
    color: #065f46;
  }
  .plora-alert {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 10px 13px;
    border-radius: 11px;
    font-size: 13px;
  }
  .plora-alert.is-error {
    background: rgba(239, 68, 68, 0.14);
    border: 1px solid rgba(239, 68, 68, 0.35);
    color: #fecaca;
  }
  .plora-backdrop.light-theme .plora-alert.is-error {
    background: #fef2f2;
    border-color: #fecaca;
    color: #991b1b;
  }
  .plora-alert.is-success {
    background: rgba(16, 185, 129, 0.14);
    border: 1px solid rgba(16, 185, 129, 0.35);
    color: #a7f3d0;
  }
  .plora-backdrop.light-theme .plora-alert.is-success {
    background: #ecfdf5;
    border-color: #a7f3d0;
    color: #065f46;
  }
  .plora-alert button {
    background: transparent;
    border: none;
    color: inherit;
    font-size: 16px;
    cursor: pointer;
  }
  .plora-form-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
  }
  @media (max-width: 560px) {
    .plora-form-grid {
      grid-template-columns: 1fr;
    }
  }
  .plora-field {
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
  .plora-field-full {
    grid-column: 1 / -1;
  }
  .plora-field label,
  .plora-label {
    font-size: 12px;
    font-weight: 600;
    opacity: 0.85;
  }
  .plora-field input[type="text"] {
    padding: 9px 11px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.22);
    background: rgba(255, 255, 255, 0.05);
    color: inherit;
    font-size: 13px;
  }
  .plora-backdrop.light-theme .plora-field input[type="text"] {
    background: #f8f6fc;
    border-color: #d8cee8;
  }
  .plora-class-row {
    display: flex;
    gap: 6px;
  }
  .plora-chip {
    flex: 1;
    padding: 8px 10px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.22);
    background: rgba(255, 255, 255, 0.04);
    color: inherit;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
  }
  .plora-chip.active {
    background: rgba(139, 92, 246, 0.25);
    border-color: #a78bfa;
    color: #f3e8ff;
  }
  .plora-backdrop.light-theme .plora-chip.active {
    background: #ede9fe;
    border-color: #7c3aed;
    color: #5b21b6;
  }
  .plora-hidden {
    display: none;
  }
  .plora-dropzone {
    padding: 18px 16px;
    border-radius: 14px;
    border: 1.5px dashed rgba(167, 139, 250, 0.42);
    background: rgba(139, 92, 246, 0.06);
    cursor: pointer;
    transition: border-color 0.15s ease, background 0.15s ease;
  }
  .plora-dropzone.drag-over,
  .plora-dropzone:hover {
    border-color: #a78bfa;
    background: rgba(139, 92, 246, 0.12);
  }
  .plora-backdrop.light-theme .plora-dropzone {
    background: #faf5ff;
    border-color: #c4b5fd;
  }
  .plora-drop-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    margin-bottom: 5px;
  }
  .plora-dropzone p {
    margin: 0;
    font-size: 12.5px;
    opacity: 0.78;
    line-height: 1.4;
  }
  .plora-count-badge {
    font-size: 12px;
    font-weight: 700;
    padding: 2px 9px;
    border-radius: 999px;
    background: rgba(245, 158, 11, 0.2);
    color: #fcd34d;
  }
  .plora-count-badge.ready {
    background: rgba(16, 185, 129, 0.22);
    color: #6ee7b7;
  }
  .plora-backdrop.light-theme .plora-count-badge {
    background: #fef3c7;
    color: #92400e;
  }
  .plora-backdrop.light-theme .plora-count-badge.ready {
    background: #d1fae5;
    color: #065f46;
  }
  .plora-photo-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(72px, 1fr));
    gap: 8px;
  }
  .plora-photo-tile {
    position: relative;
    aspect-ratio: 1;
    border-radius: 10px;
    overflow: hidden;
    border: 1px solid rgba(196, 184, 219, 0.2);
  }
  .plora-photo-tile img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .plora-photo-rm {
    position: absolute;
    top: 3px;
    right: 3px;
    width: 20px;
    height: 20px;
    border-radius: 999px;
    border: none;
    background: rgba(0, 0, 0, 0.68);
    color: #ffffff;
    font-size: 11px;
    cursor: pointer;
  }
  .plora-consent {
    display: flex;
    align-items: flex-start;
    gap: 8px;
    font-size: 12px;
    line-height: 1.4;
    opacity: 0.86;
    cursor: pointer;
  }
  .plora-consent input {
    margin-top: 2px;
    accent-color: #8b5cf6;
  }
  .plora-cta-row {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .plora-credit-note {
    font-size: 12px;
    opacity: 0.72;
    text-align: center;
  }
  .plora-btn-primary {
    padding: 11px 16px;
    border-radius: 12px;
    border: none;
    background: linear-gradient(135deg, #7c3aed, #9333ea);
    color: #ffffff;
    font-size: 13.5px;
    font-weight: 700;
    cursor: pointer;
    transition: filter 0.15s ease, opacity 0.15s ease;
  }
  .plora-btn-primary:hover:not(:disabled) {
    filter: brightness(1.08);
  }
  .plora-btn-primary:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
  .plora-btn-secondary {
    padding: 8px 13px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.25);
    background: rgba(255, 255, 255, 0.06);
    color: inherit;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
  }
  .plora-backdrop.light-theme .plora-btn-secondary {
    background: #f5f3ff;
    border-color: #d8cee8;
  }
  .plora-btn-danger {
    padding: 7px 11px;
    border-radius: 9px;
    border: none;
    background: #dc2626;
    color: #ffffff;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }
  .plora-btn-ghost {
    padding: 7px 10px;
    border-radius: 9px;
    border: 1px solid transparent;
    background: transparent;
    color: inherit;
    font-size: 12.5px;
    cursor: pointer;
    opacity: 0.78;
  }
  .plora-btn-ghost:hover {
    opacity: 1;
    background: rgba(255, 255, 255, 0.08);
  }
  .small {
    padding: 6px 10px !important;
    font-size: 12px !important;
    border-radius: 9px !important;
  }
  .plora-soon-box {
    padding: 13px 15px;
    border-radius: 13px;
    background: rgba(139, 92, 246, 0.1);
    border: 1px solid rgba(167, 139, 250, 0.28);
  }
  .plora-backdrop.light-theme .plora-soon-box {
    background: #f5f3ff;
    border-color: #ddd6fe;
  }
  .plora-worker-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    padding: 9px 12px;
    border-radius: 12px;
    background: rgba(139, 92, 246, 0.09);
    border: 1px solid rgba(167, 139, 250, 0.24);
    font-size: 12px;
  }
  .plora-backdrop.light-theme .plora-worker-bar {
    background: #f5f3ff;
    border-color: #d8cee8;
  }
  .plora-worker-status {
    display: flex;
    align-items: center;
    gap: 7px;
    flex-wrap: wrap;
  }
  .plora-worker-dot {
    width: 8px;
    height: 8px;
    border-radius: 999px;
    background: #a78bfa;
    display: inline-block;
  }
  .plora-worker-dot.online {
    background: #10b981;
    box-shadow: 0 0 8px rgba(16, 185, 129, 0.7);
  }
  .plora-worker-panel {
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 12px 14px;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.035);
    border: 1px solid rgba(196, 184, 219, 0.2);
  }
  .plora-backdrop.light-theme .plora-worker-panel {
    background: #faf8ff;
    border-color: #dfd5ef;
  }
  .plora-worker-desc {
    margin: 0;
    font-size: 12px;
    line-height: 1.45;
    opacity: 0.85;
  }
  .plora-worker-actions-top {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .plora-link-btn {
    text-decoration: none;
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  .plora-worker-fields {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .plora-worker-row {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .plora-worker-lbl {
    font-size: 11px;
    font-weight: 600;
    opacity: 0.75;
  }
  .plora-worker-copy {
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .plora-worker-copy code {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    padding: 6px 9px;
    border-radius: 8px;
    font-size: 11.5px;
    background: rgba(0, 0, 0, 0.28);
    border: 1px solid rgba(196, 184, 219, 0.16);
  }
  .plora-backdrop.light-theme .plora-worker-copy code {
    background: #ffffff;
    border-color: #d8cee8;
    color: #2e1065;
  }
  .plora-soon-row {
    display: flex;
    align-items: center;
    gap: 8px;
    margin-bottom: 5px;
    font-size: 13px;
  }
  .plora-soon-pill {
    font-size: 10.5px;
    font-weight: 700;
    text-transform: uppercase;
    padding: 2px 7px;
    border-radius: 999px;
    background: #7c3aed;
    color: #ffffff;
  }
  .plora-soon-box p {
    margin: 0;
    font-size: 12.5px;
    opacity: 0.8;
    line-height: 1.4;
  }
  .plora-did-gate,
  .plora-empty {
    text-align: center;
    padding: 24px 16px;
    border-radius: 14px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(196, 184, 219, 0.12);
  }
  .plora-backdrop.light-theme .plora-did-gate,
  .plora-backdrop.light-theme .plora-empty {
    background: #f8f6fc;
    border-color: #ebe5f5;
  }
  .plora-did-gate-icon,
  .plora-empty-icon {
    font-size: 28px;
    margin-bottom: 8px;
  }
  .plora-did-gate h3 {
    margin: 0 0 6px;
    font-size: 16px;
  }
  .plora-did-gate p,
  .plora-empty p {
    margin: 0 auto 14px;
    max-width: 440px;
    font-size: 13px;
    opacity: 0.8;
  }
  .plora-progress-card {
    padding: 16px;
    border-radius: 14px;
    background: rgba(139, 92, 246, 0.1);
    border: 1px solid rgba(167, 139, 250, 0.3);
  }
  .plora-progress-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    font-size: 13.5px;
    margin-bottom: 8px;
    flex-wrap: wrap;
  }
  .plora-progress-metrics {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-weight: 700;
  }
  .plora-eta-pill {
    font-size: 11.5px;
    font-weight: 600;
    padding: 2px 8px;
    border-radius: 999px;
    background: rgba(124, 58, 237, 0.24);
    color: #ddd6fe;
  }
  .plora-backdrop.light-theme .plora-eta-pill {
    background: #ede9fe;
    color: #5b21b6;
  }
  .plora-progress-body {
    display: flex;
    align-items: center;
    gap: 12px;
    margin-top: 10px;
  }
  .plora-ds-preview {
    position: relative;
    width: 62px;
    height: 78px;
    border-radius: 10px;
    overflow: hidden;
    flex-shrink: 0;
    border: 1px solid rgba(167, 139, 250, 0.45);
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.25);
  }
  .plora-ds-preview img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .plora-ds-preview span {
    position: absolute;
    right: 3px;
    bottom: 3px;
    font-size: 9.5px;
    font-weight: 700;
    padding: 1px 5px;
    border-radius: 5px;
    background: rgba(10, 8, 18, 0.78);
    color: #f3e8ff;
  }
  .plora-progress-body .plora-progress-stage {
    margin: 0;
  }
  .plora-progress-bar {
    height: 8px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.12);
    overflow: hidden;
  }
  .plora-progress-fill {
    height: 100%;
    background: linear-gradient(90deg, #7c3aed, #ec4899);
    transition: width 0.35s ease;
  }
  .plora-progress-stage {
    margin: 10px 0 0;
    font-size: 12.5px;
    opacity: 0.84;
  }
  .plora-vault-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }
  .plora-vault-caption {
    font-size: 12.5px;
    opacity: 0.8;
  }
  .plora-import-box {
    padding: 14px;
    border-radius: 14px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(196, 184, 219, 0.18);
    display: flex;
    flex-direction: column;
    gap: 12px;
  }
  .plora-backdrop.light-theme .plora-import-box {
    background: #f8f6fc;
    border-color: #ddd6eb;
  }
  .plora-import-actions {
    display: flex;
    justify-content: flex-end;
  }
  .plora-model-list {
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .plora-model-card {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 11px 12px;
    border-radius: 14px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(196, 184, 219, 0.16);
    flex-wrap: wrap;
  }
  .plora-backdrop.light-theme .plora-model-card {
    background: #faf9fd;
    border-color: #e4ddf0;
  }
  .plora-model-thumb {
    width: 48px;
    height: 48px;
    border-radius: 11px;
    overflow: hidden;
    background: rgba(139, 92, 246, 0.16);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 20px;
    flex-shrink: 0;
  }
  .plora-model-thumb img {
    width: 100%;
    height: 100%;
    object-fit: cover;
  }
  .plora-model-meta {
    flex: 1;
    min-width: 150px;
  }
  .plora-model-title-row {
    display: flex;
    align-items: center;
    gap: 7px;
    flex-wrap: wrap;
  }
  .plora-only-you {
    font-size: 10.5px;
    font-weight: 700;
    padding: 2px 7px;
    border-radius: 999px;
    background: rgba(16, 185, 129, 0.18);
    color: #6ee7b7;
  }
  .plora-backdrop.light-theme .plora-only-you {
    background: #d1fae5;
    color: #065f46;
  }
  .plora-model-sub {
    margin-top: 3px;
    font-size: 12px;
    opacity: 0.72;
  }
  .plora-model-sub code {
    font-size: 11px;
    padding: 1px 5px;
    border-radius: 5px;
    background: rgba(139, 92, 246, 0.15);
  }
  .plora-model-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  /* Synthetic AI Muse Factory */
  .plora-muse-intro {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .plora-muse-intro p {
    margin: 0;
    font-size: 12.5px;
    line-height: 1.45;
    opacity: 0.84;
  }
  .plora-preset-row {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .plora-preset-lbl {
    font-size: 11.5px;
    font-weight: 600;
    opacity: 0.72;
  }
  .plora-chip.small {
    padding: 4px 10px;
    font-size: 11.5px;
  }
  .plora-textarea {
    width: 100%;
    box-sizing: border-box;
    padding: 9px 11px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.22);
    background: rgba(255, 255, 255, 0.05);
    color: inherit;
    font: inherit;
    font-size: 12.5px;
    line-height: 1.45;
    resize: vertical;
  }
  .plora-backdrop.light-theme .plora-textarea {
    background: #ffffff;
    border-color: #d8cee8;
    color: #1f1633;
  }
  .plora-muse-cast-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }
  .plora-ds-size {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    opacity: 0.85;
  }
  .plora-cast-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 10px;
  }
  @media (max-width: 640px) {
    .plora-cast-grid {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }
  .plora-cast-card {
    position: relative;
    aspect-ratio: 3 / 4;
    border-radius: 12px;
    overflow: hidden;
    padding: 0;
    border: 2px solid rgba(196, 184, 219, 0.2);
    background: rgba(255, 255, 255, 0.04);
    cursor: pointer;
    transition: transform 0.14s ease, border-color 0.14s ease, box-shadow 0.14s ease;
    color: inherit;
  }
  .plora-backdrop.light-theme .plora-cast-card {
    background: #f5f2fb;
    border-color: #dfd5ef;
  }
  .plora-cast-card:hover:not(.loading) {
    transform: translateY(-2px);
    border-color: rgba(167, 139, 250, 0.65);
  }
  .plora-cast-zoom {
    position: absolute;
    top: 7px;
    left: 7px;
    width: 28px;
    height: 28px;
    border-radius: 999px;
    border: 1px solid rgba(255, 255, 255, 0.22);
    background: rgba(12, 10, 22, 0.72);
    color: #ffffff;
    font-size: 13px;
    display: flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    backdrop-filter: blur(4px);
    transition: transform 0.14s ease, background 0.14s ease;
    padding: 0;
  }
  .plora-cast-zoom:hover {
    transform: scale(1.1);
    background: rgba(124, 58, 237, 0.9);
  }
  .plora-lightbox {
    position: fixed;
    inset: 0;
    z-index: 20;
    background: rgba(8, 7, 15, 0.86);
    backdrop-filter: blur(8px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 18px;
  }
  .plora-lightbox-inner {
    display: flex;
    flex-direction: column;
    gap: 12px;
    max-width: min(92vw, 760px);
    max-height: 92vh;
    padding: 14px;
    border-radius: 18px;
    background: #171422;
    border: 1px solid rgba(196, 184, 219, 0.24);
    box-shadow: 0 24px 70px rgba(0, 0, 0, 0.6);
  }
  .plora-backdrop.light-theme .plora-lightbox-inner {
    background: #ffffff;
    border-color: #dfd5ef;
    color: #1f1633;
  }
  .plora-lightbox-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  .plora-lightbox-title {
    font-size: 13.5px;
    font-weight: 700;
    opacity: 0.9;
  }
  .plora-lightbox-actions {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .plora-lightbox-stage {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .plora-lightbox-stage img {
    display: block;
    max-width: 100%;
    max-height: 76vh;
    width: auto;
    height: auto;
    border-radius: 12px;
    object-fit: contain;
  }
  .plora-lightbox-nav {
    position: absolute;
    top: 50%;
    transform: translateY(-50%);
    width: 38px;
    height: 38px;
    border-radius: 999px;
    border: 1px solid rgba(255, 255, 255, 0.25);
    background: rgba(12, 10, 22, 0.72);
    color: #ffffff;
    font-size: 24px;
    line-height: 1;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    backdrop-filter: blur(4px);
    transition: background 0.14s ease, transform 0.14s ease;
  }
  .plora-lightbox-nav:hover {
    background: rgba(124, 58, 237, 0.9);
  }
  .plora-lightbox-nav.prev { left: 10px; }
  .plora-lightbox-nav.next { right: 10px; }
  .plora-cast-card.selected {
    border-color: #a855f7;
    box-shadow: 0 0 0 3px rgba(168, 85, 247, 0.3);
  }
  .plora-cast-card img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .plora-cast-seed {
    position: absolute;
    left: 6px;
    bottom: 6px;
    font-size: 10.5px;
    font-weight: 600;
    padding: 2px 6px;
    border-radius: 6px;
    background: rgba(10, 8, 18, 0.72);
    color: #ede9fe;
    backdrop-filter: blur(4px);
  }
  .plora-cast-check {
    position: absolute;
    top: 7px;
    right: 7px;
    width: 24px;
    height: 24px;
    border-radius: 999px;
    background: #9333ea;
    color: #ffffff;
    font-weight: 700;
    font-size: 13px;
    display: flex;
    align-items: center;
    justify-content: center;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
  }
  .plora-cast-card.loading {
    cursor: default;
  }
  .plora-cast-card.rendering-now {
    border-color: rgba(168, 85, 247, 0.72);
    box-shadow: 0 0 18px rgba(168, 85, 247, 0.24);
  }
  .plora-cast-skeleton {
    position: relative;
    width: 100%;
    height: 100%;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 8px;
    font-size: 12px;
    font-weight: 600;
    color: rgba(233, 213, 255, 0.78);
    overflow: hidden;
    background: linear-gradient(
      110deg,
      rgba(139, 92, 246, 0.06) 25%,
      rgba(192, 132, 252, 0.18) 50%,
      rgba(139, 92, 246, 0.06) 75%
    );
    background-size: 240% 100%;
    animation: ploraCastShimmer 1.8s ease-in-out infinite;
  }
  .plora-backdrop.light-theme .plora-cast-skeleton {
    color: #5b21b6;
    background: linear-gradient(
      110deg,
      #f3eefc 25%,
      #e6dafc 50%,
      #f3eefc 75%
    );
    background-size: 240% 100%;
  }
  .plora-cast-skeleton.is-active {
    background-size: 200% 100%;
    animation: ploraCastShimmer 1.25s ease-in-out infinite;
  }
  .plora-cast-spinner {
    width: 24px;
    height: 24px;
    border-radius: 999px;
    border: 2.5px solid rgba(168, 85, 247, 0.28);
    border-top-color: #c084fc;
    animation: ploraCastSpin 0.85s linear infinite;
  }
  .plora-backdrop.light-theme .plora-cast-spinner {
    border-color: rgba(124, 58, 237, 0.2);
    border-top-color: #7c3aed;
  }
  .plora-cast-pulse-dot {
    width: 10px;
    height: 10px;
    border-radius: 999px;
    background: rgba(167, 139, 250, 0.55);
    animation: ploraCastPulse 1.6s ease-in-out infinite;
  }
  .plora-done-card {
    display: flex;
    flex-direction: column;
    gap: 12px;
    padding: 14px 16px;
    border-radius: 14px;
    background: linear-gradient(135deg, rgba(16, 185, 129, 0.16), rgba(124, 58, 237, 0.16));
    border: 1px solid rgba(52, 211, 153, 0.45);
    box-shadow: 0 8px 24px rgba(16, 185, 129, 0.12);
  }
  .plora-backdrop.light-theme .plora-done-card {
    background: linear-gradient(135deg, #ecfdf5, #f5f0ff);
    border-color: #6ee7b7;
    color: #1f1633;
  }
  .plora-done-left {
    display: flex;
    align-items: center;
    gap: 12px;
  }
  .plora-done-thumb {
    width: 54px;
    height: 54px;
    border-radius: 12px;
    overflow: hidden;
    flex-shrink: 0;
    background: rgba(124, 58, 237, 0.2);
    border: 2px solid rgba(52, 211, 153, 0.55);
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 22px;
  }
  .plora-done-thumb img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .plora-done-info {
    flex: 1;
    min-width: 0;
  }
  .plora-done-title-row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    font-size: 14px;
  }
  .plora-done-title-row code {
    font-size: 11px;
    padding: 2px 6px;
    border-radius: 6px;
    background: rgba(124, 58, 237, 0.22);
  }
  .plora-done-info p {
    margin: 4px 0 0;
    font-size: 12px;
    opacity: 0.84;
    line-height: 1.4;
  }
  .plora-done-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  @keyframes ploraCastShimmer {
    0% { background-position: 100% 0; }
    100% { background-position: -100% 0; }
  }
  @keyframes ploraCastSpin {
    to { transform: rotate(360deg); }
  }
  @keyframes ploraCastPulse {
    0%, 100% { transform: scale(0.85); opacity: 0.45; }
    50% { transform: scale(1.25); opacity: 0.95; }
  }
</style>
