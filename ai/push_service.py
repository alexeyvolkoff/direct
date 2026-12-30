"""
Custom Rich Push Notification Service for OnMyChat, Svar PWA & OMD Native Mobile (Android/iOS).
Supports:
  1. Direct Peer-to-Peer Web Push (RFC 8291 VAPID) for desktop & mobile browsers / PWAs.
  2. Native Mobile Push (Android FCM HTTP v1 & iOS APNs HTTP/2) via OMD Push Relay on onmydisk.net,
     keeping Apple/Firebase developer credentials off self-hosted user nodes.
"""

import asyncio
import base64
import hashlib
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Optional
from urllib.parse import urlparse

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid
from pywebpush import WebPushException, webpush

logger = logging.getLogger("push_service")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VAPID_KEYS_PATH = os.path.join(BASE_DIR, "vapid_keys.json")
SUBSCRIPTIONS_PATH = os.path.join(BASE_DIR, "push_subscriptions.json")
INBOX_PATH = os.path.join(BASE_DIR, "push_inbox.json")
MAX_INBOX_ITEMS = 300

DEFAULT_NATIVE_RELAY_URL = os.environ.get("OMD_PUSH_RELAY_URL", "https://disk.direct:8765/api/push/native")
DEFAULT_PUBLIC_ORIGIN = os.environ.get("OMD_PUBLIC_ORIGIN", "https://disk.direct").rstrip("/")

_lock = threading.Lock()
_vapid_cache: Optional[dict[str, str]] = None
_local_node_meta_cache: Optional[tuple[str, str]] = None


