"""
Full-Duplex AI Persona Voice Call Applet (`/ai/voice`) powered by WebRTC (aiortc).

Supports two selectable voice engines:
1. `direct` (Default — Direct Brain: Faster-Whisper + Ollama + Kokoro TTS):
   - Uses your local Ollama model (e.g. Gemma4-12B-Uncensored / Heretic) with full persona
     character prompts, streaming sentence-by-sentence into Kokoro-82M (24kHz) with real-time
     VAD barge-in (interrupt mid-sentence).
   - Faster-Whisper (`small`, CPU int8) uses 0 MB VRAM so the entire RTX 5070 12GB stays free
     for Ollama + Kokoro (~350 MB VRAM).
2. `personaplex` (NVIDIA PersonaPlex 7B 4-bit NF4):
   - End-to-end full-duplex speech-to-speech (~7.5 GB VRAM).

Mounted on the main OnMyChat FastAPI app at `/ai/voice` and auto-discovered in `/api/node/apps`
so it appears as an applet right in the node root next to Autopilot, Admin, and AI Horde.
"""

from __future__ import annotations

import asyncio
import copy
import fractions
import json
import logging
import os
import queue
import random
import re
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from pathlib import Path
from typing import Any, Callable, Optional

import numpy as np
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel

import core_service
import unified_memory
import user_context
from voice_call_ui import VOICE_CALL_HTML

logger = logging.getLogger("onmychat.voice_call")

router = APIRouter()

AI_DIR = Path(__file__).resolve().parent
DATA_DIR = AI_DIR / "data"
VOICES_DIR = DATA_DIR / "voices"
VOICE_PREFS_PATH = DATA_DIR / "voice_prefs.json"

DEFAULT_ENGINE = "direct"  # "direct" (Kokoro) | "direct_chatterbox" | "direct_chatterbox_ml" | "direct_silero_ru" | "personaplex"
DEFAULT_HF_REPO = "brianmatzelle/personaplex-7b-v1-bnb-4bit"
DEFAULT_PERSONAPLEX_VOICE = "NATF2.pt"
DEFAULT_KOKORO_VOICE = "june"
DEFAULT_CHATTERBOX_VOICE = "default"
DEFAULT_SILERO_RU_VOICE = "xenia"
DEFAULT_QWEN3_VOICE = "vivian"

QWEN3_TTS_VOICES: list[dict[str, str]] = [
    {"id": "vivian", "name": "Vivian", "group": "Qwen3-TTS Female (10 langs)", "desc": "Bright & natural", "engine": "direct_qwen3_tts"},
    {"id": "serena", "name": "Serena", "group": "Qwen3-TTS Female (10 langs)", "desc": "Warm & gentle", "engine": "direct_qwen3_tts"},
    {"id": "sohee", "name": "Sohee", "group": "Qwen3-TTS Female (10 langs)", "desc": "Warm & expressive", "engine": "direct_qwen3_tts"},
    {"id": "ono_anna", "name": "Ono Anna", "group": "Qwen3-TTS Female (10 langs)", "desc": "Playful & light", "engine": "direct_qwen3_tts"},
    {"id": "ryan", "name": "Ryan", "group": "Qwen3-TTS Male (10 langs)", "desc": "Dynamic & clear", "engine": "direct_qwen3_tts"},
    {"id": "aiden", "name": "Aiden", "group": "Qwen3-TTS Male (10 langs)", "desc": "Sunny & friendly", "engine": "direct_qwen3_tts"},
    {"id": "dylan", "name": "Dylan", "group": "Qwen3-TTS Male (10 langs)", "desc": "Youthful & casual", "engine": "direct_qwen3_tts"},
    {"id": "eric", "name": "Eric", "group": "Qwen3-TTS Male (10 langs)", "desc": "Lively & crisp", "engine": "direct_qwen3_tts"},
    {"id": "uncle_fu", "name": "Uncle Fu", "group": "Qwen3-TTS Male (10 langs)", "desc": "Deep & mellow", "engine": "direct_qwen3_tts"},
]

SILERO_RU_VOICES: list[dict[str, str]] = [
    {"id": "xenia", "name": "Xenia (Ксения)", "group": "Silero v5 Russian Female", "desc": "Мягкий, живой (как Алиса)", "engine": "direct_silero_ru"},
    {"id": "baya", "name": "Baya (Бая)", "group": "Silero v5 Russian Female", "desc": "Тёплый, выразительный", "engine": "direct_silero_ru"},
    {"id": "kseniya", "name": "Kseniya (Ксения-2)", "group": "Silero v5 Russian Female", "desc": "Спокойный, ровный", "engine": "direct_silero_ru"},
    {"id": "aidar", "name": "Aidar (Айдар)", "group": "Silero v5 Russian Male", "desc": "Энергичный мужской", "engine": "direct_silero_ru"},
    {"id": "eugene", "name": "Eugene (Евгений)", "group": "Silero v5 Russian Male", "desc": "Глубокий спокойный мужской", "engine": "direct_silero_ru"},
]

CHATTERBOX_VOICES: list[dict[str, str]] = [
    {"id": "default", "name": "Chatterbox Default", "group": "Chatterbox Turbo", "desc": "Built-in expressive voice", "engine": "direct_chatterbox"},
    {"id": "default", "name": "Chatterbox Multilingual Default", "group": "Chatterbox Multilingual (23 langs)", "desc": "Built-in multilingual voice (RU/DE/IT/EN/...)", "engine": "direct_chatterbox_ml"},
]

# Official PersonaPlex 18 voice presets
PERSONAPLEX_VOICES: list[dict[str, str]] = [
    {"id": "NATF0.pt", "name": "Natural Female 0", "group": "PersonaPlex Female", "desc": "Warm & conversational", "engine": "personaplex"},
    {"id": "NATF1.pt", "name": "Natural Female 1", "group": "PersonaPlex Female", "desc": "Clear & friendly", "engine": "personaplex"},
    {"id": "NATF2.pt", "name": "Natural Female 2", "group": "PersonaPlex Female", "desc": "Soft & expressive", "engine": "personaplex"},
    {"id": "NATF3.pt", "name": "Natural Female 3", "group": "PersonaPlex Female", "desc": "Bright & lively", "engine": "personaplex"},
    {"id": "VARF0.pt", "name": "Varied Female 0", "group": "PersonaPlex Varied", "desc": "Playful & dynamic", "engine": "personaplex"},
    {"id": "VARF1.pt", "name": "Varied Female 1", "group": "PersonaPlex Varied", "desc": "Calm & grounded", "engine": "personaplex"},
    {"id": "VARF2.pt", "name": "Varied Female 2", "group": "PersonaPlex Varied", "desc": "Youthful & upbeat", "engine": "personaplex"},
    {"id": "VARF3.pt", "name": "Varied Female 3", "group": "PersonaPlex Varied", "desc": "Deep & smooth", "engine": "personaplex"},
    {"id": "VARF4.pt", "name": "Varied Female 4", "group": "PersonaPlex Varied", "desc": "Crisp & articulate", "engine": "personaplex"},
    {"id": "NATM0.pt", "name": "Natural Male 0", "group": "PersonaPlex Male", "desc": "Warm & relaxed", "engine": "personaplex"},
    {"id": "NATM1.pt", "name": "Natural Male 1", "group": "PersonaPlex Male", "desc": "Clear & steady", "engine": "personaplex"},
    {"id": "NATM2.pt", "name": "Natural Male 2", "group": "PersonaPlex Male", "desc": "Deep & calm", "engine": "personaplex"},
    {"id": "NATM3.pt", "name": "Natural Male 3", "group": "PersonaPlex Male", "desc": "Friendly & upbeat", "engine": "personaplex"},
]

KOKORO_VOICES: list[dict[str, str]] = [
    {"id": "june", "name": "June (Heart + Bella)", "group": "Kokoro Blends", "desc": "Warm & lively (default)", "engine": "direct"},
    {"id": "expressive", "name": "Expressive Blend", "group": "Kokoro Blends", "desc": "Heart + Bella + Sarah", "engine": "direct"},
    {"id": "lively", "name": "Lively Blend", "group": "Kokoro Blends", "desc": "Bella + Sky", "engine": "direct"},
    {"id": "calm", "name": "Calm Blend", "group": "Kokoro Blends", "desc": "Heart + Nicole", "engine": "direct"},
    {"id": "af_heart", "name": "Heart", "group": "Kokoro Female", "desc": "Warm & soft US", "engine": "direct"},
    {"id": "af_bella", "name": "Bella", "group": "Kokoro Female", "desc": "Energetic & expressive US", "engine": "direct"},
    {"id": "af_sarah", "name": "Sarah", "group": "Kokoro Female", "desc": "Casual & breathy US", "engine": "direct"},
    {"id": "af_nicole", "name": "Nicole", "group": "Kokoro Female", "desc": "Clear & intimate US", "engine": "direct"},
    {"id": "af_sky", "name": "Sky", "group": "Kokoro Female", "desc": "Youthful & bright US", "engine": "direct"},
    {"id": "af_nova", "name": "Nova", "group": "Kokoro Female", "desc": "Dynamic & friendly US", "engine": "direct"},
    {"id": "af_aoede", "name": "Aoede", "group": "Kokoro Female", "desc": "Gentle & soothing US", "engine": "direct"},
    {"id": "bf_emma", "name": "Emma", "group": "Kokoro British", "desc": "Warm British", "engine": "direct"},
    {"id": "bf_alice", "name": "Alice", "group": "Kokoro British", "desc": "Sophisticated British", "engine": "direct"},
    {"id": "warm_male", "name": "Warm Male Blend", "group": "Kokoro Male", "desc": "Adam + Michael", "engine": "direct"},
    {"id": "am_adam", "name": "Adam", "group": "Kokoro Male", "desc": "Warm US Male", "engine": "direct"},
    {"id": "am_michael", "name": "Michael", "group": "Kokoro Male", "desc": "Deep US Male", "engine": "direct"},
]

_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,128}$")
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…\n])\s+")
_CLAUSE_SPLIT_RE = re.compile(r"(?<=[,;:\u2014])\s+|\s+-\s+")
_CONJ_BREAK_RE = re.compile(
    r"\s+(?=(?:and|but|because|while|which|where|that|so|by|with|for|or|и|но|а|где|чтобы|потому|который|которая)\b)",
    re.IGNORECASE,
)


def _pop_streaming_tts_chunks(
    sent_buf: str,
    *,
    is_first: bool,
    is_cb: bool,
    is_cb_ml: bool,
) -> tuple[list[str], str]:
    """
    Pop speakable chunks from the live LLM stream buffer so TTS starts speaking
    while Ollama is still generating the rest of the sentence.

    - First chunk (`is_first=True`): aggressive clause/conjunction early flush
      so speech begins right after the ~250ms backchannel with minimal dead air.
    - Subsequent chunks (`is_first=False`): sentence-level framing for smooth
      natural prosody while the first chunk is already playing.
    """
    out: list[str] = []
    min_sent = (12 if is_first else 26) if (is_cb or is_cb_ml) else 1

    # 1. Full sentence boundaries
    parts = _SENTENCE_SPLIT_RE.split(sent_buf)
    if len(parts) > 1:
        merged = ""
        for finished in parts[:-1]:
            merged = (merged + " " + finished).strip() if merged else finished
            if len(merged) < min_sent:
                continue
            # Never emit a bare Chatterbox tag like "[sigh]" without words
            if is_cb and not re.sub(r"\[[a-z]+\]", "", merged, flags=re.IGNORECASE).strip():
                continue
            out.append(merged)
            merged = ""
            is_first = False
            min_sent = 26 if (is_cb or is_cb_ml) else 1
        sent_buf = (merged + " " + parts[-1]).strip() if merged else parts[-1]
        if out:
            return out, sent_buf

    # 2. Clause punctuation flush (, ; : — -) for low-latency streaming
    clause_min = (34 if is_first else 95) if (is_cb or is_cb_ml) else (22 if is_first else 72)
    m_clause = None
    for m in _CLAUSE_SPLIT_RE.finditer(sent_buf):
        left = sent_buf[: m.start()].strip()
        if len(left) >= clause_min and (not is_cb or re.sub(r"\[[a-z]+\]", "", left, flags=re.IGNORECASE).strip()):
            m_clause = m
            break
    if m_clause is not None:
        left = sent_buf[: m_clause.start()].strip()
        rest = sent_buf[m_clause.end() :].lstrip()
        if left:
            out.append(left)
            return out, rest

    # 3. First-chunk natural breath break on conjunction/preposition if no punctuation yet
    if is_first:
        conj_min = 42 if (is_cb or is_cb_ml) else 34
        if len(sent_buf) >= conj_min + 6:
            for m in _CONJ_BREAK_RE.finditer(sent_buf):
                left = sent_buf[: m.start()].strip()
                words = re.sub(r"\[[a-z]+\]", "", left, flags=re.IGNORECASE).split()
                if len(left) >= conj_min and len(words) >= 5:
                    rest = sent_buf[m.start() :].lstrip()
                    out.append(left)
                    return out, rest

    return out, sent_buf

# ── L1 Subcortex Backchannel Reactions (CPU 0 MB VRAM, ~250ms) ───────────────

