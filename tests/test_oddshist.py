from datetime import datetime, timezone

from bbbot.oddshist import first_show, price_at

ODDS = [
    {"bookmaker": "A", "history": [
        {"changed_at": "2026-12-07T12:48:00+00:00", "decimal": "1.36"},
        {"changed_at": "2026-12-07T09:03:00+00:00", "decimal": "1.4"},
        {"changed_at": "2026-12-06T18:02:00+00:00", "decimal": "1.5"},
        {"changed_at": "2026-12-06T00:00:00+00:00", "decimal": "SP"}]},
    {"bookmaker": "B", "history": [
        {"changed_at": "2026-12-07T09:30:00+00:00", "decimal": "1.45"},
        {"changed_at": "2026-12-06T19:00:00+00:00", "decimal": "1.44"}]},
]


def test_price_at_and_first_show():
    assert price_at(ODDS, datetime(2026, 12, 7, 10, tzinfo=timezone.utc)) == 1.45
    assert price_at(ODDS, datetime(2026, 12, 7, 13, tzinfo=timezone.utc)) == 1.45
    assert price_at(ODDS, datetime(2026, 12, 6, 18, 30, tzinfo=timezone.utc)) == 1.5
    assert first_show(ODDS)[0] == 1.5


def test_exchanges_left_out_of_best_bookie_price():
    from bbbot.history import bookie_prices
    from bbbot.oddshist import first_show

    odds = [{"bookmaker": "Matchbook", "history": [{"decimal": "70", "changed_at": "2026-01-01T18:00:00+00:00"}]},
            {"bookmaker": "Betfair Exchange", "history": [{"decimal": "60", "changed_at": "2026-01-01T18:00:00+00:00"}]},
            {"bookmaker": "William Hill", "history": [{"decimal": "41", "changed_at": "2026-01-01T18:05:00+00:00"}]}]
    assert first_show(odds)[0] == 41.0
    card = [{"bookmaker": "Smarkets", "decimal": "26"}, {"bookmaker": "Bet365", "decimal": "18.5"}]
    assert max(bookie_prices(card)) == (18.5, "Bet365")


def test_avg_price_and_gap_test(monkeypatch):
    import json
    import sqlite3
    import zlib
    from types import SimpleNamespace

    import numpy as np

    from bbbot import oddshist, steam

    def bk(name, *hs):
        return {"bookmaker": name, "history": [{"decimal": str(p), "changed_at": t} for t, p in hs]}
    early, late = "2025-06-01T09:00:00+00:00", "2025-06-01T13:45:00+00:00"
    odds = [bk(f"B{i}", (late, 50), (early, 4 + i)) for i in range(5)] + [bk("Betfair Exchange", (early, 99))]
    when = datetime(2025, 6, 1, 13, 30, tzinfo=timezone.utc)
    assert oddshist.avg_price_at(odds, when) == 6.0  # later prices and the exchange are left out
    assert oddshist.avg_price_at(odds[:4], when) is None

    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE runs (race_id, horse_id, horse)")
    db.execute("CREATE TABLE races2 (race_id, off, date, course, type)")
    oddshist._ensure(db)
    blob = zlib.compress(json.dumps(odds).encode())
    k = 400
    for i in range(k):
        db.execute("INSERT INTO runs VALUES (?,?,?)", (f"r{i}", f"h{i}", f"n{i}"))
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,?)",
                   (f"r{i}", "2025-06-01T13:30:00+00:00", "2025-06-01", f"c{i % 9}", "Hurdle"))
        db.execute("INSERT INTO odds_raw VALUES (?,?,?,?)", (f"r{i}", f"h{i}", "heldup", blob))
    big = np.arange(k) % 2 == 0
    p = np.where(big, 9.0, 6.0)
    o = {"won": big & (np.arange(k) % 4 == 0), "day": np.full(k, 20250601), "p30": p, "bsp": p, "sp": np.full(k, 6.0), "mkt": np.arange(k),
         "name": np.array([f"n{i}" for i in range(k)])}
    monkeypatch.setattr(steam, "load", lambda *a, **kw: o)
    txt = oddshist.avggap_test(SimpleNamespace(db=db), {f"h{i}": f"n{i}" for i in range(k)})
    j = txt.split("JUDGED")[1].split("---")[0]
    assert "cross-check" in j and "ROI +" in j and "ROI -" not in j  # the planted winners are the 50%-bigger ones
    assert "exchange 0-10% bigger" in txt and "20-30% bigger" not in txt
