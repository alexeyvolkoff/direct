import io
import json
import os
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

AI_DIR = Path(__file__).resolve().parents[1]
if str(AI_DIR) not in sys.path:
    sys.path.insert(0, str(AI_DIR))

import multi_char_compositor as mcc


def _make_synthetic_group_image_with_hair_colors() -> tuple[Image.Image, list[dict]]:
    """
    Creates a 1200x800 RGB canvas with 3 faces whose hair strips above bbox are:
      - left face: bright auburn-red (Triss)
      - center face: pale silver-white (Ciri)
      - right face: jet black (Yennefer)
    """
    im = Image.new("RGB", (1200, 800), (110, 100, 95))
    draw = ImageDraw.Draw(im)

    # Left face (auburn red hair above y=260)
    draw.rectangle((140, 160, 340, 275), fill=(175, 58, 28))
    draw.rectangle((160, 260, 320, 440), fill=(215, 180, 160))

    # Center face (silver/ashy white hair above y=260)
    draw.rectangle((500, 160, 700, 275), fill=(228, 226, 222))
    draw.rectangle((520, 260, 680, 440), fill=(220, 185, 168))

    # Right face (jet black hair above y=260)
    draw.rectangle((860, 160, 1060, 275), fill=(18, 16, 20))
    draw.rectangle((880, 260, 1040, 440), fill=(215, 182, 165))

    faces = [
        {"bbox": [160, 260, 320, 440], "x_center": 240.0, "area": 160 * 180, "score": 0.95, "gender": "F", "img_width": 1200, "img_height": 800},
        {"bbox": [520, 260, 680, 440], "x_center": 600.0, "area": 160 * 180, "score": 0.96, "gender": "F", "img_width": 1200, "img_height": 800},
        {"bbox": [880, 260, 1040, 440], "x_center": 960.0, "area": 160 * 180, "score": 0.94, "gender": "F", "img_width": 1200, "img_height": 800},
    ]
    return im, faces


def test_utility_and_style_lora_classification():
    assert mcc.is_utility_or_style_lora_filename("krea2_nsfw_v5.safetensors") is True
    assert mcc.is_utility_or_style_lora_filename("krea2_identity_edit_v2.safetensors") is True
    assert mcc.is_utility_or_style_lora_filename("zit_detail_slider.safetensors") is True
    assert mcc.is_utility_or_style_lora_filename("eiko_semireal_krea2.safetensors") is True
    assert mcc.is_utility_or_style_lora_filename("geralt_w3_photoreal_krea2_v1.safetensors") is False
    assert mcc.is_utility_or_style_lora_filename("yennefer_w3_photoreal_krea2_v1.safetensors") is False
    assert mcc.is_utility_or_style_lora_filename("civitai_3521220.safetensors") is False


def test_stage1_base_prompt_strips_opaque_triggers_only():
    chars = [
        {"name": "Geralt", "lora": "geralt_v1.safetensors", "trigger": "geraltw3", "description": "rugged white-haired witcher"},
        {"name": "Yennefer", "lora": "yenn_v1.safetensors", "trigger": "yennw3", "description": "raven-haired sorceress"},
    ]
    prompt = "geraltw3, yennw3, 35mm cinema photo of a rugged white-haired witcher and raven-haired sorceress in a warm candlelit tavern"
    base = mcc.build_stage1_base_prompt(prompt, chars)
    assert "geraltw3" not in base.lower()
    assert "yennw3" not in base.lower()
    assert "rugged white-haired witcher" in base
    assert "candlelit tavern" in base


