import asyncio
import pytest

import tela_video_client as tvc


MOCK_DOCTOR = {
    "ok": True,
    "version": "0.5.20",
    "gpu": {"ok": True, "name": "RTX 5070", "vram_total_mb": 11772},
    "models": {
        "checkpoints": [
            {
                "name": "minimax_h3_fl2va_pruned_bf16.safetensors",
                "format": "BF16",
                "capabilities": {"video": True, "audio": True, "image": True},
            },
            {
                "name": "minimax_h3_ref2va_pruned_bf16.safetensors",
                "format": "BF16",
                "capabilities": {"video": True, "audio": True, "image": True},
            },
            {
                "name": "minimax_h3_image_pruned_int8_convrot.safetensors",
                "format": "INT8",
                "capabilities": {"video": False, "audio": False, "image": True},
            },
        ],
        "loras": [
            "minimax_h3_fl2v_turbo_8step_v1.2_768p_comfyui_bf16.safetensors",
            "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors",
            "minimax_h3_fl2v_turbo_4step_v1.0_768p_comfyui_bf16.safetensors",
            "minimax_h3_ref2v_turbo_8step_v1.1_768p_comfyui_bf16.safetensors",
            "Minimax_H3_Unlocked_V3.safetensors",
        ],
        "text_encoders": ["qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors"],
        "vaes": [
            "minimax_h3_video_vae_fp16.safetensors",
            "minimax_h3_video_vae_int8_convrot.safetensors",
            "minimax_h3_audio_vae_fp32.safetensors",
        ],
    },
}


def test_pick_assets_skips_v12_and_requires_int8_video_vae():
    assets = tvc._pick_tela_assets_from_doctor(
        MOCK_DOCTOR,
        tela_bin="/usr/local/bin/tela",
        models_dir="/models",
        cache_dir="/cache",
        spill_dir="/cache/spill",
    )
    assert assets is not None
    assert assets["fl2va_ckpt"] == "minimax_h3_fl2va_pruned_bf16.safetensors"
    assert assets["ref2va_ckpt"] == "minimax_h3_ref2va_pruned_bf16.safetensors"
    assert assets["lora_fl2v_8step"] == "minimax_h3_fl2v_turbo_8step_v1.0_comfyui_bf16.safetensors"
    assert "v1.2" not in assets["lora_fl2v_8step"]
    assert assets["lora_ref2v_8step"] == "minimax_h3_ref2v_turbo_8step_v1.1_768p_comfyui_bf16.safetensors"
    assert assets["lora_unlocked"] == "Minimax_H3_Unlocked_V3.safetensors"

    # Without int8_convrot decoder VAE, video cannot decode in tela -> None
    no_dec = {
        **MOCK_DOCTOR,
        "models": {
            **MOCK_DOCTOR["models"],
            "vaes": ["minimax_h3_video_vae_fp16.safetensors", "minimax_h3_audio_vae_fp32.safetensors"],
        },
    }
    assert tvc._pick_tela_assets_from_doctor(
        no_dec,
        tela_bin="/usr/local/bin/tela",
        models_dir="/models",
        cache_dir="/cache",
        spill_dir="/cache/spill",
    ) is None


