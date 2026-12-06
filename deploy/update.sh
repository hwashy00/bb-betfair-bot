#!/usr/bin/env bash
# Pull the latest code from GitHub and restart the bot. Keeps .env, certs and data.
#   bash ~/bb-betfair-bot/deploy/update.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
cd "$SRC" && git pull --ff-only
command -v rsync >/dev/null || apt-get install -y -qq rsync >/dev/null
rsync -a --delete \
  --exclude .git --exclude .env --exclude certs --exclude .venv --exclude dumps \
  --exclude '*.sqlite' --exclude '*.log' --exclude PAUSED --exclude STOP \
  "$SRC"/ /opt/bbbot/
/opt/bbbot/.venv/bin/pip install -q -r /opt/bbbot/requirements.txt
chown -R bbbot:bbbot /opt/bbbot
systemctl restart bbbot
sleep 5
systemctl is-active bbbot && journalctl -u bbbot -n 8 --no-pager
