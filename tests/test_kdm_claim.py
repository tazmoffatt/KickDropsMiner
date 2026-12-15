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
