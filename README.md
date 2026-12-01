# Direct — Decentralized P2P Cloud & Local AI Platform

> Self-hosted personal cloud and sovereign AI assistant over a direct P2P WebRTC data plane.
> Your files, RAG memory, and local models stay on your hardware — the gateway only coordinates peers.

[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![Disk Direct](https://img.shields.io/badge/P2P%20Cloud-disk.direct-brightgreen.svg)](https://disk.direct)
[![AI Agent Direct](https://img.shields.io/badge/AI%20Agent-ai--agent.direct-7c3aed.svg)](https://ai-agent.direct)
[![Documentation](https://img.shields.io/badge/Docs-docs.disk.direct-0ea5e9.svg)](https://docs.disk.direct)
[![Qt](https://img.shields.io/badge/C%2B%2B%2FQt-5.15-green.svg)](core/)
[![Svelte](https://img.shields.io/badge/Web%20PWA-Svelte%205-orange.svg)](web/)
[![Python](https://img.shields.io/badge/AI%20Node-FastAPI%20%2B%20Ollama-3776AB.svg)](ai/)

![Direct Live Demo — P2P WebRTC, Local Gemma 4 + RAG, and Krea 2 Turbo on 12GB VRAM](docs/demo.gif)

> **⚡ Live Entry Points:**
> - 📂 **Disk Direct:** [**disk.direct**](https://disk.direct) — P2P file manager, WordCraft / GridCraft / DeckCraft office editors, media streaming, and remote WebRTC SSH terminal.
> - 🤖 **AI Agent Direct:** [**ai-agent.direct**](https://ai-agent.direct) (also [**aiassistant.direct**](https://aiassistant.direct)) — private RAG over your folders, autonomous MCP agents, ComfyUI Creative Studio, and AI Horde client & `reGen` bridge.
> - 📚 **Documentation:** [**docs.disk.direct**](https://docs.disk.direct) — installation guides, decentralized identity (DID), personal AI & search node setup, and P2P app proxy.

---

## Architecture

```text
  Browser / Mobile PWA (web/, mobile/)        Storage Node (core/)                    AI Assistant Node (ai/)
  ┌──────────────────────────────┐            ┌──────────────────────────┐  RAG /     ┌──────────────────────────┐
  │ disk.direct                  │ WebRTC     │ files · media · terminal │  MCP tools │ FastAPI · ChromaDB RAG   │
  │ ai-agent.direct              ├──DataCh───►│ P2P Storage Node (C++/Qt)├───────────►│ MCP agent · Face Engine  │
  └────▲──────────▲──────────────┘  (direct)  └──────────▲───────────────┘  localhost └────────────┬─────────────┘
       │          │                                      │  127.0.0.1:4000                         │
       │ DID auth │ WebSocket signaling                  │ TLS control link                        ▼
       │ & sync   │ & ICE negotiation                    │ (LinkMessage)              ┌──────────────────────────┐
       ▼          └───────────────┬──────────────────────┘                            │ Local Compute & Horde    │
  ┌─────────────────────────┐  ┌──┴─────────────────────────┐                         │ • Ollama / RKLLAMA (LLM) │
  │ services/gun-hub        │  │ core/Gateway.pro           │                         │ • ComfyUI (SDXL + DMD2)  │
  │ GunDB DID relay, chats, │  │ Signaling coordinator &    │                         │ • AI Horde Client/Bridge │
  │ device cert authority   │  │ TURN fallback (coturn)     │                         └──────────────────────────┘
  └─────────────────────────┘  └────────────────────────────┘
```

---

## Monorepo Structure

| Directory | Component | Description |
| :--- | :--- | :--- |
| [`core/`](core/) | **P2P Node & Gateway (C++ / Qt)** | `Node.pro` (Linux, Windows, macOS, OpenWrt storage & SSH daemon), `Gateway.pro` (signaling server), and `OnMyDiskLink/` (Apache-2.0 upstream WebRTC DataChannel & TLS link layer) |
| [`ai/`](ai/) | **AI Assistant Node (Python)** | FastAPI service (`127.0.0.1:4000`), ChromaDB multimodal RAG, InsightFace recognition, MCP tools, ComfyUI Creative Studio, and AI Horde client & cooperative `reGen` ComfyUI bridge |
| [`web/`](web/) | **Unified Web Client (Svelte 5)** | Single PWA serving `disk.direct` and `ai-agent.direct`: file manager, office suite, terminal, AI chat, memory cards, Media Library (timeline & auto-albums), and studio |
| [`mobile/`](mobile/) | **Mobile Apps (Capacitor)** | Native iOS and Android apps (**Disk Direct**) |
| [`services/`](services/) | **Coordination Microservices** | `gun-hub/` (GunDB SEA DID relay & device PKI), `coturn/` (TURN server config), and `webpush/` |
| [`docs/`](docs/) | **Documentation** | Technical specifications, screenshots, and the documentation site (`docs/site/`) |

---

## Quick Development Start

### 1. C++ Storage Node & Signaling Gateway (`core/`)
```bash
cd core

# Build Signaling Gateway -> core/run/bin/omd-server
qmake Gateway.pro && make -j$(nproc)

# Build P2P Storage Node -> core/Node/target/usr/bin/onmydisk
qmake Node.pro && make -j$(nproc)
```

### 2. Local AI Assistant Node (`ai/`)
```bash
cd ai
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp config.example.ini config.ini
uvicorn api:app --host 127.0.0.1 --port 4000
```

### 3. Web PWA Client (`web/`)
```bash
cd web
npm install --legacy-peer-deps
npm run dev
```

### 4. Self-Hosted Gateway Stack (`docker-compose.yml`)
```bash
docker compose up -d
```

---

## License

Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for attribution, modification notices, and third-party component licenses.

