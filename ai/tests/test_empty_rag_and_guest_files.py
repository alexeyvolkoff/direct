import pytest
from unittest.mock import AsyncMock, patch

import core_service
from user_context import UserContext


def _make_guest_horde_ctx():
    ctx = UserContext(
        "a1dc0f0e6a_test",
        "TestUser2234s",
        {
            "content_mode": "work",
            "ai_node": "horde",
            "ai_mode": "horde",
            "ai_provider": "horde",
            "horde_model": "Qwen/Qwen4-35B-A3B",
            "name": "TestUser2234s",
        },
        [],
    )
    ctx.private_mode = False
    return ctx


def test_is_horde_chat_request_allows_single_arg_default():
    ctx = _make_guest_horde_ctx()
    assert core_service._is_horde_chat_request(ctx) is True


@pytest.mark.asyncio
async def test_ensure_chat_horde_user_generates_title_without_typeerror():
    ctx = _make_guest_horde_ctx()
    with patch.object(
        core_service,
        "generate_chat_title",
        new=AsyncMock(return_value="📁 Indexed files summary"),
    ) as mock_gen:
        info = await core_service.ensure_chat(
            ctx,
            "default",
            "/explore Summarize my indexed files in detail please",
        )
    mock_gen.assert_awaited_once()
    assert mock_gen.await_args.kwargs.get("allow_l2_fallback") is False
    assert info["title"] == "📁 Indexed files summary"


@pytest.mark.asyncio
async def test_inject_facts_preserves_client_overview_cards():
    ctx = _make_guest_horde_ctx()
    overview_cards = [
        {
            "id": "card_1",
            "title": "README.md",
            "document_id": "/Windows-desktop/mta-stories-main/README.md",
            "text": "MTA-Stories RPG server documentation for Multi Theft Auto.",
            "overview": True,
        }
    ]

    with patch.object(core_service.unified_memory, "search_for_rag", return_value=[]), \
         patch.object(core_service, "_fetch_all_knowledge_from_hub", new=AsyncMock()) as mock_hub, \
         patch.object(core_service, "_fetch_chunks_from_hub", new=AsyncMock(return_value=[])):
        facts, sources = await core_service.inject_facts(
            ctx,
            "Summarize my indexed files",
            provided_knowledge=overview_cards,
            skip_db=False,
        )

    mock_hub.assert_not_awaited()
    assert any("MTA-Stories" in f for f in facts)
    assert any(s.get("document_id") == "/Windows-desktop/mta-stories-main/README.md" for s in sources)


@pytest.mark.asyncio
async def test_empty_rag_explore_skips_prep_llm_and_gives_real_direct_guidance():
    ctx = _make_guest_horde_ctx()
    captured_payloads = []

    async def fake_horde_stream(payload, **kwargs):
        captured_payloads.append(payload["messages"])
        yield {"message": {"content": "No files indexed yet — click + -> /learn."}}
        yield {"done": True, "done_reason": "stop", "eval_count": 12}

    with patch.object(core_service, "inject_facts", new=AsyncMock(return_value=([], []))), \
         patch.object(core_service, "llm_request", new=AsyncMock()) as mock_prep_llm, \
         patch.object(core_service.horde_client, "horde_generate_stream", side_effect=fake_horde_stream):
        events = []
        async for ev in core_service._perform_prompt_gen(
            ctx,
            message="Summarize my indexed files",
            chat="explore_test",
            instruction="Use *Known facts* / *Strict facts* ... Портреты и люди ...",
            intent="explore",
            search_query="Summarize my indexed files",
        ):
            events.append(ev)

    # Preparatory local Ollama RAG LLM call must NOT run when 0 facts were retrieved
    mock_prep_llm.assert_not_awaited()
    assert len(captured_payloads) == 1
    sys_prompt = captured_payloads[0][0]["content"]
    assert "/learn" in sys_prompt
    assert "/recognize" in sys_prompt
    assert "Index device" in sys_prompt
    assert "CRITICAL MANDATORY RULES FOR FILES AND PHOTOS" not in sys_prompt
    assert "Портреты и люди" not in sys_prompt
