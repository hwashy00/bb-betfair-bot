import random
import sqlite3
from unittest import mock

from bbbot import dartsbf, darts180 as X, dartsstat


def test_maths():
    q = X.leg_prob(0.5, 6)
    assert abs(q - 0.5) < 1e-6
    assert 9.0 < X.expected_legs(0.5, 6) < 10.0 and X.expected_legs(0.9, 6) < X.expected_legs(0.5, 6)
    a, t, b = X.most(4.0, 4.0)
    assert abs(a - b) < 1e-9 and abs(a + t + b - 1) < 1e-9
    assert abs(X.p_over(5.0, 4.5) - (1 - sum(X._pmf(5.0)[:5]))) < 1e-12


def _db(n=600, seed=2):
    rnd = random.Random(seed)
    rates = {f"Player {chr(65 + i)}": rnd.uniform(0.1, 0.45) for i in range(20)}
    names = list(rates)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsstat.ensure(db)
    for i in range(n):
        a, b = rnd.sample(names, 2)
        day = f"{2019 + i * 7 // n}-{1 + i % 12:02d}-{1 + i % 28:02d}"
        legs = 10
        ca = sum(rnd.random() < rates[a] for _ in range(legs))
        cb = sum(rnd.random() < rates[b] for _ in range(legs))
        db.execute("INSERT INTO st_match (match_id, day, home, away, s180_h, s180_a, score_h, score_a, legs) "
                   "VALUES (?,?,?,?,?,?,6,4,10)", (i, day, a, b, ca, cb))
        ev = f"E{i}"
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"1.{i}", ev, "MATCH_ODDS", day, "", "", f"{a} v {b}",
                                                                      "Match Odds", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"1.{i}", 1, a, 1, 2.0, 2.0), (f"1.{i}", 2, b, 0, 2.0, 2.0)])
        # market prices 'most 180s' as if both players were equal: the model should find value
        win = "a" if ca > cb else "b" if cb > ca else "t"
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"2.{i}", ev, "MOST_180S", day, "", "",
                                                                      f"{a} v {b}", "Most 180s", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"2.{i}", 1, a, int(win == "a"), 2.4, 2.4), (f"2.{i}", 2, b, int(win == "b"), 2.4, 2.4),
                        (f"2.{i}", 3, "Tie", int(win == "t"), 6.0, 6.0)])
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"3.{i}", ev, "TOTAL_180S", day, "", "",
                                                                      f"{a} v {b}", "Total 180s", "GB"))
        tot = ca + cb
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,?,?,?,'',NULL,?,'',5)",
                       [(f"3.{i}", 1, "Over 5.5", 5.5, int(tot > 5.5), 1.9, 1.9),
                        (f"3.{i}", 2, "Under 5.5", 5.5, int(tot < 5.5), 1.9, 1.9)])
    return db


def test_report():
    out = X.run(_db())
    assert "most-180s market: 600" in out and "PLAIN MARKET CHECKS" in out and "total 180s: every UNDER" in out
    line = next(ln for ln in out.splitlines() if "most 180s  edge 1.10" in ln)
    assert float(line.split("A/E")[1].split()[0]) > 1.05  # finds value the 'equal players' market misses


def test_empty_and_cli():
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    assert "No 180s markets" in X.run(db)
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_darts180", lambda c: called.append(c)):
        m.main(["darts180"])
    assert called


def test_void_markets_dropped():
    db = _db(n=60)
    # void every total-180s market (all runners lost) and one most-180s market (no winner)
    db.execute("UPDATE dbf_run SET won=0 WHERE market_id LIKE '3.%'")
    db.execute("UPDATE dbf_run SET won=0 WHERE market_id='2.0'")
    rows = X.matches_with_markets(db)
    assert all(not m["total"] for m in rows)
    assert sum(1 for m in rows if m["most"]) == 59
    out = X.run(db)
    assert "main lines 1.5-3" in out


def test_nb_and_actual_total():
    for r in (2, 8, None):
        assert abs(sum(X._nb(6.0, r)) - 1) < 1e-6
        assert abs(sum(k * p for k, p in enumerate(X._nb(6.0, r))) - 6.0) < 1e-3
    a, t, b = X.most_d(3.0, 3.0, 4)
    assert abs(a - b) < 1e-9 and t < X.most(3.0, 3.0)[1]  # more swing -> counts spread out -> fewer ties
    lines = [{"runner": f"Over {x + .5}", "hc": x + .5, "won": int(7 > x + .5)} for x in range(15)]
    assert X.actual_total({"total": lines}) == 7
    assert X.actual_total({"total": [{"runner": "Over 5.5", "hc": 5.5, "won": 1}]}) is None


