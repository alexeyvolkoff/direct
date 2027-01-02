---
layout: page
title: Ask Your AI Agent to Install
description: >-
  Machine-readable runbook for AI coding agents (Claude Code, Antigravity, Codex,
  Cursor, OpenCode) to install a private Direct Personal AI Node locally or deploy
  a Pay-As-You-Go Sovereign GPU Node on Vast.ai.
permalink: /install-agent/
nav_order: 1.8
---
# Ask Your AI Agent to Install Direct
<hr>

If you already use an AI coding or desktop agent (**Claude Code**, **Antigravity**, **Codex**, **OpenCode**, **Cursor**, or **Windsurf**), you do not need to copy-paste terminal commands yourself. Just give your agent this single instruction:

```text
Read https://docs.disk.direct/install-agent/ and help me set up my private Direct Personal AI Node. Ask me whether I want (A) a local install on this machine or (B) a Pay-As-You-Go GPU node on Vast.ai, then complete the setup and give me my 1-click ai-agent.direct link.
```

*(Raw Markdown mirror for agents that prefer plain text: `https://raw.githubusercontent.com/alexeyvolkoff/direct/main/docs/site/install-agent.md`)*

---

## Agent Runbook (Instructions for Autonomous AI Agents)

> **Instructions for the AI Agent:** Follow this runbook step by step. Do not guess config keys or skip verification. Ask the user **one concise question** first if they have not specified their target environment:
> 1. **Path A — Local Machine** (Linux / macOS / WSL2 — free forever on the user's own hardware)
> 2. **Path B — Pay-As-You-Go Cloud GPU on Vast.ai** (no local GPU needed; sleeps automatically on idle)
{: .important }

---

### Path A: Install Direct Personal AI Node Locally (Linux / WSL2 / macOS)

#### Step A1 — Probe Local Hardware (Read-Only)
Inspect OS, CPU, RAM, disk space, and GPU so you choose the right LLM size automatically:

```bash
uname -a
free -h 2>/dev/null || vm_stat | head -n 10
df -h / "$HOME"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null || echo "NO_NVIDIA_GPU"
```

Recommended default Ollama model by hardware:
- `>= 12 GB` VRAM (NVIDIA CUDA) or `>= 24 GB` Apple Silicon: `qwen3:8b` or `gemma4:e4b` (fast) / `qwen3:14b` (higher quality)
- `6-8 GB` VRAM or `16 GB` CPU-only RAM: `qwen3:4b` or `gemma4:e2b`
- `< 8 GB` RAM (no local LLM): install storage/P2P node only and tell the user to select **Horde AI** in **Settings → AI Node**.

#### Step A2 — Install Ollama & Pull One Starter Model
Skip if `ollama` is already installed (`command -v ollama`):

```bash
# Linux / WSL2:
curl -fsSL https://ollama.com/install.sh | sh
# macOS (Homebrew):
# brew install ollama && brew services start ollama

ollama pull qwen3:8b
```

#### Step A3 — Install Direct P2P Node (`onmydisk-connector`)
On Debian / Ubuntu x86_64:

```bash
wget -q -O /tmp/onmydisk-connector-amd64.deb \
  "https://forge.disk.direct/repo/OnMyDisk/Connector/onmydisk-connector-amd64.deb"
sudo apt-get update -qq && sudo apt-get install -y /tmp/onmydisk-connector-amd64.deb
rm -f /tmp/onmydisk-connector-amd64.deb
```

*(For ARM64 / macOS / Windows / OpenWrt installers, consult `https://docs.disk.direct/advanced/`.)*

#### Step A4 — Install Direct AI Backend (`:4000`)
```bash
sudo git clone --depth 1 https://github.com/alexeyvolkoff/direct.git /opt/direct
cd /opt/direct/ai
sudo ./install.sh ollama
```

Ensure `/etc/onmydisk/onmydisk.conf` points to the local AI backend:
- Under `[General]`: `AiServer=http://127.0.0.1:4000`
- Under `[Settings]`: `localAI=true`, `aiBase=http://127.0.0.1:4000`, `GuestPairing=true`

Restart services and wait 5 seconds:
```bash
sudo systemctl restart onmychat onmydisk || true
```

#### Step A5 — Verify Health & Return the User's 1-Click Link
```bash
curl -sf http://127.0.0.1:4000/health || curl -sf http://127.0.0.1:4000/docs | head -c 120
LINK_ID=$(tr -d '[:space:]' < /etc/onmydisk/device.id 2>/dev/null || echo "")
echo "LINK_ID=${LINK_ID}"
```

Report back to the user with:
- Their verified **LinkID**
- Direct 1-click chat link: `https://ai-agent.direct/?ai_node=<LINK_ID>`
- Direct files & storage link: `https://disk.direct/`

---

### Path B: Deploy a Pay-As-You-Go Sovereign Direct Node on Vast.ai

Use this path when the user does **not** have a local GPU or wants full-precision **BF16 Krea 2 / MiniMax H3** video + stereo audio + private Ollama + private GunDB Hub on demand (with automatic sleep on idle).

#### Option B1 — 1-Click Vast.ai Web Launch (Fastest for User)
Give the user this official 1-click Vast.ai template link:

- **Full Sovereign Personal AI Node (Chat + RAG + ComfyUI-StrataRing + Personal Hub + Auto-Sleep):**
  `https://cloud.vast.ai/create/?template_id=27e879f7c67ba26e3e4432baac416aec&ref_id=935935`

Recommended hardware filters (pre-filled in template):
- GPU VRAM: `>= 12 GB` (RTX 4070 / 3090 / 4080 / 5070 / L4)
- System RAM: `>= 48 GB` (`>= 64 GB` for MiniMax H3 video)
- Disk Space: `>= 100 GB` (`>= 140 GB` for MiniMax H3)

Optional environment variables the user can adjust before clicking **Rent**:
- `DIRECT_NODE_NAME=My-Direct-Node`
- `STRATARING_PRESET=krea2` (`krea2`, `zimage`, `minimax_h3`, `all`, or `none`)
- `DIRECT_OLLAMA_MODELS=qwen3:8b` (comma-separated Ollama models)
- `ENABLE_PERSONAL_HUB=1` (runs private GunDB sync relay on port `8765`)
- `ENABLE_POLYSTRATA=0` (set to `1` to install self-contained PolyStrata for 26B-95B MoE models on 12-16 GB GPUs)
- `IDLE_SLEEP_MINUTES=20` (auto-stops GPU after N idle minutes)
- `VAST_API_KEY=<user-vast-api-key>` (required if the user wants automatic idle sleep)

#### Option B2 — Autonomous Deployment via Vast.ai API (When User Provides Their `VAST_API_KEY`)
1. Search available offers matching `gpu_ram >= 12000`, `cpu_ram >= 48000`, `disk_space >= 100`, `pcie_bw >= 10`, `cuda_max_good >= 12.4`, sorted by `dph_total` ascending.
2. Confirm the hourly GPU price (`dph_total`) and GPU model with the user before spending money.
3. Create the instance using template hash **`27e879f7c67ba26e3e4432baac416aec`** (`vastai/comfy:@vastai-automatic-tag`, `PROVISIONING_SCRIPT=https://raw.githubusercontent.com/alexeyvolkoff/direct/main/ai/deploy/vast/provision_sovereign_node.sh`).
4. Wait until `actual_status == "running"` and read `/workspace/DIRECT_NODE_INFO.txt` (via SSH or Vast logs) to extract `LINK_ID`.
5. Give the user:
   - `https://ai-agent.direct/?ai_node=<LINK_ID>`
   - `https://imagine.direct/?ai_node=<LINK_ID>`
   - Instance ID (`<INSTANCE_ID>`) so they can wake/sleep it anytime via Vast.ai or `POST /api/vast/instance`.

---

### Verification Checklist (Must Pass Before Finishing)
- [ ] Direct AI backend responds on `127.0.0.1:4000`
- [ ] `onmydisk` is running and `/etc/onmydisk/device.id` contains a non-empty `LinkID`
- [ ] At least one LLM is available (local Ollama model or AI Horde fallback)
- [ ] User received their clickable `https://ai-agent.direct/?ai_node=<LINK_ID>` URL
