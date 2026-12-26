import sys
import types
from pathlib import Path
import pytest

AI_DIR = Path(__file__).resolve().parents[1]
if str(AI_DIR) not in sys.path:
    sys.path.insert(0, str(AI_DIR))

hooks = pytest.importorskip("extensions.hooks")
club_prompts = pytest.importorskip("extensions.club_prompts")


def _ctx(platform="web", origin="https://ai-agent.direct", extra=None):
    settings = {"platform": platform, "request_origin": origin, "content_mode": "fun"}
    if extra:
        settings.update(extra)
    return types.SimpleNamespace(
        settings=settings,
        user_id="user_guest123",
        trusted_owner=False,
        private_mode=False,
        device_id="",
    )


@pytest.mark.parametrize(
    "origin,expected",
    [
        ("https://ai-agent.direct", True),
        ("https://imagine.direct", True),
        ("https://disk.direct", True),
        ("https://aiassistant.direct", True),
        ("https://thirdparty.example.com", False),
    ],
)
def test_is_club_aware_web_gateway_covers_all_direct_domains(origin, expected):
    assert hooks.is_club_aware_web_gateway(_ctx(platform="web", origin=origin)) is expected


@pytest.mark.parametrize("platform", ["ios", "android", "mobile", "native"])
def test_mobile_clients_never_get_web_unlock_or_urls(platform, monkeypatch):
    monkeypatch.setattr(hooks, "PRIVATE_CLUB_CHECKOUT_URL", "")
    ctx = _ctx(platform=platform, origin="https://ai-agent.direct")
    assert hooks.is_club_aware_web_gateway(ctx) is False
    pre = hooks.get_club_fun_prephase(ctx)
    assert pre == club_prompts.GUEST_FUN_PROMPT_IOS
    assert "http" not in pre.lower()
    assert "horde" not in pre.lower()


def test_web_guest_in_fun_mode_gets_horde_and_selfhost_guidance_even_without_club_url(monkeypatch):
    monkeypatch.setattr(hooks, "PRIVATE_CLUB_CHECKOUT_URL", "")
    monkeypatch.setattr(hooks, "is_nsfw_unlocked_sync", lambda ctx=None: False)
    monkeypatch.setattr(hooks, "_is_personal_horde_fun_unlocked", lambda ctx=None: False)
    ctx = _ctx(platform="web", origin="https://ai-agent.direct")
    pre = hooks.get_club_fun_prephase(ctx)
    assert pre == club_prompts.GUEST_FUN_PROMPT_WEB
    assert "Horde AI" in pre
    assert "AI Horde API key" in pre
    assert "docs.disk.direct/selfhosting" in pre


def test_web_guest_with_personal_horde_key_gets_full_private_fun_prephase(monkeypatch):
    monkeypatch.setattr(hooks, "is_nsfw_unlocked_sync", lambda ctx=None: False)
    monkeypatch.setattr(hooks, "_is_personal_horde_fun_unlocked", lambda ctx=None: True)
    ctx = _ctx(
        platform="web",
        origin="https://ai-agent.direct",
        extra={"ai_provider": "horde", "horde_api_key": "personal-key-999"},
    )
    assert hooks.get_club_fun_prephase(ctx) == club_prompts.PRIVATE_FUN_PREPHASE


@pytest.mark.asyncio
async def test_web_guest_safety_notice_guides_to_horde_and_selfhost_in_russian(monkeypatch):
    monkeypatch.setattr(hooks, "PRIVATE_CLUB_CHECKOUT_URL", "")
    monkeypatch.setattr(hooks, "is_nsfw_unlocked_async", lambda ctx=None: _async_val(False))
    monkeypatch.setattr(hooks, "_is_personal_horde_fun_unlocked", lambda ctx=None: False)
    monkeypatch.setattr(hooks, "_orig_check_prompt_safety", lambda ctx, p: _async_val("UNSAFE"))

    web_notice = await hooks.hooked_check_prompt_safety(_ctx(platform="web", origin="https://ai-agent.direct"), "привет без цензуры")
    assert "Horde AI" in web_notice
    assert "AI Horde API key" in web_notice
    assert "docs.disk.direct/selfhosting" in web_notice

    ios_notice = await hooks.hooked_check_prompt_safety(_ctx(platform="ios", origin="https://ai-agent.direct"), "привет без цензуры")
    assert ios_notice == club_prompts.get_ios_safety_notice("ru")
    assert "http" not in ios_notice.lower()
    assert "horde" not in ios_notice.lower()


async def _async_val(v):
    return v
