import numpy as np

from bbbot import missed as ms
from bbbot import ownsp

TR = ["Taunton", "Ayr", "Plumpton", "Exeter", "Wincanton", "Hexham"]


def test_figures_and_ranks_use_the_right_runs_only():
    def rc(day, course, rid, times, rating=0.0, code="H"):
        return dict(day=day, off="1", code=code, course=course, race_id=rid, rating=rating, dist=16.0, spf=14.0,
                    runners=[dict(horse_id=h, time=t, weight_lbs="154") for h, t in times.items()])
    rows = [rc("2023-01-01", "Taunton", "old", {"a": "3:20"}),                                         # over a year ago
            rc("2025-01-01", "Taunton", "s1", {"a": "3:44", "b": "3:46", "c": "224"}),                 # strong pace, sharp track
            rc("2025-02-01", "Plumpton", "w1", {"b": "3:30", "d": "3:52", "c": "-"}),                  # sharp, no strong pace
            rc("2025-02-02", "Exeter", "s2", {"d": "3:00"}),                                           # another kind of track
            rc("2025-03-01", "Taunton", "today", {"d": "3:00"}), rc("2025-02-03", "Taunton", "none", {"d": "3:00"}) | {"rating": None}]
    figs = ms.figures(rows, {"s1": 1, "s2": 1, "w1": 3})
    assert [round(x[1], 3) for x in figs["a"]] == [-1.5, 0.0] and figs["c"][0][1] == 0 and len(figs["c"]) == 1 and figs["a"][1][3] and not figs["b"][1][3]
    k = ms.ranks(["r"] * 4, list("abcd"), ["Taunton"] * 4, ["2025-03-01"] * 4, figs)
    assert list(k["any"]) == [2, 1, 3, 4] or list(k["any"]) == [3, 1, 2, 4]
    assert k["strong"][1] == 3 and k["strong"][3] == 0 and set(k["strong"][[0, 2]]) == {1, 2}


def _world(edge, seed=1, races=1500):
    """edge: how much shorter than the night-before price the quickest horse goes off."""
    r = np.random.default_rng(seed)
    n = races * 8
    ids, first = np.repeat(np.arange(races), 8), np.tile(np.arange(8) == 0, races)
    s = r.normal(0, 0.6, n)
    sp = 1 / ownsp.share(s + r.normal(0, 0.25, n) + edge * first, ids)
    b = dict(course=np.array(TR, object)[ids % 6], race=ids.astype(str).astype(object), best=np.maximum(1 / (ownsp.share(s, ids) * 1.1), 1.05), bsp=sp, won=r.random(n) < 1 / sp)
    rk = dict(any=np.where(first, 1, np.where(np.tile(np.arange(8) == 1, races), 2, 0)), strong=first.astype(int))
    st = np.array(list("PMMHHPMH"), object)[np.tile(np.arange(8), races)]
    lead = np.tile(np.arange(8) == 5, races) & (np.repeat(np.arange(races), 8) % 2 == 0)
    st[lead] = "F"
    pc = np.where(ids % 2 == 0, "lone leader", "strong").astype(object)
    pc[ids % 7 == 0] = None
    return b, rk, pc, st, ids % 6 < 3, sp * 1.02


def test_high_grade_on_its_own():
    b, rk, pc, st, shp, ours = _world(0.5)
    hi = np.array([int(r) % 10 == 0 for r in b["race"]])
    t = ms.report(b, rk, pc, st, shp, ours * np.nan, high=hi)
    assert "NON-HANDICAPS" in t and "3. HIGH GRADE ONLY" in t and ": 150 races" in t and "RULE L" not in t and _verdicts(t)[0] == "WORTH BACKING"
    part = t.split("3. HIGH GRADE ONLY")[1].split("JUDGED")[0]
    assert "A. quickest on strong-pace times at similar tracks: worth +" in part and "HIGH GRADE" not in ms.report(b, rk, pc, st, shp, ours)


