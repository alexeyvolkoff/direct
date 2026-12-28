<script>
  /**
   * PdfCraftEditor — full Rust/WASM PDF viewer & editor (storytold/pdfcraft v0.23.2)
   * embedded via the official upstream `craft-web-host` bridge (`?host=parent`).
   *
   *   → parent: {type:"pdfcraft:ready"}, {type:"pdfcraft:save", name, saveAs, bytes},
   *             {type:"pdfcraft:dirty", dirty}, {type:"pdfcraft:docClosed"},
   *             {type:"pdfcraft:failed", error}
   *   ← app:    {type:"pdfcraft:open", name, bytes}
   *
   * Includes a compact floating top-right bar with:
   *   - ✍️ DirectSign (launches our P2P multi-signer e-signature modal on this PDF)
   *   - ✕ Close (with native Direct unsaved-changes confirmation modal — never browser confirm/alert)
   * Automatically falls back to lightweight PdfViewer (pdf.js) if PDFCraft WASM fails or isn't bundled.
   */
  import { onMount, onDestroy, createEventDispatcher } from 'svelte';
  import { _ } from '../lib/i18n/index.js';

  export let filename = 'document.pdf';
  export let filePath = '';
  export let bytes = null; // ArrayBuffer / Uint8Array of the PDF
  export let activeDevice = null;
  export let authorName = '';
  export let isDarkTheme = true;

  const dispatch = createEventDispatcher();

  const PC_BASE = '/pdfcraft/v0.23.2/';

  let frame;
  let ready = false;
  let isDirty = false;
  let showUnsavedModal = false;
  let toastText = '';
  let toastType = 'info'; // 'info' | 'error'
  let toastTimer = null;
  let startupTimer = null;
  let latestBytes = bytes;

  $: if (bytes && !latestBytes) {
    latestBytes = bytes;
  }

  function showInlineToast(msg, type = 'info') {
    toastText = msg;
    toastType = type;
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      toastText = '';
    }, 4000);
  }

  function cleanDevicePath(p) {
    if (!p || p === '~') return '/';
    let devPath = p;
    if (devPath.startsWith('~/')) devPath = '/' + devPath.slice(2);
    else if (!devPath.startsWith('/')) devPath = '/' + devPath;
    return devPath;
  }

  function arrayBufferToBase64(buffer) {
    const arr = buffer instanceof Uint8Array ? buffer : new Uint8Array(buffer);
    const chunk = 0x8000;
    let binary = '';
    for (let i = 0; i < arr.length; i += chunk) {
      binary += String.fromCharCode.apply(null, arr.subarray(i, i + chunk));
    }
    return btoa(binary);
  }

  function post(msg) {
    if (frame && frame.contentWindow) {
      frame.contentWindow.postMessage(msg, window.location.origin);
    }
  }

  function postOpen() {
    ready = true;
    if (startupTimer) {
      clearTimeout(startupTimer);
      startupTimer = null;
    }
    const src = latestBytes || bytes;
    if (src) {
      const ab = src instanceof ArrayBuffer ? src : src.buffer.slice(src.byteOffset, src.byteOffset + src.byteLength);
      post({ type: 'pdfcraft:open', name: filename, bytes: ab });
    }
  }

  async function handleBridgeSave(m) {
    try {
      const name = m.name || filename;
      const ext = (name.split('.').pop() || '').toLowerCase();
      let target = cleanDevicePath(filePath || filename);
      const origExt = ((filePath || filename).split('.').pop() || '').toLowerCase();
      if (ext && ext !== origExt) target = target.replace(/\.[^/.]+$/, '') + '.' + ext;
      if (m.bytes) {
        latestBytes = m.bytes;
      }
      if (activeDevice && activeDevice.drive && typeof activeDevice.drive.writeFileChunked === 'function') {
        const base64 = arrayBufferToBase64(m.bytes);
        await activeDevice.drive.writeFileChunked(target, base64);
        isDirty = false;
        showInlineToast($_('saved_successfully', {}, 'Saved') + ` · ${name}`, 'info');
        dispatch('save', { filename: name, filePath: target, bytes: m.bytes });
      } else {
        throw new Error($_('no_device_drive', {}, 'No device drive to write to'));
      }
    } catch (err) {
      console.error('[PdfCraftEditor] save failed:', err);
      showInlineToast(
        $_('save_failed', {}, 'Save failed') + ': ' + ((err && err.message) || err),
        'error'
      );
    }
  }

  function onMessage(e) {
    const m = e.data;
    if (!m || typeof m !== 'object' || typeof m.type !== 'string' || !m.type.startsWith('pdfcraft:')) return;
    if (e.source !== frame?.contentWindow) return;
    switch (m.type) {
      case 'pdfcraft:ready':
        postOpen();
        break;
      case 'pdfcraft:save':
        handleBridgeSave(m);
        break;
      case 'pdfcraft:dirty':
        isDirty = Boolean(m.dirty);
        break;
      case 'pdfcraft:docClosed':
        dispatch('close');
        break;
      case 'pdfcraft:failed':
        if (startupTimer) clearTimeout(startupTimer);
        dispatch('failed', { name: filename, path: filePath, error: m.error || 'PDFCraft failed to start' });
        break;
    }
  }

  function handleRequestClose() {
    if (isDirty) {
      showUnsavedModal = true;
    } else {
      dispatch('close');
    }
  }

  function handleOpenDirectSign() {
    const src = latestBytes || bytes;
    let blobUrl = '';
    if (src) {
      const blob = new Blob([src], { type: 'application/pdf' });
      blobUrl = URL.createObjectURL(blob);
    }
    dispatch('sign', { blobUrl });
  }

  function handleSwitchQuickView() {
    dispatch('fallback-viewer');
  }

  function handleKeydown(e) {
    if (e.key === 'Escape' && showUnsavedModal) {
      showUnsavedModal = false;
    }
  }

  $: iframeSrc = PC_BASE + 'index.html?host=parent' + (authorName ? '&author=' + encodeURIComponent(authorName) : '');

  onMount(async () => {
    window.addEventListener('message', onMessage);
    window.addEventListener('keydown', handleKeydown);
    // Verify PDFCraft bundle exists on this deployment (skipped on mobile builds).
    // Use GET instead of HEAD because nginx/proxy on disk.direct returns 401 to HEAD on /pdfcraft/.
    try {
      const res = await fetch(PC_BASE + 'index.html', { method: 'GET', cache: 'force-cache' });
      const ct = (res.headers.get('content-type') || '').toLowerCase();
      const html = res.ok && ct.includes('text/html') ? await res.text() : '';
      if (!res.ok || !ct.includes('text/html') || !/pdfcraft/i.test(html)) {
        dispatch('failed', { name: filename, path: filePath, error: 'PDFCraft bundle not available' });
        return;
      }
    } catch (_) {
      dispatch('failed', { name: filename, path: filePath, error: 'PDFCraft bundle unreachable' });
      return;
    }
    // Safety net if WASM/WebGL2 stalls without posting pdfcraft:failed
    startupTimer = setTimeout(() => {
      if (!ready) {
        dispatch('failed', { name: filename, path: filePath, error: 'PDFCraft startup timeout' });
      }
    }, 45000);
  });

  onDestroy(() => {
    window.removeEventListener('message', onMessage);
    window.removeEventListener('keydown', handleKeydown);
    if (startupTimer) clearTimeout(startupTimer);
    if (toastTimer) clearTimeout(toastTimer);
  });
