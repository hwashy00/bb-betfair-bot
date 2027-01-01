import csv
import json
import sqlite3
import sys
from types import SimpleNamespace

import numpy as np

from bbbot import clouds as cl
from bbbot.factors import SCHEMA


def _rows(n=200, bad=0.0, seed=1):
    """bad: how much less every third one is worth."""
    r = np.random.default_rng(seed)
    return [dict(race=f"r{i}", horse=f"h{i}", day=f"2025-11-{1 + i % 28:02d}", region="GB", n=6, lost=False, cut=0.0, ours=7.5, took=12.0, paid=12.0, bsp=float(12 / (1.3 - bad * (i % 3 == 0)) * np.exp(r.normal(0, 0.2))), won=bool(i % 9 == 0)) for i in range(n)]


def _world(tmp_path, rows):
    h = sqlite3.connect(tmp_path / "history.sqlite")
    for s in SCHEMA:
        h.execute(s)
    for r in rows:
        h.execute("INSERT INTO races2 (race_id, date, off, course, type, region, dist, going, cls) VALUES (?,?,'14:00','Ayr','Chase','GB',16.5,'Soft','Class 4')", (r["race"], r["day"]))
        h.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, age, rating) VALUES (?,?,?,?,0,3,10,100)", (r["race"], r["horse"], r["horse"].title(), 1 if r["won"] else 4))
        for j, (d, p) in enumerate((("2025-01-05", 1), ("2025-09-20", None), ("2025-10-20", 12))):
            h.execute("INSERT OR IGNORE INTO races2 (race_id, date, course, type, region) VALUES (?,?,'Ayr','Chase','GB')", (f"p{j}", d))
            h.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf, ovr, age, rating) VALUES (?,?,?,?,?,22.5,9,?)", (f"p{j}", r["horse"], r["horse"].title(), p, int(p is None), 95 + j))
    h.commit()
    return h


def test_shown_blind_then_scored_once(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    from bbbot import deepdive
    rows = [*_rows(bad=0.6), dict(_rows(1)[0], race="big", horse="big", n=12), dict(_rows(1)[0], race="fav", horse="fav", ours=4.0)]
    h, sent, asked = _world(tmp_path, rows), [], []
    monkeypatch.setattr(cl, "collect", lambda *_a: asked.append(1) or (rows, []))
    monkeypatch.setattr(deepdive, "send", lambda _t, _c, p, cap, mime: sent.append(p.name) or True)
    cfg = SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"), telegram_token="x", telegram_chat_id="y")

    def go(*a):
        monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--clouds", *a])
        m.cmd_rules(cfg)
        return capsys.readouterr().out
    t = go()
    assert "200 of them" in t and "1 wins from 3" in t and "form 1x0" in t and "last won off 95" in t and "beaten 22.5L last time" in t and "we said 7.5, took 12" in t and sent == ["like_from_the_clouds.csv"], t[:900]
    assert "SP" not in t and "WON" not in t and "finished" not in t                                           # nothing is given away
    s = list(csv.reader(open(tmp_path / "like_from_the_clouds.csv")))
    assert len(s) == 201 and not {"SP", "Finished"} & set(s[0]) and len({len(r) for r in s}) == 1
    xs = json.loads((tmp_path / "clouds.json").read_text())
    bad = ",".join(str(i) for i, x in enumerate(xs, 1) if int(x["race"][1:]) % 3 == 0)
    t = go(f"--cross={bad}")
    assert "so this one counts" in t and "VERDICT: YOUR EYE WORKS" in t and "nan" not in t and len(asked) == 1, t[:900]
    assert "NOT the first go" in go(f"--cross={bad}") and h.execute("SELECT COUNT(*) FROM eye").fetchone()[0] == 2
    t = go("--cross=1,2,150", "--upto=100")
    assert "first 100 of 200" in t and "crossed off: 2 bets" in t and "left in: 98 bets" in t
    t = go("--cross=150,151,190", "--keep=152-160,190")
    assert "the 12 he gave a call on" in t and "crossed off: 3 bets" in t and "left in: 9 bets" in t and t.count("-> SP") == 12 and "GAVE A CHANCE" in t
    assert "-> SP" in go("--answers") and sent[-1] == "like_from_the_clouds_results.csv"


def test_a_guess_doesnt_pass(tmp_path):
    _world(tmp_path, _rows())
    xs = [dict(x, race=x["race"], ire=False) for x in _rows()]
    hits = sum("EYE WORKS" in cl.score(xs, sorted(np.random.default_rng(s).choice(200, 70, False) + 1), True) for s in range(40))
    assert hits <= 3 and "TOO FEW" in cl.score(xs, [1, 2], True) and cl.numbers("3, 17,40-42 999", 200) == [3, 17, 40, 41, 42]


def test_will_it_stay(tmp_path):
    rows = _rows(1)
    h = _world(tmp_path, rows)
    raw = [dict(horse_id="h0", sire="Stayer", dam="Mum", damsire="Plodder"), *(dict(horse_id=f"s{i}", sire="Stayer", dam=f"m{i}", damsire="x") for i in range(30)), dict(horse_id="bro", sire="Other", dam="Mum", damsire="Plodder")]
    h.execute("CREATE TABLE races (race_id TEXT, day TEXT, raw TEXT)")
    h.execute("INSERT INTO races VALUES ('a','2024-01-01',?)", (json.dumps(dict(runners=raw)),))
    for i in range(30):
        h.execute("INSERT INTO races2 (race_id, date, course, type, region, dist) VALUES (?,'2024-02-01','Ayr','Chase','GB',25)", (f"k{i}",))
        h.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES (?,?,'x',1,0)", (f"k{i}", f"s{i}"))
    h.execute("INSERT INTO races2 (race_id, date, course, type, region, dist) VALUES ('late','2026-02-01','Ayr','Chase','GB',16)")
    h.execute("INSERT INTO runs (race_id, horse_id, horse, pos, nf) VALUES ('late','bro','x',1,0)")
    h.execute("UPDATE races2 SET dist = 16 WHERE race_id LIKE 'p%'")
    h.executemany("INSERT INTO races2 (race_id, date, course, type, region, dist) VALUES (?,'2024-03-01','Ayr','Hurdle','GB',19)", [(f"z{i}",) for i in range(200)])
    h.commit()
    xs = [dict(race="r0", horse="H0", day=rows[0]["day"], f=20.5, course="Ayr")]
    t = cl.breeding(xs, [1], str(tmp_path / "history.sqlite"), tmp_path)
    assert "2m4½f at Ayr · last time 2m, furthest 2m" in t and "sire Stayer: 30 jumps wins, average 3m1f · 30 of them (100%)" in t and "should stay" in t and "no jumps winners on file" in t, t      # his brother's win came later


def test_the_stays_flag(tmp_path, monkeypatch, capsys):
    from bbbot import __main__ as m
    monkeypatch.setattr(cl, "picks", lambda *_a: [dict(x=1)] * 12)
    monkeypatch.setattr(cl, "breeding", lambda xs, want, *_a: f"asked for {want}")
    monkeypatch.setattr(sys, "argv", ["bbbot", "rules", "--clouds", "--stays=1,9"])
    m.cmd_rules(SimpleNamespace(db_path=str(tmp_path / "bbbot.sqlite"), telegram_token="", telegram_chat_id=""))
    assert "asked for [1, 9]" in capsys.readouterr().out
