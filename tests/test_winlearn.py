import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import ownlive, ownsp
from bbbot import winlearn as wl
from tests.test_ownsp import _world as _figures


def _won(d, r, edge=0.0, col=None):
    """Somebody wins each race by the SP chances, or by chances that lean on a figure the market ignores."""
    lp = np.log(1 / d["bsp"]) + (edge * d["X"][:, col] if col is not None else 0)
    p, k = ownsp.share(lp, d["ids"]), d["ids"]
    g = np.log(p) + r.gumbel(size=len(p))
    most = np.full(k.max() + 1, -np.inf)
    np.maximum.at(most, k, g)
    return (g == most[k]).astype(float), 1 / p


def test_it_learns_who_wins_even_where_the_market_is_blind():
    d, r = _figures(races=6000)
    col = ownsp.BASE.index("rating") + 1
    d["X"][:, col] = r.normal(size=len(d["bsp"]))
    d["won"], true = _won(d, r, 0.8, col)
    m = wl.fit(d, 200)
    late = {k: v[d["year"] == 2025] for k, v in d.items()} | dict(ids=wl.again(d["ids"][d["year"] == 2025]))
    p = wl.apply(m, late)
    t = true[d["year"] == 2025]
    assert np.corrcoef(np.log(p), np.log(t))[0, 1] > 0.8 and abs(np.median(p / t) - 1) < 0.15 and 25 <= m["rounds"] <= 200
    d["now"], d["new"] = d["bsp"], wl.apply(m, d)
    k = wl.knows(d, 2025)
    assert k["new"][3] > 0.2 and k["new"][4] > k["new"][5] and k["now"][4] == 0 and k["new"][1] > k["bsp"][1]


def test_nothing_to_learn_isnt_made_into_something():
    d, r = _figures(races=3000)
    d["won"], _t = _won(d, r)
    d["now"], d["new"] = d["bsp"], wl.apply(wl.fit(d, 100), d)
    k = wl.knows(d, 2025)
    assert k["new"][4] <= k["new"][5] and k["bsp"][4] == 0


def test_2025_never_gets_into_what_it_learnt():
    d, r = _figures(races=2000)
    d["won"], _t = _won(d, r)
    e = {k: v.copy() for k, v in d.items()}
    z = e["year"] == 2025
    e["won"][z], e["X"][z], e["bsp"][z] = 0, 9, 3
    assert wl.fit(d, 50) == wl.fit(e, 50)


def test_dead_heats_are_shared_and_races_without_a_winner_left_out():
    ids, won = np.array([0, 0, 0, 1, 1]), np.array([.5, .5, 0, 0, 0])
    assert wl.usable(dict(bsp=np.full(5, 3.0), ids=ids, won=won)).tolist() == [True] * 3 + [False] * 2
    assert np.allclose(wl.fits(np.array([.5, .25, .25, .5, .5]), won, ids), [(np.log(.5) + np.log(.25)) / 2, 0])


def _bets(w, seed, start=0, n=900):
    r = np.random.default_rng(seed)
    return [dict(race=f"r{k}", horse=f"h{k}", day="2025-11-01", held=k % 2 == 0, paid=8 * (1 + w + r.normal(0, 0.35)), bsp=8.0, won=k % 8 == 0) for k in range(start, start + n)]


def test_the_verdict():
    know = dict(bsp=(900, .33, -1.8, 0., 0., 0.), now=(900, .31, -1.9, 0.0, 0., 0.), new=(900, .32, -1.9, 0.2, .002, .001))
    t = wl.report(_bets(0.2, 1), _bets(0.4, 2, 300), know, 2025, [])
    assert "BETTER IN 2025 - next, 2026, once" in t and "nan" not in t and "both bots say bet: 600" in t and "20% of it mixed with SP is better than SP alone, more than" in t, t
    assert "BETTER IN BOTH YEARS" in wl.report(_bets(0.2, 1), _bets(0.4, 2, 300), {}, 2026, [])
    assert "NOT BETTER" in wl.report(_bets(0.2, 1), _bets(0.2, 2, 300), know, 2025, []) and "TOO FEW TO SAY" in wl.report(_bets(0.2, 1), _bets(0.4, 2, n=150), know, 2025, [])
    assert sum("next, 2026" in wl.report(_bets(0.2, s), _bets(0.2, s + 99, 300), {}, 2025, []) for s in range(20)) <= 1


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from tests.test_snipe import _world
    _world(tmp_path, 10.0)
    f, h = sqlite3.connect(tmp_path / "features.sqlite"), sqlite3.connect(tmp_path / "history.sqlite")
    f.execute("UPDATE features SET cls = 9")
    r = np.random.default_rng(4)
    for i in range(900):              # the years it learns from
        d, rid = f"{2020 + i % 5}-11-{1 + i % 28:02d}", f"old{i}"
        h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course) VALUES (?,?,?,'Hurdle','GB',1,'Ayr')", (rid, d, d))
        w = int(r.integers(0, 5))
        for j in range(5):
            f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, won, age, cls) VALUES (?,?,?,?,'Ayr','H',1,5.0,5,?,?,9)", (rid, f"x{j}", d, d, int(j == w), 10 if j == w else 99))
            h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, f"x{j}", 1 if j == w else 3))
    f.commit()
    h.commit()
    live = ownsp.apply
    monkeypatch.setattr(ownlive, "model", lambda *_a: {"old": 1})
    monkeypatch.setattr(ownsp, "apply", lambda mo, d: d["X"][:, ownsp.BASE.index("age")].astype(float) if "old" in mo else live(mo, d))
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--winlearn"])
    monkeypatch.delenv("BB_FINAL", raising=False)
    go = lambda: m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"))) or capsys.readouterr().out  # noqa: E731
    t = go()
    assert "· 2025 ·" in t and "GB: learnt for" in t and "leans on age" in t and "VERDICT" in t and "picking winners, all" in t and "nan" not in t and t.rstrip().endswith("FINISHED"), t
    assert not list(tmp_path.glob("*.json")) and not h.execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
    monkeypatch.setenv("BB_FINAL", "1")
    assert "2026 opened for the first time" in go() and "ALREADY OPENED" in go()
