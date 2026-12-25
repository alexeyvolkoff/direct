import base64
import io
import os
import sys

from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
import booth_service


def _make_sample_jpeg_b64(w: int = 1400, h: int = 1000) -> str:
    im = Image.new("RGB", (w, h), (120, 160, 210))
    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def test_presets_load_cleanly():
    presets = booth_service.get_public_booth_presets()
    assert len(presets) >= 6
    ids = {p["id"] for p in presets}
    assert "white_wolf" in ids
    assert "black_panther" in ids
    assert "paris_twilight" in ids
    # Public list must not expose raw prompts
    for p in presets:
        assert "prompt" not in p
    full = booth_service.get_booth_preset_by_id("white_wolf")
    assert full is not None and "wolf" in full["prompt"].lower()


def test_selfie_sanitize_resizes_and_strips_metadata():
    raw_b64 = _make_sample_jpeg_b64(1600, 1200)
    png_bytes, data_url = booth_service.sanitize_and_resize_selfie(raw_b64, max_dim=1024)
    assert data_url.startswith("data:image/png;base64,")
    with Image.open(io.BytesIO(png_bytes)) as im:
        assert max(im.size) == 1024
        assert im.format == "PNG"
        assert im.getexif() == {}


def test_watermark_preserves_dimensions_and_valid_png():
    im = Image.new("RGB", (896, 1152), (30, 40, 60))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    out = booth_service.apply_booth_watermark(buf.getvalue(), "imagine.direct")
    assert out != buf.getvalue()
    with Image.open(io.BytesIO(out)) as wm:
        assert wm.size == (896, 1152)


def test_guest_quota_enforces_limit_refund_and_owner_bypass():
    key = "test-guest-key-unique"
    booth_service._guest_daily_usage.clear()
    limit = booth_service.get_daily_guest_limit()
    for i in range(limit):
        ok, st = booth_service.consume_booth_quota(key, bypass=False)
        assert ok is True
        assert st["remaining"] == limit - (i + 1)

    ok_over, st_over = booth_service.consume_booth_quota(key, bypass=False)
    assert ok_over is False
    assert st_over["remaining"] == 0

    # Refund restores 1 slot
    booth_service.refund_booth_quota(key, bypass=False)
    ok_after, _ = booth_service.consume_booth_quota(key, bypass=False)
    assert ok_after is True

    # Owner bypass always allowed
    ok_owner, st_owner = booth_service.consume_booth_quota(key, bypass=True)
    assert ok_owner is True
    assert st_owner["unlimited"] is True


def test_purge_comfy_input_file_removes_disk_and_cache(tmp_path):
    input_dir = tmp_path / "input"
    output_dir = tmp_path / "output"
    input_dir.mkdir()
    output_dir.mkdir()
    f = input_dir / "booth_tmp_123.png"
    f.write_bytes(b"secret-selfie")
    cache = {"booth_tmp_123.png": b"secret-selfie"}

    removed = booth_service.purge_comfy_input_file(
        "booth_tmp_123.png",
        comfy_output_dir=str(output_dir),
        ref_cache=cache,
    )
    assert removed is True
    assert not f.exists()
    assert "booth_tmp_123.png" not in cache


def test_mystery_companion_pool_excludes_muses_and_avoids_repeats():
    companions = booth_service.get_mystery_companions()
    assert len(companions) >= 15
    # Must NEVER include muses like Mila
    for c in companions:
        assert "mila" not in str(c.get("id", "")).lower()
        assert "mila" not in str(c.get("lora", "")).lower()
    c1 = booth_service.pick_mystery_companion(available_loras=set())
    assert not c1.get("lora")
    c2 = booth_service.pick_mystery_companion(exclude_id=c1["id"], available_loras=set())
    assert c2["id"] != c1["id"]


def test_custom_prompt_enrichment_fallback():
    enriched = booth_service.build_enriched_custom_prompt_fallback("drinking espresso on Mars with a corgi")
    assert "reference photo" in enriched.lower()
    assert "espresso on mars with a corgi" in enriched.lower()
    assert "sfw" in enriched.lower()


def test_custom_prompt_enrichment_passes_prompt_placeholder_and_rejects_chatter():
    import asyncio

    captured = {}

    class FakeCore:
        async def generate_image_prompt(self, ctx, instruction, prompt, chat="booth"):
            # Mirror core_service.generate_image_prompt formatting behavior
            formatted = instruction.format(prompt=prompt)
            captured["formatted"] = formatted
            return (
                "Medium-format editorial portrait of the exact person from the reference photo "
                "relaxing inside a sleek cream-leather luxury private jet cabin high above sunlit clouds, "
                "warm cabin lighting, tailored travel attire, 50mm f/1.4 photorealism."
            )

    res = asyncio.run(booth_service.enrich_custom_booth_prompt(None, "Put me into the luxury private jet", FakeCore()))
    assert "Put me into the luxury private jet" in captured["formatted"]
    assert "luxury private jet cabin" in res.lower()
    assert "reference photo" in res.lower()

    class ChattyCore:
        async def generate_image_prompt(self, ctx, instruction, prompt, chat="booth"):
            return "Please provide the reference photo and your idea so I can generate the professional prompt for you."

    res_fb = asyncio.run(booth_service.enrich_custom_booth_prompt(None, "Put me into the luxury private jet", ChattyCore()))
    assert "please provide" not in res_fb.lower()
    assert "put me into the luxury private jet" in res_fb.lower()
    assert "completely new environment" in res_fb.lower()
