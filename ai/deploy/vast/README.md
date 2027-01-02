# Direct Sovereign Personal AI Node (Pay-As-You-Go Vast.ai)

Turns any affordable 12-24 GB Vast.ai GPU (`vastai/comfy` base image) into a complete,
private, sovereign Direct Personal AI & Creative Cloud Node:

- **Direct P2P Node (`onmydisk`)**: Encrypted WebRTC DataChannel with persistent `LinkID` in `/workspace/direct/onmydisk_config` (identical across sleep/wake cycles).
- **Direct AI Backend (`onmychat :4000`)**: Chat, local ChromaDB RAG, voice, MCP tools, and Creative Studio.
- **Ollama (`:11434`)**: Local open-weight LLMs persisted in `/workspace/direct/ollama_models` (`OLLAMA_KEEP_ALIVE=5m` so VRAM frees cleanly for ComfyUI).
- **ComfyUI + StrataRing (`:8188`)**: Full-precision BF16 **Krea 2** and **MiniMax H3** video + stereo audio on 12-16 GB GPUs.
- **Personal GunDB Hub (`:8765`)**: Optional private sync relay persisted in `/workspace/direct/gun_radata`.
- **Pay-As-You-Go Idle Watchdog (`idle_watchdog.py`)**: Automatically stops the Vast.ai GPU instance after `IDLE_SLEEP_MINUTES` of inactivity (when `VAST_API_KEY` is provided), dropping billing to storage-only pennies/day until woken up.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `DIRECT_NODE_NAME` | `My-Direct-Node` | Display name in Disk Direct / AI Agent Direct |
| `STRATARING_PRESET` | `krea2` | `krea2`, `zimage`, `minimax_h3`, `all`, or `none` |
| `DIRECT_OLLAMA_MODELS` | `qwen3:8b` | Comma-separated Ollama models to preload |
| `WORK_MODEL` | `qwen3:8b` | Default Work mode LLM |
| `FUN_MODEL` | `${WORK_MODEL}` | Default Creative/Fun mode LLM |
| `ENABLE_PERSONAL_HUB` | `1` | Run personal GunDB relay on port `8765` |
| `ENABLE_POLYSTRATA` | `0` | `1` = install self-contained PolyStrata MoE bundle (`26B-95B` MoE models on 12-16 GB GPUs) |
| `IDLE_SLEEP_MINUTES` | `20` | Auto-stop Vast.ai GPU after N idle minutes (`0` = off) |
| `VAST_API_KEY` | *(empty)* | Optional user Vast.ai API key enabling idle auto-stop |
