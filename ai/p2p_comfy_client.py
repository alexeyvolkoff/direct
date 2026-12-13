"""
p2p_comfy_client.py — Modal-style remote GPU Render Node over Direct P2P WebRTC.

Allows a user onboarded on imagine.direct / ai-agent.direct (keeping browser/local
storage and LLM/Director on their primary AI node) to offload image & video
generation to ANY remote ComfyUI node identified by its Direct P2P LinkID
(e.g. a rented Vast.ai / RunPod GPU node running ComfyUI + StrataRing + headless
`onmydisk`, which may periodically sleep/stop when idle).

Transport reuses `agentic_tunnel.RawPortTunnel` + `p2p_client.SignalingClient`
with zero C++ node changes (`COMFY_TUNNEL_PORT = 8188`, with automatic fallback
to `18188` for `vastai/comfy` portal-proxied instances).
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import json
import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import aiohttp

from agentic_tunnel import RawPortTunnel
from config import SETTINGS
from p2p_client import P2PError, P2PSettings, P2PTimeout, SignalingClient

log = logging.getLogger("p2p_comfy_client")

_LINK_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,80}$")

# Per-request active render node context (mirrors Modal's transparent hook into core_service)
_ACTIVE_RENDER_NODE: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    "active_render_node", default=None
)

# Short-lived probe cache per link_id: online=20s, offline=5s (fast wake detection after Vast.ai sleep)
_PROBE_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_PROBE_ONLINE_TTL = 20.0
_PROBE_OFFLINE_TTL = 5.0

# Remember which remote ComfyUI port worked for each link_id (8188 vs 18188 on vastai/comfy)
_PORT_HINT: Dict[str, int] = {}


class RenderNodeOfflineError(RuntimeError):
    """Raised when the user's configured P2P GPU Render Node is sleeping, stopped, or unreachable."""

    def __init__(self, link_id: str, reason: str = ""):
        self.link_id = link_id
        self.reason = reason
        msg = (
            f"GPU Render Node ({link_id}) is offline or sleeping"
            + (f": {reason}" if reason else "")
            + ". Start your Vast.ai / cloud GPU instance or disconnect the Render Node in Studio."
        )
        super().__init__(msg)


def sanitize_render_node_id(raw: Any) -> str:
    val = str(raw or "").strip()
    if not val or val.lower() in ("none", "off", "local", "default", "auto", "false"):
        return ""
    if not _LINK_ID_RE.match(val):
        return ""
    return val


def resolve_render_node_id(ctx=None, explicit_settings: dict | None = None, headers=None) -> str:
    """Resolves active Render Node LinkID: header > request settings > ctx.settings > config RENDER_NODE."""
    if headers is not None:
        hdr = sanitize_render_node_id(headers.get("X-OMD-Render-Node") or headers.get("x-omd-render-node"))
        if hdr:
            return hdr
    if isinstance(explicit_settings, dict):
        s_val = sanitize_render_node_id(
            explicit_settings.get("render_node") or explicit_settings.get("render_node_id")
        )
        if s_val:
            return s_val
    if ctx is not None:
        direct_attr = sanitize_render_node_id(getattr(ctx, "render_node_id", ""))
        if direct_attr:
            return direct_attr
        c_settings = getattr(ctx, "settings", None)
        if isinstance(c_settings, dict):
            c_val = sanitize_render_node_id(
                c_settings.get("render_node") or c_settings.get("render_node_id")
            )
            if c_val:
                return c_val
    return sanitize_render_node_id(SETTINGS.get("RENDER_NODE", ""))


def get_active_render_node() -> Optional[Dict[str, Any]]:
    return _ACTIVE_RENDER_NODE.get()


def is_render_node_active() -> bool:
    cur = _ACTIVE_RENDER_NODE.get()
    return bool(cur and cur.get("link_id") and cur.get("comfy_url"))


def get_active_render_comfy_url() -> str:
    cur = _ACTIVE_RENDER_NODE.get()
    return str(cur.get("comfy_url") or "") if cur else ""


