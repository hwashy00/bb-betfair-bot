#!/usr/bin/env bash
# Fill in /opt/bbbot/.env by answering prompts (no nano needed).
#   bash deploy/configure.sh
set -euo pipefail
ENV=/opt/bbbot/.env
[ -f "$ENV" ] || { echo "Run deploy/setup.sh first"; exit 1; }

setvar() {  # setvar NAME VALUE  - replace the line if present, else append
  local name="$1" value="$2"
  if grep -q "^${name}=" "$ENV"; then
    local esc; esc=$(printf '%s' "$value" | sed -e 's/[\\/&|]/\\&/g'); sed -i "s|^${name}=.*|${name}=${esc}|" "$ENV"
  else
    echo "${name}=${value}" >> "$ENV"
  fi
}

echo "Paste each value and press Enter (input is hidden for secrets)."
read -rsp "Odds API key: " v; echo; setvar ODDS_API_KEY "$v"
read -rsp "Telegram bot token: " v; echo; setvar TELEGRAM_BOT_TOKEN "$v"
read -rp  "Telegram chat ID: " v; setvar TELEGRAM_CHAT_ID "$v"
read -rp  "Bankroll for suggested stakes [500]: " v; setvar PAPER_BANKROLL "${v:-500}"

# Same settings as the Railway version
setvar MODE alert
setvar SOURCE oddsapi
setvar SPORT_KEYS all
setvar MARKETS h2h
setvar LOOKAHEAD_HOURS 24
setvar FAST_POLL_SECONDS 120
setvar SLOW_POLL_SECONDS 900
setvar FAST_WINDOW_MIN 90
setvar MIN_EDGE 0.03
setvar MAX_EDGE 0.15
setvar COMMISSION 0.02
setvar DAILY_REPORT_HOUR 22
setvar DB_PATH /opt/bbbot/bbbot.sqlite

chmod 600 "$ENV"
id bbbot >/dev/null 2>&1 && chown bbbot:bbbot "$ENV"
echo
echo "Saved. Settings (secrets hidden):"
grep -E '^(MODE|SPORT_KEYS|MARKETS|LOOKAHEAD_HOURS|PAPER_BANKROLL|TELEGRAM_CHAT_ID)=' "$ENV"
grep -qE '^ODDS_API_KEY=.+' "$ENV" && echo "ODDS_API_KEY=set" || echo "ODDS_API_KEY=MISSING"
grep -qE '^TELEGRAM_BOT_TOKEN=.+' "$ENV" && echo "TELEGRAM_BOT_TOKEN=set" || echo "TELEGRAM_BOT_TOKEN=MISSING"
