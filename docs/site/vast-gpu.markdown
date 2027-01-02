---
layout: page
title: Remote GPU on Vast.ai
permalink: /vast-gpu/
nav_order: 8.5
---
# 🚀 Connect a Remote Cloud GPU (Vast.ai) — No Full Node Needed
<hr>

Want to generate full-precision **BF16 images and videos** (**Krea 2 BF16**, **Z-Image Turbo BF16**, **MiniMax H3 Video + Audio BF16**) in **Direct Studio (`imagine.direct`)** or **Disk Direct Creations** — **without buying an expensive GPU and without installing a full home AI node**?

With **GPU Render Node** mode, your browser or mobile app keeps your chats, prompts, gallery, and DID account right where they are, while offloading only the heavy **ComfyUI + StrataRing** rendering directly over **encrypted P2P WebRTC** to a cheap on-demand GPU container on **Vast.ai** (~**$0.10–$0.30/hr**).

> **Why StrataRing Makes Cloud GPUs 5–10× Cheaper**: Full unquantized **26 GB Krea 2 BF16** and **40 GB MiniMax H3 BF16** models normally require an 80 GB A100/H100 ($2.00–$3.50/hr). Our built-in [**ComfyUI-StrataRing**](https://github.com/alexeyvolkoff/ComfyUI-StrataRing) engine streams layers asynchronously from system RAM over PCIe, letting the exact same full BF16 weights run smoothly on affordable **12–16 GB GPUs** (RTX 4070 / 3090 / 5070 / L4) with `≥ 64 GB` host RAM.
{: .tip }

---

## 1. How It Works (External GPU Without a Full Node)

```text
Browser / Mobile App (imagine.direct or disk.direct)
   │  • Chat, Prompts, Gallery & DID stay here
   │  • Zero port forwarding, zero SSH tunnels, zero cloud storage proxying
   ▼  Encrypted P2P WebRTC DataChannel (by LinkID)
Vast.ai GPU Container (Direct Render Node)
   ├── onmydisk (lightweight P2P daemon → prints your LinkID)
   └── ComfyUI :8188 + StrataRing (Krea 2 / Z-Image / MiniMax H3 / SDXL)
```

* **No full node installation required:** You do not need to install Ollama, ChromaDB, or any software on your laptop or phone.
* **No port-forwarding or CORS headaches:** The container's embedded `onmydisk` P2P daemon connects outbound via WebRTC and gives you a single 10-character **`LinkID`**.
* **100% private IaaS isolation:** You rent the GPU directly on your own Vast.ai account. Your prompts, reference photos, custom LoRAs, and generated outputs travel strictly peer-to-peer between your browser and your private pod.
* **Pay only while rendering:** Stop/pause the instance when you are done; resume it anytime and reconnect with the same persistent `LinkID`.

---

## 2. Choose Your Vast.ai Template (2 Minutes)

### Option A (Recommended): Full Sovereign Personal AI Node (Chat + RAG + Studio + Personal Hub, Pay-As-You-Go)

Want a **complete personal replica of the full Direct AI Node** — local **Ollama LLMs**, **Direct AI (`:4000` Chat, ChromaDB RAG, Voice, MCP)**, **ComfyUI + StrataRing (`:8188` Krea 2 / MiniMax H3)**, your own **Personal GunDB Sync Hub (`:8765`)**, persistent **`LinkID`** across sleep/wake cycles, and an automatic **Pay-As-You-Go Idle Auto-Sleep Watchdog**?

👉 [**Launch Full Sovereign Direct Node on Vast.ai**](https://cloud.vast.ai/create/?template_id=27e879f7c67ba26e3e4432baac416aec&ref_id=935935)

*(Template Hash: `27e879f7c67ba26e3e4432baac416aec` — provisions automatically via `ai/deploy/vast/provision_sovereign_node.sh`. Set `VAST_API_KEY` + `IDLE_SLEEP_MINUTES=20` in env vars so GPU billing stops automatically whenever you are idle, and resume in ~20 seconds with the exact same `LinkID`! The pod starts with official open-weight defaults (`qwen3:8b` + `Krea 2 BF16`), and you can log in over SSH anytime to install any other Ollama, PolyStrata, GGUF, or ComfyUI models you want.)*

> **Using Claude Code, Antigravity, Codex, or Cursor?** You can also let your agent deploy and verify this node for you automatically — see [**Ask Your AI Agent to Install**](/install-agent/).
{: .tip }

### Option B: Lightweight GPU Render Node (Studio Images & Video Only)

If you only need a remote **ComfyUI + StrataRing** GPU renderer for **Imagine Direct** without Ollama or a personal hub:

👉 [**Launch Direct GPU Render Node on Vast.ai**](https://cloud.vast.ai/create/?template_id=68e43ddaf204bf95853392b4f85f1a59&ref_id=935935)

*(Template ID: `68e43ddaf204bf95853392b4f85f1a59` — based on `ghcr.io/alexeyvolkoff/direct-studio-cloud:latest`.)*

### Step 2: Pick an Affordable Machine

Use these filters in the Vast.ai marketplace for the best price-to-speed ratio:

| Parameter | Recommended Minimum | Why |
|---|---|---|
| **GPU VRAM** | **`≥ 12 GB`** (RTX 4070, 3090, 4080, 5070, L4, A4000) | StrataRing runs full 26–40 GB BF16 models on 12–16 GB VRAM |
| **System RAM** | **`≥ 64 GB`** | Required to hold BF16 weights in host memory for fast PCIe streaming |
| **Disk Space** | **`80 GB`** (`140 GB` for MiniMax H3 / `all`) | Stores downloaded open-weight models in `/workspace` |
| **Download Speed** | **`≥ 500 Mbps`** | Fast initial model fetch on first boot |

### Step 3: Optional Environment Variables

Before clicking **Rent**, you can customize which open-weight model preset is fetched automatically on boot via **Edit Template → Environment Variables**:

```text
STRATARING_PRESET=krea2          # options: krea2 | zimage | minimax_h3 | all | none
STRATARING_BG_DOWNLOAD=1         # start UI immediately while models finish downloading
DIRECT_NODE_NAME=Cloud-GPU-Studio
```

### Step 4: Copy Your `LinkID` from Instance Logs

1. Once the instance status changes to **Running**, open its **Logs** panel in Vast.ai.
2. Look for the printed Direct P2P banner showing your persistent **`LinkID`** (stored on `/workspace/onmydisk_config` so it survives pauses and restarts) and 1-click URL:
   ```text
   LinkID: <YOUR_10_CHAR_LINK_ID>
   https://imagine.direct/?render_node=<YOUR_10_CHAR_LINK_ID>
   ```

---

## 3. Connect the GPU in Direct Studio (No Full Node Required)

### Option A — Attach as a Dedicated **GPU Render Node** *(Recommended)*

This mode keeps your existing workspace, chat assistant, and browser gallery untouched and routes **only image & video generation** to your Vast.ai GPU:

1. Open [**imagine.direct**](https://imagine.direct) (or open **Creations** from the sidebar in **Disk Direct** / mobile app).
2. Click the **GPU Render Node** pill in the top Studio toolbar (next to the model/settings controls).
3. Paste your **`LinkID`** and click **Connect** — or simply open the 1-click link `https://imagine.direct/?render_node=<LinkID>`.
4. Studio probes your container over P2P (`/krea/render-node/probe`) and displays a green **Online** badge with your GPU model, VRAM, and detected capabilities (`StrataRing`, `Krea 2 BF16`, `Z-Image`, `MiniMax H3`, `SDXL`).
5. Generate freely! All renders execute directly on your rented GPU with zero cloud-credit deductions and no subscription limits.

> **Sleeping / Paused Instances**: When you stop your Vast.ai instance to save money, the Studio badge automatically switches to **Sleeping** and remembers your `LinkID`. Next time you start the pod, just click **↻ Check** to resume rendering immediately.
{: .note }

### Option B — Connect as a Full Cloud AI Node (`?ai_node=<LinkID>`)

If you also want the container's embedded Direct AI API (`:4000`) to serve workflows and gallery storage directly from `/workspace`:

* Open `https://imagine.direct/?ai_node=<LinkID>`, or
* Go to **Settings → AI Node → Connect Custom Node** and paste the same `LinkID`.

### Option C — Direct Raw ComfyUI Access (`:8188`)

Power users can still open the container's native **ComfyUI** interface (`:8188`) at any time via the **Vast.ai Instance Portal** to edit custom node graphs, install extra LoRAs into `/workspace/ComfyUI/models/loras/`, or inspect workflows.

---

## 4. Other Cloud Templates & RunPod / Custom Docker

### Additional Vast.ai Standalone ComfyUI-StrataRing Templates
If you prefer pure ComfyUI without Direct Studio's P2P bridge:
* **Standalone Krea 2 BF16 (StrataRing):** `https://cloud.vast.ai/create/?template_id=43999bbbf869510555a01d7b6086f958&ref_id=935935`
* **Standalone MiniMax H3 Video + Audio BF16 (StrataRing):** `https://cloud.vast.ai/create/?template_id=279d005288dbfb7c0678a1aaa15e3d10&ref_id=935935`

### Running on RunPod or Any Docker GPU Host
You can run the exact same **Direct Render Node** container on RunPod or any Linux machine with NVIDIA Container Toolkit:

* **Docker Image:** `ghcr.io/alexeyvolkoff/direct-studio-cloud:latest`
* **Container Disk:** `35 GB`
* **Volume Mount:** `/workspace` (`80–140 GB`)
* **Exposed HTTP Port:** `8188` *(optional — P2P WebRTC works even without opening ports)*
* **Environment:** `STRATARING_PRESET=krea2`, `STRATARING_BG_DOWNLOAD=1`

Start the container, grab the `LinkID` from stdout logs, and paste it into **GPU Render Node** in [**imagine.direct**](https://imagine.direct) — works identically from desktop browsers, iOS, and Android!
