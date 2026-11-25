"""
Full-Duplex AI Persona Voice Call Applet (`/ai/voice`) powered by NVIDIA PersonaPlex 7B (4-bit) + WebRTC (aiortc).

Architecture:
- Mounted on the main OnMyChat FastAPI app at `/ai/voice` and auto-discovered in `/api/node/apps`
  so it appears as an applet right in the node root next to Autopilot, Admin, and AI Horde.
- Uses HTTP signaling (`POST /ai/voice/api/offer`) so it works cleanly through the P2P AppProxy
  Service Worker tunnel (no WebSocket proxy needed).
- Media (full-duplex bidirectional Opus audio) + live transcripts/telemetry flow over a direct
  WebRTC `RTCPeerConnection` (via `aiortc`) using the node's STUN/TURN ICE servers.
- Lazily loads PersonaPlex 7B in 4-bit NF4 (~9.6 GB VRAM on RTX 5070 12GB), optionally unloading
  Ollama models when free VRAM is tight, and auto-unloads after idle timeout to return GPU memory.
"""

from __future__ import annotations

import asyncio
import fractions
import json
import logging
import os
import queue
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel

import core_service
import user_context
from voice_call_ui import VOICE_CALL_HTML

logger = logging.getLogger("onmychat.voice_call")

router = APIRouter()

AI_DIR = Path(__file__).resolve().parent
DATA_DIR = AI_DIR / "data"
VOICES_DIR = DATA_DIR / "voices"
VOICE_PREFS_PATH = DATA_DIR / "voice_prefs.json"

DEFAULT_HF_REPO = "brianmatzelle/personaplex-7b-v1-bnb-4bit"
DEFAULT_VOICE_PROMPT = "NATF2.pt"
IDLE_UNLOAD_SECONDS = 600  # Auto-unload model after 10 minutes idle to free VRAM

# Official PersonaPlex 18 voice presets
BUILTIN_VOICES: list[dict[str, str]] = [
    {"id": "NATF0.pt", "name": "Natural Female 0", "group": "Natural Female", "desc": "Warm & conversational"},
    {"id": "NATF1.pt", "name": "Natural Female 1", "group": "Natural Female", "desc": "Clear & friendly"},
    {"id": "NATF2.pt", "name": "Natural Female 2", "group": "Natural Female", "desc": "Soft & expressive (default)"},
    {"id": "NATF3.pt", "name": "Natural Female 3", "group": "Natural Female", "desc": "Bright & lively"},
    {"id": "VARF0.pt", "name": "Varied Female 0", "group": "Varied Female", "desc": "Playful & dynamic"},
    {"id": "VARF1.pt", "name": "Varied Female 1", "group": "Varied Female", "desc": "Calm & grounded"},
    {"id": "VARF2.pt", "name": "Varied Female 2", "group": "Varied Female", "desc": "Youthful & upbeat"},
    {"id": "VARF3.pt", "name": "Varied Female 3", "group": "Varied Female", "desc": "Deep & smooth"},
    {"id": "VARF4.pt", "name": "Varied Female 4", "group": "Varied Female", "desc": "Crisp & articulate"},
    {"id": "NATM0.pt", "name": "Natural Male 0", "group": "Natural Male", "desc": "Warm & relaxed"},
    {"id": "NATM1.pt", "name": "Natural Male 1", "group": "Natural Male", "desc": "Clear & steady"},
    {"id": "NATM2.pt", "name": "Natural Male 2", "group": "Natural Male", "desc": "Deep & calm"},
    {"id": "NATM3.pt", "name": "Natural Male 3", "group": "Natural Male", "desc": "Friendly & upbeat"},
    {"id": "VARM0.pt", "name": "Varied Male 0", "group": "Varied Male", "desc": "Energetic"},
    {"id": "VARM1.pt", "name": "Varied Male 1", "group": "Varied Male", "desc": "Casual"},
    {"id": "VARM2.pt", "name": "Varied Male 2", "group": "Varied Male", "desc": "Rich baritone"},
    {"id": "VARM3.pt", "name": "Varied Male 3", "group": "Varied Male", "desc": "Soft spoken"},
    {"id": "VARM4.pt", "name": "Varied Male 4", "group": "Varied Male", "desc": "Crisp"},
]

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")


# ── Owner Auth & Helpers ─────────────────────────────────────────────────────


def _is_owner_request(request: Request) -> bool:
    """Owner-only gate consistent with /admin, /autopilot, and /horde."""
    try:
        from extensions.autopilot import _check_owner_request
        if callable(_check_owner_request):
            return bool(_check_owner_request(request))
    except Exception:
        pass

    role = (request.headers.get("X-OMD-Caller-Role") or "").strip().lower()
    if role == "owner":
        return True
    if role in ("guest", "shared"):
        return False
    client_host = request.client.host if request.client else ""
    if client_host in ("127.0.0.1", "::1", "localhost"):
        return True
    return False


def _require_owner_or_404(request: Request) -> None:
    if not _is_owner_request(request):
        raise HTTPException(status_code=404, detail="Not Found")


