import random
import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsstat, dartshco as H


def _db(n=1200, seed=3):
    """Players with fixed average / checkout %; the higher checkout goes more often to the lower-average,
    higher-checkout% player, while the HC market prices both players the same."""
    rnd = random.Random(seed)
    players = {f"Player {chr(65 + i)}": (rnd.uniform(85, 100), rnd.uniform(33, 45)) for i in range(16)}
    names = list(players)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsstat.ensure(db)
    for i in range(n):
        a, b = rnd.sample(names, 2)
        day = f"{2019 + i * 7 // n}-{1 + i % 12:02d}-{1 + i % 28:02d}"
        (aa, ca), (ab, cb) = players[a], players[b]
        edge = 0.04 * ((ab - aa) + (ca - cb))
        pa = 1 / (1 + 2.718 ** -edge)
        win_a = rnd.random() < pa
        db.execute("INSERT INTO st_match (match_id, day, home, away, avg_h, avg_a, coacc_h, coacc_a, co100_h, co100_a,"
                   " hco_h, hco_a, score_h, score_a, legs) VALUES (?,?,?,?,?,?,?,?,1,1,?,?,6,4,10)",
                   (i, day, a, b, aa, ab, ca, cb, 120 if win_a else 80, 80 if win_a else 120))
        ev = f"E{i}"
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"1.{i}", ev, "MATCH_ODDS", day, "", "",
                                                                      f"{a} v {b}", "Match Odds", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"1.{i}", 1, a, 1, 2.0, 1.9), (f"1.{i}", 2, b, 0, 2.0, 2.1)])
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"4.{i}", ev, "HIGHEST_CHECKOUT", day, "", "",
                                                                      f"{a} v {b}", "Highest Checkout", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"4.{i}", 1, a, int(win_a), 2.1, 2.1), (f"4.{i}", 2, b, int(not win_a), 2.1, 2.1),
                        (f"4.{i}", 3, "Tie", 0, 15.0, 15.0)])
    # a void market (no winner) must be dropped
    db.execute("UPDATE dbf_run SET won=0 WHERE market_id='4.5'")
    return db


def _ae(out, label):
    line = next(ln for ln in out.splitlines() if label in ln)
    return float(line.split("A/E")[1].split()[0])


def test_rule_and_model_find_it():
    out = H.run(_db())
    assert "settled head-to-head highest checkout market: 1199" in out
    assert _ae(out, "RULE lower avg + higher checkout%") > 1.1
    assert _ae(out, "check lower avg, NOT higher co%") < _ae(out, "RULE lower avg + higher checkout%")
    assert "trained on" in out and _ae(out, "model edge 1.05") > 1.05


def test_names_and_empty():
    assert H.is_hco("Highest Checkout") and not H.is_hco("Most 180s & Highest Checkout")
    assert not H.is_hco("Most 180s, Highest Checkout and Win Match")
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    assert "No highest checkout markets" in H.run(db)
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartshco", lambda c: called.append(c)):
        m.main(["dartshco"])
    assert called
