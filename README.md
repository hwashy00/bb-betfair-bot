# bb-betfair-bot

Finds value on the Betfair Exchange. **Start in `MODE=alert`:** it sends each bet to your phone on Telegram and you place it by hand. That needs no Betfair API key, no certs and no £299. Switch to `paper` and then `live` later for automatic betting.

## Alert mode (default)

Both Pinnacle and Betfair Exchange prices come from one Odds API call (1 credit per league). Each alert looks like:

```
🟢 BACK Hull City @ 2.40
Take 2.23 or better · don't bet below
Fair 2.14 · EV +11.0% after commission
Stake £10.00
Hull City v Stoke City · KO Sat 06 Dec 15:00 UTC
Betfair Exchange › Football › Match Odds
```

- "Take X or better" is the lowest price that still gives `MIN_EDGE` after commission. If Betfair has moved below that by the time you look, skip it.
- Every alert is logged at the alerted price. Results are settled from the Odds API scores feed, so `report` shows notional P&L and **CLV** against Pinnacle's closing price.
- You get a daily Telegram summary at `DAILY_REPORT_HOUR`.
- Only Odds API, Telegram and `MODE=alert` need filling in `.env`. Leave the Betfair fields blank.
- It runs on a £5 London VPS or at home on any always-on Linux box (old laptop, Raspberry Pi). `deploy/setup.sh` works on both.

There are two signal sources. Both feed the same engine.

- **`SOURCE=oddsapi` (default): own value detection.** Pinnacle odds from The Odds API → margin removed (power method) → fair price → compared with the live Betfair back price.
- **`SOURCE=betburger`:** BetBurger's value-bet API (expensive, shared with every other subscriber).

## Own value detection: how it works

```
every ODDS_POLL_SECONDS:
  leagues with a game in the next LOOKAHEAD_HOURS (free events call)
  -> Pinnacle 1X2 odds (1 credit per league)
  -> drop prices older than MAX_REF_AGE_S
  -> de-vig (power) -> fair p for home / draw / away
  -> map fixture to Betfair Match Odds market (cached 6h)
  -> one batched Betfair price call for every market
  -> EV after 2% commission; candidates where MIN_EDGE <= EV <= MAX_EDGE
  -> engine: re-quote live price, Kelly stake, risk checks, FILL_OR_KILL back (or paper)
  -> record Pinnacle's last pre-kick-off price for CLV
```

**Optional:** list soft UK books in `ALERT_BOOKS` to get Telegram alerts when they beat Pinnacle's fair price. These are for manual bets only. Automating bookie accounts breaks their T&Cs.

## Safety

- Paper mode until `MODE=live`.
- Stale Pinnacle prices are ignored (`MAX_REF_AGE_S`). This matters because The Odds API's Pinnacle feed is scraped and can lag.
- "Edges" above `MAX_EDGE` (15%) are treated as bad data, not bet.
- Every bet re-quotes the live Betfair price first. Orders are FILL_OR_KILL, so nothing is left hanging.
- One bet per selection. Daily caps on stake, bet count and loss. Kill switch: `touch STOP`.

## Setup

1. `python -m venv .venv && . .venv/bin/activate && pip install -r requirements.txt`
2. **Betfair:** create app keys and a self-signed cert, and upload the `.crt` under Account → Security → Automated Betting Program Access. Put the cert files in `certs/`. Live key £299.
3. **The Odds API:** sign up at the-odds-api.com. The free 500 credits cover testing `scan`. For running 24/7, the 100K plan ($59/mo) fits the defaults.
4. `cp .env.example .env` and fill it in.

## Deploy on Railway (easiest, alert mode)

1. New Project → Deploy from GitHub repo → `bb-betfair-bot`.
2. **Variables:** `MODE=alert`, `ODDS_API_KEY`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `PAPER_BANKROLL`, `DB_PATH=/data/bbbot.sqlite`.
3. **Volume:** right-click the service → Attach Volume → mount path `/data`. Without it, history and CLV are wiped on each redeploy.
4. Deploy. Telegram should say "bbbot started (alerts)".

Railway runs in the US or EU (not London). That's fine for alert mode. Check Betfair API access before using paper/live mode there.

## Deploy (UK server, runs 24/7)

Use a small Ubuntu VPS in London. Betfair API access has to come from an allowed country, and a UK IP is safest.

```bash
# on the server, with the project folder copied or cloned there
sudo bash deploy/setup.sh          # installs to /opt/bbbot as a systemd service
sudo nano /opt/bbbot/.env          # keys, MODE=paper
sudo bash /opt/bbbot/deploy/make_certs.sh    # then upload certs/client-2048.crt to Betfair
cd /opt/bbbot && sudo -u bbbot .venv/bin/python -m bbbot scan   # sanity check
sudo systemctl start bbbot
bash /opt/bbbot/deploy/status.sh   # logs + report
```

It restarts itself on crash or reboot. Telegram gets a start message, each paper/live bet, soft-book alerts and a daily report.

## Use

```bash
python -m bbbot sports    # check league keys
python -m bbbot scan      # one-off table: fair vs Betfair, value flagged <<
python -m bbbot run       # loop (paper)
python -m bbbot report    # P&L, ROI, avg EV, CLV, skip reasons
```

## Judging it

- **CLV (closing line value)** is your price × Pinnacle's fair probability at kick-off − 1. Positive CLV over 200+ bets means the edge is real, even if P&L is still swinging.
- Go live only when paper CLV is clearly positive. Start with a small `MAX_STAKE`.

## Credits

`run` logs an estimate at startup. Rough guide: 9 leagues, polling every 120s, only while a game is within 6h, comes to about 68k credits a month. Fewer leagues or slower polling cuts that proportionally. Each extra 10 alert books doubles it.

## Limits / next

- Football Match Odds only. Over/under and Asian handicap are next.
- Betfair Premium Charge isn't modelled.
- Polling, not streaming. Fine pre-match, not suited to in-play.

`pytest -q` runs 21 tests covering de-vig, scanning, matching, engine, CLV and risk.
