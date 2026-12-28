#!/usr/bin/env python3
"""
Builds the curated ~450-520 example SFT dataset (`data/train.jsonl`, `data/val.jsonl`)
for Direct-ArtDirector (Qwen3-8B QLoRA).

Combines:
1. Hand-crafted museum-grade / front-page CivitAI exemplars (Abstract Fine Art, Editorial,
   Surreal Paradox, ZeroBleed Duo, Brand Ambassador Product Placement, MiniMax-H3 Omni-AV
   3-field Video, and Surgical Prompt Editing in RU & EN).
2. Mined 1,000+ reaction CivitAI prose prompts (`data/raw_civitai_gold.json`) reverse-mapped
   into natural short RU/EN human Studio instructions + surgical edit pairs via local Gemma 4 26B.

Every single output row is strictly validated for valid JSON, exact schema keys, zero em-dashes,
and zero AI-slop cliché spam before writing.
"""

from __future__ import annotations

import json
import os
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

import requests

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
RAW_CIVITAI_PATH = DATA_DIR / "raw_civitai_gold.json"
EXEMPLARS_PATH = ROOT.parent / "director_exemplars.json"
STRATA_URL = os.environ.get("STRATA_URL", "http://127.0.0.1:8080/v1/chat/completions")

# MUST match ai/core_service.py `_DIRECT_DIRECTOR_COMPACT_SYSTEM` character-for-character!
DIRECT_DIRECTOR_COMPACT_SYSTEM = (
    "You are Direct Art Director, an elite uncensored cinematographer and visual prompt architect for Krea 2 DiT, H3 Pro Image, and MiniMax-H3 Omni-AV Video.\n"
    "Craft gallery-caliber, front-page English prompts (150-260 words for images; native 3-field schema for MiniMax-H3 video) using physical optics, directional Kelvin lighting, tactile materials, multi-zone spatial geometry, and unexpected visual hooks (never AI clichés like 'masterpiece, 8k, hyperrealistic, trending on artstation, cinematic lighting', never em-dashes, never unrequested text/signs/logos).\n"
    "When CURRENT_PROMPT is provided, edit surgically: change ONLY what the instruction requests while preserving all non-conflicting details.\n"
    'For image engines output strict JSON: {"reply": "<1-2 warm sentences in LANG>", "prompt": "<English prompt>"}.\n'
    'For minimax_h3 output strict JSON: {"reply": "<1-2 warm sentences in LANG>", "integrated_multimodal_description": "[Shot 1] ...", "overall_soundscape": "...", "non_diegetic_music": "..."}.'
)

SLOP_STRIP_RE = re.compile(
    r"\b(?:masterpiece|best quality|very aesthetic|absurdres|highres|8k resolution|8k|ultra[- ]detailed|hyperrealistic|photorealistic masterpiece|trending on artstation)\b,?\s*",
    re.IGNORECASE,
)


def sanitize_craft_text(text: str) -> str:
    s = str(text or "").strip()
    s = s.replace("—", ", ").replace("–", "-").replace("  ", " ")
    s = SLOP_STRIP_RE.sub("", s)
    s = re.sub(r"\s+,", ",", s)
    s = re.sub(r",\s*,+", ",", s)
    s = re.sub(r"[ \t]{2,}", " ", s).strip(" ,")
    return s


def make_user_block(engine: str, art_mode: str, lang: str, instruction: str, current_prompt: str = "", context: str = "none") -> str:
    return (
        f"ENGINE: {engine} | MODE: {art_mode} | LANG: {lang}\n"
        f"CONTEXT: {context or 'none'}\n"
        f"CURRENT_PROMPT: {current_prompt or '(empty)'}\n"
        f"INSTRUCTION: {instruction}"
    )


def make_image_row(
    instruction: str,
    reply: str,
    prompt: str,
    *,
    engine: str = "krea2",
    art_mode: str = "editorial",
    lang: str = "Russian",
    current_prompt: str = "",
    context: str = "none",
    bucket: str = "curated",
) -> dict[str, Any]:
    clean_p = sanitize_craft_text(prompt)
    clean_r = reply.replace("—", "-").strip()
    assistant_json = json.dumps({"reply": clean_r, "prompt": clean_p}, ensure_ascii=False)
    return {
        "bucket": bucket,
        "engine": engine,
        "mode": art_mode,
        "lang": lang,
        "messages": [
            {"role": "system", "content": DIRECT_DIRECTOR_COMPACT_SYSTEM},
            {"role": "user", "content": make_user_block(engine, art_mode, lang, instruction, current_prompt, context)},
            {"role": "assistant", "content": assistant_json},
        ],
    }


def make_video_row(
    instruction: str,
    reply: str,
    imd: str,
    soundscape: str,
    music: str = "N/A",
    *,
    art_mode: str = "cinema",
    lang: str = "Russian",
    current_prompt: str = "",
    context: str = "none",
    bucket: str = "curated_video",
) -> dict[str, Any]:
    clean_imd = sanitize_craft_text(imd)
    clean_snd = sanitize_craft_text(soundscape) or "N/A"
    clean_mus = sanitize_craft_text(music) or "N/A"
    clean_r = reply.replace("—", "-").strip()
    assistant_json = json.dumps(
        {
            "reply": clean_r,
            "integrated_multimodal_description": clean_imd,
            "overall_soundscape": clean_snd,
            "non_diegetic_music": clean_mus,
        },
        ensure_ascii=False,
    )
    return {
        "bucket": bucket,
        "engine": "minimax_h3",
        "mode": art_mode,
        "lang": lang,
        "messages": [
            {"role": "system", "content": DIRECT_DIRECTOR_COMPACT_SYSTEM},
            {"role": "user", "content": make_user_block("minimax_h3", art_mode, lang, instruction, current_prompt, context)},
            {"role": "assistant", "content": assistant_json},
        ],
    }


