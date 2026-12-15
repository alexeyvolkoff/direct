import asyncio
import os
import sys
import zipfile
from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

AI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if AI_DIR not in sys.path:
    sys.path.insert(0, AI_DIR)

import core_service
import craft_service
import p2p_fs
from user_context import UserContext


def _make_guest_ctx(storage: str = "", device_fs: dict | None = None, device_push: dict | None = None) -> UserContext:
    ctx = UserContext(
        type="omd",
        user_id="guest_user",
        settings={"name": "Guest"},
        history=[],
        omd_key="test_omd_key_123456",
        storage=storage,
        private_mode=False,
        device_push=device_push,
        device_fs=device_fs,
    )
    ctx.trusted_owner = False
    return ctx


class _FakeRemoteDevice:
    """In-memory mock of p2p_client.DeviceClient for testing P2P FS flows."""

    def __init__(self, initial_files: dict[str, bytes] | None = None):
        self.files: dict[str, bytes] = dict(initial_files or {})
        self.dirs: set[str] = {"/"}
        self.conn = MagicMock(state="open")
        self.calls: list[tuple[str, str]] = []

    async def list_dir(self, path: str) -> dict:
        self.calls.append(("list_dir", path))
        prefix = path.rstrip("/")
        entries = []
        seen = set()
        for fpath, data in self.files.items():
            if not fpath.startswith((prefix + "/") if prefix else "/"):
                continue
            rest = fpath[len(prefix) + 1:] if prefix else fpath.lstrip("/")
            if "/" not in rest and rest and rest not in seen:
                seen.add(rest)
                entries.append({
                    "name": rest,
                    "isDir": False,
                    "size": len(data),
                    "lastModified": "2026-12-15T12:00:00Z",
                })
        return {"files": entries}

    async def read_file(self, path: str, max_bytes: int | None = None) -> bytes:
        self.calls.append(("read_file", path))
        if path not in self.files:
            raise FileNotFoundError(f"Remote file not found: {path}")
        return self.files[path]

    async def ensure_dir(self, path: str) -> None:
        self.calls.append(("ensure_dir", path))
        self.dirs.add(path)

    async def write_file(self, path: str, data: bytes) -> None:
        self.calls.append(("write_file", path))
        self.files[path] = bytes(data)


def test_normalize_remote_device_path_strips_device_preserves_share():
    desc_fs = {
        "linkId": "remote-link-1",
        "consentToken": "tok-1",
        "folder": "/",
        "deviceName": "MyLaptop",
        "devicePrefix": "MyLaptop",
        "scopeMode": "fs",
    }
    ctx = _make_guest_ctx(storage="/MyLaptop/Documents", device_fs=desc_fs)

    assert p2p_fs.normalize_remote_device_path("/MyLaptop/Documents/invoice.docx", desc_fs, ctx) == "/Documents/invoice.docx"
    assert p2p_fs.normalize_remote_device_path("/Private/Data/notes.txt", desc_fs, ctx) == "/Private/Data/notes.txt"
    assert p2p_fs.normalize_remote_device_path("/MyLaptop/Documents/../../etc/passwd", desc_fs, ctx) == "/etc/passwd"

    # Narrow device_push scope avoids double-nesting /generated/MyLaptop/Docs/out.docx
    desc_push = {
        "linkId": "remote-link-1",
        "consentToken": "tok-2",
        "folder": "/Private/onmychat/generated",
        "deviceName": "MyLaptop",
        "devicePrefix": "",
        "scopeMode": "push",
    }
    assert (
        p2p_fs.normalize_remote_device_path("/MyLaptop/Documents/out.docx", desc_push, ctx, for_write=True)
        == "/Private/onmychat/generated/out.docx"
    )
    assert (
        p2p_fs.normalize_remote_device_path("/Private/onmychat/generated/sub/out.docx", desc_push, ctx, for_write=True)
        == "/Private/onmychat/generated/sub/out.docx"
    )


