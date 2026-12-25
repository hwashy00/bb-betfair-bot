import json
import sqlite3
import zlib
from datetime import datetime, timedelta, timezone

import numpy as np

from bbbot import backed as bk
from bbbot import nhguide, novsp, ownsp, rules, steam
from bbbot.bspguess import PRICES
from tests.test_ownsp import _files


def _x(n):
    return np.full((n, len(novsp.NAMES)), np.nan, np.float32)


def test_reasons_read_the_right_figures():
    X, P = _x(4), np.zeros((4, len(PRICES)))
    col = novsp.NAMES.index
    X[:, col("n_jumps")] = [0, 1, 5, 5]
    X[:, col("flat runs")] = [9, 0, 0, 0]
    X[:, col("beaten last time")] = [np.nan, 40, 2, 0]
    X[:, col("lto_won")] = [np.nan, 0, 0, 1]
    X[:, col("last SP")] = [np.nan, np.log(2), np.log(40), np.log(10)]
    X[:, col("best of last 3 RPRs")] = [np.nan, 90, 120, 110]
    P[:, PRICES.index("move since the first prices")] = [0.2, -0.2, 0, 0]
    R = bk.reasons(X, np.zeros(4, int), np.array([10.0] * 4), P, np.array([5.0, np.nan, 20.0, 10.0]))
    on = lambda k: list(np.flatnonzero(R[k]))  # noqa: E731
    assert on("first run over jumps, off the flat") == [0] and on("2nd run over jumps, well beaten in the first") == [1]
    assert on("beaten under 3 lengths last time") == [2] and on("won last time") == [3]
    assert on("went off a lot shorter last time") == [1] and on("went off a lot bigger last time") == [2]
    assert on("best recent rating in the race") == [2] and on("our price 25%+ shorter than the bookies") == [0] and on("our price 25%+ bigger than the bookies") == [2]
    assert on("already shortened 10%+ by 6pm") == [0] and on("already drifted 10%+ by 6pm") == [1]


def test_the_four_new_reasons():
    X = _x(5)
    col = novsp.NAMES.index
    X[:, col("beaten last time")] = [6, 6, 30, 0, np.nan]
    X[:, col("hot_w")], X[:, col("hot_n")], X[:, col("n_jumps")] = [1, 0, 2, 0, 0], [2, 2, 3, 1, 0], [2, 9, 1, 1, 0]
    F = bk.four(X, np.array([1, 2, 0, 3, 0]), np.array([0.5, 0.5, -0.5, np.nan, 0.6]), (-0.1, 0.1))
    assert [list(np.flatnonzero(F[k])) for k in bk.NEW] == [[0], [1], [0], [1, 3], [0, 4], [2]]


def _world(tmp_path, edge, seed=1):
    """A top yard's horses go off `edge` shorter than the 6pm price, in both countries."""
    f, h = _files(tmp_path)
    raw = sqlite3.connect(tmp_path / "odds10.sqlite")
    raw.execute("CREATE TABLE raw10 (race_id TEXT, horse_id TEXT, raw BLOB)")
    r, seen = np.random.default_rng(seed), {}
    for reg, crs in (("GB", ["Taunton", "Ayr", "Plumpton", "Exeter"]), ("IRE", ["Naas", "Cork", "Galway", "Navan", "Limerick", "Thurles"])):
        for y in (2025, 2026):
            for k in range(420):
                off = datetime(y, 4, 1, 14, tzinfo=timezone.utc) + timedelta(days=k % 260, minutes=k)
                rid, d, eve, c = f"{reg}{y}_{k}", off.date().isoformat(), (off - timedelta(days=1, hours=4)).isoformat(), crs[int(r.integers(0, len(crs)))]
                h.execute("INSERT INTO races2 (race_id, date, off, type, region, hcap, course, rtype, grade) VALUES (?,?,?,'Hurdle',?,0,?,'maiden','')", (rid, d, off.isoformat(), reg, c))
                top = r.random(7) < 0.3
                s = r.normal(0, 0.5, 7)
                sp = 1 / ownsp.share(s + edge * top + r.normal(0, 0.15, 7), np.zeros(7, int))
                bookie = 1 / (ownsp.share(s, np.zeros(7, int)) * 1.12)
                for j in range(7):
                    hid = f"{rid}_{j}"
                    seen[(rid, hid)] = top[j]
                    h.execute("INSERT INTO runs (race_id, horse_id, pos, nf) VALUES (?,?,?,0)", (rid, hid, j + 1))
                    f.execute("INSERT INTO features (race_id, horse_id, date, off, course, code, hcap, bsp, field, n_jumps, won) VALUES (?,?,?,?,?,'H',0,?,7,3,0)",
                              (rid, hid, d, off.isoformat(), c, float(sp[j])))
                    o = [{"bookmaker": n, "history": [{"decimal": str(max(bookie[j], 1.05)), "changed_at": eve}]} for n in ("Bet365", "Coral", "Betfred")]
                    raw.execute("INSERT INTO raw10 VALUES (?,?,?)", (rid, hid, zlib.compress(json.dumps(o).encode())))
    for c in (f, h, raw):
        c.commit()
    (tmp_path / nhguide.MODEL).write_text("{}")
    return seen


