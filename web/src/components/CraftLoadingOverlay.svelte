<script>
  import { createEventDispatcher } from 'svelte';
  import { _ } from '../lib/i18n/index.js';
  import { formatMB } from '../lib/craft-preloader.js';

  export let appName = 'Craft';
  export let filename = '';
  export let phase = 'checking'; // 'checking' | 'downloading' | 'initializing'
  export let percent = 5;
  export let loadedBytes = 0;
  export let totalBytes = 0;
  export let isDarkTheme = true;
  export let showQuickFallback = false;

  const dispatch = createEventDispatcher();

  $: stageText =
    phase === 'downloading'
      ? (totalBytes > 0
          ? `${$_('craft_downloading_engine', {}, 'Downloading editor engine...')} ${formatMB(loadedBytes)} / ${formatMB(totalBytes)} MB`
          : $_('craft_downloading_engine', {}, 'Downloading editor engine...'))
      : phase === 'initializing'
        ? $_('craft_initializing_wasm', {}, 'Starting WebAssembly engine...')
        : $_('craft_preparing', {}, 'Preparing editor...');
</script>

<div class="cl-overlay {isDarkTheme ? 'dark-theme' : 'light-theme'}">
  <div class="cl-card">
    <div class="cl-head">
      <span class="cl-badge">{appName}</span>
      <span class="cl-pct">{Math.min(99, Math.max(1, Math.round(percent)))}%</span>
    </div>
    {#if filename}
      <div class="cl-file" title={filename}>{filename}</div>
    {/if}
    <div class="cl-track" role="progressbar" aria-valuenow={Math.round(percent)} aria-valuemin="0" aria-valuemax="100">
      <div class="cl-fill" class:is-init={phase === 'initializing'} style="width: {Math.min(100, Math.max(4, percent))}%;"></div>
    </div>
    <div class="cl-status">{stageText}</div>
    {#if showQuickFallback}
      <button type="button" class="cl-fallback-btn" on:click={() => dispatch('fallback')}>
        ⚡ {$_('pdf_quick_view', {}, 'Open in Quick Viewer')}
      </button>
    {/if}
  </div>
</div>

<style>
  .cl-overlay {
    position: absolute;
    inset: 0;
    z-index: 35;
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 20px;
    background: #16141f;
    color: #f4f1fa;
  }

  .cl-overlay.light-theme {
    background: #f1f1f3;
    color: #1e1b4b;
  }

  .cl-card {
    width: min(380px, 90vw);
    padding: 20px 22px;
    border-radius: 16px;
    background: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(196, 184, 219, 0.16);
    box-shadow: 0 18px 42px rgba(0, 0, 0, 0.32);
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .cl-overlay.light-theme .cl-card {
    background: #ffffff;
    border-color: #e2e8f0;
    box-shadow: 0 14px 34px rgba(15, 23, 42, 0.1);
  }

  .cl-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
  }

  .cl-badge {
    padding: 3px 10px;
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 700;
    background: linear-gradient(135deg, rgba(124, 58, 237, 0.34), rgba(168, 85, 247, 0.25));
    border: 1px solid rgba(192, 132, 252, 0.45);
    color: #f3e8ff;
  }

  .cl-overlay.light-theme .cl-badge {
    background: #ede9fe;
    border-color: #c4b5fd;
    color: #5b21b6;
  }

  .cl-pct {
    font-size: 13px;
    font-weight: 700;
    font-variant-numeric: tabular-nums;
    opacity: 0.9;
  }

  .cl-file {
    font-size: 13.5px;
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .cl-track {
    width: 100%;
    height: 7px;
    border-radius: 999px;
    background: rgba(196, 184, 219, 0.16);
    overflow: hidden;
  }

  .cl-overlay.light-theme .cl-track {
    background: #e2e8f0;
  }

  .cl-fill {
    height: 100%;
    border-radius: 999px;
    background: linear-gradient(90deg, #7c3aed, #a855f7, #c084fc);
    transition: width 0.18s ease-out;
  }

  .cl-fill.is-init {
    background: linear-gradient(90deg, #7c3aed 0%, #c084fc 50%, #7c3aed 100%);
    background-size: 200% 100%;
    animation: clShimmer 1.3s linear infinite;
  }

  @keyframes clShimmer {
    from { background-position: 200% 0; }
    to { background-position: 0 0; }
  }

  .cl-status {
    font-size: 12px;
    opacity: 0.78;
    font-variant-numeric: tabular-nums;
  }

  .cl-fallback-btn {
    margin-top: 6px;
    align-self: flex-start;
    padding: 7px 13px;
    border-radius: 9px;
    border: 1px solid rgba(196, 184, 219, 0.28);
    background: rgba(255, 255, 255, 0.06);
    color: inherit;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
  }

  .cl-overlay.light-theme .cl-fallback-btn {
    background: #f8fafc;
    border-color: #cbd5e1;
  }
</style>
