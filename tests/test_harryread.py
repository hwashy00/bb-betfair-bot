import sqlite3

import numpy as np

from bbbot import harryread as hr
from bbbot.factors import SCHEMA
from bbbot.featuretable import COLS


def _run(day, pos=5, btn=12.0, course="Ayr", dist=16.0, going=1, cls=7, hcap=1, style="P", rating=100.0):
    return dict(day=day, course=course, dist=dist, going=going, cls=cls, hcap=hcap, pos=pos, btn=btn, style=style, rating=rating)


def _pts(runs, pc="lone leader", **k):
    race = dict(kind="sharp", going=2, cls=7, dist=20.0, field=12, day=1000) | k.pop("race", {})
    return dict(zip(hr.STEPS, hr.points(dict(rating=120.0, hot_w=0, hot_n=0, runs=runs) | k, race, pc)))


def test_track_style_and_pace():
    assert hr.kind("Aintree") == "sharp" and hr.kind("Uttoxeter") == "galloping" and hr.kind("Cheltenham") == "stiff"
    s = lambda t: hr.style([dict(style=x) for x in t])  # noqa: E731
    assert s("PFPFFP") == "F" and s("HFP") == "M" and s("HHPFP") == "H" and s("PPH") == "M" and s("PPP") == "P" and s("P") is None
    assert hr.pace(["F", "P", "H"]) == "lone leader" and hr.pace(["F", "F", "H"]) == "strong" and hr.pace(["P", "H", "H"]) == "weak"
    assert hr.pace(["F", None, None]) is None


def test_set_up_points_follow_the_grid():
    back = [_run(980, style="H"), _run(950, style="H"), _run(920, style="H")]
    assert _pts(back)["set-up"] == -2 and _pts(back, race={"field": 8})["set-up"] == -1
    assert _pts(back, race={"kind": "stiff"})["set-up"] == -1 and _pts(back, "strong")["set-up"] == 0
    front = [_run(980, style="F"), _run(950, style="F")]
    assert _pts(front)["set-up"] == 2 and _pts(front, "strong")["set-up"] == -1


def test_the_other_steps():
    p = _pts([_run(980, pos=2, btn=3.0, course="Taunton", dist=20.5, going=2), _run(960, pos=6, btn=20.0)], hot_w=1, hot_n=2)
    assert (p["ground"], p["track"], p["fitness"], p["who it beat"], p["trip"], p["marked down"]) == (1, 1, 1, 1, 0, 0)
    p = _pts([_run(980, pos=1, btn=0, dist=20.0, cls=8, rating=125.0)], hot_w=0, hot_n=2)
    assert (p["trip"], p["proven"], p["who it beat"], p["marked down"]) == (1, 1, -1, -2)
    needed = [_run(970, pos=9, btn=40.0, dist=20.0), _run(700, pos=3, btn=2.0)]
    assert _pts(needed)["fitness"] == 1                                        # poor run, but its first back
    assert _pts([_run(970, pos=9, btn=40.0, dist=20.0), _run(950, pos=9, btn=4.0, dist=20.0)])["fitness"] == 0
    assert _pts([_run(800, pos=9, btn=40.0), _run(700, pos=2, btn=1.0)])["fitness"] == -1  # only flopped fresh before
    assert _pts([_run(980 - k, dist=20.0, course="Taunton") for k in range(3)])["trip"] == -1


def _made_up(edge, seed=1, races=1500):
    r = np.random.default_rng(seed)
    n = races * 8
    race = np.repeat([f"r{k}" for k in range(races)], 8).astype(object)
    course = np.repeat(np.array(["Ayr", "Exeter", "Taunton", "Plumpton", "Wincanton", "Hexham"], object)[r.integers(0, 6, races)], 8)
    pts = np.zeros((n, len(hr.STEPS)))
    pts[:, 0] = r.integers(-2, 3, n)
    pts[:, 1] = r.integers(-1, 2, n)
    str_ = np.exp(r.normal(0, 0.6, n))
    mkt = str_ / np.repeat(str_.reshape(-1, 8).sum(axis=1), 8)
    true = str_ * np.exp(0.35 * pts[:, 0] if edge else 0)
    true = true / np.repeat(true.reshape(-1, 8).sum(axis=1), 8)
    won = np.zeros(n, bool)
    for k in range(races):
        won[k * 8 + r.choice(8, p=true[k * 8:k * 8 + 8])] = True
    return dict(race=race, course=course, year=np.full(n, "2025", object), cls=np.full(n, 7.0), pace=np.full(n, "weak", object),
                kind=np.full(n, "sharp", object), style=np.full(n, "P", object), p30=1 / mkt, bsp=1 / mkt, won=won, pts=pts, races=(races, races))


def test_passes_a_real_edge_and_not_luck():
    t = hr.report(_made_up(True))
    assert "A. back the top scorer: PASSED" in t and "B. lay the badly suited favourite: PASSED" in t
    assert sum("PASSED" in hr.report(_made_up(False, s)) for s in range(12)) <= 3  # about 1 in 20 per question by design
    top, bad = hr.picks(_made_up(False))
    assert top.sum() <= 1500 and bad.sum() <= 1500


def test_load_never_sees_the_race_itself_or_2026(tmp_path):
    f = sqlite3.connect(tmp_path / "features.sqlite")
    f.execute("CREATE TABLE features (" + ", ".join(f"{a} {t}" for a, t in COLS) + ")")
    h = sqlite3.connect(tmp_path / "history.sqlite")
    for s in SCHEMA:
        h.execute(s)
    for rid, d in (("a", "2024-10-01"), ("b", "2024-11-01"), ("now", "2025-01-01"), ("later", "2025-02-01"), ("lock", "2026-01-05")):
        h.execute("INSERT INTO races2 (race_id, date, course, type, hcap, going, dist, cls, region) VALUES (?,?,'Taunton','Hurdle',1,'Good','','Class 3','GB')"
                  .replace("''", "20"), (rid, d))
        for k in range(4):
            h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, ovr, style, rating) VALUES (?,?,?,0,?,?,120)",
                      (rid, f"h{k}", 1 if rid in ("now", "later") else 4, 0 if rid in ("now", "later") else 9, "F" if k == 0 else "H"))
            if rid in ("now", "lock"):
                f.execute("INSERT INTO features (race_id, horse_id, date, course, going5, code, hcap, cls, dist, field, rating, p30, bsp, won)"
                          " VALUES (?,?,?,'Taunton',1,'H',1,7,20,4,120,5,5,?)", (rid, f"h{k}", d, int(k == 0)))
    f.commit()
    h.commit()
    d = hr.load(str(tmp_path / "history.sqlite"), tmp_path)
    assert set(d["race"]) == {"now"} and set(d["pace"]) == {"lone leader"} and d["races"] == (1, 1)
    assert d["pts"][0, 0] == 2 and d["pts"][1, 0] == -1 and not d["pts"][:, 1].any() and not d["pts"][:, 7].any()  # its win today isn't known
