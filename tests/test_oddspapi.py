from datetime import datetime, timedelta, timezone

from bbbot.alerts import settle_from_betfair
from bbbot.ledger import Ledger
from bbbot.oddspapi import build_ref, build_refs, consistent, is_op, player_name, prefix_of, winner_prices


def _bo(p1, p2, mid="121", active=True):
    def pl(price):
        return {"players": {"0": {"active": active, "price": price, "changedAt": "2026-12-07T08:05:00.000Z"}}}

    return {"pinnacle": {"markets": {
        "12163": {"bookmakerMarketId": "altLine/33/1/0/spreads", "outcomes": {"12163": pl(1.9), "12164": pl(1.9)}},
        mid: {"bookmakerMarketId": "line/33/1/0/moneyline", "marketActive": True,
              "outcomes": {str(int(mid) + 1): pl(p2), mid: pl(p1)}},
    }}}


def _fx(**kw):
    start = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat().replace("+00:00", "Z")
    fx = {"fixtureId": "id123", "participant1Name": "Tabacco, Giorgio", "participant2Name": "Shebekin, Grigory",
          "startTime": start, "categoryName": "Challenger"}
    fx.update(kw)
    return fx


def test_player_name_order():
    assert player_name("Tabacco, Giorgio") == "Giorgio Tabacco"
    assert player_name("Gulf Giants") == "Gulf Giants"


def test_winner_prices_maps_participants_by_outcome_id():
    prices, _ = winner_prices(_bo(1.5, 2.7), "tennis")
    assert prices == {"home": 1.5, "away": 2.7}


def test_winner_prices_falls_back_to_moneyline():
    prices, _ = winner_prices(_bo(1.8, 2.0, mid="999"), "tennis")
    assert prices == {"home": 1.8, "away": 2.0}


def test_inactive_market_skipped():
    assert winner_prices(_bo(1.5, 2.7, active=False), "tennis") is None


def test_build_ref():
    r = build_ref(_fx(), _bo(1.5, 2.7), "tennis", "challenger")
    assert r.event_id == "op-id123" and r.sport == "tennis_op_challenger" and is_op(r.sport)
    assert r.home == "Giorgio Tabacco" and r.away == "Grigory Shebekin"
    assert abs(sum(r.probs.values()) - 1) < 1e-9 and r.probs["home"] > r.probs["away"]
    assert r.key == "op-id123"


def test_doubles_skipped():
    assert build_ref(_fx(participant1Name="A / B"), _bo(1.5, 2.7), "tennis", "challenger") is None


def test_consistency_check():
    r = build_ref(_fx(), _bo(1.5, 2.7), "tennis", "challenger")
    r.softs = [("betfair_ex_uk", "home", 1.55), ("betfair_ex_uk", "away", 2.8)]
    assert consistent(r)
    r.softs = [("betfair_ex_uk", "home", 2.8), ("betfair_ex_uk", "away", 1.55)]  # players swapped
    assert not consistent(r)


class FakeBF:
    def __init__(self, res):
        self.res = res

    def runner_result(self, mid, sid):
        return self.res


def test_settle_from_betfair(tmp_path):
    led = Ledger(str(tmp_path / "l.sqlite"))
    led.add_bet(bb_id="op-1:home:1", mode="alert", market_id="op-1", selection_id=0, runner="X",
                event="tennis_op_challenger|X v Y", price=2.0, stake=10.0, p=0.55, ev=0.08, bf_ref="1.23/456")
    led.add_bet(bb_id="abc:home:1", mode="alert", market_id="abc", selection_id=0, runner="Z",
                event="soccer_epl|Z v W", price=2.0, stake=10.0, p=0.55, ev=0.08)
    assert settle_from_betfair(led, FakeBF("WINNER"), 0.02) == 1
    rows = {r["market_id"]: r for r in led.db.execute("SELECT * FROM bets")}
    assert rows["op-1"]["result"] == "WINNER" and abs(rows["op-1"]["profit"] - 9.8) < 1e-9
    assert rows["abc"]["result"] is None