def test_remote_non_owner_craft_template_roundtrip_reuses_single_p2p_session():
    has_real_cli = bool(craft_service._cli_path("doc"))
    if has_real_cli:
        tmpl_bytes = craft_service.create_document("doc", "Bineon.docx", "# Invoice 014/2026\n\nAmount: 100 EUR\n")
    else:
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("word/document.xml", "<w:t>Invoice 014/2026 Amount: 100 EUR</w:t>")
        tmpl_bytes = buf.getvalue()

    fake_dev = _FakeRemoteDevice({"/Documents/Bineon.docx": tmpl_bytes})
    open_count = 0
    close_count = 0

    class _FakeP2PClient:
        def __init__(self, settings):
            self.settings = settings

        async def device(self, link_id, consent_token, did_pub="", scope_path="", writable=False):
            nonlocal open_count
            open_count += 1
            return fake_dev

        async def close(self):
            nonlocal close_count
            close_count += 1

    desc_fs = {
        "linkId": "remote-laptop-999",
        "consentToken": "single-use-grant-abc",
        "folder": "/",
        "deviceName": "MyLaptop",
        "devicePrefix": "MyLaptop",
        "scopeMode": "fs",
    }
    ctx = _make_guest_ctx(storage="/MyLaptop/Documents", device_fs=desc_fs)

    def _fake_read_text(kind, data, name):
        with zipfile.ZipFile(BytesIO(data)) as zf:
            return zf.read("word/document.xml").decode("utf-8")

    def _fake_edit_doc(kind, data, source_name, commands, author="OMD Agent", out_name=None):
        with zipfile.ZipFile(BytesIO(data)) as zf:
            xml = zf.read("word/document.xml").decode("utf-8")
        xml = xml.replace("014/2026", "015/2026")
        out = BytesIO()
        with zipfile.ZipFile(out, "w") as zf:
            zf.writestr("word/document.xml", xml)
        return out.getvalue()

    async def _run():
        cm_cli = (
            patch.object(craft_service, "_cli_path", return_value="/fake/wordcraft-cli")
            if not has_real_cli
            else patch.object(craft_service, "_cli_path", wraps=craft_service._cli_path)
        )
        cm_read = (
            patch.object(craft_service, "read_document_text", side_effect=_fake_read_text)
            if not has_real_cli
            else patch.object(craft_service, "read_document_text", wraps=craft_service.read_document_text)
        )
        cm_edit = (
            patch.object(craft_service, "edit_document", side_effect=_fake_edit_doc)
            if not has_real_cli
            else patch.object(craft_service, "edit_document", wraps=craft_service.edit_document)
        )
        with patch.object(p2p_fs.p2p_client, "P2PClient", _FakeP2PClient), \
             patch.object(p2p_fs.dp, "is_local_target", return_value=False), \
             cm_cli, cm_read, cm_edit:
            # 1. List remote directory over P2P
            listing = await core_service.list_omd_files(ctx, "/MyLaptop/Documents")
            assert "[ABS_PATH]: /MyLaptop/Documents/Bineon.docx" in listing

            # 2. Read remote .docx over P2P -> WordCraft CLI in private tmpdir
            text = await core_service.read_omd_file(ctx, "/MyLaptop/Documents/Bineon.docx")
            assert "014/2026" in text

            # 3. Create new .docx from template over P2P -> WordCraft CLI edit -> P2P write back
            res = await core_service.create_document_from_template(
                ctx,
                "/MyLaptop/Documents/Bineon.docx",
                "/MyLaptop/Documents/Bineon_15.docx",
                replacements={"014/2026": "015/2026"},
            )
            assert res.startswith("Successfully created"), res
            assert "/Documents/Bineon_15.docx" in fake_dev.files

            # Verify written bytes are a valid OOXML docx containing the updated text
            out_bytes = fake_dev.files["/Documents/Bineon_15.docx"]
            with zipfile.ZipFile(BytesIO(out_bytes)) as zf:
                assert zf.testzip() is None
            edited_text = (
                craft_service.read_document_text("doc", out_bytes, "Bineon_15.docx")
                if has_real_cli
                else _fake_read_text("doc", out_bytes, "Bineon_15.docx")
            )
            assert "015/2026" in edited_text

            # 4. Close pooled session cleanly
            await p2p_fs.close_session(ctx)

    asyncio.run(_run())

    # Single WebRTC tunnel opened once for all 4 RPCs (list + read + template read + write), then closed once!
    assert open_count == 1
    assert close_count == 1


