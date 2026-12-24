import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import novsp as v
from bbbot import ownsp as o
from tests.test_ownsp import _files


def _race(f, h, rid, d, typ="Hurdle", hcap=0, rtype="maiden", region="GB", runs=(), off=None):
    h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, rtype, course) VALUES (?,?,?,?,?,?,?,'Ayr')", (rid, d, off or d, typ, region, hcap, rtype))
    for hid, pos, sp, rpr in runs:
        h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, sp, rpr, trainer_id, jockey_id) VALUES (?,?,?,0,?,?,'T','J')", (rid, hid, pos, sp, rpr))
        if typ in ("Hurdle", "Chase"):
            f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won) VALUES (?,?,?,?,'Ayr',?,?,8,?,0,0)",
                      (rid, hid, d, off or d, typ[0], hcap, len(runs)))


def test_only_non_handicaps_and_only_what_was_known(tmp_path):
    f, h = _files(tmp_path)
    _race(f, h, "bump", "2024-01-01", "NH Flat", runs=[("x", 1, 3.0, 110)])
    _race(f, h, "flat", "2024-02-01", "Flat", runs=[("x", 5, 9.0, 70)])
    _race(f, h, "nov1", "2024-03-01", runs=[("x", 1, 4.0, 120)])
    _race(f, h, "hcap", "2024-04-01", hcap=1, runs=[("x", 3, 6.0, 130)])
    _race(f, h, "hunt", "2024-05-01", "Chase", rtype="hunters'", runs=[("x", 2, 5.0, 90)])
    _race(f, h, "ire", "2024-05-02", region="IRE", runs=[("x", 2, 5.0, 100)])
    _race(f, h, "nov2", "2024-06-01", rtype="novices'", runs=[("x", 2, 7.0, 150)])
    f.commit()
    h.commit()
    p = str(tmp_path / "history.sqlite")
    d = o.table(p, tmp_path, hcap=0)
    assert list(d["race"]) == ["nov1", "nov2"]
    assert list(o.table(p, tmp_path)["race"]) == ["hcap"]      # rule L's own table hasn't changed
    e = {c: v.extras(p, d, "2026-01-01")[:, k] for k, c in enumerate(v.EXTRA)}
    assert np.isnan(e["last RPR"][0]) and e["last RPR"][1] == 100 and e["best of last 6 RPRs"][1] == 130  # never today's 150
    assert list(e["bumper runs"]) == [1, 1] and list(e["best bumper RPR"]) == [110, 110] and list(e["best recent flat RPR"]) == [70, 70]
    assert list(e["jumps wins"]) == [0, 1] and e["best RPR over today's obstacles"][1] == 130 and list(e["days since any run"]) == [29, 30]
    assert e["race type: maiden"][0] == 1 and e["race type: novices'"][1] == 1 and e["trainer win rate with first-timers"][0] == np.float32(0.1)
    assert np.isclose(e["last SP, any code"][0], np.log(9)) and len(e) == len(v.EXTRA)


def _world(seed, races=2600):
    r = np.random.default_rng(seed)
    n, ids = races * 9, np.repeat(np.arange(races), 9)
    X = np.full((n, len(v.NAMES)), np.nan, np.float32)
    a, g = r.normal(size=n), r.normal(size=n)
    X[:, v.NAMES.index("last RPR")], X[:, v.NAMES.index("trainer win rate")] = a, g
    q = o.share(1.5 * a + 0.8 * g + r.normal(0, 0.3, n), ids)     # odds-on shots and 100/1 rags in the same race
    yr = np.repeat(np.where(np.arange(races) < races * 0.6, 2020, np.where(np.arange(races) < races * 0.75, 2024, 2025)), 9)
    return dict(X=X, ids=ids, year=yr, bsp=1 / q), r


def test_level_from_odds_on_to_20_1():
    d, _r = _world(3)
    assert np.quantile(d["bsp"], 0.02) < 2 and np.quantile(d["bsp"], 0.9) > 80
    m = v.fit(d, 200)
    sp, now = v.apply(json.loads(json.dumps(m)), d), d["year"] == 2025
    assert "last RPR" in " ".join(m["top"][:2])
    for lo, hi in v.BANDS:
        k = now & (sp >= lo) & (sp < hi)
        assert k.sum() > 30 and abs(np.mean(1 / sp[k]) / np.mean(1 / d["bsp"][k]) - 1) < 0.08


def test_whole_run_from_files(tmp_path, monkeypatch):
    """Small made-up database, start to finish: non-handicaps only, splits printed, 2026 noted only when opened."""
    f, h = _files(tmp_path)
    raw = sqlite3.connect(tmp_path / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r = np.random.default_rng(1)
    crs = ["Ayr", "Exeter", "Taunton", "Plumpton", "Wincanton", "Hexham"]
    for y, cnt in ((2020, 150), (2024, 90), (2025, 200), (2026, 200)):
        for k in range(cnt):
            off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=int(k))
            rid, d = f"r{y}_{k}", off.date().isoformat()
            _race(f, h, rid, d, off=off.isoformat(), hcap=int(k % 10 == 0), runs=[(f"h{y}_{k}_{j}", j + 1, 5.0, 100) for j in range(5)])
            c = crs[int(r.integers(0, 6))]
            h.execute("UPDATE races2 SET course=? WHERE race_id=?", (c, rid))
            f.execute("UPDATE features SET course=?, bsp=5, n_jumps=(substr(horse_id, -1) != '0') * 3 WHERE race_id=?", (c, rid))
            eve = (off - timedelta(days=1, hours=4)).isoformat()
            for j in range(5):
                o_ = [{"bookmaker": n, "history": [{"decimal": "4.5", "changed_at": eve}]} for n in ("A", "B", "C")]
                raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"h{y}_{k}_{j}", zlib.compress(json.dumps(o_).encode())))
    for c in (f, h, raw):
        c.commit()
    p = str(tmp_path / "history.sqlite")
    monkeypatch.setattr(v, "fit", lambda d, _f=v.fit: _f(d, 20))
    t = v.run(p, tmp_path)
    assert "NON-handicap" in t and "900 horses in 180 races" in t and "4. WHERE THE BETS COME FROM" in t and "TOO FEW TO JUDGE (0 test" in t
    monkeypatch.setattr(v.steam, "FINAL", True)
    t = v.run(p, tmp_path)
    assert "opened for the first time" in t and "FINAL CHECK on 2026" in t and "900 horses" in t
    assert sqlite3.connect(p).execute("SELECT test FROM lock_opens").fetchall() == [("--novsp",)]
    t = v.run(p, tmp_path, hasrun=True)          # one horse in each race is a first-timer: gone
    assert "opened for the first time" in t and "720 horses in 180 races" in t and "ONLY HORSES THAT HAVE ALREADY RUN" in t
    assert "DOES NOT COUNT" in v.run(p, tmp_path, hasrun=True)
    assert [k for k, in sqlite3.connect(p).execute("SELECT test FROM lock_opens")] == ["--novsp", "--novsp --hasrun", "--novsp --hasrun"]
