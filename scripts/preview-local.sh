#!/usr/bin/env bash
# Run Fidajo locally (board + Prepare + mail) for a quick look.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
export JOBHUNT_PUBLIC_ONLY=0
./scripts/bootstrap-local.sh
cd app
if [[ ! -d .venv ]]; then
  python3 -m venv .venv
  .venv/bin/pip -q install -r requirements.txt
fi
echo
echo "Fidajo local preview → http://127.0.0.1:8795/"
echo "  Prepare: http://127.0.0.1:8795/prepare"
exec .venv/bin/python scripts/ui.py --host 127.0.0.1 --port 8795
