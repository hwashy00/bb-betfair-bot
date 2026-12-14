import math
import random
import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsstat, dartsleg as L, dartssim as S


def _db(n=2600, seed=5):
    """24 players with a true average; each leg: thrower holds with logistic(0.5 + 0.3 x avg gap/5). Statorium
    has averages for every match and legs for 2026. Betfair prices the match a bit too flat (market thinks
    holds depend on the average gap only half as much) -> our model should beat it."""
    rnd = random.Random(seed)
    true = {f"Player {chr(65 + i)}": rnd.uniform(86, 100) for i in range(24)}
    names = list(true)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsstat.ensure(db)
    hold = lambda t, r, k=0.3: 1 / (1 + math.exp(-(0.5 + k * (t - r) / 5)))
    for i in range(n):
        a, b = rnd.sample(names, 2)
        day = f"{2019 + i * 8 // n}-{1 + (i // 25) % 12:02d}-{1 + i % 28:02d}"
        league = "Players Championships" if i % 2 else "European Darts Open"
        hA, hB = hold(true[a], true[b]), hold(true[b], true[a])
        a_first = rnd.random() < 0.5
        x = y = k = 0
        legs = []
        while x < 6 and y < 6:
            a_thr = (k % 2 == 0) == a_first
            won_a = rnd.random() < (hA if a_thr else 1 - hB)
            legs.append((i, 1, k + 1, 1 if a_thr else 0, 1 if won_a else 0))
            x, y, k = x + won_a, y + (not won_a), k + 1
        db.execute("INSERT INTO st_match (match_id, league, season, day, home, away, score_h, score_a, avg_h, avg_a)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?)", (i, league, day[:4], day, a, b, x, y,
                                                    true[a] + rnd.gauss(0, 3), true[b] + rnd.gauss(0, 3)))
        if day >= "2026":
            db.executemany("INSERT INTO st_leg (match_id, set_no, leg_no, starter, winner) VALUES (?,?,?,?,?)", legs)
        p_mkt = S.p_win(S.legs_match(hold(true[a], true[b], 0.15), hold(true[b], true[a], 0.15), 6))
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"1.{i}", f"E{i}", "MATCH_ODDS", day, "", "",
                                                                      f"{a} v {b}", "Match Odds", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"1.{i}", 1, a, int(x == 6), round(1 / p_mkt, 2), round(1 / p_mkt, 2)),
                        (f"1.{i}", 2, b, int(y == 6), round(1 / (1 - p_mkt), 2), round(1 / (1 - p_mkt), 2))])
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"3.{i}", f"E{i}", "CORRECT_SCORE", day, "", "",
                                                                      f"{a} v {b}", "Correct Score", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"3.{i}", j, f"{who} 6-{l}", int((who == a and x == 6 and y == l) or
                                                          (who == b and y == 6 and x == l)), 9.0, 9.0)
                        for j, (who, l) in enumerate([(a, l) for l in range(6)] + [(b, l) for l in range(6)])])
    return db


def test_leg_model_and_backtest():
    db = _db()
    st = L._st(db)
    rows = L.leg_rows(st, L._legs(db))
    w, n = L.fit_legs(rows)
    assert n > 1000 and 0.3 < w[0] < 0.7 and 0.15 < w[1] < 0.45  # recovers 0.5 and 0.3 (ratings are noisy)
    out = L.run(db)
    assert "1. LEG MODEL" in out and "2. MATCH ODDS" in out and "FORMAT TEST" in out and "4. FATIGUE" in out
    line = next(ln for ln in out.splitlines() if ln.strip().startswith("all "))
    ours, mk = (float(v) for v in line.split()[2:4])
    assert ours < mk  # our leg model beats the too-flat market


def test_tier_and_format():
    assert L.tier_of("Players Championships") == "floor (Players Ch.)"
    assert L.tier_of("PDC World Darts Championship") == "TV major"
    assert L.tier_of("Czech Darts Open") == "Euro Tour" and L.tier_of(None) == "unknown"
    assert L.fmt_group(6, False) == "first to 4-6" and L.fmt_group(4, True) == "sets"
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsleg", lambda c: called.append(c)):
        m.main(["dartsleg"])
    assert called
