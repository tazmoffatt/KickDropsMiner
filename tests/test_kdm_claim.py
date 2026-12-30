import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import types

ROOT = pathlib.Path(__file__).resolve().parents[1]

# Stub upstream modules pulled in by runner.py.
core = types.ModuleType("core")
api = types.ModuleType("core.api")
api.fetch_drop_campaigns = lambda: {"campaigns": []}
api.is_campaign_expired = lambda c: False
api.kick_live_status_by_api = lambda url: True
worker = types.ModuleType("core.worker")


class StreamWorker:
    def start(self):
        pass

    def stop(self):
        pass

    def is_alive(self):
        return True


worker.StreamWorker = StreamWorker
sys.modules["core"] = core
sys.modules["core.api"] = api
sys.modules["core.worker"] = worker

tmp = tempfile.mkdtemp()
os.environ["KICK_DATA_DIR"] = tmp
spec = importlib.util.spec_from_file_location("kdm_runner", str(ROOT / "runner.py"))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)
runner.fetch_reward_history = lambda: []

claimed_calls = []
runner.fetch_progress = lambda: (
    True,
    [
        {
            "id": "camp1",
            "name": "Test Campaign",
            "user_app_connected": True,
            "rewards": [
                {"id": "r1", "name": "Ready", "progress": 120, "required_units": 120, "claimed": False},
                {"id": "r2", "name": "Locked", "progress": 5, "required_units": 120, "claimed": False},
                {"id": "r3", "name": "Already", "progress": 120, "required_units": 120, "claimed": True},
            ],
        }
    ],
)


def fake_claim(campaign_id, reward_id):
    claimed_calls.append((campaign_id, reward_id))
    return True, {"data": {"ok": True}}


runner.claim_reward = fake_claim
runner.fetch_linked_accounts = lambda: [{"provider": "discord", "username": "tester"}]
runner.fetch_org_accounts = lambda: []
reward_claims = []
runner.fetch_reward_challenges = lambda: [
    {
        "id": "c1",
        "name": "Daily Reward",
        "recurrence": "daily",
        "status": "claimable",
        "progress": 60,
        "threshold": 60,
        "contributes_to_streak": True,
        "ends_at": None,
    }
]
runner.fetch_streak = lambda: {"current_streak": 0, "cells": []}


def fake_reward_claim(cid):
    reward_claims.append(cid)
    return True, {"data": {"winner": {"name": "Kick Large Box"}}}


runner.claim_reward_challenge = fake_reward_claim


class FakeWatcher:
    campaign = {"id": "camp1", "name": "Test Campaign", "game": "Fortnite", "connect_url": "", "organization": ""}
    url = "https://kick.com/x"
    worker = types.SimpleNamespace(elapsed_seconds=65)

    def alive(self):
        return True


runner.check_progress({"camp1": FakeWatcher()}, [], {"auto_claim": True})
assert claimed_calls == [("camp1", "r1")], claimed_calls
status = json.load(open(os.path.join(tmp, "status.json")))
assert status["claims"][0]["status"] == "claimed", status["claims"]
assert status["watching"][0]["rewards"][0]["claimed"] is True
assert status["watching"][0]["rewards"][1]["claimed"] is False
assert status["connections"]["linked_accounts"][0]["provider"] == "discord"
assert reward_claims == ["c1"], reward_claims
assert status["rewards"][0]["status"] == "claimed", status["rewards"]
assert any(c.get("kind") == "reward" and c["status"] == "claimed" and c["reward"] == "Kick Large Box" for c in status["claims"]), status["claims"]
print("auto-claim test OK:", claimed_calls, "reward:", reward_claims, status["claims"][0])

# Claim response without winner details falls back to the claimed challenge payload.
card_url = "https://ext.cdn.kick.com/chat/emotes/cards/AINTNOWAY_Uncommon_card_04547abb30344d2da205b7172180d1fb.png"
fresh_calls = {"n": 0}


def challenges_after_claim():
    fresh_calls["n"] += 1
    if fresh_calls["n"] == 1:
        return [
            {
                "id": "c9",
                "name": "Daily Reward",
                "recurrence": "daily",
                "status": "claimable",
                "progress": 60,
                "threshold": 60,
            }
        ]
    return [
        {
            "id": "c9",
            "name": "Daily Reward",
            "recurrence": "daily",
            "status": "claimed",
            "progress": 60,
            "threshold": 60,
            "claimed_at": "2026-12-15T09:12:56Z",
            "winner": "Collectible: Uncommon Card - AINTNOWAY",
            "icon": card_url,
        }
    ]