class _PerNodeForwarder:
    """Localhost TCP listener that proxies each accepted connection over a P2P RawPortTunnel."""

    def __init__(self, link_id: str, remote_port: int, signaling_token: str = ""):
        self.link_id = link_id
        self.remote_port = remote_port
        self.signaling_token = signaling_token
        self.last_used = time.monotonic()
        self.last_error = ""
        self._server: Optional[asyncio.AbstractServer] = None
        self._bind_port: int = 0
        self._tasks: set[asyncio.Task] = set()
        self._settings = P2PSettings.from_settings(SETTINGS)
        self._settings.handshake_timeout = float(SETTINGS.get("RENDER_NODE_HANDSHAKE_TIMEOUT", 10.0) or 10.0)
        self._settings.token = self._resolve_token(signaling_token)
        self._signaling = SignalingClient(self._settings)

    @staticmethod
    def _resolve_token(req_token: str) -> str:
        tok = (req_token or "").strip()
        if len(tok) >= 24:
            return tok
        cfg_tok = str(SETTINGS.get("AI_TOKEN", "") or "").strip()
        if len(cfg_tok) >= 24 and cfg_tok != "your_ai_token_here":
            return cfg_tok
        return tok

    def update_token(self, req_token: str) -> None:
        resolved = self._resolve_token(req_token)
        if resolved:
            self.signaling_token = resolved
            self._settings.token = resolved

    @property
    def bind_url(self) -> str:
        return f"http://127.0.0.1:{self._bind_port}"

    async def start(self) -> None:
        if self._server is not None:
            return
        self._server = await asyncio.start_server(self._handle_client, "127.0.0.1", 0)
        sock = self._server.sockets[0]
        self._bind_port = sock.getsockname()[1]
        self.last_used = time.monotonic()
        log.info(
            "[RenderNode] Forwarder listening on 127.0.0.1:%d -> %s:%d",
            self._bind_port, self.link_id, self.remote_port,
        )

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            try:
                await self._server.wait_closed()
            except Exception:
                pass
            self._server = None
        for t in list(self._tasks):
            t.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        await self._signaling.close()

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.last_used = time.monotonic()
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        tunnel = RawPortTunnel(self._settings, self._signaling, self.link_id, self.remote_port)
        try:
            await tunnel.open()
            pump_in = asyncio.create_task(self._pump_tcp_to_dc(reader, tunnel))
            pump_out = asyncio.create_task(self._pump_dc_to_tcp(tunnel, writer))
            done, pending = await asyncio.wait(
                (pump_in, pump_out), return_when=asyncio.FIRST_COMPLETED
            )
            for p in pending:
                p.cancel()
            await asyncio.gather(*pending, return_exceptions=True)
            for d in done:
                exc = d.exception()
                if exc and not isinstance(exc, (asyncio.CancelledError, ConnectionError, BrokenPipeError)):
                    self.last_error = str(exc)
        except Exception as exc:
            self.last_error = str(exc)
            log.debug("[RenderNode] Tunnel %s:%d error: %s", self.link_id, self.remote_port, exc)
        finally:
            await tunnel.close("client_done")
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
            if task is not None:
                self._tasks.discard(task)

    @staticmethod
    async def _pump_tcp_to_dc(reader: asyncio.StreamReader, tunnel: RawPortTunnel) -> None:
        while tunnel.is_open:
            chunk = await reader.read(60 * 1024)
            if not chunk:
                return
            await tunnel.send(chunk)

    @staticmethod
    async def _pump_dc_to_tcp(tunnel: RawPortTunnel, writer: asyncio.StreamWriter) -> None:
        while tunnel.is_open:
            try:
                data = await asyncio.wait_for(tunnel._queue.get(), timeout=0.25)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                return
            if writer.is_closing():
                return
            writer.write(data)
            await writer.drain()
        while not tunnel._queue.empty():
            data = tunnel._queue.get_nowait()
            if writer.is_closing():
                break
            writer.write(data)
            await writer.drain()


