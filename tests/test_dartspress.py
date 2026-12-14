import random
import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsstat, dartspress as P
from bbbot.dartshcap import _first_to, leg_prob


def _db(n=4000, seed=6):
    """20 players: a scoring level (sets their average and leg chance) and a hidden 'closer' skill that only
    matters in deciding legs. Betfair prices the match off scoring alone."""
    rnd = random.Random(seed)
    players = {f"Player {chr(65 + i)}": (rnd.uniform(88, 100), rnd.choice((0.3, 0.5, 0.7))) for i in range(20)}
    names = list(players)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    dartsstat.ensure(db)
    for i in range(n):
        a, b = rnd.sample(names, 2)
        (la, ca), (lb, cb) = players[a], players[b]
        q = 1 / (1 + 10 ** (-(la - lb) / 25))  # leg chance from scoring
        day = f"{2019 + i * 7 // n}-{1 + (i // 30) % 12:02d}-{1 + i % 28:02d}"
        league = "Players Championships" if i % 3 else "European Tour"
        x = y = 0
        while x < 6 and y < 6:
            if x == 5 and y == 5:
                if rnd.random() < 0.5 + (ca - cb) / 2:
                    x += 1
                else:
                    y += 1
            elif rnd.random() < q:
                x += 1
            else:
                y += 1
        p = _first_to(q, 6)  # market: scoring only, independent legs
        db.execute("INSERT INTO st_match (match_id, league, season, day, home, away, score_h, score_a, avg_h, avg_a)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?)", (i, league, day[:4], day, a, b, x, y,
                                                    la + rnd.gauss(0, 3), lb + rnd.gauss(0, 3)))
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (f"1.{i}", f"E{i}", "MATCH_ODDS", day, "", "",
                                                                      f"{a} v {b}", "Match Odds", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(f"1.{i}", 1, a, int(x == 6), round(1 / p, 2), round(1 / p, 2)),
                        (f"1.{i}", 2, b, int(y == 6), round(1 / (1 - p), 2), round(1 / (1 - p), 2))])
    return db


def test_finds_closers():
    out = P.run(_db())
    sec = out.split("1. UNDER THE COSH")[1]
    rate = lambda lab: float(sec.split(lab)[1].split("won ")[1].split("%")[0])
    assert rate("good closer (over") > rate("poor closer (under") + 10
    line = next(ln for ln in out.splitlines() if "clutch: better closer, close match" in ln)
    assert float(line.split("A/E")[1].split()[0]) > 1.03
    assert "MODEL - market + all four factors" in out and "trained on" in out


def test_helpers_and_cli():
    assert P.is_floor("Players Championships") and not P.is_floor("Players Championship Finals")
    assert P.is_worlds("PDC World Darts Championship") and not P.is_worlds("Women's World Championship")
    assert P.is_sets("PDC World Grand Prix") and P.is_sets("PDC World Masters")
    assert not P.is_sets("German Darts Grand Prix") and not P.is_sets("European Darts Grand Prix")
    assert not P.is_floor("PDC Players Championship Finals") and P.is_floor("Players Championships")
    f = {"worlds_before": {"2025"}}
    assert P._debut(f, {"season": "2025"}) and not P._debut(f, {"season": "2026"})
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartspress", lambda c: called.append(c)):
        m.main(["dartspress"])
    assert called