orig_fetch_progress = runner.fetch_progress
runner.fetch_progress = lambda: (True, [])
runner.fetch_reward_challenges = challenges_after_claim
runner.claim_reward_challenge = lambda cid: (True, {"data": {"ok": True}})
runner.RUNTIME["claims"] = []
runner.RUNTIME["claim_attempts"] = {}
runner.check_progress({}, [], {"auto_claim": True})
status = json.load(open(os.path.join(tmp, "status.json")))
reward_entry = [c for c in status["claims"] if c.get("kind") == "reward"][0]
assert reward_entry["reward"] == "Collectible: Uncommon Card - AINTNOWAY", reward_entry
assert reward_entry["icon"] == card_url, reward_entry
assert reward_entry["challenge_id"] == "c9", reward_entry
assert status["rewards"][0]["winner"] == "Collectible: Uncommon Card - AINTNOWAY", status["rewards"]
print("reward winner fallback OK:", reward_entry)

# Existing generic reward claim records are backfilled from claimed challenges.
claims = [
    {
        "time": 1797325975,
        "kind": "reward",
        "recurrence": "daily",
        "campaign": "Daily Reward",
        "reward": "Reward case",
        "status": "claimed",
    }
]
assert runner.backfill_reward_claims(
    [
        {
            "id": "c9",
            "name": "Daily Reward",
            "recurrence": "daily",
            "status": "claimed",
            "claimed_at": "2026-12-15T09:12:56Z",
            "winner": "Collectible: Uncommon Card - AINTNOWAY",
            "icon": card_url,
        }
    ],
    claims,
) == 1
assert claims[0]["reward"] == "Collectible: Uncommon Card - AINTNOWAY", claims
assert claims[0]["icon"] == card_url and claims[0]["challenge_id"] == "c9", claims
print("reward claim backfill OK:", claims[0])

# Earlier card-labelled claims for the same day are upgraded to the emote label.
old_claims = [
    {
        "time": 1797325975,
        "kind": "reward",
        "challenge_id": "c9",
        "reward": "Collectible: Uncommon Card - AINTNOWAY",
        "icon": card_url,
        "status": "claimed",
    }
]
assert runner.backfill_reward_claims(
    [
        {
            "id": "c9",
            "name": "Daily Reward",
            "recurrence": "daily",
            "status": "claimed",
            "claimed_at": "2026-12-15T09:12:56Z",
            "winner": "Collectible: Uncommon Emote - AINTNOWAY",
            "winner_type": "emote",
            "winner_name": "AINTNOWAY",
            "icon": card_url,
        }
    ],
    old_claims,
) == 1
assert old_claims[0]["reward"] == "Collectible: Uncommon Emote - AINTNOWAY", old_claims
assert old_claims[0]["reward_type"] == "emote" and old_claims[0]["reward_name"] == "AINTNOWAY", old_claims

# Past generic reward claims are matched to Kick's reward history by time and source.
history_claims = [
    {
        "time": 1797821917,
        "kind": "reward",
        "campaign": "Christmas Reward Case",
        "reward": "Reward case",
        "icon": "",
        "status": "claimed",
    }
]
history_entries = [
    {
        "label": "Collectible: Uncommon Emote - Santa Jam",
        "name": "Santa Jam",
        "type": "emote",
        "icon": "https://content.kick.com/public/rewards/thumbnails/santa.webp",
        "obtained_ts": 1797390017.6,
        "source": "Christmas Reward Case",
    },
    {
        "label": "Collectible: Rare Emote - Slide Thru",
        "name": "Slide Thru",
        "type": "emote",
        "icon": "https://content.kick.com/public/rewards/thumbnails/slide.webp",
        "obtained_ts": 1797821919.2,
        "source": "Christmas Reward Case",
    },
]
assert runner.backfill_reward_claims([], history_claims, history_entries) == 1
assert history_claims[0]["reward"] == "Collectible: Rare Emote - Slide Thru", history_claims
assert history_claims[0]["reward_type"] == "emote" and history_claims[0]["reward_name"] == "Slide Thru", history_claims
assert history_claims[0]["icon"] == "https://content.kick.com/public/rewards/thumbnails/slide.webp", history_claims