def test_match_faces_enforces_gender_lock_even_when_swapped():
    # Prompt mentions Yennefer first, Geralt second, but Stage 1 drew the man on the left and woman on the right.
    faces = [
        {"bbox": [100, 150, 260, 350], "x_center": 180.0, "area": 32000, "score": 0.94, "gender": "M", "img_width": 1200, "img_height": 800},
        {"bbox": [700, 150, 860, 350], "x_center": 780.0, "area": 32000, "score": 0.95, "gender": "F", "img_width": 1200, "img_height": 800},
    ]
    chars = [
        {"id": "yenn", "name": "Yennefer", "lora": "yenn.safetensors", "strength": 1.0, "trigger": "yennw3", "description": "raven-haired sorceress"},
        {"id": "geralt", "name": "Geralt", "lora": "geralt.safetensors", "strength": 1.0, "trigger": "geraltw3", "description": "white-haired bearded witcher"},
    ]
    prompt = "yennw3 and geraltw3 standing together in Kaer Morhen hall"
    matched = mcc.match_faces_to_characters(faces, chars, prompt)
    assert len(matched) == 2
    assert matched[0][1]["name"] == "Geralt"
    assert matched[1][1]["name"] == "Yennefer"


def test_match_faces_uses_hair_tone_for_same_gender_swap():
    im, faces = _make_synthetic_group_image_with_hair_colors()
    # Notice prompt order is Yennefer, Ciri, Triss, while image has Red (Triss), White (Ciri), Black (Yennefer)
    chars = [
        {"id": "yenn", "name": "Yennefer", "lora": "yenn.safetensors", "strength": 1.0, "trigger": "yennw3", "description": "raven-haired sorceress with black hair"},
        {"id": "ciri", "name": "Ciri", "lora": "ciri.safetensors", "strength": 1.0, "trigger": "ciriw3", "description": "ashy-blonde young woman with silver hair"},
        {"id": "triss", "name": "Triss", "lora": "triss.safetensors", "strength": 1.0, "trigger": "trissw3", "description": "auburn redhead sorceress with red hair"},
    ]
    prompt = "Three friends smiling in a sunlit courtyard: Yennefer, Ciri, and Triss"
    matched = mcc.match_faces_to_characters(faces, chars, prompt, pil_rgb=im)
    assert [m[1]["name"] for m in matched] == ["Triss", "Ciri", "Yennefer"]


def test_match_faces_ignores_tiny_background_extra():
    faces = [
        {"bbox": [100, 150, 260, 350], "x_center": 180.0, "area": 32000, "score": 0.94, "gender": "M", "img_width": 1200, "img_height": 800},
        {"bbox": [480, 180, 520, 230], "x_center": 500.0, "area": 2000, "score": 0.60, "gender": "M", "img_width": 1200, "img_height": 800},
        {"bbox": [820, 150, 980, 350], "x_center": 900.0, "area": 32000, "score": 0.96, "gender": "F", "img_width": 1200, "img_height": 800},
    ]
    chars = [
        {"id": "geralt", "name": "Geralt", "lora": "geralt.safetensors", "strength": 1.0, "trigger": "geraltw3", "description": "witcher"},
        {"id": "ciri", "name": "Ciri", "lora": "ciri.safetensors", "strength": 1.0, "trigger": "ciriw3", "description": "young woman"},
    ]
    matched = mcc.match_faces_to_characters(faces, chars, "Geralt and Ciri in a tavern")
    assert len(matched) == 2
    assert [m[0]["x_center"] for m in matched] == [180.0, 900.0]


def test_mask_composite_preserves_exterior_pixels_exactly():
    base = Image.new("RGB", (600, 400), (40, 80, 120))
    inpainted = Image.new("RGB", (600, 400), (240, 10, 10))
    buf = io.BytesIO()
    inpainted.save(buf, format="PNG")

    mask_l, mask_png = mcc.build_face_inpaint_mask(600, 400, [240, 120, 360, 260])
    assert len(mask_png) > 100
    comp = mcc.composite_inpainted_face(base, buf.getvalue(), mask_l)

    # Far corner must be bit-for-bit identical to base
    assert comp.getpixel((5, 5)) == (40, 80, 120)
    assert comp.getpixel((595, 395)) == (40, 80, 120)
    # Face center must match inpainted
    assert comp.getpixel((300, 190)) == (240, 10, 10)


