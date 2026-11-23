<script>
  import { createEventDispatcher } from "svelte";
  import { marked } from "marked";
  import { translate } from "../lib/i18n/index.js";
  import {
    contentModeStore,
    nsfwUnblurStore,
    hasSensitiveReadmeContent,
    hasSensitiveTag,
  } from "../lib/content-mode.js";

  export let markdown = "";
  export let folderTitle = "";
  export let isDarkTheme = true;
  export let resolveMediaUrl = null; // (relPath) => string
  export let resolvePosterUrl = null; // (relPath) => string
  export let isSensitiveMedia = null; // (relPath) => boolean
  export let mediaVersion = 0; // reactive bump when async blob URLs resolve
  export let canShare = false;
  export let canEdit = false;
  export let canPublishCivitai = false;
  export let defaultCollapsed = false;
  export let forceUnblur = false;
  export let isPublicShare = false;
  export let onImageClick = null;
  export let onShare = null;
  export let onSave = null;
  export let onPublishCivitai = null;

  const dispatch = createEventDispatcher();

  const VIDEO_RE = /\.(mp4|webm|mov|m4v|mkv|avi)(?:[?#].*)?$/i;
  const IMAGE_RE = /\.(jpe?g|png|webp|gif|avif|bmp|svg)(?:[?#].*)?$/i;

  let collapsed = defaultCollapsed;
  let revealedPanels = new Set();
  let playingVideos = new Set();
  let videoEls = {};
  let videoStageEls = {};
  let videoMeta = {}; // { [idx]: { currentTime, duration, muted, volume } }
  let isEditing = false;
  let editDraft = "";
  let isSavingEdit = false;
  let editError = "";

  function getVidState(idx) {
    return videoMeta[idx] || { currentTime: 0, duration: 0, muted: false, volume: 1 };
  }

  function updateVidState(idx, patch) {
    videoMeta = {
      ...videoMeta,
      [idx]: { ...getVidState(idx), ...patch },
    };
  }

  function formatVidTime(sec) {
    const s = Number.isFinite(sec) && sec > 0 ? Math.floor(sec) : 0;
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${m}:${r < 10 ? "0" : ""}${r}`;
  }

  function setVideoPlaying(idx, playing) {
    const next = new Set(playingVideos);
    if (playing) next.add(idx);
    else next.delete(idx);
    playingVideos = next;
  }

  function togglePanelVideo(idx, e) {
    if (e) e.stopPropagation();
    const el = videoEls[idx];
    if (!el) return;
    try {
      if (el.paused || el.ended) {
        const p = el.play();
        if (p && typeof p.catch === "function") p.catch(() => {});
      } else {
        el.pause();
      }
    } catch (_) {}
  }

  function stopPanelVideo(idx, e) {
    if (e) e.stopPropagation();
    const el = videoEls[idx];
    if (!el) return;
    try {
      el.pause();
      el.currentTime = 0;
      setVideoPlaying(idx, false);
      updateVidState(idx, { currentTime: 0 });
    } catch (_) {}
  }

  function seekPanelVideo(idx, e) {
    e.stopPropagation();
    const el = videoEls[idx];
    const val = parseFloat(e.currentTarget?.value || "0");
    if (!el || !Number.isFinite(val)) return;
    try {
      el.currentTime = val;
      updateVidState(idx, { currentTime: val });
    } catch (_) {}
  }

  function toggleMutePanelVideo(idx, e) {
    if (e) e.stopPropagation();
    const el = videoEls[idx];
    if (!el) return;
    el.muted = !el.muted;
    if (!el.muted && el.volume === 0) el.volume = 1;
    updateVidState(idx, { muted: el.muted, volume: el.volume });
  }

  function setVolumePanelVideo(idx, e) {
    e.stopPropagation();
    const el = videoEls[idx];
    const val = parseFloat(e.currentTarget?.value || "1");
    if (!el || !Number.isFinite(val)) return;
    el.volume = Math.max(0, Math.min(1, val));
    el.muted = el.volume === 0;
    updateVidState(idx, { volume: el.volume, muted: el.muted });
  }

  function toggleFullscreenPanelVideo(idx, e) {
    if (e) e.stopPropagation();
    const el = videoEls[idx];
    const stage = videoStageEls[idx];
    if (typeof document === "undefined") return;
    try {
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
        return;
      }
      if (stage && typeof stage.requestFullscreen === "function") {
        stage.requestFullscreen().catch(() => {
          if (el && typeof el.requestFullscreen === "function") el.requestFullscreen().catch(() => {});
        });
      } else if (el && typeof el.requestFullscreen === "function") {
        el.requestFullscreen().catch(() => {});
      } else if (el && typeof el.webkitEnterFullscreen === "function") {
        el.webkitEnterFullscreen();
      }
    } catch (_) {}
  }

  $: effectiveMode = $contentModeStore || "work";
  $: unblurredByShortcut = Boolean(forceUnblur || $nsfwUnblurStore);
  $: storyLevelSensitive = Boolean(
    hasSensitiveTag(markdown) || hasSensitiveReadmeContent(markdown)
  );

  function normalizeRelTarget(rawHref = "") {
    const trimmed = String(rawHref || "").trim().split(/\s+/)[0] || "";
    if (/^(?:https?:|data:|blob:)/i.test(trimmed)) {
      return { isExternal: true, url: trimmed, filename: trimmed };
    }
    const clean = trimmed.replace(/^\.\//, "").replace(/^\/+/, "");
    let decoded = clean;
    try {
      decoded = decodeURIComponent(clean.split("?")[0].split("#")[0]);
    } catch (_) {}
    const filename = decoded.split("/").pop() || decoded;
    return { isExternal: false, relPath: decoded, filename };
  }

  function lookupUrl(target, _ver) {
    if (!target) return "";
    if (target.isExternal) return target.url;
    if (typeof resolveMediaUrl === "function") {
      return resolveMediaUrl(target.relPath || target.filename, target.filename) || "";
    }
    return target.relPath || target.filename || "";
  }

  function lookupPoster(target, _ver) {
    if (!target || target.isExternal) return "";
    if (typeof resolvePosterUrl === "function") {
      return resolvePosterUrl(target.relPath || target.filename, target.filename) || "";
    }
    return "";
  }

  function checkPanelSensitive(target, _unblur = unblurredByShortcut, _mode = effectiveMode, _ver = mediaVersion) {
    if (_unblur) return false;
    if (!isPublicShare && _mode === "fun") return false;
    if (storyLevelSensitive) return true;
    if (target && !target.isExternal && typeof isSensitiveMedia === "function") {
      return Boolean(isSensitiveMedia(target.relPath || target.filename, target.filename));
    }
    return false;
  }

  function revealPanel(idx, e) {
    if (e) e.stopPropagation();
    if (isPublicShare) return;
    const next = new Set(revealedPanels);
    next.add(idx);
    revealedPanels = next;
  }

  function isGenericCaption(caption = "", filename = "") {
    const c = String(caption || "").trim();
    if (!c) return true;
    const f = String(filename || "").trim();
    const stem = f.replace(/\.[^/.]+$/, "");
    if (c.toLowerCase() === f.toLowerCase() || c.toLowerCase() === stem.toLowerCase()) {
      return true;
    }
    if (/^(?:image|photo|img|frame|video)[\s_-]*\d*$/i.test(c)) {
      return true;
    }
    return false;
  }

  function sanitizeInlineHtml(html = "", _ver = 0) {
    return String(html || "")
      .replace(/<script[\s\S]*?>[\s\S]*?<\/script>/gi, "")
      .replace(/\son\w+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+)/gi, "")
      .replace(/<img\s+([^>]*?)src=(["'])([^"']+)\2([^>]*)>/gi, (full, pre, q, src, post) => {
        const tgt = normalizeRelTarget(src);
        const resolved = lookupUrl(tgt, _ver);
        if (!resolved) return full;
        if (VIDEO_RE.test(tgt.filename || src)) {
          const poster = lookupPoster(tgt, _ver);
          const posterAttr = poster ? ` poster=${q}${poster}${q}` : "";
          return `<video src=${q}${resolved}${q}${posterAttr} class="omd-comic-video" controls playsinline preload="metadata"></video>`;
        }
        return `<img ${pre}src=${q}${resolved}${q} class="omd-comic-inline-img"${post}>`;
      });
  }

  function parseComicDocument(rawMd = "", fallbackTitle = "", _ver = 0) {
    const cleaned = String(rawMd || "")
      .replace(/<!--[\s\S]*?-->/g, "")
      .replace(/(?:^|\n)\s*(?:#(?:sensitive|nsfw)\s*)+$/gi, "")
      .trim();

    if (!cleaned) {
      return { title: fallbackTitle, blocks: [] };
    }

    const lines = cleaned.split(/\r?\n/);
    let extractedTitle = "";
    let inlineTagline = "";
    let startIdx = 0;

    for (let i = 0; i < lines.length; i++) {
      const t = lines[i].trim();
      if (!t) continue;
      const mH1 = t.match(/^#\s+(.+)$/);
      if (mH1) {
        const rawH1 = mH1[1].trim();
        const splitQuote = rawH1.match(/^([^>]+?)\s+>\s+(.+)$/);
        if (splitQuote) {
          extractedTitle = splitQuote[1].trim();
          inlineTagline = splitQuote[2].trim();
        } else {
          extractedTitle = rawH1;
        }
        startIdx = i + 1;
      }
      break;
    }

    const blocks = [];
    let proseBuffer = inlineTagline ? [`> ${inlineTagline}`] : [];

    const flushProse = () => {
      const mdChunk = proseBuffer.join("\n").trim();
      proseBuffer = [];
      if (!mdChunk) return;
      const rawHtml = marked.parse(mdChunk, { gfm: true, breaks: false, async: false });
      blocks.push({
        type: "prose",
        html: sanitizeInlineHtml(rawHtml, _ver),
      });
    };

    const standaloneMediaRe = /^\s*!\[([^\]]*)\]\(([^)]+)\)\s*$/;
    const standaloneVideoLinkRe = /^\s*\[([^\]]*)\]\(([^)]+\.(?:mp4|webm|mov|m4v|mkv))\)\s*$/i;

    for (let i = startIdx; i < lines.length; i++) {
      const line = lines[i];
      const mImg = line.match(standaloneMediaRe);
      const mVidLink = !mImg ? line.match(standaloneVideoLinkRe) : null;

      if (mImg || mVidLink) {
        const caption = (mImg ? mImg[1] : mVidLink[1]).trim();
        const rawHref = (mImg ? mImg[2] : mVidLink[2]).trim();
        const target = normalizeRelTarget(rawHref);
        const isVideo = VIDEO_RE.test(target.filename || rawHref);
        flushProse();
        blocks.push({
          type: isVideo ? "video" : "image",
          caption,
          showCaption: !isGenericCaption(caption, target.filename),
          target,
        });
      } else {
        // Also split paragraphs that embed `![alt](src)` mid-line
        if (/!\[[^\]]*\]\([^)]+\)/.test(line) && !line.trim().startsWith("`")) {
          let cursor = 0;
          const inlineRe = /!\[([^\]]*)\]\(([^)]+)\)/g;
          let m;
          while ((m = inlineRe.exec(line)) !== null) {
            const before = line.slice(cursor, m.index).trim();
            if (before) proseBuffer.push(before);
            flushProse();
            const caption = (m[1] || "").trim();
            const rawHref = (m[2] || "").trim();
            const target = normalizeRelTarget(rawHref);
            const isVideo = VIDEO_RE.test(target.filename || rawHref);
            blocks.push({
              type: isVideo ? "video" : "image",
              caption,
              showCaption: !isGenericCaption(caption, target.filename),
              target,
            });
            cursor = m.index + m[0].length;
          }
          const after = line.slice(cursor).trim();
          if (after) proseBuffer.push(after);
        } else {
          proseBuffer.push(line);
        }
      }
    }
    flushProse();

    return {
      title: extractedTitle || fallbackTitle || translate("story_modal_title", {}, "Story"),
      blocks,
    };
  }

  $: parsedDoc = parseComicDocument(markdown, folderTitle, mediaVersion);

  function handlePanelClick(block, idx) {
    if (checkPanelSensitive(block.target) && !revealedPanels.has(idx)) {
      if (!isPublicShare) revealPanel(idx);
      return;
    }
    const payload = {
      filename: block.target?.filename || "",
      relPath: block.target?.relPath || "",
      url: lookupUrl(block.target, mediaVersion),
    };
    if (typeof onImageClick === "function") onImageClick(payload);
    dispatch("image-click", payload);
  }

  function triggerShare() {
    if (typeof onShare === "function") onShare();
    dispatch("share");
  }

  function triggerPublishCivitai() {
    if (typeof onPublishCivitai === "function") onPublishCivitai();
    dispatch("publish-civitai");
  }

  function startEditing() {
    editDraft = String(markdown || "");
    editError = "";
    collapsed = false;
    isEditing = true;
  }

  function cancelEditing() {
    if (isSavingEdit) return;
    isEditing = false;
    editError = "";
  }

  async function saveEditing() {
    if (isSavingEdit) return;
    isSavingEdit = true;
    editError = "";
    try {
      if (typeof onSave === "function") {
        await onSave(editDraft);
      }
      dispatch("save", { markdown: editDraft });
      markdown = editDraft;
      isEditing = false;
    } catch (err) {
      editError = err?.message || String(err);
    } finally {
      isSavingEdit = false;
    }
  }
