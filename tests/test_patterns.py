import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import ownlive, ownsp, patterns as pt, steam
from bbbot.bspguess import PRICES
from tests.test_ownsp import _files

PAIR = "down in class + up in trip 3f+"


def test_things_read_the_right_figures():
    X = np.full((4, len(pt.NAMES)), np.nan, np.float32)
    col = pt.NAMES.index
    X[:, col("n_jumps")], X[:, col("n_hcap")] = [0, 3, 25, 25], [0, 0, 9, 9]
    X[:, col("pos1")], X[:, col("pos2")] = [np.nan, 99, 1, 5], [np.nan, 2, 4, 6]
    X[:, col("lto_won")], X[:, col("beaten last time")] = [0, 0, 1, 0], [np.nan, 60, 0, 2]
    X[:, col("cls_chg")], X[:, col("wt")], X[:, col("trip_runs")] = [np.nan, -1, 1, 0], [150, 160, 140, 141], [0, 0, 4, 4]
    X[:, col("hot_w")], X[:, col("hot_n")] = [0, 2, 1, 0], [0, 2, 2, 2]
    P = np.zeros((4, len(PRICES)))
    P[:, PRICES.index("move since the first prices")] = [0.2, -0.2, 0, 0]
    T = pt.things(X, np.zeros(4, int), np.full(4, 8.0), P, np.array([1, 2, 3, 0]))
    on = lambda k: list(np.flatnonzero(T[k]))  # noqa: E731
    assert on("didn't finish last time") == [1] and on("won last time") == [2] and on("beaten under 3 lengths last time") == [3] and on("4th or worse last two runs") == [3]
    assert on("up in class") == [1] and on("down in class") == [2] and on("top weight") == [1] and on("bottom weight") == [2]
    assert on("never run at this trip") == [1] and on("first handicap") == [0, 1] and on("20+ runs over jumps") == [2, 3]
    assert on("HOT FORM last time") == [2] and on("COLD FORM last time") == [3] and on("quickest on times at similar tracks") == [0] and on("2nd or 3rd quickest on times") == [1, 2]
    assert on("already shortened 10%+ by 6pm") == [0] and on("already drifted 10%+ by 6pm") == [1]


def test_near_copies_are_listed_once():
    r = np.random.default_rng(0)
    a, b, c = (r.random(500) < 0.5 for _ in range(3))
    T = {"a": a, "b": b, "a again": a.copy(), "c": c}
    got = pt.pick([(0.3, 0.1, 9, "a", "b"), (0.29, 0.1, 9, "a again", "b"), (0.2, 0.1, 9, "a", "c")], T)
    assert [g[3:] for g in got] == [("a", "b"), ("a", "c")]


def _world(tmp, edge, there=True):
    """Down in class AND up in trip goes off `edge` shorter; either on its own means nothing. there: the same in Ireland."""
    f, h = _files(tmp)
    raw = sqlite3.connect(tmp / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r = np.random.default_rng(4)
    for reg, crs in (("GB", ["Taunton", "Ayr", "Plumpton", "Exeter"]), ("IRE", ["Naas", "Cork", "Galway", "Navan", "Limerick", "Thurles"])):
        for y in (2025, 2026):
            for k in range(450):
                off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 260, minutes=k)
                rid, d, eve, c = f"{reg}{y}_{k}", off.date().isoformat(), (off - timedelta(days=1, hours=4)).isoformat(), crs[int(r.integers(0, len(crs)))]
                h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle',?,1,?)", (rid, d, off.isoformat(), reg, c))
                cl, tr = r.random(7) < 0.4, r.random(7) < 0.4
                s = r.normal(0, 0.5, 7)
                sp = 1 / ownsp.share(s + edge * (cl & tr) * (there or reg == "GB") + r.normal(0, 0.15, 7), np.zeros(7, int))
                bookie = 1 / (ownsp.share(s, np.zeros(7, int)) * 1.12)
                for j in range(7):
                    hid = f"{rid}_{j}"
                    h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, hid, j + 1))
                    f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won, cls_chg, trip_chg) VALUES (?,?,?,?,?,'H',1,?,7,9,0,?,?)",
                              (rid, hid, d, off.isoformat(), c, float(sp[j]), int(cl[j]), 4.0 * tr[j]))
                    o = [{"bookmaker": n, "history": [{"decimal": str(max(bookie[j], 1.05)), "changed_at": eve}]} for n in ("Bet365", "Coral", "Betfred")]
                    raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, hid, zlib.compress(json.dumps(o).encode())))
    for c in (f, h, raw):
        c.commit()


def test_finds_the_pair_and_the_exam_catches_a_fluke(tmp_path, monkeypatch):
    monkeypatch.setattr(ownlive, "quick", lambda _p: {})
    seen = []
    monkeypatch.setattr(ownlive, "model", lambda _h, _b, region="GB": seen.append(region) or region)
    monkeypatch.setattr(ownsp, "apply", lambda m, d: np.full(len(d["race"]), 6.0))
    for name, edge, there in (("real", 0.6, True), ("gbonly", 0.6, False), ("nothing", 0.0, True)):
        (tmp_path / name).mkdir()
        _world(tmp_path / name, edge, there)
        p = str(tmp_path / name / "history.sqlite")
        t = pt.run(p, tmp_path / name)
        kept = t.split("2. PAIRS")[1].split("DRIFTS:")[0]
        a, b = (next(x for x in t.split("\n") if x.startswith(f"  {k}. ")) for k in "AB")
        assert (PAIR in kept) == bool(edge), t
        assert "IRISH handicaps 2025, " in t and "lock" not in t
        if name == "real":
            assert "HELD" in t and a.endswith("YES") and b.endswith("YES"), t
        else:
            assert "YES" not in a + b, t
        assert not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    assert seen[:2] == ["GB", "IRE"]                                     # each country's own rule L price
    monkeypatch.setattr(steam, "FINAL", True)
    t = pt.run(str(tmp_path / "real" / "history.sqlite"), tmp_path / "real")
    assert "IRISH handicaps 2026" in t and "opened for the first time" in t
