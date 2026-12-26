"""
Zero-bleed multi-character LoRA compositing utilities for Direct Creative Studio (Krea 2).

When 2+ character LoRAs are selected together in Krea 2 txt2img, global LoRA stacking
bleeds facial traits (scars, gender structure, eye contours) across all subjects.
This module provides:
  1. Stage-1 base prompt sanitization (keeps scene/outfits/poses, strips opaque trigger tokens).
  2. Optimal face-to-character assignment using:
     - explicit spatial cues & prompt mention order,
     - InsightFace gender lock (M/F),
     - hair-tone sampling directly above each detected face bbox.
  3. Soft feathered inner-face elliptical mask generation (strictly inside hair & above chokers).
  4. Per-character focused face-pass prompt & anti-bleed negative prompt generation.
  5. Strict alpha-mask compositing and full multi-resource PNG ComfyUI metadata embedding
     (so CivitAI publishing automatically links Krea 2 + StrataRing + every character LoRA).
"""
from __future__ import annotations

import colorsys
import io
import itertools
import json
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps
from PIL.PngImagePlugin import PngInfo


_UTILITY_OR_STYLE_LORA_HINTS = (
    "nsfw",
    "identity_edit",
    "identity-edit",
    "detail_slider",
    "detail-slider",
    "add-detail",
    "add_detail",
    "turbo",
    "lighting",
    "dramatic",
    "cinematic",
    "film",
    "grain",
    "style",
    "semireal",
    "anime",
    "pixar",
    "comic",
    "midjourney",
    "pinup",
    "technicolor",
    "realism",
    "famegrid",
    "parasyte",
    "dr34ml4y",
    "dr34mjob",
)

_MALE_WORD_RE = re.compile(
    r"\b(man|male|boy|gentleman|guy|husband|father|brother|king|prince|knight|witcher|"
    r"bearded|beard|stubble|mustache|moustache|rugged\s+man|geralt|geraltw3|jason|dante|"
    r"arthur|leon|johnny|v\s+male|мужчина|парень|ведьмак|геральт|борода|бородатый)\b",
    re.IGNORECASE,
)
_FEMALE_WORD_RE = re.compile(
    r"\b(woman|female|girl|lady|wife|mother|sister|queen|princess|sorceress|witch|actress|"
    r"dress|gown|skirt|bodice|choker|lipstick|braid|yennefer|yenn|yennw3|ciri|ciriw3|triss|"
    r"trissw3|lucia|luciagta6|luna|maddie|kate|ada|domi|june|frieren|makima|lucy|asuka|"
    r"женщина|девушка|чародейка|йеннифэр|йен|цири|трисс|люсия|лусия|платье)\b",
    re.IGNORECASE,
)

_HAIR_DARK_RE = re.compile(
    r"\b(raven|black\s+hair|jet[- ]black|obsidian|espresso[- ]brown|dark\s+brown\s+hair|"
    r"dark\s+hair|brunette|raven[- ]haired|черн\w*\s+волос|тёмн\w*\s+волос|брюнетк)\b",
    re.IGNORECASE,
)
_HAIR_RED_RE = re.compile(
    r"\b(auburn|redhead|red[- ]haired|red\s+hair|chestnut[- ]red|copper\s+hair|ginger|"
    r"crimson\s+hair|fiery\s+red|рыж\w*|медн\w*\s+волос)\b",
    re.IGNORECASE,
)
_HAIR_LIGHT_RE = re.compile(
    r"\b(white\s+hair|white[- ]haired|silver\s+hair|silver[- ]haired|ashy[- ]?blonde|"
    r"ashen[- ]?blonde|ash\s+blonde|platinum\s+blonde|blonde|blond|pale\s+grey\s+hair|"
    r"седы\w*|бел\w*\s+волос|пепельн\w*|блондин)\b",
    re.IGNORECASE,
)

_SCAR_MENTION_RE = re.compile(r"\b(scar|scarred|scars|шрам)\b", re.IGNORECASE)

_SPATIAL_CUES: Tuple[Tuple[re.Pattern[str], float], ...] = (
    (re.compile(r"\b(far\s+left|leftmost|крайн\w*\s+слева)\b", re.IGNORECASE), 0.05),
    (re.compile(r"\b(on\s+the\s+left|to\s+the\s+left|left\s+side|left|слева)\b", re.IGNORECASE), 0.18),
    (re.compile(r"\b(second\s+from\s+(?:the\s+)?left|center[- ]left|левее\s+центра)\b", re.IGNORECASE), 0.36),
    (re.compile(r"\b(in\s+the\s+center|in\s+the\s+middle|center|middle|between\s+them|в\s+центре|посередине)\b", re.IGNORECASE), 0.50),
    (re.compile(r"\b(second\s+from\s+(?:the\s+)?right|center[- ]right|правее\s+центра)\b", re.IGNORECASE), 0.64),
    (re.compile(r"\b(on\s+the\s+right|to\s+the\s+right|right\s+side|right|справа)\b", re.IGNORECASE), 0.82),
    (re.compile(r"\b(far\s+right|rightmost|крайн\w*\s+справа)\b", re.IGNORECASE), 0.95),
)

_LIGHTING_TAIL_RE = re.compile(
    r"\b(35mm|50mm|85mm|lens|kodak|film\s+grain|candlelit|candlelight|fireplace|hearth|"
    r"golden\s+hour|sunset|sunlight|daylight|twilight|neon|bokeh|cinematic|cinema|"
    r"photorealistic|lighting|shadows|warm\s+glow|natural\s+light|tavern|vineyard|hall)\b",
    re.IGNORECASE,
)


def is_utility_or_style_lora_filename(filename: str) -> bool:
    low = str(filename or "").strip().lower()
    if not low:
        return True
    return any(h in low for h in _UTILITY_OR_STYLE_LORA_HINTS)


def _extract_primary_trigger_token(trigger: str) -> str:
    """Returns the leading trigger token (e.g. 'geraltw3' from 'geraltw3, white hair...')."""
    if not trigger:
        return ""
    first = trigger.split(",", 1)[0].strip()
    if not first:
        return ""
    if len(first.split()) <= 2:
        return first
    return ""