</script>

{#if parsedDoc.blocks.length > 0 || isEditing}
  <section class="omd-story-comic {isDarkTheme ? 'dark-theme' : 'light-theme'}" class:is-collapsed={collapsed && !isEditing}>
    <header class="omd-story-comic-bar">
      <div class="omd-story-comic-heading" on:click={() => { if (!isEditing) collapsed = !collapsed; }} role="button" tabindex="0" on:keydown={(e) => e.key === "Enter" && !isEditing && (collapsed = !collapsed)}>
        <span class="omd-story-badge">📖</span>
        <h1 class="omd-story-title">{parsedDoc.title}</h1>
      </div>

      <div class="omd-story-actions">
        {#if canEdit && !isEditing}
          <button
            type="button"
            class="omd-story-btn edit"
            on:click|stopPropagation={startEditing}
          >
            ✏️ {translate("edit", {}, "Edit")}
          </button>
        {/if}
        {#if canPublishCivitai && !isEditing}
          <button
            type="button"
            class="omd-story-btn civitai"
            on:click|stopPropagation={triggerPublishCivitai}
          >
            🚀 {translate("story_publish_civitai_btn", {}, "Publish to CivitAI")}
          </button>
        {/if}
        {#if canShare && !isEditing}
          <button
            type="button"
            class="omd-story-btn share"
            on:click|stopPropagation={triggerShare}
          >
            🔗 {translate("story_share_link_btn", {}, "Share Link")}
          </button>
        {/if}
        {#if !isEditing}
          <button
            type="button"
            class="omd-story-btn toggle"
            on:click={() => (collapsed = !collapsed)}
            aria-label={collapsed ? "Expand story" : "Collapse story"}
            title={collapsed ? "Expand story" : "Collapse story"}
          >
            {collapsed ? "▾" : "▴"}
          </button>
        {/if}
      </div>
    </header>

    {#if isEditing}
      <div class="omd-comic-editor-wrap" on:click|stopPropagation>
        <textarea
          class="omd-comic-editor-ta"
          bind:value={editDraft}
          disabled={isSavingEdit}
          rows="16"
          spellcheck="true"
        ></textarea>
        {#if editError}
          <div class="omd-comic-editor-error">{editError}</div>
        {/if}
        <div class="omd-comic-editor-actions">
          <button type="button" class="omd-story-btn toggle" disabled={isSavingEdit} on:click={cancelEditing}>
            {translate("cancel", {}, "Cancel")}
          </button>
          <button type="button" class="omd-story-btn save" disabled={isSavingEdit} on:click={saveEditing}>
            {isSavingEdit ? "⏳" : "💾"} {translate("save", {}, "Save")}
          </button>
        </div>
      </div>
    {:else if !collapsed}
      <div class="omd-story-comic-body">
        {#each parsedDoc.blocks as block, idx}
          {#if block.type === "prose"}
            <div class="omd-comic-prose">
              {@html block.html}
            </div>
          {:else if block.type === "video"}
            {@const vidUrl = lookupUrl(block.target, mediaVersion)}
            {@const posterUrl = lookupPoster(block.target, mediaVersion)}
            {@const blurred = checkPanelSensitive(block.target, unblurredByShortcut, effectiveMode, mediaVersion) && !revealedPanels.has(idx)}
            {@const vState = videoMeta[idx] || { currentTime: 0, duration: 0, muted: false, volume: 1 }}
            {@const isPlaying = playingVideos.has(idx)}
            <figure class="omd-comic-panel video-panel">
              <div
                bind:this={videoStageEls[idx]}
                class="omd-comic-stage video-stage"
                class:is-blurred={blurred}
              >
                {#if vidUrl}
                  {#if posterUrl}
                    <div
                      class="omd-comic-backdrop"
                      style="background-image: url('{posterUrl.replace(/'/g, '%27')}');"
                    ></div>
                  {/if}
                  <!-- svelte-ignore a11y-media-has-caption -->
                  <!-- svelte-ignore a11y-click-events-have-key-events -->
                  <!-- svelte-ignore a11y-no-noninteractive-element-interactions -->
                  <video
                    bind:this={videoEls[idx]}
                    class="omd-comic-video"
                    src={vidUrl}
                    poster={posterUrl || undefined}
                    playsinline
                    preload="metadata"
                    on:click={(e) => { if (!blurred) togglePanelVideo(idx, e); }}
                    on:play={() => setVideoPlaying(idx, true)}
                    on:pause={() => setVideoPlaying(idx, false)}
                    on:ended={() => setVideoPlaying(idx, false)}
                    on:loadedmetadata={(e) => updateVidState(idx, { duration: e.currentTarget.duration || 0, volume: e.currentTarget.volume, muted: e.currentTarget.muted })}
                    on:timeupdate={(e) => updateVidState(idx, { currentTime: e.currentTarget.currentTime || 0, duration: e.currentTarget.duration || vState.duration })}
                    on:volumechange={(e) => updateVidState(idx, { volume: e.currentTarget.volume, muted: e.currentTarget.muted })}
                  ></video>
                  {#if !blurred && !isPlaying}
                    <button
                      type="button"
                      class="omd-comic-video-play-btn"
                      aria-label={translate("play", {}, "Play video")}
                      on:click={(e) => togglePanelVideo(idx, e)}
                    >
                      <svg viewBox="0 0 24 24" width="32" height="32" fill="currentColor" aria-hidden="true">
                        <path d="M8 5.14v13.72a1 1 0 0 0 1.53.85l11.02-6.86a1 1 0 0 0 0-1.7L9.53 4.29A1 1 0 0 0 8 5.14z" />
                      </svg>
                    </button>
                  {/if}
                  {#if !blurred}
                    <!-- svelte-ignore a11y-click-events-have-key-events -->
                    <!-- svelte-ignore a11y-no-static-element-interactions -->
                    <div class="omd-comic-video-controls" on:click|stopPropagation>
                      <button
                        type="button"
                        class="omd-vc-btn"
                        title={isPlaying ? translate("pause", {}, "Pause") : translate("play", {}, "Play")}
                        aria-label={isPlaying ? translate("pause", {}, "Pause") : translate("play", {}, "Play")}
                        on:click={(e) => togglePanelVideo(idx, e)}
                      >
                        {#if isPlaying}
                          <svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>
                        {:else}
                          <svg viewBox="0 0 24 24" width="16" height="16" fill="currentColor"><path d="M8 5.14v13.72a1 1 0 0 0 1.53.85l11.02-6.86a1 1 0 0 0 0-1.7L9.53 4.29A1 1 0 0 0 8 5.14z"/></svg>
                        {/if}
                      </button>
                      <button
                        type="button"
                        class="omd-vc-btn"
                        title={translate("stop", {}, "Stop")}
                        aria-label={translate("stop", {}, "Stop")}
                        on:click={(e) => stopPanelVideo(idx, e)}
                      >
                        <svg viewBox="0 0 24 24" width="15" height="15" fill="currentColor"><rect x="6" y="6" width="12" height="12" rx="1.5"/></svg>
                      </button>
                      <input
                        type="range"
                        class="omd-vc-seek"
                        min="0"
                        max={vState.duration || 100}
                        step="0.05"
                        value={vState.currentTime || 0}
                        aria-label="Seek"
                        on:input={(e) => seekPanelVideo(idx, e)}
                      />
                      <span class="omd-vc-time">
                        {formatVidTime(vState.currentTime)} / {formatVidTime(vState.duration)}
                      </span>
                      <button
                        type="button"
                        class="omd-vc-btn"
                        title={vState.muted ? translate("unmute", {}, "Unmute") : translate("mute", {}, "Mute")}
                        aria-label={vState.muted ? translate("unmute", {}, "Unmute") : translate("mute", {}, "Mute")}
                        on:click={(e) => toggleMutePanelVideo(idx, e)}
                      >
                        {#if vState.muted || vState.volume === 0}
                          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" fill="currentColor"/><line x1="23" y1="9" x2="17" y2="15"/><line x1="17" y1="9" x2="23" y2="15"/></svg>
                        {:else}
                          <svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5" fill="currentColor"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>
                        {/if}
                      </button>
                      <input
                        type="range"
                        class="omd-vc-vol"
                        min="0"
                        max="1"
                        step="0.05"
                        value={vState.muted ? 0 : (vState.volume ?? 1)}
                        aria-label="Volume"
                        on:input={(e) => setVolumePanelVideo(idx, e)}
                      />
                      <button
                        type="button"
                        class="omd-vc-btn"
                        title={translate("fullscreen", {}, "Fullscreen")}
                        aria-label={translate("fullscreen", {}, "Fullscreen")}
                        on:click={(e) => toggleFullscreenPanelVideo(idx, e)}
                      >
                        <svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/></svg>
                      </button>
                    </div>
                  {/if}
                {:else}
                  <div class="omd-comic-placeholder">🎬 {block.target?.filename || "Video"}</div>
                {/if}
                {#if blurred}
                  <button type="button" class="omd-comic-sensitive-shield" class:static-shield={isPublicShare} on:click={(e) => revealPanel(idx, e)}>
                    <span>{isPublicShare ? "🔒 Sensitive" : "🔒 Sensitive frame · Click to reveal"}</span>
                  </button>
                {/if}
              </div>
              {#if block.showCaption}
                <figcaption class="omd-comic-caption">{block.caption}</figcaption>
              {/if}
            </figure>
          {:else if block.type === "image"}
            {@const imgUrl = lookupUrl(block.target, mediaVersion)}
            {@const blurred = checkPanelSensitive(block.target, unblurredByShortcut, effectiveMode, mediaVersion) && !revealedPanels.has(idx)}
            <figure class="omd-comic-panel image-panel">
              <!-- svelte-ignore a11y-click-events-have-key-events -->
              <!-- svelte-ignore a11y-no-static-element-interactions -->
              <div
                class="omd-comic-stage"
                class:clickable={!blurred || !isPublicShare}
                class:is-blurred={blurred}
                on:click={() => handlePanelClick(block, idx)}
              >
                {#if imgUrl}
                  <div
                    class="omd-comic-backdrop"
                    style="background-image: url('{imgUrl.replace(/'/g, '%27')}');"
                  ></div>
                  <img
                    class="omd-comic-img"
                    src={imgUrl}
                    alt={block.caption || block.target?.filename || ""}
                    loading="lazy"
                    decoding="async"
                  />
                {:else}
                  <div class="omd-comic-placeholder">🖼️ {block.target?.filename || ""}</div>
                {/if}
                {#if blurred}
                  <button type="button" class="omd-comic-sensitive-shield" class:static-shield={isPublicShare} on:click={(e) => revealPanel(idx, e)}>
                    <span>{isPublicShare ? "🔒 Sensitive" : "🔒 Sensitive frame · Click to reveal"}</span>
                  </button>
                {/if}
              </div>
              {#if block.showCaption}
                <figcaption class="omd-comic-caption">{block.caption}</figcaption>
              {/if}
            </figure>
          {/if}
        {/each}
      </div>
    {/if}
  </section>
{/if}

<style>
  .omd-story-comic {
    width: 100%;
    max-width: 980px;
    margin: 10px auto 22px;
    border-radius: 18px;
    overflow: hidden;
    box-sizing: border-box;
    transition: box-shadow 0.2s ease;
  }

  .omd-story-comic.dark-theme {
    background: linear-gradient(180deg, rgba(24, 24, 34, 0.94) 0%, rgba(17, 17, 25, 0.92) 100%);
    border: 1px solid rgba(255, 255, 255, 0.09);
    color: #ececf4;
    box-shadow: 0 14px 40px rgba(0, 0, 0, 0.34);
  }

  .omd-story-comic.light-theme {
    background: linear-gradient(180deg, #ffffff 0%, #faf9fc 100%);
    border: 1px solid rgba(15, 23, 42, 0.1);
    color: #1e293b;
    box-shadow: 0 10px 30px rgba(15, 23, 42, 0.07);
  }

  .omd-story-comic-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 16px 22px;
    border-bottom: 1px solid rgba(128, 128, 150, 0.14);
    flex-wrap: wrap;
  }

  .omd-story-comic.is-collapsed .omd-story-comic-bar {
    border-bottom: none;
  }

  .omd-story-comic-heading {
    display: flex;
    align-items: center;
    gap: 10px;
    min-width: 0;
    flex: 1;
    cursor: pointer;
  }

  .omd-story-badge {
    font-size: 20px;
    line-height: 1;
    flex-shrink: 0;
  }

  .omd-story-title {
    margin: 0;
    font-size: clamp(18px, 2.3vw, 25px);
    font-weight: 800;
    letter-spacing: -0.02em;
    line-height: 1.25;
    overflow: hidden;
    text-overflow: ellipsis;
  }

  .omd-story-actions {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-shrink: 0;
  }

  .omd-story-btn {
    appearance: none;
    border: 1px solid rgba(139, 92, 246, 0.32);
    background: rgba(139, 92, 246, 0.12);
    color: inherit;
    border-radius: 999px;
    padding: 6px 13px;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    transition: background 0.15s ease, transform 0.12s ease;
  }

  .omd-story-btn:hover {
    background: rgba(139, 92, 246, 0.24);
    transform: translateY(-1px);
  }

  .omd-story-btn.civitai {
    background: linear-gradient(135deg, rgba(59, 130, 246, 0.22), rgba(139, 92, 246, 0.28));
    border-color: rgba(96, 165, 250, 0.45);
  }

  .omd-story-btn.toggle {
    padding: 6px 10px;
    border-color: rgba(128, 128, 150, 0.25);
    background: rgba(128, 128, 150, 0.1);
  }

  .omd-story-btn.edit {
    border-color: rgba(128, 128, 150, 0.32);
    background: rgba(128, 128, 150, 0.14);
  }

  .omd-story-btn.save {
    background: linear-gradient(135deg, #7c3aed, #6d28d9);
    border-color: transparent;
    color: #fff;
  }

  .omd-comic-editor-wrap {
    padding: 16px 20px 20px;
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .omd-comic-editor-ta {
    width: 100%;
    min-height: 280px;
    box-sizing: border-box;
    border-radius: 12px;
    border: 1px solid rgba(139, 92, 246, 0.38);
    background: rgba(12, 12, 20, 0.55);
    color: inherit;
    padding: 12px 14px;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 13.5px;
    line-height: 1.55;
    resize: vertical;
    outline: none;
  }

  .light-theme .omd-comic-editor-ta {
    background: #f8fafc;
    border-color: rgba(109, 40, 217, 0.28);
  }

  .omd-comic-editor-ta:focus {
    border-color: #8b5cf6;
  }

  .omd-comic-editor-error {
    padding: 8px 12px;
    border-radius: 8px;
    background: rgba(239, 68, 68, 0.16);
    border: 1px solid rgba(239, 68, 68, 0.35);
    color: #fca5a5;
    font-size: 12.5px;
  }

  .light-theme .omd-comic-editor-error {
    color: #b91c1c;
  }

  .omd-comic-editor-actions {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 10px;
  }

  .omd-story-comic-body {
    padding: 20px clamp(14px, 3.2vw, 34px) 28px;
    display: flex;
    flex-direction: column;
    gap: 18px;
  }

  .omd-comic-prose {
    max-width: 780px;
    width: 100%;
    margin: 0 auto;
    font-size: 16px;
    line-height: 1.72;
  }

  .omd-comic-prose :global(p) {
    margin: 0 0 12px;
  }

  .omd-comic-prose :global(p:last-child) {
    margin-bottom: 0;
  }

  .omd-comic-prose :global(h2),
  .omd-comic-prose :global(h3) {
    margin: 14px 0 8px;
    font-weight: 750;
    letter-spacing: -0.01em;
    line-height: 1.3;
  }

  .omd-comic-prose :global(h2) {
    font-size: 20px;
  }

  .omd-comic-prose :global(h3) {
    font-size: 17px;
  }

  .omd-comic-prose :global(blockquote) {
    margin: 6px 0 12px;
    padding: 10px 16px;
    border-left: 3px solid #8b5cf6;
    background: rgba(139, 92, 246, 0.08);
    border-radius: 0 10px 10px 0;
    font-style: italic;
    opacity: 0.94;
  }

  .omd-comic-prose :global(hr) {
    border: none;
    height: 1px;
    background: linear-gradient(90deg, transparent, rgba(139, 92, 246, 0.35), transparent);
    margin: 14px 0;
  }

  .omd-comic-prose :global(.omd-comic-inline-img) {
    max-width: 100%;
    border-radius: 12px;
    display: block;
    margin: 12px auto;
  }

  .omd-comic-panel {
    margin: 4px 0 8px;
    width: 100%;
    display: flex;
    flex-direction: column;
    border-radius: 14px;
    overflow: hidden;
    border: 1px solid rgba(128, 128, 150, 0.18);
    background: rgba(10, 10, 16, 0.65);
  }

  .light-theme .omd-comic-panel {
    background: #0f172a;
    border-color: rgba(15, 23, 42, 0.14);
  }

  .omd-comic-stage {
    position: relative;
    width: 100%;
    min-height: 220px;
    max-height: min(74vh, 720px);
    display: flex;
    align-items: center;
    justify-content: center;
    overflow: hidden;
    background: #0b0b12;
  }

  .omd-comic-stage.clickable {
    cursor: zoom-in;
  }

  .omd-comic-backdrop {
    position: absolute;
    inset: -24px;
    background-size: cover;
    background-position: center;
    filter: blur(28px) brightness(0.48) saturate(1.15);
    transform: scale(1.08);
    pointer-events: none;
    z-index: 0;
  }

  .omd-comic-img {
    position: relative;
    z-index: 1;
    display: block;
    width: 100%;
    max-height: min(74vh, 720px);
    object-fit: contain;
    transition: transform 0.22s ease, filter 0.2s ease;
  }

  .omd-comic-stage.clickable:hover .omd-comic-img {
    transform: scale(1.008);
  }

  .omd-comic-video {
    position: relative;
    z-index: 1;
    display: block;
    width: 100%;
    max-height: min(74vh, 720px);
    object-fit: contain;
    background: transparent;
    cursor: pointer;
  }

  .omd-comic-stage.video-stage:fullscreen {
    max-height: 100vh;
    width: 100vw;
    height: 100vh;
    background: #000;
  }

  .omd-comic-stage.video-stage:fullscreen .omd-comic-video {
    max-height: 100vh;
    height: 100%;
  }

  .omd-comic-video-controls {
    position: absolute;
    z-index: 4;
    left: 0;
    right: 0;
    bottom: 0;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 10px 12px 9px;
    background: linear-gradient(180deg, rgba(10, 10, 18, 0) 0%, rgba(10, 10, 18, 0.86) 45%, rgba(10, 10, 18, 0.94) 100%);
    color: #f8fafc;
  }

  .omd-vc-btn {
    appearance: none;
    border: none;
    background: rgba(255, 255, 255, 0.12);
    color: #ffffff;
    width: 30px;
    height: 30px;
    border-radius: 8px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    flex-shrink: 0;
    transition: background 0.14s ease, transform 0.12s ease;
  }

  .omd-vc-btn:hover {
    background: rgba(139, 92, 246, 0.85);
    transform: translateY(-1px);
  }

  .omd-vc-seek {
    flex: 1;
    min-width: 60px;
    accent-color: #8b5cf6;
    cursor: pointer;
    height: 4px;
  }

  .omd-vc-time {
    font-size: 11.5px;
    font-variant-numeric: tabular-nums;
    color: rgba(241, 245, 249, 0.9);
    white-space: nowrap;
    flex-shrink: 0;
  }

  .omd-vc-vol {
    width: 64px;
    accent-color: #8b5cf6;
    cursor: pointer;
    height: 4px;
    flex-shrink: 0;
  }

  @media (max-width: 540px) {
    .omd-vc-vol {
      display: none;
    }
  }

  .omd-comic-video-play-btn {
    position: absolute;
    z-index: 2;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: 68px;
    height: 68px;
    border-radius: 999px;
    border: 2px solid rgba(255, 255, 255, 0.78);
    background: rgba(15, 15, 24, 0.72);
    color: #ffffff;
    display: flex;
    align-items: center;
    justify-content: center;
    padding-left: 4px;
    cursor: pointer;
    box-shadow: 0 10px 30px rgba(0, 0, 0, 0.45);
    backdrop-filter: blur(6px);
    transition: transform 0.16s ease, background 0.16s ease;
  }

  .omd-comic-video-play-btn:hover {
    transform: translate(-50%, -50%) scale(1.08);
    background: rgba(124, 58, 237, 0.88);
  }

  .omd-comic-stage.is-blurred .omd-comic-img,
  .omd-comic-stage.is-blurred .omd-comic-video {
    filter: blur(30px) brightness(0.6);
  }

  .omd-comic-sensitive-shield {
    position: absolute;
    inset: 0;
    z-index: 3;
    border: none;
    background: rgba(10, 10, 18, 0.45);
    color: #fff;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
  }

  .omd-comic-sensitive-shield.static-shield {
    cursor: default;
  }

  .omd-comic-sensitive-shield span {
    padding: 8px 16px;
    border-radius: 999px;
    background: rgba(15, 15, 24, 0.84);
    border: 1px solid rgba(255, 255, 255, 0.2);
  }

  .omd-comic-placeholder {
    padding: 48px 20px;
    color: rgba(255, 255, 255, 0.65);
    font-size: 13.5px;
    text-align: center;
  }

  .omd-comic-caption {
    padding: 10px 16px;
    font-size: 13.5px;
    line-height: 1.45;
    text-align: center;
    background: rgba(15, 15, 24, 0.9);
    color: rgba(236, 236, 246, 0.88);
    border-top: 1px solid rgba(255, 255, 255, 0.07);
  }

  @media (max-width: 640px) {
    .omd-story-comic {
      margin: 6px 0 16px;
      border-radius: 14px;
    }
    .omd-story-comic-bar {
      padding: 12px 14px;
    }
    .omd-story-comic-body {
      padding: 14px 12px 20px;
      gap: 14px;
    }
    .omd-comic-prose {
      font-size: 15px;
    }
    .omd-comic-stage {
      min-height: 180px;
      max-height: 68vh;
    }
    .omd-comic-img,
    .omd-comic-video {
      max-height: 68vh;
    }
  }
</style>
