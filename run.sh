#!/usr/bin/env bash
# Run donsFitnessPal locally.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi

# Host/port come from config.yaml (server.host / server.port, config.local.yaml
# wins). HOST / PORT environment variables override the config values.
read -r CFG_HOST CFG_PORT <<< "$(.venv/bin/python -c \
  'from app.config import load_config; c = load_config(); print(c.server.host, c.server.port)')"

exec .venv/bin/uvicorn app.main:app --host "${HOST:-$CFG_HOST}" --port "${PORT:-$CFG_PORT}"