def test_build_tela_render_cmd_fl2va_ref2va_and_unlocked():
    assets = tvc._pick_tela_assets_from_doctor(
        MOCK_DOCTOR,
        tela_bin="/home/user/.local/bin/tela",
        models_dir="/models",
        cache_dir="/cache",
        spill_dir="/cache/spill",
    )
    assert assets is not None

    # 1. FL2VA first+last frame with unlocked LoRA
    cmd, meta = tvc.build_tela_render_cmd(
        assets=assets,
        prompt_file="/tmp/p.txt",
        out_mp4="/tmp/out.mp4",
        width=992,
        height=768,
        frames=121,
        steps=8,
        seed=77,
        use_ref2va=False,
        ref_paths=["/tmp/f0.png", "/tmp/f1.png"],
        use_unlocked_lora=True,
    )
    assert meta["mode"] == "FL2VA"
    assert meta["steps"] == 8
    assert meta["shift"] == "12/3"
    assert "--first-frame" in cmd and "/tmp/f0.png" in cmd
    assert "--last-frame" in cmd and "/tmp/f1.png" in cmd
    assert "--sampler" in cmd and "res_multistep" in cmd
    assert "--spark" in cmd and "on" in cmd
    assert "Minimax_H3_Unlocked_V3.safetensors:0.80" in cmd

    # 2. Ref2VA subject consistency
    cmd_r, meta_r = tvc.build_tela_render_cmd(
        assets=assets,
        prompt_file="/tmp/p.txt",
        out_mp4="/tmp/out.mp4",
        width=768,
        height=960,
        frames=121,
        steps=8,
        seed=42,
        use_ref2va=True,
        ref_paths=["/tmp/face.png", "/tmp/outfit.png"],
    )
    assert meta_r["mode"] == "Ref2VA"
    assert meta_r["checkpoint"] == "minimax_h3_ref2va_pruned_bf16.safetensors"
    assert meta_r["shift"] == "6/3"
    assert "/tmp/face.png:match" in cmd_r
    assert "/tmp/outfit.png:match" in cmd_r
    assert "--first-frame" not in cmd_r


def test_prefers_unlocked_v32_and_stacks_dr34ml4y():
    doc = {
        **MOCK_DOCTOR,
        "models": {
            **MOCK_DOCTOR["models"],
            "loras": [
                *MOCK_DOCTOR["models"]["loras"],
                "M3_Unlocked_V3.2_B.safetensors",
                "H3_DR34ML4Y_P1.safetensors",
            ],
        },
    }
    assets = tvc._pick_tela_assets_from_doctor(
        doc,
        tela_bin="/usr/local/bin/tela",
        models_dir="/models",
        cache_dir="/cache",
        spill_dir="/cache/spill",
    )
    assert assets is not None
    assert assets["lora_unlocked"] == "M3_Unlocked_V3.2_B.safetensors"
    assert assets["lora_dr34ml4y"] == "H3_DR34ML4Y_P1.safetensors"

    cmd, meta = tvc.build_tela_render_cmd(
        assets=assets,
        prompt_file="/tmp/p.txt",
        out_mp4="/tmp/out.mp4",
        width=992,
        height=768,
        frames=121,
        steps=8,
        seed=77,
        use_ref2va=False,
        ref_paths=["/tmp/f0.png"],
        use_unlocked_lora=True,
    )
    assert "M3_Unlocked_V3.2_B.safetensors:0.75" in cmd
    assert "H3_DR34ML4Y_P1.safetensors:0.65" in cmd
    assert "unlocked:0.75+dr34ml4y:0.65" in meta["lora"]

    # 3. Fast 4-step FL2VA
    cmd_f, meta_f = tvc.build_tela_render_cmd(
        assets=assets,
        prompt_file="/tmp/p.txt",
        out_mp4="/tmp/out.mp4",
        width=896,
        height=512,
        frames=121,
        steps=4,
        quality="fast",
        seed=1,
    )
    assert meta_f["steps"] == 4
    assert "4step" in meta_f["lora"]


def test_parse_tela_progress_line():
    assert tvc.parse_tela_progress_line("step 3/8", 8) == {"phase": "sampling", "step": 3, "total_steps": 8}
    assert tvc.parse_tela_progress_line("decode video_vae: int8", 8)["phase"] == "decoding"
    assert tvc.parse_tela_progress_line('{"event":"step","step":5,"steps":8}', 8) == {
        "phase": "sampling",
        "step": 5,
        "total_steps": 8,
    }
    assert tvc.parse_tela_progress_line("irrelevant line", 8) is None