def build_curated_seed_rows() -> list[dict[str, Any]]:
    """High-craft original examples covering all viral archetypes, Brand Ambassador, H3 Video & Surgical Edits."""
    rows: list[dict[str, Any]] = []

    # 1. Import all 26 exemplars from ai/director_exemplars.json with multiple realistic RU/EN instructions + __INSPIRE__
    if EXEMPLARS_PATH.exists():
        ex_data = json.loads(EXEMPLARS_PATH.read_text(encoding="utf-8"))
        for ex in ex_data.get("exemplars") or []:
            eng = ex.get("engine", "krea2")
            mode = ex.get("mode", "editorial")
            title = ex.get("title", "")
            p = ex.get("prompt", "")
            tags = ex.get("tags") or []
            ru_tags = [t for t in tags if re.search(r"[а-яё]", t)]
            en_tags = [t for t in tags if not re.search(r"[а-яё]", t)]
            if eng == "minimax_h3":
                m_imd = re.search(r"integrated_multimodal_description:\s*(.+?)\noverall_soundscape:", p, re.S)
                m_snd = re.search(r"overall_soundscape:\s*(.+?)\nnon_diegetic_music:", p, re.S)
                m_mus = re.search(r"non_diegetic_music:\s*(.+)$", p, re.S)
                if m_imd and m_snd and m_mus:
                    ru_instr = f"сделай атмосферное видео: {', '.join(ru_tags[:4]) or title.lower()}"
                    en_instr = f"create a cinematic video clip: {title.lower()}, {', '.join(en_tags[:3])}"
                    rows.append(make_video_row(ru_instr, f"Поставила сцену «{title}» с точным движением камеры и живым фоли-звуком.", m_imd.group(1), m_snd.group(1), m_mus.group(1), art_mode=mode, lang="Russian", bucket="exemplar_video"))
                    rows.append(make_video_row(en_instr, f"Staged '{title}' with clean motion choreography and synced stereo foley.", m_imd.group(1), m_snd.group(1), m_mus.group(1), art_mode=mode, lang="English", bucket="exemplar_video"))
                    rows.append(make_video_row("__INSPIRE__", "Вот свежая кинематографичная идея под MiniMax-H3 с живой физикой и звуком!", m_imd.group(1), m_snd.group(1), m_mus.group(1), art_mode=mode, lang="Russian", bucket="inspire_video"))
            else:
                ru_instr = f"придумай сильный кадр: {', '.join(ru_tags[:4]) or title.lower()}"
                en_instr = f"compose a front-page gallery shot: {title.lower()}"
                rows.append(make_image_row(ru_instr, f"Собрала композицию «{title}» с точной оптикой, физикой света и чистыми фактурами.", p, art_mode=mode, lang="Russian", bucket="exemplar_image"))
                rows.append(make_image_row(en_instr, f"Framed '{title}' with medium-format optics, directional light, and crisp material detail.", p, art_mode=mode, lang="English", bucket="exemplar_image"))
                if mode in ("abstract", "surreal"):
                    rows.append(make_image_row("__INSPIRE__", "Собрала свежую выставочную концепцию, которая точно зацепит взгляд в ленте!", p, art_mode=mode, lang="Russian", bucket="inspire_image"))
                    rows.append(make_image_row("__INSPIRE__", "Here is a gallery-grade visual concept built around optics, negative space, and tactile contrast.", p, art_mode=mode, lang="English", bucket="inspire_image"))

    # 2. Brand-new High-Concept Viral Archetypes (Visual Paradox, 3-Color Graphic Print, Optical Camouflage, Scale Drama, Collage)
    viral_originals = [
        (
            "хочу абстракцию в стиле японской шелкографии, минимализм и три цвета, на главную",
            "abstract", "Russian",
            "Сделала чистую графическую композицию в духе японской шелкографии с жёсткой трёхцветной палитрой и сильным контрастом масштаба.",
            "Mid-century Japanese screen-print and dry-brush acrylic fine-art illustration in a wide 16:9 horizontal frame built on a strict three-color palette of matte charcoal black, sage teal, and saturated vermilion. On the right third, a lone miniature cloaked traveler stands upright atop a jagged black basalt crag, gazing left across layered horizontal bands of pale cream mist toward an immense monolithic sea cliff rising from the far edge. Suspended motionless over the central valley hangs a bold flat vermilion sun disc surrounded by generous raw off-white cotton paper negative space. Crisp dry-brush bristle grain, slight misregistration along the screen-printed ink edges, museum poster stillness, zero text, zero signatures."
        ),
        (
            "abstract optical illusion where human skin blends seamlessly into desert dunes",
            "abstract", "English",
            "Built a quiet optical-camouflage fine-art study where pale ochre skin mirrors dry desert sand in low grazing light.",
            "Minimalist fine-art medium-format close-up on 90mm f/4 lens, viewed almost level with the horizon. A reclining silhouette lies motionless across wind-rippled desert dunes under low 5200K late-afternoon raking sunlight; her matte pale-ochre back and shoulder match the exact hue and luminance of the dry sand so closely that the boundary between organic human curve and geological dune ridge dissolves into visual ambiguity. Fine drifting sand grains cling softly along the crest of her spine while long cool-violet shadows carve undulating lines across the foreground. Extreme tonal restraint, museum exhibition composition, generous empty sky negative space along the upper third, authentic tactile texture, zero text."
        ),
        (
            "хочу сюрреалистичный осенний особняк с жуткой загадкой в кадре, чтобы хотелось рассматривать",
            "surreal", "Russian",
            "Собрала мистическую сцену с застывшей физикой и сюжетным намёком в освещённом окне, взгляд сразу цепляется за детали.",
            "Atmospheric medium-format architectural photograph on 35mm f/2.8 lens at pale slate-blue dusk. Standing alone in the center-left third of a vast dense forest of ancient autumn oaks is a weathered stone Victorian manor. Defying gravity, tens of thousands of dry rust-orange and copper autumn leaves remain frozen completely motionless in mid-air, forming two towering silent spirals suspended around the slate gables without a single leaf touching the mossy ground below. On the right wing, one tall mullioned window glows with warm 2600K amber candlelight, revealing an empty oak dining table laid with porcelain plates and one wooden chair pushed back at an angle as if someone rose seconds ago. Cool mist curls between dark tree trunks in the foreground, sharp narrative stillness, zero text."
        ),
        (
            "смешанная техника: портрет девушки из рваных обрывков винтажных газет, но глаза абсолютно живые",
            "abstract", "Russian",
            "Объединила коллаж из винтажной рваной бумаги с живым фотографическим взглядом, фактура волокна и контраст смотрятся как галерейный принт.",
            "Gallery-grade mixed-media collage fine-art portrait photographed overhead on 85mm macro lens under even 5600K museum skylight. A young woman's face emerges from overlapping hand-torn strips of aged cream newsprint, monochrome archival halftone paper, and textured muted-indigo cotton scraps with frayed fibrous edges and subtle paper shadows. Directly through the central torn horizontal rift, her real unretouched cheekbones and startlingly vivid pale-amber eyes look calmly into the lens with natural corneal catchlights, creating stark tactile tension between flat printed debris and living human skin. Strict absence of legible words or headlines, off-center breathing space against matte warm-gray archival board, physical paper grain."
        ),
        (
            "масштабная драма: крошечный человек на обрыве смотрит на гигантский стеклянный монолит в тумане",
            "surreal", "Russian",
            "Поставила экстремальный контраст масштаба: одинокий силуэт на переднем плане и колоссальная преломляющая призма в тумане.",
            "Monumental conceptual wide-angle photograph on 24mm f/5.6 lens overlooking a storm-washed volcanic canyon at cold 6800K arctic dawn. Standing small in silhouette on a wet basalt ledge in the lower-right foreground, a lone traveler in a plain charcoal rain parka gazes outward across a deep mist-filled gorge. Rising four hundred feet straight out of the swirling white fog on the left third stands an impossible colossal prism of faceted translucent emerald glass, catching a solitary low beam of pale golden sunrise and casting a sweeping iridescent rainbow caustic across the canyon mist. Tiny windblown lichen and wet stone ripples anchor the immediate foreground, awe-inspiring vertical scale tension, crisp atmospheric perspective, zero signage."
        ),
        (
            "create a tactile liquid ferrofluid and warm gold minimalist sculpture for front page",
            "abstract", "English",
            "Staged a high-speed macro study of magnetic ferrofluid spikes catching warm amber rim light against matte obsidian.",
            "High-speed fine-art macro photograph on 100mm f/5.6 lens in a pitch-black optical studio, frozen at 1/4000s. Rising from a shallow pool of matte black liquid ferrofluid on honed slate, an asymmetrical cluster of razor-sharp magnetic spikes curves toward an unseen pole in the upper right third, leaving deep empty negative space across the left half. One narrow raking rim light in warm 3000K molten gold grazes the wet mirror-black peaks while a faint cool-steel cyan fill outlines the valley ridges between needles. Glossy liquid surface tension, crisp geometric precision, subtle microscopic reflections, zero grain, museum print aesthetic."
        ),
        (
            "хочу кадр как будто случайное фото на смартфон на солнечном утреннем пляже, без глянца",
            "editorial", "Russian",
            "Убрала студийный глянец: сделала живой, чуть небрежный утренний кадр на обычный телефон с жёстким честным солнцем.",
            "Casual unposed smartphone photograph captured on a standard 26mm phone lens on a bright breezy morning along a quiet Mediterranean pebble beach. Framed slightly off-center at natural eye height, a slim young woman with wind-tousled honey-blonde hair loosely clipped up walks barefoot near the retreating turquoise foam, glancing back mid-laugh while holding her canvas tote bag slung over one shoulder. She wears a slightly creased plain white oversized cotton button-down open over a simple navy ribbed swimsuit, sunlit droplets glistening naturally on her forearms. Direct crisp 5500K morning sunlight casts honest hard shadows across pale wet stones, authentic slight lens flare, raw everyday candid realism with zero studio polish and zero text."
        ),
        (
            "make a raw 35mm night diner window shot in pouring rain with warm vs cold color contrast",
            "editorial", "English",
            "Framed the scene from outside the rain-beaded diner glass so warm interior tungsten fights the cold wet blue street.",
            "Candid 50mm f/1.8 street photograph shot from outside through a rain-streaked glass diner window at midnight. On the right third inside the quiet booth, a tired young woman in a plain olive knit sweater leans her cheek on her palm over a half-finished mug of black coffee, gazing pensively toward the wet glass. Warm 2800K vintage tungsten light inside the booth wraps her profile and the worn chrome table trim, contrasting sharply against the cold 6500K wet-blue reflections of streetlights and blurred headlights sliding down the outside of the rain-beaded pane. Multi-layer optical reflections, crisp foreground water beads, authentic nocturnal solitude, zero readable signs or menus."
        ),
    ]
    for instr, mode, lang, rep, pr in viral_originals:
        rows.append(make_image_row(instr, rep, pr, art_mode=mode, lang=lang, bucket="viral_archetypes"))

    # 3. AI Brand Ambassador Product Placement (powers our paid SaaS!)
    brand_rows = [
        (
            "рекламный кадр для нашего бренда парфюма: муза держит матовый чёрный стеклянный флакон в дождливом Париже",
            "editorial", "Russian", "Active Studio Persona: Elin",
            "Поставила премиальный лукбук-кадр: матовый флакон ловит мягкий свет парижского окна, а фокус держится на руках и взгляде музы.",
            "Medium-format luxury lifestyle editorial photograph on 85mm f/2.0 inside a rain-streaked Haussmann apartment overlooking Parisian slate rooftops at soft overcast noon. Positioned off-center in the left third, Elin wears a plain tailored ivory silk blazer draped lightly over her shoulders, holding a minimalist matte-black heavy architectural glass perfume bottle with a brushed brass cap gracefully near her collarbone, fingers relaxed and natural. Soft 6200K north-window daylight wraps her natural unretouched complexion and draws a crisp satin highlight down the matte glass bottle edge while rain droplets blur delicately across the tall French window behind her. Tactile elegance, unbranded clean glass surface, zero overlaid text."
        ),
        (
            "brand ambassador lifestyle shot holding an artisan ceramic matcha tin inside a sunlit Kyoto wooden cafe",
            "editorial", "English", "Active Studio Persona: Freya",
            "Staged a warm daylight brand-ambassador frame pairing Freya's copper tones with natural cedar wood and matte ceramic.",
            "Natural-light commercial editorial photograph on 50mm f/2.0 inside a serene minimalist Kyoto timber teahouse bathed in warm morning sunbeams. Seated comfortably at a raw pale-cedar counter in the right third, Freya wears a plain oatmeal linen shirt with rolled sleeves, resting one hand gently around a sleek matte-sage cylindrical ceramic matcha tin beside a handmade whisked ceramic bowl with fresh micro-foam. Low-angle 4600K sunlight streams through shoji lattice shadows across the warm grain of the table, highlighting her natural freckles and calm unposed smile as she looks toward the viewer. Airy organic depth, crisp ceramic and linen textures, zero logos or printed text."
        ),
        (
            "контент для инстаграма бренда одежды: льняной костюм на каменной террасе у моря в Словении",
            "editorial", "Russian", "Active Studio Persona: Kate",
            "Сняла живой курортный лукбук в тёплом предзакатном свете Адриатики с акцентом на фактуру натурального льна.",
            "Candid medium-format resort fashion photograph on 50mm f/2.2 on a sun-warmed limestone terrace overlooking the calm Adriatic coast in late afternoon. Framed off-center as she pauses mid-step beside a low weathered stone parapet, Kate wears a relaxed plain sand-beige tailored linen blazer and wide-leg trousers whose natural woven creases catch the directional 4400K golden coastal sunlight. Sea breeze lifts fine blonde strands across her cheekbone as she glances playfully over her shoulder toward the camera, terracotta roofs and shimmering sapphire sea softened far below. Honest sun-kissed skin science, breezy commercial authenticity, zero signage or watermarks."
        ),
        (
            "luxury skincare editorial: glass botanical serum dropper in warm backlit bathroom steam",
            "editorial", "English", "Active Studio Persona: Elin",
            "Created an intimate backlit skincare campaign frame where warm steam and refracted glass elevate the serum dropper.",
            "Clean beauty editorial close-up on 85mm f/2.2 inside a minimalist travertine stone bathroom filled with delicate warm morning steam. Framed in the center-right third beside a frosted glass skylight, Elin wears a plain white waffle-knit robe slipped loosely off one shoulder, holding a clear heavy-glass skincare dropper bottle so a single golden luminous serum drop suspends cleanly from the glass pipette tip near her cheekbone. Soft diffused 5400K backlit daylight penetrates the mist, catching dewy hydrated skin texture, translucent amber serum refraction, and fine water beads on pale natural stone. Zero harsh sharpening, zero printed labels, serene Nordic luxury."
        ),
    ]
    for instr, mode, lang, ctx_str, rep, pr in brand_rows:
        rows.append(make_image_row(instr, rep, pr, art_mode=mode, lang=lang, context=ctx_str, bucket="brand_ambassador"))

    # 4. Dedicated MiniMax-H3 Omni-AV Video Masterpieces (strict 4-key JSON, RU & EN, raw POV, cuts, dialogue, Fun sensual)
    h3_rows = [
        (
            "сделай видео: она наливает вино в два бокала на балконе над вечерним морем, потом склейка на крупный план её улыбки",
            "cinema", "Russian",
            "Развела сцену на два чистых плана со склейкой на 00:04.500 и добавила живой звон стекла и шум прибоя.",
            "[Shot 1] Live-action 50mm cinematic medium shot on a stone Mediterranean balcony at warm golden-violet twilight, matching <Picture 1>. The camera glides in a subtle, slow lateral drift from left to right. First, standing beside a small round iron table with two empty crystal wine glasses, she lifts a dark glass bottle with her right hand and pours a steady ribbon of deep ruby red wine into the first glass, her left hand resting casually near the table edge as warm coastal breeze stirs her hair. Once she finishes topping the second glass and sets the bottle down cleanly, she lifts one stem by its base. [Shot 2] At 00:04.500, the camera cuts to an intimate 85mm close-up facing her against the shimmering dusk horizon; she raises the glass slightly toward the lens, tilting her head with a warm, unhurried smile as fading sunset light glints across the wine surface.",
            "Soft distant Mediterranean waves lapping against rocks below, crisp liquid wine pouring steadily into crystal glass, gentle clink of bottle base touching iron table, faint evening breeze.",
            "Warm minimal solo nylon-string guitar playing slow twilight chords at a relaxed unhurried tempo."
        ),
        (
            "raw handheld smartphone POV video of a playful girlfriend waking up in sunlit white sheets and whispering good morning",
            "cinema", "English",
            "Staged an authentic handheld morning POV take with natural daylight, crisp linen rustle, and whispered lip-synced English dialogue.",
            "[Shot 1] Live-action raw handheld smartphone footage shot on a standard 26mm phone lens at eye level in a bright sunlit bedroom, matching <Picture 1>. The camera sways subtly with natural handheld breathing as soft morning sunlight pours through sheer white curtains across wrinkled white cotton sheets. First, lying on her side with messy morning hair partially falling across her cheek, she blinks awake slowly, stretches one arm lazily over the pillow, and rolls slightly onto her back to face the lens. Once her eyes focus on the camera with a sleepy affectionate grin, (S1) she speaks softly in a warm hushed morning voice: <d>[English] Five more minutes... come back here.</d> Only after finishing the line does she pull the edge of the linen sheet playfully up to her chin, laughing quietly.",
            "Soft crisp rustle of cotton bedsheets shifting, gentle morning birdsong faintly audible outside an open window, quiet natural breathy laugh.",
            "N/A"
        ),
        (
            "видео с русским диалогом: она смотрит в окно поезда в метель, потом поворачивается и говорит 'Мы уже почти приехали.'",
            "cinema", "Russian",
            "Поставила камерный кадр в винтажном купе с точным ритмом рельсов и чётким русским диалогом в теге <d>.",
            "[Shot 1] Live-action 50mm cinematic medium close-up inside a warm mahogany-paneled vintage train compartment at snowy blue twilight, matching <Picture 1>. The camera holds steady with the subtle rhythmic vibration of a moving train. First, seated beside the frost-rimmed window while snow streaks past in the blue dusk outside, she rests two fingers lightly against the cool glass, watching distant pine silhouettes slide by as a small brass table lamp casts warm 2700K glow along her cheek. After two quiet seconds, she lowers her hand to her lap and turns her head smoothly toward the camera with a calm, reassuring smile. (S1) In a soft, clear voice she says: <d>[Russian] Мы уже почти приехали.</d> After speaking, her lips close naturally as she nods once and looks back toward the softly glowing cabin.",
            "Steady rhythmic clickety-clack of train wheels rolling over steel tracks, muffled wind rushing outside the frosted windowpane, subtle creak of warm wood paneling.",
            "N/A"
        ),
        (
            "абстрактное видео для заставки: золотой луч медленно проходит сквозь хрустальную призму на чёрном камне",
            "abstract", "Russian",
            "Собрала гипнотический макро-план на моторизованном слайдере с живой оптической каустикой и деликатным резонансом стекла.",
            "[Shot 1] Museum-grade 90mm macro fine-art live-action shot inside a dark optical studio on a silky-smooth slow-orbit motorized slider. An asymmetrical fluted crystal monolith rests off-center on wet honed black basalt stone. First, a narrow collimated beam of warm 3200K golden light enters slowly from the upper left, grazing the crystal's back edge. As the light source glides steadily rightward, razor-sharp cyan, violet, and amber caustic light bands fan out and dance fluidly across the glistening dark basalt floor. Near the fifth second, a single clear bead of condensation detaches from the front crystal ridge and rolls smoothly down to strike the wet stone, sending a tiny shimmering ripple through the reflected spectrum.",
            "Deep subtle harmonic hum of resonant glass vibrating softly in a silent studio, followed by one crisp delicate water droplet tapping wet basalt.",
            "Sparse minimalist solo cello sustaining a single slow evolving low fifth with airy bowed harmonics."
        ),
        (
            "видео без цензуры в духе Тинто Брасса: она медленно снимает шёлковый халат у тёплого окна на закате",
            "sensual", "Russian",
            "Поставила чувственную, неторопливую сцену в тёплом контровом свете с тактильной физикой шёлка и интимной звуковой палитрой.",
            "[Shot 1] Live-action 85mm European auteur sensual medium shot inside a quiet terracotta-walled bedroom bathed in low amber sunset light, matching <Picture 1>. The handheld camera moves in an unhurried, intimate slow push-in toward her from a three-quarter front angle. First, standing beside a tall sunlit window draped in sheer linen, she holds the camera's gaze with parted lips and calm uninhibited confidence as her right hand slowly unties the narrow waist sash of her plain champagne-colored silk robe. Once the sash falls loose, she tilts her head lazily to one side and rolls her left shoulder forward so the heavy silk glides slowly down her bare arm and collarbone, catching warm golden sunset highlights across her skin before pooling softly around her elbows.",
            "Quiet intimate room ambience, soft unmistakable whisper of heavy silk fabric gliding over bare skin, slow warm unhurried exhale.",
            "N/A"
        ),
        (
            "create an anti-spoiler bar scene where a man raises two fingers to an empty-handed bartender and only then the bartender nods and reaches for glasses",
            "cinema", "English",
            "Ordered the causal choreography strictly so the bartender stays empty-handed until the gesture completes, avoiding prop spoilers.",
            "[Shot 1] Live-action 35mm cinematic medium-wide shot inside a dimly lit vintage walnut bar at night, matching <Picture 1>. The camera tracks smoothly in a gentle sideways dolly along the polished dark wood counter. First, seated on a leather barstool on the left third, he leans one forearm onto the empty counter, makes eye contact down the bar, and raises two fingers casually toward the empty-handed bartender standing behind the counter. Only after his hand lowers back onto the bar does the bartender give a crisp knowing nod, pivot smoothly toward the backlit shelf behind him, and reach up with both hands to pull down two clean heavy rocks glasses.",
            "Warm low ambient jazz vinyl murmur in the room, faint distant clink of glassware, soft leather barstool creak, quiet footsteps behind the wooden bar.",
            "N/A"
        ),
    ]
    for instr, mode, lang, rep, imd, snd, mus in h3_rows:
        rows.append(make_video_row(instr, rep, imd, snd, mus, art_mode=mode, lang=lang, bucket="curated_video"))

    # 5. Surgical Editing Masterclass (exact preservation + targeted single-aspect surgery!)
    surgical_rows = [
        (
            "убери ёлку и еловую ветку, окно перенеси на правую стену, а тумбочку поставь слева от кровати",
            "editorial", "Russian",
            "Убрала ёлку и хвою без следов, перенесла окно направо, а тумбочку переставила слева от кровати, оставив героиню и свет прежними.",
            "Medium-format intimate morning photograph on 50mm f/1.8 inside a cozy sunlit bedroom. A tall sheer-curtained window on the left wall illuminates a decorated pine Christmas tree and a small fir branch resting on a wooden nightstand to the right of the bed. Seated relaxed on crisp white linen bedding, a blonde woman in an oversized plain cream knit sweater holds a warm ceramic mug with both hands, smiling gently toward the lens.",
            "Medium-format intimate morning photograph on 50mm f/1.8 inside a cozy sunlit bedroom with clean pale walls and zero seasonal decorations. A tall sheer-curtained window on the right wall casts soft directional morning daylight across the room, while a minimalist wooden nightstand with a warm white-shaded lamp stands cleanly to the left of the bed. Seated relaxed on crisp white linen bedding, a blonde woman in an oversized plain cream knit sweater holds a warm ceramic mug with both hands, smiling gently toward the lens, soft natural highlights wrapping her cheek from the right."
        ),
        (
            "смени время года на дождливую осень и дай ей прозрачный зонт, позу и ракурс не меняй",
            "editorial", "Russian",
            "Перевела сцену в прохладную дождливую осень с мокрой брусчаткой и прозрачным зонтом, сохранив точный ракурс 50 мм и её поворот через плечо.",
            "Candid medium-format travel portrait on 50mm f/1.8 along a sunlit cobblestone alley in warm summer afternoon light. Positioned in the right third, a young woman in a plain cream linen coat pauses mid-step to glance warmly back over her shoulder with wind-tousled hair, blooming green ivy cascading down stone walls behind her.",
            "Candid medium-format travel portrait on 50mm f/1.8 along a rain-slicked cobblestone alley under cool 6400K overcast autumn rain. Positioned in the right third, a young woman in a plain cream trench coat holds a clear vinyl umbrella beaded with glistening rainwater droplets, pausing mid-step to glance warmly back over her shoulder with damp wind-tousled hair. Wet rust-orange autumn leaves scatter across the dark glistening stones and wet stone walls behind her, cool silver mist softening the background depth."
        ),
        (
            "убери все надписи, вывески и принт с футболки — пусть стена и одежда будут абсолютно чистыми",
            "editorial", "Russian",
            "Зачистила вывески и принт: заменила надписи на мягкое боке огней и чистую однотонную ткань без логотипов.",
            "Atmospheric 35mm f/1.4 street portrait at night in a neon-lit alley full of glowing Japanese shop signs and vintage posters on the brick wall. Leaning against the wall, a young woman wearing a graphic band t-shirt with white lettering and a denim jacket smiles casually toward the camera.",
            "Atmospheric 35mm f/1.4 street portrait at night in a wet urban alley with clean rain-darkened brick walls and zero signage, posters, or readable text. Leaning casually against the damp textured brick in the left third, a young woman wearing a plain solid unprinted charcoal cotton t-shirt under an unbranded washed denim jacket smiles naturally toward the camera while soft out-of-focus magenta and amber light pools glow across the slick wet background."
        ),
        (
            "переделай эту сцену в минималистичную японскую шелкографию в 3 цветах",
            "abstract", "Russian",
            "Трансформировала фотографию в строгую японскую шелкографию с сухой кистью и трёхцветной палитрой, сохранив сюжетный силуэт.",
            "Wide landscape photograph on 28mm of a lone hiker standing on a rocky mountain ridge overlooking foggy valleys toward a giant mountain peak at sunrise.",
            "Mid-century Japanese screen-print and dry-brush acrylic illustration in a wide horizontal composition built from a disciplined three-color palette of matte charcoal black, muted sage teal, and bold flat crimson. Standing small in crisp silhouette atop a jagged black cliff peak on the right third, a lone cloaked figure gazes across horizontal misty bands of warm cream and sage toward an immense monolithic crag on the far left, with a flat saturated crimson sun disc hanging motionless in the pale raw-paper sky above. Tactile dry-brush grain and subtle screen-print ink texture, zero text."
        ),
        (
            "change the lighting from warm candlelit tungsten to cold 6500K overcast Arctic daylight without changing pose or dress",
            "editorial", "English",
            "Shifted the entire light temperature to crisp 6500K overcast daylight while preserving her exact pose, framing, and burgundy velvet dress.",
            "Intimate editorial portrait on 85mm f/2.0 inside a dark wood-paneled cabin at night. Seated beside a window in a plain deep-burgundy velvet dress, she rests her chin lightly against one hand gazing softly off-camera, warm 2700K candlelight illuminating her cheekbone and casting amber shadows across the walls.",
            "Quiet editorial portrait on 85mm f/2.0 inside a pale weathered timber room under crisp 6500K overcast Arctic daylight. Seated beside a tall frosted window in the exact same plain deep-burgundy velvet dress, she rests her chin lightly against one hand gazing softly off-camera, even cool diffused sky light wrapping her natural skin tones and catching subtle matte sheen across the deep velvet folds with clean slate-gray shadows."
        ),
        (
            "добавь в это видео склейку на 00:04.500 на крупный план, где она улыбается в камеру",
            "cinema", "Russian",
            "Добавила второй план со склейкой ровно на 00:04.500, сохранив первый план, свет и звуковую атмосферу без изменений.",
            "integrated_multimodal_description: [Shot 1] Live-action 50mm medium shot in a quiet Parisian cafe at morning, matching <Picture 1>. Seated beside a sunlit lace-curtained window, she raises a plain white porcelain espresso cup with both hands, takes a calm sip, and lowers it gently back onto the saucer.\noverall_soundscape: Quiet early-morning cafe ambience, gentle clink of porcelain cup touching saucer.\nnon_diegetic_music: N/A",
            ""  # handled below via make_video_row
        ),
    ]
    for item in surgical_rows:
        instr, mode, lang, rep, cur_p, new_p = item
        if mode == "cinema" and not new_p:
            rows.append(
                make_video_row(
                    instr,
                    rep,
                    "[Shot 1] Live-action 50mm medium shot in a quiet Parisian cafe at morning, matching <Picture 1>. Seated beside a sunlit lace-curtained window, she raises a plain white porcelain espresso cup with both hands, takes a calm sip, and lowers it gently back onto the saucer. [Shot 2] At 00:04.500, the camera cuts to an intimate 85mm close-up from across the marble table; she shifts her gaze away from the window to meet the lens directly, shoulders relaxing as a warm, genuine smile spreads across her face.",
                    "Quiet early-morning cafe ambience, gentle clink of porcelain cup touching saucer, faint distant street footsteps outside the window.",
                    "N/A",
                    art_mode="cinema",
                    lang=lang,
                    current_prompt=cur_p,
                    bucket="surgical_video",
                )
            )
        else:
            rows.append(make_image_row(instr, rep, new_p, art_mode=mode, lang=lang, current_prompt=cur_p, bucket="surgical_image"))

    return rows


