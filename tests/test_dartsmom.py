import random
import sqlite3
from unittest import mock

from bbbot import dartsbf, dartsstat, dartsmom as M


def _legs_db(boost=0.0, n=1500, seed=1):
    """first-to-6 matches, alternating throw, hold chance 0.62 (+ boost right after a break)."""
    rnd = random.Random(seed)
    db = sqlite3.connect(":memory:")
    dartsstat.ensure(db)
    for i in range(n):
        a = b = 0
        k = 0
        last_winner = None
        rows = []
        while a < 6 and b < 6:
            starter = 1 if k % 2 == 0 else 0
            p_hold = 0.62 + rnd.uniform(-0.1, 0.1) * 0  # same every leg
            if last_winner == starter and k > 0:
                p_hold += boost  # just broke -> momentum
            hold = rnd.random() < p_hold
            winner = starter if hold else 1 - starter
            rows.append((i, 1, k + 1, starter, winner))
            a, b = a + (winner == 1), b + (winner == 0)
            last_winner = winner
            k += 1
        db.executemany("INSERT INTO st_leg (match_id, set_no, leg_no, starter, winner) VALUES (?,?,?,?,?)", rows)
    return db


def _lift(out, label):
    line = next(ln for ln in out.splitlines() if label in ln)
    return float(line.split()[-1].replace("pt", ""))


def test_momentum_detected_only_when_there():
    flat = "\n".join(M.momentum(M.leg_rows(_legs_db(0.0))))
    mom = "\n".join(M.momentum(M.leg_rows(_legs_db(0.15))))
    gap = lambda out: _lift(out, "just won the previous leg") - _lift(out, "control: won the leg 2 back")
    assert abs(gap(flat)) < 3
    assert gap(mom) > 5


def _ip_db(n=2000, seed=3, overreact=0.5):
    """Two players at 50/50 pre-match; in play the true chance moves in steps but the market moves the price
    (1 + overreact) times as far - so whoever just drifted is value."""
    rnd = random.Random(seed)
    db = sqlite3.connect(":memory:")
    dartsbf.ensure(db)
    for i in range(n):
        mid = f"1.{i}"
        p = 0.5
        path0, path1 = [], []
        for minute in range(0, 30):
            step = rnd.choice((-0.15, 0, 0, 0.15)) if 0 < minute < 25 else 0
            p = min(0.9, max(0.1, p + step))
            shown = min(0.95, max(0.05, 0.5 + (p - 0.5) * (1 + overreact)))
            path0.append((mid, 1, minute, round(1 / shown, 2)))
            path1.append((mid, 2, minute, round(1 / (1 - shown), 2)))
        won0 = int(rnd.random() < p)
        db.execute("INSERT INTO dbf VALUES (?,?,?,?,?,?,?,?,?,0)", (mid, f"E{i}", "MATCH_ODDS", "2024-03-01", "", "",
                                                                      "A v B", "Match Odds", "GB"))
        db.executemany("INSERT INTO dbf_run VALUES (?,?,?,0,?,?,'',NULL,?,'',5)",
                       [(mid, 1, "A", won0, 2.0, 2.0), (mid, 2, "B", 1 - won0, 2.0, 2.0)])
        db.executemany("INSERT INTO dbf_ip VALUES (?,?,?,?)", path0 + path1)
    return db


def test_overreaction_detected():
    out = "\n".join(M.swings(M.paths(_ip_db())))
    line = next(ln for ln in out.splitlines() if "back the one who drifted: all" in ln)
    assert float(line.split("A/E")[1].split()[0]) > 1.05
    assert "Markets with a usable in-play path: 2000" in out


def test_cli():
    import bbbot.__main__ as m
    called = []
    with mock.patch.object(m, "Config"), mock.patch.object(m, "cmd_dartsmom", lambda c: called.append(c)):
        m.main(["dartsmom"])
    assert called
