#!/usr/bin/env bash
# Pull the latest code from GitHub and restart the bot. Keeps .env, certs and data.
#   bash ~/bb-betfair-bot/deploy/update.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
cd "$SRC" && git pull --ff-only
command -v rsync >/dev/null || apt-get install -y -qq rsync >/dev/null
rsync -a --delete \
  --exclude .git --exclude .env --exclude certs --exclude .venv --exclude dumps \
  --exclude '*.sqlite' --exclude '*.sqlite-*' --exclude '*.log' --exclude tissue.json --exclude last_daily_racing.txt --exclude 'miner_*' --exclude 'value_model*.json' --exclude racetimes.pkl --exclude lbets.json --exclude clouds.json --exclude PAUSED --exclude STOP --exclude 'cricsheet_all.zip*' \
  "$SRC"/ /opt/bbbot/
/opt/bbbot/.venv/bin/pip install -q -r /opt/bbbot/requirements.txt
chown -R bbbot:bbbot /opt/bbbot
# evening racing job 17:30 UTC: fresh results, rebuild index, tomorrow's logged lists
echo '30 17 * * * bbbot cd /opt/bbbot && .venv/bin/python -m bbbot nightly --tomorrow >> /tmp/nightly.log 2>&1; .venv/bin/python -m bbbot ownlive --nosend >> /tmp/ownlive.log 2>&1; .venv/bin/python -m bbbot ownlive --ire --nosend >> /tmp/ownlive_ire.log 2>&1; .venv/bin/python -m bbbot ownlive --tonight >> /tmp/tonight.log 2>&1; .venv/bin/python -m bbbot ownlive --nhlog >> /tmp/nhlog.log 2>&1' > /etc/cron.d/bbbot-nightly
# (then RULE L: our own SP for tomorrow's GB jumps handicaps v the bookies, logged; then the same for Ireland; then ONE Telegram message with the ten furthest above our price; last, the quiet non-handicap paper log)
# Sunday 03:00 UTC: angle miner (reads only; well away from the 17:30 index rebuild)
echo '0 3 * * 0 bbbot cd /opt/bbbot && .venv/bin/python -m bbbot mine >> /tmp/mine.log 2>&1' >> /etc/cron.d/bbbot-nightly
# Sunday 04:30 UTC: refit our own odds for the daily value list (after the miner)
echo '30 4 * * 0 bbbot cd /opt/bbbot && .venv/bin/python -m bbbot valuefit >> /tmp/valuefit.log 2>&1' >> /etc/cron.d/bbbot-nightly
echo '15 5 * * 0 bbbot cd /opt/bbbot && .venv/bin/python -m bbbot valuefit --flat >> /tmp/valuefit.log 2>&1' >> /etc/cron.d/bbbot-nightly
# 10:00 UK: rule I at the 10am price (paper; Harry 20 Dec - time edge is in the early price, gone by 30 min)
echo '0 10 * * * bbbot cd /opt/bbbot && .venv/bin/python -m bbbot livetest --am >> /tmp/ruleI.log 2>&1' >> /etc/cron.d/bbbot-nightly
# 10:55 UK: paper BSP bot watches today's value list until the last race (flock: never two at once)
echo '55 10 * * * bbbot cd /opt/bbbot && flock -n /tmp/bspbot.lock .venv/bin/python -m bbbot bspbot >> /tmp/bspbot.log 2>&1' >> /etc/cron.d/bbbot-nightly
# every 10 min in racing hours: Telegram warning if the bot above missed its 30-min prices or never started (22 Dec)
echo '*/10 11-20 * * * bbbot cd /opt/bbbot && flock -n /tmp/livewatch.lock .venv/bin/python -m bbbot livetest --watch >> /tmp/livewatch.log 2>&1' >> /etc/cron.d/bbbot-nightly
# DARTS (own database darts.sqlite - never touches history.sqlite; all light jobs):
# 08:30 UTC top up Mastercaller results/averages (new days + recent tournaments' full results)
echo '30 8 * * * bbbot cd /opt/bbbot && flock -n /tmp/dartsmc.lock sh -c ".venv/bin/python -m bbbot dartsmcdl && .venv/bin/python -m bbbot dartsmcdl --events" >> /tmp/dartsmcdaily.log 2>&1' >> /etc/cron.d/bbbot-nightly
# 06:40 UTC Statorium: yesterday's matches and today's Order of Merit, then the clean tables (Harry 2 Jan; harmless once the key is cancelled, it gives up after 20 refusals)
echo '40 6 * * * bbbot cd /opt/bbbot && flock -n /tmp/dartsall.lock .venv/bin/python -m bbbot dartsall --fetch > /tmp/dartsall_daily.log 2>&1' >> /etc/cron.d/bbbot-nightly
# 09:30 UTC live paper test (test mode, never bets) until 23:00 UTC; Monday 09:15 UTC weekly summary to Telegram
echo '30 9 * * * bbbot cd /opt/bbbot && flock -n /tmp/dartslive.lock .venv/bin/python -m bbbot dartslive >> /tmp/dartslive.log 2>&1' >> /etc/cron.d/bbbot-nightly
echo '15 9 * * 1 bbbot cd /opt/bbbot && .venv/bin/python -m bbbot dartslive --report >> /tmp/dartslive.log 2>&1' >> /etc/cron.d/bbbot-nightly
# World Championship match card (every match, our price + EV) to Telegram 12:00 and 18:30 UTC, 10 Dec - 4 Jan only
for W in '0 12 10-31 12' '30 18 10-31 12' '0 12 1-4 1' '30 18 1-4 1'; do
  echo "$W * bbbot cd /opt/bbbot && .venv/bin/python -m bbbot dartslive --card >> /tmp/dartscard.log 2>&1" >> /etc/cron.d/bbbot-nightly
done
# darts Worlds cheat sheet (every upcoming Worlds match, all our numbers) - just after the card
for W in '10 12 10-31 12' '40 18 10-31 12' '10 12 1-4 1' '40 18 1-4 1'; do
  echo "$W * bbbot cd /opt/bbbot && .venv/bin/python -m bbbot dartslive --sheet >> /tmp/dartssheet.log 2>&1" >> /etc/cron.d/bbbot-nightly
done
systemctl restart bbbot
sleep 5
systemctl is-active bbbot && journalctl -u bbbot -n 8 --no-pager
