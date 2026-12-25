import sys
from types import SimpleNamespace
from unittest.mock import patch

import api


def _make_req(headers: dict, host: str = "127.0.0.1", path: str = "/chat/stream"):
    # Case-insensitive header lookup like Starlette Headers
    lower_map = {k.lower(): v for k, v in headers.items()}

    class _Headers:
        def get(self, key, default=None):
            return lower_map.get(key.lower(), default)

    return SimpleNamespace(
        headers=_Headers(),
        client=SimpleNamespace(host=host),
        url=SimpleNamespace(path=path),
    )


def test_unpaired_guest_cannot_escalate_via_role_owner_or_private_mode():
    """Regression: unpaired guest DID with proxied role=owner & pm=1 must NOT get owner/private access."""
    req = _make_req(
        {
            "X-OMD-Caller-Role": "owner",
            "X-OMD-Private-Mode": "1",
            "X-OMD-Caller-DID": "58JkCFUedzrB9BDTRMFl3b0tpxnQj0o8Pn_RU1QJktw.fake",
        }
    )
    guest_ctx = SimpleNamespace(user_id="user_61f00409")

    with patch.object(api, "is_did_paired", return_value=False), patch.object(
        api, "validated_node_owner", return_value=False
    ):
        assert api.trusted_private_access(req, guest_ctx) is False
        assert api.trusted_owner_access(req, guest_ctx) is False
        assert api.trusted_owner_access(req) is False
        assert api.require_node_owner(req, guest_ctx) is False


def test_guest_user_id_without_did_cannot_escalate_via_role_owner():
    req = _make_req({"X-OMD-Caller-Role": "owner", "X-OMD-Private-Mode": "1"})
    guest_ctx = SimpleNamespace(user_id="user_61f00409")

    with patch.object(api, "is_did_paired", return_value=False), patch.object(
        api, "validated_node_owner", return_value=False
    ):
        assert api.trusted_private_access(req, guest_ctx) is False
        assert api.trusted_owner_access(req, guest_ctx) is False
        assert api.require_node_owner(req, guest_ctx) is False


def test_paired_owner_did_and_validated_node_owner_allowed():
    req = _make_req(
        {
            "X-OMD-Caller-Role": "owner",
            "X-OMD-Private-Mode": "1",
            "X-OMD-Caller-DID": "paired_owner_did_pub",
        }
    )
    owner_ctx = SimpleNamespace(user_id="alexey")

    with patch.object(api, "is_did_paired", return_value=True), patch.object(
        api, "validated_node_owner", return_value=False
    ):
        assert api.trusted_private_access(req, owner_ctx) is True
        assert api.trusted_owner_access(req, owner_ctx) is True
        assert api.require_node_owner(req, owner_ctx) is True

    with patch.object(api, "is_did_paired", return_value=False), patch.object(
        api, "validated_node_owner", return_value=True
    ):
        assert api.trusted_private_access(req, owner_ctx) is True
        assert api.trusted_owner_access(req, owner_ctx) is True
        assert api.require_node_owner(req, owner_ctx) is True
