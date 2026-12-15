"""
p2p_fs.py — Pooled WebRTC P2P remote filesystem access for MCP / Craft document tools.

When a non-owner (or remote multi-node user) invokes file / Craft document tools
(`list_omd_files`, `read_omd_file`, `write_omd_file`, `create_document_from_template`,
`read_document`, `edit_document`, `convert_document`), their files do NOT live on the
AI node's local disk.

This module bridges those tools to the user's remote device over WebRTC (`p2p_client`):
- Reuses a SINGLE authenticated `DeviceClient` tunnel for the lifetime of an MCP request
  (cached on `ctx._p2p_fs_session` and closed in `finally`), avoiding repeated ICE
  handshakes and single-use consent-token exhaustion across multi-turn tool calls.
- Normalizes OMD paths (`/MyLaptop/Documents/invoice.docx` -> `/Documents/invoice.docx`)
  by stripping only the verified remote device prefix, never real share names.
- Returns raw `bytes` on read so `craft_service` can run its Rust CLIs inside a private
  `tempfile.TemporaryDirectory`, and writes edited/created `bytes` straight back over P2P.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import Any, Dict, List, Optional

import device_push as dp
import p2p_client

log = logging.getLogger("p2p_fs")

P2P_FS_TIMEOUT = 90.0
MAX_REMOTE_READ_BYTES = 60 * 1024 * 1024  # matches craft_service.MAX_DOC_BYTES


def _clean_scope_folder(folder: Any) -> str:
    """Normalize a scope folder; preserves '/' for root-scoped device_fs grants."""
    raw = str(folder or "").strip()
    if raw == "/":
        return "/"
    parts: List[str] = []
    for seg in raw.split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    return "/" + "/".join(parts) if parts else "/"


def resolve_p2p_fs_descriptor(ctx: Any) -> Optional[Dict[str, Any]]:
    """Pick the best remote P2P filesystem descriptor on `ctx`, or None if unavailable/local.

    Prefers `ctx.device_fs` (Work-mode full/share-scoped FS grant) over `ctx.device_push`
    (generated-folder grant). Never returns a descriptor pointing at the local AI node.
    """
    if ctx is None:
        return None

    for attr, default_mode in (("device_fs", "fs"), ("device_push", "push")):
        raw = getattr(ctx, attr, None)
        if not isinstance(raw, dict):
            continue
        if dp.is_local_target(raw, ctx):
            continue
        link_id = str(raw.get("linkId") or "").strip()
        token = str(raw.get("consentToken") or "").strip()
        if not link_id or not token:
            continue
        raw_folder = raw.get("folder")
        if default_mode == "push" and not str(raw_folder or "").strip():
            continue
        folder = _clean_scope_folder(raw_folder if raw_folder is not None else "/")
        return {
            "linkId": link_id,
            "consentToken": token,
            "folder": folder,
            "didPub": str(raw.get("didPub") or "").strip(),
            "deviceName": str(raw.get("deviceName") or "").strip(),
            "devicePrefix": str(raw.get("devicePrefix") or "").strip().strip("/"),
            "scopeMode": str(raw.get("scopeMode") or default_mode).strip().lower(),
        }
    return None


def has_p2p_fs(ctx: Any) -> bool:
    """True when `ctx` carries a usable remote P2P descriptor and an omd_key for signaling."""
    if ctx is None:
        return False
    if not str(getattr(ctx, "omd_key", "") or "").strip():
        return False
    return resolve_p2p_fs_descriptor(ctx) is not None


def _known_device_prefixes(desc: Dict[str, Any], ctx: Any = None) -> set[str]:
    """Lowercase leading path segments that represent the remote device itself (not a share)."""
    prefixes: set[str] = set()
    for key in ("deviceName", "devicePrefix", "linkId"):
        val = str(desc.get(key) or "").strip().strip("/").lower()
        if val and val != "private":
            prefixes.add(val)

    # Also infer device prefix from ctx.storage (e.g. "/MyLaptop/Documents/onmychat")
    # ONLY when storage has >= 2 segments, first segment is not "private", and it
    # does not collide with the first segment of the granted share folder.
    if ctx is not None:
        raw_storage = str(getattr(ctx, "storage", "") or "").strip()
        st_parts = [p for p in raw_storage.split("/") if p and p != "."]
        if len(st_parts) >= 2:
            first_low = st_parts[0].lower()
            scope_parts = [p for p in str(desc.get("folder") or "").split("/") if p and p != "."]
            scope_first = scope_parts[0].lower() if scope_parts else ""
            if first_low not in ("private", "documents", "data", "pictures", "videos", "music", "downloads") and first_low != scope_first:
                prefixes.add(first_low)
    return prefixes


def normalize_remote_device_path(
    path: str,
    desc: Dict[str, Any],
    ctx: Any = None,
    *,
    for_write: bool = False,
) -> str:
    """Convert an OMD virtual path (e.g. `/MyLaptop/Documents/a.docx`) into the
    device-relative path expected by `p2p-fs` RPCs (`/Documents/a.docx`).

    When operating under a narrow `device_push` grant (scopeMode == "push", jailed to
    `<share>/onmychat/generated`), writes outside that folder are placed cleanly as
    `<scope>/<basename>` instead of double-nesting `/<scope>/<device>/<folder>/<file>`.
    """
    parts: List[str] = []
    for seg in str(path or "").split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)

    device_prefixes = _known_device_prefixes(desc, ctx)
    if parts and parts[0].lower() in device_prefixes:
        parts = parts[1:]

    rel = "/" + "/".join(parts) if parts else "/"
    scope = _clean_scope_folder(desc.get("folder") or "/")

    if for_write and desc.get("scopeMode") == "push" and scope != "/":
        in_scope = (rel == scope) or rel.startswith(scope + "/")
        if not in_scope:
            base = os.path.basename(rel.rstrip("/"))
            if base:
                return f"{scope.rstrip('/')}/{base}"
            return scope

    return rel


def _is_path_in_scope(scope: str, target: str) -> bool:
    s = _clean_scope_folder(scope)
    t = _clean_scope_folder(target)
    if s == "/":
        return True
    return t == s or t.startswith(s + "/")


class P2PFsSession:
    """Lazy, reusable WebRTC P2P filesystem session bound to a single UserContext."""

    def __init__(self, omd_key: str, desc: Dict[str, Any]):
        self.omd_key = omd_key
        self.desc = desc
        self._client: Optional[p2p_client.P2PClient] = None
        self._device: Optional[p2p_client.DeviceClient] = None
        self._lock = asyncio.Lock()

    async def get_device(self) -> p2p_client.DeviceClient:
        async with self._lock:
            if self._device is not None and self._device.conn.state == "open":
                return self._device
            await self._reset_unlocked()
            from config import SETTINGS

            settings = p2p_client.P2PSettings.from_settings(SETTINGS)
            settings.token = self.omd_key
            self._client = p2p_client.P2PClient(settings)
            scope_path = self.desc["folder"]
            self._device = await asyncio.wait_for(
                self._client.device(
                    self.desc["linkId"],
                    self.desc["consentToken"],
                    did_pub=self.desc.get("didPub", ""),
                    scope_path=scope_path,
                    writable=True,
                ),
                timeout=P2P_FS_TIMEOUT,
            )
            log.info(
                "[p2p_fs] Opened session to %s (scope=%s, mode=%s)",
                self.desc["linkId"],
                scope_path,
                self.desc.get("scopeMode"),
            )
            return self._device

    async def _reset_unlocked(self) -> None:
        client = self._client
        self._client = None
        self._device = None
        if client is not None:
            try:
                await client.close()
            except Exception:
                pass

    async def close(self) -> None:
        async with self._lock:
            await self._reset_unlocked()


def _get_or_create_session(ctx: Any) -> P2PFsSession:
    desc = resolve_p2p_fs_descriptor(ctx)
    if not desc:
        raise p2p_client.P2PError("No active remote P2P device consent (device_fs/device_push)")
    omd_key = str(getattr(ctx, "omd_key", "") or "").strip()
    if not omd_key:
        raise p2p_client.P2PError("omd_key is required for P2P signaling")

    existing: Optional[P2PFsSession] = getattr(ctx, "_p2p_fs_session", None)
    if (
        existing is not None
        and existing.desc.get("linkId") == desc["linkId"]
        and existing.desc.get("consentToken") == desc["consentToken"]
    ):
        return existing

    session = P2PFsSession(omd_key, desc)
    setattr(ctx, "_p2p_fs_session", session)
    return session


async def close_session(ctx: Any) -> None:
    """Close any pooled P2P filesystem session attached to `ctx`."""
    if ctx is None:
        return
    session: Optional[P2PFsSession] = getattr(ctx, "_p2p_fs_session", None)
    if session is not None:
        setattr(ctx, "_p2p_fs_session", None)
        try:
            await session.close()
        except Exception as exc:
            log.debug("[p2p_fs] Error closing session: %s", exc)


async def list_dir(ctx: Any, path: str) -> List[Dict[str, Any]]:
    """List directory entries on the user's remote P2P device."""
    session = _get_or_create_session(ctx)
    remote_path = normalize_remote_device_path(path, session.desc, ctx, for_write=False)
    scope = session.desc["folder"]
    if not _is_path_in_scope(scope, remote_path):
        raise p2p_client.P2PAuthError(
            f"Path '{remote_path}' is outside the granted P2P scope '{scope}'"
        )
    device = await session.get_device()
    info = await asyncio.wait_for(device.list_dir(remote_path), timeout=P2P_FS_TIMEOUT)
    raw_files = info.get("files") or info.get("list") or []
    items: List[Dict[str, Any]] = []
    for entry in raw_files:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        if not name:
            continue
        is_dir = bool(entry.get("isDir")) or str(entry.get("type") or "").lower() in ("dir", "directory")
        items.append(
            {
                "name": name,
                "type": "dir" if is_dir else "file",
                "size": int(entry.get("size") or 0),
                "date": str(entry.get("lastModified") or entry.get("date") or ""),
            }
        )
    return items


