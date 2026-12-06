"""
Self-contained Phone Call UI HTML/CSS/JS for `/ai/voice`.
Supports Direct Brain (Whisper + Ollama + Kokoro TTS) and NVIDIA PersonaPlex 4-bit,
dark & light themes, persona contact picker, voice & model selectors, live chat transcript
with both user & assistant bubbles, barge-in audio rings, and VRAM controls.
"""

VOICE_CALL_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<title>Voice Call · Direct AI</title>
<style>
  :root {
    color-scheme: dark;
    --bg: #0b0f17;
    --bg-elev: #131a26;
    --card: #172030;
    --card-hover: #1e2a3e;
    --border: rgba(255, 255, 255, 0.09);
    --text: #eef3fb;
    --muted: #8b9bb4;
    --accent: #6366f1;
    --accent-soft: rgba(99, 102, 241, 0.16);
    --green: #22c55e;
    --green-glow: rgba(34, 197, 94, 0.35);
    --red: #ef4444;
    --red-glow: rgba(239, 68, 68, 0.35);
    --amber: #f59e0b;
    --shadow: 0 20px 50px rgba(0, 0, 0, 0.45);
  }
  @media (prefers-color-scheme: light) {
    :root:not(.dark) {
      color-scheme: light;
      --bg: #f1f5f9;
      --bg-elev: #ffffff;
      --card: #ffffff;
      --card-hover: #f8fafc;
      --border: rgba(15, 23, 42, 0.1);
      --text: #0f172a;
      --muted: #64748b;
      --accent: #4f46e5;
      --accent-soft: rgba(79, 70, 229, 0.1);
      --green: #16a34a;
      --green-glow: rgba(22, 163, 74, 0.25);
      --red: #dc2626;
      --red-glow: rgba(220, 38, 38, 0.25);
      --amber: #d97706;
      --shadow: 0 18px 45px rgba(15, 23, 42, 0.12);
    }
  }
  :root.light {
    color-scheme: light;
    --bg: #f1f5f9;
    --bg-elev: #ffffff;
    --card: #ffffff;
    --card-hover: #f8fafc;
    --border: rgba(15, 23, 42, 0.1);
    --text: #0f172a;
    --muted: #64748b;
    --accent: #4f46e5;
    --accent-soft: rgba(79, 70, 229, 0.1);
    --green: #16a34a;
    --green-glow: rgba(22, 163, 74, 0.25);
    --red: #dc2626;
    --red-glow: rgba(220, 38, 38, 0.25);
    --amber: #d97706;
    --shadow: 0 18px 45px rgba(15, 23, 42, 0.12);
  }

  * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
  html, body {
    margin: 0;
    padding: 0;
    height: 100%;
    height: 100dvh;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
    -webkit-font-smoothing: antialiased;
    overscroll-behavior: none;
  }
  button { touch-action: manipulation; }

  .app {
    display: grid;
    grid-template-columns: 310px 1fr;
    height: 100vh;
    height: 100dvh;
    overflow: hidden;
    position: relative;
  }

  .sidebar {
    background: var(--bg-elev);
    border-right: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    min-height: 0;
  }
  .sidebar-header {
    padding: 16px 16px 12px;
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .brand {
    display: flex;
    align-items: center;
    gap: 10px;
    font-weight: 700;
    font-size: 15px;
  }
  .brand-badge {
    font-size: 10.5px;
    font-weight: 600;
    padding: 2px 7px;
    border-radius: 999px;
    background: var(--accent-soft);
    color: var(--accent);
  }
  .icon-btn {
    border: 1px solid var(--border);
    background: transparent;
    color: var(--text);
    width: 32px;
    height: 32px;
    border-radius: 8px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: background 0.15s;
  }
  .icon-btn:hover { background: var(--card-hover); }

  .contacts {
    flex: 1;
    overflow-y: auto;
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }
  .contact-card {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px 12px;
    border-radius: 14px;
    border: 1px solid transparent;
    background: transparent;
    color: var(--text);
    cursor: pointer;
    text-align: left;
    width: 100%;
    transition: background 0.15s, border-color 0.15s;
  }
  .contact-card:hover { background: var(--card-hover); }
  .contact-card.selected {
    background: var(--accent-soft);
    border-color: rgba(99, 102, 241, 0.45);
  }
  .contact-avatar-wrap {
    position: relative;
    width: 44px;
    height: 44px;
    border-radius: 50%;
    flex-shrink: 0;
    background: linear-gradient(135deg, var(--accent), #ec4899);
    border: 2px solid var(--border);
    overflow: hidden;
    display: flex;
    align-items: center;
    justify-content: center;
    color: #fff;
    font-weight: 700;
    font-size: 16px;
    user-select: none;
  }
  .contact-avatar {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    opacity: 0;
    transition: opacity 0.22s ease;
  }
  .contact-avatar.loaded { opacity: 1; }
  .contact-meta { min-width: 0; flex: 1; }
  .contact-name {
    font-weight: 600;
    font-size: 14px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .contact-title {
    font-size: 12px;
    color: var(--muted);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    margin-top: 2px;
  }

  .gpu-footer {
    padding: 12px 14px;
    border-top: 1px solid var(--border);
    font-size: 12px;
    color: var(--muted);
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .gpu-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .status-dot {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    display: inline-block;
    background: var(--muted);
    margin-right: 6px;
  }
  .status-dot.ready { background: var(--green); }
  .status-dot.loading { background: var(--amber); animation: pulse 1.2s infinite; }
  .status-dot.error { background: var(--red); }

  .small-btn {
    border: 1px solid var(--border);
    background: var(--card);
    color: var(--text);
    padding: 5px 10px;
    border-radius: 8px;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.15s;
  }
  .small-btn:hover { background: var(--card-hover); }
  .small-btn:disabled { opacity: 0.45; cursor: not-allowed; }

  .stage {
    position: relative;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    padding: 20px;
    overflow-y: auto;
    min-height: 0;
  }

  .phone-card {
    width: 100%;
    max-width: 460px;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 28px;
    box-shadow: var(--shadow);
    padding: 24px 22px 22px;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 14px;
    position: relative;
  }

  .call-top-bar {
    width: 100%;
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: 12px;
    color: var(--muted);
  }
  .duplex-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 4px 10px;
    border-radius: 999px;
    background: var(--accent-soft);
    color: var(--accent);
    font-weight: 600;
    font-size: 11.5px;
  }

  .avatar-stage {
    position: relative;
    width: 138px;
    height: 138px;
    display: flex;
    align-items: center;
    justify-content: center;
    margin: 4px 0;
  }
  .pulse-ring {
    position: absolute;
    inset: -10px;
    border-radius: 50%;
    border: 2px solid var(--accent);
    opacity: 0;
    transform: scale(0.92);
    transition: transform 0.12s ease-out, opacity 0.12s ease-out;
    pointer-events: none;
  }
  .pulse-ring.ai-ring {
    border-color: var(--green);
    inset: -18px;
  }
  .main-avatar-wrap {
    position: relative;
    width: 124px;
    height: 124px;
    border-radius: 50%;
    border: 3px solid var(--border);
    background: linear-gradient(135deg, rgba(99, 102, 241, 0.85), rgba(236, 72, 153, 0.8));
    box-shadow: 0 10px 30px rgba(0,0,0,0.35);
    overflow: hidden;
    z-index: 2;
    display: flex;
    align-items: center;
    justify-content: center;
  }
  .main-avatar-placeholder {
    display: flex;
    align-items: center;
    justify-content: center;
    width: 100%;
    height: 100%;
    color: rgba(255, 255, 255, 0.92);
    font-size: 40px;
    font-weight: 700;
    letter-spacing: -0.02em;
    user-select: none;
  }
  .main-avatar-wrap.loading::after {
    content: "";
    position: absolute;
    inset: 0;
    background: linear-gradient(110deg, transparent 25%, rgba(255,255,255,0.22) 50%, transparent 75%);
    background-size: 220% 100%;
    animation: avatarShimmer 1.3s infinite linear;
    pointer-events: none;
  }
  @keyframes avatarShimmer {
    0% { background-position: 200% 0; }
    100% { background-position: -200% 0; }
  }
  .main-avatar {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: cover;
    opacity: 0;
    transition: opacity 0.25s ease;
  }
  .main-avatar.loaded { opacity: 1; }

  .caller-info { text-align: center; }
  .caller-name { font-size: 23px; font-weight: 700; letter-spacing: -0.02em; }
  .caller-sub { font-size: 13px; color: var(--muted); margin-top: 3px; }
  .call-state-line {
    font-size: 13px;
    font-weight: 600;
    margin-top: 6px;
    color: var(--accent);
    min-height: 18px;
  }
  .call-state-line.live { color: var(--green); }
  .call-state-line.error { color: var(--red); }

  .config-box {
    width: 100%;
    display: flex;
    flex-direction: column;
    gap: 10px;
    padding: 12px;
    border-radius: 16px;
    background: var(--bg-elev);
    border: 1px solid var(--border);
  }
  .row-2 {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
  }
  .field-label {
    font-size: 11px;
    font-weight: 600;
    color: var(--muted);
    margin-bottom: 4px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  select, textarea {
    width: 100%;
    background: var(--card);
    color: var(--text);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 7px 10px;
    font-size: 12.5px;
    font-family: inherit;
    outline: none;
  }
  select:focus, textarea:focus { border-color: var(--accent); }
  textarea {
    resize: vertical;
    min-height: 58px;
    max-height: 140px;
    line-height: 1.4;
  }

  .transcript-box {
    width: 100%;
    min-height: 86px;
    max-height: 165px;
    overflow-y: auto;
    padding: 10px 12px;
    border-radius: 14px;
    background: var(--bg-elev);
    border: 1px solid var(--border);
    font-size: 13px;
    line-height: 1.45;
    display: none;
    flex-direction: column;
    gap: 6px;
  }
  .transcript-box.visible { display: flex; }
  .transcript-placeholder { color: var(--muted); font-style: italic; }
  .t-line { padding: 4px 8px; border-radius: 10px; max-width: 92%; }
  .t-line.user {
    align-self: flex-end;
    background: var(--accent-soft);
    color: var(--text);
  }
  .t-line.assistant {
    align-self: flex-start;
    background: var(--card);
    border: 1px solid var(--border);
  }
  .t-rag {
    align-self: flex-start;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 5px;
    padding: 4px 8px;
    border-radius: 10px;
    background: var(--accent-soft);
    border: 1px solid var(--border);
    font-size: 11px;
    color: var(--muted);
    max-width: 96%;
  }
  .t-rag-head {
    font-weight: 600;
    color: var(--accent);
    white-space: nowrap;
  }
  .t-rag-chip {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 1px 6px;
    border-radius: 999px;
    background: var(--card);
    border: 1px solid var(--border);
    color: var(--text);
    font-size: 10.5px;
    max-width: 210px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .t-rag-score {
    color: var(--muted);
    font-size: 10px;
  }
  .rag-toggle-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 7px 10px;
    border-radius: 10px;
    background: var(--card);
    border: 1px solid var(--border);
    font-size: 12px;
    color: var(--text);
    cursor: pointer;
    user-select: none;
  }
  .rag-toggle-meta {
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .rag-toggle-title {
    font-weight: 600;
    font-size: 12px;
  }
  .rag-toggle-sub {
    font-size: 10.5px;
    color: var(--muted);
  }
  .rag-toggle-row input[type="checkbox"] {
    width: 16px;
    height: 16px;
    accent-color: var(--accent);
    cursor: pointer;
    flex-shrink: 0;
  }
  .top-metrics {
    display: inline-flex;
    align-items: center;
    gap: 8px;
    font-size: 11px;
    color: var(--muted);
    font-variant-numeric: tabular-nums;
  }
  .rag-badge {
    padding: 2px 7px;
    border-radius: 999px;
    background: var(--accent-soft);
    color: var(--accent);
    font-weight: 600;
    font-size: 10.5px;
    display: none;
  }
  .rag-badge.visible { display: inline-flex; align-items: center; gap: 4px; }

  .controls-row {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 20px;
    margin-top: 4px;
  }
  .round-btn {
    width: 50px;
    height: 50px;
    border-radius: 50%;
    border: 1px solid var(--border);
    background: var(--bg-elev);
    color: var(--text);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    transition: transform 0.12s, background 0.15s, border-color 0.15s;
  }
  .round-btn:hover { background: var(--card-hover); transform: translateY(-1px); }
  .round-btn.active {
    background: rgba(239, 68, 68, 0.18);
    border-color: var(--red);
    color: var(--red);
  }
  .round-btn:disabled { opacity: 0.4; cursor: not-allowed; transform: none; }

  .call-btn {
    width: 70px;
    height: 70px;
    border-radius: 50%;
    border: none;
    background: var(--green);
    color: #fff;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    box-shadow: 0 10px 28px var(--green-glow);
    transition: transform 0.14s, background 0.15s, box-shadow 0.15s;
  }
  .call-btn:hover { transform: scale(1.05); }
  .call-btn:active { transform: scale(0.97); }
  .call-btn.hangup {
    background: var(--red);
    box-shadow: 0 10px 28px var(--red-glow);
  }
  .call-btn:disabled { opacity: 0.55; cursor: wait; transform: none; }

  .banner {
    width: 100%;
    padding: 9px 12px;
    border-radius: 12px;
    font-size: 12px;
    line-height: 1.45;
    border: 1px solid rgba(245, 158, 11, 0.35);
    background: rgba(245, 158, 11, 0.1);
    color: var(--text);
    display: none;
  }
  .banner.visible { display: block; }
  .banner code {
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    font-size: 11px;
    background: rgba(0,0,0,0.22);
    padding: 1px 5px;
    border-radius: 5px;
  }

  @keyframes pulse {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.35; }
  }

  .mobile-drawer-btn,
  .sidebar-close-btn {
    display: none;
  }
  .sidebar-backdrop {
    display: none;
  }

  @media (max-width: 760px) {
    .app {
      grid-template-columns: 1fr;
      grid-template-rows: 1fr;
    }
    .sidebar {
      position: fixed;
      top: 0;
      bottom: 0;
      left: 0;
      width: min(86vw, 320px);
      z-index: 50;
      transform: translateX(-105%);
      transition: transform 0.24s cubic-bezier(0.22, 1, 0.36, 1);
      box-shadow: 0 20px 60px rgba(0, 0, 0, 0.55);
      padding-top: env(safe-area-inset-top, 0px);
      padding-bottom: env(safe-area-inset-bottom, 0px);
    }
    .sidebar.open {
      transform: translateX(0);
    }
    .sidebar-backdrop {
      position: fixed;
      inset: 0;
      background: rgba(0, 0, 0, 0.52);
      backdrop-filter: blur(3px);
      z-index: 40;
      opacity: 0;
      pointer-events: none;
      transition: opacity 0.2s ease;
      display: block;
    }
    .sidebar-backdrop.open {
      opacity: 1;
      pointer-events: auto;
    }
    .mobile-drawer-btn {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      border: 1px solid var(--border);
      background: var(--bg-elev);
      color: var(--text);
      padding: 6px 11px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
    }
    .mobile-drawer-btn:hover { background: var(--card-hover); }
    .sidebar-close-btn {
      display: inline-flex;
    }
    .stage {
      padding: calc(10px + env(safe-area-inset-top, 0px)) 10px calc(14px + env(safe-area-inset-bottom, 0px));
      justify-content: flex-start;
    }
    .phone-card {
      max-width: 100%;
      min-height: calc(100dvh - 24px - env(safe-area-inset-top, 0px) - env(safe-area-inset-bottom, 0px));
      border-radius: 22px;
      padding: 16px 14px 18px;
      gap: 12px;
      justify-content: space-between;
    }
    .avatar-stage {
      width: 122px;
      height: 122px;
    }
    .main-avatar-wrap {
      width: 112px;
      height: 112px;
    }
    .caller-name { font-size: 21px; }
    .row-2 { grid-template-columns: 1fr; }
    select, textarea { font-size: 16px; }
    .transcript-box { max-height: 28dvh; flex: 1; }
    .controls-row { gap: 24px; padding-bottom: 4px; }
    .round-btn { width: 54px; height: 54px; }
    .call-btn { width: 72px; height: 72px; }
  }
</style>
</head>
<body>
<div class="app">
  <div id="sidebarBackdrop" class="sidebar-backdrop"></div>
  <aside id="sidebar" class="sidebar">
    <div class="sidebar-header">
      <div class="brand">
        <span>Voice Call</span>
        <span id="brandBadge" class="brand-badge">Ollama + Kokoro</span>
      </div>
      <div style="display:flex;align-items:center;gap:6px;">
        <button id="themeToggle" class="icon-btn" title="Toggle theme" aria-label="Toggle theme">
          <svg viewBox="0 0 16 16" width="15" height="15" fill="currentColor">
            <path d="M6 .278a.77.77 0 0 1 .08.858 7.2 7.2 0 0 0-.878 3.46c0 4.021 3.278 7.277 7.318 7.277q.792-.001 1.533-.16a.79.79 0 0 1 .81.316.73.73 0 0 1-.031.893A8.35 8.35 0 0 1 8.344 16C3.734 16 0 12.286 0 7.71 0 4.266 2.114 1.312 5.124.06A.75.75 0 0 1 6 .278"/>
          </svg>
        </button>
        <button id="sidebarCloseBtn" class="icon-btn sidebar-close-btn" type="button" title="Close contacts" aria-label="Close contacts">
          <svg viewBox="0 0 16 16" width="15" height="15" fill="currentColor">
            <path d="M2.146 2.854a.5.5 0 1 1 .708-.708L8 7.293l5.146-5.147a.5.5 0 0 1 .708.708L8.707 8l5.147 5.146a.5.5 0 0 1-.708.708L8 8.707l-5.146 5.147a.5.5 0 0 1-.708-.708L7.293 8z"/>
          </svg>
        </button>
      </div>
    </div>

    <div id="contactsList" class="contacts"></div>

    <div class="gpu-footer">
      <div class="gpu-row">
        <span><span id="engineDot" class="status-dot"></span><span id="engineState">Checking...</span></span>
        <span id="vramText">—</span>
      </div>
      <div class="gpu-row">
        <button id="preloadBtn" class="small-btn" type="button">Warm up</button>
        <button id="unloadBtn" class="small-btn" type="button">Free VRAM</button>
      </div>
    </div>
  </aside>

  <main class="stage">
    <div class="phone-card">
      <div class="call-top-bar">
        <button id="mobileDrawerBtn" class="mobile-drawer-btn" type="button" aria-label="Open contacts">
          <svg viewBox="0 0 16 16" width="14" height="14" fill="currentColor">
            <path d="M2.5 12a.5.5 0 0 1 .5-.5h10a.5.5 0 0 1 0 1H3a.5.5 0 0 1-.5-.5m0-4a.5.5 0 0 1 .5-.5h10a.5.5 0 0 1 0 1H3a.5.5 0 0 1-.5-.5m0-4a.5.5 0 0 1 .5-.5h10a.5.5 0 0 1 0 1H3a.5.5 0 0 1-.5-.5"/>
          </svg>
          <span>Contacts</span>
        </button>
        <span id="modePill" class="duplex-pill">
          <svg viewBox="0 0 16 16" width="12" height="12" fill="currentColor">
            <path d="M8 3a5 5 0 0 0-5 5v1h1a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V8a6 6 0 1 1 12 0v5a1 1 0 0 1-1 1h-1a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1h1V8a5 5 0 0 0-5-5"/>
          </svg>
          WebRTC · Barge-in
        </span>
        <span class="top-metrics">
          <span id="ragBadge" class="rag-badge" title="Local ChromaDB RAG latency (0 MB VRAM)"></span>
          <span id="latencyBadge">—</span>
        </span>
      </div>

      <div id="setupBanner" class="banner"></div>

      <div class="avatar-stage">
        <div id="aiRing" class="pulse-ring ai-ring"></div>
        <div id="userRing" class="pulse-ring"></div>
        <div id="callerAvatarWrap" class="main-avatar-wrap loading">
          <div id="callerAvatarPlaceholder" class="main-avatar-placeholder">
            <svg viewBox="0 0 16 16" width="44" height="44" fill="currentColor" opacity="0.85">
              <path d="M8 8a3 3 0 1 0 0-6 3 3 0 0 0 0 6m2-3a2 2 0 1 1-4 0 2 2 0 0 1 4 0m4 8c0 1-1 1-1 1H3s-1 0-1-1 1-4 6-4 6 3 6 4"/>
            </svg>
          </div>
          <img id="callerAvatar" class="main-avatar" alt="">
        </div>
      </div>

      <div class="caller-info">
        <div id="callerName" class="caller-name">Loading...</div>
        <div id="callerSub" class="caller-sub"></div>
        <div id="callStateLine" class="call-state-line">Ready to call</div>
      </div>

      <div id="configBox" class="config-box">
        <div class="row-2">
          <div>
            <div class="field-label"><span>Engine</span></div>
            <select id="engineSelect">
              <option value="direct_chatterbox">Ollama + Chatterbox Turbo (laughs/sighs)</option>
              <option value="direct_silero_ru">Ollama + Silero v5 (RU · ultra-fast)</option>
              <option value="direct_qwen3_tts">Ollama + Qwen3-TTS 0.6B (RU / 10 langs)</option>
              <option value="direct_chatterbox_ml">Ollama + Chatterbox Multilingual (RU / 23 langs)</option>
              <option value="direct">Ollama + Kokoro (ultra-fast)</option>
              <option value="personaplex">NVIDIA PersonaPlex 4-bit</option>
            </select>
          </div>
          <div>
            <div class="field-label">
              <span>Voice</span>
              <span id="saveHint" style="font-weight:400;opacity:0.75;"></span>
            </div>
            <select id="voiceSelect"></select>
          </div>
        </div>

        <div id="langRow" class="row-2">
          <div>
            <div class="field-label"><span>Speech Language</span></div>
            <select id="langSelect">
              <option value="auto">Auto-detect</option>
              <option value="ru">Русский (RU)</option>
              <option value="en">English (EN)</option>
              <option value="de">Deutsch (DE)</option>
              <option value="it">Italiano (IT)</option>
              <option value="fr">Français (FR)</option>
              <option value="es">Español (ES)</option>
            </select>
          </div>
          <div id="ollamaRow" style="display:none;">
            <div class="field-label"><span>Ollama Model</span></div>
            <select id="ollamaSelect"></select>
          </div>
        </div>

        <label class="rag-toggle-row" for="ragToggle">
          <span class="rag-toggle-meta">
            <span class="rag-toggle-title">📚 Local RAG Memory</span>
            <span class="rag-toggle-sub">Search your local files &amp; notes via ChromaDB (CPU · 0 MB VRAM)</span>
          </span>
          <input id="ragToggle" type="checkbox" checked>
        </label>

        <div>
          <div class="field-label">
            <span>Call Persona Prompt</span>
            <button id="resetPromptBtn" type="button" class="small-btn" style="padding:2px 7px;font-size:10.5px;">Reset</button>
          </div>
          <textarea id="promptInput" placeholder="Persona voice prompt..."></textarea>
        </div>
      </div>

      <div id="transcriptBox" class="transcript-box">
        <span class="transcript-placeholder">Speak naturally — you can interrupt anytime...</span>
      </div>

      <div class="controls-row">
        <button id="muteBtn" class="round-btn" type="button" title="Mute microphone" disabled>
          <svg viewBox="0 0 16 16" width="20" height="20" fill="currentColor">
            <path d="M5 3a3 3 0 0 1 6 0v5a3 3 0 0 1-6 0z"/>
            <path d="M3.5 6.5A.5.5 0 0 1 4 7v1a4 4 0 0 0 8 0V7a.5.5 0 0 1 1 0v1a5 5 0 0 1-4.5 4.975V15h3a.5.5 0 0 1 0 1h-7a.5.5 0 0 1 0-1h3v-2.025A5 5 0 0 1 3 8V7a.5.5 0 0 1 .5-.5"/>
          </svg>
        </button>

        <button id="callBtn" class="call-btn" type="button" title="Call persona">
          <svg id="callIcon" viewBox="0 0 16 16" width="28" height="28" fill="currentColor">
            <path fill-rule="evenodd" d="M1.885.511a1.745 1.745 0 0 1 2.61.163L6.29 2.98c.329.423.445.974.315 1.494l-.547 2.19a.68.68 0 0 0 .178.643l2.457 2.457a.68.68 0 0 0 .644.178l2.189-.547a1.75 1.75 0 0 1 1.494.315l2.306 1.794c.829.645.905 1.87.163 2.611l-1.034 1.034c-.74.74-1.846 1.065-2.877.702a18.6 18.6 0 0 1-7.01-4.42 18.6 18.6 0 0 1-4.42-7.009c-.362-1.03-.037-2.137.703-2.877z"/>
          </svg>
        </button>

        <button id="echoBtn" class="round-btn" type="button" title="Audio loopback test (no GPU)">
          <svg viewBox="0 0 16 16" width="19" height="19" fill="currentColor">
            <path d="M11.536 14.01A8.47 8.47 0 0 0 14.026 8a8.47 8.47 0 0 0-2.49-6.01l-.708.707A7.48 7.48 0 0 1 13.025 8c0 2.071-.84 3.946-2.197 5.303z"/>
            <path d="M10.121 12.596A6.48 6.48 0 0 0 12.025 8a6.48 6.48 0 0 0-1.904-4.596l-.707.707A5.48 5.48 0 0 1 11.025 8a5.48 5.48 0 0 1-1.61 3.89z"/>
            <path d="M8.707 11.182A4.5 4.5 0 0 0 10.025 8a4.5 4.5 0 0 0-1.318-3.182L8 5.525A3.5 3.5 0 0 1 9.025 8 3.5 3.5 0 0 1 8 10.475zM6.717 3.55A.5.5 0 0 1 7 4v8a.5.5 0 0 1-.812.39L3.825 10.5H1.5A.5.5 0 0 1 1 10V6a.5.5 0 0 1 .5-.5h2.325l2.363-1.89a.5.5 0 0 1 .529-.06"/>
          </svg>
        </button>
      </div>

      <audio id="remoteAudio" autoplay playsinline></audio>
    </div>
  </main>
</div>

<script>
(function () {
  const $ = (id) => document.getElementById(id);

  let personas = [];
  let allVoices = [];
  let ollamaModels = [];
  let defaultOllamaModel = "";
  let selectedPersona = null;
  let statusData = null;

  let pc = null;
  let dc = null;
  let localStream = null;
  let activeCallId = "";
  let inCall = false;
  let isMuted = false;
  let demoEchoMode = false;
  let callTimer = null;
  let callStartMs = 0;
  let wakeLock = null;

  function setDrawerOpen(open) {
    $("sidebar").classList.toggle("open", open);
    $("sidebarBackdrop").classList.toggle("open", open);
  }
  $("mobileDrawerBtn").addEventListener("click", () => setDrawerOpen(true));
  $("sidebarCloseBtn").addEventListener("click", () => setDrawerOpen(false));
  $("sidebarBackdrop").addEventListener("click", () => setDrawerOpen(false));

  async function requestWakeLock() {
    try {
      if ("wakeLock" in navigator && !wakeLock) {
        wakeLock = await navigator.wakeLock.request("screen");
        wakeLock.addEventListener("release", () => { wakeLock = null; });
      }
    } catch (_) {}
  }
  function releaseWakeLock() {
    if (wakeLock) {
      try { wakeLock.release(); } catch (_) {}
      wakeLock = null;
    }
  }
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && inCall) requestWakeLock();
  });
  let saveTimer = null;
  let activeAssistantBubble = null;

  const savedTheme = localStorage.getItem("omd_voice_theme");
  if (savedTheme === "light" || savedTheme === "dark") {
    document.documentElement.classList.add(savedTheme);
  }
  $("themeToggle").addEventListener("click", () => {
    const isLight = document.documentElement.classList.contains("light") ||
      (!document.documentElement.classList.contains("dark") && window.matchMedia("(prefers-color-scheme: light)").matches);
    document.documentElement.classList.remove("light", "dark");
    const next = isLight ? "dark" : "light";
    document.documentElement.classList.add(next);
    localStorage.setItem("omd_voice_theme", next);
  });

  function setCallState(text, cls = "") {
    const el = $("callStateLine");
    el.textContent = text;
    el.className = "call-state-line" + (cls ? " " + cls : "");
  }

  function formatDuration(sec) {
    const m = Math.floor(sec / 60);
    const s = sec % 60;
    return String(m).padStart(2, "0") + ":" + String(s).padStart(2, "0");
  }

  function updateEngineUI() {
    const eng = $("engineSelect").value;
    $("brandBadge").textContent =
      eng === "direct_qwen3_tts"
        ? "Ollama + Qwen3-TTS"
        : eng === "direct_silero_ru"
          ? "Ollama + Silero v5 RU"
          : eng === "direct_chatterbox_ml"
            ? "Ollama + Chatterbox ML"
            : eng === "direct_chatterbox"
              ? "Ollama + Chatterbox"
              : eng === "direct"
                ? "Ollama + Kokoro"
                : "PersonaPlex 4-bit";
    renderVoicesForEngine(eng);
  }

  function renderVoicesForEngine(eng) {
    const sel = $("voiceSelect");
    sel.innerHTML = "";
    const filtered = allVoices.filter((v) => (v.engine || "personaplex") === eng);
    const groups = new Map();
    for (const v of filtered) {
      if (!groups.has(v.group)) groups.set(v.group, []);
      groups.get(v.group).push(v);
    }
    for (const [gName, items] of groups.entries()) {
      const og = document.createElement("optgroup");
      og.label = gName;
      for (const v of items) {
        const opt = document.createElement("option");
        opt.value = v.id;
        opt.textContent = `${v.name} — ${v.desc}`;
        og.appendChild(opt);
      }
      sel.appendChild(og);
    }
    if (selectedPersona) {
      const prefVal = eng === "direct"
        ? (selectedPersona.kokoro_voice || "june")
        : eng === "direct_qwen3_tts"
          ? (selectedPersona.qwen3_voice || "vivian")
          : eng === "direct_silero_ru"
            ? (selectedPersona.silero_ru_voice || "xenia")
            : (eng === "direct_chatterbox" || eng === "direct_chatterbox_ml")
              ? (selectedPersona.chatterbox_voice || "default")
              : (selectedPersona.voice_prompt || "NATF2.pt");
      if (Array.from(sel.options).some((o) => o.value === prefVal)) {
        sel.value = prefVal;
      }
    }
  }

  function renderOllamaModels() {
    const sel = $("ollamaSelect");
    const prev = sel.value;
    sel.innerHTML = "";
    const list = ollamaModels.length ? ollamaModels : ["gemma4:latest"];
    for (const m of list) {
      const opt = document.createElement("option");
      opt.value = m;
      opt.textContent = m;
      sel.appendChild(opt);
    }
    const desired = (selectedPersona && selectedPersona.ollama_model) || prev || defaultOllamaModel;
    if (desired && list.includes(desired)) sel.value = desired;
    else if (defaultOllamaModel && list.includes(defaultOllamaModel)) sel.value = defaultOllamaModel;
  }

  function updateCallButtonUI() {
    const btn = $("callBtn");
    const icon = $("callIcon");
    $("muteBtn").disabled = !inCall;
    $("configBox").style.display = inCall ? "none" : "flex";
    $("transcriptBox").classList.toggle("visible", inCall);
    if (inCall) {
      btn.classList.add("hangup");
      btn.title = "End call";
      icon.style.transform = "rotate(135deg)";
    } else {
      btn.classList.remove("hangup");
      btn.title = "Call persona";
      icon.style.transform = "rotate(0deg)";
      $("aiRing").style.opacity = "0";
      $("userRing").style.opacity = "0";
    }
  }

  function getInitial(name) {
    const s = String(name || "").trim();
    return s ? s[0].toUpperCase() : "?";
  }

  function renderContacts() {
    const list = $("contactsList");
    list.innerHTML = "";
    for (const p of personas) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "contact-card" + (selectedPersona && selectedPersona.id === p.id ? " selected" : "");
      btn.innerHTML = `
        <div class="contact-avatar-wrap">
          <span class="contact-initial"></span>
          <img class="contact-avatar" alt="">
        </div>
        <div class="contact-meta">
          <div class="contact-name"></div>
          <div class="contact-title"></div>
        </div>
      `;
      btn.querySelector(".contact-initial").textContent = getInitial(p.name);
      btn.querySelector(".contact-name").textContent = p.name;
      btn.querySelector(".contact-title").textContent = p.title || (p.is_default ? "AI Companion" : "Persona");
      const img = btn.querySelector("img");
      img.onload = () => img.classList.add("loaded");
      img.onerror = () => {
        img.classList.remove("loaded");
        img.removeAttribute("src");
      };
      if (p.avatar_url) {
        img.src = p.avatar_url;
        if (img.complete && img.naturalWidth > 0) img.classList.add("loaded");
      }
      btn.addEventListener("click", () => {
        if (inCall) return;
        selectPersona(p);
        setDrawerOpen(false);
      });
      list.appendChild(btn);
    }
  }

  function selectPersona(p) {
    selectedPersona = p;
    $("callerName").textContent = p.name;
    $("callerSub").textContent = p.title || "AI Companion";
    const wrap = $("callerAvatarWrap");
    const ph = $("callerAvatarPlaceholder");
    const img = $("callerAvatar");
    ph.textContent = getInitial(p.name);
    img.classList.remove("loaded");
    wrap.classList.add("loading");
    img.onload = () => {
      wrap.classList.remove("loading");
      img.classList.add("loaded");
    };
    img.onerror = () => {
      wrap.classList.remove("loading");
      img.classList.remove("loaded");
      img.removeAttribute("src");
    };
    if (p.avatar_url) {
      img.src = p.avatar_url;
      if (img.complete && img.naturalWidth > 0) {
        wrap.classList.remove("loading");
        img.classList.add("loaded");
      }
    } else {
      wrap.classList.remove("loading");
      img.removeAttribute("src");
    }
    $("engineSelect").value = p.engine || "direct";
    $("langSelect").value = p.language || "auto";
    $("ragToggle").checked = p.rag_enabled !== false;
    updateEngineUI();
    renderOllamaModels();
    $("promptInput").value = p.voice_system_prompt || p.default_system_prompt || "";
    renderContacts();
  }

  function scheduleSavePrefs() {
    if (!selectedPersona) return;
    if (saveTimer) clearTimeout(saveTimer);
    $("saveHint").textContent = "Saving...";
    saveTimer = setTimeout(async () => {
      try {
        const eng = $("engineSelect").value;
        const vVal = $("voiceSelect").value;
        const lVal = $("langSelect").value || "auto";
        const mVal = $("ollamaSelect").value;
        const sp = $("promptInput").value.trim();
        const ragOn = $("ragToggle").checked;
        selectedPersona.engine = eng;
        selectedPersona.language = lVal;
        selectedPersona.rag_enabled = ragOn;
        if (eng === "direct") selectedPersona.kokoro_voice = vVal;
        else if (eng === "direct_qwen3_tts") selectedPersona.qwen3_voice = vVal;
        else if (eng === "direct_silero_ru") selectedPersona.silero_ru_voice = vVal;
        else if (eng === "direct_chatterbox" || eng === "direct_chatterbox_ml") selectedPersona.chatterbox_voice = vVal;
        else selectedPersona.voice_prompt = vVal;
        selectedPersona.ollama_model = mVal;
        selectedPersona.voice_system_prompt = sp;

        const body = { engine: eng, language: lVal, ollama_model: mVal, voice_system_prompt: sp, rag_enabled: ragOn };
        if (eng === "direct") body.kokoro_voice = vVal;
        else if (eng === "direct_qwen3_tts") body.qwen3_voice = vVal;
        else if (eng === "direct_silero_ru") body.silero_ru_voice = vVal;
        else if (eng === "direct_chatterbox" || eng === "direct_chatterbox_ml") body.chatterbox_voice = vVal;
        else body.voice_prompt = vVal;

        await fetch(`/ai/voice/api/personas/${encodeURIComponent(selectedPersona.id)}/prefs`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        $("saveHint").textContent = "Saved";
        setTimeout(() => { $("saveHint").textContent = ""; }, 1200);
      } catch (_) {
        $("saveHint").textContent = "";
      }
    }, 450);
  }

  $("engineSelect").addEventListener("change", () => { updateEngineUI(); scheduleSavePrefs(); });
  $("ragToggle").addEventListener("change", scheduleSavePrefs);
  $("voiceSelect").addEventListener("change", scheduleSavePrefs);
  $("langSelect").addEventListener("change", scheduleSavePrefs);
  $("ollamaSelect").addEventListener("change", scheduleSavePrefs);
  $("promptInput").addEventListener("input", scheduleSavePrefs);
  $("resetPromptBtn").addEventListener("click", () => {
    if (!selectedPersona) return;
    $("promptInput").value = selectedPersona.default_system_prompt || "";
    scheduleSavePrefs();
  });

  async function refreshStatus() {
    try {
      const res = await fetch("/ai/voice/api/status", { cache: "no-store" });
      if (!res.ok) return;
      statusData = await res.json();
      if (Array.isArray(statusData.ollama_models) && statusData.ollama_models.length) {
        const changed = statusData.ollama_models.join(",") !== ollamaModels.join(",");
        ollamaModels = statusData.ollama_models;
        defaultOllamaModel = statusData.default_ollama_model || ollamaModels[0];
        if (changed) renderOllamaModels();
      }
      const dot = $("engineDot");
      const st = statusData.state || "idle";
      dot.className = "status-dot" + (st === "ready" || st === "in_call" ? " ready" : st === "loading" ? " loading" : st === "error" ? " error" : "");
      $("engineState").textContent = st === "ready" ? "Ready" : st === "in_call" ? "In call" : st === "loading" ? "Loading..." : st === "error" ? "Error" : "Idle";
      if (statusData.gpu && statusData.gpu.available) {
        const freeGb = (statusData.gpu.free_mb / 1024).toFixed(1);
        const totGb = (statusData.gpu.total_mb / 1024).toFixed(1);
        $("vramText").textContent = `${freeGb} / ${totGb} GB free`;
      } else {
        $("vramText").textContent = "No CUDA GPU";
      }

      const banner = $("setupBanner");
      const deps = statusData.deps || {};
      const eng = $("engineSelect").value;
      if (eng === "direct" && !deps.faster_whisper) {
        banner.innerHTML = `<code>faster-whisper</code> is not installed yet in the venv.`;
        banner.classList.add("visible");
      } else {
        banner.classList.remove("visible");
      }
    } catch (_) {}
  }

  $("preloadBtn").addEventListener("click", async () => {
    $("preloadBtn").disabled = true;
    setCallState("Warming up Whisper + Kokoro...", "");
    try {
      const r = await fetch("/ai/voice/api/preload", { method: "POST" });
      const d = await r.json();
      if (!r.ok) setCallState(d.detail || "Warmup failed", "error");
      else setCallState("Ready — tap Call!", "live");
    } catch (e) {
      setCallState(String(e), "error");
    } finally {
      $("preloadBtn").disabled = false;
      refreshStatus();
    }
  });

  $("unloadBtn").addEventListener("click", async () => {
    if (inCall) await endCall();
    $("unloadBtn").disabled = true;
    try {
      await fetch("/ai/voice/api/unload", { method: "POST" });
      setCallState("GPU VRAM freed", "");
    } finally {
      $("unloadBtn").disabled = false;
      refreshStatus();
    }
  });

  $("echoBtn").addEventListener("click", () => {
    demoEchoMode = !demoEchoMode;
    $("echoBtn").classList.toggle("active", demoEchoMode);
    setCallState(demoEchoMode ? "Loopback test mode ON (no GPU)" : "Ready to call", "");
  });

  $("muteBtn").addEventListener("click", () => {
    if (!localStream) return;
    isMuted = !isMuted;
    for (const t of localStream.getAudioTracks()) t.enabled = !isMuted;
    $("muteBtn").classList.toggle("active", isMuted);
  });

  function appendTranscript(role, text) {
    const box = $("transcriptBox");
    const ph = box.querySelector(".transcript-placeholder");
    if (ph) ph.remove();
    if (role === "user") {
      activeAssistantBubble = null;
      const div = document.createElement("div");
      div.className = "t-line user";
      div.textContent = text;
      box.appendChild(div);
    } else {
      if (!activeAssistantBubble) {
        activeAssistantBubble = document.createElement("div");
        activeAssistantBubble.className = "t-line assistant";
        box.appendChild(activeAssistantBubble);
      }
      activeAssistantBubble.textContent += text;
    }
    box.scrollTop = box.scrollHeight;
  }

  function appendRagHits(ms, hits, totalDocs) {
    const badge = $("ragBadge");
    if (badge) {
      if (hits && hits.length > 0) {
        badge.textContent = `RAG ${ms} ms · ${hits.length}`;
        badge.classList.add("visible");
      } else if (typeof ms === "number") {
        badge.textContent = `RAG ${ms} ms`;
        badge.classList.add("visible");
      }
    }
    if (!hits || !hits.length) return;
    const box = $("transcriptBox");
    const ph = box.querySelector(".transcript-placeholder");
    if (ph) ph.remove();
    const wrap = document.createElement("div");
    wrap.className = "t-rag";
    const head = document.createElement("span");
    head.className = "t-rag-head";
    head.textContent = `📚 RAG · ${ms} ms` + (totalDocs ? ` (${totalDocs} docs)` : "");
    wrap.appendChild(head);
    for (const h of hits) {
      const chip = document.createElement("span");
      chip.className = "t-rag-chip";
      chip.title = h.path || h.title || "";
      chip.textContent = h.title || "memory";
      if (typeof h.score === "number") {
        const sc = document.createElement("span");
        sc.className = "t-rag-score";
        sc.textContent = `${Math.round(h.score)}%`;
        chip.appendChild(sc);
      }
      wrap.appendChild(chip);
    }
    box.appendChild(wrap);
    box.scrollTop = box.scrollHeight;
  }

  async function startCall() {
    if (!selectedPersona) return;
    $("callBtn").disabled = true;
    activeAssistantBubble = null;
    if ($("ragBadge")) $("ragBadge").classList.remove("visible");
    $("transcriptBox").innerHTML = `<span class="transcript-placeholder">Connecting...</span>`;
    setCallState("Requesting microphone...", "");

    try {
      localStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
        video: false,
      });
    } catch (err) {
      $("callBtn").disabled = false;
      setCallState("Microphone access denied: " + (err.message || err), "error");
      return;
    }

    try {
      setCallState("Establishing WebRTC audio...", "");
      let iceServers = [{ urls: "stun:stun.cloudflare.com:3478" }];
      try {
        const iceRes = await fetch("/ai/voice/api/ice", { cache: "no-store" });
        if (iceRes.ok) {
          const iceData = await iceRes.json();
          if (Array.isArray(iceData.iceServers) && iceData.iceServers.length) iceServers = iceData.iceServers;
        }
      } catch (_) {}

      pc = new RTCPeerConnection({ iceServers });
      for (const track of localStream.getAudioTracks()) pc.addTrack(track, localStream);

      pc.ontrack = (ev) => {
        const audio = $("remoteAudio");
        audio.srcObject = (ev.streams && ev.streams[0]) ? ev.streams[0] : new MediaStream([ev.track]);
        audio.play().catch(() => {});
      };

      dc = pc.createDataChannel("events");
      dc.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === "status") {
            if (msg.state === "live") {
              callStartMs = Date.now();
              if (callTimer) clearInterval(callTimer);
              callTimer = setInterval(() => {
                const sec = Math.floor((Date.now() - callStartMs) / 1000);
                setCallState("Live · " + formatDuration(sec), "live");
              }, 1000);
              setCallState("Live · 00:00", "live");
              const box = $("transcriptBox");
              if (box.querySelector(".transcript-placeholder")) {
                box.innerHTML = `<span class="transcript-placeholder">Listening — just speak naturally...</span>`;
              }
            } else if (msg.state === "loading" || msg.state === "prefill") {
              setCallState(msg.message || "Preparing...", "");
            } else if (msg.state === "ended") {
              endCall(true);
            }
          } else if (msg.type === "transcript" && msg.text) {
            appendTranscript(msg.role || "assistant", msg.text);
          } else if (msg.type === "rag") {
            appendRagHits(msg.ms, msg.hits || [], msg.total_docs || 0);
          } else if (msg.type === "level") {
            if (typeof msg.ai === "number") {
              const s = 0.94 + msg.ai * 0.25;
              $("aiRing").style.opacity = msg.ai > 0.04 ? String(Math.min(0.95, msg.ai * 1.4)) : "0";
              $("aiRing").style.transform = `scale(${s.toFixed(3)})`;
            }
            if (typeof msg.user === "number") {
              const s = 0.94 + msg.user * 0.22;
              $("userRing").style.opacity = msg.user > 0.04 ? String(Math.min(0.9, msg.user * 1.3)) : "0";
              $("userRing").style.transform = `scale(${s.toFixed(3)})`;
            }
            if (typeof msg.step_ms === "number") {
              $("latencyBadge").textContent = `${msg.step_ms} ms`;
            }
          } else if (msg.type === "error") {
            const banner = $("setupBanner");
            banner.textContent = msg.message || "Voice error";
            banner.classList.add("visible");
          }
        } catch (_) {}
      };

      pc.onconnectionstatechange = () => {
        if (!pc) return;
        if (pc.connectionState === "failed" || pc.connectionState === "disconnected") {
          setCallState("Connection lost", "error");
          endCall(true);
        }
      };

      const offer = await pc.createOffer();
      await pc.setLocalDescription(offer);

      await new Promise((resolve) => {
        if (pc.iceGatheringState === "complete") return resolve();
        const done = () => {
          pc.removeEventListener("icegatheringstatechange", check);
          resolve();
        };
        const check = () => { if (pc.iceGatheringState === "complete") done(); };
        pc.addEventListener("icegatheringstatechange", check);
        setTimeout(done, 2000);
      });

      setCallState(demoEchoMode ? "Starting echo test..." : `Calling ${selectedPersona.name}...`, "");

      const resp = await fetch("/ai/voice/api/offer", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          sdp: pc.localDescription.sdp,
          type: pc.localDescription.type,
          persona_id: selectedPersona.id,
          engine: $("engineSelect").value,
          voice_prompt: $("voiceSelect").value,
          language: $("langSelect").value || "auto",
          ollama_model: $("ollamaSelect").value,
          system_prompt: $("promptInput").value.trim(),
          rag_enabled: $("ragToggle").checked,
          demo_echo: demoEchoMode,
        }),
      });

      if (!resp.ok) {
        const errText = await resp.text();
        throw new Error(errText || `HTTP ${resp.status}`);
      }
      const answer = await resp.json();
      activeCallId = answer.call_id || "";
      await pc.setRemoteDescription({ type: answer.type, sdp: answer.sdp });

      inCall = true;
      isMuted = false;
      requestWakeLock();
      $("muteBtn").classList.remove("active");
      updateCallButtonUI();
      refreshStatus();
    } catch (err) {
      setCallState("Call failed: " + (err.message || err), "error");
      await endCall(true);
    } finally {
      $("callBtn").disabled = false;
    }
  }

  async function endCall(skipRemote = false) {
    releaseWakeLock();
    if (callTimer) { clearInterval(callTimer); callTimer = null; }
    const cid = activeCallId;
    activeCallId = "";
    inCall = false;
    isMuted = false;
    activeAssistantBubble = null;
    $("muteBtn").classList.remove("active");
    $("latencyBadge").textContent = "—";
    updateCallButtonUI();

    if (dc) { try { dc.close(); } catch (_) {} dc = null; }
    if (pc) { try { pc.close(); } catch (_) {} pc = null; }
    if (localStream) {
      for (const t of localStream.getTracks()) { try { t.stop(); } catch (_) {} }
      localStream = null;
    }
    $("remoteAudio").srcObject = null;

    if (!skipRemote && cid) {
      try {
        await fetch("/ai/voice/api/hangup", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ call_id: cid }),
        });
      } catch (_) {}
      setCallState("Call ended", "");
    }
    refreshStatus();
  }

  $("callBtn").addEventListener("click", () => {
    if (inCall) endCall(false);
    else startCall();
  });

  window.addEventListener("beforeunload", () => {
    if (activeCallId && navigator.sendBeacon) {
      navigator.sendBeacon("/ai/voice/api/hangup", new Blob([JSON.stringify({ call_id: activeCallId })], { type: "application/json" }));
    }
  });

  async function init() {
    try {
      const [pRes, vRes, sRes] = await Promise.all([
        fetch("/ai/voice/api/personas", { cache: "no-store" }),
        fetch("/ai/voice/api/voices", { cache: "no-store" }),
        fetch("/ai/voice/api/status", { cache: "no-store" }),
      ]);
      if (sRes.ok) {
        statusData = await sRes.json();
        ollamaModels = statusData.ollama_models || [];
        defaultOllamaModel = statusData.default_ollama_model || "";
      }
      if (vRes.ok) {
        const vd = await vRes.json();
        allVoices = vd.voices || [];
      }
      if (pRes.ok) {
        const pd = await pRes.json();
        personas = pd.personas || [];
        if (personas.length) {
          const reqPersona = new URLSearchParams(window.location.search).get("persona");
          const matched = reqPersona ? personas.find((x) => x.id === reqPersona) : null;
          selectPersona(matched || personas[0]);
        }
      }
    } catch (e) {
      setCallState("Failed to load personas", "error");
    }
    refreshStatus();
    setInterval(refreshStatus, 8000);
  }

  init();
})();
</script>
</body>
</html>
"""
