<script>
  import { onMount, onDestroy, createEventDispatcher } from "svelte";
  import { fade, fly } from "svelte/transition";
  import { _ } from "../lib/i18n/index.js";
  import { aiNodeStore, aiOnmychatHeaders } from "../lib/ai-node.js";

  export let httpDrive = null;
  export let omdKey = "";
  export let isDarkTheme = true;

  const dispatch = createEventDispatcher();

  let loading = true;
  let errorMsg = "";
  let toastMsg = "";
  let toastTimer = null;

  let statusData = {
    enabled: false,
    configured: false,
    has_did: false,
    is_owner: false,
    entitlement: { active: false, tier: "none", muses_limit: 0, renders_limit: 0, renders_used: 0, renders_remaining: 0 },
    plans: [],
    curated_muses: [],
    personal_loras: [],
    ambassadors: [],
  };

  let selectedAmbId = "";
  let showCreateForm = false;
  let showChannelsDrawer = false;
  let showBrandKitDrawer = false;

  // Create form state
  let cName = "";
  let cMuseId = "muse_freya";
  let cPersonalLoraId = "";
  let cVisualPassport = "";
  let cBrandName = "";
  let cProductSummary = "";
  let cBrandVoice = "editorial";
  let cCtaUrl = "";
  let cHashtags = "";
  let cLanguage = "en";
  let cPlatforms = ["x", "instagram"];
  let cProductImgB64 = "";
  let creating = false;

  // Edit brand kit & channels state
  let eBrandName = "";
  let eProductSummary = "";
  let eBrandVoice = "editorial";
  let eCtaUrl = "";
  let eHashtags = "";
  let eLanguage = "en";
  let eCadence = "3x_week";
  let eProductImgB64 = null; // null = unchanged, "" = clear, "data:..." = replace
  let savingKit = false;

  let chTgToken = "";
  let chTgChatId = "";
  let chXHandle = "";
  let chXApiKey = "";
  let chXApiSecret = "";
  let chXAccessToken = "";
  let chXAccessSecret = "";
  let chWebhookUrl = "";
  let chWebhookSecret = "";
  let savingChannels = false;

  // Planner & drafts state
  let planTopic = "";
  let planCount = 3;
  let planning = false;
  let shootingDraftId = "";
  let shootingPack = false;
  let shootPackProgress = { done: 0, total: 0 };
  let publishingDraftId = "";
  let editingDraftId = "";
  let editCaption = "";
  let editPrompt = "";
  let confirmDeleteAmbId = "";
  let confirmDeleteDraftId = "";
  let checkoutBusy = "";

  // Blob cache for tenant-private media
  let mediaBlobs = {};

  $: selectedAmb = (statusData.ambassadors || []).find((a) => a.id === selectedAmbId) || (statusData.ambassadors || [])[0] || null;
  $: plannedDrafts = (selectedAmb?.drafts || []).filter((d) => d && d.status === "planned");

  $: if (selectedAmb) {
    hydrateAmbMedia(selectedAmb);
  }
  $: if (statusData.personal_loras && statusData.personal_loras.length) {
    for (const pl of statusData.personal_loras) {
      if (pl && pl.image_url) loadPrivateImage(pl.image_url);
    }
  }

  function showToast(msg) {
    toastMsg = msg;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { toastMsg = ""; }, 3500);
  }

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

  function revokeMediaBlobs() {
    for (const u of Object.values(mediaBlobs)) {
      try { URL.revokeObjectURL(u); } catch (_) {}
    }
    mediaBlobs = {};
  }

  async function loadPrivateImage(urlPath) {
    if (!urlPath || mediaBlobs[urlPath]) return;
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(urlPath, { method: "GET", headers: buildHeaders(false) });
      if (res && res.ok) {
        const blob = await res.blob();
        mediaBlobs = { ...mediaBlobs, [urlPath]: URL.createObjectURL(blob) };
      }
    } catch (_) {}
  }

  function hydrateAmbMedia(amb) {
    if (!amb) return;
    if (amb.product_image_url) loadPrivateImage(amb.product_image_url);
    for (const d of amb.drafts || []) {
      if (d && d.image_url) loadPrivateImage(d.image_url);
    }
  }

  function syncEditFields(amb) {
    if (!amb) return;
    eBrandName = amb.brand_name || "";
    eProductSummary = amb.product_summary || "";
    eBrandVoice = amb.brand_voice || "editorial";
    eCtaUrl = amb.cta_url || "";
    eHashtags = amb.hashtags || "";
    eLanguage = amb.language || "en";
    eCadence = amb.cadence || "3x_week";
    eProductImgB64 = null;
    chTgChatId = amb.channels?.telegram?.chat_id || "";
    chTgToken = "";
    chXHandle = amb.channels?.x?.handle || "";
    chXApiKey = "";
    chXApiSecret = "";
    chXAccessToken = "";
    chXAccessSecret = "";
    chWebhookUrl = "";
    chWebhookSecret = "";
  }

  async function refreshStatus() {
    loading = true;
    errorMsg = "";
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn("/ambassador/status", { method: "GET", headers: buildHeaders(false) });
      if (!res || !res.ok) throw new Error(`HTTP ${res ? res.status : "ERR"}`);
      const data = await res.json();
      statusData = { ...statusData, ...data };
      if (!selectedAmbId && data.ambassadors && data.ambassadors.length > 0) {
        selectedAmbId = data.ambassadors[0].id;
      }
      const cur = (data.ambassadors || []).find((a) => a.id === selectedAmbId) || (data.ambassadors || [])[0];
      if (cur) syncEditFields(cur);
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      loading = false;
    }
  }

  function replaceAmbInState(amb) {
    if (!amb || !amb.id) return;
    const list = [...(statusData.ambassadors || [])];
    const idx = list.findIndex((a) => a.id === amb.id);
    if (idx >= 0) list[idx] = amb;
    else list.unshift(amb);
    statusData = { ...statusData, ambassadors: list };
    selectedAmbId = amb.id;
    hydrateAmbMedia(amb);
  }

  async function fileToResizedJpeg(file) {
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
            const s = maxSide / Math.max(w, h);
            w = Math.max(1, Math.round(w * s));
            h = Math.max(1, Math.round(h * s));
          }
          const canvas = document.createElement("canvas");
          canvas.width = w;
          canvas.height = h;
          canvas.getContext("2d").drawImage(img, 0, 0, w, h);
          resolve(canvas.toDataURL("image/jpeg", 0.9));
        };
        img.src = String(reader.result || "");
      };
      reader.readAsDataURL(file);
    });
  }

  function togglePlatform(plat) {
    if (cPlatforms.includes(plat)) {
      if (cPlatforms.length > 1) cPlatforms = cPlatforms.filter((p) => p !== plat);
    } else {
      cPlatforms = [...cPlatforms, plat];
    }
  }

  async function handleCreateAmbassador() {
    errorMsg = "";
    if (!cBrandName.trim()) {
      errorMsg = $_("amb_err_brand_required", {}, "Please enter your Brand or Product Name.");
      return;
    }
    creating = true;
    try {
      const chosenMuse = (statusData.curated_muses || []).find((m) => m.id === cMuseId);
      const fetchFn = getFetchFn();
      const res = await fetchFn("/ambassador/create", {
        method: "POST",
        headers: buildHeaders(true),
        body: JSON.stringify({
          name: cName.trim() || (chosenMuse ? chosenMuse.name : "Brand Muse"),
          muse_id: cMuseId,
          personal_lora_id: cPersonalLoraId,
          visual_passport: cVisualPassport.trim(),
          brand_name: cBrandName.trim(),
          product_summary: cProductSummary.trim(),
          brand_voice: cBrandVoice,
          cta_url: cCtaUrl.trim(),
          hashtags: cHashtags.trim(),
          language: cLanguage,
          platforms: cPlatforms,
          product_image_b64: cProductImgB64,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      replaceAmbInState(data.ambassador);
      syncEditFields(data.ambassador);
      showCreateForm = false;
      cName = "";
      cBrandName = "";
      cProductSummary = "";
      cCtaUrl = "";
      cHashtags = "";
      cProductImgB64 = "";
      showToast($_("amb_created_toast", {}, "Brand Ambassador created! Click 'Plan Campaign' to generate posts."));
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      creating = false;
    }
  }

  async function handleSaveBrandKit() {
    if (!selectedAmb) return;
    savingKit = true;
    errorMsg = "";
    try {
      const body = {
        brand_name: eBrandName.trim(),
        product_summary: eProductSummary.trim(),
        brand_voice: eBrandVoice,
        cta_url: eCtaUrl.trim(),
        hashtags: eHashtags.trim(),
        language: eLanguage,
        cadence: eCadence,
      };
      if (eProductImgB64 !== null) body.product_image_b64 = eProductImgB64;
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/ambassador/${encodeURIComponent(selectedAmb.id)}`, {
        method: "PUT",
        headers: buildHeaders(true),
        body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      replaceAmbInState(data.ambassador);
      eProductImgB64 = null;
      showBrandKitDrawer = false;
      showToast($_("saved_successfully", {}, "Saved"));
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      savingKit = false;
    }
  }

  async function handleSaveChannels() {
    if (!selectedAmb) return;
    savingChannels = true;
    errorMsg = "";
    try {
      const channels = {};
      if (chTgToken.trim() || chTgChatId.trim()) {
        channels.telegram = {
          ...(chTgToken.trim() ? { bot_token: chTgToken.trim() } : {}),
          chat_id: chTgChatId.trim(),
        };
      }
      if (chXHandle.trim() || chXApiKey.trim() || chXApiSecret.trim() || chXAccessToken.trim() || chXAccessSecret.trim()) {
        channels.x = {
          handle: chXHandle.trim(),
          ...(chXApiKey.trim() ? { api_key: chXApiKey.trim() } : {}),
          ...(chXApiSecret.trim() ? { api_secret: chXApiSecret.trim() } : {}),
          ...(chXAccessToken.trim() ? { access_token: chXAccessToken.trim() } : {}),
          ...(chXAccessSecret.trim() ? { access_secret: chXAccessSecret.trim() } : {}),
        };
      }
      if (chWebhookUrl.trim() || chWebhookSecret.trim()) {
        channels.webhook = {
          ...(chWebhookUrl.trim() ? { url: chWebhookUrl.trim() } : {}),
          ...(chWebhookSecret.trim() ? { secret: chWebhookSecret.trim() } : {}),
        };
      }
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/ambassador/${encodeURIComponent(selectedAmb.id)}`, {
        method: "PUT",
        headers: buildHeaders(true),
        body: JSON.stringify({ channels }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      replaceAmbInState(data.ambassador);
      syncEditFields(data.ambassador);
      showChannelsDrawer = false;
      showToast($_("amb_channels_saved", {}, "Publishing channels saved securely."));
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      savingChannels = false;
    }
  }

  async function toggleAutopilot() {
    if (!selectedAmb) return;
    errorMsg = "";
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/ambassador/${encodeURIComponent(selectedAmb.id)}`, {
        method: "PUT",
        headers: buildHeaders(true),
        body: JSON.stringify({ autopilot_enabled: !selectedAmb.autopilot_enabled }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      replaceAmbInState(data.ambassador);
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    }
  }

  async function handlePlanCampaign(silentToast = false) {
    if (!selectedAmb) return false;
    planning = true;
    errorMsg = "";
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/ambassador/${encodeURIComponent(selectedAmb.id)}/plan`, {
        method: "POST",
        headers: buildHeaders(true),
        body: JSON.stringify({ count: Number(planCount || 3), topic_hint: planTopic.trim() }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      replaceAmbInState(data.ambassador);
      planTopic = "";
      if (!silentToast) {
        showToast($_("amb_planned_toast", { count: data.added || 3 }, `AI Art Director planned ${data.added || 3} campaign posts!`));
      }
      return true;
    } catch (err) {
      errorMsg = String((err && err.message) || err);
      return false;
    } finally {
      planning = false;
    }
  }

  async function handlePlanAndShoot() {
    if (!selectedAmb || planning || shootingPack) return;
    const ok = await handlePlanCampaign(true);
    if (ok) {
      await handleShootAllPlanned();
    }
  }

  async function handleShootDraft(draft) {
    if (!selectedAmb || !draft) return;
    shootingDraftId = draft.id;
    errorMsg = "";
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/ambassador/${encodeURIComponent(selectedAmb.id)}/drafts/${encodeURIComponent(draft.id)}/shoot`, {
        method: "POST",
        headers: buildHeaders(true),
        body: "{}",
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      // Bust cached blob url for reshoot
      if (draft.image_url && mediaBlobs[draft.image_url]) {
        try { URL.revokeObjectURL(mediaBlobs[draft.image_url]); } catch (_) {}
        const nextB = { ...mediaBlobs };
        delete nextB[draft.image_url];
        mediaBlobs = nextB;
      }
      replaceAmbInState(data.ambassador);
      showToast($_("amb_shot_ready", {}, "Campaign photo rendered! Review and approve to publish."));
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      shootingDraftId = "";
    }
  }

  async function handleShootAllPlanned() {
    if (!selectedAmb || shootingPack || shootingDraftId) return;
    const queue = (selectedAmb.drafts || []).filter((d) => d && d.status === "planned");
    if (!queue.length) return;
    shootingPack = true;
    shootPackProgress = { done: 0, total: queue.length };
    errorMsg = "";
    try {
      for (const draft of queue) {
        if (!shootingPack) break;
        await handleShootDraft(draft);
        shootPackProgress = { done: shootPackProgress.done + 1, total: queue.length };
        if (errorMsg) break;
      }
    } finally {
      shootingPack = false;
    }
  }

  async function handleScheduleDraft(draft, hoursAhead = 1) {
    if (!selectedAmb || !draft) return;
    errorMsg = "";
    try {
      const ts = Math.floor(Date.now() / 1000) + hoursAhead * 3600;
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/ambassador/${encodeURIComponent(selectedAmb.id)}/drafts/${encodeURIComponent(draft.id)}`, {
        method: "PUT",
        headers: buildHeaders(true),
        body: JSON.stringify({ status: "scheduled", scheduled_for: ts }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      replaceAmbInState(data.ambassador);
      showToast($_("amb_scheduled_toast", {}, "Post approved & scheduled for autopilot!"));
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    }
  }

  async function handlePublishNow(draft, channelOverride = "") {
    if (!selectedAmb || !draft) return;
    publishingDraftId = draft.id;
    errorMsg = "";
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/ambassador/${encodeURIComponent(selectedAmb.id)}/drafts/${encodeURIComponent(draft.id)}/publish`, {
        method: "POST",
        headers: buildHeaders(true),
        body: JSON.stringify({ channel: channelOverride || draft.platform }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      if (data.ambassador) replaceAmbInState(data.ambassador);
      showToast($_("amb_published_toast", {}, "Published live!"));
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      publishingDraftId = "";
    }
  }

  async function handleSaveDraftEdit(draft) {
    if (!selectedAmb || !draft) return;
    errorMsg = "";
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/ambassador/${encodeURIComponent(selectedAmb.id)}/drafts/${encodeURIComponent(draft.id)}`, {
        method: "PUT",
        headers: buildHeaders(true),
        body: JSON.stringify({ caption: editCaption, shot_prompt: editPrompt }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      replaceAmbInState(data.ambassador);
      editingDraftId = "";
      showToast($_("saved_successfully", {}, "Saved"));
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    }
  }

  async function handleDeleteDraft(draftId) {
    if (!selectedAmb) return;
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/ambassador/${encodeURIComponent(selectedAmb.id)}/drafts/${encodeURIComponent(draftId)}`, {
        method: "DELETE",
        headers: buildHeaders(false),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ambassador) replaceAmbInState(data.ambassador);
      confirmDeleteDraftId = "";
    } catch (_) {}
  }

  async function handleDeleteAmb(ambId) {
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn(`/ambassador/${encodeURIComponent(ambId)}`, {
        method: "DELETE",
        headers: buildHeaders(false),
      });
      if (res && res.ok) {
        confirmDeleteAmbId = "";
        selectedAmbId = "";
        await refreshStatus();
      }
    } catch (_) {}
  }

  async function handleCopyAndDownload(draft) {
    try {
      if (navigator.clipboard && draft.caption) {
        await navigator.clipboard.writeText(draft.caption);
      }
      if (draft.image_url && mediaBlobs[draft.image_url]) {
        const a = document.createElement("a");
        a.href = mediaBlobs[draft.image_url];
        a.download = `${(selectedAmb?.brand_name || "campaign").toLowerCase().replace(/[^a-z0-9]+/g, "_")}_${draft.id}.jpg`;
        document.body.appendChild(a);
        a.click();
        a.remove();
      }
      showToast($_("amb_copied_pack", {}, "Caption copied & photo downloaded!"));
    } catch (_) {}
  }

  async function handleUpgradePlan(planId) {
    checkoutBusy = planId;
    errorMsg = "";
    try {
      const fetchFn = getFetchFn();
      const res = await fetchFn("/paddle/checkout", {
        method: "POST",
        headers: buildHeaders(true),
        body: JSON.stringify({ plan_id: planId }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.checkout_url) {
        window.open(data.checkout_url, "_blank", "noopener,noreferrer");
        showToast($_("amb_checkout_opened", {}, "Checkout opened in a new tab. Subscription activates automatically after payment."));
      } else {
        errorMsg = data.detail || data.error || $_("plora_checkout_unavailable", {}, "Checkout is not active yet.");
      }
    } catch (err) {
      errorMsg = String((err && err.message) || err);
    } finally {
      checkoutBusy = "";
    }
  }

  onMount(() => {
    refreshStatus();
  });

  onDestroy(() => {
    if (toastTimer) clearTimeout(toastTimer);
    revokeMediaBlobs();
  });
</script>

<div class="amb-root {isDarkTheme ? 'dark-theme' : 'light-theme'}">
  <!-- Top Hero & Plan Status -->
  <section class="amb-top-bar">
    <div class="amb-top-left">
      <div class="amb-kicker">📣 {$_("amb_kicker", {}, "AI Brand Ambassador Autopilot")}</div>
      <h1>{$_("amb_title", {}, "Your Synthetic Brand Muse on Autopilot")}</h1>
      <p>{$_("amb_subtitle", {}, "Create a 100% synthetic, legally clean brand ambassador — AI Art Director plans, shoots Krea 2 campaigns with your product, and publishes on schedule.")}</p>
    </div>

    <div class="amb-top-right">
      {#if statusData.is_owner}
        <span class="amb-plan-pill is-active">👑 {$_("amb_owner_tier", {}, "Node Owner · Unlimited")}</span>
      {:else if statusData.entitlement?.active}
        <span class="amb-plan-pill is-active">
          ✨ {statusData.entitlement.tier === "studio" ? "Brand Studio" : "Starter"} · {statusData.entitlement.renders_remaining}/{statusData.entitlement.renders_limit} {$_("amb_renders_left", {}, "shots left")}
        </span>
      {:else if statusData.configured}
        <div class="amb-plan-cta-group">
          <button type="button" class="amb-btn-primary small" disabled={checkoutBusy === "ambassador_starter"} on:click={() => handleUpgradePlan("ambassador_starter")}>
            {$_("amb_starter_btn", {}, "Starter · $29/mo")}
          </button>
          <button type="button" class="amb-btn-secondary small" disabled={checkoutBusy === "ambassador_studio"} on:click={() => handleUpgradePlan("ambassador_studio")}>
            {$_("amb_studio_btn", {}, "Brand Studio · $79/mo")}
          </button>
        </div>
      {:else}
        <span class="amb-plan-pill">🗓️ {$_("amb_soon_pill", {}, "Starter $29/mo · Studio $79/mo (Jan 2027)")}</span>
      {/if}

      <button type="button" class="amb-btn-primary" on:click={() => { showCreateForm = !showCreateForm; }}>
        {showCreateForm ? $_("cancel", {}, "Cancel") : `+ ${$_("amb_new_btn", {}, "New Brand Muse")}`}
      </button>
    </div>
  </section>

  {#if errorMsg}
    <div class="amb-alert is-error" role="alert">
      <span>{errorMsg}</span>
      <button type="button" on:click={() => { errorMsg = ""; }}>×</button>
    </div>
  {/if}

  {#if toastMsg}
    <div class="amb-toast" transition:fade={{ duration: 150 }}>{toastMsg}</div>
  {/if}

  <!-- Create Ambassador Wizard -->
  {#if showCreateForm}
    <section class="amb-card amb-create-panel" transition:fly={{ y: -10, duration: 180 }}>
      <h2>✨ {$_("amb_create_title", {}, "Launch a New Brand Ambassador")}</h2>
      <div class="amb-grid-2">
        <div class="amb-field">
          <label for="amb-c-brand">{$_("amb_brand_name", {}, "Brand / Product Name")} *</label>
          <input id="amb-c-brand" type="text" bind:value={cBrandName} placeholder="e.g. Solis Specialty Coffee" />
        </div>
        <div class="amb-field">
          <label for="amb-c-name">{$_("amb_muse_name", {}, "Ambassador Name")}</label>
          <input id="amb-c-name" type="text" bind:value={cName} placeholder="e.g. Freya from Solis" />
        </div>

        <div class="amb-field amb-span-2">
          <span class="amb-label">{$_("amb_pick_muse", {}, "Choose Synthetic Muse (100% Commercial-Safe)")}</span>
          <div class="amb-muse-grid">
            {#each statusData.curated_muses as m (m.id)}
              <button
                type="button"
                class="amb-muse-tile"
                class:active={cMuseId === m.id && !cPersonalLoraId}
                on:click={() => { cMuseId = m.id; cPersonalLoraId = ""; if (!cName) cName = m.name === "Custom Bespoke Muse" ? "" : m.name; }}
              >
                <div class="amb-muse-tile-row">
                  {#if m.image_url}
                    <img src={m.image_url} alt={m.name} class="amb-muse-avatar" loading="lazy" />
                  {:else}
                    <div class="amb-muse-avatar placeholder">{m.id === "muse_custom" ? "✨" : m.name.slice(0, 1)}</div>
                  {/if}
                  <div class="amb-muse-tile-body">
                    <div class="amb-muse-tile-top">
                      <strong>{m.name}</strong>
                      <span class="amb-mini-badge">{m.badge}</span>
                    </div>
                    <span>{m.tagline}</span>
                  </div>
                </div>
              </button>
            {/each}
            {#each statusData.personal_loras || [] as pl (pl.id)}
              <button
                type="button"
                class="amb-muse-tile"
                class:active={cPersonalLoraId === pl.id}
                on:click={() => { cPersonalLoraId = pl.id; cMuseId = "muse_custom"; if (!cName) cName = pl.name; }}
              >
                <div class="amb-muse-tile-row">
                  {#if pl.image_url && mediaBlobs[pl.image_url]}
                    <img src={mediaBlobs[pl.image_url]} alt={pl.name} class="amb-muse-avatar" />
                  {:else}
                    <div class="amb-muse-avatar placeholder">🔒</div>
                  {/if}
                  <div class="amb-muse-tile-body">
                    <div class="amb-muse-tile-top">
                      <strong>🔒 {pl.name}</strong>
                      <span class="amb-mini-badge">{$_("plora_only_you", {}, "Only You")}</span>
                    </div>
                    <span>{$_("plora_preset_desc", {}, "Private Personal LoRA · Bound exclusively to your DID")}</span>
                  </div>
                </div>
              </button>
            {/each}
          </div>
        </div>

        {#if cMuseId === "muse_custom" && !cPersonalLoraId}
          <div class="amb-field amb-span-2">
            <label for="amb-c-pass">{$_("amb_visual_passport", {}, "Bespoke Muse Appearance Description")}</label>
            <textarea id="amb-c-pass" rows="2" bind:value={cVisualPassport} placeholder="e.g. 26-year-old Mediterranean woman with dark curly bob, warm olive skin, minimalist linen style..."></textarea>
          </div>
        {/if}

        <div class="amb-field amb-span-2">
          <label for="amb-c-prod">{$_("amb_product_desc", {}, "What are we promoting?")}</label>
          <textarea id="amb-c-prod" rows="2" bind:value={cProductSummary} placeholder="e.g. Organic cold-brew coffee in matte ceramic cans, zero sugar, crafted in Ljubljana"></textarea>
        </div>

        <div class="amb-field">
          <label for="amb-c-voice">{$_("amb_voice_label", {}, "Brand Voice")}</label>
          <select id="amb-c-voice" bind:value={cBrandVoice}>
            <option value="editorial">{$_("amb_voice_editorial", {}, "Warm & Editorial")}</option>
            <option value="playful">{$_("amb_voice_playful", {}, "Playful & Trendy")}</option>
            <option value="luxury">{$_("amb_voice_luxury", {}, "Luxury Minimalist")}</option>
            <option value="founder">{$_("amb_voice_founder", {}, "Authentic Founder")}</option>
          </select>
        </div>

        <div class="amb-field">
          <label for="amb-c-lang">{$_("amb_lang_label", {}, "Post Language")}</label>
          <select id="amb-c-lang" bind:value={cLanguage}>
            <option value="en">English</option>
            <option value="ru">Русский</option>
            <option value="de">Deutsch</option>
            <option value="es">Español</option>
            <option value="fr">Français</option>
            <option value="sl">Slovenščina</option>
          </select>
        </div>

        <div class="amb-field">
          <label for="amb-c-cta">{$_("amb_cta_url", {}, "Brand Link / CTA URL")}</label>
          <input id="amb-c-cta" type="text" bind:value={cCtaUrl} placeholder="https://yourbrand.com" />
        </div>

        <div class="amb-field">
          <label for="amb-c-tags">{$_("amb_hashtags", {}, "Hashtags")}</label>
          <input id="amb-c-tags" type="text" bind:value={cHashtags} placeholder="#specialtycoffee #craft" />
        </div>

        <div class="amb-field">
          <span class="amb-label">{$_("amb_platforms", {}, "Target Channels")}</span>
          <div class="amb-chip-row">
            {#each ["x", "instagram", "threads", "telegram"] as p}
              <button type="button" class="amb-chip" class:active={cPlatforms.includes(p)} on:click={() => togglePlatform(p)}>
                {p.toUpperCase()}
              </button>
            {/each}
          </div>
        </div>

        <div class="amb-field">
          <label for="amb-c-img">{$_("amb_product_photo", {}, "Product Reference Photo (optional)")}</label>
          <input
            id="amb-c-img"
            type="file"
            accept="image/*"
            on:change={async (e) => {
              const f = e.currentTarget.files && e.currentTarget.files[0];
              if (f) cProductImgB64 = await fileToResizedJpeg(f);
            }}
          />
        </div>
      </div>

      <div class="amb-create-actions">
        <button type="button" class="amb-btn-primary" disabled={creating} on:click={handleCreateAmbassador}>
          {creating ? $_("amb_creating", {}, "Creating…") : `✨ ${$_("amb_create_submit", {}, "Create Brand Ambassador")}`}
        </button>
      </div>
    </section>
  {/if}

  <!-- Main Workspace -->
  {#if loading && (!statusData.ambassadors || statusData.ambassadors.length === 0)}
    <div class="amb-empty">{$_("loading", {}, "Loading…")}</div>
  {:else if !statusData.ambassadors || statusData.ambassadors.length === 0}
    <section class="amb-card amb-onboarding-empty">
      <div class="amb-empty-icon">📣</div>
      <h2>{$_("amb_empty_title", {}, "Launch your first AI Brand Ambassador")}</h2>
      <p>{$_("amb_empty_desc", {}, "Pick an All-Weather synthetic muse, drop in your product & voice, and let our AI Art Director plan, shoot, and schedule social campaigns on autopilot.")}</p>
      <div class="amb-feature-pills">
        <span>🎨 {$_("amb_feat_1", {}, "All-Weather Krea 2 Identity")}</span>
        <span>🎬 {$_("amb_feat_2", {}, "Direct-Director Campaign Planner")}</span>
        <span>🚀 {$_("amb_feat_3", {}, "Telegram · X · Webhook Autopilot")}</span>
      </div>
      <button type="button" class="amb-btn-primary" on:click={() => { showCreateForm = true; }}>
        + {$_("amb_new_btn", {}, "New Brand Muse")}
      </button>
    </section>
  {:else}
    <!-- Ambassador Switcher Strip -->
    <div class="amb-roster-strip">
      {#each statusData.ambassadors as a (a.id)}
        <button
          type="button"
          class="amb-roster-pill"
          class:active={selectedAmb && selectedAmb.id === a.id}
          on:click={() => { selectedAmbId = a.id; syncEditFields(a); showBrandKitDrawer = false; showChannelsDrawer = false; }}
        >
          <span class="amb-dot" class:live={a.autopilot_enabled}></span>
          <strong>{a.name}</strong>
          <span class="amb-roster-brand">· {a.brand_name}</span>
        </button>
      {/each}
    </div>

    {#if selectedAmb}
      <!-- Selected Ambassador Command Strip -->
      <section class="amb-card amb-command-bar">
        <div class="amb-cmd-info">
          {#if selectedAmb.product_image_url && mediaBlobs[selectedAmb.product_image_url]}
            <img src={mediaBlobs[selectedAmb.product_image_url]} alt={selectedAmb.brand_name} class="amb-prod-thumb" />
          {:else}
            <div class="amb-prod-thumb placeholder">📣</div>
          {/if}
          <div>
            <div class="amb-cmd-title-row">
              <h2>{selectedAmb.name} <span class="amb-dim">for</span> {selectedAmb.brand_name}</h2>
              <span class="amb-status-pill" class:live={selectedAmb.autopilot_enabled}>
                {selectedAmb.autopilot_enabled ? $_("amb_autopilot_on", {}, "Autopilot ON") : $_("amb_autopilot_off", {}, "Autopilot OFF")}
              </span>
            </div>
            <p class="amb-cmd-desc">{selectedAmb.product_summary || $_("amb_no_summary", {}, "Add product details in Brand Kit to sharpen AI Art Director campaigns.")}</p>
            <div class="amb-channel-badges">
              <span class:connected={selectedAmb.channels?.telegram?.configured}>✈️ Telegram {selectedAmb.channels?.telegram?.configured ? "✓" : ""}</span>
              <span class:connected={selectedAmb.channels?.x?.configured}>𝕏 X {selectedAmb.channels?.x?.configured ? "✓" : ""}</span>
              <span class:connected={selectedAmb.channels?.webhook?.configured}>🔗 Webhook {selectedAmb.channels?.webhook?.configured ? "✓" : ""}</span>
            </div>
          </div>
        </div>

        <div class="amb-cmd-actions">
          <button type="button" class="amb-btn-secondary small" on:click={toggleAutopilot}>
            {selectedAmb.autopilot_enabled ? `⏸ ${$_("amb_pause_auto", {}, "Pause Autopilot")}` : `▶ ${$_("amb_enable_auto", {}, "Enable Autopilot")}`}
          </button>
          <button type="button" class="amb-btn-secondary small" on:click={() => { showBrandKitDrawer = !showBrandKitDrawer; showChannelsDrawer = false; }}>
            🎨 {$_("amb_brand_kit", {}, "Brand Kit")}
          </button>
          <button type="button" class="amb-btn-secondary small" on:click={() => { showChannelsDrawer = !showChannelsDrawer; showBrandKitDrawer = false; }}>
            📡 {$_("amb_channels_btn", {}, "Channels")}
          </button>
          {#if confirmDeleteAmbId === selectedAmb.id}
            <button type="button" class="amb-btn-danger small" on:click={() => handleDeleteAmb(selectedAmb.id)}>
              {$_("confirm_delete", {}, "Confirm Delete")}
            </button>
            <button type="button" class="amb-btn-ghost small" on:click={() => { confirmDeleteAmbId = ""; }}>
              {$_("cancel", {}, "Cancel")}
            </button>
          {:else}
            <button type="button" class="amb-btn-ghost small" on:click={() => { confirmDeleteAmbId = selectedAmb.id; }}>🗑️</button>
          {/if}
        </div>
      </section>

      <!-- Collapsible Brand Kit Editor -->
      {#if showBrandKitDrawer}
        <section class="amb-card" transition:fly={{ y: -8, duration: 150 }}>
          <h3>🎨 {$_("amb_brand_kit", {}, "Brand Kit")}</h3>
          <div class="amb-grid-2">
            <div class="amb-field">
              <label for="amb-e-brand">{$_("amb_brand_name", {}, "Brand / Product Name")}</label>
              <input id="amb-e-brand" type="text" bind:value={eBrandName} />
            </div>
            <div class="amb-field">
              <label for="amb-e-cadence">{$_("amb_cadence", {}, "Autopilot Cadence")}</label>
              <select id="amb-e-cadence" bind:value={eCadence}>
                <option value="manual">{$_("amb_cad_manual", {}, "Manual Approval Only")}</option>
                <option value="3x_week">{$_("amb_cad_3x", {}, "3× / week")}</option>
                <option value="daily">{$_("amb_cad_daily", {}, "Daily")}</option>
                <option value="weekly">{$_("amb_cad_weekly", {}, "Weekly")}</option>
              </select>
            </div>
            <div class="amb-field amb-span-2">
              <label for="amb-e-prod">{$_("amb_product_desc", {}, "What are we promoting?")}</label>
              <textarea id="amb-e-prod" rows="2" bind:value={eProductSummary}></textarea>
            </div>
            <div class="amb-field">
              <label for="amb-e-cta">{$_("amb_cta_url", {}, "Brand Link / CTA URL")}</label>
              <input id="amb-e-cta" type="text" bind:value={eCtaUrl} />
            </div>
            <div class="amb-field">
              <label for="amb-e-tags">{$_("amb_hashtags", {}, "Hashtags")}</label>
              <input id="amb-e-tags" type="text" bind:value={eHashtags} />
            </div>
            <div class="amb-field">
              <label for="amb-e-img">{$_("amb_product_photo", {}, "Update Product Photo")}</label>
              <input
                id="amb-e-img"
                type="file"
                accept="image/*"
                on:change={async (e) => {
                  const f = e.currentTarget.files && e.currentTarget.files[0];
                  if (f) eProductImgB64 = await fileToResizedJpeg(f);
                }}
              />
            </div>
          </div>
          <div class="amb-create-actions">
            <button type="button" class="amb-btn-primary small" disabled={savingKit} on:click={handleSaveBrandKit}>
              {savingKit ? $_("saving", {}, "Saving…") : $_("save", {}, "Save")}
            </button>
          </div>
        </section>
      {/if}

      <!-- Collapsible Publishing Channels Config -->
      {#if showChannelsDrawer}
        <section class="amb-card" transition:fly={{ y: -8, duration: 150 }}>
          <h3>📡 {$_("amb_channels_title", {}, "Social Publishing Channels")}</h3>
          <p class="amb-dim-text">{$_("amb_channels_hint", {}, "Tokens are stored privately per DID and never sent back to the browser. Leave a secret field blank to keep the saved value.")}</p>
          <div class="amb-grid-3">
            <div class="amb-subcard">
              <h4>✈️ Telegram {selectedAmb.channels?.telegram?.configured ? "· ✓" : ""}</h4>
              <input type="password" bind:value={chTgToken} placeholder={selectedAmb.channels?.telegram?.configured ? "Saved (enter new to replace)" : "Bot Token (123456:ABC...)"} />
              <input type="text" bind:value={chTgChatId} placeholder="@your_channel or -100..." />
            </div>
            <div class="amb-subcard">
              <h4>𝕏 X / Twitter {selectedAmb.channels?.x?.configured ? "· ✓" : ""}</h4>
              <input type="text" bind:value={chXHandle} placeholder="@brandhandle" />
              <input type="password" bind:value={chXApiKey} placeholder="API Key" />
              <input type="password" bind:value={chXApiSecret} placeholder="API Secret" />
              <input type="password" bind:value={chXAccessToken} placeholder="Access Token" />
              <input type="password" bind:value={chXAccessSecret} placeholder="Access Secret" />
            </div>
            <div class="amb-subcard">
              <h4>🔗 Webhook (Zapier / Make / IG) {selectedAmb.channels?.webhook?.configured ? `· ${selectedAmb.channels.webhook.host}` : ""}</h4>
              <input type="text" bind:value={chWebhookUrl} placeholder="https://hooks.zapier.com/..." />
              <input type="password" bind:value={chWebhookSecret} placeholder="Optional Bearer Secret" />
            </div>
          </div>
          <div class="amb-create-actions">
            <button type="button" class="amb-btn-primary small" disabled={savingChannels} on:click={handleSaveChannels}>
              {savingChannels ? $_("saving", {}, "Saving…") : $_("amb_save_channels", {}, "Save Channels")}
            </button>
          </div>
        </section>
      {/if}

      <!-- AI Art Director Campaign Planner Bar -->
      <section class="amb-card amb-planner-bar">
        <input
          type="text"
          class="amb-plan-input"
          bind:value={planTopic}
          placeholder={$_("amb_plan_placeholder", {}, "Optional campaign angle (e.g. Winter Espresso Drop, New Year Gift Guide)…")}
        />
        <select class="amb-plan-count" bind:value={planCount}>
          <option value={1}>1 {$_("amb_post_unit", {}, "post")}</option>
          <option value={3}>3 {$_("amb_posts_unit", {}, "posts")}</option>
          <option value={5}>5 {$_("amb_posts_unit", {}, "posts")}</option>
        </select>
        <button type="button" class="amb-btn-primary" disabled={planning || shootingPack} on:click={handlePlanAndShoot}>
          {planning ? $_("amb_planning", {}, "Planning with AI Art Director…") : `⚡ ${$_("amb_plan_and_shoot_btn", {}, "Plan & Shoot")}`}
        </button>
        <button type="button" class="amb-btn-secondary" disabled={planning || shootingPack} on:click={() => handlePlanCampaign(false)}>
          ✨ {$_("amb_plan_btn", {}, "Plan Only")}
        </button>
        {#if plannedDrafts.length > 0 || shootingPack}
          <button
            type="button"
            class="amb-btn-secondary"
            disabled={planning || (!shootingPack && !!shootingDraftId)}
            on:click={() => { if (shootingPack) { shootingPack = false; } else { handleShootAllPlanned(); } }}
          >
            {#if shootingPack}
              ⏹ {$_("amb_shooting_pack", { done: shootPackProgress.done, total: shootPackProgress.total }, `Shooting ${shootPackProgress.done}/${shootPackProgress.total}…`)}
            {:else}
              🎬 {$_("amb_shoot_pack", { count: plannedDrafts.length }, `Shoot Pack (${plannedDrafts.length})`)}
            {/if}
          </button>
        {/if}
      </section>

      {#if plannedDrafts.length > 0 && !shootingPack && !planning && !shootingDraftId}
        <div class="amb-planned-hint">
          <span>🎬 {$_("amb_planned_ready_hint", { count: plannedDrafts.length }, `${plannedDrafts.length} planned draft(s) ready — click "Shoot Pack" to render Krea 2 photos.`)}</span>
        </div>
      {/if}

      <!-- Campaign Queue Grid -->
      {#if !selectedAmb.drafts || selectedAmb.drafts.length === 0}
        <div class="amb-empty">
          <p>{$_("amb_queue_empty", {}, "No campaign drafts yet. Click 'Plan Campaign' above to generate ready-to-shoot posts with our AI Art Director!")}</p>
        </div>
      {:else}
        <div class="amb-draft-grid">
          {#each selectedAmb.drafts as d (d.id)}
            <article class="amb-draft-card">
              <div class="amb-draft-media">
                {#if d.image_url && mediaBlobs[d.image_url]}
                  <img src={mediaBlobs[d.image_url]} alt={d.pillar} />
                {:else}
                  <div class="amb-draft-placeholder">
                    <span>{shootingDraftId === d.id ? "🎬" : "📸"}</span>
                    <small>{shootingDraftId === d.id ? $_("amb_shooting", {}, "Rendering Krea 2 shot…") : $_("amb_not_shot", {}, "Ready to shoot")}</small>
                  </div>
                {/if}
                <span class="amb-plat-badge">{(d.platform || "x").toUpperCase()}</span>
                <span class="amb-st-badge st-{d.status}">
                  {#if d.status === "published"}✓ {$_("amb_st_published", {}, "Published")}
                  {:else if d.status === "scheduled"}⏰ {$_("amb_st_scheduled", {}, "Scheduled")}
                  {:else if d.status === "pending_approval"}👀 {$_("amb_st_review", {}, "Ready to Approve")}
                  {:else}📝 {$_("amb_st_planned", {}, "Planned")}
                  {/if}
                </span>
              </div>

              <div class="amb-draft-body">
                <div class="amb-draft-pillar">{d.pillar}</div>

                {#if editingDraftId === d.id}
                  <textarea rows="3" bind:value={editCaption} class="amb-edit-ta"></textarea>
                  <textarea rows="3" bind:value={editPrompt} class="amb-edit-ta prompt"></textarea>
                  <div class="amb-draft-actions">
                    <button type="button" class="amb-btn-primary small" on:click={() => handleSaveDraftEdit(d)}>{$_("save", {}, "Save")}</button>
                    <button type="button" class="amb-btn-ghost small" on:click={() => { editingDraftId = ""; }}>{$_("cancel", {}, "Cancel")}</button>
                  </div>
                {:else}
                  <p class="amb-draft-caption">{d.caption}</p>
                  <details class="amb-prompt-details">
                    <summary>{$_("amb_view_prompt", {}, "Visual prompt (Krea 2)")}</summary>
                    <p>{d.shot_prompt}</p>
                  </details>

                  {#if d.publish_error}
                    <div class="amb-draft-err">{d.publish_error}</div>
                  {/if}

                  <div class="amb-draft-actions">
                    <button
                      type="button"
                      class="amb-btn-primary small"
                      disabled={shootingDraftId === d.id}
                      on:click={() => handleShootDraft(d)}
                    >
                      {shootingDraftId === d.id
                        ? "…"
                        : (d.image_url ? `🔄 ${$_("amb_reshoot", {}, "Reshoot")}` : `🎬 ${$_("amb_shoot", {}, "Shoot Photo")}`)}
                    </button>

                    {#if d.image_url && d.status !== "published"}
                      <button type="button" class="amb-btn-secondary small" on:click={() => handleScheduleDraft(d, 1)}>
                        ✅ {$_("amb_approve_sched", {}, "Approve")}
                      </button>
                      <button
                        type="button"
                        class="amb-btn-secondary small"
                        disabled={publishingDraftId === d.id}
                        on:click={() => handlePublishNow(d)}
                      >
                        {publishingDraftId === d.id ? "…" : `🚀 ${$_("amb_publish_now", {}, "Publish")}`}
                      </button>
                    {/if}

                    <button type="button" class="amb-btn-ghost small" title={$_("amb_copy_pack_tip", {}, "Copy caption & download photo")} on:click={() => handleCopyAndDownload(d)}>
                      📋
                    </button>
                    <button
                      type="button"
                      class="amb-btn-ghost small"
                      title={$_("edit", {}, "Edit")}
                      on:click={() => { editingDraftId = d.id; editCaption = d.caption || ""; editPrompt = d.shot_prompt || ""; }}
                    >
                      ✏️
                    </button>

                    {#if confirmDeleteDraftId === d.id}
                      <button type="button" class="amb-btn-danger small" on:click={() => handleDeleteDraft(d.id)}>✓</button>
                      <button type="button" class="amb-btn-ghost small" on:click={() => { confirmDeleteDraftId = ""; }}>✕</button>
                    {:else}
                      <button type="button" class="amb-btn-ghost small" on:click={() => { confirmDeleteDraftId = d.id; }}>🗑️</button>
                    {/if}
                  </div>
                {/if}
              </div>
            </article>
          {/each}
        </div>
      {/if}
    {/if}
  {/if}
</div>

<style>
  .amb-root {
    width: 100%;
    height: 100%;
    overflow-y: auto;
    padding: 18px 22px 48px;
    display: flex;
    flex-direction: column;
    gap: 14px;
    color: #f3effb;
  }
  .amb-root.light-theme {
    color: #1e1b4b;
  }
  .amb-top-bar {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
    padding: 18px 20px;
    border-radius: 18px;
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.16), rgba(236, 72, 153, 0.08));
    border: 1px solid rgba(167, 139, 250, 0.25);
  }
  .amb-root.light-theme .amb-top-bar {
    background: linear-gradient(135deg, #f5f3ff, #fdf2f8);
    border-color: #ddd6fe;
  }
  .amb-kicker {
    font-size: 11.5px;
    font-weight: 700;
    color: #c4b5fd;
    margin-bottom: 4px;
  }
  .amb-root.light-theme .amb-kicker {
    color: #6d28d9;
  }
  .amb-top-left h1 {
    margin: 0;
    font-size: 20px;
    font-weight: 700;
  }
  .amb-top-left p {
    margin: 5px 0 0;
    font-size: 13px;
    opacity: 0.8;
    max-width: 620px;
    line-height: 1.45;
  }
  .amb-top-right {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }
  .amb-plan-pill {
    font-size: 12px;
    font-weight: 700;
    padding: 6px 12px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.07);
    border: 1px solid rgba(196, 184, 219, 0.22);
  }
  .amb-plan-pill.is-active {
    background: rgba(16, 185, 129, 0.16);
    border-color: rgba(16, 185, 129, 0.35);
    color: #6ee7b7;
  }
  .amb-root.light-theme .amb-plan-pill {
    background: #ffffff;
    border-color: #d8cee8;
  }
  .amb-root.light-theme .amb-plan-pill.is-active {
    background: #d1fae5;
    color: #065f46;
    border-color: #6ee7b7;
  }
  .amb-plan-cta-group {
    display: flex;
    gap: 6px;
  }
  .amb-card {
    padding: 16px 18px;
    border-radius: 16px;
    background: rgba(255, 255, 255, 0.035);
    border: 1px solid rgba(196, 184, 219, 0.15);
  }
  .amb-root.light-theme .amb-card {
    background: #ffffff;
    border-color: #e4ddf0;
    box-shadow: 0 4px 16px rgba(30, 27, 75, 0.05);
  }
  .amb-card h2,
  .amb-card h3 {
    margin: 0 0 12px;
    font-size: 16px;
  }
  .amb-alert {
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 10px 14px;
    border-radius: 12px;
    font-size: 13px;
    background: rgba(239, 68, 68, 0.15);
    border: 1px solid rgba(239, 68, 68, 0.35);
    color: #fecaca;
  }
  .amb-root.light-theme .amb-alert {
    background: #fef2f2;
    color: #991b1b;
    border-color: #fecaca;
  }
  .amb-alert button {
    background: transparent;
    border: none;
    color: inherit;
    font-size: 16px;
    cursor: pointer;
  }
  .amb-toast {
    position: fixed;
    bottom: 22px;
    right: 22px;
    z-index: 9999;
    padding: 10px 16px;
    border-radius: 12px;
    font-size: 13px;
    font-weight: 600;
    background: rgba(16, 185, 129, 0.95);
    color: #ffffff;
    box-shadow: 0 10px 28px rgba(0, 0, 0, 0.35);
  }
  .amb-grid-2 {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
  }
  .amb-grid-3 {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 12px;
  }
  @media (max-width: 760px) {
    .amb-grid-2,
    .amb-grid-3 {
      grid-template-columns: 1fr;
    }
  }
  .amb-span-2 {
    grid-column: 1 / -1;
  }
  .amb-field {
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
  .amb-field label,
  .amb-label {
    font-size: 12px;
    font-weight: 600;
    opacity: 0.85;
  }
  .amb-field input[type="text"],
  .amb-field input[type="password"],
  .amb-field textarea,
  .amb-field select,
  .amb-subcard input,
  .amb-plan-input,
  .amb-plan-count,
  .amb-edit-ta {
    padding: 9px 11px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.22);
    background: rgba(255, 255, 255, 0.05);
    color: inherit;
    font-size: 13px;
    font-family: inherit;
  }
  .amb-root.light-theme .amb-field input[type="text"],
  .amb-root.light-theme .amb-field input[type="password"],
  .amb-root.light-theme .amb-field textarea,
  .amb-root.light-theme .amb-field select,
  .amb-root.light-theme .amb-subcard input,
  .amb-root.light-theme .amb-plan-input,
  .amb-root.light-theme .amb-plan-count,
  .amb-root.light-theme .amb-edit-ta {
    background: #f8f6fc;
    border-color: #d8cee8;
  }
  .amb-muse-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(210px, 1fr));
    gap: 8px;
  }
  .amb-muse-tile {
    text-align: left;
    padding: 10px 12px;
    border-radius: 12px;
    border: 1px solid rgba(196, 184, 219, 0.2);
    background: rgba(255, 255, 255, 0.03);
    color: inherit;
    cursor: pointer;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }
  .amb-muse-tile span {
    font-size: 11.5px;
    opacity: 0.76;
    line-height: 1.35;
  }
  .amb-muse-tile.active {
    border-color: #a78bfa;
    background: rgba(139, 92, 246, 0.18);
  }
  .amb-root.light-theme .amb-muse-tile {
    background: #faf9fd;
    border-color: #e4ddf0;
  }
  .amb-root.light-theme .amb-muse-tile.active {
    background: #f3e8ff;
    border-color: #7c3aed;
  }
  .amb-muse-tile-row {
    display: flex;
    align-items: center;
    gap: 10px;
    width: 100%;
  }
  .amb-muse-avatar {
    width: 44px;
    height: 44px;
    border-radius: 10px;
    object-fit: cover;
    object-position: center top;
    flex-shrink: 0;
    border: 1px solid rgba(196, 184, 219, 0.25);
  }
  .amb-muse-avatar.placeholder {
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 16px;
    font-weight: 700;
    background: rgba(139, 92, 246, 0.16);
  }
  .amb-muse-tile-body {
    min-width: 0;
    flex: 1;
    display: flex;
    flex-direction: column;
    gap: 3px;
  }
  .amb-muse-tile-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    font-size: 13px;
  }
  .amb-mini-badge {
    font-size: 10px !important;
    font-weight: 700;
    padding: 2px 6px;
    border-radius: 999px;
    background: rgba(139, 92, 246, 0.24);
    opacity: 1 !important;
  }
  .amb-chip-row {
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
  }
  .amb-chip {
    padding: 6px 11px;
    border-radius: 9px;
    border: 1px solid rgba(196, 184, 219, 0.24);
    background: transparent;
    color: inherit;
    font-size: 11.5px;
    font-weight: 700;
    cursor: pointer;
  }
  .amb-chip.active {
    background: rgba(139, 92, 246, 0.25);
    border-color: #a78bfa;
  }
  .amb-create-actions {
    display: flex;
    justify-content: flex-end;
    margin-top: 12px;
  }
  .amb-btn-primary {
    padding: 9px 16px;
    border-radius: 11px;
    border: none;
    background: linear-gradient(135deg, #7c3aed, #9333ea);
    color: #ffffff;
    font-size: 13px;
    font-weight: 700;
    cursor: pointer;
  }
  .amb-btn-primary:disabled {
    opacity: 0.45;
    cursor: not-allowed;
  }
  .amb-btn-secondary {
    padding: 8px 13px;
    border-radius: 10px;
    border: 1px solid rgba(196, 184, 219, 0.25);
    background: rgba(255, 255, 255, 0.06);
    color: inherit;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
  }
  .amb-root.light-theme .amb-btn-secondary {
    background: #f5f3ff;
    border-color: #d8cee8;
  }
  .amb-btn-danger {
    padding: 7px 11px;
    border-radius: 9px;
    border: none;
    background: #dc2626;
    color: #ffffff;
    font-size: 12px;
    font-weight: 700;
    cursor: pointer;
  }
  .amb-btn-ghost {
    padding: 7px 10px;
    border-radius: 9px;
    border: 1px solid transparent;
    background: transparent;
    color: inherit;
    font-size: 12.5px;
    cursor: pointer;
    opacity: 0.8;
  }
  .amb-btn-ghost:hover {
    opacity: 1;
    background: rgba(255, 255, 255, 0.08);
  }
  .small {
    padding: 6px 10px !important;
    font-size: 12px !important;
    border-radius: 9px !important;
  }
  .amb-onboarding-empty,
  .amb-empty {
    text-align: center;
    padding: 32px 20px;
  }
  .amb-empty-icon {
    font-size: 34px;
    margin-bottom: 8px;
  }
  .amb-onboarding-empty p {
    max-width: 520px;
    margin: 0 auto 14px;
    font-size: 13.5px;
    opacity: 0.8;
  }
  .amb-feature-pills {
    display: flex;
    justify-content: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 18px;
    font-size: 12px;
  }
  .amb-feature-pills span {
    padding: 5px 11px;
    border-radius: 999px;
    background: rgba(139, 92, 246, 0.14);
  }
  .amb-roster-strip {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }
  .amb-roster-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 7px 13px;
    border-radius: 999px;
    border: 1px solid rgba(196, 184, 219, 0.22);
    background: rgba(255, 255, 255, 0.04);
    color: inherit;
    font-size: 13px;
    cursor: pointer;
  }
  .amb-roster-pill.active {
    background: rgba(139, 92, 246, 0.22);
    border-color: #a78bfa;
  }
  .amb-root.light-theme .amb-roster-pill {
    background: #ffffff;
    border-color: #ddd6eb;
  }
  .amb-root.light-theme .amb-roster-pill.active {
    background: #ede9fe;
    border-color: #7c3aed;
  }
  .amb-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    background: #64748b;
  }
  .amb-dot.live {
    background: #10b981;
    box-shadow: 0 0 8px rgba(16, 185, 129, 0.8);
  }
  .amb-roster-brand {
    opacity: 0.72;
    font-size: 12px;
  }
  .amb-command-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 16px;
    flex-wrap: wrap;
  }
  .amb-cmd-info {
    display: flex;
    align-items: center;
    gap: 14px;
    flex: 1;
    min-width: 240px;
  }
  .amb-prod-thumb {
    width: 56px;
    height: 56px;
    border-radius: 13px;
    object-fit: cover;
    flex-shrink: 0;
  }
  .amb-prod-thumb.placeholder {
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 24px;
    background: rgba(139, 92, 246, 0.16);
  }
  .amb-cmd-title-row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
  }
  .amb-cmd-title-row h2 {
    margin: 0;
    font-size: 16.5px;
  }
  .amb-dim {
    opacity: 0.6;
    font-weight: 500;
  }
  .amb-dim-text {
    margin: 0 0 12px;
    font-size: 12.5px;
    opacity: 0.74;
  }
  .amb-cmd-desc {
    margin: 4px 0 6px;
    font-size: 12.5px;
    opacity: 0.78;
  }
  .amb-status-pill {
    font-size: 11px;
    font-weight: 700;
    padding: 2px 9px;
    border-radius: 999px;
    background: rgba(100, 116, 139, 0.25);
  }
  .amb-status-pill.live {
    background: rgba(16, 185, 129, 0.22);
    color: #6ee7b7;
  }
  .amb-root.light-theme .amb-status-pill.live {
    background: #d1fae5;
    color: #065f46;
  }
  .amb-channel-badges {
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    font-size: 11.5px;
    opacity: 0.68;
  }
  .amb-channel-badges span.connected {
    opacity: 1;
    color: #34d399;
    font-weight: 700;
  }
  .amb-root.light-theme .amb-channel-badges span.connected {
    color: #059669;
  }
  .amb-cmd-actions {
    display: flex;
    align-items: center;
    gap: 7px;
    flex-wrap: wrap;
  }
  .amb-subcard {
    padding: 12px;
    border-radius: 12px;
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(196, 184, 219, 0.14);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .amb-subcard h4 {
    margin: 0;
    font-size: 13px;
  }
  .amb-planner-bar {
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }
  .amb-planned-hint {
    padding: 9px 14px;
    border-radius: 12px;
    font-size: 12.5px;
    background: rgba(124, 58, 237, 0.14);
    border: 1px solid rgba(167, 139, 250, 0.3);
    color: #ede9fe;
  }
  .amb-root.light-theme .amb-planned-hint {
    background: #f5f0ff;
    border-color: #d8c8f2;
    color: #4c1d95;
  }
  .amb-plan-input {
    flex: 1;
    min-width: 220px;
  }
  .amb-draft-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(290px, 1fr));
    gap: 14px;
  }
  .amb-draft-card {
    border-radius: 16px;
    overflow: hidden;
    background: rgba(255, 255, 255, 0.035);
    border: 1px solid rgba(196, 184, 219, 0.16);
    display: flex;
    flex-direction: column;
  }
  .amb-root.light-theme .amb-draft-card {
    background: #ffffff;
    border-color: #e4ddf0;
  }
  .amb-draft-media {
    position: relative;
    aspect-ratio: 4 / 5;
    background: rgba(15, 12, 28, 0.55);
    overflow: hidden;
  }
  .amb-root.light-theme .amb-draft-media {
    background: #f3effb;
  }
  .amb-draft-media img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    display: block;
  }
  .amb-draft-placeholder {
    width: 100%;
    height: 100%;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 8px;
    font-size: 32px;
    opacity: 0.72;
  }
  .amb-draft-placeholder small {
    font-size: 12.5px;
  }
  .amb-plat-badge {
    position: absolute;
    top: 10px;
    left: 10px;
    font-size: 10.5px;
    font-weight: 800;
    padding: 3px 8px;
    border-radius: 999px;
    background: rgba(15, 12, 28, 0.78);
    color: #ffffff;
  }
  .amb-st-badge {
    position: absolute;
    top: 10px;
    right: 10px;
    font-size: 10.5px;
    font-weight: 700;
    padding: 3px 9px;
    border-radius: 999px;
    background: rgba(15, 12, 28, 0.8);
    color: #e2e8f0;
  }
  .amb-st-badge.st-published {
    background: rgba(16, 185, 129, 0.9);
    color: #ffffff;
  }
  .amb-st-badge.st-scheduled {
    background: rgba(124, 58, 237, 0.9);
    color: #ffffff;
  }
  .amb-st-badge.st-pending_approval {
    background: rgba(245, 158, 11, 0.92);
    color: #111827;
  }
  .amb-draft-body {
    padding: 13px 14px 14px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    flex: 1;
  }
  .amb-draft-pillar {
    font-size: 12px;
    font-weight: 700;
    color: #c4b5fd;
  }
  .amb-root.light-theme .amb-draft-pillar {
    color: #6d28d9;
  }
  .amb-draft-caption {
    margin: 0;
    font-size: 13px;
    line-height: 1.45;
    white-space: pre-wrap;
  }
  .amb-prompt-details {
    font-size: 11.5px;
    opacity: 0.75;
  }
  .amb-prompt-details summary {
    cursor: pointer;
    font-weight: 600;
  }
  .amb-prompt-details p {
    margin: 5px 0 0;
    line-height: 1.4;
  }
  .amb-draft-err {
    font-size: 11.5px;
    color: #fca5a5;
    background: rgba(239, 68, 68, 0.14);
    padding: 6px 9px;
    border-radius: 8px;
  }
  .amb-draft-actions {
    margin-top: auto;
    padding-top: 6px;
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .amb-edit-ta {
    width: 100%;
    resize: vertical;
  }
  .amb-edit-ta.prompt {
    font-size: 11.5px;
    opacity: 0.85;
  }
</style>
