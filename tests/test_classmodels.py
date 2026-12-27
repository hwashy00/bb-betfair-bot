import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import classmodels as cm, ownsp, steam
from tests.test_ownsp import _files


def _world(tmp, differ):
    """Class 4s and Class 2s. SP likes a higher mark in both; if `differ`, days off are good in Class 4 and just as bad in Class 2, but only the class says which.
    A few Class 1s, too few to learn from."""
    f, h = _files(tmp)
    raw = sqlite3.connect(tmp / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r, crs = np.random.default_rng(4), ["Taunton", "Plumpton", "Fontwell", "Ludlow", "Bangor", "Market Rasen"]
    for y in range(2020, 2027):
        for k in range(700):
            off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 260, minutes=k)
            rid, d, eve, c = f"{y}_{k}", off.date().isoformat(), (off - timedelta(days=1, hours=4)).isoformat(), crs[int(r.integers(0, 6))]
            lv = 5 if k % 50 == 0 else 8 if k % 2 else 6
            h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle','GB',1,?)", (rid, d, d, c))
            mk, off_ = r.normal(100, 8, 7).round(), r.integers(10, 60, 7)
            s = (mk - 100) / 14 + (differ * (off_ - 35) / 25 * (1 if lv == 8 else -1))
            sp = 1 / ownsp.share(s + r.normal(0, 0.15, 7), np.zeros(7, int))
            bookie = 1 / (ownsp.share((mk - 100) / 14 + r.normal(0, 0.4, 7), np.zeros(7, int)) * 1.12)
            for j in range(7):
                h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, f"{rid}_{j}", j + 1))
                f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, cls, hcap, bsp, field, n_jumps, won, rating, days_off) VALUES (?,?,?,?,?,'H',?,1,?,7,9,?,?,?)",
                          (rid, f"{rid}_{j}", d, off.isoformat(), c, lv, float(sp[j]), int(j == 0), mk[j], int(off_[j])))
                if y >= 2025:
                    o = [{"bookmaker": n, "history": [{"decimal": str(max(bookie[j], 1.05)), "changed_at": eve}]} for n in ("Bet365", "Coral", "Betfred")]
                    raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"{rid}_{j}", zlib.compress(json.dumps(o).encode())))
    for c in (f, h, raw):
        c.commit()


def test_a_grade_passes_only_when_it_needs_its_own_model(tmp_path, monkeypatch):
    fit = ownsp.fit
    monkeypatch.setattr(ownsp, "fit", lambda d, rounds=40, extra=(): fit(d, 40, extra))
    # rule L that never looks at class, so it can't tell the two grades apart
    def blind(p, base, region="GB"):
        d = ownsp.table(p, base, last="2025-01-01")
        d["X"][:, ownsp.BASE.index("cls")] = 0
        return ownsp.fit(d)
    monkeypatch.setattr(cm.ownlive, "model", blind)
    for name, differ in (("differ", 0.8), ("same", 0.0)):
        (tmp_path / name).mkdir()
        _world(tmp_path / name, differ)
        p = str(tmp_path / name / "history.sqlite")
        t = cm.run(p, tmp_path / name)
        v = dict(x.strip().split(": ") for x in t.split("JUDGED")[1].split("\n")[1:])
        assert v["CLASS 1"] == "TOO FEW" and "dummy" not in t and "nan" not in t, t
        for g in ("CLASS 4-5", "CLASS 2-3"):
            assert (v[g] == "PASSED") == bool(differ), t
        assert not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in cm.run(p, tmp_path / name)
