#!/bin/bash
set -euo pipefail
cd -- "$(dirname -- "$0")"

if /usr/bin/curl --silent --fail --max-time 2 --noproxy '*' http://127.0.0.1:8765/healthz >/dev/null; then
  open http://127.0.0.1:8765
  exit
fi

python3 scout.py serve &
scout_process=$!
trap 'kill "$scout_process" 2>/dev/null || true' EXIT INT TERM
sleep 1
open http://127.0.0.1:8765
wait "$scout_process"
