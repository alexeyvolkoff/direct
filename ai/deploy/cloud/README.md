# Direct Studio (`imagine.direct`) + ComfyUI-StrataRing Cloud Template (Tier B)

Run your own private **Direct Studio + ComfyUI-StrataRing** GPU pod on **Vast.ai** or **RunPod** with direct **P2P WebRTC** access from `imagine.direct` (desktop browser, iOS, Android) and zero port-forwarding or cloud storage proxying.

All templates are strictly **SFW** and fetch official open-weight `Comfy-Org` models at runtime (`STRATARING_PRESET=krea2|zimage|minimax_h3|all|none`).

## Architecture
- **ComfyUI + StrataRing (`:8188`):** Full 26-40 GB BF16 models on 12-16 GB GPUs (`>=64 GB` host RAM). Raw ComfyUI remains directly accessible via Vast.ai Instance Portal or RunPod HTTP proxy.
- **Direct AI API (`127.0.0.1:4000`):** Local bridge exposing Studio generation, gallery, and workflows to the P2P node.
- **Direct P2P Node (`onmydisk`):** Generates a persistent `LinkID` (saved in `/workspace/onmydisk_config`) and prints a 1-click URL in pod logs:
  ```text
  https://imagine.direct/?ai_node=<LinkID>
  ```
- **Zero-Knowledge P2P:** Prompts, images, and videos travel directly over encrypted WebRTC DataChannel between your browser and your rented GPU container.

## RunPod / Docker Template Settings
- **Container Image:** `ghcr.io/alexeyvolkoff/direct-studio-cloud:latest` *(built from `ai/deploy/cloud/Dockerfile` on top of `ghcr.io/alexeyvolkoff/comfyui-strataring:latest`)*
- **Container Disk:** `35 GB`
- **Volume Disk:** `80 GB` (`140 GB` for `minimax_h3` / `all`) mounted at `/workspace`
- **Expose HTTP Ports:** `8188`
- **Environment Variables:**
  ```text
  STRATARING_PRESET=krea2
  STRATARING_BG_DOWNLOAD=1
  DIRECT_NODE_NAME=Cloud-GPU-Studio
  ```

## Connecting from `imagine.direct`
1. Start the Pod and open its **Logs** tab.
2. Copy the printed `https://imagine.direct/?ai_node=<LinkID>` link (or paste `<LinkID>` in **Settings -> AI Node -> Connect Custom Node**).
3. Your browser connects directly to your rented GPU over P2P WebRTC.
