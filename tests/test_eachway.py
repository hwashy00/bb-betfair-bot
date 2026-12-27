import sqlite3

import numpy as np

from bbbot import eachway as ew, ownlive, ownsp, steam
from tests.test_forgotten import _world


def test_the_ride():
    run, drop = ew.ride(np.array([-1, -1, 5, -1, -1, -1, 2.0]))
    assert run == 3 and drop == 3
    assert ew.ride(np.array([-1.0, -1.0])) == (2, 2.0)


def _made(chance, n=900):
    r = np.random.default_rng(3)
    bsp = np.full(n, 10.0)
    won = r.random(n) < 0.1
    placed = won | (r.random(n) < (chance - 0.1) / 0.9)
    x = dict(race=np.arange(n).astype(str).astype(object), course=np.array(["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham", "Cork", "Naas"], object)[np.arange(n) % 8],
             day=np.array(["2025-11-01"] * n, object), best=np.full(n, 12.0), bsp=bsp, won=won, placed=placed, field=np.full(n, 9.0), old=np.arange(n) % 3 == 0)
    x["field"][0] = 4
    return x, np.full(n, chance)


def test_each_way_wins_only_when_the_place_half_is_worth_more():
    # 11/1 against a 10.0 SP: the win is worth +20%. Three places at a fifth pay 3.2, so the place half beats that only if it's placed more than 37.5% of the time
    assert "YES - each way is worth more" in ew.report(*_made(0.45), "x")
    t = ew.report(*_made(0.33), "x")
    assert "NO - win only is worth more" in t and "win only +20.0%" in t and "place half +5.6%" in t and "under 5 runners: 1" in t and "nan" not in t


def test_the_whole_run(tmp_path, monkeypatch):
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda m, d: np.full(len(d["race"]), 5.0))
    _world(tmp_path, 0.6)
    p = str(tmp_path / "history.sqlite")
    monkeypatch.setattr(ew, "place_rates", lambda *_a: (lambda b, f: np.minimum(3 / b, 0.9)))
    t = ew.run(p, tmp_path)
    assert "2025 season" in t and "JUDGED:" in t and "nan" not in t and not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in ew.run(p, tmp_path)


def test_place_rates(tmp_path):
    from tests.test_ownsp import _files
    f, h = _files(tmp_path)
    for k in range(400):
        for i in range(8):
            h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (f"r{k}", f"h{i}", i + 1))
            f.execute("INSERT INTO features (race_id, horse_id, date, course, code, hcap, bsp, field) VALUES (?,?,?,'Ayr','H',1,?,8)", (f"r{k}", f"h{i}", "2020-01-01", 3.0 + 3 * i))
    f.commit()
    h.commit()
    at = ew.place_rates(str(tmp_path / "history.sqlite"), tmp_path, "2025-01-01", bands=8)
    got = at(np.array([3.0, 9.0, 12.0, 24.0, 5.0]), np.array([8, 8, 8, 8, 14]))
    assert list(got[:4]) == [1, 1, 0, 0] and np.isnan(got[4])