_BACKCHANNEL_SYS_PROMPT = (
    "Pick ONE reaction tag for the user's remark:\n"
    "- empathy: tired, sad, stressed, bad day, problem\n"
    "- surprised: crazy news, shock, unbelievable\n"
    "- amused: joke, teasing, funny, laughing\n"
    "- thoughtful: question, explain, how/why, advice\n"
    "- warm: compliment, sweet, affectionate\n"
    "- curious: interesting topic, story, idea\n"
    "- none: tiny acknowledgement like ok/yes/no\n"
    "Output ONLY the single tag word."
)

_BACKCHANNEL_ALIAS_MAP: dict[str, str] = {
    "empathy": "empathy", "tired": "empathy", "sad": "empathy", "stressed": "empathy",
    "problem": "empathy", "exhausted": "empathy", "sorry": "empathy", "bad": "empathy",
    "surprised": "surprised", "shock": "surprised", "shocked": "surprised",
    "crazy": "surprised", "wow": "surprised", "unbelievable": "surprised",
    "amused": "amused", "funny": "amused", "joke": "amused", "teasing": "amused",
    "laugh": "amused", "laughing": "amused", "playful": "amused",
    "thoughtful": "thoughtful", "question": "thoughtful", "explain": "thoughtful",
    "advice": "thoughtful", "think": "thoughtful", "thinking": "thoughtful",
    "warm": "warm", "compliment": "warm", "sweet": "warm", "affectionate": "warm",
    "flirt": "warm", "friendly": "warm",
    "curious": "curious", "interesting": "curious", "story": "curious", "idea": "curious",
    "none": "none", "ok": "none", "okay": "none", "yes": "none", "no": "none",
}

_BACKCHANNEL_PHRASES_CB: dict[str, list[str]] = {
    "amused": ["[chuckle] Oh, wait...", "[chuckle] Haha, okay...", "[chuckle] Really?"],
    "surprised": ["[gasp] Wait, really?", "Whoa, no way...", "Oh, wow..."],
    "thoughtful": ["Hmm, let me think...", "Ooh, good question...", "Hmm, well..."],
    "empathy": ["[sigh] Oh, man...", "[sigh] Aww, yeah...", "[sigh] Oh, no..."],
    "curious": ["Ooh, nice...", "Oh, interesting...", "Ooh, yeah..."],
    "warm": ["[chuckle] Aww...", "Aww, hey...", "[chuckle] Oh, stop..."],
}

_BACKCHANNEL_PHRASES_KOKORO: dict[str, list[str]] = {
    "amused": ["Haha, wait...", "Oh, haha...", "Really?"],
    "surprised": ["Wait, really?", "Whoa, no way...", "Oh, wow..."],
    "thoughtful": ["Hmm, let me think...", "Ooh, good question...", "Well..."],
    "empathy": ["Oh, man...", "Aww, yeah...", "Oh, no..."],
    "curious": ["Ooh, nice...", "Oh, interesting...", "Ooh, yeah..."],
    "warm": ["Aww...", "Aww, hey...", "Oh, thanks..."],
}

_BACKCHANNEL_PHRASES_RU: dict[str, list[str]] = {
    "amused": ["Хаха, погоди...", "Ой, правда?", "Хаха, ну ты даёшь..."],
    "surprised": ["Ого, серьёзно?", "Ничего себе...", "Вау, правда?"],
    "thoughtful": ["Хм, дай подумать...", "Хороший вопрос...", "Хм, ну смотри..."],
    "empathy": ["Ох, понимаю...", "Да уж, бывает...", "Ой, держись..."],
    "curious": ["О, интересно...", "Ого, круто...", "Хм, класс..."],
    "warm": ["Ой, спасибо...", "Мило...", "Эй, приятно..."],
}

_CB_ML_LANGS = {
    "ar", "da", "de", "el", "en", "es", "fi", "fr", "he", "hi",
    "it", "ja", "ko", "ms", "nl", "no", "pl", "pt", "ru", "sv", "sw", "tr", "zh",
}


def _detect_speech_lang(text: str, fallback: str = "en") -> str:
    if text:
        if re.search(r"[а-яА-ЯёЁ]", text):
            return "ru"
        if re.search(r"[äöüßÄÖÜ]", text):
            return "de"
    fb = (fallback or "en").strip().lower()[:2]
    return fb if fb in _CB_ML_LANGS else "en"


_VOICE_RAG_FILLER_RE = re.compile(
    r"^(hi|hey|hello|ok|okay|yes|yeah|yep|no|nope|thanks|thank you|bye|goodbye|hmm|uh|um|sure|nice|cool|great|"
    r"cool[\s,]+thanks|great[\s,]+thanks|awesome[\s,]+thanks|got it|makes sense|sounds good|all good|no problem|"
    r"привет|здравствуй|ок|окей|да|нет|ага|угу|спасибо|пока|ладно|хорошо|понятно|круто|класс)[\s!.,?]*$",
    re.IGNORECASE,
)


def _retrieve_voice_rag(query: str, *, top_k: int = 3, max_chars: int = 360) -> tuple[str, list[dict[str, Any]], int, int]:
    """Run ultra-fast CPU HNSW RAG retrieval (~15 ms, 0 MB VRAM) for a live voice turn."""
    clean_q = (query or "").strip()
    if len(clean_q) < 8 or _VOICE_RAG_FILLER_RE.match(clean_q):
        return "", [], 0, 0
    try:
        rows, elapsed_ms, total_docs = unified_memory.fast_voice_rag_search(
            clean_q,
            top_k=top_k,
            max_distance=0.48,
            fetch_k=24,
        )
    except Exception as e:
        logger.debug(f"[VoiceCall] RAG retrieval skipped: {e}")
        return "", [], 0, 0

    if not rows:
        return "", [], elapsed_ms, total_docs

    snippets: list[str] = []
    hits_ui: list[dict[str, Any]] = []
    seen_ui_titles: set[str] = set()
    for r in rows:
        doc_id = str(r.get("document_id") or "").strip()
        raw_title = str(r.get("title") or (doc_id.split("/")[-1] if doc_id else "memory")).strip()
        title = re.sub(r"^\s*#+\s*", "", raw_title).strip() or "memory"
        raw_text = str(r.get("text") or "").strip()
        clean_text = re.sub(r"\s+", " ", re.sub(r"^\s*#+\s*", "", raw_text)).strip()
        if not clean_text:
            continue
        snippets.append(f"- {title}: {clean_text[:max_chars]}")
        if title.lower() not in seen_ui_titles:
            seen_ui_titles.add(title.lower())
            hits_ui.append({
                "title": title,
                "path": doc_id or title,
                "score": r.get("relevance", 0),
                "type": r.get("type", ""),
            })

    if not snippets:
        return "", [], elapsed_ms, total_docs

    context_block = (
        "Relevant notes and documents retrieved from the user's local private memory "
        "(use these facts naturally in spoken conversation if helpful, without reading raw file paths or markdown aloud):\n"
        + "\n".join(snippets)
    )
    return context_block, hits_ui, elapsed_ms, total_docs


