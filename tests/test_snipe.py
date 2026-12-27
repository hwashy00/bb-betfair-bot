import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import ownlive, ownsp, snipe as sn, steam
from tests.test_ownsp import _files

T = datetime(2025, 11, 1, 18, tzinfo=timezone.utc)


def test_the_first_price_that_is_big_enough():
    at = lambda h: T + timedelta(hours=h)  # noqa: E731
    line = [(at(-5), 7.0), (at(-1), 8.0), (at(1), 11.0), (at(2), 14.0), (at(5), 20.0)]
    assert sn.first_over(line, T, 7.5) == 8.0 and sn.first_over(line, T, 10.0) == 11.0       # there at 6pm · turns up at 7pm
    assert sn.first_over(line, T, 11.0) == 14.0                                              # 11.0 pays 10.8 after commission
    assert sn.first_over(line, T, 15.0) is None and sn.first_over([], T, 2.0) is None        # after 10pm doesn't count
    assert sn.first_over([(at(0), 34.0)], T, 5.0) is None and sn.first_over([(at(1), 9.0)], T, 5.0) == 9.0


def _world(tmp, bsp_of):
    f, h = _files(tmp)
    raw = sqlite3.connect(tmp / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r = np.random.default_rng(2)
    for y in (2025, 2026):
        for k in range(500):
            off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 260, minutes=k)
            c, rid, d = ["Taunton", "Plumpton", "Fontwell", "Ludlow", "Bangor", "Market Rasen"][int(r.integers(0, 6))], f"{y}_{k}", off.date().isoformat()
            h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle','GB',1,?)", (rid, d, d, c))
            for j, p in enumerate((2.6, 3.6, 4.6, 6.5, 13.0)):
                ex = 14.0 if j == 4 else p * 0.98
                f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won, age) VALUES (?,?,?,?,?,'H',1,?,5,9,?,?)",
                          (rid, f"h{j}", d, off.isoformat(), c, float(bsp_of * np.exp(r.normal(0, 0.2))) if j == 4 else p * 1.1, int(j == k % 5), 10 if j == 4 else 99))
                h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, f"h{j}", j + 1))
                o = [{"bookmaker": n, "history": [{"decimal": str(p), "changed_at": (off - timedelta(days=1, hours=4)).isoformat()}]} for n in ("Bet365", "Coral", "Betfred")]
                o.append({"bookmaker": "Betfair Exchange", "history": [{"decimal": str(ex), "changed_at": (off - timedelta(days=1, hours=4)).isoformat()}]})
                raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"h{j}", zlib.compress(json.dumps(o).encode())))
    for c in (f, h, raw):
        c.commit()


def test_passes_only_when_the_exchange_is_too_big(tmp_path, monkeypatch):
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda m, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    for name, sp in (("real", 10.0), ("nothing", 15.0)):
        (tmp_path / name).mkdir()
        _world(tmp_path / name, sp)
        p = str(tmp_path / name / "history.sqlite")
        t = sn.run(p, tmp_path / name)
        assert t.count("PASSED") == (2 if name == "real" else 0) and "100% had an exchange price" in t and "nan" not in t, t
        assert ("staked £2,165" in t) and not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in sn.run(p, tmp_path / name)
