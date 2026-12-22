import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
ui = str(ROOT / "ui" / "ui.py")
tmp = tempfile.mkdtemp(prefix="kdmt_")
cfg = pathlib.Path(tmp) / "config"
(cfg / "cookies").mkdir(parents=True)
settings = {
    "games": ["Fortnite", "Rust", "Counter-Strike 2"],
    "disabled_games": ["Rust"],
    "ignored_campaigns": [],
    "campaign_priority": [],
    "max_campaigns": 1,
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
(cfg / "settings.json").write_text(json.dumps(settings), encoding="utf-8")
(cfg / "campaigns.json").write_text(
    json.dumps(
        {
            "updated": 123,
            "games": [
                {"name": "Fortnite", "campaigns": 2},
                {"name": "Rust", "campaigns": 1},
                {"name": "Apex Legends", "campaigns": 1},
            ],
        }
    ),
    encoding="utf-8",
)
(cfg / "status.json").write_text(
    json.dumps(
        {
            "updated": 100,
            "session_ok": True,
            "watching": [],
            "claims": [],
            "queue": [],
            "rewards": [],
            "connections": {},
        }
    ),
    encoding="utf-8",
)
cookie_file = cfg / "cookies" / "kick.com.json"
cookie_file.write_text(
    json.dumps(
        [
            {"name": "session_token", "value": "old-token"},
            {"name": "cf_clearance", "value": "y"},
        ]
    ),
    encoding="utf-8",
)

env = dict(
    os.environ,
    KICK_DATA_DIR=str(cfg),
    UI_PORT="8898",
    FLARESOLVERR_URL="http://fs.test:8191/v1/",
    KDM_DISABLE_UPDATE_CHECK="1",
)
proc = subprocess.Popen([sys.executable, ui], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
base = "http://127.0.0.1:8898"


def req(path, body=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(
        base + path,
        data=data,
        method=method or ("POST" if data else "GET"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(r, timeout=10) as resp:
            raw = resp.read().decode("utf-8", "replace")
            return resp.status, resp.headers.get("Content-Type"), raw
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read().decode("utf-8", "replace")


try:
    for _ in range(40):
        try:
            urllib.request.urlopen(base + "/favicon.ico", timeout=1)
            break
        except Exception:
            time.sleep(0.15)
    ok = True
    checks = []

    def check(name, cond, extra=""):
        global ok
        checks.append((name, bool(cond), extra))
        if not cond:
            ok = False

    st, ct, raw = req("/")
    check("index html", st == 200 and "text/html" in ct and "tab-progress" in raw and "/app.js" in raw and "cookieImportModal" in raw, f"{st} {ct}")
    st, ct, raw = req("/")
    check("import button in html", "importCookiesBtn" in raw)
    check("version footer in html", "appVersion" in raw and "updateAvailable" in raw and "githubLink" in raw and "tazmoffatt/KickDropsMiner" in raw)
    st, ct, raw = req("/app.js")
    check("app.js", st == 200 and "javascript" in ct and "loadState" in raw and "/api/import-cookies" in raw, f"{st} {ct}")
    check("no misleading Not Linked badge", "Not Linked" not in raw)
    check("connection statuses", "Needs connection" in raw and "Link available" in raw)
    check("reward winner and icon rendering", "item.winner" in raw and "safeIconUrl" in raw and "item.icon" in raw)
    check("reward emote details rendering", "winner_type" in raw and "winner_name" in raw and "winnerKind" in raw and "break-words" in raw)
    check("version footer wiring", "/api/version" in raw and "renderVersion" in raw and "isSafeGithubUrl" in raw)
    check("activity console UI", "consolePanel" in raw and "consoleOutput" in raw and "/api/logs" in raw and "loadConsole" in raw)
    (cfg / "runner.log").write_text("[12:00:00] hello\n[12:00:01] world\n", encoding="utf-8")
    st, ct, raw = req("/api/logs?lines=10")
    logs_data = json.loads(raw)
    check("logs endpoint", st == 200 and logs_data["lines"][-1] == "[12:00:01] world" and len(logs_data["lines"]) >= 2, raw[:160])
    st, ct, raw = req("/api/version")
    version_data = json.loads(raw)
    expected_version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    check(
        "version endpoint",
        st == 200
        and version_data["version"] == expected_version
        and version_data["github_url"] == "https://github.com/tazmoffatt/KickDropsMiner"
        and version_data["update_available"] is False
        and version_data["release_url"].startswith("https://github.com/tazmoffatt/KickDropsMiner/releases"),
        raw[:240],
    )
    st, ct, raw = req("/api/state")
    data = json.loads(raw)
    check("state", st == 200 and data["settings"]["games"] == settings["games"] and len(data["active"]) == 3, f"{st}")
    st, ct, raw = req("/api/settings", {"max_campaigns": 3, "heartbeat_seconds": 45, "auto_claim_rewards": False, "fallback_games": False, "notify_on_new_campaign": True})
    d = json.loads(raw)
    check("settings update", st == 200 and d["settings"]["max_campaigns"] == 3 and d["settings"]["auto_claim_rewards"] is False and d["settings"]["heartbeat_seconds"] == 45, raw[:160])
    st, ct, raw = req("/api/settings", {"discord_webhook": "http://evil.example/api/webhooks/1/x"})
    check("webhook reject", st == 400 and "Discord webhook" in raw, raw[:160])
    st, ct, raw = req("/api/settings", {"games": ["A", "a", "  B  "]})
    check("games clean", st == 200 and json.loads(raw)["settings"]["games"] == ["A", "B"], raw[:160])
    st, ct, raw = req("/api/pause", {"until": -1})
    check("pause", st == 200 and json.loads(raw)["settings"]["paused_until"] == -1, raw[:160])
    st, ct, raw = req("/api/resume", {})
    check("resume", st == 200 and json.loads(raw)["settings"]["paused_until"] == 0, raw[:160])
    st, ct, raw = req("/api/action", {"action": "refresh"})
    check("action refresh", st == 200 and json.loads(raw)["ok"] is True, raw[:160])
    check("command file", (cfg / "command.json").exists())
    st, ct, raw = req("/api/action", {"action": "bogus"})
    check("action reject", st == 400, raw[:160])
    st, ct, raw = req("/api/queue", {"action": "reorder", "ids": ["c2", "c1"]})
    d = json.loads(raw)
    check("queue reorder", st == 200 and d["settings"]["campaign_priority"] == ["c2", "c1"], raw[:160])
    st, ct, raw = req("/api/queue", {"action": "remove", "id": "c2"})
    d = json.loads(raw)
    check("queue remove", st == 200 and "c2" in d["settings"]["ignored_campaigns"] and d["settings"]["campaign_priority"] == ["c1"], raw[:160])
    st, ct, raw = req("/api/test-webhook", {"url": ""})
    check("test webhook validation", st == 400, raw[:160])
    st, ct, raw = req("/api/connect", {"provider": "slack"})
    check("connect reject", st == 400, raw[:160])

    # Cookie import validation and merge.
    st, ct, raw = req("/api/import-cookies", {"text": "not json"})
    check("cookie import invalid json", st == 400 and "invalid JSON" in raw, raw[:160])
    st, ct, raw = req("/api/import-cookies", {"text": json.dumps([{"name": "foo", "value": "bar", "domain": ".kick.com"}])})
    check("cookie import needs session_token", st == 400 and "session_token" in raw, raw[:160])
    export = [
        {"name": "session_token", "value": "new-secret-token", "domain": ".kick.com", "path": "/", "secure": True, "httpOnly": True, "sameSite": "lax", "expirationDate": 1893456000},
        {"name": "kick_session", "value": "new-kick-session", "domain": ".kick.com", "path": "/"},
        {"name": "cf_clearance", "value": "from-export", "domain": ".kick.com"},
        {"name": "other", "value": "x", "domain": ".example.com"},
    ]
    st, ct, raw = req("/api/import-cookies", {"cookies": export})
    d = json.loads(raw)
    jar = json.loads(cookie_file.read_text(encoding="utf-8"))
    by_name = {c["name"]: c["value"] for c in jar}
    backups = sorted((cfg / "cookies").glob("kick.com.json.bak.*"))
    check(
        "cookie import merge",
        st == 200
        and d["imported"] == 2
        and d["has_session_token"] is True
        and by_name == {"cf_clearance": "y", "session_token": "new-secret-token", "kick_session": "new-kick-session"}
        and len(backups) == 1,
        raw[:160],
    )
    check("cookie import no secret in response", "new-secret-token" not in raw and "new-kick-session" not in raw)
    check("cookie import backup keeps old jar", "old-token" in backups[0].read_text(encoding="utf-8"))
    st, ct, raw = req("/api/logout", {})
    d = json.loads(raw)
    left = json.loads(cookie_file.read_text(encoding="utf-8"))
    backups = list((cfg / "cookies").glob("kick.com.json.bak.*"))
    check(
        "logout backup+clear",
        st == 200
        and d["removed"] == 2
        and [c["name"] for c in left] == ["cf_clearance"]
        and len(backups) == 2,
        raw[:160],
    )
    resp = req("/nope")
    check("404", resp[0] == 404)
    for name, passed, extra in checks:
        print(("PASS" if passed else "FAIL"), name, extra)
    print("ALL OK" if ok else "FAILURES")
finally:
    proc.terminate()
    try:
        out, _ = proc.communicate(timeout=5)
    except Exception:
        proc.kill()
        out, _ = proc.communicate()
    print("server log:", out.strip()[:500])
    sys.exit(0 if ok else 1)