def _make_owner_ctx() -> user_context.UserContext:
    owner_id = str(core_service.SETTINGS.get("NODE_OWNER") or "owner").strip()
    ctx = user_context.UserContext(
        type="omd",
        user_id=owner_id,
        settings={},
        history=[],
        omd_key="",
    )
    ctx.private_mode = True
    ctx.trusted_owner = True
    return ctx


def _get_setting(key: str, default: str = "") -> str:
    val = os.environ.get(key)
    if val not in (None, ""):
        return str(val).strip()
    try:
        v = core_service.SETTINGS.get(key)
        if v not in (None, ""):
            return str(v).strip()
    except Exception:
        pass
    return default


def _get_hf_repo() -> str:
    return _get_setting("VOICE_HF_REPO", DEFAULT_HF_REPO)


def _use_4bit() -> bool:
    raw = _get_setting("VOICE_QUANTIZE_4BIT", "true").lower()
    return raw not in ("0", "false", "no", "off")


def _get_ice_servers() -> list[dict[str, Any]]:
    try:
        import p2p_client
        host = _get_setting("GATEWAY_HOST", "disk.direct") or "disk.direct"
        return p2p_client.default_ice_servers(host)
    except Exception:
        return [
            {"urls": "stun:stun.cloudflare.com:3478"},
            {"urls": "stun:stun.l.google.com:19302"},
        ]


