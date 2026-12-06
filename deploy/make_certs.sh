#!/usr/bin/env bash
# Self-signed client cert for Betfair non-interactive (bot) login.
# Afterwards upload certs/client-2048.crt at:
#   myaccount.betfair.com -> Security -> Automated Betting Program Access -> Edit
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p certs
openssl genrsa -out certs/client-2048.key 2048 2>/dev/null
openssl req -new -key certs/client-2048.key -out certs/client-2048.csr -subj "/CN=bbbot"
printf "basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=clientAuth\n" > certs/ext.cnf
openssl x509 -req -days 730 -in certs/client-2048.csr -signkey certs/client-2048.key \
  -out certs/client-2048.crt -extfile certs/ext.cnf 2>/dev/null
rm -f certs/client-2048.csr certs/ext.cnf
chmod 600 certs/client-2048.key
id bbbot >/dev/null 2>&1 && chown -R bbbot:bbbot certs
echo
echo "Created certs/client-2048.crt - upload it to Betfair (see top of this file)."
echo "Never share client-2048.key."