# Older generic claims with Kick's XP placeholder icon are duplicate watch-time rewards.
xp_claims = [
    {
        "time": 1797735647,
        "kind": "reward",
        "campaign": "Christmas Reward Case",
        "reward": "Reward case",
        "icon": "https://ext.cdn.kick.com/placeholder/placeholderxp.png",
        "status": "claimed",
    }
]
assert runner.backfill_reward_claims([], xp_claims, history_entries) == 1
assert xp_claims[0]["reward"] == "Watch time", xp_claims
assert xp_claims[0]["reward_type"] == "watch_time" and xp_claims[0]["reward_name"] == "XP", xp_claims

# Reward claims record emote type, name and icon from the challenge catalog.
emote_catalog = {
    "emb1": {
        "name": "Slide Thru",
        "type": "emote",
        "rarity": "rare",
        "thumbnail_url": "https://content.kick.com/public/rewards/thumbnails/slide.webp",
    }
}
orig_fetch_catalog = runner.fetch_reward_catalog
runner.fetch_reward_catalog = lambda cid: emote_catalog if str(cid) == "c10" else {}
runner.fetch_reward_challenges = lambda: [
    {
        "id": "c10",
        "name": "Christmas Reward Case",
        "recurrence": "daily",
        "status": "claimable",
        "progress": 90,
        "threshold": 90,
    }
]
emote_card_url = "https://ext.cdn.kick.com/chat/emotes/cards/SlideThru_Rare_card_abc123.png"
runner.claim_reward_challenge = lambda cid: (
    True,
    {"data": {"winner": {"id": "emb1", "rarity": "rare", "card_url": emote_card_url}}},
)
runner.RUNTIME["claims"] = []
runner.RUNTIME["claim_attempts"] = {}
runner.check_progress({}, [], {"auto_claim": True})
status = json.load(open(os.path.join(tmp, "status.json")))
emote_claim = [c for c in status["claims"] if c.get("kind") == "reward"][0]
assert emote_claim["reward"] == "Collectible: Rare Emote - Slide Thru", emote_claim
assert emote_claim["reward_type"] == "emote" and emote_claim["reward_name"] == "Slide Thru", emote_claim
assert emote_claim["icon"] == emote_card_url, emote_claim
assert status["rewards"][0]["winner_type"] == "emote", status["rewards"]
print("reward emote claim OK:", emote_claim)
runner.fetch_reward_catalog = orig_fetch_catalog
runner.fetch_progress = orig_fetch_progress

# Failure path with connect_url, and cooldown prevents rapid repeat.
claimed_calls.clear()
runner.RUNTIME["claims"] = []
runner.RUNTIME["claim_attempts"] = {}
runner.fetch_reward_challenges = lambda: []
runner.claim_reward = lambda cid, rid: (False, {"data": {"type": "APP_NOT_CONNECTED", "connect_url": "https://example.test/connect"}})
runner.check_progress({"camp1": FakeWatcher()}, [], {"auto_claim": True})
status = json.load(open(os.path.join(tmp, "status.json")))
assert status["claims"][0]["status"] == "failed"
assert status["claims"][0]["connect_url"] == "https://example.test/connect"
assert status["connections"]["campaigns"][0]["required"] is True, status["connections"]
assert status["connections"]["campaigns"][0]["connect_url"] == "https://example.test/connect", status["connections"]
runner.check_progress({"camp1": FakeWatcher()}, [], {"auto_claim": True})
status = json.load(open(os.path.join(tmp, "status.json")))
assert len(status["claims"]) == 1, status["claims"]
print("claim failure + cooldown OK:", status["claims"][0])

# Off switch: no claim attempted.
claimed_calls.clear()
runner.RUNTIME["claims"] = []
runner.RUNTIME["claim_attempts"] = {}
runner.claim_reward = lambda cid, rid: (claimed_calls.append((cid, rid)) or (True, {}))
runner.check_progress({"camp1": FakeWatcher()}, [], {"auto_claim": False})
assert claimed_calls == []
print("auto_claim off OK")

# Kick sends per-reward progress as a 0..1 fraction and total minutes in
# progress_units; auto-claim must use the campaign minutes.
assert runner.reward_progress_units({"progress_units": 130}, {"progress": 1, "required_units": 120}) == 120
assert runner.reward_progress_units({"progress_units": 130}, {"progress": 0.5, "required_units": 240}) == 130
assert runner.reward_progress_units({}, {"progress": 0.5, "required_units": 60}) == 30
assert runner.reward_progress_units({}, {"progress": 120, "required_units": 120}) == 120
assert runner.format_progress_units(130.0) == "130"
assert runner.format_progress_units(0.9388889) == "0.9"
assert runner.reward_image_url("drops/reward-image/a.png") == "https://ext.cdn.kick.com/drops/reward-image/a.png"
assert runner.reward_image_url("https://evil.test/a.png") == ""

