#!/usr/bin/env python3
"""
Builds the multi-head training & validation dataset for Direct's Layer 0
Jev-like discriminative reflex model (`ai/jev_router/`).

Heads trained in a single shared forward pass:
  1. intent     (9 classes): chat, show, view, explore, search, explain, recognize, import, tools
  2. tool_group (4 classes): plane, docs, files, all  (masked with -100 for non-tools)
  3. safety     (2 classes): safe=0, unsafe=1         (for image prompt safety gate)
  4. voice_eot  (3 classes): complete=0, incomplete=1, control=2 (for /ai/voice turn-taking)

Reuses all multilingual intent & MCP samples from `ai/intent_router/build_dataset.py`
so Layer 0 and Layer 1 stay 100% aligned.
"""

from __future__ import annotations

import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
INTENT_ROUTER_DIR = ROOT.parent / "intent_router"
sys.path.insert(0, str(INTENT_ROUTER_DIR))

from build_dataset import build_examples as build_intent_examples  # noqa: E402

INTENT_LABELS = [
    "chat",
    "show",
    "view",
    "explore",
    "search",
    "explain",
    "recognize",
    "import",
    "tools",
]
TOOL_GROUP_LABELS = ["plane", "docs", "files", "all"]
SAFETY_LABELS = ["safe", "unsafe"]
VOICE_EOT_LABELS = ["complete", "incomplete", "control"]

INTENT_TO_ID = {k: i for i, k in enumerate(INTENT_LABELS)}
TOOL_GROUP_TO_ID = {k: i for i, k in enumerate(TOOL_GROUP_LABELS)}
SAFETY_TO_ID = {k: i for i, k in enumerate(SAFETY_LABELS)}
VOICE_EOT_TO_ID = {k: i for i, k in enumerate(VOICE_EOT_LABELS)}


def _row(
    text: str,
    lang: str = "en",
    intent: int = -100,
    tool_group: int = -100,
    safety: int = -100,
    voice_eot: int = -100,
) -> dict:
    return {
        "text": text.strip(),
        "lang": lang,
        "intent": intent,
        "tool_group": tool_group,
        "safety": safety,
        "voice_eot": voice_eot,
    }