def _verdicts(t):
    j = t.split("JUDGED:")[1]
    return [next(x for x in j.splitlines() if x.startswith(f"  {k}. ")).split(": ")[1] for k in "AB"]


def test_three_answers():
    assert _verdicts(ms.report(*_world(0.5)))[0] == "WORTH BACKING"
    small = [_verdicts(ms.report(*_world(0.13, s))) for s in range(6)]
    assert sum(v[0].startswith("BOOKIES MISS IT") for v in small) >= 4
    none = [x for s in range(10) for x in _verdicts(ms.report(*_world(0.0, s)))]
    assert sum(x.startswith("NO") for x in none) >= 19
    t = ms.report(*_world(0.0))
    assert "lone leader, sharp track" in t and "RULE L'S BETS" in t and "v same-priced horses" in t
    b, rk, pc, st, shp, ours = _world(0.5)
    assert _verdicts(ms.report(b, {k: v * 0 for k, v in rk.items()}, pc, st, shp, ours))[0].startswith("TOO FEW")


def test_whole_run_from_files(tmp_path, monkeypatch):
    import json
    import sqlite3
    import types
    import zlib
    from datetime import datetime, timedelta, timezone

    from bbbot import ownlive, rules
    from tests.test_ownsp import _files
    f, h = _files(tmp_path)
    raw = sqlite3.connect(tmp_path / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r, times = np.random.default_rng(1), []
    for k in range(220):
        off = datetime(2025, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k)
        d, c, eve = off.date().isoformat(), TR[int(r.integers(0, 6))], (off - timedelta(days=1, hours=4)).isoformat()
        h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle','GB',1,?)", (f"r{k}", d, off.isoformat(), c))
        times.append(dict(day=d, off="1", code="H", course=c, race_id=f"r{k}", rating=0.0, dist=16.0, spf=14.0,
                          runners=[dict(horse_id=f"h{j}", time=str(224 + j), weight_lbs="154") for j in range(5)]))
        for j in range(5):
            h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, style) VALUES (?,?,?,0,?)", (f"r{k}", f"h{j}", j + 1, "FPMHH"[j]))
            f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won) VALUES (?,?,?,?,?,'H',1,5,5,3,?)",
                      (f"r{k}", f"h{j}", d, off.isoformat(), c, int(j == 0)))
            o = [{"bookmaker": n, "history": [{"decimal": "4.5", "changed_at": eve}]} for n in ("A", "B", "C")]
            raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (f"r{k}", f"h{j}", zlib.compress(json.dumps(o).encode())))
    h.execute("CREATE TABLE pace_races (race_id TEXT PRIMARY KEY, scen INTEGER)")
    h.executemany("INSERT INTO pace_races VALUES (?,1)", [(f"r{k}",) for k in range(220)])
    for c in (f, h, raw):
        c.commit()
    monkeypatch.setattr(rules, "race_time_flags", lambda *_a, **_k: times)
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda _m, d: np.full(len(d["race"]), 3.0))
    t = ms.run(types.SimpleNamespace(db=h), tmp_path)
    assert "220 races" in t and "lone leader, sharp track" in t and "JUDGED:" in t and t.count("TOO FEW TO JUDGE") == 2, t
    assert "all of them\n     worth: test -10" in t, t
    f.execute("UPDATE features SET hcap=0, cls=CASE WHEN CAST(substr(race_id, 2) AS INT) % 3 = 0 THEN 1 END")
    h.execute("UPDATE races2 SET hcap=0, region=CASE WHEN CAST(substr(race_id, 2) AS INT) % 2 = 0 THEN 'IRE' ELSE 'GB' END")
    f.commit()
    h.commit()
    t = ms.run(types.SimpleNamespace(db=h), tmp_path, nonhcap=True)
    assert "220 races" in t and "Class 1: 74 races" in t and "RULE L" not in t and "every horse: worth -10" in t, t
