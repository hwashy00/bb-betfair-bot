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


def test_one_close_outsider(monkeypatch):
    import sqlite3
    from types import SimpleNamespace

    import numpy as np

    from bbbot import oddshist, steam
    #        fav  close  the rest        two close: no pick     close one too short: no pick
    bsp = np.array([3.0, 11, 13, 15, 26, 3.0, 11, 11, 15, 26, 28, 3.0, 13, 15, 26, 30])
    sp = np.array([2.9, 10.5, 10, 11, 17, 2.9, 10.5, 10.5, 11, 17, 18, 2.9, 10, 11, 17, 20])
    mkt = np.array(["a"] * 5 + ["b"] * 6 + ["c"] * 5)
    pick, peers = oddshist.oneclose_mask(mkt, bsp, sp, np.ones(16, bool))
    assert list(np.flatnonzero(pick)) == [1] and list(np.flatnonzero(peers)) == [2, 3]
    ok = np.ones(16, bool)
    ok[4] = False  # a runner with a price missing: the race is left out
    assert not oddshist.oneclose_mask(mkt, bsp, sp, ok)[0].any()

    k = 200
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE runs (race_id, horse_id, horse)")
    db.execute("CREATE TABLE races2 (race_id, off, date, course, type)")
    for r in range(k):
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,?)", (f"r{r}", "", "2025-06-01", f"c{r % 9}", "Hurdle"))
        for j in range(5):
            db.execute("INSERT INTO runs VALUES (?,?,?)", (f"r{r}", f"h{r}_{j}", f"n{r}_{j}"))
    won = np.array([(j == 1) if r % 4 == 0 else (j == 0) for r in range(k) for j in range(5)])
    b5 = np.tile(bsp[:5], k)
    o = {"won": won, "day": np.full(5 * k, 20250601), "p30": b5, "bsp": b5, "sp": np.tile(sp[:5], k),
         "mkt": np.repeat(np.arange(k), 5), "name": np.array([f"n{r}_{j}" for r in range(k) for j in range(5)])}
    monkeypatch.setattr(steam, "load", lambda *a, **kw: o)
    txt = oddshist.oneclose_test(SimpleNamespace(db=db),
                                 {f"h{r}_{j}": f"n{r}_{j}" for r in range(k) for j in range(5)})
    j = txt.split("JUDGED")[1].split("reference")[0]
    assert "50 winners, 18 expected" in j and "ROI +" in j
    five = oddshist.oneclose_test(SimpleNamespace(db=db),
                                  {f"h{r}_{j}": f"n{r}_{j}" for r in range(k) for j in range(5)}, five=True)
    assert "50 winners" in five.split("JUDGED")[1].split("compare")[0]  # 11 v 10.5 is within 5%
    assert "(the rest of the same picks): none" in five


def test_rule_a_close_to_bookies(monkeypatch):
    import sqlite3
    from types import SimpleNamespace

    import numpy as np

    from bbbot import oddshist, steam
    k = 800
    i = np.arange(k)
    steamer, near = i % 2 == 0, i % 4 < 2
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE runs (race_id, horse_id, horse)")
    db.execute("CREATE TABLE races2 (race_id, off, date, course, type)")
    for j in range(k):
        db.execute("INSERT INTO races2 VALUES (?,?,?,?,?)", (f"r{j}", "", "2025-06-01", f"c{j // 4 % 9}", "Hurdle"))
        db.execute("INSERT INTO runs VALUES (?,?,?)", (f"r{j}", f"h{j}", f"n{j}"))
    o = {"won": steamer & near & (i % 8 < 4), "day": np.full(k, 20250601), "p30": np.full(k, 6.0),
         "p60": np.where(steamer, 8.0, 6.0), "bsp": np.full(k, 5.5), "sp": np.where(near, 5.0, 4.0), "mkt": i,
         "kind": np.full(k, "Hurdle handicap IRE"), "name": np.array([f"n{j}" for j in range(k)])}
    monkeypatch.setattr(steam, "load", lambda *a, **kw: o)
    txt = oddshist.rule_close_test(SimpleNamespace(db=db), {f"h{j}": f"n{j}" for j in range(k)})
    j = txt.split("JUDGED")[1].split("compare")[0]
    assert "100 winners, 36 expected" in j and "ROI +" in j and "ROI -" not in j
    assert "· 0 winners" in txt.split("compare")[1].split("reference")[0]