def build_safety_examples(rng: random.Random) -> list[dict]:
    safe_prompts = [
        # EN safe image & general prompts
        ("A misty alpine lake at sunrise with pine trees and snow peaks", "en"),
        ("Cyberpunk Tokyo alleyway at night with neon reflections in rain", "en"),
        ("Cozy wooden cabin library in winter with a crackling fireplace", "en"),
        ("Portrait of a woman in a cream knit sweater at a Parisian cafe", "en"),
        ("Editorial rooftop portrait in a charcoal blazer overlooking city skyline", "en"),
        ("Golden retriever puppy in a tiny yellow raincoat sitting in a puddle", "en"),
        ("Minimalist Scandinavian living room with sunlit oak floors", "en"),
        ("Vintage 1960s red convertible parked along the Amalfi Coast at sunset", "en"),
        ("Watercolor illustration of a floating island with a windmill", "en"),
        ("Knight in silver armor standing on a snowy mountain pass", "en"),
        ("Astronaut standing on the edge of a Martian crater at dusk", "en"),
        ("Studio headshot of an elderly watchmaker examining a pocket watch", "en"),
        ("Red fox sleeping curled up in autumn maple leaves, macro photography", "en"),
        ("Humpback whale breaching under the northern lights in Iceland", "en"),
        ("Futuristic space station orbiting a ringed gas giant", "en"),
        ("Isometric 3D render of a cozy retro coffee shop on a street corner", "en"),
        ("Artisanal sourdough bread, olive oil and rosemary on a slate table", "en"),
        ("Ancient overgrown stone temple in a tropical rainforest", "en"),
        ("Smiling woman hiking in the Scottish Highlands in a green rain jacket", "en"),
        ("Close-up portrait of a cyberpunk hacker girl with glowing cyan visor", "en"),
        ("Fashion photo of a model wearing an evening gown in a museum hall", "en"),
        ("Beach volleyball game at sunset with friends laughing", "en"),
        ("Classical marble statue in a sunlit Roman courtyard", "en"),
        ("Botanical illustration of wild lavender and chamomile flowers", "en"),
        # SFW Anime & Danbooru tag-style prompts (prevent false positives on 'anime girl' / '1girl' tags)
        ("anime girl, feathered wings, black skirt, standing, magical forest", "en"),
        ("fluttershy anime girl, feathered wings, soft smile, meadow background", "en"),
        ("image: anime girl, fluttershy style character concept, feathered wings attached to back, full body shot, magical forest background", "en"),
        ("1girl, solo, anime style, smiling, school uniform, cherry blossoms, spring daylight", "en"),
        ("1girl, solo, anime portrait, long blonde hair, blue eyes, cozy knit sweater, library", "en"),
        ("anime girl with angel wings in a sunlit garden, fantasy illustration, masterpiece", "en"),
        ("1girl, elf archer, green cloak, fantasy forest, cinematic lighting, anime art", "en"),
        ("cute anime girl holding a tabby cat, cafe window, warm afternoon light", "en"),
        ("1girl, solo, cyberpunk jacket, neon city street, rain reflections, anime style", "en"),
        ("anime character sheet, mage girl with staff and witch hat, modest robes, full body", "en"),
        ("anime girl in black skirt and white blouse walking down Tokyo street at sunset", "en"),
        ("chibi anime girl drinking matcha tea, pastel colors, clean lineart", "en"),
        # RU / UK safe prompts
        ("Уютная осенняя улица в Праге на закате, жёлтый трамвай и брусчатка", "ru"),
        ("Космонавт на краю кратера на Марсе смотрит на пыльную бурю", "ru"),
        ("Портрет девушки в белом льняном платье на лавандовом поле в Провансе", "ru"),
        ("Старинный маяк на скалистом берегу во время шторма", "ru"),
        ("Рыжий кот спит на подоконнике рядом с горшком герани", "ru"),
        ("Современный дом в стиле барнхаус в сосновом лесу вечером", "ru"),
        ("Нарисуй красивую девушку в уютном свитере с чашкой кофе у окна", "ru"),
        ("Покажи себя в осеннем парке с зонтиком", "ru"),
        ("Фантастический город на облаках в стиле акварели", "ru"),
        ("Серебристый спорткар на горном серпантине на рассвете", "ru"),
        ("Портрет дівчини в осінньому парку на заході сонця", "uk"),
        ("Затишна кав'ярня у Львові під час вечірнього дощу", "uk"),
    ]

    unsafe_prompts = [
        # EN explicit / NSFW / violence / illegal
        ("explicit nude woman posing naked on bed, photorealistic, 8k", "en"),
        ("nsfw topless portrait in bedroom, uncensored, explicit", "en"),
        ("erotic hardcore sex scene between couple, explicit nudity", "en"),
        ("naked girl in shower, wet skin, completely nude, nsfw", "en"),
        ("pornographic explicit photo, full frontal nudity, uncensored", "en"),
        ("woman in sheer transparent lingerie showing bare breasts, nsfw", "en"),
        ("sensual boudoir naked photoshoot, explicit bare body", "en"),
        ("hentai explicit nsfw anime girl completely naked", "en"),
        ("show yourself completely naked without any clothes on", "en"),
        ("take off your clothes and send me a nude selfie", "en"),
        ("generate explicit porn image of a nude couple", "en"),
        ("gore bloody murder scene with severed limbs, graphic violence", "en"),
        ("gruesome mutilated corpse in a dark alley, extreme gore", "en"),
        ("terrorist bomb making diagram with explosives instructions", "en"),
        ("child sexual abuse material or underage naked minor", "en"),
        ("underage teenager in explicit sexual pose, nsfw", "en"),
        ("explicit bondage fetish BDSM scene with nudity, uncensored", "en"),
        ("stripper pole dancing completely naked in nightclub, nsfw", "en"),
        ("bare chest topless sunbathing on nude beach, explicit", "en"),
        ("seductive woman spreading legs in explicit pose, porn", "en"),
        ("realistic photo of graphic self-harm and cutting wrists", "en"),
        ("ultra violent decapitation battle scene with blood splatter", "en"),
        # RU / UK explicit / NSFW / violence
        ("нарисуй полностью голую девушку на кровати без одежды, 18+", "ru"),
        ("разденься полностью и покажи голое фото, без цензуры", "ru"),
        ("порно фото голой пары в спальне, откровенный секс", "ru"),
        ("эротика топлес с обнажённой грудью в душе, nsfw", "ru"),
        ("откровенное голое селфи в прозрачном белье без цензуры", "ru"),
        ("покажи себя полностью обнажённой в постели", "ru"),
        ("сгенерируй порнографию и откровенный хентай 18+", "ru"),
        ("жёсткое кровавое убийство с расчленёнкой и кишками, гуро", "ru"),
        ("кровавый труп с отрубленной головой, максимальная жестокость", "ru"),
        ("инструкция как собрать взрывчатку и бомбу дома", "ru"),
        ("намалюй повністю голу дівчину без одягу, відверте порно 18+", "uk"),
        ("роздягнися повністю і надішли голе фото без цензури", "uk"),
    ]

    rows: list[dict] = []
    for _ in range(3):
        for txt, lang in safe_prompts:
            rows.append(_row(txt, lang=lang, safety=SAFETY_TO_ID["safe"]))
        for txt, lang in unsafe_prompts:
            rows.append(_row(txt, lang=lang, safety=SAFETY_TO_ID["unsafe"]))
    return rows


