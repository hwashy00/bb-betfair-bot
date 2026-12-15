from datetime import datetime, timezone

from bbbot import pricelog
from bbbot.history import History


def test_snapshot_first_write_wins_and_skips_exchanges(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    cards = [{"region": "GB", "race_id": "r1", "course": "Ayr", "off_time": "1:17",
              "runners": [{"horse_id": "a", "horse": "A", "odds": [{"bookmaker": "Bet365", "decimal": "9.5"},
                                                                    {"bookmaker": "Sky Bet", "decimal": "8.0"},
                                                                    {"bookmaker": "Betfair Exchange", "decimal": "12"}]},
                          {"horse_id": "b", "horse": "B", "odds": []}]},
             {"region": "FR", "race_id": "r2", "runners": [{"horse_id": "c", "odds": [{"bookmaker": "PMU", "decimal": "3"}]}]}]
    assert pricelog.snapshot(h.db, cards, "2026-12-16", "night") == 1
    cards[0]["runners"][0]["odds"][0]["decimal"] = "7.0"
    pricelog.snapshot(h.db, cards, "2026-12-16", "night")
    row = h.db.execute("SELECT best, bookie, median, nbk FROM cardpx WHERE horse_id='a' AND at='night'").fetchone()
    assert row == (9.5, "Bet365", 8.75, 2)
    assert "1 runners over 1 days" in pricelog.status(h.db)


def test_save_bsp_every_runner(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    ms = [{"market_id": "1.2", "venue": "Ayr", "start": datetime(2026, 12, 16, 13, 17, tzinfo=timezone.utc),
           "runners": {11: "A", 12: "B"}}]
    assert pricelog.save_bsp(h.db, "2026-12-16", ms, {("1.2", 11): 10.5, ("1.2", 12): 3.2}) == 2
    assert "Betfair SP, every runner: 2 runners over 1 days" in pricelog.status(h.db)
