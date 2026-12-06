from datetime import datetime, timedelta, timezone

import pytest

from bbbot.alerts import exchange_alerts, min_odds_for_edge, record_alert, result_from_score, settle_alerts
from bbbot.config import Config
from bbbot.ledger import Ledger
from bbbot.pricing import ev_after_commission
from bbbot.scanner import build_ref

NOW = datetime.now(timezone.utc)


def _ev(bf=(2.40, 3.55, 3.85), bf_age=30, pin_age=20, start_in_h=3):
    def ts(age):
        return (NOW - timedelta(seconds=age)).isoformat().replace("+00:00", "Z")

    def mk(prices, age):
        return [{"key": "h2h", "last_update": ts(age), "outcomes": [
            {"name": "Hull City", "price": prices[0]}, {"name": "Draw", "price": prices[1]},
            {"name": "Stoke City", "price": prices[2]}]}]
    return {"id": "ev9", "sport_key": "soccer_efl_champ", "home_team": "Hull City", "away_team": "Stoke City",
            "commence_time": (NOW + timedelta(hours=start_in_h)).isoformat().replace("+00:00", "Z"),
            "bookmakers": [
                {"key": "pinnacle", "title": "Pinnacle", "markets": mk((2.10, 3.50, 3.80), pin_age)},
                {"key": "betfair_ex_uk", "title": "Betfair", "markets": mk(bf, bf_age)},
            ]}


def _cfg(tmp_path):
    c = Config()
    c.mode = "alert"
    c.db_path = str(tmp_path / "a.sqlite")
    c.paper_bankroll = 1000
    return c


def test_min_odds_is_exact_threshold():
    p, c = 0.465, 0.02
    o = min_odds_for_edge(p, 0.03, c)
    assert ev_after_commission(p, o, c) == pytest.approx(0.03)


def test_alert_found_with_text(tmp_path):
    cfg = _cfg(tmp_path)
    alerts = exchange_alerts([build_ref(_ev(), "pinnacle")], cfg)
    assert [a.outcome for a in alerts] == ["home"]
    a = alerts[0]
    assert a.min_odds < a.price and a.stake > 0
    t = a.text()
    assert "BACK Hull City @ 2.40" in t and "or better" in t


def test_stale_exchange_or_pinnacle_skipped(tmp_path):
    cfg = _cfg(tmp_path)
    assert exchange_alerts([build_ref(_ev(bf_age=600), "pinnacle")], cfg) == []
    assert exchange_alerts([build_ref(_ev(pin_age=600), "pinnacle")], cfg) == []


def test_record_settle_and_clv(tmp_path):
    cfg = _cfg(tmp_path)
    led = Ledger(cfg.db_path)
    ref = build_ref(_ev(), "pinnacle")
    a = exchange_alerts([ref], cfg)[0]
    assert record_alert(led, a) is True
    assert record_alert(led, a) is False  # no duplicate
    led.record_closing(ref.event_id, ref.probs)

    class Api:
        def scores(self, sport, days_from=3):
            return [{"id": "ev9", "completed": True, "home_team": "Hull City", "away_team": "Stoke City",
                     "scores": [{"name": "Hull City", "score": "2"}, {"name": "Stoke City", "score": "1"}]}]

    assert settle_alerts(led, Api(), 0.02) == 1
    row = led.report("alert")[0]
    assert row["pnl"] > 0
    n, clv = led.clv("alert")
    assert n == 1 and clv > 0


def test_result_from_score():
    g = {"completed": True, "home_team": "A", "away_team": "B",
         "scores": [{"name": "A", "score": "1"}, {"name": "B", "score": "1"}]}
    assert result_from_score(g) == "draw"
    assert result_from_score({**g, "completed": False}) is None
