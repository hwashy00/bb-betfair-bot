import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import bredfor as bf
from bbbot import ownsp as o
from tests.test_ownsp import _files


def _add(h, rid, d, typ, dist, runs, course="Ayr"):
    h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, rtype, course, dist) VALUES (?,?,?,?,'GB',0,'maiden',?,?)", (rid, d, d, typ, course, dist))
    for hid, pos in runs:
        h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, hid, pos))


def test_figures_know_the_family_but_not_the_future(tmp_path):
    _f, h = _files(tmp_path)
    ped = {"kid": ("speedy", "mum|x", "x"), "bro": ("other", "mum|x", "x"), "far": ("stayer", "m2|y", "y")}
    ped |= {f"s{k}": ("speedy", f"a{k}|", "") for k in range(30)} | {f"t{k}": ("stayer", f"b{k}|", "") for k in range(30)}
    for k in range(30):
        _add(h, f"f{k}", f"2023-01-{k + 1:02d}", "Flat", 5, [(f"s{k}", 1)])
        _add(h, f"j{k}", f"2023-02-{k % 28 + 1:02d}", "Hurdle", 24, [(f"t{k}", 1), (f"s{k}", 9)])
    _add(h, "bro1", "2023-03-01", "Hurdle", 26, [("bro", 1)])
    _add(h, "kidflat", "2023-03-02", "Flat", 6, [("kid", 2)])
    _add(h, "today", "2023-04-01", "Hurdle", 16, [("kid", 1), ("far", 2)], course="Fontwell")
    _add(h, "later", "2023-05-01", "Hurdle", 16, [("kid", 1)], course="Fontwell")
    h.commit()
    d = dict(race=np.array(["today", "today", "later"], object), horse=np.array(["kid", "far", "kid"], object))
    x = {c: bf.figures(str(tmp_path / "history.sqlite"), d, ped, "2026-01-01")[:, k] for k, c in enumerate(bf.PED)}
    assert x["sire's flat winning trip"][0] < -1.5 and np.isnan(x["sire's flat winning trip"][1])
    assert x["sire's jumps winning trip"][1] > 2 and x["family's jumps winning trip"][0] > 1      # the brother won over 3m2f
    assert np.isclose(x["family's jumps winning trip"][0], x["family's jumps winning trip"][2], atol=0.1)   # its own win isn't 'the family'
    assert np.isclose(x["sire's share of flat runners"][0], 31 / 61) and x["own flat trip"][0] == 6 and np.isnan(x["own flat trip"][1])
    st, fit, two = x["stamina in the breeding"], x["breeding suits the trip"], x["speed at a sharp 2m"]
    assert st[0] < 0 < st[1] and fit[0] > 0 > fit[1] and two[0] > 0 > two[1]          # Harry's rule: sharp 2m wants the speedy one


def _made_up(tmp_path, matters):
    """SP follows Harry's rule (or not at all); the bookies miss it."""
    f, h = _files(tmp_path)
    raw = sqlite3.connect(tmp_path / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    h.execute("CREATE TABLE oldraces (race_id TEXT PRIMARY KEY, date TEXT, raw BLOB)")
    r = np.random.default_rng(4)
    crs, sires = ["Ayr", "Exeter", "Taunton", "Plumpton", "Fontwell", "Hexham"], {}
    for k in range(40):       # half the sires get sprinters, half stayers
        sires[k] = -1 if k % 2 else 1
    old = []
    for k in range(400):
        s = k % 40
        _add(h, f"p{k}", f"2015-{k % 12 + 1:02d}-{k % 28 + 1:02d}", "Flat", 6 if sires[s] < 0 else 14, [(f"p{k}", 1)])
        old.append((f"p{k}", s))
    for y, cnt in ((2020, 700), (2024, 250), (2025, 400)):
        for k in range(cnt):
            off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 270, minutes=k)
            rid, d, c, dist = f"r{y}_{k}", off.date().isoformat(), crs[int(r.integers(0, 6))], float(r.choice([16, 24]))
            ss = r.integers(0, 40, 7)
            q = o.share((1.0 if matters else 0.0) * np.array([sires[int(s)] for s in ss]) * (1 if dist > 20 else -1) + r.normal(0, 0.2, 7), np.zeros(7, int))
            hs = [f"h{y}_{k}_{j}" for j in range(7)]
            old += list(zip(hs, ss))
            _add(h, rid, d, "Hurdle", dist, [(a, int(r.integers(1, 9))) for a in hs], c)
            h.execute("UPDATE races2 SET off=? WHERE race_id=?", (off.isoformat(), rid))
            eve = (off - timedelta(days=1, hours=4)).isoformat()
            bk = o.share(r.normal(0, 0.3, 7), np.zeros(7, int)) * 1.12 if matters else q * np.exp(r.normal(0, 0.1, 7)) * 1.15
            for j, a in enumerate(hs):
                f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won, dist) VALUES (?,?,?,?,?,'H',0,?,7,0,0,?)",
                          (rid, a, d, off.isoformat(), c, 1 / q[j], dist))
                raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, a, zlib.compress(json.dumps(
                    [{"bookmaker": n, "history": [{"decimal": str(1 / bk[j]), "changed_at": eve}]} for n in ("A", "B", "C")]).encode())))
    for i in range(0, len(old), 50):
        rc = {"runners": [{"horse_id": a, "sire": f"Sire {s}", "dam": f"Dam {a}", "damsire": f"DS {a}"} for a, s in old[i:i + 50]]}
        h.execute("INSERT INTO oldraces VALUES (?,?,?)", (f"o{i}", "2015-01-01", zlib.compress(json.dumps(rc).encode())))
    for c in (f, h, raw):
        c.commit()


def test_passes_when_harrys_rule_is_real_and_fails_when_it_is_not(tmp_path, monkeypatch):
    monkeypatch.setattr(bf, "prices", lambda d, n, c, _f=bf.prices: _f(d, n, c, 60))
    for name, real in (("yes", True), ("no", False)):
        (tmp_path / name).mkdir()
        _made_up(tmp_path / name, real)
        t = bf.run(str(tmp_path / name / "history.sqlite"), tmp_path / name)
        assert "breeding known for 100% of runners" in t and "sharp track, 2m" in t, t
        assert ("\n  PASSED" in t) == real, t
        if real:
            line = next(s for s in t.splitlines() if s.startswith("  2m3f and further"))
            assert "speedy" in line and "bigger" in line.split("·")[0] and "shorter" in line.split("·")[-1], t
    n = sqlite3.connect(tmp_path / "yes" / "breeding.sqlite").execute("SELECT COUNT(*) FROM bred").fetchone()[0]
    assert n == 400 + 1350 * 7 and len(bf.pedigrees(str(tmp_path / "yes" / "history.sqlite"), tmp_path / "yes")) == n   # second go: nothing re-read
