#!/usr/bin/env bash
# Self-signed client cert for Betfair non-interactive (bot) login.
# Afterwards upload certs/client-2048.crt at:
#   myaccount.betfair.com -> Security -> Automated Betting Program Access -> Edit
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p certs
openssl req -x509 -newkey rsa:2048 -nodes -days 730 \
  -keyout certs/client-2048.key -out certs/client-2048.crt \
  -subj "/CN=bbbot" \
  -addext "keyUsage=digitalSignature,keyEncipherment" \
  -addext "extendedKeyUsage=clientAuth"
chmod 600 certs/client-2048.key
id bbbot >/dev/null 2>&1 && chown -R bbbot:bbbot certs
echo
echo "Created certs/client-2048.crt - upload it to Betfair (see top of this file)."
echo "Never share client-2048.key."
