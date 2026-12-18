"""Kick Drops Miner - web dashboard and settings API.

Serves the dashboard on :8899, reads/writes /config/settings.json, and exposes
the live snapshot the runner writes to /config/status.json. The miner
hot-reloads settings.json within one loop tick (15s), so most changes apply
without a restart.

Endpoints:
  GET  /                  dashboard (ui/dashboard.html)
  GET  /app.js            dashboard client logic
  GET  /api/state         {settings, active, updated, status}
  GET  /api/version       {version, latest, update_available, release_url, github_url}
  GET  /api/logs?lines=N  recent runner log lines for the console
  POST /api/settings      settings fields (games, limits, toggles, webhook, alerts)
  POST /api/pause         {until: unix_ts | -1}
  POST /api/resume        clear pause
  POST /api/action        {action: "refresh" | "switch_channel"}
  POST /api/queue         {action: "reorder", ids: [...]} | {action: "remove", id}
  POST /api/test-webhook  {url} -> test Discord embed
  POST /api/connect       {provider: "discord"} or {organization_id} -> {url}
  POST /api/import-cookies {text} or {cookies} -> merge Cookie-Editor export
  POST /api/logout        clear Kick login cookies (backs up the jar first)
"""

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VERSION_FILE = os.path.join(os.path.dirname(BASE_DIR), "VERSION")
GITHUB_REPO = "tazmoffatt/KickDropsMiner"
GITHUB_URL = f"https://github.com/{GITHUB_REPO}"
RELEASES_URL = f"{GITHUB_URL}/releases"
RELEASE_CACHE = {"at": 0.0, "data": None}
DATA_DIR = os.environ.get("KICK_DATA_DIR", "/config")
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
CAMPAIGNS_FILE = os.path.join(DATA_DIR, "campaigns.json")
STATUS_FILE = os.path.join(DATA_DIR, "status.json")
LOG_FILE = os.path.join(DATA_DIR, "runner.log")
COMMAND_FILE = os.path.join(DATA_DIR, "command.json")
COOKIE_FILE = os.path.join(DATA_DIR, "cookies", "kick.com.json")
DASHBOARD_FILE = os.path.join(BASE_DIR, "dashboard.html")
APP_JS_FILE = os.path.join(BASE_DIR, "app.js")
PORT = int(os.environ.get("UI_PORT", "8899"))
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
AUTH_COOKIE_NAMES = {"session_token", "kick_session", "KP_UIDz", "KP_UIDz-ssn", "_iidt"}
LOGIN_COOKIE_NAMES = AUTH_COOKIE_NAMES
_SAMESITE = {
    "no_restriction": "None",
    "none": "None",
    "unspecified": "None",
    "lax": "Lax",
    "strict": "Strict",
}

DEFAULTS = {
    "games": ["Fortnite", "Counter-Strike 2"],
    "disabled_games": [],
    "ignored_campaigns": [],
    "campaign_priority": [],
    "max_campaigns": 3,
    "refresh_minutes": 30,
    "heartbeat_seconds": 60,
    "auto_claim": True,
    "auto_claim_rewards": True,
    "fallback_games": True,
    "paused_until": 0,
    "discord_webhook": "",
    "notify_on_drop_claim": True,
    "notify_on_disconnect": True,
    "notify_on_reward_claim": True,
    "notify_on_new_campaign": False,
}


def read_settings():
    settings = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as fh:
            settings.update(json.load(fh))
    except (OSError, ValueError):
        pass
    for key, value in DEFAULTS.items():
        settings.setdefault(key, value)
    return settings


def write_settings(settings):
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(settings, fh, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, SETTINGS_FILE)
    return settings