def _classify_backchannel_l1(user_text: str, ollama_url: str, router_model: str) -> str:
    """Fast CPU-only L1 subcortex mood classifier (~240ms, 0 MB VRAM)."""
    if not router_model or not user_text or len(user_text.strip()) < 10:
        return "none"
    try:
        payload = json.dumps({
            "model": router_model,
            "stream": False,
            "think": False,
            "keep_alive": "15m",
            "options": {"num_gpu": 0, "num_predict": 4, "temperature": 0.0},
            "messages": [
                {"role": "system", "content": _BACKCHANNEL_SYS_PROMPT},
                {"role": "user", "content": user_text[:240]},
            ],
        }).encode("utf-8")
        req = urllib.request.Request(
            f"{ollama_url}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        raw = ((data.get("message") or {}).get("content") or "").strip().lower()
        tok = re.sub(r"[^a-z]", "", raw.split()[0]) if raw else ""
        return _BACKCHANNEL_ALIAS_MAP.get(tok, "none")
    except Exception:
        return "none"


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


def _get_ollama_url() -> str:
    return _get_setting("OLLAMA_URL", "http://127.0.0.1:11434").rstrip("/")


def _get_all_settings() -> dict[str, Any]:
    try:
        from config import SETTINGS
        return dict(SETTINGS)
    except Exception:
        return {}


def _list_ollama_models_sync() -> list[str]:
    """Lists available local LLM models from Strata/OpenAI-compatible server and Ollama.
    Strata models are prefixed with `strata:` when Ollama models are also present (so users can
    pick either engine right from the /ai/voice dropdown), or listed directly when `LLM_BACKEND=strata`."""
    models: list[str] = []
    settings = _get_all_settings()
    try:
        import openai_compat
        cfg = openai_compat.get_backend_config(settings)
        strata_models = openai_compat.list_openai_models_sync(cfg["base_url"], cfg["api_key"], timeout_s=1.2)
    except Exception:
        cfg = {"backend": "ollama"}
        strata_models = []

    ollama_models: list[str] = []
    try:
        with urllib.request.urlopen(f"{_get_ollama_url()}/api/tags", timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        ollama_models = [str(m.get("name")) for m in (data.get("models") or []) if m.get("name")]
    except Exception:
        ollama_models = []

    if strata_models:
        if cfg.get("backend") in ("strata", "openai") or not ollama_models:
            for m in strata_models:
                models.append(m)
        else:
            for m in strata_models:
                models.append(f"strata:{m}")
    for m in ollama_models:
        if m not in models:
            models.append(m)
    return models


def _pick_default_ollama_model(models: list[str]) -> str:
    cfg_m = _get_setting("VOICE_OLLAMA_MODEL", "")
    if cfg_m and (not models or cfg_m in models):
        return cfg_m
    backend = _get_setting("LLM_BACKEND", "ollama").strip().lower()
    if backend in ("strata", "openai") and models:
        return models[0]
    # Prefer uncensored / heretic / gemma4 / strata models for companion voice chat
    for needle in ("uncensored", "heretic", "gemma4:12b", "gemma4:latest", "gemma4", "strata:"):
        for m in models:
            if needle in m.lower():
                return m
    return models[0] if models else "gemma4:latest"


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
        "faster_whisper": False,
        "kokoro": False,
        "chatterbox": False,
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
    for pkg in ("aiortc", "faster_whisper", "kokoro", "chatterbox", "moshi", "bitsandbytes", "sentencepiece"):
        try:
            __import__(pkg)
            deps[pkg] = True
        except Exception:
            deps[pkg] = False

    try:
        repo_slug = "models--" + _get_hf_repo().replace("/", "--")
        hub_dir = Path.home() / ".cache" / "huggingface" / "hub" / repo_slug
        deps["model_cached"] = hub_dir.is_dir() and any(hub_dir.glob("snapshots/*"))
    except Exception:
        deps["model_cached"] = False
    return deps


def _unload_ollama_models_sync() -> list[str]:
    base_url = _get_ollama_url()
    unloaded: list[str] = []
    try:
        with urllib.request.urlopen(f"{base_url}/api/ps", timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for m in data.get("models") or []:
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
    name = str(persona.get("name") or "Assistant").strip()
    title = str(persona.get("title") or "").strip()
    personality = str(persona.get("personality") or "").strip()
    appearance = str(persona.get("prompt") or "").strip()

    parts = [f"You are {name}" + (f", {title}" if title else "") + "."]
    if personality:
        clean_p = re.sub(r"\s+", " ", personality).strip()
        if len(clean_p) > 1500:
            clean_p = clean_p[:1500].rsplit(" ", 1)[0] + "..."
        parts.append(clean_p)
    elif appearance:
        clean_a = re.sub(r"\s+", " ", appearance).strip()
        if len(clean_a) > 350:
            clean_a = clean_a[:350].rsplit(" ", 1)[0] + "..."
        parts.append(f"Appearance vibe: {clean_a}.")
    parts.append(
        "You are on a live private voice phone call with the user. "
        "Reply naturally in spoken conversational English (1 to 3 short sentences at a time). "
        "Never use markdown, bullet points, emojis, or asterisk stage directions like *smiles*."
    )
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
            "engine": str(pref.get("engine") or DEFAULT_ENGINE),
            "kokoro_voice": str(pref.get("kokoro_voice") or DEFAULT_KOKORO_VOICE),
            "chatterbox_voice": str(pref.get("chatterbox_voice") or DEFAULT_CHATTERBOX_VOICE),
            "silero_ru_voice": str(pref.get("silero_ru_voice") or DEFAULT_SILERO_RU_VOICE),
            "qwen3_voice": str(pref.get("qwen3_voice") or DEFAULT_QWEN3_VOICE),
            "voice_prompt": str(pref.get("voice_prompt") or DEFAULT_PERSONAPLEX_VOICE),
            "language": str(pref.get("language") or "auto"),
            "ollama_model": str(pref.get("ollama_model") or ""),
            "rag_enabled": bool(pref.get("rag_enabled", True)),
            "voice_system_prompt": str(pref.get("voice_system_prompt") or default_sys),
            "default_system_prompt": default_sys,
        })
    return out


def _list_all_voices() -> list[dict[str, str]]:
    voices = list(KOKORO_VOICES) + list(CHATTERBOX_VOICES) + list(SILERO_RU_VOICES) + list(QWEN3_TTS_VOICES) + list(PERSONAPLEX_VOICES)
    if VOICES_DIR.is_dir():
        for f in sorted(VOICES_DIR.iterdir()):
            if f.is_file() and f.suffix.lower() in (".wav", ".pt"):
                if f.suffix.lower() == ".wav":
                    voices.append({
                        "id": f"custom:{f.name}",
                        "name": f.stem,
                        "group": "Custom Voice Clones (.wav)",
                        "desc": f"Zero-shot clone ({f.name})",
                        "engine": "direct_chatterbox",
                    })
                    voices.append({
                        "id": f"custom:{f.name}",
                        "name": f.stem,
                        "group": "Custom Voice Clones (.wav)",
                        "desc": f"Multilingual clone ({f.name})",
                        "engine": "direct_chatterbox_ml",
                    })
                voices.append({
                    "id": f"custom:{f.name}",
                    "name": f.stem,
                    "group": "Custom Voices",
                    "desc": f"Local file ({f.name})",
                    "engine": "personaplex",
                })
    return voices


# ── Engine 1: Direct Brain (Faster-Whisper + Ollama + Kokoro / Chatterbox) ───


_STAGE_TO_TAG_MAP = [
    (re.compile(r"\*(?:chuckles?|giggles?|snickers?|smirks?)\*", re.IGNORECASE), " [chuckle] "),
    (re.compile(r"\*(?:laughs?|laughing|giggling)\*", re.IGNORECASE), " [laugh] "),
    (re.compile(r"\*(?:sighs?|sighing|exhales?)\*", re.IGNORECASE), " [sigh] "),
    (re.compile(r"\*(?:gasps?|gasping)\*", re.IGNORECASE), " [gasp] "),
]


def _clean_for_speech(text: str, keep_chatterbox_tags: bool = False) -> str:
    """Strip markdown, stage directions, and emojis before TTS (preserving Chatterbox tags if enabled)."""
    s = text
    if keep_chatterbox_tags:
        for pat, repl in _STAGE_TO_TAG_MAP:
            s = pat.sub(repl, s)
    s = re.sub(r"\*[^*]{1,80}\*", " ", s)
    s = re.sub(r"`[^`]*`", " ", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", s)
    if not keep_chatterbox_tags:
        s = re.sub(r"\[(?:chuckle|laugh|sigh|gasp|cough|sniff|clear throat|pause)\]", " ", s, flags=re.IGNORECASE)
    s = re.sub(r"[#*_~>]", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


class DirectBrainEngine:
    """
    Low-latency conversational voice engine using:
    - Faster-Whisper (`small`, CPU int8 -> 0 MB VRAM) with energy VAD + instant barge-in
    - Local Ollama `/api/chat` streaming (`think: false` for fast TTFT)
    - TTS backend:
        - `kokoro`: Kokoro-82M (24kHz, ~350 MB VRAM, ultra-fast)
        - `chatterbox`: Chatterbox Turbo 350M (24kHz, ~1.5-2 GB VRAM, native [chuckle]/[laugh]/[sigh]/[gasp] + voice cloning)
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._gen_lock = threading.Lock()
        self._whisper: Any = None
        self._chatterbox: Any = None
        self._silero_ru: Any = None
        self._qwen3_tts: Any = None
        self._chatterbox_cond_path: Optional[str] = None
        self._chatterbox_default_conds: Any = None
        self._backchannel_pcm: dict[tuple[str, str, str], np.ndarray] = {}
        self.state: str = "idle"
        self.error_message: str = ""
        self.sample_rate: int = 24000
        self.frame_size: int = 1920  # 80ms @ 24kHz

    def _get_whisper(self):
        with self._lock:
            if self._whisper is not None:
                return self._whisper
            from faster_whisper import WhisperModel
            model_size = _get_setting("VOICE_WHISPER_MODEL", "small")
            pref_dev = str(_get_setting("VOICE_WHISPER_DEVICE", "auto")).strip().lower()
            use_cuda = False
            if pref_dev != "cpu":
                try:
                    import torch
                    gpu = _query_gpu_info()
                    use_cuda = bool(torch.cuda.is_available() and (pref_dev == "cuda" or gpu.get("free_mb", 0) >= 900))
                except Exception:
                    use_cuda = False

            if use_cuda:
                for ctype in ("int8_float16", "float16"):
                    try:
                        self._whisper = WhisperModel(model_size, device="cuda", compute_type=ctype)
                        logger.info(f"[VoiceCall] Loaded faster-whisper '{model_size}' on CUDA ({ctype})")
                        return self._whisper
                    except Exception as cuda_err:
                        logger.warning(f"[VoiceCall] faster-whisper CUDA ({ctype}) failed: {cuda_err}")

            self._whisper = WhisperModel(model_size, device="cpu", compute_type="int8")
            logger.info(f"[VoiceCall] Loaded faster-whisper '{model_size}' on CPU (int8)")
            return self._whisper

    def _get_silero_ru(self):
        with self._lock:
            if self._silero_ru is not None:
                return self._silero_ru
            import torch
            cache_dir = Path.home() / ".cache" / "silero_tts"
            cache_dir.mkdir(parents=True, exist_ok=True)
            model_path = cache_dir / "v5_ru.pt"
            if not model_path.is_file() or model_path.stat().st_size < 1_000_000:
                logger.info("[VoiceCall] Downloading Silero v5_ru.pt...")
                tmp_path = model_path.with_suffix(".pt.tmp")
                urllib.request.urlretrieve("https://models.silero.ai/models/tts/ru/v5_ru.pt", str(tmp_path))
                tmp_path.replace(model_path)
            t0 = time.perf_counter()
            model = torch.package.PackageImporter(str(model_path)).load_pickle("tts_models", "model")
            model.to(torch.device("cpu"))
            self._silero_ru = model
            logger.info(f"[VoiceCall] Loaded Silero v5_ru on CPU in {time.perf_counter() - t0:.2f}s (0 MB VRAM)")
            return self._silero_ru

    def _clean_for_silero_ru(self, text: str) -> str:
        clean = _clean_for_speech(text, keep_chatterbox_tags=False)
        # Keep Cyrillic, spaces, digits, and standard punctuation; strip stray Latin/emojis that Silero RU rejects
        clean = re.sub(r"[^А-Яа-яЁё0-9\s.,!?;:\-—–…()\"«»+]", " ", clean)
        clean = re.sub(r"\s+", " ", clean).strip()
        if not re.search(r"[А-Яа-яЁё]", clean):
            return ""
        return clean

    def _synthesize_silero_ru_pcm_24k(self, text: str, speaker: str = DEFAULT_SILERO_RU_VOICE) -> np.ndarray:
        clean = self._clean_for_silero_ru(text)
        if not clean:
            return np.zeros(0, dtype=np.float32)
        model = self._get_silero_ru()
        avail = list(getattr(model, "speakers", []) or ["xenia", "baya", "kseniya", "aidar", "eugene"])
        eff_spk = speaker if speaker in avail else DEFAULT_SILERO_RU_VOICE
        with self._gen_lock:
            wav = model.apply_tts(
                text=clean[:900],
                speaker=eff_spk,
                sample_rate=48000,
                put_accent=True,
                put_yo=True,
            )
        if hasattr(wav, "detach"):
            wav = wav.detach().cpu().float().numpy()
        arr_48k = np.asarray(wav, dtype=np.float32).reshape(-1)
        if arr_48k.size == 0:
            return arr_48k
        from scipy.signal import resample_poly
        return resample_poly(arr_48k, 1, 2).astype(np.float32)

    def synthesize_silero_ru_wav_bytes(self, text: str, speaker: str = DEFAULT_SILERO_RU_VOICE) -> bytes:
        import io
        import soundfile as sf
        clean = self._clean_for_silero_ru(text)
        if not clean:
            return b""
        model = self._get_silero_ru()
        avail = list(getattr(model, "speakers", []) or ["xenia", "baya", "kseniya", "aidar", "eugene"])
        eff_spk = speaker if speaker in avail else DEFAULT_SILERO_RU_VOICE
        parts = _SENTENCE_SPLIT_RE.split(clean)
        waves: list[np.ndarray] = []
        pause = np.zeros(int(48000 * 0.18), dtype=np.float32)
        with self._gen_lock:
            for p in parts:
                p = p.strip()
                if not p or not re.search(r"[А-Яа-яЁё]", p):
                    continue
                wav = model.apply_tts(text=p[:900], speaker=eff_spk, sample_rate=48000, put_accent=True, put_yo=True)
                if hasattr(wav, "detach"):
                    wav = wav.detach().cpu().float().numpy()
                arr = np.asarray(wav, dtype=np.float32).reshape(-1)
                if arr.size > 0:
                    waves.extend([arr, pause])
        if not waves:
            return b""
        full = np.concatenate(waves[:-1]) if len(waves) > 1 else waves[0]
        buf = io.BytesIO()
        sf.write(buf, full, 48000, format="WAV")
        return buf.getvalue()

    def _get_qwen3_tts(self):
        with self._lock:
            if self._qwen3_tts is not None:
                return self._qwen3_tts
            import torch
            from qwen_tts import Qwen3TTSModel

            gpu = _query_gpu_info()
            if torch.cuda.is_available() and gpu.get("free_mb", 0) < 2600:
                try:
                    if self._chatterbox is not None:
                        self._chatterbox = None
                        self._chatterbox_cond_path = None
                    from multilingual_tts import get_chatterbox_ml_tts
                    if get_chatterbox_ml_tts()._model is not None:
                        get_chatterbox_ml_tts()._unload_locked()
                    if _manager.personaplex_engine._lm is not None and _manager.personaplex_engine.state != "in_call":
                        _manager.personaplex_engine.unload_sync()
                    import gc
                    gc.collect()
                    torch.cuda.empty_cache()
                    gpu = _query_gpu_info()
                except Exception:
                    pass

            use_cuda = bool(torch.cuda.is_available() and gpu.get("free_mb", 0) >= 2400)
            repo = str(_get_setting("VOICE_QWEN3_TTS_MODEL", "Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice")).strip()
            load_target = repo
            local_only = False
            try:
                from huggingface_hub import snapshot_download
                cached_dir = snapshot_download(repo_id=repo, local_files_only=True)
                if cached_dir and os.path.isdir(cached_dir):
                    load_target = cached_dir
                    local_only = True
            except Exception:
                pass
            t0 = time.perf_counter()
            if use_cuda:
                try:
                    self._qwen3_tts = Qwen3TTSModel.from_pretrained(
                        load_target,
                        device_map="cuda:0",
                        dtype=torch.bfloat16,
                        attn_implementation="sdpa",
                        local_files_only=local_only,
                    )
                except Exception:
                    self._qwen3_tts = Qwen3TTSModel.from_pretrained(
                        load_target,
                        device_map="cuda:0",
                        dtype=torch.bfloat16,
                        local_files_only=local_only,
                    )
                logger.info(
                    f"[VoiceCall] Loaded Qwen3-TTS '{repo}' on CUDA in {time.perf_counter() - t0:.1f}s "
                    f"(vram={torch.cuda.memory_allocated() // (1024 * 1024)} MiB)"
                )
            else:
                self._qwen3_tts = Qwen3TTSModel.from_pretrained(
                    load_target, device_map="cpu", dtype=torch.float32, local_files_only=local_only
                )
                logger.info(f"[VoiceCall] Loaded Qwen3-TTS '{repo}' on CPU in {time.perf_counter() - t0:.1f}s")
            return self._qwen3_tts

    def unload_qwen3_tts_sync(self) -> None:
        with self._lock:
            if self._qwen3_tts is None:
                return
            self._qwen3_tts = None
            try:
                import gc
                import torch
                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

    def _qwen3_lang_name(self, text: str, fallback: str = "ru") -> str:
        code = _detect_speech_lang(text, fallback)
        return {
            "ru": "Russian", "en": "English", "de": "German", "it": "Italian",
            "fr": "French", "es": "Spanish", "pt": "Portuguese",
            "zh": "Chinese", "ja": "Japanese", "ko": "Korean",
        }.get(code, "Auto")

    def _synthesize_qwen3_pcm_24k(self, text: str, speaker: str = DEFAULT_QWEN3_VOICE, lang_id: str = "ru") -> np.ndarray:
        clean = _clean_for_speech(text, keep_chatterbox_tags=False)
        if not clean:
            return np.zeros(0, dtype=np.float32)
        # Soften exclamation chains that trigger overly theatrical/anime-like prosody in Qwen3-TTS
        clean = re.sub(r"!{2,}", ".", clean)
        model = self._get_qwen3_tts()
        spk = (speaker or DEFAULT_QWEN3_VOICE).strip().lower()
        q_lang = self._qwen3_lang_name(clean, lang_id)
        instruct = str(_get_setting(
            "VOICE_QWEN3_INSTRUCT",
            "Speak in a calm, natural, grounded adult conversational tone. Sincere and relaxed, never theatrical or overly excited.",
        )).strip()
        # Cap generation tokens proportionally to text length (12Hz codec -> ~12 tokens/sec) to prevent infinite hangs
        max_new_tokens = max(120, min(480, len(clean) * 2 + 80))
        with self._gen_lock:
            wavs, sr = model.generate_custom_voice(
                text=clean,
                language=q_lang,
                speaker=spk,
                instruct=instruct,
                temperature=0.55,
                top_p=0.82,
                repetition_penalty=1.1,
                max_new_tokens=max_new_tokens,
            )
        if not wavs:
            return np.zeros(0, dtype=np.float32)
        arr = np.asarray(wavs[0], dtype=np.float32).reshape(-1)
        if int(sr) != 24000 and arr.size > 0:
            from scipy.signal import resample_poly
            from math import gcd
            g = gcd(24000, int(sr))
            arr = resample_poly(arr, 24000 // g, int(sr) // g).astype(np.float32)
        return arr

    def synthesize_qwen3_wav_bytes(self, text: str, speaker: str = DEFAULT_QWEN3_VOICE, lang_id: str = "ru") -> bytes:
        import io
        import soundfile as sf
        clean = _clean_for_speech(text, keep_chatterbox_tags=False)
        if not clean:
            return b""
        # Split long chat messages into <=220 char sentence chunks so Qwen3-TTS never hangs on multi-paragraph input
        parts = [p.strip() for p in _SENTENCE_SPLIT_RE.split(clean) if p.strip()]
        chunks: list[str] = []
        buf_txt = ""
        for p in parts:
            if buf_txt and len(buf_txt) + 1 + len(p) > 220:
                chunks.append(buf_txt)
                buf_txt = p
            else:
                buf_txt = f"{buf_txt} {p}".strip() if buf_txt else p
        if buf_txt:
            chunks.append(buf_txt)

        waves: list[np.ndarray] = []
        pause = np.zeros(int(24000 * 0.18), dtype=np.float32)
        for ch in chunks:
            arr = self._synthesize_qwen3_pcm_24k(ch, speaker=speaker, lang_id=lang_id)
            if arr.size > 0:
                waves.extend([arr, pause])
        if not waves:
            return b""
        full = np.concatenate(waves[:-1]) if len(waves) > 1 else waves[0]
        buf = io.BytesIO()
        sf.write(buf, full, 24000, format="WAV")
        return buf.getvalue()

    def unload_whisper_sync(self) -> None:
        with self._lock:
            if self._whisper is None:
                return
            self._whisper = None
            try:
                import gc
                import torch
                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

    def _get_chatterbox(self):
        with self._lock:
            if self._chatterbox is not None:
                return self._chatterbox
            import torch
            from chatterbox.tts_turbo import ChatterboxTurboTTS

            gpu = _query_gpu_info()
            # Evict idle Chatterbox Multilingual or PersonaPlex if they are hogging VRAM when Chatterbox Turbo wants CUDA
            if torch.cuda.is_available() and gpu.get("free_mb", 0) < 3100:
                try:
                    from multilingual_tts import get_chatterbox_ml_tts
                    if get_chatterbox_ml_tts()._model is not None:
                        logger.info("[VoiceCall] Unloading idle Chatterbox Multilingual from VRAM before loading Chatterbox Turbo")
                        get_chatterbox_ml_tts()._unload_locked()
                        gpu = _query_gpu_info()
                except Exception:
                    pass
            if torch.cuda.is_available() and gpu.get("free_mb", 0) < 3100:
                try:
                    if _manager.personaplex_engine._lm is not None and _manager.personaplex_engine.state != "in_call":
                        logger.info("[VoiceCall] Unloading idle PersonaPlex from VRAM before loading Chatterbox")
                        _manager.personaplex_engine.unload_sync()
                        gpu = _query_gpu_info()
                except Exception:
                    pass
            # t3=fp16 + s3gen=fp32 + inference activations need ~2.9-3.1 GiB VRAM
            use_cuda = torch.cuda.is_available() and gpu.get("free_mb", 0) >= 3100
            model = ChatterboxTurboTTS.from_pretrained(device="cpu")
            if use_cuda:
                try:
                    # Keep t3 (350M GPT) in fp16 to save ~1 GiB VRAM, while keeping s3gen (Flow + HiFi-GAN
                    # vocoder) and ve in pure fp32 so speech never slurs or distorts!
                    model.t3 = model.t3.to(dtype=torch.float16).to("cuda")
                    model.s3gen = model.s3gen.to(dtype=torch.float32).to("cuda")
                    model.ve = model.ve.to(dtype=torch.float32).to("cuda")
                    if getattr(model, "conds", None) is not None:
                        model.conds.to("cuda")
                        if getattr(model.conds.t3, "speaker_emb", None) is not None:
                            model.conds.t3.speaker_emb = model.conds.t3.speaker_emb.to(dtype=torch.float16)
                        if getattr(model.conds.t3, "emotion_adv", None) is not None:
                            model.conds.t3.emotion_adv = model.conds.t3.emotion_adv.to(dtype=torch.float16)
                    model.device = "cuda"
                    self._chatterbox = model
                    logger.info(
                        f"[VoiceCall] Loaded ChatterboxTurboTTS on cuda (t3=fp16, s3gen=fp32, sr={model.sr}, "
                        f"vram={torch.cuda.memory_allocated() // (1024 * 1024)} MiB)"
                    )
                except torch.OutOfMemoryError as oom_err:
                    logger.warning(f"[VoiceCall] Chatterbox CUDA OOM ({oom_err}); cleaning up and falling back to CPU")
                    del model
                    import gc
                    gc.collect()
                    torch.cuda.empty_cache()
                    model = ChatterboxTurboTTS.from_pretrained(device="cpu")
                    self._chatterbox = model
                    logger.info("[VoiceCall] Loaded ChatterboxTurboTTS on cpu after CUDA OOM")
            else:
                self._chatterbox = model
                logger.info(f"[VoiceCall] Loaded ChatterboxTurboTTS on cpu (free_vram={gpu.get('free_mb', 0)} MiB)")
            self._chatterbox_cond_path = None
            try:
                self._chatterbox_default_conds = copy.deepcopy(getattr(self._chatterbox, "conds", None))
            except Exception:
                self._chatterbox_default_conds = getattr(self._chatterbox, "conds", None)
            return self._chatterbox

    def unload_chatterbox_sync(self) -> None:
        with self._lock:
            self._chatterbox = None
            self._chatterbox_cond_path = None
            self._chatterbox_default_conds = None
            try:
                import gc
                import torch
                gc.collect()
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
            except Exception:
                pass

    def _resolve_chatterbox_ref(self, voice_id: str) -> Optional[str]:
        if voice_id and voice_id.startswith("custom:"):
            fname = os.path.basename(voice_id[len("custom:"):])
            cand = VOICES_DIR / fname
            if cand.is_file():
                return str(cand)
        return None

    def _apply_chatterbox_voice(self, model, voice_id: str) -> None:
        import torch

        ref_path = self._resolve_chatterbox_ref(voice_id)
        if ref_path:
            if ref_path != self._chatterbox_cond_path:
                model.prepare_conditionals(ref_path, exaggeration=0.55)
                if getattr(model, "device", "cpu") == "cuda" and getattr(model, "conds", None) is not None:
                    if getattr(model.conds.t3, "speaker_emb", None) is not None:
                        model.conds.t3.speaker_emb = model.conds.t3.speaker_emb.to(dtype=torch.float16)
                    if getattr(model.conds.t3, "emotion_adv", None) is not None:
                        model.conds.t3.emotion_adv = model.conds.t3.emotion_adv.to(dtype=torch.float16)
                self._chatterbox_cond_path = ref_path
        elif self._chatterbox_cond_path is not None:
            if self._chatterbox_default_conds is not None:
                model.conds = copy.deepcopy(self._chatterbox_default_conds)
            self._chatterbox_cond_path = None

    def synthesize_chatterbox_wav_bytes(self, text: str, voice_id: str = "default") -> bytes:
        """Synthesize a chat message/sentence with Chatterbox Turbo (t3=fp16, s3gen=fp32) into 24kHz WAV bytes."""
        import io
        import soundfile as sf
        import torch

        clean = _clean_for_speech(text, keep_chatterbox_tags=True)
        if not clean:
            return b""

        model = self._get_chatterbox()
        with self._gen_lock:
            self._apply_chatterbox_voice(model, voice_id)

            with torch.inference_mode():
                wav = model.generate(clean, audio_prompt_path=None, temperature=0.75)

        if hasattr(wav, "detach"):
            wav = wav.detach().cpu().float().numpy()
        arr = np.asarray(wav, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return b""
        buf = io.BytesIO()
        sf.write(buf, arr, int(getattr(model, "sr", 24000)), format="WAV")
        return buf.getvalue()

    def transcribe_audio_bytes(self, raw_bytes: bytes) -> str:
        """Decode arbitrary browser audio bytes (webm/ogg/wav/mp4) via PyAV and transcribe with Faster-Whisper."""
        import io
        import av

        if not raw_bytes:
            return ""
        chunks: list[np.ndarray] = []
        with av.open(io.BytesIO(raw_bytes)) as container:
            resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
            for frame in container.decode(audio=0):
                for rf in resampler.resample(frame):
                    arr = rf.to_ndarray().reshape(-1).astype(np.float32)
                    if arr.size > 0:
                        chunks.append(arr)
        if not chunks:
            return ""
        pcm_16k = np.concatenate(chunks)
        model = self._get_whisper()
        segments, _ = model.transcribe(
            pcm_16k,
            beam_size=1,
            best_of=1,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300},
            condition_on_previous_text=False,
        )
        parts = [seg.text.strip() for seg in segments if seg.text and seg.text.strip()]
        text = " ".join(parts).strip()
        low = text.lower().strip(".!?, ")
        if low in ("", "thank you", "thanks for watching", "you", "bye", "mbc", "subtitles by"):
            return ""
        return text

    def _transcribe_24k_with_lang(self, pcm_24k: np.ndarray, forced_language: str = "auto") -> tuple[str, str]:
        from scipy.signal import resample_poly
        pcm_16k = resample_poly(pcm_24k.astype(np.float32), 2, 3).astype(np.float32)
        model = self._get_whisper()
        eff_forced = (forced_language or "auto").strip().lower()[:2]
        whisper_lang = eff_forced if (eff_forced and eff_forced != "au") else None
        segments, info = model.transcribe(
            pcm_16k,
            language=whisper_lang,
            beam_size=2,
            best_of=1,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 300},
            condition_on_previous_text=False,
        )
        parts = [seg.text.strip() for seg in segments if seg.text and seg.text.strip()]
        text = " ".join(parts).strip()
        # Filter common Whisper silence hallucinations
        low = text.lower().strip(".!?, ")
        if low in ("", "thank you", "thanks for watching", "you", "bye", "mbc", "subtitles by", "субтитры сделал", "продолжение следует"):
            return "", whisper_lang or "en"
        lang = whisper_lang or str(getattr(info, "language", "en") or "en").strip().lower()[:2]
        return text, lang

    def _transcribe_24k(self, pcm_24k: np.ndarray) -> str:
        text, _ = self._transcribe_24k_with_lang(pcm_24k)
        return text

    def _push_pcm_to_queue(
        self,
        arr: np.ndarray,
        out_queue: "queue.Queue[np.ndarray]",
        cancel_ev: threading.Event,
        stop_ev: threading.Event,
        on_event: Callable[[dict[str, Any]], None],
    ) -> None:
        for i in range(0, arr.size, self.frame_size):
            if cancel_ev.is_set() or stop_ev.is_set():
                return
            chunk = arr[i : i + self.frame_size]
            rms = float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0
            on_event({"type": "level", "ai": round(min(1.0, rms * 4.5), 3)})
            while not cancel_ev.is_set() and not stop_ev.is_set():
                try:
                    out_queue.put(chunk, timeout=0.05)
                    break
                except queue.Full:
                    continue

    def _synthesize_to_pcm_24k(
        self,
        sentence: str,
        voice_id: str,
        tts_backend: str,
        lang_id: str = "en",
    ) -> np.ndarray:
        """Synthesize a short utterance to 24 kHz float32 PCM (used for backchannel caching)."""
        is_cb = tts_backend == "chatterbox"
        is_cb_ml = tts_backend == "chatterbox_ml"
        is_silero_ru = tts_backend == "silero_ru"
        is_qwen3 = tts_backend == "qwen3_tts"
        if is_silero_ru:
            return self._synthesize_silero_ru_pcm_24k(sentence, voice_id or DEFAULT_SILERO_RU_VOICE)
        if is_qwen3:
            return self._synthesize_qwen3_pcm_24k(sentence, voice_id or DEFAULT_QWEN3_VOICE, lang_id=lang_id)
        clean = _clean_for_speech(sentence, keep_chatterbox_tags=is_cb)
        if not clean:
            return np.zeros(0, dtype=np.float32)

        if is_cb_ml:
            import io
            import soundfile as sf
            from multilingual_tts import get_chatterbox_ml_tts
            if self._chatterbox is not None:
                self.unload_chatterbox_sync()
            eff_lang = _detect_speech_lang(clean, lang_id)
            wav_bytes, _ = get_chatterbox_ml_tts().synthesize(clean, lang=eff_lang, voice=voice_id, out_format="wav")
            arr, sr = sf.read(io.BytesIO(wav_bytes), dtype="float32")
            arr = np.asarray(arr, dtype=np.float32).reshape(-1)
            if sr != 24000 and arr.size > 0:
                from scipy.signal import resample_poly
                from math import gcd
                g = gcd(24000, int(sr))
                arr = resample_poly(arr, 24000 // g, int(sr) // g).astype(np.float32)
            return arr

        if is_cb:
            import torch
            model = self._get_chatterbox()
            with self._gen_lock:
                self._apply_chatterbox_voice(model, voice_id)
                with torch.inference_mode():
                    wav = model.generate(clean, audio_prompt_path=None, temperature=0.75)
            if hasattr(wav, "detach"):
                wav = wav.detach().cpu().float().numpy()
            arr = np.asarray(wav, dtype=np.float32).reshape(-1)
            if getattr(model, "sr", 24000) != 24000 and arr.size > 0:
                from scipy.signal import resample_poly
                from math import gcd
                g = gcd(24000, int(model.sr))
                arr = resample_poly(arr, 24000 // g, int(model.sr) // g).astype(np.float32)
            return arr

        from tts_service import tts_service
        pipeline = tts_service._get_pipeline()
        voice_obj = tts_service._resolve_voice(voice_id or DEFAULT_KOKORO_VOICE)
        speed = float(getattr(tts_service, "default_speed", 0.98) or 0.98)
        parts: list[np.ndarray] = []
        for _, _, audio in pipeline(clean, voice=voice_obj, speed=speed):
            if audio is None or len(audio) == 0:
                continue
            if hasattr(audio, "detach"):
                audio = audio.detach().cpu().numpy()
            parts.append(np.asarray(audio, dtype=np.float32).reshape(-1))
        return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)

    def _synthesize_sentence_to_queue(
        self,
        sentence: str,
        voice_id: str,
        tts_backend: str,
        out_queue: "queue.Queue[np.ndarray]",
        cancel_ev: threading.Event,
        stop_ev: threading.Event,
        on_event: Callable[[dict[str, Any]], None],
        lang_id: str = "en",
    ) -> None:
        is_cb = tts_backend == "chatterbox"
        is_cb_ml = tts_backend == "chatterbox_ml"
        is_silero_ru = tts_backend == "silero_ru"
        is_qwen3 = tts_backend == "qwen3_tts"
        if is_silero_ru:
            arr = self._synthesize_silero_ru_pcm_24k(sentence, voice_id or DEFAULT_SILERO_RU_VOICE)
            if cancel_ev.is_set() or stop_ev.is_set() or arr.size == 0:
                return
            self._push_pcm_to_queue(arr, out_queue, cancel_ev, stop_ev, on_event)
            return
        if is_qwen3:
            arr = self._synthesize_qwen3_pcm_24k(sentence, voice_id or DEFAULT_QWEN3_VOICE, lang_id=lang_id)
            if cancel_ev.is_set() or stop_ev.is_set() or arr.size == 0:
                return
            self._push_pcm_to_queue(arr, out_queue, cancel_ev, stop_ev, on_event)
            return
        clean = _clean_for_speech(sentence, keep_chatterbox_tags=is_cb)
        if not clean or cancel_ev.is_set() or stop_ev.is_set():
            return

        if is_cb_ml:
            arr = self._synthesize_to_pcm_24k(clean, voice_id, "chatterbox_ml", lang_id=lang_id)
            if cancel_ev.is_set() or stop_ev.is_set() or arr.size == 0:
                return
            self._push_pcm_to_queue(arr, out_queue, cancel_ev, stop_ev, on_event)
            return

        if is_cb:
            import torch
            model = self._get_chatterbox()
            self._apply_chatterbox_voice(model, voice_id)
            # Do NOT autocast s3gen in fp16 — t3 runs in fp16 natively via its weights,
            # while s3gen runs in pure fp32 for crystal-clear vocoder output.
            with torch.inference_mode():
                wav = model.generate(clean, audio_prompt_path=None, temperature=0.75)
            if cancel_ev.is_set() or stop_ev.is_set():
                return
            if hasattr(wav, "detach"):
                wav = wav.detach().cpu().float().numpy()
            arr = np.asarray(wav, dtype=np.float32).reshape(-1)
            # Resample to 24kHz if model.sr differs
            if getattr(model, "sr", 24000) != 24000 and arr.size > 0:
                from scipy.signal import resample_poly
                from math import gcd
                g = gcd(24000, int(model.sr))
                arr = resample_poly(arr, 24000 // g, int(model.sr) // g).astype(np.float32)
            self._push_pcm_to_queue(arr, out_queue, cancel_ev, stop_ev, on_event)
            return

        from tts_service import tts_service
        pipeline = tts_service._get_pipeline()
        voice_obj = tts_service._resolve_voice(voice_id or DEFAULT_KOKORO_VOICE)
        speed = float(getattr(tts_service, "default_speed", 0.98) or 0.98)

        for _, _, audio in pipeline(clean, voice=voice_obj, speed=speed):
            if cancel_ev.is_set() or stop_ev.is_set():
                return
            if audio is None or len(audio) == 0:
                continue
            if hasattr(audio, "detach"):
                audio = audio.detach().cpu().numpy()
            arr = np.asarray(audio, dtype=np.float32).reshape(-1)
            self._push_pcm_to_queue(arr, out_queue, cancel_ev, stop_ev, on_event)

    def create_session_runner(
        self,
        *,
        system_prompt: str,
        voice_id: str,
        tts_backend: str,
        ollama_model: str,
        language: str = "auto",
        rag_enabled: bool = True,
        in_queue: "queue.Queue[Optional[np.ndarray]]",
        out_queue: "queue.Queue[np.ndarray]",
        on_barge_in: Callable[[], None],
        on_event: Callable[[dict[str, Any]], None],
        stop_event: threading.Event,
    ) -> threading.Thread:
        def _worker() -> None:
            self.state = "loading"
            self.error_message = ""
            is_cb = tts_backend == "chatterbox"
            is_cb_ml = tts_backend == "chatterbox_ml"
            is_silero_ru = tts_backend == "silero_ru"
            is_qwen3 = tts_backend == "qwen3_tts"
            on_event({
                "type": "status",
                "state": "loading",
                "message": (
                    "Warming up Whisper + Qwen3-TTS 0.6B..."
                    if is_qwen3
                    else "Warming up Whisper + Silero v5 Russian..."
                    if is_silero_ru
                    else "Warming up Whisper + Chatterbox Multilingual..."
                    if is_cb_ml
                    else "Warming up Whisper + Chatterbox Turbo..."
                    if is_cb
                    else "Warming up Whisper + Kokoro..."
                ),
            })
            try:
                self._get_whisper()
                if is_qwen3:
                    self._get_qwen3_tts()
                elif is_silero_ru:
                    self._get_silero_ru()
                elif is_cb_ml:
                    if self._chatterbox is not None:
                        self.unload_chatterbox_sync()
                    from multilingual_tts import get_chatterbox_ml_tts
                    get_chatterbox_ml_tts()._ensure_loaded()
                elif is_cb:
                    model = self._get_chatterbox()
                    self._apply_chatterbox_voice(model, voice_id)
                else:
                    from tts_service import tts_service
                    tts_service._get_pipeline()
                    tts_service._resolve_voice(voice_id or DEFAULT_KOKORO_VOICE)
            except Exception as e:
                self.state = "error"
                self.error_message = str(e)
                on_event({"type": "error", "message": f"Direct Brain init failed: {e}"})
                return

            models = _list_ollama_models_sync()
            model_name = ollama_model or _pick_default_ollama_model(models)
            ollama_url = _get_ollama_url()
            import openai_compat
            llm_backend, llm_base_url, llm_api_key, resolved_llm_model = openai_compat.resolve_effective_backend_sync(
                model_name, _get_all_settings()
            )
            is_openai_backend = (llm_backend == "openai")
            display_model_label = f"Strata · {resolved_llm_model}" if is_openai_backend else resolved_llm_model

            # Detect L1 subcortex model (CPU-only, 0 MB VRAM) for 300-500ms backchannel reactions
            bc_enabled = str(_get_setting("VOICE_BACKCHANNEL_ENABLED", "1")).strip().lower() not in ("0", "false", "no", "off")
            bc_pref = str(_get_setting("VOICE_BACKCHANNEL_MODEL", "direct-intent-router:latest")).strip()
            bc_router_model = ""
            if bc_enabled and bc_pref:
                if bc_pref in models:
                    bc_router_model = bc_pref
                else:
                    base = bc_pref.split(":")[0]
                    bc_router_model = next((m for m in models if m.split(":")[0] == base), "")
            last_bc_phrase = ""

            history: list[dict[str, str]] = []
            eff_sys = system_prompt or ""
            forced_lang = (language or "auto").strip().lower()
            if is_silero_ru and forced_lang == "auto":
                forced_lang = "ru"
            _LANG_NAMES = {
                "ru": "Russian", "en": "English", "de": "German",
                "it": "Italian", "fr": "French", "es": "Spanish", "sl": "Slovenian",
            }
            if is_silero_ru:
                eff_sys = (
                    eff_sys
                    + " IMPORTANT: Always reply naturally in spoken Russian using Cyrillic script only "
                    "(avoid English words, markdown, asterisks, or emojis). Keep replies concise, warm, and conversational."
                ).strip()
            elif is_cb_ml or is_qwen3:
                calm_hint = " Use calm, grounded phrasing and avoid exclamation marks." if is_qwen3 else ""
                if forced_lang in _LANG_NAMES:
                    eff_sys = (
                        eff_sys
                        + f" IMPORTANT: Always reply naturally in spoken {_LANG_NAMES[forced_lang]}. "
                        f"Keep replies concise, warm, and conversational.{calm_hint}"
                    ).strip()
                else:
                    eff_sys = (
                        eff_sys
                        + " IMPORTANT: Always reply naturally in the SAME language the user speaks to you "
                        "(e.g. Russian if they speak Russian, English if English, German if German, Italian if Italian). "
                        f"Keep replies concise, warm, and conversational.{calm_hint}"
                    ).strip()
            else:
                eff_sys = (
                    eff_sys
                    + " IMPORTANT: Always reply in natural spoken English (even if the user speaks Russian or another language, "
                    "understand them completely and respond in English, because your voice synthesizer only speaks English)."
                ).strip()
            if is_cb:
                eff_sys = (
                    eff_sys
                    + " You may naturally weave expressive vocal cues into your speech using these exact tags: "
                    "[chuckle], [laugh], [sigh], [gasp]. Use them organically when playful, teasing, or relaxed, "
                    "without overusing them."
                ).strip()
            if eff_sys:
                history.append({"role": "system", "content": eff_sys})

            turn_cancel = threading.Event()
            turn_thread: Optional[threading.Thread] = None
            ai_speaking = threading.Event()

            def _drain_out_queue() -> None:
                while True:
                    try:
                        out_queue.get_nowait()
                    except queue.Empty:
                        break
                on_barge_in()

            def _run_llm_and_tts(user_text: str, cancel_ev: threading.Event, user_lang: str = "en") -> None:
                t_start = time.perf_counter()
                ai_speaking.set()
                try:
                    turn_lang = _detect_speech_lang(user_text, user_lang) if (is_cb_ml or is_qwen3) else ("ru" if is_silero_ru else "en")
                    history.append({"role": "user", "content": user_text})
                    if len(history) > 25:
                        history[:] = [history[0]] + history[-24:]

                    full_reply = ""
                    sent_buf = ""
                    sentence_q: "queue.Queue[Any]" = queue.Queue()
                    first_audio_sent = threading.Event()
                    first_l2_enqueued = threading.Event()

                    def _tts_worker() -> None:
                        while not cancel_ev.is_set() and not stop_event.is_set():
                            try:
                                item = sentence_q.get(timeout=0.05)
                            except queue.Empty:
                                continue
                            if item is None:
                                break
                            if cancel_ev.is_set() or stop_event.is_set():
                                break
                            if isinstance(item, tuple) and item[0] == "__pcm__":
                                pcm_arr = item[1]
                                self._push_pcm_to_queue(pcm_arr, out_queue, cancel_ev, stop_event, on_event)
                                # Natural 80ms breath gap before L2 main sentence
                                if not cancel_ev.is_set() and not stop_event.is_set():
                                    self._push_pcm_to_queue(
                                        np.zeros(self.frame_size, dtype=np.float32),
                                        out_queue, cancel_ev, stop_event, on_event,
                                    )
                            elif isinstance(item, tuple) and item[0] == "__bc_synth__":
                                phrase = item[1]
                                pcm_arr = self._synthesize_to_pcm_24k(phrase, voice_id, tts_backend, lang_id=turn_lang)
                                if pcm_arr.size > 0:
                                    self._backchannel_pcm[(tts_backend, voice_id, phrase)] = pcm_arr
                                    self._push_pcm_to_queue(pcm_arr, out_queue, cancel_ev, stop_event, on_event)
                                    if not cancel_ev.is_set() and not stop_event.is_set():
                                        self._push_pcm_to_queue(
                                            np.zeros(self.frame_size, dtype=np.float32),
                                            out_queue, cancel_ev, stop_event, on_event,
                                        )
                            else:
                                self._synthesize_sentence_to_queue(
                                    item, voice_id, tts_backend, out_queue, cancel_ev, stop_event, on_event, lang_id=turn_lang
                                )
                            if not first_audio_sent.is_set() and not cancel_ev.is_set():
                                first_audio_sent.set()
                                ttfa_ms = int((time.perf_counter() - t_start) * 1000)
                                on_event({"type": "level", "step_ms": ttfa_ms})

                    tts_thread = threading.Thread(target=_tts_worker, daemon=True)
                    tts_thread.start()

                    # Launch L1 subcortex micro-reaction FIRST in parallel (CPU 0 MB VRAM, ~230ms)
                    # so local RAG lookup (~15ms) adds zero perceived TTFA latency.
                    def _backchannel_worker() -> None:
                        nonlocal last_bc_phrase
                        if not bc_router_model or cancel_ev.is_set() or stop_event.is_set():
                            return
                        mood = _classify_backchannel_l1(user_text, ollama_url, bc_router_model)
                        if mood == "none" or cancel_ev.is_set() or stop_event.is_set() or first_l2_enqueued.is_set():
                            return
                        bank = (
                            _BACKCHANNEL_PHRASES_RU
                            if (is_silero_ru or ((is_cb_ml or is_qwen3) and turn_lang == "ru"))
                            else (_BACKCHANNEL_PHRASES_CB if is_cb else _BACKCHANNEL_PHRASES_KOKORO)
                        )
                        cands = bank.get(mood) or []
                        if not cands:
                            return
                        # Prefer an already-cached clip (0ms TTS, 0% GPU) if available and not repeating last
                        cached_cands = [p for p in cands if (tts_backend, voice_id, p) in self._backchannel_pcm and p != last_bc_phrase]
                        if cached_cands:
                            phrase = random.choice(cached_cands)
                        else:
                            non_repeat = [p for p in cands if p != last_bc_phrase] or cands
                            phrase = random.choice(non_repeat)
                        last_bc_phrase = phrase
                        if cancel_ev.is_set() or stop_event.is_set() or first_l2_enqueued.is_set():
                            return
                        cached_pcm = self._backchannel_pcm.get((tts_backend, voice_id, phrase))
                        if cached_pcm is not None and cached_pcm.size > 0:
                            sentence_q.put(("__pcm__", cached_pcm))
                        else:
                            sentence_q.put(("__bc_synth__", phrase))

                    if bc_router_model and len(user_text.strip()) >= 10:
                        threading.Thread(target=_backchannel_worker, daemon=True).start()

                    # Ultra-fast CPU HNSW RAG lookup (~15 ms, 0 MB VRAM), injected ephemerally
                    # for this turn only so `history` stays lean across long voice calls.
                    messages_for_turn = list(history)
                    if rag_enabled and not cancel_ev.is_set() and not stop_event.is_set():
                        rag_ctx, rag_hits, rag_ms, rag_total = _retrieve_voice_rag(user_text, top_k=3)
                        if rag_hits or rag_ms > 0:
                            on_event({
                                "type": "rag",
                                "ms": rag_ms,
                                "hits": rag_hits,
                                "total_docs": rag_total,
                            })
                        if rag_ctx:
                            logger.info(
                                f"[VoiceCall] RAG retrieved {len(rag_hits)} hits from {rag_total} docs in {rag_ms}ms (CPU, 0 MB VRAM)"
                            )
                            messages_for_turn = (
                                messages_for_turn[:-1]
                                + [{"role": "system", "content": rag_ctx}]
                                + [messages_for_turn[-1]]
                            )

                    try:
                        if is_openai_backend:
                            for delta in openai_compat.openai_chat_stream_sync(
                                base_url=llm_base_url,
                                model=resolved_llm_model,
                                messages=messages_for_turn,
                                api_key=llm_api_key,
                                temperature=0.85,
                                max_tokens=180,
                                think=False,
                                timeout_s=45.0,
                            ):
                                if cancel_ev.is_set() or stop_event.is_set():
                                    break
                                if delta:
                                    full_reply += delta
                                    sent_buf += delta
                                    on_event({"type": "transcript", "role": "assistant", "text": delta})
                                    ready_chunks, sent_buf = _pop_streaming_tts_chunks(
                                        sent_buf,
                                        is_first=not first_l2_enqueued.is_set(),
                                        is_cb=is_cb,
                                        is_cb_ml=is_cb_ml,
                                    )
                                    for ch in ready_chunks:
                                        first_l2_enqueued.set()
                                        sentence_q.put(ch)
                        else:
                            payload = json.dumps({
                                "model": resolved_llm_model,
                                "messages": messages_for_turn,
                                "stream": True,
                                "think": False,
                                "keep_alive": "15m",
                                "options": {"temperature": 0.85, "num_predict": 180},
                            }).encode("utf-8")
                            req = urllib.request.Request(
                                f"{ollama_url}/api/chat",
                                data=payload,
                                headers={"Content-Type": "application/json"},
                                method="POST",
                            )
                            with urllib.request.urlopen(req, timeout=45) as resp:
                                for raw_line in resp:
                                    if cancel_ev.is_set() or stop_event.is_set():
                                        break
                                    line = raw_line.decode("utf-8", errors="ignore").strip()
                                    if not line:
                                        continue
                                    try:
                                        obj = json.loads(line)
                                    except Exception:
                                        continue
                                    delta = (obj.get("message") or {}).get("content") or ""
                                    if delta:
                                        full_reply += delta
                                        sent_buf += delta
                                        on_event({"type": "transcript", "role": "assistant", "text": delta})

                                        # Stream speakable chunks into TTS while LLM is still generating:
                                        # aggressive first-clause flush cuts post-backchannel dead air in half.
                                        ready_chunks, sent_buf = _pop_streaming_tts_chunks(
                                            sent_buf,
                                            is_first=not first_l2_enqueued.is_set(),
                                            is_cb=is_cb,
                                            is_cb_ml=is_cb_ml,
                                        )
                                        for ch in ready_chunks:
                                            first_l2_enqueued.set()
                                            sentence_q.put(ch)

                                    if obj.get("done"):
                                        break

                        if sent_buf.strip() and not cancel_ev.is_set() and not stop_event.is_set():
                            first_l2_enqueued.set()
                            sentence_q.put(sent_buf.strip())
                    finally:
                        sentence_q.put(None)
                        tts_thread.join(timeout=60.0)

                    if full_reply.strip():
                        history.append({"role": "assistant", "content": full_reply.strip()})
                except Exception as e:
                    if not cancel_ev.is_set() and not stop_event.is_set():
                        logger.error(f"[VoiceCall] Direct Brain turn error: {e}", exc_info=True)
                        on_event({"type": "error", "message": f"LLM/TTS error: {e}"})
                finally:
                    ai_speaking.clear()
                    on_event({"type": "level", "ai": 0.0})

            self.state = "in_call"
            on_event({"type": "status", "state": "live", "message": f"Live · Speak now · {display_model_label}"})

            # Background zero-token warm-up of L2 Ollama model into VRAM so the 1st turn has no cold load delay
            if model_name and not is_openai_backend:
                def _warmup_ollama_l2() -> None:
                    try:
                        t0 = time.perf_counter()
                        warm_payload = json.dumps({
                            "model": resolved_llm_model,
                            "messages": [],
                            "keep_alive": "15m",
                        }).encode("utf-8")
                        warm_req = urllib.request.Request(
                            f"{ollama_url}/api/chat",
                            data=warm_payload,
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib.request.urlopen(warm_req, timeout=30) as r:
                            r.read()
                        logger.info(
                            f"[VoiceCall] Warmed up L2 Ollama '{model_name}' in {int((time.perf_counter() - t0) * 1000)}ms"
                        )
                    except Exception as we:
                        logger.debug(f"[VoiceCall] L2 Ollama warm-up skipped: {we}")
                threading.Thread(target=_warmup_ollama_l2, daemon=True).start()

            # Background warm-up of CPU RAG embedder + ChromaDB HNSW index (0 MB VRAM)
            if rag_enabled:
                def _warmup_rag() -> None:
                    try:
                        t0 = time.perf_counter()
                        _, _, total_docs = unified_memory.fast_voice_rag_search("warmup", top_k=1)
                        logger.info(
                            f"[VoiceCall] Warmed up CPU Voice RAG ({total_docs} docs) in {int((time.perf_counter() - t0) * 1000)}ms (0 MB VRAM)"
                        )
                    except Exception as we:
                        logger.debug(f"[VoiceCall] CPU Voice RAG warm-up skipped: {we}")
                threading.Thread(target=_warmup_rag, daemon=True).start()

            # Background warm-up of L1 subcortex + 1 cached backchannel clip per mood (never blocks call start)
            if bc_router_model:
                def _warmup_subcortex() -> None:
                    try:
                        _classify_backchannel_l1("Warmup check for voice subcortex.", ollama_url, bc_router_model)
                    except Exception:
                        pass
                    # Only pre-synthesize backchannel clips when TTS is fast (Kokoro or GPU Chatterbox)
                    if is_cb and getattr(self._chatterbox, "device", "cpu") != "cuda":
                        return
                    if is_cb_ml or is_qwen3:
                        return
                    bank = _BACKCHANNEL_PHRASES_RU if is_silero_ru else (_BACKCHANNEL_PHRASES_CB if is_cb else _BACKCHANNEL_PHRASES_KOKORO)
                    for mood_phrases in bank.values():
                        if stop_event.is_set():
                            return
                        if not mood_phrases:
                            continue
                        phrase = mood_phrases[0]
                        key = (tts_backend, voice_id, phrase)
                        if key in self._backchannel_pcm:
                            continue
                        # Wait politely if a live turn is speaking so we never contend for GPU/TTS
                        waited = 0
                        while ai_speaking.is_set() and not stop_event.is_set() and waited < 40:
                            time.sleep(0.15)
                            waited += 1
                        if stop_event.is_set():
                            return
                        try:
                            pcm_arr = self._synthesize_to_pcm_24k(phrase, voice_id, tts_backend)
                            if pcm_arr.size > 0:
                                self._backchannel_pcm[key] = pcm_arr
                        except Exception:
                            break
                threading.Thread(target=_warmup_subcortex, daemon=True).start()

            # VAD state (80ms chunks @ 24kHz)
            speech_chunks: list[np.ndarray] = []
            pre_roll: list[np.ndarray] = []
            in_speech = False
            loud_streak = 0
            silent_streak = 0
            START_RMS = 0.022
            BARGE_IN_RMS = 0.042  # Slightly higher threshold while AI speaks to ignore mic bleed
            STOP_RMS = 0.015
            END_SILENCE_CHUNKS = 6  # 6 * 80ms = 480ms pause -> end of turn

            try:
                while not stop_event.is_set():
                    try:
                        chunk = in_queue.get(timeout=0.1)
                    except queue.Empty:
                        continue
                    if chunk is None:
                        break

                    rms = float(np.sqrt(np.mean(chunk * chunk))) if chunk.size else 0.0
                    thresh = BARGE_IN_RMS if (ai_speaking.is_set() or not out_queue.empty()) else START_RMS

                    if not in_speech:
                        pre_roll.append(chunk)
                        if len(pre_roll) > 3:
                            pre_roll.pop(0)
                        if rms >= thresh:
                            loud_streak += 1
                            if loud_streak >= 2:
                                in_speech = True
                                silent_streak = 0
                                speech_chunks = list(pre_roll)
                                pre_roll.clear()
                                # Instant barge-in: cut off current AI speech
                                if ai_speaking.is_set() or not out_queue.empty():
                                    turn_cancel.set()
                                    _drain_out_queue()
                        else:
                            loud_streak = 0
                    else:
                        speech_chunks.append(chunk)
                        if rms < STOP_RMS:
                            silent_streak += 1
                        else:
                            silent_streak = 0

                        # End of utterance (or cap at ~20s)
                        if silent_streak >= END_SILENCE_CHUNKS or len(speech_chunks) >= 250:
                            in_speech = False
                            loud_streak = 0
                            silent_streak = 0
                            if len(speech_chunks) >= 5:  # >= 400ms
                                utt = np.concatenate(speech_chunks)
                                speech_chunks = []
                                text, detected_lang = self._transcribe_24k_with_lang(utt, forced_language=forced_lang)
                                if text:
                                    on_event({"type": "transcript", "role": "user", "text": text})
                                    turn_cancel.set()
                                    if turn_thread and turn_thread.is_alive():
                                        turn_thread.join(timeout=0.3)
                                    _drain_out_queue()
                                    turn_cancel = threading.Event()
                                    turn_thread = threading.Thread(
                                        target=_run_llm_and_tts,
                                        args=(text, turn_cancel, detected_lang),
                                        daemon=True,
                                    )
                                    turn_thread.start()
                            else:
                                speech_chunks = []
            finally:
                turn_cancel.set()
                self.state = "ready"
                on_event({"type": "status", "state": "ended", "message": "Call ended"})

        t = threading.Thread(target=_worker, name="direct-voice-call", daemon=True)
        t.start()
        return t


# ── Engine 2: NVIDIA PersonaPlex 7B (4-bit) ──────────────────────────────────


class PersonaPlexEngine:
    """
    Manages the PersonaPlex 7B (4-bit) model lifecycle on CUDA and runs the real-time
    12.5 Hz (80ms / 1920 samples @ 24kHz) full-duplex encode -> step -> decode loop.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.state: str = "idle"
        self.error_message: str = ""
        self.hf_repo: str = _get_hf_repo()
        self.sample_rate: int = 24000
        self.frame_size: int = 1920

        self._mimi: Any = None
        self._lm: Any = None
        self._text_tokenizer: Any = None
        self._voice_prompt_dir: Optional[Path] = None
        self._last_used_ts: float = 0.0

    def _resolve_voice_prompt_path(self, voice_id: str) -> Optional[Path]:
        if voice_id.startswith("custom:"):
            fname = os.path.basename(voice_id[len("custom:"):])
            cand = VOICES_DIR / fname
            return cand if cand.is_file() else None

        fname = os.path.basename(voice_id or DEFAULT_PERSONAPLEX_VOICE)
        if self._voice_prompt_dir:
            cand = self._voice_prompt_dir / fname
            if cand.is_file():
                return cand
        try:
            from huggingface_hub import hf_hub_download
            for repo in ("nvidia/personaplex-7b-v1", self.hf_repo):
                try:
                    tgz = hf_hub_download(repo, "voices.tgz")
                    extract_dir = Path(tgz).parent / "voices_extracted"
                    if not (extract_dir / fname).is_file():
                        import tarfile
                        extract_dir.mkdir(parents=True, exist_ok=True)
                        with tarfile.open(tgz, "r:gz") as tar:
                            tar.extractall(path=extract_dir)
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
            if gpu.get("available") and gpu.get("free_mb", 0) < 9500:
                if status_cb:
                    status_cb("Freeing GPU VRAM (Chatterbox / Ollama / ComfyUI) for PersonaPlex...")
                try:
                    _manager.direct_engine.unload_chatterbox_sync()
                    _manager.direct_engine.unload_whisper_sync()
                except Exception:
                    pass
                _unload_ollama_models_sync()
                for comfy_url in ("http://127.0.0.1:8190/free", "http://127.0.0.1:8188/free"):
                    try:
                        req = urllib.request.Request(
                            comfy_url,
                            data=json.dumps({"unload_models": True, "free_memory": True}).encode(),
                            headers={"Content-Type": "application/json"},
                            method="POST",
                        )
                        with urllib.request.urlopen(req, timeout=4):
                            pass
                    except Exception:
                        pass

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

            cfg_token = _get_setting("HF_TOKEN", "")
            if cfg_token and not os.environ.get("HF_TOKEN"):
                os.environ["HF_TOKEN"] = cfg_token

            device = "cuda" if torch.cuda.is_available() else "cpu"
            quantize_4bit = _use_4bit() and device == "cuda"

            try:
                if status_cb:
                    status_cb(f"Locating {self.hf_repo}...")

                base_repo = "nvidia/personaplex-7b-v1"
                mimi_name = getattr(loaders, "MIMI_NAME", "tokenizer-e351c8d8-checkpoint125.safetensors")
                tok_name = getattr(loaders, "TEXT_TOKENIZER_NAME", "tokenizer_spm_32k_3.model")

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
                    raise RuntimeError(f"Could not download {mimi_name}: {last_err}")

                tok_weight = None
                for repo in (base_repo, self.hf_repo):
                    try:
                        tok_weight = hf_hub_download(repo, tok_name)
                        break
                    except Exception as e:
                        last_err = e
                        continue
                if not tok_weight:
                    raise RuntimeError(f"Could not download {tok_name}: {last_err}")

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
                    raise RuntimeError(f"Could not find PersonaPlex LM weights: {last_err}")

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
                logger.info(f"[VoiceCall] PersonaPlex loaded on {device} (4bit={quantize_4bit})")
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

                voice_path = self._resolve_voice_prompt_path(voice_prompt_id)
                if voice_path is not None:
                    if voice_path.suffix == ".pt" and hasattr(lm_gen, "load_voice_prompt_embeddings"):
                        lm_gen.load_voice_prompt_embeddings(str(voice_path))
                    elif hasattr(lm_gen, "load_voice_prompt"):
                        lm_gen.load_voice_prompt(str(voice_path))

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

                        # Drain stale mic frames queued during prefill so PersonaPlex starts in real time
                        while True:
                            try:
                                in_queue.get_nowait()
                            except queue.Empty:
                                break

                        on_event({"type": "status", "state": "live", "message": "Connected (PersonaPlex)"})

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
                logger.error(f"[VoiceCall] PersonaPlex streaming error: {e}", exc_info=True)
                on_event({"type": "error", "message": f"Voice inference error: {e}"})
            finally:
                self._last_used_ts = time.time()
                self.state = "ready" if self._lm is not None else "idle"
                on_event({"type": "status", "state": "ended", "message": "Call ended"})

        t = threading.Thread(target=_worker, name="personaplex-call", daemon=True)
        t.start()
        return t


# ── WebRTC Full-Duplex Call Session ──────────────────────────────────────────


def _make_outbound_track_class():
    from aiortc import MediaStreamTrack
    import av

    class OutboundVoiceTrack(MediaStreamTrack):
        kind = "audio"

        def __init__(self, out_queue: "queue.Queue[np.ndarray]", stop_event: threading.Event):
            super().__init__()
            self._out_queue = out_queue
            self._stop_event = stop_event
            self._buf = np.zeros(0, dtype=np.float32)
            self._buf_lock = threading.Lock()
            self._pts = 0
            self._start_time: Optional[float] = None
            self._out_rate = 48000
            self._samples_per_frame = 960  # 20ms @ 48kHz
            self._preroll_samples = 960 * 8  # 160ms jitter buffer (2x 80ms frames)
            self._playing = False

        def clear_buffer(self) -> None:
            with self._buf_lock:
                self._buf = np.zeros(0, dtype=np.float32)
                self._playing = False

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
                elif delay < -0.15:
                    # Resync clock after heavy startup/event-loop stalls to avoid burst-draining frames
                    self._start_time = time.monotonic() - (self._pts / self._out_rate)

            with self._buf_lock:
                # Drain any ready chunks into our continuous playback buffer
                while True:
                    try:
                        chunk_24k = self._out_queue.get_nowait()
                    except queue.Empty:
                        break
                    if chunk_24k.size > 0:
                        x_old = np.arange(chunk_24k.size, dtype=np.float32)
                        x_new = np.linspace(0, chunk_24k.size - 1, chunk_24k.size * 2, dtype=np.float32)
                        up = np.interp(x_new, x_old, chunk_24k).astype(np.float32)
                        self._buf = np.concatenate([self._buf, up])

                if not self._playing and self._buf.size >= self._preroll_samples:
                    self._playing = True

                if self._playing and self._buf.size >= self._samples_per_frame:
                    samples = self._buf[: self._samples_per_frame]
                    self._buf = self._buf[self._samples_per_frame :]
                else:
                    if self._buf.size < self._samples_per_frame:
                        self._playing = False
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
        engine_name: str,
        voice_prompt: str,
        ollama_model: str,
        system_prompt: str,
        language: str = "auto",
        rag_enabled: bool = True,
        demo_echo: bool = False,
    ) -> None:
        self.call_id = call_id
        self.persona = persona
        self.engine_name = engine_name
        self.voice_prompt = voice_prompt
        self.ollama_model = ollama_model
        self.system_prompt = system_prompt
        self.language = (language or "auto").strip().lower()
        self.rag_enabled = bool(rag_enabled)
        self.demo_echo = demo_echo
        self.started_at = time.time()

        self.pc: Any = None
        self.dc: Any = None
        self.outbound_track: Any = None
        self.in_queue: "queue.Queue[Optional[np.ndarray]]" = queue.Queue(maxsize=48)
        self.out_queue: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=256)
        self.stop_event = threading.Event()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._inbound_task: Optional[asyncio.Task] = None
        self._worker_thread: Optional[threading.Thread] = None
        self._last_status_event: Optional[dict[str, Any]] = None
        self._closed = False

    def emit_event(self, payload: dict[str, Any]) -> None:
        if payload.get("type") == "status":
            self._last_status_event = dict(payload)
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

    async def start(
        self,
        sdp: str,
        sdp_type: str,
        direct_engine: DirectBrainEngine,
        personaplex_engine: PersonaPlexEngine,
    ) -> dict[str, Any]:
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
        self.outbound_track = OutboundTrack(self.out_queue, self.stop_event)
        self.pc.addTrack(self.outbound_track)

        @self.pc.on("datachannel")
        def on_datachannel(channel):
            if channel.label == "events":
                self.dc = channel

                def _flush_latest_status():
                    ev = self._last_status_event or {
                        "type": "status",
                        "state": "connecting",
                        "message": "Audio channel open",
                        "call_id": self.call_id,
                    }
                    self.emit_event(ev)

                @channel.on("open")
                def on_dc_open():
                    _flush_latest_status()

                if getattr(channel, "readyState", "") == "open":
                    _flush_latest_status()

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
                resampler = av.AudioResampler(format="flt", layout="mono", rate=24000)
                buf = np.zeros(0, dtype=np.float32)
                frame_sz = 1920  # 80ms @ 24kHz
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

        t_wait = time.monotonic()
        while self.pc.iceGatheringState != "complete" and (time.monotonic() - t_wait) < 2.5:
            await asyncio.sleep(0.05)

        if self.demo_echo:
            self.emit_event({"type": "status", "state": "live", "message": "Echo test active (no GPU model)"})
        elif self.engine_name == "personaplex":
            self._worker_thread = personaplex_engine.create_session_runner(
                system_prompt=self.system_prompt,
                voice_prompt_id=self.voice_prompt,
                in_queue=self.in_queue,
                out_queue=self.out_queue,
                on_event=self.emit_event,
                stop_event=self.stop_event,
            )
        else:
            # Free PersonaPlex VRAM if previously loaded so Ollama (Gemma4-12B) + TTS have full GPU
            if personaplex_engine._lm is not None:
                await asyncio.to_thread(personaplex_engine.unload_sync)
            tts_backend = (
                "qwen3_tts"
                if self.engine_name == "direct_qwen3_tts"
                else (
                    "silero_ru"
                    if self.engine_name == "direct_silero_ru"
                    else (
                        "chatterbox_ml"
                        if self.engine_name == "direct_chatterbox_ml"
                        else ("chatterbox" if self.engine_name == "direct_chatterbox" else "kokoro")
                    )
                )
            )
            self._worker_thread = direct_engine.create_session_runner(
                system_prompt=self.system_prompt,
                voice_id=self.voice_prompt,
                tts_backend=tts_backend,
                ollama_model=self.ollama_model,
                language=self.language,
                rag_enabled=self.rag_enabled,
                in_queue=self.in_queue,
                out_queue=self.out_queue,
                on_barge_in=lambda: self.outbound_track.clear_buffer() if self.outbound_track else None,
                on_event=self.emit_event,
                stop_event=self.stop_event,
            )

        return {
            "call_id": self.call_id,
            "sdp": self.pc.localDescription.sdp,
            "type": self.pc.localDescription.type,
            "engine": self.engine_name,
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
        self.direct_engine = DirectBrainEngine()
        self.personaplex_engine = PersonaPlexEngine()
        self.active_session: Optional[VoiceCallSession] = None
        self._call_lock = asyncio.Lock()

    async def start_call(
        self,
        *,
        sdp: str,
        sdp_type: str,
        persona_id: str,
        engine: str,
        voice_prompt: str,
        ollama_model: str,
        custom_prompt: str,
        language: str = "auto",
        rag_enabled: Optional[bool] = None,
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

            eff_engine = (
                engine
                if engine in ("direct", "direct_chatterbox", "direct_chatterbox_ml", "direct_silero_ru", "direct_qwen3_tts", "personaplex")
                else (persona.get("engine") or DEFAULT_ENGINE)
            )
            if eff_engine == "personaplex":
                eff_voice = (voice_prompt or persona.get("voice_prompt") or DEFAULT_PERSONAPLEX_VOICE).strip()
            elif eff_engine == "direct_qwen3_tts":
                eff_voice = (voice_prompt or persona.get("qwen3_voice") or DEFAULT_QWEN3_VOICE).strip()
            elif eff_engine == "direct_silero_ru":
                eff_voice = (voice_prompt or persona.get("silero_ru_voice") or DEFAULT_SILERO_RU_VOICE).strip()
            elif eff_engine in ("direct_chatterbox", "direct_chatterbox_ml"):
                eff_voice = (voice_prompt or persona.get("chatterbox_voice") or DEFAULT_CHATTERBOX_VOICE).strip()
            else:
                eff_voice = (voice_prompt or persona.get("kokoro_voice") or DEFAULT_KOKORO_VOICE).strip()
            eff_prompt = (custom_prompt or persona.get("voice_system_prompt") or "").strip()
            eff_model = (ollama_model or persona.get("ollama_model") or "").strip()
            eff_lang = (language or persona.get("language") or "auto").strip().lower()
            eff_rag = bool(persona.get("rag_enabled", True)) if rag_enabled is None else bool(rag_enabled)

            session = VoiceCallSession(
                call_id=uuid.uuid4().hex[:12],
                persona=persona,
                engine_name=eff_engine,
                voice_prompt=eff_voice,
                ollama_model=eff_model,
                system_prompt=eff_prompt,
                language=eff_lang,
                rag_enabled=eff_rag,
                demo_echo=demo_echo,
            )
            self.active_session = session
            try:
                return await session.start(sdp, sdp_type, self.direct_engine, self.personaplex_engine)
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
                "engine": sess.engine_name,
                "persona_id": sess.persona.get("id"),
                "persona_name": sess.persona.get("name"),
                "voice_prompt": sess.voice_prompt,
                "started_at": sess.started_at,
                "demo_echo": sess.demo_echo,
            }
        ollama_models = _list_ollama_models_sync()
        default_model = _pick_default_ollama_model(ollama_models)
        eff_backend, eff_url, _, _ = openai_compat.resolve_effective_backend_sync(
            default_model, core_service.SETTINGS
        )
        eff_state = (
            "in_call" if active_info
            else self.direct_engine.state if self.direct_engine.state != "idle"
            else self.personaplex_engine.state
        )
        return {
            "state": eff_state,
            "error": self.direct_engine.error_message or self.personaplex_engine.error_message,
            "hf_repo": _get_hf_repo(),
            "quantize_4bit": _use_4bit(),
            "gpu": _query_gpu_info(),
            "deps": _check_dependencies(),
            "ollama_models": ollama_models,
            "default_ollama_model": default_model,
            "llm_backend": eff_backend,
            "llm_url": eff_url,
            "active_call": active_info,
        }


_manager = VoiceCallManager()


# ── API Models & Routes ──────────────────────────────────────────────────────


class OfferInput(BaseModel):
    sdp: str
    type: str = "offer"
    persona_id: str = "june"
    engine: str = DEFAULT_ENGINE
    voice_prompt: str = ""
    ollama_model: str = ""
    system_prompt: str = ""
    language: str = "auto"
    rag_enabled: Optional[bool] = None
    demo_echo: bool = False


class HangupInput(BaseModel):
    call_id: str = ""


class PersonaPrefsInput(BaseModel):
    engine: str = ""
    kokoro_voice: str = ""
    chatterbox_voice: str = ""
    silero_ru_voice: str = ""
    qwen3_voice: str = ""
    voice_prompt: str = ""
    language: str = ""
    ollama_model: str = ""
    rag_enabled: Optional[bool] = None
    voice_system_prompt: Optional[str] = None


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


@router.get("/ai/voice/api/personas/{persona_id}/prefs")
async def voice_persona_get_prefs_endpoint(request: Request, persona_id: str):
    _require_owner_or_404(request)
    if not _SAFE_ID_RE.fullmatch(persona_id) or ".." in persona_id:
        raise HTTPException(status_code=400, detail="Invalid persona_id")
    prefs = _load_voice_prefs()
    entry = dict(prefs.get(persona_id) or {})
    return {
        "status": "ok",
        "persona_id": persona_id,
        "prefs": {
            "engine": entry.get("engine") or DEFAULT_ENGINE,
            "kokoro_voice": entry.get("kokoro_voice") or DEFAULT_KOKORO_VOICE,
            "chatterbox_voice": entry.get("chatterbox_voice") or DEFAULT_CHATTERBOX_VOICE,
            "silero_ru_voice": entry.get("silero_ru_voice") or DEFAULT_SILERO_RU_VOICE,
            "qwen3_voice": entry.get("qwen3_voice") or DEFAULT_QWEN3_VOICE,
            "voice_prompt": entry.get("voice_prompt") or DEFAULT_PERSONAPLEX_VOICE,
            "language": entry.get("language") or "auto",
            "ollama_model": entry.get("ollama_model") or "",
            "rag_enabled": bool(entry.get("rag_enabled", True)),
            "voice_system_prompt": entry.get("voice_system_prompt") or "",
        },
    }


@router.post("/ai/voice/api/personas/{persona_id}/prefs")
async def voice_persona_prefs_endpoint(request: Request, persona_id: str, data: PersonaPrefsInput):
    _require_owner_or_404(request)
    if not _SAFE_ID_RE.fullmatch(persona_id) or ".." in persona_id:
        raise HTTPException(status_code=400, detail="Invalid persona_id")
    prefs = _load_voice_prefs()
    entry = dict(prefs.get(persona_id) or {})
    if data.engine in ("direct", "direct_chatterbox", "direct_chatterbox_ml", "direct_silero_ru", "direct_qwen3_tts", "personaplex"):
        entry["engine"] = data.engine
    if data.kokoro_voice:
        entry["kokoro_voice"] = data.kokoro_voice.strip()
    if data.chatterbox_voice:
        entry["chatterbox_voice"] = data.chatterbox_voice.strip()
    if data.silero_ru_voice:
        entry["silero_ru_voice"] = data.silero_ru_voice.strip()
    if data.qwen3_voice:
        entry["qwen3_voice"] = data.qwen3_voice.strip()
    if data.voice_prompt:
        entry["voice_prompt"] = data.voice_prompt.strip()
    if data.language:
        entry["language"] = data.language.strip().lower()
    if data.ollama_model is not None:
        entry["ollama_model"] = data.ollama_model.strip()
    if data.rag_enabled is not None:
        entry["rag_enabled"] = bool(data.rag_enabled)
    if data.voice_system_prompt is not None:
        entry["voice_system_prompt"] = data.voice_system_prompt.strip()
    prefs[persona_id] = entry
    _save_voice_prefs(prefs)
    return {"status": "ok", "prefs": entry}


@router.get("/ai/voice/api/voices")
async def voice_list_endpoint(request: Request):
    _require_owner_or_404(request)
    return {"voices": _list_all_voices()}


_ALLOWED_VOICE_EXTS = {".wav", ".mp3", ".ogg", ".m4a", ".webm", ".flac", ".opus", ".aac"}
_MAX_VOICE_UPLOAD_BYTES = 25 * 1024 * 1024


def _convert_voice_sample_sync(raw_bytes: bytes, src_ext: str, out_path: Path) -> None:
    VOICES_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(suffix=src_ext or ".bin", delete=False) as tf:
        tf.write(raw_bytes)
        tmp_in = tf.name
    try:
        # Convert to clean 24 kHz mono PCM WAV (capped at 20 s for fast Chatterbox conditioning)
        cmd = [
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-i", tmp_in,
            "-ac", "1", "-ar", "24000", "-t", "20",
            "-c:a", "pcm_s16le", "-f", "wav",
            str(out_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode != 0 or not out_path.is_file() or out_path.stat().st_size < 1024:
            err = (res.stderr or "ffmpeg conversion failed").strip()
            raise RuntimeError(err)
    finally:
        try:
            os.unlink(tmp_in)
        except OSError:
            pass


@router.post("/ai/voice/api/voices/upload")
async def voice_upload_endpoint(
    request: Request,
    file: UploadFile = File(...),
    label: str = Form(""),
    persona_id: str = Form(""),
):
    _require_owner_or_404(request)
    orig_name = (file.filename or "voice.wav").strip()
    ext = Path(orig_name).suffix.lower()
    if ext not in _ALLOWED_VOICE_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported audio format '{ext}'. Use WAV, MP3, OGG, M4A, WEBM, or FLAC.",
        )

    raw_bytes = await file.read(_MAX_VOICE_UPLOAD_BYTES + 1)
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Uploaded audio file is empty")
    if len(raw_bytes) > _MAX_VOICE_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="Audio file exceeds 25 MB limit")

    base_label = (label or Path(orig_name).stem or "voice").strip()
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", base_label).strip("._-")[:64]
    if not safe_stem:
        safe_stem = f"voice_{int(time.time())}"
    fname = f"{safe_stem}.wav"
    out_path = VOICES_DIR / fname

    try:
        await asyncio.to_thread(_convert_voice_sample_sync, raw_bytes, ext, out_path)
    except Exception as exc:
        logger.error(f"[VoiceCall] Voice upload conversion failed: {exc}")
        raise HTTPException(status_code=400, detail=f"Audio conversion failed: {exc}")

    # Invalidate cached Chatterbox conditioning & backchannel PCM if overwriting an existing sample
    if _manager.direct_engine._chatterbox_cond_path == str(out_path):
        _manager.direct_engine._chatterbox_cond_path = None
    voice_id = f"custom:{fname}"
    for k in [k for k in list(_manager.direct_engine._backchannel_pcm) if k[1] == voice_id]:
        _manager.direct_engine._backchannel_pcm.pop(k, None)
    pid = (persona_id or "").strip()
    if pid and _SAFE_ID_RE.fullmatch(pid) and ".." not in pid:
        prefs = _load_voice_prefs()
        entry = dict(prefs.get(pid) or {})
        entry["chatterbox_voice"] = voice_id
        if not entry.get("engine"):
            entry["engine"] = "direct_chatterbox"
        prefs[pid] = entry
        _save_voice_prefs(prefs)

    logger.info(f"[VoiceCall] Uploaded custom voice sample '{fname}' (persona={pid or '-'})")
    return {
        "status": "ok",
        "voice": {
            "id": voice_id,
            "name": safe_stem,
            "filename": fname,
            "engine": "direct_chatterbox",
        },
        "voices": _list_all_voices(),
    }


@router.delete("/ai/voice/api/voices/{filename}")
async def voice_delete_endpoint(request: Request, filename: str):
    _require_owner_or_404(request)
    fname = os.path.basename(filename or "").strip()
    if not fname or not _SAFE_ID_RE.fullmatch(fname) or Path(fname).suffix.lower() not in (".wav", ".pt"):
        raise HTTPException(status_code=400, detail="Invalid voice filename")
    target = VOICES_DIR / fname
    if not target.is_file():
        raise HTTPException(status_code=404, detail="Voice file not found")
    try:
        target.unlink()
    except OSError as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    if _manager.direct_engine._chatterbox_cond_path == str(target):
        _manager.direct_engine._chatterbox_cond_path = None

    # Clean up any persona prefs & cached backchannel PCM pointing to the deleted voice
    custom_id = f"custom:{fname}"
    for k in [k for k in list(_manager.direct_engine._backchannel_pcm) if k[1] == custom_id]:
        _manager.direct_engine._backchannel_pcm.pop(k, None)
    prefs = _load_voice_prefs()
    changed = False
    for pid, entry in prefs.items():
        if isinstance(entry, dict):
            if entry.get("chatterbox_voice") == custom_id:
                entry["chatterbox_voice"] = DEFAULT_CHATTERBOX_VOICE
                changed = True
            if entry.get("voice_prompt") == custom_id:
                entry["voice_prompt"] = DEFAULT_PERSONAPLEX_VOICE
                changed = True
    if changed:
        _save_voice_prefs(prefs)

    logger.info(f"[VoiceCall] Deleted custom voice sample '{fname}'")
    return {"status": "ok", "voices": _list_all_voices()}


@router.post("/ai/voice/api/preload")
async def voice_preload_endpoint(request: Request):
    _require_owner_or_404(request)
    try:
        def _warm_direct():
            _manager.direct_engine._get_whisper()
            from tts_service import tts_service
            tts_service._get_pipeline()
        await asyncio.to_thread(_warm_direct)
        _manager.direct_engine.state = "ready"
        return {"status": "ok", "state": "ready", "gpu": _query_gpu_info()}
    except Exception as e:
        return JSONResponse(status_code=500, content={"status": "error", "detail": str(e)})


@router.post("/ai/voice/api/unload")
async def voice_unload_endpoint(request: Request):
    _require_owner_or_404(request)
    await _manager.hangup()
    await asyncio.to_thread(_manager.direct_engine.unload_chatterbox_sync)
    await asyncio.to_thread(_manager.direct_engine.unload_qwen3_tts_sync)
    await asyncio.to_thread(_manager.direct_engine.unload_whisper_sync)
    try:
        from multilingual_tts import get_chatterbox_ml_tts
        await asyncio.to_thread(get_chatterbox_ml_tts()._unload_locked)
    except Exception:
        pass
    await asyncio.to_thread(_manager.personaplex_engine.unload_sync)
    await asyncio.to_thread(_unload_ollama_models_sync)
    return {"status": "ok", "state": "idle", "gpu": _query_gpu_info()}


@router.post("/ai/voice/api/offer")
async def voice_offer_endpoint(request: Request, data: OfferInput):
    _require_owner_or_404(request)
    try:
        return await _manager.start_call(
            sdp=data.sdp,
            sdp_type=data.type,
            persona_id=data.persona_id,
            engine=data.engine,
            voice_prompt=data.voice_prompt,
            ollama_model=data.ollama_model,
            custom_prompt=data.system_prompt,
            language=data.language,
            rag_enabled=data.rag_enabled,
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
    logger.info("[VoiceCall] Mounted voice call applet at /ai/voice (Direct Brain + PersonaPlex)")
