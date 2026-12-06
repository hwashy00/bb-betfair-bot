#!/usr/bin/env bash
# Connect the bot to Betfair's API (cert login, 2FA stays on).
#   bash /opt/bbbot/deploy/configure_betfair.sh
set -euo pipefail
ENV=/opt/bbbot/.env
CERTS=/opt/bbbot/certs
[ -f "$ENV" ] || { echo "Run deploy/setup.sh first"; exit 1; }

setvar() {
  local name="$1" value="$2"
  if grep -q "^${name}=" "$ENV"; then sed -i "s|^${name}=.*|${name}=${value}|" "$ENV"; else echo "${name}=${value}" >> "$ENV"; fi
}
undouble() {  # if a value was pasted twice (abcabc) keep one copy
  local v="$1" n=$(( ${#1} / 2 ))
  if [ $(( ${#1} % 2 )) -eq 0 ] && [ "$n" -gt 0 ] && [ "${v:0:$n}" = "${v:$n}" ]; then echo "${v:0:$n}"; else echo "$v"; fi
}

echo "Betfair details (hidden while you paste - paste ONCE, then Enter)."
read -rp  "Betfair username: " u; setvar BF_USERNAME "$u"
read -rsp "Betfair password: " p; echo; setvar BF_PASSWORD "$p"
read -rsp "App key (the DELAYED one): " k; echo; k=$(undouble "$k"); setvar BF_APP_KEY "$k"
echo "App key length: ${#k} (should be 16)"

setvar BF_LOGIN cert
setvar BF_CERTS_DIR "$CERTS"
setvar MARKETS_SOCCER "h2h,totals,spreads"
chmod 600 "$ENV"; chown bbbot:bbbot "$ENV"

if [ ! -f "$CERTS/client-2048.crt" ]; then
  mkdir -p "$CERTS"
  openssl req -x509 -newkey rsa:2048 -nodes -days 730 \
    -keyout "$CERTS/client-2048.key" -out "$CERTS/client-2048.crt" -subj "/CN=bbbot" \
    -addext "keyUsage=digitalSignature,keyEncipherment" -addext "extendedKeyUsage=clientAuth" 2>/dev/null
  chmod 600 "$CERTS/client-2048.key"
fi
chown -R bbbot:bbbot "$CERTS"

IP=$(curl -s -4 ifconfig.me || echo YOUR_SERVER_IP)
cat <<MSG

Saved. Last step - upload the certificate to Betfair:
 1. On your laptop (PowerShell or Terminal), download it:
      scp root@${IP}:${CERTS}/client-2048.crt .
 2. Betfair website -> My Account -> Security -> Automated Betting Program Access -> Edit
    -> upload client-2048.crt
 3. Back here:  systemctl restart bbbot
    Telegram should say "... · Betfair API on".
MSG