def read_campaigns():
    try:
        with open(CAMPAIGNS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data.get("games", []), int(data.get("updated", 0))
    except (OSError, ValueError, AttributeError):
        return [], 0


def read_status():
    try:
        with open(STATUS_FILE, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def read_logs(limit=200):
    """Tail of the runner log for the dashboard console."""
    try:
        limit = max(10, min(int(limit), 500))
    except (TypeError, ValueError):
        limit = 200
    try:
        with open(LOG_FILE, "r", encoding="utf-8", errors="replace") as fh:
            return [line.rstrip("\r\n") for line in fh.readlines()[-limit:]]
    except OSError:
        return []


def clean_games(raw):
    if not isinstance(raw, list):
        raise ValueError("games must be a list")
    seen = set()
    out = []
    for item in raw:
        name = str(item).strip()[:48]
        if not name or name.lower() in seen:
            continue
        seen.add(name.lower())
        out.append(name)
    if len(out) > 100:
        raise ValueError("too many games (max 100)")
    return out


def clean_str_list(raw, field, limit=500):
    if not isinstance(raw, list):
        raise ValueError(f"{field} must be a list")
    seen = set()
    out = []
    for item in raw:
        value = str(item).strip()[:120]
        if not value or value in seen:
            continue
        seen.add(value)
        out.append(value)
    if len(out) > limit:
        raise ValueError(f"too many entries in {field}")
    return out


def clamp_int(value, low, high, field):
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} must be a number")
    return max(low, min(high, number))


def clean_webhook(raw):
    url = str(raw or "").strip()
    if not url:
        return ""
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    allowed = host == "discord.com" or host.endswith(".discord.com")
    allowed = allowed or host == "discordapp.com" or host.endswith(".discordapp.com")
    if parsed.scheme != "https" or not allowed or not parsed.path.startswith("/api/webhooks/"):
        raise ValueError("webhook must be a Discord webhook URL (https://discord.com/api/webhooks/...)")
    return url


def apply_settings_payload(payload):
    settings = read_settings()
    if "games" in payload:
        settings["games"] = clean_games(payload["games"])
    if "disabled_games" in payload:
        settings["disabled_games"] = clean_str_list(payload["disabled_games"], "disabled_games")
    if "ignored_campaigns" in payload:
        settings["ignored_campaigns"] = clean_str_list(payload["ignored_campaigns"], "ignored_campaigns")
    if "campaign_priority" in payload:
        settings["campaign_priority"] = clean_str_list(payload["campaign_priority"], "campaign_priority")
    if "max_campaigns" in payload:
        settings["max_campaigns"] = clamp_int(payload["max_campaigns"], 1, 8, "max_campaigns")
    if "refresh_minutes" in payload:
        settings["refresh_minutes"] = clamp_int(payload["refresh_minutes"], 5, 240, "refresh_minutes")
    if "heartbeat_seconds" in payload:
        settings["heartbeat_seconds"] = clamp_int(payload["heartbeat_seconds"], 30, 180, "heartbeat_seconds")
    for field in (
        "auto_claim",
        "auto_claim_rewards",
        "fallback_games",
        "notify_on_drop_claim",
        "notify_on_disconnect",
        "notify_on_reward_claim",
        "notify_on_new_campaign",
    ):
        if field in payload:
            settings[field] = bool(payload[field])
    if "discord_webhook" in payload:
        settings["discord_webhook"] = clean_webhook(payload["discord_webhook"])
    return write_settings(settings)


def kick_api(url, method="GET", payload=None):
    """Call Kick with the stored cookies to start an account link flow."""
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as fh:
            cookies = json.load(fh)
    except (OSError, ValueError):
        cookies = []
    cookie_header = "; ".join(
        f"{c['name']}={c['value']}"
        for c in cookies
        if isinstance(c, dict) and c.get("name") and c.get("value") is not None
    )
    token = next(
        (c.get("value") for c in cookies if isinstance(c, dict) and c.get("name") == "session_token"),
        "",
    )
    headers = {
        "User-Agent": UA,
        "Accept": "application/json",
        "Origin": "https://kick.com",
        "Referer": "https://kick.com/settings/connections",
        "Cache-Control": "no-cache",
    }
    if cookie_header:
        headers["Cookie"] = cookie_header
    if token:
        headers["Authorization"] = "Bearer " + token
    data = json.dumps(payload).encode() if payload is not None else None
    if data:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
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


def create_connect_url(payload):
    if not isinstance(payload, dict):
        raise ValueError("invalid body")
    if payload.get("provider"):
        provider = str(payload["provider"]).strip().lower()
        if provider not in ("discord",):
            raise ValueError("unsupported provider: " + provider)
        status, body = kick_api(
            "https://kick.com/api/v2/linked-accounts/authorize",
            method="POST",
            payload={"provider": provider},
        )
        url = ((body.get("data") or {}).get("url") if isinstance(body, dict) else None) or ""
    elif payload.get("organization_id"):
        org_id = urllib.parse.quote(str(payload["organization_id"]).strip(), safe="")
        status, body = kick_api(
            f"https://web.kick.com/api/v1/drops/linked-accounts/{org_id}/authorization-url"
        )
        data = body.get("data") if isinstance(body, dict) else None
        url = (data.get("authorization_url") if isinstance(data, dict) else "") or ""
    else:
        raise ValueError("provider or organization_id required")
    if not (status and 200 <= status < 300 and url):
        message = ""
        if isinstance(body, dict):
            data = body.get("data")
            if isinstance(data, dict):
                message = data.get("type") or data.get("detail") or data.get("details") or ""
            message = message or body.get("message") or body.get("error") or ""
        raise RuntimeError(str(message or f"Kick returned HTTP {status}"))
    return url


def send_test_webhook(url):
    url = clean_webhook(url)
    if not url:
        raise ValueError("enter a Discord webhook URL first")
    payload = {
        "username": "Kick Drops Miner",
        "embeds": [
            {
                "title": "Kick Drops Miner test",
                "description": "Webhook notifications are configured correctly.",
                "color": 0x53FC18,
            }
        ],
    }
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": UA},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            response.read()
        return True
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"Discord returned HTTP {exc.code}")
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"webhook failed: {type(exc).__name__}")