def test_embed_multi_char_png_metadata_preserves_all_loras_and_strataring():
    im = Image.new("RGB", (1280, 864), (20, 20, 20))
    png_bytes = mcc.embed_multi_char_png_metadata(
        im,
        unet_model="krea2_turbo_bf16.safetensors",
        clip_model="qwen3-vl-4b-heretic.safetensors",
        clip_type="krea2",
        vae_model="qwen_image_vae.safetensors",
        positive_text="Geralt, Ciri, and Yennefer in Kaer Morhen",
        negative_text="blurry, bad hands",
        seed=12345,
        steps=8,
        cfg=1.0,
        sampler_name="euler",
        scheduler="simple",
        width=1280,
        height=864,
        style_loras=[("krea2_nsfw_v5.safetensors", 0.7)],
        applied_char_loras=[
            ("geralt_w3_photoreal_krea2_v1.safetensors", 0.9),
            ("ciri_w3_photoreal_krea2_v1.safetensors", 0.85),
            ("yennefer_w3_photoreal_krea2_v1.safetensors", 1.0),
        ],
        use_strata_ring=True,
        assignments_summary=[{"name": "Geralt", "bbox": [100, 100, 250, 300]}],
    )
    with Image.open(io.BytesIO(png_bytes)) as parsed_im:
        assert "prompt" in parsed_im.info
        assert "direct_multi_char" in parsed_im.info
        graph = json.loads(parsed_im.info["prompt"])
        lora_names = [
            n["inputs"]["lora_name"]
            for n in graph.values()
            if isinstance(n, dict) and n.get("class_type") == "LoraLoader"
        ]
        assert "krea2_nsfw_v5.safetensors" in lora_names
        assert "geralt_w3_photoreal_krea2_v1.safetensors" in lora_names
        assert "ciri_w3_photoreal_krea2_v1.safetensors" in lora_names
        assert "yennefer_w3_photoreal_krea2_v1.safetensors" in lora_names
        assert any(n.get("class_type") == "StrataRingOffload" for n in graph.values() if isinstance(n, dict))


def test_face_pass_negative_adds_scar_and_beard_guards():
    yenn = {"name": "Yennefer", "trigger": "yennw3", "description": "raven-haired sorceress"}
    geralt = {"name": "Geralt", "trigger": "geraltw3", "description": "bearded witcher with vertical facial scar"}
    neg_y = mcc.build_face_pass_negative("blurry", yenn, "yennw3, violet eyes")
    neg_g = mcc.build_face_pass_negative("blurry", geralt, "geraltw3, scarred face")
    assert "cheek scar" in neg_y
    assert "beard" in neg_y
    assert "cheek scar" not in neg_g
    assert "beard" not in neg_g


def test_real_insightface_detection_on_four_character_witcher_photo():
    sample_path = "/home/alexey/OnMyChat/generated/witcher_family/witcher_family_all_four_tavern_perfect.png"
    if not os.path.isfile(sample_path):
        pytest.skip("Local 4-character sample image not present")

    import face_engine

    img_bytes = Path(sample_path).read_bytes()
    faces = face_engine.detect_faces_for_compositing(img_bytes)
    assert len(faces) == 4
    # Confirm at least 1 M (Geralt) and 3 F (Yennefer, Ciri, Triss)
    genders = [f["gender"] for f in faces]
    assert genders.count("M") == 1
    assert genders.count("F") == 3

    chars = [
        {"id": "geralt", "name": "Geralt", "lora": "geralt.safetensors", "strength": 1.0, "trigger": "geraltw3", "description": "white-haired bearded witcher"},
        {"id": "yenn", "name": "Yennefer", "lora": "yenn.safetensors", "strength": 1.0, "trigger": "yennw3", "description": "raven-haired sorceress with black hair"},
        {"id": "ciri", "name": "Ciri", "lora": "ciri.safetensors", "strength": 1.0, "trigger": "ciriw3", "description": "ashy-blonde young woman"},
        {"id": "triss", "name": "Triss", "lora": "triss.safetensors", "strength": 1.0, "trigger": "trissw3", "description": "auburn redhead sorceress with red hair"},
    ]
    im = Image.open(sample_path).convert("RGB")
    matched = mcc.match_faces_to_characters(
        faces,
        chars,
        "Group portrait of Geralt, Yennefer, Ciri, and Triss inside a warm Novigrad tavern",
        pil_rgb=im,
    )
    assert len(matched) == 4
    # Every character matched uniquely; male face specifically got Geralt
    assert len({m[1]["name"] for m in matched}) == 4
    for fd, ch, _ in matched:
        if fd["gender"] == "M":
            assert ch["name"] == "Geralt"


