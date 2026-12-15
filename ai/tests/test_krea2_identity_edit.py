from types import SimpleNamespace

import core_service


def test_select_krea2_identity_edit_lora_prefers_v2_over_v1_2():
    # Even when v1_2 appears first alphabetically, v2 must win
    pool = [
        "custom_style.safetensors",
        "krea2_identity_edit_v1_2.safetensors",
        "krea2_identity_edit_v2.safetensors",
    ]
    assert core_service._select_krea2_identity_edit_lora(pool) == "krea2_identity_edit_v2.safetensors"
    assert core_service._select_krea2_identity_edit_lora(["krea2_identity_edit_v1_2.safetensors"]) == "krea2_identity_edit_v1_2.safetensors"
    assert core_service._select_krea2_identity_edit_lora([], use_remote_modal=True) == "krea2_identity_edit_v2.safetensors"


def test_resolve_character_ref_avatar_skips_silent_ref_when_custom_loras_active():
    ctx = SimpleNamespace(
        persona_avatar="data:image/png;base64,AAA",
        settings={
            "persona_id": "persona_june",
            "persona_name": "June",
            "persona_avatar": "data:image/png;base64,AAA",
            "assistant_name": "June",
        },
    )
    # Without custom_loras -> uses persona avatar face-ref
    ref1, _, _, _ = core_service._resolve_character_ref_avatar(ctx, {})
    assert ref1 == "data:image/png;base64,AAA"

    # With custom_loras (e.g., Maddie CivitAI LoRA) -> skips silent face-ref unless explicitly requested
    ref2, _, _, _ = core_service._resolve_character_ref_avatar(ctx, {"custom_loras": [{"file": "maddie.safetensors", "strength": 0.8}]})
    assert ref2 is None

    # Explicit use_face_ref=True still overrides cleanly
    ref3, _, _, _ = core_service._resolve_character_ref_avatar(ctx, {"custom_loras": [{"file": "maddie.safetensors"}], "use_face_ref": True})
    assert ref3 == "data:image/png;base64,AAA"
