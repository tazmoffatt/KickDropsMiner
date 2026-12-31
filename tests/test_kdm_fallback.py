import importlib.util
import os
import pathlib
import sys
import tempfile
import time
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
os.environ["FLARESOLVERR_URL"] = "http://fs.test:8191/v1/"
spec = importlib.util.spec_from_file_location("kdm_runner", str(ROOT / "runner.py"))
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

assert runner.FS_URL == "http://fs.test:8191/v1", runner.FS_URL

now = time.time()
campaigns = [
    {"id": "a", "name": "Alpha", "status": "active", "connect_url": "https://x", "category_id": 1},
    {"id": "b", "name": "Beta", "status": "active", "connect_url": "", "category_id": 2},
    {"id": "c", "name": "Gamma", "status": "ended", "connect_url": "", "category_id": 3},
]
assert runner.reward_needs_watch({"status": "in_progress", "progress": 6, "threshold": 60}) is True
assert runner.reward_needs_watch({"status": "in_progress", "progress": 60, "threshold": 60}) is False
assert runner.reward_needs_watch({"status": "claimable", "progress": 60, "threshold": 60}) is False
assert runner.reward_needs_watch({"status": "claimed", "progress": 60, "threshold": 60}) is False
assert runner.any_reward_needs_watch([{"status": "claimed", "threshold": 60}]) is False
assert runner.any_reward_needs_watch([{"status": "in_progress", "progress": 1, "threshold": 60}]) is True
pick = runner.pick_fallback_campaign(campaigns, {}, now)
assert pick["id"] == "b", pick
assert runner.pick_fallback_campaign(campaigns, {"b": now + 120}, now)["id"] == "a"
assert runner.pick_fallback_campaign(campaigns, {"a": now + 120, "b": now + 120}, now) is None
reward_fallback = runner.reward_fallback_campaign()
assert reward_fallback["id"] == runner.REWARD_FALLBACK_ID, reward_fallback
assert reward_fallback["category_id"] is None, reward_fallback
assert reward_fallback["_fallback"] is True, reward_fallback
rust_campaign = {
    "id": "rustmas",
    "name": "Rustmas 2026",
    "status": "active",
    "game": "Rust",
    "game_slug": "rust",
    "category_id": 13,
}
categorized_fallback = runner.reward_fallback_campaign([rust_campaign], ["Rust"])
assert categorized_fallback["category_id"] == 13, categorized_fallback
assert runner.reward_fallback_campaign([rust_campaign], ["No Match"])["category_id"] == 13
assert runner.reward_fallback_campaign([], ["Rust"])["category_id"] is None
captured_live = {}
orig_urlopen = runner.urllib.request.urlopen


class FakeLiveResponse:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, *_args):
        import json

        return json.dumps(self.payload).encode("utf-8")


def fake_urlopen(request, timeout=20):
    captured_live["url"] = request.full_url
    return FakeLiveResponse({"data": {"livestreams": [{"channel": {"slug": "topstream"}}]}})


runner.urllib.request.urlopen = fake_urlopen
assert runner.live_channels_in_category(None, limit=5) == ["https://kick.com/topstream"]
assert "category_id=" not in captured_live["url"], captured_live
assert "limit=5" in captured_live["url"], captured_live
assert runner.pick_candidate(reward_fallback, set()) == "https://kick.com/topstream"
runner.urllib.request.urlopen = orig_urlopen
orig_live_channels = runner.live_channels_in_category
runner.live_channels_in_category = lambda category_id, limit=20: [
    "https://kick.com/a",
    "https://kick.com/b",
    "https://kick.com/c",
]
assert runner.pick_candidate(reward_fallback, set(), {"https://kick.com/a", "https://kick.com/b"}) == "https://kick.com/c"
assert runner.pick_candidate(reward_fallback, {"https://kick.com/c"}, {"https://kick.com/a"}) == "https://kick.com/b"
runner.live_channels_in_category = orig_live_channels

