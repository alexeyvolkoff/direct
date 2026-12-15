from unittest.mock import AsyncMock, patch

import pytest

from extensions import social_inbox


def test_strip_html_tags_and_parse_iso():
    assert social_inbox._strip_html_tags("<p>Hello &amp; welcome!<br/>Line 2</p>") == "Hello & welcome!\nLine 2"
    ts = social_inbox._parse_iso_ts("2026-12-14T21:10:12.638Z")
    assert ts > 1790000000


def test_mark_inbox_item_handled_roundtrip():
    store = {}
    load_fn = lambda: store
    save_fn = lambda d: store.update(d)

    res1 = social_inbox.mark_inbox_item_handled("civitai_dm:362167:4515360", load_fn, save_fn, True)
    assert res1["handled"] is True
    assert "civitai_dm:362167:4515360" in store["inbox_state"]["handled_ids"]

    res2 = social_inbox.mark_inbox_item_handled("civitai_dm:362167:4515360", load_fn, save_fn, False)
    assert res2["handled"] is False
    assert "civitai_dm:362167:4515360" not in store["inbox_state"]["handled_ids"]


@pytest.mark.asyncio
async def test_maybe_poll_social_inbox_seeds_first_then_pushes_new():
    store = {}
    load_fn = lambda: store
    save_fn = lambda d: store.update(d)

    first_inbox = {
        "ok": True,
        "items": [
            {"key": "civitai_dm:1:100", "channel": "civitai_dm", "peer": "_Fischi_", "last_text": "Old msg", "needs_reply": True},
        ],
    }
    second_inbox = {
        "ok": True,
        "items": [
            {"key": "civitai_dm:1:100", "channel": "civitai_dm", "peer": "_Fischi_", "last_text": "Old msg", "needs_reply": True},
            {"key": "civitai_dm:2:200", "channel": "civitai_dm", "peer": "newfan", "last_text": "Love your work!", "needs_reply": True},
        ],
    }

    push_mock = AsyncMock(return_value={"sent": 1})
    with (
        patch.object(social_inbox, "fetch_unified_inbox", new=AsyncMock(side_effect=[first_inbox, second_inbox])),
        patch.object(social_inbox.push_service, "send_custom_push", new=push_mock),
    ):
        # First poll: silent seed -> 0 pushes
        sent1 = await social_inbox.maybe_poll_social_inbox(load_fn, save_fn, lambda *a, **k: "", now_ts=10000)
        assert sent1 == 0
        assert store["inbox_state"]["initialized"] is True
        assert push_mock.await_count == 0

        # Second poll after interval -> pushes ONLY for newfan
        sent2 = await social_inbox.maybe_poll_social_inbox(load_fn, save_fn, lambda *a, **k: "", now_ts=12000)
        assert sent2 == 1
        assert push_mock.await_count == 1
        kwargs = push_mock.call_args.kwargs
        assert "newfan" in kwargs["title"]
        assert kwargs["owner_only"] is True
