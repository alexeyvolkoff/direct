import time
from datetime import datetime
from unittest.mock import patch

import pytest

from extensions import admin_console


def test_normalize_referrer_host():
    assert admin_console.normalize_referrer_host("https://aihorde.net/tools") == "aihorde.net"
    assert admin_console.normalize_referrer_host("https://t.co/abc123") == "x.com"
    assert admin_console.normalize_referrer_host("https://old.reddit.com/r/LocalLLaMA/comments/123") == "reddit.com"
    assert admin_console.normalize_referrer_host("https://www.google.co.uk/search?q=direct") == "google.com"
    assert admin_console.normalize_referrer_host("https://civitai.com/models/123") == "civitai.com"
    assert admin_console.normalize_referrer_host("android-app://com.reddit.frontpage/") == "reddit.com"
    # Self domains must be filtered out
    assert admin_console.normalize_referrer_host("https://aiassistant.direct/") == ""
    assert admin_console.normalize_referrer_host("https://imagine.direct/studio") == ""
    assert admin_console.normalize_referrer_host("https://disk.direct/") == ""
    assert admin_console.normalize_referrer_host("http://localhost:5173/") == ""
    assert admin_console.normalize_referrer_host("-") == ""


def test_parse_acquisition_header():
    now_i = int(time.time())
    hdr = f"src=aihorde.net&land=aiassistant.direct&path=%2F&us=aihorde&um=listing&uc=launch&fs={now_i - 120}&ref=https%3A%2F%2Faihorde.net%2F"
    parsed = admin_console.parse_acquisition_header(hdr)
    assert parsed["ref_host"] == "aihorde.net"
    assert parsed["referrer"] == "https://aihorde.net/"
    assert parsed["landing_host"] == "aiassistant.direct"
    assert parsed["utm_source"] == "aihorde"
    assert parsed["utm_medium"] == "listing"
    assert parsed["utm_campaign"] == "launch"
    assert parsed["first_seen"] == now_i - 120

    # Future or pre-2024 timestamps are ignored
    bad_fs = admin_console.parse_acquisition_header("src=direct&fs=9999999999")
    assert bad_fs["first_seen"] == 0
    assert bad_fs["ref_host"] == "direct"


def test_record_user_acquisition_merges_okp_and_upgrades_direct(tmp_path, monkeypatch):
    acq_file = tmp_path / "user_acquisition.json"
    monkeypatch.setattr(admin_console, "USER_ACQUISITION_PATH", acq_file)
    monkeypatch.setattr(admin_console, "_ACQ_CACHE", None)
    monkeypatch.setattr(admin_console, "_ACQ_DIRTY_SINCE", 0.0)

    # First hit arrives only with token prefix & direct landing
    admin_console.record_user_acquisition(
        omd_key="f53d2f3b99999999",
        acq_header="src=direct&land=aiassistant.direct",
        platform="web",
        path="/chat/stream",
        method="POST",
    )
    store1 = admin_console._load_user_acquisition()
    assert "okp:f53d2f3b" in store1
    assert store1["okp:f53d2f3b"]["ref_host"] == "direct"
    assert store1["okp:f53d2f3b"]["chat_count"] == 1

    # Second hit arrives with DID + real external referrer -> folds okp record and upgrades direct
    did = "A" * 44
    admin_console.record_user_acquisition(
        did=f"did:gun:{did}",
        omd_key="f53d2f3b99999999",
        acq_header="src=aihorde.net&land=aiassistant.direct&ref=https%3A%2F%2Faihorde.net%2F",
        platform="web",
        path="/krea/generate",
        method="POST",
    )
    store2 = admin_console._load_user_acquisition()
    assert "okp:f53d2f3b" not in store2
    assert did in store2
    rec = store2[did]
    assert rec["ref_host"] == "aihorde.net"
    assert rec["referrer"] == "https://aihorde.net/"
    assert rec["chat_count"] == 1
    assert rec["studio_count"] == 1

    # Subsequent direct visit must NOT overwrite real source
    admin_console.record_user_acquisition(
        did=did,
        acq_header="src=direct&land=disk.direct",
        path="/chat/stream",
        method="POST",
    )
    store3 = admin_console._load_user_acquisition()
    assert store3[did]["ref_host"] == "aihorde.net"
    assert store3[did]["chat_count"] == 2


