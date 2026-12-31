#!/usr/bin/env python3
"""Headless Kick drops runner.

Auto-joins active Kick drop campaigns for the games listed in
/config/settings.json, watches one live channel per campaign, and rotates to a
different channel when the current one goes offline or the campaign ends.

Login: import Kick cookies from the dashboard, or place them in
/config/cookies/kick.com.json. The runner merges login cookies with the
Cloudflare clearance solved by FlareSolverr.
"""

import hashlib
import json
import os
import re
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.api import (  # noqa: E402
    fetch_drop_campaigns,
    is_campaign_expired,
    kick_live_status_by_api,
)
from core.worker import StreamWorker  # noqa: E402

DATA_DIR = os.environ.get("KICK_DATA_DIR", "/config")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
CAMPAIGNS_FILE = os.path.join(DATA_DIR, "campaigns.json")
STATUS_FILE = os.path.join(DATA_DIR, "status.json")
LOG_FILE = os.path.join(DATA_DIR, "runner.log")
LOG_MAX_LINES = 600
LOG_MAX_BYTES = 262144
PROGRESS_SECONDS = max(30, int(os.environ.get("PROGRESS_SECONDS", "120")))
WATCH_STALL_SECONDS = max(120, int(os.environ.get("WATCH_STALL_SECONDS", "480")))
WATCH_MIN_CREDIT = max(1, int(os.environ.get("WATCH_MIN_CREDIT", "4")))
CLEARANCE_RETRY_SECONDS = max(30, int(os.environ.get("CLEARANCE_RETRY_SECONDS", "300")))
TOKEN_FILE = os.path.join(DATA_DIR, "session_token")
COOKIE_FILE = os.path.join(DATA_DIR, "cookies", "kick.com.json")
COOKIE_EDITOR_FILE = os.path.join(DATA_DIR, "cookies", "cookie-editor.json")
UA_FILE = os.path.join(DATA_DIR, "user_agent.txt")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
FS_URL = os.environ.get("FLARESOLVERR_URL", "http://flaresolverr:8191/v1").rstrip("/")

# Cookies that carry your login; these override FlareSolverr's anonymous values.
AUTH_COOKIE_NAMES = {"session_token", "kick_session", "KP_UIDz", "KP_UIDz-ssn", "_iidt"}

_SAMESITE = {
    "no_restriction": "None",
    "none": "None",
    "unspecified": "None",
    "lax": "Lax",
    "strict": "Strict",
}

DEFAULTS = {
    "games": ["Fortnite", "Counter-Strike 2"],
    "max_campaigns": 3,
    "refresh_minutes": 30,
    "flaresolverr_url": FS_URL,
    "hide_player": True,
    "mute": True,
    "force_160p": True,
    "auto_claim": True,
    "auto_claim_rewards": True,
    "fallback_games": True,
    "heartbeat_seconds": 60,
    "paused_until": 0,
    "disabled_games": [],
    "ignored_campaigns": [],
    "campaign_priority": [],
    "discord_webhook": "",
    "notify_on_drop_claim": True,
    "notify_on_disconnect": True,
    "notify_on_reward_claim": True,
    "notify_on_new_campaign": False,
}

CLAIMS_LIMIT = 200
COMMAND_FILE = os.path.join(DATA_DIR, "command.json")

_running = True
RUNTIME = {
    "claims": [],
    "claim_attempts": {},
    "last_error": None,
    "session_ok": None,
    "rewards": [],
    "streak": {},
    "queue": [],
    "progress_by_id": {},
    "account": {},
    "paused": False,
    "idle_reason": "",
}


def log(*args):
    line = f"{time.strftime('[%H:%M:%S]')} " + " ".join(str(arg) for arg in args)
    print(line, flush=True)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        if os.path.getsize(LOG_FILE) > LOG_MAX_BYTES:
            with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as fh:
                tail = fh.readlines()[-LOG_MAX_LINES:]
            tmp = LOG_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.writelines(tail)
            os.replace(tmp, LOG_FILE)
    except OSError:
        pass


