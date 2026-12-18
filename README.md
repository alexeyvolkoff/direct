# Direct — Decentralized P2P Cloud & Local AI Platform

> Self-hosted personal cloud and sovereign AI assistant over a direct P2P WebRTC data plane.
> Your files, RAG memory, and local models stay on your hardware — the gateway only coordinates peers.

[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![Disk Direct](https://img.shields.io/badge/P2P%20Cloud-disk.direct-brightgreen.svg)](https://disk.direct)
[![AI Agent Direct](https://img.shields.io/badge/AI%20Agent-ai--agent.direct-7c3aed.svg)](https://ai-agent.direct)
[![Documentation](https://img.shields.io/badge/Docs-docs.disk.direct-0ea5e9.svg)](https://docs.disk.direct)
[![Qt](https://img.shields.io/badge/C%2B%2B%2FQt-5.15-green.svg)](core/)
[![Svelte](https://img.shields.io/badge/Web%20PWA-Svelte%205-orange.svg)](web/)
[![Python](https://img.shields.io/badge/AI%20Node-FastAPI%20%2B%20Ollama%20%7C%20Strata-3776AB.svg)](ai/)
[![App Store](https://img.shields.io/badge/App%20Store-Disk%20Direct-000000?logo=apple&logoColor=white)](https://apps.apple.com/app/disk-direct/id6812871044)
[![Google Play](https://img.shields.io/badge/Google%20Play-Disk%20Direct-34A853?logo=google-play&logoColor=white)](https://play.google.com/store/apps/details?id=net.onmydisk.app)

![Direct Live Demo — P2P WebRTC, Local Gemma 4 + RAG, and Krea 2 Turbo on 12GB VRAM](docs/demo.gif)

> **⚡ Live Entry Points:**
> - 📂 **Disk Direct:** [**disk.direct**](https://disk.direct) — P2P file manager, WordCraft / GridCraft / DeckCraft office editors, media streaming, and remote WebRTC SSH terminal.
> - 🤖 **AI Agent Direct:** [**ai-agent.direct**](https://ai-agent.direct) (also [**aiassistant.direct**](https://aiassistant.direct)) — private RAG over your folders, autonomous MCP agents, ComfyUI Creative Studio, and AI Horde client & `reGen` bridge.
> - 📱 **Mobile Apps:** [**App Store (iOS)**](https://apps.apple.com/app/disk-direct/id6812871044) · [**Google Play (Android)**](https://play.google.com/store/apps/details?id=net.onmydisk.app) — native P2P client with automatic photo sync, local AI chat, and Creative Studio over WebRTC.
> - 📚 **Documentation:** [**docs.disk.direct**](https://docs.disk.direct) — installation guides, decentralized identity (DID), personal AI & search node setup, and P2P app proxy.

---

## Mobile Apps (iOS & Android)

Connect to your home storage and AI node directly from your phone over **WebRTC P2P** — no port forwarding, VPN, or third-party cloud storage required.

[![Download on the App Store](https://img.shields.io/badge/Download%20on%20the-App%20Store-000000?style=for-the-badge&logo=apple&logoColor=white)](https://apps.apple.com/app/disk-direct/id6812871044)
[![Get it on Google Play](https://img.shields.io/badge/Get%20it%20on-Google%20Play-34A853?style=for-the-badge&logo=google-play&logoColor=white)](https://play.google.com/store/apps/details?id=net.onmydisk.app)

- **Automatic Photo & Video Sync:** Back up your camera roll straight to your home PC/NAS over direct WebRTC DataChannels, with on-device timeline and face/smart auto-albums.
- **Mobile AI Assistant & Studio:** Chat with your local LLM + folder RAG, use hands-free live voice calls, and run image/video generation on your home GPU from anywhere.
- **Private Files & Office on the Go:** Browse, stream media, share encrypted links, and edit documents on your connected nodes.
- **Passwordless DID Pairing:** Pair your phone to your nodes using cryptographic GunDB SEA keys (`mobile/` Capacitor source included in this repo).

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
  ┌─────────────────────────┐  ┌──┴─────────────────────────┐                         │ • Ollama / Strata / NPU  │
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
| [`ai/`](ai/) | **AI Assistant Node (Python)** | FastAPI service (`127.0.0.1:4000`), ChromaDB multimodal RAG, InsightFace recognition, MCP tools, pluggable LLM engines (**Ollama**, [**Strata MoE**](https://docs.disk.direct/strata/), **RKLLAMA**, OpenAI-compatible), ComfyUI Creative Studio, and AI Horde client & cooperative `reGen` ComfyUI bridge |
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

## Credits

### Contributors & Creators
- **Ivan Kozinov** — core `OnMyDiskLink` resource model (`LocalResource`, `RemoteResource`, `RootResource`, `CloudResource`), `LinkMessage` / `LinkBackend` / `MemFileBackend`, EXIF metadata parser, and `OnMyDiskLinkClient` foundations.
- **Srdjan Petrovic** — media handling and preview generation in `LocalResource` / `LocalFileBackend`, and Google Sign-In gateway integration.
- **Dominique Severine** — character LoRA for **June**, Direct's default AI assistant and mascot.
- **Ledena21** — initial **Plane.so** MCP tool integration (`ai/plane_service.py`, `ai/mcp_server.py`).

### Built With / Open-Source Foundations
- [**On My Disk**](NOTICE) (*Bineon d.o.o.*) — upstream Apache-2.0 C++/Qt storage node and link layer foundation.
- [**libdatachannel**](https://github.com/paullouisageneau/libdatachannel) (*Paul-Louis Ageneau*) — C++ WebRTC DataChannel stack powering direct P2P node tunnels.
- [**GunDB / SEA**](https://github.com/amark/gun) (*Mark Nadal*) — decentralized graph replication and cryptographic DID identity.
- [**WordCraft / GridCraft / DeckCraft**](https://github.com/storytold/wordcraft) (*Storytold*) — browser-native WASM editors for `.docx`, `.xlsx`, and `.pptx` documents.
- [**Strata**](https://github.com/Niko1221/Strata) (*Niko1221*) — standalone C++ Mixture-of-Experts (MoE) inference engine.
- [**AI Horde**](https://github.com/Haidra-Org/AI-Horde) (*Haidra-Org*) — cooperative distributed image generation network and `reGen` bridge.
- **Embedded C++/Qt components (`core/`)**: [**qhttp**](https://github.com/azadkuh/qhttp) (*Amir Zamani*), **QtWebApp** logging & template engine (*Stefan Frings*), and the **QWebChannel** WebSocket transport bridge (*Milian Wolff / KDAB*).

---

## License

Licensed under the [Apache License 2.0](LICENSE). See [NOTICE](NOTICE) for attribution, modification notices, and third-party component licenses.

