---
layout: page
title: Personal AI Node
permalink: /ainode/
nav_order: 4
---
# 💬 Personal AI Node (**AI Assistant Direct**)
<hr>

Run your own private AI infrastructure: uncensored, unlimited, and completely under your control. The **AI Assistant** service runs alongside your **Disk Direct** storage node on **`127.0.0.1:4000`**, handling SSE streaming chats, semantic search, multimodal **RAG** (documents, photos & people), image generation, and **Model Context Protocol (MCP)** tool calling — all reached directly over encrypted WebRTC DataChannels (`HttpDrive`, port `4000`) without cloud proxying.

![AI Assistant Interface](/images/ai_assistant_ui.png)

> **One-Command Quick Install**: On Linux, Windows 10/11, and macOS (Apple Silicon), `install-direct` with `--agentic` / `-Agentic` (or `--gpu` / `-Gpu`) installs Python, the AI service (`:4000`), pre-cached embeddings, and autostart automatically — see **[Node Deployment & Modes](/advanced/)**. The manual steps below apply when setting up from source on custom Linux servers or SBCs.
{: .tip }

---

## 1. Choose Your Inference Mode (`AI_PROVIDER` & `Settings -> AI Node`)

The AI node supports four runtime inference modes in `config.ini` (and live switching in the dedicated **Settings -> AI Node** section):

| `AI_PROVIDER` | Where RAG & Embeddings Run | Where LLM & ComfyUI Run | Best For |
|---------------|----------------------------|-------------------------|----------|
| **`local`** | Local (`ChromaDB` + CPU/GPU) | Local **Ollama** (`:11434`), **[Strata MoE](/strata/)** (`:8080`), or **RKLLAMA** (`:8080`) + local **ComfyUI** (`:8188`) | GPU workstations, Apple Silicon, MoE rigs, or RK3588 NPU boards |
| **`agentic`** | **Local on CPU** (`ChromaDB` + `SentenceTransformers`) | **Tunneled over WebRTC P2P** to the **Public AI Node** or your own remote GPU node | **Laptops, mini-PCs, and NAS boxes without a GPU** |
| **`hybrid`** | Local (`ChromaDB`) | **Local Ollama** for private Work/RAG + **[AI Horde](/horde/)** for creative Fun/RP | Balanced privacy + access to large community RP models |
| **`horde`** | Local (`ChromaDB` / `GunDB`) | Distributed **[AI Horde](/horde/)** workers (chat & SDXL images) | Pure AI Horde fans (also selectable directly as **`Horde AI`** in the top **AI Node** dropdown even without a personal node) |

> **Earn Priority Kudos on a Single GPU**: If you run the official **`horde-worker-reGen`** worker on your GPU to earn Kudos on AI Horde, Direct's **[Cooperative `reGen` ComfyUI Bridge](/horde/)** lets **Creations** Studio share `hordelib`'s embedded CUDA engine on `:8188` between Horde jobs without running a second ComfyUI process.
{: .tip }

> **Zero-Install Option**: If you do not run an AI node locally yet, open **Chats**, **Creations**, or **Knowledge** from the sidebar to connect automatically to the built-in **Public Demo AI Node** in `ScopedGuest` mode.
{: .note }

---

## 2. Install & Configure the AI Service from Source on Linux

### Step 1: Clone & Create Virtual Environment

```bash
sudo mkdir -p /opt/direct
sudo chown "$USER:$USER" /opt/direct
git clone https://github.com/alexeyvolkoff/direct.git /opt/direct
cd /opt/direct/ai

python3 -m venv venv
source venv/bin/activate
pip install --upgrade pip

# Optional on ARM64 / CPU-only machines (avoids downloading multi-GB CUDA wheels):
# pip install torch --index-url https://download.pytorch.org/whl/cpu

pip install -r requirements.txt
```

### Step 2: Pre-Cache Multilingual Embeddings