def write_private_json(path, payload):
    """Atomically write a secret JSON file with owner-only permissions."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def load_settings():
    settings = dict(DEFAULTS)
    if os.path.exists(SETTINGS_FILE):
        try:
            with open(SETTINGS_FILE, "r", encoding="utf-8") as fh:
                settings.update(json.load(fh))
        except Exception as exc:  # noqa: BLE001
            log("settings.json invalid, using defaults:", exc)
    return settings


def write_campaigns(campaigns, progress_by_id=None):
    """Snapshot of active campaign games for the settings UI."""
    progress_by_id = progress_by_id if isinstance(progress_by_id, dict) else {}
    games = {}
    for campaign in campaigns:
        if campaign.get("status") != "active" or is_campaign_expired(campaign):
            continue
        if campaign_completed(campaign, progress_by_id.get(campaign.get("id")) or {}):
            continue
        game = (campaign.get("game") or campaign.get("game_slug") or "").strip()
        if not game:
            continue
        games[game] = games.get(game, 0) + 1
    payload = {
        "updated": int(time.time()),
        "games": [
            {"name": name, "campaigns": count}
            for name, count in sorted(games.items(), key=lambda item: item[0].lower())
        ],
    }
    tmp = CAMPAIGNS_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        os.replace(tmp, CAMPAIGNS_FILE)
    except OSError as exc:  # noqa: BLE001 - UI snapshot is optional
        log("campaigns.json write failed:", exc)


def normalize(text):
    text = (text or "").lower().replace("-", " ").replace("_", " ")
    return re.sub(r"\s+", " ", text).strip()


def game_matches(campaign, games):
    haystack = normalize(" ".join([campaign.get("game") or "", campaign.get("game_slug") or ""]))
    return any(normalize(game) and normalize(game) in haystack for game in games)


def reward_needs_watch(reward):
    """True when an active reward case still needs watch time."""
    if not isinstance(reward, dict):
        return False
    if reward.get("status") in ("claimed", "claimable"):
        return False
    threshold = reward.get("threshold") or 0
    progress = reward.get("progress") or 0
    return threshold > 0 and progress < threshold


def any_reward_needs_watch(rewards):
    return any(reward_needs_watch(reward) for reward in (rewards or []))


def campaign_completed(campaign, entry):
    """True when Kick marks the campaign claimed or every reward is claimed."""
    if not isinstance(campaign, dict):
        return False
    entry = entry if isinstance(entry, dict) else {}
    if str(entry.get("status") or "").lower() == "claimed":
        return True
    rewards = entry.get("rewards")
    if not isinstance(rewards, list) or not rewards:
        rewards = campaign.get("rewards")
    if not isinstance(rewards, list) or not rewards:
        return False
    return all(isinstance(reward, dict) and reward.get("claimed") for reward in rewards)


def pick_fallback_campaign(campaigns, cooldowns, now, progress_by_id=None):
    """Pick any active campaign to watch for watch-time rewards."""
    progress_by_id = progress_by_id if isinstance(progress_by_id, dict) else {}
    candidates = [
        campaign
        for campaign in campaigns
        if campaign.get("status") == "active"
        and not is_campaign_expired(campaign)
        and not campaign_completed(campaign, progress_by_id.get(campaign.get("id")) or {})
        and cooldowns.get(campaign.get("id"), 0) <= now
    ]
    candidates.sort(
        key=lambda campaign: (
            1 if campaign.get("connect_url") else 0,
            0 if campaign.get("category_id") else 1,
            str(campaign.get("name") or "").lower(),
        )
    )
    return candidates[0] if candidates else None


def reward_fallback_campaign(campaigns=None, games=None):
    """Generic live-channel target when reward cases need watch time.

    Prefer a live channel in a drop-enabled category for a selected game so
    watch time still credits. Never selects a completed campaign to watch.
    """
    campaigns = [c for c in (campaigns or []) if isinstance(c, dict)]
    games = [str(game) for game in (games or []) if str(game).strip()]
    category_id = None
    for game in games:
        for campaign in campaigns:
            if (
                campaign.get("status") == "active"
                and not is_campaign_expired(campaign)
                and campaign.get("category_id")
                and game_matches(campaign, [game])
            ):
                category_id = campaign.get("category_id")
                break
        if category_id:
            break
    if not category_id:
        for campaign in campaigns:
            if (
                campaign.get("status") == "active"
                and not is_campaign_expired(campaign)
                and campaign.get("category_id")
            ):
                category_id = campaign.get("category_id")
                break
    return {
        "id": REWARD_FALLBACK_ID,
        "name": "Reward case watch time",
        "game": "Kick Platform",
        "category_id": category_id,
        "channels": [],
        "_fallback": True,
    }


def refresh_clearance(url, settings):
    """Let FlareSolverr solve Cloudflare and reuse its cookies + User-Agent.

    FlareSolverr's full cookie set is used (a partial set gets challenged), with
    the login cookies from the user's export overlaid on top.
    """
    fs_url = settings.get("flaresolverr_url") or FS_URL
    try:
        payload = json.dumps({"cmd": "request.get", "url": url, "maxTimeout": 90000}).encode()
        request = urllib.request.Request(
            fs_url, data=payload, headers={"Content-Type": "application/json"}
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            data = json.load(response)
    except Exception as exc:  # noqa: BLE001
        log("flaresolverr unavailable:", exc)
        return False

    solution = data.get("solution") or {}
    ua = solution.get("userAgent")
    fs_cookies = solution.get("cookies") or []
    if data.get("status") != "ok" or not ua:
        log("flaresolverr failed:", data.get("message"))
        return False

    with open(UA_FILE, "w", encoding="utf-8") as fh:
        fh.write(ua)

    # Current jar (logged-in session, if any) is the base; FlareSolverr cookies
    # override everything except the login cookies.
    base = _read_cookies()
    if not base and os.path.exists(COOKIE_EDITOR_FILE):
        try:
            with open(COOKIE_EDITOR_FILE, "r", encoding="utf-8") as fh:
                base = [normalize_cookie(c) for c in json.load(fh) if isinstance(c, dict)]
            base = [c for c in base if c]
        except Exception:  # noqa: BLE001
            base = []
    auth = {c["name"]: c for c in base if c.get("name") in AUTH_COOKIE_NAMES}

    merged = []
    seen = set()
    for cookie in fs_cookies:
        name = cookie.get("name")
        if not name or name in seen:
            continue
        if name in auth:
            merged.append(auth[name])
        else:
            entry = {
                "name": name,
                "value": cookie.get("value"),
                "domain": cookie.get("domain") or ".kick.com",
                "path": cookie.get("path") or "/",
                "secure": bool(cookie.get("secure", True)),
            }
            if cookie.get("expiry"):
                entry["expiry"] = int(cookie["expiry"])
            merged.append(entry)
        seen.add(name)
    for name, entry in auth.items():
        if name not in seen:
            merged.append(entry)

    write_private_json(COOKIE_FILE, merged)
    log("clearance refreshed via flaresolverr:", len(merged), "cookies, UA", ua[:40] + "...")
    return True


def clearance_refresh_due(now, last_clearance, last_attempt):
    """Refresh clearance every 30 minutes, backing off after failures."""
    return now - last_clearance > 1800 and now - last_attempt >= CLEARANCE_RETRY_SECONDS


def first_channel_url(campaign):
    for channel in campaign.get("channels") or []:
        if channel.get("url"):
            return channel["url"]
    return "https://kick.com"


def normalize_cookie(cookie):
    """Convert a Cookie-Editor export entry to a Selenium add_cookie payload."""
    name = cookie.get("name")
    value = cookie.get("value")
    if not name or value is None:
        return None
    entry = {
        "name": name,
        "value": value,
        "domain": cookie.get("domain") or ".kick.com",
        "path": cookie.get("path") or "/",
        "secure": bool(cookie.get("secure", True)),
    }
    if cookie.get("httpOnly"):
        entry["httpOnly"] = True
    same_site = _SAMESITE.get(str(cookie.get("sameSite") or "lax").lower())
    if same_site:
        entry["sameSite"] = same_site
    if not cookie.get("session") and cookie.get("expirationDate"):
        try:
            entry["expiry"] = int(float(cookie["expirationDate"]))
        except (TypeError, ValueError):
            pass
    return entry


def ensure_cookies():
    """Prepare cookies for Selenium.

    Priority:
    1. `config/cookies/kick.com.json` already exists (logged-in session) -> keep it.
    2. `config/cookies/cookie-editor.json` (raw Cookie-Editor export) -> convert.
    3. a bare `config/session_token` file.
    """
    try:
        if os.path.exists(COOKIE_FILE):
            try:
                os.chmod(COOKIE_FILE, 0o600)
            except OSError:
                pass
            log("using existing cookies/kick.com.json")
            return True

        if os.path.exists(COOKIE_EDITOR_FILE):
            with open(COOKIE_EDITOR_FILE, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            entries = [normalize_cookie(cookie) for cookie in raw if isinstance(cookie, dict)]
            entries = [entry for entry in entries if entry]
            if entries:
                write_private_json(COOKIE_FILE, entries)
                log("cookies imported:", len(entries), "from cookie-editor.json")
                return True

        token = ""
        if os.path.exists(TOKEN_FILE):
            with open(TOKEN_FILE, "r", encoding="utf-8") as fh:
                token = fh.read().strip()
        if not token:
            log("WARNING: no Kick login cookies.")
            log("WARNING: open dashboard Settings -> Import Cookies; streams play but drops will NOT be credited.")
            return False

        cookies = [
            {
                "name": "session_token",
                "value": token,
                "domain": ".kick.com",
                "path": "/",
                "secure": True,
                "httpOnly": True,
            }
        ]
        write_private_json(COOKIE_FILE, cookies)
        return True
    except Exception as exc:  # noqa: BLE001
        log("cookie setup failed:", exc)
        return False


def _read_cookies():
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return []


def auth_cookie_signature():
    """Hash the login cookies so hot reload detects imports without logging them."""
    cookies = _read_cookies()
    if not isinstance(cookies, list):
        return ""
    pairs = sorted(
        (str(cookie.get("name")), str(cookie.get("value")))
        for cookie in cookies
        if isinstance(cookie, dict)
        and cookie.get("name") in AUTH_COOKIE_NAMES
        and cookie.get("value") is not None
    )
    if not pairs:
        return ""
    return hashlib.sha256(json.dumps(pairs).encode("utf-8")).hexdigest()


def _api_headers():
    cookies = _read_cookies()
    cookie_header = "; ".join(
        f"{cookie['name']}={cookie['value']}"
        for cookie in cookies
        if cookie.get("name") and cookie.get("value") is not None
    )
    token = next(
        (cookie.get("value") for cookie in cookies if cookie.get("name") == "session_token"),
        "",
    )
    headers = {
        "User-Agent": UA,
        "Accept": "application/json",
        "Origin": "https://kick.com",
        "Referer": "https://kick.com/",
    }
    if cookie_header:
        headers["Cookie"] = cookie_header
    if token:
        headers["Authorization"] = "Bearer " + token
    return headers


def kick_json(url, method="GET", payload=None, timeout=20):
    """Call a Kick API endpoint with the stored session. Returns (status, body)."""
    data = json.dumps(payload).encode() if payload is not None else None
    headers = _api_headers()
    if data:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            try:
                return response.status, json.loads(raw or b"null")
            except ValueError:
                return response.status, raw.decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw or b"null")
        except ValueError:
            return exc.code, raw.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


def auth_check():
    """Return True/False/None: does Kick accept the stored session?"""
    status, _ = fetch_progress()
    return status


def fetch_progress():
    """Return (status, progress entries). status: True/False/None."""
    if not _read_cookies():
        return None, []
    status, payload = kick_json("https://web.kick.com/api/v1/drops/progress", timeout=15)
    if status == 200 and isinstance(payload, dict):
        data = payload.get("data", [])
        return True, data if isinstance(data, list) else []
    if status is None:
        return None, []
    return status == 200, []


def reward_progress_units(entry, reward):
    """Return watch-time units earned toward a reward.

    Kick sends campaign-level ``progress_units`` (watched minutes) plus a
    per-reward ``progress`` fraction between 0 and 1. Older payloads put
    units directly in ``progress``, so keep accepting that shape.
    """
    reward = reward if isinstance(reward, dict) else {}
    entry = entry if isinstance(entry, dict) else {}
    try:
        required = float(reward.get("required_units") or 0)
    except (TypeError, ValueError):
        required = 0.0
    try:
        total = float(entry.get("progress_units") or 0)
    except (TypeError, ValueError):
        total = 0.0
    try:
        raw = float(reward.get("progress") or 0)
    except (TypeError, ValueError):
        raw = 0.0
    if total > 0:
        return min(total, required) if required > 0 else total
    if 0 < raw <= 1 and required > 1:
        return min(raw * required, required)
    return raw


def format_progress_units(value):
    """Compact watch-time progress label without noisy float tails."""
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return "0"
    if abs(number - round(number)) < 0.05:
        return str(int(round(number)))
    return f"{number:.1f}"


def campaign_watch_progress(entry):
    """Return progress for the next unclaimed reward that still needs watch time."""
    if not isinstance(entry, dict):
        return None
    for reward in entry.get("rewards") or []:
        if not isinstance(reward, dict) or reward.get("claimed"):
            continue
        required = int(reward.get("required_units") or 0)
        progress = reward_progress_units(entry, reward)
        if required > 0 and progress < required:
            return progress
        return None
    return None


def watch_progress_slow(state, campaign_id, url, progress, now, window, min_credit):
    """Return True when a channel earns too little watch credit in a window."""
    if progress is None:
        state.pop(campaign_id, None)
        return False
    current = state.get(campaign_id)
    if (
        not current
        or current.get("url") != url
        or progress < (current.get("progress") or 0)
    ):
        state[campaign_id] = {"url": url, "progress": progress, "since": now}
        return False
    elapsed = now - (current.get("since") or now)
    if elapsed < window:
        return False
    gained = progress - (current.get("progress") or 0)
    if gained >= min_credit:
        state[campaign_id] = {"url": url, "progress": progress, "since": now}
        return False
    return True


def reward_image_url(value):
    """Resolve Kick's reward-image path to a safe HTTPS Kick CDN URL."""
    url = str(value or "").strip()
    if not url:
        return ""
    if url.startswith("//"):
        url = "https:" + url
    elif url.startswith("/"):
        url = "https://ext.cdn.kick.com" + url
    elif not url.lower().startswith(("http://", "https://")):
        url = "https://ext.cdn.kick.com/" + url.lstrip("/")
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (host == "kick.com" or host.endswith(".kick.com")):
        return ""
    return url


def fetch_account():
    """Current Kick account id/username (never the email or cookies)."""
    status, payload = kick_json("https://kick.com/api/v1/user", timeout=15)
    if status != 200 or not isinstance(payload, dict):
        return {}
    username = payload.get("username") or payload.get("slug") or ""
    user_id = payload.get("id")
    if not username and user_id is None:
        return {}
    return {"id": user_id, "username": username}


def fetch_linked_accounts():
    """Kick account links (Discord, etc.) from Settings > Connections."""
    status, payload = kick_json("https://kick.com/api/v2/linked-accounts")
    if status != 200 or not isinstance(payload, dict):
        return []
    data = payload.get("data") or {}
    accounts = data.get("linked_accounts") if isinstance(data, dict) else []
    out = []
    for account in accounts or []:
        if isinstance(account, dict) and account.get("provider"):
            out.append(
                {
                    "provider": account.get("provider"),
                    "username": account.get("provider_username") or "",
                }
            )
    return out


