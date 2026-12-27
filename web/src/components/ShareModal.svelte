<script>
  import { createEventDispatcher, onMount } from "svelte";
  import { _ } from "../lib/i18n/index.js";
  import { createShare, revokeShare, findExistingShare } from "../lib/sharing.js";
  import { sharedLinkUrl } from "../lib/public-origin.js";
  import { getMcpPayload } from "../lib/mcp-keys.js";

  export let item = null; // { id, name, type, size, isDir, mimeType }
  export let activeDevice = null; // { linkId, name }
  export let deviceDrive = null;
  export let httpDrive = null;
  export let omdKey = "";
  export let identity = null;
  export let isDarkTheme = false;

  const dispatch = createEventDispatcher();

  let loading = true;
  let saving = false;
  let shareUrl = "";
  let shareAddress = "";
  let existingShareId = null;
  let copied = false;

  // Settings
  let enablePassword = false;
  let password = "";
  let allowWrite = false;
  let expiration = "0"; // 0 = never, 86400000 = 1 day, etc.
  let errorMsg = "";
  let successMsg = "";

  // Direct social publishing state (CivitAI / X)
  let socialAccounts = [];
  let socialLoading = false;
  let socialOpen = false;
  let selectedSocialId = "";
  let socialTitle = "";
  let socialCaption = "";
  let socialTags = "";
  let socialIncludeMeta = true;
  let socialPublishing = false;
  let socialError = "";
  let socialPublishedUrl = "";
  let socialPublishedLabel = "";

  const MEDIA_EXT_RE = /\.(png|jpe?g|webp|gif|mp4|webm|mov|m4v)$/i;
  $: isDirItem = !!(item?.type === "folder" || item?.isDir);
  $: isMediaFile = (() => {
    if (!item || isDirItem) return false;
    const nm = String(item.name || item.value || item.id || "");
    const mt = String(item.mimeType || item.customAttributes?.contentType || "").toLowerCase();
    return mt.startsWith("image/") || mt.startsWith("video/") || MEDIA_EXT_RE.test(nm);
  })();
  $: selectedSocialAccount = socialAccounts.find((a) => a.id === selectedSocialId) || socialAccounts[0] || null;

  function getAiFetch() {
    if (httpDrive && typeof httpDrive.fetch === "function") {
      return (p, opts) => httpDrive.fetch(p, opts);
    }
    return (p, opts) => fetch(p, opts);
  }

  function initSocialDefaults() {
    const rawName = String(item?.title || item?.customAttributes?.title || item?.name || item?.value || "").trim();
    socialTitle = rawName.replace(MEDIA_EXT_RE, "").replace(/[_-]+/g, " ").trim();
    const rawDescr = String(item?.description || item?.customAttributes?.description || "").trim();
    const mimeLow = String(item?.mimeType || item?.customAttributes?.contentType || "").trim().toLowerCase();
    socialCaption = (!rawDescr || (mimeLow && rawDescr.toLowerCase() === mimeLow) || /^[a-z0-9.+-]+\/[a-z0-9.+-]+$/i.test(rawDescr))
      ? ""
      : rawDescr;
    if (Array.isArray(item?.tags) && item.tags.length) {
      socialTags = item.tags.join(", ");
    } else if (typeof item?.tags === "string") {
      socialTags = item.tags;
    } else {
      socialTags = "";
    }
  }

  async function loadSocialAccounts() {
    if (!isMediaFile) return;
    socialLoading = true;
    try {
      const fetchFn = getAiFetch();
      const mcpPayload = getMcpPayload();
      const res = await fetchFn("/krea/social/accounts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          mcp_keys: mcpPayload,
          settings: { mcp_keys: mcpPayload },
        }),
      });
      if (res && res.ok) {
        const data = await res.json();
        const list = Array.isArray(data?.accounts) ? data.accounts : [];
        socialAccounts = list;
        if (list.length > 0) {
          let saved = "";
          try {
            saved = window.localStorage.getItem("omc_share_social_account") || "";
          } catch (_) {}
          selectedSocialId = list.some((a) => a.id === saved) ? saved : list[0].id;
        }
      }
    } catch (e) {
      console.warn("[ShareModal] Social accounts lookup skipped:", e);
    } finally {
      socialLoading = false;
    }
  }

  function trimCaptionForX(text) {
    const s = String(text || "").trim();
    if (s.length <= 280) return s;
    const cut = s.slice(0, 277);
    const sp = cut.lastIndexOf(" ");
    return (sp > 200 ? cut.slice(0, sp) : cut).replace(/[.,;:!?-]+$/, "") + "...";
  }

  $: if (selectedSocialAccount?.platform === "x" && socialCaption.length > 280) {
    socialCaption = trimCaptionForX(socialCaption);
  }

  function handleSelectSocialAccount(e) {
    selectedSocialId = e.target.value;
    try {
      window.localStorage.setItem("omc_share_social_account", selectedSocialId);
    } catch (_) {}
  }

  async function handlePublishSocial() {
    const acc = selectedSocialAccount;
    if (!acc || !item) return;
    socialPublishing = true;
    socialError = "";
    socialPublishedUrl = "";
    socialPublishedLabel = "";

    try {
      const itemPath = String(item.path || item.id || item.name || "").trim();
      const fileName = String(item.name || item.value || itemPath.split("/").pop() || "image.png").trim();
      const imagePayload = {
        path: itemPath,
        name: fileName,
        prompt: String(item.prompt || item.customAttributes?.prompt || ""),
      };

      // Attach raw file bytes from P2P drive when available (preserves original PNG metadata across nodes)
      const drive = deviceDrive || activeDevice?.drive || null;
      if (drive && typeof drive.homeRead === "function" && itemPath) {
        try {
          const b64 = await drive.homeRead(itemPath);
          if (b64 && typeof b64 === "string" && b64.length > 32) {
            imagePayload.data_b64 = b64;
          }
        } catch (_) {}
      }

      const fetchFn = getAiFetch();
      const mcpPayload = getMcpPayload();
      const res = await fetchFn("/krea/social/publish", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          omd_key: omdKey || (typeof window !== "undefined" && window.__omdKey) || "",
          account_id: acc.id,
          platform: acc.platform,
          image: imagePayload,
          title: socialTitle.trim(),
          detail: socialCaption.trim(),
          tags: socialTags.trim(),
          include_meta: socialIncludeMeta,
          mcp_keys: mcpPayload,
          settings: { mcp_keys: mcpPayload },
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      socialPublishedUrl = data.url || data.post_url || "";
      socialPublishedLabel = acc.label || (data.username ? `@${data.username}` : acc.platform);
    } catch (err) {
      socialError = err?.message || "Failed to publish to social account.";
    } finally {
      socialPublishing = false;
    }
  }

  onMount(async () => {
    initSocialDefaults();
    loadSocialAccounts();

    if (!item || !activeDevice || !identity) {
      loading = false;
      return;
    }

    try {
      const linkId = activeDevice?.linkId || item?.linkId || "";
      const itemPath = item?.id || item?.name || "";
      if (linkId && itemPath) {
        const existing = await findExistingShare(identity, linkId, itemPath);

        if (existing) {
          existingShareId = existing.id;
          shareAddress = existing.address;
          shareUrl = sharedLinkUrl(shareAddress);
          enablePassword = !!existing.protected;
          allowWrite = !!existing.writable;
          if (existing.expiresAt > 0) {
            const diff = existing.expiresAt - Date.now();
            if (diff <= 86400000 * 2) expiration = "86400000";
            else if (diff <= 86400000 * 8) expiration = "604800000";
            else expiration = "2592000000";
          }
        }
      }
    } catch (e) {
      console.warn("[ShareModal] Error finding existing share:", e);
    } finally {
      loading = false;
    }
  });

  async function handleCreateOrUpdate() {
    if (!identity || !identity.mainPub) {
      errorMsg = "You must be signed in with a decentralized DID to create public links.";
      return;
    }

    saving = true;
    errorMsg = "";
    successMsg = "";

    try {
      const linkId = activeDevice?.linkId || item?.linkId || "";
      if (!linkId || linkId === "undefined") {
        throw new Error("Cannot share item: target device link ID is missing. Please ensure your device is connected.");
      }
      const itemPath = item.id || item.name;
      const isDir = !!(item.type === "folder" || item.isDir);
      
      let expiresAt = 0;
      if (expiration !== "0") {
        expiresAt = Date.now() + Number(expiration);
      }

      let coverData = null;
      const previewSrc = item?.preview || item?.image;
      if (previewSrc) {
        try {
          const resp = await fetch(previewSrc);
          if (resp.ok) {
            const blob = await resp.blob();
            if (blob && blob.size > 0 && blob.size < 500000) {
              coverData = await new Promise((resolve) => {
                const reader = new FileReader();
                reader.onloadend = () => resolve(reader.result);
                reader.onerror = () => resolve(null);
                reader.readAsDataURL(blob);
              });
            }
          }
        } catch (e) {
          console.warn("[ShareModal] Error capturing coverData blob:", e);
        }
      }

      const rawDescr = (item.description || item.customAttributes?.description || "").trim();
      const mimeLow = (item.mimeType || item.customAttributes?.contentType || "").trim().toLowerCase();
      const cleanDescr = (!rawDescr || (mimeLow && rawDescr.toLowerCase() === mimeLow) || (!item.customAttributes?.customdescr && /^[a-z0-9.+-]+\/[a-z0-9.+-]+$/i.test(rawDescr)))
        ? ""
        : rawDescr;

      const res = await createShare({
        identity,
        linkId,
        path: itemPath,
        name: item.name || item.value || "Shared Item",
        title: item.title || item.customAttributes?.title || "",
        description: cleanDescr,
        hasCover: !!(item.hasCover || item.preview || item.customAttributes?.cover || coverData),
        coverData,
        customAttributes: item.customAttributes || {},
        item,
        isDir,
        mimeType: item.mimeType || "",
        size: item.size || 0,
        password: enablePassword ? password : "",
        writable: allowWrite,
        expiresAt,
        existingShareId,
      });

      existingShareId = res.shareId;
      shareAddress = res.address;
      shareUrl = res.shareUrl;
      successMsg = "Public P2P link is live and active!";
      dispatch("shareCreated", res);
    } catch (err) {
      console.error("[ShareModal] Share error:", err);
      errorMsg = err.message || "Failed to create share link.";
    } finally {
      saving = false;
    }
  }

  async function handleRevoke() {
    if (!existingShareId || !identity) return;
    saving = true;
    errorMsg = "";
    successMsg = "";

    try {
      const revokedId = existingShareId;
      await revokeShare(identity, revokedId);
      existingShareId = null;
      shareUrl = "";
      shareAddress = "";
      successMsg = "Share link has been revoked and deleted.";
      dispatch("shareRevoked", { shareId: revokedId });
    } catch (err) {
      errorMsg = err.message || "Failed to revoke share link.";
    } finally {
      saving = false;
    }
  }

  function copyToClipboard() {
    if (!shareUrl) return;
    if (typeof navigator !== "undefined" && navigator.clipboard) {
      navigator.clipboard.writeText(shareUrl);
      copied = true;
      setTimeout(() => { copied = false; }, 2000);
    }
  }
</script>

<!-- svelte-ignore a11y-click-events-have-key-events -->
<!-- svelte-ignore a11y-no-static-element-interactions -->
<div class="modal-backdrop" on:click|self={() => dispatch("close")}>
  <div class="modal-card {isDarkTheme ? 'dark-theme' : 'light-theme'}">
    <!-- Header -->
    <div class="modal-header">
      <div class="header-info">
        <div class="header-icon">
          <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="2"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" y1="13.51" x2="15.42" y2="17.49"/><line x1="15.41" y1="6.51" x2="8.59" y2="10.49"/></svg>
        </div>
        <div>
          <h3 class="modal-title">{item?.type === 'folder' ? $_("share_folder", {}, "Share Folder") : $_("share_file", {}, "Share File")}</h3>
          <p class="modal-sub">{item?.name || item?.value || "Item"} • {$_("direct_p2p_access", {}, "Direct P2P Access")}</p>
        </div>
      </div>
      <button class="close-btn" on:click={() => dispatch("close")} aria-label={$_("close", {}, "Close")}>
        <svg viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
      </button>
    </div>

    <!-- Body -->
    <div class="modal-body">
      {#if loading}
        <div class="loading-wrap">
          <div class="spinner"></div>
          <p>{$_("looking_up_share", {}, "Looking up share status...")}</p>
        </div>
      {:else}
        {#if shareUrl}
          <!-- Generated Share Link Box -->
          <div class="share-link-section">
            <label class="section-label" for="share-url-input">{$_("public_p2p_link", {}, "Public P2P Link")}</label>
            <div class="link-input-group">
              <input
                id="share-url-input"
                class="link-input"
                type="text"
                readonly
                value={shareUrl}
              />
              <button class="btn-copy" on:click={copyToClipboard}>
                {copied ? $_("copied", {}, "Copied!") : $_("copy_link", {}, "Copy Link")}
              </button>
            </div>
            <p class="link-help">{$_("share_link_help", {}, "Anyone with this link can connect directly to your node over P2P WebRTC.")}</p>
          </div>
        {/if}

        <!-- Share Options -->
        <div class="options-group">
          <!-- Password Protection Toggle -->
          <div class="option-row">
            <div class="option-text">
              <span class="option-title">{$_("password_protection", {}, "Password Protection")}</span>
              <span class="option-desc">{$_("password_protection_desc", {}, "Require a password to decrypt and view this share")}</span>
            </div>
            <label class="switch">
              <input type="checkbox" bind:checked={enablePassword} />
              <span class="slider"></span>
            </label>
          </div>

          {#if enablePassword}
            <div class="password-input-wrap">
              <input
                class="text-input"
                type="password"
                placeholder={existingShareId ? $_("keep_or_new_password", {}, "Enter new password (or leave blank to keep)") : $_("set_share_password", {}, "Set share password")}
                bind:value={password}
              />
            </div>
          {/if}

          {#if item?.type === "folder" || item?.isDir}
            <!-- Writable Toggle for folders -->
            <div class="option-row">
              <div class="option-text">
                <span class="option-title">{$_("allow_uploads_editing", {}, "Allow Uploads & Editing")}</span>
                <span class="option-desc">{$_("allow_uploads_desc", {}, "Grant guests permission to upload files into this folder")}</span>
              </div>
              <label class="switch">
                <input type="checkbox" bind:checked={allowWrite} />
                <span class="slider"></span>
              </label>
            </div>
          {/if}

          <!-- Expiration -->
          <div class="option-row">
            <div class="option-text">
              <span class="option-title">{$_("link_expiration", {}, "Link Expiration")}</span>
              <span class="option-desc">{$_("link_expiration_desc", {}, "Automatically disable access after a time limit")}</span>
            </div>
            <select class="select-styled select-input" bind:value={expiration}>
              <option value="0">{$_("never_expires", {}, "Never Expires")}</option>
              <option value="86400000">{$_("expires_1_day", {}, "1 Day (24 Hours)")}</option>
              <option value="604800000">{$_("expires_7_days", {}, "7 Days (1 Week)")}</option>
              <option value="2592000000">{$_("expires_30_days", {}, "30 Days (1 Month)")}</option>
            </select>
          </div>
        </div>

        {#if errorMsg}
          <div class="alert error">{errorMsg}</div>
        {/if}
        {#if successMsg}
          <div class="alert success">{successMsg}</div>
        {/if}

        {#if isMediaFile && socialAccounts.length > 0}
          <div class="social-publish-section">
            <button
              type="button"
              class="social-header-btn"
              on:click={() => { socialOpen = !socialOpen; }}
              aria-expanded={socialOpen}
            >
              <div class="social-header-left">
                <span class="social-badge-dot"></span>
                <div>
                  <span class="option-title">{$_("share_social_title", {}, "Publish to Social Account")}</span>
                  <span class="option-desc">{$_("share_social_desc", {}, "Upload directly to your connected CivitAI or X accounts")}</span>
                </div>
              </div>
              <svg class="social-chevron {socialOpen ? 'open' : ''}" viewBox="0 0 24 24" width="18" height="18" fill="none" stroke="currentColor" stroke-width="2"><polyline points="6 9 12 15 18 9"/></svg>
            </button>

            {#if socialOpen}
              <div class="social-body">
                <div class="social-field">
                  <label class="social-label" for="social-account-select">{$_("share_social_account", {}, "Account")}</label>
                  <select
                    id="social-account-select"
                    class="select-styled social-select"
                    value={selectedSocialId}
                    on:change={handleSelectSocialAccount}
                    disabled={socialPublishing}
                  >
                    {#each socialAccounts as acc}
                      <option value={acc.id}>{acc.label}</option>
                    {/each}
                  </select>
                </div>

                {#if selectedSocialAccount?.platform === "civitai"}
                  <div class="social-field">
                    <label class="social-label" for="social-title-input">{$_("share_social_post_title", {}, "Post Title")}</label>
                    <input
                      id="social-title-input"
                      class="text-input"
                      type="text"
                      placeholder={$_("share_social_post_title_ph", {}, "Optional title...")}
                      bind:value={socialTitle}
                      disabled={socialPublishing}
                    />
                  </div>
                {/if}

                <div class="social-field">
                  <label class="social-label" for="social-caption-input">
                    {$_("share_social_caption", {}, "Caption")}
                    {#if selectedSocialAccount?.platform === "x"}
                      <span class="social-char-count">({socialCaption.length}/280)</span>
                    {/if}
                  </label>
                  <textarea
                    id="social-caption-input"
                    class="text-input social-textarea"
                    rows="2"
                    maxlength={selectedSocialAccount?.platform === "x" ? 280 : 2000}
                    placeholder={$_("share_social_caption_ph", {}, "Write a caption or description...")}
                    bind:value={socialCaption}
                    disabled={socialPublishing}
                  ></textarea>
                </div>

                {#if selectedSocialAccount?.platform === "civitai"}
                  <div class="social-field">
                    <label class="social-label" for="social-tags-input">{$_("share_social_tags", {}, "Tags")}</label>
                    <input
                      id="social-tags-input"
                      class="text-input"
                      type="text"
                      placeholder={$_("share_social_tags_ph", {}, "portrait, photography, style")}
                      bind:value={socialTags}
                      disabled={socialPublishing}
                    />
                  </div>
                  <div class="option-row compact">
                    <span class="option-desc">{$_("share_social_include_meta", {}, "Include generation metadata & LoRA links")}</span>
                    <label class="switch">
                      <input type="checkbox" bind:checked={socialIncludeMeta} disabled={socialPublishing} />
                      <span class="slider"></span>
                    </label>
                  </div>
                {/if}

                {#if socialError}
                  <div class="alert error">{socialError}</div>
                {/if}
                {#if socialPublishedUrl || socialPublishedLabel}
                  <div class="alert success social-success-row">
                    <span>{$_("share_social_published", {}, "Published!")} ({socialPublishedLabel})</span>
                    {#if socialPublishedUrl}
                      <a href={socialPublishedUrl} target="_blank" rel="noopener noreferrer" class="social-open-link">
                        {$_("share_social_open_post", {}, "Open post")} ↗
                      </a>
                    {/if}
                  </div>
                {/if}

                <div class="social-actions">
                  <button
                    type="button"
                    class="btn-social-publish"
                    on:click={handlePublishSocial}
                    disabled={socialPublishing || !selectedSocialAccount}
                  >
                    {socialPublishing
                      ? $_("share_social_publishing", {}, "Publishing...")
                      : $_("share_social_publish", {}, "Publish Now")}
                  </button>
                </div>
              </div>
            {/if}
          </div>
        {/if}
      {/if}
    </div>

    <!-- Footer -->
    <div class="modal-footer">
      {#if existingShareId}
        <button class="btn-danger" on:click={handleRevoke} disabled={saving}>
          {saving ? $_("revoking", {}, "Revoking...") : $_("revoke_share", {}, "Revoke Link")}
        </button>
      {/if}
      <div class="footer-spacer"></div>
      <button class="btn-cancel" on:click={() => dispatch("close")}>{$_("close", {}, "Close")}</button>
      <button class="btn-primary" on:click={handleCreateOrUpdate} disabled={saving || loading}>
        {saving ? $_("saving", {}, "Saving...") : (existingShareId ? $_("update_share", {}, "Update Share") : $_("create_link", {}, "Create Link"))}
      </button>
    </div>
  </div>
</div>

<style>
  .modal-backdrop {
    position: fixed;
    top: 0;
    left: 0;
    right: 0;
    bottom: 0;
    background: rgba(0, 0, 0, 0.6);
    backdrop-filter: blur(4px);
    display: flex;
    align-items: center;
    justify-content: center;
    z-index: 9999;
    padding: 16px;
  }

  .modal-card {
    width: 100%;
    max-width: 520px;
    border-radius: 16px;
    overflow: hidden;
    display: flex;
    flex-direction: column;
    box-shadow: 0 20px 48px rgba(0, 0, 0, 0.25);
    border: 1px solid rgba(139, 128, 163, 0.2);
    animation: modalAppear 0.2s cubic-bezier(0.16, 1, 0.3, 1);
  }

  @keyframes modalAppear {
    from { opacity: 0; transform: scale(0.96) translateY(8px); }
    to { opacity: 1; transform: scale(1) translateY(0); }
  }

  .modal-card.light-theme {
    background: #ffffff;
    color: #151821;
    border-color: #D8DCE8;
  }

  .modal-card.dark-theme {
    background: #1F2430;
    color: #ffffff;
    border-color: #32394B;
  }

  .modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 18px 20px;
    border-bottom: 1px solid rgba(139, 128, 163, 0.15);
  }

  .light-theme .modal-header {
    border-bottom-color: #D8DCE8;
  }

  .dark-theme .modal-header {
    border-bottom-color: #32394B;
  }

  .header-info {
    display: flex;
    align-items: center;
    gap: 12px;
  }

  .header-icon {
    width: 40px;
    height: 40px;
    border-radius: 10px;
    background: rgba(123, 134, 196, 0.15);
    color: #5863A6;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .modal-title {
    font-size: 16px;
    font-weight: 600;
    margin: 0;
  }

  .modal-sub {
    font-size: 12px;
    color: #7E869B;
    margin: 2px 0 0 0;
  }

  .close-btn {
    background: transparent;
    border: none;
    cursor: pointer;
    color: #7E869B;
    padding: 6px;
    border-radius: 8px;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .close-btn:hover {
    background: rgba(139, 128, 163, 0.15);
    color: inherit;
  }

  .modal-body {
    padding: 20px;
    display: flex;
    flex-direction: column;
    gap: 16px;
    max-height: 74vh;
    overflow-y: auto;
  }

  .loading-wrap {
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 30px;
    gap: 12px;
    color: #7E869B;
  }

  .spinner {
    width: 32px;
    height: 32px;
    border: 3px solid rgba(139, 128, 163, 0.2);
    border-top-color: #5863A6;
    border-radius: 50%;
    animation: spin 0.8s linear infinite;
  }

  @keyframes spin {
    to { transform: rotate(360deg); }
  }

  .share-link-section {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .section-label {
    font-size: 13px;
    font-weight: 600;
  }

  .link-input-group {
    display: flex;
    gap: 8px;
  }

  .link-input {
    flex: 1;
    padding: 9px 12px;
    border-radius: 8px;
    font-family: monospace;
    font-size: 13px;
    border: 1px solid rgba(139, 128, 163, 0.3);
    background: rgba(139, 128, 163, 0.08);
    color: inherit;
  }

  .btn-copy {
    padding: 9px 16px;
    background: #5863A6;
    color: #ffffff;
    border: none;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    white-space: nowrap;
    transition: background 0.15s;
  }

  .btn-copy:hover {
    background: #3D467A;
  }

  .link-help {
    font-size: 12px;
    color: #7E869B;
    margin: 0;
  }

  .options-group {
    display: flex;
    flex-direction: column;
    gap: 14px;
    padding-top: 6px;
  }

  .option-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 12px;
  }

  .option-text {
    display: flex;
    flex-direction: column;
    gap: 2px;
  }

  .option-title {
    font-size: 13px;
    font-weight: 500;
  }

  .option-desc {
    font-size: 11px;
    color: #7E869B;
  }

  .password-input-wrap {
    margin-top: -6px;
  }

  .text-input {
    width: 100%;
    padding: 8px 12px;
    border-radius: 8px;
    border: 1px solid rgba(139, 128, 163, 0.3);
    background: rgba(139, 128, 163, 0.08);
    color: inherit;
    font-size: 13px;
    box-sizing: border-box;
  }

  .select-input {
    appearance: none;
    -webkit-appearance: none;
    -moz-appearance: none;
    padding: 7px 32px 7px 10px;
    border-radius: 8px;
    border: 1px solid rgba(139, 128, 163, 0.3);
    background-color: rgba(139, 128, 163, 0.08);
    background-repeat: no-repeat;
    background-position: right 10px center;
    background-size: 13px 13px;
    background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='13' height='13' viewBox='0 0 24 24' fill='none' stroke='%238B80A3' stroke-width='2.5' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpolyline points='6 9 12 15 18 9'%3E%3C/polyline%3E%3C/svg%3E");
    color: inherit;
    font-size: 13px;
    cursor: pointer;
  }

  .select-input option {
    background-color: #1F2430;
    color: #ffffff;
  }

  :global(.light-theme) .select-input option,
  :global(html:not(.omd-dark)) .select-input option {
    background-color: #ffffff;
    color: #151821;
  }

  /* Switches */
  .switch {
    position: relative;
    display: inline-block;
    width: 38px;
    height: 22px;
    flex-shrink: 0;
  }

  .switch input {
    opacity: 0;
    width: 0;
    height: 0;
  }

  .slider {
    position: absolute;
    cursor: pointer;
    top: 0;
    left: 0;
    right: 0;
    bottom: 0;
    background-color: rgba(139, 128, 163, 0.3);
    transition: 0.2s;
    border-radius: 22px;
  }

  .slider:before {
    position: absolute;
    content: "";
    height: 16px;
    width: 16px;
    left: 3px;
    bottom: 3px;
    background-color: white;
    transition: 0.2s;
    border-radius: 50%;
  }

  input:checked + .slider {
    background-color: #5863A6;
  }

  input:checked + .slider:before {
    transform: translateX(16px);
  }

  .alert {
    padding: 10px 14px;
    border-radius: 8px;
    font-size: 13px;
  }

  .alert.error {
    background: rgba(248, 59, 66, 0.12);
    color: #f83b42;
    border: 1px solid rgba(248, 59, 66, 0.25);
  }

  .alert.success {
    background: rgba(41, 204, 84, 0.12);
    color: #29cc54;
    border: 1px solid rgba(41, 204, 84, 0.25);
  }

  /* Modal Footer */
  .modal-footer {
    display: flex;
    align-items: center;
    padding: 14px 20px;
    border-top: 1px solid rgba(139, 128, 163, 0.15);
    gap: 10px;
  }

  .light-theme .modal-footer {
    border-top-color: #D8DCE8;
  }

  .dark-theme .modal-footer {
    border-top-color: #32394B;
  }

  .footer-spacer {
    flex: 1;
  }

  .btn-primary {
    padding: 9px 18px;
    background: #5863A6;
    color: #ffffff;
    border: none;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s;
  }

  .btn-primary:hover {
    background: #7B86C4;
  }

  .btn-cancel {
    padding: 9px 14px;
    background: transparent;
    border: 1px solid rgba(139, 128, 163, 0.25);
    color: inherit;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
  }

  .btn-danger {
    padding: 9px 14px;
    background: rgba(239, 68, 68, 0.12);
    border: 1px solid rgba(239, 68, 68, 0.3);
    color: #ef4444;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 500;
    cursor: pointer;
  }

  .btn-danger:hover {
    background: rgba(239, 68, 68, 0.2);
  }

  /* Direct Social Publishing Section */
  .social-publish-section {
    border-radius: 12px;
    border: 1px solid rgba(139, 128, 163, 0.22);
    overflow: hidden;
  }

  .light-theme .social-publish-section {
    background: #F6F8FC;
    border-color: #D8DCE8;
  }

  .dark-theme .social-publish-section {
    background: #171B24;
    border-color: #32394B;
  }

  .social-header-btn {
    width: 100%;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 12px 14px;
    background: transparent;
    border: none;
    color: inherit;
    cursor: pointer;
    text-align: left;
  }

  .social-header-btn:hover {
    background: rgba(123, 134, 196, 0.08);
  }

  .social-header-left {
    display: flex;
    align-items: center;
    gap: 10px;
  }

  .social-header-left .option-title,
  .social-header-left .option-desc {
    display: block;
  }

  .social-badge-dot {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    background: #EC4899;
    flex-shrink: 0;
  }

  .social-chevron {
    color: #7E869B;
    transition: transform 0.18s ease;
    flex-shrink: 0;
  }

  .social-chevron.open {
    transform: rotate(180deg);
  }

  .social-body {
    padding: 0 14px 14px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    border-top: 1px solid rgba(139, 128, 163, 0.15);
    padding-top: 12px;
  }

  .light-theme .social-body {
    border-top-color: #D8DCE8;
  }

  .dark-theme .social-body {
    border-top-color: #32394B;
  }

  .social-field {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .social-label {
    font-size: 12px;
    font-weight: 500;
    color: #7E869B;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }

  .social-char-count {
    font-size: 11px;
    opacity: 0.85;
  }

  .social-select {
    width: 100%;
    padding: 8px 10px;
    border-radius: 8px;
    font-size: 13px;
    border: 1px solid rgba(139, 128, 163, 0.25);
  }

  .light-theme .social-select {
    background: #ffffff;
    color: #151821;
    border-color: #D8DCE8;
  }

  .dark-theme .social-select {
    background: #1F2430;
    color: #ffffff;
    border-color: #32394B;
  }

  .social-textarea {
    resize: vertical;
    min-height: 54px;
    font-family: inherit;
  }

  .option-row.compact {
    padding: 2px 0;
  }

  .social-success-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }

  .social-open-link {
    color: inherit;
    font-weight: 600;
    text-decoration: underline;
  }

  .social-actions {
    display: flex;
    justify-content: flex-end;
    margin-top: 2px;
  }

  .btn-social-publish {
    padding: 8px 16px;
    background: #EC4899;
    color: #ffffff;
    border: none;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: opacity 0.15s;
  }

  .btn-social-publish:hover:not(:disabled) {
    opacity: 0.9;
  }

  .btn-social-publish:disabled {
    opacity: 0.5;
    cursor: not-allowed;
  }
</style>