Semantic embeddings are computed locally via **SentenceTransformers** (`sentence-transformers`) using the 384-dimensional multilingual model `paraphrase-multilingual-MiniLM-L12-v2`. At startup, `api.py` enables strict offline mode (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`) so the node never makes outbound calls to Hugging Face Hub at runtime — pre-populate the local cache before launching the service:

```bash
mkdir -p ~/.cache/huggingface/hub
curl -fsSL "https://forge.disk.direct/repo/OnMyChat/sentence_model.tar.gz" | tar -xz -C ~/.cache/huggingface/hub
```

### Step 3: Configure `config.ini`

```bash
cp config.example.ini config.ini
```

#### Example A — Full Local GPU / CPU Node (`AI_PROVIDER = local`)
```ini
[settings]
GATEWAY_URL = https://disk.direct
AI_PROVIDER = local

# LLM backend: ollama (default) | strata | openai | auto
LLM_BACKEND = ollama
OLLAMA_URL = http://localhost:11434
STRATA_URL = http://127.0.0.1:8080

DEFAULT_MODEL = gemma4:latest
WORK_MODEL = gemma4:latest
FUN_MODEL = igorls/gemma-4-E4B-it-heretic-GGUF:latest
VISION_MODEL = gemma4:latest

PUBLIC_KNOWLEDGE_TAGS = direct
APP_ROOT_DIR = /opt/direct/ai
```

> **Prefer Strata MoE instead of Ollama?** Set `LLM_BACKEND = strata` and `DEFAULT_MODEL = strata` (no Ollama installation needed), or run `./setup_strata.sh --existing-strata` to hook up an already-running Strata server. See **[Strata MoE Engine](/strata/)**.
{: .tip }

#### Example B — Agentic P2P Mode (`AI_PROVIDER = agentic`, No Local GPU Needed)
```ini
[settings]
GATEWAY_URL = https://disk.direct
AI_PROVIDER = agentic

# "auto" discovers the Public AI Node via /api/ai-node,
# or set the 32-char LinkID of your own remote GPU node:
INFERENCE_NODE = auto
INFERENCE_OLLAMA_PORT = 11434
INFERENCE_COMFY_PORT = 8188
INFERENCE_BIND_OLLAMA = 21434
INFERENCE_BIND_COMFY = 28188

DEFAULT_MODEL = gemma4:latest
WORK_MODEL = gemma4:latest
FUN_MODEL = igorls/gemma-4-E4B-it-heretic-GGUF:latest
VISION_MODEL = gemma4:latest
APP_ROOT_DIR = /opt/direct/ai
```

> **Zero-Config Local P2P Bridge**: As long as the AI service listens on **`127.0.0.1:4000`** (`aiBase=http://localhost:4000` and `localAI=true`), your **Disk Direct** storage node automatically bridges authenticated P2P chat, search, and RAG requests directly to it.
{: .important }

---

## 3. Install Local Inference Engine (For `local` / `hybrid` Modes)

*(Skip this section if you use `AI_PROVIDER = agentic`.)*

### Standard x86_64 / NVIDIA CUDA — **Ollama**

```bash
curl -fsSL https://ollama.com/install.sh | sh
sudo systemctl enable --now ollama

# Pull recommended models:
ollama pull gemma4:latest
# Optional uncensored model for Fun / Roleplay mode:
ollama pull igorls/gemma-4-E4B-it-heretic-GGUF:latest
```

### High-Capacity MoE on Consumer GPUs (`8–24 GB` VRAM) — **Strata** *(No Ollama Required)*

[**Strata**](https://github.com/Niko1221/Strata) is a standalone C++ MoE inference engine that runs `35B–120B+` Mixture-of-Experts models on a single consumer GPU + system RAM and serves an OpenAI-compatible API on `127.0.0.1:8080`. Direct supports Strata as a full drop-in replacement for Ollama (`LLM_BACKEND = strata`) or alongside Ollama (`LLM_BACKEND = auto` / `strata:<model>` prefixes):

```bash
# Fresh node install with Strata (no Ollama):
sudo ./install.sh strata

# Or connect an existing Direct node to an already-running Strata server:
./setup_strata.sh --existing-strata
```

See the full **[Strata MoE Engine](/strata/)** guide for hybrid routing, `idle-unload` VRAM sharing with ComfyUI, and headless `systemd` setup.

### Rockchip SBC NPU (`RK3588` / `RK3576`) — **RKLLAMA**

On single-board computers with a Rockchip NPU (Firefly, Orange Pi 5, Radxa Rock 5), use **RKLLAMA** for hardware NPU acceleration:

1. Clone and install **RKLLAMA**:
   ```bash
   sudo mkdir -p /opt/rkllama/models && sudo chown -R "$USER:$USER" /opt/rkllama
   git clone https://github.com/NotPunchnox/rkllama.git /opt/rkllama
   cd /opt/rkllama && pip install -e .
   ```
2. Place compiled `.rkllm` models under `/opt/rkllama/models/<model-name>/` (recommended on RK3588: `gemma-2-2b-it-rk3588-w8a8-opt-1-hybrid-ratio-0.5`).
3. Create `/etc/systemd/system/rkllama.service` listening on port `8080`:
   ```ini
   [Unit]
   Description=RKLLAMA NPU Inference Server
   After=network.target

   [Service]
   Type=simple
   User=firefly
   WorkingDirectory=/opt/rkllama
   Environment=HOME=/home/firefly
   ExecStart=/usr/local/bin/rkllama_server --processor rk3588 --port 8080 --models /opt/rkllama/models
   Restart=on-failure

   [Install]
   WantedBy=multi-user.target
   ```
4. Point `/opt/direct/ai/config.ini` to RKLLAMA:
   ```ini
   OLLAMA_URL = http://localhost:8080
   DEFAULT_MODEL = gemma-2-2b-it-rk3588-w8a8-opt-1-hybrid-ratio-0.5
   ```

---

## 4. Run the AI Node as a Systemd Service (Port `4000`)

Create `/etc/systemd/system/direct-ai.service`:

```ini
[Unit]
Description=Disk Direct AI Assistant Node
After=network.target ollama.service

[Service]
Type=simple
User=your_username
WorkingDirectory=/opt/direct/ai
Environment="PATH=/opt/direct/ai/venv/bin:/usr/local/bin:/usr/bin:/bin"
Environment="TOKENIZERS_PARALLELISM=false"
ExecStart=/opt/direct/ai/venv/bin/uvicorn api:app --host 127.0.0.1 --port 4000
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

Enable and verify:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now direct-ai
curl http://127.0.0.1:4000/api/agentic/status
```

---

## 5. Dedicated `AI Node` & `AI Assistant` Settings Sections

In **Disk Direct**, infrastructure routing and assistant persona configuration are cleanly separated into two dedicated sections under **Settings**:

### `Settings -> AI Node` (Compute, Horde & On-Device Processing)
* **AI Node Selector**: Choose **Auto (own node, fallback to public)**, a specific paired hardware node, the **Public Demo AI Node**, or standalone **`Horde AI`** (available to all users for running 100% of chats and SDXL image generations via **[AI Horde](/horde/)**).
* **Runtime Mode** *(for paired personal nodes)*: Switch live between **`Local`**, **`Hybrid (AI Horde for fun mode)`**, **`Horde (all inference via AI Horde)`**, and **`Agentic P2P`**, and pick your remote **Inference node** when running in Agentic mode.
* **AI Horde API Key, Model Filter & Save**: Enter your personal **Horde API Key** (`0000000000` for anonymous, or your key for priority Kudos queue), choose **`Auto`** or a specific live **Horde Model** (automatically filtered to capable `>= 8B` models, excluding tiny `< 8B` or debug workers, with the actual answered model badge shown under each reply in chat), and click **Save AI Node Settings**.
* **Local On-Device Processing**: Enable **Local data extraction** and **Local photo analysis** to process documents and photos directly on your device without uploading raw files.

![AI Node Settings](/images/horde_assistant.png)

### `Settings -> AI Assistant` (Persona & Prompts)
* **Assistant Profile & Character Import**: Customize the assistant's **Name** (default `June`), **Title**, **Appearance & Avatar**, how it **Calls you**, or click **Import Character** to load an existing SillyTavern `.png` / `.json` character card.
* **Work & Fun Personalities**: Define dedicated system prompts for **Work** mode (problem-solving, document analysis, and tasks) and **Fun** mode (creative chats and roleplay), plus your default storage folder for generated Creations.

![AI Assistant Settings](/images/persona.png)

---

## 6. Built-in Agentic Loop & MCP Server

**AI Assistant Direct** includes both an autonomous multi-step tool-calling loop right inside **Chats** (`/mcp`, `/tools`, `/doc`) and a standard **Model Context Protocol (MCP)** server for external AI agents (`Claude Desktop`, `OpenCode`, `Claude Code`, `Cursor`, `Antigravity`, `Hermes`):
* **Storage & Semantic Memory**: browse, search, read, and write files across your **Disk Direct** shares and query private **Memory Cards** (`search_memory`).
* **Rich Office Suite (`WordCraft`, `GridCraft`, `DeckCraft`)**: create, clone from corporate templates, convert, and surgically edit real `.docx`, `.odt`, `.xlsx`, and `.pptx` documents while preserving 100% of styles, tables, and layouts.
* **Project Management**: native **Plane.so** workspace and issue automation via your encrypted DID profile keys.

See the dedicated **[Agentic Loop & MCP](/mcp/)** guide for visual workflows, available tools, and external client configuration.
