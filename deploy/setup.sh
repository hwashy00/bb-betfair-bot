#!/usr/bin/env bash
# One-shot server setup (Ubuntu 22.04/24.04). Run from inside the project folder:
#   sudo bash deploy/setup.sh
set -euo pipefail

APP_DIR=/opt/bbbot
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"

apt-get update -qq
apt-get install -y -qq python3 python3-venv python3-pip openssl sqlite3 >/dev/null
timedatectl set-timezone UTC || true

id bbbot >/dev/null 2>&1 || useradd --system --create-home --shell /usr/sbin/nologin bbbot

mkdir -p "$APP_DIR"
if [ "$SRC_DIR" != "$APP_DIR" ]; then
  cp -r "$SRC_DIR"/. "$APP_DIR"/
fi
cd "$APP_DIR"

python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

[ -f .env ] || { cp .env.example .env; echo ">> created $APP_DIR/.env - fill it in"; }
chmod 600 .env
chown -R bbbot:bbbot "$APP_DIR"

cp deploy/bbbot.service /etc/systemd/system/bbbot.service
systemctl daemon-reload
systemctl enable bbbot >/dev/null

cat <<MSG

Done. Next:
  1. nano $APP_DIR/.env                 # keys, MODE=paper
  2. sudo bash $APP_DIR/deploy/make_certs.sh   # only if BF_LOGIN=cert
  3. cd $APP_DIR && sudo -u bbbot .venv/bin/python -m bbbot scan   # test
  4. sudo systemctl start bbbot
  5. bash $APP_DIR/deploy/status.sh     # logs + report any time
MSG
