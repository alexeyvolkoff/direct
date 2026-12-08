import pytest
from unittest.mock import patch

import push_service
import support_service


def test_broadcast_inbox_per_reader_tracking(tmp_path):
    inbox_file = tmp_path / "push_inbox.json"
    with patch.object(push_service, "INBOX_PATH", str(inbox_file)):
        entry = push_service.record_inbox_notification(
            {"title": "System Notice", "body": "New update is live!", "url": "/"},
            owner_only=False,
            broadcast=True,
        )
        assert entry["broadcast"] is True
        assert entry["owner_only"] is False

        # Both User A (DID) and User B (DID) and Owner see the broadcast
        items_a = push_service.list_unread_inbox(owner_only=False, caller_did="did:gun:userA_pub")
        items_b = push_service.list_unread_inbox(owner_only=False, caller_did="userB_pub")
        items_owner = push_service.list_unread_inbox(owner_only=True)
        assert len(items_a) == 1
        assert len(items_b) == 1
        assert len(items_owner) == 1

        # User A marks it read -> only User A loses it; User B still sees it!
        updated = push_service.mark_inbox_read(
            notif_id=entry["id"],
            owner_only=False,
            caller_did="userA_pub",
        )
        assert updated == 1
        assert push_service.list_unread_inbox(owner_only=False, caller_did="did:gun:userA_pub") == []
        assert len(push_service.list_unread_inbox(owner_only=False, caller_did="userB_pub")) == 1


def test_did_targeted_inbox_without_push_devices_and_owner_isolation(tmp_path):
    inbox_file = tmp_path / "push_inbox.json"
    with patch.object(push_service, "INBOX_PATH", str(inbox_file)):
        # Targeted to Alex by DID (no push subscription needed)
        push_service.record_inbox_notification(
            {"title": "Ticket Resolved", "body": "Fixed!", "url": "/?support=1"},
            owner_only=False,
            target_did="did:gun:v7-ALEX123",
        )
        # Owner-only item must NEVER leak to guests
        push_service.record_inbox_notification(
            {"title": "Owner Secret", "body": "Moderation alert"},
            owner_only=True,
        )

        alex_items = push_service.list_unread_inbox(owner_only=False, caller_did="v7-ALEX123")
        assert len(alex_items) == 1
        assert alex_items[0]["title"] == "Ticket Resolved"

        other_items = push_service.list_unread_inbox(owner_only=False, caller_did="v7-OTHER999")
        assert other_items == []

        owner_items = push_service.list_unread_inbox(owner_only=True)
        assert [it["title"] for it in owner_items] == ["Owner Secret"]


def test_support_ticket_lifecycle_and_user_scoping(tmp_path):
    tickets_file = tmp_path / "support_tickets.json"
    with patch.object(support_service, "TICKETS_PATH", str(tickets_file)):
        t1 = support_service.create_ticket(
            category="bug",
            source="chat_message_report",
            description="RAG missed my README card",
            report_context={"original_prompt": "show my cards", "consent_given": True},
            user_name="Alex Axel",
            caller_did="did:gun:v7-ALEX123",
            omd_key_hash="abc123",
        )
        t2 = support_service.create_ticket(
            category="feature",
            source="support_chat",
            description="Add dark olive theme",
            user_name="Other User",
            caller_did="v7-OTHER999",
            omd_key_hash="zzz999",
        )

        all_items, summary = support_service.list_tickets(status="open")
        assert summary["open"] == 2
        assert len(all_items) == 2

        alex_mine = support_service.list_user_tickets(caller_did="v7-ALEX123")
        assert len(alex_mine) == 1
        assert alex_mine[0]["id"] == t1["id"]

        updated = support_service.update_ticket(
            t1["id"],
            status="resolved",
            admin_reply="Fixed in Fun mode RAG!",
            mark_notified=True,
        )
        assert updated["status"] == "resolved"
        assert updated["admin_reply"] == "Fixed in Fun mode RAG!"
        assert updated["resolved_at"]
        assert updated["notified_at"]

        assert support_service.delete_ticket(t2["id"]) is True
        remaining, summary2 = support_service.list_tickets(status="all")
        assert len(remaining) == 1
        assert summary2["resolved"] == 1
