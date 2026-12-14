import math
import random
import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsstat, dartsworlds as W


def _db(seed=7):
    """6 Worlds editions; a few 'Ally Pally specialists' win far more than their price says, every edition."""
    rnd = random.Random(seed)
    names = [f"Player {chr(65 + i)}" for i in range(26)]
    skill = {n: rnd.gauss(0, 1) for n in names}
    special = set(names[:6])
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsstat.ensure(db)
    k = 0
    for ed in range(2020, 2026):
        days = [f"{ed - 1}-12-{d:02d}" for d in range(15, 23)] + [f"{ed - 1}-12-{d:02d}" for d in range(27, 31)]
        for day in days:
            for _ in range(8):
                a, b = rnd.sample(names, 2)
                p = 1 / (1 + math.exp(-(skill[a] - skill[b])))  # market ignores 'special'
                tp = 1 / (1 + math.exp(-(skill[a] - skill[b] + 0.9 * ((a in special) - (b in special)))))
                win_a = rnd.random() < tp
                db.execute("INSERT INTO st_match (match_id, league, season, day, home, away, score_h, score_a, avg_h,"
                           " avg_a) VALUES (?,?,?,?,?,?,?,?,?,?)",
                           (k, "PDC World Darts Championship", str(ed), day, a, b, 3 if win_a else 1,
                            1 if win_a else 3, 95 + (3 if a in special else 0), 95 + (3 if b in special else 0)))
                db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"1.{k}", f"E{k}", "MATCH_ODDS", day, "",
                                                                              "", f"{a} v {b}", "Match Odds", "GB"))
                db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                               [(f"1.{k}", 1, a, int(win_a), round(1 / p, 2), round(1 / p, 2)),
                                (f"1.{k}", 2, b, int(not win_a), round(1 / (1 - p), 2), round(1 / (1 - p), 2))])
                k += 1
        for d in range(1, 30):  # floor matches between Worlds: specialists average normally there
            a, b = rnd.sample(names, 2)
            db.execute("INSERT INTO st_match (match_id, league, season, day, home, away, score_h, score_a, avg_h, "
                       "avg_a) VALUES (?,?,?,?,?,?,6,4,95,95)", (k, "Players Championships", str(ed),
                                                                 f"{ed}-05-{d:02d}", a, b))
            k += 1
    return db


def test_specialists_found():
    out = W.run(_db())
    line = next(ln for ln in out.splitlines() if "beat his price at earlier Worlds by 10%+" in ln)
    assert float(line.split("A/E")[1].split()[0]) > 1.03  # noisy: ~20 Worlds matches per player per half
    assert "IS 'WORLDS PLAYER' A REAL THING?" in out
    av = next(ln for ln in out.splitlines() if "averages 2+ higher at the Worlds" in ln)
    assert float(av.split("A/E")[1].split()[0]) > 1.1
    assert "CHRISTMAS BREAK" in out and "6. WORLDS SIDE MARKETS" in out


def test_edition_and_cli():
    assert W.edition("2025-12-15") == 2026 and W.edition("2026-01-03") == 2026 and W.edition("2026-06-01") == 2026
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsworlds", lambda c: called.append(c)):
        m.main(["dartsworlds"])
    assert called
