---
layout: page
title: Strata MoE Engine
permalink: /strata/
nav_order: 4.5
---
# ⚡ Strata MoE Engine (Run 35B–120B+ MoE Models Without Ollama)
<hr>

**AI Assistant Direct** natively supports [**Strata**](https://github.com/Niko1221/Strata) (MIT) — and any standard OpenAI-compatible `/v1/chat/completions` server (`vLLM`, `llama-server`, `LM Studio`, `SGLang`) — as an optional first-class inference layer (`ai/openai_compat.py`).

You can run a **Pure Strata AI Node** with **zero Ollama dependency**, connect Direct to an **already-running Strata server** in 60 seconds, or run **Strata alongside Ollama** on the same machine and route models per-task via prefixes (`strata:<model>` / `ollama:<model>`).

> **Why Direct + Strata?**
> Strata specializes in streaming large **Mixture-of-Experts (MoE)** models (`35B–120B+` parameters) on consumer `8–24 GB` GPUs + system RAM. Direct wraps Strata with encrypted **WebRTC P2P remote access** (no VPN, Tailscale, or port forwarding), **iOS & Android native apps**, **22 ms local CPU RAG** over your home folders, **MCP tool calling**, **ComfyUI Creative Studio**, and **hands-free WebRTC voice calls**.
{: .tip }

---

## 1. Choose Your Deployment Scenario

| Scenario | `LLM_BACKEND` in `config.ini` | Ollama Needed? | Best For |
| :--- | :--- | :--- | :--- |
| **Pure Strata Node** | `strata` | **No** | Consumer GPU (`8–24 GB` VRAM + `32–96 GB` RAM) running MoE models like `Qwen4-35B-A3B` or `GLM-4.7-Flash` |
| **Connect to Existing Strata** | `strata` (or `auto`) | **No** | You already run `strata launch` on `127.0.0.1:8080` and want mobile/web P2P chat, RAG & voice on top of it |
| **Hybrid (Strata + Ollama)** | `auto` or `ollama` | **Yes** | Use Strata MoE for heavy reasoning/coding (`strata:...`) and Ollama for lightweight or uncensored Fun models (`ollama:...`) |
| **Any OpenAI-Compatible Server** | `openai` | **No** | `vLLM`, `llama-server`, `LM Studio`, `SGLang`, or remote OpenAI-compatible endpoints |

---

## 2. Scenario A — Fresh Pure Strata Node (No Ollama)

### Option 1: Automated Node Installer (`ai/install.sh`)

Run the node installer with `strata` as the selected engine:

```bash
cd /opt/direct/ai
sudo ./install.sh strata
```

This installs the Direct AI service, pre-cached offline multilingual embeddings, the official **Strata** binary, writes `LLM_BACKEND = strata` in `config.ini`, configures `idle-unload=120` for VRAM sharing, and generates `/etc/systemd/system/direct-strata.service`.

Then download and start your first MoE model:

```bash
# Interactive hardware-aware model picker (e.g., Qwen4-35B-A3B Compact ~11.5 GB):
strata launch --port 8080 --access local --no-api-key --data-dir /opt/strata/data

# Once verified, enable the headless background daemon:
sudo systemctl enable --now direct-strata
```

### Option 2: Add-on Script on an Existing Direct Node (`ai/setup_strata.sh`)

```bash
cd /opt/direct/ai
./setup_strata.sh --data-dir /mnt/models/strata --idle-unload 120
```

---

## 3. Scenario B — Connect Direct to an Existing Strata Server (60 Seconds)

If you already run Strata locally on `http://127.0.0.1:8080`, wire Direct to it without reinstalling anything:

```bash
cd /opt/direct/ai
./setup_strata.sh --existing-strata
```

Or pass a custom port / API key / config path:

```bash
./setup_strata.sh --existing-strata \
  --url http://127.0.0.1:8080 \
  --api-key "sk-your-key-if-enabled" \
  --config /opt/direct/ai/config.ini
```

Equivalent manual `config.ini` block:

```ini
[settings]
AI_PROVIDER = local
LLM_BACKEND = strata
STRATA_URL = http://127.0.0.1:8080
STRATA_API_KEY =

DEFAULT_MODEL = strata
WORK_MODEL = strata
FUN_MODEL = strata
VISION_MODEL = strata
```

> **Automatic Model Discovery**: Setting `DEFAULT_MODEL = strata` (or a short fuzzy name like `qwen4`) automatically resolves to the currently loaded model ID returned by Strata's `GET /v1/models`.
{: .note }

---

## 4. Scenario C — Hybrid Mode (Strata + Ollama Together)

You can keep both engines installed and route per-role or automatically:

### Auto-Prefer Strata, Fallback to Ollama
```ini
LLM_BACKEND = auto
STRATA_URL = http://127.0.0.1:8080
OLLAMA_URL = http://127.0.0.1:11434
DEFAULT_MODEL = gemma4:latest
```
When Strata is running on `:8080`, Direct routes requests to Strata; when you stop Strata, Direct transparently falls back to Ollama without restarting.

### Explicit Per-Role Prefix Routing
```ini
LLM_BACKEND = ollama
STRATA_URL = http://127.0.0.1:8080
OLLAMA_URL = http://127.0.0.1:11434

# Use Strata MoE for deep Work/RAG/MCP tasks, Ollama for Fun/Roleplay:
WORK_MODEL = strata:qwen4
FUN_MODEL = ollama:igorls/gemma-4-E4B-it-heretic-GGUF:latest
VISION_MODEL = strata
```

Supported prefixes work anywhere a model name is accepted (chat, personas, voice calls, `/v1/chat/completions`):
* `strata` or `strata:<model>` → force Strata (`STRATA_URL`)
* `openai:<model>` → force OpenAI-compatible (`STRATA_URL`)
* `ollama:<model>` → force Ollama (`OLLAMA_URL`)

---

## 5. Thinking Control, Vision & Single-GPU VRAM Coexistence

Direct's Strata adapter (`ai/openai_compat.py`) handles all protocol details automatically:

* **Thinking & Fast Routing (`reasoning_effort`)**:
  * Chat & agentic turns stream `delta.reasoning_content` as collapsible **Thinking** blocks and `delta.content` as the reply.
  * Fast background classification, voice calls (`voice_call.py`), and `think=False` turns send `"reasoning_effort": "none"`, disabling reasoning tokens for minimal first-clause TTS latency.
  * If a third-party OpenAI-compatible server rejects `reasoning_effort` with HTTP `400`, Direct automatically retries without it.
* **Native Tool Calling (`MCP`)**: Fragmented streaming `delta.tool_calls` chunks are reassembled and normalized into Direct's autonomous MCP loop (`WordCraft`, `GridCraft`, `DeckCraft`, storage, semantic memory, Plane.so).
* **Multimodal Vision on `< 24 GB` GPUs**: Direct converts image attachments into OpenAI `image_url` payloads. When Strata is launched with `--vision on`, Strata automatically keeps the vision encoder on CPU for GPUs with `< 24 GB` VRAM (zero extra VRAM pressure).
* **VRAM Sharing with ComfyUI & Voice Calls**: Configure Strata's built-in idle unload so VRAM is automatically freed when you generate images in **Creations Studio** or start a GPU voice call:
  ```bash
  strata launch --set idle-unload=120
  ```

---

## 6. Headless Systemd Service & Verification

Example `/etc/systemd/system/direct-strata.service`:

```ini
[Unit]
Description=Direct Strata Local MoE Inference Server
After=network-online.target

[Service]
Type=simple
User=your_username
Environment=HOME=/home/your_username
ExecStart=/home/your_username/.local/bin/strata launch --family qwen --port 8080 --access local --no-api-key --no-tui --yes --data-dir /opt/strata/data
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Verify Direct sees your live Strata backend:

```bash
# Check active backend, URL, and discovered Strata models:
curl -s http://127.0.0.1:4000/api/llm/status

# OpenAI-compatible models proxy:
curl -s http://127.0.0.1:4000/v1/models
```

Expected response from `/api/llm/status`:

```json
{
  "configured_backend": "strata",
  "active_backend": "strata",
  "base_url": "http://127.0.0.1:8080",
  "active_model": "Qwen4-35B-A3B-Strata-Compact",
  "strata_url": "http://127.0.0.1:8080",
  "strata_available": true,
  "strata_models": ["Qwen4-35B-A3B-Strata-Compact"],
  "ollama_url": "http://127.0.0.1:11434"
}
```
