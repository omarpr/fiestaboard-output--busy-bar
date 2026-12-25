#!/usr/bin/env bash
# Run tools/try_device.py in Docker. Usage: BAR_HOST=... [BAR_PASSWORD=...] tools/try_device.sh [FiestaBoard checkout]
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
CORE="$(cd "${1:-$HERE/../FiestaBoard}" && pwd)"
docker build -q -t busybar-plugin-try -f - "$CORE" >/dev/null <<'DOCKER'
FROM python:3.11-slim
COPY requirements.txt /tmp/requirements.txt
RUN pip install -q --no-cache-dir -r /tmp/requirements.txt pytest
DOCKER
docker run --rm -e BAR_HOST -e BAR_PASSWORD -e BAR_SHARING -e PYTHONDONTWRITEBYTECODE=1 -v "$HERE:/w/repo:ro" -v "$CORE:/core:ro" busybar-plugin-try \
  bash -c 'mkdir -p /p/plugins && touch /p/plugins/__init__.py && ln -s /w/repo /p/plugins/busy_bar && cd /w/repo && PYTHONPATH=/p:/w/repo:/core python tools/try_device.py'
