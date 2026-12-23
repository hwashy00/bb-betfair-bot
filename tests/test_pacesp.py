import sqlite3

import numpy as np

from bbbot import ownsp, pacesp as ps
from bbbot.factors import SCHEMA

TR = ["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham"]


def test_track_and_design():
    assert ps.sharp("Aintree", True) and ps.sharp("Taunton", True) and not ps.sharp("Cheltenham", True)
    X = ps.design(np.array(["lone leader", None], object), np.array(["F", "F"], object), np.array([True, True]), np.array([8, 8]))
    assert X[0].sum() == 2 and X[0, ps.CELLS.index(("lone leader", "F", 1))] == 1 and X[1].sum() == 0


def test_styles_come_from_earlier_runs_only(tmp_path):
    h = sqlite3.connect(tmp_path / "h.sqlite")
    for s in SCHEMA:
        h.execute(s)
    for rid, day in (("a", "2024-10-01"), ("b", "2024-11-01"), ("now", "2025-01-01"), ("later", "2025-02-01")):
        h.execute("INSERT INTO races2 (race_id, date, type) VALUES (?,?,'Hurdle')", (rid, day))
        for k in range(4):
            h.execute("INSERT INTO runs (race_id, horse_id, style) VALUES (?,?,?)", (rid, f"h{k}", ("F" if k == 0 else "H") if rid in "ab" else "F"))
    h.commit()
    d = dict(race=np.array(["now"] * 4, object), horse=np.array([f"h{k}" for k in range(4)], object), ids=np.zeros(4, int))
    pc, st = ps.setups(str(tmp_path / "h.sqlite"), d)
    assert list(st) == ["F", "H", "H", "H"] and set(pc) == {"lone leader"}


def _world(edge, seed=1, races=2400):
    r = np.random.default_rng(seed)
    n = races * 8
    ids = np.repeat(np.arange(races), 8)
    s = r.normal(0, 0.6, n)
    st = np.array(list("PMMHHPH") + ["x"], object)[np.tile(np.arange(8), races)]
    lead = np.tile(np.arange(8) == 7, races)
    st[lead] = "F"
    pc = np.where(np.repeat(r.random(races) < 0.7, 8), "lone leader", None)
    real = s + r.normal(0, 0.25, n) + (0.5 * (lead & (pc == "lone leader")) if edge else 0)
    course = np.array(TR, object)[ids % 6]
    d = dict(race=ids.astype(str).astype(object), horse=np.arange(n).astype(str).astype(object), ids=ids, course=course, bsp=1 / ownsp.share(real, ids),
             ours=1 / ownsp.share(s, ids), pc=pc, st=st, shp=np.array([ps.sharp(c, True) for c in course]))
    bk = 1 / (ownsp.share(s + r.normal(0, 0.35, n), ids) * 1.08)
    b = dict(race=d["race"], horse=d["horse"], best=np.maximum(bk, 1.05), bsp=d["bsp"], won=r.random(n) < 1 / d["bsp"])
    return d, b


def _go(d, b):
    known = d["pc"] != None  # noqa: E711
    X = ps.design(d["pc"], d["st"], d["shp"], np.full(len(known), 8))
    held = np.isin(d["course"], TR[:3])
    a, z = (ps.adjusted(X, d["ours"], d["ids"], known, ps.learn(X, d["ours"], d["bsp"], d["ids"], known & h)) for h in (held, ~held))
    new = np.where(held, z, a)
    assert np.allclose(np.bincount(d["ids"], 1 / new), 1, atol=0.02) and np.allclose(new[~known], d["ours"][~known])
    return ps.report(d, new, b, known)


def test_passes_only_when_pace_moves_sp():
    t = _go(*_world(True))
    assert "PASSED - pace makes it better" in t and "lone leader, sharp: leader" in t and "bets pace ADDED" in t
    assert all("FAILED - leave pace out" in _go(*_world(False, s)) for s in range(4))
