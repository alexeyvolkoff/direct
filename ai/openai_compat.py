"""
Direct OpenAI-Compatible & Strata LLM Adapter (`ai/openai_compat.py`).

Enables Direct AI Nodes to run on **Strata** (https://github.com/Niko1221/Strata)
or any OpenAI-compatible local/remote inference server (vLLM, llama-server, LM Studio,
SGLang) as either a full drop-in replacement for Ollama or alongside Ollama.

Translates Direct's internal Ollama-shaped chat payloads (`messages`, `images`,
`options`, `think`, `tools`) to `/v1/chat/completions` and streams back normalized
chunks (`content`, `thinking`, `tool_calls`, `done`) so chat, RAG, MCP tools,
vision, and WebRTC voice calls work transparently with zero VRAM overhead.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any, AsyncIterator, Iterator

import aiohttp

logger = logging.getLogger("direct.openai_compat")

_MODELS_CACHE: dict[str, tuple[float, list[str]]] = {}
_MODELS_CACHE_TTL = 15.0
_UNLOAD_CAP_CACHE: dict[str, tuple[float, bool]] = {}
_REGISTRY_CACHE: dict[str, tuple[float, list[str]]] = {}
_SWITCH_LOCK: asyncio.Lock | None = None

_UNCENSORED_KEYWORDS = ("heretic", "uncensored", "abliterated", "meromero", "josie", "dolph", "dark", "nsfw")


def _get_switch_lock() -> asyncio.Lock:
    global _SWITCH_LOCK
    if _SWITCH_LOCK is None:
        _SWITCH_LOCK = asyncio.Lock()
    return _SWITCH_LOCK


def _is_uncensored_name(name: str) -> bool:
    low = str(name or "").strip().lower()
    return any(k in low for k in _UNCENSORED_KEYWORDS)


def _wants_fun_model(requested: str, settings: dict[str, Any] | None = None) -> bool:
    req = str(requested or "").strip()
    req_low = req.lower()
    if not req_low:
        return False
    if _is_uncensored_name(req_low) or "fun" in req_low:
        return True
    s = settings or {}
    fun_m = str(s.get("FUN_MODEL") or "").strip().lower()
    work_m = str(s.get("WORK_MODEL") or s.get("DEFAULT_MODEL") or "").strip().lower()
    if fun_m and fun_m != work_m and req_low == fun_m:
        return True
    return False

_GEMMA_CTRL_PREFIX_RE = re.compile(r"^\s*<\|(?:no)?think\|>\s*", re.IGNORECASE)


def _normalize_base_url(url: str) -> str:
    u = str(url or "").strip().rstrip("/")
    if u.endswith("/v1/chat/completions"):
        u = u[: -len("/v1/chat/completions")]
    elif u.endswith("/v1"):
        u = u[: -len("/v1")]
    return u.rstrip("/")


def get_backend_config(settings: dict[str, Any] | None = None) -> dict[str, str]:
    s = settings or {}
    backend = str(
        s.get("LLM_BACKEND")
        or os.environ.get("LLM_BACKEND")
        or "ollama"
    ).strip().lower()
    if backend not in ("auto", "ollama", "strata", "openai"):
        backend = "ollama"

    strata_url = _normalize_base_url(
        s.get("STRATA_URL")
        or os.environ.get("STRATA_URL")
        or s.get("OPENAI_BASE_URL")
        or os.environ.get("OPENAI_BASE_URL")
        or "http://127.0.0.1:8080"
    )
    api_key = str(
        s.get("STRATA_API_KEY")
        or os.environ.get("STRATA_API_KEY")
        or s.get("OPENAI_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    ).strip()
    ollama_url = str(
        s.get("OLLAMA_URL")
        or os.environ.get("OLLAMA_URL")
        or "http://127.0.0.1:11434"
    ).strip().rstrip("/")

    return {
        "backend": backend,
        "base_url": strata_url,
        "api_key": api_key,
        "ollama_url": ollama_url,
    }


def parse_model_backend_prefix(model: str) -> tuple[str | None, str]:
    """Splits optional explicit backend prefix from model name.
    Examples:
      'strata:qwen4-35b' -> ('strata', 'qwen4-35b')
      'strata'           -> ('strata', 'strata')
      'openai:gpt-4o'    -> ('openai', 'gpt-4o')
      'ollama:gemma4'    -> ('ollama', 'gemma4')
      'gemma4:latest'    -> (None, 'gemma4:latest')
    """
    m = str(model or "").strip()
    low = m.lower()
    if low == "strata":
        return "strata", "strata"
    for pfx in ("strata:", "openai:", "ollama:"):
        if low.startswith(pfx):
            return pfx[:-1], m[len(pfx):].strip()
    return None, m


def _auth_headers(api_key: str = "", extra: dict[str, str] | None = None) -> dict[str, str]:
    hdrs: dict[str, str] = {"Content-Type": "application/json"}
    if extra:
        hdrs.update(extra)
    if api_key and "Authorization" not in hdrs and "authorization" not in hdrs:
        hdrs["Authorization"] = f"Bearer {api_key}"
    elif "Authorization" not in hdrs and "authorization" not in hdrs:
        # Strata accepts any placeholder Bearer token when --no-api-key is active
        hdrs["Authorization"] = "Bearer no-key-required"
    return hdrs


async def list_openai_models_async(
    base_url: str,
    api_key: str = "",
    force_refresh: bool = False,
    timeout_s: float = 2.5,
) -> list[str]:
    base = _normalize_base_url(base_url)
    if not base:
        return []
    now = time.time()
    cached = _MODELS_CACHE.get(base)
    if not force_refresh and cached and (now - cached[0]) < _MODELS_CACHE_TTL:
        return list(cached[1])
    models: list[str] = []
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s)) as session:
            async with session.get(f"{base}/v1/models", headers=_auth_headers(api_key)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
                    for item in items or []:
                        if isinstance(item, dict):
                            mid = str(item.get("id") or item.get("name") or "").strip()
                            if mid:
                                models.append(mid)
    except Exception:
        models = []
    _MODELS_CACHE[base] = (now, models)
    return list(models)


def list_openai_models_sync(
    base_url: str,
    api_key: str = "",
    force_refresh: bool = False,
    timeout_s: float = 2.0,
) -> list[str]:
    base = _normalize_base_url(base_url)
    if not base:
        return []
    now = time.time()
    cached = _MODELS_CACHE.get(base)
    if not force_refresh and cached and (now - cached[0]) < _MODELS_CACHE_TTL:
        return list(cached[1])
    models: list[str] = []
    try:
        req = urllib.request.Request(
            f"{base}/v1/models",
            headers=_auth_headers(api_key),
            method="GET",
        )
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
                for item in items or []:
                    if isinstance(item, dict):
                        mid = str(item.get("id") or item.get("name") or "").strip()
                        if mid:
                            models.append(mid)
    except Exception:
        models = []
    _MODELS_CACHE[base] = (now, models)
    return list(models)


async def supports_strata_unload_async(
    base_url: str,
    api_key: str = "",
    force_refresh: bool = False,
    timeout_s: float = 1.5,
) -> bool:
    """Returns True when the Strata/PolyStrata server supports dynamic VRAM unloading (`POST /unload?wait=1`),
    detected via `GET /health` returning `{"service": "strata", "loaded": <bool>}`."""
    base = _normalize_base_url(base_url)
    if not base:
        return False
    now = time.time()
    cached = _UNLOAD_CAP_CACHE.get(base)
    if not force_refresh and cached and (now - cached[0]) < _MODELS_CACHE_TTL:
        return cached[1]
    capable = False
    responded = False
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s, connect=1.0)) as session:
            async with session.get(f"{base}/health", headers=_auth_headers(api_key)) as resp:
                if resp.status == 200:
                    responded = True
                    data = await resp.json()
                    if isinstance(data, dict) and data.get("service") == "strata" and isinstance(data.get("loaded"), bool):
                        capable = True
    except Exception:
        capable = False
    if responded:
        _UNLOAD_CAP_CACHE[base] = (now, capable)
    elif cached:
        # Preserve last known capability during brief engine restarts
        return cached[1]
    return capable


async def list_strata_registry_models_async(
    base_url: str,
    api_key: str = "",
    force_refresh: bool = False,
    timeout_s: float = 2.0,
) -> list[str]:
    """Lists ALL installed models on a PolyStrata server via `GET /api/models` (not just the currently loaded one)."""
    base = _normalize_base_url(base_url)
    if not base:
        return []
    now = time.time()
    cached = _REGISTRY_CACHE.get(base)
    if not force_refresh and cached and (now - cached[0]) < _MODELS_CACHE_TTL:
        return list(cached[1])
    models: list[str] = []
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s, connect=1.0)) as session:
            async with session.get(f"{base}/api/models", headers=_auth_headers(api_key)) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    for item in (data.get("models") or []):
                        if isinstance(item, dict) and not item.get("problem"):
                            mid = str(item.get("id") or "").strip()
                            if mid:
                                models.append(mid)
    except Exception:
        models = []
    if models:
        _REGISTRY_CACHE[base] = (now, models)
    return list(models)


async def ensure_strata_model_loaded_async(
    base_url: str,
    target_model: str,
    api_key: str = "",
    timeout_s: float = 90.0,
    before_switch=None,
) -> bool:
    """Hot-swaps PolyStrata to `target_model` via `POST /api/models/load` when another model is currently active.
    Fast <1ms no-op when `target_model` is already the current model or server is a plain OpenAI endpoint.
    Calls optional `before_switch()` (e.g. `unload_comfy_models`) right before switching so PolyStrata
    always gets full GPU VRAM for its expert cache (2500+ experts instead of falling back to CPU)."""
    base = _normalize_base_url(base_url)
    target = str(target_model or "").strip()
    if not base:
        return False
    is_alias_target = (not target) or (target.lower() in ("strata", "auto", "default"))
    hdrs = _auth_headers(api_key)

    def _is_model_loaded(cur_obj: dict) -> bool:
        if not isinstance(cur_obj, dict):
            return False
        if cur_obj.get("loaded") is False:
            return False
        st = str((cur_obj.get("model") or {}).get("status") or "").strip().lower()
        if st in ("unloaded", "stopped", "idle", "off"):
            return False
        return True

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.0, connect=1.0)) as session:
            async with session.get(f"{base}/api/models/current", headers=hdrs) as resp:
                if resp.status != 200:
                    return False
                cur = await resp.json()
                cur_id = str(cur.get("name") or (cur.get("model") or {}).get("id") or "").strip()
                if (is_alias_target or cur_id == target) and _is_model_loaded(cur):
                    return True
    except Exception:
        return False

    async with _get_switch_lock():
        # Re-check inside lock in case another concurrent request already switched/loaded
        same_but_unloaded = False
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.0, connect=1.0)) as session:
                async with session.get(f"{base}/api/models/current", headers=hdrs) as resp:
                    if resp.status == 200:
                        cur = await resp.json()
                        cur_id = str(cur.get("name") or (cur.get("model") or {}).get("id") or "").strip()
                        if is_alias_target or cur_id == target:
                            if _is_model_loaded(cur):
                                return True
                            same_but_unloaded = True
        except Exception:
            return False

        if callable(before_switch):
            try:
                evicted = await before_switch()
                if evicted:
                    # Let CUDA driver release freed ComfyUI VRAM before PolyStrata checks min_free_vram_mib
                    await asyncio.sleep(0.35)
            except Exception as b_exc:
                logger.debug(f"[Strata] before_switch hook skipped: {b_exc}")

        if same_but_unloaded:
            logger.info(f"[Strata] PolyStrata model {target} is unloaded after GPU task; VRAM cleared for reload")
            return True

        logger.info(f"[Strata] Switching PolyStrata model -> {target} at {base}")
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout_s, connect=3.0)) as session:
                async with session.post(f"{base}/api/models/load", headers=hdrs, json={"model": target}) as resp:
                    if resp.status == 200:
                        _MODELS_CACHE.pop(base, None)
                        logger.info(f"[Strata] Switched active PolyStrata model to {target}")
                        return True
                    err_txt = await resp.text()
                    logger.warning(f"[Strata] /api/models/load ({target}) returned HTTP {resp.status}: {err_txt[:180]}")
        except Exception as exc:
            logger.warning(f"[Strata] Failed to switch PolyStrata model to {target}: {exc}")
    return False


async def unload_strata_async(
    base_url: str,
    api_key: str = "",
    wait_s: float = 30.0,
) -> bool:
    """Cleanly unloads a PolyStrata/Strata server from VRAM via `POST /unload?wait=<wait_s>`.

    Always calls `POST /unload?wait=...` once `/health` confirms `service == "strata"`, even
    when `/health` reports `loaded: false`: while PolyStrata is mid-load (`starting the engine`),
    `/health` still returns `loaded: false` while holding its FIFO lock, and `POST /unload?wait=...`
    waits for the in-flight load/request to finish before unloading (skipping `/unload` causes a
    VRAM OOM race with ComfyUI). When truly idle and unloaded, PolyStrata returns
    `200 {"status": "not loaded"}` in <2ms.
    Returns True if a model was actually unloaded."""
    base = _normalize_base_url(base_url)
    if not base:
        return False
    hdrs = _auth_headers(api_key)
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.0, connect=1.0)) as session:
            async with session.get(f"{base}/health", headers=hdrs) as h_resp:
                if h_resp.status != 200:
                    return False
                h_data = await h_resp.json()
                if h_data.get("service") != "strata":
                    return False
    except Exception:
        return False

    try:
        timeout = aiohttp.ClientTimeout(total=max(5.0, float(wait_s) + 5.0), connect=2.0)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"{base}/unload?wait={int(wait_s)}",
                headers=hdrs,
                json={},
            ) as u_resp:
                if u_resp.status == 200:
                    u_status = ""
                    try:
                        u_data = await u_resp.json()
                        u_status = str(u_data.get("status") or "").strip().lower()
                    except Exception:
                        pass
                    if u_status == "not loaded":
                        return False
                    logger.info(f"[VRAM] Unloaded Strata/PolyStrata model at {base}")
                    return True
                err_txt = await u_resp.text()
                logger.warning(f"[VRAM] Strata /unload returned HTTP {u_resp.status}: {err_txt[:160]}")
    except Exception as exc:
        logger.debug(f"[VRAM] unload_strata_async skipped ({base}): {exc}")
    return False


async def resolve_effective_backend_async(
    model: str,
    settings: dict[str, Any] | None = None,
) -> tuple[str, str, str, str]:
    """Returns `(backend, base_url, api_key, resolved_model)` where `backend` is `'ollama'` or `'openai'`.
    Handles explicit model prefixes (`strata:`, `openai:`, `ollama:`), `LLM_BACKEND=strata|openai|auto`,
    and automatically resolves active Strata model IDs from `/v1/models` when needed."""
    cfg = get_backend_config(settings)
    pref_backend, clean_model = parse_model_backend_prefix(model)

    if pref_backend == "ollama":
        return "ollama", cfg["ollama_url"], "", clean_model

    use_openai = False
    if pref_backend in ("strata", "openai"):
        use_openai = True
    elif cfg["backend"] in ("strata", "openai"):
        use_openai = True
    elif cfg["backend"] == "auto":
        avail = await list_openai_models_async(cfg["base_url"], cfg["api_key"], timeout_s=1.2)
        if avail:
            use_openai = True

    if not use_openai:
        return "ollama", cfg["ollama_url"], "", clean_model

    avail = await list_strata_registry_models_async(cfg["base_url"], cfg["api_key"], timeout_s=1.5)
    if not avail:
        avail = await list_openai_models_async(cfg["base_url"], cfg["api_key"], timeout_s=2.0)
    resolved_model = _pick_openai_model(clean_model, avail, settings=settings)
    return "openai", cfg["base_url"], cfg["api_key"], resolved_model


def resolve_effective_backend_sync(
    model: str,
    settings: dict[str, Any] | None = None,
) -> tuple[str, str, str, str]:
    """Sync equivalent of `resolve_effective_backend_async` for threaded voice/status paths."""
    cfg = get_backend_config(settings)
    pref_backend, clean_model = parse_model_backend_prefix(model)

    if pref_backend == "ollama":
        return "ollama", cfg["ollama_url"], "", clean_model

    use_openai = False
    if pref_backend in ("strata", "openai"):
        use_openai = True
    elif cfg["backend"] in ("strata", "openai"):
        use_openai = True
    elif cfg["backend"] == "auto":
        avail = list_openai_models_sync(cfg["base_url"], cfg["api_key"], timeout_s=1.2)
        if avail:
            use_openai = True

    if not use_openai:
        return "ollama", cfg["ollama_url"], "", clean_model

    avail = list_openai_models_sync(cfg["base_url"], cfg["api_key"], timeout_s=2.0)
    resolved_model = _pick_openai_model(clean_model, avail)
    return "openai", cfg["base_url"], cfg["api_key"], resolved_model


def _pick_openai_model(
    requested: str,
    available: list[str],
    settings: dict[str, Any] | None = None,
) -> str:
    req = str(requested or "").strip()
    if available:
        if req and req in available:
            return req
        req_low = req.lower()
        for a in available:
            if a.lower() == req_low:
                return a
        # Work vs Fun automatic selection when multiple PolyStrata models (e.g. standard + heretic) are installed
        s = settings or {}
        if len(available) > 1:
            wants_fun = _wants_fun_model(req, s)
            explicit_cfg = str(
                (s.get("STRATA_FUN_MODEL") or os.environ.get("STRATA_FUN_MODEL") or "")
                if wants_fun
                else (s.get("STRATA_WORK_MODEL") or os.environ.get("STRATA_WORK_MODEL") or "")
            ).strip()
            if explicit_cfg:
                for a in available:
                    if a.lower() == explicit_cfg.lower() or explicit_cfg.lower() in a.lower():
                        return a
            if wants_fun:
                for a in available:
                    if _is_uncensored_name(a):
                        return a
            else:
                for a in available:
                    if not _is_uncensored_name(a):
                        return a
        # Fuzzy match (e.g. 'qwen4' -> 'Qwen4-35B-A3B-Strata-Compact')
        if req_low and req_low not in ("strata", "auto", "default"):
            for a in available:
                if req_low in a.lower():
                    return a
        # Default to the currently loaded model on Strata/OpenAI server
        return available[0]
    return req or "strata"


def _guess_b64_mime(b64_data: str) -> str:
    s = str(b64_data or "").strip()
    if s.startswith("data:"):
        return ""
    if s.startswith("iVBORw0KGgo"):
        return "image/png"
    if s.startswith("UklGR"):
        return "image/webp"
    if s.startswith("R0lGOD"):
        return "image/gif"
    return "image/jpeg"


def _convert_messages_to_openai(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for idx, msg in enumerate(messages or []):
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role") or "user").strip()
        raw_content = msg.get("content")
        images = msg.get("images")

        # Strip Gemma4-specific raw `<|think|>` / `<|nothink|>` control tokens
        if isinstance(raw_content, str) and role == "system":
            raw_content = _GEMMA_CTRL_PREFIX_RE.sub("", raw_content)

        item: dict[str, Any] = {"role": role}

        if images and isinstance(images, list):
            parts: list[dict[str, Any]] = []
            if isinstance(raw_content, str) and raw_content:
                parts.append({"type": "text", "text": raw_content})
            elif isinstance(raw_content, list):
                parts.extend(raw_content)
            for img in images:
                if not isinstance(img, str) or not img.strip():
                    continue
                img_s = img.strip()
                if img_s.startswith(("data:", "http://", "https://")):
                    url = img_s
                else:
                    mime = _guess_b64_mime(img_s)
                    url = f"data:{mime};base64,{img_s}"
                parts.append({"type": "image_url", "image_url": {"url": url}})
            item["content"] = parts
        else:
            item["content"] = "" if raw_content is None else raw_content

        # Normalize assistant tool_calls to OpenAI JSON-string arguments
        if role == "assistant" and msg.get("tool_calls"):
            oai_tcs = []
            for tc_i, tc in enumerate(msg["tool_calls"]):
                if not isinstance(tc, dict):
                    continue
                fn = tc.get("function") or {}
                fn_name = str(fn.get("name") or "").strip()
                if not fn_name:
                    continue
                fn_args = fn.get("arguments", {})
                if not isinstance(fn_args, str):
                    fn_args = json.dumps(fn_args, ensure_ascii=False)
                oai_tcs.append({
                    "id": str(tc.get("id") or f"call_{idx}_{tc_i}"),
                    "type": "function",
                    "function": {"name": fn_name, "arguments": fn_args},
                })
            if oai_tcs:
                item["tool_calls"] = oai_tcs

        if role == "tool":
            item["tool_call_id"] = str(msg.get("tool_call_id") or f"call_tool_{idx}")
            if msg.get("name"):
                item["name"] = str(msg["name"])
            if not isinstance(item["content"], str):
                item["content"] = json.dumps(item["content"], ensure_ascii=False)

        out.append(item)
    return out


def _extract_gemma_think_hint(messages: list[dict[str, Any]]) -> bool | None:
    """Inspects system messages for Gemma4 `<|nothink|>` / `<|think|>` prefixes before stripping them."""
    for msg in messages or []:
        if not isinstance(msg, dict) or str(msg.get("role") or "").strip() != "system":
            continue
        raw = msg.get("content")
        if not isinstance(raw, str):
            continue
        m = _GEMMA_CTRL_PREFIX_RE.match(raw)
        if m:
            tok = m.group(0).strip().lower()
            return tok == "<|think|>"
    return None


def ollama_to_openai_payload(
    payload: dict[str, Any],
    resolved_model: str,
    include_reasoning_effort: bool = True,
) -> dict[str, Any]:
    opts = payload.get("options") if isinstance(payload.get("options"), dict) else {}
    raw_messages = payload.get("messages") or []
    think_hint = _extract_gemma_think_hint(raw_messages)
    oai: dict[str, Any] = {
        "model": resolved_model,
        "messages": _convert_messages_to_openai(raw_messages),
        "stream": bool(payload.get("stream", False)),
    }

    is_gemma4_model = "gemma-4" in str(resolved_model or "").lower() or "gemma4" in str(resolved_model or "").lower()

    if "temperature" in opts and opts["temperature"] is not None:
        oai["temperature"] = float(opts["temperature"])
    if "top_p" in opts and opts["top_p"] is not None:
        oai["top_p"] = float(opts["top_p"])
    if "num_predict" in opts and opts["num_predict"] is not None and int(opts["num_predict"]) > 0:
        oai["max_tokens"] = int(opts["num_predict"])
    # Gemma 4 models degrade into rare-token loops (e.g. `[RE_SQL]`) when aggressive frequency_penalty
    # (>= 0.5) is applied, yet without *any* presence/frequency penalty long code generations can stall
    # in phrase loops. Use Google's top_k=64 + min_p=0.05 + repetition_penalty (1.10-1.20 over 128 tokens)
    # and CLAMP (rather than drop!) presence_penalty <= 0.35 and frequency_penalty <= 0.20.
    if is_gemma4_model:
        oai["top_k"] = 64
        oai["min_p"] = 0.05
        has_structured_fmt = bool(payload.get("format"))
        rp_raw = opts.get("repeat_penalty")
        if has_structured_fmt:
            # GBNF json_schema grammar + high repetition/frequency penalties triggers
            # symbol degeneration loops (e.g. `( ... )`, `\dots`) in Gemma 4 QAT MoE.
            rp_val = float(rp_raw) if rp_raw is not None else 1.02
            oai["repetition_penalty"] = max(1.0, min(rp_val, 1.08))
        else:
            rp_val = float(rp_raw) if rp_raw is not None else 1.12
            oai["repetition_penalty"] = max(1.0, min(rp_val, 1.20))
        pln_raw = opts.get("repeat_last_n")
        pln_val = int(pln_raw) if pln_raw is not None and int(pln_raw) > 0 else 128
        oai["penalty_last_n"] = max(128, pln_val)
        if "presence_penalty" in opts and opts["presence_penalty"] is not None:
            pp_val = float(opts["presence_penalty"])
            if pp_val > 0.0:
                oai["presence_penalty"] = min(pp_val, 0.12 if has_structured_fmt else 0.35)
        if "frequency_penalty" in opts and opts["frequency_penalty"] is not None:
            fp_val = float(opts["frequency_penalty"])
            if fp_val > 0.0:
                oai["frequency_penalty"] = min(fp_val, 0.08 if has_structured_fmt else 0.20)
    else:
        if "frequency_penalty" in opts and opts["frequency_penalty"] is not None:
            oai["frequency_penalty"] = float(opts["frequency_penalty"])
        if "presence_penalty" in opts and opts["presence_penalty"] is not None:
            oai["presence_penalty"] = float(opts["presence_penalty"])
    if "stop" in opts and opts["stop"]:
        oai["stop"] = opts["stop"]

    if payload.get("tools"):
        oai["tools"] = payload["tools"]

    fmt = payload.get("format")
    if isinstance(fmt, dict) and fmt:
        oai["response_format"] = {
            "type": "json_schema",
            "json_schema": {
                "name": "structured_output",
                "strict": True,
                "schema": fmt,
            },
        }
    elif isinstance(fmt, str) and fmt.strip().lower() == "json":
        oai["response_format"] = {"type": "json_object"}

    if include_reasoning_effort:
        if "think" in payload and payload["think"] is not None:
            # Strata maps reasoning_effort="none" -> enable_thinking=false
            oai["reasoning_effort"] = "medium" if bool(payload["think"]) else "none"
        elif think_hint is not None:
            oai["reasoning_effort"] = "medium" if think_hint else "none"

    return oai


def _parse_tool_call_args(raw_args: Any) -> Any:
    if isinstance(raw_args, dict):
        return raw_args
    if isinstance(raw_args, str):
        s = raw_args.strip()
        if not s:
            return {}
        try:
            parsed = json.loads(s)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass
        return raw_args
    return {}


def _normalize_oai_tool_calls(raw_tcs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for idx, tc in enumerate(raw_tcs or []):
        if not isinstance(tc, dict):
            continue
        fn = tc.get("function") or {}
        name = str(fn.get("name") or "").strip()
        if not name:
            continue
        out.append({
            "id": str(tc.get("id") or f"call_{idx}"),
            "type": "function",
            "function": {
                "name": name,
                "arguments": _parse_tool_call_args(fn.get("arguments")),
            },
        })
    return out


async def openai_chat_stream(
    base_url: str,
    payload: dict[str, Any],
    resolved_model: str,
    api_key: str = "",
    headers: dict[str, str] | None = None,
    timeout_s: float = 180.0,
) -> AsyncIterator[dict[str, Any]]:
    """Streams `/v1/chat/completions` SSE and yields Ollama-compatible chunk dicts."""
    base = _normalize_base_url(base_url)
    url = f"{base}/v1/chat/completions"
    req_hdrs = _auth_headers(api_key, headers)

    for include_re in (True, False):
        oai_payload = ollama_to_openai_payload(
            {**payload, "stream": True},
            resolved_model=resolved_model,
            include_reasoning_effort=include_re,
        )
        timeout = aiohttp.ClientTimeout(total=timeout_s, connect=30, sock_read=timeout_s)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, headers=req_hdrs, json=oai_payload) as resp:
                    if resp.status == 400 and include_re and "reasoning_effort" in oai_payload:
                        err_txt = await resp.text()
                        if "reasoning_effort" in err_txt.lower() or "unknown" in err_txt.lower():
                            logger.warning(f"[OpenAI/Strata] Server rejected reasoning_effort ({err_txt[:160]}), retrying without it")
                            continue
                        yield {"error": f"LLM HTTP 400: {err_txt[:240]}", "done": True}
                        return
                    if resp.status == 503:
                        err_txt = await resp.text()
                        logger.warning(f"[OpenAI/Strata] HTTP 503 (GPU busy/loading) from {url}: {err_txt[:240]}")
                        yield {"error": "⏳ GPU is currently busy with an active render — please try again in a few seconds.", "done": True}
                        return
                    if resp.status != 200:
                        err_txt = await resp.text()
                        logger.error(f"[OpenAI/Strata] HTTP {resp.status} from {url}: {err_txt[:300]}")
                        yield {"error": f"LLM HTTP {resp.status}: {err_txt[:240]}", "done": True}
                        return

                    tc_acc: dict[int, dict[str, Any]] = {}
                    eval_count = 0
                    finish_reason = "stop"
                    emitted_done = False

                    async for raw_line in resp.content:
                        line = raw_line.decode("utf-8", errors="ignore").strip()
                        if not line or line.startswith(":"):
                            continue
                        if line.startswith("data:"):
                            data_str = line[5:].strip()
                        else:
                            data_str = line

                        if data_str == "[DONE]":
                            break

                        try:
                            chunk = json.loads(data_str)
                        except Exception:
                            continue

                        if isinstance(chunk, dict) and chunk.get("error"):
                            err_obj = chunk["error"]
                            err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                            yield {"error": str(err_msg), "done": True}
                            return

                        usage = chunk.get("usage") if isinstance(chunk, dict) else None
                        if isinstance(usage, dict) and usage.get("completion_tokens"):
                            eval_count = int(usage["completion_tokens"])

                        choices = chunk.get("choices") if isinstance(chunk, dict) else None
                        if not choices or not isinstance(choices, list):
                            continue
                        ch0 = choices[0] or {}
                        if ch0.get("finish_reason"):
                            finish_reason = str(ch0["finish_reason"])
                        delta = ch0.get("delta") or {}

                        reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
                        if reasoning:
                            eval_count += 1
                            yield {"message": {"role": "assistant", "thinking": reasoning}, "done": False}

                        content = delta.get("content") or ""
                        if content:
                            eval_count += 1
                            yield {"message": {"role": "assistant", "content": content}, "done": False}

                        if delta.get("tool_calls") and isinstance(delta["tool_calls"], list):
                            for tc_part in delta["tool_calls"]:
                                if not isinstance(tc_part, dict):
                                    continue
                                idx = int(tc_part.get("index", 0))
                                slot = tc_acc.setdefault(
                                    idx,
                                    {"id": f"call_{idx}", "type": "function", "function": {"name": "", "arguments": ""}},
                                )
                                if tc_part.get("id"):
                                    slot["id"] = str(tc_part["id"])
                                fn = tc_part.get("function") or {}
                                if fn.get("name"):
                                    slot["function"]["name"] += str(fn["name"])
                                if fn.get("arguments"):
                                    slot["function"]["arguments"] += str(fn["arguments"])

                    if tc_acc:
                        assembled = _normalize_oai_tool_calls([tc_acc[k] for k in sorted(tc_acc.keys())])
                        if assembled:
                            yield {"message": {"role": "assistant", "content": "", "tool_calls": assembled}, "done": False}

                    if not emitted_done:
                        yield {
                            "message": {"role": "assistant", "content": ""},
                            "done": True,
                            "done_reason": finish_reason,
                            "eval_count": eval_count,
                        }
                    return
        except aiohttp.ServerTimeoutError as exc:
            logger.error(f"[OpenAI/Strata] Stream timeout after {timeout_s}s: {exc}")
            yield {"error": "⏱️ Response timeout. The model took too long to respond.", "done": True}
            return
        except Exception as exc:
            logger.error(f"[OpenAI/Strata] Stream error ({url}): {exc}")
            yield {"error": f"LLM backend error: {exc}", "done": True}
            return


async def openai_chat_request(
    base_url: str,
    payload: dict[str, Any],
    resolved_model: str,
    api_key: str = "",
    headers: dict[str, str] | None = None,
    timeout_s: float = 120.0,
) -> dict[str, Any] | None:
    """Blocking `/v1/chat/completions` call returning an Ollama-compatible response dict."""
    base = _normalize_base_url(base_url)
    url = f"{base}/v1/chat/completions"
    req_hdrs = _auth_headers(api_key, headers)

    budget_bumped = False
    dropped_schema = False
    max_tokens_override: int | None = None

    for include_re in (True, False):
        while True:
            oai_payload = ollama_to_openai_payload(
                {**payload, "stream": False},
                resolved_model=resolved_model,
                include_reasoning_effort=include_re,
            )
            if max_tokens_override is not None:
                oai_payload["max_tokens"] = max_tokens_override
            if dropped_schema:
                oai_payload.pop("response_format", None)
            timeout = aiohttp.ClientTimeout(total=timeout_s, connect=30)
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.post(url, headers=req_hdrs, json=oai_payload) as resp:
                        if resp.status == 400 and include_re and "reasoning_effort" in oai_payload:
                            err_txt = await resp.text()
                            if "reasoning_effort" in err_txt.lower() or "unknown" in err_txt.lower():
                                logger.warning(f"[OpenAI/Strata] Server rejected reasoning_effort, retrying without it")
                                break
                            logger.error(f"[OpenAI/Strata] HTTP 400 from {url}: {err_txt[:300]}")
                            return None
                        if resp.status == 502 and "response_format" in oai_payload:
                            err_txt = await resp.text()
                            if "structured_output_failed" in err_txt.lower():
                                if not budget_bumped:
                                    cur_max = int(oai_payload.get("max_tokens") or 1024)
                                    max_tokens_override = min(4096, max(2560, cur_max * 2))
                                    budget_bumped = True
                                    logger.warning(
                                        f"[OpenAI/Strata] structured_output_failed (max_tokens={cur_max}); retrying with max_tokens={max_tokens_override}"
                                    )
                                    continue
                                if not dropped_schema:
                                    dropped_schema = True
                                    logger.warning(
                                        "[OpenAI/Strata] structured_output_failed after budget bump; retrying without response_format"
                                    )
                                    continue
                            logger.error(f"[OpenAI/Strata] HTTP 502 from {url}: {err_txt[:300]}")
                            return None
                        if resp.status == 503:
                            err_txt = await resp.text()
                            logger.warning(f"[OpenAI/Strata] HTTP 503 (GPU busy/loading) from {url}: {err_txt[:240]}")
                            return {
                                "error": f"GPU busy (HTTP 503): {err_txt[:220]}",
                                "status_code": 503,
                                "gpu_busy": True,
                                "done": True,
                            }
                        if resp.status != 200:
                            err_txt = await resp.text()
                            logger.error(f"[OpenAI/Strata] HTTP {resp.status} from {url}: {err_txt[:300]}")
                            return None
                        data = await resp.json()
                        choices = data.get("choices") if isinstance(data, dict) else None
                        if not choices or not isinstance(choices, list):
                            return None
                        msg = (choices[0] or {}).get("message") or {}
                        res_msg: dict[str, Any] = {
                            "role": msg.get("role") or "assistant",
                            "content": msg.get("content") or "",
                        }
                        reasoning = msg.get("reasoning_content") or msg.get("reasoning") or ""
                        if reasoning:
                            res_msg["thinking"] = reasoning
                        if msg.get("tool_calls"):
                            norm_tcs = _normalize_oai_tool_calls(msg["tool_calls"])
                            if norm_tcs:
                                res_msg["tool_calls"] = norm_tcs
                        usage = data.get("usage") if isinstance(data, dict) else {}
                        return {
                            "message": res_msg,
                            "done": True,
                            "done_reason": (choices[0] or {}).get("finish_reason") or "stop",
                            "eval_count": int((usage or {}).get("completion_tokens") or 0),
                        }
            except aiohttp.ServerTimeoutError as exc:
                logger.error(f"[OpenAI/Strata] Request timeout after {timeout_s}s: {exc}")
                return None
            except Exception as exc:
                logger.error(f"[OpenAI/Strata] Request error ({url}): {exc}")
                return None
    return None


def openai_chat_stream_sync(
    base_url: str,
    model: str,
    messages: list[dict[str, Any]],
    api_key: str = "",
    temperature: float = 0.85,
    max_tokens: int = 180,
    think: bool = False,
    timeout_s: float = 45.0,
) -> Iterator[str]:
    """Synchronous SSE text-delta generator for threaded voice calls (`voice_call.py`)."""
    base = _normalize_base_url(base_url)
    url = f"{base}/v1/chat/completions"
    req_hdrs = _auth_headers(api_key)

    for include_re in (True, False):
        body: dict[str, Any] = {
            "model": model,
            "messages": _convert_messages_to_openai(messages),
            "stream": True,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if include_re:
            body["reasoning_effort"] = "medium" if think else "none"
        req = urllib.request.Request(
            url,
            data=json.dumps(body).encode("utf-8"),
            headers=req_hdrs,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="ignore").strip()
                    if not line or line.startswith(":"):
                        continue
                    data_str = line[5:].strip() if line.startswith("data:") else line
                    if data_str == "[DONE]":
                        break
                    try:
                        obj = json.loads(data_str)
                    except Exception:
                        continue
                    choices = obj.get("choices") if isinstance(obj, dict) else None
                    if not choices:
                        continue
                    delta = (choices[0] or {}).get("delta") or {}
                    text = delta.get("content") or ""
                    if text:
                        yield text
            return
        except urllib.error.HTTPError as exc:
            if exc.code == 400 and include_re:
                continue
            raise
