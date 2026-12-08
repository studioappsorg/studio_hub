# Build from the repository root:  docker build -f server/Dockerfile .

# 1. The web app
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# 2. The server, serving the API and the web app
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    STUDIOHUB_DATA_DIR=/data \
    STUDIOHUB_WEB_DIR=/app/web

WORKDIR /app

# rclone copies backups off the server (Server > Backups: S3-compatible, Backblaze B2, SFTP).
RUN apt-get update \
 && apt-get install -y --no-install-recommends rclone ca-certificates \
 && rm -rf /var/lib/apt/lists/*

COPY server/pyproject.toml server/README.md ./server/
COPY server/studiohub ./server/studiohub
RUN pip install --no-cache-dir ./server && mkdir -p /data
COPY --from=web /web/dist ./web

# StudioHub runs as root in its container, on purpose. It manages the server's apps through
# the Docker socket, which is root-equivalent anyway, and running as root lets it keep
# /data/_hub (keys, hub.db) at 0700, and give each app's folders to that app's own user, so
# apps sharing /data can't read each other's (studiohub/walls.py).
VOLUME ["/data"]
EXPOSE 8090

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8090/_hub/health')"

CMD ["studiohub", "serve", "--host", "0.0.0.0", "--port", "8090"]