def _query_gpu_info() -> dict[str, Any]:
    info: dict[str, Any] = {"available": False, "name": "", "total_mb": 0, "free_mb": 0, "used_mb": 0}
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=name,memory.total,memory.free,memory.used", "--format=csv,noheader,nounits"],
            stderr=subprocess.DEVNULL,
            timeout=2,
            text=True,
        ).strip()
        if out:
            line = out.splitlines()[0]
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 4:
                info["available"] = True
                info["name"] = parts[0]
                info["total_mb"] = int(float(parts[1]))
                info["free_mb"] = int(float(parts[2]))
                info["used_mb"] = int(float(parts[3]))
                return info
    except Exception:
        pass
    try:
        import torch
        if torch.cuda.is_available():
            free_b, total_b = torch.cuda.mem_get_info()
            info["available"] = True
            info["name"] = torch.cuda.get_device_name(0)
            info["total_mb"] = int(total_b // (1024 * 1024))
            info["free_mb"] = int(free_b // (1024 * 1024))
            info["used_mb"] = max(0, info["total_mb"] - info["free_mb"])
    except Exception:
        pass
    return info


def _check_dependencies() -> dict[str, Any]:
    deps: dict[str, Any] = {
        "aiortc": False,
        "moshi": False,
        "bitsandbytes": False,
        "sentencepiece": False,
        "hf_token": bool(
            os.environ.get("HF_TOKEN")
            or _get_setting("HF_TOKEN", "")
            or (Path.home() / ".cache" / "huggingface" / "token").is_file()
        ),
        "model_cached": False,
    }
    for pkg in ("aiortc", "moshi", "bitsandbytes", "sentencepiece"):
        try:
            __import__(pkg)
            deps[pkg] = True
        except Exception:
            deps[pkg] = False

    # Check if HF repo is cached locally
    try:
        repo_slug = "models--" + _get_hf_repo().replace("/", "--")
        hub_dir = Path.home() / ".cache" / "huggingface" / "hub" / repo_slug
        deps["model_cached"] = hub_dir.is_dir() and any(hub_dir.glob("snapshots/*"))
    except Exception:
        deps["model_cached"] = False
    return deps


def _unload_ollama_models_sync() -> list[str]:
    """Ask local Ollama to unload active models from GPU VRAM before loading PersonaPlex."""
    import urllib.request

    base_url = _get_setting("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")
    unloaded: list[str] = []
    try:
        with urllib.request.urlopen(f"{base_url}/api/ps", timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = data.get("models") or []
        for m in models:
            name = m.get("name") or m.get("model")
            if not name:
                continue
            payload = json.dumps({"model": name, "keep_alive": 0}).encode("utf-8")
            req = urllib.request.Request(
                f"{base_url}/api/generate",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=5):
                    pass
                unloaded.append(name)
            except Exception as e:
                logger.debug(f"[VoiceCall] Failed to unload Ollama model {name}: {e}")
    except Exception:
        pass
    if unloaded:
        logger.info(f"[VoiceCall] Unloaded Ollama models to free VRAM: {unloaded}")
        time.sleep(0.5)
    return unloaded


# ── Persona Preferences & Prompt Builder ─────────────────────────────────────


def _load_voice_prefs() -> dict[str, dict[str, str]]:
    if not VOICE_PREFS_PATH.is_file():
        return {}
    try:
        with open(VOICE_PREFS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_voice_prefs(prefs: dict[str, dict[str, str]]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = VOICE_PREFS_PATH.with_suffix(".json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(prefs, f, ensure_ascii=False, indent=2)
    os.replace(tmp, VOICE_PREFS_PATH)


def _build_persona_voice_prompt(persona: dict[str, Any]) -> str:
    """Convert a Direct persona dict into a crisp PersonaPlex role/system prompt."""
    name = str(persona.get("name") or "Assistant").strip()
    title = str(persona.get("title") or "").strip()
    personality = str(persona.get("personality") or "").strip()
    appearance = str(persona.get("prompt") or "").strip()

    parts = [f"You are {name}" + (f", {title}" if title else "") + "."]
    if personality:
        # PersonaPlex performs best with concise, natural-language role prompts (<= ~900 chars)
        clean_p = re.sub(r"\s+", " ", personality).strip()
        if len(clean_p) > 900:
            clean_p = clean_p[:900].rsplit(" ", 1)[0] + "..."
        parts.append(clean_p)
    elif appearance:
        clean_a = re.sub(r"\s+", " ", appearance).strip()
        if len(clean_a) > 300:
            clean_a = clean_a[:300].rsplit(" ", 1)[0] + "..."
        parts.append(f"Appearance vibe: {clean_a}.")
    parts.append("Speak naturally, warmly, and concisely as if on a live voice phone call.")
    return " ".join(parts)


def _list_all_personas() -> list[dict[str, Any]]:
    ctx = _make_owner_ctx()
    disk_personas = core_service.load_personas_from_disk(ctx) or []
    has_assistant = any(p.get("id") == "june" or p.get("is_default") for p in disk_personas)
    if not has_assistant:
        june_desc = ctx.settings.get("assistant_appearance") or user_context.DEFAULT_ASSISTANT_APPEARANCE
        default_persona = {
            "id": "june",
            "name": ctx.settings.get("assistant_name", "June"),
            "title": ctx.settings.get("assistant_title", "AI Companion"),
            "prompt": june_desc.strip(),
            "personality": "Warm, witty, supportive, and naturally conversational.",
            "is_default": True,
        }
        disk_personas = [default_persona] + disk_personas

    prefs = _load_voice_prefs()
    out: list[dict[str, Any]] = []
    for p in disk_personas:
        pid = str(p.get("id") or "").strip()
        if not pid:
            continue
        pref = prefs.get(pid) or {}
        default_sys = _build_persona_voice_prompt(p)
        out.append({
            "id": pid,
            "name": str(p.get("name") or pid),
            "title": str(p.get("title") or ""),
            "is_default": bool(p.get("is_default", False)),
            "avatar_url": f"/ai/voice/api/personas/{pid}/avatar",
            "voice_prompt": str(pref.get("voice_prompt") or DEFAULT_VOICE_PROMPT),
            "voice_system_prompt": str(pref.get("voice_system_prompt") or default_sys),
            "default_system_prompt": default_sys,
        })
    return out


def _list_all_voices() -> list[dict[str, str]]:
    voices = list(BUILTIN_VOICES)
    if VOICES_DIR.is_dir():
        for f in sorted(VOICES_DIR.iterdir()):
            if f.is_file() and f.suffix.lower() in (".wav", ".pt"):
                voices.append({
                    "id": f"custom:{f.name}",
                    "name": f.stem,
                    "group": "Custom Voices",
                    "desc": f"Local file ({f.name})",
                })
    return voices


# ── PersonaPlex 4-bit Full-Duplex Engine ─────────────────────────────────────


class PersonaPlexEngine:
    """
    Manages the PersonaPlex 7B (4-bit) model lifecycle on CUDA and runs the real-time
    12.5 Hz (80ms / 1920 samples @ 24kHz) full-duplex encode -> step -> decode loop.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state: str = "idle"  # idle | loading | ready | in_call | error
        self.error_message: str = ""
        self.hf_repo: str = _get_hf_repo()
        self.sample_rate: int = 24000
        self.frame_size: int = 1920  # 24000 / 12.5 Hz = 80ms

        self._mimi: Any = None
        self._lm: Any = None
        self._text_tokenizer: Any = None
        self._voice_prompt_dir: Optional[Path] = None
        self._last_used_ts: float = 0.0
        self._idle_task: Optional[asyncio.Task] = None

    def _resolve_voice_prompt_path(self, voice_id: str) -> Optional[Path]:
        if voice_id.startswith("custom:"):
            fname = os.path.basename(voice_id[len("custom:"):])
            cand = VOICES_DIR / fname
            return cand if cand.is_file() else None

        fname = os.path.basename(voice_id or DEFAULT_VOICE_PROMPT)
        if self._voice_prompt_dir:
            cand = self._voice_prompt_dir / fname
            if cand.is_file():
                return cand
        # Search inside HF cache for voices.tgz or extracted voices
        try:
            from huggingface_hub import hf_hub_download
            for repo in (self.hf_repo, "nvidia/personaplex-7b-v1"):
                try:
                    tgz = hf_hub_download(repo, "voices.tgz")
                    extract_dir = Path(tgz).parent / "voices_extracted"
                    if not (extract_dir / fname).is_file():
                        import tarfile
                        extract_dir.mkdir(parents=True, exist_ok=True)
                        with tarfile.open(tgz, "r:gz") as tar:
                            tar.extractall(path=extract_dir)
                    # Handle either flat or nested voices/ folder inside tarball
                    for sub in (extract_dir / fname, extract_dir / "voices" / fname):
                        if sub.is_file():
                            self._voice_prompt_dir = sub.parent
                            return sub
                except Exception:
                    continue
        except Exception as e:
            logger.warning(f"[VoiceCall] Could not resolve voice prompt {voice_id}: {e}")
        return None

    def ensure_loaded_sync(self, status_cb: Optional[Callable[[str], None]] = None) -> None:
        with self._lock:
            if self._mimi is not None and self._lm is not None:
                self._last_used_ts = time.time()
                return

            self.state = "loading"
            self.error_message = ""
            self.hf_repo = _get_hf_repo()

            if status_cb:
                status_cb("Checking GPU VRAM...")

            gpu = _query_gpu_info()
            if gpu.get("available") and gpu.get("free_mb", 0) < 10200:
                if status_cb:
                    status_cb("Freeing Ollama VRAM for PersonaPlex...")
                _unload_ollama_models_sync()

            try:
                import torch
                from huggingface_hub import hf_hub_download
                from moshi.models import loaders
            except ImportError as e:
                self.state = "error"
                self.error_message = (
                    f"PersonaPlex dependencies missing ({e}). "
                    "Run `ai/setup_personaplex.sh` to install moshi (4-bit) & bitsandbytes."
                )
                raise RuntimeError(self.error_message) from e

            # Honor HF_TOKEN from config.ini if not in env
            cfg_token = _get_setting("HF_TOKEN", "")
            if cfg_token and not os.environ.get("HF_TOKEN"):
                os.environ["HF_TOKEN"] = cfg_token

            device = "cuda" if torch.cuda.is_available() else "cpu"
            quantize_4bit = _use_4bit() and device == "cuda"

            try:
                if status_cb:
                    status_cb(f"Downloading / locating {self.hf_repo}...")

                base_repo = "nvidia/personaplex-7b-v1"
                mimi_name = getattr(loaders, "MIMI_NAME", "tokenizer-e351c8d8-checkpoint125.safetensors")
                tok_name = getattr(loaders, "TEXT_TOKENIZER_NAME", "tokenizer_spm_32k_3.model")

                # Mimi codec and SentencePiece tokenizer live in nvidia/personaplex-7b-v1
                # (the 4-bit repo hosts model_bnb_4bit.pt only).
                last_err = None
                mimi_weight = None
                for repo in (base_repo, self.hf_repo):
                    try:
                        mimi_weight = hf_hub_download(repo, mimi_name)
                        break
                    except Exception as e:
                        last_err = e
                        continue
                if not mimi_weight:
                    raise RuntimeError(f"Could not download {mimi_name} from {base_repo} or {self.hf_repo}: {last_err}")

                tok_weight = None
                for repo in (base_repo, self.hf_repo):
                    try:
                        tok_weight = hf_hub_download(repo, tok_name)
                        break
                    except Exception as e:
                        last_err = e
                        continue
                if not tok_weight:
                    raise RuntimeError(f"Could not download {tok_name} from {base_repo} or {self.hf_repo}: {last_err}")

                # Resolve LM weight filename (4-bit repo uses model_bnb_4bit.pt)
                lm_weight = None
                lm_candidates = (
                    [(self.hf_repo, "model_bnb_4bit.pt"), (self.hf_repo, getattr(loaders, "MOSHI_NAME", "model.safetensors")), (base_repo, "model.safetensors")]
                    if quantize_4bit
                    else [(self.hf_repo, getattr(loaders, "MOSHI_NAME", "model.safetensors")), (base_repo, "model.safetensors")]
                )
                for repo, cand_name in lm_candidates:
                    if not cand_name:
                        continue
                    try:
                        lm_weight = hf_hub_download(repo, cand_name)
                        break
                    except Exception as e:
                        last_err = e
                        continue
                if not lm_weight:
                    raise RuntimeError(f"Could not find PersonaPlex LM weights in {self.hf_repo}: {last_err}")

                if status_cb:
                    status_cb("Loading Mimi neural audio codec...")
                mimi = loaders.get_mimi(mimi_weight, device=device)
                mimi.set_num_codebooks(8)

                if status_cb:
                    status_cb("Loading PersonaPlex 7B (4-bit NF4)..." if quantize_4bit else "Loading PersonaPlex 7B...")
                import inspect
                sig = inspect.signature(loaders.get_moshi_lm)
                kwargs: dict[str, Any] = {"device": device}
                if quantize_4bit:
                    if "quantize_4bit" in sig.parameters:
                        kwargs["quantize_4bit"] = True
                    elif "load_in_4bit" in sig.parameters:
                        kwargs["load_in_4bit"] = True
                if "dtype" in sig.parameters and device == "cuda":
                    kwargs["dtype"] = torch.bfloat16
                lm = loaders.get_moshi_lm(lm_weight, **kwargs)
                lm.eval()

                import sentencepiece
                text_tokenizer = sentencepiece.SentencePieceProcessor(tok_weight)

                self._mimi = mimi
                self._lm = lm
                self._text_tokenizer = text_tokenizer
                self.sample_rate = int(getattr(mimi, "sample_rate", 24000))
                frame_rate = float(getattr(mimi, "frame_rate", 12.5))
                self.frame_size = int(round(self.sample_rate / frame_rate))
                self.state = "ready"
                self._last_used_ts = time.time()
                logger.info(
                    f"[VoiceCall] PersonaPlex loaded on {device} (4bit={quantize_4bit}, "
                    f"sr={self.sample_rate}, frame={self.frame_size})"
                )
            except Exception as e:
                self.state = "error"
                self.error_message = str(e)
                logger.error(f"[VoiceCall] Failed to load PersonaPlex: {e}", exc_info=True)
                raise

    def unload_sync(self) -> None:
        with self._lock:
            self._mimi = None
            self._lm = None
            self._text_tokenizer = None
            try:
                import gc
                import torch
                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass
            if self.state != "in_call":
                self.state = "idle"
            logger.info("[VoiceCall] PersonaPlex unloaded and CUDA cache cleared.")

    def create_session_runner(
        self,
        *,
        system_prompt: str,
        voice_prompt_id: str,
        in_queue: "queue.Queue[Optional[np.ndarray]]",
        out_queue: "queue.Queue[np.ndarray]",
        on_event: Callable[[dict[str, Any]], None],
        stop_event: threading.Event,
    ) -> threading.Thread:
        """Spawn a dedicated GPU inference thread for one full-duplex call."""

        def _worker() -> None:
            try:
                self.ensure_loaded_sync(status_cb=lambda msg: on_event({"type": "status", "state": "loading", "message": msg}))
            except Exception as e:
                on_event({"type": "error", "message": str(e)})
                return

            import torch
            from moshi.models import LMGen

            device = next(self._lm.parameters()).device
            mimi = self._mimi
            lm = self._lm
            tok = self._text_tokenizer

            on_event({"type": "status", "state": "prefill", "message": "Preparing persona voice & prompt..."})

            try:
                lm_gen = LMGen(
                    lm,
                    audio_silence_frame_cnt=int(0.5 * mimi.frame_rate),
                    sample_rate=self.sample_rate,
                    device=device,
                    frame_rate=mimi.frame_rate,
                    temp=0.8,
                    temp_text=0.7,
                    top_k=250,
                    top_k_text=25,
                )

                # Configure PersonaPlex voice prompt (.pt embeddings or .wav clip)
                voice_path = self._resolve_voice_prompt_path(voice_prompt_id)
                if voice_path is not None:
                    if voice_path.suffix == ".pt" and hasattr(lm_gen, "load_voice_prompt_embeddings"):
                        lm_gen.load_voice_prompt_embeddings(str(voice_path))
                    elif hasattr(lm_gen, "load_voice_prompt"):
                        lm_gen.load_voice_prompt(str(voice_path))

                # Configure PersonaPlex text role prompt (do NOT import moshi.server,
                # as it parses sys.argv at import time and triggers SystemExit under uvicorn!)
                if system_prompt and hasattr(lm_gen, "text_prompt_tokens"):
                    cleaned = system_prompt.strip()
                    if not (cleaned.startswith("<system>") and cleaned.endswith("<system>")):
                        cleaned = f"<system> {cleaned} <system>"
                    lm_gen.text_prompt_tokens = tok.encode(cleaned)

                self.state = "in_call"
                with torch.no_grad():
                    with mimi.streaming(1), lm_gen.streaming(1):
                        if hasattr(lm_gen, "step_system_prompts"):
                            lm_gen.step_system_prompts(mimi)
                            mimi.reset_streaming()

                        on_event({"type": "status", "state": "live", "message": "Connected"})

                        while not stop_event.is_set():
                            try:
                                chunk = in_queue.get(timeout=0.1)
                            except queue.Empty:
                                continue
                            if chunk is None:
                                break

                            t0 = time.perf_counter()
                            wav = torch.from_numpy(chunk).to(device=device, dtype=torch.float32).view(1, 1, -1)
                            codes = mimi.encode(wav)
                            for c_idx in range(codes.shape[-1]):
                                tokens = lm_gen.step(codes[:, :, c_idx : c_idx + 1])
                                if tokens is None:
                                    continue
                                text_id = int(tokens[0, 0, 0].item())
                                if text_id not in (0, 3):
                                    piece = tok.id_to_piece(text_id).replace("▁", " ")
                                    if piece:
                                        on_event({"type": "transcript", "role": "assistant", "text": piece})

                                out_wav = mimi.decode(tokens[:, 1:9])
                                pcm_24k = out_wav[0, 0].detach().cpu().float().numpy()
                                rms = float(np.sqrt(np.mean(pcm_24k * pcm_24k))) if pcm_24k.size else 0.0
                                if out_queue.qsize() > 12:
                                    try:
                                        out_queue.get_nowait()
                                    except queue.Empty:
                                        pass
                                out_queue.put_nowait(pcm_24k)
                                step_ms = int((time.perf_counter() - t0) * 1000)
                                on_event({"type": "level", "ai": round(min(1.0, rms * 5.0), 3), "step_ms": step_ms})
            except Exception as e:
                logger.error(f"[VoiceCall] Streaming loop error: {e}", exc_info=True)
                on_event({"type": "error", "message": f"Voice inference error: {e}"})
            finally:
                self._last_used_ts = time.time()
                if self._lm is not None:
                    self.state = "ready"
                else:
                    self.state = "idle"
                on_event({"type": "status", "state": "ended", "message": "Call ended"})

        t = threading.Thread(target=_worker, name="personaplex-call", daemon=True)
        t.start()
        return t


# ── WebRTC Full-Duplex Call Session ──────────────────────────────────────────


def _make_outbound_track_class():
    """Lazily define MediaStreamTrack subclass so aiortc is imported only when needed."""
    from aiortc import MediaStreamTrack
    import av

    class OutboundVoiceTrack(MediaStreamTrack):
        kind = "audio"

        def __init__(self, out_queue: "queue.Queue[np.ndarray]", stop_event: threading.Event):
            super().__init__()
            self._out_queue = out_queue
            self._stop_event = stop_event
            self._buf = np.zeros(0, dtype=np.float32)
            self._pts = 0
            self._start_time: Optional[float] = None
            self._out_rate = 48000
            self._samples_per_frame = 960  # 20ms @ 48kHz

        async def recv(self):
            if self._stop_event.is_set():
                raise asyncio.CancelledError

            if self._start_time is None:
                self._start_time = time.monotonic()
            else:
                target = self._start_time + (self._pts / self._out_rate)
                delay = target - time.monotonic()
                if delay > 0.001:
                    await asyncio.sleep(delay)

            # Drain available 24kHz chunks from PersonaPlex and upsample 2x -> 48kHz
            while self._buf.size < self._samples_per_frame:
                try:
                    chunk_24k = self._out_queue.get_nowait()
                except queue.Empty:
                    break
                if chunk_24k.size > 0:
                    x_old = np.arange(chunk_24k.size, dtype=np.float32)
                    x_new = np.linspace(0, chunk_24k.size - 1, chunk_24k.size * 2, dtype=np.float32)
                    up = np.interp(x_new, x_old, chunk_24k).astype(np.float32)
                    self._buf = np.concatenate([self._buf, up])

            if self._buf.size >= self._samples_per_frame:
                samples = self._buf[: self._samples_per_frame]
                self._buf = self._buf[self._samples_per_frame :]
            else:
                samples = np.zeros(self._samples_per_frame, dtype=np.float32)

            pcm16 = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16).reshape(1, -1)
            frame = av.AudioFrame.from_ndarray(pcm16, format="s16", layout="mono")
            frame.sample_rate = self._out_rate
            frame.pts = self._pts
            frame.time_base = fractions.Fraction(1, self._out_rate)
            self._pts += self._samples_per_frame
            return frame

    return OutboundVoiceTrack


class VoiceCallSession:
    def __init__(
        self,
        *,
        call_id: str,
        persona: dict[str, Any],
        voice_prompt: str,
        system_prompt: str,
        demo_echo: bool = False,
    ) -> None:
        self.call_id = call_id
        self.persona = persona
        self.voice_prompt = voice_prompt
        self.system_prompt = system_prompt
        self.demo_echo = demo_echo
        self.started_at = time.time()

        self.pc: Any = None
        self.dc: Any = None
        self.in_queue: "queue.Queue[Optional[np.ndarray]]" = queue.Queue(maxsize=32)
        self.out_queue: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=32)
        self.stop_event = threading.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._inbound_task: Optional[asyncio.Task] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._closed = False

    def emit_event(self, payload: dict[str, Any]) -> None:
        if self._closed or self.dc is None or self._loop is None:
            return
        if getattr(self.dc, "readyState", "") != "open":
            return
        msg = json.dumps(payload, ensure_ascii=False)
        try:
            self._loop.call_soon_threadsafe(self._send_dc_safe, msg)
        except Exception:
            pass

    def _send_dc_safe(self, msg: str) -> None:
        try:
            if self.dc is not None and getattr(self.dc, "readyState", "") == "open":
                self.dc.send(msg)
        except Exception:
            pass

    async def start(self, sdp: str, sdp_type: str, engine: PersonaPlexEngine) -> dict[str, Any]:
        from aiortc import RTCConfiguration, RTCIceServer, RTCPeerConnection, RTCSessionDescription
        import av

        self._loop = asyncio.get_running_loop()

        ice_servers = [
            RTCIceServer(
                urls=s["urls"],
                username=s.get("username"),
                credential=s.get("credential"),
            )
            for s in _get_ice_servers()
        ]
        self.pc = RTCPeerConnection(configuration=RTCConfiguration(iceServers=ice_servers))

        OutboundTrack = _make_outbound_track_class()
        self.pc.addTrack(OutboundTrack(self.out_queue, self.stop_event))

        @self.pc.on("datachannel")
        def on_datachannel(channel):
            if channel.label == "events":
                self.dc = channel
                self.emit_event({
                    "type": "status",
                    "state": "connecting",
                    "message": "Audio channel open",
                    "call_id": self.call_id,
                })

        @self.pc.on("connectionstatechange")
        async def on_conn_state():
            st = getattr(self.pc, "connectionState", "")
            logger.info(f"[VoiceCall] WebRTC state ({self.call_id}): {st}")
            if st in ("failed", "closed", "disconnected"):
                await self.close()

        @self.pc.on("track")
        def on_track(track):
            if track.kind != "audio":
                return

            async def _consume_mic():
                resampler = av.AudioResampler(format="flt", layout="mono", rate=engine.sample_rate)
                buf = np.zeros(0, dtype=np.float32)
                frame_sz = engine.frame_size
                last_level_ts = 0.0
                try:
                    while not self.stop_event.is_set():
                        frame = await track.recv()
                        resampled_frames = resampler.resample(frame)
                        for rf in resampled_frames:
                            arr = rf.to_ndarray().reshape(-1).astype(np.float32)
                            if arr.size == 0:
                                continue
                            buf = np.concatenate([buf, arr])
                            while buf.size >= frame_sz:
                                chunk = buf[:frame_sz]
                                buf = buf[frame_sz:]

                                now = time.monotonic()
                                if now - last_level_ts >= 0.08:
                                    last_level_ts = now
                                    rms = float(np.sqrt(np.mean(chunk * chunk)))
                                    self.emit_event({"type": "level", "user": round(min(1.0, rms * 5.0), 3)})

                                if self.demo_echo:
                                    if self.out_queue.qsize() > 8:
                                        try:
                                            self.out_queue.get_nowait()
                                        except queue.Empty:
                                            pass
                                    self.out_queue.put_nowait(chunk)
                                else:
                                    if self.in_queue.full():
                                        try:
                                            self.in_queue.get_nowait()
                                        except queue.Empty:
                                            pass
                                    self.in_queue.put_nowait(chunk)
                except asyncio.CancelledError:
                    pass
                except Exception as e:
                    logger.debug(f"[VoiceCall] Inbound mic consumer ended: {e}")

            self._inbound_task = asyncio.create_task(_consume_mic())

        await self.pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type=sdp_type))
        answer = await self.pc.createAnswer()
        await self.pc.setLocalDescription(answer)

        # Wait briefly for ICE gathering so non-trickle SDP includes candidates
        t_wait = time.monotonic()
        while self.pc.iceGatheringState != "complete" and (time.monotonic() - t_wait) < 2.5:
            await asyncio.sleep(0.05)

        if self.demo_echo:
            self.emit_event({"type": "status", "state": "live", "message": "Echo test active (no GPU model)"})
        else:
            self._worker_thread = engine.create_session_runner(
                system_prompt=self.system_prompt,
                voice_prompt_id=self.voice_prompt,
                in_queue=self.in_queue,
                out_queue=self.out_queue,
                on_event=self.emit_event,
                stop_event=self.stop_event,
            )

        return {
            "call_id": self.call_id,
            "sdp": self.pc.localDescription.sdp,
            "type": self.pc.localDescription.type,
            "persona_id": self.persona.get("id"),
            "persona_name": self.persona.get("name"),
            "voice_prompt": self.voice_prompt,
        }

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.stop_event.set()
        try:
            self.in_queue.put_nowait(None)
        except Exception:
            pass
        if self._inbound_task:
            self._inbound_task.cancel()
            self._inbound_task = None
        if self.pc is not None:
            try:
                await self.pc.close()
            except Exception:
                pass
            self.pc = None
        self.dc = None


# ── Singleton Manager ────────────────────────────────────────────────────────


class VoiceCallManager:
    def __init__(self) -> None:
        self.engine = PersonaPlexEngine()
        self.active_session: Optional[VoiceCallSession] = None
        self._call_lock = asyncio.Lock()

    async def start_call(
        self,
        *,
        sdp: str,
        sdp_type: str,
        persona_id: str,
        voice_prompt: str,
        custom_prompt: str,
        demo_echo: bool = False,
    ) -> dict[str, Any]:
        async with self._call_lock:
            if self.active_session is not None:
                await self.active_session.close()
                self.active_session = None

            personas = _list_all_personas()
            persona = next((p for p in personas if p["id"] == persona_id), None)
            if persona is None:
                persona = personas[0] if personas else {"id": "june", "name": "June", "voice_system_prompt": "You are June."}

            eff_voice = (voice_prompt or persona.get("voice_prompt") or DEFAULT_VOICE_PROMPT).strip()
            eff_prompt = (custom_prompt or persona.get("voice_system_prompt") or "").strip()

            session = VoiceCallSession(
                call_id=uuid.uuid4().hex[:12],
                persona=persona,
                voice_prompt=eff_voice,
                system_prompt=eff_prompt,
                demo_echo=demo_echo,
            )
            self.active_session = session
            try:
                return await session.start(sdp, sdp_type, self.engine)
            except Exception:
                await session.close()
                if self.active_session is session:
                    self.active_session = None
                raise

    async def hangup(self, call_id: str = "") -> bool:
        async with self._call_lock:
            if self.active_session is None:
                return False
            if call_id and self.active_session.call_id != call_id:
                return False
            await self.active_session.close()
            self.active_session = None
            return True

    def get_status(self) -> dict[str, Any]:
        sess = self.active_session
        active_info = None
        if sess is not None and not sess._closed:
            active_info = {
                "call_id": sess.call_id,
                "persona_id": sess.persona.get("id"),
                "persona_name": sess.persona.get("name"),
                "voice_prompt": sess.voice_prompt,
                "started_at": sess.started_at,
                "demo_echo": sess.demo_echo,
            }
        return {
            "state": self.engine.state,
            "error": self.engine.error_message,
            "hf_repo": _get_hf_repo(),
            "quantize_4bit": _use_4bit(),
            "gpu": _query_gpu_info(),
            "deps": _check_dependencies(),
            "active_call": active_info,
        }


_manager = VoiceCallManager()


# ── API Models & Routes ──────────────────────────────────────────────────────


class OfferInput(BaseModel):
    sdp: str
    type: str = "offer"
    persona_id: str = "june"
    voice_prompt: str = ""
    system_prompt: str = ""
    demo_echo: bool = False


class HangupInput(BaseModel):
    call_id: str = ""


class PersonaPrefsInput(BaseModel):
    voice_prompt: str = ""
    voice_system_prompt: str = ""


@router.get("/ai/voice", response_class=HTMLResponse)
async def voice_call_page(request: Request):
    _require_owner_or_404(request)
    return HTMLResponse(content=VOICE_CALL_HTML)


@router.get("/ai/voice/api/status")
async def voice_status_endpoint(request: Request):
    _require_owner_or_404(request)
    return _manager.get_status()


@router.get("/ai/voice/api/ice")
async def voice_ice_endpoint(request: Request):
    _require_owner_or_404(request)
    return {"iceServers": _get_ice_servers()}


@router.get("/ai/voice/api/personas")
async def voice_personas_endpoint(request: Request):
    _require_owner_or_404(request)
    return {"personas": _list_all_personas()}


@router.get("/ai/voice/api/personas/{persona_id}/avatar")
async def voice_persona_avatar_endpoint(request: Request, persona_id: str):
    _require_owner_or_404(request)
    if not _SAFE_ID_RE.fullmatch(persona_id) or ".." in persona_id:
        raise HTTPException(status_code=400, detail="Invalid persona_id")
    ctx = _make_owner_ctx()
    for p_dir in core_service.get_personas_dirs(ctx):
        cand = os.path.join(p_dir, f"{persona_id}.png")
        if os.path.isfile(cand):
            return FileResponse(cand, media_type="image/png")
    if persona_id in ("june", "default"):
        default_path = os.path.join(core_service.APP_ROOT_DIR, core_service.AVATAR_DIR, "default.png")
        if os.path.isfile(default_path):
            return FileResponse(default_path, media_type="image/png")
    raise HTTPException(status_code=404, detail="Avatar not found")


@router.post("/ai/voice/api/personas/{persona_id}/prefs")
async def voice_persona_prefs_endpoint(request: Request, persona_id: str, data: PersonaPrefsInput):
    _require_owner_or_404(request)
    if not _SAFE_ID_RE.fullmatch(persona_id) or ".." in persona_id:
        raise HTTPException(status_code=400, detail="Invalid persona_id")
    prefs = _load_voice_prefs()
    entry = dict(prefs.get(persona_id) or {})
    if data.voice_prompt:
        entry["voice_prompt"] = data.voice_prompt.strip()
    if data.voice_system_prompt is not None:
        entry["voice_system_prompt"] = data.voice_system_prompt.strip()
    prefs[persona_id] = entry
    _save_voice_prefs(prefs)
    return {"status": "ok", "prefs": entry}


@router.get("/ai/voice/api/voices")
async def voice_list_endpoint(request: Request):
    _require_owner_or_404(request)
    return {"voices": _list_all_voices()}


@router.post("/ai/voice/api/preload")
async def voice_preload_endpoint(request: Request):
    _require_owner_or_404(request)
    try:
        await asyncio.to_thread(_manager.engine.ensure_loaded_sync)
        return {"status": "ok", "state": _manager.engine.state, "gpu": _query_gpu_info()}
    except Exception as e:
        return JSONResponse(status_code=500, content={"status": "error", "detail": str(e)})


@router.post("/ai/voice/api/unload")
async def voice_unload_endpoint(request: Request):
    _require_owner_or_404(request)
    await _manager.hangup()
    await asyncio.to_thread(_manager.engine.unload_sync)
    return {"status": "ok", "state": _manager.engine.state, "gpu": _query_gpu_info()}


@router.post("/ai/voice/api/offer")
async def voice_offer_endpoint(request: Request, data: OfferInput):
    _require_owner_or_404(request)
    try:
        return await _manager.start_call(
            sdp=data.sdp,
            sdp_type=data.type,
            persona_id=data.persona_id,
            voice_prompt=data.voice_prompt,
            custom_prompt=data.system_prompt,
            demo_echo=data.demo_echo,
        )
    except Exception as e:
        logger.error(f"[VoiceCall] /ai/voice/api/offer failed: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/ai/voice/api/hangup")
async def voice_hangup_endpoint(request: Request, data: HangupInput | None = None):
    _require_owner_or_404(request)
    cid = data.call_id if data else ""
    closed = await _manager.hangup(cid)
    return {"status": "ok", "closed": closed}


def mount_voice_call(app) -> None:
    app.include_router(router)
    logger.info("[VoiceCall] Mounted full-duplex PersonaPlex voice applet at /ai/voice")
