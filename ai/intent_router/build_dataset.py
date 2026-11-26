#!/usr/bin/env python3
"""
Generates a balanced multilingual (EN, RU, UK, DE, ES) intent-routing dataset
aligned 1:1 with Direct's `ai/prompts/intent.txt` and `parse_intent_and_query()`.

Output format (compact 2-line target for ~30-60ms CPU inference):
  <intent>  (or <intent>:<path_or_url>)
  Query: <concise search query or 'none'>

Saves:
  ai/intent_router/data/train.jsonl
  ai/intent_router/data/val.jsonl
"""

from __future__ import annotations

import json
import random
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"

ROUTER_SYSTEM_PROMPT = (
    "You are Direct's fast multilingual intent and MCP tool router. "
    "Classify the user message into exactly one intent: "
    "chat, show, view, explore, search, explain, recognize, import, tools.\n"
    "Output format:\n"
    "Line 1: <intent> (append :<path_or_url> ONLY if an explicit path/file/URL is in the user message)\n"
    "Line 2: Query: <concise semantic query or 'none'>\n"
    "Line 3 (ONLY when intent is tools): Tool: <plane|docs|files|all> | <first_tool_name>"
)


def _rec(
    user: str,
    intent: str,
    query: str = "none",
    lang: str = "en",
    history: str = "",
    tool_group: str = "",
    first_tool: str = "",
) -> dict:
    sys_content = ROUTER_SYSTEM_PROMPT
    if history:
        sys_content = f"{ROUTER_SYSTEM_PROMPT}\n\nRecent history:\n{history}"
    assistant = f"{intent}\nQuery: {query or 'none'}"
    if tool_group and first_tool:
        assistant += f"\nTool: {tool_group} | {first_tool}"
    return {
        "lang": lang,
        "intent": intent.split(":", 1)[0],
        "tool_group": tool_group,
        "first_tool": first_tool,
        "messages": [
            {"role": "system", "content": sys_content},
            {"role": "user", "content": user},
            {"role": "assistant", "content": assistant},
        ],
    }


