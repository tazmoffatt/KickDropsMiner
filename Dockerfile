# syntax=docker/dockerfile:1

# Headless Kick drops miner.
#
# The upstream project is a Windows desktop app (CustomTkinter) whose bundled
# Dockerfile used a webtop desktop image. This image runs the headless watch
# worker directly and serves the web dashboard on :8899.
#
# The watch browser is copied from FlareSolverr so it uses the same Chromium
# build that solved Cloudflare (Chrome 152 at the time of writing). Loading a
# cf_clearance cookie into a different Chromium version triggers the challenge.
FROM ghcr.io/flaresolverr/flaresolverr:latest AS browser

FROM python:3.12-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    KICK_DATA_DIR=/config \
    UI_PORT=8899 \
    FLARESOLVERR_URL=http://flaresolverr:8191/v1 \
    CHROMEDRIVER_PATH=/opt/chromedriver152 \
    CHROME_BIN=/opt/chrome152/chromium

# Chromium's runtime libraries; the browser binary itself comes from FlareSolverr.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      chromium \
      chromium-driver \
      fonts-liberation \
      ca-certificates \
      curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /opt/kickdropsminer

# Keep Chromium and chromedriver on the same version as FlareSolverr so the
# Cloudflare clearance cookie is accepted by the logged-in watch browser.
COPY --from=browser /usr/lib/chromium /opt/chrome152
COPY --from=browser /app/chromedriver /opt/chromedriver152
RUN chmod +x /opt/chrome152/chromium /opt/chromedriver152

COPY app/ /opt/kickdropsminer/

RUN pip install --no-cache-dir \
      setuptools \
      selenium \
      undetected-chromedriver \
      requests

COPY runner.py entrypoint.sh VERSION /opt/kickdropsminer/
COPY ui/ /opt/kickdropsminer/ui/
RUN chmod +x /opt/kickdropsminer/entrypoint.sh

EXPOSE 8899
VOLUME ["/config"]

CMD ["sh", "/opt/kickdropsminer/entrypoint.sh"]