def _org_accounts_from_payload(payload):
    """Normalize drops linked-account payload shapes into a small list."""
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    accounts = data if isinstance(data, list) else []
    if isinstance(data, dict):
        for key in ("accounts", "linked_accounts", "organizations", "items", "results"):
            if isinstance(data.get(key), list):
                accounts = data[key]
                break
    out = []
    for account in accounts or []:
        if not isinstance(account, dict):
            continue
        org = account.get("organization")
        if not isinstance(org, dict):
            org = {}
        org_id = (
            account.get("organization_id")
            or account.get("org_id")
            or org.get("id")
        )
        org_name = (
            account.get("organization_name")
            or org.get("name")
            or org.get("slug")
            or (account.get("organization") if isinstance(account.get("organization"), str) else "")
        )
        provider = account.get("provider")
        username = account.get("provider_username") or account.get("username")
        entry = {}
        if org_id is not None:
            entry["organization_id"] = str(org_id)
        if org_name:
            entry["organization_name"] = str(org_name)
        if provider:
            entry["provider"] = str(provider)
        if username:
            entry["provider_username"] = str(username)
        for key in ("name",):
            if account.get(key) is not None:
                entry[key] = account.get(key)
        if entry.get("organization_id") or entry.get("organization_name") or entry.get("provider"):
            out.append(entry)
    return out


def fetch_org_accounts():
    """Drops organization connections linked to this Kick account."""
    status, payload = kick_json("https://web.kick.com/api/v1/drops/linked-accounts")
    if status != 200:
        return []
    return _org_accounts_from_payload(payload)


REWARD_CATALOG_TTL = 3600
REWARD_CATALOG = {}
REWARD_HISTORY_TTL = 3600
REWARD_HISTORY_CACHE = {"time": 0.0, "entries": []}
REWARD_TYPE_LABELS = {
    "emote": "Emote",
    "badge": "Badge",
    "skin": "Skin",
    "card": "Card",
    "collectible": "Collectible",
    "redeemable_code": "Redeemable Code",
    "kicks": "Kick Gift",
    "streak_recharge": "Streak Recharge",
    "watch_time": "Watch Time",
}
COLLECTIBLE_REWARD_TYPES = {"emote", "badge", "skin", "card", "collectible"}


def _safe_kick_image_url(url):
    """Only return HTTPS URLs hosted on a Kick domain."""
    url = str(url or "").strip()
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not (host == "kick.com" or host.endswith(".kick.com")):
        return ""
    return url


def _is_placeholder_image(url):
    try:
        path = urllib.parse.urlparse(str(url or "")).path.lower()
    except ValueError:
        return False
    return "placeholder" in path


def fetch_reward_catalog(challenge_id):
    """Possible rewards for one reward case, keyed by reward id."""
    if not challenge_id:
        return {}
    key = str(challenge_id)
    cached = REWARD_CATALOG.get(key)
    now = time.time()
    if cached and now - cached[0] < REWARD_CATALOG_TTL:
        return cached[1]
    status, payload = kick_json(
        f"https://web.kick.com/api/v1/gamification/challenges/{urllib.parse.quote(key, safe='')}/rewards"
    )
    if status != 200 or not isinstance(payload, dict):
        return {}
    items = {}
    data = payload.get("data")
    if isinstance(data, list):
        for item in data:
            if not isinstance(item, dict):
                continue
            reward_id = str(item.get("id") or "").strip()
            reward_type = str(item.get("type") or "").strip().lower()
            name = str(item.get("display_label") or item.get("name") or "").strip()
            if not reward_id or not reward_type or not name:
                continue
            minutes = item.get("watch_time_minutes")
            try:
                minutes = int(minutes) if minutes is not None else None
            except (TypeError, ValueError):
                minutes = None
            items[reward_id] = {
                "id": reward_id,
                "name": name,
                "type": reward_type,
                "rarity": str(item.get("rarity") or "").strip().lower(),
                "thumbnail_url": _safe_kick_image_url(item.get("thumbnail_url")),
                "watch_time_minutes": minutes,
            }
    if items:
        REWARD_CATALOG[key] = (now, items)
    return items


def fetch_reward_history():
    """Collectible rewards Kick recorded for this account, newest data cached hourly."""
    now = time.time()
    cached_at = REWARD_HISTORY_CACHE.get("time") or 0
    if cached_at and now - cached_at < REWARD_HISTORY_TTL:
        return REWARD_HISTORY_CACHE.get("entries") or []
    status, payload = kick_json("https://web.kick.com/api/v2/rewards")
    if status != 200 or not isinstance(payload, dict):
        return []
    data = payload.get("data")
    raw = data.get("rewards") if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return []
    entries = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("display_label") or item.get("name") or "").strip()
        reward_type = str(item.get("type") or "").strip().lower()
        if not name or not reward_type:
            continue
        rarity = str(item.get("rarity") or "").strip().lower()
        icon = _safe_kick_image_url(item.get("thumbnail_url") or item.get("card_url"))
        details = reward_winner_details(
            {"name": name, "rarity": rarity, "type": reward_type, "thumbnail_url": icon}
        )
        entries.append(
            {
                "label": details["label"],
                "name": details["name"] or name,
                "type": details["type"] or reward_type,
                "rarity": rarity,
                "icon": icon,
                "obtained_ts": _reward_claimed_timestamp(item.get("obtained_at")),
                "source": str(item.get("source_label") or "").strip(),
                "reward_id": str(item.get("reward_id") or "").strip(),
            }
        )
    REWARD_HISTORY_CACHE["time"] = now
    REWARD_HISTORY_CACHE["entries"] = entries
    return entries


def fetch_reward_challenges():
    """Daily / weekly / seasonal watch-time reward cases (Rewards Hub)."""
    status, payload = kick_json("https://web.kick.com/api/v1/gamification/challenges")
    if status != 200 or not isinstance(payload, dict):
        return []
    items = payload.get("data")
    if not isinstance(items, list):
        return []
    rewards = []
    for item in items:
        if not isinstance(item, dict):
            continue
        condition = item.get("condition") or {}
        period = item.get("active_period") or item.get("window") or {}
        if not isinstance(condition, dict):
            condition = {}
        if not isinstance(period, dict):
            period = {}
        item_id = item.get("id")
        catalog = fetch_reward_catalog(item_id) if item_id else {}
        details = reward_winner_details(item.get("winner"), catalog)
        rewards.append(
            {
                "id": item_id,
                "name": item.get("name") or "Reward",
                "recurrence": item.get("recurrence") or "",
                "status": item.get("status") or "in_progress",
                "progress": condition.get("progress", 0) or 0,
                "threshold": condition.get("threshold", 0) or 0,
                "type": condition.get("type") or "",
                "contributes_to_streak": bool(item.get("contributes_to_streak")),
                "starts_at": period.get("starts_at"),
                "ends_at": period.get("ends_at"),
                "description": item.get("description") or "",
                "claimed_at": item.get("claimed_at"),
                "winner": details["label"],
                "icon": details["icon"],
                "winner_type": details["type"],
                "winner_name": details["name"],
                "winner_rarity": details["rarity"],
            }
        )
    return rewards


def fetch_streak():
    status, payload = kick_json("https://web.kick.com/api/v1/gamification/streak")
    if status != 200 or not isinstance(payload, dict):
        return {}
    data = payload.get("data")
    if not isinstance(data, dict):
        return {}
    window = data.get("window") if isinstance(data.get("window"), dict) else {}
    return {
        "current_streak": data.get("current_streak", 0) or 0,
        "cells": window.get("cells") or [],
    }


def claim_reward_challenge(challenge_id):
    status, body = kick_json(
        f"https://web.kick.com/api/v1/gamification/challenges/{challenge_id}/claim",
        method="POST",
    )
    return status is not None and 200 <= status < 300, body


def _reward_card_info(card_url):
    """Return (card name, rarity) parsed from a Kick collectible card URL."""
    if not card_url:
        return "", ""
    try:
        path = urllib.parse.urlparse(str(card_url)).path
    except ValueError:
        return "", ""
    filename = urllib.parse.unquote(os.path.basename(path))
    stem = re.sub(r"\.[A-Za-z0-9]+$", "", filename)
    match = re.match(
        r"^(?P<card>.+?)_(?P<rarity>common|uncommon|rare|epic|legendary|mythic)_card_[0-9a-fA-F]+$",
        stem,
        re.IGNORECASE,
    )
    if not match:
        return "", ""
    return match.group("card").strip(), match.group("rarity")


def _winner_watch_minutes(value, entry=None):
    minutes = None
    if isinstance(value, dict):
        watch_time = value.get("watch_time")
        if isinstance(watch_time, dict):
            minutes = watch_time.get("watch_time_minutes")
        if minutes is None:
            minutes = value.get("watch_time_minutes")
    if minutes is None and isinstance(entry, dict) and entry.get("type") == "watch_time":
        minutes = entry.get("watch_time_minutes")
    if minutes is None:
        return None
    try:
        return int(minutes)
    except (TypeError, ValueError):
        return None