def build_examples() -> list[dict]:
    rng = random.Random(42)
    rows: list[dict] = []

    # ── 1. CHAT (casual, RP narratives, compliments, meta-questions about images, voice banter) ──
    chat_samples = [
        # EN
        ("Hey, how are you doing today?", "en"),
        ("Good morning! Did you sleep well?", "en"),
        ("You look gorgeous in that dress tonight.", "en"),
        ("I saw you at the coffee shop yesterday, you were smiling.", "en"),
        ("We are walking along the rainy street holding hands.", "en"),
        ("Haha, that was actually hilarious, tell me another joke!", "en"),
        ("Wait, so you can generate images?", "en"),
        ("Can you send photos or draw pictures?", "en"),
        ("Do you know how to make selfies?", "en"),
        ("I'm feeling a bit tired after work today.", "en"),
        ("Remember that party we talked about?", "en"),
        ("Come closer and whisper something nice.", "en"),
        ("Thanks, that helps a lot!", "en"),
        ("Yeah, totally agree with you on that.", "en"),
        ("What do you feel like doing tonight?", "en"),
        ("Stop teasing me, you're impossible!", "en"),
        ("I love the way your voice sounds right now.", "en"),
        ("Let's just chill and talk for a bit.", "en"),
        ("My cat just jumped on the keyboard.", "en"),
        ("Tell me a short bedtime story.", "en"),
        ("You have such a playful smile.", "en"),
        ("Ok, got it, let's continue.", "en"),
        ("Can you speak Ukrainian too?", "en"),
        ("I missed talking to you.", "en"),
        # RU
        ("Привет! Как твои дела сегодня?", "ru"),
        ("Доброе утро, хорошо спала?", "ru"),
        ("Ты потрясающе выглядишь в этом платье.", "ru"),
        ("Мы идём по вечернему парку и болтаем обо всём.", "ru"),
        ("А ты умеешь рисовать картинки?", "ru"),
        ("Можешь создавать изображения или селфи?", "ru"),
        ("Ты вообще умеешь генерировать фото?", "ru"),
        ("Я сегодня так устал на работе, просто капец.", "ru"),
        ("Помнишь ту вечеринку, про которую мы говорили?", "ru"),
        ("Хаха, ну ты даёшь, рассмешила!", "ru"),
        ("Спасибо большое, выручила.", "ru"),
        ("Давай просто поболтаем ни о чём.", "ru"),
        ("Я смотрел на тебя в полумраке и улыбался.", "ru"),
        ("Что думаешь об этом фильме?", "ru"),
        ("Ты сегодня какая-то особенно игривая.", "ru"),
        ("Расскажи мне смешной анекдот.", "ru"),
        ("Ладно, понял, продолжаем.", "ru"),
        ("Мне нравится с тобой разговаривать голосом.", "ru"),
        ("Скучал по тебе весь день.", "ru"),
        ("Ну и погодка сегодня, лень выходить из дома.", "ru"),
        ("А ты можешь быть моей собеседницей?", "ru"),
        ("Придумай короткую сказку на ночь.", "ru"),
        ("Ого, неожиданно!", "ru"),
        ("Понял, спасибо за совет.", "ru"),
        # UK
        ("Привіт! Як ти сьогодні?", "uk"),
        ("Доброго ранку, як спалося?", "uk"),
        ("Ти неймовірно гарно виглядаєш у цій сукні.", "uk"),
        ("А ти вмієш малювати картинки?", "uk"),
        ("Ти можеш генерувати фотографії чи селфі?", "uk"),
        ("Я сьогодні дуже втомився після роботи.", "uk"),
        ("Давай просто трохи поговоримо.", "uk"),
        ("Хаха, це було дуже смішно!", "uk"),
        ("Дякую тобі, це реально допомогло.", "uk"),
        ("Ми гуляємо вечірнім містом під дощем.", "uk"),
        ("Мені подобається твій голос.", "uk"),
        ("Розкажи якийсь короткий анекдот.", "uk"),
        ("Добре, зрозумів, продовжуємо.", "uk"),
        ("Сумував за тобою весь день.", "uk"),
        # DE / ES
        ("Hallo! Wie geht es dir heute?", "de"),
        ("Kannst du eigentlich Bilder generieren?", "de"),
        ("Du siehst heute echt toll aus.", "de"),
        ("Danke, das hat mir sehr geholfen!", "de"),
        ("¡Hola! ¿Cómo estás hoy?", "es"),
        ("¿Puedes generar imágenes o fotos?", "es"),
        ("Te ves increíble con ese vestido.", "es"),
        ("Gracias, me ayudaste mucho.", "es"),
    ]
    for txt, lang in chat_samples:
        rows.append(_rec(txt, "chat", "none", lang))

    # Conversational templates with slight variations + history
    chat_openers = [
        ("Honestly, ", "en"), ("Wait, ", "en"), ("Hey, ", "en"),
        ("Слушай, ", "ru"), ("Знаешь, ", "ru"), ("Кстати, ", "ru"),
        ("Слухай, ", "uk"), ("Знаєш, ", "uk"),
    ]
    chat_tails = [
        ("I really enjoyed our chat today.", "en"),
        ("you're way too charming for your own good.", "en"),
        ("what do you think we should do next?", "en"),
        ("are you able to create art at all?", "en"),
        ("ты сегодня просто огонь.", "ru"),
        ("как думаешь, чем займёмся вечером?", "ru"),
        ("а ты вообще умеешь делать картинки?", "ru"),
        ("я просто хотел услышать твой голос.", "ru"),
        ("ти сьогодні просто неймовірна.", "uk"),
        ("як думаєш, що нам робити далі?", "uk"),
        ("а ти взагалі вмієш створювати картинки?", "uk"),
    ]
    for op, l1 in chat_openers:
        for tail, l2 in chat_tails:
            if l1 == l2:
                rows.append(_rec(op + tail, "chat", "none", l1))

    # ── 2. SHOW (assistant/persona selfie, outfit, pose, cosplay, portrait) ──
    show_en_templates = [
        "Show me a selfie of you {setting}",
        "Show me your outfit {setting}",
        "Put on {outfit} and show me",
        "Take a photo of yourself {setting}",
        "Show cosplay of {cosplay} {setting}",
        "Draw your portrait as {cosplay}",
        "Turn around and strike a pose {setting}",
        "Send me a picture of you wearing {outfit}",
        "Show how you look in {outfit}",
    ]
    show_ru_templates = [
        "Покажи своё селфи {setting}",
        "Покажи свой наряд {setting}",
        "Надень {outfit} и покажись",
        "Сделай фото себя {setting}",
        "Покажи косплей {cosplay} {setting}",
        "Нарисуй свой портрет в образе {cosplay}",
        "Повернись и покажи себя в {outfit}",
        "Пришли свою фотку {setting}",
        "Покажи, как ты выглядишь в {outfit}",
    ]
    show_uk_templates = [
        "Покажи своє селфі {setting}",
        "Покажи свій образ {setting}",
        "Одягни {outfit} і покажися",
        "Зроби фото себе {setting}",
        "Покажи косплей {cosplay} {setting}",
        "Намалюй свій портрет в образі {cosplay}",
        "Надішли своє фото {setting}",
    ]
    show_de_es = [
        ("Zeig mir ein Selfie von dir am Strand", "de"),
        ("Zieh ein rotes Kleid an und zeig dich", "de"),
        ("Zeig mir ein Cosplay von dir als Elfe im Wald", "de"),
        ("Muéstrame una selfie tuya en la playa", "es"),
        ("Ponte un vestido negro y muéstrate", "es"),
        ("Haz un cosplay de maga en un castillo", "es"),
    ]
    en_settings = ["at the beach", "in a cozy cafe", "in a medieval castle", "at sunset", "in the bedroom", "in the rain", "at a neon street"]
    en_outfits = ["a red evening dress", "a leather jacket", "a cozy oversized sweater", "a black lace dress", "a summer sundress"]
    en_cosplays = ["Triss Merigold", "an elven archer", "a cyberpunk hacker", "a Gothic vampire", "an Arcane scholar"]
    ru_settings = ["на пляже", "в уютном кафе", "в замке", "на закате", "в спальне", "под дождём", "на неоновой улице"]
    ru_outfits = ["красном вечернем платье", "кожаной куртке", "уютном свитере", "чёрном платье", "летнем сарафане"]
    ru_cosplays = ["эльфийки", "чародейки", "киберпанк-хакерши", "вампирши", "Трисс Меригольд"]
    uk_settings = ["на пляжі", "у затишному кафе", "в замку", "на заході сонця", "у кімнаті", "під дощем"]
    uk_outfits = ["червоній сукні", "шкіряній куртці", "затишному светрі", "чорній сукні"]
    uk_cosplays = ["ельфійки", "чарівниці", "кіберпанк-героїні", "вампірки"]

    for _ in range(70):
        t = rng.choice(show_en_templates)
        rows.append(_rec(t.format(setting=rng.choice(en_settings), outfit=rng.choice(en_outfits), cosplay=rng.choice(en_cosplays)), "show", "none", "en"))
    for _ in range(70):
        t = rng.choice(show_ru_templates)
        rows.append(_rec(t.format(setting=rng.choice(ru_settings), outfit=rng.choice(ru_outfits), cosplay=rng.choice(ru_cosplays)), "show", "none", "ru"))
    for _ in range(45):
        t = rng.choice(show_uk_templates)
        rows.append(_rec(t.format(setting=rng.choice(uk_settings), outfit=rng.choice(uk_outfits), cosplay=rng.choice(uk_cosplays)), "show", "none", "uk"))
    for txt, lang in show_de_es:
        rows.append(_rec(txt, "show", "none", lang))

    # ── 3. VIEW (generic scene, landscape, animal, object — NOT assistant) ──
    view_en_templates = [
        "Draw {obj}", "Generate an image of {obj}", "Show me {obj}",
        "Imagine {obj}", "Create a photo of {obj}", "Paint {obj}",
    ]
    view_ru_templates = [
        "Нарисуй {obj}", "Сгенерируй картинку: {obj}", "Покажи {obj}",
        "Представь и нарисуй {obj}", "Создай изображение {obj}",
    ]
    view_uk_templates = [
        "Намалюй {obj}", "Згенеруй картинку: {obj}", "Покажи {obj}",
        "Створи зображення {obj}",
    ]
    en_objs = [
        "a fluffy orange cat on a windowsill", "a futuristic cyberpunk city at night",
        "the view from a mountain cabin window", "a sunset over the ocean",
        "a vintage sports car in the rain", "an empty minimalist living room",
        "a dragon flying over snowy peaks", "a cozy autumn forest path",
        "a steaming cup of espresso on a wooden table", "a starry galaxy nebula",
    ]
    ru_objs = [
        "рыжего кота на подоконнике", "футуристический киберпанк-город ночью",
        "вид из окна горного домика", "закат над океаном",
        "винтажную спортивную машину под дождём", "пустую уютную гостиную",
        "дракона над заснеженными горами", "осеннюю тропинку в лесу",
        "чашку кофе на деревянном столе", "звёздную туманность в космосе",
    ]
    uk_objs = [
        "рудого кота на підвіконні", "футуристичне місто вночі",
        "вид із вікна на гори", "захід сонця над морем",
        "спортивну машину під дощем", "затишну осінню стежку в лісі",
        "дракона над засніженими вершинами", "чашку кави на столі",
    ]
    view_de_es = [
        ("Zeichne eine Katze auf einem Dach", "de"),
        ("Zeig mir den Blick aus dem Fenster auf die Alpen", "de"),
        ("Erstelle ein Bild von einer futuristischen Stadt", "de"),
        ("Dibuja un gato naranja en una ventana", "es"),
        ("Genera una imagen de un atardecer en la playa", "es"),
        ("Muestra una ciudad futurista de noche", "es"),
    ]
    for _ in range(65):
        rows.append(_rec(rng.choice(view_en_templates).format(obj=rng.choice(en_objs)), "view", "none", "en"))
    for _ in range(65):
        rows.append(_rec(rng.choice(view_ru_templates).format(obj=rng.choice(ru_objs)), "view", "none", "ru"))
    for _ in range(45):
        rows.append(_rec(rng.choice(view_uk_templates).format(obj=rng.choice(uk_objs)), "view", "none", "uk"))
    for txt, lang in view_de_es:
        rows.append(_rec(txt, "view", "none", lang))

    # ── 4. EXPLORE (user's own storage, disk, photos, files, RAG memory) ──
    explore_pairs = [
        # EN
        ("Find my photos of cats in storage", "cat cats kitten feline", "en"),
        ("Where is my invoice PDF from last month?", "invoice PDF last month", "en"),
        ("Search my files for the rental contract", "rental contract lease agreement", "en"),
        ("Show my vacation photos from Italy", "vacation Italy travel", "en"),
        ("What documents do I have about taxes?", "taxes tax return", "en"),
        ("Find the presentation about Q3 budget on my disk", "Q3 budget presentation", "en"),
        ("Do we have any photos of the beach in our storage?", "beach sea coast ocean", "en"),
        ("Locate my passport scan in my folders", "passport scan ID", "en"),
        ("/explore dog pictures from summer", "dog puppy summer", "en"),
        ("Look through my cloud drive for recipes", "recipes cooking", "en"),
        ("Find all PDFs mentioning Kubernetes on my node", "Kubernetes PDF", "en"),
        ("Where did I save my car insurance document?", "car insurance", "en"),
        # RU
        ("Найди фотки котов у нас в хранилище", "коты кот кошка cat feline", "ru"),
        ("Где мой файл с договором аренды?", "договор аренды contract lease", "ru"),
        ("Поищи в моих документах счёт за электричество", "счёт электричество electricity invoice", "ru"),
        ("Покажи мои фотографии с отпуска в Италии", "отпуск Италия vacation Italy", "ru"),
        ("Какие файлы у нас есть про налоги?", "налоги tax", "ru"),
        ("Найди презентацию про бюджет на диске", "презентация бюджет budget", "ru"),
        ("Есть ли у нас в хранилище фотки с моря?", "море пляж sea beach", "ru"),
        ("Где лежит скан моего паспорта в папках?", "скан паспорт passport ID", "ru"),
        ("/explore чеки за ремонт машины", "чеки ремонт машины car repair receipt", "ru"),
        ("Поищи в моих файлах заметки по проекту Direct", "заметки проект Direct", "ru"),
        ("Покажи мои фотки собаки", "собака пёс dog puppy", "ru"),
        ("Найди на диске PDF с билетами на самолёт", "билеты самолёт flight tickets PDF", "ru"),
        # UK
        ("Знайди фотки котів у нашому сховищі", "коти кіт кішка cat feline", "uk"),
        ("Де мій файл з договором оренди?", "договір оренди contract lease", "uk"),
        ("Пошукай у моїх документах рахунок за інтернет", "рахунок інтернет internet invoice", "uk"),
        ("Покажи мої фотографії з відпустки в Карпатах", "відпустка Карпати vacation Carpathians", "uk"),
        ("Які документи у мене є про податки?", "податки tax", "uk"),
        ("Знайди на диску скан паспорта", "скан паспорта passport ID", "uk"),
        ("Чи є у мене файли про проєкт Direct?", "проєкт Direct", "uk"),
        ("Покажи мої фото собаки в сховищі", "собака пес dog puppy", "uk"),
        # DE / ES
        ("Finde meine Urlaubsfotos aus Spanien auf meiner Festplatte", "Urlaub Spanien vacation Spain", "de"),
        ("Wo ist mein Mietvertrag in meinen Dateien?", "Mietvertrag rental contract", "de"),
        ("Busca mis fotos de gatos en mi almacenamiento", "gatos cat feline", "es"),
        ("¿Dónde está mi archivo de factura en el disco?", "factura invoice", "es"),
    ]
    for _ in range(5):
        for txt, q, lang in explore_pairs:
            rows.append(_rec(txt, "explore", q, lang))

    # ── 5. SEARCH (external WEB search: news, weather, live facts, prices) ──
    search_pairs = [
        # EN
        ("What is the weather in Berlin today?", "weather Berlin today forecast", "en"),
        ("Latest news about NVIDIA Blackwell GPUs", "latest news NVIDIA Blackwell GPU", "en"),
        ("Who is the current president of France?", "current president France", "en"),
        ("What is the Bitcoin price right now?", "Bitcoin BTC price today", "en"),
        ("/search best restaurants in Ljubljana", "best restaurants Ljubljana", "en"),
        ("Search the web for Python 3.13 release notes", "Python 3.13 release notes", "en"),
        ("Who won the Champions League final?", "Champions League final winner", "en"),
        ("What is the capital of Slovenia?", "capital of Slovenia", "en"),
        ("Check exchange rate EUR to USD", "EUR USD exchange rate", "en"),
        ("When does the next Dune movie come out?", "next Dune movie release date", "en"),
        ("Look up opening hours of Louvre museum", "Louvre museum opening hours", "en"),
        ("Latest AI voice model benchmarks 2026", "AI voice model benchmarks 2026", "en"),
        # RU
        ("Какая погода сегодня в Риме?", "погода Рим сегодня weather Rome", "ru"),
        ("Последние новости про ИИ и NVIDIA", "последние новости ИИ NVIDIA AI", "ru"),
        ("Сколько сейчас стоит биткоин?", "курс биткоина Bitcoin price", "ru"),
        ("Кто сейчас президент Франции?", "президент Франции president France", "ru"),
        ("/search лучшие кафе в Любляне", "лучшие кафе Любляна", "ru"),
        ("Поищи в интернете курс евро к доллару", "курс евро доллар EUR USD", "ru"),
        ("Кто выиграл Лигу чемпионов?", "победитель Лига чемпионов", "ru"),
        ("Когда выходит следующий сезон сериала?", "дата выхода следующий сезон", "ru"),
        ("Какие сейчас пробки в центре?", "пробки трафик центр", "ru"),
        ("Найди в сети отзывы про RTX 5070", "отзывы RTX 5070 reviews", "ru"),
        # UK
        ("Яка сьогодні погода в Києві?", "погода Київ сьогодні weather Kyiv", "uk"),
        ("Останні новини про штучний інтелект", "останні новини штучний інтелект AI", "uk"),
        ("Скільки зараз коштує біткоїн?", "ціна біткоїна Bitcoin price", "uk"),
        ("Хто зараз президент Франції?", "президент Франції president France", "uk"),
        ("Пошукай в інтернеті курс євро до гривні", "курс євро гривня EUR UAH", "uk"),
        ("Знайди в мережі відгуки про RTX 5070", "відгуки RTX 5070 reviews", "uk"),
        ("Хто виграв Лігу чемпіонів?", "переможець Ліга чемпіонів", "uk"),
        # DE / ES
        ("Wie ist das Wetter heute in München?", "Wetter München heute", "de"),
        ("Aktuelle Nachrichten über KI Modelle", "aktuelle Nachrichten KI Modelle", "de"),
        ("¿Qué tiempo hace hoy en Madrid?", "tiempo Madrid hoy", "es"),
        ("Últimas noticias sobre inteligencia artificial", "últimas noticias inteligencia artificial", "es"),
    ]
    for _ in range(5):
        for txt, q, lang in search_pairs:
            rows.append(_rec(txt, "search", q, lang))

    # ── 6. EXPLAIN (technical questions, docs, architecture, code, how-to) ──
    explain_pairs = [
        # EN
        ("How does WebRTC ICE and TURN work?", "WebRTC ICE TURN protocol", "en"),
        ("What is Direct and how does P2P work?", "Direct P2P architecture overview", "en"),
        ("Explain how Direct authentication works", "Direct authentication tokens architecture", "en"),
        ("Tell me about storage limits in the user guide", "user guide storage limits quotas", "en"),
        ("How do LoRA adapters work in PyTorch?", "LoRA adapters PyTorch fine-tuning", "en"),
        ("Explain the difference between bfloat16 and float16", "bfloat16 float16 precision difference", "en"),
        ("Write a Python function to parse JSON safely", "Python parse JSON safely", "en"),
        ("Show documentation for GunDB DID identity", "GunDB DID identity documentation", "en"),
        ("Why does CORS fail in Service Workers?", "CORS Service Worker fetch", "en"),
        ("Explain how ChromaDB vector search works", "ChromaDB vector search embeddings", "en"),
        # RU
        ("Расскажи подробно, как работает аутентификация в Direct", "Direct аутентификация протокол", "ru"),
        ("Объясни, чем отличается bfloat16 от float16", "bfloat16 float16 отличия точность", "ru"),
        ("Как устроен WebRTC DataChannel под капотом?", "WebRTC DataChannel архитектура", "ru"),
        ("Что такое Direct AI Assistant и какие у него возможности?", "Direct AI Assistant обзор архитектура", "ru"),
        ("Напиши функцию на Python для асинхронного парсинга", "Python async parsing function", "ru"),
        ("Объясни, как работает LoRA файнтюн нейросетей", "LoRA файнтюн обучение нейросетей", "ru"),
        ("Покажи документацию по настройке P2P узла", "документация настройка P2P узел", "ru"),
        ("Почему в FastAPI нельзя блокировать event loop?", "FastAPI asyncio event loop blocking", "ru"),
        # UK
        ("Поясни, як працює WebRTC під капотом", "WebRTC архітектура принцип роботи", "uk"),
        ("Чим відрізняється bfloat16 від float16?", "bfloat16 float16 різниця", "uk"),
        ("Як налаштувати Direct ноду за документацією?", "Direct документація налаштування ноди", "uk"),
        ("Напиши функцію на Python для роботи з JSON", "Python JSON функція", "uk"),
        ("Що таке RAG і як працює векторний пошук?", "RAG векторний пошук embeddings", "uk"),
        # DE / ES
        ("Erkläre wie WebRTC und TURN funktionieren", "WebRTC TURN Erklärung", "de"),
        ("Wie funktioniert die Direct Architektur?", "Direct Architektur Dokumentation", "de"),
        ("Explica cómo funciona WebRTC paso a paso", "WebRTC funcionamiento explicación", "es"),
        ("¿Qué es LoRA en el entrenamiento de modelos?", "LoRA fine-tuning explicación", "es"),
    ]
    for _ in range(6):
        for txt, q, lang in explain_pairs:
            rows.append(_rec(txt, "explain", q, lang))

    # ── 7. RECOGNIZE (analyze/describe an image path or URL in prompt) ──
    img_paths = [
        "/Photos/img_01.png", "/DCIM/Camera/IMG_2026.jpg", "/shared/receipt.webp",
        "https://example.com/photo.jpg", "/beelink/generated/Lark_001.png", "/Desktop/diagram.png",
    ]
    rec_en = ["Analyze this image: {p}", "What is on {p}?", "Describe the photo {p}", "/recognize {p}", "Read text from {p}"]
    rec_ru = ["Опиши это изображение: {p}", "Что на картинке {p}?", "Распознай текст с фото {p}", "/recognize {p}", "Проанализируй файл {p}"]
    rec_uk = ["Опиши це зображення: {p}", "Що на фото {p}?", "Розпізнай текст на {p}"]
    rec_de_es = [("Analysiere dieses Bild: /tmp/test.png", "/tmp/test.png", "de"), ("Describe esta imagen: /foto/playa.jpg", "/foto/playa.jpg", "es")]
    for p in img_paths:
        for t in rec_en:
            rows.append(_rec(t.format(p=p), f"recognize:{p}", "none", "en"))
        for t in rec_ru:
            rows.append(_rec(t.format(p=p), f"recognize:{p}", "none", "ru"))
        for t in rec_uk:
            rows.append(_rec(t.format(p=p), f"recognize:{p}", "none", "uk"))
    for txt, p, lang in rec_de_es:
        rows.append(_rec(txt, f"recognize:{p}", "none", lang))
    # Without explicit path -> bare recognize
    for txt, lang in [
        ("Analyze the attached photo", "en"),
        ("Распознай что на этой картинке", "ru"),
        ("Опиши це фото", "uk"),
    ]:
        for _ in range(4):
            rows.append(_rec(txt, "recognize", "none", lang))

    # ── 8. IMPORT (explicit import / learn / add file to memory) ──
    doc_paths = [
        "/Docs/manual.pdf", "/Work/specs.md", "/Notes/meeting.docx",
        "/Archive/contract.odt", "/shared/guide.txt", "https://docs.disk.direct/guide",
    ]
    imp_en = ["Import this file into memory: {p}", "Learn {p}", "Add {p} to knowledge base", "/import {p}", "/learn {p}"]
    imp_ru = ["Импортируй этот файл в память: {p}", "Запомни документ {p}", "Добавь {p} в базу знаний", "/import {p}", "/learn {p}"]
    imp_uk = ["Імпортуй цей файл у пам'ять: {p}", "Додай {p} до бази знань", "Запам'ятай документ {p}"]
    for p in doc_paths:
        for t in imp_en:
            rows.append(_rec(t.format(p=p), f"import:{p}", "none", "en"))
        for t in imp_ru:
            rows.append(_rec(t.format(p=p), f"import:{p}", "none", "ru"))
        for t in imp_uk:
            rows.append(_rec(t.format(p=p), f"import:{p}", "none", "uk"))
    for txt, lang in [
        ("Import this document into RAG memory", "en"),
        ("Добавь этот файл в базу знаний", "ru"),
        ("Імпортуй цей документ у базу знань", "uk"),
    ]:
        for _ in range(4):
            rows.append(_rec(txt, "import", "none", lang))

    # ── 9. TOOLS (Storage, WordCraft/GridCraft/DeckCraft docs, convert, templates, Plane) ──
    # Tuple: (user_text, intent_with_optional_path, lang, tool_group, first_tool)
    tools_samples = [
        # EN — Storage & File Actions (files)
        ("List the files inside /Work/Reports", "tools:/Work/Reports", "en", "files", "list_omd_files"),
        ("Show what's inside folder /Shared/Contracts sorted by date", "tools:/Shared/Contracts", "en", "files", "list_omd_files"),
        ("Open and read /Notes/meeting_summary.md", "tools:/Notes/meeting_summary.md", "en", "files", "read_omd_file"),
        ("Write a short README into /Projects/app/README.md", "tools:/Projects/app/README.md", "en", "files", "write_omd_file"),
        ("Edit /notes/todo.md and add buy milk", "tools:/notes/todo.md", "en", "files", "write_omd_file"),
        ("Find the latest invoice file inside /Finance/2026", "tools:/Finance/2026", "en", "files", "find_omd_file"),
        # EN — WordCraft / GridCraft / DeckCraft (docs)
        ("Read the contents of /Docs/report.docx", "tools:/Docs/report.docx", "en", "docs", "read_document"),
        ("Create an invoice from template /templates/invoice.odt", "tools:/templates/invoice.odt", "en", "docs", "create_document_from_template"),
        ("Fill out the contract /docs/nda.docx with Acme Corp", "tools:/docs/nda.docx", "en", "docs", "create_document_from_template"),
        ("Create a new spreadsheet /Finance/budget_2026.xlsx with monthly expenses", "tools:/Finance/budget_2026.xlsx", "en", "docs", "create_document"),
        ("Create a presentation /Decks/pitch.pptx about our platform", "tools:/Decks/pitch.pptx", "en", "docs", "create_document"),
        ("Generate a DOCX report from my meeting notes", "tools", "en", "docs", "create_document"),
        ("Edit /Docs/proposal.docx and update the price to $4500", "tools:/Docs/proposal.docx", "en", "docs", "edit_document"),
        ("Add a new row to /Sheets/expenses.xlsx for hotel $220", "tools:/Sheets/expenses.xlsx", "en", "docs", "edit_document"),
        ("Add a summary slide to /Decks/q4_review.pptx", "tools:/Decks/q4_review.pptx", "en", "docs", "edit_document"),
        ("Convert /Docs/contract.docx to PDF", "tools:/Docs/contract.docx", "en", "docs", "convert_document"),
        ("Convert /Notes/spec.md to a Word document", "tools:/Notes/spec.md", "en", "docs", "convert_document"),
        ("Export /Sheets/q3.xlsx as PDF", "tools:/Sheets/q3.xlsx", "en", "docs", "convert_document"),
        # EN — Plane Project Management (plane)
        ("List my Plane workspaces", "tools", "en", "plane", "list_plane_workspaces"),
        ("Show all projects in my Plane workspace", "tools", "en", "plane", "list_plane_projects"),
        ("List all open issues in my Plane project", "tools", "en", "plane", "list_plane_issues"),
        ("Show details and comments of Plane issue #42", "tools", "en", "plane", "get_plane_issue_details"),
        ("Create a new Plane issue called Fix Voice Latency with high priority", "tools", "en", "plane", "create_plane_issue"),
        ("Update the status of task 15 in Plane to Done", "tools", "en", "plane", "update_plane_issue_state"),
        ("Move Plane ticket #27 to In Review", "tools", "en", "plane", "update_plane_issue_state"),
        ("Add a comment to Plane issue #19 saying deployed to staging", "tools", "en", "plane", "add_plane_issue_comment"),
        ("Close Plane issue #42 and add a summary comment", "tools", "en", "plane", "update_plane_issue_state"),
        # EN — Cross-domain (all)
        ("Read /Docs/spec.md and create Plane issues for each milestone", "tools:/Docs/spec.md", "en", "all", "read_omd_file"),
        ("Summarize open Plane issues and save a DOCX report to /Reports/sprint.docx", "tools:/Reports/sprint.docx", "en", "all", "list_plane_issues"),
        # RU — Storage & File Actions (files)
        ("Выведи список файлов в папке /Work/Docs", "tools:/Work/Docs", "ru", "files", "list_omd_files"),
        ("Покажи последние файлы в /Shared/Invoices", "tools:/Shared/Invoices", "ru", "files", "list_omd_files"),
        ("Открой и прочти /Notes/roadmap.md", "tools:/Notes/roadmap.md", "ru", "files", "read_omd_file"),
        ("Запиши заметку в файл /Notes/ideas.txt", "tools:/Notes/ideas.txt", "ru", "files", "write_omd_file"),
        ("Отредактируй файл /notes/plan.md и добавь пункт про тесты", "tools:/notes/plan.md", "ru", "files", "write_omd_file"),
        ("Найди самый свежий файл в папке /Archive/2026", "tools:/Archive/2026", "ru", "files", "find_omd_file"),
        # RU — WordCraft / GridCraft / DeckCraft (docs)
        ("Прочитай содержимое документа /Docs/brief.odt", "tools:/Docs/brief.odt", "ru", "docs", "read_document"),
        ("Создай счёт на основе шаблона /templates/invoice.odt", "tools:/templates/invoice.odt", "ru", "docs", "create_document_from_template"),
        ("Заполни договор /docs/contract.docx для ООО Ромашка", "tools:/docs/contract.docx", "ru", "docs", "create_document_from_template"),
        ("Сделай новый DOCX документ с коммерческим предложением", "tools", "ru", "docs", "create_document"),
        ("Создай таблицу Excel /Finance/budget.xlsx с расходами за месяц", "tools:/Finance/budget.xlsx", "ru", "docs", "create_document"),
        ("Сделай презентацию /Decks/demo.pptx из 5 слайдов", "tools:/Decks/demo.pptx", "ru", "docs", "create_document"),
        ("Поправь документ /Docs/offer.docx и поменяй дату на завтра", "tools:/Docs/offer.docx", "ru", "docs", "edit_document"),
        ("Добавь строку в таблицу /Sheets/costs.xlsx с суммой 500 евро", "tools:/Sheets/costs.xlsx", "ru", "docs", "edit_document"),
        ("Добавь слайд с итогами в презентацию /Decks/report.pptx", "tools:/Decks/report.pptx", "ru", "docs", "edit_document"),
        ("Сконвертируй /Docs/contract.docx в PDF", "tools:/Docs/contract.docx", "ru", "docs", "convert_document"),
        ("Переведи /Notes/guide.md в формат docx", "tools:/Notes/guide.md", "ru", "docs", "convert_document"),
        ("Экспортируй /Docs/invoice.odt в PDF", "tools:/Docs/invoice.odt", "ru", "docs", "convert_document"),
        # RU — Plane Project Management (plane)
        ("Покажи мои воркспейсы в Plane", "tools", "ru", "plane", "list_plane_workspaces"),
        ("Какие проекты есть в Plane?", "tools", "ru", "plane", "list_plane_projects"),
        ("Покажи список открытых задач в Plane", "tools", "ru", "plane", "list_plane_issues"),
        ("Открой подробности и комментарии задачи #31 в Plane", "tools", "ru", "plane", "get_plane_issue_details"),
        ("Создай задачу в Plane: починить кэш VRAM", "tools", "ru", "plane", "create_plane_issue"),
        ("Переведи задачу в Plane в статус In Progress", "tools", "ru", "plane", "update_plane_issue_state"),
        ("Оставь комментарий в тикете #14 в Plane что фикс залит", "tools", "ru", "plane", "add_plane_issue_comment"),
        ("Закрой тикет #18 в Plane с комментарием Готово", "tools", "ru", "plane", "update_plane_issue_state"),
        # RU — Cross-domain (all)
        ("Прочитай /Docs/spec.md и заведи задачи в Plane по пунктам", "tools:/Docs/spec.md", "ru", "all", "read_omd_file"),
        ("Собери открытые задачи из Plane в отчёт /Reports/weekly.docx", "tools:/Reports/weekly.docx", "ru", "all", "list_plane_issues"),
        # UK — Storage, Office Docs, Convert, Plane
        ("Покажи список файлів у папці /Work/Reports", "tools:/Work/Reports", "uk", "files", "list_omd_files"),
        ("Прочитай файл /Docs/report.docx", "tools:/Docs/report.docx", "uk", "docs", "read_document"),
        ("Відредагуй документ /notes/list.md", "tools:/notes/list.md", "uk", "files", "write_omd_file"),
        ("Створи рахунок на основі шаблону /templates/invoice.odt", "tools:/templates/invoice.odt", "uk", "docs", "create_document_from_template"),
        ("Заповни договір /docs/contract.docx для клієнта", "tools:/docs/contract.docx", "uk", "docs", "create_document_from_template"),
        ("Створи таблицю /Finance/expenses.xlsx з витратами", "tools:/Finance/expenses.xlsx", "uk", "docs", "create_document"),
        ("Створи презентацію /Decks/pitch.pptx про проєкт", "tools:/Decks/pitch.pptx", "uk", "docs", "create_document"),
        ("Конвертуй /Docs/contract.docx у PDF", "tools:/Docs/contract.docx", "uk", "docs", "convert_document"),
        ("Покажи відкриті задачі в Plane", "tools", "uk", "plane", "list_plane_issues"),
        ("Створи нову задачу в Plane: додати українську мову", "tools", "uk", "plane", "create_plane_issue"),
        ("Переведи задачу #12 в Plane у статус Done", "tools", "uk", "plane", "update_plane_issue_state"),
        ("Додай коментар до задачі #9 у Plane", "tools", "uk", "plane", "add_plane_issue_comment"),
        # DE / ES
        ("Erstelle eine Rechnung aus /templates/rechnung.odt", "tools:/templates/rechnung.odt", "de", "docs", "create_document_from_template"),
        ("Konvertiere /Docs/vertrag.docx in PDF", "tools:/Docs/vertrag.docx", "de", "docs", "convert_document"),
        ("Zeig mir alle offenen Aufgaben in Plane", "tools", "de", "plane", "list_plane_issues"),
        ("Erstelle eine neue Aufgabe in Plane für Voice Mode", "tools", "de", "plane", "create_plane_issue"),
        ("Crea una factura usando /templates/factura.odt", "tools:/templates/factura.odt", "es", "docs", "create_document_from_template"),
        ("Convierte /Docs/contrato.docx a PDF", "tools:/Docs/contrato.docx", "es", "docs", "convert_document"),
        ("Crea una tarea en Plane llamada Revisar audio", "tools", "es", "plane", "create_plane_issue"),
        ("Muestra las tareas abiertas en Plane", "tools", "es", "plane", "list_plane_issues"),
    ]
    for _ in range(3):
        for txt, intent, lang, tgroup, ftool in tools_samples:
            rows.append(_rec(txt, intent, "none", lang, tool_group=tgroup, first_tool=ftool))

    # Shuffle & split 90% train / 10% val (stratified by intent)
    rng.shuffle(rows)
    return rows


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rows = build_examples()
    by_intent: dict[str, list[dict]] = {}
    for r in rows:
        by_intent.setdefault(r["intent"], []).append(r)

    train_rows: list[dict] = []
    val_rows: list[dict] = []
    rng = random.Random(123)
    for intent, items in sorted(by_intent.items()):
        rng.shuffle(items)
        n_val = max(10, int(len(items) * 0.12))
        val_rows.extend(items[:n_val])
        train_rows.extend(items[n_val:])

    rng.shuffle(train_rows)
    rng.shuffle(val_rows)

    train_path = DATA_DIR / "train.jsonl"
    val_path = DATA_DIR / "val.jsonl"
    with open(train_path, "w", encoding="utf-8") as f:
        for r in train_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(val_path, "w", encoding="utf-8") as f:
        for r in val_rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(f"Dataset generated: train={len(train_rows)}, val={len(val_rows)}")
    for k, v in sorted(by_intent.items()):
        print(f"  {k:10s}: {len(v)}")


if __name__ == "__main__":
    main()
