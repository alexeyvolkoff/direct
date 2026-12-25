"""Direct Photobooth service helpers (presets, privacy-first selfie prep, watermark, quota, cleanup)."""

from __future__ import annotations

import base64
import datetime as _dt
import io
import json
import logging
import os
import random
import re
import threading
from typing import Any

from PIL import Image, ImageDraw, ImageFont, ImageOps

BOOTH_PRESETS_FILE = os.path.join(os.path.dirname(__file__), "booth_presets.json")
MAX_SELFIE_RAW_BYTES = 8 * 1024 * 1024  # 8 MiB decoded safety limit

_presets_cache: dict[str, Any] | None = None
_presets_mtime: float = 0.0
_quota_lock = threading.Lock()
_guest_daily_usage: dict[tuple[str, str], int] = {}


def load_booth_config() -> dict[str, Any]:
    """Load and hot-reload ai/booth_presets.json."""
    global _presets_cache, _presets_mtime
    try:
        st = os.stat(BOOTH_PRESETS_FILE)
        if _presets_cache is not None and st.st_mtime == _presets_mtime:
            return _presets_cache
        with open(BOOTH_PRESETS_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {"version": 1, "daily_guest_limit": 3, "presets": []}
        _presets_cache = data
        _presets_mtime = st.st_mtime
        return data
    except Exception as e:
        logging.warning(f"[Photobooth] Failed to load presets: {e}")
        return {"version": 1, "daily_guest_limit": 3, "presets": []}


def get_public_booth_presets() -> list[dict[str, Any]]:
    """Return UI-safe preset cards (metadata only, no internal prompt internals exposed)."""
    cfg = load_booth_config()
    out: list[dict[str, Any]] = []
    for p in cfg.get("presets") or []:
        if not isinstance(p, dict) or not p.get("id"):
            continue
        out.append({
            "id": str(p["id"]),
            "kind": str(p.get("kind") or "scene"),
            "category": str(p.get("category") or "trending"),
            "emoji": str(p.get("emoji") or "✨"),
            "badge": str(p.get("badge") or ""),
            "preview_url": str(p.get("preview_url") or ""),
            "gradient": str(p.get("gradient") or "linear-gradient(135deg, #312e81, #4f46e5)"),
            "accent": str(p.get("accent") or "#818cf8"),
            "title": str(p.get("title") or p["id"]),
            "subtitle": str(p.get("subtitle") or ""),
            "width": int(p.get("width") or 896),
            "height": int(p.get("height") or 1152),
        })
    return out


def get_mystery_companions() -> list[dict[str, Any]]:
    cfg = load_booth_config()
    return [c for c in (cfg.get("mystery_companions") or []) if isinstance(c, dict) and c.get("id") and c.get("prompt")]


def pick_mystery_companion(
    exclude_id: str | None = None,
    available_loras: set[str] | None = None,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """Randomly pick a surprise companion, avoiding immediate repeats and missing LoRAs."""
    pool = get_mystery_companions()
    if not pool:
        raise ValueError("Mystery companion pool is empty")

    # Filter out LoRA-backed companions only when we know the LoRA isn't installed
    if available_loras is not None:
        filtered = [c for c in pool if not c.get("lora") or str(c.get("lora")) in available_loras]
        if filtered:
            pool = filtered

    ex = str(exclude_id or "").strip().lower()
    if ex and len(pool) > 1:
        no_repeat = [c for c in pool if str(c.get("id") or "").strip().lower() != ex]
        if no_repeat:
            pool = no_repeat

    chooser = rng if rng is not None else random
    return dict(chooser.choice(pool))


_META_CHATTER_RE = re.compile(
    r"(?:please\s+provide|provide\s+the\s+reference|upload\s+(?:a|the|your)\s+(?:photo|image)|"
    r"share\s+your\s+idea|tell\s+me\s+what\s+you|could\s+you\s+(?:provide|share|clarify)|"
    r"i\s+(?:cannot|can't|am\s+unable\s+to)|as\s+an\s+ai|i'm\s+sorry|sorry,\s+i|"
    r"ready\s+to\s+(?:generate|create)|waiting\s+for\s+your)",
    re.IGNORECASE,
)


def _clean_and_validate_enriched_prompt(raw: str) -> str:
    """Clean LLM output and reject meta-chatter / non-prompt replies."""
    text = str(raw or "").strip()
    if not text:
        return ""
    # Extract Image: / Prompt: line if the LLM returned Title/Image format
    m_img = re.search(r"(?:^|\n)\s*(?:image|prompt)\s*:\s*(.+)", text, flags=re.IGNORECASE | re.DOTALL)
    if m_img:
        text = m_img.group(1).strip()
    # Strip markdown fences or surrounding quotes
    text = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", text).strip()
    text = " ".join(text.strip().strip('"').strip("'").split())
    if len(text) < 35:
        return ""
    if _META_CHATTER_RE.search(text):
        return ""
    if text.endswith("?") and len(text) < 180:
        return ""
    return text


def build_enriched_custom_prompt_fallback(user_idea: str) -> str:
    """Deterministic photorealistic Krea 2 Identity Edit enrichment fallback."""
    clean = " ".join(str(user_idea or "").strip().split())[:360]
    if not clean:
        raise ValueError("Please describe your idea first")
    return (
        f"Photorealistic medium-format editorial photograph placing the exact person from the reference photo "
        f"into a completely new environment: {clean}. Replace the original background, setting, wardrobe, and lighting "
        f"entirely to match the new scene while keeping the person's exact facial likeness, natural expression, and "
        f"authentic skin texture, rich atmospheric lighting and environmental depth, crisp 50mm f/1.4 optical realism, "
        f"100% SFW tasteful composition, no text, no watermark"
    )


async def enrich_custom_booth_prompt(ctx: Any, user_idea: str, core_service_mod: Any = None) -> str:
    """Enrich a short user idea (in any language) into a vivid English Krea 2 Identity Edit prompt."""
    clean = " ".join(str(user_idea or "").strip().split())[:360]
    if not clean:
        raise ValueError("Please describe your idea first")
    if core_service_mod is not None and hasattr(core_service_mod, "generate_image_prompt"):
        # IMPORTANT: core_service.generate_image_prompt formats `instruction` using `{prompt}`!
        # Always include `{prompt}` here so the user's idea is never dropped.
        instruction = (
            "You are a photo director for an AI Photobooth. Translate the user's scene idea below to English if needed "
            "and rewrite it into ONE vivid, photorealistic, strictly SFW medium-format photograph prompt (60-90 words) "
            "featuring 'the exact person from the reference photo' placed completely inside the new scene. "
            "Completely replace the original background, setting, pose, wardrobe, and lighting to vividly bring the "
            "user's idea to life with rich environmental details, atmospheric lighting, and 50mm f/1.4 realism. "
            "Never ask questions or request a photo. Output ONLY the final prompt text, no markdown, no quotes, no preamble.\n\n"
            'User scene idea: "{prompt}"'
        )
        try:
            import asyncio
            raw_enriched = await asyncio.wait_for(
                core_service_mod.generate_image_prompt(ctx, instruction, clean, chat="booth"),
                timeout=12.0,
            )
            enriched = _clean_and_validate_enriched_prompt(raw_enriched)
            if enriched:
                if "reference photo" not in enriched.lower():
                    enriched = f"Photorealistic editorial portrait of the exact person from the reference photo, {enriched}"
                logging.info(f"[Photobooth] Custom prompt enriched ({len(enriched)} chars): {enriched[:180]}")
                return enriched[:900]
            logging.warning(f"[Photobooth] Rejected non-prompt LLM response ({str(raw_enriched)[:120]!r}), using deterministic fallback")
        except Exception as e:
            logging.info(f"[Photobooth] LLM prompt enrichment skipped (using instant template): {e}")
    fallback = build_enriched_custom_prompt_fallback(clean)
    logging.info(f"[Photobooth] Using fallback custom prompt ({len(fallback)} chars): {fallback[:180]}")
    return fallback


def get_booth_preset_by_id(preset_id: str) -> dict[str, Any] | None:
    pid = str(preset_id or "").strip().lower()
    if not pid:
        return None
    for p in load_booth_config().get("presets") or []:
        if isinstance(p, dict) and str(p.get("id") or "").strip().lower() == pid:
            return p
    return None


def get_daily_guest_limit() -> int:
    try:
        env_lim = int(os.environ.get("DIRECT_BOOTH_DAILY_LIMIT", "").strip() or 0)
        if env_lim > 0:
            return env_lim
    except Exception:
        pass
    try:
        return max(1, int(load_booth_config().get("daily_guest_limit") or 3))
    except Exception:
        return 3


def _today_utc() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")


def get_booth_quota_status(client_key: str, *, bypass: bool = False) -> dict[str, Any]:
    limit = get_daily_guest_limit()
    if bypass:
        return {"unlimited": True, "used": 0, "limit": limit, "remaining": limit}
    day = _today_utc()
    with _quota_lock:
        used = int(_guest_daily_usage.get((day, client_key), 0))
    return {
        "unlimited": False,
        "used": used,
        "limit": limit,
        "remaining": max(0, limit - used),
    }


def consume_booth_quota(client_key: str, *, bypass: bool = False) -> tuple[bool, dict[str, Any]]:
    """Atomically check and increment daily guest render count."""
    limit = get_daily_guest_limit()
    if bypass:
        return True, {"unlimited": True, "used": 0, "limit": limit, "remaining": limit}
    day = _today_utc()
    with _quota_lock:
        # Opportunistically prune old days
        for k in list(_guest_daily_usage.keys()):
            if k[0] != day:
                _guest_daily_usage.pop(k, None)
        used = int(_guest_daily_usage.get((day, client_key), 0))
        if used >= limit:
            return False, {"unlimited": False, "used": used, "limit": limit, "remaining": 0}
        used += 1
        _guest_daily_usage[(day, client_key)] = used
        return True, {"unlimited": False, "used": used, "limit": limit, "remaining": max(0, limit - used)}


def refund_booth_quota(client_key: str, *, bypass: bool = False) -> None:
    """Refund 1 credit if generation failed before producing an output image."""
    if bypass:
        return
    day = _today_utc()
    with _quota_lock:
        used = int(_guest_daily_usage.get((day, client_key), 0))
        if used > 0:
            _guest_daily_usage[(day, client_key)] = used - 1


def sanitize_and_resize_selfie(selfie_data: str, max_dim: int = 1024) -> tuple[bytes, str]:
    """Decode base64/dataURL selfie, strip EXIF, resize to <= max_dim, and return (png_bytes, data_url)."""
    if not isinstance(selfie_data, str) or not selfie_data.strip():
        raise ValueError("Missing selfie image")
    raw_str = selfie_data.strip()
    if "," in raw_str and raw_str.lower().startswith("data:"):
        raw_str = raw_str.split(",", 1)[1]
    try:
        decoded = base64.b64decode(raw_str, validate=False)
    except Exception as e:
        raise ValueError(f"Invalid base64 selfie: {e}") from e
    if not decoded or len(decoded) > MAX_SELFIE_RAW_BYTES:
        raise ValueError("Selfie image exceeds 8 MB limit")

    try:
        with Image.open(io.BytesIO(decoded)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            w, h = im.size
            if w < 64 or h < 64:
                raise ValueError("Selfie image resolution is too small (minimum 64x64)")
            if max(w, h) > max_dim:
                im.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
            out_buf = io.BytesIO()
            # Fresh PNG save strips all EXIF / GPS / camera metadata
            im.save(out_buf, format="PNG", optimize=True)
            png_bytes = out_buf.getvalue()
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"Unsupported selfie image format: {e}") from e

    b64_clean = base64.b64encode(png_bytes).decode("ascii")
    return png_bytes, f"data:image/png;base64,{b64_clean}"


def _load_watermark_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                pass
    return ImageFont.load_default()


def apply_booth_watermark(img_bytes: bytes, label: str = "imagine.direct") -> bytes:
    """Apply a subtle, tasteful bottom-right corner glass pill watermark."""
    if not img_bytes or not label:
        return img_bytes
    try:
        with Image.open(io.BytesIO(img_bytes)) as base_im:
            base = base_im.convert("RGBA")
            w, h = base.size
            font_size = max(14, min(26, int(min(w, h) * 0.022)))
            font = _load_watermark_font(font_size)

            overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            draw = ImageDraw.Draw(overlay)
            bbox = draw.textbbox((0, 0), label, font=font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]

            pad_x = int(font_size * 0.65)
            pad_y = int(font_size * 0.36)
            margin = max(14, int(min(w, h) * 0.022))

            x2 = w - margin
            y2 = h - margin
            x1 = max(margin, x2 - tw - pad_x * 2)
            y1 = max(margin, y2 - th - pad_y * 2)
            radius = max(8, (y2 - y1) // 2)

            draw.rounded_rectangle(
                [x1, y1, x2, y2],
                radius=radius,
                fill=(15, 18, 28, 132),
                outline=(255, 255, 255, 68),
                width=1,
            )
            draw.text(
                (x1 + pad_x, y1 + pad_y - bbox[1]),
                label,
                font=font,
                fill=(248, 250, 255, 224),
            )
            merged = Image.alpha_composite(base, overlay).convert("RGB")
            out = io.BytesIO()
            merged.save(out, format="PNG", optimize=True)
            return out.getvalue()
    except Exception as e:
        logging.warning(f"[Photobooth] Watermark skipped: {e}")
        return img_bytes


def purge_comfy_input_file(filename: str | None, comfy_output_dir: str | None = None, ref_cache: dict | None = None) -> bool:
    """Immediately delete a temporary uploaded selfie from ComfyUI/input and memory cache."""
    if not filename:
        return False
    base_name = os.path.basename(str(filename))
    removed = False
    if isinstance(ref_cache, dict):
        if ref_cache.pop(filename, None) is not None:
            removed = True
        if ref_cache.pop(base_name, None) is not None:
            removed = True

    if comfy_output_dir:
        comfy_base = os.path.dirname(str(comfy_output_dir).rstrip("/\\"))
        input_path = os.path.join(comfy_base, "input", base_name)
        try:
            if os.path.isfile(input_path):
                os.remove(input_path)
                removed = True
        except Exception as e:
            logging.warning(f"[Photobooth] Failed to purge temp selfie {input_path}: {e}")
    return removed