class _RenderForwarderPool:
    """Lazy pool of per-(link_id, port) local forwarders with automatic idle cleanup."""

    IDLE_REAP_S = 600.0

    def __init__(self):
        self._items: Dict[Tuple[str, int], _PerNodeForwarder] = {}
        self._lock: Optional[asyncio.Lock] = None

    def _get_lock(self) -> asyncio.Lock:
        if self._lock is None:
            self._lock = asyncio.Lock()
        return self._lock

    async def get_url(self, link_id: str, remote_port: int = 8188, token: str = "") -> str:
        async with self._get_lock():
            await self._reap_idle_locked()
            key = (link_id, int(remote_port))
            fwd = self._items.get(key)
            if fwd is None:
                fwd = _PerNodeForwarder(link_id, int(remote_port), signaling_token=token)
                await fwd.start()
                self._items[key] = fwd
            else:
                fwd.last_used = time.monotonic()
                if token:
                    fwd.update_token(token)
            return fwd.bind_url

    async def drop(self, link_id: str) -> None:
        async with self._get_lock():
            to_drop = [k for k in self._items if k[0] == link_id]
            for k in to_drop:
                fwd = self._items.pop(k)
                await fwd.stop()

    async def _reap_idle_locked(self) -> None:
        now = time.monotonic()
        stale = [k for k, f in self._items.items() if (now - f.last_used) > self.IDLE_REAP_S]
        for k in stale:
            fwd = self._items.pop(k)
            try:
                await fwd.stop()
            except Exception:
                pass


_POOL = _RenderForwarderPool()


def _extract_combo_list(obj_info: dict, node_cls: str, input_name: str) -> List[str]:
    try:
        req = (obj_info.get(node_cls) or {}).get("input", {}).get("required", {})
        spec = req.get(input_name)
        if isinstance(spec, list) and spec:
            first = spec[0]
            if isinstance(first, list):
                return [str(x) for x in first if isinstance(x, str)]
            if isinstance(first, dict) and isinstance(first.get("options"), list):
                return [str(x) for x in first["options"] if isinstance(x, str)]
    except Exception:
        pass
    return []


async def _probe_single_port(base_url: str, timeout_s: float = 12.0) -> Optional[Dict[str, Any]]:
    timeout = aiohttp.ClientTimeout(total=timeout_s, connect=8.0)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(f"{base_url}/system_stats", allow_redirects=False) as r:
            if r.status != 200:
                return None
            stats = await r.json(content_type=None)
            if not isinstance(stats, dict) or "devices" not in stats:
                return None

        async def _get_info(cls_name: str) -> dict:
            try:
                async with session.get(f"{base_url}/object_info/{cls_name}", allow_redirects=False) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        return data if isinstance(data, dict) else {}
            except Exception:
                pass
            return {}

        unet_info, clip_info, vae_info, lora_info, strata_info, ckpt_info = await asyncio.gather(
            _get_info("UNETLoader"),
            _get_info("CLIPLoader"),
            _get_info("VAELoader"),
            _get_info("LoraLoader"),
            _get_info("StrataRingOffload"),
            _get_info("CheckpointLoaderSimple"),
        )

    devices = stats.get("devices") or []
    dev0 = devices[0] if devices and isinstance(devices[0], dict) else {}
    gpu_name = str(dev0.get("name") or "").strip()
    # Strip ComfyUI prefix like "cuda:0 NVIDIA GeForce RTX 3060 : cudaMallocAsync"
    if ":" in gpu_name and gpu_name.lower().startswith("cuda:"):
        gpu_name = gpu_name.split(" ", 1)[1] if " " in gpu_name else gpu_name
    if " : " in gpu_name:
        gpu_name = gpu_name.split(" : ", 1)[0].strip()
    vram_gb = round(float(dev0.get("vram_total") or 0) / 1e9, 1)

    unets = _extract_combo_list(unet_info, "UNETLoader", "unet_name")
    clips = _extract_combo_list(clip_info, "CLIPLoader", "clip_name")
    vaes = _extract_combo_list(vae_info, "VAELoader", "vae_name")
    loras = _extract_combo_list(lora_info, "LoraLoader", "lora_name")
    checkpoints = _extract_combo_list(ckpt_info, "CheckpointLoaderSimple", "ckpt_name")
    has_strataring = "StrataRingOffload" in strata_info

    unets_low = " ".join(u.lower() for u in unets)
    has_krea2 = any(k in unets_low for k in ("krea2", "muse", "flux2"))
    has_zimage = any(k in unets_low for k in ("z_image", "z-image", "zimage"))
    has_minimax_h3 = "minimax_h3" in unets_low or "minimax-h3" in unets_low
    has_sdxl = bool(checkpoints)

    return {
        "online": True,
        "state": "online",
        "gpu_name": gpu_name or "Cloud GPU",
        "vram_gb": vram_gb,
        "has_strataring": has_strataring,
        "has_krea2": has_krea2,
        "has_zimage": has_zimage,
        "has_minimax_h3": has_minimax_h3,
        "has_sdxl": has_sdxl,
        "unets": unets,
        "clips": clips,
        "vaes": vaes,
        "loras": loras,
        "checkpoints": checkpoints,
        "error": "",
    }


