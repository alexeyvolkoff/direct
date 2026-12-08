"""
Support Chat (ephemeral RAG over Direct / OMD 3.0 docs) & Persistent Support Tickets.

Tickets can be created from:
  - Ephemeral Support Chat with June (bug / question / feature)
  - In-chat "Report a bug" modal on assistant messages or generated images

Admin resolves tickets in /admin, which dispatches both Web/Mobile Push (if subscribed)
and a persistent in-app notification bell entry matched by DID / omd_key_hash / user_id.
"""

from __future__ import annotations

import datetime
import json
import logging
import os
import re
import threading
import time
import uuid
from typing import Any, Optional

logger = logging.getLogger("support_service")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
TICKETS_PATH = os.path.join(BASE_DIR, "support_tickets.json")
MAX_TICKETS = 2000

VALID_CATEGORIES = ("bug", "question", "feature")
VALID_SOURCES = ("support_chat", "chat_message_report", "chat_image_report")
VALID_STATUSES = ("open", "in_progress", "resolved", "closed")

_lock = threading.Lock()


def _normalize_did(did: str) -> str:
    clean = str(did or "").strip()
    if clean.startswith("did:gun:"):
        clean = clean[8:].strip()
    return clean


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def _load_tickets_unlocked() -> list[dict[str, Any]]:
    if not os.path.isfile(TICKETS_PATH):
        return []
    try:
        with open(TICKETS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
    except Exception as e:
        logger.warning(f"[Support] Failed to load tickets: {e}")
    return []


def _save_tickets_unlocked(items: list[dict[str, Any]]) -> None:
    tmp_path = TICKETS_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(items[-MAX_TICKETS:], f, indent=2, ensure_ascii=False)
    try:
        os.chmod(tmp_path, 0o600)
    except Exception:
        pass
    os.replace(tmp_path, TICKETS_PATH)


def create_ticket(
    *,
    category: str = "bug",
    source: str = "support_chat",
    subject: str = "",
    description: str = "",
    transcript: Optional[list[dict[str, Any]]] = None,
    report_context: Optional[dict[str, Any]] = None,
    user_name: str = "",
    user_id: str = "",
    caller_did: str = "",
    omd_key_hash: str = "",
) -> dict[str, Any]:
    cat = (category or "bug").strip().lower()
    if cat not in VALID_CATEGORIES:
        cat = "bug"
    src = (source or "support_chat").strip().lower()
    if src not in VALID_SOURCES:
        src = "support_chat"

    clean_transcript: list[dict[str, str]] = []
    for item in (transcript or [])[-30:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "user").strip().lower()
        if role not in ("user", "assistant", "system"):
            role = "user"
        content = str(item.get("content") or "").strip()[:4000]
        if content:
            clean_transcript.append({"role": role, "content": content})

    clean_desc = str(description or "").strip()[:4000]
    clean_subj = str(subject or "").strip()[:180]
    if not clean_subj:
        if clean_desc:
            clean_subj = clean_desc.splitlines()[0][:120]
        else:
            first_user = next((m["content"] for m in clean_transcript if m["role"] == "user"), "")
            clean_subj = first_user.splitlines()[0][:120] if first_user else f"{cat.title()} ticket"

    clean_ctx: dict[str, Any] = {}
    if isinstance(report_context, dict):
        for k, limit in (
            ("original_prompt", 4000),
            ("assistant_response", 4000),
            ("image_prompt", 2000),
            ("image_title", 300),
            ("image_path", 500),
            ("model", 200),
            ("intent", 100),
            ("chat_id", 150),
            ("message_id", 150),
            ("content_mode", 40),
            ("ai_provider", 60),
            ("app_url", 300),
            ("user_agent", 300),
        ):
            v = report_context.get(k)
            if v is not None and str(v).strip():
                clean_ctx[k] = str(v).strip()[:limit]
        if report_context.get("consent_given") is not None:
            clean_ctx["consent_given"] = bool(report_context.get("consent_given"))
            clean_ctx["consent_at"] = str(report_context.get("consent_at") or _now_iso())

    now_iso = _now_iso()
    norm_did = _normalize_did(caller_did)
    ticket: dict[str, Any] = {
        "id": f"tkt_{int(time.time())}_{uuid.uuid4().hex[:6]}",
        "category": cat,
        "source": src,
        "status": "open",
        "subject": clean_subj,
        "description": clean_desc,
        "transcript": clean_transcript,
        "report_context": clean_ctx,
        "user": {
            "name": str(user_name or "").strip()[:120],
            "user_id": str(user_id or "").strip()[:120],
            "did": norm_did,
            "omd_key_hash": str(omd_key_hash or "").strip()[:64],
        },
        "created_at": now_iso,
        "updated_at": now_iso,
        "admin_reply": "",
        "resolved_at": "",
        "notified_at": "",
    }

    with _lock:
        items = _load_tickets_unlocked()
        items.append(ticket)
        _save_tickets_unlocked(items)

    logger.info(
        f"[Support] Created ticket {ticket['id']} cat={cat} src={src} "
        f"user={ticket['user']['name'] or ticket['user']['user_id'] or norm_did[:12]}"
    )
    return ticket


def list_tickets(status: str = "", category: str = "") -> tuple[list[dict[str, Any]], dict[str, int]]:
    with _lock:
        items = _load_tickets_unlocked()

    summary = {"open": 0, "in_progress": 0, "resolved": 0, "closed": 0, "total": len(items)}
    for t in items:
        st = str(t.get("status") or "open").lower()
        if st in summary:
            summary[st] += 1

    st_f = (status or "").strip().lower()
    cat_f = (category or "").strip().lower()
    filtered = []
    for t in items:
        if st_f and st_f != "all" and str(t.get("status") or "open").lower() != st_f:
            continue
        if cat_f and cat_f != "all" and str(t.get("category") or "bug").lower() != cat_f:
            continue
        filtered.append(t)

    filtered.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return filtered, summary


def list_user_tickets(
    *,
    caller_did: str = "",
    omd_key_hash: str = "",
    user_id: str = "",
) -> list[dict[str, Any]]:
    norm_did = _normalize_did(caller_did)
    clean_kh = (omd_key_hash or "").strip()
    clean_uid = (user_id or "").strip()
    if clean_uid in ("guest", "anonymous", "system"):
        clean_uid = ""
    if not norm_did and not clean_kh and not clean_uid:
        return []

    with _lock:
        items = _load_tickets_unlocked()

    out = []
    for t in items:
        u = t.get("user") or {}
        u_did = _normalize_did(u.get("did") or "")
        u_kh = str(u.get("omd_key_hash") or "").strip()
        u_uid = str(u.get("user_id") or "").strip()
        matched = (
            (norm_did and u_did and norm_did == u_did)
            or (clean_kh and u_kh and clean_kh == u_kh)
            or (clean_uid and u_uid and clean_uid == u_uid)
        )
        if not matched:
            continue
        out.append({
            "id": t.get("id", ""),
            "category": t.get("category", "bug"),
            "source": t.get("source", "support_chat"),
            "status": t.get("status", "open"),
            "subject": t.get("subject", ""),
            "description": t.get("description", ""),
            "admin_reply": t.get("admin_reply", ""),
            "created_at": t.get("created_at", ""),
            "updated_at": t.get("updated_at", ""),
            "resolved_at": t.get("resolved_at", ""),
        })
    out.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return out[:50]


def get_ticket(ticket_id: str) -> Optional[dict[str, Any]]:
    tid = (ticket_id or "").strip()
    if not tid:
        return None
    with _lock:
        for t in _load_tickets_unlocked():
            if t.get("id") == tid:
                return dict(t)
    return None


def update_ticket(
    ticket_id: str,
    *,
    status: str = "",
    admin_reply: Optional[str] = None,
    mark_notified: bool = False,
) -> Optional[dict[str, Any]]:
    tid = (ticket_id or "").strip()
    if not tid:
        return None
    now_iso = _now_iso()
    updated_item: Optional[dict[str, Any]] = None
    with _lock:
        items = _load_tickets_unlocked()
        for t in items:
            if t.get("id") != tid:
                continue
            if status:
                st = status.strip().lower()
                if st in VALID_STATUSES:
                    t["status"] = st
                    if st == "resolved" and not t.get("resolved_at"):
                        t["resolved_at"] = now_iso
            if admin_reply is not None:
                t["admin_reply"] = str(admin_reply).strip()[:4000]
            if mark_notified:
                t["notified_at"] = now_iso
            t["updated_at"] = now_iso
            updated_item = dict(t)
            break
        if updated_item is not None:
            _save_tickets_unlocked(items)
    return updated_item


def delete_ticket(ticket_id: str) -> bool:
    tid = (ticket_id or "").strip()
    if not tid:
        return False
    with _lock:
        items = _load_tickets_unlocked()
        next_items = [t for t in items if t.get("id") != tid]
        if len(next_items) == len(items):
            return False
        _save_tickets_unlocked(next_items)
    return True


async def run_support_chat(
    ctx,
    *,
    category: str,
    message: str,
    history: Optional[list[dict[str, Any]]] = None,
    public_tags: Optional[list[str]] = None,
) -> dict[str, Any]:
    """
    Ephemeral support chat with June backed by Direct / OMD 3.0 public documentation RAG.
    Never writes to chat history and never accesses private/personal files.
    """
    import core_service
    import unified_memory

    cat = (category or "question").strip().lower()
    if cat not in VALID_CATEGORIES:
        cat = "question"
    query = (message or "").strip()
    if not query:
        return {"reply": "", "recommend_ticket": False, "sources": []}

    # 1. Gather public Direct / OMD 3.0 documentation chunks from unified ChromaDB
    support_pub_tags = list(dict.fromkeys(
        ["omd", "direct", "docs", "guide", "p2p", "webrtc", "public"]
        + [str(t).strip().lower() for t in (public_tags or []) if str(t).strip()]
    ))

    # Combine recent user message with previous user turn for better follow-up retrieval
    rag_query = query
    if history:
        prev_user_msgs = [
            str(m.get("content") or "").strip()
            for m in history[-4:]
            if isinstance(m, dict) and str(m.get("role") or "") == "user" and str(m.get("content") or "").strip()
        ]
        if prev_user_msgs and len(query) < 80:
            rag_query = f"{prev_user_msgs[-1]} {query}"

    hits: list[dict[str, Any]] = []
    try:
        primary_hits = unified_memory.search_for_rag(
            rag_query,
            private_mode=False,
            top_k=10,
            tags_filter=None,
            public_tags=support_pub_tags,
        )
        for r in primary_hits:
            if not unified_memory._is_record_allowed_public(r, public_tags=support_pub_tags):
                continue
            hits.append(r)
    except Exception as e:
        logger.warning(f"[SupportChat] RAG search error: {e}")

    kb_lines: list[str] = []
    sources: list[dict[str, str]] = []
    seen_docs: set[str] = set()
    for r in hits[:8]:
        doc_id = str(r.get("document_id") or "").strip()
        title = str(r.get("title") or (doc_id.split("/")[-1] if doc_id else "Direct Docs")).strip()
        text = str(r.get("text") or "").strip()
        if not text:
            continue
        kb_lines.append(f"- [{title}] {text[:700]}")
        src_key = doc_id or title
        if src_key not in seen_docs:
            seen_docs.add(src_key)
            sources.append({"title": title, "path": doc_id})

    kb_block = "\n".join(kb_lines) if kb_lines else "(No directly matching documentation snippets found.)"

    cat_guidance = {
        "bug": (
            "The user selected **Bug Report**. Check if this is a known configuration step or quick workaround "
            "from the docs. If it looks like a real bug, crash, missing feature, or server/client error, "
            "acknowledge it clearly, tell them what diagnostics help, and explicitly recommend clicking "
            "'Apply support ticket' so the engineering team can investigate and fix it."
        ),
        "question": (
            "The user selected **Question**. Answer clearly and concisely using ONLY the verified Direct / OMD 3.0 "
            "documentation below. If the docs answer the question completely, tell them they can close the support "
            "window if everything is clear. If the docs do not cover their question or it needs human assistance, "
            "state that honestly and recommend clicking 'Apply support ticket'."
        ),
        "feature": (
            "The user selected **Feature Request**. Check if the capability already exists in Direct / OMD 3.0 docs "
            "and explain how to use it if so. Otherwise, thank them for the idea and explicitly recommend clicking "
            "'Apply support ticket' so it goes straight into the team's backlog."
        ),
    }[cat]

    system_prompt = (
        "You are June, the official technical support assistant for the **Direct** platform "
        "(disk.direct, ai-agent.direct, On My Disk 3.0, P2P WebRTC storage, AI Node, Ollama/Strata, AI Horde, Creative Studio).\n"
        "RULES:\n"
        "1. Always respond strictly in the SAME language the user writes in.\n"
        "2. Base technical answers ONLY on the Direct / OMD 3.0 Knowledge Base snippets below. Never invent menus, flags, or undocumented features.\n"
        "3. Be concise, practical, and friendly.\n"
        "4. ALWAYS end your message by making it crystal clear to the user whether:\n"
        "   - You answered/resolved it yourself (they can close Support if that helped), OR\n"
        "   - You recommend submitting a support ticket using the 'Apply support ticket' button.\n"
        "5. On the very last line of your output, append EXACTLY one machine-readable tag (and nothing after it):\n"
        "   [RECOMMEND_TICKET: YES]\n"
        "   or\n"
        "   [RECOMMEND_TICKET: NO]\n"
        f"\nCATEGORY GUIDANCE:\n{cat_guidance}\n"
        f"\nDIRECT / OMD 3.0 KNOWLEDGE BASE:\n{kb_block}"
    )

    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    for item in (history or [])[-10:]:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "").strip().lower()
        content = str(item.get("content") or "").strip()
        if role in ("user", "assistant") and content:
            messages.append({"role": role, "content": content[:3000]})
    messages.append({"role": "user", "content": query[:3000]})

    model = core_service.get_llm_model(ctx, "work")
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": 0.3, "num_predict": 1024},
    }

    reply_text = ""
    try:
        res = await core_service.llm_request(payload)
        if isinstance(res, dict):
            reply_text = str((res.get("message") or {}).get("content") or "").strip()
    except Exception as e:
        logger.error(f"[SupportChat] LLM call failed: {e}")

    if not reply_text:
        return {
            "reply": (
                "I couldn't reach the support assistant model right now. "
                "Please click **Apply support ticket** below so the team receives your message directly."
            ),
            "recommend_ticket": True,
            "sources": sources,
        }

    recommend_ticket = cat in ("bug", "feature")
    m = re.search(r"\[RECOMMEND_TICKET:\s*(YES|NO)\]\s*$", reply_text, flags=re.IGNORECASE)
    if m:
        recommend_ticket = m.group(1).upper() == "YES"
        reply_text = reply_text[:m.start()].rstrip()

    return {
        "reply": reply_text,
        "recommend_ticket": recommend_ticket,
        "sources": sources,
    }
