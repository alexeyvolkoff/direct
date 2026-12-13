import asyncio
import pytest
from aiohttp import web

import p2p_comfy_client as pcc


def test_sanitize_and_resolve_render_node_id():
    assert pcc.sanitize_render_node_id("abcDEF_123-45") == "abcDEF_123-45"
    assert pcc.sanitize_render_node_id("none") == ""
    assert pcc.sanitize_render_node_id("off") == ""
    assert pcc.sanitize_render_node_id("bad id with spaces") == ""
    assert pcc.sanitize_render_node_id("short") == ""

    class DummyCtx:
        def __init__(self):
            self.render_node_id = ""
            self.settings = {"render_node": "ctxLinkId123"}

    ctx = DummyCtx()
    assert pcc.resolve_render_node_id(ctx=ctx) == "ctxLinkId123"
    assert pcc.resolve_render_node_id(ctx=ctx, explicit_settings={"render_node": "bodyLinkId123"}) == "bodyLinkId123"
    assert pcc.resolve_render_node_id(
        ctx=ctx,
        explicit_settings={"render_node": "bodyLinkId123"},
        headers={"X-OMD-Render-Node": "hdrLinkId999"},
    ) == "hdrLinkId999"


def test_adapt_workflow_for_remote_comfy_remaps_and_bypasses():
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "museByStableYogi_v40Int8Extended.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3-vl-4b-heretic.safetensors", "type": "krea2", "device": "default"}},
        "3": {"class_type": "VAELoader", "inputs": {"vae_name": "custom_local_vae.safetensors"}},
        "4": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["1", 0], "lora_name": "beelink_only_lora.safetensors", "strength_model": 0.8}},
        "5": {"class_type": "KSampler", "inputs": {"model": ["4", 0], "positive": ["6", 0], "negative": ["7", 0], "latent_image": ["8", 0]}},
        "9": {"class_type": "VAEDecode", "inputs": {"samples": ["5", 0], "vae": ["3", 0]}},
        "10": {"class_type": "ImageCASharpening+", "inputs": {"image": ["9", 0], "amount": 0.3}},
        "11": {"class_type": "SaveImage", "inputs": {"images": ["10", 0], "filename_prefix": "test"}},
    }
    remote_info = {
        "online": True,
        "has_strataring": True,
        "unets": ["krea2_turbo_bf16.safetensors"],
        "clips": ["qwen3vl_4b_bf16.safetensors"],
        "vaes": ["qwen_image_vae.safetensors"],
        "loras": [],
    }
    out = pcc.adapt_workflow_for_remote_comfy(wf, remote_info)

    assert out["1"]["inputs"]["unet_name"] == "krea2_turbo_bf16.safetensors"
    assert out["2"]["inputs"]["clip_name"] == "qwen3vl_4b_bf16.safetensors"
    assert out["3"]["inputs"]["vae_name"] == "qwen_image_vae.safetensors"
    # Missing local LoRA & CAS node bypassed cleanly
    assert "4" not in out
    assert "10" not in out
    assert out["11"]["inputs"]["images"] == ["9", 0]
    # StrataRingOffload auto-attached between UNETLoader "1" and KSampler "5"
    assert "strata_ring_remote" in out
    assert out["strata_ring_remote"]["class_type"] == "StrataRingOffload"
    assert out["strata_ring_remote"]["inputs"]["model"] == ["1", 0]
    assert out["5"]["inputs"]["model"] == ["strata_ring_remote", 0]


@pytest.mark.asyncio
async def test_probe_and_scope_against_mock_remote_comfy(monkeypatch):
    app = web.Application()

    async def system_stats(request):
        return web.json_response({"devices": [{"name": "cuda:0 NVIDIA GeForce RTX 3060 : cudaMallocAsync", "vram_total": 12500000000}]})

    async def obj_info(request):
        cls = request.match_info["cls"]
        mapping = {
            "UNETLoader": {"UNETLoader": {"input": {"required": {"unet_name": [["krea2_turbo_bf16.safetensors"]]}}}},
            "CLIPLoader": {"CLIPLoader": {"input": {"required": {"clip_name": [["qwen3vl_4b_bf16.safetensors"]]}}}},
            "VAELoader": {"VAELoader": {"input": {"required": {"vae_name": [["qwen_image_vae.safetensors"]]}}}},
            "LoraLoader": {"LoraLoader": {"input": {"required": {"lora_name": [[]]}}}},
            "StrataRingOffload": {"StrataRingOffload": {"input": {"required": {}}}},
            "CheckpointLoaderSimple": {"CheckpointLoaderSimple": {"input": {"required": {"ckpt_name": [[]]}}}},
        }
        return web.json_response(mapping.get(cls, {}))

    app.router.add_get("/system_stats", system_stats)
    app.router.add_get("/object_info/{cls}", obj_info)

    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]

    try:
        async def fake_get_url(link_id, remote_port=8188, token=""):
            if link_id == "offlineNode99":
                raise RuntimeError("peer offline")
            return f"http://127.0.0.1:{port}"

        monkeypatch.setattr(pcc._POOL, "get_url", fake_get_url)
        pcc.invalidate_render_node_cache()

        info = await pcc.probe_render_node("vastNode1234", token="tok", force=True)
        assert info["online"] is True
        assert info["gpu_name"] == "NVIDIA GeForce RTX 3060"
        assert info["vram_gb"] == 12.5
        assert info["has_strataring"] is True
        assert info["has_krea2"] is True

        async with pcc.render_node_scope("vastNode1234", token="tok") as st:
            assert pcc.is_render_node_active() is True
            assert pcc.get_active_render_comfy_url() == f"http://127.0.0.1:{port}"
            assert st["link_id"] == "vastNode1234"
        assert pcc.is_render_node_active() is False

        with pytest.raises(pcc.RenderNodeOfflineError):
            async with pcc.render_node_scope("offlineNode99", token="tok"):
                pass
    finally:
        await runner.cleanup()
