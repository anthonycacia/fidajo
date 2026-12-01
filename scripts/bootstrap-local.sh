#!/usr/bin/env bash
# First-time local setup: profile files + UI password. Safe to re-run (won't overwrite).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
APP="$ROOT/app"
PROF="$APP/profile"
CFG="${XDG_CONFIG_HOME:-$HOME/.config}/job-hunt"
SECRETS="$CFG/secrets.env"

echo "==> Fidajo local bootstrap"
mkdir -p "$PROF" "$APP/state" "$APP/output" "$APP/logs" "$CFG"
chmod 700 "$CFG" 2>/dev/null || true

seed() {
  local src="$1" dest="$2"
  if [[ -f "$dest" ]]; then
    echo "    keep  $dest"
  elif [[ -f "$src" ]]; then
    cp "$src" "$dest"
    echo "    wrote $dest"
  else
    echo "    missing example: $src" >&2
    return 1
  fi
}

seed "$PROF/preferences.example.yaml" "$PROF/preferences.yaml"
seed "$PROF/master_resume.example.yaml" "$PROF/master_resume.yaml"
seed "$PROF/cover_letter_style.example.md" "$PROF/cover_letter_style.md"

if [[ -f "$SECRETS" ]] && grep -q '^JOBHUNT_UI_PASSWORD=.\+' "$SECRETS"; then
  echo "    keep  $SECRETS"
else
  # Random local password — change anytime by editing secrets.env
  PW="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
  umask 077
  {
    echo "# Fidajo local secrets (chmod 600). Never commit this file."
    echo "JOBHUNT_UI_PASSWORD=$PW"
  } >"$SECRETS"
  chmod 600 "$SECRETS"
  echo "    wrote $SECRETS"
  echo "    UI password: $PW"
fi

echo
echo "Next:"
echo "  1) Edit app/profile/master_resume.yaml with your real experience"
echo "  2) Start a local model (Ollama):  ollama pull llama3.2 && ollama serve"
echo "  3) Run the app:"
echo "       cd app && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
echo "       .venv/bin/python scripts/ui.py --host 127.0.0.1 --port 8765"
echo "  4) Open http://127.0.0.1:8765/  (password above)"
echo "     Prepare docs:  http://127.0.0.1:8765/prepare"
echo "     Email check:   http://127.0.0.1:8765/mail.html"
