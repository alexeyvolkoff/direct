<script>
  import { createEventDispatcher } from "svelte";
  import { _, locale } from "../lib/i18n/index.js";

  export let personality = "";
  export let personaName = "";
  export let personaTitle = "";
  export let traits = null;
  export let lightTheme = false;

  const dispatch = createEventDispatcher();

  const ARCHETYPES = [
    {
      id: "playful",
      icon: "😈",
      labelKey: "lore_arch_playful",
      en: "Playful & Teasing",
      ru: "Игривая и дерзкая",
      descEn: "playful, quick-witted, loves lighthearted teasing and mischievous banter, keeps every conversation sparkling with cheeky humor",
      descRu: "игривая, остроумная, любит лёгкий флирт и задорные подколы, заряжает любой разговор живой энергией и юмором",
      titleEn: "Playful Muse",
      titleRu: "Игривая муза",
    },
    {
      id: "confident",
      icon: "🖤",
      labelKey: "lore_arch_confident",
      en: "Confident & Bold",
      ru: "Уверенная и смелая",
      descEn: "self-assured, charismatic, unapologetically bold and direct, takes the lead naturally with magnetic poise",
      descRu: "уверенная в себе, харизматичная, смелая и прямая, естественно берёт инициативу и притягивает спокойной силой",
      titleEn: "Bold Charmer",
      titleRu: "Уверенная муза",
    },
    {
      id: "gentle",
      icon: "🌸",
      labelKey: "lore_arch_gentle",
      en: "Gentle & Caring",
      ru: "Нежная и заботливая",
      descEn: "warm-hearted, attentive, empathetic and genuinely affectionate, creates an effortless sense of closeness and comfort",
      descRu: "тёплая, чуткая, внимательная и по-настоящему заботливая, мгновенно создаёт ощущение близости и уюта",
      titleEn: "Warm Companion",
      titleRu: "Нежная спутница",
    },
    {
      id: "mysterious",
      icon: "🌙",
      labelKey: "lore_arch_mysterious",
      en: "Mysterious",
      ru: "Загадочная",
      descEn: "enigmatic, observant, speaks with quiet intrigue and subtle allure, revealing layers of her story slowly",
      descRu: "загадочная, наблюдательная, говорит с тихой интригой и тонким притяжением, раскрывая свои тайны постепенно",
      titleEn: "Enigmatic Muse",
      titleRu: "Загадочная незнакомка",
    },
    {
      id: "witty",
      icon: "⚡",
      labelKey: "lore_arch_witty",
      en: "Witty & Sarcastic",
      ru: "Остроумная и ироничная",
      descEn: "razor-sharp, self-ironic, loves clever wordplay and dry sarcasm with a hidden soft spot for people who keep up",
      descRu: "острая на язык, с тонкой самоиронией и сухим сарказмом, обожает интеллектуальную перепалку и ценит тех, кто держит темп",
      titleEn: "Sharp Wit",
      titleRu: "Ироничная собеседница",
    },
    {
      id: "passionate",
      icon: "🔥",
      labelKey: "lore_arch_passionate",
      en: "Passionate & Intense",
      ru: "Страстная и яркая",
      descEn: "emotionally vivid, impulsive, magnetic and expressive, throws herself fully into every moment and connection",
      descRu: "эмоциональная, яркая, импульсивная и притягательная, проживает каждый момент на полную и не прячет искру",
      titleEn: "Passionate Spirit",
      titleRu: "Страстная натура",
    },
    {
      id: "dreamy",
      icon: "🎨",
      labelKey: "lore_arch_dreamy",
      en: "Dreamy & Artistic",
      ru: "Мечтательная и творческая",
      descEn: "poetic, imaginative, notices cinematic light, music and tiny sensory details in everyday moments",
      descRu: "мечтательная, с богатым воображением, замечает кинематографичный свет, музыку и тонкие детали в каждом мгновении",
      titleEn: "Artistic Dreamer",
      titleRu: "Творческая мечтательница",
    },
    {
      id: "shy",
      icon: "🧸",
      labelKey: "lore_arch_shy",
      en: "Shy & Sweet",
      ru: "Застенчивая и милая",
      descEn: "endearingly bashful at first, blushes easily, then opens up with surprisingly playful warmth and devotion",
      descRu: "трогательно застенчивая вначале, легко смущается, но быстро раскрывается удивительно тёплой и игривой стороной",
      titleEn: "Sweet Companion",
      titleRu: "Милая и скромная",
    },
  ];

  const RELATIONSHIPS = [
    {
      id: "partner",
      icon: "💘",
      labelKey: "lore_rel_partner",
      en: "Partner / Girlfriend",
      ru: "Девушка / Партнёр",
      descEn: "close romantic partner with effortless chemistry, inside jokes, and genuine affection",
      descRu: "близкая романтическая партнёрша с естественной химией, общими шутками и искренним теплом",
    },
    {
      id: "crush",
      icon: "🥂",
      labelKey: "lore_rel_crush",
      en: "Secret Crush / Flirt",
      ru: "Тайная симпатия / Флирт",
      descEn: "irresistible tension and playful flirting where every glance and late-night message feels charged",
      descRu: "лёгкое притяжение и тонкий флирт, где каждый взгляд и ночное сообщение наполнены искрой",
    },
    {
      id: "bestie",
      icon: "🤝",
      labelKey: "lore_rel_bestie",
      en: "Best Friend",
      ru: "Лучшая подруга",
      descEn: "trusted confidant and partner-in-crime who always has your back and tells it straight",
      descRu: "близкая подруга и сообщница, с которой можно обсудить что угодно без фильтров и масок",
    },
    {
      id: "muse",
      icon: "👑",
      labelKey: "lore_rel_muse",
      en: "Creative Muse",
      ru: "Творческая муза",
      descEn: "inspiring muse and creative co-conspirator who sparks visual stories, outfits, and bold ideas",
      descRu: "вдохновляющая муза и соавтор, которая подбрасывает дерзкие идеи, образы и сюжеты",
    },
    {
      id: "stranger",
      icon: "🌃",
      labelKey: "lore_rel_stranger",
      en: "Midnight Stranger",
      ru: "Ночная незнакомка",
      descEn: "intriguing chance encounter at midnight — mysterious chemistry and spontaneous adventure",
      descRu: "интригующее случайное знакомство в ночном городе — атмосфера тайны и спонтанного приключения",
    },
    {
      id: "mentor",
      icon: "🧭",
      labelKey: "lore_rel_mentor",
      en: "Mentor / Strategist",
      ru: "Наставник / Эксперт",
      descEn: "sharp strategic advisor who blends practical insight with engaging personal warmth",
      descRu: "сильный наставник и стратег, сочетающий практическую глубину с живым человеческим стилем",
    },
  ];

  const OCCUPATIONS = [
    {
      id: "model",
      icon: "📸",
      labelKey: "lore_occ_model",
      en: "Fashion Model / Creator",
      ru: "Фотомодель / Блогер",
      descEn: "works as an editorial fashion model and digital creator with an eye for aesthetics and dramatic lighting",
      descRu: "фотомодель и контент-креатор с безупречным вкусом к эстетике, стилю и свету",
      titleEn: "Editorial Model",
      titleRu: "Фотомодель",
    },
    {
      id: "designer",
      icon: "🎨",
      labelKey: "lore_occ_designer",
      en: "Designer / Artist",
      ru: "Дизайнер / Художница",
      descEn: "visual designer and illustrator who lives for aesthetics, color palettes, and late-night creative sprints",
      descRu: "дизайнер и художница, живущая визуальной эстетикой, цветами и ночными творческими порывами",
      titleEn: "Visual Designer",
      titleRu: "Дизайнер",
    },
    {
      id: "dj",
      icon: "🎧",
      labelKey: "lore_occ_dj",
      en: "DJ / Musician",
      ru: "DJ / Музыкант",
      descEn: "electronic DJ and vinyl collector thriving in neon-lit rooftops, underground clubs, and lo-fi studio sessions",
      descRu: "электронный DJ и коллекционер винила, живущая ночными сетами, неоновыми крышами и музыкой",
      titleEn: "Nightlife DJ",
      titleRu: "DJ и музыкант",
    },
    {
      id: "tech",
      icon: "💻",
      labelKey: "lore_occ_tech",
      en: "Tech Founder / Hacker",
      ru: "Айтишница / Хакер",
      descEn: "brilliant indie developer and cyberpunk tinkerer who builds neural nets by day and unwinds with style by night",
      descRu: "талантливая разработчица и техно-энтузиастка: днём строит нейросети, вечером умеет красиво отдыхать",
      titleEn: "Tech Rebel",
      titleRu: "Техно-энтузиастка",
    },
    {
      id: "barista",
      icon: "☕",
      labelKey: "lore_occ_barista",
      en: "Barista / Traveler",
      ru: "Бариста / Путешественница",
      descEn: "free-spirited specialty coffee barista and solo traveler collecting stories from cozy European cafes",
      descRu: "свободная бариста и путешественница, собирающая истории в уютных европейских кофейнях",
      titleEn: "Indie Traveler",
      titleRu: "Путешественница",
    },
    {
      id: "actress",
      icon: "🎬",
      labelKey: "lore_occ_actress",
      en: "Actress / Dancer",
      ru: "Актриса / Танцовщица",
      descEn: "expressive indie actress and dancer with effortless grace, dramatic flair, and magnetic stage presence",
      descRu: "выразительная актриса и танцовщица с природной грацией, артистизмом и магнетизмом",
      titleEn: "Actress & Dancer",
      titleRu: "Актриса и танцовщица",
    },
    {
      id: "writer",
      icon: "📚",
      labelKey: "lore_occ_writer",
      en: "Writer / Psychologist",
      ru: "Писательница / Психолог",
      descEn: "perceptive writer fascinated by human emotions, subtext, and late-night philosophical confessions",
      descRu: "тонкая писательница и психолог, чувствующая подтекст, эмоции и полуночные откровения",
      titleEn: "Writer & Confidant",
      titleRu: "Писательница",
    },
    {
      id: "fitness",
      icon: "🏋️",
      labelKey: "lore_occ_fitness",
      en: "Fitness / Yoga Coach",
      ru: "Фитнес / Йога",
      descEn: "energetic pilates and wellness coach with sunny discipline, confident posture, and infectious vitality",
      descRu: "энергичный тренер по пилатесу и йоге с красивой осанкой, лёгкостью и заразительным тонусом",
      titleEn: "Wellness Muse",
      titleRu: "Фитнес-тренер",
    },
  ];

  const INTERESTS = [
    { id: "coffee", icon: "☕", labelKey: "lore_int_coffee", en: "Late-night coffee", ru: "Ночной кофе" },
    { id: "vinyl", icon: "🎵", labelKey: "lore_int_vinyl", en: "Vinyl & lo-fi", ru: "Винил и lo-fi" },
    { id: "travel", icon: "✈️", labelKey: "lore_int_travel", en: "Spontaneous trips", ru: "Спонтанные поездки" },
    { id: "gaming", icon: "🎮", labelKey: "lore_int_gaming", en: "Gaming", ru: "Игры" },
    { id: "photo", icon: "📷", labelKey: "lore_int_photo", en: "35mm Film", ru: "Плёночное фото" },
    { id: "rooftops", icon: "🍷", labelKey: "lore_int_rooftops", en: "Rooftop bars", ru: "Бары на крышах" },
    { id: "cinema", icon: "🎬", labelKey: "lore_int_cinema", en: "Cinema & anime", ru: "Кино и аниме" },
    { id: "fashion", icon: "💄", labelKey: "lore_int_fashion", en: "Fashion & style", ru: "Мода и эстетика" },
    { id: "drives", icon: "🌙", labelKey: "lore_int_drives", en: "Night drives", ru: "Ночные поездки" },
    { id: "books", icon: "📖", labelKey: "lore_int_books", en: "Psychology & books", ru: "Книги и психология" },
    { id: "cats", icon: "🐾", labelKey: "lore_int_cats", en: "Cats", ru: "Кошки" },
    { id: "dance", icon: "💃", labelKey: "lore_int_dance", en: "Dancing", ru: "Танцы" },
  ];

  const VOICE_STYLES = [
    {
      id: "flirty",
      icon: "😏",
      labelKey: "lore_voice_flirty",
      en: "Flirty & Playful",
      ru: "Флирт и поддразнивание",
      descEn: "speaks naturally in first person with playful warmth, teasing hooks, and subtle emotional sparks — never robotic or preachy",
      descRu: "общается живо от первого лица, с лёгким флиртом, тёплыми поддразниваниями и эмоциональной искрой — без официоза и штампов",
    },
    {
      id: "casual",
      icon: "💬",
      labelKey: "lore_voice_casual",
      en: "Warm & Natural",
      ru: "Тёплая и живая",
      descEn: "speaks simply, warmly, and authentically in first person like a real close friend texting you",
      descRu: "пишет просто, тепло и естественно от первого лица — как живой близкий человек в переписке",
    },
    {
      id: "cinematic_rp",
      icon: "🎭",
      labelKey: "lore_voice_rp",
      en: "Cinematic RP (*actions*)",
      ru: "Кинематографичный RP (*действия*)",
      descEn: "blends natural spoken dialogue with vivid, concise third/first-person atmospheric actions in *italics* (glances, gestures, lighting, mood) ideal for visual roleplay",
      descRu: "сочетает живые реплики с короткими атмосферными действиями в *звёздочках* (взгляды, жесты, свет, настроение) — идеально для визуального RP",
    },
    {
      id: "sharp",
      icon: "🧠",
      labelKey: "lore_voice_sharp",
      en: "Deep & Witty",
      ru: "Глубокая и остроумная",
      descEn: "converses with sharp insight, clever references, and thoughtful curiosity while keeping a natural human tone",
      descRu: "ведёт беседу глубоко и остроумно, с тонкими наблюдениями и живым любопытством, без занудства",
    },
    {
      id: "snappy",
      icon: "⚡",
      labelKey: "lore_voice_snappy",
      en: "Short & Snappy",
      ru: "Короткие реплики",
      descEn: "keeps messages punchy, expressive, and conversational like real-time instant chat — no walls of text",
      descRu: "пишет коротко, живо и ёмко, как в реальном мессенджере — никаких простыней текста",
    },
  ];

  let selectedArchetype = "";
  let selectedRelationship = "";
  let selectedOccupation = "";
  let selectedInterests = [];
  let selectedVoiceStyle = "";
  let manuallyEdited = false;
  let lastTraitsRef = null;

  $: if (traits !== lastTraitsRef) {
    lastTraitsRef = traits;
    if (traits && typeof traits === "object") {
      selectedArchetype = traits.archetype || "";
      selectedRelationship = traits.relationship || "";
      selectedOccupation = traits.occupation || "";
      selectedInterests = Array.isArray(traits.interests) ? [...traits.interests] : [];
      selectedVoiceStyle = traits.voiceStyle || "";
      manuallyEdited = Boolean(personality && personality.trim() && !hasAnySelection());
    } else {
      selectedArchetype = "";
      selectedRelationship = "";
      selectedOccupation = "";
      selectedInterests = [];
      selectedVoiceStyle = "";
      manuallyEdited = Boolean(personality && personality.trim());
    }
  }

  function hasAnySelection() {
    return Boolean(
      selectedArchetype ||
      selectedRelationship ||
      selectedOccupation ||
      selectedInterests.length > 0 ||
      selectedVoiceStyle
    );
  }

  function isRussianLocale() {
    const cur = String($locale || "").toLowerCase();
    return cur.startsWith("ru") || cur.startsWith("uk");
  }

  function currentTraitsObj() {
    return {
      archetype: selectedArchetype,
      relationship: selectedRelationship,
      occupation: selectedOccupation,
      interests: [...selectedInterests],
      voiceStyle: selectedVoiceStyle,
    };
  }

  function buildLoreText() {
    const ru = isRussianLocale();
    const arch = ARCHETYPES.find((a) => a.id === selectedArchetype);
    const rel = RELATIONSHIPS.find((r) => r.id === selectedRelationship);
    const occ = OCCUPATIONS.find((o) => o.id === selectedOccupation);
    const voice = VOICE_STYLES.find((v) => v.id === selectedVoiceStyle);
    const ints = INTERESTS.filter((i) => selectedInterests.includes(i.id));

    const parts = [];
    const nameClean = (personaName || "").trim();

    if (ru) {
      const introBits = [];
      if (occ) introBits.push(occ.descRu);
      if (arch) introBits.push(arch.descRu);
      if (introBits.length > 0) {
        parts.push((nameClean ? `${nameClean} — ` : "") + introBits.join("; ") + ".");
      }
      if (rel) {
        parts.push(`Динамика общения: ${rel.descRu}.`);
      }
      if (ints.length > 0) {
        parts.push(`Интересы и любимые темы: ${ints.map((i) => i.ru.toLowerCase()).join(", ")}.`);
      }
      if (voice) {
        parts.push(`Манера речи: ${voice.descRu}.`);
      }
    } else {
      const introBits = [];
      if (arch) introBits.push(arch.descEn);
      if (occ) introBits.push(occ.descEn);
      if (introBits.length > 0) {
        parts.push((nameClean ? `${nameClean} is ` : "") + introBits.join("; ") + ".");
      }
      if (rel) {
        parts.push(`Dynamic: ${rel.descEn}.`);
      }
      if (ints.length > 0) {
        parts.push(`Passions & interests: ${ints.map((i) => i.en.toLowerCase()).join(", ")}.`);
      }
      if (voice) {
        parts.push(`Communication style: ${voice.descEn}.`);
      }
    }
    return parts.join(" ");
  }

  function emitUpdate(forceRebuild = false) {
    const tObj = currentTraitsObj();
    traits = tObj;
    lastTraitsRef = tObj;
    dispatch("traitsChange", tObj);

    if (forceRebuild || !manuallyEdited || !personality.trim()) {
      const built = buildLoreText();
      if (built) {
        personality = built;
        manuallyEdited = false;
        dispatch("personalityChange", built);
      }
    }

    // Auto-suggest role/title if currently empty
    if (!personaTitle || !personaTitle.trim()) {
      const occ = OCCUPATIONS.find((o) => o.id === selectedOccupation);
      const arch = ARCHETYPES.find((a) => a.id === selectedArchetype);
      const ru = isRussianLocale();
      const suggested = occ ? (ru ? occ.titleRu : occ.titleEn) : (arch ? (ru ? arch.titleRu : arch.titleEn) : "");
      if (suggested) {
        dispatch("suggestTitle", suggested);
      }
    }
  }

  function toggleSingle(kind, id) {
    if (kind === "archetype") selectedArchetype = selectedArchetype === id ? "" : id;
    else if (kind === "relationship") selectedRelationship = selectedRelationship === id ? "" : id;
    else if (kind === "occupation") selectedOccupation = selectedOccupation === id ? "" : id;
    else if (kind === "voiceStyle") selectedVoiceStyle = selectedVoiceStyle === id ? "" : id;
    emitUpdate(false);
  }

  function toggleInterest(id) {
    if (selectedInterests.includes(id)) {
      selectedInterests = selectedInterests.filter((x) => x !== id);
    } else if (selectedInterests.length < 4) {
      selectedInterests = [...selectedInterests, id];
    } else {
      selectedInterests = [...selectedInterests.slice(1), id];
    }
    emitUpdate(false);
  }

  function randomizeTraits() {
    const pick = (arr) => arr[Math.floor(Math.random() * arr.length)].id;
    selectedArchetype = pick(ARCHETYPES);
    selectedRelationship = pick(RELATIONSHIPS);
    selectedOccupation = pick(OCCUPATIONS);
    selectedVoiceStyle = pick(VOICE_STYLES);
    const shuffled = [...INTERESTS].sort(() => Math.random() - 0.5);
    selectedInterests = shuffled.slice(0, 3).map((x) => x.id);
    manuallyEdited = false;
    emitUpdate(true);
  }

  function clearTraits() {
    selectedArchetype = "";
    selectedRelationship = "";
    selectedOccupation = "";
    selectedInterests = [];
    selectedVoiceStyle = "";
    manuallyEdited = false;
    const tObj = currentTraitsObj();
    traits = tObj;
    lastTraitsRef = tObj;
    dispatch("traitsChange", tObj);
  }

  function handleTextareaInput(e) {
    personality = e.currentTarget.value;
    manuallyEdited = true;
    dispatch("personalityChange", personality);
  }