# Completed campaigns leave the watch queue and the active campaign snapshot.
rustmas = dict(
    campaigns[0],
    id="rustmas",
    name="Rustmas 2026",
    game="Rust",
    rewards=[{"id": "r1", "claimed": True}, {"id": "r2", "claimed": True}],
)
sunset = dict(
    campaigns[1],
    id="sunset",
    name="Sunset Drop",
    game="Grand Theft Auto VI (GTA)",
    rewards=[{"id": "r3", "claimed": True}],
)
progress = {
    "rustmas": {"status": "claimed", "rewards": rustmas["rewards"]},
    "sunset": {"status": "claimed", "rewards": sunset["rewards"]},
}
assert runner.campaign_completed(rustmas, progress["rustmas"]) is True
assert runner.campaign_completed(campaigns[0], {}) is False
assert runner.campaign_completed(
    {"id": "x", "status": "active", "rewards": [{"claimed": False}, {"claimed": True}]},
    {"rewards": [{"claimed": False}, {"claimed": True}]},
) is False
assert runner.pick_fallback_campaign([rustmas, sunset], {}, now, progress) is None
assert runner.pick_fallback_campaign([rustmas, campaigns[0]], {}, now, progress)["id"] == "a"
queue_item = runner.build_queue_item(
    campaigns[0],
    {
        "rewards": [
            {"name": "First Drop", "claimed": True},
            {"name": "Second Drop", "claimed": False},
            {"name": "Third Drop", "claimed": False},
        ]
    },
)
assert queue_item["reward"] == "Second Drop", queue_item
assert queue_item["drops"] == [
    {"name": "First Drop", "claimed": True},
    {"name": "Second Drop", "claimed": False},
    {"name": "Third Drop", "claimed": False},
], queue_item
runner.write_campaigns([rustmas, sunset, dict(campaigns[0], game="Alpha")], progress)
snapshot = __import__("json").loads(pathlib.Path(runner.CAMPAIGNS_FILE).read_text(encoding="utf-8"))
assert snapshot["games"] == [{"name": "Alpha", "campaigns": 1}], snapshot
assert runner.clearance_refresh_due(2000, 0, 0) is True
assert runner.clearance_refresh_due(2000, 2000, 0) is False
assert runner.clearance_refresh_due(4000, 2000, 3701) is False
assert runner.clearance_refresh_due(4000, 2000, 3700) is True

# Watchers must verify the streamer stays in the campaign category.
captured_worker = {}
orig_worker = runner.StreamWorker


class CaptureWorker:
    def __init__(self, **kwargs):
        captured_worker.update(kwargs)

    def start(self):
        pass

    def stop(self):
        pass


runner.StreamWorker = CaptureWorker
runner.CampaignWatcher({"id": "a", "name": "Alpha", "category_id": 13155}, "https://kick.com/test", {})
runner.StreamWorker = orig_worker
assert captured_worker.get("required_category_id") == 13155, captured_worker

# Slow-crediting channels rotate after the watch window without enough progress.
entry = {
    "progress_units": 10,
    "rewards": [
        {"id": "r1", "claimed": True, "required_units": 10, "progress": 1},
        {"id": "r2", "claimed": False, "required_units": 60, "progress": 10 / 60},
    ],
}
assert runner.campaign_watch_progress(entry) == 10, runner.campaign_watch_progress(entry)
assert runner.campaign_watch_progress(
    {"progress_units": 10, "rewards": [{"claimed": True, "required_units": 10, "progress": 1}]}
) is None
assert runner.campaign_watch_progress(
    {"progress_units": 10, "rewards": [{"claimed": False, "required_units": 10, "progress": 1}]}
) is None
stall = {}
assert not runner.watch_progress_slow(stall, "c1", "u1", 10, 1000, 480, 4)
assert not runner.watch_progress_slow(stall, "c1", "u1", 11, 1479, 480, 4)
assert runner.watch_progress_slow(stall, "c1", "u1", 12, 1480, 480, 4)
assert not runner.watch_progress_slow(stall, "c1", "u2", 12, 1480, 480, 4)
assert not runner.watch_progress_slow(stall, "c1", "u2", 15, 1480, 480, 4)
assert runner.watch_progress_slow(stall, "c1", "u2", 15, 1960, 480, 4)
assert not runner.watch_progress_slow(stall, "c1", "u2", None, 2500, 480, 4)
assert "c1" not in stall

