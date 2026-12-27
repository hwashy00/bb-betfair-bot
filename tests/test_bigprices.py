import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import bigprices as bp, ownlive, ownsp, steam
from tests.test_ownsp import _files


def test_only_its_own_band_and_the_losing_run():
    assert bp.losing_run(np.array([0, 0, 1, 0, 0, 0, 1], bool)) == 3
    b = dict(now=[{"Coral": 26.0, "Betfred": 21.0, "Tiny Bets": 29.0}, {"Coral": 34.0, "Betfred": 31.0}, {"Coral": 26.0}])
    assert bp.prices(b, np.array([15.0, 15.0, 25.0])) == [(0, 26.0), (1, 31.0)]        # 21.0 is 20/1: rule L has it already · 34 too big · 26 v 25 isn't an edge


def _world(tmp, sp_of_big):
    """One outsider a race at 26.0 with every bookie, which we make 15.0. SP: whatever `sp_of_big` says."""
    f, h = _files(tmp)
    raw = sqlite3.connect(tmp / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r = np.random.default_rng(2)
    for reg, crs in (("GB", ["Taunton", "Plumpton", "Fontwell", "Ludlow", "Bangor", "Market Rasen"]), ("IRE", ["Cork", "Killarney", "Wexford", "Listowel"])):
        for y in (2025, 2026):
            for k in range(400):
                off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 260, minutes=k)
                rid, d, eve, c = f"{reg}{y}_{k}", off.date().isoformat(), (off - timedelta(days=1, hours=4)).isoformat(), crs[int(r.integers(0, len(crs)))]
                h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle',?,1,?)", (rid, d, d, reg, c))
                for j, p in enumerate((2.6, 3.6, 4.6, 6.5, 26.0)):
                    sp = float(sp_of_big * np.exp(r.normal(0, 0.2))) if j == 4 else p * 1.1
                    h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, f"{rid}_{j}", j + 1))
                    f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won, age) VALUES (?,?,?,?,?,'H',1,?,5,9,?,?)",
                              (rid, f"{rid}_{j}", d, off.isoformat(), c, sp, int(j == 0), 15 if j == 4 else 99))
                    o = [{"bookmaker": n, "history": [{"decimal": str(p), "changed_at": eve}]} for n in ("Bet365", "Coral", "Betfred")]
                    raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"{rid}_{j}", zlib.compress(json.dumps(o).encode())))
    for c in (f, h, raw):
        c.commit()


def test_passes_only_when_the_outsiders_shorten(tmp_path, monkeypatch):
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda m, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    for name, sp in (("real", 19.0), ("nothing", 29.0)):
        (tmp_path / name).mkdir()
        _world(tmp_path / name, sp)
        p = str(tmp_path / name / "history.sqlite")
        t = bp.run(p, tmp_path / name)
        assert t.endswith("PASSED IN GB, AND IRELAND AGREES" if name == "real" else "NO - keep the limit at 20/1"), t
        assert not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in bp.run(p, tmp_path / name)
