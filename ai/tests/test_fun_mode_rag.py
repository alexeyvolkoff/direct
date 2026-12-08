import pytest
from unittest.mock import patch

import core_service
from user_context import UserContext


def _make_fun_ctx():
    ctx = UserContext("test_key", "test_user", {"content_mode": "fun"}, [])
    ctx.private_mode = True
    return ctx


@pytest.mark.asyncio
async def test_fun_mode_inject_facts_searches_db_when_skip_db_false():
    ctx = _make_fun_ctx()

    fake_hits = [
        {
            "type": "file_chunk",
            "document_id": "/Windows-desktop/mta-stories-main/README.md",
            "title": "README.md",
            "owner": "Alex Axel",
            "text": "Multi Theft Auto RPG server documentation",
            "distance": 0.18,
            "tags": ["public", "omd"],
        }
    ]

    with patch.object(core_service.unified_memory, "search_for_rag", return_value=fake_hits) as mock_search:
        facts, sources = await core_service.inject_facts(
            ctx,
            "mta stories readme",
            skip_db=False,
        )

    mock_search.assert_called_once()
    assert any("README.md" in f for f in facts)
    assert any(s.get("document_id") == "/Windows-desktop/mta-stories-main/README.md" for s in sources)


@pytest.mark.asyncio
async def test_fun_mode_inject_facts_skips_db_for_plain_chat():
    ctx = _make_fun_ctx()

    with patch.object(core_service.unified_memory, "search_for_rag") as mock_search:
        facts, sources = await core_service.inject_facts(
            ctx,
            "hello",
            skip_db=True,
        )

    mock_search.assert_not_called()
    assert facts == []
    assert sources == []


@pytest.mark.asyncio
async def test_fun_mode_inject_facts_includes_attached_doc_chunks():
    ctx = _make_fun_ctx()

    attached_hit = [
        {
            "type": "file_chunk",
            "document_id": "/Private/Data/notes.md",
            "title": "notes.md",
            "owner": "owner",
            "text": "Important attached note content",
            "distance": 0.15,
            "tags": ["private"],
        }
    ]

    def _fake_search(query, **kwargs):
        if kwargs.get("document_id") == "/Private/Data/notes.md":
            return attached_hit
        return []

    with patch.object(core_service.unified_memory, "search_for_rag", side_effect=_fake_search):
        facts, sources = await core_service.inject_facts(
            ctx,
            "what is in notes",
            skip_db=False,
            attached_docs=[{"docId": "/Private/Data/notes.md", "title": "notes.md"}],
        )

    assert any("Important attached note content" in f for f in facts)
    assert any(s.get("document_id") == "/Private/Data/notes.md" for s in sources)


@pytest.mark.asyncio
async def test_fun_mode_plain_chat_keeps_personal_provided_cards_without_db():
    ctx = _make_fun_ctx()
    personal_cards = [
        {
            "id": "lore_1",
            "title": "Character Lore",
            "document_id": "/Private/Lore/world.md",
            "text": "The tavern sits on the edge of the silver bay.",
        }
    ]

    with patch.object(core_service.unified_memory, "search_for_rag") as mock_search:
        facts, sources = await core_service.inject_facts(
            ctx,
            "let's go to the tavern",
            provided_knowledge=personal_cards,
            skip_db=True,
        )

    mock_search.assert_not_called()
    assert any("silver bay" in f for f in facts)
    assert any(s.get("document_id") == "/Private/Lore/world.md" for s in sources)
