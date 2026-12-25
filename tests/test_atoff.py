import sqlite3

import numpy as np

from bbbot import atoff, ownlive, ownsp, steam
from tests.test_ownsp import _files


def _day(right, seed=2, races=3000):
    """8-runner races. right=True: our price is the true one and SP is off; False: SP is the true one."""
    r = np.random.default_rng(seed)
    race = np.repeat(np.arange(races), 8)
    ours = ownsp.share(r.normal(0, 0.6, races * 8), race)
    mkt = ownsp.share(np.log(ours) + r.normal(0, 0.3, races * 8), race)
    true = ours if right else mkt
    won = np.zeros(races * 8, bool)
    for k in range(races):
        won[k * 8 + r.choice(8, p=true[k * 8:k * 8 + 8])] = True
    course = np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Perth", "Ludlow"], object)[race % 6]
    return 1 / ours, 1 / mkt, won, race.astype(str), course


def test_only_passes_when_we_know_more_than_sp():
    good, bad = (atoff.report(*_day(x), 2025) for x in (True, False))
    assert "JUDGED: PASSED" in good and "JUDGED: FAILED" in bad, good + bad
    assert np.allclose(atoff.profit(np.array([5.0, 5.0]), np.array([True, False])), [3.92, -1.0])


def test_massive_drifts_and_big_prices_are_not_bets():
    sp, bsp = np.array([4.0, 4.0, 4.0, 20.0, 4.0] * 40), np.array([4.8, 6.4, 4.2, 23.0, 3.0] * 40)
    t = atoff.report(sp, bsp, np.zeros(200, bool), np.arange(200).astype(str), np.array(["Ayr", "Taunton"] * 100, object), 2025)
    j = t.split("JUDGED: SP")[1].split("TO LOOK")[0]
    assert "both -100.0%" in j and "0 won v 8.3 expected" in j and "TOO FEW TO JUDGE" in t      # only the 4.0 -> 4.8s


def test_run_uses_rule_l_as_saved_and_opens_2026_once(tmp_path, monkeypatch):
    f, h = _files(tmp_path)
    for y in (2025, 2026):
        for k in range(20):
            rid, d = f"{y}_{k}", f"{y}-05-{k + 1:02d}"
            h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap) VALUES (?,?,?,'Hurdle','GB',1)", (rid, d, d))
            for j in range(4):
                h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, f"h{j}", j + 1))
                f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp) VALUES (?,?,?,'Ayr','H',1,?)", (rid, f"h{j}", d, 0 if k == 0 and j == 0 else 5))
    f.commit()
    h.commit()
    monkeypatch.setattr(ownlive, "model", lambda *_a: "rule L")
    monkeypatch.setattr(ownsp, "apply", lambda m, d: np.full(len(d["race"]), 4.0) if m == "rule L" else None)
    p = str(tmp_path / "history.sqlite")
    t = atoff.run(p, tmp_path)
    assert "2025, 19 races, 76 horses" in t and "19 won v 15.2 expected" in t and "lock" not in t      # the race with an SP missing is left out
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in atoff.run(p, tmp_path) and "ALREADY OPENED" in atoff.run(p, tmp_path)
