import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import irish, ownsp
from tests.test_ownsp import _files


def _made_up(tmp_path, bookies_know: bool):
    """SP follows the marks. The big firms either don't know that, or do while one small firm is always miles out."""
    f, h = _files(tmp_path)
    raw = sqlite3.connect(tmp_path / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r = np.random.default_rng(2)
    crs = ["Naas", "Cork", "Limerick", "Galway", "Thurles", "Navan"]
    for y, cnt in ((2020, 900), (2024, 300), (2025, 420), (2026, 420)):
        for k in range(cnt):
            off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 270, minutes=k)
            rid, d, c, reg = f"r{y}_{k}", off.date().isoformat(), crs[int(r.integers(0, 6))], "GB" if k % 10 == 0 else "IRE"
            a = r.normal(size=8)
            q = ownsp.share(0.8 * a + r.normal(0, 0.05, 8), np.zeros(8, int))
            h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle',?,1,?)", (rid, d, off.isoformat(), reg, c))
            eve = (off - timedelta(days=1, hours=4)).isoformat()
            view = q if bookies_know else ownsp.share(0.3 * a + r.normal(0, 0.3, 8), np.zeros(8, int))
            for j in range(8):
                f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, won, rating) VALUES (?,?,?,?,?,'H',1,?,8,0,?)",
                          (rid, f"{rid}_{j}", d, off.isoformat(), c, 1 / q[j], 100 + 10 * a[j]))
                p = 1 / (view[j] * 1.12)
                ps = {"Bet365": p, "William Hill": p, "BoyleSports": p, "Tiny Bets": p * (1.7 if bookies_know and j == k % 8 else 1)}
                raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"{rid}_{j}", zlib.compress(json.dumps(
                    [{"bookmaker": n, "history": [{"decimal": str(x), "changed_at": eve}]} for n, x in ps.items()]).encode())))
    for c in (f, h, raw):
        c.commit()


def test_irish_only_and_a_lone_small_bookie_is_not_enough(tmp_path, monkeypatch):
    monkeypatch.setattr(ownsp, "price_all", lambda d, _f=ownsp.price_all: _f(d, 80))
    for name, know in (("edge", False), ("lone", True)):
        (tmp_path / name).mkdir()
        _made_up(tmp_path / name, know)
        t = irish.run(str(tmp_path / name / "history.sqlite"), tmp_path / name)
        assert "IRISH handicap" in t and "in 378 races" in t, t        # 420 less the 42 British ones
        assert ("OVERALL: PASSED" in t) == (not know), t[-900:]
        if know:
            assert "1. best price anywhere: PASSED" in t and "2. main bookies one at a time: FAILED" in t, t[-900:]
    p = tmp_path / "edge"
    assert not sqlite3.connect(p / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(irish.steam, "FINAL", True)
    t = irish.run(str(p / "history.sqlite"), p)
    assert "opened for the first time" in t and "FINAL CHECK on 2026" in t and "OVERALL: PASSED" in t
    assert set(ownsp.table(str(p / "history.sqlite"), p, first="2025-01-01")["race"]) == {f"r2025_{k}" for k in range(0, 420, 10)}   # rule L: still GB only
