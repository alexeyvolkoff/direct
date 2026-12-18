import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

AI_DIR = Path(__file__).resolve().parents[1]
if str(AI_DIR) not in sys.path:
    sys.path.insert(0, str(AI_DIR))

import core_service


def _make_ctx(content_mode: str = "work", persona_lora: str = ""):
    settings = {"content_mode": content_mode}
    if persona_lora:
        settings["persona_lora"] = persona_lora
    return SimpleNamespace(settings=settings)


def test_long_prompt_with_trailing_visual_request():
    prompt = (
        "Haha you would not believe the chaos in my inbox every single day — people sending me "
        "all kinds of wild files, weird requests, random links, and half-baked project ideas. "
        "It gets exhausting sorting through all of that, honestly. "
        "Anyway, show me what our conversation looks like to you right now!"
    )
    assert len(prompt) > 260
    res = core_service._detect_explicit_visual_intent(prompt, _make_ctx("work"))
    assert res == ("view", False)


def test_explicit_create_image_phrases_en_and_ru():
    assert core_service._detect_explicit_visual_intent(
        "Can you draw me a picture of a cozy digital studio?", _make_ctx()
    ) == ("view", False)
    assert core_service._detect_explicit_visual_intent(
        "Generate an image of a glowing neon library at midnight", _make_ctx()
    ) == ("view", False)
    assert core_service._detect_explicit_visual_intent(
        "Покажи мне, как ты себе представляешь наш разговор", _make_ctx()
    ) == ("view", False)
    assert core_service._detect_explicit_visual_intent(
        "Нарисуй уютную студию с тёплым светом", _make_ctx()
    ) == ("view", False)
    assert core_service._detect_explicit_visual_intent(
        "Send me a selfie of yourself!", _make_ctx()
    ) == ("show", False)


def test_meta_capability_questions_stay_chat():
    for q in [
        "Can you generate images?",
        "Could you actually create any AI pictures?",
        "What kind of images can you draw?",
        "Ты правда умеешь рисовать картинки?",
    ]:
        assert core_service._detect_explicit_visual_intent(q, _make_ctx()) is None, q


def test_retry_after_glitched_dalle_or_one_moment():
    hist_dalle = [
        {
            "role": "assistant",
            "content": (
                'Here is my take:\n{\n  "action": "dalle.text2im",\n'
                '  "action_input": "{ \\"prompt\\": \\"A cozy glowing workspace\\" }"\n}'
            ),
        }
    ]
    assert core_service._detect_explicit_visual_intent(
        "uh you didn't actually generate it, that's just json",
        _make_ctx("work"),
        last_messages=hist_dalle,
    ) == ("view", True)

    hist_one_moment = [
        {
            "role": "assistant",
            "content": (
                'My apologies! I forgot to actually hit the "generate" button for you. '
                "Let me fix that right now! One moment..."
            ),
        }
    ]
    assert core_service._detect_explicit_visual_intent(
        "still nothing generated, try again please",
        _make_ctx("work"),
        last_messages=hist_one_moment,
    ) == ("view", True)
    assert core_service._detect_explicit_visual_intent(
        "try again please",
        _make_ctx("fun", persona_lora="DomiK4.safetensors"),
        last_messages=hist_one_moment,
    ) == ("show", True)
    assert core_service._detect_explicit_visual_intent(
        "Haha no worries, tell me about your favorite movies instead",
        _make_ctx("work"),
        last_messages=hist_one_moment,
    ) is None


def test_extract_rescued_image_prompt_dominique_payload():
    block = json.dumps(
        {
            "action": "dalle.text2im",
            "action_input": json.dumps(
                {
                    "prompt": (
                        "A whimsical, dreamy digital workspace representing a conversation "
                        "between a human creator and an AI assistant."
                    )
                }
            ),
            "thought": "The user wants to see a visual representation.",
        }
    )
    prompt = core_service.extract_rescued_image_prompt([block])
    assert prompt == (
        "A whimsical, dreamy digital workspace representing a conversation "
        "between a human creator and an AI assistant."
    )


def test_classify_user_intent_overrides_jev_truncation_on_long_prompt(monkeypatch):
    class _FakeJev:
        def predict(self, text: str):
            if "chaos in my inbox" in text:
                return SimpleNamespace(
                    intent="chat",
                    intent_conf=1.0,
                    tool_group="none",
                    tool_group_conf=1.0,
                    p_unsafe=0.0,
                    latency_ms=3.0,
                )
            return SimpleNamespace(
                intent="view",
                intent_conf=0.96,
                tool_group="none",
                tool_group_conf=1.0,
                p_unsafe=0.0,
                latency_ms=3.0,
            )

    monkeypatch.setattr(core_service, "_get_jev_reflex", lambda: _FakeJev())

    long_prompt = (
        "I had so much chaos in my inbox today with people sending weird stuff and asking random questions. "
        "It's been a super long afternoon sorting through everything and trying to keep up with messages. "
        "Anyway, show me what our conversation looks like!"
    )
    raw = asyncio.run(core_service.classify_user_intent(_make_ctx("work"), long_prompt))
    assert raw.splitlines()[0].strip() == "view"


def test_classify_user_intent_escalates_long_prompt_tail_to_l1(monkeypatch):
    calls = []

    class _FakeJev:
        def predict(self, text: str):
            calls.append(("jev", text[:30]))
            if "chaos in my inbox" in text:
                return SimpleNamespace(
                    intent="chat",
                    intent_conf=0.99,
                    tool_group="none",
                    tool_group_conf=1.0,
                    p_unsafe=0.0,
                    latency_ms=3.0,
                )
            return SimpleNamespace(
                intent="view",
                intent_conf=0.93,
                tool_group="none",
                tool_group_conf=1.0,
                p_unsafe=0.0,
                latency_ms=3.0,
            )

    async def _fake_tiny(text: str, last_messages=None):
        calls.append(("l1", text[:30]))
        if "chaos in my inbox" in text:
            return "chat\nQuery: none"
        return "view\nQuery: none"

    monkeypatch.setattr(core_service, "_get_jev_reflex", lambda: _FakeJev())
    monkeypatch.setattr(core_service, "_classify_with_tiny_router", _fake_tiny)

    # Deliberately indirect visual tail not caught by regex, caught by Jev tail + L1 tail
    long_prompt = (
        "I had so much chaos in my inbox today with people sending weird stuff and asking random questions. "
        "It's been a super long afternoon sorting through everything and trying to keep up with messages. "
        "Now conjure up a neon cyberpunk cat on a rainy rooftop!"
    )
    raw = asyncio.run(core_service.classify_user_intent(_make_ctx("work"), long_prompt))
    assert raw.splitlines()[0].strip() == "view"
    assert any(kind == "l1" for kind, _ in calls)