def test_learns_in_gb_and_is_judged_in_ireland(tmp_path, monkeypatch):
    monkeypatch.setattr(novsp, "apply", lambda _m, d: np.full(len(d["race"]), np.nan))
    monkeypatch.setattr(rules, "race_time_flags", lambda *_a, **_k: [])
    quick = {"now": None}
    monkeypatch.setattr(bk.missed, "ranks", lambda race, horse, *_a: {"any": np.array([int(quick["now"] is not None and quick["now"][k]) for k in zip(race, horse)])})
    col = novsp.EXTRA.index("trainer win rate in these races")
    for name, edge in (("yes", 0.6), ("no", 0.0)):
        (tmp_path / name).mkdir()
        seen = _world(tmp_path / name, edge)

        def extras(_h, d, _last, extra=(), seen=seen):
            X = np.full((len(d["race"]), len(novsp.EXTRA)), np.nan, np.float32)
            X[:, col] = [0.25 if seen[k] else 0.1 for k in zip(d["race"], d["horse"])]
            return X
        monkeypatch.setattr(novsp, "extras", extras)
        t = bk.run(str(tmp_path / name / "history.sqlite"), tmp_path / name)
        part = t.split("DRIFTS:")[0]
        assert ("top yard in these races (16%+)" in part.split("GETS BACKED:")[1]) == bool(edge), t
        assert ("OVERALL: PASSED" in t) == bool(edge) and "TRIED ON IRELAND 2025: 420 races" in t, t
        assert not sqlite3.connect(tmp_path / name / "history.sqlite").execute("SELECT 1 FROM sqlite_master WHERE name='lock_opens'").fetchone()
        assert "WITHOUT the four new reasons" in t and "NOT PROVEN" in t, t
    (tmp_path / "times").mkdir()
    quick["now"] = _world(tmp_path / "times", 0.6, seed=2)            # now it's the quickest horses that get backed, and only the new reasons can see it
    monkeypatch.setattr(novsp, "extras", lambda _h, d, _l, extra=(): np.full((len(d["race"]), len(novsp.EXTRA)), np.nan, np.float32))
    t = bk.run(str(tmp_path / "times" / "history.sqlite"), tmp_path / "times")
    assert "YES, BETTER" in t and "OVERALL: PASSED" in t and "QUICKEST in the race on times" in t.split("DRIFTS:")[0], t
    monkeypatch.setattr(steam, "FINAL", True)
    monkeypatch.setattr(novsp, "extras", lambda _h, d, _l, extra=(): np.full((len(d["race"]), len(novsp.EXTRA)), np.nan, np.float32))
    t = bk.run(str(tmp_path / "no" / "history.sqlite"), tmp_path / "no")
    assert "IRELAND 2026" in t and "opened for the first time" in t