def _character_search_aliases(char_info: Dict[str, Any]) -> List[str]:
    """Builds case-insensitive search tokens that can refer to this character in a user prompt."""
    aliases: List[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        t = str(tok or "").strip(" ,.;:()[]{}\"'")
        if len(t) >= 3 and t.lower() not in seen:
            seen.add(t.lower())
            aliases.append(t)

    trig = str(char_info.get("trigger") or "").strip()
    lead = _extract_primary_trigger_token(trig)
    if lead:
        _add(lead)
        # Strip trailing ecosystem/game suffixes like 'w3', 'gta6', '_krea2'
        stripped = re.sub(r"(w3|gta6|krea2|_v\d+)$", "", lead, flags=re.IGNORECASE).strip("_- ")
        if len(stripped) >= 3:
            _add(stripped)

    name = str(char_info.get("name") or "").strip()
    if name:
        clean_name = re.sub(r"\([^)]*\)", "", name).split(" - ")[0].strip()
        _add(clean_name)
        first_word = clean_name.split()[0] if clean_name.split() else ""
        if len(first_word) >= 3 and first_word.lower() not in {"the", "a", "an", "krea", "lora"}:
            _add(first_word)

    cid = str(char_info.get("id") or "").strip()
    if cid and not cid.lower().startswith("civitai_"):
        _add(cid)

    # Common short nicknames
    low_all = " ".join(aliases).lower()
    if "yennefer" in low_all or "yenn" in low_all:
        _add("yenn")
        _add("yennefer")
        _add("йеннифэр")
        _add("йен")
    if "geralt" in low_all:
        _add("геральт")
    if "ciri" in low_all:
        _add("цири")
    if "triss" in low_all:
        _add("трисс")
    if "lucia" in low_all:
        _add("люсия")
        _add("лусия")

    return aliases


def _split_prompt_clauses(text: str) -> List[str]:
    """Splits a descriptive scene prompt into sentence/semicolon/clause fragments."""
    if not text:
        return []
    raw_parts = re.split(r"(?:\n+|[.;]+|,\s+(?=(?:on\s+the\s+|far\s+|in\s+the\s+|beside\s+|next\s+to\s+|while\s+|and\s+(?:on\s+the\s+|far\s+|in\s+the\s+))))", text)
    return [p.strip(" ,.;") for p in raw_parts if p and p.strip(" ,.;")]


def extract_character_clause(
    full_prompt: str,
    char_info: Dict[str, Any],
    all_chars: Sequence[Dict[str, Any]],
) -> str:
    """
    Extracts the local clause in `full_prompt` that describes `char_info`,
    avoiding clauses belonging exclusively to other characters.
    """
    aliases = _character_search_aliases(char_info)
    if not full_prompt or not aliases:
        return ""

    other_aliases: List[str] = []
    for other in all_chars:
        if other is char_info or other.get("lora") == char_info.get("lora"):
            continue
        other_aliases.extend(_character_search_aliases(other))

    alias_re = re.compile(r"\b(?:" + "|".join(re.escape(a) for a in aliases) + r")\b", re.IGNORECASE)
    other_re = (
        re.compile(r"\b(?:" + "|".join(re.escape(a) for a in other_aliases) + r")\b", re.IGNORECASE)
        if other_aliases
        else None
    )

    clauses = _split_prompt_clauses(full_prompt)
    matched: List[str] = []
    for cl in clauses:
        if alias_re.search(cl):
            if other_re and other_re.search(cl):
                # Narrow down to sub-phrase around this character's alias if multiple chars share one sentence
                sub_parts = [s.strip() for s in re.split(r",\s+|\band\b", cl) if s.strip()]
                local_subs = [s for s in sub_parts if alias_re.search(s) or not other_re.search(s)]
                # Take the slice starting at the first alias hit up to the first other-alias hit
                kept: List[str] = []
                started = False
                for sp in sub_parts:
                    if alias_re.search(sp):
                        started = True
                        kept.append(sp)
                    elif started:
                        if other_re.search(sp):
                            break
                        kept.append(sp)
                if kept:
                    matched.append(", ".join(kept))
                elif local_subs:
                    matched.append(local_subs[0])
            else:
                matched.append(cl)
    return ", ".join(matched).strip(" ,.")


def infer_character_gender(char_info: Dict[str, Any], local_clause: str = "") -> Optional[str]:
    """Infers 'M', 'F', or None from character metadata and local prompt clause."""
    explicit = str(char_info.get("gender") or "").strip().upper()
    if explicit in ("M", "F"):
        return explicit

    blob = " ".join(
        str(x or "")
        for x in (
            char_info.get("name"),
            char_info.get("id"),
            char_info.get("trigger"),
            char_info.get("description"),
            local_clause,
        )
    )
    m_hits = len(_MALE_WORD_RE.findall(blob))
    f_hits = len(_FEMALE_WORD_RE.findall(blob))
    if m_hits > f_hits:
        return "M"
    if f_hits > m_hits:
        return "F"
    return None


def infer_character_hair_tone(char_info: Dict[str, Any], local_clause: str = "") -> Optional[str]:
    """Infers coarse hair tone ('dark', 'red', 'light', or None) from metadata/clause."""
    blob = " ".join(
        str(x or "")
        for x in (
            local_clause,
            char_info.get("trigger"),
            char_info.get("description"),
            char_info.get("name"),
        )
    )
    # Check local clause first (user prompt overrides default metadata), then metadata
    for text in (local_clause, blob):
        if not text:
            continue
        if _HAIR_RED_RE.search(text):
            return "red"
        if _HAIR_LIGHT_RE.search(text):
            return "light"
        if _HAIR_DARK_RE.search(text):
            return "dark"
    return None


def sample_face_hair_tone(pil_rgb: Image.Image, bbox: Sequence[int]) -> Optional[str]:
    """
    Samples the hair crown strip directly above a detected face bbox and classifies
    coarse hair tone into 'dark', 'red', 'light', or None.
    """
    try:
        w, h = pil_rgb.size
        x1, y1, x2, y2 = [int(v) for v in bbox]
        bw = max(1, x2 - x1)
        bh = max(1, y2 - y1)
        # Crown region above forehead (plus small upper-side temples)
        hx1 = max(0, int(x1 - bw * 0.08))
        hx2 = min(w, int(x2 + bw * 0.08))
        hy1 = max(0, int(y1 - bh * 0.45))
        hy2 = min(h, int(y1 + bh * 0.06))
        if hx2 - hx1 < 8 or hy2 - hy1 < 6:
            return None

        crop = np.asarray(pil_rgb.crop((hx1, hy1, hx2, hy2)), dtype=np.float32) / 255.0
        # Use central 70% horizontally to avoid distant background edges
        cw = crop.shape[1]
        margin = int(cw * 0.15)
        if cw - 2 * margin >= 4:
            crop = crop[:, margin : cw - margin, :]

        pixels = crop.reshape(-1, 3)
        if pixels.shape[0] < 16:
            return None

        # Subsample for speed
        if pixels.shape[0] > 400:
            step = max(1, pixels.shape[0] // 400)
            pixels = pixels[::step]

        hsv = np.array([colorsys.rgb_to_hsv(float(r), float(g), float(b)) for r, g, b in pixels])
        hues = hsv[:, 0]  # 0..1 (red/orange/auburn is < 0.095 or > 0.93)
        sats = hsv[:, 1]
        vals = hsv[:, 2]

        med_v = float(np.median(vals))
        med_s = float(np.median(sats))

        # Auburn / ginger / red hair: warm red-orange hue with real chroma and mid brightness
        warm_red_mask = ((hues < 0.088) | (hues > 0.93)) & (sats > 0.34) & (vals > 0.14) & (vals < 0.85)
        red_ratio = float(np.mean(warm_red_mask))

        # Check R/B dominance for warm copper/auburn under candlelit scenes
        r_ch, g_ch, b_ch = pixels[:, 0], pixels[:, 1], pixels[:, 2]
        copper_mask = (r_ch > g_ch * 1.28) & (r_ch > b_ch * 1.65) & (r_ch > 0.22)
        copper_ratio = float(np.mean(copper_mask))

        if med_v < 0.22 and copper_ratio < 0.35:
            return "dark"
        if red_ratio >= 0.32 and copper_ratio >= 0.30:
            return "red"
        if med_v >= 0.56 and (med_s < 0.36 or (med_v >= 0.68 and med_s < 0.45)):
            return "light"
        if med_v < 0.34:
            return "dark"
        return None
    except Exception:
        return None


def _character_expected_x(
    full_prompt: str,
    char_info: Dict[str, Any],
    idx: int,
    total_chars: int,
    local_clause: str,
) -> float:
    """
    Computes expected normalized horizontal position [0..1] for `char_info`
    from explicit spatial words ('on the left', 'in the center', 'on the right')
    or prompt mention order, falling back to selection order.
    """
    # 1. Explicit spatial cue inside local clause
    if local_clause:
        for pat, pos_val in _SPATIAL_CUES:
            if pat.search(local_clause):
                return pos_val

    # 2. Spatial cue immediately preceding or following the first alias in full_prompt
    aliases = _character_search_aliases(char_info)
    if full_prompt and aliases:
        alias_re = re.compile(r"\b(?:" + "|".join(re.escape(a) for a in aliases) + r")\b", re.IGNORECASE)
        m = alias_re.search(full_prompt)
        if m:
            win_start = max(0, m.start() - 42)
            win_end = min(len(full_prompt), m.end() + 42)
            window = full_prompt[win_start:win_end]
            for pat, pos_val in _SPATIAL_CUES:
                if pat.search(window):
                    return pos_val

    # 3. Fallback to evenly spaced position along [0.15 .. 0.85]
    if total_chars <= 1:
        return 0.5
    return 0.15 + 0.70 * (idx / float(total_chars - 1))


def _prompt_mention_order_index(full_prompt: str, char_info: Dict[str, Any], fallback_idx: int) -> Tuple[int, int]:
    """Returns sort key (char_offset_in_prompt, fallback_idx) for prompt-order tie breaking."""
    aliases = _character_search_aliases(char_info)
    if full_prompt and aliases:
        alias_re = re.compile(r"\b(?:" + "|".join(re.escape(a) for a in aliases) + r")\b", re.IGNORECASE)
        m = alias_re.search(full_prompt)
        if m:
            return (m.start(), fallback_idx)
    return (10**9, fallback_idx)


def build_stage1_base_prompt(
    positive_text: str,
    char_loras: Sequence[Dict[str, Any]],
) -> str:
    """
    Prepares the Stage-1 base composition prompt (rendered with NO character LoRAs stacked).
    Strips opaque single-word trigger tokens (like 'geraltw3', 'yennw3') so the base model
    doesn't hallucinate artifacts on unknown tokens, while preserving all natural-language
    scene, pose, hair, and outfit descriptions.
    """
    base = str(positive_text or "").strip()
    for ch in char_loras:
        lead = _extract_primary_trigger_token(str(ch.get("trigger") or ""))
        if lead and (any(c.isdigit() for c in lead) or "_" in lead or len(lead) <= 10):
            # Only strip opaque tokens (e.g. geraltw3, yennw3, ciriw3, trissw3, luciagta6, Lun4),
            # keeping ordinary English/character names if they carry visual meaning.
            if any(c.isdigit() for c in lead) or "_" in lead:
                base = re.sub(rf"(?i)\b{re.escape(lead)}\b\s*,?\s*", "", base)

    base = re.sub(r"\s*,\s*,+", ", ", base).strip(" ,")

    # If the prompt became very short (e.g. user wrote only trigger words + setting),
    # append non-trigger descriptive hints from each character so Stage 1 frames the right people.
    if len(base.split()) < 10:
        hints = []
        for ch in char_loras:
            desc = str(ch.get("description") or "").strip()
            name = str(ch.get("name") or "").strip()
            if desc:
                hints.append(desc)
            elif name:
                hints.append(name)
        if hints:
            base = f"{base}, " + ", ".join(hints) if base else ", ".join(hints)

    return base


def prepare_ref_image_for_inpaint(
    ref_bytes: bytes,
    max_side: int = 1280,
    min_side: int = 512,
) -> Image.Image:
    """
    Decodes a reference photo with EXIF orientation applied and resizes it cleanly
    to multiples of 16 (required by Krea 2 VAE) while preserving aspect ratio.
    """
    with Image.open(io.BytesIO(ref_bytes)) as raw_im:
        im = ImageOps.exif_transpose(raw_im).convert("RGB")
        w, h = im.size
        longest = max(w, h)
        scale = 1.0
        if longest > max_side:
            scale = max_side / float(longest)
        elif longest < min_side and longest > 0:
            scale = min_side / float(longest)
        new_w = max(64, int(round((w * scale) / 16.0)) * 16)
        new_h = max(64, int(round((h * scale) / 16.0)) * 16)
        if (new_w, new_h) != (w, h):
            im = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
        return im


def match_faces_to_characters(
    faces: Sequence[Dict[str, Any]],
    char_loras: Sequence[Dict[str, Any]],
    full_prompt: str,
    pil_rgb: Optional[Image.Image] = None,
    ignore_hair_tone: bool = False,
) -> List[Tuple[Dict[str, Any], Dict[str, Any], str]]:
    """
    Matches detected foreground faces to requested character LoRAs using optimal bipartite
    assignment over spatial cues, prompt order, InsightFace gender, and hair tone.

    Returns a list of `(face_dict, char_lora_dict, local_clause)` sorted left-to-right by face x_center.
    """
    if not faces or not char_loras:
        return []

    # Keep up to max(len(char_loras), 6) largest faces so gender matching can pick
    # the right foreground person even when a larger opposite-gender face is present.
    selected_faces = list(faces)
    max_candidates = max(len(char_loras), 6)
    if len(selected_faces) > max_candidates:
        selected_faces.sort(key=lambda f: (float(f.get("area", 0)), float(f.get("score", 0))), reverse=True)
        selected_faces = selected_faces[:max_candidates]
    selected_faces.sort(key=lambda f: float(f.get("x_center", 0.0)))

    # Order characters by prompt mention order when mentioned, preserving selection order otherwise
    indexed_chars = list(enumerate(char_loras))
    ordered_chars = [
        ch
        for _, ch in sorted(
            indexed_chars,
            key=lambda pair: _prompt_mention_order_index(full_prompt, pair[1], pair[0]),
        )
    ]

    n_chars = len(ordered_chars)
    char_meta: List[Dict[str, Any]] = []
    for idx, ch in enumerate(ordered_chars):
        local_clause = extract_character_clause(full_prompt, ch, ordered_chars)
        char_meta.append({
            "char": ch,
            "clause": local_clause,
            "gender": infer_character_gender(ch, local_clause),
            "hair": infer_character_hair_tone(ch, local_clause),
            "expected_x": _character_expected_x(full_prompt, ch, idx, n_chars, local_clause),
        })

    max_area = max((float(f.get("area", 0) or 0) for f in selected_faces), default=1.0) or 1.0
    face_meta: List[Dict[str, Any]] = []
    for f in selected_faces:
        img_w = float(f.get("img_width") or (pil_rgb.size[0] if pil_rgb is not None else 1024))
        norm_x = max(0.0, min(1.0, float(f.get("x_center", 0.0)) / max(1.0, img_w)))
        hair_obs = None if ignore_hair_tone else f.get("hair_tone")
        if not ignore_hair_tone and hair_obs is None and pil_rgb is not None and f.get("bbox"):
            hair_obs = sample_face_hair_tone(pil_rgb, f["bbox"])
        face_meta.append({
            "face": f,
            "norm_x": norm_x,
            "gender": f.get("gender"),
            "hair": hair_obs,
            "area_ratio": float(f.get("area", 0) or 0) / max_area,
        })

    k = min(len(face_meta), len(char_meta))

    def _pair_cost(fi: int, ci: int) -> float:
        fm = face_meta[fi]
        cm = char_meta[ci]
        cost = abs(fm["norm_x"] - cm["expected_x"]) * 12.0
        # Mild preference for larger foreground faces when more faces than characters exist
        if len(face_meta) > len(char_meta):
            cost -= fm["area_ratio"] * 4.0

        fg = fm["gender"]
        cg = cm["gender"]
        if fg and cg:
            if fg != cg:
                cost += 100.0
            else:
                cost -= 6.0

        if not ignore_hair_tone:
            fh = fm["hair"]
            ch_h = cm["hair"]
            if fh and ch_h:
                if fh == ch_h:
                    cost -= 18.0
                else:
                    cost += 9.0

        return cost

    # Exact optimal assignment (N <= 6 -> at most 720 permutations, < 0.2ms)
    best_cost = float("inf")
    best_pairs: List[Tuple[int, int]] = []

    if len(face_meta) <= len(char_meta):
        for char_perm in itertools.permutations(range(len(char_meta)), k):
            c = sum(_pair_cost(fi, char_perm[fi]) for fi in range(k))
            if c < best_cost:
                best_cost = c
                best_pairs = [(fi, char_perm[fi]) for fi in range(k)]
    else:
        for face_perm in itertools.permutations(range(len(face_meta)), k):
            c = sum(_pair_cost(face_perm[ci], ci) for ci in range(k))
            if c < best_cost:
                best_cost = c
                best_pairs = [(face_perm[ci], ci) for ci in range(k)]

    best_pairs.sort(key=lambda pair: face_meta[pair[0]]["norm_x"])
    return [
        (face_meta[fi]["face"], char_meta[ci]["char"], char_meta[ci]["clause"])
        for fi, ci in best_pairs
    ]


def build_face_inpaint_mask(
    img_w: int,
    img_h: int,
    bbox: Sequence[int],
    x_pad_ratio: float = 0.20,
    y_top_pad_ratio: float = 0.24,
    y_bot_pad_ratio: float = 0.18,
) -> Tuple[Image.Image, bytes]:
    """
    Creates a tightly framed, softly feathered elliptical face mask (mode 'L') + PNG bytes.
    Stays inside hair boundaries and above neck/chokers to avoid hair-halo or double-choker artifacts.
    """
    x1, y1, x2, y2 = [int(v) for v in bbox]
    bw = max(16, x2 - x1)
    bh = max(16, y2 - y1)

    ex1 = max(0, int(round(x1 - bw * x_pad_ratio)))
    ex2 = min(img_w, int(round(x2 + bw * x_pad_ratio)))
    ey1 = max(0, int(round(y1 - bh * y_top_pad_ratio)))
    ey2 = min(img_h, int(round(y2 + bh * y_bot_pad_ratio)))

    feather = max(8, min(20, int(round(min(bw, bh) * 0.11))))
    mask = Image.new("L", (img_w, img_h), 0)
    draw = ImageDraw.Draw(mask)
    draw.ellipse((ex1, ey1, ex2, ey2), fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(radius=feather))

    # ComfyUI LoadImageMask(channel="red") reads an RGB/L PNG cleanly
    buf = io.BytesIO()
    mask.convert("RGB").save(buf, format="PNG")
    return mask, buf.getvalue()


def _extract_lighting_style_tail(full_prompt: str) -> str:
    """Extracts lighting/camera/film-grain fragments from the scene prompt for consistent relighting."""
    if not full_prompt:
        return ""
    fragments = [f.strip() for f in full_prompt.split(",") if f.strip()]
    kept = [f for f in fragments if _LIGHTING_TAIL_RE.search(f)]
    if not kept:
        return "natural cinematic lighting, 35mm film grain, realistic skin pores"
    return ", ".join(kept[:6])


def build_face_pass_prompt(
    char_info: Dict[str, Any],
    full_prompt: str,
    local_clause: str,
    all_chars: Sequence[Dict[str, Any]],
) -> str:
    """
    Builds a focused per-character face-refinement prompt containing ONLY this character's
    trigger word + local appearance details + scene lighting tail (zero other-character mentions).
    """
    parts: List[str] = []
    trig = str(char_info.get("trigger") or "").strip()
    if trig:
        parts.append(trig)

    parts.append("photorealistic 35mm cinema portrait face detail")

    # Strip any accidental trigger words of OTHER characters from local_clause
    clean_clause = local_clause.strip(" ,.")
    if clean_clause:
        for other in all_chars:
            if other is char_info or other.get("lora") == char_info.get("lora"):
                continue
            otrig = _extract_primary_trigger_token(str(other.get("trigger") or ""))
            if otrig:
                clean_clause = re.sub(rf"(?i)\b{re.escape(otrig)}\b\s*,?\s*", "", clean_clause)
        if clean_clause:
            parts.append(clean_clause)
    elif char_info.get("description"):
        parts.append(str(char_info["description"]).strip(" ,."))

    tail = _extract_lighting_style_tail(full_prompt)
    if tail:
        parts.append(tail)

    joined = ", ".join(p for p in parts if p)
    return re.sub(r"\s*,\s*,+", ", ", joined).strip(" ,")


def build_face_pass_negative(
    base_negative: str,
    char_info: Dict[str, Any],
    face_prompt: str,
) -> str:
    """Adds anti-bleed negative tokens tailored to this character."""
    extras: List[str] = []
    combined_pos = f"{face_prompt} {char_info.get('trigger', '')} {char_info.get('description', '')}"
    if not _SCAR_MENTION_RE.search(combined_pos):
        extras.append("facial scar, cheek scar, brow scar, forehead scar")
    gender = infer_character_gender(char_info, face_prompt)
    if gender == "F":
        extras.append("beard, stubble, masculine jaw, mustache")
    extras.append("double chin, double choker, shifted head, ghosting, seam, mismatched lighting")
    prefix = ", ".join(extras)
    return f"{prefix}, {base_negative}" if base_negative else prefix


def _rgb_to_lab(rgb_u8: np.ndarray) -> np.ndarray:
    """Exact sRGB (uint8) -> CIE Lab (float32: L in [0,100], a/b in ~[-128,127], D65)."""
    srgb = rgb_u8.astype(np.float32) / 255.0
    lin = np.where(srgb <= 0.04045, srgb / 12.92, ((srgb + 0.055) / 1.055) ** 2.4)
    r, g, b = lin[:, :, 0], lin[:, :, 1], lin[:, :, 2]
    x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.00000
    z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    eps = 216.0 / 24389.0
    kap = 24389.0 / 27.0
    fx = np.where(x > eps, np.cbrt(np.maximum(x, 0.0)), (kap * x + 16.0) / 116.0)
    fy = np.where(y > eps, np.cbrt(np.maximum(y, 0.0)), (kap * y + 16.0) / 116.0)
    fz = np.where(z > eps, np.cbrt(np.maximum(z, 0.0)), (kap * z + 16.0) / 116.0)

    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    b_ch = 200.0 * (fy - fz)
    return np.stack([L, a, b_ch], axis=-1)


def _lab_to_rgb(lab: np.ndarray) -> np.ndarray:
    """Exact CIE Lab (float32, D65) -> sRGB (uint8)."""
    L, a, b_ch = lab[:, :, 0], lab[:, :, 1], lab[:, :, 2]
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b_ch / 200.0

    eps = 216.0 / 24389.0
    kap = 24389.0 / 27.0
    x = np.where(fx ** 3 > eps, fx ** 3, (116.0 * fx - 16.0) / kap) * 0.95047
    y = np.where(L > kap * eps, ((L + 16.0) / 116.0) ** 3, L / kap) * 1.00000
    z = np.where(fz ** 3 > eps, fz ** 3, (116.0 * fz - 16.0) / kap) * 1.08883

    r = 3.2404542 * x - 1.5371385 * y - 0.4985314 * z
    g = -0.9692660 * x + 1.8760108 * y + 0.0415560 * z
    b = 0.0556434 * x - 0.2040259 * y + 1.0572252 * z
    lin = np.clip(np.stack([r, g, b], axis=-1), 0.0, 1.0)
    srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * (lin ** (1.0 / 2.4)) - 0.055)
    return np.clip(np.round(srgb * 255.0), 0, 255).astype(np.uint8)


def harmonize_white_balance_lab(
    base_pil: Image.Image,
    inpainted_pil: Image.Image,
    target_bbox: Sequence[int],
    *,
    chroma_strength: float = 0.78,
    luma_strength: float = 0.35,
    max_luma_shift: float = 8.0,
    max_a_shift: float = 8.0,
    max_b_shift: float = 14.0,
) -> Image.Image:
    """
    Lightroom-style Temp/Tint + gentle exposure harmonization in CIE Lab.

    Eliminates cross-LoRA lighting / color-temperature drift (e.g. a golden-hour biased
    character LoRA inpainted into a 5500K daylight scene) by matching the inner-face
    median `(L*, a*, b*)` of `inpainted_pil` to the character's OWN Pass-1 placeholder in
    `base_pil` at `target_bbox`. Matching against the target's own Pass-1 slot preserves
    authentic cross-ethnicity skin tones while locking ambient white balance to the scene.
    """
    try:
        base_rgb = np.asarray(base_pil.convert("RGB"), dtype=np.uint8)
        inp_rgb = np.asarray(inpainted_pil.convert("RGB"), dtype=np.uint8)
        if base_rgb.shape != inp_rgb.shape:
            return inpainted_pil
        h, w = base_rgb.shape[:2]
        x1, y1, x2, y2 = [int(v) for v in target_bbox]
        bw, bh = max(1, x2 - x1), max(1, y2 - y1)
        sx1 = max(0, int(round(x1 + bw * 0.18)))
        sx2 = min(w, int(round(x2 - bw * 0.18)))
        sy1 = max(0, int(round(y1 + bh * 0.18)))
        sy2 = min(h, int(round(y2 - bh * 0.15)))
        if (sx2 - sx1) < 8 or (sy2 - sy1) < 8:
            return inpainted_pil

        base_roi_lab = _rgb_to_lab(base_rgb[sy1:sy2, sx1:sx2])
        inp_lab = _rgb_to_lab(inp_rgb)
        inp_roi_lab = inp_lab[sy1:sy2, sx1:sx2]

        dL = float(np.median(base_roi_lab[:, :, 0]) - np.median(inp_roi_lab[:, :, 0]))
        da = float(np.median(base_roi_lab[:, :, 1]) - np.median(inp_roi_lab[:, :, 1]))
        db = float(np.median(base_roi_lab[:, :, 2]) - np.median(inp_roi_lab[:, :, 2]))

        shift_L = float(np.clip(dL * float(luma_strength), -abs(max_luma_shift), abs(max_luma_shift)))
        shift_a = float(np.clip(da * float(chroma_strength), -abs(max_a_shift), abs(max_a_shift)))
        shift_b = float(np.clip(db * float(chroma_strength), -abs(max_b_shift), abs(max_b_shift)))

        inp_lab[:, :, 0] = np.clip(inp_lab[:, :, 0] + shift_L, 0.0, 100.0)
        inp_lab[:, :, 1] = np.clip(inp_lab[:, :, 1] + shift_a, -128.0, 127.0)
        inp_lab[:, :, 2] = np.clip(inp_lab[:, :, 2] + shift_b, -128.0, 127.0)
        return Image.fromarray(_lab_to_rgb(inp_lab))
    except Exception:
        return inpainted_pil


def composite_inpainted_face(
    working_pil: Image.Image,
    inpainted_bytes: bytes,
    mask_l: Image.Image,
    *,
    harmonize_bbox: Optional[Sequence[int]] = None,
) -> Image.Image:
    """Composites only the masked face region back onto `working_pil` with zero exterior drift."""
    with Image.open(io.BytesIO(inpainted_bytes)) as inp_im:
        inp_rgb = inp_im.convert("RGB")
        if inp_rgb.size != working_pil.size:
            inp_rgb = inp_rgb.resize(working_pil.size, Image.Resampling.LANCZOS)
        if harmonize_bbox is not None:
            inp_rgb = harmonize_white_balance_lab(working_pil, inp_rgb, harmonize_bbox)
        out = working_pil.copy()
        out.paste(inp_rgb, (0, 0), mask_l)
        return out


def prepare_cropped_face_pass(
    working_pil: Image.Image,
    target_bbox: Sequence[int],
    other_bboxes: Sequence[Sequence[int]] = (),
    *,
    crop_scale: float = 3.2,
    target_size: int = 896,
    x_pad_ratio: float = 0.11,
    y_top_pad_ratio: float = 0.14,
    y_bot_pad_ratio: float = 0.08,
    neighbor_blur_radius: int = 42,
) -> Tuple[Tuple[int, int, int, int], bytes, Image.Image, bytes]:
    """
    Prepares a neighbor-blind, scale-matched high-resolution square crop around `target_bbox`
    for isolated DiT face inpainting (eliminating cross-face global self-attention bleed and
    boosting per-face DiT patch density without shifting head pose or scale).

    Returns:
        (crop_box, crop_png_bytes, mask_crop_l, mask_crop_png_bytes)
    """
    w, h = working_pil.size
    x1, y1, x2, y2 = [int(v) for v in target_bbox]
    bw = max(16, x2 - x1)
    bh = max(16, y2 - y1)
    cx = (x1 + x2) / 2.0
    cy = (y1 + y2) / 2.0

    side = int(round(max(bw, bh) * float(crop_scale)))
    side = max(480, min(side, min(w, h)))
    # Ensure square crop fits inside image cleanly (or clamp to min dimension)
    left = int(round(cx - side / 2.0))
    top = int(round(cy - side * 0.46))
    left = max(0, min(left, max(0, w - side)))
    top = max(0, min(top, max(0, h - side)))
    cbox = (left, top, min(w, left + side), min(h, top + side))

    clean_canvas = working_pil.convert("RGB").copy()
    if other_bboxes:
        blurred_canvas = clean_canvas.filter(ImageFilter.GaussianBlur(radius=int(neighbor_blur_radius)))
        for ob in other_bboxes:
            if not ob or len(ob) < 4:
                continue
            ox1, oy1, ox2, oy2 = [int(v) for v in ob]
            obw = max(1, ox2 - ox1)
            obh = max(1, oy2 - oy1)
            bx1 = max(0, int(ox1 - obw * 0.16))
            by1 = max(0, int(oy1 - obh * 0.16))
            bx2 = min(w, int(ox2 + obw * 0.16))
            by2 = min(h, int(oy2 + obh * 0.16))
            # Never blur inside target face bbox
            if bx2 > x1 and bx1 < x2:
                if (ox1 + ox2) > (x1 + x2):
                    bx1 = max(bx1, int(x2 + 6))
                else:
                    bx2 = min(bx2, int(x1 - 6))
            if bx2 > bx1 and by2 > by1:
                nmask = Image.new("L", (w, h), 0)
                ImageDraw.Draw(nmask).ellipse((bx1, by1, bx2, by2), fill=255)
                nmask = nmask.filter(ImageFilter.GaussianBlur(radius=14))
                clean_canvas.paste(blurred_canvas, (0, 0), nmask)

    cw = max(1, cbox[2] - cbox[0])
    ch_px = max(1, cbox[3] - cbox[1])
    # Snap target_size to multiple of 16
    ts = max(512, int(round(int(target_size) / 16.0)) * 16)
    crop_pil = clean_canvas.crop(cbox).resize((ts, ts), Image.Resampling.LANCZOS)

    sx = ts / float(cw)
    sy = ts / float(ch_px)
    local_bbox = [
        int(round((x1 - cbox[0]) * sx)),
        int(round((y1 - cbox[1]) * sy)),
        int(round((x2 - cbox[0]) * sx)),
        int(round((y2 - cbox[1]) * sy)),
    ]
    mask_crop_l, mask_crop_png = build_face_inpaint_mask(
        ts,
        ts,
        local_bbox,
        x_pad_ratio=x_pad_ratio,
        y_top_pad_ratio=y_top_pad_ratio,
        y_bot_pad_ratio=y_bot_pad_ratio,
    )
    cbuf = io.BytesIO()
    crop_pil.save(cbuf, format="PNG")
    return cbox, cbuf.getvalue(), mask_crop_l, mask_crop_png


def composite_cropped_face_pass(
    working_pil: Image.Image,
    inpainted_crop_bytes: bytes,
    crop_box: Tuple[int, int, int, int],
    mask_crop_l: Image.Image,
    *,
    harmonize_bbox: Optional[Sequence[int]] = None,
) -> Image.Image:
    """
    Downsamples the high-res inpainted crop back to `crop_box` and composites only the
    feathered face mask onto `working_pil` with zero drift outside the mask.
    """
    cx1, cy1, cx2, cy2 = [int(v) for v in crop_box]
    cw = max(1, cx2 - cx1)
    ch_px = max(1, cy2 - cy1)
    with Image.open(io.BytesIO(inpainted_crop_bytes)) as inp_im:
        inp_rgb = inp_im.convert("RGB").resize((cw, ch_px), Image.Resampling.LANCZOS)
    mask_back = mask_crop_l.resize((cw, ch_px), Image.Resampling.LANCZOS)
    out = working_pil.copy()
    patch = out.crop((cx1, cy1, cx2, cy2))
    if harmonize_bbox is not None and len(harmonize_bbox) >= 4:
        local_bbox = [
            int(harmonize_bbox[0]) - cx1,
            int(harmonize_bbox[1]) - cy1,
            int(harmonize_bbox[2]) - cx1,
            int(harmonize_bbox[3]) - cy1,
        ]
        inp_rgb = harmonize_white_balance_lab(patch, inp_rgb, local_bbox)
    patch.paste(inp_rgb, (0, 0), mask_back)
    out.paste(patch, (cx1, cy1))
    return out


def _strip_inactive_triggers(text: str, inactive_chars: Sequence[Dict[str, Any]]) -> str:
    """Removes primary trigger tokens of inactive characters so they don't pollute another character's pass."""
    cleaned = str(text or "").strip()
    for ch in inactive_chars:
        lead = _extract_primary_trigger_token(str(ch.get("trigger") or ""))
        if lead:
            cleaned = re.sub(rf"(?i)\b{re.escape(lead)}\b\s*,?\s*", "", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    return re.sub(r"\s*,\s*,+", ", ", cleaned).strip(" ,")


def build_stage1_anchor_prompt(
    full_prompt: str,
    anchor_char: Dict[str, Any],
    all_chars: Sequence[Dict[str, Any]],
) -> str:
    """
    Prepares the Pass-1 prompt for 2-character Neighbor-Blind Half-Canvas mode:
    keeps `anchor_char`'s trigger token intact (so Pass 1 renders 100% native Character A)
    while stripping only the OTHER characters' trigger tokens.
    """
    others = [
        ch for ch in all_chars
        if ch is not anchor_char and ch.get("lora") != anchor_char.get("lora")
    ]
    return _strip_inactive_triggers(full_prompt, others)


def build_half_canvas_target_prompt(
    target_char: Dict[str, Any],
    full_prompt: str,
    target_clause: str,
    all_chars: Sequence[Dict[str, Any]],
) -> str:
    """
    Prepares the Pass-2 prompt for 2-character Neighbor-Blind Half-Canvas mode:
    keeps the full scene context & lighting while ensuring `target_char`'s trigger token
    is present and all OTHER characters' trigger tokens are stripped.
    """
    others = [
        ch for ch in all_chars
        if ch is not target_char and ch.get("lora") != target_char.get("lora")
    ]
    cleaned = _strip_inactive_triggers(full_prompt, others)
    trig = _extract_primary_trigger_token(str(target_char.get("trigger") or ""))
    if trig and not re.search(rf"(?i)\b{re.escape(trig)}\b", cleaned):
        prefix = str(target_char.get("trigger") or trig).strip(" ,.")
        if target_clause:
            cleaned = f"{prefix}, {target_clause.strip(' ,.')}, {cleaned}"
        else:
            cleaned = f"{prefix}, {cleaned}"
    return cleaned


def prepare_half_canvas_regen_pass(
    base_pil: Image.Image,
    frozen_face_bbox: Sequence[int],
    target_face_bbox: Sequence[int],
    *,
    blur_radius: int = 48,
    mask_feather: int = 28,
    min_gap_px: int = 48,
    y_bot_mult: float = 0.90,
) -> Optional[Tuple[bytes, Image.Image, bytes, int]]:
    """
    Prepares Neighbor-Blind Prop-Safe Whole-Head + Hair + Shoulders Regeneration inputs
    for a 2-character side-by-side duo:
      1. Computes a clean split boundary with generous crown clearance strictly in the
         horizontal gap between `frozen_face_bbox` and `target_face_bbox` (supports target
         on EITHER the right or the left).
      2. Builds a softly feathered rounded mask covering the ENTIRE target head, full hair
         crown, jawline, neck, and upper shoulders — stopping cleanly above foreground props
         (cups, mugs, glasses, tables) at `ty2 + tbh * y_bot_mult` so props are never sliced!
      3. Gaussian-blurs ONLY the frozen character's face (`blur_radius`) in the encoded input
         so DiT global self-attention preserves room lighting & color continuity while
         remaining completely blind to the frozen character's facial features.

    Returns `(blurred_input_png_bytes, half_mask_l, half_mask_png_bytes, split_x)`,
    or `None` if the two faces do not have enough horizontal separation for a clean split.
    """
    w, h = base_pil.size
    fx1, fy1, fx2, fy2 = [int(v) for v in frozen_face_bbox]
    tx1, ty1, tx2, ty2 = [int(v) for v in target_face_bbox]
    tbw = max(16, tx2 - tx1)
    tbh = max(16, ty2 - ty1)
    fcx = (fx1 + fx2) / 2.0
    tcx = (tx1 + tx2) / 2.0

    bot_y = min(h, int(round(ty2 + tbh * float(y_bot_mult))))
    r = max(48, int(round(tbw * 0.45)))

    target_on_right = tcx >= fcx
    if target_on_right:
        gap = tx1 - fx2
        if gap < min_gap_px:
            return None
        gap_mid = int(round((fx2 + tx1) / 2.0))
        split_x = max(fx2 + 18, min(gap_mid - 12, tx1 - 24))
        rect = [split_x, -r, w + r, bot_y]
    else:
        gap = fx1 - tx2
        if gap < min_gap_px:
            return None
        gap_mid = int(round((tx2 + fx1) / 2.0))
        split_x = min(fx1 - 18, max(gap_mid + 12, tx2 + 24))
        rect = [-r, -r, split_x, bot_y]

    half_mask_l = Image.new("L", (w, h), 0)
    ImageDraw.Draw(half_mask_l).rounded_rectangle(rect, radius=r, fill=255)
    half_mask_l = half_mask_l.filter(ImageFilter.GaussianBlur(radius=int(mask_feather)))

    # Blur ONLY the frozen character's face on the unmasked side
    blur_pil = base_pil.convert("RGB").copy()
    blurred_full = blur_pil.filter(ImageFilter.GaussianBlur(radius=int(blur_radius)))
    fbw = max(16, fx2 - fx1)
    fbh = max(16, fy2 - fy1)
    fmask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(fmask).ellipse(
        (
            max(0, int(fx1 - fbw * 0.22)),
            max(0, int(fy1 - fbh * 0.22)),
            min(w, int(fx2 + fbw * 0.22)),
            min(h, int(fy2 + fbh * 0.22)),
        ),
        fill=255,
    )
    fmask = fmask.filter(ImageFilter.GaussianBlur(radius=16))
    blur_pil.paste(blurred_full, (0, 0), fmask)

    bbuf = io.BytesIO()
    blur_pil.save(bbuf, format="PNG")
    mbuf = io.BytesIO()
    half_mask_l.convert("RGB").save(mbuf, format="PNG")
    return bbuf.getvalue(), half_mask_l, mbuf.getvalue(), split_x


def embed_multi_char_png_metadata(
    final_pil: Image.Image,
    *,
    unet_model: str,
    clip_model: str,
    clip_type: str,
    vae_model: str,
    positive_text: str,
    negative_text: str,
    seed: int,
    steps: int,
    cfg: float,
    sampler_name: str,
    scheduler: str,
    width: int,
    height: int,
    style_loras: Sequence[Tuple[str, float]],
    applied_char_loras: Sequence[Tuple[str, float]],
    use_strata_ring: bool,
    assignments_summary: Sequence[Dict[str, Any]],
    mode: str = "zero_bleed_face_isolation",
) -> bytes:
    """
    Serializes `final_pil` to PNG bytes with embedded ComfyUI `prompt` JSON graph listing
    the base checkpoint, ALL applied style + character LoRAs, and StrataRingOffload (when used),
    so `_build_civitai_image_meta()` automatically links every resource on CivitAI.
    """
    all_loras: List[Tuple[str, float]] = []
    seen: set[str] = set()
    for lname, lw in list(style_loras) + list(applied_char_loras):
        lk = str(lname or "").strip().lower()
        if lk and lk not in seen:
            seen.add(lk)
            all_loras.append((str(lname).strip(), round(float(lw), 2)))

    graph: Dict[str, Any] = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": unet_model, "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip_model, "type": clip_type}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": vae_model}},
    }

    m_link = ["1", 0]
    c_link = ["2", 0]
    for i, (lname, lw) in enumerate(all_loras):
        nid = str(100 + i)
        graph[nid] = {
            "class_type": "LoraLoader",
            "inputs": {
                "lora_name": lname,
                "strength_model": float(lw),
                "strength_clip": float(lw),
                "model": m_link,
                "clip": c_link,
            },
        }
        m_link = [nid, 0]
        c_link = [nid, 1]

    if use_strata_ring:
        graph["88"] = {
            "class_type": "StrataRingOffload",
            "inputs": {
                "model": m_link,
                "vram_cache_mode": "pure_ring_min_vram",
                "manual_cache_gb": 0.0,
                "vram_headroom_gb": 3.5,
                "free_vram_after_sampling": True,
                "log_stats": True,
            },
        }
        m_link = ["88", 0]

    graph["4"] = {"class_type": "CLIPTextEncode", "inputs": {"text": positive_text, "clip": c_link}}
    graph["5"] = {"class_type": "CLIPTextEncode", "inputs": {"text": negative_text, "clip": c_link}}
    graph["6"] = {"class_type": "EmptySD3LatentImage", "inputs": {"width": int(width), "height": int(height), "batch_size": 1}}
    graph["7"] = {
        "class_type": "KSampler",
        "inputs": {
            "seed": int(seed),
            "steps": int(steps),
            "cfg": float(cfg),
            "sampler_name": sampler_name,
            "scheduler": scheduler,
            "denoise": 1.0,
            "model": m_link,
            "positive": ["4", 0],
            "negative": ["5", 0],
            "latent_image": ["6", 0],
        },
    }
    graph["8"] = {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["3", 0]}}
    graph["9"] = {"class_type": "SaveImage", "inputs": {"filename_prefix": "generated/krea_multi_char", "images": ["8", 0]}}

    pnginfo = PngInfo()
    pnginfo.add_text("prompt", json.dumps(graph, ensure_ascii=False))
    pnginfo.add_text(
        "direct_multi_char",
        json.dumps(
            {
                "mode": mode,
                "assignments": list(assignments_summary),
            },
            ensure_ascii=False,
        ),
    )

    buf = io.BytesIO()
    final_pil.convert("RGB").save(buf, format="PNG", pnginfo=pnginfo)
    return buf.getvalue()
