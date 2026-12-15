# Credits

## Upstream project

This repository is a fork of **[HyperBeats/KickDropsMiner](https://github.com/HyperBeats/KickDropsMiner)**.

- Original author: **HyperBeats** and contributors
- Upstream commit used as base for the headless changes: `848c927` (`Add Kick API, campaign UI & i18n updates`)
- Upstream source vendored under `app/` with local patches for headless Docker operation (`core/api.py`, `core/browser.py`, `core/worker.py`, `utils/helpers.py`)

The original project supplies the Selenium stream worker, Kick drop campaign API client, cookie handling, and related helpers. This fork keeps only that headless core under `app/`; the desktop CustomTkinter interface, Windows launcher, locales, and release workflow were removed from the active tree and remain in git history. The Docker image runs the headless path with the web dashboard in `ui/`.

## Additions in this fork

- `Dockerfile`, `entrypoint.sh`, `compose.yaml`: headless container stack with bundled FlareSolverr and matched Chromium/chromedriver
- `runner.py`: campaign loop, game selection, channel rotation, fallback watching, automatic drop and reward-case claims, Discord webhook notifications, live status snapshots, UI command queue, and cookie hot reload
- `ui/dashboard.html`, `ui/app.js`, `ui/ui.py`: dashboard and HTTP API, including cookie import, settings hot reload, pause/resume, queue management, inventory export, connections, and webhook testing
- `tests/`: stdlib tests for dashboard API, auto-claim, fallback helpers, cookie import, and session helpers

## Dependencies and services

- [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) - Cloudflare challenge solver and source of the matching Chromium/chromedriver build
- [Selenium](https://www.selenium.dev/) - browser automation
- [undetected-chromedriver](https://github.com/ultrafunkamsterdam/undetected-chromedriver) - retained upstream dependency
- [Tailwind CSS](https://tailwindcss.com/) (CDN) and [Inter / JetBrains Mono](https://fonts.google.com/) (CDN) - dashboard styling and fonts
- Kick.com APIs - campaign, progress, drop claim, reward challenge, streak, and connection endpoints

## License note

Upstream `HyperBeats/KickDropsMiner` does not publish a `LICENSE` file at the time of this writing. This fork preserves attribution and history through GitHub's fork mechanism and does not claim ownership of upstream code. Contact the upstream author before commercial redistribution, and follow any license they add in the future.

KickDropsMiner is not affiliated with or endorsed by Kick.com.
