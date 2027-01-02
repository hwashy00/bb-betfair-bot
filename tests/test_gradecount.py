import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import gradecount as gc
from bbbot import ownlive, ownsp
from bbbot.factors import SCHEMA


def _db(path=":memory:"):
    h = sqlite3.connect(path)
    for s in SCHEMA:
        h.execute(s)
    return h


def _run(h, rid, horse, day, pos, ovr, rpr, hcap=1, cls="Class 4", reg="GB", easy=0, typ="Hurdle"):
    h.execute("INSERT OR IGNORE INTO races2 (race_id, date, off, type, region, hcap, cls) VALUES (?,?,?,?,?,?,?)", (rid, day, day, typ, reg, hcap, cls))
    h.execute("INSERT INTO runs (race_id, horse_id, pos, nf, ovr, rpr, easy) VALUES (?,?,?,?,?,?,?)", (rid, horse, pos, int(pos is None), ovr, rpr, easy))


def test_one_pass_gets_the_last_run_and_the_next():
    h = _db()
    _run(h, "a", "x", "2016-01-01", 3, 5.0, 100)
    _run(h, "b", "x", "2016-02-01", 1, 0.0, 118, easy=1)
    _run(h, "flat", "x", "2016-02-10", 1, 0.0, 60, typ="Flat")
    _run(h, "c", "x", "2016-03-01", 9, 50.0, None)
    _run(h, "d", "x", "2016-04-01", 4, 9.0, 109)
    _run(h, "e", "x", "2025-01-01", None, None, None)
    _run(h, "f", "x", "2025-02-01", 2, 1.0, 105)
    _run(h, "g", "x", "2025-03-01", 2, 1.0, 105, cls="Class 2")
    _run(h, "i", "x", "2025-04-01", 2, 1.0, 105, cls="", reg="IRE")
    _run(h, "j", "y", "2025-04-01", 2, 1.0, None)
    _run(h, "k", "y", "2025-05-01", 2, 1.0, 90)
    seen, last, jumps, easy = gc.walk(h)
    assert last == {("e", "x"): "rated", ("f", "x"): "didn't finish", ("i", "x"): "rated", ("j", "y"): "first run over jumps", ("k", "y"): "finished but no rating"}
    assert jumps == [("x", 1, 100.0, 118.0, 109.0)] and easy == [(True, -9.0, "x")]             # the unrated run is passed over, and nothing after 2023 counts
    assert seen[("2016", "beaten 30 or more")] == [1, 0] and seen[("2016", "won")] == [1, 1] and seen[("2025", "didn't finish")] == [1, 0]


def test_what_a_horse_keeps():
    r, rows = np.random.default_rng(1), []
    for i in range(12000):
        up = float(r.choice([-20, -10, 0, 10, 20]))
        n, keep = (1, 0.6) if i % 2 else (20, 0.2)
        rows.append((f"h{i}", n, 100.0, 100 + up, 100 + 2 + keep * up + r.normal(0, 5)))
    t = "\n".join(gc.kept(rows))
    a, b = t.split("  16 or more")
    assert "ran to its usual: +2" in a or "ran to its usual: +1.9" in a
    assert all(any(f"= {k}%" in x for k in range(lo - 4, lo + 5)) for x, lo in ((a, 60), (b, 20))) and "nan" not in t, t
    assert "too few" in "\n".join(gc.kept([])) and "too few" in gc.easily([])[0]


def _runners(worse, share, seed=0, n=8000):
    r = np.random.default_rng(seed)
    bsp, un = np.exp(r.uniform(1, 3.2, n)), r.random(n) < share
    race, horse = np.array([f"r{i // 8}" for i in range(n)], object), np.array([f"h{i}" for i in range(n)], object)
    return ({(a, b): "finished but no rating" if u else "rated" for a, b, u in zip(race, horse, un)},
            dict(race=race, horse=horse, bsp=bsp, ours=bsp * np.exp(r.normal(0, 0.4, n) * (1 + worse * un))))


def test_the_verdict():
    assert gc.cost(*_runners(0.3, 0.2))[1] is True and gc.cost(*_runners(0.3, 0.05))[1] is False
    assert sum(gc.cost(*_runners(0.0, 0.2, s))[1] for s in range(30)) <= 3 and gc.cost(*_runners(0.3, 0.2, n=80))[1] is None
    assert gc.cost(*_runners(0.3, 0.001))[1] is False


def test_the_command_itself(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    h = _db(tmp_path / "history.sqlite")
    r = np.random.default_rng(2)
    race, horse = [], []
    for i in range(1600):
        for j, y in enumerate((2019, 2020, 2021, 2025)):
            _run(h, f"{y}_{i // 8}", f"h{i}", f"{y}-11-{1 + i // 8 % 28:02d}", 1 + i % 8, float(i % 8 * 6), None if y == 2021 and i % 3 == 0 else float(100 + r.normal(0, 8)), easy=int(i % 16 == 0))
        race.append(f"2025_{i // 8}")
        horse.append(f"h{i}")
    h.commit()
    bsp = np.exp(r.uniform(1, 3, 1600))
    monkeypatch.setattr(ownsp, "table", lambda *_a, region, **_k: dict(race=np.array(race if region == "GB" else [], object), horse=np.array(horse, object), bsp=bsp))
    monkeypatch.setattr(ownsp, "apply", lambda _m, d: d["bsp"] * np.exp(r.normal(0, 0.3, 1600)))
    monkeypatch.setattr(ownlive, "model", lambda *_a: {})
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--gradecount"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite")))
    t = capsys.readouterr().out
    assert "2021 67%" in t and "1600 runners in the list's races" in t and "finished but no rating: 33% of runners" in t and "VERDICT" in t and "nan" not in t and t.rstrip().endswith("FINISHED"), t