def test_build_unified_users_new_today_and_source_priority():
    # Fixed reference time: 2026-12-15 12:00:00 local time
    now_dt = datetime(2026, 12, 15, 12, 0, 0)
    now_ts = int(now_dt.timestamp())
    today_morning = int(datetime(2026, 12, 15, 8, 30, 0).timestamp())
    yesterday_eve = int(datetime(2026, 12, 14, 18, 0, 0).timestamp())
    old_user_ts = int(datetime(2026, 11, 1, 10, 0, 0).timestamp())

    did_today = "B" * 44
    did_yest = "C" * 44
    did_old = "D" * 44
    did_test = "E" * 44
    did_ephem = "F" * 44

    gw_stats = {
        "ok": True,
        "gun_hub": {
            "users": [
                {
                    "did": did_today,
                    "alias": "alice",
                    "name": "Alice",
                    "email": "",
                    "provider": "password",
                    "has_login": True,
                    "devices": 1,
                    "shares": 0,
                    "omd_key_prefix": "1111aaaa",
                    "omd_key_hash": "hash_alice",
                    "first_seen": today_morning,
                    "last_seen": today_morning + 60,
                    "created_at": today_morning + 60,
                },
                {
                    "did": did_yest,
                    "alias": "cinderrot",
                    "name": "cinderrot",
                    "email": "",
                    "provider": "password",
                    "has_login": True,
                    "devices": 1,
                    "shares": 0,
                    "omd_key_prefix": "f53d2f3b",
                    "omd_key_hash": "hash_cinder",
                    "first_seen": yesterday_eve,
                    "last_seen": yesterday_eve + 600,
                    "created_at": yesterday_eve + 600,
                },
                {
                    "did": did_old,
                    "alias": "veteran",
                    "name": "Veteran",
                    "email": "vet@mail.io",
                    "provider": "google",
                    "has_login": True,
                    "devices": 2,
                    "shares": 1,
                    "first_seen": old_user_ts,
                    "last_seen": now_ts - 60,  # Active today, but registered a month ago!
                    "created_at": now_ts - 60,
                },
                {
                    "did": did_test,
                    "alias": "smoketest_99",
                    "name": "smoketest_99",
                    "email": "",
                    "provider": "password",
                    "has_login": True,
                    "devices": 1,
                    "shares": 0,
                    "first_seen": today_morning,
                    "last_seen": today_morning,
                    "created_at": today_morning,
                },
                {
                    "did": did_ephem,
                    "alias": "",
                    "name": "",
                    "email": "",
                    "provider": "did",
                    "has_login": False,
                    "devices": 0,
                    "shares": 0,
                    "first_seen": today_morning,
                    "last_seen": today_morning,
                    "created_at": today_morning,
                },
            ]
        },
        "nginx_referrals": {
            "f53d2f3b": {
                "reg_ts": yesterday_eve,
                "last_ts": yesterday_eve + 600,
                "ref_host": "aihorde.net",
                "referrer": "https://aihorde.net/",
                "landing_host": "aiassistant.direct",
                "landing_path": "/",
                "platform": "web",
            },
            "1111aaaa": {
                "reg_ts": today_morning,
                "last_ts": today_morning,
                "ref_host": "direct",
                "landing_host": "imagine.direct",
                "platform": "web",
            },
        },
    }

    # Client-reported acquisition upgrades alice from nginx 'direct' -> 'reddit.com'
    # plus adds an active brand-new anonymous guest not yet in GunDB
    acq_override = {
        did_today: {
            "did": did_today,
            "omd_key_prefix": "1111aaaa",
            "first_seen": today_morning - 30,
            "last_seen": today_morning + 120,
            "ref_host": "reddit.com",
            "referrer": "https://www.reddit.com/r/LocalLLaMA/",
            "landing_host": "imagine.direct",
            "utm_source": "reddit",
            "chat_count": 2,
            "studio_count": 1,
        },
        "okp:9999bbbb": {
            "did": "",
            "omd_key_prefix": "9999bbbb",
            "first_seen": today_morning + 1800,
            "last_seen": today_morning + 1900,
            "ref_host": "github.com",
            "referrer": "https://github.com/alexeyvolkoff/ComfyUI-StrataRing",
            "landing_host": "aiassistant.direct",
            "chat_count": 3,
            "studio_count": 0,
        },
    }

    with (
        patch.object(admin_console.push_service, "list_subscriptions", return_value=[]),
        patch.object(admin_console, "list_user_groups", return_value={}),
    ):
        users, summary = admin_console._build_unified_users(
            gw_stats,
            now_ts=now_ts,
            acq_store_override=acq_override,
        )

    by_id = {u["identity_id"]: u for u in users}

    # Alice: new today, client reddit.com beats nginx direct
    alice = by_id[did_today]
    assert alice["is_new_today"] is True
    assert alice["is_new_24h"] is True
    assert alice["source_host"] == "reddit.com"
    assert alice["landing_host"] == "imagine.direct"
    assert alice["chat_count"] == 2
    assert alice["studio_count"] == 1

    # Cinderrot: yesterday evening -> NOT today, YES 24h & 7d, nginx aihorde.net matched via okp!
    cinder = by_id[did_yest]
    assert cinder["is_new_today"] is False
    assert cinder["is_new_24h"] is True
    assert cinder["is_new_7d"] is True
    assert cinder["source_host"] == "aihorde.net"
    assert cinder["landing_host"] == "aiassistant.direct"

    # Veteran: active today, first_seen 1 month ago -> NOT new today/24h/7d!
    vet = by_id[did_old]
    assert vet["is_new_today"] is False
    assert vet["is_new_24h"] is False
    assert vet["is_new_7d"] is False

    # Test & empty ephemeral DIDs excluded from new_today
    assert by_id[did_test]["is_new_today"] is False
    assert by_id[did_ephem]["is_new_today"] is False

    # Active anonymous guest surfaced and counted today!
    guest = by_id["uid:user_9999bbbb"]
    assert guest["is_new_today"] is True
    assert guest["source_host"] == "github.com"
    assert guest["account_kind"] == "anon_guest"

    assert summary["new_today"] == 2
    assert summary["new_24h"] == 3
    assert summary["new_7d"] == 3
    assert summary["new_today_by_source"] == {"reddit.com": 1, "github.com": 1}
    assert summary["new_24h_by_source"]["aihorde.net"] == 1