def _soccer_bo():
    def pl(price, boid):
        return {"players": {"0": {"active": True, "price": price, "bookmakerOutcomeId": boid}}}

    return {"pinnacle": {"markets": {
        "101": {"bookmakerMarketId": "line/29/1/0/moneyline",
                "outcomes": {"101": pl(2.46, "home"), "102": pl(2.93, "draw"), "103": pl(2.8, "away")}},
        "1010": {"bookmakerMarketId": "41504550/1/0/totals",
                 "outcomes": {"1010": pl(2.1, "2.5/over"), "1011": pl(1.662, "2.5/under")}},
        "10166": {"bookmakerMarketId": "41504550/2/0/totals",  # quarter line - skipped
                  "outcomes": {"10166": pl(1.409, "1.75/over"), "10167": pl(2.64, "1.75/under")}},
        "1068": {"bookmakerMarketId": "1504550/3/0/spreads",
                 "outcomes": {"1068": pl(2.41, "-0.5/home"), "1069": pl(1.487, "-0.5/away")}},
        "1070": {"bookmakerMarketId": "1504550/4/1/spreads",  # first half - skipped
                 "outcomes": {"1070": pl(2.0, "-0.5/home"), "1071": pl(1.8, "-0.5/away")}},
    }}}


def test_soccer_refs():
    fx = _fx(participant1Name="GFK Tikvesh 1930", participant2Name="FK Sileks Kratovo", categoryName="North Macedonia",
             tournamentName="1. MFL")
    refs = {(r.market, r.line): r for r in build_refs(fx, _soccer_bo(), "soccer", "north_macedonia_1_mfl")}
    assert set(refs) == {("h2h", None), ("totals", 2.5), ("spreads", -0.5)}
    h2h = refs[("h2h", None)]
    assert set(h2h.probs) == {"home", "draw", "away"} and h2h.sport == "soccer_op_north_macedonia_1_mfl"
    assert refs[("totals", 2.5)].ref_odds == {"over": 2.1, "under": 1.662}
    sp = refs[("spreads", -0.5)]
    assert sp.ref_odds == {"home": 2.41, "away": 1.487} and sp.key == "op-id123|spreads|-0.5"
    assert sp.selection("home") == "GFK Tikvesh 1930 -0.5"


def test_sport_names():
    assert prefix_of("ice hockey") == "icehockey" and prefix_of("nfl") == "americanfootball"
    assert prefix_of("soccer") == "soccer"


def test_flipped_pinnacle_home_swaps_handicap():
    bo = _soccer_bo()
    mk = bo["pinnacle"]["markets"]
    # OddsPapi participant 1 is Pinnacle's away team
    mk["101"]["outcomes"]["101"]["players"]["0"]["bookmakerOutcomeId"] = "away"
    mk["101"]["outcomes"]["103"]["players"]["0"]["bookmakerOutcomeId"] = "home"
    mk["101"]["outcomes"]["101"]["players"]["0"]["price"] = 2.8  # participant 1 = Pinnacle's away
    mk["101"]["outcomes"]["103"]["players"]["0"]["price"] = 2.46
    refs = {(r.market, r.line): r for r in build_refs(_fx(), bo, "soccer", "x")}
    sp = refs[("spreads", 0.5)]  # Pinnacle home -0.5 == our away -0.5 == our home +0.5
    assert sp.ref_odds == {"home": 1.487, "away": 2.41}


def test_consistency_any_market():
    r = build_refs(_fx(), _soccer_bo(), "soccer", "x")
    tot = next(x for x in r if x.market == "totals")
    tot.softs = [("betfair_ex_uk", "over", 1.7), ("betfair_ex_uk", "under", 2.3)]  # way off 2.1/1.66
    assert not consistent(tot)


def test_stale_alt_line_dropped():
    bo = _soccer_bo()
    # AH -0.5 says home 2.0 while 1X2 says home 2.46: one of them is stale -> drop the handicap
    bo["pinnacle"]["markets"]["1068"]["outcomes"]["1068"]["players"]["0"]["price"] = 2.0
    bo["pinnacle"]["markets"]["1068"]["outcomes"]["1069"]["players"]["0"]["price"] = 1.8
    assert not [r for r in build_refs(_fx(), bo, "soccer", "x") if r.market == "spreads"]
    bo = _soccer_bo()
    bo["pinnacle"]["markets"]["1010"]["outcomes"]["1010"]["players"]["0"]["mainLine"] = False
    assert not [r for r in build_refs(_fx(), bo, "soccer", "x") if r.market == "totals"]
