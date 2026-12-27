import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import oldform as of, ownsp, steam
from tests.test_ownsp import _files


def test_figures_follow_the_tested_rule_and_dummy_keeps_the_numbers():
    star = [("2025-03-10", "fw", True, True, 0.0, 135, None), ("2025-05-01", "g1", True, True, 0.0, 145, None)]
    k = [("2025-03-10", "fw", False, True, 5.0, 130, 127), ("2025-11-28", "nb", False, True, 20.0, 110, 127)]
    runs, field = {"k": k, "star": star}, {"fw": ["k", "star"], "nb": ["k"], "g1": ["star"]}
    X = np.full((3, len(ownsp.BASE) + 1 + len(ownsp.MORE)), np.nan, np.float32)
    X[:, ownsp.BASE.index("rating")], X[:, ownsp.BASE.index("days_off")] = [127, 127, 130], [29, 90, 29]
    d = dict(X=X, race=np.array(["a"] * 3, object), horse=np.array(["k"] * 3, object))
    E = of.figures(d, {"a": "2025-12-27"}, runs, field)
    assert list(E[:, 0]) == [1, 0, 0] and list(E[:2, 1]) == [13, 13] and np.isnan(E[2, 1])   # fit · not fit · mark has gone up
    r = np.random.default_rng(1)
    E, year = np.column_stack([r.random(400) < 0.2, r.normal(size=400)]), np.repeat([2024, 2025], 200)
    F = of.dummy(E, year)
    assert all(np.allclose(np.sort(F[year == y], axis=0), np.sort(E[year == y], axis=0)) for y in (2024, 2025)) and not np.allclose(E, F)


def _world(tmp, edge):
    """2016-26 on a small scale. One runner a race ran close to a later winner two runs back; SP has it `edge` shorter than its rating says."""
    f, h = _files(tmp)
    raw = sqlite3.connect(tmp / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r = np.random.default_rng(5)

    def race(rid, d, reg, c, hcap=0):
        h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle',?,?,?)", (rid, d, d, reg, hcap, c))

    def ran(rid, hid, pos, ovr, rpr, mark=None):
        h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, ovr, rpr, rating) VALUES (?,?,?,0,?,?,?)", (rid, hid, pos, ovr, rpr, mark))
    for reg, crs in (("GB", ["Taunton", "Plumpton", "Fontwell", "Ludlow", "Bangor", "Market Rasen"]), ("IRE", ["Cork", "Killarney", "Wexford", "Listowel"])):
        for y in range(2020, 2027):
            for k in range(400):
                off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 260, minutes=k)
                rid, d, eve, c = f"{reg}{y}_{k}", off.date().isoformat(), (off - timedelta(days=1, hours=4)).isoformat(), crs[int(r.integers(0, len(crs)))]
                ago = lambda n: (off - timedelta(days=n)).date().isoformat()  # noqa: B023,E731
                race(rid, d, reg, c, 1)
                w = int(r.integers(0, 7))
                hid, star = f"{rid}_{w}", f"{rid}_star"
                race(rid + "a", ago(200), reg, c)
                ran(rid + "a", star, 1, 0, 135)
                ran(rid + "a", hid, 2, 3, 100, 118)
                for j in range(7):                       # the others ran just as well, but close to horses that never won again
                    if j != w:
                        race(f"{rid}d{j}", ago(200), reg, c)
                        ran(f"{rid}d{j}", f"{rid}_dud{j}", 1, 0, 135)
                        ran(f"{rid}d{j}", f"{rid}_{j}", 2, 3, 100, 118)
                race(rid + "b", ago(150), reg, c)
                ran(rid + "b", star, 1, 0, 145)
                race(rid + "c", ago(30), reg, c)
                for j in range(7):
                    ran(rid + "c", f"{rid}_{j}", 2 + j, 25, 80, 118)
                mk = r.normal(100, 8, 7).round()
                s, good = (mk - 100) / 14, np.zeros(7)
                good[w] = edge
                sp = 1 / ownsp.share(s + good + r.normal(0, 0.15, 7), np.zeros(7, int))
                bookie = 1 / (ownsp.share(s + r.normal(0, 0.3, 7), np.zeros(7, int)) * 1.12)
                for j in range(7):
                    ran(rid, f"{rid}_{j}", j + 1, j, 100, mk[j])
                    f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won, rating, days_off) VALUES (?,?,?,?,?,'H',1,?,7,9,?,?,30)",
                              (rid, f"{rid}_{j}", d, off.isoformat(), c, float(sp[j]), int(j == 0), mk[j]))
                    if y >= 2025:
                        o = [{"bookmaker": n, "history": [{"decimal": str(max(bookie[j], 1.05)), "changed_at": eve}]} for n in ("Bet365", "Coral", "Betfred")]
                        raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, f"{rid}_{j}", zlib.compress(json.dumps(o).encode())))
    for c in (f, h, raw):
        c.commit()


def test_better_only_when_the_old_form_matters(tmp_path, monkeypatch):
    fit = ownsp.fit
    monkeypatch.setattr(ownsp, "fit", lambda d, rounds=60, extra=(): fit(d, 60, extra))
    for name, edge in (("real", 0.8), ("nothing", 0.0)):
        (tmp_path / name).mkdir()
        _world(tmp_path / name, edge)
        p = str(tmp_path / name / "history.sqlite")
        t = of.run(p, tmp_path / name)
        assert t.count("share with the good old form") == 2
        assert t.endswith("OVERALL: PASSED" if edge else "OVERALL: FAILED"), t
        assert not sqlite3.connect(p).execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
        if edge:
            kept = (tmp_path / name / "value_model_oldform_gb.json").read_text()
            assert json.loads(kept)["extra"] == list(of.NAMES)
    monkeypatch.setattr(steam, "FINAL", True)
    assert "opened for the first time" in of.run(p, tmp_path / name)