def current_version():
    """Version baked into the repo's VERSION file."""
    try:
        with open(VERSION_FILE, "r", encoding="utf-8") as fh:
            value = fh.read().strip()
    except OSError:
        return "0.0.0"
    return value.lstrip("vV") or "0.0.0"


def parse_version(value):
    match = re.match(r"^[vV]?(\d+)\.(\d+)\.(\d+)", str(value or "").strip())
    if not match:
        return (0, 0, 0)
    return tuple(int(part) for part in match.groups())


def fetch_latest_release(max_age=1800):
    """Latest published fork release from GitHub, cached to avoid rate limits."""
    if os.environ.get("KDM_DISABLE_UPDATE_CHECK"):
        return None
    now = time.time()
    cached = RELEASE_CACHE.get("data")
    if cached and now - float(RELEASE_CACHE.get("at") or 0) < max_age:
        return cached
    request = urllib.request.Request(
        f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest",
        headers={
            "User-Agent": UA,
            "Accept": "application/vnd.github+json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.loads(response.read() or b"{}")
    except Exception:  # noqa: BLE001
        return cached
    if not isinstance(payload, dict):
        return cached
    tag = str(payload.get("tag_name") or "").strip()
    if not tag:
        return cached
    data = {
        "tag": tag,
        "version": tag.lstrip("vV"),
        "name": str(payload.get("name") or tag),
        "url": str(payload.get("html_url") or f"{RELEASES_URL}/tag/{tag}"),
        "published_at": str(payload.get("published_at") or ""),
    }
    RELEASE_CACHE["at"] = now
    RELEASE_CACHE["data"] = data
    return data


def version_info():
    current = current_version()
    latest = fetch_latest_release()
    latest_version = latest["version"] if latest else ""
    update_available = bool(
        latest and parse_version(latest_version) > parse_version(current)
    )
    return {
        "version": current,
        "current": current,
        "latest": latest_version,
        "latest_tag": latest["tag"] if latest else "",
        "latest_name": latest["name"] if latest else "",
        "update_available": update_available,
        "release_url": latest["url"] if latest else RELEASES_URL,
        "github_url": GITHUB_URL,
    }


def write_command(action):
    if action not in ("refresh", "switch_channel"):
        raise ValueError("unsupported action")
    payload = {"id": str(time.time_ns()), "action": action, "time": time.time()}
    tmp = COMMAND_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    os.replace(tmp, COMMAND_FILE)
    return payload


def normalize_imported_cookie(cookie):
    """Convert a Cookie-Editor export entry to our Selenium cookie format."""
    if not isinstance(cookie, dict):
        return None
    name = str(cookie.get("name") or "").strip()
    value = cookie.get("value")
    if not name or len(name) > 128 or value is None:
        return None
    value = str(value)
    if len(value) > 16384:
        return None
    domain = str(cookie.get("domain") or ".kick.com").strip().lower()
    host = domain.lstrip(".")
    if host != "kick.com" and not host.endswith(".kick.com"):
        return None
    entry = {
        "name": name,
        "value": value,
        "domain": domain,
        "path": str(cookie.get("path") or "/"),
        "secure": bool(cookie.get("secure", True)),
    }
    if cookie.get("httpOnly"):
        entry["httpOnly"] = True
    same_site = _SAMESITE.get(str(cookie.get("sameSite") or "lax").lower())
    if same_site:
        entry["sameSite"] = same_site
    expiry = cookie.get("expirationDate", cookie.get("expiry"))
    if expiry and not cookie.get("session"):
        try:
            entry["expiry"] = int(float(expiry))
        except (TypeError, ValueError):
            pass
    return entry


def parse_cookie_export(source):
    """Parse a Cookie-Editor JSON array (or {cookies:[...]}) and keep kick.com."""
    if isinstance(source, str):
        text = source.lstrip("\ufeff").strip()
        if not text:
            raise ValueError("paste a Cookie-Editor JSON export or choose a .json file")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise ValueError("invalid JSON - use Cookie-Editor -> Export -> JSON")
    else:
        data = source
    if isinstance(data, dict) and isinstance(data.get("cookies"), list):
        data = data["cookies"]
    if not isinstance(data, list):
        raise ValueError("expected a JSON array of cookies")
    if len(data) > 500:
        raise ValueError("too many cookies (max 500)")
    normalized = []
    positions = {}
    for item in data:
        entry = normalize_imported_cookie(item)
        if not entry:
            continue
        key = (entry["name"], entry["domain"])
        if key in positions:
            normalized[positions[key]] = entry
        else:
            positions[key] = len(normalized)
            normalized.append(entry)
    if not normalized:
        raise ValueError("no kick.com cookies found in the export")
    if not any(entry["name"] == "session_token" for entry in normalized):
        raise ValueError("no session_token cookie found - sign in at kick.com, then export cookies again")
    return normalized


def backup_cookie_jar():
    """Copy the current cookie jar to a unique 0600 backup path."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = f"{COOKIE_FILE}.bak.{stamp}"
    suffix = 1
    while os.path.exists(backup):
        backup = f"{COOKIE_FILE}.bak.{stamp}.{suffix}"
        suffix += 1
    try:
        with open(COOKIE_FILE, "rb") as src, open(backup, "wb") as dst:
            dst.write(src.read())
        os.chmod(backup, 0o600)
    except OSError as exc:
        raise RuntimeError(f"backup failed: {exc}")
    return backup


def import_login_cookies(payload):
    """Overlay imported Kick login cookies on top of the existing clearance jar."""
    source = None
    if isinstance(payload, dict):
        source = payload.get("cookies")
        if source is None:
            source = payload.get("text")
    if source is None:
        raise ValueError("paste a Cookie-Editor JSON export or choose a .json file")
    imported = parse_cookie_export(source)

    existing = []
    if os.path.exists(COOKIE_FILE):
        try:
            with open(COOKIE_FILE, "r", encoding="utf-8") as fh:
                existing = json.load(fh)
        except (OSError, ValueError):
            raise ValueError("existing cookie jar is invalid; back it up and remove it")
        if not isinstance(existing, list):
            raise ValueError("existing cookie jar is invalid; back it up and remove it")

    os.makedirs(os.path.dirname(COOKIE_FILE), exist_ok=True)
    if existing:
        backup_cookie_jar()

    imported_login = [c for c in imported if c["name"] in LOGIN_COOKIE_NAMES]
    if existing:
        merged = [
            c for c in existing
            if isinstance(c, dict) and c.get("name") not in LOGIN_COOKIE_NAMES
        ]
        merged.extend(imported_login)
    else:
        merged = imported

    tmp = COOKIE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(merged, fh, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, COOKIE_FILE)
    return {
        "ok": True,
        "imported": len(imported_login),
        "login_cookies": sorted({c["name"] for c in imported_login}),
        "cookie_count": len(merged),
        "has_session_token": any(c["name"] == "session_token" for c in merged),
    }


def clear_login_cookies():
    try:
        with open(COOKIE_FILE, "r", encoding="utf-8") as fh:
            cookies = json.load(fh)
    except (OSError, ValueError):
        raise ValueError("no cookie jar found")
    if not isinstance(cookies, list):
        raise ValueError("cookie jar is invalid")
    backup_cookie_jar()
    kept = [
        cookie
        for cookie in cookies
        if not (isinstance(cookie, dict) and cookie.get("name") in LOGIN_COOKIE_NAMES)
    ]
    tmp = COOKIE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(kept, fh, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, COOKIE_FILE)
    return len(cookies) - len(kept)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, status, body, content_type="application/json"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_file(self, path, content_type):
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except OSError:
            self._send(404, json.dumps({"error": "not found"}))
            return
        self._send(200, data, content_type)

    def _read_json(self):
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(length, 131072)) if length else b"{}"
        return json.loads(raw or b"{}")

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._send_file(DASHBOARD_FILE, "text/html; charset=utf-8")
            return
        if path in ("/app.js", "/dashboard.js"):
            self._send_file(APP_JS_FILE, "application/javascript; charset=utf-8")
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        if path.startswith("/api/state"):
            games, updated = read_campaigns()
            self._send(
                200,
                json.dumps(
                    {
                        "settings": read_settings(),
                        "active": games,
                        "updated": updated,
                        "status": read_status(),
                    }
                ),
            )
            return
        if path == "/api/version":
            self._send(200, json.dumps(version_info()))
            return
        if path == "/api/logs":
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            lines = read_logs((query.get("lines") or ["200"])[0])
            self._send(200, json.dumps({"lines": lines}))
            return
        self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        path = self.path.split("?", 1)[0]
        try:
            payload = self._read_json()
        except (json.JSONDecodeError, ValueError):
            self._send(400, json.dumps({"error": "invalid json"}))
            return
        if not isinstance(payload, dict):
            self._send(400, json.dumps({"error": "invalid body"}))
            return

        if path.startswith("/api/settings"):
            try:
                settings = apply_settings_payload(payload)
                self._send(200, json.dumps({"settings": settings}))
            except ValueError as exc:
                self._send(400, json.dumps({"error": str(exc)}))
            except OSError as exc:
                self._send(500, json.dumps({"error": f"write failed: {exc}"}))
            return

        if path.startswith("/api/pause"):
            try:
                until = payload.get("until")
                if until in (-1, "-1", None):
                    value = -1
                else:
                    value = max(0, int(float(until)))
                settings = read_settings()
                settings["paused_until"] = value
                write_settings(settings)
                self._send(200, json.dumps({"settings": settings}))
            except (TypeError, ValueError):
                self._send(400, json.dumps({"error": "until must be a unix timestamp or -1"}))
            except OSError as exc:
                self._send(500, json.dumps({"error": f"write failed: {exc}"}))
            return

        if path.startswith("/api/resume"):
            try:
                settings = read_settings()
                settings["paused_until"] = 0
                write_settings(settings)
                self._send(200, json.dumps({"settings": settings}))
            except OSError as exc:
                self._send(500, json.dumps({"error": f"write failed: {exc}"}))
            return

        if path.startswith("/api/action"):
            try:
                self._send(200, json.dumps({"ok": True, "command": write_command(str(payload.get("action") or ""))}))
            except ValueError as exc:
                self._send(400, json.dumps({"error": str(exc)}))
            except OSError as exc:
                self._send(500, json.dumps({"error": f"write failed: {exc}"}))
            return

        if path.startswith("/api/queue"):
            try:
                settings = read_settings()
                action = str(payload.get("action") or "")
                if action == "reorder":
                    ids = clean_str_list(payload.get("ids") or [], "ids")
                    current = [str(cid) for cid in settings.get("campaign_priority") or []]
                    settings["campaign_priority"] = ids + [cid for cid in current if cid not in ids]
                elif action == "remove":
                    cid = str(payload.get("id") or "").strip()[:120]
                    if not cid:
                        raise ValueError("id required")
                    ignored = [str(x) for x in settings.get("ignored_campaigns") or []]
                    if cid not in ignored:
                        ignored.append(cid)
                    settings["ignored_campaigns"] = ignored
                    settings["campaign_priority"] = [
                        x for x in settings.get("campaign_priority") or [] if str(x) != cid
                    ]
                else:
                    raise ValueError("unsupported queue action")
                write_settings(settings)
                self._send(200, json.dumps({"settings": settings}))
            except ValueError as exc:
                self._send(400, json.dumps({"error": str(exc)}))
            except OSError as exc:
                self._send(500, json.dumps({"error": f"write failed: {exc}"}))
            return

        if path.startswith("/api/test-webhook"):
            try:
                url = payload.get("url") or read_settings().get("discord_webhook") or ""
                send_test_webhook(url)
                self._send(200, json.dumps({"ok": True}))
            except ValueError as exc:
                self._send(400, json.dumps({"error": str(exc)}))
            except RuntimeError as exc:
                self._send(502, json.dumps({"error": str(exc)}))
            return

        if path.startswith("/api/connect"):
            try:
                url = create_connect_url(payload)
                self._send(200, json.dumps({"url": url}))
            except ValueError as exc:
                self._send(400, json.dumps({"error": str(exc)}))
            except Exception as exc:  # noqa: BLE001
                self._send(502, json.dumps({"error": str(exc)}))
            return

        if path.startswith("/api/import-cookies"):
            try:
                result = import_login_cookies(payload)
                self._send(200, json.dumps(result))
            except ValueError as exc:
                self._send(400, json.dumps({"error": str(exc)}))
            except Exception as exc:  # noqa: BLE001
                self._send(500, json.dumps({"error": str(exc)}))
            return

        if path.startswith("/api/logout"):
            try:
                removed = clear_login_cookies()
                self._send(200, json.dumps({"ok": True, "removed": removed}))
            except ValueError as exc:
                self._send(400, json.dumps({"error": str(exc)}))
            except Exception as exc:  # noqa: BLE001
                self._send(500, json.dumps({"error": str(exc)}))
            return

        self._send(404, json.dumps({"error": "not found"}))


if __name__ == "__main__":
    print(f"kick drops ui listening on :{PORT}, config {DATA_DIR}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
