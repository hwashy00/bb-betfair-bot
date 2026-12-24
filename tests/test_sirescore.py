import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import bredfor as bf
from bbbot import ownsp as o
from bbbot import sirescore as ss
from tests.test_ownsp import _files


def _add(h, rid, d, runs, course="Ayr", dist=16, typ="Hurdle", off=None):
    h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, rtype, course, dist) VALUES (?,?,?,?,'GB',0,'maiden',?,?)", (rid, d, off or d, typ, course, dist))
    for hid, pos, age in runs:
        h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, age) VALUES (?,?,?,0,?)", (rid, hid, pos, age))


def test_age_track_distance_lately_and_nothing_from_today(tmp_path):
    _f, h = _files(tmp_path)
    ped = {"kid": ("quick", "", ""), "kid2": ("quick", "", "")}
    for k in range(60):      # quick's stock: win young at Ayr over 2m, tail off older over 3m at Exeter; nothing special long ago v lately
        ped |= {f"y{k}": ("quick", "", ""), f"z{k}": ("dull", "", ""), f"v{k}": ("quick", "", ""), f"w{k}": ("dull", "", "")}
        _add(h, f"a{k}", f"202{2 + k % 2}-{k % 12 + 1:02d}-{k % 28 + 1:02d}", [(f"y{k}", 1, 4), (f"z{k}", 2, 4)])
        _add(h, f"b{k}", f"202{2 + k % 2}-{k % 12 + 1:02d}-{k % 28 + 1:02d}", [(f"w{k}", 1, 9), (f"v{k}", 2, 9)], "Exeter", 24)
    _add(h, "today", "2024-02-01", [("kid", 2, 4), ("kid2", 1, 9)])
    _add(h, "far", "2024-02-02", [("kid", 1, 4), ("kid2", 2, 9)], "Exeter", 24)
    h.commit()
    p = str(tmp_path / "history.sqlite")
    d = dict(race=np.array(["today", "today", "far"], object), horse=np.array(["kid", "kid2", "kid"], object))
    x = {c: ss.Book().figures(p, d, ped, "2026-01-01")[:, k] for k, c in enumerate(ss.NAMES)}
    assert x["sire: at this age"][0] > 0.2 and x["sire: at this age"][1] < -0.2
    assert x["sire: at this track"][0] > 0.2 > 0 > x["sire: at this track"][2] and x["sire: at this distance"][0] > 0.2 > 0 > x["sire: at this distance"][2]
    assert x["sire score"][0] > x["sire score"][1] and np.isclose(x["sire: how many runs"][0], np.log(120))
    h.execute("UPDATE runs SET pos=3-pos WHERE race_id='today'")
    h.commit()
    assert np.allclose(ss.Book().figures(p, d, ped, "2026-01-01")[:2], np.column_stack([x[c] for c in ss.NAMES])[:2])   # today's result isn't in it


def _made_up(tmp_path, matters):
    f, h = _files(tmp_path)
    raw = sqlite3.connect(tmp_path / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    h.execute("CREATE TABLE oldraces (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    r = np.random.default_rng(8)
    good = r.normal(0, 1, 40)
    crs, old = ["Ayr", "Exeter", "Taunton", "Plumpton", "Fontwell", "Hexham"], []
    for y, cnt in ((2018, 400), (2020, 700), (2024, 250), (2025, 400)):
        for k in range(cnt):
            off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 270, minutes=k)
            rid, d, c = f"r{y}_{k}", off.date().isoformat(), crs[int(r.integers(0, 6))]
            sr = r.integers(0, 40, 7)
            q = o.share(good[sr] + r.normal(0, 0.2, 7), np.zeros(7, int))
            hs = [f"h{y}_{k}_{j}" for j in range(7)]
            old += list(zip(hs, sr))
            place = np.argsort(np.argsort(-(np.log(q) * (1 if matters else 0) + r.gumbel(size=7)))) + 1
            _add(h, rid, d, [(a, int(z), 4) for a, z in zip(hs, place)], c, 16, off=off.isoformat())
            bk = o.share(r.normal(0, 0.3, 7), np.zeros(7, int)) * 1.12 if matters else q * np.exp(r.normal(0, 0.1, 7)) * 1.15
            eve = (off - timedelta(days=1, hours=4)).isoformat()
            for j, a in enumerate(hs):
                f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won, dist) VALUES (?,?,?,?,?,'H',0,?,7,0,0,16)",
                          (rid, a, d, off.isoformat(), c, 1 / q[j]))
                raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, a, zlib.compress(json.dumps(
                    [{"bookmaker": n, "history": [{"decimal": str(1 / bk[j]), "changed_at": eve}]} for n in ("A", "B", "C")]).encode())))
    for i in range(0, len(old), 50):
        rc = {"runners": [{"horse_id": a, "sire": f"Sire {s}", "dam": f"Dam {a}", "damsire": "X"} for a, s in old[i:i + 50]]}
        h.execute("INSERT INTO oldraces VALUES (?,?,?)", (f"o{i}", "2015-01-01", zlib.compress(json.dumps(rc).encode())))
    for c in (f, h, raw):
        c.commit()


def test_passes_when_sires_matter_and_fails_when_they_do_not(tmp_path, monkeypatch):
    monkeypatch.setattr(bf, "prices", lambda d, n, c, _f=bf.prices: _f(d, n, c, 60))
    for name, real in (("yes", True), ("no", False)):
        (tmp_path / name).mkdir()
        _made_up(tmp_path / name, real)
        t = ss.run(str(tmp_path / name / "history.sqlite"), tmp_path / name)
        assert ("\n  PASSED" in t) == real, t
        assert "WITHOUT SIRE SCORE v WITH IT" in t and "EVERYTHING TOGETHER" in t and "SIRES WHOSE YOUNGSTERS START BEST" in t and "breeding" not in t, t
        if real:
            assert "best third" in t and "shorter" in next(s for s in t.splitlines() if "EVERYTHING TOGETHER" in s).split("·")[0]
