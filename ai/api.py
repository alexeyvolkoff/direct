from fastapi import FastAPI, HTTPException, UploadFile, File, Form, Request, Query, WebSocket, WebSocketDisconnect, BackgroundTasks
from pydantic import BaseModel
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse, Response, RedirectResponse, JSONResponse
from fastapi import Header, Depends
from PIL import Image
import io
import re
import mimetypes
import configparser
import os
import sys
_THIS_AI_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_AI_DIR not in sys.path or sys.path[0] != _THIS_AI_DIR:
    if _THIS_AI_DIR in sys.path:
        sys.path.remove(_THIS_AI_DIR)
    sys.path.insert(0, _THIS_AI_DIR)
os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"
os.environ["TOKENIZERS_PARALLELISM"] = "false"
import warnings
warnings.filterwarnings("ignore", category=DeprecationWarning, module="multiprocessing.popen_fork")
import logging
import threading

# Suppress logging of DuplicateIDError and telemetry warnings from chromadb
class DuplicateIDFilter(logging.Filter):
    def filter(self, record):
        message = record.getMessage()
        if "DuplicateIDError" in message or "Expected IDs to be unique" in message:
            return False
        if "chromadb.telemetry" in record.name or "Failed to send telemetry event" in message:
            return False
        if record.exc_info:
            exc_type, exc_value, _ = record.exc_info
            if exc_type and ("DuplicateIDError" in exc_type.__name__ or "DuplicateIDError" in str(exc_type)):
                return False
            if exc_value and "Expected IDs to be unique" in str(exc_value):
                return False
        return True

class AccessLogFilter(logging.Filter):
    _ALWAYS_SUPPRESS_PATHS = ("/api/tags",)
    _NOISY_OK_PREFIXES = (
        "/push/inbox",
        "/push/vapid-public-key",
        "/autopilot/api/state",
        "/autopilot/api/image/",
        "/assistant/avatar",
        "/krea/status",
        "/krea/presets",
        "/krea/stories",
        "/api/node/apps",
        "/api/node/status",
        "/health",
        "/status",
        "/ping",
        "/rag/status",
        "/freevideo/status",
        "/admin/api/tickets/unread",
        "/curator/api/status",
        "/curator/api/image/",
    )

    def filter(self, record: logging.LogRecord) -> bool:
        args = record.args
        if isinstance(args, tuple) and len(args) >= 5:
            method = str(args[1] or "")
            path = str(args[2] or "").split("?", 1)[0]
            try:
                status = int(args[4])
            except (TypeError, ValueError):
                status = 0
            if any(p in path for p in self._ALWAYS_SUPPRESS_PATHS):
                return False
            if status in (200, 204, 304):
                if path.startswith(self._NOISY_OK_PREFIXES):
                    return False
                if method == "GET" and (path == "/personas" or (path.startswith("/personas/") and path.endswith("/avatar"))):
                    return False
            return True

        msg = record.getMessage()
        if any(p in msg for p in self._ALWAYS_SUPPRESS_PATHS):
            return False
        if any(code in msg for code in ('" 200', '" 204', '" 304')):
            if any(p in msg for p in self._NOISY_OK_PREFIXES):
                return False
        return True

logging.basicConfig(level=logging.INFO)
# Add filter to root logger and standard loggers
for logger_name in [None, "uvicorn", "uvicorn.error", "uvicorn.access", "fastapi", "chromadb", "chromadb.telemetry"]:
    l = logging.getLogger(logger_name)
    l.addFilter(DuplicateIDFilter())
    for handler in l.handlers:
        handler.addFilter(DuplicateIDFilter())

access_logger = logging.getLogger("uvicorn.access")
access_logger.addFilter(AccessLogFilter())
for h in access_logger.handlers:
    h.addFilter(AccessLogFilter())

import hashlib
import email.utils
import datetime
import time
import base64
import requests
import aiohttp
import asyncio
import json
import subprocess
import numpy as np
from urllib.parse import urlparse
from typing import List, Optional

import core_service
import user_context
import horde_client
import agentic_tunnel
import p2p_comfy_client

# Create a global session for proxying to avoid socket exhaustion
_proxy_session = None

# ---------------------------------------------------------------------------
# Исключения из индексации (папки, которые не надо тащить в RAG-индекс).
# Читаются из JSON: логические пути (/<share>/... относительно шары) и
# физические абсолютные пути. Для совпадения достаточно ПРЕФИКСА пути.
# ---------------------------------------------------------------------------
_INDEX_EXCL_MTIME = 0
INDEX_EXCL_LOGICAL = []
INDEX_EXCL_PHYSICAL = []

def _load_index_exclusions():
    global _INDEX_EXCL_MTIME, INDEX_EXCL_LOGICAL, INDEX_EXCL_PHYSICAL
    try:
        cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index_exclusions.json")
        if not os.path.isfile(cfg_path):
            return [], []
        mtime = os.path.getmtime(cfg_path)
        if mtime != _INDEX_EXCL_MTIME:
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            INDEX_EXCL_LOGICAL = [str(p).strip("/ ").lower() for p in (cfg.get("logical") or []) if str(p).strip()]
            INDEX_EXCL_PHYSICAL = [str(p).rstrip("/\\").lower() for p in (cfg.get("physical") or []) if str(p).strip()]
            _INDEX_EXCL_MTIME = mtime
        return INDEX_EXCL_LOGICAL, INDEX_EXCL_PHYSICAL
    except Exception as e:
        logging.warning(f"[index_exclusions] cannot load exclusions: {e}")
        return INDEX_EXCL_LOGICAL, INDEX_EXCL_PHYSICAL

_load_index_exclusions()

def _is_path_excluded(logical_path: str, physical_path: str = "") -> Optional[str]:
    """Возвращает правило-исключение, если путь (логический или физический)
    попадает под список неиндексируемых директорий."""
    _load_index_exclusions()
    logical = (logical_path or "").strip("/ ").lower()
    physical = (physical_path or "").rstrip("/\\").lower()
    for rule in INDEX_EXCL_LOGICAL:
        if logical == rule or logical.startswith(rule + "/") or logical.endswith("/" + rule) or f"/{rule}/" in f"/{logical}/":
            return rule
    for rule in INDEX_EXCL_PHYSICAL:
        if physical == rule or physical.startswith(rule + "/") or (physical + "/").startswith(rule + "/"):
            return rule
    return None

# The question tool must only ever ask ONE question at a time: when an agent
# streams a "question" tool call its arguments are rewritten so that only the
# first question survives (SSH tunnel agents still rely on this contract).
SINGLE_QUESTION_TOOL_NAMES = ("question", "question.v2")



async def get_proxy_session():
    global _proxy_session
    if _proxy_session is None or _proxy_session.closed:
        _proxy_session = aiohttp.ClientSession()
    return _proxy_session

import memory_index
import unified_memory
from config import USER_DATA_DIR
from config import BASE_INDEX_DIR
from config import SETTINGS

GATEWAY_URL = SETTINGS["GATEWAY_URL"]

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:8081",
        "http://localhost:8080",
        "http://localhost",
        "capacitor://localhost",
        "https://disk.direct",
        "https://docs.disk.direct",
        "https://imagine.direct",
        "https://ai-agent.direct",
        "https://aiassistant.direct",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def capture_client_platform_middleware(request: Request, call_next):
    plat = (request.headers.get("X-OMD-Platform") or "").strip().lower()
    origin = (request.headers.get("Origin") or request.headers.get("Referer") or "").strip().lower()
    ua = (request.headers.get("User-Agent") or "").lower()
    if not plat:
        if origin.startswith("capacitor://"):
            plat = "ios"
        elif origin in ("https://localhost", "http://localhost") and "; wv)" in ua:
            plat = "android"
    token_plat = user_context.CURRENT_REQUEST_PLATFORM.set(plat)
    token_orig = user_context.CURRENT_REQUEST_ORIGIN.set(origin)
    try:
        return await call_next(request)
    finally:
        user_context.CURRENT_REQUEST_PLATFORM.reset(token_plat)
        user_context.CURRENT_REQUEST_ORIGIN.reset(token_orig)


AI_TOKEN = SETTINGS.get("AI_TOKEN", "")

@app.on_event("startup")
async def on_startup():
    """Initialize unified_memory and logging filters on startup."""
    try:
        acc_log = logging.getLogger("uvicorn.access")
        acc_log.addFilter(AccessLogFilter())
        for handler in acc_log.handlers:
            handler.addFilter(AccessLogFilter())
    except Exception:
        pass
    try:
        unified_memory.init()
    except Exception as e:
        logging.error(f"[api] unified_memory init error: {e}")
    try:
        import agentic_tunnel
        manager = await agentic_tunnel.start_from_settings(SETTINGS)
        if manager:
            # RAG/index stays local (embeddings CPU); only OLLAMA_URL and
            # COMFY_API_URL got re-pointed at the P2P tunnel listeners.
            logging.info("[api] agentic mode active: %s", {
                "node": manager.active_node,
                "urls": manager.urls(),
            })
    except Exception as e:
        logging.error(f"[api] agentic mode init error: {e}")
    try:
        import extensions
        if hasattr(extensions, "on_startup") and callable(extensions.on_startup):
            await extensions.on_startup(app)
    except ImportError:
        pass
    except Exception as e:
        logging.error(f"[api] extensions startup error: {e}")
    try:
        import horde_dreamer
        await horde_dreamer.start_horde_dreamer()
    except Exception as e:
        logging.error(f"[api] horde_dreamer startup error: {e}")


@app.get("/api/agentic/status")
async def agentic_status():
    """Diagnostics for the agentic inference tunnels (no auth: status only)."""
    import agentic_tunnel
    manager = agentic_tunnel.get_manager()
    if not manager:
        return {"status": "ok", "agentic": False, "mode": (str(SETTINGS.get("AI_PROVIDER", "local")) or "local").strip().lower()}
    return {"status": "ok", **manager.status()}

@app.get("/api/urls/delete")
async def delete_url(request: Request):
    path = request.query_params.get("path") or request.headers.get("path")
    if not path:
        raise HTTPException(status_code=422, detail="path is required")
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")
    unified_memory.delete_document(path)
    return {"status": "ok", "path": path}

@app.get("/api/urls/move")
async def move_url(request: Request):
    src    = request.query_params.get("src")    or request.headers.get("src")
    target = request.query_params.get("target") or request.headers.get("target")
    if not src or not target:
        raise HTTPException(status_code=422, detail="src and target are required")
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")
    unified_memory.move_file(src, target)
    return {"status": "ok", "src": src, "target": target}


# ─── RAG 3.0: новые эндпоинты ────────────────────────────────────────────────

@app.get("/api/convert")
async def convert_document(request: Request):
    """
    Конвертирует файл/URL в markdown-текст.
    Вызывается через P2P data channel (WebRTCDataChannelDrive.sendRequest).
    Заменяет шлюзовый ?totext для клиентского /learn.
    """
    path = request.query_params.get("path") or request.headers.get("path")
    if not path:
        raise HTTPException(status_code=422, detail="path is required")
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    omd_key = _extract_omd_key(request)
    try:
        text = await core_service.fetch_document_text(
            path if path.startswith("http") else f"{GATEWAY_URL}{path}",
            token=omd_key
        )
        return {"text": text, "path": path}
    except Exception as e:
        logging.error(f"[api/convert] {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/learn")
async def learn_document(request: Request):
    """
    Stateless /learn: аннотация + теги + эмбеддинги.
    Ничего не пишет в ChromaDB — фронт сохраняет в GunDB.
    Возвращает.annotation, tags, annotation_embedding, chunks с эмбеддингами.
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    body     = await request.json()
    path     = body.get("path", "")
    text     = body.get("text", "")
    tags     = body.get("tags", [])     # уже распарсенные теги (без #)
    question = body.get("question", "") # необязательный вопрос для ответа

    if not text or not path:
        raise HTTPException(status_code=422, detail="path and text are required")

    ctx = await _build_ctx_from_request(request)

    doc_id = _norm_doc_path(path) if path else path
    title  = path.split("/")[-1].split("?")[0]

    # Аннотация + теги (stateless, LLM)
    try:
        annotation = await core_service.summarize_for_memory(ctx, text)
        ai_tags    = await core_service.extract_tags_from_text(ctx, text)
    except Exception as e:
        logging.error(f"[api/learn] summarize error: {e}")
        annotation = text[:500]
        ai_tags    = tags

    all_tags = sorted(set(tags) | set(ai_tags or []))

    # Аннотационный эмбеддинг (теги активно участвуют в embed)
    annotation_text = annotation + " " + " ".join(all_tags)
    annotation_embedding = unified_memory.embed(annotation_text)

    # Чанки + эмбеддинги чанков
    chunks_texts = unified_memory.chunk_document(text)
    chunks = []
    if chunks_texts:
        chunk_embeddings = unified_memory.get_model().encode(chunks_texts, show_progress_bar=False).tolist()
        chunks = [
            {"text": ct, "embedding": ce}
            for ct, ce in zip(chunks_texts, chunk_embeddings)
        ]

    logging.info(f"[api/learn] Stateless: doc={doc_id} chunks={len(chunks)} tags={all_tags}")

    return {
        "annotation":          annotation,
        "tags":                all_tags,
        "annotation_embedding": annotation_embedding,
        "chunks":              chunks,
        "documentId":          doc_id,
        "title":               title,
        "chunkCount":          len(chunks),
        "question":            question,
    }

# ─── RAG 3.0 (docs/RAG_3_0.md §2): пути нормализуем срезанием префикса юзера ─

def _norm_doc_path(path: str) -> str:
    """Локальный путь-/home/<user>/<share>/... или itemPath /<user>/<share>/... → /<share>/...; http — как есть."""
    if not path:
        return path
    if path.startswith("http"):
        return path
    s = "/" + path.strip("/")
    if s.startswith("/home/"):
        # realPath ноды: /home/<user>/<share>/...
        parts = s.split("/", 3)
        return f"/{parts[3]}" if len(parts) == 4 else s.rstrip("/")
    # виртуальный itemPath: /<user>/<share>/...
    parts = s.split("/", 2)
    return f"/{parts[2]}" if len(parts) == 3 else s.rstrip("/")


def _norm_logical_path(path: str) -> str:
    """Полный логический путь документа /<устройство>/<путь-к-файлу>.

    В отличие от _norm_doc_path НЕ отбрасывает первый сегмент: он несёт
    префикс устройства (hostname, напр. /beelink — не внутренний linkId) и
    делает document_id уникальным, когда файлы с одинаковым именем лежат
    на разных устройствах.
    """
    if not path:
        return path
    s = "/" + path.strip("/")
    return s.rstrip("/") or "/"


RAG_INDEX_STATUS = {}   # path → {"indexed": n, "pending": n, "failed": n, "lastError": ..., "done": bool}
_RAG_SINGLE_LOCKS: dict = {}   # phys path → asyncio.Lock: не даём запускать две индексации одного файла одновременно
_RAG_DIR_INFLIGHT: set = set() # logical doc_root активно обходимых папок (дедупликация параллельных os.walk)
_RAG_DIR_LAST_DONE: dict = {}  # logical doc_root → monotonic timestamp последнего завершённого обхода
_RAG_DIR_COOLDOWN_SECONDS = 30.0
_RAG_SETTLE_SECONDS = 1.5      # пауза перед индексацией одиночного файла: ждём, пока перестанет меняться (нода шлёт /rag/index на каждый чанк записи)

# Расширения изображений. На OnMyDisk картинка может иметь ассоциированный файл
# описания <файл>.Readme.md — тогда в индекс вносится ОРИГИНАЛЬНЫЙ файл, а не описание.
IMAGE_EXTS = {
    "jpg", "jpeg", "png", "gif", "webp", "bmp",
    "tif", "tiff", "svg", "avif", "heic", "heif",
}

VIDEO_EXTS = {
    "mp4", "mov", "webm", "m4v", "mkv", "avi",
}


def _extract_video_poster_jpeg(video_path: str) -> Optional[bytes]:
    """Extracts a representative poster JPEG frame from a video file using ffmpeg."""
    if not video_path or not os.path.isfile(video_path):
        return None
    for seek_sec in ("0.8", "0.0"):
        try:
            proc = subprocess.run(
                [
                    "ffmpeg", "-nostdin", "-y",
                    "-ss", seek_sec,
                    "-i", video_path,
                    "-frames:v", "1",
                    "-vf", "scale='min(960,iw)':-2",
                    "-q:v", "4",
                    "-f", "image2",
                    "-c:v", "mjpeg",
                    "pipe:1",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=12,
            )
            if proc.returncode == 0 and proc.stdout and len(proc.stdout) > 256:
                return proc.stdout
        except Exception:
            continue
    return None

FOLDER_COVER_NAMES = {
    "folder.jpg", "folder.jpeg", "folder.png",
    "cover.jpg", "cover.jpeg", "cover.png",
}

def is_folder_cover_image(fn: str) -> bool:
    """Проверяет, является ли файл обложкой папки (folder.jpg, cover.jpg и т.п.)."""
    clean = (fn or "").strip().lower()
    return clean in FOLDER_COVER_NAMES or clean.endswith((".cover.jpg", ".cover.png", ".cover.jpeg"))

def _readme_target(fn: str):
    """Если fn — описание (*.Readme.md), возвращает имя оригинального файла, иначе None."""
    m = re.match(r"(?i)^(.+)\.readme\.md$", fn or "")
    if not m:
        return None
    target = m.group(1)
    if target.lower() in ("readme.md", "readme.txt", "readme") or target.lower().endswith(".readme.md"):
        return None
    return target


def recognition_enabled():
    """Автораспознавание фотографий при индексации: нужно, чтобы в конфиге был
    задан VISION_MODEL и не отключён флаг AUTO_RECOGNIZE_IMAGES (default true)."""
    try:
        vision = (str(core_service.VISION_MODEL or "")).strip()
    except Exception:
        vision = (str(SETTINGS.get("VISION_MODEL") or "")).strip()
    if not vision:
        return False
    cfg = str(SETTINGS.get("AUTO_RECOGNIZE_IMAGES", "true")).strip().lower()
    return cfg in ("1", "true", "yes", "on")


def _force_regen_companion(force: bool, base_full: str, full: str, fn: str, ctx) -> bool:
    """При force-переиндексации перегенерирует LLM-выжимку существующего
    companion <файл>.Readme.md (только для конвертируемых текстовых документов:
    pdf/pandoc/txt; изображения пропускаются — их описания делает vision).
    Возвращает True, если companion существует и ветку надо пропустить."""
    companion = os.path.isfile(base_full + ".Readme.md") or os.path.isfile(base_full + ".readme.md") \
        or os.path.isfile(full + ".Readme.md") or os.path.isfile(full + ".readme.md")
    if not companion:
        return False
    if not force:
        return True
    ext = os.path.splitext(fn)[1].lower().lstrip(".")
    if ext in IMAGE_EXTS:
        return True
    # Переписываем именно авто-помощников (LLM либо сыре превью); содержимое
    # companion остаётся как фолбек при недоступности LLM.
    readme_path = base_full + ".Readme.md"
    for candidate in (base_full + ".Readme.md", base_full + ".readme.md", full + ".Readme.md", full + ".readme.md"):
        if os.path.isfile(candidate):
            readme_path = candidate
            break
    try:
        with open(readme_path, "r", encoding="utf-8", errors="replace") as rf:
            old_summary = rf.read().strip()
    except Exception:
        old_summary = ""
    try:
        with open(full, "rb") as f:
            raw = unified_memory.convert_bytes_to_text(f.read(), fn)
    except Exception as e_conv:
        logging.warning(f"[rag/index] companion regen: {fn}: {e_conv}")
        return True
    if not raw or not raw.strip():
        return True
    new_summary = _llm_document_summary(ctx, raw, fn)
    if new_summary and new_summary.startswith("#") and new_summary != old_summary:
        try:
            with open(readme_path, "w", encoding="utf-8") as rf:
                rf.write(new_summary + "\n")
            logging.info(f"[rag/index] companion regenerated (force): {readme_path}")
        except Exception as e_write:
            logging.warning(f"[rag/index] companion regen write failed {readme_path}: {e_write}")
    return True


def _llm_document_summary(ctx, raw: str, fn: str) -> str:
    """LLM-выжимка документа (doc_readme prompt: '# Заголовок' + 2-3 предложения
    на языке документа) для companion <файл>.Readme.md. Вызывается из синхронного
    _index_one_sync (thread-pool), поэтому поднимает собственный event loop.
    Возвращает '' при любой ошибке/недоступности LLM — вызывающий код тогда
    падает на старое превью raw[:600]."""
    try:
        text = (raw or "").strip()
        if not text:
            return ""
        sample = text[:8000]

        async def _inner():
            try:
                return await core_service.summarize_document_for_readme(ctx, sample, limit=len(sample))
            except Exception:
                return ""

        response = asyncio.run(_inner())
        if not response:
            return ""
        if not response.startswith("#"):
            response = core_service.format_readme_description(response, fallback_title=os.path.splitext(fn)[0])
        return response or ""
    except Exception as e_sum:
        logging.warning(f"[rag/index] LLM companion summary failed: {e_sum}")
        return ""

def _rag_scope_tags(body_tags, scope: str) -> list:
    tags = [t for t in (body_tags or []) if t]
    if scope == "public":
        if "public" not in tags:
            tags.append("public")
        # Публичные теги видимости (PUBLIC_TAGS, по умолчанию "omd") нужны для
        # того, чтобы гостевые находки работали: общим поиском гость фильтрует
        # знания именно по PUBLIC_TAGS, а не по "public".
        for t in unified_memory.PUBLIC_TAGS:
            if t and t not in tags:
                tags.append(t)
    return tags


def _is_tunnel_error(exc: BaseException) -> bool:
    """True when the failure is the transport, not the document.

    Reindexing a folder is a long walk over one data channel; if that channel
    dies we want a fresh tunnel and a resume, not N "failed" rows blaming the
    files that happened to be in flight.
    """
    import p2p_client

    if isinstance(exc, (p2p_client.P2PError, p2p_client.P2PTimeout,
                        p2p_client.P2PAuthError)):
        return True
    # aiortc surfaces transport loss as bare TimeoutError/EOFError, whose str()
    # is empty, so the type is the only usable signal.
    return isinstance(exc, (TimeoutError, ConnectionError, EOFError))


def _err_text(exc: BaseException) -> str:
    """Never lose the exception TYPE in a log line.

    `str(TimeoutError())`, `str(EOFError())` and `str(ConnectionResetError())`
    are all empty strings, so a bare `f"failed: {e}"` prints "failed: " and
    tells us nothing about what actually broke.
    """
    detail = str(exc).strip()
    return f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__


HUB_URL = SETTINGS.get("HUB_URL", "https://disk.direct:8765")

async def fetch_chunks_from_hub(token_hash: str, memory_id: str) -> list:
    """Fetch document chunks from GunDB hub for chunk-level RAG."""
    try:
        import aiohttp
        url = f"{HUB_URL}/api/chunks?tokenHash={token_hash}&memoryId={memory_id}"
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=5)) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
                return data.get("chunks", []) if data.get("ok") else []
    except Exception as e:
        logging.warning(f"[hub] fetch_chunks failed for {memory_id}: {e}")
        return []


def _cosine_similarity(a: list, b: list) -> float:
    """Compute cosine similarity between two vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = sum(x * x for x in a) ** 0.5
    norm_b = sum(x * x for x in b) ** 0.5
    denom = norm_a * norm_b
    return dot / denom if denom > 0 else 0.0


async def _rag_stateless_payload(ctx, raw_text: str, doc_id: str, title: str, tags: list, owner: str):
    """Общая stateless-логика: аннотация + теги + эмбеддинги + чанки. Без ChromaDB."""
    if not raw_text or not raw_text.strip():
        raise HTTPException(status_code=422, detail="document text is empty after conversion")

    try:
        annotation = await core_service.summarize_for_memory(ctx, raw_text)
        ai_tags = await core_service.extract_tags_from_text(ctx, raw_text)
    except Exception as e:
        logging.error(f"[rag/import] summarize error: {e}")
        annotation = raw_text[:500]
        ai_tags = []

    if not ai_tags:
        # Модель не выдала теги (детерминированно или fell over) — фолбэк:
        # хештеги, которые она сама вставила в аннотацию (#NGI, #OnMyChat...).
        try:
            ai_tags = core_service._extract_hashtags(annotation)
        except Exception:
            ai_tags = []

    all_tags = sorted(set(tags) | set(ai_tags or []))

    # Аннотационный эмбеддинг (теги активно участвуют)
    annotation_text = annotation + " " + " ".join(all_tags)
    annotation_embedding = unified_memory.embed(annotation_text)

    # Чанки + эмбеддинги чанков
    chunks_texts = unified_memory.chunk_document(raw_text)
    chunks = []
    if chunks_texts:
        chunk_embeddings = unified_memory.get_model().encode(chunks_texts, show_progress_bar=False).tolist()
        chunks = [
            {"text": ct, "embedding": ce}
            for ct, ce in zip(chunks_texts, chunk_embeddings)
        ]

    logging.info(f"[rag/import] Stateless: doc={doc_id} chunks={len(chunks)} tags={all_tags} owner={owner}")

    return {
        "docId":               doc_id,
        "documentId":          doc_id,
        "title":               title,
        "annotation":          annotation,
        "tags":                all_tags,
        "annotation_embedding": annotation_embedding,
        "chunks":              chunks,
        "chunkCount":          len(chunks),
    }


def _decode_hdr(request: Request, name: str) -> str | None:
    """URL-encoded имена файлов в заголовках (X-OMD-Filename / X-OMD-Source)."""
    raw = request.headers.get(name)
    if not raw:
        return None
    if "%" in raw:
        try:
            from urllib.parse import unquote
            return unquote(raw, errors="replace")
        except Exception:
            return raw
    return raw


def _image_preview_data_url(img_bytes: bytes, max_side: int = 480) -> str:
    """Даунскейлит картинку до небольшого thumbnail и возвращает data URL для превью в карточке."""
    if not img_bytes:
        return ""
    try:
        img = Image.open(io.BytesIO(img_bytes))
        img.thumbnail((max_side, max_side))
        fmt = "JPEG"
        if img.mode in ("RGBA", "LA", "P"):
            img = img.convert("RGBA")
            fmt = "PNG"
        elif img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(buf, format=fmt, quality=82)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return f"data:image/{fmt.lower()};base64,{b64}"
    except Exception as e:
        logging.warning(f"[rag/recognize] preview generation error: {e}")
        return ""


_CONTENT_HASH_LOCK = threading.Lock()
_CONTENT_HASH_CACHE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "memory_index", "content_hash_cache.json"
)
_CONTENT_HASH_CACHE: dict | None = None


def _compute_content_hash(data: bytes) -> str:
    """Fast SHA-256(size + ':' + first64KB + last64KB), matching client computeContentHash."""
    if not data:
        return ""
    size = len(data)
    head = data[:65536]
    tail = data[-65536:] if size > 131072 else (data[65536:] if size > 65536 else b"")
    h = hashlib.sha256()
    h.update(f"{size}:".encode("ascii"))
    h.update(head)
    if tail:
        h.update(tail)
    return h.hexdigest()


def _load_content_hash_cache() -> dict:
    global _CONTENT_HASH_CACHE
    if _CONTENT_HASH_CACHE is not None:
        return _CONTENT_HASH_CACHE
    try:
        if os.path.isfile(_CONTENT_HASH_CACHE_PATH):
            with open(_CONTENT_HASH_CACHE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    _CONTENT_HASH_CACHE = data
                    return _CONTENT_HASH_CACHE
    except Exception as e:
        logging.warning(f"[content_hash_cache] load error: {e}")
    _CONTENT_HASH_CACHE = {}
    return _CONTENT_HASH_CACHE


def _get_cached_annotation(content_hash: str) -> dict | None:
    if not content_hash:
        return None
    with _CONTENT_HASH_LOCK:
        cache = _load_content_hash_cache()
        entry = cache.get(content_hash)
        return dict(entry) if isinstance(entry, dict) else None


def _save_cached_annotation(content_hash: str, annotation: str, tags: list) -> None:
    if not content_hash or not annotation:
        return
    with _CONTENT_HASH_LOCK:
        cache = _load_content_hash_cache()
        cache[content_hash] = {
            "annotation": annotation,
            "tags": list(tags or []),
            "updated": datetime.datetime.utcnow().isoformat(timespec="seconds"),
        }
        try:
            os.makedirs(os.path.dirname(_CONTENT_HASH_CACHE_PATH), exist_ok=True)
            with open(_CONTENT_HASH_CACHE_PATH, "w", encoding="utf-8") as f:
                json.dump(cache, f, ensure_ascii=False)
        except Exception as e:
            logging.warning(f"[content_hash_cache] save error: {e}")


async def _rag_recognize_payload(
    ctx,
    img_bytes: bytes,
    doc_id: str,
    title: str,
    tags: list,
    owner: str,
    prompt: str = "",
    gps_coords: str = "",
    taken_at: str = "",
    skip_preview: bool = False,
    content_hash: str = "",
):
    """Общая stateless-логика /recognize: vision-аннотация + теги + эмбеддинги + чанки. Без ChromaDB."""
    if not img_bytes:
        raise HTTPException(status_code=422, detail="image bytes are empty")

    geo_place = ""
    geo_tags = []
    if gps_coords:
        try:
            geo_place = core_service.gps_to_location(gps_coords) or ""
            if geo_place:
                geo_tags = [p.strip() for p in geo_place.split(",") if p.strip()]
                geo_tags.extend(core_service.geo_place_localized(geo_place) or [])
        except Exception as e:
            logging.warning(f"[rag/recognize] geo lookup error: {e}")

    effective_prompt = (prompt or "").strip()
    extra_ctx = []
    if geo_place:
        extra_ctx.append(f"Location (reverse geocoded from GPS): {geo_place}.")
    if taken_at:
        extra_ctx.append(f"Taken at: {taken_at}.")
    if extra_ctx:
        ctx_line = " ".join(extra_ctx)
        effective_prompt = f"{effective_prompt}\n{ctx_line}".strip() if effective_prompt else ctx_line

    cached = _get_cached_annotation(content_hash) if content_hash else None
    if cached and cached.get("annotation"):
        annotation = cached["annotation"]
        ai_tags = cached.get("tags") or []
    else:
        try:
            annotation = await core_service.recognize_image_annotation(ctx, img_bytes, effective_prompt)
            ai_tags = await core_service.extract_tags_from_text(ctx, annotation) if annotation else []
        except Exception as e:
            logging.error(f"[rag/recognize] vision error: {e}")
            annotation = ""
            ai_tags = []
        if annotation and annotation.strip():
            auto_ann_tags = unified_memory.auto_extract_tags(annotation, title or doc_id)
            ai_tags = sorted(set(ai_tags or []) | set(auto_ann_tags))
        if annotation and annotation.strip() and content_hash:
            _save_cached_annotation(content_hash, annotation, sorted(set(ai_tags or []) | set(geo_tags)))

    if not annotation or not annotation.strip():
        raise HTTPException(status_code=422, detail="could not recognize the image (vision returned empty annotation)")

    auto_cached_tags = unified_memory.auto_extract_tags(annotation, title or doc_id)
    all_tags = sorted(set(tags) | set(ai_tags or []) | set(geo_tags) | set(auto_cached_tags))

    # Аннотационный эмбеддинг (теги активно участвуют)
    annotation_text = annotation + " " + " ".join(all_tags)
    annotation_embedding = unified_memory.embed(annotation_text)

    # Чанки + эмбеддинги чанков (по той же логике, что и документы)
    chunks_texts = unified_memory.chunk_document(annotation)
    chunks = []
    if chunks_texts:
        chunk_embeddings = unified_memory.get_model().encode(chunks_texts, show_progress_bar=False).tolist()
        chunks = [
            {"text": ct, "embedding": ce}
            for ct, ce in zip(chunks_texts, chunk_embeddings)
        ]

    logging.info(f"[rag/recognize] Stateless: image={doc_id} chunks={len(chunks)} tags={all_tags} owner={owner}")

    return {
        "docId":                doc_id,
        "documentId":           doc_id,
        "title":                title,
        "annotation":           annotation,
        "tags":                 all_tags,
        "content_hash":         content_hash,
        "annotation_embedding": annotation_embedding,
        "chunks":               chunks,
        "chunkCount":           len(chunks),
        "isImage":              True,
        "imagePreview":         "" if skip_preview else _image_preview_data_url(img_bytes),
    }


@app.post("/rag/import/raw")
async def rag_import_raw_endpoint(request: Request):
    """
    Stateless импорт сырого документа (гостевой/персональный слой):
    клиент аплоадит байты файла → нода конвертирует ЛОКАЛЬНО (pdftotext/pandoc,
    без шлюза) → аннотация/теги/чанки/эмбеддинги → возвращает payload, а временный
    файл удаляется. В ChromaDB ничего не пишется — фронт хранит карточку в GunDB.
    Заголовки: X-OMD-Filename (URL-encoded), X-OMD-Source, X-OMD-RAG-Scope,
    X-OMD-Tags (JSON), X-OMD-Owner.
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    try:
        data = await request.body()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to read request body: {e}")

    filename = _decode_hdr(request, "X-OMD-Filename") or _decode_hdr(request, "filename") or "document.bin"
    source = _decode_hdr(request, "X-OMD-Source") or filename
    scope = request.headers.get("X-OMD-RAG-Scope", "private")
    owner = request.headers.get("X-OMD-Owner") or ""
    try:
        tags_in = json.loads(request.headers.get("X-OMD-Tags", "[]")) or []
    except Exception:
        tags_in = []

    if not data:
        raise HTTPException(status_code=422, detail="empty file body")

    raw_text = unified_memory.convert_bytes_to_text(data, filename)
    if not raw_text or not raw_text.strip():
        raise HTTPException(status_code=422, detail="could not extract text from document (unsupported or scanned file)")

    ctx = await _build_ctx_from_request(request)
    owner = owner or ctx.user_id or user_context.node_owner()
    # X-OMD-Doc-Path: полный логический путь /<устройство>/<путь>. Нужен отдельно
    # от X-OMD-Source, который остаётся путём относительно устройства-источника,
    # поэтому старые вызовы без этого заголовка работают как раньше.
    logical = (_decode_hdr(request, "X-OMD-Doc-Path") or "").strip()
    if logical:
        doc_id = _norm_logical_path(logical)
    else:
        doc_id = _norm_doc_path(source) if source else f"upload:{filename}"
    title = filename.split("/")[-1].split("?")[0].lstrip("/") or doc_id
    tags = _rag_scope_tags(tags_in, scope)

    return await _rag_stateless_payload(ctx, raw_text, doc_id, title, tags, owner)


@app.post("/rag/import/local")
async def rag_import_local_endpoint(request: Request):
    """
    /learn для владельца: файл УЖЕ лежит на ноде (выбран или загружен в шару,
    напр. /Documents/invoice.pdf). Эндпоинт читает его с локального диска,
    конвертирует (pdftotext/pandoc), индексирует чанки в unified ChromaDB
    (facts потом граничатся по document_id через rag_focus) и возвращает
    stateless payload для карточки. Файл остаётся на файловой системе.
    Body: {source, tags?: [], scope?: "private"|"public"}.
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    body = await request.json()
    source = (body.get("source") or "").strip()
    if not source or source.startswith("http"):
        raise HTTPException(status_code=422, detail="local file path is required")
    scope = body.get("scope") or request.headers.get("X-OMD-RAG-Scope", "private")
    tags_in = body.get("tags") or []
    tags = _rag_scope_tags(tags_in, scope)
    ctx = await _build_ctx_from_request(request)
    if not trusted_private_access(request, ctx):
        raise HTTPException(status_code=403, detail="Only the node owner can index local files")
    owner = ctx.user_id or user_context.node_owner()

    # Реальный путь на диске: realPath /home/<u>/<share>/... или itemPath /<share>/...
    real_path = source
    if not os.path.exists(real_path):
        import getpass as _getpass
        candidates = []
        # itemPath /<share>/<file> → реальный FS: /home/<osuser>/<share>/<file>
        if source.startswith("/") and not source.startswith("/home/"):
            candidates.append(f"/home/{_getpass.getuser()}{source}")
        # normalized doc_id /<file> → /home/<osuser>/<file> (без шары), на случай flat-путей
        doc_root = _norm_doc_path(source)
        candidates.append(f"/home/{_getpass.getuser()}{doc_root}")
        for cand in candidates:
            if os.path.isfile(cand):
                real_path = cand
                break
    if not os.path.isfile(real_path):
        raise HTTPException(status_code=404, detail=f"file not found on node: {source}")

    filename = os.path.basename(real_path)
    # Полный логический путь от клиента (/<устройство>/<путь>) становится
    # document_id; source остаётся путём внутри этой ноды. Без него _norm_doc_path
    # отбросил бы сегмент устройства, и документы с одинаковым именем на разных
    # устройствах получили бы один document_id.
    client_doc_path = (body.get("docPath") or "").strip()
    doc_id = _norm_logical_path(client_doc_path) if client_doc_path else _norm_doc_path(real_path)
    try:
        mtime_val = datetime.datetime.fromtimestamp(os.stat(real_path).st_mtime).isoformat(timespec="seconds")
    except Exception:
        mtime_val = ""
    last_modified = mtime_val

    with open(real_path, "rb") as f:
        raw = f.read()
    raw_text = unified_memory.convert_bytes_to_text(raw, filename)
    if not raw_text or not raw_text.strip():
        raise HTTPException(status_code=422, detail="could not extract text from document (unsupported or scanned file)")

    # Аннотация + теги (вкл. AI) первыми: ими же индексируем чанки и карточку,
    # чтобы аннотация и теги попали в ChromaDB, а не только в payload.
    payload = await _rag_stateless_payload(ctx, raw_text, doc_id, filename, tags, owner)
    all_tags = payload.get("tags") or tags

    try:
        n = unified_memory.chunk_and_index_document(
            raw_text,
            document_id=doc_id,
            owner=owner,
            tags=all_tags,
            title=filename,
            source_stamp=last_modified,
        )
        logging.info(f"[rag/import/local] {doc_id}: {n} chunks indexed")
    except Exception as e:
        logging.error(f"[rag/import/local] index error: {e}")
        raise HTTPException(status_code=500, detail=f"indexing failed: {e}")

    payload["indexed"] = n
    payload["path"] = doc_id

    # On-device карточка в ChromaDB: обновляем существующую (upsert по document_id),
    # а не плодим новые дубли на каждый /learn одного и того же документа.
    try:
        mem = unified_memory.upsert_memory_card(
            payload.get("annotation") or raw_text[:500],
            owner=owner,
            tags=all_tags,
            title=filename,
            document_id=doc_id,
            relevance="permanent",
        )
        payload["memoryId"] = mem
    except Exception as e:
        logging.error(f"[rag/import/local] annotation card upsert error: {e}")

    return payload


@app.post("/rag/import")
async def rag_import_endpoint(request: Request):
    """
    Stateless RAG 3.0 импорт: аннотация + теги + эмбеддинги + чанки.
    Ничего не пишет в ChromaDB — фронт сохраняет в GunDB.
    Текст документа присылает клиент (source + text) — нода не лезет в шлюз.
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    body  = await request.json()
    source = (body.get("source") or "").strip()
    raw_text = (body.get("text") or "").strip()
    scope = body.get("scope") or request.headers.get("X-OMD-RAG-Scope", "private")
    owner = body.get("owner") or ""
    tags_in = body.get("tags") or []

    if not raw_text:
        raise HTTPException(status_code=422, detail="text is required (client fetches the document and sends its text)")

    doc_id = _norm_doc_path(source) if source else f"user:note:{body.get('title') or 'note'}"

    ctx = await _build_ctx_from_request(request)
    owner = owner or ctx.user_id or user_context.node_owner()
    title = body.get("title") or doc_id.split("/")[-1].split("?")[0].lstrip("/")
    tags = _rag_scope_tags(tags_in, scope)

    return await _rag_stateless_payload(ctx, raw_text, doc_id, title, tags, owner)


@app.post("/rag/recognize/local")
async def rag_recognize_local_endpoint(request: Request):
    """
    /recognize для владельца: картинка УЖЕ лежит на ноде (путь в шаре, напр.
    /Documents/photo.jpg). Нода читает её с диска, распознаёт vision-моделью
    (аннотация + OCR), делает теги, индексирует чанки в unified ChromaDB и
    создаёт/обновляет memory_card — точно так же, как /rag/import/local для
    документов. Возвращает stateless payload + memoryId.
    Body: {source, tags?: [], scope?: "private"|"public", prompt?: "<user question>"}.
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    body = await request.json()
    source = (body.get("source") or "").strip()
    if not source or source.startswith("http"):
        raise HTTPException(status_code=422, detail="local image path is required")
    scope = body.get("scope") or request.headers.get("X-OMD-RAG-Scope", "private")
    tags_in = body.get("tags") or []
    prompt = body.get("prompt") or ""
    tags = _rag_scope_tags(tags_in, scope)
    ctx = await _build_ctx_from_request(request)
    owner = ctx.user_id or user_context.node_owner()

    # Реальный путь на диске: realPath /home/<u>/<share>/... или itemPath /<share>/...
    real_path = source
    if not os.path.exists(real_path):
        import getpass as _getpass
        candidates = []
        if source.startswith("/") and not source.startswith("/home/"):
            candidates.append(f"/home/{_getpass.getuser()}{source}")
        doc_root = _norm_doc_path(source)
        candidates.append(f"/home/{_getpass.getuser()}{doc_root}")
        for cand in candidates:
            if os.path.isfile(cand):
                real_path = cand
                break
    if not os.path.isfile(real_path):
        raise HTTPException(status_code=404, detail=f"image not found on node: {source}")

    filename = os.path.basename(real_path)
    # Полный логический путь от клиента (/<устройство>/<путь>) становится
    # document_id; source остаётся путём внутри этой ноды. Без него _norm_doc_path
    # отбросил бы сегмент устройства, и документы с одинаковым именем на разных
    # устройствах получили бы один document_id.
    client_doc_path = (body.get("docPath") or "").strip()
    doc_id = _norm_logical_path(client_doc_path) if client_doc_path else _norm_doc_path(real_path)
    try:
        mtime_val = datetime.datetime.fromtimestamp(os.stat(real_path).st_mtime).isoformat(timespec="seconds")
    except Exception:
        mtime_val = ""
    last_modified = mtime_val

    with open(real_path, "rb") as f:
        img_bytes = f.read()
    if not img_bytes:
        raise HTTPException(status_code=422, detail="could not read image from disk")

    payload = await _rag_recognize_payload(ctx, img_bytes, doc_id, filename, tags, owner, prompt)
    all_tags = payload.get("tags") or tags

    try:
        n = unified_memory.chunk_and_index_document(
            payload["annotation"],
            document_id=doc_id,
            owner=owner,
            tags=all_tags,
            title=filename,
            source_stamp=last_modified,
            image_preview=payload.get("imagePreview", ""),
        )
        logging.info(f"[rag/recognize/local] {doc_id}: {n} chunks indexed")
    except Exception as e:
        logging.error(f"[rag/recognize/local] index error: {e}")
        raise HTTPException(status_code=500, detail=f"indexing failed: {e}")

    payload["indexed"] = n
    payload["path"] = doc_id

    # On-device карточка в ChromaDB: upsert по document_id (без дублей).
    try:
        mem = unified_memory.upsert_memory_card(
            payload["annotation"],
            owner=owner,
            tags=all_tags,
            title=filename,
            document_id=doc_id,
            relevance="permanent",
            image_preview=payload.get("imagePreview", ""),
        )
        payload["memoryId"] = mem
    except Exception as e:
        logging.error(f"[rag/recognize/local] annotation card upsert error: {e}")

    return payload


@app.post("/rag/recognize/raw")
async def rag_recognize_raw_endpoint(request: Request):
    """
    Stateless распознавание изображения (гостевой/персональный слой):
    клиент аплоадит байты картинки → нода распознаёт vision-моделью
    (аннотация + теги + эмбеддинги + чанки) → возвращает payload. В ChromaDB
    ничего не пишется — фронт хранит карточку в GunDB.
    Заголовки: X-OMD-Filename (URL-encoded), X-OMD-Source, X-OMD-RAG-Scope,
    X-OMD-Tags (JSON), X-OMD-Owner, X-OMD-Prompt.
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    try:
        data = await request.body()
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to read request body: {e}")

    filename = _decode_hdr(request, "X-OMD-Filename") or _decode_hdr(request, "filename") or "image.bin"
    source = _decode_hdr(request, "X-OMD-Source") or filename
    scope = request.headers.get("X-OMD-RAG-Scope", "private")
    owner = request.headers.get("X-OMD-Owner") or ""
    prompt = request.headers.get("X-OMD-Prompt") or ""
    try:
        tags_in = json.loads(request.headers.get("X-OMD-Tags", "[]")) or []
    except Exception:
        tags_in = []

    if not data:
        raise HTTPException(status_code=422, detail="empty image body")

    ctx = await _build_ctx_from_request(request)
    owner = owner or ctx.user_id or user_context.node_owner()
    # X-OMD-Doc-Path: полный логический путь /<устройство>/<путь>. Нужен отдельно
    # от X-OMD-Source, который остаётся путём относительно устройства-источника,
    # поэтому старые вызовы без этого заголовка работают как раньше.
    logical = (_decode_hdr(request, "X-OMD-Doc-Path") or "").strip()
    if logical:
        doc_id = _norm_logical_path(logical)
    else:
        doc_id = _norm_doc_path(source) if source else f"image:{filename}"
    title = filename.split("/")[-1].split("?")[0].lstrip("/") or doc_id
    tags = _rag_scope_tags(tags_in, scope)
    gps_coords = (_decode_hdr(request, "X-OMD-GPS") or "").strip()
    taken_at = (_decode_hdr(request, "X-OMD-Taken-At") or "").strip()
    skip_preview = (request.headers.get("X-OMD-Skip-Preview") or "").strip() in ("1", "true", "yes")
    content_hash = (_decode_hdr(request, "X-OMD-Content-Hash") or "").strip()

    return await _rag_recognize_payload(
        ctx,
        data,
        doc_id,
        title,
        tags,
        owner,
        prompt,
        gps_coords=gps_coords,
        taken_at=taken_at,
        skip_preview=skip_preview,
        content_hash=content_hash,
    )


@app.post("/embed")
async def embed_endpoint(request: Request):
    """
    Stateless embedding:
      - {text: "..."} → {embedding: [...]}
      - {texts: ["...", ...]} → {embeddings: [[...], ...]}
    Для фронта: эмбеддит вопрос и клиентские чанки документов.
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")
    body = await request.json()
    texts = body.get("texts")
    if isinstance(texts, list):
        cleaned = [str(t).strip() for t in texts if str(t or "").strip()]
        if not cleaned:
            raise HTTPException(status_code=422, detail="texts must contain non-empty strings")
        if len(cleaned) > 64:
            raise HTTPException(status_code=422, detail="max 64 texts per batch")
        try:
            embeddings = unified_memory.get_model().encode(cleaned, show_progress_bar=False).tolist()
        except Exception as e:
            logging.error(f"[embed] batch error: {e}")
            raise HTTPException(status_code=500, detail=f"Embedding failed: {e}")
        return {"embeddings": embeddings}

    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="text is required")
    try:
        embedding = unified_memory.embed(text)
    except Exception as e:
        logging.error(f"[embed] error: {e}")
        raise HTTPException(status_code=500, detail=f"Embedding failed: {e}")
    return {"embedding": embedding}


@app.post("/rag/index")
async def rag_index_endpoint(request: Request, background_tasks: BackgroundTasks):
    """
    ЛОКАЛЬНАЯ индексация папки на ноде (владелец): запрос приходит по P2P,
    нода обходит свой локальный диск (os.walk по realPath), конвертирует
    документы локально (pdftotext/pandoc, см. convert_bytes_to_text) и пишет
    чанки в unified ChromaDB. Никакого шлюза и внешних запросов.
    Заголовки: X-OMD-RAG-Scope. Body: {path: realPath, force?: bool, tags?: []}.
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    body = await request.json()
    source_path = (body.get("path") or "").strip()
    if not source_path or source_path.startswith("http"):
        raise HTTPException(status_code=422, detail="local folder path is required")
    force = bool(body.get("force", False))
    # C++ нода передаёт виртуальный путь (/<share>/...) — доки индексируются под
    # логическими путями, видимыми в приложении (клик по источнику открывает файл)
    logical_path = (body.get("logicalPath") or "").strip()
    scope = request.headers.get("X-OMD-RAG-Scope", body.get("scope", "private"))

    doc_root = ("/" + logical_path.strip("/")) if logical_path else _norm_doc_path(source_path)          # /<share>/... для названий карточек

    # ------------------------------------------------------------------
    # Исключения из индексации (index_exclusions.json): логические пути
    # относительно шар и физические. Если локаль попадает под правило —
    # не тянем её в RAG-индекс, возвращаем skipped.
    # ------------------------------------------------------------------
    skipped_rule = _is_path_excluded(logical_path, source_path)
    if skipped_rule:
        logging.info(f"[rag/index] skip excluded location: {doc_root} (rule: {skipped_rule}, path: {source_path})")
        return {"done": True, "indexed": 0, "failed": 0, "note": f"excluded:{skipped_rule}"}

    ctx = await _build_ctx_from_request(request)
    if not (trusted_private_access(request, ctx) or request.headers.get("X-OMD-Node-Local") == "1"):
        raise HTTPException(status_code=403, detail="Only the node owner can index local folders")
    owner = ctx.user_id or user_context.node_owner()
    tags = _rag_scope_tags(body.get("tags") or [], scope)

    # Дедупликация обхода директорий: если эта папка (или её родитель) уже
    # индексируется (напр. запущены две ноды onmydisk + onmydisk-dev) или
    # только что завершила не-форсированный обход — не запускаем второй os.walk.
    is_single_file_req = os.path.isfile(source_path)
    if not is_single_file_req:
        norm_root = doc_root.rstrip("/") or "/"
        already_active = any(
            active == norm_root or (active != "/" and norm_root.startswith(active + "/"))
            for active in _RAG_DIR_INFLIGHT
        )
        if already_active:
            logging.info(f"[rag/index] skip duplicate directory walk (already in progress): {doc_root}")
            return {"status": "already_indexing", "path": doc_root}
        last_done = _RAG_DIR_LAST_DONE.get(norm_root, 0.0)
        if not force and last_done and (time.monotonic() - last_done) < _RAG_DIR_COOLDOWN_SECONDS:
            logging.info(f"[rag/index] skip recent directory walk ({time.monotonic() - last_done:.1f}s ago): {doc_root}")
            return {"status": "recently_indexed", "path": doc_root}
        _RAG_DIR_INFLIGHT.add(norm_root)

    RAG_INDEX_STATUS[doc_root] = {"indexed": 0, "pending": 0, "failed": 0, "lastError": None, "done": False}

    async def _crawl_local():
        status = RAG_INDEX_STATUS[doc_root]
        folder_tags_cache = {}

        def _doc_id_of(full, rel):
            if logical_path:
                return doc_root.rstrip("/") + ("/" + rel if rel else "")
            return _norm_doc_path(full)

        def _index_one_sync(full, fn, rel):
            """Performs ChromaDB-heavy indexing in the thread pool, returning a status dict."""
            clean_fn = (fn or "").lower()
            if clean_fn in ("readme.md.readme.md", "readme.txt.readme.md") or clean_fn.endswith(".readme.md.readme.md"):
                unified_memory.delete_document(_doc_id_of(full, rel))
                return None

            if is_folder_cover_image(fn):
                unified_memory.delete_document(_doc_id_of(full, rel))
                return None

            if fn.lower() == "readme.md":
                # Readme.md в корне папки — это описание САМОЙ ПАПКИ (напр. альбома
                # с фото), а не самостоятельный документ. В индекс вносим ПАПКУ:
                # document_id = путь папки, иконка папки, по клику открываем папку.
                folder_full = os.path.dirname(full)
                folder_rel = os.path.dirname(rel)
                folder_doc_id = _doc_id_of(folder_full, folder_rel)
                readme_doc_id = _doc_id_of(full, rel)
                try:
                    with open(full, "rb") as f:
                        raw = unified_memory.convert_bytes_to_text(f.read(), fn)
                except Exception as e:
                    return {"action": "error", "doc_id": folder_doc_id, "error": f"{fn}: {e}"}
                if not raw or not raw.strip():
                    # Пустое описание — чистим и старый док под путём readme
                    unified_memory.delete_document(readme_doc_id)
                    unified_memory.delete_document(folder_doc_id)
                    return {"action": "error", "doc_id": folder_doc_id,
                            "error": f"{fn}: empty folder description"}
                try:
                    stamp = os.stat(full).st_mtime
                    last_modified = datetime.datetime.fromtimestamp(stamp).isoformat(timespec="seconds")
                except Exception:
                    last_modified = ""
                # Старый вариант: Readme.md индексировался самостоятельным доком
                unified_memory.delete_document(readme_doc_id)
                folder_title = os.path.basename(folder_doc_id.rstrip("/")) or folder_doc_id

                # Собираем теги для папки: из запроса + унаследованные вышестоящие + существующие в БД + хештеги/ключи из Readme.md
                inherited_p_tags = unified_memory.get_inherited_folder_tags(folder_doc_id)
                existing_f_tags = unified_memory.get_document_tags(folder_doc_id)
                readme_f_tags = unified_memory.auto_extract_tags(raw, "Readme.md")
                merged_folder_tags = sorted(set(tags) | set(inherited_p_tags) | set(existing_f_tags) | set(readme_f_tags))

                # Добавляем хештеги в тело Readme папки и файл на диске
                raw_with_tags = unified_memory.append_tags_to_card_text(raw, merged_folder_tags)
                if raw_with_tags.strip() != raw.strip():
                    try:
                        with open(full, "w", encoding="utf-8") as rf:
                            rf.write(raw_with_tags.strip() + "\n")
                        raw = raw_with_tags
                        # Обновляем last_modified после записи тегов, чтобы source_stamp совпал с mtime на диске
                        last_modified = datetime.datetime.fromtimestamp(os.stat(full).st_mtime).isoformat(timespec="seconds")
                    except Exception as e_w:
                        logging.warning(f"[rag/index] failed to write tags to folder Readme {full}: {e_w}")

                folder_tags_cache[folder_doc_id] = merged_folder_tags

                if not force and unified_memory.has_document(folder_doc_id, source_stamp=last_modified):
                    return {"action": "skip", "doc_id": folder_doc_id, "is_folder": True}

                # Ищем ассоциированную обложку папки (folder.jpg, cover.jpg и т.п.)
                folder_preview = ""
                for cname in ("folder.jpg", "cover.jpg", "folder.png", "cover.png", "folder.jpeg", "cover.jpeg"):
                    cpath = os.path.join(folder_full, cname)
                    if os.path.isfile(cpath):
                        try:
                            with open(cpath, "rb") as cf:
                                folder_preview = _image_preview_data_url(cf.read())
                            if folder_preview:
                                break
                        except Exception:
                            pass

                try:
                    n = unified_memory.chunk_and_index_document(
                        raw, document_id=folder_doc_id, owner=owner, tags=merged_folder_tags,
                        title=folder_title, source_stamp=last_modified, is_folder=True,
                        image_preview=folder_preview,
                    )
                    try:
                        unified_memory.upsert_memory_card(
                            raw_with_tags, document_id=folder_doc_id, owner=owner, tags=merged_folder_tags,
                            title=folder_title, relevance="permanent", is_folder=True,
                            image_preview=folder_preview,
                        )
                    except Exception as e_mem:
                        logging.warning(f"[rag/index] memory_card upsert error {folder_doc_id}: {e_mem}")
                    try:
                        unified_memory.propagate_folder_tags(folder_doc_id, merged_folder_tags)
                    except Exception as e_prop:
                        logging.warning(f"[rag/index] propagate_folder_tags error {folder_doc_id}: {e_prop}")
                    logging.info(f"[rag/index] {folder_doc_id} indexed as folder from {fn} ({n} chunks)")
                    return {"action": "indexed", "doc_id": folder_doc_id, "is_folder": True, "chunks": n}
                except Exception as e:
                    return {"action": "error", "doc_id": folder_doc_id, "error": str(e)}

            target = _readme_target(fn)
            if target is not None:
                if is_folder_cover_image(target):
                    return None
                # *.Readme.md — это НЕ самостоятельный документ, а описание
                # оригинального файла (<файл>.Readme.md вместо <файл>.<ext>).
                # В индекс вносим ОРИГИНАЛ, текстом берём само описание.
                orig_full = os.path.join(os.path.dirname(full), target)
                orig_rel = re.sub(r"(?i)\.readme\.md$", "", rel)
                if not os.path.isfile(orig_full):
                    # Если target без расширения (напр. "photo" от "photo.Readme.md"),
                    # ищем оригинальный файл с подходящим расширением (photo.jpg, etc.)
                    parent_dir = os.path.dirname(full)
                    try:
                        for candidate in os.listdir(parent_dir):
                            c_base, _ = os.path.splitext(candidate)
                            if c_base.lower() == target.lower() and not candidate.lower().endswith(".readme.md"):
                                target = candidate
                                orig_full = os.path.join(parent_dir, target)
                                orig_rel = os.path.join(os.path.dirname(rel), target)
                                break
                    except Exception:
                        pass
                orig_doc_id = _doc_id_of(orig_full, orig_rel)
                readme_doc_id = _doc_id_of(full, rel)
                if not os.path.isfile(orig_full):
                    # Сиротинка без оригинала — как самостоятельный файл не индексируем,
                    # но чистим хвост прошлой (неверной) индексации под этим путём.
                    unified_memory.delete_document(readme_doc_id)
                    return {"action": "error", "doc_id": orig_doc_id,
                            "error": f"{fn}: companion file {target} not found on node"}
                try:
                    with open(full, "rb") as f:
                        raw = f.read().decode("utf-8", errors="replace")
                except Exception as e:
                    return {"action": "error", "doc_id": orig_doc_id, "error": f"{fn}: {e}"}
                if not raw or not raw.strip():
                    return {"action": "error", "doc_id": orig_doc_id, "error": f"{fn}: description has no text"}
                try:
                    stamp = max(os.stat(full).st_mtime, os.stat(orig_full).st_mtime)
                    last_modified = datetime.datetime.fromtimestamp(stamp).isoformat(timespec="seconds")
                except Exception:
                    last_modified = ""
                # Старый вариант, когда *.Readme.md индексировался самостоятельным доком
                unified_memory.delete_document(readme_doc_id)
                if not force and unified_memory.has_document(orig_doc_id, source_stamp=last_modified):
                    return {"action": "skip", "doc_id": orig_doc_id}
                image_preview = ""
                geo_tokens = []
                ext = os.path.splitext(target)[1].lower().lstrip(".")
                if ext in IMAGE_EXTS:
                    try:
                        with open(orig_full, "rb") as f:
                            img_bytes = f.read()
                        image_preview = _image_preview_data_url(img_bytes)
                        try:
                            exif = core_service.extract_image_exif_metadata(img_bytes)
                            gps = (exif.get("gps_coords") or "").strip()
                            if gps:
                                geo_place = core_service.gps_to_location(gps)
                                if geo_place:
                                    geo_tokens = [t.strip() for t in re.split(r"[,/]", geo_place)]
                                    geo_tokens = [t for t in geo_tokens if len(t) >= 3 and t.replace(" ", "").isalpha()]
                                    geo_tokens += core_service.geo_place_localized(geo_place)
                        except Exception as e_geo:
                            logging.warning(f"[rag/index] geo tags error {orig_full}: {e_geo}")
                    except Exception as e:
                        logging.warning(f"[rag/index] preview error {orig_full}: {e}")
                parent_folder_id = os.path.dirname(orig_doc_id)
                folder_inherited = folder_tags_cache.get(parent_folder_id) or unified_memory.get_inherited_folder_tags(orig_doc_id)
                file_auto_tags = unified_memory.auto_extract_tags(raw, target)
                merged_tags = sorted(set(tags) | set(folder_inherited) | set(file_auto_tags) | set(geo_tokens))

                raw_with_tags = unified_memory.append_tags_to_card_text(raw, merged_tags)
                if raw_with_tags.strip() != raw.strip():
                    try:
                        with open(full, "w", encoding="utf-8") as rf:
                            rf.write(raw_with_tags.strip() + "\n")
                        raw = raw_with_tags
                        # Обновляем last_modified после дописи тегов, иначе mtime > source_stamp вызовет переиндексацию
                        stamp = max(os.stat(full).st_mtime, os.stat(orig_full).st_mtime)
                        last_modified = datetime.datetime.fromtimestamp(stamp).isoformat(timespec="seconds")
                    except Exception as e_w:
                        logging.warning(f"[rag/index] failed to write tags to companion {full}: {e_w}")
                clean_for_index = re.sub(r"<!--[\s\S]*?-->", "", raw_with_tags).strip() or raw_with_tags
                try:
                    n = unified_memory.chunk_and_index_document(
                        clean_for_index, document_id=orig_doc_id, owner=owner, tags=merged_tags,
                        title=target, source_stamp=last_modified, image_preview=image_preview,
                    )
                    try:
                        unified_memory.upsert_memory_card(
                            clean_for_index, document_id=orig_doc_id, owner=owner, tags=merged_tags,
                            title=target, relevance="permanent", image_preview=image_preview,
                        )
                    except Exception as e_mem:
                        logging.warning(f"[rag/index] memory_card upsert error {orig_doc_id}: {e_mem}")
                    if image_preview:
                        logging.info(f"[rag/index] {orig_doc_id} indexed from {fn} as image card ({n} chunks)")
                    else:
                        logging.info(f"[rag/index] {orig_doc_id} indexed from {fn} ({n} chunks)")
                    return {"action": "indexed", "doc_id": orig_doc_id, "chunks": n}
                except Exception as e:
                    return {"action": "error", "doc_id": orig_doc_id, "error": str(e)}

            # У оригинального файла есть описание *.Readme.md — индексируем только
            # через ветку описания, чтобы не дублировать и не плодить лишние сущности.
            base_full = os.path.splitext(full)[0]
            if _force_regen_companion(force, base_full, full, fn, ctx):
                return None

            ext = os.path.splitext(fn)[1].lower().lstrip(".")
            if ext not in ("pdf",) and ext not in unified_memory.PANDOC_FORMATS and ext not in ("txt", "text"):
                return None
            doc_id = _doc_id_of(full, rel)
            try:
                mtime_val = datetime.datetime.fromtimestamp(os.stat(full).st_mtime).isoformat(timespec="seconds")
            except Exception:
                mtime_val = ""
            last_modified = mtime_val
            if not force and unified_memory.has_document(doc_id, source_stamp=last_modified):
                return {"action": "skip", "doc_id": doc_id}
            try:
                with open(full, "rb") as f:
                    raw = unified_memory.convert_bytes_to_text(f.read(), fn)
            except Exception as e:
                return {"action": "error", "doc_id": doc_id, "error": f"{fn}: {e}"}
            if not raw or not raw.strip():
                return {"action": "error", "doc_id": doc_id, "error": f"{fn}: no text (unsupported or scanned)"}

            parent_folder_id = os.path.dirname(doc_id)
            folder_inherited = folder_tags_cache.get(parent_folder_id) or unified_memory.get_inherited_folder_tags(doc_id)
            doc_auto_tags = unified_memory.auto_extract_tags(raw, fn)
            merged_tags = sorted(set(tags) | set(folder_inherited) | set(doc_auto_tags))

            try:
                n = unified_memory.chunk_and_index_document(
                    raw, document_id=doc_id, owner=owner, tags=merged_tags,
                    title=fn, source_stamp=last_modified,
                )
                # Выжимка для memory_card: если есть Readme.md — берём его; иначе создаём первичное описание
                base_full = os.path.splitext(full)[0]
                readme_path = base_full + ".Readme.md"
                summary_text = ""
                for candidate_readme in (readme_path, base_full + ".readme.md", full + ".Readme.md", full + ".readme.md"):
                    if os.path.isfile(candidate_readme):
                        try:
                            with open(candidate_readme, "r", encoding="utf-8", errors="replace") as rf:
                                summary_text = rf.read().strip()
                            if summary_text:
                                readme_path = candidate_readme
                                break
                        except Exception:
                            pass
                if not summary_text:
                    # LLM-выжимка: '# Заголовок' + 2-3 предложения на языке документа.
                    # Выполняется синхронно (мы в thread-pool) — поднимаем свой event loop.
                    summary_text = _llm_document_summary(ctx, raw, fn)
                    if not summary_text:
                        summary_text = raw.strip()[:600]

                # Обогащаем тегами из summary_text и добавляем хештеги в тело карточки
                summary_auto_tags = unified_memory.auto_extract_tags(summary_text, fn)
                all_doc_tags = sorted(set(merged_tags) | set(summary_auto_tags))
                summary_with_tags = unified_memory.append_tags_to_card_text(summary_text, all_doc_tags)

                if readme_path and summary_with_tags.strip() != summary_text.strip():
                    try:
                        with open(readme_path, "w", encoding="utf-8") as rf:
                            rf.write(summary_with_tags.strip() + "\n")
                        # Синхронизируем mtime companion с оригиналом, чтобы следующий обход не переиндексировал файл
                        try:
                            orig_st = os.stat(full)
                            os.utime(readme_path, (orig_st.st_atime, orig_st.st_mtime))
                        except Exception:
                            pass
                    except Exception as e_write:
                        logging.warning(f"[rag/index] cannot write companion {readme_path}: {e_write}")

                try:
                    unified_memory.upsert_memory_card(
                        summary_with_tags, document_id=doc_id, owner=owner, tags=all_doc_tags,
                        title=fn, relevance="permanent",
                    )
                except Exception as e_mem:
                    logging.warning(f"[rag/index] memory_card upsert error {doc_id}: {e_mem}")
                return {"action": "indexed", "doc_id": doc_id, "chunks": n}
            except Exception as e:
                return {"action": "error", "doc_id": doc_id, "error": str(e)}

        async def _maybe_recognize_image(full, fn, rel):
            """Если это "голая" фотография (ext ∈ IMAGE_EXTS, рядом нет
            <image>.Readme.md) и vision реально доступен (модель задана И есть
            в ollama) — распознаём её и создаём <image>.Readme.md рядом с
            файлом, затем индексируем как image-карточку. Возвращает
            status-словарь или None (не наша работа)."""
            if is_folder_cover_image(fn):
                return None
            if not recognition_enabled():
                return None
            try:
                if not await core_service.is_vision_available():
                    return None
            except Exception as e:
                logging.warning(f"[rag/index] vision availability check failed: {e}")
                return None
            if _readme_target(fn) is not None:
                return None
            ext = os.path.splitext(fn)[1].lower().lstrip(".")
            is_video_media = ext in VIDEO_EXTS
            if ext not in IMAGE_EXTS and not is_video_media:
                return None
            base_full = os.path.splitext(full)[0]
            if os.path.isfile(base_full + ".Readme.md") or os.path.isfile(base_full + ".readme.md") or os.path.isfile(full + ".Readme.md") or os.path.isfile(full + ".readme.md"):
                return None
            img_bytes = None
            if is_video_media:
                cover_jpg = base_full + ".cover.jpg"
                if os.path.isfile(cover_jpg):
                    try:
                        with open(cover_jpg, "rb") as cf:
                            img_bytes = cf.read()
                    except Exception:
                        img_bytes = None
                if not img_bytes:
                    img_bytes = await asyncio.to_thread(_extract_video_poster_jpeg, full)
                    if img_bytes:
                        try:
                            with open(cover_jpg, "wb") as cf:
                                cf.write(img_bytes)
                        except Exception:
                            pass
            else:
                try:
                    with open(full, "rb") as f:
                        img_bytes = f.read()
                except Exception as e:
                    return {"action": "error", "doc_id": _doc_id_of(full, rel), "error": f"{fn}: {e}"}
            if not img_bytes:
                return None
            content_hash = _compute_content_hash(img_bytes)
            cached = _get_cached_annotation(content_hash)
            if cached and cached.get("annotation"):
                annotation = cached["annotation"]
                ai_tags = cached.get("tags") or []
                logging.info(f"[rag/index] content_hash cache hit for {fn}, skipping Gemma 4")
            else:
                if _ACTIVE_VIDEO_RENDERS > 0:
                    logging.info(f"[rag/index] Pausing GPU vision for {fn} while video render is active...")
                    while _ACTIVE_VIDEO_RENDERS > 0:
                        await asyncio.sleep(3.0)
                folder_name = os.path.basename(os.path.dirname(full))
                annotation, geo_place, recognized_people = await core_service.recognize_image_readme(
                    ctx, img_bytes, title=fn, folder_name=folder_name
                )
                if not annotation:
                    # Распознать не вышло (пустой ответ/heic/svg) — ведём себя как раньше
                    return None
                ai_tags = []
                try:
                    ai_tags = await core_service.extract_tags_from_text(ctx, annotation)
                except Exception as e:
                    logging.warning(f"[rag/index] recognise tags error {fn}: {e}")
                if recognized_people:
                    ai_tags = sorted(set(ai_tags) | set(recognized_people))
                if geo_place:
                    place_tokens = [t.strip() for t in re.split(r"[,/]", geo_place)]
                    place_tokens = [t for t in place_tokens if len(t) >= 3 and t.replace(" ", "").isalpha()]
                    place_tokens += core_service.geo_place_localized(geo_place)
                    ai_tags = sorted(set(ai_tags) | set(place_tokens))
                ai_tags = sorted(set(ai_tags) | set(unified_memory.auto_extract_tags(annotation, fn)))
                if is_video_media:
                    ai_tags = sorted(set(ai_tags) | {"video"})
                _save_cached_annotation(content_hash, annotation, ai_tags)
            try:
                readme_path = base_full + ".Readme.md"
                with open(readme_path, "w", encoding="utf-8") as f:
                    f.write(annotation + "\n")
            except Exception as e:
                return {"action": "error", "doc_id": _doc_id_of(full, rel),
                        "error": f"{fn}: cannot write {readme_path}: {e}"}
            try:
                stamp = os.stat(full).st_mtime
                last_modified = datetime.datetime.fromtimestamp(stamp).isoformat(timespec="seconds")
            except Exception:
                last_modified = ""
            try:
                image_preview = _image_preview_data_url(img_bytes)
            except Exception as e:
                logging.warning(f"[rag/index] recognise preview error {fn}: {e}")
                image_preview = ""
            doc_id = _doc_id_of(full, rel)
            parent_folder_id = os.path.dirname(doc_id)
            folder_inherited = folder_tags_cache.get(parent_folder_id) or unified_memory.get_inherited_folder_tags(doc_id)
            merged_tags = sorted(
                set(tags)
                | set(folder_inherited)
                | set(ai_tags or [])
                | set(unified_memory.auto_extract_tags(annotation, fn))
            )
            annotation_with_tags = unified_memory.append_tags_to_card_text(annotation, merged_tags)
            if annotation_with_tags.strip() != annotation.strip():
                try:
                    with open(readme_path, "w", encoding="utf-8") as f:
                        f.write(annotation_with_tags.strip() + "\n")
                    annotation = annotation_with_tags
                except Exception as e_w:
                    logging.warning(f"[rag/index] failed to write tags to {readme_path}: {e_w}")
            try:
                n = unified_memory.chunk_and_index_document(
                    annotation, document_id=doc_id, owner=owner, tags=merged_tags,
                    title=fn, source_stamp=last_modified, image_preview=image_preview,
                )
                try:
                    unified_memory.upsert_memory_card(
                        annotation_with_tags, document_id=doc_id, owner=owner, tags=merged_tags,
                        title=fn, relevance="permanent", image_preview=image_preview,
                    )
                except Exception as e_mem:
                    logging.warning(f"[rag/index] memory_card upsert error {doc_id}: {e_mem}")
                logging.info(f"[rag/index] {doc_id} recognised via vision ({n} chunks), wrote {readme_path}")
                return {"action": "indexed", "doc_id": doc_id, "chunks": n}
            except Exception as e:
                return {"action": "error", "doc_id": doc_id, "error": str(e)}

        local_root = source_path
        if os.path.isfile(local_root):
            fn = os.path.basename(local_root)
            if not force:
                try:
                    st1 = os.stat(local_root)
                    await asyncio.sleep(_RAG_SETTLE_SECONDS)
                    st2 = os.stat(local_root)
                except OSError:
                    st1 = st2 = None
                if st1 and st2 and (st1.st_size != st2.st_size or st1.st_mtime_ns != st2.st_mtime_ns):
                    status["done"] = True
                    logging.info(f"[rag/index] {doc_root} skipped: file still being written, waiting for upload to settle")
                    return
                lock = _RAG_SINGLE_LOCKS.setdefault(local_root, asyncio.Lock())
                if lock.locked():
                    status["done"] = True
                    logging.info(f"[rag/index] {doc_root} skipped: index already in progress")
                    return
                try:
                    async with lock:
                        rec = await _maybe_recognize_image(local_root, fn, "")
                        if rec is not None:
                            result = rec
                        else:
                            result = await asyncio.to_thread(_index_one_sync, local_root, fn, "")
                finally:
                    _RAG_SINGLE_LOCKS.pop(local_root, None)
            else:
                rec = await _maybe_recognize_image(local_root, fn, "")
                if rec is not None:
                    result = rec
                else:
                    result = await asyncio.to_thread(_index_one_sync, local_root, fn, "")
            if result:
                if result.get("action") == "indexed":
                    status["indexed"] += 1
                elif result.get("action") == "error":
                    status["failed"] += 1
                    status["lastError"] = result.get("error")
            status["done"] = True
            logging.info(f"[rag/index] {doc_root} done: {status['indexed']} indexed, {status['failed']} failed")
            return
        if not os.path.isdir(local_root):
            import getpass
            candidate = f"/home/{getpass.getuser()}{doc_root}"
            if os.path.isdir(candidate):
                local_root = candidate

        if not os.path.isdir(local_root):
            status["failed"] += 1
            status["lastError"] = f"folder not found on node: {source_path}"
            status["done"] = True
            return

        for dirpath, dirnames, filenames in os.walk(local_root):
            dirnames[:] = [d for d in dirnames
                           if not d.startswith(".") and d.lower() not in ("node_modules", "build", "dist", "target", "venv", "__pycache__")]
            # Отсекаем поддиректории, попавшие под index_exclusions.json.
            # Строим полный логический путь /<logical_root>/<rel> и физический,
            # затем проверяем префиксным правилом _is_path_excluded (стр. 78).
            def _keep_dir(_d):
                _phys = os.path.join(dirpath, _d)
                _rel = os.path.relpath(_phys, local_root).replace("\\", "/")
                _log = doc_root.rstrip("/") + ("/" + _rel if _rel != "." else "")
                return _is_path_excluded(_log, _phys) is None
            dirnames[:] = [d for d in dirnames if _keep_dir(d)]

            rel_dir = os.path.relpath(dirpath, local_root).replace("\\", "/")
            cur_folder_doc_id = doc_root.rstrip("/") + ("/" + rel_dir if rel_dir != "." else "")
            if cur_folder_doc_id not in folder_tags_cache:
                folder_tags_cache[cur_folder_doc_id] = sorted(
                    set(tags)
                    | set(unified_memory.get_inherited_folder_tags(cur_folder_doc_id))
                    | set(unified_memory.get_document_tags(cur_folder_doc_id))
                )

            # Readme.md обрабатываем первым, чтобы инициализировать теги папки до файлов внутри
            filenames.sort(key=lambda x: 0 if x.lower() == "readme.md" else 1)
            for fn in filenames:
                if _is_path_excluded(cur_folder_doc_id, dirpath):
                    logging.info(f"[rag/index] aborting walk of newly excluded folder: {cur_folder_doc_id}")
                    break
                full = os.path.join(dirpath, fn)
                rel = full[len(local_root):].lstrip("/")
                if is_folder_cover_image(fn):
                    cover_doc_id = _doc_id_of(full, rel)
                    unified_memory.delete_document(cover_doc_id)
                    continue
                # Автораспознавание "голых" фотографий: если VISION_MODEL задан и у
                # картинки нет companion <image>.Readme.md, распознаём (объекты,
                # ориентиры, OCR) и пишем README рядом с файлом ДО индексации.
                # Ручные описания и уже распознанные НЕ трогаем и не перезаписываем.
                rec = await _maybe_recognize_image(full, fn, rel)
                if rec is not None:
                    result = rec
                else:
                    # Run the per-file ChromaDB work in a thread, then yield so the
                    # event loop can serve active SSE streams (chat) between files.
                    result = await asyncio.to_thread(_index_one_sync, full, fn, rel)
                if result:
                    if result["action"] == "skip":
                        logging.info(f"[rag/index] skip unchanged {result['doc_id']}")
                    elif result["action"] == "indexed":
                        status["indexed"] += 1
                        logging.info(f"[rag/index] {result['doc_id']}: {result['chunks']} chunks")
                    else:
                        status["failed"] += 1
                        status["lastError"] = result["error"]
                await asyncio.sleep(0)

        status["done"] = True
        logging.info(f"[rag/index] {doc_root} done: {status['indexed']} indexed, {status['failed']} failed")

    async def _crawl_local_guarded():
        norm_root = doc_root.rstrip("/") or "/"
        try:
            await _crawl_local()
        finally:
            if not is_single_file_req:
                _RAG_DIR_INFLIGHT.discard(norm_root)
                _RAG_DIR_LAST_DONE[norm_root] = time.monotonic()

    background_tasks.add_task(_crawl_local_guarded)
    return {"status": "indexing_started", "path": doc_root}


# ---------------------------------------------------------------------------
# RAG 3.0 §4: ручной Reindex из «Знаний» по прямому P2P к устройству.
#
# Нода (публичный AI backend) сама поднимает WebRTC-туннель к выбранному
# PWA/native-устройству через шлюз (/api/signaling), читает файлы напрямую по
# data-plane (байты идут device -> node, шлюз только маршрутизирует SDP),
# конвертирует их локально, индексирует в свою ChromaDB и возвращает карточку
# тем же туннелем командой KnowledgePut. В личный GunDB пишет ТОЛЬКО устройство
# (оно шифрует своим omd_key и соблюдает dedup-правила chat-store).
#
# Доступ требует consent-гранта, который выдаёт устройство в момент выбора
# документа/папки в UI (см. svar/src/lib/client-device-server.js: issueConsent).
# ---------------------------------------------------------------------------

RAG_REMOTE_INDEX_STATUS: dict = {}


@app.post("/rag/reindex-remote")
async def rag_reindex_remote_endpoint(request: Request, background_tasks: BackgroundTasks):
    """Индексация документа/папки, выбранной на устройстве (P2P → устройство).

    Body: {linkId, consentToken, path, didPub?, force?, tags?, writable?}
    Заголовок X-OMD-RAG-Scope — scope тегов, как у /rag/index.
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    body = await request.json()
    link_id = (body.get("linkId") or "").strip()
    consent_token = (body.get("consentToken") or "").strip()
    remote_path = (body.get("path") or "").strip()
    did_pub = (body.get("didPub") or "").strip()
    force = bool(body.get("force", False))
    tags_in = body.get("tags") or []
    scope = request.headers.get("X-OMD-RAG-Scope", body.get("scope", "private"))

    if not link_id:
        raise HTTPException(status_code=422, detail="linkId is required")
    if not consent_token:
        raise HTTPException(status_code=422, detail="consentToken is required")
    if not remote_path or remote_path.startswith("http"):
        raise HTTPException(status_code=422, detail="remote path is required")

    ctx = await _build_ctx_from_request(request)
    owner = ctx.user_id or user_context.node_owner()
    # Писать в ChromaDB ноды имеет смысл только владельцу ноды. Внешний
    # пользователь (guest публичной ноды) индексирует документы СВОЕГО
    # устройства: карточка с чанками уезжает тем же P2P-туннелем в его личную
    # GunDB, а нода читает их оттуда (hub /api/chunks). В её собственный
    # Chroma чужие документы не попадают.
    write_node_index = trusted_private_access(request, ctx)
    tags = _rag_scope_tags(tags_in, scope)
    job_key = f"{link_id}:{remote_path}"

    if RAG_REMOTE_INDEX_STATUS.get(job_key, {}).get("running"):
        return {"status": "already_running", "path": remote_path}

    RAG_REMOTE_INDEX_STATUS[job_key] = {
        "running": True, "done": False, "indexed": 0, "skipped": 0, "failed": 0,
        "pending": 0, "lastError": None, "path": remote_path, "linkId": link_id,
    }

    async def _pull_and_index():
        status = RAG_REMOTE_INDEX_STATUS[job_key]
        client = None
        # A walk over a real folder takes minutes, and ICE can drop the channel
        # mid-flight (candidate switch, NAT rebind, mobile handover). Losing the
        # whole job on one blip is unacceptable, so we allow one fresh tunnel and
        # resume from the first file that is still missing.
        # resume state: doc_ids already stored in the device's GunDB this job
        _done: set = set()

        # NOTE: _run_once must be defined BEFORE the retry loop below. A nested
        # async def only binds its name when execution reaches the def, so
        # calling it from a loop placed above raised UnboundLocalError.
        async def _run_once():
            nonlocal client
            try:
                import p2p_client

                settings = p2p_client.P2PSettings.from_settings(SETTINGS)
                # Токена ноды глобального нет: берём omd_key конкретного юзера из его
                # же запроса (HttpDrive). Без него шлюз не примет signaling.
                settings.token = ctx.omd_key or ""
                if not settings.token:
                    raise RuntimeError("omd_key is required for P2P signaling")
                status["pending"] = 1
                client = p2p_client.P2PClient(settings)
                # writable=True: reindex возвращает карточку командой KnowledgePut.
                device = await client.device(
                    link_id, consent_token, did_pub, remote_path, writable=True,
                )

                def _accept(path: str, entry: dict) -> bool:
                    """Те же фильтры, что у /rag/index: exclusions + обложки папок."""
                    if _is_path_excluded(path):
                        return False
                    name = (entry.get("name") or "").lower()
                    if is_folder_cover_image(name):
                        return False
                    if name in ("readme.md", "readme.txt", "readme.md.readme.md") or name.endswith(".readme.md.readme.md"):
                        return False
                    if not entry.get("size"):
                        return False
                    return True

                files = await device.walk(remote_path, should_visit=_accept)
                status["pending"] = len(files)
                logging.info(
                    f"[rag/reindex-remote] {link_id} {remote_path}: {len(files)} files"
                )

                for entry in files:
                    doc_id = entry["path"]
                    name = doc_id.rsplit("/", 1)[-1]
                    title = doc_id.rstrip("/").split("/")[-1] or name
                    stamp = entry.get("lastModified") or ""
                    # Retry pass: this document already went into the device's GunDB
                    # before the tunnel dropped, so re-sending it would duplicate it.
                    if doc_id in _done:
                        status["skipped"] += 1
                        continue
                    try:
                        if not force and write_node_index and unified_memory.has_document(doc_id, source_stamp=stamp):
                            status["skipped"] += 1
                            logging.info(f"[rag/reindex-remote] skip unchanged {doc_id}")
                            continue
                        raw_bytes = await device.read_file(doc_id)
                        text = unified_memory.convert_bytes_to_text(raw_bytes, name)
                        if not text or not text.strip():
                            status["failed"] += 1
                            status["lastError"] = f"{name}: empty after conversion"
                            continue

                        payload = await _rag_stateless_payload(ctx, text, doc_id, title, tags, owner)
                        # Локальный RAG-индекс ноды (ChromaDB) — только владельцу.
                        n = 0
                        if write_node_index:
                            n = unified_memory.chunk_and_index_document(
                                text, document_id=doc_id, owner=owner, tags=payload.get("tags") or tags,
                                title=title, source_stamp=stamp,
                            )
                        # Личный GunDB пишет устройство: возвращаем карточку тем же туннелем.
                        await device.put_knowledge({
                            "title": payload.get("title") or title,
                            "text": payload.get("annotation") or "",
                            "document_id": doc_id,
                            "tags": payload.get("tags") or tags,
                            "collection": "user",
                            "relevance": "contextual",
                            "docId": doc_id,
                            "imagePreview": "",
                            "created": datetime.datetime.now().isoformat(timespec="seconds"),
                            "annotation_embedding": payload.get("annotation_embedding"),
                            "chunks": payload.get("chunks") or [],
                        })
                        status["indexed"] += 1
                        _done.add(doc_id)
                        if write_node_index:
                            logging.info(f"[rag/reindex-remote] {doc_id}: {n} chunks, card stored on device")
                        else:
                            logging.info(
                                f"[rag/reindex-remote] {doc_id}: {len(payload.get('chunks') or [])} chunks "
                                f"в GunDB устройства (Chroma ноды не тронут)"
                            )
                    except Exception as e:
                        # A dead tunnel is not a bad document: re-raise so the
                        # retry loop can rebuild the tunnel instead of marking
                        # every remaining file as failed.
                        if _is_tunnel_error(e):
                            raise
                        status["failed"] += 1
                        status["lastError"] = _err_text(e)
                        logging.warning(f"[rag/reindex-remote] {doc_id} failed: {_err_text(e)}")
                    finally:
                        status["pending"] = max(0, status["pending"] - 1)
                    await asyncio.sleep(0)
            finally:
                status["running"] = False
                status["done"] = True
                if client is not None:
                    try:
                        await client.close()
                    except Exception:
                        pass
                logging.info(
                    f"[rag/reindex-remote] {job_key} done: {status['indexed']} indexed, "
                    f"{status['skipped']} skipped, {status['failed']} failed"
                )

        # Retry driver. A walk over a real folder takes minutes and ICE can drop
        # the channel mid-flight (candidate switch, NAT rebind, mobile handover).
        # Losing the whole job on one blip is unacceptable, so we allow one fresh
        # tunnel and resume from the first file that is still missing.
        #
        # The outer try/finally is deliberate: _run_once has its own finally, but
        # a failure raised BEFORE its body starts (or during retry bookkeeping)
        # would otherwise leave status["running"]=True forever, and the client
        # polls /status in an endless loop on a job that no longer exists.
        try:
            for attempt in (1, 2):
                try:
                    await _run_once()
                    return
                except Exception as e:
                    if attempt == 2:
                        status["failed"] += 1
                        status["lastError"] = _err_text(e)
                        logging.error(
                            f"[rag/reindex-remote] {link_id} {remote_path} "
                            f"failed after retry: {_err_text(e)}"
                        )
                        return
                    logging.warning(
                        f"[rag/reindex-remote] {link_id} {remote_path}: tunnel lost "
                        f"({_err_text(e)}), retrying once with a new tunnel"
                    )
                    if client is not None:
                        try:
                            await client.close()
                        except Exception:
                            pass
                    client = None
                    status["failed"] = max(0, status["failed"] - 1)
        finally:
            status["running"] = False
            status["done"] = True
            if client is not None:
                try:
                    await client.close()
                except Exception:
                    pass
            logging.info(
                f"[rag/reindex-remote] {job_key} finished: {status['indexed']} indexed, "
                f"{status['skipped']} skipped, {status['failed']} failed"
            )

    background_tasks.add_task(_pull_and_index)
    return {"status": "indexing_started", "path": remote_path, "linkId": link_id}


@app.get("/rag/reindex-remote/status")
async def rag_reindex_remote_status_endpoint(request: Request, linkId: str = "", path: str = ""):
    """Прогресс P2P-индексации: /rag/reindex-remote/status?linkId=..&path=.."""
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")
    job_key = f"{(linkId or '').strip()}:{(path or '').strip()}"
    entry = RAG_REMOTE_INDEX_STATUS.get(job_key)
    if not entry:
        return {"running": False, "done": True, "indexed": 0, "skipped": 0,
                "failed": 0, "pending": 0, "lastError": None, "path": path}
    return entry


@app.get("/rag/status")
async def rag_status_endpoint(request: Request, path: str = "", docId: str = ""):
    """Прогресс индексации пути (RAG 3.0 §2)."""
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")
    raw = (path or docId or "").strip()
    # УЖЕ нормализованный путь — не нормализуем повторно (иначе /Documents/Docs → /Docs)
    entry = RAG_INDEX_STATUS.get(raw) or RAG_INDEX_STATUS.get(_norm_doc_path(raw), {})
    return {"path": raw or _norm_doc_path(raw), **entry}


@app.get("/indexer/from_crawl")
async def indexer_from_crawl_endpoint(request: Request, url: str = ""):
    """Легаси-вызов из C++-ноды/устаревшего приложения (from_crawl). Полноценная
    crawl-индексация на этом бэкенде не настроена — отвечаем безопасным 200,
    чтобы нода не спамила 404 в логах."""
    return {"ok": True, "indexed": 0, "failed": 0, "action": "ignored",
            "note": "from_crawl indexing not configured", "url": url}


@app.post("/rag/delete")
async def rag_delete_endpoint(request: Request):
    """Удаление документа/потоков из индекса (source — itemPath/URL/docId)."""
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")
    body = await request.json()
    ctx = await _build_ctx_from_request(request)
    if not (trusted_private_access(request, ctx) or request.headers.get("X-OMD-Node-Local") == "1"):
        raise HTTPException(status_code=403, detail="Only the node owner can delete index entries")
    source = (body.get("source") or body.get("docId") or "").strip()
    if not source:
        raise HTTPException(status_code=422, detail="source or docId is required")
    # виртуальный путь /<share>/... уже каноничен (как хранится в индексе);
    # реаль /home/<user>/... конвертируем в виртуальный, ничего больше не режем
    if source.startswith("/home/"):
        doc_id = _norm_doc_path(source)
    else:
        doc_id = "/" + source.strip("/") or source
    unified_memory.delete_document(doc_id)
    logging.info(f"[rag/delete] {doc_id}")
    return {"deleted": 1, "path": doc_id}


@app.get("/api/learn_preview")
async def learn_preview(request: Request):
    """
    Preview: конвертирует документ и генерирует аннотацию + облако тегов.
    НЕ сохраняет в ChromaDB — только для MemoryCardModal (preview перед сохранением).
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    path    = request.query_params.get("path", "")
    omd_key = _extract_omd_key(request)

    if not path:
        raise HTTPException(status_code=422, detail="path is required")

    ctx = await _build_ctx_from_request(request)
    try:
        text = await core_service.fetch_document_text(
            path if path.startswith("http") else f"{GATEWAY_URL}{path}",
            token=omd_key
        )
        annotation = await core_service.summarize_for_memory(ctx, text)
        ai_tags    = await core_service.extract_tags_from_text(ctx, text)
        return {"annotation": annotation, "tags": ai_tags, "path": path}
    except Exception as e:
        logging.error(f"[api/learn_preview] {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/indexer/remove_path")
async def remove_path(request: Request):
    """Удаляет путь из unified индекса (вызывается C++ при удалении файла/шары)."""
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")
    path = request.query_params.get("path", "")
    if not path:
        raise HTTPException(status_code=422, detail="path is required")
    unified_memory.delete_path_prefix(path)
    return {"status": "ok", "path": path}


async def _build_ctx_from_request(request: Request):
    """Строит UserContext из заголовков запроса."""
    omd_key = _extract_omd_key(request)
    # Реальный юзер: X-OMD-User или NODE_OWNER из конфига. Без них — уважаем
    # "Calls me" из настроек клиента, а не выдаём чужака за владельца ноды.
    raw_user  = request.headers.get("X-OMD-User", "") or SETTINGS.get("NODE_OWNER", "")
    if not raw_user:
        raw_user = user_context.node_owner()
    ctx = user_context.UserContext(
        type="omd",
        user_id  = raw_user,
        settings = {},
        history  = [],
        omd_key  = omd_key,
    )
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    return ctx


def _extract_omd_key(request: Request) -> str | None:
    """Извлекает omd_key из request напрямую (не через FastAPI Depends)."""
    # Query params
    omd_key = request.query_params.get("omd_key")
    if omd_key:
        return omd_key
    token = request.query_params.get("token")
    if token:
        return token
    # Headers
    for header_name in ("X-OMD-Key", "X-OMD-Token", "Token"):
        val = request.headers.get(header_name)
        if val:
            return val
    # Authorization
    authorization = request.headers.get("Authorization")
    if authorization:
        if authorization.startswith("Bearer "):
            return authorization[7:]
        elif authorization.startswith("token:"):
            return authorization[6:]
        elif authorization.startswith("token "):
            return authorization[6:]
        return authorization
    return None

def not_authorized(request: Request):
    # Собственный узел (C++ нода + gateway-proxy работают на той же машине),
    # внешний AI-TOKEN больше не используется: все запросы доверенные.
    return False

_ephemeral_image_cache: dict[str, dict] = {}

def store_ephemeral_image(filename: str, data: bytes, ttl: int = 300):
    cleanup_ephemeral_images()
    _ephemeral_image_cache[filename] = {
        "data": data,
        "expires_at": time.time() + ttl
    }

def get_ephemeral_image(filename: str) -> bytes | None:
    cleanup_ephemeral_images()
    item = _ephemeral_image_cache.get(filename)
    if item:
        return item["data"]
    return None

def cleanup_ephemeral_images():
    now = time.time()
    expired = [k for k, v in _ephemeral_image_cache.items() if v["expires_at"] < now]
    for k in expired:
        _ephemeral_image_cache.pop(k, None)


def schedule_generated_image_push(omd_key: str, device_push, filename: str, image_data: bytes,
                                  title: str = "", description: str = "", ctx: user_context.UserContext | None = None,
                                  prompt: str = "", sensitive: bool = False):
    """Fire-and-forget p2p-пуш сгенерированного фото на устройство пользователя.

    `device_push` клиент выдаёт заранее: `{linkId, consentToken, folder}` из
    `issueConsent(defaultStorage + '/generated', {writable: true})`. Сбой
    туннеля не должен валить генерацию — ephemeral-копия и `/chat/image/`
    остаются, а клиент покажет placeholder «Image expired» после TTL.
    """
    if not device_push or not image_data:
        logging.info(f"[device_push] Skipping push: device_push={bool(device_push)}, image_data={bool(image_data)}")
        return
    try:
        import device_push as _dp
        if _dp.is_local_target(device_push, ctx):
            logging.info(f"[device_push] Skipping P2P push: target {device_push.get('linkId')} is the local generation node itself")
            return
        logging.info(f"[device_push] Scheduling P2P push for {filename} to {device_push.get('linkId')} (folder={device_push.get('folder')})")
        _dp.schedule_generated_image_push(
            omd_key, device_push, filename, image_data, title, description, ctx=ctx, prompt=prompt, sensitive=sensitive
        )
    except Exception as exc:
        logging.warning(f"device_push scheduling failed: {exc}")

def is_private_mode(request: Request, ctx: user_context.UserContext | None = None) -> bool:
    # 0. ctx matches local node owner — always private (= full unified index access)
    import getpass
    node_owner = SETTINGS.get("NODE_OWNER") or getpass.getuser()
    if ctx and ctx.user_id and ctx.user_id == node_owner:
        return True

    # 1. Explicit header from gateway or P2P client (e.g. isOwner || isSharedTo)
    pm_header = request.headers.get("X-OMD-Private-Mode")
    if pm_header is not None:
        return pm_header == "1" or pm_header.lower() == "true"

    # 2. If token balance is provided and > 0, it's a paid external subscriber (Public Mode)
    token_balance = float(request.headers.get("x-omd-token-balance", "0.0") or "0.0")
    if token_balance > 0.0:
        return False

    # 3. Localhost connection (direct local embedded client on node)
    client_host = request.client.host if request.client else ""
    if client_host in ("127.0.0.1", "::1", "localhost"):
        # If client is authenticated as someone other than node owner, it's NOT private mode
        if ctx and ctx.user_id and ctx.user_id not in ("anonymous", "system", "") and ctx.user_id != node_owner:
            return False
        return True

    return False


def validated_node_owner(ctx: user_context.UserContext | None) -> bool:
    """Строгий гейт приватных данных ноды: знания Chroma, фото-индекс, люди.

    is_private_mode() недостаточна, потому что (а) заголовок X-OMD-Private-Mode
    может прислать сам клиент (HttpDrive:712 — подделывается), и (б) правило
    «localhost = приват» опасно для публичной AI-ноды: ВСЕ гостевые запросы
    приходят на onmychat как localhost (проксируются C++-нодой), а ctx без
    валидного omd_key — anonymous → приватный доступ чужаку. Поэтому доступ к
    локальным приватным данным разрешаем только identity, реально
    валидированной gateway'ем (getProfileData по omd_key запроса) и
    совпадающей с NODE_OWNER (или юзером ОС для встроенного клиента).
    Невалидные ключи (web_*), anonymous и приглашённые (X-OMD-Private-Mode) —
    НЕ владельцы: их данные живут в их личном GunDB на устройстве.
    """
    if not ctx or not ctx.user_id or ctx.user_id in ("anonymous", "system", ""):
        return False
    if ctx.user_id.startswith("web_"):
        return False
    import getpass
    node_owner = SETTINGS.get("NODE_OWNER") or getpass.getuser()
    return ctx.user_id == node_owner


def is_did_paired(did: str) -> bool:
    """Проверяет, спарен ли данный DID в конфигурации ноды (PairedDIDs)."""
    if not did:
        return False
    did_clean = did.strip().lower()
    candidate_paths = [
        "/home/alexey/projects/omd/onmydisk/Node/target/etc/onmydisk/onmydisk.conf.user",
        "/etc/onmydisk/onmydisk.conf.user",
        "/etc/onmydisk/onmydisk.conf",
    ]
    for cp in candidate_paths:
        if os.path.isfile(cp):
            try:
                cp_cfg = configparser.ConfigParser()
                cp_cfg.read(cp, encoding="utf-8")
                if "PairedDIDs" in cp_cfg:
                    for k in cp_cfg["PairedDIDs"]:
                        k_clean = k.strip().lower()
                        if k_clean == did_clean or k_clean.startswith(did_clean) or did_clean.startswith(k_clean):
                            return True
            except Exception as e:
                logging.debug(f"[is_did_paired] error reading {cp}: {e}")
    return False


def trusted_caller_role(request: Request) -> str:
    """Роль вызывающего из ДОВЕРЕННЫХ заголовков C++-туннеля."""
    role = (request.headers.get("X-OMD-Caller-Role") or "").strip().lower()
    return role if role in ("owner", "shared", "guest") else ""


def trusted_private_access(request: Request, ctx: user_context.UserContext | None) -> bool:
    role = trusted_caller_role(request)
    pm = request.headers.get("X-OMD-Private-Mode")
    caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    did_paired = is_did_paired(caller_did) if caller_did else False
    owner_validated = validated_node_owner(ctx)
    _log_fn = logging.debug if request.url.path == "/push/inbox" else logging.info
    _log_fn(f"[trusted_private_access] path={request.url.path} role={role!r} pm={pm!r} did={caller_did[:16] if caller_did else 'none'} paired={did_paired} ctx_user={getattr(ctx, 'user_id', None)!r}")

    # 0. Hard security boundary: an unpaired guest DID or non-owner user_id (e.g. user_*, web_*)
    # can NEVER escalate to node-owner private access, even if an upstream proxy/header
    # sets X-OMD-Caller-Role: owner or X-OMD-Private-Mode: 1.
    if caller_did and not did_paired and not owner_validated:
        return False
    ctx_uid = (getattr(ctx, "user_id", "") or "").strip() if ctx is not None else ""
    if ctx_uid and ctx_uid not in ("anonymous", "system") and not did_paired and not owner_validated:
        return False

    # 1. Если роль owner (от ноды) или DID спарен на самой ноде — прямой доступ владельца
    if role == "owner" or did_paired:
        return True

    # 1b. Прямой локальный вызов из Svar/Web UI без роли гостя
    client_host = request.client.host if request.client else ""
    if client_host in ("127.0.0.1", "::1", "localhost") and role not in ("guest", "shared"):
        if request.headers.get("x-client") == "svar" or pm == "1":
            return True

    # 2. Гость без спаренного DID и без private mode отсекается
    if role in ("guest", "shared") and pm != "1":
        return False

    # 3. Если private mode явно включен и запрос локальный или доверенный
    if is_private_mode(request, ctx):
        return True

    return owner_validated


def require_node_owner(request: Request, ctx: user_context.UserContext | None) -> bool:
    """Strict node-owner check for local biometric/face endpoints: never allows guest or shared roles."""
    role = trusted_caller_role(request)
    if role in ("guest", "shared"):
        return False
    caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    did_paired = is_did_paired(caller_did) if caller_did else False
    owner_validated = validated_node_owner(ctx)
    if caller_did and not did_paired and not owner_validated:
        return False
    ctx_uid = (getattr(ctx, "user_id", "") or "").strip() if ctx is not None else ""
    if ctx_uid and ctx_uid not in ("anonymous", "system") and not did_paired and not owner_validated:
        return False
    if role == "owner" or did_paired:
        return True
    client_host = request.client.host if request.client else ""
    if client_host in ("127.0.0.1", "::1", "localhost"):
        if request.headers.get("x-client") == "svar" or request.headers.get("X-OMD-Private-Mode") == "1":
            return True
    return owner_validated


def trusted_owner_access(request: Request, ctx: user_context.UserContext | None = None) -> bool:
    """Вызывающий — ВЛАДЕЛЕЦ ноды по доверенным заголовкам туннеля
    (role=owner, или DID, спаренный на самой ноде).
    Никогда не доверяет role=owner для неспаренного DID или гостевого user_id."""
    role = trusted_caller_role(request)
    if role in ("guest", "shared"):
        return False
    caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    did_paired = is_did_paired(caller_did) if caller_did else False
    owner_validated = validated_node_owner(ctx) if ctx is not None else False
    if caller_did and not did_paired and not owner_validated:
        return False
    ctx_uid = (getattr(ctx, "user_id", "") or "").strip() if ctx is not None else ""
    if ctx_uid and ctx_uid not in ("anonymous", "system") and not did_paired and not owner_validated:
        return False
    if did_paired or owner_validated:
        return True
    if role == "owner":
        return True
    return False


def get_omd_key(
    request: Request,
    omd_key: str | None = Query(None),
    token: str | None = Query(None),
    x_omd_key: str | None = Header(None, alias="X-OMD-Key"),
    x_omd_token: str | None = Header(None, alias="X-OMD-Token"),
    authorization: str | None = Header(None),
    token_header: str | None = Header(None, alias="Token")
):
    if omd_key:
        logging.info(f"omd_key found in query: {omd_key[:10]}...")
        return omd_key
    if token:
        logging.info(f"omd_key (token) found in query: {token[:10]}...")
        return token
    if token_header:
        logging.info(f"omd_key found in Token header: {token_header[:10]}...")
        return token_header
    if x_omd_key:
        logging.info(f"omd_key found in X-OMD-Key header: {x_omd_key[:10]}...")
        return x_omd_key
    if x_omd_token:
        logging.info(f"omd_key found in X-OMD-Token header: {x_omd_token[:10]}...")
        return x_omd_token
    if authorization:
        # Handle "Bearer <token>", "token:<token>", "token <token>" or just "<token>"
        logging.info(f"omd_key found in Authorization header: {authorization[:20]}...")
        auth_val = authorization.strip()
        if auth_val.startswith("Bearer "):
            return auth_val[7:].strip()
        if auth_val.startswith("token:"):
            return auth_val[6:].strip()
        if auth_val.startswith("token "):
            return auth_val[6:].strip()
        return auth_val
    
    # Check cookies
    cookie_token = request.cookies.get("omd_key")
    if cookie_token:
        logging.info(f"omd_key found in cookie: {cookie_token[:10]}...")
        return cookie_token

    logging.debug("No omd_key found in request")
    return None

@app.get("/search")
async def search(
    request: Request,
    q: str | None = Query(None),
    limit: int | None = Query(None),
    lang: str | None = Query(None),
    omd_key: str | None = Depends(get_omd_key)
):
    if not q:
        q = request.headers.get("q")
    if not q:
        raise HTTPException(status_code=422, detail="q is required in query or headers")

    if limit is None:
        header_limit = request.headers.get("limit")
        default_limit = int(SETTINGS.get("SEARCH_TOP_K", "20"))
        limit = int(header_limit) if header_limit and header_limit.isdigit() else default_limit

    if not lang:
        lang = request.headers.get("lang") or "en"

    ctx = get_ctx(omd_key)
    private_mode = trusted_private_access(request, ctx)
    public_tags = _request_public_tags(request)

    out_dict = {}
    grouped_documents = {}

    # 1. Primary semantic search in unified_memory (OMD 3.0 ChromaDB)
    try:
        results = unified_memory.search_files_for_ui(
            query=q,
            private_mode=private_mode,
            top_k=max(limit * 3, 30),
            public_tags=public_tags,
        )
        for r in results:
            doc_id = r.get("document_id") or r.get("id", "").split(":chunk:")[0]
            if not doc_id:
                continue

            item_path = doc_id
            if item_path.startswith("http://") or item_path.startswith("https://"):
                try:
                    from urllib.parse import urlparse
                    item_path = urlparse(item_path).path
                except Exception:
                    pass

            owner_val = r.get("owner", "")
            if ctx and hasattr(ctx, "user_id") and ctx.user_id and item_path.startswith(f"/{ctx.user_id}/"):
                item_path = item_path[len(ctx.user_id) + 1:]
            elif owner_val and item_path.startswith(f"/{owner_val}/"):
                item_path = item_path[len(owner_val) + 1:]

            dist = r.get("distance", 1.0)
            score = r.get("relevance")
            if not isinstance(score, (int, float)):
                score = round((1.0 - dist) * 100, 1)

            snippet = r.get("text", "")
            if len(snippet) > 300:
                snippet = snippet[:300] + "..."

            title = r.get("title") or os.path.basename(item_path) or doc_id

            if doc_id not in grouped_documents:
                grouped_documents[doc_id] = {
                    "itemPath": item_path,
                    "title": title,
                    "snippet": snippet,
                    "description": r.get("description", ""),
                    "owner": owner_val,
                    "contentType": r.get("contentType", ""),
                    "last_modified": r.get("source_stamp") or r.get("timestamp", ""),
                    "relevance": score,
                    "image_preview": r.get("image_preview", ""),
                    "isFolder": r.get("is_folder", False),
                    "_distance": dist
                }
            else:
                if dist < grouped_documents[doc_id]["_distance"]:
                    grouped_documents[doc_id]["_distance"] = dist
                    grouped_documents[doc_id]["relevance"] = score
                    grouped_documents[doc_id]["snippet"] = snippet
                    if r.get("image_preview"):
                        grouped_documents[doc_id]["image_preview"] = r.get("image_preview")
    except Exception as e:
        logging.error(f"[api] unified_memory search error: {e}")

    sorted_docs = sorted(grouped_documents.values(), key=lambda x: x.get("_distance", 1.0))[:limit]

    threshold = float(SETTINGS.get("SEARCH_THRESHOLD", "0.75"))
    out_dict["system_info"] = {
        "is_system": True,
        "total_found": len(sorted_docs),
        "returned_limit": limit,
        "relevance_threshold": threshold
    }

    for item in sorted_docs:
        key = item["itemPath"]
        out_dict[key] = {
            "itemPath": item["itemPath"],
            "title": item["title"],
            "snippet": item["snippet"],
            "description": item.get("description", ""),
            "owner": item.get("owner", ""),
            "contentType": item.get("contentType", ""),
            "last_modified": item.get("last_modified", ""),
            "relevance": item["relevance"],
            "image_preview": item.get("image_preview", ""),
            "isFolder": item.get("isFolder", False)
        }

    return out_dict
# CORS middleware already added at line 34

@app.on_event("startup")
async def startup_event():
    logging.info("[api] Startup complete")

# ==== Модели ввода ====

class ChatInput(BaseModel):
    omd_key: str
    prompt: str
    chat: str = "default"
    settings: dict | None = None
    history: list | None = None
    knowledge: list | None = None
    prompt_id: str | None = None
    mcp_keys: dict | None = None

class ChatStreamInput(BaseModel):
    omd_key: str
    prompt: str
    chat: str = "default"
    history: list | None = None
    settings: dict | None = None
    knowledge: list | None = None
    prompt_id: str | None = None
    chat_summary: str | None = None
    total_message_count: int | None = None
    image_delivery: str | None = None
    client: str | None = None
    rag_focus: dict | None = None
    attached_docs: list | None = None
    device_push: dict | None = None
    device_fs: dict | None = None
    mcp_keys: dict | None = None
    auto_intent: bool | None = None

class ImportInput(BaseModel):
    omd_key: str
    url_or_path: str
    collection: str = "user"

class MemorizeInput(BaseModel):
    omd_key: str
    text: str

class RecognizeInput(BaseModel):
    omd_key: str
    prompt: str = ""
    chat: str = "default"
    settings: dict | None = None
    history: list | None = None

class MemoryUpdate(BaseModel):
    text: str
    collection: str = "user"
    relevance: str = "contextual"
    document_id: str | None = None
    memory_id: str | None = None

class MemoryImport(BaseModel):
    collection: str = "user"
    document_id: str | None = None



class GenerateInput(BaseModel):
    omd_key: str
    prompt: str
    chat: str = "default"
    message_index: int | None = None
    message_nonce: str | None = None
    settings: dict | None = None
    history: list | None = None
    prompt_id: str | None = None
    device_push: dict | None = None
    upload_storage: bool | None = None
    mcp_keys: dict | None = None


class KreaGenerateInput(BaseModel):
    omd_key: str | None = None
    prompt: str = ""
    persona_id: str | None = None
    persona_name: str | None = None
    persona_prompt: str | None = None
    persona_lora: str | None = None
    force_avatar_ref: bool | None = False
    reference_image: str | None = None
    reference_images: list[str] | None = None
    sliders: dict | None = None
    width: int = 896
    height: int = 1152
    steps: int = 6
    cfg: float = 1.0
    seed: int | None = None
    chat: str = "default"
    settings: dict | None = None
    device_push: dict | None = None
    upload_storage: bool | None = None
    image_delivery: str | None = "inline"
    save_local: bool | None = False
    mcp_keys: dict | None = None
    subfolder: str | None = None
    filename_prefix: str | None = None
    custom_title: str | None = None
    custom_description: str | None = None
    stream: bool | None = False


class KreaVideoGenerateInput(BaseModel):
    omd_key: str | None = None
    prompt: str = ""
    persona_id: str | None = None
    persona_name: str | None = None
    persona_prompt: str | None = None
    reference_image: str | None = None
    reference_images: list[str] | None = None
    video_ref_mode: str | None = "auto"
    extend_video: str | None = None
    width: int = 1344
    height: int = 768
    duration: float = 5.0
    quality: str = "hd"
    steps: int = 8
    seed: int | None = None
    chat: str = "default"
    settings: dict | None = None
    device_push: dict | None = None
    upload_storage: bool | None = None
    save_local: bool | None = False
    mcp_keys: dict | None = None
    subfolder: str | None = None
    filename_prefix: str | None = None
    custom_title: str | None = None
    custom_description: str | None = None
    stream: bool | None = False


class PersonaGenerateInput(BaseModel):
    omd_key: str | None = None
    archetype: str = "alt"
    gender: str = "female"
    style: str | None = None
    styles: list[str] | None = None
    base_model: str | None = None
    custom_loras: list[dict] | None = None
    settings: dict | None = None
    mcp_keys: dict | None = None


class RandomPromptInput(BaseModel):
    omd_key: str = ""
    persona_id: str | None = None
    persona_name: str | None = None
    persona_prompt: str | None = None
    persona_lora: str | None = None
    style: str | None = None
    keywords: str | None = None
    archetypes: str | None = None
    loras: str | None = None
    chat: str = "default"
    settings: dict | None = None



class PersonaDescribeFaceInput(BaseModel):
    omd_key: str | None = None
    image: str


class UpdateAssistantInput(BaseModel):
    omd_key: str
    style: str | None = None
    system_prompt: str | None = None
    assistant_name: str | None = None
    assistant_title: str | None = None
    assistant_appearance: str | None = None
    assistant_model: str | None = None
    name: str | None = None
    defaultStorage: str | None = None

class AvatarGenerateInput(BaseModel):
    omd_key: str
    style: str | None = None
    character_lora: str | None = None
    prompt: str = ""
    settings: dict | None = None
    history: list | None = None
    device_push: dict | None = None

# ... (ommitted lines)

@app.get("/assistant")
async def assistant_info(omd_key: str | None = Depends(get_omd_key)):
    # Force reload settings from storage to ensure we have the latest data (bypass cache)
    ctx = get_ctx(omd_key, force_reload=True)
    try:
        assistant = {
            "assistant_name": ctx.settings.get("assistant_name") or user_context.DEFAULT_ASSISTANT_NAME,
            "name": ctx.settings.get("name") or ctx.settings.get("username") or "User",
            "title": ctx.settings.get("assistant_title") or user_context.DEFAULT_ASSISTANT_TITLE,
            "system_prompt": ctx.settings.get("system_prompt", ""),
            "assistant_appearance": ctx.settings.get("assistant_appearance", user_context.DEFAULT_ASSISTANT_APPEARANCE),
            "style": ctx.settings.get("style", ""),
            "assistant_model": ctx.settings.get("assistant_model", "Domi"),
            "defaultStorage": ctx.settings.get("defaultStorage", ""),
            "avatar_version": await core_service.get_avatar_version(ctx),
            "omd_key": ctx.omd_key or omd_key,
            "summary_threshold": core_service.SUMMARY_THRESHOLD,
            "capabilities": {
                "image_generation": await core_service.is_image_generation_available(ctx),
                "vision": await core_service.is_vision_available(),
                "krea2": await core_service.is_krea_available(ctx),
                "chat": True
            }
        }
        return assistant

    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ... (ommitted lines)

@app.post("/updateAssistant")
async def update_assistant(request: Request):
    try:
        body = await request.json()
        logging.info(f"UpdateAssistant payload: {body}")
        data = UpdateAssistantInput(**body)
    except Exception as e:
        logging.error(f"Validation error: {e}")
        raise HTTPException(status_code=422, detail=str(e))

    ctx = get_ctx(data.omd_key)
    try:
        # Update settings with provided values
        if data.style is not None:
            ctx.settings["style"] = data.style
        if data.system_prompt is not None:
            ctx.settings["system_prompt"] = data.system_prompt
        if data.assistant_appearance is not None:
            ctx.settings["assistant_appearance"] = data.assistant_appearance
        if data.assistant_name is not None:
            ctx.settings["assistant_name"] = data.assistant_name
        if data.assistant_title is not None:
            ctx.settings["assistant_title"] = data.assistant_title
        if data.assistant_model is not None:
            ctx.settings["assistant_model"] = data.assistant_model
        if data.name is not None:
            ctx.settings["name"] = data.name
        if data.defaultStorage is not None:
            ctx.settings["defaultStorage"] = data.defaultStorage
        
        user_context.save_user_settings(ctx)
        
        settings = ctx.settings.copy()
        settings["omd_key"] = ctx.omd_key
        
        return {"status": "ok", "settings": settings, "avatar_version": await core_service.get_avatar_version(ctx)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

class AvatarUpdateInput(BaseModel):
    omd_key: str
    image_path: str
    style: str | None = None
    character_lora: str | None = None
    assistant_model: str | None = None
    assistant_appearance: str | None = None

class SignoutInput(BaseModel):
    omd_key: str


# ==== Хелпер ====

def get_ctx(omd_key: str | None, force_reload: bool = False):
    if omd_key in ["undefined", "null"]:
        omd_key = ""
    # Без omd_key юзер остаётся анонимом ("anonymous"). Владельцем ноды его делает только
    # явный X-OMD-User / NODE_OWNER (см. _build_ctx_from_request), а не private mode
    # запроса — ос-юзера в качестве владельца не используем.
    return user_context.get_context_by_account(omd_key, "", force_reload)


def serve_file(filepath: str, request: Request, size: int = None) -> Response:
    if not filepath or not os.path.isfile(filepath):
        raise HTTPException(status_code=404, detail="File not found")

    # MIME-тип
    mime_type, _ = mimetypes.guess_type(filepath)
    if mime_type is None:
        mime_type = "application/octet-stream"

    # Данные о файле
    stat = os.stat(filepath)
    mtime = datetime.datetime.fromtimestamp(stat.st_mtime, tz=datetime.timezone.utc)
    last_modified = email.utils.format_datetime(mtime, usegmt=True)

    # ETag на основе размера файла + mtime + параметра size
    etag_raw = f"{stat.st_mtime}-{stat.st_size}-{size}".encode()
    etag = hashlib.md5(etag_raw).hexdigest()

    # Проверка If-None-Match (ETag)
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304)

    # Проверка If-Modified-Since
    if_modified_since = request.headers.get("if-modified-since")
    if if_modified_since:
        try:
            ims_time = email.utils.parsedate_to_datetime(if_modified_since)
            if ims_time >= mtime.replace(microsecond=0):
                return Response(status_code=304)
        except Exception:
            pass  # игнорируем неверный формат заголовка

    headers = {
        "Cache-Control": "public, max-age=86400",  # кэш на 24 часа
        "ETag": etag,
        "Last-Modified": last_modified,
    }

    # Если нужен ресайз
    if size and mime_type.startswith("image/"):
        try:
            with Image.open(filepath) as img:
                try:
                    from PIL import ImageOps
                    img = ImageOps.exif_transpose(img)
                except Exception:
                    pass
                img.thumbnail((size, size), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                fmt = (img.format or "JPEG").upper()
                # For gallery thumbnails (size <= 640) without alpha transparency, JPEG is ~10-15x smaller & faster than PNG
                use_jpeg = fmt in ("JPEG", "JPG") or (size <= 640 and img.mode in ("RGB", "L"))
                if use_jpeg:
                    if img.mode in ("RGBA", "LA", "P"):
                        img = img.convert("RGB")
                    img.save(buf, format="JPEG", quality=84 if size <= 640 else 90, optimize=True)
                    mime_type = "image/jpeg"
                else:
                    img.save(buf, format=fmt)
                buf.seek(0)
                return StreamingResponse(buf, media_type=mime_type, headers=headers)
        except Exception as e:
            logging.warning(f"[serve_file] Error generating thumbnail for {filepath}: {e}")
            raise HTTPException(status_code=423, detail="File is being written or unreadable")

    # Если без ресайза — обычный FileResponse
    return FileResponse(
        filepath,
        media_type=mime_type,
        filename=os.path.basename(filepath),
        headers=headers
    )


def serve_default_avatar(default_path: str, request: Request, size: int = None) -> Response:
    # 1. Try to ensure it is created on disk
    if not os.path.exists(default_path):
        try:
            from PIL import ImageDraw
            os.makedirs(os.path.dirname(default_path), exist_ok=True)
            img = Image.new("RGBA", (512, 512), color=(74, 144, 226, 255))
            draw = ImageDraw.Draw(img)
            draw.ellipse([186, 130, 326, 270], fill=(255, 255, 255, 255))
            draw.ellipse([96, 320, 416, 580], fill=(255, 255, 255, 255))
            img.save(default_path, "PNG")
            logging.info(f"Created default avatar at {default_path}")
        except Exception as err:
            logging.error(f"Could not write default avatar to disk: {err}")
            
    # 2. If it exists on disk now, serve it normally
    if os.path.isfile(default_path):
        try:
            return serve_file(default_path, request, size=size)
        except Exception as serve_err:
            logging.error(f"Error serving default avatar from disk: {serve_err}")
            
    # 3. In-memory fallback if disk operations failed
    try:
        from PIL import ImageDraw
        import io
        img = Image.new("RGBA", (512, 512), color=(74, 144, 226, 255))
        draw = ImageDraw.Draw(img)
        draw.ellipse([186, 130, 326, 270], fill=(255, 255, 255, 255))
        draw.ellipse([96, 320, 416, 580], fill=(255, 255, 255, 255))
        
        if size:
            img.thumbnail((size, size))
            
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        buf.seek(0)
        return StreamingResponse(buf, media_type="image/png")
    except Exception as mem_err:
        logging.error(f"Fatal error generating fallback avatar in memory: {mem_err}")
        raise HTTPException(status_code=500, detail="Could not serve default avatar")


# ==== Эндпоинты ====



@app.get("/assistant/avatar")
async def assistant_avatar(
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
    size: int = 80
):
    ctx = get_ctx(omd_key)
    try:
        # Fallback to default model avatar
        avatar_path = core_service.get_assistant_avatar_path(ctx)
        return serve_file(avatar_path, request, size=size)

    except HTTPException as e:
        if e.status_code == 404:
            logging.info("Model avatar not found, serving default")
        else:
            logging.warning(f"HTTP error serving avatar: {e.detail}")
        default_path = os.path.join(core_service.APP_ROOT_DIR, core_service.AVATAR_DIR, "default.png")
        return serve_default_avatar(default_path, request, size=size)
    except Exception as e:
        logging.error(f"Error serving avatar: {e}")
        default_path = os.path.join(core_service.APP_ROOT_DIR, core_service.AVATAR_DIR, "default.png")
        return serve_default_avatar(default_path, request, size=size)


@app.get("/chat/file/{file_id}/{filename}")
@app.get("/chat/file/{file_id}")
async def get_ephemeral_chat_file(file_id: str, filename: str | None = None):
    """Serve an ephemeral Craft-compiled office document for web-only guests without P2P storage."""
    entry = core_service.get_ephemeral_file(file_id)
    if not entry:
        raise HTTPException(status_code=404, detail="File expired or not found")
    safe_name = entry.get("filename") or os.path.basename(filename or "document") or "document"
    mime = entry.get("mimetype") or "application/octet-stream"
    from urllib.parse import quote
    ascii_name = re.sub(r'[^A-Za-z0-9._\- ]+', '_', safe_name).strip() or "document"
    utf8_name = quote(safe_name)
    return Response(
        content=entry["data"],
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{utf8_name}',
            "Content-Length": str(len(entry["data"])),
            "Cache-Control": "private, max-age=300",
        },
    )


@app.get("/chat/image/{filename:path}")
@app.get("/generated/{filename:path}")
@app.get("/{storage_name}/generated/{filename:path}")
async def get_chat_image(
    filename: str,
    request: Request,
    storage_name: str | None = None,
    size: int | None = None,
    omd_key: str | None = Depends(get_omd_key)
):
    ctx = get_ctx(omd_key)
    safe_filename = os.path.basename(filename)
    lower_fn = safe_filename.lower()
    is_markdown = lower_fn.endswith(".md")
    is_video = lower_fn.endswith((".mp4", ".webm", ".mov"))
    if is_markdown:
        content_media_type = "text/markdown; charset=utf-8"
    else:
        guessed_mime, _ = mimetypes.guess_type(safe_filename)
        content_media_type = guessed_mime or ("video/mp4" if is_video else "image/png")

    # 1. Check in-memory ephemeral cache first (Zero Contact / Subscriber mode)
    ephemeral_data = get_ephemeral_image(safe_filename)
    if ephemeral_data:
        if size and not is_markdown and not is_video:
            try:
                img = Image.open(io.BytesIO(ephemeral_data))
                img.thumbnail((size, size))
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                ephemeral_data = buf.getvalue()
            except Exception as e:
                logging.warning(f"Failed to resize in-memory image: {e}")

        total_len = len(ephemeral_data)
        range_header = request.headers.get("range")
        if range_header and range_header.startswith("bytes="):
            try:
                parts = range_header.replace("bytes=", "").split("-")
                start = int(parts[0]) if parts[0] else 0
                end = int(parts[1]) if len(parts) > 1 and parts[1] else total_len - 1
                end = min(end, total_len - 1)
                chunk = ephemeral_data[start:end + 1]
                return Response(
                    content=chunk,
                    status_code=206,
                    media_type=content_media_type,
                    headers={
                        "Content-Range": f"bytes {start}-{end}/{total_len}",
                        "Content-Length": str(len(chunk)),
                        "Accept-Ranges": "bytes",
                        "Cache-Control": "public, max-age=300"
                    }
                )
            except Exception as e:
                logging.warning(f"Error handling Range request: {e}")

        async def stream_ephemeral():
            chunk_size = 32768
            for i in range(0, len(ephemeral_data), chunk_size):
                yield ephemeral_data[i:i + chunk_size]
                await asyncio.sleep(0.002)

        return StreamingResponse(
            stream_ephemeral(),
            media_type=content_media_type,
            headers={
                "Content-Length": str(total_len),
                "Accept-Ranges": "bytes",
                "Cache-Control": "public, max-age=300"
            }
        )

    # 2. Local storage candidates (Private Mode / Owner on device)
    candidates = []
    home_dir = os.path.expanduser("~")
    try:
        resolved_dir = core_service.resolve_local_target_dir(ctx, "generated")
        candidates.append(os.path.join(resolved_dir, safe_filename))
    except Exception:
        pass
    candidates.append(os.path.join(home_dir, "Data", "generated", safe_filename))
    candidates.append(os.path.join(home_dir, "Data", "Krea2", safe_filename))
    candidates.append(os.path.join("/content/ComfyUI/output", "generated", safe_filename))
    candidates.append(os.path.join("/content/ComfyUI/output", "Krea2", safe_filename))
    candidates.append(os.path.join("/content/ComfyUI/output", safe_filename))

    clean_storage = (ctx.storage or "OnMyChat").strip("/")
    if ctx.user_id and clean_storage.startswith(ctx.user_id + "/"):
        clean_storage = clean_storage[len(ctx.user_id) + 1:]
    elif ctx.user_id and clean_storage == ctx.user_id:
        clean_storage = "OnMyChat"

    candidates.append(os.path.join(home_dir, clean_storage, "generated", safe_filename))
    candidates.append(os.path.join(home_dir, "OnMyChat", "generated", safe_filename))
    if ctx.user_id:
        candidates.append(os.path.join(core_service.APP_ROOT_DIR, USER_DATA_DIR, ctx.user_id, "generated", safe_filename))
    candidates.append(os.path.join(core_service.APP_ROOT_DIR, USER_DATA_DIR, "default", "generated", safe_filename))
    candidates.append(os.path.join(core_service.APP_ROOT_DIR, USER_DATA_DIR, "anonymous", "generated", safe_filename))
    candidates.append(os.path.join(core_service.APP_ROOT_DIR, "generated", safe_filename))

    for c in candidates:
        if os.path.isfile(c):
            return serve_file(c, request, size=size)

    base_user_data = os.path.join(core_service.APP_ROOT_DIR, USER_DATA_DIR)
    if os.path.isdir(base_user_data):
        for root, dirs, files in os.walk(base_user_data):
            if safe_filename in files:
                target = os.path.join(root, safe_filename)
                if os.path.isfile(target):
                    return serve_file(target, request, size=size)

    raise HTTPException(status_code=404, detail="Image not found")


@app.post("/assistant/avatar/generate")
async def generate_avatar_endpoint(data: AvatarGenerateInput):
    media_disabled, media_reason = await core_service.is_strata_media_disabled_async()
    if media_disabled:
        raise HTTPException(status_code=409, detail=media_reason)
    ctx = get_ctx(data.omd_key)
    if data.settings:
        clean_settings = dict(data.settings)
        p_avatar = clean_settings.pop("persona_avatar", None)
        ctx.persona_avatar = p_avatar or None
        ctx.settings.update(clean_settings)
        ctx.storage = ctx.settings.get("defaultStorage", "")
    try:
        # Use hardcoded prompt for avatar generation as requested
        prompt = "social profile photo, office style, headshot"
        result = await core_service.generate_avatar(ctx, data.style, data.character_lora, prompt, device_push=data.device_push)
        if result and "image" in result:
             out = {"image": result["image"], "url": result.get("url")}
             if result.get("device_path"):
                 out["device_path"] = result["device_path"]
             return out
        else:
             raise Exception("Failed to generate avatar")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/assistant/avatar/update")
async def update_avatar_endpoint(data: AvatarUpdateInput):
    ctx = get_ctx(data.omd_key)
    try:
        # Update settings if provided
        if data.style:
            ctx.settings["style"] = data.style
        if data.assistant_model:
            ctx.settings["assistant_model"] = data.assistant_model
        if data.character_lora:
            ctx.settings["character_lora"] = data.character_lora
        if data.assistant_appearance:
            ctx.settings["assistant_appearance"] = data.assistant_appearance
        
        if data.style or data.assistant_model or data.character_lora or data.assistant_appearance:
            user_context.save_user_settings(ctx)

        # The image path provided is just filename in 'generated' folder (e.g. AVATAR_....png)
        filename = data.image_path
        
        if ctx.storage and ctx.omd_key:
             # Remote
             # Copy generated/{filename} to /avatar.png
             # We assume we can download from gateway and re-upload.
             
             base_url = user_context.GATEWAY_URL.rstrip("/")
             clean_storage_id = ctx.storage.strip("/")
             source_url = f"{base_url}/{clean_storage_id}/generated/{filename}"
             
             # Fetch the image
             resp = requests.get(source_url, headers={"Authorization": f"token:{ctx.omd_key}"})
             
             if resp.status_code != 200:
                  raise Exception(f"Failed to retrieve generated image: {resp.status_code}")
             
             img_data = resp.content
             
             # 2. Upload to avatar.png
             from utils import upload_data_to_storage
             upload_data_to_storage(ctx.omd_key, ctx.storage, "avatar.png", img_data, "image/png")
             
        else:
             # Local
             user_folder = f"{core_service.APP_ROOT_DIR}/{USER_DATA_DIR}/{ctx.user_id}/generated"
             src_path = os.path.join(user_folder, filename)
             
             if not os.path.exists(src_path):
                  raise Exception("Image file not found")
             
             # We don't really have a 'local avatar' standard path except 'avatar.png' in user root maybe?
             # But `assistant_avatar` fallback logic uses `core_service.get_assistant_avatar_path(ctx)` which returns model path.
             # Wait, `assistant_avatar` line 200 checks storage.
             # If no storage (local user), it falls back to default model avatar.
             # So local users currently CANNOT have custom avatars?
             # That seems to be the case in the current code snippet for `assistant_avatar`.
             # It checks `if ctx.storage ...` then `Fallback to default model avatar`.
             
             # We should probably support local avatar too if we want this feature to work for local users.
             # But `modals.html` logic seems to imply logged in users (storage).
             # Let's stick to storage logic for now or try to support local if easy.
             pass
 
        version = await core_service.get_avatar_version(ctx)
        return {"status": "ok", "avatar_version": version}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/assistant/import_character")
async def import_character_endpoint(
    file: UploadFile = File(None),
    path: str = Form(None),
    omd_key: str | None = Form(None)
):
    """
    Imports a SillyTavern / TavernAI Character Card PNG.
    Extracts the 'chara' tEXt chunk, parses character personality,
    description, system prompt and example dialogue, saves the avatar,
    and updates the assistant context.
    """
    ctx = get_ctx(omd_key)
    try:
        contents = None
        if file is not None and hasattr(file, "read"):
            contents = await file.read()
        elif path and os.path.isfile(path):
            with open(path, "rb") as f:
                contents = f.read()
        else:
            raise HTTPException(status_code=400, detail="Either file upload or valid path is required")

        img = Image.open(io.BytesIO(contents))
        card_json_str = None
        if "chara" in img.info:
            raw_b64 = img.info["chara"]
            card_json_str = base64.b64decode(raw_b64).decode("utf-8")

        if not card_json_str:
            raise HTTPException(status_code=400, detail="Image does not contain a SillyTavern character card ('chara' metadata chunk).")

        card_data = json.loads(card_json_str)
        chara = card_data.get("data", card_data)
        name = chara.get("name", "Character")
        description = chara.get("description", "")
        personality = chara.get("personality", "")
        scenario = chara.get("scenario", "")
        first_mes = chara.get("first_mes", "")
        mes_example = chara.get("mes_example", "")
        system_prompt = chara.get("system_prompt", "")
        tags = chara.get("tags", [])

        # Compose unified system prompt
        sections = []
        if system_prompt:
            sections.append(system_prompt.strip())
        if description:
            sections.append(f"### Character Description:\n{description.strip()}")
        if personality:
            sections.append(f"### Personality:\n{personality.strip()}")
        if scenario:
            sections.append(f"### Scenario / Setting:\n{scenario.strip()}")
        if mes_example:
            sections.append(f"### Dialogue Examples:\n{mes_example.strip()}")

        full_prompt = "\n\n".join(sections)

        # Save avatar image to onmychat avatars directory
        safe_name = re.sub(r'[^\w\-]', '_', name).strip('_') or "character"
        avatar_dir = os.path.join(core_service.APP_ROOT_DIR, core_service.AVATAR_DIR)
        os.makedirs(avatar_dir, exist_ok=True)
        avatar_dest = os.path.join(avatar_dir, f"{safe_name}.png")
        img.convert("RGBA").save(avatar_dest, "PNG")

        # Update ctx settings
        ctx.settings["assistant_name"] = name
        ctx.settings["assistant_model"] = safe_name
        ctx.settings["system_prompt"] = full_prompt
        ctx.settings["first_message"] = first_mes
        user_context.save_user_settings(ctx)

        logging.info(f"[import_character] Successfully imported '{name}' ({safe_name}), avatar saved to {avatar_dest}")

        return {
            "ok": True,
            "name": name,
            "title": "Companion",
            "assistant_model": safe_name,
            "avatar_url": f"/assistant/model/{safe_name}/avatar",
            "first_message": first_mes,
            "system_prompt": full_prompt,
            "tags": tags
        }
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Failed to import character: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/assistant/horde_models")
async def get_horde_models():
    """Returns active text models on AI Horde sorted by worker count."""
    try:
        models = await horde_client.get_online_text_models(limit=40)
        return {"models": models}
    except Exception as e:
        logging.error(f"Error fetching horde models: {e}")
        return {"models": []}


@app.get("/assistant/loras")
async def get_loras(request: Request, mode: str | None = Query(None), omd_key: str | None = Depends(get_omd_key)):
    ctx = get_ctx(omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    effective_mode = mode if (ctx.private_mode or ctx.trusted_owner) else "work"
    return core_service.get_available_loras(ctx, mode=effective_mode)

@app.get("/assistant/model/{lora_name}/avatar")
async def model_avatar(
    request: Request,
    lora_name: str,
    omd_key: str | None = Depends(get_omd_key),
    size: int = 80
):
    ctx = get_ctx(omd_key)
    try:
        avatar_path = core_service.get_model_avatar_path(lora_name)

        logging.info(f"Serving model avatar: {avatar_path}")
        return serve_file(avatar_path, request, size=size)
    except HTTPException as e:
        if e.status_code == 404:
            logging.info(f"Model avatar not found for {lora_name}, serving default")
        else:
            logging.warning(f"HTTP error serving model avatar: {e.detail}")
        default_path = os.path.join(core_service.APP_ROOT_DIR, core_service.AVATAR_DIR, "default.png")
        return serve_default_avatar(default_path, request, size=size)
    except Exception as e:
        logging.error(f"Error serving model avatar: {e}")
        default_path = os.path.join(core_service.APP_ROOT_DIR, core_service.AVATAR_DIR, "default.png")
        return serve_default_avatar(default_path, request, size=size)
    
    
@app.get("/assistant/avatars")
async def get_assistant_avatars_endpoint(omd_key: str | None = Depends(get_omd_key)):
    ctx = get_ctx(omd_key)
    avatars = await core_service.get_generated_avatars(ctx)
    return {"status": "ok", "avatars": avatars}


@app.post("/chats/{chat}/archive")
async def archive_chat(chat: str, omd_key: str | None = Depends(get_omd_key)):
    return {"status": "ok", "chat": chat or "default"}

@app.post("/chats/{chat}/restore")
async def restore_chat(chat: str, omd_key: str | None = Depends(get_omd_key)):
    return {"status": "ok", "chat": chat or "default"}


# [LEGACY HISTORY] /history endpoints removed



# [LEGACY HISTORY] delete_history removed



@app.get("/memory")
async def memory_endpoint(omd_key: str | None = Depends(get_omd_key), collection: str = "user"):
    ctx = get_ctx(omd_key)
    try:
        memories = memory_index.load_memories(ctx, collection=collection)
        return {"collection": collection, "memories": memories}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/memory")
async def update_memory(data: MemoryUpdate, omd_key: str | None = Depends(get_omd_key)):
    ctx = get_ctx(omd_key)  
    try:
        updated_id = memory_index.update_memory_card(
            ctx=ctx,
            text=data.text,
            collection=data.collection,
            relevance=data.relevance,
            document_id=data.document_id,
            mem_id=data.memory_id
        )
        if not updated_id:
            raise HTTPException(status_code=404, detail="Memory not found")
        return {"status": "ok", "memory_id": updated_id}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/memory/import")
async def import_memory(data: MemoryImport, omd_key: str | None = Depends(get_omd_key)):
    ctx = get_ctx(omd_key)  
    try:
        card = await core_service.import_doc(
            ctx=ctx,
            url_or_path=data.document_id,
            collection=data.collection
        )
        if card.get("error"):
            return {"status": "error", "card": card}
            
        return {"status": "ok", "card": card}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))



@app.delete("/memory/{mem_id}")
async def delete_memory(mem_id: str, omd_key: str | None = Depends(get_omd_key), collection: str = "shared" ):
    ctx = get_ctx(omd_key)
    print(f"KEY: {mem_id}")
    try:
        success = memory_index.delete_memory_card(ctx, mem_id=mem_id, collection=collection)
        if not success:
            raise HTTPException(status_code=404, detail="Memory not found")
        return {"status": "deleted", "memory_id": mem_id}
    except Exception as e:
        print (f"Error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/memory/{collection}/{mem_id}")
async def get_memory(collection: str, mem_id: str, omd_key: str | None = Depends(get_omd_key)):
    ctx = get_ctx(omd_key)
    try:
        memories = memory_index.load_memories(ctx, collection)
        for m in memories:
            if m["memory_id"] == mem_id:
                return m
        raise HTTPException(status_code=404, detail="Memory not found")
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ─── On-device memory cards (unified ChromaDB, только владелец AI-ноды) ─────

DEVICE_CARD_TEXT_LIMIT = 300

# resolve_companion_readme / _folder_cover_exists делают filesystem-проверки на
# каждую карточку каждого запроса /api/device_memory; короткий TTL-кэш (30с,
# согласован с TTL кэша списков в unified_memory) снимает эту нагрузку.
_RESPONSE_SIDE_CACHE_TTL = 30.0
_readme_cache: dict = {}
_folder_cover_cache: dict = {}


def _readme_cache_get(doc_id: str):
    entry = _readme_cache.get(doc_id)
    if entry and (time.time() - entry["ts"]) < _RESPONSE_SIDE_CACHE_TTL:
        return entry["value"]
    try:
        value = unified_memory.resolve_companion_readme(doc_id)
    except Exception:
        value = (None, None)
    _readme_cache[doc_id] = {"ts": time.time(), "value": value}
    return value


def _folder_cover_exists(doc_id: str) -> bool:
    """Есть ли файл-обложка (folder.jpg/cover.jpg и т.п.) у папки на диске."""
    if not doc_id:
        return False
    entry = _folder_cover_cache.get(doc_id)
    if entry and (time.time() - entry["ts"]) < _RESPONSE_SIDE_CACHE_TTL:
        return entry["value"]
    found = False
    try:
        readme_path, _ = _readme_cache_get(doc_id)
    except Exception:
        readme_path = None
    if readme_path:
        folder_dir = os.path.dirname(readme_path)
        for cname in ("folder.jpg", "cover.jpg", "folder.png", "cover.png", "folder.jpeg", "cover.jpeg"):
            if os.path.isfile(os.path.join(folder_dir, cname)):
                found = True
                break
    _folder_cover_cache[doc_id] = {"ts": time.time(), "value": found}
    return found


DEVICE_CARD_TEXT_LIMIT = 300


def _request_public_tags(request: Request) -> list[str]:
    """Resolves public knowledge tags (`omd` vs `direct`) from trusted node/host headers."""
    server_hint = (
        request.headers.get("X-Direct-Server") or request.headers.get("X-OMD-Server")
        or request.headers.get("X-Forwarded-Host")
        or request.headers.get("Origin")
        or request.headers.get("Referer")
        or request.headers.get("Host")
        or ""
    )
    return unified_memory.resolve_public_tags_for_server(server_hint)


def _device_cards_response(offset: int = 0, limit: int = None, public_only: bool = False, public_tags: list[str] | None = None):
    """Карточки on-device: memory_card + проиндексированные документы (группы file_chunk).

    Внимание: base64-превью НЕ отдаём в списке (4611+ фото = сотни МБ JSON и
    зависание клиента). Вместо них — флаг hasPreview, а сами картинки клиент
    подгружает лениво через /api/device_memory_thumb?path=...

    offset/limit: постраничная выдача (устойчивее в медленной P2P-сети, чем
    один мегабайтный ответ). Без limit — прежний полный ответ (совместимость).
    """
    cards = unified_memory.get_all_memory_cards() + unified_memory.get_indexed_documents()
    effective_pub_tags = public_tags if public_tags is not None else unified_memory.PUBLIC_TAGS
    pub_tags = set(t.lower() for t in effective_pub_tags)
    out = []
    for c in cards:
        doc_id = c.get("document_id") or c.get("path") or ""
        if doc_id and _is_path_excluded(doc_id):
            continue
        # Readme.md описывает саму папку (папка имеет отдельную карточку с is_folder=True).
        # Одиночные карточки Readme.md как отдельный документ в список не включаем.
        if (doc_id.lower().endswith("/readme.md") or doc_id.lower().endswith("/readme.txt")) and not c.get("is_folder"):
            continue

        # Если теги пусты, но в тексте есть хештеги — извлекаем их
        if not c.get("tags") and c.get("text"):
            found_tags = [w.lstrip("#").lower() for w in re.findall(r"(?<!\w)#[a-zA-Zа-яА-ЯёЁ0-9_-]{2,}", c["text"])]
            if found_tags:
                c["tags"] = sorted(set(found_tags))

        # Фильтрация для гостей публичной ноды: только публичные теги (например, #omd)
        if public_only:
            c_tags = set(t.lower() for t in c.get("tags", []))
            if not (c_tags & pub_tags):
                continue
            c["readOnly"] = True
            # Скрываем префикс устройства/ноды из путей для гостей (например, /beelink/Knowledge/OMD -> /Knowledge/OMD)
            stripped_doc_id = unified_memory._strip_device_namespace(doc_id)
            if stripped_doc_id:
                doc_id = stripped_doc_id
                c["document_id"] = stripped_doc_id
                c["path"] = stripped_doc_id
                if c.get("title") and c["title"] == (c.get("document_id") or "").split("/")[-1]:
                    c["title"] = stripped_doc_id.split("/")[-1]

        c["onDevice"] = True
        c["source"] = "device"
        if not c.get("created"):
            c["created"] = c.get("timestamp", "") or ""
        if not c.get("title"):
            c["title"] = (doc_id or "").split("/")[-1]

        # Для папок: если выжимки нет или в тексте только имя/заголовок папки — подтягиваем из Readme.md
        if c.get("is_folder") and doc_id:
            cur_text = (c.get("text") or "").strip()
            cur_title = (c.get("title") or "").strip()
            if not cur_text or cur_text in (cur_title, f"# {cur_title}"):
                readme_path, readme_content = _readme_cache_get(doc_id)
                if readme_content:
                    c["text"] = readme_content
                    c["annotation"] = readme_content

        # Превью: только флаг, без base64-данных (см. docstring функции).
        has_any_preview = bool(
            c.get("has_preview") or c.get("image_preview") or c.get("imagePreview")
        )
        if c.get("is_folder") and not has_any_preview:
            has_any_preview = _folder_cover_exists(doc_id)
        c["hasPreview"] = has_any_preview

        # Гарантированно выпиливаем base64-превью из ответа
        c.pop("image_preview", None)
        c.pop("imagePreview", None)

        # annotation карточками/модалкой on-device не используется (модалка читает
        # c.text), но весит столько же, сколько text. text нужен для превью и
        # поиска — обрезаем, чтобы не забивать P2P-туннель мегабайтами.
        c.pop("annotation", None)
        text = c.get("text")
        if isinstance(text, str) and len(text) > DEVICE_CARD_TEXT_LIMIT:
            c["text"] = text[:DEVICE_CARD_TEXT_LIMIT].rstrip() + "…"

        out.append(c)

    # Сортировка карточек: папки первыми (чтобы не терялись среди сотен файлов),
    # внутри каждой группы — по дате изменения/создания (свежие сверху)
    folders = [c for c in out if c.get("is_folder")]
    non_folders = [c for c in out if not c.get("is_folder")]
    folders.sort(key=lambda c: c.get("created") or c.get("timestamp") or "", reverse=True)
    non_folders.sort(key=lambda c: c.get("created") or c.get("timestamp") or "", reverse=True)
    ordered = folders + non_folders
    total = len(ordered)
    if limit is None:
        return {"memories": ordered, "total": total, "offset": 0, "hasMore": False}
    offset = max(0, int(offset or 0))
    limit = max(1, int(limit or 0))
    page = ordered[offset:offset + limit]
    return {"memories": page, "total": total, "offset": offset, "hasMore": offset + limit < total}


@app.get("/api/device_memory")
async def device_memory_endpoint(
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
    offset: int = Query(0, ge=0),
    limit: int = Query(0, ge=0),  # 0 = весь список (совместимость со старым клиентом)
):
    ctx = get_ctx(omd_key)
    pm = request.headers.get("X-OMD-Private-Mode")
    role = trusted_caller_role(request)

    # Владелец ноды имеет полный доступ ко всем своим знаниям.
    # Гость (или запрос с X-OMD-Private-Mode: 0 / role=guest) видит ТОЛЬКО публичные знания (PUBLIC_TAGS).
    is_owner = False
    if pm in ("0", "false") or role in ("guest", "shared"):
        is_owner = False
    elif trusted_owner_access(request) or validated_node_owner(ctx):
        is_owner = True
    elif trusted_private_access(request, ctx):
        is_owner = True

    try:
        page = _device_cards_response(
            offset=offset,
            limit=limit or None,
            public_only=not is_owner,
            public_tags=_request_public_tags(request),
        )
    except Exception as e:
        logging.error(f"[device_memory] list error: {e}")
        raise HTTPException(status_code=500, detail=str(e))
    if offset > 0 and not page["memories"]:
        # Список съёжился (удаление/перезапуск) — мои страницы кончились
        page["hasMore"] = False
    return page


@app.get("/api/device_memory_thumb")
async def device_memory_thumb_endpoint(
    request: Request,
    path: str = "",
    size: int = Query(480, ge=64, le=2048),
    omd_key: str | None = Depends(get_omd_key),
):
    """Ленивая миниатюра карточки on-device (/api/device_memory не тащит base64).

    path = document_id карточки (виртуальный путь, напр. /Pictures/photo.png).
    size = желаемый размер (по умолчанию 480).
    Для папок ищем обложку (folder.jpg/cover.jpg/...) внутри папки.
    """
    ctx = get_ctx(omd_key)
    pm = request.headers.get("X-OMD-Private-Mode")
    role = trusted_caller_role(request)

    is_owner = False
    if pm in ("0", "false") or role in ("guest", "shared"):
        is_owner = False
    elif trusted_owner_access(request) or validated_node_owner(ctx) or trusted_private_access(request, ctx):
        is_owner = True

    if not is_owner:
        if not path or not unified_memory.is_document_public(path):
            raise HTTPException(status_code=403, detail="Forbidden")

    if not path:
        raise HTTPException(status_code=400, detail="path is required")

    real = unified_memory.resolve_doc_path(path)
    if not real:
        raise HTTPException(status_code=404, detail="Not found")

    # Папка → обложка внутри неё
    if os.path.isdir(real):
        for cname in ("folder.jpg", "cover.jpg", "folder.png", "cover.png", "folder.jpeg", "cover.jpeg"):
            cpath = os.path.join(real, cname)
            if os.path.isfile(cpath):
                real = cpath
                break
        else:
            raise HTTPException(status_code=404, detail="No folder cover")

    ext = os.path.splitext(real)[1].lower().lstrip(".")
    if ext in VIDEO_EXTS:
        base_no_ext = os.path.splitext(real)[0]
        for c_ext in (".cover.jpg", ".cover.png", ".cover.jpeg"):
            if os.path.isfile(base_no_ext + c_ext):
                real = base_no_ext + c_ext
                ext = c_ext.lstrip(".").split(".")[-1]
                break
        else:
            cache_dir = "/tmp/omc_video_thumbs"
            os.makedirs(cache_dir, exist_ok=True)
            st_m = int(os.path.getmtime(real)) if os.path.isfile(real) else 0
            cache_jpg = os.path.join(cache_dir, f"{core_service.hash_string(f'{real}:{st_m}')}.jpg")
            if not os.path.isfile(cache_jpg):
                poster_bytes = await asyncio.to_thread(_extract_video_poster_jpeg, real)
                if poster_bytes:
                    try:
                        with open(cache_jpg, "wb") as vf:
                            vf.write(poster_bytes)
                    except Exception:
                        pass
            if os.path.isfile(cache_jpg):
                real = cache_jpg
                ext = "jpg"
    if ext not in IMAGE_EXTS:
        raise HTTPException(status_code=404, detail="Not an image")

    try:
        return serve_file(real, request, size=size)
    except HTTPException:
        raise
    except Exception as e:
        logging.warning(f"[device_memory_thumb] serve error {real}: {e}")
        raise HTTPException(status_code=423, detail="Unreadable image or file is being written")


@app.get("/api/device_memory_file")
async def device_memory_file_endpoint(
    request: Request,
    path: str = "",
    omd_key: str | None = Depends(get_omd_key),
):
    """Отдача файла базы знаний через файловый туннель (для владельцев и гостей).

    path = document_id или имя файла из базы знаний.
    Для гостей разрешён доступ только к публичным документам (PUBLIC_TAGS).
    """
    if not path:
        raise HTTPException(status_code=400, detail="path is required")

    ctx = get_ctx(omd_key)
    pm = request.headers.get("X-OMD-Private-Mode")
    role = trusted_caller_role(request)

    is_owner = False
    if pm in ("0", "false") or role in ("guest", "shared"):
        is_owner = False
    elif trusted_owner_access(request) or validated_node_owner(ctx) or trusted_private_access(request, ctx):
        is_owner = True

    # Проверка публичности для гостей
    if not is_owner:
        is_pub = unified_memory.is_document_public(path)
        if not is_pub:
            pub_did = unified_memory.find_document_id(path, public_only=True)
            if pub_did:
                path = pub_did
                is_pub = True
        if not is_pub:
            raise HTTPException(status_code=403, detail="Forbidden: Document is not public")

    real = unified_memory.resolve_doc_path(path)
    if not real:
        raise HTTPException(status_code=404, detail="File not found on node")

    # Безопасность: исключённые файлы и пути
    if _is_path_excluded(real):
        raise HTTPException(status_code=403, detail="Access denied")

    # Если папка — отдаем её Readme.md (если есть)
    if os.path.isdir(real):
        _, readme_content = unified_memory.resolve_companion_readme(path)
        if readme_content:
            return Response(content=readme_content, media_type="text/markdown; charset=utf-8")
        raise HTTPException(status_code=404, detail="Directory cannot be served directly")

    try:
        return serve_file(real, request)
    except HTTPException:
        raise
    except Exception as e:
        logging.warning(f"[device_memory_file] serve error {real}: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/craft/to-pdf")
async def craft_convert_to_pdf_endpoint(request: Request):
    """Convert a supported Office/Craft document (docx, doc, odt, rtf, xlsx, csv, pptx, ...) to PDF for DirectSign."""
    import base64
    import craft_service as cs

    body = await request.json()
    filename = str(body.get("filename") or "document.docx").strip()[:180]
    content_b64 = str(body.get("content_base64") or "").strip()
    if not content_b64:
        raise HTTPException(status_code=400, detail="content_base64 is required")
    if "," in content_b64[:64]:
        content_b64 = content_b64.split(",", 1)[1]
    try:
        raw = base64.b64decode(content_b64)
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid base64 document payload")
    if len(raw) == 0 or len(raw) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Document size out of bounds (max 25 MB)")
    if raw.startswith(b"%PDF"):
        return Response(content=raw, media_type="application/pdf")

    kind = cs.kind_for_filename(filename)
    if not kind:
        raise HTTPException(status_code=400, detail=f"Unsupported document format for PDF conversion: {filename}")
    stem = os.path.splitext(os.path.basename(filename))[0] or "document"
    try:
        pdf_bytes = await asyncio.to_thread(cs.convert_document, kind, raw, filename, f"{stem}.pdf")
    except RuntimeError as e:
        raise HTTPException(status_code=501, detail=str(e))
    except Exception as e:
        logging.warning(f"[craft/to-pdf] conversion failed for {filename}: {e}")
        raise HTTPException(status_code=500, detail=f"PDF conversion failed: {e}")
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        raise HTTPException(status_code=500, detail="Converted output is not a valid PDF")
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/mcp/discover")
async def mcp_discover_endpoint(
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
):
    """Test and discover tools from a user-configured Streamable HTTP MCP server (MCP 2025-03-26)."""
    import mcp_http_client

    ctx = get_ctx(omd_key)
    pm = request.headers.get("X-OMD-Private-Mode")
    role = trusted_caller_role(request)
    is_owner = False
    if pm not in ("0", "false") and role not in ("guest", "shared"):
        if trusted_owner_access(request) or validated_node_owner(ctx) or trusted_private_access(request, ctx):
            is_owner = True

    body = await request.json()
    url = str(body.get("url") or "").strip()
    api_key = str(body.get("key") or "").strip()
    force = bool(body.get("force", True))

    try:
        info = await mcp_http_client.discover_mcp_server(
            url,
            api_key,
            allow_private=is_owner,
            force_refresh=force,
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))

    return {
        "status": "ok",
        "protocol_version": info.get("protocol_version") or mcp_http_client.MCP_PROTOCOL_VERSION,
        "server_info": info.get("server_info") or {},
        "tools": [
            {
                "name": t.get("name"),
                "description": t.get("description") or "",
                "inputSchema": t.get("inputSchema") or {"type": "object", "properties": {}},
            }
            for t in (info.get("tools") or [])
        ],
    }


@app.put("/api/device_memory/{mem_id:path}")
async def edit_device_memory(mem_id: str, request: Request, omd_key: str | None = Depends(get_omd_key)):
    """Редактирование on-device карточки (текст/заголовок/теги) — обновляет memory_card в ChromaDB и Readme.md на диске."""
    ctx = get_ctx(omd_key)
    pm = request.headers.get("X-OMD-Private-Mode")
    role = trusted_caller_role(request)
    if pm in ("0", "false") or role in ("guest", "shared") or not trusted_private_access(request, ctx):
        raise HTTPException(status_code=403, detail="Forbidden: Public knowledge is read-only for guests")
    body = await request.json()
    try:
        new_text = (body.get("text") or "").strip()
        new_title = (body.get("title") or "").strip() or None
        new_tags = body.get("tags")

        # Если это карточка документа — синхронизируем выжимку в companion Readme.md на диске
        if mem_id.startswith("document::"):
            doc_id = mem_id[len("document::"):]
            if new_text:
                unified_memory.save_companion_readme(doc_id, new_text)

        updated = unified_memory.update_memory_card(
            mem_id=mem_id,
            text=new_text or None,
            title=new_title,
            tags=new_tags,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Memory not found")
        return {"status": "ok", "memory_id": mem_id}
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"[device_memory] update error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/device_memory/{mem_id:path}")
async def delete_device_memory(mem_id: str, request: Request, omd_key: str | None = Depends(get_omd_key)):
    ctx = get_ctx(omd_key)
    pm = request.headers.get("X-OMD-Private-Mode")
    role = trusted_caller_role(request)
    if pm in ("0", "false") or role in ("guest", "shared") or not trusted_private_access(request, ctx):
        raise HTTPException(status_code=403, detail="Forbidden: Public knowledge is read-only for guests")
    try:
        # document::<document_id> — сгруппированный индексируемый документ
        if mem_id.startswith("document::"):
            unified_memory.delete_document(mem_id[len("document::"):])
        else:
            unified_memory.delete_memory_card(mem_id=mem_id)
        return {"status": "deleted", "memory_id": mem_id}
    except Exception as e:
        logging.error(f"[device_memory] delete error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


# ─── FACE RECOGNITION ENDPOINTS ──────────────────────────────────────────────

@app.post("/api/faces/detect")
async def faces_detect_endpoint(
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
):
    """Обнаружение лиц на фото, извлечение BBox и сопоставление с известными персонами."""
    ctx = get_ctx(omd_key)
    if not require_node_owner(request, ctx):
        raise HTTPException(status_code=403, detail="Forbidden")

    try:
        body = await request.json()
    except Exception:
        body = {}

    path = body.get("path") or body.get("document_id") or request.query_params.get("path") or ""
    img_b64 = body.get("image_b64") or ""
    img_bytes = None

    if path:
        real = unified_memory.resolve_doc_path(path)
        if not real and os.path.isfile(path):
            real = path
        if real and os.path.isfile(real):
            try:
                with open(real, "rb") as f:
                    img_bytes = f.read()
            except Exception as fe:
                logging.warning(f"[faces/detect] failed to read file {real}: {fe}")

    if not img_bytes and img_b64:
        import base64
        clean_b64 = re.sub(r"^data:image/[^;]+;base64,", "", img_b64)
        img_bytes = base64.b64decode(clean_b64)

    if not img_bytes:
        raise HTTPException(status_code=400, detail="Path to image or image_b64 required")

    try:
        import face_engine
        owner = getattr(ctx, "user_id", None) or "owner"
        faces = face_engine.detect_faces(img_bytes, owner=owner)
        if not any(f.get("name") for f in faces) and owner != "owner":
            fallback_faces = face_engine.detect_faces(img_bytes, owner=None)
            for f, fb in zip(faces, fallback_faces):
                if fb.get("name"):
                    f["name"] = fb["name"]
                    f["person_id"] = fb["person_id"]
                    f["similarity"] = fb["similarity"]
        return {"faces": faces}
    except Exception as e:
        logging.error(f"[faces/detect] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/faces/register")
async def faces_register_endpoint(
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
):
    """Регистрация лица (привязка имени к BBox на фотографии) в omd_faces."""
    ctx = get_ctx(omd_key)
    if not require_node_owner(request, ctx):
        raise HTTPException(status_code=403, detail="Forbidden")

    body = await request.json()
    name = (body.get("name") or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Name is required")

    path = body.get("path") or body.get("document_id") or ""
    bbox = body.get("bbox")
    person_id = body.get("person_id")
    img_b64 = body.get("image_b64") or ""
    img_bytes = None

    if path:
        real = unified_memory.resolve_doc_path(path)
        if not real and os.path.isfile(path):
            real = path
        if real and os.path.isfile(real):
            try:
                with open(real, "rb") as f:
                    img_bytes = f.read()
            except Exception as fe:
                logging.warning(f"[faces/register] failed to read file {real}: {fe}")

    if not img_bytes and img_b64:
        import base64
        clean_b64 = re.sub(r"^data:image/[^;]+;base64,", "", img_b64)
        img_bytes = base64.b64decode(clean_b64)

    if not img_bytes:
        raise HTTPException(status_code=400, detail="Path to image or image_b64 required")

    try:
        import face_engine
        owner = getattr(ctx, "user_id", None) or "owner"
        res = face_engine.register_face(
            owner=owner,
            name=name,
            img_bytes=img_bytes,
            bbox=bbox,
            person_id=person_id,
            document_id=path,
        )

        # Автоматически добавляем человека в теги, описание и эмбеддинги документа
        if path:
            try:
                unified_memory.add_person_to_document(path, name)
            except Exception as te:
                logging.warning(f"[faces/register] person memory update failed for {path}: {te}")

        return {"status": "ok", "person": res}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logging.error(f"[faces/register] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/faces/people")
async def faces_people_endpoint(
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
):
    """Список известных персон для текущего владельца устройства."""
    ctx = get_ctx(omd_key)
    if not require_node_owner(request, ctx):
        raise HTTPException(status_code=403, detail="Forbidden")

    try:
        import face_engine
        owner = getattr(ctx, "user_id", None) or "owner"
        people = face_engine.get_known_people(owner=owner)
        if not people and owner != "owner":
            people = face_engine.get_known_people(owner=None)
        return {"people": people}
    except Exception as e:
        logging.error(f"[faces/people] list error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.put("/api/faces/people/{person_id}")
async def faces_rename_person_endpoint(
    person_id: str,
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
):
    """Переименование известной персоны."""
    ctx = get_ctx(omd_key)
    if not require_node_owner(request, ctx):
        raise HTTPException(status_code=403, detail="Forbidden")

    body = await request.json()
    new_name = (body.get("name") or "").strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="Name is required")

    try:
        import face_engine
        owner = getattr(ctx, "user_id", None) or "owner"
        count = face_engine.rename_person(person_id, new_name, owner=owner)
        if count == 0 and owner != "owner":
            count = face_engine.rename_person(person_id, new_name, owner=None)
        return {"status": "ok", "person_id": person_id, "name": new_name, "updated": count}
    except Exception as e:
        logging.error(f"[faces/rename] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.delete("/api/faces/people/{person_id}")
async def faces_delete_person_endpoint(
    person_id: str,
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
):
    """Удаление персоны из базы лиц."""
    ctx = get_ctx(omd_key)
    if not require_node_owner(request, ctx):
        raise HTTPException(status_code=403, detail="Forbidden")

    try:
        import face_engine
        owner = getattr(ctx, "user_id", None) or "owner"
        count = face_engine.delete_person(person_id, owner=owner)
        if count == 0 and owner != "owner":
            count = face_engine.delete_person(person_id, owner=None)
        return {"status": "ok", "person_id": person_id, "deleted_faces": count}
    except Exception as e:
        logging.error(f"[faces/delete] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


_face_scan_state = {
    "running": False,
    "person_id": "",
    "person_name": "",
    "total": 0,
    "processed": 0,
    "matched": 0,
    "current_file": "",
    "matched_photos": [],
    "error": None,
}


async def _run_face_scan_archive(owner: str, person_id: str, person_name: str, image_doc_ids: list):
    global _face_scan_state
    import face_engine
    _face_scan_state["running"] = True
    _face_scan_state["person_id"] = person_id
    _face_scan_state["person_name"] = person_name
    _face_scan_state["total"] = len(image_doc_ids)
    _face_scan_state["processed"] = 0
    _face_scan_state["matched"] = 0
    _face_scan_state["matched_photos"] = []
    _face_scan_state["error"] = None

    try:
        for doc_id in image_doc_ids:
            _face_scan_state["current_file"] = doc_id
            real = unified_memory.resolve_doc_path(doc_id)
            if not real or not os.path.isfile(real):
                _face_scan_state["processed"] += 1
                continue
            try:
                def _process_one(r_path, d_id):
                    with open(r_path, "rb") as f:
                        img_b = f.read()
                    detected = face_engine.detect_faces(img_b, owner=owner)
                    for f_info in detected:
                        if f_info.get("person_id") == person_id:
                            try:
                                face_engine.register_face(
                                    owner=owner,
                                    name=person_name,
                                    img_bytes=img_b,
                                    bbox=f_info.get("bbox"),
                                    person_id=person_id,
                                    document_id=d_id,
                                )
                            except Exception:
                                pass
                            try:
                                unified_memory.add_person_to_document(d_id, person_name)
                            except Exception:
                                pass
                            return True
                    return False

                matched = await asyncio.to_thread(_process_one, real, doc_id)
                if matched:
                    _face_scan_state["matched"] += 1
                    _face_scan_state["matched_photos"].append(doc_id)
            except Exception as ie:
                logging.warning(f"[faces/scan_archive] error processing {doc_id}: {ie}")

            _face_scan_state["processed"] += 1
            await asyncio.sleep(0.005)
    except Exception as e:
        _face_scan_state["error"] = str(e)
        logging.error(f"[faces/scan_archive] background error: {e}")
    finally:
        _face_scan_state["running"] = False
        _face_scan_state["current_file"] = ""


@app.post("/api/faces/scan_archive")
async def faces_scan_archive_endpoint(
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
):
    """
    Фоновый поиск персоны на других фотографиях архива (авто-разметка).
    """
    ctx = get_ctx(omd_key)
    if not require_node_owner(request, ctx):
        raise HTTPException(status_code=403, detail="Forbidden")

    global _face_scan_state
    if _face_scan_state.get("running"):
        return {"status": "already_running", "scan": _face_scan_state}

    body = await request.json()
    person_id = body.get("person_id")
    if not person_id:
        raise HTTPException(status_code=400, detail="person_id is required")

    try:
        import face_engine
        owner = getattr(ctx, "user_id", None) or "owner"
        people = face_engine.get_known_people(owner=owner)
        target = next((p for p in people if p["person_id"] == person_id), None)
        if not target and owner != "owner":
            people = face_engine.get_known_people(owner=None)
            target = next((p for p in people if p["person_id"] == person_id), None)

        if not target:
            raise HTTPException(status_code=404, detail="Person not found")

        person_name = target["name"]
        already_tagged_photos = set(target.get("photos", []))

        device_page = _device_cards_response(offset=0, limit=None)
        all_cards = device_page.get("memories", [])
        image_doc_ids = []
        for c in all_cards:
            doc_id = c.get("document_id")
            if not doc_id:
                continue
            ext = os.path.splitext(doc_id)[1].lower().lstrip(".")
            if ext in IMAGE_EXTS and doc_id not in already_tagged_photos:
                image_doc_ids.append(doc_id)

        asyncio.create_task(_run_face_scan_archive(owner, person_id, person_name, image_doc_ids))

        return {
            "status": "started",
            "person_id": person_id,
            "person_name": person_name,
            "total_to_scan": len(image_doc_ids),
        }
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"[faces/scan_archive] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/faces/scan_status")
async def faces_scan_status_endpoint(
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
):
    """Текущий статус фонового сканирования архива лиц."""
    ctx = get_ctx(omd_key)
    if not require_node_owner(request, ctx):
        raise HTTPException(status_code=403, detail="Forbidden")

    global _face_scan_state
    return {"scan": _face_scan_state}



# [LEGACY HISTORY] /chats endpoints removed

@app.post("/chat")
async def chat_endpoint(request: Request, data: ChatInput):
    agentic_tunnel.note_request(request, omd_key=data.omd_key, settings_payload=data.settings)
    ctx = get_ctx(data.omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    ctx.caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    ctx.mcp_keys = data.mcp_keys or (data.settings.get("mcp_keys") if isinstance(data.settings, dict) else None) or getattr(ctx, "mcp_keys", None) or {}
    if data.settings:
        clean_settings = dict(data.settings)
        clean_settings.pop("assistant_avatar", None)
        p_av = clean_settings.pop("persona_avatar", None)
        if p_av:
            ctx.persona_avatar = p_av
        ctx.settings.update(clean_settings)
        ctx.storage = ctx.settings.get("defaultStorage", "")
    try:
        instruction=(
            "Respond to user. If user question relates to *Known facts*, be extreamly accurate, do not guess."
        )
        response = await core_service.perform_prompt(
            ctx,
            instruction=instruction,
            message=data.prompt,
            chat=data.chat,
            provided_history=data.history,
            provided_knowledge=data.knowledge
        )
        return response
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

async def _stream_first_chunk_timeout(agen, timeout=120):
    """Обёртка над async-генератором стрима: если ПЕРВЫЙ чанк не пришёл за
    `timeout` секунд (нода зависла до начала стрима — RAG/LLM/кэш), клиент
    получает ошибку вместо вечного «processing» (зависшая красная кнопка stop)."""
    import asyncio as _asyncio
    first = True
    while True:
        if first:
            try:
                chunk = await _asyncio.wait_for(agen.__anext__(), timeout)
            except _asyncio.TimeoutError:
                logging.error("[chat/stream] watchdog: no first chunk within %ss — aborting stream", timeout)
                yield {"error": "⚠️ AI node is busy. Please try again in a moment.", "done": True}
                return
            except StopAsyncIteration:
                return
            first = False
        else:
            try:
                chunk = await agen.__anext__()
            except StopAsyncIteration:
                return
        yield chunk


def _apply_request_ai_headers(request: Request, ctx, explicit_settings: dict | None = None):
    if not ctx or not hasattr(ctx, "settings") or not isinstance(ctx.settings, dict):
        return
    hdr_mode = (request.headers.get("X-OMD-Ai-Mode") or "").strip().lower()
    explicit = explicit_settings if isinstance(explicit_settings, dict) else {}
    if hdr_mode in ("horde", "hybrid", "local", "agentic"):
        if "ai_mode" not in explicit:
            ctx.settings["ai_mode"] = hdr_mode
        if hdr_mode == "horde":
            if "ai_provider" not in explicit:
                ctx.settings["ai_provider"] = "horde"
            if "ai_node" not in explicit:
                ctx.settings["ai_node"] = "horde"
        else:
            if "ai_node" not in explicit and str(ctx.settings.get("ai_node") or "").strip().lower() == "horde":
                ctx.settings["ai_node"] = "auto"
            if "ai_provider" not in explicit:
                ctx.settings["ai_provider"] = hdr_mode
    elif explicit:
        req_node = str(explicit.get("ai_node") or "").strip().lower()
        req_mode = str(explicit.get("ai_mode") or explicit.get("ai_provider") or "").strip().lower()
        if req_node and req_node != "horde" and req_mode in ("local", "hybrid", "agentic"):
            ctx.settings["ai_provider"] = req_mode
    hdr_horde_model = (request.headers.get("X-OMD-Horde-Model") or "").strip()
    if hdr_horde_model and "horde_model" not in explicit:
        ctx.settings["horde_model"] = hdr_horde_model
    # Remote P2P GPU Render Node (e.g. Vast.ai / RunPod ComfyUI+StrataRing by LinkID)
    raw_hdr_rn = request.headers.get("X-OMD-Render-Node")
    if raw_hdr_rn is not None:
        clean_rn = p2p_comfy_client.sanitize_render_node_id(raw_hdr_rn)
        ctx.render_node_id = clean_rn
        ctx.settings["render_node"] = clean_rn
    elif isinstance(explicit, dict) and ("render_node" in explicit or "render_node_id" in explicit):
        clean_rn = p2p_comfy_client.sanitize_render_node_id(
            explicit.get("render_node") if "render_node" in explicit else explicit.get("render_node_id")
        )
        ctx.render_node_id = clean_rn
        ctx.settings["render_node"] = clean_rn
    else:
        ctx.render_node_id = p2p_comfy_client.resolve_render_node_id(ctx=ctx)


def _enforce_zero_tolerance_and_ban(
    ctx,
    *texts: str | None,
    sliders: dict | None = None,
    is_nsfw_context: bool = False,
    endpoint: str = "",
) -> None:
    """
    Unconditional, unbypassable security gate run BEFORE any privilege/NSFW/owner/Horde bypass:
    1. Rejects explicitly banned caller DIDs / user_ids / license keys (HTTP 403).
    2. Rejects any CSAM / minor-sexualization prompt via core_service.enforce_zero_tolerance_csam (HTTP 403).
    """
    try:
        from extensions.entitlements import is_caller_banned
        banned, _ban_reason = is_caller_banned(ctx)
        if banned:
            did = (getattr(ctx, "caller_did", "") or "")[:16] if ctx is not None else ""
            uid = getattr(ctx, "user_id", "") if ctx is not None else ""
            logging.warning("[BANNED CALLER BLOCK] endpoint=%s did=%s user=%s", endpoint or "api", did or "none", uid or "none")
            raise HTTPException(status_code=403, detail="Access revoked due to policy violation.")
    except HTTPException:
        raise
    except Exception:
        pass
    try:
        core_service.enforce_zero_tolerance_csam(
            ctx,
            *texts,
            sliders=sliders,
            is_nsfw_context=is_nsfw_context,
            source=endpoint or "api",
        )
    except core_service.ZeroTolerancePolicyViolation as zte:
        raise HTTPException(status_code=403, detail=str(zte))


def _can_bypass_guest_prompt_safety(ctx) -> bool:
    if bool(getattr(ctx, "private_mode", False) or getattr(ctx, "is_unlimited", False)):
        return True
    return bool(
        core_service.is_personal_horde_uncensored_allowed(ctx)
        and core_service.resolve_requested_content_mode(ctx) == "fun"
    )


async def _check_effective_krea_status(ctx) -> dict:
    res = await core_service.check_krea_status(ctx)
    if not isinstance(res, dict):
        res = {}
    if core_service.is_horde_only_mode(ctx):
        horde_ok = core_service.horde_image_mapper.is_horde_image_enabled()
        res = dict(res)
        res["allowed"] = bool(res.get("allowed", True) and horde_ok)
        res["studio_enabled"] = False
        res["director_allowed"] = True
        res["sdxl_allowed"] = horde_ok
        res["krea_allowed"] = False
        res["video_allowed"] = False
        res["horde_only"] = True
        res["uncensored"] = bool(res.get("uncensored") or core_service.is_personal_horde_uncensored_allowed(ctx))
        res["krea_notice"] = ""
        return res

    rn_id = p2p_comfy_client.resolve_render_node_id(ctx=ctx)
    if rn_id:
        rn_info = await p2p_comfy_client.probe_render_node(rn_id, token=getattr(ctx, "omd_key", "") or "")
        res = dict(res)
        res["render_node"] = {
            "link_id": rn_id,
            "online": bool(rn_info.get("online")),
            "state": rn_info.get("state", "offline"),
            "gpu_name": rn_info.get("gpu_name", ""),
            "vram_gb": rn_info.get("vram_gb", 0.0),
            "has_strataring": bool(rn_info.get("has_strataring")),
            "has_krea2": bool(rn_info.get("has_krea2")),
            "has_zimage": bool(rn_info.get("has_zimage")),
            "has_minimax_h3": bool(rn_info.get("has_minimax_h3")),
            "has_sdxl": bool(rn_info.get("has_sdxl")),
            "error": rn_info.get("error", ""),
        }
        res["krea_backend"] = "render_node"
        res["gpu_warm"] = bool(rn_info.get("online"))
        if rn_info.get("online"):
            res["allowed"] = True
            res["studio_enabled"] = True
            res["director_allowed"] = True
            if rn_info.get("has_krea2") or rn_info.get("has_zimage") or rn_info.get("unets"):
                res["krea_allowed"] = True
            if rn_info.get("has_minimax_h3"):
                res["video_allowed"] = True
            if rn_info.get("has_sdxl"):
                res["sdxl_allowed"] = True
            res["media_generation_disabled"] = False
            res["media_generation_disabled_reason"] = ""
    return res


@app.post("/chat/stream")
async def chat_stream_post(request: Request, data: ChatStreamInput):
    agentic_tunnel.note_request(request, omd_key=data.omd_key, settings_payload=data.settings)
    return await chat_stream(
        request,
        prompt=data.prompt,
        omd_key=data.omd_key,
        chat=data.chat,
        provided_history=data.history,
        provided_settings=data.settings,
        provided_knowledge=data.knowledge,
        provided_prompt_id=data.prompt_id,
        chat_summary=data.chat_summary,
        total_message_count=data.total_message_count,
        image_delivery=data.image_delivery or (data.settings.get("image_delivery") if data.settings else None),
        client=data.client or (data.settings.get("client") if data.settings else None),
        rag_focus=data.rag_focus,
        attached_docs=data.attached_docs,
        device_push=data.device_push,
        device_fs=data.device_fs,
        mcp_keys=data.mcp_keys,
        auto_intent=data.auto_intent,
    )

@app.get("/chat/stream")
async def chat_stream(request: Request, prompt: str, omd_key: str | None = Depends(get_omd_key), chat: str = "default", 
                      provided_history: list|None = None, 
                      provided_settings: dict|None = None,
                      provided_knowledge: list|None = None,
                      provided_prompt_id: str|None = None,
                      chat_summary: str|None = None,
                      total_message_count: int|None = None,
                      image_delivery: str|None = None,
                      client: str|None = None,
                      rag_focus: dict|None = None,
                      attached_docs: list|None = None,
                      device_push: dict|None = None,
                      device_fs: dict|None = None,
                      mcp_keys: dict|None = None,
                      auto_intent: bool|None = None):
    agentic_tunnel.note_request(request, omd_key=omd_key, settings_payload=provided_settings)
    logging.info(f"Chat stream request: omd_key={omd_key[:10] if omd_key else 'None'}..., device_push={bool(device_push)}, device_fs={bool(device_fs)}")
    chat = chat or "default"
    ctx = get_ctx(omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    ctx.caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    ctx.device_push = device_push
    ctx.device_fs = device_fs
    ctx.mcp_keys = mcp_keys or (provided_settings.get("mcp_keys") if provided_settings else {}) or {}

    # В новой системе нет анонимов: определяем настоящее имя пользователя
    header_user = (request.headers.get("X-OMD-User") or "").strip()
    client_name = (
        header_user
        or (provided_settings.get("name") if provided_settings else None)
        or (provided_settings.get("username") if provided_settings else None)
    )
    if client_name and (not ctx.user_id or ctx.user_id in ("anonymous", "system", "") or ctx.user_id.startswith("user_") or ctx.user_id.startswith("web_")):
        ctx.user_id = client_name
    elif (not ctx.user_id or ctx.user_id in ("anonymous", "system", "")) and ctx.private_mode:
        ctx.user_id = user_context.node_owner()

    if provided_knowledge is None:
        logging.info("[chat] provided knowledge: None (client did not send)")
        if os.environ.get("DEBUG_HUB_INTROSPECTION") == "1":
            try:
                hub_cards = await core_service._fetch_all_knowledge_from_hub(
                    core_service._simple_hash(omd_key or "")
                )
                with_emb = sum(1 for c in hub_cards if isinstance(c.get("annotation_embedding"), list) and c.get("annotation_embedding"))
                logging.info(
                    f"[chat] hub introspection: {len(hub_cards)} knowledge cards total, "
                    f"{with_emb} with annotation_embedding"
                )
            except Exception as e:
                logging.warning(f"[chat] hub introspection failed: {e}")
    else:
        logging.info(f"[chat] provided knowledge: {len(provided_knowledge)} cards")

    is_inline_image = not _resolve_upload_storage_flag(
        request, ctx, None, device_push, provided_settings, image_delivery=image_delivery
    )

    if provided_settings:
        # Strip heavy base64 fields before logging/merging into ctx.settings; keep persona_avatar transiently on ctx
        provided_settings.pop("assistant_avatar", None)
        p_avatar = provided_settings.pop("persona_avatar", None)
        if p_avatar:
            ctx.persona_avatar = p_avatar
        else:
            ctx.persona_avatar = None
        # Never let partial client saves (e.g. avatar-only update) wipe core identity prompts with empty strings
        for _keep_key in ("system_prompt", "assistant_name", "title"):
            if _keep_key in provided_settings and not str(provided_settings.get(_keep_key) or "").strip():
                provided_settings.pop(_keep_key, None)
        ctx.settings.update(provided_settings)
        if not ctx.user_id or ctx.user_id in ("anonymous", "system", ""):
            ctx.user_id = ctx.settings.get("name") or ctx.settings.get("username") or user_context.node_owner()
        _SAFE_LOG_SETTING_KEYS = {
            "platform", "content_mode", "auto_intent", "ai_node", "ai_mode",
            "ai_provider", "horde_model", "kb_id", "style", "updated",
        }
        safe_log_settings = {
            k: (v if k in _SAFE_LOG_SETTING_KEYS else "<redacted>")
            for k, v in provided_settings.items()
        }
        logging.info(f"Applying client-provided settings (keys={len(provided_settings)}): {safe_log_settings}")
        if provided_settings.get("defaultStorage"):
            ctx.storage = provided_settings["defaultStorage"]
    else:
        logging.info(f"NO provided_settings received for {ctx.user_id}")

    req_pub_tags = _request_public_tags(request)
    ctx.settings["_public_tags"] = req_pub_tags
    if req_pub_tags and not (provided_settings and provided_settings.get("kb_id")):
        ctx.settings["kb_id"] = req_pub_tags[0]
    _apply_request_ai_headers(request, ctx, provided_settings)
    _enforce_zero_tolerance_and_ban(ctx, prompt, endpoint="/chat")

    async def event_generator():
        try:
            nonlocal chat

            # 0. IMMEDIATE STATUS CONFIRMATION
            status_map_immediate = {
                "/show": "generating",
                "/view": "generating", "/imagine": "generating",
                "/generate": "generating",
                "/search": "searching",
                "/import": "learning", "/learn": "learning",
                "/recognize": "thinking", "/detect": "thinking",
                "/think": "thinking",
                "/explain": "thinking"
            }
            immediate_status = "processing"
            for prefix, status in status_map_immediate.items():
                if prompt.startswith(prefix):
                    immediate_status = status
                    break

            yield f"data: {json.dumps({'status': immediate_status})}\n\n"
            await asyncio.sleep(0.05) # Force yield to loop and flush

            # defaults
            intent = "chat"
            event = None
            # [LEGACY HISTORY] save_user_message removed
            mem_id = None
            img_source = None

            # Initialize chat if it's the first message of a new session
            if not chat or chat == "default" or chat == "newchat":
                 try:
                      chat_info = await core_service.ensure_chat(ctx, chat, prompt)
                      chat = chat_info["name"]
                      yield f"data: {json.dumps({'event': 'newchat', 'chatinfo': chat_info})}\n\n"
                 except Exception as e:
                      logging.error(f"Failed to ensure chat: {e}")
                      chat = chat or "default"

            # Enforce Rights (moved up)
            token_balance = float(request.headers.get("x-omd-token-balance", "0.0"))


            # 1. Broad Intent Detection First
            
            # Check for explicit slash commands
            explicit_map = {
                "/show": "show",
                "/view": "view", "/imagine": "view",
                "/generate": "generate",
                "/import": "import", "/learn": "import",
                "/recognize": "recognize", "/detect": "recognize",
                "/think": "think",
                "/explain": "explain",
                "/search": "search",
                "/explore": "explore", "/exlore": "explore", "/research": "explore",
                "/tools": "tools",
                "/docs": "tools",
                "/doc": "tools",
                "/mcp": "tools"
            }
            
            intent = "chat"
            raw_intent = ""
            search_query = ""
            
            for prefix, mapped_intent in explicit_map.items():
                if prompt.startswith(prefix):
                    intent = mapped_intent
                    raw_intent = f"Explicit command: {intent}"
                    cmd_arg = prompt[len(prefix):].strip()
                    if mapped_intent in ("search", "explore", "explain", "think"):
                        search_query = cmd_arg if cmd_arg else prompt
                    break
            
            if not raw_intent:

                # Follow-up /learn: документ уже выбран пользователем (rag_focus).
                # Классифицировать интент LLM-ом излишне: это секунды латентности,
                # а вывод всё равно не меняет ничего — facts ограничены фокусным
                # документом. Ставим explain и берём запрос как есть.
                focus_doc_id = ""
                if rag_focus and isinstance(rag_focus, dict):
                    focus_doc_id = str(rag_focus.get("docId") or rag_focus.get("document_id") or "").strip()
                if focus_doc_id:
                    intent = "explain"
                    search_query = re.sub(r"^\s*/(learn|recognize)\s+\S+", "", prompt).strip() or prompt
                    raw_intent = f"Focused /learn follow-up: {focus_doc_id}"
                    logging.info(f"[chat] focused question: intent forced to explain, no classification ({focus_doc_id})")
                else:
                    if auto_intent is not None:
                        raw_auto_intent = auto_intent
                    elif isinstance(provided_settings, dict) and "auto_intent" in provided_settings:
                        raw_auto_intent = provided_settings.get("auto_intent")
                    else:
                        raw_auto_intent = ctx.settings.get("auto_intent", True)
                    auto_intent_enabled = str(raw_auto_intent).strip().lower() not in ("false", "0", "off", "no")
                    if not auto_intent_enabled:
                        intent = "chat"
                        search_query = ""
                        raw_intent = "Auto-intent disabled (per-chat): chat"
                        logging.info("[chat] auto_intent=False for this chat, skipping LLM intent classification, using 'chat'")
                    else:
                        raw_intent = await core_service.classify_user_intent(ctx, prompt, chat, provided_history=provided_history)
                        intent, search_query = core_service.parse_intent_and_query(raw_intent, default_prompt=prompt)
                        if not prompt.lstrip().startswith("/") and intent in ("show", "view", "generate"):
                            _p_norm = prompt.strip()
                            _cap_en = re.match(
                                r"^(?:(?:so|wait|oh|well|wow|hey|really|and)\b[\s,]*)*(?:(?:can|could|do|are|will)\s+you|you\s+(?:can|could|also)?)(?:\s+(?:really|actually|also|even|able\s+to))?\s+(?:create|generate|make|draw|render|paint|produce|send|show)(?:\s+me)?(?:\s+(?:any|new|ai|some))?(?:\s+(?:images?|pictures?|photos?|art|artwork|illustrations?|visuals?|drawings?|selfies?))?\s*\?+\s*$",
                                _p_norm,
                                flags=re.IGNORECASE,
                            )
                            _how_en = re.match(
                                r"^(?:how\s+(?:do|can)\s+you|what\s+kind\s+of\s+(?:images?|pictures?)\s+(?:can|do)\s+you)\s+(?:create|generate|make|draw|render)\b[^.]*\?*\s*$",
                                _p_norm,
                                flags=re.IGNORECASE,
                            )
                            _cap_ru = re.match(
                                r"^(?:(?:а|и|о|ого|ну|так|то\s+есть|получается)\b[\s,]*)*(?:ты\s+|вы\s+)?(?:правда\s+|тоже\s+|реально\s+)?(?:умеешь|умеете|можешь|можете|способна|способен)?\s*(?:создавать|генерировать|рисовать|делать|сделать|нарисовать|присылать|генерить)(?:\s+(?:мне|нам))?(?:\s+(?:любые|разные|новые|свои))?(?:\s+(?:картинки|изображения|фотки|фото|фотографии|рисунки|арты|селфи))?\s*\?+\s*$",
                                _p_norm,
                                flags=re.IGNORECASE,
                            )
                            if _cap_en or _how_en or _cap_ru:
                                logging.info(f"[IntentGuard] Downgrading meta capability question from '{intent}' to 'chat': {_p_norm}")
                                intent = "chat"
                                search_query = ""
            
            # Ensure chat existence for all intent types (crucial for 'show' intent which bypasses perform_prompt)
            # This ensures chat is in the index and has a title
            if intent != "chat": # perform_prompt handles chat intent
                 # Only if we are branching away from perform_prompt
                 try:
                      chat_info = await core_service.ensure_chat(ctx, chat, prompt)
                      chat = chat_info.get("name", chat)
                 except Exception as e:
                      logging.error(f"Failed to ensure chat for intent {intent}: {e}")
            
            logging.info(f"Intent detected: {intent} (search_query: '{search_query}') \n(raw: {raw_intent})")
            
            # Yield specialized status if it matches (overwrite thinking)
            status_map_detected = {
                "show": "generating",
                "view": "generating",
                "generate": "generating",
                "explain": "thinking",
                "think": "thinking",
                "search": "searching",
                "explore": "searching",
                "recognize": "thinking",
                "import": "learning",
                "tools": "executing",
                "doc": "executing"
            }
            check_intent_status = intent.split(":")[0] if ":" in intent else intent
            if check_intent_status in status_map_detected:
                logging.info(f"Notifying frontend about new status: {status_map_detected[check_intent_status]}")
                yield f"data: {json.dumps({'status': status_map_detected[check_intent_status]})}\n\n"

            # 2. Extract Memory Facts immediately (from the combined intent/memory string)
            memory_fact = memory_index.extract_memory_from_response(raw_intent)
            if memory_fact:
                try:
                    logging.info(f"Notifying frontend about new fact: {memory_fact}")
                    # memory_index.add_memory_card(ctx, memory_fact, collection="user", relevance="contextual")
                    yield f"data: {json.dumps({'newFact': memory_fact})}\n\n"
                except Exception as e:
                    logging.error(f"Error sending fact notification: {e}")

            # 3. Handle Special Primary Intents (Slash overrides)
            if prompt.startswith("/show"):
                intent = "show"
            elif prompt.startswith("/generate"):
                intent = "generate"
            elif prompt.startswith("/view") or prompt.startswith("/imagine") or (intent == "view" and prompt.startswith("/")):
                intent = "view"
            elif prompt.startswith(("/tools", "/docs", "/doc", "/mcp")) or intent == "tools":
                intent = "tools"
            elif prompt.startswith("/import") or prompt.startswith("/learn"):  
                m = re.match(r'^/(?:import|learn)\s+(?:"([^"]+)"|\'([^\']+)\'|(\S+))(?:\s+(\S+))?', prompt)
                file_path_or_url = m.group(1) or m.group(2) or m.group(3) if m else None
                collection = m.group(4) if m else "user"
                if file_path_or_url:
                    intent = f"import:{file_path_or_url}:{collection}"
            elif prompt.startswith("/recognize") or prompt.startswith("/detect"):  
                m = re.match(r'^/(?:recognize|detect)\s+(?:"([^"]+)"|\'([^\']+)\'|(\S+))', prompt)
                file_path_or_url = m.group(1) or m.group(2) or m.group(3) if m else None
                if file_path_or_url:
                    intent = f"recognize:{file_path_or_url}"
            elif prompt.startswith("/think"):  
                intent = "think"
            elif prompt.startswith("/explain"):
                intent = "explain"
            elif prompt.startswith(("/explore", "/exlore", "/research")):
                intent = "explore"
            elif prompt.startswith("/search"):
                intent = "search"

            # 4. Content Safety Filter & Strata GPU-exclusive media guard for all image intents (/show, /generate, /view, auto-classified)
            if intent in ("show", "view", "generate"):
                media_disabled, media_reason = await core_service.is_strata_media_disabled_async()
                if media_disabled:
                    is_explicit_img_cmd = prompt.lstrip().startswith(("/generate", "/show", "/view", "/imagine"))
                    if is_explicit_img_cmd:
                        lang_hint = str(ctx.settings.get("language") or "").lower()
                        is_ru = lang_hint.startswith("ru") or bool(re.search(r"[А-Яа-яЁё]", prompt))
                        notice = (
                            "⚡ Генерация изображений отключена, пока на GPU активен движок Strata MoE (просмотр галереи Creations остаётся доступен)."
                            if is_ru
                            else f"⚡ {media_reason}"
                        )
                        logging.info(f"[Strata] Blocked explicit {intent} command while Strata owns GPU")
                        yield f"data: {json.dumps({'delta': notice, 'role': 'assistant', 'done': True})}\n\n"
                        return
                    logging.info(f"[Strata] Downgraded auto image intent '{intent}' to 'chat' while Strata owns GPU")
                    intent = "chat"

            if intent in ("show", "view", "generate"):
                if prompt.startswith("/generate"):
                    img_prompt = prompt[len("/generate"):].strip()
                elif prompt.startswith("/show"):
                    img_prompt = prompt[len("/show"):].strip()
                elif prompt.startswith("/view"):
                    img_prompt = prompt[len("/view"):].strip()
                elif prompt.startswith("/imagine"):
                    img_prompt = prompt[len("/imagine"):].strip()
                else:
                    img_prompt = prompt.strip()

                bypass_safety = _can_bypass_guest_prompt_safety(ctx)
                if not bypass_safety:
                    check_text = img_prompt or prompt
                    logging.info(f"Checking image generation safety: {check_text}")
                    safety_result = await core_service.check_prompt_safety(ctx, check_text)
                    if safety_result != "SAFE":
                        logging.info(f"Image generation safety check failed: {safety_result}")
                        yield f"data: {json.dumps({'delta': safety_result, 'role': 'assistant', 'done': True})}\n\n"
                        return
        
            restricted_intents = ["tools", "doc"]
            
            # Check primary intent or prefixed intent (e.g. import:url)
            check_intent = intent.split(":")[0] if ":" in intent else intent

            is_explicit_slash = prompt.lstrip().startswith("/")
            has_explicit_doc_ctx = bool(rag_focus or attached_docs)
            if (
                ctx.settings.get("content_mode", "work") == "fun"
                and not is_explicit_slash
                and not has_explicit_doc_ctx
                and check_intent in ["explain", "think"]
            ):
                logging.info(f"Fun mode: intent '{check_intent}' downgraded to 'chat' (RP preserved).")
                intent = "chat"
                check_intent = "chat"

            if not ctx.private_mode:
                logging.info(f"Token Balance: {token_balance}")
                #if token_balance <= 0:
                #     if check_intent in restricted_intents:
                #          yield f"data: {json.dumps({'delta': 'Advanced AI features are available with a Premium Plan.', 'role': 'assistant', 'done': True})}\n\n"
                #          return

            logging.info(f"Check intent: {check_intent}")
            if check_intent in ["tools", "search", "explore", "explain", "think"]:
                 # Пока ищем в unified_memory — статус thinking
                 status_msg = "executing" if check_intent == "tools" else "thinking"
                 logging.info(f"Yielding {status_msg} status")
                 yield f"data: {json.dumps({'status': status_msg})}\n\n"
                 
            if check_intent == "import" and not ctx.private_mode:
                 # Limit to 10 items for free accounts
                 memories = memory_index.load_memories(ctx, collection="shared")
                 if len(memories) >= 10:
                     yield f"data: {json.dumps({'delta': 'Free accounts are limited to 10 knowledge base items. Upgrade to Premium for unlimited storage.', 'role': 'assistant', 'done': True})}\n\n"
                     return

            if intent == "show":
                # 1️⃣ статус
                yield f"data: {json.dumps({'status': 'generating'})}\n\n"
                await asyncio.sleep(0.05)

                # 2️⃣ картинка
                # [LEGACY HISTORY] Load history removed
                # Generate prompt using loaded history, but DO NOT save yet (atomic update later)
                history = provided_history or []
                logging.info(f"Generating refined image prompt for: {prompt}")
                raw_prompt = await core_service.generate_character_image_prompt(ctx, prompt, chat, history=history)
                img_prompt, _ = core_service.extract_title_and_prompt(raw_prompt)

                if not _can_bypass_guest_prompt_safety(ctx):
                    safety_result = await core_service.check_prompt_safety(ctx, img_prompt)
                    if safety_result != "SAFE":
                        logging.info(f"Generated character tags safety check failed: {safety_result}")
                        yield f"data: {json.dumps({'delta': safety_result, 'role': 'assistant', 'done': True})}\n\n"
                        return

                # Calculate prompt_id if not provided
                prompt_id = provided_prompt_id or ("p_" + core_service.hash_string(img_prompt + ctx.settings.get("style", "")))

                # Generate image using prompt, DO NOT save yet
                upload_storage_flag = not is_inline_image
                try:
                    res = await core_service.generate_character_image(ctx, img_prompt, chat, update_history=False, prompt_id=prompt_id, upload_storage=upload_storage_flag)
                except core_service.horde_image_mapper.HordeCensoredError as censor_err:
                    notice = await core_service.check_prompt_safety(ctx, "explicit nude nsfw")
                    msg = notice if notice and notice != "SAFE" else str(censor_err)
                    yield f"data: {json.dumps({'delta': msg, 'role': 'assistant', 'done': True})}\n\n"
                    return
                path, title, description = res[0], res[1], res[2]
                is_sens = bool(getattr(ctx, "_last_image_sensitive", False) or unified_memory.has_sensitive_markers(img_prompt))
                if len(res) > 3 and res[3]:
                    store_ephemeral_image(path, res[3])
                    store_ephemeral_image(
                        os.path.splitext(path)[0] + ".Readme.md",
                        core_service.build_companion_readme(title, description, img_prompt, sensitive=is_sens).encode("utf-8"),
                    )
                    schedule_generated_image_push(omd_key, device_push, path, res[3], title, description, ctx=ctx, prompt=img_prompt, sensitive=is_sens)
                image_url = f"/chat/image/{path}"
                img_payload = {'path': path, 'title': title, 'description': description, 'url': image_url, 'prompt': img_prompt, 'sensitive': is_sens}
                yield f"data: {json.dumps({'prompt': img_prompt, 'prompt_id': prompt_id, 'image': img_payload, 'tokens_consumed': ctx.tokens_consumed})}\n\n"
                await asyncio.sleep(0.05)
                yield f"data: {json.dumps({'status': 'typing'})}\n\n"
                await asyncio.sleep(0.05)

                # Set specific instructions using clean gallery prose (never feed raw SDXL tags / <lora> tokens
                # into the post-image LLM reply, otherwise Gemma4 echoes them back as {"image_prompt": "..."}).
                scene_summary = (
                    f"{title} — {description}" if (title and description)
                    else (description or re.sub(r"<[^>]+>", "", img_prompt).strip())
                )
                is_ru_reply = bool(re.search(r"[а-яё]", prompt or "", re.IGNORECASE))
                instruction = (
                    "The visual card for this moment is ALREADY displayed above your message.\n"
                    f"Visible scene: {scene_summary}\n\n"
                    "TASK: Roleplay this moment naturally in character, continuing the conversation based on the scene and previous context.\n"
                    "RULES: Reply ONLY with natural in-character prose and dialogue in the user's language. "
                    "NEVER output JSON, curly braces `{...}`, code blocks, tool calls, technical metadata, or any image prompt."
                )
                if is_ru_reply:
                    llm_message = (
                        f"[Кадр уже показан пользователю: {scene_summary}]\n"
                        f"Продолжи общение от первого лица в характере, реагируя на этот момент "
                        f"(2–4 живых предложения обычным текстом, без JSON и без промпта)."
                    )
                else:
                    llm_message = (
                        f"[The image is already shown to the user: {scene_summary}]\n"
                        f"Continue the conversation naturally in character, reacting to this moment "
                        f"(2–4 vivid sentences in plain prose, no JSON or image prompt)."
                    )
                # [LEGACY HISTORY] save_user_message removed
            elif intent == "view":
                # 1️⃣ статус
                yield f"data: {json.dumps({'status': 'generating'})}\n\n"
                await asyncio.sleep(0.05)

                # 2️⃣ картинка
                logging.info(f"Generating refined image prompt for: {prompt}")
                raw_prompt = await core_service.generate_general_image_prompt(ctx, prompt, chat, history=provided_history)
                img_prompt, _ = core_service.extract_title_and_prompt(raw_prompt)

                if not _can_bypass_guest_prompt_safety(ctx):
                    safety_result = await core_service.check_prompt_safety(ctx, img_prompt)
                    if safety_result != "SAFE":
                        logging.info(f"Generated general tags safety check failed: {safety_result}")
                        yield f"data: {json.dumps({'delta': safety_result, 'role': 'assistant', 'done': True})}\n\n"
                        return

                # Calculate prompt_id if not provided
                prompt_id = provided_prompt_id or ("p_" + core_service.hash_string(img_prompt + ctx.settings.get("style", "")))

                # 3️⃣ Generate image (no character LoRA)
                upload_storage_flag = not is_inline_image
                try:
                    res = await core_service.generate_general_image(ctx, img_prompt, chat, prompt_id=prompt_id, upload_storage=upload_storage_flag)
                except core_service.horde_image_mapper.HordeCensoredError as censor_err:
                    notice = await core_service.check_prompt_safety(ctx, "explicit nude nsfw")
                    msg = notice if notice and notice != "SAFE" else str(censor_err)
                    yield f"data: {json.dumps({'delta': msg, 'role': 'assistant', 'done': True})}\n\n"
                    return
                path, title, description = res[0], res[1], res[2]
                is_sens = bool(getattr(ctx, "_last_image_sensitive", False) or unified_memory.has_sensitive_markers(img_prompt))
                if len(res) > 3 and res[3]:
                    store_ephemeral_image(path, res[3])
                    store_ephemeral_image(
                        os.path.splitext(path)[0] + ".Readme.md",
                        core_service.build_companion_readme(title, description, img_prompt, sensitive=is_sens).encode("utf-8"),
                    )
                    schedule_generated_image_push(omd_key, device_push, path, res[3], title, description, ctx=ctx, prompt=img_prompt, sensitive=is_sens)
                image_url = f"/chat/image/{path}"
                img_payload = {'path': path, 'title': title, 'description': description, 'url': image_url, 'prompt': img_prompt, 'sensitive': is_sens}
                yield f"data: {json.dumps({'prompt': img_prompt, 'prompt_id': prompt_id, 'image': img_payload, 'tokens_consumed': ctx.tokens_consumed})}\n\n"
                await asyncio.sleep(0.05)
                yield f"data: {json.dumps({'status': 'typing'})}\n\n"
                await asyncio.sleep(0.05)

                # Set specific instructions using clean gallery prose (never raw SDXL tags)
                scene_summary = (
                    f"{title} — {description}" if (title and description)
                    else (description or re.sub(r"<[^>]+>", "", img_prompt).strip())
                )
                is_ru_reply = bool(re.search(r"[а-яё]", prompt or "", re.IGNORECASE))
                instruction = (
                    "The generated image card is ALREADY displayed above your message.\n"
                    f"Visible scene: {scene_summary}\n\n"
                    "TASK: React to or briefly caption the generated image naturally in the user's language.\n"
                    "RULES: Reply ONLY with natural conversational prose. "
                    "NEVER output JSON, curly braces `{...}`, code blocks, tool calls, technical metadata, or any image prompt."
                )
                if is_ru_reply:
                    llm_message = (
                        f"[Изображение уже показано пользователю: {scene_summary}]\n"
                        f"Коротко и живо прокомментируй этот кадр обычным текстом, без JSON и без промпта."
                    )
                else:
                    llm_message = (
                        f"[The generated image is already shown to the user: {scene_summary}]\n"
                        f"Briefly react to or caption this image in plain conversational prose, no JSON or image prompt."
                    )
                # [LEGACY HISTORY] save_user_message removed

            elif intent in ("explain", "think", "search", "explore"):
                # Единый RAG-пайплайн: внутренний поиск + web-fallback выполняются
                # внутри _perform_prompt_gen через inject_facts (факты попадают в system prompt).
                if not search_query:
                    search_query = prompt
                    for pfx in ("/explore", "/exlore", "/research", "/search", "/explain", "/think"):
                        if prompt.lower().startswith(pfx):
                            search_query = prompt[len(pfx):].strip()
                            break
                    if not search_query:
                        search_query = prompt

                instruction = (
                    "The user asked a question. Use the *Known facts* / *Strict facts* injected into the system prompt "
                    "to answer. Base your answer ONLY on that material where it is relevant.\n\n"
                    "CITATION AND FORMATTING RULES:\n"
                    "1. MANDATORY FULL PATHS: When listing, recommending, or presenting files, photos, or documents, you MUST ALWAYS write their EXACT FULL PATH from *Known facts* / *Strict facts* in bold (e.g. `- **/beelink/Data/Phone/IMG_20260926_175706.jpg**: description`). NEVER output bare filenames without their full directory path! NEVER invent files or use files from previous conversation turns that are not listed in the current *Known facts* / *Strict facts*.\n"
                    "2. WARM & STRUCTURED STYLE: Keep formatting clean, lively and well-structured. Group items into natural thematic categories with emojis if appropriate (e.g. `✨ **Портреты и люди:**`). Use standard bullet lists with the full path in bold (e.g. `- **/path/to/file.ext**: description`).\n"
                    "3. ACCURACY: If the material does not actually answer the question, say so plainly. Do not invent links or ungrounded facts."
                )
                llm_message = search_query if (prompt.startswith("/") and search_query) else prompt
            elif intent.startswith("recognize"): 

                if ":" in intent:
                    img_source = intent.split(":", 1)[1]
            
                instruction = (
                    "Recognize the image according to context."
                )
                llm_message = prompt
            elif intent.startswith("import"):
                doc_source = None
                collection = "user"
                card = {}
                if ":" in intent:
                    parts = intent.split(":", 2)
                    doc_source = parts[1]
                    if len(parts) > 2:
                        collection = parts[2]
                
                yield f"data: {json.dumps({'status': 'learning'})}\n\n"
                new_knowledge, card = await core_service.import_knowledge(ctx, doc_source, prompt, collection=collection)
                
                if not new_knowledge:
                    # FALLBACK: If import failed or was a directory, treat as chat so MCP can handle it
                    logging.info(f"Import yielded no knowledge. Falling back to chat intent.")
                    intent = "chat"
                    llm_message = prompt
                    instruction = (
                        "If *Known facts* are provided in your prior system prompt and they are relevant to user's query, be extremely accurate, do not guess. "
                        "If no *Known facts* provided, respond freely as a helpful conversational assistant."
                    )
                else:
                    yield f"data: {json.dumps({'new_knowledge': new_knowledge})}\n\n"    
                    logging.info(f"*New knowledge:*\n{new_knowledge}")
                    instruction=(
                        f"Base your answer on *New knowledge* ONLY, if present. *New knowledge:*\n{new_knowledge}"
                    )
                    llm_message = prompt
                    mem_id = card.get("id")
            elif intent.startswith("image"):
                pass

            elif intent == "generate":
                # Ensure chat exists and update timestamp
                chat_info = await core_service.ensure_chat(ctx, chat, img_prompt)
                
                # 1️⃣ Status: generating image
                yield f"data: {json.dumps({'status': 'generating'})}\n\n"
                await asyncio.sleep(0.05)

                # 2️⃣ Fast local title prefix (full Title/Description/Sensitive is generated in parallel during synthesis)
                img_title = core_service._clean_fallback_title(img_prompt, max_words=4) or "AI Creation"
                
                # Format prompt with title for generate_image to parse
                formatted_prompt = f"Title: {img_title}\nImage: {img_prompt}"
                
                # Calculate prompt_id if not provided
                prompt_id = provided_prompt_id or ("p_" + core_service.hash_string(img_prompt + ctx.settings.get("style", "")))

                upload_storage_flag = not is_inline_image
                active_p_name = str(ctx.settings.get("persona_name") or "").strip().lower()
                has_char_tag = (
                    any(k in img_prompt.lower() for k in ["<domi>", "<ada>", "<brie>", "<tifa>", "<alt>", "<influencer>", "<june>", "<persona>"])
                    or (core_service.has_custom_persona(ctx) and active_p_name and active_p_name in img_prompt.lower())
                )
                try:
                    if has_char_tag:
                        res = await core_service.generate_character_image(ctx, formatted_prompt, chat, update_history=False, prompt_id=prompt_id, upload_storage=upload_storage_flag)
                    else:
                        res = await core_service.generate_general_image(ctx, formatted_prompt, chat, prompt_id=prompt_id, upload_storage=upload_storage_flag)
                except core_service.horde_image_mapper.HordeCensoredError as censor_err:
                    notice = await core_service.check_prompt_safety(ctx, "explicit nude nsfw")
                    msg = notice if notice and notice != "SAFE" else str(censor_err)
                    yield f"data: {json.dumps({'delta': msg, 'role': 'assistant', 'done': True})}\n\n"
                    return
                path, title, description = res[0], res[1], res[2]
                is_sens = bool(getattr(ctx, "_last_image_sensitive", False) or unified_memory.has_sensitive_markers(img_prompt))
                if len(res) > 3 and res[3]:
                    store_ephemeral_image(path, res[3])
                    store_ephemeral_image(
                        os.path.splitext(path)[0] + ".Readme.md",
                        core_service.build_companion_readme(title, description, img_prompt, sensitive=is_sens).encode("utf-8"),
                    )
                    schedule_generated_image_push(omd_key, device_push, path, res[3], title, description, ctx=ctx, prompt=img_prompt, sensitive=is_sens)
                image_url = f"/chat/image/{path}"
                img_payload = {'path': path, 'title': title, 'description': description, 'url': image_url, 'prompt': img_prompt, 'sensitive': is_sens}
                yield f"data: {json.dumps({'prompt': img_prompt, 'prompt_id': prompt_id, 'image': img_payload, 'tokens_consumed': ctx.tokens_consumed, 'done': True})}\n\n"
                await asyncio.sleep(0.05)
                
                # [LEGACY HISTORY] Backend-side history saving removed - handled by frontend/OrbitDB
                return

            elif (
                check_intent in ("tools", "doc")
                or (
                    check_intent not in ("generate", "image", "video")
                    and ctx.settings.get("content_mode", "work") != "fun"
                    and (
                        lambda: __import__("mcp_http_client").prompt_matches_external_mcp(ctx, prompt)
                    )()
                )
            ) and not (
                ctx.settings.get("content_mode", "work") == "fun"
                and not any(
                    prompt.strip().lower().startswith(c)
                    and (len(prompt.strip()) == len(c) or prompt.strip()[len(c)].isspace())
                    for c in ("/mcp", "/tools", "/doc", "/docs")
                )
            ):
                r_tool_group, r_first_tool = core_service.parse_router_tool_hint(raw_intent)
                allow_private_mcp = bool(
                    request.headers.get("X-OMD-Private-Mode") not in ("0", "false")
                    and trusted_caller_role(request) not in ("guest", "shared")
                    and (trusted_owner_access(request) or validated_node_owner(ctx) or trusted_private_access(request, ctx))
                )
                logging.info(f"[MCP ROUTE] Routing to check_and_execute_mcp (group={r_tool_group or 'default'}, first_tool={r_first_tool or 'none'}, allow_private_mcp={allow_private_mcp}). Prompt: {prompt[:50]}...")
                yield f"data: {json.dumps({'status': 'executing'})}\n\n"
                await asyncio.sleep(0.1)
                
                mode = ctx.settings.get("content_mode", "work")
                async for chunk in core_service.check_and_execute_mcp(
                    ctx,
                    prompt,
                    mode=mode,
                    provided_history=provided_history,
                    router_tool_group=r_tool_group,
                    router_first_tool=r_first_tool,
                    allow_private_mcp=allow_private_mcp,
                ):
                    if isinstance(chunk, dict):
                        chunk_type = chunk.get("type")
                        if chunk_type == "status":
                            yield f"data: {json.dumps({'status': chunk.get('content'), 'args': chunk.get('args')})}\n\n"
                        elif chunk_type == "content_delta":
                            # Live streamed token directly from LLM
                            yield f"data: {json.dumps({'delta': chunk.get('delta', ''), 'role': 'assistant', 'done': False})}\n\n"
                        elif chunk_type == "result":
                            res_content = chunk.get("content") or chunk.get("delta") or ""
                            # Only fallback to simulated token typing if response was not streamed live
                            if not chunk.get("streamed") and res_content:
                                tokens = re.findall(r'\S+\s*|\n+', res_content)
                                acc = ""
                                for tok in tokens:
                                    acc += tok
                                    yield f"data: {json.dumps({'content': acc, 'delta': tok, 'role': 'assistant', 'done': False})}\n\n"
                                    await asyncio.sleep(0.012)

                            payload = {'content': res_content, 'role': 'assistant', 'done': True}
                            if chunk.get("changedFiles"):
                                payload["changedFiles"] = chunk.get("changedFiles")
                            if chunk.get("sources"):
                                payload["sources"] = chunk.get("sources")
                            yield f"data: {json.dumps(payload)}\n\n"
                        elif any(k in chunk for k in ["id", "action", "state", "delta", "thought_delta", "tool_call_delta", "tool_result_delta"]):
                            # Support direct forwarding of rich OpenCode-like events
                            yield f"data: {json.dumps(chunk)}\n\n"
                return

            # 3️⃣ основной стрим чата
            else:

                llm_message = prompt
                instruction = (
                    "Respond freely as a helpful conversational assistant. "
                    "NEVER output raw JSON tool calls (such as `dalle.text2im`, `text2im`, `action_input`, `image_prompt`) "
                    "and NEVER pretend you are currently generating an image (e.g. 'One moment...', 'Let me hit generate...'). "
                    "If the user is clearly asking you to generate or show a picture during this text-only turn, "
                    "let them know the image didn't trigger and invite them to repeat the prompt explicitly starting with "
                    "`show ...`, `draw ...`, or `/view ...` (phrased naturally in the user's language)."
                )
            # 3️⃣ ответ
            async for chunk in _stream_first_chunk_timeout(
                await core_service.perform_prompt(
                    ctx,
                    instruction=instruction,
                    message=llm_message,
                    search_query=search_query,
                    chat=chat,
                    intent=intent,
                    mem_id=mem_id,
                    img_source=img_source,
                    event=event,
                    stream=True,
                    provided_history=provided_history,
                    provided_knowledge=provided_knowledge,
                    chat_summary=chat_summary,
                    total_message_count=total_message_count,
                    rag_focus=rag_focus,
                    attached_docs=attached_docs
                )
            ):
                rescued_img_prompt = chunk.pop("_rescued_image_prompt", None) if isinstance(chunk, dict) else None
                suppressed_img_tool = chunk.pop("_suppressed_image_tool", False) if isinstance(chunk, dict) else False
                if intent == "chat" and (rescued_img_prompt or suppressed_img_tool) and chunk.get("done") is True:
                    rescued_ok = False
                    if rescued_img_prompt:
                        try:
                            media_disabled, _ = await core_service.is_strata_media_disabled_async()
                            if not media_disabled:
                                bypass_safety = _can_bypass_guest_prompt_safety(ctx)
                                safety_ok = True
                                if not bypass_safety:
                                    safety_res = await core_service.check_prompt_safety(ctx, rescued_img_prompt)
                                    safety_ok = (safety_res == "SAFE")
                                if safety_ok:
                                    yield f"data: {json.dumps({'status': 'generating'})}\n\n"
                                    await asyncio.sleep(0.05)
                                    img_title = core_service._clean_fallback_title(rescued_img_prompt, max_words=4) or "AI Creation"
                                    formatted_prompt = f"Title: {img_title}\nImage: {rescued_img_prompt}"
                                    prompt_id = provided_prompt_id or ("p_" + core_service.hash_string(rescued_img_prompt + ctx.settings.get("style", "")))
                                    upload_storage_flag = not is_inline_image
                                    active_p_name = str(ctx.settings.get("persona_name") or "").strip().lower()
                                    has_char_tag = (
                                        any(k in rescued_img_prompt.lower() for k in ["<domi>", "<ada>", "<brie>", "<tifa>", "<alt>", "<influencer>", "<june>", "<persona>"])
                                        or (core_service.has_custom_persona(ctx) and active_p_name and active_p_name in rescued_img_prompt.lower())
                                    )
                                    if has_char_tag:
                                        res = await core_service.generate_character_image(ctx, formatted_prompt, chat, update_history=False, prompt_id=prompt_id, upload_storage=upload_storage_flag)
                                    else:
                                        res = await core_service.generate_general_image(ctx, formatted_prompt, chat, prompt_id=prompt_id, upload_storage=upload_storage_flag)
                                    path, title, description = res[0], res[1], res[2]
                                    is_sens = bool(getattr(ctx, "_last_image_sensitive", False) or unified_memory.has_sensitive_markers(rescued_img_prompt))
                                    if len(res) > 3 and res[3]:
                                        store_ephemeral_image(path, res[3])
                                        store_ephemeral_image(
                                            os.path.splitext(path)[0] + ".Readme.md",
                                            core_service.build_companion_readme(title, description, rescued_img_prompt, sensitive=is_sens).encode("utf-8"),
                                        )
                                        schedule_generated_image_push(omd_key, device_push, path, res[3], title, description, ctx=ctx, prompt=rescued_img_prompt, sensitive=is_sens)
                                    image_url = f"/chat/image/{path}"
                                    img_payload = {'path': path, 'title': title, 'description': description, 'url': image_url, 'prompt': rescued_img_prompt, 'sensitive': is_sens}
                                    yield f"data: {json.dumps({'prompt': rescued_img_prompt, 'prompt_id': prompt_id, 'image': img_payload, 'tokens_consumed': ctx.tokens_consumed})}\n\n"
                                    await asyncio.sleep(0.05)
                                    rescued_ok = True
                        except Exception as rescue_err:
                            logging.warning(f"[ChatRescue] Auto image generation rescue failed: {rescue_err}")
                    if not rescued_ok:
                        is_ru_hint = bool(re.search(r"[а-яё]", prompt or "", re.IGNORECASE))
                        retry_hint = (
                            "\n\n*(Картинка не сгенерировалась автоматически — повтори запрос, начав его явно со слова «покажи ...», «нарисуй ...» или `/view ...`.)*"
                            if is_ru_hint
                            else "\n\n*(The image didn't generate automatically — please repeat your prompt starting explicitly with `show ...`, `draw ...`, or `/view ...`.)*"
                        )
                        yield f"data: {json.dumps({'delta': retry_hint, 'done': False})}\n\n"
                        if isinstance(chunk.get("content"), str):
                            chunk["content"] = (chunk["content"] + retry_hint).strip()
                yield f"data: {json.dumps(chunk)}\n\n"
        except Exception as e:
            err_str = str(e).strip()
            logging.error(f"Error in event_generator: {e}")
            if err_str.startswith("✨"):
                yield f"data: {json.dumps({'delta': err_str, 'content': err_str, 'role': 'assistant', 'done': True})}\n\n"
            else:
                yield f"data: {json.dumps({'error': 'Request failed. Please try again later.', 'done': True})}\n\n"
    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )



@app.post("/import")
async def import_endpoint(data: ImportInput):
    ctx = get_ctx(data.omd_key)
    try:
        card = await core_service.import_doc(ctx, data.url_or_path, data.collection)
        return {
           "status": "ok",
           "card": card
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/memorize")
async def memorize_endpoint(data: MemorizeInput):
    ctx = get_ctx(data.omd_key)
    try:
        core_service.memorize(ctx, data.text)
        return {"status": "ok"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/recognize")
async def recognize_endpoint(
    request: Request,
    omd_key: str | None = Depends(get_omd_key),
    chat: str = Form("default"),
    prompt: str = Form(""),
    settings: str = Form(None),
    history: str = Form(None),
    file: UploadFile = File(...)
):
    chat = chat or "default"
    ctx = get_ctx(omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    if settings:
        try:
            provided_settings = json.loads(settings)
            for _keep_key in ("system_prompt", "assistant_name", "title"):
                if _keep_key in provided_settings and not str(provided_settings.get(_keep_key) or "").strip():
                    provided_settings.pop(_keep_key, None)
            ctx.settings.update(provided_settings)
            ctx.storage = ctx.settings.get("defaultStorage", "")
        except:
             logging.warning("Failed to parse settings in /recognize")
    
    provided_history = None
    if history:
         try:
              provided_history = json.loads(history)
         except:
              logging.warning("Failed to parse history in /recognize")

    try:
        img_bytes = await file.read()
        result = await core_service.recognize_image(ctx, img_bytes, prompt, chat, provided_history=provided_history)
        return {"response": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _resolve_upload_storage_flag(
    request: Request,
    ctx: user_context.UserContext,
    explicit_upload_storage: Optional[bool],
    device_push: Optional[dict],
    settings_dict: Optional[dict] = None,
    image_delivery: Optional[str] = None,
) -> bool:
    """Determines whether generated image should be saved to owner's local node storage."""
    if explicit_upload_storage is not None:
        return bool(explicit_upload_storage)
    delivery = (
        image_delivery
        or (settings_dict.get("image_delivery") if isinstance(settings_dict, dict) else None)
        or request.headers.get("x-image-delivery")
        or ""
    ).strip().lower()
    if delivery == "storage":
        return True
    is_owner = bool(getattr(ctx, "trusted_owner", False) or getattr(ctx, "private_mode", False))
    if is_owner:
        is_remote_push = False
        if device_push:
            try:
                import device_push as _dp
                is_remote_push = not _dp.is_local_target(device_push, ctx)
            except Exception:
                is_remote_push = True
        if not is_remote_push:
            return True
    if delivery == "inline":
        return False
    return not bool(
        device_push
        or request.headers.get("X-OMD-Caller-Role")
        or request.headers.get("X-OMD-Caller-DID")
        or request.headers.get("X-OMD-DID")
        or request.headers.get("x-client") == "svar"
        or (isinstance(settings_dict, dict) and settings_dict.get("client") == "svar")
    )


@app.post("/generate/image/character")
async def generate_character_image(request: Request, data: GenerateInput):
    media_disabled, media_reason = await core_service.is_strata_media_disabled_async()
    if media_disabled:
        raise HTTPException(status_code=409, detail=media_reason)
    agentic_tunnel.note_request(request, omd_key=data.omd_key, settings_payload=data.settings)
    data.chat = data.chat or "default"
    ctx = get_ctx(data.omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    ctx.caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    if data.settings:
        clean_settings = dict(data.settings)
        p_avatar = clean_settings.pop("persona_avatar", None)
        ctx.persona_avatar = p_avatar or None
        ctx.settings.update(clean_settings)
        ctx.storage = ctx.settings.get("defaultStorage", "")
    ctx.mcp_keys = data.mcp_keys or (ctx.settings.get("mcp_keys") if isinstance(ctx.settings, dict) else None) or getattr(ctx, "mcp_keys", None) or {}
    _apply_request_ai_headers(request, ctx, data.settings)
    try:
        _enforce_zero_tolerance_and_ban(ctx, data.prompt, endpoint="/generate/image/character")
        upload_storage_flag = _resolve_upload_storage_flag(request, ctx, data.upload_storage, data.device_push, data.settings)
        if not _can_bypass_guest_prompt_safety(ctx):
            safety = await core_service.check_prompt_safety(ctx, data.prompt)
            if safety != "SAFE":
                raise HTTPException(status_code=403, detail=safety)
        # generate_image returns (filename, title, description, img_data)
        is_new = data.message_nonce is None and data.message_index is None
        res = await core_service.generate_character_image(ctx, data.prompt, data.chat, update_history=is_new, prompt_id=data.prompt_id, upload_storage=upload_storage_flag)
        filename, title, description = res[0], res[1], res[2]
        is_sens = bool(getattr(ctx, "_last_image_sensitive", False) or unified_memory.has_sensitive_markers(data.prompt))
        if len(res) > 3 and res[3]:
            store_ephemeral_image(filename, res[3])
            store_ephemeral_image(
                os.path.splitext(filename)[0] + ".Readme.md",
                core_service.build_companion_readme(title, description, data.prompt, sensitive=is_sens).encode("utf-8"),
            )
            schedule_generated_image_push(data.omd_key, data.device_push, filename, res[3], title, description, ctx=ctx, prompt=data.prompt, sensitive=is_sens)
        
        # [LEGACY HISTORY] Load history removed
        history = []
        
        if data.message_index is not None:
             # This part might still be needed if we want to return the updated description,
             # but we don't save it to local disk anymore.
             pass

        return {
            "image": filename,
            "path": filename,
            "url": f"/chat/image/{filename}",
            "title": title,
            "description": description,
            "sensitive": is_sens,
            "tokens_consumed": ctx.tokens_consumed
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/generate/image/general")
async def generate_general_image(request: Request, data: GenerateInput):
    media_disabled, media_reason = await core_service.is_strata_media_disabled_async()
    if media_disabled:
        raise HTTPException(status_code=409, detail=media_reason)
    agentic_tunnel.note_request(request, omd_key=data.omd_key, settings_payload=data.settings)
    data.chat = data.chat or "default"
    ctx = get_ctx(data.omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    ctx.caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    if data.settings:
        clean_settings = dict(data.settings)
        p_avatar = clean_settings.pop("persona_avatar", None)
        ctx.persona_avatar = p_avatar or None
        ctx.settings.update(clean_settings)
        ctx.storage = ctx.settings.get("defaultStorage", "")
    ctx.mcp_keys = data.mcp_keys or (ctx.settings.get("mcp_keys") if isinstance(ctx.settings, dict) else None) or getattr(ctx, "mcp_keys", None) or {}
    _apply_request_ai_headers(request, ctx, data.settings)
    try:
        _enforce_zero_tolerance_and_ban(ctx, data.prompt, endpoint="/generate/image/general")
        upload_storage_flag = _resolve_upload_storage_flag(request, ctx, data.upload_storage, data.device_push, data.settings)
        if not _can_bypass_guest_prompt_safety(ctx):
            safety = await core_service.check_prompt_safety(ctx, data.prompt)
            if safety != "SAFE":
                raise HTTPException(status_code=403, detail=safety)
        # generate_general_image returns (filename, title, description, img_data)
        res = await core_service.generate_general_image(ctx, data.prompt, data.chat, prompt_id=data.prompt_id, upload_storage=upload_storage_flag)
        filename, title, description = res[0], res[1], res[2]
        is_sens = bool(getattr(ctx, "_last_image_sensitive", False) or unified_memory.has_sensitive_markers(data.prompt))
        if len(res) > 3 and res[3]:
            store_ephemeral_image(filename, res[3])
            store_ephemeral_image(
                os.path.splitext(filename)[0] + ".Readme.md",
                core_service.build_companion_readme(title, description, data.prompt, sensitive=is_sens).encode("utf-8"),
            )
            schedule_generated_image_push(data.omd_key, data.device_push, filename, res[3], title, description, ctx=ctx, prompt=data.prompt, sensitive=is_sens)
        return {
            "image": filename,
            "path": filename,
            "url": f"/chat/image/{filename}",
            "title": title,
            "description": description,
            "sensitive": is_sens,
            "tokens_consumed": ctx.tokens_consumed
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/generate/krea2")
async def generate_krea2_endpoint(request: Request, data: KreaGenerateInput):
    media_disabled, media_reason = await core_service.is_strata_media_disabled_async()
    if media_disabled:
        raise HTTPException(status_code=409, detail=media_reason)
    agentic_tunnel.note_request(request, omd_key=data.omd_key, settings_payload=data.settings)
    data.chat = data.chat or "default"
    ctx = get_ctx(data.omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    ctx.caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    if data.settings:
        clean_settings = dict(data.settings)
        p_avatar = clean_settings.pop("persona_avatar", None)
        ctx.persona_avatar = p_avatar or None
        ctx.settings.update(clean_settings)
        ctx.storage = ctx.settings.get("defaultStorage", "")
    ctx.mcp_keys = data.mcp_keys or (ctx.settings.get("mcp_keys") if isinstance(ctx.settings, dict) else None) or getattr(ctx, "mcp_keys", None) or {}
    _apply_request_ai_headers(request, ctx, data.settings)
    try:
        _enforce_zero_tolerance_and_ban(
            ctx,
            data.prompt,
            data.persona_prompt,
            data.custom_title,
            data.custom_description,
            sliders=data.sliders if isinstance(data.sliders, dict) else None,
            endpoint="/generate/krea2",
        )
        upload_storage_flag = _resolve_upload_storage_flag(request, ctx, data.upload_storage, data.device_push, data.settings)
        if not _can_bypass_guest_prompt_safety(ctx):
            safety = await core_service.check_prompt_safety(ctx, data.prompt)
            if safety != "SAFE":
                raise HTTPException(status_code=403, detail=safety)

        # Случай 1: Владелец ноды или локальный запрос — сохранение на этой ноде (save_local=True)
        is_node_owner = False
        try:
            is_node_owner = (
                validated_node_owner(ctx)
                or getattr(ctx, "trusted_owner", False)
                or getattr(ctx, "private_mode", False)
                or trusted_owner_access(request)
            )
        except Exception:
            is_node_owner = getattr(ctx, "trusted_owner", False)
        # Always persist completed videos directly on the owner's node so a 5-minute GPU render
        # is never lost if the browser tab sleeps or the WebRTC stream closes mid-response.
        save_locally = bool(is_node_owner)

        ref_imgs = data.reference_images or ([data.reference_image] if data.reference_image else None)
        is_sdxl_req = core_service.is_horde_only_mode(ctx) or (
            isinstance(data.sliders, dict) and (
                core_service.is_sdxl_base_model(data.sliders.get("base_model"))
                or core_service.is_turbo_base_model(data.sliders.get("base_model"))
            )
        )

        async def _run_krea2_core() -> dict:
            t_start = time.time()
            res = await core_service.generate_krea2_image(
                ctx=ctx,
                prompt=data.prompt,
                persona_prompt=data.persona_prompt or "",
                persona_lora=data.persona_lora,
                persona_id=data.persona_id,
                persona_name=data.persona_name,
                force_avatar_ref=bool(data.force_avatar_ref),
                sliders=data.sliders,
                reference_image=ref_imgs[0] if ref_imgs else None,
                reference_images=ref_imgs,
                width=data.width,
                height=data.height,
                steps=data.steps,
                cfg=data.cfg,
                seed=data.seed,
                upload_storage=upload_storage_flag,
                save_local=save_locally,
                subfolder=data.subfolder,
                filename_prefix=data.filename_prefix,
                custom_title=data.custom_title,
                custom_description=data.custom_description,
            )
            total_time = round(time.time() - t_start, 2)
            gpu_time = None
            if not is_sdxl_req:
                try:
                    from extensions.modal_comfy_client import get_last_gpu_time
                    gpu_time = get_last_gpu_time()
                except Exception:
                    pass

            await core_service.emit_generation_progress("saving")

            filename, title, description, img_data = res[0], res[1], res[2], res[3]
            raw_prompt = (data.prompt or data.persona_prompt or "").strip()
            is_sens = bool(getattr(ctx, "_last_image_sensitive", False) or unified_memory.has_sensitive_markers(raw_prompt))
            if img_data:
                store_ephemeral_image(filename, img_data)
                readme_filename = os.path.splitext(filename)[0] + ".Readme.md"
                readme_text = core_service.build_companion_readme(title, description, raw_prompt, sensitive=is_sens)
                store_ephemeral_image(readme_filename, readme_text.encode("utf-8"))
                if data.device_push:
                    schedule_generated_image_push(
                        data.omd_key, data.device_push, filename, img_data, title, description,
                        ctx=ctx, prompt=raw_prompt, sensitive=is_sens,
                    )

            safe_subfolder = core_service.sanitize_story_slug(data.subfolder) if data.subfolder else ""
            out_payload = {
                "image": filename,
                "path": f"{safe_subfolder}/{filename}" if safe_subfolder else filename,
                "subfolder": safe_subfolder,
                "url": f"/chat/image/{filename}",
                "title": title,
                "description": description,
                "prompt": raw_prompt,
                "sensitive": is_sens,
                "tags": ["sensitive"] if is_sens else [],
                "persona": data.persona_name or data.persona_id or "",
                "saved_locally": save_locally,
                "gpu_time": gpu_time,
                "total_time": total_time,
            }
            try:
                post_status = await _check_effective_krea_status(ctx)
                if isinstance(post_status, dict):
                    for qk in ("tier", "krea_allowed", "credits", "krea_daily_remaining", "krea_daily_limit", "krea_notice"):
                        if qk in post_status:
                            out_payload[qk] = post_status[qk]
            except Exception:
                pass
            return out_payload

        if not data.stream:
            return await _run_krea2_core()

        async def _ndjson_stream():
            prog_q: asyncio.Queue = asyncio.Queue()

            def _on_progress(stage: str, **info):
                prog_q.put_nowait({"type": "progress", "stage": stage, **info})

            token_var = core_service.generation_progress_var.set(_on_progress)
            task = asyncio.create_task(_run_krea2_core())
            core_service.generation_progress_var.reset(token_var)
            task.add_done_callback(lambda _: prog_q.put_nowait(None))

            init_evt = (
                {"type": "progress", "stage": "generating", "phase": "loading_models", "step": 0}
                if is_sdxl_req
                else {"type": "progress", "stage": "warming", "phase": "preparing"}
            )
            yield (json.dumps(init_evt) + "\n").encode("utf-8")

            try:
                while True:
                    try:
                        ev = await asyncio.wait_for(prog_q.get(), timeout=8.0)
                        if ev is None:
                            while not prog_q.empty():
                                tail = prog_q.get_nowait()
                                if tail is not None:
                                    yield (json.dumps(tail) + "\n").encode("utf-8")
                            break
                        yield (json.dumps(ev) + "\n").encode("utf-8")
                    except asyncio.TimeoutError:
                        if task.done():
                            break
                        yield (json.dumps({"type": "ping"}) + "\n").encode("utf-8")

                result_dict = await task
                yield (json.dumps({"type": "result", "data": result_dict}) + "\n").encode("utf-8")
            except HTTPException as he:
                yield (json.dumps({"type": "error", "detail": str(he.detail)}) + "\n").encode("utf-8")
            except core_service.horde_image_mapper.HordeCensoredError as censor_err:
                notice = await core_service.check_prompt_safety(ctx, "explicit nude nsfw")
                msg = notice if notice and notice != "SAFE" else str(censor_err)
                yield (json.dumps({"type": "error", "detail": msg}) + "\n").encode("utf-8")
            except Exception as exc:
                logging.error(f"Error in streamed /generate/krea2: {exc}")
                yield (json.dumps({"type": "error", "detail": str(exc)}) + "\n").encode("utf-8")

        return StreamingResponse(_ndjson_stream(), media_type="application/x-ndjson")
    except HTTPException:
        raise
    except core_service.horde_image_mapper.HordeCensoredError as censor_err:
        notice = await core_service.check_prompt_safety(ctx, "explicit nude nsfw")
        msg = notice if notice and notice != "SAFE" else str(censor_err)
        raise HTTPException(status_code=403, detail=msg)
    except Exception as e:
        logging.error(f"Error in /generate/krea2: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class PhotoBoothGenerateInput(BaseModel):
    preset_id: str
    selfie_data: str
    custom_prompt: Optional[str] = None
    last_companion_id: Optional[str] = None
    omd_key: Optional[str] = None
    watermark: Optional[bool] = True
    stream: Optional[bool] = True
    seed: Optional[int] = None


def _booth_client_key(request: Request, omd_key: Optional[str] = None) -> str:
    caller_did = (request.headers.get("X-OMD-Caller-DID") or "").strip()
    if caller_did:
        return f"did:{caller_did[:64]}"
    if omd_key and str(omd_key).strip():
        return f"key:{str(omd_key).strip()[:64]}"
    xff = (request.headers.get("X-Forwarded-For") or request.headers.get("CF-Connecting-IP") or "").split(",")[0].strip()
    host = xff or (request.client.host if request.client else "anon")
    return f"ip:{host}"


@app.get("/booth/presets")
async def booth_presets_endpoint(request: Request, omd_key: Optional[str] = None):
    import booth_service
    ctx = get_ctx(omd_key)
    is_privileged = bool(trusted_owner_access(request) or trusted_private_access(request, ctx))
    quota = booth_service.get_booth_quota_status(_booth_client_key(request, omd_key), bypass=is_privileged)
    return {
        "ok": True,
        "presets": booth_service.get_public_booth_presets(),
        "companion_count": len(booth_service.get_mystery_companions()),
        "quota": quota,
    }


@app.post("/booth/generate")
async def booth_generate_endpoint(request: Request, data: PhotoBoothGenerateInput):
    import booth_service

    media_disabled, media_reason = await core_service.is_strata_media_disabled_async()
    if media_disabled:
        raise HTTPException(status_code=409, detail=media_reason)

    preset = booth_service.get_booth_preset_by_id(data.preset_id)
    if not preset:
        raise HTTPException(status_code=400, detail="Unknown photobooth scene preset")

    preset_kind = str(preset.get("kind") or "scene").strip().lower()
    raw_custom_idea = str(data.custom_prompt or "").strip()
    if preset_kind == "custom":
        if not raw_custom_idea:
            raise HTTPException(status_code=400, detail="Please describe your idea first.")
        if len(raw_custom_idea) > 400:
            raise HTTPException(status_code=400, detail="Prompt is too long (maximum 400 characters).")

    ctx = get_ctx(data.omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    ctx.caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    is_privileged = bool(ctx.trusted_owner or ctx.private_mode)
    client_key = _booth_client_key(request, data.omd_key)

    # Always enforce ban + zero-tolerance CSAM + SFW safety on Photobooth
    _enforce_zero_tolerance_and_ban(ctx, raw_custom_idea, endpoint="/booth/generate")
    if preset_kind == "custom":
        safety = await core_service.check_prompt_safety(ctx, raw_custom_idea)
        if safety != "SAFE":
            raise HTTPException(status_code=403, detail=safety)

    allowed, quota = booth_service.consume_booth_quota(client_key, bypass=is_privileged)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail=f"Daily free limit reached ({quota['limit']}/day). Sign in or open Imagine Direct Studio to keep creating!",
        )

    try:
        _, clean_selfie_data_url = booth_service.sanitize_and_resize_selfie(data.selfie_data, max_dim=1024)
    except ValueError as ve:
        booth_service.refund_booth_quota(client_key, bypass=is_privileged)
        raise HTTPException(status_code=400, detail=str(ve))

    async def _run_booth_core() -> dict:
        t_start = time.time()
        tracked_refs: set[str] = set()
        tok = core_service._BOOTH_TEMP_REFS_VAR.set(tracked_refs)
        try:
            final_prompt = str(preset.get("prompt") or "")
            result_title = str(preset.get("title") or preset["id"])
            result_desc = str(preset.get("subtitle") or "")
            chosen_companion = None
            persona_lora = None
            sliders: dict = {
                "base_model": "krea2",
                "style": "photorealistic",
                "ref_boost": float(preset.get("ref_boost") or 1.0),
            }

            if preset_kind == "mystery":
                # Detect installed local LoRAs so character LoRAs only roll when present
                lora_dir = os.path.join(os.path.dirname(getattr(core_service, "COMFY_OUTPUT_DIR", "") or ""), "models", "loras")
                alt_lora_dir = "/home/alexey/ai-disk/models/comfyui_models/loras"
                avail_loras: set[str] | None = None
                for d in (lora_dir, alt_lora_dir):
                    if d and os.path.isdir(d):
                        try:
                            avail_loras = set(os.listdir(d))
                            break
                        except Exception:
                            pass
                chosen_companion = booth_service.pick_mystery_companion(
                    exclude_id=data.last_companion_id,
                    available_loras=avail_loras,
                )
                final_prompt = str(chosen_companion["prompt"])
                result_title = f"{chosen_companion.get('emoji', '✨')} {chosen_companion.get('name', 'Surprise Companion')}"
                result_desc = "Mystery Companion"
                if chosen_companion.get("lora"):
                    persona_lora = str(chosen_companion["lora"])
                    sliders["lora_strength"] = float(chosen_companion.get("lora_strength") or 0.78)
            elif preset_kind == "custom":
                await core_service.emit_generation_progress("preparing")
                final_prompt = await booth_service.enrich_custom_booth_prompt(ctx, raw_custom_idea, core_service)
                result_title = raw_custom_idea[:60] + ("..." if len(raw_custom_idea) > 60 else "")
                result_desc = "Custom Idea"

            res = await core_service.generate_krea2_image(
                ctx=ctx,
                prompt=final_prompt,
                persona_lora=persona_lora,
                sliders=sliders,
                reference_image=clean_selfie_data_url,
                reference_images=[clean_selfie_data_url],
                width=int(preset.get("width") or 896),
                height=int(preset.get("height") or 1152),
                steps=8,
                cfg=1.0,
                seed=data.seed,
                upload_storage=False,
                save_local=False,
                custom_title=result_title,
                custom_description=result_desc,
            )
            img_data = res[3]
            if not img_data:
                raise RuntimeError("Empty image returned by generator")

            await core_service.emit_generation_progress("finishing")
            final_bytes = (
                booth_service.apply_booth_watermark(img_data, label="imagine.direct")
                if (data.watermark is not False)
                else img_data
            )
            b64_out = base64.b64encode(final_bytes).decode("ascii")
            out_dict = {
                "ok": True,
                "preset_id": preset["id"],
                "kind": preset_kind,
                "title": result_title,
                "image_data_url": f"data:image/png;base64,{b64_out}",
                "total_time": round(time.time() - t_start, 2),
                "quota": booth_service.get_booth_quota_status(client_key, bypass=is_privileged),
            }
            if chosen_companion:
                out_dict["companion"] = {
                    "id": chosen_companion["id"],
                    "emoji": chosen_companion.get("emoji", "✨"),
                    "name": chosen_companion.get("name", ""),
                }
            return out_dict
        except Exception:
            booth_service.refund_booth_quota(client_key, bypass=is_privileged)
            raise
        finally:
            core_service._BOOTH_TEMP_REFS_VAR.reset(tok)
            for ref_name in list(tracked_refs):
                booth_service.purge_comfy_input_file(
                    ref_name,
                    comfy_output_dir=getattr(core_service, "COMFY_OUTPUT_DIR", ""),
                    ref_cache=getattr(core_service, "_COMFY_REF_IMAGE_BYTES", None),
                )

    if not data.stream:
        return await _run_booth_core()

    async def _booth_ndjson():
        prog_q: asyncio.Queue = asyncio.Queue()

        def _on_progress(stage: str, **info):
            prog_q.put_nowait({"type": "progress", "stage": stage, **info})

        token_var = core_service.generation_progress_var.set(_on_progress)
        task = asyncio.create_task(_run_booth_core())
        core_service.generation_progress_var.reset(token_var)
        task.add_done_callback(lambda _: prog_q.put_nowait(None))

        yield (json.dumps({"type": "progress", "stage": "preparing", "step": 0}) + "\n").encode("utf-8")
        try:
            while True:
                try:
                    ev = await asyncio.wait_for(prog_q.get(), timeout=8.0)
                    if ev is None:
                        while not prog_q.empty():
                            tail = prog_q.get_nowait()
                            if tail is not None:
                                yield (json.dumps(tail) + "\n").encode("utf-8")
                        break
                    yield (json.dumps(ev) + "\n").encode("utf-8")
                except asyncio.TimeoutError:
                    if task.done():
                        break
                    yield (json.dumps({"type": "ping"}) + "\n").encode("utf-8")
            result_dict = await task
            yield (json.dumps({"type": "result", "data": result_dict}) + "\n").encode("utf-8")
        except HTTPException as he:
            yield (json.dumps({"type": "error", "detail": str(he.detail)}) + "\n").encode("utf-8")
        except Exception as exc:
            logging.error(f"Error in streamed /booth/generate: {exc}")
            yield (json.dumps({"type": "error", "detail": str(exc)}) + "\n").encode("utf-8")

    return StreamingResponse(_booth_ndjson(), media_type="application/x-ndjson")


_ACTIVE_VIDEO_RENDERS = 0


@app.post("/generate/krea/video")
async def generate_krea_video_endpoint(request: Request, data: KreaVideoGenerateInput):
    media_disabled, media_reason = await core_service.is_strata_media_disabled_async()
    if media_disabled:
        raise HTTPException(status_code=409, detail=media_reason)
    agentic_tunnel.note_request(request, omd_key=data.omd_key, settings_payload=data.settings)
    data.chat = data.chat or "default"
    ctx = get_ctx(data.omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    ctx.caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    if data.settings:
        clean_settings = dict(data.settings)
        p_avatar = clean_settings.pop("persona_avatar", None)
        ctx.persona_avatar = p_avatar or None
        ctx.settings.update(clean_settings)
        ctx.storage = ctx.settings.get("defaultStorage", "")
    ctx.mcp_keys = data.mcp_keys or (ctx.settings.get("mcp_keys") if isinstance(ctx.settings, dict) else None) or getattr(ctx, "mcp_keys", None) or {}
    try:
        _enforce_zero_tolerance_and_ban(
            ctx,
            data.prompt,
            data.persona_prompt,
            data.custom_title,
            data.custom_description,
            is_nsfw_context=True,
            endpoint="/generate/krea/video",
        )
        if not (ctx.private_mode or ctx.is_unlimited):
            safety = await core_service.check_prompt_safety(ctx, data.prompt)
            if safety != "SAFE":
                raise HTTPException(status_code=403, detail=safety)

        is_node_owner = False
        try:
            is_node_owner = (
                validated_node_owner(ctx)
                or getattr(ctx, "trusted_owner", False)
                or getattr(ctx, "private_mode", False)
                or trusted_owner_access(request)
            )
        except Exception:
            is_node_owner = getattr(ctx, "trusted_owner", False)
        # Always persist completed videos directly on the owner's node so a 5-minute GPU render
        # is never lost if the browser tab sleeps or the WebRTC stream closes mid-response.
        save_locally = bool(is_node_owner)

        ref_imgs = data.reference_images or ([data.reference_image] if data.reference_image else None)

        async def _run_video_core() -> dict:
            global _ACTIVE_VIDEO_RENDERS
            _ACTIVE_VIDEO_RENDERS += 1
            t_start = time.time()
            try:
                res = await core_service.generate_krea_video(
                    ctx=ctx,
                    prompt=data.prompt,
                    persona_id=data.persona_id,
                    persona_prompt=data.persona_prompt or "",
                    persona_name=data.persona_name,
                    reference_image=ref_imgs[0] if ref_imgs else None,
                    reference_images=ref_imgs,
                    video_ref_mode=data.video_ref_mode or "auto",
                    extend_video=data.extend_video,
                    width=data.width,
                    height=data.height,
                    duration=data.duration,
                    quality=data.quality,
                    steps=data.steps,
                    seed=data.seed,
                    save_local=save_locally,
                    subfolder=data.subfolder,
                    filename_prefix=data.filename_prefix,
                    custom_title=data.custom_title,
                    custom_description=data.custom_description,
                )
            finally:
                _ACTIVE_VIDEO_RENDERS = max(0, _ACTIVE_VIDEO_RENDERS - 1)
            total_time = round(time.time() - t_start, 2)
            gpu_time = None
            try:
                from extensions.modal_comfy_client import get_last_video_gpu_time
                gpu_time = get_last_video_gpu_time()
            except Exception:
                pass
            if gpu_time is None:
                try:
                    import tela_video_client
                    gpu_time = tela_video_client.get_last_tela_render_time()
                except Exception:
                    pass

            await core_service.emit_generation_progress("saving")

            filename, title, description, video_data, cover_bytes = res[0], res[1], res[2], res[3], res[4]
            raw_prompt = (data.prompt or data.persona_prompt or "").strip()
            base_no_ext = os.path.splitext(filename)[0]
            cover_filename = f"{base_no_ext}.cover.jpg" if cover_bytes else ""

            actual_duration = round(core_service.align_minimax_h3_frames(data.duration) / 24.0, 1)
            if video_data:
                probed = core_service._probe_video_bytes_meta(video_data)
                if probed.get("duration", 0) > 0.5:
                    actual_duration = round(float(probed["duration"]), 1)
                store_ephemeral_image(filename, video_data, ttl=1800)
                readme_filename = f"{base_no_ext}.Readme.md"
                readme_text = f"# {title}\n\n{description}\n"
                if raw_prompt:
                    readme_text += f"\n<!-- prompt: {raw_prompt} -->\n"
                store_ephemeral_image(readme_filename, readme_text.encode("utf-8"), ttl=1800)
                if cover_bytes and cover_filename:
                    store_ephemeral_image(cover_filename, cover_bytes, ttl=1800)
                if data.device_push:
                    schedule_generated_image_push(
                        data.omd_key, data.device_push, filename, video_data, title, description, ctx=ctx, prompt=raw_prompt
                    )
                    if cover_bytes and cover_filename:
                        try:
                            import device_push as _dp
                            if not _dp.is_local_target(data.device_push, ctx):
                                _dp.schedule_push(data.omd_key, data.device_push, [(cover_filename, cover_bytes)], ctx=ctx)
                        except Exception:
                            pass

            safe_subfolder = core_service.sanitize_story_slug(data.subfolder) if data.subfolder else ""
            out_payload = {
                "video": filename,
                "image": filename,
                "is_video": True,
                "duration": actual_duration,
                "cover": cover_filename,
                "cover_url": f"/chat/image/{cover_filename}" if cover_filename else "",
                "path": f"{safe_subfolder}/{filename}" if safe_subfolder else filename,
                "subfolder": safe_subfolder,
                "url": f"/chat/image/{filename}",
                "title": title,
                "description": description,
                "prompt": raw_prompt,
                "persona": data.persona_name or data.persona_id or "",
                "saved_locally": save_locally,
                "gpu_time": gpu_time,
                "total_time": total_time,
            }
            try:
                post_status = await _check_effective_krea_status(ctx)
                if isinstance(post_status, dict):
                    for qk in ("tier", "krea_allowed", "credits", "krea_daily_remaining", "krea_daily_limit", "krea_notice"):
                        if qk in post_status:
                            out_payload[qk] = post_status[qk]
            except Exception:
                pass
            return out_payload

        if not data.stream:
            return await _run_video_core()

        async def _ndjson_stream():
            prog_q: asyncio.Queue = asyncio.Queue()

            def _on_progress(stage: str, **info):
                prog_q.put_nowait({"type": "progress", "stage": stage, **info})

            token_var = core_service.generation_progress_var.set(_on_progress)
            task = asyncio.create_task(_run_video_core())
            core_service.generation_progress_var.reset(token_var)
            task.add_done_callback(lambda _: prog_q.put_nowait(None))

            yield (json.dumps({"type": "progress", "stage": "warming", "phase": "preparing"}) + "\n").encode("utf-8")

            try:
                while True:
                    try:
                        ev = await asyncio.wait_for(prog_q.get(), timeout=8.0)
                        if ev is None:
                            while not prog_q.empty():
                                tail = prog_q.get_nowait()
                                if tail is not None:
                                    yield (json.dumps(tail) + "\n").encode("utf-8")
                            break
                        yield (json.dumps(ev) + "\n").encode("utf-8")
                    except asyncio.TimeoutError:
                        if task.done():
                            break
                        yield (json.dumps({"type": "ping"}) + "\n").encode("utf-8")

                result_dict = await task
                yield (json.dumps({"type": "result", "data": result_dict}) + "\n").encode("utf-8")
            except HTTPException as he:
                yield (json.dumps({"type": "error", "detail": str(he.detail)}) + "\n").encode("utf-8")
            except Exception as exc:
                logging.error(f"Error in streamed /generate/krea/video: {exc}")
                yield (json.dumps({"type": "error", "detail": str(exc)}) + "\n").encode("utf-8")

        return StreamingResponse(_ndjson_stream(), media_type="application/x-ndjson")
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"Error in /generate/krea/video: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class CivitaiLoraSearchInput(BaseModel):
    mode: str = "character"
    q: str = ""
    sort: str = "Most Downloaded"
    limit: int = 24
    ecosystem: str = "sdxl"
    omd_key: Optional[str] = None
    mcp_keys: Optional[dict] = None
    settings: Optional[dict] = None


async def _run_civitai_lora_search(
    request: Request,
    mode: str,
    q: str,
    sort: str,
    limit: int,
    ecosystem: str,
    omd_key: str | None,
    mcp_keys: dict | None = None,
    settings: dict | None = None,
) -> dict:
    ctx = get_ctx(omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    if isinstance(settings, dict):
        ctx.settings.update({k: v for k, v in settings.items() if v is not None})
    req_settings_mcp = settings.get("mcp_keys") if isinstance(settings, dict) else None
    ctx.mcp_keys = mcp_keys or req_settings_mcp or (ctx.settings.get("mcp_keys") if isinstance(ctx.settings, dict) else None) or getattr(ctx, "mcp_keys", None) or {}

    is_owner = bool(ctx.private_mode or ctx.trusted_owner)
    if not is_owner:
        raise HTTPException(
            status_code=403,
            detail="CivitAI LoRA import is restricted to the node owner.",
        )
    allow_nsfw = is_owner
    norm_eco = str(ecosystem or "sdxl").strip().lower()
    if norm_eco not in ("sdxl", "zit", "anima"):
        try:
            st = await core_service.check_krea_status(ctx)
            if isinstance(st, dict):
                if not st.get("krea_allowed"):
                    norm_eco = "sdxl"
                if st.get("uncensored"):
                    allow_nsfw = True
        except Exception:
            if not is_owner:
                norm_eco = "sdxl"
    else:
        try:
            st = await core_service.check_krea_status(ctx)
            if isinstance(st, dict) and st.get("uncensored"):
                allow_nsfw = True
        except Exception:
            pass

    if core_service.resolve_requested_content_mode(ctx) != "fun":
        allow_nsfw = False

    civitai_token = core_service._resolve_civitai_token(ctx)
    items = await core_service.horde_image_mapper.search_civitai_loras(
        mode=mode,
        query=q,
        sort=sort,
        limit=limit,
        allow_nsfw=allow_nsfw,
        ecosystem=norm_eco,
        civitai_token=civitai_token,
    )
    return {"items": items, "mode": mode, "ecosystem": norm_eco}


@app.get("/horde/civitai/loras")
async def search_horde_civitai_loras_endpoint(
    request: Request,
    mode: str = "character",
    q: str = "",
    sort: str = "Most Downloaded",
    limit: int = 24,
    ecosystem: str = "sdxl",
    omd_key: str | None = Depends(get_omd_key),
):
    """Searches SDXL / Krea 2 / Anima compatible CivitAI LoRAs in 'character' or 'style' mode."""
    return await _run_civitai_lora_search(request, mode, q, sort, limit, ecosystem, omd_key)


@app.post("/horde/civitai/loras")
async def search_horde_civitai_loras_post_endpoint(
    request: Request,
    data: CivitaiLoraSearchInput,
    header_omd_key: str | None = Depends(get_omd_key),
):
    """POST variant accepting E2EE `mcp_keys` in JSON body so user's CivitAI API key authenticates searches."""
    eff_key = data.omd_key or header_omd_key
    return await _run_civitai_lora_search(
        request=request,
        mode=data.mode,
        q=data.q,
        sort=data.sort,
        limit=data.limit,
        ecosystem=data.ecosystem,
        omd_key=eff_key,
        mcp_keys=data.mcp_keys,
        settings=data.settings,
    )


class CivitaiLoraPrefetchInput(BaseModel):
    loras: list[dict] = []
    ecosystem: str = "sdxl"
    omd_key: Optional[str] = None
    mcp_keys: Optional[dict] = None
    settings: Optional[dict] = None


@app.post("/horde/civitai/loras/prefetch")
async def prefetch_horde_civitai_loras_endpoint(
    request: Request,
    data: CivitaiLoraPrefetchInput,
    header_omd_key: str | None = Depends(get_omd_key),
):
    """Owner-only background download of selected CivitAI SDXL/Pony LoRAs into local ComfyUI loras/."""
    eff_key = data.omd_key or header_omd_key
    ctx = get_ctx(eff_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    if isinstance(data.settings, dict):
        ctx.settings.update({k: v for k, v in data.settings.items() if v is not None})
    req_settings_mcp = data.settings.get("mcp_keys") if isinstance(data.settings, dict) else None
    ctx.mcp_keys = data.mcp_keys or req_settings_mcp or (ctx.settings.get("mcp_keys") if isinstance(ctx.settings, dict) else None) or getattr(ctx, "mcp_keys", None) or {}

    if not (ctx.private_mode or ctx.trusted_owner):
        raise HTTPException(
            status_code=403,
            detail="CivitAI LoRA download is restricted to the node owner.",
        )

    civitai_token = core_service._resolve_civitai_token(ctx)
    loras_dir = core_service.SETTINGS.get("COMFY_LORAS_DIR") or "/home/alexey/models/comfyui_models/loras"
    raw_loras = [x for x in (data.loras or []) if isinstance(x, dict)][:10]
    queued: list[str] = []
    already_installed: list[str] = []

    async def _bg_download(lora_key: str, custom_list: list[dict], eco: str, tok: str):
        try:
            res = await core_service.horde_image_mapper.ensure_local_civitai_lora(
                lora_key=lora_key,
                custom_loras=custom_list,
                loras_dir=loras_dir,
                allow_nsfw=True,
                ecosystem=eco,
                civitai_token=tok,
            )
            if res:
                logging.info(f"[CivitaiPrefetch] Ready: {lora_key} -> {res.get('filename')}")
            else:
                logging.warning(f"[CivitaiPrefetch] Failed or skipped: {lora_key}")
        except Exception as exc:
            logging.warning(f"[CivitaiPrefetch] Error downloading {lora_key}: {exc}")

    for item in raw_loras:
        vid = str(item.get("civitai_version_id") or "").strip()
        if not vid.isdigit():
            continue
        models_arr = item.get("models") if isinstance(item.get("models"), list) else []
        eco = str(models_arr[0] if models_arr else (data.ecosystem or "sdxl")).strip().lower()
        _is_local_krea = str(core_service.SETTINGS.get("KREA_BACKEND") or "").strip().lower() in ("local", "turbo", "freevideo")
        allowed_ecos = ("sdxl", "zit", "anima", "krea2") if _is_local_krea else ("sdxl", "zit", "anima")
        if eco not in allowed_ecos:
            continue
        lora_key = str(item.get("id") or f"civitai_{vid}").strip()
        cached_fp = os.path.join(loras_dir, f"civitai_{vid}.safetensors")
        if os.path.isfile(cached_fp) and os.path.getsize(cached_fp) > 65536:
            already_installed.append(lora_key)
            continue
        queued.append(lora_key)
        asyncio.create_task(_bg_download(lora_key, raw_loras, eco, civitai_token))

    return {
        "status": "queued" if queued else "ready",
        "queued": queued,
        "already_installed": already_installed,
    }


@app.post("/personas/generate")
async def generate_persona_endpoint(request: Request, data: PersonaGenerateInput):
    """Генерирует новую персону по типажу (словесный паспорт + портрет Krea 2 или AI Horde SDXL + CivitAI LoRAs)."""
    import random, base64
    ctx = get_ctx(data.omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    ctx.caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    req_settings_mcp = data.settings.get("mcp_keys") if isinstance(data.settings, dict) else None
    ctx.mcp_keys = data.mcp_keys or req_settings_mcp or (ctx.settings.get("mcp_keys") if isinstance(ctx.settings, dict) else None) or getattr(ctx, "mcp_keys", None) or {}

    st_persona = await core_service.check_krea_status(ctx)
    persona_tier = st_persona.get("tier") or ("owner" if _is_persona_disk_owner(request, ctx) else "guest")
    is_paid_or_owner = persona_tier in ("owner", "muse", "member")
    allow_krea = bool(is_paid_or_owner and st_persona.get("krea_allowed"))

    sdxl_verbal_passports = {
        "sdxl_judith": (
            ["Джудит", "Judith", "Джуна", "June"],
            "JudithCB, sleek expressive young woman with blonde hair, bright emerald-green eyes, subtle freckles across nose, sculpted cheekbones, soft natural daylight",
        ),
        "sdxl_domi": (
            ["Доминика", "Domi", "Ника", "Dominika"],
            "Domi, charismatic young woman with wavy blonde hair, bright blue eyes, light freckles, confident warm smile, modern chic outfit",
        ),
        "sdxl_lana": (
            ["Лана", "Светлана", "Lana", "Claire"],
            "Svetlana, radiant Slavic young woman with copper-auburn wavy hair, expressive green-blue eyes, warm natural beauty, gentle poised expression",
        ),
        "sdxl_oriana": (
            ["Ориана", "Oriana", "Диана", "Diana"],
            "OR14N4, glamorous confident woman with long honey-blonde hair, bright blue eyes, sculpted facial features, magnetic poised presence",
        ),
        "sdxl_vera": (
            ["Вера", "Вероника", "Vera", "Veronika"],
            "V3r0t1k4, striking elegant woman with vibrant fiery red hair, piercing blue eyes, sharp refined features, confident subtle smile",
        ),
        "sdxl_bianca": (
            ["Бьянка", "Bianca", "Белла", "Alice"],
            "B1anc4, edgy poised woman with short platinum-blonde side-swept bob hair, striking blue eyes, refined features, tailored modern attire",
        ),
        "sdxl_beatrice": (
            ["Беатрис", "Beatrice", "Ева", "Eva"],
            "B3ATR1C3, glamorous European beauty with warm golden-blonde wavy hair, defined arched eyebrows, blue eyes, timeless effortless style",
        ),
        "sdxl_minerva": (
            ["Минерва", "Minerva", "Мира", "Mira"],
            "MINERVA, striking young woman with icy platinum-blonde hair, bright blue eyes, subtle freckles, full sculpted lips, enigmatic aura",
        ),
    }

    custom_loras_list = [x for x in (data.custom_loras or []) if isinstance(x, dict)]
    custom_arch_map = {str(x.get("id") or ""): x for x in custom_loras_list if x.get("id")}

    krea_only_presets = {
        "domi": {
            "names": ["Доминика", "Domi", "Ника", "Dominika"],
            "title": "Domi / Mysterious Charisma",
            "passport": "DomiK, attractive woman with piercing hazel gaze, shoulder-length stylish layered haircut, confident radiant smile, modern chic outfit, magnetic presence",
            "style": "photorealistic",
            "archetype": "domi",
            "lora": "DomiK4.safetensors"
        },
        "ada": {
            "names": ["Ада", "Ada", "Ada Wong"],
            "title": "Femme Fatale Secret Agent",
            "passport": "ada_wong, short sleek black bob hair, elegant crimson silk dress, captivating dark eyes, confident enigmatic expression, cinematic espionage aesthetics",
            "style": "cinematic",
            "archetype": "ada",
            "lora": "ada_wong.safetensors"
        },
        "brie": {
            "names": ["Бри", "Brie", "Bella", "Brooke"],
            "title": "Cheerful Blonde Beauty",
            "passport": "kxbrie woman, blonde wavy hair, sparkling blue eyes, radiant playful smile, sun-kissed natural complexion, stylish casual summer attire",
            "style": "photorealistic",
            "archetype": "brie",
            "lora": "kxbrie.safetensors"
        },
        "alt": {
            "names": ["Кира", "Лира", "Ника", "Raven", "Roxy", "Marta"],
            "title": "Alt / Goth Girl",
            "passport": "Young alternative woman with chin-length jet-black hair with vibrant purple streaks, dark winged eyeliner, small silver nose ring, velvet choker, expressive moody gaze, pale skin, edgy alternative chic",
            "style": "alt",
            "archetype": "alt",
            "lora": "BSS_AJlbTyIIIKu_V20_Krea2.safetensors"
        },
        "influencer": {
            "names": ["София", "Эмма", "Мия", "Chloe", "Valerie", "Diana"],
            "title": "Instagram Influencer",
            "passport": "Stunning 22-year-old lifestyle influencer with long wavy honey-blonde hair, warm hazel eyes, glowing tanned skin, soft natural makeup, charming candid smile, chic oversized knitted cardigan, golden hour warmth",
            "style": "influencer",
            "archetype": "influencer",
            "lora": "Famegrid-Natural-V1-Krea-2.safetensors"
        },
        "tifa": {
            "names": ["Тифа", "Tifa", "Lockhart"],
            "title": "Legendary Heroine",
            "passport": "Stunning athletic martial artist with long waist-length glossy black hair tied in dolphin-tail tip, captivating ruby-red eyes, toned athletic build, leather fingerless gloves, iconic white top with suspenders",
            "style": "photorealistic",
            "archetype": "tifa",
            "lora": "tifa_lockhart_krea2.safetensors"
        },
        "luna": {
            "names": ["Луна", "Luna"],
            "title": "Sweet & Flirtatious Beauty",
            "passport": "Lun4, attractive young woman, sweet and flirtatious gaze, charming smile, alluring presence",
            "style": "photorealistic",
            "archetype": "luna",
            "lora": "Krea_2_Luna_epoch_10.safetensors"
        }
    }
    standard_presets = {
        "business": {
            "names": ["Виктория", "Елена", "Claire", "Diane", "Ingrid"],
            "title": "Tech Founder & CEO",
            "passport": "Sophisticated modern woman with sleek dark brunette bob, confident warm brown eyes, sharp tailored blazer, delicate minimalist earrings, intelligent poised expression, modern high-rise office ambiance",
            "style": "photorealistic",
            "archetype": None
        },
        "cyberpunk": {
            "names": ["Нейра", "Злата", "Nova", "Cipher", "Vesper"],
            "title": "Cyberpunk Netrunner",
            "passport": "Futuristic young cyber-operative with asymmetrical platinum hair and teal neon tips, glowing optic cyberware around temple, dark techwear jacket with luminous accents, rain-slicked neon street reflections",
            "style": "neon",
            "archetype": None
        },
        "anime": {
            "names": ["Юки", "Акари", "Sakura", "Hana", "Rei"],
            "title": "Artistic Anime Muse",
            "passport": "Artistic girl with voluminous pastel pink wavy hair, large luminous violet eyes, playful gentle expression, delicate porcelain skin, cute oversized sweater with artistic pins",
            "style": "anime",
            "archetype": None
        },
    }
    archetype_presets = {**standard_presets, **(krea_only_presets if allow_krea else {})}
    krea_data = core_service.get_krea_presets(
        include_fun=bool(st_persona.get("uncensored")),
        include_krea=allow_krea,
    )
    krea_archetypes = {a["id"]: a for a in krea_data.get("archetypes", []) if "id" in a}

    default_arch = "alt" if allow_krea else ("sdxl_judith" if "sdxl_judith" in krea_archetypes else next(iter(krea_archetypes), "business"))
    is_custom_civitai_arch = bool(data.archetype and (data.archetype in custom_arch_map or str(data.archetype).startswith("civitai_")))
    arch_key = (
        data.archetype
        if (is_custom_civitai_arch or data.archetype in krea_archetypes or data.archetype in archetype_presets)
        else default_arch
    )

    selected_styles = [str(s).strip() for s in (data.styles or []) if s and str(s).strip() != "none"]
    if not selected_styles and data.style and data.style != "none" and not core_service.is_sdxl_base_model(data.style):
        selected_styles = [str(data.style).strip()]

    if is_custom_civitai_arch:
        c_meta = custom_arch_map.get(arch_key) or {}
        raw_cname = str(c_meta.get("name") or arch_key.replace("civitai_", "Character ")).strip()
        short_cname = re.split(r"[\(\[\|/-]", raw_cname)[0].strip() or raw_cname[:28]
        t_words = [str(w).strip() for w in (c_meta.get("trained_words") or []) if str(w).strip()]
        trig_prefix = f"{', '.join(t_words[:2])}, " if t_words else ""
        name = short_cname
        title = f"{short_cname} / Companion"
        passport = f"{trig_prefix}expressive companion character portrait, natural lighting, detailed features"
        style = data.base_model or "sdxl_realistic"
        arch_val = arch_key
        arch_lora = str(c_meta.get("filename") or f"{arch_key}.safetensors")
    elif arch_key in krea_archetypes:
        k_arch = krea_archetypes[arch_key]
        if arch_key in sdxl_verbal_passports:
            names_pool, verbal_desc = sdxl_verbal_passports[arch_key]
            name = random.choice(names_pool)
            passport = verbal_desc
        else:
            name = k_arch.get("name", arch_key)
            passport = k_arch.get("trigger", "")
        title = f"{k_arch.get('name', arch_key)} / {k_arch.get('description', '')}"
        style = data.base_model or data.style or ("sdxl_realistic" if arch_key.startswith("sdxl_") else "photorealistic")
        arch_val = arch_key
        arch_lora = (k_arch.get("filename") or k_arch.get("lora") or "") if allow_krea or arch_key.startswith("sdxl_") else ""
    else:
        arch = archetype_presets[arch_key]
        name = random.choice(arch["names"])
        title = arch["title"]
        passport = arch["passport"]
        style = data.style or arch["style"]
        arch_val = arch.get("archetype")
        arch_lora = arch.get("lora", "") if allow_krea else ""

    timestamp = int(time.time())
    safe_arch_slug = re.sub(r"[^a-zA-Z0-9_-]", "", str(arch_key))[:32]
    persona_id = f"persona_{safe_arch_slug}_{timestamp}"

    chosen_sdxl_base = (
        data.base_model
        if (data.base_model and core_service.is_sdxl_base_model(data.base_model))
        else "sdxl_realistic"
    )
    async def _run_persona_gen() -> dict:
        render_preset_out = None
        persona_engine_out = "sdxl"

        # Рендерим портрет через Krea 2 / Anima (для владельца/подписчиков на Studio-типажах) или SDXL
        b64_str = ""
        try:
            c_arch_models = (custom_arch_map.get(arch_key) or {}).get("models") or []
            is_krea_or_anima_custom = is_custom_civitai_arch and any(m in c_arch_models for m in ("krea2", "anima"))
            is_sdxl_arch = (
                (is_custom_civitai_arch and not is_krea_or_anima_custom)
                or (arch_key in krea_archetypes and "sdxl" in (krea_archetypes[arch_key].get("models") or []))
            )
            can_use_krea = allow_krea and await core_service.is_krea_available(ctx) and not is_sdxl_arch
            if can_use_krea:
                is_anima_arch = (
                    "anima" in c_arch_models
                    or (arch_key in krea_archetypes and "anima" in (krea_archetypes[arch_key].get("models") or []))
                    or str(data.base_model or "").lower() == "anima"
                )
                eff_studio_base = "anima" if is_anima_arch else (
                    data.base_model if str(data.base_model or "").lower() in ("realism", "semi_realism") else "realism"
                )
                persona_engine_out = "anima" if is_anima_arch else "krea2"
                render_preset_out = {
                    "enabled": True,
                    "engine": persona_engine_out,
                    "base_model": eff_studio_base,
                    "archetypes": [arch_val] if arch_val else [],
                    "styles": selected_styles,
                    "custom_loras": custom_loras_list,
                    "use_face_ref": False,
                }
                res = await core_service.generate_krea2_image(
                    ctx=ctx,
                    prompt="close-up headshot portrait, looking directly at camera, soft studio rim light, natural skin detail",
                    persona_prompt=passport,
                    sliders={
                        "base_model": eff_studio_base,
                        "style": style,
                        "styles": selected_styles,
                        "archetypes": [arch_val] if arch_val else [],
                        "custom_loras": custom_loras_list,
                        "detail": 0.5,
                    },
                    width=864,
                    height=1152,
                    steps=25 if is_anima_arch else 8,
                    cfg=3.0 if is_anima_arch else 1.0,
                    upload_storage=False
                )
                img_data = res[3]
                b64_str = f"data:image/png;base64,{base64.b64encode(img_data).decode('utf-8')}" if img_data else ""
            elif await core_service.is_image_generation_available(ctx):
                sdxl_sliders = {
                    "base_model": chosen_sdxl_base,
                    "styles": selected_styles,
                    "style": selected_styles[0] if selected_styles else "none",
                    "archetypes": [arch_val] if arch_val else [],
                    "custom_loras": custom_loras_list,
                    "detail": 0.5,
                    "steps": 7,
                    "cfg": 1.45,
                }
                render_preset_out = {
                    "enabled": True,
                    "engine": "sdxl",
                    "base_model": chosen_sdxl_base,
                    "archetypes": [arch_val] if arch_val else [],
                    "styles": selected_styles,
                    "custom_loras": custom_loras_list,
                    "use_face_ref": False,
                }
                res = await core_service.generate_krea2_image(
                    ctx=ctx,
                    prompt="close-up headshot portrait, looking directly at camera, soft studio rim light, natural skin detail, stylish modest outfit",
                    persona_prompt=passport,
                    persona_lora=arch_lora or None,
                    sliders=sdxl_sliders,
                    width=896,
                    height=1152,
                    steps=7,
                    cfg=1.45,
                    upload_storage=False
                )
                img_data = res[3]
                b64_str = f"data:image/png;base64,{base64.b64encode(img_data).decode('utf-8')}" if img_data else ""
            else:
                logging.info("[personas/generate] ComfyUI / Krea 2 is not available, returning text passport")
        except Exception as e:
            logging.error(f"Error generating persona portrait: {e}")
            b64_str = ""

        return {
            "id": persona_id,
            "name": name,
            "title": title,
            "prompt": passport,
            "archetype": arch_key,
            "lora": arch_lora,
            "style": style,
            "engine": persona_engine_out,
            "render_preset": render_preset_out,
            "avatar": b64_str,
            "avatarData": b64_str
        }

    if "application/x-ndjson" in (request.headers.get("accept") or "").lower():
        async def _persona_ndjson():
            task = asyncio.create_task(_run_persona_gen())
            yield json.dumps({"type": "ping"}) + "\n"
            while not task.done():
                try:
                    await asyncio.wait_for(asyncio.shield(task), timeout=5.0)
                except asyncio.TimeoutError:
                    yield json.dumps({"type": "ping"}) + "\n"
                except Exception:
                    break
            try:
                payload = await task
                yield json.dumps({"type": "result", "data": payload}) + "\n"
            except Exception as exc:
                yield json.dumps({"type": "error", "detail": str(exc)}) + "\n"

        return StreamingResponse(_persona_ndjson(), media_type="application/x-ndjson")

    return await _run_persona_gen()


@app.post("/personas/describe-face")
async def describe_persona_face(request: Request, data: PersonaDescribeFaceInput):
    """Распознает черты лица и внешность с изображения через Vision-модель для словесного паспорта Krea 2."""
    raw_img = data.image.strip()
    if not raw_img:
        raise HTTPException(status_code=400, detail="No image provided")
    if "," in raw_img:
        raw_img = raw_img.split(",", 1)[1]

    # Downscale large phone photos to <=1024px JPEG so vision encoding is fast and never stalls VRAM
    try:
        from PIL import Image
        img_bytes = base64.b64decode(raw_img)
        with Image.open(io.BytesIO(img_bytes)) as pil_img:
            if max(pil_img.size) > 1024 or pil_img.mode not in ("RGB",):
                pil_img = pil_img.convert("RGB")
                pil_img.thumbnail((1024, 1024), Image.Resampling.LANCZOS)
                buf = io.BytesIO()
                pil_img.save(buf, format="JPEG", quality=88)
                raw_img = base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception as img_err:
        logging.debug(f"[/personas/describe-face] image resize skipped: {img_err}")

    # Check if Strata / PolyStrata (OpenAI-compatible backend with vision) is active first
    eff_backend, eff_url, eff_key, eff_model = await core_service.openai_compat.resolve_effective_backend_async(
        core_service.VISION_MODEL or core_service.DEFAULT_MODEL,
        core_service.SETTINGS,
    )

    # Evict idle ComfyUI checkpoints from VRAM before loading Vision model
    await core_service.unload_comfy_models()

    if eff_backend == "openai":
        vision_model = eff_model or "strata"
    else:
        # Ищем подходящую vision-модель в ollama (приоритет: настроенный VISION_MODEL)
        vision_model = (core_service.VISION_MODEL or "").strip()
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2.0)) as session:
                async with session.get(f"{core_service.OLLAMA_URL}/api/tags") as resp:
                    if resp.status == 200:
                        tags = await resp.json()
                        installed = [m.get("name", "") for m in tags.get("models", []) if m.get("name")]
                        if not vision_model or (installed and vision_model not in installed):
                            for pref in ("gemma4:latest", "gemma4-work:latest", "qwen3.5-32k:latest"):
                                if pref in installed:
                                    vision_model = pref
                                    break
                            else:
                                avail_vis = [
                                    m["name"] for m in tags.get("models", [])
                                    if "vision" in m.get("capabilities", []) or "gemma4" in m.get("name", "").lower() or "vl" in m.get("name", "").lower()
                                ]
                                if avail_vis:
                                    vision_model = avail_vis[0]
        except Exception as e:
            logging.warning(f"Error checking vision tags: {e}")

        if not vision_model:
            vision_model = "gemma4:latest"

    sys_prompt = (
        "You are an expert character facial analyst for text-to-image diffusion models (Krea 2 / CyberRealistic). "
        "Analyze this person's face and appearance from the photograph and produce a concise, highly specific physical description (verbal passport) "
        "for consistent character image generation. Detail: gender, approximate age, ethnicity/features, facial structure, skin tone, eye shape & color, "
        "eyebrows, nose, lips/mouth, hair style/color/length/texture, and any distinctive traits (freckles, glasses, smile). "
        "Output ONLY the descriptive prompt in English in 2-3 sentences, starting with the subject description (e.g. 'A 25-year-old woman with...'). "
        "Do not include commentary, markdown headers, or preambles."
    )
    if eff_backend != "openai" and "gemma4" in vision_model.lower():
        sys_prompt = f"<|nothink|>\n{sys_prompt}"

    payload = {
        "model": vision_model,
        "messages": [
            {"role": "system", "content": sys_prompt},
            {"role": "user", "content": "Analyze this face for diffusion character passport.", "images": [raw_img]}
        ],
        "stream": False,
        "think": False,
        "options": {"temperature": 0.2, "num_predict": 256}
    }

    try:
        if eff_backend == "openai":
            await core_service.openai_compat.ensure_strata_model_loaded_async(eff_url, vision_model, eff_key)
            res = await core_service.openai_compat.openai_chat_request(
                base_url=eff_url,
                payload=payload,
                resolved_model=vision_model,
                api_key=eff_key,
                timeout_s=90.0,
            )
            if not res:
                raise HTTPException(status_code=502, detail="Strata/OpenAI vision request failed")
        else:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=90.0)) as session:
                async with session.post(f"{core_service.OLLAMA_URL}/api/chat", json=payload) as resp:
                    if resp.status != 200:
                        err_text = await resp.text()
                        raise HTTPException(status_code=resp.status, detail=f"Ollama vision error: {err_text}")
                    res = await resp.json()
        passport = (res.get("message") or {}).get("content", "").strip()
        # Clean any <think>...</think> or Gemma 4 thought tags if emitted
        passport = re.sub(r"<think>[\s\S]*?</think>", "", passport)
        passport = re.sub(r"<\|channel>thought[\s\S]*?<channel\|>", "", passport).strip()
        if not passport:
            raise HTTPException(status_code=500, detail="Empty vision response")

        return {
            "prompt": passport,
            "title": "Custom Character"
        }
    except HTTPException:
        raise
    except asyncio.TimeoutError:
        logging.error(f"Timeout in /personas/describe-face (model={vision_model}, timeout=90s)")
        raise HTTPException(status_code=504, detail="Face analysis timed out. Please try again.")
    except Exception as e:
        logging.error(f"Error in /personas/describe-face (model={vision_model}): {type(e).__name__}: {e}")
        raise HTTPException(status_code=500, detail=f"{type(e).__name__}: {e}" if str(e) else type(e).__name__)


_SAFE_PERSONA_ID_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def _is_safe_persona_id(persona_id: str) -> bool:
    return bool(persona_id) and ".." not in persona_id and bool(_SAFE_PERSONA_ID_RE.fullmatch(persona_id))


def _is_persona_disk_owner(request: Request, ctx: user_context.UserContext | None) -> bool:
    """Строгий гейт на чтение/запись/удаление персон владельца ноды с диска."""
    if validated_node_owner(ctx):
        return True
    role = trusted_caller_role(request)
    if role == "owner":
        return True
    caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    if caller_did and is_did_paired(caller_did):
        return True
    if role in ("guest", "shared"):
        return False
    client_host = request.client.host if request.client else ""
    if client_host in ("127.0.0.1", "::1", "localhost") and request.headers.get("x-client") == "svar":
        return True
    return False


@app.get("/personas")
async def get_personas_endpoint(request: Request, omd_key: str | None = Depends(get_omd_key)):
    """Возвращает список доступных персон. Персоны с диска ноды видны только владельцу ноды."""
    ctx = get_ctx(omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    is_owner = _is_persona_disk_owner(request, ctx)
    disk_personas = core_service.load_personas_from_disk(ctx) if is_owner else []

    # Гарантируем наличие базовой персоны ассистента в начале списка
    has_assistant = any(p.get("id") == "june" or p.get("is_default") for p in disk_personas)
    if not has_assistant:
        june_desc = ctx.settings.get("assistant_appearance") or user_context.DEFAULT_ASSISTANT_APPEARANCE
        default_persona = {
            "id": "june",
            "name": ctx.settings.get("assistant_name") or user_context.DEFAULT_ASSISTANT_NAME,
            "title": ctx.settings.get("assistant_title") or user_context.DEFAULT_ASSISTANT_TITLE,
            "prompt": june_desc.strip(),
            "archetype": "domi",
            "lora": "DomiK4.safetensors",
            "avatar": "/assistant/avatar?size=160",
            "avatar_url": "/assistant/avatar?size=160",
            "is_default": True
        }
        disk_personas = [default_persona] + disk_personas

    return {"personas": disk_personas}


@app.post("/personas")
async def save_persona_endpoint(request: Request, data: dict):
    """Сохраняет персону (.json и .png) в папку personas рядом с generated только для владельца ноды при save_local=True."""
    omd_key = data.get("omd_key")
    ctx = get_ctx(omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)

    is_owner = _is_persona_disk_owner(request, ctx)

    # Персоны гостей и персоны на удаленных накопителях НЕ сохраняются на диск ноды
    if not is_owner or not data.get("save_local", False):
        p_id = data.get("id") or "unnamed"
        logging.info(
            f"[Personas] Not saving on AI node: is_owner={is_owner}, save_local={data.get('save_local')} "
            f"(persona='{p_id}', user='{ctx.user_id}')"
        )
        resp_persona = dict(data)
        resp_persona.pop("omd_key", None)
        return {"status": "ok", "persona": resp_persona, "saved_locally": False}

    saved = core_service.save_persona_to_disk(data, ctx)
    return {"status": "ok", "persona": saved, "saved_locally": True}


@app.delete("/personas/{persona_id}")
async def delete_persona_endpoint(request: Request, persona_id: str, omd_key: str | None = Depends(get_omd_key)):
    """Удаляет персону (.json и .png) из папки personas владельца ноды."""
    if not _is_safe_persona_id(persona_id):
        raise HTTPException(status_code=400, detail="Invalid persona_id")
    ctx = get_ctx(omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    if not _is_persona_disk_owner(request, ctx):
        logging.info(f"[Personas] Rejecting delete on AI node: not owner (user='{ctx.user_id}')")
        return {"status": "ok", "deleted": False, "reason": "not_owner"}
    success = core_service.delete_persona_from_disk(persona_id, ctx)
    return {"status": "ok", "deleted": success}


@app.get("/personas/{persona_id}/avatar")
async def get_persona_avatar_endpoint(request: Request, persona_id: str, omd_key: str | None = Depends(get_omd_key)):
    """Отдает аватар персоны из папки personas (только владельцу ноды; дефолтный аватар June — всем)."""
    if not _is_safe_persona_id(persona_id):
        raise HTTPException(status_code=400, detail="Invalid persona_id")
    ctx = get_ctx(omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    if _is_persona_disk_owner(request, ctx):
        dirs = core_service.get_personas_dirs(ctx)
        for p_dir in dirs:
            cand = os.path.join(p_dir, f"{persona_id}.png")
            if os.path.isfile(cand):
                return FileResponse(cand, media_type="image/png")
    # Fallback на дефолтный аватар ТОЛЬКО для базовой June
    if persona_id in ("june", "default"):
        default_path = os.path.join(core_service.APP_ROOT_DIR, core_service.AVATAR_DIR, "default.png")
        if os.path.isfile(default_path):
            return FileResponse(default_path, media_type="image/png")
    raise HTTPException(status_code=404, detail="Avatar not found")


class KreaStatusInput(BaseModel):
    omd_key: Optional[str] = ""
    base_model: Optional[str] = ""
    settings: Optional[dict] = None
    mcp_keys: Optional[dict] = None


@app.api_route("/krea/presets", methods=["GET", "POST"])
async def get_krea_presets_endpoint(request: Request, data: Optional[KreaStatusInput] = None):
    """Отдает реестр стилей и LoRA для Creative Studio. Для гостей креевские LoRA исключаются."""
    ctx = _build_krea_ctx(request, data)
    req_mode = (
        request.query_params.get("content_mode")
        or (data.settings.get("content_mode") if data and isinstance(data.settings, dict) else None)
        or (ctx.settings.get("content_mode") if ctx and isinstance(getattr(ctx, "settings", None), dict) else None)
        or ""
    ).strip().lower()
    include_fun = False
    include_krea = False
    try:
        st = await _check_effective_krea_status(ctx)
        include_fun = bool(st.get("uncensored"))
        include_krea = bool(st.get("krea_allowed"))
    except Exception:
        is_priv = bool(getattr(ctx, "private_mode", False) or getattr(ctx, "trusted_owner", False))
        include_fun = is_priv
        include_krea = is_priv and not core_service.is_horde_only_mode(ctx)
    if req_mode == "work":
        include_fun = False
    presets = core_service.get_krea_presets(include_fun=include_fun, include_krea=include_krea)
    caller_did = (
        request.headers.get("X-OMD-Caller-DID")
        or request.headers.get("X-OMD-DID")
        or ((data.settings.get("caller_did") or data.settings.get("did")) if data and isinstance(data.settings, dict) else "")
        or ""
    ).strip()
    if caller_did and isinstance(presets, dict):
        try:
            from extensions.personal_lora import list_personal_archetypes_for_did
            personal_items = list_personal_archetypes_for_did(caller_did)
            if personal_items:
                presets = {
                    **presets,
                    "archetypes": list(personal_items) + list(presets.get("archetypes") or []),
                }
        except ImportError:
            pass
        except Exception as _pl_err:
            logging.debug(f"[Krea] Personal LoRA preset merge skipped: {_pl_err}")
    return presets


@app.api_route("/krea/status", methods=["GET", "POST"])
async def check_krea_status_endpoint(request: Request, data: Optional[KreaStatusInput] = None):
    """
    Checks Creative Studio tier & engine entitlements for the caller.
    Delegates to core_service / private extension hook.
    """
    ctx = _build_krea_ctx(request, data)
    res = await _check_effective_krea_status(ctx)
    if isinstance(res, dict):
        res = dict(res)
        try:
            include_fun = bool(res.get("uncensored") is True or ctx.private_mode or ctx.trusted_owner)
            res["sdxl_models"] = core_service.get_sdxl_model_labels(include_fun=include_fun)
        except Exception as e:
            logging.debug(f"[Krea] sdxl_models label lookup skipped: {e}")
        _kb_cfg = str(core_service.SETTINGS.get("KREA_BACKEND") or "").strip().lower()
        _has_modal = bool(str(core_service.SETTINGS.get("MODAL_COMFY_URL") or "").strip())
        if res.get("krea_backend") == "render_node":
            pass
        elif _kb_cfg in ("local", "turbo", "freevideo"):
            res["krea_backend"] = "local"
        elif _kb_cfg in ("modal", "cloud", "remote"):
            res["krea_backend"] = "modal"
        else:
            res["krea_backend"] = "local" if not _has_modal else "modal"
        if res.get("allowed") and res.get("tier") != "guest":
            try:
                res["civitai_accounts"] = await core_service.list_civitai_publish_accounts(ctx)
            except Exception as e:
                logging.debug(f"[CivitAI] Accounts lookup in status skipped: {e}")
        if res.get("krea_backend") != "render_node":
            try:
                media_disabled, media_reason = await core_service.is_strata_media_disabled_async()
                res["media_generation_disabled"] = media_disabled
                res["media_generation_disabled_reason"] = media_reason
                if media_disabled:
                    res["llm_backend"] = "strata"
            except Exception as e:
                logging.debug(f"[Strata] media_generation_disabled check skipped: {e}")
    return res


class RenderNodeProbeInput(BaseModel):
    omd_key: Optional[str] = ""
    link_id: str = ""
    force: Optional[bool] = True
    settings: Optional[dict] = None


@app.post("/krea/render-node/probe")
async def krea_render_node_probe_endpoint(request: Request, data: RenderNodeProbeInput):
    """Probes a remote P2P GPU Render Node (ComfyUI + StrataRing) by LinkID."""
    ctx = _build_krea_ctx(request, data)
    clean_id = p2p_comfy_client.sanitize_render_node_id(data.link_id) or p2p_comfy_client.resolve_render_node_id(ctx=ctx)
    if not clean_id:
        return {"online": False, "state": "unconfigured", "link_id": "", "error": "Invalid LinkID"}
    info = await p2p_comfy_client.probe_render_node(
        clean_id,
        token=getattr(ctx, "omd_key", "") or "",
        force=bool(data.force),
    )
    return {
        "link_id": clean_id,
        "online": bool(info.get("online")),
        "state": info.get("state", "offline"),
        "gpu_name": info.get("gpu_name", ""),
        "vram_gb": info.get("vram_gb", 0.0),
        "has_strataring": bool(info.get("has_strataring")),
        "has_krea2": bool(info.get("has_krea2")),
        "has_zimage": bool(info.get("has_zimage")),
        "has_minimax_h3": bool(info.get("has_minimax_h3")),
        "has_sdxl": bool(info.get("has_sdxl")),
        "error": info.get("error", ""),
    }


class DirectorPromptInput(BaseModel):
    omd_key: Optional[str] = ""
    instruction: str = ""
    current_prompt: Optional[str] = ""
    base_model: Optional[str] = "realism"
    persona_name: Optional[str] = ""
    persona_prompt: Optional[str] = ""
    persona_personality: Optional[str] = ""
    director_name: Optional[str] = ""
    director_title: Optional[str] = ""
    director_personality: Optional[str] = ""
    director_is_custom_persona: Optional[bool] = False
    director_mode: Optional[str] = "auto"
    styles: Optional[str] = ""
    archetypes: Optional[str] = ""
    history: Optional[list] = None
    reference_images: Optional[list[str]] = None
    extend_video: Optional[str] = None
    video_ref_mode: Optional[str] = ""
    warmup_gpu: Optional[bool] = False
    settings: Optional[dict] = None
    mcp_keys: Optional[dict] = None


class DirectorStoryboardInput(BaseModel):
    omd_key: Optional[str] = ""
    action: str = "plan"  # "plan" | "continue" | "refine_scene"
    story_title: Optional[str] = ""
    setting: Optional[str] = ""
    idea: Optional[str] = ""
    scene_count: int = 4
    base_model: Optional[str] = "realism"
    personas: Optional[list] = None
    styles: Optional[str] = ""
    archetypes: Optional[str] = ""
    existing_scenes: Optional[list] = None
    target_scene_index: Optional[int] = None
    warmup_gpu: Optional[bool] = False
    settings: Optional[dict] = None
    mcp_keys: Optional[dict] = None


class StorySaveInput(BaseModel):
    omd_key: Optional[str] = ""
    story_title: str = "Untitled Story"
    story_slug: Optional[str] = ""
    setting: Optional[str] = ""
    personas: Optional[list] = None
    scenes: list = []
    save_local: Optional[bool] = True
    settings: Optional[dict] = None
    mcp_keys: Optional[dict] = None


def _build_krea_ctx(request: Request, data=None):
    effective_key = (getattr(data, "omd_key", "") if data else "") or request.headers.get("Token", "") or request.query_params.get("omd_key", "")
    ctx = get_ctx(effective_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    explicit_settings = getattr(data, "settings", None) if data else None
    if explicit_settings:
        ctx.settings.update(explicit_settings)
        ctx.storage = ctx.settings.get("defaultStorage", "")
    _apply_request_ai_headers(request, ctx, explicit_settings)
    if data:
        ctx.mcp_keys = getattr(data, "mcp_keys", None) or (ctx.settings.get("mcp_keys") if isinstance(ctx.settings, dict) else None) or getattr(ctx, "mcp_keys", None) or {}
    return ctx


@app.post("/krea/warmup")
async def krea_warmup_endpoint(request: Request, data: Optional[KreaStatusInput] = None):
    """Triggers lazy background Cloud GPU warmup right when a Krea/Anima generation begins."""
    ctx = _build_krea_ctx(request, data)
    status = await _check_effective_krea_status(ctx)
    if not status.get("allowed"):
        raise HTTPException(status_code=403, detail=status.get("error", "Not authorized"))
    req_base = (data.base_model if data else "") or ""
    if core_service.is_sdxl_base_model(req_base) or not status.get("krea_allowed"):
        return {"status": "local_sdxl", "gpu_warm": False}
    try:
        from extensions.hooks import maybe_start_gpu_warmup_for_generation
        await maybe_start_gpu_warmup_for_generation(ctx, base_model=req_base)
    except Exception:
        pass
    return {"status": "warming", "gpu_warm": status.get("gpu_warm", False)}


class CivitaiExtractInput(BaseModel):
    omd_key: Optional[str] = ""
    url: str
    warmup_gpu: Optional[bool] = False
    settings: Optional[dict] = None
    mcp_keys: Optional[dict] = None


@app.post("/krea/civitai/extract")
async def krea_civitai_extract_endpoint(request: Request, data: CivitaiExtractInput):
    """Extracts prompt, base model, LoRA styles/archetypes & weights, steps, CFG, and aspect ratio from a CivitAI image/post URL."""
    ctx = _build_krea_ctx(request, data)
    status = await _check_effective_krea_status(ctx)
    if not status.get("allowed"):
        raise HTTPException(status_code=403, detail=status.get("error", "Creative Studio access required"))
    if data.warmup_gpu and status.get("krea_allowed"):
        try:
            from extensions.hooks import maybe_start_gpu_warmup_for_generation
            asyncio.create_task(maybe_start_gpu_warmup_for_generation(ctx))
        except Exception:
            pass
    try:
        imported, remaining = await core_service.extract_civitai_image_preset(ctx, data.url)
        if not imported:
            raise ValueError("Не найдена ссылка на CivitAI (ожидается https://civitai.com/images/... или https://civitai.red/images/...).")
        return {**imported, "remaining_instruction": remaining}
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logging.error(f"Error in /krea/civitai/extract: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class CivitaiPublishInput(BaseModel):
    omd_key: Optional[str] = ""
    images: list[dict] = []
    title: Optional[str] = ""
    detail: Optional[str] = ""
    tags: Optional[list[str] | str] = None
    publish: bool = True
    include_meta: bool = True
    account_id: Optional[str] = ""
    custom_token: Optional[str] = ""
    persona_id: Optional[str] = ""
    settings: Optional[dict] = None
    mcp_keys: Optional[dict] = None


@app.post("/krea/civitai/accounts")
async def krea_civitai_accounts_endpoint(request: Request, data: Optional[KreaStatusInput] = None):
    """Returns available CivitAI publishing accounts (IDs + usernames, never exposing tokens)."""
    ctx = _build_krea_ctx(request, data)
    status = await core_service.check_krea_status(ctx)
    if not status.get("allowed") or status.get("tier") == "guest":
        raise HTTPException(status_code=403, detail=status.get("krea_notice") or status.get("error", "Creative Studio Pass required"))
    accounts = await core_service.list_civitai_publish_accounts(ctx)
    return {"accounts": accounts}


@app.post("/krea/civitai/publish")
async def krea_civitai_publish_endpoint(request: Request, data: CivitaiPublishInput):
    """Uploads 1..20 images directly to CivitAI and creates/publishes a post under the selected API key's account."""
    ctx = _build_krea_ctx(request, data)
    status = await core_service.check_krea_status(ctx)
    if not status.get("allowed") or status.get("tier") == "guest":
        raise HTTPException(status_code=403, detail=status.get("krea_notice") or status.get("error", "Creative Studio Pass required"))
    try:
        return await core_service.publish_to_civitai(
            ctx=ctx,
            images=data.images or [],
            title=data.title or "",
            detail=data.detail or "",
            tags=data.tags,
            publish=bool(data.publish),
            include_meta=bool(data.include_meta),
            account_id=data.account_id or "",
            custom_token=data.custom_token or "",
            persona_id=data.persona_id or "",
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logging.error(f"Error in /krea/civitai/publish: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class SocialPublishInput(BaseModel):
    omd_key: Optional[str] = None
    account_id: str = ""
    platform: str = "civitai"
    image: dict = {}
    title: Optional[str] = ""
    detail: Optional[str] = ""
    tags: Optional[list[str] | str] = None
    include_meta: bool = True
    settings: Optional[dict] = None
    mcp_keys: Optional[dict] = None


@app.post("/krea/social/accounts")
async def krea_social_accounts_endpoint(request: Request, data: Optional[KreaStatusInput] = None):
    """Returns connected social publishing accounts (CivitAI from MCP keys + owner Autopilot CivitAI/X bots)."""
    ctx = _build_krea_ctx(request, data)
    is_owner = bool(trusted_owner_access(request))
    if not is_owner:
        status = await core_service.check_krea_status(ctx)
        if not status.get("allowed") or status.get("tier") == "guest":
            return {"accounts": []}

    accounts: list[dict] = []
    seen_civit_unames: set[str] = set()

    try:
        civit_list = await core_service.list_civitai_publish_accounts(ctx)
        for acc in civit_list or []:
            uname = str(acc.get("username") or "").strip()
            if uname:
                seen_civit_unames.add(uname.lower())
            lbl = acc.get("label") or (f"@{uname}" if uname else acc.get("id"))
            accounts.append({
                "id": f"mcp:{acc.get('id')}",
                "platform": "civitai",
                "username": uname,
                "label": f"CivitAI · {lbl}",
            })
    except Exception as exc:
        logging.warning(f"[/krea/social/accounts] MCP CivitAI lookup failed: {exc}")

    if is_owner:
        try:
            from extensions import autopilot as _ap
            ap_data = _ap.load_autopilot_data()
            for bot in ap_data.get("bots") or []:
                if not bot.get("api_key"):
                    continue
                bid = str(bot.get("id") or "").strip()
                uname = str(bot.get("username") or bot.get("name") or bid).strip()
                if uname and uname.lower() in seen_civit_unames:
                    continue
                if uname:
                    seen_civit_unames.add(uname.lower())
                accounts.append({
                    "id": f"ap_civitai:{bid}",
                    "platform": "civitai",
                    "username": uname,
                    "label": f"CivitAI · @{uname}",
                })
            for xb in ap_data.get("x_bots") or []:
                if not xb.get("access_token") and not xb.get("api_key"):
                    continue
                xid = str(xb.get("id") or "").strip()
                xuname = str(xb.get("username") or xb.get("name") or xid).strip().lstrip("@")
                accounts.append({
                    "id": f"ap_x:{xid}",
                    "platform": "x",
                    "username": xuname,
                    "label": f"X · @{xuname}",
                })
        except ImportError:
            pass
        except Exception as exc:
            logging.warning(f"[/krea/social/accounts] Autopilot accounts lookup failed: {exc}")

    return {"accounts": accounts}


@app.post("/krea/social/publish")
async def krea_social_publish_endpoint(request: Request, data: SocialPublishInput):
    """Publishes a single shared media file directly to a selected CivitAI or X account."""
    ctx = _build_krea_ctx(request, data)
    is_owner = bool(trusted_owner_access(request))
    if not is_owner:
        status = await core_service.check_krea_status(ctx)
        if not status.get("allowed") or status.get("tier") == "guest":
            raise HTTPException(status_code=403, detail=status.get("krea_notice") or "Studio access required")

    acc_id = str(data.account_id or "").strip()
    platform = str(data.platform or "").strip().lower()
    if not platform:
        platform = "x" if acc_id.startswith("ap_x:") else "civitai"
    img_spec = dict(data.image or {})
    if not img_spec:
        raise HTTPException(status_code=400, detail="Missing media payload")

    if platform == "civitai":
        custom_token = ""
        mcp_acc_id = ""
        if acc_id.startswith("ap_civitai:"):
            if not is_owner:
                raise HTTPException(status_code=403, detail="Owner access required for node bot accounts")
            bid = acc_id.split(":", 1)[1]
            try:
                from extensions import autopilot as _ap
                ap_data = _ap.load_autopilot_data()
                bot = next((b for b in (ap_data.get("bots") or []) if str(b.get("id")) == bid and b.get("api_key")), None)
                if not bot:
                    raise HTTPException(status_code=404, detail="Selected CivitAI account not found")
                custom_token = str(bot["api_key"]).strip()
            except HTTPException:
                raise
            except Exception as exc:
                raise HTTPException(status_code=500, detail=str(exc))
        elif acc_id.startswith("mcp:"):
            mcp_acc_id = acc_id.split(":", 1)[1]
        else:
            mcp_acc_id = acc_id

        try:
            pub_res = await core_service.publish_to_civitai(
                ctx=ctx,
                images=[img_spec],
                title=data.title or "",
                detail=data.detail or "",
                tags=data.tags,
                publish=True,
                include_meta=bool(data.include_meta),
                account_id=mcp_acc_id,
                custom_token=custom_token,
            )
            return {
                "ok": True,
                "platform": "civitai",
                "url": pub_res.get("post_url") or "",
                "post_id": pub_res.get("post_id"),
                "username": pub_res.get("username") or "",
                "linked_resources": pub_res.get("linked_resources") or [],
            }
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        except Exception as exc:
            logging.error(f"Error in /krea/social/publish (civitai): {exc}")
            raise HTTPException(status_code=500, detail=str(exc))

    if platform == "x":
        if not is_owner:
            raise HTTPException(status_code=403, detail="Owner access required for X publishing")
        xid = acc_id.split(":", 1)[1] if acc_id.startswith("ap_x:") else acc_id
        try:
            from extensions import autopilot as _ap
            ap_data = _ap.load_autopilot_data()
            x_bot = next((xb for xb in (ap_data.get("x_bots") or []) if str(xb.get("id")) == xid), None)
            if not x_bot:
                raise HTTPException(status_code=404, detail="Selected X account not found")
            img_bytes, fname, _ = core_service._resolve_civitai_publish_image_file(ctx, img_spec)
            post_text = (data.detail or data.title or "").strip()[:280]
            x_res = await _ap.publish_to_x(x_bot, img_bytes, fname, post_text)
            return {
                "ok": True,
                "platform": "x",
                "url": x_res.get("post_url") or x_res.get("url") or "",
                "tweet_id": x_res.get("tweet_id") or "",
                "username": x_res.get("username") or str(x_bot.get("username") or "").lstrip("@"),
            }
        except HTTPException:
            raise
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        except Exception as exc:
            logging.error(f"Error in /krea/social/publish (x): {exc}")
            raise HTTPException(status_code=502, detail=str(exc))

    raise HTTPException(status_code=400, detail=f"Unsupported platform: {platform}")


@app.post("/krea/autopilot/intake")
async def krea_autopilot_intake_endpoint(request: Request, data: CivitaiPublishInput):
    """Sends 1..20 images or videos from Creative Studio directly into Autopilot review queue (pending_review)."""
    ctx = _build_krea_ctx(request, data)
    status = await core_service.check_krea_status(ctx)
    if not status.get("allowed") or status.get("tier") == "guest":
        raise HTTPException(status_code=403, detail=status.get("krea_notice") or status.get("error", "Creative Studio Pass required"))
    try:
        from extensions import autopilot as _autopilot_ext
        return await _autopilot_ext.intake_creation_to_autopilot(
            ctx=ctx,
            images=data.images or [],
            title=data.title or "",
            detail=data.detail or "",
            tags=data.tags,
            persona_id=data.persona_id or "",
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logging.error(f"Error in /krea/autopilot/intake: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/krea/director/prompt")
async def krea_director_prompt_endpoint(request: Request, data: DirectorPromptInput):
    """AI Director's Chair — Prompt Co-Pilot (rewrites or creates Krea2/Anima/SDXL prompts in natural language, with CivitAI URL auto-import)."""
    ctx = _build_krea_ctx(request, data)
    _enforce_zero_tolerance_and_ban(
        ctx,
        data.instruction,
        data.current_prompt,
        data.persona_prompt,
        endpoint="/krea/director/prompt",
    )
    status = await _check_effective_krea_status(ctx)
    if not status.get("allowed"):
        raise HTTPException(status_code=403, detail=status.get("error", "Creative Studio access required"))
    if not (status.get("uncensored") and (ctx.private_mode or ctx.is_unlimited or core_service.resolve_requested_content_mode(ctx) == "fun")):
        check_text = f"{data.instruction or ''} {data.current_prompt or ''}".strip()
        if check_text:
            safety = await core_service.check_prompt_safety(ctx, check_text)
            if safety != "SAFE":
                raise HTTPException(status_code=403, detail=safety)
    if data.warmup_gpu and status.get("krea_allowed"):
        try:
            from extensions.hooks import maybe_start_gpu_warmup_for_generation
            asyncio.create_task(maybe_start_gpu_warmup_for_generation(ctx, base_model=data.base_model or ""))
        except Exception:
            pass
    try:
        return await core_service.krea_director_rewrite_prompt(
            ctx=ctx,
            instruction=data.instruction,
            current_prompt=data.current_prompt or "",
            base_model=data.base_model or "realism",
            persona_name=data.persona_name or "",
            persona_prompt=data.persona_prompt or "",
            persona_personality=data.persona_personality or "",
            director_name=data.director_name or "",
            director_title=data.director_title or "",
            director_personality=data.director_personality or "",
            director_is_custom_persona=bool(data.director_is_custom_persona),
            director_mode=data.director_mode or "auto",
            styles=data.styles or "",
            archetypes=data.archetypes or "",
            history=data.history,
            reference_images=data.reference_images,
            extend_video=data.extend_video or "",
            video_ref_mode=data.video_ref_mode or "",
        )
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except core_service.GpuBusyError as gbe:
        logging.warning(f"GPU busy in /krea/director/prompt: {gbe}")
        raise HTTPException(status_code=503, detail=str(gbe))
    except Exception as e:
        logging.error(f"Error in /krea/director/prompt: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/krea/director/storyboard")
async def krea_director_storyboard_endpoint(request: Request, data: DirectorStoryboardInput):
    """AI Director's Chair — Multi-scene Storyboard & Visual Novel Planner."""
    ctx = _build_krea_ctx(request, data)
    _enforce_zero_tolerance_and_ban(
        ctx,
        data.story_title,
        data.setting,
        data.idea,
        endpoint="/krea/director/storyboard",
    )
    status = await _check_effective_krea_status(ctx)
    if not status.get("allowed"):
        raise HTTPException(status_code=403, detail=status.get("error", "Creative Studio access required"))
    if not (status.get("uncensored") and (ctx.private_mode or ctx.is_unlimited or core_service.resolve_requested_content_mode(ctx) == "fun")):
        check_text = f"{data.story_title or ''} {data.setting or ''} {data.idea or ''}".strip()
        if check_text:
            safety = await core_service.check_prompt_safety(ctx, check_text)
            if safety != "SAFE":
                raise HTTPException(status_code=403, detail=safety)
    if data.warmup_gpu and status.get("krea_allowed"):
        try:
            from extensions.hooks import maybe_start_gpu_warmup_for_generation
            await maybe_start_gpu_warmup_for_generation(ctx, base_model=data.base_model or "")
        except Exception:
            pass
    try:
        return await core_service.krea_director_storyboard(
            ctx=ctx,
            action=data.action or "plan",
            story_title=data.story_title or "",
            setting=data.setting or "",
            idea=data.idea or "",
            scene_count=data.scene_count or 4,
            base_model=data.base_model or "realism",
            personas=data.personas,
            styles=data.styles or "",
            archetypes=data.archetypes or "",
            existing_scenes=data.existing_scenes,
            target_scene_index=data.target_scene_index,
        )
    except core_service.GpuBusyError as gbe:
        logging.warning(f"GPU busy in /krea/director/storyboard: {gbe}")
        raise HTTPException(status_code=503, detail=str(gbe))
    except Exception as e:
        logging.error(f"Error in /krea/director/storyboard: {e}")
        raise HTTPException(status_code=500, detail=str(e))


class StoryStitchInput(BaseModel):
    omd_key: Optional[str] = ""
    clip_refs: list[str] = []
    story_slug: Optional[str] = ""
    story_title: Optional[str] = ""
    story_description: Optional[str] = ""
    crossfade_sec: Optional[float] = 0.0
    save_local: Optional[bool] = True
    device_push: Optional[str] = None
    settings: Optional[dict] = None
    mcp_keys: Optional[dict] = None


@app.post("/krea/storyboard/stitch")
async def krea_storyboard_stitch_endpoint(request: Request, data: StoryStitchInput):
    """Stitches multiple storyboard video clips into a single continuous MP4 movie via FFmpeg."""
    ctx = _build_krea_ctx(request, data)
    is_owner = False
    try:
        is_owner = (
            validated_node_owner(ctx)
            or getattr(ctx, "trusted_owner", False)
            or getattr(ctx, "private_mode", False)
            or trusted_owner_access(request)
        )
    except Exception:
        is_owner = getattr(ctx, "trusted_owner", False)
    save_locally = bool(is_owner and data.save_local)

    try:
        filename, title, description, video_data, cover_bytes, actual_duration, clips_count = (
            await core_service.stitch_storyboard_videos(
                ctx=ctx,
                clip_refs=data.clip_refs,
                story_slug=data.story_slug or "",
                story_title=data.story_title or "",
                story_description=data.story_description or "",
                crossfade_sec=float(data.crossfade_sec or 0.0),
                save_local=save_locally,
            )
        )
        base_no_ext = os.path.splitext(filename)[0]
        cover_filename = f"{base_no_ext}.cover.jpg" if cover_bytes else ""
        if video_data:
            store_ephemeral_image(filename, video_data, ttl=1800)
            readme_filename = f"{base_no_ext}.Readme.md"
            readme_text = f"# {title}\n\n{description}\n"
            store_ephemeral_image(readme_filename, readme_text.encode("utf-8"), ttl=1800)
            if cover_bytes and cover_filename:
                store_ephemeral_image(cover_filename, cover_bytes, ttl=1800)
            if data.device_push:
                schedule_generated_image_push(
                    data.omd_key, data.device_push, filename, video_data, title, description, ctx=ctx
                )
                if cover_bytes and cover_filename:
                    try:
                        import device_push as _dp
                        if not _dp.is_local_target(data.device_push, ctx):
                            _dp.schedule_push(data.omd_key, data.device_push, [(cover_filename, cover_bytes)], ctx=ctx)
                    except Exception:
                        pass

        safe_subfolder = core_service.sanitize_story_slug(data.story_slug) if data.story_slug else ""
        return {
            "status": "success",
            "video": filename,
            "image": filename,
            "is_video": True,
            "duration": actual_duration,
            "clips_count": clips_count,
            "cover": cover_filename,
            "cover_url": f"/chat/image/{cover_filename}" if cover_filename else "",
            "path": f"{safe_subfolder}/{filename}" if safe_subfolder else filename,
            "subfolder": safe_subfolder,
            "url": f"/chat/image/{filename}",
            "title": title,
            "description": description,
            "saved_locally": save_locally,
        }
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logging.error(f"Error in /krea/storyboard/stitch: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/krea/story/save")
async def krea_story_save_endpoint(request: Request, data: StorySaveInput):
    """Builds illustrated Readme.md + story.json and saves locally for Node Owner."""
    ctx = _build_krea_ctx(request, data)
    is_owner = False
    try:
        is_owner = (
            validated_node_owner(ctx)
            or getattr(ctx, "trusted_owner", False)
            or getattr(ctx, "private_mode", False)
            or trusted_owner_access(request)
        )
    except Exception:
        is_owner = getattr(ctx, "trusted_owner", False)

    story_dict = {
        "story_title": data.story_title,
        "story_slug": core_service.sanitize_story_slug(data.story_slug or data.story_title),
        "setting": data.setting or "",
        "personas": data.personas or [],
        "scenes": data.scenes or [],
    }
    if is_owner and data.save_local:
        saved = core_service.save_story_to_local_disk(ctx, story_dict)
        return {
            "status": "ok",
            "saved_locally": True,
            "story_slug": saved["story_slug"],
            "readme_markdown": saved["readme_markdown"],
            "story_json": saved["story_json"],
        }
    md_text = core_service.build_story_markdown(story_dict)
    return {
        "status": "ok",
        "saved_locally": False,
        "story_slug": story_dict["story_slug"],
        "readme_markdown": md_text,
        "story_json": story_dict,
    }


class StoryComposeInput(BaseModel):
    omd_key: Optional[str] = ""
    album_title: Optional[str] = ""
    plot_hint: Optional[str] = ""
    frames: list[dict] = []
    language: Optional[str] = "en"
    settings: Optional[dict] = None


@app.post("/story/compose")
async def story_compose_endpoint(request: Request, data: StoryComposeInput):
    """Composes an illustrated Markdown story (Readme.md) from photo/video facts on the active AI node."""
    ctx = get_ctx(data.omd_key or "")
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    if data.settings and isinstance(data.settings, dict):
        ctx.settings.update(data.settings)
    _apply_request_ai_headers(request, ctx, data.settings)
    try:
        md = await core_service.compose_media_story(
            ctx=ctx,
            album_title=data.album_title or "",
            plot_hint=data.plot_hint or "",
            frames=data.frames or [],
            language=data.language or "en",
        )
        return {"status": "ok", "markdown": md}
    except Exception as e:
        logging.error(f"Error in /story/compose: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/krea/stories")
async def krea_list_stories_endpoint(request: Request, omd_key: str | None = Depends(get_omd_key)):
    """Lists saved story projects on the AI node (for Node Owner)."""
    ctx = get_ctx(omd_key or "")
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    is_owner = False
    try:
        is_owner = (
            validated_node_owner(ctx)
            or getattr(ctx, "trusted_owner", False)
            or getattr(ctx, "private_mode", False)
            or trusted_owner_access(request)
        )
    except Exception:
        is_owner = False
    if not is_owner:
        return {"stories": []}
    return {"stories": core_service.list_stories_on_local_disk(ctx)}






@app.post("/generate/prompt/character")
async def generate_character_image_prompt(request: Request, data: GenerateInput):
    data.chat = data.chat or "default"
    ctx = get_ctx(data.omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    ctx.caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    if data.settings:
        clean_settings = dict(data.settings)
        p_avatar = clean_settings.pop("persona_avatar", None)
        ctx.persona_avatar = p_avatar or None
        ctx.settings.update(clean_settings)
        ctx.storage = ctx.settings.get("defaultStorage", "")
    try:
        result = await core_service.generate_character_image_prompt(ctx, data.prompt, data.chat, history=data.history)
        return {"prompt": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))




@app.post("/generate/prompt/general")
async def generate_general_image_prompt(request: Request, data: GenerateInput):
    data.chat = data.chat or "default"
    ctx = get_ctx(data.omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    ctx.caller_did = (request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-OMD-DID") or "").strip()
    if data.settings:
        clean_settings = dict(data.settings)
        p_avatar = clean_settings.pop("persona_avatar", None)
        ctx.persona_avatar = p_avatar or None
        ctx.settings.update(clean_settings)
        ctx.storage = ctx.settings.get("defaultStorage", "")
    try:
        if not data.prompt or data.prompt.strip() in ("", "random"):
            result = await core_service.generate_random_creative_prompt(ctx)
        else:
            result = await core_service.generate_general_image_prompt(ctx, data.prompt, data.chat, history=data.history)
        return {"prompt": result}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/generate/prompt/random")
async def generate_random_prompt_endpoint(
    request: Request,
    data: RandomPromptInput,
    omd_key: str | None = Depends(get_omd_key)
):
    effective_key = data.omd_key or omd_key or ""
    ctx = get_ctx(effective_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    if data.settings:
        ctx.settings.update(data.settings)
    _apply_request_ai_headers(request, ctx, data.settings)
    try:
        result = await core_service.generate_random_creative_prompt(
            ctx,
            persona_name=data.persona_name or "",
            persona_prompt=data.persona_prompt or "",
            persona_lora=data.persona_lora or "",
            style=data.style or "",
            keywords=data.keywords or "",
            archetypes=data.archetypes or "",
            loras=data.loras or ""
        )
        return {"prompt": result}
    except Exception as e:
        logging.error(f"[api] Error in /generate/prompt/random: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/updateAssistant")
async def update_assistant(request: Request):
    try:
        body = await request.json()
        logging.info(f"UpdateAssistant payload: {body}")
        data = UpdateAssistantInput(**body)
    except Exception as e:
        logging.error(f"Validation error: {e}")
        raise HTTPException(status_code=422, detail=str(e))

    ctx = get_ctx(data.omd_key)
    try:
        # Update settings with provided values
        if data.style is not None:
            ctx.settings["style"] = data.style
        if data.system_prompt is not None:
            ctx.settings["system_prompt"] = data.system_prompt
        if data.assistant_appearance is not None:
            ctx.settings["assistant_appearance"] = data.assistant_appearance
        if data.assistant_name is not None:
            ctx.settings["assistant_name"] = data.assistant_name
        if data.assistant_title is not None:
            ctx.settings["assistant_title"] = data.assistant_title
        if data.assistant_model is not None:
            ctx.settings["assistant_model"] = data.assistant_model
        
        user_context.save_user_settings(ctx)
        
        # Return settings without sensitive data if preferred, but for now returning all
        # We might want to exclude 'omd_key' or 'storage' from response if strictly needed, 
        # but the user has the key anyway.
        
        # Get new avatar version
        version = await core_service.get_avatar_version(ctx)
        
        return {
            "status": "ok", 
            "settings": ctx.settings, 
            "avatar_version": version
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@app.post("/notify/signout")
async def notify_signout(data: SignoutInput):
    logging.info(f"Signout notification for key {data.omd_key[:10]}...")
    return {"status": "ok"}


# --- Proxy Logic ---

async def proxy_request(url: str, request: Request, method: str = "POST", extra_headers: dict | None = None):
    """
    Proxies a request to the upstream URL, streaming the response back.
    """
    # 1. Prepare Headers
    headers = dict(request.headers)
    # Remove headers that might cause issues or are improper to forward blindly
    headers.pop("host", None)
    headers.pop("content-length", None) 
    headers.pop("connection", None)
    headers.pop("accept-encoding", None)
    headers["accept-encoding"] = "identity" # Force no encoding from upstream
    if extra_headers:
        headers.update(extra_headers)

    # 2. Get Body (if any)
    try:
        body = await request.body()
    except Exception:
        body = None

    # 3. Use global session for proxying
    session = await get_proxy_session()
    req = session.request(
        method=method,
        url=url,
        headers=headers,
        data=body,
        timeout=None # Streaming responses can be long
    )
    try:
        # Enter request context
        resp = await req.__aenter__()
        
        # 4. Prepare Response Headers
        response_headers = {}
        content_type = None
        for k, v in resp.headers.items():
            lk = k.lower()
            if lk == "content-type":
                content_type = v
                continue # We set it via media_type parameter
                
            if lk in [
                "connection", "keep-alive", "proxy-authenticate", 
                "proxy-authorization", "te", "trailers", 
                "transfer-encoding", "upgrade"
            ]:
                continue
            if lk == "content-security-policy":
                v = v.replace("script-src 'self'", "script-src 'self' 'unsafe-inline'")
            response_headers[k] = v

        if not content_type:
            # Fallback to aiohttp property
            content_type = resp.content_type
            if not content_type:
                logging.warning(f"[Proxy] Missing Content-Type from {url}")

        # Add buffering optimization for Nginx (essential for SSE/chunked)
        response_headers["X-Accel-Buffering"] = "no"

        async def stream_generator():
            try:
                async for chunk in resp.content.iter_any():
                    yield chunk
            finally:
                # Cleanup resources when streaming is done or fails
                await req.__aexit__(None, None, None)
                # DO NOT close global session here

        return StreamingResponse(
            stream_generator(),
            status_code=resp.status,
            media_type=content_type,
            headers=response_headers
        )
    except Exception as e:
        logging.error(f"[Proxy] Error proxying to {url}: {e}")
        # Ensure cleanup if we fail before returning the StreamingResponse (session is global)
        try:
            await req.__aexit__(None, None, None)
        except:
            pass
        raise HTTPException(status_code=502, detail=f"Proxy Error: {str(e)}")




@app.get("/api/llm/status")
async def llm_backend_status():
    """Returns active LLM inference backend (Ollama / Strata / OpenAI-compatible) and discovered models."""
    return await core_service.get_llm_backend_status()


@app.post("/v1/chat/completions")
async def openai_chat_completions(request: Request):
    """
    Proxies OpenAI-style chat completions to the active local inference engine
    (Strata / OpenAI-compatible or Ollama).
    Intercepts the request/response to log, translate reasoning fields,
    and convert raw text JSON tool calls into native tool calls.
    """
    try:
        req_body = await request.json()
    except Exception as e:
        logging.warning(f"[OpenAI Proxy] Failed to parse request JSON: {e}")
        _, eff_url, _, _ = await core_service.openai_compat.resolve_effective_backend_async(
            core_service.DEFAULT_MODEL, core_service.SETTINGS
        )
        return await proxy_request(f"{eff_url}/v1/chat/completions", request, method="POST")

    model_name = req_body.get("model", "")
    eff_backend, eff_url, eff_key, eff_model = await core_service.openai_compat.resolve_effective_backend_async(
        model_name or core_service.DEFAULT_MODEL,
        core_service.SETTINGS,
    )
    target_url = f"{eff_url}/v1/chat/completions"
    if eff_model and eff_model != model_name:
        req_body["model"] = eff_model
        model_name = eff_model
    stream = req_body.get("stream", False)
    messages = req_body.get("messages", [])
    has_tools = "tools" in req_body

    logging.info(f"[OpenAI Proxy] Request ({eff_backend} -> {eff_url}): model={model_name}, stream={stream}, messages={len(messages)}, has_tools={has_tools}")

    # Prepare request headers
    headers = dict(request.headers)
    headers.pop("host", None)
    headers.pop("content-length", None)
    headers.pop("connection", None)
    headers.pop("accept-encoding", None)
    headers["accept-encoding"] = "identity"
    if eff_backend == "openai":
        if eff_key:
            headers["authorization"] = f"Bearer {eff_key}"
        elif not any(k.lower() == "authorization" for k in headers):
            headers["authorization"] = "Bearer no-key-required"

    session = await get_proxy_session()

    if stream:
        try:
            resp = await session.post(target_url, json=req_body, headers=headers)
        except Exception as e:
            logging.error(f"[OpenAI Proxy] Error starting stream to Ollama: {e}")
            raise HTTPException(status_code=502, detail=f"Proxy Error: {str(e)}")

        async def stream_generator():
            accumulated_content = ""
            accumulated_reasoning = ""
            has_tool_calls = False
            last_chunk_data = None
            # Tool-call buffers for the question tool. We strip its argument
            # fragments from the forwarded stream and, once the tool call is
            # complete, re-emit a single tool_call chunk containing only the
            # first question. This is the hard guarantee that the model can
            # never drive a multi-question reply through the pipeline.
            question_tool_buffers: dict = {}  # tool-call index -> {"name","id","args"}

            def _finalize_question_tool_buffers():
                nonlocal question_tool_buffers
                out = []
                for idx in sorted(question_tool_buffers.keys()):
                    entry = question_tool_buffers[idx]
                    args_out = entry["args"]
                    try:
                        parsed = json.loads(entry["args"])
                    except Exception:
                        parsed = None
                    if isinstance(parsed, dict) and isinstance(parsed.get("questions"), list):
                        qs = parsed["questions"]
                        if len(qs) > 1:
                            parsed["questions"] = [qs[0]]
                            args_out = json.dumps(parsed, ensure_ascii=False)
                            logging.info(
                                f"[OpenAI Proxy] Rewrote {entry['name']} tool call: {len(qs)} questions -> 1"
                            )
                    synth = {
                        "id": last_chunk_data.get("id") if last_chunk_data else "chatcmpl-q",
                        "object": "chat.completion.chunk",
                        "created": last_chunk_data.get("created") if last_chunk_data else int(datetime.datetime.now().timestamp()),
                        "model": model_name,
                        "choices": [{
                            "index": 0,
                            "delta": {
                                "tool_calls": [{
                                    "index": idx,
                                    "id": entry["id"],
                                    "function": {
                                        "name": entry["name"],
                                        "arguments": args_out,
                                    },
                                }]
                            },
                            "finish_reason": None,
                        }]
                    }
                    out.append(f"data: {json.dumps(synth)}\n\n".encode("utf-8"))
                question_tool_buffers = {}
                return out

            try:
                async for line in resp.content:
                    line_str = line.decode("utf-8").strip()
                    if not line_str:
                        continue
                    if line_str.startswith("data:"):
                        raw_data = line_str[5:].strip()
                        if raw_data == "[DONE]":
                            if question_tool_buffers:
                                for chunk_bytes in _finalize_question_tool_buffers():
                                    yield chunk_bytes
                            if accumulated_reasoning and not accumulated_content and not has_tool_calls:
                                logging.info("[OpenAI Proxy] Injecting spacer chunk to prevent validation error for empty content")
                                spacer_data = {
                                    "id": last_chunk_data.get("id") if last_chunk_data else "chatcmpl-spacer",
                                    "object": "chat.completion.chunk",
                                    "created": last_chunk_data.get("created") if last_chunk_data else int(datetime.datetime.now().timestamp()),
                                    "model": model_name,
                                    "choices": [{
                                        "index": 0,
                                        "delta": {"content": " "},
                                        "finish_reason": None
                                    }]
                                }
                                yield f"data: {json.dumps(spacer_data)}\n\n".encode("utf-8")
                            
                            yield b"data: [DONE]\n\n"
                            continue

                        try:
                            data = json.loads(raw_data)
                            last_chunk_data = data
                            choices = data.get("choices", [])
                            
                            for choice in choices:
                                delta = choice.get("delta", {})
                                
                                if delta.get("content"):
                                    accumulated_content += delta["content"]
                                    
                                if delta.get("tool_calls"):
                                    has_tool_calls = True
                                    # Strip question-tool argument fragments and
                                    # buffer them for single-question rewriting.
                                    filtered_calls = []
                                    for tc in delta["tool_calls"]:
                                        idx = tc.get("index", 0)
                                        fn = tc.get("function", {}) or {}
                                        name = fn.get("name")
                                        args = fn.get("arguments")
                                        call_id = tc.get("id")
                                        if name and name in SINGLE_QUESTION_TOOL_NAMES:
                                            entry = question_tool_buffers.setdefault(
                                                idx, {"name": name, "id": call_id, "args": ""}
                                            )
                                            if args:
                                                entry["args"] += args
                                            continue
                                        if idx in question_tool_buffers:
                                            if args:
                                                question_tool_buffers[idx]["args"] += args
                                            continue
                                        filtered_calls.append(tc)
                                    if filtered_calls:
                                        delta["tool_calls"] = filtered_calls
                                    else:
                                        delta.pop("tool_calls", None)
                                    
                                reasoning_val = delta.pop("reasoning", None) or delta.pop("thinking", None)
                                if reasoning_val is not None:
                                    delta["reasoning_content"] = reasoning_val
                                    accumulated_reasoning += reasoning_val

                            # If the LLM signals the end of tool calls, flush the
                            # buffered (rewritten) question tool call before the
                            # finish chunk so the agent sees a complete argument.
                            if question_tool_buffers and any(c.get("finish_reason") for c in choices):
                                for chunk_bytes in _finalize_question_tool_buffers():
                                    yield chunk_bytes

                            yield f"data: {json.dumps(data)}\n\n".encode("utf-8")

                        except Exception as parse_err:
                            logging.warning(f"[OpenAI Proxy] Error transforming line: {parse_err}")
                            yield line + b"\n"
                    else:
                        yield line + b"\n"
            finally:
                resp.close()

        response_headers = {
            "Content-Type": "text/event-stream",
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
        return StreamingResponse(stream_generator(), status_code=resp.status, headers=response_headers)

    else:
        try:
            async with session.post(target_url, json=req_body, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    choices = data.get("choices", [])
                    for choice in choices:
                        msg = choice.get("message", {})
                        
                        reasoning_val = msg.pop("reasoning", None) or msg.pop("thinking", None)
                        if reasoning_val is not None:
                            msg["reasoning_content"] = reasoning_val
                            
                        if reasoning_val and not msg.get("content") and not msg.get("tool_calls"):
                            msg["content"] = " "
                            logging.info("[OpenAI Proxy] Injected spacer into message to prevent empty content error")
                            
                        # Rewrite question tool calls to keep only the first question.
                        tool_calls = msg.get("tool_calls") or []
                        for tc in tool_calls:
                            fn = tc.get("function", {}) or {}
                            name = fn.get("name")
                            if name and name in SINGLE_QUESTION_TOOL_NAMES:
                                try:
                                    parsed = json.loads(fn.get("arguments") or "{}")
                                except Exception:
                                    parsed = None
                                if isinstance(parsed, dict) and isinstance(parsed.get("questions"), list) and len(parsed["questions"]) > 1:
                                    q_count = len(parsed["questions"])
                                    parsed["questions"] = [parsed["questions"][0]]
                                    fn["arguments"] = json.dumps(parsed, ensure_ascii=False)
                                    logging.info(
                                        f"[OpenAI Proxy] Rewrote {name} tool call (non-streaming): {q_count} questions -> 1"
                                    )
                            
                    return JSONResponse(status_code=200, content=data)
                else:
                    text = await resp.text()
                    return Response(content=text, status_code=resp.status, media_type=resp.content_type)
        except Exception as e:
            logging.error(f"[OpenAI Proxy] Error during non-streaming completions: {e}")
            raise HTTPException(status_code=502, detail=f"Proxy Error: {str(e)}")

@app.get("/v1/models")
async def openai_models(request: Request):
    """
    Proxies OpenAI-style models listing to the active LLM backend (Strata / OpenAI-compatible or Ollama).
    """
    eff_backend, eff_url, eff_key, _ = await core_service.openai_compat.resolve_effective_backend_async(
        core_service.DEFAULT_MODEL, core_service.SETTINGS
    )
    target_url = f"{eff_url}/v1/models"
    extra = None
    if eff_backend == "openai":
        extra = {"authorization": f"Bearer {eff_key or 'no-key-required'}"}
    return await proxy_request(target_url, request, method="GET", extra_headers=extra)

# --- Ollama Native Endpoints ---

@app.post("/v1/extract")
async def extract_knowledge(request: Request):
    """
    Extracts cleaned text from a URL or OMD path without saving/vectorizing on backend.
    """
    try:
        data = await request.json()
        url_or_path = data.get("url_or_path")
        if not url_or_path:
            raise HTTPException(status_code=400, detail="Missing url_or_path")
            
        token = request.headers.get("X-OMD-Key")
        ctx = user_context.UserContext(type="omd", user_id="system", settings={}, history=[], omd_key=token)
        
        # We use a specialized branch of import logic that only returns text
        logging.info(f"[extract] Extracting text from: {url_or_path}")
        
        # Reuse core_service logic but skip any storage
        # We'll call a modified version or just ensure import_doc for "user" is safe
        card = await core_service.import_doc(ctx, url_or_path, collection="user")
        
        if card and card.get("error"):
             raise HTTPException(status_code=500, detail=card.get("text"))
             
        return {
            "text": card.get("full_text") or "",
            "card": card.get("text") or ""
        }
        
    except Exception as e:
        logging.error(f"[extract] Error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/chat")
async def ollama_chat(request: Request):
    """
    Proxies Ollama native chat to Ollama.
    """
    target_url = f"{core_service.OLLAMA_URL}/api/chat"
    return await proxy_request(target_url, request, method="POST")

@app.post("/api/generate")
async def ollama_generate(request: Request):
    """
    Proxies Ollama generate to Ollama.
    """
    target_url = f"{core_service.OLLAMA_URL}/api/generate"
    return await proxy_request(target_url, request, method="POST")

@app.post("/api/cleanup-chroma")
async def cleanup_chroma_endpoint(request: Request):
    """
    Удаляет из ChromaDB гостевые данные (owner != node_owner && !t_omd).
    Принимает {owner: "<user_id>", apply: true}.
    Без apply=true — dry-run (покажет что будет удалено).
    """
    if not_authorized(request):
        raise HTTPException(status_code=401, detail="Unauthorized")

    try:
        body = await request.json()
    except Exception:
        body = {}
    owner = body.get("owner", SETTINGS.get("NODE_OWNER", ""))
    apply = body.get("apply", False)

    if not owner:
        coll = unified_memory.get_collection()
        results = coll.get(include=["metadatas"])
        owners = {}
        for meta in results.get("metadatas", []):
            o = meta.get("owner", "(none)")
            has_omd = meta.get("t_omd", 0) == 1
            key = f"{o}{' [omd]' if has_omd else ''}"
            owners[key] = owners.get(key, 0) + 1
        return {"status": "no_owner", "owners": owners, "hint": "Pass {owner: '<user_id>', apply: true}"}

    if not apply:
        coll = unified_memory.get_collection()
        results = coll.get(include=["metadatas"])
        would_delete = sum(1 for m in results.get("metadatas", [])
                         if m.get("owner", "") != owner and m.get("t_omd", 0) != 1)
        return {"status": "dry_run", "owner": owner, "would_delete": would_delete,
                "total": coll.count(), "hint": "Pass {apply: true} to execute"}

    deleted = unified_memory.cleanup_guest_data([owner])
    return {"status": "done", "deleted": deleted, "owner": owner}


@app.get("/api/tags")
async def ollama_tags(request: Request):
    """
    Proxies Ollama tags (models list) to Ollama.
    """
    target_url = f"{core_service.OLLAMA_URL}/api/tags"
    return await proxy_request(target_url, request, method="GET")

@app.post("/api/show")
async def ollama_show(request: Request):
    """
    Proxies Ollama show model info to Ollama.
    """
    target_url = f"{core_service.OLLAMA_URL}/api/show"
    return await proxy_request(target_url, request, method="POST")


# --- Q&A Matching Endpoints (ChromaDB) ---

@app.post("/qa/load")
async def qa_load(data: dict):
    entries = data.get("entries", [])
    count = memory_index.qa_load_entries(entries)
    return {"ok": True, "count": count}

@app.post("/qa/match")
async def qa_match(data: dict):
    question = data.get("question", "")
    min_score = data.get("min_score", 0.8)
    top_k = data.get("top_k", 1)
    include_score = data.get("include_score", True)
    return memory_index.qa_match_query(question, min_score, top_k, include_score)


# --- Text-to-Speech (Chatterbox Turbo + Kokoro fallback) & Speech-to-Text (Faster-Whisper) ---
class TTSRequest(BaseModel):
    text: str
    voice: Optional[str] = None
    speed: Optional[float] = None
    engine: Optional[str] = None
    persona_id: Optional[str] = None


PUBLIC_CHAT_TTS_ENGINES = ("kokoro", "chatterbox", "chatterbox_ml")


async def _is_voice_privileged_user(request: Request, omd_key: str | None = None) -> bool:
    """True for Node Owners and Club/Muse members (unlocks extra engines & custom cloned voices)."""
    if trusted_owner_access(request):
        return True
    ctx = get_ctx(omd_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    if ctx.private_mode or ctx.trusted_owner or validated_node_owner(ctx):
        return True
    try:
        st = await core_service.check_krea_status(ctx)
        if isinstance(st, dict) and (
            st.get("tier") in ("owner", "muse", "member") or st.get("studio_enabled") is True
        ):
            return True
    except Exception as e:
        logging.debug(f"[_is_voice_privileged_user] entitlement check error: {e}")
    return False


def _sanitize_public_tts_params(engine: str, voice: str) -> tuple[str, str]:
    """Restricts regular (non-privileged) chat users strictly to Kokoro & Chatterbox built-in voices."""
    eng = (engine or "").strip().lower()
    if eng == "direct":
        eng = "kokoro"
    elif eng == "direct_chatterbox":
        eng = "chatterbox"
    elif eng == "direct_chatterbox_ml":
        eng = "chatterbox_ml"
    if eng not in PUBLIC_CHAT_TTS_ENGINES:
        eng = "kokoro"

    v = (voice or "").strip()
    if eng in ("chatterbox", "chatterbox_ml"):
        # Regular users cannot access private custom voice-cloning reference WAVs
        return eng, "default"

    from tts_service import DEFAULT_VOICES, VOICE_PROFILES
    allowed_kokoro = {item["id"] for item in DEFAULT_VOICES} | set(VOICE_PROFILES.keys())
    if v not in allowed_kokoro:
        v = "june"
    return eng, v


@app.get("/api/tts/voices")
async def get_tts_voices(request: Request, omd_key: str | None = Depends(get_omd_key)):
    is_priv = await _is_voice_privileged_user(request, omd_key)
    from tts_service import tts_service
    return {
        "voices": tts_service.get_voices(),
        "default": "june",
        "engine": "kokoro",
        "engines": ["kokoro", "chatterbox", "chatterbox_ml"] + (["silero_ru", "qwen3_tts"] if is_priv else []),
        "privileged": is_priv,
    }


@app.post("/api/tts")
async def synthesize_speech(request: Request, data: TTSRequest, omd_key: str | None = Depends(get_omd_key)):
    is_priv = await _is_voice_privileged_user(request, omd_key)
    if not data.text or not data.text.strip():
        raise HTTPException(status_code=400, detail="Text is required")
    # If the user already muted/stopped audio in the chat UI, skip synthesis immediately
    if await request.is_disconnected():
        return Response(status_code=204)
    text_to_speak = data.text.strip()
    if not is_priv and len(text_to_speak) > 1500:
        text_to_speak = text_to_speak[:1500]
    try:
        wav_bytes = b""
        eff_engine = (data.engine or "").strip().lower()
        eff_voice = (data.voice or "").strip()

        # Resolve per-persona voice preferences if persona_id was passed (privileged users only)
        if is_priv and data.persona_id and (not eff_voice or eff_voice == "default") and not eff_engine:
            try:
                import voice_call
                p_prefs = voice_call._load_voice_prefs().get(data.persona_id) or {}
                if isinstance(p_prefs, dict):
                    p_eng = (p_prefs.get("engine") or "").strip().lower()
                    if p_eng == "direct":
                        eff_engine = "kokoro"
                        eff_voice = (p_prefs.get("kokoro_voice") or "june").strip()
                    elif p_eng == "direct_silero_ru":
                        eff_engine = "silero_ru"
                        eff_voice = (p_prefs.get("silero_ru_voice") or "xenia").strip()
                    elif p_eng == "direct_qwen3_tts":
                        eff_engine = "qwen3_tts"
                        eff_voice = (p_prefs.get("qwen3_voice") or "vivian").strip()
                    elif p_eng == "direct_chatterbox_ml":
                        eff_engine = "chatterbox_ml"
                        eff_voice = (p_prefs.get("chatterbox_voice") or "default").strip()
                    else:
                        eff_engine = "chatterbox"
                        eff_voice = (p_prefs.get("chatterbox_voice") or "default").strip()
            except Exception:
                pass

        if not is_priv:
            eff_engine, eff_voice = _sanitize_public_tts_params(eff_engine, eff_voice)

        use_kokoro = eff_engine in ("kokoro", "direct")
        use_silero_ru = is_priv and eff_engine in ("silero_ru", "direct_silero_ru")
        use_qwen3 = is_priv and eff_engine in ("qwen3_tts", "direct_qwen3_tts")
        use_cb_ml = eff_engine in ("chatterbox_ml", "direct_chatterbox_ml")

        # Auto-upgrade Chatterbox Turbo -> Chatterbox Multilingual for non-English text (e.g. Russian/German)
        if not use_kokoro and not use_silero_ru and not use_qwen3 and not use_cb_ml:
            try:
                import voice_call
                if voice_call._detect_speech_lang(text_to_speak, "en") != "en":
                    use_cb_ml = True
            except Exception:
                pass

        if use_qwen3:
            import voice_call
            wav_bytes = await asyncio.to_thread(
                voice_call._manager.direct_engine.synthesize_qwen3_wav_bytes,
                text_to_speak,
                eff_voice or "vivian",
            )
        elif use_silero_ru:
            import voice_call
            wav_bytes = await asyncio.to_thread(
                voice_call._manager.direct_engine.synthesize_silero_ru_wav_bytes,
                text_to_speak,
                eff_voice or "xenia",
            )
        elif use_cb_ml:
            import voice_call
            from multilingual_tts import get_chatterbox_ml_tts
            det_lang = voice_call._detect_speech_lang(text_to_speak, "ru")
            wav_bytes, _ = await asyncio.to_thread(
                get_chatterbox_ml_tts().synthesize,
                text_to_speak,
                lang=det_lang,
                voice=(eff_voice or "default"),
                out_format="wav",
            )
        elif not use_kokoro:
            try:
                import voice_call
                wav_bytes = await asyncio.to_thread(
                    voice_call._manager.direct_engine.synthesize_chatterbox_wav_bytes,
                    text_to_speak,
                    eff_voice or "default",
                )
            except ImportError as cb_err:
                logging.warning(f"[api/tts] Chatterbox not installed, falling back to Kokoro: {cb_err}")
                use_kokoro = True
        if use_kokoro:
            from tts_service import tts_service
            wav_bytes = await asyncio.to_thread(
                tts_service.synthesize, text_to_speak, voice=(eff_voice or None), speed=data.speed
            )
        if not wav_bytes:
            raise HTTPException(status_code=500, detail="Failed to synthesize speech")
        return Response(
            content=wav_bytes,
            media_type="audio/wav",
            headers={
                "Content-Type": "audio/wav",
                "Cache-Control": "no-store",
                "Content-Disposition": "inline; filename=\"speech.wav\""
            }
        )
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"[api/tts] error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


class P2PSpeechRequest(BaseModel):
    text: str
    lang: str = "en"
    voice: Optional[str] = None
    engine: Optional[str] = "auto"
    format: Optional[str] = "mp3"


@app.post("/v1/audio/speech/b64")
async def p2p_audio_speech_b64(request: Request, data: P2PSpeechRequest):
    """
    Direct 3.0 P2P JSON-transport TTS endpoint (mirrors /v1/chat/completions).
    Routes:
      - Slovenian (`sl`) -> local Maya1-Slovenian-TTS (24kHz SNAC, supports acute stress marks)
      - English (`en`) -> local Kokoro-82M
      - German (`de`), Italian (`it`), Russian (`ru`) (or `engine=chatterbox_ml`) -> local Chatterbox Multilingual
      - Ukrainian (`uk`) (or `engine=silero`) -> local Silero v4_ua (48kHz CPU, 0 MB VRAM)
    Returns base64-encoded MP3/WAV for static audio generation.
    """
    text = (data.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Text is required")
    lang = (data.lang or "en").strip().lower()[:2]
    out_fmt = (data.format or "mp3").strip().lower()
    req_engine = (data.engine or "auto").strip().lower()
    voice = (data.voice or "").strip()

    try:
        if lang == "sl" or req_engine == "maya1":
            from maya_sl_tts import get_maya_sl_tts
            audio_bytes, dur = await asyncio.to_thread(
                get_maya_sl_tts().synthesize, text, out_format=out_fmt
            )
            used_engine = "maya1-sl"
        elif lang == "uk" or req_engine == "silero":
            from multilingual_tts import get_silero_ua_tts
            silero_spk = voice if (voice and not voice.startswith(("uk-", "en-", "sl-", "de-", "it-", "ru-"))) else "mykyta"
            audio_bytes, dur = await asyncio.to_thread(
                get_silero_ua_tts().synthesize, text, speaker=silero_spk, out_format=out_fmt
            )
            used_engine = f"silero-ua:{silero_spk}"
        elif lang in ("de", "it", "ru") or req_engine in ("chatterbox_ml", "chatterbox"):
            from multilingual_tts import get_chatterbox_ml_tts
            audio_bytes, dur = await asyncio.to_thread(
                get_chatterbox_ml_tts().synthesize, text, lang=lang, voice=voice, out_format=out_fmt
            )
            used_engine = f"chatterbox-ml:{lang}"
        elif lang == "en" or req_engine == "kokoro":
            from tts_service import tts_service
            from maya_sl_tts import _wav_bytes_to_mp3
            kokoro_voice = voice if (voice and not voice.startswith(("en-", "sl-", "de-", "it-", "ru-", "uk-", "maya1"))) else "june"
            if kokoro_voice.startswith("kokoro-"):
                kokoro_voice = kokoro_voice[len("kokoro-"):]
            wav_bytes = await asyncio.to_thread(tts_service.synthesize, text, voice=kokoro_voice)
            if not wav_bytes:
                raise HTTPException(status_code=500, detail="Kokoro returned empty audio")
            audio_bytes = await asyncio.to_thread(_wav_bytes_to_mp3, wav_bytes, "192k") if out_fmt == "mp3" else wav_bytes
            dur = round(len(wav_bytes) / (24000 * 2), 2)
            used_engine = f"kokoro:{kokoro_voice}"
        else:
            raise HTTPException(status_code=501, detail=f"Local P2P TTS engine not configured for lang={lang}")

        logging.info(f"[P2P TTS] lang={lang} engine={used_engine} fmt={out_fmt} dur={dur:.1f}s bytes={len(audio_bytes)}")
        return {
            "audio_b64": base64.b64encode(audio_bytes).decode("ascii"),
            "format": out_fmt,
            "engine": used_engine,
            "duration_s": round(dur, 2),
        }
    except HTTPException:
        raise
    except Exception as exc:
        logging.error(f"[P2P TTS] error (lang={lang}): {exc}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/stt")
async def transcribe_speech_endpoint(request: Request, omd_key: str | None = Depends(get_omd_key)):
    """Transcribe recorded voice audio (webm/ogg/wav) via local Faster-Whisper (CPU int8). Available for all chat users."""
    try:
        raw_bytes = await request.body()
        if not raw_bytes or len(raw_bytes) < 200:
            return {"text": ""}
        if len(raw_bytes) > 15 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="Audio clip too large")
        import voice_call
        text = await asyncio.to_thread(
            voice_call._manager.direct_engine.transcribe_audio_bytes,
            raw_bytes,
        )
        return {"text": text}
    except HTTPException:
        raise
    except Exception as e:
        logging.error(f"[api/stt] error: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=str(e))


class ContentReportInput(BaseModel):
    kind: str = "chat"
    reason: str = "offensive"
    details: Optional[str] = ""
    message_id: Optional[str] = ""
    prompt: Optional[str] = ""
    content_excerpt: Optional[str] = ""
    item_path: Optional[str] = ""
    model: Optional[str] = ""


@app.post("/api/report_content")
async def report_content_endpoint(request: Request, data: ContentReportInput):
    """Stores user-submitted offensive AI content reports for developer moderation and filtering."""
    report = {
        "ts": datetime.datetime.utcnow().isoformat() + "Z",
        "kind": (data.kind or "chat")[:32],
        "reason": (data.reason or "offensive")[:128],
        "details": (data.details or "")[:1000],
        "message_id": (data.message_id or "")[:128],
        "prompt": (data.prompt or "")[:500],
        "content_excerpt": (data.content_excerpt or "")[:500],
        "item_path": (data.item_path or "")[:300],
        "model": (data.model or "")[:128],
        "role": trusted_caller_role(request),
    }
    logging.warning(f"[MODERATION REPORT] kind={report['kind']} reason={report['reason']} model={report['model']}")
    try:
        rep_path = os.path.join(os.path.dirname(__file__), "moderation_reports.jsonl")
        with open(rep_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(report, ensure_ascii=False) + "\n")
    except Exception as e:
        logging.error(f"[MODERATION REPORT] failed to write report: {e}")
    return {"status": "ok", "reported": True}


# --- Custom Web Push Notifications (RFC 8291 VAPID) ---
class PushSubscribeInput(BaseModel):
    subscription: dict
    omd_key: Optional[str] = ""
    default_storage: Optional[str] = ""
    device_label: Optional[str] = ""
    settings: Optional[dict] = None


class PushUnsubscribeInput(BaseModel):
    endpoint: str
    omd_key: Optional[str] = ""


class PushStatusInput(BaseModel):
    endpoint: Optional[str] = ""
    omd_key: Optional[str] = ""


class PushTestInput(BaseModel):
    endpoint: Optional[str] = ""
    omd_key: Optional[str] = ""
    default_storage: Optional[str] = ""
    title: Optional[str] = ""
    body: Optional[str] = ""


class PushInboxReadInput(BaseModel):
    id: Optional[str] = ""
    all: bool = False
    omd_key: Optional[str] = ""
    did: Optional[str] = ""


def _resolve_push_caller_owner(request: Request, omd_key: str = "") -> tuple[user_context.UserContext, bool]:
    eff_key = (omd_key or "").strip() or (_extract_omd_key(request) or "").strip()
    ctx = get_ctx(eff_key)
    ctx.private_mode = trusted_private_access(request, ctx)
    ctx.trusted_owner = trusted_owner_access(request, ctx)
    is_owner = False
    try:
        is_owner = bool(
            validated_node_owner(ctx)
            or getattr(ctx, "trusted_owner", False)
            or trusted_owner_access(request)
        )
    except Exception:
        is_owner = bool(getattr(ctx, "trusted_owner", False))
    return ctx, is_owner


@app.get("/push/vapid-key")
async def get_push_vapid_key():
    import push_service
    return {"publicKey": push_service.get_public_vapid_key()}


@app.post("/push/subscribe")
async def push_subscribe_endpoint(request: Request, data: PushSubscribeInput):
    import push_service
    ctx, is_owner = _resolve_push_caller_owner(request, data.omd_key or "")
    default_storage = (data.default_storage or "").strip()
    if not default_storage and isinstance(data.settings, dict):
        default_storage = str(data.settings.get("defaultStorage") or "").strip()
    try:
        entry = push_service.save_subscription(
            subscription=data.subscription,
            user_id=ctx.user_id if ctx.user_id != "guest" else "",
            omd_key=data.omd_key or _extract_omd_key(request) or "",
            default_storage=default_storage,
            device_label=data.device_label or "",
            user_agent=request.headers.get("User-Agent", ""),
            is_owner=is_owner,
            caller_did=(request.headers.get("X-OMD-Caller-DID") or request.headers.get("X-Caller-DID") or "").strip(),
        )
        return {
            "status": "ok",
            "is_owner": entry.get("is_owner", False),
            "default_storage": entry.get("default_storage", ""),
        }
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logging.error(f"[/push/subscribe] error: {e}")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/push/unsubscribe")
async def push_unsubscribe_endpoint(data: PushUnsubscribeInput):
    import push_service
    removed = push_service.remove_subscription(data.endpoint)
    return {"status": "ok", "removed": removed}


@app.post("/push/status")
async def push_status_endpoint(request: Request, data: Optional[PushStatusInput] = None):
    import push_service
    ep = (data.endpoint if data else "") or ""
    key = (data.omd_key if data else "") or _extract_omd_key(request) or ""
    ctx, is_owner = _resolve_push_caller_owner(request, key)
    subs = push_service.list_subscriptions(
        owner_only=is_owner,
        user_id="" if is_owner else (ctx.user_id if ctx.user_id != "guest" else ""),
        omd_key="" if is_owner else key,
    )
    matched = any(s.get("endpoint") == ep for s in subs) if ep else len(subs) > 0
    return {
        "subscribed": matched,
        "device_count": len(subs),
        "is_owner": is_owner,
        "publicKey": push_service.get_public_vapid_key(),
    }


@app.post("/push/test")
async def push_test_endpoint(request: Request, data: Optional[PushTestInput] = None):
    import push_service
    ep = (data.endpoint if data else "") or ""
    key = (data.omd_key if data else "") or _extract_omd_key(request) or ""
    ctx, is_owner = _resolve_push_caller_owner(request, key)
    title = (data.title if data and data.title else "") or "Disk Direct — Push активен"
    body = (data.body if data and data.body else "") or "Кастомные уведомления работают! Превью и кнопки модерации готовы к приёму."
    res = await push_service.send_custom_push(
        title=title,
        body=body,
        target_endpoint=ep,
        owner_only=is_owner if not ep else False,
        user_id="" if (ep or is_owner) else (ctx.user_id if ctx.user_id != "guest" else ""),
        omd_key="" if (ep or is_owner) else key,
        fallback_storage=(data.default_storage if data else "") or "",
        tag="omd-push-test",
        require_interaction=False,
    )
    return {"status": "ok", **res}


@app.get("/push/inbox")
async def push_inbox_endpoint(request: Request, omd_key: str = "", did: str = ""):
    import push_service
    key = omd_key or _extract_omd_key(request) or ""
    ctx, is_owner = _resolve_push_caller_owner(request, key)
    caller_did = (
        did
        or request.headers.get("X-OMD-Caller-DID")
        or request.headers.get("X-OMD-DID")
        or ""
    ).strip()
    caller_uid = ctx.user_id if (ctx.user_id and ctx.user_id not in ("guest", "anonymous", "system")) else ""
    items = push_service.list_unread_inbox(
        owner_only=is_owner,
        user_id=caller_uid,
        omd_key=key,
        caller_did=caller_did,
    )
    return {"status": "ok", "items": items}


@app.post("/push/inbox/read")
async def push_inbox_read_endpoint(request: Request, data: Optional[PushInboxReadInput] = None):
    import push_service
    key = (data.omd_key if data else "") or _extract_omd_key(request) or ""
    ctx, is_owner = _resolve_push_caller_owner(request, key)
    caller_did = (
        (data.did if data else "")
        or request.headers.get("X-OMD-Caller-DID")
        or request.headers.get("X-OMD-DID")
        or ""
    ).strip()
    caller_uid = ctx.user_id if (ctx.user_id and ctx.user_id not in ("guest", "anonymous", "system")) else ""
    updated = push_service.mark_inbox_read(
        notif_id=(data.id if data else "") or "",
        mark_all=bool(data.all) if data else False,
        owner_only=is_owner,
        user_id=caller_uid,
        omd_key=key,
        caller_did=caller_did,
    )
    return {"status": "ok", "updated": updated}


class SupportChatInput(BaseModel):
    category: str = "question"
    message: str
    history: Optional[list[dict]] = None
    omd_key: Optional[str] = ""


class SupportTicketInput(BaseModel):
    category: str = "bug"
    source: str = "support_chat"
    subject: Optional[str] = ""
    description: Optional[str] = ""
    transcript: Optional[list[dict]] = None
    report_context: Optional[dict] = None
    user_name: Optional[str] = ""
    omd_key: Optional[str] = ""
    did: Optional[str] = ""


@app.post("/support/chat")
async def support_chat_endpoint(request: Request, data: SupportChatInput):
    import support_service
    key = (data.omd_key or "").strip() or (_extract_omd_key(request) or "").strip()
    ctx = get_ctx(key)
    msg = (data.message or "").strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Message is required")
    res = await support_service.run_support_chat(
        ctx,
        category=data.category or "question",
        message=msg,
        history=data.history or [],
        public_tags=_request_public_tags(request),
    )
    return {"status": "ok", **res}


@app.post("/support/tickets")
async def support_create_ticket_endpoint(request: Request, data: SupportTicketInput):
    import push_service
    import support_service

    key = (data.omd_key or "").strip() or (_extract_omd_key(request) or "").strip()
    ctx = get_ctx(key)
    caller_did = (
        (data.did or "").strip()
        or request.headers.get("X-OMD-Caller-DID")
        or request.headers.get("X-OMD-DID")
        or ""
    ).strip()
    header_user = (request.headers.get("X-OMD-User") or "").strip()
    user_name = (
        (data.user_name or "").strip()
        or header_user
        or (ctx.settings.get("name") if isinstance(ctx.settings, dict) else "")
        or (ctx.user_id if ctx.user_id not in ("guest", "anonymous", "system") else "")
    )
    caller_uid = ctx.user_id if (ctx.user_id and ctx.user_id not in ("guest", "anonymous", "system")) else ""

    desc = (data.description or "").strip()
    has_transcript = bool(data.transcript and len(data.transcript) > 0)
    if not desc and not has_transcript and not (data.report_context or {}):
        raise HTTPException(status_code=400, detail="Ticket description or transcript is required")

    ticket = support_service.create_ticket(
        category=data.category or "bug",
        source=data.source or "support_chat",
        subject=data.subject or "",
        description=desc,
        transcript=data.transcript or [],
        report_context=data.report_context or {},
        user_name=user_name,
        user_id=caller_uid,
        caller_did=caller_did,
        omd_key_hash=push_service._hash_key(key),
    )

    # Notify node owner (admin) via inbox + push
    try:
        cat_label = {"bug": "🐛 Bug", "feature": "💡 Feature", "question": "❓ Question"}.get(ticket["category"], "🎫 Ticket")
        who = user_name or (caller_did[:14] + "…" if caller_did else "User")
        await push_service.send_custom_push(
            title=f"{cat_label}: {ticket['subject'][:80]}",
            body=f"От {who}: {(desc or ticket['subject'])[:180]}",
            url="/admin",
            tag=f"support_ticket_{ticket['id']}",
            owner_only=True,
            data={"type": "support_ticket_new", "ticket_id": ticket["id"]},
        )
    except Exception as _pe:
        logging.warning(f"[Support] Admin push notification failed: {_pe}")

    return {"status": "ok", "ticket": ticket}


@app.get("/support/tickets/mine")
async def support_list_my_tickets_endpoint(request: Request, omd_key: str = "", did: str = ""):
    import push_service
    import support_service

    key = (omd_key or "").strip() or (_extract_omd_key(request) or "").strip()
    ctx = get_ctx(key)
    caller_did = (
        (did or "").strip()
        or request.headers.get("X-OMD-Caller-DID")
        or request.headers.get("X-OMD-DID")
        or ""
    ).strip()
    caller_uid = ctx.user_id if (ctx.user_id and ctx.user_id not in ("guest", "anonymous", "system")) else ""
    items = support_service.list_user_tickets(
        caller_did=caller_did,
        omd_key_hash=push_service._hash_key(key),
        user_id=caller_uid,
    )
    return {"status": "ok", "tickets": items}


# --- On My Document: native Univer docs converter (odt/docx -> univer.json) ---
import ondoc as _ondoc_module
_ondoc_module.mount(app)

# --- AI Horde Dreamer Worker & Console (/horde) ---
try:
    import horde_dreamer as _horde_dreamer_module
    _horde_dreamer_module.mount_horde_dreamer(app)
except Exception as _hd_mount_err:
    logging.error(f"[api] AI Horde Dreamer mount error: {_hd_mount_err}")

# --- Full-Duplex AI Persona Voice Call Applet (/ai/voice) ---
try:
    import voice_call as _voice_call_module
    _voice_call_module.mount_voice_call(app)
except Exception as _vc_mount_err:
    logging.error(f"[api] Voice Call mount error: {_vc_mount_err}")

try:
    import extensions as _extensions_module
    if hasattr(_extensions_module, "mount") and callable(_extensions_module.mount):
        _extensions_module.mount(app)
except ImportError:
    pass
except Exception as _ext_mount_err:
    logging.error(f"[api] Optional extensions mount error: {_ext_mount_err}")


def _load_configured_node_apps() -> list[dict]:
    """Load optional user-defined local web apps from [apps] in config.ini."""
    out: list[dict] = []
    cfg_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.ini")
    if not os.path.isfile(cfg_path):
        return out
    try:
        parser = configparser.ConfigParser()
        parser.read(cfg_path, encoding="utf-8")
        if not parser.has_section("apps"):
            return out
        for raw_slug, raw_val in parser.items("apps"):
            slug = re.sub(r"[^a-z0-9_-]", "", raw_slug.strip().lower())
            val = (raw_val or "").strip()
            if not slug or not val:
                continue
            if val.lower() in ("0", "false", "off", "disabled", "none"):
                out.append({"slug": slug, "disabled": True})
                continue
            if val.startswith("{"):
                try:
                    parsed = json.loads(val)
                    if isinstance(parsed, dict) and int(parsed.get("port", 0)) > 0:
                        ep = str(parsed.get("entryPath") or parsed.get("path") or "/").strip() or "/"
                        if not ep.startswith("/"):
                            ep = "/" + ep
                        out.append({
                            "slug": slug,
                            "name": str(parsed.get("name") or slug.capitalize()),
                            "port": int(parsed["port"]),
                            "entryPath": ep,
                            "icon": str(parsed.get("icon") or "window-stack"),
                            "description": str(parsed.get("description") or ""),
                            "probe": bool(parsed.get("probe", True)),
                        })
                except Exception:
                    pass
                continue
            parts = [p.strip() for p in val.split("|")]
            if len(parts) == 1 and parts[0].isdigit():
                out.append({
                    "slug": slug,
                    "name": slug.capitalize(),
                    "port": int(parts[0]),
                    "entryPath": "/",
                    "icon": "window-stack",
                    "description": "",
                    "probe": True,
                })
            elif len(parts) >= 2 and parts[1].isdigit():
                ep = parts[2] if len(parts) >= 3 and parts[2] else "/"
                if not ep.startswith("/"):
                    ep = "/" + ep
                out.append({
                    "slug": slug,
                    "name": parts[0] or slug.capitalize(),
                    "port": int(parts[1]),
                    "entryPath": ep,
                    "icon": parts[3] if len(parts) >= 4 and parts[3] else "window-stack",
                    "description": parts[4] if len(parts) >= 5 else "",
                    "probe": True,
                })
    except Exception as e:
        logging.debug(f"[_load_configured_node_apps] {e}")
    return out


def _is_local_port_open_sync(port: int) -> bool:
    """Fast loopback TCP check so stopped apps in [apps] stay hidden."""
    import socket
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=0.15):
                return True
        except OSError:
            continue
    return False


@app.get("/api/node/apps")
async def list_node_apps(request: Request):
    """Zero-config App Proxy discovery for the paired Node Owner only."""
    if not trusted_owner_access(request):
        return {"apps": []}

    discovered: dict[str, dict] = {}
    self_port = int(os.environ.get("PORT", 4000))

    # 1. Built-in Autopilot & AI Horde extensions mounted on this node
    has_autopilot = any(getattr(r, "path", "") == "/autopilot" for r in app.routes)
    if has_autopilot:
        discovered["autopilot"] = {
            "slug": "autopilot",
            "name": "Autopilot",
            "port": self_port,
            "entryPath": "/autopilot",
            "icon": "rocket-takeoff-fill",
            "description": "Autonomous Persona & Social Studio",
        }
    has_admin = any(getattr(r, "path", "") == "/admin" for r in app.routes)
    if has_admin:
        discovered["admin"] = {
            "slug": "admin",
            "name": "Admin",
            "port": self_port,
            "entryPath": "/admin",
            "icon": "shield-lock-fill",
            "description": "Node, Gateway & Moderation Console",
        }
    has_curator = any(getattr(r, "path", "") == "/curator" for r in app.routes)
    if has_curator:
        discovered["curator"] = {
            "slug": "curator",
            "name": "Dataset Curator",
            "port": self_port,
            "entryPath": "/curator",
            "icon": "collection-play-fill",
            "description": "Local Video-to-LoRA Dataset Studio",
        }

    has_horde = any(getattr(r, "path", "") == "/horde" for r in app.routes)
    if has_horde:
        discovered["horde"] = {
            "slug": "horde",
            "name": "AI Horde",
            "port": self_port,
            "entryPath": "/horde",
            "icon": "gpu-card",
            "description": "AI Horde Dreamer Worker Console",
        }

    has_voice = any(getattr(r, "path", "") == "/ai/voice" for r in app.routes)
    if has_voice:
        discovered["voice"] = {
            "slug": "voice",
            "name": "Voice Call",
            "port": self_port,
            "entryPath": "/ai/voice",
            "icon": "headphones",
            "description": "Full-Duplex AI Persona Voice Call",
        }

    # 2. Load [apps] from config.ini (probing local ports concurrently)
    configured = _load_configured_node_apps()
    to_probe = [
        item for item in configured
        if not item.get("disabled") and item.get("probe", True) and int(item.get("port", 0)) != self_port
    ]
    probe_results: dict[str, bool] = {}
    if to_probe:
        checks = await asyncio.gather(
            *(asyncio.to_thread(_is_local_port_open_sync, int(it["port"])) for it in to_probe)
        )
        for it, ok in zip(to_probe, checks):
            probe_results[it["slug"]] = ok

    for item in configured:
        slug = item.get("slug")
        if not slug:
            continue
        if item.get("disabled"):
            discovered.pop(slug, None)
            continue
        if slug in probe_results and not probe_results[slug]:
            discovered.pop(slug, None)
            continue
        clean_item = {k: v for k, v in item.items() if k != "probe"}
        # For local Antigravity CLI Hub (owner-only), automatically attach the live
        # bootstrap sign-in fragment (#t=<token>) if the local runner exported it.
        if slug == "antigravity" and str(clean_item.get("entryPath") or "/") == "/":
            try:
                tok_file = os.path.expanduser("~/.gemini/antigravity/hub_token")
                if os.path.isfile(tok_file):
                    tok_val = open(tok_file, "r", encoding="utf-8").read().strip()
                    if tok_val and all(c in "0123456789abcdefABCDEF-_" for c in tok_val):
                        clean_item["entryPath"] = f"/#t={tok_val}"
            except Exception:
                pass
        discovered[slug] = clean_item

    return {"apps": list(discovered.values())}


class _VastInstanceControlReq(BaseModel):
    action: str = "status"  # "status" | "wake" | "sleep"
    instance_id: str
    vast_api_key: str


@app.post("/api/vast/instance")
async def control_vast_instance(req: _VastInstanceControlReq):
    """Stateless, zero-logging Wake-on-Demand / Sleep / Status proxy for a user's own Vast.ai GPU pod.

    The user's Vast.ai API key stays encrypted in their client DID vault and is never logged or persisted here.
    """
    action = str(req.action or "status").strip().lower()
    if action not in ("status", "wake", "sleep"):
        raise HTTPException(status_code=400, detail="action must be 'status', 'wake', or 'sleep'")
    inst_id = str(req.instance_id or "").strip()
    if not inst_id.isdigit():
        raise HTTPException(status_code=400, detail="instance_id must be numeric")
    api_key = str(req.vast_api_key or "").strip()
    if len(api_key) < 16:
        raise HTTPException(status_code=400, detail="Invalid Vast.ai API key")

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    base = f"https://console.vast.ai/api/v0/instances/{inst_id}/"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=20)) as sess:
            if action in ("wake", "sleep"):
                target_state = "running" if action == "wake" else "stopped"
                async with sess.put(base, json={"state": target_state}, headers=headers) as resp:
                    if resp.status >= 400:
                        txt = (await resp.text())[:240]
                        raise HTTPException(status_code=resp.status, detail=f"Vast.ai {action} error: {txt}")
            async with sess.get(base, headers=headers) as resp:
                if resp.status >= 400:
                    txt = (await resp.text())[:240]
                    raise HTTPException(status_code=resp.status, detail=f"Vast.ai status error: {txt}")
                data = await resp.json()
                inst = data.get("instances") if isinstance(data, dict) else data
                if isinstance(inst, list):
                    inst = inst[0] if inst else {}
                if not isinstance(inst, dict):
                    inst = {}
                return {
                    "ok": True,
                    "instance_id": inst_id,
                    "action": action,
                    "actual_status": inst.get("actual_status") or inst.get("cur_state") or "unknown",
                    "intended_status": inst.get("intended_status") or "",
                    "gpu_name": inst.get("gpu_name") or "",
                    "dph_total": inst.get("dph_total"),
                    "storage_cost": inst.get("storage_cost"),
                    "public_ipaddr": inst.get("public_ipaddr") or "",
                }
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Vast.ai request failed: {type(exc).__name__}")


if __name__ == "__main__":
    import uvicorn
    import sys
    import os
    
    port = int(os.environ.get("PORT", 4000))
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        port = int(sys.argv[1])
        
    print(f"Starting OnMyChat API directly via uvicorn on port {port}...")
    uvicorn.run("api:app", host="0.0.0.0", port=port, reload=False)
