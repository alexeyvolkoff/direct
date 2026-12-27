import io
import json
import sys
from pathlib import Path

from PIL import Image, PngImagePlugin

AI_DIR = Path(__file__).resolve().parents[1]
if str(AI_DIR) not in sys.path:
    sys.path.insert(0, str(AI_DIR))

import core_service


def _png_with_comfy_seed(seed_val: int, node_type: str = "KSampler", key: str = "seed") -> bytes:
    im = Image.new("RGB", (64, 64), (100, 120, 140))
    graph = {"7": {"class_type": node_type, "inputs": {key: seed_val, "steps": 8}}}
    info = PngImagePlugin.PngInfo()
    info.add_text("prompt", json.dumps(graph))
    buf = io.BytesIO()
    im.save(buf, format="PNG", pnginfo=info)
    return buf.getvalue()


def _png_with_a1111_seed(seed_val: int) -> bytes:
    im = Image.new("RGB", (64, 64), (80, 90, 100))
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", f"cozy bedroom\nSteps: 20, Sampler: Euler, CFG scale: 5, Seed: {seed_val}, Size: 768x1024")
    buf = io.BytesIO()
    im.save(buf, format="PNG", pnginfo=info)
    return buf.getvalue()


def _plain_jpeg() -> bytes:
    im = Image.new("RGB", (64, 64), (20, 30, 40))
    buf = io.BytesIO()
    im.save(buf, format="JPEG")
    return buf.getvalue()


def test_extract_seed_from_comfy_and_a1111_pngs():
    assert core_service.extract_seed_from_image_bytes(_png_with_comfy_seed(302227233743285)) == 302227233743285
    assert core_service.extract_seed_from_image_bytes(_png_with_comfy_seed(777888999, "RandomNoise", "noise_seed")) == 777888999
    assert core_service.extract_seed_from_image_bytes(_png_with_a1111_seed(987654321)) == 987654321
    assert core_service.extract_seed_from_image_bytes(_plain_jpeg()) is None
    assert core_service.extract_seed_from_image_bytes(b"not an image") is None


def test_resolve_seed_inherits_reference_seed_and_respects_overrides():
    ref_krea = _png_with_comfy_seed(302227233743285)
    # 1. Inherits exact seed from reference PNG
    assert core_service.resolve_seed_with_reference_fallback(None, {}, [ref_krea], log_tag="Krea2") == 302227233743285
    # 2. Explicit seed overrides reference seed
    assert core_service.resolve_seed_with_reference_fallback(12345, {}, [ref_krea]) == 12345
    # 3. Sliders seed overrides reference seed
    assert core_service.resolve_seed_with_reference_fallback(None, {"seed": 54321}, [ref_krea]) == 54321
    # 4. 32-bit cap cleanly wraps large Krea seed into valid [1, max_seed] range
    wrapped = core_service.resolve_seed_with_reference_fallback(None, {}, [ref_krea], max_seed=2147483647)
    assert 1 <= wrapped <= 2147483647
    assert wrapped == 302227233743285 % 2147483647
    # 5. Plain JPEG without metadata falls back to valid random positive seed
    rnd = core_service.resolve_seed_with_reference_fallback(None, {}, [_plain_jpeg()])
    assert 1 <= rnd <= 1125899906842624