async def probe_render_node(
    link_id: str,
    token: str = "",
    force: bool = False,
    timeout_s: float = 12.0,
) -> Dict[str, Any]:
    """Probes a remote Direct P2P GPU Render Node (ComfyUI :8188 or :18188).
    Gracefully handles sleeping/stopped Vast.ai instances with short offline caching."""
    clean_id = sanitize_render_node_id(link_id)
    if not clean_id:
        return {"link_id": "", "online": False, "state": "unconfigured", "error": "Invalid LinkID"}

    now = time.monotonic()
    cached = _PROBE_CACHE.get(clean_id)
    if not force and cached:
        ts, data = cached
        ttl = _PROBE_ONLINE_TTL if data.get("online") else _PROBE_OFFLINE_TTL
        if (now - ts) < ttl:
            return dict(data)

    # Try preferred port first (default 8188, fallback 18188 for vastai/comfy portal containers)
    hint = _PORT_HINT.get(clean_id)
    ports = [hint] + [p for p in (8188, 18188) if p != hint] if hint else [8188, 18188]

    last_err = ""
    for port in ports:
        try:
            url = await _POOL.get_url(clean_id, remote_port=port, token=token)
            info = await _probe_single_port(url, timeout_s=timeout_s)
            if info and info.get("online"):
                _PORT_HINT[clean_id] = port
                info["link_id"] = clean_id
                info["port"] = port
                info["comfy_url"] = url
                _PROBE_CACHE[clean_id] = (now, info)
                return dict(info)
            last_err = f"ComfyUI not responding on remote port {port}"
        except Exception as exc:
            last_err = str(exc) or type(exc).__name__
            # If the peer itself is offline/unreachable on signaling, don't waste another timeout on port 18188
            low_e = last_err.lower()
            if any(k in low_e for k in ("offline", "not found", "timeout", "timed out", "404", "401", "403")):
                break

    offline = {
        "link_id": clean_id,
        "online": False,
        "state": "offline",
        "gpu_name": "",
        "vram_gb": 0.0,
        "has_strataring": False,
        "has_krea2": False,
        "has_zimage": False,
        "has_minimax_h3": False,
        "has_sdxl": False,
        "unets": [],
        "clips": [],
        "vaes": [],
        "loras": [],
        "checkpoints": [],
        "port": hint or 8188,
        "comfy_url": "",
        "error": last_err or "Node offline or sleeping",
    }
    _PROBE_CACHE[clean_id] = (now, offline)
    return dict(offline)


def invalidate_render_node_cache(link_id: str = "") -> None:
    if link_id:
        _PROBE_CACHE.pop(link_id.strip(), None)
    else:
        _PROBE_CACHE.clear()