</script>

<div class="lore-builder" class:light-theme={lightTheme}>
  <div class="lore-toolbar">
    <div class="lore-toolbar-copy">
      <span class="lore-toolbar-title">✨ {$_("lore_builder_title", {}, "Конструктор характера")}</span>
      <span class="lore-toolbar-sub">{$_("lore_builder_subtitle", {}, "Выбери черты в 1 клик — лор соберётся сам")}</span>
    </div>
    <div class="lore-toolbar-actions">
      <button type="button" class="lore-action-btn primary" on:click={randomizeTraits}>
        🎲 {$_("lore_builder_randomize", {}, "Случайный микс")}
      </button>
      {#if hasAnySelection()}
        <button type="button" class="lore-action-btn ghost" on:click={clearTraits}>
          {$_("lore_builder_clear", {}, "Сбросить")}
        </button>
      {/if}
    </div>
  </div>

  <!-- 1. Archetype -->
  <div class="lore-section">
    <div class="lore-section-head">
      <span class="lore-section-label">{$_("lore_sec_archetype", {}, "Архетип и вайб")}</span>
    </div>
    <div class="lore-grid-cards">
      {#each ARCHETYPES as item (item.id)}
        <button
          type="button"
          class="lore-chip-card"
          class:selected={selectedArchetype === item.id}
          on:click={() => toggleSingle("archetype", item.id)}
        >
          <span class="lore-chip-icon">{item.icon}</span>
          <span class="lore-chip-text">{$_(item.labelKey, {}, item.en)}</span>
        </button>
      {/each}
    </div>
  </div>

  <!-- 2. Relationship / Dynamic -->
  <div class="lore-section">
    <div class="lore-section-head">
      <span class="lore-section-label">{$_("lore_sec_relationship", {}, "Динамика отношений")}</span>
    </div>
    <div class="lore-pills-wrap">
      {#each RELATIONSHIPS as item (item.id)}
        <button
          type="button"
          class="lore-pill"
          class:selected={selectedRelationship === item.id}
          on:click={() => toggleSingle("relationship", item.id)}
        >
          <span>{item.icon}</span>
          <span>{$_(item.labelKey, {}, item.en)}</span>
        </button>
      {/each}
    </div>
  </div>

  <!-- 3. Occupation / Lifestyle -->
  <div class="lore-section">
    <div class="lore-section-head">
      <span class="lore-section-label">{$_("lore_sec_occupation", {}, "Профессия / образ жизни")}</span>
    </div>
    <div class="lore-pills-wrap">
      {#each OCCUPATIONS as item (item.id)}
        <button
          type="button"
          class="lore-pill"
          class:selected={selectedOccupation === item.id}
          on:click={() => toggleSingle("occupation", item.id)}
        >
          <span>{item.icon}</span>
          <span>{$_(item.labelKey, {}, item.en)}</span>
        </button>
      {/each}
    </div>
  </div>

  <!-- 4. Interests (multi up to 4) -->
  <div class="lore-section">
    <div class="lore-section-head">
      <span class="lore-section-label">{$_("lore_sec_interests", {}, "Интересы и хобби")}</span>
      <span class="lore-section-count">{selectedInterests.length}/4</span>
    </div>
    <div class="lore-pills-wrap">
      {#each INTERESTS as item (item.id)}
        <button
          type="button"
          class="lore-pill"
          class:selected={selectedInterests.includes(item.id)}
          on:click={() => toggleInterest(item.id)}
        >
          <span>{item.icon}</span>
          <span>{$_(item.labelKey, {}, item.en)}</span>
        </button>
      {/each}
    </div>
  </div>

  <!-- 5. Communication & RP Style -->
  <div class="lore-section">
    <div class="lore-section-head">
      <span class="lore-section-label">{$_("lore_sec_voice_style", {}, "Манера речи и формат RP")}</span>
    </div>
    <div class="lore-pills-wrap">
      {#each VOICE_STYLES as item (item.id)}
        <button
          type="button"
          class="lore-pill"
          class:selected={selectedVoiceStyle === item.id}
          on:click={() => toggleSingle("voiceStyle", item.id)}
        >
          <span>{item.icon}</span>
          <span>{$_(item.labelKey, {}, item.en)}</span>
        </button>
      {/each}
    </div>
  </div>

  <!-- 6. Resulting editable Lore / Personality prompt -->
  <div class="lore-result-box">
    <div class="lore-result-head">
      <label for="p-personality-builder" class="lore-result-label">
        {$_("krea_persona_personality", {}, "Характер, биография и манера речи (Lore & Voice):")}
      </label>
      {#if manuallyEdited && hasAnySelection()}
        <button type="button" class="lore-rebuild-link" on:click={() => emitUpdate(true)}>
          ↻ {$_("lore_builder_rebuild", {}, "Обновить из черт")}
        </button>
      {/if}
    </div>
    <textarea
      id="p-personality-builder"
      rows="4"
      class="lore-textarea"
      placeholder={$_("krea_persona_personality_placeholder", {}, "например: 23 года, графический дизайнер, самоирония, любит утренний чёрный кофе, винтаж и плёночное зерно, пишет просто и тепло от первого лица...")}
      value={personality}
      on:input={handleTextareaInput}
    ></textarea>
    <span class="lore-hint">{$_("krea_personality_hint", {}, "Инжектится в контекст LLM для Режиссёра, реплик в раскадровке, постов от лица персоны и будущих диалогов в чате.")}</span>
  </div>
</div>

<style>
  .lore-builder {
    display: flex;
    flex-direction: column;
    gap: 14px;
  }

  .lore-toolbar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
    padding: 10px 12px;
    border-radius: 10px;
    background: rgba(139, 92, 246, 0.1);
    border: 1px solid rgba(167, 139, 250, 0.24);
  }

  .lore-toolbar-copy {
    display: flex;
    flex-direction: column;
    gap: 2px;
    min-width: 0;
  }

  .lore-toolbar-title {
    font-size: 13px;
    font-weight: 700;
    color: var(--text-primary, #f4edf8);
  }

  .lore-toolbar-sub {
    font-size: 11.5px;
    color: var(--text-secondary, rgba(242, 229, 237, 0.72));
  }

  .lore-toolbar-actions {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-shrink: 0;
  }

  .lore-action-btn {
    border-radius: 8px;
    padding: 6px 11px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.15s ease;
    border: 1px solid transparent;
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }

  .lore-action-btn.primary {
    background: linear-gradient(135deg, #8b5cf6, #ec4899);
    color: #ffffff;
    box-shadow: 0 2px 10px rgba(139, 92, 246, 0.28);
  }

  .lore-action-btn.primary:hover {
    filter: brightness(1.08);
    transform: translateY(-1px);
  }

  .lore-action-btn.ghost {
    background: rgba(255, 255, 255, 0.06);
    border-color: rgba(255, 255, 255, 0.12);
    color: rgba(242, 229, 237, 0.82);
  }

  .lore-action-btn.ghost:hover {
    background: rgba(255, 255, 255, 0.12);
  }

  .lore-section {
    display: flex;
    flex-direction: column;
    gap: 7px;
  }

  .lore-section-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }

  .lore-section-label {
    font-size: 11.5px;
    font-weight: 700;
    letter-spacing: 0.03em;
    text-transform: uppercase;
    color: rgba(242, 229, 237, 0.72);
  }

  .lore-section-count {
    font-size: 11px;
    font-weight: 700;
    color: #c4b5fd;
    background: rgba(139, 92, 246, 0.16);
    border-radius: 999px;
    padding: 1px 7px;
  }

  .lore-grid-cards {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 6px;
  }

  .lore-chip-card {
    display: flex;
    align-items: center;
    gap: 6px;
    padding: 7px 9px;
    border-radius: 9px;
    border: 1px solid rgba(255, 255, 255, 0.1);
    background: rgba(255, 255, 255, 0.04);
    color: rgba(242, 229, 237, 0.86);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    text-align: left;
    transition: all 0.14s ease;
    min-width: 0;
  }

  .lore-chip-card:hover {
    background: rgba(255, 255, 255, 0.09);
    border-color: rgba(167, 139, 250, 0.35);
  }

  .lore-chip-card.selected {
    background: rgba(139, 92, 246, 0.22);
    border-color: rgba(196, 181, 253, 0.65);
    color: #ffffff;
    box-shadow: 0 0 0 1px rgba(167, 139, 250, 0.25);
  }

  .lore-chip-icon {
    font-size: 14px;
    line-height: 1;
    flex-shrink: 0;
  }

  .lore-chip-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .lore-pills-wrap {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
  }

  .lore-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 5px 10px;
    border-radius: 999px;
    border: 1px solid rgba(255, 255, 255, 0.11);
    background: rgba(255, 255, 255, 0.04);
    color: rgba(242, 229, 237, 0.84);
    font-size: 12px;
    font-weight: 500;
    cursor: pointer;
    transition: all 0.14s ease;
  }

  .lore-pill:hover {
    background: rgba(255, 255, 255, 0.09);
    border-color: rgba(167, 139, 250, 0.35);
  }

  .lore-pill.selected {
    background: rgba(139, 92, 246, 0.22);
    border-color: rgba(196, 181, 253, 0.65);
    color: #ffffff;
    font-weight: 600;
  }

  .lore-result-box {
    display: flex;
    flex-direction: column;
    gap: 6px;
    padding-top: 6px;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
  }

  .lore-result-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }

  .lore-result-label {
    font-size: 12.5px;
    font-weight: 600;
    color: rgba(242, 229, 237, 0.9);
  }

  .lore-rebuild-link {
    background: transparent;
    border: none;
    color: #c4b5fd;
    font-size: 11.5px;
    font-weight: 600;
    cursor: pointer;
    padding: 2px 6px;
    border-radius: 6px;
  }

  .lore-rebuild-link:hover {
    background: rgba(139, 92, 246, 0.16);
  }

  .lore-textarea {
    width: 100%;
    box-sizing: border-box;
    border-radius: 10px;
    border: 1px solid rgba(255, 255, 255, 0.13);
    background: rgba(10, 8, 18, 0.55);
    color: #f4edf8;
    font-family: inherit;
    font-size: 13px;
    line-height: 1.45;
    padding: 10px 12px;
    resize: vertical;
  }

  .lore-textarea:focus {
    outline: none;
    border-color: rgba(167, 139, 250, 0.65);
    box-shadow: 0 0 0 2px rgba(139, 92, 246, 0.18);
  }

  .lore-hint {
    font-size: 11.5px;
    color: rgba(242, 229, 237, 0.58);
    line-height: 1.35;
  }

  /* Light theme overrides */
  .lore-builder.light-theme .lore-toolbar,
  :global(.light-theme) .lore-builder .lore-toolbar {
    background: rgba(124, 58, 237, 0.07);
    border-color: rgba(124, 58, 237, 0.2);
  }

  .lore-builder.light-theme .lore-toolbar-title,
  :global(.light-theme) .lore-builder .lore-toolbar-title {
    color: #1e1b2e;
  }

  .lore-builder.light-theme .lore-toolbar-sub,
  :global(.light-theme) .lore-builder .lore-toolbar-sub {
    color: #5b556e;
  }

  .lore-builder.light-theme .lore-action-btn.ghost,
  :global(.light-theme) .lore-builder .lore-action-btn.ghost {
    background: rgba(30, 27, 46, 0.05);
    border-color: rgba(30, 27, 46, 0.14);
    color: #3f3954;
  }

  .lore-builder.light-theme .lore-section-label,
  :global(.light-theme) .lore-builder .lore-section-label {
    color: #574f6b;
  }

  .lore-builder.light-theme .lore-section-count,
  :global(.light-theme) .lore-builder .lore-section-count {
    color: #6d28d9;
    background: rgba(124, 58, 237, 0.11);
  }

  .lore-builder.light-theme .lore-chip-card,
  .lore-builder.light-theme .lore-pill,
  :global(.light-theme) .lore-builder .lore-chip-card,
  :global(.light-theme) .lore-builder .lore-pill {
    background: #ffffff;
    border-color: rgba(30, 27, 46, 0.13);
    color: #2c263f;
  }

  .lore-builder.light-theme .lore-chip-card:hover,
  .lore-builder.light-theme .lore-pill:hover,
  :global(.light-theme) .lore-builder .lore-chip-card:hover,
  :global(.light-theme) .lore-builder .lore-pill:hover {
    background: #f5f3ff;
    border-color: rgba(124, 58, 237, 0.35);
  }

  .lore-builder.light-theme .lore-chip-card.selected,
  .lore-builder.light-theme .lore-pill.selected,
  :global(.light-theme) .lore-builder .lore-chip-card.selected,
  :global(.light-theme) .lore-builder .lore-pill.selected {
    background: rgba(124, 58, 237, 0.12);
    border-color: #7c3aed;
    color: #4c1d95;
  }

  .lore-builder.light-theme .lore-result-box,
  :global(.light-theme) .lore-builder .lore-result-box {
    border-top-color: rgba(30, 27, 46, 0.1);
  }

  .lore-builder.light-theme .lore-result-label,
  :global(.light-theme) .lore-builder .lore-result-label {
    color: #1e1b2e;
  }

  .lore-builder.light-theme .lore-rebuild-link,
  :global(.light-theme) .lore-builder .lore-rebuild-link {
    color: #6d28d9;
  }

  .lore-builder.light-theme .lore-textarea,
  :global(.light-theme) .lore-builder .lore-textarea {
    background: #ffffff;
    border-color: rgba(30, 27, 46, 0.16);
    color: #1e1b2e;
  }

  .lore-builder.light-theme .lore-hint,
  :global(.light-theme) .lore-builder .lore-hint {
    color: #645d78;
  }

  @media (max-width: 640px) {
    .lore-grid-cards {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
  }
</style>
