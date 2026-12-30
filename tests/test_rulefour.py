import json
import sqlite3
import sys
import zlib
from types import SimpleNamespace

import numpy as np

from bbbot import ownlive, ownsp, rulefour as rf


def _races(n=1500, seed=1, out=True, year=2025, edge=1.3):
    """The market is right at the off. We know the true chances; the bookies' 6pm price on one horse a race is `edge` too big. In a third of races one horse comes out."""
    r, races, ours, cuts = np.random.default_rng(seed), {}, {}, {}
    for k in range(n):
        f = int(r.integers(6, 13))
        q = r.dirichlet(np.full(f, 3.0)) * 0.9 + 0.1 / f
        price = 1 / (q * (1.17 + r.normal(0, 0.01)))                             # 6pm, everyone in
        j, g = int(r.integers(0, f)), int(r.integers(0, f)) if out and k % 3 == 0 else -1
        price[j] *= edge
        keep = [i for i in range(f) if i != g]
        s = q[keep] / q[keep].sum()
        win = int(r.choice(len(keep), p=s))
        rid = f"{year}_{k}"
        for a, i in enumerate(keep):
            races.setdefault(rid, []).append(dict(course="Ayr", horse=f"h{i}", field=len(keep), bsp=1 / s[a], won=int(a == win), now={b: float(price[i]) for b in ("Bet365", "Coral", "Betfred")},
                                                  first={}, late=float(1 / (s[a] * 1.12)), facts=[], day=f"{year}-11-01", cls=9))
            ours[(rid, f"h{i}")] = 1 / s[a]                                      # the tests price the race with the horse already out
        if g >= 0:
            cuts[rid] = ownlive.cut([float(price[g])])
    return races, ours, cuts


def test_the_cut_comes_back_right():
    races, _o, cuts = _races(edge=1.0)
    got, why = rf.sized(races)
    h = rf.Hole(got)
    lost = [x for x in got if x[4]]
    assert not why["not every horse priced by 3+ bookies"] and {x[0] for x in lost} <= set(cuts) and len(lost) > 0.5 * len(cuts)      # prices alone miss the smaller ones
    est = np.array([rf.taken_off(h.size(len(rs), b0, b1)) for _r, rs, b0, b1, *_l in lost])
    real = np.array([cuts[x[0]] for x in lost])
    assert abs(est.mean() - real.mean()) < 0.03 and np.abs(est - real).mean() < 0.05
    n, a, b, miss = rf.tryout(got, h)
    every, _w = rf.sized(races, {r: r in cuts for r in races})                   # told by name, none slip by and the small ones are sized about right too
    h2 = rf.Hole(every)
    est = np.array([rf.taken_off(h2.size(len(rs), b0, b1)) for r, rs, b0, b1, *_l in every if r in cuts])
    assert sum(x[4] for x in every) == len(cuts) and abs(est.mean() - np.mean([cuts[x[0]] for x in every if x[0] in cuts])) < 0.03
    assert n > 1000 and abs(a - b) < 0.03 and miss < 0.05


def test_no_edge_is_made_out_of_a_horse_coming_out():
    races, ours, _c = _races(3000, edge=1.0)                                     # nothing is too big: a race losing a runner mustn't look like a bet
    got, _w = rf.sized(races)
    assert len(rf.bets(got, rf.Hole(got), ours, "GB")) < 25
    races, ours, _c = _races(3000, edge=1.7)
    got, _w = rf.sized(races)
    b = rf.bets(got, rf.Hole(got), ours, "GB")
    w = {k: np.mean([x["paid"] / x["bsp"] - 1 for x in b if x["lost"] == k]) for k in (False, True)}
    assert sum(x["lost"] for x in b) > 200 and all(x["cut"] == 0 and x["paid"] == x["took"] for x in b if not x["lost"]) and abs(w[True] - w[False]) < 0.12, w
    assert not rf.bets([(r, [dict(q, cls=7) for q in rs], *z) for r, rs, *z in got], rf.Hole(got), ours, "GB")                      # Class 3 isn't on the list