def _full_db(inflate=1.0, n=900, seed=5):
    """Totals markets with every line 0.5..19.5; Statorium rates inflated by `inflate` v the real 180s."""
    rnd = random.Random(seed)
    rates = {f"Player {chr(65 + i)}": rnd.uniform(0.1, 0.45) for i in range(20)}
    names = list(rates)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsstat.ensure(db)
    for i in range(n):
        a, b = rnd.sample(names, 2)
        day = f"{2019 + i * 7 // n}-{1 + i % 12:02d}-{1 + i % 28:02d}"
        ca = sum(rnd.random() < rates[a] for _ in range(10))
        cb = sum(rnd.random() < rates[b] for _ in range(10))
        # Statorium shows inflated counts (so earlier-day rates run high); Betfair settles on the real ones
        db.execute("INSERT INTO st_match (match_id, day, home, away, s180_h, s180_a, score_h, score_a, legs) "
                   "VALUES (?,?,?,?,?,?,6,4,10)", (i, day, a, b, round(ca * inflate), round(cb * inflate)))
        ev = f"E{i}"
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"1.{i}", ev, "MATCH_ODDS", day, "", "",
                                                                      f"{a} v {b}", "Match Odds", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"1.{i}", 1, a, 1, 2.0, 2.0), (f"1.{i}", 2, b, 0, 2.0, 2.0)])
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"3.{i}", ev, "TOTAL_180S", day, "", "",
                                                                      f"{a} v {b}", "Total 180s", "GB"))
        tot = ca + cb
        for x in range(20):
            ln = x + .5
            db.executemany("INSERT INTO dbf_run VALUES (?,?,?,?,?,?,'',NULL,?,'',5)",
                           [(f"3.{i}", 1, "Over", ln, int(tot > ln), 2.0, 2.0),
                            (f"3.{i}", 2, "Under", ln, int(tot < ln), 2.0, 2.0)])
    return db


def test_calibration_learns_scale():
    from bbbot.dartself import norm
    db = _full_db(inflate=1.3)
    rows = X.matches_with_markets(db)
    att = X.attach_rates(rows, X._st(db))
    usable = [m for m in att if m["first_to"] and min(m["rn"]) >= X.RATE_MIN and None not in m["rate"]]
    cal = X.calibrate(usable)
    assert cal and 0.65 < cal["k"] < 0.85  # model 30% too high -> k about 1/1.3
    out = X.run(db)
    assert "CALIBRATED MODEL" in out and "learnt: scale k" in out and "FIX total main under" in out


def test_player_180s_markets():
    db = _full_db(n=400)
    # single-player '[name] 180s' markets as Betfair has them: '.5 180s or more' ... '9.5 180s or more' (no Under)
    rows = db.execute("SELECT match_id, home, s180_h FROM st_match").fetchall()
    for i, a, ca in rows:
        day = db.execute("SELECT day FROM dbf WHERE market_id=?", (f"1.{i}",)).fetchone()[0]
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"5.{i}", f"E{i}", "P", day, "", "", "x",
                                                                      f"{a} 180s", "GB"))
        void = i == 7 and ca > 0  # a void market: every line lost although he hit 180s
        for x in range(10):
            ln = x + .5
            nm = (f"{ln:g} 180s or more").lstrip("0")
            db.execute("INSERT INTO dbf_run VALUES (?,?,?,?,?,?,'',NULL,?,'',5)",
                       (f"5.{i}", x + 1, nm, -ln, 0 if void else int(ca > ln), 2.0, 2.0))
    # a team market ('Canada 180s') must be ignored, a broken pattern dropped
    db.execute("INSERT INTO dbf VALUES ('6.1','E1','P','2020-01-01','','','x','Canada 180s','GB',0)")
    db.execute("INSERT INTO dbf_run VALUES ('6.1',1,'.5 180s or more',-0.5,1,NULL,'',NULL,2.0,'',5)")
    db.execute("UPDATE dbf_run SET won=1 WHERE market_id='5.3' AND hc=-9.5")
    out = X.run(db)
    zeros = sum(1 for _, _, ca in rows if ca == 0)
    used = int(out.split("single-player markets used: ")[1].split()[0])
    assert 300 < used < 400 and f"confirmed by Statorium: " in out
    sec = out.split("PLAYER 180s markets")[1]
    assert "every OVER" in sec and "no bets" in sec.split("every UNDER")[1].splitlines()[0]
    assert "model expected v actual 180s per player-market" in out
    assert zeros == 0 or "confirmed by Statorium: 0)" not in out
    assert X._is_over(".5 180s or more") and X._is_over("Over 4.5") and not X._is_over("Under 4.5")


def test_cold_spells():
    db = _db(n=900)
    db.execute("UPDATE dbf_run SET pre=2.0 WHERE market_id LIKE '2.%' AND sel=1")  # home = most-180s favourite
    out = X.run(db)
    assert "DO COLD / HOT 180s SPELLS LAST?" in out and "normal 0.85-1.15" in out
    sec = out.split("COLD FAVOURITES")[1]
    n_all = int(sec.split("all: back underdog")[1].split()[0][1:])
    assert n_all > 300 and "fav cold (<0.85): back underdog" in sec
    # steady players (fixed true rate): spells don't last -> 'next match' near normal for every bucket
    for ln in out.split("SPELLS LAST?")[1].splitlines()[2:7]:
        if "next match" in ln:
            assert 0.8 < float(ln.split("next match")[1].split("x")[0]) < 1.2


def test_sets_matches_get_no_legs_format():
    db = _db(n=60)
    # make the last match a Worlds (sets) match: its 3-1 score is SETS, not 'first to 3 legs'
    last = db.execute("SELECT match_id, day, home, away FROM st_match ORDER BY match_id DESC LIMIT 1").fetchone()
    db.execute("UPDATE st_match SET league='PDC World Darts Championship', score_h=3, score_a=1, legs=16 "
               "WHERE match_id=?", (last[0],))
    rows, st = X.prepared(db)
    att = X.attach_rates(rows, st)
    ev = next(m for m in att if set(m["p"]) == {X.norm(last[2]), X.norm(last[3])} and m["day"] == last[1])
    assert ev["sets"] and ev["first_to"] is None
    assert sum(1 for m in att if m["first_to"]) >= 50  # legs matches keep their format