def reward_winner_details(value, catalog=None):
    """Resolve a Kick reward winner into label, icon, type and display name."""
    info = {"label": "", "icon": "", "type": "", "name": "", "rarity": ""}
    if isinstance(value, str):
        info["label"] = value.strip()
        return info
    if not isinstance(value, dict):
        return info
    catalog = catalog if isinstance(catalog, dict) else {}
    reward_id = str(value.get("id") or "").strip()
    entry = catalog.get(reward_id) if reward_id else None
    if not isinstance(entry, dict):
        entry = {}
    card_url = value.get("card_url") or value.get("cardUrl") or ""
    thumbnail_url = value.get("thumbnail_url") or value.get("thumbnailUrl") or ""
    card, card_rarity = _reward_card_info(card_url)
    reward_type = str(entry.get("type") or value.get("type") or "").strip().lower()
    rarity = str(value.get("rarity") or entry.get("rarity") or card_rarity or "").strip().lower()
    name = str(entry.get("name") or "").strip()
    if not name:
        for field in ("name", "title", "display_name"):
            if value.get(field):
                name = str(value[field]).strip()
                break
    if not name:
        name = card
    icon = ""
    for candidate in (card_url, thumbnail_url, entry.get("thumbnail_url") or ""):
        safe = _safe_kick_image_url(candidate)
        if safe and not _is_placeholder_image(safe):
            icon = safe
            break
    if not icon:
        icon = _safe_kick_image_url(card_url)
    info["icon"] = icon
    info["rarity"] = rarity
    minutes = _winner_watch_minutes(value, entry)
    if minutes is not None or _is_placeholder_image(card_url):
        info["type"] = "watch_time"
        info["name"] = "XP"
        info["label"] = f"+{minutes} min watch time" if minutes else "Watch time"
        return info
    if not reward_type and card:
        reward_type = "card"
    info["type"] = reward_type
    info["name"] = name
    type_label = REWARD_TYPE_LABELS.get(reward_type, "")
    if not name:
        info["label"] = type_label
        return info
    if type_label:
        kind = f"{rarity.title()} {type_label}" if rarity else type_label
        if reward_type in COLLECTIBLE_REWARD_TYPES:
            info["label"] = f"Collectible: {kind} - {name}"
        else:
            info["label"] = f"{kind} - {name}"
    else:
        info["label"] = name
    return info


def reward_winner_label(value, catalog=None):
    """Human label for a winner object, e.g. Collectible: Rare Emote - Slide Thru."""
    return reward_winner_details(value, catalog)["label"]


def reward_winner_icon(value, catalog=None):
    """Return a safe HTTPS Kick-hosted image URL for a winner object."""
    return reward_winner_details(value, catalog)["icon"]


def _winner_values(body):
    if not isinstance(body, dict):
        return []
    values = []
    data = body.get("data")
    if isinstance(data, dict):
        for key in ("winner", "consolation", "reward"):
            if isinstance(data.get(key), (dict, str)):
                values.append(data[key])
        challenge = data.get("challenge")
        if isinstance(challenge, dict) and isinstance(challenge.get("winner"), (dict, str)):
            values.append(challenge["winner"])
    if isinstance(body.get("winner"), (dict, str)):
        values.append(body["winner"])
    return values


def reward_winner_details_from_body(body, catalog=None):
    """Resolve the first known winner in a claim response or challenge payload."""
    for value in _winner_values(body):
        details = reward_winner_details(value, catalog)
        if details["label"] or details["icon"]:
            return details
    return {"label": "", "icon": "", "type": "", "name": "", "rarity": ""}


def reward_winner_name(body, catalog=None):
    """Extract the claimed reward label from a claim response or challenge payload."""
    for value in _winner_values(body):
        label = reward_winner_details(value, catalog)["label"]
        if label:
            return label
    return ""


def reward_winner_icon_from_body(body, catalog=None):
    for value in _winner_values(body):
        icon = reward_winner_details(value, catalog)["icon"]
        if icon:
            return icon
    return ""