@contextlib.asynccontextmanager
async def render_node_scope(link_id: str, token: str = "", require_online: bool = True):
    """Activates a remote P2P Render Node for all ComfyUI calls within this async context.
    Raises RenderNodeOfflineError cleanly if the remote GPU node is sleeping or unreachable."""
    clean_id = sanitize_render_node_id(link_id)
    if not clean_id:
        yield None
        return

    info = await probe_render_node(clean_id, token=token, force=False)
    if not info.get("online"):
        # Retry once fresh in case node just woke up within the last 5 seconds
        info = await probe_render_node(clean_id, token=token, force=True)
    if not info.get("online"):
        if require_online:
            raise RenderNodeOfflineError(clean_id, info.get("error", ""))
        yield info
        return

    port = int(info.get("port") or 8188)
    comfy_url = await _POOL.get_url(clean_id, remote_port=port, token=token)
    state = {
        "link_id": clean_id,
        "token": token,
        "port": port,
        "comfy_url": comfy_url,
        "info": info,
    }
    tok = _ACTIVE_RENDER_NODE.set(state)
    try:
        yield state
    finally:
        _ACTIVE_RENDER_NODE.reset(tok)


def _pick_best_match(requested: str, available: List[str], hints: List[str]) -> Optional[str]:
    if not available:
        return None
    req_l = (requested or "").lower()
    for a in available:
        if a.lower() == req_l:
            return a
    for hint in hints:
        h_l = hint.lower()
        for a in available:
            if h_l in a.lower():
                return a
    return available[0]


def _rewire_bypass(wf: dict, bypass_node_id: str, slot_map: Dict[int, Any]) -> None:
    """Rewires all downstream references `[bypass_node_id, slot]` to `slot_map[slot]` and deletes the node."""
    for nid, node in list(wf.items()):
        if nid == bypass_node_id or not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for k, v in list(inputs.items()):
            if isinstance(v, list) and len(v) == 2 and str(v[0]) == str(bypass_node_id):
                out_slot = int(v[1])
                if out_slot in slot_map and slot_map[out_slot] is not None:
                    inputs[k] = slot_map[out_slot]
    wf.pop(bypass_node_id, None)


