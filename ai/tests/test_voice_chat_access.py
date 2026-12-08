import pytest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import core_service
from user_context import UserContext


def test_public_tts_param_sanitization():
    import api

    # Built-in Kokoro voice allowed
    assert api._sanitize_public_tts_params("kokoro", "june") == ("kokoro", "june")
    assert api._sanitize_public_tts_params("direct", "af_heart") == ("kokoro", "af_heart")
    # Unknown Kokoro voice falls back to june
    assert api._sanitize_public_tts_params("kokoro", "custom:secret.wav") == ("kokoro", "june")

    # Chatterbox allowed, but custom cloned voices stripped to 'default'
    assert api._sanitize_public_tts_params("chatterbox", "custom:owner_voice.wav") == ("chatterbox", "default")
    assert api._sanitize_public_tts_params("chatterbox_ml", "custom:owner_voice.wav") == ("chatterbox_ml", "default")

    # Owner-only heavy engines fall back to kokoro for regular users
    assert api._sanitize_public_tts_params("qwen3_tts", "vivian") == ("kokoro", "june")
    assert api._sanitize_public_tts_params("silero_ru", "xenia") == ("kokoro", "june")
    assert api._sanitize_public_tts_params("", "") == ("kokoro", "june")


@pytest.mark.asyncio
async def test_voice_mode_does_not_bypass_rag_intent_routing():
    ctx = UserContext(
        "test_key",
        "test_user",
        {"content_mode": "work", "voice_mode": True, "voice_stream": True, "voice_engine": "chatterbox"},
        [],
    )
    fake_dec = SimpleNamespace(intent="explore", intent_conf=0.95, latency_ms=3.0, p_unsafe=0.0, tool_group="", tool_group_conf=0.0)
    fake_jev = SimpleNamespace(predict=lambda _prompt: fake_dec)

    with patch.object(core_service, "_get_jev_reflex", return_value=fake_jev), \
         patch.object(core_service, "_classify_with_tiny_router", new=AsyncMock(return_value="explore\nQuery: my project notes")):
        raw = await core_service.classify_user_intent(ctx, "find my project notes", "default")

    assert raw.startswith("explore")
    assert "my project notes" in raw