async def read_file(ctx: Any, path: str, max_bytes: int = MAX_REMOTE_READ_BYTES) -> bytes:
    """Download raw bytes of a file from the user's remote P2P device."""
    session = _get_or_create_session(ctx)
    remote_path = normalize_remote_device_path(path, session.desc, ctx, for_write=False)
    scope = session.desc["folder"]
    if not _is_path_in_scope(scope, remote_path):
        raise p2p_client.P2PAuthError(
            f"Path '{remote_path}' is outside the granted P2P scope '{scope}'"
        )
    device = await session.get_device()
    data = await asyncio.wait_for(
        device.read_file(remote_path, max_bytes=max_bytes),
        timeout=P2P_FS_TIMEOUT,
    )
    log.info("[p2p_fs] Read %d bytes from %s on %s", len(data), remote_path, session.desc["linkId"])
    return data


async def write_file(ctx: Any, path: str, data: bytes) -> str:
    """Upload raw bytes of a file to the user's remote P2P device."""
    if not data:
        raise ValueError(f"Refusing to write empty file '{path}'")
    session = _get_or_create_session(ctx)
    remote_path = normalize_remote_device_path(path, session.desc, ctx, for_write=True)
    scope = session.desc["folder"]
    if not _is_path_in_scope(scope, remote_path):
        raise p2p_client.P2PAuthError(
            f"Path '{remote_path}' is outside the granted P2P scope '{scope}'"
        )
    device = await session.get_device()
    parent_dir = os.path.dirname(remote_path.rstrip("/"))
    if parent_dir and parent_dir != "/":
        await asyncio.wait_for(device.ensure_dir(parent_dir), timeout=P2P_FS_TIMEOUT)
    await asyncio.wait_for(device.write_file(remote_path, bytes(data)), timeout=P2P_FS_TIMEOUT)
    log.info("[p2p_fs] Wrote %d bytes to %s on %s", len(data), remote_path, session.desc["linkId"])
    return remote_path