def test_web_only_guest_router_guard_and_ephemeral_craft_download():
    guest_ctx = _make_guest_ctx(storage="", device_fs=None, device_push=None)
    owner_ctx = _make_guest_ctx(storage="/beelink/Data")
    owner_ctx.private_mode = True
    p2p_ctx = _make_guest_ctx(
        storage="/MyLaptop/Documents",
        device_fs={
            "linkId": "remote-laptop-999",
            "consentToken": "tok-abc",
            "folder": "/",
            "deviceName": "MyLaptop",
            "scopeMode": "fs",
        },
    )

    with patch.object(p2p_fs.dp, "is_local_target", return_value=False):
        # Web-only guest asking generic text-doc questions -> downgraded to chat (no storage crash!)
        assert core_service._should_downgrade_pathless_file_tool_to_chat(
            "сделай таблицу сравнения тарифов", tool_group="docs", has_path_or_url=False, ctx=guest_ctx
        ) is True
        assert core_service._should_downgrade_pathless_file_tool_to_chat(
            "draft a rental contract for me", tool_group="docs", has_path_or_url=False, ctx=guest_ctx
        ) is True

        # Web-only guest explicitly requesting a real downloadable office file -> allowed into MCP ephemeral mode
        assert core_service._should_downgrade_pathless_file_tool_to_chat(
            "создай файл report.docx с итогами недели", tool_group="docs", has_path_or_url=False, ctx=guest_ctx
        ) is False
        assert core_service._should_downgrade_pathless_file_tool_to_chat(
            "export this budget to xlsx", tool_group="docs", has_path_or_url=False, ctx=guest_ctx
        ) is False

        # Owner or remote P2P user with storage -> NOT downgraded for generic document/file requests
        assert core_service._should_downgrade_pathless_file_tool_to_chat(
            "найди последний счёт в документах", tool_group="files", has_path_or_url=False, ctx=owner_ctx
        ) is False
        assert core_service._should_downgrade_pathless_file_tool_to_chat(
            "find my latest invoice", tool_group="files", has_path_or_url=False, ctx=p2p_ctx
        ) is False

    # Web-only guest list/read fails cleanly without touching legacy GATEWAY_URL HTTP
    async def _run_guest():
        list_res = await core_service.list_omd_files(guest_ctx, "/Documents")
        assert list_res.startswith("Error:")
        read_res = await core_service.read_omd_file(guest_ctx, "/Documents/a.docx")
        assert read_res.startswith("Error:")

        # Web-only guest write_omd_file compiles with Craft & serves ephemeral download link!
        write_res = await core_service.write_omd_file(
            guest_ctx,
            "/quarterly_report.docx",
            "# Quarterly Report\n\nRevenue grew by **25%**.\n",
        )
        assert write_res.startswith("Successfully created downloadable file"), write_res
        assert len(guest_ctx.ephemeral_files) == 1
        meta = guest_ctx.ephemeral_files[0]
        assert meta["url"].startswith("/chat/file/")
        assert meta["filename"] == "quarterly_report.docx"
        cached = core_service.get_ephemeral_file(meta["id"])
        assert cached is not None
        assert cached["size"] > 0
        if craft_service._cli_path("doc"):
            with zipfile.ZipFile(BytesIO(cached["data"])) as zf:
                assert zf.testzip() is None

    asyncio.run(_run_guest())
