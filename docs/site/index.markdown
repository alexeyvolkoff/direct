---
layout: home
title: Home
nav_order: 0
---
## Welcome to **Disk Direct** & **AI Agent Direct**
<hr>

Welcome to the official documentation for [**Disk Direct**](https://disk.direct) and [**AI Agent Direct**](https://ai-agent.direct) — a decentralized personal cloud and private AI workspace where your files, knowledge index, and cryptographic identity stay under your control. Data travels directly between your devices over encrypted **WebRTC DataChannels**, while the signaling gateway coordinates peer discovery and fallback relay without storing your files.

![Disk Direct Workspace](/images/file_manager.png)

### 📁 Core Storage, Nodes & Connectivity
Connect browsers, mobile devices, laptops, mini-PCs, NAS boxes, and routers into a unified multi-device P2P storage fabric:
* **[Getting Started](/getstarted/)**: Set up decentralized DID sign-in, explore **Files**, **Chats**, **Creations**, **Knowledge**, and **Media Library** from the sidebar, connect local folders or hardware nodes, and create secure public or DID shares.
* **[Decentralized Identity (DID)](/did/)**: Self-sovereign `did:gun` keypairs, flexible display nicknames with `#tag` fingerprints, one-click `.json` keyfile backup & passwordless sign-in, and P2P node trust.
* **[Node Deployment & Modes (Linux, OpenWrt, Windows, macOS)](/advanced/)**: Install the standalone P2P node on **Linux**, **OpenWrt routers** (`mips`/`mipsel`/`armv7`/`arm64`), **Windows**, or **macOS**, explore all operating modes (**Storage-only**, **Agentic P2P**, **Full Local AI**, **Hybrid**, **Public Guest AI**), and use **WebSSH** & **`omd-tunnel`**.
* **[Self-Hosting & Hybrid Gateway](/selfhosting/)**: Deploy your own zero-lock-in **Direct Gateway v2** via **Docker on a VPS**, **Docker on a Home Box behind a tunnel** (`cloudflared` / Webhook Relay), or **Zero-VPS Cloudflare Workers + Durable Objects** with **DTLS Fingerprint Channel Binding** and pluggable TURN.
* **[OpenWrt Routers](/openwrt/)**: Dedicated `.ipk` installation guide (`mips`, `mipsel`, `armv7`, `arm64`) for turning Wi-Fi routers with USB storage into `< 5 W` always-on P2P cloud nodes and LuCI/SSH gateways.
* **[External Cloud Storage (rclone)](/external/)**: Mount **ProtonDrive**, **WebDAV**, and other external cloud providers directly into your node.

### 🤖 Private AI & Knowledge Workspace
Turn your storage into an intelligent, privacy-preserving workspace powered by **AI Agent Direct**:
* **[Personal AI Node](/ainode/)**: Deploy the local AI service (`:4000`) with **Ollama** (CPU/CUDA/Metal), **Rockchip RKLLAMA** (NPU), **Hybrid**, **Horde AI**, or zero-GPU **Agentic P2P** inference, and configure node routing vs assistant persona in dedicated **AI Node** and **AI Assistant** settings tabs.
* **[Semantic Search](/searchnode/)**: Search documents, photos, videos, and people by meaning across 50+ languages using the unified multimodal vector index.
* **[Storage as Knowledge (RAG)](/rag/)**: Browse multimodal **Memory Cards** right from the sidebar, find specific people and photos with on-device facial & vision recognition, and chat with your private documents.
* **[Media Library](/media/)**: Explore all photos and videos in a chronological **Timeline** with a Year-Month scrubber and automatic **Auto-Albums** (**People**, **Moments & Trips**, **Places**, **Themes & Tags**) across **Media Library**, **Creations**, and File Manager photo/video roll views.
* **[Agentic Loop & MCP](/mcp/)**: Automate multi-step tasks and Office document creation (`WordCraft`, `GridCraft`, `DeckCraft`) in chat or connect external MCP agents.
* **[Image Generation (Creations)](/creations/)** *(Optional)*: Render artworks in **Creations** (`Express` SDXL + DMD2, CivitAI LoRAs, one-shot face/reference conditioning, plus optional cloud `Studio` & `Video`) via local or P2P-tunneled **ComfyUI**.
* **[Remote GPU on Vast.ai](/vast-gpu/)**: Connect an external on-demand **Vast.ai / RunPod** GPU container (`ComfyUI-StrataRing` BF16 on cheap 12–16 GB GPUs) directly to **Imagine Direct** via P2P `LinkID` — no full home node or port forwarding required.
* **[AI Horde & Cooperative reGen Bridge](/horde/)**: Tap into crowdsourced **AI Horde** (`aihorde.net`) 8B-128B+ creative models & SDXL image generation, and share a single local GPU between the official **`horde-worker-reGen`** worker and **Creations** Studio via the cooperative ComfyUI bridge (`/horde`).
* **[Terminal & Coding](/coding/)**: Access your nodes via the in-browser P2P SSH terminal and run any autonomous TUI coding harness (**OpenCode**, **Claude Code**, **Codex**, **Aider**, **Hermes**) or connect desktop IDEs via `omd-tunnel` and **MCP**.
* **[P2P App Proxy](/apps/)**: Launch any localhost web application (`127.0.0.1:<port>` — **ComfyUI**, **GenVault**, **Memos**, **DocuSeal**, **Gitea**, **Home Assistant**, and more) directly inside **Disk Direct** over encrypted WebRTC DataChannels with zero open firewall ports.

### 💳 Editions & Pricing
Start free forever with the open-source self-hosted stack, or choose a managed option processed via **Paddle.com** (Merchant of Record, 14-day refund policy):
* **[Community / Self-Hosted ($0)](/selfhosting/)**: Full open-source P2P node, local AI & Docker/Cloudflare self-hosted gateway ([GitHub](https://github.com/alexeyvolkoff/direct)).
* **[Disk Direct Pro — Zero-VPS Relay ($9/mo)](/pricing/)**: Seamless phone-to-PC remote access without renting a VPS or configuring Docker.
* **[Turnkey AI Studio Pack ($29 one-time)](/pricing/)**: Pre-tuned **Krea 2**, **Z-Image** & **MiniMax-H3** workflows + **3 months of Pro Relay** included.
* **[Enterprise / GPU Cloud](mailto:support@disk.direct?subject=Disk%20Direct%20Enterprise%20Inquiry)**: Dedicated private relays, custom deployments & SLA support.

### 🌐 Publishing, Hardware & Support
* **[Editions & Pricing](/pricing/)**: Full comparison table, managed GPU hour packs, and Paddle checkout.
* **[Sites Engine](/sites/)**: Publish Jekyll websites directly from your storage node over P2P tunnels.
* **[Folder Synchronization](/sync/)**: Mobile camera auto-backup, Obsidian vault sync, and scheduled backup workflows.
* **[Recommendations](/recommendations/)**: Recommended hardware profiles (routers, SBCs, mini-PCs, GPU workstations, and CPU-only Agentic laptops) and security best practices.
* **[About](/about/)**: Core architectural principles and open-source mission behind **Disk Direct**.
* **[Support](/support/)**: Official support channels (`support@disk.direct`, GitHub Issues, Discord).
* **Legal:** [Terms of Service](/terms/) · [Privacy Policy](/privacy/) · [14-Day Refund Policy](/refund/)

<br>
*Select a guide from the left navigation sidebar or the links above to get started!*
