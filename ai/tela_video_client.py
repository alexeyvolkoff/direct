"""
Bare-metal MiniMax-H3 Video + Stereo Audio backend powered by `sfumato-ai/tela` (`ai/tela_video_client.py`).

Replaces ComfyUI for local MiniMax-H3 video generation (T2VA, I2VA, FL2VA First->Last, and Ref2VA
Subject/Persona consistency) on consumer GPUs (e.g. RTX 5070 12 GB):
- Runs full 38.7 GB BF16 (or INT8) MiniMax-H3 DiT with native CUDA kernels, Spark sparse attention
  (`--spark on`), and INT8 ViT3D video VAE decode (~2x faster DiT, ~3-5x faster VAE decode).
- Runs as an isolated subprocess so Linux reclaims 100% of VRAM and pinned host RAM on exit.
- Cleanly evicts PolyStrata / Ollama / ComfyUI before launch and streams real-time progress back
  to Direct Studio's progress bar.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Awaitable, Callable

logger = logging.getLogger("direct.tela_video")

_TELA_RENDER_LOCK = asyncio.Lock()
_TELA_ASSETS_CACHE: dict[str, Any] = {"ts": 0.0, "assets": None}
_LAST_TELA_RENDER_TIME: float | None = None

# LoRAs known to fail in tela v0.5.x due to adaln_proj.linear shape mismatch
_INCOMPATIBLE_LORA_SUBSTRINGS = (
    "fl2v_turbo_8step_v1.2",
)


def get_last_tela_render_time() -> float | None:
    return _LAST_TELA_RENDER_TIME


def is_tela_enabled(settings: dict[str, Any] | None = None) -> bool:
    """Returns False only if explicitly disabled via TELA_ENABLED=0/false/off."""
    s = settings or {}
    raw = str(s.get("TELA_ENABLED") or os.environ.get("TELA_ENABLED") or "auto").strip().lower()
    return raw not in ("0", "false", "no", "off", "disabled")


def find_tela_binary(settings: dict[str, Any] | None = None) -> str:
    s = settings or {}
    explicit = str(s.get("TELA_BIN") or os.environ.get("TELA_BIN") or "").strip()
    if explicit and os.path.isfile(explicit) and os.access(explicit, os.X_OK):
        return explicit
    found = shutil.which("tela")
    if found:
        return found
    for cand in (
        os.path.expanduser("~/.local/bin/tela"),
        "/usr/local/bin/tela",
    ):
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return ""


def resolve_tela_paths(settings: dict[str, Any] | None = None) -> tuple[str, str, str]:
    """Resolve (comfyui_models_dir, cache_dir, spill_dir) keeping caches off tight `/` when ai-disk exists."""
    s = settings or {}
    models_dir = str(
        s.get("TELA_MODELS_DIR")
        or s.get("COMFYUI_MODELS")
        or os.environ.get("COMFYUI_MODELS")
        or ""
    ).strip()
    if not models_dir:
        for cand in (
            "/home/alexey/projects/FreeVideo/ComfyUI/models",
            os.path.expanduser("~/ComfyUI/models"),
            "/home/alexey/ai-disk/models/comfyui_models",
        ):
            if os.path.isdir(cand):
                models_dir = cand
                break

    cache_dir = str(
        s.get("TELA_CACHE")
        or os.environ.get("TELA_CACHE")
        or ""
    ).strip()
    if not cache_dir:
        if os.path.isdir("/home/alexey/ai-disk"):
            cache_dir = "/home/alexey/ai-disk/tela-cache"
        else:
            cache_dir = os.path.expanduser("~/.cache/tela")

    spill_dir = str(
        s.get("TELA_SPILL_DIR")
        or os.environ.get("TELA_SPILL_DIR")
        or os.path.join(cache_dir, "spill")
    ).strip()
    return models_dir, cache_dir, spill_dir


def _is_compatible_lora(name: str) -> bool:
    low = name.lower()
    return not any(bad in low for bad in _INCOMPATIBLE_LORA_SUBSTRINGS)


def _pick_tela_assets_from_doctor(
    doctor: dict[str, Any],
    *,
    tela_bin: str,
    models_dir: str,
    cache_dir: str,
    spill_dir: str,
) -> dict[str, Any] | None:
    if not isinstance(doctor, dict) or not doctor.get("ok"):
        return None
    gpu = doctor.get("gpu") or {}
    if not gpu.get("ok"):
        return None

    models = doctor.get("models") or {}
    checkpoints = models.get("checkpoints") or []
    loras = [str(x) for x in (models.get("loras") or []) if x]
    text_encoders = [str(x) for x in (models.get("text_encoders") or []) if x]
    vaes = [str(x) for x in (models.get("vaes") or []) if x]

    # Video decoder specifically requires int8_convrot ViT3DDecoder + audio VAE
    has_video_vae_dec = any("minimax_h3_video_vae_int8_convrot" in v.lower() for v in vaes)
    has_audio_vae = any("minimax_h3_audio_vae" in v.lower() for v in vaes)
    if not (has_video_vae_dec and has_audio_vae):
        return None

    def _pick_ckpt(kind: str) -> tuple[str, str]:
        """Pick (filename, format) preferring BF16 over INT8 for full-precision quality."""
        cands = []
        for ck in checkpoints:
            if not isinstance(ck, dict):
                continue
            caps = ck.get("capabilities") or {}
            if not caps.get("video"):
                continue
            cname = str(ck.get("name") or "")
            if kind in cname.lower():
                fmt = str(ck.get("format") or "BF16").upper()
                prio = 0 if fmt == "BF16" else (1 if fmt == "INT8" else 2)
                cands.append((prio, cname, fmt))
        if not cands:
            return "", ""
        cands.sort(key=lambda x: x[0])
        return cands[0][1], cands[0][2]

    fl2va_ckpt, fl2va_fmt = _pick_ckpt("fl2va")
    ref2va_ckpt, ref2va_fmt = _pick_ckpt("ref2va")

    text_encoder = next(
        (t for t in text_encoders if "qwen3vl_32b_minimax_h3_nvfp4" in t.lower()),
        next((t for t in text_encoders if "minimax_h3" in t.lower() or "qwen3vl_32b_minimax" in t.lower()), ""),
    )
    if not text_encoder or not (fl2va_ckpt or ref2va_ckpt):
        return None

    compat_loras = [l for l in loras if _is_compatible_lora(l)]
    lora_fl2v_8step = next(
        (l for l in compat_loras if l.lower() == "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors"),
        next((l for l in compat_loras if "minimax_h3_fl2v_turbo_8step" in l.lower()), ""),
    )
    lora_fl2v_4step = next(
        (l for l in compat_loras if "minimax_h3_fl2v_turbo_4step" in l.lower()),
        "",
    )
    lora_ref2v_8step = next(
        (l for l in compat_loras if "minimax_h3_ref2v_turbo_8step_v1.1" in l.lower()),
        next((l for l in compat_loras if "minimax_h3_ref2v_turbo_8step" in l.lower()), ""),
    )
    lora_ref2v_4step = next(
        (l for l in compat_loras if "minimax_h3_ref2v_turbo_4step" in l.lower()),
        "",
    )
    lora_unlocked = next(
        (l for l in compat_loras if "m3_unlocked_v3.2" in l.lower()),
        next(
            (l for l in compat_loras if "m3_unlocked" in l.lower() or "minimax_h3_unlocked" in l.lower()),
            "",
        ),
    )
    lora_dr34ml4y = next(
        (l for l in compat_loras if "h3_dr34ml4y" in l.lower()),
        next((l for l in compat_loras if "dr34ml4y" in l.lower() and "h3" in l.lower()), ""),
    )

    can_fl2va = bool(fl2va_ckpt and (lora_fl2v_8step or lora_fl2v_4step))
    can_ref2va = bool(ref2va_ckpt and (lora_ref2v_8step or lora_ref2v_4step))
    if not (can_fl2va or can_ref2va):
        return None

    return {
        "bin": tela_bin,
        "version": str(doctor.get("version") or ""),
        "gpu_name": str(gpu.get("name") or ""),
        "vram_total_mb": int(gpu.get("vram_total_mb") or 0),
        "models_dir": models_dir,
        "cache_dir": cache_dir,
        "spill_dir": spill_dir,
        "fl2va_ckpt": fl2va_ckpt if can_fl2va else "",
        "fl2va_fmt": fl2va_fmt if can_fl2va else "",
        "ref2va_ckpt": ref2va_ckpt if can_ref2va else "",
        "ref2va_fmt": ref2va_fmt if can_ref2va else "",
        "text_encoder": text_encoder,
        "lora_fl2v_8step": lora_fl2v_8step,
        "lora_fl2v_4step": lora_fl2v_4step,
        "lora_ref2v_8step": lora_ref2v_8step,
        "lora_ref2v_4step": lora_ref2v_4step,
        "lora_unlocked": lora_unlocked,
        "lora_dr34ml4y": lora_dr34ml4y,
    }


async def probe_tela_assets_async(
    settings: dict[str, Any] | None = None,
    *,
    force_refresh: bool = False,
) -> dict[str, Any] | None:
    """Detect whether local `tela` CLI and MiniMax-H3 assets are installed and ready."""
    if not is_tela_enabled(settings):
        return None

    now = time.time()
    cached = _TELA_ASSETS_CACHE.get("assets")
    if not force_refresh and cached is not None and (now - float(_TELA_ASSETS_CACHE.get("ts") or 0.0)) < 60.0:
        return cached if cached else None

    _TELA_ASSETS_CACHE["ts"] = now
    tela_bin = find_tela_binary(settings)
    if not tela_bin:
        _TELA_ASSETS_CACHE["assets"] = {}
        return None

    models_dir, cache_dir, spill_dir = resolve_tela_paths(settings)
    env = os.environ.copy()
    if models_dir:
        env["COMFYUI_MODELS"] = models_dir
    if cache_dir:
        env["TELA_CACHE"] = cache_dir
    if spill_dir:
        env["TELA_SPILL_DIR"] = spill_dir

    try:
        proc = await asyncio.create_subprocess_exec(
            tela_bin,
            "doctor",
            "--json",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
        )
        stdout_b, _ = await asyncio.wait_for(proc.communicate(), timeout=6.0)
        if proc.returncode != 0 or not stdout_b:
            _TELA_ASSETS_CACHE["assets"] = {}
            return None
        doctor = json.loads(stdout_b.decode("utf-8", errors="replace"))
    except Exception as exc:
        logger.debug(f"[tela] doctor probe failed: {exc}")
        _TELA_ASSETS_CACHE["assets"] = {}
        return None

    assets = _pick_tela_assets_from_doctor(
        doctor,
        tela_bin=tela_bin,
        models_dir=models_dir,
        cache_dir=cache_dir,
        spill_dir=spill_dir,
    )
    _TELA_ASSETS_CACHE["assets"] = assets or {}
    return assets


def _dit_quant_for_format(fmt: str, settings: dict[str, Any] | None = None) -> str:
    s = settings or {}
    override = str(s.get("TELA_QUANT_DIT") or os.environ.get("TELA_QUANT_DIT") or "").strip().lower()
    if override in ("bf16", "int8", "w4a4", "w4a8", "nvfp4", "nvfp4a8"):
        return override
    f = (fmt or "BF16").strip().upper()
    if f == "BF16":
        return "bf16"
    if f == "INT8":
        return "int8"
    if f == "NVFP4":
        return "nvfp4"
    return "bf16"


def build_tela_render_cmd(
    *,
    assets: dict[str, Any],
    prompt_file: str,
    out_mp4: str,
    width: int,
    height: int,
    frames: int,
    steps: int = 8,
    quality: str = "hd",
    seed: int = 42,
    use_ref2va: bool = False,
    ref_paths: list[str] | None = None,
    use_unlocked_lora: bool = False,
    audio_mode: str = "generate",
    settings: dict[str, Any] | None = None,
) -> tuple[list[str], dict[str, Any]]:
    """Build deterministic `tela render` argv + metadata dict for FL2VA or Ref2VA."""
    refs = list(ref_paths or [])
    is_fast_q = str(quality or "hd").strip().lower() in ("fast", "std", "standard", "480p", "sd")
    want_4step = (int(steps or 8) <= 4) or is_fast_q

    if use_ref2va and assets.get("ref2va_ckpt") and refs:
        ckpt = assets["ref2va_ckpt"]
        ckpt_fmt = assets.get("ref2va_fmt") or "BF16"
        if want_4step and assets.get("lora_ref2v_4step"):
            turbo_lora = assets["lora_ref2v_4step"]
            eff_steps = 4
        elif assets.get("lora_ref2v_8step"):
            turbo_lora = assets["lora_ref2v_8step"]
            eff_steps = 8
        else:
            turbo_lora = assets["lora_ref2v_4step"]
            eff_steps = 4
        shift_str = "6/3" if "768p" in turbo_lora.lower() else "12/3"
        mode_tag = "Ref2VA"
    else:
        use_ref2va = False
        ckpt = assets["fl2va_ckpt"]
        ckpt_fmt = assets.get("fl2va_fmt") or "BF16"
        if want_4step and assets.get("lora_fl2v_4step"):
            turbo_lora = assets["lora_fl2v_4step"]
            eff_steps = 4
        elif assets.get("lora_fl2v_8step"):
            turbo_lora = assets["lora_fl2v_8step"]
            eff_steps = 8
        else:
            turbo_lora = assets["lora_fl2v_4step"]
            eff_steps = 4
        shift_str = "6/3" if "768p" in turbo_lora.lower() else "12/3"
        mode_tag = "FL2VA" if refs else "T2VA"

    s = settings or {}
    spark_val = str(s.get("TELA_SPARK") or os.environ.get("TELA_SPARK") or "on").strip().lower()
    spark_flag = "off" if spark_val in ("0", "false", "off", "no") else "on"
    dit_quant = _dit_quant_for_format(ckpt_fmt, settings=s)

    cmd: list[str] = [
        assets["bin"],
        "render",
        "--checkpoint", ckpt,
        "--quant", f"dit={dit_quant}",
        "--spark", spark_flag,
        "--text-encoder", assets["text_encoder"],
        "--lora", f"{turbo_lora}:1.0",
    ]
    extra_lora_tags: list[str] = []
    if use_unlocked_lora:
        has_dr34m = bool(assets.get("lora_dr34ml4y"))
        if assets.get("lora_unlocked"):
            u_w = "0.75" if has_dr34m else "0.80"
            cmd.extend(["--lora", f"{assets['lora_unlocked']}:{u_w}"])
            extra_lora_tags.append(f"unlocked:{u_w}")
        if has_dr34m:
            cmd.extend(["--lora", f"{assets['lora_dr34ml4y']}:0.65"])
            extra_lora_tags.append("dr34ml4y:0.65")

    if use_ref2va:
        for rp in refs[:3]:
            cmd.extend(["--ref", f"{rp}:match"])
    else:
        if len(refs) >= 1:
            cmd.extend(["--first-frame", refs[0]])
        if len(refs) >= 2:
            cmd.extend(["--last-frame", refs[1]])

    cmd.extend([
        "--width", str(int(width)),
        "--height", str(int(height)),
        "--frames", str(int(frames)),
        "--steps", str(eff_steps),
        "--cfg", "1.0",
        "--sampler", "res_multistep",
        "--shift", shift_str,
        "--seed", str(int(seed)),
        "--audio", str(audio_mode or "generate"),
        "--preview", "off",
        "--prompt", f"@{prompt_file}",
        "-o", out_mp4,
    ])

    lora_desc = (
        f"{turbo_lora}+{'+'.join(extra_lora_tags)}"
        if extra_lora_tags
        else turbo_lora
    )
    meta = {
        "mode": mode_tag,
        "checkpoint": ckpt,
        "quant": dit_quant,
        "lora": lora_desc,
        "steps": eff_steps,
        "shift": shift_str,
        "spark": spark_flag,
        "frames": int(frames),
    }
    return cmd, meta


_STEP_RE = re.compile(r"\bstep[\s:=]+(\d+)\s*/\s*(\d+)\b", re.IGNORECASE)


def parse_tela_progress_line(line: str, total_steps: int) -> dict[str, Any] | None:
    """Parse a tela stdout/stderr log line into a progress update dict (or None)."""
    s = (line or "").strip()
    if not s:
        return None
    if s.startswith("{") and s.endswith("}"):
        try:
            obj = json.loads(s)
            if isinstance(obj, dict):
                ev = str(obj.get("event") or obj.get("stage") or "").lower()
                if "step" in obj and isinstance(obj.get("step"), int):
                    tot = int(obj.get("steps") or obj.get("total_steps") or total_steps or 8)
                    return {"phase": "sampling", "step": int(obj["step"]), "total_steps": tot}
                if "decode" in ev:
                    return {"phase": "decoding", "step": total_steps, "total_steps": total_steps}
                if "encode" in ev or "load" in ev:
                    return {"phase": "loading_models", "step": 0, "total_steps": total_steps}
        except Exception:
            pass

    m = _STEP_RE.search(s)
    if m:
        return {
            "phase": "sampling",
            "step": int(m.group(1)),
            "total_steps": int(m.group(2)) or total_steps,
        }
    low = s.lower()
    if low.startswith("decode ") or "loaded vit3ddecoder" in low:
        return {"phase": "decoding", "step": total_steps, "total_steps": total_steps}
    if low.startswith("dit_stream ") or low.startswith("schedule "):
        return {"phase": "sampling", "step": 0, "total_steps": total_steps}
    if low.startswith("text_encoder ") or low.startswith("dit_load "):
        return {"phase": "loading_models", "step": 0, "total_steps": total_steps}
    return None


async def render_video_via_tela(
    *,
    prompt: str,
    width: int,
    height: int,
    frames: int,
    steps: int = 8,
    quality: str = "hd",
    seed: int = 42,
    ref_images_bytes: list[bytes] | None = None,
    use_ref2va: bool = False,
    use_unlocked_lora: bool = False,
    audio_mode: str = "generate",
    assets: dict[str, Any],
    settings: dict[str, Any] | None = None,
    before_render: Callable[[], Awaitable[Any]] | None = None,
    progress_cb: Callable[..., Awaitable[Any]] | None = None,
    extract_cover_fn: Callable[[bytes], bytes | None] | None = None,
    timeout_s: float = 1800.0,
) -> tuple[bytes, str, bytes | None]:
    """
    Execute `tela render` under a serialized GPU lock, releasing all other local GPU models first,
    streaming progress updates, and returning (mp4_bytes, filename, cover_jpeg_bytes).
    """
    global _LAST_TELA_RENDER_TIME

    async def _emit(stage: str, **kw: Any) -> None:
        if progress_cb is not None:
            try:
                await progress_cb(stage, **kw)
            except Exception:
                pass

    async with _TELA_RENDER_LOCK:
        t_start = time.time()
        await _emit("generating", phase="loading_models", step=0, total_steps=int(steps or 8))

        if before_render is not None:
            try:
                await before_render()
            except Exception as exc:
                logger.warning(f"[tela] before_render VRAM handoff warning: {exc}")
            # Brief yield so CUDA driver finishes freeing released ComfyUI/PolyStrata pages
            await asyncio.sleep(0.4)

        os.makedirs(assets["cache_dir"], exist_ok=True)
        os.makedirs(assets["spill_dir"], exist_ok=True)

        env = os.environ.copy()
        if assets.get("models_dir"):
            env["COMFYUI_MODELS"] = assets["models_dir"]
        env["TELA_CACHE"] = assets["cache_dir"]
        env["TELA_SPILL_DIR"] = assets["spill_dir"]
        env["TELA_OVERWRITE"] = "1"
        env["TELA_PREVIEW_PROTO"] = "off"

        with tempfile.TemporaryDirectory(prefix="direct_tela_") as tmpdir:
            prompt_file = os.path.join(tmpdir, "prompt.txt")
            with open(prompt_file, "w", encoding="utf-8") as pf:
                pf.write((prompt or "").strip())

            ref_paths: list[str] = []
            for idx, rbytes in enumerate(ref_images_bytes or []):
                if not rbytes:
                    continue
                rpath = os.path.join(tmpdir, f"ref_{idx}.png")
                with open(rpath, "wb") as rf:
                    rf.write(rbytes)
                ref_paths.append(rpath)

            out_name = f"MiniMax_H3_tela_{uuid.uuid4().hex[:8]}.mp4"
            out_mp4 = os.path.join(tmpdir, out_name)

            cmd, meta = build_tela_render_cmd(
                assets=assets,
                prompt_file=prompt_file,
                out_mp4=out_mp4,
                width=width,
                height=height,
                frames=frames,
                steps=steps,
                quality=quality,
                seed=seed,
                use_ref2va=use_ref2va,
                ref_paths=ref_paths,
                use_unlocked_lora=use_unlocked_lora,
                audio_mode=audio_mode,
                settings=settings,
            )
            eff_steps = int(meta["steps"])
            logger.info(
                f"[tela] Launching {meta['mode']} ({width}x{height}, {frames}f, {eff_steps} steps, "
                f"quant={meta['quant']}, spark={meta['spark']}, shift={meta['shift']}, "
                f"ckpt={meta['checkpoint']}, lora={meta['lora']}, refs={len(ref_paths)})"
            )
            await _emit("generating", phase="loading_models", step=0, total_steps=eff_steps)

            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
            )

            last_phase = "loading_models"
            last_step = 0
            tail_lines: list[str] = []

            async def _heartbeat() -> None:
                while True:
                    await asyncio.sleep(5.0)
                    await _emit("generating", phase=last_phase, step=last_step, total_steps=eff_steps)

            hb_task = asyncio.create_task(_heartbeat())
            try:
                async def _drain() -> int:
                    nonlocal last_phase, last_step
                    assert proc.stdout is not None
                    while True:
                        raw_line = await proc.stdout.readline()
                        if not raw_line:
                            break
                        line = raw_line.decode("utf-8", errors="replace").strip()
                        if not line:
                            continue
                        tail_lines.append(line)
                        if len(tail_lines) > 40:
                            del tail_lines[0]
                        if line.startswith(("render ", "[tela:perf]", "clip ", "tela:", "schedule ", "dit_stream ")):
                            logger.info(f"[tela] {line}")
                        upd = parse_tela_progress_line(line, eff_steps)
                        if upd:
                            last_phase = upd["phase"]
                            last_step = int(upd["step"])
                            await _emit(
                                "generating",
                                phase=last_phase,
                                step=last_step,
                                total_steps=int(upd["total_steps"]),
                            )
                    return await proc.wait()

                rc = await asyncio.wait_for(_drain(), timeout=timeout_s)
            except asyncio.CancelledError:
                try:
                    proc.terminate()
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except Exception:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                raise
            except asyncio.TimeoutError:
                try:
                    proc.kill()
                except Exception:
                    pass
                raise RuntimeError(f"tela render timed out after {int(timeout_s)}s")
            finally:
                hb_task.cancel()
                try:
                    await hb_task
                except asyncio.CancelledError:
                    pass

            if rc != 0 or not os.path.isfile(out_mp4) or os.path.getsize(out_mp4) < 1024:
                err_tail = " | ".join(tail_lines[-8:])
                raise RuntimeError(f"tela render failed (rc={rc}): {err_tail[:400]}")

            with open(out_mp4, "rb") as vf:
                mp4_bytes = vf.read()

            elapsed = round(time.time() - t_start, 2)
            _LAST_TELA_RENDER_TIME = elapsed
            logger.info(
                f"[tela] Completed {meta['mode']} in {elapsed}s "
                f"({len(mp4_bytes) / (1024 * 1024):.2f} MB)"
            )

            cover_jpg = None
            if extract_cover_fn is not None:
                cover_jpg = await asyncio.to_thread(extract_cover_fn, mp4_bytes)

            return mp4_bytes, out_name, cover_jpg
