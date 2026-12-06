from datetime import datetime, timedelta, timezone

import pytest

from bbbot.betfair import MarketInfo, Quote
from bbbot.config import Config
from bbbot.engine import Engine
from bbbot.ledger import Ledger
from bbbot.matcher import extract_ids, pick_event_name, pick_runner
from bbbot.pricing import ev_after_commission, fair_prob, kelly_fraction, stake_size
from bbbot.signals import parse_response

# ---------- pricing ----------

def test_fair_prob_roundtrip():
    p = fair_prob(2.10, 5.0)  # 5% value at 2.10
    assert p == pytest.approx(1.05 / 2.10)
    assert (2.10 * p - 1) * 100 == pytest.approx(5.0)


def test_commission_cost_matches_rule_of_thumb():
    p = 0.5
    gross = ev_after_commission(p, 2.10, 0.0)
    net = ev_after_commission(p, 2.10, 0.02)
    # cost = c * p * (odds-1) = 0.02*0.5*1.1 = 1.1% of stake
    assert gross - net == pytest.approx(0.011)


def test_kelly_zero_when_no_edge():
    assert kelly_fraction(0.45, 2.0, 0.02) == 0.0


def test_stake_capped_and_floored():
    assert stake_size(10_000, 0.6, 2.0, 0.02, 0.25, 1.0, 10.0) == 10.0
    assert stake_size(10, 0.51, 2.0, 0.02, 0.25, 1.0, 10.0) == 0.0


# ---------- signals ----------

def test_parse_value_inline_and_side_list():
    payload = {
        "bets": [
            {"id": "a", "koef": "2.2", "value_percent": 4, "home": "Arsenal", "away": "Chelsea",
             "market_and_bet_type": 1, "started_at": 1893456000, "direct_link": "x/1.234567890?selectionId=47999"},
            {"id": "b", "koef": 3.0, "home": "Lyon", "away": "Nice", "market_and_bet_type": 2},
            {"id": "c", "koef": 3.0, "home": "Lyon", "away": "Nice", "is_value_bet": False},
            {"id": "d", "koef": 3.0, "home": "X", "away": "Y"},
        ],
        "source": {"value_bets": [{"bet_id": "b", "percent": 6.5}]},
    }
    sigs, rejects = parse_response(payload)
    assert [s.bb_id for s in sigs] == ["a", "b"]
    assert sigs[0].value_pct == 4 and sigs[1].value_pct == 6.5
    assert sigs[0].start_time.year == 2030
    assert [r[1] for r in rejects] == ["no_value_pct"]


# ---------- matcher ----------

def test_extract_ids():
    assert extract_ids(["https://www.betfair.com/exchange/plus/football/market/1.234567890?selectionId=47999"]) == (
        "1.234567890", 47999)
    assert extract_ids(["https://bookie.com/event/555"]) == (None, None)


def test_pick_event_and_runner():
    names = ["Man City v Arsenal", "Arsenal v Chelsea", "Arsenal U21 v Chelsea U21"]
    assert pick_event_name(names, "Arsenal FC", "Chelsea") == 1
    runners = [(1, "Arsenal"), (2, "Chelsea"), (3, "The Draw")]
    assert pick_runner(runners, "home", "Arsenal FC", "Chelsea") == 1
    assert pick_runner(runners, "away", "Arsenal FC", "Chelsea") == 2
    assert pick_runner(runners, "draw", "Arsenal FC", "Chelsea") == 3
    assert pick_runner(runners, "home", "Real Madrid", "Chelsea") is None


# ---------- engine end to end with a fake Betfair ----------

class FakeBF:
    def __init__(self, price=2.3, size=500.0, status="OPEN", inplay=False):
        self.q = Quote(status, inplay, "ACTIVE", price, size)
        self.placed = []
        self.info = MarketInfo("1.200000001", "Arsenal v Chelsea",
                               datetime.now(timezone.utc) + timedelta(hours=3),
                               [(11, "Arsenal"), (22, "Chelsea"), (33, "The Draw")])

    def market_by_id(self, mid): return self.info if mid == self.info.market_id else None
    def search_match_odds(self, q, start): return [self.info]
    def quote(self, mid, sel): return self.q
    def available_balance(self): return 1000.0
    def settled_profit_since(self, since, ref): return 0.0
    def runner_result(self, mid, sel): return "WINNER"

    def back(self, mid, sel, price, size, ref):
        self.placed.append((mid, sel, price, size))
        return {"status": "SUCCESS", "error": None, "bet_id": "B1", "size_matched": size, "avg_price": price}


def _cfg(tmp_path, **kw):
    c = Config()
    c.db_path = str(tmp_path / "t.sqlite")
    c.kill_switch_file = str(tmp_path / "STOP")
    c.bet_type_outcomes = {"1": "home", "2": "away", "3": "draw"}
    c.bb_betfair_bookmaker_ids = set()
    c.mode = "paper"
    c.paper_bankroll = 1000.0
    for k, v in kw.items():
        setattr(c, k, v)
    return c


def _sig(value=8.0, odds=2.3, bid="s1", bet_type=1, link=None):
    b = {"id": bid, "koef": odds, "value_percent": value, "home": "Arsenal", "away": "Chelsea",
         "market_and_bet_type": bet_type}
    if link:
        b["direct_link"] = link
    return parse_response({"bets": [b]})[0][0]


def test_paper_bet_then_dedupe(tmp_path):
    cfg = _cfg(tmp_path)
    eng = Engine(cfg, FakeBF(), Ledger(cfg.db_path))
    assert eng.process(_sig()) == "paper_bet"
    assert eng.process(_sig()) == "seen"
    assert eng.process(_sig(bid="s2")) == "already_bet"
    assert eng.settle() == 1
    rows = Ledger(cfg.db_path).report()
    assert rows[0]["pnl"] > 0


def test_live_uses_link_ids_and_places(tmp_path):
    cfg = _cfg(tmp_path, mode="live")
    bf = FakeBF()
    eng = Engine(cfg, bf, Ledger(cfg.db_path))
    out = eng.process(_sig(bet_type=2, link="betfair.com/market/1.200000001?selectionId=22"))
    assert out == "bet"
    assert bf.placed[0][1] == 22


def test_live_price_moved_kills_edge(tmp_path):
    cfg = _cfg(tmp_path)
    # BetBurger saw 2.3 at +8%; Betfair now only 2.1 -> EV after commission < 3%
    eng = Engine(cfg, FakeBF(price=2.1), Ledger(cfg.db_path))
    assert eng.process(_sig()) == "edge_below_min"


def test_guards(tmp_path):
    cfg = _cfg(tmp_path)
    eng = Engine(cfg, FakeBF(inplay=True), Ledger(cfg.db_path))
    assert eng.process(_sig(bid="a")) == "inplay"
    assert eng.process(_sig(bid="b", bet_type=99)) == "unmapped_bet_type"
    (tmp_path / "STOP").write_text("")
    assert eng.process(_sig(bid="c")) == "kill_switch"


def test_daily_caps(tmp_path):
    cfg = _cfg(tmp_path, daily_max_bets=1)
    bf = FakeBF()
    eng = Engine(cfg, bf, Ledger(cfg.db_path))
    assert eng.process(_sig(bid="a")) == "paper_bet"
    bf.info = MarketInfo("1.200000002", "Arsenal v Chelsea", None, bf.info.runners)
    assert eng.process(_sig(bid="b")) == "daily_max_bets"