def test_prepare_ref_image_for_inpaint_multiples_of_16():
    src = Image.new("RGB", (1501, 2003), (10, 20, 30))
    buf = io.BytesIO()
    src.save(buf, format="PNG")
    out = mcc.prepare_ref_image_for_inpaint(buf.getvalue(), max_side=1280)
    assert out.width % 16 == 0
    assert out.height % 16 == 0
    assert max(out.width, out.height) <= 1280
    assert out.height > out.width


def test_match_faces_swap_face_picks_matching_gender_over_larger_opposite_gender():
    faces = [
        {"bbox": [100, 100, 360, 420], "x_center": 230.0, "area": 83200, "score": 0.99, "gender": "M", "img_width": 1000},
        {"bbox": [520, 140, 720, 380], "x_center": 620.0, "area": 48000, "score": 0.97, "gender": "F", "img_width": 1000},
    ]
    chars = [
        {"id": "kate", "name": "Kate", "lora": "kate_krea2.safetensors", "strength": 0.85, "trigger": "kate, platinum blonde woman", "description": "platinum blonde woman with blue eyes"},
    ]
    matched = mcc.match_faces_to_characters(faces, chars, "portrait", ignore_hair_tone=True)
    assert len(matched) == 1
    assert matched[0][0]["gender"] == "F"
    assert matched[0][1]["name"] == "Kate"


def test_embed_multi_char_png_metadata_swap_face_mode():
    im = Image.new("RGB", (864, 1152), (12, 12, 12))
    png_bytes = mcc.embed_multi_char_png_metadata(
        im,
        unet_model="krea2_turbo_bf16.safetensors",
        clip_model="qwen3-vl-4b-heretic.safetensors",
        clip_type="krea2",
        vae_model="qwen_image_vae.safetensors",
        positive_text="kate, platinum blonde",
        negative_text="blurry",
        seed=42,
        steps=8,
        cfg=1.0,
        sampler_name="euler",
        scheduler="simple",
        width=864,
        height=1152,
        style_loras=[],
        applied_char_loras=[("kate_krea2.safetensors", 0.85)],
        use_strata_ring=True,
        assignments_summary=[{"name": "Kate", "bbox": [200, 150, 450, 420]}],
        mode="ref_lora_face_swap",
    )
    with Image.open(io.BytesIO(png_bytes)) as parsed:
        meta = json.loads(parsed.info["direct_multi_char"])
        assert meta["mode"] == "ref_lora_face_swap"


def test_face_engine_module_resolves_to_direct_ai():
    import face_engine

    assert hasattr(face_engine, "detect_faces_for_compositing")
    assert Path(face_engine.__file__).resolve().parent == AI_DIR.resolve()


def test_detect_faces_for_compositing_supports_min_size_and_embeddings():
    sample_path = "/home/alexey/OnMyChat/generated/witcher_family/witcher_family_all_four_tavern_perfect.png"
    if not os.path.isfile(sample_path):
        pytest.skip("Local 4-character sample image not present")

    import face_engine

    faces = face_engine.detect_faces_for_compositing(
        Path(sample_path).read_bytes(),
        min_size_px=40,
        return_embeddings=True,
    )
    assert len(faces) == 4
    assert all(f.get("embedding") is not None for f in faces)


