import random
import sqlite3
from unittest import mock

from bbbot import dartsbf, dartshcap as C


def test_score_probs():
    d = C.score_probs(0.7, 6)
    assert abs(sum(d.values()) - 1) < 1e-9
    assert abs(sum(p for k, p in d.items() if k > 0) - 0.7) < 1e-6
    assert abs(C.cover(d, -0.5, True) - 0.7) < 1e-6           # fav -0.5 = fav wins
    assert abs(C.cover(d, 0.5, False) - 0.3) < 1e-6           # dog +0.5 = dog wins
    assert abs(C.cover(d, 2.5, False) + C.cover(d, -2.5, True) - 1) < 1e-9


def _db(n=1500, tight=0.6, seed=4):
    """first-to-6 matches; real scores TIGHTER than independent legs (leg chance pulled toward 50/50 by `tight`),
    while Betfair prices handicaps off the independent-legs maths -> the underdog + legs is value."""
    rnd = random.Random(seed)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    for i in range(n):
        day = f"{2019 + i * 7 // n}-{1 + i % 12:02d}-{1 + i % 28:02d}"
        p = rnd.uniform(0.5, 0.85)
        q = C.leg_prob(p, 6)
        q_real = 0.5 + (q - 0.5) * tight
        a = b = 0
        while a < 6 and b < 6:
            if rnd.random() < q_real:
                a += 1
            else:
                b += 1
        fav, dog = "Fav Player", "Dog Player"
        ev = f"E{i}"
        for mid, mt, name in ((f"1.{i}", "MATCH_ODDS", "Match Odds"), (f"2.{i}", "HANDICAP", "Handicap"),
                              (f"3.{i}", "CORRECT_SCORE", "Correct Score")):
            db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (mid, ev, mt, day, "", "", f"{fav} v {dog}",
                                                                      name, "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"1.{i}", 1, fav, int(a == 6), 1 / p, 1 / p), (f"1.{i}", 2, dog, int(b == 6), 1 / (1 - p),
                                                                         1 / (1 - p))])
        d = C.score_probs(p, 6)
        margin = a - b
        for x in range(-5, 6):
            line = x + 0.5
            for sel, name, side in ((1, fav, True), (2, dog, False)):
                pc = C.cover(d, line, side)
                won = int(((margin if side else -margin) + line) > 0)
                price = round(1 / pc, 2) if 0.07 < pc < 0.99 else None
                db.execute("INSERT INTO dbf_run VALUES (?,?,?,?,?,?,'',NULL,?,'',5)",
                           (f"2.{i}", sel, name, line, won, price, price))
        k = 0
        for w, l, who, mg in [(6, x, fav, 6 - x) for x in range(6)] + [(6, x, dog, -(6 - x)) for x in range(6)]:
            k += 1
            won = int(mg == margin)
            pc = d[mg]
            db.execute("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       (f"3.{i}", k, f"{who} {w}-{l}", won, round(1 / pc, 2), round(1 / pc, 2)))
    return db


def _ae(out, label):
    line = next(ln for ln in out.splitlines() if label in ln)
    return float(line.split("A/E")[1].split()[0])


def test_finds_tighter_scores():
    out = C.run(_db())
    assert "events: 1500" in out and "first to 6 (1500)" in out
    assert _ae(out, "underdog gets legs, main lines 1.5-3") > _ae(out, "favourite gives legs, main lines 1.5-3")
    assert _ae(out, "CS favourite wins by 1") > 1.1 and _ae(out, "CS favourite wins by 4+") < 0.9
    assert _ae(out, "HC learnt dog edge 1.05") > 1.05


def test_sets_and_bad_dropped_and_cli():
    db = _db(n=200)
    db.execute("INSERT INTO dbf VALUES ('9.0','E0','HANDICAP','2019-01-01','','','x','Set Handicap','GB',0)")
    rows, bad = C.events(db)
    assert all(m["event"] != "E0" for m in rows) and len(rows) == 199
    db.execute("UPDATE dbf_run SET won = 1 - won WHERE market_id = '2.5' AND hc = 0.5")
    rows, bad = C.events(db)
    assert bad == 1 and not next(m for m in rows if m["event"] == "E5")["hc"]
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartshcap", lambda c: called.append(c)):
        m.main(["dartshcap"])
    assert called


def test_set_probs():
    for p, n in ((0.6, 3), (0.8, 4), (0.95, 7)):
        d = C.set_probs(p, n)
        assert abs(sum(d.values()) - 1) < 1e-9
        assert abs(sum(v for k, v in d.items() if k > 0) - p) < 1e-6
        assert set(d) == set(range(-n, 0)) | set(range(1, n + 1))


def _sets_db(n=300, seed=8):
    """Worlds-style matches, first to 3 or 4 sets, simulated leg by leg; set handicap priced off the maths."""
    rnd = random.Random(seed)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    for i in range(n):
        day = f"{2021 + i * 5 // n}-12-{10 + i % 20:02d}"
        p, ns = rnd.uniform(0.55, 0.9), 3 + i % 2
        lo, hi = 0.5, 0.999
        for _ in range(60):
            mid = (lo + hi) / 2
            if C._first_to(C._first_to(mid, 3), ns) < p:
                lo = mid
            else:
                hi = mid
        q = (lo + hi) / 2
        a = b = 0
        while a < ns and b < ns:
            la = lb = 0
            while la < 3 and lb < 3:
                if rnd.random() < q:
                    la += 1
                else:
                    lb += 1
            a, b = a + (la == 3), b + (lb == 3)
        fav, dog, ev = "Fav Player", "Dog Player", f"S{i}"
        for mid, mt, name in ((f"1.{i}", "MATCH_ODDS", "Match Odds"), (f"2.{i}", "HANDICAP", "Set Handicap"),
                              (f"3.{i}", "CORRECT_SCORE", "Correct Score")):
            db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (mid, ev, mt, day, "", "", f"{fav} v {dog}",
                                                                      name, "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"1.{i}", 1, fav, int(a == ns), 1 / p, 1 / p),
                        (f"1.{i}", 2, dog, int(b == ns), 1 / (1 - p), 1 / (1 - p))])
        d, margin = C.set_probs(p, ns), a - b
        for x in range(-ns, ns):
            line = x + 0.5
            for sel, name, side in ((1, fav, True), (2, dog, False)):
                pc = C.cover(d, line, side)
                won = int(((margin if side else -margin) + line) > 0)
                price = round(0.97 / pc, 2) if 0.07 < pc < 0.99 else None  # a little margin
                db.execute("INSERT INTO dbf_run VALUES (?,?,?,?,?,?,'',NULL,?,'',5)",
                           (f"2.{i}", sel, name, line, won, price, price))
        k = 0
        for w, l, who in [(ns, x, fav) for x in range(ns)] + [(ns, x, dog) for x in range(ns)]:
            k += 1
            won = int((who == fav and margin == w - l) or (who == dog and margin == -(w - l)))
            db.execute("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       (f"3.{i}", k, f"{who} {w}-{l}", won, 5.0, 5.0))
    return db


def test_sets_backtest():
    db = _sets_db()
    rows, stats = C.set_events(db)
    assert len(rows) == 300 and stats["with set handicap"] == 300
    out = C.run(db)
    assert "SET SCORE SPREAD" in out and "first to 3 sets (150)" in out and "first to 4 sets (150)" in out
    # spread: model and real agree (simulated from the same maths)
    line = next(ln for ln in out.split("SET SCORE SPREAD")[1].splitlines() if ln.strip().startswith("fav 1.3-1.6"))
    pred, real = [int(x.rstrip("%")) for x in line.split()[3:6:2]]
    assert abs(pred - real) <= 12
    assert "favourite gives sets, main lines 1.5-3" in out
    assert "SET HANDICAP - MODEL" in out  # fake prices carry a 3% margin -> rightly no model bets
