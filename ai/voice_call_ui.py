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

  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    height: 100%;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
    -webkit-font-smoothing: antialiased;
  }

  .app {
    display: grid;
    grid-template-columns: 310px 1fr;
    height: 100vh;
    overflow: hidden;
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
  .contact-avatar {
    width: 44px;
    height: 44px;
    border-radius: 50%;
    object-fit: cover;
    background: var(--card);
    border: 2px solid var(--border);
    flex-shrink: 0;
  }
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
    transition: width 0.28s ease, height 0.28s ease;
  }
  .avatar-stage.mode-3d {
    width: 280px;
    height: 300px;
  }
  .avatar-stage.mode-3d .main-avatar,
  .avatar-stage.mode-3d .pulse-ring {
    display: none;
  }
  .avatar-3d-wrap {
    display: none;
    position: relative;
    width: 100%;
    height: 100%;
    border-radius: 22px;
    overflow: hidden;
    border: 1px solid var(--border);
    background: radial-gradient(circle at 50% 35%, rgba(99, 102, 241, 0.16), var(--bg-elev) 75%);
    box-shadow: 0 14px 36px rgba(0, 0, 0, 0.35);
  }
  .avatar-stage.mode-3d .avatar-3d-wrap {
    display: block;
  }
  #avatar3dCanvas {
    width: 100%;
    height: 100%;
  }
  .avatar-3d-status {
    position: absolute;
    inset: 0;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 12px;
    font-weight: 600;
    color: var(--muted);
    background: rgba(11, 15, 23, 0.45);
    backdrop-filter: blur(4px);
    pointer-events: none;
    transition: opacity 0.25s;
  }
  .avatar-3d-status.hidden { opacity: 0; }
  .top-right-group {
    display: flex;
    align-items: center;
    gap: 8px;
  }
  .mode-toggle-btn {
    border: 1px solid var(--border);
    background: var(--bg-elev);
    color: var(--text);
    padding: 4px 10px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 700;
    cursor: pointer;
    transition: background 0.15s, border-color 0.15s, color 0.15s;
  }
  .mode-toggle-btn:hover { background: var(--card-hover); }
  .mode-toggle-btn.active {
    background: var(--accent-soft);
    border-color: var(--accent);
    color: var(--accent);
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
  .main-avatar {
    width: 124px;
    height: 124px;
    border-radius: 50%;
    object-fit: cover;
    border: 3px solid var(--border);
    background: var(--bg-elev);
    box-shadow: 0 10px 30px rgba(0,0,0,0.35);
    z-index: 2;
  }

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

  @media (max-width: 760px) {
    .app { grid-template-columns: 1fr; grid-template-rows: auto 1fr; }
    .sidebar { border-right: none; border-bottom: 1px solid var(--border); max-height: 185px; }
    .contacts { flex-direction: row; overflow-x: auto; overflow-y: hidden; padding: 8px 10px; }
    .contact-card { width: auto; min-width: 155px; flex-shrink: 0; }
    .gpu-footer { display: none; }
    .stage { padding: 12px; }
    .phone-card { padding: 18px 16px; }
    .row-2 { grid-template-columns: 1fr; }
  }
</style>
</head>
<body>
<div class="app">
  <aside class="sidebar">
    <div class="sidebar-header">
      <div class="brand">
        <span>Voice Call</span>
        <span id="brandBadge" class="brand-badge">Ollama + Kokoro</span>
      </div>
      <button id="themeToggle" class="icon-btn" title="Toggle theme" aria-label="Toggle theme">
        <svg viewBox="0 0 16 16" width="15" height="15" fill="currentColor">
          <path d="M6 .278a.77.77 0 0 1 .08.858 7.2 7.2 0 0 0-.878 3.46c0 4.021 3.278 7.277 7.318 7.277q.792-.001 1.533-.16a.79.79 0 0 1 .81.316.73.73 0 0 1-.031.893A8.35 8.35 0 0 1 8.344 16C3.734 16 0 12.286 0 7.71 0 4.266 2.114 1.312 5.124.06A.75.75 0 0 1 6 .278"/>
        </svg>
      </button>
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
        <span id="modePill" class="duplex-pill">
          <svg viewBox="0 0 16 16" width="12" height="12" fill="currentColor">
            <path d="M8 3a5 5 0 0 0-5 5v1h1a1 1 0 0 1 1 1v3a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1V8a6 6 0 1 1 12 0v5a1 1 0 0 1-1 1h-1a1 1 0 0 1-1-1v-3a1 1 0 0 1 1-1h1V8a5 5 0 0 0-5-5"/>
          </svg>
          WebRTC · Barge-in
        </span>
        <div class="top-right-group">
          <button id="toggle3dBtn" class="mode-toggle-btn" type="button" title="Toggle 3D Gaussian Splatting Avatar">3D Avatar</button>
          <span id="latencyBadge">—</span>
        </div>
      </div>

      <div id="setupBanner" class="banner"></div>

      <div id="avatarStage" class="avatar-stage">
        <div id="aiRing" class="pulse-ring ai-ring"></div>
        <div id="userRing" class="pulse-ring"></div>
        <img id="callerAvatar" class="main-avatar" alt="Persona avatar" src="">
        <div id="avatar3dWrap" class="avatar-3d-wrap">
          <div id="avatar3dCanvas"></div>
          <div id="avatar3dStatus" class="avatar-3d-status">Loading 3DGS avatar...</div>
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

        <div id="ollamaRow" style="display:none;">
          <div class="field-label"><span>Ollama Model</span></div>
          <select id="ollamaSelect"></select>
        </div>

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

  // --- 3D Gaussian Splatting Avatar (Alibaba LAM WebGL Renderer + Audio-driven ARKit lipsync) ---
  let is3dMode = false;
  let lamModule = null;
  let lamRenderer = null;
  let lamLoadedUrl = "";
  let lamChatState = "Idle"; // "Idle" | "Listening" | "Thinking" | "Responding"
  let remoteAudioCtx = null;
  let remoteAnalyser = null;
  let remoteFreqBuf = null;
  let lastAiLevel = 0;
  let lastUserLevel = 0;
  let smJaw = 0, smFunnel = 0, smSmile = 0, smClose = 0, smBrow = 0;
  let nextBlinkAt = performance.now() + 2800;

  function attachAudioAnalyser(stream) {
    try {
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC || !stream) return;
      if (!remoteAudioCtx) remoteAudioCtx = new AC();
      if (remoteAudioCtx.state === "suspended") remoteAudioCtx.resume().catch(() => {});
      const src = remoteAudioCtx.createMediaStreamSource(stream);
      remoteAnalyser = remoteAudioCtx.createAnalyser();
      remoteAnalyser.fftSize = 256;
      remoteAnalyser.smoothingTimeConstant = 0.55;
      src.connect(remoteAnalyser);
      remoteFreqBuf = new Uint8Array(remoteAnalyser.frequencyBinCount);
    } catch (e) {
      console.warn("[3DGS] AudioAnalyser init skipped:", e);
    }
  }

  function computeArkitExpression() {
    let low = 0, mid = 0, high = 0;
    if (remoteAnalyser && remoteFreqBuf) {
      remoteAnalyser.getByteFrequencyData(remoteFreqBuf);
      // Sample rate ~48kHz, fftSize=256 -> ~187Hz/bin
      for (let i = 1; i <= 4; i++) low += remoteFreqBuf[i];
      for (let i = 5; i <= 14; i++) mid += remoteFreqBuf[i];
      for (let i = 15; i <= 32; i++) high += remoteFreqBuf[i];
      low = Math.min(1, low / (4 * 170));
      mid = Math.min(1, mid / (10 * 145));
      high = Math.min(1, high / (18 * 110));
    }
    const lvl = Math.max(lastAiLevel, low * 0.75 + mid * 0.45);
    const speaking = lvl > 0.045;

    const targetJaw = speaking ? Math.min(0.85, low * 0.95 + lastAiLevel * 0.55) : 0;
    const targetFunnel = speaking ? Math.min(0.55, mid * 0.7) : 0;
    const targetSmile = speaking ? Math.min(0.45, 0.12 + mid * 0.32) : (lamChatState === "Listening" ? 0.16 : 0.08);
    const targetClose = speaking ? Math.min(0.35, high * 0.65) : 0;
    const targetBrow = speaking ? Math.min(0.35, (low + high) * 0.35) : (lamChatState === "Thinking" ? 0.18 : 0.03);

    const a = (cur, tgt, atk, rel) => cur + (tgt - cur) * (tgt > cur ? atk : rel);
    smJaw = a(smJaw, targetJaw, 0.42, 0.22);
    smFunnel = a(smFunnel, targetFunnel, 0.35, 0.2);
    smSmile = a(smSmile, targetSmile, 0.18, 0.12);
    smClose = a(smClose, targetClose, 0.35, 0.25);
    smBrow = a(smBrow, targetBrow, 0.15, 0.1);

    const now = performance.now();
    let blink = 0;
    if (now >= nextBlinkAt) {
      const dt = now - nextBlinkAt;
      if (dt < 160) {
        blink = Math.sin((dt / 160) * Math.PI);
      } else {
        nextBlinkAt = now + 2600 + Math.random() * 2800;
      }
    }

    return {
      jawOpen: smJaw,
      mouthLowerDownLeft: smJaw * 0.55,
      mouthLowerDownRight: smJaw * 0.55,
      mouthFunnel: smFunnel,
      mouthPucker: smFunnel * 0.55,
      mouthSmileLeft: smSmile,
      mouthSmileRight: smSmile,
      mouthStretchLeft: smSmile * 0.35,
      mouthStretchRight: smSmile * 0.35,
      mouthClose: smClose,
      mouthPressLeft: smClose * 0.4,
      mouthPressRight: smClose * 0.4,
      mouthUpperUpLeft: smClose * 0.3,
      mouthUpperUpRight: smClose * 0.3,
      cheekSquintLeft: smSmile * 0.45,
      cheekSquintRight: smSmile * 0.45,
      browInnerUp: smBrow,
      eyeBlinkLeft: blink,
      eyeBlinkRight: blink,
    };
  }

  async function initLam3dAvatar(forceReload = false) {
    if (!is3dMode) return;
    const rawPid = (selectedPersona && (selectedPersona.id || selectedPersona.name)) || "default";
    const safePid = String(rawPid).replace(/[^a-zA-Z0-9._-]/g, "") || "default";
    const assetUrl = new URL(`/ai/voice/avatars/${encodeURIComponent(safePid)}.zip`, window.location.origin).href;
    if (!forceReload && lamRenderer) {
      $("avatar3dStatus").classList.add("hidden");
      return;
    }

    const statusEl = $("avatar3dStatus");
    const canvasEl = $("avatar3dCanvas");
    statusEl.textContent = "Loading 3DGS avatar...";
    statusEl.classList.remove("hidden");

    try {
      if (!lamModule) {
        lamModule = await import("/ai/voice/static/lam_renderer.mjs");
      }
      lamRenderer = await lamModule.GaussianSplatRenderer.getInstance(
        canvasEl,
        assetUrl,
        {
          getChatState: () => lamChatState,
          getExpressionData: computeArkitExpression,
          backgroundColor: "0x0b0f17",
          alpha: 0.0,
        }
      );
      lamLoadedUrl = assetUrl;
      statusEl.classList.add("hidden");
    } catch (err) {
      console.error("[3DGS] Failed to init LAM renderer:", err);
      statusEl.textContent = "3DGS error: " + (err.message || err);
    }
  }

  $("toggle3dBtn").addEventListener("click", () => {
    is3dMode = !is3dMode;
    $("toggle3dBtn").classList.toggle("active", is3dMode);
    $("avatarStage").classList.toggle("mode-3d", is3dMode);
    if (is3dMode) {
      initLam3dAvatar(false);
    }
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
    $("brandBadge").textContent = eng === "direct_chatterbox" ? "Ollama + Chatterbox" : eng === "direct" ? "Ollama + Kokoro" : "PersonaPlex 4-bit";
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
        : eng === "direct_chatterbox"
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

  function renderContacts() {
    const list = $("contactsList");
    list.innerHTML = "";
    for (const p of personas) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "contact-card" + (selectedPersona && selectedPersona.id === p.id ? " selected" : "");
      btn.innerHTML = `
        <img class="contact-avatar" src="${p.avatar_url}" alt="">
        <div class="contact-meta">
          <div class="contact-name"></div>
          <div class="contact-title"></div>
        </div>
      `;
      btn.querySelector(".contact-name").textContent = p.name;
      btn.querySelector(".contact-title").textContent = p.title || (p.is_default ? "AI Companion" : "Persona");
      btn.querySelector("img").onerror = (ev) => {
        ev.target.style.background = "linear-gradient(135deg,#6366f1,#ec4899)";
        ev.target.removeAttribute("src");
      };
      btn.addEventListener("click", () => {
        if (inCall) return;
        selectPersona(p);
      });
      list.appendChild(btn);
    }
  }

  function selectPersona(p) {
    selectedPersona = p;
    $("callerName").textContent = p.name;
    $("callerSub").textContent = p.title || "AI Companion";
    const img = $("callerAvatar");
    img.src = p.avatar_url;
    img.onerror = () => {
      img.removeAttribute("src");
      img.style.background = "linear-gradient(135deg,#6366f1,#ec4899)";
    };
    $("engineSelect").value = p.engine || "direct";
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
        const mVal = $("ollamaSelect").value;
        const sp = $("promptInput").value.trim();
        selectedPersona.engine = eng;
        if (eng === "direct") selectedPersona.kokoro_voice = vVal;
        else if (eng === "direct_chatterbox") selectedPersona.chatterbox_voice = vVal;
        else selectedPersona.voice_prompt = vVal;
        selectedPersona.ollama_model = mVal;
        selectedPersona.voice_system_prompt = sp;

        const body = { engine: eng, ollama_model: mVal, voice_system_prompt: sp };
        if (eng === "direct") body.kokoro_voice = vVal;
        else if (eng === "direct_chatterbox") body.chatterbox_voice = vVal;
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
  $("voiceSelect").addEventListener("change", scheduleSavePrefs);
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

  async function startCall() {
    if (!selectedPersona) return;
    $("callBtn").disabled = true;
    activeAssistantBubble = null;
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
        const stream = (ev.streams && ev.streams[0]) ? ev.streams[0] : new MediaStream([ev.track]);
        audio.srcObject = stream;
        audio.play().catch(() => {});
        attachAudioAnalyser(stream);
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
          } else if (msg.type === "level") {
            if (typeof msg.ai === "number") {
              lastAiLevel = msg.ai;
              const s = 0.94 + msg.ai * 0.25;
              $("aiRing").style.opacity = msg.ai > 0.04 ? String(Math.min(0.95, msg.ai * 1.4)) : "0";
              $("aiRing").style.transform = `scale(${s.toFixed(3)})`;
            }
            if (typeof msg.user === "number") {
              lastUserLevel = msg.user;
              const s = 0.94 + msg.user * 0.22;
              $("userRing").style.opacity = msg.user > 0.04 ? String(Math.min(0.9, msg.user * 1.3)) : "0";
              $("userRing").style.transform = `scale(${s.toFixed(3)})`;
            }
            if (inCall) {
              if (lastAiLevel > 0.04) lamChatState = "Responding";
              else if (lastUserLevel > 0.06) lamChatState = "Listening";
              else lamChatState = "Idle";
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
          ollama_model: $("ollamaSelect").value,
          system_prompt: $("promptInput").value.trim(),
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
        if (personas.length) selectPersona(personas[0]);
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
