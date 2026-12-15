# KickDropsMiner — Headless Docker

Self-hosted Kick drops miner in one Docker Compose stack: it watches live Kick streams for the games you choose, rotates channels automatically, claims finished drops and Daily/Weekly/seasonal reward cases, and ships with a live web dashboard.

This is a **fork of [HyperBeats/KickDropsMiner](https://github.com/HyperBeats/KickDropsMiner)**. The original project is a Windows desktop app. This fork keeps its core Selenium worker and drop/campaign logic, then adds a headless Linux image, a bundled FlareSolverr service, a web dashboard, auto-claims, fallback watching, cookie import, and Discord notifications. See [Credits & license](#credits--license).

> **Not affiliated with Kick.com.** Use at your own risk and follow Kick's terms and the rules of any campaign you join. Only use accounts and cookies you own.

## Features

- **Automatic campaign watching** — pick games in the dashboard (or `config/settings.json`). The miner finds active campaigns, chooses live channels, and rotates when a channel goes offline or changes category.
- **Drop + reward auto-claim** — claims completed drop rewards and Daily/Weekly/seasonal reward cases through Kick's web API. Failed claims back off for 10 minutes.
- **Fallback reward watching** — if no active campaign matches your selected games, the miner watches any eligible active campaign to earn reward-case watch time. It idles once reward cases are complete.
- **Real watch-time fix for Cloudflare** — the watch browser and chromedriver are copied from the bundled FlareSolverr image, so the browser matches the `cf_clearance` cookie it receives. The worker also detects the `"Just a moment..."` challenge page, skips video playback attempts there, does not count elapsed time while challenged, and restarts/refreshes clearance when needed.
- **Dashboard on `:8899`** — dark four-tab UI (`Progress`, `Inventory`, `Games`, `Settings`) with live state, pause menu, queue controls, reward/streak cards, claim history, CSV export, game priority, webhook test, and connections.
- **One-click cookie import** — paste or upload a Cookie-Editor JSON export from the `Settings` tab. Login cookies are merged over the existing Cloudflare jar, the old jar is backed up, and the running miner reloads watchers without a restart.
- **Discord webhook alerts** — embeds for drop/reward claims, failed claims, connection requirements, session failures, and recoveries, with per-trigger toggles.
- **Single container** — dashboard and miner run together under `entrypoint.sh`. No VNC, desktop, or Tkinter needed.

## Requirements

- Docker Engine with Compose v2 (`docker compose version`)
- About 1.5–2 GB free RAM: FlareSolverr plus roughly 300–500 MB per active Chrome watcher (`max_campaigns`)
- Outbound HTTPS access to `kick.com`, `web.kick.com`, `ghcr.io`, `pypi.org`, `deb.debian.org`, and optionally `discord.com`
- A Kick account and a browser with the [Cookie-Editor](https://cookie-editor.com/) extension to export your session cookies
- No Python or Chrome install on the host — everything runs in the container

## Quick start

```bash
git clone https://github.com/tazmoffatt/KickDropsMiner.git
cd KickDropsMiner

# Optional: copy the starter settings file, or edit everything later in the UI.
mkdir -p config
cp settings.example.json config/settings.json

# Optional: set your timezone for logs and pause presets.
cp .env.example .env

docker compose up -d --build
```

The first build takes a few minutes. Open the dashboard:

```text
http://localhost:8899
```

Replace `localhost` with your server's LAN IP when running on another machine.

On first start the miner creates `config/`, starts FlareSolverr, solves Cloudflare, and fetches active campaigns. Logs look like this:

```bash
docker compose logs -f kickdropsminer
```

```text
kick drops ui listening on :8899, config /config
clearance refreshed via flaresolverr: 12 cookies, UA ...
Kick session_token: not checked (missing or network error)
active campaigns seen: ...
```

### 1. Import your Kick cookies

Drops are only credited to a logged-in account. The easiest way to sign in is the dashboard:

1. Open `http://localhost:8899` and go to **Settings → Account & Session**.
2. Sign in at `kick.com` in your normal browser.
3. Open **Cookie-Editor** on the `kick.com` tab, choose **Export → JSON**, then either:
   - click **Import Cookies** and load the exported `.json` file, or
   - paste the JSON into the box and click **Import Cookies**.
4. Wait up to ~15 seconds. The status pill should switch to **Connected** and show your Kick username. If a watcher was already running, it restarts with the new cookies.

The miner keeps existing Cloudflare cookies, replaces only Kick login cookies (`session_token`, `kick_session`, `KP_UIDz`, `KP_UIDz-ssn`, `_iidt`), and saves a timestamped backup of the previous jar first.

**Do not put cookies or webhook URLs in `.env`.** `.env` is only used for optional Compose values like `TZ`. Environment variables leak into `docker inspect` output and process listings. Cookies and settings are stored in `config/`, mode `0600` for secret files.

<details>
<summary>Advanced: pre-seed the cookie jar from the command line</summary>

If you prefer not to use the UI, place a Cookie-Editor JSON export at `config/cookies/kick.com.json` before the container's first start. On startup the miner refreshes Cloudflare clearance and overlays the login cookies from that file. You can also place a raw export at `config/cookies/cookie-editor.json` when no jar exists yet. The dashboard import is safer and works without restarting the stack.

Never commit `config/` to git. It contains live session cookies and backups.
</details>

### 2. Pick games

Go to **Games** and add, enable, disable, or reorder games. Active campaigns appear on the **Progress** tab and in the queue. If you only want reward-case watch time, leave fallback watching enabled in **Settings**; the miner will pick an eligible active campaign whenever none of your selected games has one.

### 3. Optional: Discord webhook

In **Settings**, paste a Discord webhook URL (`https://discord.com/api/webhooks/...`), click **Test Webhook**, then **Save Settings**. Only Discord webhook hosts are accepted. Toggle the alert types you want.

## Dashboard

| Tab | What it shows / does |
|---|---|
| **Progress** | Now Watching card (campaign, channel, fallback/priority badge, live/idle/paused state, elapsed watch time), Switch Channel and Force Refresh buttons, reward-case progress with reset countdowns, and the drops queue with reorder/ignore controls. |
| **Inventory** | Claimed items and reward-case history with type filters, search, and CSV export. |
| **Games** | Priority list with enable/disable, reorder, remove, and add-from-active-campaigns or custom game names. |
| **Settings** | Concurrent watcher slots, heartbeat interval, auto-claim toggles, fallback watching, Discord webhook + test, alert triggers, linked accounts/connections, Kick session status, **Import Cookies**, re-authenticate link, and Disconnect/Logout. |

The header status pill reports Kick session + account state. The **Pause** menu offers 10 minutes, 1 hour, until tomorrow, or until manual resume. Header and banner controls reflect settings hot-reloaded from `config/settings.json`.

The **Accounts & Connections** card only marks a campaign service as **Needs connection** when Kick reports it unlinked or a drop claim fails with a `connect_url`. Services whose link state is not reported stay neutral as **Link available**; the Games tab shows active campaign counts only.

## How it works

```text
Browser / API  ──▶  kickdropsminer :8899  (dashboard + API)
                         │
                         ├── runner.py        campaign loop, watchers, claims, webhook
                         └── Selenium Chrome  (headless, one profile per watcher)
                                  │  uses cookies + UA written by runner
                                  ▼
                         flaresolverr :8191   solves Cloudflare, returns cookies + UA
```

- **Cloudflare clearance** — `runner.py` asks FlareSolverr to load `https://kick.com`. FlareSolverr returns its cookies and exact `User-Agent`; the runner writes `config/user_agent.txt` and merges clearance cookies into `config/cookies/kick.com.json` while preserving login cookies. Clearance is refreshed at startup (retrying until FlareSolverr is reachable), every 30 minutes, and when a worker reports a challenge.
- **Matching browser version** — the watch browser is not Debian's Chromium. `Dockerfile` copies `/usr/lib/chromium` and `/app/chromedriver` from the FlareSolverr image into `/opt/chrome152` and `/opt/chromedriver152`. A `cf_clearance` cookie is tied to the browser build as well as IP/User-Agent; loading it into a different Chromium triggers `"Just a moment..."`.
- **Watch loop** — each watcher loads the full cookie jar, sets a per-watcher profile directory, mutes/hides the player, calls `video.play()` when the video is paused, and keeps playback running. It checks the page title every 15 seconds. If the page is a Cloudflare challenge, the worker does **not** increment `elapsed_seconds`; after the second hit it exits with `ended_because_challenge`, and the runner refreshes clearance and restarts it.
- **Progress + claims** — every `heartbeat_seconds`, the runner reads Kick's progress and reward-challenge APIs with the stored session. Completed drops are claimed with `POST https://web.kick.com/api/v1/drops/claim`; completed reward cases with `POST https://web.kick.com/api/v1/gamification/challenges/{id}/claim`.
- **Fallback** — when no selected-game campaign is active and `fallback_games` is enabled, the runner picks an active campaign (preferring ones without a required `connect_url`) until all reward cases are claimed/claimable/complete. It then idles until a campaign matches, a reward resets, or you add games.
- **Hot reload** — `config/settings.json` changes apply within one 15-second loop tick. Cookie-jar login changes (dashboard import or logout) are detected from a hash of login cookie values, so watchers restart and the session is rechecked without restarting the container.

## Configuration

`config/settings.json` is created/managed by the dashboard. You can also edit it while the container is stopped or let the runner hot-reload it. Start from [`settings.example.json`](settings.example.json).

| Key | Default | Description |
|---|---|---|
| `games` | `["Fortnite", "Counter-Strike 2"]` | Games to mine. Matching is case-insensitive against campaign game name/slug. |
| `max_campaigns` | `3` | Maximum simultaneous watcher slots/Chrome instances (UI clamps 1–8). Each watcher uses roughly 300–500 MB RAM. |
| `refresh_minutes` | `30` | Campaign refresh interval (UI clamps 5–240). |
| `heartbeat_seconds` | `60` | Progress, claim, reward, and connection check interval (UI clamps 30–180). |
| `auto_claim` | `true` | Automatically claim completed drop rewards. |
| `auto_claim_rewards` | `true` | Automatically claim completed Daily/Weekly/seasonal reward cases. |
| `fallback_games` | `true` | Watch another active campaign when no selected game matches, while reward cases still need watch time. |
| `discord_webhook` | `""` | Discord webhook URL for alerts. Leave empty to disable. |
| `notify_on_drop_claim` | `true` | Post when a drop claim succeeds or fails. |
| `notify_on_reward_claim` | `true` | Post when a reward case is claimed or fails. |
| `notify_on_disconnect` | `true` | Post on Kick session/progress failures and recovery. |
| `notify_on_new_campaign` | `false` | Post when a new active campaign is discovered. |
| `paused_until` | `0` | Unix timestamp until pause, `-1` for manual pause, `0` for running. Managed by the Pause menu. |
| `disabled_games` | `[]` | Games shown in your list but skipped by the miner. |
| `ignored_campaigns` | `[]` | Campaign IDs removed from the queue. |
| `campaign_priority` | `[]` | Campaign IDs in preferred watch order. |
| `flaresolverr_url` | `$FLARESOLVERR_URL` | Optional override. Compose sets `http://flaresolverr:8191/v1`. |

Environment variables:

| Variable | Default | Purpose |
|---|---|---|
| `TZ` | `America/Toronto` in Compose | Timezone for logs and pause presets. |
| `KICK_DATA_DIR` | `/config` | Container data directory for settings, cookies, status, and Chrome profiles. |
| `FLARESOLVERR_URL` | `http://flaresolverr:8191/v1` | FlareSolverr API endpoint used when `flaresolverr_url` is not set in settings. |
| `UI_PORT` | `8899` | Dashboard listen port inside the container. |
| `CHROME_BIN` | `/opt/chrome152/chromium` | Watch browser binary. |
| `CHROMEDRIVER_PATH` | `/opt/chromedriver152` | Matching chromedriver binary. |

## Data and backups

The compose file bind-mounts `./config` to `/config`:

```text
config/
├── settings.json            # games, thresholds, alert settings, webhook URL (mode 0600)
├── status.json              # live snapshot read by the dashboard
├── campaigns.json           # active campaign game counts for the UI
├── command.json             # transient UI → runner commands (refresh/switch channel)
├── user_agent.txt           # FlareSolverr User-Agent used by watch Chrome
├── cookies/
│   ├── kick.com.json        # merged Cloudflare + login cookies (mode 0600)
│   └── kick.com.json.bak.*  # timestamped backups from import/logout (mode 0600)
└── chrome_data/chrome_*/    # temporary per-watcher Chrome profiles
```

- **Backups** are taken automatically before cookie import and logout. Keep them private: they contain cookies for your Kick session.
- **Reset a stuck browser** by stopping the stack and deleting `config/chrome_data/` only. Do not delete `cookies/` unless you intend to log in again.
- **Logout** from the dashboard clears only Kick login cookies (keeping Cloudflare cookies) and backs up the jar first.

## Updating

```bash
git pull
docker compose up -d --build --force-recreate
```

The browser build copied from FlareSolverr updates automatically on rebuild. If you change the image tag or pin FlareSolverr to an older version, rebuild the miner image too so Chromium/chromedriver stay matched.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Dashboard shows **Disconnected** or `session rejected` | Import fresh Kick cookies from **Settings → Account & Session**. Export from a logged-in `kick.com` tab with Cookie-Editor, then wait one loop tick (~15 s). |
| Logs show `"Just a moment..."` / challenge | Confirm the bundled `flaresolverr` service is running: `docker compose ps` and `docker compose logs flaresolverr`. Rebuild the miner so it picks up the same Chrome as FlareSolverr: `docker compose up -d --build --force-recreate`. |
| `clearance refreshed via flaresolverr` repeats/fails | FlareSolverr may still be starting or timed out. Check `docker compose logs flaresolverr`; initial solve can take 10–30 seconds. |
| Playback runs but reward progress stays at `0` or `6` | Check the **Connected** pill and account name. If logged out, import cookies. If connected, open the dashboard Progress tab and verify the watcher is not on a challenge page; check `docker compose logs --tail=50 kickdropsminer`. |
| `No active campaign matches selected games` | Add/enable games in **Games**, or enable **Fallback watching** so any active campaign earns reward-case watch time while cases remain. If reward cases are complete, idling is expected until they reset. |
| Claim failed with `APP_NOT_CONNECTED` | The campaign requires a linked game/publisher account. Open **Settings → Accounts & Connections** and connect it, then let the next progress check retry (failed claims cool down 10 minutes). |
| Recent campaigns changed but UI is stale | Click **Force Refresh** on Progress, or wait for `refresh_minutes`. |
| Port 8899 already in use | Change the host side of `ports` in `compose.yaml`, for example `"18899:8899"`. |
| Login endpoint returns HTTP 429 | Use the Cookie-Editor import flow instead of automating Kick login. Wait before retrying manual login on the same IP. |
| Container exits or dashboard missing | Run `docker compose logs --tail=100 kickdropsminer`. Check `entrypoint.sh` can start both processes and that `./config` is writable. |

Useful commands:

```bash
docker compose ps
docker compose logs -f --tail=100 kickdropsminer
docker compose logs -f --tail=100 flaresolverr
docker compose restart kickdropsminer
docker compose down
```

## Security

**The dashboard has no built-in user authentication.** Anyone who can reach `:8899` can import cookies, view account/campaign state, change settings, and read the saved Discord webhook from the Settings form. Run it on a trusted LAN only, or put it behind a VPN or an authenticating reverse proxy. Never port-forward `8899` to the public internet.

- Treat `config/` as secret material: it holds live Kick session cookies, cookie backups, settings, and optionally a Discord webhook URL.
- Do not commit `.env`, `config/`, `backups/`, or logs. `.gitignore` and `.dockerignore` exclude runtime data from git and from the build context.
- The dashboard API accepts Cookie-Editor JSON only from `kick.com` domains and requires `session_token`. Imported values are never written to container logs or returned in API responses.
- Webhook URLs must be HTTPS `discord.com` or `discordapp.com` URLs under `/api/webhooks/`.
- Prefer a dedicated Kick account for automation if you are concerned about account risk.

## Development

The repo includes stdlib Python tests that do not need Docker:

```bash
python tests/test_kdm_ui.py
python tests/test_kdm_fallback.py
python tests/test_kdm_claim.py
```

- `tests/test_kdm_ui.py` starts the dashboard on a temporary config directory and checks settings, pause/resume, queue actions, webhook validation, cookie import, backups, logout, and static assets.
- `tests/test_kdm_fallback.py` covers fallback selection, reward-idle helpers, FlareSolverr env handling, and cookie-change signatures.
- `tests/test_kdm_claim.py` stubs Kick progress/challenge APIs and verifies drop/reward auto-claim, cooldown, and off switches.

Build the image directly:

```bash
docker compose build kickdropsminer
```

Repository layout:

```text
.
├── app/                 # vendored upstream core (Selenium worker, API, helpers); patched for headless use
├── ui/                  # dashboard.html, app.js, ui.py (dashboard + HTTP API)
├── runner.py            # campaign loop, watchers, claims, Discord webhook, status snapshots
├── entrypoint.sh        # starts dashboard + runner
├── Dockerfile           # Chromium 152 from FlareSolverr + Python 3.12
├── compose.yaml         # miner + bundled FlareSolverr
├── settings.example.json
└── tests/
```

## Credits & license

**Original project:** [HyperBeats/KickDropsMiner](https://github.com/HyperBeats/KickDropsMiner) by HyperBeats and contributors. All original application code, worker logic, and Kick API integration come from that project. This repository is a GitHub fork so upstream attribution and history are preserved.

**What this fork adds/changes:**

- Headless Docker image and single-container entrypoint (`Dockerfile`, `entrypoint.sh`, `compose.yaml`)
- Bundled FlareSolverr service and Chromium/chromedriver version matching
- Cloudflare challenge detection and playback/elapsed-time guards in the watch worker
- Headless Linux browser driver, UTC-safe campaign expiry, campaign `category_id`, and configurable data directory patches under `app/`
- `runner.py`: campaign filtering, fallback reward watching, reward-case auto-claim, drop auto-claim, Discord alerts, status snapshots, UI command queue, cookie hot reload
- Web dashboard and API (`ui/`)
- Secure Cookie-Editor import, account/session controls, and tests

**License:** Upstream `HyperBeats/KickDropsMiner` does not include a `LICENSE` file. This fork does not claim ownership of upstream code and adds no license terms over it. If you plan to redistribute or use this commercially, ask the upstream author to add a license first, and follow it once available. Third-party dependencies (Selenium, Chromium, FlareSolverr, Python packages) remain under their own licenses.
