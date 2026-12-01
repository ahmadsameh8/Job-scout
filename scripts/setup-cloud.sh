#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ ! -f .env ]; then
  umask 077
  python3 - <<'PY'
from pathlib import Path
import secrets
Path('.env').write_text('BRAVE_API_KEY=\nSERPER_API_KEY=\nSERPAPI_API_KEY=\nX_BEARER_TOKEN=\nSCOUT_PASSWORD='+secrets.token_urlsafe(32)+'\n')
PY
fi
docker compose up --build -d
echo 'Dashboard username: scout. Password is in .env.'
echo 'From your Mac: ssh -L 8765:127.0.0.1:8765 USER@SERVER'
echo 'Then open http://127.0.0.1:8765'