# Connections: unknown link state is not shown as missing; failures confirm it.
rotk = {
    "id": "rotk",
    "name": "ROTK X KICK",
    "game": "Return Of The King",
    "status": "active",
    "organization_id": "org1",
    "organization": "Return Of The King",
    "connect_url": "https://rotk.app/connections/kick",
}
conns = runner.compute_connections([rotk], [], [], [], [])
group = conns["campaigns"][0]
assert group["connected"] is False and group["known"] is False and group["required"] is False, group
conns = runner.compute_connections([rotk], [{"id": "rotk", "user_app_connected": True}], [], [], [])
group = conns["campaigns"][0]
assert group["connected"] is True and group["known"] is True and group["required"] is False, group
failed = [
    {
        "status": "failed",
        "campaign_id": "rotk",
        "campaign": "ROTK X KICK",
        "game": "Return Of The King",
        "organization_id": "org1",
        "organization": "Return Of The King",
        "detail": "APP_NOT_CONNECTED",
        "connect_url": "https://rotk.app/connections/kick",
    }
]
conns = runner.compute_connections([rotk], [], [], [], failed)
group = conns["campaigns"][0]
assert group["connected"] is False and group["known"] is True and group["required"] is True, group
assert group["detail"] == "APP_NOT_CONNECTED", group
# A failed claim for an inactive campaign still creates a needed connection.
conns = runner.compute_connections([], [], [], [], failed)
group = conns["campaigns"][0]
assert group["required"] is True and group["organization"] == "Return Of The King", group
parsed = runner._org_accounts_from_payload(
    {"data": {"accounts": [{"organization": {"id": "org-x", "name": "Facepunch"}, "provider": "facepunch"}]}}
)
assert parsed == [{"organization_id": "org-x", "organization_name": "Facepunch", "provider": "facepunch"}], parsed

# Reward winner labels and icons are parsed from Kick's challenge data.
card_url = "https://ext.cdn.kick.com/chat/emotes/cards/AINTNOWAY_Uncommon_card_04547abb30344d2da205b7172180d1fb.png"
card_winner = {"card_url": card_url, "id": "card1", "rarity": "uncommon", "thumbnail_url": "https://files.kick.com/emotes/5748043/fullsize"}
assert runner.reward_winner_name({"data": {"winner": card_winner}}) == "Collectible: Uncommon Card - AINTNOWAY"
assert runner.reward_winner_icon_from_body({"data": {"winner": card_winner}}) == card_url
assert runner.reward_winner_name({"data": {"winner": {"name": "Kick Large Box"}}}) == "Kick Large Box"
assert runner.reward_winner_icon({"card_url": "http://evil.test/x.png"}) == ""
emote_catalog = {
    "card1": {
        "name": "AINTNOWAY",
        "type": "emote",
        "rarity": "uncommon",
        "thumbnail_url": "https://files.kick.com/emotes/5748043/fullsize",
    }
}
emote_details = runner.reward_winner_details(card_winner, emote_catalog)
assert emote_details["label"] == "Collectible: Uncommon Emote - AINTNOWAY", emote_details
assert emote_details["type"] == "emote" and emote_details["name"] == "AINTNOWAY", emote_details
assert emote_details["icon"] == card_url, emote_details
# Emote rewards without a card image use the catalog thumbnail and display label.
slide_winner = {
    "id": "emote1",
    "rarity": "rare",
    "thumbnail_url": "https://content.kick.com/public/rewards/thumbnails/slide.webp",
}
slide_catalog = {
    "emote1": {
        "name": "Slide Thru",
        "type": "emote",
        "rarity": "rare",
        "thumbnail_url": "https://content.kick.com/public/rewards/thumbnails/slide.webp",
    }
}
slide_details = runner.reward_winner_details(slide_winner, slide_catalog)
assert slide_details["label"] == "Collectible: Rare Emote - Slide Thru", slide_details
assert slide_details["icon"] == "https://content.kick.com/public/rewards/thumbnails/slide.webp", slide_details
# Duplicate rewards convert into watch time and use Kick's XP placeholder.
xp_winner = {
    "card_url": "https://ext.cdn.kick.com/placeholder/placeholderxp.png",
    "id": "00000000-0000-0000-0000-000000000000",
    "rarity": "common",
    "thumbnail_url": "https://ext.cdn.kick.com/placeholder/placeholderxp.png",
    "watch_time": {"watch_time_minutes": 90},
}
xp_details = runner.reward_winner_details(xp_winner)
assert xp_details["label"] == "+90 min watch time" and xp_details["type"] == "watch_time", xp_details
assert xp_details["icon"] == "https://ext.cdn.kick.com/placeholder/placeholderxp.png", xp_details

