# KickDropsMiner - Headless Docker

An unofficial, headless Docker fork of [HyperBeats/KickDropsMiner](https://github.com/HyperBeats/KickDropsMiner). The original app is a Windows desktop tool. This fork keeps its Selenium worker and Kick API code, then adds a Linux container, a bundled FlareSolverr service, and a small web dashboard so it can run on a home server.

It watches live Kick streams for the games you pick, rotates channels when a stream goes offline, claims finished drops and Daily/Weekly/seasonal reward cases, and gives you a dashboard to manage everything.

Images are published to [Docker Hub](https://hub.docker.com/r/tylermoffatt/kickdropsminer) and [GitHub Container Registry](https://github.com/tazmoffatt/KickDropsMiner/pkgs/container/kickdropsminer). Each release builds both `linux/amd64` and `linux/arm64`.

> **Not affiliated with Kick.com or HyperBeats.** Use it at your own risk and follow Kick's terms plus the rules of any campaign you join. Only use accounts and cookies you own.

## Screenshots

Progress tab:

![Progress tab](docs/screenshots/progress.jpg)

Settings tab:

![Settings tab](docs/screenshots/settings.png)

## What it does

- **Watches campaigns for you.** Pick games in the dashboard or edit `config/settings.json`. The miner finds active campaigns, skips campaigns with every reward already claimed, picks live channels, and moves to another channel if the current one goes offline, changes category, or stops earning watch progress.
- **Claims drops and reward cases.** Finished drops and Daily/Weekly/seasonal reward cases are claimed through Kick's web API. Claimed reward cases record the reward type, name, and icon in claim history. Emote rewards show as `Collectible: Rare Emote - Slide Thru` with the emote icon. Duplicate rewards that turn into level progress show as watch time. Failed claims wait 10 minutes before retrying.
- **Keeps reward watch time going.** If none of your selected games has an active campaign, the miner can watch another eligible campaign, or a live Kick channel when no campaign is active, until the reward cases are done. Then it idles until something changes.
- **Handles Cloudflare properly.** The watch browser and chromedriver come from the same FlareSolverr image that solves the challenge. That way the browser matches the `cf_clearance` cookie it receives. The worker also spots the `"Just a moment..."` page, stops counting watch time while challenged, and refreshes clearance when needed.
- **Ships with a dashboard on `:8899`.** It has four tabs: Progress, Inventory, Games, and Settings. You get live status, pause controls, queue controls, reward and streak cards, claim history, CSV export, game priority, webhook testing, and connection info.
- **Imports cookies in one step.** Paste or upload a Cookie-Editor JSON export from the Settings tab. Login cookies are merged over the existing Cloudflare cookies, the old cookie jar is backed up first, and watchers reload without a container restart.
- **Sends Discord alerts.** Optional webhook embeds cover claimed drops, claimed rewards, failed claims, missing connections, session failures, and recoveries. Each trigger can be toggled on or off.
- **Runs in one container.** The dashboard and miner start together through `entrypoint.sh`. No VNC, desktop session, or Tkinter needed.

## Requirements

- Docker Engine with Compose v2 (`docker compose version`)
- About 1.5 to 2 GB of free RAM. FlareSolverr uses some, and each active Chrome watcher uses roughly 300 to 500 MB depending on `max_campaigns`.
- Outbound HTTPS access to Docker Hub or `ghcr.io`, `kick.com`, `web.kick.com`, optionally `api.github.com` for the dashboard update check, and optionally `discord.com`
- A Kick account and a browser with the [Cookie-Editor](https://cookie-editor.com/) extension so you can export your session cookies
- No Python or Chrome install needed on the host. Everything runs in the container.

## Quick start

No git clone needed. Download `compose.yaml` and start the stack:

```bash
mkdir kickdropsminer
cd kickdropsminer
curl -fsSLO https://raw.githubusercontent.com/tazmoffatt/KickDropsMiner/main/compose.yaml

# Optional: set your timezone or pin a release tag (see .env.example).
curl -fsSLo .env https://raw.githubusercontent.com/tazmoffatt/KickDropsMiner/main/.env.example

docker compose up -d
```

`compose.yaml` pulls `tylermoffatt/kickdropsminer:${KDM_TAG:-latest}`. To pin a release, set `KDM_TAG=2.0.3` in `.env` before starting. To use GHCR instead of Docker Hub, change the `image:` line in `compose.yaml` to `ghcr.io/tazmoffatt/kickdropsminer:${KDM_TAG:-latest}`.

The first start pulls the published image and starts both services. Once it finishes, open:

```text
http://localhost:8899
```

If it runs on another machine, replace `localhost` with that machine's LAN IP.

On first start, the miner creates `config/`, starts FlareSolverr, solves Cloudflare, and fetches active campaigns. You can follow the logs with:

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

Drops only count on a logged-in account. The easiest way to sign in is through the dashboard:

1. Open `http://localhost:8899` and go to **Settings > Account & Session**.
2. Sign in at `kick.com` in your normal browser.
3. Open **Cookie-Editor** on the `kick.com` tab, choose **Export > JSON**, then either:
   - click **Import Cookies** and load the exported `.json` file, or
   - paste the JSON into the box and click **Import Cookies**.
4. Wait around 15 seconds. The status pill should switch to **Connected** and show your Kick username. If a watcher was already running, it restarts with the new cookies.

The miner keeps existing Cloudflare cookies and replaces only the Kick login cookies (`session_token`, `kick_session`, `KP_UIDz`, `KP_UIDz-ssn`, `_iidt`). It also saves a timestamped backup of the previous jar before changing anything.

**Do not put cookies or webhook URLs in `.env`.** `.env` is only for optional Compose values like `TZ`. Environment variables show up in `docker inspect` and process listings. Cookies and settings live in `config/`, and secret files are saved with mode `0600`.

<details>
<summary>Advanced: pre-seed the cookie jar from the command line</summary>

If you would rather skip the UI, put a Cookie-Editor JSON export at `config/cookies/kick.com.json` before the container's first start. On startup the miner refreshes Cloudflare clearance and overlays the login cookies from that file. You can also put a raw export at `config/cookies/cookie-editor.json` if no jar exists yet. The dashboard import is safer and works without restarting the stack.

Never commit `config/` to git. It holds live session cookies and backups.
</details>

### 2. Pick your games

Go to **Games** and add, enable, disable, or reorder games. Active campaigns show up on the **Progress** tab and in the queue. If you only care about reward-case watch time, leave fallback watching enabled in **Settings**. The miner will pick another eligible active campaign, or a live Kick channel if no campaign is active, whenever none of your selected games has one.

### 3. Optional: Discord webhook

In **Settings**, paste a Discord webhook URL (`https://discord.com/api/webhooks/...`), click **Test Webhook**, then **Save Settings**. Only Discord webhook hosts are accepted. Toggle whichever alerts you want.

## Dashboard

| Tab | What it shows and does |
|---|---|
| **Progress** | The Now Watching card with campaign, channel, fallback/priority badge, live/idle/paused state, and elapsed watch time. Also has Switch Channel and Force Refresh buttons, reward-case progress with reset countdowns, the drops queue listing every queued drop per campaign with reorder and ignore controls, and a collapsible Activity Console for recent miner logs. |
| **Inventory** | Active campaign drops with watch progress, claimed drops, and reward-case history. Drops from ended campaigns stay listed when claimed; unclaimed stale entries are removed. Includes type filters, search, and CSV export. |
| **Games** | Your priority list with enable/disable, reorder, remove, and add options for active campaign games or custom game names. |
| **Settings** | Watcher slots, heartbeat interval, auto-claim toggles, fallback watching, Discord webhook and test button, alert triggers, linked accounts and connections, Kick session status, **Import Cookies**, re-authenticate link, and Disconnect/Logout. |

The header status pill shows Kick session and account state. The **Pause** menu lets you pause for 10 minutes, 1 hour, until tomorrow, or until you resume manually. Header and banner controls follow settings from `config/settings.json`, which the runner reloads without a restart. The footer shows the running version, a link to the repo, and an **Update Available** button when a newer GitHub release exists.

The **Accounts & Connections** card only marks a campaign service as **Needs connection** when Kick reports it unlinked or a drop claim fails with a `connect_url`. If Kick does not report a link state, the service stays neutral as **Link available**. The Games tab only shows active campaign counts, not link badges.

## How it works

```text
Browser / Kick API
        |
        v
 kickdropsminer :8899  (dashboard + API)
   |-- runner.py        campaign loop, watchers, claims, webhook
   `-- Selenium Chrome  headless, one profile per watcher
              |
              | uses cookies + User-Agent written by runner
              v
       flaresolverr :8191  solves Cloudflare, returns cookies + User-Agent
```

- **Cloudflare clearance.** `runner.py` asks FlareSolverr to load `https://kick.com`. FlareSolverr returns its cookies and exact `User-Agent`. The runner writes `config/user_agent.txt` and merges clearance cookies into `config/cookies/kick.com.json` while keeping your login cookies. Clearance is refreshed at startup (retrying until FlareSolverr is reachable), every 30 minutes, and whenever a worker reports a challenge.
- **Matching browser version.** The watch browser is not Debian's Chromium. The `Dockerfile` copies `/usr/lib/chromium` and `/app/chromedriver` from the FlareSolverr image into `/opt/chrome152` and `/opt/chromedriver152`. A `cf_clearance` cookie is tied to the browser build as well as the IP and User-Agent, so loading it in a different Chromium triggers the `"Just a moment..."` page again.
- **Watch loop.** Each watcher loads the full cookie jar, sets up its own profile directory, mutes and hides the player, calls `video.play()` when the video is paused, and keeps playback running. It checks the page title every 15 seconds. On a Cloudflare challenge page, the worker does not add to `elapsed_seconds`. After the second hit it exits with `ended_because_challenge`, and the runner refreshes clearance and restarts it.
- **Progress and claims.** Every `heartbeat_seconds`, the runner reads Kick's progress and reward-challenge APIs with the stored session. Finished drops are claimed with `POST https://web.kick.com/api/v1/drops/claim`. Finished reward cases are claimed with `POST https://web.kick.com/api/v1/gamification/challenges/{id}/claim`. The runner reads `GET https://web.kick.com/api/v1/gamification/challenges/{id}/rewards` once per hour to map reward ids to their type, display name, rarity, and thumbnail. That catalog tells emote rewards apart from cards and resolves emote names and icons even when the claim payload only has an id. It also reads `GET https://web.kick.com/api/v2/rewards` once per hour to backfill older reward-case claims that were saved as `Reward case`, matching each claim by source and claim time.
- **Fallback watching.** When no selected-game campaign is active and `fallback_games` is enabled, the runner picks an active campaign (preferring ones without a required `connect_url`) until all reward cases are claimed, claimable, or complete. If no eligible campaign exists, it watches a top live Kick channel in a drop-enabled category from your selected games, or any live Kick channel if none exists. Then it idles until a campaign matches, a reward resets, or you add games.
- **Hot reload.** Changes to `config/settings.json` apply within one 15-second loop tick. Login cookie changes from dashboard import or logout are detected with a hash of the login cookie values, so watchers restart and the session is checked again without restarting the container.

## Configuration

The dashboard creates and manages `config/settings.json`. You can also edit it while the container is stopped, or let the runner hot-reload it. Start from [`settings.example.json`](settings.example.json).

| Key | Default | Description |
|---|---|---|
| `games` | `["Fortnite", "Counter-Strike 2"]` | Games to mine. Matching is case-insensitive against the campaign game name or slug. |
| `max_campaigns` | `3` | Maximum simultaneous watcher slots and Chrome instances. The UI allows 1 to 8. Each watcher uses roughly 300 to 500 MB of RAM. |
| `refresh_minutes` | `30` | How often campaigns are refreshed. The UI allows 5 to 240. |
| `heartbeat_seconds` | `60` | Progress, claim, reward, and connection check interval. The UI allows 30 to 180. |
| `auto_claim` | `true` | Automatically claim finished drop rewards. |
| `auto_claim_rewards` | `true` | Automatically claim finished Daily/Weekly/seasonal reward cases. |
| `fallback_games` | `true` | Watch another active campaign, or a live Kick channel when none is active, while reward cases still need watch time. |
| `discord_webhook` | `""` | Discord webhook URL for alerts. Leave empty to turn alerts off. |
| `notify_on_drop_claim` | `true` | Post when a drop claim succeeds or fails. |
| `notify_on_reward_claim` | `true` | Post when a reward case is claimed or fails. |
| `notify_on_disconnect` | `true` | Post on Kick session or progress failures, and when things recover. |
| `notify_on_new_campaign` | `false` | Post when a new active campaign shows up. |
| `paused_until` | `0` | Unix timestamp for a timed pause, `-1` for manual pause, or `0` when running. Managed by the Pause menu. |
| `disabled_games` | `[]` | Games that stay in your list but are skipped by the miner. |
| `ignored_campaigns` | `[]` | Campaign IDs removed from the queue. |
| `campaign_priority` | `[]` | Campaign IDs in your preferred watch order. |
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

Compose also reads `KDM_TAG` from `.env` to choose the miner image tag. It defaults to `latest`. Set it to `2.0` for minor updates or a full version like `2.0.3` to pin a release.

## Data and backups

The Compose file bind-mounts `./config` to `/config`:

```text
config/
  settings.json            games, thresholds, alert settings, webhook URL (mode 0600)
  status.json              live snapshot read by the dashboard
  campaigns.json           active campaign game counts for the UI
  command.json             short-lived UI to runner commands (refresh / switch channel)
  user_agent.txt           FlareSolverr User-Agent used by the watch Chrome
  cookies/
    kick.com.json          merged Cloudflare and login cookies (mode 0600)
    kick.com.json.bak.*    timestamped backups from import or logout (mode 0600)
  chrome_data/chrome_*/    temporary per-watcher Chrome profiles
```

- **Backups** are created automatically before cookie import and logout. Keep them private because they contain your Kick session cookies.
- **Reset a stuck browser** by stopping the stack and deleting only `config/chrome_data/`. Do not delete `cookies/` unless you want to log in again.
- **Logout** from the dashboard clears only Kick login cookies, keeps Cloudflare cookies, and backs up the jar first.

## Updating

Pull the latest published image and recreate the container:

```bash
docker compose pull
docker compose up -d --force-recreate
```

`compose.yaml` defaults to the `latest` tag, so updates do not need a rebuild. Set `KDM_TAG` in `.env` to pin a release tag such as `2.0.3` or a minor tag such as `2.0`. If you changed `compose.yaml` or other repo files, run `git pull` first.

The published image copies Chromium and chromedriver from FlareSolverr when it is built. If FlareSolverr updates and Kick starts showing challenges, pull a newer miner image or rebuild locally with `compose.build.yaml` so the browser and clearance cookie stay matched.

## Troubleshooting

| Problem | Fix |
|---|---|
| Dashboard shows **Disconnected** or `session rejected` | Import fresh Kick cookies from **Settings > Account & Session**. Export them from a logged-in `kick.com` tab with Cookie-Editor, then wait one loop tick (about 15 seconds). |
| Logs show `"Just a moment..."` or a challenge | Check the bundled `flaresolverr` service with `docker compose ps` and `docker compose logs flaresolverr`. Pull the latest miner image and recreate the stack: `docker compose pull && docker compose up -d --force-recreate`. If you build from source, use `docker compose -f compose.yaml -f compose.build.yaml up -d --build --force-recreate`. |
| `clearance refreshed via flaresolverr` repeats or fails | FlareSolverr may still be starting or timed out. Check `docker compose logs flaresolverr`. The first solve can take 10 to 30 seconds. |
| Playback runs but reward progress stays at `0` or `6` | Check the **Connected** pill and account name. If you are logged out, import cookies. If you are connected, check the Progress tab and make sure the watcher is not on a challenge page. Also check `docker compose logs --tail=50 kickdropsminer`. |
| `No active campaign matches selected games` | Add or enable games in **Games**, or turn on fallback watching so any active campaign can earn reward-case watch time while cases remain. Idling is expected when reward cases are complete. |
| Claim failed with `APP_NOT_CONNECTED` | The campaign needs a linked game or publisher account. Open **Settings > Accounts & Connections**, connect it, and let the next progress check retry. Failed claims wait 10 minutes before retrying. |
| Recent campaigns changed but UI is stale | Click **Force Refresh** on the Progress tab, or wait for `refresh_minutes`. |
| Port 8899 is already in use | Change the host side of `ports` in `compose.yaml`, for example `"18899:8899"`. |
| Login endpoint returns HTTP 429 | Use the Cookie-Editor import flow instead of automating Kick login. Wait a bit before retrying manual login from the same IP. |
| Container exits or dashboard is missing | Run `docker compose logs --tail=100 kickdropsminer`. Make sure `entrypoint.sh` can start both processes and that `./config` is writable. |

Useful commands:

```bash
docker compose ps
docker compose logs -f --tail=100 kickdropsminer
docker compose logs -f --tail=100 flaresolverr
docker compose restart kickdropsminer
docker compose down
```

## Security

**The dashboard has no built-in authentication.** Anyone who can reach `:8899` can import cookies, see account and campaign state, change settings, and read the saved Discord webhook from the Settings form. Keep it on a trusted LAN, or put it behind a VPN or an authenticating reverse proxy. Never port-forward `8899` to the public internet.

- Treat `config/` as secret. It holds live Kick session cookies, cookie backups, settings, and optionally a Discord webhook URL.
- Do not commit `.env`, `config/`, `backups/`, or logs. `.gitignore` and `.dockerignore` keep runtime data out of git and out of the build context.
- The dashboard API only accepts Cookie-Editor JSON from `kick.com` domains and requires `session_token`. Imported values are never written to container logs or returned in API responses.
- Webhook URLs must be HTTPS `discord.com` or `discordapp.com` URLs under `/api/webhooks/`.
- Prefer a dedicated Kick account for automation if you want to limit account risk.

## Development

The repo includes stdlib Python tests that do not need Docker:

```bash
python tests/test_kdm_ui.py
python tests/test_kdm_fallback.py
python tests/test_kdm_claim.py
```

- `tests/test_kdm_ui.py` starts the dashboard with a temporary config directory and checks settings, pause/resume, queue actions, webhook validation, cookie import, backups, logout, and static assets.
- `tests/test_kdm_fallback.py` covers fallback selection, generic live-channel reward fallback, reward idle helpers, FlareSolverr env handling, cookie change signatures, and connection status handling.
- `tests/test_kdm_claim.py` stubs Kick progress and challenge APIs and checks drop/reward auto-claim, cooldown, and off switches.

Build from source with the local override file:

```bash
docker compose -f compose.yaml -f compose.build.yaml build kickdropsminer
docker compose -f compose.yaml -f compose.build.yaml up -d
```

The local build tags the image `kickdropsminer:local` so it does not replace the published image tag. `compose.yaml` is all you need for the prebuilt image.

Release tags `v*` run `.github/workflows/publish.yml`, which builds `linux/amd64` and `linux/arm64` images and pushes full version, minor, and `latest` tags to Docker Hub and GHCR. The tag must match `VERSION`.

Repository layout:

```text
.github/workflows/   GitHub Actions image publish workflow
app/                 vendored upstream core (Selenium worker, API, helpers), patched for headless use
ui/                  dashboard.html, app.js, ui.py (dashboard and HTTP API)
runner.py            campaign loop, watchers, claims, Discord webhook, status snapshots
entrypoint.sh        starts the dashboard and runner
Dockerfile           Chromium 152 from FlareSolverr plus Python 3.12
compose.yaml         published miner image and bundled FlareSolverr
compose.build.yaml   local source build override
VERSION              release version checked by the dashboard footer
settings.example.json
tests/
```

## Credits and license

**Original project:** [HyperBeats/KickDropsMiner](https://github.com/HyperBeats/KickDropsMiner) by HyperBeats and contributors. The original app code, worker logic, and Kick API integration come from that project. This repo is a GitHub fork, so upstream attribution and history stay intact.

**What this fork adds or changes:**

- Headless Docker image, single-container entrypoint, and published multi-arch images (`Dockerfile`, `entrypoint.sh`, `compose.yaml`, `.github/workflows/publish.yml`)
- Bundled FlareSolverr service and Chromium/chromedriver version matching
- Cloudflare challenge detection and playback/elapsed-time guards in the watch worker
- Headless Linux browser driver, UTC-safe campaign expiry, campaign `category_id`, and configurable data directory patches under `app/`
- `runner.py`: campaign filtering, fallback reward watching, reward-case auto-claim, drop auto-claim, Discord alerts, status snapshots, UI command queue, cookie hot reload
- Web dashboard and API (`ui/`)
- Secure Cookie-Editor import, account/session controls, and tests

**License:** Upstream `HyperBeats/KickDropsMiner` does not include a `LICENSE` file. This fork does not claim ownership of upstream code and adds no license terms over it. If you want to redistribute it or use it commercially, ask the upstream author to add a license first and follow it once available. Third-party dependencies (Selenium, Chromium, FlareSolverr, Python packages) keep their own licenses.