def test_the_report():
    rows = []
    for y in (2025, 2026):
        races, ours, _c = _races(3000, seed=y, year=y, edge=1.7)
        got, _w = rf.sized(races)
        rows += rf.bets(got, rf.Hole(got), ours, "GB")
    t = rf.report(rows, ["  a note"])
    assert "BOTH YEARS: YES" in t and "ALL BETS AS PAID" in t and "average cut" in t and "nan" not in t and "TO LOOK AT ONLY" in t and "a note" in t, t
    assert "BOTH YEARS: NO" in rf.report([dict(r, bsp=r["paid"] * 1.1) if r["lost"] else r for r in rows], [])
    assert "TOO FEW TO SAY" in rf.report([r for r in rows if not r["lost"]], [])


def test_told_by_name(tmp_path):
    from tests.test_ownsp import _files
    _f, h = _files(tmp_path)
    h.execute("CREATE TABLE bflate (market_id TEXT, day TEXT, name TEXT, won INTEGER)")
    h.execute("CREATE TABLE IF NOT EXISTS races (race_id TEXT PRIMARY KEY, day TEXT, raw TEXT)")
    for rid, mid, gone in (("a", "1.1", True), ("b", "1.2", False), ("c", None, False), ("d", None, False), ("e", None, False)):
        h.execute("INSERT INTO races2 (race_id, date, off, type, region) VALUES (?,'2025-11-01','','Hurdle','GB')", (rid,))
        for k in range(3):
            h.execute("INSERT INTO runs (race_id, horse_id, horse) VALUES (?,?,?)", (rid, f"{rid}{k}", f"Horse {rid}{k} (IRE)"))
            if mid:
                h.execute("INSERT INTO bflate VALUES (?,'2025-11-01',?,?)", (mid, f"Horse {rid}{k}", int(k == 0)))
        if gone:
            h.execute("INSERT INTO bflate VALUES (?,'2025-11-01','Gone',-1)", (mid,))
    for rid, rc in (("c", dict(non_runners="Gone (lame)")), ("d", dict(non_runners="")), ("e", {})):
        h.execute("INSERT INTO races VALUES (?,'2025-11-01',?)", (rid, json.dumps(rc)))
    h.commit()
    assert rf.named(str(tmp_path / "history.sqlite"), ["a", "b", "c", "d", "e"]) == {"a": True, "b": False, "c": True, "d": False}      # e: nobody can say


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(ownsp, "apply", lambda mo, d: d["X"][:, ownsp.BASE.index("age")].astype(float))
    _world(tmp_path, 10.0)
    f, raw = sqlite3.connect(tmp_path / "features.sqlite"), sqlite3.connect(tmp_path / "odds10.sqlite")
    f.execute("UPDATE features SET cls = 9")
    for y in (2025, 2026):                                                       # a horse out of 100 races a year: gone from the results, the others' prices as they were
        f.execute("UPDATE features SET age=7 WHERE horse_id='h4' AND CAST(substr(race_id, 6) AS INT) < 100 AND race_id LIKE ?", (f"{y}%",))
        for k in range(100):
            f.execute("DELETE FROM features WHERE race_id=? AND horse_id='h1'", (f"{y}_{k}",))
            f.execute("UPDATE features SET field=4 WHERE race_id=?", (f"{y}_{k}",))
    f.commit()
    f.close()
    assert json.loads(zlib.decompress(raw.execute("SELECT raw FROM raw10").fetchone()[0]))
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--rule4"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "GB 2025: 333 races nobody came out of, 100 lost a runner" in t and "LOST A RUNNER, as paid with the cut: 100 bets" in t and t.rstrip().endswith("FINISHED"), t
    assert not sqlite3.connect(tmp_path / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