orig_kick_json = runner.kick_json
runner.REWARD_CATALOG.clear()


def fake_kick_json(url, **kw):
    if url.endswith("/rewards"):
        return (
            200,
            {
                "data": [
                    {
                        "display_label": "AINTNOWAY",
                        "id": "card1",
                        "rarity": "uncommon",
                        "thumbnail_url": "https://files.kick.com/emotes/5748043/fullsize",
                        "type": "emote",
                    }
                ]
            },
        )
    return (
        200,
        {
            "data": [
                {
                    "id": "c1",
                    "name": "Daily Reward",
                    "recurrence": "daily",
                    "status": "claimed",
                    "claimed_at": "2026-12-15T09:12:56Z",
                    "condition": {"progress": 60, "threshold": 60, "type": "watch_time_minutes"},
                    "window": {"starts_at": "2026-12-15T00:00:00Z", "ends_at": "2026-12-16T00:00:00Z"},
                    "winner": card_winner,
                }
            ]
        },
    )


runner.kick_json = fake_kick_json
parsed_rewards = runner.fetch_reward_challenges()
runner.kick_json = orig_kick_json
assert parsed_rewards[0]["winner"] == "Collectible: Uncommon Emote - AINTNOWAY", parsed_rewards
assert parsed_rewards[0]["winner_type"] == "emote", parsed_rewards
assert parsed_rewards[0]["winner_name"] == "AINTNOWAY", parsed_rewards
assert parsed_rewards[0]["icon"] == card_url, parsed_rewards
assert parsed_rewards[0]["claimed_at"] == "2026-12-15T09:12:56Z", parsed_rewards
runner.REWARD_CATALOG.clear()

# Kick's reward history maps old reward-case claims to the emote that was won.
runner.REWARD_HISTORY_CACHE["time"] = 0.0
runner.REWARD_HISTORY_CACHE["entries"] = []
orig_kick_json = runner.kick_json


def fake_history_json(url, **kw):
    if url.endswith("/v2/rewards"):
        return (
            200,
            {
                "data": {
                    "rewards": [
                        {
                            "display_label": "Slide Thru",
                            "obtained_at": "2026-12-21T02:58:39.218005Z",
                            "rarity": "rare",
                            "reward_id": "rid",
                            "source_label": "Christmas Reward Case",
                            "thumbnail_url": "https://content.kick.com/public/rewards/thumbnails/slide.webp",
                            "type": "emote",
                        }
                    ]
                }
            },
        )
    return 200, {}


runner.kick_json = fake_history_json
history = runner.fetch_reward_history()
runner.kick_json = orig_kick_json
assert len(history) == 1, history
assert history[0]["label"] == "Collectible: Rare Emote - Slide Thru", history
assert history[0]["type"] == "emote" and history[0]["name"] == "Slide Thru", history
assert history[0]["source"] == "Christmas Reward Case", history
assert history[0]["icon"] == "https://content.kick.com/public/rewards/thumbnails/slide.webp", history
runner.REWARD_HISTORY_CACHE["time"] = 0.0
runner.REWARD_HISTORY_CACHE["entries"] = []

# Cookie signature changes when login cookies change, not for clearance cookies.
assert runner.auth_cookie_signature() == ""
cookie_dir = pathlib.Path(tmp) / "cookies"
cookie_dir.mkdir()
cookie_file = cookie_dir / "kick.com.json"
cookie_file.write_text('[{"name":"cf_clearance","value":"a"}]', encoding="utf-8")
assert runner.auth_cookie_signature() == ""
cookie_file.write_text('[{"name":"session_token","value":"one"}]', encoding="utf-8")
sig1 = runner.auth_cookie_signature()
assert sig1
cookie_file.write_text('[{"name":"session_token","value":"one"},{"name":"kick_session","value":"two"}]', encoding="utf-8")
sig2 = runner.auth_cookie_signature()
assert sig2 and sig2 != sig1
print("fallback, reward-idle, env and cookie-signature helpers OK")