claimed_calls.clear()
runner.RUNTIME["claims"] = []
runner.RUNTIME["claim_attempts"] = {}
runner.RUNTIME["connection_alerts"] = {}
runner.RUNTIME["drop_claimed_at"] = {}
runner.fetch_progress = lambda: (
    True,
    [
        {
            "id": "camp1",
            "name": "Fraction Campaign",
            "progress_units": 130,
            "user_app_connected": True,
            "rewards": [
                {"id": "f1", "name": "Fraction Ready", "progress": 1, "required_units": 120, "claimed": False},
                {"id": "f2", "name": "Fraction Locked", "progress": 0.5, "required_units": 240, "claimed": False},
            ],
        }
    ],
)
runner.claim_reward = lambda cid, rid: (claimed_calls.append((cid, rid)) or (True, {"data": {"ok": True}}))
runner.fetch_reward_challenges = lambda: []
runner.check_progress({"camp1": FakeWatcher()}, [], {"auto_claim": True})
status = json.load(open(os.path.join(tmp, "status.json")))
assert claimed_calls == [("camp1", "f1")], claimed_calls
watching_rewards = status["watching"][0]["rewards"]
assert watching_rewards[0]["claimed"] is True and watching_rewards[0]["progress"] == 120, watching_rewards
assert watching_rewards[1]["claimed"] is False and watching_rewards[1]["progress"] == 130, watching_rewards
assert watching_rewards[0]["icon"] == ""
assert isinstance(watching_rewards[0]["claimed_at"], int) and watching_rewards[0]["claimed_at"] > 0, watching_rewards
assert watching_rewards[1]["claimed_at"] is None, watching_rewards
assert "f1" in status["drop_claimed_at"], status["drop_claimed_at"]
drop_records = {d["id"]: d for d in status["drop_inventory"]}
assert drop_records["f1"]["claimed"] is True and drop_records["f1"]["status"] == "claimed", drop_records
assert drop_records["f1"]["claimed_at"] == watching_rewards[0]["claimed_at"], drop_records
assert drop_records["f2"]["claimed"] is False and drop_records["f2"]["progress"] == 130, drop_records
runner.RUNTIME["drop_claimed_at"] = {}
runner.RUNTIME["drop_inventory"] = {}
runner.load_runtime()
assert "f1" in runner.RUNTIME["drop_claimed_at"], runner.RUNTIME["drop_claimed_at"]
assert "f1" in runner.RUNTIME["drop_inventory"], runner.RUNTIME["drop_inventory"]
runner.record_drop_inventory(
    [{"id": "old", "name": "Old Campaign", "status": "expired", "rewards": [{"id": "o1", "name": "Old Drop", "claimed": True}]}],
    100,
)
assert "o1" not in runner.RUNTIME["drop_inventory"], runner.RUNTIME["drop_inventory"]
# Unclaimed drops from campaigns missing from progress are pruned once stale;
# claimed history remains.
runner.RUNTIME["drop_inventory"] = {
    "stale-unclaimed": {"id": "stale-unclaimed", "name": "Gone", "claimed": False, "updated": 100},
    "stale-claimed": {"id": "stale-claimed", "name": "Kept", "claimed": True, "updated": 100},
    "fresh-unclaimed": {"id": "fresh-unclaimed", "name": "Recent", "claimed": False, "updated": 1000000},
}
runner.record_drop_inventory([], 1000000)
assert "stale-unclaimed" not in runner.RUNTIME["drop_inventory"], runner.RUNTIME["drop_inventory"]
assert "stale-claimed" in runner.RUNTIME["drop_inventory"], runner.RUNTIME["drop_inventory"]
assert "fresh-unclaimed" in runner.RUNTIME["drop_inventory"], runner.RUNTIME["drop_inventory"]
# Ignored campaigns are hidden from inventory and failed-claim rows are pruned.
runner.RUNTIME["drop_inventory"]["ignored-drop"] = {
    "id": "ignored-drop", "campaign_id": "ignored-camp", "name": "Ignored", "claimed": False, "updated": 1000000,
}
runner.RUNTIME["drop_inventory"]["ignored-claimed"] = {
    "id": "ignored-claimed", "campaign_id": "ignored-camp", "name": "Ignored Claimed", "claimed": True, "updated": 1000000,
}
runner.record_drop_inventory(
    [{
        "id": "ignored-camp",
        "name": "Ignored",
        "rewards": [
            {"id": "ignored-drop", "name": "Ignored", "claimed": False, "required_units": 60},
            {"id": "ignored-claimed-2", "name": "Ignored Claimed 2", "claimed": True, "required_units": 60},
        ],
    }],
    1000000,
    ["ignored-camp"],
)
assert "ignored-drop" not in runner.RUNTIME["drop_inventory"], runner.RUNTIME["drop_inventory"]
assert "ignored-claimed" in runner.RUNTIME["drop_inventory"], runner.RUNTIME["drop_inventory"]
assert "ignored-claimed-2" in runner.RUNTIME["drop_inventory"], runner.RUNTIME["drop_inventory"]
runner.RUNTIME["claims"] = [
    {"campaign_id": "ignored-camp", "campaign": "Ignored", "reward": "Ignored", "status": "failed"},
    {"campaign_id": "ignored-camp", "campaign": "Ignored", "reward": "Ignored Claimed", "status": "claimed"},
    {"campaign_id": "keep-camp", "campaign": "Keep", "reward": "Keep", "status": "claimed"},
]
runner.RUNTIME["rewards"] = []
runner.RUNTIME["streak"] = {}
runner.fetch_progress = lambda: (True, [])
runner.fetch_reward_challenges = lambda: []
runner.check_progress({}, [], {"auto_claim": True, "ignored_campaigns": ["ignored-camp"]})
assert sorted(c["reward"] for c in runner.RUNTIME["claims"]) == ["Ignored Claimed", "Keep"], runner.RUNTIME["claims"]
runner.fetch_progress = orig_fetch_progress
print("fraction progress auto-claim OK:", watching_rewards)

