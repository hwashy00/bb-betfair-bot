import sqlite3
import sys
from datetime import date, datetime, timezone
from unittest import mock

from bbbot import dartsstat, dartssheet as S


def _db():
    db = sqlite3.connect(":memory:")
    dartsstat.ensure(db)
    rows = []
    k = 0
    # earlier Worlds: Shrinker averages 88 there, 96 elsewhere; Steady 95 / 95
    for ed_day in ("2024-12-20", "2025-12-20"):
        for _ in range(3):
            rows.append((k, "PDC World Darts Championship", ed_day, "Sam Shrinker", "Other Guy", 88, 90))
            k += 1
            rows.append((k, "PDC World Darts Championship", ed_day, "Ted Steady", "Other Guy", 95, 90))
            k += 1
    for d in range(1, 28):
        rows.append((k, "Players Championships", f"2026-03-{d:02d}", "Sam Shrinker", "Ted Steady", 96, 95))
        k += 1
        rows.append((k, "European Darts Open", f"2026-04-{d:02d}", "Sam Shrinker", "Ted Steady", 97, 95))
        k += 1
    db.executemany("INSERT INTO st_match (match_id, league, day, home, away, avg_h, avg_a) VALUES (?,?,?,?,?,?,?)",
                   rows)
    return db


class Model:
    def player(self, n):
        return {"fin": 0.0, "trend": 0.0, "n": 50}

    def chance(self, l0, l1, p0, p1):
        return 0.45  # market says ~0.40 for Shrinker -> value on him


def test_state_and_sheet():
    ws = S.worlds_state(_db(), today=date(2026, 12, 14))
    sh = ws["sam shrinker"]
    assert sh["worlds_n"] == 6 and sh["worlds_avg"] == 88 and sh["other_avg"] > 95
    assert ws["ted steady"]["worlds_avg"] == 95
    mk = [{"market_id": "1.1", "event": "Sam Shrinker v Ted Steady", "event_id": "E1",
           "competition": "PDC World Championship", "start": datetime(2026, 12, 15, 13, 10, tzinfo=timezone.utc),
           "runners": [(1, "Sam Shrinker"), (2, "Ted Steady")]},
          {"market_id": "1.2", "event": "In Play v Already", "event_id": "E2", "competition": "PDC World Championship",
           "start": None, "runners": [(3, "In Play"), (4, "Already")]}]
    books = {"1.1": {"status": "OPEN", "inplay": False, "runners": {
                 1: {"back": 2.5, "size": 40.0, "ltp": 2.5}, 2: {"back": 1.66, "size": 90.0, "ltp": 1.66}}},
             "1.2": {"status": "OPEN", "inplay": True, "runners": {}}}
    m180 = {"E1": [("Total 180s", [("Under 5.5", 3.5, 5), ("Over 5.5", 1.02, 9), ("Over 6.5", 1.9, 10),
                                   ("Under 6.5", 1.95, 12), ("Under 8.5", 2.6, 4), ("Over 8.5", 1.5, 4)]),
                    ("Most 180s, Highest Checkout and Win Match", [("Sam Shrinker", 1.01, 2)])]}
    parts = S.sheet(mk, books, Model(), {}, ws, m180, {"E1": {"n": 3, "sets": True}},
                    now=datetime(2026, 12, 14, 21, tzinfo=timezone.utc))
    txt = "\n".join(parts)
    assert "1 matches not yet started" in txt and "In Play v Already" not in txt
    assert "first to 3 sets" in txt and "Sam Shrinker shrinks at the Worlds" in txt
    assert "model value: Sam Shrinker @ 2.50" in txt
    assert "Total 180s main line 6.5: Under 1.95 · Over 1.90" in txt and "lean UNDER 6.5 @ 1.95" in txt
    assert "Under 5.5" not in txt and "Highest Checkout and Win Match" not in txt


def test_cli_sheet():
    import bbbot.__main__ as m
    with mock.patch.object(m, "Config"), mock.patch.object(m, "_bf"), mock.patch("bbbot.darts.connect"), \
            mock.patch("bbbot.darts.db_file"), mock.patch("bbbot.notify.Notifier"), \
            mock.patch("bbbot.dartssheet.send_sheet", return_value="📋 sheet") as ss, \
            mock.patch("bbbot.dartslive.Model"), \
            mock.patch("bbbot.dartsside.snapshot", return_value="🧮 MATCH BREAKDOWN") as snap, \
            mock.patch.object(sys, "argv", ["x", "dartslive", "--sheet"]):
        m.main(["dartslive", "--sheet"])
    assert snap.called and snap.call_args.kwargs["hours"] == 36 and not ss.called  # the sheet is the breakdown now
    with mock.patch.object(m, "Config"), mock.patch.object(m, "_bf"), mock.patch("bbbot.darts.connect"), \
            mock.patch("bbbot.darts.db_file"), mock.patch("bbbot.notify.Notifier"), \
            mock.patch("bbbot.dartssheet.send_sheet", return_value="📋 sheet") as ss, \
            mock.patch.object(sys, "argv", ["x", "dartslive", "--sheet", "--old"]):
        m.main(["dartslive", "--sheet"])
    assert ss.called


def test_norm_drops_country_tag():
    from bbbot.dartself import norm
    assert norm("Michael Smith-ENG") == "michael smith" and norm("Adam Smith-Neale") == "adam smith neale"
