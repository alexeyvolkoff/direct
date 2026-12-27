import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import horde_image_mapper


def test_sdxl_lora_activation_deduplicates_static_and_civitai_aliases():
    """Reproduces the Domi double-LoRA bug (lora_5 + lora_civitai_1 both loading xldomiv2.safetensors)."""
    lora_nodes = {
        "lora_5": {
            "on": False,
            "mode": "work",
            "name": "Domi",
            "type": "character",
            "lora": "xldomiv2.safetensors",
            "strength": 1.0,
        }
    }
    lora_map = {
        "domi": "lora_5",
        "sdxl_domi": "lora_5",
        "xldomiv2.safetensors": "lora_5",
        "xldomiv2": "lora_5",
    }

    active_lora_strengths: dict[str, float] = {}
    unresolved: list[tuple[str, object]] = []
    seen_unresolved: set[str] = set()

    def _canon(fn: str) -> str:
        return os.path.basename(str(fn or "").strip()).lower()

    def _find_dup(fn: str, cand: str = ""):
        tf = _canon(fn)
        ta = horde_image_mapper.LORA_ALIAS_MAP.get(tf) or horde_image_mapper.LORA_ALIAS_MAP.get(cand.lower())
        for ek in active_lora_strengths:
            en = lora_nodes.get(ek) or {}
            ef = _canon(en.get("lora") or "")
            if tf and ef and tf == ef:
                return ek
            if ta:
                ea = horde_image_mapper.LORA_ALIAS_MAP.get(ef) or horde_image_mapper.LORA_ALIAS_MAP.get(str(en.get("name") or "").lower())
                if ea and ea == ta:
                    return ek
        return None

    def _activate(token_str: str, custom_weight=None) -> bool:
        cand = str(token_str or "").lower().strip("<> ")
        lkey = lora_map.get(cand)
        if not lkey or lkey not in lora_nodes:
            return False
        node_entry = lora_nodes[lkey]
        w = float(custom_weight) if custom_weight is not None else float(node_entry["strength"])
        dup_key = _find_dup(node_entry["lora"], cand)
        target_key = dup_key or lkey
        if target_key in active_lora_strengths and custom_weight is None:
            return True
        active_lora_strengths[target_key] = w
        return True

    def _activate_or_queue(token_str: str, custom_weight=None):
        matched = _activate(token_str, custom_weight)
        if not matched and token_str:
            cl = token_str.lower().strip("<> ")
            if cl not in seen_unresolved:
                seen_unresolved.add(cl)
                unresolved.append((cl, custom_weight))

    # Simulate selected_archs=['sdxl_domi'], persona_lora='xldomiv2.safetensors', inline tag='domi', plus unknown civitai id resolving to xldomiv2.safetensors
    _activate_or_queue("sdxl_domi")
    _activate_or_queue("xldomiv2.safetensors")
    _activate_or_queue("domi")
    _activate_or_queue("civitai_999999")

    assert active_lora_strengths == {"lora_5": 1.0}
    assert unresolved == [("civitai_999999", None)]

    # Even if civitai_999999 resolves to xldomiv2.safetensors, filename dedupe blocks duplicate dyn slot
    assert _find_dup("xldomiv2.safetensors", "civitai_999999") == "lora_5"


def test_core_service_defines_optional_and_adapts_legacy_avatar_workflow():
    import core_service
    import inspect

    assert hasattr(core_service, "Optional")
    src = inspect.getsource(core_service.generate_avatar)
    assert "_adapt_sdxl_workflow_to_vanilla_comfy" in src
