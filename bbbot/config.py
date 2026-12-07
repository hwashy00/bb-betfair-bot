"""Settings, read from environment variables (or a .env file)."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # dotenv is optional
    pass


def _f(name: str, default: float) -> float:
    return float(os.getenv(name, default))


def _i(name: str, default: int) -> int:
    return int(os.getenv(name, default))


def _b(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _ids(name: str) -> set[int]:
    raw = os.getenv(name, "").strip()
    return {int(x) for x in raw.split(",") if x.strip()}


@dataclass
class Config:
    # --- mode ---
    # alert: phone alerts only, no Betfair API needed | paper: auto, fake money | live: auto, real money
    mode: str = field(default_factory=lambda: os.getenv("MODE", "alert").lower())

    # --- signal source ---
    source: str = field(default_factory=lambda: os.getenv("SOURCE", "oddsapi").lower())  # oddsapi | betburger

    # --- own value detection (The Odds API) ---
    odds_api_key: str = field(default_factory=lambda: os.getenv("ODDS_API_KEY", ""))
    sport_keys: list[str] = field(
        default_factory=lambda: [
            s.strip()
            for s in os.getenv(
                "SPORT_KEYS",
                "soccer_efl_champ,soccer_england_league1,soccer_england_league2,soccer_germany_bundesliga2",
            ).split(",")
            if s.strip()
        ]
    )
    markets: str = field(default_factory=lambda: os.getenv("MARKETS", "h2h"))
    # Football-only market list. Only worth it with Betfair's API connected (BF_APP_KEY), because the
    # Odds API doesn't carry Betfair over/under or handicap prices.
    markets_soccer: str = field(default_factory=lambda: os.getenv("MARKETS_SOCCER", ""))
    ref_book: str = field(default_factory=lambda: os.getenv("REF_BOOK", "pinnacle"))
    max_ref_age_s: float = field(default_factory=lambda: _f("MAX_REF_AGE_S", 60))
    max_edge: float = field(default_factory=lambda: _f("MAX_EDGE", 0.15))  # above this = probably stale/mismatch
    lookahead_hours: float = field(default_factory=lambda: _f("LOOKAHEAD_HOURS", 24))
    # second source: OddsPapi (Pinnacle) for Challenger/ITF tennis + cricket
    oddspapi_key: str = field(default_factory=lambda: os.getenv("ODDSPAPI_KEY", "").strip())
    oddspapi_sports: list = field(default_factory=lambda: [x for x in os.getenv("ODDSPAPI_SPORTS", "tennis,cricket").split(",") if x.strip()])
    oddspapi_poll_seconds: float = field(default_factory=lambda: _f("ODDSPAPI_POLL_SECONDS", 300))
    # free plan = 250 requests/month -> ~8/day. 0 = no limit (paid plan)
    # horse racing: place value from the win market (Betfair only)
    racing: bool = field(default_factory=lambda: os.getenv("RACING", "on").lower() in ("1", "on", "true", "yes"))
    race_countries: list = field(default_factory=lambda: [x.strip().upper() for x in os.getenv("RACE_COUNTRIES", "GB,IE").split(",") if x.strip()])
    race_window_min: float = field(default_factory=lambda: _f("RACE_WINDOW_MIN", 15))
    race_poll_seconds: float = field(default_factory=lambda: _f("RACE_POLL_SECONDS", 60))
    race_min_edge: float = field(default_factory=lambda: _f("RACE_MIN_EDGE", 0.04))
    race_max_edge: float = field(default_factory=lambda: _f("RACE_MAX_EDGE", 0.25))
    race_min_liquidity: float = field(default_factory=lambda: _f("RACE_MIN_LIQUIDITY", 20))
    race_min_prob: float = field(default_factory=lambda: _f("RACE_MIN_PROB", 0.15))
    race_min_matched: float = field(default_factory=lambda: _f("RACE_MIN_MATCHED", 10000))
    racingapi_user: str = field(default_factory=lambda: os.getenv("RACINGAPI_USER", "").strip())
    racingapi_pass: str = field(default_factory=lambda: os.getenv("RACINGAPI_PASS", "").strip())
    # running styles never sent as racing alerts (still logged silently, to check the rule pays)
    race_skip_styles: list = field(default_factory=lambda: [x.strip().upper() for x in os.getenv("RACE_SKIP_STYLES", "F").split(",") if x.strip()])
    # racing in test mode: alerts are logged and tracked, not sent to Telegram
    race_send: bool = field(default_factory=lambda: os.getenv("RACE_SEND", "off").lower() in ("1", "on", "true", "yes"))
    race_fit: bool = field(default_factory=lambda: os.getenv("RACE_FIT", "on").lower() in ("1", "on", "true", "yes"))
    race_lambdas: list = field(default_factory=lambda: [float(x) for x in os.getenv("RACE_LAMBDAS", "1,0.81,0.65,0.55").split(",") if x.strip()])
    oddspapi_book: str = field(default_factory=lambda: os.getenv("ODDSPAPI_BOOK", "pinnacle"))
    oddspapi_daily_budget: int = field(default_factory=lambda: int(_f("ODDSPAPI_DAILY_BUDGET", 8)))
    oddspapi_tiers: list = field(default_factory=lambda: [x.strip() for x in os.getenv("ODDSPAPI_TENNIS_TIERS", "Challenger,WTA 125K,ITF Men,ITF Women,ATP,WTA").split(",") if x.strip()])
    fast_poll_seconds: float = field(default_factory=lambda: _f("FAST_POLL_SECONDS", 120))
    slow_poll_seconds: float = field(default_factory=lambda: _f("SLOW_POLL_SECONDS", 900))
    fast_window_min: float = field(default_factory=lambda: _f("FAST_WINDOW_MIN", 90))
    exclude_sports: list[str] = field(
        default_factory=lambda: [s.strip() for s in os.getenv("EXCLUDE_SPORTS", "").split(",") if s.strip()]
    )
    odds_poll_seconds: float = field(default_factory=lambda: _f("ODDS_POLL_SECONDS", 300))
    alert_books: list[str] = field(
        default_factory=lambda: [s.strip() for s in os.getenv("ALERT_BOOKS", "").split(",") if s.strip()]
    )
    exchange_book: str = field(default_factory=lambda: os.getenv("EXCHANGE_BOOK", "betfair_ex_uk"))
    max_exchange_age_s: float = field(default_factory=lambda: _f("MAX_EXCHANGE_AGE_S", 180))
    alert_min_edge: float = field(default_factory=lambda: _f("ALERT_MIN_EDGE", 0.04))
    telegram_token: str = field(default_factory=lambda: os.getenv("TELEGRAM_BOT_TOKEN", ""))
    telegram_chat_id: str = field(default_factory=lambda: os.getenv("TELEGRAM_CHAT_ID", ""))
    # Only alert once team news should be out (football ~65 min, NFL ~95, NHL ~60, NBA ~35 before start)
    after_news_only: bool = field(default_factory=lambda: _b("AFTER_NEWS_ONLY", False))
    # While asleep, keep updating the closing price of games we alerted on (for honest CLV)
    track_closing: bool = field(default_factory=lambda: _b("TRACK_CLOSING", True))
    close_window_min: float = field(default_factory=lambda: _f("CLOSE_WINDOW_MIN", 45))
    close_poll_seconds: float = field(default_factory=lambda: _f("CLOSE_POLL_SECONDS", 300))
    # Skip leagues that spent >= TRIM_MIN_CREDITS in the last 7 days without a single alert (rechecked daily)
    auto_trim: bool = field(default_factory=lambda: _b("AUTO_TRIM", False))
    trim_min_credits: int = field(default_factory=lambda: _i("TRIM_MIN_CREDITS", 150))
    # Only scan between these UK hours, e.g. "08-23". Empty = always.
    active_hours: str = field(default_factory=lambda: os.getenv("ACTIVE_HOURS", ""))
    # Optional different hours for Saturday and Sunday, e.g. "10-22". Empty = same as ACTIVE_HOURS.
    active_hours_weekend: str = field(default_factory=lambda: os.getenv("ACTIVE_HOURS_WEEKEND", ""))
    daily_report_hour: int = field(default_factory=lambda: _i("DAILY_REPORT_HOUR", 22))  # UTC

    # --- BetBurger ---
    bb_token: str = field(default_factory=lambda: os.getenv("BB_TOKEN", ""))
    bb_filter_id: str = field(default_factory=lambda: os.getenv("BB_FILTER_ID", ""))
    bb_url: str = field(
        default_factory=lambda: os.getenv(
            "BB_URL", "https://rest-api-pr.betburger.com/api/v1/valuebets/bot_pro_search"
        )
    )
    bb_per_page: int = field(default_factory=lambda: _i("BB_PER_PAGE", 50))
    # Optional: only accept signals whose bookmaker_id is in this set (Betfair Exchange id in BetBurger).
    bb_betfair_bookmaker_ids: set[int] = field(default_factory=lambda: _ids("BB_BETFAIR_BOOKMAKER_IDS"))
    # Maps BetBurger market_and_bet_type -> outcome ("home" | "away" | "draw").
    # Fill this in from `python -m bbbot inspect` output. Example: {"1": "home", "2": "away", "3": "draw"}
    bet_type_outcomes: dict[str, str] = field(
        default_factory=lambda: json.loads(os.getenv("BET_TYPE_OUTCOMES", "{}"))
    )

    # --- Betfair ---
    bf_username: str = field(default_factory=lambda: os.getenv("BF_USERNAME", ""))
    bf_password: str = field(default_factory=lambda: os.getenv("BF_PASSWORD", ""))
    bf_app_key: str = field(default_factory=lambda: os.getenv("BF_APP_KEY", ""))
    bf_certs_dir: str = field(default_factory=lambda: os.getenv("BF_CERTS_DIR", "./certs"))
    bf_login: str = field(default_factory=lambda: os.getenv("BF_LOGIN", "cert").lower())  # cert | interactive
    commission: float = field(default_factory=lambda: _f("COMMISSION", 0.02))
    strategy_ref: str = field(default_factory=lambda: os.getenv("STRATEGY_REF", "bbvalue"))

    # --- edge & sizing ---
    min_edge: float = field(default_factory=lambda: _f("MIN_EDGE", 0.03))  # EV after commission
    kelly_mult: float = field(default_factory=lambda: _f("KELLY_MULT", 0.25))
    min_stake: float = field(default_factory=lambda: _f("MIN_STAKE", 1.0))
    max_stake: float = field(default_factory=lambda: _f("MAX_STAKE", 10.0))
    min_odds: float = field(default_factory=lambda: _f("MIN_ODDS", 1.30))
    max_odds: float = field(default_factory=lambda: _f("MAX_ODDS", 8.0))
    paper_bankroll: float = field(default_factory=lambda: _f("PAPER_BANKROLL", 500.0))

    # --- risk ---
    daily_max_staked: float = field(default_factory=lambda: _f("DAILY_MAX_STAKED", 100.0))
    daily_max_bets: int = field(default_factory=lambda: _i("DAILY_MAX_BETS", 30))
    daily_loss_limit: float = field(default_factory=lambda: _f("DAILY_LOSS_LIMIT", 50.0))
    allow_inplay: bool = field(default_factory=lambda: _b("ALLOW_INPLAY", False))
    min_minutes_to_start: float = field(default_factory=lambda: _f("MIN_MINUTES_TO_START", 2.0))
    kill_switch_file: str = field(default_factory=lambda: os.getenv("KILL_SWITCH_FILE", "STOP"))

    # --- loop ---
    poll_seconds: float = field(default_factory=lambda: _f("POLL_SECONDS", 2.0))
    db_path: str = field(default_factory=lambda: os.getenv("DB_PATH", "bbbot.sqlite"))
    dump_dir: str = field(default_factory=lambda: os.getenv("DUMP_DIR", "dumps"))

    @property
    def live(self) -> bool:
        return self.mode == "live"

    def outcome_for(self, bet_type: str | None) -> str | None:
        if bet_type is None:
            return None
        return self.bet_type_outcomes.get(str(bet_type))

    def monthly_credit_estimate(self, active_fraction: float = 0.35) -> int:
        """Rough Odds API credits/month: 1 credit per league call per 10 books, only while games are near."""
        books = 1 + len(self.alert_books)
        per_call = -(-books // 10)
        calls_per_day = 86400 / self.odds_poll_seconds * active_fraction
        return int(len(self.sport_keys) * per_call * calls_per_day * 30)

    def hours_today(self, now=None) -> str:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now = now or datetime.now(ZoneInfo("Europe/London"))
        if now.weekday() >= 5 and self.active_hours_weekend.strip():
            return self.active_hours_weekend.strip()
        return self.active_hours.strip()

    def in_active_hours(self, now=None) -> bool:
        from datetime import datetime
        from zoneinfo import ZoneInfo

        now = now or datetime.now(ZoneInfo("Europe/London"))
        hours = self.hours_today(now)
        if not hours:
            return True
        start, end = (int(x) for x in hours.split("-"))
        h = now.hour
        return start <= h < end if start <= end else (h >= start or h < end)

    def kill_switch_on(self) -> bool:
        return Path(self.kill_switch_file).exists()