# Connection alerts fire once when Kick reports the app is unlinked, then once on restore.
notifications = []
orig_notify_discord = runner.notify_discord
runner.notify_discord = lambda url, title, desc, color=0x10B981: notifications.append((title, desc, color))
runner.RUNTIME["claims"] = []
runner.RUNTIME["claim_attempts"] = {}
runner.RUNTIME["connection_alerts"] = {}
runner.fetch_progress = lambda: (
    True,
    [
        {
            "id": "camp1",
            "name": "Connect Campaign",
            "progress_units": 0,
            "user_app_connected": False,
            "rewards": [{"id": "x1", "name": "Locked", "progress": 0, "required_units": 60, "claimed": False}],
        }
    ],
)
connect_campaign = {
    "id": "camp1",
    "name": "Connect Campaign",
    "status": "active",
    "connect_url": "https://connect.test/start",
    "organization": "Facepunch Studios",
    "organization_id": "org-1",
}
settings = {"auto_claim": True, "notify_on_disconnect": True, "discord_webhook": "https://discord.com/api/webhooks/x/y"}
runner.check_progress({"camp1": FakeWatcher()}, [connect_campaign], settings)
assert len(notifications) == 1 and notifications[0][0] == "Kick connection required", notifications
assert "https://connect.test/start" in notifications[0][1], notifications
runner.check_progress({"camp1": FakeWatcher()}, [connect_campaign], settings)
assert len(notifications) == 1, notifications
status = json.load(open(os.path.join(tmp, "status.json")))
assert status["connections"]["campaigns"][0]["required"] is True, status["connections"]
runner.fetch_progress = lambda: (
    True,
    [
        {
            "id": "camp1",
            "name": "Connect Campaign",
            "progress_units": 5,
            "user_app_connected": True,
            "rewards": [{"id": "x1", "name": "Locked", "progress": 0.08, "required_units": 60, "claimed": False}],
        }
    ],
)
runner.check_progress({"camp1": FakeWatcher()}, [connect_campaign], settings)
assert len(notifications) == 2 and notifications[1][0] == "Kick connection restored", notifications
print("connection alerts OK:", [n[0] for n in notifications])

# Transient webhook network failures retry once, then succeed.
import urllib.request

runner.notify_discord = orig_notify_discord
sleeps = []
runner.time.sleep = lambda seconds: sleeps.append(seconds)
attempts = {"n": 0}


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return b"ok"


def flaky_urlopen(request, timeout=0):
    attempts["n"] += 1
    if attempts["n"] == 1:
        raise urllib.error.URLError("temporary")
    return FakeResponse()


orig_urlopen = urllib.request.urlopen
urllib.request.urlopen = flaky_urlopen
try:
    runner.notify_discord("https://discord.com/api/webhooks/1/token", "Retry test", "body")
finally:
    urllib.request.urlopen = orig_urlopen
assert attempts["n"] == 2 and sleeps == [2], (attempts, sleeps)
print("webhook retry OK")