def get_local_node_identity() -> tuple[str, str]:
    """Returns (primary_link_id, node_name) for the active P2P OnMyDisk node on this host."""
    global _local_node_meta_cache
    if _local_node_meta_cache is not None:
        return _local_node_meta_cache

    import configparser
    import glob
    import re
    import socket

    candidate_dirs: list[tuple[str, bool]] = []
    seen_dirs: set[str] = set()

    def _add_dir(path_str: str, from_running_proc: bool = False) -> None:
        norm = os.path.normpath(os.path.expanduser(path_str))
        if norm not in seen_dirs and os.path.isdir(norm):
            seen_dirs.add(norm)
            candidate_dirs.append((norm, from_running_proc))

    # 1. Inspect running `onmydisk` executables so dev/custom installs (e.g. Node/target/usr/bin/onmydisk)
    #    connected to disk.direct take priority over legacy /etc/onmydisk configs.
    for proc_exe in glob.glob("/proc/[0-9]*/exe"):
        try:
            exe = os.readlink(proc_exe)
            if os.path.basename(exe).startswith("onmydisk"):
                _add_dir(os.path.join(os.path.dirname(exe), "..", "..", "etc", "onmydisk"), True)
                _add_dir(os.path.join(os.path.dirname(exe), "..", "etc", "onmydisk"), True)
        except Exception:
            pass

    # 2. Standard & workspace locations
    _add_dir("~/projects/omd/onmydisk/Node/target/etc/onmydisk", False)
    _add_dir("~/.config/onmydisk", False)
    _add_dir("/etc/onmydisk", False)
    _add_dir("/root/.config/onmydisk", False)

    best_score = -1
    link_id = ""
    node_name = ""

    for cfg_dir, is_running in candidate_dirs:
        dir_link = ""
        dir_host = ""
        dir_server = ""
        has_paired_dids = False

        for fname in ("onmydisk.conf.user", "onmydisk.conf"):
            fpath = os.path.join(cfg_dir, fname)
            if not os.path.isfile(fpath):
                continue
            try:
                cp = configparser.ConfigParser(strict=False)
                cp.read(fpath)
                if "PairedDIDs" in cp and len(cp["PairedDIDs"]) > 0:
                    has_paired_dids = True
                if "Settings" in cp:
                    if not dir_link:
                        dir_link = (cp["Settings"].get("linkid", "") or cp["Settings"].get("nodeid", "")).strip()
                    if not dir_host:
                        dir_host = cp["Settings"].get("hostname", "").strip()
                    if not dir_server:
                        dir_server = cp["Settings"].get("server", "").strip()
                if "Network" in cp and not dir_server:
                    dir_server = cp["Network"].get("host", "").strip()
            except Exception:
                pass

        if not dir_link:
            continue

        score = 10
        if "direct.onmydisk" in dir_server.lower():
            score += 100
        if is_running:
            score += 50
        if has_paired_dids:
            score += 25

        if score > best_score:
            best_score = score
            link_id = dir_link
            if dir_host:
                node_name = dir_host

    if not link_id and os.path.exists("/tmp/onmydisk.log"):
        try:
            with open("/tmp/onmydisk.log", "r", errors="ignore") as f:
                content = f.read()
            m = re.search(r"Refreshing share root:.*with ID:\s*([A-Za-z0-9_-]{16,})", content, re.IGNORECASE)
            if m:
                link_id = m.group(1).strip()
        except Exception:
            pass

    if not node_name:
        try:
            node_name = socket.gethostname().strip()
        except Exception:
            node_name = ""

    _local_node_meta_cache = (link_id, node_name)
    return _local_node_meta_cache


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def ensure_vapid_keys() -> dict[str, str]:
    """Loads or generates ECDSA P-256 VAPID keypair on first use."""
    global _vapid_cache
    with _lock:
        if _vapid_cache:
            return _vapid_cache

        if os.path.isfile(VAPID_KEYS_PATH):
            try:
                with open(VAPID_KEYS_PATH, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if loaded.get("public_key") and loaded.get("private_key"):
                    _vapid_cache = loaded
                    return _vapid_cache
            except Exception as e:
                logger.warning(f"[WebPush] Failed reading {VAPID_KEYS_PATH}, regenerating: {e}")

        vapid = Vapid()
        vapid.generate_keys()
        raw_pub = vapid.public_key.public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        raw_priv = vapid.private_key.private_numbers().private_value.to_bytes(32, "big")
        keys_obj = {
            "public_key": _b64url_encode(raw_pub),
            "private_key": _b64url_encode(raw_priv),
            "subject": "mailto:admin@disk.direct",
            "created_at": int(time.time()),
        }
        tmp_path = VAPID_KEYS_PATH + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(keys_obj, f, indent=2)
        try:
            os.chmod(tmp_path, 0o600)
        except Exception:
            pass
        os.replace(tmp_path, VAPID_KEYS_PATH)
        _vapid_cache = keys_obj
        logger.info("[WebPush] Generated new VAPID keypair.")
        return _vapid_cache


def get_public_vapid_key() -> str:
    return ensure_vapid_keys()["public_key"]


def _load_subscriptions_unlocked() -> dict[str, dict[str, Any]]:
    if not os.path.isfile(SUBSCRIPTIONS_PATH):
        return {}
    try:
        with open(SUBSCRIPTIONS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception as e:
        logger.warning(f"[WebPush] Could not load subscriptions: {e}")
    return {}


def _save_subscriptions_unlocked(subs: dict[str, dict[str, Any]]) -> None:
    tmp_path = SUBSCRIPTIONS_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(subs, f, indent=2, ensure_ascii=False)
    try:
        os.chmod(tmp_path, 0o600)
    except Exception:
        pass
    os.replace(tmp_path, SUBSCRIPTIONS_PATH)


def _hash_key(omd_key: str) -> str:
    clean = (omd_key or "").strip()
    if not clean:
        return ""
    return hashlib.sha256(clean.encode("utf-8")).hexdigest()[:24]


def _normalize_relay_url(raw_url: str) -> str:
    url = str(raw_url or "").strip()
    if not url or "onmydisk.net" in url.lower() or "onmydisk.com" in url.lower():
        return DEFAULT_NATIVE_RELAY_URL
    return url


def _normalize_public_origin(raw_origin: str) -> str:
    origin = str(raw_origin or "").strip().rstrip("/")
    if not origin or "onmydisk.net" in origin.lower() or "onmydisk.com" in origin.lower():
        return DEFAULT_PUBLIC_ORIGIN
    return origin


def _load_inbox_unlocked() -> list[dict[str, Any]]:
    if not os.path.isfile(INBOX_PATH):
        return []
    try:
        with open(INBOX_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
    except Exception as e:
        logger.warning(f"[PushInbox] Could not load inbox: {e}")
    return []


def _save_inbox_unlocked(items: list[dict[str, Any]]) -> None:
    tmp_path = INBOX_PATH + ".tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(items[-MAX_INBOX_ITEMS:], f, indent=2, ensure_ascii=False)
    try:
        os.chmod(tmp_path, 0o600)
    except Exception:
        pass
    os.replace(tmp_path, INBOX_PATH)


def _normalize_did(did: str) -> str:
    clean = str(did or "").strip()
    if clean.startswith("did:gun:"):
        clean = clean[8:].strip()
    return clean


def _caller_reader_id(
    owner_only: bool = False,
    user_id: str = "",
    key_hash: str = "",
    caller_did: str = "",
) -> str:
    norm_did = _normalize_did(caller_did)
    if norm_did:
        return f"did:{norm_did}"
    if key_hash:
        return f"key:{key_hash}"
    if user_id and user_id not in ("guest", "anonymous", "system"):
        return f"uid:{user_id}"
    if owner_only:
        return "owner"
    return ""


def _matches_inbox_caller(
    item: dict[str, Any],
    owner_only: bool,
    user_id: str,
    key_hash: str,
    caller_did: str = "",
) -> bool:
    # Broadcast system announcements are visible to every caller (per-reader read_by tracking)
    if bool(item.get("broadcast", False)):
        return True
    # CRITICAL: owner_only items (e.g. Autopilot moderation & X replies) must NEVER
    # be returned to non-owner / guest / demo users.
    if bool(item.get("owner_only", True)):
        return bool(owner_only)

    norm_did = _normalize_did(caller_did)
    item_dids = {_normalize_did(d) for d in (item.get("target_dids") or []) if _normalize_did(d)}
    single_did = _normalize_did(item.get("target_did") or "")
    if single_did:
        item_dids.add(single_did)

    if norm_did and item_dids and norm_did in item_dids:
        return True
    if key_hash and item.get("omd_key_hash") and item.get("omd_key_hash") == key_hash:
        return True
    if user_id and user_id not in ("guest", "anonymous", "system") and item.get("user_id") == user_id:
        return True
    if owner_only:
        return not item.get("user_id") and not item.get("omd_key_hash") and not item_dids
    return False


def _is_inbox_item_read_for_caller(item: dict[str, Any], reader_id: str) -> bool:
    if bool(item.get("broadcast", False)):
        if not reader_id:
            return False
        read_by = item.get("read_by") or []
        return reader_id in read_by
    return bool(item.get("read", False))


def record_inbox_notification(
    payload_obj: dict[str, Any],
    owner_only: bool = False,
    user_id: str = "",
    omd_key: str = "",
    omd_key_hash: str = "",
    target_did: str = "",
    target_dids: Optional[list[str]] = None,
    broadcast: bool = False,
) -> dict[str, Any]:
    """Stores a notification in the node inbox so the app can surface unread items on startup."""
    tag = str(payload_obj.get("tag") or "").strip()
    now_ms = int(payload_obj.get("timestamp") or int(time.time() * 1000))
    norm_dids = sorted({
        _normalize_did(d)
        for d in ([target_did] + list(target_dids or []))
        if _normalize_did(d)
    })
    eff_key_hash = (omd_key_hash or "").strip() or _hash_key(omd_key)
    has_explicit_target = bool(broadcast or norm_dids or user_id or eff_key_hash)
    entry: dict[str, Any] = {
        "id": f"notif_{now_ms}_{uuid.uuid4().hex[:8]}",
        "title": str(payload_obj.get("title") or "Disk Direct"),
        "body": str(payload_obj.get("body") or ""),
        "image": str(payload_obj.get("image") or ""),
        "url": str(payload_obj.get("url") or "/"),
        "tag": tag,
        "actions": payload_obj.get("actions") or [],
        "data": payload_obj.get("data") or {},
        "timestamp": now_ms,
        "read": False,
        "read_by": [],
        "broadcast": bool(broadcast),
        "owner_only": bool(owner_only or (not has_explicit_target)),
        "user_id": user_id or "",
        "omd_key_hash": eff_key_hash,
        "target_did": norm_dids[0] if norm_dids else "",
        "target_dids": norm_dids,
    }
    with _lock:
        items = _load_inbox_unlocked()
        if tag and not broadcast:
            items = [
                it for it in items
                if not (
                    it.get("tag") == tag
                    and not it.get("read")
                    and it.get("omd_key_hash") == eff_key_hash
                    and it.get("target_did", "") == entry["target_did"]
                    and it.get("user_id", "") == entry["user_id"]
                )
            ]
        items.append(entry)
        _save_inbox_unlocked(items)
    return entry


def list_unread_inbox(
    owner_only: bool = False,
    user_id: str = "",
    omd_key: str = "",
    caller_did: str = "",
) -> list[dict[str, Any]]:
    key_hash = _hash_key(omd_key)
    reader_id = _caller_reader_id(owner_only=owner_only, user_id=user_id, key_hash=key_hash, caller_did=caller_did)
    with _lock:
        items = _load_inbox_unlocked()
    unread = [
        it for it in items
        if _matches_inbox_caller(it, owner_only, user_id, key_hash, caller_did=caller_did)
        and not _is_inbox_item_read_for_caller(it, reader_id)
    ]
    unread.sort(key=lambda x: int(x.get("timestamp") or 0), reverse=True)
    return unread


def mark_inbox_read(
    notif_id: str = "",
    mark_all: bool = False,
    owner_only: bool = False,
    user_id: str = "",
    omd_key: str = "",
    caller_did: str = "",
) -> int:
    key_hash = _hash_key(omd_key)
    reader_id = _caller_reader_id(owner_only=owner_only, user_id=user_id, key_hash=key_hash, caller_did=caller_did)
    clean_id = (notif_id or "").strip()
    updated = 0
    with _lock:
        items = _load_inbox_unlocked()
        for it in items:
            if not _matches_inbox_caller(it, owner_only, user_id, key_hash, caller_did=caller_did):
                continue
            if _is_inbox_item_read_for_caller(it, reader_id):
                continue
            if mark_all or (clean_id and it.get("id") == clean_id):
                if bool(it.get("broadcast", False)):
                    if reader_id:
                        rb = list(it.get("read_by") or [])
                        if reader_id not in rb:
                            rb.append(reader_id)
                            it["read_by"] = rb[-500:]
                            updated += 1
                else:
                    it["read"] = True
                    updated += 1
        if updated:
            _save_inbox_unlocked(items)
    return updated


def normalize_storage_prefix(default_storage: str) -> str:
    """Normalizes storage path like '/Laptop/OnMyChat/' -> 'Laptop/OnMyChat' for /p2p/<storage>/... URLs."""
    s = (default_storage or "").strip()
    if s.startswith("/p2p/"):
        s = s[5:]
    return s.strip("/")


def build_p2p_url(default_storage: str, rel_path: str) -> str:
    """Builds a clean /p2p/{defaultStorage}/{rel_path} URL."""
    rel = (rel_path or "").strip().lstrip("/")
    prefix = normalize_storage_prefix(default_storage)
    if prefix:
        return f"/p2p/{prefix}/{rel}" if rel else f"/p2p/{prefix}"
    return f"/p2p/{rel}" if rel else "/"


def save_subscription(
    subscription: dict[str, Any],
    user_id: str = "",
    omd_key: str = "",
    default_storage: str = "",
    device_label: str = "",
    user_agent: str = "",
    is_owner: bool = False,
    caller_did: str = "",
) -> dict[str, Any]:
    """Saves or updates either a browser Web Push subscription or a Capacitor Native Push subscription."""
    if not isinstance(subscription, dict):
        raise ValueError("Invalid subscription object")

    kind = str(subscription.get("kind") or "").strip().lower()
    platform = str(subscription.get("platform") or "").strip().lower()
    native_token = str(subscription.get("token") or "").strip()

    is_native = kind == "native" or (platform in ("android", "ios") and bool(native_token))
    now = int(time.time())

    if is_native:
        if platform not in ("android", "ios") or not native_token:
            raise ValueError("Native subscription requires platform ('android'|'ios') and token")
        endpoint = str(subscription.get("endpoint") or f"native://{platform}/{native_token}").strip()
        relay_url = _normalize_relay_url(subscription.get("relay_url") or "")
        public_origin = _normalize_public_origin(subscription.get("public_origin") or "")
        with _lock:
            subs = _load_subscriptions_unlocked()
            existing = subs.get(endpoint) or {}
            entry = {
                "kind": "native",
                "platform": platform,
                "token": native_token,
                "endpoint": endpoint,
                "relay_url": relay_url,
                "public_origin": public_origin,
                "user_id": user_id or existing.get("user_id") or "",
                "did": _normalize_did(caller_did) or _normalize_did(existing.get("did") or ""),
                "omd_key_hash": _hash_key(omd_key) or existing.get("omd_key_hash") or "",
                "default_storage": default_storage.strip() if default_storage and default_storage.strip() else (existing.get("default_storage") or ""),
                "device_label": (device_label or existing.get("device_label") or f"{platform.upper()} App")[:120],
                "user_agent": (user_agent or existing.get("user_agent") or "")[:240],
                "is_owner": bool(is_owner or existing.get("is_owner")),
                "created_at": existing.get("created_at") or now,
                "updated_at": now,
            }
            subs[endpoint] = entry
            _save_subscriptions_unlocked(subs)
        logger.info(f"[Push] Registered native {platform} subscription (owner={entry['is_owner']}, storage='{entry['default_storage']}', label='{entry['device_label']}')")
        return entry

    endpoint = str(subscription.get("endpoint") or "").strip()
    keys = subscription.get("keys")
    if not endpoint or not isinstance(keys, dict) or not keys.get("p256dh") or not keys.get("auth"):
        raise ValueError("Subscription must contain endpoint and keys (p256dh, auth)")

    with _lock:
        subs = _load_subscriptions_unlocked()
        existing = subs.get(endpoint) or {}
        entry = {
            "kind": "webpush",
            "endpoint": endpoint,
            "keys": {
                "p256dh": str(keys["p256dh"]),
                "auth": str(keys["auth"]),
            },
            "expirationTime": subscription.get("expirationTime"),
            "user_id": user_id or existing.get("user_id") or "",
            "did": _normalize_did(caller_did) or _normalize_did(existing.get("did") or ""),
            "omd_key_hash": _hash_key(omd_key) or existing.get("omd_key_hash") or "",
            "default_storage": default_storage.strip() if default_storage and default_storage.strip() else (existing.get("default_storage") or ""),
            "device_label": (device_label or existing.get("device_label") or "")[:120],
            "user_agent": (user_agent or existing.get("user_agent") or "")[:240],
            "is_owner": bool(is_owner or existing.get("is_owner")),
            "created_at": existing.get("created_at") or now,
            "updated_at": now,
        }
        subs[endpoint] = entry
        _save_subscriptions_unlocked(subs)
    logger.info(f"[WebPush] Registered subscription (owner={entry['is_owner']}, storage='{entry['default_storage']}', label='{entry['device_label']}')")
    return entry


def remove_subscription(endpoint: str) -> bool:
    ep = (endpoint or "").strip()
    if not ep:
        return False
    with _lock:
        subs = _load_subscriptions_unlocked()
        if ep in subs:
            subs.pop(ep, None)
            _save_subscriptions_unlocked(subs)
            logger.info("[Push] Unsubscribed endpoint.")
            return True
    return False


def list_subscriptions(
    owner_only: bool = False,
    user_id: str = "",
    omd_key: str = "",
    target_did: str = "",
    target_dids: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    key_hash = _hash_key(omd_key)
    norm_dids = {
        _normalize_did(d)
        for d in ([target_did] + list(target_dids or []))
        if _normalize_did(d)
    }
    with _lock:
        subs = list(_load_subscriptions_unlocked().values())
    out = []
    for s in subs:
        if owner_only and not s.get("is_owner"):
            continue
        if norm_dids:
            sub_did = _normalize_did(s.get("did") or "")
            sub_uid = _normalize_did(s.get("user_id") or "")
            if sub_did not in norm_dids and sub_uid not in norm_dids:
                continue
        if user_id and s.get("user_id") != user_id:
            if not (key_hash and s.get("omd_key_hash") == key_hash):
                continue
        elif key_hash and not owner_only and s.get("omd_key_hash") != key_hash:
            continue
        out.append(s)
    return out


def get_owner_default_storage() -> str:
    """Returns the most recently updated default_storage registered by an owner subscription."""
    owners = list_subscriptions(owner_only=True)
    if not owners:
        owners = list_subscriptions(owner_only=False)
    owners.sort(key=lambda x: x.get("updated_at") or 0, reverse=True)
    for s in owners:
        ds = (s.get("default_storage") or "").strip()
        if ds:
            return ds
    return ""


def _resolve_placeholder_storage(val: str, storage: str) -> str:
    if not val or "{defaultStorage}" not in val:
        return val
    norm = normalize_storage_prefix(storage)
    if norm:
        replaced = val.replace("/{defaultStorage}/", f"/{norm}/").replace("{defaultStorage}", norm)
    else:
        replaced = val.replace("/{defaultStorage}/", "/").replace("{defaultStorage}", "")
    return replaced


def _send_single_webpush_sync(sub_entry: dict[str, Any], payload_str: str, vapid_keys: dict[str, str], ttl: int = 86400) -> tuple[bool, int, str]:
    endpoint = sub_entry["endpoint"]
    parsed = urlparse(endpoint)
    aud = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme and parsed.netloc else ""
    claims = {
        "sub": vapid_keys.get("subject", "mailto:admin@disk.direct"),
    }
    if aud:
        claims["aud"] = aud

    sub_info = {
        "endpoint": endpoint,
        "keys": sub_entry["keys"],
    }
    try:
        resp = webpush(
            subscription_info=sub_info,
            data=payload_str,
            vapid_private_key=vapid_keys["private_key"],
            vapid_claims=claims,
            ttl=ttl,
            timeout=15,
            headers={"Urgency": "high"},
        )
        status = getattr(resp, "status_code", 201) or 201
        return True, int(status), ""
    except WebPushException as wpe:
        status = getattr(getattr(wpe, "response", None), "status_code", 0) or 0
        body = ""
        if getattr(wpe, "response", None) is not None:
            try:
                body = (wpe.response.text or "")[:240]
            except Exception:
                pass
        return False, int(status), body or str(wpe)[:240]
    except Exception as exc:
        return False, 0, str(exc)[:240]


def _send_single_native_push_sync(sub_entry: dict[str, Any], payload_obj: dict[str, Any]) -> tuple[bool, int, str]:
    """Forwards a native Android/iOS push payload to the OMD Push Relay (FCM HTTP v1 / APNs HTTP/2)."""
    relay_url = _normalize_relay_url(sub_entry.get("relay_url") or "")
    public_origin = _normalize_public_origin(sub_entry.get("public_origin") or "")
    platform = str(sub_entry.get("platform") or "").strip().lower()
    token = str(sub_entry.get("token") or "").strip()

    image_url = str(payload_obj.get("image") or "").strip()
    if image_url.startswith("/") and public_origin:
        image_url = f"{public_origin}{image_url}"

    actions = payload_obj.get("actions") or []
    category = "OMD_MODERATION" if any(a.get("action") == "approve" for a in actions if isinstance(a, dict)) else ""

    relay_body = {
        "platform": platform,
        "token": token,
        "title": payload_obj.get("title") or "Disk Direct",
        "body": payload_obj.get("body") or "",
        "image": image_url,
        "tag": payload_obj.get("tag") or "",
        "category": category,
        "actions": actions,
        "data": payload_obj.get("data") or {},
    }

    req_bytes = json.dumps(relay_body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        relay_url,
        data=req_bytes,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "OnMyChat-PushService/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw)
            except Exception:
                parsed = {}
            if parsed.get("ok") is False:
                st = int(parsed.get("status") or 502)
                return False, st, str(parsed.get("error") or raw)[:240]
            return True, int(resp.status or 200), ""
    except urllib.error.HTTPError as he:
        err_raw = ""
        try:
            err_raw = he.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        try:
            err_json = json.loads(err_raw)
            err_msg = str(err_json.get("error") or err_raw)[:240]
            if err_json.get("unregistered"):
                return False, 410, err_msg
        except Exception:
            err_msg = (err_raw or str(he))[:240]
        return False, int(he.code or 500), err_msg
    except Exception as exc:
        return False, 0, str(exc)[:240]


async def send_custom_push(
    title: str,
    body: str,
    image: str = "",
    image_rel_path: str = "",
    icon: str = "/customtheme/onmydisk.svg",
    badge: str = "/customtheme/onmydisk.svg",
    url: str = "/",
    tag: str = "",
    actions: Optional[list[dict[str, str]]] = None,
    data: Optional[dict[str, Any]] = None,
    require_interaction: bool = True,
    silent_when_focused: bool = False,
    owner_only: bool = False,
    user_id: str = "",
    omd_key: str = "",
    omd_key_hash: str = "",
    target_did: str = "",
    target_dids: Optional[list[str]] = None,
    broadcast: bool = False,
    target_endpoint: str = "",
    fallback_storage: str = "",
    skip_inbox: bool = False,
) -> dict[str, Any]:
    """
    Sends a custom Rich Push notification to matching subscribed devices (both Web Push & Native Mobile)
    and records a persistent in-app bell inbox entry (supporting broadcast, DID, user_id, and key_hash targeting).
    """
    vapid_keys = ensure_vapid_keys()
    local_link_id, local_node_name = get_local_node_identity()
    inbox_extra = dict(data or {})
    if local_link_id and not inbox_extra.get("node_link_id"):
        inbox_extra["node_link_id"] = local_link_id
    if local_node_name and not inbox_extra.get("node_name"):
        inbox_extra["node_name"] = local_node_name
    if target_endpoint:
        with _lock:
            all_map = _load_subscriptions_unlocked()
        sub = all_map.get(target_endpoint)
        targets = [sub] if sub else []
    else:
        targets = list_subscriptions(
            owner_only=owner_only,
            user_id=user_id,
            omd_key=omd_key,
            target_did=target_did,
            target_dids=target_dids,
        )

    effective_inbox_storage = fallback_storage or next(
        (str(s.get("default_storage") or "").strip() for s in targets if s.get("default_storage")),
        "",
    )
    inbox_image = image or (build_p2p_url(effective_inbox_storage, image_rel_path) if image_rel_path else "")
    inbox_entry = None
    if not skip_inbox:
        inbox_entry = record_inbox_notification(
            {
                "title": title or "Disk Direct",
                "body": body or "",
                "image": inbox_image,
                "url": _resolve_placeholder_storage(url or "/", effective_inbox_storage),
                "tag": tag or "",
                "actions": actions or [],
                "data": {**inbox_extra, **({"image": inbox_image} if inbox_image and not inbox_extra.get("image") else {})},
                "timestamp": int(time.time() * 1000),
            },
            owner_only=owner_only,
            user_id=user_id,
            omd_key=omd_key,
            omd_key_hash=omd_key_hash,
            target_did=target_did,
            target_dids=target_dids,
            broadcast=broadcast,
        )

    if not targets:
        return {
            "sent": 0,
            "failed": 0,
            "total": 0,
            "inbox_id": inbox_entry["id"] if inbox_entry else "",
            "detail": "Saved to in-app inbox (no push devices subscribed)",
        }

    sent = 0
    failed = 0
    stale_endpoints: list[str] = []
    errors: list[str] = []

    for sub in targets:
        dev_storage = (sub.get("default_storage") or fallback_storage or "").strip()
        resolved_image = image
        if not resolved_image and image_rel_path:
            resolved_image = build_p2p_url(dev_storage, image_rel_path)
        elif resolved_image:
            resolved_image = _resolve_placeholder_storage(resolved_image, dev_storage)

        resolved_url = _resolve_placeholder_storage(url or "/", dev_storage)
        local_link_id, local_node_name = get_local_node_identity()
        extra_data = dict(data or {})
        if local_link_id and not extra_data.get("node_link_id"):
            extra_data["node_link_id"] = local_link_id
        if local_node_name and not extra_data.get("node_name"):
            extra_data["node_name"] = local_node_name
        if dev_storage and not extra_data.get("default_storage"):
            extra_data["default_storage"] = dev_storage
        if resolved_image and not extra_data.get("image"):
            extra_data["image"] = resolved_image
        if inbox_entry:
            extra_data["inbox_id"] = inbox_entry["id"]

        payload_obj: dict[str, Any] = {
            "type": "custom_push",
            "title": title or "Disk Direct",
            "body": body or "",
            "icon": icon or "/customtheme/onmydisk.svg",
            "badge": badge or "/customtheme/onmydisk.svg",
            "url": resolved_url,
            "requireInteraction": bool(require_interaction),
            "silentWhenFocused": bool(silent_when_focused),
            "timestamp": int(time.time() * 1000),
            "data": extra_data,
        }
        if resolved_image:
            payload_obj["image"] = resolved_image
        if tag:
            payload_obj["tag"] = tag
        if actions:
            payload_obj["actions"] = actions

        is_native = sub.get("kind") == "native" or str(sub.get("endpoint") or "").startswith("native://")
        if is_native:
            ok, status_code, err_msg = await asyncio.to_thread(
                _send_single_native_push_sync, sub, payload_obj
            )
        else:
            payload_str = json.dumps(payload_obj, ensure_ascii=False)
            ok, status_code, err_msg = await asyncio.to_thread(
                _send_single_webpush_sync, sub, payload_str, vapid_keys
            )

        if ok:
            sent += 1
        else:
            failed += 1
            errors.append(f"HTTP {status_code}: {err_msg}")
            if status_code in (404, 410):
                stale_endpoints.append(sub["endpoint"])

    for ep in stale_endpoints:
        remove_subscription(ep)

    logger.info(f"[Push] Dispatched '{title}': sent={sent}, failed={failed}, pruned={len(stale_endpoints)}")
    return {
        "sent": sent,
        "failed": failed,
        "pruned": len(stale_endpoints),
        "total": len(targets),
        "inbox_id": inbox_entry["id"] if inbox_entry else "",
        "errors": errors[:3],
    }