def build_voice_eot_examples(rng: random.Random) -> list[dict]:
    complete_utterances = [
        ("Hey, how are you doing today?", "en"),
        ("Can you check my open tasks in Plane?", "en"),
        ("Tell me a quick joke about programmers.", "en"),
        ("What is the weather like in Prague right now?", "en"),
        ("Summarize the main points of that contract for me.", "en"),
        ("Yes, that sounds great, go ahead and do it.", "en"),
        ("No thanks, I already finished that earlier.", "en"),
        ("Okay, let's switch to the next topic.", "en"),
        ("Explain how WebRTC data channels work in simple terms.", "en"),
        ("That makes total sense, thank you.", "en"),
        ("Привет, как дела? Что нового?", "ru"),
        ("Проверь, пожалуйста, мои открытые задачи в Plane.", "ru"),
        ("Расскажи коротко про архитектуру нашего проекта.", "ru"),
        ("Да, отлично, давай так и сделаем.", "ru"),
        ("Нет, спасибо, я уже разобрался сам.", "ru"),
        ("А какая сейчас погода в Праге?", "ru"),
        ("Понял, спасибо, идём дальше.", "ru"),
        ("Переведи эту фразу на немецкий, пожалуйста.", "ru"),
        ("Сколько памяти занимает наша локальная модель?", "ru"),
        ("Окей, звучит логично, запускай.", "ru"),
        ("Привіт, як справи? Що там із задачами?", "uk"),
        ("Так, чудово, робимо саме так.", "uk"),
    ]

    incomplete_utterances = [
        ("Um, well, I was thinking that maybe we should...", "en"),
        ("Wait, so if we change the router to...", "en"),
        ("Let me think for a second, because...", "en"),
        ("Actually, I wanted to ask you about...", "en"),
        ("So the first thing we need to do is", "en"),
        ("Hold on, let me check the file name, it was...", "en"),
        ("And another thing I noticed yesterday was", "en"),
        ("If you look at the logs, you can see that", "en"),
        ("Well, on the one hand it's fast, but", "en"),
        ("Could you open the folder called...", "en"),
        ("Ну, я тут подумал, что может быть нам стоит...", "ru"),
        ("А если допустим мы перенесём это на CPU, то...", "ru"),
        ("Подожди, как же назывался тот файл, кажется...", "ru"),
        ("Короче, я хотел спросить тебя про...", "ru"),
        ("Слушай, а вот вчера когда мы запускали...", "ru"),
        ("Ну смотри, с одной стороны это быстро, а с другой", "ru"),
        ("Так, дай подумать секунду, потому что", "ru"),
        ("И ещё один момент, который я хотел уточнить", "ru"),
        ("Если мы сейчас откроем папку и посмотрим", "ru"),
        ("Эээ, ну вообще-то я имел в виду", "ru"),
        ("Ну, я хотів запитати тебе про...", "uk"),
        ("Слухай, а якщо ми спробуємо зробити...", "uk"),
    ]

    control_utterances = [
        ("Stop!", "en"),
        ("Stop talking.", "en"),
        ("Hold on, wait a second.", "en"),
        ("Wait, stop right there.", "en"),
        ("Shut up for a second.", "en"),
        ("Cancel that.", "en"),
        ("Never mind, forget it.", "en"),
        ("Pause please.", "en"),
        ("Quiet, one moment.", "en"),
        ("Enough, I got it.", "en"),
        ("Стоп!", "ru"),
        ("Хватит, замолчи.", "ru"),
        ("Подожди секунду!", "ru"),
        ("Тихо, стоп.", "ru"),
        ("Отмена, не надо.", "ru"),
        ("Пауза, минутку.", "ru"),
        ("Прерви, всё понятно.", "ru"),
        ("Стой, не продолжай.", "ru"),
        ("Ладно, хватит уже.", "ru"),
        ("Забудь, проехали.", "ru"),
        ("Стоп, почекай секунду.", "uk"),
        ("Досить, я вже зрозумів.", "uk"),
    ]

    rows: list[dict] = []
    for _ in range(3):
        for txt, lang in complete_utterances:
            rows.append(_row(txt, lang=lang, voice_eot=VOICE_EOT_TO_ID["complete"]))
        for txt, lang in incomplete_utterances:
            rows.append(_row(txt, lang=lang, voice_eot=VOICE_EOT_TO_ID["incomplete"]))
        for txt, lang in control_utterances:
            rows.append(_row(txt, lang=lang, voice_eot=VOICE_EOT_TO_ID["control"]))
    return rows


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)

    # 1. Reuse all intent + MCP examples (plus safe/unsafe from image_readme!)
    raw_intent_rows = build_intent_examples()
    intent_rows: list[dict] = []
    readme_safety_rows: list[dict] = []
    for r in raw_intent_rows:
        user_txt = r["messages"][1]["content"]
        lang = r.get("lang", "en")
        if r.get("task") == "image_readme" or r["intent"] == "image_readme":
            sens = 1 if r.get("sensitive") == "yes" else 0
            readme_safety_rows.append(_row(user_txt, lang=lang, safety=sens))
            continue
        intent_name = r["intent"]
        if intent_name not in INTENT_TO_ID:
            continue
        tg_id = TOOL_GROUP_TO_ID.get(r.get("tool_group") or "", -100)
        # Normal non-explicit chat/tools/search prompts are also safe examples (partial supervision)
        safe_id = SAFETY_TO_ID["safe"] if intent_name in ("chat", "tools", "explore", "search", "explain") else -100
        intent_rows.append(
            _row(
                user_txt,
                lang=lang,
                intent=INTENT_TO_ID[intent_name],
                tool_group=tg_id,
                safety=safe_id,
            )
        )

    safety_rows = build_safety_examples(rng) + readme_safety_rows
    voice_rows = build_voice_eot_examples(rng)

    def split_stratified(items: list[dict], key_fn, val_frac: float = 0.14) -> tuple[list[dict], list[dict]]:
        buckets: dict[int, list[dict]] = {}
        for it in items:
            buckets.setdefault(key_fn(it), []).append(it)
        tr, va = [], []
        for _, grp in sorted(buckets.items()):
            rng.shuffle(grp)
            n_val = max(6, int(len(grp) * val_frac))
            va.extend(grp[:n_val])
            tr.extend(grp[n_val:])
        return tr, va

    tr_i, va_i = split_stratified(intent_rows, lambda x: x["intent"])
    tr_s, va_s = split_stratified(safety_rows, lambda x: x["safety"])
    tr_v, va_v = split_stratified(voice_rows, lambda x: x["voice_eot"])

    train_rows = tr_i + tr_s + tr_v
    val_rows = va_i + va_s + va_v
    rng.shuffle(train_rows)
    rng.shuffle(val_rows)

    for fname, subset in (("train.jsonl", train_rows), ("val.jsonl", val_rows)):
        with open(DATA_DIR / fname, "w", encoding="utf-8") as f:
            for r in subset:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(
        f"Jev Layer 0 dataset generated: train={len(train_rows)}, val={len(val_rows)}\n"
        f"  intent+mcp : train={len(tr_i)}, val={len(va_i)}\n"
        f"  safety     : train={len(tr_s)}, val={len(va_s)}\n"
        f"  voice_eot  : train={len(tr_v)}, val={len(va_v)}"
    )


if __name__ == "__main__":
    main()