</script>

<div class="pc-wrap {isDarkTheme ? 'dark-theme' : 'light-theme'}">
  {#if !ready}
    <div class="pc-loading-overlay">
      <div class="pc-spinner"></div>
      <div class="pc-loading-title">PDFCraft · {filename}</div>
      <button type="button" class="pc-quick-fallback-btn" on:click={handleSwitchQuickView}>
        ⚡ {$_('pdf_quick_view', {}, 'Open in Quick Viewer')}
      </button>
    </div>
  {/if}

  <div class="pc-floating-bar">
    <button
      type="button"
      class="pc-pill-btn pc-sign-btn"
      title={$_('ds_send_for_sig', {}, 'Send for Signature')}
      on:click={handleOpenDirectSign}
    >
      ✍️ <span>DirectSign</span>
    </button>
    <button
      type="button"
      class="pc-pill-btn pc-close-btn"
      title={$_('close', {}, 'Close')}
      aria-label={$_('close', {}, 'Close')}
      on:click={handleRequestClose}
    >
      ✕
    </button>
  </div>

  {#if toastText}
    <div class="pc-toast" class:is-error={toastType === 'error'}>
      {toastText}
    </div>
  {/if}

  <iframe
    bind:this={frame}
    src={iframeSrc}
    title={filename}
    class="pc-frame"
  ></iframe>

  {#if showUnsavedModal}
    <!-- svelte-ignore a11y-click-events-have-key-events -->
    <!-- svelte-ignore a11y-no-static-element-interactions -->
    <div class="pc-modal-backdrop" on:click={() => (showUnsavedModal = false)}>
      <div class="pc-modal-box" on:click|stopPropagation>
        <h3>{$_('unsaved_changes_title', {}, 'Unsaved changes')}</h3>
        <p>{$_('pdfcraft_unsaved_desc', {}, 'You have unsaved edits in this PDF. Press Ctrl+S inside PDFCraft to save first, or close without saving.')}</p>
        <div class="pc-modal-actions">
          <button type="button" class="pc-btn-secondary" on:click={() => (showUnsavedModal = false)}>
            {$_('cancel', {}, 'Cancel')}
          </button>
          <button type="button" class="pc-btn-danger" on:click={() => { showUnsavedModal = false; dispatch('close'); }}>
            {$_('close_without_saving', {}, 'Close without saving')}
          </button>
        </div>
      </div>
    </div>
  {/if}
</div>

<style>
  .pc-wrap {
    position: relative;
    width: 100%;
    height: 100%;
    background: #19191c;
  }
  .pc-wrap.light-theme {
    background: #f1f1f3;
  }
  .pc-frame {
    display: block;
    width: 100%;
    height: 100%;
    border: 0;
    background: transparent;
  }
  .pc-loading-overlay {
    position: absolute;
    inset: 0;
    z-index: 20;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    gap: 14px;
    background: rgba(22, 19, 31, 0.92);
    color: #ece7f6;
  }
  .pc-wrap.light-theme .pc-loading-overlay {
    background: rgba(248, 247, 252, 0.94);
    color: #1e1b4b;
  }
  .pc-spinner {
    width: 34px;
    height: 34px;
    border-radius: 50%;
    border: 3px solid rgba(168, 85, 247, 0.25);
    border-top-color: #a855f7;
    animation: pcSpin 0.8s linear infinite;
  }
  @keyframes pcSpin {
    to { transform: rotate(360deg); }
  }
  .pc-loading-title {
    font-size: 14px;
    font-weight: 600;
    opacity: 0.9;
  }
  .pc-quick-fallback-btn {
    padding: 7px 14px;
    border-radius: 10px;
    border: 1px solid rgba(168, 85, 247, 0.4);
    background: rgba(124, 58, 237, 0.16);
    color: inherit;
    font-size: 12.5px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s ease;
  }
  .pc-quick-fallback-btn:hover {
    background: rgba(124, 58, 237, 0.28);
  }
  .pc-floating-bar {
    position: absolute;
    top: 6px;
    right: 10px;
    z-index: 30;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .pc-pill-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    height: 28px;
    padding: 0 10px;
    border-radius: 8px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    border: 1px solid rgba(196, 184, 219, 0.28);
    background: rgba(24, 20, 36, 0.88);
    color: #f3effb;
    backdrop-filter: blur(8px);
    box-shadow: 0 4px 12px rgba(0, 0, 0, 0.28);
    transition: all 0.15s ease;
  }
  .pc-wrap.light-theme .pc-pill-btn {
    background: rgba(255, 255, 255, 0.92);
    color: #1e1b4b;
    border-color: rgba(124, 58, 237, 0.25);
    box-shadow: 0 3px 10px rgba(30, 27, 75, 0.12);
  }
  .pc-sign-btn {
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.92), rgba(168, 85, 247, 0.92));
    color: #ffffff !important;
    border-color: rgba(192, 132, 252, 0.55);
  }
  .pc-sign-btn:hover {
    filter: brightness(1.08);
  }
  .pc-close-btn {
    width: 28px;
    padding: 0;
    justify-content: center;
  }
  .pc-close-btn:hover {
    background: rgba(239, 68, 68, 0.85);
    border-color: rgba(239, 68, 68, 0.9);
    color: #ffffff;
  }
  .pc-toast {
    position: absolute;
    bottom: 18px;
    right: 18px;
    z-index: 35;
    padding: 9px 14px;
    border-radius: 10px;
    font-size: 12.5px;
    font-weight: 600;
    background: rgba(16, 185, 129, 0.94);
    color: #ffffff;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35);
  }
  .pc-toast.is-error {
    background: rgba(220, 38, 38, 0.95);
  }
  .pc-modal-backdrop {
    position: absolute;
    inset: 0;
    z-index: 40;
    background: rgba(9, 8, 16, 0.68);
    backdrop-filter: blur(6px);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 16px;
  }
  .pc-modal-box {
    width: 100%;
    max-width: 400px;
    border-radius: 16px;
    padding: 20px;
    background: #1a1626;
    border: 1px solid rgba(196, 184, 219, 0.22);
    color: #f3effb;
    box-shadow: 0 20px 50px rgba(0, 0, 0, 0.5);
  }
  .pc-wrap.light-theme .pc-modal-box {
    background: #ffffff;
    border-color: #ddd6eb;
    color: #1e1b4b;
  }
  .pc-modal-box h3 {
    margin: 0 0 8px;
    font-size: 16px;
    font-weight: 700;
  }
  .pc-modal-box p {
    margin: 0 0 16px;
    font-size: 13px;
    line-height: 1.45;
    opacity: 0.85;
  }
  .pc-modal-actions {
    display: flex;
    justify-content: flex-end;
    gap: 8px;
  }
  .pc-btn-secondary {
    padding: 7px 14px;
    border-radius: 9px;
    border: 1px solid rgba(196, 184, 219, 0.28);
    background: transparent;
    color: inherit;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }
  .pc-btn-danger {
    padding: 7px 14px;
    border-radius: 9px;
    border: none;
    background: #dc2626;
    color: #ffffff;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
  }
</style>