def adapt_workflow_for_remote_comfy(workflow: dict, remote_info: dict) -> dict:
    """Adapts a locally constructed ComfyUI workflow to the models and custom nodes actually
    installed on a remote P2P GPU Render Node (e.g. SFW Vast.ai ComfyUI + StrataRing)."""
    if not isinstance(workflow, dict) or not isinstance(remote_info, dict):
        return workflow

    wf = json.loads(json.dumps(workflow))
    unets = list(remote_info.get("unets") or [])
    clips = list(remote_info.get("clips") or [])
    vaes = list(remote_info.get("vaes") or [])
    loras = list(remote_info.get("loras") or [])
    loras_lower = {l.lower(): l for l in loras}
    has_strataring = bool(remote_info.get("has_strataring"))

    is_minimax_video = False
    unet_node_ids: List[str] = []

    for nid, node in list(wf.items()):
        if not isinstance(node, dict):
            continue
        cls = str(node.get("class_type") or "")
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue

        if cls == "UNETLoader":
            unet_node_ids.append(nid)
            req = str(inputs.get("unet_name") or "")
            req_l = req.lower()
            if "minimax" in req_l:
                is_minimax_video = True
                picked = _pick_best_match(req, unets, ["minimax_h3_fl2va_pruned_bf16", "minimax_h3", "minimax"])
            elif "z_image" in req_l or "z-image" in req_l or "zimage" in req_l:
                picked = _pick_best_match(req, unets, ["z_image_turbo_bf16", "z_image", "zimage"])
            else:
                picked = _pick_best_match(req, unets, ["krea2_turbo_bf16", "krea2", "bf16"])
            if picked and picked != req:
                log.info("[RenderNode] Remapped UNET %s -> %s", req, picked)
                inputs["unet_name"] = picked

        elif cls == "CLIPLoader":
            req = str(inputs.get("clip_name") or "")
            ctype = str(inputs.get("type") or "").lower()
            if "minimax" in ctype or "32b" in req.lower():
                picked = _pick_best_match(req, clips, ["qwen3_vl_32b", "minimax", "qwen3"])
            elif ctype in ("lumina2", "z_image") or "qwen_3_4b" in req.lower():
                picked = _pick_best_match(req, clips, ["qwen_3_4b", "qwen3"])
            else:
                picked = _pick_best_match(req, clips, ["qwen3vl_4b_bf16", "qwen3_vl_4b", "qwen3"])
            if picked and picked != req:
                log.info("[RenderNode] Remapped CLIP %s -> %s", req, picked)
                inputs["clip_name"] = picked

        elif cls == "VAELoader":
            req = str(inputs.get("vae_name") or "")
            req_l = req.lower()
            if "audio" in req_l:
                picked = _pick_best_match(req, vaes, ["minimax_h3_audio_vae", "audio_vae"])
            elif "minimax" in req_l:
                picked = _pick_best_match(req, vaes, ["minimax_h3_vae", "minimax"])
            elif req_l == "ae.safetensors" or "flux" in req_l:
                picked = _pick_best_match(req, vaes, ["ae.safetensors", "qwen_image_vae"])
            else:
                picked = _pick_best_match(req, vaes, ["qwen_image_vae", "ae.safetensors"])
            if picked and picked != req:
                log.info("[RenderNode] Remapped VAE %s -> %s", req, picked)
                inputs["vae_name"] = picked

    # Bypass any missing local-only LoRAs so remote SFW GPU nodes never fail validation
    for nid, node in list(wf.items()):
        if not isinstance(node, dict):
            continue
        cls = str(node.get("class_type") or "")
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        if cls in ("LoraLoader", "LoraLoaderModelOnly"):
            lname = str(inputs.get("lora_name") or "")
            if lname and lname.lower() not in loras_lower:
                log.info("[RenderNode] Bypassing unavailable remote LoRA %s (%s)", lname, nid)
                _rewire_bypass(wf, nid, {0: inputs.get("model"), 1: inputs.get("clip")})
            elif lname and loras_lower.get(lname.lower()) != lname:
                inputs["lora_name"] = loras_lower[lname.lower()]
        elif cls == "Power Lora Loader (rgthree)":
            # Strip missing lora_* entries or bypass whole node if none exist on remote
            kept = 0
            for k, v in list(inputs.items()):
                if k.startswith("lora_") and isinstance(v, dict) and v.get("on"):
                    lname = str(v.get("lora") or "")
                    if lname.lower() not in loras_lower:
                        inputs[k] = {"on": False, "lora": "None", "strength": 1.0}
                    else:
                        v["lora"] = loras_lower[lname.lower()]
                        kept += 1
            if kept == 0:
                _rewire_bypass(wf, nid, {0: inputs.get("model"), 1: inputs.get("clip")})
        elif cls == "ImageCASharpening+":
            _rewire_bypass(wf, nid, {0: inputs.get("image")})

    # Attach StrataRingOffload automatically if remote ComfyUI has it and workflow doesn't yet
    already_has_strata = any(
        isinstance(n, dict) and n.get("class_type") == "StrataRingOffload" for n in wf.values()
    )
    if has_strataring and not already_has_strata and unet_node_ids:
        src_unet_id = unet_node_ids[0]
        strata_nid = "strata_ring_remote"
        vram_mode = "pure_ring_min_vram" if is_minimax_video else "auto_hybrid"
        headroom = 3.0 if is_minimax_video else 3.5
        for nid, node in list(wf.items()):
            if not isinstance(node, dict) or nid == src_unet_id:
                continue
            inputs = node.get("inputs")
            if isinstance(inputs, dict) and inputs.get("model") == [src_unet_id, 0]:
                inputs["model"] = [strata_nid, 0]
        wf[strata_nid] = {
            "class_type": "StrataRingOffload",
            "inputs": {
                "model": [src_unet_id, 0],
                "vram_cache_mode": vram_mode,
                "manual_cache_gb": 0.0,
                "vram_headroom_gb": headroom,
                "free_vram_after_sampling": True,
                "log_stats": True,
            },
        }
        log.info("[RenderNode] Attached StrataRingOffload (%s) for remote GPU node", vram_mode)

    return wf
