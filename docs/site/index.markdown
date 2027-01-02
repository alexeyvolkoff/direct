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
* **[Private Local-First AI Chat & Characters](/local-ai-characters/)**: Why cloud AI character platforms break trust, how client-side E2EE keeps your chats and V2 Character Cards yours, and how to start free in your browser via **AI Horde** even without a home GPU or node.
* **[Ask Your AI Agent to Install](/install-agent/)**: Copy a single prompt into **Claude Code**, **Antigravity**, **Codex**, **OpenCode**, or **Cursor** to automatically install a local Personal AI Node or deploy a Pay-As-You-Go Sovereign GPU Node on **Vast.ai**.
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

### 🌐 Publishing, Hardware & Support
* **[Sites Engine](/sites/)**: Publish Jekyll websites directly from your storage node over P2P tunnels.
* **[Folder Synchronization](/sync/)**: Mobile camera auto-backup, Obsidian vault sync, and scheduled backup workflows.
* **[Recommendations](/recommendations/)**: Recommended hardware profiles (routers, SBCs, mini-PCs, GPU workstations, and CPU-only Agentic laptops) and security best practices.
* **[About](/about/)**: Core architectural principles and open-source mission behind **Disk Direct**.
* **[Support](/support/)**: Official support channels (`support@disk.direct`, GitHub Issues, Discord).
* **Legal:** [Terms of Service](/terms/) · [Privacy Policy](/privacy/) · [Refund Policy](/refund/)

<br>
*Select a guide from the left navigation sidebar or the links above to get started!*

<div id="ext-storefront-slot" style="display:none; margin-top: 2rem;"></div>
<script>
(function () {
  var slot = document.getElementById("ext-storefront-slot");
  if (!slot || typeof fetch !== "function") return;
  var lang = ((navigator.language || "en") + "").slice(0, 2).toLowerCase();
  fetch("https://ai-agent.direct/ext/storefront?surface=docs&lang=" + encodeURIComponent(lang), { mode: "cors" })
    .then(function (r) { return r.ok ? r.json() : null; })
    .then(function (data) {
      if (!data || data.enabled !== true || !Array.isArray(data.cards) || !data.cards.length) return;
      var hr = document.createElement("hr");
      var h2 = document.createElement("h2");
      h2.textContent = data.title || "";
      var sub = document.createElement("p");
      sub.textContent = data.subtitle || "";
      var statusEl = document.createElement("div");
      statusEl.style.cssText = "display:none;margin:12px 0;padding:10px 14px;border-radius:8px;border:1px solid rgba(129,140,248,0.45);background:rgba(99,102,241,0.12);";
      var grid = document.createElement("div");
      grid.style.cssText = "display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:14px;margin:16px 0;";

      data.cards.forEach(function (card) {
        var box = document.createElement("div");
        box.style.cssText = "display:flex;flex-direction:column;gap:8px;padding:16px;border-radius:10px;border:1px solid " + (card.featured ? "#818cf8" : "rgba(148,163,184,0.3)") + ";";
        var h3 = document.createElement("h3");
        h3.style.margin = "0";
        h3.textContent = (card.title || "") + (card.price ? " — " + card.price + (card.period ? " " + card.period : "") : "");
        box.appendChild(h3);
        if (card.desc) {
          var p = document.createElement("p");
          p.style.cssText = "margin:0;font-size:0.9rem;";
          p.textContent = card.desc;
          box.appendChild(p);
        }
        var row = document.createElement("div");
        row.style.cssText = "display:flex;flex-wrap:wrap;gap:8px;margin-top:auto;padding-top:6px;";
        (card.actions || []).forEach(function (act) {
          if (act.kind === "link" && act.href) {
            var a = document.createElement("a");
            a.className = "btn" + (act.primary ? " btn-primary" : "");
            a.href = act.href;
            a.textContent = act.label || "";
            row.appendChild(a);
          } else if (act.kind === "checkout" && act.endpoint && act.plan_id) {
            var btn = document.createElement("button");
            btn.type = "button";
            btn.className = "btn" + (act.primary ? " btn-primary" : "");
            btn.textContent = act.label || "";
            btn.addEventListener("click", function () {
              btn.disabled = true;
              fetch(act.endpoint, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ plan_id: act.plan_id, source: "docs_home" })
              })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (res) {
                  statusEl.style.display = "block";
                  if (res && res.checkout_url) {
                    window.open(res.checkout_url, "_blank", "noopener,noreferrer");
                    statusEl.textContent = data.checkout_opened_msg || "";
                  } else {
                    statusEl.textContent = data.checkout_soon_msg || "";
                  }
                })
                .catch(function () {
                  statusEl.style.display = "block";
                  statusEl.textContent = data.checkout_soon_msg || "";
                })
                .finally(function () { btn.disabled = false; });
            });
            row.appendChild(btn);
          }
        });
        box.appendChild(row);
        grid.appendChild(box);
      });

      slot.appendChild(hr);
      slot.appendChild(h2);
      if (data.subtitle) slot.appendChild(sub);
      slot.appendChild(grid);
      slot.appendChild(statusEl);
      if (data.note) {
        var n = document.createElement("p");
        n.style.cssText = "font-size:0.85rem;opacity:0.8;";
        n.textContent = data.note;
        slot.appendChild(n);
      }
      slot.style.display = "block";
    })
    .catch(function () {});
})();
</script>
