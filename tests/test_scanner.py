from datetime import datetime, timedelta, timezone

import pytest

from bbbot.betfair import MarketInfo, Quote
from bbbot.config import Config
from bbbot.devig import margin, power, proportional
from bbbot.engine import Engine
from bbbot.ledger import Ledger
from bbbot.scanner import Scanner, build_ref

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def test_proportional_matches_worked_example():
    p = proportional([2.10, 3.50, 3.80])
    assert sum(p) == pytest.approx(1)
    assert [round(1 / x, 2) for x in p] == [2.15, 3.59, 3.90]
    assert margin([2.10, 3.50, 3.80]) == pytest.approx(0.0251, abs=1e-4)


def test_power_shifts_margin_onto_longshot():
    odds = [1.40, 4.80, 8.50]
    pp, pw = proportional(odds), power(odds)
    assert sum(pw) == pytest.approx(1)
    assert pw[0] > pp[0]  # favourite gets more prob
    assert pw[2] < pp[2]  # longshot gets less


def _event(pin=(2.10, 3.50, 3.80), age_s=20, softs=None, start_in_h=2):
    ts = (NOW - timedelta(seconds=age_s)).isoformat().replace("+00:00", "Z")
    def mk(prices):
        return [{"key": "h2h", "last_update": ts, "outcomes": [
            {"name": "Hull City", "price": prices[0]}, {"name": "Draw", "price": prices[1]},
            {"name": "Stoke City", "price": prices[2]}]}]
    books = [{"key": "pinnacle", "title": "Pinnacle", "last_update": ts, "markets": mk(pin)}]
    for key, prices in (softs or {}).items():
        books.append({"key": key, "title": key, "last_update": ts, "markets": mk(prices)})
    return {"id": "ev1", "sport_key": "soccer_efl_champ", "home_team": "Hull City", "away_team": "Stoke City",
            "commence_time": (NOW + timedelta(hours=start_in_h)).isoformat().replace("+00:00", "Z"),
            "bookmakers": books}


def test_build_ref():
    r = build_ref(_event(softs={"williamhill": (2.4, 3.4, 3.6)}), "pinnacle", NOW)
    assert r.home == "Hull City" and r.age_s == pytest.approx(20)
    assert sum(r.probs.values()) == pytest.approx(1)
    assert ("williamhill", "home", 2.4) in r.softs
    assert build_ref({**_event(), "bookmakers": []}, "pinnacle", NOW) is None


class FakeBF:
    def __init__(self, prices):
        self.prices = prices  # {sel: price}
        self.info = MarketInfo("1.300000001", "Hull v Stoke", NOW + timedelta(hours=2),
                               [(1, "Hull"), (2, "Stoke"), (3, "The Draw")])
        self.searches = 0

    def search_match_odds(self, q, start, window_hours=3):
        self.searches += 1
        return [self.info]

    def best_backs(self, mids):
        return {mids[0]: {"status": "OPEN", "inplay": False,
                          "runners": {s: (p, 200.0) for s, p in self.prices.items()}}}

    # engine side
    def market_by_id(self, mid): return self.info
    def quote(self, mid, sel): return Quote("OPEN", False, "ACTIVE", self.prices[sel], 200.0)
    def available_balance(self): return 1000.0
    def settled_profit_since(self, *a): return 0.0
    def runner_result(self, *a): return None


def _cfg(tmp_path, **kw):
    c = Config()
    c.db_path = str(tmp_path / "t.sqlite")
    c.kill_switch_file = str(tmp_path / "STOP")
    c.mode = "paper"
    c.paper_bankroll = 1000.0
    c.alert_books = ["williamhill"]
    for k, v in kw.items():
        setattr(c, k, v)
    return c


def test_scanner_finds_value_and_caches_mapping(tmp_path):
    cfg = _cfg(tmp_path)
    # fair home ~2.17 (power); Betfair 2.40 -> clear value; draw/away at fair-ish
    bf = FakeBF({1: 2.40, 3: 3.55, 2: 3.85})
    sc = Scanner(cfg, bf, api=None)
    ref = build_ref(_event(), "pinnacle", datetime.now(timezone.utc) - timedelta(seconds=0))
    ref.age_s = 10
    cands, table = sc.evaluate([ref])
    assert len(table) == 3
    assert [c.outcome for c in cands] == ["home"]
    assert cands[0].ev > 0.03
    sc.evaluate([ref])
    assert bf.searches == 1  # mapping cached

    # engine takes the candidate end to end
    eng = Engine(cfg, bf, Ledger(cfg.db_path))
    assert eng.process(cands[0].to_signal()) == "paper_bet"


def test_stale_reference_is_ignored(tmp_path):
    cfg = _cfg(tmp_path)
    sc = Scanner(cfg, FakeBF({1: 2.40, 3: 3.55, 2: 3.85}), api=None)
    ref = build_ref(_event(), "pinnacle", NOW)
    ref.age_s = 300
    assert sc.evaluate([ref]) == ([], [])


def test_suspicious_edge_not_bet(tmp_path):
    cfg = _cfg(tmp_path)
    sc = Scanner(cfg, FakeBF({1: 4.00, 3: 3.55, 2: 3.85}), api=None)  # +80% = mismatch
    ref = build_ref(_event(), "pinnacle", NOW)
    ref.age_s = 5
    cands, _ = sc.evaluate([ref])
    assert cands == []


def test_soft_alerts(tmp_path):
    cfg = _cfg(tmp_path)
    sc = Scanner(cfg, FakeBF({}), api=None)
    ref = build_ref(_event(softs={"williamhill": (2.45, 3.30, 3.50)}), "pinnacle", NOW)
    ref.age_s = 5
    alerts = sc.soft_alerts([ref])
    assert [(a.book, a.outcome) for a in alerts] == [("williamhill", "home")]
    assert "fair" in alerts[0].text()


def test_clv(tmp_path):
    cfg = _cfg(tmp_path)
    led = Ledger(cfg.db_path)
    led.add_bet(bb_id="ev1:home:123", mode="paper", market_id="1.3", selection_id=1, price=2.40, stake=5,
                p=0.46, ev=0.08)
    led.record_closing("ev1", {"home": 0.44, "draw": 0.28, "away": 0.28})
    n, clv = led.clv()
    assert n == 1 and clv == pytest.approx(2.40 * 0.44 - 1)


def test_credit_estimate():
    c = Config()
    c.sport_keys = ["a"] * 9
    c.alert_books = []
    c.odds_poll_seconds = 60
    assert 100_000 < c.monthly_credit_estimate() < 200_000