def synthesize_reverse_pairs_from_civitai(max_items: int = 160) -> list[dict[str, Any]]:
    """
    Uses local PolyStrata Gemma 4 26B to convert mined 1,000+ reaction CivitAI prose prompts
    into authentic short RU & EN human Studio instructions + warm replies (+ surgical edits!).
    """
    if not RAW_CIVITAI_PATH.exists():
        print(f"WARN: {RAW_CIVITAI_PATH} not found — skipping CivitAI reverse synthesis.")
        return []
    raw = json.loads(RAW_CIVITAI_PATH.read_text(encoding="utf-8"))
    items = (raw.get("items") or [])[:max_items]
    print(f"Reverse-synthesizing instructions for {len(items)} mined CivitAI gold prompts via {STRATA_URL}...")

    def process_one(idx_item):
        idx, it = idx_item
        raw_p = sanitize_craft_text(it.get("prompt") or "")
        is_vid = (it.get("type") == "video")
        if len(raw_p.split()) < 45:
            return []
        lang_choice = "Russian" if (idx % 10 < 6) else "English"
        sys_p = (
            "You convert a high-craft visual diffusion prompt into compact bilingual (Russian + English) Studio Director training metadata.\n"
            "Output STRICT COMPACT JSON ONLY with these 5 short keys (no markdown fences, no extra prose):\n"
            '{"art_mode":"abstract|surreal|editorial|cinema|sensual","user_instruction_ru":"8-18 words casual Russian request","director_reply_ru":"1 warm Russian sentence","user_instruction_en":"8-18 words casual English request","director_reply_en":"1 warm English sentence"}'
        )
        u_msg = f"TYPE: {'video' if is_vid else 'image'}\nPROMPT:\n{raw_p[:1400]}"
        try:
            r = requests.post(
                STRATA_URL,
                json={
                    "model": "gemma-4-26b-a4b-qat-uncensored-hauhaucs-q4_k_m",
                    "messages": [{"role": "system", "content": sys_p}, {"role": "user", "content": u_msg}],
                    "temperature": 0.55,
                    "max_tokens": 260,
                    "stream": False,
                },
                timeout=35,
            )
            if r.status_code != 200:
                return []
            txt = (((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
            txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt).strip()
            m_obj = re.search(r"\{[\s\S]*\}", txt)
            if not m_obj:
                return []
            parsed = json.loads(m_obj.group(0))
        except Exception:
            return []

        art_mode = str(parsed.get("art_mode") or "editorial").strip().lower()
        if art_mode not in ("abstract", "surreal", "editorial", "cinema", "sensual"):
            art_mode = "editorial"
        u_ru = str(parsed.get("user_instruction_ru") or "").strip()
        r_ru = str(parsed.get("director_reply_ru") or "").strip()
        u_en = str(parsed.get("user_instruction_en") or "").strip()
        r_en = str(parsed.get("director_reply_en") or "").strip()
        if not (u_ru and r_ru) and not (u_en and r_en):
            return []

        out_rows = []
        if is_vid:
            if "integrated_multimodal_description:" in raw_p and "overall_soundscape:" in raw_p:
                m_i = re.search(r"integrated_multimodal_description:\s*(.+?)\n?overall_soundscape:", raw_p, re.S)
                m_s = re.search(r"overall_soundscape:\s*(.+?)(?:\n?non_diegetic_music:|$)", raw_p, re.S)
                m_m = re.search(r"non_diegetic_music:\s*(.+)$", raw_p, re.S)
                imd_txt = m_i.group(1).strip() if m_i else raw_p
                snd_txt = m_s.group(1).strip() if m_s else "Natural environmental ambience and physical foley."
                mus_txt = m_m.group(1).strip() if m_m else "N/A"
            else:
                imd_txt = raw_p if raw_p.startswith("[Shot 1]") else f"[Shot 1] {raw_p}"
                snd_txt = "Natural environmental ambience and subtle physical motion foley matching the live scene."
                mus_txt = "N/A"
            if u_ru and r_ru:
                out_rows.append(make_video_row(u_ru, r_ru, imd_txt, snd_txt, mus_txt, art_mode=art_mode, lang="Russian", bucket="civitai_video"))
            if u_en and r_en:
                out_rows.append(make_video_row(u_en, r_en, imd_txt, snd_txt, mus_txt, art_mode=art_mode, lang="English", bucket="civitai_video"))
        else:
            if u_ru and r_ru:
                out_rows.append(make_image_row(u_ru, r_ru, raw_p, engine="krea2", art_mode=art_mode, lang="Russian", bucket="civitai_top"))
            if u_en and r_en:
                out_rows.append(make_image_row(u_en, r_en, raw_p, engine="krea2", art_mode=art_mode, lang="English", bucket="civitai_top"))
            # Add deterministic "upgrade draft -> front-page polish" surgical pairs for every 3rd CivitAI gold prompt
            if idx % 3 == 0 and u_en:
                draft = f"A photo of {u_en.lower().rstrip('.')}, nice lighting, detailed background."
                if idx % 6 == 0:
                    out_rows.append(
                        make_image_row(
                            "прокачай этот набросок до музейного уровня под Krea 2 — добавь оптику, физику света и выразительную композицию",
                            "Пересобрала черновик в выставочный кадр под Krea 2: выстроила планы, оптику и физический свет.",
                            raw_p,
                            engine="krea2", art_mode=art_mode, lang="Russian",
                            current_prompt=draft, bucket="civitai_polish",
                        )
                    )
                else:
                    out_rows.append(
                        make_image_row(
                            "elevate this rough draft to front-page Krea 2 quality with real optics, physical lighting, and tactile detail",
                            "Upgraded your rough draft into a gallery-caliber Krea 2 composition with real optics and physical light.",
                            raw_p,
                            engine="krea2", art_mode=art_mode, lang="English",
                            current_prompt=draft, bucket="civitai_polish",
                        )
                    )
        return out_rows

    all_synth: list[dict[str, Any]] = []
    t0 = time.time()
    # PolyStrata runs single GPU stream smoothly at concurrency=2
    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = {pool.submit(process_one, pair): pair[0] for pair in enumerate(items)}
        done = 0
        for fut in as_completed(futs):
            done += 1
            res = fut.result()
            all_synth.extend(res)
            if done % 20 == 0 or done == len(items):
                print(f"  progress {done}/{len(items)} -> {len(all_synth)} pairs ({time.time()-t0:.1f}s)")
    return all_synth


def validate_row(row: dict[str, Any]) -> bool:
    msgs = row.get("messages")
    if not isinstance(msgs, list) or len(msgs) != 3:
        return False
    raw_asst = msgs[2].get("content") or ""
    try:
        parsed = json.loads(raw_asst)
    except Exception:
        return False
    if not isinstance(parsed, dict) or not str(parsed.get("reply") or "").strip():
        return False
    if row.get("engine") == "minimax_h3":
        if not str(parsed.get("integrated_multimodal_description") or "").strip():
            return False
        if "overall_soundscape" not in parsed or "non_diegetic_music" not in parsed:
            return False
        if "Audio:" in str(parsed.get("integrated_multimodal_description") or ""):
            return False
    else:
        p = str(parsed.get("prompt") or "").strip()
        if len(p.split()) < 45 or "—" in p:
            return False
    return True


def main():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    curated = build_curated_seed_rows()
    print(f"Built {len(curated)} hand-crafted & exemplar seed rows.")
    synth = synthesize_reverse_pairs_from_civitai(max_items=180)
    print(f"Built {len(synth)} reverse-synthesized CivitAI gold rows.")

    all_rows = [r for r in (curated + synth) if validate_row(r)]
    # Deduplicate by (user content prefix + assistant prefix)
    seen = set()
    deduped = []
    for r in all_rows:
        sig = (r["messages"][1]["content"][:120], r["messages"][2]["content"][:120])
        if sig in seen:
            continue
        seen.add(sig)
        deduped.append(r)

    rng = random.Random(42)
    rng.shuffle(deduped)
    val_n = max(24, int(len(deduped) * 0.08))
    val_rows = deduped[:val_n]
    train_rows = deduped[val_n:]

    def write_jsonl(path: Path, rows: list[dict[str, Any]]):
        with open(path, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps({"messages": r["messages"], "meta": {"bucket": r["bucket"], "engine": r["engine"], "mode": r["mode"], "lang": r["lang"]}}, ensure_ascii=False) + "\n")

    write_jsonl(DATA_DIR / "train.jsonl", train_rows)
    write_jsonl(DATA_DIR / "val.jsonl", val_rows)

    from collections import Counter
    print("\n=== DATASET SUMMARY ===")
    print(f"Total valid unique rows: {len(deduped)} (train={len(train_rows)}, val={len(val_rows)})")
    print("By bucket:", dict(Counter(r["bucket"] for r in deduped)))
    print("By engine:", dict(Counter(r["engine"] for r in deduped)))
    print("By mode:  ", dict(Counter(r["mode"] for r in deduped)))
    print("By lang:  ", dict(Counter(r["lang"] for r in deduped)))


if __name__ == "__main__":
    main()