def _reward_claimed_timestamp(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _claim_matches_history(claim, entry):
    obtained = entry.get("obtained_ts")
    if obtained is None or claim.get("time") is None:
        return False
    try:
        if abs(float(claim["time"]) - float(obtained)) > 600:
            return False
    except (TypeError, ValueError):
        return False
    source = str(entry.get("source") or "")
    campaign = str(claim.get("campaign") or "")
    if source and campaign and source.casefold() != campaign.casefold():
        return False
    return True


def backfill_reward_claims(reward_cases, claims=None, history=None):
    """Fill missing reward item names on past claim records from claimed challenges."""
    claims = RUNTIME.get("claims", []) if claims is None else claims
    updated = 0
    for reward in reward_cases or []:
        if not isinstance(reward, dict):
            continue
        winner = reward.get("winner") or ""
        if not winner or reward.get("status") != "claimed":
            continue
        claimed_ts = _reward_claimed_timestamp(reward.get("claimed_at"))
        for claim in claims:
            if not isinstance(claim, dict):
                continue
            if claim.get("kind") != "reward" or claim.get("status") != "claimed":
                continue
            old_reward = str(claim.get("reward") or "").strip()
            generic = old_reward in ("", "Reward case", "Reward Case")
            card_label = old_reward.startswith("Collectible:") and " Card - " in old_reward
            if not generic and not card_label:
                continue
            if claim.get("challenge_id"):
                if str(claim.get("challenge_id")) != str(reward.get("id")):
                    continue
            else:
                if str(claim.get("campaign") or "") != str(reward.get("name") or ""):
                    continue
                if (
                    claim.get("recurrence")
                    and reward.get("recurrence")
                    and claim.get("recurrence") != reward.get("recurrence")
                ):
                    continue
            if claimed_ts is not None and claim.get("time") is not None:
                try:
                    if abs(float(claim["time"]) - claimed_ts) > 3600:
                        continue
                except (TypeError, ValueError):
                    pass
            changed = False
            if claim.get("reward") != winner:
                claim["reward"] = winner
                changed = True
            if reward.get("icon") and claim.get("icon") != reward["icon"]:
                claim["icon"] = reward["icon"]
                changed = True
            for src_key, dst_key in (("winner_type", "reward_type"), ("winner_name", "reward_name")):
                value = reward.get(src_key)
                if value and claim.get(dst_key) != value:
                    claim[dst_key] = value
                    changed = True
            if reward.get("id") and claim.get("challenge_id") != reward.get("id"):
                claim["challenge_id"] = reward.get("id")
                changed = True
            if changed:
                updated += 1
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        if claim.get("kind") != "reward" or claim.get("status") != "claimed":
            continue
        matches = [entry for entry in (history or []) if _claim_matches_history(claim, entry)]
        if not matches:
            reward = str(claim.get("reward") or "").strip()
            icon = _safe_kick_image_url(claim.get("icon") or "")
            if reward in ("", "Reward case", "Reward Case") and _is_placeholder_image(icon):
                claim["reward"] = "Watch time"
                claim["reward_type"] = "watch_time"
                claim["reward_name"] = "XP"
                updated += 1
            continue
        entry = min(
            matches,
            key=lambda item: abs(float(claim.get("time") or 0) - float(item.get("obtained_ts") or 0)),
        )
        changed = False
        for key, value in (
            ("reward", entry.get("label")),
            ("reward_type", entry.get("type")),
            ("reward_name", entry.get("name")),
        ):
            if value and claim.get(key) != value:
                claim[key] = value
                changed = True
        if entry.get("icon") and claim.get("icon") != entry["icon"]:
            claim["icon"] = entry["icon"]
            changed = True
        if changed:
            updated += 1
    return updated


def is_discord_webhook(url):
    """Only accept Discord webhook URLs; keep the token out of logs."""
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    allowed = host == "discord.com" or host.endswith(".discord.com")
    allowed = allowed or host == "discordapp.com" or host.endswith(".discordapp.com")
    return parsed.scheme == "https" and allowed and parsed.path.startswith("/api/webhooks/")


def maybe_notify(settings, flag, title, description, color=0x10B981):
    """Send a webhook notification only when the matching trigger is enabled."""
    default = flag != "notify_on_new_campaign"
    if not settings.get(flag, default):
        return
    notify_discord(settings.get("discord_webhook") or "", title, description, color)


def notify_discord(webhook_url, title, description, color=0x10B981):
    """Post a small embed to a user-supplied Discord webhook. Never raises."""
    url = (webhook_url or "").strip()
    if not url:
        return
    if not is_discord_webhook(url):
        log("discord webhook ignored: not a Discord webhook URL")
        return
    payload = {
        "username": "Kick Drops Miner",
        "embeds": [
            {
                "title": title[:256],
                "description": str(description)[:4000],
                "color": color,
            }
        ],
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": UA},
        method="POST",
    )
    for attempt in range(2):
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                response.read()
            return
        except urllib.error.HTTPError as exc:
            log("discord webhook failed: HTTP", exc.code)
            return
        except Exception as exc:  # noqa: BLE001
            if attempt == 0:
                time.sleep(2)
                continue
            log("discord webhook failed:", type(exc).__name__)


def claim_reward(campaign_id, reward_id):
    status, body = kick_json(
        "https://web.kick.com/api/v1/drops/claim",
        method="POST",
        payload={"reward_id": reward_id, "campaign_id": campaign_id},
    )
    return status is not None and 200 <= status < 300, body


def claim_error_info(body):
    detail = ""
    connect_url = ""
    if isinstance(body, dict):
        data = body.get("data")
        if isinstance(data, dict):
            detail = data.get("details") or data.get("detail") or data.get("type") or ""
            connect_url = data.get("connect_url") or ""
        detail = detail or body.get("message") or body.get("error") or ""
        if isinstance(detail, dict):
            detail = json.dumps(detail)
    elif body:
        detail = str(body)
    return str(detail)[:300], str(connect_url or "")


def attach_campaign_metadata(campaigns):
    """Add connect_url/organization fields stripped by core.api's campaign mapper."""
    status, payload = kick_json("https://web.kick.com/api/v1/drops/campaigns", timeout=30)
    if status != 200 or not isinstance(payload, dict):
        return
    raw = payload.get("data")
    if not isinstance(raw, list):
        return
    by_id = {item.get("id"): item for item in raw if isinstance(item, dict)}
    for campaign in campaigns:
        source = by_id.get(campaign.get("id"))
        if not source:
            continue
        org = source.get("organization") or {}
        if isinstance(org, dict):
            campaign["organization_id"] = org.get("id") or source.get("organization_id") or ""
            campaign["organization"] = org.get("name") or org.get("slug") or ""
        else:
            campaign["organization_id"] = source.get("organization_id") or ""
            campaign["organization"] = str(org or "")
        campaign["connect_url"] = source.get("connect_url") or ""
        campaign["url"] = source.get("url") or ""


def compute_connections(campaigns, entries, linked_accounts, org_accounts, failed_claims=None):
    """Group active campaigns by the external service they may need connected.

    Kick only reports a link state for some campaigns. Missing progress data is
    not proof that a service is unlinked, so unknown stays unverified until Kick
    reports it or a claim failure returns a connect_url.
    """
    progress_by_id = {entry.get("id"): entry for entry in entries if isinstance(entry, dict)}
    linked_orgs = {str(item.get("organization_id")) for item in org_accounts if item.get("organization_id")}
    linked_names = {
        normalize(str(item.get(key) or ""))
        for item in (org_accounts or [])
        for key in ("organization_name", "provider", "provider_username")
        if item.get(key)
    }
    linked_names.discard("")
    campaigns_by_id = {str(campaign.get("id")): campaign for campaign in campaigns}
    campaigns_by_name = {str(campaign.get("name") or ""): campaign for campaign in campaigns}
    groups = {}
    for campaign in campaigns:
        if campaign.get("status") != "active" or is_campaign_expired(campaign):
            continue
        connect_url = (campaign.get("connect_url") or "").strip()
        if not connect_url:
            continue
        org_id = str(campaign.get("organization_id") or "").strip()
        org_name = str(campaign.get("organization") or "").strip()
        entry = progress_by_id.get(campaign.get("id")) or {}
        connected = None
        if isinstance(entry, dict) and entry.get("user_app_connected") is not None:
            connected = bool(entry.get("user_app_connected"))
        elif org_id and org_id in linked_orgs:
            connected = True
        elif org_name and normalize(org_name) in linked_names:
            connected = True
        key = org_id or connect_url
        group = groups.get(key)
        if not group:
            group = {
                "organization_id": org_id,
                "organization": org_name,
                "connect_url": connect_url,
                "connected": False,
                "known": connected is not None,
                "required": connected is False,
                "detail": "",
                "campaigns": [],
            }
            groups[key] = group
        if connected is True:
            group["connected"] = True
            group["known"] = True
            group["required"] = False
        elif connected is False:
            group["connected"] = False
            group["known"] = True
            group["required"] = True
        if org_name and not group.get("organization"):
            group["organization"] = org_name
        if connect_url and not group.get("connect_url"):
            group["connect_url"] = connect_url
        entry_ref = {
            "id": campaign.get("id"),
            "name": campaign.get("name"),
            "game": campaign.get("game") or "",
        }
        if entry_ref not in group["campaigns"]:
            group["campaigns"].append(entry_ref)

    # A failed claim is definitive: Kick returned a connect_url for this drop.
    for claim in failed_claims or []:
        if not isinstance(claim, dict) or claim.get("status") != "failed":
            continue
        detail = str(claim.get("detail") or "")
        connect_url = str(claim.get("connect_url") or "").strip()
        if not connect_url and "NOT_CONNECTED" not in detail.upper():
            continue
        source = None
        if claim.get("campaign_id") is not None:
            source = campaigns_by_id.get(str(claim.get("campaign_id")))
        if not source and claim.get("campaign"):
            source = campaigns_by_name.get(str(claim.get("campaign")))
        source = source or {}
        org_id = str(claim.get("organization_id") or source.get("organization_id") or "").strip()
        org_name = str(
            claim.get("organization") or source.get("organization") or claim.get("campaign") or ""
        ).strip()
        connect_url = connect_url or str(source.get("connect_url") or "").strip()
        key = org_id or connect_url or org_name or str(claim.get("campaign") or "")
        if not key:
            continue
        group = groups.get(key)
        if not group:
            group = {
                "organization_id": org_id,
                "organization": org_name,
                "connect_url": connect_url,
                "connected": False,
                "known": True,
                "required": True,
                "detail": detail or "Connection required",
                "campaigns": [],
            }
            groups[key] = group
        group["connected"] = False
        group["known"] = True
        group["required"] = True
        if detail:
            group["detail"] = detail
        if connect_url and not group.get("connect_url"):
            group["connect_url"] = connect_url
        if org_name and not group.get("organization"):
            group["organization"] = org_name
        if source.get("id") is not None or claim.get("campaign"):
            entry_ref = {
                "id": source.get("id"),
                "name": source.get("name") or claim.get("campaign") or "",
                "game": source.get("game") or claim.get("game") or "",
            }
            if entry_ref not in group["campaigns"]:
                group["campaigns"].append(entry_ref)

    return {
        "linked_accounts": linked_accounts,
        "org_accounts": org_accounts,
        "campaigns": sorted(
            groups.values(),
            key=lambda g: (
                0 if g.get("required") else 2 if g.get("connected") else 1,
                (g.get("organization") or "").lower(),
            ),
        ),
    }


def notify_connection_changes(settings, connections):
    """Alert once when a game account connection is required or restored."""
    alerts = RUNTIME.setdefault("connection_alerts", {})
    groups = (connections or {}).get("campaigns") or []
    current = {}
    for group in groups:
        if not isinstance(group, dict) or not group.get("required"):
            continue
        key = str(group.get("organization_id") or group.get("connect_url") or group.get("organization") or "")
        if key:
            current[key] = group
    for key, group in current.items():
        if key in alerts:
            continue
        name = group.get("organization") or "Game account"
        connect_url = group.get("connect_url") or ""
        detail = group.get("detail") or ""
        alerts[key] = {"organization": name, "connect_url": connect_url}
        log("connection required:", name, "|", connect_url or "(no link)")
        maybe_notify(
            settings,
            "notify_on_disconnect",
            "Kick connection required",
            f"**{name}** is not connected. Drops cannot be claimed until it is connected."
            + (f"\nConnect: {connect_url}" if connect_url else "")
            + (f"\n{detail}" if detail else ""),
            0xEF4444,
        )
    for key in list(alerts):
        if key in current:
            continue
        info = alerts.pop(key)
        name = info.get("organization") if isinstance(info, dict) else ""
        if not name:
            continue
        log("connection restored:", name)
        maybe_notify(
            settings,
            "notify_on_disconnect",
            "Kick connection restored",
            f"**{name}** is connected again. Drop tracking and auto-claim can continue.",
            0x10B981,
        )


def note_drop_claimed(reward, now):
    """Record when a drop reward was first seen as claimed."""
    if not isinstance(reward, dict) or not reward.get("claimed"):
        return
    reward_id = reward.get("id")
    if not reward_id:
        return
    claimed_at = RUNTIME.setdefault("drop_claimed_at", {})
    key = str(reward_id)
    if key in claimed_at:
        return
    parsed = _reward_claimed_timestamp(reward.get("claimed_at"))
    claimed_at[key] = int(parsed if parsed else now)


DROP_INVENTORY_LIMIT = 300
DROP_STALE_SECONDS = max(3600, int(os.environ.get("DROP_STALE_SECONDS", "86400")))
REWARD_FALLBACK_ID = "__reward_case_watch__"
FAILED_CHANNEL_SECONDS = 600


def record_drop_inventory(entries, now, ignored_campaigns=None):
    """Keep a durable drop list so claimed items survive campaign changes."""
    inventory = RUNTIME.setdefault("drop_inventory", {})
    ignored = {str(cid) for cid in (ignored_campaigns or [])}
    seen = set()
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        if str(entry.get("status") or "").lower() == "expired":
            continue
        campaign_ignored = str(entry.get("id") or "") in ignored
        category = entry.get("category") if isinstance(entry.get("category"), dict) else {}
        organization = entry.get("organization") if isinstance(entry.get("organization"), dict) else {}
        for reward in entry.get("rewards") or []:
            if not isinstance(reward, dict) or not reward.get("id"):
                continue
            claimed = bool(reward.get("claimed"))
            if campaign_ignored and not claimed:
                continue
            note_drop_claimed(reward, now)
            reward_id = str(reward.get("id"))
            seen.add(reward_id)
            required = int(reward.get("required_units") or 0)
            progress = reward_progress_units(entry, reward)
            if claimed:
                status = "claimed"
            elif required > 0 and progress >= required:
                status = "ready"
            else:
                status = "watching"
            inventory[reward_id] = {
                "id": reward_id,
                "name": reward.get("name") or "Drop",
                "campaign_id": entry.get("id") or "",
                "campaign": entry.get("name") or "",
                "game": category.get("name") or "",
                "organization": organization.get("name") or "",
                "connect_url": entry.get("connect_url") or "",
                "icon": reward_image_url(reward.get("image_url")),
                "progress": progress,
                "required_units": required,
                "claimed": claimed,
                "claimed_at": (RUNTIME.get("drop_claimed_at") or {}).get(reward_id),
                "status": status,
                "updated": int(now),
            }
    # Remove unclaimed drops from campaigns Kick no longer reports; keep
    # claimed history and recently seen entries.
    for reward_id, item in list(inventory.items()):
        if str(item.get("campaign_id") or "") in ignored and not item.get("claimed"):
            inventory.pop(reward_id, None)
            continue
        if reward_id in seen or item.get("claimed"):
            continue
        if now - int(item.get("updated") or 0) > DROP_STALE_SECONDS:
            inventory.pop(reward_id, None)
    if len(inventory) > DROP_INVENTORY_LIMIT:
        keep = sorted(
            inventory.items(),
            key=lambda item: item[1].get("updated") or 0,
        )[-DROP_INVENTORY_LIMIT:]
        RUNTIME["drop_inventory"] = dict(keep)


def load_runtime():
    try:
        with open(STATUS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        claims = data.get("claims")
        if isinstance(claims, list):
            RUNTIME["claims"] = claims[-CLAIMS_LIMIT:]
        claimed_at = data.get("drop_claimed_at")
        if isinstance(claimed_at, dict):
            RUNTIME["drop_claimed_at"] = {
                str(key): int(value)
                for key, value in claimed_at.items()
                if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0
            }
        inventory = data.get("drop_inventory")
        if isinstance(inventory, dict):
            RUNTIME["drop_inventory"] = {
                str(key): value for key, value in inventory.items() if isinstance(value, dict)
            }
        elif isinstance(inventory, list):
            RUNTIME["drop_inventory"] = {
                str(value.get("id")): value
                for value in inventory
                if isinstance(value, dict) and value.get("id")
            }
    except (OSError, ValueError):
        pass


def write_status(records, entries, connections, settings, error=None):
    progress_by_id = {entry.get("id"): entry for entry in entries if isinstance(entry, dict)}
    watching = []
    for campaign_id, watcher in records.items():
        campaign = watcher.campaign
        entry = progress_by_id.get(campaign_id) or {}
        rewards = []
        claimed_times = RUNTIME.get("drop_claimed_at") or {}
        for reward in entry.get("rewards", []) if isinstance(entry, dict) else []:
            claimed_at = claimed_times.get(str(reward.get("id")) or "")
            rewards.append(
                {
                    "id": reward.get("id"),
                    "name": reward.get("name"),
                    "progress": reward_progress_units(entry, reward),
                    "required_units": reward.get("required_units", 0),
                    "claimed": bool(reward.get("claimed")),
                    "claimed_at": int(claimed_at) if claimed_at else None,
                    "icon": reward_image_url(reward.get("image_url")),
                }
            )
        elapsed = getattr(watcher.worker, "elapsed_seconds", 0) or 0
        watching.append(
            {
                "id": campaign_id,
                "name": campaign.get("name"),
                "game": campaign.get("game") or "",
                "url": watcher.url,
                "alive": watcher.alive(),
                "elapsed": int(elapsed),
                "rewards": rewards,
                "connect_url": campaign.get("connect_url") or "",
                "organization": campaign.get("organization") or "",
                "fallback": bool(campaign.get("_fallback")),
            }
        )
    payload = {
        "updated": int(time.time()),
        "session_ok": RUNTIME.get("session_ok"),
        "error": error,
        "auto_claim": bool(settings.get("auto_claim", True)),
        "auto_claim_rewards": bool(settings.get("auto_claim_rewards", True)),
        "fallback_games": bool(settings.get("fallback_games", True)),
        "heartbeat_seconds": int(settings.get("heartbeat_seconds", 60)),
        "paused": bool(RUNTIME.get("paused")),
        "pause_until": settings.get("paused_until") or 0,
        "account": RUNTIME.get("account") or {},
        "games": settings.get("games") or [],
        "disabled_games": settings.get("disabled_games") or [],
        "watching": watching,
        "idle_reason": RUNTIME.get("idle_reason") or "",
        "queue": RUNTIME.get("queue") or [],
        "rewards": RUNTIME.get("rewards", []),
        "streak": RUNTIME.get("streak", {}),
        "claims": RUNTIME["claims"][-CLAIMS_LIMIT:],
        "drop_claimed_at": dict(RUNTIME.get("drop_claimed_at") or {}),
        "drop_inventory": sorted(
            (RUNTIME.get("drop_inventory") or {}).values(),
            key=lambda item: (item.get("claimed_at") or 0, item.get("updated") or 0),
            reverse=True,
        )[:DROP_INVENTORY_LIMIT],
        "connections": connections,
    }
    tmp = STATUS_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
        os.replace(tmp, STATUS_FILE)
    except OSError as exc:  # noqa: BLE001
        log("status.json write failed:", exc)


def check_progress(records, campaigns, settings):
    """Log progress, auto-claim finished rewards, and snapshot connections."""
    status, entries = fetch_progress()
    if status is not True:
        message = "no session" if status is None else "session rejected"
        log("progress check:", message)
        if RUNTIME.get("last_error") != message:
            maybe_notify(
                settings,
                "notify_on_disconnect",
                "Kick progress problem",
                f"Progress check failed: **{message}**\nAuto-claim and drop tracking are paused until the session works again.",
                0xEF4444,
            )
        RUNTIME["last_error"] = message
        RUNTIME["session_ok"] = False
        RUNTIME["account"] = {}
        RUNTIME["entries"] = []
        connections = compute_connections(campaigns, [], [], fetch_org_accounts(), RUNTIME.get("claims"))
        RUNTIME["connections"] = connections
        notify_connection_changes(settings, connections)
        write_status(records, [], connections, settings, error=message)
        return
    if RUNTIME.get("last_error"):
        maybe_notify(
            settings,
            "notify_on_disconnect",
            "Kick progress recovered",
            "Progress checks are working again.",
            0x10B981,
        )
    RUNTIME["session_ok"] = True
    RUNTIME["last_error"] = None
    if not RUNTIME.get("account"):
        RUNTIME["account"] = fetch_account()
    by_id = {entry.get("id"): entry for entry in entries if isinstance(entry, dict)}
    RUNTIME["progress_by_id"] = by_id
    RUNTIME["entries"] = entries
    auto_claim = bool(settings.get("auto_claim", True))
    auto_claim_rewards = bool(settings.get("auto_claim_rewards", True))
    now = time.time()
    attempts = RUNTIME.setdefault("claim_attempts", {})
    for campaign_id, watcher in records.items():
        entry = by_id.get(campaign_id)
        name = watcher.campaign.get("name")
        if not entry:
            log("progress:", name, "| no progress entry yet")
            continue
        parts = []
        for reward in entry.get("rewards", []):
            reward_name = reward.get("name")
            progress = reward_progress_units(entry, reward)
            required = reward.get("required_units", 0) or 0
            if auto_claim and not reward.get("claimed") and required > 0 and progress >= required:
                reward_id = reward.get("id")
                if reward_id and now - attempts.get(reward_id, 0) >= 600:
                    attempts[reward_id] = now
                    ok, body = claim_reward(campaign_id, reward_id)
                    if ok:
                        reward["claimed"] = True
                        log("claimed:", name, "|", reward_name)
                        RUNTIME["claims"].append(
                            {
                                "time": int(now),
                                "kind": "drop",
                                "game": watcher.campaign.get("game") or "",
                                "campaign": name,
                                "reward": reward_name,
                                "status": "claimed",
                            }
                        )
                        maybe_notify(
                            settings,
                            "notify_on_drop_claim",
                            "Kick drop claimed",
                            f"**{reward_name}** from **{name}**"
                            + (f" ({watcher.campaign.get('game')})" if watcher.campaign.get("game") else ""),
                            0x10B981,
                        )
                    else:
                        detail, connect_url = claim_error_info(body)
                        log("claim failed:", name, "|", reward_name, "|", detail or "unknown error")
                        RUNTIME["claims"].append(
                            {
                                "time": int(now),
                                "kind": "drop",
                                "campaign_id": campaign_id,
                                "organization_id": watcher.campaign.get("organization_id") or "",
                                "organization": watcher.campaign.get("organization") or "",
                                "game": watcher.campaign.get("game") or "",
                                "campaign": name,
                                "reward": reward_name,
                                "status": "failed",
                                "detail": detail or "unknown error",
                                "connect_url": connect_url,
                            }
                        )
                        if connect_url:
                            log("connect required:", connect_url)
                        if connect_url or "NOT_CONNECTED" in (detail or "").upper():
                            alert_key = str(watcher.campaign.get("organization_id") or "") or connect_url
                            if alert_key:
                                RUNTIME.setdefault("connection_alerts", {}).setdefault(
                                    alert_key,
                                    {
                                        "organization": watcher.campaign.get("organization") or name or "Game account",
                                        "connect_url": connect_url,
                                    },
                                )
                        maybe_notify(
                            settings,
                            "notify_on_drop_claim",
                            "Kick drop claim failed",
                            f"**{reward_name}** from **{name}**\n"
                            + (detail or "unknown error")
                            + (f"\nConnect required: {connect_url}" if connect_url else ""),
                            0xEF4444,
                        )
            note_drop_claimed(reward, now)
            parts.append(
                f"{reward_name} {format_progress_units(progress)}/{reward.get('required_units', '?')}"
                + (" (claimed)" if reward.get("claimed") else "")
            )
        log("progress:", name, "|", "; ".join(parts) or "(no rewards)")
    ignored = {str(cid) for cid in (settings.get("ignored_campaigns") or [])}
    RUNTIME["claims"] = [
        claim
        for claim in RUNTIME["claims"]
        if str(claim.get("campaign_id") or "") not in ignored
        or claim.get("status") == "claimed"
    ]
    record_drop_inventory(entries, now, ignored)
    linked = fetch_linked_accounts()
    orgs = fetch_org_accounts()
    connections = compute_connections(campaigns, entries, linked, orgs, RUNTIME.get("claims"))
    RUNTIME["connections"] = connections
    notify_connection_changes(settings, connections)

    reward_cases = fetch_reward_challenges()
    backfill_reward_claims(reward_cases, history=fetch_reward_history())
    if auto_claim_rewards:
        for reward in reward_cases:
            threshold = reward.get("threshold") or 0
            progress = reward.get("progress") or 0
            ready = reward.get("status") == "claimable" or (
                reward.get("status") == "in_progress" and threshold > 0 and progress >= threshold
            )
            if not ready or not reward.get("id"):
                continue
            key = "reward:" + str(reward.get("id"))
            if now - attempts.get(key, 0) < 600:
                continue
            attempts[key] = now
            ok, body = claim_reward_challenge(reward["id"])
            if ok:
                catalog = fetch_reward_catalog(reward.get("id"))
                details = reward_winner_details_from_body(body, catalog)
                winner = details["label"]
                winner_icon = details["icon"]
                if not winner or not winner_icon or not details.get("type"):
                    # Kick may return only a success flag on claim; the challenge
                    # list includes the revealed card and its image after claiming.
                    for fresh in fetch_reward_challenges() or []:
                        if str(fresh.get("id")) == str(reward.get("id")):
                            winner = winner or fresh.get("winner") or ""
                            winner_icon = winner_icon or fresh.get("icon") or ""
                            if not details.get("type"):
                                details["type"] = fresh.get("winner_type") or ""
                            if not details.get("name"):
                                details["name"] = fresh.get("winner_name") or ""
                            if not details.get("rarity"):
                                details["rarity"] = fresh.get("winner_rarity") or ""
                            if fresh.get("claimed_at"):
                                reward["claimed_at"] = fresh.get("claimed_at")
                            break
                reward["status"] = "claimed"
                if winner:
                    reward["winner"] = winner
                if winner_icon:
                    reward["icon"] = winner_icon
                reward_type = details.get("type") or reward.get("winner_type") or ""
                reward_name = details.get("name") or reward.get("winner_name") or ""
                reward_rarity = details.get("rarity") or reward.get("winner_rarity") or ""
                if reward_type:
                    reward["winner_type"] = reward_type
                if reward_name:
                    reward["winner_name"] = reward_name
                if reward_rarity:
                    reward["winner_rarity"] = reward_rarity
                log("claimed reward:", reward.get("name"), "|", winner or "reward case")
                RUNTIME["claims"].append(
                    {
                        "time": int(now),
                        "kind": "reward",
                        "recurrence": reward.get("recurrence") or "",
                        "challenge_id": reward.get("id") or "",
                        "game": "Kick Platform",
                        "campaign": reward.get("name"),
                        "reward": winner or "Reward case",
                        "reward_type": reward_type,
                        "reward_name": reward_name,
                        "icon": winner_icon or "",
                        "status": "claimed",
                    }
                )
                maybe_notify(
                    settings,
                    "notify_on_reward_claim",
                    "Kick reward case claimed",
                    f"**{reward.get('name')}**: {winner or 'reward case'}",
                    0x10B981,
                )
            else:
                detail, _ = claim_error_info(body)
                log("reward claim failed:", reward.get("name"), "|", detail or "unknown error")
                RUNTIME["claims"].append(
                    {
                        "time": int(now),
                        "kind": "reward",
                        "recurrence": reward.get("recurrence") or "",
                        "game": "Kick Platform",
                        "campaign": reward.get("name"),
                        "reward": "Reward case",
                        "status": "failed",
                        "detail": detail or "unknown error",
                    }
                )
                maybe_notify(
                    settings,
                    "notify_on_reward_claim",
                    "Kick reward case claim failed",
                    f"**{reward.get('name')}**\n{detail or 'unknown error'}",
                    0xEF4444,
                )
    RUNTIME["rewards"] = reward_cases
    RUNTIME["streak"] = fetch_streak()
    RUNTIME["claims"] = RUNTIME["claims"][-CLAIMS_LIMIT:]
    write_campaigns(campaigns, by_id)
    write_status(records, entries, connections, settings)


def cleanup_chrome_profiles():
    """Remove leftover per-worker Chrome profiles from previous runs."""
    import shutil

    try:
        for name in os.listdir(CHROME_DATA_DIR):
            if name.startswith("chrome_"):
                shutil.rmtree(os.path.join(CHROME_DATA_DIR, name), ignore_errors=True)
    except Exception:  # noqa: BLE001
        pass


def live_channels_in_category(category_id=None, limit=20):
    """Top live channels in a Kick category, or globally when no category is set."""
    url = (
        "https://web.kick.com/api/v1/livestreams"
        f"?limit={limit}&sort=viewer_count_desc"
    )
    if category_id:
        url += f"&category_id={category_id}"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=20) as response:
            payload = json.load(response)
    except Exception as exc:  # noqa: BLE001
        log("category lookup failed for", category_id, ":", exc)
        return []

    data = payload.get("data")
    streams = data.get("livestreams") if isinstance(data, dict) else data
    channels = []
    for stream in streams or []:
        channel = stream.get("channel") or {}
        user = channel.get("user") or {}
        slug = channel.get("slug") or user.get("username")
        if slug:
            channels.append("https://kick.com/" + slug)
    return channels


def pick_candidate(campaign, already_watching, skip_url=None):
    """Pick a live channel for a campaign, preferring its official channels."""
    if isinstance(skip_url, str):
        skip_urls = {skip_url}
    else:
        skip_urls = set(skip_url or [])
    official = [channel["url"] for channel in campaign.get("channels", []) if channel.get("url")]
    official_keys = {normalize(url.rsplit("/", 1)[-1]) for url in official}

    live = live_channels_in_category(campaign.get("category_id"), limit=20)
    if live and official_keys:
        preferred = [url for url in live if normalize(url.rsplit("/", 1)[-1]) in official_keys]
        ordered = preferred + [url for url in live if url not in preferred]
    elif live:
        ordered = live
    else:
        ordered = official

    for url in ordered:
        if url not in already_watching and url not in skip_urls:
            return url

    # Last resort: check the official list directly for liveness.
    for url in official:
        if url in already_watching or url in skip_urls:
            continue
        status = kick_live_status_by_api(url)
        if status is not False:
            return url
    return None


def build_queue_item(campaign, entry, fallback=False):
    """One ordered watch target for the Progress drops queue."""
    rewards = entry.get("rewards", []) if isinstance(entry, dict) else []
    drops = []
    chosen = None
    for reward in rewards:
        if not isinstance(reward, dict):
            continue
        claimed = bool(reward.get("claimed"))
        drops.append({"name": reward.get("name") or "Drop", "claimed": claimed})
        if not claimed and chosen is None:
            chosen = reward
    if chosen is None and rewards:
        chosen = rewards[0]
    return {
        "id": campaign.get("id"),
        "name": campaign.get("name") or "",
        "game": campaign.get("game") or "",
        "reward": (chosen or {}).get("name") or "",
        "drops": drops,
        "progress": reward_progress_units(entry, chosen or {}),
        "required": (chosen or {}).get("required_units", 0) or 0,
        "claimed": bool((chosen or {}).get("claimed")),
        "tag": "Fallback" if fallback else "Priority",
    }


def read_command():
    try:
        with open(COMMAND_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class CampaignWatcher:
    def __init__(self, campaign, url, settings):
        self.campaign = campaign
        self.url = url
        self.worker = StreamWorker(
            url=url,
            minutes_target=0,  # 0 = watch indefinitely
            driver_path=os.environ.get("CHROMEDRIVER_PATH"),
            hide_player=bool(settings.get("hide_player", True)),
            mute=bool(settings.get("mute", True)),
            mini_player=False,
            force_160p=bool(settings.get("force_160p", True)),
            offline_fresh_checks_to_switch=2,
            required_category_id=campaign.get("category_id"),
        )
        self.worker.start()

    def alive(self):
        return self.worker.is_alive()

    def stop(self):
        try:
            self.worker.stop()
        except Exception:  # noqa: BLE001
            pass


def shutdown(_signum, _frame):
    global _running
    _running = False


def main():
    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    settings = load_settings()
    load_runtime()
    log("games:", ", ".join(settings.get("games") or []) or "(none)")
    cleanup_chrome_profiles()
    ensure_cookies()
    last_clearance = 0.0
    last_clearance_attempt = time.time()
    if refresh_clearance("https://kick.com", settings):
        last_clearance = time.time()
        last_clearance_attempt = last_clearance
    auth = auth_check()
    RUNTIME["session_ok"] = auth
    if auth is True:
        log("Kick session_token: OK")
        RUNTIME["account"] = fetch_account()
        if RUNTIME["account"].get("username"):
            log("Kick account:", RUNTIME["account"]["username"])
    elif auth is False:
        log("Kick session_token: REJECTED - import fresh cookies from the dashboard Settings tab")
    else:
        log("Kick session_token: not checked (missing or network error)")

    campaigns = []
    last_refresh = 0.0
    records = {}      # campaign id -> CampaignWatcher
    cooldowns = {}    # campaign id -> next retry timestamp
    skipped = {}      # campaign id -> channel url skipped on manual switch
    failed_channels = {}  # campaign id -> {channel url: retry timestamp}
    stall_state = {}  # campaign id -> recent watch-progress baseline
    last_status = 0.0
    last_progress = 0.0
    refresh_seconds = max(5, int(settings.get("refresh_minutes", 30))) * 60
    max_campaigns = max(1, int(settings.get("max_campaigns", 3)))
    progress_interval = max(30, min(180, int(settings.get("heartbeat_seconds", 60))))
    try:
        settings_mtime = os.path.getmtime(SETTINGS_FILE)
    except OSError:
        settings_mtime = 0
    auth_signature = auth_cookie_signature()

    while _running:
        now = time.time()

        # Login cookie jar changed (dashboard import or logout): restart
        # watchers so they load the new cookies, then refresh the session.
        current_auth = auth_cookie_signature()
        if current_auth != auth_signature:
            previous_auth = auth_signature
            auth_signature = current_auth
            if previous_auth or current_auth:
                if current_auth:
                    log("login cookies changed; reloading session")
                else:
                    log("login cookies cleared; stopping watchers")
                for watcher in records.values():
                    watcher.stop()
                records.clear()
                skipped.clear()
                failed_channels.clear()
                RUNTIME["account"] = {}
                RUNTIME["session_ok"] = None
                RUNTIME["last_error"] = None
                last_refresh = 0.0
                last_progress = 0.0

        if clearance_refresh_due(now, last_clearance, last_clearance_attempt):
            last_clearance_attempt = now
            if refresh_clearance("https://kick.com", settings):
                last_clearance = time.time()

        # Settings are hot-reloaded: the web UI writes settings.json and the
        # running miner picks up new games / limits within one loop tick.
        try:
            current_mtime = os.path.getmtime(SETTINGS_FILE)
        except OSError:
            current_mtime = 0
        if current_mtime != settings_mtime:
            settings_mtime = current_mtime
            settings = load_settings()
            refresh_seconds = max(5, int(settings.get("refresh_minutes", 30))) * 60
            max_campaigns = max(1, int(settings.get("max_campaigns", 3)))
            progress_interval = max(30, min(180, int(settings.get("heartbeat_seconds", 60))))
            log(
                "settings reloaded; games:",
                ", ".join(settings.get("games") or []) or "(none)",
                "| max campaigns:",
                max_campaigns,
            )

        # UI action queue (force refresh / manual channel switch).
        command = read_command()
        if command and command.get("id"):
            try:
                os.remove(COMMAND_FILE)
            except OSError:
                pass
            action = command.get("action")
            if action == "refresh":
                last_refresh = 0.0
                last_progress = 0.0
                log("manual refresh requested")
            elif action == "switch_channel":
                for cid, watcher in list(records.items()):
                    skipped[cid] = watcher.url
                    failed_channels.setdefault(cid, {})[watcher.url] = now + FAILED_CHANNEL_SECONDS
                    records.pop(cid, None)
                    cooldowns[cid] = 0
                    log("manual channel switch:", watcher.campaign.get("name"))
                    watcher.stop()
                    break

        if now - last_refresh >= refresh_seconds or not campaigns:
            log("refreshing drop campaigns...")
            try:
                result = fetch_drop_campaigns()
                campaigns = result.get("campaigns", [])
                attach_campaign_metadata(campaigns)
                if result.get("driver"):
                    try:
                        result["driver"].quit()
                    except Exception:  # noqa: BLE001
                        pass
                log("active campaigns seen:", len(campaigns))
                write_campaigns(campaigns, RUNTIME.get("progress_by_id") or {})
                active_ids = {
                    campaign.get("id")
                    for campaign in campaigns
                    if campaign.get("status") == "active" and not is_campaign_expired(campaign)
                }
                known_ids = RUNTIME.get("known_campaign_ids")
                if known_ids is None:
                    RUNTIME["known_campaign_ids"] = active_ids
                else:
                    new_campaigns = [
                        campaign
                        for campaign in campaigns
                        if campaign.get("id") in active_ids - known_ids
                    ]
                    if new_campaigns:
                        names = [c.get("name") or "campaign" for c in new_campaigns[:8]]
                        maybe_notify(
                            settings,
                            "notify_on_new_campaign",
                            "New Kick drop campaign discovered",
                            "\n".join(f"- {name}" for name in names),
                            0x38BDF8,
                        )
                    RUNTIME["known_campaign_ids"] = known_ids | active_ids
            except Exception as exc:  # noqa: BLE001
                log("campaign refresh failed:", exc)
            last_refresh = now

        paused_until = settings.get("paused_until") or 0
        try:
            paused_until = float(paused_until)
        except (TypeError, ValueError):
            paused_until = 0
        paused = paused_until == -1 or paused_until > now
        RUNTIME["paused"] = paused

        games = settings.get("games") or []
        disabled = {normalize(name) for name in (settings.get("disabled_games") or [])}
        ignored = {str(cid) for cid in (settings.get("ignored_campaigns") or [])}
        priority = [str(cid) for cid in (settings.get("campaign_priority") or [])]
        priority_index = {cid: idx for idx, cid in enumerate(priority)}
        progress_by_id = RUNTIME.get("progress_by_id") or {}
        active_campaigns = [
            campaign
            for campaign in campaigns
            if campaign.get("status") == "active"
            and not is_campaign_expired(campaign)
            and str(campaign.get("id")) not in ignored
            and not campaign_completed(campaign, progress_by_id.get(campaign.get("id")) or {})
        ]
        selected = []
        if not paused:
            for game in games:
                if normalize(game) in disabled:
                    continue
                for campaign in active_campaigns:
                    if campaign not in selected and game_matches(campaign, [game]):
                        selected.append(campaign)
            selected.sort(key=lambda campaign: priority_index.get(str(campaign.get("id")), len(priority_index)))
            selected = selected[:max_campaigns]

        # No campaign matches the selected games: watch any active campaign to
        # earn daily/weekly/reward-case watch time. Idle once those cases are done.
        wanted = selected
        RUNTIME["idle_reason"] = ""
        if paused:
            RUNTIME["idle_reason"] = "Miner paused."
        elif not wanted:
            fallback_enabled = bool(settings.get("fallback_games", True))
            if fallback_enabled and any_reward_needs_watch(RUNTIME.get("rewards") or []):
                fallback = pick_fallback_campaign(active_campaigns, cooldowns, now, progress_by_id)
                if not fallback and cooldowns.get(REWARD_FALLBACK_ID, 0) <= now:
                    fallback = reward_fallback_campaign(campaigns, settings.get("games") or [])
                if fallback:
                    wanted = [dict(fallback, _fallback=True)]
                    RUNTIME["idle_reason"] = ""
                else:
                    RUNTIME["idle_reason"] = "Waiting for a live campaign or reward case."
            elif RUNTIME.get("rewards"):
                RUNTIME["idle_reason"] = "Reward cases complete - idling until next campaign or reward resets."
            else:
                RUNTIME["idle_reason"] = "No active campaign matches selected games - waiting for next campaign or reward."
        wanted_ids = {campaign.get("id") for campaign in wanted}

        RUNTIME["queue"] = [
            build_queue_item(campaign, progress_by_id.get(campaign.get("id")) or {}, bool(campaign.get("_fallback")))
            for campaign in wanted
        ]

        # Rotate away from live channels that stop earning watch progress.
        for campaign_id, watcher in list(records.items()):
            if campaign_id not in wanted_ids or not watcher.alive():
                stall_state.pop(campaign_id, None)
                continue
            progress = campaign_watch_progress(progress_by_id.get(campaign_id))
            if not watch_progress_slow(
                stall_state,
                campaign_id,
                watcher.url,
                progress,
                now,
                WATCH_STALL_SECONDS,
                WATCH_MIN_CREDIT,
            ):
                continue
            log(
                "watch progress stalled on",
                watcher.url,
                "- rotating:",
                watcher.campaign.get("name"),
            )
            skipped[campaign_id] = watcher.url
            failed_channels.setdefault(campaign_id, {})[watcher.url] = now + FAILED_CHANNEL_SECONDS
            stall_state.pop(campaign_id, None)
            records.pop(campaign_id, None)
            cooldowns[campaign_id] = 0
            watcher.stop()

        # Stop watchers whose campaign ended or is no longer needed.
        for campaign_id in list(records):
            if campaign_id not in wanted_ids:
                watcher = records.pop(campaign_id)
                skipped.pop(campaign_id, None)
                failed_channels.pop(campaign_id, None)
                log("no longer needed, stopping:", watcher.campaign.get("name"), watcher.url)
                watcher.stop()

        # (Re)start watchers.
        for campaign in wanted:
            campaign_id = campaign.get("id")
            watcher = records.get(campaign_id)
            if watcher and watcher.alive():
                continue
            if watcher:
                challenged = getattr(watcher.worker, "ended_because_challenge", False)
                wrong_category = getattr(watcher.worker, "ended_because_wrong_category", False)
                if challenged:
                    reason = "challenge detected"
                elif wrong_category:
                    reason = "changed category"
                else:
                    reason = "went offline"
                log(f"channel {reason}, rotating:", campaign.get("name"))
                skipped[campaign_id] = watcher.url
                failed_channels.setdefault(campaign_id, {})[watcher.url] = now + FAILED_CHANNEL_SECONDS
                records.pop(campaign_id, None)
                if challenged and now - last_clearance > 60 and now - last_clearance_attempt >= 60:
                    last_clearance_attempt = now
                    if refresh_clearance(first_channel_url(campaign), settings):
                        last_clearance = time.time()
            elif clearance_refresh_due(now, last_clearance, last_clearance_attempt):
                last_clearance_attempt = now
                if refresh_clearance(first_channel_url(campaign), settings):
                    last_clearance = time.time()

            if cooldowns.get(campaign_id, 0) > now:
                continue

            already_watching = {record.url for record in records.values()}
            failed = failed_channels.setdefault(campaign_id, {})
            for failed_url, retry_at in list(failed.items()):
                if retry_at <= now:
                    failed.pop(failed_url, None)
            blocked = set(failed)
            if skipped.get(campaign_id):
                blocked.add(skipped[campaign_id])
            url = pick_candidate(campaign, already_watching, blocked)
            if not url and blocked:
                failed.clear()
                skipped.pop(campaign_id, None)
                url = pick_candidate(campaign, already_watching)
            if not url:
                log("no live channel right now:", campaign.get("name"))
                cooldowns[campaign_id] = now + 120
                continue
            skipped.pop(campaign_id, None)

            try:
                records[campaign_id] = CampaignWatcher(campaign, url, settings)
                if campaign.get("_fallback"):
                    log("watching (fallback for rewards):", campaign.get("name"), "->", url)
                else:
                    log("watching:", campaign.get("name"), "->", url)
            except Exception as exc:  # noqa: BLE001
                log("failed to start", url, ":", exc)
                cooldowns[campaign_id] = now + 120

        # Keep the dashboard snapshot fresh even between progress checks, so
        # pause/resume, queue changes and watcher rotation show up quickly.
        write_status(
            records,
            RUNTIME.get("entries") or [],
            RUNTIME.get("connections") or {"linked_accounts": [], "org_accounts": [], "campaigns": []},
            settings,
            error=RUNTIME.get("last_error"),
        )

        if now - last_status >= 60:
            last_status = now
            if records:
                for watcher in records.values():
                    log(
                        "status:",
                        watcher.campaign.get("name"),
                        "|",
                        watcher.url,
                        "|",
                        f"watched {watcher.worker.elapsed_seconds // 60}m{watcher.worker.elapsed_seconds % 60:02d}s",
                        "|",
                        "alive" if watcher.alive() else "stopped",
                    )
            else:
                log("status: no workers running")

        if now - last_progress >= progress_interval:
            last_progress = now
            check_progress(records, campaigns, settings)

        time.sleep(15)

    log("shutting down...")
    for watcher in records.values():
        watcher.stop()
    time.sleep(2)
    log("bye")


if __name__ == "__main__":
    main()
