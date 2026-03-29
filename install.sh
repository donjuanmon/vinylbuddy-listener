#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="${1:-$HOME/vinylbuddy-listener}"

cd "$REPO_DIR"
python3 -m venv .venv
. .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

if [ ! -f .env ]; then
  cp .env.example .env
  echo "Created .env from .env.example. Update it before starting the service."
fi

mkdir -p tmp

echo "Install complete."
echo "Next:"
echo "1. Edit $REPO_DIR/.env"
echo "2. Test with: $REPO_DIR/.venv/bin/python -m vinylbuddy_listener --once"