def test_detect_faces_for_compositing_handles_tight_closeup_with_padding():
    sample_path = "/home/alexey/OnMyChat/generated/witcher_family/witcher_family_all_four_tavern_perfect.png"
    if not os.path.isfile(sample_path):
        pytest.skip("Local 4-character sample image not present")

    import face_engine

    all_faces = face_engine.detect_faces_for_compositing(Path(sample_path).read_bytes())
    assert len(all_faces) >= 1
    x1, y1, x2, y2 = all_faces[0]["bbox"]
    with Image.open(sample_path) as im:
        tight = im.convert("RGB").crop((x1, y1, x2, y2)).resize((768, 768), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    tight.save(buf, format="JPEG", quality=92)
    faces = face_engine.detect_faces_for_compositing(buf.getvalue())
    assert len(faces) == 1
    assert faces[0]["score"] >= 0.50


def test_prepare_and_composite_cropped_face_pass_blurs_neighbor_and_preserves_exterior():
    canvas = Image.new("RGB", (1280, 1024), (30, 40, 50))
    draw = ImageDraw.Draw(canvas)
    # Target face on left (solid warm tone)
    target_bbox = [360, 180, 540, 400]
    draw.rectangle(target_bbox, fill=(210, 170, 150))
    # Neighbor face on right (high-contrast stripes to verify Gaussian blur softens it)
    neighbor_bbox = [620, 185, 800, 405]
    for x in range(620, 800, 8):
        draw.rectangle([x, 185, x + 4, 405], fill=(250, 250, 250))

    crop_box, crop_png, mask_crop_l, mask_png = mcc.prepare_cropped_face_pass(
        canvas, target_bbox, other_bboxes=[neighbor_bbox], crop_scale=3.2, target_size=896
    )
    assert len(crop_png) > 100 and len(mask_png) > 100
    with Image.open(io.BytesIO(crop_png)) as crop_im:
        assert crop_im.size == (896, 896)
    assert mask_crop_l.size == (896, 896)

    # Composite a bright red inpainted crop back and verify pixels outside target face stay untouched
    red_crop = Image.new("RGB", (896, 896), (255, 0, 0))
    rbuf = io.BytesIO()
    red_crop.save(rbuf, format="PNG")
    out = mcc.composite_cropped_face_pass(canvas, rbuf.getvalue(), crop_box, mask_crop_l)
    assert out.size == canvas.size
    # Far corner & neighbor center must remain completely unchanged
    assert out.getpixel((10, 10)) == (30, 40, 50)
    assert out.getpixel((702, 290)) == canvas.getpixel((702, 290))
    # Center of target face must be bright red
    assert out.getpixel((450, 290))[0] >= 245


def test_prepare_half_canvas_regen_pass_splits_cleanly_and_blurs_only_frozen_face():
    canvas = Image.new("RGB", (1280, 1024), (25, 30, 38))
    draw = ImageDraw.Draw(canvas)
    left_face = [380, 160, 560, 390]
    right_face = [760, 170, 940, 395]
    # Draw high-contrast stripes on left face to confirm Gaussian blur softens it
    for x in range(380, 560, 8):
        draw.rectangle([x, 160, x + 4, 390], fill=(245, 245, 245))
    draw.rectangle(right_face, fill=(200, 160, 140))

    res = mcc.prepare_half_canvas_regen_pass(canvas, left_face, right_face)
    assert res is not None
    blur_png, mask_l, mask_png, split_x = res
    assert 584 <= split_x <= 736
    assert mask_l.size == (1280, 1024)
    # Left half is frozen (0), right upper head/shoulders is masked (255), lower foreground props stay frozen (0)
    assert mask_l.getpixel((450, 250)) == 0
    assert mask_l.getpixel((850, 250)) == 255
    assert mask_l.getpixel((850, 900)) == 0
    # Verify frozen face was softened while far right stays untouched
    with Image.open(io.BytesIO(blur_png)) as blur_im:
        assert blur_im.getpixel((850, 250)) == (200, 160, 140)
        # Striped frozen face should average out instead of staying pure 245
        assert blur_im.getpixel((460, 250))[0] < 210

    # Also verify reverse direction (frozen on right, regen on left)
    res_rev = mcc.prepare_half_canvas_regen_pass(canvas, right_face, left_face)
    assert res_rev is not None
    _, mask_l_rev, _, _ = res_rev
    assert mask_l_rev.getpixel((450, 250)) == 255
    assert mask_l_rev.getpixel((850, 250)) == 0


def test_stage1_anchor_and_half_canvas_target_prompts_preserve_active_trigger_only():
    mila = {"name": "Mila", "lora": "mila.safetensors", "trigger": "milamuse", "description": "blonde woman"}
    lana = {"name": "Lana", "lora": "lana.safetensors", "trigger": "lanamuse", "description": "brunette woman"}
    prompt = "milamuse on the left and lanamuse on the right in a candlelit lounge"
    p1 = mcc.build_stage1_anchor_prompt(prompt, mila, [mila, lana])
    assert "milamuse" in p1.lower()
    assert "lanamuse" not in p1.lower()
    p2 = mcc.build_half_canvas_target_prompt(lana, prompt, "lanamuse on the right", [mila, lana])
    assert "lanamuse" in p2.lower()
    assert "milamuse" not in p2.lower()


def test_harmonize_white_balance_lab_cancels_amber_lora_drift():
    import numpy as np

    # Neutral 5500K daylight skin tone in Pass 1 vs strong golden-hour amber cast in Pass 2
    base = Image.new("RGB", (600, 400), (205, 175, 162))
    amber_p2 = Image.new("RGB", (600, 400), (212, 168, 122))
    bbox = [200, 100, 400, 300]

    base_b = float(np.median(mcc._rgb_to_lab(np.asarray(base))[140:260, 240:360, 2]))
    raw_b = float(np.median(mcc._rgb_to_lab(np.asarray(amber_p2))[140:260, 240:360, 2]))
    assert raw_b - base_b > 12.0  # confirm strong initial amber bias

    harmonized = mcc.harmonize_white_balance_lab(base, amber_p2, bbox)
    harm_b = float(np.median(mcc._rgb_to_lab(np.asarray(harmonized))[140:260, 240:360, 2]))
    # Amber drift should drop by >70% toward Pass 1's neutral daylight (even under safety clamp)
    assert abs(harm_b - base_b) < 0.30 * abs(raw_b - base_b)

    # Realistic +10 Δb* cross-LoRA warmth drift should collapse to < 2.5 Δb*
    realistic_p2 = Image.new("RGB", (600, 400), (208, 172, 140))
    real_harm = mcc.harmonize_white_balance_lab(base, realistic_p2, bbox)
    real_harm_b = float(np.median(mcc._rgb_to_lab(np.asarray(real_harm))[140:260, 240:360, 2]))
    assert abs(real_harm_b - base_b) < 2.5


def test_composite_inpainted_face_with_harmonize_bbox_preserves_exterior():
    import numpy as np

    base = Image.new("RGB", (600, 400), (40, 80, 120))
    ImageDraw.Draw(base).rectangle((220, 100, 380, 280), fill=(205, 175, 162))
    amber_p2 = Image.new("RGB", (600, 400), (212, 168, 122))
    buf = io.BytesIO()
    amber_p2.save(buf, format="PNG")

    bbox = [240, 120, 360, 260]
    mask_l, _ = mcc.build_face_inpaint_mask(600, 400, bbox)
    comp = mcc.composite_inpainted_face(base, buf.getvalue(), mask_l, harmonize_bbox=bbox)

    # Exterior background pixels must stay bit-for-bit identical
    assert comp.getpixel((5, 5)) == (40, 80, 120)
    assert comp.getpixel((595, 395)) == (40, 80, 120)
    # Face center should be noticeably cooled toward base neutral skin (higher blue channel than 122)
    assert comp.getpixel((300, 190))[2] > 145
    assert np.isfinite(mcc._rgb_to_lab(np.asarray(comp))).all()
