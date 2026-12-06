from datetime import datetime, timedelta, timezone

from bbbot.alerts import exchange_alerts
from bbbot.bfprices import BetfairPrices, ou_code, selections_for
from bbbot.config import Config
from bbbot.scanner import build_refs

NOW = datetime.now(timezone.utc)


def _ev():
    ts = (NOW - timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
    return {"id": "e1", "sport_key": "soccer_efl_champ", "home_team": "Hull City", "away_team": "Stoke City",
            "commence_time": (NOW + timedelta(hours=3)).isoformat().replace("+00:00", "Z"),
            "bookmakers": [{"key": "pinnacle", "markets": [
                {"key": "h2h", "last_update": ts, "outcomes": [
                    {"name": "Hull City", "price": 2.1}, {"name": "Draw", "price": 3.5}, {"name": "Stoke City", "price": 3.8}]},
                {"key": "totals", "last_update": ts, "outcomes": [
                    {"name": "Over", "price": 1.95, "point": 2.5}, {"name": "Under", "price": 1.95, "point": 2.5}]},
                {"key": "spreads", "last_update": ts, "outcomes": [
                    {"name": "Hull City", "price": 2.10, "point": -0.5}, {"name": "Stoke City", "price": 1.80, "point": 0.5}]},
            ]}]}


MARKETS = [
    {"market_id": "1.1", "market_type": "MATCH_ODDS",
     "runners": [(11, "Hull", 0.0), (22, "Stoke", 0.0), (33, "The Draw", 0.0)]},
    {"market_id": "1.2", "market_type": "OVER_UNDER_25",
     "runners": [(44, "Under 2.5 Goals", 0.0), (55, "Over 2.5 Goals", 0.0)]},
    {"market_id": "1.3", "market_type": "ASIAN_HANDICAP",
     "runners": [(11, "Hull", -0.5), (22, "Stoke", 0.5), (11, "Hull", -1.0), (22, "Stoke", 1.0)]},
]


class FakeBF:
    def __init__(self):
        self.calls = 0

    def find_events(self, q, start, event_type="1"):
        self.calls += 1
        return [("ev9", "Hull v Stoke")]

    def event_markets(self, eid, types):
        return MARKETS

    def books_with_handicap(self, mids):
        return {
            "1.1": {"status": "OPEN", "inplay": False, "runners": {(11, 0.0): (2.14, 300.0), (22, 0.0): (3.9, 200.0),
                                                                   (33, 0.0): (3.55, 150.0)}},
            "1.2": {"status": "OPEN", "inplay": False, "runners": {(55, 0.0): (2.20, 40.0), (44, 0.0): (1.80, 500.0)}},
            "1.3": {"status": "OPEN", "inplay": False, "runners": {(11, -0.5): (2.12, 90.0), (22, 0.5): (1.82, 80.0)}},
        }


def test_ou_code():
    assert ou_code(2.5) == "OVER_UNDER_25" and ou_code(0.5) == "OVER_UNDER_05"


def test_selections_mapping():
    refs = {r.market: r for r in build_refs(_ev(), "pinnacle")}
    assert selections_for(refs["h2h"], MARKETS) == {"home": ("1.1", 11, 0.0), "draw": ("1.1", 33, 0.0),
                                                     "away": ("1.1", 22, 0.0)}
    assert selections_for(refs["totals"], MARKETS) == {"over": ("1.2", 55, 0.0), "under": ("1.2", 44, 0.0)}
    assert selections_for(refs["spreads"], MARKETS) == {"home": ("1.3", 11, -0.5), "away": ("1.3", 22, 0.5)}


def test_attach_and_alert_with_liquidity(tmp_path):
    cfg = Config()
    cfg.mode = "alert"
    cfg.paper_bankroll = 1000
    refs = build_refs(_ev(), "pinnacle")
    bf = FakeBF()
    bp = BetfairPrices(bf)
    assert bp.attach(refs) == 3
    bp.attach(refs)
    assert bf.calls == 1  # event lookup cached
    alerts = exchange_alerts(refs, cfg)
    over = [a for a in alerts if a.ref.market == "totals"][0]
    assert over.outcome == "over" and over.price == 2.20 and over.available == 40.0
    assert "£40 available" in over.text()
    assert over.stake <= 40.0


def _two_way_ev(sport, home, away, hp, ap):
    ts = (NOW - timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
    return {"id": "x" + sport, "sport_key": sport, "home_team": home, "away_team": away,
            "commence_time": (NOW + timedelta(hours=2)).isoformat().replace("+00:00", "Z"),
            "bookmakers": [{"key": "pinnacle", "markets": [{"key": "h2h", "last_update": ts, "outcomes": [
                {"name": home, "price": hp}, {"name": away, "price": ap}]}]}]}


class FakeUS:
    """Betfair names US games 'Away @ Home' and NHL has a 3-way MATCH_ODDS plus a 2-way MONEY_LINE."""
    def __init__(self):
        self.types = []

    def find_events(self, q, start, event_type="1"):
        self.types.append(event_type)
        if event_type == "7524":
            return [("e2", "Boston Bruins @ Toronto Maple Leafs")]
        if event_type == "2":
            return [("e3", "Alcaraz v Sinner")] if q in ("Alcaraz", "Sinner") else []
        return []

    def event_markets(self, eid, types):
        if eid == "e2":
            return [
                {"market_id": "2.1", "market_type": "MATCH_ODDS",
                 "runners": [(1, "Toronto Maple Leafs", 0.0), (2, "Boston Bruins", 0.0), (3, "The Draw", 0.0)]},
                {"market_id": "2.2", "market_type": "MONEY_LINE",
                 "runners": [(1, "Toronto Maple Leafs", 0.0), (2, "Boston Bruins", 0.0)]},
            ]
        return [{"market_id": "3.1", "market_type": "MATCH_ODDS",
                 "runners": [(7, "Carlos Alcaraz", 0.0), (8, "Jannik Sinner", 0.0)]}]

    def books_with_handicap(self, mids):
        return {
            "2.2": {"status": "OPEN", "inplay": False, "runners": {(1, 0.0): (2.30, 120.0), (2, 0.0): (1.70, 90.0)}},
            "3.1": {"status": "OPEN", "inplay": False, "runners": {(7, 0.0): (1.95, 500.0), (8, 0.0): (1.98, 400.0)}},
        }


def test_other_sports_moneyline_and_surname_search():
    nhl = build_refs(_two_way_ev("icehockey_nhl", "Toronto Maple Leafs", "Boston Bruins", 2.05, 1.85), "pinnacle")
    ten = build_refs(_two_way_ev("tennis_atp_aus_open", "Carlos Alcaraz", "Jannik Sinner", 1.90, 1.95), "pinnacle")
    bf = FakeUS()
    bp = BetfairPrices(bf)
    assert bp.attach(nhl + ten) == 2
    assert "7524" in bf.types and "2" in bf.types
    nhl_prices = {oc: p for b, oc, p in nhl[0].softs if b == "betfair_ex_uk"}
    assert nhl_prices == {"home": 2.30, "away": 1.70}  # MONEY_LINE used, not 3-way MATCH_ODDS
    assert nhl[0].bf_sizes["home"] == 120.0
    ten_prices = {oc: p for b, oc, p in ten[0].softs if b == "betfair_ex_uk"}
    assert ten_prices == {"home": 1.95, "away": 1.98}
