from types import SimpleNamespace

import numpy as np

from bbbot import obvious, steam
from bbbot.factors import SCHEMA
from bbbot.history import History


def _db(tmp_path):
    h = History(str(tmp_path / "h.sqlite"))
    for sc in SCHEMA:
        h.db.execute(sc)
    return h.db


def _race(db, rid, day, runners, course="Exeter", cls="Class 4", hcap=1):
    db.execute("INSERT INTO races2 (race_id, date, off, course, type, hcap, cls, region) VALUES (?,?,?,?,'Hurdle',?,?,'GB')",
               (rid, day, day, course, hcap, cls))
    for hid, d in runners.items():
        db.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, rpr, rating, wt, headgear, trainer_id, jockey_id)"
                   " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                   (rid, hid, hid, d.get("pos"), d.get("nf", 0), d.get("rpr"), d.get("mark"), d.get("wt", 150),
                    d.get("gear"), d.get("t", "t" + hid), d.get("j", "j" + hid)))


def test_each_sign_uses_only_earlier_races(tmp_path):
    db = _db(tmp_path)
    _race(db, "r1", "2019-01-01", {"a": {"pos": 1, "rpr": 120, "mark": 100}, "b": {"pos": 2, "rpr": 118}, "c": {"pos": 9, "rpr": 60}},
          cls="Class 3")
    _race(db, "r2", "2019-02-01", {"b": {"pos": 1, "rpr": 90}, "d": {"pos": 2, "rpr": 80}}, course="Ayr")  # b franks r1
    _race(db, "r3", "2019-03-01", {"a": {"pos": 5, "mark": 99, "gear": "b"}, "c": {"pos": 1, "gear": "b"}, "d": {"pos": 2}})
    _race(db, "r4", "2019-04-01", {"a": {"pos": 2, "mark": 105, "gear": "b"}, "c": {"pos": 3}, "new": {"pos": 1}}, course="Ayr")
    idx = {(20190301, "a"): 0, (20190301, "c"): 1, (20190301, "d"): 2, (20190401, "a"): 3, (20190401, "c"): 4, (20190401, "new"): 5}
    S, known, _held = obvious.points(db, idx, 6, {})
    on = lambda i: {k for k in range(10) if S[i, k]}  # noqa: E731
    lto, form, crs, top, tform, big, raid, gear, hot, low = range(10)
    assert {lto, crs, top, gear, hot, low} <= on(0)  # won here off 100, now off 99, b has won since
    assert not on(0) & {form, tform, raid}
    assert {gear, hot} <= on(1) and not on(1) & {lto, crs, top, low}  # c's own win TODAY must not count
    assert not on(3) & {lto, gear, low, crs}  # gear worn before, mark now above its winning mark
    assert lto in on(4) and not known[5]


def test_report_flags_planted_short_priced_obvious_horses(monkeypatch):
    n = 8000
    rng = np.random.default_rng(1)
    pts = np.arange(n) % 6
    S = np.arange(10)[None, :] < pts[:, None]
    p = np.full(n, 5.0)
    won = rng.random(n) < np.where(pts >= 4, 0.12, 0.24)
    o = {"won": won, "day": np.full(n, 20190601), "name": np.array([f"n{i}" for i in range(n)]), "mkt": np.arange(n),
         "p30": np.zeros(n), "p10": p, "bsp": p}
    monkeypatch.setattr(steam, "load", lambda *a, **k: o)
    monkeypatch.setattr(obvious, "points", lambda *a: (S, np.ones(n, bool), np.arange(n) % 2 == 0))
    t = obvious.test(SimpleNamespace(db=None), {})
    j = [x for x in t.split("JUDGED")[1].split("EACH SIGN")[0].splitlines() if "ROI" in x]
    assert len(j) == 4 and all("ROI -" in x for x in j[:2]) and all("ROI +" in x for x in j[2:])
    assert "6+ points" in t and "none" in t


def test_quiet_money_split(monkeypatch):
    n = 4000
    i = np.arange(n)
    rng = np.random.default_rng(2)
    steamer, plain = i % 2 == 0, i % 4 < 2
    S = np.zeros((n, 10), bool)
    S[~plain, :3] = True
    won = rng.random(n) < np.where(steamer & plain, 0.35, 0.12)
    o = {"won": won, "day": np.full(n, 20190601), "name": np.array([f"n{k}" for k in i]), "mkt": i,
         "p60": np.where(steamer, 8.0, 6.0), "p30": np.full(n, 6.0), "p10": np.zeros(n), "bsp": np.full(n, 5.5),
         "kind": np.full(n, "Hurdle handicap GB Class 4/5")}
    monkeypatch.setattr(steam, "load", lambda *a, **k: o)
    monkeypatch.setattr(obvious, "points", lambda *a: (S, np.ones(n, bool), (i // 4) % 2 == 0))
    t = obvious.steamer_test(SimpleNamespace(db=None), {})
    j, c = t.split("JUDGED")[1].split("compare")[0], t.split("compare")[1].split("reference")[0]
    assert "ROI -" not in j and "ROI +" in j and "ROI +" not in c and "n500" in j
    assert "0 points: 1000 bets" in t and "3 points: 1000 bets" in t
